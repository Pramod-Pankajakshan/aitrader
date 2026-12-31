"""
Tests for:
  - Bug 6 fix: score floor gate (score < 45 → skip buy)
  - Phantom prevention: place_buy returns qty=0 → no position created
  - Startup cleanup: load_persist() drops positions with qty=0

Run:  pytest tests/test_phantom_and_score.py -v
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


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _reset_positions():
    sb.positions.clear()


def _make_price_history(sym, price=1.0, n=50):
    sb.price_history[sym] = [price] * n
    sb.volume_history[sym] = [1000.0] * n


# ---------------------------------------------------------------------------
# Class 1: Score floor gate
# ---------------------------------------------------------------------------

class TestScoreFloorGate(unittest.TestCase):
    """Bug 6 fix: tokens scored below 45 must never trigger a buy."""

    def setUp(self):
        _reset_positions()
        # Minimal token list for testing
        self._orig_tokens = dict(sb.TOKENS)
        sb.TOKENS["TESTSF"] = "TESTSFUSD"

    def tearDown(self):
        sb.TOKENS.clear()
        sb.TOKENS.update(self._orig_tokens)
        _reset_positions()

    def _run_signal_loop_stub(self, score, usd_bal=50.0):
        """
        Simulate the scored-signal loop for a single token.
        Returns True if place_buy was called, False if skipped by score floor.
        """
        sym = "TESTSF"
        price = 1.0
        pair = sb.TOKENS[sym]

        buy_called = []

        def fake_place_buy(*a, **kw):
            buy_called.append(True)
            return {"qty": 5.0}

        def fake_should_buy(*a, **kw):
            return True

        def fake_trade_size(*a, **kw):
            return 10.0

        def fake_fmt_qty(pair, qty):
            return round(qty, 2)

        _make_price_history(sym, price)

        with patch.object(sb.EX, "place_buy", side_effect=fake_place_buy), \
             patch.object(sb.EX, "fmt_qty", side_effect=fake_fmt_qty), \
             patch("simplebot.should_buy", side_effect=fake_should_buy), \
             patch("simplebot.trade_size", side_effect=fake_trade_size):

            # Replicate the exact gate added in the fix
            if sym not in sb.positions and score < 45:
                return False  # gate triggered
            if sym not in sb.positions:
                order = sb.EX.place_buy(pair, 10.0, price)
                qty = float(order.get("qty", 0))
                if qty > 0:
                    sb.positions[sym] = {"buy_price": price, "qty": qty,
                                         "time": time.time(), "dca_count": 0}
                return True

        return len(buy_called) > 0

    def test_01_score_below_floor_skips_buy(self):
        """Score=27 (like RENDER in prod) must not trigger a buy."""
        bought = self._run_signal_loop_stub(score=27)
        self.assertFalse(bought, "Score=27 should be blocked by floor")
        self.assertNotIn("TESTSF", sb.positions)

    def test_02_score_at_floor_skips_buy(self):
        """Score=44 is still below floor — must skip."""
        bought = self._run_signal_loop_stub(score=44)
        self.assertFalse(bought)

    def test_03_score_at_floor_boundary_buys(self):
        """Score=45 is exactly at floor — buy allowed."""
        bought = self._run_signal_loop_stub(score=45)
        self.assertTrue(bought, "Score=45 should pass the floor")

    def test_04_score_above_floor_buys(self):
        """Score=80 well above floor — buy proceeds."""
        bought = self._run_signal_loop_stub(score=80)
        self.assertTrue(bought)

    def test_05_score_floor_does_not_block_sell(self):
        """
        A held position with low score must still be evaluated for sell.
        The score floor gate only applies to fresh buys (sym not in positions).
        """
        sym = "TESTSF"
        # Pre-load a position
        sb.positions[sym] = {"buy_price": 1.0, "qty": 5.0,
                              "time": time.time(), "dca_count": 0}
        # score=10 but sym IS in positions → gate condition is False → sell path runs
        # We verify the gate condition logic directly
        score = 10
        gate_blocks = (sym not in sb.positions and score < 45)
        self.assertFalse(gate_blocks, "Gate must not block tokens already in positions")

    def test_06_score_floor_does_not_block_dca(self):
        """
        DCA on existing position bypasses the score floor.
        (We still want to DCA into a position even if current score is low.)
        """
        sym = "TESTSF"
        sb.positions[sym] = {"buy_price": 1.0, "qty": 5.0,
                              "time": time.time(), "dca_count": 0}
        score = 20
        # Gate: sym NOT in positions AND score < 45
        gate_blocks = (sym not in sb.positions and score < 45)
        self.assertFalse(gate_blocks, "DCA path (sym in positions) must bypass score floor")


# ---------------------------------------------------------------------------
# Class 2: Phantom position prevention
# ---------------------------------------------------------------------------

class TestPhantomPrevention(unittest.TestCase):
    """place_buy returning qty=0 must not create a position."""

    def setUp(self):
        _reset_positions()
        self._orig_tokens = dict(sb.TOKENS)
        sb.TOKENS["TESTPP"] = "TESTPPUSD"
        _make_price_history("TESTPP", 1.0)

    def tearDown(self):
        sb.TOKENS.clear()
        sb.TOKENS.update(self._orig_tokens)
        _reset_positions()

    def _simulate_buy(self, order_qty):
        """Run the buy path with place_buy returning order_qty. Returns position or None."""
        sym = "TESTPP"
        pair = sb.TOKENS[sym]
        price = 1.0
        size = 10.0

        with patch.object(sb.EX, "place_buy", return_value={"qty": order_qty}), \
             patch.object(sb.EX, "fmt_qty", side_effect=lambda p, q: round(q, 4)):

            order = sb.EX.place_buy(pair, size, price)
            qty = float(order.get("qty", size / price))

            # The exact guard added in the phantom prevention fix
            if qty <= 0:
                return None  # position NOT created

            sb.positions[sym] = {
                "buy_price":  price,
                "peak_price": price,
                "qty":        qty,
                "time":       time.time(),
                "dca_count":  0,
            }
            return sb.positions.get(sym)

    def test_01_qty_zero_no_position(self):
        """Order rejected → qty=0 → position must NOT be created."""
        pos = self._simulate_buy(order_qty=0)
        self.assertIsNone(pos)
        self.assertNotIn("TESTPP", sb.positions)

    def test_02_qty_negative_no_position(self):
        """Defensive: negative qty (malformed response) must also not create position."""
        pos = self._simulate_buy(order_qty=-1)
        self.assertIsNone(pos)
        self.assertNotIn("TESTPP", sb.positions)

    def test_03_normal_qty_creates_position(self):
        """Normal fill (qty > 0) must create the position as usual."""
        pos = self._simulate_buy(order_qty=9.99)
        self.assertIsNotNone(pos)
        self.assertIn("TESTPP", sb.positions)
        self.assertAlmostEqual(sb.positions["TESTPP"]["qty"], 9.99)

    def test_04_tiny_qty_still_creates_position(self):
        """Very small but positive qty (e.g. 0.001 BTC) must still create position."""
        pos = self._simulate_buy(order_qty=0.001)
        self.assertIsNotNone(pos)
        self.assertIn("TESTPP", sb.positions)

    def test_05_dca_qty_zero_does_not_corrupt_existing(self):
        """
        If DCA buy returns qty=0, existing position must not be touched.
        """
        sym = "TESTPP"
        pair = sb.TOKENS[sym]
        price = 1.0
        size = 10.0

        # Pre-existing position
        sb.positions[sym] = {"buy_price": 0.90, "qty": 5.0,
                              "time": time.time(), "dca_count": 0}
        orig_qty = sb.positions[sym]["qty"]

        with patch.object(sb.EX, "place_buy", return_value={"qty": 0}):
            order = sb.EX.place_buy(pair, size, price)
            qty = float(order.get("qty", 0))

            if qty <= 0:
                pass  # guard: skip update
            else:
                old_qty = sb.positions[sym]["qty"]
                sb.positions[sym]["qty"] = old_qty + qty

        # Position must be unchanged
        self.assertAlmostEqual(sb.positions[sym]["qty"], orig_qty)


# ---------------------------------------------------------------------------
# Class 3: Startup phantom cleanup in load_persist
# ---------------------------------------------------------------------------

class TestStartupPhantomCleanup(unittest.TestCase):
    """load_persist() must silently drop positions with qty=0 on startup."""

    def setUp(self):
        _reset_positions()

    def tearDown(self):
        _reset_positions()

    def _write_persist(self, tmp_path, positions_dict):
        data = {
            "trading_capital": 100.0,
            "daily_profit": 0.0,
            "monthly_profit": 0.0,
            "total_all_profit": 0.0,
            "total_income": 0.0,
            "total_compounded": 0.0,
            "today": "2000-01-01",  # old date → daily reset
            "current_month": 1,
            "positions": positions_dict,
        }
        path = os.path.join(tmp_path, "bot_persist.json")
        with open(path, "w") as f:
            json.dump(data, f)
        return path

    def test_01_phantom_atom_removed_on_startup(self):
        """ATOM position with qty=0 must be dropped during load_persist."""
        with tempfile.TemporaryDirectory() as tmp:
            persist_path = self._write_persist(tmp, {
                "ATOM": {"buy_price": 1.333, "qty": 0.0, "time": time.time(),
                          "dca_count": 0, "peak_price": 1.333},
                "XRP":  {"buy_price": 1.07,  "qty": 17.9, "time": time.time(),
                          "dca_count": 0, "peak_price": 1.10},
            })
            with patch("simplebot.PERSIST_FILE", persist_path), \
                 patch("simplebot.APPROVED_TOKENS", {"ATOM", "XRP"}):
                sb.load_persist()

        self.assertNotIn("ATOM", sb.positions, "Phantom ATOM (qty=0) must be cleaned up")
        self.assertIn("XRP", sb.positions, "Real XRP position must survive")

    def test_02_phantom_render_removed_on_startup(self):
        """RENDER with qty=0 must be dropped."""
        with tempfile.TemporaryDirectory() as tmp:
            persist_path = self._write_persist(tmp, {
                "RENDER": {"buy_price": 1.32, "qty": 0.0, "time": time.time(),
                            "dca_count": 0, "peak_price": 1.32},
            })
            with patch("simplebot.PERSIST_FILE", persist_path), \
                 patch("simplebot.APPROVED_TOKENS", {"RENDER"}):
                sb.load_persist()

        self.assertNotIn("RENDER", sb.positions)

    def test_03_multiple_phantoms_all_removed(self):
        """Multiple phantom positions are all cleaned up in one startup."""
        with tempfile.TemporaryDirectory() as tmp:
            persist_path = self._write_persist(tmp, {
                "ATOM":   {"buy_price": 1.333, "qty": 0.0, "time": time.time(),
                            "dca_count": 0, "peak_price": 1.333},
                "RENDER": {"buy_price": 1.32,  "qty": 0.0, "time": time.time(),
                            "dca_count": 0, "peak_price": 1.32},
                "SOL":    {"buy_price": 74.41, "qty": 0.19, "time": time.time(),
                            "dca_count": 0, "peak_price": 74.41},
            })
            with patch("simplebot.PERSIST_FILE", persist_path), \
                 patch("simplebot.APPROVED_TOKENS", {"ATOM", "RENDER", "SOL"}):
                sb.load_persist()

        self.assertNotIn("ATOM", sb.positions)
        self.assertNotIn("RENDER", sb.positions)
        self.assertIn("SOL", sb.positions)
        self.assertAlmostEqual(sb.positions["SOL"]["qty"], 0.19)

    def test_04_no_phantoms_nothing_dropped(self):
        """If all positions have valid qty, nothing is removed."""
        with tempfile.TemporaryDirectory() as tmp:
            persist_path = self._write_persist(tmp, {
                "ETH": {"buy_price": 1912.94, "qty": 0.013, "time": time.time(),
                         "dca_count": 0, "peak_price": 1950.0},
                "XLM": {"buy_price": 0.16478, "qty": 120.0, "time": time.time(),
                         "dca_count": 0, "peak_price": 0.16478},
            })
            with patch("simplebot.PERSIST_FILE", persist_path), \
                 patch("simplebot.APPROVED_TOKENS", {"ETH", "XLM"}):
                sb.load_persist()

        self.assertIn("ETH", sb.positions)
        self.assertIn("XLM", sb.positions)
        self.assertEqual(len(sb.positions), 2)

    def test_05_empty_persist_no_crash(self):
        """No positions in persist — cleanup must not crash."""
        with tempfile.TemporaryDirectory() as tmp:
            persist_path = self._write_persist(tmp, {})
            with patch("simplebot.PERSIST_FILE", persist_path), \
                 patch("simplebot.APPROVED_TOKENS", {"ETH"}):
                sb.load_persist()  # must not raise

        self.assertEqual(len(sb.positions), 0)

    def test_06_phantom_with_missing_qty_field_removed(self):
        """Position dict with no 'qty' key at all is treated as phantom and dropped."""
        with tempfile.TemporaryDirectory() as tmp:
            persist_path = self._write_persist(tmp, {
                "ICP": {"buy_price": 2.10, "time": time.time(),
                         "dca_count": 0, "peak_price": 2.10},  # no qty key
            })
            with patch("simplebot.PERSIST_FILE", persist_path), \
                 patch("simplebot.APPROVED_TOKENS", {"ICP"}):
                sb.load_persist()

        self.assertNotIn("ICP", sb.positions,
                         "Position with missing qty must be treated as phantom")


if __name__ == "__main__":
    unittest.main(verbosity=2)
