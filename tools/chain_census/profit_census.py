"""Offline strategy classification of realized transaction receipts; trace-sample is read-only."""
from __future__ import annotations
import argparse, gzip, hashlib, json, random, sys, time
from collections import defaultdict
from pathlib import Path
from typing import Any
from tools.chain_census import attribution as attr
from tools.chain_census.universe import iter_logs_from_shards
from tools.chain_census.topic_census import ReadOnlyRpc, topic
from tools.chain_census.collect import RateLimiter, SharedP5RateLimiter

WETH_DEPOSIT=topic("Deposit(address,uint256)").lower(); WETH_WITHDRAW=topic("Withdrawal(address,uint256)").lower()
LIQUIDATION={topic(s).lower() for s in ("LiquidationCall(address,address,address,uint256,uint256,address,bool)","LiquidateBorrow(address,address,uint256,address,uint256)","Liquidate(bytes32,address,address,uint256,uint256,uint256,uint256,uint256)")}
UNVERIFIED_LIQUIDATION={topic("Liquidate(address,address,address,uint256,uint256,uint256)").lower()}
ORACLE=topic("AnswerUpdated(int256,uint256,uint256)").lower(); PAIR=topic("PairCreated(address,address,address,uint256)").lower()
INIT=topic("Initialize(bytes32,address,address,uint24,int24,address,uint160,int24)").lower()
POOL_CREATED=topic("PoolCreated(address,address,uint24,int24,address)").lower()
MINT=topic("Mint(address,address,int24,int24,uint128,uint256,uint256)").lower()  # Uniswap V3
BURN=topic("Burn(address,int24,int24,uint128,uint256,uint256)").lower()  # Uniswap V3
MODIFY=topic("ModifyLiquidity(bytes32,address,int24,int24,int256,bytes32)").lower()
TRANSFER=attr.TRANSFER_TOPIC.lower()

def read_json(path): return json.loads(Path(path).read_text())
def load_rows(path):
    op=gzip.open if str(path).endswith(".gz") else open
    with op(path,"rt",encoding="utf8") as f: return [json.loads(x) for x in f if x.strip()]

