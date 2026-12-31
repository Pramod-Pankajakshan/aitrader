"""
check_spikes_rest.py — pull 4-day OHLCV from Binance.US klines (no API key needed)
Tokens: LTC, XRP, XLM, AVAX
"""
import urllib.request, json, datetime, ssl

ctx  = ssl._create_unverified_context()
BASE = "https://api.binance.us"

coins = ["LTC", "XRP", "XLM", "AVAX"]

# Sept 15 00:00 UTC → Sept 19 00:00 UTC
start_ms = int(datetime.datetime(2026, 9, 15, tzinfo=datetime.timezone.utc).timestamp() * 1000)
end_ms   = int(datetime.datetime(2026, 9, 19, tzinfo=datetime.timezone.utc).timestamp() * 1000)

print("Sym    4d Return  Max Spike  Low -> High")
print("-" * 55)

for sym in coins:
    pair = sym + "USDT"
    url  = (BASE + "/api/v3/klines?symbol=" + pair
            + "&interval=1h&startTime=" + str(start_ms)
            + "&endTime=" + str(end_ms)
            + "&limit=200")
    try:
        with urllib.request.urlopen(url, timeout=15, context=ctx) as r:
            data = json.loads(r.read())
        # kline: [open_time, open, high, low, close, ...]
        closes = [float(k[4]) for k in data]
        highs  = [float(k[2]) for k in data]
        lows   = [float(k[3]) for k in data]
        if not closes:
            print(sym + "  NO DATA")
            continue
        period_low  = min(lows)
        period_high = max(highs)
        spike = (period_high - period_low) / period_low * 100
        ret   = (closes[-1] - closes[0]) / closes[0] * 100
        flag  = "  ** FIRE 5%+" if spike >= 5 else ("  warn 3%+" if spike >= 3 else "")
        print(
            sym.ljust(6)
            + "  "
            + ("+%.1f%%" % ret).rjust(9)
            + "  "
            + ("%.1f%%" % spike).rjust(9)
            + "  $%.4f -> $%.4f" % (period_low, period_high)
            + flag
        )
    except Exception as e:
        print(sym + "  ERROR: " + str(e))

print("\nDone.")
