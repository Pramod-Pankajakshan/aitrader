"""
test_exchange.py — Tests for exchange_binance qty/price formatting and order logic.
Run: python3 tests/test_exchange.py
"""

import sys, os, math
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import unittest
import exchange_binance as EX


class TestQtyFormatting(unittest.TestCase):
    """
    Ensure qty is floored (never rounded up) to the correct step size per pair.
    Getting this wrong causes LOT_SIZE errors on Binance.US.
    """

    def _floor(self, qty, decimals):
        factor = 10 ** decimals
        return math.floor(qty * factor) / factor

    def test_btc_6_decimals(self):
        raw = 0.0012345678
        fmt = EX.fmt_qty("BTCUSD", raw)
        self.assertEqual(fmt, self._floor(raw, 6))
        self.assertAlmostEqual(fmt, 0.001234, places=6)

    def test_eth_3_decimals(self):
        """Critical fix: ETH must use 3 decimals (step size 0.001), not 5."""
        raw = 25 / 3200   # $25 / $3200 per ETH
        fmt = EX.fmt_qty("ETHUSD", raw)
        self.assertEqual(fmt, self._floor(raw, 3))

    def test_eth_old_bug_5_decimals_caused_lot_size_error(self):
        """
        Regression: the original code used 5 decimals.
        $16 / $1858 = 0.008610 ETH.
        floor to 5 decimals = 0.00861 which is NOT on the 0.001 step boundary.
        floor to 3 decimals = 0.008  which IS on the 0.001 step boundary.
        """
        raw = 16 / 1858   # 0.008610...
        fmt = EX.fmt_qty("ETHUSD", raw)
        # Must be a multiple of 0.001
        self.assertAlmostEqual(fmt * 1000 % 1, 0, places=5,
            msg=f"ETH qty {fmt} is not on 0.001 step boundary")
        self.assertGreater(fmt, 0)
        # Old 5-decimal result would have been 0.00861 — NOT valid
        old_fmt = math.floor(raw * 100000) / 100000
        # Verify old result was not on 0.001 boundary (confirm the old bug)
        self.assertNotAlmostEqual(old_fmt * 1000 % 1, 0, places=3,
            msg="If old fmt was already on 0.001 step, this test case needs a different value")

    def test_xrp_whole_numbers(self):
        fmt = EX.fmt_qty("XRPUSD", 47.9)
        self.assertEqual(fmt, 47.0)

    def test_sol_2_decimals(self):
        fmt = EX.fmt_qty("SOLUSD", 0.1567)
        self.assertAlmostEqual(fmt, 0.15, places=2)

    def test_doge_whole_numbers(self):
        self.assertEqual(EX.fmt_qty("DOGEUSD", 523.7), 523.0)

    def test_ada_whole_numbers(self):
        self.assertEqual(EX.fmt_qty("ADAUSD", 65.9), 65.0)

    def test_xlm_whole_numbers(self):
        self.assertEqual(EX.fmt_qty("XLMUSD", 312.4), 312.0)

    def test_hbar_whole_numbers(self):
        self.assertEqual(EX.fmt_qty("HBARUSD", 891.6), 891.0)

    def test_qty_never_rounds_up(self):
        """fmt_qty must FLOOR not ROUND — rounding up risks LOT_SIZE or insufficient balance."""
        cases = [
            ("BTCUSD",  0.0009999, 0.000999),
            ("ETHUSD",  0.0099,    0.009),
            ("SOLUSD",  0.999,     0.99),
            ("XRPUSD",  9.99,      9.0),
            ("DOGEUSD", 99.9,      99.0),
        ]
        for pair, raw, expected in cases:
            with self.subTest(pair=pair):
                result = EX.fmt_qty(pair, raw)
                self.assertLessEqual(result, raw, f"{pair}: fmt_qty should never exceed raw qty")
                self.assertAlmostEqual(result, expected, places=6)


class TestMinOrderUSD(unittest.TestCase):

    def test_all_pairs_minimum_10usd(self):
        pairs = ["BTCUSD", "ETHUSD", "XRPUSD", "SOLUSD", "DOGEUSD", "ADAUSD", "XLMUSD", "HBARUSD"]
        for pair in pairs:
            with self.subTest(pair=pair):
                self.assertGreaterEqual(EX.min_order_usd(pair), 10.0)

    def test_dust_position_below_minimum(self):
        """$1.25 of DOGE should register as below minimum order size."""
        notional = 0.25 * 5.0   # price * qty
        self.assertLess(notional, EX.min_order_usd("DOGEUSD"))


