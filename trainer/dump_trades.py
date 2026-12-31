"""
dump_trades.py — Export trade journal to CSV for analysis.

Usage:
    python3 dump_trades.py        ← Binance.US (default)
    python3 dump_trades.py G      ← Gemini
"""

import csv
import json
import os
import sys
from datetime import datetime

EXCHANGE  = sys.argv[1].upper() if len(sys.argv) > 1 else "B"
SUBFOLDER = "gemini" if EXCHANGE == "G" else "binance"
EXCH_NAME = "Gemini" if EXCHANGE == "G" else "Binance.US"

_TRAINER_DIR = os.path.dirname(os.path.abspath(__file__))
_BOT_DIR     = os.path.dirname(_TRAINER_DIR)          # one level up = simplebot/
RUNTIME_DIR  = os.path.join(_BOT_DIR, SUBFOLDER)      # simplebot/binance/ or gemini/
JOURNAL_FILE = os.path.join(RUNTIME_DIR, "trade_journal.jsonl")
OUT_FILE     = os.path.join(RUNTIME_DIR, "trades_export.csv")

def load_journal():
    if not os.path.exists(JOURNAL_FILE):
        print(f"❌ No journal found: {JOURNAL_FILE}")
        sys.exit(1)
    records = []
    with open(JOURNAL_FILE) as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    records.append(json.loads(line))
                except Exception:
                    pass
    return records

def pair_trades(records):
    """Match BUY and SELL records into completed trades."""
    open_buys = {}   # sym -> list of buy records
    trades    = []

    for r in records:
        sym  = r.get("sym", "")
        typ  = r.get("type", "")
        ts   = r.get("ts", r.get("time", ""))
        price = float(r.get("price", 0))
        qty   = float(r.get("qty", 0))

        if typ == "BUY":
            if sym not in open_buys:
                open_buys[sym] = []
            open_buys[sym].append({
                "sym":       sym,
                "buy_time":  ts,
                "buy_price": price,
                "qty":       qty,
                "spent":     float(r.get("spent", price * qty)),
                "score":     r.get("score", ""),
                "reason":    r.get("reason", ""),
            })

        elif typ == "SELL":
            if sym in open_buys and open_buys[sym]:
                buy = open_buys[sym].pop(0)
                profit  = float(r.get("profit", 0))
                proceeds = price * qty
                gain_pct = ((price - buy["buy_price"]) / buy["buy_price"] * 100) if buy["buy_price"] else 0

                # Estimate hold time
                hold_mins = ""
                try:
                    fmt = "%Y-%m-%dT%H:%M:%S"
                    t1 = datetime.fromisoformat(buy["buy_time"])
                    t2 = datetime.fromisoformat(ts)
                    hold_mins = round((t2 - t1).total_seconds() / 60, 1)
                except Exception:
                    pass

                trades.append({
                    "sym":        sym,
                    "buy_time":   buy["buy_time"],
                    "sell_time":  ts,
                    "hold_mins":  hold_mins,
                    "buy_price":  round(buy["buy_price"], 6),
                    "sell_price": round(price, 6),
                    "qty":        round(qty, 6),
                    "spent":      round(buy["spent"], 4),
                    "proceeds":   round(proceeds, 4),
                    "profit":     round(profit, 4),
                    "gain_pct":   round(gain_pct, 4),
                    "buy_score":  buy.get("score", ""),
                    "buy_reason": buy.get("reason", ""),
                    "sell_reason":r.get("reason", ""),
                    "result":     "WIN" if profit > 0 else "LOSS" if profit < 0 else "BREAK",
                })
            else:
                # Orphan sell — no matching buy (seeded position)
                trades.append({
                    "sym":        sym,
                    "buy_time":   "",
                    "sell_time":  ts,
                    "hold_mins":  "",
                    "buy_price":  "",
                    "sell_price": round(price, 6),
                    "qty":        round(qty, 6),
                    "spent":      "",
                    "proceeds":   round(price * qty, 4),
                    "profit":     round(float(r.get("profit", 0)), 4),
                    "gain_pct":   "",
                    "buy_score":  "",
                    "buy_reason": "seeded",
                    "sell_reason":r.get("reason", ""),
                    "result":     "WIN" if float(r.get("profit", 0)) > 0 else "LOSS",
                })

    # Remaining open buys (not yet sold)
    for sym, buys in open_buys.items():
        for buy in buys:
            trades.append({
                "sym":        sym,
                "buy_time":   buy["buy_time"],
                "sell_time":  "OPEN",
                "hold_mins":  "",
                "buy_price":  round(buy["buy_price"], 6),
                "sell_price": "",
                "qty":        round(buy["qty"], 6),
                "spent":      round(buy["spent"], 4),
                "proceeds":   "",
                "profit":     "",
                "gain_pct":   "",
                "buy_score":  buy.get("score", ""),
                "buy_reason": buy.get("reason", ""),
                "sell_reason":"",
                "result":     "OPEN",
            })

    return trades

def main():
    print(f"\n📊 Trade Dump — {EXCH_NAME}")
    print(f"   Journal : {JOURNAL_FILE}")

    records = load_journal()
    print(f"   Records : {len(records)} entries")

    trades = pair_trades(records)
    closed = [t for t in trades if t["result"] != "OPEN"]
    open_  = [t for t in trades if t["result"] == "OPEN"]

    print(f"   Trades  : {len(closed)} closed, {len(open_)} open")

    if not trades:
        print("   No trades to export.")
        sys.exit(0)

    fields = [
        "sym", "buy_time", "sell_time", "hold_mins",
        "buy_price", "sell_price", "qty",
        "spent", "proceeds", "profit", "gain_pct",
        "buy_score", "buy_reason", "sell_reason", "result",
    ]

    with open(OUT_FILE, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(trades)

    print(f"\n   ✅ Exported to: {OUT_FILE}")
    print(f"   Run: python3 analyze_trades.py {'G' if EXCHANGE == 'G' else ''}")
    print()

if __name__ == "__main__":
    main()
