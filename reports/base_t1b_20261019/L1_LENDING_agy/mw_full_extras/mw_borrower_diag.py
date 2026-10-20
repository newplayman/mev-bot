import json, collections
rows=[json.loads(l) for l in open("l1_rows_moonwell_full.jsonl")]
def net(r): return r["net_est_usd"] or 0
def netl(r): return r["net_liq_usd"] or 0
sub=[r for r in rows if r["trigger_class"]=="PRE_BLOCK" and (r["window_blocks"] or 0)>=2 and not r["is_burst"]]
tot=sum(net(r) for r in sub)
byb=collections.defaultdict(list)
for r in rows: byb[r["borrower"]].append(r)
print("subset calm net",round(tot,2),"per day",round(tot/27,2))
rank=sorted(byb.items(), key=lambda kv:-sum(net(r) for r in kv[1] if r in sub))
for b,rs in rank[:8]:
    s=[r for r in rs if r in sub]
    print(b[:12],"events",len(rs),"in-subset calm n",len(s),"subset calm net",round(sum(net(r) for r in s),1),"share",round(sum(net(r) for r in s)/tot*100,1),"%",
          "classes",dict(collections.Counter(r["trigger_class"] for r in rs)),
          "liquidators",len({r["liquidator"] for r in rs}),"days",sorted({r["day_utc"][5:] for r in rs})[:12],
          "median repay",sorted(r["repay_usd"] for r in rs)[len(rs)//2])
# excluding top borrower
top=rank[0][0]
ex=[r for r in sub if r["borrower"]!=top]
print("excluding top borrower",top[:12],": calm net",round(sum(net(r) for r in ex),2),"per day",round(sum(net(r) for r in ex)/27,2), "share of calm all", round(sum(net(r) for r in ex)/sum(net(r) for r in rows if not r["is_burst"]-0 if True) if False else 0,3))
# excluding top 5 trades
srt=sorted(sub,key=lambda r:-net(r))
for k in (1,3,5,10):
    print("exclude top",k,"trades: per day",round((tot-sum(net(r) for r in srt[:k]))/27,2))
# day concentration of subset
dd=collections.defaultdict(float)
for r in sub: dd[r["day_utc"]]+=net(r)
print("days with subset net>0:",sum(1 for v in dd.values() if v>0),"of 27; top days:",sorted(dd.items(), key=lambda kv:-kv[1])[:6])
print("median daily subset net", sorted([dd.get(f"2026-{m:02d}-{d:02d}",0.0) for m,d in [(9,x) for x in range(20,31)]+[(10,x) for x in range(1,19)] if f"2026-{m:02d}-{d:02d}" not in ("2026-10-08","2026-10-15")])[13])
# the largest borrower events listing
b=rank[0][0]
for r in sorted(byb[b], key=lambda r:r["block_number"])[:80]:
    print(r["day_utc"][5:], r["block_number"], r["trigger_class"][:8], "w",r["window_blocks"], "repay",round(r["repay_usd"],1),"net",round(net(r),1), r["liquidator"][:8], "dbt",r["debt_asset"][:8],"col",r["collateral_asset"][:8])
