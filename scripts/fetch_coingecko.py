#!/usr/bin/env python3
"""
Fetch top 150 tokens from CoinGecko and score them for bot suitability.
Run on Mac: python3 fetch_coingecko.py
Saves to: /Users/pramod/Documents/bot/claude_data/coingecko_tokens.json
"""

import urllib.request
import json
import time
import os

OUTPUT = '/Users/pramod/Documents/bot/claude_data/coingecko_tokens.json'
os.makedirs(os.path.dirname(OUTPUT), exist_ok=True)

# Already-traded tokens to exclude
EXISTING = {'BTC','ETH','SOL','ADA','XRP','DOGE','HBAR','XLM','LTC','RENDER',
            'THETA','NEAR','ALGO','DOT','ATOM','UNI','ICP','FET'}

# Binance.US listed — only these are tradeable (known list, may need updating)
BINANCE_US = {
    'SOL','ADA','XRP','DOGE','HBAR','XLM','LTC','THETA','NEAR','ALGO','DOT',
    'ATOM','UNI','ICP','RENDER','FET','LINK','AVAX','MATIC','SHIB','TRX',
    'TON','SUI','APT','OP','ARB','INJ','SEI','TIA','PYTH','JUP','WIF',
    'BONK','PEPE','FLOKI','MEME','ORDI','SATS','STX','MINA','CFX','ID',
    'BLUR','MAGIC','GMX','SNX','CRV','AAVE','MKR','COMP','1INCH','BAL',
    'LRC','OMG','ZRX','ENS','GRT','BAND','API3','OCEAN','FIL','AR','STORJ',
    'CHZ','SAND','MANA','AXS','ENJ','GALA','IMX','FLOW','ROSE','ONE',
    'KAVA','CELO','IOTA','ZIL','VET','ICX','ONT','QTUM','ZEN','DASH',
    'ETC','BCH','BSV','XMR','ZEC','XEM','WAVES','LSK','STEEM','ARDR',
    'KSM','MOVR','GLMR','SGB','FLR','EGLD','THETA','TFUEL','CHR','CKB',
    'RSR','OGN','NMR','RLC','MLN','REP','BNT','SUSHI','YFI','UMA',
}

def fetch(url):
    req = urllib.request.Request(url, headers={
        'User-Agent': 'Mozilla/5.0',
        'Accept': 'application/json'
    })
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read())

print('Fetching page 1 (top 100)...')
page1 = fetch('https://api.coingecko.com/api/v3/coins/markets'
              '?vs_currency=usd&order=volume_desc&per_page=100&page=1'
              '&sparkline=false&price_change_percentage=1h,24h,7d')
time.sleep(1.5)

print('Fetching page 2 (101-200)...')
page2 = fetch('https://api.coingecko.com/api/v3/coins/markets'
              '?vs_currency=usd&order=volume_desc&per_page=100&page=2'
              '&sparkline=false&price_change_percentage=1h,24h,7d')
time.sleep(1.5)

print('Fetching trending...')
trending = fetch('https://api.coingecko.com/api/v3/search/trending')
trending_ids = {c['item']['id'] for c in trending.get('coins', [])}

all_tokens = page1 + page2
print(f'Total fetched: {len(all_tokens)} tokens')

