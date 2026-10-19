import sys; sys.path.insert(0,'.')
from t1r_util import *
JAR='0x2aC03e14Cfe755426DaAEe0a4994184Ce81482F8'
A=json.load(open('A_releases.json'))['releases']
assets=sorted({a for r in A for a in r['assets']})
out={}
for a in assets:
    if int(a,16)==0: continue
    o={'address':a}
    for n,sel in [('symbol','0x95d89b41'),('decimals','0x313ce567')]:
        r=ecs(a,sel); o[n]=None if r is None else (decstr(r) if n=='symbol' else (int(r,16) if len(r)>2 else None))
    r=ecs(a,'0x70a08231'+'%064x'%int(JAR,16)); o['jar_balance_raw']=None if r is None or len(r)<3 else int(r,16)
    out[a]=o
json.dump({'freeze_block':FZ,'tokens':out,'requests':count()},open('A_jar_balances.json','w'),indent=1)
print(len(out),count())
