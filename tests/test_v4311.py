"""
test_v4311.py — v4.3.11: Dollar guard — every sell must net > $0.25 after fees.

  net_dollars = (gain_pct / 100 × trade_usd) − (trade_usd × 0.002)
  if net_dollars < MIN_NET_PROFIT_USD (0.25) → HOLD

Golden rule extension — sits immediately after fee guard so ALL sell paths
(time_force_sell, btc_crash_emergency, btc_bear_early_exit, sig_hold_exit,
daily_target, etc.) are automatically gated.

Each test is designed so that WITHOUT the dollar guard the exit fires (SELL),
but WITH the dollar guard it blocks (HOLD). Tests are therefore failing before
the code change and pass after.

15 mix-and-match test cases across $10 / $20 / $50 / $100 trade sizes.

Run: python3 tests/test_v4311.py
"""

import os
import sys
import time
import unittest

os.environ["SIMPLEBOT_TEST_MODE"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import simplebot as sb

# ─── helpers ──────────────────────────────────────────────────────────────────

BUY = 1.000000   # base buy price for all tests


def reset_sb():
    sb.positions.clear()
    sb.price_history.clear()
    sb.volume_history.clear()
    sb.daily_profit   = 0.0
    sb.monthly_profit = 0.0
    sb._fear_greed_cache["value"] = 50
    sb._fear_greed_cache["ts"]    = time.time()
    sb._stoploss_cooldown.clear()
    for sym in list(sb.btc_history):
        pass
    sb.btc_history.clear()
    sb.btc_history.extend([65000.0] * 60)


def setup_pos(symbol, gain_pct, trade_usd=20.0, hours_held=1.0, peak_factor=1.0):
    """
    Create a position and price history.
    current_price = BUY * (1 + gain_pct/100)
    peak_price    = BUY * peak_factor  (default = no trailing stop peak)
    Returns current_price.
    """
    current = round(BUY * (1 + gain_pct / 100), 8)
    sb.TOKEN_SETTINGS[symbol] = {
        "sell_pct":  2.5,
        "trade_usd": trade_usd,
        "rsi_sell":  75,
        "rsi_buy":   35,
    }
    sb.positions[symbol] = {
        "buy_price":     BUY,
        "buy_timestamp": time.time() - hours_held * 3600,
        "peak_price":    round(BUY * peak_factor, 8),
    }
    sb.price_history[symbol]  = [round(BUY + i * 0.0000001, 8) for i in range(50)]
    sb.volume_history[symbol] = [1000.0] * 50
    return current


def call_should_sell(symbol, price, market="neutral",
                     btc_crashing_val=False, score_hold_val=70,
                     held_limit=8.0, daily_profit_val=0.0):
    """
    Call should_sell with all external dependencies replaced directly on the module.
    Saves and restores originals so tests remain isolated.
    """
    # ── save originals ─────────────────────────────────────────────────────────
    orig = {
        "sell_target":           sb.sell_target,
        "btc_drop_pct":          sb.btc_drop_pct,
        "btc_crashing":          sb.btc_crashing,
        "btc_or_eth_surging":    sb.btc_or_eth_surging,
        "combined_market_signal":sb.combined_market_signal,
        "ml_predict":            sb.ml_predict,
        "compute_rsi":           sb.compute_rsi,
        "compute_ema_cross":     sb.compute_ema_cross,
        "compute_macd":          sb.compute_macd,
        "compute_bollinger":     sb.compute_bollinger,
        "hold_limit_hours":      sb.hold_limit_hours,
        "log":                   sb.log,
        "log_decision_data":     sb.log_decision_data,
        "score_hold":            sb.SIG.score_hold,
        "predict_hold":          sb._HM.predict_hold,
        "extract_features":      sb._HM.extract_features,
        "log_hold_sample":       sb._HM.log_hold_sample,
        "strat_sell":            sb._strat["sell"],
        "daily_profit":          sb.daily_profit,
    }
    try:
        # ── inject fakes ───────────────────────────────────────────────────────
        sb.sell_target            = lambda: 2.5
        sb.btc_drop_pct           = lambda: 0.5
        sb.btc_crashing           = lambda: btc_crashing_val
        sb.btc_or_eth_surging     = lambda: False
        sb.combined_market_signal = lambda: market
        sb.ml_predict             = lambda *a, **kw: None
        sb.compute_rsi            = lambda p: 50.0
        sb.compute_ema_cross      = lambda p: "neutral"
        sb.compute_macd           = lambda p: (0.0, 0.0, 0.0)
        sb.compute_bollinger      = lambda p: (1.1, 1.0, 0.9)
        sb.hold_limit_hours       = lambda: held_limit
        sb.log                    = lambda *a, **kw: None
        sb.log_decision_data      = lambda *a, **kw: None
        sb.SIG.score_hold         = lambda **kw: score_hold_val
        sb._HM.predict_hold       = lambda f: None
        sb._HM.extract_features   = lambda **kw: {}
        sb._HM.log_hold_sample    = lambda f: None
        sb._strat["sell"]         = lambda *a, **kw: (False, "")
        sb.daily_profit           = daily_profit_val
        return sb.should_sell(symbol, price)
    finally:
        # ── restore ────────────────────────────────────────────────────────────
        sb.sell_target            = orig["sell_target"]
        sb.btc_drop_pct           = orig["btc_drop_pct"]
        sb.btc_crashing           = orig["btc_crashing"]
        sb.btc_or_eth_surging     = orig["btc_or_eth_surging"]
        sb.combined_market_signal = orig["combined_market_signal"]
        sb.ml_predict             = orig["ml_predict"]
        sb.compute_rsi            = orig["compute_rsi"]
        sb.compute_ema_cross      = orig["compute_ema_cross"]
        sb.compute_macd           = orig["compute_macd"]
        sb.compute_bollinger      = orig["compute_bollinger"]
        sb.hold_limit_hours       = orig["hold_limit_hours"]
        sb.log                    = orig["log"]
        sb.log_decision_data      = orig["log_decision_data"]
        sb.SIG.score_hold         = orig["score_hold"]
        sb._HM.predict_hold       = orig["predict_hold"]
        sb._HM.extract_features   = orig["extract_features"]
        sb._HM.log_hold_sample    = orig["log_hold_sample"]
        sb._strat["sell"]         = orig["strat_sell"]
        sb.daily_profit           = orig["daily_profit"]


# ─── 1. Constants ──────────────────────────────────────────────────────────────

class TestDollarGuardConstant(unittest.TestCase):
    """MIN_NET_PROFIT_USD constant must exist and equal $0.25."""

    def test_constant_exists_and_is_025(self):
        """simplebot.MIN_NET_PROFIT_USD must be 0.25."""
        self.assertTrue(
            hasattr(sb, "MIN_NET_PROFIT_USD"),
            "MIN_NET_PROFIT_USD constant missing from simplebot.py"
        )
        self.assertEqual(sb.MIN_NET_PROFIT_USD, 0.25)

    def test_fee_guard_constant_unchanged(self):
        """MIN_NET_GAIN_PCT (fee guard) must still be 0.20 — untouched."""
        self.assertEqual(sb.MIN_NET_GAIN_PCT, 0.20)


# ─── 2. Dollar guard blocks bear-market early exit ─────────────────────────────

class TestDollarGuardBlocksBearExit(unittest.TestCase):
    """
    btc_bear_early_exit fires when mkt=bear AND gain >= 0.5%.
    Dollar guard must block it when net < $0.25.

    Without dollar guard → SELL; with dollar guard → HOLD.
    """

    def setUp(self):
        reset_sb()

    def test_20usd_050pct_bear_blocked(self):
        """
        $20 trade, gain=0.50%, mkt=bear.
        net = (0.005×20) − (0.002×20) = $0.10 − $0.04 = $0.06 < $0.25 → HOLD.
        Without guard: bear exit at gain≥0.5% would fire → SELL.
        """
        sym   = "ADA"
        price = setup_pos(sym, 0.50, trade_usd=20.0)
        self.assertFalse(
            call_should_sell(sym, price, market="bear"),
            "$20 at +0.50% in bear market: net $0.06 should be blocked by dollar guard"
        )

    def test_10usd_050pct_bear_blocked(self):
        """
        $10 trade, gain=0.50%, mkt=bear.
        net = $0.05 − $0.02 = $0.03 < $0.25 → HOLD.
        """
        sym   = "XRP"
        price = setup_pos(sym, 0.50, trade_usd=10.0)
        self.assertFalse(
            call_should_sell(sym, price, market="bear"),
            "$10 at +0.50% in bear: net $0.03 should be blocked"
        )

    def test_50usd_069pct_bear_blocked(self):
        """
        $50 trade, gain=0.69%, mkt=bear.
        net = (0.0069×50) − (0.002×50) = $0.345 − $0.10 = $0.245 < $0.25 → HOLD.
        Just under the $0.25 floor.
        """
        sym   = "SOL"
        price = setup_pos(sym, 0.69, trade_usd=50.0)
        self.assertFalse(
            call_should_sell(sym, price, market="bear"),
            "$50 at +0.69% in bear: net $0.245 (just under $0.25) should be blocked"
        )


# ─── 3. Dollar guard blocks time_force_sell ────────────────────────────────────

class TestDollarGuardBlocksTimeForce(unittest.TestCase):
    """
    time_force_sell fires when held >= limit AND gain > FORCE_SELL_MIN_GAIN (0.20%).
    Dollar guard must block it when net < $0.25.
    """

    def setUp(self):
        reset_sb()

    def test_20usd_030pct_time_force_blocked(self):
        """
        $20 trade, gain=0.30%, held=9h > limit=8h.
        net = $0.06 − $0.04 = $0.02 < $0.25 → HOLD.
        Without guard: time_force_sell fires (gain > 0.20%) → SELL.
        """
        sym   = "DOT"
        price = setup_pos(sym, 0.30, trade_usd=20.0, hours_held=9.0)
        self.assertFalse(
            call_should_sell(sym, price, held_limit=8.0),
            "$20 at +0.30% after 9h: net $0.02 should block time_force_sell"
        )

    def test_10usd_050pct_time_force_blocked(self):
        """
        $10 trade, gain=0.50%, held=10h > limit=8h.
        net = $0.05 − $0.02 = $0.03 < $0.25 → HOLD.
        """
        sym   = "LINK"
        price = setup_pos(sym, 0.50, trade_usd=10.0, hours_held=10.0)
        self.assertFalse(
            call_should_sell(sym, price, held_limit=8.0),
            "$10 at +0.50% after 10h: net $0.03 should block time_force_sell"
        )

    def test_100usd_025pct_time_force_blocked(self):
        """
        $100 trade, gain=0.25%, held=9h > limit=8h.
        net = (0.0025×100) − (0.002×100) = $0.25 − $0.20 = $0.05 < $0.25 → HOLD.
        """
        sym   = "BNB"
        price = setup_pos(sym, 0.25, trade_usd=100.0, hours_held=9.0)
        self.assertFalse(
            call_should_sell(sym, price, held_limit=8.0),
            "$100 at +0.25% after 9h: net $0.05 should block time_force_sell"
        )


# ─── 4. Dollar guard blocks btc_crash_emergency ────────────────────────────────

class TestDollarGuardBlocksCrashEmergency(unittest.TestCase):
    """
    btc_crash_emergency fires when btc_crashing()=True AND gain > 0.
    Dollar guard must block it when net < $0.25.
    Note: crash_stoploss (gain < 0) fires BEFORE the fee guard and is unaffected.
    """

    def setUp(self):
        reset_sb()

    def test_20usd_030pct_crash_emergency_blocked(self):
        """
        $20 trade, gain=0.30%, BTC crashing.
        net = $0.06 − $0.04 = $0.02 < $0.25 → HOLD.
        Without guard: btc_crash_emergency fires → SELL.
        """
        sym   = "MATIC"
        price = setup_pos(sym, 0.30, trade_usd=20.0)
        self.assertFalse(
            call_should_sell(sym, price, btc_crashing_val=True),
            "$20 at +0.30% during BTC crash: net $0.02 should block emergency exit"
        )

    def test_10usd_100pct_crash_emergency_blocked(self):
        """
        $10 trade, gain=1.0%, BTC crashing.
        net = $0.10 − $0.02 = $0.08 < $0.25 → HOLD.
        1% sounds big but on a $10 trade it's only $0.08 net.
        """
        sym   = "DOGE"
        price = setup_pos(sym, 1.00, trade_usd=10.0)
        self.assertFalse(
            call_should_sell(sym, price, btc_crashing_val=True),
            "$10 at +1.0% during BTC crash: net $0.08 should still be blocked"
        )


# ─── 5. Dollar guard blocks daily_target exit ─────────────────────────────────

class TestDollarGuardBlocksDailyTarget(unittest.TestCase):
    """
    daily_target fires when daily_profit >= DAILY_TARGET AND gain > 0.
    Dollar guard must block it when net < $0.25.
    """

    def setUp(self):
        reset_sb()

    def test_20usd_050pct_daily_target_blocked(self):
        """
        $20 trade, gain=0.50%, daily profit already hit.
        net = $0.10 − $0.04 = $0.06 < $0.25 → HOLD.
        Without guard: daily_target fires → SELL.
        """
        sym   = "AVAX"
        price = setup_pos(sym, 0.50, trade_usd=20.0)
        self.assertFalse(
            call_should_sell(sym, price, daily_profit_val=sb.DAILY_TARGET + 1),
            "$20 at +0.50% with daily target hit: net $0.06 should block daily_target exit"
        )


# ─── 6. Boundary cases ─────────────────────────────────────────────────────────

class TestDollarGuardBoundary(unittest.TestCase):
    """Edge cases at exactly $0.25 net — should PASS the guard (not strictly less than)."""

    def setUp(self):
        reset_sb()

    def test_20usd_150pct_above_boundary_passes_guard(self):
        """
        $20 trade, gain=1.50%.
        net = (0.015×20) − (0.002×20) = $0.30 − $0.04 = $0.26 > $0.25.
        Clearly above floor — passes guard. mkt=bear, gain≥0.5% → SELL.
        """
        sym   = "HBAR"
        price = setup_pos(sym, 1.50, trade_usd=20.0)
        self.assertTrue(
            call_should_sell(sym, price, market="bear", score_hold_val=70),
            "$20 at +1.50% in bear: net $0.26 should pass guard → SELL"
        )

    def test_50usd_072pct_above_boundary_passes_guard(self):
        """
        $50 trade, gain=0.72%.
        net = (0.0072×50) − (0.002×50) = $0.36 − $0.10 = $0.26 > $0.25.
        Clearly above floor — passes. mkt=bear, gain≥0.5% → SELL.
        """
        sym   = "LTC"
        price = setup_pos(sym, 0.72, trade_usd=50.0)
        self.assertTrue(
            call_should_sell(sym, price, market="bear", score_hold_val=70),
            "$50 at +0.72% in bear: net $0.26 should pass guard → SELL"
        )

    def test_20usd_144pct_just_under_stays_blocked(self):
        """
        $20 trade, gain=1.44%.
        net = (0.0144×20) − $0.04 = $0.288 − $0.04 = $0.248 < $0.25.
        One tick below boundary → HOLD even in bear market.
        """
        sym   = "ATOM"
        price = setup_pos(sym, 1.44, trade_usd=20.0)
        self.assertFalse(
            call_should_sell(sym, price, market="bear", score_hold_val=70),
            "$20 at +1.44% in bear: net $0.248 (just under $0.25) should stay blocked"
        )


# ─── 7. Dollar guard passes → sell proceeds ────────────────────────────────────

class TestDollarGuardPasses(unittest.TestCase):
    """
    When net >= $0.25, dollar guard does NOT block and the normal exit fires.
    These verify the guard doesn't over-block legitimate profitable sells.
    """

    def setUp(self):
        reset_sb()

    def test_20usd_300pct_passes_and_sells(self):
        """
        $20 trade, gain=3.0%.
        net = $0.60 − $0.04 = $0.56 >> $0.25 → passes.
        score_hold=30 < 45, gain=3.0% >= sell_target=2.5% → sig_hold_exit → SELL.
        """
        sym   = "XLM"
        price = setup_pos(sym, 3.00, trade_usd=20.0)
        self.assertTrue(
            call_should_sell(sym, price, market="neutral", score_hold_val=30),
            "$20 at +3.0%: net $0.56 should pass guard → sig_hold_exit sells"
        )

    def test_10usd_290pct_passes_and_sells(self):
        """
        $10 trade, gain=2.9%.
        net = (0.029×10) − $0.02 = $0.29 − $0.02 = $0.27 > $0.25 → passes.
        score_hold=30 < 45, gain=2.9% >= 2.5% target → SELL.
        """
        sym   = "ALGO"
        price = setup_pos(sym, 2.90, trade_usd=10.0)
        self.assertTrue(
            call_should_sell(sym, price, market="neutral", score_hold_val=30),
            "$10 at +2.9%: net $0.27 should pass guard → sell"
        )

    def test_100usd_045pct_passes_bear_exit(self):
        """
        $100 trade, gain=0.45%.
        net = (0.0045×100) − (0.002×100) = $0.45 − $0.20 = $0.25.
        Exactly $0.25 → passes. mkt=bear, gain≥0.5%? No — 0.45% < 0.5%.
        Hmm — use gain=0.55% instead: net = $0.55 − $0.20 = $0.35 → passes.
        mkt=bear, gain=0.55% ≥ 0.5% → bear exit → SELL.
        """
        sym   = "UNI"
        price = setup_pos(sym, 0.55, trade_usd=100.0)
        self.assertTrue(
            call_should_sell(sym, price, market="bear", score_hold_val=70),
            "$100 at +0.55%: net $0.35 should pass guard → bear exit sells"
        )


# ─── runner ───────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    loader  = unittest.TestLoader()
    suite   = unittest.TestSuite()
    for cls in [
        TestDollarGuardConstant,
        TestDollarGuardBlocksBearExit,
        TestDollarGuardBlocksTimeForce,
        TestDollarGuardBlocksCrashEmergency,
        TestDollarGuardBlocksDailyTarget,
        TestDollarGuardBoundary,
        TestDollarGuardPasses,
    ]:
        suite.addTests(loader.loadTestsFromTestCase(cls))

    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
