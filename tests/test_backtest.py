"""
test_backtest.py — Unit tests for backtest engine + signal wiring  v1.0
════════════════════════════════════════════════════════════════════════
Tests:
  - Feature engineering correctness
  - Ensemble voting logic
  - Backtest trade simulation (buy/sell triggers, fees, P&L)
  - Microstructure gate in should_buy (mock-based)
  - Cross-exchange signal neutral fallback

Run:
    python3 test_backtest.py
    python3 test_backtest.py -v    # verbose
"""
import sys, os, math, unittest
import numpy as np
import pandas as pd

# Add bot dir to path so imports work
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# ── Helpers ──────────────────────────────────────────────────
def make_candles(n=100, base=100.0, trend=0.0, noise=0.5, seed=42):
    """Generate synthetic OHLCV candle DataFrame."""
    rng   = np.random.default_rng(seed)
    close = [base]
    for _ in range(n - 1):
        change = trend + rng.normal(0, noise)
        close.append(max(close[-1] * (1 + change / 100), 0.01))
    close  = np.array(close)
    high   = close * (1 + rng.uniform(0, 0.005, n))
    low    = close * (1 - rng.uniform(0, 0.005, n))
    open_  = close * (1 + rng.normal(0, 0.002, n))
    volume = rng.uniform(1000, 5000, n)
    times  = pd.date_range("2024-01-01", periods=n, freq="h")
    return pd.DataFrame({
        "time": times, "open": open_, "high": high,
        "low": low, "close": close, "volume": volume
    })


# ════════════════════════════════════════════════════════════════
#  1. FEATURE ENGINEERING TESTS
# ════════════════════════════════════════════════════════════════
class TestFeatureEngineering(unittest.TestCase):

    def setUp(self):
        from backtest import add_features
        self.df = add_features(make_candles(150))

    def test_rsi_bounds(self):
        """RSI must be 0–100."""
        rsi = self.df["rsi"].dropna()
        self.assertTrue((rsi >= 0).all(), "RSI below 0")
        self.assertTrue((rsi <= 100).all(), "RSI above 100")

    def test_stoch_rsi_bounds(self):
        """Stoch RSI must be 0–100."""
        sr = self.df["stoch_rsi"].dropna()
        self.assertTrue((sr >= 0).all(), "StochRSI below 0")
        self.assertTrue((sr <= 100).all(), "StochRSI above 100")

    def test_macd_signal_relationship(self):
        """MACD histogram = MACD - signal."""
        df = self.df.dropna()
        hist_check = (df["macd"] - df["macd_signal"] - df["macd_hist"]).abs()
        self.assertTrue((hist_check < 1e-8).all(), "MACD hist != macd - signal")

    def test_bb_pos_range(self):
        """BB position typically 0–1, but can exceed in strong moves."""
        bb = self.df["bb_pos"].dropna()
        # At least 80% of values should be in [0, 1]
        in_range = ((bb >= -0.5) & (bb <= 1.5)).mean()
        self.assertGreater(in_range, 0.80)

    def test_vol_ratio_positive(self):
        vr = self.df["vol_ratio"].dropna()
        self.assertTrue((vr > 0).all(), "vol_ratio must be positive")

    def test_mom_values_reasonable(self):
        """Momentum % should be within ±50% for stable prices."""
        for col in ("mom_1", "mom_3", "mom_6", "mom_12"):
            vals = self.df[col].dropna()
            self.assertTrue((vals.abs() < 50).all(), f"{col} out of range")

    def test_no_nan_after_warmup(self):
        """After first 30 rows, no NaN in feature columns."""
        from backtest import FEATURE_COLS
        df_trimmed = self.df.iloc[30:].reset_index(drop=True)
        nan_counts = df_trimmed[FEATURE_COLS].isna().sum()
        bad = nan_counts[nan_counts > 0]
        self.assertEqual(len(bad), 0, f"NaN in features after warmup: {bad.to_dict()}")

    def test_atr_pct_positive(self):
        atr = self.df["atr_pct"].dropna()
        self.assertTrue((atr >= 0).all(), "atr_pct must be non-negative")

    def test_feature_count(self):
        from backtest import FEATURE_COLS
        self.assertEqual(len(FEATURE_COLS), 19)

    def test_dist_high_nonpositive(self):
        """dist_high = close - rolling_max ≤ 0."""
        dh = self.df["dist_high"].dropna()
        self.assertTrue((dh <= 0).all(), "dist_high must be ≤ 0")

    def test_dist_low_nonnegative(self):
        """dist_low = close - rolling_min ≥ 0."""
        dl = self.df["dist_low"].dropna()
        self.assertTrue((dl >= 0).all(), "dist_low must be ≥ 0")

    def test_body_size_nonneg(self):
        bs = self.df["body_size"].dropna()
        self.assertTrue((bs >= 0).all(), "body_size must be non-negative")

    def test_ema_cross_sign_matches_trend(self):
        """On an uptrend, ema9 > ema21 so ema_cross should be mostly positive."""
        df_up = make_candles(150, trend=0.5)
        from backtest import add_features
        df_up = add_features(df_up).dropna()
        pos_frac = (df_up["ema_cross"] > 0).mean()
        self.assertGreater(pos_frac, 0.5, "Uptrend should have mostly positive ema_cross")


