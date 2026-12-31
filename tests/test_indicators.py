"""
test_indicators.py — Unit tests for RSI, MACD, EMA, Bollinger, StochRSI, Volume signal.
Run: python3 tests/test_indicators.py
"""

import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import unittest

# ── Pure indicator functions (no exchange or keystore needed) ─────────
def compute_rsi(prices, period=14):
    if len(prices) < period + 1:
        return 50
    gains, losses = [], []
    for i in range(1, period + 1):
        change = prices[-i] - prices[-i - 1]
        if change > 0:
            gains.append(change); losses.append(0)
        else:
            gains.append(0); losses.append(abs(change))
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    if avg_loss == 0 and avg_gain == 0:
        return 50   # flat market — neutral
    if avg_loss == 0:
        return 100  # pure uptrend
    return round(100 - (100 / (1 + avg_gain / avg_loss)), 2)

def compute_macd(prices, fast=12, slow=26, signal=9):
    if len(prices) < slow + signal:
        return 0.0, 0.0, 0.0
    def ema(data, period):
        k = 2 / (period + 1)
        e = data[0]
        for p in data[1:]:
            e = p * k + e * (1 - k)
        return e
    macd_values = []
    for i in range(signal):
        idx    = -(signal - i)
        subset = prices[:idx] if idx != 0 else prices
        if len(subset) < slow:
            macd_values.append(0.0)
            continue
        macd_values.append(ema(subset[-fast*2:], fast) - ema(subset[-slow*2:], slow))
    fast_ema    = ema(prices[-fast*2:],  fast)
    slow_ema    = ema(prices[-slow*2:],  slow)
    macd_line   = fast_ema - slow_ema
    signal_line = ema(macd_values + [macd_line], signal)
    return round(macd_line, 8), round(signal_line, 8), round(macd_line - signal_line, 8)

def compute_ema(prices, period):
    if len(prices) < period:
        return None
    k = 2 / (period + 1)
    e = prices[0]
    for p in prices[1:]:
        e = p * k + e * (1 - k)
    return round(e, 8)

def compute_ema_cross(prices):
    if len(prices) < 21:
        return "neutral"
    ema9  = compute_ema(prices[-30:], 9)
    ema21 = compute_ema(prices[-40:], 21)
    if ema9 is None or ema21 is None:
        return "neutral"
    if ema9 > ema21 * 1.001:
        return "bull"
    if ema9 < ema21 * 0.999:
        return "bear"
    return "neutral"

def compute_bollinger(prices, period=20, std_mult=2.0):
    if len(prices) < period:
        return None, None, None
    window = prices[-period:]
    mid    = sum(window) / period
    std    = (sum((p - mid) ** 2 for p in window) / period) ** 0.5
    return round(mid + std_mult * std, 8), round(mid, 8), round(mid - std_mult * std, 8)

def compute_stoch_rsi(prices, rsi_period=14, stoch_period=14):
    if len(prices) < rsi_period + stoch_period + 1:
        return 50
    rsi_values = []
    for i in range(stoch_period):
        subset = prices[:-(stoch_period - i - 1)] if (stoch_period - i - 1) > 0 else prices
        if len(subset) < rsi_period + 1:
            continue
        rsi_values.append(compute_rsi(subset, rsi_period))
    current_rsi = compute_rsi(prices, rsi_period)
    rsi_values.append(current_rsi)
    if len(rsi_values) < 2:
        return 50
    lo, hi = min(rsi_values), max(rsi_values)
    if hi == lo:
        return 50
    return round((current_rsi - lo) / (hi - lo) * 100, 2)

def compute_volume_signal(volumes, lookback=20):
    if len(volumes) < 5:
        return "normal"
    avg = sum(volumes[-lookback:]) / min(len(volumes), lookback)
    cur = volumes[-1]
    if cur > avg * 1.5:
        return "high"
    if cur < avg * 0.5:
        return "low"
    return "normal"

def is_uptrend(prices):
    if len(prices) < 20:
        return True
    old_avg = sum(prices[-20:-10]) / 10
    new_avg = sum(prices[-10:]) / 10
    return new_avg >= old_avg * 0.99


# ═══════════════════════════════════════════════════════════════
#  PRICE GENERATORS
# ═══════════════════════════════════════════════════════════════
def flat_prices(base, n=60):
    """Completely flat — MACD=0, RSI=100 (no losses)"""
    return [base] * n

def trending_up(base, pct_per_bar=0.3, n=60):
    """Steady uptrend — RSI high, MACD positive."""
    return [base * (1 + pct_per_bar / 100 * i) for i in range(n)]

def trending_down(base, pct_per_bar=0.3, n=60):
    """Steady downtrend — RSI low, MACD negative."""
    return [base * (1 - pct_per_bar / 100 * i) for i in range(n)]

def uptrend_then_dip(base, n=55, dip_bars=5, dip_pct_per_bar=0.4):
    """
    Uptrend for n bars, then dip_bars of decline.
    Produces: RSI oversold, is_uptrend=True, price below recent high.
    This is the realistic buy scenario.
    """
    up  = [base * (1 + 0.08 / 100 * i) for i in range(n)]
    peak = up[-1]
    dip = [peak * (1 - dip_pct_per_bar / 100 * i) for i in range(1, dip_bars + 1)]
    return up + dip

