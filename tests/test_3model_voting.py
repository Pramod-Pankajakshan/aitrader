"""
tests/test_3model_voting.py — 3-Model Architecture Tests  (v4.9.28)

Tests for:
  - model_price_rise.py: PriceRise model initialises and returns correct types
  - model_experience.py: stub returns None
  - model_rule.py: stub returns None
  - bot_ml.py weighted vote logic: mandatory gate, score calculation, threshold

These tests use mocking so they don't require real .pkl files.
"""

import sys
import os
import json
import unittest
from unittest.mock import MagicMock, patch, PropertyMock
import tempfile

# Add parent dir to path so we can import the bot modules
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


# ── Helpers ────────────────────────────────────────────────────────────────────

def _make_prices(n=60, start=1.0, delta=0.01):
    """Generate monotonically rising price series."""
    return [start + i * delta for i in range(n)]

def noop_log(msg, level="INFO"):
    pass


# ─────────────────────────────────────────────────────────────────────────────
# 1. model_experience stub
# ─────────────────────────────────────────────────────────────────────────────

class TestExperienceStub(unittest.TestCase):

    def setUp(self):
        import model_experience
        model_experience.init(noop_log, db_path="")

    def test_predict_returns_none(self):
        """Stub always returns None — no model trained yet."""
        import model_experience
        result = model_experience.predict("BTC", _make_prices(), [1.0]*60)
        self.assertIsNone(result)

    def test_accuracy_returns_none(self):
        import model_experience
        self.assertIsNone(model_experience.get_accuracy("BTC"))

    def test_buy_precision_returns_none(self):
        import model_experience
        self.assertIsNone(model_experience.get_buy_precision("BTC"))

    def test_votes_returns_empty_dict(self):
        import model_experience
        self.assertEqual(model_experience.get_votes("BTC"), {})

    def test_load_is_noop(self):
        """load() must not raise — no models needed yet."""
        import model_experience
        model_experience.load({"BTC": "BTCUSDT"})   # should not raise


# ─────────────────────────────────────────────────────────────────────────────
# 2. model_rule stub
# ─────────────────────────────────────────────────────────────────────────────

class TestRuleStub(unittest.TestCase):

    def setUp(self):
        import model_rule
        model_rule.init(noop_log)

    def test_predict_returns_none(self):
        import model_rule
        result = model_rule.predict("ETH", prices=_make_prices(), volumes=[1.0]*60)
        self.assertIsNone(result)

    def test_predict_with_features_dict(self):
        import model_rule
        result = model_rule.predict("ETH", features_dict={"rsi": 45})
        self.assertIsNone(result)

    def test_accuracy_returns_none(self):
        import model_rule
        self.assertIsNone(model_rule.get_accuracy("ETH"))

    def test_load_is_noop(self):
        import model_rule
        model_rule.load({"ETH": "ETHUSDT"})   # should not raise


# ─────────────────────────────────────────────────────────────────────────────
# 3. bot_ml weighted vote — mandatory gate (PriceRise)
# ─────────────────────────────────────────────────────────────────────────────

