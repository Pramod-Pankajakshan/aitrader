"""
analyze_trades.py — Analyze bot trade performance.
Run after dump_trades.py.

Usage:
    python3 analyze_trades.py        ← Binance.US
    python3 analyze_trades.py G      ← Gemini
"""

import csv
import os
import sys
from collections import defaultdict

EXCHANGE  = sys.argv[1].upper() if len(sys.argv) > 1 else "B"
SUBFOLDER = "gemini" if EXCHANGE == "G" else "binance"
EXCH_NAME = "Gemini" if EXCHANGE == "G" else "Binance.US"
FEE_RATE  = 0.012 if EXCHANGE == "G" else 0.001   # Gemini 1.2%, Binance 0.1%

_TRAINER_DIR = os.path.dirname(os.path.abspath(__file__))
_BOT_DIR     = os.path.dirname(_TRAINER_DIR)          # one level up = simplebot/
RUNTIME_DIR  = os.path.join(_BOT_DIR, SUBFOLDER)      # simplebot/binance/ or gemini/
CSV_FILE     = os.path.join(RUNTIME_DIR, "trades_export.csv")

# Minimum gain% we'd need to cover fees (round-trip)
BREAK_EVEN_PCT = FEE_RATE * 2 * 100  # e.g. 2.4% for Gemini, 0.2% for Binance

def load_csv():
    if not os.path.exists(CSV_FILE):
        print(f"❌ No export found: {CSV_FILE}")
        print(f"   Run first: python3 dump_trades.py {'G' if EXCHANGE == 'G' else ''}")
        sys.exit(1)
    rows = []
    with open(CSV_FILE) as f:
        for r in csv.DictReader(f):
            rows.append(r)
    return rows

def safe_float(v, default=None):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default