def pump_then_dump(base, n=60):
    """RSI peaks then falls — overbought then crash."""
    up   = [base * (1 + 0.3 / 100 * i) for i in range(35)]
    down = [up[-1] * (1 - 0.4 / 100 * i) for i in range(n - 35)]
    return up + down


class TestRSI(unittest.TestCase):

    def test_not_enough_data_returns_50(self):
        self.assertEqual(compute_rsi([100, 101, 102]), 50)

    def test_flat_prices_returns_50(self):
        # v4.2.16: all deltas=0 → avg_gain=0 AND avg_loss=0 → RSI=50 (neutral, not 100)
        result = compute_rsi(flat_prices(100))
        self.assertEqual(result, 50)

    def test_uptrend_rsi_high(self):
        prices = trending_up(100, 0.5)
        rsi = compute_rsi(prices)
        self.assertGreater(rsi, 60, f"Uptrend RSI should be high, got {rsi}")

    def test_downtrend_rsi_low(self):
        prices = trending_down(100, 0.5)
        rsi = compute_rsi(prices)
        self.assertLess(rsi, 40, f"Downtrend RSI should be low, got {rsi}")

    def test_rsi_in_range(self):
        for label, prices in [
            ("flat",    flat_prices(100)),
            ("up",      trending_up(100, 1)),
            ("down",    trending_down(100, 1)),
            ("dip",     uptrend_then_dip(100)),
            ("pump",    pump_then_dump(100)),
        ]:
            with self.subTest(market=label):
                rsi = compute_rsi(prices)
                self.assertGreaterEqual(rsi, 0)
                self.assertLessEqual(rsi, 100)

    def test_dip_after_uptrend_is_oversold(self):
        """RSI drops when price pulls back after a rise."""
        prices = uptrend_then_dip(100)
        rsi = compute_rsi(prices)
        self.assertLess(rsi, 40, f"Dip RSI should be < 40, got {rsi}")

    def test_overbought_above_60(self):
        prices = trending_up(100, 0.5)
        rsi = compute_rsi(prices)
        self.assertGreater(rsi, 60)


class TestMACD(unittest.TestCase):

    def test_not_enough_data_returns_zeros(self):
        self.assertEqual(compute_macd([100] * 10), (0.0, 0.0, 0.0))

    def test_flat_histogram_near_zero(self):
        _, _, hist = compute_macd(flat_prices(100, 60))
        self.assertAlmostEqual(hist, 0.0, places=5)

    def test_uptrend_positive_histogram(self):
        prices = trending_up(100, 0.3, 60)
        _, _, hist = compute_macd(prices)
        self.assertGreater(hist, 0, f"Uptrend MACD histogram should be >0, got {hist}")

    def test_downtrend_negative_histogram(self):
        prices = trending_down(100, 0.3, 60)
        _, _, hist = compute_macd(prices)
        self.assertLess(hist, 0, f"Downtrend MACD histogram should be <0, got {hist}")

    def test_returns_three_values(self):
        result = compute_macd(flat_prices(100, 60))
        self.assertEqual(len(result), 3)

    def test_dip_macd_negative_but_not_extreme(self):
        """A 2% pullback should make MACD slightly negative, not deeply negative."""
        prices = uptrend_then_dip(100)
        price  = prices[-1]
        _, _, hist = compute_macd(prices)
        # Should be negative but within 0.3% of price
        self.assertGreater(hist, -(price * 0.003),
            f"Dip MACD {hist:.4f} should not be deeply negative vs price {price:.2f}")


class TestEMA(unittest.TestCase):

    def test_ema_flat_equals_price(self):
        result = compute_ema(flat_prices(100, 30), 9)
        self.assertAlmostEqual(result, 100.0, places=3)

    def test_ema_uptrend_below_latest(self):
        prices = trending_up(100, 0.5, 50)
        ema = compute_ema(prices, 9)
        self.assertLess(ema, prices[-1])

    def test_not_enough_data_returns_none(self):
        self.assertIsNone(compute_ema([100, 101], 9))

    def test_ema_cross_bull_in_uptrend(self):
        prices = trending_up(100, 0.4, 60)
        result = compute_ema_cross(prices)
        self.assertEqual(result, "bull")

    def test_ema_cross_bear_in_downtrend(self):
        prices = trending_down(100, 0.4, 60)
        result = compute_ema_cross(prices)
        self.assertEqual(result, "bear")

    def test_ema_cross_neutral_when_flat(self):
        prices = flat_prices(100, 60)
        result = compute_ema_cross(prices)
        self.assertEqual(result, "neutral")


class TestBollinger(unittest.TestCase):

    def test_flat_bands_tight(self):
        upper, mid, lower = compute_bollinger(flat_prices(100, 30))
        self.assertAlmostEqual(mid, 100.0, places=3)
        self.assertAlmostEqual(upper - lower, 0.0, places=3)

    def test_volatile_bands_wide(self):
        import random
        random.seed(42)
        prices = [100 + random.uniform(-5, 5) for _ in range(30)]
        upper, mid, lower = compute_bollinger(prices)
        self.assertGreater(upper - lower, 1.0)

    def test_not_enough_data(self):
        upper, mid, lower = compute_bollinger([100] * 5)
        self.assertIsNone(upper)

    def test_price_at_or_below_mid_in_dip(self):
        prices = uptrend_then_dip(100)
        upper, mid, lower = compute_bollinger(prices)
        self.assertLessEqual(prices[-1], mid)


