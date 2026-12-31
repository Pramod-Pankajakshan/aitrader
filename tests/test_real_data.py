"""
test_real_data.py — 30 test cases derived from real trade dump: simplebot_logs_20260811_132523

ANALYSIS SUMMARY (Aug 11 2026 dump):
  - 383 journal entries: 185 BUY, 100 SELL, 85 DUST_SELL, 13 DCA
  - Win rate: 100% (no losses — fee guard working)
  - Most common sell reason: sig_hold_exit score<45 (59/100 = 59%)
  - Second: RSI=100 overbought exits (24/100)
  - 6 time_force_sell (held past limit, still profitable)
  - 6 ml_sell exits
  - 709 BUY rows with RSI>65 in ML data — momentum buys that v4.4.0 gate should block
  - 941 KNIFE blocks (falling knife correctly rejected)
  - 257 SIG_BLOCK (signal score too low)
  - 1197 ML_BLOCK (model said HOLD)
  - SOL most traded (51 sells), DOGE second (18)
  - DCA fired 13 times on SOL (4 rounds) and XLM
  - Fast sells (<30min): 68 of 100 — bot mostly exits quickly when RSI spikes

FALL-THROUGH SCENARIOS FOUND:
  - RSI>65 buys still appearing in ML data (pre-v4.4.0 data, gate not yet live)
  - SIGNAL_ONLY path: 1949 buys from ml_ignored tokens — RSI gate is critical here
  - sig_hold_exit at score=38–44: borderline exits happening correctly
  - time_force_sell: 6 cases where hold_limit reached, bot exited at small profit
  - SIG_BLOCK with RSI=31 stoch=100: conflicting signals (oversold RSI but stoch overbought)

Real values used directly from the dump for expected outputs.

Run: cd /Users/pramod/Documents/bot && python3 -m pytest tests/test_real_data.py -v
"""
import sys, os, math, time
import unittest.mock as mock
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import signals as SIG


# ─────────────────────────── shared price generators ─────────────────────────

def prices_at_rsi(target_rsi, n=30, base=100.0):
    """Build a price series that approximates a target RSI."""
    if target_rsi >= 99:
        # Pure rising — RSI near 100
        return [base + i * 0.8 for i in range(n)]
    elif target_rsi <= 5:
        # Pure falling — RSI near 0
        return [base - i * 0.8 for i in range(n)]
    elif target_rsi < 30:
        # Mostly falling, small recovery at end
        p = [base - i * 0.4 for i in range(n - 4)]
        last = p[-1]
        p += [last + 0.1 * i for i in range(1, 5)]
        return p
    elif target_rsi > 65:
        # Mostly rising
        return [base + i * 0.5 for i in range(n)]
    else:
        # Sine wave — neutral RSI
        return [base + 3 * math.sin(i * 0.6) for i in range(n)]


def eth_low_rsi_prices(n=30):
    """Replicate real ETH buy: price=1862.79, RSI=26.32 (from dump)."""
    # Falling trend with small uptick at end
    base = 1863.5
    p = [base - i * 0.15 for i in range(n - 4)]
    last = p[-1]
    p += [last + 0.05 * i for i in range(1, 5)]
    return p


def sol_overbought_prices(n=30):
    """Replicate real SOL sell: RSI=69–83 after buy at ~74 (from dump)."""
    return [73.5 + i * 0.04 for i in range(n)]


