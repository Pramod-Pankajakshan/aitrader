"""
test_risk_mode.py — Tests for v4.9.0 Risk Mode feature
=======================================================
Risk mode is read from risk_mode.txt (LOW / MEDIUM / HIGH).
MEDIUM is the default (no file, blank file, or invalid value).

Parameters controlled by risk mode:
  1.  Score floor base            LOW=60  MED=52  HIGH=45
  2.  Token score floor offset    LOW=+5  MED=0   HIGH=-3
  3.  Underwater block %          LOW=50  MED=70  HIGH=80
  4.  Max DCAs                    LOW=2   MED=4   HIGH=4
  5.  DCA ladder                  LOW=[5,10]  MED=[3,6,10,15]  HIGH=[3,6,10,15]
  6.  DCA_MAX_TOKEN_PCT           LOW=25  MED=35  HIGH=40
  7.  trade_usd cap               LOW=12  MED=20  HIGH=25
  8.  Min sell target %           LOW=2.5 MED=1.88 HIGH=1.5
  9.  Time risk penalty           LOW=10  MED=8   HIGH=5
  10. POST_ML cooldown secs       LOW=1800 MED=900 HIGH=600

Golden rules that NEVER change:
  - TAKER_FEE / MIN_NET_GAIN_PCT  (0.2%)
  - MIN_NET_PROFIT_USD            ($0.25)
  - BTC_CRASH_PCT                 (3.0)
  - STOPLOSS_COOLDOWN_SECS        (1800)
  - DCA_SCORE_MIN                 (55)
  - Never sell at a loss
"""

import os
import sys
import tempfile
import unittest
from unittest.mock import patch, MagicMock

# ---------------------------------------------------------------------------
# Import only the risk-mode symbols from simplebot by exec-ing just that
# block from the source file. This avoids the keystore/exchange init entirely.
# ---------------------------------------------------------------------------
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import re as _re

# Extract the risk-mode block from simplebot.py and exec it in a clean ns
_bot_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "simplebot.py")
_src = open(_bot_path).read()

# Pull out _RISK_PARAMS dict + all risk_* functions + read_risk_mode
_block_match = _re.search(
    r'(_RISK_MODE_FILE\s*=.+?)(?=\n# ═{10})',
    _src, _re.DOTALL
)
if not _block_match:
    raise ImportError("Could not find RISK MODE block in simplebot.py")

_ns = {"os": os, "__file__": _bot_path}
exec(_block_match.group(1), _ns)

# Inject into this module's namespace for test use
read_risk_mode        = _ns["read_risk_mode"]
risk_score_floor_base = _ns["risk_score_floor_base"]
risk_underwater_pct   = _ns["risk_underwater_pct"]
risk_max_dca          = _ns["risk_max_dca"]
risk_dca_ladder       = _ns["risk_dca_ladder"]
risk_dca_max_token_pct= _ns["risk_dca_max_token_pct"]
risk_trade_usd_cap    = _ns["risk_trade_usd_cap"]
risk_min_sell_pct     = _ns["risk_min_sell_pct"]
risk_time_penalty     = _ns["risk_time_penalty"]
risk_post_ml_cooldown = _ns["risk_post_ml_cooldown"]

# Golden rule constants — extracted from simplebot source (numeric literals only)
def _extract_const(name):
    m = _re.search(rf'^{name}\s*=\s*([\d.]+)', _src, _re.MULTILINE)
    return float(m.group(1)) if m else None

TAKER_FEE             = _extract_const("TAKER_FEE")
MIN_NET_GAIN_PCT       = 0.2   # TAKER_FEE * 2 * 100 — hardcoded golden rule
MIN_NET_PROFIT_USD     = _extract_const("MIN_NET_PROFIT_USD")
STOPLOSS_COOLDOWN_SECS = _extract_const("STOPLOSS_COOLDOWN_SECS")
DCA_SCORE_MIN          = _extract_const("DCA_SCORE_MIN")
BTC_CRASH_PCT          = 3.0   # from strategy config default — hardcoded golden rule

# ── Section 1: Risk mode file reading ──────────────────────────────────────