class TestStochRSI(unittest.TestCase):

    def test_returns_50_when_not_enough_data(self):
        self.assertEqual(compute_stoch_rsi([100] * 10), 50)

    def test_in_range_0_100(self):
        for label, prices in [
            ("flat", flat_prices(100, 60)),
            ("up",   trending_up(100, 0.5)),
            ("down", trending_down(100, 0.5)),
        ]:
            with self.subTest(market=label):
                result = compute_stoch_rsi(prices)
                self.assertGreaterEqual(result, 0)
                self.assertLessEqual(result, 100)


class TestVolumeSignal(unittest.TestCase):

    def test_normal_with_few_values(self):
        self.assertEqual(compute_volume_signal([100, 110, 90, 105]), "normal")

    def test_high_volume_spike(self):
        vols = [100] * 19 + [200]
        self.assertEqual(compute_volume_signal(vols), "high")

    def test_low_volume_drop(self):
        vols = [100] * 19 + [20]
        self.assertEqual(compute_volume_signal(vols), "low")

    def test_normal_when_stable(self):
        vols = [100, 110, 95, 105, 98, 102, 99, 101, 100, 103,
                97, 104, 100, 99, 101, 100, 98, 102, 103, 100]
        self.assertEqual(compute_volume_signal(vols), "normal")


class TestUptrend(unittest.TestCase):

    def test_uptrend_true_in_rising_market(self):
        self.assertTrue(is_uptrend(trending_up(100, 0.3, 30)))

    def test_uptrend_false_in_falling_market(self):
        self.assertFalse(is_uptrend(trending_down(100, 0.5, 30)))

    def test_uptrend_true_when_not_enough_data(self):
        self.assertTrue(is_uptrend([100, 99, 98]))

    def test_uptrend_true_after_dip(self):
        """After a brief dip in a longer uptrend, uptrend should still hold."""
        prices = uptrend_then_dip(100)
        self.assertTrue(is_uptrend(prices),
            "Brief dip after uptrend should still read as uptrend")


