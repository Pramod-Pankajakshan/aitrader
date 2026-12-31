"""
train_model.py — Weekly Model Trainer
═══════════════════════════════════════
Run this once a week (or anytime) to retrain the ML models.
The trading bot loads the saved models automatically.

Usage:
    python3 train_model.py          ← Binance.US (default)
    python3 train_model.py G        ← Gemini

Schedule (Mac):
    crontab -e
    0 2 * * 0  cd /path/to/bot && python3 train_model.py >> train.log 2>&1
    (runs every Sunday at 2am)

Requirements:
    pip3 install xgboost scikit-learn pandas numpy requests --break-system-packages
"""
import os, sys, json, pickle, subprocess, requests
import numpy as np
import pandas as pd
from datetime import datetime

# ══════════════════════════════════════════════════════════════
#  EXCHANGE SELECTION
# ══════════════════════════════════════════════════════════════
_arg      = sys.argv[1].upper() if len(sys.argv) > 1 else "B"
EXCHANGE  = "G" if _arg == "G" else "B"
SUBFOLDER = "gemini" if EXCHANGE == "G" else "binance"
EXCH_NAME = "Gemini" if EXCHANGE == "G" else "Binance.US"
FEE_RATE  = 0.012 if EXCHANGE == "G" else 0.001

_TRAINER_DIR = os.path.dirname(os.path.abspath(__file__))
_BOT_DIR     = os.path.dirname(_TRAINER_DIR)          # one level up = simplebot/
RUNTIME_DIR  = os.path.join(_BOT_DIR, SUBFOLDER)      # simplebot/binance/ or gemini/
TRADES_CSV   = os.path.join(RUNTIME_DIR, "trades_export.csv")
DUMP_SCRIPT  = os.path.join(_TRAINER_DIR, "dump_trades.py")

# ══════════════════════════════════════════════════════════════
#  CONFIG
# ══════════════════════════════════════════════════════════════
MODELS_DIR = os.path.join(_TRAINER_DIR, "models")     # trainer/models/
DATA_DIR   = os.path.join(_TRAINER_DIR, "data")       # trainer/data/

TOKENS = {
    "BTC":  "XBTUSD",
    "ETH":  "ETHUSD",
    "XRP":  "XRPUSD",
    "SOL":  "SOLUSD",
    "DOGE": "XDGUSD",
    "ADA":  "ADAUSD",
    "XLM":  "XLMUSD",
    "HBAR": "HBARUSD",
}

LABEL_LOOKAHEAD = 6
CANDLE_INTERVAL = 60
CANDLES_TO_PULL = 720

TOKEN_THRESHOLDS = {
    "BTC":  {"buy": 0.8, "sell": 0.6},
    "ETH":  {"buy": 1.0, "sell": 0.7},
    "XRP":  {"buy": 1.2, "sell": 0.8},
    "SOL":  {"buy": 1.2, "sell": 0.8},
    "DOGE": {"buy": 1.5, "sell": 1.0},
    "ADA":  {"buy": 1.5, "sell": 1.0},
    "XLM":  {"buy": 1.5, "sell": 1.0},
    "HBAR": {"buy": 1.5, "sell": 1.0},
}

# Real trade samples get this weight multiplier over synthetic labels
TRADE_SAMPLE_WEIGHT = 5.0

# ══════════════════════════════════════════════════════════════
#  LOGGING
# ══════════════════════════════════════════════════════════════
def log(msg):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{ts}] {msg}")

