"""
fetch_btc.py — Pull full BTC weekly history from Binance.US
Saves to btc_weekly_full.json in bot folder
"""
import requests
import json
import time
from datetime import datetime

HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"}

def fetch_all_weekly(symbol="BTCUSDT"):
    url = "https://api.binance.us/api/v3/klines"
    all_candles = []
    end_time = None
    limit = 1000

    print(f"Fetching {symbol} weekly candles from Binance.US...")

    while True:
        params = {"symbol": symbol, "interval": "1w", "limit": limit}
        if end_time:
            params["endTime"] = end_time

        try:
            resp = requests.get(url, params=params, headers=HEADERS, timeout=15)
            print(f"  HTTP {resp.status_code}")
            if resp.status_code != 200:
                print(f"  Error: {resp.text[:300]}")
                break
            data = resp.json()
        except Exception as e:
            print(f"  Exception: {e}")
            break

        if not data or not isinstance(data, list):
            print(f"  Unexpected: {str(data)[:200]}")
            break

        all_candles = data + all_candles
        oldest_dt = datetime.utcfromtimestamp(data[0][0] / 1000).strftime('%Y-%m-%d')
        print(f"  {len(all_candles):4d} candles — oldest: {oldest_dt}")

        if len(data) < limit:
            break
        end_time = data[0][0] - 1
        time.sleep(0.3)

    return all_candles

candles = fetch_all_weekly()

if not candles:
    print("\nFailed to fetch candles.")
else:
    out_path = "/Users/pramod/Documents/bot/btc_weekly_full.json"
    with open(out_path, "w") as f:
        json.dump(candles, f)
    oldest = datetime.utcfromtimestamp(candles[0][0] / 1000).strftime('%Y-%m-%d')
    newest = datetime.utcfromtimestamp(candles[-1][0] / 1000).strftime('%Y-%m-%d')
    print(f"\nDone! Saved {len(candles)} candles to {out_path}")
    print(f"Range: {oldest}  →  {newest}")
