"""
dump_market.py — Pull today's OHLCV + indicators for all tokens and save to JSON + CSV.

Usage:
    python3 dump_market.py          ← Binance.US (default)
    python3 dump_market.py G        ← Gemini

Output files (written to same folder as this script):
    market_dump_YYYYMMDD_HHMMSS.json   full candle data
    market_dump_YYYYMMDD_HHMMSS.csv    one row per token, easy to read
"""

import sys, os, json, time, math
from datetime import datetime, timezone, date

# ── Reuse bot's exchange + keystore ──────────────────────────
_BOT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _BOT_DIR)

EXCHANGE = sys.argv[1].upper() if len(sys.argv) > 1 else "B"
if EXCHANGE == "G":
    os.environ.setdefault("SIMPLEBOT_EXCHANGE", "gemini")
    SUBFOLDER = "gemini"
else:
    SUBFOLDER = "binance"

# Import bot internals (no trading — read-only)
from simplebot import (
    EX, TOKENS,
    compute_rsi, compute_macd, compute_stoch_rsi,
    compute_ema_cross, compute_volume_signal, compute_volatility_pct,
    dynamic_sell_pct, TOKEN_SETTINGS,
)

# ── Fetch candles ─────────────────────────────────────────────
INTERVAL   = "5m"
LIMIT      = 288          # 288 × 5m = 24h
TOKEN_SETTINGS_DEFAULT = {"sell_pct": 2.5, "rsi_buy": 38, "rsi_sell": 68, "buy_dip": 2.0}

print(f"\n📡 Fetching {INTERVAL} candles for {LIMIT} bars (~24h) ...")
print(f"   Exchange: {'Binance.US' if EXCHANGE != 'G' else 'Gemini'}\n")

all_data = {}
for sym, pair in TOKENS.items():
    try:
        candles = EX.get_klines(pair, interval=INTERVAL, limit=LIMIT, with_volume=True)
        if not candles or len(candles) < 20:
            print(f"  ⚠️  {sym}: only {len(candles) if candles else 0} candles — skipping")
            continue

        closes  = [c[0] for c in candles]
        volumes = [c[1] for c in candles]
        # Reconstruct OHLCV if exchange returns full bars; otherwise use close only
        # get_klines with_volume=True returns (close, volume) tuples from simplebot
        # so high/low are approximated here
        highs = closes   # best we have without raw OHLCV
        lows  = closes

        # ── Try raw klines for full OHLCV ────────────────────
        try:
            raw = EX._session.get(
                f"{EX.BASE_URL}/api/v3/klines",
                params={"symbol": pair.upper(), "interval": INTERVAL, "limit": LIMIT},
                timeout=10
            ).json()
            if isinstance(raw, list) and raw:
                opens   = [float(c[1]) for c in raw]
                highs   = [float(c[2]) for c in raw]
                lows    = [float(c[3]) for c in raw]
                closes  = [float(c[4]) for c in raw]
                volumes = [float(c[5]) for c in raw]
                times   = [datetime.fromtimestamp(c[0]/1000, tz=timezone.utc).strftime("%H:%M") for c in raw]
            else:
                opens = closes
                times = [f"bar{i}" for i in range(len(closes))]
        except Exception:
            opens = closes
            times = [f"bar{i}" for i in range(len(closes))]

        # ── Indicators ───────────────────────────────────────
        rsi    = compute_rsi(closes)
        stoch  = compute_stoch_rsi(closes)
        _, _, hist = compute_macd(closes)
        ema    = compute_ema_cross(closes)
        vol_s  = compute_volume_signal(volumes)
        atr    = compute_volatility_pct(closes)
        cfg    = TOKEN_SETTINGS.get(sym, TOKEN_SETTINGS_DEFAULT)
        target = dynamic_sell_pct(sym, closes)

        day_high = max(highs)
        day_low  = min(lows)
        day_open = opens[0]
        day_last = closes[-1]
        day_chg  = (day_last - day_open) / day_open * 100
        swing    = (day_high - day_low) / day_low * 100

        # ── Find all dip buy opportunities in the day ────────
        # A "dip" = price dropped >= buy_dip% from a recent high within the window
        opportunities = []
        rsi_buy = cfg.get("rsi_buy", 38)
        lookback = 20
        for i in range(lookback, len(closes)):
            window_high = max(highs[i-lookback:i])
            dip_pct = (window_high - lows[i]) / window_high * 100 if window_high > 0 else 0
            bar_rsi = compute_rsi(closes[max(0, i-30):i+1])
            if dip_pct >= cfg.get("buy_dip", 2.0) or bar_rsi < rsi_buy:
                signal = []
                if dip_pct >= cfg.get("buy_dip", 2.0):
                    signal.append(f"dip={dip_pct:.2f}%")
                if bar_rsi < rsi_buy:
                    signal.append(f"RSI={bar_rsi:.1f}")
                opportunities.append({
                    "time":    times[i] if i < len(times) else f"bar{i}",
                    "price":   round(closes[i], 6),
                    "dip_pct": round(dip_pct, 3),
                    "rsi":     round(bar_rsi, 1),
                    "signal":  " + ".join(signal),
                })

        # Deduplicate nearby signals (within 5 bars of each other)
        deduped = []
        last_idx = -10
        for j, opp in enumerate(opportunities):
            if j - last_idx >= 5:
                deduped.append(opp)
                last_idx = j

        all_data[sym] = {
            "pair":         pair,
            "bars":         len(closes),
            "interval":     INTERVAL,
            "day_open":     round(day_open, 6),
            "day_high":     round(day_high, 6),
            "day_low":      round(day_low, 6),
            "day_last":     round(day_last, 6),
            "day_chg_pct":  round(day_chg, 3),
            "swing_pct":    round(swing, 3),
            "atr_pct":      round(atr, 4),
            "rsi_now":      round(rsi, 1),
            "stoch_now":    round(stoch, 1),
            "macd_hist":    round(hist, 8),
            "macd_signal":  "▼" if hist < 0 else "▲",
            "ema_cross":    ema,
            "vol_signal":   vol_s,
            "rsi_buy_thr":  rsi_buy,
            "buy_dip_thr":  cfg.get("buy_dip", 2.0),
            "sell_target":  round(target, 3),
            "trade_usd":    cfg.get("trade_usd", 25.0),
            "opportunities": deduped,
            "times":        times,
            "closes":       [round(c, 6) for c in closes],
            "highs":        [round(h, 6) for h in highs],
            "lows":         [round(l, 6) for l in lows],
            "volumes":      [round(v, 2) for v in volumes],
        }

        n_opp = len(deduped)
        print(f"  {sym:<5}  open={day_open:<10.4f} high={day_high:<10.4f} low={day_low:<10.4f} "
              f"last={day_last:<10.4f} chg={day_chg:+.2f}%  swing={swing:.2f}%  "
              f"RSI={rsi:.1f}  opps={n_opp}")

    except Exception as e:
        print(f"  ⚠️  {sym}: {e}")

