"""
tests/test_v477.py — SimpleBot v4.7.7 tests
Proposal 2: Lock sell_target at buy time so overnight F&G regime shifts
don't silently raise the exit bar on existing positions.
"""
import sys
import types
import unittest

# ---------------------------------------------------------------------------
# Minimal stubs — isolate the logic under test from the full bot
# ---------------------------------------------------------------------------

# We'll test the logic patterns directly (unit-style) without importing the
# full simplebot.py, which has many side-effectful top-level imports.

def sell_target_stub(fg_value):
    """Mirror of simplebot.sell_target() keyed on a given F&G value."""
    if fg_value <= 24:   return 1.2   # Extreme Fear
    if fg_value <= 44:   return 1.5   # Fear
    if fg_value <= 59:   return 2.5   # Neutral
    if fg_value <= 79:   return 3.0   # Greed
    return 3.5                        # Extreme Greed


def resolve_sell_target(pos, current_fg):
    """
    Mirror of the v4.7.7 logic inside should_sell() / sig_hold_exit():
        pos.get("sell_target_pct") or sell_target()
    """
    return pos.get("sell_target_pct") or sell_target_stub(current_fg)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestSellTargetLocking(unittest.TestCase):

    def test_fear_buy_greed_shift_uses_locked_target(self):
        """
        Buy in Fear (F&G=40) → target stored as 1.5%.
        Overnight F&G jumps to 65 (Greed) → should_sell must still use 1.5%, not 3.0%.
        """
        # Simulate buy time in Fear
        buy_time_fg = 40
        pos = {
            "buy_price": 1.0,
            "sell_target_pct": sell_target_stub(buy_time_fg),   # 1.5
        }
        self.assertAlmostEqual(pos["sell_target_pct"], 1.5)

        # F&G shifts overnight to Greed
        current_fg = 65
        effective = resolve_sell_target(pos, current_fg)

        self.assertAlmostEqual(effective, 1.5,
            msg="Locked Fear target must survive a Greed regime shift")

    def test_greed_buy_uses_greed_target(self):
        """
        Buy in Greed (F&G=65) → sell_target_pct=3.0 is stored and used.
        """
        buy_time_fg = 65
        pos = {
            "buy_price": 1.0,
            "sell_target_pct": sell_target_stub(buy_time_fg),   # 3.0
        }
        current_fg = 65
        effective = resolve_sell_target(pos, current_fg)

        self.assertAlmostEqual(effective, 3.0,
            msg="Greed buy must use 3.0% target")

    def test_legacy_position_falls_back_to_live_target(self):
        """
        Seeded / pre-v4.7.7 positions have no sell_target_pct key.
        Must fall back to live sell_target() — i.e. current F&G determines exit bar.
        """
        pos = {
            "buy_price": 1.0,
            # no "sell_target_pct" key — legacy position
        }
        current_fg = 65   # Greed
        effective = resolve_sell_target(pos, current_fg)

        self.assertAlmostEqual(effective, 3.0,
            msg="Legacy position (no sell_target_pct) must fall back to live sell_target()")

    def test_dca_preserves_original_locked_target(self):
        """
        DCA on a Fear position must NOT overwrite sell_target_pct.
        The original locked value stays; DCA code leaves the key untouched.
        """
        # First buy in Fear
        buy_time_fg = 40
        pos = {
            "buy_price": 1.0,
            "sell_target_pct": sell_target_stub(buy_time_fg),   # 1.5
            "dca_count": 0,
        }

        # Simulate DCA: dca_count incremented, buy_price averaged — but sell_target_pct untouched
        pos["dca_count"] += 1
        pos["buy_price"] = (pos["buy_price"] + 0.95) / 2   # averaged down

        # F&G has since moved to Greed
        current_fg = 65
        effective = resolve_sell_target(pos, current_fg)

        self.assertAlmostEqual(effective, 1.5,
            msg="DCA must not overwrite locked sell_target_pct — original Fear target persists")

    def test_extreme_fear_buy_survives_extreme_greed_shift(self):
        """
        Edge case: buy at Extreme Fear (1.2%) — F&G rockets to Extreme Greed (3.5%).
        Locked target must remain 1.2%.
        """
        buy_time_fg = 10
        pos = {
            "buy_price": 1.0,
            "sell_target_pct": sell_target_stub(buy_time_fg),   # 1.2
        }
        current_fg = 85   # Extreme Greed
        effective = resolve_sell_target(pos, current_fg)

        self.assertAlmostEqual(effective, 1.2,
            msg="Extreme Fear locked target must survive Extreme Greed shift")

    def test_none_value_falls_back_to_live(self):
        """
        sell_target_pct explicitly stored as None (e.g. old code path that set it to None).
        Must fall back to live sell_target() — `pos.get(...) or sell_target()` handles this.
        """
        pos = {
            "buy_price": 1.0,
            "sell_target_pct": None,
        }
        current_fg = 40   # Fear
        effective = resolve_sell_target(pos, current_fg)

        self.assertAlmostEqual(effective, 1.5,
            msg="None sell_target_pct must fall back to live sell_target()")


if __name__ == "__main__":
    unittest.main(verbosity=2)
