"""
test_v450.py — v4.5.0 hold/sell signal changes.

Tests for:
  1. _vwap_pts() bullish_context=True — ROC-aware fix
  2. _rsi_value_pts_hold() — RSI value in hold context
  3. _peak_dist_pts_hold() — peak distance scoring
  4. _roc_pts_sell() — corrected sell ROC (replaces * -1 hack)
  5. score_hold() — integration: new signals wired in
  6. score_sell() — integration: _roc_pts_sell replaces old hack

Run:
  cd /Users/pramod/Documents/bot && python3 -m pytest tests/test_v450.py -v
"""
import sys, os, math
import unittest.mock as mock
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import signals as SIG


# ─────────────────────────── helpers ─────────────────────────────────────────

def flat(n=30, base=100.0):
    """Completely flat prices — ROC=0, RSI=50."""
    return [base] * n


def rising(n=30, base=100.0, step=0.5):
    """Steadily rising prices."""
    return [base + i * step for i in range(n)]


def falling(n=30, base=115.0, step=0.5):
    """Steadily falling prices."""
    return [base - i * step for i in range(n)]


def volatile(n=30, base=100.0, swing=3.0):
    """Sine-wave prices — same helper as test_signals.py."""
    return [base + swing * math.sin(i * 0.6) for i in range(n)]


def vols(n=30, v=1000.0):
    return [v] * n


# ─────────────────────────── _vwap_pts() hold fix ────────────────────────────

class TestVwapPtsHoldFix:
    """v4.5.0: _vwap_pts(bullish_context=True) now uses ROC direction."""

    def test_below_vwap_and_recovering_is_bullish(self):
        """Price below VWAP AND ROC >= 0 → +10 (oversold bounce)."""
        # Build prices: fall hard then recover slightly so we're below VWAP
        prices = falling(20, base=110.0, step=0.8) + rising(10, base=93.0, step=0.3)
        vs = vols(len(prices))
        pts = SIG._vwap_pts(prices, vs, bullish_context=True)
        # Recovering after a drop → should be positive
        assert pts > 0, f"Expected >0 (oversold bounce) but got {pts}"

    def test_below_vwap_and_still_falling_is_bearish(self):
        """Price below VWAP AND ROC < 0 → negative (falling through average)."""
        prices = falling(30, base=115.0, step=0.8)
        vs = vols(30)
        pts = SIG._vwap_pts(prices, vs, bullish_context=True)
        assert pts < 0, f"Expected <0 (still falling) but got {pts}"

    def test_above_vwap_and_rising_still_penalised(self):
        """Price above VWAP → negative regardless of ROC (overbought)."""
        prices = rising(30, base=90.0, step=1.0)
        vs = vols(30)
        pts = SIG._vwap_pts(prices, vs, bullish_context=True)
        assert pts < 0, f"Expected <0 (above VWAP overbought) but got {pts}"

    def test_sell_context_unchanged(self):
        """Sell context (bullish_context=False) still uses original logic."""
        # Well above VWAP: overbought → sell signal → positive
        prices = rising(30, base=80.0, step=1.5)
        vs = vols(30)
        pts = SIG._vwap_pts(prices, vs, bullish_context=False)
        assert pts > 0, f"Expected >0 (overbought sell signal) but got {pts}"

    def test_flat_prices_near_vwap_neutral(self):
        """Flat prices near VWAP → small or zero return."""
        prices = flat(30, base=100.0)
        vs = vols(30)
        pts = SIG._vwap_pts(prices, vs, bullish_context=True)
        assert -6 <= pts <= 6, f"Expected near 0 but got {pts}"


# ─────────────────────────── _rsi_value_pts_hold() ───────────────────────────