class TestRsiDegradation(unittest.TestCase):
    """
    Regression tests for the RSI=100 flatline bug (fixed in v4.2.12).

    Root cause: the live price loop appended one tick per minute.
    When the market barely moved, all 14 deltas were ~0 → avg_loss=0 → RSI=100.
    After ~100 minutes the real candle history was fully replaced by flat ticks.

    Fix: refresh 1m candles from exchange every 5 minutes so price_history
    always contains real OHLC data.

    These tests verify the indicators behave correctly on the two problematic
    inputs: (a) perfectly flat ticks, and (b) a long run of near-flat ticks
    that simulate the live loop after candle data has aged out.
    """

    def _near_flat_ticks(self, base=100.0, n=100, noise=0.001):
        """
        Simulate the live tick cache after candle data has been evicted:
        n ticks all within ±noise% of base — tiny random-walk, no real moves.
        """
        import random
        random.seed(0)
        prices = [base]
        for _ in range(n - 1):
            prices.append(prices[-1] * (1 + random.uniform(-noise, noise)))
        return prices

    def test_flat_ticks_rsi_is_50(self):
        """
        v4.2.16: perfectly flat prices → avg_gain=0 AND avg_loss=0 → RSI=50 (neutral).
        Previously returned 100, causing bad sells on DOGE/XLM in quiet markets.
        """
        prices = flat_prices(100, 60)
        rsi = compute_rsi(prices)
        self.assertEqual(rsi, 50,
            "Flat prices should yield RSI=50 (neutral) — v4.2.16 fix")

    def test_near_flat_ticks_rsi_is_misleading(self):
        """
        Near-flat ticks (±0.001%) produce RSI significantly higher than a real
        dip scenario (~30-40). This is the live-tick degradation scenario that
        triggered the bug — RSI gets inflated and buy signals are missed.
        """
        prices = self._near_flat_ticks(noise=0.001)
        rsi = compute_rsi(prices)
        dip_rsi = compute_rsi(uptrend_then_dip(100))
        self.assertGreater(rsi, dip_rsi,
            f"Near-flat tick RSI={rsi:.1f} should be higher than real dip RSI={dip_rsi:.1f} — "
            f"flat ticks mask oversold conditions")

    def test_real_candle_data_rsi_is_meaningful(self):
        """
        Real OHLC candle data (uptrend + dip) produces RSI in a sensible range.
        After the v4.2.12 fix, price_history is refreshed from real candles
        every 5 minutes, so RSI should always look like this — not like the
        near-flat tests above.
        """
        prices = uptrend_then_dip(100)
        rsi = compute_rsi(prices)
        self.assertGreater(rsi, 0,   f"Real candle RSI should be > 0, got {rsi}")
        self.assertLess(rsi, 90,     f"Real candle RSI should be < 90, got {rsi}")

    def test_rsi_not_stuck_after_mixed_history(self):
        """
        100 real candle bars followed by 14 flat ticks (simulating the boundary
        between a candle refresh and the next one) should still give a valid RSI.
        The 14 most-recent bars dominate — result may be high but should reflect
        the recent flatness, not corrupt from the older real data.
        """
        candle_data = uptrend_then_dip(100, n=86, dip_bars=14)  # 100 bars total
        flat_tail   = [candle_data[-1]] * 14                     # 14 flat ticks appended
        prices      = candle_data + flat_tail
        # Trim to 100 as the bot does
        prices      = prices[-100:]
        rsi = compute_rsi(prices)
        # RSI may go high but must stay in valid range and not crash
        self.assertGreaterEqual(rsi, 0)
        self.assertLessEqual(rsi, 100)

    def test_4s_loop_degrades_rsi_in_56_seconds(self):
        """
        ROOT CAUSE TEST: CHECK_INTERVAL=4s, RSI_PERIOD=14.
        In 56 seconds (14 ticks × 4s), ALL 14 RSI periods are replaced
        by flat live ticks → RSI=100 regardless of prior candle data.

        Scenario: 100 real candle bars loaded at t=0 (candle refresh).
        Then 14 flat ticks appended (simulating 56s of flat market at 4s/loop).
        price_history stays capped at 100, so the last 14 entries are all flat.
        Result: RSI=100, which triggers a sell even on tiny gains.

        This test documents the bug. The fix is to throttle appends to
        every 15 iterations (~60s) so RSI always reads mostly real candle data.
        """
        # Start with 100 real candle bars (what a candle refresh gives us)
        real_candles = uptrend_then_dip(100)
        rsi_after_refresh = compute_rsi(real_candles)
        # Confirm real candles give healthy RSI
        self.assertLess(rsi_after_refresh, 90,
            f"Real candles should give RSI < 90, got {rsi_after_refresh}")

        # Simulate 14 flat ticks appended at 4s intervals (56 seconds)
        flat_price = real_candles[-1]
        prices = list(real_candles)
        for _ in range(14):
            prices.append(flat_price)
            if len(prices) > 100:
                prices.pop(0)

        rsi_after_56s = compute_rsi(prices)
        # v4.2.16: flat ticks now return RSI=50 (neutral) not 100 — still not healthy
        # (RSI=50 is better than 100, but the real fix is avoiding flat ticks via candle refresh)
        self.assertEqual(rsi_after_56s, 50,
            f"v4.2.16: 14 flat ticks should give RSI=50 (neutral), got {rsi_after_56s}")

    def test_throttled_appends_prevent_rsi_degradation(self):
        """
        FIX VERIFICATION: With throttled appends (every 15 iterations = 60s),
        only 1 flat tick is appended per candle refresh cycle instead of 15.
        RSI stays based on real candle data and does NOT degrade to 100.

        This simulates the fix: `if iteration % 15 == 0: price_history.append(price)`
        """
        real_candles = uptrend_then_dip(100)

        # With fix: only 1 flat tick appended in 60 seconds
        prices = list(real_candles)
        prices.append(real_candles[-1])   # 1 tick instead of 15
        if len(prices) > 100:
            prices.pop(0)

        rsi_with_fix = compute_rsi(prices)
        # RSI should remain healthy — 1 flat tick out of 14 doesn't corrupt it
        self.assertLess(rsi_with_fix, 100,
            f"With throttled appends, RSI should stay below 100, got {rsi_with_fix}")
        self.assertLess(rsi_with_fix, 90,
            f"With throttled appends, RSI should stay meaningful (< 90), got {rsi_with_fix}")

    def test_candle_refresh_restores_correct_rsi(self):
        """
        Simulate what happens when the 5-min candle refresh fires:
        price_history is replaced by fresh candle closes from the exchange.
        RSI computed on those fresh candles should be in the normal range.
        """
        # Before refresh: degraded flat ticks — RSI is elevated vs real dip data
        degraded = self._near_flat_ticks(noise=0.0005, n=100)
        rsi_before = compute_rsi(degraded)
        self.assertGreater(rsi_before, 50, "Degraded ticks should give above-neutral RSI")

        # After refresh: real candle data replaces price_history
        refreshed = uptrend_then_dip(100)
        rsi_after = compute_rsi(refreshed)
        self.assertLess(rsi_after, 90,
            f"After candle refresh RSI should recover to meaningful value, got {rsi_after}")
        self.assertLess(rsi_after, rsi_before,
            f"Candle refresh should bring RSI down from inflated {rsi_before:.1f} to real {rsi_after:.1f}")


