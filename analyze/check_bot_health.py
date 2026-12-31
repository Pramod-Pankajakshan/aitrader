"""
SimpleBot Health Check v1.0
════════════════════════════
Scans bot logs and model files for known issues.
Writes health_data.js to the bot folder — the dashboard reads it on page load.

Run manually:   python3 check_bot_health.py
Cron (every 30m): */30 * * * * cd $HOME/Documents/bot && python3 check_bot_health.py >> health.log 2>&1
"""

import os
import json
import re
import subprocess
from datetime import datetime
from pathlib import Path

# ── Paths ──────────────────────────────────────────────────────────────────
BOT_DIR    = Path(os.path.expanduser("~/Documents/bot"))
TRADE_LOG  = BOT_DIR / "datastore" / "trades" / "trades.log"
TRAIN_LOG  = BOT_DIR / "train.log"
MODELS_DIR = BOT_DIR / "datastore" / "models" / "market"
HEALTH_JS  = BOT_DIR / "health_data.js"
HEALTH_LOG = BOT_DIR / "datastore" / "health" / "health.log"

# ── Token registry — imported from single source of truth ─────
# Adding a new token: update tokens_config.py only.
from tokens_config import TRADEABLE_SYMBOLS as TOKENS

# ── Helpers ────────────────────────────────────────────────────────────────
def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

def ts_prefix():
    return f"[{now_str()}]"


# ══════════════════════════════════════════════════════════════
#  CHECKS
# ══════════════════════════════════════════════════════════════

def check_process():
    """Is simplebot.py running?
    First checks watcher_state.json (authoritative when bot_watcher.py is used).
    Falls back to pgrep for direct simplebot.py launches.
    """
    import json as _json
    watcher_state = BOT_DIR / "watcher_state.json"
    try:
        with open(watcher_state) as f:
            ws = _json.load(f)
        status = ws.get("status", "")
        pid    = ws.get("pid")
        if status == "running" and pid:
            # Verify PID is actually alive
            try:
                import os as _os
                _os.kill(int(pid), 0)   # signal 0 = check existence only
                return True
            except (ProcessLookupError, PermissionError):
                return False   # PID gone
        return False
    except (FileNotFoundError, Exception):
        pass
    # Fallback: pgrep (used when running simplebot.py directly without watcher)
    try:
        r = subprocess.run(["pgrep", "-f", "simplebot.py"],
                           capture_output=True, text=True)
        return r.returncode == 0
    except Exception:
        return False


def check_log_freshness():
    """Returns (age_seconds, error_string_or_None)."""
    if not TRADE_LOG.exists():
        return None, "Trade log not found — bot may never have run"
    age = (datetime.now() - datetime.fromtimestamp(TRADE_LOG.stat().st_mtime)).total_seconds()
    return int(age), None


def read_recent_log(n=300):
    """Last N lines of trade log as a list."""
    if not TRADE_LOG.exists():
        return []
    try:
        with open(TRADE_LOG, errors="replace") as f:
            return f.readlines()[-n:]
    except Exception:
        return []


def check_models():
    """
    Returns dict: sym -> "ensemble" | "bootstrap" | "none"
    Also returns model file mtimes for freshness display.
    """
    result = {}
    for sym in TOKENS:
        ens_path = MODELS_DIR / f"{sym}_model.pkl"
        bt_path  = MODELS_DIR / f"{sym}_bootstrap.pkl"
        if ens_path.exists():
            age_days = (datetime.now() - datetime.fromtimestamp(ens_path.stat().st_mtime)).days
            result[sym] = {"type": "ensemble", "age_days": age_days}
        elif bt_path.exists():
            age_days = (datetime.now() - datetime.fromtimestamp(bt_path.stat().st_mtime)).days
            result[sym] = {"type": "bootstrap", "age_days": age_days}
        else:
            result[sym] = {"type": "none", "age_days": None}
    return result


def check_train_log():
    """Parse train.log for last run status."""
    if not TRAIN_LOG.exists():
        return {"status": "no_log", "last_run": None, "snippet": []}
    try:
        with open(TRAIN_LOG, errors="replace") as f:
            lines = f.readlines()
        tail = lines[-40:]
        errors = [l.strip() for l in tail
                  if re.search(r'error|traceback|exception', l, re.I)]
        # Try to find last timestamp
        last_ts = None
        for l in reversed(tail):
            m = re.search(r'\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}', l)
            if m:
                last_ts = m.group(0)
                break
        return {
            "status": "error" if errors else "ok",
            "last_run": last_ts,
            "snippet": [l.strip() for l in tail[-5:]],
            "errors": errors[:3],
        }
    except Exception as e:
        return {"status": "error", "last_run": None, "snippet": [], "errors": [str(e)]}


