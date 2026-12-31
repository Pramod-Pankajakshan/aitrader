"""
SimpleBot v4.0.0 — Income + Compound Edition
══════════════════════════════════════════════
Exchange:     Gemini (pass G) or Binance.US (default)
Capital:      $500 (grows via compounding)
Monthly Income: $300 withdrawn to you
Compounding:  Everything above $300/month reinvested
Daily Target: $10 minimum — no ceiling (ride the wave!)
Rule:         NEVER sell at a loss. Hold and wait.
Safety:       Pause if BTC crashes 5%+

Usage:
  python3 simplebot.py       → Binance.US (default)
  python3 simplebot.py G     → Gemini
"""

BOT_VERSION = "4.2.24"

import sys
import time
import json
import os
import requests
from datetime import datetime, date

# ══════════════════════════════════════════════════════════════
#  ARGUMENT PARSING
# ══════════════════════════════════════════════════════════════
# Usage:
#   python3 simplebot.py              → Binance.US, use persisted balance
#   python3 simplebot.py G            → Gemini, use persisted balance
#   python3 simplebot.py --max=192    → Binance.US, cap at $192
#   python3 simplebot.py G --max=150  → Gemini, cap at $150
# ══════════════════════════════════════════════════════════════
_args      = sys.argv[1:]
_exch_arg  = ""
_max_bal   = None   # None = use whatever the exchange reports (no cap override)

for _a in _args:
    if _a.upper() == "G":
        _exch_arg = "G"
    elif _a.lower().startswith("--max="):
        try:
            _max_bal = float(_a.split("=", 1)[1])
        except ValueError:
            print(f"⚠️  Invalid --max value: {_a}  — ignoring, using live balance")

if _exch_arg == "G":
    import exchange_gemini as EX
    _EXCH_NAME = "GEMINI"
    _EXCH_KEY_PREFIX = "gemini"
    _EXCH_DIR = "gemini"
else:
    import exchange_binance as EX
    _EXCH_NAME = "BINANCE.US"
    _EXCH_KEY_PREFIX = "binance"
    _EXCH_DIR = "binance"

# Anchor ALL file paths to the script's own directory
_BOT_DIR = os.path.dirname(os.path.abspath(__file__))

# Create exchange-specific subfolder
os.makedirs(os.path.join(_BOT_DIR, _EXCH_DIR), exist_ok=True)

LOG_FILE      = os.path.join(_BOT_DIR, _EXCH_DIR, "trades.log")
JOURNAL_FILE  = os.path.join(_BOT_DIR, _EXCH_DIR, "trade_journal.jsonl")
PERSIST_FILE  = os.path.join(_BOT_DIR, _EXCH_DIR, "bot_persist.json")
STATE_FILE    = os.path.join(_BOT_DIR, _EXCH_DIR, "bot_state.json")
ML_DATA_FILE  = os.path.join(_BOT_DIR, _EXCH_DIR, "ml_training_data.jsonl")

# ══════════════════════════════════════════════════════════════
#  CONFIG — keys loaded from encrypted keystore
# ══════════════════════════════════════════════════════════════
import json as _json, base64 as _b64, getpass as _getpass, os as _os

KEYSTORE_FILE = os.path.join(_BOT_DIR, "trading.keystore")

def _password_to_key(password: str, salt: bytes) -> bytes:
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    from cryptography.hazmat.primitives import hashes
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=480_000,
    )
    return _b64.urlsafe_b64encode(kdf.derive(password.encode()))

def _save_keystore(data, password):
    from cryptography.fernet import Fernet
    salt      = _os.urandom(16)
    key       = _password_to_key(password, salt)
    encrypted = Fernet(key).encrypt(_json.dumps(data).encode())
    ks = {
        "salt": _b64.b64encode(salt).decode(),
        "data": _b64.b64encode(encrypted).decode(),
    }
    tmp = KEYSTORE_FILE + ".tmp"
    with open(tmp, "w") as f:
        _json.dump(ks, f)
    _os.replace(tmp, KEYSTORE_FILE)

def _load_keys():
    try:
        from cryptography.fernet import Fernet, InvalidToken
    except ImportError:
        _os.system("pip3 install cryptography --break-system-packages -q")
        from cryptography.fernet import Fernet, InvalidToken

    print(f"\n🔐 SimpleBot v{BOT_VERSION} [{_EXCH_NAME}]")

    # ── First run: no keystore yet ────────────────────────────
    if not _os.path.exists(KEYSTORE_FILE):
        print("   No keystore found — first-time setup.")
        print(f"   Enter your {_EXCH_NAME} API credentials.\n")
        api_key    = input(  f"   {_EXCH_NAME} API key    : ").strip()
        api_secret = _getpass.getpass(f"   {_EXCH_NAME} API secret : ").strip()
        if not api_key or not api_secret:
            raise ValueError("\n❌ API key/secret cannot be empty.\n")
        print()
        while True:
            pw1 = _getpass.getpass("   Set a keystore password : ")
            pw2 = _getpass.getpass("   Confirm password        : ")
            if pw1 == pw2 and pw1:
                break
            print("   ❌ Passwords don't match — try again.\n")
        data = {
            f"{_EXCH_KEY_PREFIX}_api_key":    api_key,
            f"{_EXCH_KEY_PREFIX}_api_secret": api_secret,
        }
        _save_keystore(data, pw1)
        print(f"   ✅ Keystore saved to {KEYSTORE_FILE}\n")
        return api_key, api_secret

    # ── Subsequent runs: decrypt existing keystore ────────────
    with open(KEYSTORE_FILE) as f:
        ks = _json.load(f)
    salt      = _b64.b64decode(ks["salt"])
    encrypted = _b64.b64decode(ks["data"])

    password = _getpass.getpass("   Enter keystore password: ")
    try:
        key  = _password_to_key(password, salt)
        data = _json.loads(Fernet(key).decrypt(encrypted).decode())
    except InvalidToken:
        raise ValueError("\n❌ Wrong password. Bot will not start.\n")

    # If this exchange's keys aren't in the keystore yet, ask for them now
    key_field    = f"{_EXCH_KEY_PREFIX}_api_key"
    secret_field = f"{_EXCH_KEY_PREFIX}_api_secret"
    if key_field not in data or secret_field not in data:
        print(f"\n   ⚠️  No {_EXCH_NAME} keys found in keystore.")
        print(f"   Enter your {_EXCH_NAME} API credentials to add them.\n")
        api_key    = input(  f"   {_EXCH_NAME} API key    : ").strip()
        api_secret = _getpass.getpass(f"   {_EXCH_NAME} API secret : ").strip()
        if not api_key or not api_secret:
            raise ValueError("\n❌ API key/secret cannot be empty.\n")
        data[key_field]    = api_key
        data[secret_field] = api_secret
        _save_keystore(data, password)
        print(f"   ✅ {_EXCH_NAME} keys added to keystore.\n")
    else:
        api_key    = data[key_field]
        api_secret = data[secret_field]
        print("   ✅ Keystore unlocked.\n")

    return api_key, api_secret

_API_KEY, _API_SECRET = _load_keys()
EX.init(_API_KEY, _API_SECRET)

# ══════════════════════════════════════════════════════════════
#  TOKEN SETUP
# ══════════════════════════════════════════════════════════════
# Approved tokens — only these are ever traded or discovered
APPROVED_TOKENS = {"BTC", "ETH", "XRP", "SOL", "DOGE", "ADA", "XLM", "HBAR"}
TOKENS = {sym: EX.pair(sym) for sym in APPROVED_TOKENS}

# ── CUSTOM TOKEN CONFIG FILE ──────────────────────────────────
TOKEN_CONFIG_FILE = os.path.join(_BOT_DIR, "tokens.conf")

DEFAULT_TOKEN_SETTINGS = {
    "buy_dip": 2.0, "sell_pct": 2.5,
    "rsi_buy": 38,  "rsi_sell": 68,
    "trade_usd": 25.0,
}

def load_token_config():
    """
    Read tokens.conf and add any new tokens to TOKENS + TOKEN_SETTINGS.
    Safe to call multiple times — skips tokens already registered.
    Format:  SYMBOL=amount   e.g.  ADA=25
    """
    if not os.path.exists(TOKEN_CONFIG_FILE):
        return

    added = []
    with open(TOKEN_CONFIG_FILE) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                sym, amount = line.split("=", 1)
                sym    = sym.strip().upper()
                amount = float(amount.strip())
            except ValueError:
                log(f"  ⚠️  tokens.conf bad line: '{line}' — skipping", "WARN")
                continue

            pair = EX.pair(sym)

            # Verify the pair exists on the exchange before adding
            if sym not in TOKENS:
                try:
                    prices = EX.get_all_prices({sym: pair})
                    if not prices.get(pair):
                        log(f"  ⚠️  {sym} not found on {_EXCH_NAME} (pair: {pair}) — skipping", "WARN")
                        continue
                except Exception as e:
                    log(f"  ⚠️  Could not verify {sym} on {_EXCH_NAME}: {e} — skipping", "WARN")
                    continue

                TOKENS[sym] = pair
                price_history[sym]  = []
                volume_history[sym] = []
                added.append(sym)

            # Always update trade size (user may have changed it in the file)
            if sym not in TOKEN_SETTINGS:
                TOKEN_SETTINGS[sym] = dict(DEFAULT_TOKEN_SETTINGS)
            TOKEN_SETTINGS[sym]["trade_usd"] = amount

    if added:
        log(f"  📋 tokens.conf: added {', '.join(added)} to trading list")


def discover_wallet_tokens():
    """
    Check exchange balances for any crypto not already in TOKENS.
    If found with a valid pair, add it dynamically.
    Runs on startup and every hour.
    """
    try:
        balances = EX.get_balances()
    except Exception as e:
        log(f"  ⚠️  Wallet discovery failed: {e}", "WARN")
        return

    skip = {"USD", "GUSD", "USDC", "USDT", "BUSD"}
    added = []

    for currency, qty in balances.items():
        sym = currency.upper()
        if sym not in APPROVED_TOKENS:
            continue   # only ever trade approved tokens
        if sym in TOKENS or sym in skip or qty < 0.0001:
            continue

        pair = EX.pair(sym)
        try:
            prices = EX.get_all_prices({sym: pair})
            price  = prices.get(pair, 0)
            if not price:
                continue
        except Exception:
            continue

        TOKENS[sym] = pair
        price_history[sym]  = []
        volume_history[sym] = []
        if sym not in TOKEN_SETTINGS:
            TOKEN_SETTINGS[sym] = dict(DEFAULT_TOKEN_SETTINGS)

        positions[sym] = {
            "buy_price": price,
            "qty":       qty,
            "time":      time.time(),
            "seeded":    True,
        }
        added.append(f"{sym}({qty:.4f}@${price:.4f})")

    if added:
        log(f"  🔍 Wallet discovery: found new tokens — {', '.join(added)}")

# ══════════════════════════════════════════════════════════════
#  STRATEGY ADAPTER
# ══════════════════════════════════════════════════════════════
ACTIVE_STRATEGY = "dip_buy"

# ── dip_buy — safe default ────────────────────────────────────
def buy_dip_buy(sym, price, prices, rsi, high, trend, volumes):
    if not trend:
        return False, "downtrend"

    cfg        = TOKEN_SETTINGS[sym]
    dip        = ((high - price) / high * 100) if high else 0
    rsi_signal = rsi < cfg["rsi_buy"]

    # When BTC is in a moderate dip (2–5%), altcoins often dip in sympathy.
    # We still allow buys but raise the entry bar to 1.5× the normal dip threshold,
    # so we only enter on a genuine altcoin pullback, not a minor blip.
    # (btc_moderate_dip is defined later in the file; Python resolves at call time.)
    try:
        effective_buy_dip = cfg["buy_dip"] * (1.5 if btc_moderate_dip() else 1.0)
    except NameError:
        effective_buy_dip = cfg["buy_dip"]
    dip_signal = dip >= effective_buy_dip
    if not (rsi_signal or dip_signal):
        return False, ""

    _, _, histogram = compute_macd(prices)
    # Block only on deeply negative MACD (>0.3% of price below zero).
    # A 2% dip gives MACD ~-0.25% which is still tradeable.
    # A real crash gives MACD -1%+ which we skip.
    price_ref = price if price > 0 else 1
    macd_deeply_negative = histogram < -(price_ref * 0.003)
    if macd_deeply_negative:
        return False, "MACD deeply bearish"

    vol_sig = compute_volume_signal(volumes)
    # RSI < 20 is deeply oversold — strong enough signal to override low volume.
    # In Extreme Fear markets all alt volumes are suppressed; blocking on vol alone
    # misses genuine oversold bounces (ADA/DOGE/HBAR all RSI=0 with vol=low today).
    deeply_oversold = rsi < 20
    if vol_sig == "low" and not deeply_oversold:
        return False, "low volume"

    ema_cross = compute_ema_cross(prices)
    if ema_cross == "bear":
        return False, "EMA bearish"

    stoch = compute_stoch_rsi(prices)
    if stoch > 70 and not rsi_signal:
        return False, f"StochRSI={stoch:.0f} overbought"

    _, mid, lower = compute_bollinger(prices)
    if lower and price > mid and not rsi_signal:
        return False, "above BB midline"

    fg_mult = fear_greed_buy_multiplier()
    if fg_mult == 0.0:
        return False, "Extreme Greed — sitting out"

    reason = f"RSI={rsi:.1f}" if rsi_signal else f"Dip={dip:.2f}%"
    vol_note = f"{vol_sig}(oversold↑)" if vol_sig == "low" and deeply_oversold else vol_sig
    reason += f" StochRSI={stoch:.0f} EMA={ema_cross} MACD▲ Vol={vol_note}"
    return True, reason

def sell_dip_buy(sym, price, buy_price, rsi, prices):
    if price <= buy_price:
        return False, ""
    cfg      = TOKEN_SETTINGS[sym]
    gain_pct = (price - buy_price) / buy_price * 100

    _, _, histogram = compute_macd(prices)
    macd_bearish  = histogram < 0
    stoch         = compute_stoch_rsi(prices)
    ema_cross     = compute_ema_cross(prices)

    # Adaptive sell target — based on how much this token is actually moving.
    # Avoids holding forever on a slow token or selling too early on a fast one.
    target = dynamic_sell_pct(sym, prices)
    # Early-exit floor = 50% of target (e.g. if target=1.2%, early exits need 0.6%+)
    early_floor = round(target * 0.5, 2)

    bull_running = (
        ema_cross == "bull"
        and rsi < cfg["rsi_sell"]
        and not macd_bearish
    )

    if gain_pct >= target:
        if bull_running:
            return False, ""
        return True, f"+{gain_pct:.2f}% target (adaptive={target:.2f}%)"

    if rsi > cfg["rsi_sell"] and macd_bearish and stoch > 75 and gain_pct >= early_floor:
        return True, f"RSI={rsi:.1f} StochRSI={stoch:.0f} MACD▼ +{gain_pct:.2f}%"
    if ema_cross == "bear" and gain_pct >= early_floor:
        return True, f"+{gain_pct:.2f}% EMA▼"
    if gain_pct >= target * 0.8 and macd_bearish:
        return True, f"+{gain_pct:.2f}% MACD▼"
    return False, ""

# ── momentum — catch pumps early ──────────────────────────────
def buy_momentum(sym, price, prices, rsi, high, trend, volumes):
    if not trend or len(prices) < 5:
        return False, ""
    avg5 = sum(prices[-5:]) / 5
    vol_sig = compute_volume_signal(volumes)
    _, _, histogram = compute_macd(prices)
    if rsi > 55 and rsi < 72 and price > avg5 and histogram > 0 and vol_sig == "high":
        return True, f"RSI={rsi:.1f} HighVol MACD▲"
    return False, ""

def sell_momentum(sym, price, buy_price, rsi, prices):
    if price <= buy_price:
        return False, ""
    gain_pct = (price - buy_price) / buy_price * 100
    _, _, histogram = compute_macd(prices)
    if rsi > 72 or (gain_pct >= TOKEN_SETTINGS[sym]["sell_pct"] and histogram < 0):
        return True, f"+{gain_pct:.2f}%"
    return False, ""

# ── scalp — tiny fast gains ───────────────────────────────────
def buy_scalp(sym, price, prices, rsi, high, trend, volumes):
    if not trend or len(prices) < 5:
        return False, ""
    avg5 = sum(prices[-5:]) / 5
    _, _, histogram = compute_macd(prices)
    if rsi < 42 and price < avg5 and histogram > 0:
        return True, f"RSI={rsi:.1f} MACD▲"
    return False, ""

def sell_scalp(sym, price, buy_price, rsi, prices):
    if price <= buy_price:
        return False, ""
    gain_pct = (price - buy_price) / buy_price * 100
    if gain_pct >= 0.8 or rsi > 65:
        return True, f"+{gain_pct:.2f}%"
    return False, ""

