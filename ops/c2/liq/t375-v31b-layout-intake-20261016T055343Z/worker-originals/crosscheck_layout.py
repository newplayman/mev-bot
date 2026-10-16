#!/usr/bin/env python3
"""
T370 v3.1b Preflight Real-Chain Layout Crosscheck
Read-only script for crosschecking V2/V3 storage layout against real-chain RPC getters.
Strictly adheres to read-only network contract and safety constraints.
Only creates new append-only artifacts.
"""

import sys
import os
import time
import json
import csv
import hashlib
import datetime
import urllib.request
import urllib.error

PACER_DIR = "/data2/liq-m3-four-gates-20261016T003232Z"
if os.path.exists(PACER_DIR) and PACER_DIR not in sys.path:
    sys.path.insert(0, PACER_DIR)

try:
    import rpc_pacer
    HAS_PACER = True
except ImportError:
    HAS_PACER = False

RPC_URL = "http://127.0.0.1:8547"
ALLOWED_METHODS = {
    "eth_chainId", "eth_syncing", "eth_blockNumber", "eth_getBlockByNumber",
    "eth_getBlockByHash", "eth_getBlockReceipts", "eth_getTransactionReceipt",
    "eth_getTransactionByHash", "eth_getCode", "eth_getStorageAt", "eth_getBalance",
    "eth_getTransactionCount", "eth_call", "eth_simulateV1", "debug_traceCall",
    "debug_traceTransaction"
}

V2_GET_RESERVES_SELECTOR = "0x0902f1ac"
V3_SLOT0_SELECTOR = "0x3850c7bd"
V3_LIQUIDITY_SELECTOR = "0x1a686502"


class SafeRpcClient:
    def __init__(self, endpoint=RPC_URL, task_id="T370"):
        if endpoint != RPC_URL:
            raise ValueError(f"Endpoint {endpoint} outside strict whitelist {RPC_URL}")
        self.endpoint = endpoint
        self.task_id = task_id
        self.req_id_seq = 1
        self.total_physical_http = 0
        self.total_logical_calls = 0
        self.total_response_bytes = 0
        self.raw_records = []

    def _claim_pacer(self):
        if HAS_PACER:
            rpc_pacer.claim(self.task_id)
        else:
            time.sleep(0.205)

    def execute_batch(self, calls, raw_save_dir=None):
        if not calls:
            return []
        if len(calls) > 16:
            raise ValueError(f"Batch size {len(calls)} exceeds maximum limit 16")

        batch_payload = []
        call_mapping = {}
        for c in calls:
            m = c["method"]
            if m not in ALLOWED_METHODS:
                raise ValueError(f"Method {m} strictly prohibited by whitelist")
            cur_id = self.req_id_seq
            self.req_id_seq += 1
            batch_payload.append({
                "jsonrpc": "2.0",
                "id": cur_id,
                "method": m,
                "params": c["params"]
            })
            call_mapping[cur_id] = c

        self._claim_pacer()

        req_bytes = json.dumps(batch_payload if len(batch_payload) > 1 else batch_payload[0]).encode("utf-8")
        req_sha = hashlib.sha256(req_bytes).hexdigest()
        send_utc = datetime.datetime.now(datetime.timezone.utc).isoformat()
        send_mono = time.monotonic()

        req_obj = urllib.request.Request(
            self.endpoint,
            data=req_bytes,
            headers={"Content-Type": "application/json"}
        )

        try:
            with urllib.request.urlopen(req_obj, timeout=15) as resp:
                resp_bytes = resp.read()
        except urllib.error.URLError as e:
            raise RuntimeError(f"HTTP request to {self.endpoint} failed: {e}")

        recv_utc = datetime.datetime.now(datetime.timezone.utc).isoformat()
        recv_mono = time.monotonic()
        resp_sha = hashlib.sha256(resp_bytes).hexdigest()
        resp_len = len(resp_bytes)

        if resp_len > 16 * 1024 * 1024:
            raise RuntimeError(f"Response size {resp_len} exceeds 16MiB limit")

        self.total_physical_http += 1
        self.total_logical_calls += len(calls)
        self.total_response_bytes += resp_len

        if self.total_response_bytes > 256 * 1024 * 1024:
            raise RuntimeError(f"Total response bytes {self.total_response_bytes} exceeds 256MiB budget")
        if self.total_logical_calls > 512:
            raise RuntimeError(f"Total logical calls {self.total_logical_calls} exceeds 512 budget")

        resp_json = json.loads(resp_bytes.decode("utf-8"))
        if isinstance(resp_json, dict):
            resp_list = [resp_json]
        elif isinstance(resp_json, list):
            resp_list = resp_json
        else:
            raise ValueError(f"Unexpected JSON-RPC response format: {type(resp_json)}")

        rec = {
            "req_ids": [p["id"] for p in batch_payload],
            "req_sha256": req_sha,
            "resp_sha256": resp_sha,
            "resp_bytes_len": resp_len,
            "send_utc": send_utc,
            "send_mono": send_mono,
            "recv_utc": recv_utc,
            "recv_mono": recv_mono,
            "logical_count": len(calls),
            "payload_summary": [{"id": p["id"], "method": p["method"]} for p in batch_payload]
        }
        self.raw_records.append(rec)

        if raw_save_dir:
            raw_file = os.path.join(raw_save_dir, f"batch_{self.total_physical_http:04d}_{req_sha[:8]}.json")
            with open(raw_file, "wb") as rf:
                rf.write(resp_bytes)

        resp_by_id = {}
        for item in resp_list:
            if "id" in item:
                resp_by_id[item["id"]] = item

        results = []
        for p in batch_payload:
            pid = p["id"]
            if pid not in resp_by_id:
                raise RuntimeError(f"Missing id {pid} in JSON-RPC batch response")
            item = resp_by_id[pid]
            if "error" in item and item["error"] is not None:
                results.append({"id": pid, "error": item["error"], "meta": call_mapping[pid].get("meta")})
            else:
                results.append({"id": pid, "result": item.get("result"), "meta": call_mapping[pid].get("meta")})

        return results