# ══════════════════════════════════════════════════════════════
#  TRADE DATA — load real bot outcomes
# ══════════════════════════════════════════════════════════════
def ensure_trades_csv():
    """Run dump_trades.py if trades_export.csv is missing or older than 1 hour."""
    need_dump = False
    if not os.path.exists(TRADES_CSV):
        log(f"  📋 No trades export found — running dump_trades.py first...")
        need_dump = True
    else:
        age_mins = (datetime.now().timestamp() - os.path.getmtime(TRADES_CSV)) / 60
        if age_mins > 60:
            log(f"  📋 Trades export is {age_mins:.0f} min old — refreshing...")
            need_dump = True
        else:
            log(f"  📋 Trades export found ({age_mins:.0f} min old) — using it")

    if need_dump:
        if not os.path.exists(DUMP_SCRIPT):
            log(f"  ⚠️  dump_trades.py not found — skipping trade data")
            return False
        arg = "G" if EXCHANGE == "G" else ""
        result = subprocess.run(
            [sys.executable, DUMP_SCRIPT] + ([arg] if arg else []),
            capture_output=True, text=True
        )
        if result.returncode != 0:
            log(f"  ⚠️  dump_trades.py failed: {result.stderr[:200]}")
            return False
        log(f"  ✅ dump_trades.py completed")

    return os.path.exists(TRADES_CSV)

def load_trade_labels(sym, df):
    """
    Load real bot trade outcomes and map them onto candle timestamps.

    For each completed trade:
      - WIN  (gain > fee break-even): mark that candle as BUY label (2), high weight
      - LOSS                        : mark that candle as SELL label (0), high weight
      - tiny WIN (below break-even) : mark as HOLD (1), medium weight — bot sold too early

    Returns: dict of {df_index: (label, weight)}
    """
    if not os.path.exists(TRADES_CSV):
        return {}

    try:
        trades = pd.read_csv(TRADES_CSV)
    except Exception as e:
        log(f"  ⚠️  Could not read trades CSV: {e}")
        return {}

    trades = trades[trades["sym"] == sym].copy()
    trades = trades[trades["result"].isin(["WIN", "LOSS"])]
    trades = trades[trades["buy_time"].notna() & (trades["buy_time"] != "")]

    if trades.empty:
        return {}

    # Parse buy timestamps
    trades["buy_dt"] = pd.to_datetime(trades["buy_time"], errors="coerce")
    trades = trades.dropna(subset=["buy_dt"])

    overrides = {}
    matched   = 0

    for _, trade in trades.iterrows():
        buy_dt   = trade["buy_dt"]
        gain_pct = float(trade["gain_pct"]) if trade["gain_pct"] not in ("", None) else 0.0
        result   = trade["result"]

        # Find nearest candle to buy time (within 2 hours)
        time_diffs = (df["time"] - buy_dt).abs()
        nearest_idx = time_diffs.idxmin()
        if time_diffs[nearest_idx].total_seconds() > 7200:
            continue  # too far from any candle

        if result == "WIN" and gain_pct > (FEE_RATE * 2 * 100):
            label  = 2  # confirmed good BUY entry
            weight = TRADE_SAMPLE_WEIGHT
        elif result == "LOSS":
            label  = 0  # bad entry — should have been SELL/HOLD
            weight = TRADE_SAMPLE_WEIGHT
        else:
            # Win but below break-even — sold too early, but entry was ok
            label  = 1  # HOLD — entry timing was neutral
            weight = TRADE_SAMPLE_WEIGHT * 0.5

        overrides[nearest_idx] = (label, weight)
        matched += 1

    if matched:
        wins_matched  = sum(1 for i, (l, w) in overrides.items() if l == 2)
        loss_matched  = sum(1 for i, (l, w) in overrides.items() if l == 0)
        hold_matched  = sum(1 for i, (l, w) in overrides.items() if l == 1)
        log(f"  📊 Real trade labels: {matched} trades mapped → "
            f"BUY:{wins_matched} HOLD:{hold_matched} LOSS:{loss_matched} "
            f"(weight {TRADE_SAMPLE_WEIGHT}x)")

    return overrides