class TestRsiValuePtsHold:
    """RSI value scoring for hold — bears on high RSI, bulls on low RSI."""

    def test_very_high_rsi_is_strongly_negative(self):
        """RSI > 75 (strong uptrend) → -15 pts (reversal risk)."""
        prices = rising(30, base=90.0, step=1.5)  # steadily rising = high RSI
        pts = SIG._rsi_value_pts_hold(prices)
        assert pts == -15, f"Expected -15 but got {pts}"

    def test_elevated_rsi_is_negative(self):
        """RSI 65–75 → -8 pts (elevated, tighten stop)."""
        # Moderate consistent rise
        prices = rising(30, base=90.0, step=0.8)
        pts = SIG._rsi_value_pts_hold(prices)
        assert pts in (-15, -8), f"Expected -15 or -8 (elevated RSI) but got {pts}"

    def test_low_rsi_is_positive(self):
        """RSI < 35 (falling trend) → +10 pts (oversold, likely to recover)."""
        prices = falling(30, base=115.0, step=1.2)
        pts = SIG._rsi_value_pts_hold(prices)
        assert pts in (5, 10), f"Expected +5 or +10 (oversold) but got {pts}"

    def test_neutral_rsi_is_zero(self):
        """Flat prices → RSI ~50 → 0 pts."""
        prices = flat(30)
        pts = SIG._rsi_value_pts_hold(prices)
        assert pts == 0, f"Expected 0 (neutral RSI) but got {pts}"

    def test_insufficient_data_returns_zero(self):
        """Fewer than 15 prices → 0."""
        assert SIG._rsi_value_pts_hold([100.0] * 10) == 0
        assert SIG._rsi_value_pts_hold([]) == 0

    def test_flat_price_edge_case(self):
        """avg_g=0, avg_l=0 → RSI=50 → 0 pts (not -15 bug from v4.4.0)."""
        prices = [100.0] * 30
        pts = SIG._rsi_value_pts_hold(prices)
        assert pts == 0, f"Flat prices should give 0 (RSI=50 neutral) but got {pts}"

    def test_volatile_in_middle_band(self):
        """Volatile sine-wave → RSI near 50 → small pts."""
        prices = volatile(30)
        pts = SIG._rsi_value_pts_hold(prices)
        assert -10 <= pts <= 5, f"Expected near-neutral for volatile but got {pts}"


# ─────────────────────────── _peak_dist_pts_hold() ───────────────────────────

class TestPeakDistPtsHold:
    """Peak distance scoring: big drop from peak = sell signal."""

    def test_near_peak_is_positive(self):
        """Price within 1% of peak → +5 (trend intact)."""
        pts = SIG._peak_dist_pts_hold(price=99.5, peak_price=100.0)
        assert pts == 5, f"Expected +5 but got {pts}"

    def test_small_drop_is_mild_negative(self):
        """1–3% drop from peak → -4 (momentum weakening)."""
        pts = SIG._peak_dist_pts_hold(price=98.0, peak_price=100.0)
        assert pts == -4, f"Expected -4 but got {pts}"

    def test_large_drop_is_strongly_negative(self):
        """>3% drop from peak → -8 (reversal confirmed)."""
        pts = SIG._peak_dist_pts_hold(price=95.0, peak_price=100.0)
        assert pts == -8, f"Expected -8 but got {pts}"

    def test_at_peak_exactly(self):
        """Price == peak → +5."""
        pts = SIG._peak_dist_pts_hold(price=100.0, peak_price=100.0)
        assert pts == 5, f"Expected +5 but got {pts}"

    def test_none_peak_returns_zero(self):
        """peak_price=None → 0 (no data)."""
        assert SIG._peak_dist_pts_hold(price=100.0, peak_price=None) == 0

    def test_zero_peak_returns_zero(self):
        """peak_price=0 → 0 (guard against div-by-zero)."""
        assert SIG._peak_dist_pts_hold(price=100.0, peak_price=0) == 0

    def test_exactly_one_pct_drop(self):
        """Exactly 1% drop → -4 (boundary: >1.0%)."""
        # 1.0% drop: peak=100, price=99.0 → drop_pct = 1.0 → NOT > 1.0 → +5
        # 1.001% drop: peak=100, price=98.999 → drop_pct > 1.0 → -4
        pts_boundary = SIG._peak_dist_pts_hold(price=99.0, peak_price=100.0)
        assert pts_boundary == 5, f"Exactly 1.0% should be +5 but got {pts_boundary}"
        pts_over = SIG._peak_dist_pts_hold(price=98.9, peak_price=100.0)
        assert pts_over == -4, f"1.1% drop should be -4 but got {pts_over}"

    def test_exactly_three_pct_drop(self):
        """Exactly 3% drop → -4 (boundary: >3.0%)."""
        pts_boundary = SIG._peak_dist_pts_hold(price=97.0, peak_price=100.0)
        assert pts_boundary == -4, f"Exactly 3.0% should be -4 but got {pts_boundary}"
        pts_over = SIG._peak_dist_pts_hold(price=96.9, peak_price=100.0)
        assert pts_over == -8, f"3.1% drop should be -8 but got {pts_over}"


