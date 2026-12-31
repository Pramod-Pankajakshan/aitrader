#!/usr/bin/env python3
"""
bot_server.py — SimpleBot Live Dashboard Server
================================================
Runs on Mint (port 8080), serves a real-time dashboard and JSON API.
Reads bot_state.json, trade_journal.jsonl, and trades.log — no bot coupling.

Usage:
    python3 bot_server.py                      # default port 8080
    python3 bot_server.py --port 9090          # custom port
    python3 bot_server.py --host 0.0.0.0       # LAN access (default)

API endpoints:
    GET /              → dashboard HTML
    GET /api/status    → current bot state (JSON)
    GET /api/trades    → recent trades from journal (JSON)
    GET /api/logs      → recent log lines, WARN/ERROR highlighted (JSON)
    GET /api/events    → spike/crash events from log (JSON)
    GET /download/log     → download trades.log
    GET /download/journal → download trade_journal.jsonl
    GET /download/state   → download bot_state.json
    GET /download/persist → download bot_persist.json
    GET /download/mldata  → download ml_training_data.jsonl
    GET /download/all     → download everything as a timestamped ZIP
"""

import argparse, io, json, os, re, sys, time, threading, zipfile
from datetime import datetime, timedelta
from pathlib import Path
from flask import Flask, jsonify, request, send_from_directory, send_file, abort

# ── Paths ─────────────────────────────────────────────────────────────────────
_BOT_DIR   = os.path.dirname(os.path.abspath(__file__))
_DS_DIR    = os.path.join(_BOT_DIR, "datastore")
STATE_FILE    = os.path.join(_DS_DIR, "trades", "bot_state.json")
JOURNAL_FILE  = os.path.join(_DS_DIR, "trades", "trade_journal.jsonl")
LOG_FILE      = os.path.join(_DS_DIR, "trades", "trades.log")
PERSIST_FILE  = os.path.join(_DS_DIR, "trades", "bot_persist.json")
ML_DATA_FILE  = os.path.join(_DS_DIR, "training", "ml_training_data.jsonl")
MODELS_DIR    = os.path.join(_DS_DIR, "models", "market")
REPORTS_DIR   = os.path.join(_DS_DIR, "reports")
OVERRIDE_FILE  = os.path.join(_DS_DIR, "overrides", "manual_override.txt")
SIGNALS_FILE   = os.path.join(_DS_DIR, "signals", "market_signals.jsonl")

app = Flask(__name__)

# ── LLM analyst import (lazy — only needed when /api/llm_* is hit) ─────────
_llm_analyst = None
_llm_graph    = None   # LangGraph orchestrator (lazy)

def _get_llm_analyst():
    global _llm_analyst
    if _llm_analyst is None:
        try:
            import importlib.util, sys as _sys
            _spec = importlib.util.spec_from_file_location(
                "llm_analyst",
                os.path.join(_BOT_DIR, "llm", "llm_analyst.py"),
            )
            _llm_analyst = importlib.util.module_from_spec(_spec)
            _spec.loader.exec_module(_llm_analyst)
        except Exception as _e:
            _llm_analyst = None
            raise RuntimeError(f"llm_analyst.py not found or failed to load: {_e}")
    return _llm_analyst

# ── Market signal writer ──────────────────────────────────────────────────────

def write_market_snapshot():
    """
    Read current bot state and write one JSON line to market_signals.jsonl.
    Called by _signal_writer_thread every 30 minutes.
    Fails silently if state is unavailable (bot may not be running).
    """
    try:
        state = _read_json(STATE_FILE)
        if not state:
            return   # bot hasn't written state yet

        # Extract fields — all may be missing; use sensible defaults
        signals = state.get("signals", {})
        tokens  = state.get("tokens", {})

        btc_rsi      = signals.get("btc_rsi")
        fg_value     = signals.get("fg_value")
        fg_zone      = signals.get("fg_zone", "?")
        momentum     = signals.get("btc_momentum", signals.get("momentum", "?"))
        btc_drop_1h  = signals.get("btc_drop_1h")
        n_positions  = len([sym for sym, t in tokens.items()
                            if isinstance(t, dict) and t.get("position")])
        usd_balance  = state.get("usd_balance", state.get("free_usd"))

        # Skip-rate today: count skips in today's log
        skip_rate_today = None
        top_skip_reason = None
        try:
            today = datetime.now().strftime("%Y-%m-%d")
            lines = _tail_log(2000)
            today_lines = [l for l in lines if l.startswith(today)]
            skips  = [l for l in today_lines if "SKIP" in l]
            total_evals = max(len(today_lines), 1)
            skip_rate_today = round(len(skips) / total_evals * 100, 1)
            # top skip reason from last 50 skips
            reasons = {}
            for l in skips[-50:]:
                # try to extract reason word after SKIP
                parts = l.split("SKIP")
                if len(parts) > 1:
                    r = parts[1].strip().split()[0] if parts[1].strip() else "unknown"
                    reasons[r] = reasons.get(r, 0) + 1
            if reasons:
                top_skip_reason = max(reasons, key=reasons.get)
        except Exception:
            pass

        row = {
            "ts":              datetime.now().isoformat(timespec="seconds"),
            "btc_rsi":         round(float(btc_rsi), 2) if btc_rsi is not None else None,
            "fg_value":        fg_value,
            "fg_zone":         fg_zone,
            "momentum":        momentum,
            "btc_drop_1h":     round(float(btc_drop_1h), 3) if btc_drop_1h is not None else None,
            "n_positions":     n_positions,
            "usd_balance":     round(float(usd_balance), 2) if usd_balance is not None else None,
            "skip_rate_today": skip_rate_today,
            "top_skip_reason": top_skip_reason,
        }

        os.makedirs(os.path.dirname(SIGNALS_FILE), exist_ok=True)
        with open(SIGNALS_FILE, "a") as f:
            f.write(json.dumps(row) + "\n")

    except Exception as e:
        # Non-fatal — don't crash the server thread
        print(f"[signal_writer] error: {e}", flush=True)


def _signal_writer_thread():
    """Daemon thread: write market snapshot every 30 minutes."""
    INTERVAL = 1800   # 30 min
    # write one immediately on startup so we don't wait 30 min for first row
    write_market_snapshot()
    while True:
        time.sleep(INTERVAL)
        write_market_snapshot()


# ── Helpers ───────────────────────────────────────────────────────────────────
def _read_json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return {}

def _mtime(path):
    try:
        return os.path.getmtime(path)
    except Exception:
        return 0

def _age_str(ts):
    """Human-readable age from epoch timestamp."""
    if not ts:
        return "never"
    secs = time.time() - ts
    if secs < 60:     return f"{int(secs)}s ago"
    if secs < 3600:   return f"{int(secs/60)}m ago"
    if secs < 86400:  return f"{int(secs/3600)}h ago"
    return f"{int(secs/86400)}d ago"

