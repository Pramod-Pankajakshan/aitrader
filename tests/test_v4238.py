#!/usr/bin/env python3
"""
test_v4238.py — Unit tests for v4.2.38 features
  - sell_target()      dynamic sell % based on F&G
  - hold_limit_hours() max hold time based on F&G
  - FORCE_SELL_MIN_GAIN = 0.2
  - force-sell logic in should_sell()

Run:
    python3 test_v4238.py
"""

import sys
import time

# ─── Inline the functions under test (mirrors simplebot.py exactly) ───────────

_fear_greed_cache = {"value": 27}

def score_floor():
    fg = _fear_greed_cache["value"]
    if fg <= 24: return 33
    if fg <= 35: return 35
    if fg <= 59: return 45
    if fg <= 79: return 52
    return 58

def sell_target():
    fg = _fear_greed_cache["value"]
    if fg <= 24: return 1.2
    if fg <= 35: return 1.5
    if fg <= 59: return 2.5
    if fg <= 79: return 3.0
    return 3.5

def hold_limit_hours():
    fg = _fear_greed_cache["value"]
    if fg <= 24: return 2
    if fg <= 35: return 3
    if fg <= 59: return 5
    if fg <= 79: return 8
    return 10

FORCE_SELL_MIN_GAIN = 0.2

# ─── Inline force-sell logic (mirrors should_sell() excerpt) ──────────────────

def force_sell_check(pos, price):
    """
    Returns True if the time-based force-sell should fire.
    Mirrors the block added in should_sell() in v4.2.38.
    """
    buy_price = pos["buy_price"]
    if price <= buy_price:
        return False   # standard guard — never sell at a loss
    gain_pct   = (price - buy_price) / buy_price * 100
    buy_ts     = pos.get("buy_timestamp", pos.get("time", time.time()))
    hours_held = (time.time() - buy_ts) / 3600
    limit_h    = hold_limit_hours()
    if hours_held >= limit_h and gain_pct > FORCE_SELL_MIN_GAIN:
        return True
    return False

# ─── Test runner ──────────────────────────────────────────────────────────────

PASS = 0
FAIL = 0
_tests = []

def test(label, expr):
    global PASS, FAIL
    if expr:
        print(f"  ✅  {label}")
        PASS += 1
    else:
        print(f"  ❌  FAIL: {label}")
        FAIL += 1

# ══════════════════════════════════════════════════════════════════════════════
#  01 · sell_target()
# ══════════════════════════════════════════════════════════════════════════════
print("\n── 01 sell_target() ──")

cases = [
    (0,  1.2), (10, 1.2), (24, 1.2),   # Extreme Fear
    (25, 1.5), (30, 1.5), (35, 1.5),   # Fear
    (36, 2.5), (50, 2.5), (59, 2.5),   # Neutral
    (60, 3.0), (70, 3.0), (79, 3.0),   # Greed
    (80, 3.5), (90, 3.5), (99, 3.5),   # Extreme Greed
]
for fg, expected in cases:
    _fear_greed_cache["value"] = fg
    got = sell_target()
    test(f"F&G={fg:2d} → {expected}%", got == expected)

# ══════════════════════════════════════════════════════════════════════════════
#  02 · hold_limit_hours()
# ══════════════════════════════════════════════════════════════════════════════
print("\n── 02 hold_limit_hours() ──")

cases_h = [
    (0,  2), (10, 2), (24, 2),
    (25, 3), (30, 3), (35, 3),
    (36, 5), (50, 5), (59, 5),
    (60, 8), (70, 8), (79, 8),
    (80, 10), (90, 10), (99, 10),
]
for fg, expected in cases_h:
    _fear_greed_cache["value"] = fg
    got = hold_limit_hours()
    test(f"F&G={fg:2d} → {expected}h", got == expected)

# ══════════════════════════════════════════════════════════════════════════════
#  03 · FORCE_SELL_MIN_GAIN constant
# ══════════════════════════════════════════════════════════════════════════════
print("\n── 03 FORCE_SELL_MIN_GAIN ──")
test("value = 0.2", FORCE_SELL_MIN_GAIN == 0.2)

# ══════════════════════════════════════════════════════════════════════════════
#  04 · force-sell fires correctly
# ══════════════════════════════════════════════════════════════════════════════
print("\n── 04 force-sell logic ──")

_fear_greed_cache["value"] = 30   # Fear → limit=3h

buy = 100.0

# Should fire: 3h held, +0.3% (above 0.2% min)
pos = {"buy_price": buy, "buy_timestamp": time.time() - 3*3600}
test("fires at 3h + 0.3% gain (Fear market)", force_sell_check(pos, buy * 1.003) is True)

# Should NOT fire at exactly 0.2% — must be strictly greater
# Use buy_price=1000 so 0.2% = exactly $2.00 with no float drift
pos2 = {"buy_price": 1000.0, "buy_timestamp": time.time() - 3*3600}
test("does NOT fire at 3h + exactly 0.20% (must be > not >=)", force_sell_check(pos2, 1002.0) is False)

# Should NOT fire: gain < 0.2%
pos = {"buy_price": buy, "buy_timestamp": time.time() - 3*3600}
test("does NOT fire at 3h + 0.19% gain (below min)", force_sell_check(pos, buy * 1.0019) is False)

# Should NOT fire: held only 1h
pos = {"buy_price": buy, "buy_timestamp": time.time() - 1*3600}
test("does NOT fire at 1h + 0.5% (too soon)", force_sell_check(pos, buy * 1.005) is False)

# Should NOT fire: at a loss
pos = {"buy_price": buy, "buy_timestamp": time.time() - 5*3600}
test("does NOT fire at loss price", force_sell_check(pos, buy * 0.99) is False)

# Should NOT fire: at exactly buy price
pos = {"buy_price": buy, "buy_timestamp": time.time() - 5*3600}
test("does NOT fire at exactly buy price", force_sell_check(pos, buy) is False)

# Greed market: limit=8h — should NOT fire at 3h
_fear_greed_cache["value"] = 65   # Greed
pos = {"buy_price": buy, "buy_timestamp": time.time() - 3*3600}
test("does NOT fire at 3h in Greed (limit=8h)", force_sell_check(pos, buy * 1.003) is False)

# Greed market: fires at 8h
pos = {"buy_price": buy, "buy_timestamp": time.time() - 8*3600}
test("fires at 8h + 0.3% in Greed market", force_sell_check(pos, buy * 1.003) is True)

# Extreme Fear: limit=2h
_fear_greed_cache["value"] = 15   # Extreme Fear
pos = {"buy_price": buy, "buy_timestamp": time.time() - 2*3600}
test("fires at 2h + 0.3% in Extreme Fear", force_sell_check(pos, buy * 1.003) is True)

pos = {"buy_price": buy, "buy_timestamp": time.time() - 1.9*3600}
test("does NOT fire at 1.9h in Extreme Fear (limit=2h)", force_sell_check(pos, buy * 1.003) is False)

# Falls back to 'time' if buy_timestamp absent
_fear_greed_cache["value"] = 30   # Fear → limit=3h
pos = {"buy_price": buy, "time": time.time() - 3*3600}   # no buy_timestamp
test("falls back to 'time' key when buy_timestamp absent", force_sell_check(pos, buy * 1.003) is True)

# ══════════════════════════════════════════════════════════════════════════════
#  Summary
# ══════════════════════════════════════════════════════════════════════════════
total = PASS + FAIL
print(f"\n{'='*50}")
print(f"  {total} tests — PASSED: {PASS}   FAILED: {FAIL}")
print(f"{'='*50}\n")
sys.exit(0 if FAIL == 0 else 1)
