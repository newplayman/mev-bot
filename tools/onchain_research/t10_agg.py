#!/usr/bin/env python3
"""T10: aggregate per-market liquidation stats + oracle structure + timing features."""
import json,glob,collections,sys,math
D="/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T10"
rows=[]
for f in sorted(glob.glob(D+'/c*.json')):
    d=json.load(open(f)); cid=d['chain']
    mk={m['marketId']:m for m in d['markets']+d.get('markets_extra',[])}
    ev=collections.defaultdict(list)
    for e in d['liqs']:
        if e['data']: ev[e['market']['marketId']].append(e)
    for k,es in ev.items():
        m=mk.get(k)
        if not m: continue
        dec=m['loanAsset']['decimals']; px=m['loanAsset']['priceUsd'] or 0
        lt=int(m['lltv'])/1e18; lif=min(1.15,1/(1-0.3*(1-lt)))
        rep=sum(int(e['data']['repaidAssets']) for e in es)/10**dec*px
        ts=sorted(e['timestamp'] for e in es)
        bursts=1+sum(1 for a,b in zip(ts,ts[1:]) if b-a>300)
        o=m['oracle']; od=o.get('data') or {}
        feeds={x:(od.get(x) or {}).get('address') for x in ('baseFeedOne','baseFeedTwo','quoteFeedOne','quoteFeedTwo')}
        vaults={x:(od.get(x) or {}).get('address') for x in ('baseOracleVault','quoteOracleVault')}
        def conc(P):
            c=collections.Counter(t%P for t in ts); bins=collections.Counter(int(t%P*60//P) for t in ts)  # 60 bins
            return max(bins.values())/len(ts)
        rows.append(dict(cid=cid,mid=k,pair=f"{(m['collateralAsset'] or {}).get('symbol')}/{m['loanAsset']['symbol']}",lltv=lt,otype=o['type'],oracle=o['address'],
          nf=sum(1 for v in feeds.values() if v),nv=sum(1 for v in vaults.values() if v),feeds=[v for v in feeds.values() if v],vaults=[v for v in vaults.values() if v],
          n=len(es),bursts=bursts,rep=rep,gross=rep*(lif-1),liqs=len({e['data']['liquidator'] for e in es}),borrow=(m['state'] or {}).get('borrowAssetsUsd') or 0,
          first=ts[0],last=ts[-1],c1800=conc(1800) if len(ts)>=10 else None,c3600=conc(3600) if len(ts)>=10 else None,c8h=conc(28800) if len(ts)>=10 else None,c24=conc(86400) if len(ts)>=10 else None,
          wkend=sum(1 for t in ts if ((t//86400+4)%7)>=5)/len(ts)))
rows.sort(key=lambda r:-r['gross'])
json.dump(rows,open(D+'/agg.json','w'))
print(len(rows),"markets;total gross",int(sum(r['gross'] for r in rows)))
print("by chain gross:",{c:int(sum(r['gross'] for r in rows if r['cid']==c)) for c in sorted({r['cid'] for r in rows})})
if len(sys.argv)>1:
  for r in rows[:int(sys.argv[1])]:
    print(r['cid'],r['pair'],r['lltv'],r['otype'][:8],'nf%d nv%d'%(r['nf'],r['nv']),'n',r['n'],'bursts',r['bursts'],'rep',int(r['rep']),'gross',int(r['gross']),'liqs',r['liqs'],'c60:',[round(r[x],2) if r[x] else None for x in('c1800','c3600','c8h','c24')],'wk%.2f'%r['wkend'])
