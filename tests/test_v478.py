"""
tests/test_v478.py — SimpleBot v4.7.8 tests
Proposal 1: Per-token score floors (TOKEN_SCORE_FLOOR + token_score_floor).
Tokens like ADA/XRP/LINK score structurally lower in Greed; give them
token-specific floors instead of the global Greed floor of 52.
"""
import unittest

# ---------------------------------------------------------------------------
# Stubs — mirror simplebot.py logic without importing the full bot
# ---------------------------------------------------------------------------

def score_floor_stub(fg_value):
    """Mirror of score_floor() keyed on a given F&G value."""
    if fg_value <= 24: return 33   # Extreme Fear
    if fg_value <= 35: return 37   # Fear
    if fg_value <= 59: return 45   # Neutral
    if fg_value <= 79: return 52   # Greed
    return 58                      # Extreme Greed


TOKEN_SCORE_FLOOR = {
    "ADA":    43,
    "SOL":    43,
    "LINK":   42,
    "XLM":    42,
    "HBAR":   42,
    "XRP":    40,
    "DOGE":   40,
    "RENDER": 40,
}


def token_score_floor_stub(sym, fg_value):
    """Mirror of token_score_floor(sym) with an injected F&G value."""
    return min(score_floor_stub(fg_value), TOKEN_SCORE_FLOOR.get(sym, 9999))


def would_buy(sym, score, fg_value):
    """Returns True if the score clears the per-token floor."""
    return score >= token_score_floor_stub(sym, fg_value)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestPerTokenScoreFloor(unittest.TestCase):

    # ── Greed regime (F&G=65, global floor=52) ───────────────────────────

    def test_ada_score_50_passes_in_greed(self):
        """ADA score=50 in Greed: per-token floor=43, should be allowed to buy."""
        self.assertTrue(would_buy("ADA", 50, fg_value=65),
            "ADA score=50 must clear per-token floor=43 in Greed")

    def test_xrp_score_41_passes_in_greed(self):
        """XRP score=41 in Greed: per-token floor=40, should be allowed."""
        self.assertTrue(would_buy("XRP", 41, fg_value=65),
            "XRP score=41 must clear per-token floor=40 in Greed")

    def test_link_score_42_passes_in_greed(self):
        """LINK score=42 in Greed: per-token floor=42, exactly at floor — should pass."""
        self.assertTrue(would_buy("LINK", 42, fg_value=65),
            "LINK score=42 at exact floor=42 must be allowed")

    def test_ada_score_42_blocked_even_with_token_floor(self):
        """ADA score=42 in Greed: below its own token floor of 43 — must be blocked."""
        self.assertFalse(would_buy("ADA", 42, fg_value=65),
            "ADA score=42 is below per-token floor=43 — must be blocked")

    def test_xrp_score_39_blocked(self):
        """XRP score=39 in Greed: below per-token floor=40 — must be blocked."""
        self.assertFalse(would_buy("XRP", 39, fg_value=65),
            "XRP score=39 is below per-token floor=40 — must be blocked")

    # ── Per-token floor never TIGHTENS the global floor ──────────────────

    def test_token_floor_cannot_exceed_global_floor(self):
        """
        TOKEN_SCORE_FLOOR values (40–43) are always below the Greed global floor (52).
        token_score_floor must return min(global, token) = token value in Greed.
        """
        for sym, tok_floor in TOKEN_SCORE_FLOOR.items():
            result = token_score_floor_stub(sym, fg_value=65)
            self.assertEqual(result, tok_floor,
                f"{sym}: expected token floor={tok_floor}, got {result}")

    def test_unknown_token_uses_global_floor(self):
        """BTC is not in TOKEN_SCORE_FLOOR — must use global floor unchanged."""
        global_floor = score_floor_stub(65)   # 52 in Greed
        result = token_score_floor_stub("BTC", fg_value=65)
        self.assertEqual(result, global_floor,
            f"BTC (unknown token) must use global floor={global_floor}")

    # ── Fear regime — per-token floors should not interfere ──────────────

    def test_fear_regime_global_floor_wins(self):
        """
        In Fear (F&G=30, global floor=37): token floors (40–43) are HIGHER than global.
        min(37, 43) = 37, so global floor wins — ADA can buy at score=38.
        Note: Fear = F&G 25–35. F&G=40 is Neutral (floor=45), not Fear.
        """
        floor = token_score_floor_stub("ADA", fg_value=30)
        self.assertEqual(floor, 37,
            "In Fear regime (F&G=30), global floor=37 must win over ADA token floor=43")
        self.assertTrue(would_buy("ADA", 38, fg_value=30),
            "ADA score=38 must be allowed in Fear regime (global floor=37)")

    def test_neutral_regime_token_floor_relaxes(self):
        """
        In Neutral (F&G=50, global floor=45): XRP token floor=40 < 45.
        min(45, 40) = 40 — token floor wins, so XRP can buy at score=41 in Neutral.
        This is intended: tokens that score structurally low also benefit in Neutral.
        """
        floor = token_score_floor_stub("XRP", fg_value=50)
        self.assertEqual(floor, 40,
            "In Neutral regime, XRP token floor=40 relaxes global floor=45")
        self.assertTrue(would_buy("XRP", 41, fg_value=50),
            "XRP score=41 must be allowed in Neutral with per-token floor=40")

    # ── Extreme Greed — per-token floors still relax ─────────────────────

    def test_extreme_greed_token_floor_relaxes(self):
        """
        Extreme Greed (F&G=85, global floor=58): RENDER token floor=40.
        min(58, 40) = 40 — so RENDER can buy at score=45 in Extreme Greed.
        """
        floor = token_score_floor_stub("RENDER", fg_value=85)
        self.assertEqual(floor, 40,
            "RENDER per-token floor=40 must relax Extreme Greed global floor=58")
        self.assertTrue(would_buy("RENDER", 45, fg_value=85),
            "RENDER score=45 must be allowed in Extreme Greed with token floor=40")

    # ── Aug 21 real-world case ────────────────────────────────────────────

    def test_aug21_ada_scenario(self):
        """
        Aug 21: F&G=72 (Greed), ADA score=50, global floor=52 → BLOCKED.
        With v4.7.8: ADA token floor=43, score=50 → ALLOWED.
        ADA gained +6.3% that day — this was the missed opportunity.
        """
        fg = 72
        ada_score = 50

        # Old behaviour: global floor blocked it
        global_floor = score_floor_stub(fg)   # 52
        self.assertFalse(ada_score >= global_floor,
            "Control: ADA score=50 must be blocked by old global floor=52")

        # New behaviour: per-token floor allows it
        self.assertTrue(would_buy("ADA", ada_score, fg_value=fg),
            "ADA score=50 must pass per-token floor=43 in Greed — the Aug-21 buy was missed")


if __name__ == "__main__":
    unittest.main(verbosity=2)
