#!/usr/bin/env python3
"""launch_redo.py - Base new-pool launch-window cyclic-arbitrage measurement (read-only research).

Every number in the report must come from a real RPC response or a local real data file produced here.
Stages (run one at a time, each resumable via on-disk caches):
  probe      endpoint capability probe (archive eth_call, getLogs range, receipts)
  verify     topic0 / data-layout verification against one real log per factory
  factories  scan factory creation events for the window  -> raw/pools_all.jsonl
  count      per-candidate-pool 0-6h swap counts          -> new_pools.jsonl
  top        select top-50, fetch 0-6h and 24-30h swap logs -> top_pools.json
  receipts   receipts of every tx touching the top pools
  classify   cyclic detection with d2_census.analyze      -> launch_rows.jsonl
  refs       reference pool selection (deepest same-pair pool existing at creation-1)
  spread     eth_call price sampling + episode verification -> spread_samples.jsonl
  summary    aggregate -> summary.json
Detector reuse: d2_census.analyze / SWAP_TOPICS / LP_OP_TOPICS / analyze_trigger_swaps / percentiles / share.
"""
from __future__ import annotations

import argparse
import collections
import concurrent.futures as cf
import datetime as dt
import gzip
import json
import os
import statistics
import sys
import threading
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(1, str(HERE.parent))  # local copy: d2_census.py lives one level up
import d2_census as D  # noqa: E402  (verified identical to the census detector, see report)
import rpclib  # noqa: E402
from rpclib import Rpc, RpcError, RpcExec, RpcBadParams  # noqa: E402

RAW = HERE / "raw"
RAW.mkdir(exist_ok=True)
STAGES: dict = {}
SET = "A"      # A = spec set (top-50 by swaps); S = spread-universe set; B = cross-pool multi-leg census


def sfn(name, base=None):
    """set-specific output file name: set A keeps the plain name, other sets get a _<SET> suffix."""
    base = base or HERE
    if SET == "A":
        return base / name
    stem, _, ext = name.rpartition(".")
    return base / f"{stem}_{SET}.{ext}"

WETH = "0x4200000000000000000000000000000000000006"
USDC = "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913"
CBBTC = "0xcbb7c0000ab88b473b1f5afd9ef808440eed33bf"
NATIVE = "0x0000000000000000000000000000000000000000"
QUOTES = {WETH, USDC, CBBTC}
ROUTABLE = QUOTES | {NATIVE}  # native ETH only appears as a Uniswap V4 currency
POOLMGR = "0x498581ff718922c3f8e6a244956af099b2652b2b"

FACTORIES = {
    "uniswap_v3": ("0x33128a8fC17869897dcE68Ed026d694621f6FDfD", "PoolCreated(address,address,uint24,int24,address)"),
    "uniswap_v2": ("0x8909Dc15e40173Ff4699343b6eB8132c65e18eC6", "PairCreated(address,address,address,uint256)"),
    "aerodrome_v1": ("0x420DD381b31aEf6683db6B902084cB0FFECe40Da", "PoolCreated(address,address,bool,address,uint256)"),
    "slipstream": ("0x5e7BB104d84c7CB9B682AaC2F3d509f5F406809A", "PoolCreated(address,address,int24,address)"),
    "pancake_v3": ("0x0BFbCF9fa4f9C56B0F40a671Ad40E0805A091865", "PoolCreated(address,address,uint24,int24,address)"),
    "uniswap_v4": ("0x498581fF718922c3f8e6A244956aF099B2652b2b",
                   "Initialize(bytes32,address,address,uint24,int24,address,uint160,int24)"),
}
FACTORY_TOPIC = {k: D.topic(v[1]) for k, v in FACTORIES.items()}

# swap topics per pool kind (from d2_census.SWAP_SIGS, the validated detector set)
KIND_SWAP_KEY = {"uniswap_v3": "v3like", "slipstream": "v3like", "pancake_v3": "v3like_pancake",
                 "uniswap_v2": "uniswapv2", "aerodrome_v1": "solidly", "uniswap_v4": "uniswapv4"}
SWAP_T = {k: D.topic(D.SWAP_SIGS[v]) for k, v in KIND_SWAP_KEY.items()}
ALL_POOL_SWAP_TOPICS = sorted({SWAP_T[k] for k in SWAP_T if k != "uniswap_v4"})
V4_SWAP_TOPIC = SWAP_T["uniswap_v4"]

W06 = 10800          # 6h at 2s blocks
W24 = 43200
W30 = 54000
UA_LLAMA = "mev-research-d2launch/1.0"


def now_iso():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def P(*a):
    print(f"[{dt.datetime.now(dt.timezone.utc).strftime('%H:%M:%S')}]", *a, flush=True)


def hxi(x):
    return D.hx(x)


class Cache:
    """append-only jsonl key/value cache (gzip not used for the index; values are compact JSON)."""

    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()
        self.d = {}
        if path.exists():
            with path.open("r", encoding="utf-8") as fh:
                for ln in fh:
                    try:
                        r = json.loads(ln)
                        self.d[r["k"]] = r["v"]
                    except Exception:
                        pass
        self.fh = open(path, "a", buffering=1, encoding="utf-8")

    def get(self, k):
        return self.d.get(k)

    def has(self, k):
        return k in self.d

    def put(self, k, v):
        with self.lock:
            if k in self.d:
                return
            self.d[k] = v
            self.fh.write(json.dumps({"k": k, "v": v}, separators=(",", ":")) + "\n")


def wjson(path: Path, obj):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, default=str))
    os.replace(tmp, path)


# ----------------------------------------------------------------------------- stage: probe
def stage_probe(rpc: Rpc, a):
    out = {"t": now_iso(), "endpoints": {}}
    # the tx used for receipt probes is a real cyclic arb from the census windows (50-70 txs/block ok)
    probe_tx = "0x9b88eb5d5f230e445572e851696d348aaf4fc4209b213dc8de884ec2e2ccf560"
    probe_blk = 52771326
    head = None
    for e in rpc.eps:
        r = {}
        only = {e.alias}

        def trycall(name, method, params, archive=False):
            t0 = time.time()
            try:
                res, _ = rpc.call(method, params, archive=archive, only=only, max_attempts=3)
                r[name] = {"ok": True, "ms": round((time.time() - t0) * 1000), "size": len(json.dumps(res)) if res is not None else 0,
                           "res": (res if isinstance(res, (str, int)) and len(str(res)) < 80 else None)}
                return res
            except RpcExec as ex:
                r[name] = {"ok": False, "exec": str(ex)[:150]}
            except RpcError as ex:
                r[name] = {"ok": False, "err": str(ex)[:200]}
            return None

        bn = trycall("blockNumber", "eth_blockNumber", [])
        if bn and head is None:
            head = int(bn, 16)
        h = int(bn, 16) if bn else (head or 52833000)
        old = h - 291600
        trycall("call_latest_usdc_totalSupply", "eth_call", [{"to": "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913", "data": "0x18160ddd"}, "latest"])
        trycall("call_7d_old_usdc_totalSupply", "eth_call", [{"to": "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913", "data": "0x18160ddd"}, hex(old)], archive=True)
        trycall("call_14d_old_usdc_totalSupply", "eth_call", [{"to": "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913", "data": "0x18160ddd"}, hex(h - 583200)], archive=True)
        flt = {"fromBlock": hex(old), "toBlock": hex(old + 1999), "address": FACTORIES["uniswap_v3"][0],
               "topics": [FACTORY_TOPIC["uniswap_v3"]]}
        res = trycall("getLogs_2000_7d_old_univ3factory", "eth_getLogs", [flt])
        if res is not None:
            r["getLogs_2000_7d_old_univ3factory"]["n_logs"] = len(res)
        flt2 = dict(flt)
        flt2["toBlock"] = hex(old + 9999)
        res = trycall("getLogs_10000_7d_old_univ3factory", "eth_getLogs", [flt2])
        if res is not None:
            r["getLogs_10000_7d_old_univ3factory"]["n_logs"] = len(res)
        trycall("getBlockByNumber_old", "eth_getBlockByNumber", [hex(old), False])
        rc = trycall("getTransactionReceipt", "eth_getTransactionReceipt", [probe_tx])
        if rc:
            r["getTransactionReceipt"]["nlogs"] = len(rc.get("logs", []))
        rcs = trycall("getBlockReceipts", "eth_getBlockReceipts", [hex(probe_blk)])
        if rcs:
            r["getBlockReceipts"]["n_receipts"] = len(rcs)
        trycall("getTransactionByHash", "eth_getTransactionByHash", [probe_tx])
        out["endpoints"][e.alias] = r
        P("probed", e.alias, {k: (v.get("ok"), v.get("err") or v.get("exec")) for k, v in r.items()})
    out["head_seen"] = head
    out["rpc_summary"] = rpc.summary()
    wjson(HERE / "probe.json", out)


# ----------------------------------------------------------------------------- helpers
def utc_ts(y, mo, d, h=0):
    return int(dt.datetime(y, mo, d, h, tzinfo=dt.timezone.utc).timestamp())


T_START = utc_ts(2026, 10, 12, 0)   # window start  2026-10-12 00:00:00Z
T_END = utc_ts(2026, 10, 18, 18)    # window end    2026-10-18 18:00:00Z


def block_header(rpc, n, cache=None):
    k = f"hdr:{n}"
    if cache is not None and cache.has(k):
        return cache.get(k)
    r, _ = rpc.call_nonnull("eth_getBlockByNumber", [hex(n), False])
    h = {"number": hxi(r["number"]), "timestamp": hxi(r["timestamp"]), "baseFeePerGas": hxi(r.get("baseFeePerGas", "0x0"))}
    if cache is not None:
        cache.put(k, h)
    return h


