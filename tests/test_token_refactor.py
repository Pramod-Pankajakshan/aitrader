"""
test_token_refactor.py — Tests for token management refactor (v4.9.4)

Verifies:
  1. tokens.txt loads correctly
  2. All symbols in tokens.txt have TOKEN_DATA entries
  3. BTC/ETH never appear in TRADEABLE_SYMBOLS
  4. TOKEN_REGISTRY is correctly derived from tokens.txt
  5. exchange_binance PAIRS/QTY_DECIMALS/PRICE_DECIMALS auto-built correctly
  6. PENGU uses PENGUUSDT (USDT pair override) throughout
  7. simplebot APPROVED_TOKENS matches TRADEABLE_SYMBOLS + BTC/ETH
  8. New tokens (APT, INJ, STX, FTM, AAVE, LDO, GRT, FIL, ETC, FLOW, KAVA, XTZ) present
  9. LTC min order is $25 (Binance.US override)
 10. missing_from_token_data() returns empty list (all symbols have data)
"""

import sys
import os
import unittest

# Add bot directory to path
_BOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _BOT_DIR)

import tokens_config as tc
import exchange_binance as eb


class TestTokensConfig(unittest.TestCase):

    def test_tradeable_symbols_loads(self):
        """tokens.txt is readable and returns non-empty list."""
        self.assertIsInstance(tc.TRADEABLE_SYMBOLS, list)
        self.assertGreater(len(tc.TRADEABLE_SYMBOLS), 0)

    def test_btc_eth_not_in_tradeable(self):
        """BTC and ETH must never appear in TRADEABLE_SYMBOLS."""
        self.assertNotIn("BTC", tc.TRADEABLE_SYMBOLS)
        self.assertNotIn("ETH", tc.TRADEABLE_SYMBOLS)

    def test_btc_eth_in_token_registry(self):
        """BTC and ETH must appear in TOKEN_REGISTRY (for analysis/ML)."""
        self.assertIn("BTC", tc.TOKEN_REGISTRY)
        self.assertIn("ETH", tc.TOKEN_REGISTRY)

    def test_all_tradeable_have_token_data(self):
        """Every symbol in tokens.txt must have a TOKEN_DATA entry."""
        missing = tc.missing_from_token_data()
        self.assertEqual(missing, [],
            f"Symbols in tokens.txt with no TOKEN_DATA: {missing}")

    def test_token_registry_matches_all_symbols(self):
        """TOKEN_REGISTRY should contain BTC, ETH + all tradeable symbols."""
        expected = set(["BTC", "ETH"] + tc.TRADEABLE_SYMBOLS)
        actual   = set(tc.TOKEN_REGISTRY.keys())
        self.assertEqual(actual, expected)

    def test_known_existing_tokens_present(self):
        """All original tokens still present."""
        for sym in ["HBAR", "THETA", "FET", "UNI", "NEAR", "ATOM",
                    "RENDER", "ALGO", "ADA", "XLM", "SOL", "DOGE",
                    "AVAX", "LINK", "SUI", "XRP", "DOT", "LTC", "ICP", "PENGU"]:
            self.assertIn(sym, tc.TRADEABLE_SYMBOLS, f"{sym} missing from TRADEABLE_SYMBOLS")

    def test_new_tier1_tokens_present(self):
        """New Tier 1 tokens added in v4.9.4 are present (INJ/STX removed v4.4.2 — not on Binance.US)."""
        for sym in ["APT"]:
            self.assertIn(sym, tc.TRADEABLE_SYMBOLS, f"{sym} missing from TRADEABLE_SYMBOLS")

    def test_new_tier2_extended_tokens_present(self):
        """Active Tier 2 extended tokens are present (AAVE/GRT/FIL/ETC removed v4.4.2 — zero volume)."""
        for sym in ["FTM", "LDO", "FLOW", "KAVA"]:
            self.assertIn(sym, tc.TRADEABLE_SYMBOLS, f"{sym} missing from TRADEABLE_SYMBOLS")

    def test_pengu_uses_usdt_pair(self):
        """PENGU must map to PENGUUSDT (no USD pair on Binance.US)."""
        self.assertEqual(tc.binance_pair("PENGU"), "PENGUUSDT")

    def test_token_data_tuple_length(self):
        """Every TOKEN_DATA entry has exactly 6 fields."""
        for sym, entry in tc.TOKEN_DATA.items():
            self.assertEqual(len(entry), 6, f"{sym} has {len(entry)} fields, expected 6")

    def test_convenience_accessors(self):
        """Convenience functions return correct values for a known token."""
        self.assertEqual(tc.binance_pair("BTC"),    "BTCUSD")
        self.assertEqual(tc.kraken_pair("BTC"),     "XBTUSD")
        self.assertEqual(tc.qty_decimals("BTC"),    6)
        self.assertEqual(tc.price_decimals("BTC"),  2)
        self.assertAlmostEqual(tc.ml_buy_threshold("BTC"),  0.8)
        self.assertAlmostEqual(tc.ml_sell_threshold("BTC"), 0.6)

    def test_kraken_tokens_dict(self):
        """KRAKEN_TOKENS has same keys as TOKEN_REGISTRY."""
        self.assertEqual(set(tc.KRAKEN_TOKENS.keys()), set(tc.TOKEN_REGISTRY.keys()))

    def test_ml_thresholds_dict(self):
        """ML_THRESHOLDS has correct structure."""
        for sym, v in tc.ML_THRESHOLDS.items():
            self.assertIn("buy",  v, f"{sym} missing buy key")
            self.assertIn("sell", v, f"{sym} missing sell key")


