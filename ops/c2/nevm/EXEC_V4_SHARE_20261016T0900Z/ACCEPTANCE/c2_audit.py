import json, hashlib, collections, sys
from pathlib import Path
B=Path('/data2/c2-nevm-exec-v4-share-20261016T0900Z')
H=Path('/data2/c2-nevm-k1-7d-sonnet-20261015T2255Z')
sys.path.insert(0,str(H))
from srcstore import SourceStore
rows=[json.loads(x) for x in (B/'rows.jsonl').read_text().splitlines()]
manifest=json.loads((B/'manifest.json').read_text())
for m in manifest['sources']+manifest['outputs']:
    assert hashlib.sha256(Path(m['path']).read_bytes()).hexdigest()==m['sha256'],m['path']
events={r['tx'].lower():r for r in map(json.loads,(H/'exec_events.jsonl').read_text().splitlines())}
s1={r['tx'].lower():r for r in map(json.loads,Path('/data2/c2-nevm-hook-m2-20261016T0455Z/S1/rows.jsonl').read_text().splitlines())}
assert len(rows)==len(events)==len(set(r['tx'] for r in rows))==203
store=SourceStore(); raw_count=0; v4legs=0; day=collections.defaultdict(list); cats=collections.Counter(); issues=[]
for r in rows:
    e=events[r['tx']]; assert (r['day'],r['N'],r['weight'],r['usd_gross'])==(e['day'],e['N'],e['weight'],e['competitor_gross_usd'])
    assert abs(r['usd_gross']-s1[r['tx']]['usd_gross'])<1e-9
    assert r['weight']==s1[r['tx']]['weight']
    ev=r['evidence']; root=ev['source_root']; payload=[]
    for kind,method in [('receipt','eth_getTransactionReceipt'),('trace','debug_traceTransaction')]:
        obj,meta=store.load(root,ev[kind+'_seq'],method,r['tx']); raw_count+=1
        assert meta['raw_sha256']==ev[kind+'_raw_sha256']; payload.append(obj)
    rc,tr=payload
    assert rc['transactionHash'].lower()==r['tx'] and int(rc['blockNumber'],16)==r['N'] and int(rc['status'],16)==1
    assert r['route_integrity']=='COMPLETE' and 2<=len(r['legs'])<=4
    hooks=[]
    trace_inputs=[]
    def visit(t):
        if str(t.get('to','')).lower()=='0x8366a39cc670b4001a1121b8f6a443a643e40951': trace_inputs.append(t.get('input','').lower())
        for c in t.get('calls',[]): visit(c)
    visit(tr)
    for leg in r['legs']:
        if leg['proto']!='V4':continue
        key=leg['pool_key']; assert len(key)==5
        hooks.append(key[4].lower()); v4legs+=1
        assert leg['pool'].lower()=='0x8366a39cc670b4001a1121b8f6a443a643e40951'
        assert leg['hook'].lower()==key[4].lower()
        # ABI PoolKey exists verbatim in original call trace, plus PoolId in original PM log.
        encoded=''.join([key[0][2:].lower().zfill(64),key[1][2:].lower().zfill(64),format(int(key[2]),'064x'),format(int(key[3])%(1<<256),'064x'),key[4][2:].lower().zfill(64)])
        assert any(encoded in inp for inp in trace_inputs),(r['tx'],'PoolKey absent from PM calls')
        assert any(log['address'].lower()==leg['pool'].lower() and leg['pool_id'].lower() in [x.lower() for x in log['topics']] for log in rc['logs']),(r['tx'],'PoolId absent')
    z='0x'+'0'*40; c='0x08e52564bad99e05a694b4809f397edca417a080'
    assert all(h in (z,c) for h in hooks)
    cat='NO_V4' if not hooks else ('V4_C018' if c in hooks else 'V4_ZERO_HOOK_ONLY')
    assert r['category']==cat
    cats[cat]+=1; day[r['day']].append(r)
def totals(rs):return [len(rs),sum(r['weight'] for r in rs),sum(r['weight']*r['usd_gross'] for r in rs)]
den=totals(rows); result={'manifest_items_pass':len(manifest['sources']+manifest['outputs']),'source_verified_raw':raw_count,'poolkey_and_poolid_verified_v4_legs':v4legs,'categories':dict(cats),'denominator':den,'slices':{},'daily':{}}
for cat in ['V4_ZERO_HOOK_ONLY','V4_C018','V4_SUPPORTED','NO_V4']:
    def match(r):return r['category']!='NO_V4' if cat=='V4_SUPPORTED' else r['category']==cat
    vals=totals([r for r in rows if match(r)])
    result['slices'][cat]={'totals':vals,'percent':[100*v/d for v,d in zip(vals,den)]}
for d,rs in sorted(day.items()):
    dd=totals(rs); result['daily'][d]={'denominator':dd,'zero':totals([r for r in rs if r['category']=='V4_ZERO_HOOK_ONLY']),'supported':totals([r for r in rs if r['category']!='NO_V4'])}
print(json.dumps(result,indent=2))
