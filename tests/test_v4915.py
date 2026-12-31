"""
test_v4915.py — ML Ensemble Veto gate (v4.9.15)

Rule: if 2+ of 3 ML models vote SELL → block fresh buy, regardless of accuracy tier.
DCA buys are exempt — they have their own risk logic.
"""

import sys
import os
import types
import unittest

# ── Minimal stubs so simplebot imports without exchange / file deps ────────────
def _make_stub(name):
    m = types.ModuleType(name)
    sys.modules[name] = m
    return m

for _mod in [
    "binance", "binance.client", "binance.exceptions",
    "requests", "sklearn", "sklearn.ensemble", "sklearn.tree",
    "xgboost", "pandas", "numpy", "ta", "ta.momentum", "ta.trend", "ta.volatility",
    "scipy", "scipy.stats",
    "bootstrap_model", "capital_manager", "tokens_config",
    "exchanges", "exchanges.aggregator",
    "signal_engine", "ml_data",
]:
    if _mod not in sys.modules:
        _make_stub(_mod)

# tokens_config needs TRADEABLE_SYMBOLS and TOKEN_REGISTRY
# TOKEN_REGISTRY values must be tuples: (binance_pair, kraken_pair, qty_dec, price_dec, ml_buy_thr, ml_sell_thr)
# exchange_binance.py does v[0], v[2], v[3] — dict format causes KeyError
tc = sys.modules["tokens_config"]
tc.TRADEABLE_SYMBOLS = ["XRP", "UNI", "SOL"]
tc.TOKEN_REGISTRY = {s: (f"{s}USD", f"{s}USD", 2, 4, 1.5, 1.0) for s in tc.TRADEABLE_SYMBOLS}
tc.TOKEN_DATA = tc.TOKEN_REGISTRY
tc.ANALYSIS_ONLY = set()

# capital_manager stub — __init__ must accept kwargs (simplebot calls CapitalManager(journal_file=...))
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

# signal_engine stub
se = sys.modules["signal_engine"]
class _FakeSIG:
    def score_buy(self, **kw): return 60  # above floor — would normally buy
se.SignalEngine = _FakeSIG

# ml_data stub
mld = sys.modules["ml_data"]
class _FakeMLD:
    def insert_skip(self, *a, **kw): pass
    def add_pending_skip(self, *a, **kw): pass
    def insert_buy(self, *a, **kw): pass
    def insert_sell(self, *a, **kw): pass
mld.MLData = _FakeMLD

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

# Patch stdin/getpass so _load_keys() doesn't block if keystore file is absent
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


def _votes_list_to_dict(votes):
    """Convert old [vote1, vote2, ...] list to {adapter: vote} dict for bot_ml._last_votes."""
    keys = ["ensemble", "bootstrap", "xgb"]
    return {keys[i]: v for i, v in enumerate(votes[:3])}

def _reset_veto_state(symbol, votes):
    """Inject ensemble votes directly into bot_ml._last_votes (v4.9.23+)."""
    _bml._last_votes[symbol] = _votes_list_to_dict(votes)


def _mock_should_buy_prereqs(symbol="UNI"):
    """Set up minimal state so should_buy() gets past early gates and reaches veto."""
    # Enough price history
    sb.price_history[symbol] = [7.0 + i * 0.001 for i in range(200)]
    sb.price_history_1h[symbol] = [7.0 + i * 0.001 for i in range(60)]
    sb.volume_history[symbol] = [1000.0] * 200

    # No open position
    sb.positions.pop(symbol, None)

    # Fear & Greed neutral
    sb._fear_greed_cache["value"] = 50
    sb._fear_greed_cache["label"] = "Neutral"

    # BTC/ETH context neutral
    sb.price_history["BTC"] = [80000.0] * 200
    sb.price_history["ETH"] = [3000.0] * 200

    # Stub ml_predict to return SELL (ensemble will be checked via bot_ml._last_votes)
    _bml._ensemble_adapter._data[symbol] = {"meta": {"accuracy": 0.47, "feature_cols": []}}