# ── strategy registry ─────────────────────────────────────────
STRATEGIES = {
    "dip_buy":  {"buy": buy_dip_buy,  "sell": sell_dip_buy,  "rsi_period": 14, "trend_lookback": 20, "btc_crash_pct": 5.0},
    "momentum": {"buy": buy_momentum, "sell": sell_momentum, "rsi_period": 14, "trend_lookback": 10, "btc_crash_pct": 4.0},
    "scalp":    {"buy": buy_scalp,    "sell": sell_scalp,    "rsi_period":  7, "trend_lookback": 10, "btc_crash_pct": 3.0},
}

_strat         = STRATEGIES[ACTIVE_STRATEGY]
RSI_PERIOD     = _strat["rsi_period"]
TREND_LOOKBACK = _strat["trend_lookback"]
BTC_CRASH_PCT  = _strat["btc_crash_pct"]

# ── OTHER SETTINGS ────────────────────────────────────────────
CHECK_INTERVAL           = 4
CHECK_INTERVAL_EMERGENCY = 3
MAX_OPEN_TRADES   = 8
MODELS_DIR        = os.path.join(_BOT_DIR, "models")

# ══════════════════════════════════════════════════════════════
#  ML MODEL LOADER
# ══════════════════════════════════════════════════════════════
_ml_models = {}

def load_ml_models():
    """Load trained models from models/ directory at startup."""
    global _ml_models
    if not os.path.exists(MODELS_DIR):
        log("  ℹ️  No models/ folder found — using rule engine only")
        log("     Run python3 train_model.py to train models")
        return

    loaded = []
    for sym in TOKENS:
        path = os.path.join(MODELS_DIR, f"{sym}_model.pkl")
        if not os.path.exists(path):
            continue
        try:
            import pickle
            with open(path, "rb") as f:
                data = pickle.load(f)
            _ml_models[sym] = data
            meta = data["meta"]
            age  = (datetime.now() - datetime.fromisoformat(meta["trained_at"])).days
            loaded.append(f"{sym}(acc:{meta['accuracy']*100:.0f}% age:{age}d)")
        except Exception as e:
            log(f"  ⚠️  Could not load model for {sym}: {e}", "WARN")

    if loaded:
        log(f"  🧠 ML models loaded: {', '.join(loaded)}")
    else:
        log("  ℹ️  No trained models found — using rule engine only")

def refresh_1h_candles():
    """
    Fetch the last 60 hourly candles for every token and store in price_history_1h.
    Called at startup and then every hour — these feed the ML models which were
    trained on 1h data.
    """
    loaded = []
    failed = []
    for sym, pair in TOKENS.items():
        try:
            candles = EX.get_klines(pair, interval="1h", limit=60)
            if len(candles) >= 30:
                price_history_1h[sym] = candles
                loaded.append(f"{sym}({len(candles)})")
            else:
                failed.append(f"{sym}(got {len(candles)})")
        except Exception as e:
            failed.append(f"{sym}(err:{e})")
    if loaded:
        log(f"  🕐 1h candles refreshed: {' '.join(loaded)}")
    if failed:
        log(f"  ⚠️  1h candle refresh failed: {' '.join(failed)} — ML using stale/no data", "WARN")


def ml_predict(sym, prices, volumes):
    """
    Ask the ML model for a prediction.
    Uses price_history_1h (hourly candles) to match training data — NOT 1m prices.
    Returns: "BUY", "SELL", "HOLD", or None (if no model / not enough data)
    """
    if sym not in _ml_models:
        return None

    # Use hourly candles to match what the model was trained on
    h1_prices = price_history_1h.get(sym, [])
    if len(h1_prices) < 30:
        return None   # not enough 1h data yet

    try:
        import pandas as pd
        import numpy as np

        model_data = _ml_models[sym]
        model      = model_data["model"]
        feat_cols  = model_data["meta"]["feature_cols"]

        p   = pd.Series(h1_prices[-60:] if len(h1_prices) >= 60 else h1_prices)
        # Volumes not available from klines cache — use neutral placeholder
        vol = pd.Series([1.0] * len(p))

        def ema_s(s, span):
            return s.ewm(span=span, adjust=False).mean().iloc[-1]

        delta = p.diff()
        avg_g = delta.clip(lower=0).ewm(com=13, adjust=False).mean().iloc[-1]
        avg_l = (-delta.clip(upper=0)).ewm(com=13, adjust=False).mean().iloc[-1]
        rsi   = (50 if (avg_l == 0 and avg_g == 0) else
                 100 if avg_l == 0 else
                 100 - (100 / (1 + avg_g / avg_l)))

        rsi_series = []
        for i in range(min(14, len(p) - 15)):
            sub  = p.iloc[:-(14 - i)] if (14 - i) > 0 else p
            d    = sub.diff()
            ag   = d.clip(lower=0).ewm(com=13, adjust=False).mean().iloc[-1]
            al   = (-d.clip(upper=0)).ewm(com=13, adjust=False).mean().iloc[-1]
            rsi_series.append(100 - (100 / (1 + ag / al)) if al > 0 else 100)
        rsi_series.append(rsi)
        stoch_rsi = ((rsi - min(rsi_series)) / (max(rsi_series) - min(rsi_series)) * 100) if max(rsi_series) != min(rsi_series) else 50

        ema12    = ema_s(p, 12)
        ema26    = ema_s(p, 26)
        macd     = ema12 - ema26
        macd_sig = macd * 0.9
        macd_hist = macd - macd_sig

        ema9   = ema_s(p, 9)
        ema21  = ema_s(p, 21)
        ema_cross = (ema9 - ema21) / ema21 * 100 if ema21 else 0

        sma20 = p.iloc[-20:].mean() if len(p) >= 20 else p.mean()
        std20 = p.iloc[-20:].std()  if len(p) >= 20 else p.std()
        upper_bb = sma20 + 2 * std20
        lower_bb = sma20 - 2 * std20
        bb_pos   = (p.iloc[-1] - lower_bb) / (upper_bb - lower_bb) if upper_bb != lower_bb else 0.5

        atr     = (p.diff().abs()).rolling(14).mean().iloc[-1] if len(p) >= 14 else 0
        atr_pct = atr / p.iloc[-1] * 100 if p.iloc[-1] > 0 else 0

        vol_ratio = vol.iloc[-1] / vol.mean() if vol.mean() > 0 else 1.0
        vol_trend = vol.ewm(span=5,  adjust=False).mean().iloc[-1] / \
                    vol.ewm(span=20, adjust=False).mean().iloc[-1] if vol.ewm(span=20, adjust=False).mean().iloc[-1] > 0 else 1.0

        def mom(n):
            return (p.iloc[-1] - p.iloc[-n-1]) / p.iloc[-n-1] * 100 if len(p) > n else 0

        window = p.iloc[-24:] if len(p) >= 24 else p
        dist_high = (p.iloc[-1] - window.max()) / p.iloc[-1] * 100
        dist_low  = (p.iloc[-1] - window.min()) / p.iloc[-1] * 100

        body_size  = abs(p.iloc[-1] - p.iloc[-2]) / p.iloc[-2] * 100 if len(p) >= 2 else 0
        upper_wick = 0.0
        lower_wick = 0.0

        row = {
            "rsi": rsi, "stoch_rsi": stoch_rsi,
            "macd": macd, "macd_signal": macd_sig, "macd_hist": macd_hist,
            "ema_cross": ema_cross,
            "bb_pos": bb_pos,
            "atr_pct": atr_pct,
            "vol_ratio": vol_ratio, "vol_trend": vol_trend,
            "mom_1": mom(1), "mom_3": mom(3), "mom_6": mom(6), "mom_12": mom(12),
            "dist_high": dist_high, "dist_low": dist_low,
            "body_size": body_size, "upper_wick": upper_wick, "lower_wick": lower_wick,
        }

        X = pd.DataFrame([{c: row.get(c, 0) for c in feat_cols}])
        pred  = model.predict(X)[0]
        proba = model.predict_proba(X)[0]
        conf  = max(proba)

        label_map = {0: "SELL", 1: "HOLD", 2: "BUY"}
        result = label_map.get(pred, "HOLD")

        if conf < 0.60:
            return "HOLD"

        return result

    except Exception as e:
        log(f"  ML predict error {sym}: {e}", "WARN")
        return None

# Per-token overrides
TOKEN_SETTINGS = {
    "BTC":  {"buy_dip": 1.0, "sell_pct": 1.5, "rsi_buy": 40, "rsi_sell": 65, "trade_usd": 50.0},
    "ETH":  {"buy_dip": 1.2, "sell_pct": 2.0, "rsi_buy": 38, "rsi_sell": 67, "trade_usd": 75.0},
    "XRP":  {"buy_dip": 1.5, "sell_pct": 2.5, "rsi_buy": 38, "rsi_sell": 68, "trade_usd": 25.0},
    "SOL":  {"buy_dip": 1.5, "sell_pct": 2.5, "rsi_buy": 38, "rsi_sell": 68, "trade_usd": 25.0},
    "DOGE": {"buy_dip": 2.0, "sell_pct": 2.0, "rsi_buy": 35, "rsi_sell": 68, "trade_usd": 25.0},
    "ADA":  {"buy_dip": 2.0, "sell_pct": 2.5, "rsi_buy": 38, "rsi_sell": 68, "trade_usd": 25.0},
    "XLM":  {"buy_dip": 2.0, "sell_pct": 2.5, "rsi_buy": 38, "rsi_sell": 68, "trade_usd": 25.0},
    "HBAR": {"buy_dip": 2.0, "sell_pct": 2.5, "rsi_buy": 38, "rsi_sell": 68, "trade_usd": 25.0},
}

# Money rules
STARTING_CAPITAL = 100.0
MONTHLY_INCOME   = 300.0
DAILY_TARGET     = 10.0

# ── Momentum hold settings ─────────────────────────────────────────────────
# When BTC or ETH surges 4%+ we delay a pending sell by up to 5 minutes,
# hoping the altcoin follows the pump and hits a better 3.5% profit target.
MOMENTUM_HOLD_SURGE_PCT    = 4.0   # BTC or ETH must rise this much (over 20 bars)
MOMENTUM_HOLD_MINUTES      = 5     # how long to wait for the better exit
MOMENTUM_HOLD_TARGET_PCT   = 3.5   # the better profit target we're chasing

def journal(entry: dict):
    """Append a trade event to the permanent journal."""
    entry["ts"] = datetime.now().isoformat()
    with open(JOURNAL_FILE, "a") as f:
        f.write(json.dumps(entry) + "\n")

# ══════════════════════════════════════════════════════════════
#  TOKEN SCORING
# ══════════════════════════════════════════════════════════════
_win_rates:    dict = {}
_trade_counts: dict = {}   # total completed trades per token (wins + losses)
_swing_counts: dict = {}   # accumulated quality reversals per token (never resets)

def _load_win_rates():
    """
    Read trade_journal.jsonl and compute:
      _win_rates    — win-rate per token (0.0–1.0)
      _trade_counts — total completed trades per token (used for allocation weighting)
    """
    global _win_rates, _trade_counts
    if not os.path.exists(JOURNAL_FILE):
        return
    wins  = {}
    total = {}
    try:
        with open(JOURNAL_FILE) as f:
            for line in f:
                try:
                    t = json.loads(line)
                except Exception:
                    continue
                if t.get("type") != "SELL":
                    continue
                sym = t.get("sym", "")
                if not sym:
                    continue
                total[sym] = total.get(sym, 0) + 1
                if t.get("profit", 0) > 0:
                    wins[sym] = wins.get(sym, 0) + 1
        _win_rates    = {s: wins.get(s, 0) / total[s] for s in total}
        _trade_counts = dict(total)
        if _win_rates:
            ranked = sorted(_win_rates.items(), key=lambda x: -x[1])
            log("  📊 Win rates: " + "  ".join(
                f"{s}={v*100:.0f}%({_trade_counts.get(s,0)}tx)" for s, v in ranked))
    except Exception as e:
        log(f"  ⚠️  Win-rate load error: {e}", "WARN")

def score_token(sym, price):
    """Score a token 0–100. Higher = better buy opportunity right now."""
    prices  = price_history[sym]
    volumes = volume_history[sym]
    if len(prices) < 15:
        return 0.0, "warming up"

    rsi      = compute_rsi(prices)
    high     = recent_high(prices)
    _, _, hist = compute_macd(prices)
    ema      = compute_ema_cross(prices)
    vol      = compute_volume_signal(volumes)
    cfg      = TOKEN_SETTINGS.get(sym, {})
    rsi_buy  = cfg.get("rsi_buy", 38)

    if rsi < rsi_buy:
        rsi_score = min(30.0, (rsi_buy - rsi) * 2.0)
    elif 55 <= rsi <= 72:
        rsi_score = 15.0
    else:
        rsi_score = max(0.0, 10.0 - abs(rsi - rsi_buy) * 0.5)

    if hist > 0:
        ref = price if price > 0 else 1
        macd_score = min(20.0, (hist / ref) * 10000)
    else:
        macd_score = 0.0

    ema_score = {"bull": 15.0, "neutral": 5.0, "bear": 0.0}.get(ema, 0.0)
    vol_score = {"high": 15.0, "normal": 8.0, "low": 0.0}.get(vol, 0.0)

    wr = _win_rates.get(sym)
    if wr is None:
        wr_score = 10.0
    else:
        wr_score = wr * 20.0

    total = rsi_score + macd_score + ema_score + vol_score + wr_score
    detail = (f"RSI={rsi:.1f}({rsi_score:.0f}) MACD({macd_score:.0f}) "
              f"EMA={ema}({ema_score:.0f}) Vol={vol}({vol_score:.0f}) "
              f"WR={wr*100:.0f}%({wr_score:.0f})" if wr is not None else
              f"RSI={rsi:.1f}({rsi_score:.0f}) MACD({macd_score:.0f}) "
              f"EMA={ema}({ema_score:.0f}) Vol={vol}({vol_score:.0f}) WR=n/a({wr_score:.0f})")
    return round(total, 1), detail

def save_persist():
    """Save everything to disk so no effort is lost on restart."""
    data = {
        "trading_capital":  trading_capital,
        "daily_profit":     daily_profit,
        "monthly_profit":   monthly_profit,
        "total_all_profit": total_all_profit,
        "total_income":     total_income,
        "total_compounded": total_compounded,
        "today":            today.isoformat(),
        "current_month":    current_month,
        "positions":        positions,
        "price_history":    {sym: list(v) for sym, v in price_history.items()},
        "volume_history":   {sym: list(v) for sym, v in volume_history.items()},
        "btc_history":      list(btc_history),
        "eth_history":      list(eth_history),
        # ── Continuation state — persisted so restarts pick up exactly where we left off
        "last_signal_ts":   _last_signal_ts,
        "cold_tokens":      list(_cold_tokens),
        "last_realloc_ts":  _last_realloc_ts,
        "swing_counts":     _swing_counts,
        "saved_at":         datetime.now().isoformat(),
    }
    tmp = PERSIST_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, PERSIST_FILE)

def load_persist():
    """Load capital, P&L, and open positions from disk on startup."""
    global trading_capital, daily_profit, monthly_profit
    global total_all_profit, total_income, total_compounded
    global today, current_month
    global _last_signal_ts, _cold_tokens, _last_realloc_ts, _swing_counts

    if not os.path.exists(PERSIST_FILE):
        log("  ℹ️  No persist file — starting fresh (first run)")
        return

    try:
        with open(PERSIST_FILE) as f:
            data = json.load(f)

        trading_capital  = data.get("trading_capital",  STARTING_CAPITAL)
        total_all_profit = data.get("total_all_profit", 0.0)
        total_income     = data.get("total_income",     0.0)
        total_compounded = data.get("total_compounded", 0.0)
        current_month    = data.get("current_month",    datetime.now().month)

        saved_today = data.get("today", "")
        if saved_today == date.today().isoformat():
            daily_profit   = data.get("daily_profit",   0.0)
            monthly_profit = data.get("monthly_profit", 0.0)
            log(f"  ✅ Restored — capital:${trading_capital:.2f}  "
                f"today:${daily_profit:.2f}  month:${monthly_profit:.2f}  "
                f"all-time:${total_all_profit:.2f}")
        else:
            daily_profit   = 0.0
            monthly_profit = data.get("monthly_profit", 0.0)
            log(f"  ✅ Restored — capital:${trading_capital:.2f}  "
                f"month:${monthly_profit:.2f}  all-time:${total_all_profit:.2f}  "
                f"(new day — daily reset to $0)")

        saved_positions = data.get("positions", {})
        if saved_positions:
            skipped = []
            for sym, pos in saved_positions.items():
                if sym not in APPROVED_TOKENS:
                    skipped.append(sym)
                    continue   # drop non-approved tokens (e.g. REEF) from old persist
                positions[sym] = pos
                if "peak_price" not in positions[sym]:
                    positions[sym]["peak_price"] = pos.get("buy_price", 0)
            if skipped:
                log(f"  🚫 Dropped non-approved positions from persist: {', '.join(skipped)}")
            syms = ", ".join(f"{s} @${p['buy_price']:.4f}" for s, p in positions.items())
            log(f"  📦 Restored {len(positions)} open position(s): {syms}")
        else:
            log(f"  ℹ️  No saved positions — will scan wallet for existing holdings")

        saved_ph = data.get("price_history", {})
        saved_vh = data.get("volume_history", {})
        saved_bh = data.get("btc_history", [])
        saved_eh = data.get("eth_history", [])
        for sym in price_history:
            if sym in saved_ph and saved_ph[sym]:
                price_history[sym].extend(saved_ph[sym][-100:])
        for sym in volume_history:
            if sym in saved_vh and saved_vh[sym]:
                volume_history[sym].extend(saved_vh[sym][-100:])
        if saved_bh:
            btc_history.extend(saved_bh[-120:])
        if saved_eh:
            eth_history.extend(saved_eh[-120:])
        ph_restored = [s for s in price_history if len(price_history[s]) >= 15]
        if ph_restored:
            log(f"  📈 Price history restored: {', '.join(ph_restored)} — RSI/MACD ready immediately")

        # ── Continuation state ────────────────────────────────
        saved_sig = data.get("last_signal_ts", {})
        now = time.time()
        for sym in TOKENS:
            if sym == "BTC":
                continue
            # Default to now for any token not in saved state (new token added)
            _last_signal_ts[sym] = saved_sig.get(sym, now)
        _cold_tokens.clear()
        _cold_tokens.update(data.get("cold_tokens", []))
        _last_realloc_ts = data.get("last_realloc_ts", 0.0)
        saved_swings = data.get("swing_counts", {})
        if saved_swings:
            _swing_counts.update(saved_swings)
        cold_list = sorted(_cold_tokens)
        log(f"  🔄 Continuation restored — cold={cold_list or 'none'}  "
            f"realloc_cooldown={'active' if now - _last_realloc_ts < REALLOC_COOLDOWN_SECS else 'ready'}")

    except Exception as e:
        log(f"  ⚠️  Could not load persist file: {e} — starting fresh", "WARN")

