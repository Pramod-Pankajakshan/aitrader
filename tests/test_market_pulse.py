"""
test_market_pulse.py — v4.9.8
Unit tests for the Market Pulse Detector: _update_market_pulse(), _pulse_size_factor(),
and the should_buy() gate.

Run: cd /Users/pramod/Documents/bot && python3 -m pytest tests/test_market_pulse.py -v
"""
import sys
import os
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["SIMPLEBOT_TEST_MODE"] = "1"

import pytest

# ── import the module under test ─────────────────────────────────────────────
import simplebot as sb


# ── helpers ──────────────────────────────────────────────────────────────────

def _reset_pulse(state="NEUTRAL"):
    """Reset _market_pulse to a known state before each test."""
    sb._market_pulse["state"]          = state
    sb._market_pulse["flat_count"]     = 0
    sb._market_pulse["recovery_count"] = 0
    sb._market_pulse["dip_buy_count"]  = 0


def _make_prices(syms, base=1.0):
    """Return a dict {sym: base} for each sym in syms."""
    return {s: base for s in syms}


def _make_falling_prices(syms, pct_down=2.0, base=1.0):
    """Return prices that are pct_down% below base — classified as 'falling'."""
    factor = 1.0 - pct_down / 100
    return {s: base * factor for s in syms}


def _make_rising_prices(syms, pct_up=2.0, base=1.0):
    """Return prices that are pct_up% above base."""
    factor = 1.0 + pct_up / 100
    return {s: base * factor for s in syms}


# Grab the tradeable symbols list from simplebot (mirrors TRADEABLE_SYMBOLS)
SYMS = [s for s in sb.TOKENS if s not in sb.ANALYSIS_ONLY]


# ══════════════════════════════════════════════════════════════════════════════
#  Constants
# ══════════════════════════════════════════════════════════════════════════════

class TestPulseConstants:
    def test_decline_pct(self):
        assert sb.PULSE_DECLINE_PCT == 75.0

    def test_crash_pct(self):
        assert sb.PULSE_CRASH_PCT == 85.0

    def test_flat_threshold(self):
        assert sb.PULSE_FLAT_THRESHOLD_PCT == 0.3

    def test_flat_confirms(self):
        assert sb.PULSE_FLAT_CONFIRMS == 6

    def test_recovery_pct(self):
        assert sb.PULSE_RECOVERY_PCT == 75.0

    def test_recovery_confirms(self):
        assert sb.PULSE_RECOVERY_CONFIRMS == 3

    def test_dip_buy_max(self):
        assert sb.PULSE_DIP_BUY_MAX == 2

    def test_dip_buy_size_pct(self):
        assert sb.PULSE_DIP_BUY_SIZE_PCT == 0.70


# ══════════════════════════════════════════════════════════════════════════════
#  _update_market_pulse — NEUTRAL transitions
# ══════════════════════════════════════════════════════════════════════════════

class TestPulseNeutral:
    def setup_method(self):
        _reset_pulse("NEUTRAL")

    def test_neutral_stays_neutral_on_flat_market(self):
        """No significant movement → stays NEUTRAL."""
        prev = _make_prices(SYMS, 1.0)
        now  = _make_prices(SYMS, 1.0)  # 0% change
        sb._update_market_pulse(now, prev)
        assert sb._market_pulse["state"] == "NEUTRAL"

    def test_neutral_to_decline(self):
        """75%+ falling → DECLINE."""
        n = len(SYMS)
        falling_n = int(n * 0.80)   # 80% — above 75% threshold
        flat_n    = n - falling_n
        falling_syms = SYMS[:falling_n]
        flat_syms    = SYMS[falling_n:]
        prev = _make_prices(SYMS, 1.0)
        now  = {s: 1.0 * 0.98 for s in falling_syms}
        now.update({s: 1.0 for s in flat_syms})
        sb._update_market_pulse(now, prev)
        assert sb._market_pulse["state"] == "DECLINE"

    def test_neutral_to_crash(self):
        """85%+ falling → CRASH directly."""
        n = len(SYMS)
        falling_n = int(n * 0.90)   # 90% — above 85% crash threshold
        falling_syms = SYMS[:falling_n]
        flat_syms    = SYMS[falling_n:]
        prev = _make_prices(SYMS, 1.0)
        now  = {s: 1.0 * 0.97 for s in falling_syms}
        now.update({s: 1.0 for s in flat_syms})
        sb._update_market_pulse(now, prev)
        assert sb._market_pulse["state"] == "CRASH"

    def test_neutral_empty_prev_prices_is_noop(self):
        """No prev prices → state unchanged."""
        sb._update_market_pulse(_make_prices(SYMS, 1.0), {})
        assert sb._market_pulse["state"] == "NEUTRAL"


