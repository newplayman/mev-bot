import json, collections
rows=[json.loads(l) for l in open("l1_rows_moonwell_full.jsonl")]
def net(r): return r["net_est_usd"] or 0
def netl(r): return r["net_liq_usd"] or 0
calm=[r for r in rows if not r["is_burst"]]
sub=[r for r in calm if r["trigger_class"]!="SELF_UPDATE" and (r["window_blocks"] or 0)>=2]
tot=sum(net(r) for r in sub); totl=sum(netl(r) for r in sub)
allcalm=sum(net(r) for r in calm); allcalml=sum(netl(r) for r in calm)
print("subset n",len(sub),"net",round(tot,2),"/27",round(tot/27,2),"| net_liq",round(totl,2),"/27",round(totl/27,2))
print("share(net_est basis)",round(tot/allcalm*100,2),"% ; share(net_liq basis)",round(totl/allcalml*100,2),"%")
cnt=collections.Counter(r["liquidator"] for r in sub); ln=collections.defaultdict(float)
for r in sub: ln[r["liquidator"]]+=max(0,net(r))
pos=sum(ln.values())
print("top liquidators by count:",[(a[:10],c,round(c/len(sub)*100,1)) for a,c in cnt.most_common(5)])
print("top liquidators by +net:",[(a[:10],round(v,1),round(v/pos*100,1)) for a,v in sorted(ln.items(),key=lambda kv:-kv[1])[:5]])
# window=1800 share
w18=[r for r in sub if r["window_blocks"]==1800]
print("window=1800 n",len(w18),"net",round(sum(net(r) for r in w18),2),"=",round(sum(net(r) for r in w18)/tot*100,1),"% of subset")
nonw18=[r for r in sub if r["window_blocks"]!=1800]
print("window 2..1799 n",len(nonw18),"net",round(sum(net(r) for r in nonw18),2),"=> per day",round(sum(net(r) for r in nonw18)/27,3))
# strict "genuinely short window" 2-300
sh=[r for r in sub if 2<=r["window_blocks"]<=300]
print("window 2-300 calm n",len(sh),"net",round(sum(net(r) for r in sh),2),"per day",round(sum(net(r) for r in sh)/27,3))
# excluding top borrower
byb=collections.defaultdict(float)
for r in sub: byb[r["borrower"]]+=net(r)
tb=max(byb,key=byb.get)
ex=[r for r in sub if r["borrower"]!=tb]
exn=sum(net(r) for r in ex); exl=sum(netl(r) for r in ex)
print("excl top borrower",tb,"net",round(exn,2),"/27",round(exn/27,2),"net_liq/27",round(exl/27,2),"share of calm-all(excluding same)",round(exn/(allcalm-byb[tb])*100,1))
print("top borrower contributes",round(byb[tb],2),round(byb[tb]/tot*100,1),"% ; n events",sum(1 for r in sub if r["borrower"]==tb))
# top5 trades concentration
s=sorted(sub,key=lambda r:-net(r))
for k in (1,3,5,10): print("top",k,"trades =",round(sum(net(r) for r in s[:k]),1),round(sum(net(r) for r in s[:k])/tot*100,1),"%")
# thresholds: trades with net>=100
big=[r for r in sub if net(r)>=100]
print("subset trades net>=100:",len(big),"sum",round(sum(net(r) for r in big),1))
# gas stats
g=[r["gas_usd"] for r in rows]
print("gas median",sorted(g)[len(g)//2],"p90",sorted(g)[int(len(g)*.9)],"max",max(g))
# daily positive
print("window distribution of subset net by day-of-week etc skipped")
# repay size distribution
rp=sorted(r["repay_usd"] for r in rows)
print("repay_usd median",rp[len(rp)//2],"p90",rp[int(len(rp)*.9)],"count>=1000",sum(1 for x in rp if x>=1000),"count>=100",sum(1 for x in rp if x>=100),"count<10",sum(1 for x in rp if x<10))
# dust fraction
print("net<=0:",sum(1 for r in rows if net(r)<=0),"of",len(rows))
