#!/usr/bin/env python3
"""
test_signals.py — TDD tests for signals.py
═══════════════════════════════════════════════════════════════
DO NOT MODIFY TEST CASES WITHOUT DISCUSSION.

These tests define the expected interface and behaviour of signals.py.
Write signals.py to make these tests pass — not the other way around.

Run:  python3 test_signals.py
      python3 test_signals.py -v   # verbose
"""

import sys
import time
import math
from datetime import datetime, timezone, timedelta

import signals as SIG   # signals.py must be in same directory

# ─── Test runner ──────────────────────────────────────────────────────────────
PASS = 0
FAIL = 0

def test(label, expr):
    global PASS, FAIL
    if expr:
        print(f"  ✅  {label}")
        PASS += 1
    else:
        print(f"  ❌  FAIL: {label}")
        FAIL += 1

# ─── Data generators ──────────────────────────────────────────────────────────

def flat(base=100.0, n=50):
    """Dead market — prices barely moving."""
    c = [base + (i % 2) * 0.01 for i in range(n)]
    return dict(closes=c, highs=[v+0.02 for v in c],
                lows=[v-0.02 for v in c], opens=c,
                volumes=[500.0]*n)

def volatile(base=100.0, n=50, swing=3.0):
    """High ATR — big swings each bar."""
    c = [base + swing * math.sin(i * 0.6) for i in range(n)]
    return dict(closes=c, highs=[v+swing for v in c],
                lows=[v-swing for v in c], opens=c,
                volumes=[5000.0]*n)

def uptrend(base=100.0, n=50, step=0.3):
    """Steady uptrend."""
    c = [base + i * step for i in range(n)]
    return dict(closes=c, highs=[v+0.5 for v in c],
                lows=[v-0.5 for v in c], opens=c,
                volumes=[2000.0]*n)

def downtrend(base=100.0, n=50, step=0.3):
    """Steady downtrend."""
    c = [base - i * step for i in range(n)]
    return dict(closes=c, highs=[v+0.5 for v in c],
                lows=[v-0.5 for v in c], opens=c,
                volumes=[2000.0]*n)

def accelerating_down(base=100.0, n=50):
    """Falling knife — drops getting bigger each bar."""
    drops = [i * 0.05 for i in range(n)]   # 0, 0.05, 0.10, 0.15 ...
    c = [base - sum(drops[:i+1]) for i in range(n)]
    return dict(closes=c, highs=[v+0.3 for v in c],
                lows=[v-0.3 for v in c], opens=c,
                volumes=[1000.0]*n)

def decelerating_down(base=100.0, n=50):
    """Dip stabilising — drops getting smaller, likely to bounce."""
    drops = [max(0, 0.5 - i * 0.02) for i in range(n)]
    c = [base - sum(drops[:i+1]) for i in range(n)]
    return dict(closes=c, highs=[v+0.3 for v in c],
                lows=[v-0.3 for v in c], opens=c,
                volumes=[1000.0]*n)

def volume_spike_at_end(base_vol=500.0, n=50, mult=6):
    """Volume spike on last bar — capitulation signal."""
    return [base_vol]*(n-1) + [base_vol * mult]

def dying_volume(base_vol=3000.0, n=50):
    """Volume fading — move losing fuel."""
    return [base_vol * (1 - i/n) for i in range(n)]

# ─── US market hour helpers ───────────────────────────────────────────────────
def _et(hour, minute=0, weekday=1):
    """Build a UTC datetime for a given ET hour on a Tuesday (weekday=1)."""
    # ET = UTC-4 in summer (EDT), UTC-5 in winter (EST). Use UTC-4.
    et_offset = timezone(timedelta(hours=-4))
    dt = datetime(2025, 6, 10, hour, minute, tzinfo=et_offset)   # Tuesday
    return dt.astimezone(timezone.utc)


# ══════════════════════════════════════════════════════════════════════════════
#  01 · compute_atr()
# ══════════════════════════════════════════════════════════════════════════════
print("\n── 01 compute_atr() ──")

