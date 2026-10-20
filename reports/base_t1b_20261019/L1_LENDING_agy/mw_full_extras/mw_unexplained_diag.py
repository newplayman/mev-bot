import json, collections, re
rows=[json.loads(l) for l in open("l1_rows_moonwell_full.jsonl")]
def net(r): return r["net_est_usd"] or 0
for cls in ("IN_BLOCK_UNEXPLAINED","HEALTHY_PRICE_UNCHANGED"):
    rs=[r for r in rows if r["trigger_class"]==cls]
    print("==",cls,len(rs),"net",round(sum(net(r) for r in rs),2),"median repay",sorted(r["repay_usd"] for r in rs)[len(rs)//2],"max repay",max(r["repay_usd"] for r in rs))
    pb=[]
    for r in rs:
        m=re.search(r"(\d+) price-log",r["trigger_reason"]) or re.search(r"price-logs before liq tx=(\d+)",r["trigger_reason"])
        pb.append(int(m.group(1)) if m else -1)
    print("  price-logs-before-liq-tx counts:",collections.Counter(pb))
    print("  is_liq_l (shortfall at L end >0):",collections.Counter(r["is_liq_l"] for r in rs))
    print("  top by net:",[(r["tx_hash"][:12],r["day_utc"],round(net(r),2),r["debt_asset"][:8],r["collateral_asset"][:8],r["liquidator"][:8]) for r in sorted(rs,key=lambda r:-net(r))[:5]])
    print("  distinct borrowers",len({r["borrower"] for r in rs}), "tx_to top:",collections.Counter(r["tx_to"][:10] for r in rs).most_common(3))
sb=[r for r in rows if r["trigger_class"]=="SAME_BLOCK_PUSH"]
print("== SBP",len(sb),"push_tx_to counts",collections.Counter((r["push_info"]["push_tx_to"][:10],r["push_info"]["push_selector"]) for r in sb))
print("window None for all non PRE_BLOCK:", all(r["window_blocks"] is None for r in rows if r["trigger_class"]!="PRE_BLOCK"))
print("self_update_emitters nonempty:", sum(1 for r in rows if r["self_update_emitters"]))
print("tx_to==atlas:", sum(1 for r in rows if r["tx_to"]=="0x583dcfef0d240dc80753f0f0b26513fee27d9b77"))
print("push by atlas ('0x583dcfef') in SBP:", sum(1 for r in sb if r["push_info"]["push_tx_to"]=="0x583dcfef0d240dc80753f0f0b26513fee27d9b77"))
