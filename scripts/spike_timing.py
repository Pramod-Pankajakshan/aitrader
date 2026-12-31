import urllib.request, json, time, ssl, datetime

ctx = ssl._create_unverified_context()

# Only the missed ones
coins = [
    ("UNI",   "uniswap"),
    ("THETA", "theta-token"),
    ("ATOM",  "cosmos"),
    ("LTC",   "litecoin"),
    ("ICP",   "internet-computer"),
]

start = int(datetime.datetime(2026, 9, 14, tzinfo=datetime.timezone.utc).timestamp())
end   = int(datetime.datetime(2026, 9, 19, tzinfo=datetime.timezone.utc).timestamp())

def ts_to_str(ms):
    return datetime.datetime.fromtimestamp(ms / 1000, tz=datetime.timezone.utc).strftime("%m/%d %H:%M UTC")

for sym, cg_id in coins:
    base = "https://api.coingecko.com/api/v3/coins/"
    url  = base + cg_id + "/market_chart/range?vs_currency=usd&from=" + str(start) + "&to=" + str(end)
    try:
        with urllib.request.urlopen(url, timeout=10, context=ctx) as r:
            data = json.loads(r.read())
        prices = data["prices"]  # [[ts_ms, price], ...]
        if not prices:
            print(sym + ": NO DATA\n")
            continue

        vals  = [p[1] for p in prices]
        times = [p[0] for p in prices]

        overall_low  = min(vals)
        overall_high = max(vals)
        total_swing  = (overall_high - overall_low) / overall_low * 100

        # Find the spike: track rolling minimum, detect when price rises >5% from that low
        running_low     = vals[0]
        running_low_idx = 0
        spike_start_idx = None
        spike_start_low = None
        spike_peak_idx  = None
        spike_peak_val  = None
        max_rise        = 0

        for i in range(1, len(vals)):
            if vals[i] < running_low:
                running_low     = vals[i]
                running_low_idx = i
            rise = (vals[i] - running_low) / running_low * 100
            if rise > max_rise:
                max_rise        = rise
                spike_start_idx = running_low_idx
                spike_start_low = running_low
                spike_peak_idx  = i
                spike_peak_val  = vals[i]

        # Find +5% crossover time (first time price exceeded low+5%)
        cross5_idx = None
        if spike_start_idx is not None:
            threshold = spike_start_low * 1.05
            for i in range(spike_start_idx, len(vals)):
                if vals[i] >= threshold:
                    cross5_idx = i
                    break

        print("=" * 60)
        print(sym + "  total swing: %.1f%%  ($%.4f -> $%.4f)" % (total_swing, overall_low, overall_high))
        if spike_start_idx is not None:
            print("  Spike LOW  : $%.4f  at %s" % (spike_start_low, ts_to_str(times[spike_start_idx])))
            if cross5_idx:
                pct_at_cross = (vals[cross5_idx] - spike_start_low) / spike_start_low * 100
                print("  +5%% cross  : $%.4f  at %s  (+%.1f%% from low)" % (vals[cross5_idx], ts_to_str(times[cross5_idx]), pct_at_cross))
            print("  Spike PEAK : $%.4f  at %s  (+%.1f%% from low)" % (spike_peak_val, ts_to_str(times[spike_peak_idx]), max_rise))
        print()

    except Exception as e:
        print(sym + "  ERROR: " + str(e) + "\n")
    time.sleep(4)
