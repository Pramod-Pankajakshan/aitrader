"""
test_train_model.py — Tests for train_model.py v4.4.1

Covers:
  1. check_token_health() — unit tests with mocked responses
  2. Realtime integration test — hits Binance.US live API
  3. fetch_candles() — Binance.US format parsing
  4. Token map built from tokens_config (single source of truth)
  5. Unhealthy tokens skipped cleanly in training loop
"""
import sys, os, json
import unittest
from unittest.mock import patch, MagicMock

BOT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BOT_ROOT)


# ─────────────────────────────────────────────────────────────
#  Helpers to import train_model without running main()
# ─────────────────────────────────────────────────────────────
def _import_train_model():
    import importlib
    import train_model as tm
    importlib.reload(tm)   # ensure fresh state
    return tm


# ─────────────────────────────────────────────────────────────
#  1. Unit — check_token_health()
# ─────────────────────────────────────────────────────────────
class TestCheckTokenHealth(unittest.TestCase):

    def _mock_response(self, json_data, status_code=200):
        m = MagicMock()
        m.status_code = status_code
        m.json.return_value = json_data
        m.raise_for_status.return_value = None
        if status_code >= 400:
            import requests as _req
            e = _req.exceptions.HTTPError(response=m)
            m.raise_for_status.side_effect = e
        return m

    def test_healthy_token(self):
        """Valid klines with non-zero volume → health check passes."""
        tm = _import_train_model()
        klines = [
            [1700000000000, "45.0", "46.0", "44.0", "45.5", "1000.0",
             1700003600000, "45500", 500, "600", "27000", "0"]
        ] * 10
        with patch("requests.get", return_value=self._mock_response(klines)):
            ok, reason, count = tm.check_token_health("LTC", "LTCUSD")
        self.assertTrue(ok, f"Expected healthy but got: {reason}")
        self.assertEqual(reason, "ok")
        self.assertEqual(count, 10)

    def test_empty_response(self):
        """Empty list → health check fails."""
        tm = _import_train_model()
        with patch("requests.get", return_value=self._mock_response([])):
            ok, reason, _ = tm.check_token_health("FAKE", "FAKEUSD")
        self.assertFalse(ok)
        self.assertIn("empty", reason)

    def test_zero_volume(self):
        """All-zero volume → token halted / delisted."""
        tm = _import_train_model()
        klines = [
            [1700000000000, "10.0", "10.1", "9.9", "10.0", "0.0",
             1700003600000, "0", 0, "0", "0", "0"]
        ] * 10
        with patch("requests.get", return_value=self._mock_response(klines)):
            ok, reason, _ = tm.check_token_health("DEAD", "DEADUSD")
        self.assertFalse(ok)
        self.assertIn("volume", reason)

    def test_http_404(self):
        """HTTP 404 (pair not found) → health check fails with clear reason."""
        tm = _import_train_model()
        with patch("requests.get", return_value=self._mock_response({}, status_code=400)):
            ok, reason, _ = tm.check_token_health("XYZ", "XYZUSD")
        self.assertFalse(ok)
        self.assertIn("HTTP", reason)

    def test_network_error(self):
        """Request exception → health check fails gracefully."""
        import requests as _req
        tm = _import_train_model()
        with patch("requests.get", side_effect=_req.exceptions.ConnectionError("timeout")):
            ok, reason, _ = tm.check_token_health("LTC", "LTCUSD")
        self.assertFalse(ok)
        self.assertIn("request error", reason)


# ─────────────────────────────────────────────────────────────
#  2. Realtime integration — hits Binance.US live API
#     Skipped automatically if network is unavailable
# ─────────────────────────────────────────────────────────────
class TestTokenHealthRealtime(unittest.TestCase):

    def _can_reach_binance(self):
        try:
            import requests as _req
            r = _req.get("https://api.binance.us/api/v3/ping", timeout=5)
            return r.status_code == 200
        except Exception:
            return False

    def test_realtime_ltc_is_live(self):
        """LTC/USD must be live and healthy on Binance.US right now."""
        if not self._can_reach_binance():
            self.skipTest("Binance.US not reachable from this environment")
        tm = _import_train_model()
        ok, reason, count = tm.check_token_health("LTC", "LTCUSD")
        self.assertTrue(ok, f"LTC health check failed: {reason}")
        self.assertGreater(count, 0)

    def test_realtime_uni_is_live(self):
        """UNI/USD must be live on Binance.US (was previously skipped in training)."""
        if not self._can_reach_binance():
            self.skipTest("Binance.US not reachable from this environment")
        tm = _import_train_model()
        ok, reason, count = tm.check_token_health("UNI", "UNIUSD")
        self.assertTrue(ok, f"UNI health check failed: {reason}")

    def test_realtime_fake_token_fails(self):
        """A made-up token pair must fail health check."""
        if not self._can_reach_binance():
            self.skipTest("Binance.US not reachable from this environment")
        tm = _import_train_model()
        ok, reason, _ = tm.check_token_health("FAKECOIN", "FAKECOINUSD")
        self.assertFalse(ok, "Expected FAKECOINUSD to fail health check")

    def test_realtime_all_tradeable_tokens(self):
        """Every token in tokens_config.TRADEABLE_SYMBOLS must pass health check."""
        if not self._can_reach_binance():
            self.skipTest("Binance.US not reachable from this environment")
        tm = _import_train_model()
        from tokens_config import TOKEN_REGISTRY
        failures = []
        for sym, v in TOKEN_REGISTRY.items():
            if sym in ("BTC", "ETH"):
                continue  # base pairs — always present
            if sym in ("RENDER", "ATOM", "FET"):
                continue  # TODO: zero volume on Binance.US as of 2026-09-05 — skip until removed or relisted
            if sym in ("THETA", "ICP"):
                continue  # TODO: zero volume on Binance.US as of 2026-09-12 — skip until removed or relisted
            pair = v[0]   # binance pair
            ok, reason, _ = tm.check_token_health(sym, pair)
            if not ok:
                failures.append(f"{sym}({pair}): {reason}")
        if failures:
            self.fail(
                f"{len(failures)} token(s) failed Binance.US health check:\n  "
                + "\n  ".join(failures)
            )


