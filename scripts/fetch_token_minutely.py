#!/usr/bin/env python3
"""
fetch_token_minutely.py
-----------------------
Fetch 20-day per-MINUTE OHLC data for ADA, SOL, XRP, XLM, HBAR, AVAX
from Binance.US and compute % change per minute.

Run from bot folder:
    python3 fetch_token_minutely.py

Outputs (in bot/data/):
    minutely_prices_20d.csv      — raw close price per minute
    minutely_pct_change_20d.csv  — % change vs previous minute

Stats written to: bot/data/minutely_stats_20d.txt
"""
import requests, time, csv, os
from datetime import datetime, timezone, timedelta

TOKENS  = ["ADA", "SOL", "XRP", "XLM", "HBAR", "AVAX"]
QUOTE   = "USDT"
DAYS    = 20
BASE    = "https://api.binance.us/api/v3"
LIMIT   = 1000   # max candles per Binance request

script_dir = os.path.dirname(os.path.abspath(__file__))
OUT_DIR    = os.path.join(script_dir, "data")
os.makedirs(OUT_DIR, exist_ok=True)

now_ms      = int(datetime.now(tz=timezone.utc).timestamp() * 1000)
start_ms    = now_ms - DAYS * 24 * 3600 * 1000
TOTAL_MINS  = DAYS * 24 * 60   # 28,800

def fetch_klines_paged(symbol):
    """Paginate through 1m klines for last 20 days. Returns list of (ts_str, close)."""
    url    = f"{BASE}/klines"
    result = []
    from_ms = start_ms

    while from_ms < now_ms:
        params = {
            "symbol":    f"{symbol}{QUOTE}",
            "interval":  "1m",
            "startTime": from_ms,
            "endTime":   min(from_ms + LIMIT * 60 * 1000, now_ms),
            "limit":     LIMIT,
        }
        r = requests.get(url, params=params, timeout=30)
        r.raise_for_status()
        rows = r.json()
        if not rows:
            break
        for row in rows:
            ts    = datetime.fromtimestamp(row[0] / 1000, tz=timezone.utc)
            close = float(row[4])
            result.append((ts.strftime("%Y-%m-%d %H:%M UTC"), close))
        # Advance past last returned candle
        last_open_ms = rows[-1][0]
        from_ms = last_open_ms + 60_000
        time.sleep(0.08)   # ~12 req/s — well under Binance rate limit

    return result

all_data = {}
for sym in TOKENS:
    print(f"  {sym}: fetching {TOTAL_MINS:,} candles (~{TOTAL_MINS//LIMIT + 1} pages)…",
          end=" ", flush=True)
    try:
        data = fetch_klines_paged(sym)
        all_data[sym] = data
        print(f"{len(data):,} ✓")
    except Exception as e:
        print(f"ERROR: {e}")
        all_data[sym] = []
    time.sleep(0.5)

# ── Align timestamps ─────────────────────────────────────────────────────────
print("\nAligning timestamps…", end=" ", flush=True)
all_ts = sorted(set(ts for rows in all_data.values() for ts, _ in rows))
print(f"{len(all_ts):,} unique minutes")

price_map = {sym: dict(rows) for sym, rows in all_data.items()}

# ── Write CSVs ───────────────────────────────────────────────────────────────
pct_path  = os.path.join(OUT_DIR, "minutely_pct_change_20d.csv")
raw_path  = os.path.join(OUT_DIR, "minutely_prices_20d.csv")
stat_path = os.path.join(OUT_DIR, "minutely_stats_20d.txt")

print(f"Writing {pct_path} …")
print(f"Writing {raw_path} …")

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
            pct_row.append(f"{(c-p)/p*100:.5f}" if c and p and p > 0 else "")
            if c:
                prev[s] = c

        pw.writerow([ts] + pct_row)

# ── Stats ─────────────────────────────────────────────────────────────────────
lines = [f"20-day per-minute stats  (generated {datetime.now(tz=timezone.utc).strftime('%Y-%m-%d %H:%M UTC')})",
         "=" * 70]

print("\n── 20-day summary ──────────────────────────────────────────────")
for sym in TOKENS:
    rows = [(ts, price_map[sym][ts]) for ts in all_ts if price_map[sym].get(ts)]
    if len(rows) < 2:
        lines.append(f"{sym:5s}: not enough data")
        continue
    pcts = [(rows[i][1]-rows[i-1][1])/rows[i-1][1]*100 for i in range(1, len(rows))]
    total   = (rows[-1][1]-rows[0][1])/rows[0][1]*100
    avg_p   = sum(pcts)/len(pcts)
    max_p   = max(pcts)
    min_p   = min(pcts)
    up_mins = sum(1 for p in pcts if p > 0)
    # moves > 0.2% (fee breakeven) in a single minute
    big_up   = sum(1 for p in pcts if p >= 0.2)
    big_down = sum(1 for p in pcts if p <= -0.2)

    line = (f"{sym:5s}: 20d={total:+6.1f}%  avg/min={avg_p:+.4f}%  "
            f"max={max_p:+.3f}%  min={min_p:+.3f}%  "
            f"up={up_mins:,}/{len(pcts):,}min  "
            f"spikes≥0.2%: +{big_up} / -{big_down}")
    print(f"  {line}")
    lines.append(line)

with open(stat_path, "w") as f:
    f.write("\n".join(lines) + "\n")

print(f"\n✅  Done")
print(f"    prices    → {raw_path}")
print(f"    % change  → {pct_path}")
print(f"    stats     → {stat_path}")
print(f"    rows      → {len(all_ts):,} per file")
approx_mb = len(all_ts) * len(TOKENS) * 14 / 1_000_000
print(f"    ~size     → {approx_mb:.0f} MB per CSV")