# ── NTFY PUSH NOTIFICATIONS ───────────────────────────────────
NTFY_TOPIC = "your-topic-here"   # ← set to your ntfy.sh topic

def notify(title, message, priority="high"):
    """Send a push notification via ntfy.sh. Silent fail — never crashes the bot."""
    if NTFY_TOPIC == "your-topic-here":
        return
    try:
        requests.post(
            f"https://ntfy.sh/{NTFY_TOPIC}",
            data=message.encode("utf-8"),
            headers={
                "Title":    title,
                "Priority": priority,
                "Tags":     "rotating_light",
            },
            timeout=5,
        )
    except Exception:
        pass

# ══════════════════════════════════════════════════════════════
#  STATE
# ══════════════════════════════════════════════════════════════
trading_capital   = STARTING_CAPITAL
usd_bal           = 0.0
positions         = {}
price_history     = {sym: [] for sym in TOKENS}
volume_history    = {sym: [] for sym in TOKENS}
price_history_1h  = {sym: [] for sym in TOKENS}   # hourly candles — fed to ML models
btc_history       = []
eth_history       = []   # ETH 1-min price history — second market leader signal

daily_profit      = 0.0
today             = date.today()

monthly_profit    = 0.0
current_month     = datetime.now().month
total_income      = 0.0
total_compounded  = 0.0
total_all_profit  = 0.0

# ══════════════════════════════════════════════════════════════
#  LOGGING
# ══════════════════════════════════════════════════════════════
def log(msg, level="INFO"):
    ts   = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] [{level}] {msg}"
    print(line)
    with open(LOG_FILE, "a") as f:
        f.write(line + "\n")


def log_decision_data(symbol, price, decision, reason, indicators=None):
    """
    Record every buy/sell/hold decision with ALL feature values to a JSONL file.

    This is the data source for training a future ML model. Each row is one
    decision point with the full market context at that instant.

    File: ml_training_data.jsonl (one JSON object per line)

    HOW TO USE THIS FOR ML TRAINING (in ~2 weeks):
      1. Run the bot for a few weeks collecting data here
      2. Open trainer/train_model.py and point it at this file
      3. Features = all the indicator columns
      4. Label    = "outcome" column (filled in retrospectively by log_trade_outcome())
         - The bot doesn't know the outcome at decision time, so we record the
           decision now and update the row with profit/loss after the trade closes.
      5. Train a classifier: features → buy/sell/hold
      6. Replace the rule-based should_buy()/should_sell() with model prediction

    Args:
        symbol    (str):   Token symbol, e.g. "ETH"
        price     (float): Current price at decision time
        decision  (str):   "BUY", "SELL", or "HOLD"
        reason    (str):   Human-readable reason string from should_buy/should_sell
        indicators (dict): Optional extra indicators to include (e.g. from signals_external)
    """
    try:
        prices_list = list(price_history.get(symbol, []))
        vols_list   = list(volume_history.get(symbol, []))

        # ── All indicator values at decision time ───────────────────────────
        rsi      = compute_rsi(prices_list)          if len(prices_list) > 14  else None
        macd_l, macd_s, macd_h = compute_macd(prices_list) if len(prices_list) > 35 else (None, None, None)
        ema9     = compute_ema(prices_list, 9)       if len(prices_list) >= 9   else None
        ema21    = compute_ema(prices_list, 21)      if len(prices_list) >= 21  else None
        bb_up, bb_mid, bb_lo = compute_bollinger(prices_list) if len(prices_list) >= 20 else (None, None, None)
        srsi     = compute_stoch_rsi(prices_list)    if len(prices_list) > 28   else None
        vol_sig  = compute_volume_signal(vols_list)  if vols_list                else None
        ema_cross = compute_ema_cross(prices_list)   if len(prices_list) >= 21  else None
        uptrend  = is_uptrend(prices_list)           if len(prices_list) >= 20  else None

        btc_mom  = btc_momentum_signal()
        eth_mom  = eth_momentum_signal()
        mkt      = combined_market_signal()

        # Price relative to Bollinger bands (0=at lower, 1=at upper)
        bb_pct = None
        if bb_up is not None and bb_lo is not None and bb_up != bb_lo:
            bb_pct = round((price - bb_lo) / (bb_up - bb_lo), 4)

        record = {
            # ── Metadata ───────────────────────────────────────────────────
            "ts":          datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "symbol":      symbol,
            "price":       round(price, 6),
            "decision":    decision,
            "reason":      reason,
            "market":      mkt,
            # ── Price action indicators ────────────────────────────────────
            "rsi":         rsi,
            "macd_line":   macd_l,
            "macd_signal": macd_s,
            "macd_hist":   macd_h,
            "ema9":        ema9,
            "ema21":       ema21,
            "ema_cross":   ema_cross,
            "bb_upper":    bb_up,
            "bb_mid":      bb_mid,
            "bb_lower":    bb_lo,
            "bb_pct":      bb_pct,    # where price sits in the band (0–1)
            "stoch_rsi":   srsi,
            "vol_signal":  vol_sig,
            "is_uptrend":  uptrend,
            # ── Market leader context ──────────────────────────────────────
            "btc_price":   round(btc_history[-1], 2) if btc_history else None,
            "btc_momentum": btc_mom,
            "btc_drop_pct": round(btc_drop_pct(), 4),
            "eth_price":   round(eth_history[-1], 2) if eth_history else None,
            "eth_momentum": eth_mom,
            # ── Extra indicators (from signals_external when enabled) ──────
            **(indicators or {}),
            # ── Outcome — filled in later by log_trade_outcome() ──────────
            "outcome_pct":  None,   # % gain/loss when trade closes
            "outcome_label": None,  # "profit" / "loss" / "flat"
            "trade_id":     None,   # links to journal entry for outcome update
        }

        with open(ML_DATA_FILE, "a") as f:
            f.write(json.dumps(record) + "\n")

    except Exception as e:
        log(f"ML data log error ({symbol}): {e}", "WARN")


def log_trade_outcome(trade_id, outcome_pct):
    """
    Go back and fill in the outcome for a previously logged decision.

    Called when a SELL completes — reads ml_training_data.jsonl, finds the
    matching BUY row by trade_id, and updates its outcome_pct / outcome_label.
    This is what turns raw decision logs into supervised training data.

    Args:
        trade_id    (str):   Unique ID linking the BUY decision to this SELL
        outcome_pct (float): % gain (positive) or loss (negative)
    """
    try:
        rows = []
        updated = False
        with open(ML_DATA_FILE, "r") as f:
            for line in f:
                try:
                    row = json.loads(line.strip())
                except Exception:
                    rows.append(line)
                    continue
                if row.get("trade_id") == trade_id and row.get("decision") == "BUY":
                    row["outcome_pct"]   = round(outcome_pct, 4)
                    row["outcome_label"] = "profit" if outcome_pct > 0.1 else \
                                           "loss"   if outcome_pct < -0.1 else "flat"
                    updated = True
                rows.append(json.dumps(row) + "\n")

        if updated:
            with open(ML_DATA_FILE, "w") as f:
                f.writelines(rows)
    except FileNotFoundError:
        pass
    except Exception as e:
        log(f"ML outcome update error (trade_id={trade_id}): {e}", "WARN")


# ══════════════════════════════════════════════════════════════
#  PRICE FEED — delegates to exchange module with failover cache
# ══════════════════════════════════════════════════════════════
_price_feed_cache  = {}
_last_price_source = "none"
_stale_prices      = False
_in_emergency      = False
_prev_prices       = {}
_spike_token       = None

def get_all_prices():
    """
    Fetch all token prices via the exchange module.
    Falls back to stale cache if the exchange call fails.
    """
    global _price_feed_cache, _last_price_source, _stale_prices

    try:
        prices = EX.get_all_prices(TOKENS)
        btc_pair = TOKENS.get("BTC", "")
        if prices.get(btc_pair) and len(prices) >= 2:
            src = EX.name().lower()
            if _last_price_source != src:
                log(f"  📡 Price source: {src}" +
                    (f" (was {_last_price_source})" if _last_price_source != "none" else ""))
            _price_feed_cache  = prices
            _last_price_source = src
            _stale_prices      = False
            return prices
        else:
            raise ValueError("Incomplete price data from exchange")
    except Exception as e:
        log(f"  ⚠️  {EX.name()} price fetch failed: {e}", "WARN")

    # Fallback: stale cache
    if _price_feed_cache:
        if not _stale_prices:
            log("  🔴 Price fetch failed — using stale cache (sell-only mode)", "ERROR")
        _stale_prices = True
        return _price_feed_cache

    log("  🔴 No price data available — skipping this cycle", "ERROR")
    return {}

def get_price(pair):
    return _price_feed_cache.get(pair, 0.0)

# ══════════════════════════════════════════════════════════════
#  INDICATORS
# ══════════════════════════════════════════════════════════════
def compute_rsi(prices, period=RSI_PERIOD):
    if len(prices) < period + 1:
        return 50
    # Noise floor: changes smaller than 0.01% of the reference price are treated as zero.
    # This prevents micro-drifts (e.g. XLM dropping $0.0001 per 5m bar) from producing
    # RSI=0 (all-loss) or RSI=100 (all-gain) when the token is effectively flat.
    ref_price = prices[-1] if prices[-1] > 0 else 1.0
    noise_floor = ref_price * 0.0001   # 0.01% of current price
    gains, losses = [], []
    for i in range(1, period + 1):
        change = prices[-i] - prices[-i - 1]
        if abs(change) <= noise_floor:
            change = 0.0   # treat micro-movement as flat
        if change > 0:
            gains.append(change); losses.append(0)
        else:
            gains.append(0); losses.append(abs(change))
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    if avg_loss == 0 and avg_gain == 0:
        return 50   # flat market — no movement at all → neutral RSI
    if avg_loss == 0:
        return 100  # pure uptrend — no losses
    return round(100 - (100 / (1 + avg_gain / avg_loss)), 2)

def is_uptrend(prices):
    if len(prices) < TREND_LOOKBACK:
        return True
    half    = TREND_LOOKBACK // 2
    old_avg = sum(prices[-TREND_LOOKBACK:-half]) / half
    new_avg = sum(prices[-half:]) / half
    return new_avg >= old_avg * 0.99

def btc_drop_pct():
    """Return BTC's current % drop from recent high (0.0 if not enough data)."""
    if len(btc_history) < 10:
        return 0.0
    high = max(btc_history[-20:]) if len(btc_history) >= 20 else max(btc_history)
    return ((high - btc_history[-1]) / high) * 100 if high > 0 else 0.0

def btc_momentum_signal():
    """
    Multi-window weighted BTC momentum — the primary leading indicator for altcoins.

    Research basis:
      - BTC is the market leader; altcoins follow its moves with a short lag
      - The lag is NOT a fixed time — it varies from seconds (ETH) to ~20 min (HBAR/XLM)
      - Down moves propagate faster than up moves (fear spreads quicker than greed)
      - Moves <0.5% on BTC are mostly noise and don't reliably propagate

    Windows (on 1-minute candles):
      5-bar  weight 50% — recent fast move, most predictive
      10-bar weight 35% — confirms the move is sustained
      20-bar weight 15% — gives longer context, prevents reacting to old moves

    Returns a float. Interpretation:
      >= +0.50  → BTC leading UP   — buy altcoin dips sooner, hold longer
       < +0.50
       > -0.50  → BTC neutral      — normal rules
      <= -0.50  → BTC falling      — raise altcoin entry bar, exit faster
      <= -1.50  → BTC hard drop    — hold off all new buys
    """
    if len(btc_history) < 21:
        return 0.0

    ASYMMETRY = 1.4   # fear propagates faster than greed
    signal    = 0.0
    for bars, weight in [(5, 0.50), (10, 0.35), (20, 0.15)]:
        start = btc_history[-(bars + 1)]
        end   = btc_history[-1]
        if start <= 0:
            continue
        mom = (end - start) / start * 100
        if mom < 0:
            mom *= ASYMMETRY
        signal += mom * weight

    return round(signal, 4)

def btc_trend():
    """
    PRIMARY MARKET CONTEXT — shapes every buy and sell decision.

    BTC is the market leader. When it rises, altcoins tend to follow.
    When it falls, altcoins fall harder. So BTC's direction is the
    single most important context signal the bot uses.

    Returns one of four states based on BTC's 1-minute price history:
      "bull"    — BTC rising consistently → buy dips sooner, hold longer
      "neutral" — BTC sideways → normal rules apply
      "bear"    — BTC falling moderately → raise entry bar, sell faster
      "crash"   — BTC down ≥5% from recent high → block all buys, emergency exits

    Method: combines three signals to avoid false readings from single spikes:
      1. is_uptrend() over BTC's last 20 bars (new avg vs old avg)
      2. BTC RSI — overbought (>65) = bull, oversold (<40) = bear
      3. Drop from recent 20-bar high — >5% = crash, >2% = bear pressure
    """
    if len(btc_history) < 21:
        return "neutral"   # not enough data yet — don't interfere

    drop = btc_drop_pct()
    if drop >= BTC_CRASH_PCT:
        return "crash"

    mom      = btc_momentum_signal()
    btc_rsi  = compute_rsi(list(btc_history))
    uptrend  = is_uptrend(list(btc_history))

    # Hard drop momentum — stop buying regardless of RSI
    if mom <= -1.50:
        return "bear"

    # Bear: momentum falling AND broader trend confirms
    if mom <= -0.50 and (not uptrend or btc_rsi < 48):
        return "bear"

    # Bull: momentum clearly rising AND RSI not overbought (not a late pump)
    if mom >= 0.50 and uptrend and btc_rsi < 75:
        return "bull"

    return "neutral"

def btc_crashing():
    """Hard crash guard — blocks all buys. Use btc_trend() for nuanced decisions."""
    if btc_trend() == "crash":
        drop = btc_drop_pct()
        log(f"⚠️  BTC down {drop:.1f}% — pausing ALL buys (crash threshold {BTC_CRASH_PCT}%)", "WARN")
        return True
    return False

def btc_moderate_dip():
    """True when BTC is in bear or crash territory (used to tighten entry bar)."""
    return btc_trend() in ("bear", "crash")

# ── ETH as second market leader ───────────────────────────────────────────────
def eth_momentum_signal():
    """
    ETH weighted momentum — same multi-window logic as BTC.

    ETH leads a different set of altcoins than BTC:
      - Tokens with DeFi/smart-contract exposure (ADA, XLM, HBAR) often
        follow ETH more closely than BTC in calm markets.
      - XRP, DOGE, SOL tend to follow BTC more.
      - During large macro moves, everything follows BTC regardless.

    Same asymmetry (1.4×) and window weights as btc_momentum_signal().
    Returns a float on the same scale — combine with BTC signal to get
    the composite market direction.
    """
    if len(eth_history) < 21:
        return 0.0
    ASYMMETRY = 1.4
    signal    = 0.0
    for bars, weight in [(5, 0.50), (10, 0.35), (20, 0.15)]:
        start = eth_history[-(bars + 1)]
        end   = eth_history[-1]
        if start <= 0:
            continue
        mom = (end - start) / start * 100
        if mom < 0:
            mom *= ASYMMETRY
        signal += mom * weight
    return round(signal, 4)