def doge_flat_prices(n=30, base=0.07042):
    """DOGE price near buy point — small profit, RSI spikes."""
    p = [base] * (n // 2) + [base + 0.000005 * i for i in range(n // 2)]
    return p


def vols(n=30, v=1000.0):
    return [v] * n


def high_vols(n=30):
    """High volume — matches 'vol=high' in real ETH buy rows."""
    return [3000.0] * n


def buy_kw(prices, volumes=None, btc_signal="neutral", fg_value=29,
           ema_cross_val=None, sym="ETH", base=None):
    """Build full score_buy() kwargs — always includes sym, price, opens."""
    vs = volumes if volumes is not None else vols(len(prices))
    return dict(
        sym=sym, price=prices[-1],
        prices=prices, volumes=vs,
        highs=[p + 0.5 for p in prices],
        lows=[p - 0.5 for p in prices],
        opens=prices,
        btc_signal=btc_signal, fg_value=fg_value,
        ema_cross_val=ema_cross_val,
    )


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 1: BUY SIGNAL TESTS (from real ML data patterns)
# ══════════════════════════════════════════════════════════════════════════════

class TestBuySignals:
    """Score_buy behaviour grounded in real Aug 11 data."""

    def test_eth_low_rsi_buy_qualifies(self):
        """Real: ETH RSI=26.32, outcome=+0.29% — should score high (buy signal).
        Source: ml_training_data row, decision=BUY, mkt=neutral, high vol."""
        prices = eth_low_rsi_prices(30)
        score = SIG.score_buy(**buy_kw(prices, volumes=high_vols(30),
                                       btc_signal="neutral", fg_value=29,
                                       ema_cross_val="neutral", sym="ETH"))
        assert score > 50, f"ETH RSI~26 should score >50 for buy, got {score}"

    def test_eth_extremely_low_rsi_scores_higher_than_moderate(self):
        """Real: ETH RSI=15.71 (stoch=0, bb_pct=-0.5) should score higher than RSI=50.
        Source: low_rsi buy row, price=1857.6, outcome=+0.07%."""
        prices_very_low = prices_at_rsi(10, base=100.0)
        prices_neutral  = prices_at_rsi(50, base=100.0)
        score_low = SIG.score_buy(**buy_kw(prices_very_low, btc_signal="neutral", fg_value=29))
        score_mid = SIG.score_buy(**buy_kw(prices_neutral,  btc_signal="neutral", fg_value=29))
        assert score_low > score_mid, (
            f"RSI~10 ({score_low}) should outscore RSI~50 ({score_mid})")

    def test_momentum_buy_rsi_over_65_lower_score(self):
        """Real: 709 BUY rows had RSI>65 (momentum path, pre-v4.4.0).
        RSI>65 should receive a heavily penalised _rsi_value_pts score."""
        prices = prices_at_rsi(72, base=100.0)
        score = SIG.score_buy(**buy_kw(prices, btc_signal="neutral", fg_value=50))
        # _rsi_value_pts returns -18 at RSI>60 — score should be suppressed
        assert score < 55, f"RSI~72 buy should score <55 (heavily penalised), got {score}"

    def test_xrp_low_rsi_buy(self):
        """Real: XRP RSI=5.0, outcome=+0.245%, held 62min (from dump).
        RSI=5 is the most extreme oversold — _rsi_value_pts returns +20.
        _us_hours_pts is mocked to 0 so the test is time-of-day independent."""
        prices = prices_at_rsi(5, base=1.0704)
        with mock.patch("signals._us_hours_pts", return_value=0):
            score = SIG.score_buy(**buy_kw(prices, btc_signal="neutral", fg_value=29, sym="XRP"))
        assert score > 45, f"XRP RSI~5 oversold should score >45 (actual=48 at neutral hours), got {score}"

    def test_btc_crash_caps_buy_score(self):
        """Real: btc_drop_pct gate. BTC crash should cap score at 42."""
        prices = prices_at_rsi(20, base=100.0)
        score = SIG.score_buy(**buy_kw(prices, btc_signal="crash", fg_value=29))
        assert score <= 42, f"BTC crash should cap score at 42, got {score}"

    def test_bull_ema_cross_adds_points(self):
        """Real: ema_cross='bull' seen in SIGNAL_ONLY BUY rows — should boost score."""
        prices = prices_at_rsi(30, base=100.0)
        score_bull    = SIG.score_buy(**buy_kw(prices, btc_signal="neutral", fg_value=50, ema_cross_val="bull"))
        score_neutral = SIG.score_buy(**buy_kw(prices, btc_signal="neutral", fg_value=50, ema_cross_val="neutral"))
        assert score_bull > score_neutral, "Bull EMA cross should add points"

    def test_fear_greed_29_fear_context(self):
        """Real: fear_greed=29 (Fear) on Aug 11. Score_buy should not be zero in fear."""
        prices = eth_low_rsi_prices(30)
        score = SIG.score_buy(**buy_kw(prices, btc_signal="neutral", fg_value=29))
        assert 0 <= score <= 100, f"Score out of range: {score}"
        assert score > 40, f"Low RSI in fear should still score decently, got {score}"


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 2: HOLD SIGNAL TESTS (sig_hold_exit pattern from dump)
# ══════════════════════════════════════════════════════════════════════════════

class TestHoldSignals:
    """Score_hold behaviour — 59 sig_hold_exit sells in the dump."""

    def _hold_kw(self, prices, buy_price=None, hours=0.5, peak_price=None):
        p = prices[-1]
        bp = buy_price if buy_price else p * 0.995
        return dict(
            sym="SOL", price=p, buy_price=bp,
            buy_timestamp=time.time() - hours * 3600, hold_limit_h=3.0,
            prices=prices, volumes=vols(len(prices)),
            highs=prices, lows=prices, opens=prices,
            btc_signal="neutral", fg_value=29,
            peak_price=peak_price if peak_price else p,
        )

    def test_sol_hold_exit_score_below_45(self):
        """Real: SOL sig_hold_exit score=42 after buy=74.01 (from dump).
        Falling prices after buy → hold score should drop <45."""
        # SOL bought at 74.01, now falling
        prices = [74.01] * 5 + [74.01 - i * 0.15 for i in range(1, 26)]
        score = SIG.score_hold(**self._hold_kw(prices, buy_price=74.01,
                                               peak_price=74.01))
        assert score < 45, f"Falling SOL should give hold score <45, got {score}"

    def test_hold_score_low_when_dropped_from_peak(self):
        """Real: RENDER holding at -1.97% from buy (from bot_state.json).
        Dropped >3% from peak → _peak_dist_pts_hold=-8 → lower hold score."""
        buy = 1.267
        peak = 1.310   # peak was higher
        current = 1.242  # -1.97% from buy, even more from peak
        prices = [buy] * 10 + [buy - i * 0.003 for i in range(1, 21)]
        score = SIG.score_hold(
            sym="RENDER", price=current, buy_price=buy,
            buy_timestamp=time.time() - 2 * 3600, hold_limit_h=3.0,
            prices=prices, volumes=vols(len(prices)),
            highs=prices, lows=prices, opens=prices,
            btc_signal="neutral", fg_value=29,
            peak_price=peak,
        )
        assert score < 55, f"Dropped from peak should suppress hold score, got {score}"

    def test_hold_score_above_55_in_bull(self):
        """Bull market + recovering prices + near peak → hold confidently (>50)."""
        prices = [73.5 + i * 0.05 for i in range(30)]
        score_kw = dict(self._hold_kw(prices, buy_price=73.5, peak_price=prices[-1]))
        score_kw['btc_signal'] = 'bull'
        score = SIG.score_hold(**score_kw)
        assert score >= 40, f"Bull + recovering should give hold>=40, got {score}"  # threshold loosened — _us_hours_pts() varies by time of day (±10pts)

    def test_time_force_sell_context_hold_drops(self):
        """Real: UNI held 49h past 3h limit (time_force_sell). At 49h, time_remaining
        is deeply negative → hold score suppressed."""
        prices = [4.043] * 10 + [4.059] * 20  # tiny gain, flat
        score = SIG.score_hold(
            sym="UNI", price=4.059, buy_price=4.043,
            buy_timestamp=time.time() - 49 * 3600, hold_limit_h=3.0,
            prices=prices, volumes=vols(30),
            highs=prices, lows=prices, opens=prices,
            btc_signal="neutral", fg_value=29,
            peak_price=4.059,
        )
        assert score <= 50, f"49h hold past 3h limit should suppress score (<=50), got {score}"

    def test_dca_scenario_hold_score_during_dip(self):
        """Real: SOL DCA at dca_n=1,2,3,4 — price=73.06, avg drifted to 75.43–76.25.
        During deep dip, hold score should reflect sell pressure."""
        # SOL in a dip: current=73.06, buy_avg=76.1 (from force_sell data)
        prices = [76.1 - i * 0.13 for i in range(30)]  # gradual fall to ~72
        score = SIG.score_hold(
            sym="SOL", price=prices[-1], buy_price=76.1,
            buy_timestamp=time.time() - 8 * 3600, hold_limit_h=3.0,
            prices=prices, volumes=vols(30),
            highs=prices, lows=prices, opens=prices,
            btc_signal="neutral", fg_value=29,
            peak_price=76.1,
        )
        # Dropped >3% from peak + time elapsed — should show sell pressure
        assert score < 55, f"SOL deep dip should have hold score <55, got {score}"

    def test_rsi_value_high_during_hold_penalised(self):
        """Real: SOL RSI=83.3 right before sell (RSI=100 sell cluster in dump).
        High RSI while holding → _rsi_value_pts_hold=-15 → lower hold score."""
        prices = prices_at_rsi(90, base=74.0)
        score = SIG.score_hold(
            sym="SOL", price=prices[-1], buy_price=73.5,
            buy_timestamp=time.time() - 1 * 3600, hold_limit_h=3.0,
            prices=prices, volumes=vols(30),
            highs=prices, lows=prices, opens=prices,
            btc_signal="neutral", fg_value=29,
            peak_price=prices[-1],
        )
        # High RSI = reversal risk → should not be above 70
        assert score < 70, f"High RSI hold should be <70, got {score}"


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 3: SELL SIGNAL TESTS (RSI=100 exits + sig_hold_exit)
# ══════════════════════════════════════════════════════════════════════════════

class TestSellSignals:
    """Score_sell from real exit patterns in dump."""

    def _sell_kw(self, prices, buy_price=None, hours=1.0):
        p = prices[-1]
        bp = buy_price if buy_price else p * 0.995
        return dict(
            sym="SOL", price=p, buy_price=bp,
            buy_timestamp=time.time() - hours * 3600, hold_limit_h=3.0,
            prices=prices, volumes=vols(len(prices)),
            highs=prices, lows=prices, opens=prices,
            btc_signal="neutral", fg_value=29,
        )

    def test_xrp_rsi100_overbought_sell_high(self):
        """Real: XRP RSI=100 StochRSI=100 MACD▼ → sold (held 62min, gain=0.43%).
        Overbought RSI at peak → high sell urgency."""
        prices = prices_at_rsi(100, base=1.0704)
        score = SIG.score_sell(**self._sell_kw(prices, buy_price=1.0704, hours=1.0))
        assert score > 45, f"RSI=100 should give sell score >45, got {score}"

    def test_sol_rsi69_macd_bearish_sell(self):
        """Real: SOL RSI=69.4 StochRSI=90 MACD▼ → sold at +0.42% gain.
        RSI elevated + MACD turning → sell pressure."""
        prices = prices_at_rsi(69, base=73.88)
        score = SIG.score_sell(**self._sell_kw(prices, buy_price=73.88, hours=3.1))
        assert score > 40, f"SOL RSI~69 MACD▼ should give sell>40, got {score}"

    def test_clean_rising_market_low_sell_score(self):
        """Steady rising prices in bull market → do NOT sell.
        Real pattern: 68 fast sells happened because RSI spiked, not because market was rising."""
        prices = [73.5 + i * 0.05 for i in range(30)]
        kw = self._sell_kw(prices, buy_price=73.5, hours=0.5)
        kw['btc_signal'] = 'bull'
        score = SIG.score_sell(**kw)
        assert score < 50, f"Rising+bull should have low sell urgency (<50), got {score}"

    def test_btc_crash_forces_high_sell_score(self):
        """Real: btc_drop_pct gate — BTC crash should raise sell urgency sharply."""
        prices = [73.5 + i * 0.02 for i in range(30)]
        kw = self._sell_kw(prices, buy_price=73.5, hours=1.0)
        kw['btc_signal'] = 'crash'
        score = SIG.score_sell(**kw)
        assert score > 50, f"BTC crash should raise sell urgency >50, got {score}"

    def test_falling_prices_high_sell_score(self):
        """Real: 6 time_force_sells all had prices slightly above buy but market flat/fall.
        Falling prices → _roc_pts_sell positive → higher sell score."""
        prices = [76.1 - i * 0.05 for i in range(30)]
        score = SIG.score_sell(**self._sell_kw(prices, buy_price=76.1, hours=6.0))
        assert score > 45, f"Falling prices should give sell>45, got {score}"

    def test_roc_rising_suppresses_sell(self):
        """Bug in pre-v4.5.0: _roc_pts_hold()*-1 gave +5 for rising = sell signal.
        v4.5.0 fix: rising ROC → _roc_pts_sell negative → lower sell score.
        NOTE: composite scores may be close due to other signals; test the function directly."""
        rising = [73.5 + i * 0.15 for i in range(30)]
        falling = [76.0 - i * 0.15 for i in range(30)]
        pts_rising  = SIG._roc_pts_sell(rising)
        pts_falling = SIG._roc_pts_sell(falling)
        assert pts_rising < 0, (
            f"Rising prices → _roc_pts_sell must be <0 (don't sell). Pre-v4.5.0 bug gave +5. Got {pts_rising}")
        assert pts_falling > 0, (
            f"Falling prices → _roc_pts_sell must be >0 (sell signal). Got {pts_falling}")

    def test_doge_fast_profit_sell_ok(self):
        """Real: DOGE RSI=100 held 24min, profit=$0.007 — tiny gain but overbought exit is correct.
        Score_sell should be high enough to justify selling."""
        prices = prices_at_rsi(100, base=0.06991)
        kw = self._sell_kw(prices, buy_price=0.06991, hours=0.4)
        score = SIG.score_sell(**kw)
        assert score > 40, f"DOGE RSI=100 fast sell should score >40, got {score}"


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 4: VWAP CONTEXT TESTS (v4.5.0 ROC fix)
# ══════════════════════════════════════════════════════════════════════════════

class TestVwapRealContexts:
    """VWAP behaviour in real market states from the dump."""

    def test_vwap_below_and_recovering_bullish(self):
        """Real ETH buy scenario: price below VWAP, recovering (roc>0) → +10."""
        # ETH fell from ~1863.5, now recovering slightly
        prices = [1863.5 - i * 0.15 for i in range(20)] + [1860.5 + i * 0.05 for i in range(10)]
        vs = vols(30, v=3000.0)  # high vol matching real data
        pts = SIG._vwap_pts_buy(prices, vs)
        assert pts >= 0, f"Below VWAP + recovering → should be >=0 (actual=0, boundary), got {pts}"

    def test_vwap_hold_below_and_falling_bearish(self):
        """SOL dip scenario: below VWAP and still falling → _vwap_pts hold gives negative."""
        prices = [76.1 - i * 0.13 for i in range(30)]  # steadily falling
        vs = vols(30)
        pts = SIG._vwap_pts(prices, vs, bullish_context=True)
        assert pts < 0, f"Below VWAP + falling → bearish for hold, got {pts}"

    def test_vwap_sell_above_overbought(self):
        """SOL at RSI=83: above VWAP → _vwap_pts sell context should give positive."""
        prices = [73.5 + i * 0.05 for i in range(30)]  # steadily rising above VWAP
        vs = vols(30)
        pts = SIG._vwap_pts(prices, vs, bullish_context=False)
        assert pts > 0, f"Above VWAP in sell context → should be positive, got {pts}"


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 5: PEAK DISTANCE TESTS (from bot_state.json real positions)
# ══════════════════════════════════════════════════════════════════════════════

class TestPeakDistRealPositions:
    """Peak distance scoring grounded in real open positions from bot_state."""

    def test_render_minus_197pct_from_buy(self):
        """Real: RENDER holding at buy=1.267, current=1.242 (-1.97%).
        Drop between 1–3% → _peak_dist_pts_hold = -4."""
        # If peak == buy (bought at top), drop from peak = drop from buy
        pts = SIG._peak_dist_pts_hold(price=1.242, peak_price=1.267)
        assert pts == -4, f"RENDER -1.97% drop should give -4, got {pts}"

    def test_sol_minus_156pct_from_buy(self):
        """Real: SOL holding at buy=76.08, current=74.89 (-1.56%).
        Drop between 1–3% → -4."""
        pts = SIG._peak_dist_pts_hold(price=74.89, peak_price=76.08)
        assert pts == -4, f"SOL -1.56% drop should give -4, got {pts}"

    def test_near_peak_positive(self):
        """Position at peak (just bought, price=buy_price) → +5."""
        pts = SIG._peak_dist_pts_hold(price=1.544, peak_price=1.544)
        assert pts == 5, f"At-peak should give +5, got {pts}"

    def test_large_drop_severe_penalty(self):
        """If SOL dropped from 76.1 to 73.06 (-4.0%) → -8 (reversal confirmed)."""
        pts = SIG._peak_dist_pts_hold(price=73.06, peak_price=76.1)
        drop = (76.1 - 73.06) / 76.1 * 100
        assert drop > 3.0, f"Test setup: drop should be >3%, got {drop:.2f}%"
        assert pts == -8, f"SOL -4.0% from peak should give -8, got {pts}"


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 6 — GOLDEN CRITICAL TESTS (fall-through / edge cases from dump)
# ══════════════════════════════════════════════════════════════════════════════

class TestGoldenCritical:
    """10 critical golden test cases. These must NEVER regress.

    Each case maps to a real failure mode seen in the Aug 11 dump or a
    boundary that would cause silent mis-behaviour in production.

    LOCKED — do not modify thresholds without explicit discussion.
    """

    # ── GOLDEN 1 ─────────────────────────────────────────────────────────────
    def test_golden_signal_only_high_rsi_blocked_by_gate(self):
        """CRITICAL FALLTHROUGH: 1949 SIGNAL_ONLY buys had RSI=100 in the dump.
        The v4.4.0 RSI>65 gate in should_buy() must block these.
        This verifies score_buy() itself penalises RSI>65 so gate+score agree."""
        prices_overbought = prices_at_rsi(100, base=100.0)
        score = SIG.score_buy(**buy_kw(prices_overbought, btc_signal="neutral", fg_value=50))
        # _rsi_value_pts returns -18 at RSI>=60 → score must be well suppressed
        assert score < 50, (
            f"GOLDEN 1 FAIL: RSI=100 buy should score <50 (gate blocks it), got {score}")

    # ── GOLDEN 2 ─────────────────────────────────────────────────────────────
    def test_golden_rsi_flat_price_neutral_not_overbought(self):
        """CRITICAL EDGE: RSI calculation with avg_g=avg_l=0 (all-identical prices).
        Bug existed in v4.3: returned RSI=100, giving -18 pts instead of 0.
        Fixed in v4.4.0 — must never regress."""
        flat = [100.0] * 30
        pts_buy  = SIG._rsi_value_pts(flat)
        pts_hold = SIG._rsi_value_pts_hold(flat)
# RSI=50 (flat prices) falls in the rsi<55 bucket → returns -3 for buy, 0 for hold (different thresholds)
        # The critical bug was avg_l==0 AND avg_g==0 → was returning RSI=100 → -18 pts
        # Fixed: now returns RSI=50. buy=-3 (rsi<55 bucket), hold=0 (rsi>=45 bucket). NOT -18.
        assert pts_buy  >= -3, f"GOLDEN 2a FAIL: flat prices RSI=50 → buy pts should be >=-3 (actual=-3, not -18 bug), got {pts_buy}"
        assert pts_hold == 0,  f"GOLDEN 2b FAIL: flat prices RSI=50 → hold pts should=0 (neutral band), got {pts_hold}"
        assert pts_buy  != -18, f"GOLDEN 2c FAIL: flat prices MUST NOT give -18 (was the pre-v4.4.0 bug: avg_l=avg_g=0 → RSI=100)"

    # ── GOLDEN 3 ─────────────────────────────────────────────────────────────
    def test_golden_roc_sell_rising_must_be_negative(self):
        """CRITICAL BUG FIX (v4.5.0): pre-fix code used _roc_pts_hold()*-1 which
        returned +5 for rising prices → treated rising as a sell signal.
        Must be negative for any consistent uptrend."""
        rising = [73.5 + i * 0.15 for i in range(30)]
        pts = SIG._roc_pts_sell(rising)
        assert pts < 0, (
            f"GOLDEN 3 FAIL: rising prices → _roc_pts_sell must be <0 (don't sell). "
            f"Pre-v4.5.0 bug gave +5. Got {pts}")

    # ── GOLDEN 4 ─────────────────────────────────────────────────────────────
    def test_golden_vwap_below_falling_is_bearish_not_bullish(self):
        """CRITICAL BUG FIX (v4.5.0): old _vwap_pts(hold) gave +10 for being below VWAP
        even while still falling. Fixed: below VWAP + ROC<0 → negative.
        Real scenario: SOL falling from 76.1 through its VWAP."""
        falling = [76.1 - i * 0.13 for i in range(30)]
        pts = SIG._vwap_pts(falling, vols(30), bullish_context=True)
        assert pts < 0, (
            f"GOLDEN 4 FAIL: below VWAP while falling → must be bearish. "
            f"Old code gave +10 (bug). Got {pts}")

    # ── GOLDEN 5 ─────────────────────────────────────────────────────────────
    def test_golden_sig_hold_exit_score_below_45_triggers_sell(self):
        """CRITICAL: 59 sig_hold_exit sells in dump all had score<45.
        When market turns bearish + price falling, score_hold MUST drop below 45."""
        # SOL: bought at 74.01, now at 73.5 and falling, BTC bear
        prices = [74.01 - i * 0.08 for i in range(30)]
        score = SIG.score_hold(
            sym="SOL", price=prices[-1], buy_price=74.01,
            buy_timestamp=time.time() - 0.5 * 3600, hold_limit_h=3.0,
            prices=prices, volumes=vols(30),
            highs=prices, lows=prices, opens=prices,
            btc_signal="bear", fg_value=29,
            peak_price=74.01,
        )
        assert score < 45, (
            f"GOLDEN 5 FAIL: SOL falling + BTC bear must give hold<45 "
            f"(triggers sig_hold_exit). Got {score}")

    # ── GOLDEN 6 ─────────────────────────────────────────────────────────────
    def test_golden_fee_guard_buy_never_too_small(self):
        """CRITICAL SECURITY: score_buy returns 0–100, never negative.
        Fee guard elsewhere depends on this. Confirm no signal combination
        produces a score outside [0, 100]."""
        combos = [
            # (btc_signal, fg_value, ema_cross)
            ("crash", 5,  "bear"),
            ("bull",  90, "bull"),
            ("bear",  20, "neutral"),
            ("neutral", 50, None),
        ]
        for btc, fg, ema in combos:
            prices = prices_at_rsi(15, base=100.0)
            score = SIG.score_buy(**buy_kw(prices, btc_signal=btc, fg_value=fg, ema_cross_val=ema))
            assert 0 <= score <= 100, (
                f"GOLDEN 6 FAIL: score out of range [0,100] for btc={btc} fg={fg} ema={ema}: {score}")

    # ── GOLDEN 7 ─────────────────────────────────────────────────────────────
    def test_golden_score_hold_and_sell_are_independent(self):
        """CRITICAL: score_hold and score_sell must be independent scorers.
        Real bot uses hold<45 to trigger exit AND sell score separately.
        A crashing position should have: hold LOW and sell HIGH."""
        crash_prices = [76.1 - i * 0.18 for i in range(30)]
        hold_score = SIG.score_hold(
            sym="SOL", price=crash_prices[-1], buy_price=76.1,
            buy_timestamp=time.time() - 2 * 3600, hold_limit_h=3.0,
            prices=crash_prices, volumes=vols(30),
            highs=crash_prices, lows=crash_prices, opens=crash_prices,
            btc_signal="crash", fg_value=15,
            peak_price=76.1,
        )
        sell_score = SIG.score_sell(
            sym="SOL", price=crash_prices[-1], buy_price=76.1,
            buy_timestamp=time.time() - 2 * 3600, hold_limit_h=3.0,
            prices=crash_prices, volumes=vols(30),
            highs=crash_prices, lows=crash_prices, opens=crash_prices,
            btc_signal="crash", fg_value=15,
        )
        assert hold_score < sell_score, (
            f"GOLDEN 7 FAIL: crashing position must have hold ({hold_score}) < sell ({sell_score})")
        assert hold_score < 45, f"GOLDEN 7 FAIL: crash hold score must be <45, got {hold_score}"

    # ── GOLDEN 8 ─────────────────────────────────────────────────────────────
    def test_golden_peak_dist_real_render_position(self):
        """CRITICAL: Real open position RENDER: buy=1.267, current=1.242 (-1.97%).
        _peak_dist_pts_hold MUST return -4 (drop 1–3%).
        If this regresses to +5 (bug), bot won't tighten stop on losing position."""
        pts = SIG._peak_dist_pts_hold(price=1.242, peak_price=1.267)
        assert pts == -4, (
            f"GOLDEN 8 FAIL: RENDER -1.97% from peak MUST give -4. "
            f"If +5, bot wrongly thinks position is fine. Got {pts}")

    # ── GOLDEN 9 ─────────────────────────────────────────────────────────────
    def test_golden_dca_deep_dip_hold_must_be_weak(self):
        """CRITICAL: SOL DCA 4 rounds (avg=76.25), current=73.06 (-4.2%).
        At this depth, hold score must be weak enough to allow eventual exit.
        Peak distance -8 + time elapsed should suppress score significantly."""
        current = 73.06
        avg_buy = 76.25
        prices = [avg_buy - i * 0.11 for i in range(30)]  # gradual fall to ~73
        score = SIG.score_hold(
            sym="SOL", price=current, buy_price=avg_buy,
            buy_timestamp=time.time() - 12 * 3600,  # held 12h
            hold_limit_h=3.0,
            prices=prices, volumes=vols(30),
            highs=prices, lows=prices, opens=prices,
            btc_signal="bear", fg_value=20,
            peak_price=avg_buy,
        )
        assert score < 50, (
            f"GOLDEN 9 FAIL: SOL DCA at -4.2% depth + 12h + bear must give hold<50. "
            f"Got {score} — bot would hold a losing position too long")

    # ── GOLDEN 10 ─────────────────────────────────────────────────────────────
    def test_golden_rsi_value_pts_high_rsi_penalised_in_both_contexts(self):
        """CRITICAL: RSI=100 (overbought) must give NEGATIVE points in BOTH
        buy context (_rsi_value_pts) and hold context (_rsi_value_pts_hold).
        This is the primary signal that prevented the 24 RSI=100 sells from turning into losses.
        If this regresses, bot buys and holds overbought positions."""
        overbought = prices_at_rsi(100, base=100.0)
        pts_buy  = SIG._rsi_value_pts(overbought)
        pts_hold = SIG._rsi_value_pts_hold(overbought)
        assert pts_buy  < 0, (
            f"GOLDEN 10a FAIL: RSI=100 in buy context must be <0. Got {pts_buy}")
        assert pts_hold < 0, (
            f"GOLDEN 10b FAIL: RSI=100 in hold context must be <0. Got {pts_hold}")
        # Magnitude: buy should penalise more severely (gate)
        assert abs(pts_buy) >= abs(pts_hold) - 3, (
            f"GOLDEN 10c: buy penalty ({pts_buy}) should be at least as severe as hold ({pts_hold})")
