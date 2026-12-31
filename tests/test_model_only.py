"""
test_model_only.py — Unit tests for model_only mode in simplebot.py should_buy()
                     v4.9.19 regression guard

Tests:
  1. test_model_only_bypasses_b16       — pre_score < 45 (SIG returns 30), model_only ON,
                                          2 BUY votes, good acc → True (B16 bypassed)
  2. test_model_only_blocked_by_b5      — BTC crashed 3% in 1h, model_only ON, 3 BUY → False
  3. test_model_only_below_accuracy     — model_only ON, acc=0.65 < min=0.90 → falls through
  4. test_model_only_one_buy_vote       — model_only ON, acc ok, 1 BUY vote → False
  5. test_model_only_off                — model_only OFF, 3 BUY votes, low score → not True
  6. test_model_only_dca_exempt         — is_dca path skips model_only block

Bug being guarded (B16):
  In v4.9.18, pre_score < 45 gate (B16) ran BEFORE model_only → model_only never fired.
  In v4.9.19, model_only runs after B10 (BTC 1h dump), before B11–B18.
  test_model_only_bypasses_b16 confirms the fix (fails on v4.9.18, passes on v4.9.19).
"""

import sys
import os
import unittest
from unittest.mock import patch, MagicMock

# ── path setup ────────────────────────────────────────────────────────────────
BOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BOT_DIR)

# ── heavy stubs before simplebot import ───────────────────────────────────────
def _make_stub(name):
    mod = MagicMock()
    mod.__name__ = name
    sys.modules[name] = mod

for _mod in [
    "exchange_binance", "capital_manager", "signal_engine",
    "ml_data", "bootstrap_model", "tokens_config",
    "exchanges", "exchanges.aggregator",
    "xgboost", "pandas", "numpy", "ta", "ta.momentum", "ta.trend", "ta.volatility",
    "scipy", "scipy.stats",
]:
    if _mod not in sys.modules:
        _make_stub(_mod)

# tokens_config needs TRADEABLE_SYMBOLS and TOKEN_REGISTRY
tc = sys.modules["tokens_config"]
tc.TRADEABLE_SYMBOLS = ["SOL", "XRP", "UNI"]
tc.TOKEN_REGISTRY = {s: (f"{s}USD", f"{s}USD", 2, 4, 1.5, 1.0) for s in tc.TRADEABLE_SYMBOLS}
tc.TOKEN_DATA      = tc.TOKEN_REGISTRY
tc.ANALYSIS_ONLY   = set()

# capital_manager stub — full interface
cm_mod = sys.modules["capital_manager"]
class _FakeCM:
    def __init__(self, *a, **kw):
        self._state = {}
    def get_trade_size(self, *a, **kw): return 20.0
    def record_trade(self, *a, **kw): pass
    def record_sell(self, *a, **kw): pass
    def record_buy(self, *a, **kw): pass
    def record_win(self, *a, **kw): pass
    def get_ranks(self, *a, **kw): return {}
    def get_streak_start(self, sym, *a, **kw): return None
    def check_and_reset(self, *a, **kw): pass
    def reset_all(self, *a, **kw): pass
cm_mod.CapitalManager = _FakeCM

# signal_engine stub — score_buy returns 60 (above any gate) by default
se = sys.modules["signal_engine"]
class _FakeSIG:
    score = 60
    def score_buy(self, **kw): return self.score
se.SignalEngine = _FakeSIG

# ml_data stub
mld = sys.modules["ml_data"]
class _FakeMLD:
    def insert_skip(self, *a, **kw): pass
    def add_pending_skip(self, *a, **kw): pass
    def insert_buy(self, *a, **kw): pass
    def insert_sell(self, *a, **kw): pass
mld.MLData = _FakeMLD

import builtins as _builtins, getpass as _gp
_orig_input, _orig_gp = _builtins.input, _gp.getpass
_builtins.input = lambda *a, **kw: "fake_key_for_tests"
_gp.getpass    = lambda *a, **kw: "fake_pass_for_tests"
try:
    import simplebot as sb
    import bot_ml as _bml
finally:
    _builtins.input = _orig_input
    _gp.getpass    = _orig_gp


# ── helpers ───────────────────────────────────────────────────────────────────

SYM   = "SOL"
PRICE = 150.0

def _set_votes(symbol, votes):
    _bml._last_votes[symbol] = {k: v for k, v in zip(["ensemble", "bootstrap", "xgb"], votes)}

