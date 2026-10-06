#!/usr/bin/env python3
"""Offline hooked Uniswap V4 census plus an optional, bounded bytecode sampler."""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import time
import urllib.request
from collections import defaultdict
from pathlib import Path
from typing import Any

from Crypto.Hash import keccak

# Uniswap v4-core Hooks.sol permission bits, low 14 address bits in bit order:
# BEFORE_INITIALIZE, AFTER_INITIALIZE, BEFORE_ADD_LIQUIDITY, AFTER_ADD_LIQUIDITY,
# BEFORE_REMOVE_LIQUIDITY, AFTER_REMOVE_LIQUIDITY, BEFORE_SWAP, AFTER_SWAP,
# BEFORE_DONATE, AFTER_DONATE, BEFORE_SWAP_RETURNS_DELTA, AFTER_SWAP_RETURNS_DELTA,
# AFTER_ADD_LIQUIDITY_RETURNS_DELTA, AFTER_REMOVE_LIQUIDITY_RETURNS_DELTA.
HOOK_BITS = ("before_initialize", "after_initialize", "before_add_liquidity", "after_add_liquidity",
             "before_remove_liquidity", "after_remove_liquidity", "before_swap", "after_swap",
             "before_donate", "after_donate", "before_swap_returns_delta", "after_swap_returns_delta",
             "after_add_liquidity_returns_delta", "after_remove_liquidity_returns_delta")
DYNAMIC_FEE_FLAG = 0x800000  # LPFeeLibrary.DYNAMIC_FEE_FLAG
SIGNATURES = {
    "observe(uint32[])": "oracle_observe", "getReserves()": "reserves",
    "owner()": "owner_access", "transferOwnership(address)": "owner_access",
    "setFee(uint24)": "owner_mutable_fee", "setFee(uint256)": "owner_mutable_fee",
    "placeOrder(address,bool,int24,uint128)": "limit_order", "cancelOrder(uint256)": "limit_order",
    "executeVirtualOrders(uint256)": "twamm", "longTermSwap(address,bool,uint256,uint256)": "twamm",
    "whitelist(address)": "access_control", "isWhitelisted(address)": "access_control",
    "hasRole(bytes32,address)": "access_control", "onlyWhitelisted()": "access_control",
}


def selector(signature: str) -> bytes:
    h = keccak.new(digest_bits=256); h.update(signature.encode()); return h.digest()[:4]


SELECTOR_HINTS = {selector(s).hex(): hint for s, hint in SIGNATURES.items()}
V4_SWAP_TOPIC = "0x" + keccak.new(digest_bits=256, data=b"Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)").hexdigest()


def push4_selectors(code: str) -> set[str]:
    raw = bytes.fromhex(code.removeprefix("0x"))
    found, i = set(), 0
    while i < len(raw):
        op = raw[i]
        if op == 0x63 and i + 4 < len(raw):
            found.add(raw[i + 1:i + 5].hex()); i += 5
        elif 0x60 <= op <= 0x7f:
            i += 1 + op - 0x5f
        else:
            i += 1
    return found


def classify(hook: str, fee: int, hints: set[str], quoted: list[str]) -> tuple[list[str], str]:
    bits = int(hook, 16) & 0x3fff
    enabled = {name for i, name in enumerate(HOOK_BITS) if bits & (1 << (13-i))}
    tags = []
    if fee == DYNAMIC_FEE_FLAG: tags.append("DYNAMIC_FEE")
    if any("returns_delta" in b for b in enabled): tags.append("RETURN_DELTA")
    swap = bool(enabled & {"before_swap", "after_swap"})
    if swap and ("HOOK_REVERT" in quoted or "access_control" in hints): tags.append("SWAP_GATED")
    if "limit_order" in hints: tags.append("LIMIT_ORDER")
    if "twamm" in hints: tags.append("TWAMM")
    if not swap: tags.append("LIQUIDITY_ONLY")
    if not tags: tags.append("OTHER")
    priority = ("DYNAMIC_FEE", "RETURN_DELTA", "SWAP_GATED", "LIMIT_ORDER", "TWAMM", "LIQUIDITY_ONLY", "OTHER")
    return tags, next(t for t in priority if t in tags)


