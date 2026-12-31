#!/usr/bin/env python3
"""
backtest_with_signals.py — SimpleBot v4.3 backtest
Fetches Binance.com 1-min candles (last 5h or --candles N).

Compares:
  [A] Rule-only (original backtest.py logic)
  [B] Rule + SIG filter  (signals.py score_buy gate at 50)

Usage:
    python backtest_with_signals.py            # default F&G=27, 300 bars
    python backtest_with_signals.py --fg 50    # neutral market
    python backtest_with_signals.py --candles 600   # 10 hours
    python backtest_with_signals.py --btc bull      # btc signal override
"""

import json
import sys
import time
import urllib.request
from datetime import datetime, timezone

# ── Import signals (graceful fallback) ─────────────────────────────────────────
try:
    import signals as SIG
    _SIG_OK = True
except ImportError:
    print("⚠  signals.py not found — will run rule-only mode only")
    _SIG_OK = False

BASE_URL = "https://api.binance.com"
INTERVAL = "1m"

# ── Token config (mirrors simplebot.py) ───────────────────────────────────────
TOKEN_SETTINGS = {
    "ETH":    {"buy_dip": 1.2, "sell_pct": 2.0, "trade_usd": 75.0,  "pair": "ETHUSDT"},
    "XRP":    {"buy_dip": 1.5, "sell_pct": 2.5, "trade_usd": 25.0,  "pair": "XRPUSDT"},
    "SOL":    {"buy_dip": 1.5, "sell_pct": 2.5, "trade_usd": 25.0,  "pair": "SOLUSDT"},
    "DOGE":   {"buy_dip": 2.0, "sell_pct": 2.0, "trade_usd": 25.0,  "pair": "DOGEUSDT"},
    "ADA":    {"buy_dip": 2.0, "sell_pct": 2.5, "trade_usd": 25.0,  "pair": "ADAUSDT"},
    "XLM":    {"buy_dip": 2.0, "sell_pct": 2.5, "trade_usd": 25.0,  "pair": "XLMUSDT"},
    "HBAR":   {"buy_dip": 2.0, "sell_pct": 2.5, "trade_usd": 25.0,  "pair": "HBARUSDT"},
    "ATOM":   {"buy_dip": 2.0, "sell_pct": 2.5, "trade_usd": 25.0,  "pair": "ATOMUSDT"},
    "NEAR":   {"buy_dip": 2.0, "sell_pct": 2.5, "trade_usd": 25.0,  "pair": "NEARUSDT"},
    "DOT":    {"buy_dip": 2.0, "sell_pct": 2.5, "trade_usd": 25.0,  "pair": "DOTUSDT"},
    "ALGO":   {"buy_dip": 2.0, "sell_pct": 2.5, "trade_usd": 25.0,  "pair": "ALGOUSDT"},
    "FET":    {"buy_dip": 2.0, "sell_pct": 2.5, "trade_usd": 25.0,  "pair": "FETUSDT"},
    "UNI":    {"buy_dip": 2.0, "sell_pct": 2.5, "trade_usd": 25.0,  "pair": "UNIUSDT"},
    "ICP":    {"buy_dip": 2.0, "sell_pct": 2.5, "trade_usd": 25.0,  "pair": "ICPUSDT"},
    "LTC":    {"buy_dip": 2.0, "sell_pct": 2.5, "trade_usd": 25.0,  "pair": "LTCUSDT"},
    "THETA":  {"buy_dip": 2.0, "sell_pct": 2.5, "trade_usd": 25.0,  "pair": "THETAUSDT"},
    "RENDER": {"buy_dip": 2.0, "sell_pct": 2.5, "trade_usd": 25.0,  "pair": "RENDERUSDT"},
}

PEAK_BARS = 20

# ── Dynamic score floor (v4.2.37) ─────────────────────────────────────────────
def score_floor(fg):
    if fg <= 24: return 33
    if fg <= 35: return 35
    if fg <= 59: return 45
    if fg <= 79: return 52
    return 58

