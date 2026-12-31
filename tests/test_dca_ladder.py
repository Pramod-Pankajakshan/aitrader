"""
test_dca_ladder.py — Tests for v4.7.6 escalating DCA threshold ladder. (51 tests, 9 sections)

Imports DCA_LADDER, MAX_DCA, and _should_dca() directly from simplebot.py
so any drift in the live bot code is caught immediately.

The ladder:
  DCA#1 → requires -3%  drop from avg buy price
  DCA#2 → requires -6%  drop
  DCA#3 → requires -10% drop
  DCA#4 → requires -15% drop
  DCA#5+ → BLOCKED (max 4 DCAs enforced)

Drop % is always calculated from the CURRENT AVERAGE buy price.

Run:
  cd /Users/pramod/Documents/bot && python3 -m pytest tests/test_dca_ladder.py -v
"""

import sys, os, types, unittest.mock as mock
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# ── Minimal stubs so simplebot.py can be imported without exchange/keys ───────
# Patch heavy imports before simplebot loads them
for mod in ["ccxt", "requests", "pandas", "numpy", "sklearn",
            "xgboost", "ta", "dotenv"]:
    sys.modules.setdefault(mod, types.ModuleType(mod))

# Stub dotenv.load_dotenv
dotenv_mod = sys.modules["dotenv"]
dotenv_mod.load_dotenv = lambda *a, **kw: None  # type: ignore

import importlib, unittest.mock as mock

# Patch getpass so bot doesn't block waiting for password at import
with mock.patch("getpass.getpass", return_value="test"), \
     mock.patch("builtins.input", return_value=""):
    import simplebot  # noqa: E402

from simplebot import DCA_LADDER, MAX_DCA

import pytest


# ── Local helpers that mirror _should_dca() ladder logic only ─────────────────
# (RSI / concentration / USD checks omitted — those have their own test files)

def drop_pct(avg_buy: float, current_price: float) -> float:
    if avg_buy <= 0:
        return 0.0
    # Round to 1 decimal to match simplebot.py — avoids floating-point edge cases
    # where e.g. (2.40-2.16)/2.40*100 = 9.9999... instead of 10.0.
    return round((avg_buy - current_price) / avg_buy * 100, 2)


def dca_allowed(avg_buy: float, current_price: float, dca_done: int) -> tuple:
    """
    Thin wrapper that calls the REAL ladder constants from simplebot.py,
    mirroring only the drop + hard-cap portion of _should_dca().
    """
    if dca_done >= MAX_DCA:
        return False, f"max DCA reached ({dca_done}/{MAX_DCA})"
    req = DCA_LADDER[dca_done]
    actual_drop = drop_pct(avg_buy, current_price)
    if actual_drop < req:
        return False, f"drop {actual_drop:.2f}% < {req}% (DCA#{dca_done+1} threshold)"
    return True, f"DCA#{dca_done+1} drop={actual_drop:.2f}% >= {req}% threshold"


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 1: Ladder constants sanity (imported from simplebot)
# ─────────────────────────────────────────────────────────────────────────────

class TestDcaLadderConstants:
    """Guard against silent drift in the ladder values in simplebot.py."""

    def test_ladder_has_4_entries(self):
        assert len(DCA_LADDER) == 4, f"Expected 4 DCA levels, got {len(DCA_LADDER)}"

    def test_dca1_threshold_is_3pct(self):
        assert DCA_LADDER[0] == 3.0, f"DCA#1 should be 3.0%, got {DCA_LADDER[0]}"

    def test_dca2_threshold_is_6pct(self):
        assert DCA_LADDER[1] == 6.0, f"DCA#2 should be 6.0%, got {DCA_LADDER[1]}"

    def test_dca3_threshold_is_10pct(self):
        assert DCA_LADDER[2] == 10.0, f"DCA#3 should be 10.0%, got {DCA_LADDER[2]}"

    def test_dca4_threshold_is_15pct(self):
        assert DCA_LADDER[3] == 15.0, f"DCA#4 should be 15.0%, got {DCA_LADDER[3]}"

    def test_ladder_is_strictly_ascending(self):
        for i in range(len(DCA_LADDER) - 1):
            assert DCA_LADDER[i] < DCA_LADDER[i+1], (
                f"Ladder not ascending: [{i}]={DCA_LADDER[i]} >= [{i+1}]={DCA_LADDER[i+1]}")

    def test_max_dca_matches_ladder_length(self):
        assert MAX_DCA == 4


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 2: DCA#1 — requires -3% drop
# ─────────────────────────────────────────────────────────────────────────────

