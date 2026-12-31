#!/usr/bin/env python3
"""
Fetch XRP daily candles for 1 year to find the $1 period,
then pull hourly around that zone for opportunity analysis.
Run from bot folder: python3 fetch_xrp_long.py
"""
import requests, time, csv, os
from datetime import datetime, timezone

BASE   = "https://api.binance.us/api/v3"
OUT    = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
os.makedirs(OUT, exist_ok=True)

now_ms = int(datetime.now(tz=timezone.utc).timestamp() * 1000)

# ── Step 1: daily candles for 365 days to find $1 region ─────────────────────
print("Fetching XRP daily candles (365 days)…")
r = requests.get(f"{BASE}/klines", params={
    "symbol": "XRPUSDT", "interval": "1d", "limit": 365,
    "startTime": now_ms - 365 * 24 * 3600 * 1000,
}, timeout=30)
r.raise_for_status()
daily = [(datetime.fromtimestamp(row[0]/1000, tz=timezone.utc).strftime("%Y-%m-%d"),
          float(row[3]),   # low
          float(row[4]),   # close
          float(row[2]))   # high
         for row in r.json()]

print(f"\n── XRP daily (last 365 days) ───────────────────────────────")
print(f"  {'Date':<12} {'Low':>9} {'Close':>9} {'High':>9}")
for date, low, close, high in daily:
    marker = " ◀ $1 zone" if low <= 1.05 else ""
    print(f"  {date:<12} ${low:>8.4f} ${close:>8.4f} ${high:>8.4f}{marker}")

# Find $1 zone
sub1 = [(date, low, close, high) for date, low, close, high in daily if low <= 1.10]
if sub1:
    print(f"\n  Days where LOW ≤ $1.10: {len(sub1)}")
    print(f"  First: {sub1[0][0]}   Last: {sub1[-1][0]}")
    abs_low  = min(r[1] for r in sub1)
    abs_high = max(r[3] for r in sub1)
    print(f"  Range in that zone: ${abs_low:.4f} → ${abs_high:.4f}")
    gain = (abs_high - abs_low) / abs_low * 100
    profit = 20 * gain / 100
    print(f"  Low→High: +{gain:.1f}%  = ${profit:.2f} on $20")
else:
    print("\n  ⚠️  XRP never touched $1.10 in the last 365 days")
    print(f"  All-time low in period: ${min(r[1] for r in daily):.4f}  ({min(daily, key=lambda x: x[1])[0]})")
    print(f"  All-time high in period: ${max(r[3] for r in daily):.4f}  ({max(daily, key=lambda x: x[3])[0]})")

# ── Save daily CSV ────────────────────────────────────────────────────────────
daily_csv = os.path.join(OUT, "xrp_daily_365d.csv")
with open(daily_csv, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["date", "low", "close", "high"])
    for row in daily:
        w.writerow([row[0], f"{row[1]:.5f}", f"{row[2]:.5f}", f"{row[3]:.5f}"])
print(f"\n✅  Saved {daily_csv}")
