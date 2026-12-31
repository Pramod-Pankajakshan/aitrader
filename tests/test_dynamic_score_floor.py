"""
Tests for dynamic score floor (Fear & Greed-aware buy gate).

Fear & Greed → Floor:
  0–24  Extreme Fear  → 33
  25–35 Fear          → 37
  36–59 Neutral       → 45
  60–79 Greed         → 52
  80+   Extreme Greed → 58

Run: python -m unittest tests.test_dynamic_score_floor -v
"""
import os
import sys
import unittest
from unittest.mock import patch

os.environ["SIMPLEBOT_TEST_MODE"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import simplebot as sb


def _set_fg(value, label="Test"):
    sb._fear_greed_cache["value"] = value
    sb._fear_greed_cache["label"] = label


class TestScoreFloorValues(unittest.TestCase):
    """score_floor() returns the correct threshold for each F&G band."""

    def test_01_extreme_fear_floor_33(self):
        _set_fg(10, "Extreme Fear")
        self.assertEqual(sb.score_floor(), 33)

    def test_02_extreme_fear_boundary_24(self):
        _set_fg(24, "Extreme Fear")
        self.assertEqual(sb.score_floor(), 33)

    def test_03_fear_floor_37(self):
        _set_fg(25, "Fear")
        self.assertEqual(sb.score_floor(), 37)

    def test_04_fear_floor_37_at_27(self):
        """Current live market (F&G=27) → floor=37."""
        _set_fg(27, "Fear")
        self.assertEqual(sb.score_floor(), 37)

    def test_05_fear_boundary_35(self):
        _set_fg(35, "Fear")
        self.assertEqual(sb.score_floor(), 37)

    def test_06_neutral_floor_45(self):
        _set_fg(36, "Neutral")
        self.assertEqual(sb.score_floor(), 45)

    def test_07_neutral_mid(self):
        _set_fg(50, "Neutral")
        self.assertEqual(sb.score_floor(), 45)

    def test_08_neutral_boundary_59(self):
        _set_fg(59, "Neutral")
        self.assertEqual(sb.score_floor(), 45)

    def test_09_greed_floor_52(self):
        _set_fg(60, "Greed")
        self.assertEqual(sb.score_floor(), 52)

    def test_10_greed_boundary_79(self):
        _set_fg(79, "Greed")
        self.assertEqual(sb.score_floor(), 52)

    def test_11_extreme_greed_floor_58(self):
        _set_fg(80, "Extreme Greed")
        self.assertEqual(sb.score_floor(), 58)

    def test_12_extreme_greed_100(self):
        _set_fg(100, "Extreme Greed")
        self.assertEqual(sb.score_floor(), 58)


class TestScoreFloorBuyGate(unittest.TestCase):
    """Verify the floor correctly gates buys in different market conditions."""

    def setUp(self):
        sb.positions.clear()

    def tearDown(self):
        sb.positions.clear()

    def _gate_blocks(self, score, fg):
        """Simulate the gate condition: True if buy would be blocked."""
        _set_fg(fg)
        sym = "TESTGATE"
        sb.positions.pop(sym, None)
        return sym not in sb.positions and score < sb.score_floor()

    # --- Extreme Fear market ---
    def test_13_extreme_fear_score_32_blocked(self):
        """F&G=10, score=32 → just below floor(33) → blocked."""
        self.assertTrue(self._gate_blocks(32, 10))

    def test_14_extreme_fear_score_33_allowed(self):
        """F&G=10, score=33 → exactly at floor → allowed."""
        self.assertFalse(self._gate_blocks(33, 10))

    def test_15_extreme_fear_score_27_blocked(self):
        """RENDER-like score=27 in extreme fear → still blocked."""
        self.assertTrue(self._gate_blocks(27, 10))

    # --- Fear market (current live conditions) ---
    def test_16_fear_score_36_blocked(self):
        """F&G=27, score=36 → below floor(37) → blocked."""
        self.assertTrue(self._gate_blocks(36, 27))

    def test_17_fear_score_37_allowed(self):
        """F&G=27, score=37 → exactly at floor → allowed."""
        self.assertFalse(self._gate_blocks(37, 27))

    def test_18_fear_score_50_allowed(self):
        """F&G=27, score=50 → well above floor → allowed."""
        self.assertFalse(self._gate_blocks(50, 27))

    def test_19_fear_score_27_blocked(self):
        """F&G=27 (live), score=27 (RENDER situation) → still blocked."""
        self.assertTrue(self._gate_blocks(27, 27))

    # --- Neutral market ---
    def test_20_neutral_score_44_blocked(self):
        """F&G=50, score=44 → below floor(45) → blocked."""
        self.assertTrue(self._gate_blocks(44, 50))

    def test_21_neutral_score_45_allowed(self):
        """F&G=50, score=45 → at floor → allowed."""
        self.assertFalse(self._gate_blocks(45, 50))

    def test_22_neutral_score_37_blocked(self):
        """F&G=50, score=37 — ok in fear but blocked in neutral."""
        self.assertTrue(self._gate_blocks(37, 50))

    # --- Greed market ---
    def test_23_greed_score_51_blocked(self):
        """F&G=70, score=51 → below floor(52) → blocked."""
        self.assertTrue(self._gate_blocks(51, 70))

    def test_24_greed_score_52_allowed(self):
        """F&G=70, score=52 → at floor → allowed."""
        self.assertFalse(self._gate_blocks(52, 70))

    def test_25_greed_score_45_blocked(self):
        """Score=45 normally fine but blocked in greed market."""
        self.assertTrue(self._gate_blocks(45, 70))

    # --- Extreme Greed market ---
    def test_26_extreme_greed_score_57_blocked(self):
        """F&G=90, score=57 → below floor(58) → blocked."""
        self.assertTrue(self._gate_blocks(57, 90))

    def test_27_extreme_greed_score_58_allowed(self):
        """F&G=90, score=58 → at floor → allowed."""
        self.assertFalse(self._gate_blocks(58, 90))

    # --- DCA never blocked ---
    def test_28_existing_position_never_blocked_by_floor(self):
        """Gate only applies to fresh buys (sym not in positions)."""
        _set_fg(90)  # extreme greed, highest floor
        sym = "TESTGATE"
        sb.positions[sym] = {"buy_price": 1.0, "qty": 5.0}
        # Even score=10 should not trigger gate when already holding
        gate_triggered = sym not in sb.positions and 10 < sb.score_floor()
        self.assertFalse(gate_triggered)


class TestScoreFloorFearMarketDips(unittest.TestCase):
    """
    Regression tests: dip signals that were wrongly blocked at floor=45
    must now be allowed in fear market at floor=37.
    """

    def setUp(self):
        sb.positions.clear()
        _set_fg(27, "Fear")  # live market conditions

    def tearDown(self):
        sb.positions.clear()

    def test_29_sol_score_49_allowed_in_fear(self):
        """SOL often scores 45–49 on dips — must pass floor=37 in fear market."""
        self.assertFalse(49 < sb.score_floor())

    def test_30_ada_score_50_allowed_in_fear(self):
        self.assertFalse(50 < sb.score_floor())

    def test_31_atom_score_45_allowed_in_fear(self):
        """ATOM at score=45 (valid dip) passes in fear market."""
        self.assertFalse(45 < sb.score_floor())

    def test_32_near_score_55_allowed_in_fear(self):
        """NEAR dip at score=55 easily passes."""
        self.assertFalse(55 < sb.score_floor())

    def test_33_render_score_27_blocked_even_in_fear(self):
        """RENDER at score=27 is blocked even in extreme fear (floor=33)."""
        _set_fg(10, "Extreme Fear")
        self.assertTrue(27 < sb.score_floor())


if __name__ == "__main__":
    unittest.main(verbosity=2)
