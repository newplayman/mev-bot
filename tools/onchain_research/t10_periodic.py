#!/usr/bin/env python3
"""T10: Rayleigh periodicity test on liquidation-burst start times (bursts: gap>300s) per market."""
import json,glob,math,cmath,collections
D="/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T10"
Ps=[60,300,600,900,1800,3600,7200,14400,21600,28800,43200,86400]
out=[]
for f in sorted(glob.glob(D+'/c*.json')):
    d=json.load(open(f)); mk={m['marketId']:m for m in d['markets']+d.get('markets_extra',[])}
    ev=collections.defaultdict(list)
    for e in d['liqs']:
        if e['data']: ev[e['market']['marketId']].append(e['timestamp'])
    for k,ts in ev.items():
        ts.sort(); st=[t for i,t in enumerate(ts) if i==0 or t-ts[i-1]>300]
        if len(st)<15 or k not in mk: continue
        m=mk[k]; best=None
        for P in Ps:
            z=sum(cmath.exp(2j*math.pi*t/P) for t in st)/len(st); R=abs(z); p=math.exp(-len(st)*R*R)
            if best is None or p<best[1]: best=(P,p,R)
        out.append((d['chain'],f"{(m['collateralAsset'] or {}).get('symbol')}/{m['loanAsset']['symbol']}",len(st),best))
for o in sorted(out,key=lambda o:o[3][1])[:25]: print(o[0],o[1],'bursts',o[2],'P',o[3][0],'p=%.1e'%o[3][1],'R=%.2f'%o[3][2])