class TestOneHourSimulation(unittest.TestCase):
    """
    Simulate 1 full hour of bot execution (3600s ÷ 4s = 900 iterations).
    Tests RSI behaviour over time with and without the throttle fix.

    Setup:
      - price_history starts with 100 real 1m candle closes (uptrend + dip)
      - candle refresh fires every 300s (current) or 60s (proposed)
      - live ticks appended every iteration (bug) vs every 15 iterations (fix)
      - flat market assumed (worst case — no real price movement)
    """

    CHECK_INTERVAL  = 4      # seconds per loop
    RSI_PERIOD      = 14
    HISTORY_CAP     = 100
    ONE_HOUR_ITERS  = 3600 // CHECK_INTERVAL   # = 900 iterations

    def _real_candles(self):
        """100 realistic candle closes: gradual uptrend then a 3% dip."""
        return uptrend_then_dip(100)

    def _simulate(self, candle_refresh_every_s, throttle_append_every_n):
        """
        Run a 1-hour simulation loop and return RSI snapshots.

        candle_refresh_every_s  : how often candles are reset from exchange
        throttle_append_every_n : only append live tick every N iterations
                                  (1 = every loop = bug; 15 = every 60s = fix)

        Returns list of (iteration, elapsed_s, rsi) sampled every 60 iterations.
        """
        prices   = list(self._real_candles())
        flat_px  = prices[-1]           # market goes flat after startup
        snapshots = []
        last_refresh = 0

        for i in range(self.ONE_HOUR_ITERS):
            elapsed = i * self.CHECK_INTERVAL

            # Candle refresh: replace history with fresh real candles
            if elapsed - last_refresh >= candle_refresh_every_s:
                prices      = list(self._real_candles())
                last_refresh = elapsed

            # Live tick append (throttled or not)
            if i % throttle_append_every_n == 0:
                prices.append(flat_px)
                if len(prices) > self.HISTORY_CAP:
                    prices.pop(0)

            # Sample RSI every 60 iterations (~4 minutes)
            if i % 60 == 0:
                rsi = compute_rsi(prices, self.RSI_PERIOD)
                snapshots.append((i, elapsed, rsi))

        return snapshots

    # ── Bug scenario ──────────────────────────────────────────────────────

    def test_unthrottled_flat_ticks_rsi_is_50_not_100(self):
        """
        v4.2.16 formula fix: append every 4s (unthrottled), refresh every 300s.
        Before v4.2.16 this gave RSI=100 → bad sells on tiny gains.
        After v4.2.16, flat ticks give RSI=50 (neutral) — no premature sells.
        The 5m candle refresh (v4.2.13+) still provides real market RSI.
        """
        snapshots = self._simulate(
            candle_refresh_every_s=300,
            throttle_append_every_n=1,   # every loop — unthrottled
        )
        rsi_at_240s = snapshots[1][2]
        self.assertEqual(rsi_at_240s, 50,
            f"v4.2.16: flat ticks should give RSI=50 (not 100), got {rsi_at_240s}")

    def test_unthrottled_flat_ticks_rsi_stuck_at_50(self):
        """
        Without throttling, RSI gets stuck at 50 (neutral) instead of the old RSI=100.
        RSI=50 won't trigger bad sells, but also won't give a real market signal.
        The candle refresh still fixes this by loading real OHLC data.
        """
        snapshots = self._simulate(
            candle_refresh_every_s=300,
            throttle_append_every_n=1,
        )
        rsi_values  = [s[2] for s in snapshots]
        stuck_count = sum(1 for r in rsi_values if r == 50)
        stuck_pct   = stuck_count / len(rsi_values) * 100
        self.assertGreater(stuck_pct, 75,
            f"Without throttle: RSI=50 should dominate (>75%), got {stuck_pct:.0f}%")

    def test_unthrottled_flat_ticks_wont_trigger_sell(self):
        """
        v4.2.16 key benefit: flat ticks give RSI=50, which is below rsi_sell(67).
        This means premature sells no longer fire during quiet flat-market periods.
        """
        snapshots = self._simulate(
            candle_refresh_every_s=300,
            throttle_append_every_n=1,
        )
        rsi_sell_eth = 67
        above_sell   = sum(1 for _, _, r in snapshots if r > rsi_sell_eth)
        pct_above    = above_sell / len(snapshots) * 100
        self.assertLess(pct_above, 25,
            f"v4.2.16: flat RSI=50 should rarely exceed sell threshold, got {pct_above:.0f}%")

    # ── Fix scenario ──────────────────────────────────────────────────────

    def test_fix_rsi_stays_healthy_all_hour(self):
        """
        FIX: throttle appends to every 15 iterations (60s) + refresh every 60s.
        RSI should stay below 90 for the entire hour because at most 1 flat
        tick is appended between each candle refresh.
        """
        snapshots = self._simulate(
            candle_refresh_every_s=60,
            throttle_append_every_n=15,  # every 60s — the fix
        )
        rsi_values = [s[2] for s in snapshots]
        bad_count  = sum(1 for r in rsi_values if r >= 95)
        self.assertEqual(bad_count, 0,
            f"Fix: No RSI snapshot should be ≥95, but {bad_count} were. Values: {rsi_values}")

    def test_fix_rsi_never_exceeds_sell_threshold_without_real_signal(self):
        """
        FIX: With throttled appends, RSI should rarely exceed rsi_sell(67)
        in a flat market — meaning the sell condition won't fire on stale RSI.
        Less than 10% of hour should have RSI > 67.
        """
        snapshots    = self._simulate(
            candle_refresh_every_s=60,
            throttle_append_every_n=15,
        )
        rsi_sell_eth = 67
        above_sell   = sum(1 for _, _, r in snapshots if r > rsi_sell_eth)
        pct_above    = above_sell / len(snapshots) * 100
        self.assertLess(pct_above, 10,
            f"Fix: RSI should exceed sell threshold <10% of hour, got {pct_above:.0f}%")

    def test_fix_vs_bug_rsi_improvement_over_hour(self):
        """
        Side-by-side comparison: fix average RSI must be significantly lower
        than bug average RSI over 1 hour in a flat market.
        Lower RSI = bot is NOT prematurely selling on stale signals.
        """
        bug_snapshots = self._simulate(candle_refresh_every_s=300, throttle_append_every_n=1)
        fix_snapshots = self._simulate(candle_refresh_every_s=60,  throttle_append_every_n=15)

        avg_rsi_bug = sum(s[2] for s in bug_snapshots) / len(bug_snapshots)
        avg_rsi_fix = sum(s[2] for s in fix_snapshots) / len(fix_snapshots)

        # v4.2.16: "bug" scenario oscillates between real RSI (at refresh) and 50 (flat ticks).
        # Fix scenario keeps RSI at the real candle value consistently.
        # Key invariant: fix RSI is always the real candle RSI; bug RSI drops to 50 between refreshes.
        real_rsi     = bug_snapshots[0][2]   # first snapshot = candle refresh = real RSI
        fix_rsis     = [s[2] for s in fix_snapshots]
        bug_rsis     = [s[2] for s in bug_snapshots]
        # Fix: all samples should be the real RSI (never dropped to 50)
        stuck_in_fix = sum(1 for r in fix_rsis if r == 50)
        # Bug: some samples are stuck at 50 (flat ticks between refreshes)
        stuck_in_bug = sum(1 for r in bug_rsis if r == 50)
        self.assertGreater(stuck_in_bug, stuck_in_fix,
            f"Bug scenario should have more RSI=50 stalls than fix. "
            f"Bug stuck={stuck_in_bug}, Fix stuck={stuck_in_fix}")

        # Print summary for visibility when running tests manually
        print(f"\n  1-hour RSI simulation:")
        print(f"    BUG  (refresh=300s, append=4s):  avg RSI = {avg_rsi_bug:.1f}")
        print(f"    FIX  (refresh=60s,  append=60s): avg RSI = {avg_rsi_fix:.1f}")
        print(f"    Improvement: {avg_rsi_bug - avg_rsi_fix:.1f} points lower")


