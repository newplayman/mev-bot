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

def _signed_topic_int(value: str, bits: int) -> int:
    raw=int(str(value),16) if str(value).startswith("0x") else int(str(value),16)
    raw &= (1<<bits)-1
    return raw-(1<<bits) if raw&(1<<(bits-1)) else raw

def _liquidity_position(log: dict, t0: str, topics: list[str]) -> tuple | None:
    if t0 in (MINT,BURN) and len(topics)>3:
        return (_signed_topic_int(topics[2],24),_signed_topic_int(topics[3],24),None)
    if t0==MODIFY and len(topics)>2:
        data=str(log.get("data") or "0x").removeprefix("0x")
        if len(data)<256: return None
        lower=_signed_topic_int(data[:64],24); upper=_signed_topic_int(data[64:128],24)
        return (lower,upper,"0x"+data[192:256].lower())
    return None

def cw_confirmed_amount(entry):
    if not isinstance(entry,dict): return None
    value=entry.get("gross_profit_usd")
    if value is None: value=(entry.get("gross_profit_info") or {}).get("usd")
    if value is None: value=(entry.get("validation") or {}).get("confirmed_usd")
    return value

def qb1_position_statistics(attribution: dict, txmeta: dict, observed_max_index: dict) -> dict:
    """Compare confirmed cw-matched incumbents at lag 1 with lag >=2.

    Nitro transaction index 0 is the system transaction. User index 1 is ordinal 0.
    Block user-tx counts use max observed index (a lower bound), excluding index 0.
    """
    incumbents={str(x.get("tx_hash") or x.get("hash") or "").lower():x
                for x in attribution.get("incumbents",[]) if isinstance(x,dict)}
    selected={1:[], "ge2":[]}; seen=set()
    for ep in attribution.get("episodes",[]):
        if not isinstance(ep,dict) or not ep.get("taken_by_incumbent"):
            continue
        lag=ep.get("lag_blocks")
        status=str(ep.get("incumbent_validation") or "").upper()
        if status not in ("CONFIRMED","CONFIRMED_SINK") or not isinstance(lag,int) or lag<1:
            continue
        h=str(ep.get("incumbent_tx_hash") or "").lower()
        if not h or h in seen: continue
        meta=txmeta.get(h)
        if not isinstance(meta,dict): continue
        idx=meta.get("transactionIndex")
        block=ep.get("incumbent_block",meta.get("blockNumber"))
        try: idx=attr.parse_int_value(idx); block=attr.parse_int_value(block)
        except (TypeError,ValueError): continue
        rec=incumbents.get(h,{})
        validation=rec.get("validation") if isinstance(rec.get("validation"),dict) else {}
        recipients=validation.get("profit_recipients") or []
        sink=None
        if status=="CONFIRMED_SINK":
            candidates=[(float(x.get("amount") or 0),str(x.get("addr") or "").lower())
                        for x in recipients if isinstance(x,dict) and x.get("addr")]
            if candidates: sink=max(candidates)[1]
        selected[1 if lag==1 else "ge2"].append({"tx_hash":h,"block":block,"index":idx,
            "from":str(meta.get("from") or ep.get("incumbent_from") or "UNKNOWN").lower(),"sink":sink})
        seen.add(h)

    def describe(rows):
        users=[]; idxdist=defaultdict(int); senders=defaultdict(int); sinks=defaultdict(int); block_counts={}; zero=0
        for r in rows:
            if r["index"]==0:
                zero+=1
                continue
            users.append(r); idxdist[r["index"]]+=1; senders[r["from"]]+=1
            if r["sink"]: sinks[r["sink"]]+=1
            mx=observed_max_index.get(r["block"],observed_max_index.get(str(r["block"]),r["index"]))
            try: block_counts[r["block"]]=max(0,attr.parse_int_value(mx))
            except (TypeError,ValueError): block_counts[r["block"]]=r["index"]
        first_quarter=sum((r["index"]-1)/max(1,block_counts.get(r["block"],r["index"])) < 0.25 for r in users)
        def concentration(counts):
            vals=sorted(counts.values(),reverse=True); total=sum(vals)
            return {"entities":len(vals),"top1_share":vals[0]/total if total else None,
                    "top3_share":sum(vals[:3])/total if total else None,"top1_count":vals[0] if vals else 0,
                    "top3_count":sum(vals[:3])}
        bc=sorted(block_counts.values()); block_distribution=defaultdict(int)
        for n in bc: block_distribution[n]+=1
        median=(bc[(len(bc)-1)//2] if len(bc)%2 else (bc[len(bc)//2-1]+bc[len(bc)//2])/2) if bc else None
        return {"matched_confirmed_txs":len(rows),"user_txs_excluding_index0":len(users),
            "index0_system_txs_excluded":zero,
            "first_quarter":{"count":first_quarter,"share":first_quarter/len(users) if users else None,
                "definition":"(transactionIndex-1)/observed_user_tx_count < 0.25; observed count is a lower bound"},
            "absolute_transaction_index_counts":{str(k):idxdist[k] for k in sorted(idxdist)},
            "index1_first_user_tx_share":idxdist[1]/len(users) if users else None,
            "observed_user_tx_count_per_matched_block":{"block_count":len(bc),"min":min(bc) if bc else None,
                "median":median,"max":max(bc) if bc else None,
                "count_by_user_tx_count":{str(k):block_distribution[k] for k in sorted(block_distribution)},
                "definition":"max observed transactionIndex; index 0 excluded; lower bound from available shard/txmeta rows"},
            "concentration_by_tx_from":concentration(senders),
            "concentration_by_sink_entity":concentration(sinks)}
    return {"method":"report-side over cw attribution episodes: matched lag_blocks==1 vs lag_blocks>=2; statuses CONFIRMED/CONFIRMED_SINK",
        "index_convention":"Nitro index 0 is the system transaction and excluded from user-position denominator; index 1 is first user transaction",
        "block_tx_count_convention":"max transactionIndex + 1 observed, then subtract system index 0; this is a lower bound, not necessarily the full block count",
        "lag_1":describe(selected[1]),"lag_ge_2":describe(selected["ge2"])}

def position_distribution(name: str, items: list[dict]) -> dict | str:
    """Position counts: cyclic episode lag, or trigger-to-profit block difference."""
    if name not in ("CYCLIC","CYCLIC_UNCONFIRMED","BACKRUN","SANDWICH","ORACLE_BACKRUN"):
        return "NOT_APPLICABLE"
    positions=[]
    for row in items:
        evidence=row.get("evidence",{})
        if name in ("CYCLIC","CYCLIC_UNCONFIRMED"):
            lag=evidence.get("attribution_lag_blocks")
            if isinstance(lag,int) and lag>=1: positions.append(lag)
        else:
            delta=(evidence.get("trigger") or {}).get("block_delta")
            if isinstance(delta,int) and delta>=0: positions.append(delta)
    return {"same_block":sum(n==0 for n in positions),"next_block":sum(n==1 for n in positions),"multiple_blocks":sum(n>=2 for n in positions)}

def native_cycle_closure(logs: list[dict], poolmeta: dict, decimals: dict, prices: dict,
                         gas_wei: int=0, eth_usd: float|None=None) -> dict:
    """Infer swapper-side same-tx closure from pool deltas; never identifies a beneficiary."""
    deltas=defaultdict(int); gross=defaultdict(int); pools=[]
    for log in logs:
        topics=log.get("topics") or []; t0=str(topics[0]).lower() if topics else ""
        if t0 not in attr.SWAP_TOPICS: continue
        pool=(str(topics[1]).lower() if t0==attr.TOPIC_V4_SWAP.lower() and len(topics)>1 else str(log.get("address") or "").lower())
        meta=poolmeta.get(pool)
        if not meta:
            pools.append(pool); continue
        leg=attr.parse_swap_leg(log,pool_meta_map=poolmeta)
        if not leg: continue
        # parse_swap_leg returns normalized positive in/out amounts; convert to swapper signed flows.
        token_in=attr.NATIVE_ETH if leg["token_in"]=="0x"+"0"*40 else leg["token_in"]
        token_out=attr.NATIVE_ETH if leg["token_out"]=="0x"+"0"*40 else leg["token_out"]
        deltas[token_in]-=int(leg["amount_in"]); deltas[token_out]+=int(leg["amount_out"])
        gross[token_in]+=int(leg["amount_in"]); gross[token_out]+=int(leg["amount_out"])
    vector={k:int(v) for k,v in deltas.items()}
    if pools:
        return {"status":"UNRESOLVED_POOL","deltas_raw":vector,"unresolved_pools":sorted(set(pools)),"profit_token":None,"profit_raw":None,"profit_usd":None}
    tol=attr.MAGNITUDE_REL_TOL
    positive=[]
    for token,amount in vector.items():
        if amount>0: positive.append((token,amount))
    candidates=[]
    for token,amount in positive:
        if all(other==token or abs(value)<=max(1,int(gross[other]*tol)) for other,value in vector.items()):
            candidates.append((token,amount))
    if len(candidates)!=1:
        residual={k:v for k,v in vector.items() if abs(v)>max(1,int(gross[k]*tol))}
        return {"status":"NOT_CLOSED","deltas_raw":vector,"unclosed_deltas_raw":residual,"profit_token":None,"profit_raw":None,"profit_usd":None}
    token,amount=candidates[0]; price=eth_usd if token==attr.NATIVE_ETH else prices.get(token)
    scale=18 if token==attr.NATIVE_ETH else decimals.get(token)
    profit=(amount/(10**scale)*price-gas_wei/1e18*(eth_usd or 0)) if scale is not None and price is not None else None
    return {"status":"CLOSED_CYCLE","deltas_raw":vector,"unclosed_deltas_raw":{},"profit_token":token,"profit_raw":amount,"profit_usd":profit}

def classify(shards_dir: Path, txmeta_path: Path, decimals_path: Path|None=None, prices_path: Path|None=None,
             eth_usd: float|None=None, attribution_path: Path|None=None, topic_path: Path|None=None,
             big_swap_usd: float=10000, new_pool_blocks: int=100, aggregate_routes: set[str]|None=None,
             registry_path: Path|None=None,
             seed: int=5091, extra_logs_path: Path|None=None,
             implausible_floor_usd: float=1000, implausible_input_fraction: float=0.50) -> dict:
    txmeta={x.get("hash","").lower():x for x in load_rows(txmeta_path)}
    sample_fracs={float(x["sample_frac"]) for x in txmeta.values() if x.get("sample_frac") is not None}
    sample_frac=next(iter(sample_fracs)) if len(sample_fracs)==1 else None
    logs_by_tx=defaultdict(list)
    for l in iter_logs_from_shards(shards_dir):
        h=(l.get("transactionHash") or "").lower()
        if h: logs_by_tx[h].append(l)
    if extra_logs_path:
        op=gzip.open if str(extra_logs_path).endswith(".gz") else open
        with op(extra_logs_path,"rt",encoding="utf8") as f:
            for line in f:
                if line.strip():
                    l=json.loads(line); h=str(l.get("transactionHash") or "").lower()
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
                    attr.parse_int_value(value)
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
    cyc=[]
    for h,group in logs_by_tx.items():
        try: cyc.extend(attr.extract_incumbent_arbitrages(group,poolmeta,dec,prices))
        except Exception: malformed_logs.add(h)
    cyc_by_hash={x.tx_hash:x for x in cyc}
    cw=read_json(attribution_path) if attribution_path else {}
    cw_map={str(x.get("tx_hash",x.get("hash")) or "").lower():x for x in cw.get("transactions",cw.get("incumbents",[]))} if isinstance(cw,dict) else {}
    cyclic_lag={}
    for ep in cw.get("episodes",[]) if isinstance(cw,dict) else []:
        if isinstance(ep,dict) and ep.get("taken_by_incumbent"):
            h=str(ep.get("incumbent_tx_hash") or "").lower()
            lag=ep.get("lag_blocks")
            if h and isinstance(lag,int) and lag>=1:
                cyclic_lag[h]=lag
    # Build chronological pool swaps and liquidity / protocol trigger indexes.
    swaps_by_pool=defaultdict(list); pool_birth={}; oracle_by_block=defaultdict(list); liquidity_by_pool=defaultdict(list); rows=[]; data_missing_hashes=set()
    for h,ls in logs_by_tx.items():
        m=txmeta.get(h,{})
        try:
            for l in ls:
                ts=l.get("topics") or []; t0=str(ts[0]).lower() if ts else ""
                block=attr.parse_int_value(l.get("blockNumber")); idx=attr.parse_int_value(l.get("logIndex"))
                tx_index=attr.parse_int_value(m.get("transactionIndex") or l.get("transactionIndex"))
                if t0 in attr.SWAP_TOPICS:
                    pool=(str(ts[1]).lower() if t0==attr.TOPIC_V4_SWAP.lower() and len(ts)>1 else str(l.get("address") or "").lower())
                    swaps_by_pool[pool].append((block,idx,h,l,tx_index))
                if t0==INIT and len(ts)>1: pool_birth[str(ts[1]).lower()]={"block":block,"tx_hash":h,"log_index":idx}
                elif t0==PAIR:
                    data=str(l.get("data") or "0x").removeprefix("0x")
                    if len(data)>=64: pool_birth["0x"+data[:64][-40:].lower()]={"block":block,"tx_hash":h,"log_index":idx}
                elif t0==POOL_CREATED:
                    data=str(l.get("data") or "0x").removeprefix("0x")
                    if len(data)>=128: pool_birth["0x"+data[-40:].lower()]={"block":block,"tx_hash":h,"log_index":idx}
                if t0==ORACLE: oracle_by_block[block].append((idx,h))
                if t0==MINT and len(ts)>3:
                    pool=str(l.get("address") or "").lower(); owner="0x"+str(ts[1])[-40:].lower()
                    liquidity_by_pool[pool].append((block,tx_index,idx,"add",owner,h,"V3_OWNER",_liquidity_position(l,t0,ts)))
                elif t0==BURN and len(ts)>1:
                    pool=str(l.get("address") or "").lower(); owner="0x"+str(ts[1])[-40:].lower()
                    liquidity_by_pool[pool].append((block,tx_index,idx,"remove",owner,h,"V3_OWNER",_liquidity_position(l,t0,ts)))
                elif t0==MODIFY and len(ts)>2:
                    pool=str(ts[1]).lower(); data=str(l.get("data") or "0x0").removeprefix("0x")
                    raw=int(data[128:192],16)&((1<<256)-1) if len(data)>=192 else 0
                    delta=raw-(1<<256) if raw&(1<<255) else raw
                    owner="0x"+str(ts[2])[-40:].lower()
                    if delta: liquidity_by_pool[pool].append((block,tx_index,idx,"add" if delta>0 else "remove",owner,h,"V4_SENDER",_liquidity_position(l,t0,ts)))
        except Exception:
            malformed_logs.add(h)
    for seq in swaps_by_pool.values(): seq.sort(key=lambda x:(x[0],x[4],x[1]))
    for seq in liquidity_by_pool.values(): seq.sort()
    for h in dict.fromkeys([*txmeta, *logs_by_tx]):
        m=txmeta.get(h,{})
        try:
            if h in malformed_logs: raise ValueError("malformed receipt log")
            cw_entry=cw_map.get(h,{}) if isinstance(cw_map,dict) else {}
            validation=(cw_entry.get("validation") or {}) if isinstance(cw_entry,dict) else {}
            cw_status=validation.get("status") if isinstance(validation,dict) else None
            if not m:
                status=validation.get("status") if isinstance(validation,dict) else None
                if status in ("CONFIRMED","CONFIRMED_SINK"):
                    cw_amount=cw_confirmed_amount(cw_entry)
                    evidence={"cw_status":status,"amount_source":"cw confirmed amount"}
                    if h in cyclic_lag: evidence["attribution_lag_blocks"]=cyclic_lag[h]
                    rows.append({"tx_hash":h,"block":attr.parse_int_value((logs_by_tx[h] or [{}])[0].get("blockNumber")),"category":"CYCLIC","net_usd":cw_amount,"beneficiary":"UNKNOWN","evidence_grade":"CW_CONFIRMED","evidence":evidence})
                else:
                    rows.append({"tx_hash":h,"block":attr.parse_int_value((logs_by_tx[h] or [{}])[0].get("blockNumber")),"category":"DATA_UNAVAILABLE","net_usd":None,"beneficiary":"UNKNOWN","primary_pool":None,"evidence_grade":"INCOMPLETE_INPUT","reason":"missing txmeta"})
                continue
            if m.get("error") or (h not in logs_by_tx and not m.get("transfers") and cw_status not in ("CONFIRMED","CONFIRMED_SINK","UNWRAPPED_NATIVE","UNKNOWN_NATIVE")): continue
            ls=logs_by_tx[h]; block=attr.parse_int_value(m.get("blockNumber")); txfrom=str(m.get("from") or "").lower(); txto=str(m.get("to") or "").lower()
            actors={x for x in (txfrom,txto) if x}
            for rec in validation.get("profit_recipients",[]) if isinstance(validation,dict) and validation.get("status")=="CONFIRMED_SINK" else []:
                if isinstance(rec,dict) and rec.get("addr"): actors.add(str(rec["addr"]).lower())
            transfers=[]
            for transfer in m.get("transfers") or []:
                if isinstance(transfer,dict):
                    transfer = dict(transfer)
                    if str(transfer.get("address") or "").lower() == "native_eth":
                        transfer["address"] = attr.NATIVE_ETH
                    transfers.append(transfer)
            has_weth_native_transfer = any(
                isinstance(transfer, dict) and transfer.get("source_event") in ("WETH_DEPOSIT", "WETH_WITHDRAWAL")
                for transfer in (m.get("transfers") or [])
            )
            for l in ls:
                ts=l.get("topics") or []
                if len(ts)==3 and str(ts[0]).lower()==TRANSFER and not m.get("transfers"):
                    try: amount=int(l.get("data") or "0x0",16)
                    except ValueError: continue
                    transfers.append({"address":str(l.get("address") or "").lower(),"from":"0x"+str(ts[1])[-40:].lower(),"to":"0x"+str(ts[2])[-40:].lower(),"value":amount})
                elif len(ts)>=2 and str(ts[0]).lower() in (WETH_DEPOSIT,WETH_WITHDRAW) and not has_weth_native_transfer:
                    if str(ts[0]).lower()==WETH_DEPOSIT and attr.parse_int_value(m.get("value"))>0:
                        continue  # tx.value already accounts for the wrapped native outflow.
                    try: amount=int(l.get("data") or "0x0",16)
                    except ValueError: continue
                    account="0x"+str(ts[1])[-40:].lower()
                    transfers.append({"address":attr.NATIVE_ETH,"from":account if str(ts[0]).lower()==WETH_DEPOSIT else "0x"+"0"*40,"to":"0x"+"0"*40 if str(ts[0]).lower()==WETH_DEPOSIT else account,"value":amount})
            net_by_token=defaultdict(int,attr.receipt_net_by_token(transfers,actors))
            # Native value is an explicit sender outflow / recipient inflow; gas uses receipt gas fields.
            value=attr.parse_int_value(m.get("value"))
            net_by_token[attr.NATIVE_ETH]-=value
            if txto: net_by_token[attr.NATIVE_ETH]+=value
            gas=attr.parse_int_value(m.get("gasUsed"))*attr.parse_int_value(m.get("effectiveGasPrice"))
            net_by_token[attr.NATIVE_ETH]-=gas
            all_dec=dict(dec); all_dec[attr.NATIVE_ETH]=18
            all_prices=dict(prices)
            if eth_usd and eth_usd>0: all_prices[attr.NATIVE_ETH]=eth_usd
            usd,token_usd=attr.net_usd_by_token(dict(net_by_token),all_dec,all_prices)
            unpriced_tokens={t:str(v) for t,v in net_by_token.items()
                             if v and (all_dec.get(t) is None or all_prices.get(t) is None or all_prices.get(t,0)<=0)}
            priced_input_usd=0.0
            for token,raw in net_by_token.items():
                spend_raw=-(raw+gas) if token==attr.NATIVE_ETH else -raw
                d,p=all_dec.get(token),all_prices.get(token)
                if spend_raw>0 and d is not None and p is not None and p>0:
                    priced_input_usd += spend_raw/(10**d)*p
            cw_amount=cw_confirmed_amount(cw_entry)
            if unpriced_tokens:
                rows.append({"tx_hash":h,"block":block,"category":"UNPRICED","net_usd":None,
                    "token_net_usd":token_usd,"evidence_grade":"UNPRICED",
                    "evidence":{"unpriced_token_net_raw":unpriced_tokens,"token_net_raw":{t:str(v) for t,v in net_by_token.items() if v}}}); continue
            if cw_status in ("CONFIRMED","CONFIRMED_SINK"):
                if cw_amount is not None: usd=float(cw_amount)
            elif cw_status in ("UNWRAPPED_NATIVE","UNKNOWN_NATIVE"):
                cycle=native_cycle_closure(ls,poolmeta,dec,prices,gas,eth_usd)
                cat=cycle["status"]
                rows.append({"tx_hash":h,"block":block,"category":cat,"net_usd":round(cycle["profit_usd"],8) if cycle.get("profit_usd") is not None else None,
                    "token_net_usd":token_usd,"beneficiary":"UNKNOWN（无 trace）","primary_pool":None,"evidence_grade":"推算",
                    "evidence":{"cw_status":cw_status,"native_cycle_closure":cycle,"certainty":"推算","gas_wei":str(gas),"gas_basis":"gasUsed*effectiveGasPrice"}}); continue
            if usd is None:
                rows.append({"tx_hash":h,"block":block,"category":"UNPRICED","net_usd":None,"token_net_usd":token_usd,"evidence_grade":"UNPRICED"}); continue
            if usd<=0 and cw_status not in ("CONFIRMED","CONFIRMED_SINK"):
                rows.append({"tx_hash":h,"block":block,"category":"NOT_PROFITABLE","net_usd":round(usd,8),"token_net_usd":token_usd,"beneficiary":txfrom or txto or "UNKNOWN","primary_pool":None,"evidence_grade":"REALIZED_ONCHAIN"}); continue
            plausibility_threshold=max(implausible_floor_usd,priced_input_usd*implausible_input_fraction)
            if usd>plausibility_threshold and cw_status not in ("CONFIRMED","CONFIRMED_SINK"):
                rows.append({"tx_hash":h,"block":block,"category":"IMPLAUSIBLE_PROFIT","net_usd":round(usd,8),
                    "token_net_usd":token_usd,"beneficiary":txfrom or txto or "UNKNOWN","evidence_grade":"UNCONFIRMED",
                    "evidence":{"reason":"net exceeds plausibility threshold without cw confirmation",
                        "priced_input_usd":round(priced_input_usd,8),"threshold_usd":round(plausibility_threshold,8),
                        "threshold_parameters":{"floor_usd":implausible_floor_usd,"input_fraction":implausible_input_fraction}}}); continue
            evidence={"beneficiaries":sorted(actors),"token_net_usd":token_usd,"gas_wei":str(gas),"gas_usd":(gas/1e18*eth_usd if eth_usd else None),"gas_basis":"gasUsed*effectiveGasPrice; l1Fee excluded"}
            cat=None
            if cw_status in ("CONFIRMED","CONFIRMED_SINK"):
                cat="CYCLIC"; evidence["cw_status"]=cw_status; evidence["amount_source"]="cw confirmed amount"
                lag=cyclic_lag.get(h)
                if lag is not None: evidence["attribution_lag_blocks"]=lag
            elif h in cyc_by_hash:
                cat="CYCLIC_UNCONFIRMED"; evidence["attribution_cycle_token"]=cyc_by_hash[h].cycle_token
                evidence["cw_status"]=str(cw_status or "UNCONFIRMED"); evidence["attribution_lag_blocks"]=cyclic_lag.get(h)
                evidence["decision_rule"]="Locally decoded closed cycle without cw CONFIRMED/CONFIRMED_SINK validation."
            elif any((l.get("topics") or [""])[0].lower() in LIQUIDATION for l in ls): cat="LIQUIDATION"
            elif any((l.get("topics") or [""])[0].lower() in UNVERIFIED_LIQUIDATION for l in ls): cat="UNVERIFIED_LIQUIDATION"
            elif txto and txto in (aggregate_routes or set()): cat="AGG_SETTLE"
            else:
                tx_swaps=[(attr.parse_int_value(l.get("logIndex")),l) for l in ls if (l.get("topics") or [""])[0].lower() in attr.SWAP_TOPICS]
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
                                    if before[2]==h:
                                        a=own_leg; z=attr.parse_swap_leg(after[3],pool_meta_map=poolmeta)
                                        reciprocal=z and a["token_in"]==vleg["token_in"] and a["token_out"]==vleg["token_out"] and a["token_in"]==z["token_out"] and a["token_out"]==z["token_in"]
                                        if reciprocal and after[2] not in txmeta: data_missing_hashes.add(h)
                                        elif reciprocal and (txmeta.get(after[2],{}).get("from") or "").lower()==txfrom:
                                            cat="SANDWICH"; triggered={"pool":p,"victim_tx":victim[2],"counterpart_tx":after[2],"front_tx":h,"direction":own_dir}; break
                                    if after[2]==h:
                                        a=attr.parse_swap_leg(before[3],pool_meta_map=poolmeta); z=own_leg
                                        reciprocal=a and a["token_in"]==vleg["token_in"] and a["token_out"]==vleg["token_out"] and a["token_in"]==z["token_out"] and a["token_out"]==z["token_in"]
                                        if reciprocal and before[2] not in txmeta: data_missing_hashes.add(h)
                                        elif reciprocal and (txmeta.get(before[2],{}).get("from") or "").lower()==txfrom:
                                            cat="SANDWICH"; triggered={"pool":p,"victim_tx":victim[2],"counterpart_tx":before[2],"back_tx":h,"direction":own_dir}; break
                                if triggered: break
                            if triggered: break
                    if triggered: break
                    # JIT sequence may span three transactions in one block; event owner is the
                    # V3 indexed owner or the V4 indexed sender, using the declared event layout.
                    pool_events=[x for x in liquidity_by_pool.get(p,[]) if x[0]==block]
                    for add in pool_events:
                        if add[3]!="add" or add[5]==h: continue
                        for swap_item in swaps_by_pool.get(p,[]):
                            swap_key=(swap_item[0],swap_item[4],swap_item[1])
                            if swap_item[0]!=block or swap_item[2]==h or not (add[:3]<swap_key): continue
                            for remove in pool_events:
                                if (add[7] is not None and remove[3]=="remove" and remove[4]==add[4] and remove[7]==add[7]
                                        and remove[5]==h and swap_item[2]!=add[5] and swap_item[2]!=remove[5] and swap_key<remove[:3]):
                                    cat="JIT"; triggered={"pool":p,"liquidity_actor":add[4],"actor_kind":add[6],"add_tx":add[5],"swap_tx":swap_item[2],"remove_tx":remove[5],"block":block,
                                        "liquidity_log_indexes":[add[2],remove[2]],"swap_log_index":swap_item[1]}; break
                            if triggered: break
                        if triggered: break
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
                if cat is None and any((str((l.get("topics") or [""])[0]).lower() in attr.SWAP_TOPICS and
                                        not poolmeta.get(str((l.get("topics") or [None,None])[1]).lower() if str((l.get("topics") or [""])[0]).lower()==attr.TOPIC_V4_SWAP.lower() and len(l.get("topics") or [])>1 else str(l.get("address") or "").lower())) for l in ls):
                    cat="DATA_UNAVAILABLE"; evidence["reason"]="missing registry pool metadata"
                if cat is None: cat="DATA_MISSING" if h in data_missing_hashes else "UNKNOWN"
                evidence["decision_rule"]={"CYCLIC":"Attribution decoder finds a closed, continuous profitable swap cycle.","LIQUIDATION":"Receipt contains a repository-verified liquidation event topic.","UNVERIFIED_LIQUIDATION":"Receipt contains a liquidation-like topic without repository ABI confirmation.","AGG_SETTLE":"tx.to is in the supplied route-address set.","SANDWICH":"Same beneficiary has opposite-direction same-pool swaps on both sides of a same-block intervening swap; missing counterpart txmeta is DATA_MISSING.","JIT":"Same owner and exact tick range (plus V4 salt) adds then removes liquidity around a distinct third-party swap in the same block.","BACKRUN":f"Profitable swap follows a same-block same-pool swap with known input value at least ${big_swap_usd}.","NEW_POOL":f"Pool initialization/creation is within {new_pool_blocks} blocks.","ORACLE_BACKRUN":"An AnswerUpdated event precedes the transaction swap in the same block.","DATA_MISSING":"Required sandwich counterpart transaction metadata is missing.","UNKNOWN":"No higher-priority rule matched."}.get(cat,"Unpriced net receipt flow.")
            trigger=evidence.get("trigger")
            if trigger:
                trigger_block=trigger.get("trigger_block",trigger.get("pool_created_block",block))
                for key in ("prior_tx","victim_tx","counterpart_tx"):
                    th=trigger.get(key)
                    if th in txmeta:
                        trigger_block=attr.parse_int_value(txmeta[th].get("blockNumber"),block); break
                trigger["block_delta"]=block-trigger_block
            row={"tx_hash":h,"block":block,"transaction_index":m.get("transactionIndex"),"category":cat,"net_usd":round(usd,8),"primary_pool":(pools[0] if 'pools' in locals() and pools else None),"beneficiary":txfrom or txto or "UNKNOWN","evidence_grade":"推算" if cat=="CYCLIC_UNCONFIRMED" else "REALIZED_ONCHAIN","evidence":evidence}
            # Avoid local-variable leakage between iterations.
            rows.append(row)
            if 'pools' in locals(): del pools
            if 'cat' in locals(): del cat
        except Exception as exc:
            try: error_block=attr.parse_int_value(m.get("blockNumber"))
            except Exception: error_block=0
            rows.append({"tx_hash":h,"block":error_block,"category":"CLASSIFICATION_ERROR","net_usd":None,"beneficiary":"UNKNOWN","primary_pool":None,"error_type":type(exc).__name__,"error":str(exc),"evidence_grade":"ERROR"})
    # Summaries, contiguous clusters separated by at most three blocks.
    cats=defaultdict(list)
    for r in rows:
        if r["category"] not in ("UNPRICED","CLASSIFICATION_ERROR","IMPLAUSIBLE_PROFIT"): cats[r["category"]].append(r)
    for name in ("CYCLIC","CYCLIC_UNCONFIRMED","NATIVE_UNVERIFIED","CLOSED_CYCLE","NOT_CLOSED","UNRESOLVED_POOL","UNKNOWN","NEW_POOL","BACKRUN","DATA_MISSING","DATA_UNAVAILABLE","NOT_PROFITABLE","SANDWICH","JIT","LIQUIDATION","ORACLE_BACKRUN","AGG_SETTLE","UNVERIFIED_LIQUIDATION"):
        cats.setdefault(name,[])
    summaries={}
    for name,items in cats.items():
        amounts=[r["net_usd"] for r in items if r["net_usd"] is not None]; owners=defaultdict(float)
        for r in items: owners[r.get("beneficiary") or "UNKNOWN"]+=r["net_usd"] or 0
        top=sorted(owners.values(),reverse=True); sorted_items=sorted(items,key=lambda r:(r.get("primary_pool") or "",r["block"]))
        clusters=[]; cur=[]
        for r in sorted_items:
            if cur and (r.get("primary_pool")!=cur[-1].get("primary_pool") or r["block"]-cur[-1]["block"]>3): clusters.append(cur); cur=[]
            cur.append(r)
        if cur: clusters.append(cur)
        largest=sorted(clusters,key=lambda c:sum(x["net_usd"] or 0 for x in c),reverse=True)
        total=sum(amounts); drop=sum(sum(x["net_usd"] or 0 for x in c) for c in largest[:5])
        is_directional=name=="NOT_PROFITABLE"
        summaries[name]={"count":len(items),"realized_net_usd":None if is_directional else round(total,8),"net_usd_null_count":sum(r.get("net_usd") is None for r in items),"usd_per_hour_lower_bound":None,"top1_concentration":None if is_directional else (top[0]/total if total else None),"top3_concentration":None if is_directional else (sum(top[:3])/total if total else None),"drop_top5_clusters_usd":None if is_directional else round(total-drop,8),"cluster_count":len(clusters),"position_distribution":position_distribution(name,items),"evidence_grade":"方向性净流（非损失口径）" if is_directional else ("推算" if name in ("CYCLIC_UNCONFIRMED","CLOSED_CYCLE","NOT_CLOSED","UNRESOLVED_POOL") else "REALIZED_ONCHAIN")}
        if sample_frac is not None:
            summaries[name]["sample_frac"] = sample_frac
            if name in ("SANDWICH", "JIT", "BACKRUN"):
                summaries[name]["evidence_grade"] = "推算"
                summaries[name]["estimated_count"] = round(len(items) / sample_frac)
                summaries[name]["estimated_net_usd"] = round(total / sample_frac, 8)
    priced=[r for r in rows if r["category"]!="UNPRICED"]
    hashes=[r["tx_hash"] for r in rows if r["category"]=="UNKNOWN"]
    rnd=random.Random(seed); amount_top=sorted((r for r in rows if r["category"]=="UNKNOWN"),key=lambda r:r["net_usd"] or 0,reverse=True)[:30]; random_extra=[h for h in rnd.sample(hashes,min(30,len(hashes))) if h not in {r["tx_hash"] for r in amount_top}]
    start=min((attr.parse_int_value(x.get("blockNumber")) for x in txmeta.values()),default=0); end=max((attr.parse_int_value(x.get("blockNumber")) for x in txmeta.values()),default=0)
    block_times={}
    for group in logs_by_tx.values():
        for log in group:
            bn=attr.parse_int_value(log.get("blockNumber")); raw_ts=log.get("blockTimestamp")
            if raw_ts is not None:
                try: block_times[bn]=attr.parse_int_value(raw_ts)
                except (TypeError,ValueError): pass
    for meta in txmeta.values():
        bn=attr.parse_int_value(meta.get("blockNumber")); raw_ts=meta.get("blockTimestamp",meta.get("timestamp"))
        if raw_ts is not None:
            try: block_times[bn]=attr.parse_int_value(raw_ts)
            except (TypeError,ValueError): pass
    observed_max_index={}
    for meta in txmeta.values():
        try:
            b=attr.parse_int_value(meta.get("blockNumber")); i=attr.parse_int_value(meta.get("transactionIndex"))
            observed_max_index[b]=max(observed_max_index.get(b,-1),i)
        except (TypeError,ValueError): pass
    for group in logs_by_tx.values():
        for log in group:
            try:
                b=attr.parse_int_value(log.get("blockNumber")); i=attr.parse_int_value(log.get("transactionIndex"))
                observed_max_index[b]=max(observed_max_index.get(b,-1),i)
            except (TypeError,ValueError): pass
    first_ts,last_ts=block_times.get(start),block_times.get(end)
    window_seconds=last_ts-first_ts if first_ts is not None and last_ts is not None and last_ts>first_ts else None
    for summary in summaries.values():
        if summary["realized_net_usd"] is not None:
            summary["usd_per_hour_lower_bound"]=round(summary["realized_net_usd"]*3600/window_seconds,8) if window_seconds else None
    def amount(row):
        if not isinstance(row,dict): return None
        v=row.get("gross_profit_usd")
        if v is None: v=(row.get("gross_profit_info") or {}).get("usd")
        try: return float(v) if v is not None else None
        except (TypeError,ValueError): return None
    classified_cyclic={r["tx_hash"]:r for r in rows if r["category"]=="CYCLIC"}
    common=set(cw_map)&set(classified_cyclic)
    diffs=[]
    for h in common:
        a=amount(cw_map[h]); b=classified_cyclic[h].get("net_usd")
        if a is not None and b is not None: diffs.append(b-a)
    reconcile={"cw_count":len(cw_map),"local_cyclic_count":len(classified_cyclic),"intersection_count":len(common),"cw_only":sorted(set(cw_map)-set(classified_cyclic)),"local_only":sorted(set(classified_cyclic)-set(cw_map)),"amount_difference_usd":round(sum(diffs),8) if diffs else None,"amount_comparable_count":len(diffs)}
    qb1=qb1_position_statistics(cw,txmeta,observed_max_index) if cw else None
    implausible=sorted((r for r in rows if r["category"]=="IMPLAUSIBLE_PROFIT"),key=lambda r:r["net_usd"] or 0,reverse=True)
    native_cycle_summary={name:{"count":summaries[name]["count"],"economic_profit_usd":summaries[name]["realized_net_usd"],"amount_null_count":summaries[name]["net_usd_null_count"],"drop_top5_clusters_usd":summaries[name]["drop_top5_clusters_usd"],"evidence_grade":"推算"} for name in ("CLOSED_CYCLE","NOT_CLOSED","UNRESOLVED_POOL")}
    return {"window":{"from_block":start,"to_block":end,"window_seconds":window_seconds,"timestamp_source":"shard blockTimestamp, then txmeta blockTimestamp/timestamp"},"sample_frac":sample_frac,"summary":summaries,"implausible_profit":{"count":len(implausible),"parameters":{"floor_usd":implausible_floor_usd,"input_fraction":implausible_input_fraction},"top20":implausible[:20]},"native_cycle_closure_summary":native_cycle_summary,"position_distribution_definition":"CYCLIC and CYCLIC_UNCONFIRMED use cw attribution episode lag_blocks: 1 means qb+1 and >=2 means multiple blocks; lag 0 is impossible. BACKRUN, SANDWICH and ORACLE_BACKRUN use trigger-event block minus profitable transaction block (same-block=0). Classes without a defined trigger report NOT_APPLICABLE.","qb1_position_statistics":qb1,"classification_errors":{"count":sum(r["category"]=="CLASSIFICATION_ERROR" for r in rows)},"data_missing":{"count":sum(r["category"]=="DATA_MISSING" for r in rows)},"not_profitable":{"count":sum(r["category"]=="NOT_PROFITABLE" for r in rows)},"unpriced":{"count":sum(r["category"]=="UNPRICED" for r in rows),"rows":[r for r in rows if r["category"]=="UNPRICED"]},"unverified_liquidation_count":sum(r["category"]=="UNVERIFIED_LIQUIDATION" for r in rows),"unknown_sample":{"top_amount":amount_top,"random_seed":seed,"random_tx_hashes":random_extra},"transactions":rows,"cw_reconciliation":reconcile,"limitations":["Pure native ETH internal transfers without logs are not observable.","Strategy inference fields are heuristic where protocol-specific decoding is unavailable.","QB+1 relative positions use the max observed transaction index as a block transaction-count lower bound; index 0 is Nitro's system transaction and excluded."]}

def render_md(data):
    out=["# Profit census","",f"Window: {data['window']}",f"抽样比例：{data.get('sample_frac') if data.get('sample_frac') is not None else '全量/混合未知'}","","| 分类 | 笔数 | 已实现净额 USD | USD/h 下界 | 去前5簇 USD | position_distribution |", "|---|---:|---:|---:|---:|---|"]
    for k,v in sorted(data["summary"].items()):
        pos=v["position_distribution"] if isinstance(v["position_distribution"],str) else json.dumps(v["position_distribution"],ensure_ascii=False,sort_keys=True)
        if k=="NOT_PROFITABLE":
            out.append(f"| {k} | {v['count']} | 方向性净流（非损失口径） | n/a | n/a | {pos} |")
        else:
            out.append(f"| {k} | {v['count']} | {v['realized_net_usd']} | {v['usd_per_hour_lower_bound']} | {v['drop_top5_clusters_usd']} | {pos} |")
    implausible=data.get("implausible_profit",{})
    out += ["",f"IMPLAUSIBLE_PROFIT: {implausible.get('count',0)} 笔（单独审查，不计入头条；阈值 {implausible.get('parameters',{})}）","","| 排名 | tx_hash | 净额 USD | 投入估计 USD | 门槛 USD |","|---:|---|---:|---:|---:|"]
    for i,row in enumerate(implausible.get("top20",[]),1):
        ev=row.get("evidence",{})
        out.append(f"| {i} | {row['tx_hash']} | {row['net_usd']} | {ev.get('priced_input_usd')} | {ev.get('threshold_usd')} |")
    out += ["", data.get("position_distribution_definition", "")]
    pos=data.get("qb1_position_statistics")
    if pos:
        out += ["","## QB+1 块内位置（cw 确认套利）","",pos["method"],pos["index_convention"],pos["block_tx_count_convention"],"",
                "| 对照组 | 确认笔数 | 前 1/4 | index 1 | 每块用户交易数 min / median / max | tx.from Top1 / Top3 | sink Top1 / Top3 |",
                "|---|---:|---:|---:|---:|---:|---:|"]
        for label,key in (("lag=1","lag_1"),("lag≥2","lag_ge_2")):
            x=pos[key]; b=x["observed_user_tx_count_per_matched_block"]
            f=x["first_quarter"]["share"]; i=x["index1_first_user_tx_share"]
            sender=x["concentration_by_tx_from"]; sink=x["concentration_by_sink_entity"]
            pct=lambda v:"n/a" if v is None else f"{v:.3%}"
            out.append(f"| {label} | {x['matched_confirmed_txs']} | {pct(f)} ({x['first_quarter']['count']}) | {pct(i)} | {b['min']} / {b['median']} / {b['max']} | {pct(sender['top1_share'])} / {pct(sender['top3_share'])} | {pct(sink['top1_share'])} / {pct(sink['top3_share'])} |")
            out.append(f"| {label} 分布 | 绝对索引计数 `{json.dumps(x['absolute_transaction_index_counts'],sort_keys=True)}` | 每块用户交易数频数 `{json.dumps(b['count_by_user_tx_count'],sort_keys=True)}` | sink entities {sink['entities']} | index 0 排除 {x['index0_system_txs_excluded']} | | |")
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
    c.add_argument("--decimals",type=Path); c.add_argument("--prices",type=Path); c.add_argument("--eth-usd",type=float); c.add_argument("--attribution",type=Path); c.add_argument("--topic-census",type=Path); c.add_argument("--extra-logs",type=Path,help="JSONL or JSONL.GZ from topic_census event_fetch"); c.add_argument("--registry",type=Path); c.add_argument("--routes",type=Path,help="JSON array or {routes:[addresses]}"); c.add_argument("--big-swap-usd",type=float,default=10000); c.add_argument("--new-pool-blocks",type=int,default=100); c.add_argument("--implausible-floor-usd",type=float,default=1000); c.add_argument("--implausible-input-fraction",type=float,default=0.50); c.add_argument("--seed",type=int,default=5091)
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
    if a.implausible_floor_usd < 0 or a.implausible_input_fraction < 0: raise ValueError("implausibility thresholds must be nonnegative")
    d=classify(a.shards_dir,a.txmeta,a.decimals,a.prices,a.eth_usd,a.attribution,a.topic_census,a.big_swap_usd,a.new_pool_blocks,aggregate_routes=routes,registry_path=a.registry,seed=a.seed,extra_logs_path=a.extra_logs,implausible_floor_usd=a.implausible_floor_usd,implausible_input_fraction=a.implausible_input_fraction); a.out.write_text(json.dumps(d,indent=2)+"\n"); a.out.with_suffix(".md").write_text(render_md(d)); return 0
if __name__=="__main__": sys.exit(main())