# ══════════════════════════════════════════════════════════════
#  DATA FETCHING
# ══════════════════════════════════════════════════════════════
def load_local_candles(sym):
    path = os.path.join(DATA_DIR, f"{sym}_1h.csv")
    if not os.path.exists(path):
        return None
    df = pd.read_csv(path)
    df["time"] = pd.to_datetime(df["time"])
    cutoff = pd.Timestamp.now() - pd.Timedelta(days=365)
    df = df[df["time"] >= cutoff].reset_index(drop=True)
    log(f"  📂 Loaded {len(df)} candles from local Binance data ({sym}_1h.csv)")
    return df[["time", "open", "high", "low", "close", "volume"]].copy()

def fetch_candles(pair, interval=CANDLE_INTERVAL, limit=CANDLES_TO_PULL):
    import time as _time
    url    = "https://api.kraken.com/0/public/OHLC"
    frames = []
    since  = None
    for _ in range(3):
        params = {"pair": pair, "interval": interval}
        if since:
            params["since"] = since
        r = requests.get(url, params=params, timeout=15)
        r.raise_for_status()
        result = r.json()
        if result.get("error"):
            raise ValueError(f"Kraken error: {result['error']}")
        data_key = [k for k in result["result"] if k != "last"][0]
        candles  = result["result"][data_key]
        since    = result["result"]["last"]
        if not candles:
            break
        batch = pd.DataFrame(candles, columns=[
            "time", "open", "high", "low", "close", "vwap", "volume", "count"
        ])
        frames.append(batch)
        _time.sleep(0.5)
    if not frames:
        raise ValueError(f"No candles returned for {pair}")
    df = pd.concat(frames, ignore_index=True)
    df = df.drop_duplicates(subset=["time"]).sort_values("time").reset_index(drop=True)
    df["time"]   = pd.to_datetime(df["time"].astype(int), unit="s")
    df["open"]   = df["open"].astype(float)
    df["high"]   = df["high"].astype(float)
    df["low"]    = df["low"].astype(float)
    df["close"]  = df["close"].astype(float)
    df["volume"] = df["volume"].astype(float)
    log(f"     Got {len(df)} candles ({df['time'].min().date()} → {df['time'].max().date()})")
    return df[["time", "open", "high", "low", "close", "volume"]].copy()

# ══════════════════════════════════════════════════════════════
#  FEATURE ENGINEERING
# ══════════════════════════════════════════════════════════════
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

    ema12        = close.ewm(span=12, adjust=False).mean()
    ema26        = close.ewm(span=26, adjust=False).mean()
    macd_line    = ema12 - ema26
    signal_line  = macd_line.ewm(span=9, adjust=False).mean()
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
    df["vol_trend"] = vol.ewm(span=5, adjust=False).mean() / vol.ewm(span=20, adjust=False).mean()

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
#  LABELING
# ══════════════════════════════════════════════════════════════
def label_data(df, sym):
    thresh   = TOKEN_THRESHOLDS[sym]
    buy_thr  = thresh["buy"]  / 100
    sell_thr = thresh["sell"] / 100
    close    = df["close"].values
    labels   = np.ones(len(close), dtype=int)

    for i in range(len(close) - LABEL_LOOKAHEAD):
        future_max = max(close[i+1 : i+1+LABEL_LOOKAHEAD])
        future_min = min(close[i+1 : i+1+LABEL_LOOKAHEAD])
        gain = (future_max - close[i]) / close[i]
        drop = (close[i] - future_min) / close[i]
        if gain >= buy_thr:
            labels[i] = 2
        elif drop >= sell_thr:
            labels[i] = 0

    df["label"] = labels
    return df

# ══════════════════════════════════════════════════════════════
#  TRAINING
# ══════════════════════════════════════════════════════════════
FEATURE_COLS = [
    "rsi", "stoch_rsi",
    "macd", "macd_signal", "macd_hist",
    "ema_cross",
    "bb_pos",
    "atr_pct",
    "vol_ratio", "vol_trend",
    "mom_1", "mom_3", "mom_6", "mom_12",
    "dist_high", "dist_low",
    "body_size", "upper_wick", "lower_wick",
]

