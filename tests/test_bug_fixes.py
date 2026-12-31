"""
test_bug_fixes.py — Regression tests for specific bug fixes in simplebot.py
RULE: NEVER change a test scenario without discussing it first.
"""
import sys, os, types, unittest

_BOT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BOT_ROOT not in sys.path:
    sys.path.insert(0, _BOT_ROOT)

def _make_fake_exchange():
    ex = types.ModuleType("exchange_binance")
    ex.BASE_URL = "https://api.binance.us"
    ex.pair = lambda sym: f"{sym}USD"
    ex.init = lambda *a, **kw: None
    ex.get_balances = lambda: {"USD": 500.0}
    ex.get_all_prices = lambda tokens: {s: 1.0 for s in tokens}
    ex.min_order_usd = lambda pair: 10.0
    ex.fmt_qty = lambda pair, qty: qty
    ex.place_sell = lambda *a, **kw: {"status": "FILLED"}
    ex.get_klines = lambda *a, **kw: []
    ex.name = lambda: "BINANCE.US"
    return ex

sys.modules.setdefault("exchange_binance", _make_fake_exchange())
os.environ["SIMPLEBOT_TEST_MODE"] = "1"

from simplebot import (
    detect_falling_knife,
    ANALYSIS_ONLY,
    APPROVED_TOKENS,
    TOKEN_SETTINGS,
)

def _knife(price_list):
    """Pass a list; last element = current price, rest = history."""
    *hist, price = price_list
    # detect_falling_knife takes full prices list including current
    return detect_falling_knife(hist + [price])


class TestFallingKnife(unittest.TestCase):

    def test_blocked_falling_knife(self):
        """
        DO NOT CHANGE — locked scenario.
        Series [1.100,1.099,1.097,1.094,1.090,1.085] must trigger knife.
        """
        detected, reason = _knife([1.101, 1.100, 1.099, 1.097, 1.094, 1.090, 1.085])
        self.assertTrue(detected, f"Expected knife; got reason={reason!r}")
        self.assertIn("accelerat", reason.lower(),
                      f"Expected acceleration mention in reason: {reason!r}")

    def test_not_blocked_mild_decline(self):
        detected, _ = _knife([1.000, 0.999, 0.998, 0.997, 0.996, 0.995])
        self.assertFalse(detected)

    def test_not_blocked_bounce(self):
        detected, _ = _knife([1.000, 0.990, 0.985, 0.988, 0.991, 0.993])
        self.assertFalse(detected)

    def test_not_blocked_insufficient_history(self):
        detected, _ = _knife([1.000, 0.990, 0.980])
        self.assertFalse(detected)

    def test_not_blocked_flat(self):
        detected, _ = _knife([1.000, 1.000, 1.000, 1.000, 1.000, 1.000])
        self.assertFalse(detected)

    def test_not_blocked_uptrend(self):
        detected, _ = _knife([1.000, 1.010, 1.025, 1.042, 1.060, 1.080])
        self.assertFalse(detected)


class TestAnalysisOnly(unittest.TestCase):

    def test_btc_in_analysis_only(self):
        self.assertIn("BTC", ANALYSIS_ONLY)

    def test_eth_in_analysis_only(self):
        self.assertIn("ETH", ANALYSIS_ONLY)

    def test_hbar_not_analysis_only(self):
        self.assertNotIn("HBAR", ANALYSIS_ONLY)

    def test_theta_not_analysis_only(self):
        self.assertNotIn("THETA", ANALYSIS_ONLY)

    def test_analysis_only_subset_of_approved(self):
        missing = ANALYSIS_ONLY - APPROVED_TOKENS
        self.assertFalse(missing, f"Missing from APPROVED_TOKENS: {missing}")


class TestTokenSettings(unittest.TestCase):
    REQUIRED = {"buy_dip", "sell_pct", "rsi_buy", "rsi_sell", "trade_usd"}

    def test_all_tokens_have_required_keys(self):
        for sym, cfg in TOKEN_SETTINGS.items():
            with self.subTest(sym=sym):
                self.assertFalse(self.REQUIRED - cfg.keys(),
                                 f"{sym} missing keys")

    def test_analysis_only_zero_trade_usd(self):
        for sym in ANALYSIS_ONLY:
            with self.subTest(sym=sym):
                self.assertEqual(TOKEN_SETTINGS[sym]["trade_usd"], 0.0)

    def test_trading_coins_positive_trade_usd(self):
        for sym, cfg in TOKEN_SETTINGS.items():
            if sym in ANALYSIS_ONLY:
                continue
            with self.subTest(sym=sym):
                self.assertGreater(cfg["trade_usd"], 0.0)

    def test_rsi_buy_below_rsi_sell(self):
        for sym, cfg in TOKEN_SETTINGS.items():
            with self.subTest(sym=sym):
                self.assertLess(cfg["rsi_buy"], cfg["rsi_sell"])


class TestApprovedTokens(unittest.TestCase):

    def test_top_oscillators_present(self):
        for sym in ("HBAR", "THETA", "ALGO", "FET"):
            with self.subTest(sym=sym):
                self.assertIn(sym, APPROVED_TOKENS)

    def test_market_leaders_present(self):
        for sym in ("BTC", "ETH"):
            with self.subTest(sym=sym):
                self.assertIn(sym, APPROVED_TOKENS)


class TestCoinPriority(unittest.TestCase):

    def test_btc_zero_allocation(self):
        self.assertEqual(TOKEN_SETTINGS["BTC"]["trade_usd"], 0.0)

    def test_eth_zero_allocation(self):
        self.assertEqual(TOKEN_SETTINGS["ETH"]["trade_usd"], 0.0)

    def test_tier1_at_least_50(self):
        for sym in ("HBAR", "THETA", "ALGO", "FET"):
            with self.subTest(sym=sym):
                self.assertGreaterEqual(TOKEN_SETTINGS[sym]["trade_usd"], 50.0)

    def test_hbar_above_xrp(self):
        self.assertGreater(TOKEN_SETTINGS["HBAR"]["trade_usd"],
                           TOKEN_SETTINGS["XRP"]["trade_usd"])

    def test_hbar_sell_target_tight(self):
        self.assertLessEqual(TOKEN_SETTINGS["HBAR"]["sell_pct"], 2.5)

    def test_algo_sell_target_meaningful(self):
        self.assertGreaterEqual(TOKEN_SETTINGS["ALGO"]["sell_pct"], 3.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