d = flat()
test("flat market → ATR near 0 (< 0.1)",
     SIG.compute_atr(d["highs"], d["lows"], d["closes"]) < 0.1)

d = volatile()
test("volatile market → ATR > 2.0",
     SIG.compute_atr(d["highs"], d["lows"], d["closes"]) > 2.0)

test("volatile ATR > flat ATR",
     SIG.compute_atr(volatile()["highs"], volatile()["lows"], volatile()["closes"]) >
     SIG.compute_atr(flat()["highs"], flat()["lows"], flat()["closes"]))

test("returns 0.0 when insufficient data (< period+1 bars)",
     SIG.compute_atr([101], [99], [100], period=14) == 0.0)

test("returns float >= 0",
     SIG.compute_atr(d["highs"], d["lows"], d["closes"]) >= 0)


# ══════════════════════════════════════════════════════════════════════════════
#  02 · compute_roc()
# ══════════════════════════════════════════════════════════════════════════════
print("\n── 02 compute_roc() ──")

# Price went from 100 → 110 over 10 bars → ROC = +10%
prices_up = [100.0] * 10 + [110.0]
test("price up 10% over period → ROC ≈ +10.0",
     abs(SIG.compute_roc(prices_up, period=10) - 10.0) < 0.5)

# Price went from 100 → 95 over 10 bars → ROC = -5%
prices_dn = [100.0] * 10 + [95.0]
test("price down 5% over period → ROC ≈ -5.0",
     abs(SIG.compute_roc(prices_dn, period=10) - (-5.0)) < 0.5)

flat_prices = [100.0] * 20
test("flat prices → ROC ≈ 0",
     abs(SIG.compute_roc(flat_prices, period=10)) < 0.1)

test("returns 0.0 when insufficient data",
     SIG.compute_roc([100.0, 101.0], period=10) == 0.0)

test("uptrend ROC > downtrend ROC",
     SIG.compute_roc(uptrend()["closes"]) > SIG.compute_roc(downtrend()["closes"]))

d_acc = accelerating_down()
d_dec = decelerating_down()
test("accelerating down → more negative ROC than decelerating down",
     SIG.compute_roc(d_acc["closes"]) < SIG.compute_roc(d_dec["closes"]))


# ══════════════════════════════════════════════════════════════════════════════
#  03 · compute_vwap()
# ══════════════════════════════════════════════════════════════════════════════
print("\n── 03 compute_vwap() ──")

# High price bars had high volume → VWAP pulled above simple avg
prices_hi_vol = [100.0, 100.0, 100.0, 110.0, 110.0]
vols_hi       = [100.0, 100.0, 100.0, 500.0, 500.0]
test("high volume on high prices → VWAP > simple avg",
     SIG.compute_vwap(prices_hi_vol, vols_hi) > sum(prices_hi_vol)/len(prices_hi_vol))

# High price bars had low volume → VWAP pulled below simple avg
vols_lo = [500.0, 500.0, 500.0, 100.0, 100.0]
test("high volume on low prices → VWAP < simple avg",
     SIG.compute_vwap(prices_hi_vol, vols_lo) < sum(prices_hi_vol)/len(prices_hi_vol))

# Equal volumes → VWAP == simple avg
eq_vol = [200.0]*5
test("equal volumes → VWAP ≈ simple avg",
     abs(SIG.compute_vwap(prices_hi_vol, eq_vol) - sum(prices_hi_vol)/len(prices_hi_vol)) < 0.01)

test("single bar → returns that price",
     SIG.compute_vwap([105.0], [1000.0]) == 105.0)

test("returns float > 0",
     SIG.compute_vwap(uptrend()["closes"], [1000.0]*50) > 0)


# ══════════════════════════════════════════════════════════════════════════════
#  04 · compute_bb_width()
# ══════════════════════════════════════════════════════════════════════════════
print("\n── 04 compute_bb_width() ──")

test("flat market → BB width near 0 (< 0.5%)",
     SIG.compute_bb_width(flat()["closes"]) < 0.5)

test("volatile market → BB width > 5%",
     SIG.compute_bb_width(volatile()["closes"]) > 5.0)