def compute_rule_score(dip_pct, buy_dip_threshold):
    if buy_dip_threshold == 0:
        return 0
    ratio = dip_pct / buy_dip_threshold
    return min(95, int(45 * ratio))

# ── Fetch ─────────────────────────────────────────────────────────────────────
def fetch_klines(pair, limit):
    url = f"{BASE_URL}/api/v3/klines?symbol={pair}&interval={INTERVAL}&limit={limit}"
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            data = json.loads(r.read())
        return [
            {
                "ts":     int(k[0]),
                "open":   float(k[1]),
                "high":   float(k[2]),
                "low":    float(k[3]),
                "close":  float(k[4]),
                "volume": float(k[5]),
            }
            for k in data
        ]
    except Exception as e:
        print(f"  ⚠  {pair}: {e}")
        return []

# ── Simulate one run (with or without SIG filter) ────────────────────────────
def simulate(sym, cfg, klines, fg_val, btc_signal, use_sig=False):
    floor     = score_floor(fg_val)
    buy_dip   = cfg["buy_dip"]
    sell_pct  = cfg["sell_pct"]
    trade_usd = cfg["trade_usd"]

    closes  = [k["close"]  for k in klines]
    volumes = [k["volume"] for k in klines]
    highs_l = [k["high"]   for k in klines]

    trades   = []
    position = None
    sig_blocks = 0

    for i, k in enumerate(klines):
        ts    = k["ts"]
        close = k["close"]
        dt    = datetime.fromtimestamp(ts / 1000, tz=timezone.utc).strftime("%H:%M")

        # ── SELL ──────────────────────────────────────────────────────────────
        if position:
            target = position["buy_price"] * (1 + sell_pct / 100)
            if close >= target:
                profit_pct = (close - position["buy_price"]) / position["buy_price"] * 100
                profit_usd = profit_pct / 100 * trade_usd
                trades.append({
                    "action":     "SELL",
                    "buy_time":   position["buy_time"],
                    "sell_time":  dt,
                    "buy_price":  position["buy_price"],
                    "sell_price": close,
                    "profit_pct": round(profit_pct, 3),
                    "profit_usd": round(profit_usd, 4),
                    "trade_usd":  trade_usd,
                    "bars_held":  i - position["buy_bar"],
                    "sig_score":  position.get("sig_score"),
                })
                position = None
            continue

        # ── BUY check ─────────────────────────────────────────────────────────
        window = highs_l[max(0, i - PEAK_BARS): i + 1]
        peak   = max(window)
        dip    = (peak - close) / peak * 100 if peak > 0 else 0
        rule_score = compute_rule_score(dip, buy_dip)

        if dip >= buy_dip and rule_score >= floor:
            sig_score = None
            blocked   = False

            if use_sig and _SIG_OK and i >= 30:
                price_window  = closes[max(0, i - 60): i + 1]
                volume_window = volumes[max(0, i - 60): i + 1]
                try:
                    sig_score = SIG.score_buy(
                        sym=sym,
                        price=close,
                        prices=price_window,
                        volumes=volume_window,
                        highs=price_window,
                        lows=price_window,
                        opens=price_window,
                        btc_signal=btc_signal,
                        fg_value=fg_val,
                    )
                    if sig_score < 50:
                        blocked = True
                        sig_blocks += 1
                except Exception as e:
                    sig_score = -1  # error — don't block

            if not blocked:
                position = {
                    "buy_price": close,
                    "buy_time":  dt,
                    "buy_bar":   i,
                    "sig_score": sig_score,
                }
                trades.append({
                    "action":    "BUY",
                    "time":      dt,
                    "price":     close,
                    "dip_pct":   round(dip, 2),
                    "rule_score": rule_score,
                    "sig_score": sig_score,
                    "trade_usd": trade_usd,
                })

    # Still holding
    if position:
        cur_price  = klines[-1]["close"]
        unreal_pct = (cur_price - position["buy_price"]) / position["buy_price"] * 100
        unreal_usd = unreal_pct / 100 * trade_usd
        trades.append({
            "action":        "OPEN",
            "buy_time":      position["buy_time"],
            "buy_price":     position["buy_price"],
            "current_price": cur_price,
            "unreal_pct":    round(unreal_pct, 3),
            "unreal_usd":    round(unreal_usd, 4),
            "trade_usd":     trade_usd,
            "bars_held":     len(klines) - 1 - position["buy_bar"],
            "sig_score":     position.get("sig_score"),
        })

    return trades, sig_blocks

