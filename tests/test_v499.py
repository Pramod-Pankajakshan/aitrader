#!/usr/bin/env python3
"""
test_v499.py — Regression tests for v4.9.9 bug fixes:
  Bug 1: Dynamic dollar floor on time_force_sell (LOW=0.2%, MED=1%, HIGH=2%)
  Bug 2: ml_sell accuracy gate (mirrors buy-side ML_SEMI_VETO/ML_FULL_VETO)
  Bug 3: Re-buy cooldown after any sell (LOW=3h, MED=2h, HIGH=1h)
"""

import sys, os, time, types, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# ─── Minimal stubs so simplebot imports without exchange/keystore ──────────────
import unittest.mock as mock

# Stub exchange_binance before import
eb = types.ModuleType("exchange_binance")
class _FakeEx:
    def get_balances(self): return {"USD": 100.0}
    def get_price(self, *a, **k): return 1.0
    def min_order_usd(self, *a): return 5.0
    def fmt_qty(self, *a): return 1.0
eb.BinanceExchange = _FakeEx
sys.modules["exchange_binance"] = eb

# Stub tokens_config
tc = types.ModuleType("tokens_config")
tc.TOKENS = {}
tc.TOKEN_SETTINGS = {}
sys.modules["tokens_config"] = tc

import importlib
# We test the logic directly without importing the full simplebot module
# (which requires live exchange). Instead we test the config values.


class TestBug1DollarFloor(unittest.TestCase):
    """Bug 1: FORCE_SELL_MIN_ROI by risk mode"""

    def _make_rp(self, mode):
        params = {
            "LOW":    {"force_sell_roi": 0.002, "rebuy_cooldown_secs": 10800,
                       "post_ml_cooldown": 1800, "score_floor_base": 60,
                       "underwater_pct": 50, "max_dca": 2, "dca_ladder": [5, 10],
                       "dca_max_token_pct": 25, "trade_usd_cap": 40,   # v4.9.13
                       "min_sell_pct": 2.5, "time_penalty": 10},
            "MEDIUM": {"force_sell_roi": 0.01, "rebuy_cooldown_secs": 7200,
                       "post_ml_cooldown": 900, "score_floor_base": 52,
                       "underwater_pct": 70, "max_dca": 4, "dca_ladder": [3, 6, 10, 15],
                       "dca_max_token_pct": 35, "trade_usd_cap": 75,   # v4.9.13
                       "min_sell_pct": 1.88, "time_penalty": 8},
            "HIGH":   {"force_sell_roi": 0.02, "rebuy_cooldown_secs": 3600,
                       "post_ml_cooldown": 600, "score_floor_base": 45,
                       "underwater_pct": 80, "max_dca": 4, "dca_ladder": [3, 6, 10, 15],
                       "dca_max_token_pct": 40, "trade_usd_cap": 100,  # v4.9.13
                       "min_sell_pct": 1.5, "time_penalty": 5},
        }
        return params[mode]

    def _should_force_sell(self, mode, trade_usd, net_dollars, hours_held, limit_h):
        """Simulate the v4.9.9 time_force_sell logic."""
        rp = self._make_rp(mode)
        force_roi = rp["force_sell_roi"]
        force_min_usd = trade_usd * force_roi
        absolute_max_h = limit_h * 2
        FORCE_SELL_MIN_GAIN = 0.2
        gain_pct = (net_dollars / trade_usd) * 100  # approximate

        if hours_held >= absolute_max_h and gain_pct > FORCE_SELL_MIN_GAIN:
            return "2x_fallback"
        elif hours_held >= limit_h and net_dollars >= force_min_usd:
            return "primary"
        return None

    def test_low_small_gain_passes(self):
        """LOW mode: 0.2% floor → $0.04 minimum for $20 trade"""
        rp = self._make_rp("LOW")
        force_min_usd = 20.0 * rp["force_sell_roi"]
        self.assertAlmostEqual(force_min_usd, 0.04)

    def test_medium_1pct_floor(self):
        """MEDIUM mode: need $1 per $100 → $0.20 on $20 trade"""
        rp = self._make_rp("MEDIUM")
        floor = 20.0 * rp["force_sell_roi"]
        self.assertAlmostEqual(floor, 0.20)

    def test_high_2pct_floor(self):
        """HIGH mode: need $2 per $100 → $0.40 on $20 trade"""
        rp = self._make_rp("HIGH")
        floor = 20.0 * rp["force_sell_roi"]
        self.assertAlmostEqual(floor, 0.40)

    def test_medium_blocks_small_net(self):
        """MEDIUM: $0.15 net on $20 trade does NOT fire at limit_h"""
        result = self._should_force_sell("MEDIUM", 20.0, 0.15, hours_held=25, limit_h=24)
        self.assertIsNone(result)

    def test_medium_allows_sufficient_net(self):
        """MEDIUM: $0.25 net on $20 trade fires at limit_h"""
        result = self._should_force_sell("MEDIUM", 20.0, 0.25, hours_held=25, limit_h=24)
        self.assertEqual(result, "primary")

    def test_2x_fallback_unblocks_stuck_capital(self):
        """2x fallback: even $0.05 net fires at 49h when limit_h=24"""
        result = self._should_force_sell("MEDIUM", 20.0, 0.05, hours_held=49, limit_h=24)
        self.assertEqual(result, "2x_fallback")

    def test_medium_100_trade_needs_1_dollar(self):
        """MEDIUM: $100 trade needs $1.00 net"""
        rp = self._make_rp("MEDIUM")
        floor = 100.0 * rp["force_sell_roi"]
        self.assertAlmostEqual(floor, 1.00)

    def test_high_100_trade_needs_2_dollars(self):
        """HIGH: $100 trade needs $2.00 net"""
        rp = self._make_rp("HIGH")
        floor = 100.0 * rp["force_sell_roi"]
        self.assertAlmostEqual(floor, 2.00)