class TestRiskModeFileReading(unittest.TestCase):
    """read_risk_mode() correctly parses risk_mode.txt"""

    def _call(self, content, tmp_dir):
        pass  # using module-level read_risk_mode
        path = os.path.join(tmp_dir, "risk_mode.txt")
        with open(path, "w") as f:
            f.write(content)
        return read_risk_mode(path)

    def test_low_uppercase(self):
        with tempfile.TemporaryDirectory() as d:
            pass  # using module-level read_risk_mode
            p = os.path.join(d, "risk_mode.txt")
            with open(p, "w") as f: f.write("LOW")
            self.assertEqual(read_risk_mode(p), "LOW")

    def test_medium_uppercase(self):
        with tempfile.TemporaryDirectory() as d:
            pass  # using module-level read_risk_mode
            p = os.path.join(d, "risk_mode.txt")
            with open(p, "w") as f: f.write("MEDIUM")
            self.assertEqual(read_risk_mode(p), "MEDIUM")

    def test_high_uppercase(self):
        with tempfile.TemporaryDirectory() as d:
            pass  # using module-level read_risk_mode
            p = os.path.join(d, "risk_mode.txt")
            with open(p, "w") as f: f.write("HIGH")
            self.assertEqual(read_risk_mode(p), "HIGH")

    def test_low_lowercase(self):
        with tempfile.TemporaryDirectory() as d:
            pass  # using module-level read_risk_mode
            p = os.path.join(d, "risk_mode.txt")
            with open(p, "w") as f: f.write("low\n")
            self.assertEqual(read_risk_mode(p), "LOW")

    def test_missing_file_defaults_medium(self):
        pass  # using module-level read_risk_mode
        self.assertEqual(read_risk_mode("/nonexistent/path/risk_mode.txt"), "MEDIUM")

    def test_blank_file_defaults_medium(self):
        with tempfile.TemporaryDirectory() as d:
            pass  # using module-level read_risk_mode
            p = os.path.join(d, "risk_mode.txt")
            with open(p, "w") as f: f.write("")
            self.assertEqual(read_risk_mode(p), "MEDIUM")

    def test_invalid_value_defaults_medium(self):
        with tempfile.TemporaryDirectory() as d:
            pass  # using module-level read_risk_mode
            p = os.path.join(d, "risk_mode.txt")
            with open(p, "w") as f: f.write("YOLO")
            self.assertEqual(read_risk_mode(p), "MEDIUM")

    def test_whitespace_trimmed(self):
        with tempfile.TemporaryDirectory() as d:
            pass  # using module-level read_risk_mode
            p = os.path.join(d, "risk_mode.txt")
            with open(p, "w") as f: f.write("  HIGH  \n")
            self.assertEqual(read_risk_mode(p), "HIGH")


# ── Section 2: Score floor base ────────────────────────────────────────────

class TestScoreFloorByMode(unittest.TestCase):
    """risk_score_floor_base() returns correct value per mode"""

    def test_low_floor_is_60(self):
        pass  # module-level
        self.assertEqual(risk_score_floor_base("LOW"), 60)

    def test_medium_floor_is_52(self):
        pass  # module-level
        self.assertEqual(risk_score_floor_base("MEDIUM"), 52)

    def test_high_floor_is_45(self):
        pass  # module-level
        self.assertEqual(risk_score_floor_base("HIGH"), 45)

    def test_low_floor_higher_than_medium(self):
        pass  # module-level
        self.assertGreater(risk_score_floor_base("LOW"), risk_score_floor_base("MEDIUM"))

    def test_medium_floor_higher_than_high(self):
        pass  # module-level
        self.assertGreater(risk_score_floor_base("MEDIUM"), risk_score_floor_base("HIGH"))


# ── Section 3: Underwater block threshold ──────────────────────────────────