# ── Print result table ────────────────────────────────────────────────────────
def print_results(label, all_trades, sig_enabled):
    buys      = [t for t in all_trades if t["action"] == "BUY"]
    sells     = [t for t in all_trades if t["action"] == "SELL"]
    open_pos  = [t for t in all_trades if t["action"] == "OPEN"]

    total_profit   = sum(t["profit_usd"] for t in sells)
    total_invested = sum(t["trade_usd"]  for t in buys)
    unrealised     = sum(t["unreal_usd"] for t in open_pos)
    total_pnl      = total_profit + unrealised

    print(f"\n{'='*65}")
    print(f"  {label}")
    print(f"{'='*65}")
    print(f"  Buys triggered  : {len(buys)}")
    print(f"  Sells completed : {len(sells)}")
    print(f"  Open positions  : {len(open_pos)}")
    print(f"  Capital deployed: ${total_invested:.2f}")
    print(f"  Realised profit : ${total_profit:.4f}")
    if open_pos:
        sign = "+" if unrealised >= 0 else ""
        print(f"  Unrealised P&L  : {sign}${unrealised:.4f}")
    print(f"  Total P&L       : ${total_pnl:.4f}")

    if sells:
        print(f"\n  {'─'*61}")
        print(f"  COMPLETED TRADES")
        print(f"  {'─'*61}")
        hdr = f"  {'SYM':6s}  {'BUY':5s}  {'SELL':5s}  {'BUY$':>8s}  {'SELL$':>8s}  {'P&L%':>7s}  {'P&L$':>7s}  {'BARS':>4s}"
        if sig_enabled:
            hdr += f"  {'SIG':>4s}"
        print(hdr)
        for t in sells:
            line = (f"  {t.get('sym',''):6s}  {t['buy_time']:5s}  {t['sell_time']:5s}  "
                    f"${t['buy_price']:>7.4f}  ${t['sell_price']:>7.4f}  "
                    f"{t['profit_pct']:>+6.2f}%  ${t['profit_usd']:>6.4f}  {t['bars_held']:>4d}")
            if sig_enabled and t.get("sig_score") is not None:
                line += f"  {t['sig_score']:>4d}"
            print(line)

    if open_pos:
        print(f"\n  {'─'*61}")
        print(f"  OPEN POSITIONS")
        print(f"  {'─'*61}")
        for t in open_pos:
            sign = "+" if t["unreal_pct"] >= 0 else ""
            line = (f"  {t.get('sym',''):6s}  {t['buy_time']:5s}  "
                    f"${t['buy_price']:>7.4f}  now ${t['current_price']:>7.4f}  "
                    f"{sign}{t['unreal_pct']:>6.2f}%  ${t['unreal_usd']:>6.4f}  {t['bars_held']:>4d}bars")
            if sig_enabled and t.get("sig_score") is not None:
                line += f"  SIG={t['sig_score']}"
            print(line)

# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    fg_val     = 27
    limit      = 300
    btc_signal = "neutral"

    if "--fg" in sys.argv:
        idx = sys.argv.index("--fg")
        fg_val = int(sys.argv[idx + 1])
    if "--candles" in sys.argv:
        idx = sys.argv.index("--candles")
        limit = int(sys.argv[idx + 1])
    if "--btc" in sys.argv:
        idx = sys.argv.index("--btc")
        btc_signal = sys.argv[idx + 1]

    floor = score_floor(fg_val)
    fg_label = (
        "Extreme Fear" if fg_val <= 24 else
        "Fear"         if fg_val <= 35 else
        "Neutral"      if fg_val <= 59 else
        "Greed"        if fg_val <= 79 else "Extreme Greed"
    )

    hours = limit / 60
    print(f"\n{'='*65}")
    print(f"  SimpleBot v4.3 Backtest — Binance.com — Last {hours:.1f}h")
    print(f"  F&G={fg_val} ({fg_label})  |  Rule floor={floor}  |  BTC={btc_signal}")
    print(f"  SIG engine: {'✅ loaded' if _SIG_OK else '❌ not found'}")
    print(f"{'='*65}\n")

    print("📡 Fetching from Binance.com...\n")

    rule_all, sig_all = [], []
    total_sig_blocks  = 0

    for sym, cfg in TOKEN_SETTINGS.items():
        pair   = cfg["pair"]
        klines = fetch_klines(pair, limit)
        if not klines:
            continue

        cur  = klines[-1]["close"]
        op   = klines[0]["close"]
        chg  = (cur - op) / op * 100
        sign = "+" if chg >= 0 else ""
        print(f"  {sym:8s}  {len(klines)} bars  ${op:.4f}→${cur:.4f}  {sign}{chg:.2f}%  "
              f"dip={cfg['buy_dip']}%  tgt={cfg['sell_pct']}%")

        # Rule-only run
        r_trades, _ = simulate(sym, cfg, klines, fg_val, btc_signal, use_sig=False)
        for t in r_trades:
            t["sym"] = sym
        rule_all.extend(r_trades)

        # SIG-filtered run
        if _SIG_OK:
            s_trades, blocks = simulate(sym, cfg, klines, fg_val, btc_signal, use_sig=True)
            for t in s_trades:
                t["sym"] = sym
            sig_all.extend(s_trades)
            total_sig_blocks += blocks

        time.sleep(0.05)

    # ── Print both result sets ─────────────────────────────────────────────────
    print_results("MODE A — Rule-only (original)", rule_all, sig_enabled=False)

    if _SIG_OK:
        print_results(f"MODE B — Rule + SIG filter  (blocked {total_sig_blocks} buys)", sig_all, sig_enabled=True)

        # Delta summary
        rule_profit = sum(t["profit_usd"] for t in rule_all if t["action"] == "SELL")
        rule_open   = sum(t["unreal_usd"] for t in rule_all if t["action"] == "OPEN")
        sig_profit  = sum(t["profit_usd"] for t in sig_all  if t["action"] == "SELL")
        sig_open    = sum(t["unreal_usd"] for t in sig_all  if t["action"] == "OPEN")

        rule_buys   = len([t for t in rule_all if t["action"] == "BUY"])
        sig_buys    = len([t for t in sig_all  if t["action"] == "BUY"])

        delta_pnl   = (sig_profit + sig_open) - (rule_profit + rule_open)
        sign        = "+" if delta_pnl >= 0 else ""

        print(f"\n{'='*65}")
        print(f"  DELTA: SIG filter vs Rule-only")
        print(f"{'='*65}")
        print(f"  Buys blocked by SIG   : {total_sig_blocks:>4d}  ({rule_buys}→{sig_buys})")
        print(f"  Realised P&L delta    : {sign}${delta_pnl:.4f}")
        if delta_pnl > 0:
            print(f"  ✅ SIG filter IMPROVED results")
        elif delta_pnl < -0.001:
            print(f"  ⚠  SIG filter HURT results — review threshold")
        else:
            print(f"  ➡  SIG filter had no material impact")
        print(f"{'='*65}\n")
    else:
        print(f"\n{'='*65}")
        print("  (signals.py not found — install it in the same folder)")
        print(f"{'='*65}\n")


if __name__ == "__main__":
    main()
