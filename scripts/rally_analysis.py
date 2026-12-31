"""
rally_analysis.py
For each token held going into Sept 15 rally:
  - compare buy price vs Sept 15 open → was it underwater?
  - show the rally spike it went on to make
Tokens NOT held = clean opportunity (NEAR, THETA, ATOM, ALGO)
"""
import urllib.request, json, ssl, datetime

ctx = ssl._create_unverified_context()
BASE = "https://api.binance.us"

# Last buy price before Sept 15 (from trades.log)
held = {
    "UNI":  {"buy": 7.296,    "date": "Sep 05"},
    "LTC":  {"buy": 54.450,   "date": "Sep 06"},
    "ICP":  {"buy": 2.240,    "date": "Aug 10"},
    "XRP":  {"buy": 1.4424,   "date": "Sep 03"},
    "XLM":  {"buy": 0.19208,  "date": "Sep 07"},
    "AVAX": {"buy": 7.530,    "date": "Sep 05"},
    "HBAR": {"buy": 0.080440, "date": "Sep 07"},
}

not_held = ["NEAR", "THETA", "ATOM", "ALGO"]

sep15 = int(datetime.datetime(2026, 9, 15, tzinfo=datetime.timezone.utc).timestamp() * 1000)
sep19 = int(datetime.datetime(2026, 9, 19, tzinfo=datetime.timezone.utc).timestamp() * 1000)

def get_klines(sym):
    url = (BASE + "/api/v3/klines?symbol=" + sym + "USDT"
           + "&interval=1h&startTime=" + str(sep15)
           + "&endTime=" + str(sep19) + "&limit=200")
    with urllib.request.urlopen(url, timeout=15, context=ctx) as r:
        return json.loads(r.read())

print("=" * 65)
print("HELD POSITIONS — underwater going into rally?")
print("=" * 65)
print("%-6s  %-8s  %-10s  %-10s  %-8s  %-12s  %s" %
      ("Token", "Bought", "Buy price", "Sep15 open", "P&L@15", "Rally high", "Status"))
print("-" * 65)

held_underwater = []
held_profitable = []

for sym, info in held.items():
    try:
        klines  = get_klines(sym)
        open_p  = float(klines[0][1])
        high_p  = max(float(k[2]) for k in klines)
        pnl     = (open_p - info["buy"]) / info["buy"] * 100
        rally   = (high_p - open_p) / open_p * 100
        underwater = pnl < -0.2  # more than fee break-even below
        status = "UNDERWATER" if underwater else "profitable"
        print("%-6s  %-8s  $%-9.4f  $%-9.4f  %+6.1f%%  $%.4f +%.1f%%  %s" %
              (sym, info["date"], info["buy"], open_p, pnl, high_p, rally, status))
        if underwater:
            held_underwater.append(sym)
        else:
            held_profitable.append(sym)
    except Exception as e:
        print(sym + "  ERROR: " + str(e))

print()
print("=" * 65)
print("NOT HELD — clean entry opportunities")
print("=" * 65)
print("%-6s  %-10s  %-10s  %s" % ("Token", "Sep15 open", "Rally high", "Max gain from open"))
print("-" * 65)

for sym in not_held:
    try:
        klines = get_klines(sym)
        open_p = float(klines[0][1])
        high_p = max(float(k[2]) for k in klines)
        gain   = (high_p - open_p) / open_p * 100
        print("%-6s  $%-9.4f  $%-9.4f  +%.1f%%" % (sym, open_p, high_p, gain))
    except Exception as e:
        print(sym + "  ERROR: " + str(e))

print()
print("SUMMARY")
print("  Held & underwater (missed rally on existing bag):", held_underwater)
print("  Held & profitable (already riding):", held_profitable)
print("  Not held (clean missed entry):", not_held)