def _tail_log(n=300):
    """Read last n lines of the log file efficiently."""
    try:
        with open(LOG_FILE, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            buf, lines = b"", []
            chunk = 8192
            pos = size
            while pos > 0 and len(lines) < n + 1:
                read = min(chunk, pos)
                pos -= read
                f.seek(pos)
                buf = f.read(read) + buf
                lines = buf.split(b"\n")
            return [l.decode("utf-8", errors="replace") for l in lines[-n:] if l]
    except Exception:
        return []

def _journal_trades(hours=48):
    """Read recent trades from JSONL journal."""
    cutoff = time.time() - hours * 3600
    trades = []
    try:
        with open(JOURNAL_FILE) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                    ts = rec.get("ts", 0)
                    if isinstance(ts, str):
                        try:
                            ts = datetime.fromisoformat(ts).timestamp()
                        except Exception:
                            ts = 0
                    if ts >= cutoff:
                        rec["ts"] = ts
                        trades.append(rec)
                except Exception:
                    pass
    except Exception:
        pass
    return sorted(trades, key=lambda x: x.get("ts", 0), reverse=True)

def _ml_accuracies():
    """Read accuracy from each token's ensemble model meta file."""
    result = {}
    try:
        for fname in os.listdir(MODELS_DIR):
            if not fname.endswith("_model.json"):
                continue
            sym = fname.replace("_model.json", "").upper()
            try:
                with open(os.path.join(MODELS_DIR, fname)) as f:
                    data = json.load(f)
                acc = data.get("meta", {}).get("accuracy")
                if acc is not None:
                    result[sym] = round(float(acc), 4)
            except Exception:
                pass
    except Exception:
        pass
    return result

def _parse_events(lines):
    """Extract spike/crash/dust events from log lines."""
    events = []
    patterns = [
        (r"SPIKE\s+(\w+)\s+([▲▼].+?)(?:\s+—|\s+in)", "spike"),
        (r"BTC down ([\d.]+)%",                        "btc_crash"),
        (r"Dust rescue: (\w+)",                         "dust_rescue"),
        (r"crash_stoploss",                             "crash_sell"),
        (r"trailing stop",                              "trail_stop"),
    ]
    for line in lines:
        ts_match = re.match(r"\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\]", line)
        ts_str = ts_match.group(1) if ts_match else ""
        for pat, kind in patterns:
            m = re.search(pat, line)
            if m:
                events.append({
                    "ts":    ts_str,
                    "kind":  kind,
                    "line":  line.strip(),
                    "detail": m.group(1) if m.lastindex else "",
                })
                break
    return events[-50:]   # keep last 50 events

# ── API endpoints ─────────────────────────────────────────────────────────────
@app.route("/api/status")
def api_status():
    state = _read_json(STATE_FILE)
    _now = time.time()
    _sm = _mtime(STATE_FILE)
    state["_state_age"]     = _age_str(_sm)
    state["_state_mtime"]   = _sm
    state["_state_age_sec"] = round(_now - _sm) if _sm else None  # server-side age, no clock skew
    state["_log_mtime"] = _lm = _mtime(LOG_FILE)  # _lm reused for _log_age below
    state["_log_age"]       = _age_str(_lm)
    state["_log_age_sec"]   = round(_now - _lm) if _lm else None  # server-side age, no clock skew
    state["_server_time"] = datetime.now().isoformat()
    # Inject ML accuracy into each token's dict (read from model files, not simplebot.py)
    ml_acc = _ml_accuracies()
    tokens = state.get("tokens", {})
    for sym, acc in ml_acc.items():
        if sym in tokens:
            tokens[sym]["ml_accuracy"] = acc
    state["tokens"] = tokens
    state["ml_accuracies"] = ml_acc   # also expose at top level
    return jsonify(state)

@app.route("/api/trades")
def api_trades():
    hours = 48
    trades = _journal_trades(hours)
    return jsonify({"trades": trades, "hours": hours, "count": len(trades)})

@app.route("/api/daily_summary")
def api_daily_summary():
    """Return per-day stats for the last 5 days (buys, sells, P&L, fees, win%)."""
    trades = _journal_trades(hours=5 * 24)
    from collections import defaultdict
    days = defaultdict(lambda: {"buys": 0, "sells": 0, "gross_pnl": 0.0,
                                 "fees": 0.0, "target_hits": 0, "sell_count": 0})
    for t in trades:
        ts = t.get("ts", 0)
        ttype = t.get("type", "").upper()
        day = datetime.fromtimestamp(ts).strftime("%Y-%m-%d") if ts else "unknown"
        profit = float(t.get("profit", 0) or 0)
        fee    = abs(float(t.get("fees", 0) or 0))
        reason = t.get("reason", "")
        if ttype in ("BUY", "DCA"):
            days[day]["buys"] += 1
        elif ttype == "SELL":
            days[day]["sells"] += 1
            days[day]["gross_pnl"] += profit
            days[day]["fees"] += fee
            days[day]["sell_count"] += 1
            # Win = sell that hit target (not time_force or stop_loss)
            if not any(k in reason for k in ("time_force", "stop_loss", "btc_crash")):
                days[day]["target_hits"] += 1
    result = []
    for day in sorted(days.keys(), reverse=True)[:5]:
        d = days[day]
        sc = d["sell_count"]
        result.append({
            "date":       day,
            "buys":       d["buys"],
            "sells":      d["sells"],
            "gross_pnl":  round(d["gross_pnl"], 4),
            "fees":       round(d["fees"], 4),
            "net_pnl":    round(d["gross_pnl"] - d["fees"], 4),
            "win_rate":   round(d["target_hits"] / sc * 100, 1) if sc else None,
        })
    return jsonify({"days": result})

@app.route("/api/journal_debug")
def api_journal_debug():
    """Return last 10 raw journal records + field inventory for debugging."""
    all_trades = _journal_trades(hours=5 * 24)
    # also show last 10 lines raw regardless of cutoff
    raw_last = []
    try:
        with open(JOURNAL_FILE) as f:
            lines = [l.strip() for l in f if l.strip()]
        for l in lines[-10:]:
            try:
                raw_last.append(json.loads(l))
            except Exception:
                raw_last.append({"_raw": l})
    except Exception as e:
        raw_last = [{"error": str(e)}]
    # count by type field
    type_counts = {}
    for t in all_trades:
        k = str(t.get("type", "__missing__"))
        type_counts[k] = type_counts.get(k, 0) + 1
    return jsonify({
        "trades_in_window": len(all_trades),
        "type_counts": type_counts,
        "last_10_raw": raw_last,
        "journal_file": JOURNAL_FILE,
    })

@app.route("/api/logs")
def api_logs():
    lines = _tail_log(400)
    result = []
    for line in reversed(lines):
        level = "INFO"
        if "[ERROR]" in line or "[CRIT]" in line:
            level = "ERROR"
        elif "[WARN]" in line:
            level = "WARN"
        result.append({"line": line, "level": level})
    return jsonify({"lines": result[:200], "log_age": _age_str(_mtime(LOG_FILE))})

@app.route("/api/events")
def api_events():
    lines = _tail_log(2000)
    events = _parse_events(lines)
    return jsonify({"events": list(reversed(events))})

@app.route("/api/trade/<trade_id>/logs")
def api_trade_logs(trade_id):
    """Return all log lines that contain a specific trade_id."""
    if not trade_id or len(trade_id) < 6:
        return jsonify({"error": "invalid trade_id"}), 400
    try:
        matched = []
        with open(LOG_FILE) as f:
            for line in f:
                if trade_id in line:
                    level = "INFO"
                    if "[ERROR]" in line or "[CRIT]" in line:
                        level = "ERROR"
                    elif "[WARN]" in line:
                        level = "WARN"
                    matched.append({"line": line.rstrip(), "level": level})
        return jsonify({"trade_id": trade_id, "lines": matched, "count": len(matched)})
    except Exception as e:
        return jsonify({"error": str(e), "lines": []}), 500

@app.route("/api/token/<sym>")
def api_token_detail(sym):
    """
    Full history for one token — buys, sells, DCAs, blocks, skips.
    Pulls structured events from journal + matching lines from trades.log.
    """
    sym = sym.upper()
    # ── Journal events for this symbol ───────────────────────────────────────
    journal_events = []
    try:
        with open(JOURNAL_FILE) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if obj.get("sym") == sym or obj.get("symbol") == sym:
                    journal_events.append(obj)
    except Exception:
        pass

    # ── Log lines mentioning this symbol ─────────────────────────────────────
    log_lines = []
    try:
        with open(LOG_FILE) as f:
            for line in f:
                # Match " SYM " or "SYM:" or "BUY SYM" etc — avoid false hits
                if f" {sym} " in line or f" {sym}@" in line or f"/{sym}" in line \
                        or f" {sym}:" in line or f"DCA#{sym}" in line \
                        or f"BOUGHT {sym}" in line or f"SOLD {sym}" in line \
                        or f"SELL {sym}" in line or f"BUY {sym}" in line \
                        or f"⛔ {sym}" in line or f"↩️  {sym}" in line \
                        or f"➕ {sym}" in line or f"✅ BOUGHT {sym}" in line \
                        or f"✅ SOLD {sym}" in line:
                    level = "INFO"
                    if "[ERROR]" in line or "[CRIT]" in line:
                        level = "ERROR"
                    elif "[WARN]" in line:
                        level = "WARN"
                    elif "blocked" in line.lower() or "⛔" in line or "↩️" in line:
                        level = "BLOCK"
                    elif "BOUGHT" in line or "➕" in line:
                        level = "BUY"
                    elif "SOLD" in line:
                        level = "SELL"
                    log_lines.append({"line": line.rstrip(), "level": level})
    except Exception:
        pass

    # ── Current position from state ───────────────────────────────────────────
    state   = _read_json(STATE_FILE)
    positions = state.get("positions", {})
    position  = positions.get(sym)

    return jsonify({
        "sym":      sym,
        "position": position,
        "journal":  journal_events,
        "logs":     log_lines[-500:],   # last 500 matching lines
        "log_count": len(log_lines),
    })


@app.route("/api/account")
def api_account():
    """Return full account summary: balance, all-time P&L, losses, fees."""
    state = _read_json(STATE_FILE)
    # Compute open positions value from token states
    open_val = 0.0
    positions_detail = []
    for sym, t in (state.get("tokens") or {}).items():
        if t.get("holding"):
            price = float(t.get("price", 0))
            qty   = float(t.get("qty", 0))
            bp    = float(t.get("buy_price", 0))
            val   = price * qty
            cost  = bp * qty
            pnl   = val - cost
            open_val += val
            positions_detail.append({
                "sym": sym, "price": price, "qty": qty,
                "buy_price": bp, "value": round(val, 4),
                "cost": round(cost, 4), "unrealized_pnl": round(pnl, 4),
            })
    usd_bal     = float(state.get("usd_balance", 0))
    total_value = usd_bal + open_val
    return jsonify({
        "usd_balance":    round(usd_bal, 2),
        "open_positions_value": round(open_val, 2),
        "total_account_value":  round(total_value, 2),
        "capital":        state.get("capital", 0),
        "daily_profit":   state.get("daily_profit", 0),
        "monthly_profit": state.get("monthly_profit", 0),
        "all_time_wins":  state.get("all_time", 0),
        "all_time_losses":state.get("all_time_losses", 0),
        "all_time_net":   state.get("all_time_net", 0),
        "fees_paid":      state.get("fees_paid", 0),
        "open_positions": positions_detail,
    })

@app.route("/api/actions")
def api_actions():
    """Return last N decision records from ml_training_data.jsonl."""
    limit = int(request.args.get("limit", 200))
    records = []
    try:
        with open(ML_DATA_FILE) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    records.append(json.loads(line))
                except Exception:
                    pass
    except FileNotFoundError:
        pass
    return jsonify({"actions": records[-limit:], "total": len(records)})

@app.route("/api/ml_summary")
def api_ml_summary():
    """
    Per-token ML decision quality summary.
    Queries ml_decisions.db for buy/sell/skip/hold quality counts per symbol.
    Also flags records older than 6hrs with no quality label (labeler failure).
    """
    import sqlite3 as _sqlite3
    db_path = os.path.join(_BOT_DIR, "datastore", "BINANCE.US", "training", "ml_decisions.db")
    SIX_HRS_AGO = (datetime.now() - timedelta(hours=6)).isoformat()

    result = {}  # {sym: {buys:{}, sells:{}, skips:{}, holds:{}, missing:0}}

    def _ensure(sym):
        if sym not in result:
            result[sym] = {
                "buys":  {"great":0,"good":0,"flat":0,"loss":0,"slow":0,"unlabeled":0},
                "sells": {"great":0,"correct":0,"early":0,"neutral":0,"unlabeled":0},
                "skips": {"missed":0,"correct":0,"neutral":0,"unlabeled":0},
                "holds": {"correct":0,"wrong":0,"neutral":0,"unlabeled":0},
                "missing": 0,
            }

    try:
        conn = _sqlite3.connect(db_path)
        conn.row_factory = _sqlite3.Row

        # BUY decisions — use actual_quality if available, else buy_quality
        for row in conn.execute("SELECT symbol, ts, actual_quality, buy_quality FROM buy_decisions"):
            sym = row["symbol"]
            _ensure(sym)
            q = row["actual_quality"] or row["buy_quality"]
            if q and q in result[sym]["buys"]:
                result[sym]["buys"][q] += 1
            elif q:
                result[sym]["buys"]["unlabeled"] += 1
            else:
                result[sym]["buys"]["unlabeled"] += 1
                if (row["ts"] or "") < SIX_HRS_AGO:
                    result[sym]["missing"] += 1

        # SELL decisions
        for row in conn.execute("SELECT symbol, ts, sell_quality FROM sell_decisions"):
            sym = row["symbol"]
            _ensure(sym)
            q = row["sell_quality"]
            if q and q in result[sym]["sells"]:
                result[sym]["sells"][q] += 1
            elif q:
                result[sym]["sells"]["unlabeled"] += 1
            else:
                result[sym]["sells"]["unlabeled"] += 1
                if (row["ts"] or "") < SIX_HRS_AGO:
                    result[sym]["missing"] += 1

        # SKIP decisions
        for row in conn.execute("SELECT symbol, ts, market_verdict FROM skip_decisions"):
            sym = row["symbol"]
            _ensure(sym)
            q = row["market_verdict"]
            if q and q in result[sym]["skips"]:
                result[sym]["skips"][q] += 1
            else:
                result[sym]["skips"]["unlabeled"] += 1
                if (row["ts"] or "") < SIX_HRS_AGO:
                    result[sym]["missing"] += 1

        # HOLD decisions
        for row in conn.execute("SELECT symbol, ts, hold_quality FROM hold_decisions"):
            sym = row["symbol"]
            _ensure(sym)
            q = row["hold_quality"]
            if q and q in result[sym]["holds"]:
                result[sym]["holds"][q] += 1
            else:
                result[sym]["holds"]["unlabeled"] += 1
                if (row["ts"] or "") < SIX_HRS_AGO:
                    result[sym]["missing"] += 1

        conn.close()
    except Exception as e:
        return jsonify({"error": str(e), "tokens": {}})

    # Sort by total activity descending
    tokens_sorted = sorted(result.items(),
        key=lambda kv: sum(kv[1]["buys"].values()) + sum(kv[1]["sells"].values()), reverse=True)
    return jsonify({"tokens": dict(tokens_sorted)})


@app.route("/api/ml_detail")
def api_ml_detail():
    """
    Per-token drilldown — individual records for a symbol and table.
    ?sym=ADA&table=buy&limit=50
    """
    import sqlite3 as _sqlite3
    sym   = request.args.get("sym", "").upper()
    table = request.args.get("table", "buy").lower()
    limit = min(int(request.args.get("limit", 100)), 500)
    if not sym or table not in ("buy", "sell", "skip", "hold"):
        return jsonify({"error": "invalid params"}), 400

    db_path = os.path.join(_BOT_DIR, "datastore", "BINANCE.US", "training", "ml_decisions.db")
    TABLE_MAP = {
        "buy":  ("buy_decisions",  "actual_quality, buy_quality, actual_net_usd, actual_hold_hours, actual_exit_reason, price, ts, log_id, trade_id"),
        "sell": ("sell_decisions", "sell_quality, net_usd, hold_hours, exit_reason, sell_price as price, ts, log_id, trade_id"),
        "skip": ("skip_decisions", "market_verdict, bot_caught_it, price, ts, log_id"),
        "hold": ("hold_decisions", "hold_quality, pct_from_buy, hold_hours, hold_price as price, ts, log_id, trade_id"),
    }
    tbl, cols = TABLE_MAP[table]
    SIX_HRS_AGO = (datetime.now() - timedelta(hours=6)).isoformat()

    try:
        conn = _sqlite3.connect(db_path)
        conn.row_factory = _sqlite3.Row
        rows = conn.execute(
            f"SELECT {cols} FROM {tbl} WHERE symbol=? ORDER BY ts DESC LIMIT ?",
            (sym, limit)).fetchall()
        conn.close()
        records = []
        for r in rows:
            d = dict(r)
            # Flag missing labels
            q = d.get("actual_quality") or d.get("buy_quality") or d.get("sell_quality") or d.get("market_verdict") or d.get("hold_quality")
            d["_labeled"] = bool(q)
            d["_missing"] = not q and (d.get("ts","") < SIX_HRS_AGO)
            records.append(d)
        return jsonify({"symbol": sym, "table": table, "records": records})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/action/<log_id>")
def api_action_detail(log_id):
    """Return a single decision record + related log lines."""
    record = None
    try:
        with open(ML_DATA_FILE) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                    if r.get("log_id") == log_id:
                        record = r
                        break
                except Exception:
                    pass
    except FileNotFoundError:
        pass
    log_lines = []
    if record:
        try:
            with open(LOG_FILE) as f:
                for line in f:
                    if log_id in line:
                        log_lines.append(line.rstrip())
        except Exception:
            pass
    return jsonify({"record": record, "log_lines": log_lines})

_ACTION_PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>Decision Flow</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{background:#0d0f1a;color:#c8ccdf;font-family:'Segoe UI',system-ui,sans-serif;font-size:13px;min-height:100vh}
h1{font-size:16px;font-weight:600;color:#fff}
h2{font-size:12px;font-weight:600;color:#8888aa;letter-spacing:.06em;margin-bottom:8px;text-transform:uppercase}
a{color:#4da6ff;text-decoration:none}
a:hover{text-decoration:underline}
#header{background:#13152a;border-bottom:1px solid #23273f;padding:10px 20px;display:flex;align-items:center;gap:12px;flex-wrap:wrap}
.badge{background:#1e2130;border:1px solid #23273f;border-radius:4px;padding:2px 8px;font-size:11px;color:#8888aa}
#layout{display:flex;gap:0;height:calc(100vh - 46px)}
#left-col{flex:0 0 55%;overflow-y:auto;padding:16px;border-right:1px solid #23273f}
#right-col{flex:1;overflow-y:auto;padding:16px;display:flex;flex-direction:column;gap:12px}
.card{background:#13152a;border:1px solid #23273f;border-radius:6px;padding:12px}

/* Gate table */
.gate-table{width:100%;border-collapse:collapse}
.gate-table th{font-size:10px;color:#555877;font-weight:600;text-transform:uppercase;letter-spacing:.06em;padding:4px 6px;border-bottom:1px solid #1a1c2e;text-align:left}
.gate-table td{padding:3px 6px;font-size:11px;border-bottom:1px solid #13152a;vertical-align:middle;white-space:nowrap}
.gate-table tr:hover td{background:#161828}
.g-num{color:#444666;width:22px;font-family:monospace}
.g-icon{width:22px;text-align:center}
.g-name{color:#c8ccdf;font-weight:500;min-width:160px}
.g-val{color:#8888aa;font-family:monospace;font-size:10.5px;max-width:300px;overflow:hidden;text-overflow:ellipsis}
.g-badge{width:64px;text-align:right}
.badge-pass{color:#22c55e;font-weight:700;font-size:10px}
.badge-block{color:#ef4444;font-weight:700;font-size:10px}
.badge-skip{color:#444666;font-size:10px}
.badge-info{color:#a855f7;font-size:10px}
.badge-sell{color:#4da6ff;font-weight:700;font-size:10px}
.badge-buy{color:#22c55e;font-weight:700;font-size:10px}
.badge-hold{color:#f59e0b;font-weight:700;font-size:10px}
.g-terminal td{background:#0f1220}
.g-terminal .g-name{color:#fff;font-weight:600}

/* Model section */
.feat-table{width:100%;border-collapse:collapse;margin-top:4px}
.feat-table td{padding:2px 6px;font-size:10.5px;font-family:monospace;border-bottom:1px solid #12141f}
.feat-table td:first-child{color:#8888aa;width:40%}
.feat-table td:last-child{color:#c8ccdf}

/* Indicator KV */
.kv{display:grid;grid-template-columns:130px 1fr;gap:1px 8px}
.kv-k{color:#666888;font-size:10.5px;padding:2px 0}
.kv-v{color:#c8ccdf;font-size:10.5px;padding:2px 0;font-family:monospace}
.kv-v.pos{color:#22c55e}.kv-v.neg{color:#ef4444}.kv-v.hi{color:#f59e0b}

/* Log lines */
.log-line{font-family:monospace;font-size:10.5px;padding:2px 0;border-bottom:1px solid #12141f;white-space:pre-wrap;word-break:break-all}
.log-INFO{color:#666888}.log-WARN{color:#f59e0b}.log-ERROR{color:#ef4444}
.log-ACTION{color:#c084fc;font-weight:600}
</style>
</head>
<body>
<div id="header">
  <a href="/" style="color:#8888aa;font-size:18px">←</a>
  <h1>🔍 Decision Flow</h1>
  <span class="badge" id="hdr-id">—</span>
  <span class="badge" id="hdr-ts">—</span>
  <span class="badge" id="hdr-sym">—</span>
  <span class="badge" id="hdr-price">—</span>
  <span class="badge" id="hdr-dec" style="font-weight:700">—</span>
</div>
<div id="layout">
  <div id="left-col">
    <div class="card" style="margin-bottom:12px">
      <h2>Gate Analysis</h2>
      <div id="gate-content"><div style="color:#8888aa;padding:8px">Loading…</div></div>
    </div>
    <div class="card" id="model-card" style="display:none">
      <h2>🧠 Model Input / Output</h2>
      <div id="model-content"></div>
    </div>
  </div>
  <div id="right-col">
    <div class="card">
      <h2>📊 Indicators at Decision Time</h2>
      <div id="indicators" class="kv"></div>
    </div>
    <div class="card" style="flex:1">
      <h2>📋 Log Lines</h2>
      <div id="log-lines"></div>
    </div>
  </div>
</div>

<script>
const logId = location.pathname.split('/').pop();

async function load() {
  document.getElementById('hdr-id').textContent = logId;
  let data;
  try {
    const resp = await fetch('/api/action/' + logId);
    data = await resp.json();
  } catch(e) {
    document.getElementById('gate-content').innerHTML =
      '<div style="color:#ef4444;padding:8px">Failed to load: ' + e + '</div>';
    return;
  }
  if (!data.record) {
    document.getElementById('gate-content').innerHTML =
      '<div style="color:#ef4444;padding:8px">Record not found: ' + logId + '</div>';
    return;
  }
  const r = data.record;
  const ind = r.indicators || {};
  document.getElementById('hdr-ts').textContent    = r.ts || '—';
  document.getElementById('hdr-sym').textContent   = r.symbol || '—';
  document.getElementById('hdr-price').textContent = r.price ? '$' + Number(r.price).toFixed(6) : '—';
  const decEl = document.getElementById('hdr-dec');
  decEl.textContent = r.decision || '—';
  const decColors = {BUY:'#22c55e', SELL:'#4da6ff', HOLD:'#f59e0b', SKIP:'#ef4444'};
  decEl.style.color = decColors[r.decision] || '#8888aa';

  renderGates(r, ind);
  renderModel(r, ind);
  renderIndicators(r, ind);
  renderLogs(data.log_lines || []);
}

// ── Helpers ──────────────────────────────────────────────────────────────────
const n1 = v => v != null ? Number(v).toFixed(1) : '—';
const n2 = v => v != null ? Number(v).toFixed(2) : '—';
const n4 = v => v != null ? Number(v).toFixed(4) : '—';
function gatRow(num, icon, name, val, badge, terminal=false) {
  const badgeCls = {
    'PASS':'badge-pass','BLOCK':'badge-block','SKIP':'badge-skip','INFO':'badge-info',
    'BUY':'badge-buy','SELL':'badge-sell','HOLD':'badge-hold'
  }[badge] || 'badge-skip';
  const trClass = terminal ? ' g-terminal' : '';
  return `<tr class="${trClass}">
    <td class="g-num">${num}</td>
    <td class="g-icon">${icon}</td>
    <td class="g-name">${name}</td>
    <td class="g-val">${val}</td>
    <td class="g-badge"><span class="${badgeCls}">${badge}</span></td>
  </tr>`;
}

// ── BUY gate table ────────────────────────────────────────────────────────────
function buildBuyGates(r, ind, reason, rl) {
  const rows = [];
  // Classify terminal gate from reason prefix
  let term = null;
  if (rl.startsWith('knife'))             term = 'knife';
  else if (rl.includes('micro_block'))     term = 'micro';
  else if (rl.includes('sig_block'))       term = 'sigblock';
  else if (rl.includes('ml_block'))        term = 'mlblock';
  else if (rl.includes('ml_semi_block'))   term = 'mlsemiblock';
  else if (rl.includes('ml_semi:'))        term = 'mlsemi';
  else if (rl.includes('ml=buy'))          term = 'mlbuy';
  else if (rl.includes('signal_only'))     term = 'sigonly';

  const rsi = ind.rsi ?? r.rsi;
  const mkt = ind.mkt ?? r.market;
  const btcRsi = ind.btc_rsi;
  const lenP = ind.len_prices;
  const isDca = ind.is_dca;
  const isKnife = ind.is_knife;
  const obI = ind.ob_imbalance;
  const flow = ind.flow_ratio;
  const cx = ind.cx_signal;
  const mlVote = ind.ml_vote;
  const mlAcc = ind.ml_accuracy;
  const mlTrusted = ind.ml_trusted;
  const mlSemi = ind.ml_semi;
  const mlIgnored = ind.ml_ignored;
  const sigScore = ind.sig_score;
  const fg = ind.fg_val;

  // ── 19 BUY gates ──────────────────────────────────────────────────────────
  // Gates 1–10 always PASS if we got a log record (early exits don't log)
  rows.push(gatRow(1,'✅','Analysis-only check',
    `${r.symbol} — not BTC/ETH`, 'PASS'));

  rows.push(gatRow(2,'✅','Max open trades',
    isDca ? 'DCA: adding to position' : 'positions < MAX_OPEN_TRADES', 'PASS'));

  rows.push(gatRow(3,'✅','BTC crash check',
    `btc_crashing=False (mkt=${mkt||'—'})`, 'PASS'));

  rows.push(gatRow(4,'✅','Stale prices',
    '_stale_prices=False', 'PASS'));

  rows.push(gatRow(5,'✅','Price history',
    lenP != null ? `bars=${lenP} ≥ 30` : '≥ 30 bars confirmed', 'PASS'));

  rows.push(gatRow(6,'✅','RSI sanity',
    `RSI=${n1(rsi)} (need 5–99)`, 'PASS'));

  rows.push(gatRow(7,'✅','Market crash gate',
    `mkt=${mkt||'—'} ≠ crash`, 'PASS'));

  rows.push(gatRow(8,'✅','Stop-loss cooldown',
    'no active cooldown', 'PASS'));

  rows.push(gatRow(9,'✅','BTC overbought (RSI>78)',
    btcRsi != null ? `btc_rsi=${n1(btcRsi)} ≤ 78` : 'btc_rsi ≤ 78', 'PASS'));

  // Gate 10 — Falling knife
  const knifeIcon = (term==='knife') ? '🚫' : (isKnife ? '⚠️' : '✅');
  const knifeBadge = (term==='knife') ? 'BLOCK' : (isKnife ? 'INFO' : 'PASS');
  const knifeVal = (term==='knife')
    ? (ind.knife_reason || reason)
    : isKnife
      ? `knife detected but RSI=${n1(rsi)}<20 + BTC=${mkt} → oversold bypass`
      : `is_knife=False`;
  rows.push(gatRow(10, knifeIcon, 'Falling knife check', knifeVal, knifeBadge, term==='knife'));
  if (term === 'knife') return rows;

  // Gate 11 — DCA
  const dcaIcon = isDca ? '✅' : '⏭️';
  rows.push(gatRow(11, dcaIcon, 'DCA gate',
    isDca ? 'DCA check ran (_should_dca)' : 'not holding → DCA gate skipped',
    isDca ? 'PASS' : 'SKIP'));

  // Gate 12 — Order book / microstructure (OB + flow + cross-exchange)
  const microIcon = (term==='micro') ? '🚫' : '✅';
  const microBadge = (term==='micro') ? 'BLOCK' : 'PASS';
  const microVal = obI != null
    ? `ob=${n2(obI)} flow=${n2(flow)} cx=${cx||'—'}`
      + (term !== 'micro'
          ? ((obI >= 0.40 || flow >= 0.40) ? ' (not all bearish → allowed)' : '')
          : ' (all bearish → BLOCKED)')
    : (term === 'micro' ? reason : 'ob/flow checked — OK');
  rows.push(gatRow(12, microIcon, 'Microstructure (ob+flow+cx)', microVal, microBadge, term==='micro'));
  if (term === 'micro') return rows;

  // Gate 13 — ML accuracy tier
  let mlTierIcon='⚠️', mlTierBadge='INFO', mlTierVal='';
  if (mlIgnored || mlAcc == null) {
    mlTierIcon='⚠️'; mlTierBadge='INFO';
    mlTierVal = `acc=${mlAcc!=null?Math.round(mlAcc*100)+'%':'n/a'} < 55% → ML ignored, signal-only path`;
  } else if (mlSemi) {
    mlTierIcon='⚠️'; mlTierBadge='INFO';
    mlTierVal = `acc=${Math.round(mlAcc*100)}% (55–65%) → semi-trusted (half-size)`;
  } else {
    mlTierIcon='✅'; mlTierBadge='PASS';
    mlTierVal = `acc=${Math.round(mlAcc*100)}% ≥ 65% → ML trusted (full veto)`;
  }
  rows.push(gatRow(13, mlTierIcon, 'ML accuracy tier', mlTierVal, mlTierBadge));

  if (mlIgnored) {
    // Signal-only path — gates 14-17 skipped
    rows.push(gatRow(14,'⏭️','ML vote (BUY gate)',      'ML ignored → skipped', 'SKIP'));
    rows.push(gatRow(15,'⏭️','Microstructure override', 'ML ignored → skipped', 'SKIP'));
    rows.push(gatRow(16,'⏭️','score_buy ≥ 50',          'ML ignored → skipped', 'SKIP'));
    rows.push(gatRow(17,'⏭️','ML semi-trusted size cut', 'ML ignored → skipped', 'SKIP'));

    // Gate 18 — Signal-only BUY
    const emaV = ind.ema_cross_val ?? r.ema_cross;
    const sigOnlyVal = `RSI=${n1(rsi)} ema=${emaV||'—'} ob=${n2(obI)} cx=${cx||'—'} mkt=${mkt||'—'}`;
    rows.push(gatRow(18,'✅','Signal-only path', sigOnlyVal, 'BUY', true));
    return rows;
  }

  // ML-active path
  // Gate 14 — ML vote
  const mlBlocked = ['mlblock','mlsemiblock'].includes(term);
  const mlVoteIcon = mlBlocked ? '🚫' : '✅';
  const mlVoteBadge = mlBlocked ? 'BLOCK' : 'PASS';
  const mlVoteVal = `ml_vote=${mlVote||'—'} acc=${mlAcc!=null?Math.round(mlAcc*100)+'%':'—'} ` +
    (mlBlocked ? `(${mlTrusted?'trusted veto':'semi+HOLD/SELL → block'})` : '→ BUY approved');
  rows.push(gatRow(14, mlVoteIcon, 'ML model vote (BUY?)', mlVoteVal, mlVoteBadge, mlBlocked));
  if (mlBlocked) return rows;

  // Gate 15 — Microstructure soft-block (only relevant in ML-BUY path)
  rows.push(gatRow(15,'✅','Microstructure soft-block',
    `ob=${n2(obI)} flow=${n2(flow)} cx=${cx||'—'} — not all bearish`, 'PASS'));

  // Gate 16 — score_buy ≥ 50
  const sigIcon = (term==='sigblock') ? '🚫' : '✅';
  const sigBadge = (term==='sigblock') ? 'BLOCK' : 'PASS';
  const sigVal = sigScore != null
    ? `score_buy=${sigScore}` + (sigScore < 50 ? ' < 50 → BLOCKED' : ' ≥ 50 → OK')
    : 'score_buy checked';
  const sigDetail = fg != null ? ` mkt=${mkt||'—'} F&G=${fg}` : '';
  rows.push(gatRow(16, sigIcon, 'Signal engine: score_buy ≥ 50', sigVal+sigDetail, sigBadge, term==='sigblock'));
  if (term === 'sigblock') return rows;

  // Gate 17 — Semi-trusted size cut
  if (mlSemi && term === 'mlsemi') {
    const reduced = ind.reduced_size;
    rows.push(gatRow(17,'✅','ML semi-trusted: half-size',
      `size=${reduced!=null?'$'+reduced.toFixed(2):'reduced'} (semi acc=${mlAcc!=null?Math.round(mlAcc*100)+'%':'—'})`,
      'BUY', true));
  } else if (mlSemi && term === 'mlsemiblock') {
    rows.push(gatRow(17,'🚫','ML semi-trusted: size below min',
      `reduced size below exchange minimum → BLOCK`, 'BLOCK', true));
  } else {
    rows.push(gatRow(17,'⏭️','ML semi-trusted size cut',
      'full trust — no size reduction', 'SKIP'));
  }

  // Gate 18 — ML BUY confirmed
  if (['mlbuy','mlsemi'].includes(term)) {
    rows.push(gatRow(18,'✅','ML BUY confirmed', reason, 'BUY', true));
  }
  return rows;
}

// ── SELL gate table ───────────────────────────────────────────────────────────
function buildSellGates(r, ind, reason, rl) {
  const rows = [];
  let term = null;
  if (rl.includes('crash_stoploss'))         term = 'crashstop';
  else if (rl.includes('time_force'))         term = 'timeforce';
  else if (rl.includes('trailing_stop'))      term = 'trailstop';
  else if (rl.includes('daily_target'))       term = 'daily';
  else if (rl.includes('btc_crash_emergency')) term = 'btcemergency';
  else if (rl.includes('hm_exit'))            term = 'hmexit';
  else if (rl.includes('hm_hold'))            term = 'hmhold';
  else if (rl.includes('sig_hold_exit'))      term = 'sigholdexit';
  else if (rl.includes('trail_override'))     term = 'trailoverride';
  else if (rl.includes('btc_bear') || rl.includes('btc_crash_early')) term = 'bearearly';
  else if (rl.includes('bear_early'))         term = 'bearearly';
  else if (rl.includes('momentum_hold_target_hit')) term = 'momhit';
  else if (rl.includes('momentum_hold_expired'))    term = 'momexpired';
  else if (rl.includes('momentum_hold waiting'))    term = 'momwait';
  else if (rl.includes('momentum_hold_start'))      term = 'momstart';
  else if (rl.includes('bull_hold'))          term = 'bullhold';
  else if (rl.includes('rules'))              term = 'rules';
  else if (rl.includes('ml_sell'))            term = 'mlsell';

  const gainPct = ind.gain_pct ?? null;
  const gainStr = gainPct != null ? (gainPct>=0?'+':'')+gainPct.toFixed(3)+'%' : '—';
  const rsi = ind.rsi ?? r.rsi;
  const mkt = ind.mkt ?? r.market;
  const buyP = ind.buy_price;
  const heldH = ind.hours_held;
  const limitH = ind.limit_h;
  const holdScore = ind.hold_score;
  const hmProb = ind.hm_prob;
  const effTarget = ind.eff_target;
  const fg = ind.fg;

  // ── 23 SELL gates ─────────────────────────────────────────────────────────
  rows.push(gatRow(1,'✅','Analysis-only check', `${r.symbol} — not analysis-only`, 'PASS'));
  rows.push(gatRow(2,'✅','Position exists', `holding ${r.symbol}`, 'PASS'));
  rows.push(gatRow(3,'✅','Buy price valid', buyP != null ? `buy_price=$${buyP}` : 'buy_price > 0', 'PASS'));
  rows.push(gatRow(4,'✅','Gain calculated', `gain=${gainStr} buy_price=${buyP!=null?'$'+buyP:'—'}`, 'PASS'));

  // Gate 5 — Crash stop-loss
  const crashIcon = (term==='crashstop') ? '💰' : '⏭️';
  const crashBadge = (term==='crashstop') ? 'SELL' : 'SKIP';
  const crashVal = (term==='crashstop')
    ? reason
    : gainPct != null ? `gain=${gainStr} ≥ 0 — no crash stop` : 'gain > 0 — no crash stop';
  rows.push(gatRow(5, crashIcon, 'Crash stop-loss (gain<0 + buffer)', crashVal, crashBadge, term==='crashstop'));
  if (term === 'crashstop') return rows;

  rows.push(gatRow(6,'✅','No-loss guard',
    `price > buy_price (gain=${gainStr})`, 'PASS'));

  // Gate 7 — Fee guard
  const feeBlocked = gainPct != null && gainPct <= 0.2 && term && term !== 'crashstop';
  const feeIcon = feeBlocked ? '🚫' : '✅';
  rows.push(gatRow(7, feeIcon, 'Fee guard: gain > 0.20%',
    gainPct != null ? `gain=${gainStr} — ${gainPct > 0.2 ? 'above fee floor ✓' : 'at/below fee floor 0.20%'}` : 'gain > 0.20% confirmed',
    feeBlocked ? 'BLOCK' : 'PASS'));

  // Gate 8 — Time force sell
  const timeIcon = (term==='timeforce') ? '⏰' : '⏭️';
  const timeBadge = (term==='timeforce') ? 'SELL' : 'SKIP';
  const timeVal = (term==='timeforce')
    ? reason
    : (heldH != null && limitH != null)
      ? `held=${heldH}h < limit=${limitH}h — not forced`
      : 'within hold limit';
  rows.push(gatRow(8, timeIcon, 'Time force sell', timeVal, timeBadge, term==='timeforce'));
  if (term === 'timeforce') return rows;

  // Gate 9 — score_hold gate
  const shIcon = (holdScore != null && holdScore < 45) ? (term==='sigholdexit'?'📉':'⚠️') : '✅';
  const shBadge = (term==='sigholdexit') ? 'SELL'
    : (holdScore != null && holdScore < 45) ? 'INFO'
    : (holdScore != null) ? 'PASS' : 'SKIP';
  const shVal = holdScore != null
    ? `score_hold=${holdScore}` + (holdScore < 45 ? ' < 45 (bearish)' : ' ≥ 45 (healthy)')
    : 'not computed (gain≤0 or <30 bars)';
  rows.push(gatRow(9, shIcon, 'Signal engine: score_hold', shVal, shBadge, term==='sigholdexit'));
  if (term === 'sigholdexit') return rows;

  // Gate 10 — hold_model probability
  const hmIcon = (['hmexit','hmhold'].includes(term)) ? (term==='hmexit'?'🤖':'🤖') : (hmProb != null ? '✅' : '⏭️');
  const hmBadge = (term==='hmexit') ? 'SELL' : (term==='hmhold') ? 'HOLD' : (hmProb != null ? 'PASS' : 'SKIP');
  const hmVal = hmProb != null
    ? `prob=${n2(hmProb)} ` + (hmProb < 0.40 ? '< 0.40 → EXIT' : '≥ 0.40 → HOLD (trail only)')
    : 'no model yet (hm_prob=None)';
  rows.push(gatRow(10, hmIcon, 'Hold model: prob ≥ 0.40?', hmVal, hmBadge, ['hmexit','hmhold'].includes(term)));
  if (['hmexit','hmhold'].includes(term)) return rows;

  // Gate 11 — sig_hold_exit (only when no model)
  const sigHoldIcon = (holdScore != null && holdScore < 45) ? '⚠️' : '⏭️';
  rows.push(gatRow(11, sigHoldIcon, 'sig_hold_exit (no-model fallback)',
    holdScore != null
      ? `score_hold=${holdScore} — ${holdScore >= 45 ? 'healthy → trail, no early exit' : 'bearish, but gain < target → waiting'}`
      : 'hold model ran → this gate skipped',
    holdScore != null && holdScore >= 45 ? 'SKIP' : holdScore != null ? 'INFO' : 'SKIP'));

  // Gate 12 — Daily target
  const dailyIcon = (term==='daily') ? '🎯' : '⏭️';
  const dailyBadge = (term==='daily') ? 'SELL' : 'SKIP';
  const dailyVal = (term==='daily') ? reason
    : (ind.daily_profit != null ? `daily=$${ind.daily_profit} < target=$${ind.daily_target||'?'}` : 'daily target not yet hit');
  rows.push(gatRow(12, dailyIcon, 'Daily target hit', dailyVal, dailyBadge, term==='daily'));
  if (term === 'daily') return rows;

  // Gate 13 — BTC crash emergency
  const btcEmIcon = (term==='btcemergency') ? '🚨' : '⏭️';
  const btcEmBadge = (term==='btcemergency') ? 'SELL' : 'SKIP';
  const btcEmVal = (term==='btcemergency') ? reason : 'btc_crashing()=False — skipped';
  rows.push(gatRow(13, btcEmIcon, 'BTC crash emergency exit', btcEmVal, btcEmBadge, term==='btcemergency'));
  if (term === 'btcemergency') return rows;

  // Gate 14 — Trailing stop
  const trailIcon = (term==='trailstop') ? '📉' : '⏭️';
  const trailBadge = (term==='trailstop') ? 'SELL' : 'SKIP';
  let trailVal = 'peak < buy*1.01 — trailing stop not active yet';
  if (term === 'trailstop') {
    trailVal = reason;
  } else if (ind.peak_price != null) {
    const pg = ind.peak_gain;
    trailVal = `peak=${ind.peak_price} peak_gain=${pg!=null?'+'+n1(pg)+'%':'—'} — price above stop`;
  }
  rows.push(gatRow(14, trailIcon, 'Trailing stop', trailVal, trailBadge, term==='trailstop'));
  if (term === 'trailstop') return rows;

  // Gate 15 — BTC bear early exit
  const bearIcon = (term==='bearearly') ? '🐻' : '⏭️';
  const bearBadge = (term==='bearearly') ? 'SELL' : 'SKIP';
  const bearVal = (term==='bearearly') ? reason
    : `mkt=${mkt||'—'} — not bear/crash or gain < 0.5%`;
  rows.push(gatRow(15, bearIcon, 'BTC bear early exit', bearVal, bearBadge, term==='bearearly'));
  if (term === 'bearearly') return rows;

  // Gate 16 — Momentum hold
  const momActive = ['momhit','momexpired','momwait','momstart'].includes(term);
  const momSell = ['momhit','momexpired'].includes(term);
  const momHold = ['momwait','momstart'].includes(term);
  const momIcon = momSell ? '🚀' : momHold ? '⏳' : '⏭️';
  const momBadge = momSell ? 'SELL' : momHold ? 'HOLD' : 'SKIP';
  const momVal = momActive ? reason : 'no momentum hold active';
  rows.push(gatRow(16, momIcon, 'Momentum hold (BTC/ETH surge)', momVal, momBadge, momActive));
  if (momActive) return rows;

  // Gate 17 — Bull hold override
  const bullIcon = (term==='bullhold') ? '⏳' : '⏭️';
  const bullBadge = (term==='bullhold') ? 'HOLD' : 'SKIP';
  const bullVal = (term==='bullhold') ? reason : `mkt=${mkt||'—'} — no bull override`;
  rows.push(gatRow(17, bullIcon, 'Bull hold override', bullVal, bullBadge, term==='bullhold'));
  if (term === 'bullhold') return rows;

  // Gate 18 — Trail override (score_hold >= 45 suppresses rule signal)
  const toIcon = (term==='trailoverride') ? '⏳' : '⏭️';
  const toBadge = (term==='trailoverride') ? 'HOLD' : 'SKIP';
  const toVal = (term==='trailoverride')
    ? `hold_score=${holdScore} ≥ 45 → rule signal suppressed, trailing stop active`
    : holdScore != null ? `hold_score=${holdScore} — rule signal not suppressed` : 'no trail override';
  rows.push(gatRow(18, toIcon, 'Trail override (score≥45)', toVal, toBadge, term==='trailoverride'));
  if (term === 'trailoverride') return rows;

  // Gate 19 — Rule signal (RSI + sell_pct)
  const ruleIcon = (term==='rules') ? '📐' : '⏭️';
  const ruleBadge = (term==='rules') ? 'SELL' : 'SKIP';
  const ruleVal = (term==='rules')
    ? `RSI=${n1(rsi)} gain=${gainStr} → ${ind.rule_reason || reason}`
    : `RSI=${n1(rsi)} gain=${gainStr} — rule threshold not met`;
  rows.push(gatRow(19, ruleIcon, 'Rule signal (RSI + sell_pct target)', ruleVal, ruleBadge, term==='rules'));
  if (term === 'rules') return rows;

  // Gate 20 — ML sell
  const mlsIcon = (term==='mlsell') ? '🧠' : '⏭️';
  const mlsBadge = (term==='mlsell') ? 'SELL' : 'SKIP';
  const mlsVal = (term==='mlsell')
    ? `ml_vote=SELL RSI=${n1(rsi)} gain=${gainStr}`
    : `ml_vote=${ind.ml_vote||'n/a'} — not SELL`;
  rows.push(gatRow(20, mlsIcon, 'ML vote SELL', mlsVal, mlsBadge, term==='mlsell'));
  if (term === 'mlsell') return rows;

  // No exit
  rows.push(gatRow(21,'⏳','Result: HOLD', `All 20 gates passed — no exit triggered, continuing to hold`, 'HOLD', true));
  return rows;
}

function renderGates(r, ind) {
  const reason   = r.reason || '';
  const decision = r.decision || '';
  const rl       = reason.toLowerCase();

  const isBuy = ['BUY','SKIP'].includes(decision)
    || rl.includes('knife') || rl.includes('micro_block')
    || rl.includes('sig_block') || rl.includes('ml_block')
    || rl.includes('ml=buy') || rl.includes('signal_only')
    || rl.includes('ml_semi');

  const rows = isBuy ? buildBuyGates(r, ind, reason, rl)
                     : buildSellGates(r, ind, reason, rl);

  const mkt = ind.mkt ?? r.market ?? '—';
  const mktDot = mkt==='bull'?'🟢':mkt==='crash'?'🔴':mkt==='bear'?'🟠':'⚪';
  const gainStr = ind.gain_pct != null
    ? (ind.gain_pct>=0?'+':'')+ind.gain_pct.toFixed(3)+'%' : '—';
  const context = isBuy
    ? `${mktDot} mkt=${mkt} | RSI=${n1(ind.rsi ?? r.rsi)} | BTC_RSI=${n1(ind.btc_rsi)} | BTC_drop=${n2(r.btc_drop_pct)}%`
    : `${mktDot} mkt=${mkt} | gain=${gainStr} | RSI=${n1(ind.rsi ?? r.rsi)} | hold=${ind.hours_held!=null?ind.hours_held+'h':'—'} | score_hold=${ind.hold_score??'—'}`;

  document.getElementById('gate-content').innerHTML =
    `<div style="font-size:11px;color:#8888aa;margin-bottom:8px;font-family:monospace">${context}</div>
     <table class="gate-table">
       <thead><tr><th>#</th><th></th><th>Gate</th><th>Values</th><th>Status</th></tr></thead>
       <tbody>${rows.join('')}</tbody>
     </table>`;
}

// ── Model data panel ──────────────────────────────────────────────────────────
function renderModel(r, ind) {
  const card = document.getElementById('model-card');
  const content = document.getElementById('model-content');
  const feat = ind.hm_features;
  const hasBuyModel = ind.ml_vote != null;

  if (!feat && !hasBuyModel) { card.style.display = 'none'; return; }
  card.style.display = 'block';

  let html = '';
  if (hasBuyModel) {
    const mlAcc = ind.ml_accuracy;
    const mlVote = ind.ml_vote;
    const sigScore = ind.sig_score;
    html += `<div style="margin-bottom:10px">
      <div style="font-size:11px;color:#8888aa;margin-bottom:4px">BUY MODEL (market predictor)</div>
      <table class="feat-table">
        <tr><td>vote</td><td style="color:${mlVote==='BUY'?'#22c55e':mlVote==='SELL'?'#ef4444':'#f59e0b'}">${mlVote||'—'}</td></tr>
        <tr><td>accuracy</td><td>${mlAcc!=null?Math.round(mlAcc*100)+'%':'n/a'}</td></tr>
        <tr><td>tier</td><td>${ind.ml_ignored?'IGNORED (<55%)':ind.ml_semi?'SEMI (55–65%)':'TRUSTED (≥65%)'}</td></tr>
        ${sigScore!=null?`<tr><td>score_buy</td><td style="color:${sigScore>=50?'#22c55e':'#ef4444'}">${sigScore} ${sigScore>=50?'≥50 ✓':'<50 BLOCKED'}</td></tr>`:''}
        <tr><td>input features</td><td style="color:#666888">RSI, MACD, EMA, BB, Vol, BTC (see indicators panel)</td></tr>
      </table>
    </div>`;
  }

  if (feat && Object.keys(feat).length > 0) {
    html += `<div>
      <div style="font-size:11px;color:#8888aa;margin-bottom:4px">HOLD MODEL (exit predictor) — input features</div>
      <table class="feat-table">`;
    for (const [k, v] of Object.entries(feat)) {
      html += `<tr><td>${k}</td><td>${v!=null?v:'—'}</td></tr>`;
    }
    const hmProb = ind.hm_prob;
    html += `</table>
      <div style="margin-top:6px;font-size:11px">
        <span style="color:#8888aa">Model output: </span>
        <span style="color:${hmProb!=null&&hmProb<0.40?'#ef4444':'#22c55e'};font-weight:700;font-family:monospace">
          prob=${hmProb!=null?hmProb.toFixed(3):'—'} → ${hmProb!=null?(hmProb<0.40?'EXIT (< 0.40)':'HOLD (≥ 0.40)'):'no model'}
        </span>
      </div>
    </div>`;
  }

  content.innerHTML = html;
}

// ── Indicators panel ──────────────────────────────────────────────────────────
function kv(k, v, cls) {
  return `<div class="kv-k">${k}</div><div class="kv-v ${cls||''}">${v!=null?v:'—'}</div>`;
}
function pctCls(v) { return Number(v)>0?'pos':Number(v)<0?'neg':''; }
function fmtN(v, d) { return v!=null?Number(v).toFixed(d??2):'—'; }

function renderIndicators(r, ind) {
  const rows = [
    kv('Symbol',       r.symbol),
    kv('Price',        r.price?'$'+fmtN(r.price,6):'—'),
    kv('Decision',     r.decision),
    kv('Market',       r.market),
    kv('RSI',          fmtN(r.rsi,1), r.rsi!=null?(r.rsi<35?'pos':r.rsi>65?'neg':''):''),
    kv('Stoch RSI',    fmtN(r.stoch_rsi,3)),
    kv('EMA Cross',    r.ema_cross),
    kv('Uptrend',      r.is_uptrend!=null?(r.is_uptrend?'yes':'no'):'—'),
    kv('Vol Signal',   r.vol_signal),
    kv('MACD hist',    fmtN(r.macd_hist,6), r.macd_hist!=null?(r.macd_hist>0?'pos':r.macd_hist<0?'neg':''):''),
    kv('BB pct',       r.bb_pct!=null?fmtN(r.bb_pct*100,1)+'%':'—'),
    kv('BTC price',    r.btc_price?'$'+fmtN(r.btc_price,2):'—'),
    kv('BTC drop%',    fmtN(r.btc_drop_pct,2)+'%', r.btc_drop_pct>3?'neg':''),
    kv('BTC momentum', r.btc_momentum),
    kv('ETH momentum', r.eth_momentum),
    '—sep—',
    kv('gain_pct',     ind.gain_pct!=null?(ind.gain_pct>=0?'+':'')+fmtN(ind.gain_pct,3)+'%':'—', pctCls(ind.gain_pct)),
    kv('hold_score',   ind.hold_score??'—', ind.hold_score!=null&&ind.hold_score<45?'neg':''),
    kv('hm_prob',      ind.hm_prob!=null?fmtN(ind.hm_prob,3):'—', ind.hm_prob!=null&&ind.hm_prob<0.40?'neg':'pos'),
    kv('ml_accuracy',  ind.ml_accuracy!=null?Math.round(ind.ml_accuracy*100)+'%':'—'),
    kv('ml_vote',      ind.ml_vote??'—'),
    kv('sig_score',    ind.sig_score??'—', ind.sig_score!=null&&ind.sig_score<50?'neg':''),
    kv('ob_imbalance', ind.ob_imbalance!=null?fmtN(ind.ob_imbalance,3):'—'),
    kv('flow_ratio',   ind.flow_ratio!=null?fmtN(ind.flow_ratio,3):'—'),
    kv('cx_signal',    ind.cx_signal??'—'),
    '—sep—',
    kv('Trade ID',     r.trade_id||'—'),
    kv('Outcome',      r.outcome_label?r.outcome_label+' '+fmtN(r.outcome_pct,3)+'%':'pending'),
  ];
  document.getElementById('indicators').innerHTML = rows
    .map(row => row === '—sep—'
      ? '<div style="grid-column:1/-1;height:1px;background:#1a1c2e;margin:3px 0"></div>'
      : row)
    .join('');
}

// ── Log lines ─────────────────────────────────────────────────────────────────
function renderLogs(lines) {
  const el = document.getElementById('log-lines');
  if (!lines.length) {
    el.innerHTML = '<div style="color:#8888aa;padding:8px">No log lines found for this ID.</div>';
    return;
  }
  el.innerHTML = lines.map(line => {
    let cls = 'log-INFO';
    if (/\[ERROR\]|\[CRIT\]/.test(line)) cls = 'log-ERROR';
    else if (/\[WARN\]/.test(line))      cls = 'log-WARN';
    else if (/📝 ACTION/.test(line))      cls = 'log-ACTION';
    return `<div class="log-line ${cls}">${line.replace(/</g,'&lt;')}</div>`;
  }).join('');
}

load();
</script>
</body>
</html>"""

@app.route("/action/<log_id>")
def action_detail(log_id):
    return _ACTION_PAGE

# ── Download endpoints ────────────────────────────────────────────────────────
_DOWNLOADS = {
    "log":     (LOG_FILE,     "trades.log",              "text/plain"),
    "journal": (JOURNAL_FILE, "trade_journal.jsonl",     "application/jsonlines"),
    "state":   (STATE_FILE,   "bot_state.json",          "application/json"),
    "persist": (PERSIST_FILE, "bot_persist.json",        "application/json"),
    "mldata":  (ML_DATA_FILE, "ml_training_data.jsonl",  "application/jsonlines"),
}

# ══════════════════════════════════════════════════════════════════════════════
#  DEPLOY / RESTART  endpoints  (used by dashboard Deploy tab + bot_watcher.py)
# ══════════════════════════════════════════════════════════════════════════════

# Allowed files that can be deployed via the dashboard
_DEPLOY_WHITELIST = {"simplebot.py", "bot_server.py", "exchange_binance.py", "signals.py", "train_model.py"}

# Deploy secret — set "deploy_secret" in config.json on the Mint box.
# NEVER hardcode the real secret here.
def _get_deploy_secret():
    try:
        cfg_path = os.path.join(_BOT_DIR, "config.json")
        with open(cfg_path) as f:
            return json.load(f).get("deploy_secret", "")
    except Exception:
        return ""

def _touch_flag(name):
    """Write a flag file with current timestamp so watcher picks it up."""
    path = os.path.join(_BOT_DIR, name)
    with open(path, "w") as f:
        f.write(datetime.now().isoformat())
    return path

@app.route("/api/deploy", methods=["POST"])
def api_deploy():
    """
    Upload a .py file and deploy it to the bot folder.
    Form fields: file=<.py file>  secret=<deploy_secret from config.json>
    On success: writes file, drops deploy.flag, watcher restarts bot.
    """
    secret = request.form.get("secret", "")
    expected = _get_deploy_secret()
    if not expected:
        return jsonify({"ok": False, "error": "deploy_secret not set in config.json"}), 500
    if secret != expected:
        return jsonify({"ok": False, "error": "Invalid secret"}), 403

    if "file" not in request.files:
        return jsonify({"ok": False, "error": "No file uploaded"}), 400

    f = request.files["file"]
    filename = f.filename or ""
    if filename not in _DEPLOY_WHITELIST:
        return jsonify({"ok": False,
                        "error": f"'{filename}' not in deploy whitelist: {sorted(_DEPLOY_WHITELIST)}"}), 400

    dest = os.path.join(_BOT_DIR, filename)

    # Backup old version before overwriting (date-stamped so each deploy keeps its own backup)
    if os.path.exists(dest):
        from datetime import datetime
        date_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup = dest + f".{date_str}.bak"
        try:
            import shutil
            shutil.copy2(dest, backup)
        except Exception as e:
            return jsonify({"ok": False, "error": f"Backup failed: {e}"}), 500

    # Write new file
    try:
        f.save(dest)
    except Exception as e:
        return jsonify({"ok": False, "error": f"Write failed: {e}"}), 500

    # Drop deploy.flag — watcher picks this up and restarts bot
    _touch_flag("deploy.flag")

    return jsonify({
        "ok": True,
        "file": filename,
        "dest": dest,
        "restarting": filename == "simplebot.py",
        "message": f"{'Bot restarting via watcher.' if filename == 'simplebot.py' else 'File deployed. Restart bot_server manually if needed.'}"
    })


@app.route("/api/restart", methods=["POST"])
def api_restart():
    """Force-restart the bot via watcher (no file upload needed)."""
    secret = request.form.get("secret", "")
    expected = _get_deploy_secret()
    if not expected:
        return jsonify({"ok": False, "error": "deploy_secret not set in config.json"}), 500
    if secret != expected:
        return jsonify({"ok": False, "error": "Invalid secret"}), 403

    _touch_flag("restart.flag")
    return jsonify({"ok": True, "message": "Restart signal sent — watcher will restart bot within 3s"})


@app.route("/api/watcher_state")
def api_watcher_state():
    """Return current watcher_state.json (bot status, PID, last restart)."""
    path = os.path.join(_BOT_DIR, "watcher_state.json")
    try:
        with open(path) as f:
            return jsonify(json.load(f))
    except FileNotFoundError:
        return jsonify({"status": "unknown", "error": "watcher not running or no state file yet"})
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)})



# ══════════════════════════════════════════════════════════════════════════════
#  RISK MODE  endpoint  — write risk_mode.txt and return new mode
# ══════════════════════════════════════════════════════════════════════════════
_RISK_MODE_FILE = os.path.join(_BOT_DIR, "risk_mode.txt")
_VALID_MODES    = {"LOW", "MEDIUM", "HIGH"}

@app.route("/api/risk_mode", methods=["GET"])
def api_risk_mode_get():
    """Return current risk mode from risk_mode.txt."""
    try:
        with open(_RISK_MODE_FILE) as f:
            mode = f.read().strip().upper()
        return jsonify({"mode": mode if mode in _VALID_MODES else "MEDIUM"})
    except FileNotFoundError:
        return jsonify({"mode": "MEDIUM"})
    except Exception as e:
        return jsonify({"mode": "MEDIUM", "error": str(e)})

@app.route("/api/risk_mode", methods=["POST"])
def api_risk_mode_set():
    """Write new risk mode to risk_mode.txt. Body: {\"mode\": \"HIGH\"}"""
    try:
        data = request.get_json(force=True)
        mode = str(data.get("mode", "")).strip().upper()
        if mode not in _VALID_MODES:
            return jsonify({"ok": False, "error": f"Invalid mode '{mode}'. Use LOW, MEDIUM or HIGH."}), 400
        with open(_RISK_MODE_FILE, "w") as f:
            f.write(mode + "\n")
        return jsonify({"ok": True, "mode": mode})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

# ══════════════════════════════════════════════════════════════════════════════
#  MODEL ONLY MODE  endpoint (v4.9.18) — read/write model_only_config.json
# ══════════════════════════════════════════════════════════════════════════════
_MODEL_ONLY_FILE = os.path.join(_BOT_DIR, "model_only_config.json")
_MODEL_ONLY_DEFAULT = {
    "enabled": False,
    "min_accuracy": 40,
    "experience_model_enabled": False,
    "rule_model_enabled": False,
    "voting_mode": "weighted",
    "buy_weight_threshold": 0.70,
    "weights": {"price_rise": 0.50, "experience": 0.30, "rule": 0.20}
}

def _read_model_only_cfg():
    try:
        import json as _j
        with open(_MODEL_ONLY_FILE) as f:
            cfg = _j.load(f)
        return {
            "enabled":                   bool(cfg.get("enabled", False)),
            "min_accuracy":              float(cfg.get("min_accuracy", 40)),
            "experience_model_enabled":  bool(cfg.get("experience_model_enabled", False)),
            "rule_model_enabled":        bool(cfg.get("rule_model_enabled", False)),
            "voting_mode":               cfg.get("voting_mode", "weighted"),
            "buy_weight_threshold":      float(cfg.get("buy_weight_threshold", 0.70)),
            "weights":                   cfg.get("weights", {"price_rise": 0.50, "experience": 0.30, "rule": 0.20}),
        }
    except FileNotFoundError:
        return dict(_MODEL_ONLY_DEFAULT)
    except Exception as e:
        return dict(_MODEL_ONLY_DEFAULT)

@app.route("/api/model_only_mode", methods=["GET"])
def api_model_only_get():
    return jsonify(_read_model_only_cfg())

@app.route("/api/model_only_mode", methods=["POST"])
def api_model_only_set():
    try:
        import json as _j
        data = request.get_json(force=True)
        cfg  = _read_model_only_cfg()
        if "enabled" in data:
            cfg["enabled"] = bool(data["enabled"])
        if "min_accuracy" in data:
            val = float(data["min_accuracy"])
            if not (0 <= val <= 100):
                return jsonify({"ok": False, "error": "min_accuracy must be 0-100"}), 400
            cfg["min_accuracy"] = val
        if "experience_model_enabled" in data:
            cfg["experience_model_enabled"] = bool(data["experience_model_enabled"])
        if "rule_model_enabled" in data:
            cfg["rule_model_enabled"] = bool(data["rule_model_enabled"])
        if "buy_weight_threshold" in data:
            val = float(data["buy_weight_threshold"])
            if not (0 <= val <= 1):
                return jsonify({"ok": False, "error": "buy_weight_threshold must be 0-1"}), 400
            cfg["buy_weight_threshold"] = val
        with open(_MODEL_ONLY_FILE, "w") as f:
            _j.dump(cfg, f, indent=2)
        return jsonify({"ok": True, **cfg})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

# ══════════════════════════════════════════════════════════════════════════════
#  ML DAILY  endpoint — daily stats from ml_decisions.db
# ══════════════════════════════════════════════════════════════════════════════

@app.route("/api/ml_daily")
def api_ml_daily():
    """Daily ML decision stats for the dashboard ML Daily tab.
    Query params:
      ?date=YYYY-MM-DD  (default: today UTC)
    Returns JSON with KPIs, per-symbol breakdowns, votes, skip reasons,
    buy quality, exit reasons, hourly activity, and recent buys.
    """
    import sqlite3 as _sq
    from datetime import date as _date, timedelta as _td

    day = request.args.get("date", _date.today().isoformat())
    try:
        datetime.strptime(day, "%Y-%m-%d")
    except ValueError:
        return jsonify({"error": "bad date"}), 400

    nxt = (datetime.strptime(day, "%Y-%m-%d") + _td(days=1)).strftime("%Y-%m-%d")
    db  = os.path.join(_BOT_DIR, "datastore", "BINANCE.US", "training", "ml_decisions.db")
    if not os.path.exists(db):
        return jsonify({"error": "db not found", "path": db}), 404

    def _q(conn, sql, params=()):
        cur = conn.execute(sql, params)
        cols = [d[0] for d in cur.description] if cur.description else []
        return [dict(zip(cols, row)) for row in cur.fetchall()]

    conn = _sq.connect(db)
    try:
        n_buy  = _q(conn, f"SELECT COUNT(*) n FROM buy_decisions  WHERE ts>='{day}' AND ts<'{nxt}'")[0]["n"]
        n_skip = _q(conn, f"SELECT COUNT(*) n FROM skip_decisions WHERE ts>='{day}' AND ts<'{nxt}'")[0]["n"]
        n_sell = _q(conn, f"SELECT COUNT(*) n FROM sell_decisions WHERE ts>='{day}' AND ts<'{nxt}'")[0]["n"]

        sym_buy = _q(conn, f"""
            SELECT symbol, COUNT(*) n_buys,
                   ROUND(AVG(sig_score),1) avg_sig, ROUND(AVG(rsi),1) avg_rsi,
                   ROUND(AVG(ml_accuracy)*100,1) avg_acc_pct, ROUND(AVG(price),4) avg_price
            FROM buy_decisions WHERE ts>='{day}' AND ts<'{nxt}'
            GROUP BY symbol ORDER BY n_buys DESC""")

        sym_skip = _q(conn, f"""
            SELECT symbol, COUNT(*) n_skips, ROUND(AVG(sig_score),1) avg_sig
            FROM skip_decisions WHERE ts>='{day}' AND ts<'{nxt}'
            GROUP BY symbol ORDER BY n_skips DESC""")

        sym_sell = _q(conn, f"""
            SELECT symbol, COUNT(*) n_sells,
                   ROUND(SUM(net_usd),2) total_pnl, ROUND(AVG(net_usd),2) avg_pnl,
                   ROUND(AVG(hold_hours),1) avg_hold_h
            FROM sell_decisions WHERE ts>='{day}' AND ts<'{nxt}'
            GROUP BY symbol ORDER BY total_pnl DESC""")

        votes = _q(conn, f"""
            SELECT ml_vote, COUNT(*) n FROM buy_decisions
            WHERE ts>='{day}' AND ts<'{nxt}' AND ml_vote IS NOT NULL
            GROUP BY ml_vote""")

        skip_reasons = _q(conn, f"""
            SELECT reason, COUNT(*) n FROM skip_decisions
            WHERE ts>='{day}' AND ts<'{nxt}'
            GROUP BY reason ORDER BY n DESC LIMIT 12""")

        quality = _q(conn, f"""
            SELECT buy_quality, COUNT(*) n FROM buy_decisions
            WHERE ts>='{day}' AND ts<'{nxt}' AND buy_quality IS NOT NULL
            GROUP BY buy_quality""")

        hourly_buy  = _q(conn, f"""
            SELECT CAST(SUBSTR(ts,12,2) AS INTEGER) h, COUNT(*) n
            FROM buy_decisions WHERE ts>='{day}' AND ts<'{nxt}'
            GROUP BY h ORDER BY h""")
        hourly_skip = _q(conn, f"""
            SELECT CAST(SUBSTR(ts,12,2) AS INTEGER) h, COUNT(*) n
            FROM skip_decisions WHERE ts>='{day}' AND ts<'{nxt}'
            GROUP BY h ORDER BY h""")

        ctx = _q(conn, f"""
            SELECT ROUND(AVG(btc_price),0) avg_btc, ROUND(AVG(btc_rsi),1) avg_btc_rsi,
                   ROUND(AVG(fg_value),0) avg_fg, MIN(fg_label) fg_label, MIN(market) market
            FROM buy_decisions WHERE ts>='{day}' AND ts<'{nxt}'""")

        sell_pnl = _q(conn, f"""
            SELECT ROUND(SUM(net_usd),2) total_pnl,
                   SUM(CASE WHEN net_usd>0 THEN 1 ELSE 0 END) wins,
                   SUM(CASE WHEN net_usd<=0 THEN 1 ELSE 0 END) losses,
                   ROUND(AVG(hold_hours),1) avg_hold_h
            FROM sell_decisions WHERE ts>='{day}' AND ts<'{nxt}'""")

        exit_reasons = _q(conn, f"""
            SELECT exit_reason, COUNT(*) n, ROUND(SUM(net_usd),2) pnl
            FROM sell_decisions WHERE ts>='{day}' AND ts<'{nxt}'
            GROUP BY exit_reason ORDER BY n DESC""")

        recent_buys = _q(conn, f"""
            SELECT ts, symbol, ROUND(price,4) price, reason,
                   ROUND(sig_score,1) sig, ml_vote,
                   ROUND(ml_accuracy*100,1) acc_pct, buy_quality
            FROM buy_decisions WHERE ts>='{day}' AND ts<'{nxt}'
            ORDER BY ts DESC LIMIT 20""")

        # Available dates (last 60 days that have data)
        available_dates = _q(conn, """
            SELECT DISTINCT SUBSTR(ts,1,10) d FROM (
              SELECT ts FROM buy_decisions UNION ALL SELECT ts FROM skip_decisions
            ) ORDER BY d DESC LIMIT 60""")

    finally:
        conn.close()

    total = n_buy + n_skip
    return jsonify({
        "day": day,
        "n_buy": n_buy, "n_skip": n_skip, "n_sell": n_sell,
        "buy_rate": round(n_buy / total * 100, 1) if total else 0,
        "sym_buy": sym_buy, "sym_skip": sym_skip, "sym_sell": sym_sell,
        "votes": votes, "skip_reasons": skip_reasons, "quality": quality,
        "hourly_buy": hourly_buy, "hourly_skip": hourly_skip,
        "ctx": ctx[0] if ctx else {},
        "sell_pnl": sell_pnl[0] if sell_pnl else {},
        "exit_reasons": exit_reasons,
        "recent_buys": recent_buys,
        "available_dates": [r["d"] for r in available_dates],
    })


# ══════════════════════════════════════════════════════════════════════════════
#  ML DUMP  endpoint — generate ml_data_dump.txt and serve it for download
# ══════════════════════════════════════════════════════════════════════════════

@app.route("/api/ml_status")
def api_ml_status():
    """Return ML training health: model ages, cron schedule, train log tail, DB row counts."""
    import glob as _glob
    import subprocess as _sp
    result = {}

    # ── 1. Model file ages ──────────────────────────────────────────────────
    models_info = []
    reload_marker = os.path.join(MODELS_DIR, ".reload_requested")
    if os.path.isdir(MODELS_DIR):
        for fpath in sorted(_glob.glob(os.path.join(MODELS_DIR, "*.pkl"))):
            fname  = os.path.basename(fpath)
            try:
                mtime   = os.path.getmtime(fpath)
                age_s   = time.time() - mtime
                age_h   = age_s / 3600
                size_kb = os.path.getsize(fpath) / 1024
                models_info.append({
                    "name": fname,
                    "age_hours": round(age_h, 1),
                    "age_days":  round(age_h / 24, 1),
                    "size_kb":   round(size_kb, 0),
                    "mtime_iso": datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M"),
                })
            except OSError:
                pass
    result["models"] = models_info
    result["reload_pending"] = os.path.exists(reload_marker)

    # ── 2. Crontab ──────────────────────────────────────────────────────────
    try:
        ct = _sp.run(["crontab", "-l"], capture_output=True, text=True, timeout=5)
        result["crontab"] = ct.stdout.strip() or "(empty crontab)"
    except Exception as e:
        result["crontab"] = f"(error: {e})"

    # ── 3. Train log tail ───────────────────────────────────────────────────
    train_log = os.path.join(_BOT_DIR, "train.log")
    if os.path.exists(train_log):
        try:
            with open(train_log, "rb") as f:
                f.seek(0, 2)
                size = f.tell()
                seek_to = max(0, size - 12000)
                f.seek(seek_to)
                raw = f.read().decode("utf-8", errors="replace")
            lines = raw.splitlines()
            if seek_to > 0:
                lines = lines[1:]   # drop partial first line
            result["train_log_lines"] = lines[-60:]
            result["train_log_size_kb"] = round(size / 1024, 1)
        except Exception as e:
            result["train_log_lines"] = [f"(error reading log: {e})"]
    else:
        result["train_log_lines"] = ["(train.log not found)"]
        result["train_log_size_kb"] = 0

    # ── 4. ml_decisions.db row counts ──────────────────────────────────────
    db_path = os.path.join(_BOT_DIR, "datastore", "BINANCE.US", "training", "ml_decisions.db")
    db_counts = {}
    if os.path.exists(db_path):
        try:
            import sqlite3
            con = sqlite3.connect(db_path)
            for tbl in ("buy_decisions", "sell_decisions", "skip_decisions", "hold_decisions"):
                try:
                    row = con.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()
                    db_counts[tbl] = row[0] if row else 0
                except Exception:
                    db_counts[tbl] = -1
            con.close()
        except Exception as e:
            db_counts["error"] = str(e)
    result["db_counts"] = db_counts

    # ── 5. Last training completion timestamp (scan train.log) ──────────────
    result["last_train_done"] = None
    for line in reversed(result.get("train_log_lines", [])):
        if "Done" in line or "✅" in line or "trained successfully" in line.lower():
            result["last_train_done"] = line.strip()
            break

    return jsonify(result)


@app.route("/api/ml_dump", methods=["POST"])
def api_ml_dump():
    """Run dump_ml_data.py (text mode), zip the result, and return the zip for download."""
    import subprocess
    try:
        script   = os.path.join(_BOT_DIR, "dump_ml_data.py")
        out_path = os.path.join(_BOT_DIR, "ml_data_dump.txt")
        zip_path = os.path.join(_BOT_DIR, "ml_data_dump.zip")
        result = subprocess.run(
            ["python3", script, "--out", out_path],
            cwd=_BOT_DIR,
            capture_output=True, text=True, timeout=120
        )
        if result.returncode != 0:
            return jsonify({"ok": False, "error": result.stderr or result.stdout}), 500
        if not os.path.exists(out_path):
            return jsonify({"ok": False, "error": "Dump produced no output file"}), 500
        # Zip the txt file
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(out_path, "ml_data_dump.txt")
        ts = datetime.now().strftime("%Y%m%d_%H%M")
        from flask import send_file
        return send_file(zip_path, as_attachment=True,
                         download_name=f"ml_data_dump_{ts}.zip",
                         mimetype="application/zip")
    except subprocess.TimeoutExpired:
        return jsonify({"ok": False, "error": "Dump timed out (>120s)"}), 500
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

# ══════════════════════════════════════════════════════════════════════════════
#  ADMIN  endpoint  (password-protected whitelisted commands)
# ══════════════════════════════════════════════════════════════════════════════

def _get_admin_secret():
    try:
        cfg_path = os.path.join(_BOT_DIR, "config.json")
        with open(cfg_path) as f:
            return json.load(f).get("admin_secret", "")
    except Exception:
        return ""

# Whitelisted admin actions — each maps to a safe shell command
_ADMIN_COMMANDS = {
    "run_label_trades":  ["python3", "label_trades.py"],
    "run_train_model":   ["python3", "train_model.py"],
    "run_checks":        ["python3", "-c",
                          "import ml_data; ml_data.run_checks(); print('run_checks() done')"],
    "db_health":         None,   # handled in Python — no subprocess
    "show_train_log":    None,   # read file — no subprocess
    "pending_counts":    None,   # reads datastore/BINANCE.US/training/pending_*.json — no subprocess
}

@app.route("/api/admin/<action>", methods=["POST"])
def api_admin(action):
    """
    Password-protected admin commands.
    POST body (JSON or form): { "secret": "<admin_secret>" }
    Actions: run_label_trades, run_train_model, run_checks,
             db_health, show_train_log, pending_counts
    """
    import subprocess, sqlite3 as _sqlite3

    # --- Auth ---
    if request.is_json:
        body = request.get_json(silent=True) or {}
        secret = body.get("secret", "")
    else:
        secret = request.form.get("secret", "")

    expected = _get_admin_secret()
    if not expected:
        return jsonify({"ok": False, "error": "admin_secret not set in config.json"}), 500
    if secret != expected:
        return jsonify({"ok": False, "error": "Invalid admin secret"}), 403

    if action not in _ADMIN_COMMANDS:
        return jsonify({"ok": False, "error": f"Unknown action '{action}'"}), 400

    # --- db_health ---
    if action == "db_health":
        db_path = os.path.join(_BOT_DIR, "datastore", "BINANCE.US", "training", "ml_decisions.db")
        try:
            con = _sqlite3.connect(db_path, timeout=5)
            tables = ["buy_decisions", "sell_decisions", "skip_decisions", "hold_decisions"]
            counts = {}
            for t in tables:
                row = con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()
                counts[t] = row[0] if row else 0
            # pending files
            pending = {}
            for nm in ("buy","sell","skip","hold"):
                pf = os.path.join(_BOT_DIR, "datastore", "BINANCE.US", "training", f"pending_{nm}_checks.json")
                try:
                    with open(pf) as fh:
                        d = json.load(fh)
                    pending[nm] = len(d) if isinstance(d, (list,dict)) else "?"
                except Exception:
                    pending[nm] = 0
            con.close()
            return jsonify({"ok": True, "counts": counts, "pending": pending,
                            "db_path": db_path})
        except Exception as e:
            return jsonify({"ok": False, "error": str(e)}), 500

    # --- show_train_log ---
    if action == "show_train_log":
        log_path = os.path.join(_BOT_DIR, "train.log")
        try:
            with open(log_path, "rb") as fh:
                fh.seek(0, 2)
                size = fh.tell()
                read = min(8192, size)
                fh.seek(size - read)
                lines = fh.read().decode("utf-8", errors="replace").splitlines()
            return jsonify({"ok": True, "lines": lines[-200:], "path": log_path})
        except FileNotFoundError:
            return jsonify({"ok": True, "lines": ["(train.log not found)"], "path": log_path})
        except Exception as e:
            return jsonify({"ok": False, "error": str(e)}), 500

    # --- pending_counts ---
    if action == "pending_counts":
        result = {}
        for nm in ("buy","sell","skip","hold"):
            pf = os.path.join(_BOT_DIR, "datastore", "BINANCE.US", "training", f"pending_{nm}_checks.json")
            try:
                with open(pf) as fh:
                    d = json.load(fh)
                result[nm] = {"count": len(d) if isinstance(d, (list,dict)) else "?",
                               "path": pf}
            except FileNotFoundError:
                result[nm] = {"count": 0, "path": pf, "note": "file not found"}
            except Exception as e:
                result[nm] = {"count": "err", "error": str(e)}
        return jsonify({"ok": True, "pending": result})

    # --- subprocess commands ---
    cmd = _ADMIN_COMMANDS[action]
    try:
        proc = subprocess.run(
            cmd, cwd=_BOT_DIR,
            capture_output=True, text=True, timeout=120
        )
        return jsonify({
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "stdout": proc.stdout[-4000:] if proc.stdout else "",
            "stderr": proc.stderr[-2000:] if proc.stderr else "",
        })
    except subprocess.TimeoutExpired:
        return jsonify({"ok": False, "error": "Command timed out (120s)"}), 500
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/health_data.js")
def health_data_js():
    """Serve health_data.js written by check_bot_health.py cron."""
    path = os.path.join(_BOT_DIR, "health_data.js")
    if os.path.exists(path):
        return send_file(path, mimetype="application/javascript")
    # Return empty stub so dashboard doesn't break if cron hasn't run yet
    return "window.HEALTH_DATA = null;", 200, {"Content-Type": "application/javascript"}

@app.route("/download/<name>")
def download_file(name):
    if name not in _DOWNLOADS:
        abort(404)
    path, fname, mimetype = _DOWNLOADS[name]
    if not os.path.exists(path):
        abort(404, f"{fname} not found on server")
    return send_file(path, as_attachment=True, download_name=fname, mimetype=mimetype)

def _get_rotated_log_files(max_age_days=None):
    """
    Return rotated log file paths in the trades/ directory, sorted oldest-first.
    Matches files named trades_*.log. trades.log itself is NOT included.

    max_age_days: if set, only return files whose mtime is within this many days.
    Old logs are kept on disk forever but excluded from downloads when max_age_days is set.
    """
    trades_dir = os.path.dirname(LOG_FILE)
    if not os.path.isdir(trades_dir):
        return []
    cutoff = (time.time() - max_age_days * 86400) if max_age_days else 0
    files = []
    for fname in os.listdir(trades_dir):
        if fname.startswith("trades_") and fname.endswith(".log"):
            full  = os.path.join(trades_dir, fname)
            mtime = os.path.getmtime(full)
            if mtime >= cutoff:
                files.append((mtime, full))
    files.sort()   # oldest first
    return [p for _, p in files]


@app.route("/download/all")
def download_all():
    """
    Bundle everything needed for offline analysis into a single ZIP.
    Log files: trades.log (current) + 1 previous rotated file (~10 days max).
      trades/       → trades.log, [1 previous rotated log], trade_journal.jsonl,
                       bot_state.json, bot_persist.json
      training/     → ml_training_data.jsonl
      models/       → all *_model.json metadata files (not .pkl — too large)
      reports/      → all run summary .txt files
    """
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    zip_name = f"simplebot_logs_{ts}.zip"

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:

        # Current trades.log
        if os.path.exists(LOG_FILE):
            zf.write(LOG_FILE, "trades/trades.log")

        # 1 previous rotated log file (most recent rotated)
        rotated = _get_rotated_log_files()
        if rotated:
            prev = rotated[-1]
            zf.write(prev, f"trades/{os.path.basename(prev)}")

        # Other core trade files (journal, state, persist) — skip log (already added)
        for key, (path, fname, _) in _DOWNLOADS.items():
            if key == "log":
                continue
            if os.path.exists(path):
                zf.write(path, f"trades/{fname}")

        # Model JSON metadata (skip .pkl — huge, not needed for analysis)
        if os.path.isdir(MODELS_DIR):
            for f in sorted(os.listdir(MODELS_DIR)):
                if f.endswith("_model.json"):
                    zf.write(os.path.join(MODELS_DIR, f), f"models/{f}")

        # Run summary reports
        if os.path.isdir(REPORTS_DIR):
            for f in sorted(os.listdir(REPORTS_DIR)):
                if f.endswith(".txt") or f.endswith(".json"):
                    zf.write(os.path.join(REPORTS_DIR, f), f"reports/{f}")

        # Manifest — what's in this zip and when it was created
        manifest = {
            "created":  datetime.now().isoformat(),
            "contents": zf.namelist(),
        }
        zf.writestr("manifest.json", json.dumps(manifest, indent=2))

    buf.seek(0)
    return send_file(
        buf,
        as_attachment=True,
        download_name=zip_name,
        mimetype="application/zip",
    )


@app.route("/download/logs")
def download_logs():
    """
    Download recent log files as a ZIP.
    Query params:
      days (int, default=7)  — only include files from the last N days
      n    (int, default=100) — max number of files (cap)
    Old rotated logs are kept on disk forever but excluded by the days filter.
    Example: /download/logs?days=3
    """
    try:
        days = int(request.args.get("days", 7))
        days = max(1, min(days, 365))
    except (ValueError, TypeError):
        days = 7
    try:
        n = int(request.args.get("n", 100))
        n = max(1, min(n, 100))
    except (ValueError, TypeError):
        n = 100

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    zip_name = f"simplebot_logs_last{days}d_{ts}.zip"

    rotated = _get_rotated_log_files(max_age_days=days)   # oldest-first, filtered
    log_files = []
    if os.path.exists(LOG_FILE):
        log_files.append(LOG_FILE)
    log_files.extend(reversed(rotated))  # newest rotated first
    log_files = log_files[:n]

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for fpath in log_files:
            zf.write(fpath, os.path.basename(fpath))
        manifest = {
            "created":     datetime.now().isoformat(),
            "n_requested": n,
            "files":       [os.path.basename(f) for f in log_files],
        }
        zf.writestr("manifest.json", json.dumps(manifest, indent=2))

    buf.seek(0)
    return send_file(
        buf,
        as_attachment=True,
        download_name=zip_name,
        mimetype="application/zip",
    )


@app.route("/")
def dashboard():
    html_path = os.path.join(_BOT_DIR, "simplebot_dashboard.html")
    try:
        with open(html_path) as f:
            return f.read(), 200, {"Content-Type": "text/html; charset=utf-8",
                                   "Cache-Control": "no-store"}
    except FileNotFoundError:
        return "<h2>simplebot_dashboard.html not found in bot folder</h2>", 404

# ── Manual Override ───────────────────────────────────────────────────────────
@app.route("/api/override", methods=["POST"])
def api_override():
    """
    Queue a manual override for the bot to execute on its next cycle.
    POST JSON: { "symbol": "SOL", "action": "SELL" }
    Writes to datastore/overrides/manual_override.txt in the format SYMBOL=ACTION;OK
    The bot polls this file every ~5 min and rewrites ;OK → ;DONE after executing.
    """
    body = request.get_json(silent=True) or {}
    symbol = str(body.get("symbol", "")).strip().upper()
    action = str(body.get("action", "SELL")).strip().upper()
    if not symbol or not symbol.isalpha():
        return jsonify({"ok": False, "error": "Invalid symbol"}), 400
    if action not in ("SELL", "BUY"):
        return jsonify({"ok": False, "error": "action must be SELL or BUY"}), 400
    entry = f"{symbol}={action};OK\n"
    try:
        os.makedirs(os.path.dirname(OVERRIDE_FILE), exist_ok=True)
        existing = []
        if os.path.exists(OVERRIDE_FILE):
            with open(OVERRIDE_FILE) as f:
                existing = f.readlines()
        # Remove any existing pending entry for this symbol (idempotent)
        kept = [l for l in existing if not l.upper().startswith(symbol + "=")]
        kept.append(entry)
        with open(OVERRIDE_FILE, "w") as f:
            f.writelines(kept)
        return jsonify({"ok": True, "queued": f"{symbol}={action};OK"})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


# ── LLM Analyst endpoints ─────────────────────────────────────────────────────

@app.route("/api/llm_market_sentiment")
def api_llm_market_sentiment():
    """
    GET /api/llm_market_sentiment
    RAG-backed market sentiment.  Verdict: GOOD | OK | PANIC.
    Cached 10 minutes inside llm_analyst.py.
    Returns 503 if RAG is not yet configured / ChromaDB is empty.
    """
    try:
        analyst = _get_llm_analyst()
        result  = analyst.market_sentiment()
        return jsonify(result)
    except RuntimeError as e:
        return jsonify({"error": str(e), "hint": "Deploy llm_analyst.py and set gemini_api_key in rag/rag_config.json"}), 503
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/llm_model_health")
def api_llm_model_health():
    """
    GET /api/llm_model_health
    RAG-backed ML model health.  Verdict: HEALTHY | DEGRADED | BROKEN.
    Cached 30 minutes inside llm_analyst.py.
    Returns 503 if RAG is not yet configured / ChromaDB is empty.
    """
    try:
        analyst = _get_llm_analyst()
        result  = analyst.model_health()
        return jsonify(result)
    except RuntimeError as e:
        return jsonify({"error": str(e), "hint": "Deploy llm_analyst.py and set gemini_api_key in rag/rag_config.json"}), 503
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ── LangGraph chat endpoint ───────────────────────────────────────────────────

def _get_llm_graph():
    """Lazy-load the LangGraph orchestrator graph (compiled once, reused)."""
    global _llm_graph
    if _llm_graph is None:
        import sys as _sys
        _orch_dir = os.path.join(_BOT_DIR, "llm")
        if _orch_dir not in _sys.path:
            _sys.path.insert(0, _BOT_DIR)
        from llm.orchestrator.graph import graph as _g
        _llm_graph = _g
    return _llm_graph


@app.route("/api/chat", methods=["POST"])
def api_chat():
    """
    POST /api/chat
    Body: {"question": "Why did we buy ADA last week?"}
    Returns: {"answer": "...", "intent": "...", "sources": [...], "coin_decisions": {...}}

    Routes through the full LangGraph orchestrator:
      parse_intent → rag_tool / signal_tool / coin_evaluator → synthesizer
    """
    try:
        data     = request.get_json(force=True) or {}
        question = (data.get("question") or "").strip()
        if not question:
            return jsonify({"error": "question is required"}), 400

        g      = _get_llm_graph()
        result = g.invoke({"question": question})

        return jsonify({
            "answer":        result.get("answer", "(no answer)"),
            "intent":        result.get("intent", "unknown"),
            "sources":       result.get("sources", []),
            "coin_decisions": result.get("coin_decisions", {}),
            "buy_candidates": result.get("buy_candidates", []),
        })
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


# ── Main ──────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="SimpleBot Dashboard Server")
    parser.add_argument("--host", default="0.0.0.0", help="Bind host (default: 0.0.0.0 for LAN access)")
    parser.add_argument("--port", type=int, default=8080, help="Port (default: 8080)")
    args = parser.parse_args()

    print(f"\n⚡ SimpleBot Dashboard")
    print(f"   State:   {STATE_FILE}")
    print(f"   Journal: {JOURNAL_FILE}")
    print(f"   Log:     {LOG_FILE}")
    print(f"\n   Dashboard → http://localhost:{args.port}")
    print(f"   LAN      → http://<mint-ip>:{args.port}")
    print(f"   Refresh  → every 15s\n")

    try:
        import flask
    except ImportError:
        print("Flask not installed. Run: pip3 install flask --break-system-packages")
        sys.exit(1)

    # Start market-signal writer daemon (writes every 30 min to market_signals.jsonl)
    _t = threading.Thread(target=_signal_writer_thread, daemon=True, name="signal-writer")
    _t.start()
    print(f"   Signal writer → {SIGNALS_FILE}")

    app.run(host=args.host, port=args.port, debug=False, threaded=True)
