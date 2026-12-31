"""
backtest.py — SimpleBot Backtest Engine  v1.0
══════════════════════════════════════════════
Replays historical hourly candles, simulates the bot's buy/sell logic,
and reports P&L, win rate, drawdown, and trade log.

Uses the SAME feature engineering and ML models as the live bot.
Order book / trade flow are not available in historical data —
those gates are bypassed in backtest mode.

Usage:
    python3 backtest.py                  # all tokens, last 90 days
    python3 backtest.py XRP              # single token
    python3 backtest.py XRP 180          # single token, 180 days
    python3 backtest.py all 365          # all tokens, 1 year
    python3 backtest.py --html           # save HTML report

Requirements:
    pip3 install xgboost scikit-learn pandas numpy requests --break-system-packages
"""
import os, sys, json, pickle, math
import numpy as np
import pandas as pd
from datetime import datetime, timedelta

# ── Paths ─────────────────────────────────────────────────────
_BOT_DIR   = os.path.dirname(os.path.abspath(__file__))
_DS_DIR    = os.path.join(_BOT_DIR, "datastore")
MODELS_DIR = os.path.join(_DS_DIR, "models", "market")
DATA_DIR   = os.path.join(_BOT_DIR, "data")

# ── Args ──────────────────────────────────────────────────────
_args      = [a for a in sys.argv[1:] if not a.startswith("--")]
_flags     = [a for a in sys.argv[1:] if a.startswith("--")]
SAVE_HTML  = "--html" in _flags
TARGET_SYM = _args[0].upper() if _args else "ALL"
DAYS_BACK  = int(_args[1]) if len(_args) > 1 else 90

# ── Sim config ────────────────────────────────────────────────
FEE_RATE       = 0.001    # 0.1% per side (Binance.US taker)
TRADE_USD      = 50.0     # per-trade position size
SELL_PCT       = 2.5      # take-profit % above buy
STOP_LOSS_PCT  = 4.0      # crash stop-loss % below buy (only with daily buffer)
MAX_HOLD_HOURS = 72       # force-exit after 3 days (mirrors live bot timeout)
RSI_BUY_MAX    = 65       # don't buy into overbought
ML_CONF_MIN    = 0.50     # min ensemble agreement fraction for ML buy signal

# ── Token registry — imported from single source of truth ─────
# Adding a new token: update tokens_config.py only.
from tokens_config import KRAKEN_TOKENS as TOKENS, ML_THRESHOLDS

# buy_dip thresholds for backtest — use ml_buy_threshold as proxy
TOKEN_BUY_DIP = {sym: v["buy"] for sym, v in ML_THRESHOLDS.items()}

# ── Logging ───────────────────────────────────────────────────
def log(msg):
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}")

# ══════════════════════════════════════════════════════════════
#  DATA
# ══════════════════════════════════════════════════════════════
def load_candles(sym, days=90):
    """Load candles from local data/ CSV or fetch from Kraken."""
    import requests as req, time as _t

    path = os.path.join(DATA_DIR, f"{sym}_1h.csv")
    if os.path.exists(path):
        df = pd.read_csv(path)
        df["time"] = pd.to_datetime(df["time"])
        cutoff = pd.Timestamp.now() - pd.Timedelta(days=days)
        df = df[df["time"] >= cutoff].reset_index(drop=True)
        if len(df) >= days * 12:   # at least 50% coverage
            log(f"  📂 {sym}: {len(df)} candles from local CSV")
            return df[["time","open","high","low","close","volume"]].copy()

    # Fetch from Kraken public API
    pair = TOKENS.get(sym, f"{sym}USD")
    log(f"  📥 {sym}: fetching from Kraken (pair={pair})...")
    url    = "https://api.kraken.com/0/public/OHLC"
    frames = []
    since  = None
    for _ in range(4):
        params = {"pair": pair, "interval": 60}
        if since:
            params["since"] = since
        try:
            r = req.get(url, params=params, timeout=15)
            r.raise_for_status()
            result   = r.json()
            data_key = [k for k in result["result"] if k != "last"][0]
            candles  = result["result"][data_key]
            since    = result["result"]["last"]
            if not candles:
                break
            batch = pd.DataFrame(candles, columns=[
                "time","open","high","low","close","vwap","volume","count"
            ])
            frames.append(batch)
            _t.sleep(0.5)
        except Exception as e:
            log(f"  ⚠️  Kraken fetch error: {e}")
            break

    if not frames:
        return None

    df = pd.concat(frames, ignore_index=True)
    df = df.drop_duplicates("time").sort_values("time").reset_index(drop=True)
    df["time"]   = pd.to_datetime(df["time"].astype(int), unit="s")
    for col in ("open","high","low","close","volume"):
        df[col] = df[col].astype(float)

    cutoff = pd.Timestamp.now() - pd.Timedelta(days=days)
    df = df[df["time"] >= cutoff].reset_index(drop=True)
    log(f"  ✅ {sym}: {len(df)} candles fetched")
    return df[["time","open","high","low","close","volume"]].copy()