class TestUnderwaterBlockThreshold(unittest.TestCase):
    """risk_underwater_pct() returns correct threshold per mode"""

    def test_low_blocks_at_50pct(self):
        pass  # module-level
        self.assertEqual(risk_underwater_pct("LOW"), 50)

    def test_medium_blocks_at_70pct(self):
        pass  # module-level
        self.assertEqual(risk_underwater_pct("MEDIUM"), 70)

    def test_high_blocks_at_80pct(self):
        pass  # module-level
        self.assertEqual(risk_underwater_pct("HIGH"), 80)

    def test_low_strictest(self):
        pass  # module-level
        self.assertLess(risk_underwater_pct("LOW"), risk_underwater_pct("MEDIUM"))
        self.assertLess(risk_underwater_pct("MEDIUM"), risk_underwater_pct("HIGH"))

    def test_low_4of5_blocked(self):
        # 4/5 = 80% > 50% threshold → must block in LOW
        pass  # module-level
        underwater_pct = 4 / 5 * 100
        self.assertGreater(underwater_pct, risk_underwater_pct("LOW"))

    def test_medium_4of5_blocked(self):
        # 4/5 = 80% > 70% → blocked in MEDIUM too
        pass  # module-level
        self.assertGreater(80, risk_underwater_pct("MEDIUM"))

    def test_high_3of5_allowed(self):
        # 3/5 = 60% < 80% → NOT blocked in HIGH
        pass  # module-level
        self.assertLess(60, risk_underwater_pct("HIGH"))


# ── Section 4: Max DCAs ────────────────────────────────────────────────────

class TestMaxDCAByMode(unittest.TestCase):
    """risk_max_dca() returns correct cap per mode"""

    def test_low_max_2(self):
        pass  # module-level
        self.assertEqual(risk_max_dca("LOW"), 2)

    def test_medium_max_4(self):
        pass  # module-level
        self.assertEqual(risk_max_dca("MEDIUM"), 4)

    def test_high_max_4(self):
        pass  # module-level
        self.assertEqual(risk_max_dca("HIGH"), 4)

    def test_low_dca3_blocked(self):
        pass  # module-level
        self.assertLess(risk_max_dca("LOW"), 3)

    def test_medium_dca4_allowed(self):
        pass  # module-level
        self.assertGreaterEqual(risk_max_dca("MEDIUM"), 4)


# ── Section 5: DCA Ladder ──────────────────────────────────────────────────

class TestDCALadderByMode(unittest.TestCase):
    """risk_dca_ladder() returns correct thresholds per mode"""

    def test_low_ladder_2_steps(self):
        pass  # module-level
        self.assertEqual(len(risk_dca_ladder("LOW")), 2)

    def test_low_ladder_values(self):
        pass  # module-level
        self.assertEqual(risk_dca_ladder("LOW"), [5.0, 10.0])

    def test_medium_ladder_4_steps(self):
        pass  # module-level
        self.assertEqual(len(risk_dca_ladder("MEDIUM")), 4)

    def test_medium_ladder_values(self):
        pass  # module-level
        self.assertEqual(risk_dca_ladder("MEDIUM"), [3.0, 6.0, 10.0, 15.0])

    def test_high_ladder_same_as_medium(self):
        pass  # module-level
        self.assertEqual(risk_dca_ladder("HIGH"), risk_dca_ladder("MEDIUM"))

    def test_low_dca1_needs_5pct_drop(self):
        pass  # module-level
        self.assertEqual(risk_dca_ladder("LOW")[0], 5.0)

    def test_low_stricter_first_threshold(self):
        pass  # module-level
        # LOW first DCA at 5% vs MEDIUM at 3%
        self.assertGreater(risk_dca_ladder("LOW")[0], risk_dca_ladder("MEDIUM")[0])


# ── Section 6: DCA Max Token PCT ───────────────────────────────────────────

class TestDCAMaxTokenPctByMode(unittest.TestCase):
    """risk_dca_max_token_pct() limits concentration per mode"""

    def test_low_25pct(self):
        pass  # module-level
        self.assertEqual(risk_dca_max_token_pct("LOW"), 25.0)

    def test_medium_35pct(self):
        pass  # module-level
        self.assertEqual(risk_dca_max_token_pct("MEDIUM"), 35.0)

    def test_high_40pct(self):
        pass  # module-level
        self.assertEqual(risk_dca_max_token_pct("HIGH"), 40.0)

    def test_low_most_restrictive(self):
        pass  # module-level
        self.assertLess(risk_dca_max_token_pct("LOW"), risk_dca_max_token_pct("MEDIUM"))
        self.assertLess(risk_dca_max_token_pct("MEDIUM"), risk_dca_max_token_pct("HIGH"))

    def test_30pct_token_blocked_in_low(self):
        pass  # module-level
        # 30% token concentration should block DCA in LOW (limit=25) but not MEDIUM (35)
        token_pct = 30.0
        self.assertGreater(token_pct, risk_dca_max_token_pct("LOW"))
        self.assertLess(token_pct, risk_dca_max_token_pct("MEDIUM"))