def classify(shards_dir: Path, txmeta_path: Path, decimals_path: Path|None=None, prices_path: Path|None=None,
             eth_usd: float|None=None, attribution_path: Path|None=None, topic_path: Path|None=None,
             big_swap_usd: float=10000, new_pool_blocks: int=100, aggregate_routes: set[str]|None=None,
             registry_path: Path|None=None,
             seed: int=5091) -> dict:
    txmeta={x.get("hash","").lower():x for x in load_rows(txmeta_path)}
    logs_by_tx=defaultdict(list)
    for l in iter_logs_from_shards(shards_dir):
        h=(l.get("transactionHash") or "").lower()
        if h: logs_by_tx[h].append(l)
    # Receipts supply Transfer/WETH logs absent from the pre-filtered census shards.
    for h,m in txmeta.items():
        if isinstance(m.get("logs"),list): logs_by_tx[h].extend(m["logs"])
    malformed_logs=set()
    for h,ls in list(logs_by_tx.items()):
        valid=[]
        for log in ls:
            try:
                for key in ("blockNumber","logIndex"):
                    value=log.get(key,"0x0")
                    int(value,16) if isinstance(value,str) else int(value)
                valid.append(log)
            except (TypeError,ValueError):
                malformed_logs.add(h)
        logs_by_tx[h]=valid
    for h,ls in list(logs_by_tx.items()):
        unique={}
        for l in ls:
            key=(str(l.get("transactionHash") or h).lower(),str(l.get("logIndex") or ""),str(l.get("address") or "").lower(),str((l.get("topics") or [""])[0]).lower())
            unique[key]=l
        logs_by_tx[h]=list(unique.values())
    dec=attr.load_decimals(decimals_path); prices=attr.load_prices(prices_path,eth_usd)
    # Reuse the canonical CYCLIC decoder and sink rules from attribution.
    poolmeta=attr.load_pool_meta(None,registry_path)
    cyc=attr.extract_incumbent_arbitrages((l for group in logs_by_tx.values() for l in group),poolmeta,dec,prices)
    cyc_by_hash={x.tx_hash:x for x in cyc}
    cw=read_json(attribution_path) if attribution_path else {}
    cw_map={str(x.get("tx_hash",x.get("hash")) or "").lower():x for x in cw.get("transactions",cw.get("incumbents",[]))} if isinstance(cw,dict) else {}
    # Build chronological pool swaps and liquidity / protocol trigger indexes.
    swaps_by_pool=defaultdict(list); pool_birth={}; oracle_by_block=defaultdict(list); liquidity_by_pool=defaultdict(list); rows=[]
    for h,ls in logs_by_tx.items():
        m=txmeta.get(h,{})
        for l in ls:
            ts=l.get("topics") or []; t0=str(ts[0]).lower() if ts else ""; block=int(l.get("blockNumber","0x0"),16); idx=int(l.get("logIndex","0x0"),16)
            if t0 in attr.SWAP_TOPICS:
                pool=(str(ts[1]).lower() if t0==attr.TOPIC_V4_SWAP.lower() and len(ts)>1 else str(l.get("address") or "").lower())
                swaps_by_pool[pool].append((block,idx,h,l,int(m.get("transactionIndex") or l.get("transactionIndex") or 0)))
            if t0==INIT and len(ts)>1: pool_birth[str(ts[1]).lower()]={"block":block,"tx_hash":h,"log_index":idx}
            elif t0==PAIR:
                data=str(l.get("data") or "0x").removeprefix("0x")
                if len(data)>=64: pool_birth["0x"+data[:64][-40:].lower()]={"block":block,"tx_hash":h,"log_index":idx}
            elif t0==POOL_CREATED:
                data=str(l.get("data") or "0x").removeprefix("0x")
                if len(data)>=128: pool_birth["0x"+data[-40:].lower()]={"block":block,"tx_hash":h,"log_index":idx}
            if t0==ORACLE: oracle_by_block[block].append((idx,h))
            tx_index=int(m.get("transactionIndex") or l.get("transactionIndex") or 0)
            if t0==MINT and len(ts)>3:
                pool=str(l.get("address") or "").lower(); owner="0x"+str(ts[1])[-40:].lower()
                liquidity_by_pool[pool].append((block,tx_index,idx,"add",owner,h))
            elif t0==BURN and len(ts)>1:
                pool=str(l.get("address") or "").lower(); owner="0x"+str(ts[1])[-40:].lower()
                liquidity_by_pool[pool].append((block,tx_index,idx,"remove",owner,h))
            elif t0==MODIFY and len(ts)>2:
                pool=str(ts[1]).lower(); data=str(l.get("data") or "0x0").removeprefix("0x")
                raw=int(data[128:192],16)&((1<<256)-1) if len(data)>=192 else 0
                delta=raw-(1<<256) if raw&(1<<255) else raw
                owner="0x"+str(ts[2])[-40:].lower()
                if delta: liquidity_by_pool[pool].append((block,tx_index,idx,"add" if delta>0 else "remove",owner,h))
    for seq in swaps_by_pool.values(): seq.sort(key=lambda x:(x[0],x[4],x[1]))
    for seq in liquidity_by_pool.values(): seq.sort()
    for h,m in txmeta.items():
        try:
            if h in malformed_logs: raise ValueError("malformed receipt log")
            if m.get("error") or (h not in logs_by_tx and not m.get("transfers")): continue
            ls=logs_by_tx[h]; block=int(m.get("blockNumber") or 0); txfrom=str(m.get("from") or "").lower(); txto=str(m.get("to") or "").lower()
            actors={x for x in (txfrom,txto) if x}
            cw_entry=cw_map.get(h,{}) if isinstance(cw_map,dict) else {}
            validation=(cw_entry.get("validation") or {}) if isinstance(cw_entry,dict) else {}
            for rec in validation.get("profit_recipients",[]) if isinstance(validation,dict) and validation.get("status")=="CONFIRMED_SINK" else []:
                if isinstance(rec,dict) and rec.get("addr"): actors.add(str(rec["addr"]).lower())
            transfers=[]
            for transfer in m.get("transfers") or []:
                if isinstance(transfer,dict): transfers.append(transfer)
            for l in ls:
                ts=l.get("topics") or []
                if len(ts)==3 and str(ts[0]).lower()==TRANSFER and not m.get("transfers"):
                    try: amount=int(l.get("data") or "0x0",16)
                    except ValueError: continue
                    transfers.append({"address":str(l.get("address") or "").lower(),"from":"0x"+str(ts[1])[-40:].lower(),"to":"0x"+str(ts[2])[-40:].lower(),"value":amount})
                elif len(ts)>=2 and str(ts[0]).lower() in (WETH_DEPOSIT,WETH_WITHDRAW):
                    if str(ts[0]).lower()==WETH_DEPOSIT and int(m.get("value") or 0)>0:
                        continue  # tx.value already accounts for the wrapped native outflow.
                    try: amount=int(l.get("data") or "0x0",16)
                    except ValueError: continue
                    account="0x"+str(ts[1])[-40:].lower()
                    transfers.append({"address":attr.NATIVE_ETH,"from":account if str(ts[0]).lower()==WETH_DEPOSIT else "0x"+"0"*40,"to":"0x"+"0"*40 if str(ts[0]).lower()==WETH_DEPOSIT else account,"value":amount})
            net_by_token=defaultdict(int,attr.receipt_net_by_token(transfers,actors))
            # Native value is an explicit sender outflow / recipient inflow; gas uses receipt gas fields.
            value=int(m.get("value") or 0)
            net_by_token[attr.NATIVE_ETH]-=value
            if txto: net_by_token[attr.NATIVE_ETH]+=value
            gas=int(m.get("gasUsed") or 0)*int(m.get("effectiveGasPrice") or 0)
            net_by_token[attr.NATIVE_ETH]-=gas
            all_dec=dict(dec); all_dec[attr.NATIVE_ETH]=18
            all_prices=dict(prices)
            if eth_usd and eth_usd>0: all_prices[attr.NATIVE_ETH]=eth_usd
            usd,token_usd=attr.net_usd_by_token(dict(net_by_token),all_dec,all_prices)
            if usd is None:
                rows.append({"tx_hash":h,"block":block,"category":"UNPRICED","net_usd":None,"token_net_usd":token_usd,"evidence_grade":"UNPRICED"}); continue
            if usd<=0:
                rows.append({"tx_hash":h,"block":block,"category":"NOT_PROFITABLE","net_usd":round(usd,8),"token_net_usd":token_usd,"beneficiary":txfrom or txto or "UNKNOWN","primary_pool":None,"evidence_grade":"REALIZED_ONCHAIN"}); continue
            evidence={"beneficiaries":sorted(actors),"token_net_usd":token_usd,"gas_wei":str(gas),"gas_usd":(gas/1e18*eth_usd if eth_usd else None),"gas_basis":"gasUsed*effectiveGasPrice; l1Fee excluded"}
            cat=None
            if h in cyc_by_hash: cat="CYCLIC"; evidence["attribution_cycle_token"]=cyc_by_hash[h].cycle_token
            elif any((l.get("topics") or [""])[0].lower() in LIQUIDATION for l in ls): cat="LIQUIDATION"
            elif any((l.get("topics") or [""])[0].lower() in UNVERIFIED_LIQUIDATION for l in ls): cat="UNVERIFIED_LIQUIDATION"
            elif txto and txto in (aggregate_routes or set()): cat="AGG_SETTLE"
            else:
                tx_swaps=[(int(l.get("logIndex","0x0"),16),l) for l in ls if (l.get("topics") or [""])[0].lower() in attr.SWAP_TOPICS]
                pools=[(str((l.get("topics") or [None,None])[1]).lower() if (l.get("topics") or [""])[0].lower()==attr.TOPIC_V4_SWAP.lower() else str(l.get("address") or "").lower()) for _,l in tx_swaps]
                for l in ls:
                    ts=l.get("topics") or []; t0=str(ts[0]).lower() if ts else ""
                    if t0==MODIFY and len(ts)>1: pools.append(str(ts[1]).lower())
                    elif t0 in (MINT,BURN): pools.append(str(l.get("address") or "").lower())
                pools=list(dict.fromkeys(pools))
                triggered=None
                for p in pools:
                    same=[]
                    for item in swaps_by_pool[p]:
                        if item[0]==block and (not same or same[-1][2]!=item[2]): same.append(item)
                    own=next((x for x in same if x[2]==h),None)
                    if own:
                        own_leg=attr.parse_swap_leg(own[3],pool_meta_map=poolmeta)
                        own_dir=(own_leg or {}).get("token_in"),(own_leg or {}).get("token_out")
                        for j,victim in enumerate(same):
                            if victim[2]==h: continue
                            vleg=attr.parse_swap_leg(victim[3],pool_meta_map=poolmeta)
                            if not own_leg or not vleg: continue
                            for before in same[:j]:
                                for after in same[j+1:]:
                                    if before[2]==h and (txmeta.get(after[2],{}).get("from") or "").lower()==txfrom:
                                        a=own_leg; z=attr.parse_swap_leg(after[3],pool_meta_map=poolmeta)
                                        if z and a["token_in"]==vleg["token_in"] and a["token_out"]==vleg["token_out"] and a["token_in"]==z["token_out"] and a["token_out"]==z["token_in"]:
                                            cat="SANDWICH"; triggered={"pool":p,"victim_tx":victim[2],"counterpart_tx":after[2],"front_tx":h,"direction":own_dir}; break
                                    if after[2]==h and (txmeta.get(before[2],{}).get("from") or "").lower()==txfrom:
                                        a=attr.parse_swap_leg(before[3],pool_meta_map=poolmeta); z=own_leg
                                        if a and a["token_in"]==vleg["token_in"] and a["token_out"]==vleg["token_out"] and a["token_in"]==z["token_out"] and a["token_out"]==z["token_in"]:
                                            cat="SANDWICH"; triggered={"pool":p,"victim_tx":victim[2],"counterpart_tx":before[2],"back_tx":h,"direction":own_dir}; break
                                if triggered: break
                            if triggered: break
                    if triggered: break
                    # JIT sequence may span three transactions in one block; event owner is the
                    # V3 indexed owner or the V4 indexed sender, using the declared event layout.
                    pool_events=[x for x in liquidity_by_pool.get(p,[]) if x[0]==block]
                    own_key=(block,int(m.get("transactionIndex") or 0),10**18)
                    for add in pool_events:
                        if add[3]!="add" or add[5]==h: continue
                        for swap_item in swaps_by_pool.get(p,[]):
                            swap_key=(swap_item[0],swap_item[4],swap_item[1])
                            if swap_item[0]!=block or swap_item[2]==h or not (add[:3]<swap_key): continue
                            for remove in pool_events:
                                if remove[3]=="remove" and remove[4]==add[4] and remove[5]==h and swap_key<remove[:3]:
                                    cat="JIT"; triggered={"pool":p,"owner":add[4],"add_tx":add[5],"swap_tx":swap_item[2],"remove_tx":remove[5],"block":block,
                                        "liquidity_log_indexes":[add[2],remove[2]],"swap_log_index":swap_item[2]}; break
                            if triggered: break
                        if triggered: break
                    if triggered is None and pool_events and own:
                        # Retain same-receipt form, including a liquidity sequence surrounding this tx swap.
                        sidx=(block,int(m.get("transactionIndex") or 0),own[1])
                        if any(a[3]=="add" and a[:3]<sidx and any(r[3]=="remove" and r[4]==a[4] and r[:3]>sidx for r in pool_events) for a in pool_events):
                            cat="JIT"; triggered={"pool":p,"liquidity_events":pool_events}
                    if triggered: break
                    if own:
                        prior=next((x for x in reversed(same) if x[1]<own[1] and x[2]!=h),None)
                        if prior:
                            leg=attr.parse_swap_leg(prior[3],pool_meta_map=poolmeta)
                            tok=(leg or {}).get("token_in"); usd_notional=None
                            if leg and tok in dec and tok in prices: usd_notional=leg["amount_in"]/(10**dec[tok])*prices[tok]
                            if usd_notional is not None and usd_notional>=big_swap_usd:
                                cat="BACKRUN"; triggered={"pool":p,"prior_tx":prior[2],"prior_swap_usd":usd_notional,"threshold_usd":big_swap_usd}; break
                if triggered is None:
                    birth=next(((p,b) for p,b in pool_birth.items() if p in pools and 0<=block-b["block"]<=new_pool_blocks),None)
                    if birth: cat="NEW_POOL"; triggered={"pool":birth[0],"pool_created_block":birth[1]["block"],"trigger_tx":birth[1]["tx_hash"],"trigger_block":birth[1]["block"],"trigger_log_index":birth[1]["log_index"]}
                if triggered is None and tx_swaps and any(idx < int(tx_swaps[0][0]) for idx,oracle_tx in oracle_by_block.get(block,[]) if oracle_tx!=h):
                    oi,oh=next((idx,oracle_tx) for idx,oracle_tx in oracle_by_block.get(block,[]) if oracle_tx!=h and idx<int(tx_swaps[0][0]))
                    cat="ORACLE_BACKRUN"; triggered={"oracle_update_tx":oh,"trigger_tx":oh,"trigger_block":block,"trigger_log_index":oi,"oracle_update_block":block}
                if triggered is not None: evidence["trigger"]=triggered
                if cat is None: cat="UNKNOWN"
                evidence["decision_rule"]={"CYCLIC":"Attribution decoder finds a closed, continuous profitable swap cycle.","LIQUIDATION":"Receipt contains a repository-verified liquidation event topic.","UNVERIFIED_LIQUIDATION":"Receipt contains a liquidation-like topic without repository ABI confirmation.","AGG_SETTLE":"tx.to is in the supplied route-address set.","SANDWICH":"Same beneficiary has opposite-direction same-pool swaps on both sides of a same-block intervening swap.","JIT":"Same receipt adds and removes same-pool liquidity around the swap; owner equality required.","BACKRUN":f"Profitable swap follows a same-block same-pool swap with known input value at least ${big_swap_usd}.","NEW_POOL":f"Pool initialization/creation is within {new_pool_blocks} blocks.","ORACLE_BACKRUN":"An AnswerUpdated event precedes the transaction swap in the same block.","UNKNOWN":"No higher-priority rule matched."}.get(cat,"Unpriced net receipt flow.")
            trigger=evidence.get("trigger")
            if trigger:
                trigger_block=trigger.get("trigger_block",trigger.get("pool_created_block",block))
                for key in ("prior_tx","victim_tx","counterpart_tx"):
                    th=trigger.get(key)
                    if th in txmeta:
                        trigger_block=int(txmeta[th].get("blockNumber") or block); break
                trigger["block_delta"]=block-trigger_block
            row={"tx_hash":h,"block":block,"transaction_index":m.get("transactionIndex"),"category":cat,"net_usd":round(usd,8),"primary_pool":(pools[0] if 'pools' in locals() and pools else None),"beneficiary":txfrom or txto or "UNKNOWN","evidence_grade":"REALIZED_ONCHAIN","evidence":evidence}
            # Avoid local-variable leakage between iterations.
            rows.append(row)
            if 'pools' in locals(): del pools
            if 'cat' in locals(): del cat
        except Exception as exc:
            rows.append({"tx_hash":h,"block":int(m.get("blockNumber") or 0),"category":"CLASSIFICATION_ERROR","net_usd":None,"error_type":type(exc).__name__,"error":str(exc),"evidence_grade":"ERROR"})
    # Summaries, contiguous clusters separated by at most three blocks.
    cats=defaultdict(list)
    for r in rows:
        if r["category"] not in ("UNPRICED","CLASSIFICATION_ERROR"): cats[r["category"]].append(r)
    summaries={}
    for name,items in cats.items():
        amounts=[r["net_usd"] for r in items if r["net_usd"] is not None]; owners=defaultdict(float)
        for r in items: owners[r["beneficiary"]]+=r["net_usd"] or 0
        top=sorted(owners.values(),reverse=True); sorted_items=sorted(items,key=lambda r:(r["primary_pool"] or "",r["block"]))
        clusters=[]; cur=[]
        for r in sorted_items:
            if cur and (r["primary_pool"]!=cur[-1]["primary_pool"] or r["block"]-cur[-1]["block"]>3): clusters.append(cur); cur=[]
            cur.append(r)
        if cur: clusters.append(cur)
        largest=sorted(clusters,key=lambda c:sum(x["net_usd"] or 0 for x in c),reverse=True)
        total=sum(amounts); drop=sum(sum(x["net_usd"] or 0 for x in c) for c in largest[:5])
        summaries[name]={"count":len(items),"realized_net_usd":round(total,8),"usd_per_hour_lower_bound":None,"top1_concentration":top[0]/total if total else None,"top3_concentration":sum(top[:3])/total if total else None,"drop_top5_clusters_usd":round(total-drop,8),"cluster_count":len(clusters),"position_distribution":{"same_block":sum(r.get("evidence",{}).get("trigger",{}).get("block_delta")==0 for r in items),"next_block":sum(r.get("evidence",{}).get("trigger",{}).get("block_delta")==1 for r in items),"multiple_blocks":sum(r.get("evidence",{}).get("trigger",{}).get("block_delta",0)>1 for r in items)},"evidence_grade":"REALIZED_ONCHAIN"}
    priced=[r for r in rows if r["category"]!="UNPRICED"]
    hashes=[r["tx_hash"] for r in rows if r["category"]=="UNKNOWN"]
    rnd=random.Random(seed); amount_top=sorted((r for r in rows if r["category"]=="UNKNOWN"),key=lambda r:r["net_usd"] or 0,reverse=True)[:30]; random_extra=[h for h in rnd.sample(hashes,min(30,len(hashes))) if h not in {r["tx_hash"] for r in amount_top}]
    start=min((int(x.get("blockNumber") or 0) for x in txmeta.values()),default=0); end=max((int(x.get("blockNumber") or 0) for x in txmeta.values()),default=0)
    block_times={}
    for group in logs_by_tx.values():
        for log in group:
            raw_bn=log.get("blockNumber") or 0; bn=int(raw_bn,16) if isinstance(raw_bn,str) and raw_bn.startswith("0x") else int(raw_bn); raw_ts=log.get("blockTimestamp")
            if raw_ts is not None:
                try: block_times[bn]=int(raw_ts,16) if isinstance(raw_ts,str) and raw_ts.startswith("0x") else int(raw_ts)
                except (TypeError,ValueError): pass
    for meta in txmeta.values():
        bn=int(meta.get("blockNumber") or 0); raw_ts=meta.get("blockTimestamp",meta.get("timestamp"))
        if raw_ts is not None:
            try: block_times[bn]=int(raw_ts,16) if isinstance(raw_ts,str) and raw_ts.startswith("0x") else int(raw_ts)
            except (TypeError,ValueError): pass
    first_ts,last_ts=block_times.get(start),block_times.get(end)
    window_seconds=last_ts-first_ts if first_ts is not None and last_ts is not None and last_ts>first_ts else None
    for summary in summaries.values(): summary["usd_per_hour_lower_bound"]=round(summary["realized_net_usd"]*3600/window_seconds,8) if window_seconds else None
    def amount(row):
        if not isinstance(row,dict): return None
        v=row.get("gross_profit_usd")
        if v is None: v=(row.get("gross_profit_info") or {}).get("usd")
        try: return float(v) if v is not None else None
        except (TypeError,ValueError): return None
    common=set(cw_map)&set(cyc_by_hash)
    diffs=[]
    for h in common:
        a=amount(cw_map[h]); b=cyc_by_hash[h].gross_profit_usd
        if a is not None and b is not None: diffs.append(b-a)
    reconcile={"cw_count":len(cw_map),"local_cyclic_count":len(cyc_by_hash),"intersection_count":len(common),"cw_only":sorted(set(cw_map)-set(cyc_by_hash)),"local_only":sorted(set(cyc_by_hash)-set(cw_map)),"amount_difference_usd":round(sum(diffs),8) if diffs else None,"amount_comparable_count":len(diffs)}
    return {"window":{"from_block":start,"to_block":end,"window_seconds":window_seconds,"timestamp_source":"shard blockTimestamp, then txmeta blockTimestamp/timestamp"},"summary":summaries,"classification_errors":{"count":sum(r["category"]=="CLASSIFICATION_ERROR" for r in rows)},"not_profitable":{"count":sum(r["category"]=="NOT_PROFITABLE" for r in rows)},"unpriced":{"count":sum(r["category"]=="UNPRICED" for r in rows),"rows":[r for r in rows if r["category"]=="UNPRICED"]},"unverified_liquidation_count":sum(r["category"]=="UNVERIFIED_LIQUIDATION" for r in rows),"unknown_sample":{"top_amount":amount_top,"random_seed":seed,"random_tx_hashes":random_extra},"transactions":rows,"cw_reconciliation":reconcile,"limitations":["Pure native ETH internal transfers without logs are not observable.","Strategy inference fields are heuristic where protocol-specific decoding is unavailable."]}