test("volatile BB width > flat BB width",
     SIG.compute_bb_width(volatile()["closes"]) > SIG.compute_bb_width(flat()["closes"]))

test("returns 0.0 when insufficient data (< period bars)",
     SIG.compute_bb_width([100.0]*5, period=20) == 0.0)

test("returns float >= 0",
     SIG.compute_bb_width(uptrend()["closes"]) >= 0)


# ══════════════════════════════════════════════════════════════════════════════
#  05 · compute_rsi_divergence()
# ══════════════════════════════════════════════════════════════════════════════
print("\n── 05 compute_rsi_divergence() ──")

# Bullish divergence: sharp drop then slower drop — RSI improves while price still falling
# Build: fast drop phase then slow drip — RSI recovers because losses shrink
fast_drop = [100.0 - i*1.5 for i in range(20)]   # drop 1.5/bar
slow_drip = [fast_drop[-1] - i*0.1 for i in range(30)]   # drop 0.1/bar
bullish_data = fast_drop + slow_drip

test("fast drop then slow drip → bullish divergence",
     SIG.compute_rsi_divergence(bullish_data) == "bullish")

# Bearish divergence: fast rise then slow grind up — RSI weakens while price still rising
fast_rise  = [100.0 + i*1.5 for i in range(20)]
slow_grind = [fast_rise[-1] + i*0.1 for i in range(30)]
bearish_data = fast_rise + slow_grind

test("fast rise then slow grind up → bearish divergence",
     SIG.compute_rsi_divergence(bearish_data) == "bearish")

test("consistent downtrend → no divergence",
     SIG.compute_rsi_divergence(downtrend()["closes"]) == "none")

test("consistent uptrend → no divergence",
     SIG.compute_rsi_divergence(uptrend()["closes"]) == "none")

test("returns 'none' when insufficient data",
     SIG.compute_rsi_divergence([100.0]*5) == "none")

test("returns one of: 'bullish', 'bearish', 'none'",
     SIG.compute_rsi_divergence(uptrend()["closes"]) in ("bullish", "bearish", "none"))


# ══════════════════════════════════════════════════════════════════════════════
#  06 · detect_candle_pattern()
# ══════════════════════════════════════════════════════════════════════════════
print("\n── 06 detect_candle_pattern() ──")

# Hammer: small body near top, long lower wick (open≈close near high, low far below)
hammer_o = [100.0]*49 + [99.8]
hammer_h = [100.0]*49 + [100.0]
hammer_l = [100.0]*49 + [97.0]    # long lower wick
hammer_c = [100.0]*49 + [99.9]    # close near open (small body)
test("small body top + long lower wick → hammer",
     SIG.detect_candle_pattern(hammer_o, hammer_h, hammer_l, hammer_c) == "hammer")

# Shooting star: small body near bottom, long upper wick
star_o = [100.0]*49 + [100.0]
star_h = [100.0]*49 + [103.0]     # long upper wick
star_l = [100.0]*49 + [99.9]
star_c = [100.0]*49 + [100.1]     # close near open (small body)
test("small body bottom + long upper wick → shooting_star",
     SIG.detect_candle_pattern(star_o, star_h, star_l, star_c) == "shooting_star")

# Doji: open ≈ close, wicks both sides
doji_o = [100.0]*49 + [100.0]
doji_h = [100.0]*49 + [101.5]
doji_l = [100.0]*49 + [98.5]
doji_c = [100.0]*49 + [100.05]    # almost same as open
test("open ≈ close, wicks both sides → doji",
     SIG.detect_candle_pattern(doji_o, doji_h, doji_l, doji_c) == "doji")

# Normal candle: big body, small wicks
norm_o = [100.0]*49 + [100.0]
norm_h = [100.0]*49 + [103.0]
norm_l = [100.0]*49 + [99.8]
norm_c = [100.0]*49 + [102.8]     # big body, small wicks
test("big body, small wicks → none",
     SIG.detect_candle_pattern(norm_o, norm_h, norm_l, norm_c) == "none")