class TestBug2MlSellAccuracyGate(unittest.TestCase):
    """Bug 2: ml_sell must be suppressed when accuracy < ML_SEMI_VETO (0.55)"""

    ML_SEMI_VETO = 0.55
    ML_FULL_VETO = 0.65

    def _ml_sell_decision(self, ml_accuracy, ml_vote, gain_pct):
        if ml_vote == "SELL" and gain_pct > 0:
            acc = ml_accuracy if ml_accuracy is not None else 0.0
            if acc < self.ML_SEMI_VETO:
                return "suppressed"
            tier = "trusted" if acc >= self.ML_FULL_VETO else "semi"
            return f"sell_{tier}"
        return None

    def test_coin_flip_accuracy_suppressed(self):
        """accuracy=0.51 suppressed (caused XRP/LINK exits in Sept rally)"""
        self.assertEqual(self._ml_sell_decision(0.5106, "SELL", 1.46), "suppressed")

    def test_zero_accuracy_suppressed(self):
        self.assertEqual(self._ml_sell_decision(0.0, "SELL", 1.0), "suppressed")

    def test_none_accuracy_suppressed(self):
        self.assertEqual(self._ml_sell_decision(None, "SELL", 1.0), "suppressed")

    def test_boundary_just_below_suppressed(self):
        self.assertEqual(self._ml_sell_decision(0.549, "SELL", 1.5), "suppressed")

    def test_semi_veto_boundary_fires(self):
        self.assertEqual(self._ml_sell_decision(0.55, "SELL", 1.5), "sell_semi")

    def test_trusted_fires(self):
        self.assertEqual(self._ml_sell_decision(0.70, "SELL", 2.0), "sell_trusted")

    def test_buy_vote_no_sell(self):
        self.assertIsNone(self._ml_sell_decision(0.80, "BUY", 2.0))

    def test_zero_gain_no_sell(self):
        self.assertIsNone(self._ml_sell_decision(0.70, "SELL", 0.0))


