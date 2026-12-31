"""
analyzetoken/analyze.py — Intraday Token Ranker
════════════════════════════════════════════════
Fetches 5-min candles and scores tokens across 1h, 3h, 6h, 12h, 24h windows.

Sort modes:
  composite  — weighted blend of all windows (default)
  active     — high volume + high swing count (most trading activity)
  momentum   — strongest trending up right now
  dip        — most oversold, best snap-back candidates

Exchanges:
  --exchange=us         Binance.US (default, works from US)
  --exchange=coinbase   Coinbase Advanced Trade (US-friendly, great volume)
  --exchange=coingecko  CoinGecko top-50 by market cap (one API call, no key)
  --exchange=com        Binance.com (geo-blocked from US)

Usage:
  python3 analyze.py                          → Binance.US, composite sort
  python3 analyze.py --exchange=coinbase      → Coinbase (recommended for US)
  python3 analyze.py --exchange=coingecko     → CoinGecko top 50 (fast, no candles)
  python3 analyze.py --sort=active            → highest volume x swings
  python3 analyze.py --sort=dip               → most oversold tokens
  python3 analyze.py --min-vol=1              → min $1M volume
  python3 analyze.py --show=20                → show top 20

Requires:  pip3 install requests
"""

import sys
import math
import time
import argparse
import requests
from datetime import datetime

# ── CLI args ─────────────────────────────────────────────────────────
parser = argparse.ArgumentParser(description="SimpleBot intraday token ranker")
parser.add_argument("--exchange", default="us",
                    choices=["us", "com", "coinbase", "coingecko"],
                    help="Exchange: us, com, coinbase, coingecko (default: us)")
parser.add_argument("--min-vol",  type=float, default=0.1,  help="Min 24h volume millions USD (default 0.1 = $100K)")
parser.add_argument("--show",     type=int,   default=15,   help="Results to display (default 15)")
parser.add_argument("--sort",     default="composite", choices=["composite","active","momentum","dip"],
                    help="Sort mode: composite, active, momentum, dip (default: composite)")
args = parser.parse_args()

MIN_VOL_USD = args.min_vol * 1_000_000
BAR_MIN     = 5

WINDOWS = {"1h": 12, "3h": 36, "6h": 72, "12h": 144, "24h": 288}

BOT_TOKENS   = {"BTC", "ETH", "XRP", "SOL", "DOGE", "ADA", "XLM", "HBAR"}
USD_PAIRS    = {"BTC", "ETH", "XRP", "SOL", "DOGE", "ADA", "XLM", "HBAR",
                "LTC", "BCH", "LINK", "UNI", "AAVE", "ALGO", "ATOM", "DOT",
                "AVAX", "MATIC", "SHIB", "TRX", "NEAR", "ICP", "FIL"}
SKIP_SYMBOLS = {"USDT", "USDC", "BUSD", "DAI", "TUSD", "USDP", "USDD",
                "WBTC", "WETH", "WBNB", "STETH", "FDUSD", "USD"}

# ── Exchange config ───────────────────────────────────────────────────
if args.exchange == "com":
    BINANCE_BASE  = "https://api.binance.com/api/v3"
    EXCH_NAME     = "Binance.com"
    USE_USD       = False
elif args.exchange == "coinbase":
    EXCH_NAME     = "Coinbase"
    BINANCE_BASE  = None
elif args.exchange == "coingecko":
    EXCH_NAME     = "CoinGecko"
    BINANCE_BASE  = None
else:  # us
    BINANCE_BASE  = "https://api.binance.us/api/v3"
    EXCH_NAME     = "Binance.US"
    USE_USD       = True


# ── Indicators ────────────────────────────────────────────────────────

def compute_rsi(prices, period=14):
    if len(prices) < period + 1:
        return 50.0
    gains, losses = [], []
    for i in range(1, len(prices)):
        d = prices[i] - prices[i-1]
        gains.append(max(d, 0))
        losses.append(max(-d, 0))
    ag = sum(gains[-period:]) / period
    al = sum(losses[-period:]) / period
    if al == 0:
        return 100.0
    return round(100 - 100 / (1 + ag / al), 1)


