#!/usr/bin/env python3
"""
fetch_missing_dip_windows.py
============================
Fetches 180d candles for ALL approved tokens and merges into
claude_data/dip_windows.json.

Run on Mac or Mint (Kraken access required):
    cd ~/Documents/bot && python3 fetch_missing_dip_windows.py
"""

import urllib.request, json, time, datetime, collections, os

# ALL approved traded tokens (BTC/ETH excluded — analysis only)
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

INTERVAL = 60       # 1h candles
DAYS     = 180
BASE     = "https://api.kraken.com/0/public/OHLC"
BOT_DIR  = os.path.dirname(os.path.abspath(__file__))
OUT_FILE = os.path.join(BOT_DIR, "claude_data", "dip_windows.json")


def fetch_kraken(pair, since):
    url = f"{BASE}?pair={pair}&interval={INTERVAL}&since={since}"
    try:
        req  = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        resp = urllib.request.urlopen(req, timeout=15)
        data = json.loads(resp.read())
        if data.get("error"):
            print(f"  Kraken error: {data['error']}")
            return [], 0
        result  = data.get("result", {})
        last    = result.get("last", 0)
        candles = []
        for k, v in result.items():
            if k != "last" and isinstance(v, list):
                candles = v
                break
        return candles, last
    except Exception as e:
        print(f"  Error: {e}")
        return [], 0


def get_candles(sym, pair):
    since      = int(time.time()) - (DAYS * 24 * 3600)
    all_c      = []
    calls      = 0
    while True:
        batch, last = fetch_kraken(pair, since)
        if not batch:
            break
        all_c.extend(batch)
        calls += 1
        if len(batch) < 700 or calls > 10:
            break
        since = last
        time.sleep(0.5)
    seen, uniq = set(), []
    for c in all_c:
        if c[0] not in seen:
            seen.add(c[0])
            uniq.append(c)
    uniq.sort(key=lambda x: x[0])
    return uniq


def candles_to_dict(candles):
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
    # Load existing
    existing = {}
    if os.path.exists(OUT_FILE):
        with open(OUT_FILE) as f:
            existing = json.load(f)
        print(f"Loaded existing data for: {sorted(existing.keys())}")

    missing = {s: p for s, p in ALL_TOKENS.items() if s not in existing}
    present = [s for s in ALL_TOKENS if s in existing]

    if not missing:
        print("All tokens already present. Re-fetching all to refresh 180d window...")
        missing = ALL_TOKENS

    print(f"\nFetching {len(missing)} tokens: {sorted(missing.keys())}")
    print(f"Already present (skipping): {sorted(present)}\n")

    for sym, pair in sorted(missing.items()):
        print(f"  {sym} ({pair})...", end=" ", flush=True)
        candles = get_candles(sym, pair)
        if candles:
            existing[sym] = candles_to_dict(candles)
            print(f"{len(candles)} candles ✓")
        else:
            print("FAILED — keeping old data if present")
        time.sleep(1.2)   # Kraken rate limit

    os.makedirs(os.path.dirname(OUT_FILE), exist_ok=True)
    with open(OUT_FILE, "w") as f:
        json.dump(existing, f)

    print(f"\nSaved → {OUT_FILE}")
    print(f"Tokens in file: {sorted(existing.keys())}")


if __name__ == "__main__":
    main()