def detect_issues(lines):
    """Scan recent log lines for known problem patterns."""
    issues   = []
    errors   = []
    warnings = []

    for line in lines:
        stripped = line.strip()
        if "❌" in line or re.search(r'\bERROR\b', line, re.I):
            errors.append(stripped)
        if "⚠️" in line or re.search(r'\bWARN\b', line, re.I):
            warnings.append(stripped)

    # ── Dust recovery loop ─────────────────────────────────────
    dust_counts = {}
    for line in lines:
        if "Dust recovery" in line or "DUST_SELL" in line:
            m = re.search(r'\b([A-Z]{2,7})\b', line)
            if m:
                sym = m.group(1)
                dust_counts[sym] = dust_counts.get(sym, 0) + 1
    for sym, cnt in dust_counts.items():
        if cnt >= 3:
            issues.append({
                "severity": "critical", "type": "dust_loop",
                "msg": f"{sym} dust recovery fired {cnt}x — likely buy/sell loop burning fees"
            })

    # ── API auth / key errors ──────────────────────────────────
    auth_errs = [l for l in errors
                 if re.search(r'auth|signature|invalid key|api-key|-1021|-2014', l, re.I)]
    if len(auth_errs) >= 3:
        issues.append({
            "severity": "critical", "type": "api_auth",
            "msg": f"API auth errors ({len(auth_errs)} occurrences) — check API keys / clock sync"
        })

    # ── Network / connectivity ─────────────────────────────────
    net_errs = [l for l in errors
                if re.search(r'connect|timeout|network|connection refused|reset', l, re.I)]
    if len(net_errs) >= 5:
        issues.append({
            "severity": "warning", "type": "connectivity",
            "msg": f"Network errors ({len(net_errs)}) — check internet connection"
        })

    # ── Bootstrap training failures ────────────────────────────
    bt_fails = [l for l in lines
                if re.search(r'bootstrap training failed|EQuery:Unknown asset', l, re.I)]
    if bt_fails:
        syms = set()
        for l in bt_fails:
            m = re.search(r'for\s+(\w+)', l, re.I)
            if m:
                syms.add(m.group(1).upper())
        issues.append({
            "severity": "warning", "type": "bootstrap_fail",
            "msg": f"Bootstrap DT training failed for: {', '.join(sorted(syms)) or 'unknown symbol'}"
        })

    # ── Insufficient balance ───────────────────────────────────
    insuf = [l for l in errors
             if re.search(r'insufficient|balance.*error|not enough', l, re.I)]
    if insuf:
        issues.append({
            "severity": "warning", "type": "low_balance",
            "msg": "Insufficient balance errors — check USDT balance on Binance.US"
        })

    # ── Rate limit / IP ban ────────────────────────────────────
    rate = [l for l in errors
            if re.search(r'rate limit|too many requests|418|429|-1003', l, re.I)]
    if rate:
        issues.append({
            "severity": "warning", "type": "rate_limit",
            "msg": f"Rate limit / IP ban detected ({len(rate)} hits) — bot is pausing automatically"
        })

    # ── Model not found (no model at all) ─────────────────────
    no_model = [l for l in lines if "no ML model yet" in l or "no model" in l.lower()]
    if len(no_model) >= 10:
        issues.append({
            "severity": "warning", "type": "no_model",
            "msg": f"Many 'no model' messages ({len(no_model)}) — run bootstrap_model.py all"
        })

    # ── Repeated BTC crash pauses ─────────────────────────────
    btc_pauses = [l for l in lines if "BTC_CRASH" in l or "BTC crash" in l]
    if len(btc_pauses) >= 5:
        issues.append({
            "severity": "info", "type": "btc_crash_gate",
            "msg": f"BTC crash gate active ({len(btc_pauses)} pauses) — buys blocked, holding positions"
        })

    return issues, errors[-15:], warnings[-15:]