def count_swings(prices):
    if len(prices) < 3:
        return 0
    swings, last_dir = 0, 0
    for i in range(1, len(prices)):
        d = prices[i] - prices[i-1]
        if d == 0:
            continue
        cur = 1 if d > 0 else -1
        if last_dir != 0 and cur != last_dir:
            swings += 1
        last_dir = cur
    return swings


def pct_change(prices):
    if len(prices) < 2 or prices[0] == 0:
        return 0.0
    return round((prices[-1] - prices[0]) / prices[0] * 100, 2)


def volatility(prices):
    if len(prices) < 2:
        return 0.0
    rets = [(prices[i]-prices[i-1])/prices[i-1]*100
            for i in range(1, len(prices)) if prices[i-1] > 0]
    if not rets:
        return 0.0
    mean = sum(rets) / len(rets)
    return round(math.sqrt(sum((r-mean)**2 for r in rets) / len(rets)), 3)


def avg_dip_recovery(prices):
    recoveries = []
    for i in range(1, len(prices)-1):
        if prices[i] < prices[i-1] and prices[i] < prices[i+1]:
            for j in range(i+1, len(prices)):
                if j == len(prices)-1 or prices[j] > prices[j+1]:
                    if prices[i] > 0:
                        recoveries.append((prices[j]-prices[i])/prices[i]*100)
                    break
    return round(sum(recoveries)/len(recoveries), 2) if recoveries else 0.0


def score_window(prices):
    if len(prices) < 5:
        return 0.0, 50.0, 0, 0.0, 0.0, 0.0
    rsi      = compute_rsi(prices)
    swings   = count_swings(prices)
    chg      = pct_change(prices)
    vol_pct  = volatility(prices)
    recovery = avg_dip_recovery(prices)

    if 55 <= rsi <= 75:
        rsi_score = 30
    elif rsi < 30:
        rsi_score = 25
    elif 30 <= rsi < 45:
        rsi_score = 15
    elif 45 <= rsi < 55:
        rsi_score = 8
    else:
        rsi_score = 0

    swing_score = min(swings * 3, 25)

    if recovery <= 0:
        rec_score = 0
    elif recovery <= 2:
        rec_score = recovery * 5
    elif recovery <= 10:
        rec_score = 10 + (recovery - 2) * 3
    else:
        rec_score = 34

    if vol_pct < 0.1:
        v_score = 0
    elif vol_pct <= 1:
        v_score = vol_pct * 3
    elif vol_pct <= 8:
        v_score = 3 + vol_pct * 2
    else:
        v_score = 19

    return round(rsi_score + swing_score + rec_score + v_score, 1), rsi, swings, chg, vol_pct, recovery


# ── Binance fetch ─────────────────────────────────────────────────────

def binance_fetch_all_tickers():
    r = requests.get(f"{BINANCE_BASE}/ticker/24hr", timeout=15)
    r.raise_for_status()
    return r.json()


def binance_fetch_klines(symbol, interval="5m", limit=290):
    r = requests.get(
        f"{BINANCE_BASE}/klines",
        params={"symbol": symbol, "interval": interval, "limit": limit},
        timeout=15,
    )
    r.raise_for_status()
    return [float(c[4]) for c in r.json()]


# ── Coinbase fetch ────────────────────────────────────────────────────

CB_BASE = "https://api.exchange.coinbase.com"

