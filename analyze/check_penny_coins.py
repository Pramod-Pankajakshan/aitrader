#!/usr/bin/env python3
"""
check_penny_coins.py — 30-day daily high/low for BONK and PENGU on Binance.US
Run from: /Users/pramod/Documents/bot/
Usage: python3 check_penny_coins.py
"""

import json, time, hmac, hashlib, urllib.request, urllib.parse, datetime, os, sys

# ── Load API keys from bot config ──────────────────────────────────────────
CONFIG_PATH = os.path.join(os.path.dirname(__file__), "config.json")
try:
    with open(CONFIG_PATH) as f:
        cfg = json.load(f)
    API_KEY    = cfg.get("api_key") or cfg.get("binance_api_key", "")
    API_SECRET = cfg.get("api_secret") or cfg.get("binance_api_secret", "")
except Exception:
    API_KEY = API_SECRET = ""

BASE = "https://api.binance.us"

def public_get(path, params=None):
    url = BASE + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"X-MBX-APIKEY": API_KEY})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read())

def fetch_daily(symbol, days=30):
    """Fetch daily klines — open/high/low/close/volume."""
    return public_get("/api/v3/klines", {
        "symbol":   symbol,
        "interval": "1d",
        "limit":    days,
    })

COINS = ["BONKUSDT", "PENGUUSDT"]

for sym in COINS:
    print(f"\n{'='*58}")
    print(f"  {sym}  —  last 30 days daily candles")
    print(f"{'='*58}")
    print(f"  {'Date':<12} {'Open':>10} {'Low':>10} {'High':>10} {'Close':>10} {'Range%':>7}")
    print(f"  {'-'*62}")
    try:
        klines = fetch_daily(sym, 30)
        lows, highs, ranges = [], [], []
        for k in klines:
            date  = datetime.datetime.fromtimestamp(k[0]/1000).strftime("%Y-%m-%d")
            o, h, l, c = float(k[1]), float(k[2]), float(k[3]), float(k[4])
            vol   = float(k[5])
            rng   = (h - l) / l * 100
            lows.append(l); highs.append(h); ranges.append(rng)
            # auto-format: use more decimals for tiny prices
            dec = 8 if c < 0.001 else (6 if c < 0.01 else 4)
            fmt = f"{{:.{dec}f}}"
            print(f"  {date:<12} {fmt.format(o):>10} {fmt.format(l):>10} {fmt.format(h):>10} {fmt.format(c):>10} {rng:>6.1f}%")

        print(f"  {'-'*62}")
        dec = 8 if min(lows) < 0.001 else (6 if min(lows) < 0.01 else 4)
        fmt = f"{{:.{dec}f}}"
        avg_rng = sum(ranges) / len(ranges)
        max_rng = max(ranges)
        print(f"  {'30d SUMMARY':<12} {'':>10} {fmt.format(min(lows)):>10} {fmt.format(max(highs)):>10} {'':>10} {avg_rng:>6.1f}% avg")
        print(f"  {'':12} {'':>10} {'':>10} {'':>10} {'':>10} {max_rng:>6.1f}% max")
        print(f"\n  Bot suitability for {sym}:")
        print(f"    Avg daily range : {avg_rng:.1f}%  (need >2.5% to trade profitably)")
        print(f"    Max daily range : {max_rng:.1f}%")
        if avg_rng >= 5:
            print(f"    ✅ HIGH volatility — good candidate for $10 trade_usd")
        elif avg_rng >= 2.5:
            print(f"    ⚠️  MODERATE — might work, watch closely")
        else:
            print(f"    ❌ LOW volatility — not worth adding, won't hit sell targets")

    except Exception as e:
        print(f"  ERROR: {e}")
        print(f"  (Check API key in config.json or network connection)")

print(f"\n{'='*58}\n")