def eth_trend():
    """
    ETH market context: "bull", "neutral", "bear".
    No "crash" state — ETH doesn't trigger the hard block, only BTC does.
    ETH bear adds extra caution on top of normal rules.
    """
    if len(eth_history) < 21:
        return "neutral"
    mom     = eth_momentum_signal()
    uptrend = is_uptrend(list(eth_history))
    eth_rsi = compute_rsi(list(eth_history))
    if mom <= -0.50 and (not uptrend or eth_rsi < 48):
        return "bear"
    if mom >= 0.50 and uptrend and eth_rsi < 75:
        return "bull"
    return "neutral"

def combined_market_signal():
    """
    Blend BTC and ETH momentum into one market verdict using numeric weighting.

    Weighting rationale (BTC 60% / ETH 40%):
      - BTC is the macro market leader — when BTC drops, everything drops
        regardless of ETH's state. BTC dominates in fear moves.
      - ETH leads the smart-contract ecosystem (ADA, XLM, HBAR correlate
        directly to ETH in calm markets), so ETH deserves meaningful weight.
      - 50/50 would overweight ETH: it can pump on ETH-specific catalysts
        while BTC is flat/bearish, pulling us into a false "bull" call.
      - 60/40 gives ETH real influence without letting it override BTC macro.

    Method: blend raw momentum floats, then classify (same thresholds as
    individual btc_trend/eth_trend, applied to the blended score).

    BTC crash overrides everything — that hard block is always BTC-only.

    Returns: "bull", "neutral", "bear", "crash"
    """
    # Hard crash check first — BTC-only, no blending
    if btc_trend() == "crash":
        return "crash"

    btc_mom = btc_momentum_signal()
    eth_mom = eth_momentum_signal()

    # Weighted blend: BTC 60%, ETH 40%
    blended = round(0.60 * btc_mom + 0.40 * eth_mom, 4)

    # Classify using same thresholds as individual trend functions
    btc_up  = is_uptrend(list(btc_history))
    eth_up  = is_uptrend(list(eth_history)) if len(eth_history) >= 21 else True
    both_up = btc_up or eth_up   # at least one uptrend for bull

    btc_rsi = compute_rsi(list(btc_history)) if len(btc_history) > 14 else 50
    eth_rsi = compute_rsi(list(eth_history)) if len(eth_history) > 14 else 50
    avg_rsi = 0.60 * btc_rsi + 0.40 * eth_rsi

    if blended <= -1.50 or (blended <= -0.50 and (not both_up or avg_rsi < 45)):
        return "bear"
    if blended >= 0.50 and both_up and avg_rsi < 75:
        return "bull"
    return "neutral"

def btc_or_eth_surging(threshold_pct=None, lookback=20):
    """
    Returns True if BTC or ETH has risen >= threshold_pct over the last `lookback`
    1-minute bars. Used to detect a market pump that altcoins are likely to follow.

    Default threshold: MOMENTUM_HOLD_SURGE_PCT (4.0%)

    Why 20-bar lookback (20 minutes)?
    - A 4% BTC move in 5 minutes is a flash pump; altcoins may not follow.
    - A 4% move sustained over 20 minutes is a real pump; alts lag by 2-15 min.
    - 20 bars is wide enough to catch the move without reacting to instant spikes.
    """
    if threshold_pct is None:
        threshold_pct = MOMENTUM_HOLD_SURGE_PCT

    def _pct_change(history):
        h = list(history)
        if len(h) < lookback + 1:
            return 0.0
        start = h[-(lookback + 1)]
        end   = h[-1]
        if start <= 0:
            return 0.0
        return (end - start) / start * 100

    btc_rise = _pct_change(btc_history)
    eth_rise = _pct_change(eth_history)
    return btc_rise >= threshold_pct or eth_rise >= threshold_pct


def recent_high(prices, lookback=15):
    if not prices:
        return None
    return max(prices[-lookback:]) if len(prices) >= lookback else max(prices)

def compute_macd(prices, fast=12, slow=26, signal=9):
    """
    Returns (macd_line, signal_line, histogram).
    Returns (0, 0, 0) if not enough data.
    """
    if len(prices) < slow + signal:
        return 0.0, 0.0, 0.0

    def ema(data, period):
        k = 2 / (period + 1)
        e = data[0]
        for p in data[1:]:
            e = p * k + e * (1 - k)
        return e

    macd_values = []
    for i in range(signal):
        idx    = -(signal - i)
        subset = prices[:idx] if idx != 0 else prices
        if len(subset) < slow:
            macd_values.append(0.0)
            continue
        fast_ema = ema(subset[-fast*2:], fast)
        slow_ema = ema(subset[-slow*2:], slow)
        macd_values.append(fast_ema - slow_ema)

    fast_ema   = ema(prices[-fast*2:],  fast)
    slow_ema   = ema(prices[-slow*2:],  slow)
    macd_line  = fast_ema - slow_ema
    signal_line = ema(macd_values + [macd_line], signal)
    histogram   = macd_line - signal_line

    return round(macd_line, 8), round(signal_line, 8), round(histogram, 8)

def compute_volume_signal(volumes, lookback=20):
    """Returns 'high', 'normal', or 'low'."""
    if len(volumes) < 5:
        return "normal"
    avg = sum(volumes[-lookback:]) / min(len(volumes), lookback)
    cur = volumes[-1]
    if cur > avg * 1.5:
        return "high"
    if cur < avg * 0.5:
        return "low"
    return "normal"

def compute_bollinger(prices, period=20, std_mult=2.0):
    """Returns (upper_band, middle_band, lower_band)."""
    if len(prices) < period:
        return None, None, None
    window = prices[-period:]
    mid    = sum(window) / period
    std    = (sum((p - mid) ** 2 for p in window) / period) ** 0.5
    return round(mid + std_mult * std, 8), round(mid, 8), round(mid - std_mult * std, 8)

def compute_ema(prices, period):
    """Exponential Moving Average."""
    if len(prices) < period:
        return None
    k = 2 / (period + 1)
    e = prices[0]
    for p in prices[1:]:
        e = p * k + e * (1 - k)
    return round(e, 8)

def compute_ema_cross(prices):
    """Returns 'bull', 'bear', or 'neutral'."""
    if len(prices) < 21:
        return "neutral"
    ema9  = compute_ema(prices[-30:], 9)
    ema21 = compute_ema(prices[-40:], 21)
    if ema9 is None or ema21 is None:
        return "neutral"
    if ema9 > ema21 * 1.001:
        return "bull"
    if ema9 < ema21 * 0.999:
        return "bear"
    return "neutral"

def compute_volatility_pct(prices, window=20):
    """Average absolute % price change per candle over recent window.
    Used to set an adaptive sell target — faster-moving tokens get a
    higher target; slow/flat tokens get a lower one."""
    if len(prices) < window + 1:
        return 1.0   # default 1% if not enough history
    changes = []
    for i in range(1, window + 1):
        prev = prices[-i - 1]
        if prev > 0:
            changes.append(abs(prices[-i] - prev) / prev * 100)
    return sum(changes) / len(changes) if changes else 1.0

def dynamic_sell_pct(sym, prices):
    """Return an adaptive sell % target based on recent volatility.
    Target = volatility × 2.0, capped between 0.8% and 3.0%.
    'Not greedy' = take the lower of dynamic vs the fixed TOKEN_SETTINGS cap."""
    cfg     = TOKEN_SETTINGS.get(sym, DEFAULT_TOKEN_SETTINGS)
    vol     = compute_volatility_pct(prices)
    dynamic = max(0.8, min(3.0, round(vol * 2.0, 2)))
    return min(dynamic, cfg["sell_pct"])   # never greedier than configured cap

def compute_stoch_rsi(prices, rsi_period=14, stoch_period=14):
    """Stochastic RSI — returns 0–100."""
    if len(prices) < rsi_period + stoch_period + 1:
        return 50

    rsi_values = []
    for i in range(stoch_period):
        subset = prices[:-(stoch_period - i - 1)] if (stoch_period - i - 1) > 0 else prices
        if len(subset) < rsi_period + 1:
            continue
        rsi_values.append(compute_rsi(subset, rsi_period))

    current_rsi = compute_rsi(prices, rsi_period)
    rsi_values.append(current_rsi)

    if len(rsi_values) < 2:
        return 50

    min_rsi = min(rsi_values)
    max_rsi = max(rsi_values)
    if max_rsi == min_rsi:
        return 50

    stoch_rsi = ((current_rsi - min_rsi) / (max_rsi - min_rsi)) * 100
    return round(stoch_rsi, 2)

# Fear & Greed Index
_fear_greed_cache = {"value": 50, "label": "Neutral", "date": None}

def get_fear_greed():
    """Fetch Crypto Fear & Greed Index from alternative.me (cached daily)."""
    global _fear_greed_cache
    today_str = datetime.now().strftime("%Y-%m-%d")
    if _fear_greed_cache["date"] == today_str:
        return _fear_greed_cache["value"], _fear_greed_cache["label"]

    try:
        r = requests.get("https://api.alternative.me/fng/?limit=1", timeout=8)
        r.raise_for_status()
        data  = r.json()["data"][0]
        value = int(data["value"])
        label = data["value_classification"]
        _fear_greed_cache = {"value": value, "label": label, "date": today_str}
        log(f"  🌡️  Fear & Greed Index: {value} ({label})")
        return value, label
    except Exception as e:
        log(f"  Fear & Greed fetch failed: {e} — using cached {_fear_greed_cache['value']}", "WARN")
        return _fear_greed_cache["value"], _fear_greed_cache["label"]

def fear_greed_buy_multiplier():
    """Returns buy aggressiveness multiplier from Fear & Greed index."""
    value, _ = get_fear_greed()
    if value <= 24: return 1.3
    if value <= 49: return 1.1
    if value <= 74: return 1.0
    return 0.0

# ══════════════════════════════════════════════════════════════
#  AUTO-AGGRESSION MODE  (Feature 1)
# ══════════════════════════════════════════════════════════════

def compute_aggression_mode(fear_greed_val, btc_rsi):
    """
    Determine trading aggression based on Fear & Greed + BTC RSI.

    Aggressive  : Greed market + healthy BTC RSI → tighter targets, bigger sizes, shallower dips
    Conservative: Fear market OR extreme BTC RSI → wider targets, smaller sizes, deeper dips
    Neutral     : Everything else → default TOKEN_SETTINGS unchanged

    Returns (mode, sell_mult, dip_mult, size_mult, reason)
      sell_mult : multiplier on sell_pct  (<1 = sell sooner, >1 = wait for bigger move)
      dip_mult  : multiplier on buy_dip   (<1 = buy shallower dips, >1 = only buy deep dips)
      size_mult : multiplier on trade_usd (<1 = deploy less, >1 = deploy more)
    """
    # ── Aggressive: greed is up, BTC healthy ──────────────────
    if fear_greed_val >= 60 and 40 <= btc_rsi <= 65:
        return (
            "aggressive",
            0.75,   # sell sooner — more cycles
            0.75,   # buy shallower dips — more entries
            1.50,   # deploy 50% more per trade
            f"Greed={fear_greed_val} BTC_RSI={btc_rsi:.1f} — riding momentum",
        )

    # ── Conservative: extreme fear OR BTC crashing/parabolic ──
    if fear_greed_val <= 25 or btc_rsi < 15 or btc_rsi > 75:
        return (
            "conservative",
            1.30,   # wait for bigger move before selling
            1.50,   # only buy real dips
            0.75,   # deploy 25% less per trade
            f"Fear={fear_greed_val} BTC_RSI={btc_rsi:.1f} — protecting capital",
        )

    # ── Neutral: in between ────────────────────────────────────
    return (
        "neutral",
        1.00,
        1.00,
        1.00,
        f"fg={fear_greed_val} BTC_RSI={btc_rsi:.1f} — default settings",
    )


# Current aggression mode — updated each cycle, read by should_buy/allocation
_aggression_mode    = "neutral"
_aggression_sell_m  = 1.0
_aggression_dip_m   = 1.0
_aggression_size_m  = 1.0

# ── Cold token tracking ───────────────────────────────────────
# A token is "cold" if it has shown no buy signal in COLD_TOKEN_HOURS.
# Cold tokens get $0 allocation but stay in the watch list.
# They warm up again when a strong signal (score > 60) appears.
COLD_TOKEN_HOURS    = 2                  # hours without a signal → cold
_last_signal_ts: dict = {}              # sym → epoch of last buy signal seen
_cold_tokens: set     = set()           # tokens currently paused

# ── Opportunity reallocation ──────────────────────────────────
# When a strong new signal fires but no cash is free, we can sell
# existing positions (even at a small loss) if the expected gain
# from the new trade is at least 2× the combined loss being taken.
REALLOC_SAFETY_X       = 2.0            # expected gain must be ≥ 2× the loss
REALLOC_MIN_SCORE      = 70             # minimum buy score to trigger reallocation
REALLOC_MAX_LOSS_PCT   = 1.0           # only sell positions with < 1% unrealized loss
REALLOC_MIN_HOLD_SECS  = 3600          # position must be held ≥ 60 min before selling
REALLOC_COOLDOWN_SECS  = 7200          # 2h between reallocation events
_last_realloc_ts       = 0.0           # epoch of last reallocation

def apply_aggression_to_settings():
    """
    Apply current aggression multipliers to TOKEN_SETTINGS in place.
    Called once per cycle after compute_aggression_mode().
    """
    global _aggression_mode, _aggression_sell_m, _aggression_dip_m, _aggression_size_m

    fg_val, _  = get_fear_greed()
    btc_prices = price_history.get("BTC", [])
    btc_rsi    = compute_rsi(btc_prices) if len(btc_prices) >= 15 else 50.0

    mode, sell_m, dip_m, size_m, reason = compute_aggression_mode(fg_val, btc_rsi)

    if mode != _aggression_mode:
        log(f"  🎚️  Aggression mode → {mode.upper()} ({reason})", "INFO")

    _aggression_mode   = mode
    _aggression_sell_m = sell_m
    _aggression_dip_m  = dip_m
    _aggression_size_m = size_m

    for sym, cfg in TOKEN_SETTINGS.items():
        base = {
            "BTC":  {"sell_pct": 1.5, "buy_dip": 1.0},
            "ETH":  {"sell_pct": 2.0, "buy_dip": 1.2},
            "XRP":  {"sell_pct": 2.5, "buy_dip": 1.5},
            "SOL":  {"sell_pct": 2.5, "buy_dip": 1.5},
            "DOGE": {"sell_pct": 2.0, "buy_dip": 2.0},
            "ADA":  {"sell_pct": 2.5, "buy_dip": 2.0},
            "XLM":  {"sell_pct": 2.5, "buy_dip": 2.0},
            "HBAR": {"sell_pct": 2.5, "buy_dip": 2.0},
        }.get(sym, {"sell_pct": 2.5, "buy_dip": 2.0})

        cfg["sell_pct"] = round(base["sell_pct"] * sell_m, 2)
        cfg["buy_dip"]  = round(base["buy_dip"]  * dip_m,  2)
        # trade_usd size_m applied during allocation, not here


# ══════════════════════════════════════════════════════════════
#  RECENT PERFORMANCE ALLOCATION  (Feature 2)
# ══════════════════════════════════════════════════════════════

def recent_trade_performance(window_hours=2):
    """
    Read JOURNAL_FILE and compute per-token metrics over the last window_hours.
    Returns dict: {sym: {"trades": N, "wins": N, "total_profit": $, "avg_profit": $}}
    Minimum 2 trades required to influence allocation (avoids overreacting to 1 lucky trade).
    """
    cutoff = time.time() - window_hours * 3600
    perf   = {}

    if not os.path.exists(JOURNAL_FILE):
        return perf

    try:
        with open(JOURNAL_FILE) as f:
            for line in f:
                try:
                    entry = json.loads(line.strip())
                    if entry.get("type") != "sell":
                        continue
                    ts = datetime.fromisoformat(entry["ts"]).timestamp()
                    if ts < cutoff:
                        continue
                    sym    = entry.get("sym")
                    profit = float(entry.get("profit", 0))
                    if not sym:
                        continue
                    if sym not in perf:
                        perf[sym] = {"trades": 0, "wins": 0, "total_profit": 0.0}
                    perf[sym]["trades"]       += 1
                    perf[sym]["total_profit"] += profit
                    if profit > 0:
                        perf[sym]["wins"] += 1
                except Exception:
                    continue
    except Exception:
        pass

    # Compute avg_profit for convenience
    for sym in perf:
        t = perf[sym]["trades"]
        perf[sym]["avg_profit"] = perf[sym]["total_profit"] / t if t > 0 else 0.0

    return perf