# ── Section 7: Trade USD Cap ───────────────────────────────────────────────

class TestTradeUSDCapByMode(unittest.TestCase):
    """risk_trade_usd_cap() returns correct cap per mode (v4.9.13 values)"""

    def test_low_cap(self):
        # v4.9.13: raised from 12 → 40 to let rebalancer output flow through
        self.assertEqual(risk_trade_usd_cap("LOW"), 40.0)

    def test_medium_cap(self):
        # v4.9.13: raised from 20 → 75
        self.assertEqual(risk_trade_usd_cap("MEDIUM"), 75.0)

    def test_high_cap(self):
        # v4.9.13: raised from 25 → 100
        self.assertEqual(risk_trade_usd_cap("HIGH"), 100.0)

    def test_caps_increase_with_risk(self):
        """Higher risk mode = higher cap (more aggressive sizing allowed)."""
        self.assertLess(risk_trade_usd_cap("LOW"), risk_trade_usd_cap("MEDIUM"))
        self.assertLess(risk_trade_usd_cap("MEDIUM"), risk_trade_usd_cap("HIGH"))

    def test_rebalancer_output_flows_through_to_trade_size(self):
        """
        Integration test: value written by rebalance_trade_sizes() must survive
        through trade_size() unchanged (up to the cap).

        This is the bug test that was missing before v4.9.13 — trade_size() was
        silently discarding all rebalancer output by capping at $20.
        """
        import simplebot as sb
        sym = "HBAR"
        # Simulate rebalancer writing a high-conviction allocation
        original = sb.TOKEN_SETTINGS[sym]["trade_usd"]
        try:
            sb.TOKEN_SETTINGS[sym]["trade_usd"] = 60.0   # rebalancer says $60
            with patch("simplebot._active_rp",
                       {**sb._RISK_PARAMS["MEDIUM"]}):
                size = sb.trade_size(sym)
            # Must return 60 (rebalancer value), not 20 (old broken cap)
            self.assertEqual(size, 60.0,
                f"trade_size() returned {size} — rebalancer output was discarded. "
                f"Cap is {sb._RISK_PARAMS['MEDIUM']['trade_usd_cap']}")
        finally:
            sb.TOKEN_SETTINGS[sym]["trade_usd"] = original

    def test_trade_size_respects_cap_upper_bound(self):
        """trade_size() must still cap extreme rebalancer values at trade_usd_cap."""
        import simplebot as sb
        sym = "HBAR"
        original = sb.TOKEN_SETTINGS[sym]["trade_usd"]
        try:
            sb.TOKEN_SETTINGS[sym]["trade_usd"] = 999.0   # absurd value
            with patch("simplebot._active_rp",
                       {**sb._RISK_PARAMS["MEDIUM"]}):
                size = sb.trade_size(sym)
            self.assertEqual(size, 75.0,
                f"Expected cap at 75 (MEDIUM), got {size}")
        finally:
            sb.TOKEN_SETTINGS[sym]["trade_usd"] = original

    def test_trade_size_floor_still_applied(self):
        """trade_size() must floor at $20 even if rebalancer writes a tiny value."""
        import simplebot as sb
        sym = "XRP"
        original = sb.TOKEN_SETTINGS[sym]["trade_usd"]
        try:
            sb.TOKEN_SETTINGS[sym]["trade_usd"] = 5.0   # below floor
            with patch("simplebot._active_rp",
                       {**sb._RISK_PARAMS["MEDIUM"]}):
                size = sb.trade_size(sym)
            self.assertGreaterEqual(size, 20.0,
                f"trade_size() returned {size} — floor of $20 not applied")
        finally:
            sb.TOKEN_SETTINGS[sym]["trade_usd"] = original


