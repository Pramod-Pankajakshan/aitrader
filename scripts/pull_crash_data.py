"""
pull_crash_data.py — Pull external data for crash-exit analysis
Run on Mint: python3 tools/pull_crash_data.py
Saves JSON files to tools/crash_data/ for analysis.
"""

import json
import time
import os
import requests
from datetime import datetime, timezone

OUT_DIR = os.path.join(os.path.dirname(__file__), "crash_data")
os.makedirs(OUT_DIR, exist_ok=True)

def save(filename, data):
    path = os.path.join(OUT_DIR, filename)
    with open(path, "w") as f:
        json.dump(data, f, indent=2)
    print(f"  ✅ Saved {filename} ({len(str(data))} bytes)")

# ── 1. BTC 1-minute candles — last 7 days ─────────────────────────────────────
# Binance.US public, no auth needed
# Each candle: [open_time, open, high, low, close, volume, ...]
# 7 days × 24h × 60min = 10080 candles; Binance limit is 1000 per call → 11 calls
print("\n[1] Fetching BTC 1m candles (last 7 days) from Binance.US...")
BASE = "https://api.binance.us"
all_candles = []
end_ms = int(time.time() * 1000)
limit = 1000
calls = 0
while True:
    params = {
        "symbol": "BTCUSD",
        "interval": "1m",
        "endTime": end_ms,
        "limit": limit,
    }
    r = requests.get(f"{BASE}/api/v3/klines", params=params, timeout=15)
    r.raise_for_status()
    batch = r.json()
    if not batch:
        break
    all_candles = batch + all_candles
    end_ms = batch[0][0] - 1  # step back before earliest
    calls += 1
    oldest = datetime.fromtimestamp(batch[0][0] / 1000, tz=timezone.utc)
    print(f"  call {calls}: {len(batch)} candles, oldest={oldest.strftime('%Y-%m-%d %H:%M')}")
    if oldest.timestamp() < time.time() - 7 * 86400:
        break
    time.sleep(0.2)

save("btc_1m_7days.json", all_candles)
print(f"  Total BTC candles: {len(all_candles)}")

# ── 2. Fear & Greed index — last 30 days ──────────────────────────────────────
# alternative.me — free, no auth
print("\n[2] Fetching Fear & Greed index (last 30 days)...")
r = requests.get("https://api.alternative.me/fng/?limit=30&format=json", timeout=10)
r.raise_for_status()
fg_data = r.json()
save("fear_greed_30days.json", fg_data)
print(f"  Fear & Greed entries: {len(fg_data.get('data', []))}")

# ── 3. All token prices right now — Binance.US ────────────────────────────────
print("\n[3] Fetching current prices for all bot tokens...")
TOKENS = [
    "BTCUSD", "ETHUSD", "XRPUSD", "SOLUSD", "DOGEUSD",
    "ADAUSD", "XLMUSD", "HBARUSD", "THETAUSD", "ALGOUSD",
    "FETUSD", "UNIUSD", "NEARUSD", "ATOMUSD", "RENDERUSD",
    "DOTUSD", "LTCUSD", "ICPUSD", "AVAXUSD", "LINKUSD",
    "SUIUSD", "PENGUUSDT",
]
r = requests.get(f"{BASE}/api/v3/ticker/price", timeout=10)
r.raise_for_status()
all_prices = {item["symbol"]: float(item["price"]) for item in r.json()}
bot_prices = {sym: all_prices.get(sym, 0) for sym in TOKENS}
save("current_prices.json", bot_prices)
for sym, price in bot_prices.items():
    print(f"  {sym}: ${price}")

# ── 4. 24h price change stats — Binance.US ────────────────────────────────────
print("\n[4] Fetching 24h stats (change %, high, low, volume)...")
r = requests.get(f"{BASE}/api/v3/ticker/24hr", timeout=10)
r.raise_for_status()
all_stats = r.json()
bot_stats = {
    item["symbol"]: {
        "priceChangePercent": float(item["priceChangePercent"]),
        "highPrice":          float(item["highPrice"]),
        "lowPrice":           float(item["lowPrice"]),
        "volume":             float(item["volume"]),
        "quoteVolume":        float(item["quoteVolume"]),
    }
    for item in all_stats if item["symbol"] in TOKENS
}
save("24h_stats.json", bot_stats)
for sym, s in bot_stats.items():
    arrow = "▲" if s["priceChangePercent"] >= 0 else "▼"
    print(f"  {sym}: {arrow}{s['priceChangePercent']:+.2f}%  vol=${s['quoteVolume']:,.0f}")

# ── 5. BTC hourly candles — last 30 days ──────────────────────────────────────
# For spotting multi-hour crash patterns (5%+ drops over 2–4h windows)
print("\n[5] Fetching BTC 1h candles (last 30 days)...")
r = requests.get(f"{BASE}/api/v3/klines", params={
    "symbol": "BTCUSD",
    "interval": "1h",
    "limit": 720,   # 30 days × 24h
}, timeout=15)
r.raise_for_status()
hourly = r.json()
save("btc_1h_30days.json", hourly)
print(f"  BTC hourly candles: {len(hourly)}")

# ── Done ───────────────────────────────────────────────────────────────────────
print(f"\n✅ All data saved to: {OUT_DIR}/")
print("Files:")
for f in os.listdir(OUT_DIR):
    path = os.path.join(OUT_DIR, f)
    print(f"  {f}  ({os.path.getsize(path):,} bytes)")
print("\nSend the crash_data/ folder back for analysis.")