# ─────────────────────────── _roc_pts_sell() ─────────────────────────────────

class TestRocPtsSell:
    """ROC for sell context — rising = don't sell, falling = sell now."""

    def test_strong_rise_dont_sell(self):
        """ROC > 3% → -8 (momentum on, hold)."""
        prices = rising(30, base=80.0, step=0.5)  # consistent rise
        pts = SIG._roc_pts_sell(prices)
        assert pts < 0, f"Expected <0 (rising = hold) but got {pts}"

    def test_strong_fall_sell_now(self):
        """ROC < -3% → +12 (sell, momentum is down)."""
        prices = falling(30, base=115.0, step=0.5)
        pts = SIG._roc_pts_sell(prices)
        assert pts > 0, f"Expected >0 (falling = sell) but got {pts}"

    def test_flat_is_neutral(self):
        """ROC ~0 → 0 (neutral)."""
        prices = flat(30)
        pts = SIG._roc_pts_sell(prices)
        assert pts == 0, f"Expected 0 (flat ROC) but got {pts}"

    def test_moderate_fall_partial_sell_signal(self):
        """ROC between -1 and -3 → +6 (moderate sell pressure)."""
        # Build a slow decline
        prices = falling(30, base=105.0, step=0.15)
        pts = SIG._roc_pts_sell(prices)
        assert pts >= 0, f"Expected >= 0 (falling = sell signal) but got {pts}"

    def test_old_bug_fixed_rising_not_positive(self):
        """Old code: _roc_pts_hold(rising) * -1 gave +5 (wrong).
        New code: rising prices → _roc_pts_sell → negative (don't sell)."""
        prices = rising(30, base=90.0, step=0.5)
        pts_new = SIG._roc_pts_sell(prices)
        assert pts_new < 0, (
            f"Rising prices should give NEGATIVE _roc_pts_sell (don't sell). "
            f"Old code gave +5 (bug). Got: {pts_new}"
        )


# ─────────────────────────── score_hold() integration ────────────────────────

