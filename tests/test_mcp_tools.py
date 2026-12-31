"""
tests/test_mcp_tools.py — Unit tests for Binance LLM MCP tools
================================================================
Tests the tool logic in isolation using mocked BinanceClient.
No live Binance API calls — safe to run in CI.

Run:
    cd /home/pramod/bot
    python3 tests/test_mcp_tools.py

Or via run_tests.py:
    python3 tests/run_tests.py
"""

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

# ── Path setup ────────────────────────────────────────────────────────────────
_BOT = Path(__file__).resolve().parent.parent
if str(_BOT) not in sys.path:
    sys.path.insert(0, str(_BOT))

from llm.mcp.tools.market import get_live_price, get_volume_spike
from llm.mcp.tools.indicators import get_rsi, get_macd, _rsi, _ema, _macd
from llm.mcp.tools.portfolio import get_portfolio_state
from llm.mcp.binance_client import symbol_for


# ── Fixtures ──────────────────────────────────────────────────────────────────

TICKER_24HR = {
    "symbol":             "BTCUSDT",
    "lastPrice":          "65000.00",
    "priceChangePercent": "2.50",
    "highPrice":          "66000.00",
    "lowPrice":           "64000.00",
    "volume":             "12000.0",
    "quoteVolume":        "780000000.0",
    "weightedAvgPrice":   "65050.00",
}

# 8 daily klines (close at index 4, volume at index 5)
KLINES_8D = [
    [0, "64000", "65000", "63000", str(64000 + i * 100), str(10000 + i * 200), 0, "", 0, "", "", ""]
    for i in range(8)
]

# 60 hourly klines for indicators
KLINES_60H = [
    [0, "64000", "65000", "63000", str(64000 + (i % 20) * 50), "5000", 0, "", 0, "", "", ""]
    for i in range(60)
]


def _mock_client(ticker=None, klines=None):
    """Return a mock BinanceClient with pre-loaded responses."""
    c = MagicMock()
    c.get_ticker_24hr.return_value = ticker or TICKER_24HR
    c.get_klines.return_value = klines or KLINES_8D
    return c


# ── symbol_for ────────────────────────────────────────────────────────────────

class TestSymbolFor(unittest.TestCase):

    def test_bare_coin_appends_usdt(self):
        self.assertEqual(symbol_for("BTC"), "BTCUSDT")

    def test_lowercase_normalised(self):
        self.assertEqual(symbol_for("ada"), "ADAUSDT")

    def test_already_has_usdt(self):
        self.assertEqual(symbol_for("BTCUSDT"), "BTCUSDT")

    def test_mixed_case_usdt(self):
        self.assertEqual(symbol_for("ethUsdt"), "ETHUSDT")


# ── get_live_price ────────────────────────────────────────────────────────────

class TestGetLivePrice(unittest.TestCase):

    def setUp(self):
        self.client = _mock_client()

    def test_returns_price(self):
        result = get_live_price(self.client, "BTC")
        self.assertEqual(result["symbol"], "BTC")
        self.assertAlmostEqual(result["price"], 65000.00)

    def test_returns_change_pct(self):
        result = get_live_price(self.client, "BTC")
        self.assertAlmostEqual(result["change_24h_pct"], 2.50)

    def test_returns_volume(self):
        result = get_live_price(self.client, "BTC")
        self.assertEqual(result["volume_24h_coin"], 12000.0)

    def test_returns_source(self):
        result = get_live_price(self.client, "BTC")
        self.assertIn("binance.us", result["source"])

    def test_symbol_uppercase(self):
        result = get_live_price(self.client, "ada")
        self.assertEqual(result["symbol"], "ADA")

    def test_api_error_returns_error_key(self):
        from llm.mcp.binance_client import BinanceAPIError
        self.client.get_ticker_24hr.side_effect = BinanceAPIError(400, "Bad symbol")
        result = get_live_price(self.client, "FAKE")
        self.assertIn("error", result)

    def test_circuit_open_returns_error_key(self):
        from llm.mcp.binance_client import BinanceCircuitOpenError
        self.client.get_ticker_24hr.side_effect = BinanceCircuitOpenError("open")
        result = get_live_price(self.client, "BTC")
        self.assertIn("error", result)


# ── get_volume_spike ──────────────────────────────────────────────────────────

