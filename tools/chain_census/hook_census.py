#!/usr/bin/env python3
"""Offline hooked Uniswap V4 census plus an optional, bounded bytecode sampler."""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import tempfile
import time
import urllib.request
from collections import defaultdict
from pathlib import Path
from typing import Any

from Crypto.Hash import keccak
from tools.chain_census.onchain_quoter import Pacer, TokenBucket

# Uniswap/v4-core main @46c6834698c48bc4a463a86d8420f4eb1d7f3b75
# (2026-04-02), src/libraries/Hooks.sol and src/libraries/LPFeeLibrary.sol.
# Verified against ops/census/evidence/v4core_hook_flags_46c6834.txt.
# BEFORE_INITIALIZE, AFTER_INITIALIZE, BEFORE_ADD_LIQUIDITY, AFTER_ADD_LIQUIDITY,
# BEFORE_REMOVE_LIQUIDITY, AFTER_REMOVE_LIQUIDITY, BEFORE_SWAP, AFTER_SWAP,
# BEFORE_DONATE, AFTER_DONATE, BEFORE_SWAP_RETURNS_DELTA, AFTER_SWAP_RETURNS_DELTA,
# AFTER_ADD_LIQUIDITY_RETURNS_DELTA, AFTER_REMOVE_LIQUIDITY_RETURNS_DELTA.
HOOK_BITS = ("before_initialize", "after_initialize", "before_add_liquidity", "after_add_liquidity",
             "before_remove_liquidity", "after_remove_liquidity", "before_swap", "after_swap",
             "before_donate", "after_donate", "before_swap_returns_delta", "after_swap_returns_delta",
             "after_add_liquidity_returns_delta", "after_remove_liquidity_returns_delta")
DYNAMIC_FEE_FLAG = 0x800000  # LPFeeLibrary.sol at the pinned v4-core commit above.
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
    if bits == 0: tags.append("NO_PERMISSIONS")
    elif not swap: tags.append("LIQUIDITY_ONLY")
    if not tags: tags.append("OTHER")
    priority = ("DYNAMIC_FEE", "RETURN_DELTA", "SWAP_GATED", "LIMIT_ORDER", "TWAMM", "LIQUIDITY_ONLY", "NO_PERMISSIONS", "OTHER")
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
    if isinstance(rows, dict):
        rows = [dict(v, pool_id=k) for k, v in rows.items() if isinstance(v, dict)]
    return {str(r.get("pool_id") or r.get("id") or r.get("pool")).lower(): r for r in rows
            if _venue_class(r) in {"v4", "v4-hooked"} and _hook_address(r) != 0}


def _hook_address(meta: dict) -> int:
    value = str(meta.get("hooks") or meta.get("hook") or "0x0").lower()
    try: return int(value, 16)
    except ValueError: return 0


def _venue_class(meta: dict) -> str:
    from tools.chain_census.chainwide import venue_class
    return venue_class(meta if meta.get("venue") else {**meta, "venue":"v4"})


class HookStopRequested(RuntimeError):
    pass


class HookRpcClient:
    """Read-only hook RPC adapter; shares onchain_quoter's bucket and health pacer."""
    METHODS = {"eth_getCode", "eth_blockNumber", "eth_getBlockByNumber", "debug_traceTransaction"}

    def __init__(self, rpc: str, bucket: TokenBucket):
        self.rpc, self.bucket = rpc, bucket

    def call(self, method: str, params: list) -> dict:
        if method not in self.METHODS:
            raise PermissionError(f"RPC method denied: {method}")
        self.bucket.take(1)
        body = json.dumps({"jsonrpc":"2.0", "id":1, "method":method, "params":params}).encode()
        req = urllib.request.Request(self.rpc, body, {"Content-Type":"application/json"})
        with urllib.request.urlopen(req, timeout=30) as res:
            return json.load(res)


def make_hook_pacer(rpc: str, max_rps: float, pause_file: Path | None = None, stop_file: Path | None = None,
                    client=None, sleep=time.sleep, wall=time.time, clock=time.monotonic, timeout_s: float = 60.0):
    if max_rps <= 0 or max_rps > 25:
        raise ValueError("max-rps must be in (0, 25]")
    bucket = TokenBucket(max_rps, clock=clock, sleep=sleep)
    client = client or HookRpcClient(rpc, bucket)
    pacer = Pacer(bucket, client, max_rps, max_rps, None, pause_file, 2.0, 1.0,
                  consecutive=1, clock=clock, wall=wall)

    def gate():
        deadline = clock() + timeout_s
        while True:
            if stop_file and stop_file.exists():
                raise HookStopRequested("stop file present")
            if pacer.tick() == "RUN":
                return
            if clock() >= deadline:
                raise TimeoutError(f"hook RPC gate timed out after {timeout_s:g} seconds")
            sleep(0.1)
    return client, gate