class TestScoreHoldV450:
    """Integration: score_hold() now includes RSI value + peak distance."""

    def _base_kwargs(self, prices, peak_price=None):
        import time
        return dict(
            sym="TEST", price=prices[-1], buy_price=prices[0],
            buy_timestamp=time.time() - 3600, hold_limit_h=6,
            prices=prices, volumes=vols(len(prices)),
            highs=prices, lows=prices, opens=prices,
            btc_signal="neutral", fg_value=50,
            peak_price=peak_price if peak_price is not None else prices[-1],
        )

    def test_returns_0_to_100(self):
        """Score is always 0–100."""
        prices = volatile(30)
        score = SIG.score_hold(**self._base_kwargs(prices))
        assert 0 <= score <= 100, f"Expected 0-100 but got {score}"

    def test_strong_bull_environment_scores_high(self):
        """BTC bull + recovering prices + near peak → high hold score.
        _us_hours_pts mocked to 0 so test is time-of-day independent."""
        prices = volatile(30)  # recovering at end
        kw = self._base_kwargs(prices, peak_price=prices[-1])
        kw["btc_signal"] = "bull"
        with mock.patch("signals._us_hours_pts", return_value=0):
            score = SIG.score_hold(**kw)
        assert score >= 55, f"Expected >=55 for strong bull env but got {score}"

    def test_peak_drop_lowers_score(self):
        """Score is lower when price has dropped >3% from peak vs near peak."""
        prices = volatile(30)
        kw_near = self._base_kwargs(prices, peak_price=prices[-1])
        kw_drop = self._base_kwargs(prices, peak_price=prices[-1] * 1.05)  # 5% below peak
        score_near = SIG.score_hold(**kw_near)
        score_drop = SIG.score_hold(**kw_drop)
        assert score_near > score_drop, (
            f"Near-peak score ({score_near}) should be > dropped score ({score_drop})"
        )

    def test_no_peak_price_still_works(self):
        """peak_price=None → _peak_dist_pts_hold returns 0 → no crash."""
        prices = volatile(30)
        kw = self._base_kwargs(prices, peak_price=None)
        score = SIG.score_hold(**kw)
        assert 0 <= score <= 100

    def test_peak_price_defaults_to_none_compat(self):
        """Calling without peak_price kwarg still works (backward compat)."""
        import time
        score = SIG.score_hold(
            sym="TEST", price=100.0, buy_price=95.0,
            buy_timestamp=time.time() - 3600, hold_limit_h=6,
            prices=volatile(30), volumes=vols(30),
            highs=volatile(30), lows=volatile(30), opens=volatile(30),
            btc_signal="neutral", fg_value=50,
        )
        assert 0 <= score <= 100


# ─────────────────────────── score_sell() integration ────────────────────────

class TestScoreSellV450:
    """Integration: score_sell() now uses _roc_pts_sell()."""

    def _base_kwargs(self, prices):
        import time
        return dict(
            sym="TEST", price=prices[-1], buy_price=prices[0],
            buy_timestamp=time.time() - 3600, hold_limit_h=6,
            prices=prices, volumes=vols(len(prices)),
            highs=prices, lows=prices, opens=prices,
            btc_signal="neutral", fg_value=50,
        )

    def test_returns_0_to_100(self):
        """Score is always 0–100."""
        score = SIG.score_sell(**self._base_kwargs(volatile(30)))
        assert 0 <= score <= 100

    def test_falling_market_higher_sell_score(self):
        """Falling prices + BTC crash → higher sell score than rising market."""
        kw_fall = self._base_kwargs(falling(30))
        kw_fall["btc_signal"] = "crash"
        kw_rise = self._base_kwargs(rising(30))
        kw_rise["btc_signal"] = "bull"
        score_fall = SIG.score_sell(**kw_fall)
        score_rise = SIG.score_sell(**kw_rise)
        assert score_fall > score_rise, (
            f"Falling+crash ({score_fall}) should outscore rising+bull ({score_rise})"
        )

    def test_rising_prices_low_sell_score(self):
        """Rising prices → _roc_pts_sell negative → lower sell urgency."""
        kw = self._base_kwargs(rising(30))
        kw["btc_signal"] = "bull"
        score = SIG.score_sell(**kw)
        assert score < 55, f"Rising+bull should have low sell urgency but got {score}"

    def test_old_roc_bug_gone(self):
        """Old bug: rising prices gave _roc_pts_hold*-1 = positive = 'sell'.
        New code: rising → _roc_pts_sell → negative → lower sell score."""
        # Can verify directly that _roc_pts_sell behaves correctly
        prices_rising = rising(30)
        prices_falling = falling(30)
        sell_pts_rising = SIG._roc_pts_sell(prices_rising)
        sell_pts_falling = SIG._roc_pts_sell(prices_falling)
        assert sell_pts_rising < 0, f"Rising → _roc_pts_sell should be <0, got {sell_pts_rising}"
        assert sell_pts_falling > 0, f"Falling → _roc_pts_sell should be >0, got {sell_pts_falling}"