# ══════════════════════════════════════════════════════════════
#  FEATURE ENGINEERING (mirrors train_model.py exactly)
# ══════════════════════════════════════════════════════════════
FEATURE_COLS = [
    "rsi","stoch_rsi","macd","macd_signal","macd_hist","ema_cross",
    "bb_pos","atr_pct","vol_ratio","vol_trend",
    "mom_1","mom_3","mom_6","mom_12","dist_high","dist_low",
    "body_size","upper_wick","lower_wick",
]

def add_features(df):
    close = df["close"]
    high  = df["high"]
    low   = df["low"]
    vol   = df["volume"]

    delta = close.diff()
    gain  = delta.clip(lower=0)
    loss  = -delta.clip(upper=0)
    avg_g = gain.ewm(com=13, adjust=False).mean()
    avg_l = loss.ewm(com=13, adjust=False).mean()
    rs    = avg_g / avg_l.replace(0, np.nan)
    df["rsi"] = 100 - (100 / (1 + rs))

    rsi_min = df["rsi"].rolling(14).min()
    rsi_max = df["rsi"].rolling(14).max()
    df["stoch_rsi"] = ((df["rsi"] - rsi_min) / (rsi_max - rsi_min).replace(0, np.nan)) * 100

    ema12       = close.ewm(span=12, adjust=False).mean()
    ema26       = close.ewm(span=26, adjust=False).mean()
    macd_line   = ema12 - ema26
    signal_line = macd_line.ewm(span=9, adjust=False).mean()
    df["macd"]        = macd_line
    df["macd_signal"] = signal_line
    df["macd_hist"]   = macd_line - signal_line

    df["ema9"]      = close.ewm(span=9,  adjust=False).mean()
    df["ema21"]     = close.ewm(span=21, adjust=False).mean()
    df["ema_cross"] = (df["ema9"] - df["ema21"]) / df["ema21"] * 100

    sma20        = close.rolling(20).mean()
    std20        = close.rolling(20).std()
    upper_bb     = sma20 + 2 * std20
    lower_bb     = sma20 - 2 * std20
    df["bb_pos"] = (close - lower_bb) / (upper_bb - lower_bb).replace(0, np.nan)

    tr = pd.concat([
        high - low,
        (high - close.shift()).abs(),
        (low  - close.shift()).abs()
    ], axis=1).max(axis=1)
    df["atr"]     = tr.rolling(14).mean()
    df["atr_pct"] = df["atr"] / close * 100

    df["vol_ratio"] = vol / vol.rolling(20).mean()
    df["vol_trend"] = (vol.ewm(span=5, adjust=False).mean() /
                       vol.ewm(span=20, adjust=False).mean())

    df["mom_1"]  = close.pct_change(1)  * 100
    df["mom_3"]  = close.pct_change(3)  * 100
    df["mom_6"]  = close.pct_change(6)  * 100
    df["mom_12"] = close.pct_change(12) * 100

    df["dist_high"] = (close - close.rolling(24).max()) / close * 100
    df["dist_low"]  = (close - close.rolling(24).min()) / close * 100

    df["body_size"]  = (df["close"] - df["open"]).abs() / df["open"] * 100
    df["upper_wick"] = (df["high"] - df[["close","open"]].max(axis=1)) / df["open"] * 100
    df["lower_wick"] = (df[["close","open"]].min(axis=1) - df["low"]) / df["open"] * 100

    return df

