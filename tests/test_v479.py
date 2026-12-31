"""
tests/test_v479.py — SimpleBot v4.7.9 tests
Proposal 3 v1: RSI gate raised from 65 → 72 in Greed (F&G ≥ 60).
Fear/Neutral regime keeps the original RSI > 65 hard block.
"""
import unittest


# ---------------------------------------------------------------------------
# Stubs
# ---------------------------------------------------------------------------

def rsi_gate_stub(fg_value):
    """Mirror of v4.7.9 logic: returns the RSI threshold for a given F&G."""
    return 72 if fg_value >= 60 else 65


def would_pass_rsi_gate(rsi, fg_value):
    """True if RSI clears the gate (buy not blocked)."""
    return rsi <= rsi_gate_stub(fg_value)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestRSIGateProposal3(unittest.TestCase):

    # ── Greed regime (F&G ≥ 60) — gate = 72 ─────────────────────────────

    def test_rsi_66_allowed_in_greed(self):
        """RSI=66 in Greed: old gate blocked this, new gate (72) allows it."""
        self.assertTrue(would_pass_rsi_gate(66, fg_value=65),
            "RSI=66 must pass the Greed gate (72)")

    def test_rsi_70_allowed_in_greed(self):
        """RSI=70 in Greed: trending momentum token, should be allowed."""
        self.assertTrue(would_pass_rsi_gate(70, fg_value=72),
            "RSI=70 must pass in Greed (gate=72)")

    def test_rsi_72_allowed_at_exact_boundary_in_greed(self):
        """RSI=72 exactly at gate — should pass (gate is strictly >72)."""
        self.assertTrue(would_pass_rsi_gate(72, fg_value=65),
            "RSI=72 exactly at Greed gate must pass (block is RSI > 72)")

    def test_rsi_73_blocked_in_greed(self):
        """RSI=73 in Greed: above the raised gate, still blocked."""
        self.assertFalse(would_pass_rsi_gate(73, fg_value=65),
            "RSI=73 must be blocked even in Greed (above gate=72)")

    def test_rsi_80_blocked_in_greed(self):
        """RSI=80 in Greed: genuinely overbought, must be blocked."""
        self.assertFalse(would_pass_rsi_gate(80, fg_value=75),
            "RSI=80 must be blocked in Greed")

    # ── Fear/Neutral regime — gate unchanged at 65 ───────────────────────

    def test_rsi_66_blocked_in_fear(self):
        """RSI=66 in Fear (F&G=30): old gate still applies, must be blocked."""
        self.assertFalse(would_pass_rsi_gate(66, fg_value=30),
            "RSI=66 must still be blocked in Fear (gate=65)")

    def test_rsi_66_blocked_in_neutral(self):
        """RSI=66 in Neutral (F&G=50): gate unchanged at 65, must be blocked."""
        self.assertFalse(would_pass_rsi_gate(66, fg_value=50),
            "RSI=66 must still be blocked in Neutral (gate=65)")

    def test_rsi_64_allowed_in_fear(self):
        """RSI=64 in Fear: below the 65 gate, should be allowed."""
        self.assertTrue(would_pass_rsi_gate(64, fg_value=30),
            "RSI=64 must pass in Fear (gate=65)")

    def test_rsi_65_allowed_at_exact_boundary_in_fear(self):
        """RSI=65 exactly at Fear gate — should pass (block is strictly >65)."""
        self.assertTrue(would_pass_rsi_gate(65, fg_value=30),
            "RSI=65 at exact Fear gate must pass")

    # ── Boundary: F&G=59 (Neutral) vs F&G=60 (Greed) ────────────────────

    def test_fg_59_uses_standard_gate(self):
        """F&G=59 is Neutral — gate must be 65, not 72."""
        self.assertEqual(rsi_gate_stub(59), 65,
            "F&G=59 is Neutral, gate must be 65")

    def test_fg_60_uses_greed_gate(self):
        """F&G=60 is the first Greed tick — gate must flip to 72."""
        self.assertEqual(rsi_gate_stub(60), 72,
            "F&G=60 is Greed, gate must be 72")

    def test_rsi_68_blocked_at_fg59_allowed_at_fg60(self):
        """
        RSI=68 straddles the regime boundary:
        - F&G=59 (Neutral) → gate=65 → blocked
        - F&G=60 (Greed)   → gate=72 → allowed
        """
        self.assertFalse(would_pass_rsi_gate(68, fg_value=59),
            "RSI=68 must be blocked at F&G=59 (Neutral gate=65)")
        self.assertTrue(would_pass_rsi_gate(68, fg_value=60),
            "RSI=68 must be allowed at F&G=60 (Greed gate=72)")

    # ── Extreme Greed ─────────────────────────────────────────────────────

    def test_extreme_greed_also_uses_72_gate(self):
        """Extreme Greed (F&G=85) also gets gate=72, same as regular Greed."""
        self.assertEqual(rsi_gate_stub(85), 72,
            "Extreme Greed must also use gate=72")
        self.assertTrue(would_pass_rsi_gate(70, fg_value=85),
            "RSI=70 must pass in Extreme Greed")


if __name__ == "__main__":
    unittest.main(verbosity=2)
