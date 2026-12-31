#!/usr/bin/env python3
"""
signals.py — Buy / Hold / Sell signal engine for SimpleBot v4.3+
═══════════════════════════════════════════════════════════════════
Provides three scorers (0–100) used in simplebot.py:

  score_buy(...)   → should I enter this trade?         >65 full, 50-65 half, <50 skip
  score_hold(...)  → is the environment still good?     >65 hold, 45-65 tighten, <45 sell
  score_sell(...)  → is NOW the best moment to exit?    >65 sell now, 40-65 watch, <40 hold

Point weights (unequal — see WEIGHTS block):
  BTC signal      ±20   (single biggest alt driver)
  ATR             ±15   (can target be reached?)
  ROC             ±12   (momentum accelerating or dying?)
  Volume          ±12   (fuel behind the move)
  RSI divergence  ±10   (reversal warning)
  VWAP            ±10   (buyers vs sellers in control)
  BB width        ±8    (volatility context)
  Funding rate    ±8    (directional pressure)
  Open interest   ±7    (new money or noise?)
  Order book      ±7    (walls above/below)
  US hours        ±6    (activity multiplier)
  F&G trend       ±5    (sentiment direction)
  BTC dominance   ±5    (alt-season context)
  Time remaining  ±4    (urgency — hold/sell only)

  Sell-specific extras:
  Candle pattern  ±12   (shooting star / hammer)
  Peak distance   ±10   (dropped from peak = reversing)
  Time consumed   ±8    (% of hold window used)
  RSI speed       ±10   (overbought fast = sharp reversal)

Total max: ±133  →  normalised to 0–100
"""

import json
import math
import urllib.request
from datetime import datetime, timezone, timedelta

# ─── Optional cache for slow API calls ────────────────────────────────────────
_cache = {}   # key → (value, expiry_ts)
_CACHE_TTL = 60   # seconds


def _cached(key, fn, ttl=_CACHE_TTL):
    import time
    entry = _cache.get(key)
    if entry and time.time() < entry[1]:
        return entry[0]
    val = fn()
    _cache[key] = (val, time.time() + ttl)
    return val


# ══════════════════════════════════════════════════════════════════════════════
#  TECHNICAL INDICATORS
# ══════════════════════════════════════════════════════════════════════════════

def compute_atr(highs, lows, closes, period=14):
    """
    Average True Range over `period` bars.
    Returns 0.0 if insufficient data.
    """
    n = len(closes)
    if n < period + 1 or len(highs) < n or len(lows) < n:
        return 0.0
    trs = []
    for i in range(1, n):
        tr = max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i]  - closes[i - 1]),
        )
        trs.append(tr)
    return sum(trs[-period:]) / period


def compute_roc(prices, period=10):
    """
    Rate of Change as %.  Positive = up, negative = down.
    Returns 0.0 if insufficient data.
    """
    if len(prices) < period + 1:
        return 0.0
    base = prices[-(period + 1)]
    if base == 0:
        return 0.0
    return (prices[-1] - base) / base * 100


def compute_vwap(prices, volumes):
    """
    Volume Weighted Average Price.
    Returns prices[-1] if only one bar.
    """
    if not prices:
        return 0.0
    if len(prices) == 1:
        return float(prices[0])
    n   = min(len(prices), len(volumes))
    num = sum(prices[i] * volumes[i] for i in range(n))
    den = sum(volumes[:n])
    return num / den if den > 0 else prices[-1]


def compute_bb_width(prices, period=20):
    """
    Bollinger Band width as % of the middle band.
    Returns 0.0 if insufficient data.
    """
    if len(prices) < period:
        return 0.0
    window = prices[-period:]
    mid    = sum(window) / period
    if mid == 0:
        return 0.0
    variance = sum((p - mid) ** 2 for p in window) / period
    std  = math.sqrt(variance)
    upper = mid + 2 * std
    lower = mid - 2 * std
    return (upper - lower) / mid * 100


def _compute_rsi_raw(prices, period=14):
    """Returns RSI values for the full price series (list of floats)."""
    if len(prices) < period + 1:
        return []
    rsis = []
    deltas = [prices[i] - prices[i-1] for i in range(1, len(prices))]
    gains  = [max(d, 0) for d in deltas]
    losses = [max(-d, 0) for d in deltas]
    avg_g  = sum(gains[:period])  / period
    avg_l  = sum(losses[:period]) / period
    for i in range(period, len(deltas)):
        avg_g = (avg_g * (period - 1) + gains[i])  / period
        avg_l = (avg_l * (period - 1) + losses[i]) / period
        rs    = avg_g / avg_l if avg_l > 0 else 100
        rsis.append(100 - 100 / (1 + rs))
    return rsis