def _set_accuracy(symbol, accuracy):
    """Inject accuracy into bot_ml adapter so model_only block can read it inline."""
    _bml._ensemble_adapter._data[symbol] = {"meta": {"accuracy": accuracy, "feature_cols": []}}

def _mock_prereqs(symbol=SYM, btc_crashed=False):
    """Set up minimal state so should_buy() passes early gates and reaches model_only."""
    # Oscillating prices → RSI ~50 (neutral) — avoids RSI > 65 overbought gate.
    # Monotonically increasing prices give RSI ~100 which blocks at the RSI gate
    # before model_only is ever reached.
    sb.price_history[symbol]    = [PRICE + (0.1 if i % 2 == 0 else -0.1) for i in range(200)]
    sb.price_history_1h[symbol] = [PRICE + (0.1 if i % 2 == 0 else -0.1) for i in range(60)]
    sb.volume_history[symbol]   = [1000.0] * 200

    sb.positions.pop(symbol, None)

    sb._fear_greed_cache["value"] = 50
    sb._fear_greed_cache["label"] = "Neutral"

    # BTC 1h history — flat by default (no crash), crashed if requested
    if btc_crashed:
        # -3% over 60 candles → triggers B10 gate (btc_1h_chg < -1.5%)
        sb.btc_history.clear()
        sb.btc_history.extend([80000.0] * 59 + [77600.0])
    else:
        sb.btc_history.clear()
        sb.btc_history.extend([80000.0] * 60)

    sb.price_history["BTC"] = [80000.0] * 200
    sb.price_history["ETH"] = [3000.0]  * 200


class _LowScoreSIG:
    """score_buy returns 30 — below the B16 pre_score < 45 gate."""
    def score_buy(self, **kw): return 30

class _HighScoreSIG:
    """score_buy returns 80 — well above all score gates."""
    def score_buy(self, **kw): return 80


# ── test class ────────────────────────────────────────────────────────────────

