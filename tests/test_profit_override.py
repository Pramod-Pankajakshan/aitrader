"""
test_profit_override.py — Updated for v4.9.6 spike trailing stop

v4.9.5 had PROFIT_OVERRIDE_PCT: sell immediately at 5% gain.
v4.9.6 replaced it with a risk-scaled spike trailing stop:
  - Once peak_gain >= SPIKE_BASE_ACTIVATE_PCT / risk_mult → arm trailing stop
  - Sell when price drops SPIKE_TRAIL_PCT (1%) below peak

HBAR risk_mult = 1.5  →  spike_activate = 5.0/1.5 = 3.33%
                          cooldown       = 20/1.5  = 13.3 min

Tests preserved from v4.9.5 where still relevant:
  - Fee guard still blocks below 0.2%
  - No position → False
  - At loss → False
  - Spike fires → reason logged, cooldown set
  - Spike bypasses score_hold
"""

import sys
import os
import time
import unittest
from unittest.mock import patch

os.environ["SIMPLEBOT_TEST_MODE"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import simplebot as sb

BUY_PRICE = 1.0000
SYM       = "HBAR"
TRADE_USD = 50.0

# HBAR risk_mult = 1.5  →  spike activates at 3.33% peak gain
HBAR_RISK        = 1.5
HBAR_SPIKE_PCT   = sb.SPIKE_BASE_ACTIVATE_PCT / HBAR_RISK   # ≈ 3.33%


def _setup_position(buy_price=BUY_PRICE, peak_price=None):
    """Put SYM in an open position with given peak_price."""
    if peak_price is None:
        peak_price = buy_price
    sb.positions[SYM] = {
        "buy_price":      buy_price,
        "buy_timestamp":  time.time(),
        "sell_target_pct": None,
        "peak_price":     peak_price,
    }
    sb.price_history[SYM]  = [buy_price] * 35
    sb.volume_history[SYM] = [1000.0]   * 35
    sb.TOKEN_SETTINGS[SYM]["trade_usd"] = TRADE_USD


def _teardown():
    sb.positions.pop(SYM, None)
    sb._spike_sell_cooldown.pop(SYM, None)


def _sell(price):
    """Call should_sell with standard mocks."""
    with patch.object(sb, "btc_drop_pct", return_value=0.0), \
         patch.object(sb, "combined_market_signal", return_value="neutral"), \
         patch.object(sb.SIG, "score_hold", return_value=70), \
         patch.object(sb, "log"):
        return sb.should_sell(SYM, price)


# ── Constants (v4.9.6) ────────────────────────────────────────────────────

class TestSpikeConstants(unittest.TestCase):
    """PROFIT_OVERRIDE_PCT is gone; spike trail constants replace it."""

    def test_spike_base_activate_exists(self):
        self.assertTrue(hasattr(sb, "SPIKE_BASE_ACTIVATE_PCT"),
            "SPIKE_BASE_ACTIVATE_PCT missing from simplebot.py")
        self.assertEqual(sb.SPIKE_BASE_ACTIVATE_PCT, 5.0)

    def test_spike_trail_pct_exists(self):
        self.assertTrue(hasattr(sb, "SPIKE_TRAIL_PCT"))
        self.assertEqual(sb.SPIKE_TRAIL_PCT, 1.0)

    def test_spike_cooldown_base_exists(self):
        self.assertTrue(hasattr(sb, "SPIKE_COOLDOWN_BASE_MINS"))
        self.assertEqual(sb.SPIKE_COOLDOWN_BASE_MINS, 20)

    def test_profit_override_constant_removed(self):
        """v4.9.5 constant replaced in v4.9.6 — must not exist."""
        self.assertFalse(hasattr(sb, "PROFIT_OVERRIDE_PCT"),
            "PROFIT_OVERRIDE_PCT was superseded by spike trail in v4.9.6")


# ── Spike trail fires ─────────────────────────────────────────────────────

class TestSpikeFires(unittest.TestCase):
    """Spike trail fires when peak_gain >= threshold AND price dips 1% from peak."""

    def tearDown(self):
        _teardown()

    def _arm_and_dip(self, peak_mult):
        """Set peak to peak_mult above buy, dip current price 1% below peak."""
        peak = BUY_PRICE * peak_mult
        _setup_position(peak_price=peak)
        trail = peak * (1.0 - sb.SPIKE_TRAIL_PCT / 100)
        return _sell(trail)

    def test_trail_fires_at_threshold(self):
        """Peak gain just above 3.33% (HBAR threshold) + 1% dip → sell."""
        # Use 4% peak (above 3.33% threshold) and dip to trail trigger
        result = self._arm_and_dip(1.04)
        self.assertTrue(result, "Spike trail must fire when peak_gain > threshold and price dips")

    def test_trail_fires_at_5pct_peak(self):
        """5% peak + 1% dip from peak → sell."""
        result = self._arm_and_dip(1.05)
        self.assertTrue(result)

    def test_trail_fires_at_10pct_peak(self):
        """10% peak + 1% dip → sell."""
        result = self._arm_and_dip(1.10)
        self.assertTrue(result)

    def test_trail_fires_at_12pct_peak(self):
        """12% spike peak + dip → sell."""
        result = self._arm_and_dip(1.12)
        self.assertTrue(result)

    def test_trail_bypasses_score_hold(self):
        """Spike trail fires even when score_hold=90."""
        peak = BUY_PRICE * 1.05
        _setup_position(peak_price=peak)
        trail = peak * 0.99
        with patch.object(sb, "btc_drop_pct", return_value=0.0), \
             patch.object(sb, "combined_market_signal", return_value="bull"), \
             patch.object(sb.SIG, "score_hold", return_value=90), \
             patch.object(sb, "log"):
            result = sb.should_sell(SYM, trail)
        self.assertTrue(result, "Spike trail must fire even when score_hold=90")

    def test_reason_contains_spike_trail(self):
        peak = BUY_PRICE * 1.05
        _setup_position(peak_price=peak)
        _sell(peak * 0.99)
        reason = sb.positions.get(SYM, {}).get("sell_reason", "")
        self.assertIn("spike_trail", reason,
            f"sell_reason must contain 'spike_trail', got: '{reason}'")

    def test_reason_contains_peak_gain(self):
        peak = BUY_PRICE * 1.08
        _setup_position(peak_price=peak)
        _sell(peak * 0.99)
        reason = sb.positions.get(SYM, {}).get("sell_reason", "")
        self.assertIn("peak_gain=", reason)

    def test_cooldown_set_after_spike_sell(self):
        peak = BUY_PRICE * 1.06
        _setup_position(peak_price=peak)
        _sell(peak * 0.99)
        self.assertIn(SYM, sb._spike_sell_cooldown,
            "Cooldown must be recorded after spike_trail sell")
        self.assertGreater(sb._spike_sell_cooldown[SYM], time.time())


# ── Spike trail does NOT fire ─────────────────────────────────────────────

class TestSpikeDoesNotFire(unittest.TestCase):

    def setUp(self):
        _setup_position()

    def tearDown(self):
        _teardown()

    def test_peak_below_threshold_no_fire(self):
        """Peak gain only 2% (below 3.33% HBAR threshold) → trail not armed."""
        peak = BUY_PRICE * 1.02
        sb.positions[SYM]["peak_price"] = peak
        price = peak * 0.99   # would be trail trigger if armed
        _sell(price)
        reason = sb.positions.get(SYM, {}).get("sell_reason", "")
        self.assertNotIn("spike_trail", reason)

    def test_price_above_trail_trigger_no_fire(self):
        """Peak at 6% but price hasn't dipped yet → hold (trail not hit)."""
        peak = BUY_PRICE * 1.06
        sb.positions[SYM]["peak_price"] = peak
        trail = peak * 0.99
        price = trail * 1.005   # fractionally above trigger
        _sell(price)
        reason = sb.positions.get(SYM, {}).get("sell_reason", "")
        self.assertNotIn("spike_trail", reason)

    def test_fee_guard_blocks_before_spike(self):
        """0.1% gain — fee guard blocks before spike trail is checked."""
        price = BUY_PRICE * 1.001   # 0.1% gain < 0.2% fee break-even
        result = _sell(price)
        self.assertFalse(result, "Fee guard must block sell below break-even")
        reason = sb.positions.get(SYM, {}).get("sell_reason", "")
        self.assertNotIn("spike_trail", reason)

    def test_no_position_returns_false(self):
        sb.positions.pop(SYM, None)
        with patch.object(sb, "log"):
            result = sb.should_sell(SYM, BUY_PRICE * 1.10)
        self.assertFalse(result)

    def test_at_loss_returns_false(self):
        price = BUY_PRICE * 0.95
        with patch.object(sb, "btc_drop_pct", return_value=0.0), \
             patch.object(sb, "log"):
            result = sb.should_sell(SYM, price)
        self.assertFalse(result)


if __name__ == "__main__":
    unittest.main(verbosity=2)
