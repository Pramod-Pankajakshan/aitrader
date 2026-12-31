import urllib.request, json, time, os
from datetime import datetime, timezone
from collections import defaultdict

OUTPUT = '/Users/pramod/Documents/bot/claude_data/dip_windows.json'
TOKENS = ['SOL','ADA','XRP','DOGE','HBAR','XLM','LTC','RENDER','THETA','NEAR','ALGO','DOT','ATOM','UNI','ICP']
os.makedirs(os.path.dirname(OUTPUT), exist_ok=True)

def fetch(tok):
    url = f'https://api.binance.us/api/v3/klines?symbol={tok}USDT&interval=1h&limit=720'
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())

all_results = {}
for tok in TOKENS:
    print(f'Fetching {tok}...', end=' ', flush=True)
    try:
        klines = fetch(tok)
        by_day = defaultdict(list)
        for c in klines:
            dt = datetime.fromtimestamp(c[0]/1000, tz=timezone.utc)
            by_day[dt.strftime('%Y-%m-%d')].append({'hour': dt.hour, 'open': float(c[1]), 'high': float(c[2]), 'low': float(c[3]), 'close': float(c[4]), 'vol': float(c[5])})
        all_results[tok] = dict(by_day)
        print(f'{len(klines)} candles OK')
    except Exception as e:
        print(f'ERROR: {e}')
    time.sleep(0.2)

json.dump(all_results, open(OUTPUT, 'w'))
print(f'\nDone. Saved to {OUTPUT}')
