#!/usr/bin/env python3
"""
bot_mcp_server.py — MCP server for SimpleBot on Mint
=====================================================
Exposes bot state as Claude tools via stdio transport.

Install on Mint:
  pip3 install mcp --break-system-packages

Run (Claude desktop connects via SSH):
  ssh pramod@MINT_IP python3 /home/pramod/bot/bot_mcp_server.py

Claude desktop config (~/.config/claude/claude_desktop_config.json):
  {
    "mcpServers": {
      "simplebot": {
        "command": "ssh",
        "args": ["-o", "StrictHostKeyChecking=no", "pramod@MINT_IP",
                 "python3", "/home/pramod/bot/bot_mcp_server.py"]
      }
    }
  }
"""

import json
import os
import re
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from mcp.server.fastmcp import FastMCP

# ── Paths ──────────────────────────────────────────────────────────────────────
BOT_DIR     = Path("/home/pramod/bot")
DS_DIR      = BOT_DIR / "datastore"
LOG_FILE    = DS_DIR / "trades" / "trades.log"
CONFIG_FILE = BOT_DIR / "model_only_config.json"
DB_PATHS    = [
    DS_DIR / "BINANCE.US" / "training" / "ml_decisions.db",
    DS_DIR / "training" / "ml_decisions.db",
]

mcp = FastMCP("simplebot")


# ── Helpers ────────────────────────────────────────────────────────────────────

def _get_db():
    for p in DB_PATHS:
        if p.exists():
            conn = sqlite3.connect(str(p))
            conn.row_factory = sqlite3.Row
            return conn
    return None


def _tail_log(n: int = 200) -> list:
    if not LOG_FILE.exists():
        return []
    lines = LOG_FILE.read_text(errors="replace").splitlines()
    return lines[-n:]


def _parse_action_lines(lines: list) -> list:
    """Parse ACTION log lines into structured dicts."""
    actions = []
    for l in lines:
        if "ACTION" not in l:
            continue
        m = re.search(
            r"\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\].*ACTION.*\] "
            r"(BUY|SELL|SKIP) (\w+) @ \$([\d.]+) — (.+)", l
        )
        if m:
            actions.append({
                "ts":     m.group(1),
                "action": m.group(2),
                "symbol": m.group(3),
                "price":  float(m.group(4)),
                "reason": m.group(5).strip(),
            })
    return actions


# ── Tools ──────────────────────────────────────────────────────────────────────

@mcp.tool()
def get_bot_status() -> str:
    """
    Quick summary of what the bot is doing right now:
    last activity time, recent actions, mode, errors, rally tokens.
    """
    lines = _tail_log(300)
    if not lines:
        return "No log file found at " + str(LOG_FILE)

    last_line = lines[-1]
    last_ts   = re.search(r"\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\]", last_line)
    last_ts   = last_ts.group(1) if last_ts else "unknown"

    actions = _parse_action_lines(lines)
    buys    = [a for a in actions if a["action"] == "BUY"]
    sells   = [a for a in actions if a["action"] == "SELL"]
    errors  = [l for l in lines if "[ERROR]" in l or "ERROR" in l]

    # Detect mode
    mode = "SIGNAL"
    for l in reversed(lines):
        if "MODEL_ONLY" in l or "model_only" in l.lower():
            mode = "MODEL_ONLY"
            break

    # Rally tokens being watched
    rally_tokens = set()
    for l in lines[-100:]:
        if "RALLY BUY" in l or "rally" in l.lower():
            m = re.search(r"RALLY.*?(\b[A-Z]{2,8}\b)", l)
            if m:
                rally_tokens.add(m.group(1))

    result = {
        "last_activity":  last_ts,
        "log_window":     f"last {len(lines)} lines",
        "mode":           mode,
        "recent_buys":    len(buys),
        "recent_sells":   len(sells),
        "errors":         len(errors),
        "rally_watching": sorted(rally_tokens) if rally_tokens else [],
        "last_buy":       buys[-1] if buys else None,
        "last_sell":      sells[-1] if sells else None,
        "last_error":     errors[-1].strip()[-250:] if errors else None,
    }
    return json.dumps(result, indent=2)


@mcp.tool()
def get_recent_trades(hours: int = 24, action_type: str = "ALL") -> str:
    """
    Get recent trade actions from the log.
    action_type: BUY | SELL | SKIP | ALL
    hours: how many hours back to look (default 24)
    """
    all_lines = _tail_log(5000)
    cutoff    = datetime.utcnow() - timedelta(hours=hours)

    actions  = _parse_action_lines(all_lines)
    filtered = []
    for a in actions:
        try:
            ts = datetime.strptime(a["ts"], "%Y-%m-%d %H:%M:%S")
            if ts >= cutoff:
                if action_type == "ALL" or a["action"] == action_type:
                    filtered.append(a)
        except Exception:
            pass

    return json.dumps({
        "period_hours": hours,
        "filter":       action_type,
        "count":        len(filtered),
        "trades":       filtered
    }, indent=2)