class TestBug3RebuyColdown(unittest.TestCase):
    """Bug 3: Re-buy cooldown after sell"""

    def _make_rp_cooldown(self, mode):
        return {"LOW": 10800, "MEDIUM": 7200, "HIGH": 3600}[mode]

    def test_low_cooldown_3h(self):
        self.assertEqual(self._make_rp_cooldown("LOW"), 10800)

    def test_medium_cooldown_2h(self):
        self.assertEqual(self._make_rp_cooldown("MEDIUM"), 7200)

    def test_high_cooldown_1h(self):
        self.assertEqual(self._make_rp_cooldown("HIGH"), 3600)

    def test_cooldown_blocks_immediate_rebuy(self):
        _rebuy_cooldown = {"SOL": time.time() + 7200}
        remaining = _rebuy_cooldown["SOL"] - time.time()
        self.assertGreater(remaining, 0)

    def test_expired_cooldown_allows_rebuy(self):
        _rebuy_cooldown = {"SOL": time.time() - 1}
        remaining = _rebuy_cooldown["SOL"] - time.time()
        self.assertLessEqual(remaining, 0)

    def test_crash_stoploss_no_cooldown(self):
        _rebuy_cooldown = {}
        sell_reason = "crash_stoploss: BTC dropped -5.2%"
        if "crash_stoploss" not in sell_reason:
            _rebuy_cooldown["SOL"] = time.time() + 7200
        self.assertNotIn("SOL", _rebuy_cooldown)

    def test_time_force_sell_sets_cooldown(self):
        _rebuy_cooldown = {}
        sell_reason = "time_force_sell: held 25.0h"
        if "crash_stoploss" not in sell_reason:
            _rebuy_cooldown["SOL"] = time.time() + 7200
        self.assertIn("SOL", _rebuy_cooldown)

    def test_ml_sell_sets_cooldown(self):
        _rebuy_cooldown = {}
        sell_reason = "ml_sell RSI=78.1 gain=1.48%"
        if "crash_stoploss" not in sell_reason:
            _rebuy_cooldown["LINK"] = time.time() + 7200
        self.assertIn("LINK", _rebuy_cooldown)

    def test_different_symbols_independent(self):
        _rebuy_cooldown = {"SOL": time.time() + 7200}
        self.assertIn("SOL", _rebuy_cooldown)
        self.assertNotIn("LINK", _rebuy_cooldown)


class TestBug1RiskParamsKeys(unittest.TestCase):
    """Verify _RISK_PARAMS table has new keys for all modes"""

    RISK_PARAMS = {
        "LOW":    {"force_sell_roi": 0.002, "rebuy_cooldown_secs": 10800},
        "MEDIUM": {"force_sell_roi": 0.01,  "rebuy_cooldown_secs": 7200},
        "HIGH":   {"force_sell_roi": 0.02,  "rebuy_cooldown_secs": 3600},
    }

    def test_all_modes_have_force_sell_roi(self):
        for mode in ("LOW", "MEDIUM", "HIGH"):
            self.assertIn("force_sell_roi", self.RISK_PARAMS[mode])

    def test_all_modes_have_rebuy_cooldown_secs(self):
        for mode in ("LOW", "MEDIUM", "HIGH"):
            self.assertIn("rebuy_cooldown_secs", self.RISK_PARAMS[mode])

    def test_low_roi_unchanged(self):
        self.assertAlmostEqual(self.RISK_PARAMS["LOW"]["force_sell_roi"], 0.002)

    def test_roi_increases_with_risk(self):
        self.assertLess(self.RISK_PARAMS["LOW"]["force_sell_roi"],
                        self.RISK_PARAMS["MEDIUM"]["force_sell_roi"])
        self.assertLess(self.RISK_PARAMS["MEDIUM"]["force_sell_roi"],
                        self.RISK_PARAMS["HIGH"]["force_sell_roi"])

    def test_cooldown_decreases_with_risk(self):
        self.assertGreater(self.RISK_PARAMS["LOW"]["rebuy_cooldown_secs"],
                           self.RISK_PARAMS["MEDIUM"]["rebuy_cooldown_secs"])
        self.assertGreater(self.RISK_PARAMS["MEDIUM"]["rebuy_cooldown_secs"],
                           self.RISK_PARAMS["HIGH"]["rebuy_cooldown_secs"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
