"""
test_manual_override.py
=======================
Tests for:
  1. check_manual_overrides() — file-based manual BUY/SELL commands
  2. check_dust_positions()   — auto-sell dust that recovers above exchange minimum

RULE: NEVER change a test scenario without discussing it first.
"""

import os, sys, types, math, tempfile, unittest

os.environ["SIMPLEBOT_TEST_MODE"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# ── Fake exchange ─────────────────────────────────────────────────────────────

_buy_orders  = []   # records placed buy orders
_sell_orders = []   # records placed sell orders
_live_bal    = {}   # mock exchange balances

def _reset_orders():
    _buy_orders.clear()
    _sell_orders.clear()

def _make_fake_exchange():
    ex = types.ModuleType("exchange_binance")
    ex.BASE_URL = "https://api.binance.us"
    ex.PAIRS = {
        "THETA":"THETAUSD","DOGE":"DOGEUSD","XRP":"XRPUSD",
        "SOL":"SOLUSD","ALGO":"ALGOUSD","HBAR":"HBARUSD",
        "BTC":"BTCUSD","ETH":"ETHUSD","FET":"FETUSD",
    }
    ex.pair  = lambda sym: ex.PAIRS.get(sym.upper(), f"{sym.upper()}USD")
    ex.init  = lambda *a, **kw: None
    ex.name  = lambda: "BINANCE.US"
    ex.get_balances     = lambda: dict(_live_bal)
    ex.get_all_prices   = lambda tokens: {v: 1.0 for v in tokens.values()}
    ex.min_order_usd    = lambda p: 10.0
    ex.fmt_price        = lambda p, price: f"{price:.3f}"
    ex.fmt_qty          = lambda p, qty: (
        math.floor(qty) if p.upper() in ("DOGEUSD","XRPUSD","ALGOUSD","HBARUSD") else
        math.floor(qty * 100) / 100
    )
    def _place_buy(p, usd, price, market=False):
        qty = usd / price
        _buy_orders.append({"pair": p, "usd": usd, "price": price, "qty": qty})
        return {"qty": qty, "price": price}
    def _place_sell(p, qty, price, market=False):
        _sell_orders.append({"pair": p, "qty": qty, "price": price})
        return {"status": "FILLED"}
    ex.place_buy  = _place_buy
    ex.place_sell = _place_sell
    ex.get_klines = lambda *a, **kw: []
    return ex

sys.modules["exchange_binance"] = _make_fake_exchange()

import simplebot as sb


# ── Helpers ───────────────────────────────────────────────────────────────────

def write_override(content, path):
    with open(path, "w") as f:
        f.write(content)

def read_override(path):
    with open(path) as f:
        return f.read()

def set_position(sym, buy_price, qty):
    sb.positions[sym] = {
        "buy_price":  buy_price,
        "peak_price": buy_price,
        "qty":        qty,
        "time":       0,
        "dca_count":  0,
        "seeded":     False,
    }

def clear_state():
    sb.positions.clear()
    sb.usd_bal = 500.0
    _live_bal.clear()
    _live_bal["USD"] = 500.0
    _reset_orders()
    # Re-bind sb.EX to the fake exchange in case another test module loaded
    # simplebot first with a different exchange binding.
    sb.EX = sys.modules["exchange_binance"]

def inject_price(sym, price):
    """Inject a price into price_history so get_price() can find it."""
    pair = sb.EX.pair(sym)
    sb.price_history[sym] = [price] * 30
    # Patch get_price to return injected value
    sb._price_feed_cache[pair] = price


# ══════════════════════════════════════════════════════════════════════════════
class TestManualOverrideSell(unittest.TestCase):
    """Manual SELL commands via override file."""

    def setUp(self):
        clear_state()
        self.tmp = tempfile.NamedTemporaryFile(mode="w", suffix=".txt",
                                               delete=False, dir="/tmp")
        self.tmp.close()
        sb.OVERRIDE_FILE = self.tmp.name

    def tearDown(self):
        os.unlink(self.tmp.name)
        sb.OVERRIDE_FILE = os.path.join(sb._BOT_DIR, "manual_override.txt")

    def test_01_sell_ok_executes(self):
        """THETA=SELL;OK → places a sell order and marks DONE."""
        set_position("THETA", 2.0, 50.0)
        _live_bal["THETA"] = 50.0
        inject_price("THETA", 2.50)
        write_override("THETA=SELL;OK\n", self.tmp.name)

        sb.check_manual_overrides()

        self.assertEqual(len(_sell_orders), 1, "Should place exactly one sell order")
        self.assertEqual(_sell_orders[0]["pair"], "THETAUSD")
        content = read_override(self.tmp.name)
        self.assertIn("DONE", content, "Line should be rewritten to ;DONE")
        self.assertNotIn(";OK", content, ";OK must be gone after processing")

    def test_01b_sell_removes_position(self):
        """After manual sell, position is removed from tracking."""
        set_position("THETA", 2.0, 50.0)
        _live_bal["THETA"] = 50.0
        inject_price("THETA", 2.50)
        write_override("THETA=SELL;OK\n", self.tmp.name)

        sb.check_manual_overrides()

        self.assertNotIn("THETA", sb.positions,
            "Position must be removed after manual sell")

    def test_01c_sell_at_loss_allowed(self):
        """Manual sell bypasses the profit rule — sells even at a loss."""
        set_position("THETA", 5.0, 20.0)   # bought at $5
        _live_bal["THETA"] = 20.0
        inject_price("THETA", 3.0)          # now at $3 — a loss
        write_override("THETA=SELL;OK\n", self.tmp.name)

        sb.check_manual_overrides()

        self.assertEqual(len(_sell_orders), 1,
            "Manual sell must execute even at a loss")

    def test_01d_sell_no_balance_marks_error(self):
        """If no balance on exchange, writes ERROR instead of DONE."""
        inject_price("THETA", 2.50)
        _live_bal["THETA"] = 0.0   # nothing to sell
        write_override("THETA=SELL;OK\n", self.tmp.name)

        sb.check_manual_overrides()

        content = read_override(self.tmp.name)
        self.assertIn("ERROR", content, "Should mark ERROR when no balance")
        self.assertEqual(len(_sell_orders), 0, "No sell order should be placed")

    def test_01e_sell_case_insensitive(self):
        """theta=sell;ok (lowercase) is parsed correctly."""
        set_position("THETA", 2.0, 50.0)
        _live_bal["THETA"] = 50.0
        inject_price("THETA", 2.50)
        write_override("theta=sell;ok\n", self.tmp.name)

        sb.check_manual_overrides()

        self.assertEqual(len(_sell_orders), 1)
        content = read_override(self.tmp.name)
        self.assertIn("DONE", content.upper())


# ══════════════════════════════════════════════════════════════════════════════
class TestManualOverrideBuy(unittest.TestCase):
    """Manual BUY commands via override file."""

    def setUp(self):
        clear_state()
        self.tmp = tempfile.NamedTemporaryFile(mode="w", suffix=".txt",
                                               delete=False, dir="/tmp")
        self.tmp.close()
        sb.OVERRIDE_FILE = self.tmp.name

    def tearDown(self):
        os.unlink(self.tmp.name)
        sb.OVERRIDE_FILE = os.path.join(sb._BOT_DIR, "manual_override.txt")

    def test_02_buy_ok_executes(self):
        """DOGE=BUY;OK → places a buy order and marks DONE."""
        inject_price("DOGE", 0.15)
        write_override("DOGE=BUY;OK\n", self.tmp.name)

        sb.check_manual_overrides()

        self.assertEqual(len(_buy_orders), 1, "Should place exactly one buy order")
        self.assertEqual(_buy_orders[0]["pair"], "DOGEUSD")
        content = read_override(self.tmp.name)
        self.assertIn("DONE", content)
        self.assertNotIn(";OK", content)

    def test_02b_buy_creates_position(self):
        """After manual buy, position is tracked."""
        inject_price("DOGE", 0.15)
        write_override("DOGE=BUY;OK\n", self.tmp.name)

        sb.check_manual_overrides()

        self.assertIn("DOGE", sb.positions,
            "Position must exist after manual buy")

    def test_02c_buy_insufficient_balance_marks_error(self):
        """If USD balance < min_order, writes ERROR."""
        sb.usd_bal = 5.0   # below $10 minimum
        inject_price("DOGE", 0.15)
        write_override("DOGE=BUY;OK\n", self.tmp.name)

        sb.check_manual_overrides()

        content = read_override(self.tmp.name)
        self.assertIn("ERROR", content)
        self.assertEqual(len(_buy_orders), 0)

    def test_02d_buy_dca_updates_avg(self):
        """Manual BUY when already holding → updates weighted average price."""
        set_position("DOGE", 0.20, 100.0)   # holding 100 DOGE at $0.20
        inject_price("DOGE", 0.15)           # price dropped to $0.15
        write_override("DOGE=BUY;OK\n", self.tmp.name)

        sb.check_manual_overrides()

        self.assertIn("DOGE", sb.positions)
        # new avg must be between 0.15 and 0.20
        avg = sb.positions["DOGE"]["buy_price"]
        self.assertGreater(avg, 0.15 - 0.001)
        self.assertLess(avg, 0.20 + 0.001)


# ══════════════════════════════════════════════════════════════════════════════
class TestManualOverrideFileHandling(unittest.TestCase):
    """File format, comments, DONE lines, missing file."""

    def setUp(self):
        clear_state()
        self.tmp = tempfile.NamedTemporaryFile(mode="w", suffix=".txt",
                                               delete=False, dir="/tmp")
        self.tmp.close()
        sb.OVERRIDE_FILE = self.tmp.name

    def tearDown(self):
        os.unlink(self.tmp.name)
        sb.OVERRIDE_FILE = os.path.join(sb._BOT_DIR, "manual_override.txt")

    def test_03_done_lines_not_reprocessed(self):
        """Lines already marked ;DONE are not acted on again."""
        write_override("THETA=SELL;DONE\n", self.tmp.name)
        sb.check_manual_overrides()
        self.assertEqual(len(_sell_orders), 0, "DONE line must not trigger another sell")

    def test_03b_comments_ignored(self):
        """Lines starting with # are preserved as-is."""
        write_override("# This is a comment\nDOGE=SELL;DONE\n", self.tmp.name)
        sb.check_manual_overrides()
        content = read_override(self.tmp.name)
        self.assertIn("# This is a comment", content, "Comment must be preserved")

    def test_03c_missing_file_no_crash(self):
        """If override file does not exist, function returns silently."""
        sb.OVERRIDE_FILE = "/tmp/does_not_exist_override.txt"
        try:
            sb.check_manual_overrides()   # must not raise
        except Exception as e:
            self.fail(f"check_manual_overrides raised on missing file: {e}")

    def test_03d_multiple_commands_in_one_file(self):
        """Multiple ;OK lines in one file — all executed in one pass."""
        set_position("THETA", 2.0, 50.0)
        set_position("DOGE",  0.15, 200.0)
        _live_bal["THETA"] = 50.0
        _live_bal["DOGE"]  = 200.0
        inject_price("THETA", 2.5)
        inject_price("DOGE",  0.15)
        write_override("THETA=SELL;OK\nDOGE=SELL;OK\n", self.tmp.name)

        sb.check_manual_overrides()

        self.assertEqual(len(_sell_orders), 2, "Both sell orders should execute")
        content = read_override(self.tmp.name)
        self.assertEqual(content.upper().count("DONE"), 2)

    def test_03e_mixed_done_and_ok(self):
        """File with one DONE and one OK — only the OK line executes."""
        set_position("DOGE", 0.15, 200.0)
        _live_bal["DOGE"] = 200.0
        inject_price("DOGE", 0.18)
        write_override("THETA=SELL;DONE\nDOGE=SELL;OK\n", self.tmp.name)

        sb.check_manual_overrides()

        self.assertEqual(len(_sell_orders), 1, "Only the OK line should execute")


# ══════════════════════════════════════════════════════════════════════════════
class TestDustPositionRecovery(unittest.TestCase):
    """check_dust_positions() auto-sells dust that recovers above min notional."""

    def setUp(self):
        clear_state()

    def test_04_dust_above_min_sold(self):
        """
        Position with notional in $10.10–$12 band and gain > 0 → auto-rescued.
        Uses 100 DOGE at $0.10 (buy=$10), now $0.11 → notional=$11 (in band, +10% gain).
        """
        set_position("DOGE", 0.10, 100.0)   # bought 100 DOGE at $0.10 (original $10)
        pair = sb.EX.pair("DOGE")
        sb._price_feed_cache[pair] = 0.11    # now $0.11 → notional=$11, in $10.1–$12 band

        sb.check_dust_positions()

        self.assertEqual(len(_sell_orders), 1, "Dust recovery should place a sell")
        self.assertNotIn("DOGE", sb.positions, "Position removed after dust sell")

    def test_04b_dust_below_min_not_sold(self):
        """Position notional still below min ($10) → not sold yet."""
        set_position("DOGE", 0.10, 50.0)   # 50 DOGE at $0.10 = $5 notional
        pair = sb.EX.pair("DOGE")
        sb._price_feed_cache[pair] = 0.10  # still only $5

        sb.check_dust_positions()

        self.assertEqual(len(_sell_orders), 0, "Below min — should not sell")
        self.assertIn("DOGE", sb.positions, "Position should still be open")

    def test_04c_dust_at_loss_not_sold(self):
        """Dust recovery respects breakeven rule — never sells at a loss.
        100 DOGE bought at $0.12, now $0.11 → notional=$11 (in band) but at a loss."""
        set_position("DOGE", 0.12, 100.0)   # bought at $0.12
        pair = sb.EX.pair("DOGE")
        sb._price_feed_cache[pair] = 0.11    # now $0.11 — a loss, notional=$11 in band

        sb.check_dust_positions()

        self.assertEqual(len(_sell_orders), 0,
            "Dust recovery must not sell at a loss")
        self.assertIn("DOGE", sb.positions)

    def test_04d_dust_at_breakeven_sells(self):
        """
        Exactly at buy price (0% gain) → dust IS sold.
        Selling at breakeven recovers stuck cash with no loss — correct behaviour.
        The only guard is: don't sell at a LOSS (price < buy_price).
        100 DOGE at $0.11 buy → notional=$11 (in band), price=$0.11 (breakeven).
        """
        set_position("DOGE", 0.11, 100.0)
        pair = sb.EX.pair("DOGE")
        sb._price_feed_cache[pair] = 0.11   # exactly at buy price, notional=$11

        sb.check_dust_positions()

        self.assertEqual(len(_sell_orders), 1,
            "Breakeven dust should be sold — no loss, frees cash")

    def test_04e_no_positions_no_error(self):
        """With empty positions dict, function runs without error."""
        sb.positions.clear()
        try:
            sb.check_dust_positions()
        except Exception as e:
            self.fail(f"check_dust_positions raised with empty positions: {e}")


if __name__ == "__main__":
    print("=" * 60)
    print("  🎯 Manual Override & Dust Recovery Tests")
    print("=" * 60)
    unittest.main(verbosity=2)