@mcp.tool()
def get_open_positions() -> str:
    """
    Estimate open positions by finding BUYs without matching SELLs
    in the log tail (last 10,000 lines).
    """
    all_lines = _tail_log(10000)
    actions   = _parse_action_lines(all_lines)

    open_pos = {}
    for a in actions:
        sym = a["symbol"]
        if a["action"] == "BUY":
            open_pos[sym] = {"symbol": sym, "buy_price": a["price"], "buy_ts": a["ts"]}
        elif a["action"] == "SELL" and sym in open_pos:
            del open_pos[sym]

    positions = list(open_pos.values())
    return json.dumps({
        "open_positions": len(positions),
        "positions":      positions
    }, indent=2)


@mcp.tool()
def get_config() -> str:
    """Read the current model_only_config.json from the bot."""
    if not CONFIG_FILE.exists():
        return json.dumps({"error": "config file not found at " + str(CONFIG_FILE)})
    return CONFIG_FILE.read_text()


@mcp.tool()
def set_config(key: str, value) -> str:
    """
    Update a single key in model_only_config.json.
    Safe keys: enabled, min_accuracy, experience_model_enabled,
               rule_model_enabled, buy_weight_threshold, voting_mode
    """
    SAFE_KEYS = {
        "enabled", "min_accuracy",
        "experience_model_enabled", "rule_model_enabled",
        "buy_weight_threshold", "voting_mode",
    }
    if key not in SAFE_KEYS:
        return json.dumps({"error": f"Key '{key}' not in safe list: {sorted(SAFE_KEYS)}"})

    if not CONFIG_FILE.exists():
        return json.dumps({"error": "config file not found"})

    cfg = json.loads(CONFIG_FILE.read_text())
    old = cfg.get(key)
    cfg[key] = value
    CONFIG_FILE.write_text(json.dumps(cfg, indent=2))
    return json.dumps({"ok": True, "key": key, "old": old, "new": value})


@mcp.tool()
def get_db_stats() -> str:
    """
    ml_decisions.db row counts and per-symbol buy counts.
    Shows how much training data has been collected.
    """
    conn = _get_db()
    if not conn:
        return json.dumps({"error": "ml_decisions.db not found", "tried": [str(p) for p in DB_PATHS]})

    result = {}
    for table, label_col in [
        ("buy_decisions",  "buy_quality"),
        ("skip_decisions", "market_verdict"),
        ("sell_decisions", "sell_quality"),
        ("hold_decisions", "hold_quality"),
    ]:
        try:
            total    = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            labelled = conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE {label_col} IS NOT NULL"
            ).fetchone()[0]
            result[table] = {"total": total, "labelled": labelled}
        except Exception as e:
            result[table] = {"error": str(e)}

    try:
        rows = conn.execute("""
            SELECT symbol, COUNT(*) as total,
                   SUM(buy_quality IS NOT NULL) as labelled
            FROM buy_decisions GROUP BY symbol ORDER BY symbol
        """).fetchall()
        result["per_symbol"] = [dict(r) for r in rows]
    except Exception as e:
        result["per_symbol_error"] = str(e)

    conn.close()
    return json.dumps(result, indent=2)


@mcp.tool()
def tail_log(lines: int = 100, filter_term: str = "") -> str:
    """
    Read the last N lines of trades.log, optionally filtered by a term.
    Useful for spot-checking errors, a specific symbol, or recent decisions.
    """
    all_lines = _tail_log(max(lines * 4, 500))
    if filter_term:
        all_lines = [l for l in all_lines if filter_term.lower() in l.lower()]
    return "\n".join(all_lines[-lines:])


@mcp.tool()
def get_errors(hours: int = 24) -> str:
    """Get all ERROR lines from the log in the last N hours."""
    all_lines = _tail_log(5000)
    cutoff    = datetime.utcnow() - timedelta(hours=hours)
    errors    = []
    for l in all_lines:
        if "ERROR" not in l:
            continue
        m = re.search(r"\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\]", l)
        if not m:
            continue
        try:
            ts = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
            if ts >= cutoff:
                errors.append(l.strip())
        except Exception:
            pass
    return json.dumps({"hours": hours, "count": len(errors), "errors": errors}, indent=2)


@mcp.tool()
def run_training(model: str = "both") -> str:
    """
    Trigger model training on Mint.
    model: 'experience' | 'rule' | 'both'
    Runs train_experience.py and/or train_rule.py and returns stdout.
    """
    import subprocess
    results = {}
    scripts = []
    if model in ("experience", "both"):
        scripts.append(("experience", str(BOT_DIR / "train_experience.py")))
    if model in ("rule", "both"):
        scripts.append(("rule", str(BOT_DIR / "train_rule.py")))

    for name, script in scripts:
        if not Path(script).exists():
            results[name] = {"error": f"{script} not found"}
            continue
        try:
            r = subprocess.run(
                ["python3", script],
                capture_output=True, text=True, timeout=120, cwd=str(BOT_DIR)
            )
            results[name] = {
                "returncode": r.returncode,
                "stdout":     r.stdout[-3000:],
                "stderr":     r.stderr[-500:] if r.stderr else "",
            }
        except subprocess.TimeoutExpired:
            results[name] = {"error": "timeout after 120s"}
        except Exception as e:
            results[name] = {"error": str(e)}

    return json.dumps(results, indent=2)


# ── Entry point ────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    mcp.run(transport="stdio")