def compute_rsi_divergence(prices, period=14):
    """
    Detect divergence by comparing momentum (slope) in the two halves of the series.
    Bullish  = fast drop then slow drip   (momentum improving while price still falling)
    Bearish  = fast rise then slow grind  (momentum fading while price still rising)
    Returns: 'bullish', 'bearish', or 'none'
    """
    if len(prices) < period * 3:
        return "none"

    mid = len(prices) // 2
    p1  = prices[:mid]
    p2  = prices[mid:]

    if len(p1) < 2 or len(p2) < 2:
        return "none"

    # Slope (price change per bar) in each half
    roc1 = (p1[-1] - p1[0]) / len(p1)
    roc2 = (p2[-1] - p2[0]) / len(p2)

    # Bullish divergence: dropped fast in first half, then much slower in second half
    if roc1 < -0.2 and roc2 > roc1 * 0.3:
        return "bullish"

    # Bearish divergence: rose fast in first half, then much slower in second half
    if roc1 > 0.2 and roc2 < roc1 * 0.3:
        return "bearish"

    return "none"


def detect_candle_pattern(opens, highs, lows, closes):
    """
    Detect pattern in the LAST candle.
    Returns: 'hammer', 'shooting_star', 'doji', or 'none'

    Hammer:        body in upper 1/3, lower wick >= 2× body
    Shooting star: body in lower 1/3, upper wick >= 2× body
    Doji:          body < 10% of total range
    """
    if len(closes) < 2:
        return "none"

    o = opens[-1];  h = highs[-1]
    l = lows[-1];   c = closes[-1]

    total_range = h - l
    if total_range < 1e-10:
        return "none"

    body        = abs(c - o)
    body_top    = max(c, o)
    body_bottom = min(c, o)
    upper_wick  = h - body_top
    lower_wick  = body_bottom - l

    # Hammer: long lower wick (>= 2× body), small upper wick, body in upper 40%
    # (check before doji so small-body hammers aren't swallowed by doji rule)
    if (lower_wick >= body * 2.0
            and upper_wick < total_range * 0.15
            and body_bottom >= l + total_range * 0.60):
        return "hammer"

    # Shooting star: long upper wick (>= 2× body), small lower wick, body in lower 40%
    if (upper_wick >= body * 2.0
            and lower_wick < total_range * 0.15
            and body_top <= l + total_range * 0.40):
        return "shooting_star"

    # Doji: body is very small but non-zero (real indecision candle)
    if body > 0 and body < total_range * 0.10:
        return "doji"

    return "none"


def us_market_hours(dt=None):
    """
    Returns True if dt falls within US stock market hours (Mon–Fri, 9:30–16:00 ET).
    dt should be a timezone-aware datetime. Defaults to now (UTC).
    """
    if dt is None:
        dt = datetime.now(timezone.utc)

    et_offset = timezone(timedelta(hours=-4))   # EDT (summer). Close enough.
    et = dt.astimezone(et_offset)

    if et.weekday() >= 5:          # Saturday=5, Sunday=6
        return False

    open_time  = et.replace(hour=9,  minute=30, second=0, microsecond=0)
    close_time = et.replace(hour=16, minute=0,  second=0, microsecond=0)
    return open_time <= et <= close_time


# ══════════════════════════════════════════════════════════════════════════════
#  API HELPERS  (Binance + CoinGecko)
# ══════════════════════════════════════════════════════════════════════════════

_BINANCE_FAPI = "https://fapi.binance.com"
_COINGECKO    = "https://api.coingecko.com/api/v3"


def _get(url, timeout=5):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return json.loads(r.read())
    except Exception:
        return None


def fetch_funding_rate(pair):
    """
    Latest funding rate for a Binance perpetual futures pair.
    Negative = shorts paying longs (bullish pressure).
    Returns float or None on failure.
    """
    def _fetch():
        data = _get(f"{_BINANCE_FAPI}/fapi/v1/fundingRate?symbol={pair}&limit=1")
        if data and isinstance(data, list) and data:
            return float(data[0].get("fundingRate", 0))
        return None
    return _cached(f"funding_{pair}", _fetch, ttl=120)


def fetch_open_interest(pair):
    """
    Open interest for a Binance perpetual futures pair (in USD).
    Returns float or None on failure.
    """
    def _fetch():
        data = _get(f"{_BINANCE_FAPI}/fapi/v1/openInterest?symbol={pair}")
        if data and "openInterestValue" in data:
            return float(data["openInterestValue"])
        return None
    return _cached(f"oi_{pair}", _fetch, ttl=60)