def coinbase_fetch_candidates():
    """Fetch all USD trading pairs from Coinbase with 24h stats."""
    r = requests.get(f"{CB_BASE}/products", timeout=15)
    r.raise_for_status()
    products = r.json()

    # Filter to USD quote currency, exclude stablecoins
    pairs = [p for p in products
             if p.get("quote_currency") == "USD"
             and p.get("status") == "online"
             and p.get("base_currency", "") not in SKIP_SYMBOLS
             and not p.get("trading_disabled", False)]

    print(f"  Found {len(pairs)} USD pairs on Coinbase, fetching 24h stats...\n")

    candidates = []
    for i, p in enumerate(pairs):
        base = p["base_currency"]
        pid  = p["id"]  # e.g. "BTC-USD"
        print(f"  [{i+1:3d}/{len(pairs)}] {base:<10} stats...", end="\r")
        try:
            r2 = requests.get(f"{CB_BASE}/products/{pid}/stats", timeout=10)
            if r2.status_code != 200:
                continue
            s = r2.json()
            vol   = float(s.get("volume", 0)) * float(p.get("price", s.get("last", 0)) or 0)
            price = float(s.get("last", 0))
            open_ = float(s.get("open", price) or price)
            chg24 = round((price - open_) / open_ * 100, 2) if open_ else 0.0
        except Exception:
            continue
        if vol < MIN_VOL_USD:
            continue
        candidates.append({
            "symbol":       pid,
            "base":         base,
            "price":        price,
            "chg24":        chg24,
            "vol_m":        vol / 1_000_000,
            "has_usd_pair": True,  # all Coinbase pairs here are USD
        })
        time.sleep(0.05)  # gentle rate limiting
    return candidates


def coinbase_fetch_klines(product_id, limit=290):
    """Fetch 5-min candles from Coinbase. Returns list of close prices."""
    r = requests.get(
        f"{CB_BASE}/products/{product_id}/candles",
        params={"granularity": 300},  # 300 seconds = 5 min
        timeout=15,
    )
    r.raise_for_status()
    # Coinbase returns [time, low, high, open, close, volume] newest-first
    candles = r.json()
    if not candles:
        return []
    # Reverse so oldest-first, take last `limit` bars
    candles = list(reversed(candles))[-limit:]
    return [float(c[4]) for c in candles]  # close prices


# ── CoinGecko fetch (single call, no candles) ─────────────────────────

CG_BASE = "https://api.coingecko.com/api/v3"

def coingecko_fetch_and_score():
    """
    Fetch top 100 tokens by market cap in one CoinGecko call.
    Includes 1h and 24h price change — no per-token candle fetches.
    Returns scored results ready to display.
    """
    print("  Fetching top 100 tokens from CoinGecko (single call)...", end="\r")
    params = {
        "vs_currency":           "usd",
        "order":                 "volume_desc",
        "per_page":              100,
        "page":                  1,
        "sparkline":             "false",
        "price_change_percentage": "1h,6h,24h",
    }
    try:
        r = requests.get(f"{CG_BASE}/coins/markets", params=params, timeout=20)
        r.raise_for_status()
        coins = r.json()
    except Exception as e:
        print(f"\n❌ CoinGecko fetch failed: {e}")
        sys.exit(1)

    print(f"  Got {len(coins)} tokens from CoinGecko               ")

    results = []
    for c in coins:
        sym = c.get("symbol", "").upper()
        if sym in SKIP_SYMBOLS:
            continue
        vol   = float(c.get("total_volume") or 0)
        price = float(c.get("current_price") or 0)
        chg1h  = float(c.get("price_change_percentage_1h_in_currency") or 0)
        chg6h  = float(c.get("price_change_percentage_6h_in_currency") or 0)
        chg24h = float(c.get("price_change_percentage_24h") or 0)

        if vol < MIN_VOL_USD:
            continue

        # Score without candles: use RSI proxy from price changes, reward momentum
        # 1h change score
        if 1 <= chg1h <= 5:
            h1_score = 40   # nice upward move
        elif chg1h > 5:
            h1_score = 25   # possibly overextended
        elif -2 <= chg1h < 0:
            h1_score = 20   # mild dip, snap-back candidate
        elif chg1h < -5:
            h1_score = 30   # oversold
        else:
            h1_score = 10

        # 24h change score — want momentum tokens
        if 3 <= chg24h <= 15:
            d_score = 25
        elif chg24h > 15:
            d_score = 15   # parabolic, risky
        elif -5 <= chg24h < 0:
            d_score = 15   # mild pullback
        elif chg24h < -10:
            d_score = 20   # strong dip
        else:
            d_score = 5

        # Volume score
        vol_m = vol / 1_000_000
        if vol_m >= 500:
            v_score = 20
        elif vol_m >= 100:
            v_score = 15
        elif vol_m >= 10:
            v_score = 10
        else:
            v_score = 5

        composite = round(h1_score * 0.5 + d_score * 0.3 + v_score * 0.2, 1)

        results.append({
            "sym":         sym,
            "name":        c.get("name", sym),
            "price":       price,
            "chg1h":       chg1h,
            "chg6h":       chg6h,
            "chg24":       chg24h,
            "vol_m":       vol_m,
            "composite":   composite,
            "h1_score":    h1_score,
            "d_score":     d_score,
            "v_score":     v_score,
            "in_bot":      sym in BOT_TOKENS,
            "has_usd_pair": sym in USD_PAIRS,
            "rank":        c.get("market_cap_rank", 999),
        })

    return results