def open_json(path: Path):
    if path.suffix == ".gz": return gzip.open(path, "rt", encoding="utf-8")
    return path.open(encoding="utf-8")


def read_records(path: Path | None) -> list[dict]:
    if path is None: return []
    if path.is_dir():
        rows=[]
        for child in sorted(path.glob("*.jsonl*")): rows.extend(read_records(child))
        return rows
    with open_json(path) as f:
        text = f.read()
    try:
        obj = json.loads(text)
        if isinstance(obj, list): return obj
        if isinstance(obj, dict):
            for k in ("pools", "incumbents", "transactions", "quotes", "items"):
                if isinstance(obj.get(k), list): return obj[k]
            return [obj]
    except json.JSONDecodeError: pass
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def load_registry(path: Path) -> dict[str, dict]:
    obj = json.loads(path.read_text())
    rows = obj if isinstance(obj, list) else obj.get("pools", obj.get("registry", []))
    return {str(r.get("pool_id") or r.get("id") or r.get("pool")).lower(): r for r in rows
            if str(r.get("venue", "v4")).lower() == "v4" and (r.get("hooks") or r.get("hook"))}


def bytecode_probe(rpc: str, hooks: set[str], cache: Path, max_rps: float = 5.0, call=None) -> dict:
    if max_rps <= 0 or max_rps > 5: raise ValueError("max-rps must be in (0, 5]")
    data = json.loads(cache.read_text()) if cache.exists() else {}
    last = 0.0
    def request(method: str, params: list):
        nonlocal last
        validate_rpc_method(method)
        delay = 1 / max_rps - (time.monotonic() - last)
        if delay > 0: time.sleep(delay)
        if call: result = call(method, params)
        else:
            body = json.dumps({"jsonrpc":"2.0", "id":1, "method":method, "params":params}).encode()
            req = urllib.request.Request(rpc, body, {"Content-Type":"application/json"})
            with urllib.request.urlopen(req, timeout=20) as res: result = json.load(res)["result"]
        last = time.monotonic(); return result
    for addr in sorted(hooks):
        if addr.lower() in data: continue
        code = request("eth_getCode", [addr, "latest"])
        raw = bytes.fromhex(code.removeprefix("0x"))
        sels = push4_selectors(code)
        kh=keccak.new(digest_bits=256); kh.update(raw)
        data[addr.lower()] = {"codehash": "0x"+kh.hexdigest(), "code_length":len(raw),
                              "selectors":sorted(sels), "hints":sorted({SELECTOR_HINTS[s] for s in sels if s in SELECTOR_HINTS}),
                              "hint_evidence":"INFERRED"}
        cache.parent.mkdir(parents=True, exist_ok=True); cache.write_text(json.dumps(data, indent=2, sort_keys=True)+"\n")
    return data


def validate_rpc_method(method: str) -> None:
    if method not in {"eth_getCode", "eth_blockNumber", "eth_call"}: raise ValueError("RPC method denied")


def debug_trace_result(requested: int, available: bool = False) -> dict:
    return {"status":"SAMPLED" if available else "DEBUG_UNAVAILABLE", "requested":requested,
            "reason":None if available else "trace RPC unavailable; no tracing RPC issued"}


def debug_trace_probe(rpc: str, tx_hashes: list[str], sample: int, call=None, max_rps: float = 2.0) -> dict:
    if max_rps <= 0 or max_rps > 2: raise ValueError("debug trace max-rps must be in (0, 2]")
    selected=tx_hashes[:max(0,sample)]; last=0.0; successes=0
    try:
        for txh in selected:
            delay=1/max_rps-(time.monotonic()-last)
            if delay>0: time.sleep(delay)
            if call: call("debug_traceTransaction",[txh,{}])
            else:
                body=json.dumps({"jsonrpc":"2.0","id":1,"method":"debug_traceTransaction","params":[txh,{}]}).encode()
                req=urllib.request.Request(rpc,body,{"Content-Type":"application/json"})
                with urllib.request.urlopen(req,timeout=30) as res: json.load(res)
            last=time.monotonic(); successes+=1
    except Exception as exc:
        return {"status":"DEBUG_UNAVAILABLE","requested":sample,"sampled":successes,"reason":str(exc)[:240]}
    return {"status":"SAMPLED","requested":sample,"sampled":successes,"reason":None}


