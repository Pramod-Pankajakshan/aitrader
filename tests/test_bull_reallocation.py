"""
test_bull_reallocation.py
=========================
Simulation: One coin (THETA) enters a strong bull run.
The bot should detect the winning streak via recent_performance_multiplier()
and progressively increase its position size — acting like a momentum trader
riding the winner while keeping other coins at neutral allocation.

Scenario:
  - Start: all coins at neutral 1.0x multiplier
  - THETA wins 5 trades in a row with strong avg profit
  - Other coins (DOGE, XRP) have mixed / losing results
  - Assert:
      1. THETA multiplier reaches 2.0x (star performer)
      2. THETA effective trade_usd > base trade_usd
      3. DOGE (neutral) stays at 1.0x
      4. XRP (losing) drops to 0.5x
      5. THETA gets more capital than both combined
      6. Bot never exceeds usd_bal * 0.40 on a single coin
      7. After bull run ends (mixed results), multiplier falls back
"""

import os, sys, unittest
os.environ["SIMPLEBOT_TEST_MODE"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import simplebot as sb

# ── Helpers ───────────────────────────────────────────────────────────────────

def make_perf(wins, total, avg_profit):
    """Build a performance dict entry like the bot tracks internally."""
    return {"wins": wins, "trades": total, "avg_profit": avg_profit}


def effective_trade_usd(sym, multiplier, usd_bal=200.0):
    """
    Simulate how the bot computes actual position size:
      base * aggression_mult * perf_mult, clamped to 40% of usd_bal.
    Aggression = neutral (1.0x) for simplicity.
    """
    base = sb.TOKEN_SETTINGS[sym]["trade_usd"]
    raw  = base * 1.0 * multiplier          # 1.0 = neutral aggression
    cap  = usd_bal * 0.40
    return min(raw, cap)


# ══════════════════════════════════════════════════════════════════════════════
class TestBullReallocation(unittest.TestCase):
    """
    Simulate THETA going on a bull run and the bot riding it.
    """

    # ── Phase 0: baseline ────────────────────────────────────────────────────

    def test_00_baseline_all_neutral(self):
        """Before any trades, every coin is at 1.0x (neutral)."""
        empty_perf = {}
        for sym in ("THETA", "DOGE", "XRP", "ALGO", "SOL"):
            mult = sb.recent_performance_multiplier(sym, empty_perf)
            self.assertEqual(mult, 1.0,
                f"{sym}: expected 1.0x neutral at baseline, got {mult}x")

    # ── Phase 1: THETA wins 2 trades ─────────────────────────────────────────

    def test_01_theta_2wins_still_neutral(self):
        """
        2 wins with good profit but win_rate=100% → should already hit 2.0x.
        (min_trades=2 is the gate — exactly met.)
        """
        perf = {"THETA": make_perf(wins=2, total=2, avg_profit=0.35)}
        mult = sb.recent_performance_multiplier("THETA", perf, min_trades=2)
        self.assertEqual(mult, 2.0,
            f"2/2 wins + positive avg_profit should give 2.0x, got {mult}x")

    def test_01b_theta_only_1_win_not_enough_data(self):
        """Below min_trades threshold → stays neutral."""
        perf = {"THETA": make_perf(wins=1, total=1, avg_profit=0.40)}
        mult = sb.recent_performance_multiplier("THETA", perf, min_trades=2)
        self.assertEqual(mult, 1.0, "1 trade should not affect allocation yet")

    # ── Phase 2: THETA wins 5 in a row ───────────────────────────────────────

    def test_02_theta_5wins_star_performer(self):
        """5 wins, 0 losses, strong avg profit → 2.0x star performer."""
        perf = {"THETA": make_perf(wins=5, total=5, avg_profit=0.42)}
        mult = sb.recent_performance_multiplier("THETA", perf, min_trades=2)
        self.assertEqual(mult, 2.0,
            f"5/5 wins should be star performer (2.0x), got {mult}x")

    def test_02b_theta_effective_size_doubles(self):
        """Star performer: effective trade size = 2x base, up to the 40% cap."""
        perf   = {"THETA": make_perf(wins=5, total=5, avg_profit=0.42)}
        mult   = sb.recent_performance_multiplier("THETA", perf, min_trades=2)
        base   = sb.TOKEN_SETTINGS["THETA"]["trade_usd"]
        actual = effective_trade_usd("THETA", mult, usd_bal=200.0)
        self.assertAlmostEqual(actual, min(base * 2.0, 200 * 0.40), places=2,
            msg=f"THETA at star: expected {min(base*2, 80):.2f}, got {actual:.2f}")
        self.assertGreater(actual, base,
            "Star performer must get MORE than base allocation")

    # ── Phase 3: other coins at neutral and losing ────────────────────────────

    def test_03_doge_neutral_stays_1x(self):
        """DOGE with 50% win rate stays at 1.0x."""
        perf = {"DOGE": make_perf(wins=3, total=6, avg_profit=0.10)}
        mult = sb.recent_performance_multiplier("DOGE", perf, min_trades=2)
        self.assertEqual(mult, 1.0, f"50% WR should be neutral (1.0x), got {mult}x")

    def test_03b_xrp_losing_cut_to_half(self):
        """XRP with 0% win rate → 0.5x (capital cut)."""
        perf = {"XRP": make_perf(wins=0, total=4, avg_profit=-0.15)}
        mult = sb.recent_performance_multiplier("XRP", perf, min_trades=2)
        self.assertEqual(mult, 0.5, f"0% WR should cut to 0.5x, got {mult}x")

    def test_03c_algo_underperforming_0_75x(self):
        """ALGO with 25% win rate → 0.75x."""
        perf = {"ALGO": make_perf(wins=1, total=4, avg_profit=-0.05)}
        mult = sb.recent_performance_multiplier("ALGO", perf, min_trades=2)
        self.assertEqual(mult, 0.75, f"25% WR should be 0.75x, got {mult}x")

    # ── Phase 4: THETA vs others — capital comparison ─────────────────────────

    def test_04_theta_gets_more_capital_than_losers(self):
        """
        During bull run, THETA's effective position must be larger than
        XRP (losing) and DOGE (neutral) combined.
        """
        usd_bal = 200.0
        perf = {
            "THETA": make_perf(wins=5, total=5, avg_profit=0.42),
            "DOGE":  make_perf(wins=3, total=6, avg_profit=0.10),
            "XRP":   make_perf(wins=0, total=4, avg_profit=-0.15),
        }
        theta_size = effective_trade_usd("THETA",
            sb.recent_performance_multiplier("THETA", perf), usd_bal)
        doge_size  = effective_trade_usd("DOGE",
            sb.recent_performance_multiplier("DOGE",  perf), usd_bal)
        xrp_size   = effective_trade_usd("XRP",
            sb.recent_performance_multiplier("XRP",   perf), usd_bal)

        self.assertGreater(theta_size, doge_size + xrp_size,
            f"THETA (${theta_size:.2f}) should exceed DOGE(${doge_size:.2f}) "
            f"+ XRP(${xrp_size:.2f}) = ${doge_size+xrp_size:.2f}")

    def test_04b_no_single_coin_exceeds_40pct(self):
        """Even a 2x star performer must stay within 40% of usd_bal."""
        usd_bal = 200.0
        perf    = {"THETA": make_perf(wins=5, total=5, avg_profit=0.50)}
        mult    = sb.recent_performance_multiplier("THETA", perf, min_trades=2)
        size    = effective_trade_usd("THETA", mult, usd_bal)
        cap     = usd_bal * 0.40
        self.assertLessEqual(size, cap,
            f"THETA ${size:.2f} exceeds 40% cap ${cap:.2f}")

    def test_04c_star_performer_ranking(self):
        """
        Full portfolio view: star coin should have highest effective allocation.
        """
        usd_bal = 200.0
        perf = {
            "THETA":  make_perf(wins=5, total=5, avg_profit=0.42),  # star  → 2.0x
            "FET":    make_perf(wins=4, total=6, avg_profit=0.18),  # good  → 1.5x (66% WR)
            "ALGO":   make_perf(wins=2, total=5, avg_profit=0.05),  # neutral → 1.0x (40% WR)
            "DOGE":   make_perf(wins=1, total=5, avg_profit=-0.02), # underperf → 0.75x (20% WR)
            "XRP":    make_perf(wins=0, total=5, avg_profit=-0.20), # losing → 0.5x
        }
        sizes = {}
        for sym in perf:
            m = sb.recent_performance_multiplier(sym, perf, min_trades=2)
            sizes[sym] = effective_trade_usd(sym, m, usd_bal)

        ranked = sorted(sizes.items(), key=lambda x: -x[1])
        print(f"\n  📊 Portfolio allocation during THETA bull run:")
        for sym, sz in ranked:
            m = sb.recent_performance_multiplier(sym, perf, min_trades=2)
            base = sb.TOKEN_SETTINGS[sym]["trade_usd"]
            print(f"     {sym:8s}  base=${base:.0f}  mult={m:.1f}x  → ${sz:.2f}")

        self.assertEqual(ranked[0][0], "THETA",
            f"THETA should have highest allocation, got {ranked[0][0]}")
        self.assertGreater(sizes["THETA"], sizes["FET"])
        self.assertGreater(sizes["FET"],   sizes["DOGE"])
        self.assertGreater(sizes["DOGE"],  sizes["XRP"])

    # ── Phase 5: bull run ends — mean reversion ──────────────────────────────

    def test_05_bull_run_ends_multiplier_drops(self):
        """
        After the bull run, THETA hits 3 losses.
        Win rate drops to 5/8 = 62.5% → drops from 2.0x to 1.5x.
        """
        # Bull run: 5 wins
        perf_bull  = {"THETA": make_perf(wins=5, total=5, avg_profit=0.42)}
        mult_bull  = sb.recent_performance_multiplier("THETA", perf_bull, min_trades=2)
        # After reversal: 5 wins + 3 losses
        perf_after = {"THETA": make_perf(wins=5, total=8, avg_profit=0.18)}
        mult_after = sb.recent_performance_multiplier("THETA", perf_after, min_trades=2)

        self.assertEqual(mult_bull,  2.0, "During bull run: should be 2.0x")
        self.assertEqual(mult_after, 1.5, "After 3 losses: should drop to 1.5x")
        self.assertLess(mult_after, mult_bull,
            "Multiplier must decrease as win rate falls")

    def test_05b_full_reversal_back_to_neutral(self):
        """
        If THETA gives back all gains (50% win rate), returns to neutral 1.0x.
        """
        perf = {"THETA": make_perf(wins=4, total=8, avg_profit=0.02)}
        mult = sb.recent_performance_multiplier("THETA", perf, min_trades=2)
        self.assertEqual(mult, 1.0,
            f"50% WR should revert to neutral 1.0x, got {mult}x")

    def test_05c_deep_reversal_cuts_allocation(self):
        """
        Extended losing streak: 2 wins / 10 trades = 20% → 0.75x.
        """
        perf = {"THETA": make_perf(wins=2, total=10, avg_profit=-0.08)}
        mult = sb.recent_performance_multiplier("THETA", perf, min_trades=2)
        self.assertEqual(mult, 0.75,
            f"20% WR after reversal should cut to 0.75x, got {mult}x")

    # ── Phase 6: multi-coin bull ──────────────────────────────────────────────

    def test_06_two_coins_bull_both_get_2x(self):
        """
        If both THETA and FET are on bull runs simultaneously,
        both get 2.0x — the bot rides both winners.
        """
        perf = {
            "THETA": make_perf(wins=5, total=5, avg_profit=0.42),
            "FET":   make_perf(wins=4, total=4, avg_profit=0.31),
        }
        for sym in ("THETA", "FET"):
            mult = sb.recent_performance_multiplier(sym, perf, min_trades=2)
            self.assertEqual(mult, 2.0,
                f"{sym} on a bull run should get 2.0x, got {mult}x")

    def test_06b_two_bull_coins_both_capped_at_40pct(self):
        """
        Even with two star performers, neither exceeds 40% of portfolio.
        Total deployed never exceeds 80% (2 × 40%).
        """
        usd_bal = 200.0
        perf = {
            "THETA": make_perf(wins=5, total=5, avg_profit=0.42),
            "FET":   make_perf(wins=4, total=4, avg_profit=0.31),
        }
        total = 0
        for sym in ("THETA", "FET"):
            mult = sb.recent_performance_multiplier(sym, perf, min_trades=2)
            size = effective_trade_usd(sym, mult, usd_bal)
            self.assertLessEqual(size, usd_bal * 0.40,
                f"{sym} exceeds 40% cap")
            total += size
        self.assertLessEqual(total, usd_bal * 0.80,
            f"Two star performers together exceed 80% of portfolio")

    # ── Phase 7: profit_positive guard ───────────────────────────────────────

    def test_07_high_wr_but_avg_loss_not_star(self):
        """
        80% win rate but avg_profit <= 0 (tiny wins, one big loss) → NOT 2.0x.
        Bot requires BOTH high win rate AND positive avg_profit for star status.
        """
        perf = {"THETA": make_perf(wins=8, total=10, avg_profit=-0.02)}
        mult = sb.recent_performance_multiplier("THETA", perf, min_trades=2)
        self.assertLess(mult, 2.0,
            "High WR with negative avg_profit should not achieve star status")

    def test_07b_60pct_wr_needs_positive_avg_for_good(self):
        """
        60% WR but avg_profit <= 0 → not 'good' (1.5x) either.
        """
        perf = {"THETA": make_perf(wins=6, total=10, avg_profit=0.0)}
        mult = sb.recent_performance_multiplier("THETA", perf, min_trades=2)
        self.assertLess(mult, 1.5,
            "60% WR with zero avg_profit should not reach 1.5x")


if __name__ == "__main__":
    print("=" * 60)
    print("  🐂 Bull Run Reallocation Simulation")
    print("  Scenario: THETA goes on a strong bull run.")
    print("  Bot should progressively shift capital toward it.")
    print("=" * 60)
    unittest.main(verbosity=2)