def train_token(sym, pair, trade_overrides):
    log(f"━━━ {sym} ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")

    # 1. Load candle data
    df = load_local_candles(sym)
    if df is not None:
        log(f"  ✅ Using Binance data: {len(df)} candles")
    else:
        log(f"  📥 No local data — fetching from Kraken (~90 days)...")
        df = fetch_candles(pair)

    # 2. Features + labels
    log(f"  🔧 Computing {len(FEATURE_COLS)} features...")
    df = add_features(df)
    df = label_data(df, sym)
    df = df.dropna().reset_index(drop=True)

    counts = df["label"].value_counts().to_dict()
    log(f"     Synthetic labels — BUY:{counts.get(2,0)} HOLD:{counts.get(1,0)} SELL:{counts.get(0,0)}")

    # 3. Apply real trade label overrides with high sample weights
    base_weights = np.ones(len(df))

    real_overrides = trade_overrides.get(sym, {})
    applied = 0
    for df_idx, (label, weight) in real_overrides.items():
        if df_idx in df.index:
            df.at[df_idx, "label"] = label
            base_weights[df_idx]   = weight
            applied += 1

    if applied:
        log(f"  ✅ Applied {applied} real trade labels (weight {TRADE_SAMPLE_WEIGHT}x)")
    else:
        log(f"  ℹ️  No real trade data for {sym} yet — using synthetic labels only")

    # 4. Train/test split
    split   = int(len(df) * 0.80)
    X       = df[FEATURE_COLS]
    y       = df["label"]
    X_train, X_test = X.iloc[:split], X.iloc[split:]
    y_train, y_test = y.iloc[:split], y.iloc[split:]
    w_train         = base_weights[:split]

    # 5. Balanced class weights × real-trade weights
    log(f"  🤖 Training XGBoost on {len(X_train)} samples...")
    try:
        from xgboost import XGBClassifier
    except ImportError:
        os.system("pip3 install xgboost --break-system-packages -q")
        from xgboost import XGBClassifier
    from sklearn.utils.class_weight import compute_sample_weight

    class_weights  = compute_sample_weight("balanced", y_train)
    sample_weights = class_weights * w_train   # combine balanced + real-trade boost

    model = XGBClassifier(
        n_estimators     = 300,
        max_depth        = 5,
        learning_rate    = 0.05,
        subsample        = 0.8,
        colsample_bytree = 0.8,
        eval_metric      = "mlogloss",
        random_state     = 42,
        n_jobs           = -1,
    )
    model.fit(X_train, y_train,
              sample_weight=sample_weights,
              eval_set=[(X_test, y_test)],
              verbose=False)

    # 6. Evaluate
    from sklearn.metrics import classification_report, accuracy_score
    y_pred   = model.predict(X_test)
    accuracy = accuracy_score(y_test, y_pred)
    log(f"  📊 Test accuracy: {accuracy*100:.1f}%")

    report    = classification_report(y_test, y_pred,
                                      labels=[0, 1, 2],
                                      target_names=["SELL","HOLD","BUY"],
                                      zero_division=0,
                                      output_dict=True)
    buy_prec  = report.get("BUY",  {}).get("precision", 0)
    buy_rec   = report.get("BUY",  {}).get("recall",    0)
    sell_prec = report.get("SELL", {}).get("precision", 0)
    log(f"     BUY  precision:{buy_prec*100:.1f}%  recall:{buy_rec*100:.1f}%")
    log(f"     SELL precision:{sell_prec*100:.1f}%")

    # 7. Feature importance (top 5)
    importances = sorted(
        zip(FEATURE_COLS, model.feature_importances_),
        key=lambda x: x[1], reverse=True
    )[:5]
    log(f"  🔍 Top features: {', '.join(f'{n}({v:.3f})' for n,v in importances)}")

    # 8. Save
    os.makedirs(MODELS_DIR, exist_ok=True)
    model_path = os.path.join(MODELS_DIR, f"{sym}_model.pkl")
    meta = {
        "symbol":          sym,
        "trained_at":      datetime.now().isoformat(),
        "candles":         len(df),
        "real_trades_used":applied,
        "accuracy":        round(accuracy, 4),
        "buy_precision":   round(buy_prec, 4),
        "sell_precision":  round(sell_prec, 4),
        "feature_cols":    FEATURE_COLS,
        "top_features":    importances,
        "thresholds":      TOKEN_THRESHOLDS[sym],
    }
    with open(model_path, "wb") as f:
        pickle.dump({"model": model, "meta": meta}, f)
    log(f"  ✅ Saved → {model_path}  (real trades used: {applied})")
    return meta