def check_health(client):
    calls = [
        {"method": "eth_chainId", "params": [], "meta": "chainId"},
        {"method": "eth_syncing", "params": [], "meta": "syncing"},
        {"method": "eth_getBlockByNumber", "params": ["latest", False], "meta": "latestBlock"}
    ]
    res = client.execute_batch(calls)
    res_map = {r["meta"]: r for r in res}

    cid_str = res_map["chainId"].get("result")
    chain_id = int(cid_str, 16) if cid_str else -1

    syncing = res_map["syncing"].get("result")

    blk = res_map["latestBlock"].get("result")
    if not blk:
        raise RuntimeError("Failed to retrieve latest block")

    blk_num = int(blk["number"], 16)
    blk_hash = blk["hash"]
    blk_ts = int(blk["timestamp"], 16)
    head_age_s = int(time.time()) - blk_ts

    is_healthy = (chain_id == 4663) and (syncing is False) and (head_age_s <= 30)
    return is_healthy, chain_id, syncing, blk_num, blk_hash, head_age_s


def decode_v2_storage_slot8(slot8_hex):
    s = slot8_hex.strip().lower()
    if s.startswith("0x"):
        s = s[2:]
    if len(s) == 0 or len(s) > 64:
        raise ValueError(f"Invalid slot8 word length: {len(s)} (must be 1..64 hex characters)")
    s = s.zfill(64)

    ts_hex = s[0:8]
    r1_hex = s[8:36]
    r0_hex = s[36:64]

    return int(r0_hex, 16), int(r1_hex, 16), int(ts_hex, 16)


def decode_v2_getter_reserves(getter_hex):
    s = getter_hex.strip().lower()
    if s.startswith("0x"):
        s = s[2:]
    if len(s) < 192:
        raise ValueError(f"Invalid getReserves return length: {len(s)} (expected 192)")

    r0 = int(s[0:64], 16)
    r1 = int(s[64:128], 16)
    ts = int(s[128:192], 16)
    return r0, r1, ts


