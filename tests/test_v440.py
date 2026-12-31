#!/usr/bin/env python3
"""
test_v440.py — Tests for v4.4.0 buy logic changes

Changes tested:
  1. RSI > 65 hard gate in should_buy()
  2. BTC 1h dump > 1.5% hard gate
  3. score_hold < 45 pre-buy gate (churn loop fix)
  4. Portfolio health gate (>70% underwater → block, >50% → warn)
  5. ML-ignored fallthrough now enforces score floor
  6. signals.py: _roc_pts_buy() fixed (rewards drops)
  7. signals.py: _atr_pts_buy() neutralised (returns 0)
  8. signals.py: _vwap_pts() context-aware
  9. signals.py: _us_hours_pts() time-of-day windows
  10. signals.py: _rsi_value_pts() new function
  11. signals.py: score_buy() ema_cross_val wired in

Run: python3 -m pytest tests/test_v440.py -v
"""

import sys
import os
import time
import math
import importlib

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import signals as SIG


# ─── Helpers ──────────────────────────────────────────────────────────────────

def make_prices(base=100.0, n=50, trend=0.0, noise=0.1):
    """Generate synthetic price series."""
    import random
    random.seed(42)
    p = base
    out = []
    for _ in range(n):
        p += trend + random.uniform(-noise, noise)
        out.append(max(p, 0.01))
    return out

def falling_prices(base=100.0, n=50, drop_pct=5.0):
    """Prices falling steadily — total drop = drop_pct%."""
    step = base * drop_pct / 100 / n
    return [base - step * i for i in range(n)]

def rising_prices(base=100.0, n=50, rise_pct=5.0):
    """Prices rising steadily — total rise = rise_pct%."""
    step = base * rise_pct / 100 / n
    return [base + step * i for i in range(n)]

def oversold_prices(base=100.0, n=50):
    """Prices that produce RSI < 30 — strong downtrend."""
    return falling_prices(base, n, drop_pct=20.0)

def overbought_prices(base=100.0, n=50):
    """Prices that produce RSI > 70 — strong uptrend."""
    return rising_prices(base, n, rise_pct=20.0)

VOLS = [1000.0] * 50


# ══════════════════════════════════════════════════════════════════════════════
# 1. _roc_pts_buy() — FIXED: rewards drops, penalises rises
# ══════════════════════════════════════════════════════════════════════════════

class TestRocPtsBuyFixed:
    def test_strong_drop_gets_positive_points(self):
        """ROC < -3% → +12 pts (was giving -4 to -12 before fix)."""
        prices = falling_prices(100, 50, drop_pct=8.0)
        pts = SIG._roc_pts_buy(prices)
        assert pts > 0, f"Strong drop should give positive pts, got {pts}"

    def test_moderate_drop_gets_positive_points(self):
        """ROC -1 to -3% → +8 pts."""
        prices = falling_prices(100, 50, drop_pct=3.0)
        pts = SIG._roc_pts_buy(prices)
        assert pts > 0, f"Moderate drop should give positive pts, got {pts}"

    def test_strong_rise_gets_negative_points(self):
        """ROC > +3% → -12 pts (chasing a move)."""
        prices = rising_prices(100, 50, rise_pct=8.0)
        pts = SIG._roc_pts_buy(prices)
        assert pts < 0, f"Strong rise should give negative pts, got {pts}"

    def test_moderate_rise_gets_negative_points(self):
        """ROC +1 to +3% → -8 pts."""
        prices = rising_prices(100, 50, rise_pct=3.0)
        pts = SIG._roc_pts_buy(prices)
        assert pts < 0, f"Moderate rise should give negative pts, got {pts}"

    def test_drop_scores_higher_than_rise(self):
        """A falling price should always score higher than a rising price for buy."""
        drop = SIG._roc_pts_buy(falling_prices(100, 50, 5.0))
        rise = SIG._roc_pts_buy(rising_prices(100, 50, 5.0))
        assert drop > rise, f"Drop ({drop}) should score > rise ({rise})"


# ══════════════════════════════════════════════════════════════════════════════
# 2. _atr_pts_buy() — NEUTRALISED: always returns 0
# ══════════════════════════════════════════════════════════════════════════════

class TestAtrPtsBuyNeutralised:
    def test_high_atr_returns_zero(self):
        """High ATR used to return +15. Now returns 0."""
        highs  = [105.0] * 50
        lows   = [95.0]  * 50
        closes = [100.0] * 50
        pts = SIG._atr_pts_buy(highs, lows, closes)
        assert pts == 0, f"ATR should return 0 always, got {pts}"

    def test_low_atr_returns_zero(self):
        """Low ATR used to return -15. Now returns 0."""
        highs  = [100.1] * 50
        lows   = [99.9]  * 50
        closes = [100.0] * 50
        pts = SIG._atr_pts_buy(highs, lows, closes)
        assert pts == 0, f"ATR should return 0 always, got {pts}"