# ══════════════════════════════════════════════════════════════
#  MAIN
# ══════════════════════════════════════════════════════════════
def main():
    log(f"🧠 SimpleBot — Model Trainer [{EXCH_NAME}]")
    log(f"   Tokens : {', '.join(TOKENS.keys())}")
    log(f"   Output : {MODELS_DIR}/<TOKEN>_model.pkl\n")

    try:
        import pandas, numpy, sklearn
    except ImportError:
        os.system("pip3 install xgboost scikit-learn pandas numpy --break-system-packages -q")

    # ── Load real trade data ──────────────────────────────────
    log("── Step 1: Load real bot trade outcomes ──────────────────")
    has_trades = ensure_trades_csv()

    trade_overrides = {}   # {sym: {df_idx: (label, weight)}}
    if has_trades:
        # We'll compute overrides per-token inside train_token
        # Pass a sentinel so train_token knows to call load_trade_labels
        trade_overrides = {"_available": True}
    else:
        log("  ℹ️  No trade data available — training on candle data only\n")

    # ── Train each token ──────────────────────────────────────
    log("── Step 2: Train models ──────────────────────────────────")
    results = []
    for sym, pair in TOKENS.items():
        try:
            # Load trade label overrides for this specific token
            per_sym_overrides = {}
            if has_trades:
                # Build a dummy df first to get index mapping
                # (load_trade_labels needs the candle df for timestamp matching)
                # We'll handle this inside train_token by passing has_trades flag
                per_sym_overrides = {sym: {}}   # placeholder, filled in train_token

            meta = train_token_with_trades(sym, pair, has_trades)
            results.append(meta)
        except Exception as e:
            log(f"  ❌ Failed to train {sym}: {e}")
            import traceback; traceback.print_exc()

    # ── Summary ───────────────────────────────────────────────
    log("\n" + "═"*55)
    log("📋 TRAINING SUMMARY")
    log("═"*55)
    for r in results:
        real = r.get("real_trades_used", 0)
        real_note = f"  [{real} real trades]" if real else ""
        log(f"  {r['symbol']:<5} accuracy:{r['accuracy']*100:.1f}%  "
            f"BUY precision:{r['buy_precision']*100:.1f}%  "
            f"trained:{r['trained_at'][:10]}{real_note}")

    summary_path = os.path.join(MODELS_DIR, "training_summary.json")
    with open(summary_path, "w") as f:
        json.dump(results, f, indent=2, default=str)
    log(f"\n  📄 Summary → {summary_path}")
    log(f"  🚀 Restart the bot to load the new models.\n")