def main():
    rows = load_csv()
    closed = [r for r in rows if r["result"] not in ("OPEN", "")]
    open_  = [r for r in rows if r["result"] == "OPEN"]

    print()
    print("═══════════════════════════════════════════════════════════")
    print(f"  📊 Trade Analysis — {EXCH_NAME}")
    print(f"  Break-even fee cost: {BREAK_EVEN_PCT:.2f}% per round trip")
    print("═══════════════════════════════════════════════════════════")

    if not closed:
        print("\n  No closed trades to analyze yet.\n")
        sys.exit(0)

    # ── Overall summary ───────────────────────────────────────
    total_profit  = sum(safe_float(r["profit"], 0) for r in closed)
    total_spent   = sum(safe_float(r["spent"],  0) for r in closed if r["spent"])
    wins   = [r for r in closed if r["result"] == "WIN"]
    losses = [r for r in closed if r["result"] == "LOSS"]
    breaks = [r for r in closed if r["result"] == "BREAK"]

    # Fee-losing trades: closed with gain < break-even (even if "WIN" by tiny amount)
    fee_losers = [r for r in closed
                  if safe_float(r["gain_pct"], 0) < BREAK_EVEN_PCT
                  and r["result"] != "LOSS"]

    print(f"\n  Closed trades   : {len(closed)}")
    print(f"  Wins / Losses   : {len(wins)} / {len(losses)}  ({len(breaks)} break-even)")
    print(f"  Win rate        : {len(wins)/len(closed)*100:.1f}%")
    print(f"  Total profit    : ${total_profit:.4f}")
    if total_spent:
        print(f"  Return on spend : {total_profit/total_spent*100:.2f}%")
    print(f"\n  ⚠️  Trades below break-even ({BREAK_EVEN_PCT:.2f}%): {len(fee_losers)}"
          f"  ({len(fee_losers)/len(closed)*100:.0f}% of trades)")

    # ── Hold time analysis ────────────────────────────────────
    hold_times = [safe_float(r["hold_mins"]) for r in closed if safe_float(r["hold_mins"]) is not None]
    if hold_times:
        print(f"\n  Avg hold time   : {sum(hold_times)/len(hold_times):.1f} min")
        print(f"  Shortest hold   : {min(hold_times):.1f} min")
        print(f"  Longest hold    : {max(hold_times):.1f} min")
        short_holds = [t for t in hold_times if t < 5]
        if short_holds:
            print(f"  ⚠️  Trades < 5 min: {len(short_holds)} — selling too fast")

    # ── Per-token breakdown ───────────────────────────────────
    print("\n  ── By Token ────────────────────────────────────────────")
    print(f"  {'Token':<6} {'Trades':>6} {'Win%':>6} {'Profit':>9} {'AvgGain%':>9} {'AvgHold':>8}  {'Issue'}")
    print("  " + "─" * 70)

    by_sym = defaultdict(list)
    for r in closed:
        by_sym[r["sym"]].append(r)

    issues_found = []
    for sym in sorted(by_sym):
        trades_sym = by_sym[sym]
        wins_sym   = [r for r in trades_sym if r["result"] == "WIN"]
        profit_sym = sum(safe_float(r["profit"], 0) for r in trades_sym)
        gains      = [safe_float(r["gain_pct"]) for r in trades_sym if safe_float(r["gain_pct"]) is not None]
        holds      = [safe_float(r["hold_mins"]) for r in trades_sym if safe_float(r["hold_mins"]) is not None]
        avg_gain   = sum(gains) / len(gains) if gains else 0
        avg_hold   = sum(holds) / len(holds) if holds else 0
        win_pct    = len(wins_sym) / len(trades_sym) * 100

        issue = ""
        if avg_gain < BREAK_EVEN_PCT:
            issue = f"⚠️  avg gain {avg_gain:.2f}% < break-even {BREAK_EVEN_PCT:.2f}%"
            issues_found.append((sym, "avg gain below break-even", avg_gain))
        elif win_pct < 50:
            issue = f"⚠️  win rate {win_pct:.0f}% < 50%"
            issues_found.append((sym, "low win rate", win_pct))

        print(f"  {sym:<6} {len(trades_sym):>6} {win_pct:>5.0f}% {profit_sym:>9.4f} "
              f"{avg_gain:>8.3f}% {avg_hold:>7.1f}m  {issue}")

    # ── Sell reason breakdown ─────────────────────────────────
    print("\n  ── Why Did The Bot Sell? ───────────────────────────────")
    sell_reasons = defaultdict(list)
    for r in closed:
        reason = r.get("sell_reason", "unknown") or "unknown"
        # Bucket by type
        if "profit" in reason.lower() or "sell_pct" in reason.lower() or "target" in reason.lower():
            bucket = "✅ Hit profit target"
        elif "trailing" in reason.lower() or "trail" in reason.lower():
            bucket = "📉 Trailing stop"
        elif "rsi" in reason.lower() and "macd" in reason.lower():
            bucket = "⚡ RSI+MACD early exit"
        elif "stoch" in reason.lower():
            bucket = "⚡ StochRSI early exit"
        elif "emergency" in reason.lower() or "crash" in reason.lower():
            bucket = "🚨 Emergency exit"
        else:
            bucket = f"❓ {reason[:40]}"
        sell_reasons[bucket].append(safe_float(r["gain_pct"], 0))

    for bucket, gains in sorted(sell_reasons.items()):
        avg = sum(gains) / len(gains) if gains else 0
        below_be = sum(1 for g in gains if g < BREAK_EVEN_PCT)
        print(f"  {bucket}")
        print(f"    → {len(gains)} trades  avg gain: {avg:.3f}%  "
              f"below break-even: {below_be}/{len(gains)}")

    # ── Open positions ────────────────────────────────────────
    if open_:
        print(f"\n  ── Open Positions ({len(open_)}) ──────────────────────────────")
        for r in open_:
            print(f"  {r['sym']:<6} bought @ ${r['buy_price']}  qty:{r['qty']}  "
                  f"since: {r['buy_time'][:16] if r['buy_time'] else 'seeded'}")

    # ── Verdict & recommendations ──────────────────────────────
    print("\n  ── Verdict & Recommendations ───────────────────────────")
    if not issues_found and len(fee_losers) < len(closed) * 0.3:
        print("  ✅ Bot is performing well. No major issues found.")
    else:
        if fee_losers:
            pct = len(fee_losers) / len(closed) * 100
            print(f"  🔴 {pct:.0f}% of trades don't cover fees — sells triggered too early.")
            print(f"     Fix: add minimum gain gate before any sell trigger fires.")
        for sym, issue, val in issues_found:
            if "break-even" in issue:
                print(f"  🔴 {sym}: average gain {val:.3f}% is below {BREAK_EVEN_PCT:.2f}% fee cost.")
                print(f"     Fix: raise sell_pct for {sym} or tighten buy entry conditions.")
            elif "win rate" in issue:
                print(f"  🟡 {sym}: only {val:.0f}% win rate — buying at wrong times.")
                print(f"     Fix: raise RSI buy threshold for {sym} (more selective entry).")

        early_exits = sell_reasons.get("⚡ RSI+MACD early exit", []) + sell_reasons.get("⚡ StochRSI early exit", [])
        if early_exits:
            avg_early = sum(early_exits) / len(early_exits)
            print(f"\n  🟡 Early exits avg gain: {avg_early:.3f}% — ")
            if avg_early < BREAK_EVEN_PCT:
                print(f"     These exits are losing money after fees.")
                print(f"     Fix: require minimum {BREAK_EVEN_PCT:.1f}% gain before early exit fires.")

    print()
    print("═══════════════════════════════════════════════════════════")
    print()

if __name__ == "__main__":
    main()