def bytecode_probe(rpc: str, hooks: set[str], cache: Path, max_rps: float = 5.0, call=None, gate=None) -> dict:
    if max_rps <= 0 or max_rps > 25: raise ValueError("max-rps must be in (0, 25]")
    data = json.loads(cache.read_text()) if cache.exists() else {}
    # Drop poisoned entries created by earlier versions so resume retries them.
    data = {k:v for k,v in data.items() if not (isinstance(v, dict) and
            (v.get("evidence") == "RPC_ERROR" or v.get("error")))}
    def request(method: str, params: list):
        validate_rpc_method(method)
        if gate: gate()
        if call:
            result = call(method, params)
            if isinstance(result, dict) and result.get("error"):
                raise RuntimeError(str(result["error"]))
            if isinstance(result, dict) and "result" in result:
                result = result["result"]
        else:
            response = call_rpc(method, params)
            if response.get("error"): raise RuntimeError(str(response["error"]))
            result = response["result"]
        return result
    call_rpc = HookRpcClient(rpc, TokenBucket(max_rps)).call
    calls = 0
    for addr in sorted(hooks):
        if addr.lower() in data: continue
        calls += 1
        code = request("eth_getCode", [addr, "latest"])
        raw = bytes.fromhex(code.removeprefix("0x"))
        sels = push4_selectors(code)
        kh=keccak.new(digest_bits=256); kh.update(raw)
        data[addr.lower()] = {"codehash": "0x"+kh.hexdigest(), "code_length":len(raw),
                              "selectors":sorted(sels), "hints":sorted({SELECTOR_HINTS[s] for s in sels if s in SELECTOR_HINTS}),
                              "hint_evidence":"INFERRED"}
        _atomic_json(cache, data)
    bytecode_probe.last_call_count = calls
    return data


def _atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, indent=2, sort_keys=True); stream.write("\n")
            stream.flush(); os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name): os.unlink(name)


def validate_rpc_method(method: str) -> None:
    if method not in {"eth_getCode", "eth_blockNumber", "eth_call"}: raise ValueError("RPC method denied")


def debug_trace_result(requested: int, available: bool = False) -> dict:
    return {"status":"SAMPLED" if available else "DEBUG_UNAVAILABLE", "requested":requested,
            "reason":None if available else "trace RPC unavailable; no tracing RPC issued"}


def debug_trace_probe(rpc: str, tx_hashes: list[str], sample: int, call=None, max_rps: float = 5.0, gate=None) -> dict:
    if max_rps <= 0 or max_rps > 25: raise ValueError("max-rps must be in (0, 25]")
    selected=tx_hashes[:max(0,sample)]; successes=0
    # This cap is independent of the general RPC bucket and --max-rps.
    trace_bucket = TokenBucket(2.0)
    call_rpc = HookRpcClient(rpc, TokenBucket(max_rps)).call
    try:
        for txh in selected:
            if gate: gate()
            trace_bucket.take(1)
            if call:
                response = call("debug_traceTransaction",[txh,{}])
                if isinstance(response, dict) and response.get("error"):
                    raise RuntimeError(str(response["error"]))
            else:
                response=call_rpc("debug_traceTransaction",[txh,{}])
                if response.get("error"): raise RuntimeError(str(response["error"]))
            successes+=1
    except Exception:
        raise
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
            if str(row["currency0"]).lower() not in {"native", "0x"+"0"*40}:
                swap_totals[row["currency0"].lower()] += int(row["amount0"])
            if str(row["currency1"]).lower() not in {"native", "0x"+"0"*40}:
                swap_totals[row["currency1"].lower()] += int(row["amount1"])
    unknown_transfer = False
    for row in transfers:
        token = row["token"].lower()
        if token == "native": continue
        if token not in swap_totals: unknown_transfer = True
        transfer_totals[token] += int(row["amount"])
    missing_multi_leg_settlement=len(swaps)>1 and not set(swap_totals).issubset(transfer_totals)
    tokens = set(swap_totals)|set(transfer_totals)
    delta = {t:transfer_totals[t]-swap_totals[t] for t in tokens}
    return {"status":"AMBIGUOUS" if unknown_transfer or missing_multi_leg_settlement else "DECOMPOSED",
            "hook_delta_by_token":delta, "assumption":"PoolManager net Transfer deltas reconcile to V4 Swap event amounts; signs use PoolManager perspective."}