def decode_v3_storage_slot0(slot0_hex):
    s = slot0_hex.strip().lower()
    if s.startswith("0x"):
        s = s[2:]
    if len(s) == 0 or len(s) > 64:
        raise ValueError(f"Invalid slot0 word length: {len(s)}")
    s = s.zfill(64)

    val = int(s, 16)
    sqrt_price_x96 = val & ((1 << 160) - 1)

    raw_tick = (val >> 160) & 0xffffff
    tick = (raw_tick | 0xff000000) - (1 << 32) if (raw_tick & 0x800000) else raw_tick

    obs_idx = (val >> 184) & 0xffff
    obs_card = (val >> 200) & 0xffff
    obs_card_next = (val >> 216) & 0xffff
    fee_proto = (val >> 232) & 0xff
    unlocked = bool((val >> 240) & 0x1)

    return {
        "sqrtPriceX96": sqrt_price_x96,
        "tick": tick,
        "observationIndex": obs_idx,
        "observationCardinality": obs_card,
        "observationCardinalityNext": obs_card_next,
        "feeProtocol": fee_proto,
        "unlocked": unlocked
    }


def decode_v3_getter_slot0(getter_hex):
    s = getter_hex.strip().lower()
    if s.startswith("0x"):
        s = s[2:]
    if len(s) < 384:
        raise ValueError(f"Invalid slot0 return length: {len(s)} (expected at least 384)")

    sqrt_price_x96 = int(s[0:64], 16)

    raw_tick = int(s[64:128], 16)
    tick = raw_tick if raw_tick < (1 << 255) else raw_tick - (1 << 256)

    obs_idx = int(s[128:192], 16)
    obs_card = int(s[192:256], 16)
    obs_card_next = int(s[256:320], 16)
    fee_proto = int(s[320:384], 16)

    if len(s) >= 448:
        unlocked = bool(int(s[384:448], 16))
        variant = "standard_7words"
    else:
        unlocked = None
        variant = "variant_6words"

    return {
        "sqrtPriceX96": sqrt_price_x96,
        "tick": tick,
        "observationIndex": obs_idx,
        "observationCardinality": obs_card,
        "observationCardinalityNext": obs_card_next,
        "feeProtocol": fee_proto,
        "unlocked": unlocked,
        "variant": variant
    }


def decode_v3_storage_slot4(slot4_hex):
    s = slot4_hex.strip().lower()
    if s.startswith("0x"):
        s = s[2:]
    if len(s) == 0 or len(s) > 64:
        raise ValueError(f"Invalid slot4 word length: {len(s)}")
    val = int(s, 16)
    return val & ((1 << 128) - 1)


def decode_v3_getter_liquidity(getter_hex):
    s = getter_hex.strip().lower()
    if s.startswith("0x"):
        s = s[2:]
    if len(s) < 64:
        raise ValueError(f"Invalid liquidity return length: {len(s)}")
    return int(s[0:64], 16)