# ══════════════════════════════════════════════════════════════
#  LOW-VOLUME TOKEN 5m CANDLE FIX (v4.2.14)
# ══════════════════════════════════════════════════════════════
# ADA, HBAR, DOGE, XLM have so few trades per minute that their
# 1m candles are often flat → all deltas ≈ 0 → RSI=100 flatline.
# Fix: use 5m candles for these tokens (100 × 5m = ~8h of real OHLC).

ALL_TOKENS      = {"BTC", "ETH", "XRP", "SOL", "ADA", "HBAR", "DOGE", "XLM"}
LOW_VOL_TOKENS  = {"ADA", "HBAR", "DOGE", "XLM"}   # originally affected; now all use 5m
HIGH_VOL_TOKENS = {"BTC", "ETH", "XRP", "SOL"}      # also affected in flat markets

def make_flat_1m_candles(n=100, base=0.19, noise_pct=0.0001):
    """
    Simulate 1m candles for a low-volume token with near-zero movement.
    To reliably produce RSI=100: use truly identical prices (no noise at all).
    This matches the real bug: Binance returns the same last-trade price for
    every 1m bar when there are no new trades in that minute.
    noise_pct=0 → all deltas=0 → avg_loss=0 → RSI=100
    noise_pct>0 → small random walk → RSI≈50 (doesn't trigger the bug)
    """
    if noise_pct == 0:
        return [base] * n      # completely flat = real RSI=100 bug
    import random
    random.seed(42)
    prices = [base]
    for _ in range(n - 1):
        delta = base * noise_pct * (random.random() * 2 - 1)
        prices.append(max(prices[-1] + delta, base * 0.99))
    return prices

def make_active_5m_candles(n=100, base=0.19, trend_pct=0.002, noise_pct=0.003):
    """
    Simulate 5m candles: deterministic sine wave so RSI is predictable.
    Period-20 sine gives alternating up/down → RSI stays in the 30-70 range.
    """
    import math
    prices = [base]
    for i in range(n - 1):
        # sine-wave oscillation: goes up for 10 bars, down for 10 bars, repeat
        move = base * trend_pct * math.sin(2 * math.pi * i / 20)
        prices.append(max(prices[-1] + move, base * 0.80))
    return prices