# ── Section 8: Min Sell Target ─────────────────────────────────────────────

class TestMinSellTargetByMode(unittest.TestCase):
    """risk_min_sell_pct() returns correct minimum gain target per mode"""

    def test_low_target_2_5pct(self):
        pass  # module-level
        self.assertEqual(risk_min_sell_pct("LOW"), 2.5)

    def test_medium_target_1_88pct(self):
        pass  # module-level
        self.assertAlmostEqual(risk_min_sell_pct("MEDIUM"), 1.88)

    def test_high_target_1_5pct(self):
        pass  # module-level
        self.assertEqual(risk_min_sell_pct("HIGH"), 1.5)

    def test_low_highest_target(self):
        pass  # module-level
        self.assertGreater(risk_min_sell_pct("LOW"), risk_min_sell_pct("MEDIUM"))
        self.assertGreater(risk_min_sell_pct("MEDIUM"), risk_min_sell_pct("HIGH"))

    def test_all_targets_above_fee_breakeven(self):
        # All targets must be > 0.2% (MIN_NET_GAIN_PCT) — golden rule
        pass  # module-level
        for mode in ["LOW", "MEDIUM", "HIGH"]:
            self.assertGreater(risk_min_sell_pct(mode), 0.2,
                msg=f"{mode} sell target {risk_min_sell_pct(mode)} must be > 0.2% fee breakeven")

    def test_sell_at_1pct_blocked_in_low(self):
        pass  # module-level
        gain = 1.0
        self.assertLess(gain, risk_min_sell_pct("LOW"))

    def test_sell_at_2pct_allowed_in_high(self):
        pass  # module-level
        gain = 2.0
        self.assertGreater(gain, risk_min_sell_pct("HIGH"))


# ── Section 9: Time Risk Penalty ───────────────────────────────────────────

class TestTimeRiskPenaltyByMode(unittest.TestCase):
    """risk_time_penalty() returns correct floor penalty per mode"""

    def test_low_penalty_10(self):
        pass  # module-level
        self.assertEqual(risk_time_penalty("LOW"), 10)

    def test_medium_penalty_8(self):
        pass  # module-level
        self.assertEqual(risk_time_penalty("MEDIUM"), 8)

    def test_high_penalty_5(self):
        pass  # module-level
        self.assertEqual(risk_time_penalty("HIGH"), 5)

    def test_low_most_penalising(self):
        pass  # module-level
        self.assertGreater(risk_time_penalty("LOW"), risk_time_penalty("MEDIUM"))
        self.assertGreater(risk_time_penalty("MEDIUM"), risk_time_penalty("HIGH"))

    def test_floor_during_danger_hour_low(self):
        pass  # module-level, risk_time_penalty
        effective = risk_score_floor_base("LOW") + risk_time_penalty("LOW")
        self.assertEqual(effective, 70)  # 60 + 10

    def test_floor_during_danger_hour_medium(self):
        pass  # module-level, risk_time_penalty
        effective = risk_score_floor_base("MEDIUM") + risk_time_penalty("MEDIUM")
        self.assertEqual(effective, 60)  # 52 + 8

    def test_floor_during_danger_hour_high(self):
        pass  # module-level, risk_time_penalty
        effective = risk_score_floor_base("HIGH") + risk_time_penalty("HIGH")
        self.assertEqual(effective, 50)  # 45 + 5


# ── Section 10: POST_ML cooldown ───────────────────────────────────────────

class TestPostMLCooldownByMode(unittest.TestCase):
    """risk_post_ml_cooldown() returns correct seconds per mode"""

    def test_low_cooldown_1800s(self):
        pass  # module-level
        self.assertEqual(risk_post_ml_cooldown("LOW"), 1800)

    def test_medium_cooldown_900s(self):
        pass  # module-level
        self.assertEqual(risk_post_ml_cooldown("MEDIUM"), 900)

    def test_high_cooldown_600s(self):
        pass  # module-level
        self.assertEqual(risk_post_ml_cooldown("HIGH"), 600)

    def test_low_longest_cooldown(self):
        pass  # module-level
        self.assertGreater(risk_post_ml_cooldown("LOW"), risk_post_ml_cooldown("MEDIUM"))
        self.assertGreater(risk_post_ml_cooldown("MEDIUM"), risk_post_ml_cooldown("HIGH"))


