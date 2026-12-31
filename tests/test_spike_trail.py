"""
test_spike_trail.py — Tests for risk-scaled spike trailing stop + cooldown (v4.9.6)

Design:
  SPIKE_BASE_ACTIVATE_PCT = 5.0   (base, divided by risk_mult)
  SPIKE_TRAIL_PCT         = 1.0   (trail 1% below peak)
  SPIKE_COOLDOWN_BASE_MINS= 20    (divided by risk_mult)

  HIGH risk (1.5x): threshold=3.33%, cooldown=13.3min
  MED  risk (1.0x): threshold=5.00%, cooldown=20.0min
  LOW  risk (0.8x): threshold=6.25%, cooldown=25.0min

Tests:
  1. Constants exist with correct values
  2. _risk_mult() returns correct value for known tokens
  3. Spike trail fires when peak_gain >= threshold and price drops 1% from peak
  4. Spike trail does NOT fire when price stays above trail trigger
  5. Spike trail does NOT fire if peak_gain < threshold
  6. HIGH risk token uses lower threshold (3.33%)
  7. LOW  risk token uses higher threshold (6.25%)
  8. sell_reason contains "spike_trail"
  9. Cooldown is set in _spike_sell_cooldown after spike sell
 10. Cooldown blocks should_buy during cooldown window
 11. Cooldown is cleared (buy allowed) after expiry
 12. Fee guard still blocks below 0.2% even if peak qualifies
 13. No position → should_sell returns False
 14. risk_mult helper defaults to 1.0 for unknown symbol
"""

import sys
import os
import time
import unittest
from unittest.mock import patch