def trim5(rows: list[dict], value: str = "usd") -> dict:
    ordered = sorted(rows, key=lambda r: float(r.get(value) or 0), reverse=True)
    entities=defaultdict(float)
    for row in rows: entities[str(row.get("entity") or "unknown")]+=float(row.get(value) or 0)
    top_entities={k for k,_ in sorted(entities.items(),key=lambda item:item[1],reverse=True)[:5]}
    remaining=[r for r in rows if str(r.get("entity") or "unknown") not in top_entities]
    entity_values=sorted(entities.values(),reverse=True); total=sum(entity_values)
    return {"usd":sum(float(r.get(value) or 0) for r in ordered), "count":len(rows),
            "usd_ex_top5":sum(float(r.get(value) or 0) for r in remaining), "count_ex_top5":len(remaining),
            "top1_entity_share":entity_values[0]/total if total else None,
            "top3_entity_share":sum(entity_values[:3])/total if total else None}


def calculate_hook_delta(swaps: list[dict], transfers: list[dict]) -> dict:
    """Compare PoolManager-perspective V4 swap sums with net PM Transfer deltas per currency."""
    swap_totals, transfer_totals = defaultdict(int), defaultdict(int)
    for row in swaps:
        if row.get("currency0") and row.get("currency1"):
            swap_totals[row["currency0"].lower()] += int(row["amount0"])
            swap_totals[row["currency1"].lower()] += int(row["amount1"])
    for row in transfers: transfer_totals[row["token"].lower()] += int(row["amount"])
    tokens = set(swap_totals)|set(transfer_totals)
    delta = {t:transfer_totals[t]-swap_totals[t] for t in tokens}
    return {"status":"AMBIGUOUS" if len(swaps)>1 and len(tokens)<len(swaps)*2 else "DECOMPOSED",
            "hook_delta_by_token":delta, "assumption":"PoolManager net Transfer deltas reconcile to V4 Swap event amounts; signs use PoolManager perspective."}


def reconcile_receipt(swaps: list[dict], transfers: list[dict], manager: str) -> dict:
    normalized=[]
    for t in transfers:
        if str(t.get("from","")).lower()==manager.lower(): amount=int(t["value"])
        elif str(t.get("to","")).lower()==manager.lower(): amount=-int(t["value"])
        else: continue
        normalized.append({"token":str(t.get("address") or "native").lower(),"amount":amount})
    return calculate_hook_delta(swaps,normalized)


def receipt_reconciliation(shards: list[dict], txmeta: list[dict], attribution: list[dict], registry: dict[str,dict], manager: str,
                           prices: dict[str,dict] | None = None) -> dict:
    txs={str(x.get("hash") or x.get("tx_hash") or "").lower():x for x in txmeta}
    swaps=defaultdict(list)
    for log in shards:
        topics=log.get("topics") or []; txh=str(log.get("transactionHash") or log.get("tx_hash") or "").lower()
        if not topics or str(topics[0]).lower()!=V4_SWAP_TOPIC or not txh: continue
        pid=str(topics[1]).lower() if len(topics)>1 else ""
        meta=registry.get(pid,{})
        data=str(log.get("data") or "").removeprefix("0x")
        if len(data)<128 or not meta.get("currency0",meta.get("token0")) or not meta.get("currency1",meta.get("token1")): continue
        a0=int(data[:64],16); a1=int(data[64:128],16)
        if a0 >> 255: a0-=1<<256
        if a1 >> 255: a1-=1<<256
        swaps[txh].append({"currency0":meta.get("currency0",meta.get("token0")),"currency1":meta.get("currency1",meta.get("token1")),"amount0":a0,"amount1":a1,"pool_id":pid})
    result=[]
    for tx in attribution:
        val=tx.get("validation") or {}; txh=str(tx.get("tx_hash") or "").lower()
        if val.get("status") not in {"CONFIRMED","CONFIRMED_SINK"} or txh not in txs: continue
        relevant=[s for s in swaps.get(txh,[]) if s["pool_id"] in {str(p).lower() for p in tx.get("pools",[])}]
        if not relevant: continue
        rec=reconcile_receipt(relevant,txs[txh].get("transfers",[]),manager)
        usd_by_token={}; inputs=prices or {}
        for token,delta in rec["hook_delta_by_token"].items():
            meta=inputs.get(token.lower()) or {}
            usd_by_token[token]=delta/(10**int(meta["decimals"]))*float(meta["price_usd"]) if "decimals" in meta and "price_usd" in meta else None
        priced=all(v is not None for v in usd_by_token.values())
        result.append({"tx_hash":txh,"hook_pools":[s["pool_id"] for s in relevant],**rec,"hook_delta_usd_by_token":usd_by_token,
                       "hook_delta_usd":sum(usd_by_token.values()) if priced else None,
                       "classification":"AMBIGUOUS" if rec["status"]=="AMBIGUOUS" else ("DECOMPOSED" if priced else "TOKEN_DELTA_USD_UNPRICED")})
    usd_ok=[r["hook_delta_usd"] for r in result if r["hook_delta_usd"] is not None]
    return {"status":"RECONCILED" if result else "NO_MATCHED_RECEIPTS","transactions":result,
            "hook_delta_usd":sum(usd_ok) if len(usd_ok)==len(result) and result else None,
            "limitation":"Direct hook-to-user transfers and native settlement may be outside ERC20 PM transfer netting; mixed same-token legs are ambiguous."}


