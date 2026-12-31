#!/usr/bin/env python3
"""
backtest.py — SimpleBot backtest using Binance.com data
Simulates the last 5 hours of 1-min candles with the bot's actual config.

Token settings (from simplebot.py TOKEN_SETTINGS):
  buy_dip  = % drop from 20-bar rolling high to trigger buy
  sell_pct = % gain from buy price to trigger sell
  trade_usd = USD size per trade

Score floor (v4.2.37 dynamic floor):
  F&G input via --fg flag (default 27 = Fear → floor=35)

Usage:
    python backtest.py            # default F&G=27
    python backtest.py --fg 50   # neutral market
    python backtest.py --candles 300  # 5 hours (default)
"""

import json
import sys
import time
import urllib.request
from datetime import datetime, timezone

class Tee:
    def __init__(self, *streams):
        self.streams = streams
    def write(self, data):
        for s in self.streams: s.write(data)
    def flush(self):
        for s in self.streams: s.flush()

BASE_URL = "https://api.binance.com"
INTERVAL = "1m"
LIMIT    = 300   # 5 hours

# ── Bot config (mirrors simplebot.py TOKEN_SETTINGS) ─────────────────────────
TOKEN_SETTINGS = {
    "ETH":  {"buy_dip": 1.2, "sell_pct": 2.0, "trade_usd": 75.0,  "pair": "ETHUSDT"},
    "XRP":  {"buy_dip": 1.5, "sell_pct": 2.5, "trade_usd": 25.0,  "pair": "XRPUSDT"},
    "SOL":  {"buy_dip": 1.5, "sell_pct": 2.5, "trade_usd": 25.0,  "pair": "SOLUSDT"},
    "DOGE": {"buy_dip": 2.0, "sell_pct": 2.0, "trade_usd": 25.0,  "pair": "DOGEUSDT"},
    "ADA":  {"buy_dip": 2.0, "sell_pct": 2.5, "trade_usd": 25.0,  "pair": "ADAUSDT"},
    "XLM":  {"buy_dip": 2.0, "sell_pct": 2.5, "trade_usd": 25.0,  "pair": "XLMUSDT"},
    "HBAR": {"buy_dip": 2.0, "sell_pct": 2.5, "trade_usd": 25.0,  "pair": "HBARUSDT"},
    "ATOM": {"buy_dip": 2.0, "sell_pct": 2.5, "trade_usd": 25.0,  "pair": "ATOMUSDT"},
    "NEAR": {"buy_dip": 2.0, "sell_pct": 2.5, "trade_usd": 25.0,  "pair": "NEARUSDT"},
    "DOT":  {"buy_dip": 2.0, "sell_pct": 2.5, "trade_usd": 25.0,  "pair": "DOTUSDT"},
    "ALGO": {"buy_dip": 2.0, "sell_pct": 2.5, "trade_usd": 25.0,  "pair": "ALGOUSDT"},
    "FET":  {"buy_dip": 2.0, "sell_pct": 2.5, "trade_usd": 25.0,  "pair": "FETUSDT"},
    "UNI":  {"buy_dip": 2.0, "sell_pct": 2.5, "trade_usd": 25.0,  "pair": "UNIUSDT"},
    "ICP":  {"buy_dip": 2.0, "sell_pct": 2.5, "trade_usd": 25.0,  "pair": "ICPUSDT"},
    "LTC":  {"buy_dip": 2.0, "sell_pct": 2.5, "trade_usd": 25.0,  "pair": "LTCUSDT"},
    "THETA":{"buy_dip": 2.0, "sell_pct": 2.5, "trade_usd": 25.0,  "pair": "THETAUSDT"},
    "RENDER":{"buy_dip":2.0, "sell_pct": 2.5, "trade_usd": 25.0,  "pair": "RENDERUSDT"},
}

PEAK_BARS = 20   # rolling window for high (matches price_opportunities.py)

# ── Dynamic score floor (v4.2.37) ─────────────────────────────────────────────
def score_floor(fg):
    if fg <= 24: return 33
    if fg <= 35: return 35
    if fg <= 59: return 45
    if fg <= 79: return 52
    return 58

# ── Simple dip score (mirrors bot's buy_dip_buy scoring) ──────────────────────
def compute_score(dip_pct, buy_dip_threshold):
    """
    Score = how significant is this dip vs the token's configured threshold.
    At exactly threshold → 45 (borderline buy).
    2× threshold → ~65 (strong signal).
    Below threshold → scaled down below 45.
    """
    if buy_dip_threshold == 0:
        return 0
    ratio = dip_pct / buy_dip_threshold
    return min(95, int(45 * ratio))