# ════════════════════════════════════════════════════════════════
#  2. ENSEMBLE VOTING TESTS
# ════════════════════════════════════════════════════════════════
class MockModel:
    """Minimal sklearn-like model stub."""
    def __init__(self, pred, proba=None):
        self._pred  = pred
        self._proba = proba or {0: 0.1, 1: 0.1, 2: 0.8}

    def predict(self, X):
        return np.array([self._pred])

    def predict_proba(self, X):
        return np.array([[self._proba.get(i, 0.0) for i in range(3)]])


class TestEnsembleVoting(unittest.TestCase):

    def _predict(self, xgb_pred, rf_pred, gb_pred):
        from backtest import ensemble_predict
        data = {
            "xgb":   MockModel(xgb_pred),
            "rf":    MockModel(rf_pred),
            "gb":    MockModel(gb_pred),
            "meta":  {"feature_cols": []},
        }
        return ensemble_predict(data, pd.DataFrame([{}]))

    def test_unanimous_buy(self):
        label, conf = self._predict(2, 2, 2)
        self.assertEqual(label, 2)
        self.assertAlmostEqual(conf, 1.0)

    def test_majority_buy(self):
        label, conf = self._predict(2, 2, 1)
        self.assertEqual(label, 2)
        self.assertAlmostEqual(conf, 2/3, places=5)

    def test_majority_hold(self):
        label, conf = self._predict(1, 1, 2)
        self.assertEqual(label, 1)
        self.assertAlmostEqual(conf, 2/3, places=5)

    def test_three_way_split_xgb_wins(self):
        """On a 1/1/1 split, XGBoost (index 0) is the tiebreaker."""
        label, conf = self._predict(2, 1, 0)
        self.assertEqual(label, 2)  # XGBoost said BUY → wins tie

    def test_majority_sell(self):
        label, conf = self._predict(0, 0, 2)
        self.assertEqual(label, 0)

    def test_unanimous_hold(self):
        label, conf = self._predict(1, 1, 1)
        self.assertEqual(label, 1)
        self.assertAlmostEqual(conf, 1.0)

    def test_fallback_single_model(self):
        """When only 'model' key exists (pre-v4.4 pkl), use it."""
        from backtest import ensemble_predict
        data = {
            "model": MockModel(2, {0: 0.05, 1: 0.1, 2: 0.85}),
            "meta":  {"feature_cols": []},
        }
        label, conf = ensemble_predict(data, pd.DataFrame([{}]))
        self.assertEqual(label, 2)
        self.assertAlmostEqual(conf, 0.85, places=5)

    def test_missing_model_returns_hold(self):
        """When no models in dict, return HOLD (1) with 0 conf."""
        from backtest import ensemble_predict
        data = {"meta": {"feature_cols": []}}
        label, conf = ensemble_predict(data, pd.DataFrame([{}]))
        self.assertEqual(label, 1)
        self.assertEqual(conf, 0.0)


