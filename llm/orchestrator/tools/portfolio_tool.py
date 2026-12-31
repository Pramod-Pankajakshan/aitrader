"""
portfolio_tool.py — LangGraph tool node: run_portfolio
=======================================================
WHAT IT DOES (step by step):
  1. Reads bot_state.json from datastore/trades/bot_state.json (relative to bot/)
  2. Extracts:
       - usd_balance      → cash available to deploy
       - open_positions   → list of {sym, qty, price, buy_price, value, cost, pnl_pct}
       - total_value      → usd_balance + sum(position values)
  3. If tokens specified in state, filters positions to just those tokens
  4. If question asks "how much can I buy X":
       - Computes affordable_qty = floor(usd_balance / current_price)
       - Adds per-token affordability to result
  5. Stores under tool_results["portfolio"] in state

NO API CALLS — reads bot_state.json directly (same as api_account() in bot_server.py).
"""

import json
import math
from pathlib import Path
import sys

_HERE = Path(__file__).resolve().parent
_BOT  = _HERE.parent.parent.parent
if str(_BOT) not in sys.path:
    sys.path.insert(0, str(_BOT))

STATE_FILE_REL = "datastore/trades/bot_state.json"


def run_portfolio(state: dict) -> dict:
    """
    LangGraph tool node — run_portfolio.

    Input state keys used:  tokens, question
    Output state keys set:  tool_results["portfolio"]
    """
    state_file = _BOT / STATE_FILE_REL
    tokens     = state.get("tokens") or []
    question   = (state.get("question") or "").lower()

    # ── 1. Read bot_state.json ─────────────────────────────────────────────────
    try:
        with open(state_file) as f:
            bot_state = json.load(f)
    except FileNotFoundError:
        return _store(state, {"error": f"bot_state.json not found at {state_file}"})
    except Exception as e:
        return _store(state, {"error": f"Failed to read bot_state.json: {e}"})

    # ── 2. Extract balance + positions ─────────────────────────────────────────
    usd_balance = float(bot_state.get("usd_balance", 0))
    all_tokens  = bot_state.get("tokens", {})

    open_positions = []
    for sym, t in all_tokens.items():
        if t.get("holding", False):
            qty       = float(t.get("qty", 0))
            price     = float(t.get("price", 0))
            buy_price = float(t.get("buy_price", 0))
            value     = qty * price
            cost      = qty * buy_price if buy_price else 0
            pnl_pct   = round((price - buy_price) / buy_price * 100, 2) if buy_price else 0
            open_positions.append({
                "sym":       sym,
                "qty":       qty,
                "price":     price,
                "buy_price": buy_price,
                "value":     round(value, 2),
                "cost":      round(cost, 2),
                "pnl_pct":   pnl_pct,
            })

    # Filter to requested tokens if specified
    if tokens:
        requested_upper = {t.upper() for t in tokens}
        open_positions  = [p for p in open_positions if p["sym"].upper() in requested_upper]

    total_position_value = sum(p["value"] for p in open_positions)
    total_value          = round(usd_balance + total_position_value, 2)

    # ── 3. Affordability calc for buy questions ────────────────────────────────
    affordability = {}
    if any(w in question for w in ["how much", "can i buy", "afford", "buy"]):
        for sym, t in all_tokens.items():
            if tokens and sym.upper() not in {tok.upper() for tok in tokens}:
                continue
            price = float(t.get("price", 0))
            if price > 0:
                affordable_qty  = math.floor(usd_balance / price)
                affordable_usd  = round(min(usd_balance, affordable_qty * price), 2)
                affordability[sym] = {
                    "current_price": price,
                    "affordable_qty": affordable_qty,
                    "affordable_usd": affordable_usd,
                }

    result = {
        "usd_balance":    round(usd_balance, 2),
        "total_value":    total_value,
        "open_positions": open_positions,
        "position_count": len(open_positions),
        "affordability":  affordability,
    }

    print(f"[portfolio_tool] balance=${usd_balance:.2f}, {len(open_positions)} open positions")
    return _store(state, result)


def _store(state: dict, data: dict) -> dict:
    tool_results = dict(state.get("tool_results") or {})
    tool_results["portfolio"] = data
    return {"tool_results": tool_results}