# ── Sorting ───────────────────────────────────────────────────────────

def sort_key(t, mode):
    w = t.get("windows", {})
    if mode == "composite":
        return t["composite"]
    elif mode == "active":
        if w:
            avg_swings = sum(w[l]["swings"] for l in WINDOWS) / len(WINDOWS)
            return t["vol_m"] * avg_swings
        else:
            return t["vol_m"] * abs(t.get("chg1h", t.get("chg24", 0)))
    elif mode == "momentum":
        if w:
            return w["1h"]["chg"] * 2 + w["3h"]["chg"]
        else:
            return t.get("chg1h", 0) * 2 + t.get("chg6h", 0)
    elif mode == "dip":
        if w:
            avg_rsi = (w["1h"]["rsi"] + w["3h"]["rsi"]) / 2
            return -avg_rsi
        else:
            return -(t.get("chg1h", 0) + t.get("chg24", 0))  # most negative = best dip
    return t["composite"]


# ── Print helpers ─────────────────────────────────────────────────────

def print_candle_table(top, sort_mode, show):
    sort_labels = {
        "composite": "composite score",
        "active":    "volume × swings  🔥 most active",
        "momentum":  "momentum (rising fastest)",
        "dip":       "dip depth (most oversold)",
    }
    print("\n" + "=" * 68)
    print(f"  🏆 TOP {show}  sorted by {sort_labels[sort_mode]}")
    print("=" * 68)

    if sort_mode == "active":
        print(f"\n  {'#':<3} {'SYM':<8} {'VOL$M':>7}  {'SW_1h':>5}  {'SW_3h':>5}  {'SW_6h':>5}  "
              f"{'RSI_1h':>6}  {'CHG_1h':>7}  {'CHG_24h':>8}  NOTE")
        print("  " + "-" * 72)
        for i, t in enumerate(top, 1):
            w = t["windows"]
            note = " ✅" if t["in_bot"] else (" 💲" if t["has_usd_pair"] else "")
            print(
                f"  {i:<3} {t['sym']:<8} {t['vol_m']:>6.1f}M  "
                f"{w['1h']['swings']:>5}  {w['3h']['swings']:>5}  {w['6h']['swings']:>5}  "
                f"{w['1h']['rsi']:>6.1f}  {w['1h']['chg']:>+7.2f}%  "
                f"{t['chg24']:>+7.1f}%{note}"
            )
    else:
        print(f"\n  {'#':<3} {'SYM':<8} {'COMP':>5}  {'1h':>6}  {'3h':>6}  {'6h':>6}  "
              f"{'12h':>6}  {'24h':>6}  {'VOL$M':>6}  {'24hChg':>7}  NOTE")
        print("  " + "-" * 78)
        for i, t in enumerate(top, 1):
            w    = t["windows"]
            note = " ✅" if t["in_bot"] else (" 💲" if t["has_usd_pair"] else "")
            print(
                f"  {i:<3} {t['sym']:<8} {t['composite']:>5}  "
                f"{w['1h']['score']:>6.1f}  {w['3h']['score']:>6.1f}  "
                f"{w['6h']['score']:>6.1f}  {w['12h']['score']:>6.1f}  "
                f"{w['24h']['score']:>6.1f}  "
                f"{t['vol_m']:>5.1f}M  {t['chg24']:>+7.1f}%{note}"
            )

    print(f"\n\n  📊 DETAIL — Top 5")
    print("  " + "-" * 68)
    for t in top[:5]:
        w    = t["windows"]
        note = " ✅" if t["in_bot"] else (" 💲 has USD pair" if t["has_usd_pair"] else "")
        print(f"\n  {t['sym']}{note}  ${t['price']:.4f}  vol=${t['vol_m']:.1f}M  24h={t['chg24']:+.1f}%")
        print(f"  {'Win':<5}  {'Score':>5}  {'RSI':>5}  {'Swings':>6}  {'Chg%':>7}  {'Recov%':>7}")
        for label in ["1h", "3h", "6h", "12h", "24h"]:
            d = w[label]
            print(f"  {label:<5}  {d['score']:>5.1f}  {d['rsi']:>5.1f}  "
                  f"{d['swings']:>6}  {d['chg']:>+7.2f}%  {d['rec']:>6.2f}%")

    new = [t for t in top[:10] if not t["in_bot"] and t["has_usd_pair"]]
    if new:
        print(f"\n\n  💡 Not in your bot but has USD pair on Binance.US:")
        for t in new[:5]:
            print(f"     {t['sym']:<8}  vol=${t['vol_m']:.1f}M  "
                  f"1h_score={t['windows']['1h']['score']}  "
                  f"swings_1h={t['windows']['1h']['swings']}")