test("returns one of: 'hammer', 'shooting_star', 'doji', 'none'",
     SIG.detect_candle_pattern(norm_o, norm_h, norm_l, norm_c) in
     ("hammer", "shooting_star", "doji", "none"))

test("insufficient data (< 2 bars) → none",
     SIG.detect_candle_pattern([100.0],[101.0],[99.0],[100.5]) == "none")


# ══════════════════════════════════════════════════════════════════════════════
#  07 · us_market_hours()
# ══════════════════════════════════════════════════════════════════════════════
print("\n── 07 us_market_hours() ──")

test("10:00am ET Tuesday → True",
     SIG.us_market_hours(_et(10, 0)) is True)

test("2:00pm ET Tuesday → True",
     SIG.us_market_hours(_et(14, 0)) is True)

test("9:29am ET (before open) → False",
     SIG.us_market_hours(_et(9, 29)) is False)

test("4:01pm ET (after close) → False",
     SIG.us_market_hours(_et(16, 1)) is False)

test("9:30am ET (market open exact) → True",
     SIG.us_market_hours(_et(9, 30)) is True)

test("4:00pm ET (market close exact) → True",
     SIG.us_market_hours(_et(16, 0)) is True)

# Saturday (weekday=5)
sat_et = timezone(timedelta(hours=-4))
sat_dt = datetime(2025, 6, 7, 12, 0, tzinfo=sat_et)   # Saturday noon
test("Saturday noon ET → False",
     SIG.us_market_hours(sat_dt.astimezone(timezone.utc)) is False)

# Sunday (weekday=6)
sun_dt = datetime(2025, 6, 8, 12, 0, tzinfo=sat_et)
test("Sunday noon ET → False",
     SIG.us_market_hours(sun_dt.astimezone(timezone.utc)) is False)

test("returns bool",
     isinstance(SIG.us_market_hours(_et(11, 0)), bool))


# ══════════════════════════════════════════════════════════════════════════════
#  08 · score_buy() — integration
# ══════════════════════════════════════════════════════════════════════════════
print("\n── 08 score_buy() ──")

d_vol  = volatile()
d_dec  = decelerating_down()
d_acc  = accelerating_down()
d_flat = flat()

def buy(d, btc="bull", fg=30, funding=None, oi_delta=None, buy_wall=None, sell_wall=None, dom_delta=None):
    return SIG.score_buy(
        sym="ETH", price=d["closes"][-1],
        prices=d["closes"], volumes=d["volumes"],
        highs=d["highs"], lows=d["lows"], opens=d["opens"],
        btc_signal=btc, fg_value=fg,
        funding_rate=funding, open_interest_delta=oi_delta,
        buy_wall=buy_wall, sell_wall=sell_wall,
        btc_dominance_delta=dom_delta,
    )

# Perfect buy: volatile + decelerating down + volume spike + BTC bull
d_perfect = decelerating_down()
d_perfect["volumes"] = volume_spike_at_end()
score_perfect = buy(d_perfect, btc="bull")
test(f"perfect buy setup → > 65 (got {score_perfect})",
     score_perfect > 65)

# Falling knife: accelerating down + dying volume + BTC bear
d_knife = accelerating_down()
d_knife["volumes"] = dying_volume()
score_knife = buy(d_knife, btc="bear")
test(f"falling knife → < 50 (got {score_knife})",
     score_knife < 50)

# BTC crash veto: everything else perfect but BTC crashing
score_crash = buy(d_perfect, btc="crash")
test(f"BTC crash → < 50 even with good signals (got {score_crash})",
     score_crash < 50)

# Mixed signals → middle range
d_mix = decelerating_down()
score_mix = buy(d_mix, btc="neutral")
test(f"mixed signals → 40–70 (got {score_mix})",
     40 <= score_mix <= 70)

# Negative funding rate (shorts paying) → higher score vs positive
score_neg_fund = buy(d_perfect, btc="bull", funding=-0.05)
score_pos_fund = buy(d_perfect, btc="bull", funding=+0.05)
test("negative funding rate → higher score than positive",
     score_neg_fund > score_pos_fund)

