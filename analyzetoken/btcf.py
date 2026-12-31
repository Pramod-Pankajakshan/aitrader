"""
analyzetoken/btc_followers.py — BTC/ETH Lag Correlation Finder (Binance.US)
═════════════════════════════════════════════════════════════════════════════
Uses Binance.US public API — no API key needed, no rate limits.
Finds which tokens follow BTC or ETH and how many minutes later,
giving you a tradeable window to buy before the token catches up.

Usage:
  python3 analyzetoken/btc_followers.py              → all USD pairs
  python3 analyzetoken/btc_followers.py --min-vol=5  → min $5M volume
  python3 analyzetoken/btc_followers.py --show=20    → show top 20
  python3 analyzetoken/btc_followers.py --max-lag=24 → check up to 2h lag

Requires:  pip3 install requests
"""

import sys
import math
import argparse
import requests
from datetime import datetime

# ── CLI args ─────────────────────────────────────────────────────────
parser = argparse.ArgumentParser(description="BTC/ETH lag correlation finder")
parser.add_argument("--min-vol", type=float, default=0.1,  help="Min 24h volume millions USD (default 0.1 = $100K)")
parser.add_argument("--show",    type=int,   default=20,   help="Results to display (default 20)")
parser.add_argument("--max-lag", type=int,   default=12,   help="Max lag steps (each = 5 min, default 12 = 60 min)")
args = parser.parse_args()

BASE        = "https://api.binance.us/api/v3"
MIN_VOL_USD = args.min_vol * 1_000_000
BAR_MINUTES = 5

BOT_TOKENS   = {"BTC", "ETH", "XRP", "SOL", "DOGE", "ADA", "XLM", "HBAR"}
USD_PAIRS    = {"BTC", "ETH", "XRP", "SOL", "DOGE", "ADA", "XLM", "HBAR",
                "LTC", "BCH", "LINK", "UNI", "AAVE", "ALGO", "ATOM", "DOT",
                "AVAX", "MATIC", "SHIB", "TRX", "NEAR", "ICP", "FIL"}
SKIP_SYMBOLS = {"USDT", "USDC", "BUSD", "DAI", "TUSD", "USDP", "USDD",
                "WBTC", "WETH", "WBNB", "STETH"}


# ── Maths ─────────────────────────────────────────────────────────────

def returns(prices):
    return [(prices[i]-prices[i-1])/prices[i-1]*100
            for i in range(1, len(prices)) if prices[i-1] > 0]


def pearson(x, y):
    n = len(x)
    if n < 5:
        return 0.0
    mx, my = sum(x)/n, sum(y)/n
    num    = sum((xi-mx)*(yi-my) for xi, yi in zip(x, y))
    den_x  = math.sqrt(sum((xi-mx)**2 for xi in x))
    den_y  = math.sqrt(sum((yi-my)**2 for yi in y))
    if den_x == 0 or den_y == 0:
        return 0.0
    return round(num/(den_x*den_y), 4)


def lag_correlation(leader_rets, follower_rets, max_lag):
    n = min(len(leader_rets), len(follower_rets))
    lr = leader_rets[-n:]
    fr = follower_rets[-n:]
    results = []
    for lag in range(0, max_lag+1):
        if lag == 0:
            corr = pearson(lr, fr)
        else:
            corr = pearson(lr[:n-lag], fr[lag:])
        results.append((lag, lag*BAR_MINUTES, corr))
    return results


def best_lag(lag_results):
    return max(lag_results, key=lambda x: abs(x[2]))


def follower_score(best, zero_corr):
    lag_bars, lag_mins, best_corr = best
    if abs(best_corr) < 0.3:
        return 0.0
    corr_pts = abs(best_corr) * 50
    if lag_mins == 0:
        lag_pts = 0
    elif lag_mins <= 45:
        lag_pts = 20 - abs(lag_mins - 20) * 0.3
    else:
        lag_pts = max(0, 15 - (lag_mins - 45) * 0.5)
    improvement = abs(best_corr) - abs(zero_corr)
    imp_pts = max(0, improvement * 30)
    return round(corr_pts + lag_pts + imp_pts, 1)


# ── Fetch ─────────────────────────────────────────────────────────────

def fetch_all_tickers():
    r = requests.get(f"{BASE}/ticker/24hr", timeout=15)
    r.raise_for_status()
    return r.json()