def main():
    import argparse
    parser = argparse.ArgumentParser(description="T370 V2/V3 Layout Crosscheck")
    parser.add_argument("--universe", required=True, help="Path to universe.json")
    parser.add_argument("--outdir", required=True, help="Output directory")
    parser.add_argument("--pin-block", type=int, default=0, help="Explicit block number to pin, or 0 for latest-100")
    args = parser.parse_args()

    out_dir = args.outdir
    raw_dir = os.path.join(out_dir, "raw")
    if not os.path.exists(raw_dir):
        os.makedirs(raw_dir)

    client = SafeRpcClient()

    healthy, cid, syncing, latest_num, latest_hash, head_age = check_health(client)
    if not healthy:
        raise SystemExit(f"Node unhealthy: cid={cid} syncing={syncing} age={head_age}s")

    pin_block = args.pin_block if args.pin_block > 0 else (latest_num - 100)
    pin_hex = hex(pin_block)

    res_blk = client.execute_batch([{"method": "eth_getBlockByNumber", "params": [pin_hex, False]}])
    start_hash = res_blk[0]["result"]["hash"]
    start_ts = int(res_blk[0]["result"]["timestamp"], 16)

    with open(args.universe, "r", encoding="utf-8") as f:
        u_data = json.load(f)

    pools = u_data.get("supported_pools", [])
    v2_all = [p for p in pools if p.get("kind") == "V2"]
    v3_all = [p for p in pools if p.get("kind") == "V3"]

    v3_fixture = [p for p in v3_all if p["address"].lower().startswith("0x52e6")]
    v3_non_fixture = [p for p in v3_all if not p["address"].lower().startswith("0x52e6")]

    selected_v3 = list(v3_fixture)
    seen_fac = set(p.get("factory", "").lower() for p in v3_fixture)
    for p in v3_non_fixture:
        fac = p.get("factory", "").lower()
        if fac not in seen_fac or len(selected_v3) < 12:
            selected_v3.append(p)
            seen_fac.add(fac)
        if len(selected_v3) >= 12:
            break

    all_calls = []

    for p in v2_all:
        addr = p["address"]
        all_calls.append({
            "method": "eth_call",
            "params": [{"to": addr, "data": V2_GET_RESERVES_SELECTOR}, pin_hex],
            "meta": {"kind": "V2", "pool": addr, "type": "getter", "target": "getReserves"}
        })
        all_calls.append({
            "method": "eth_getStorageAt",
            "params": [addr, "0x0000000000000000000000000000000000000000000000000000000000000008", pin_hex],
            "meta": {"kind": "V2", "pool": addr, "type": "storage", "target": "slot8"}
        })

    for p in selected_v3:
        addr = p["address"]
        all_calls.append({
            "method": "eth_call",
            "params": [{"to": addr, "data": V3_SLOT0_SELECTOR}, pin_hex],
            "meta": {"kind": "V3", "pool": addr, "type": "getter", "target": "slot0"}
        })
        all_calls.append({
            "method": "eth_call",
            "params": [{"to": addr, "data": V3_LIQUIDITY_SELECTOR}, pin_hex],
            "meta": {"kind": "V3", "pool": addr, "type": "getter", "target": "liquidity"}
        })
        all_calls.append({
            "method": "eth_getStorageAt",
            "params": [addr, "0x0000000000000000000000000000000000000000000000000000000000000000", pin_hex],
            "meta": {"kind": "V3", "pool": addr, "type": "storage", "target": "slot0"}
        })
        all_calls.append({
            "method": "eth_getStorageAt",
            "params": [addr, "0x0000000000000000000000000000000000000000000000000000000000000004", pin_hex],
            "meta": {"kind": "V3", "pool": addr, "type": "storage", "target": "slot4"}
        })

    BATCH_CHUNK = 8
    rpc_results = []
    for i in range(0, len(all_calls), BATCH_CHUNK):
        chunk = all_calls[i:i + BATCH_CHUNK]
        res = client.execute_batch(chunk, raw_save_dir=raw_dir)
        rpc_results.extend(res)

    res_blk_end = client.execute_batch([{"method": "eth_getBlockByNumber", "params": [pin_hex, False]}])
    end_hash = res_blk_end[0]["result"]["hash"]
    if end_hash != start_hash:
        raise SystemExit(f"PRECHECK_BLOCKED: Reorg detected during execution! start={start_hash} end={end_hash}")

    pool_store = {}
    for r in rpc_results:
        meta = r["meta"]
        addr = meta["pool"]
        k = (meta["type"], meta["target"])
        pool_store.setdefault(addr, {})[k] = r

    v2_matrix = []
    v2_failures = []
    v2_bucket_counts = {0: 0, 25: 0, 30: 0, "other": 0}

    for p in v2_all:
        addr = p["address"]
        fac = p.get("factory", "").lower()
        fee_bps = p.get("fee_bps", p.get("fee_pips", 0) // 100)
        if fee_bps in v2_bucket_counts:
            v2_bucket_counts[fee_bps] += 1
        else:
            v2_bucket_counts["other"] += 1

        d = pool_store.get(addr, {})
        getter_res = d.get(("getter", "getReserves"))
        storage_res = d.get(("storage", "slot8"))

        item = {
            "kind": "V2",
            "address": addr,
            "factory": fac,
            "fee_bps": fee_bps,
            "status": "PASS",
            "mismatch_fields": []
        }

        if not getter_res or "result" not in getter_res or not storage_res or "result" not in storage_res:
            item["status"] = "UNKNOWN"
            item["error"] = "read_failed"
            v2_failures.append(item)
            v2_matrix.append(item)
            continue

        raw_getter = getter_res["result"]
        raw_storage = storage_res["result"]
        item["raw_getter"] = raw_getter
        item["raw_storage"] = raw_storage

        try:
            r0_abi, r1_abi, ts_abi = decode_v2_getter_reserves(raw_getter)
            r0_stor, r1_stor, ts_stor = decode_v2_storage_slot8(raw_storage)

            diff_r0 = abs(r0_abi - r0_stor)
            diff_r1 = abs(r1_abi - r1_stor)
            diff_ts = abs(ts_abi - ts_stor)

            item["reserve0_abi"] = r0_abi
            item["reserve0_storage"] = r0_stor
            item["diff_reserve0"] = diff_r0

            item["reserve1_abi"] = r1_abi
            item["reserve1_storage"] = r1_stor
            item["diff_reserve1"] = diff_r1

            item["timestamp_abi"] = ts_abi
            item["timestamp_storage"] = ts_stor
            item["diff_timestamp"] = diff_ts

            if diff_r0 != 0:
                item["mismatch_fields"].append(f"reserve0(diff={diff_r0})")
            if diff_r1 != 0:
                item["mismatch_fields"].append(f"reserve1(diff={diff_r1})")
            if diff_ts != 0:
                item["mismatch_fields"].append(f"timestamp(diff={diff_ts})")

            if item["mismatch_fields"]:
                item["status"] = "PRECHECK_BLOCKED"
                v2_failures.append(item)
        except Exception as e:
            item["status"] = "UNKNOWN"
            item["error"] = str(e)
            v2_failures.append(item)

        v2_matrix.append(item)

    v3_matrix = []
    v3_failures = []
    v3_fixture_found = False

    for p in selected_v3:
        addr = p["address"]
        fac = p.get("factory", "").lower()
        fee_pips = p.get("fee_pips")
        ts = p.get("tick_spacing")
        is_fixture = addr.lower().startswith("0x52e6")
        if is_fixture:
            v3_fixture_found = True

        store = pool_store.get(addr, {})
        g_s0 = store.get(("getter", "slot0"))
        g_liq = store.get(("getter", "liquidity"))
        s_s0 = store.get(("storage", "slot0"))
        s_s4 = store.get(("storage", "slot4"))

        item = {
            "kind": "V3",
            "address": addr,
            "factory": fac,
            "fee_pips": fee_pips,
            "tick_spacing": ts,
            "is_fixture": is_fixture,
            "status": "PASS",
            "mismatch_fields": [],
            "engine_used_fields": ["sqrtPriceX96", "tick", "liquidity"],
            "engine_unused_fields": ["observationIndex", "observationCardinality", "observationCardinalityNext", "feeProtocol", "unlocked"]
        }

        if not (g_s0 and g_liq and s_s0 and s_s4) or any("result" not in x for x in (g_s0, g_liq, s_s0, s_s4)):
            item["status"] = "UNKNOWN"
            item["error"] = "read_failed"
            v3_failures.append(item)
            v3_matrix.append(item)
            continue

        item["raw_getter_slot0"] = g_s0["result"]
        item["raw_getter_liquidity"] = g_liq["result"]
        item["raw_storage_slot0"] = s_s0["result"]
        item["raw_storage_slot4"] = s_s4["result"]

        try:
            s0_abi = decode_v3_getter_slot0(g_s0["result"])
            s0_stor = decode_v3_storage_slot0(s_s0["result"])
            liq_abi = decode_v3_getter_liquidity(g_liq["result"])
            liq_stor = decode_v3_storage_slot4(s_s4["result"])

            item["variant"] = s0_abi.get("variant")

            diff_sqrt = abs(s0_abi["sqrtPriceX96"] - s0_stor["sqrtPriceX96"])
            diff_tick = abs(s0_abi["tick"] - s0_stor["tick"])
            diff_liq = abs(liq_abi - liq_stor)

            item["sqrtPriceX96_abi"] = s0_abi["sqrtPriceX96"]
            item["sqrtPriceX96_storage"] = s0_stor["sqrtPriceX96"]
            item["diff_sqrtPriceX96"] = diff_sqrt

            item["tick_abi"] = s0_abi["tick"]
            item["tick_storage"] = s0_stor["tick"]
            item["diff_tick"] = diff_tick

            item["liquidity_abi"] = liq_abi
            item["liquidity_storage"] = liq_stor
            item["diff_liquidity"] = diff_liq

            item["unused_field_diffs"] = {}
            for field in item["engine_unused_fields"]:
                if s0_abi[field] is not None:
                    d_val = abs(int(s0_abi[field]) - int(s0_stor[field]))
                    item["unused_field_diffs"][field] = d_val
                    if d_val != 0:
                        item["mismatch_fields"].append(f"{field}(diff={d_val})")
                else:
                    item["unused_field_diffs"][field] = "N/A_NOT_RETURNED_BY_GETTER"

            if diff_sqrt != 0:
                item["mismatch_fields"].append(f"sqrtPriceX96(diff={diff_sqrt})")
            if diff_tick != 0:
                item["mismatch_fields"].append(f"tick(diff={diff_tick})")
            if diff_liq != 0:
                item["mismatch_fields"].append(f"liquidity(diff={diff_liq})")

            if item["mismatch_fields"]:
                item["status"] = "PRECHECK_BLOCKED"
                v3_failures.append(item)
        except Exception as e:
            item["status"] = "UNKNOWN"
            item["error"] = str(e)
            v3_failures.append(item)

        v3_matrix.append(item)

    # Offline counterexamples (3 distinct cases)
    counterexamples = []

    # Case 1: Tamper slot0 lowest bit
    sample_v3 = next((item for item in v3_matrix if item["status"] == "PASS"), None)
    if not sample_v3:
        sample_v3 = v3_matrix[0]
    tampered_s0_val = int(sample_v3["raw_storage_slot0"], 16) ^ 1
    tampered_s0_hex = "0x" + hex(tampered_s0_val)[2:].zfill(64)
    tampered_decoded = decode_v3_storage_slot0(tampered_s0_hex)
    diff_tamp = abs(sample_v3["sqrtPriceX96_abi"] - tampered_decoded["sqrtPriceX96"])
    counterexamples.append({
        "case": "tamper_slot0_single_bit",
        "pool": sample_v3["address"],
        "tampered_field": "sqrtPriceX96",
        "expected_diff": diff_tamp,
        "rejected": diff_tamp != 0,
        "not_accepted_as_zero": diff_tamp > 0,
        "verdict": "REJECTED_BY_CRITERIA" if diff_tamp != 0 else "FALSE_ACCEPT"
    })

    # Case 2: Short or empty storage word
    diff_empty = None
    try:
        decode_v2_storage_slot8("0x")
    except ValueError as e:
        diff_empty = str(e)
    counterexamples.append({
        "case": "short_or_empty_storage_word",
        "input": "0x",
        "exception_raised": diff_empty is not None,
        "exception_message": diff_empty,
        "verdict": "REJECTED_BY_CRITERIA" if diff_empty is not None else "FALSE_ACCEPT"
    })

    # Case 3: Cross-block shift (N vs N-20000 to observe state difference)
    old_pin_block = pin_block - 20000
    old_pin_hex = hex(old_pin_block)
    c_old = client.execute_batch([
        {"method": "eth_call", "params": [{"to": sample_v3["address"], "data": V3_SLOT0_SELECTOR}, old_pin_hex]}
    ])
    old_getter_raw = c_old[0]["result"]
    old_s0_abi = decode_v3_getter_slot0(old_getter_raw)
    shift_sqrt_diff = abs(old_s0_abi["sqrtPriceX96"] - sample_v3["sqrtPriceX96_storage"])
    counterexamples.append({
        "case": "cross_block_shifted_getter",
        "pool": sample_v3["address"],
        "pin_block_storage": pin_block,
        "shifted_getter_block": old_pin_block,
        "diff_sqrtPriceX96": shift_sqrt_diff,
        "verdict": "REJECTED_BY_CRITERIA" if shift_sqrt_diff != 0 else "DEGENERATE_UNMOVED"
    })

    matrix_out = {
        "pinned_block": pin_block,
        "canonical_hash_start": start_hash,
        "canonical_hash_end": end_hash,
        "hash_consistent": (start_hash == end_hash),
        "target_timestamp": start_ts,
        "v2_pool_count": len(v2_matrix),
        "v2_pass_count": sum(1 for x in v2_matrix if x["status"] == "PASS"),
        "v2_bucket_counts": v2_bucket_counts,
        "v3_pool_count": len(v3_matrix),
        "v3_pass_count": sum(1 for x in v3_matrix if x["status"] == "PASS"),
        "v3_fixture_found": v3_fixture_found,
        "v2_matrix": v2_matrix,
        "v3_matrix": v3_matrix,
        "counterexamples": counterexamples
    }

    matrix_file = os.path.join(out_dir, "layout-matrix.json")
    with open(matrix_file, "w", encoding="utf-8") as f:
        json.dump(matrix_out, f, indent=2)

    csv_file = os.path.join(out_dir, "layout-matrix.csv")
    with open(csv_file, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["kind", "address", "factory", "fee", "status", "diff_field1", "diff_field2", "diff_field3", "mismatch_details"])
        for x in v2_matrix:
            writer.writerow([
                x["kind"], x["address"], x["factory"], x["fee_bps"], x["status"],
                x.get("diff_reserve0", "N/A"), x.get("diff_reserve1", "N/A"), x.get("diff_timestamp", "N/A"),
                ";".join(x.get("mismatch_fields", []))
            ])
        for x in v3_matrix:
            writer.writerow([
                x["kind"], x["address"], x["factory"], x["fee_pips"], x["status"],
                x.get("diff_sqrtPriceX96", "N/A"), x.get("diff_tick", "N/A"), x.get("diff_liquidity", "N/A"),
                ";".join(x.get("mismatch_fields", []))
            ])

    v2_all_pass = (len(v2_failures) == 0) and (len(v2_matrix) == 33)
    v3_all_pass = (len(v3_failures) == 0) and (len(v3_matrix) >= 10) and v3_fixture_found
    overall_pass = v2_all_pass and v3_all_pass and (start_hash == end_hash)

    print(f"PINNED_BLOCK={pin_block}")
    print(f"CANONICAL_HASH={start_hash}")
    print(f"V2_COUNT={len(v2_matrix)} V2_PASS={sum(1 for x in v2_matrix if x['status'] == 'PASS')}")
    print(f"V2_BUCKETS={v2_bucket_counts}")
    print(f"V3_COUNT={len(v3_matrix)} V3_PASS={sum(1 for x in v3_matrix if x['status'] == 'PASS')} FIXTURE_FOUND={v3_fixture_found}")
    print(f"COUNTEREXAMPLES_REJECTED={all(c['verdict'] == 'REJECTED_BY_CRITERIA' for c in counterexamples[:2])}")
    print(f"OVERALL_LAYOUT_VERDICT={'PASS' if overall_pass else 'PRECHECK_BLOCKED'}")


if __name__ == "__main__":
    main()