# ══════════════════════════════════════════════════════════════
#  MODEL LOADING
# ══════════════════════════════════════════════════════════════
def load_model(sym):
    path = os.path.join(MODELS_DIR, f"{sym}_model.pkl")
    if not os.path.exists(path):
        return None
    try:
        with open(path, "rb") as f:
            data = pickle.load(f)
        return data
    except Exception as e:
        log(f"  ⚠️  Could not load model for {sym}: {e}")
        return None

def ensemble_predict(model_data, X_row):
    """
    Run ensemble vote. Returns (label_int, conf) where conf = agreement fraction.
    label: 0=SELL, 1=HOLD, 2=BUY
    """
    from collections import Counter
    votes = []
    for key in ("xgb", "rf", "gb"):
        m = model_data.get(key)
        if m is not None:
            votes.append(int(m.predict(X_row)[0]))
    if not votes:
        m = model_data.get("model")
        if m is None:
            return 1, 0.0
        pred  = int(m.predict(X_row)[0])
        proba = m.predict_proba(X_row)[0]
        return pred, float(max(proba))

    counts    = Counter(votes)
    max_count = max(counts.values())
    winners   = [v for v, c in counts.items() if c == max_count]
    winner    = votes[0] if votes[0] in winners else winners[0]
    conf      = counts[winner] / len(votes)
    return winner, conf

# ══════════════════════════════════════════════════════════════
#  RSI helper
# ══════════════════════════════════════════════════════════════
def compute_rsi_series(close, window=14):
    delta = close.diff()
    gain  = delta.clip(lower=0).ewm(com=window-1, adjust=False).mean()
    loss  = (-delta.clip(upper=0)).ewm(com=window-1, adjust=False).mean()
    rs    = gain / loss.replace(0, np.nan)
    return 100 - (100 / (1 + rs))

