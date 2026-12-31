import urllib.request, json, time, ssl, datetime

ctx = ssl._create_unverified_context()

coins = [
    ("HBAR",  "hedera-hashgraph"),
    ("UNI",   "uniswap"),
    ("ICP",   "internet-computer"),
    ("ATOM",  "cosmos"),
    ("THETA", "theta-token"),
    ("NEAR",  "near"),
    ("ALGO",  "algorand"),
    ("LTC",   "litecoin"),
    ("XRP",   "ripple"),
    ("XLM",   "stellar"),
    ("AVAX",  "avalanche-2"),
]

start = int(datetime.datetime(2026, 9, 15, tzinfo=datetime.timezone.utc).timestamp())
end   = int(datetime.datetime(2026, 9, 19, tzinfo=datetime.timezone.utc).timestamp())

print("Sym    4d Return  Max Spike  Low -> High")
print("-" * 55)

for i, (sym, cg_id) in enumerate(coins):
    if i > 0:
        time.sleep(6)   # 6s between every call — CoinGecko free tier is 10-15 req/min
    url = (
        "https://api.coingecko.com/api/v3/coins/"
        + cg_id
        + "/market_chart/range?vs_currency=usd&from="
        + str(start) + "&to=" + str(end)
    )
    try:
        with urllib.request.urlopen(url, timeout=15, context=ctx) as r:
            data = json.loads(r.read())
        prices = [p[1] for p in data["prices"]]
        if not prices:
            print(sym + "  NO DATA")
            continue
        low   = min(prices)
        high  = max(prices)
        spike = (high - low) / low * 100
        ret   = (prices[-1] - prices[0]) / prices[0] * 100
        if spike >= 5:
            flag = "  ** FIRE 5%+"
        elif spike >= 3:
            flag = "  warn 3%+"
        else:
            flag = ""
        print(
            sym.ljust(6)
            + "  "
            + ("+%.1f%%" % ret).rjust(9)
            + "  "
            + ("%.1f%%" % spike).rjust(9)
            + "  $%.4f -> $%.4f" % (low, high)
            + flag
        )
    except Exception as e:
        print(sym + "  ERROR: " + str(e))

print()
print("Done. Tokens marked ** FIRE 5%+ exceeded the rally spike threshold.")