class TestBotMlWeightedVote(unittest.TestCase):
    """
    Tests for the orchestrator's weighted vote logic.
    We mock model_price_rise.predict and model_experience.predict etc.
    """

    def _make_config(self, exp=False, rule=False, threshold=0.70,
                     weights=None) -> dict:
        return {
            "enabled": True,
            "min_accuracy": 20,
            "experience_model_enabled": exp,
            "rule_model_enabled": rule,
            "voting_mode": "weighted",
            "buy_weight_threshold": threshold,
            "weights": weights or {"price_rise": 0.50, "experience": 0.30, "rule": 0.20},
        }

    def _init_bot_ml(self, config: dict, tmp_dir: str):
        """Write config and init bot_ml with mocked exchange."""
        cfg_path = os.path.join(tmp_dir, "model_only_config.json")
        with open(cfg_path, "w") as f:
            json.dump(config, f)

        import bot_ml
        import model_price_rise
        import model_experience
        import model_rule

        # Re-init to pick up new config path
        model_price_rise.init(noop_log, tmp_dir, {})
        model_experience.init(noop_log, "")
        model_rule.init(noop_log)

        mock_ex = MagicMock()
        # inject directly
        bot_ml._log        = noop_log
        bot_ml._TOKENS     = {"BTC": "BTCUSDT"}
        bot_ml._MODELS_DIR = tmp_dir
        bot_ml._EX         = mock_ex
        bot_ml._CONFIG_PATH = cfg_path
        return bot_ml

    # ── Gate: PriceRise HOLD → result is HOLD ─────────────────────────────────

    def test_mandatory_gate_hold_blocks_buy(self):
        """PriceRise=HOLD → overall HOLD, never BUY."""
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._make_config(exp=False, rule=False)
            ml  = self._init_bot_ml(cfg, tmp)
            with patch("model_price_rise.predict", return_value="HOLD"):
                result = ml.predict("BTC", _make_prices(), [1.0]*60)
        self.assertEqual(result, "HOLD")

    def test_mandatory_gate_sell_propagates(self):
        """PriceRise=SELL → overall SELL."""
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._make_config(exp=False, rule=False)
            ml  = self._init_bot_ml(cfg, tmp)
            with patch("model_price_rise.predict", return_value="SELL"):
                result = ml.predict("BTC", _make_prices(), [1.0]*60)
        self.assertEqual(result, "SELL")

    def test_mandatory_gate_none_propagates(self):
        """PriceRise=None → overall None (no model/no data)."""
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._make_config(exp=False, rule=False)
            ml  = self._init_bot_ml(cfg, tmp)
            with patch("model_price_rise.predict", return_value=None):
                result = ml.predict("BTC", _make_prices(), [1.0]*60)
        self.assertIsNone(result)

    # ── Only PriceRise active → BUY passes at 1.0 normalized weight ───────────

    def test_price_rise_only_buy_passes(self):
        """PriceRise=BUY, others disabled → score=1.0 >= 0.70 → BUY."""
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._make_config(exp=False, rule=False, threshold=0.70)
            ml  = self._init_bot_ml(cfg, tmp)
            with patch("model_price_rise.predict", return_value="BUY"):
                result = ml.predict("BTC", _make_prices(), [1.0]*60)
        self.assertEqual(result, "BUY")

    # ── All 3 active, only PriceRise BUY → score=0.50 < 0.70 → HOLD ──────────

    def test_three_models_only_price_rise_buy_blocked(self):
        """
        All 3 models enabled. PriceRise=BUY, Experience=HOLD, Rule=HOLD.
        score = 0.50 / 1.00 = 0.50 < 0.70 → HOLD.
        """
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._make_config(exp=True, rule=True, threshold=0.70)
            ml  = self._init_bot_ml(cfg, tmp)
            with patch("model_price_rise.predict", return_value="BUY"), \
                 patch("model_experience.predict",  return_value="HOLD"), \
                 patch("model_rule.predict",         return_value="HOLD"):
                result = ml.predict("BTC", _make_prices(), [1.0]*60)
        self.assertEqual(result, "HOLD")

    def test_three_models_price_rise_and_experience_buy_passes(self):
        """
        PriceRise=BUY, Experience=BUY, Rule=HOLD.
        score = (0.50 + 0.30) / 1.00 = 0.80 >= 0.70 → BUY.
        """
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._make_config(exp=True, rule=True, threshold=0.70)
            ml  = self._init_bot_ml(cfg, tmp)
            with patch("model_price_rise.predict", return_value="BUY"), \
                 patch("model_experience.predict",  return_value="BUY"), \
                 patch("model_rule.predict",         return_value="HOLD"):
                result = ml.predict("BTC", _make_prices(), [1.0]*60)
        self.assertEqual(result, "BUY")

    def test_three_models_all_buy(self):
        """All 3 BUY → score=1.00 → BUY."""
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._make_config(exp=True, rule=True, threshold=0.70)
            ml  = self._init_bot_ml(cfg, tmp)
            with patch("model_price_rise.predict", return_value="BUY"), \
                 patch("model_experience.predict",  return_value="BUY"), \
                 patch("model_rule.predict",         return_value="BUY"):
                result = ml.predict("BTC", _make_prices(), [1.0]*60)
        self.assertEqual(result, "BUY")

    # ── Stub models return None → treated as absent (not counted) ─────────────

    def test_stub_none_excluded_from_weight(self):
        """
        Experience enabled but returns None (stub) → excluded from active pool.
        Only PriceRise counted → normalized to 1.0 → BUY passes.
        """
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._make_config(exp=True, rule=False, threshold=0.70)
            ml  = self._init_bot_ml(cfg, tmp)
            with patch("model_price_rise.predict", return_value="BUY"), \
                 patch("model_experience.predict",  return_value=None):
                result = ml.predict("BTC", _make_prices(), [1.0]*60)
        self.assertEqual(result, "BUY")

    # ── Backward compat: get_ensemble_votes() still works ─────────────────────

    def test_get_ensemble_votes_returns_dict(self):
        """get_ensemble_votes() must return a dict (may be empty)."""
        import bot_ml
        result = bot_ml.get_ensemble_votes("UNKNOWN_SYM")
        self.assertIsInstance(result, dict)

    # ── Cooldown helpers ───────────────────────────────────────────────────────

    def test_post_ml_cooldown_not_active_initially(self):
        import bot_ml
        bot_ml._post_ml_sell.clear()
        self.assertFalse(bot_ml.in_post_ml_cooldown("BTC"))

    def test_set_and_check_post_ml_cooldown(self):
        import bot_ml
        bot_ml._post_ml_sell.clear()
        bot_ml.set_post_ml_sell("BTC", 3600)
        self.assertTrue(bot_ml.in_post_ml_cooldown("BTC"))

    def test_clear_post_ml_cooldown(self):
        import bot_ml
        bot_ml.set_post_ml_sell("BTC", 3600)
        bot_ml.clear_post_ml_sell("BTC")
        self.assertFalse(bot_ml.in_post_ml_cooldown("BTC"))


