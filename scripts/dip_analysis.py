import requests, pandas as pd, numpy as np, json
from datetime import datetime, timezone

TOKENS = ["SOL","XRP","DOGE","LINK","HBAR","XLM","ADA","RENDER","ICP"]
BASE = "https://api.binance.us/api/v3"

def get_candles(sym, interval="1h", limit=500):
    pair = f"{sym}USDT"
    r = requests.get(f"{BASE}/klines", params={"symbol": pair, "interval": interval, "limit": limit}, timeout=15)
    data = r.json()
    df = pd.DataFrame(data, columns=["ts","open","high","low","close","vol","close_ts","qvol","n","taker_base","taker_quote","ignore"])
    df["ts"] = pd.to_datetime(df["ts"], unit="ms", utc=True)
    for col in ["open","high","low","close","vol"]:
        df[col] = df[col].astype(float)
    return df

def compute_rsi(prices, period=14):
    delta = prices.diff()
    gain = delta.clip(lower=0).ewm(com=period-1, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(com=period-1, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    return 100 - 100/(1+rs)

RSI_THRESH = {"DOGE":35,"XLM":36,"ADA":36,"SOL":38,"LINK":38,"XRP":38,"HBAR":40,"RENDER":38,"ICP":38}
all_results = {}

for sym in TOKENS:
    try:
        df = get_candles(sym)
        df["rsi"] = compute_rsi(df["close"])
        thresh = RSI_THRESH.get(sym, 38)
        df["rsi_dip"] = df["rsi"] < thresh
        df["dip_start"] = df["rsi_dip"] & ~df["rsi_dip"].shift(1).fillna(False)

        dip_events = []
        for idx in df[df["dip_start"]].index:
            pos = df.index.get_loc(idx)
            if pos < 14 or pos > len(df) - 6:
                continue
            window = df.iloc[pos:min(pos+48, len(df))]
            bottom_pos = window["close"].idxmin()
            bottom_loc = df.index.get_loc(bottom_pos)
            hours_to_bottom = bottom_loc - pos
            rsi_at_trigger = df.loc[idx, "rsi"]
            price_at_trigger = df.loc[idx, "close"]
            price_at_bottom  = df.loc[bottom_pos, "close"]
            drop_pct = 100*(price_at_bottom - price_at_trigger)/price_at_trigger
            recovery_window = df.iloc[bottom_loc:min(bottom_loc+72, len(df))]
            recovered = recovery_window[recovery_window["close"] >= price_at_trigger]
            hours_to_recover = (df.index.get_loc(recovered.index[0]) - bottom_loc) if len(recovered) else None
            ts = df.loc[idx, "ts"]
            dip_events.append({
                "ts": str(ts), "dow": ts.day_name(), "hour": ts.hour,
                "rsi": round(float(rsi_at_trigger),1),
                "hours_to_bottom": int(hours_to_bottom),
                "drop_pct": round(float(drop_pct),2),
                "hours_to_recover": int(hours_to_recover) if hours_to_recover else None,
            })
        all_results[sym] = dip_events
        print(f"{sym}: {len(dip_events)} dips found")
    except Exception as e:
        print(f"{sym}: ERROR {e}")

with open("/Users/pramod/Documents/bot/dump/dip_analysis.json","w") as f:
    json.dump(all_results, f, indent=2)
print("\nSaved to /Users/pramod/Documents/bot/dump/dip_analysis.json")
