import sys,json; sys.path.insert(0,'.')
from t1r_util import *
A=json.load(open('A_releases.json'))['releases']
out=[]
for r in A:
    tr=rpc('debug_traceTransaction',[r['tx'],{'tracer':'prestateTracer','tracerConfig':{'diffMode':True}}],'trace_prestate')
    res=tr.get('result')
    if res is None: out.append({'tx':r['tx'],'error':str(tr)[:200]}); continue
    S={r['from'].lower(),r['to'].lower()}
    deltas={}
    pre={a.lower():v for a,v in res['pre'].items()}; post={a.lower():v for a,v in res['post'].items()}
    for a in set(pre)|set(post):
        b0=int(pre.get(a,{}).get('balance','0x0'),16) if a in pre else None
        b1=int(post.get(a,{}).get('balance','0x0'),16) if a in post and 'balance' in post[a] else None
        if a in S or (b0 is not None and b1 is not None and abs(b1-b0)>10**15):
            deltas[a]={'pre':b0,'post':b1}
    out.append({'tx':r['tx'],'block':r['block'],'from':r['from'],'to':r['to'],'fee_wei':r['fee_wei'],'tx_value':r['tx_value'],'deltas':deltas})
json.dump(out,open('A_prestate.json','w'))
print(len(out),count())