def fetch_order_book(pair, depth_pct=2.0):
    """
    Analyse Binance spot order book.
    Returns {"buy_wall": float, "sell_wall": float} — USD notional
    within depth_pct% of current price on each side.
    Returns None on failure.
    """
    def _fetch():
        data = _get(f"https://api.binance.com/api/v3/depth?symbol={pair}&limit=100")
        if not data:
            return None
        bids = data.get("bids", [])
        asks = data.get("asks", [])
        if not bids or not asks:
            return None
        mid   = (float(bids[0][0]) + float(asks[0][0])) / 2
        lo    = mid * (1 - depth_pct / 100)
        hi    = mid * (1 + depth_pct / 100)
        buy_w = sum(float(p) * float(q) for p, q in bids if float(p) >= lo)
        sell_w= sum(float(p) * float(q) for p, q in asks if float(p) <= hi)
        return {"buy_wall": buy_w, "sell_wall": sell_w}
    return _cached(f"book_{pair}", _fetch, ttl=30)


def fetch_btc_dominance_delta():
    """
    Change in BTC dominance % over the last hour (approx).
    Positive = dominance rising = money flowing to BTC, bad for alts.
    Returns float or None on failure.
    """
    def _fetch():
        data = _get(f"{_COINGECKO}/global")
        if data and "data" in data:
            dom = data["data"].get("market_cap_percentage", {}).get("btc")
            if dom is not None:
                return float(dom)   # absolute value; caller tracks delta externally
        return None
    return _cached("btc_dom", _fetch, ttl=300)


# ══════════════════════════════════════════════════════════════════════════════
#  INTERNAL SCORER HELPERS
# ══════════════════════════════════════════════════════════════════════════════

_MAX_RAW = 133   # theoretical max of all positive weights summed

def _normalise(raw_score):
    """Map raw [-133, +133] → [0, 100]."""
    clamped = max(-_MAX_RAW, min(_MAX_RAW, raw_score))
    return int((clamped + _MAX_RAW) / (2 * _MAX_RAW) * 100)


def _btc_pts(btc_signal, bullish_context=True):
    """±20 for BTC market signal. bullish_context=True for buy/hold, False for sell."""
    mapping = {"bull": 20, "neutral": 5, "bear": -20, "crash": -25}
    pts = mapping.get(btc_signal, 0)
    return pts if bullish_context else -pts


def _atr_pts_buy(highs, lows, closes):
    """NEUTRALISED v4.4.0 — ATR measures volatility only, not direction.
    Returning 0 always so it no longer influences buy score.
    ATR is still used for position sizing elsewhere — do not remove the function.
    Data proof: high ATR coins that are crashing also have high ATR → was rewarding
    falling knives. Replaced by RSI value + range position in score_buy.
    """
    return 0


def _atr_pts_hold(highs, lows, closes, sell_target_pct):
    """±15: can the sell target still be reached given current ATR?"""
    atr   = compute_atr(highs, lows, closes)
    price = closes[-1] if closes else 1.0
    if price == 0 or atr == 0:
        return -10
    atr_pct = atr / price * 100
    ratio   = atr_pct / max(sell_target_pct, 0.01)
    if ratio >= 1.5:  return 15
    if ratio >= 0.8:  return 5
    if ratio >= 0.4:  return -5
    return -15


def _roc_pts_buy(prices):
    """±12 for buy: mean reversion — buy after drops, avoid chasing rises.

    FIXED v4.4.0: prior logic was partially inverted.
    Data proof (14,130 entry points):
      ROC < -3%  → 40.2% win rate, +0.233% avg 6h gain  ← was penalised at -4 to -12
      ROC -1 to -3% → 36.4% win, +0.171% avg            ← was giving only +4 pts
      ROC +1 to +3% → 25.2% win, -0.208% avg            ← was giving 0 pts
      ROC > +3%  → 25.4% win, -0.754% avg               ← was giving -5 pts (correct dir, weak)

    New logic: reward drops proportionally, penalise rises proportionally.
    The falling knife gate in should_buy() handles extreme drops separately.
    """
    roc = compute_roc(prices, period=10)
    if roc < -3.0:   return 12   # strong drop → high mean-reversion probability
    if roc < -1.0:   return 8    # moderate drop → good entry zone
    if roc < 0:      return 3    # slight dip → mild positive
    if roc < 1.0:    return -3   # slight rise → mild negative
    if roc < 3.0:    return -8   # moderate rise → already moved, missed entry
    return -12                   # strong rise → chasing, likely to reverse


def _roc_pts_hold(prices):
    """±12 for hold: positive and rising = good, negative = exit."""
    roc = compute_roc(prices, period=5)   # shorter window for hold
    if roc >= 2.0:   return 12
    if roc >= 0.5:   return 7
    if roc >= 0:     return 2
    if roc >= -1.0:  return -5
    return -12