class TestPairMapping(unittest.TestCase):

    def test_all_approved_tokens_map_to_usd_pairs(self):
        for sym in ["BTC", "ETH", "XRP", "SOL", "DOGE", "ADA", "XLM", "HBAR"]:
            with self.subTest(sym=sym):
                pair = EX.pair(sym)
                self.assertTrue(pair.endswith("USD"), f"{sym} → {pair} should end in USD")

    def test_symbol_roundtrip(self):
        for sym in ["BTC", "ETH", "XRP", "SOL", "DOGE", "ADA", "XLM", "HBAR"]:
            with self.subTest(sym=sym):
                pair = EX.pair(sym)
                back = EX.symbol_from_pair(pair)
                self.assertEqual(back, sym, f"{sym} → {pair} → {back} roundtrip failed")


class TestQtyFromTradeSize(unittest.TestCase):
    """Simulate the bot calculating qty from a dollar trade size."""

    PRICES = {
        "ETH":   3200.0,
        "XRP":      2.3,
        "SOL":    180.0,
        "DOGE":    0.22,
        "ADA":     0.75,
        "XLM":     0.35,
        "HBAR":    0.08,
    }

    def _calc_qty(self, sym, trade_usd):
        pair  = EX.pair(sym)
        raw   = trade_usd / self.PRICES[sym]
        return EX.fmt_qty(pair, raw)

    def test_all_tokens_25usd_produces_positive_qty(self):
        for sym in self.PRICES:
            with self.subTest(sym=sym):
                qty = self._calc_qty(sym, 25.0)
                self.assertGreater(qty, 0, f"{sym}: $25 trade should produce positive qty")

    def test_all_tokens_25usd_meets_min_notional(self):
        for sym in self.PRICES:
            with self.subTest(sym=sym):
                qty      = self._calc_qty(sym, 25.0)
                notional = qty * self.PRICES[sym]
                min_usd  = EX.min_order_usd(EX.pair(sym))
                self.assertGreaterEqual(notional, min_usd,
                    f"{sym}: $25 → qty={qty} notional=${notional:.2f} < ${min_usd:.0f} minimum")

    def test_eth_qty_on_0_001_step(self):
        for trade_usd in [16.0, 25.0, 50.0, 75.0]:
            with self.subTest(trade_usd=trade_usd):
                qty = self._calc_qty("ETH", trade_usd)
                self.assertAlmostEqual(qty * 1000 % 1, 0, places=5,
                    msg=f"ETH ${trade_usd} → qty={qty} not on 0.001 step")
                self.assertGreater(qty, 0)

    def test_xrp_whole_number_qty(self):
        qty = self._calc_qty("XRP", 25.0)
        self.assertEqual(qty, int(qty))
        self.assertGreater(qty, 0)

    def test_doge_whole_number_qty(self):
        qty = self._calc_qty("DOGE", 25.0)
        self.assertEqual(qty, int(qty))
        self.assertGreater(qty, 0)

    def test_hbar_whole_number_qty(self):
        qty = self._calc_qty("HBAR", 25.0)
        self.assertEqual(qty, int(qty))
        self.assertGreater(qty, 0)


