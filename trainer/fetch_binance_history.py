#!/usr/bin/env python3
"""
fetch_binance_history.py — Pull 1 year of hourly candles from Binance
═══════════════════════════════════════════════════════════════════════
Run this ONCE with your VPN on (Binance is geo-blocked in the US).
Saves data to data/<TOKEN>_1h.csv — used by train_model.py for training.
Usage:
    python3 fetch_binance_history.py
Requirements:
    pip3 install requests pandas
"""
import os, time, requests, pandas as pd
from datetime import datetime, timedelta
# ── Config ────────────────────────────────────────────────────
DATA_DIR     = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
HISTORY_DAYS = 365       # 1 year
INTERVAL     = "1h"      # hourly candles
LIMIT        = 1000      # Binance max per call
TOKENS = {
    "BTC":  "BTCUSDT",
    "ETH":  "ETHUSDT",
    "XRP":  "XRPUSDT",
    "SOL":  "SOLUSDT",
    "DOGE": "DOGEUSDT",
}
BASE_URL = "https://api.binance.com/api/v3/klines"
# ── Logging ───────────────────────────────────────────────────
def log(msg):
    ts = datetime.now().strftime("%H:%M:%S")
    print(f"[{ts}] {msg}")
# ── Fetch candles ─────────────────────────────────────────────
def fetch_candles(symbol, days=HISTORY_DAYS):
    """
    Pull up to `days` of hourly candles from Binance in batches of 1000.
    Returns a DataFrame with columns: time, open, high, low, close, volume
    """
    end_ms   = int(time.time() * 1000)
    start_ms = end_ms - (days * 24 * 60 * 60 * 1000)
    all_candles = []
    current_start = start_ms
    batch = 0
    while current_start < end_ms:
        batch += 1
        params = {
            "symbol":    symbol,
            "interval":  INTERVAL,
            "startTime": current_start,
            "endTime":   end_ms,
            "limit":     LIMIT,
        }
        try:
            r = requests.get(BASE_URL, params=params, timeout=15)
            r.raise_for_status()
        except requests.exceptions.ConnectionError:
            log(f"  ❌ Connection refused — is your VPN on?")
            log(f"     Binance is geo-blocked without VPN in the US.")
            return None
        except requests.exceptions.HTTPError as e:
            if r.status_code == 451:
                log(f"  ❌ 451 Geo-blocked — turn on VPN and retry.")
            else:
                log(f"  ❌ HTTP error: {e}")
            return None
        candles = r.json()
        if not candles:
            break
        all_candles.extend(candles)
        last_ts = candles[-1][0]
        # Progress
        pct = min(100, (last_ts - start_ms) / (end_ms - start_ms) * 100)
        dt  = datetime.fromtimestamp(last_ts / 1000).strftime("%Y-%m-%d")
        print(f"  ▓ Batch {batch:>2}  {pct:>5.1f}%  up to {dt}  ({len(all_candles)} candles)", end="\r")
        if len(candles) < LIMIT:
            break  # got everything
        current_start = last_ts + 1
        time.sleep(0.25)  # be polite to Binance
    print()  # newline after progress
    if not all_candles:
        return None
    df = pd.DataFrame(all_candles, columns=[
        "time", "open", "high", "low", "close", "volume",
        "close_time", "quote_volume", "trades",
        "taker_buy_base", "taker_buy_quote", "ignore"
    ])
    df = df[["time", "open", "high", "low", "close", "volume"]].copy()
    df["time"]   = pd.to_datetime(df["time"].astype(int), unit="ms")
    df["open"]   = df["open"].astype(float)
    df["high"]   = df["high"].astype(float)
    df["low"]    = df["low"].astype(float)
    df["close"]  = df["close"].astype(float)
    df["volume"] = df["volume"].astype(float)
    df = df.drop_duplicates(subset=["time"]).sort_values("time").reset_index(drop=True)
    return df
# ── Main ──────────────────────────────────────────────────────
def main():
    print()
    print("╔══════════════════════════════════════════════════════╗")
    print("║   Binance History Fetcher — 1 Year Hourly Candles   ║")
    print("╚══════════════════════════════════════════════════════╝")
    print()
    print("  ⚠️  Make sure your VPN is ON before running this.")
    print(f"  📁 Saving to: ~/{DATA_DIR}/<TOKEN>_1h.csv")
    print()
    os.makedirs(DATA_DIR, exist_ok=True)
    results = []
    for sym, pair in TOKENS.items():
        out_path = os.path.join(DATA_DIR, f"{sym}_1h.csv")
        # Skip if already downloaded
        if os.path.exists(out_path):
            existing = pd.read_csv(out_path)
            log(f"━━━ {sym} — already downloaded ({len(existing)} rows) ✅ skipping")
            log(f"    Delete {out_path} to re-download")
            results.append((sym, len(existing), "skipped"))
            continue
        log(f"━━━ {sym} ({pair}) — fetching {HISTORY_DAYS} days of hourly candles...")
        df = fetch_candles(pair, HISTORY_DAYS)
        if df is None:
            log(f"  ❌ Failed to fetch {sym} — check VPN and retry")
            results.append((sym, 0, "failed"))
            continue
        df.to_csv(out_path, index=False)
        date_from = df["time"].min().strftime("%Y-%m-%d")
        date_to   = df["time"].max().strftime("%Y-%m-%d")
        log(f"  ✅ Saved {len(df)} candles ({date_from} → {date_to}) → {out_path}")
        results.append((sym, len(df), "ok"))
        time.sleep(0.5)
    # Summary
    print()
    print("═" * 54)
    print("📋 SUMMARY")
    print("═" * 54)
    for sym, count, status in results:
        icon = "✅" if status in ("ok", "skipped") else "❌"
        print(f"  {icon}  {sym:<6} {count:>5} candles  [{status}]")
    ok = [r for r in results if r[2] in ("ok", "skipped")]
    if len(ok) == len(TOKENS):
        print()
        print("  🎉 All tokens downloaded!")
        print("  👉 Now run: python3 train_model.py")
        print("     It will automatically use the Binance data instead of Kraken.")
    else:
        failed = [r[0] for r in results if r[2] == "failed"]
        print()
        print(f"  ⚠️  Failed: {', '.join(failed)}")
        print("     Check VPN is on and retry.")
    print()
if __name__ == "__main__":
    main()
