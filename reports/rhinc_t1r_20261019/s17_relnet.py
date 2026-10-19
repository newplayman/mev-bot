import sys; sys.path.insert(0,'.')
from t1r_util import *
TR='0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef'
A=json.load(open('A_releases.json'))['releases']
out=[]
for r in A:
    rc=call('eth_getTransactionReceipt',[r['tx']],'rel_net')
    S={r['to'].lower(), r['from'].lower(), r['recipient'].lower()}
    net={}
    for g in rc['logs']:
        if g['topics'][0]==TR and len(g['topics'])==3 and len(g['data'])>2:
            a='0x'+g['topics'][1][-40:]; b='0x'+g['topics'][2][-40:]; v=int(g['data'],16)
            if b in S: net[g['address'].lower()]=net.get(g['address'].lower(),0)+v
            if a in S: net[g['address'].lower()]=net.get(g['address'].lower(),0)-v
    out.append({'tx':r['tx'],'block':r['block'],'nonce':r['nonce'],'from':r['from'],'to':r['to'],'fee_wei':r['fee_wei'],'net':{k:str(v) for k,v in net.items() if v},'n_logs':len(rc['logs'])})
json.dump(out,open('A_release_net.json','w'))
print(len(out),count())
