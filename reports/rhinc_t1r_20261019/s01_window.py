import sys, json, calendar, time
sys.path.insert(0, '.')
from t1r_rpc import *
head = call('eth_getBlockByNumber', ['latest', False], 'freeze_head')
H = int(head['number'], 16)
# freeze a slightly older, stable block
FZ = H - 20
fb = call('eth_getBlockByNumber', [hex(FZ), False], 'freeze')
fts = int(fb['timestamp'], 16)
def ts(n):
    return int(call('eth_getBlockByNumber', [hex(n), False], 'bsearch')['timestamp'], 16)
def first_block_at(t, lo=83_000_000, hi=FZ):
    while lo < hi:
        m = (lo + hi) // 2
        if ts(m) >= t: hi = m
        else: lo = m + 1
    return lo
days = ['2026-10-%02d' % d for d in range(12, 20)]
out = {'freeze_block': FZ, 'freeze_hash': fb['hash'], 'freeze_ts': fts,
       'freeze_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(fts)), 'day_start_blocks': {}}
for d in days:
    t = calendar.timegm(time.strptime(d, '%Y-%m-%d'))
    b = first_block_at(t)
    out['day_start_blocks'][d] = {'utc_ts': t, 'first_block': b, 'block_ts': ts(b), 'prev_block_ts': ts(b - 1)}
    print(d, b, flush=True)
json.dump(out, open('window.json', 'w'), indent=1)
print(json.dumps(out)[:400], 'requests', count())
