import urllib.request, json, time, ssl, datetime

ctx = ssl._create_unverified_context()

coins = [
    ("HBAR", "hedera-hashgraph"),
    ("UNI",  "uniswap"),
    ("ICP",  "internet-computer"),
    ("ATOM", "cosmos"),
    ("THETA","theta-token"),
    ("NEAR", "near"),
    ("ALGO", "algorand"),
    ("LTC",  "litecoin"),
    ("XRP",  "ripple"),
    ("XLM",  "stellar"),
    ("AVAX", "avalanche-2"),
]

start = int(datetime.datetime(2026, 9, 15, tzinfo=datetime.timezone.utc).timestamp())
end   = int(datetime.datetime(2026, 9, 18, 23, 59, tzinfo=datetime.timezone.utc).timestamp())

print("Sym    4d Return  Max Spike  Low -> High")
print("-" * 55)

for sym, cg_id in coins:
    base = "https://api.coingecko.com/api/v3/coins/"
    url  = base + cg_id + "/market_chart/range?vs_currency=usd&from=" + str(start) + "&to=" + str(end)
    try:
        with urllib.request.urlopen(url, timeout=10, context=ctx) as r:
            data = json.loads(r.read())
        prices = [p[1] for p in data["prices"]]
        if not prices:
            print(sym + "  NO DATA")
            continue
        low   = min(prices)
        high  = max(prices)
        spike = (high - low) / low * 100
        ret   = (prices[-1] - prices[0]) / prices[0] * 100
        flag  = "  FIRE 5%+" if spike >= 5 else ("  warn 3%+" if spike >= 3 else "")
        print(sym.ljust(6) + "  " + ("+%.1f%%" % ret).rjust(9) + "  " + ("%.1f%%" % spike).rjust(9) + "  $%.4f -> $%.4f" % (low, high) + flag)
    except Exception as e:
        print(sym + "  ERROR: " + str(e))
    time.sleep(1.2)