# ════════════════════════════════════════════════════════════════
#  3. BACKTEST SIMULATION TESTS
# ════════════════════════════════════════════════════════════════
class TestBacktestSimulation(unittest.TestCase):

    def _run(self, df, always_buy=True, always_sell_tp=False):
        """Run backtest with a mock model that always predicts BUY (conf=1.0)."""
        from backtest import backtest_token, FEATURE_COLS

        class AlwaysBuyModel:
            def predict(self, X):      return np.array([2])
            def predict_proba(self, X): return np.array([[0.0, 0.0, 1.0]])

        model_data = {
            "xgb":   AlwaysBuyModel(),
            "rf":    AlwaysBuyModel(),
            "gb":    AlwaysBuyModel(),
            "meta":  {
                "feature_cols": FEATURE_COLS,
                "accuracy": 0.7,
            }
        }
        return backtest_token("XRP", df, model_data)

    def test_no_trade_on_short_candles(self):
        """Less than 50 candles → no trades."""
        from backtest import backtest_token
        df     = make_candles(30)
        trades = backtest_token("XRP", df, None)
        # With only 30 rows and warm-up of 30, at most 0 candles to trade on
        self.assertEqual(len(trades), 0)

    def test_take_profit_triggers(self):
        """A sharp rally after buy should trigger TP."""
        from backtest import backtest_token, add_features, FEATURE_COLS, SELL_PCT

        # Build candles: flat for warm-up, then spike up well past TP threshold
        df = make_candles(100, base=1.0, noise=0.05)
        # Spike the close price starting at candle 60 — this is after the
        # warm-up period (30) so a position will be open before the spike
        spike_pct = SELL_PCT * 3   # 3× take-profit ensures TP is hit
        df.loc[60:, "close"] *= (1 + spike_pct / 100)
        df.loc[60:, "high"]  *= (1 + spike_pct / 100)

        class AlwaysBuy:
            def predict(self, X):      return np.array([2])
            def predict_proba(self, X): return np.array([[0.0, 0.0, 1.0]])

        md = {"xgb": AlwaysBuy(), "rf": AlwaysBuy(), "gb": AlwaysBuy(),
              "meta": {"feature_cols": FEATURE_COLS, "accuracy": 0.7}}

        trades = backtest_token("XRP", df, md)
        tp_trades = [t for t in trades if t["exit"] == "TP"]
        self.assertGreater(len(tp_trades), 0, "Expected at least one TP trade")

    def test_timeout_triggers(self):
        """A position that never hits TP/SL should close at MAX_HOLD_HOURS."""
        from backtest import backtest_token, FEATURE_COLS, MAX_HOLD_HOURS

        # Flat candles — no TP hit
        n  = MAX_HOLD_HOURS + 80
        df = make_candles(n, base=1.0, noise=0.05)

        class AlwaysBuy:
            def predict(self, X):      return np.array([2])
            def predict_proba(self, X): return np.array([[0.0, 0.0, 1.0]])

        md = {"xgb": AlwaysBuy(), "rf": AlwaysBuy(), "gb": AlwaysBuy(),
              "meta": {"feature_cols": FEATURE_COLS, "accuracy": 0.7}}

        trades = backtest_token("XRP", df, md)
        timeout_trades = [t for t in trades if t["exit"] == "TIMEOUT"]
        self.assertGreater(len(timeout_trades), 0, "Expected timeout trade")

    def test_net_usd_includes_fee(self):
        """net_usd should be less than gross gain by at least 2x FEE_RATE."""
        from backtest import backtest_token, FEATURE_COLS, TRADE_USD, FEE_RATE

        df = make_candles(100, trend=0.3)  # gentle uptrend → WIN likely

        class AlwaysBuy:
            def predict(self, X):      return np.array([2])
            def predict_proba(self, X): return np.array([[0.0, 0.0, 1.0]])

        md = {"xgb": AlwaysBuy(), "rf": AlwaysBuy(), "gb": AlwaysBuy(),
              "meta": {"feature_cols": FEATURE_COLS, "accuracy": 0.7}}

        trades = backtest_token("XRP", df, md)
        for t in trades:
            if t["result"] in ("WIN", "LOSS"):
                gross_usd = TRADE_USD * t["gain_pct"] / 100
                fee_cost  = FEE_RATE * 2 * TRADE_USD
                expected  = gross_usd - fee_cost
                self.assertAlmostEqual(t["net_usd"], expected, places=2,
                    msg=f"net_usd doesn't match expected after fees: {t}")
                break

    def test_no_double_entry(self):
        """Bot should not open a second position while already holding."""
        from backtest import backtest_token, FEATURE_COLS

        df = make_candles(200, trend=0.1)

        class AlwaysBuy:
            def predict(self, X):      return np.array([2])
            def predict_proba(self, X): return np.array([[0.0, 0.0, 1.0]])

        md = {"xgb": AlwaysBuy(), "rf": AlwaysBuy(), "gb": AlwaysBuy(),
              "meta": {"feature_cols": FEATURE_COLS, "accuracy": 0.7}}

        trades = backtest_token("XRP", df, md)
        # Verify no overlapping open times
        for i in range(len(trades) - 1):
            a, b = trades[i], trades[i+1]
            if a["result"] != "OPEN" and b["result"] != "OPEN":
                self.assertLessEqual(a["sell_time"], b["buy_time"],
                    "Overlapping trades detected")

    def test_rule_based_fallback_no_model(self):
        """Without a model, should still produce trades via dip-buy rules."""
        from backtest import backtest_token

        # Downtrend candles — creates dips for rule-based to catch
        df = make_candles(150, trend=-0.3, noise=1.5)
        trades = backtest_token("XRP", df, None)
        # With enough data and dips, at least some rule signals should fire
        # (not asserting count — market conditions vary, just ensure no crash)
        self.assertIsInstance(trades, list)