def render_md(data):
    out=["# Profit census","",f"Window: {data['window']}","","| 分类 | 笔数 | 已实现净额 USD | USD/h 下界 | 去前5簇 USD |", "|---|---:|---:|---:|---:|"]
    for k,v in sorted(data["summary"].items()): out.append(f"| {k} | {v['count']} | {v['realized_net_usd']} | {v['usd_per_hour_lower_bound']} | {v['drop_top5_clusters_usd']} |")
    out += ["",f"UNPRICED: {data['unpriced']['count']}","",*('- '+x for x in data["limitations"]),""]
    return "\n".join(out)

def trace_sample(rpc: Any, tx_hashes: list[str], limit: int=10) -> dict:
    results=[]
    for h in tx_hashes[:limit]:
        try: results.append({"tx_hash":h,"status":"OK","trace":rpc.call("debug_traceTransaction",[h,{"tracer":"callTracer"}]).get("result")})
        except Exception as e:
            if "method not found" in str(e).lower() or "not available" in str(e).lower() or "debug" in str(e).lower(): return {"status":"DEBUG_UNAVAILABLE","results":results,"error":str(e)}
            results.append({"tx_hash":h,"status":"ERROR","error":str(e)})
    return {"status":"OK","results":results}

def parse_args(argv=None):
    p=argparse.ArgumentParser(); sub=p.add_subparsers(dest="command",required=True); c=sub.add_parser("classify")
    for n in ("shards-dir","txmeta","out"): c.add_argument("--"+n,required=True,type=Path)
    c.add_argument("--decimals",type=Path); c.add_argument("--prices",type=Path); c.add_argument("--eth-usd",type=float); c.add_argument("--attribution",type=Path); c.add_argument("--topic-census",type=Path); c.add_argument("--registry",type=Path); c.add_argument("--routes",type=Path,help="JSON array or {routes:[addresses]}"); c.add_argument("--big-swap-usd",type=float,default=10000); c.add_argument("--new-pool-blocks",type=int,default=100); c.add_argument("--seed",type=int,default=5091)
    t=sub.add_parser("trace-sample"); t.add_argument("--rpc",required=True); t.add_argument("--tx-list",type=Path,required=True); t.add_argument("--out",type=Path,required=True); t.add_argument("--limit",type=int,default=10); t.add_argument("--max-rps",type=float,default=2); t.add_argument("--health-url")
    return p.parse_args(argv)

def main(argv=None):
    a=parse_args(argv)
    if a.command=="trace-sample":
        if a.max_rps <= 0 or a.max_rps > SharedP5RateLimiter.GLOBAL_MAX_RPS:
            raise ValueError(f"--max-rps must be in (0,{SharedP5RateLimiter.GLOBAL_MAX_RPS:g}]")
        hashes=[x.strip() for x in a.tx_list.read_text().splitlines() if x.strip()]; result=trace_sample(ReadOnlyRpc(a.rpc,a.max_rps,a.health_url),hashes,a.limit); a.out.write_text(json.dumps(result,indent=2)+"\n"); print(result["status"]); return 0
    routes=set()
    if a.routes:
        rd=read_json(a.routes); routes={str(x).lower() for x in (rd.get("routes",[]) if isinstance(rd,dict) else rd)}
    d=classify(a.shards_dir,a.txmeta,a.decimals,a.prices,a.eth_usd,a.attribution,a.topic_census,a.big_swap_usd,a.new_pool_blocks,aggregate_routes=routes,registry_path=a.registry,seed=a.seed); a.out.write_text(json.dumps(d,indent=2)+"\n"); a.out.with_suffix(".md").write_text(render_md(d)); return 0
if __name__=="__main__": sys.exit(main())