def recent_performance_multiplier(sym, perf, min_trades=2):
    """
    Returns a trade_usd size multiplier (0.5–2.0) based on recent 2h performance.

    Thresholds:
      win_rate >= 80% + avg_profit > 0  → 2.0x (star performer)
      win_rate >= 60% + avg_profit > 0  → 1.5x (good)
      win_rate >= 40%                   → 1.0x (neutral)
      win_rate <  40%                   → 0.75x (underperforming)
      win_rate == 0% + losing trades    → 0.5x  (cut back)

    Needs at least min_trades completed trades to affect allocation.
    Returns 1.0 (neutral) if not enough data.
    """
    if sym not in perf or perf[sym]["trades"] < min_trades:
        return 1.0

    data     = perf[sym]
    wr       = data["wins"] / data["trades"]
    avg_p    = data["avg_profit"]

    if wr >= 0.80 and avg_p > 0:   return 2.0
    if wr >= 0.60 and avg_p > 0:   return 1.5
    if wr >= 0.40:                  return 1.0
    if wr >  0.00:                  return 0.75
    return 0.5


# ══════════════════════════════════════════════════════════════
#  MONTHLY SETTLEMENT
# ══════════════════════════════════════════════════════════════
def check_month_end():
    global monthly_profit, current_month, trading_capital
    global total_income, total_compounded

    now_month = datetime.now().month
    if now_month == current_month:
        return

    log("=" * 55)
    log(f"📅 MONTH END SETTLEMENT")
    log(f"   Monthly profit: ${monthly_profit:.2f}")

    if monthly_profit >= MONTHLY_INCOME:
        compound_amount = monthly_profit - MONTHLY_INCOME
        income_amount   = MONTHLY_INCOME
        log(f"   💵 Your income:    ${income_amount:.2f} — WITHDRAW THIS!")
        log(f"   📈 Compounded:     ${compound_amount:.2f} added to capital")
        trading_capital  += compound_amount
        total_income     += income_amount
        total_compounded += compound_amount
        log(f"   💼 New capital:    ${trading_capital:.2f}")
    else:
        log(f"   ⚠️  Below $300 target this month (${monthly_profit:.2f})")
        log(f"   No income withdrawn — all stays in capital")
        trading_capital  += monthly_profit
        total_compounded += monthly_profit

    log(f"   Total income earned: ${total_income:.2f}")
    log(f"   Total compounded:    ${total_compounded:.2f}")
    log("=" * 55)

    monthly_profit = 0.0
    current_month  = now_month
    save_persist()

# ══════════════════════════════════════════════════════════════
#  DAILY RESET
# ══════════════════════════════════════════════════════════════
def check_day_reset():
    global daily_profit, today
    if date.today() != today:
        status = "✅ GOAL HIT" if daily_profit >= DAILY_TARGET else "⚠️  below target"
        log(f"📅 Day ended — Profit: ${daily_profit:.2f} {status}")
        daily_profit = 0.0
        today = date.today()
    check_month_end()

# ══════════════════════════════════════════════════════════════
#  TRADE SIZE — scales with capital, uses exchange minimum
# ══════════════════════════════════════════════════════════════
def update_cold_tokens():
    """Mark tokens cold (no signal in 2h) and warm up tokens with fresh signals."""
    global _cold_tokens
    now      = time.time()
    cutoff   = now - COLD_TOKEN_HOURS * 3600
    for sym in list(TOKENS):
        if sym == "BTC":
            continue
        last = _last_signal_ts.get(sym, 0)
        if last < cutoff and sym not in positions:
            if sym not in _cold_tokens:
                _cold_tokens.add(sym)
                log(f"  🥶 {sym} marked COLD — no buy signal in {COLD_TOKEN_HOURS}h, pausing allocation")
        elif sym in _cold_tokens and last >= cutoff:
            _cold_tokens.discard(sym)
            log(f"  🔥 {sym} warmed up — signal seen, restoring allocation")

def try_opportunity_reallocation(new_sym, new_price, new_score):
    """
    When a strong signal fires but no free cash, sell held positions at a small
    loss if the expected gain from new_sym covers those losses by REALLOC_SAFETY_X.

    Can sell multiple small losers to fund one good opportunity.
    Guards:
      - new_score >= REALLOC_MIN_SCORE
      - 2h cooldown between reallocation events
      - Only sell positions held >= 60 min
      - Only sell positions with < 1% unrealized loss (not deep underwater)
      - Combined expected gain >= combined loss × REALLOC_SAFETY_X
    Returns True if reallocation was triggered.
    """
    global _last_realloc_ts
    now = time.time()

    if new_score < REALLOC_MIN_SCORE:
        return False
    if now - _last_realloc_ts < REALLOC_COOLDOWN_SECS:
        return False
    if new_sym in positions:
        return False

    prices_new   = price_history.get(new_sym, [])
    target_pct   = dynamic_sell_pct(new_sym, prices_new)

    # Find candidate positions to liquidate — sorted worst-performing first
    # (prefer to cut the weakest positions)
    candidates = []
    for sym, pos in positions.items():
        if sym == "BTC":
            continue
        buy_price = pos.get("buy_price", 0)
        if buy_price <= 0:
            continue
        cur_price = price_history.get(sym, [buy_price])[-1]
        gain_pct  = (cur_price - buy_price) / buy_price * 100
        held_secs = now - pos.get("buy_ts", now)

        # Guards: must be held long enough and not too deeply underwater
        if held_secs < REALLOC_MIN_HOLD_SECS:
            continue
        if gain_pct < -REALLOC_MAX_LOSS_PCT:
            continue   # too deep — don't cut a big loser to chase a new trade

        qty        = pos.get("qty", 0)
        loss_usd   = abs(min(0.0, (cur_price - buy_price) * qty))
        freed_usd  = cur_price * qty
        candidates.append((sym, loss_usd, freed_usd, gain_pct))

    if not candidates:
        return False

    # Sort: positions with smallest loss first (cut cheapest first)
    candidates.sort(key=lambda x: x[1])

    # Accumulate positions to sell until expected gain covers losses × safety
    to_sell      = []
    total_loss   = 0.0
    total_freed  = 0.0
    for sym, loss_usd, freed_usd, gain_pct in candidates:
        to_sell.append((sym, loss_usd, freed_usd, gain_pct))
        total_loss  += loss_usd
        total_freed += freed_usd
        expected_gain = total_freed * (target_pct / 100)
        if expected_gain >= total_loss * REALLOC_SAFETY_X:
            break   # enough freed — stop adding more positions
    else:
        # Loop completed without break — check if final tally still qualifies
        expected_gain = total_freed * (target_pct / 100)
        if expected_gain < total_loss * REALLOC_SAFETY_X:
            log(f"  ⚖️  REALLOC skipped — expected ${expected_gain:.2f} < "
                f"${total_loss:.2f} loss × {REALLOC_SAFETY_X}x for {new_sym}")
            return False

    # All checks passed — flag positions for sale
    log(f"  🔄 REALLOC → selling {[s for s,_,_,_ in to_sell]} "
        f"(total loss ~${total_loss:.2f}) to fund {new_sym} "
        f"(expected gain ~${expected_gain:.2f} = {target_pct:.2f}% of ${total_freed:.2f})")
    for sym, loss_usd, freed_usd, gain_pct in to_sell:
        positions[sym]["sell_reason"] = (
            f"realloc_opportunity: funding {new_sym} score={new_score:.0f} "
            f"loss=${loss_usd:.2f} expected_gain=${expected_gain:.2f}"
        )
        positions[sym]["_realloc_sell"] = True   # main loop picks this up

    _last_realloc_ts = now
    return True


def rebalance_trade_sizes():
    """
    Recalculate trade_usd for each token every 2 hours and after each sell.
    Reads the module-level usd_bal set by run_bot().

    Scoring per token (higher = more allocation):
      - Volume score   : 24h quote volume from exchange (liquidity)
      - Volatility     : recent ATR% from price_history (inverse — more volatile = less)
      - Win rate       : historical win rate from journal (direct)

    Total deployable = 90% of usd_bal, distributed proportionally.
    Clamped to [min_order, 40% of usd_bal] per token.
    """
    global usd_bal
    tradeable = [s for s in TOKENS if s != "BTC"]
    if not tradeable:
        return

    # ── Fetch 24h volume from exchange ───────────────────────
    volumes = {}
    try:
        data = requests.get(f"{EX.BASE_URL}/api/v3/ticker/24hr", timeout=10).json() \
               if hasattr(EX, 'BASE_URL') and 'binance' in EX.BASE_URL.lower() \
               else []
        lookup = {item["symbol"]: float(item.get("quoteVolume", 0)) for item in data} \
                 if isinstance(data, list) else {}
        for sym in tradeable:
            pair = TOKENS[sym].upper()
            volumes[sym] = lookup.get(pair, 0)
    except Exception:
        pass

    # ── Score each token ──────────────────────────────────────
    scores = {}
    for sym in tradeable:
        prices = price_history.get(sym, [])

        # ── Oscillation frequency: how many 2%+ moves in last 100 bars ──────────────
        # We scan the 1-minute candle history for windows where price moved >=2%
        # from a local reference point, alternating direction (up then down or vice versa).
        # More 2%+ swings = more buy/sell opportunities = higher allocation priority.
        #
        # Algorithm: walk the price series and track a "reference" price.
        # Each time price moves 2%+ from the reference in either direction, count it
        # as one swing and reset the reference to the current price.
        # This is similar to ZigZag indicator logic.
        # Asymmetric thresholds:
        #   DIP  threshold = 1% — catch smaller pullbacks as buy entries
        #   BOUNCE threshold = 2% — only count a recovery if it's a strong 2%+ bounce
        #
        # A quality oscillation = price dips ≥1% THEN bounces ≥2%.
        # This filters for tokens that recover strongly after small dips.
        # Three such dip+bounce cycles = near-maximum allocation boost.
        #
        # Pure uptrend (bounce+bounce+bounce) = 0 quality reversals.
        # Pure downtrend (dip+dip+dip)        = 0 quality reversals.
        DIP_THRESHOLD    = 0.01   # 1% — entry trigger
        BOUNCE_THRESHOLD = 0.02   # 2% — recovery required to count
        # Count new quality reversals since the last rebalance (last 5 bars only)
        # and ADD them to the running total in _swing_counts.
        # This way the count is monotonically increasing and never jumps around.
        if len(prices) >= 10:
            new_reversals = 0
            check_window  = list(prices)[-6:]   # last 5 moves
            ref      = check_window[0]
            last_dir = _swing_counts.get(f"_dir_{sym}", 0)
            for p in check_window[1:]:
                if ref <= 0:
                    ref = p
                    continue
                move = (p - ref) / ref
                if move <= -(DIP_THRESHOLD - 1e-9):
                    if last_dir == 1:
                        new_reversals += 1
                    last_dir = -1
                    ref = p
                elif move >= (BOUNCE_THRESHOLD - 1e-9):
                    if last_dir == -1:
                        new_reversals += 1
                    last_dir = 1
                    ref = p
            _swing_counts[f"_dir_{sym}"] = last_dir   # persist direction state
            _swing_counts[sym] = _swing_counts.get(sym, 0) + new_reversals
            freq_score = 1.0 + min(_swing_counts[sym], 6) / 6.0
        else:
            freq_score = 1.0
            if sym not in _swing_counts:
                _swing_counts[sym] = 0

        # ── Volatility: ATR% over last 20 candles (lower = safer = more allocation) ──
        if len(prices) >= 20:
            diffs   = [abs(prices[i] - prices[i-1]) / prices[i-1] * 100
                       for i in range(1, min(20, len(prices))) if prices[i-1] > 0]
            atr_pct = sum(diffs) / len(diffs) if diffs else 1.0
        else:
            atr_pct = {"ETH": 0.15, "XRP": 0.20, "SOL": 0.25, "DOGE": 0.30}.get(sym, 0.20)

        vol_score  = volumes.get(sym, 1.0)
        # Normalize volume to avoid one token dominating
        vol_norm   = min(vol_score, 1e8) / 1e6 + 1.0   # range ~1-100

        # Volatility score: bell curve centred at 0.5% ATR (ideal tradeable volatility).
        # OLD (buggy): 1/ATR → rewarded flat tokens (XLM 0.05% ATR got 20x score vs ETH 0.2% ATR)
        # NEW: min(atr/ideal, ideal/atr) → peaks at ideal, penalises both too-flat and too-wild.
        # Too flat → can't make profit. Too wild → risky. ~0.3–0.8% ATR is the sweet spot.
        _ideal_atr = 0.5
        atr_score  = min(atr_pct / _ideal_atr, _ideal_atr / max(atr_pct, 0.001))

        # Win rate bonus: 50% WR = neutral (1.0x), 80% WR = 1.6x, 30% WR = 0.6x
        wr         = _win_rates.get(sym, 0.5)
        wr_score   = max(0.3, wr * 2.0)

        # Successful-trade count multiplier: more proven wins → more allocation
        # 0 trades → 1.0x, 10 wins → 1.5x, 30+ wins → 2.0x (caps out)
        win_count  = int(_trade_counts.get(sym, 0) * _win_rates.get(sym, 0.5))
        tx_score   = 1.0 + min(win_count, 30) / 30.0

        scores[sym] = vol_norm * atr_score * wr_score * freq_score * tx_score

    # ── Recent 2h performance boost ───────────────────────────
    recent_perf = recent_trade_performance(window_hours=2)
    for sym in tradeable:
        perf_m = recent_performance_multiplier(sym, recent_perf)
        if perf_m != 1.0:
            log(f"  📈 {sym}: recent-perf multiplier {perf_m:.1f}x "
                f"(trades={recent_perf.get(sym,{}).get('trades',0)} "
                f"wr={int(recent_perf.get(sym,{}).get('wins',0)/max(recent_perf.get(sym,{}).get('trades',1),1)*100)}%)")
        scores[sym] = scores[sym] * perf_m

    # ── Apply aggression size multiplier ─────────────────────
    if _aggression_size_m != 1.0:
        for sym in tradeable:
            scores[sym] = scores[sym] * _aggression_size_m

    # ── Allocate proportionally — scale with BTC trend ───────
    # BTC bull: deploy more aggressively (95% of cash, bigger per-token)
    # BTC bear: pull back hard (70% of cash, smaller per-token)
    # BTC neutral/unknown: default (90%)
    mkt = combined_market_signal()
    deploy_pct = {"bull": 0.95, "neutral": 0.90, "bear": 0.70, "crash": 0.50}.get(mkt, 0.90)
    total_score    = sum(scores.values()) or 1.0
    deployable     = usd_bal * deploy_pct
    min_trade      = 10.0                    # Binance minimum
    max_per_token  = usd_bal * 0.30          # no single trade > 30% of total capital

    # ── Apply sizes and log ranking ──────────────────────────
    ranked = sorted(tradeable, key=lambda s: -scores[s])
    changed = []
    for sym in tradeable:
        if sym in _cold_tokens and sym not in positions:
            # Cold token — pause allocation but keep watching
            old_size = TOKEN_SETTINGS[sym].get("trade_usd", 0)
            TOKEN_SETTINGS[sym]["trade_usd"] = 0.0
            if old_size > 0:
                changed.append(sym)
            continue
        raw_size = (scores[sym] / total_score) * deployable
        size     = round(max(min_trade, min(raw_size, max_per_token)), 2)
        old_size = TOKEN_SETTINGS[sym].get("trade_usd", 0)
        TOKEN_SETTINGS[sym]["trade_usd"] = size
        if abs(size - old_size) >= 1.0:
            changed.append(sym)

    # Always log the ranked breakdown so you can see why each token got its allocation
    rank_str = "  ".join(
        f"#{i+1} {s}:${TOKEN_SETTINGS[s]['trade_usd']:.0f}"
        f"(swings={_swing_counts.get(s,0)} wr={int(_win_rates.get(s,0.5)*100)}%)"
        for i, s in enumerate(ranked)
    )
    if changed:
        log(f"  ⚖️  Allocation rebalanced → {rank_str}")
    else:
        log(f"  ⚖️  Allocation unchanged  → {rank_str}")


def trade_size(symbol):
    """Return current trade size for symbol, floored to exchange minimum."""
    pair      = TOKENS[symbol]
    size      = TOKEN_SETTINGS[symbol].get("trade_usd", 20.0)
    min_trade = EX.min_order_usd(pair)
    return round(max(size, min_trade), 2)