def extract_recent_trades(lines):
    """Pull last 10 BUY/SELL events from log."""
    trades = []
    for line in lines:
        if re.search(r'💰 BUY|📈 SELL|SELL.*gain=|STOP.LOSS|TIMEOUT', line):
            trades.append(line.strip())
    return trades[-10:]


def extract_cycle_info(lines):
    """Get latest cycle number and per-token RSI/price snapshot."""
    cycle = None
    snapshot = []
    for line in reversed(lines):
        m = re.search(r'Cycle\s+(\d+)', line)
        if m and cycle is None:
            cycle = int(m.group(1))
        m2 = re.search(r'(\w{2,6})\s+\$[\d,.]+\s+RSI=([\d.]+)', line)
        if m2:
            snapshot.append({"sym": m2.group(1), "rsi": float(m2.group(2))})
        if cycle and len(snapshot) >= 4:
            break
    return cycle, snapshot[:8]


# ══════════════════════════════════════════════════════════════
#  MAIN
# ══════════════════════════════════════════════════════════════

def main():
    print(f"{ts_prefix()} 🔍 Running SimpleBot health check...")

    report = {
        "generated_at": now_str(),
        "bot_running": False,
        "log_age_sec": None,
        "log_status": "ok",
        "overall": "healthy",
        "issues": [],
        "errors": [],
        "warnings": [],
        "recent_trades": [],
        "models": {},
        "train_log": {},
        "cycle": None,
        "snapshot": [],
    }

    # 1 — Process check
    report["bot_running"] = check_process()
    if not report["bot_running"]:
        report["issues"].append({
            "severity": "critical", "type": "process_down",
            "msg": "simplebot.py process not found — bot is not running"
        })

    # 2 — Log freshness
    age, err = check_log_freshness()
    if err:
        report["log_status"] = "missing"
        report["issues"].append({"severity": "critical", "type": "no_log", "msg": err})
    elif age > 600:   # > 10 min stale
        report["log_status"] = "stale"
        report["log_age_sec"] = age
        report["issues"].append({
            "severity": "critical", "type": "stale_log",
            "msg": f"Log not updated for {age // 60:.0f} min — bot may be stuck or crashed"
        })
    else:
        report["log_age_sec"] = age

    # 3 — Parse recent log
    lines = read_recent_log(300)
    issues, errors, warnings = detect_issues(lines)
    report["issues"].extend(issues)
    report["errors"]   = errors
    report["warnings"] = warnings
    report["recent_trades"] = extract_recent_trades(lines)
    report["cycle"], report["snapshot"] = extract_cycle_info(lines)

    # 4 — Models
    report["models"] = check_models()

    # 5 — Training log
    report["train_log"] = check_train_log()
    if report["train_log"]["status"] == "error":
        report["issues"].append({
            "severity": "warning", "type": "train_error",
            "msg": "Last cron training run had errors — check train.log"
        })

    # 6 — Overall health score
    crits = sum(1 for i in report["issues"] if i["severity"] == "critical")
    warns = sum(1 for i in report["issues"] if i["severity"] == "warning")
    if crits:
        report["overall"] = "critical"
    elif warns or not report["bot_running"]:
        report["overall"] = "warning"
    else:
        report["overall"] = "healthy"

    # 7 — Write health_data.js (dashboard reads this on load)
    js = (
        "/* Auto-generated by check_bot_health.py — do not edit manually */\n"
        f"window.HEALTH_DATA = {json.dumps(report, indent=2)};\n"
    )
    HEALTH_JS.write_text(js)

    # 8 — Append to health log
    os.makedirs(HEALTH_LOG.parent, exist_ok=True)
    icon = {"healthy": "✅", "warning": "⚠️", "critical": "❌"}.get(report["overall"], "?")
    with open(HEALTH_LOG, "a") as f:
        f.write(
            f"\n{ts_prefix()} {icon} {report['overall'].upper()} "
            f"| bot={'running' if report['bot_running'] else 'STOPPED'} "
            f"| issues={len(report['issues'])} "
            f"| log_age={report['log_age_sec']}s\n"
        )
        for iss in report["issues"]:
            f.write(f"  [{iss['severity'].upper()}] {iss['msg']}\n")

    print(
        f"{ts_prefix()} {icon} {report['overall'].upper()} "
        f"| bot={'running' if report['bot_running'] else 'STOPPED'} "
        f"| issues={len(report['issues'])} "
        f"| written: health_data.js"
    )


if __name__ == "__main__":
    main()