def find_block_ge(rpc, target_ts, guess, cache):
    """first block whose timestamp >= target_ts (Base: 2 s blocks, converges in a few header reads)."""
    g = guess
    for _ in range(12):
        h = block_header(rpc, g, cache)
        if h["timestamp"] >= target_ts:
            prev = block_header(rpc, g - 1, cache)
            if prev["timestamp"] < target_ts:
                return g, h
            g -= max(1, (h["timestamp"] - target_ts) // 2)
        else:
            g += max(1, (target_ts - h["timestamp"]) // 2)
    raise RpcError("block search did not converge")


def get_window(rpc):
    f = HERE / "window.json"
    if f.exists():
        return json.loads(f.read_text())
    cache = Cache(RAW / "headers.jsonl")
    # anchor: windows.json (prior real census file) says block 52620126 had ts 1792029600 (2026-10-15T02:00Z)
    anchor_b, anchor_t = 52620126, 1792029600
    g0 = anchor_b + (T_START - anchor_t) // 2
    b0, h0 = find_block_ge(rpc, T_START, g0, cache)
    g1 = anchor_b + (T_END - anchor_t) // 2
    b1, h1 = find_block_ge(rpc, T_END + 1, g1, cache)
    b1 -= 1                                    # last block with ts <= T_END
    h1 = block_header(rpc, b1, cache)
    head_r, _ = rpc.call("eth_blockNumber", [])
    head = hxi(head_r)
    hh = block_header(rpc, head, cache)
    w = {"B0": b0, "ts_B0": h0["timestamp"], "utc_B0": D.utc(h0["timestamp"]),
         "B1": b1, "ts_B1": h1["timestamp"], "utc_B1": D.utc(h1["timestamp"]),
         "head": head, "ts_head": hh["timestamp"], "utc_head": D.utc(hh["timestamp"]),
         "blocks": b1 - b0 + 1}
    wjson(f, w)
    return w


def pad32(x: int) -> str:
    return f"{x:064x}"


def sel(sig: str) -> str:
    return D.topic(sig)[:10]


def word(data: str, i: int) -> str:
    return data[2 + 64 * i: 2 + 64 * (i + 1)]


def w2addr(w: str) -> str:
    return "0x" + w[-40:].lower()


def sint(w: str, bits=256) -> int:
    v = int(w, 16)
    return v - (1 << bits) if v >= 1 << (bits - 1) else v


def parse_factory_log(kind: str, l: dict) -> dict:
    t, data = l["topics"], l["data"]
    base = {"kind": kind, "factory": FACTORIES[kind][0].lower(), "creation_block": hxi(l["blockNumber"]),
            "creation_tx": l["transactionHash"], "creation_log_index": hxi(l["logIndex"])}
    if kind in ("uniswap_v3", "pancake_v3"):
        return {**base, "pool": w2addr(word(data, 1)), "token0": addr_t(t[1]), "token1": addr_t(t[2]),
                "fee": int(t[3], 16), "tick_spacing": sint(word(data, 0), 256)}
    if kind == "slipstream":
        return {**base, "pool": w2addr(word(data, 0)), "token0": addr_t(t[1]), "token1": addr_t(t[2]),
                "tick_spacing": sint(t[3][2:], 256)}
    if kind == "uniswap_v2":
        return {**base, "pool": w2addr(word(data, 0)), "token0": addr_t(t[1]), "token1": addr_t(t[2])}
    if kind == "aerodrome_v1":
        return {**base, "pool": w2addr(word(data, 0)), "token0": addr_t(t[1]), "token1": addr_t(t[2]),
                "stable": bool(int(t[3], 16))}
    if kind == "uniswap_v4":
        return {**base, "pool": t[1].lower(), "pool_id": t[1].lower(), "token0": addr_t(t[2]), "token1": addr_t(t[3]),
                "fee": int(word(data, 0), 16), "tick_spacing": sint(word(data, 1), 256), "hooks": w2addr(word(data, 2)),
                "init_sqrtPriceX96": str(int(word(data, 3), 16)), "init_tick": sint(word(data, 4), 256)}
    raise ValueError(kind)


def addr_t(topic_hex: str) -> str:
    return "0x" + topic_hex[-40:].lower()


def pool_key(p: dict) -> str:
    return p["pool"]


def swap_flt(p_list: list[dict], kind_group: str):
    """filter for a batch of pools of the same group ('std' = own-address pools, 'v4' = PoolManager ids)."""
    if kind_group == "v4":
        return {"address": FACTORIES["uniswap_v4"][0], "topics": [V4_SWAP_TOPIC, [p["pool_id"] for p in p_list]]}
    return {"address": [p["pool"] for p in p_list], "topics": [ALL_POOL_SWAP_TOPICS]}


# ----------------------------------------------------------------------------- stage: verify
def stage_verify(rpc: Rpc, a):
    w = get_window(rpc)
    out = {"t": now_iso(), "window": w, "factories": {}}
    for kind, (addr, sig) in FACTORIES.items():
        rec = {"address": addr, "signature": sig, "computed_topic0": FACTORY_TOPIC[kind]}
        found = None
        if kind != "uniswap_v4":
            # independent check: fetch factory logs WITHOUT a topic filter, walk back from the window end until one appears
            hi = w["B1"]
            for step in range(30):
                lo = hi - 1999
                logs = rpc.get_logs(lo, hi, {"address": addr})
                if logs:
                    found = logs[-1]
                    rec["scanned_chunks_without_topic_filter"] = step + 1
                    break
                hi = lo - 1
        else:
            hi = w["B1"]
            for step in range(30):
                lo = hi - 1999
                logs = rpc.get_logs(lo, hi, {"address": addr, "topics": [FACTORY_TOPIC[kind]]})
                if logs:
                    found = logs[-1]
                    rec["note"] = "V4 PoolManager emits many event types; topic0 checked via PoolId recomputation + slot0 instead"
                    break
                hi = lo - 1
        if not found:
            rec["verdict"] = "NO_LOG_FOUND"
            out["factories"][kind] = rec
            continue
        rec["real_log"] = found
        rec["topic0_in_real_log"] = found["topics"][0]
        rec["topic0_matches_computed"] = found["topics"][0].lower() == FACTORY_TOPIC[kind]
        parsed = parse_factory_log(kind, found)
        rec["parsed"] = parsed
        if kind != "uniswap_v4":
            res = rpc.eth_call(parsed["pool"], sel("factory()"), "latest", archive=False)
            rec["pool_factory_call"] = res
            rec["pool_factory_equals_factory"] = w2addr(res[2:66]) == addr.lower()
            t0 = rpc.eth_call(parsed["pool"], sel("token0()"), "latest", archive=False)
            t1 = rpc.eth_call(parsed["pool"], sel("token1()"), "latest", archive=False)
            rec["pool_token0_call"], rec["pool_token1_call"] = t0, t1
            rec["tokens_match_event"] = (w2addr(t0[2:66]) == parsed["token0"] and w2addr(t1[2:66]) == parsed["token1"])
            rec["verdict"] = "PASS" if (rec["topic0_matches_computed"] and rec["pool_factory_equals_factory"] and rec["tokens_match_event"]) else "FAIL"
        else:
            d = lambda x: x[2:].rjust(64, "0")
            fee_w = pad32(parsed["fee"])
            ts_w = pad32(parsed["tick_spacing"] & ((1 << 256) - 1))
            enc = d(parsed["token0"]) + d(parsed["token1"]) + fee_w + ts_w + d(parsed["hooks"])
            pid = "0x" + D.keccak256(bytes.fromhex(enc)).hex()
            rec["recomputed_pool_id"] = pid
            rec["pool_id_matches"] = pid == parsed["pool_id"]
            slot = D.keccak256(bytes.fromhex(parsed["pool_id"][2:] + pad32(6)))
            rec["extsload_slot"] = "0x" + slot.hex()
            blk = parsed["creation_block"]
            res = rpc.eth_call(FACTORIES[kind][0], sel("extsload(bytes32)") + slot.hex(), blk, archive=True)
            rec["extsload_slot0_at_creation_block"] = res
            sq = int(res, 16) & ((1 << 160) - 1)
            rec["slot0_sqrtPriceX96"] = str(sq)
            rec["init_event_sqrtPriceX96"] = parsed["init_sqrtPriceX96"]
            rec["slot0_matches_init"] = (str(sq) == parsed["init_sqrtPriceX96"])
            rec["verdict"] = "PASS" if (rec["pool_id_matches"] and rec["slot0_matches_init"]) else "CHECK"
        out["factories"][kind] = rec
        P("verify", kind, rec["verdict"])
    wjson(HERE / "topic_verification.json", out)


STAGES["verify"] = stage_verify


# ----------------------------------------------------------------------------- stage: factories
def stage_factories(rpc: Rpc, a):
    """one combined eth_getLogs per chunk: address = all 6 factories/PoolManager, topic0 = OR of their creation topics."""
    w = get_window(rpc)
    cache = Cache(RAW / "factory_chunks.jsonl")
    addrs = [v[0] for v in FACTORIES.values()]
    topics0 = sorted(set(FACTORY_TOPIC.values()))
    tasks = []
    s = w["B0"]
    while s <= w["B1"]:
        tasks.append((s, min(s + 1999, w["B1"])))
        s += 2000
    P("factory chunk tasks", len(tasks), "(combined filter: 6 addresses, topics", len(topics0), ")")
    done = [0]

    def work(t):
        lo, hi = t
        k = f"fac:{lo}:{hi}"
        if cache.has(k):
            return
        logs = rpc.get_logs(lo, hi, {"address": addrs, "topics": [topics0]})
        slim = [{"address": l["address"].lower(), "blockNumber": l["blockNumber"], "transactionHash": l["transactionHash"],
                 "logIndex": l["logIndex"], "topics": l["topics"], "data": l["data"]} for l in logs]
        cache.put(k, slim)
        done[0] += 1
        if done[0] % 25 == 0:
            P(f"factories {done[0]}/{len(tasks)} requests={rpc.n}")

    with cf.ThreadPoolExecutor(a.workers) as ex:
        list(ex.map(work, tasks))
    by_addr_topic = {(v[0].lower(), FACTORY_TOPIC[k]): k for k, v in FACTORIES.items()}
    pools, seen, ignored = [], set(), collections.Counter()
    for lo, hi in tasks:
        for l in cache.get(f"fac:{lo}:{hi}"):
            kind = by_addr_topic.get((l["address"], l["topics"][0].lower()))
            if kind is None:
                ignored[(l["address"], l["topics"][0])] += 1
                continue
            if hxi(l["blockNumber"]) < w["B0"] or hxi(l["blockNumber"]) > w["B1"]:
                continue
            p = parse_factory_log(kind, l)
            if (kind, p["pool"]) in seen:
                continue
            seen.add((kind, p["pool"]))
            pools.append(p)
    pools.sort(key=lambda p: (p["creation_block"], p["creation_log_index"]))
    with (RAW / "pools_all.jsonl").open("w") as fh:
        for p in pools:
            fh.write(json.dumps(p) + "\n")
    cnt = collections.Counter(p["kind"] for p in pools)
    routable = collections.Counter(p["kind"] for p in pools if p["token0"] in ROUTABLE or p["token1"] in ROUTABLE)
    P("pools by kind", dict(cnt), "routable", dict(routable), "ignored", dict(ignored))
    wjson(HERE / "factory_scan_summary.json", {"window": w, "pools_total": len(pools), "by_kind": dict(cnt),
                                              "routable_by_kind": dict(routable), "chunks": len(tasks),
                                              "ignored_other_logs": {f"{k[0]}:{k[1]}": v for k, v in ignored.items()}})


STAGES["factories"] = stage_factories


# ----------------------------------------------------------------------------- stage: count
BK = 2000
BATCH = 50


def load_pools():
    out = []
    with (RAW / "pools_all.jsonl").open() as fh:
        for ln in fh:
            out.append(json.loads(ln))
    return out


def is_cand(p):
    return p["token0"] in ROUTABLE or p["token1"] in ROUTABLE


def slim_log(l):
    return {"blockNumber": l["blockNumber"], "transactionHash": l["transactionHash"],
            "transactionIndex": l.get("transactionIndex"), "logIndex": l["logIndex"], "address": l["address"].lower(),
            "topics": l["topics"], "data": l["data"]}


def log_pool_key(l):
    """pool key of a swap log: pool address, or PoolManager pool id for V4"""
    if l["address"].lower() == POOLMGR:
        return l["topics"][1].lower()
    return l["address"].lower()


def stage_count(rpc: Rpc, a):
    """per-pool 0-6h swap counts. Tasks are 500-block getLogs chunks (the only getLogs-capable endpoint, pocket, caps at 500);
    each task filters on every candidate pool whose 0-6h window overlaps the chunk (address list / V4 pool-id topic list)."""
    import bisect
    w = get_window(rpc)
    pools = load_pools()
    cand = [p for p in pools if is_cand(p)]
    P("pools", len(pools), "routable candidates", len(cand))
    cand_sorted = sorted(cand, key=lambda p: p["creation_block"])
    cblocks = [p["creation_block"] for p in cand_sorted]
    CH = 500
    tasks = []
    lo = w["B0"]
    end = w["B1"] + W06 - 1
    while lo <= end:
        hi = min(lo + CH - 1, end)
        i0 = bisect.bisect_left(cblocks, lo - W06 + 1)
        i1 = bisect.bisect_right(cblocks, hi)
        act = cand_sorted[i0:i1]
        for grp, lim in (("std", 20), ("v4", 400)):
            pl = [p for p in act if (p["kind"] == "uniswap_v4") == (grp == "v4")]
            for bi in range(0, len(pl), lim):
                tasks.append((lo, hi, grp, bi, pl[bi:bi + lim]))
        lo = hi + 1
    P("count tasks", len(tasks))
    cache = Cache(RAW / "count_chunks.jsonl")
    done = [0]

    def work(t):
        lo, hi, grp, bi, batch = t
        k = f"cnt2:{lo}:{hi}:{grp}:{bi}"
        if cache.has(k):
            return
        def fetch_batch(bt):
            try:
                return rpc.get_logs(lo, hi, swap_flt(bt, grp), chunk=CH)
            except RpcBadParams:
                if len(bt) == 1:
                    raise
                h = len(bt) // 2           # endpoint rejects some multi-address bodies: split the pool list, union the results
                return fetch_batch(bt[:h]) + fetch_batch(bt[h:])

        logs = fetch_batch(batch)
        win = {p["pool"]: (p["creation_block"], p["creation_block"] + W06 - 1) for p in batch}
        keep = []
        for l in logs:
            pk = log_pool_key(l)
            if pk in win and win[pk][0] <= hxi(l["blockNumber"]) <= win[pk][1]:
                keep.append(slim_log(l))
        cache.put(k, keep)
        done[0] += 1
        if done[0] % 50 == 0:
            P(f"count {done[0]}/{len(tasks)} requests={rpc.n}")

    with cf.ThreadPoolExecutor(a.workers) as ex:
        list(ex.map(work, tasks))
    logs_by_pool = collections.defaultdict(dict)
    for (lo, hi, grp, bi, batch) in tasks:
        for l in cache.get(f"cnt2:{lo}:{hi}:{grp}:{bi}"):
            logs_by_pool[log_pool_key(l)][(l["transactionHash"], l["logIndex"])] = l
    rows = []
    for p in cand:
        ls = list(logs_by_pool.get(p["pool"], {}).values())
        rows.append({**p, "swaps_0_6h": len(ls), "swap_txs_0_6h": len({l["transactionHash"] for l in ls}),
                     "quote_tokens": sorted({t for t in (p["token0"], p["token1"]) if t in ROUTABLE})})
    with (HERE / "new_pools.jsonl").open("w") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")
    rows_sorted = sorted(rows, key=lambda r: (-r["swaps_0_6h"], r["creation_block"]))
    top = [r for r in rows_sorted if r["swaps_0_6h"] > 0][:50]
    w1 = {r["pool"]: sorted(logs_by_pool[r["pool"]].values(), key=lambda l: (hxi(l["blockNumber"]), hxi(l["logIndex"])))
          for r in top}
    wjson(sfn("toplogs_w1.json", RAW), w1)
    wjson(sfn("top_pools.json"), {"selection_rule": "top 50 by swaps in [creation_block, creation_block+10799] (0-6h at 2s/block); ties by earlier creation",
                                    "pools_scanned": len(pools), "routable_candidates": len(cand),
                                    "candidates_with_any_swap": sum(1 for r in rows if r["swaps_0_6h"] > 0),
                                    "pools": top})
    P("top50 swap counts", [r["swaps_0_6h"] for r in top])


STAGES["count"] = stage_count


# ----------------------------------------------------------------------------- stage: top (24-30h logs)
def stage_top(rpc: Rpc, a):
    tp = json.loads((sfn("top_pools.json")).read_text())
    w = get_window(rpc)
    pools = tp["pools"]
    cache = Cache(RAW / "top_w2_chunks.jsonl")
    tasks = []
    for p in pools:
        lo = p["creation_block"] + W24
        hi = p["creation_block"] + W30 - 1
        if hi > w["head"] - 20:
            p["w2_unavailable_head"] = True
            continue
        s_ = lo
        while s_ <= hi:
            tasks.append((p, s_, min(s_ + 1999, hi)))
            s_ += 2000

    def work(t):
        p, lo, hi = t
        k = f"w2:{p['pool']}:{lo}:{hi}"
        if cache.has(k):
            return
        grp = "v4" if p["kind"] == "uniswap_v4" else "std"
        logs = rpc.get_logs(lo, hi, swap_flt([p], grp))
        keep = [slim_log(l) for l in logs if log_pool_key(l) == p["pool"]]
        cache.put(k, keep)

    P("top w2 tasks", len(tasks))
    with cf.ThreadPoolExecutor(a.workers) as ex:
        list(ex.map(work, tasks))
    w2 = {}
    for p in pools:
        if p.get("w2_unavailable_head"):
            continue
        ls = {}
        lo0, hi0 = p["creation_block"] + W24, p["creation_block"] + W30 - 1
        s_ = lo0
        while s_ <= hi0:
            for l in cache.get(f"w2:{p['pool']}:{s_}:{min(s_ + 1999, hi0)}"):
                ls[(l["transactionHash"], l["logIndex"])] = l
            s_ += 2000
        w2[p["pool"]] = sorted(ls.values(), key=lambda l: (hxi(l["blockNumber"]), hxi(l["logIndex"])))
        p["swaps_24_30h"] = len(w2[p["pool"]])
        p["swap_txs_24_30h"] = len({l["transactionHash"] for l in w2[p["pool"]]})
    wjson(sfn("toplogs_w2.json", RAW), w2)
    w1 = json.loads((sfn("toplogs_w1.json", RAW)).read_text())
    for p in pools:
        p["swap_txs_0_6h"] = len({l["transactionHash"] for l in w1[p["pool"]]})
    tp["pools"] = pools
    tp["w2_done"] = True
    wjson(sfn("top_pools.json"), tp)
    P("w2 counts", [p.get("swaps_24_30h") for p in pools])


STAGES["top"] = stage_top


# ----------------------------------------------------------------------------- prices (DefiLlama, hourly cache)
class Prices:
    """token USD price at hour granularity from coins.llama.fi (same source as d2_census.llama_prices)."""

    def __init__(self, rpc: Rpc):
        self.rpc = rpc
        self.cache = Cache(RAW / "prices.jsonl")
        self.lock = threading.Lock()
        self.last = 0.0

    def _fetch(self, hour_ts, tokens):
        keys = []
        for t in tokens:
            keys.append(("coingecko:ethereum", t) if t == "__native__" else (f"base:{t}", t))
        for i in range(0, len(keys), 40):
            part = keys[i:i + 40]
            url = f"https://coins.llama.fi/prices/historical/{hour_ts}/" + ",".join(k for k, _ in part)
            with self.lock:
                d = 1.3 - (time.time() - self.last)
                if d > 0:
                    time.sleep(d)
                self.last = time.time()
            t0 = time.time()
            try:
                req = urllib.request.Request(url, headers={"User-Agent": rpclib.UA})
                with urllib.request.urlopen(req, timeout=30) as r:
                    res = json.loads(r.read().decode("utf-8")).get("coins", {})
                self.rpc.log("llama", "coins.llama.fi", "prices/historical", "ok", 200, (time.time() - t0) * 1000, [hour_ts, len(part)])
            except Exception as e:
                self.rpc.log("llama", "coins.llama.fi", "prices/historical", "error", None, (time.time() - t0) * 1000, [hour_ts, len(part)], repr(e)[:100])
                continue                      # not cached -> retried by a later run; this run treats as unpriced
            for k, t in part:
                v = res.get(k)
                self.cache.put(f"{hour_ts}:{t}", {"price": v["price"], "decimals": v.get("decimals"), "symbol": v.get("symbol")} if v and v.get("price") is not None else None)

    def prefetch(self, items):
        """items: iterable of (ts, token). Fetches missing (hour, token) pairs grouped by hour."""
        need = collections.defaultdict(set)
        for ts, t in items:
            h = ts // 3600 * 3600
            if not self.cache.has(f"{h}:{t}"):
                need[h].add(t)
        for h in sorted(need):
            self._fetch(h, sorted(need[h]))

    def get(self, ts, token):
        return self.cache.get(f"{ts // 3600 * 3600}:{token}")


# ----------------------------------------------------------------------------- ABI helpers + Multicall3
MC3 = "0xcA11bde05977b3631167028862bE2a173976CA11"
SEL_AGG3 = sel("aggregate3((address,bool,bytes)[])")


def mc3_encode(calls):
    """calls: list of (target_address, calldata_hex_with_0x); allowFailure=true for every call."""
    n = len(calls)
    items = []
    for tgt, cd in calls:
        b = bytes.fromhex(cd[2:])
        pad = (-len(b)) % 32
        enc = bytes.fromhex(pad32(int(tgt, 16))) + bytes.fromhex(pad32(1)) + bytes.fromhex(pad32(96)) + \
            bytes.fromhex(pad32(len(b))) + b + b"\x00" * pad
        items.append(enc)
    offs, cur = [], n * 32
    for it in items:
        offs.append(cur)
        cur += len(it)
    body = bytes.fromhex(pad32(32)) + bytes.fromhex(pad32(n)) + b"".join(bytes.fromhex(pad32(o)) for o in offs) + b"".join(items)
    return SEL_AGG3 + body.hex()


def mc3_decode(res_hex):
    b = bytes.fromhex(res_hex[2:])
    base = int.from_bytes(b[0:32], "big")
    n = int.from_bytes(b[base:base + 32], "big")
    arr = base + 32
    out = []
    for i in range(n):
        off = int.from_bytes(b[arr + 32 * i: arr + 32 * i + 32], "big")
        t = arr + off
        ok = int.from_bytes(b[t:t + 32], "big") != 0
        boff = int.from_bytes(b[t + 32:t + 64], "big")
        blen = int.from_bytes(b[t + boff: t + boff + 32], "big")
        out.append((ok, "0x" + b[t + boff + 32: t + boff + 32 + blen].hex()))
    return out


def mc3_call(rpc: Rpc, calls, block):
    blk = block if isinstance(block, str) else hex(block)
    res, ep = rpc.call("eth_call", [{"to": MC3, "data": mc3_encode(calls)}, blk], archive=(block != "latest"))
    return mc3_decode(res), ep.alias


# ----------------------------------------------------------------------------- stage: receipts
def slim_receipt(r):
    return {"transactionHash": r["transactionHash"].lower(), "blockNumber": hxi(r["blockNumber"]),
            "transactionIndex": hxi(r["transactionIndex"]), "from": r["from"].lower(), "to": (r.get("to") or "").lower() or None,
            "status": r.get("status"), "gasUsed": r.get("gasUsed"), "effectiveGasPrice": r.get("effectiveGasPrice"),
            "l1Fee": r.get("l1Fee"),
            "logs": [{"address": l["address"].lower(), "topics": l["topics"], "data": l["data"], "logIndex": l.get("logIndex")}
                     for l in r.get("logs", [])]}


def swap_logs_of(rc):
    return [l for l in rc.get("logs", []) if l.get("topics") and l["topics"][0] in D.SWAP_TOPICS]


def pool_key_of_swaplog(l):
    return l["topics"][1].lower() if D.SWAP_TOPICS[l["topics"][0]] == "uniswapv4" else l["address"].lower()


def block_summary(block, rcs):
    """compact per-block swap summary from the block's full receipt list (all txs)."""
    out = []
    for r in rcs:
        ls = swap_logs_of(r)
        if not ls:
            continue
        cyc = False
        if len(ls) >= 2 and r.get("status") in ("0x1", 1) and r.get("to"):
            cyc = bool(D.analyze(r, ls)["cyclic"])
        out.append({"i": r["transactionIndex"], "h": r["transactionHash"], "from": r["from"], "to": r.get("to"),
                    "sw": sorted({pool_key_of_swaplog(l) for l in ls}), "cyc": cyc})
    return {"block": block, "txs": out}


class ReceiptStore:
    def __init__(self, rpc: Rpc):
        self.rpc = rpc
        self.rc: dict[str, dict] = {}
        self.bs: dict[int, dict] = {}
        self.lock = threading.Lock()
        self.rc_path = RAW / "receipts.jsonl"
        self.bs_path = RAW / "block_summaries.jsonl"
        if self.rc_path.exists():
            for ln in self.rc_path.open():
                try:
                    r = json.loads(ln)
                    self.rc[r["transactionHash"]] = r
                except Exception:
                    pass
        if self.bs_path.exists():
            for ln in self.bs_path.open():
                try:
                    r = json.loads(ln)
                    self.bs[r["block"]] = r
                except Exception:
                    pass
        self.rc_fh = open(self.rc_path, "a", buffering=1)
        self.bs_fh = open(self.bs_path, "a", buffering=1)

    def _save_rc(self, r):
        with self.lock:
            if r["transactionHash"] in self.rc:
                return
            self.rc[r["transactionHash"]] = r
            self.rc_fh.write(json.dumps(r, separators=(",", ":")) + "\n")

    def _save_bs(self, b):
        with self.lock:
            if b["block"] in self.bs:
                return
            self.bs[b["block"]] = b
            self.bs_fh.write(json.dumps(b, separators=(",", ":")) + "\n")

    def fetch_block(self, blk, want: set[str] | None):
        """eth_getBlockReceipts: store wanted receipts (None -> none) and the block summary."""
        res, _ = self.rpc.call_nonnull("eth_getBlockReceipts", [hex(blk)])
        slim = [slim_receipt(r) for r in res]
        for r in slim:
            if want and r["transactionHash"] in want:
                self._save_rc(r)
        self._save_bs(block_summary(blk, slim))

    null_count = collections.Counter()

    def fetch_tx(self, h):
        """a null receipt from one endpoint (pruned/lagging backend) is retried on the others; 3 nulls disable the method there."""
        excl: set[str] = set()
        for _ in range(len(self.rpc.eps) + 1):
            only = {e.alias for e in self.rpc.eps if e.alias not in excl and not e.dead and "eth_getTransactionReceipt" not in e.disabled}
            if not only:
                break
            res, ep = self.rpc.call("eth_getTransactionReceipt", [h], only=only)
            if res is not None:
                self._save_rc(slim_receipt(res))
                return
            self.null_count[ep.alias] += 1
            excl.add(ep.alias)
            if self.null_count[ep.alias] >= 3:
                ep.disabled.add("eth_getTransactionReceipt")
                self.rpc.save_state()
        raise RpcError(f"null receipt on every endpoint {h}")


def build_targets(cap: int | None):
    tp = json.loads((sfn("top_pools.json")).read_text())
    w1 = json.loads((sfn("toplogs_w1.json", RAW)).read_text())
    w2 = json.loads((sfn("toplogs_w2.json", RAW)).read_text()) if (sfn("toplogs_w2.json", RAW)).exists() else {}
    tx = {}
    slots = {}
    for p in tp["pools"]:
        for win, src in (("0-6h", w1), ("24-30h", w2)):
            ls = src.get(p["pool"])
            if ls is None:
                continue
            # distinct txs in on-chain order
            seen, order = set(), []
            for l in ls:
                h = l["transactionHash"].lower()
                if h not in seen:
                    seen.add(h)
                    order.append((hxi(l["blockNumber"]), hxi(l["transactionIndex"]), h))
            order.sort()
            n_all = len(order)
            if cap and n_all > cap:
                step = n_all / cap
                order = [order[int(i * step)] for i in range(cap)]
            slots[f"{p['pool']}|{win}"] = {"pool": p["pool"], "window": win, "txs_total": n_all, "txs_selected": len(order),
                                          "sampled": bool(cap and n_all > cap)}
            for b, i, h in order:
                tx.setdefault(h, {"block": b, "idx": i, "slots": []})["slots"].append([p["pool"], win])
    return tx, slots


def fetch_receipts_for(rpc: Rpc, a, tx):
    store = ReceiptStore(rpc)
    by_block = collections.defaultdict(list)
    for h, v in tx.items():
        by_block[v["block"]].append(h)
    todo = [(b, hs) for b, hs in sorted(by_block.items()) if any(h not in store.rc for h in hs)]
    P("targets tx", len(tx), "blocks", len(by_block), "todo blocks", len(todo))
    done = [0]

    def work(item):
        b, hs = item
        need = {h for h in hs if h not in store.rc}
        for h in need:          # per-tx receipts (small payload); block receipts are only fetched for cyclic txs in classify
            store.fetch_tx(h)
        done[0] += 1
        if done[0] % 200 == 0:
            P(f"receipts {done[0]}/{len(todo)} requests={rpc.n}")

    with cf.ThreadPoolExecutor(a.workers) as ex:
        list(ex.map(work, todo))
    P("receipts total", len(store.rc))


def stage_receipts(rpc: Rpc, a):
    tx, slots = build_targets(a.cap)
    wjson(sfn("targets.json"), {"cap_per_pool_window": a.cap, "n_tx": len(tx), "slots": slots})
    fetch_receipts_for(rpc, a, tx)


STAGES["receipts"] = stage_receipts


# ----------------------------------------------------------------------------- stage: classify
def stage_classify(rpc: Rpc, a):
    """cyclic-arb classification of every analysed tx, replicating d2_census.run_census post-processing."""
    tx, slots = build_targets(a.cap)
    tp = json.loads((sfn("top_pools.json")).read_text())
    created = {p["pool"]: p["creation_block"] for p in tp["pools"]}
    classify_targets(rpc, a, tx, slots, created)


def classify_targets(rpc: Rpc, a, tx, slots, created):
    store = ReceiptStore(rpc)
    near_miss = collections.Counter()
    failed = []
    cyc_pre = []
    for h, meta in tx.items():
        rc = store.rc.get(h)
        if rc is None:
            near_miss["receipt_missing"] += 1
            continue
        if rc.get("status") not in ("0x1", 1):
            failed.append(h)
            continue
        ls = swap_logs_of(rc)
        if len(ls) < 2:
            near_miss["single_swap_or_less"] += 1
            continue
        if not rc.get("to"):
            near_miss["contract_creation"] += 1
            continue
        an = D.analyze(rc, ls)
        if not an["cyclic"]:
            why = ("neg_token" if an["neg"] else "v4_unexplained" if an["v4_unexplained"] else
                   "venue_unbalanced" if an["venue_unbalanced"] else "positive_not_funded_by_venues" if an["pos"] else "no_positive")
            near_miss[why] += 1
            continue
        cyc_pre.append((h, rc, ls, an))
    P("analysed", len(tx), "cyclic pre-filter", len(cyc_pre), "failed", len(failed), dict(near_miss))

    # headers (baseFee + timestamp) for cyclic blocks
    hcache = Cache(RAW / "headers.jsonl")
    blocks = sorted({rc["blockNumber"] for _, rc, _, _ in cyc_pre})
    with cf.ThreadPoolExecutor(a.workers) as ex:
        list(ex.map(lambda b: block_header(rpc, b, hcache), blocks))
    # tx value (native-in filter, same as d2)
    tcache = Cache(RAW / "txvalue.jsonl")

    def get_val(h):
        if tcache.has(h):
            return
        r, _ = rpc.call_nonnull("eth_getTransactionByHash", [h])
        tcache.put(h, {"value": r.get("value", "0x0"), "transactionIndex": r.get("transactionIndex", "0x0")})

    with cf.ThreadPoolExecutor(a.workers) as ex:
        list(ex.map(get_val, [h for h, _, _, _ in cyc_pre]))
    native_in = [h for h, _, _, _ in cyc_pre if hxi(tcache.get(h)["value"]) > 0]
    cyc_pre = [c for c in cyc_pre if hxi(tcache.get(c[0])["value"]) == 0]
    P("native-in excluded", len(native_in), "cyclic kept", len(cyc_pre))

    # block-complete swap summaries for same-block trigger analysis (blocks of kept cyclic txs)
    cyc_blocks = sorted({rc["blockNumber"] for _, rc, _, _ in cyc_pre})
    need_b = [b for b in cyc_blocks if b not in store.bs]
    P("block summaries needed", len(need_b), "of", len(cyc_blocks))
    with cf.ThreadPoolExecutor(a.workers) as ex:
        list(ex.map(lambda b: store.fetch_block(b, None), need_b))

    # prices (hourly)
    items = []
    for h, rc, ls, an in cyc_pre:
        ts = hcache.get(f"hdr:{rc['blockNumber']}")["timestamp"]
        items.append((ts, "__native__"))
        for t in an["pos_swap"]:
            items.append((ts, t))
    pr = Prices(rpc)
    pr.prefetch(items)

    rows = []
    for h, rc, ls, an in cyc_pre:
        blk = rc["blockNumber"]
        hd = hcache.get(f"hdr:{blk}")
        base_fee = hd["baseFeePerGas"]
        gas_used = hxi(rc["gasUsed"])
        eff_price = hxi(rc["effectiveGasPrice"])
        l1_fee = hxi(rc.get("l1Fee") or "0x0")
        prio_wei = max(0, eff_price - base_fee) * gas_used
        gas_wei = gas_used * eff_price + l1_fee
        pools = sorted({(l["address"] + (":" + l["topics"][1] if D.SWAP_TOPICS[l["topics"][0]] in ("uniswapv4", "balancerv2") else "")) for l in ls})
        c = {"tx": h, "block": blk, "block_ts": hd["timestamp"], "from": rc["from"], "to": rc["to"],
             "transactionIndex": rc["transactionIndex"], "path_len": len(ls), "pools": pools,
             "types": [D.SWAP_TOPICS[l["topics"][0]] for l in ls], "pos": {k: str(v) for k, v in an["pos_swap"].items()},
             "gas_wei": gas_wei, "priority_fee_wei": prio_wei, "base_fee": base_fee, "gas_used": gas_used,
             "eff_price": eff_price, "l1_fee": l1_fee, "tx_index": hxi(tcache.get(h)["transactionIndex"])}
        nat = pr.get(hd["timestamp"], "__native__")
        nat_usd = nat["price"] if nat else None
        gross, priced, unp = 0.0, True, []
        for t, v in c["pos"].items():
            q = pr.get(hd["timestamp"], t)
            if q and q.get("decimals") is not None:
                gross += int(v) / 10 ** q["decimals"] * q["price"]
            else:
                priced = False
                unp.append(t)
        c["priced"] = bool(priced and nat_usd is not None)
        c["unpriced_tokens"] = unp
        c["gas_native"] = gas_wei / 1e18
        c["gas_usd"] = c["gas_native"] * nat_usd if nat_usd else None
        c["priority_fee_native"] = prio_wei / 1e18
        c["priority_fee_usd"] = c["priority_fee_native"] * nat_usd if nat_usd else None
        c["gross_usd"] = gross if c["priced"] else None
        c["net_usd"] = gross - c["gas_usd"] if c["priced"] else None
        c["lp_op"] = any(l.get("topics") and l["topics"][0] in D.LP_OP_TOPICS for l in rc["logs"])
        c["suspect"] = bool(c["priced"] and (gross > 50000.0 or c["lp_op"]))
        if c["priced"] and c["gross_usd"] and c["gross_usd"] > 0:
            c["priority_fee_ratio"] = c["priority_fee_usd"] / c["gross_usd"]
            c["total_fee_ratio"] = c["gas_usd"] / c["gross_usd"]
        else:
            c["priority_fee_ratio"] = c["total_fee_ratio"] = None
        # block-complete same-block trigger: earlier (lower tx index) NON-cyclic tx in the same block swapping on a path pool
        path_keys = {pool_key_of_swaplog(l) for l in ls}
        bs = store.bs[blk]["txs"]
        trig = [t for t in bs if t["i"] < c["tx_index"] and not t["cyc"] and t["h"] != h and path_keys & set(t["sw"])]
        if trig:
            lt = max(trig, key=lambda t: t["i"])
            c["same_block"], c["delta_index"], c["trigger_tx"] = True, c["tx_index"] - lt["i"], lt["h"]
        else:
            c["same_block"], c["delta_index"], c["trigger_tx"] = False, None, None
        c["launch_slots"] = [{"pool": pl, "window": win, "age_blocks": blk - created[pl]} for pl, win in tx[h]["slots"]]
        rows.append(c)
    rows.sort(key=lambda c: (c["block"], c["tx_index"]))
    with (sfn("launch_rows.jsonl")).open("w") as fh:
        for c in rows:
            fh.write(json.dumps(c) + "\n")
    wjson(sfn("classify_summary.json"), {"analysed_tx": len(tx), "failed_status_tx": len(failed), "near_miss": dict(near_miss),
                                           "cyclic_before_native_in_filter": len(cyc_pre) + len(native_in),
                                           "native_in_excluded": len(native_in), "cyclic_rows": len(rows),
                                           "priced": sum(1 for c in rows if c["priced"]),
                                           "suspect_excluded": sum(1 for c in rows if c["suspect"]),
                                           "unpriced": sum(1 for c in rows if not c["priced"]),
                                           "slots": slots, "cap": a.cap})
    P("rows", len(rows))


STAGES["classify"] = stage_classify


# ----------------------------------------------------------------------------- pair / price helpers
RANK = {CBBTC: 3, WETH: 2, USDC: 1}
V3LIKE = ("uniswap_v3", "slipstream", "pancake_v3")


def canon(a):
    return WETH if a == NATIVE else a


def base_quote(t0, t1):
    c0, c1 = canon(t0), canon(t1)
    q0, q1 = c0 in QUOTES, c1 in QUOTES
    if q0 and q1:
        return (c0, c1) if RANK[c0] > RANK[c1] else (c1, c0)
    if q0:
        return c1, c0
    return c0, c1


def dec_string(ret_hex):
    b = bytes.fromhex(ret_hex[2:])
    if len(b) == 32:
        return b.rstrip(b"\x00").decode("utf-8", "replace")
    off = int.from_bytes(b[0:32], "big")
    ln = int.from_bytes(b[off:off + 32], "big")
    return b[off + 32: off + 32 + ln].decode("utf-8", "replace")


def token_meta(rpc: Rpc, tokens):
    cache = Cache(RAW / "token_meta.jsonl")
    need = [t for t in tokens if t != NATIVE and not cache.has(t)]
    for i in range(0, len(need), 40):
        part = need[i:i + 40]
        calls = []
        for t in part:
            calls += [(t, sel("decimals()")), (t, sel("symbol()"))]
        res, alias = mc3_call(rpc, calls, "latest")
        for j, t in enumerate(part):
            (ok_d, rd), (ok_s, rs) = res[2 * j], res[2 * j + 1]
            cache.put(t, {"decimals": int(rd, 16) if ok_d and rd != "0x" else None,
                          "symbol": dec_string(rs) if ok_s and rs != "0x" else None, "raw_decimals": rd, "raw_symbol": rs,
                          "block": "latest", "endpoint": alias})
    out = {t: cache.get(t) for t in tokens if t != NATIVE}
    if NATIVE in tokens:
        out[NATIVE] = {"decimals": 18, "symbol": "ETH(native)"}
    return out


def v4_state_slot(pool_id):
    return D.keccak256(bytes.fromhex(pool_id[2:] + pad32(6)))


def price_calls(p):
    """sub-calls whose raw returns give the pool price at a block. list of (target, calldata)."""
    k = p["kind"]
    if k in V3LIKE:
        return [(p["pool"], sel("slot0()"))]
    if k in ("uniswap_v2", "aerodrome_v1"):
        return [(p["pool"], sel("getReserves()"))]
    if k == "uniswap_v4":
        return [(FACTORIES["uniswap_v4"][0], sel("extsload(bytes32)") + v4_state_slot(p["pool_id"]).hex())]
    raise ValueError(k)


def price_from_raw(p, rets, dmeta):
    """returns (quote_per_base price float or None, detail dict). rets: [(ok, hex)] for price_calls(p)."""
    ok, r = rets[0]
    if not ok or r == "0x":
        return None, {"err": "call failed/empty"}
    k = p["kind"]
    t0, t1 = p["token0"], p["token1"]
    d0, d1 = dmeta[t0]["decimals"], dmeta[t1]["decimals"]
    base, quote = base_quote(t0, t1)
    if k in V3LIKE or k == "uniswap_v4":
        sq = int(r[2:66], 16) if k in V3LIKE else int(r, 16) & ((1 << 160) - 1)
        if sq == 0:
            return None, {"err": "sqrtPriceX96=0"}
        ratio = (sq / 2 ** 96) ** 2
        det = {"sqrtPriceX96": str(sq)}
    else:
        r0, r1 = int(r[2:66], 16), int(r[66:130], 16)
        if r0 == 0 or r1 == 0:
            return None, {"err": "zero reserve", "reserve0": str(r0), "reserve1": str(r1)}
        ratio = r1 / r0
        det = {"reserve0": str(r0), "reserve1": str(r1)}
    p01 = ratio * 10 ** (d0 - d1)          # token1 per token0 (human units)
    price = p01 if canon(t0) == base else 1.0 / p01
    det["price_quote_per_base"] = price
    return price, det


# ----------------------------------------------------------------------------- stage: refs
def stage_refs(rpc: Rpc, a):
    tp = json.loads((sfn("top_pools.json")).read_text())
    allp = load_pools()
    fees_v3 = sorted({100, 500, 3000, 10000} | {p["fee"] for p in allp if p["kind"] == "uniswap_v3"})
    fees_pc = sorted({100, 500, 2500, 10000} | {p["fee"] for p in allp if p["kind"] == "pancake_v3"})
    ts_cl = sorted({1, 50, 100, 200, 2000} | {p["tick_spacing"] for p in allp if p["kind"] == "slipstream"})
    tokens = sorted({t for p in tp["pools"] for t in (p["token0"], p["token1"])} | QUOTES)
    dmeta = token_meta(rpc, tokens)
    wjson(HERE / "token_meta.json", dmeta)
    F = {k: v[0] for k, v in FACTORIES.items()}
    out = {}
    cache = Cache(RAW / "refs_cache.jsonl")
    for p in tp["pools"]:
        base, quote = base_quote(p["token0"], p["token1"])
        blk = p["creation_block"] - 1
        k = f"enum:{p['pool']}"
        if not cache.has(k):
            calls, meta = [], []
            for f in fees_v3:
                calls.append((F["uniswap_v3"], sel("getPool(address,address,uint24)") + pad32(int(base, 16)) + pad32(int(quote, 16)) + pad32(f)))
                meta.append(("uniswap_v3", {"fee": f}))
            for f in fees_pc:
                calls.append((F["pancake_v3"], sel("getPool(address,address,uint24)") + pad32(int(base, 16)) + pad32(int(quote, 16)) + pad32(f)))
                meta.append(("pancake_v3", {"fee": f}))
            for t in ts_cl:
                calls.append((F["slipstream"], sel("getPool(address,address,int24)") + pad32(int(base, 16)) + pad32(int(quote, 16)) + pad32(t)))
                meta.append(("slipstream", {"tick_spacing": t}))
            calls.append((F["uniswap_v2"], sel("getPair(address,address)") + pad32(int(base, 16)) + pad32(int(quote, 16))))
            meta.append(("uniswap_v2", {}))
            for st in (0, 1):
                calls.append((F["aerodrome_v1"], sel("getPool(address,address,bool)") + pad32(int(base, 16)) + pad32(int(quote, 16)) + pad32(st)))
                meta.append(("aerodrome_v1", {"stable": bool(st)}))
            res, alias = mc3_call(rpc, calls, blk)
            found = []
            for (kind, extra), (ok, r) in zip(meta, res):
                if ok and r != "0x" and int(r, 16) != 0:
                    found.append({"kind": kind, **extra, "pool": w2addr(r[2:66])})
            cache.put(k, {"block": blk, "endpoint": alias, "n_getpool_calls": len(calls), "found": found})
        en = cache.get(k)
        cands = en["found"]
        # drop stable Aerodrome pools (not constant-product: ratio of reserves is not a price)
        usable = [c for c in cands if not (c["kind"] == "aerodrome_v1" and c.get("stable"))]
        k2 = f"depth:{p['pool']}"
        if usable and not cache.has(k2):
            calls = [(quote, sel("balanceOf(address)") + pad32(int(c["pool"], 16))) for c in usable]
            res, alias = mc3_call(rpc, calls, blk)
            cache.put(k2, {"block": blk, "endpoint": alias, "rets": res})
        rec = {"pool": p["pool"], "kind": p["kind"], "base": base, "quote": quote, "ref_block": blk,
               "enum_endpoint": en["endpoint"], "enum_calls": en["n_getpool_calls"], "found": cands, "stable_skipped": len(cands) - len(usable)}
        if usable:
            res = cache.get(k2)["rets"]
            bal = []
            for c, (ok, r) in zip(usable, res):
                bal.append({**c, "quote_balance_raw": int(r, 16) if ok and r != "0x" else 0, "raw_return": r})
            bal = [b for b in bal if b["pool"] != p["pool"]]
            bal.sort(key=lambda b: -b["quote_balance_raw"])
            rec["candidates"] = bal
            rec["chosen"] = bal[0] if bal and bal[0]["quote_balance_raw"] > 0 else None
        else:
            rec["candidates"], rec["chosen"] = [], None
        out[p["pool"]] = rec
        P("ref", p["pool"][:12], p["kind"], "found", len(cands), "chosen", (rec["chosen"] or {}).get("pool"))
    wjson(sfn("refs.json"), out)


STAGES["refs"] = stage_refs


# ----------------------------------------------------------------------------- stage: spread
COARSE = 150           # blocks between coarse eth_call samples (5 x the 30-block fine grid)
FINE = 30
DEV = 0.01


def ref_as_pool(rec):
    ch = rec["chosen"]
    a, b = sorted([rec["base"], rec["quote"]])
    return {"kind": ch["kind"], "pool": ch["pool"], "token0": a, "token1": b}


def depth_calls(p):
    k = p["kind"]
    if k in V3LIKE:
        return [(p["pool"], sel("slot0()")), (p["pool"], sel("liquidity()")),
                (p["token0"], sel("balanceOf(address)") + pad32(int(p["pool"], 16))),
                (p["token1"], sel("balanceOf(address)") + pad32(int(p["pool"], 16)))]
    if k in ("uniswap_v2", "aerodrome_v1"):
        return [(p["pool"], sel("getReserves()")),
                (p["token0"], sel("balanceOf(address)") + pad32(int(p["pool"], 16))),
                (p["token1"], sel("balanceOf(address)") + pad32(int(p["pool"], 16)))]
    if k == "uniswap_v4":
        sl = v4_state_slot(p["pool_id"])
        sl3 = (int.from_bytes(sl, "big") + 3).to_bytes(32, "big")
        return [(FACTORIES["uniswap_v4"][0], sel("extsload(bytes32)") + sl.hex()),
                (FACTORIES["uniswap_v4"][0], sel("extsload(bytes32)") + sl3.hex())]
    raise ValueError(k)


def depth_info(p, rets, dmeta, quote_usd):
    """interpret depth_calls returns -> raw values and USD estimates (quote token USD price given)."""
    base, quote = base_quote(p["token0"], p["token1"])
    q_is_t1 = canon(p["token1"]) == quote
    dq = dmeta[quote]["decimals"]
    out = {"raw_returns": [r for _, r in rets], "quote": quote, "quote_decimals": dq, "quote_usd_price": quote_usd}
    k = p["kind"]
    try:
        if k in V3LIKE or k == "uniswap_v4":
            sq = int(rets[0][1][2:66], 16) if k in V3LIKE else int(rets[0][1], 16) & ((1 << 160) - 1)
            L = int(rets[1][1], 16) if k in V3LIKE else int(rets[1][1], 16) & ((1 << 128) - 1)
            out["liquidity_L"] = str(L)
            vq = L * sq / 2 ** 96 if q_is_t1 else L * 2 ** 96 / max(sq, 1)
            out["in_range_virtual_quote_reserve_raw"] = vq
            out["in_range_virtual_quote_reserve_usd"] = vq / 10 ** dq * quote_usd if quote_usd else None
            if k in V3LIKE:
                b0, b1 = int(rets[2][1], 16), int(rets[3][1], 16)
                out["balance_token0_raw"], out["balance_token1_raw"] = str(b0), str(b1)
                qb = b1 if q_is_t1 else b0
                out["quote_balance_raw"] = str(qb)
                out["quote_balance_usd"] = qb / 10 ** dq * quote_usd if quote_usd else None
        else:
            r0, r1 = int(rets[0][1][2:66], 16), int(rets[0][1][66:130], 16)
            out["reserve0_raw"], out["reserve1_raw"] = str(r0), str(r1)
            qr = r1 if q_is_t1 else r0
            out["quote_reserve_raw"] = str(qr)
            out["quote_reserve_usd"] = qr / 10 ** dq * quote_usd if quote_usd else None
            out["pool_value_usd_est_2x_quote_side"] = 2 * qr / 10 ** dq * quote_usd if quote_usd else None
    except Exception as e:
        out["decode_error"] = repr(e)
    return out


def stage_spread(rpc: Rpc, a):
    tp = json.loads((sfn("top_pools.json")).read_text())
    refs = json.loads((sfn("refs.json")).read_text())
    dmeta = json.loads((HERE / "token_meta.json").read_text())
    w1 = json.loads((sfn("toplogs_w1.json", RAW)).read_text())
    rows = [json.loads(ln) for ln in (sfn("launch_rows.jsonl")).open()]
    tx_targets, _ = build_targets(a.cap)
    store = ReceiptStore(rpc)
    hcache = Cache(RAW / "headers.jsonl")
    prices = Prices(rpc)
    cache = Cache(RAW / "spread_cache.jsonl")

    # arbs touching each new pool (0-6h window)
    arbs_by_pool = collections.defaultdict(list)
    for r in rows:
        for sl in r["launch_slots"]:
            if sl["window"] == "0-6h":
                arbs_by_pool[sl["pool"]].append(r)
    usable = [(p, refs[p["pool"]]) for p in tp["pools"] if refs.get(p["pool"], {}).get("chosen")]
    P("pools with a reference:", len(usable), "of", len(tp["pools"]))
    funnel = collections.Counter()
    funnel["top_pools"] = len(tp["pools"])
    funnel["pools_with_reference"] = len(usable)
    funnel["pools_without_reference"] = len(tp["pools"]) - len(usable)

    def read_pair(p, refp, block, kind="px"):
        k = f"{kind}:{p['pool']}:{block}"
        if cache.has(k):
            return cache.get(k)
        if kind == "px":
            c1, c2 = price_calls(p), price_calls(refp)
        else:
            c1, c2 = depth_calls(p), depth_calls(refp)
        res, alias = mc3_call(rpc, c1 + c2, block)
        v = {"block": block, "endpoint": alias, "n_new": len(c1), "rets": res}
        cache.put(k, v)
        return v

    def px(p, refp, block):
        v = read_pair(p, refp, block)
        n = v["n_new"]
        pn, dn = price_from_raw(p, [tuple(x) for x in v["rets"][:n]], dmeta)
        pr_, dr = price_from_raw(refp, [tuple(x) for x in v["rets"][n:]], dmeta)
        dev = (pn / pr_ - 1.0) if (pn and pr_) else None
        return {"block": block, "price_new": pn, "price_ref": pr_, "dev": dev, "new": dn, "ref": dr,
                "raw_new": v["rets"][:n], "raw_ref": v["rets"][n:], "endpoint": v["endpoint"]}

    # ---- coarse grid
    jobs = []
    for p, rec in usable:
        c = p["creation_block"]
        for kx in range(0, W06 // COARSE):
            jobs.append((p, ref_as_pool(rec), c + COARSE * kx))
    P("coarse jobs", len(jobs))
    done = [0]

    def work(j):
        p, refp, b = j
        read_pair(p, refp, b)
        done[0] += 1
        if done[0] % 200 == 0:
            P(f"coarse {done[0]}/{len(jobs)} requests={rpc.n}")

    with cf.ThreadPoolExecutor(a.workers) as ex:
        list(ex.map(work, jobs))

    coarse_out = (sfn("spread_coarse.jsonl")).open("w")
    samples, runs_log = [], []
    sid = 0
    for p, rec in usable:
        refp = ref_as_pool(rec)
        c = p["creation_block"]
        pts = []
        for kx in range(0, W06 // COARSE):
            r = px(p, refp, c + COARSE * kx)
            pts.append(r)
            coarse_out.write(json.dumps({"pool": p["pool"], "ref": refp["pool"], "block": r["block"], "price_new": r["price_new"],
                                         "price_ref": r["price_ref"], "dev": r["dev"], "endpoint": r["endpoint"]}) + "\n")
            funnel["coarse_points"] += 1
            if r["dev"] is None:
                funnel["coarse_points_invalid"] += 1
            elif abs(r["dev"]) > DEV:
                funnel["coarse_points_dev_gt_1pct"] += 1
        # runs of consecutive same-sign deviating coarse points
        runs, cur = [], []
        for i, r in enumerate(pts):
            ok = r["dev"] is not None and abs(r["dev"]) > DEV
            if ok and cur and (r["dev"] > 0) == (pts[cur[-1]]["dev"] > 0):
                cur.append(i)
            elif ok:
                if len(cur) >= 2:
                    runs.append(cur)
                cur = [i]
            else:
                if len(cur) >= 2:
                    runs.append(cur)
                cur = []
        if len(cur) >= 2:
            runs.append(cur)
        funnel["runs_ge2_coarse_points"] += len(runs)
        swaps_tx = sorted({(hxi(l["blockNumber"]), l["transactionHash"].lower()) for l in w1[p["pool"]]})
        for run in runs:
            g_start, g_end = pts[run[0]]["block"], pts[run[-1]]["block"]
            # fine verification: two consecutive 30-block samples inside the run, both deviating same sign
            fine = None
            for i in run[:-1][:4]:
                b0 = pts[i]["block"]
                ra, rb = pts[i], px(p, refp, b0 + FINE)
                if rb["dev"] is not None and abs(rb["dev"]) > DEV and (rb["dev"] > 0) == (ra["dev"] > 0):
                    fine = (ra, rb)
                    break
            if fine is None:
                funnel["runs_fine_not_confirmed"] += 1
                runs_log.append({"pool": p["pool"], "run": [pts[i]["block"] for i in run], "result": "fine_not_confirmed"})
                continue
            funnel["runs_fine_confirmed"] += 1
            # arb coverage check
            in_int = [(b, h) for b, h in swaps_tx if g_start <= b <= g_end + FINE]
            missing = [h for b, h in in_int if h not in store.rc]
            arbs = [r for r in arbs_by_pool.get(p["pool"], []) if g_start <= r["block"] <= g_end + FINE]
            arb_like = [r for r in arbs if not r["suspect"]]
            chk = {"interval_blocks": [g_start, g_end + FINE], "swap_txs_in_interval": len(in_int),
                   "swap_txs_without_analysed_receipt": len(missing), "cyclic_rows_touching_new_pool": [r["tx"] for r in arbs],
                   "cyclic_non_suspect_touching": len(arb_like)}
            if missing:
                funnel["runs_unverifiable_missing_receipts"] += 1
                runs_log.append({"pool": p["pool"], "run": [pts[i]["block"] for i in run], "result": "missing_receipts", "check": chk})
                continue
            if arb_like:
                funnel["runs_excluded_arb_touched"] += 1
                runs_log.append({"pool": p["pool"], "run": [pts[i]["block"] for i in run], "result": "arb_touched", "check": chk})
                continue
            # sample qualifies -> depth at the first fine sample block
            ra, rb = fine
            dv = read_pair(p, refp, ra["block"], kind="depth")
            nn = dv["n_new"]
            ts = block_header(rpc, ra["block"], hcache)["timestamp"]
            _, quote = base_quote(p["token0"], p["token1"])
            prices.prefetch([(ts, quote)])
            qp = prices.get(ts, quote)
            qusd = qp["price"] if qp else None
            sid += 1
            sample = {
                "sample_id": sid, "new_pool": {k: p[k] for k in ("pool", "kind", "token0", "token1", "creation_block", "creation_tx", "factory") if k in p},
                "new_pool_params": {k: p.get(k) for k in ("fee", "tick_spacing", "stable", "hooks") if k in p},
                "ref_pool": {**refp, "selection": {"rule": "deepest same-pair V2/V3-like pool existing at creation_block-1 by quote-token balanceOf",
                                                    "block": rec["ref_block"], "candidates": rec["candidates"]}},
                "base": base_quote(p["token0"], p["token1"])[0], "quote": quote,
                "base_symbol": dmeta[base_quote(p["token0"], p["token1"])[0]]["symbol"], "quote_symbol": dmeta[quote]["symbol"],
                "sample_blocks": [ra["block"], rb["block"]],
                "age_hours_at_first_sample": (ra["block"] - p["creation_block"]) * 2 / 3600,
                "eth_call_a": {"block": ra["block"], "endpoint": ra["endpoint"], "raw_new": ra["raw_new"], "raw_ref": ra["raw_ref"],
                               "price_new": ra["price_new"], "price_ref": ra["price_ref"], "deviation": ra["dev"],
                               "new_detail": ra["new"], "ref_detail": ra["ref"]},
                "eth_call_b": {"block": rb["block"], "endpoint": rb["endpoint"], "raw_new": rb["raw_new"], "raw_ref": rb["raw_ref"],
                               "price_new": rb["price_new"], "price_ref": rb["price_ref"], "deviation": rb["dev"],
                               "new_detail": rb["new"], "ref_detail": rb["ref"]},
                "persistence_coarse_points": [{"block": pts[i]["block"], "price_new": pts[i]["price_new"], "price_ref": pts[i]["price_ref"],
                                               "deviation": pts[i]["dev"], "raw_new": pts[i]["raw_new"], "raw_ref": pts[i]["raw_ref"],
                                               "endpoint": pts[i]["endpoint"]} for i in run],
                "persistence_blocks": g_end - g_start, "arb_check": chk,
                "depth_at_block_a": {"block": ra["block"], "endpoint": dv["endpoint"],
                                     "new_pool": depth_info(p, [tuple(x) for x in dv["rets"][:nn]], dmeta, qusd),
                                     "ref_pool": depth_info(refp, [tuple(x) for x in dv["rets"][nn:]], dmeta, qusd)},
                "quote_usd_source": "coins.llama.fi historical price, hour of block_a" if qusd else "UNKNOWN",
            }
            samples.append(sample)
            funnel["samples"] += 1
    coarse_out.close()
    with (sfn("spread_samples.jsonl")).open("w") as fh:
        for sm in samples:
            fh.write(json.dumps(sm) + "\n")
    wjson(sfn("spread_funnel.json"), {"params": {"coarse_blocks": COARSE, "fine_blocks": FINE, "deviation_threshold": DEV},
                                        "funnel": dict(funnel), "runs_not_sample": runs_log})
    P("spread funnel", dict(funnel))


STAGES["spread"] = stage_spread


# ----------------------------------------------------------------------------- stage: summary
def window_stats(rows):
    """aggregate cyclic rows (unique tx) the way d2_census.run_census does (clean = priced & not suspect)."""
    P_ = [c for c in rows if c["priced"]]
    clean = [c for c in P_ if not c["suspect"]]
    pr = [c["priority_fee_ratio"] for c in clean if c["priority_fee_ratio"] is not None]
    p25, p50, p75 = D.percentiles(pr)
    bots = collections.defaultdict(lambda: {"txs": 0, "gross": 0.0, "net": 0.0})
    for c in clean:
        b = bots[c["to"]]
        b["txs"] += 1
        b["gross"] += c["gross_usd"]
        b["net"] += c["net_usd"]
    sb = sum(1 for c in rows if c["same_block"])
    return {
        "cyclic_txs": len(rows), "priced": len(P_), "suspect_excluded": len(P_) - len(clean), "unpriced": len(rows) - len(P_),
        "clean_n": len(clean),
        "gross_usd": round(sum(c["gross_usd"] for c in clean), 4), "gas_usd": round(sum(c["gas_usd"] for c in clean), 4),
        "net_usd": round(sum(c["net_usd"] for c in clean), 4),
        "net_positive_txs": sum(1 for c in clean if c["net_usd"] > 0),
        "priority_fee_ratio_p25": p25, "priority_fee_ratio_median": p50, "priority_fee_ratio_p75": p75,
        "priority_fee_usd_sum": round(sum(c["priority_fee_usd"] for c in clean), 4),
        "same_block_true": sb, "same_block_ratio_all_cyclic": (sb / len(rows)) if rows else None,
        "distinct_bot_contracts_clean": len(bots), "distinct_bot_contracts_all": len({c["to"] for c in rows}),
        "distinct_eoas_all": len({c["from"] for c in rows}),
        "top1_share_gross": D.share([b["gross"] for b in bots.values()], 1),
        "top1_share_txcount": D.share([b["txs"] for b in bots.values()], 1),
        "top_bots": [{"bot": k, **{kk: (round(vv, 4) if isinstance(vv, float) else vv) for kk, vv in v.items()}}
                     for k, v in sorted(bots.items(), key=lambda kv: -kv[1]["gross"])[:5]],
    }


def stage_summary(rpc: Rpc, a):
    tp = json.loads((sfn("top_pools.json")).read_text())
    rows = [json.loads(ln) for ln in (sfn("launch_rows.jsonl")).open()]
    cs = json.loads((sfn("classify_summary.json")).read_text())
    out = {"t": now_iso(), "classify_summary": {k: v for k, v in cs.items() if k != "slots"}}
    byw = {}
    for win in ("0-6h", "24-30h"):
        rs = [r for r in rows if any(sl["window"] == win for sl in r["launch_slots"])]
        byw[win] = window_stats(rs)
    out["windows"] = byw
    # per-pool table
    per = []
    for p in tp["pools"]:
        e = {"pool": p["pool"], "kind": p["kind"], "creation_block": p["creation_block"], "token0": p["token0"], "token1": p["token1"],
             "swaps_0_6h": p["swaps_0_6h"], "swap_txs_0_6h": p.get("swap_txs_0_6h"), "swaps_24_30h": p.get("swaps_24_30h"),
             "swap_txs_24_30h": p.get("swap_txs_24_30h")}
        for win in ("0-6h", "24-30h"):
            rs = [r for r in rows if any(sl["pool"] == p["pool"] and sl["window"] == win for sl in r["launch_slots"])]
            cl = [c for c in rs if c["priced"] and not c["suspect"]]
            e[f"cyclic_{win}"] = len(rs)
            e[f"net_usd_{win}"] = round(sum(c["net_usd"] for c in cl), 4)
        per.append(e)
    out["per_pool"] = per
    out["txs_in_both_windows"] = sum(1 for r in rows if {sl["window"] for sl in r["launch_slots"]} == {"0-6h", "24-30h"})
    wjson(sfn("summary.json"), out)
    P("summary written")


STAGES["summary"] = stage_summary


# ----------------------------------------------------------------------------- set B: cross-pool multi-leg census
def stage_bset(rpc: Rpc, a):
    """receipts + cyclic classification of every tx that carries swaps on >=2 DIFFERENT launch (candidate) pools in their 0-6h windows."""
    pr = json.loads((HERE / "bset_proxy.json").read_text())
    created = {}
    for ln in (HERE / "new_pools.jsonl").open():
        r = json.loads(ln)
        created[r["pool"]] = r["creation_block"]
    tx = {h: {"block": v["block"], "idx": v["idx"], "slots": [[p, "0-6h"] for p in v["pools"]]} for h, v in pr["cross_txs"].items()}
    slots = {"B": {"txs_total": len(tx), "txs_selected": len(tx), "sampled": False}}
    wjson(sfn("targets.json"), {"cap_per_pool_window": None, "n_tx": len(tx), "slots": slots})
    fetch_receipts_for(rpc, a, tx)
    classify_targets(rpc, a, tx, slots, created)


STAGES["bset"] = stage_bset


# ----------------------------------------------------------------------------- set S: spread universe (pools with an existing sibling pool)
def pair_enum_calls(base, quote, fees_v3, fees_pc, ts_cl):
    F = {k: v[0] for k, v in FACTORIES.items()}
    calls, meta = [], []
    for f in fees_v3:
        calls.append((F["uniswap_v3"], sel("getPool(address,address,uint24)") + pad32(int(base, 16)) + pad32(int(quote, 16)) + pad32(f)))
        meta.append(("uniswap_v3", {"fee": f}))
    for f in fees_pc:
        calls.append((F["pancake_v3"], sel("getPool(address,address,uint24)") + pad32(int(base, 16)) + pad32(int(quote, 16)) + pad32(f)))
        meta.append(("pancake_v3", {"fee": f}))
    for t in ts_cl:
        calls.append((F["slipstream"], sel("getPool(address,address,int24)") + pad32(int(base, 16)) + pad32(int(quote, 16)) + pad32(t)))
        meta.append(("slipstream", {"tick_spacing": t}))
    calls.append((F["uniswap_v2"], sel("getPair(address,address)") + pad32(int(base, 16)) + pad32(int(quote, 16))))
    meta.append(("uniswap_v2", {}))
    for st in (0, 1):
        calls.append((F["aerodrome_v1"], sel("getPool(address,address,bool)") + pad32(int(base, 16)) + pad32(int(quote, 16)) + pad32(st)))
        meta.append(("aerodrome_v1", {"stable": bool(st)}))
    return calls, meta


def stage_select_s(rpc: Rpc, a):
    """set S: among candidate pools with >= min_swaps 0-6h swaps, keep those whose token pair already had a non-stable V2/V3-like
    pool at creation_block-1 (pre-window: getPool at B0-1; in-window: earlier-created candidate sibling), take the top 50 by swaps."""
    w = get_window(rpc)
    rows = [json.loads(ln) for ln in (HERE / "new_pools.jsonl").open()]
    allp = load_pools()
    fees_v3 = sorted({100, 500, 3000, 10000} | {p["fee"] for p in allp if p["kind"] == "uniswap_v3"})
    fees_pc = sorted({100, 500, 2500, 10000} | {p["fee"] for p in allp if p["kind"] == "pancake_v3"})
    ts_cl = sorted({1, 50, 100, 200, 2000} | {p["tick_spacing"] for p in allp if p["kind"] == "slipstream"})
    cands = [r for r in rows if r["swaps_0_6h"] >= a.min_swaps]
    P("set S candidates (swaps >=", a.min_swaps, "):", len(cands))
    pair_of = {r["pool"]: base_quote(r["token0"], r["token1"]) for r in cands}
    pairs = sorted(set(pair_of.values()))
    cache = Cache(RAW / "siblings_cache.jsonl")
    blk = w["B0"] - 1
    per_mc = 60
    todo = [pairs[i:i + per_mc] for i in range(0, len(pairs), per_mc)]
    P("pairs", len(pairs), "multicalls", len(todo))

    def work(part):
        k = f"sib:{blk}:{part[0][0]}:{part[0][1]}:{len(part)}"
        if cache.has(k):
            return
        calls, meta_all = [], []
        for (b, q) in part:
            c, m = pair_enum_calls(b, q, fees_v3, fees_pc, ts_cl)
            calls += c
            meta_all.append(len(c))
        res, alias = mc3_call(rpc, calls, blk)
        out, i = {}, 0
        for (b, q), n in zip(part, meta_all):
            _, meta = pair_enum_calls(b, q, fees_v3, fees_pc, ts_cl)
            found = []
            for (kind, extra), (ok, r) in zip(meta, res[i:i + n]):
                if ok and r != "0x" and int(r, 16) != 0 and not (kind == "aerodrome_v1" and extra.get("stable")):
                    found.append({"kind": kind, **extra, "pool": w2addr(r[2:66])})
            i += n
            out[f"{b}:{q}"] = found
        cache.put(k, {"block": blk, "endpoint": alias, "pairs": out})

    with cf.ThreadPoolExecutor(a.workers) as ex:
        list(ex.map(work, todo))
    pre = {}
    for part in todo:
        pre.update(cache.get(f"sib:{blk}:{part[0][0]}:{part[0][1]}:{len(part)}")["pairs"])
    by_pair = collections.defaultdict(list)
    for r in rows:                      # in-window siblings: any candidate non-V4 pool of the same pair
        if r["kind"] != "uniswap_v4":
            by_pair[base_quote(r["token0"], r["token1"])].append(r)
    U = []
    for r in cands:
        b, q = pair_of[r["pool"]]
        pre_sib = pre.get(f"{b}:{q}", [])
        win_sib = [x for x in by_pair.get((b, q), []) if x["creation_block"] < r["creation_block"] and x["pool"] != r["pool"]
                   and not (x["kind"] == "aerodrome_v1" and x.get("stable"))]
        if pre_sib or win_sib:
            U.append({**r, "sibling_pre_window": len(pre_sib), "sibling_in_window": len(win_sib)})
    U.sort(key=lambda r: (-r["swaps_0_6h"], r["creation_block"]))
    top = U[:50]
    sel_keys = {r["pool"] for r in top}
    logs = collections.defaultdict(dict)
    for ln in (RAW / "count_chunks.jsonl").open():
        for l in json.loads(ln)["v"]:
            pk = log_pool_key(l)
            if pk in sel_keys:
                logs[pk][(l["transactionHash"], l["logIndex"])] = l
    w1 = {pk: sorted(v.values(), key=lambda l: (hxi(l["blockNumber"]), hxi(l["logIndex"]))) for pk, v in logs.items()}
    for r in top:
        r["swap_txs_0_6h"] = len({l["transactionHash"] for l in w1.get(r["pool"], [])})
    wjson(sfn("toplogs_w1.json", RAW), w1)
    wjson(sfn("top_pools.json"), {"selection_rule": f"SET S (supplementary, not the spec set): candidate pools with >={a.min_swaps} swaps in 0-6h whose token pair already had a non-stable V2/V3-like pool at creation_block-1 (pre-window via getPool at B0-1, or an earlier-created candidate sibling); top 50 by 0-6h swaps",
                                 "candidates_scanned": len(cands), "pairs_enumerated": len(pairs), "universe_with_sibling": len(U), "pools": top})
    P("set S universe", len(U), "top50 swaps", [r["swaps_0_6h"] for r in top])


STAGES["select_s"] = stage_select_s


def stage_summary_b(rpc: Rpc, a):
    """aggregate set B (cross-pool multi-leg census): one pooled population, launch windows only."""
    rows = [json.loads(ln) for ln in sfn("launch_rows.jsonl").open()]
    cs = json.loads(sfn("classify_summary.json").read_text())
    pr = json.loads((HERE / "bset_proxy.json").read_text())
    out = {"t": now_iso(), "classify_summary": {k: v for k, v in cs.items() if k != "slots"},
           "proxy": {k: pr[k] for k in ("distinct_swap_logs", "txs_with_swaps", "multi_leg_txs", "cross_pool_multi_leg_txs")},
           "stats_all": window_stats(rows)}
    # age (blocks since the youngest/oldest pool of the tx was created)
    ages = [min(sl["age_blocks"] for sl in r["launch_slots"]) for r in rows]
    out["min_pool_age_blocks_per_tx"] = sorted(ages)
    wjson(sfn("summary.json"), out)
    P("summary_b written")


STAGES["summary_b"] = stage_summary_b


def stage_sanity(rpc: Rpc, a):
    """detector-reuse sanity: re-judge 8 txs that the d2 census (windows/20261018_14/cyclic_txs.json) already classified as cyclic
    (read-only file of the other process), using receipts fetched here and this script's swap_logs_of + d2_census.analyze."""
    src = HERE.parent / "windows" / "20261018_14" / "cyclic_txs.json"
    if not src.exists():
        src = HERE.parent.parent / "windows" / "20261018_14" / "cyclic_txs.json"
    ref = json.loads(src.read_text())
    pick = [c for c in ref if c["path_len"] >= 2][:8]
    store = ReceiptStore(rpc)
    out = []
    for c in pick:
        store.fetch_tx(c["tx"])
        rc = store.rc[c["tx"]]
        ls = swap_logs_of(rc)
        an = D.analyze(rc, ls)
        pos_here = {k: str(v) for k, v in an["pos_swap"].items()}
        out.append({"tx": c["tx"], "census_pos": c["pos"], "here_pos": pos_here, "here_cyclic": an["cyclic"],
                    "census_path_len": c["path_len"], "here_path_len": len(ls), "match": an["cyclic"] and pos_here == c["pos"] and len(ls) == c["path_len"]})
    wjson(HERE / "sanity_detector.json", {"source": str(src), "n": len(out), "n_match": sum(1 for o in out if o["match"]), "rows": out})
    P("sanity", sum(1 for o in out if o["match"]), "/", len(out))


STAGES["sanity"] = stage_sanity


# ----------------------------------------------------------------------------- main


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("stage")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--aliases", default=None)
    ap.add_argument("--set", default="A")
    ap.add_argument("--min-swaps", type=int, default=20)
    ap.add_argument("--cap", type=int, default=None, help="max distinct txs analysed per (pool, window); evenly spaced subset if exceeded")
    a, extra = ap.parse_known_args()
    global SET
    SET = a.set
    rpc = Rpc(aliases=a.aliases.split(",") if a.aliases else None)
    P("stage", a.stage, "requests so far", rpc.n)
    if a.stage == "probe":
        stage_probe(rpc, a)
    else:
        STAGES[a.stage](rpc, a)
    rpc.save_state()
    P("done stage", a.stage, json.dumps(rpc.summary()))


if __name__ == "__main__":
    main()