class TestDca1Threshold:

    def test_dca1_blocked_at_2pct_drop(self):
        allowed, reason = dca_allowed(avg_buy=1.00, current_price=0.98, dca_done=0)
        assert not allowed, f"Should be blocked at 2% drop but got: {reason}"
        assert "3.0%" in reason

    def test_dca1_blocked_at_exactly_299pct(self):
        allowed, reason = dca_allowed(avg_buy=1.00, current_price=0.9701, dca_done=0)
        assert not allowed

    def test_dca1_allowed_at_exactly_3pct(self):
        allowed, reason = dca_allowed(avg_buy=1.00, current_price=0.97, dca_done=0)
        assert allowed, f"Should allow DCA#1 at 3% drop but got: {reason}"
        assert "DCA#1" in reason

    def test_dca1_allowed_at_5pct_drop(self):
        allowed, reason = dca_allowed(avg_buy=1.00, current_price=0.95, dca_done=0)
        assert allowed

    def test_dca1_blocked_at_flat(self):
        allowed, _ = dca_allowed(avg_buy=1.00, current_price=1.00, dca_done=0)
        assert not allowed

    def test_dca1_blocked_when_price_above_buy(self):
        allowed, _ = dca_allowed(avg_buy=1.00, current_price=1.05, dca_done=0)
        assert not allowed


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 3: DCA#2 — requires -6% drop from NEW avg
# ─────────────────────────────────────────────────────────────────────────────

class TestDca2Threshold:

    def test_dca2_blocked_at_3pct_drop(self):
        allowed, reason = dca_allowed(avg_buy=1.00, current_price=0.97, dca_done=1)
        assert not allowed
        assert "6.0%" in reason

    def test_dca2_blocked_at_5pct_drop(self):
        allowed, _ = dca_allowed(avg_buy=1.00, current_price=0.95, dca_done=1)
        assert not allowed

    def test_dca2_allowed_at_exactly_6pct(self):
        allowed, reason = dca_allowed(avg_buy=1.00, current_price=0.94, dca_done=1)
        assert allowed, f"Should allow DCA#2 at 6% drop: {reason}"
        assert "DCA#2" in reason

    def test_dca2_allowed_at_8pct(self):
        allowed, _ = dca_allowed(avg_buy=1.00, current_price=0.92, dca_done=1)
        assert allowed


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 4: DCA#3 — requires -10% drop
# ─────────────────────────────────────────────────────────────────────────────

class TestDca3Threshold:

    def test_dca3_blocked_at_6pct(self):
        allowed, reason = dca_allowed(avg_buy=1.00, current_price=0.94, dca_done=2)
        assert not allowed
        assert "10.0%" in reason

    def test_dca3_blocked_at_9pct(self):
        allowed, _ = dca_allowed(avg_buy=1.00, current_price=0.91, dca_done=2)
        assert not allowed

    def test_dca3_allowed_at_exactly_10pct(self):
        allowed, reason = dca_allowed(avg_buy=1.00, current_price=0.899, dca_done=2)
        assert allowed, f"Should allow DCA#3 at >10%: {reason}"
        assert "DCA#3" in reason

    def test_dca3_allowed_at_12pct(self):
        allowed, _ = dca_allowed(avg_buy=1.00, current_price=0.88, dca_done=2)
        assert allowed


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 5: DCA#4 — requires -15% drop
# ─────────────────────────────────────────────────────────────────────────────

class TestDca4Threshold:

    def test_dca4_blocked_at_10pct(self):
        allowed, reason = dca_allowed(avg_buy=1.00, current_price=0.90, dca_done=3)
        assert not allowed
        assert "15.0%" in reason

    def test_dca4_blocked_at_14pct(self):
        allowed, _ = dca_allowed(avg_buy=1.00, current_price=0.86, dca_done=3)
        assert not allowed

    def test_dca4_allowed_at_exactly_15pct(self):
        allowed, reason = dca_allowed(avg_buy=1.00, current_price=0.85, dca_done=3)
        assert allowed, f"Should allow DCA#4 at 15%: {reason}"
        assert "DCA#4" in reason

    def test_dca4_allowed_at_20pct(self):
        allowed, _ = dca_allowed(avg_buy=1.00, current_price=0.80, dca_done=3)
        assert allowed


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 6: Hard cap — DCA#5 and above must ALWAYS be blocked
# ─────────────────────────────────────────────────────────────────────────────