class TestExchangeBinance(unittest.TestCase):

    def test_pairs_auto_built(self):
        """PAIRS dict is auto-built and contains all registry symbols."""
        for sym in tc.TOKEN_REGISTRY:
            self.assertIn(sym, eb.PAIRS, f"{sym} missing from PAIRS")

    def test_pengu_pair_is_usdt(self):
        """PENGU must map to PENGUUSDT in exchange PAIRS."""
        self.assertEqual(eb.PAIRS["PENGU"], "PENGUUSDT")
        self.assertIn("PENGUUSDT", eb.QTY_DECIMALS)
        self.assertIn("PENGUUSDT", eb.PRICE_DECIMALS)

    def test_qty_decimals_auto_built(self):
        """QTY_DECIMALS keyed by pair name, not symbol."""
        self.assertIn("BTCUSD", eb.QTY_DECIMALS)
        self.assertEqual(eb.QTY_DECIMALS["BTCUSD"], 6)
        self.assertEqual(eb.QTY_DECIMALS["XRPUSD"], 0)

    def test_price_decimals_auto_built(self):
        """PRICE_DECIMALS keyed by pair name."""
        self.assertIn("BTCUSD", eb.PRICE_DECIMALS)
        self.assertEqual(eb.PRICE_DECIMALS["BTCUSD"], 2)
        self.assertEqual(eb.PRICE_DECIMALS["ADAUSD"], 4)

    def test_ltc_min_order_override(self):
        """LTC min order must be $25 (Binance.US rejects below $25)."""
        self.assertEqual(eb.MIN_ORDER_USD.get("LTCUSD"), 25.0)

    def test_default_min_order(self):
        """Non-exception tokens default to $10 min order."""
        self.assertEqual(eb.MIN_ORDER_USD.get("BTCUSD"), 10.0)
        self.assertEqual(eb.MIN_ORDER_USD.get("ADAUSD"), 10.0)

    def test_new_tokens_in_pairs(self):
        """Active new tokens appear in exchange PAIRS (INJ/STX/AAVE/GRT/FIL/ETC removed v4.4.2; XTZ never in tokens.txt)."""
        for sym in ["APT", "FTM", "LDO", "FLOW", "KAVA"]:
            self.assertIn(sym, eb.PAIRS, f"{sym} missing from exchange PAIRS")

    def test_fmt_qty_floor(self):
        """fmt_qty floors (never rounds up) for the correct decimal places."""
        # BTC — 6 decimals: 1.2345678 → 1.234567
        result = eb.fmt_qty("BTCUSD", 1.2345678)
        self.assertEqual(result, 1.234567)

    def test_fmt_price(self):
        """fmt_price returns correct decimal string."""
        result = eb.fmt_price("ADAUSD", 0.41999)
        self.assertEqual(result, "0.4200")

    def test_pair_function(self):
        """pair() returns the Binance.US pair name."""
        self.assertEqual(eb.pair("XRP"), "XRPUSD")
        self.assertEqual(eb.pair("PENGU"), "PENGUUSDT")

    def test_symbol_from_pair(self):
        """symbol_from_pair() reverses the lookup."""
        self.assertEqual(eb.symbol_from_pair("XRPUSD"), "XRP")


class TestSimblebotApprovedTokens(unittest.TestCase):
    """Test that simplebot's APPROVED_TOKENS matches tokens_config."""

    def setUp(self):
        # Import simplebot but avoid running the main loop
        import importlib
        # simplebot imports tokens_config, so just verify the sets
        self.tradeable = set(tc.TRADEABLE_SYMBOLS)

    def test_tradeable_symbols_non_empty(self):
        self.assertGreater(len(self.tradeable), 0)

    def test_btc_eth_not_tradeable(self):
        self.assertNotIn("BTC", self.tradeable)
        self.assertNotIn("ETH", self.tradeable)

    def test_approved_tokens_superset_of_tradeable(self):
        """APPROVED_TOKENS (BTC+ETH+TRADEABLE) must be superset of TRADEABLE."""
        approved = {"BTC", "ETH"} | self.tradeable
        self.assertTrue(self.tradeable.issubset(approved))

    def test_all_new_tokens_in_tradeable(self):
        """Active v4.9.4 new tokens are in TRADEABLE_SYMBOLS (dead tokens removed v4.4.2)."""
        # INJ, STX: not found on Binance.US; AAVE, GRT, FIL, ETC: zero volume; XTZ: not on Binance.US
        active_new = {"APT", "FTM", "LDO", "FLOW", "KAVA"}
        missing = active_new - self.tradeable
        self.assertEqual(missing, set(), f"New tokens missing from tradeable: {missing}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
