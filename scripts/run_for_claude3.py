import urllib.request, json, time, os
from datetime import datetime, timezone

OUTPUT = '/Users/pramod/Documents/bot/claude_data/factor_validation.json'
os.makedirs(os.path.dirname(OUTPUT), exist_ok=True)
BASE = 'https://api.binance.us/api/v3'
TOKENS = ['SOL','ADA','XRP','DOGE','HBAR','XLM','LTC','RENDER','THETA','NEAR','ALGO','DOT','ATOM','UNI','ICP']

def get(path, params):
    url = f'{BASE}{path}?{params}'
    req = urllib.request.Request(url, headers={'User-Agent':'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read())

def rsi(c, p=14):
    if len(c)<p+1: return 50.0
    d=[c[i]-c[i-1] for i in range(1,len(c))]
    g=[max(x,0) for x in d]; l=[max(-x,0) for x in d]
    ag=sum(g[:p])/p; al=sum(l[:p])/p
    for i in range(p,len(d)):
        ag=(ag*(p-1)+g[i])/p; al=(al*(p-1)+l[i])/p
    return 100-100/(1+ag/al) if al>0 else 100

def ema(p,n):
    if not p: return 0
    k=2/(n+1); e=p[0]
    for x in p[1:]: e=x*k+e*(1-k)
    return e

def atr(highs,lows,closes,p=14):
    if len(closes)<p+1: return 0
    trs=[max(highs[i]-lows[i],abs(highs[i]-closes[i-1]),abs(lows[i]-closes[i-1])) for i in range(1,len(closes))]
    return sum(trs[-p:])/p

print('Fetching BTC context...')
btc_raw = get('/klines','symbol=BTCUSDT&interval=1h&limit=1000')
btc_map = {}
for c in btc_raw:
    btc_map[c[0]] = {'c':float(c[4]),'h':float(c[2]),'l':float(c[3]),'v':float(c[5])}
btc_ts = sorted(btc_map.keys())
print(f'  BTC: {len(btc_map)} candles')

all_entries = []

for tok in TOKENS:
    print(f'  {tok}...', end=' ', flush=True)
    try:
        raw = get('/klines', f'symbol={tok}USDT&interval=1h&limit=1000')
        cc = [{'ts':int(c[0]),'o':float(c[1]),'h':float(c[2]),'l':float(c[3]),'c':float(c[4]),'v':float(c[5])} for c in raw]

        for i in range(50, len(cc)-8):
            c    = cc[i]
            dt   = datetime.fromtimestamp(c['ts']/1000, tz=timezone.utc)
            h_et = (dt.hour-4)%24

            cl   = [x['c'] for x in cc[max(0,i-50):i+1]]
            hi   = [x['h'] for x in cc[max(0,i-50):i+1]]
            lo   = [x['l'] for x in cc[max(0,i-50):i+1]]
            vo   = [x['v'] for x in cc[max(0,i-50):i+1]]

            rsi_v   = rsi(cl)
            e20     = ema(cl[-20:],20)
            e50     = ema(cl[-50:],50) if len(cl)>=50 else ema(cl,len(cl))
            macd_v  = ema(cl[-12:],12)-ema(cl[-26:],26) if len(cl)>=26 else 0
            atr_v   = atr(hi,lo,cl)
            atr_pct = atr_v/c['c']*100 if c['c'] else 0
            avg_vol = sum(vo[-24:])/24 if len(vo)>=24 else 1
            vol_r   = vo[-1]/avg_vol if avg_vol else 1
            roc     = (cl[-1]-cl[-11])/cl[-11]*100 if len(cl)>=11 and cl[-11] else 0

            # 24h low/high
            day_c = [cc[j] for j in range(max(0,i-23),i+1)]
            lo24  = min(x['l'] for x in day_c)
            hi24  = max(x['h'] for x in day_c)
            pfl   = (c['c']-lo24)/lo24*100 if lo24 else 0
            rng_p = (c['c']-lo24)/(hi24-lo24) if hi24>lo24 else 0.5

            # BTC context at this timestamp
            btc_now = btc_map.get(c['ts'], {})
            btc_cl  = [btc_map[t]['c'] for t in btc_ts if t<=c['ts']][-14:]
            btc_rsi = rsi(btc_cl) if len(btc_cl)>=15 else 50
            btc_1h  = (btc_cl[-1]-btc_cl[-2])/btc_cl[-2]*100 if len(btc_cl)>=2 else 0
            btc_4h  = (btc_cl[-1]-btc_cl[-5])/btc_cl[-5]*100 if len(btc_cl)>=5 else 0

            # outcomes at 1h, 3h, 6h, 12h
            def g(n): return (cc[i+n]['c']-c['c'])/c['c']*100 if i+n<len(cc) else 0
            g1,g3,g6,g12 = g(1),g(3),g(6),g(12)

            all_entries.append({
                'tok':tok, 'hour_et':h_et,
                'rsi':round(rsi_v,1),
                'macd_pos': macd_v>0,
                'above_ema20': c['c']>e20,
                'above_ema50': c['c']>e50,
                'vol_ratio':round(vol_r,2),
                'pct_from_low':round(pfl,2),
                'range_pos':round(rng_p,2),
                'roc':round(roc,2),
                'atr_pct':round(atr_pct,2),
                'btc_rsi':round(btc_rsi,1),
                'btc_1h':round(btc_1h,3),
                'btc_4h':round(btc_4h,3),
                'g1':round(g1,3),'g3':round(g3,3),
                'g6':round(g6,3),'g12':round(g12,3),
                'win3': g3>=0.5, 'win6': g6>=0.5,
            })
        print(f'{len(cc)} candles → {len([e for e in all_entries if e["tok"]==tok])} points')
    except Exception as e:
        print(f'ERROR: {e}')
    time.sleep(0.3)

json.dump(all_entries, open(OUTPUT,'w'))
print(f'\nTotal: {len(all_entries)} data points saved to {OUTPUT}')
