#!/usr/bin/env python3
"""
fetch_token_hourly.py
---------------------
Fetch 20-day hourly OHLC data for ADA, SOL, XRP, XLM, HBAR, AVAX
from Binance.US and compute % change per hour.

Run from bot folder:
    python3 fetch_token_hourly.py

Outputs (in bot/data/):
    hourly_prices_20d.csv      — raw close price per hour
    hourly_pct_change_20d.csv  — % change vs previous hour
"""
import requests, time, csv, os
from datetime import datetime, timezone

TOKENS = ["ADA", "SOL", "XRP", "XLM", "HBAR", "AVAX"]
QUOTE  = "USDT"
DAYS   = 20
LIMIT  = 500   # Binance max per request; 20 days * 24h = 480 candles
BASE   = "https://api.binance.us/api/v3"

script_dir = os.path.dirname(os.path.abspath(__file__))
OUT_DIR    = os.path.join(script_dir, "data")
os.makedirs(OUT_DIR, exist_ok=True)

def fetch_klines(symbol):
    """Return list of (timestamp_utc_str, close_price) for last 20 days, hourly."""
    url    = f"{BASE}/klines"
    params = {"symbol": f"{symbol}{QUOTE}", "interval": "1h", "limit": LIMIT}
    r = requests.get(url, params=params, timeout=30)
    r.raise_for_status()
    rows = r.json()
    # Each row: [open_time, open, high, low, close, volume, ...]
    result = []
    for row in rows:
        ts    = datetime.fromtimestamp(row[0] / 1000, tz=timezone.utc)
        close = float(row[4])
        result.append((ts.strftime("%Y-%m-%d %H:00 UTC"), close))
    return result

all_data = {}
for sym in TOKENS:
    print(f"  Fetching {sym}…", end=" ", flush=True)
    try:
        data = fetch_klines(sym)
        all_data[sym] = data
        print(f"{len(data)} candles ✓")
    except Exception as e:
        print(f"ERROR: {e}")
        all_data[sym] = []
    time.sleep(0.3)

# ── Align timestamps ─────────────────────────────────────────────────────────
all_ts = sorted(set(ts for rows in all_data.values() for ts, _ in rows))

price_map = {sym: dict(rows) for sym, rows in all_data.items()}

# ── Write CSVs ───────────────────────────────────────────────────────────────
pct_path = os.path.join(OUT_DIR, "hourly_pct_change_20d.csv")
raw_path  = os.path.join(OUT_DIR, "hourly_prices_20d.csv")

with open(pct_path, "w", newline="") as fp, open(raw_path, "w", newline="") as fr:
    pw = csv.writer(fp)
    rw = csv.writer(fr)

    pw.writerow(["timestamp_utc"] + [f"{s}_pct_chg" for s in TOKENS])
    rw.writerow(["timestamp_utc"] + [f"{s}_price"   for s in TOKENS])

    prev = {s: None for s in TOKENS}

    for ts in all_ts:
        cur = {s: price_map[s].get(ts) for s in TOKENS}

        rw.writerow([ts] + [f"{cur[s]:.6f}" if cur[s] else "" for s in TOKENS])

        pct_row = []
        for s in TOKENS:
            c, p = cur[s], prev[s]
            pct_row.append(f"{(c-p)/p*100:.4f}" if c and p and p > 0 else "")
            if c:
                prev[s] = c

        pw.writerow([ts] + pct_row)

print(f"\n✅  {len(all_ts)} hourly rows saved")
print(f"    prices   → {raw_path}")
print(f"    % change → {pct_path}")

# ── Print quick stats ─────────────────────────────────────────────────────────
print("\n── 20-day summary ──────────────────────────────────────────────")
for sym in TOKENS:
    rows = [(ts, price_map[sym][ts]) for ts in all_ts if price_map[sym].get(ts)]
    if len(rows) < 2:
        print(f"  {sym:5s}: not enough data")
        continue
    pcts = [(rows[i][1]-rows[i-1][1])/rows[i-1][1]*100 for i in range(1, len(rows))]
    total = (rows[-1][1]-rows[0][1])/rows[0][1]*100
    print(f"  {sym:5s}: 20d={total:+6.1f}%  "
          f"avg_hourly={sum(pcts)/len(pcts):+.3f}%  "
          f"max={max(pcts):+.2f}%  min={min(pcts):+.2f}%  "
          f"up={sum(1 for p in pcts if p>0)}/{len(pcts)} hrs")