def _vol_pts(volumes, bullish_at_bottom=True):
    """±12: volume spike on a dip is bullish (capitulation); dying volume = no fuel."""
    if len(volumes) < 5:
        return 0
    avg  = sum(volumes[:-1]) / max(len(volumes) - 1, 1)
    last = volumes[-1]
    if avg == 0:
        return 0
    ratio = last / avg
    if bullish_at_bottom:
        # For buy: spike at dip = capitulation = good
        if ratio >= 4.0:  return 12
        if ratio >= 2.0:  return 6
        if ratio >= 0.8:  return 0
        if ratio >= 0.4:  return -6
        return -12
    else:
        # For hold/sell: rising volume = fuel; flat = neutral; dying = exhaustion
        trend = (volumes[-1] - volumes[0]) / max(volumes[0], 1)
        if trend > 0.3:   return 12
        if trend > 0.0:   return 5
        if trend == 0.0:  return 0   # flat volume = neutral (not a sell signal)
        if trend > -0.3:  return -3
        return -12


def _rsi_div_pts(prices, bullish_context=True):
    """±10 for RSI divergence."""
    div = compute_rsi_divergence(prices)
    if bullish_context:
        if div == "bullish":  return 10
        if div == "bearish":  return -10
    else:
        if div == "bearish":  return 10
        if div == "bullish":  return -10
    return 0


def _vwap_pts(prices, volumes, bullish_context=True):
    """±10: price vs VWAP — used by score_hold() and score_sell().

    v4.5.0 FIX (hold bullish_context=True): same ROC direction check as _vwap_pts_buy().
    Being below VWAP while still falling is bearish, not bullish — context matters.

    Sell: above VWAP = overbought vs average = reversal risk (unchanged).
    """
    vwap  = compute_vwap(prices, volumes)
    price = prices[-1] if prices else 0
    if vwap == 0 or price == 0:
        return 0
    diff_pct = (price - vwap) / vwap * 100

    if bullish_context:
        # v4.5.0: combine VWAP position with ROC direction (period=10)
        roc = compute_roc(prices, period=10)
        if diff_pct <= -0.75 and roc >= 0:   return 10
        if diff_pct <= -0.75 and roc < 0:    return -8
        if diff_pct <= -0.25 and roc >= 0:   return 5
        if diff_pct <= -0.25 and roc < 0:    return -4
        if diff_pct <= 0.5:                  return 0
        if diff_pct <= 2.0:                  return -5
        return -10
    else:
        # Sell: above VWAP = overbought vs average = potential reversal
        if diff_pct >= 2.0:   return 10
        if diff_pct >= 0.5:   return 5
        if diff_pct >= -0.5:  return 0
        return -5


def _vwap_pts_buy(prices, volumes):
    """±10: VWAP context-aware for buy — FIXED v4.4.0.

    BUG FIXED: prior logic gave +10 pts for being below VWAP, treating it as
    'undervalued'. But below VWAP in a downtrend means price is falling THROUGH
    the average — bearish, not bullish.

    Fix: combine VWAP position with ROC direction (short window).
      - Below VWAP AND price recovering (ROC >= 0) → genuine oversold bounce → bullish
      - Below VWAP AND price still falling (ROC < 0) → falling through average → bearish
      - Above VWAP AND rising → momentum, not a dip → skip
      - Above VWAP AND falling back → approaching fair value → neutral

    Data: used only in score_buy(). score_hold/sell still use _vwap_pts().
    """
    vwap  = compute_vwap(prices, volumes)
    price = prices[-1] if prices else 0
    if vwap == 0 or price == 0:
        return 0
    diff_pct = (price - vwap) / vwap * 100
    roc      = compute_roc(prices, period=10)  # medium window — avoids false negatives at dip bottoms

    if diff_pct <= -0.75 and roc >= 0:   return 10   # below VWAP + recovering → oversold bounce
    if diff_pct <= -0.75 and roc < 0:    return -8   # below VWAP + still falling → knife
    if diff_pct <= -0.25 and roc >= 0:   return 5    # slightly below VWAP + stable → mild positive
    if diff_pct <= -0.25 and roc < 0:    return -4   # slightly below + falling → caution
    if diff_pct <= 0.5:                  return 0    # near VWAP → neutral
    if diff_pct <= 2.0:                  return -5   # above VWAP → not a dip
    return -10                                        # well above VWAP → chasing