# ─────────────────────────────────────────────────────────────
#  3. fetch_candles() — Binance.US response format
# ─────────────────────────────────────────────────────────────
class TestFetchCandles(unittest.TestCase):

    def _make_klines(self, n=50, base_ts=1700000000000):
        """Return n fake Binance kline rows."""
        rows = []
        for i in range(n):
            ts = base_ts + i * 3_600_000
            rows.append([ts, "45.0", "46.0", "44.0", str(45.0 + i * 0.01), "1000.0",
                          ts + 3_599_999, "45500", 500, "600", "27000", "0"])
        return rows

    def test_fetch_returns_dataframe(self):
        """fetch_candles returns a DataFrame with correct columns."""
        import pandas as pd
        tm = _import_train_model()
        klines = self._make_klines(50)
        with patch("requests.get") as mock_get:
            m = MagicMock()
            m.json.return_value = klines
            m.raise_for_status.return_value = None
            mock_get.return_value = m
            df = tm.fetch_candles("LTCUSD", limit=50)
        self.assertIsInstance(df, pd.DataFrame)
        self.assertIn("time", df.columns)
        self.assertIn("close", df.columns)
        self.assertIn("volume", df.columns)
        self.assertEqual(len(df), 50)

    def test_fetch_raises_on_empty(self):
        """fetch_candles raises ValueError when API returns empty list."""
        tm = _import_train_model()
        with patch("requests.get") as mock_get:
            m = MagicMock()
            m.json.return_value = []
            m.raise_for_status.return_value = None
            mock_get.return_value = m
            with self.assertRaises(ValueError):
                tm.fetch_candles("FAKEUSD")


# ─────────────────────────────────────────────────────────────
#  4. Token map from tokens_config (single source of truth)
# ─────────────────────────────────────────────────────────────
class TestTokenMap(unittest.TestCase):

    def test_tokens_dict_not_empty(self):
        """TOKENS must be populated from tokens_config — not hardcoded."""
        tm = _import_train_model()
        self.assertGreater(len(tm.TOKENS), 0)

    def test_tokens_include_ltc_uni_fet(self):
        """Previously skipped tokens must now be included."""
        tm = _import_train_model()
        for sym in ("LTC", "UNI", "FET", "RENDER", "PENGU"):
            if sym in __import__("tokens_config").TOKEN_REGISTRY:
                self.assertIn(sym, tm.TOKENS, f"{sym} missing from TOKENS dict")

    def test_tokens_use_binance_pairs(self):
        """Token pairs must be Binance.US pairs (e.g. LTCUSD not LTCUSDT)."""
        tm = _import_train_model()
        from tokens_config import TOKEN_REGISTRY
        for sym, pair in tm.TOKENS.items():
            if sym in TOKEN_REGISTRY:
                expected = TOKEN_REGISTRY[sym][0]
                self.assertEqual(pair, expected,
                    f"{sym}: expected Binance pair {expected}, got {pair}")

    def test_tokens_match_tradeable_symbols(self):
        """TOKENS keys must exactly match TOKEN_REGISTRY (single source of truth)."""
        tm = _import_train_model()
        from tokens_config import TOKEN_REGISTRY
        self.assertEqual(set(tm.TOKENS.keys()), set(TOKEN_REGISTRY.keys()))


# ─────────────────────────────────────────────────────────────
#  5. Unhealthy tokens skipped cleanly
# ─────────────────────────────────────────────────────────────
class TestUnhealthyTokensSkipped(unittest.TestCase):

    def test_unhealthy_token_raises_in_train(self):
        """train_token_with_trades raises ValueError when health check fails."""
        tm = _import_train_model()
        with patch.object(tm, "load_local_candles", return_value=None), \
             patch.object(tm, "check_token_health", return_value=(False, "HTTP 400 — pair not found", 0)):
            with self.assertRaises(ValueError) as ctx:
                tm.train_token_with_trades("FAKE", "FAKEUSD", False)
            self.assertIn("health check FAILED", str(ctx.exception))

    def test_healthy_token_proceeds_to_fetch(self):
        """train_token_with_trades calls fetch_candles when health check passes."""
        import pandas as pd
        from unittest.mock import call
        tm = _import_train_model()

        fake_df = pd.DataFrame({
            "time":   pd.date_range("2025-01-01", periods=300, freq="h"),
            "open":   [45.0] * 300,
            "high":   [46.0] * 300,
            "low":    [44.0] * 300,
            "close":  [45.5] * 300,
            "volume": [1000.0] * 300,
        })

        with patch.object(tm, "load_local_candles", return_value=None), \
             patch.object(tm, "check_token_health", return_value=(True, "ok", 10)), \
             patch.object(tm, "fetch_candles", return_value=fake_df) as mock_fetch, \
             patch.object(tm, "add_features", return_value=fake_df), \
             patch.object(tm, "label_data", return_value=fake_df.assign(label=1)), \
             patch("pickle.dump"), patch("builtins.open", unittest.mock.mock_open()):
            # We just need it to get past the fetch — training will fail on mock data
            # so catch that and verify fetch was called
            try:
                tm.train_token_with_trades("LTC", "LTCUSD", False)
            except Exception:
                pass
            mock_fetch.assert_called_once_with("LTCUSD")


if __name__ == "__main__":
    unittest.main(verbosity=2)