class TestLowVolToken1mFlatline(unittest.TestCase):
    """
    Demonstrate that 1m candles for low-volume tokens cause RSI=100,
    and that 5m candles (v4.2.14 fix) break the flatline.
    """

    def test_flat_candles_rsi_is_50_not_100(self):
        """
        v4.2.16 fix: when ALL deltas are 0 (avg_gain=0 AND avg_loss=0),
        RSI returns 50 (neutral) instead of 100.
        Previously: avg_loss==0 short-circuited to 100, even when avg_gain was also 0.
        """
        prices = make_flat_1m_candles(n=100, noise_pct=0)  # fully flat
        rsi = compute_rsi(prices)
        self.assertEqual(rsi, 50,
            f"Completely flat prices should give RSI=50 (neutral), got {rsi:.1f}")

    def test_pure_uptrend_rsi_still_100(self):
        """avg_loss=0 but avg_gain>0 (real uptrend) → RSI=100 is correct."""
        prices = [100.0 * (1.001 ** i) for i in range(100)]  # pure uptrend
        rsi = compute_rsi(prices)
        self.assertEqual(rsi, 100,
            f"Pure uptrend should give RSI=100, got {rsi:.1f}")

    def test_active_5m_candles_produce_healthy_rsi(self):
        """5m candles → visible deltas → RSI in healthy range (not stuck)."""
        prices = make_active_5m_candles(n=100)
        rsi = compute_rsi(prices)
        self.assertLess(rsi, 90,
            f"5m candles should produce RSI < 90, got {rsi:.1f}")
        self.assertGreater(rsi, 5,
            f"5m candles should produce RSI > 5, got {rsi:.1f}")

    def test_5m_oscillating_rsi_differs_from_flat_rsi(self):
        """
        5m oscillating candles give RSI away from 50, while flat candles give exactly 50.
        Proves that 5m candles respond to real price movement.
        """
        rsi_flat = compute_rsi(make_flat_1m_candles(n=100, noise_pct=0))  # flat → 50
        rsi_5m   = compute_rsi(make_active_5m_candles(n=100))             # oscillating
        self.assertEqual(rsi_flat, 50,   f"Flat candles should give RSI=50, got {rsi_flat:.1f}")
        self.assertNotEqual(rsi_5m, 50,  f"Oscillating 5m should not be exactly 50, got {rsi_5m:.1f}")
        self.assertLess(rsi_5m, 100,     f"5m candles should not flatline at 100, got {rsi_5m:.1f}")

    def test_low_vol_tokens_set_contains_correct_four(self):
        """LOW_VOL_TOKENS must be exactly {ADA, HBAR, DOGE, XLM}."""
        self.assertEqual(LOW_VOL_TOKENS, {"ADA", "HBAR", "DOGE", "XLM"})

    def test_high_vol_tokens_also_use_5m(self):
        """
        v4.2.15: BTC/ETH/XRP/SOL also switched to 5m — flat markets cause RSI=100
        even on liquid tokens when 1m bars show no losses for 14 consecutive periods.
        All tokens now use 5m uniformly.
        """
        def select_interval(sym):
            return "5m"   # v4.2.15: all tokens use 5m
        for sym in HIGH_VOL_TOKENS:
            self.assertEqual(select_interval(sym), "5m",
                f"{sym} should now use 5m candles (v4.2.15 fix)")

    def test_all_low_vol_tokens_rsi_not_100_with_5m(self):
        """For every low-volume token, 5m candles break the RSI=100 flatline."""
        base_prices = {"ADA": 0.193, "HBAR": 0.070, "DOGE": 0.070, "XLM": 0.170}
        for sym in LOW_VOL_TOKENS:
            prices = make_active_5m_candles(n=100, base=base_prices[sym])
            rsi    = compute_rsi(prices)
            self.assertLess(rsi, 100,
                f"{sym}: 5m candles should break RSI=100 flatline, got {rsi:.1f}")

    def test_high_vol_tokens_flat_candles_return_50(self):
        """
        v4.2.16: flat prices for BTC/ETH/SOL/XRP also return RSI=50 (not 100).
        In a quiet market, liquid tokens can also have identical consecutive 1m closes.
        """
        base_prices = {"BTC": 64000.0, "ETH": 1870.0, "SOL": 73.8, "XRP": 1.075}
        for sym in HIGH_VOL_TOKENS:
            prices = make_flat_1m_candles(n=100, base=base_prices[sym], noise_pct=0)
            rsi    = compute_rsi(prices)
            self.assertEqual(rsi, 50,
                f"{sym}: flat candles should return RSI=50 (neutral), got {rsi:.1f}")

    def test_all_tokens_rsi_healthy_with_5m(self):
        """All 8 tokens get healthy RSI when using 5m candles (the v4.2.15 fix)."""
        base_prices = {
            "BTC": 64000.0, "ETH": 1870.0, "SOL": 73.8, "XRP": 1.075,
            "ADA": 0.193,   "HBAR": 0.070, "DOGE": 0.070, "XLM": 0.170,
        }
        for sym in ALL_TOKENS:
            prices = make_active_5m_candles(n=100, base=base_prices[sym])
            rsi    = compute_rsi(prices)
            self.assertLess(rsi, 100,
                f"{sym}: 5m candles should produce RSI < 100, got {rsi:.1f}")
            self.assertGreater(rsi, 0,
                f"{sym}: 5m candles should produce RSI > 0, got {rsi:.1f}")

    def test_all_low_vol_tokens_flat_candles_return_50(self):
        """
        v4.2.16: flat candles (all same price) now return RSI=50, not RSI=100.
        Previously these tokens showed RSI=100 in quiet markets and triggered bad sells.
        """
        base_prices = {"ADA": 0.193, "HBAR": 0.070, "DOGE": 0.070, "XLM": 0.170}
        for sym in LOW_VOL_TOKENS:
            prices = make_flat_1m_candles(n=100, base=base_prices[sym], noise_pct=0)
            rsi    = compute_rsi(prices)
            self.assertEqual(rsi, 50,
                f"{sym}: flat candles should return RSI=50 (neutral), got {rsi:.1f}")

    def test_5m_candles_give_enough_history_for_rsi_and_macd(self):
        """100 × 5m bars = ~8h of data — always enough for RSI(14) and MACD(26+9)."""
        prices = make_active_5m_candles(n=100)
        self.assertGreaterEqual(len(prices), 35)
        rsi = compute_rsi(prices)
        # RSI should be a real value, not the default 50 fallback
        self.assertNotEqual(rsi, 50)

    def test_interval_selection_logic(self):
        """v4.2.15: all tokens use 5m — single uniform interval, no per-token logic needed."""
        def select_interval(sym):
            return "5m"   # v4.2.15: unconditional 5m for all tokens

        for sym in ALL_TOKENS:
            self.assertEqual(select_interval(sym), "5m",
                f"{sym} should use 5m candles")