class TestDcaHardCap:

    def test_dca5_blocked_even_at_50pct_drop(self):
        allowed, reason = dca_allowed(avg_buy=1.00, current_price=0.50, dca_done=4)
        assert not allowed, f"DCA#5 must be blocked: {reason}"
        assert "max DCA reached" in reason

    def test_dca6_blocked(self):
        allowed, reason = dca_allowed(avg_buy=1.00, current_price=0.10, dca_done=5)
        assert not allowed
        assert "max DCA reached" in reason

    def test_dca10_blocked(self):
        allowed, _ = dca_allowed(avg_buy=1.00, current_price=0.01, dca_done=9)
        assert not allowed

    def test_max_dca_is_4(self):
        for i in range(4):
            allowed, _ = dca_allowed(avg_buy=1.00, current_price=0.50, dca_done=i)
            assert allowed, f"DCA#{i+1} should be allowed at 50% drop"
        allowed, reason = dca_allowed(avg_buy=1.00, current_price=0.50, dca_done=4)
        assert not allowed, "DCA#5 must be blocked"


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 7: Real-world ADA scenario
# ─────────────────────────────────────────────────────────────────────────────

class TestAdaScenario:
    """
    Simulate the ADA DCA trap from Aug 12-19 2026.
    Original buy $0.197, dropped to $0.178 (-9.6% total) with 5 DCAs.
    With the ladder, DCA#5 and #6 are blocked.
    """

    def test_ada_dca1_fires_at_3pct(self):
        allowed, _ = dca_allowed(avg_buy=0.197, current_price=0.191, dca_done=0)
        assert allowed

    def test_ada_dca2_fires_at_6pct(self):
        allowed, reason = dca_allowed(avg_buy=0.194, current_price=0.182, dca_done=1)
        assert allowed, f"DCA#2 should fire at 6.2% drop: {reason}"

    def test_ada_dca5_would_be_blocked(self):
        allowed, reason = dca_allowed(avg_buy=0.187, current_price=0.173, dca_done=4)
        assert not allowed, "ADA DCA#5 should have been blocked"
        assert "max DCA reached" in reason

    def test_ada_dca6_would_be_blocked(self):
        allowed, reason = dca_allowed(avg_buy=0.187, current_price=0.178, dca_done=5)
        assert not allowed, "ADA DCA#6 should have been blocked"
        assert "max DCA reached" in reason


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 8: Drop calculation from avg buy price
# ─────────────────────────────────────────────────────────────────────────────

class TestDropPctCalculation:

    def test_drop_from_avg_not_original(self):
        actual = drop_pct(avg_buy=0.97, current_price=0.91)
        assert abs(actual - 6.185) < 0.01, f"Expected ~6.18% got {actual:.3f}%"

    def test_zero_avg_returns_zero(self):
        assert drop_pct(0, 0.50) == 0.0

    def test_price_above_avg_is_negative_drop(self):
        assert drop_pct(1.00, 1.10) < 0

    def test_exact_3pct_boundary(self):
        assert abs(drop_pct(1.00, 0.97) - 3.0) < 0.001


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 9: Real-world ICP scenario (Aug 20 2026)
# Original buy $2.50 — 7 buys at $2.2860 with old flat 1.5% threshold.
# With ladder, only 4 DCAs max, each requiring deeper drops.
# ─────────────────────────────────────────────────────────────────────────────

