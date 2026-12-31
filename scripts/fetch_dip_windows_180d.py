#!/usr/bin/env python3
"""
fetch_dip_windows_180d.py — v2
================================
Pulls 180 days of 1h candles for all 20 traded tokens from Kraken.
Steps backward in time manually (6 calls × 720 candles = 4320 candles ≈ 180d).

Run on Mac or Mint:
    cd ~/Documents/bot && python3 fetch_dip_windows_180d.py
"""

import urllib.request, json, time, datetime, collections, os

ALL_TOKENS = {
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
    "THETA":  "THETAUSD",
    "ATOM":   "ATOMUSD",
    "PENGU":  "PENGUUSD",
}

INTERVAL  = 60        # 1h candles
DAYS      = 180
BATCH_DAYS = 29       # ~696 candles per batch (safely under 720 limit)
BASE      = "https://api.kraken.com/0/public/OHLC"
BOT_DIR   = os.path.dirname(os.path.abspath(__file__))
OUT_FILE  = os.path.join(BOT_DIR, "claude_data", "dip_windows.json")


def fetch_batch(pair, since):
    url = f"{BASE}?pair={pair}&interval={INTERVAL}&since={since}"
    try:
        req  = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        resp = urllib.request.urlopen(req, timeout=20)
        data = json.loads(resp.read())
        if data.get("error"):
            print(f"    Kraken error: {data['error']}")
            return []
        result = data.get("result", {})
        for k, v in result.items():
            if k != "last" and isinstance(v, list):
                return v
        return []
    except Exception as e:
        print(f"    Error: {e}")
        return []


def get_180d_candles(sym, pair):
    """
    Step backward in time: fetch 6 windows of ~29 days each.
    Window 1: 30d ago → now
    Window 2: 60d ago → 30d ago
    ...
    Window 6: 180d ago → 150d ago
    """
    now      = int(time.time())
    all_c    = []
    windows  = DAYS // BATCH_DAYS + 1   # 7 windows

    for w in range(windows):
        window_end   = now - (w * BATCH_DAYS * 24 * 3600)
        window_start = now - ((w + 1) * BATCH_DAYS * 24 * 3600)
        batch = fetch_batch(pair, window_start)
        # Filter to only candles within this window
        batch = [c for c in batch if window_start <= int(c[0]) <= window_end]
        if batch:
            all_c.extend(batch)
            print(f"    window {w+1}/{windows}: {len(batch)} candles", flush=True)
        else:
            print(f"    window {w+1}/{windows}: empty", flush=True)
        time.sleep(1.2)

    # Deduplicate and sort
    seen, uniq = set(), []
    for c in all_c:
        if c[0] not in seen:
            seen.add(c[0])
            uniq.append(c)
    uniq.sort(key=lambda x: x[0])
    return uniq


def to_dict(candles):
    by_date = collections.defaultdict(list)
    for c in candles:
        dt = datetime.datetime.utcfromtimestamp(int(c[0]))
        by_date[dt.strftime("%Y-%m-%d")].append({
            "hour":  dt.hour,
            "open":  float(c[1]),
            "high":  float(c[2]),
            "low":   float(c[3]),
            "close": float(c[4]),
            "vol":   round(float(c[6]), 3),
        })
    return dict(by_date)


def main():
    results = {}
    total   = len(ALL_TOKENS)

    print(f"Fetching 180d candles for {total} tokens (~{total * 7 * 1.2 / 60:.0f} min)...")
    print()

    for i, (sym, pair) in enumerate(sorted(ALL_TOKENS.items()), 1):
        print(f"[{i:>2}/{total}] {sym} ({pair})")
        candles = get_180d_candles(sym, pair)
        if candles:
            results[sym] = to_dict(candles)
            days = len(results[sym])
            print(f"    ✓ {len(candles)} candles across {days} days")
        else:
            print(f"    ✗ FAILED")
        print()

    os.makedirs(os.path.dirname(OUT_FILE), exist_ok=True)
    with open(OUT_FILE, "w") as f:
        json.dump(results, f)

    print("=" * 50)
    print(f"Saved {len(results)} tokens → {OUT_FILE}")
    for sym in sorted(results):
        days  = len(results[sym])
        total_c = sum(len(v) for v in results[sym].values())
        print(f"  {sym:<8} {days:>3} days  {total_c:>5} candles")


if __name__ == "__main__":
    main()