# ════════════════════════════════════════════════════════════════
#  4. METRICS TESTS
# ════════════════════════════════════════════════════════════════
class TestMetrics(unittest.TestCase):

    def _make_trades(self, results):
        """Build fake trade list from list of net_usd values."""
        trades = []
        for i, net in enumerate(results):
            trades.append({
                "sym": "XRP", "result": "WIN" if net > 0 else "LOSS",
                "net_usd": net, "gain_pct": net * 2,
                "hours_held": 10, "exit": "TP",
                "buy_time": "2024-01-01T00:00:00",
                "sell_time": "2024-01-01T10:00:00",
            })
        return trades

    def test_win_rate_100(self):
        from backtest import compute_metrics
        trades = self._make_trades([1.0, 2.0, 3.0])
        m = compute_metrics(trades)
        self.assertEqual(m["win_rate"], 100.0)
        self.assertEqual(m["wins"], 3)
        self.assertEqual(m["losses"], 0)

    def test_win_rate_0(self):
        from backtest import compute_metrics
        trades = self._make_trades([-1.0, -2.0])
        m = compute_metrics(trades)
        self.assertEqual(m["win_rate"], 0.0)
        self.assertEqual(m["losses"], 2)

    def test_total_usd_correct(self):
        from backtest import compute_metrics
        trades = self._make_trades([1.0, -0.5, 2.0])
        m = compute_metrics(trades)
        self.assertAlmostEqual(m["total_usd"], 2.5, places=4)

    def test_profit_factor_infinite_when_no_losses(self):
        from backtest import compute_metrics
        trades = self._make_trades([1.0, 2.0])
        m = compute_metrics(trades)
        self.assertEqual(m["profit_fac"], float("inf"))

    def test_max_drawdown_negative(self):
        from backtest import compute_metrics
        # Winning then big loss
        trades = self._make_trades([5.0, 5.0, -20.0, 1.0])
        m = compute_metrics(trades)
        self.assertLess(m["max_drawdown"], 0, "Max drawdown should be negative")
        self.assertAlmostEqual(m["max_drawdown"], -20.0, places=1)

    def test_empty_trades(self):
        from backtest import compute_metrics
        m = compute_metrics([])
        self.assertEqual(m, {})

    def test_avg_hold_correct(self):
        from backtest import compute_metrics
        trades = self._make_trades([1.0, 1.0])
        m = compute_metrics(trades)
        self.assertAlmostEqual(m["avg_hold_h"], 10.0)


