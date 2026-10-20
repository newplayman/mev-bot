import json, collections, statistics, sys
rows=[json.loads(l) for l in open("l1_rows_moonwell_full.jsonl")]
rows.sort(key=lambda r:(r["block_number"],r["log_index"]))
byb=collections.defaultdict(list)
for r in rows: byb[r["borrower"]].append(r)
print("distinct borrowers", len(byb), "max events per borrower", max(len(v) for v in byb.values()))
print("events/borrower distribution", sorted(collections.Counter(len(v) for v in byb.values()).items()))
def net(r): return r["net_est_usd"] or 0
sub=[r for r in rows if r["trigger_class"]=="PRE_BLOCK" and (r["window_blocks"] or 0)>=2]
fresh=[];follow=[]
for r in sub:
    prevs=[p for p in byb[r["borrower"]] if (p["block_number"],p["log_index"])<(r["block_number"],r["log_index"])]
    if prevs:
        p=prevs[-1]; gap=r["block_number"]-p["block_number"]
        r["_prev_gap"]=gap
        F=r["block_number"]-r["window_blocks"]
        r["_spans_prev"]= p["block_number"]>=F
    else:
        r["_prev_gap"]=None; r["_spans_prev"]=False
    (follow if r["_spans_prev"] else fresh).append(r)
cal=lambda rs:[r for r in rs if not r["is_burst"]]
for name,rs in (("fresh",fresh),("follow-up",follow)):
    c=cal(rs); print(name,"n",len(rs),"calm n",len(c),"calm net",round(sum(net(r) for r in c),2),"daily",round(sum(net(r) for r in c)/27,2), "n liquidators", len({r["liquidator"] for r in c}))
print("--- top subset calm rows with prev info")
for r in sorted(cal(sub),key=lambda r:-net(r))[:15]:
    print(r["tx_hash"][:12],r["day_utc"],"w",r["window_blocks"],"net",round(net(r),1),"prev_gap",r["_prev_gap"],"spans_prev",r["_spans_prev"],"liq",r["liquidator"][:8],"borrower",r["borrower"][:8],"events_for_borrower",len(byb[r["borrower"]]))
g=[r["_prev_gap"] for r in follow]
print("follow-up prev_gap blocks: median",statistics.median(g) if g else None, "p25",sorted(g)[len(g)//4] if g else None, "p75",sorted(g)[3*len(g)//4] if g else None)
print("window=1800 rows with prior event same borrower", sum(1 for r in sub if r["window_blocks"]==1800 and r["_prev_gap"] is not None), "of", sum(1 for r in sub if r["window_blocks"]==1800))