# Large buy wall below → higher score
score_wall  = buy(d_dec, btc="neutral", buy_wall=500000.0, sell_wall=50000.0)
score_nowall= buy(d_dec, btc="neutral", buy_wall=10000.0,  sell_wall=500000.0)
test("large buy wall + small sell wall → higher score than opposite",
     score_wall > score_nowall)

# Rising OI + falling price (new shorts entering) → bearish for buy
score_oi_neg = buy(d_dec, btc="neutral", oi_delta=+5.0)    # OI rising on down move
score_oi_pos = buy(d_dec, btc="neutral", oi_delta=-5.0)    # OI falling (liquidations, bounce likely)
test("falling OI on dip (liquidations) → higher buy score than rising OI",
     score_oi_pos > score_oi_neg)

# Dead market (flat ATR) → lower buy score than volatile
test("volatile market → higher buy score than flat market (ATR factor)",
     buy(d_vol, btc="neutral") > buy(d_flat, btc="neutral"))

# None optional params → no crash
score_none = buy(d_dec, btc="neutral",
                 funding=None, oi_delta=None, buy_wall=None, sell_wall=None, dom_delta=None)
test(f"None optional params → valid score 0-100 (got {score_none})",
     0 <= score_none <= 100)

# Returns int 0-100
test("returns int",   isinstance(buy(d_dec), int))
test("score in 0-100", 0 <= buy(d_dec) <= 100)


# ══════════════════════════════════════════════════════════════════════════════
#  09 · score_hold() — integration
# ══════════════════════════════════════════════════════════════════════════════
print("\n── 09 score_hold() ──")

def hold(d, price, buy_price, hours_held, hold_limit=3.0,
         btc="bull", fg=30, funding=None, oi_delta=None,
         buy_wall=None, sell_wall=None, dom_delta=None):
    return SIG.score_hold(
        sym="ETH", price=price, buy_price=buy_price,
        buy_timestamp=time.time() - hours_held * 3600,
        hold_limit_h=hold_limit,
        prices=d["closes"], volumes=d["volumes"],
        highs=d["highs"], lows=d["lows"], opens=d["opens"],
        btc_signal=btc, fg_value=fg,
        funding_rate=funding, open_interest_delta=oi_delta,
        buy_wall=buy_wall, sell_wall=sell_wall,
        btc_dominance_delta=dom_delta,
    )

# Strong environment: volatile, rising volume, BTC bull, 1h held of 3h limit
d_strong = volatile()
d_strong["volumes"] = [v * (1 + i/50) for i, v in enumerate(d_strong["volumes"])]  # rising
score_strong = hold(d_strong, price=102.0, buy_price=100.0, hours_held=1.0,
                    hold_limit=3.0, btc="bull", fg=30)
test(f"strong environment → > 65 (got {score_strong})",
     score_strong > 65)

# Dead environment: flat, dying volume, near hold limit
d_dead = flat()
d_dead["volumes"] = dying_volume()
score_dead = hold(d_dead, price=100.7, buy_price=100.0, hours_held=2.5,
                  hold_limit=3.0, btc="neutral", fg=30)
test(f"dead environment near limit → < 45 (got {score_dead})",
     score_dead < 45)

# THE SCENARIO: +0.7% after 1h, Fear market, dying volume, US session ending
d_scenario_bad = flat()
d_scenario_bad["volumes"] = dying_volume()
score_scenario_bad = hold(d_scenario_bad, price=100.7, buy_price=100.0,
                          hours_held=1.0, hold_limit=3.0, btc="bear", fg=30)
test(f"0.7% / 1h / Fear / bad env → < 45 → SELL (got {score_scenario_bad})",
     score_scenario_bad < 45)

# SAME SCENARIO but good environment: should hold
d_scenario_good = volatile()
d_scenario_good["volumes"] = volume_spike_at_end()
score_scenario_good = hold(d_scenario_good, price=100.7, buy_price=100.0,
                           hours_held=1.0, hold_limit=3.0, btc="bull", fg=30)