# ── Save JSON ─────────────────────────────────────────────────
ts       = datetime.now().strftime("%Y%m%d_%H%M%S")
out_dir  = os.path.join(_BOT_DIR, SUBFOLDER)
os.makedirs(out_dir, exist_ok=True)
json_out = os.path.join(out_dir, f"market_dump_{ts}.json")
csv_out  = os.path.join(out_dir, f"market_dump_{ts}.csv")

with open(json_out, "w") as f:
    json.dump({"generated": datetime.now().isoformat(), "data": all_data}, f, indent=2)

# ── Save CSV (summary row per token) ─────────────────────────
with open(csv_out, "w") as f:
    f.write("token,open,high,low,last,chg_pct,swing_pct,atr_pct,rsi,stoch,macd,ema,vol,"
            "rsi_buy_thr,buy_dip_thr,sell_target,trade_usd,opportunities\n")
    for sym, d in all_data.items():
        opps = "; ".join(
            f"{o['time']}@{o['price']}({o['signal']})"
            for o in d.get("opportunities", [])[:8]   # cap at 8 for CSV readability
        )
        f.write(
            f"{sym},{d['day_open']},{d['day_high']},{d['day_low']},{d['day_last']},"
            f"{d['day_chg_pct']},{d['swing_pct']},{d['atr_pct']},"
            f"{d['rsi_now']},{d['stoch_now']},{d['macd_signal']},{d['ema_cross']},{d['vol_signal']},"
            f"{d['rsi_buy_thr']},{d['buy_dip_thr']},{d['sell_target']},{d['trade_usd']},"
            f"\"{opps}\"\n"
        )

print(f"\n✅ Saved:")
print(f"   JSON → {json_out}")
print(f"   CSV  → {csv_out}")

# ── Print opportunity summary ─────────────────────────────────
print(f"\n{'='*70}")
print(f"  OPPORTUNITY SUMMARY")
print(f"{'='*70}")
for sym, d in sorted(all_data.items(), key=lambda x: -len(x[1].get("opportunities", []))):
    opps = d.get("opportunities", [])
    if not opps:
        print(f"  {sym:<5}  no signals today  (RSI={d['rsi_now']} swing={d['swing_pct']}%)")
    else:
        times_str = ", ".join(o['time'] for o in opps[:6])
        if len(opps) > 6:
            times_str += f" ... +{len(opps)-6} more"
        print(f"  {sym:<5}  {len(opps):>3} signals  → {times_str}")
        print(f"         best dip: {max(o['dip_pct'] for o in opps):.2f}%  "
              f"lowest RSI: {min(o['rsi'] for o in opps):.1f}  "
              f"sell target: {d['sell_target']}%")