def _bb_pts(prices, bullish_context=True):
    """±8: BB width context."""
    width = compute_bb_width(prices)
    if bullish_context:
        # Wider = more volatility = more chance to reach target
        # Width=0 means all prices identical (squeeze) — treat as neutral, not negative
        if width == 0.0:   return 0
        if width >= 6.0:   return 8
        if width >= 3.0:   return 4
        if width >= 1.0:   return 0
        if width >= 0.3:   return -4
        return -8
    else:
        # Sell: narrow band (squeeze) = move may be ending
        if width < 0.5:   return 8
        if width < 1.5:   return 4
        return 0


def _funding_pts(funding_rate, bullish_context=True):
    """±8: negative funding = shorts paying = buy pressure."""
    if funding_rate is None:
        return 0
    if bullish_context:
        if funding_rate <= -0.05:  return 8
        if funding_rate <= -0.01:  return 4
        if funding_rate <= 0.01:   return 0
        if funding_rate <= 0.05:   return -4
        return -8
    else:
        if funding_rate >= 0.05:   return 8
        if funding_rate >= 0.01:   return 4
        return 0


def _oi_pts(oi_delta, price_direction_up, bullish_context=True):
    """
    ±7: rising OI + falling price = new shorts entering (bad for buy).
         falling OI + falling price = liquidations, bounce likely (good for buy).
         rising OI + rising price = new longs entering (good for hold).
    """
    if oi_delta is None:
        return 0
    if bullish_context:
        if not price_direction_up and oi_delta < 0:   return 7    # liquidations
        if price_direction_up     and oi_delta > 0:   return 5    # new longs
        if not price_direction_up and oi_delta > 0:   return -7   # new shorts
        return 0
    else:
        if price_direction_up and oi_delta < 0:       return 7    # shorts covering
        return 0


def _book_pts(buy_wall, sell_wall, bullish_context=True):
    """±7: order book walls."""
    if buy_wall is None or sell_wall is None:
        return 0
    if sell_wall == 0 and buy_wall == 0:
        return 0
    total = buy_wall + sell_wall
    buy_ratio = buy_wall / total if total > 0 else 0.5
    if bullish_context:
        if buy_ratio >= 0.70:   return 7
        if buy_ratio >= 0.55:   return 3
        if buy_ratio >= 0.45:   return 0
        if buy_ratio >= 0.30:   return -3
        return -7
    else:
        sell_ratio = 1 - buy_ratio
        if sell_ratio >= 0.70:  return 7
        if sell_ratio >= 0.55:  return 3
        return 0


def _us_hours_pts(dt=None):
    """±10: time-of-day score based on proven win-rate windows (FIXED v4.4.0).

    BUG FIXED: prior logic gave +6 pts for 9:30–4pm ET and -3 pts outside.
    The afternoon window (3–7pm ET) was being rewarded despite being the worst window.

    Data proof (14,130 entry points, 1h candles):
      08–11h ET  → 38.4% win, +0.228% avg  ← BEST window
      00–07h ET  → 31.9% win, +0.059% avg  ← overnight, acceptable
      20–23h ET  → 26.7% win, -0.133% avg  ← evening, slightly negative
      12–14h ET  → 27.5% win, -0.144% avg  ← midday, slightly negative
      15–19h ET  → 25.3% win, -0.267% avg  ← WORST window, was previously rewarded

    All hours are ET (UTC-4 in summer, UTC-5 in winter).
    """
    if dt is None:
        from datetime import datetime, timezone, timedelta
        dt = datetime.now(timezone.utc)
    # Convert UTC to ET (approximate: UTC-4 during EDT, -5 during EST)
    # Use -4 as default (EDT/summer); close enough for scoring purposes
    et_hour = (dt.hour - 4) % 24
    if 8 <= et_hour <= 10:    return 10   # 08-11h ET — best window
    if et_hour <= 7:          return 2    # 00-07h ET — overnight, acceptable
    if 11 <= et_hour <= 14:   return -3   # midday, slightly negative
    if 15 <= et_hour <= 19:   return -10  # 15-19h ET — worst window
    return -3                             # 20-23h ET — evening, slightly negative


