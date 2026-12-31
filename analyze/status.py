"""
status.py — SimpleBot status viewer
Shows cash balance, fund allocation, and open positions.

Usage:
    python3 status.py        ← Binance.US (default)
    python3 status.py G      ← Gemini
"""

import json
import os
import sys
import time
from datetime import datetime

# ── Exchange selection ────────────────────────────────────────
EXCHANGE = sys.argv[1].upper() if len(sys.argv) > 1 else "B"
if EXCHANGE == "G":
    SUBFOLDER = "gemini"
    EXCH_NAME = "Gemini"
else:
    SUBFOLDER = "binance"
    EXCH_NAME = "Binance.US"

_BOT_DIR    = os.path.dirname(os.path.abspath(__file__))
RUNTIME_DIR = os.path.join(_BOT_DIR, SUBFOLDER)
STATE_FILE   = os.path.join(RUNTIME_DIR, "bot_state.json")
LOG_FILE     = os.path.join(RUNTIME_DIR, "trades.log")
JOURNAL_FILE = os.path.join(RUNTIME_DIR, "trade_journal.jsonl")

def load_json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return {}

def fmt_age(ts):
    if not ts:
        return "unknown"
    age = time.time() - ts
    if age < 60:   return f"{int(age)}s ago"
    if age < 3600: return f"{int(age/60)}m ago"
    return f"{int(age/3600)}h ago"

# ── Reason → human label ──────────────────────────────────────
_REASON_LABELS = {
    "profit_target":    "hit profit target",
    "trailing_stop":    "trailing stop triggered",
    "stop_loss":        "stop-loss hit",
    "bear_early_exit":  "bear market — early exit",
    "daily_target":     "daily profit target reached",
    "crash_stop_loss":  "BTC crash stop-loss",
    "rule":             "sell rules met",
    "momentum_hold":    "momentum hold then sold",
    "seeded":           "pre-existing balance",
    "dollar_target_5pct": "hit 5% dollar target",
}

def _reason(entry):
    r = entry.get("reason", "")
    return _REASON_LABELS.get(r, r) if r else "—"

def load_journal(n=20):
    """Read last n entries from trade_journal.jsonl, newest first."""
    entries = []
    try:
        with open(JOURNAL_FILE) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    entries.append(json.loads(line))
                except Exception:
                    pass
    except FileNotFoundError:
        return []
    return list(reversed(entries[-n:]))