class TestGetVolumeSpike(unittest.TestCase):

    def setUp(self):
        # 7 past days vol=10000–11200, today vol=20000 → spike
        self.spike_klines = [
            [0, "", "", "", "65000", str(10000 + i * 200), 0, "", 0, "", "", ""]
            for i in range(7)
        ] + [
            [0, "", "", "", "65000", "20000", 0, "", 0, "", "", ""]
        ]
        self.client = _mock_client(klines=self.spike_klines)

    def test_spike_detected(self):
        result = get_volume_spike(self.client, "BTC")
        self.assertTrue(result["spike"])
        self.assertIn(result["verdict"], ["HIGH", "ELEVATED"])

    def test_volume_ratio_correct(self):
        result = get_volume_spike(self.client, "BTC")
        self.assertGreater(result["volume_ratio"], 1.5)

    def test_normal_volume_no_spike(self):
        normal_klines = [
            [0, "", "", "", "65000", "10000", 0, "", 0, "", "", ""]
            for _ in range(8)
        ]
        client = _mock_client(klines=normal_klines)
        result = get_volume_spike(client, "BTC")
        self.assertFalse(result["spike"])
        self.assertEqual(result["verdict"], "NORMAL")

    def test_insufficient_klines_returns_error(self):
        client = _mock_client(klines=[KLINES_8D[0]])
        result = get_volume_spike(client, "BTC")
        self.assertIn("error", result)


# ── RSI math ──────────────────────────────────────────────────────────────────

class TestRSIMath(unittest.TestCase):

    def test_rsi_overbought(self):
        # 30 bars of rising prices → RSI should be high
        closes = [100.0 + i * 2 for i in range(30)]
        rsi = _rsi(closes, 14)
        self.assertIsNotNone(rsi)
        self.assertGreater(rsi, 70)

    def test_rsi_oversold(self):
        # 30 bars of falling prices → RSI should be low
        closes = [200.0 - i * 2 for i in range(30)]
        rsi = _rsi(closes, 14)
        self.assertIsNotNone(rsi)
        self.assertLess(rsi, 30)

    def test_rsi_range_0_to_100(self):
        import random
        random.seed(42)
        closes = [100.0 + random.uniform(-5, 5) for _ in range(50)]
        rsi = _rsi(closes, 14)
        self.assertIsNotNone(rsi)
        self.assertGreaterEqual(rsi, 0)
        self.assertLessEqual(rsi, 100)

    def test_rsi_insufficient_data_returns_none(self):
        closes = [100.0 + i for i in range(10)]
        rsi = _rsi(closes, 14)
        self.assertIsNone(rsi)

    def test_rsi_flat_prices(self):
        # No change = no gains, no losses → RS = undefined → RSI = 50ish or 100
        closes = [100.0] * 30
        rsi = _rsi(closes, 14)
        # When avg_loss == 0 and avg_gain == 0, returns 100
        self.assertIsNotNone(rsi)


# ── EMA math ──────────────────────────────────────────────────────────────────

class TestEMAMath(unittest.TestCase):

    def test_ema_same_length_as_input(self):
        values = [float(i) for i in range(20)]
        ema = _ema(values, 5)
        self.assertEqual(len(ema), len(values))

    def test_ema_first_value_equals_input(self):
        values = [100.0, 102.0, 98.0, 105.0]
        ema = _ema(values, 3)
        self.assertAlmostEqual(ema[0], 100.0)

    def test_ema_smooths_values(self):
        # EMA should lag behind a sharp spike
        values = [100.0] * 10 + [200.0] * 10
        ema = _ema(values, 5)
        # At spike point, EMA < 200
        self.assertLess(ema[10], 200.0)


# ── MACD math ─────────────────────────────────────────────────────────────────

class TestMACDMath(unittest.TestCase):

    def test_macd_returns_keys(self):
        closes = [float(i) for i in range(60)]
        result = _macd(closes)
        self.assertIsNotNone(result)
        for key in ["macd", "signal", "histogram", "crossover", "crossunder"]:
            self.assertIn(key, result)

    def test_macd_insufficient_data_returns_none(self):
        closes = [float(i) for i in range(20)]
        result = _macd(closes)
        self.assertIsNone(result)

    def test_macd_bullish_trend(self):
        # Strongly rising prices → MACD > 0
        closes = [100.0 + i * 3 for i in range(60)]
        result = _macd(closes)
        self.assertIsNotNone(result)
        self.assertGreater(result["macd"], 0)


# ── get_rsi tool ──────────────────────────────────────────────────────────────

class TestGetRSITool(unittest.TestCase):

    def test_overbought_zone(self):
        # Rising closes
        klines = [
            [0, "", "", "", str(100 + i * 2), "5000", 0, "", 0, "", "", ""]
            for i in range(60)
        ]
        client = _mock_client(klines=klines)
        result = get_rsi(client, "BTC")
        self.assertNotIn("error", result)
        self.assertEqual(result["zone"], "OVERBOUGHT")
        self.assertEqual(result["signal"], "SELL_PRESSURE")

    def test_oversold_zone(self):
        # Falling closes
        klines = [
            [0, "", "", "", str(300 - i * 2), "5000", 0, "", 0, "", "", ""]
            for i in range(60)
        ]
        client = _mock_client(klines=klines)
        result = get_rsi(client, "ADA")
        self.assertNotIn("error", result)
        self.assertEqual(result["zone"], "OVERSOLD")
        self.assertEqual(result["signal"], "BUY_PRESSURE")

    def test_period_clamped(self):
        # period=5 should be clamped to 7
        klines = [
            [0, "", "", "", "65000", "5000", 0, "", 0, "", "", ""]
            for _ in range(60)
        ]
        client = _mock_client(klines=klines)
        result = get_rsi(client, "BTC", period=5)
        self.assertNotIn("error", result)
        self.assertEqual(result["period"], 7)  # clamped in server.py, raw here

    def test_returns_source(self):
        client = _mock_client(klines=KLINES_60H)
        result = get_rsi(client, "ETH")
        if "error" not in result:
            self.assertIn("binance.us", result["source"])