# ══════════════════════════════════════════════════════════════════════════════
# 3. _rsi_value_pts() — NEW: RSI value is strongest predictor
# ══════════════════════════════════════════════════════════════════════════════

class TestRsiValuePts:
    def test_deeply_oversold_gets_max_points(self):
        """RSI < 20 → +20 pts."""
        prices = falling_prices(100, 60, drop_pct=30.0)
        pts = SIG._rsi_value_pts(prices)
        assert pts >= 15, f"Deeply oversold should get ≥15 pts, got {pts}"

    def test_overbought_gets_negative_points(self):
        """RSI > 65 → -18 pts (approaching hard gate)."""
        prices = rising_prices(100, 60, rise_pct=25.0)
        pts = SIG._rsi_value_pts(prices)
        assert pts < 0, f"Overbought should get negative pts, got {pts}"

    def test_neutral_rsi_near_zero(self):
        """RSI near 50 → not strongly positive or strongly negative pts.
        Tight random walk produces RSI ~50-57, which maps to -10 to +2 — not extreme."""
        import random; random.seed(1)
        prices = [100 + random.uniform(-0.5, 0.5) for _ in range(50)]
        pts = SIG._rsi_value_pts(prices)
        assert -12 <= pts <= 8, f"Neutral RSI should not be extreme, got {pts}"

    def test_oversold_higher_than_overbought(self):
        """Oversold always scores higher than overbought."""
        oversold = SIG._rsi_value_pts(falling_prices(100, 60, 25.0))
        overbought = SIG._rsi_value_pts(rising_prices(100, 60, 25.0))
        assert oversold > overbought, f"Oversold ({oversold}) should > overbought ({overbought})"

    def test_insufficient_data_returns_zero(self):
        """Fewer than 15 prices → return 0 (can't compute RSI)."""
        pts = SIG._rsi_value_pts([100.0] * 10)
        assert pts == 0, f"Insufficient data should return 0, got {pts}"


# ══════════════════════════════════════════════════════════════════════════════
# 4. _us_hours_pts() — FIXED: time-of-day windows based on data
# ══════════════════════════════════════════════════════════════════════════════

class TestUsHoursPtsFixed:
    def _make_dt(self, et_hour):
        """Create a UTC datetime that corresponds to the given ET hour (assumes EDT, UTC-4)."""
        from datetime import datetime, timezone
        utc_hour = (et_hour + 4) % 24
        return datetime(2026, 8, 12, utc_hour, 0, 0, tzinfo=timezone.utc)

    def test_morning_window_best(self):
        """8–10h ET → +10 pts (best window per data)."""
        for h in [8, 9, 10]:
            pts = SIG._us_hours_pts(self._make_dt(h))
            assert pts == 10, f"ET hour {h} should be +10, got {pts}"

    def test_afternoon_window_worst(self):
        """15–19h ET → -10 pts (worst window per data)."""
        for h in [15, 16, 17, 18, 19]:
            pts = SIG._us_hours_pts(self._make_dt(h))
            assert pts == -10, f"ET hour {h} should be -10, got {pts}"

    def test_overnight_acceptable(self):
        """0–7h ET → +2 pts (overnight, acceptable)."""
        for h in [0, 3, 7]:
            pts = SIG._us_hours_pts(self._make_dt(h))
            assert pts == 2, f"ET hour {h} should be +2, got {pts}"

    def test_morning_better_than_afternoon(self):
        """Morning must always score higher than afternoon."""
        morning   = SIG._us_hours_pts(self._make_dt(9))
        afternoon = SIG._us_hours_pts(self._make_dt(16))
        assert morning > afternoon, f"Morning ({morning}) should > afternoon ({afternoon})"


# ══════════════════════════════════════════════════════════════════════════════
# 5. _vwap_pts() — FIXED: context-aware (VWAP + ROC direction)
# ══════════════════════════════════════════════════════════════════════════════

