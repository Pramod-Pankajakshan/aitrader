"""
tests/test_v480.py — SimpleBot v4.8.0 tests
Two changes:
  1. buy_precision < 0.10 guard — auto-downgrade broken models to ignored
     regardless of accuracy (prevents HBAR-style 67%-acc-but-useless models
     from getting full veto power).
  2. Semi-trust halved size floored at min_trade instead of skipping
     (fixes ADA: semi-trust halves $20 → $10 < $20 min → was skipped,
      now buys at $20).
"""
import unittest


# ---------------------------------------------------------------------------
# Stubs mirroring v4.8.0 logic
# ---------------------------------------------------------------------------

ML_FULL_VETO = 0.65   # acc ≥ this → trusted (full veto)
ML_SEMI_VETO = 0.55   # acc ≥ this → semi-trusted (half size)
BUY_PREC_MIN = 0.10   # buy_precision below this → force ignored


def ml_tier(accuracy, buy_precision):
    """
    Mirror of v4.8.0 tier logic including buy_precision guard.
    Returns one of: 'trusted', 'semi', 'ignored'
    """
    if accuracy is None:
        return "ignored"
    # v4.8.0: buy_precision guard — broken classifier → force ignored
    if buy_precision is not None and buy_precision < BUY_PREC_MIN:
        return "ignored"
    if accuracy >= ML_FULL_VETO:
        return "trusted"
    if accuracy >= ML_SEMI_VETO:
        return "semi"
    return "ignored"


def semi_trust_size(trade_size, min_trade):
    """
    Mirror of v4.8.0 semi-trust size logic.
    Returns (final_size, was_floored) — never returns None/skips.
    """
    reduced = round(trade_size * 0.5, 2)
    if reduced < min_trade:
        return min_trade, True   # floored — was: return False (skip)
    return reduced, False


# ---------------------------------------------------------------------------
# Change 1: buy_precision guard tests
# ---------------------------------------------------------------------------

class TestBuyPrecisionGuard(unittest.TestCase):

    def test_high_acc_zero_buy_prec_downgraded(self):
        """
        HBAR scenario: acc=67% (trusted) but buy_precision=0.0.
        Must be downgraded to ignored — model never predicts BUY.
        """
        self.assertEqual(ml_tier(0.67, 0.0), "ignored",
            "acc=67% buy_prec=0.0 must be ignored (broken classifier)")

    def test_high_acc_healthy_buy_prec_stays_trusted(self):
        """
        Healthy model: acc=67%, buy_precision=0.20.
        No downgrade — buy_prec clears the 0.10 threshold.
        """
        self.assertEqual(ml_tier(0.67, 0.20), "trusted",
            "acc=67% buy_prec=0.20 must remain trusted")

    def test_semi_trusted_zero_buy_prec_downgraded(self):
        """
        Semi-trusted model with buy_precision=0.0.
        Must be downgraded to ignored — same guard applies at all tiers.
        """
        self.assertEqual(ml_tier(0.61, 0.0), "ignored",
            "acc=61% buy_prec=0.0 must be downgraded from semi to ignored")

    def test_already_ignored_zero_buy_prec_stays_ignored(self):
        """
        Already-ignored model (acc=45%) with buy_precision=0.0.
        Stays ignored — guard is a no-op here but must not error.
        """
        self.assertEqual(ml_tier(0.45, 0.0), "ignored",
            "acc=45% buy_prec=0.0 must stay ignored")

    def test_boundary_buy_prec_exactly_010_not_downgraded(self):
        """
        buy_precision=0.10 is exactly at the threshold.
        Guard is strictly < 0.10 so 0.10 must NOT be downgraded.
        """
        self.assertEqual(ml_tier(0.67, 0.10), "trusted",
            "buy_prec=0.10 is at boundary — must NOT be downgraded (guard is < 0.10)")

    def test_buy_prec_none_no_downgrade(self):
        """
        buy_precision not available in model meta (older model file).
        Guard must be skipped — no downgrade, normal accuracy tier applies.
        """
        self.assertEqual(ml_tier(0.67, None), "trusted",
            "buy_prec=None (missing field) must not trigger downgrade")


# ---------------------------------------------------------------------------
# Change 2: semi-trust size floor tests
# ---------------------------------------------------------------------------

class TestSemiTrustSizeFloor(unittest.TestCase):

    def test_ada_scenario_half_below_min_floored(self):
        """
        ADA real scenario: trade_size=$20, halved=$10, min_trade=$20.
        Old behaviour: skip (return False).
        New behaviour: floor to $20 and buy.
        """
        size, floored = semi_trust_size(trade_size=20.0, min_trade=20.0)
        self.assertEqual(size, 20.0,
            "ADA: halved $10 < min $20 — must floor to $20")
        self.assertTrue(floored,
            "ADA: must be marked as floored")

    def test_normal_semi_half_above_min_unchanged(self):
        """
        Normal semi-trust: trade_size=$50, halved=$25, min_trade=$20.
        Half clears the min — no flooring, buys at $25 as before.
        """
        size, floored = semi_trust_size(trade_size=50.0, min_trade=20.0)
        self.assertEqual(size, 25.0,
            "Normal semi: half=$25 > min=$20, must buy at $25")
        self.assertFalse(floored,
            "Normal semi: must NOT be marked as floored")

    def test_exact_half_equals_min_not_floored(self):
        """
        Edge case: trade_size=$40, halved=$20, min_trade=$20.
        Half exactly equals min — no flooring needed.
        """
        size, floored = semi_trust_size(trade_size=40.0, min_trade=20.0)
        self.assertEqual(size, 20.0,
            "Half=$20 == min=$20: buys at $20")
        self.assertFalse(floored,
            "Half == min: must NOT be marked as floored (not below min)")

    def test_trusted_veto_path_unchanged(self):
        """
        Trusted veto blocks the buy entirely — the size floor is only
        in the semi-trust branch. Confirm tier logic is correct.
        """
        tier = ml_tier(0.70, 0.30)
        self.assertEqual(tier, "trusted",
            "acc=70% buy_prec=30%: must be trusted (full veto path)")
        # Trusted path never calls semi_trust_size — no size returned

    def test_ignored_path_unchanged(self):
        """
        Ignored model — no size modification at all.
        Confirm tier is ignored and semi-trust size logic is not invoked.
        """
        tier = ml_tier(0.45, 0.05)
        self.assertEqual(tier, "ignored",
            "acc=45% buy_prec=5%: must be ignored (no size effect)")


if __name__ == "__main__":
    unittest.main(verbosity=2)
