import sys, random, collections; sys.path.insert(0,'.')
from t1r_util import *
PM='0x8366a39cc670b4001a1121b8f6a443a643e40951'; UNI='0xf177d86a28b520e3e396e4f3b96cd8e72d7dabd8'
POSM='0x58daec3116aae6d93017baaea7749052e8a04fa7'; SV='0xf3334192d15450cdd385c8b70e03f9a6bd9e673b'
SWAP='0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f'
L=json.load(open('logs_misc.json'))['uni']
x=[l for l in L if PM[2:] in (l['topics'][1][-40:],l['topics'][2][-40:])]
txs=sorted({l['transactionHash'] for l in x}); random.seed(7); sm=random.sample(txs,min(120,len(txs)))
ids=collections.Counter()
for h in sm:
    rc=call('eth_getTransactionReceipt',[h],'v4uni_tx')
    for g in rc['logs']:
        if g['address'].lower()==PM and g['topics'][0]==SWAP: ids[g['topics'][1]]+=1
print(len(ids),ids.most_common(10),flush=True)
keys={}
for pid,n in ids.most_common():
    r=ecs(POSM,'0x86b6be7d'+pid[2:52]+'0'*14)   # bytes25 left-aligned
    if r is None: keys[pid]={'n_swaps_sample':n,'key':None}; continue
    w=words(r); key={'c0':addr(w[0]),'c1':addr(w[1]),'fee':int(w[2],16),'tickSpacing':int(w[3],16),'hooks':addr(w[4])}
    s0=ecs(SV,'0xc815641c'+pid[2:]); lq=ecs(SV,'0xfa6793d5'+pid[2:])
    st={}
    if s0: ww=words(s0); st={'sqrtPriceX96':int(ww[0],16),'tick':int(ww[1],16) if int(ww[1],16)<2**255 else int(ww[1],16)-2**256,'protocolFee':int(ww[2],16),'lpFee':int(ww[3],16)}
    keys[pid]={'n_swaps_sample':n,'key':key,'slot0':st,'liquidity':int(lq,16) if lq else None}
    print(pid[:12],n,key['c0'][:8],key['c1'][:8],key['fee'],key['hooks'][:8],st.get('tick'),keys[pid]['liquidity'],flush=True)
json.dump({'sampled_txs':len(sm),'pools':keys,'requests':count()},open('v4_uni_pools.json','w'),indent=1)