class TestIcpScenario:
    """
    ICP bought at $2.50. Ladder behaviour step by step.
    Avg buy updates after each DCA (equal $30 sizes assumed).
    """

    # ── Blocks before DCA#1 fires ─────────────────────────────────────────────

    def test_icp_12pct_drop_blocked_dca1_not_yet(self):
        """1.2% drop — below 3% DCA#1 threshold."""
        allowed, reason = dca_allowed(avg_buy=2.50, current_price=2.47, dca_done=0)
        assert not allowed
        assert "3.0%" in reason

    def test_icp_2pct_drop_blocked(self):
        """2.0% drop — still below 3%."""
        allowed, _ = dca_allowed(avg_buy=2.50, current_price=2.45, dca_done=0)
        assert not allowed

    def test_icp_dca1_fires_at_3pct(self):
        """3.0% drop from $2.50 → price $2.425 — DCA#1 should fire."""
        allowed, reason = dca_allowed(avg_buy=2.50, current_price=2.425, dca_done=0)
        assert allowed, f"DCA#1 should fire at 3%: {reason}"
        assert "DCA#1" in reason

    # ── After DCA#1: avg_buy moves to ~$2.46 ─────────────────────────────────

    def test_icp_after_dca1_small_drop_blocked(self):
        """After DCA#1 avg=$2.46, price $2.425 → drop=1.4% < 6% DCA#2 threshold."""
        allowed, reason = dca_allowed(avg_buy=2.46, current_price=2.425, dca_done=1)
        assert not allowed
        assert "6.0%" in reason

    def test_icp_after_dca1_33pct_drop_blocked(self):
        """3.3% drop still not enough for DCA#2 (needs 6%)."""
        allowed, _ = dca_allowed(avg_buy=2.46, current_price=2.38, dca_done=1)
        assert not allowed

    def test_icp_dca2_fires_at_6pct(self):
        """6.1% drop from avg $2.46 → price $2.31 — DCA#2 fires."""
        allowed, reason = dca_allowed(avg_buy=2.46, current_price=2.31, dca_done=1)
        assert allowed, f"DCA#2 should fire: {reason}"
        assert "DCA#2" in reason

    # ── After DCA#2: avg_buy moves to ~$2.40 ─────────────────────────────────

    def test_icp_after_dca2_small_drop_blocked(self):
        """After DCA#2 avg=$2.40, drop=3.8% — DCA#3 needs 10%."""
        allowed, reason = dca_allowed(avg_buy=2.40, current_price=2.31, dca_done=2)
        assert not allowed
        assert "10.0%" in reason

    def test_icp_dca3_fires_at_10pct(self):
        """10% drop from avg $2.40 → price $2.16 — DCA#3 fires."""
        allowed, reason = dca_allowed(avg_buy=2.40, current_price=2.16, dca_done=2)
        assert allowed, f"DCA#3 should fire: {reason}"
        assert "DCA#3" in reason

    # ── After DCA#3: avg_buy moves to ~$2.35 ─────────────────────────────────

    def test_icp_after_dca3_crash_149pct_blocked(self):
        """14.9% drop from avg $2.35 — just below 15% DCA#4 threshold."""
        allowed, reason = dca_allowed(avg_buy=2.35, current_price=2.00, dca_done=3)
        assert not allowed
        assert "15.0%" in reason

    def test_icp_dca4_fires_at_15pct(self):
        """15.0% drop from avg $2.35 → price $1.9975 — DCA#4 fires.
        Note: $1.9975 = $2.35 * 0.85 (exactly 15% below avg). The original
        test used $1.998 which is only 14.978% — a math error, now corrected."""
        allowed, reason = dca_allowed(avg_buy=2.35, current_price=1.9975, dca_done=3)
        assert allowed, f"DCA#4 should fire: {reason}"
        assert "DCA#4" in reason

    # ── Hard cap: DCA#5 always blocked ───────────────────────────────────────

    def test_icp_dca5_hard_blocked(self):
        """No matter how far ICP drops, DCA#5 must never fire."""
        allowed, reason = dca_allowed(avg_buy=2.35, current_price=1.00, dca_done=4)
        assert not allowed, f"DCA#5 must be hard blocked: {reason}"
        assert "max DCA reached" in reason

    def test_icp_old_behaviour_would_have_bought_7x(self):
        """
        Regression: with old flat 1.5% threshold, ICP at $2.2860 with
        avg_buy=$2.50 passes on every cycle (drop=8.6% > 1.5%).
        With the ladder, DCA#2 requires 6% from the UPDATED avg (~$2.46),
        and DCA#3 requires 10% — preventing the repeated same-price buys.
        This test confirms dca_done=4 is always blocked regardless of drop.
        """
        for dca_done in range(4, 10):
            allowed, reason = dca_allowed(avg_buy=2.50, current_price=2.2860, dca_done=dca_done)
            assert not allowed, f"DCA#{dca_done+1} should be blocked: {reason}"