def train_token_with_trades(sym, pair, has_trades):
    """Wrapper that loads candles, applies trade overrides, trains."""
    log(f"━━━ {sym} ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")

    # 1. Load candle data
    df = load_local_candles(sym)
    if df is not None:
        log(f"  ✅ Using Binance data: {len(df)} candles")
    else:
        log(f"  📥 No local data — fetching from Kraken (~90 days)...")
        df = fetch_candles(pair)

    # 2. Features + synthetic labels
    log(f"  🔧 Computing {len(FEATURE_COLS)} features...")
    df = add_features(df)
    df = label_data(df, sym)
    df = df.dropna().reset_index(drop=True)

    counts = df["label"].value_counts().to_dict()
    log(f"     Synthetic labels — BUY:{counts.get(2,0)} HOLD:{counts.get(1,0)} SELL:{counts.get(0,0)}")

    # 3. Real trade overrides
    base_weights = np.ones(len(df))
    applied      = 0

    if has_trades:
        real_overrides = load_trade_labels(sym, df)
        for df_idx, (label, weight) in real_overrides.items():
            if df_idx < len(df):
                df.at[df_idx, "label"] = label
                base_weights[df_idx]   = weight
                applied += 1
        if applied:
            log(f"  ✅ Applied {applied} real trade labels (weight {TRADE_SAMPLE_WEIGHT}x)")
        else:
            log(f"  ℹ️  No real trade data for {sym} yet — synthetic only")

    # 4. Train/test split
    split   = int(len(df) * 0.80)
    X       = df[FEATURE_COLS]
    y       = df["label"]
    X_train, X_test = X.iloc[:split], X.iloc[split:]
    y_train, y_test = y.iloc[:split], y.iloc[split:]
    w_train         = base_weights[:split]

    # 5. Train
    log(f"  🤖 Training XGBoost on {len(X_train)} samples...")
    try:
        from xgboost import XGBClassifier
    except ImportError:
        os.system("pip3 install xgboost --break-system-packages -q")
        from xgboost import XGBClassifier
    from sklearn.utils.class_weight import compute_sample_weight

    class_weights  = compute_sample_weight("balanced", y_train)
    sample_weights = class_weights * w_train

    model = XGBClassifier(
        n_estimators     = 300,
        max_depth        = 5,
        learning_rate    = 0.05,
        subsample        = 0.8,
        colsample_bytree = 0.8,
        eval_metric      = "mlogloss",
        random_state     = 42,
        n_jobs           = -1,
    )
    model.fit(X_train, y_train,
              sample_weight=sample_weights,
              eval_set=[(X_test, y_test)],
              verbose=False)

    # 6. Evaluate
    from sklearn.metrics import classification_report, accuracy_score
    y_pred   = model.predict(X_test)
    accuracy = accuracy_score(y_test, y_pred)
    log(f"  📊 Test accuracy: {accuracy*100:.1f}%")

    report    = classification_report(y_test, y_pred,
                                      labels=[0, 1, 2],
                                      target_names=["SELL","HOLD","BUY"],
                                      zero_division=0,
                                      output_dict=True)
    buy_prec  = report.get("BUY",  {}).get("precision", 0)
    buy_rec   = report.get("BUY",  {}).get("recall",    0)
    sell_prec = report.get("SELL", {}).get("precision", 0)
    log(f"     BUY  precision:{buy_prec*100:.1f}%  recall:{buy_rec*100:.1f}%")
    log(f"     SELL precision:{sell_prec*100:.1f}%")

    importances = sorted(
        zip(FEATURE_COLS, model.feature_importances_),
        key=lambda x: x[1], reverse=True
    )[:5]
    log(f"  🔍 Top features: {', '.join(f'{n}({v:.3f})' for n,v in importances)}")

    # 7. Save
    os.makedirs(MODELS_DIR, exist_ok=True)
    model_path = os.path.join(MODELS_DIR, f"{sym}_model.pkl")
    meta = {
        "symbol":           sym,
        "trained_at":       datetime.now().isoformat(),
        "candles":          len(df),
        "real_trades_used": applied,
        "accuracy":         round(accuracy, 4),
        "buy_precision":    round(buy_prec, 4),
        "sell_precision":   round(sell_prec, 4),
        "feature_cols":     FEATURE_COLS,
        "top_features":     importances,
        "thresholds":       TOKEN_THRESHOLDS[sym],
    }
    with open(model_path, "wb") as f:
        pickle.dump({"model": model, "meta": meta}, f)
    log(f"  ✅ Saved → {model_path}")
    return meta


if __name__ == "__main__":
    main()