# ══════════════════════════════════════════════════════════════
#  BACKTEST CORE — one token
# ══════════════════════════════════════════════════════════════
def backtest_token(sym, df, model_data):
    """
    Simulate the bot's buy/sell decisions on historical candles.
    Returns list of trade dicts.
    """
    df = df.copy().reset_index(drop=True)
    df = add_features(df)
    df["rsi_val"] = compute_rsi_series(df["close"])
    df = df.dropna().reset_index(drop=True)

    feat_cols = (model_data["meta"]["feature_cols"]
                 if model_data else FEATURE_COLS)

    trades        = []
    position      = None   # {buy_idx, buy_price, buy_time}
    daily_profit  = {}     # date → cumulative $P&L
    buy_dip_pct   = TOKEN_BUY_DIP.get(sym, 2.0)

    for i in range(30, len(df)):
        row   = df.iloc[i]
        price = row["close"]
        ts    = row["time"]
        rsi   = row["rsi_val"]

        # ── SELL CHECK ──────────────────────────────────────────
        if position is not None:
            buy_price  = position["buy_price"]
            buy_idx    = position["buy_idx"]
            hours_held = i - buy_idx

            gain_pct = (price - buy_price) / buy_price * 100
            net_pct  = gain_pct - FEE_RATE * 2 * 100

            # Take-profit
            hit_tp = gain_pct >= SELL_PCT
            # Timeout exit
            hit_timeout = hours_held >= MAX_HOLD_HOURS
            # Stop-loss: only if daily P&L buffer exists
            today       = ts.date()
            day_profit  = daily_profit.get(today, 0.0)
            hit_sl      = (gain_pct <= -STOP_LOSS_PCT and day_profit > 0)

            if hit_tp or hit_timeout or hit_sl:
                exit_reason = ("TP" if hit_tp else
                               "SL" if hit_sl else "TIMEOUT")
                sell_proceeds = TRADE_USD * (1 + gain_pct / 100) * (1 - FEE_RATE)
                net_usd       = sell_proceeds - TRADE_USD * (1 + FEE_RATE)
                result        = "WIN" if net_usd > 0 else "LOSS"

                daily_profit[today] = daily_profit.get(today, 0.0) + net_usd

                trades.append({
                    "sym":        sym,
                    "buy_time":   position["buy_time"].isoformat(),
                    "sell_time":  ts.isoformat(),
                    "buy_price":  round(buy_price, 6),
                    "sell_price": round(price, 6),
                    "gain_pct":   round(gain_pct, 3),
                    "net_pct":    round(net_pct, 3),
                    "net_usd":    round(net_usd, 4),
                    "hours_held": hours_held,
                    "result":     result,
                    "exit":       exit_reason,
                    "rsi_buy":    round(position["rsi"], 2),
                    "signal":     position["signal"],
                })
                position = None
                continue

        # ── BUY CHECK ───────────────────────────────────────────
        if position is not None:
            continue   # already holding

        # RSI gate
        if rsi > RSI_BUY_MAX or rsi < 5:
            continue

        # Dip check (rule-based fallback signal)
        window   = df["close"].iloc[max(0, i-24):i]
        rec_high = window.max() if len(window) > 0 else price
        dip_pct  = (rec_high - price) / rec_high * 100
        rule_signal = dip_pct >= buy_dip_pct

        # ML prediction
        ml_label = 1   # default HOLD
        ml_conf  = 0.0
        if model_data:
            try:
                X = pd.DataFrame([{c: row.get(c, 0) for c in feat_cols}])
                ml_label, ml_conf = ensemble_predict(model_data, X)
            except Exception:
                pass

        # Decision (mirrors simplebot.py ML-first logic)
        buy = False
        signal_str = "none"
        if model_data:
            if ml_label == 2 and ml_conf >= ML_CONF_MIN:
                buy        = True
                signal_str = f"ml_ens(conf={ml_conf:.2f})"
        else:
            if rule_signal:
                buy        = True
                signal_str = f"rule(dip={dip_pct:.1f}%)"

        if buy:
            position = {
                "buy_idx":   i,
                "buy_price": price,
                "buy_time":  ts,
                "rsi":       rsi,
                "signal":    signal_str,
            }

    # Close any open position at end of data (mark-to-market)
    if position is not None:
        last_price = df["close"].iloc[-1]
        gain_pct   = (last_price - position["buy_price"]) / position["buy_price"] * 100
        net_usd    = TRADE_USD * gain_pct / 100 - FEE_RATE * 2 * TRADE_USD
        trades.append({
            "sym":        sym,
            "buy_time":   position["buy_time"].isoformat(),
            "sell_time":  df["time"].iloc[-1].isoformat(),
            "buy_price":  round(position["buy_price"], 6),
            "sell_price": round(last_price, 6),
            "gain_pct":   round(gain_pct, 3),
            "net_pct":    round(gain_pct - FEE_RATE * 2 * 100, 3),
            "net_usd":    round(net_usd, 4),
            "hours_held": len(df) - 1 - position["buy_idx"],
            "result":     "OPEN",
            "exit":       "END_OF_DATA",
            "rsi_buy":    round(position["rsi"], 2),
            "signal":     position["signal"],
        })

    return trades

# ══════════════════════════════════════════════════════════════
#  METRICS
# ══════════════════════════════════════════════════════════════
def compute_metrics(trades):
    if not trades:
        return {}

    closed = [t for t in trades if t["result"] != "OPEN"]
    wins   = [t for t in closed if t["result"] == "WIN"]
    losses = [t for t in closed if t["result"] == "LOSS"]

    total_usd   = sum(t["net_usd"] for t in closed)
    win_rate    = len(wins) / len(closed) * 100 if closed else 0
    avg_gain    = np.mean([t["gain_pct"] for t in wins])   if wins   else 0
    avg_loss    = np.mean([t["gain_pct"] for t in losses]) if losses else 0
    avg_hold    = np.mean([t["hours_held"] for t in closed]) if closed else 0
    profit_fac  = (sum(t["net_usd"] for t in wins) /
                   abs(sum(t["net_usd"] for t in losses)) + 1e-9) if losses else float("inf")

    # Max drawdown on running P&L curve
    cum_pnl = np.cumsum([t["net_usd"] for t in closed])
    peak    = np.maximum.accumulate(cum_pnl)
    dd      = cum_pnl - peak
    max_dd  = float(dd.min()) if len(dd) > 0 else 0.0

    return {
        "trades":      len(closed),
        "wins":        len(wins),
        "losses":      len(losses),
        "win_rate":    round(win_rate, 1),
        "total_usd":   round(total_usd, 2),
        "avg_gain":    round(avg_gain, 2),
        "avg_loss":    round(avg_loss, 2),
        "avg_hold_h":  round(avg_hold, 1),
        "profit_fac":  round(profit_fac, 2),
        "max_drawdown":round(max_dd, 2),
    }

