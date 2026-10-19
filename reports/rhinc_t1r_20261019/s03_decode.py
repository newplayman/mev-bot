import json, collections, time, bisect
W = json.load(open('window.json')); E = json.load(open('events_raw.json'))
starts = sorted((v['first_block'], k) for k, v in W['day_start_blocks'].items())
def day(b):
    i = bisect.bisect_right([s for s, _ in starts], b) - 1
    return starts[i][1]
MKT = '0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589'
liq = []
for l in E['liq']:
    d = l['data'][2:]; w = [int(d[i*64:(i+1)*64], 16) for i in range(5)]
    b = int(l['blockNumber'], 16)
    liq.append({'day': day(b), 'block': b, 'tx': l['transactionHash'], 'tx_index': int(l['transactionIndex'], 16), 'log_index': int(l['logIndex'], 16),
        'market': l['topics'][1], 'caller': '0x' + l['topics'][2][-40:], 'borrower': '0x' + l['topics'][3][-40:],
        'repaid_assets': w[0], 'repaid_shares': w[1], 'seized_assets': w[2], 'bad_debt_assets': w[3], 'bad_debt_shares': w[4]})
rel = []
for l in E['rel']:
    b = int(l['blockNumber'], 16)
    rel.append({'day': day(b), 'block': b, 'tx': l['transactionHash'], 'tx_index': int(l['transactionIndex'], 16), 'topics': l['topics'], 'data_len': (len(l['data']) - 2)//2})
with open('liquidations_20261012_to_freeze.jsonl', 'w') as f:
    for x in liq: f.write(json.dumps(x) + '\n')
with open('releases_20261012_to_freeze.jsonl', 'w') as f:
    for x in rel: f.write(json.dumps(x) + '\n')
by = collections.defaultdict(lambda: collections.Counter())
for x in liq: by[x['day']][x['market'] == MKT and 'wwsNET' or 'other'] += 1
print('liq per day:', {k: dict(v) for k, v in sorted(by.items())})
print('rel per day:', dict(sorted(collections.Counter(x['day'] for x in rel).items())))
print('liq markets:', collections.Counter(x['market'][:10] for x in liq))
print('liq unique tx', len({x['tx'] for x in liq}), 'callers', collections.Counter(x['caller'] for x in liq).most_common(6))
print('rel callers n txs', len({x['tx'] for x in rel}), 'topics0', collections.Counter(x['topics'][0] for x in rel))
w = [x for x in liq if x['market'] == MKT]
for x in w: print(x['day'], x['block'], x['tx_index'], x['borrower'][:10], x['repaid_assets'], x['seized_assets'], x['bad_debt_assets'])