def main():
    state = load_json(STATE_FILE)
    if not state:
        print(f"\n  ❌ No state file found at {STATE_FILE}")
        print("     Is the bot running?\n")
        return

    tokens     = state.get("tokens", {})
    allocation = state.get("allocation", {})
    positions  = {sym: t for sym, t in tokens.items() if t.get("holding")}
    usd_bal    = state.get("usd_balance", 0.0)
    capital    = state.get("capital", 0.0)
    last_ts    = state.get("timestamp", 0)
    bot_ver    = state.get("bot_version", state.get("exchange", "?"))
    exch       = state.get("exchange", EXCH_NAME)
    mode       = state.get("mode", "normal")
    fg_val     = state.get("fear_greed", None)
    fg_label   = state.get("fear_greed_label", "")
    daily      = state.get("daily_profit", 0.0)
    monthly    = state.get("monthly_profit", 0.0)
    alltime    = state.get("all_time", 0.0)
    updated    = state.get("updated", "")

    # Total value in positions
    total_in_positions = 0.0
    for sym, t in tokens.items():
        if t.get("holding") and t.get("qty") and t.get("buy_price"):
            total_in_positions += t["qty"] * t.get("price", t["buy_price"])

    print()
    print("╔══════════════════════════════════════════════════════════════╗")
    print(f"║  🤖 SIMPLEBOT [{exch}]  {'🚨 EMERGENCY' if mode=='emergency' else '🟢 normal':>20}  ║")
    print(f"║  Updated: {updated[:19] if updated else 'unknown':<20}                          ║")
    print("╠══════════════════════════════════════════════════════════════╣")

    # ── Cash & capital ────────────────────────────────────────
    print(f"║                                                              ║")
    print(f"║  💵 Cash available   : ${usd_bal:>10.2f}                          ║")
    print(f"║  📊 In positions     : ${total_in_positions:>10.2f}                          ║")
    print(f"║  💼 Trading capital  : ${capital:>10.2f}                          ║")
    if fg_val is not None:
        print(f"║  😨 Fear & Greed     :  {fg_val:>3}  {fg_label:<30}  ║")

    # ── Profit ────────────────────────────────────────────────
    print(f"║                                                              ║")
    print(f"║  📅 Today's profit   : ${daily:>+10.4f}  (target $10+)           ║")
    print(f"║  📆 Month profit     : ${monthly:>+10.4f}                          ║")
    print(f"║  🏆 All-time profit  : ${alltime:>+10.4f}                          ║")

    # ── Fund allocation ───────────────────────────────────────
    print(f"║                                                              ║")
    print(f"║  ── Fund Allocation ─────────────────────────────────────── ║")
    print(f"║  {'Token':<6}  {'Allocated':>10}  {'Status':<20}  {'Pct of cash':>10}  ║")
    print(f"║  {'─'*57}  ║")
    total_alloc = sum(allocation.values()) if allocation else 0
    for sym in sorted(allocation):
        alloc = allocation[sym]
        t     = tokens.get(sym, {})
        if t.get("holding"):
            qty       = t.get("qty", 0)
            buy_price = t.get("buy_price", 0)
            cur_price = t.get("price", buy_price)
            pnl_pct   = ((cur_price - buy_price) / buy_price * 100) if buy_price else 0
            arrow     = "▲" if pnl_pct >= 0 else "▼"
            status    = f"HOLDING {arrow}{abs(pnl_pct):.2f}%"
        else:
            status = "watching"
        pct = (alloc / (usd_bal + total_in_positions) * 100) if (usd_bal + total_in_positions) > 0 else 0
        print(f"║  {sym:<6}  ${alloc:>9.2f}  {status:<20}  {pct:>9.1f}%  ║")
    print(f"║  {'─'*57}  ║")
    print(f"║  {'TOTAL':<6}  ${total_alloc:>9.2f}                              ║")

    # ── Open positions ────────────────────────────────────────
    if positions:
        print(f"║                                                              ║")
        print(f"║  ── Open Positions ──────────────────────────────────────── ║")
        print(f"║  {'Token':<6}  {'Qty':>12}  {'Bought@':>9}  {'Now':>9}  {'P&L':>8}  ║")
        print(f"║  {'─'*57}  ║")
        for sym, t in sorted(positions.items()):
            qty       = t.get("qty", 0)
            buy_price = t.get("buy_price", 0)
            cur_price = t.get("price", buy_price)
            pnl_pct   = ((cur_price - buy_price) / buy_price * 100) if buy_price else 0
            pnl_usd   = (cur_price - buy_price) * qty
            arrow     = "▲" if pnl_pct >= 0 else "▼"
            print(f"║  {sym:<6}  {qty:>12.6f}  {buy_price:>9.4f}  {cur_price:>9.4f}  "
                  f"{arrow}{abs(pnl_pct):>5.2f}%  ║")
    else:
        print(f"║                                                              ║")
        print(f"║  No open positions — watching for buy signals.               ║")

    # ── Actions summary ───────────────────────────────────────
    print(f"║                                                              ║")
    print("╠══════════════════════════════════════════════════════════════╣")
    print("║  Recent Actions  (newest first)                              ║")
    print("╠══════════════════════════════════════════════════════════════╣")
    journal = load_journal(n=20)
    if not journal:
        print("║  (no trades recorded yet)                                    ║")
    else:
        for e in journal:
            kind      = e.get("type", "?").upper()
            sym       = e.get("sym", "?")
            price     = e.get("price", 0.0)
            ts_raw    = e.get("ts", "")
            # Parse timestamp → short time string
            try:
                dt  = datetime.fromisoformat(ts_raw)
                when = dt.strftime("%m-%d %H:%M")
            except Exception:
                when = ts_raw[:16] if ts_raw else "—"

            if kind == "BUY":
                spent  = e.get("spent", 0.0)
                score  = e.get("score", 0)
                line   = f"🟢 BUY  {sym:<4}  ${price:<10.4f}  ${spent:.2f} deployed  [score={score:.0f}]"
                why    = "buy signal: RSI+MACD+EMA+dip all aligned"
            elif kind == "SELL":
                profit    = e.get("profit", 0.0)
                buy_price = e.get("buy_price", price)
                pnl_pct   = ((price - buy_price) / buy_price * 100) if buy_price else 0
                arrow     = "▲" if profit >= 0 else "▼"
                pnl_str   = f"{arrow}${abs(profit):.4f} ({arrow}{abs(pnl_pct):.2f}%)"
                reason    = _reason(e)
                held_m    = int(e.get("held_secs", 0) / 60)
                line      = f"🔴 SELL {sym:<4}  ${price:<10.4f}  {pnl_str:<22} held {held_m}m"
                why       = f"reason: {reason}"
            else:
                line = f"   {kind} {sym}  ${price:.4f}"
                why  = ""

            # Fit both lines into the box (max 60 chars each)
            l1 = f"{when}  {line}"
            l2 = f"{'':>16}{why}"
            if len(l1) > 60: l1 = l1[:57] + "..."
            if len(l2) > 60: l2 = l2[:57] + "..."
            print(f"║  {l1:<60}  ║")
            if why:
                print(f"║  {l2:<60}  ║")
            print(f"║  {'─'*60}  ║")

    # ── Recent log ────────────────────────────────────────────
    print(f"║                                                              ║")
    print("╠══════════════════════════════════════════════════════════════╣")
    print("║  Recent log                                                  ║")
    print("╠══════════════════════════════════════════════════════════════╣")
    try:
        with open(LOG_FILE) as f:
            lines = f.readlines()
        for line in lines[-12:]:
            # Trim to fit box width
            text = line.rstrip()
            if len(text) > 62:
                text = text[:59] + "..."
            print(f"║  {text:<62}  ║")
    except FileNotFoundError:
        print(f"║  (log not found)                                             ║")
    except Exception as e:
        print(f"║  (error reading log: {e})                                    ║")

    print("╚══════════════════════════════════════════════════════════════╝")
    print()

if __name__ == "__main__":
    main()