# ══════════════════════════════════════════════════════════════
#  HTML REPORT
# ══════════════════════════════════════════════════════════════
def save_html_report(all_trades, all_metrics, days):
    rows_html = ""
    for t in sorted(all_trades, key=lambda x: x["buy_time"], reverse=True)[:200]:
        color = ("#2ecc71" if t["result"] == "WIN" else
                 "#e74c3c" if t["result"] == "LOSS" else "#f39c12")
        rows_html += f"""<tr>
            <td>{t['sym']}</td>
            <td>{t['buy_time'][:16]}</td>
            <td>{t['sell_time'][:16]}</td>
            <td>${t['buy_price']:.4f}</td>
            <td>${t['sell_price']:.4f}</td>
            <td style="color:{color}">{t['gain_pct']:+.2f}%</td>
            <td style="color:{color}">${t['net_usd']:+.2f}</td>
            <td>{t['hours_held']}h</td>
            <td style="color:{color}">{t['result']}</td>
            <td>{t['exit']}</td>
            <td>{t['signal']}</td>
        </tr>"""

    summary_html = ""
    grand_usd = 0
    for sym, m in sorted(all_metrics.items()):
        if not m:
            continue
        grand_usd += m.get("total_usd", 0)
        color = "#2ecc71" if m.get("total_usd", 0) >= 0 else "#e74c3c"
        summary_html += f"""<tr>
            <td><b>{sym}</b></td>
            <td>{m['trades']}</td>
            <td>{m['wins']} / {m['losses']}</td>
            <td>{m['win_rate']}%</td>
            <td style="color:{color}">${m['total_usd']:+.2f}</td>
            <td>{m['avg_gain']:+.2f}%</td>
            <td>{m['avg_loss']:+.2f}%</td>
            <td>{m['avg_hold_h']}h</td>
            <td>{m['profit_fac']:.2f}x</td>
            <td>${m['max_drawdown']:.2f}</td>
        </tr>"""

    grand_color = "#2ecc71" if grand_usd >= 0 else "#e74c3c"
    now = datetime.now().strftime("%Y-%m-%d %H:%M")

    html = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>SimpleBot Backtest — {days}d</title>