def analyze(registry: dict[str,dict], shards: list[dict], attribution: list[dict], quotes: list[dict], code: dict, window_hours: float | None = None) -> dict:
    pools = dict(registry)
    # Supplement registry with strictly PoolKey-verified PoolManager Initialize events.
    from tools.chain_census.universe import TOPIC_V4_INITIALIZE, parse_v4_initialize
    for row in shards:
        candidate=row
        if (row.get("topics") or []) and str(row["topics"][0]).lower()==TOPIC_V4_INITIALIZE.lower():
            try: candidate=parse_v4_initialize(row) or {}
            except (ValueError,TypeError): candidate={}
        p = str(candidate.get("pool_id") or candidate.get("pool") or "").lower()
        if p and (candidate.get("hooks") or candidate.get("hook")): pools.setdefault(p,candidate)
    qby = defaultdict(list)
    for q in quotes:
        hook=str(q.get("hook") or q.get("hook_address") or "").lower()
        if not hook and q.get("pool_id"):
            qm=pools.get(str(q["pool_id"]).lower(),{}); hook=str(qm.get("hooks") or qm.get("hook") or "").lower()
        if hook: qby[hook].append(q.get("status"))
        else:
            # onchain_quoter rows identify pool_cheap/pool_expensive; attach reachability to each involved hook.
            for field in ("pool_cheap","pool_expensive"):
                qm=pools.get(str(q.get(field) or "").lower(),{})
                h=str(qm.get("hooks") or qm.get("hook") or "").lower()
                if h and int(h,16): qby[h].append(q.get("status"))
    pool_rows=[]
    for tx in attribution:
        val=tx.get("validation") or {}
        if val.get("status") not in {"CONFIRMED","CONFIRMED_SINK"}: continue
        amount=val.get("confirmed_usd")
        if amount is None: continue
        hooked=[p for p in tx.get("pools", []) if str(p).lower() in pools and
                int(str(pools[str(p).lower()].get("hooks") or pools[str(p).lower()].get("hook") or "0x0"),16)!=0]
        for p in hooked:
            meta=pools.get(str(p).lower())
            if not meta: continue
            hook=str(meta.get("hooks") or meta.get("hook") or "").lower()
            if not hook or int(hook,16)==0: continue
            c=code.get(hook,{})
            tags,primary=classify(hook,int(meta.get("fee",0)),set(c.get("hints",[])),qby[hook])
            pool_rows.append({"pool_id":str(p).lower(),"hook":hook,"tags":tags,"primary":primary,"usd":float(amount)/len(hooked),
                              "tx_hash":tx.get("tx_hash"),"entity":tx.get("invoker_from") or "unknown",
                              "quote_statuses":qby[hook]})
    byhook=defaultdict(list)
    for r in pool_rows: byhook[r["hook"]].append(r)
    ranking=[]
    for hook, rows in byhook.items():
        stats=trim5(rows); hours=window_hours or 0
        status=qby[hook]
        ranking.append({"hook":hook,"codehash":code.get(hook,{}).get("codehash"),"primary":rows[0]["primary"],"tags":rows[0]["tags"],
                        **stats,"usd_per_hour":stats["usd"]/hours if hours else None,"usd_per_hour_ex_top5":stats["usd_ex_top5"]/hours if hours else None,
                        "quoted_ratio":sum(s=="QUOTED" for s in status)/len(status) if status else None,
                        "hook_revert_ratio":sum(s=="HOOK_REVERT" for s in status)/len(status) if status else None})
    ranking.sort(key=lambda r:r["usd"], reverse=True)
    families=defaultdict(list); types=defaultdict(list)
    for row in ranking:
        families[row.get("codehash") or "UNKNOWN_CODEHASH"].append(row)
        types[row["primary"]].append(row)
    def rollup(groups):
        out=[]
        for key, items in groups.items():
            out.append({"key":key,**trim5([{"usd":r["usd"],"entity":r["hook"]} for r in items]),
                        "usd_per_hour":sum(r["usd_per_hour"] for r in items if r["usd_per_hour"] is not None) or None,
                        "usd_per_hour_ex_top5":sum(r["usd_per_hour_ex_top5"] for r in items if r["usd_per_hour_ex_top5"] is not None) or None,
                        "hooks":len(items)})
        return sorted(out,key=lambda r:r["usd"],reverse=True)
    return {"schema":"hook_census_v1","ranked_hooks":ranking,"ranked_code_families":rollup(families),"ranked_types":rollup(types),
            "top20_pools":sorted(pool_rows,key=lambda r:r["usd"],reverse=True)[:20],"pool_count":len(pools),
            "realized_evidence":"CONFIRMED + CONFIRMED_SINK only; confirmed_usd allocated equally across hooked pools in each transaction; lower-bound attribution basis, not pool-local PnL"}


