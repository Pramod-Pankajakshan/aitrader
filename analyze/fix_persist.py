import json

PERSIST = "/Volumes/Macintosh HD/Users/pramod/bot/binance/bot_persist.json"

with open(PERSIST) as f:
    data = json.load(f)

removed = []
for sym in ["DOGE", "XRP"]:
    if sym in data.get("positions", {}):
        del data["positions"][sym]
        removed.append(sym)

if removed:
    with open(PERSIST, "w") as f:
        json.dump(data, f, indent=2)
    print(f"✅ Removed dust positions: {removed}")
else:
    print("✅ No dust positions found in persist.json")