<style>
  body {{ font-family: -apple-system, sans-serif; background:#0d1117; color:#c9d1d9; margin:0; padding:20px; }}
  h1 {{ color:#58a6ff; }}
  h2 {{ color:#8b949e; font-size:14px; font-weight:normal; margin-top:0; }}
  .grand {{ color:{grand_color}; font-size:28px; font-weight:bold; }}
  table {{ border-collapse:collapse; width:100%; margin:20px 0; font-size:13px; }}
  th {{ background:#161b22; color:#8b949e; padding:8px 10px; text-align:left; border-bottom:1px solid #30363d; }}
  td {{ padding:6px 10px; border-bottom:1px solid #21262d; }}
  tr:hover td {{ background:#161b22; }}
  .card {{ background:#161b22; border:1px solid #30363d; border-radius:8px; padding:16px; margin-bottom:20px; }}
</style>
</head>
<body>
<h1>📊 SimpleBot Backtest Report</h1>
<h2>Generated {now} · Last {days} days · ${TRADE_USD:.0f}/trade · {FEE_RATE*100:.1f}% fee</h2>

<div class="card">
  <div style="color:#8b949e;font-size:13px">Total P&amp;L (all tokens)</div>
  <div class="grand">${grand_usd:+.2f}</div>
</div>

<div class="card">
<h3 style="color:#58a6ff;margin-top:0">Per-Token Summary</h3>
<table>
<tr><th>Token</th><th>Trades</th><th>W/L</th><th>Win%</th>
<th>Net P&amp;L</th><th>Avg Win</th><th>Avg Loss</th>
<th>Avg Hold</th><th>Profit Factor</th><th>Max DD</th></tr>
{summary_html}
</table>
</div>

<div class="card">
<h3 style="color:#58a6ff;margin-top:0">Trade Log (last 200)</h3>
<table>
<tr><th>Token</th><th>Buy Time</th><th>Sell Time</th>
<th>Buy $</th><th>Sell $</th><th>Gain%</th><th>Net $</th>
<th>Held</th><th>Result</th><th>Exit</th><th>Signal</th></tr>
{rows_html}
</table>
</div>
</body>
</html>"""

    out = os.path.join(_DS_DIR, "reports", "backtest_report.html")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w") as f:
        f.write(html)
    log(f"  📄 HTML report → {out}")
    return out

# ══════════════════════════════════════════════════════════════
#  MAIN
# ══════════════════════════════════════════════════════════════
def main():
    log(f"🔬 SimpleBot Backtest Engine v1.0")
    log(f"   Mode: {'ALL tokens' if TARGET_SYM == 'ALL' else TARGET_SYM} · {DAYS_BACK} days · ${TRADE_USD}/trade")
    log(f"   TP: +{SELL_PCT}%  SL: -{STOP_LOSS_PCT}%  MaxHold: {MAX_HOLD_HOURS}h\n")

    syms = list(TOKENS.keys()) if TARGET_SYM == "ALL" else [TARGET_SYM]

    all_trades  = []
    all_metrics = {}

    for sym in syms:
        log(f"━━━ {sym} ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")

        df = load_candles(sym, DAYS_BACK)
        if df is None or len(df) < 50:
            log(f"  ⚠️  Not enough candles for {sym} — skipping")
            continue

        model_data = load_model(sym)
        if model_data:
            is_ens = model_data.get("xgb") is not None
            log(f"  🧠 Model: {'ensemble (XGB+RF+GB)' if is_ens else 'single XGB'} "
                f"acc={model_data['meta']['accuracy']*100:.1f}%")
        else:
            log(f"  ℹ️  No model — rule-based fallback (dip buy)")

        trades = backtest_token(sym, df, model_data)
        m      = compute_metrics(trades)
        all_trades.extend(trades)
        all_metrics[sym] = m

        if m:
            sign = "+" if m["total_usd"] >= 0 else ""
            log(f"  📊 {m['trades']} trades | {m['win_rate']}% win rate | "
                f"P&L: {sign}${m['total_usd']} | "
                f"AvgGain:{m['avg_gain']:+.2f}% AvgLoss:{m['avg_loss']:+.2f}% | "
                f"MaxDD:${m['max_drawdown']:.2f} | PF:{m['profit_fac']:.2f}x")
        else:
            log(f"  ℹ️  No closed trades in this window")

    # ── Grand total ───────────────────────────────────────────
    log("\n" + "═"*60)
    log("📋 BACKTEST SUMMARY")
    log("═"*60)
    grand_usd    = sum(m.get("total_usd", 0) for m in all_metrics.values())
    grand_trades = sum(m.get("trades", 0)    for m in all_metrics.values())
    grand_wins   = sum(m.get("wins", 0)      for m in all_metrics.values())
    grand_wr     = grand_wins / grand_trades * 100 if grand_trades else 0

    for sym, m in sorted(all_metrics.items()):
        if m:
            sign = "+" if m["total_usd"] >= 0 else ""
            log(f"  {sym:<6} {m['trades']:3d} trades  "
                f"{m['win_rate']:5.1f}% win  "
                f"P&L: {sign}${m['total_usd']:7.2f}  "
                f"PF: {m['profit_fac']:.2f}x  "
                f"MaxDD: ${m['max_drawdown']:.2f}")

    log(f"\n  TOTAL  {grand_trades} trades  {grand_wr:.1f}% win  "
        f"P&L: {'+'if grand_usd>=0 else ''}${grand_usd:.2f}")

    if SAVE_HTML or grand_trades > 0:
        save_html_report(all_trades, all_metrics, DAYS_BACK)

    # Save trade log as JSON
    out_json = os.path.join(_DS_DIR, "reports", "backtest_trades.json")
    os.makedirs(os.path.dirname(out_json), exist_ok=True)
    with open(out_json, "w") as f:
        json.dump({"generated": datetime.now().isoformat(),
                   "days": DAYS_BACK, "metrics": all_metrics,
                   "trades": all_trades}, f, indent=2)
    log(f"  📄 Trade log → {out_json}\n")


if __name__ == "__main__":
    main()