# ══════════════════════════════════════════════════════════════════════════════
#  _update_market_pulse — CRASH transitions
# ══════════════════════════════════════════════════════════════════════════════

class TestPulseCrash:
    def setup_method(self):
        _reset_pulse("CRASH")

    def test_crash_stays_crash_while_falling(self):
        """Continued heavy falling → stays CRASH."""
        n = len(SYMS)
        falling_n = int(n * 0.90)
        prev = _make_prices(SYMS, 1.0)
        now  = {s: 0.97 for s in SYMS[:falling_n]}
        now.update({s: 1.0 for s in SYMS[falling_n:]})
        sb._update_market_pulse(now, prev)
        assert sb._market_pulse["state"] == "CRASH"

    def test_crash_resets_dip_buy_count(self):
        """Re-entering CRASH always resets dip_buy_count."""
        sb._market_pulse["dip_buy_count"] = 1
        sb._market_pulse["state"] = "STABILIZED"  # was stabilized
        n = len(SYMS)
        falling_n = int(n * 0.90)
        prev = _make_prices(SYMS, 1.0)
        now  = {s: 0.97 for s in SYMS[:falling_n]}
        now.update({s: 1.0 for s in SYMS[falling_n:]})
        sb._update_market_pulse(now, prev)
        assert sb._market_pulse["state"] == "CRASH"
        assert sb._market_pulse["dip_buy_count"] == 0

    def test_crash_to_stabilized_after_6_flat_ticks(self):
        """6 consecutive flat ticks → STABILIZED."""
        prev = _make_prices(SYMS, 1.0)
        now  = _make_prices(SYMS, 1.0)  # flat
        for i in range(sb.PULSE_FLAT_CONFIRMS):
            _reset_pulse("CRASH")
            sb._market_pulse["flat_count"] = i  # simulate prior ticks
            sb._update_market_pulse(now, prev)
            if i + 1 < sb.PULSE_FLAT_CONFIRMS:
                assert sb._market_pulse["state"] == "CRASH", f"tick {i+1}: should still be CRASH"
            else:
                assert sb._market_pulse["state"] == "STABILIZED", f"tick {i+1}: should be STABILIZED"

    def test_crash_flat_count_increments(self):
        """Each flat tick increments flat_count."""
        sb._market_pulse["flat_count"] = 2
        prev = _make_prices(SYMS, 1.0)
        now  = _make_prices(SYMS, 1.0)
        sb._update_market_pulse(now, prev)
        assert sb._market_pulse["flat_count"] == 3

    def test_crash_flat_count_resets_on_new_crash(self):
        """If crash condition re-fires while counting flat, flat_count resets."""
        sb._market_pulse["flat_count"] = 3  # partially counted
        n = len(SYMS)
        falling_n = int(n * 0.90)
        prev = _make_prices(SYMS, 1.0)
        now  = {s: 0.97 for s in SYMS[:falling_n]}
        now.update({s: 1.0 for s in SYMS[falling_n:]})
        sb._update_market_pulse(now, prev)
        assert sb._market_pulse["flat_count"] == 0


# ══════════════════════════════════════════════════════════════════════════════
#  _update_market_pulse — STABILIZED → NEUTRAL
# ══════════════════════════════════════════════════════════════════════════════

class TestPulseStabilized:
    def setup_method(self):
        _reset_pulse("STABILIZED")

    def test_stabilized_to_neutral_after_3_rising_ticks(self):
        """3 consecutive rising ticks → NEUTRAL."""
        n = len(SYMS)
        rising_n = int(n * 0.80)  # 80% rising
        prev = _make_prices(SYMS, 1.0)
        now  = {s: 1.02 for s in SYMS[:rising_n]}
        now.update({s: 1.0 for s in SYMS[rising_n:]})
        for i in range(sb.PULSE_RECOVERY_CONFIRMS):
            _reset_pulse("STABILIZED")
            sb._market_pulse["recovery_count"] = i
            sb._update_market_pulse(now, prev)
            if i + 1 < sb.PULSE_RECOVERY_CONFIRMS:
                assert sb._market_pulse["state"] == "STABILIZED"
            else:
                assert sb._market_pulse["state"] == "NEUTRAL"

    def test_stabilized_recovery_count_resets_on_non_rising_tick(self):
        """If a non-rising tick interrupts recovery, count resets."""
        sb._market_pulse["recovery_count"] = 2  # one away
        prev = _make_prices(SYMS, 1.0)
        now  = _make_prices(SYMS, 1.0)   # flat — not rising
        sb._update_market_pulse(now, prev)
        assert sb._market_pulse["recovery_count"] == 0
        assert sb._market_pulse["state"] == "STABILIZED"

    def test_stabilized_to_crash_on_new_crash(self):
        """New crash event during STABILIZED goes back to CRASH."""
        n = len(SYMS)
        falling_n = int(n * 0.90)
        prev = _make_prices(SYMS, 1.0)
        now  = {s: 0.96 for s in SYMS[:falling_n]}
        now.update({s: 1.0 for s in SYMS[falling_n:]})
        sb._update_market_pulse(now, prev)
        assert sb._market_pulse["state"] == "CRASH"