def _rsi_value_pts(prices):
    """±20: RSI value at entry — strongest single buy predictor (NEW v4.4.0).

    The bot previously used RSI divergence (a pattern) but not RSI value itself.
    RSI value is the single strongest signal in the dataset.

    Data proof (14,130 entry points):
      RSI < 20   → 54.1% win, +0.559% avg  ← deeply oversold
      RSI 20-30  → 37.6% win, +0.182% avg
      RSI 30-40  → 37.3% win, +0.213% avg
      RSI 40-50  → 30.9% win, +0.026% avg
      RSI 50-60  → 27.1% win, -0.122% avg
      RSI 60-70  → 24.7% win, -0.314% avg
      RSI 70+    → 25.2% win, -0.331% avg  ← overbought (hard-blocked in should_buy)

    Note: RSI > 65 is hard-blocked in should_buy() before score is computed.
    This function handles the scoring gradient for allowed RSI levels.
    """
    if not prices or len(prices) < 15:
        return 0
    # Compute RSI inline (avoids circular import — signals.py doesn't import simplebot)
    import statistics
    deltas = [prices[i] - prices[i-1] for i in range(1, len(prices))]
    gains  = [max(d, 0) for d in deltas[-14:]]
    losses = [abs(min(d, 0)) for d in deltas[-14:]]
    avg_g  = sum(gains) / 14 if gains else 0
    avg_l  = sum(losses) / 14 if losses else 0
    if avg_l == 0 and avg_g == 0:
        rsi = 50.0   # flat price — neutral, not overbought
    elif avg_l == 0:
        rsi = 100.0  # all gains, no losses — fully overbought
    elif avg_g == 0:
        rsi = 0.0    # all losses, no gains — fully oversold
    else:
        rsi = 100 - (100 / (1 + avg_g / avg_l))

    if rsi < 20:    return 20   # deeply oversold — highest conviction entry
    if rsi < 30:    return 15   # oversold
    if rsi < 40:    return 8    # below midpoint — good
    if rsi < 50:    return 2    # slightly below midpoint — neutral-positive
    if rsi < 55:    return -3   # above midpoint — slightly negative
    if rsi < 60:    return -10  # elevated — avoid
    return -18                  # approaching hard gate — near miss


def _dom_pts(btc_dominance_delta, bullish_context=True):
    """±5: BTC dominance trend."""
    if btc_dominance_delta is None:
        return 0
    if bullish_context:
        # Falling dominance = alt season = good for alts
        if btc_dominance_delta <= -1.0:   return 5
        if btc_dominance_delta <= -0.3:   return 2
        if btc_dominance_delta >= 1.0:    return -5
        if btc_dominance_delta >= 0.3:    return -2
    else:
        if btc_dominance_delta >= 1.0:    return 5
        if btc_dominance_delta >= 0.3:    return 2
    return 0


def _time_remaining_pts(hours_held, hold_limit_h):
    """±4: urgency as hold window fills up. Used in hold/sell."""
    if hold_limit_h <= 0:
        return 0
    pct_used = hours_held / hold_limit_h
    if pct_used < 0.33:   return 4    # plenty of time
    if pct_used < 0.60:   return 2
    if pct_used < 0.80:   return -1
    if pct_used < 0.95:   return -3
    return -4                         # almost at limit


# ─── Sell-specific extras ─────────────────────────────────────────────────────

def _candle_sell_pts(opens, highs, lows, closes):
    """±12: candle pattern urgency for sell scorer."""
    pat = detect_candle_pattern(opens, highs, lows, closes)
    if pat == "shooting_star":  return 12
    if pat == "doji":           return 4
    if pat == "hammer":         return -12  # bullish — don't sell
    return 0


def _peak_distance_pts(prices, buy_price):
    """±10: how far have we dropped from the high since entry?"""
    if not prices or buy_price <= 0:
        return 0
    peak = max(prices)
    cur  = prices[-1]
    if peak <= buy_price:
        return 0
    drop_from_peak = (peak - cur) / peak * 100
    if drop_from_peak >= 1.5:   return 10
    if drop_from_peak >= 0.8:   return 5
    if drop_from_peak >= 0.3:   return 2
    return 0


def _time_consumed_pts(hours_held, hold_limit_h):
    """±8: % of hold window consumed → sell urgency."""
    if hold_limit_h <= 0:
        return 0
    pct = hours_held / hold_limit_h
    if pct >= 0.90:   return 8
    if pct >= 0.75:   return 4
    if pct >= 0.50:   return 1
    return 0


def _rsi_speed_pts(prices, period=14):
    """±10: RSI hit overbought quickly = sharp reversal likely."""
    rsis = _compute_rsi_raw(prices, period)
    if len(rsis) < 10:
        return 0
    recent = rsis[-10:]
    cur_rsi   = recent[-1]
    start_rsi = recent[0]
    if cur_rsi < 65:
        return 0
    speed = cur_rsi - start_rsi
    if speed >= 30 and cur_rsi >= 75:   return 10
    if speed >= 20 and cur_rsi >= 70:   return 6
    if speed >= 10 and cur_rsi >= 70:   return 3
    return 0


# ══════════════════════════════════════════════════════════════════════════════
#  PUBLIC SCORERS
# ══════════════════════════════════════════════════════════════════════════════