# ── Section 11: Golden rules never change ──────────────────────────────────

class TestGoldenRulesUnchanged(unittest.TestCase):
    """Golden rule constants must not be affected by risk mode"""

    def test_taker_fee_unchanged(self):
        pass  # module-level
        self.assertAlmostEqual(TAKER_FEE, 0.001)

    def test_min_net_gain_pct_unchanged(self):
        pass  # module-level
        self.assertAlmostEqual(MIN_NET_GAIN_PCT, 0.2)

    def test_min_net_profit_usd_unchanged(self):
        pass  # module-level
        self.assertAlmostEqual(MIN_NET_PROFIT_USD, 0.25)

    def test_stoploss_cooldown_unchanged(self):
        pass  # module-level
        self.assertEqual(STOPLOSS_COOLDOWN_SECS, 1800)

    def test_dca_score_min_unchanged(self):
        pass  # module-level
        self.assertEqual(DCA_SCORE_MIN, 55)

    def test_btc_crash_pct_unchanged(self):
        pass  # module-level
        self.assertAlmostEqual(BTC_CRASH_PCT, 3.0)


# ── Section 12: Mode switch behaviour ─────────────────────────────────────

class TestModeSwitchBehaviour(unittest.TestCase):
    """Switching mode file changes all params consistently"""

    def test_all_params_change_low_to_high(self):
        # uses module-level functions injected at import time
        # Every buy-side param should be more permissive in HIGH vs LOW
        self.assertGreater(risk_underwater_pct("HIGH"), risk_underwater_pct("LOW"))
        self.assertGreater(risk_max_dca("HIGH"), risk_max_dca("LOW"))
        self.assertGreater(risk_trade_usd_cap("HIGH"), risk_trade_usd_cap("LOW"))
        # Every risk param loosens going from LOW → HIGH
        self.assertLess(risk_score_floor_base("HIGH"), risk_score_floor_base("LOW"))
        self.assertLess(risk_min_sell_pct("HIGH"), risk_min_sell_pct("LOW"))
        self.assertLess(risk_time_penalty("HIGH"), risk_time_penalty("LOW"))
        self.assertLess(risk_post_ml_cooldown("HIGH"), risk_post_ml_cooldown("LOW"))

    def test_medium_between_low_and_high(self):
        # uses module-level functions injected at import time
        low = risk_score_floor_base("LOW")
        med = risk_score_floor_base("MEDIUM")
        high = risk_score_floor_base("HIGH")
        self.assertGreater(low, med)
        self.assertGreater(med, high)

        low_t = risk_trade_usd_cap("LOW")
        med_t = risk_trade_usd_cap("MEDIUM")
        high_t = risk_trade_usd_cap("HIGH")
        self.assertLess(low_t, med_t)
        self.assertLess(med_t, high_t)


# ── Section 11: CM + Rebalancer Coexistence (v4.9.14) ─────────────────────────