results = []
for t in all_tokens:
    sym = (t.get('symbol') or '').upper()
    if sym in EXISTING:
        continue

    price       = t.get('current_price') or 0
    vol_24h     = t.get('total_volume') or 0
    mkt_cap     = t.get('market_cap') or 0
    chg_1h      = t.get('price_change_percentage_1h_in_currency') or 0
    chg_24h     = t.get('price_change_percentage_24h') or 0
    chg_7d      = t.get('price_change_percentage_7d_in_currency') or 0
    rank        = t.get('market_cap_rank') or 999
    on_binance  = sym in BINANCE_US
    is_trending = t.get('id') in trending_ids

    # ── Scoring criteria ─────────────────────────────────────────────────
    score = 0
    reasons = []

    # 1. Price range — bot works best $0.01 to $500 (avoid micro-caps and BTC-level)
    if 0.01 <= price <= 500:
        score += 10
        reasons.append(f'price OK (${price:.4f})')
    elif price < 0.01:
        score -= 20
        reasons.append(f'price too low (${price:.6f}) — spread risk')
    else:
        score -= 5

    # 2. Volume — need at least $10M/day for liquidity
    if vol_24h >= 100_000_000:
        score += 20
        reasons.append(f'vol ${vol_24h/1e6:.0f}M — very liquid')
    elif vol_24h >= 50_000_000:
        score += 15
        reasons.append(f'vol ${vol_24h/1e6:.0f}M — liquid')
    elif vol_24h >= 10_000_000:
        score += 8
        reasons.append(f'vol ${vol_24h/1e6:.0f}M — acceptable')
    else:
        score -= 10
        reasons.append(f'vol ${vol_24h/1e6:.1f}M — too thin')

    # 3. Market cap — want $500M+ (stability)
    if mkt_cap >= 5_000_000_000:
        score += 15
        reasons.append(f'mcap ${mkt_cap/1e9:.1f}B — large cap')
    elif mkt_cap >= 1_000_000_000:
        score += 10
        reasons.append(f'mcap ${mkt_cap/1e9:.1f}B — mid cap')
    elif mkt_cap >= 500_000_000:
        score += 5
        reasons.append(f'mcap ${mkt_cap/1e6:.0f}M — small cap')
    else:
        score -= 5
        reasons.append(f'mcap ${mkt_cap/1e6:.0f}M — micro cap, risky')

    # 4. 24h volatility — want 2-8% for dip-buying (too flat = no opportunity)
    abs_chg = abs(chg_24h)
    if 2.0 <= abs_chg <= 10.0:
        score += 10
        reasons.append(f'24h move {chg_24h:+.1f}% — good dip range')
    elif abs_chg < 1.0:
        score -= 5
        reasons.append(f'24h move {chg_24h:+.1f}% — too flat')
    elif abs_chg > 15.0:
        score -= 5
        reasons.append(f'24h move {chg_24h:+.1f}% — too volatile/news driven')

    # 5. Recent dip (down 3-15% in 24h) = potential buy opportunity
    if -15.0 <= chg_24h <= -3.0:
        score += 15
        reasons.append(f'dipped {chg_24h:.1f}% today — potential entry')
    elif -3.0 < chg_24h <= -1.0:
        score += 5
        reasons.append(f'slight dip {chg_24h:.1f}%')

    # 6. 7d trend — down from 7d = more room to recover
    if -20.0 <= chg_7d <= -5.0:
        score += 8
        reasons.append(f'7d down {chg_7d:.1f}% — potential mean reversion')

    # 7. Binance.US availability
    if on_binance:
        score += 15
        reasons.append('on Binance.US ✅')
    else:
        score -= 30
        reasons.append('NOT on Binance.US ❌')

    # 8. Trending on CoinGecko
    if is_trending:
        score += 5
        reasons.append('trending on CoinGecko 🔥')

    # 9. Market cap rank — top 50 are safer
    if rank <= 20:
        score += 10
    elif rank <= 50:
        score += 5

    results.append({
        'symbol': sym,
        'name': t.get('name'),
        'rank': rank,
        'price': round(price, 6),
        'vol_24h_m': round(vol_24h / 1e6, 1),
        'mkt_cap_b': round(mkt_cap / 1e9, 2),
        'chg_1h': round(chg_1h, 2),
        'chg_24h': round(chg_24h, 2),
        'chg_7d': round(chg_7d, 2),
        'score': score,
        'on_binance_us': on_binance,
        'trending': is_trending,
        'reasons': reasons,
    })

results.sort(key=lambda x: -x['score'])

with open(OUTPUT, 'w') as f:
    json.dump(results, f, indent=2)

print(f'\nSaved {len(results)} tokens to {OUTPUT}')
print('\n=== TOP 20 CANDIDATES ===')
print(f'{"Rank":<5} {"Sym":<8} {"Price":>10} {"Vol$M":>8} {"MCap$B":>8} '
      f'{"1h%":>6} {"24h%":>6} {"7d%":>6} {"Score":>6} {"Binance":>8}')
print('-' * 90)
for t in results[:20]:
    b = '✅' if t['on_binance_us'] else '❌'
    tr = '🔥' if t['trending'] else '  '
    print(f'{t["rank"]:<5} {t["symbol"]:<8} {t["price"]:>10.4f} {t["vol_24h_m"]:>8.1f} '
          f'{t["mkt_cap_b"]:>8.2f} {t["chg_1h"]:>+6.1f} {t["chg_24h"]:>+6.1f} '
          f'{t["chg_7d"]:>+6.1f} {t["score"]:>6} {b}{tr}')
    for r in t['reasons'][:3]:
        print(f'       → {r}')
print()
print('Note: Score > 50 = strong candidate. Score > 65 = add immediately.')