def score_buy(
    sym,
    price,
    prices,
    volumes,
    highs,
    lows,
    opens,
    btc_signal,
    fg_value,
    funding_rate=None,
    open_interest_delta=None,
    buy_wall=None,
    sell_wall=None,
    btc_dominance_delta=None,
    ema_cross_val=None,
):
    """
    Buy confidence score 0–100.
    > 65  → buy full size
    50–65 → buy half size
    < 50  → skip (falling knife risk)

    v4.4.0 changes (data-driven, 14,130 entry points):
      ADDED:   _rsi_value_pts()  ±20 — RSI value is strongest single predictor
      FIXED:   _roc_pts_buy()    ±12 — was partially inverted, now rewards drops
      FIXED:   _vwap_pts_buy()   ±10 — now context-aware (VWAP + ROC direction, buy-only)
      FIXED:   _us_hours_pts()   ±10 — time-of-day window, replaces US session flag
      REMOVED: _atr_pts_buy()         — ATR = volatility only, not direction (returns 0)
      ADDED:   ema_cross bonus   ±8  — already computed in should_buy, now wired in
    """
    price_dir_up = len(prices) >= 2 and prices[-1] > prices[-2]

    # EMA cross bonus: bullish cross = +8, bearish = -8, unknown = 0
    ema_pts = 0
    if ema_cross_val == "bull":    ema_pts = 8
    elif ema_cross_val == "bear":  ema_pts = -8

    raw = sum([
        _rsi_value_pts(prices),                              # ±20 NEW — strongest predictor
        _btc_pts(btc_signal, bullish_context=True),          # ±20
        _roc_pts_buy(prices),                                # ±12 FIXED
        _vol_pts(volumes, bullish_at_bottom=True),           # ±12
        _rsi_div_pts(prices, bullish_context=True),          # ±10 (pattern, secondary to value)
        _vwap_pts_buy(prices, volumes),                       # ±10 FIXED (context-aware, buy-specific)
        _bb_pts(prices, bullish_context=True),               # ±8
        _funding_pts(funding_rate, bullish_context=True),    # ±8
        ema_pts,                                             # ±8  NEW — EMA cross wired in
        _oi_pts(open_interest_delta, price_dir_up, True),    # ±7
        _book_pts(buy_wall, sell_wall, bullish_context=True),# ±7
        _us_hours_pts(),                                     # ±10 FIXED (time-of-day window)
        _dom_pts(btc_dominance_delta, bullish_context=True), # ±5
        _atr_pts_buy(highs, lows, closes=prices),            # 0  NEUTRALISED (kept for compat)
    ])
    score = _normalise(raw)
    # BTC crash is an absolute veto — never enter during a crash
    if btc_signal == "crash":
        return min(score, 42)
    return score


def _rsi_value_pts_hold(prices):
    """±15: RSI value scoring for hold context — NEW v4.5.0.

    High RSI while holding = reversal risk (take profits / tighten stop).
    Low RSI while holding = oversold, likely to recover toward target.

    Different from buy context: buy wants RSI very low (cheap entry).
    Hold wants RSI moderate — too high = reversal imminent, bail.
    """
    if not prices or len(prices) < 15:
        return 0
    deltas = [prices[i] - prices[i-1] for i in range(1, len(prices))]
    gains  = [max(d, 0) for d in deltas[-14:]]
    losses = [abs(min(d, 0)) for d in deltas[-14:]]
    avg_g  = sum(gains) / 14 if gains else 0
    avg_l  = sum(losses) / 14 if losses else 0
    if avg_l == 0 and avg_g == 0:
        rsi = 50.0
    elif avg_l == 0:
        rsi = 100.0
    elif avg_g == 0:
        rsi = 0.0
    else:
        rsi = 100 - (100 / (1 + avg_g / avg_l))

    if rsi > 75:    return -15   # reversal imminent — hold very risky
    if rsi > 65:    return -8    # elevated — tighten stop
    if rsi > 55:    return -3    # slightly elevated
    if rsi >= 45:   return 0     # neutral band
    if rsi >= 35:   return 5     # recovering — likely to reach target
    return 10                    # oversold — strong recovery candidate


def _peak_dist_pts_hold(price, peak_price):
    """±8: how far price has dropped from peak since buy — NEW v4.5.0.

    Dropped significantly from peak = momentum reversing, bail soon.
    Near peak = still trending up, safe to hold.

    peak_price: highest price seen since the buy was executed.
    """
    if not peak_price or peak_price <= 0 or not price or price <= 0:
        return 0
    drop_pct = (peak_price - price) / peak_price * 100  # positive = dropped
    if drop_pct > 3.0:    return -8   # dropped >3% from peak — reversal confirmed
    if drop_pct > 1.0:    return -4   # dropped 1–3% — momentum weakening
    return 5                          # near peak (<1% below) — trend intact