# ─────────────────────────────────────────────────────────────────────────────
# 4. model_price_rise unit tests (no real .pkl needed)
# ─────────────────────────────────────────────────────────────────────────────

class TestPriceRiseUnit(unittest.TestCase):

    def setUp(self):
        import model_price_rise
        model_price_rise.init(noop_log, "/nonexistent/models", {})

    def test_predict_returns_none_with_insufficient_candles(self):
        """< 30 hourly candles → None (insufficient data)."""
        import model_price_rise
        ph = {"BTC": [1.0, 2.0, 3.0]}   # only 3 candles
        model_price_rise._price_history_1h = ph
        result = model_price_rise.predict("BTC", [], [])
        self.assertIsNone(result)

    def test_predict_returns_none_with_no_model(self):
        """No .pkl loaded for sym → None."""
        import model_price_rise
        ph = {"BTC": [float(i) for i in range(60)]}
        model_price_rise._price_history_1h = ph
        # No model loaded for BTC → ensemble.has("BTC") = False
        # → bootstrap.has("BTC") = False → votes = {} → None
        result = model_price_rise.predict("BTC", [], [])
        self.assertIsNone(result)

    def test_get_accuracy_returns_none_without_model(self):
        import model_price_rise
        self.assertIsNone(model_price_rise.get_accuracy("BTC"))

    def test_get_buy_precision_returns_none_without_model(self):
        import model_price_rise
        self.assertIsNone(model_price_rise.get_buy_precision("BTC"))

    def test_get_votes_returns_empty_before_predict(self):
        import model_price_rise
        model_price_rise._last_votes.clear()
        self.assertEqual(model_price_rise.get_votes("BTC"), {})

    def test_reset_clears_state(self):
        import model_price_rise
        model_price_rise._last_votes["BTC"] = {"ensemble": "BUY"}
        model_price_rise.reset()
        self.assertEqual(model_price_rise._last_votes, {})

    def test_init_creates_adapters(self):
        import model_price_rise
        model_price_rise.init(noop_log, "/tmp", {})
        self.assertIsNotNone(model_price_rise._ensemble_adapter)
        self.assertIsNotNone(model_price_rise._bootstrap_adapter)


# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    unittest.main(verbosity=2)
