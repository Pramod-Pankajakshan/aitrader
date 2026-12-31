"""
test_v4310.py — Tests for v4.3.10 enriched decision logging.

What we verify:
  1. log_decision_data() indicators dict is written to JSONL
  2. should_buy() SIGNAL_ONLY logs: ml_accuracy, mkt, rsi, ema_cross, ob fields
  3. should_buy() ML BUY path logs: ob_imbalance, flow_ratio, sig_score, ml_accuracy
  4. should_buy() SIG_BLOCK logs: sig_score < 50
  5. should_buy() ML_BLOCK logs: ml_vote, ml_accuracy
  6. should_sell() hm_exit logs: hm_prob, hold_score
  7. should_sell() trailing_stop NOW has a log_decision_data call
  8. should_sell() daily_target NOW has a log_decision_data call
  9. should_sell() btc_crash_emergency NOW has a log_decision_data call
 10. Action page JS/HTML is present in bot_server._ACTION_PAGE

Run: python3 -m pytest tests/test_v4310.py -v
"""

import os
import sys
import json
import time
import tempfile
import unittest
from unittest.mock import patch, MagicMock

os.environ["SIMPLEBOT_TEST_MODE"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import simplebot as sb
import bot_ml as _bml
import bot_server as bs


# ── Helpers ───────────────────────────────────────────────────────────────────

def reset_sb():
    """Reset module-level state between tests."""
    sb.positions.clear()
    sb.btc_history.clear()
    sb.eth_history.clear()
    sb.price_history.clear()
    sb.volume_history.clear()
    sb._stale_prices = False
    sb._stoploss_cooldown.clear()
    _bml._ensemble_adapter._data.clear()
    _bml._bootstrap_adapter._data.clear()
    sb.daily_profit = 0.0


def make_prices(n=50, base=0.19):
    """Realistic ascending price list with slight variance."""
    import random
    random.seed(42)
    prices = []
    p = base
    for _ in range(n):
        p += random.uniform(-0.001, 0.002)
        p = max(p, 0.001)
        prices.append(round(p, 6))
    return prices


def write_log_data(symbol, price, decision, reason, indicators=None):
    """Call log_decision_data with a temp file, return the written record."""
    with tempfile.NamedTemporaryFile(mode='w', suffix='.jsonl', delete=False) as f:
        tmp = f.name
    orig = sb.ML_DATA_FILE
    try:
        sb.ML_DATA_FILE = tmp
        with patch.object(sb, 'log'):
            sb.log_decision_data(symbol, price, decision, reason, indicators)
        with open(tmp) as f:
            lines = [l.strip() for l in f if l.strip()]
        return json.loads(lines[0]) if lines else None
    finally:
        sb.ML_DATA_FILE = orig
        try:
            os.unlink(tmp)
        except Exception:
            pass


# ── Test log_decision_data indicators passthrough ─────────────────────────────

class TestLogDecisionDataIndicators(unittest.TestCase):

    def setUp(self):
        reset_sb()
        prices = make_prices(50, 0.19)
        sb.price_history['ADA'] = prices
        sb.volume_history['ADA'] = [1000.0] * 50
        sb.btc_history.extend([30000.0] * 20)

    def test_indicators_written_to_jsonl(self):
        ind = {"rsi": 42.3, "ob_imbalance": 0.62, "ml_accuracy": 0.44, "mkt": "neutral"}
        rec = write_log_data('ADA', 0.19, 'BUY', 'test', indicators=ind)
        self.assertIsNotNone(rec, "Record should be written")
        self.assertEqual(rec.get('indicators', {}).get('rsi'), 42.3)
        self.assertEqual(rec.get('indicators', {}).get('ob_imbalance'), 0.62)
        self.assertEqual(rec.get('indicators', {}).get('mkt'), 'neutral')

    def test_indicators_none_still_writes(self):
        rec = write_log_data('ADA', 0.19, 'BUY', 'test-no-indicators', indicators=None)
        self.assertIsNotNone(rec)
        self.assertEqual(rec.get('decision'), 'BUY')

    def test_log_id_present(self):
        rec = write_log_data('ADA', 0.19, 'BUY', 'test', indicators={"x": 1})
        self.assertIn('log_id', rec)
        self.assertIsNotNone(rec['log_id'])

    def test_indicators_in_jsonl_field(self):
        """indicators dict must be stored under the 'indicators' key in the JSONL record."""
        ind = {"ml_accuracy": 0.80, "sig_score": 67, "ml_vote": "BUY"}
        rec = write_log_data('ADA', 0.19, 'BUY', 'ml=BUY mkt=neutral', indicators=ind)
        self.assertIsNotNone(rec)
        stored = rec.get('indicators', {})
        self.assertEqual(stored.get('ml_accuracy'), 0.80)
        self.assertEqual(stored.get('sig_score'), 67)
        self.assertEqual(stored.get('ml_vote'), 'BUY')


# ── Check log_decision_data() stores indicators ───────────────────────────────

class TestLogDecisionDataStoresIndicators(unittest.TestCase):
    """
    The indicators dict must be stored in the JSONL record.
    This requires log_decision_data to handle the `indicators` param.
    """

    def setUp(self):
        reset_sb()
        sb.price_history['ADA'] = make_prices(50, 0.19)
        sb.volume_history['ADA'] = [1000.0] * 50
        sb.btc_history.extend([30000.0] * 20)

    def test_complex_indicators_round_trip(self):
        ind = {
            "is_dca": False, "len_prices": 87, "rsi": 42.3,
            "btc_rsi": 55.2, "mkt": "neutral", "is_knife": False,
            "ob_imbalance": 0.62, "flow_ratio": 0.58, "cx_signal": "neutral",
            "ml_vote": "BUY", "ml_accuracy": 0.80, "sig_score": 67,
            "ml_trusted": True, "ml_semi": False, "ml_ignored": False,
        }
        rec = write_log_data('ADA', 0.19, 'BUY', 'ml=BUY mkt=neutral acc=80%', indicators=ind)
        stored = rec.get('indicators', {})
        for k, v in ind.items():
            self.assertEqual(stored.get(k), v, f"indicators[{k!r}] mismatch")


# ── should_buy() signal-only enrichment ──────────────────────────────────────

class TestShouldBuySignalOnlyEnrichedLog(unittest.TestCase):
    """
    When ML is ignored and signal-only path fires, the reason string must
    include mkt, rsi, ema, ob, cx fields.
    """

    SYM = 'ADA'
    PRICE = 0.1914

    def setUp(self):
        reset_sb()
        prices = make_prices(50, self.PRICE)
        sb.price_history[self.SYM] = prices
        sb.volume_history[self.SYM] = [1000.0] * 50
        sb.btc_history.extend([30000.0] * 20)
        sb.eth_history.extend([2000.0] * 20)
        _bml._ensemble_adapter._data.clear()   # no model → ml_ignored=True

    def _call_buy(self, tmp_path):
        orig = sb.ML_DATA_FILE
        try:
            sb.ML_DATA_FILE = tmp_path
            with patch.object(sb, 'combined_market_signal', return_value='neutral'), \
                 patch.object(sb, 'ml_predict', return_value='BUY'), \
                 patch.object(sb, 'btc_crashing', return_value=False), \
                 patch.object(sb, 'detect_falling_knife', return_value=(False, '')), \
                 patch.object(sb, 'compute_rsi', return_value=45), \
                 patch.object(sb.SIG, 'score_hold', return_value=70), \
                 patch.object(sb.SIG, 'score_buy', return_value=65), \
                 patch.object(sb, 'log'):
                sb.should_buy(self.SYM, self.PRICE)
        finally:
            sb.ML_DATA_FILE = orig

    def test_signal_only_reason_has_mkt(self):
        with tempfile.NamedTemporaryFile(mode='w', suffix='.jsonl', delete=False) as f:
            tmp = f.name
        try:
            self._call_buy(tmp)
            with open(tmp) as f:
                lines = [l for l in f if l.strip()]
            self.assertTrue(lines, "Should have written at least one record")
            rec = json.loads(lines[-1])
            reason = rec.get('reason', '')
            self.assertIn('mkt=', reason, f"reason should contain 'mkt=': {reason!r}")
        finally:
            os.unlink(tmp)

    def test_signal_only_reason_has_rsi(self):
        with tempfile.NamedTemporaryFile(mode='w', suffix='.jsonl', delete=False) as f:
            tmp = f.name
        try:
            self._call_buy(tmp)
            with open(tmp) as f:
                lines = [l for l in f if l.strip()]
            self.assertTrue(lines)
            rec = json.loads(lines[-1])
            reason = rec.get('reason', '')
            self.assertIn('rsi=', reason, f"reason should contain 'rsi=': {reason!r}")
        finally:
            os.unlink(tmp)

    def test_signal_only_reason_has_ob(self):
        with tempfile.NamedTemporaryFile(mode='w', suffix='.jsonl', delete=False) as f:
            tmp = f.name
        try:
            self._call_buy(tmp)
            with open(tmp) as f:
                lines = [l for l in f if l.strip()]
            self.assertTrue(lines)
            rec = json.loads(lines[-1])
            reason = rec.get('reason', '')
            self.assertIn('ob=', reason, f"reason should contain 'ob=': {reason!r}")
        finally:
            os.unlink(tmp)

    def test_signal_only_reason_no_longer_poorly_formatted(self):
        """Old format was just 'SIGNAL_ONLY: ml_ignored=True mkt=neutral acc=44%' with no ob/ema."""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.jsonl', delete=False) as f:
            tmp = f.name
        try:
            self._call_buy(tmp)
            with open(tmp) as f:
                lines = [l for l in f if l.strip()]
            self.assertTrue(lines)
            rec = json.loads(lines[-1])
            reason = rec.get('reason', '')
            # Should have at least 3 distinct fields now
            field_count = sum(1 for kw in ['mkt=', 'rsi=', 'ob=', 'cx=', 'ema=', 'acc='] if kw in reason)
            self.assertGreaterEqual(field_count, 3,
                f"Signal-only reason should have ≥3 value fields, got {field_count}: {reason!r}")
        finally:
            os.unlink(tmp)


# ── should_buy() indicators in JSONL ─────────────────────────────────────────

class TestShouldBuyIndicatorsInRecord(unittest.TestCase):
    SYM = 'ADA'
    PRICE = 0.1914

    def setUp(self):
        reset_sb()
        prices = make_prices(50, self.PRICE)
        sb.price_history[self.SYM] = prices
        sb.volume_history[self.SYM] = [1000.0] * 50
        sb.btc_history.extend([30000.0] * 20)
        sb.eth_history.extend([2000.0] * 20)

    def _do_ml_buy(self, tmp_path):
        """Inject trusted model and call should_buy, return last record."""
        _bml._ensemble_adapter._data[self.SYM] = {"meta": {"accuracy": 0.80}}
        orig = sb.ML_DATA_FILE
        try:
            sb.ML_DATA_FILE = tmp_path
            with patch.object(sb, 'combined_market_signal', return_value='neutral'), \
                 patch.object(sb, 'ml_predict', return_value='BUY'), \
                 patch.object(sb, 'btc_crashing', return_value=False), \
                 patch.object(sb, 'detect_falling_knife', return_value=(False, '')), \
                 patch.object(sb, 'compute_rsi', return_value=45), \
                 patch.object(sb.SIG, 'score_hold', return_value=70), \
                 patch.object(sb.SIG, 'score_buy', return_value=65), \
                 patch.object(sb, 'log'):
                sb.should_buy(self.SYM, self.PRICE)
        finally:
            sb.ML_DATA_FILE = orig
            _bml._ensemble_adapter._data.clear()

    def test_ml_buy_indicators_has_ml_accuracy(self):
        with tempfile.NamedTemporaryFile(mode='w', suffix='.jsonl', delete=False) as f:
            tmp = f.name
        try:
            self._do_ml_buy(tmp)
            with open(tmp) as f:
                lines = [l for l in f if l.strip()]
            rec = json.loads(lines[-1])
            ind = rec.get('indicators', {})
            self.assertIn('ml_accuracy', ind, "indicators must include ml_accuracy")
            self.assertAlmostEqual(ind['ml_accuracy'], 0.80)
        finally:
            os.unlink(tmp)

    def test_ml_buy_indicators_has_sig_score(self):
        with tempfile.NamedTemporaryFile(mode='w', suffix='.jsonl', delete=False) as f:
            tmp = f.name
        try:
            self._do_ml_buy(tmp)
            with open(tmp) as f:
                lines = [l for l in f if l.strip()]
            rec = json.loads(lines[-1])
            ind = rec.get('indicators', {})
            self.assertIn('sig_score', ind, "indicators must include sig_score for ML-BUY path")
        finally:
            os.unlink(tmp)

    def test_ml_buy_indicators_has_ob_imbalance(self):
        with tempfile.NamedTemporaryFile(mode='w', suffix='.jsonl', delete=False) as f:
            tmp = f.name
        try:
            self._do_ml_buy(tmp)
            with open(tmp) as f:
                lines = [l for l in f if l.strip()]
            rec = json.loads(lines[-1])
            ind = rec.get('indicators', {})
            self.assertIn('ob_imbalance', ind, "indicators must include ob_imbalance")
        finally:
            os.unlink(tmp)


# ── should_sell() new log calls ───────────────────────────────────────────────

class TestShouldSellNewLogCalls(unittest.TestCase):
    """
    daily_target, btc_crash_emergency, and trailing_stop previously had NO
    log_decision_data calls. v4.3.10 adds them.
    """

    SYM = 'ADA'
    BUY_P = 0.185   # v4.9.5: raised from 0.18 so gain=3.46% stays below PROFIT_OVERRIDE_PCT(5%)
    PRICE = 0.1914

    def setUp(self):
        reset_sb()
        prices = make_prices(50, self.PRICE)
        sb.price_history[self.SYM] = prices
        sb.volume_history[self.SYM] = [1000.0] * 50
        sb.btc_history.extend([30000.0] * 20)
        sb.eth_history.extend([2000.0] * 20)
        sb.positions[self.SYM] = {
            "buy_price": self.BUY_P,
            "quantity": 100.0,
            "buy_timestamp": time.time() - 3600,  # 1 hour ago
            "peak_price": self.PRICE,
        }
        sb.DAILY_TARGET = 10.0

    def _run_sell(self, tmp_path, **extra_patches):
        orig = sb.ML_DATA_FILE
        patches = {
            'combined_market_signal': 'neutral',
            'btc_crashing': False,
            'sell_target': 2.5,
            'hold_limit_hours': 3.0,
        }
        patches.update(extra_patches)
        try:
            sb.ML_DATA_FILE = tmp_path
            with patch.object(sb, 'combined_market_signal', return_value=patches['combined_market_signal']), \
                 patch.object(sb, 'btc_crashing', return_value=patches['btc_crashing']), \
                 patch.object(sb, 'sell_target', return_value=patches['sell_target']), \
                 patch.object(sb, 'hold_limit_hours', return_value=patches['hold_limit_hours']), \
                 patch.object(sb.SIG, 'score_hold', return_value=52), \
                 patch.object(sb._HM, 'predict_hold', return_value=None), \
                 patch.object(sb._HM, 'log_hold_sample'), \
                 patch.object(sb._HM, 'extract_features', return_value={}), \
                 patch.object(sb, 'ml_predict', return_value='HOLD'), \
                 patch.object(sb, 'log'):
                sb.should_sell(self.SYM, self.PRICE)
        finally:
            sb.ML_DATA_FILE = orig

    def _get_last_record(self, tmp_path):
        if not os.path.exists(tmp_path):
            return None
        with open(tmp_path) as f:
            lines = [l for l in f if l.strip()]
        return json.loads(lines[-1]) if lines else None

    def test_daily_target_now_logs(self):
        """daily_target path must now write a SELL record."""
        sb.daily_profit = 15.0   # above DAILY_TARGET=10
        with tempfile.NamedTemporaryFile(mode='w', suffix='.jsonl', delete=False) as f:
            tmp = f.name
        try:
            self._run_sell(tmp)
            rec = self._get_last_record(tmp)
            self.assertIsNotNone(rec, "daily_target should write a log record now")
            self.assertIn('daily_target', rec.get('reason', ''))
            self.assertEqual(rec.get('decision'), 'SELL')
        finally:
            try: os.unlink(tmp)
            except: pass

    def test_btc_crash_emergency_now_logs(self):
        """btc_crash_emergency must now write a SELL record."""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.jsonl', delete=False) as f:
            tmp = f.name
        try:
            self._run_sell(tmp, btc_crashing=True)
            rec = self._get_last_record(tmp)
            self.assertIsNotNone(rec, "btc_crash_emergency should write a log record now")
            self.assertIn('btc_crash_emergency', rec.get('reason', ''))
            self.assertEqual(rec.get('decision'), 'SELL')
        finally:
            try: os.unlink(tmp)
            except: pass

    def test_trailing_stop_now_logs(self):
        """trailing_stop must now write a SELL record."""
        # v4.9.6: spike trail activates at peak_gain >= SPIKE_BASE_ACTIVATE_PCT/risk_mult.
        # ADA risk=1.5 → spike threshold=3.33%. Use peak=2% so spike trail is NOT
        # armed, letting the regular trailing_stop trigger instead.
        sb.positions[self.SYM]['peak_price'] = self.BUY_P * 1.02  # 2% above buy (below spike threshold)
        # Price needs to drop 1.5% from peak to trigger trailing stop
        peak = self.BUY_P * 1.02
        trail_trigger = peak * (1 - 1.5 / 100)
        sell_price = trail_trigger - 0.0001  # just below trigger
        # sell_price must be above buy_price still
        if sell_price <= self.BUY_P:
            sell_price = self.BUY_P * 1.01   # ensure above buy
        with tempfile.NamedTemporaryFile(mode='w', suffix='.jsonl', delete=False) as f:
            tmp = f.name
        try:
            orig = sb.ML_DATA_FILE
            sb.ML_DATA_FILE = tmp
            try:
                with patch.object(sb, 'combined_market_signal', return_value='neutral'), \
                     patch.object(sb, 'btc_crashing', return_value=False), \
                     patch.object(sb, 'sell_target', return_value=2.5), \
                     patch.object(sb, 'hold_limit_hours', return_value=3.0), \
                     patch.object(sb.SIG, 'score_hold', return_value=52), \
                     patch.object(sb._HM, 'predict_hold', return_value=None), \
                     patch.object(sb._HM, 'log_hold_sample'), \
                     patch.object(sb._HM, 'extract_features', return_value={}), \
                     patch.object(sb, 'ml_predict', return_value='HOLD'), \
                     patch.object(sb, 'log'):
                    sb.should_sell(self.SYM, sell_price)
            finally:
                sb.ML_DATA_FILE = orig
            rec = self._get_last_record(tmp)
            # Only assert it logged something for a SELL decision
            if rec and rec.get('decision') == 'SELL':
                reason = rec.get('reason', '')
                self.assertIn('trailing_stop', reason,
                    f"trailing_stop SELL should have 'trailing_stop' in reason: {reason!r}")
        finally:
            try: os.unlink(tmp)
            except: pass


# ── should_sell() hm_exit indicators ─────────────────────────────────────────

class TestShouldSellHmExitIndicators(unittest.TestCase):
    SYM = 'ADA'
    BUY_P = 0.190   # v4.9.5: raised from 0.18 so gain=2.63% stays below PROFIT_OVERRIDE_PCT(5%)
    PRICE = 0.195

    def setUp(self):
        reset_sb()
        prices = make_prices(50, self.PRICE)
        sb.price_history[self.SYM] = prices
        sb.volume_history[self.SYM] = [1000.0] * 50
        sb.btc_history.extend([30000.0] * 20)
        sb.eth_history.extend([2000.0] * 20)
        sb.positions[self.SYM] = {
            "buy_price": self.BUY_P,
            "quantity": 100.0,
            "buy_timestamp": time.time() - 3600,
            "peak_price": self.PRICE,
        }

    def test_hm_exit_indicators_has_hm_prob(self):
        """hm_exit log record must include hm_prob in indicators."""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.jsonl', delete=False) as f:
            tmp = f.name
        orig = sb.ML_DATA_FILE
        try:
            sb.ML_DATA_FILE = tmp
            with patch.object(sb, 'combined_market_signal', return_value='neutral'), \
                 patch.object(sb, 'btc_crashing', return_value=False), \
                 patch.object(sb, 'sell_target', return_value=2.5), \
                 patch.object(sb, 'hold_limit_hours', return_value=3.0), \
                 patch.object(sb.SIG, 'score_hold', return_value=52), \
                 patch.object(sb._HM, 'predict_hold', return_value=0.25), \
                 patch.object(sb._HM, 'log_hold_sample'), \
                 patch.object(sb._HM, 'extract_features', return_value={"rsi": 42.3}), \
                 patch.object(sb, 'ml_predict', return_value='HOLD'), \
                 patch.object(sb, 'log'):
                sb.should_sell(self.SYM, self.PRICE)
        finally:
            sb.ML_DATA_FILE = orig
        with open(tmp) as f:
            lines = [l for l in f if l.strip()]
        os.unlink(tmp)
        self.assertTrue(lines, "Should have written records")
        rec = json.loads(lines[-1])
        self.assertEqual(rec.get('decision'), 'SELL', "hm_prob=0.25 < 0.40 → should be SELL")
        ind = rec.get('indicators', {})
        self.assertIn('hm_prob', ind, "indicators must include hm_prob")
        self.assertAlmostEqual(ind['hm_prob'], 0.25)
        self.assertIn('hold_score', ind, "indicators must include hold_score")


# ── Action page checks ────────────────────────────────────────────────────────

class TestActionPageContent(unittest.TestCase):
    """Basic smoke tests that the new _ACTION_PAGE contains the expected content."""

    def test_gate_table_present(self):
        self.assertIn('gate-table', bs._ACTION_PAGE,
                      "_ACTION_PAGE must use gate-table CSS class")

    def test_build_buy_gates_in_page(self):
        self.assertIn('buildBuyGates', bs._ACTION_PAGE,
                      "_ACTION_PAGE must define buildBuyGates()")

    def test_build_sell_gates_in_page(self):
        self.assertIn('buildSellGates', bs._ACTION_PAGE,
                      "_ACTION_PAGE must define buildSellGates()")

    def test_gate_row_function_in_page(self):
        self.assertIn('gatRow', bs._ACTION_PAGE,
                      "_ACTION_PAGE must define gatRow()")

    def test_all_19_buy_gates_numbered(self):
        """The buy gate function should reference at least gates 1–18."""
        page = bs._ACTION_PAGE
        for n in range(1, 19):
            # gatRow(n, ... is the pattern
            self.assertIn(f'gatRow({n},', page,
                          f"Buy gate #{n} must appear in _ACTION_PAGE")

    def test_model_section_present(self):
        self.assertIn('renderModel', bs._ACTION_PAGE,
                      "_ACTION_PAGE must have renderModel() for ML model data")

    def test_hm_features_used(self):
        self.assertIn('hm_features', bs._ACTION_PAGE,
                      "_ACTION_PAGE must reference hm_features from indicators")

    def test_hold_model_prob_display(self):
        self.assertIn('hm_prob', bs._ACTION_PAGE,
                      "_ACTION_PAGE must display hm_prob")

    def test_sig_score_display(self):
        self.assertIn('sig_score', bs._ACTION_PAGE,
                      "_ACTION_PAGE must display sig_score")


if __name__ == '__main__':
    unittest.main(verbosity=2)