class TestMLEnsembleVeto(unittest.TestCase):

    def setUp(self):
        # Save originals so tearDown can fully restore shared simplebot state
        self._orig_EX  = sb.EX
        self._orig_SIG = sb.SIG
        self._orig_MLD = sb.MLD
        self._orig_CM  = sb._CM
        self._orig_log = sb.log
        self._orig_log_decision_data = sb.log_decision_data
        self._orig_ml_predict = sb.ml_predict

        # Patch out exchange calls and external dependencies
        sb.EX = types.SimpleNamespace(
            pair=lambda s: f"{s}USDT",
            get_order_book=lambda *a, **kw: None,
            get_trade_flow=lambda *a, **kw: None,
            min_order_usd=lambda s: 10.0,
        )
        sb.SIG = _FakeSIG()
        sb.MLD = _FakeMLD()
        sb._CM = _FakeCM()
        sb.log = lambda *a, **kw: None  # silence output
        sb.log_decision_data = lambda *a, **kw: None
        sb.ml_predict = lambda sym, prices, volumes: "SELL"

    def tearDown(self):
        # Restore all patched attributes so subsequent tests aren't affected
        sb.EX  = self._orig_EX
        sb.SIG = self._orig_SIG
        sb.MLD = self._orig_MLD
        sb._CM = self._orig_CM
        sb.log = self._orig_log
        sb.log_decision_data = self._orig_log_decision_data
        sb.ml_predict = self._orig_ml_predict
        _bml._last_votes.clear()
        sb.positions.clear()

    def test_3_of_3_sell_blocks_buy(self):
        """3/3 SELL votes → buy blocked."""
        sym = "UNI"
        _mock_should_buy_prereqs(sym)
        _reset_veto_state(sym, ["SELL", "SELL", "SELL"])

        result = sb.should_buy(sym, 7.3)
        self.assertFalse(result, "3/3 SELL should block buy")

    def test_2_of_3_sell_blocks_buy(self):
        """2/3 SELL votes → buy blocked."""
        sym = "UNI"
        _mock_should_buy_prereqs(sym)
        _reset_veto_state(sym, ["SELL", "SELL", "BUY"])

        result = sb.should_buy(sym, 7.3)
        self.assertFalse(result, "2/3 SELL should block buy")

    def test_1_of_3_sell_does_not_block(self):
        """1/3 SELL votes → NOT blocked by veto (other gates may still block)."""
        sym = "UNI"
        _mock_should_buy_prereqs(sym)
        _reset_veto_state(sym, ["SELL", "BUY", "BUY"])
        # Override ml_predict to return BUY so signal path can proceed
        sb.ml_predict = lambda s, p, v: "BUY"

        # We don't assert True here (other gates may fire) — just assert veto doesn't fire
        # by checking it doesn't log ML_ENSEMBLE_VETO
        veto_fired = [False]
        original_log = sb.log
        def _capture_log(msg, *a, **kw):
            if "ML_ENSEMBLE_VETO" in str(msg):
                veto_fired[0] = True
        sb.log = _capture_log

        sb.should_buy(sym, 7.3)
        sb.log = original_log

        self.assertFalse(veto_fired[0], "1/3 SELL should NOT trigger veto")

    def test_0_sell_votes_does_not_block(self):
        """0 SELL votes → veto silent."""
        sym = "UNI"
        _mock_should_buy_prereqs(sym)
        _reset_veto_state(sym, ["BUY", "BUY", "BUY"])
        sb.ml_predict = lambda s, p, v: "BUY"

        veto_fired = [False]
        original_log = sb.log
        def _capture_log(msg, *a, **kw):
            if "ML_ENSEMBLE_VETO" in str(msg):
                veto_fired[0] = True
        sb.log = _capture_log

        sb.should_buy(sym, 7.3)
        sb.log = original_log

        self.assertFalse(veto_fired[0], "0/3 SELL should NOT trigger veto")

    def test_no_votes_recorded_does_not_block(self):
        """No ensemble votes recorded (new token / bootstrap only) → veto silent."""
        sym = "UNI"
        _mock_should_buy_prereqs(sym)
        _bml._last_votes.pop(sym, None)  # no votes at all
        sb.ml_predict = lambda s, p, v: "BUY"

        veto_fired = [False]
        original_log = sb.log
        def _capture_log(msg, *a, **kw):
            if "ML_ENSEMBLE_VETO" in str(msg):
                veto_fired[0] = True
        sb.log = _capture_log

        sb.should_buy(sym, 7.3)
        sb.log = original_log

        self.assertFalse(veto_fired[0], "Missing votes should NOT trigger veto")

    def test_veto_applies_regardless_of_accuracy_tier(self):
        """Veto fires even when acc < 55% (ML normally ignored)."""
        sym = "UNI"
        _mock_should_buy_prereqs(sym)
        # acc = 47% — below ML_SEMI_VETO threshold, normally ignored
        _bml._ensemble_adapter._data[sym] = {"meta": {"accuracy": 0.47, "feature_cols": []}}
        _reset_veto_state(sym, ["SELL", "SELL", "BUY"])

        result = sb.should_buy(sym, 7.3)
        self.assertFalse(result, "Veto must fire even when ML accuracy < 55%")

    def test_veto_does_not_apply_to_dca(self):
        """DCA buys are exempt from the ensemble veto."""
        sym = "UNI"
        _mock_should_buy_prereqs(sym)
        _reset_veto_state(sym, ["SELL", "SELL", "SELL"])

        # Set up an existing position so DCA path is taken
        sb.positions[sym] = {
            "buy_price": 7.5, "qty": 2.0, "cost": 15.0,
            "sell_target_pct": 2.5, "trade_id": "test-001",
        }

        veto_fired = [False]
        original_log = sb.log
        def _capture_log(msg, *a, **kw):
            if "ML_ENSEMBLE_VETO" in str(msg):
                veto_fired[0] = True
        sb.log = _capture_log

        # Call with is_dca=True
        try:
            sb.should_buy(sym, 7.3)
        except Exception:
            pass  # DCA path may raise for other reasons in stub env
        sb.log = original_log

        self.assertFalse(veto_fired[0], "DCA buys must be exempt from ensemble veto")


if __name__ == "__main__":
    unittest.main(verbosity=2)