# ── Fetch ─────────────────────────────────────────────────────────────────────
def fetch_klines(pair, limit=LIMIT):
    url = f"{BASE_URL}/api/v3/klines?symbol={pair}&interval={INTERVAL}&limit={limit}"
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            data = json.loads(r.read())
        return [(int(k[0]), float(k[2]), float(k[3]), float(k[4])) for k in data]
        # (ts_ms, high, low, close)
    except Exception as e:
        print(f"  ⚠  {pair}: {e}")
        return []

# ── Simulate ──────────────────────────────────────────────────────────────────
def simulate(sym, cfg, klines, fg_val):
    """
    Walk each bar. If not holding:
      - compute rolling 20-bar peak from HIGH prices
      - dip = (peak - close) / peak * 100
      - score = compute_score(dip, buy_dip)
      - if dip >= buy_dip AND score >= score_floor → BUY at close
    If holding:
      - if close >= buy_price * (1 + sell_pct/100) → SELL
      - (no stop-loss in this simulation — bot doesn't sell at loss)
    Returns list of trade dicts.
    """
    floor   = score_floor(fg_val)
    buy_dip = cfg["buy_dip"]
    sell_pct= cfg["sell_pct"]
    trade_usd = cfg["trade_usd"]

    trades   = []
    position = None  # {"buy_price": float, "buy_time": str, "buy_bar": int}
    highs    = [k[1] for k in klines]

    for i, (ts, high, low, close) in enumerate(klines):
        dt = datetime.fromtimestamp(ts / 1000, tz=timezone.utc).strftime("%H:%M")

        # ── SELL check ────────────────────────────────────────────────────────
        if position:
            target = position["buy_price"] * (1 + sell_pct / 100)
            if close >= target:
                profit_usd = (close - position["buy_price"]) / position["buy_price"] * trade_usd
                profit_pct = (close - position["buy_price"]) / position["buy_price"] * 100
                trades.append({
                    "sym":        sym,
                    "action":     "SELL",
                    "buy_time":   position["buy_time"],
                    "sell_time":  dt,
                    "buy_price":  position["buy_price"],
                    "sell_price": close,
                    "profit_pct": round(profit_pct, 3),
                    "profit_usd": round(profit_usd, 4),
                    "trade_usd":  trade_usd,
                    "bars_held":  i - position["buy_bar"],
                })
                position = None
            continue  # don't try to buy while holding

        # ── BUY check ─────────────────────────────────────────────────────────
        window = highs[max(0, i - PEAK_BARS): i + 1]
        peak   = max(window)
        dip    = (peak - close) / peak * 100 if peak > 0 else 0
        score  = compute_score(dip, buy_dip)

        if dip >= buy_dip and score >= floor:
            position = {
                "buy_price": close,
                "buy_time":  dt,
                "buy_bar":   i,
            }
            trades.append({
                "sym":       sym,
                "action":    "BUY",
                "time":      dt,
                "price":     close,
                "dip_pct":   round(dip, 2),
                "score":     score,
                "trade_usd": trade_usd,
            })

    # Still holding at end of window — mark as OPEN
    if position:
        cur_price = klines[-1][3]
        unreal_pct = (cur_price - position["buy_price"]) / position["buy_price"] * 100
        unreal_usd = unreal_pct / 100 * trade_usd
        trades.append({
            "sym":           sym,
            "action":        "OPEN",
            "buy_time":      position["buy_time"],
            "buy_price":     position["buy_price"],
            "current_price": cur_price,
            "unreal_pct":    round(unreal_pct, 3),
            "unreal_usd":    round(unreal_usd, 4),
            "trade_usd":     trade_usd,
            "bars_held":     len(klines) - 1 - position["buy_bar"],
        })

    return trades

# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    # Tee output to file
    out_file = open("backtest_output.txt", "w")
    sys.stdout = Tee(sys.__stdout__, out_file)

    # Parse --fg flag
    fg_val = 27  # default: Fear market
    if "--fg" in sys.argv:
        idx = sys.argv.index("--fg")
        fg_val = int(sys.argv[idx + 1])

    limit = LIMIT
    if "--candles" in sys.argv:
        idx = sys.argv.index("--candles")
        limit = int(sys.argv[idx + 1])

    floor = score_floor(fg_val)
    fg_label = (
        "Extreme Fear" if fg_val <= 24 else
        "Fear"         if fg_val <= 35 else
        "Neutral"      if fg_val <= 59 else
        "Greed"        if fg_val <= 79 else
        "Extreme Greed"
    )

    hours = limit / 60
    print(f"\n{'='*60}")
    print(f"  SimpleBot Backtest — Binance.com — Last {hours:.1f}h")
    print(f"  F&G={fg_val} ({fg_label})  |  Score floor={floor}")
    print(f"  Window: {limit} × 1-min candles")
    print(f"{'='*60}\n")

    print(f"📡 Fetching data from Binance.com...\n")

    all_trades = []
    skipped    = []

    for sym, cfg in TOKEN_SETTINGS.items():
        pair   = cfg["pair"]
        klines = fetch_klines(pair, limit)
        if not klines:
            skipped.append(sym)
            continue
        print(f"  ✅ {sym:8s}  ({len(klines)} bars, "
              f"open=${klines[0][3]:.4f}  now=${klines[-1][3]:.4f}  "
              f"buy_dip={cfg['buy_dip']}%  sell={cfg['sell_pct']}%)")
        trades = simulate(sym, cfg, klines, fg_val)
        all_trades.extend(trades)
        time.sleep(0.05)

    if skipped:
        print(f"\n  ⚠  Skipped: {', '.join(skipped)}")

    # ── Results ───────────────────────────────────────────────────────────────
    buys      = [t for t in all_trades if t["action"] == "BUY"]
    sells     = [t for t in all_trades if t["action"] == "SELL"]
    open_pos  = [t for t in all_trades if t["action"] == "OPEN"]

    total_profit   = sum(t["profit_usd"] for t in sells)
    total_invested = sum(t["trade_usd"]  for t in buys)
    unrealised     = sum(t["unreal_usd"] for t in open_pos)

    print(f"\n{'='*60}")
    print(f"  RESULTS")
    print(f"{'='*60}")
    print(f"  Buys triggered  : {len(buys)}")
    print(f"  Sells completed : {len(sells)}")
    print(f"  Open positions  : {len(open_pos)}")
    print(f"  Capital deployed: ${total_invested:.2f}")
    print(f"  Realised profit : ${total_profit:.4f}")
    if open_pos:
        sign = "+" if unrealised >= 0 else ""
        print(f"  Unrealised P&L  : {sign}${unrealised:.4f}")
    total_inc_open = total_profit + unrealised
    print(f"  Total P&L       : ${total_inc_open:.4f}")

    # ── Per-trade detail ──────────────────────────────────────────────────────
    if sells:
        print(f"\n{'─'*60}")
        print(f"  COMPLETED TRADES")
        print(f"{'─'*60}")
        print(f"  {'SYM':6s}  {'BUY':5s}  {'SELL':5s}  {'BUY$':>8s}  {'SELL$':>8s}  {'P&L%':>7s}  {'P&L$':>7s}  {'BARS':>5s}")
        print(f"  {'─'*6}  {'─'*5}  {'─'*5}  {'─'*8}  {'─'*8}  {'─'*7}  {'─'*7}  {'─'*5}")
        for t in sells:
            print(f"  {t['sym']:6s}  {t['buy_time']:5s}  {t['sell_time']:5s}  "
                  f"${t['buy_price']:>7.4f}  ${t['sell_price']:>7.4f}  "
                  f"{t['profit_pct']:>+6.2f}%  ${t['profit_usd']:>6.4f}  {t['bars_held']:>5d}")

    if open_pos:
        print(f"\n{'─'*60}")
        print(f"  OPEN POSITIONS (unrealised)")
        print(f"{'─'*60}")
        print(f"  {'SYM':6s}  {'BUY':5s}  {'BUY$':>8s}  {'NOW$':>8s}  {'P&L%':>7s}  {'P&L$':>7s}  {'BARS':>5s}")
        print(f"  {'─'*6}  {'─'*5}  {'─'*8}  {'─'*8}  {'─'*7}  {'─'*7}  {'─'*5}")
        for t in open_pos:
            sign = "+" if t["unreal_pct"] >= 0 else ""
            print(f"  {t['sym']:6s}  {t['buy_time']:5s}  "
                  f"${t['buy_price']:>7.4f}  ${t['current_price']:>7.4f}  "
                  f"{sign}{t['unreal_pct']:>6.2f}%  ${t['unreal_usd']:>6.4f}  {t['bars_held']:>5d}")

    if buys and not sells and not open_pos:
        print(f"\n  (Buys triggered but no exits yet in this window)")

    print(f"\n{'='*60}\n")


if __name__ == "__main__":
    main()
    sys.stdout = sys.__stdout__
