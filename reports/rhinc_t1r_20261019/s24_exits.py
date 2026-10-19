import sys,json; sys.path.insert(0,'.')
from t1r_util import *
V2F='0x8bcEaA40B9AcdfAedF85AdF4FF01F5Ad6517937f'; V3F='0x1f7d7550b1b028f7571e69a784071f0205fd2efa'
USDG='0x5fc5360D0400a0Fd4f2af552ADD042D716f1d168'; WETH='0x0bd7d308f8e1639fab988df18a8011f41eacad73'
def pad(a): return '%064x'%int(a,16)
mk=json.load(open('markets_in_window.json')); out={}
for mid,m in mk.items():
    c=m['coll']['address']; r={'symbol':m['coll']['symbol'],'v2':{},'v3':{}}
    for q,qn in ((USDG,'USDG'),(WETH,'WETH')):
        x=ecs(V2F,'0xe6a43905'+pad(c)+pad(q)); r['v2'][qn]=None if x is None else '0x'+x[-40:]
        for fee in (500,3000,10000):
            x=ecs(V3F,'0x1698ee82'+pad(c)+pad(q)+'%064x'%fee); r['v3'][f'{qn}/{fee}']=None if x is None else '0x'+x[-40:]
    r['exists']={k:v for s in (r['v2'],r['v3']) for k,v in s.items() if v and int(v,16)}
    out[mid]=r; print(mid[:10],r['symbol'],list(r['exists'].keys()),flush=True)
json.dump(out,open('exit_paths_other_markets.json','w'),indent=1)