def print_coingecko_table(top, sort_mode, show):
    sort_labels = {
        "composite": "composite score",
        "active":    "volume × 1h move  🔥 most active",
        "momentum":  "momentum (rising fastest)",
        "dip":       "dip depth (most negative change)",
    }
    print("\n" + "=" * 72)
    print(f"  🏆 TOP {show}  sorted by {sort_labels[sort_mode]}  [CoinGecko — no candles]")
    print("=" * 72)
    print(f"\n  {'#':<3} {'SYM':<8} {'NAME':<16} {'COMP':>5}  {'CHG_1h':>7}  {'CHG_6h':>7}  "
          f"{'CHG_24h':>8}  {'VOL$M':>7}  {'RANK':>5}  NOTE")
    print("  " + "-" * 82)
    for i, t in enumerate(top, 1):
        note = " ✅" if t["in_bot"] else (" 💲" if t["has_usd_pair"] else "")
        print(
            f"  {i:<3} {t['sym']:<8} {t['name'][:16]:<16} {t['composite']:>5}  "
            f"{t['chg1h']:>+7.2f}%  {t['chg6h']:>+7.2f}%  {t['chg24']:>+7.1f}%  "
            f"{t['vol_m']:>6.0f}M  #{t['rank']:>4}{note}"
        )

    print(f"\n\n  💡 Not in your bot but tradeable on Binance.US:")
    new = [t for t in top[:15] if not t["in_bot"] and t["has_usd_pair"]]
    if new:
        for t in new[:5]:
            print(f"     {t['sym']:<8}  vol=${t['vol_m']:.0f}M  1h={t['chg1h']:+.2f}%  24h={t['chg24']:+.1f}%")
    else:
        print("     None in top results.")


# ── Main ──────────────────────────────────────────────────────────────