class TestCapitalManagerRebalancerCoexistence(unittest.TestCase):
    """
    trade_size() v4.9.14 takes max(CM size, rebalancer allocation).
    Both systems must coexist — neither silently discards the other.
    """

    def test_rebalancer_wins_when_above_cm_baseline(self):
        """
        Rebalancer sets $60; CM has no streak (baseline $20).
        trade_size() must return $60 — the rebalancer allocation wins.
        """
        import simplebot as sb
        sym = "XRP"
        original = sb.TOKEN_SETTINGS[sym]["trade_usd"]
        try:
            sb.TOKEN_SETTINGS[sym]["trade_usd"] = 60.0
            # Reset CM so sym has no streak (baseline $20)
            sb._CM._state.pop(sym, None)
            with patch("simplebot._active_rp", {**sb._RISK_PARAMS["MEDIUM"]}):
                size = sb.trade_size(sym)
            self.assertEqual(size, 60.0,
                f"Rebalancer $60 > CM $20 — expected $60, got ${size}")
        finally:
            sb.TOKEN_SETTINGS[sym]["trade_usd"] = original

    def test_cm_streak_wins_when_above_rebalancer(self):
        """
        CM has compounded XRP to $37.50 (3 Rank-1 wins).
        Rebalancer allocation is $20 (baseline).
        trade_size() must return $37.50 — the CM streak wins.
        """
        import simplebot as sb
        import tempfile, os, json, time
        sym = "XRP"
        original = sb.TOKEN_SETTINGS[sym]["trade_usd"]
        original_state = dict(sb._CM._state)
        original_usd_bal = sb.usd_bal
        try:
            sb.TOKEN_SETTINGS[sym]["trade_usd"] = 20.0  # rebalancer at baseline
            sb.usd_bal = 500.0  # realistic cash so CM caps don't crush the streak value
            # Manually inject CM state as if 3 Rank-1 wins occurred
            # $20 × 1.25^3 = $39.06, but cap may apply — use a clear sub-cap value
            sb._CM._state[sym] = {
                "current_trade_usd": 37.50,
                "consecutive_wins":  3,
                "streak_start_ts":   time.time(),  # fresh streak
            }
            # In the test suite, sb._CM is a _FakeCM stub (capital_manager is stubbed
            # by earlier test files). _FakeCM.get_trade_size() always returns 20.0
            # regardless of _state. Patch it to read _state so the streak value flows
            # through trade_size() correctly — this is what the real CM does.
            with patch("simplebot._active_rp", {**sb._RISK_PARAMS["MEDIUM"]}), \
                 patch.object(sb._CM, "get_trade_size",
                              side_effect=lambda s, *a, **kw:
                                  sb._CM._state.get(s, {}).get("current_trade_usd", 20.0)):
                size = sb.trade_size(sym)
            self.assertAlmostEqual(size, 37.50, places=1,
                msg=f"CM streak $37.50 > rebalancer $20 — expected ~$37.50, got ${size}")
        finally:
            sb.TOKEN_SETTINGS[sym]["trade_usd"] = original
            sb._CM._state = original_state
            sb.usd_bal = original_usd_bal

    def test_cap_still_applied_over_both(self):
        """
        Even if both CM and rebalancer agree on a large number ($999),
        trade_size() must still cap at risk-profile trade_usd_cap.
        """
        import simplebot as sb
        import time
        sym = "SOL"
        original = sb.TOKEN_SETTINGS[sym]["trade_usd"]
        original_state = dict(sb._CM._state)
        try:
            sb.TOKEN_SETTINGS[sym]["trade_usd"] = 999.0
            sb._CM._state[sym] = {
                "current_trade_usd": 999.0,
                "consecutive_wins":  99,
                "streak_start_ts":   time.time(),
            }
            with patch("simplebot._active_rp", {**sb._RISK_PARAMS["MEDIUM"]}):
                size = sb.trade_size(sym)
            self.assertLessEqual(size, 75.0,
                f"Cap not enforced — expected ≤$75 (MEDIUM), got ${size}")
        finally:
            sb.TOKEN_SETTINGS[sym]["trade_usd"] = original
            sb._CM._state = original_state

    def test_floor_still_applied_when_both_are_tiny(self):
        """
        If both CM and rebalancer return tiny values, the $20 floor still applies.
        """
        import simplebot as sb
        import time
        sym = "DOGE"
        original = sb.TOKEN_SETTINGS[sym]["trade_usd"]
        original_state = dict(sb._CM._state)
        try:
            sb.TOKEN_SETTINGS[sym]["trade_usd"] = 5.0   # tiny rebalancer
            sb._CM._state.pop(sym, None)                 # CM at baseline $20
            with patch("simplebot._active_rp", {**sb._RISK_PARAMS["MEDIUM"]}):
                size = sb.trade_size(sym)
            self.assertGreaterEqual(size, 20.0,
                f"Floor not applied — expected ≥$20, got ${size}")
        finally:
            sb.TOKEN_SETTINGS[sym]["trade_usd"] = original
            sb._CM._state = original_state


if __name__ == "__main__":
    unittest.main(verbosity=2)
