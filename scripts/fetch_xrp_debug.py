#!/usr/bin/env python3
"""Quick XRP fetch + diagnosis — run from bot folder."""
import requests, time, csv, os
from datetime import datetime, timezone

BASE   = "https://api.binance.us/api/v3"
DAYS   = 13
LIMIT  = 1000
OUT    = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
os.makedirs(OUT, exist_ok=True)

now_ms   = int(datetime.now(tz=timezone.utc).timestamp() * 1000)
start_ms = now_ms - DAYS * 24 * 3600 * 1000

# ── Check what XRP symbols exist on Binance.US ────────────────────────────────
print("Checking available XRP symbols on Binance.US…")
r = requests.get(f"{BASE}/exchangeInfo", timeout=30)
r.raise_for_status()
xrp_syms = [s["symbol"] for s in r.json()["symbols"] if "XRP" in s["symbol"]]
print(f"  Found: {xrp_syms}\n")

# ── Fetch XRP/USDT minutely ───────────────────────────────────────────────────
TARGET = "XRPUSDT"
print(f"Fetching {TARGET} 1m candles for last {DAYS} days…")
all_rows = []
from_ms  = start_ms

page = 0
while from_ms < now_ms:
    params = {
        "symbol":    TARGET,
        "interval":  "1m",
        "startTime": from_ms,
        "endTime":   min(from_ms + LIMIT * 60 * 1000, now_ms),
        "limit":     LIMIT,
    }
    resp = requests.get(f"{BASE}/klines", params=params, timeout=30)
    resp.raise_for_status()
    rows = resp.json()
    if not rows:
        break
    for row in rows:
        ts    = datetime.fromtimestamp(row[0]/1000, tz=timezone.utc)
        close = float(row[4])
        all_rows.append((ts.strftime("%Y-%m-%d %H:%M UTC"), close))
    last_ms = rows[-1][0]
    from_ms = last_ms + 60_000
    page += 1
    print(f"  page {page}: {len(all_rows):,} candles so far", end="\r", flush=True)
    time.sleep(0.08)

print(f"\n  Total: {len(all_rows):,} candles")

# ── Diagnosis ─────────────────────────────────────────────────────────────────
prices = [p for _, p in all_rows]
if prices:
    low_p  = min(prices)
    high_p = max(prices)
    first_p = prices[0]
    last_p  = prices[-1]
    low_ts  = all_rows[prices.index(low_p)][0]
    high_ts = all_rows[prices.index(high_p)][0]

    print(f"\n── XRP 20-day summary ───────────────────────────────────")
    print(f"  First price : ${first_p:.5f}  ({all_rows[0][0]})")
    print(f"  Last price  : ${last_p:.5f}  ({all_rows[-1][0]})")
    print(f"  20d change  : {(last_p-first_p)/first_p*100:+.2f}%")
    print(f"  Low         : ${low_p:.5f}  @ {low_ts}")
    print(f"  High        : ${high_p:.5f}  @ {high_ts}")
    print(f"  Low→High    : +{(high_p-low_p)/low_p*100:.2f}%")
    print(f"\n  If low came AFTER high:")
    low_idx  = prices.index(low_p)
    high_idx = prices.index(high_p)
    if low_idx > high_idx:
        print(f"  ⚠️  Low (#{low_idx}) is after High (#{high_idx})")
        print(f"  → That's why algorithm found 0 trades: the lowest point")
        print(f"     is near the END of the data — nothing higher follows it.")
        # Find best opportunity: any earlier low with a higher later price
        best_profit = 0
        best = None
        for i in range(0, len(prices)-1, 10):  # sample every 10 min for speed
            buy_p = prices[i]
            future_high = max(prices[i+1:])
            gain = (future_high - buy_p) / buy_p * 100
            if gain > best_profit:
                best_profit = gain
                best = (all_rows[i][0], buy_p, future_high, gain)
        if best:
            print(f"\n  Best actual trade (any low→future high):")
            print(f"    Buy  @ ${best[1]:.5f}  ({best[0]})")
            print(f"    Sell @ ${best[2]:.5f}  → +{best[3]:.2f}%  = ${20*best[3]/100:.2f} on $20")
    else:
        print(f"  ✓ Low (#{low_idx}) is before High (#{high_idx}) — should have trades")

# ── Save raw CSV ──────────────────────────────────────────────────────────────
out_csv = os.path.join(OUT, "xrp_minutely_20d.csv")
with open(out_csv, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["timestamp_utc", "XRP_price"])
    for ts, p in all_rows:
        w.writerow([ts, f"{p:.6f}"])
print(f"\n✅  Saved {out_csv}")