# ── get_macd tool ─────────────────────────────────────────────────────────────

class TestGetMACDTool(unittest.TestCase):

    def test_bullish_trend(self):
        klines = [
            [0, "", "", "", str(100 + i * 3), "5000", 0, "", 0, "", "", ""]
            for i in range(60)
        ]
        client = _mock_client(klines=klines)
        result = get_macd(client, "BTC")
        self.assertNotIn("error", result)
        self.assertIn("macd", result)
        self.assertGreater(result["macd"], 0)

    def test_bearish_trend(self):
        klines = [
            [0, "", "", "", str(300 - i * 3), "5000", 0, "", 0, "", "", ""]
            for i in range(60)
        ]
        client = _mock_client(klines=klines)
        result = get_macd(client, "ETH")
        self.assertNotIn("error", result)
        self.assertLess(result["macd"], 0)

    def test_returns_trend_field(self):
        client = _mock_client(klines=KLINES_60H)
        result = get_macd(client, "SOL")
        if "error" not in result:
            self.assertIn("trend", result)
            self.assertIn(result["trend"],
                          ["BULLISH_CROSSOVER", "BEARISH_CROSSUNDER",
                           "BULLISH", "BEARISH", "NEUTRAL"])


# ── get_portfolio_state ────────────────────────────────────────────────────────

class TestGetPortfolioState(unittest.TestCase):

    def _write_persist(self, tmp_path, data: dict) -> str:
        p = tmp_path / "bot_persist.json"
        p.write_text(json.dumps(data))
        return str(p)

    def test_empty_positions(self, tmp_path=None):
        """No open positions → open_positions = []"""
        import tempfile, os
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "bot_persist.json")
            data = {
                "trading_capital": 100.0,
                "daily_profit": 5.0,
                "monthly_profit": 5.0,
                "total_all_profit": 5.0,
                "total_all_losses": 0.0,
                "total_fees_paid": 0.0,
                "today": "2026-09-19",
                "positions": {},
                "price_history": {"BTC": [], "ADA": []},
                "saved_at": "2026-09-19T00:40:42",
            }
            Path(path).write_text(json.dumps(data))
            result = get_portfolio_state(path)

        self.assertEqual(result["open_positions"], [])
        self.assertEqual(result["position_count"], 0)
        self.assertAlmostEqual(result["trading_capital"], 100.0)

    def test_open_position_detected(self):
        """Position with holding=True is included."""
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "bot_persist.json")
            data = {
                "trading_capital": 90.0,
                "daily_profit": 2.0,
                "monthly_profit": 2.0,
                "total_all_profit": 2.0,
                "total_all_losses": 0.0,
                "total_fees_paid": 0.1,
                "today": "2026-09-19",
                "positions": {
                    "ADA": {
                        "holding": True,
                        "qty": 50.0,
                        "price": 0.45,
                        "buy_price": 0.40,
                    }
                },
                "price_history": {"ADA": []},
                "saved_at": "2026-09-19T01:00:00",
            }
            Path(path).write_text(json.dumps(data))
            result = get_portfolio_state(path)

        self.assertEqual(result["position_count"], 1)
        pos = result["open_positions"][0]
        self.assertEqual(pos["symbol"], "ADA")
        self.assertAlmostEqual(pos["qty"], 50.0)
        self.assertAlmostEqual(pos["pnl_pct"], 12.5)

    def test_file_not_found(self):
        result = get_portfolio_state("/nonexistent/path/bot_persist.json")
        self.assertIn("error", result)
        self.assertIn("not found", result["error"])

    def test_malformed_json(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "bot_persist.json")
            Path(path).write_text("{bad json}")
            result = get_portfolio_state(path)
        self.assertIn("error", result)

    def test_watched_tokens(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "bot_persist.json")
            data = {
                "trading_capital": 100.0,
                "daily_profit": 0.0,
                "monthly_profit": 0.0,
                "total_all_profit": 0.0,
                "total_all_losses": 0.0,
                "total_fees_paid": 0.0,
                "today": "2026-09-19",
                "positions": {},
                "price_history": {"ADA": [], "HBAR": [], "XRP": [], "SOL": []},
                "saved_at": "2026-09-19T00:00:00",
            }
            Path(path).write_text(json.dumps(data))
            result = get_portfolio_state(path)

        self.assertEqual(sorted(result["watched_tokens"]),
                         ["ADA", "HBAR", "SOL", "XRP"])


# ── Main ──────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import os
    loader = unittest.TestLoader()
    suite  = loader.loadTestsFromModule(sys.modules[__name__])
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