def fetch_klines(symbol, interval="5m", limit=290):
    r = requests.get(
        f"{BASE}/klines",
        params={"symbol": symbol, "interval": interval, "limit": limit},
        timeout=15,
    )
    r.raise_for_status()
    return [float(c[4]) for c in r.json()]


# ── Main ──────────────────────────────────────────────────────────────

def main():
    print("=" * 70)
    print("  📡 BTC/ETH Lag Correlation Finder  [Binance.US]")
    print(f"  Max lag: {args.max_lag * BAR_MINUTES} min  |  Min vol: ${args.min_vol*1000:.0f}K  |  {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    print("=" * 70)

    # Step 1: all tickers
    print("\n  Fetching all Binance.US USD tickers...", end="\r")
    try:
        tickers = fetch_all_tickers()
    except Exception as e:
        print(f"\n❌ Ticker fetch failed: {e}")
        sys.exit(1)

    # Use USDT pairs — that's where Binance.US volume actually lives
    candidates = []
    for t in tickers:
        sym = t.get("symbol", "")
        if not sym.endswith("USDT"):
            continue
        base = sym[:-4]
        if base in SKIP_SYMBOLS or base in ("BTC", "ETH"):
            continue
        try:
            vol = float(t.get("quoteVolume") or 0)
        except (TypeError, ValueError):
            vol = 0.0
        if vol < MIN_VOL_USD:
            continue
        candidates.append({
            "symbol": sym,
            "base":   base,
            "price":        float(t.get("lastPrice", 0)),
            "chg24":        float(t.get("priceChangePercent", 0)),
            "vol_m":        vol / 1_000_000,
            "has_usd_pair": base in USD_PAIRS,
            "in_bot":       base in BOT_TOKENS,
        })

    print(f"  Found {len(candidates)} USDT pairs above ${args.min_vol:.0f}M volume")

    # Step 2: BTC and ETH prices (use USDT for consistency with volume data)
    print("  Fetching BTC candles...", end="\r")
    try:
        btc_prices = fetch_klines("BTCUSDT")
        print("  Fetching ETH candles...", end="\r")
        eth_prices = fetch_klines("ETHUSDT")
    except Exception as e:
        print(f"\n❌ BTC/ETH fetch failed: {e}")
        sys.exit(1)

    btc_rets = returns(btc_prices)
    eth_rets = returns(eth_prices)
    print(f"  ✅ BTC: {len(btc_prices)} bars  |  ETH: {len(eth_prices)} bars")
    print(f"  Analysing {len(candidates)} tokens...\n")

    # Step 3: analyse each token
    results = []
    for i, t in enumerate(candidates):
        sym  = t["symbol"]
        base = t["base"]
        print(f"  [{i+1:3d}/{len(candidates)}] {base:<10} fetching...", end="\r")

        try:
            tok_prices = fetch_klines(sym)
        except Exception:
            continue

        if len(tok_prices) < 20:
            continue

        tok_rets = returns(tok_prices)

        btc_lags = lag_correlation(btc_rets, tok_rets, args.max_lag)
        btc_best = best_lag(btc_lags)
        btc_zero = btc_lags[0][2]

        eth_lags = lag_correlation(eth_rets, tok_rets, args.max_lag)
        eth_best = best_lag(eth_lags)
        eth_zero = eth_lags[0][2]

        btc_score = follower_score(btc_best, btc_zero)
        eth_score = follower_score(eth_best, eth_zero)
        best_leader = "BTC" if btc_score >= eth_score else "ETH"
        top_score   = max(btc_score, eth_score)
        top_best    = btc_best if best_leader == "BTC" else eth_best
        top_zero    = btc_zero if best_leader == "BTC" else eth_zero

        results.append({
            "sym":         base,
            "price":       t["price"],
            "vol_m":       t["vol_m"],
            "chg24":       t["chg24"],
            "in_bot":       t["in_bot"],
            "has_usd_pair": t["has_usd_pair"],
            "best_leader":  best_leader,
            "top_score":   top_score,
            "lag_mins":    top_best[1],
            "lag_corr":    top_best[2],
            "zero_corr":   top_zero,
            "btc_lag":     btc_best,
            "eth_lag":     eth_best,
            "btc_zero":    btc_zero,
            "eth_zero":    eth_zero,
            "btc_score":   btc_score,
            "eth_score":   eth_score,
        })

    results.sort(key=lambda x: x["top_score"], reverse=True)
    top = results[:args.show]

    # ── Summary table ────────────────────────────────────────────────
    print("\n" + "=" * 70)
    print(f"  🏆 TOP {args.show} BTC/ETH FOLLOWERS  (lag = your window to trade)")
    print("=" * 70)
    print(f"\n  {'#':<3} {'SYM':<8} {'LEADER':>6}  {'LAG':>6}  {'CORR@LAG':>9}  {'CORR@0':>7}  {'SCORE':>6}  {'VOL$M':>6}  BOT")
    print("  " + "-" * 68)

    for i, t in enumerate(top, 1):
        lag_str = f"{t['lag_mins']}min" if t['lag_mins'] > 0 else "sync"
        if t["in_bot"]:
            note = " ✅"
        elif t["has_usd_pair"]:
            note = " 💲"
        else:
            note = ""
        print(
            f"  {i:<3} {t['sym']:<8} {t['best_leader']:>6}  "
            f"{lag_str:>6}  {t['lag_corr']:>+9.3f}  {t['zero_corr']:>+7.3f}  "
            f"{t['top_score']:>6.1f}  {t['vol_m']:>5.0f}M"
            f"{note}"
        )

    # ── Detail for top 5 ─────────────────────────────────────────────
    print(f"\n\n  📊 DETAIL — Top 5 followers")
    print("  " + "-" * 68)
    for t in top[:5]:
        bm = " ✅" if t["in_bot"] else ""
        print(f"\n  {t['sym']}{bm}  ${t['price']:.4f}  vol=${t['vol_m']:.0f}M  24h={t['chg24']:+.1f}%")

        bl = t["btc_lag"]
        bl_str = f"{bl[1]}min" if bl[1] > 0 else "synchronous"
        bl_str2 = "strong" if abs(bl[2]) > 0.6 else "moderate" if abs(bl[2]) > 0.35 else "weak"
        bl_dir  = "follows" if bl[2] > 0 else "inverse"
        print(f"    vs BTC  zero={t['btc_zero']:+.3f}  best_lag={bl_str}  "
              f"corr={bl[2]:+.3f}  → {bl_str2} {bl_dir}  score={t['btc_score']:.1f}")

        el = t["eth_lag"]
        el_str = f"{el[1]}min" if el[1] > 0 else "synchronous"
        el_str2 = "strong" if abs(el[2]) > 0.6 else "moderate" if abs(el[2]) > 0.35 else "weak"
        el_dir  = "follows" if el[2] > 0 else "inverse"
        print(f"    vs ETH  zero={t['eth_zero']:+.3f}  best_lag={el_str}  "
              f"corr={el[2]:+.3f}  → {el_str2} {el_dir}  score={t['eth_score']:.1f}")

    # ── Actionable plays ─────────────────────────────────────────────
    print(f"\n\n  ⚡ ACTIONABLE PLAYS  (score > 40, lag 5–40 min)")
    print("  " + "-" * 68)
    plays = [t for t in results if t["top_score"] >= 40 and 5 <= t["lag_mins"] <= 40]
    plays.sort(key=lambda x: x["top_score"], reverse=True)

    if plays:
        for t in plays[:10]:
            if t["in_bot"]:
                note = " ✅ in bot"
            elif t["has_usd_pair"]:
                note = " 💲 has USD pair"
            else:
                note = " (USDT only)"
            print(f"  {t['sym']:<8}{note}  follows {t['best_leader']} with {t['lag_mins']}min delay  "
                  f"corr={t['lag_corr']:+.3f}  score={t['top_score']:.1f}")
        print(f"\n  Strategy: when BTC/ETH pumps strongly, buy these within")
        print(f"  their lag window and sell before the delay expires.")
    else:
        print("  None found with strong lag correlation right now.")
        print("  Try --max-lag=24 to check lags up to 2 hours.")

    print("\n" + "=" * 70)
    print("  Correlation: +1.0 perfect follower  |  -1.0 perfect inverse")
    print("  CORR@LAG vs CORR@0: bigger gap = clearer delayed response")
    print("  Score combines correlation strength + lag usability (5-40min ideal)")
    print("=" * 70 + "\n")


if __name__ == "__main__":
    main()