os.environ["SIMPLEBOT_TEST_MODE"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import simplebot as sb

# ── Tokens used in tests ──────────────────────────────────────────────────
# HIGH risk: pick a token with risk_mult ~1.5; FLOW is 1.5 in TOKEN_DATA
# MED  risk: HBAR has 1.0
# LOW  risk: SOL has 0.8 (check TOKEN_DATA)
# Use HBAR (risk=1.0) as the baseline medium-risk token for most tests

BUY_PRICE = 1.0000
MED_SYM   = "HBAR"   # risk_mult expected ~1.0


def _setup(sym=MED_SYM, buy_price=BUY_PRICE, peak_price=None):
    """Put sym in an open position with given peak_price."""
    if peak_price is None:
        peak_price = buy_price
    sb.positions[sym] = {
        "buy_price":      buy_price,
        "buy_timestamp":  time.time(),
        "sell_target_pct": None,
        "peak_price":     peak_price,
    }
    sb.price_history[sym]  = [buy_price] * 35
    sb.volume_history[sym] = [1000.0]   * 35
    sb.TOKEN_SETTINGS[sym]["trade_usd"] = 50.0


def _teardown(sym=MED_SYM):
    sb.positions.pop(sym, None)
    sb._spike_sell_cooldown.pop(sym, None)


def _sell(sym, price):
    with patch.object(sb, "btc_drop_pct", return_value=0.0), \
         patch.object(sb, "combined_market_signal", return_value="neutral"), \
         patch.object(sb.SIG, "score_hold", return_value=70), \
         patch.object(sb, "log"):
        return sb.should_sell(sym, price)


def _buy(sym, price):
    with patch.object(sb, "btc_crashing", return_value=False), \
         patch.object(sb, "combined_market_signal", return_value="neutral"), \
         patch.object(sb, "log"):
        return sb.should_buy(sym, price)


# ── 1. Constants ──────────────────────────────────────────────────────────

class TestSpikeConstants(unittest.TestCase):

    def test_base_activate_exists(self):
        self.assertTrue(hasattr(sb, "SPIKE_BASE_ACTIVATE_PCT"))
        self.assertEqual(sb.SPIKE_BASE_ACTIVATE_PCT, 5.0)

    def test_trail_pct_exists(self):
        self.assertTrue(hasattr(sb, "SPIKE_TRAIL_PCT"))
        self.assertEqual(sb.SPIKE_TRAIL_PCT, 1.0)

    def test_cooldown_base_exists(self):
        self.assertTrue(hasattr(sb, "SPIKE_COOLDOWN_BASE_MINS"))
        self.assertEqual(sb.SPIKE_COOLDOWN_BASE_MINS, 20)

    def test_profit_override_removed(self):
        """Old PROFIT_OVERRIDE_PCT constant should no longer exist."""
        self.assertFalse(hasattr(sb, "PROFIT_OVERRIDE_PCT"),
            "PROFIT_OVERRIDE_PCT was replaced by spike trail in v4.9.6 — remove it")

    def test_spike_cooldown_dict_exists(self):
        self.assertTrue(hasattr(sb, "_spike_sell_cooldown"))
        self.assertIsInstance(sb._spike_sell_cooldown, dict)


# ── 2. _risk_mult helper ──────────────────────────────────────────────────

class TestRiskMult(unittest.TestCase):

    def test_hbar_is_1_5(self):
        """HBAR should have risk_mult 1.5 (medium-high risk per TOKEN_DATA)."""
        r = sb._risk_mult("HBAR")
        self.assertAlmostEqual(r, 1.5, places=1,
            msg=f"HBAR risk_mult expected 1.5, got {r}")

    def test_unknown_symbol_defaults_to_1(self):
        r = sb._risk_mult("FAKECOIN")
        self.assertEqual(r, 1.0, "Unknown symbol should default to 1.0")

    def test_risk_mult_positive(self):
        """All registered tokens should have positive risk_mult."""
        for sym in list(sb.TOKEN_SETTINGS.keys())[:10]:
            r = sb._risk_mult(sym)
            self.assertGreater(r, 0, f"{sym} risk_mult must be positive, got {r}")


# ── 3. Trail fires on dip below peak ─────────────────────────────────────

class TestSpikeTailFires(unittest.TestCase):

    def setUp(self):
        # peak 6% above buy (above 5% base threshold for risk=1.0)
        _setup(peak_price=BUY_PRICE * 1.06)

    def tearDown(self):
        _teardown()

    def test_trail_fires_when_price_drops_1pct_from_peak(self):
        """Price at exactly peak * 0.99 → trail trigger hit → sell."""
        peak = BUY_PRICE * 1.06
        price = peak * 0.99   # 1% below peak
        result = _sell(MED_SYM, price)
        self.assertTrue(result,
            "Should sell when price drops 1% from peak after 6% peak gain")

    def test_trail_fires_on_larger_dip(self):
        """Price well below trail trigger → still sells."""
        peak = BUY_PRICE * 1.08
        sb.positions[MED_SYM]["peak_price"] = peak
        price = peak * 0.97   # 3% below peak (well past 1% trail)
        result = _sell(MED_SYM, price)
        self.assertTrue(result)

    def test_dynamic_trail_tightens_at_10pct_peak(self):
        """Peak gain 12% → trail tightens to 0.75% — fires at 0.75% dip."""
        peak = BUY_PRICE * 1.12   # 12% peak → tier >=10 → trail=0.75%
        _setup(peak_price=peak)
        price = peak * (1 - 0.75 / 100) - 0.0001   # just past 0.75% trigger
        result = _sell(MED_SYM, price)
        self.assertTrue(result, "12% peak should use 0.75% trail — fires at 0.75% dip")

    def test_dynamic_trail_tightens_at_20pct_peak(self):
        """Peak gain 22% → trail tightens to 0.5% — fires at 0.5% dip."""
        peak = BUY_PRICE * 1.22   # 22% peak → tier >=20 → trail=0.5%
        _setup(peak_price=peak)
        price = peak * (1 - 0.5 / 100) - 0.0001   # just past 0.5% trigger
        result = _sell(MED_SYM, price)
        self.assertTrue(result, "22% peak should use 0.5% trail — fires at 0.5% dip")

    def test_dynamic_trail_at_10pct_peak_no_fire_at_half_pct_dip(self):
        """Peak gain 12% + 0.5% dip only → trail is 0.75%, should NOT fire yet."""
        peak = BUY_PRICE * 1.12   # 12% peak → trail=0.75%
        _setup(peak_price=peak)
        price = peak * (1 - 0.5 / 100) + 0.0001   # 0.5% dip, still above 0.75% trigger
        _sell(MED_SYM, price)
        reason = sb.positions.get(MED_SYM, {}).get("sell_reason", "")
        self.assertNotIn("spike_trail", reason,
            "0.5% dip on 12% peak must not fire (trail=0.75% for 10-20% peaks)")

    def test_reason_contains_spike_trail(self):
        peak = BUY_PRICE * 1.06
        price = peak * 0.99
        _sell(MED_SYM, price)
        reason = sb.positions.get(MED_SYM, {}).get("sell_reason", "")
        self.assertIn("spike_trail", reason,
            f"sell_reason must contain 'spike_trail', got: '{reason}'")

    def test_reason_contains_peak_gain(self):
        peak = BUY_PRICE * 1.06
        price = peak * 0.99
        _sell(MED_SYM, price)
        reason = sb.positions.get(MED_SYM, {}).get("sell_reason", "")
        self.assertIn("peak_gain=", reason)

    def test_cooldown_set_after_spike_sell(self):
        peak = BUY_PRICE * 1.06
        price = peak * 0.99
        _sell(MED_SYM, price)
        self.assertIn(MED_SYM, sb._spike_sell_cooldown,
            "Cooldown must be set in _spike_sell_cooldown after spike_trail sell")
        self.assertGreater(sb._spike_sell_cooldown[MED_SYM], time.time(),
            "Cooldown expiry must be in the future")


# ── 4. Trail does NOT fire when price stays above trigger ─────────────────

class TestSpikeTrailDoesNotFire(unittest.TestCase):

    def setUp(self):
        _setup(peak_price=BUY_PRICE * 1.06)

    def tearDown(self):
        _teardown()

    def test_no_fire_at_trail_trigger_plus_1_tick(self):
        """Price just above trail trigger → hold."""
        peak = BUY_PRICE * 1.06
        sb.positions[MED_SYM]["peak_price"] = peak
        trail = peak * 0.99
        price = trail * 1.001   # fractionally above trigger
        # might sell for other reasons (target hit etc.) — check reason is not spike_trail
        _sell(MED_SYM, price)
        reason = sb.positions.get(MED_SYM, {}).get("sell_reason", "")
        self.assertNotIn("spike_trail", reason,
            "spike_trail should not fire when price is above the trail trigger")


# ── 5. Trail does NOT fire if peak_gain < threshold ──────────────────────

class TestSpikeNotActivated(unittest.TestCase):

    def setUp(self):
        # peak only 3% — below 5% threshold for risk=1.0
        _setup(peak_price=BUY_PRICE * 1.03)

    def tearDown(self):
        _teardown()

    def test_no_fire_when_peak_below_threshold(self):
        """Peak gain 3% < 5% threshold for MED risk token → trail not armed."""
        peak = BUY_PRICE * 1.03
        sb.positions[MED_SYM]["peak_price"] = peak
        price = peak * 0.99   # would be trail trigger IF armed
        _sell(MED_SYM, price)
        reason = sb.positions.get(MED_SYM, {}).get("sell_reason", "")
        self.assertNotIn("spike_trail", reason)
        self.assertNotIn(MED_SYM, sb._spike_sell_cooldown)


# ── 6 & 7. Risk-scaled thresholds ────────────────────────────────────────

class TestRiskScaledThresholds(unittest.TestCase):
    """
    Verify that risk_mult correctly shifts the spike activation threshold.
    We test the _risk_mult() values of actual tokens from TOKEN_DATA.
    """

    def _spike_threshold_for(self, sym):
        return sb.SPIKE_BASE_ACTIVATE_PCT / sb._risk_mult(sym)

    def test_high_risk_has_lower_threshold(self):
        """FLOW (risk=2.0) threshold=2.5% should be < SOL (risk=1.2) threshold=4.17%."""
        flow_thresh = self._spike_threshold_for("FLOW")  # risk=2.0 → 5/2.0=2.5%
        sol_thresh  = self._spike_threshold_for("SOL")   # risk=1.2 → 5/1.2=4.17%
        self.assertLess(flow_thresh, sol_thresh,
            f"FLOW threshold {flow_thresh:.2f}% should be < SOL threshold {sol_thresh:.2f}%")
        self.assertAlmostEqual(flow_thresh, 5.0 / 2.0, places=1)

    def test_low_risk_has_higher_threshold(self):
        """SOL (risk=1.2) threshold=4.17% should be > FLOW (risk=2.0) threshold=2.5%."""
        sol_thresh  = self._spike_threshold_for("SOL")   # risk=1.2 → 5/1.2=4.17%
        flow_thresh = self._spike_threshold_for("FLOW")  # risk=2.0 → 5/2.0=2.5%
        self.assertGreater(sol_thresh, flow_thresh,
            f"SOL threshold {sol_thresh:.2f}% should be > FLOW threshold {flow_thresh:.2f}%")
        self.assertAlmostEqual(sol_thresh, 5.0 / 1.2, places=1)

    def test_high_risk_has_shorter_cooldown(self):
        """FLOW (risk=2.0) cooldown=10min should be < SOL (risk=1.2) cooldown=16.7min."""
        flow_cd = sb.SPIKE_COOLDOWN_BASE_MINS / sb._risk_mult("FLOW")
        sol_cd  = sb.SPIKE_COOLDOWN_BASE_MINS / sb._risk_mult("SOL")
        self.assertLess(flow_cd, sol_cd,
            f"FLOW cooldown {flow_cd:.1f}min should be < SOL cooldown {sol_cd:.1f}min")

    def test_low_risk_has_longer_cooldown(self):
        """SOL (risk=1.2) cooldown=16.7min should be > FLOW (risk=2.0) cooldown=10min."""
        sol_cd  = sb.SPIKE_COOLDOWN_BASE_MINS / sb._risk_mult("SOL")
        flow_cd = sb.SPIKE_COOLDOWN_BASE_MINS / sb._risk_mult("FLOW")
        self.assertGreater(sol_cd, flow_cd,
            f"SOL cooldown {sol_cd:.1f}min should be > FLOW cooldown {flow_cd:.1f}min")


# ── 8. Cooldown blocks should_buy ─────────────────────────────────────────

class TestCooldownBlocksBuy(unittest.TestCase):

    def setUp(self):
        sb._spike_sell_cooldown.pop(MED_SYM, None)
        sb.positions.pop(MED_SYM, None)

    def tearDown(self):
        sb._spike_sell_cooldown.pop(MED_SYM, None)
        sb.positions.pop(MED_SYM, None)

    def test_cooldown_blocks_buy_when_active(self):
        """should_buy returns False during cooldown window."""
        sb._spike_sell_cooldown[MED_SYM] = time.time() + 1800   # 30 min from now
        # need enough price history for should_buy to get past initial guards
        sb.price_history[MED_SYM]  = [BUY_PRICE] * 35
        sb.volume_history[MED_SYM] = [1000.0]    * 35
        result = _buy(MED_SYM, BUY_PRICE)
        self.assertFalse(result, "should_buy must return False during spike cooldown")

    def test_cooldown_cleared_and_buy_not_blocked(self):
        """Expired cooldown is removed from dict; no further buy block."""
        sb._spike_sell_cooldown[MED_SYM] = time.time() - 1   # already expired
        sb.price_history[MED_SYM]  = [BUY_PRICE] * 35
        sb.volume_history[MED_SYM] = [1000.0]    * 35
        # After expiry, _spike_sell_cooldown[SYM] should be removed
        # (should_buy may still return False for other reasons — that's fine)
        _buy(MED_SYM, BUY_PRICE)
        self.assertNotIn(MED_SYM, sb._spike_sell_cooldown,
            "Expired cooldown must be removed from _spike_sell_cooldown dict")


# ── 9. Fee guard still applies ────────────────────────────────────────────

class TestFeeGuardWithSpike(unittest.TestCase):

    def setUp(self):
        # peak well above threshold but current price still near buy (tiny gain)
        _setup(peak_price=BUY_PRICE * 1.10)

    def tearDown(self):
        _teardown()

    def test_fee_guard_blocks_at_0_1pct_gain(self):
        """Even with high peak, fee guard blocks if current price gain < 0.2%."""
        price = BUY_PRICE * 1.001   # 0.1% gain — below fee break-even
        result = _sell(MED_SYM, price)
        self.assertFalse(result,
            "Fee guard must block sell even when peak was above spike threshold")
        reason = sb.positions.get(MED_SYM, {}).get("sell_reason", "")
        self.assertNotIn("spike_trail", reason)


# ── 10. No position guard ─────────────────────────────────────────────────

class TestNoPositionGuard(unittest.TestCase):

    def test_no_position_returns_false(self):
        sb.positions.pop(MED_SYM, None)
        with patch.object(sb, "log"):
            result = sb.should_sell(MED_SYM, BUY_PRICE * 1.10)
        self.assertFalse(result)


if __name__ == "__main__":
    unittest.main(verbosity=2)