def reconcile_receipt(swaps: list[dict], transfers: list[dict], manager: str) -> dict:
    currencies = {str(t).lower() for s in swaps for t in (s.get("currency0"), s.get("currency1"))
                  if t and str(t).lower() not in {"native", "0x"+"0"*40}}
    normalized=[]; seen=set()
    for t in transfers:
        idx=str(t.get("logIndex", "")); key=(str(t.get("transactionHash", "")).lower(),idx)
        if idx and key in seen: continue
        if idx: seen.add(key)
        token=str(t.get("address") or "native").lower()
        if token in {"native", "0x"+"0"*40} or token not in currencies: continue
        if str(t.get("from","")).lower()==manager.lower(): amount=int(t["value"])
        elif str(t.get("to","")).lower()==manager.lower(): amount=-int(t["value"])
        else: continue
        normalized.append({"token":token,"amount":amount})
    return calculate_hook_delta(swaps,normalized)


def receipt_reconciliation(shards: list[dict], txmeta: list[dict], attribution: list[dict], registry: dict[str,dict], manager: str,
                           prices: dict[str,dict] | None = None) -> dict:
    txs={str(x.get("hash") or x.get("tx_hash") or "").lower():x for x in txmeta}
    swaps=defaultdict(list)
    seen_logs=set()
    for log in shards:
        topics=log.get("topics") or []; txh=str(log.get("transactionHash") or log.get("tx_hash") or "").lower()
        if not topics or str(topics[0]).lower()!=V4_SWAP_TOPIC or not txh: continue
        log_index=str(log.get("logIndex", "")); dedup_key=(txh, log_index)
        if log_index and dedup_key in seen_logs: continue
        if log_index: seen_logs.add(dedup_key)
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
        receipt=txs[txh].get("transfers",[])
        unique_receipt=[]; seen_receipts=set()
        for transfer in receipt:
            key=(str(transfer.get("transactionHash") or txh).lower(), str(transfer.get("logIndex", "")))
            if key[1] and key in seen_receipts: continue
            if key[1]: seen_receipts.add(key)
            unique_receipt.append(transfer)
        rec=reconcile_receipt(relevant,unique_receipt,manager)
        hooked_pool_ids={str(p).lower() for p in registry}
        mixed_legs=any(str(p).lower() not in hooked_pool_ids for p in tx.get("pools",[]))
        if mixed_legs:
            rec={"status":"AMBIGUOUS","hook_delta_by_token":{},
                 "assumption":"Mixed hooked and non-hooked transaction legs share PoolManager settlement; hook-local delta cannot be isolated."}
            usd_by_token={}; priced=False
        else:
            usd_by_token={}; inputs=prices or {}
            for token,delta in rec["hook_delta_by_token"].items():
                meta=inputs.get(token.lower()) or {}
                usd_by_token[token]=delta/(10**int(meta["decimals"]))*float(meta["price_usd"]) if "decimals" in meta and "price_usd" in meta else None
            priced=all(v is not None for v in usd_by_token.values())
        result.append({"tx_hash":txh,"hook_pools":[s["pool_id"] for s in relevant],**rec,"hook_delta_usd_by_token":usd_by_token,
                       "hook_delta_usd":sum(usd_by_token.values()) if priced else None,
                       "classification":"AMBIGUOUS" if rec["status"]=="AMBIGUOUS" else ("DECOMPOSED" if priced else "TOKEN_DELTA_USD_UNPRICED")})
    usd_ok=[r["hook_delta_usd"] for r in result if r["hook_delta_usd"] is not None]
    ambiguous=sum(r["classification"]=="AMBIGUOUS" for r in result)
    return {"status":"RECONCILED" if result else "NO_MATCHED_RECEIPTS","transactions":result,
            "ambiguous_count":ambiguous,"ambiguous_ratio":ambiguous/len(result) if result else None,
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
        if p and _venue_class(candidate) in {"v4", "v4-hooked"} and _hook_address(candidate): pools.setdefault(p,candidate)
    qby = defaultdict(list); revert_hooks=defaultdict(list)
    for q in quotes:
        hook=str(q.get("hook") or q.get("hook_address") or "").lower()
        if not hook and q.get("pool_id"):
            qm=pools.get(str(q["pool_id"]).lower(),{}); hook=str(qm.get("hooks") or qm.get("hook") or "").lower()
        revert=q.get("revert") or (q.get("inner") or {}).get("revert") or {}
        reverted=str(revert.get("hook_address") or "").lower() if isinstance(revert,dict) else ""
        if q.get("status")=="HOOK_REVERT" and reverted:
            qby[reverted].append("HOOK_REVERT"); revert_hooks[reverted].append(q)
        elif hook: qby[hook].append(q.get("status"))
        else:
            # onchain_quoter rows identify pool_cheap/pool_expensive; attach reachability to each involved hook.
            for field in ("pool_cheap","pool_expensive"):
                qm=pools.get(str(q.get(field) or "").lower(),{})
                h=str(qm.get("hooks") or qm.get("hook") or "").lower()
                if h and int(h,16) and not reverted: qby[h].append(q.get("status"))
    pool_rows=[]
    seen_tx=set()
    for tx in attribution:
        tx_hash=str(tx.get("tx_hash") or tx.get("hash") or "").lower()
        if tx_hash and tx_hash in seen_tx: continue
        if tx_hash: seen_tx.add(tx_hash)
        val=tx.get("validation") or {}
        if val.get("status") not in {"CONFIRMED","CONFIRMED_SINK"}: continue
        amount=val.get("confirmed_usd")
        if amount is None: continue
        hooked=[p for p in tx.get("pools", []) if str(p).lower() in pools and
                _venue_class(pools[str(p).lower()]) in {"v4", "v4-hooked"} and _hook_address(pools[str(p).lower()])]
        for p in hooked:
            meta=pools.get(str(p).lower())
            if not meta: continue
            hook=str(meta.get("hooks") or meta.get("hook") or "").lower()
            if not _hook_address(meta): continue
            c=code.get(hook,{})
            tags,primary=classify(hook,int(meta.get("fee",0)),set(c.get("hints",[])),qby[hook])
            pool_rows.append({"pool_id":str(p).lower(),"hook":hook,"tags":tags,"primary":primary,"usd":float(amount)/len(hooked),
                              "tx_hash":tx.get("tx_hash"),"entity":tx.get("invoker_from") or "unknown",
                              "quote_statuses":qby[hook]})
    byhook=defaultdict(list)
    for r in pool_rows: byhook[r["hook"]].append(r)
    hook_tx_rows={}
    for hook, rows in byhook.items():
        grouped=defaultdict(list)
        for row in rows: grouped[row["tx_hash"]].append(row)
        hook_tx_rows[hook]=[{**items[0],"usd":sum(x["usd"] for x in items)} for items in grouped.values()]
    ranking=[]
    for hook in sorted(set(byhook)|set(qby)):
        rows=hook_tx_rows.get(hook,[])
        stats=trim5(rows); hours=window_hours or 0
        status=qby[hook]
        meta_bits=int(hook,16)&0x3fff
        permissions=[name for i,name in enumerate(HOOK_BITS) if meta_bits & (1 << (13-i))]
        fallback_tags,fallback_primary=classify(hook,0,set(code.get(hook,{}).get("hints",[])),status)
        caller_dependent=sum(s in {"ERROR","REVERT_EMPTY","STALE","REVERT_UNKNOWN"} or
                             (isinstance(s,str) and s.startswith("REVERT_")) for s in status)
        ranking.append({"hook":hook,"permissions":permissions,"codehash":code.get(hook,{}).get("codehash"),"primary":rows[0]["primary"] if rows else fallback_primary,"tags":rows[0]["tags"] if rows else fallback_tags,
                        **stats,"usd_per_hour":stats["usd"]/hours if hours else None,"usd_per_hour_ex_top5":stats["usd_ex_top5"]/hours if hours else None,
                        "quoted_ratio":sum(s=="QUOTED" for s in status)/len(status) if status else None,
                        "hook_revert_ratio":sum(s=="HOOK_REVERT" for s in status)/len(status) if status else None,
                        "caller_dependent_ratio":caller_dependent/len(status) if status else None,
                        "reachability":("QUOTED" if any(s=="QUOTED" for s in status) else "HOOK_REVERT" if any(s=="HOOK_REVERT" for s in status) else "CALLER_DEPENDENT" if status else "UNKNOWN"),
                        "reachability_counts":{"QUOTED":sum(s=="QUOTED" for s in status),"HOOK_REVERT":sum(s=="HOOK_REVERT" for s in status),"CALLER_DEPENDENT":caller_dependent},
                        "evidence_grade":"链上已实现" if stats["count"] else ("精确报价" if any(s=="QUOTED" for s in status) else "推算")})
    ranking.sort(key=lambda r:r["usd"], reverse=True)
    families=defaultdict(list); types=defaultdict(list)
    for row in ranking:
        families[row.get("codehash") or "UNKNOWN_CODEHASH"].append(row)
        types[row["primary"]].append(row)
    def rollup(groups):
        out=[]
        for key, items in groups.items():
            tx_hashes={row["tx_hash"] for row in pool_rows if row["hook"] in {x["hook"] for x in items}}
            summary=trim5([{"usd":r["usd"],"entity":r["hook"]} for r in items])
            out.append({"key":key,**summary,"count":len(tx_hashes),"tx_count":len(tx_hashes),"hook_count":len(items),
                        "usd_per_hour":sum(r["usd_per_hour"] for r in items if r["usd_per_hour"] is not None) or None,
                        "usd_per_hour_ex_top5":sum(r["usd_per_hour_ex_top5"] for r in items if r["usd_per_hour_ex_top5"] is not None) or None})
        return sorted(out,key=lambda r:r["usd"],reverse=True)
    pool_groups=defaultdict(list)
    for row in pool_rows: pool_groups[row["pool_id"]].append(row)
    permissions_by_hook={}
    for meta in pools.values():
        hook=str(meta.get("hooks") or meta.get("hook") or "").lower()
        if _hook_address(meta):
            bits=int(hook,16)&0x3fff
            permissions_by_hook[hook]=[name for i,name in enumerate(HOOK_BITS) if bits & (1 << (13-i))]
    target={}
    for tx in attribution:
        val=tx.get("validation") or {}
        h=str(tx.get("tx_hash") or tx.get("hash") or "").lower()
        if h and tx.get("touches_hooked") and val.get("status") in {"CONFIRMED","CONFIRMED_SINK"}:
            target.setdefault(h, (float(val["confirmed_usd"]) if val.get("confirmed_usd") is not None else None, tx))
    ranked={}
    for row in pool_rows:
        ranked.setdefault(str(row.get("tx_hash") or "").lower(), 0.0)
        ranked[str(row.get("tx_hash") or "").lower()] += float(row["usd"])
    missing=defaultdict(lambda: {"count":0,"usd":0.0})
    for h,(usd,tx) in target.items():
        if h in ranked: continue
        tx_pools=[str(p).lower() for p in tx.get("pools",[])]
        registered=[pools[p] for p in tx_pools if p in pools]
        if usd is None and tx.get("validation",{}).get("cycle_token_net") is not None: reason="UNPRICED_CYCLE_TOKEN"
        elif not registered: reason="POOL_NOT_IN_REGISTRY"
        elif not any(_hook_address(m) for m in registered): reason="NO_HOOK"
        else: reason="OTHER"
        missing[reason]["count"]+=1; missing[reason]["usd"]+=usd or 0
    attr_usd=sum(v[0] for v in target.values() if v[0] is not None); ranked_usd=sum(ranked.values())
    gap_count=len(target)-len(set(target).intersection(ranked)); gap_usd=attr_usd-ranked_usd
    gap_ratio=max(abs(gap_count)/len(target) if target else 0, abs(gap_usd)/abs(attr_usd) if attr_usd else 0)
    realized_join={"attribution":{"count":len(target),"usd":attr_usd},
                   "ranked_hooks":{"count":len(ranked),"usd":ranked_usd},
                   "difference":{"count":gap_count,"usd":gap_usd},"difference_reasons":dict(missing),
                   "flag":"JOIN_GAP" if gap_ratio>0.01 else None}
    return {"schema":"hook_census_v1","ranked_hooks":ranking,"hook_permissions":permissions_by_hook,"ranked_code_families":rollup(families),"ranked_types":rollup(types),"realized_join":realized_join,
            "top20_pools":[{"pool_id":p,"hook":rows[0]["hook"],"usd":sum(x["usd"] for x in rows),"tx_count":len({x["tx_hash"] for x in rows}),"evidence_grade":"链上已实现"} for p,rows in sorted(pool_groups.items(),key=lambda kv:sum(x["usd"] for x in kv[1]),reverse=True)[:20]],"pool_count":len(pools),
            "reachability_criteria":{"QUOTED":"精确报价成功","HOOK_REVERT":"报价失败且 revert.hook_address 指向此 hook","CALLER_DEPENDENT":"仅有 ERROR/REVERT/STALE 等非 hook 拒绝状态，或无可用报价证据"},
            "realized_evidence":"CONFIRMED + CONFIRMED_SINK only; confirmed_usd allocated equally across hooked pools in each transaction; lower-bound attribution basis, not pool-local PnL; rollup tx_count counts unique transaction hashes"}


def parse_args(argv=None):
    p=argparse.ArgumentParser(description="Offline V4 hook census")
    p.add_argument("--registry",type=Path,required=True); p.add_argument("--shards",type=Path)
    p.add_argument("--attribution",type=Path,action="append",required=True); p.add_argument("--onchain-quotes",type=Path)
    p.add_argument("--txmeta",type=Path); p.add_argument("--code-cache",type=Path)
    p.add_argument("--rpc"); p.add_argument("--max-rps",type=float,default=5)
    p.add_argument("--hooks-from-attribution", dest="hooks_from_attribution", action="store_true", default=True)
    p.add_argument("--all-registry-hooks", dest="hooks_from_attribution", action="store_false")
    p.add_argument("--pool-manager"); p.add_argument("--token-prices",type=Path,help="JSON map token -> {decimals, price_usd}")
    p.add_argument("--trace-sample",type=int,default=0); p.add_argument("--out",type=Path,required=True)
    p.add_argument("--window-hours",type=float,help="observed window duration; omitted means $/h is null")
    p.add_argument("--pause-file",type=Path); p.add_argument("--stop-file",type=Path)
    return p.parse_args(argv)


def main(argv=None):
    a=parse_args(argv); reg=load_registry(a.registry); shards=read_records(a.shards)
    attrs=[]
    for attribution_path in a.attribution: attrs.extend(read_records(attribution_path))
    quotes=read_records(a.onchain_quotes)
    code={}
    registry_hooks={str(x.get("hooks") or x.get("hook")).lower() for x in reg.values()}
    attr_pool_ids={str(pool).lower() for tx in attrs for pool in tx.get("pools",[])}
    hooks=({str(reg[p].get("hooks") or reg[p].get("hook")).lower() for p in attr_pool_ids if p in reg}
           if a.hooks_from_attribution else registry_hooks)
    hooks.discard("none")
    if a.max_rps <= 0 or a.max_rps > 25: raise ValueError("max-rps must be in (0, 25]")
    rpc_client = gate = None
    if a.rpc:
        rpc_client, gate = make_hook_pacer(a.rpc,a.max_rps,a.pause_file,a.stop_file)
    calls=0
    if a.rpc and a.code_cache:
        code=bytecode_probe(a.rpc,hooks,a.code_cache,a.max_rps,call=rpc_client.call,gate=gate)
        calls=bytecode_probe.last_call_count
    result=analyze(reg,shards,attrs,quotes,code,a.window_hours)
    prices=json.loads(a.token_prices.read_text()) if a.token_prices else None
    result["delta_reconciliation"]=(receipt_reconciliation(shards,read_records(a.txmeta),attrs,reg,a.pool_manager,prices)
                                     if a.txmeta and a.pool_manager else {"status":"NOT_RUN","reason":"requires --txmeta and --pool-manager"})
    if a.trace_sample:
        hashes=[str(t.get("tx_hash") or t.get("hash")) for t in attrs
                if (t.get("validation") or {}).get("status") in {"CONFIRMED","CONFIRMED_SINK"} and (t.get("tx_hash") or t.get("hash"))]
        result["debug_trace"]=debug_trace_probe(a.rpc,hashes,a.trace_sample,call=rpc_client.call,max_rps=a.max_rps,gate=gate) if a.rpc else debug_trace_result(a.trace_sample)
    a.out.parent.mkdir(parents=True,exist_ok=True); a.out.write_text(json.dumps(result,indent=2,sort_keys=True)+"\n")
    print(f"hooks={len(result['ranked_hooks'])} getCode_calls={calls} top_pools={len(result['top20_pools'])} output={a.out}")
    return 0


if __name__ == "__main__": raise SystemExit(main())
