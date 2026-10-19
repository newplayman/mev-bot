import sys, json
sys.path.insert(0, '.')
from t1r_rpc import *
W = json.load(open('window.json')); FZ = W['freeze_block']
MORPHO = '0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010'
REL = '0x7a8f74C2585F84c781F951B7f2FF21337D5b630b'
MKT = '0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589'
LIQ = '0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41'
BOR = '0x570954540bed6b1304a87dfe815a5eda4a648f7097a16240dcd85c9b5fd42a43'
def scan(flt, a, b, step=100_000, label=''):
    out, cov = [], []
    s = a
    while s <= b:
        e = min(b, s + step - 1)
        r = rpc('eth_getLogs', [dict(flt, fromBlock=hex(s), toBlock=hex(e))], label)
        if 'result' not in r:
            # one bounded retry with half step
            err = r
            if step > 12_500:
                sub = scan(flt, s, e, step // 4, label)
                out += sub[0]; cov += sub[1]
            else:
                cov.append({'from': s, 'to': e, 'status': 'ERROR', 'err': str(err)[:200]})
        else:
            out += r['result']; cov.append({'from': s, 'to': e, 'status': 'OK', 'n': len(r['result'])})
        s = e + 1
    return out, cov
res = {}
start = W['day_start_blocks']['2026-10-12']['first_block']
liq, c1 = scan({'address': MORPHO, 'topics': [LIQ]}, start, FZ, label='liq'); print('liq', len(liq), flush=True)
rel, c2 = scan({'address': REL}, start, FZ, label='rel'); print('rel', len(rel), flush=True)
bor, c3 = scan({'address': MORPHO, 'topics': [BOR, MKT]}, 90295810, FZ, label='borrow_new'); print('bor', len(bor), flush=True)
json.dump({'liq': liq, 'rel': rel, 'bor_new': bor, 'cov': {'liq': c1, 'rel': c2, 'bor': c3}, 'requests': count()}, open('events_raw.json', 'w'))
print('gaps', [c for c in c1 + c2 + c3 if c['status'] != 'OK'], 'requests', count())
