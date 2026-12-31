"""
tests/test_capital_manager.py
==============================
Unit + integration tests for capital_manager.py

Requirements covered:
  - Ranking: cascading windows, profit_per_minute, only rank 1/2/3 compound
  - Compounding: rank-based step multipliers, 40% per-token cap, 60% global budget
  - Streak clock: starts on first buy, resets after 3h
  - Reset triggers: daily target, crash signal, market pulse
  - State persistence: survives restart
  - API contract: get_trade_size, record_win, check_and_reset, reset_all
  - Integration: full multi-token streak scenarios

Run:
    python3 -m pytest tests/test_capital_manager.py -v
"""

import os
import sys
import json
import time
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from capital_manager import CapitalManager

# ── Helpers ───────────────────────────────────────────────────────────────────

TRADE_USD_CONFIG = 20.0
DAILY_TARGET     = 15.0
CASH             = 200.0   # available cash for most tests


def make_cm(tmpdir, trade_usd=TRADE_USD_CONFIG, daily_target=DAILY_TARGET):
    """Create a fresh CapitalManager with temp files."""
    journal  = os.path.join(tmpdir, "trade_journal.jsonl")
    state    = os.path.join(tmpdir, "capital_state.json")
    return CapitalManager(
        journal_file=journal,
        state_file=state,
        trade_usd_config=trade_usd,
        daily_target=daily_target,
    )


def write_sell(journal_path, sym, profit, held_secs, ts=None):
    """Append a SELL entry to journal."""
    if ts is None:
        ts = time.time()
    with open(journal_path, "a") as f:
        f.write(json.dumps({
            "type": "SELL",
            "sym": sym,
            "profit": profit,
            "held_secs": held_secs,
            "ts": ts,
        }) + "\n")


# ── Section 1: Ranking ────────────────────────────────────────────────────────

