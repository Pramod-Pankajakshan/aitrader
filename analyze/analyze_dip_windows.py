#!/usr/bin/env python3
"""
analyze_dip_windows.py
======================
Pulls 90 days of 1h candles from Kraken (same source as the bot)
and finds recurring dip windows by hour-of-day and day-of-week.

Run on Mac or Mint:
    python3 analyze_dip_windows.py

Output: dip_windows.txt  +  printed to console
"""

import urllib.request, json, time, datetime, collections

# Kraken pair map  (sym -> Kraken pair name)
KRAKEN_PAIRS = {
    "XRP":    "XRPUSD",
    "SOL":    "SOLUSD",
    "DOGE":   "XDGUSD",
    "ADA":    "ADAUSD",
    "XLM":    "XLMUSD",
    "HBAR":   "HBARUSD",
    "UNI":    "UNIUSD",
    "LTC":    "LTCUSD",
    "ICP":    "ICPUSD",
    "LINK":   "LINKUSD",
    "RENDER": "RENDERUSD",
    "AVAX":   "AVAXUSD",
    "SUI":    "SUIUSD",
    "NEAR":   "NEARUSD",
    "ALGO":   "ALGOUSD",
    "DOT":    "DOTUSD",
    "FET":    "FETUSD",
    "BTC":    "XBTUSD",
    "ETH":    "ETHUSD",
}

INTERVAL   = 60          # minutes (1h candles)
DAYS       = 180
CANDLES    = DAYS * 24   # 4320
DAY_NAMES  = ["Mon","Tue","Wed","Thu","Fri","Sat","Sun"]

BASE = "https://api.kraken.com/0/public/OHLC"

def fetch_kraken(pair, since):
    """Fetch up to 720 1h candles from Kraken since unix timestamp."""
    url = f"{BASE}?pair={pair}&interval={INTERVAL}&since={since}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        resp = urllib.request.urlopen(req, timeout=15)
        data = json.loads(resp.read())
        if data.get("error"):
            print(f"  Kraken error: {data['error']}")
            return [], 0
        result = data.get("result", {})
        last   = result.get("last", 0)
        # Find the actual candle key (not "last")
        candles = []
        for k, v in result.items():
            if k != "last" and isinstance(v, list):
                candles = v
                break
        return candles, last
    except Exception as e:
        print(f"  !! Error: {e}")
        return [], 0

def get_90d_candles(sym, pair):
    """Pull 90 days of 1h candles via repeated Kraken calls."""
    since = int(time.time()) - (DAYS * 24 * 3600)
    all_candles = []
    calls = 0
    while True:
        batch, last = fetch_kraken(pair, since)
        if not batch:
            break
        all_candles.extend(batch)
        calls += 1
        # Kraken returns up to 720 candles; if we got a full batch, continue
        if len(batch) < 700 or calls > 10:
            break
        since = last
        time.sleep(0.5)   # Kraken rate limit: ~1 req/s public
    # deduplicate by timestamp
    seen = set()
    uniq = []
    for c in all_candles:
        if c[0] not in seen:
            seen.add(c[0])
            uniq.append(c)
    uniq.sort(key=lambda x: x[0])
    return uniq

def analyze(candles):
    """
    Kraken OHLC format: [time, open, high, low, close, vwap, volume, count]
    pct_change = (close - open) / open * 100
    """
    hour_changes   = collections.defaultdict(list)
    dow_changes    = collections.defaultdict(list)
    hour_dip_count = collections.defaultdict(int)

    for c in candles:
        ts  = int(c[0])
        dt  = datetime.datetime.utcfromtimestamp(ts)
        o   = float(c[1])
        cl  = float(c[4])
        if o == 0:
            continue
        pct = (cl - o) / o * 100
        hr  = dt.hour
        dow = dt.weekday()
        hour_changes[hr].append(pct)
        dow_changes[dow].append(pct)
        if pct < -0.5:
            hour_dip_count[hr] += 1

    hour_avg  = {h: sum(v)/len(v) for h, v in hour_changes.items()}
    dow_avg   = {d: sum(v)/len(v) for d, v in dow_changes.items()}

    total_per_hour = {h: len(v) for h, v in hour_changes.items()}
    hour_dip_freq  = {
        h: hour_dip_count[h] / total_per_hour[h] * 100
        for h in total_per_hour
    }
    worst_hours = sorted(hour_avg, key=lambda h: hour_avg[h])[:5]
    worst_days  = sorted(dow_avg,  key=lambda d: dow_avg[d])[:3]

    return {
        "hour_avg":      hour_avg,
        "dow_avg":       dow_avg,
        "worst_hours":   worst_hours,
        "worst_days":    worst_days,
        "hour_dip_freq": hour_dip_freq,
        "candle_count":  len(candles),
    }

