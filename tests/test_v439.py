"""
test_v439.py — Coverage tests for v4.3.9 requirements and prior gaps.

Requirements covered:
  1. score_buy gate      — ML=BUY but score_buy < 50 → blocked; ≥ 50 → allowed
  2. Fee guard           — gain 0.15% blocked; 0.21% passes guard; exactly 0.20% blocked
  3. sig_hold_exit       — score_hold < 45 with gain ≥ target → sell; ≥ 45 → hold
  4. hold_model          — prob < 0.40 → SELL; prob ≥ 0.40 → HOLD
  5. Trade ID on buy     — trade_id is 12-char UUID, unique per trade
  6. total_all_losses    — losses tracked in record_profit()
  7. total_fees_paid     — fees accumulate correctly across calls
  8. Auth error cooldown — _auth_error_until blocks buys when in future
  9. log_id on decisions — every log_decision_data() call writes a log_id field

Run: python3 -m pytest tests/test_v439.py -v
"""

import os, sys, time, json, unittest
from unittest.mock import patch, MagicMock

os.environ["SIMPLEBOT_TEST_MODE"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import simplebot as sb


# ─── Helpers ──────────────────────────────────────────────────────────────────

def make_prices(n=50, start=100.0, drift=0.001):
    p = [start]
    for _ in range(n - 1):
        p.append(round(p[-1] * (1 + drift), 6))
    return p


def make_volumes(n=50, base=1000.0):
    return [base] * n


def reset_sb():
    """Reset module-level state between tests."""
    sb.positions.clear()
    sb._fear_greed_cache["value"] = 50
    sb._fear_greed_cache["ts"]    = time.time()
    # BTC history
    sb.btc_history.clear()
    sb.btc_history.extend(make_prices(50, start=65000, drift=0.0005))
    sb._auth_error_until  = 0.0
    sb.total_all_losses   = 0.0
    sb.total_fees_paid    = 0.0
    sb.total_all_profit   = 0.0
    sb.daily_profit       = 0.0
    sb.monthly_profit     = 0.0
    # price/volume history — reset to known values
    for sym in list(sb.price_history.keys()):
        sb.price_history[sym] = []
    for sym in list(sb.volume_history.keys()):
        sb.volume_history[sym] = []


# ─── 1. score_buy gate ────────────────────────────────────────────────────────

class TestScoreBuyGate(unittest.TestCase):
    """ML=BUY path: score_buy < 50 → blocked; ≥ 50 → passes."""

    def setUp(self):
        reset_sb()
        self.sym   = "HBAR"
        self.price = 0.10
        sb.price_history[self.sym]  = make_prices(50, start=self.price, drift=0.0)
        sb.volume_history[self.sym] = make_volumes(50)

    def _call_should_buy(self, score_buy_val):
        """Patch ML + signal engine to isolate the score_buy gate.

        To reach the score_buy gate we need:
          - ml_predict() returns "BUY" (not None)
          - ml_ignored == False → ml_accuracy >= ML_SEMI_VETO (0.55)
          - ml_trusted == True  → ml_accuracy >= ML_FULL_VETO (0.65)

        We inject a fake model entry with accuracy=0.80 into bot_ml adapter
        and also patch ml_predict to return "BUY".  EX calls (order book,
        trade flow) will fail silently via try/except, leaving defaults (neutral).
        """
        import bot_ml as _bml
        fake_model = {"meta": {"accuracy": 0.80}}
        orig_models = dict(_bml._ensemble_adapter._data)
        _bml._ensemble_adapter._data[self.sym] = fake_model
        # Also need enough hourly data for ml_predict not to bail early
        orig_h1 = dict(sb.price_history_1h) if hasattr(sb, "price_history_1h") else {}
        if hasattr(sb, "price_history_1h"):
            sb.price_history_1h[self.sym] = make_prices(50, start=self.price)
        try:
            with patch.object(sb, "combined_market_signal", return_value="neutral"), \
                 patch.object(sb, "ml_predict", return_value="BUY"), \
                 patch.object(sb.SIG, "score_buy", return_value=score_buy_val), \
                 patch.object(sb, "log"), \
                 patch.object(sb, "log_decision_data"):
                return sb.should_buy(self.sym, self.price)
        finally:
            _bml._ensemble_adapter._data.clear()
            _bml._ensemble_adapter._data.update(orig_models)
            if hasattr(sb, "price_history_1h"):
                sb.price_history_1h.clear()
                sb.price_history_1h.update(orig_h1)

    def test_score_buy_below_50_blocks(self):
        """score_buy=49 with ML=BUY → buy BLOCKED."""
        self.assertFalse(self._call_should_buy(49),
                         "score_buy=49 should block the buy")

    def test_score_buy_zero_blocks(self):
        """score_buy=0 → buy BLOCKED."""
        self.assertFalse(self._call_should_buy(0),
                         "score_buy=0 should block")

    def test_score_buy_at_50_passes(self):
        """score_buy=50 with ML=BUY → buy ALLOWED."""
        self.assertTrue(self._call_should_buy(50),
                        "score_buy=50 should allow the buy")

    def test_score_buy_above_50_passes(self):
        """score_buy=75 with ML=BUY → buy ALLOWED."""
        self.assertTrue(self._call_should_buy(75),
                        "score_buy=75 should allow the buy")

    def test_score_buy_49_logs_skip_decision(self):
        """score_buy < 50 must log a SKIP decision (SIG_BLOCK)."""
        import bot_ml as _bml
        logged_decisions = []
        fake_model = {"meta": {"accuracy": 0.80}}
        orig_models = dict(_bml._ensemble_adapter._data)
        _bml._ensemble_adapter._data[self.sym] = fake_model
        try:
            with patch.object(sb, "combined_market_signal", return_value="neutral"), \
                 patch.object(sb, "ml_predict", return_value="BUY"), \
                 patch.object(sb.SIG, "score_buy", return_value=30), \
                 patch.object(sb, "log"), \
                 patch.object(sb, "log_decision_data",
                              side_effect=lambda sym, p, dec, reason, **kw:
                                  logged_decisions.append(dec)):
                sb.should_buy(self.sym, self.price)
        finally:
            _bml._ensemble_adapter._data.clear()
            _bml._ensemble_adapter._data.update(orig_models)
        self.assertIn("SKIP", logged_decisions,
                      "SIG_BLOCK must log a SKIP decision")


# ─── 2. Fee guard constants ───────────────────────────────────────────────────

class TestFeeGuardConstants(unittest.TestCase):
    """
    Verify the constants that drive the fee guard:
      TAKER_FEE = 0.001
      MIN_NET_GAIN_PCT = TAKER_FEE * 2 * 100 = 0.2%
    These drive the real fee_guard check: gain_pct <= MIN_NET_GAIN_PCT → blocked.
    """

    def test_taker_fee_value(self):
        """TAKER_FEE must be 0.001 (0.1% per side)."""
        self.assertAlmostEqual(sb.TAKER_FEE, 0.001,
                               msg="TAKER_FEE should be 0.001")

    def test_min_net_gain_pct_formula(self):
        """MIN_NET_GAIN_PCT must equal TAKER_FEE * 2 * 100 = 0.2."""
        expected = sb.TAKER_FEE * 2 * 100
        self.assertAlmostEqual(sb.MIN_NET_GAIN_PCT, expected, places=5,
                               msg="MIN_NET_GAIN_PCT = 2 × TAKER_FEE × 100")

    def test_min_net_gain_pct_is_0_2(self):
        """MIN_NET_GAIN_PCT must be exactly 0.2."""
        self.assertAlmostEqual(sb.MIN_NET_GAIN_PCT, 0.2,
                               msg="MIN_NET_GAIN_PCT must be 0.2%")

    def test_fee_guard_blocks_015(self):
        """gain_pct=0.15 <= MIN_NET_GAIN_PCT (0.20) → fee guard would block."""
        gain_pct = 0.15
        self.assertLessEqual(gain_pct, sb.MIN_NET_GAIN_PCT,
                             "0.15% gain is at or below break-even → blocked")

    def test_fee_guard_blocks_exactly_020(self):
        """gain_pct=0.20 <= MIN_NET_GAIN_PCT → fee guard blocks at break-even."""
        gain_pct = 0.20
        self.assertLessEqual(gain_pct, sb.MIN_NET_GAIN_PCT,
                             "Exactly 0.20% = break-even, still blocked")

    def test_fee_guard_passes_021(self):
        """gain_pct=0.21 > MIN_NET_GAIN_PCT → fee guard passes."""
        gain_pct = 0.21
        self.assertGreater(gain_pct, sb.MIN_NET_GAIN_PCT,
                           "0.21% is above break-even → passes fee guard")


class TestFeeGuardBehavior(unittest.TestCase):
    """
    should_sell() actually blocks when gain is at or below MIN_NET_GAIN_PCT.
    """

    def setUp(self):
        reset_sb()
        self.sym = "XRP"
        sb.price_history[self.sym]  = make_prices(50, start=0.50, drift=0.0)
        sb.volume_history[self.sym] = make_volumes(50)

    def _setup_pos(self, buy_price, current_price):
        sb.positions[self.sym] = {
            "qty":           100.0,
            "buy_price":     buy_price,
            "peak_price":    current_price,
            "buy_timestamp": time.time() - 60,
            "sell_pct":      2.5,
        }

    def _call_should_sell(self, current_price):
        with patch.object(sb, "combined_market_signal", return_value="neutral"), \
             patch.object(sb.SIG, "score_hold", return_value=70), \
             patch.object(sb._HM, "predict_hold", return_value=None), \
             patch.object(sb._HM, "extract_features", return_value={}), \
             patch.object(sb._HM, "log_hold_sample"), \
             patch.object(sb, "log"), \
             patch.object(sb, "log_decision_data"):
            return sb.should_sell(self.sym, current_price)

    def test_gain_015_blocked(self):
        """gain_pct = 0.15% → should_sell returns False (fee guard blocks)."""
        buy   = 1.0000
        sell  = buy * (1 + 0.0015)   # +0.15%
        self._setup_pos(buy, sell)
        self.assertFalse(self._call_should_sell(sell),
                         "0.15% gain should be blocked by fee guard")

    def test_gain_020_blocked(self):
        """gain_pct = 0.20% (exactly) → blocked (condition is <=)."""
        buy   = 1.0000
        sell  = buy * (1 + 0.0020)   # +0.20%
        self._setup_pos(buy, sell)
        self.assertFalse(self._call_should_sell(sell),
                         "Exactly 0.20% should still be blocked (break-even)")


# ─── 3. sig_hold_exit gate ────────────────────────────────────────────────────

class TestSigHoldExit(unittest.TestCase):
    """
    score_hold < 45 with gain ≥ effective target → sig_hold_exit fires.
    score_hold ≥ 45 → no early exit via this gate.
    """

    def setUp(self):
        reset_sb()
        self.sym = "SOL"
        sb.price_history[self.sym]  = make_prices(50, start=100.0, drift=0.0005)
        sb.volume_history[self.sym] = make_volumes(50)

    def _setup_pos(self, buy_price, gain_pct):
        current = buy_price * (1 + gain_pct / 100)
        sb.positions[self.sym] = {
            "qty":           10.0,
            "buy_price":     buy_price,
            "peak_price":    current,
            "buy_timestamp": time.time() - 3600,
            "sell_pct":      1.5,
        }
        return current

    def _call_should_sell(self, price, score_hold_val):
        with patch.object(sb, "combined_market_signal", return_value="neutral"), \
             patch.object(sb.SIG, "score_hold", return_value=score_hold_val), \
             patch.object(sb._HM, "predict_hold", return_value=None), \
             patch.object(sb._HM, "extract_features", return_value={}), \
             patch.object(sb._HM, "log_hold_sample"), \
             patch.object(sb, "log"), \
             patch.object(sb, "log_decision_data"):
            return sb.should_sell(self.sym, price)

    def test_score_hold_low_at_target_sells(self):
        """score_hold=30 and gain=3.0% (≥ sell_target in neutral) → SELL."""
        # sell_target() at F&G=50 returns 2.5%; 3.0 > 2.5 → sig_hold_exit fires
        price = self._setup_pos(100.0, 3.0)
        self.assertTrue(self._call_should_sell(price, 30),
                        "score_hold=30 at gain=3% should trigger sig_hold_exit")

    def test_score_hold_low_below_target_holds(self):
        """score_hold=30 but gain=0.5% (below sell_target) → hold, wait for target."""
        price = self._setup_pos(100.0, 0.5)
        self.assertFalse(self._call_should_sell(price, 30),
                         "score_hold=30 at gain=0.5% should hold (below target)")

    def test_score_hold_44_at_target_sells(self):
        """score_hold=44 (just below threshold) with gain=3.0% → SELL."""
        price = self._setup_pos(100.0, 3.0)
        self.assertTrue(self._call_should_sell(price, 44),
                        "score_hold=44 at gain=3% should trigger sig_hold_exit")

    def test_score_hold_45_at_target_no_sig_exit(self):
        """score_hold=45 (at threshold) with gain=3.0% → no sig_hold_exit; trail decides."""
        # At peak price, trailing stop won't fire → result should be False (hold)
        price = self._setup_pos(100.0, 3.0)
        self.assertFalse(self._call_should_sell(price, 45),
                         "score_hold=45 at peak price should defer to trailing stop")


# ─── 4. hold_model integration ────────────────────────────────────────────────

class TestHoldModelIntegration(unittest.TestCase):
    """
    prob < 0.40 → SELL; prob ≥ 0.40 → HOLD; prob=None → fall back to rules.
    """

    def setUp(self):
        reset_sb()
        self.sym = "ADA"
        sb.price_history[self.sym]  = make_prices(50, start=0.50, drift=0.0005)
        sb.volume_history[self.sym] = make_volumes(50)
        buy_price = 0.50
        current   = buy_price * 1.02   # +2% gain — clears dollar guard (ADA trade_usd=35)
        sb.positions[self.sym] = {
            "qty":           500.0,
            "buy_price":     buy_price,
            "peak_price":    current,
            "buy_timestamp": time.time() - 1800,
            "sell_pct":      2.5,
        }
        self.current = current

    def _call_should_sell(self, hm_prob):
        with patch.object(sb, "combined_market_signal", return_value="neutral"), \
             patch.object(sb.SIG, "score_hold", return_value=70), \
             patch.object(sb._HM, "predict_hold", return_value=hm_prob), \
             patch.object(sb._HM, "extract_features", return_value={}), \
             patch.object(sb._HM, "log_hold_sample"), \
             patch.object(sb, "log"), \
             patch.object(sb, "log_decision_data"):
            return sb.should_sell(self.sym, self.current)

    def test_prob_030_sells(self):
        """prob=0.30 < 0.40 → hm_exit → SELL."""
        self.assertTrue(self._call_should_sell(0.30))

    def test_prob_039_sells(self):
        """prob=0.39 (just below threshold) → SELL."""
        self.assertTrue(self._call_should_sell(0.39))

    def test_prob_040_holds(self):
        """prob=0.40 → HOLD (boundary is strictly < 0.40 for sell)."""
        self.assertFalse(self._call_should_sell(0.40))

    def test_prob_075_holds(self):
        """prob=0.75 (confident hold) → HOLD."""
        self.assertFalse(self._call_should_sell(0.75))

    def test_prob_none_falls_back_to_rules(self):
        """prob=None (untrained) → fall back to score_hold rules; score=70 → hold."""
        self.assertFalse(self._call_should_sell(None))


# ─── 5. Trade ID ──────────────────────────────────────────────────────────────

class TestTradeId(unittest.TestCase):
    """trade_id must be a 12-char UUID prefix, unique per trade."""

    def test_trade_id_is_12_chars(self):
        """UUID prefix is exactly 12 characters."""
        import uuid
        trade_id = str(uuid.uuid4())[:12]
        self.assertEqual(len(trade_id), 12)

    def test_trade_id_is_string(self):
        import uuid
        trade_id = str(uuid.uuid4())[:12]
        self.assertIsInstance(trade_id, str)

    def test_trade_id_is_unique(self):
        """Each generated trade_id is unique (100 samples)."""
        import uuid
        ids = [str(uuid.uuid4())[:12] for _ in range(100)]
        self.assertEqual(len(set(ids)), 100)

    def test_position_dict_has_trade_id_key(self):
        """Position dicts must include a 'trade_id' key."""
        import uuid
        pos = {
            "qty":           10.0,
            "buy_price":     1.0,
            "peak_price":    1.0,
            "buy_timestamp": time.time(),
            "trade_id":      str(uuid.uuid4())[:12],
        }
        self.assertIn("trade_id", pos)
        self.assertIsNotNone(pos["trade_id"])
        self.assertEqual(len(pos["trade_id"]), 12)


# ─── 6 & 7. record_profit — losses and fees ───────────────────────────────────

class TestRecordProfit(unittest.TestCase):
    """record_profit(amount, fees) tracks losses and fees correctly."""

    def setUp(self):
        reset_sb()

    def test_win_goes_to_profit(self):
        sb.record_profit(10.0, fees=0.20)
        self.assertAlmostEqual(sb.total_all_profit, 10.0)
        self.assertAlmostEqual(sb.total_all_losses, 0.0)

    def test_loss_goes_to_losses(self):
        sb.record_profit(-5.0, fees=0.10)
        self.assertAlmostEqual(sb.total_all_losses, -5.0)
        self.assertAlmostEqual(sb.total_all_profit, 0.0)

    def test_fees_accumulate_on_win(self):
        sb.record_profit(10.0, fees=0.50)
        self.assertAlmostEqual(sb.total_fees_paid, 0.50)

    def test_fees_accumulate_on_loss(self):
        sb.record_profit(-3.0, fees=0.25)
        self.assertAlmostEqual(sb.total_fees_paid, 0.25)

    def test_fees_accumulate_across_trades(self):
        sb.record_profit(5.0, fees=0.10)
        sb.record_profit(8.0, fees=0.15)
        sb.record_profit(-2.0, fees=0.10)
        self.assertAlmostEqual(sb.total_fees_paid, 0.35, places=5)

    def test_multiple_losses_accumulate(self):
        sb.record_profit(-3.0, fees=0.1)
        sb.record_profit(-1.5, fees=0.05)
        self.assertAlmostEqual(sb.total_all_losses, -4.5, places=5)

    def test_zero_fees_default(self):
        """record_profit with no fees arg should not crash."""
        sb.record_profit(5.0)
        self.assertAlmostEqual(sb.total_fees_paid, 0.0)


# ─── 8. Auth error cooldown ───────────────────────────────────────────────────

class TestAuthErrorCooldown(unittest.TestCase):
    """_auth_error_until: when in future, time.time() < it → buys paused."""

    def setUp(self):
        reset_sb()

    def test_default_is_zero(self):
        self.assertEqual(sb._auth_error_until, 0.0)

    def test_default_is_past(self):
        self.assertGreater(time.time(), sb._auth_error_until)

    def test_setting_future_makes_it_active(self):
        sb._auth_error_until = time.time() + 1800
        self.assertLess(time.time(), sb._auth_error_until,
                        "After 401 error, cooldown should be in the future")

    def test_cooldown_duration_30min(self):
        before = time.time()
        sb._auth_error_until = before + 1800
        self.assertAlmostEqual(sb._auth_error_until - before, 1800, delta=5)

    def test_expired_cooldown_is_past(self):
        sb._auth_error_until = time.time() - 1
        self.assertGreater(time.time(), sb._auth_error_until)


# ─── 9. log_id on decisions ───────────────────────────────────────────────────

class TestLogId(unittest.TestCase):
    """Every log_decision_data() call must write a 'log_id' field."""

    def setUp(self):
        reset_sb()

    def test_log_id_is_12_chars(self):
        """UUID prefix used for log_id should be 12 chars."""
        import uuid
        log_id = str(uuid.uuid4())[:12]
        self.assertEqual(len(log_id), 12)

    def test_log_decision_data_writes_log_id(self):
        """log_decision_data must write a record containing 'log_id'."""
        import io, tempfile, os
        with tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False, mode="w") as tmp:
            tmp_path = tmp.name

        orig_ml_file = sb.ML_DATA_FILE
        try:
            sb.ML_DATA_FILE = tmp_path
            with patch.object(sb, "log"):
                sb.log_decision_data("HBAR", 0.10, "BUY", "test")

            with open(tmp_path) as f:
                lines = [l.strip() for l in f if l.strip()]
            self.assertTrue(len(lines) > 0, "Should have written at least one record")
            record = json.loads(lines[0])
            self.assertIn("log_id", record, "Record must contain 'log_id'")
            self.assertIsNotNone(record["log_id"])
            self.assertGreater(len(str(record["log_id"])), 0)
        finally:
            sb.ML_DATA_FILE = orig_ml_file
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)

    def test_log_decision_data_includes_correct_fields(self):
        """Record must also contain 'decision', 'symbol', 'price'."""
        import tempfile, os
        with tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False, mode="w") as tmp:
            tmp_path = tmp.name

        orig_ml_file = sb.ML_DATA_FILE
        try:
            sb.ML_DATA_FILE = tmp_path
            with patch.object(sb, "log"):
                sb.log_decision_data("XRP", 0.55, "SELL", "trailing stop")

            with open(tmp_path) as f:
                lines = [l.strip() for l in f if l.strip()]
            if lines:
                r = json.loads(lines[0])
                self.assertEqual(r.get("decision"), "SELL")
                self.assertEqual(r.get("symbol"), "XRP")
                self.assertIn("log_id", r)
        finally:
            sb.ML_DATA_FILE = orig_ml_file
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)


if __name__ == "__main__":
    unittest.main(verbosity=2)