class TestDustPositionDetection(unittest.TestCase):
    """
    Verify that fmt_qty correctly identifies dust quantities (rounds to 0)
    for every token. These are the cases that caused the live 'Sell qty=0'
    error on XRP — the same issue can hit DOGE, ADA, XLM, HBAR (all whole-
    number tokens) and potentially ETH/SOL if the exchange fills slightly short.

    The bot fix: before placing a sell, check live balance; if fmt_qty(live_qty)
    rounds to 0, treat the position as dust and remove it silently.
    """

    # Realistic "dust" quantities — slightly below the minimum valid step size
    # These represent what you'd have left after partial fills or fee deductions
    DUST_CASES = {
        # Whole-number tokens: anything < 1.0 is dust
        "XRPUSD":  0.9999,    # just under 1 XRP
        "DOGEUSD": 0.9999,    # just under 1 DOGE
        "ADAUSD":  0.9999,    # just under 1 ADA
        "XLMUSD":  0.9999,    # just under 1 XLM
        "HBARUSD": 0.9999,    # just under 1 HBAR
        # Decimal tokens: very small residual below step size
        "ETHUSD":  0.0009,    # just under 0.001 ETH step
        "SOLUSD":  0.009,     # just under 0.01 SOL step
        "BTCUSD":  0.0000009, # just under 0.000001 BTC step
    }

    def test_dust_rounds_to_zero_for_all_tokens(self):
        """Every dust quantity must floor to 0 — confirming the guard is needed."""
        for pair, dust_qty in self.DUST_CASES.items():
            with self.subTest(pair=pair):
                result = EX.fmt_qty(pair, dust_qty)
                self.assertEqual(result, 0.0,
                    f"{pair}: dust qty {dust_qty} should round to 0, got {result}")

    def test_minimum_valid_qty_is_nonzero_for_all_tokens(self):
        """One step above dust must produce a valid (non-zero) quantity."""
        VALID_MIN = {
            "XRPUSD":  1.0,
            "DOGEUSD": 1.0,
            "ADAUSD":  1.0,
            "XLMUSD":  1.0,
            "HBARUSD": 1.0,
            "ETHUSD":  0.001,
            "SOLUSD":  0.01,
            "BTCUSD":  0.000001,
        }
        for pair, min_qty in VALID_MIN.items():
            with self.subTest(pair=pair):
                result = EX.fmt_qty(pair, min_qty)
                self.assertGreater(result, 0,
                    f"{pair}: minimum valid qty {min_qty} should not round to 0")
                self.assertAlmostEqual(result, min_qty, places=8)

    def test_dust_guard_logic_removes_position(self):
        """
        Simulate the bot's sell-path dust guard for all tokens:
          rounded_qty = fmt_qty(pair, live_qty)
          if rounded_qty <= 0: remove position (don't crash)
        For every dust case, the guard must decide to remove the position.
        """
        for pair, dust_qty in self.DUST_CASES.items():
            with self.subTest(pair=pair):
                rounded = EX.fmt_qty(pair, dust_qty)
                should_remove = rounded <= 0
                self.assertTrue(should_remove,
                    f"{pair}: dust qty {dust_qty} → rounded={rounded}, "
                    f"guard should remove position but didn't")

    def test_normal_sell_qty_passes_guard_for_all_tokens(self):
        """
        Realistic sell quantities (from a normal $25 trade) must pass the
        guard — i.e. NOT be treated as dust.
        """
        PRICES = {
            "XRPUSD":  2.30,
            "DOGEUSD": 0.22,
            "ADAUSD":  0.75,
            "XLMUSD":  0.35,
            "HBARUSD": 0.08,
            "ETHUSD":  3200.0,
            "SOLUSD":  180.0,
            "BTCUSD":  95000.0,
        }
        for pair, price in PRICES.items():
            with self.subTest(pair=pair):
                # Simulate buying $25 worth
                raw_qty = 25.0 / price
                sell_qty = EX.fmt_qty(pair, raw_qty)
                self.assertGreater(sell_qty, 0,
                    f"{pair}: $25 trade → raw_qty={raw_qty:.6f} → "
                    f"sell_qty={sell_qty} rounds to 0 — would be incorrectly removed!")

    def test_xrp_original_bug_reproduction(self):
        """
        Reproduce the exact live error: XRP @ $1.0783 with a fractional qty.
        The bot stored qty=9.something, Binance filled 9.0 exactly, then
        any residual < 1.0 caused fmt_qty to return 0.
        """
        # Simulates a tiny residual after partial fill / fee deduction
        residual_qty = 0.47   # what remained after some XRP was used for fees
        rounded = EX.fmt_qty("XRPUSD", residual_qty)
        self.assertEqual(rounded, 0.0,
            "Residual XRP < 1.0 must round to 0 (dust)")
        # Guard catches it
        self.assertTrue(rounded <= 0, "Guard should remove this position")


if __name__ == "__main__":
    print("=" * 60)
    print("  🔢 SimpleBot — Exchange Formatting Tests")
    print("=" * 60)
    unittest.main(verbosity=2)