# ══════════════════════════════════════════════════════════════
#  STRATEGY — should_buy / should_sell
# ══════════════════════════════════════════════════════════════
def should_buy(symbol, price):
    if symbol == "BTC":
        return False
    if symbol in positions:
        return False
    if len(positions) >= MAX_OPEN_TRADES:
        return False
    if btc_crashing():
        return False
    if _stale_prices:
        return False

    prices  = price_history[symbol]
    volumes = volume_history[symbol]
    if len(prices) < 30:
        return False

    rsi = compute_rsi(prices)
    if rsi < 5.0:
        return False
    if rsi == 50.0 and len(prices) < 30:
        return False
    high  = recent_high(prices)
    trend = is_uptrend(prices)

    mkt = combined_market_signal()   # primary market context

    # Hard crash — block everything
    if mkt == "crash":
        return False

    # BTC overbought guard (RSI > 78) — don't buy into a parabolic move
    btc_prices = price_history.get("BTC", [])
    btc_rsi    = compute_rsi(btc_prices) if len(btc_prices) >= 15 else 50
    if btc_rsi > 78:
        return False

    # BTC bear market — note that apply_aggression_to_settings() already raises
    # buy_dip thresholds (dip_m=1.5 in conservative mode). Adding another 1.5x
    # multiplier here was causing alts (buy_dip=2.0) to require a 4.5% dip —
    # unreachable in typical markets, so only ETH (buy_dip=1.2) ever triggered.
    # Removed the double-penalty; aggression mode handles the bear-market tightening.
    if mkt == "bear":
        log(f"  ⚠️  {symbol} — BTC bear market; buy_dip already tightened by aggression mode")
    try:
        rule_signal, rule_reason = _strat["buy"](symbol, price, prices, rsi, high, trend, volumes)
        if not rule_signal and ACTIVE_STRATEGY == "dip_buy":
            mom_signal, mom_reason = buy_momentum(symbol, price, prices, rsi, high, trend, volumes)
            if mom_signal:
                rule_signal, rule_reason = True, f"MOMENTUM {mom_reason}"
    finally:
        pass  # no buy_dip override to restore

    ml_vote = ml_predict(symbol, prices, volumes)

    if rule_signal:
        # Record signal timestamp — used by cold token warm-up logic
        _last_signal_ts[symbol] = time.time()
        # If token was cold, it warmed up — update_cold_tokens() will log it next cycle
        _cold_tokens.discard(symbol)

        if ml_vote == "SELL":
            log(f"  ⏸  {symbol} — Rules say BUY but ML says SELL — skipping (caution)")
            log_decision_data(symbol, price, "HOLD", f"ML_BLOCK: rules=BUY ml=SELL {rule_reason}")
            return False
        ml_note = f"ML={ml_vote or 'n/a'}"

        # Check if we have enough free cash — if not, try opportunity reallocation
        trade_usd = TOKEN_SETTINGS[symbol].get("trade_usd", 0)
        if trade_usd <= 0 or usd_bal < trade_usd:
            score = score_token(symbol, price)
            realloc = try_opportunity_reallocation(symbol, price, score)
            if not realloc:
                log(f"  ⏸  {symbol} — signal! but no free cash and realloc not triggered")
                return False
            # Reallocation flagged — positions will be sold in main loop this cycle
            # Return False here; the buy will fire next cycle once cash is freed
            log(f"  ⏳ {symbol} — realloc triggered, will buy next cycle once cash clears")
            return False

        log(f"  📉 BUY {symbol} @ ${price:.6f} — BTC={mkt} {ml_note} {rule_reason}")
        log_decision_data(symbol, price, "BUY", f"mkt={mkt} {ml_note} {rule_reason}")
        return True
    return False

def should_sell(symbol, price):
    """Only sell in profit — NEVER sell at a loss."""
    if symbol == "BTC":
        return False
    if symbol not in positions:
        return False

    pos       = positions[symbol]
    buy_price = pos["buy_price"]

    if buy_price <= 0:
        log(f"  ⚠️  {symbol} buy_price is 0 — skipping sell check", "WARN")
        return False

    gain_pct = ((price - buy_price) / buy_price) * 100

    # ── Crash profit-buffer stop-loss ─────────────────────────────────────
    # Normally we NEVER sell at a loss. But in a CONFIRMED crash, if today's
    # profits are large enough to absorb this loss AND still exceed the daily
    # target, cutting now prevents a small loss from becoming a catastrophic one.
    #
    # Conditions (ALL must be true):
    #   1. Confirmed crash (BTC down ≥ BTC_CRASH_PCT from recent high)
    #   2. We are AT A LOSS on this position (price < buy_price)
    #   3. daily_profit - loss_usd >= DAILY_TARGET  (we keep our target even after cut)
    #   4. daily_profit > DAILY_TARGET * 1.5        (meaningful buffer, not a marginal case)
    #
    # Example: target=$10, made=$35 today, this position at -$8
    #   $35 - $8 = $27 >= $10 → cut it. Walk away with $27 profit on the day.
    if gain_pct < 0 and btc_drop_pct() >= BTC_CRASH_PCT:
        trade_usd  = TOKEN_SETTINGS[symbol].get("trade_usd", 20.0)
        loss_usd   = abs(gain_pct / 100) * trade_usd
        net_profit = daily_profit - loss_usd
        if daily_profit > DAILY_TARGET * 1.5 and net_profit >= DAILY_TARGET:
            reason = (f"crash_stoploss: mkt=crash daily=${daily_profit:.2f} "
                      f"loss=-${loss_usd:.2f} net=${net_profit:.2f} >= target=${DAILY_TARGET:.2f}")
            log(f"  🛑 CRASH STOP-LOSS {symbol} @ ${price:.6f} — "
                f"taking -{abs(gain_pct):.2f}% loss (${loss_usd:.2f}) "
                f"| daily ${daily_profit:.2f} → net ${net_profit:.2f} still beats ${DAILY_TARGET:.2f} target")
            positions[symbol]["sell_reason"] = reason
            log_decision_data(symbol, price, "SELL", reason)
            return True

    # Standard guard — no sell at a loss unless crash stop-loss above fired
    if price <= buy_price:
        return False
    prices   = price_history[symbol]
    volumes  = volume_history[symbol]
    rsi      = compute_rsi(prices)

    # ── Dollar target: 5% of deployed amount → always sell ────────────────
    # Example: deployed $40 into ETH → sell the moment profit hits $2.00
    # This fires regardless of % gain — captures real dollars, not just ratios.
    qty        = pos.get("qty", 0)
    deployed   = qty * buy_price
    profit_usd = (price - buy_price) * qty
    dollar_target = deployed * 0.05
    if profit_usd >= dollar_target and dollar_target > 0:
        reason = f"dollar_target ${profit_usd:.2f} >= 5% of ${deployed:.2f} deployed"
        log(f"  💵 DOLLAR TARGET {symbol} @ ${price:.6f} — "
            f"profit ${profit_usd:.2f} hit 5% of deployed ${deployed:.2f} | +{gain_pct:.2f}%")
        positions[symbol]["sell_reason"] = "dollar_target_5pct"
        log_decision_data(symbol, price, "SELL", reason)
        return True

    # Daily target hit — close everything profitable
    if daily_profit >= DAILY_TARGET and gain_pct > 0:
        log(f"  🎯 TARGET HIT — selling {symbol} to lock in +{gain_pct:.2f}% (today: ${daily_profit:.2f})")
        positions[symbol]["sell_reason"] = "daily_target"
        return True

    # BTC crash emergency exit
    if btc_crashing() and gain_pct > 0:
        log(f"  🚨 EMERGENCY EXIT {symbol} @ ${price:.6f} — BTC crashing! Locking +{gain_pct:.2f}% profit now")
        positions[symbol]["sell_reason"] = "btc_crash_emergency"
        return True

    # Dynamic trailing stop
    peak = pos.get("peak_price", buy_price)
    if peak > buy_price * 1.01:
        peak_gain = (peak - buy_price) / buy_price * 100
        if peak_gain >= 20:
            trail_pct = 0.5
        elif peak_gain >= 10:
            trail_pct = 0.75
        elif peak_gain >= 5:
            trail_pct = 1.0
        else:
            trail_pct = 1.5
        trail_trigger = peak * (1 - trail_pct / 100)
        if price <= trail_trigger and price > buy_price:
            log(f"  📈 TRAILING STOP {symbol} @ ${price:.6f} — "
                f"dropped {trail_pct}% from peak ${peak:.6f} "
                f"(peak gain was +{peak_gain:.1f}%), locking +{gain_pct:.2f}%")
            positions[symbol]["sell_reason"] = f"trailing_stop peak={peak:.4f} trail={trail_pct}%"
            return True

    mkt     = combined_market_signal()
    ml_vote = ml_predict(symbol, prices, volumes)

    # BTC bear market — sell faster, don't wait for the full target
    # If BTC is falling and we have any meaningful gain, lock it in now.
    if mkt in ("bear", "crash") and gain_pct >= 0.5:
        reason = f"btc_{mkt}_early_exit gain={gain_pct:.2f}%"
        log(f"  📈 SELL {symbol} @ ${price:.6f} — BTC={mkt} locking +{gain_pct:.2f}% early")
        positions[symbol]["sell_reason"] = reason
        log_decision_data(symbol, price, "SELL", reason)
        return True

    # ── Momentum hold: BTC or ETH surging 4%+ → wait 5 min for better exit ──
    # If market is pumping hard and we're already in profit, pause the sell
    # for up to MOMENTUM_HOLD_MINUTES minutes to chase MOMENTUM_HOLD_TARGET_PCT.
    # After the timer expires we sell at whatever gain we have (don't hold forever).
    now = time.time()
    hold_until  = positions[symbol].get("momentum_hold_until", 0)
    hold_target = positions[symbol].get("momentum_hold_target_pct", MOMENTUM_HOLD_TARGET_PCT)

    if hold_until > 0:
        # We're already in a momentum hold period
        remaining = hold_until - now
        if gain_pct >= hold_target:
            reason = f"momentum_hold_target_hit gain={gain_pct:.2f}% >= {hold_target}%"
            log(f"  🚀 MOMENTUM SELL {symbol} @ ${price:.6f} — hit {hold_target}% target! +{gain_pct:.2f}%")
            positions[symbol].pop("momentum_hold_until", None)
            positions[symbol].pop("momentum_hold_target_pct", None)
            positions[symbol]["sell_reason"] = reason
            log_decision_data(symbol, price, "SELL", reason)
            return True
        if remaining > 0:
            log(f"  ⏳ MOMENTUM HOLD {symbol} — waiting for {hold_target}% "
                f"(now +{gain_pct:.2f}%, {remaining:.0f}s left)")
            log_decision_data(symbol, price, "HOLD",
                f"momentum_hold waiting gain={gain_pct:.2f}% target={hold_target}% secs_left={remaining:.0f}")
            return False
        else:
            # Timer expired — sell at whatever we have
            reason = f"momentum_hold_expired gain={gain_pct:.2f}% (target {hold_target}% not reached in {MOMENTUM_HOLD_MINUTES}min)"
            log(f"  📈 SELL {symbol} @ ${price:.6f} — momentum hold expired, locking +{gain_pct:.2f}%")
            positions[symbol].pop("momentum_hold_until", None)
            positions[symbol].pop("momentum_hold_target_pct", None)
            positions[symbol]["sell_reason"] = reason
            log_decision_data(symbol, price, "SELL", reason)
            return True

    # BTC bull market — hold through normal sell signal if trend still strong
    # Lower the effective sell threshold slightly to ride the bull run.
    rule_signal, rule_reason = _strat["sell"](symbol, price, buy_price, rsi, prices)

    if rule_signal:
        # In a bull market, if EMA is still bullish and RSI not overbought, hold a bit longer
        if mkt == "bull":
            ema_cross = compute_ema_cross(prices)
            if ema_cross == "bull" and rsi < TOKEN_SETTINGS[symbol]["rsi_sell"] and gain_pct < TOKEN_SETTINGS[symbol]["sell_pct"] * 1.5:
                log(f"  ⏳ HOLD {symbol} — BTC bull + EMA bull, waiting for bigger gain (now +{gain_pct:.2f}%)")
                log_decision_data(symbol, price, "HOLD", f"bull_hold ema=bull gain={gain_pct:.2f}%")
                return False

        # Check for BTC/ETH surge — enter momentum hold instead of selling now
        if btc_or_eth_surging():
            hold_end = now + MOMENTUM_HOLD_MINUTES * 60
            positions[symbol]["momentum_hold_until"]      = hold_end
            positions[symbol]["momentum_hold_target_pct"] = MOMENTUM_HOLD_TARGET_PCT
            log(f"  🚀 MOMENTUM HOLD {symbol} — BTC/ETH surging {MOMENTUM_HOLD_SURGE_PCT}%+! "
                f"Pausing sell for {MOMENTUM_HOLD_MINUTES}min to chase {MOMENTUM_HOLD_TARGET_PCT}% "
                f"(currently +{gain_pct:.2f}%)")
            log_decision_data(symbol, price, "HOLD",
                f"momentum_hold_start surge={MOMENTUM_HOLD_SURGE_PCT}%+ gain={gain_pct:.2f}% "
                f"target={MOMENTUM_HOLD_TARGET_PCT}% wait={MOMENTUM_HOLD_MINUTES}min")
            return False

        log(f"  📈 SELL {symbol} @ ${price:.6f} — BTC={mkt} Rules✅ {rule_reason} ML={ml_vote or 'n/a'} +{gain_pct:.2f}%")
        positions[symbol]["sell_reason"] = rule_reason
        log_decision_data(symbol, price, "SELL", f"rules mkt={mkt} {rule_reason} ml={ml_vote} gain={gain_pct:.2f}%")
        return True

    if ml_vote == "SELL" and gain_pct > 0:
        reason = f"ml_sell RSI={rsi:.1f} gain={gain_pct:.2f}%"
        log(f"  📈 SELL {symbol} @ ${price:.6f} — BTC={mkt} ML=SELL +{gain_pct:.2f}% RSI={rsi:.1f}")
        positions[symbol]["sell_reason"] = reason
        log_decision_data(symbol, price, "SELL", f"mkt={mkt} {reason}")
        return True
    return False

# ══════════════════════════════════════════════════════════════
#  PROFIT RECORDING
# ══════════════════════════════════════════════════════════════
def record_profit(amount):
    global daily_profit, monthly_profit, total_all_profit
    daily_profit     += amount
    monthly_profit   += amount
    total_all_profit += amount

    emoji = "🚀" if amount > 50 else "💰" if amount > 10 else "✅"
    log(f"  {emoji} Profit: +${amount:.2f} | Today: ${daily_profit:.2f} | Month: ${monthly_profit:.2f} | All time: ${total_all_profit:.2f}")

    if daily_profit >= DAILY_TARGET:
        log(f"  🎯 Daily target hit! ${daily_profit:.2f} today")
    if daily_profit >= 100:
        log(f"  🔥 BIG DAY! ${daily_profit:.2f} profit today!")

    save_persist()