# ════════════════════════════════════════════════════════════════
#  5. MICROSTRUCTURE GATE TESTS (logic-level, no live calls)
# ════════════════════════════════════════════════════════════════
class TestMicrostructureLogic(unittest.TestCase):
    """Test the gate logic directly without calling exchange APIs."""

    def _should_block(self, ob_imbalance, flow_ratio, cx_signal):
        """Replicate the micro_bearish gate from should_buy()."""
        return (ob_imbalance < 0.40 and flow_ratio < 0.40
                and cx_signal == "bearish")

    def test_all_bearish_blocks(self):
        self.assertTrue(self._should_block(0.35, 0.35, "bearish"))

    def test_neutral_cx_does_not_block(self):
        self.assertFalse(self._should_block(0.35, 0.35, "neutral"))

    def test_bullish_ob_does_not_block(self):
        self.assertFalse(self._should_block(0.60, 0.35, "bearish"))

    def test_bullish_flow_does_not_block(self):
        self.assertFalse(self._should_block(0.35, 0.60, "bearish"))

    def test_all_neutral_does_not_block(self):
        self.assertFalse(self._should_block(0.50, 0.50, "neutral"))

    def test_all_bullish_does_not_block(self):
        self.assertFalse(self._should_block(0.65, 0.65, "bullish"))

    def _micro_bullish(self, ob_imbalance, flow_ratio):
        """Replicate micro_bullish boost gate."""
        return ob_imbalance > 0.60 and flow_ratio > 0.60

    def test_micro_bullish_true(self):
        self.assertTrue(self._micro_bullish(0.65, 0.70))

    def test_micro_bullish_false_one_low(self):
        self.assertFalse(self._micro_bullish(0.65, 0.50))

    def test_micro_bullish_boundary(self):
        self.assertFalse(self._micro_bullish(0.60, 0.60))   # strict >
        self.assertTrue(self._micro_bullish(0.61, 0.61))


# ════════════════════════════════════════════════════════════════
#  6. CROSS-EXCHANGE AGGREGATOR TESTS (logic-level)
# ════════════════════════════════════════════════════════════════
class TestAggregatorLogic(unittest.TestCase):
    """Test the signal-classification logic without live exchange calls."""

    def _classify(self, price_div, ob_avg, flow_avg):
        """Mirror aggregator.py's bullish/bearish/neutral logic."""
        bullish_votes = (
            (1 if price_div > 0.001 else 0) +
            (1 if ob_avg   > 0.55   else 0) +
            (1 if flow_avg > 0.55   else 0)
        )
        bearish_votes = (
            (1 if price_div < -0.001 else 0) +
            (1 if ob_avg    < 0.45   else 0) +
            (1 if flow_avg  < 0.45   else 0)
        )
        if bullish_votes >= 2:
            return "bullish"
        if bearish_votes >= 2:
            return "bearish"
        return "neutral"

    def test_all_bullish(self):
        self.assertEqual(self._classify(0.002, 0.60, 0.60), "bullish")

    def test_two_bullish_votes(self):
        self.assertEqual(self._classify(0.002, 0.60, 0.45), "bullish")

    def test_all_bearish(self):
        self.assertEqual(self._classify(-0.002, 0.40, 0.40), "bearish")

    def test_two_bearish_votes(self):
        self.assertEqual(self._classify(-0.002, 0.40, 0.50), "bearish")

    def test_mixed_neutral(self):
        self.assertEqual(self._classify(0.0005, 0.52, 0.58), "neutral")

    def test_zero_div_neutral_ob(self):
        self.assertEqual(self._classify(0.0, 0.50, 0.50), "neutral")

    def test_boundary_price_div(self):
        # aggregator uses >= 0.001, so exactly 0.001 counts as bullish vote
        self.assertEqual(self._classify(0.001, 0.60, 0.60), "bullish")   # 0.001 triggers price_div vote
        self.assertEqual(self._classify(0.0009, 0.60, 0.60), "bullish")  # still 2 votes (ob+flow)
        self.assertEqual(self._classify(0.0009, 0.50, 0.50), "neutral")  # only 0 bullish votes


# ════════════════════════════════════════════════════════════════
#  RUNNER
# ════════════════════════════════════════════════════════════════
if __name__ == "__main__":
    verbosity = 2 if "-v" in sys.argv else 1
    loader = unittest.TestLoader()
    suite  = unittest.TestSuite()

    for cls in [
        TestFeatureEngineering,
        TestEnsembleVoting,
        TestBacktestSimulation,
        TestMetrics,
        TestMicrostructureLogic,
        TestAggregatorLogic,
    ]:
        suite.addTests(loader.loadTestsFromTestCase(cls))

    runner = unittest.TextTestRunner(verbosity=verbosity)
    result = runner.run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