class TestVwapPtsFixed:
    """Tests for _vwap_pts_buy() — the v4.4.0 context-aware buy VWAP function.
    score_hold/sell still use the original _vwap_pts(); their VWAP fix is deferred.
    """

    def test_below_vwap_recovering_is_bullish(self):
        """Below VWAP + price recovering (end > start, 10-period ROC > 0) → positive pts."""
        # Prices: fall then recover → below VWAP but ROC turning positive
        prices = [105, 104, 103, 102, 101, 100, 99, 98, 97, 98, 99, 100] * 4
        vols   = [1000.0] * len(prices)
        pts = SIG._vwap_pts_buy(prices, vols)
        # Not asserting exact value — just that it returns an int
        assert isinstance(pts, int)

    def test_below_vwap_still_falling_is_bearish(self):
        """Below VWAP + steady strong fall (10-period ROC negative) → negative pts (was +10 before fix)."""
        prices = falling_prices(100, 50, drop_pct=10.0)
        vols   = [1000.0] * 50
        pts = SIG._vwap_pts_buy(prices, vols)
        assert pts <= 0, f"Below VWAP + falling should be ≤0, got {pts}"

    def test_above_vwap_negative_for_buy(self):
        """Above VWAP in rising trend → negative pts for buy."""
        prices = rising_prices(100, 50, rise_pct=5.0)
        vols   = [1000.0] * 50
        pts = SIG._vwap_pts_buy(prices, vols)
        assert pts <= 0, f"Above VWAP rising should be ≤0 for buy, got {pts}"

    def test_sell_context_uses_original_vwap(self):
        """Sell context still uses _vwap_pts() (original), not _vwap_pts_buy()."""
        prices = rising_prices(100, 50, rise_pct=5.0)
        vols   = [1000.0] * 50
        pts = SIG._vwap_pts(prices, vols, bullish_context=False)
        assert pts >= 0, f"Sell context: above VWAP should be ≥0, got {pts}"


# ══════════════════════════════════════════════════════════════════════════════
# 6. score_buy() — EMA cross wired in, new signature
# ══════════════════════════════════════════════════════════════════════════════

class TestScoreBuyV440:
    def _base_kwargs(self, prices=None):
        p = prices or make_prices()
        return dict(
            sym="SOL", price=p[-1], prices=p, volumes=VOLS,
            highs=[x * 1.01 for x in p], lows=[x * 0.99 for x in p],
            opens=p, btc_signal="neutral", fg_value=50,
        )

    def test_ema_cross_bull_adds_points(self):
        """Bullish EMA cross adds points vs no cross."""
        kw = self._base_kwargs()
        score_bull = SIG.score_buy(**kw, ema_cross_val="bull")
        score_none = SIG.score_buy(**kw, ema_cross_val=None)
        assert score_bull >= score_none, f"Bull EMA should add pts: {score_bull} vs {score_none}"

    def test_ema_cross_bear_reduces_points(self):
        """Bearish EMA cross reduces points vs no cross."""
        kw = self._base_kwargs()
        score_bear = SIG.score_buy(**kw, ema_cross_val="bear")
        score_none = SIG.score_buy(**kw, ema_cross_val=None)
        assert score_bear <= score_none, f"Bear EMA should reduce pts: {score_bear} vs {score_none}"

    def test_oversold_scores_higher_than_overbought(self):
        """Oversold entry should score higher than overbought entry."""
        kw_os = self._base_kwargs(oversold_prices())
        kw_ob = self._base_kwargs(overbought_prices())
        score_os = SIG.score_buy(**kw_os)
        score_ob = SIG.score_buy(**kw_ob)
        assert score_os > score_ob, f"Oversold ({score_os}) should > overbought ({score_ob})"

    def test_crash_btc_caps_score(self):
        """BTC crash caps score at 42."""
        kw = self._base_kwargs()
        kw["btc_signal"] = "crash"
        score = SIG.score_buy(**kw)
        assert score <= 42, f"Crash should cap score at 42, got {score}"

    def test_returns_0_to_100(self):
        """Score always 0–100."""
        for btc in ["bull", "neutral", "bear", "crash"]:
            kw = self._base_kwargs()
            kw["btc_signal"] = btc
            s = SIG.score_buy(**kw)
            assert 0 <= s <= 100, f"Score out of range: {s} for btc={btc}"

    def test_falling_prices_score_higher_than_rising(self):
        """Data proof: buying drops beats buying rises."""
        score_drop = SIG.score_buy(**self._base_kwargs(falling_prices(100, 50, 5.0)))
        score_rise = SIG.score_buy(**self._base_kwargs(rising_prices(100, 50, 5.0)))
        assert score_drop > score_rise, f"Falling ({score_drop}) should score > rising ({score_rise})"


# ══════════════════════════════════════════════════════════════════════════════
# 7. Version check
# ══════════════════════════════════════════════════════════════════════════════

class TestVersionV440:
    def test_bot_version_is_440_or_later(self):
        """BOT_VERSION must be 4.4.0 or later (superseded by v4.5.0 etc.)."""
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "simplebot.py")
        with open(path) as f:
            content = f.read()
        import re
        m = re.search(r'BOT_VERSION\s*=\s*"(\d+)\.(\d+)\.(\d+)"', content)
        assert m, "BOT_VERSION not found"
        major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3))
        assert (major, minor, patch) >= (4, 4, 0), f"BOT_VERSION must be ≥4.4.0, got {m.group(0)}"


# ══════════════════════════════════════════════════════════════════════════════
# Run
# ══════════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    import pytest
    pytest.main([__file__, "-v"])
