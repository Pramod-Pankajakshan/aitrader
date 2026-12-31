"""
tools/portfolio.py — Portfolio state tool
==========================================
Tool:
  get_portfolio_state()  → reads bot_persist.json (durable truth)

bot_persist.json structure (confirmed from production):
  {
    trading_capital, daily_profit, monthly_profit,
    total_all_profit, total_all_losses, total_fees_paid,
    today, current_month, saved_at,
    positions: { SYM: {holding, qty, ...} },
    price_history: { SYM: [...] },
    btc_history: [...], eth_history: [...]
  }

No Binance API calls — this file is written by simplebot and is the
canonical source of truth for the LLM orchestrator.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def get_portfolio_state(bot_persist_path: str) -> dict[str, Any]:
    """
    Current portfolio state from bot_persist.json.

    Returns:
        {
            trading_capital, daily_profit, monthly_profit,
            total_profit, total_losses, total_fees_paid,
            open_positions: [ {symbol, qty, buy_price, ...} ],
            position_count,
            watched_tokens,   ← symbols tracked in price_history
            today, saved_at,
            source
        }
    """
    path = Path(bot_persist_path)
    try:
        raw  = path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except FileNotFoundError:
        return {
            "error":  f"bot_persist.json not found at {path}",
            "source": str(path),
        }
    except json.JSONDecodeError as exc:
        return {
            "error":  f"bot_persist.json is malformed: {exc}",
            "source": str(path),
        }
    except Exception as exc:
        logger.exception("get_portfolio_state failed reading %s", path)
        return {"error": str(exc), "source": str(path)}

    # ── Extract open positions ────────────────────────────────────────────────
    raw_positions = data.get("positions") or {}
    open_positions = []

    for sym, pos in raw_positions.items():
        # A position is "open" if holding=True OR qty > 0
        qty     = float(pos.get("qty", 0) or 0)
        holding = pos.get("holding", False)

        if not (holding or qty > 0):
            continue

        buy_price  = float(pos.get("buy_price", 0) or 0)
        cur_price  = float(pos.get("price", 0) or 0)
        value      = round(qty * cur_price, 4) if cur_price else 0
        cost       = round(qty * buy_price, 4) if buy_price else 0
        pnl_pct    = (
            round((cur_price - buy_price) / buy_price * 100, 2)
            if buy_price and buy_price > 0 else None
        )

        open_positions.append({
            "symbol":    sym,
            "qty":       qty,
            "buy_price": buy_price,
            "cur_price": cur_price,
            "value_usd": value,
            "cost_usd":  cost,
            "pnl_pct":   pnl_pct,
            "holding":   holding,
        })

    # ── Watched tokens (have price history tracked) ───────────────────────────
    price_hist    = data.get("price_history") or {}
    watched_tokens = sorted(price_hist.keys())

    return {
        "trading_capital": data.get("trading_capital"),
        "daily_profit":    data.get("daily_profit"),
        "monthly_profit":  data.get("monthly_profit"),
        "total_profit":    data.get("total_all_profit"),
        "total_losses":    data.get("total_all_losses"),
        "total_fees_paid": data.get("total_fees_paid"),
        "open_positions":  open_positions,
        "position_count":  len(open_positions),
        "watched_tokens":  watched_tokens,
        "today":           data.get("today"),
        "saved_at":        data.get("saved_at"),
        "source":          str(path),
    }
