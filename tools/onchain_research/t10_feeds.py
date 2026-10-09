#!/usr/bin/env python3
"""T10: probe Chainlink-style feeds: description/decimals/latest + walk back N rounds -> update cadence. usage: t10_feeds.py <chain> <rpc> <N> addr..."""
import sys,os,json,statistics
sys.path.insert(0,os.path.dirname(__file__))
from t5_rpc import R
D="/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T10"
cid,url,N=sys.argv[1],sys.argv[2],int(sys.argv[3]); r=R(url,2.5)
def s(h):
    try:
        b=bytes.fromhex(h[2:]); l=int.from_bytes(b[32:64],'big'); return b[64:64+l].decode('utf8','replace')
    except Exception: return None
def rd(h):
    if not isinstance(h,str) or len(h)<2+64*5: return None
    w=[int(h[2+64*i:66+64*i],16) for i in range(5)]
    if w[1]>=2**255: w[1]-=2**256
    return w  # roundId, answer, startedAt, updatedAt, answeredIn
out={}
for a in sys.argv[4:]:
    desc=s(r.ec(a,"0x7284e416")); dec=r.ec(a,"0x313ce567"); lr=rd(r.ec(a,"0xfeaf968c"))
    rec={"desc":desc,"dec":int(dec,16) if isinstance(dec,str) and dec.startswith('0x') and len(dec)>2 else None,"latest":lr}
    if lr:
        rows=[lr]; rid=lr[0]
        for i in range(N):
            rid-=1; x=rd(r.ec(a,"0x9a6fc8f5"+hex(rid)[2:].zfill(64)))
            if not x or x[3]==0: break
            rows.append(x)
        rec["rounds"]=[(x[0],x[1],x[3]) for x in rows]
        ts=[x[3] for x in rows]; iv=[ts[i]-ts[i+1] for i in range(len(ts)-1)]
        if iv:
            rec["iv_min"]=min(iv); rec["iv_med"]=statistics.median(iv); rec["iv_max"]=max(iv); rec["span_h"]=(ts[0]-ts[-1])/3600
            dv=[abs(rows[i][1]-rows[i+1][1])/abs(rows[i+1][1]) if rows[i+1][1] else 0 for i in range(len(rows)-1)]
            rec["dev_med_pct"]=100*statistics.median(dv); rec["dev_max_pct"]=100*max(dv)
    out[a]=rec; print(cid,a,desc,rec.get("iv_med"),rec.get("iv_max"),rec.get("dev_med_pct"),flush=True)
    json.dump(out,open(f"{D}/feeds_{cid}_{os.getpid()}.json","w"))