class TestRanking(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.cm = make_cm(self.tmpdir)
        self.journal = os.path.join(self.tmpdir, "trade_journal.jsonl")

    def test_empty_journal_all_neutral(self):
        """Cold start: no journal data → all tokens unranked, return baseline."""
        size = self.cm.get_trade_size("XRP", CASH, 0.0, "neutral", "CALM")
        self.assertEqual(size, TRADE_USD_CONFIG,
            "Empty journal must return baseline trade size")

    def test_rank1_is_highest_profit_per_minute(self):
        """Token with best profit/min gets Rank 1."""
        now = time.time()
        # XRP: $1.80 over 18 min avg = 0.10 $/min
        write_sell(self.journal, "XRP", 0.90, 18*60, now - 1000)
        write_sell(self.journal, "XRP", 0.90, 18*60, now - 500)
        # SOL: $0.90 over 15 min avg = 0.06 $/min
        write_sell(self.journal, "SOL", 0.45, 15*60, now - 1000)
        write_sell(self.journal, "SOL", 0.45, 15*60, now - 500)

        rank = self.cm.get_ranks()
        self.assertEqual(rank.get("XRP"), 1, "XRP should be Rank 1")
        self.assertEqual(rank.get("SOL"), 2, "SOL should be Rank 2")

    def test_unranked_token_gets_no_rank(self):
        """Token with < 2 trades in any window gets no rank."""
        now = time.time()
        write_sell(self.journal, "XRP", 0.90, 18*60, now - 500)  # only 1 trade
        rank = self.cm.get_ranks()
        self.assertNotIn("XRP", rank, "1 trade = insufficient = no rank")

    def test_only_ranks_1_2_3_assigned(self):
        """No token gets rank 4 or higher."""
        now = time.time()
        for sym, profit, held in [
            ("XRP",  0.90, 10*60),
            ("SOL",  0.80, 12*60),
            ("LTC",  0.70, 14*60),
            ("DOGE", 0.60, 16*60),
            ("ETH",  0.50, 18*60),
        ]:
            write_sell(self.journal, sym, profit/2, held, now - 1000)
            write_sell(self.journal, sym, profit/2, held, now - 500)

        rank = self.cm.get_ranks()
        for sym, r in rank.items():
            self.assertLessEqual(r, 3, f"{sym} has rank {r} — only 1/2/3 allowed")

    def test_cascading_window_30min_used_first(self):
        """30min window used when 2+ trades exist there."""
        now = time.time()
        write_sell(self.journal, "XRP", 0.90, 18*60, now - 1000)   # within 30min
        write_sell(self.journal, "XRP", 0.90, 18*60, now - 500)    # within 30min
        rank = self.cm.get_ranks()
        self.assertIn("XRP", rank, "XRP should be ranked using 30min window")

    def test_cascading_window_falls_back_to_60min(self):
        """Falls back to 60min when 30min has < 2 trades."""
        now = time.time()
        write_sell(self.journal, "XRP", 0.90, 18*60, now - 40*60)  # 40min ago
        write_sell(self.journal, "XRP", 0.90, 18*60, now - 50*60)  # 50min ago
        rank = self.cm.get_ranks()
        self.assertIn("XRP", rank, "XRP should be ranked using 60min fallback")

    def test_cascading_window_falls_back_to_24h(self):
        """Falls back to 24h as last resort."""
        now = time.time()
        write_sell(self.journal, "XRP", 0.90, 18*60, now - 20*3600)  # 20h ago
        write_sell(self.journal, "XRP", 0.90, 18*60, now - 22*3600)  # 22h ago
        rank = self.cm.get_ranks()
        self.assertIn("XRP", rank, "XRP should be ranked using 24h fallback")

    def test_beyond_24h_gets_no_rank(self):
        """Trades older than 24h are ignored."""
        now = time.time()
        write_sell(self.journal, "XRP", 0.90, 18*60, now - 25*3600)
        write_sell(self.journal, "XRP", 0.90, 18*60, now - 26*3600)
        rank = self.cm.get_ranks()
        self.assertNotIn("XRP", rank, "Trades > 24h ago must not rank")


# ── Section 2: Trade Size / Compounding ──────────────────────────────────────

class TestTradeSize(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.cm = make_cm(self.tmpdir)
        self.journal = os.path.join(self.tmpdir, "trade_journal.jsonl")

    def _seed_rank1(self, sym="XRP"):
        """Seed journal so sym is Rank 1."""
        now = time.time()
        write_sell(self.journal, sym, 0.90, 10*60, now - 1000)
        write_sell(self.journal, sym, 0.90, 10*60, now - 500)

    def test_baseline_when_unranked(self):
        """Unranked token always gets trade_usd_config."""
        size = self.cm.get_trade_size("DOGE", CASH, 0.0, "neutral", "CALM")
        self.assertEqual(size, TRADE_USD_CONFIG)

    def test_rank1_compounds_at_1_25(self):
        """Rank 1 win → next size = last * 1.25."""
        self._seed_rank1("XRP")
        self.cm.record_win("XRP", 0.90, 600)
        size = self.cm.get_trade_size("XRP", CASH, 0.0, "neutral", "CALM")
        expected = round(TRADE_USD_CONFIG * 1.25, 2)
        self.assertAlmostEqual(size, expected, places=1,
            msg=f"Rank 1 after 1 win: expected ${expected}, got ${size}")

    def test_rank2_compounds_at_1_15(self):
        """Rank 2 win → next size = last * 1.15."""
        now = time.time()
        # XRP rank 1, SOL rank 2
        write_sell(self.journal, "XRP", 0.90, 10*60, now - 1000)
        write_sell(self.journal, "XRP", 0.90, 10*60, now - 500)
        write_sell(self.journal, "SOL", 0.50, 12*60, now - 1000)
        write_sell(self.journal, "SOL", 0.50, 12*60, now - 500)
        self.cm.record_win("SOL", 0.50, 720)
        size = self.cm.get_trade_size("SOL", CASH, 0.0, "neutral", "CALM")
        expected = round(TRADE_USD_CONFIG * 1.15, 2)
        self.assertAlmostEqual(size, expected, places=1,
            msg=f"Rank 2 after 1 win: expected ${expected}, got ${size}")

    def test_rank3_compounds_at_1_10(self):
        """Rank 3 win → next size = last * 1.10."""
        now = time.time()
        write_sell(self.journal, "XRP",  0.90, 10*60, now - 1000)
        write_sell(self.journal, "XRP",  0.90, 10*60, now - 500)
        write_sell(self.journal, "SOL",  0.70, 11*60, now - 1000)
        write_sell(self.journal, "SOL",  0.70, 11*60, now - 500)
        write_sell(self.journal, "LTC",  0.50, 12*60, now - 1000)
        write_sell(self.journal, "LTC",  0.50, 12*60, now - 500)
        self.cm.record_win("LTC", 0.50, 720)
        size = self.cm.get_trade_size("LTC", CASH, 0.0, "neutral", "CALM")
        expected = round(TRADE_USD_CONFIG * 1.10, 2)
        self.assertAlmostEqual(size, expected, places=1,
            msg=f"Rank 3 after 1 win: expected ${expected}, got ${size}")

    def test_per_token_cap_40pct(self):
        """Trade size never exceeds 40% of deployable cash."""
        self._seed_rank1("XRP")
        # Simulate many wins to push past cap
        for _ in range(10):
            self.cm.record_win("XRP", 0.90, 600)

        deployable = CASH * 0.90
        cap = deployable * 0.40
        size = self.cm.get_trade_size("XRP", CASH, 0.0, "neutral", "CALM")
        self.assertLessEqual(size, cap + 0.01,
            f"Trade size ${size:.2f} exceeds 40% cap ${cap:.2f}")

    def test_floor_is_baseline_when_cash_allows(self):
        """Trade size never goes below trade_usd_config when cash is sufficient."""
        size = self.cm.get_trade_size("XRP", CASH, 0.0, "neutral", "CALM")
        self.assertGreaterEqual(size, TRADE_USD_CONFIG)

    def test_global_60pct_streak_budget(self):
        """Two tokens compounding cannot together exceed 60% of deployable."""
        now = time.time()
        # XRP and SOL both ranked
        write_sell(self.journal, "XRP", 0.90, 10*60, now - 1000)
        write_sell(self.journal, "XRP", 0.90, 10*60, now - 500)
        write_sell(self.journal, "SOL", 0.80, 11*60, now - 1000)
        write_sell(self.journal, "SOL", 0.80, 11*60, now - 500)

        # Start streaks then push both to near cap
        self.cm.record_buy("XRP")
        self.cm.record_buy("SOL")
        for _ in range(8):
            self.cm.record_win("XRP", 0.90, 600)
        for _ in range(8):
            self.cm.record_win("SOL", 0.80, 660)

        xrp_size = self.cm.get_trade_size("XRP", CASH, 0.0, "neutral", "CALM")
        sol_size = self.cm.get_trade_size("SOL", CASH, 0.0, "neutral", "CALM")
        deployable = CASH * 0.90
        budget = deployable * 0.60

        self.assertLessEqual(xrp_size + sol_size, budget + 0.01,
            f"XRP(${xrp_size:.2f}) + SOL(${sol_size:.2f}) = "
            f"${xrp_size+sol_size:.2f} exceeds 60% budget ${budget:.2f}")


# ── Section 3: Streak Clock ───────────────────────────────────────────────────

class TestStreakClock(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.cm = make_cm(self.tmpdir)
        self.journal = os.path.join(self.tmpdir, "trade_journal.jsonl")

    def _seed_rank1(self, sym="XRP"):
        now = time.time()
        write_sell(self.journal, sym, 0.90, 10*60, now - 1000)
        write_sell(self.journal, sym, 0.90, 10*60, now - 500)

    def test_streak_clock_starts_on_first_buy(self):
        """streak_start_ts is None before first buy, set after."""
        self._seed_rank1()
        self.assertIsNone(self.cm.get_streak_start("XRP"),
            "No streak before first buy")
        self.cm.record_buy("XRP")
        self.assertIsNotNone(self.cm.get_streak_start("XRP"),
            "streak_start_ts must be set after first buy")

    def test_no_clock_without_buy(self):
        """Tokens with no active buy have no streak clock."""
        self.assertIsNone(self.cm.get_streak_start("SOL"))

    def test_streak_resets_after_3_hours(self):
        """After 3h elapsed, get_trade_size returns baseline."""
        self._seed_rank1()
        self.cm.record_win("XRP", 0.90, 600)
        self.cm.record_win("XRP", 0.90, 600)
        # Manually backdate streak start to 3h+ ago
        self.cm._state["XRP"]["streak_start_ts"] = time.time() - (3 * 3600 + 60)
        self.cm._save_state()

        size = self.cm.get_trade_size("XRP", CASH, 0.0, "neutral", "CALM")
        self.assertEqual(size, TRADE_USD_CONFIG,
            "After 3h streak, size must reset to baseline")

    def test_streak_clock_independent_per_token(self):
        """XRP and SOL have independent streak clocks."""
        now = time.time()
        write_sell(self.journal, "XRP", 0.90, 10*60, now - 500)
        write_sell(self.journal, "XRP", 0.90, 10*60, now - 400)
        write_sell(self.journal, "SOL", 0.80, 11*60, now - 500)
        write_sell(self.journal, "SOL", 0.80, 11*60, now - 400)

        self.cm.record_buy("XRP")
        time.sleep(0.01)
        self.cm.record_buy("SOL")

        xrp_start = self.cm.get_streak_start("XRP")
        sol_start = self.cm.get_streak_start("SOL")
        self.assertNotEqual(xrp_start, sol_start,
            "XRP and SOL streak clocks must be independent")


# ── Section 4: Reset Triggers ─────────────────────────────────────────────────

class TestResetTriggers(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.cm = make_cm(self.tmpdir)
        self.journal = os.path.join(self.tmpdir, "trade_journal.jsonl")

    def _compound_xrp(self, wins=3):
        now = time.time()
        write_sell(self.journal, "XRP", 0.90, 10*60, now - 1000)
        write_sell(self.journal, "XRP", 0.90, 10*60, now - 500)
        self.cm.record_buy("XRP")
        for _ in range(wins):
            self.cm.record_win("XRP", 0.90, 600)

    def test_daily_target_resets_all(self):
        """Hitting daily target resets all tokens to baseline."""
        self._compound_xrp(3)
        pre_size = self.cm.get_trade_size("XRP", CASH, 0.0, "neutral", "CALM")
        self.assertGreater(pre_size, TRADE_USD_CONFIG, "XRP should have compounded")

        self.cm.check_and_reset(daily_profit=DAILY_TARGET, btc_signal="neutral",
                                market_pulse="CALM")
        post_size = self.cm.get_trade_size("XRP", CASH, 0.0, "neutral", "CALM")
        self.assertEqual(post_size, TRADE_USD_CONFIG,
            "Daily target hit must reset XRP to baseline")

    def test_daily_target_not_yet_reached_no_reset(self):
        """Below daily target → no reset."""
        self._compound_xrp(3)
        pre_size = self.cm.get_trade_size("XRP", CASH, 0.0, "neutral", "CALM")
        self.cm.check_and_reset(daily_profit=DAILY_TARGET - 1,
                                btc_signal="neutral", market_pulse="CALM")
        post_size = self.cm.get_trade_size("XRP", CASH, 0.0, "neutral", "CALM")
        self.assertGreater(post_size, TRADE_USD_CONFIG,
            "Below target: should NOT reset")

    def test_btc_crash_resets_all(self):
        """btc_signal=crash resets all tokens."""
        self._compound_xrp(3)
        self.cm.check_and_reset(daily_profit=0.0, btc_signal="crash",
                                market_pulse="CALM")
        size = self.cm.get_trade_size("XRP", CASH, 0.0, "neutral", "CALM")
        self.assertEqual(size, TRADE_USD_CONFIG,
            "BTC crash must reset XRP to baseline")

    def test_market_pulse_crash_resets_all(self):
        """market_pulse=CRASH resets all tokens."""
        self._compound_xrp(3)
        self.cm.check_and_reset(daily_profit=0.0, btc_signal="neutral",
                                market_pulse="CRASH")
        size = self.cm.get_trade_size("XRP", CASH, 0.0, "neutral", "CALM")
        self.assertEqual(size, TRADE_USD_CONFIG,
            "Market pulse CRASH must reset XRP to baseline")

    def test_reset_all_clears_streak_start(self):
        """After reset, streak_start_ts is None."""
        self._compound_xrp(3)
        self.cm.reset_all(reason="test")
        self.assertIsNone(self.cm.get_streak_start("XRP"),
            "reset_all must clear streak clock")

    def test_reset_all_multiple_tokens(self):
        """reset_all resets every token, not just one."""
        now = time.time()
        for sym in ("XRP", "SOL", "LTC"):
            write_sell(self.journal, sym, 0.90, 10*60, now - 1000)
            write_sell(self.journal, sym, 0.90, 10*60, now - 500)
            self.cm.record_buy(sym)
            self.cm.record_win(sym, 0.90, 600)
            self.cm.record_win(sym, 0.90, 600)

        self.cm.reset_all(reason="test")
        for sym in ("XRP", "SOL", "LTC"):
            size = self.cm.get_trade_size(sym, CASH, 0.0, "neutral", "CALM")
            self.assertEqual(size, TRADE_USD_CONFIG,
                f"{sym} should be reset to baseline after reset_all")

    def test_no_negative_daily_profit_trigger(self):
        """Negative daily profit does NOT trigger reset (bot never loses)."""
        self._compound_xrp(3)
        pre_size = self.cm.get_trade_size("XRP", CASH, 0.0, "neutral", "CALM")
        # This condition was removed — negative profit impossible in design
        self.cm.check_and_reset(daily_profit=-5.0, btc_signal="neutral",
                                market_pulse="CALM")
        post_size = self.cm.get_trade_size("XRP", CASH, 0.0, "neutral", "CALM")
        self.assertEqual(pre_size, post_size,
            "Negative daily profit must NOT trigger reset (invalid condition)")


# ── Section 5: State Persistence ─────────────────────────────────────────────

class TestStatePersistence(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.journal = os.path.join(self.tmpdir, "trade_journal.jsonl")
        self.state   = os.path.join(self.tmpdir, "capital_state.json")

    def test_state_survives_restart(self):
        """State persisted to disk survives CapitalManager restart."""
        now = time.time()
        write_sell(self.journal, "XRP", 0.90, 10*60, now - 1000)
        write_sell(self.journal, "XRP", 0.90, 10*60, now - 500)

        cm1 = CapitalManager(self.journal, self.state, TRADE_USD_CONFIG, DAILY_TARGET)
        cm1.record_buy("XRP")
        cm1.record_win("XRP", 0.90, 600)
        cm1.record_win("XRP", 0.90, 600)
        size_before = cm1.get_trade_size("XRP", CASH, 0.0, "neutral", "CALM")

        # Simulate restart
        cm2 = CapitalManager(self.journal, self.state, TRADE_USD_CONFIG, DAILY_TARGET)
        size_after = cm2.get_trade_size("XRP", CASH, 0.0, "neutral", "CALM")

        self.assertAlmostEqual(size_before, size_after, places=1,
            msg="Trade size must persist across restart")

    def test_rank_not_stored_in_state_file(self):
        """Rank is dynamic — must not appear in the persisted state file."""
        now = time.time()
        write_sell(self.journal, "XRP", 0.90, 10*60, now - 1000)
        write_sell(self.journal, "XRP", 0.90, 10*60, now - 500)
        cm = CapitalManager(self.journal, self.state, TRADE_USD_CONFIG, DAILY_TARGET)
        cm.record_win("XRP", 0.90, 600)

        with open(self.state) as f:
            state = json.load(f)
        for sym, data in state.items():
            self.assertNotIn("rank", data,
                f"'rank' must not be persisted in state for {sym}")

    def test_fresh_state_file_created_if_missing(self):
        """CapitalManager creates state file on first use."""
        self.assertFalse(os.path.exists(self.state))
        cm = CapitalManager(self.journal, self.state, TRADE_USD_CONFIG, DAILY_TARGET)
        cm.record_win("XRP", 0.90, 600)
        self.assertTrue(os.path.exists(self.state),
            "State file must be created automatically")


# ── Section 6: Integration Tests ─────────────────────────────────────────────

class TestIntegration(unittest.TestCase):
    """
    Full end-to-end scenarios — multi-token, multi-win streaks.
    No mocking. Uses real CapitalManager logic.
    """

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.cm = make_cm(self.tmpdir)
        self.journal = os.path.join(self.tmpdir, "trade_journal.jsonl")

    def test_integration_xrp_4_win_streak_compounds_to_cap(self):
        """
        XRP wins 4 times as Rank 1.
        Expected: $20 → $25 → $31.25 → $39.06 → capped at 40% of $180 ($72).
        With $200 cash: deployable=$180, cap=$72. XRP hits ~$39 then $48, never past $72.
        """
        now = time.time()
        write_sell(self.journal, "XRP", 0.90, 10*60, now - 1000)
        write_sell(self.journal, "XRP", 0.90, 10*60, now - 500)

        self.cm.record_buy("XRP")
        sizes = [self.cm.get_trade_size("XRP", CASH, 0.0, "neutral", "CALM")]

        for i in range(4):
            self.cm.record_win("XRP", 0.90, 600)
            sizes.append(self.cm.get_trade_size("XRP", CASH, 0.0, "neutral", "CALM"))

        deployable = CASH * 0.90
        cap = deployable * 0.40

        # Each size must be >= previous (only grows)
        for i in range(1, len(sizes)):
            self.assertGreaterEqual(sizes[i], sizes[i-1],
                f"Size must not decrease: {sizes[i-1]:.2f} → {sizes[i]:.2f}")

        # None exceed cap
        for s in sizes:
            self.assertLessEqual(s, cap + 0.01,
                f"Size ${s:.2f} exceeds 40% cap ${cap:.2f}")

        print(f"\n  XRP 4-win streak sizes: {[f'${s:.2f}' for s in sizes]}")

    def test_integration_two_tokens_streak_budget_respected(self):
        """
        XRP (Rank 1) and SOL (Rank 2) both compound.
        Together must not exceed 60% of deployable.
        """
        now = time.time()
        write_sell(self.journal, "XRP", 0.90, 10*60, now - 1000)
        write_sell(self.journal, "XRP", 0.90, 10*60, now - 500)
        write_sell(self.journal, "SOL", 0.70, 12*60, now - 1000)
        write_sell(self.journal, "SOL", 0.70, 12*60, now - 500)

        self.cm.record_buy("XRP")
        self.cm.record_buy("SOL")

        for _ in range(6):
            self.cm.record_win("XRP", 0.90, 600)
            self.cm.record_win("SOL", 0.70, 720)

        xrp = self.cm.get_trade_size("XRP", CASH, 0.0, "neutral", "CALM")
        sol = self.cm.get_trade_size("SOL", CASH, 0.0, "neutral", "CALM")
        deployable = CASH * 0.90
        budget = deployable * 0.60

        self.assertLessEqual(xrp + sol, budget + 0.01,
            f"XRP(${xrp:.2f}) + SOL(${sol:.2f}) = ${xrp+sol:.2f} "
            f"exceeds 60% budget ${budget:.2f}")
        print(f"\n  Two-token streak: XRP=${xrp:.2f} SOL=${sol:.2f} "
              f"total=${xrp+sol:.2f} budget=${budget:.2f}")

    def test_integration_crash_resets_mid_streak(self):
        """
        XRP is mid-streak at $31. Crash fires. Size drops to $20.
        Next win does NOT compound from $31 — starts fresh from $20.
        """
        now = time.time()
        write_sell(self.journal, "XRP", 0.90, 10*60, now - 1000)
        write_sell(self.journal, "XRP", 0.90, 10*60, now - 500)

        self.cm.record_buy("XRP")
        self.cm.record_win("XRP", 0.90, 600)
        self.cm.record_win("XRP", 0.90, 600)
        mid_streak = self.cm.get_trade_size("XRP", CASH, 0.0, "neutral", "CALM")
        self.assertGreater(mid_streak, TRADE_USD_CONFIG, "Should be compounding")

        # Crash fires
        self.cm.check_and_reset(daily_profit=0.0, btc_signal="crash",
                                market_pulse="CALM")
        after_crash = self.cm.get_trade_size("XRP", CASH, 0.0, "neutral", "CALM")
        self.assertEqual(after_crash, TRADE_USD_CONFIG,
            "After crash reset, XRP must return to baseline $20")

        # Win after reset — should start compounding from $20, not from $31
        self.cm.record_buy("XRP")
        self.cm.record_win("XRP", 0.90, 600)
        after_win = self.cm.get_trade_size("XRP", CASH, 0.0, "neutral", "CALM")
        expected = round(TRADE_USD_CONFIG * 1.25, 2)
        self.assertAlmostEqual(after_win, expected, places=1,
            msg=f"After reset+win, expected ${expected} not ${after_win:.2f}")
        print(f"\n  Crash reset: mid=${mid_streak:.2f} → after_crash=$20 "
              f"→ after_win=${after_win:.2f}")

    def test_integration_daily_target_then_new_cycle(self):
        """
        Hit daily target → reset. Next buy starts fresh streak from $20.
        """
        now = time.time()
        write_sell(self.journal, "XRP", 0.90, 10*60, now - 1000)
        write_sell(self.journal, "XRP", 0.90, 10*60, now - 500)

        self.cm.record_buy("XRP")
        self.cm.record_win("XRP", 0.90, 600)
        self.cm.record_win("XRP", 0.90, 600)

        # Daily target hit
        self.cm.check_and_reset(daily_profit=DAILY_TARGET, btc_signal="neutral",
                                market_pulse="CALM")
        reset_size = self.cm.get_trade_size("XRP", CASH, 0.0, "neutral", "CALM")
        self.assertEqual(reset_size, TRADE_USD_CONFIG)

        # New buy — fresh streak
        self.cm.record_buy("XRP")
        self.cm.record_win("XRP", 0.90, 600)
        new_size = self.cm.get_trade_size("XRP", CASH, 0.0, "neutral", "CALM")
        expected = round(TRADE_USD_CONFIG * 1.25, 2)
        self.assertAlmostEqual(new_size, expected, places=1,
            msg="New cycle after reset should compound fresh from $20")

    def test_integration_unranked_token_never_compounds(self):
        """
        Token with insufficient journal history stays flat at $20 regardless of wins.
        """
        # No journal entries for ATOM — stays unranked
        self.cm.record_buy("ATOM")
        for _ in range(5):
            self.cm.record_win("ATOM", 0.50, 600)
        size = self.cm.get_trade_size("ATOM", CASH, 0.0, "neutral", "CALM")
        self.assertEqual(size, TRADE_USD_CONFIG,
            "Unranked token must never compound")

    def test_integration_3h_streak_timeout(self):
        """
        Streak older than 3h resets even without explicit reset call.
        """
        now = time.time()
        write_sell(self.journal, "XRP", 0.90, 10*60, now - 1000)
        write_sell(self.journal, "XRP", 0.90, 10*60, now - 500)

        self.cm.record_buy("XRP")
        self.cm.record_win("XRP", 0.90, 600)
        self.cm.record_win("XRP", 0.90, 600)

        # Backdate streak to 3h+ ago
        self.cm._state["XRP"]["streak_start_ts"] = time.time() - (3*3600 + 120)
        self.cm._save_state()

        size = self.cm.get_trade_size("XRP", CASH, 0.0, "neutral", "CALM")
        self.assertEqual(size, TRADE_USD_CONFIG,
            "3h streak timeout must reset to baseline without explicit reset call")

    def test_integration_rank_changes_mid_streak(self):
        """
        XRP starts as Rank 1. SOL overtakes. XRP drops to Rank 2.
        XRP's NEXT WIN should compound at ×1.15, not ×1.25.
        Rank change takes effect on the next record_win call, not on get_trade_size read.
        """
        now = time.time()
        # Initial: XRP rank 1
        write_sell(self.journal, "XRP", 0.90, 10*60, now - 1000)
        write_sell(self.journal, "XRP", 0.90, 10*60, now - 500)

        self.cm.record_buy("XRP")
        self.cm.record_win("XRP", 0.90, 600)
        base_size = self.cm.get_trade_size("XRP", CASH, 0.0, "neutral", "CALM")
        # base_size = $20 * 1.25 = $25 (Rank 1 applied)

        # SOL overtakes — add more recent, higher profit/min entries for SOL
        write_sell(self.journal, "SOL", 1.50, 5*60, now - 100)
        write_sell(self.journal, "SOL", 1.50, 5*60, now - 50)

        # Verify XRP is now Rank 2
        ranks = self.cm.get_ranks()
        self.assertEqual(ranks.get("SOL"), 1, "SOL should now be Rank 1")
        self.assertEqual(ranks.get("XRP"), 2, "XRP should now be Rank 2")

        # Next win uses Rank 2 multiplier (×1.15)
        self.cm.record_win("XRP", 0.90, 600)
        size_after_rank_change = self.cm.get_trade_size("XRP", CASH, 0.0, "neutral", "CALM")

        # Rank 1 would give: $25 * 1.25 = $31.25
        # Rank 2 should give: $25 * 1.15 = $28.75
        rank1_expected = round(base_size * 1.25, 2)
        rank2_expected = round(base_size * 1.15, 2)

        self.assertAlmostEqual(size_after_rank_change, rank2_expected, places=1,
            msg=f"XRP as Rank2 expected ${rank2_expected}, got ${size_after_rank_change:.2f} "
                f"(Rank1 would be ${rank1_expected})")
        self.assertNotEqual(size_after_rank_change, rank1_expected,
            "XRP must NOT use Rank 1 multiplier after dropping to Rank 2")
        print(f"\n  Rank change: base=${base_size:.2f} "
              f"Rank1-would-be=${rank1_expected:.2f} "
              f"Rank2-actual=${size_after_rank_change:.2f}")


# ── Section 7: Smoke Test — All Tradeable Tokens ─────────────────────────────

class TestAllTradeableTokens(unittest.TestCase):
    """
    Smoke test: capital_manager must work for every token in tokens.txt
    without error, returning a valid trade size.
    """

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.cm = make_cm(self.tmpdir)

    def test_all_tradeable_tokens_return_valid_size(self):
        """Every tradeable token returns a valid trade size (no crash, no zero)."""
        try:
            sys.path.insert(0, "/Users/pramod/Documents/bot")
            from tokens_config import TRADEABLE_SYMBOLS
        except ImportError:
            # Fallback if running without bot folder — use known list
            TRADEABLE_SYMBOLS = [
                "HBAR","THETA","FET","UNI","NEAR","ATOM","RENDER","ALGO","APT",
                "ADA","XLM","SOL","DOGE","AVAX","LINK","SUI",
                "XRP","DOT","LTC","ICP",
                "FTM","LDO","FLOW","KAVA","PENGU",
            ]

        errors = []
        for sym in TRADEABLE_SYMBOLS:
            try:
                size = self.cm.get_trade_size(sym, CASH, 0.0, "neutral", "CALM")
                if size < 5.0:
                    errors.append(f"{sym}: size too small ${size:.2f}")
                if size > CASH:
                    errors.append(f"{sym}: size ${size:.2f} > available cash ${CASH}")
            except Exception as e:
                errors.append(f"{sym}: raised exception — {e}")

        self.assertEqual(errors, [],
            "All tradeable tokens must return valid size:\n" +
            "\n".join(errors))

    def test_all_tradeable_tokens_unranked_get_baseline(self):
        """With empty journal, every tradeable token gets exactly trade_usd_config."""
        try:
            sys.path.insert(0, "/Users/pramod/Documents/bot")
            from tokens_config import TRADEABLE_SYMBOLS
        except ImportError:
            TRADEABLE_SYMBOLS = [
                "HBAR","THETA","FET","UNI","NEAR","ATOM","RENDER","ALGO","APT",
                "ADA","XLM","SOL","DOGE","AVAX","LINK","SUI",
                "XRP","DOT","LTC","ICP",
                "FTM","LDO","FLOW","KAVA","PENGU",
            ]

        wrong = []
        for sym in TRADEABLE_SYMBOLS:
            size = self.cm.get_trade_size(sym, CASH, 0.0, "neutral", "CALM")
            if size != TRADE_USD_CONFIG:
                wrong.append(f"{sym}: got ${size:.2f} expected ${TRADE_USD_CONFIG}")

        self.assertEqual(wrong, [],
            "Empty journal — all tokens must return baseline:\n" +
            "\n".join(wrong))


# ── Section 8: Edge Cases ─────────────────────────────────────────────────────

class TestEdgeCases(unittest.TestCase):
    """
    Edge cases not covered by earlier sections:
      - Exact compound sequence values
      - Double-buy idempotency (streak clock not reset on 2nd buy)
      - Low-cash guard (size capped at 95% of cash)
      - Win without prior buy never starts streak clock
      - Zero / negative profit win still counts toward consecutive_wins
    """

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.cm = make_cm(self.tmpdir)
        self.journal = os.path.join(self.tmpdir, "trade_journal.jsonl")

    def _seed_rank1(self, sym="XRP"):
        now = time.time()
        write_sell(self.journal, sym, 0.90, 10*60, now - 1000)
        write_sell(self.journal, sym, 0.90, 10*60, now - 500)

    def test_exact_compound_sequence_rank1(self):
        """
        Rank 1 ×1.25 per win gives exact values:
          Win 0 → $20.00 (baseline, no wins yet)
          Win 1 → $25.00
          Win 2 → $31.25
          Win 3 → $39.06
        """
        self._seed_rank1("XRP")
        self.cm.record_buy("XRP")

        expected = [20.00, 25.00, 31.25, 39.06]
        for i, exp in enumerate(expected):
            size = self.cm.get_trade_size("XRP", CASH, 0.0, "neutral", "CALM")
            self.assertAlmostEqual(size, exp, places=1,
                msg=f"After {i} wins: expected ${exp:.2f}, got ${size:.2f}")
            if i < len(expected) - 1:
                self.cm.record_win("XRP", 0.90, 600)

    def test_double_buy_does_not_reset_streak_clock(self):
        """
        Calling record_buy twice for the same token must NOT reset the streak clock.
        The original timestamp is preserved.
        """
        self._seed_rank1("XRP")
        self.cm.record_buy("XRP")
        t1 = self.cm.get_streak_start("XRP")
        time.sleep(0.05)
        self.cm.record_buy("XRP")   # second call — must be no-op
        t2 = self.cm.get_streak_start("XRP")
        self.assertEqual(t1, t2,
            "Second record_buy must not overwrite the original streak_start_ts")

    def test_low_cash_size_capped_at_95pct(self):
        """
        When available cash is very small (e.g. $22), trade size must not exceed
        95% of cash (the 95% guard in get_trade_size).
        """
        self._seed_rank1("XRP")
        self.cm.record_buy("XRP")
        for _ in range(3):
            self.cm.record_win("XRP", 0.90, 600)
        # After 3 wins: size would be $39.06 — but cash is only $22
        tiny_cash = 22.0
        size = self.cm.get_trade_size("XRP", tiny_cash, 0.0, "neutral", "CALM")
        self.assertLessEqual(size, tiny_cash * 0.95 + 0.01,
            f"Size ${size:.2f} exceeds 95% of tiny cash ${tiny_cash * 0.95:.2f}")

    def test_win_without_buy_does_not_start_streak_clock(self):
        """
        record_win called before any record_buy must not set streak_start_ts.
        The streak clock is only started by record_buy.
        """
        self._seed_rank1("XRP")
        self.cm.record_win("XRP", 0.90, 600)   # win before any buy
        self.assertIsNone(self.cm.get_streak_start("XRP"),
            "record_win must not start the streak clock — only record_buy does")

    def test_consecutive_wins_counter_increments(self):
        """
        consecutive_wins in state increments by 1 for each record_win call.
        """
        self._seed_rank1("XRP")
        self.cm.record_buy("XRP")
        for expected_wins in range(1, 5):
            self.cm.record_win("XRP", 0.90, 600)
            actual = self.cm._state["XRP"]["consecutive_wins"]
            self.assertEqual(actual, expected_wins,
                f"Expected consecutive_wins={expected_wins}, got {actual}")

    def test_reset_clears_consecutive_wins(self):
        """
        reset_all must zero out consecutive_wins so the next streak starts fresh.
        """
        self._seed_rank1("XRP")
        self.cm.record_buy("XRP")
        self.cm.record_win("XRP", 0.90, 600)
        self.cm.record_win("XRP", 0.90, 600)
        self.assertGreater(self.cm._state["XRP"]["consecutive_wins"], 0)

        self.cm.reset_all(reason="test")
        self.assertEqual(self.cm._state["XRP"]["consecutive_wins"], 0,
            "reset_all must zero consecutive_wins")

    def test_corrupted_state_file_falls_back_to_empty(self):
        """
        If capital_state.json is corrupt JSON, CapitalManager starts with empty state
        rather than crashing.
        """
        state_path = os.path.join(self.tmpdir, "capital_state.json")
        with open(state_path, "w") as f:
            f.write("{corrupt json{{")  # deliberately invalid

        # Should not raise
        cm = CapitalManager(
            journal_file=os.path.join(self.tmpdir, "trade_journal.jsonl"),
            state_file=state_path,
            trade_usd_config=TRADE_USD_CONFIG,
            daily_target=DAILY_TARGET,
        )
        size = cm.get_trade_size("XRP", CASH, 0.0, "neutral", "CALM")
        self.assertEqual(size, TRADE_USD_CONFIG,
            "Corrupt state file must gracefully fall back to baseline")


# ── Run ───────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    unittest.main(verbosity=2)