test(f"0.7% / 1h / Fear / good env → > 45 → HOLD (got {score_scenario_good})",
     score_scenario_good > 45)

# BTC bear should significantly lower hold score
score_bull = hold(d_strong, price=101.5, buy_price=100.0, hours_held=1.0, btc="bull")
score_bear = hold(d_strong, price=101.5, buy_price=100.0, hours_held=1.0, btc="bear")
test(f"BTC bear → score much lower than BTC bull (bull={score_bull} bear={score_bear})",
     score_bull - score_bear >= 15)

# Near hold limit → lower score than early in window (same everything else)
score_early = hold(d_strong, price=101.0, buy_price=100.0, hours_held=0.5, hold_limit=3.0)
score_late  = hold(d_strong, price=101.0, buy_price=100.0, hours_held=2.8, hold_limit=3.0)
test(f"near hold limit → lower score than early (early={score_early} late={score_late})",
     score_early > score_late)

# BTC dominance rising → bad for alts → lower hold score
score_dom_up   = hold(d_strong, price=101.0, buy_price=100.0, hours_held=1.0, dom_delta=+1.5)
score_dom_down = hold(d_strong, price=101.0, buy_price=100.0, hours_held=1.0, dom_delta=-1.5)
test("rising BTC dominance → lower hold score than falling dominance",
     score_dom_down > score_dom_up)

# None optional params → handles gracefully
score_none = hold(d_strong, price=101.0, buy_price=100.0, hours_held=1.0)
test(f"None optional params → valid 0-100 (got {score_none})",
     0 <= score_none <= 100)

test("returns int",    isinstance(score_strong, int))
test("score in 0-100", 0 <= score_strong <= 100)


# ══════════════════════════════════════════════════════════════════════════════
#  10 · score_sell() — integration
# ══════════════════════════════════════════════════════════════════════════════
print("\n── 10 score_sell() ──")

def sell(d, price, buy_price, hours_held, hold_limit=3.0, btc="bull", fg=30):
    return SIG.score_sell(
        sym="ETH", price=price, buy_price=buy_price,
        buy_timestamp=time.time() - hours_held * 3600,
        hold_limit_h=hold_limit,
        prices=d["closes"], volumes=d["volumes"],
        highs=d["highs"], lows=d["lows"], opens=d["opens"],
        btc_signal=btc, fg_value=fg,
    )

# Shooting star at peak + bearish divergence → high sell urgency
star_prices = uptrend()["closes"]      # rose well
star_vols   = dying_volume()           # volume dying at top
d_top = uptrend()
d_top["volumes"] = dying_volume()
# Add shooting star candle at end
d_top["opens"]  = d_top["opens"][:-1]  + [d_top["closes"][-2] + 0.1]
d_top["highs"]  = d_top["highs"][:-1]  + [d_top["closes"][-1] + 3.0]
d_top["lows"]   = d_top["lows"][:-1]   + [d_top["closes"][-2] + 0.0]
d_top["closes"] = d_top["closes"][:-1] + [d_top["closes"][-2] + 0.2]

score_top = sell(d_top, price=d_top["closes"][-1], buy_price=d_top["closes"][0],
                 hours_held=1.5, hold_limit=3.0, btc="neutral")
test(f"shooting star at top + dying volume → > 55 (got {score_top})",
     score_top > 55)

# Clean uptrend, no reversal signals → low sell urgency
d_clean = uptrend()
score_clean = sell(d_clean, price=d_clean["closes"][-1],
                   buy_price=d_clean["closes"][0],
                   hours_held=0.5, hold_limit=3.0, btc="bull")
test(f"clean uptrend, no reversal → < 45 (got {score_clean})",
     score_clean < 45)

# 90% through hold window → urgency much higher than 10%
score_urgent = sell(d_clean, price=d_clean["closes"][-1],
                    buy_price=d_clean["closes"][0],
                    hours_held=2.7, hold_limit=3.0, btc="bull")
score_early  = sell(d_clean, price=d_clean["closes"][-1],
                    buy_price=d_clean["closes"][0],
                    hours_held=0.3, hold_limit=3.0, btc="bull")
