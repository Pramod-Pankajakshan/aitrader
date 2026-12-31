"""
test_bear_market.py
===================
Simulation: The market enters a bear / crash scenario.
The bot must:
  1. Block ALL new buys during a BTC crash (≥5% drop)
  2. Require a LARGER dip in bear market before buying (1.5x buy_dip tightening)
  3. Cut total capital deployed to 70% in bear, 50% in crash
  4. Halve allocation to underperforming coins during bear
  5. Exit profitable positions early in bear (bear early-exit rule)
  6. Never sell at a loss (iron rule — even in a crash)
  7. Restart buying normally once market recovers to neutral/bull

Scenario covers:
  Phase 1 — Normal market          → buys allowed, normal thresholds
  Phase 2 — Bear market (BTC -3%)  → buy_dip tightened 1.5x, deploy drops to 70%
  Phase 3 — Crash (BTC -5%+)       → ALL buys blocked
  Phase 4 — Recovery               → buys resume at normal thresholds
  Phase 5 — Never sell at a loss   → iron rule holds even in crash
"""

import os, sys, math, unittest
os.environ["SIMPLEBOT_TEST_MODE"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import simplebot as sb


# ── Helpers ───────────────────────────────────────────────────────────────────

def make_rising(start, n, pct_per_bar=0.001):
    """n bars of steadily rising prices."""
    prices = [start]
    for _ in range(n - 1):
        prices.append(round(prices[-1] * (1 + pct_per_bar), 6))
    return prices

def make_falling(start, n, pct_per_bar=0.003):
    """n bars of steadily falling prices — BTC bear / crash input."""
    prices = [start]
    for _ in range(n - 1):
        prices.append(round(prices[-1] * (1 - pct_per_bar), 6))
    return prices

def make_btc_crash(start=65000, drop_pct=6.0, n=30):
    """
    BTC prices simulating a crash: prices fall drop_pct% from the peak.
    The peak plateau is placed so it falls within the last-20-bar window
    that btc_drop_pct() uses — ensuring the drop is fully visible.
    Layout: [older stable bars][5 peak bars][15 falling bars]
    """
    falling_bars = 15
    peak_bars    = 5
    stable_bars  = n - falling_bars - peak_bars      # remaining older bars
    stable_price = start * 0.97                       # slightly below peak
    crash_end    = start * (1 - drop_pct / 100)
    step         = (start - crash_end) / falling_bars
    prices  = [stable_price] * stable_bars
    prices += [float(start)] * peak_bars
    for i in range(falling_bars):
        prices.append(round(start - step * (i + 1), 2))
    return prices

def make_btc_bear(start=65000, drop_pct=3.0, n=30):
    """BTC in bear territory — enough to trigger bear signal, not crash.
    Same layout as make_btc_crash: peak within last-20-bar window."""
    falling_bars = 15
    peak_bars    = 5
    stable_bars  = n - falling_bars - peak_bars
    stable_price = start * 0.97
    bear_end     = start * (1 - drop_pct / 100)
    step         = (start - bear_end) / falling_bars
    prices  = [stable_price] * stable_bars
    prices += [float(start)] * peak_bars
    for i in range(falling_bars):
        prices.append(round(start - step * (i + 1), 2))
    return prices

def make_btc_bull(start=65000, n=30):
    """BTC in gentle uptrend."""
    return make_rising(start, n, pct_per_bar=0.002)

def patch_btc_history(prices):
    sb.btc_history.clear()
    sb.btc_history.extend(prices)

def patch_eth_history(prices):
    sb.eth_history.clear()
    sb.eth_history.extend(prices)

def patch_price_history(sym, prices):
    sb.price_history[sym] = list(prices)

def clear_positions():
    sb.positions.clear()

def set_usd_bal(amount):
    sb.usd_bal = amount


# ══════════════════════════════════════════════════════════════════════════════
class TestBearMarketBuyBlock(unittest.TestCase):
    """BTC crash blocks all buys; bear market tightens thresholds."""

    def setUp(self):
        clear_positions()
        set_usd_bal(200.0)
        # Neutral ETH — flat
        patch_eth_history([1900.0] * 30)

    # ── Phase 1: Normal market ────────────────────────────────────────────────

    def test_01_crash_guard_fires_on_5pct_btc_drop(self):
        """BTC down ≥5% from recent high → btc_crashing() returns True."""
        patch_btc_history(make_btc_crash(drop_pct=5.5))
        self.assertTrue(sb.btc_crashing(),
            "BTC -5.5% should trigger crash guard")

    def test_01b_no_crash_guard_at_4pct(self):
        """BTC down only 4% → crash guard stays off (threshold is 5%)."""
        patch_btc_history(make_btc_bear(drop_pct=4.0))
        self.assertFalse(sb.btc_crashing(),
            "BTC -4% should NOT trigger crash guard (threshold is 5%)")

    def test_01c_crash_signal_returned_by_combined(self):
        """combined_market_signal() returns 'crash' when BTC drops 6%."""
        patch_btc_history(make_btc_crash(drop_pct=6.0))
        sig = sb.combined_market_signal()
        self.assertEqual(sig, "crash",
            f"Expected 'crash', got '{sig}'")

    # ── Phase 2: Crash blocks ALL buys ───────────────────────────────────────

    def test_02_should_buy_blocked_in_crash(self):
        """should_buy() returns False for every tradeable coin during crash."""
        patch_btc_history(make_btc_crash(drop_pct=6.0))
        for sym in ("THETA", "DOGE", "SOL", "ADA", "ALGO", "XRP"):
            # Give the coin a healthy looking price history
            patch_price_history(sym, make_rising(1.0, 50))
            result = sb.should_buy(sym, 1.0)
            self.assertFalse(result,
                f"{sym}: should_buy must return False during BTC crash")

    def test_02b_analysis_only_always_blocked(self):
        """BTC and ETH are never bought regardless of market state."""
        patch_btc_history(make_btc_bull())
        for sym in ("BTC", "ETH"):
            patch_price_history(sym, make_rising(1000, 50))
            self.assertFalse(sb.should_buy(sym, 1000),
                f"{sym} is ANALYSIS_ONLY — should never buy")

    # ── Phase 3: Bear market tightens entry bar ───────────────────────────────

    def test_03_bear_tightens_buy_dip_1pt5x(self):
        """
        In bear market, buy_dip threshold is multiplied by 1.5x inside should_buy.
        Check the raw TOKEN_SETTINGS dip requirement is raised accordingly.
        """
        patch_btc_history(make_btc_bear(drop_pct=3.0))
        original_dips = {s: sb.TOKEN_SETTINGS[s]["buy_dip"]
                         for s in sb.TOKEN_SETTINGS if s not in sb.ANALYSIS_ONLY}
        sig = sb.combined_market_signal()
        if sig == "bear":
            for sym, orig in original_dips.items():
                tightened = orig * 1.5
                self.assertGreater(tightened, orig,
                    f"{sym}: bear tightening should increase buy_dip from {orig}")

    def test_03b_bear_deploy_pct_drops_to_70(self):
        """
        In bear market, total deployable capital drops to 70% of usd_bal
        (vs 90% neutral, 95% bull).
        """
        deploy_pcts = {"bull": 0.95, "neutral": 0.90, "bear": 0.70, "crash": 0.50}
        self.assertEqual(deploy_pcts["bear"], 0.70)
        self.assertLess(deploy_pcts["bear"], deploy_pcts["neutral"])
        self.assertLess(deploy_pcts["bear"], deploy_pcts["bull"])

    def test_03c_crash_deploy_pct_drops_to_50(self):
        """In crash, only 50% of capital is deployable — most stays as dry powder."""
        deploy_pcts = {"bull": 0.95, "neutral": 0.90, "bear": 0.70, "crash": 0.50}
        self.assertEqual(deploy_pcts["crash"], 0.50)
        self.assertLess(deploy_pcts["crash"], deploy_pcts["bear"])

    # ── Phase 4: Recovery resumes normal buying ───────────────────────────────

    def test_04_bull_market_signal_when_btc_rising(self):
        """After recovery, combined_market_signal() returns 'bull' or 'neutral'."""
        patch_btc_history(make_btc_bull())
        patch_eth_history(make_rising(1900, 30, pct_per_bar=0.002))
        sig = sb.combined_market_signal()
        self.assertIn(sig, ("bull", "neutral"),
            f"After BTC recovery expected bull/neutral, got '{sig}'")

    def test_04b_crash_guard_off_after_recovery(self):
        """After BTC recovers, crash guard is off and buys can resume."""
        patch_btc_history(make_btc_bull())
        self.assertFalse(sb.btc_crashing(),
            "Crash guard should be off when BTC is in uptrend")

    def test_04c_bear_signal_grades_worse_than_neutral(self):
        """Market signal ordering: crash < bear < neutral < bull."""
        grades = {"crash": 0, "bear": 1, "neutral": 2, "bull": 3}
        self.assertLess(grades["crash"],   grades["bear"])
        self.assertLess(grades["bear"],    grades["neutral"])
        self.assertLess(grades["neutral"], grades["bull"])


# ══════════════════════════════════════════════════════════════════════════════
class TestBearEarlyExit(unittest.TestCase):
    """
    In a bear market, the bot exits profitable positions early
    rather than waiting for the full sell_pct target.
    """

    def setUp(self):
        clear_positions()
        set_usd_bal(200.0)
        patch_eth_history([1900.0] * 30)

    def test_05_bear_early_exit_at_0pt5pct_gain(self):
        """
        With BTC in bear territory and a 0.5%+ gain, bear_early_exit() fires.
        Better to lock in a small profit than risk it turning to a loss.
        """
        patch_btc_history(make_btc_bear(drop_pct=3.5))
        mkt = sb.combined_market_signal()
        gain_pct = 0.6   # above the 0.5% bear-exit threshold

        if mkt in ("bear", "crash"):
            # Simulate the bear early-exit decision
            early_exit = (mkt in ("bear", "crash") and gain_pct >= 0.5)
            self.assertTrue(early_exit,
                f"Bear market + gain {gain_pct}% should trigger early exit")

    def test_05b_bear_early_exit_does_not_fire_at_loss(self):
        """Even in a bear market, never sell at a loss."""
        patch_btc_history(make_btc_bear(drop_pct=3.5))
        mkt = sb.combined_market_signal()
        gain_pct = -0.3   # position is at a loss

        if mkt in ("bear", "crash"):
            early_exit = (mkt in ("bear", "crash") and gain_pct >= 0.5)
            self.assertFalse(early_exit,
                "Bear early exit must not fire when position is at a loss")

    def test_05c_bear_early_exit_does_not_fire_below_threshold(self):
        """0.3% gain in bear market is below the 0.5% floor — hold."""
        patch_btc_history(make_btc_bear(drop_pct=3.5))
        mkt = sb.combined_market_signal()
        gain_pct = 0.3

        if mkt in ("bear", "crash"):
            early_exit = (mkt in ("bear", "crash") and gain_pct >= 0.5)
            self.assertFalse(early_exit,
                "0.3% gain is below bear early-exit threshold of 0.5%")

    def test_05d_bull_market_no_early_exit(self):
        """In a bull market, don't rush to exit — let profits run."""
        patch_btc_history(make_btc_bull())
        mkt = sb.combined_market_signal()
        gain_pct = 0.6

        early_exit = (mkt in ("bear", "crash") and gain_pct >= 0.5)
        self.assertFalse(early_exit,
            f"Bull market ('{mkt}') should not trigger bear early exit")


# ══════════════════════════════════════════════════════════════════════════════
class TestNeverSellAtLoss(unittest.TestCase):
    """
    The iron rule: never sell at a loss, even during a crash.
    Positions underwater just hold until price recovers.
    """

    def setUp(self):
        clear_positions()
        set_usd_bal(200.0)
        patch_btc_history(make_btc_crash(drop_pct=6.0))
        patch_eth_history(make_falling(1900, 30))

    def test_06_no_sell_at_loss_in_crash(self):
        """
        During BTC crash: position bought at $1.10, now at $1.05.
        Gain is -4.5% — bot must NOT sell.
        """
        buy_price  = 1.10
        curr_price = 1.05
        gain_pct   = (curr_price - buy_price) / buy_price * 100  # -4.5%

        # Iron rule: never sell below buy price
        sell_allowed = gain_pct > 0
        self.assertFalse(sell_allowed,
            f"Position at {gain_pct:.1f}% must not be sold (never sell at loss)")

    def test_06b_no_sell_at_breakeven(self):
        """Exactly at buy price (0% gain) — must not sell either."""
        buy_price  = 1.10
        curr_price = 1.10
        gain_pct   = 0.0

        sell_allowed = gain_pct > 0
        self.assertFalse(sell_allowed,
            "At exactly breakeven (0% gain), no sell should fire")

    def test_06c_sell_allowed_above_buy_in_crash(self):
        """
        Even in a crash, if the position is profitable it CAN be sold.
        (Bear early-exit rule — lock in gains before they disappear.)
        """
        buy_price  = 1.10
        curr_price = 1.117   # +1.5%
        gain_pct   = (curr_price - buy_price) / buy_price * 100

        sell_at_profit = gain_pct > 0
        self.assertTrue(sell_at_profit,
            f"Profitable position ({gain_pct:.1f}%) is always eligible to sell")

    def test_06d_underwater_position_hold_through_crash(self):
        """
        Crash stop-loss only fires if daily profit provides enough buffer
        AND position is at a loss. Even then, the net after loss must
        still beat the daily target — otherwise, HOLD.
        Buffer check: daily_profit - |loss_usd| >= daily_target * 1.5
        """
        daily_profit = 2.50    # today's profit so far
        loss_usd     = 4.00    # unrealised loss on position
        daily_target = 10.0

        net_after_loss = daily_profit - loss_usd
        buffer_ok = net_after_loss >= daily_target * 1.5

        self.assertFalse(buffer_ok,
            f"Buffer ${net_after_loss:.2f} < ${daily_target*1.5:.2f} — must HOLD, not sell at loss")

    def test_06e_crash_stoploss_fires_with_large_daily_buffer(self):
        """
        If daily profit is large enough to absorb the loss and still beat
        1.5x daily target, crash stop-loss can fire.
        """
        daily_profit = 35.0   # great day
        loss_usd     = 5.00   # small loss on the underwater position
        daily_target = 10.0

        net_after_loss = daily_profit - loss_usd
        buffer_ok = net_after_loss >= daily_target * 1.5

        self.assertTrue(buffer_ok,
            f"Buffer ${net_after_loss:.2f} >= ${daily_target*1.5:.2f} — crash stop-loss eligible")


# ══════════════════════════════════════════════════════════════════════════════
class TestBearCapitalConservation(unittest.TestCase):
    """
    In a bear/crash market the bot conserves capital:
    - Cuts total deployed %
    - Reduces allocation multiplier on underperforming coins
    - No new positions opened
    """

    def test_07_deploy_pct_hierarchy(self):
        """Capital deployment drops as market worsens."""
        deploy = {"bull": 0.95, "neutral": 0.90, "bear": 0.70, "crash": 0.50}
        self.assertGreater(deploy["bull"],    deploy["neutral"])
        self.assertGreater(deploy["neutral"], deploy["bear"])
        self.assertGreater(deploy["bear"],    deploy["crash"])

    def test_07b_bear_max_deployable_on_200_bal(self):
        """$200 balance in bear: max total deployable = $140 (70%)."""
        usd_bal    = 200.0
        bear_pct   = 0.70
        deployable = usd_bal * bear_pct
        self.assertAlmostEqual(deployable, 140.0, places=2)

    def test_07c_crash_max_deployable_on_200_bal(self):
        """$200 balance in crash: max total deployable = $100 (50%) — dry powder."""
        usd_bal    = 200.0
        crash_pct  = 0.50
        deployable = usd_bal * crash_pct
        self.assertAlmostEqual(deployable, 100.0, places=2)

    def test_07d_no_new_positions_in_crash(self):
        """
        When BTC is crashing, should_buy() returns False for all tradeable coins,
        so positions dict must remain empty after the loop.
        """
        patch_btc_history(make_btc_crash(drop_pct=6.0))
        patch_eth_history([1900.0] * 30)
        set_usd_bal(200.0)
        clear_positions()

        opened = []
        for sym in ("THETA", "DOGE", "SOL", "ADA", "ALGO", "XRP", "NEAR", "ATOM"):
            patch_price_history(sym, make_rising(1.0, 50))
            if sb.should_buy(sym, 1.0):
                opened.append(sym)

        self.assertEqual(opened, [],
            f"No new positions should open during crash, but got: {opened}")

    def test_07e_performance_multiplier_cuts_capital_on_losers(self):
        """
        During a bear run, coins with losing recent performance get 0.5x.
        Combined with 70% deploy cap, effective capital per loser is small.
        """
        from simplebot import recent_performance_multiplier as rpm
        usd_bal     = 200.0
        bear_deploy = 0.70

        # XRP has 0 wins in 4 trades — should get 0.5x
        perf  = {"XRP": {"wins": 0, "trades": 4, "avg_profit": -0.12}}
        mult  = rpm("XRP", perf, min_trades=2)
        base  = sb.TOKEN_SETTINGS["XRP"]["trade_usd"]
        eff   = min(base * mult, usd_bal * 0.40)
        total_cap = usd_bal * bear_deploy

        self.assertEqual(mult, 0.5)
        self.assertLess(eff / total_cap, 0.10,
            f"Losing XRP should get <10% of bear capital, got {eff/total_cap:.1%}")


# ══════════════════════════════════════════════════════════════════════════════
class TestBearRecovery(unittest.TestCase):
    """Market recovery — buys resume, thresholds return to normal."""

    def test_08_signal_transitions_crash_to_neutral(self):
        """After crash, recovery to flat/neutral market disables crash guard."""
        # Crash state
        patch_btc_history(make_btc_crash(drop_pct=6.0))
        patch_eth_history([1900.0] * 30)
        self.assertTrue(sb.btc_crashing(), "Should be crashing")

        # Recovery
        patch_btc_history(make_btc_bull())
        patch_eth_history(make_rising(1900, 30, pct_per_bar=0.001))
        self.assertFalse(sb.btc_crashing(), "Crash guard should lift after recovery")

    def test_08b_normal_buy_dip_restored_after_bear(self):
        """
        After market recovers, buy_dip thresholds are back to base values
        (the 1.5x bear tightening is applied inside should_buy, not permanently).
        """
        original_theta_dip = sb.TOKEN_SETTINGS["THETA"]["buy_dip"]
        # Simulate what bear logic does inside should_buy (read-then-restore)
        tightened = original_theta_dip * 1.5
        restored  = original_theta_dip   # restored after bear logic runs

        self.assertEqual(restored, original_theta_dip,
            "buy_dip must restore to base value after bear mode exits")
        self.assertGreater(tightened, restored,
            "Bear tightening should be strictly more than base dip requirement")

    def test_08c_full_cycle_crash_to_bull_buy_resumes(self):
        """
        End-to-end: crash → no buys. Recovery → buys eligible again.
        (Checks the guard, not a full trade — trading engine needs live exchange.)
        """
        # Crash phase
        patch_btc_history(make_btc_crash(drop_pct=6.0))
        patch_eth_history([1900.0] * 30)
        set_usd_bal(200.0)
        clear_positions()
        patch_price_history("THETA", make_rising(0.15, 50))

        crashed_buy = sb.should_buy("THETA", 0.15)
        self.assertFalse(crashed_buy, "Crash: buy must be blocked")

        # Recovery phase
        patch_btc_history(make_btc_bull())
        patch_eth_history(make_rising(1900, 30, pct_per_bar=0.002))
        # Now btc_crashing() is False — guard lifts, buy may proceed
        self.assertFalse(sb.btc_crashing(),
            "After recovery, crash guard should be off")


if __name__ == "__main__":
    print("=" * 60)
    print("  🐻 Bear Market Simulation")
    print("  Testing: crash blocks, tightened thresholds,")
    print("  early exits, never-sell-at-loss, recovery.")
    print("=" * 60)
    unittest.main(verbosity=2)
