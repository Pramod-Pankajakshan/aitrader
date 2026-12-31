"""
fetch_btc_kraken.py — Pull full BTC weekly history from Kraken (FREE, no account needed)
Kraken OHLC goes back to 2013. interval=10080 = 1 week in minutes.
Saves raw candles to btc_weekly_kraken.json in the bot folder.
"""
import requests
import json
import time
from datetime import datetime

OUT = "/Users/pramod/Documents/bot/btc_weekly_kraken.json"
URL = "https://api.kraken.com/0/public/OHLC"
HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"}

def fetch_kraken_weekly():
    all_candles = []
    since = None  # start from earliest available

    print("Fetching XBTUSD weekly from Kraken (free API, goes to 2013)...")

    while True:
        params = {"pair": "XBTUSD", "interval": 10080}
        if since:
            params["since"] = since

        try:
            r = requests.get(URL, params=params, headers=HEADERS, timeout=20)
            print(f"  HTTP {r.status_code}")
            data = r.json()
        except Exception as e:
            print(f"  Error: {e}")
            break

        if data.get("error"):
            print(f"  API error: {data['error']}")
            break

        result = data.get("result", {})
        # Kraken returns {"result": {"XXBTZUSD": [...], "last": <timestamp>}}
        candles = result.get("XXBTZUSD") or result.get("XBTUSD") or []
        last = result.get("last")

        if not candles:
            print(f"  No candles in response. Keys: {list(result.keys())}")
            break

        # Kraken format: [time, open, high, low, close, vwap, volume, count]
        all_candles = candles + all_candles if since else candles
        oldest = datetime.utcfromtimestamp(candles[0][0]).strftime('%Y-%m-%d')
        newest = datetime.utcfromtimestamp(candles[-1][0]).strftime('%Y-%m-%d')
        print(f"  Got {len(candles)} candles | {oldest} → {newest} | total: {len(all_candles)}")

        # Kraken returns up to 720 candles per call; if fewer, we have all history
        if len(candles) < 720 or not last:
            break

        # Paginate backwards using 'since'
        since = candles[0][0]
        time.sleep(0.5)  # be polite

    return all_candles

candles = fetch_kraken_weekly()

if not candles:
    print("\nNo data returned.")
else:
    # Sort by timestamp ascending
    candles.sort(key=lambda x: x[0])
    with open(OUT, "w") as f:
        json.dump(candles, f)
    oldest = datetime.utcfromtimestamp(candles[0][0]).strftime('%Y-%m-%d')
    newest = datetime.utcfromtimestamp(candles[-1][0]).strftime('%Y-%m-%d')
    print(f"\nDone! Saved {len(candles)} weekly candles → {OUT}")
    print(f"Range: {oldest} → {newest}")