def main():
    print("=" * 68)
    print(f"  🔍 SimpleBot Token Analyser  [{EXCH_NAME}]")
    print(f"  Sort: {args.sort}  |  Min vol: ${args.min_vol*1000:.0f}K  |  "
          f"Show: {args.show}  |  {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    print("=" * 68)

    # ── CoinGecko path (no candles) ───────────────────────────────────
    if args.exchange == "coingecko":
        results = coingecko_fetch_and_score()
        results.sort(key=lambda x: sort_key(x, args.sort), reverse=True)
        top = results[:args.show]
        print_coingecko_table(top, args.sort, args.show)
        print("\n" + "=" * 68)
        print("  ⚠️  CoinGecko mode uses 1h/6h/24h changes — no 5-min candles.")
        print("  For swing/RSI detail, run with --exchange=us or --exchange=coinbase")
        print("  ✅ = in your bot  |  💲 = has USD pair on Binance.US")
        print("=" * 68 + "\n")
        return

    # ── Candle-based path (Binance.US / Binance.com / Coinbase) ──────
    if args.exchange == "coinbase":
        print("\n  Fetching Coinbase USD pairs & 24h stats...", end="\r")
        try:
            candidates = coinbase_fetch_candidates()
        except Exception as e:
            print(f"\n❌ Coinbase fetch failed: {e}")
            sys.exit(1)
        fetch_klines = coinbase_fetch_klines
    else:
        print("\n  Fetching tickers...", end="\r")
        try:
            tickers = binance_fetch_all_tickers()
        except Exception as e:
            print(f"\n❌ Ticker fetch failed: {e}")
            sys.exit(1)

        seen = set()
        candidates = []
        for t in tickers:
            sym = t.get("symbol", "")
            if sym.endswith("USDT"):
                base = sym[:-4]
            elif USE_USD and sym.endswith("USD") and not sym.endswith("BUSD"):
                base = sym[:-3]
            else:
                continue
            if base in seen or base in SKIP_SYMBOLS:
                continue
            try:
                qvol  = float(t.get("quoteVolume") or 0)
                bvol  = float(t.get("volume") or 0)
                price = float(t.get("lastPrice") or 0)
                vol   = qvol if qvol > 0 else bvol * price
            except (TypeError, ValueError):
                vol = 0.0
            if vol < MIN_VOL_USD:
                continue
            candidates.append({
                "symbol":       sym,
                "base":         base,
                "price":        float(t.get("lastPrice", 0)),
                "chg24":        float(t.get("priceChangePercent", 0)),
                "vol_m":        vol / 1_000_000,
                "has_usd_pair": base in USD_PAIRS,
            })
            seen.add(base)
        fetch_klines = binance_fetch_klines

    print(f"  Found {len(candidates)} pairs  |  fetching 5-min candles...\n")

    results = []
    for i, t in enumerate(candidates):
        sym  = t["symbol"]
        base = t.get("base", t.get("sym", sym))
        print(f"  [{i+1:3d}/{len(candidates)}] {base:<10} fetching...", end="\r")

        try:
            prices = fetch_klines(sym)
        except Exception:
            continue

        if len(prices) < 12:
            continue

        window_scores = {}
        for label, bars in WINDOWS.items():
            sl = prices[-bars:] if len(prices) >= bars else prices
            score, rsi, swings, chg, vp, rec = score_window(sl)
            window_scores[label] = {
                "score": score, "rsi": rsi, "swings": swings,
                "chg": chg, "vol": vp, "rec": rec,
            }

        w = window_scores
        composite = round(
            0.35*w["1h"]["score"] + 0.25*w["3h"]["score"] +
            0.20*w["6h"]["score"] + 0.12*w["12h"]["score"] +
            0.08*w["24h"]["score"], 1
        )

        results.append({
            "sym":          base,
            "price":        t["price"],
            "chg24":        t.get("chg24", 0),
            "vol_m":        t["vol_m"],
            "composite":    composite,
            "windows":      window_scores,
            "in_bot":       base in BOT_TOKENS,
            "has_usd_pair": t.get("has_usd_pair", True),
        })

    results.sort(key=lambda x: sort_key(x, args.sort), reverse=True)
    top = results[:args.show]

    print_candle_table(top, args.sort, args.show)

    print("\n" + "=" * 68)
    print("  ✅ = in your bot  |  💲 = has USD pair on Binance.US  |  blank = USDT only")
    print("  --sort=active     → volume × swings (most trading activity)")
    print("  --sort=momentum   → rising fastest right now")
    print("  --sort=dip        → most oversold snap-back candidates")
    if args.exchange in ("us", "com"):
        print("  --exchange=coinbase   → try Coinbase for better US volume")
    print("  --exchange=coingecko  → fast top-100 overview (no candles)")
    print("=" * 68 + "\n")


if __name__ == "__main__":
    main()