class TestModelOnlyMode(unittest.TestCase):

    def setUp(self):
        self._orig_EX              = sb.EX
        self._orig_SIG             = sb.SIG
        self._orig_MLD             = sb.MLD
        self._orig_CM              = sb._CM
        self._orig_log             = sb.log
        self._orig_log_decision    = sb.log_decision_data
        self._orig_ml_predict      = sb.ml_predict

        fake_ex = MagicMock()
        fake_ex.get_balances.return_value   = {}
        fake_ex.get_trade_flow.return_value = None
        fake_ex.min_order_usd               = lambda s: 10.0
        sb.EX  = fake_ex
        sb.SIG = _HighScoreSIG()
        sb.MLD = _FakeMLD()
        sb._CM = _FakeCM()
        sb.log              = lambda *a, **kw: None
        sb.log_decision_data = lambda *a, **kw: None
        sb.ml_predict       = lambda sym, prices, volumes: "SELL"

    def tearDown(self):
        sb.EX              = self._orig_EX
        sb.SIG             = self._orig_SIG
        sb.MLD             = self._orig_MLD
        sb._CM             = self._orig_CM
        sb.log             = self._orig_log
        sb.log_decision_data = self._orig_log_decision
        sb.ml_predict      = self._orig_ml_predict
        _bml._last_votes.clear()
        sb.positions.clear()
        sb.btc_history.clear()
        _bml._ensemble_adapter._data.pop(SYM, None)

    # ── Test 1 ─────────────────────────────────────────────────────────────────
    def test_model_only_bypasses_b16(self):
        """
        v4.9.19 regression guard:
        SIG.score_buy returns 30 (< 45) so B16 would normally block.
        model_only is ON + 2 BUY votes + good accuracy → must return True.

        Fails on v4.9.18 (B16 fires first), passes on v4.9.19 (model_only before B16).
        """
        _mock_prereqs(SYM)
        _set_accuracy(SYM, 0.85)
        _set_votes(SYM, ["BUY", "BUY", "HOLD"])
        sb.SIG = _LowScoreSIG()   # score=30 — B16 would block without model_only

        with patch.object(sb, "read_model_only_mode",   return_value=True), \
             patch.object(sb, "read_model_only_config", return_value={"min_accuracy": 0.70}):
            result = sb.should_buy(SYM, PRICE)

        self.assertTrue(
            result,
            "model_only with 2 BUY votes must bypass the pre_score < 45 gate (B16). "
            "If this fails you are on v4.9.18 — apply the v4.9.19 fix."
        )

    # ── Test 2 ─────────────────────────────────────────────────────────────────
    def test_model_only_blocked_by_btc_crash(self):
        """
        BTC 1h crash gate (B10) must still block even when model_only is ON.
        Hard market-safety gates are NOT bypassed by model_only.
        """
        _mock_prereqs(SYM, btc_crashed=True)   # BTC -3% in last 60 candles
        _set_accuracy(SYM, 0.85)
        _set_votes(SYM, ["BUY", "BUY", "BUY"])  # 3/3 — strongest possible

        with patch.object(sb, "read_model_only_mode",   return_value=True), \
             patch.object(sb, "read_model_only_config", return_value={"min_accuracy": 0.70}):
            result = sb.should_buy(SYM, PRICE)

        self.assertFalse(
            result,
            "BTC 1h crash gate must block even when model_only is ON with 3/3 BUY votes."
        )

    # ── Test 3 ─────────────────────────────────────────────────────────────────
    def test_model_only_below_accuracy(self):
        """
        acc=0.65 < min_accuracy=0.90 → model_only falls through to normal path.
        With a low signal score the normal path also blocks → result is not True.
        """
        _mock_prereqs(SYM)
        _set_accuracy(SYM, 0.65)   # below threshold
        _set_votes(SYM, ["BUY", "BUY", "BUY"])
        sb.SIG = _LowScoreSIG()    # ensure normal path also blocks

        with patch.object(sb, "read_model_only_mode",   return_value=True), \
             patch.object(sb, "read_model_only_config", return_value={"min_accuracy": 0.90}):
            result = sb.should_buy(SYM, PRICE)

        self.assertNotEqual(
            result, True,
            "model_only must NOT return True when ml_accuracy < min_accuracy."
        )

    # ── Test 4 ─────────────────────────────────────────────────────────────────
    def test_model_only_one_buy_vote_blocks(self):
        """
        model_only requires 2+ BUY votes. 1 BUY → explicit False from model_only block.
        """
        _mock_prereqs(SYM)
        _set_accuracy(SYM, 0.85)
        _set_votes(SYM, ["BUY", "HOLD", "SELL"])  # only 1 BUY

        with patch.object(sb, "read_model_only_mode",   return_value=True), \
             patch.object(sb, "read_model_only_config", return_value={"min_accuracy": 0.70}):
            result = sb.should_buy(SYM, PRICE)

        self.assertFalse(
            result,
            "model_only with 1 BUY vote must return False (explicit block)."
        )

    # ── Test 5 ─────────────────────────────────────────────────────────────────
    def test_model_only_off_takes_normal_path(self):
        """
        model_only OFF → ensemble votes are ignored by model_only block.
        Low score on normal path → not True.
        """
        _mock_prereqs(SYM)
        _set_accuracy(SYM, 0.85)
        _set_votes(SYM, ["BUY", "BUY", "BUY"])
        sb.SIG = _LowScoreSIG()   # score=30

        with patch.object(sb, "read_model_only_mode", return_value=False):
            result = sb.should_buy(SYM, PRICE)

        self.assertNotEqual(
            result, True,
            "When model_only is OFF, ensemble votes must not trigger a buy on their own."
        )

    # ── Test 6 ─────────────────────────────────────────────────────────────────
    def test_model_only_dca_exempt(self):
        """
        is_dca=True → model_only block is skipped (condition: not is_dca).
        3/3 SELL votes in model_only would block a fresh buy, but DCA is exempt.
        """
        _mock_prereqs(SYM)
        _set_accuracy(SYM, 0.85)
        _set_votes(SYM, ["SELL", "SELL", "SELL"])  # worst possible — should not block DCA

        # Set up existing position so DCA path is triggered
        sb.positions[SYM] = {
            "buy_price": PRICE * 1.05,  # above current → drop → DCA candidate
            "qty": 1.0, "cost": PRICE * 1.05,
            "sell_target_pct": 2.5, "trade_id": "test-dca-001",
        }

        log_lines = []
        sb.log = lambda msg, *a, **kw: log_lines.append(str(msg))

        with patch.object(sb, "read_model_only_mode",   return_value=True), \
             patch.object(sb, "read_model_only_config", return_value={"min_accuracy": 0.70}):
            try:
                sb.should_buy(SYM, PRICE)
            except Exception:
                pass  # DCA path may raise for other reasons in stub env

        model_only_blocked = any("MODEL_ONLY BLOCK" in l for l in log_lines)
        self.assertFalse(
            model_only_blocked,
            "model_only must NOT block DCA buys (is_dca=True skips the block)."
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
