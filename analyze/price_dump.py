#!/usr/bin/env python3
"""
price_dump.py — last 5 hours of 1-min prices per coin, with % change each minute
Output format:

XRP
  18:00  $1.0455   ---
  18:01  $1.0460  +0.05%
  18:02  $1.0431  -0.28%
  ...

SOL
  18:00  $73.44    ---
  ...
"""

import json
import time
import urllib.request
from datetime import datetime, timezone

BASE_URL = "https://api.binance.us"

TOKENS = {
    "XRP":    "XRPUSD",
    "SOL":    "SOLUSD",
    "ETH":    "ETHUSD",
    "XLM":    "XLMUSD",
    "ADA":    "ADAUSD",
    "DOGE":   "DOGEUSD",
    "ATOM":   "ATOMUSD",
    "NEAR":   "NEARUSD",
    "DOT":    "DOTUSD",
    "ALGO":   "ALGOUSD",
    "FET":    "FETUSD",
    "HBAR":   "HBARUSD",
    "UNI":    "UNIUSD",
    "ICP":    "ICPUSD",
    "LTC":    "LTCUSD",
    "THETA":  "THETAUSD",
    "RENDER": "RENDERUSD",
}

def fetch(pair):
    url = f"{BASE_URL}/api/v3/klines?symbol={pair}&interval=1m&limit=300"
    with urllib.request.urlopen(url, timeout=10) as r:
        data = json.loads(r.read())
    return [(int(k[0]), float(k[4])) for k in data]  # (ts_ms, close)

import sys
import io

# Capture all output to both terminal and file
class Tee:
    def __init__(self, *streams):
        self.streams = streams
    def write(self, data):
        for s in self.streams:
            s.write(data)
    def flush(self):
        for s in self.streams:
            s.flush()

_log_file = open("price_dump_output.txt", "w")
sys.stdout = Tee(sys.__stdout__, _log_file)

print("📡 Fetching 300 × 1-min candles from Binance.US...\n")

all_data = {}
for sym, pair in TOKENS.items():
    try:
        all_data[sym] = fetch(pair)
        print(f"  ✅ {sym}")
    except Exception as e:
        print(f"  ❌ {sym}: {e}")
    time.sleep(0.08)

print("\n" + "=" * 55)

csv_lines = ["coin,time,price,pct_change_from_prev"]

for sym, rows in all_data.items():
    print(f"\n{'─'*55}")
    print(f"  {sym}")
    print(f"{'─'*55}")
    print(f"  {'TIME':>5}  {'PRICE':>12}  {'% FROM PREV':>12}")
    print(f"  {'─'*5}  {'─'*12}  {'─'*12}")

    prev = None
    for ts, price in rows:
        dt = datetime.fromtimestamp(ts / 1000, tz=timezone.utc).strftime("%H:%M")
        if prev is None:
            pct_str = "     ---"
            csv_pct = "0.00"
        else:
            pct = (price - prev) / prev * 100
            pct_str = f"{pct:+.2f}%"
            csv_pct = f"{pct:.4f}"

        print(f"  {dt:>5}  ${price:>11.4f}  {pct_str:>12}")
        csv_lines.append(f"{sym},{dt},{price:.4f},{csv_pct}")
        prev = price

    # mini summary
    prices   = [p for _, p in rows]
    open_p   = prices[0]
    close_p  = prices[-1]
    low_p    = min(prices)
    high_p   = max(prices)
    net      = (close_p - open_p) / open_p * 100
    low_idx  = prices.index(low_p)
    low_dt   = datetime.fromtimestamp(rows[low_idx][0] / 1000, tz=timezone.utc).strftime("%H:%M")
    low_drop = (open_p - low_p) / open_p * 100

    print(f"\n  Open: ${open_p:.4f}  |  High: ${high_p:.4f}  |  Low: ${low_p:.4f} at {low_dt} (-{low_drop:.2f}%)  |  Now: ${close_p:.4f} ({net:+.2f}%)")

# Save CSV
out = "prices_5h.csv"
with open(out, "w") as f:
    f.write("\n".join(csv_lines))
print(f"\n\n✅ Saved full data to {out}")
print(f"✅ Saved readable output to price_dump_output.txt\n")

sys.stdout = sys.__stdout__
_log_file.close()