test(f"90% of window used → higher sell score than 10% (90%={score_urgent} 10%={score_early})",
     score_urgent > score_early)

# BTC crashing → sell urgency spikes regardless of position profit
d_crash = uptrend()
score_btc_crash = sell(d_crash, price=d_crash["closes"][-1],
                       buy_price=d_crash["closes"][0],
                       hours_held=0.5, btc="crash")
score_btc_bull  = sell(d_crash, price=d_crash["closes"][-1],
                       buy_price=d_crash["closes"][0],
                       hours_held=0.5, btc="bull")
test(f"BTC crash → higher sell urgency than BTC bull (crash={score_btc_crash} bull={score_btc_bull})",
     score_btc_crash > score_btc_bull)

# Bearish divergence (fast rise then slow grind) → adds sell urgency
d_bear_div = dict(
    closes=fast_rise + slow_grind,
    highs=[v+0.5 for v in fast_rise+slow_grind],
    lows=[v-0.5 for v in fast_rise+slow_grind],
    opens=fast_rise+slow_grind,
    volumes=[2000.0]*50,
)
score_diverg = sell(d_bear_div, price=d_bear_div["closes"][-1],
                    buy_price=d_bear_div["closes"][0],
                    hours_held=1.0, btc="neutral")
score_no_div = sell(d_clean, price=d_clean["closes"][-1],
                    buy_price=d_clean["closes"][0],
                    hours_held=1.0, btc="neutral")
test(f"bearish divergence → higher sell score than clean trend (div={score_diverg} no_div={score_no_div})",
     score_diverg > score_no_div)

test("returns int",    isinstance(score_top, int))
test("score in 0-100", 0 <= score_top <= 100)


# ══════════════════════════════════════════════════════════════════════════════
#  11 · BTC signal veto power (±20 pts — largest single weight)
# ══════════════════════════════════════════════════════════════════════════════
print("\n── 11 BTC signal veto power ──")

d_good = volatile()
d_good["volumes"] = volume_spike_at_end()

score_bull   = buy(d_good, btc="bull")
score_bear   = buy(d_good, btc="bear")
score_crash  = buy(d_good, btc="crash")
score_neutral= buy(d_good, btc="neutral")

test(f"bull > neutral > bear > crash order holds ({score_bull} > {score_neutral} > {score_bear} > {score_crash})",
     score_bull > score_neutral > score_bear > score_crash)

test(f"BTC crash alone pushes buy score below 50 (got {score_crash})",
     score_crash < 50)

test(f"BTC bull vs crash gap >= 25 pts ({score_bull} - {score_crash})",
     score_bull - score_crash >= 25)


# ══════════════════════════════════════════════════════════════════════════════
#  12 · Score ordering: buy < hold < sell scorers are independent
# ══════════════════════════════════════════════════════════════════════════════
print("\n── 12 Scorer independence ──")

# A bad buy environment should score badly on buy but not necessarily on hold
# (hold evaluates the CURRENT position, not whether to enter)
d_bad_buy = accelerating_down()
buy_s  = buy(d_bad_buy, btc="bear")
hold_s = hold(d_bad_buy, price=95.0, buy_price=100.0, hours_held=0.5, btc="neutral")
test(f"bad buy env can have independent hold score (buy={buy_s}, hold={hold_s})",
     isinstance(buy_s, int) and isinstance(hold_s, int))

# Sell scorer is independent of buy scorer
sell_s = sell(d_bad_buy, price=95.0, buy_price=100.0, hours_held=0.5, btc="neutral")
test(f"sell scorer returns independently from buy scorer (sell={sell_s})",
     isinstance(sell_s, int))


# ══════════════════════════════════════════════════════════════════════════════
#  Summary
# ══════════════════════════════════════════════════════════════════════════════
total = PASS + FAIL
print(f"\n{'='*55}")
print(f"  {total} tests   PASSED: {PASS}   FAILED: {FAIL}")
print(f"{'='*55}\n")
sys.exit(0 if FAIL == 0 else 1)