# ══════════════════════════════════════════════════════════════
#  DASHBOARD
# ══════════════════════════════════════════════════════════════
def print_dashboard(prices_now):
    days_in_month = 30
    projected     = (monthly_profit / max(datetime.now().day, 1)) * days_in_month

    print("\n" + "═"*60)
    print(f"  🤖 SIMPLEBOT v{BOT_VERSION} [{_EXCH_NAME}]  |  {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("═"*60)
    _cap_display = f"${usd_bal:.2f} deployed"
    if _max_bal is not None:
        _cap_display += f"  (--max=${_max_bal:.0f})"
    print(f"  💼 Trading Capital   : {_cap_display}")
    print(f"  📅 Today's Profit    : ${daily_profit:.2f}  (target: ${DAILY_TARGET:.0f}+)")
    print(f"  📆 Month Profit      : ${monthly_profit:.2f}  (projected: ${projected:.0f}/mo)")
    print(f"  💵 Monthly Income    : ${MONTHLY_INCOME:.0f} withdrawn  |  rest compounded")
    print(f"  📈 Total Compounded  : ${total_compounded:.2f}")
    print(f"  💰 Total Income Paid : ${total_income:.2f}")
    print(f"  🏆 All-time Profit   : ${total_all_profit:.2f}")
    fg_val, fg_label = get_fear_greed()
    fg_icon = "🟢" if fg_val <= 24 else "🔵" if fg_val <= 49 else "🟡" if fg_val <= 74 else "🔴"
    src_icon  = "🔴 STALE" if _stale_prices else f"✅ {_last_price_source}"
    print(f"  Strategy: [{ACTIVE_STRATEGY}]  |  {fg_icon} Fear & Greed: {fg_val} ({fg_label})")
    print(f"  📡 Price source: {src_icon}  |  Mode: {'⚡ EMERGENCY' if _in_emergency else '🟢 normal'}")
    print("─"*60)
    for sym in TOKENS:
        price  = prices_now.get(sym, 0)
        prices = price_history[sym]
        rsi    = compute_rsi(prices)
        stoch  = compute_stoch_rsi(prices)
        trend  = "↑" if is_uptrend(prices) else "↓"
        _, _, macd_hist = compute_macd(prices)
        macd_arrow  = "▲" if macd_hist > 0 else "▼"
        ema_cross   = compute_ema_cross(prices)
        ema_icon    = {"bull": "▲", "bear": "▼", "neutral": "·"}.get(ema_cross, "·")
        vol_sig     = compute_volume_signal(volume_history[sym])
        vol_icon    = {"high": "🔥", "normal": "·", "low": "↘"}.get(vol_sig, "·")
        if sym in positions:
            pos      = positions[sym]
            gain_pct = ((price - pos["buy_price"]) / pos["buy_price"]) * 100 if pos["buy_price"] > 0 else 0.0
            peak     = pos.get("peak_price", pos["buy_price"])
            trail    = f" ⛰{((price-peak)/peak*100):+.1f}%" if peak > pos["buy_price"] * 1.01 else ""
            status   = f"HOLDING {gain_pct:+.2f}%{trail}"
        else:
            status = "watching"
        print(f"  {sym:<5} ${price:<10.4f} RSI:{rsi:<5.1f} StRSI:{stoch:<5.0f} MACD:{macd_arrow} EMA:{ema_icon} Vol:{vol_icon} {trend} {status}")
    btc     = btc_history[-1] if btc_history else 0
    eth     = eth_history[-1] if eth_history else 0
    mkt     = combined_market_signal()
    btc_mom = btc_momentum_signal()
    eth_mom = eth_momentum_signal()
    mkt_icons = {
        "bull":    "🟢 BULL  — deploying more, holding longer",
        "neutral": "⬜ neutral — normal rules",
        "bear":    "🟠 BEAR  — raising entry bar, exiting faster",
        "crash":   "🔴 CRASH — all buys paused, emergency exits active",
    }
    print(f"\n  BTC ${btc:<10.2f} mom={btc_mom:+.3f}  |  ETH ${eth:<8.2f} mom={eth_mom:+.3f}  |  Market: {mkt_icons.get(mkt, mkt)}")
    print("═"*60 + "\n")

# ══════════════════════════════════════════════════════════════
#  RUN SUMMARY
# ══════════════════════════════════════════════════════════════
def _runtime_str(start):
    secs = int(time.time() - start)
    h, m = divmod(secs // 60, 60)
    s    = secs % 60
    return f"{h}h {m}m {s}s"

def _print_run_summary(run_start, run_start_str, trades):
    duration = _runtime_str(run_start)
    buys     = [t for t in trades if t["side"] == "BUY"]
    sells    = [t for t in trades if t["side"] == "SELL"]
    profit   = sum(t["profit"] for t in sells)

    lines = []
    lines.append("═" * 55)
    lines.append("📋  RUN SUMMARY")
    lines.append("═" * 55)
    lines.append(f"  Started    : {run_start_str}")
    lines.append(f"  Stopped    : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append(f"  Runtime    : {duration}")
    lines.append(f"  Exchange   : {_EXCH_NAME}")
    lines.append(f"  Strategy   : {ACTIVE_STRATEGY}")
    lines.append("")
    lines.append(f"  Trades     : {len(trades)} total  ({len(buys)} buys / {len(sells)} sells)")
    lines.append(f"  Profit     : ${profit:.2f} this run")
    lines.append(f"  Today      : ${daily_profit:.2f}")
    lines.append(f"  This month : ${monthly_profit:.2f}")
    lines.append(f"  All time   : ${total_all_profit:.2f}")
    lines.append(f"  Capital    : ${trading_capital:.2f}")
    lines.append("")

    if sells:
        lines.append("  Closed trades:")
        for t in sells:
            arrow = "✅" if t["profit"] >= 0 else "❌"
            lines.append(f"    {arrow} {t['sym']:<5} SELL ${t['price']:.6f}  qty:{t['qty']:.4f}  P&L: ${t['profit']:.2f}")

    if positions:
        lines.append("")
        lines.append("  Open positions (still holding):")
        for sym, pos in positions.items():
            lines.append(f"    🔵 {sym:<5} bought @ ${pos['buy_price']:.6f}  qty:{pos['qty']:.4f}"
                         + ("  [seeded]" if pos.get("seeded") else ""))

    lines.append("")
    lines.append(f"  Tokens traded : {', '.join(TOKENS.keys())}")
    lines.append("═" * 55)

    summary = "\n".join(lines)
    print("\n" + summary)

    summary_file = os.path.join(_BOT_DIR, _EXCH_DIR, f"run_summary_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt")
    with open(summary_file, "w") as f:
        f.write(summary + "\n")
    log(f"  📄 Summary saved → {summary_file}")

# ══════════════════════════════════════════════════════════════
#  MAIN LOOP
# ══════════════════════════════════════════════════════════════
def seed_existing_positions():
    """
    On startup, check exchange balances for any tokens we trade.
    If we already hold some, register them at today's live price as baseline.
    The bot will sell when price rises above that — never below.
    """
    log("🔍 Checking existing token balances...")
    try:
        balances = EX.get_balances()
    except Exception as e:
        log(f"   Could not fetch balances: {e}", "WARN")
        return

    for sym, pair in TOKENS.items():
        if sym == "BTC":
            log(f"   ⏭  BTC — skipped (used as market signal only, not traded)")
            continue
        if sym in positions:
            pos = positions[sym]
            log(f"   ✅ {sym}: already restored from persist — buy_price=${pos['buy_price']:.6f}  qty={pos['qty']:.4f}")
            continue
        qty = balances.get(sym, 0.0)
        if qty < 0.01:
            log(f"   —  {sym}: no balance ({qty:.6f})")
            continue
        if EX.fmt_qty(pair, qty) <= 0:
            log(f"   ⚠️  {sym}: balance {qty:.6f} is dust (below step size) — skipping seed, slot stays free", "WARN")
            continue

        price = get_price(pair)
        if not price:
            log(f"   ⚠️  {sym}: found {qty:.4f} but price not available yet — will pick up next cycle", "WARN")
            continue

        positions[sym] = {
            "buy_price":  price,
            "peak_price": price,
            "qty":        qty,
            "time":       time.time(),
            "seeded":     True,
        }
        log(f"   📦 {sym}: found {qty:.4f} — tracking at ${price:.6f} (will sell on rise)")

    seeded = [s for s, p in positions.items() if p.get("seeded")]
    if seeded:
        log(f"   ✅ Seeded positions: {', '.join(seeded)}")
    else:
        log("   No existing token holdings found.")

    # ── Startup dust sweep ────────────────────────────────────────
    # Remove any positions whose qty is below the exchange step size
    # (rounds to 0 via fmt_qty). These are un-sellable dust that would
    # otherwise block fresh buys for that token indefinitely.
    _dust_removed = []
    for _sym in list(positions.keys()):
        try:
            _pair     = EX.pair(_sym)
            _qty      = positions[_sym].get("qty", 0.0)
            _rounded  = EX.fmt_qty(_pair, _qty)
            if _rounded <= 0:
                _dust_removed.append(_sym)
                del positions[_sym]
        except Exception:
            pass
    if _dust_removed:
        log(f"   🧹 Startup dust sweep: removed {_dust_removed} "
            f"— slots freed for fresh buys", "WARN")
        save_persist()
    else:
        log("   ✅ No dust positions found.")


def run():
    log(f"🚀 SimpleBot v{BOT_VERSION} [{_EXCH_NAME}] starting...")
    log(f"   Capital: ${trading_capital:.2f}")
    log(f"   Monthly income: ${MONTHLY_INCOME:.0f} | Rest compounded")
    log(f"   Daily target: ${DAILY_TARGET:.0f}+ (no ceiling)")
    log(f"   Rule: NEVER sell at a loss")
    log(f"   Runtime files: {os.path.join(_BOT_DIR, _EXCH_DIR)}/")
    log("   Press Ctrl+C to stop\n")

    load_persist()

    notify(f"✅ Bot started",
           f"SimpleBot v{BOT_VERSION} [{_EXCH_NAME}] running\nCapital: ${trading_capital:.2f} | Strategy: {ACTIVE_STRATEGY}",
           priority="default")

    load_token_config()
    load_ml_models()

    log("📡 Fetching initial prices and history...")
    try:
        feed = get_all_prices()
        btc_pair = TOKENS.get("BTC", "")
        btc_now  = feed.get(btc_pair, 0)
        if btc_now:
            btc_history.append(btc_now)
        eth_pair = TOKENS.get("ETH", "")
        eth_now  = feed.get(eth_pair, 0)
        if eth_now:
            eth_history.append(eth_now)
        log(f"   Prices loaded from {_last_price_source}")
    except Exception as e:
        log(f"   Initial price fetch failed: {e} — seed may be incomplete", "WARN")

    # Pre-load real historical candles so indicators are meaningful from minute 1
    log("   Loading historical candles for warm indicators...")
    # All tokens use 5m candles for RSI/MACD.
    # 1m candles in a flat market are often all-gains or identical → avg_loss=0 → RSI=100.
    # 5m bars aggregate enough real trading activity to show meaningful price deltas,
    # even for liquid tokens like BTC/ETH during quiet periods.
    # 100 × 5m = ~8h of history — more than enough for RSI(14) and MACD(26+9).
    _CANDLE_INTERVAL = "5m"
    warmed = []
    failed = []
    for sym, pair in TOKENS.items():
        try:
            candles  = EX.get_klines(pair, interval=_CANDLE_INTERVAL, limit=100, with_volume=True)
            if candles and len(candles) >= 15:
                price_history[sym]  = [c[0] for c in candles]
                volume_history[sym] = [c[1] for c in candles]
                warmed.append(f"{sym}({len(candles)}@{_CANDLE_INTERVAL})")
            else:
                failed.append(f"{sym}(got {len(candles) if candles else 0})")
        except Exception as e:
            failed.append(f"{sym}(err:{e})")
    # Fallback: seed from 1h CSV data if live klines failed
    if failed:
        import csv as _csv
        data_dir = os.path.join(_BOT_DIR, "data")
        for entry in list(failed):
            sym = entry.split("(")[0]
            csv_path = os.path.join(data_dir, f"{sym}_1h.csv")
            if os.path.exists(csv_path):
                try:
                    closes = []
                    with open(csv_path) as _f:
                        reader = _csv.DictReader(_f)
                        for row in reader:
                            closes.append(float(row["close"]))
                    if len(closes) >= 15:
                        price_history[sym] = closes[-100:]
                        failed.remove(entry)
                        warmed.append(f"{sym}(csv:{len(closes[-100:])})")
                except Exception:
                    pass
    if warmed:
        log(f"   ✅ Candles loaded: {' '.join(warmed)} — RSI/MACD ready immediately")
    if failed:
        log(f"   ⚠️  Candle load failed: {' '.join(failed)} — RSI needs warmup", "WARN")

    # ── Cold token warm-seed for first-ever run (no persist file yet) ────
    # load_persist() restores _last_signal_ts from disk on all subsequent runs.
    # On the very first run there is no persist file, so seed all tokens with
    # now so they start warm instead of instantly going cold.
    _now = time.time()
    for sym in TOKENS:
        if sym != "BTC" and sym not in _last_signal_ts:
            _last_signal_ts[sym] = _now
    log(f"   ✅ Cold tracking active — {len([s for s in _last_signal_ts if s != 'BTC'])} tokens warm")

    # Load 1h candles for ML models (trained on hourly data)
    log("   Loading 1h candles for ML models...")
    refresh_1h_candles()

    seed_existing_positions()
    discover_wallet_tokens()

    iteration           = 0
    sleep_interval      = CHECK_INTERVAL
    run_start           = time.time()
    run_start_str       = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    trades_this_run     = []
    _last_config_reload   = time.time()
    _last_history_save    = time.time()
    _last_state_write     = 0
    _last_deposit_check   = 0
    _last_rebalance       = 0
    _last_1h_refresh      = time.time()   # just loaded at startup
    _last_candle_refresh  = time.time()   # 5-min candle refresh
    global usd_bal

    # Seed usd_bal from exchange at startup so deposit watcher
    # doesn't false-fire on every restart (comparing real balance vs 0.0)
    try:
        _startup_bal  = EX.get_balances()
        _live_usd     = _startup_bal.get("USD", 0.0)

        if _max_bal is not None:
            # --max flag: use the lower of live balance and the requested cap
            usd_bal = min(_live_usd, _max_bal)
            if _live_usd < _max_bal:
                log(f"   💵 --max=${_max_bal:.2f} requested but live balance is only ${_live_usd:.2f} — using ${usd_bal:.2f}")
            else:
                log(f"   💵 Starting cash: ${usd_bal:.2f} (capped at --max=${_max_bal:.2f}, live=${_live_usd:.2f})")
        else:
            usd_bal = _live_usd
            log(f"   💵 Starting cash: ${usd_bal:.2f}")

    except Exception as _e:
        usd_bal = 0.0
        log(f"   ⚠️  Could not fetch startup balance: {_e} — deposit watcher will skip first check", "WARN")

    _last_balance_check = time.time()   # suppress immediate balance refresh too

    _load_win_rates()

    while True:
        try:
            iteration += 1
            check_day_reset()
            prices_now = {}

            # Save persist every 5 minutes
            if time.time() - _last_history_save > 300:
                save_persist()
                _last_history_save = time.time()

            # ── Deposit watcher — every 5 minutes ────────────────
            if time.time() - _last_deposit_check > 300:
                try:
                    live_bal = EX.get_balances()
                    new_usd  = live_bal.get("USD", 0.0)
                    # Respect --max cap: never auto-expand above the requested ceiling
                    if _max_bal is not None:
                        new_usd = min(new_usd, _max_bal)
                    if new_usd > usd_bal + 1.0:
                        log(f"  💵 New cash detected: ${usd_bal:.2f} → ${new_usd:.2f} — rebalancing and looking to buy")
                        usd_bal = new_usd
                        _last_balance_check = time.time()
                        # Rebalance so new cash is distributed across tokens immediately
                        rebalance_trade_sizes()
                        _last_rebalance = time.time()
                    for sym, pair in list(TOKENS.items()):
                        if sym == "BTC":
                            continue
                        qty = live_bal.get(sym, 0.0)
                        if qty < 0.01:
                            continue
                        if EX.fmt_qty(pair, qty) <= 0:
                            continue  # dust balance — don't seed, slot stays free
                        if sym not in positions:
                            price = get_price(pair)
                            if price:
                                positions[sym] = {
                                    "buy_price":  price,
                                    "peak_price": price,
                                    "qty":        qty,
                                    "time":       time.time(),
                                    "seeded":     True,
                                }
                                log(f"  📦 Deposit detected: {qty:.4f} {sym} @ ${price:.6f} — tracking, will sell on profit")
                        else:
                            known_qty = positions[sym].get("qty", 0)
                            if qty > known_qty * 1.05:
                                log(f"  📦 {sym} balance increased: {known_qty:.4f} → {qty:.4f} (deposit)")
                                positions[sym]["qty"] = qty
                    _last_deposit_check = time.time()
                except Exception as e:
                    log(f"  ⚠️  Deposit check failed: {e}", "WARN")

            # Every 60s: refresh candles so RSI/MACD use real OHLC data.
            # Low-volume tokens (ADA, HBAR, DOGE, XLM) use 5m candles because their
            # All tokens use 5m candles — even liquid tokens (BTC/ETH/SOL) produce
            # RSI=100 flatlines in quiet markets when 1m bars show no losses.
            # 5m bars aggregate enough activity for reliable RSI/MACD signals.
            if time.time() - _last_candle_refresh > 60:
                for sym, pair in list(TOKENS.items()):
                    try:
                        candles  = EX.get_klines(pair, interval="5m", limit=100,
                                                 with_volume=True)
                        if candles and len(candles) >= 15:
                            price_history[sym]  = [c[0] for c in candles]
                            volume_history[sym] = [c[1] for c in candles]
                    except Exception:
                        pass
                _last_candle_refresh = time.time()

            # Hourly: reload token config + wallet discovery + win rates
            if time.time() - _last_config_reload > 3600:
                log("🔄 Hourly refresh — reloading token config + wallet scan + win rates")
                load_token_config()
                discover_wallet_tokens()
                _load_win_rates()
                try:
                    live_bal = EX.get_balances()
                    for sym, pair in list(TOKENS.items()):
                        if sym == "BTC":
                            continue
                        qty = live_bal.get(sym, 0.0)
                        if qty < 0.01:
                            continue
                        if EX.fmt_qty(pair, qty) <= 0:
                            log(f"  ⚠️  {sym}: hourly balance {qty:.6f} is dust (below step size) — skipping pick-up", "WARN")
                            continue
                        if sym not in positions:
                            price = get_price(pair)
                            if price:
                                positions[sym] = {
                                    "buy_price":  price,
                                    "peak_price": price,
                                    "qty":        qty,
                                    "time":       time.time(),
                                    "seeded":     True,
                                }
                                log(f"  📦 Hourly pick-up: {sym} {qty:.4f} @ ${price:.6f} — will sell on profit")
                        else:
                            known_qty = positions[sym].get("qty", 0)
                            if qty > known_qty * 1.05:
                                log(f"  📦 {sym} balance grew: {known_qty:.4f} → {qty:.4f} (deposit detected)")
                                positions[sym]["qty"] = qty
                except Exception as e:
                    log(f"  ⚠️  Mid-run balance check failed: {e}", "WARN")
                _last_config_reload = time.time()

            # ── Fetch all prices ──────────────────────────────────
            try:
                feed = get_all_prices()

                btc_pair = TOKENS.get("BTC", "")
                btc_now  = feed.get(btc_pair, 0)
                if btc_now:
                    btc_history.append(btc_now)
                    if len(btc_history) > 120:
                        btc_history.pop(0)

                eth_pair = TOKENS.get("ETH", "")
                eth_now  = feed.get(eth_pair, 0)
                if eth_now:
                    eth_history.append(eth_now)
                    if len(eth_history) > 120:
                        eth_history.pop(0)

                global _prev_prices, _spike_token
                _spike_token = None
                for sym, pair in TOKENS.items():
                    price = feed.get(pair, 0)
                    if not price:
                        continue
                    prices_now[sym] = price

                    prev = _prev_prices.get(sym)
                    if prev and prev > 0:
                        cycle_move = abs(price - prev) / prev * 100
                        if cycle_move >= 2.0:
                            direction = "▲" if price > prev else "▼"
                            log(f"  ⚡ SPIKE {sym} {direction}{cycle_move:.1f}% in {sleep_interval}s — emergency mode!")
                            _spike_token = sym

                    if iteration % 15 == 0:   # throttle: append live tick every ~60s not every 4s
                        price_history[sym].append(price)
                    # Approximate volume tick: price delta as proxy (real volume fetched at startup)
                    if len(price_history[sym]) >= 2:
                        vol_tick = abs(price_history[sym][-1] - price_history[sym][-2]) * price
                        volume_history[sym].append(vol_tick)
                        if len(volume_history[sym]) > 100:
                            volume_history[sym].pop(0)
                    if len(price_history[sym]) > 100:
                        price_history[sym].pop(0)

                _prev_prices = dict(prices_now)

            except Exception as e:
                log(f"Price feed error: {e} — using cache", "WARN")
                for sym, pair in TOKENS.items():
                    price = get_price(pair)
                    if price:
                        prices_now[sym] = price

            # ── Two-speed interval ────────────────────────────────
            btc_drop = 0.0
            if len(btc_history) >= 10:
                recent_peak = max(btc_history[-10:])
                btc_drop    = ((recent_peak - btc_history[-1]) / recent_peak) * 100

            in_emergency  = btc_drop >= 2.0 or _spike_token is not None
            _in_emergency = in_emergency
            sleep_interval = CHECK_INTERVAL_EMERGENCY if in_emergency else CHECK_INTERVAL

            if in_emergency and iteration % 5 == 0:
                reason = f"BTC down {btc_drop:.1f}%" if btc_drop >= 2.0 else f"spike on {_spike_token}"
                log(f"  ⚡ EMERGENCY MODE ({reason}) — checking every {sleep_interval}s")

            # Dashboard
            dash_every = 20 if in_emergency else 60
            if iteration % dash_every == 1:
                print_dashboard(prices_now)
                min_trade = min(trade_size(s) for s in TOKENS if s != "BTC")
                if usd_bal < min_trade and len(positions) >= 1:
                    log(f"  💤 Waiting — ${usd_bal:.2f} USD available, need ${min_trade:.2f} to buy. Holding {len(positions)} position(s).")

            # ── Write live state file every 2 minutes ────────────
            if time.time() - _last_state_write >= 120:
                try:
                    token_states = {}
                    for sym in TOKENS:
                        price  = prices_now.get(sym, 0)
                        prices = price_history[sym]
                        rsi    = compute_rsi(prices)
                        stoch  = compute_stoch_rsi(prices)
                        _, _, macd_hist = compute_macd(prices)
                        ema    = compute_ema_cross(prices)
                        vol    = compute_volume_signal(volume_history[sym])
                        trend  = is_uptrend(prices)
                        _, mid, lower = compute_bollinger(prices)
                        pos    = positions.get(sym)

                        skip_reason = ""
                        if sym in positions:
                            gain = ((price - pos["buy_price"]) / pos["buy_price"] * 100) if pos and pos["buy_price"] > 0 else 0
                            skip_reason = f"holding {gain:+.2f}%"
                        elif _stale_prices:
                            skip_reason = "stale prices"
                        elif len(positions) >= MAX_OPEN_TRADES:
                            skip_reason = "max trades open"
                        elif sym != "BTC" and btc_crashing():
                            skip_reason = "BTC crashing"
                        elif not trend:
                            skip_reason = "downtrend"
                        elif macd_hist <= 0:
                            skip_reason = "MACD bearish"
                        elif ema == "bear":
                            skip_reason = "EMA bearish"
                        elif stoch > 70:
                            skip_reason = f"StochRSI={stoch:.0f} overbought"
                        elif rsi == 50 and len(prices) < 15:
                            skip_reason = "warming up..."
                        else:
                            skip_reason = "watching for signal"

                        token_states[sym] = {
                            "price":       price,
                            "rsi":         round(rsi, 1),
                            "stoch_rsi":   round(stoch, 1),
                            "macd_hist":   round(macd_hist, 8),
                            "ema":         ema,
                            "volume":      vol,
                            "trend":       "up" if trend else "down",
                            "skip_reason": skip_reason,
                            "holding":     pos is not None,
                            "buy_price":   pos["buy_price"] if pos else 0,
                            "qty":         pos["qty"] if pos else 0,
                            "seeded":      pos.get("seeded", False) if pos else False,
                        }

                    fg_val, fg_label = _fear_greed_cache["value"], _fear_greed_cache["label"]
                    state = {
                        "updated":          datetime.now().isoformat(),
                        "iteration":        iteration,
                        "exchange":         _EXCH_NAME,
                        "mode":             "emergency" if in_emergency else "normal",
                        "btc_drop":         round(btc_drop, 2),
                        "price_source":     _last_price_source,
                        "stale":            _stale_prices,
                        "capital":          trading_capital,
                        "usd_balance":      usd_bal,
                        "daily_profit":     daily_profit,
                        "monthly_profit":   monthly_profit,
                        "all_time":         total_all_profit,
                        "fear_greed":       fg_val,
                        "fear_greed_label": fg_label,
                        "strategy":         ACTIVE_STRATEGY,
                        "open_positions":   len(positions),
                        "tokens":           token_states,
                        "trades_this_run":  trades_this_run[-50:],
                        "allocation":       {s: TOKEN_SETTINGS[s].get("trade_usd", 0)
                                             for s in TOKEN_SETTINGS if s != "BTC"},
                    }
                    with open(STATE_FILE, "w") as f:
                        json.dump(state, f, indent=2, default=str)
                    _last_state_write = time.time()
                except Exception:
                    pass

            # Balance refresh every 30 minutes
            if time.time() - _last_balance_check > 1800:
                try:
                    balances = EX.get_balances()
                    usd_bal  = balances.get("USD", 0)
                    _last_balance_check = time.time()
                    log(f"  💰 Balance refresh: ${usd_bal:.2f} USD available")
                except Exception as e:
                    log(f"Balance error: {e}", "WARN")

            # Rebalance trade sizes every 2 hours
            if time.time() - _last_rebalance > 7200:
                rebalance_trade_sizes()
                _last_rebalance = time.time()

            # Refresh 1h candles for ML models every hour
            if time.time() - _last_1h_refresh > 3600:
                refresh_1h_candles()
                _last_1h_refresh = time.time()

            # Warn if 1h candles are stale (no successful refresh in >2h)
            stale_syms = [sym for sym, h in price_history_1h.items()
                          if sym != "BTC" and len(h) < 30]
            if stale_syms and time.time() - _last_1h_refresh > 7200:
                log(f"  ⚠️  ML DATA STALE — 1h candles missing for: {', '.join(stale_syms)}"
                    f" — ML predictions disabled for these tokens. Check exchange connection.", "WARN")

            # ── Auto-aggression: adjust sell_pct / buy_dip each cycle ──
            apply_aggression_to_settings()

            # ── Cold token housekeeping ───────────────────────────
            update_cold_tokens()

            # ── Reallocation sells — flush any positions flagged by try_opportunity_reallocation ──
            for sym in list(positions):
                if positions.get(sym, {}).get("_realloc_sell"):
                    pos      = positions[sym]
                    r_price  = prices_now.get(sym, pos["buy_price"])
                    r_qty    = pos.get("qty", 0)
                    r_profit = (r_price - pos["buy_price"]) * r_qty
                    log(f"  🔄 REALLOC SELL {sym} @ ${r_price:.6f} profit=${r_profit:+.4f}")
                    try:
                        rounded = EX.fmt_qty(TOKENS[sym], r_qty)
                        if rounded > 0:
                            EX.sell(TOKENS[sym], rounded)
                    except Exception as ex:
                        log(f"  ⚠️  REALLOC SELL {sym} failed: {ex}", "WARN")
                        positions[sym].pop("_realloc_sell", None)
                        continue
                    record_trade("SELL", sym, r_price, r_qty, r_profit,
                                 pos["buy_price"], pos.get("sell_reason", "realloc"),
                                 seeded=pos.get("seeded", False))
                    del positions[sym]
                    save_persist()

            # ── Score & rank all tokens ───────────────────────────
            scored = []
            for sym in TOKENS:
                if sym == "BTC":
                    continue
                price = prices_now.get(sym)
                if not price:
                    continue
                sc, detail = score_token(sym, price)
                scored.append((sym, price, sc, detail))
            scored.sort(key=lambda x: -x[2])

            if iteration % 15 == 1:
                ranking = "  ".join(f"{s}={sc:.0f}" for s, _, sc, _ in scored)
                log(f"  📊 Token ranking: {ranking}")

            # ── Signals (scored order) ────────────────────────────
            for sym, price, score, score_detail in scored:
                pair = TOKENS[sym]

                if sym in positions and positions[sym]["buy_price"] <= 0:
                    positions[sym]["buy_price"] = price
                    log(f"  🔧 Fixed {sym} buy_price → ${price:.6f}")

                if sym in positions:
                    current_peak = positions[sym].get("peak_price", positions[sym]["buy_price"])
                    if price > current_peak:
                        positions[sym]["peak_price"] = price

                # SELL
                cooldown_until = positions.get(sym, {}).get("_sell_cooldown", 0)
                if positions.get(sym, {}).get("_realloc_sell"):
                    pass  # already handled above in realloc flush
                elif cooldown_until and time.time() < cooldown_until:
                    pass  # skip sell attempt during cooldown
                elif should_sell(sym, price):
                    pos    = positions[sym]
                    # ── Qty guard: verify sell qty is valid before placing order ──
                    # pos["qty"] is what we recorded at buy time. After exchange fills
                    # there can be tiny rounding differences. Always check the actual
                    # exchange balance first; fall back to pos["qty"] only if unavailable.
                    sell_qty = pos["qty"]
                    try:
                        live_bal = EX.get_balances()
                        live_qty = live_bal.get(sym, 0.0)
                        if live_qty > 0:
                            sell_qty = live_qty
                    except Exception:
                        pass  # network error — use stored qty
                    # Verify the final qty rounds to something positive
                    rounded_qty = EX.fmt_qty(pair, sell_qty)
                    if rounded_qty <= 0:
                        log(f"  ⚠️  {sym}: sell qty rounds to 0 (raw={sell_qty:.8f}) — "
                            f"position is dust, removing", "WARN")
                        del positions[sym]
                        save_persist()
                        continue

                    profit = (price - pos["buy_price"]) * sell_qty if pos["buy_price"] > 0 else 0.0
                    try:
                        use_market = in_emergency and btc_crashing()
                        if use_market:
                            log(f"  🚨 Market sell {sym} — emergency exit, guarantee fill")
                        result = EX.place_sell(pair, sell_qty, price, market=use_market)
                        trades_this_run.append({"sym": sym, "side": "SELL", "price": price,
                                                "qty": sell_qty, "profit": profit})
                        journal({"type": "SELL", "sym": sym, "price": price,
                                 "qty": sell_qty, "buy_price": pos["buy_price"],
                                 "profit": round(profit, 4),
                                 "held_secs": int(time.time() - pos["time"]),
                                 "seeded": pos.get("seeded", False),
                                 "emergency": use_market,
                                 "score": score,
                                 "reason": pos.get("sell_reason", "rule")})
                        del positions[sym]
                        record_profit(profit)
                        # Refresh cash balance immediately after sell
                        try:
                            _post_sell_bal = EX.get_balances()
                            usd_bal = _post_sell_bal.get("USD", usd_bal + size)
                            _last_balance_check = time.time()
                        except Exception:
                            usd_bal += size  # estimate
                        # Rebalance trade sizes after every sell
                        rebalance_trade_sizes()
                        _last_rebalance = time.time()
                    except Exception as e:
                        log(f"  ❌ Sell error {sym}: {e}", "ERROR")
                        # If exchange says insufficient balance, verify actual qty
                        if "insufficient balance" in str(e).lower() or "-2010" in str(e):
                            try:
                                real_bal = EX.get_balances()
                                real_qty = real_bal.get(sym, 0.0)
                                min_qty  = EX.fmt_qty(pair, real_qty)
                                if min_qty <= 0:
                                    log(f"  🗑  {sym}: no balance on exchange — removing position", "WARN")
                                    del positions[sym]
                                else:
                                    notional = real_qty * price
                                    min_usd  = EX.min_order_usd(pair)
                                    if notional < min_usd:
                                        log(f"  🗑  {sym}: dust position ${notional:.2f} < ${min_usd:.0f} minimum — dropping", "WARN")
                                        del positions[sym]
                                    else:
                                        old_qty = positions[sym]["qty"]
                                        positions[sym]["qty"] = real_qty
                                        log(f"  🔧 {sym}: corrected qty {old_qty:.4f} → {real_qty:.4f} (from exchange)", "WARN")
                            except Exception as e2:
                                log(f"  ⚠️  Could not verify {sym} balance: {e2}", "WARN")
                                positions[sym]["_sell_cooldown"] = time.time() + 60
                        # MIN_NOTIONAL = position is dust, not sellable
                        elif "MIN_NOTIONAL" in str(e) or "-1013" in str(e):
                            notional = positions[sym]["qty"] * price
                            log(f"  🗑  {sym}: dust position ${notional:.4f} below exchange minimum — dropping", "WARN")
                            del positions[sym]

                # BUY
                elif sym not in positions:
                    size = trade_size(sym)
                    if usd_bal < size:
                        continue
                    # ── Pre-buy qty sanity check ───────────────────────────────
                    # Whole-number tokens (XRP, DOGE, ADA, XLM, HBAR) need at
                    # least 1 full unit AFTER exchange fees (~0.1% taker).
                    # If $size / price < 1.005, the fill may land below 1 unit
                    # and create a dust position immediately.  Skip that buy.
                    raw_qty_estimate = size / price if price > 0 else 0
                    if EX.fmt_qty(pair, raw_qty_estimate * 0.999) <= 0:
                        log(f"  ⚠️  {sym}: ${size:.2f} @ ${price:.4f} would yield dust qty "
                            f"({raw_qty_estimate:.4f} → rounds to 0 after fees) — skipping buy", "WARN")
                        continue
                    if not should_buy(sym, price):
                        continue
                    try:
                        order = EX.place_buy(pair, size, price)
                        qty   = float(order.get("qty", size / price))
                        positions[sym] = {
                            "buy_price":  price,
                            "peak_price": price,
                            "qty":        qty,
                            "time":       time.time(),
                        }
                        trades_this_run.append({"sym": sym, "side": "BUY", "price": price,
                                                "qty": qty, "profit": 0})
                        journal({"type": "BUY", "sym": sym, "price": price,
                                 "qty": qty, "spent": round(size, 2), "score": score})
                        usd_bal -= size
                        log(f"  ✅ BOUGHT {qty:.4f} {sym} @ ${price:.6f} (${size:.2f}) [score={score:.0f}]")
                    except Exception as e:
                        log(f"  ❌ Buy error {sym}: {e}", "ERROR")

        except KeyboardInterrupt:
            log("\n🛑 Ctrl+C received — saving state before exit...")
            save_persist()
            log(f"   ✅ State saved → {PERSIST_FILE}")
            _print_run_summary(run_start, run_start_str, trades_this_run)
            notify("🛑 Bot stopped",
                   f"Stopped after {_runtime_str(run_start)}\n"
                   f"Trades: {len(trades_this_run)} | Profit: ${daily_profit:.2f} today",
                   priority="default")
            break
        except Exception as e:
            log(f"Loop error: {e}", "ERROR")
            notify("🚨 Bot crashed!", f"Error: {e}\nToday: ${daily_profit:.2f} | Capital: ${trading_capital:.2f}")

        time.sleep(sleep_interval)


# ══════════════════════════════════════════════════════════════
if __name__ == "__main__":
    import sys as _sys
    if "--reset" in _sys.argv:
        # Force-reset: wipe persist file so next run starts completely fresh.
        # Positions, P&L, cold tokens, signal history — all cleared.
        # Use only when you explicitly want a clean slate.
        if os.path.exists(PERSIST_FILE):
            os.remove(PERSIST_FILE)
            print(f"🗑️  Persist file deleted: {PERSIST_FILE}")
            print("   Next run will start fresh with no memory of prior state.")
        else:
            print("ℹ️  No persist file found — already clean.")
        _sys.exit(0)
    run()