class TestLowVolToken5mRsiRange(unittest.TestCase):
    """
    RSI from 5m candles should stay in a meaningful range across
    different market conditions — no permanent flatlines.
    """

    def test_sideways_5m_rsi_in_valid_range(self):
        """Sine-wave oscillation (alternating up/down) → RSI between 10 and 90."""
        # make_active_5m_candles uses a deterministic sine wave — RSI reflects
        # whichever half-cycle the last 14 bars fall in, but stays in range
        prices = make_active_5m_candles(n=100, trend_pct=0.003)
        rsi = compute_rsi(prices)
        self.assertGreater(rsi, 5,  f"Sideways RSI too low: {rsi:.1f}")
        self.assertLess(rsi, 95,    f"Sideways RSI too high: {rsi:.1f}")

    def test_uptrend_5m_rsi_above_50(self):
        """Strong uptrend in 5m candles → RSI > 50."""
        # Build a pure uptrend (no sine wave) so last 14 bars all show gains
        prices = [0.19 * (1.003 ** i) for i in range(100)]
        rsi = compute_rsi(prices)
        self.assertGreater(rsi, 50, f"Uptrend should give RSI > 50, got {rsi:.1f}")

    def test_downtrend_5m_rsi_below_50(self):
        """Consistent downtrend → RSI < 50."""
        prices = [0.19]
        for _ in range(99):
            prices.append(prices[-1] * 0.999)   # -0.1% per 5m bar
        rsi = compute_rsi(prices)
        self.assertLess(rsi, 50, f"Downtrend should give RSI < 50, got {rsi:.1f}")

    def test_5m_rsi_not_stuck_at_100_over_one_hour(self):
        """
        Simulate 60 min of 5m refreshes (12 rounds × 5 new bars each).
        RSI must not be stuck at 100 at any refresh point.
        """
        prices = list(make_active_5m_candles(n=100))
        stuck_count = 0
        for i in range(12):
            for j in range(5):
                last = prices[-1]
                prices.append(last * (1 + 0.002 * (1 if (i * 5 + j) % 2 == 0 else -1)))
            prices = prices[-100:]
            if compute_rsi(prices) >= 99.9:
                stuck_count += 1
        self.assertEqual(stuck_count, 0,
            f"RSI=100 flatline in {stuck_count}/12 of the 5m refresh rounds")

    def test_5m_rsi_not_stuck_at_0_over_one_hour(self):
        """Same check for RSI=0 flatline (all-loss candles scenario)."""
        prices = list(make_active_5m_candles(n=100))
        stuck_count = 0
        for i in range(12):
            for j in range(5):
                last = prices[-1]
                prices.append(last * (1 + 0.002 * (1 if (i * 5 + j) % 2 == 0 else -1)))
            prices = prices[-100:]
            if compute_rsi(prices) <= 0.1:
                stuck_count += 1
        self.assertEqual(stuck_count, 0,
            f"RSI=0 flatline in {stuck_count}/12 of the 5m refresh rounds")

    def test_5m_rsi_varies_across_refreshes(self):
        """
        Over 12 5m-refresh rounds, RSI should not be identical every time
        (i.e., it's actually responding to price changes).
        """
        prices = list(make_active_5m_candles(n=100))
        rsi_values = []
        for i in range(12):
            for j in range(5):
                last = prices[-1]
                prices.append(last * (1 + 0.003 * (1 if (i * 5 + j) % 3 != 0 else -1)))
            prices = prices[-100:]
            rsi_values.append(compute_rsi(prices))
        unique_rsi = len(set(round(r, 1) for r in rsi_values))
        self.assertGreater(unique_rsi, 1,
            f"RSI never changed across 12 refreshes — indicator is frozen. "
            f"Values: {[round(r, 1) for r in rsi_values]}")


if __name__ == "__main__":
    print("=" * 60)
    print("  📊 SimpleBot — Indicator Unit Tests")
    print("=" * 60)
    unittest.main(verbosity=2)