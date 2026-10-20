import json
rs=[json.loads(l) for l in open("mw_arrival_diag.jsonl")]
print("| # | tx(前12) | 日期 | net_est | repay_usd | 借款人 | L-1800 抵押USD | L-1 抵押USD | L-1800 shortfall | L-1 shortfall |")
print("|---|---|---|---|---|---|---|---|---|---|")
keep=0; n=0
for i,r in enumerate(rs):
    p={x["L_minus"]:x for x in r["points"]}
    a,b=p.get(1800,{}),p.get(1,{})
    ok = a.get("shortfall_usd",0)>0 and b.get("shortfall_usd",0)>0 and a.get("coll_usd",0)>=0.9*b.get("coll_usd",1)
    keep+=ok; n+=1
    print(f"| {i+1} | {r['tx_hash'][:12]} | {r['day']} | {r['net']:.2f} | {r['repay_usd']:.2f} | {r['borrower'][:10]} | {a.get('coll_usd')} | {b.get('coll_usd')} | {a.get('shortfall_usd')} | {b.get('shortfall_usd')} |")
print("抵押在 L-1800 已在账(>=90% of L-1) 且 L-1800/L-1 均 shortfall>0 的笔数:",keep,"/",n)
print("所含净额合计",round(sum(r['net'] for r in rs),2))