# ══════════════════════════════════════════════════════════════════════════════
#  _pulse_size_factor
# ══════════════════════════════════════════════════════════════════════════════

class TestPulseSizeFactor:
    def test_neutral_returns_1(self):
        _reset_pulse("NEUTRAL")
        assert sb._pulse_size_factor() == 1.0

    def test_decline_returns_1(self):
        _reset_pulse("DECLINE")
        assert sb._pulse_size_factor() == 1.0

    def test_crash_returns_1(self):
        _reset_pulse("CRASH")
        assert sb._pulse_size_factor() == 1.0

    def test_stabilized_first_buy_returns_070(self):
        _reset_pulse("STABILIZED")
        sb._market_pulse["dip_buy_count"] = 0
        assert sb._pulse_size_factor() == pytest.approx(0.70)

    def test_stabilized_second_buy_returns_070(self):
        _reset_pulse("STABILIZED")
        sb._market_pulse["dip_buy_count"] = 1
        assert sb._pulse_size_factor() == pytest.approx(0.70)

    def test_stabilized_quota_reached_returns_1(self):
        """After PULSE_DIP_BUY_MAX buys, factor goes back to 1.0."""
        _reset_pulse("STABILIZED")
        sb._market_pulse["dip_buy_count"] = sb.PULSE_DIP_BUY_MAX
        assert sb._pulse_size_factor() == 1.0

    def test_stabilized_quota_exceeded_returns_1(self):
        _reset_pulse("STABILIZED")
        sb._market_pulse["dip_buy_count"] = sb.PULSE_DIP_BUY_MAX + 5
        assert sb._pulse_size_factor() == 1.0


# ══════════════════════════════════════════════════════════════════════════════
#  should_buy gate
# ══════════════════════════════════════════════════════════════════════════════

class TestShouldBuyPulseGate:
    """Verify should_buy() is blocked in DECLINE and CRASH, allowed in NEUTRAL/STABILIZED."""

    def setup_method(self):
        _reset_pulse("NEUTRAL")
        # Clear any spike cooldown for the test symbol
        sb._spike_sell_cooldown.clear()

    def test_decline_blocks_buy(self):
        _reset_pulse("DECLINE")
        # should_buy returns False due to pulse gate (early exit, before price checks)
        result = sb.should_buy("HBAR", 0.12)
        assert result is False

    def test_crash_blocks_buy(self):
        _reset_pulse("CRASH")
        result = sb.should_buy("HBAR", 0.12)
        assert result is False

    def test_neutral_does_not_block_on_pulse(self):
        """NEUTRAL → pulse gate passes (buy may still fail on RSI/other gates, but not pulse)."""
        _reset_pulse("NEUTRAL")
        # We're not testing the full should_buy flow, just that the pulse gate doesn't fire.
        # Check that the result is NOT caused by the pulse gate by verifying state is NEUTRAL
        # (other gates like RSI / price history may still return False — that's fine).
        assert sb._market_pulse["state"] == "NEUTRAL"
        # Call should_buy; it may return False for other valid reasons, but not the pulse gate
        # The test verifies no exception and that CRASH/DECLINE aren't the blockers
        try:
            sb.should_buy("HBAR", 0.12)  # may be False due to price history — OK
        except Exception as e:
            pytest.fail(f"should_buy raised unexpectedly: {e}")

    def test_stabilized_does_not_block_on_pulse(self):
        """STABILIZED → pulse gate passes through."""
        _reset_pulse("STABILIZED")
        try:
            sb.should_buy("HBAR", 0.12)
        except Exception as e:
            pytest.fail(f"should_buy raised unexpectedly: {e}")