def parse_args(argv=None):
    p=argparse.ArgumentParser(description="Offline V4 hook census")
    p.add_argument("--registry",type=Path,required=True); p.add_argument("--shards",type=Path)
    p.add_argument("--attribution",type=Path,required=True); p.add_argument("--onchain-quotes",type=Path)
    p.add_argument("--txmeta",type=Path); p.add_argument("--code-cache",type=Path)
    p.add_argument("--rpc"); p.add_argument("--max-rps",type=float,default=5)
    p.add_argument("--pool-manager"); p.add_argument("--token-prices",type=Path,help="JSON map token -> {decimals, price_usd}")
    p.add_argument("--trace-sample",type=int,default=0); p.add_argument("--out",type=Path,required=True)
    p.add_argument("--window-hours",type=float,help="observed window duration; omitted means $/h is null")
    return p.parse_args(argv)


def main(argv=None):
    a=parse_args(argv); reg=load_registry(a.registry); shards=read_records(a.shards)
    attrs=read_records(a.attribution); quotes=read_records(a.onchain_quotes)
    code={}
    hooks={str(x.get("hooks") or x.get("hook")).lower() for x in reg.values()}
    if a.rpc and a.code_cache: code=bytecode_probe(a.rpc,hooks,a.code_cache,a.max_rps)
    result=analyze(reg,shards,attrs,quotes,code,a.window_hours)
    prices=json.loads(a.token_prices.read_text()) if a.token_prices else None
    result["delta_reconciliation"]=(receipt_reconciliation(shards,read_records(a.txmeta),attrs,reg,a.pool_manager,prices)
                                     if a.txmeta and a.pool_manager else {"status":"NOT_RUN","reason":"requires --txmeta and --pool-manager"})
    if a.trace_sample:
        hashes=[str(t.get("tx_hash") or t.get("hash")) for t in attrs
                if (t.get("validation") or {}).get("status") in {"CONFIRMED","CONFIRMED_SINK"} and (t.get("tx_hash") or t.get("hash"))]
        result["debug_trace"]=debug_trace_probe(a.rpc,hashes,a.trace_sample) if a.rpc else debug_trace_result(a.trace_sample)
    a.out.parent.mkdir(parents=True,exist_ok=True); a.out.write_text(json.dumps(result,indent=2,sort_keys=True)+"\n")
    print(f"hooks={len(result['ranked_hooks'])} top_pools={len(result['top20_pools'])} output={a.out}")
    return 0


if __name__ == "__main__": raise SystemExit(main())
