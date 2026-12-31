#!/usr/bin/env python3
"""
Fetch XRP 1-minute data Aug 18–26 2026 and find every opportunity.
Run from bot folder: python3 fetch_xrp_aug18_26.py
"""
import requests, time, csv, os
from datetime import datetime, timezone

BASE  = "https://api.binance.us/api/v3"
OUT   = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
os.makedirs(OUT, exist_ok=True)

# Aug 18 00:00 UTC → Aug 26 23:59 UTC
start_ms = int(datetime(2026, 8, 18, 0, 0, tzinfo=timezone.utc).timestamp() * 1000)
end_ms   = int(datetime(2026, 8, 26, 23, 59, tzinfo=timezone.utc).timestamp() * 1000)
LIMIT    = 1000

print("Fetching XRP 1m candles Aug 18–26 2026…")
all_rows = []
from_ms  = start_ms

while from_ms < end_ms:
    params = {
        "symbol":    "XRPUSDT",
        "interval":  "1m",
        "startTime": from_ms,
        "endTime":   min(from_ms + LIMIT * 60 * 1000, end_ms),
        "limit":     LIMIT,
    }
    r = requests.get(f"{BASE}/klines", params=params, timeout=30)
    r.raise_for_status()
    rows = r.json()
    if not rows:
        break
    for row in rows:
        ts    = datetime.fromtimestamp(row[0]/1000, tz=timezone.utc)
        open_ = float(row[1])
        high  = float(row[2])
        low   = float(row[3])
        close = float(row[4])
        vol   = float(row[5])
        all_rows.append((ts.strftime("%Y-%m-%d %H:%M UTC"), open_, high, low, close, vol))
    from_ms = rows[-1][0] + 60_000
    print(f"  {len(all_rows):,} candles…", end="\r", flush=True)
    time.sleep(0.08)

print(f"\n  {len(all_rows):,} candles fetched")

prices = [r[4] for r in all_rows]   # close prices

# ── Key stats ─────────────────────────────────────────────────────────────────
low_p  = min(prices);  low_ts  = all_rows[prices.index(low_p)][0]
high_p = max(prices);  high_ts = all_rows[prices.index(high_p)][0]

print(f"\n── Aug 18–26 XRP summary ────────────────────────────────────")
print(f"  Open  : ${prices[0]:.5f}  ({all_rows[0][0]})")
print(f"  Close : ${prices[-1]:.5f}  ({all_rows[-1][0]})")
print(f"  Low   : ${low_p:.5f}  @ {low_ts}")
print(f"  High  : ${high_p:.5f}  @ {high_ts}")
print(f"  Move  : +{(high_p-low_p)/low_p*100:.2f}%  (${20*(high_p-low_p)/low_p:.2f} on $20)")

# ── Day-by-day breakdown ──────────────────────────────────────────────────────
print(f"\n── Day-by-day ───────────────────────────────────────────────")
days = {}
for ts, o, h, l, c, v in all_rows:
    day = ts[:10]
    if day not in days:
        days[day] = {"open": o, "high": h, "low": l, "close": c, "vol": v, "rows": []}
    days[day]["high"]  = max(days[day]["high"], h)
    days[day]["low"]   = min(days[day]["low"],  l)
    days[day]["close"] = c
    days[day]["vol"]  += v
    days[day]["rows"].append(c)

prev_c = None
for day, d in sorted(days.items()):
    chg  = f"{(d['close']-prev_c)/prev_c*100:+.2f}%" if prev_c else "  —"
    dchg = f"{(d['close']-d['open'])/d['open']*100:+.2f}%"
    print(f"  {day}  open=${d['open']:.4f}  low=${d['low']:.4f}  "
          f"high=${d['high']:.4f}  close=${d['close']:.4f}  "
          f"day={dchg:>7}  vs_prev={chg:>7}  vol={d['vol']:,.0f}")
    prev_c = d["close"]

# ── Every $20 opportunity (local low → best future high, ≥0.2%) ───────────────
print(f"\n── All $20 opportunities (buy local dip → best future high ≥0.2%) ──")
ops = []
n   = len(prices)
i   = 0
while i < n:
    buy_p = prices[i]
    # local low: lower than surrounding 5 candles
    left  = min(prices[max(0,i-5):i])   if i > 0 else buy_p
    right = min(prices[i+1:i+6])        if i+1 < n else buy_p
    if buy_p <= left and buy_p <= right:
        best_sell = buy_p
        best_j    = i
        for j in range(i+1, n):
            if prices[j] > best_sell:
                best_sell = prices[j]
                best_j    = j
        gain = (best_sell - buy_p) / buy_p * 100
        if gain >= 0.2:
            profit   = 20 * gain / 100
            hold_min = best_j - i
            ops.append({
                "buy_ts":    all_rows[i][0],
                "sell_ts":   all_rows[best_j][0],
                "buy_p":     buy_p,
                "sell_p":    best_sell,
                "gain_pct":  gain,
                "profit":    profit,
                "hold_min":  hold_min,
            })
            i = best_j + 1
            continue
    i += 1

total = sum(o["profit"] for o in ops)
print(f"  Found {len(ops)} trades  |  Total profit: ${total:.2f}")
print()
for o in ops:
    h, m = divmod(o["hold_min"], 60)
    print(f"  BUY  {o['buy_ts']}  @ ${o['buy_p']:.5f}")
    print(f"  SELL {o['sell_ts']} @ ${o['sell_p']:.5f}  "
          f"+{o['gain_pct']:.2f}% = ${o['profit']:.2f}  "
          f"(held {h}h {m}m)")
    print()

# ── Save CSV ──────────────────────────────────────────────────────────────────
out_csv = os.path.join(OUT, "xrp_aug18_26_minutely.csv")
with open(out_csv, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["timestamp_utc","open","high","low","close","volume"])
    for row in all_rows:
        w.writerow([row[0], f"{row[1]:.5f}", f"{row[2]:.5f}",
                    f"{row[3]:.5f}", f"{row[4]:.5f}", f"{row[5]:.2f}"])
print(f"✅  Saved {out_csv}")