def _roc_pts_sell(prices):
    """±12: ROC direction for sell context — NEW v4.5.0.

    BUG FIX: prior code used _roc_pts_hold(prices) * -1 which gave +5 for rising
    prices (ROC > 0). That's wrong: rising price = don't sell (momentum on).

    Correct sell logic:
      Strong rise → definitely don't sell (momentum)
      Flat        → neutral
      Strong fall → sell now (momentum is down)
    """
    roc = compute_roc(prices, period=10)
    if roc > 3.0:    return -12   # strong rise — momentum on, keep holding
    if roc > 1.0:    return -7    # moderate rise — lean hold
    if roc >= -1.0:  return 0     # flat — neutral
    if roc >= -3.0:  return 6     # moderate fall — sell signal
    return 12                     # strong fall — sell now


def score_hold(
    sym,
    price,
    buy_price,
    buy_timestamp,
    hold_limit_h,
    prices,
    volumes,
    highs,
    lows,
    opens,
    btc_signal,
    fg_value,
    funding_rate=None,
    open_interest_delta=None,
    buy_wall=None,
    sell_wall=None,
    btc_dominance_delta=None,
    peak_price=None,
):
    """
    Hold confidence score 0–100.
    > 65  → hold, environment strong
    45–65 → hold but tighten trailing stop
    < 45  → sell now, take what you have

    v4.5.0: added peak_price param, _rsi_value_pts_hold, _peak_dist_pts_hold.
            _vwap_pts() bullish_context=True now ROC-aware (same fix as buy).
    """
    import time as _time
    hours_held  = (_time.time() - buy_timestamp) / 3600
    price_dir_up= len(prices) >= 2 and prices[-1] > prices[-2]
    sell_target_pct = max(1.5, (price - buy_price) / max(buy_price, 1) * 100 * 1.5)

    raw = sum([
        _btc_pts(btc_signal, bullish_context=True),                    # ±20
        _atr_pts_hold(highs, lows, prices, sell_target_pct),           # ±15
        _rsi_value_pts_hold(prices),                                   # ±15 NEW v4.5.0
        _roc_pts_hold(prices),                                         # ±12
        _vol_pts(volumes, bullish_at_bottom=False),                    # ±12
        _rsi_div_pts(prices, bullish_context=True),                    # ±10
        _vwap_pts(prices, volumes, bullish_context=True),              # ±10 FIXED v4.5.0
        _bb_pts(prices, bullish_context=True),                         # ±8
        _peak_dist_pts_hold(price, peak_price),                        # ±8  NEW v4.5.0
        _funding_pts(funding_rate, bullish_context=True),              # ±8
        _oi_pts(open_interest_delta, price_dir_up, True),              # ±7
        _book_pts(buy_wall, sell_wall, bullish_context=True),          # ±7
        _us_hours_pts(),                                               # ±6
        _dom_pts(btc_dominance_delta, bullish_context=True),           # ±5
        _time_remaining_pts(hours_held, hold_limit_h),                 # ±4
    ])
    return _normalise(raw)


def score_sell(
    sym,
    price,
    buy_price,
    buy_timestamp,
    hold_limit_h,
    prices,
    volumes,
    highs,
    lows,
    opens,
    btc_signal,
    fg_value,
):
    """
    Sell urgency score 0–100.
    > 65  → sell now (reversal signals present)
    40–65 → watch closely
    < 40  → no reversal signal, hold
    """
    import time as _time
    hours_held   = (_time.time() - buy_timestamp) / 3600
    price_dir_up = len(prices) >= 2 and prices[-1] > prices[-2]

    raw = sum([
        _btc_pts(btc_signal, bullish_context=False),                   # ±20 (flipped)
        _roc_pts_sell(prices),                                         # ±12 FIXED v4.5.0
        _vol_pts(volumes, bullish_at_bottom=False) * -1,               # ±12 (flipped)
        _rsi_div_pts(prices, bullish_context=False),                   # ±10
        _vwap_pts(prices, volumes, bullish_context=False),             # ±10
        _candle_sell_pts(opens, highs, lows, prices),                  # ±12
        _peak_distance_pts(prices, buy_price),                         # ±10
        _rsi_speed_pts(prices),                                        # ±10
        _time_consumed_pts(hours_held, hold_limit_h),                  # ±8
        _bb_pts(prices, bullish_context=False),                        # ±8
        _us_hours_pts() * -1,                                          # ±6 (dead hours → sell risk)
    ])
    return _normalise(raw)