def main():
    results = {}
    for sym, pair in KRAKEN_PAIRS.items():
        print(f"Fetching {sym} ({pair})...")
        candles = get_90d_candles(sym, pair)
        print(f"  {len(candles)} candles")
        if len(candles) < 100:
            print(f"  Skipping {sym} — not enough data")
            continue
        results[sym] = analyze(candles)

    # ── Build report ────────────────────────────────────────────────────────
    out = []
    out.append("=" * 70)
    out.append("DIP WINDOW ANALYSIS — 90 days 1h candles via Kraken")
    out.append(f"Generated: {datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}")
    out.append(f"Tokens analysed: {len(results)}")
    out.append("=" * 70)
    out.append("")

    for sym, r in results.items():
        n = r["candle_count"]
        out.append(f"{'─'*60}")
        out.append(f"  {sym}  ({n} candles, ~{n//24}d)")
        out.append(f"{'─'*60}")

        out.append("  Worst UTC hours (avg candle change):")
        for h in r["worst_hours"]:
            avg  = r["hour_avg"][h]
            freq = r["hour_dip_freq"].get(h, 0)
            out.append(f"    {h:02d}:00  avg={avg:+.3f}%   dips_>{0.5}% → {freq:.0f}% of candles")

        out.append("  Worst days:")
        for d in r["worst_days"]:
            avg = r["dow_avg"][d]
            out.append(f"    {DAY_NAMES[d]}  avg={avg:+.3f}%")

        out.append("  Best dip-buy windows (deepest avg drop = best entry):")
        for h in r["worst_hours"][:3]:
            avg  = r["hour_avg"][h]
            freq = r["hour_dip_freq"].get(h, 0)
            out.append(f"    {h:02d}:00 UTC  avg={avg:+.3f}%  dips {freq:.0f}% of candles")
        out.append("")

    # Cross-token hour heatmap
    out.append("=" * 70)
    out.append("CROSS-TOKEN: Hours where MOST tokens dip simultaneously")
    out.append("(These are the dangerous buy windows AND best dip-buy opportunities)")
    out.append("=" * 70)
    hour_dip_tokens = collections.defaultdict(list)
    for sym, r in results.items():
        for h in r["worst_hours"][:3]:
            hour_dip_tokens[h].append(sym)
    for h in sorted(hour_dip_tokens, key=lambda h: -len(hour_dip_tokens[h]))[:10]:
        syms = hour_dip_tokens[h]
        out.append(f"  {h:02d}:00 UTC  {len(syms):2d} tokens: {' '.join(syms)}")

    out.append("")
    out.append("=" * 70)
    out.append("CROSS-TOKEN: Days where MOST tokens dip simultaneously")
    out.append("=" * 70)
    day_dip_tokens = collections.defaultdict(list)
    for sym, r in results.items():
        for d in r["worst_days"][:2]:
            day_dip_tokens[d].append(sym)
    for d in sorted(day_dip_tokens, key=lambda d: -len(day_dip_tokens[d])):
        syms = day_dip_tokens[d]
        out.append(f"  {DAY_NAMES[d]}  {len(syms):2d} tokens: {' '.join(syms)}")

    report = "\n".join(out)
    print()
    print(report)

    with open("dip_windows.txt", "w") as f:
        f.write(report)
    print()
    print("✅ Saved to dip_windows.txt")

if __name__ == "__main__":
    main()
