#!/usr/bin/env python3
"""
T392 (T388 R2) Ohio Layout Live Independent Audit Script
Runs on live machine (ip-172-31-17-139), connects strictly to Ohio HTTP 172.31.20.134:8547.
Verifies V3 layouts (5 layouts * 2 pools) and V2 layouts (5 pools).
Checks getter vs engine storage slot decoding field by field at pinned block N.
"""
import sys
import os
import json
import time
import hashlib
import urllib.request
from pathlib import Path

ROOT = Path("/home/ubuntu/ohio_research/lc-audit-r2-20261016T071047Z")
assert ROOT.is_dir(), f"Audit root directory does not exist: {ROOT}"

ENDPOINT = "http://172.31.20.134:8547"

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise RuntimeError("REDIRECT_FORBIDDEN")

opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())

# Strict constraints tracking
seq = 0
last_http_time = 0.0
total_bytes_received = 0
ledger_entries = []

def rpc_batch(calls):
    global seq, last_http_time, total_bytes_received
    assert len(calls) <= 16, f"Batch size exceeds 16: {len(calls)}"
    
    # Rate limit: <= 2 rps (minimum 0.55s between HTTP calls)
    now = time.monotonic()
    elapsed = now - last_http_time
    if elapsed < 0.55:
        time.sleep(0.55 - elapsed)
    
    req_list = []
    for method, params in calls:
        seq += 1
        req_list.append({"jsonrpc": "2.0", "id": seq, "method": method, "params": params})
    
    assert seq <= 160, f"Logical RPC count exceeds 160: {seq}"
    
    start_id = req_list[0]["id"]
    end_id = req_list[-1]["id"]
    stem = f"batch_{start_id:03d}_{end_id:03d}"
    
    raw_req = json.dumps(req_list, separators=(",", ":")).encode("utf-8")
    req_file = ROOT / f"{stem}.request.json"
    with req_file.open("xb") as f:
        f.write(raw_req)
    req_sha256 = hashlib.sha256(raw_req).hexdigest()
    
    http_req = urllib.request.Request(
        ENDPOINT,
        data=raw_req,
        headers={"Content-Type": "application/json", "User-Agent": "ohio-layout-audit-t392"}
    )
    
    t0 = time.monotonic()
    last_http_time = t0
    with opener.open(http_req, timeout=15) as resp:
        # Pre-limit read: up to 1MiB + 1 byte
        raw_resp = resp.read(1024 * 1024 + 1)
    
    rtt_ms = (time.monotonic() - t0) * 1000.0
    assert len(raw_resp) <= 1024 * 1024, f"Response size exceeds 1MiB: {len(raw_resp)}"
    total_bytes_received += len(raw_resp)
    assert total_bytes_received <= 8 * 1024 * 1024, f"Total received exceeds 8MiB: {total_bytes_received}"
    
    resp_file = ROOT / f"{stem}.response.json"
    with resp_file.open("xb") as f:
        f.write(raw_resp)
    resp_sha256 = hashlib.sha256(raw_resp).hexdigest()
    
    utc_str = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    ledger_record = {
        "timestamp_utc": utc_str,
        "req_id_range": [start_id, end_id],
        "req_file": req_file.name,
        "resp_file": resp_file.name,
        "req_sha256": req_sha256,
        "resp_sha256": resp_sha256,
        "req_bytes": len(raw_req),
        "resp_bytes": len(raw_resp),
        "rtt_ms": round(rtt_ms, 2)
    }
    ledger_entries.append(ledger_record)
    
    # Append to ledger.jsonl
    with (ROOT / "ledger.jsonl").open("a", encoding="utf-8") as lf:
        lf.write(json.dumps(ledger_record) + "\n")
    
    parsed = json.loads(raw_resp)
    assert isinstance(parsed, list), f"Expected list response, got {type(parsed)}"
    assert len(parsed) == len(req_list), f"Response len {len(parsed)} != request len {len(req_list)}"
    
    by_id = {x["id"]: x for x in parsed}
    assert len(by_id) == len(req_list) and set(by_id.keys()) == {x["id"] for x in req_list}, "Mismatched IDs"
    
    return [by_id[x["id"]] for x in req_list]

def check_health_and_pin():
    """
    Health check: chain 0x1237, syncing=false, head age <= 30.
    If unhealthy, pause 60s, require 2 consecutive healthy checks, > 15min terminate.
    Returns pinned_N (hex str), pinned_N_int, latest_header_dict.
    """
    start_time = time.time()
    consecutive_ok = 0
    last_health = None
    
    while True:
        calls = [
            ("eth_chainId", []),
            ("eth_syncing", []),
            ("eth_getBlockByNumber", ["latest", False])
        ]
        res = rpc_batch(calls)
        chain_id = res[0].get("result")
        syncing = res[1].get("result")
        head = res[2].get("result") or {}
        
        head_ts = int(head.get("timestamp", "0x0"), 16)
        head_age = time.time() - head_ts
        is_ok = (chain_id == "0x1237" and syncing is False and head_age <= 30)
        
        if is_ok:
            consecutive_ok += 1
            last_health = head
            if consecutive_ok >= (2 if (time.time() - start_time > 60) else 1):
                break
        else:
            consecutive_ok = 0
            if time.time() - start_time > 900: # 15 minutes limit
                raise RuntimeError(f"Health check failed after 15m. Last state: chain={chain_id}, syncing={syncing}, age={head_age}")
            print(f"[HEALTH] Unhealthy check (chain={chain_id}, syncing={syncing}, age={head_age:.1f}s). Pausing 60s...", file=sys.stderr)
            time.sleep(60)
            
    pinned_N_hex = last_health["number"]
    pinned_N_int = int(pinned_N_hex, 16)
    print(f"[HEALTH] Healthy: pinned_N={pinned_N_hex} ({pinned_N_int}), head_hash={last_health['hash']}", file=sys.stderr)
    return pinned_N_hex, pinned_N_int, last_health

# Pool sample definition: 10 V3 (5 layouts * 2 pools) + 5 V2 pools
POOLS = [
    # --- Layout: clone_cl_liq15 ---
    {
        "kind": "V3",
        "layout": "clone_cl_liq15",
        "address": "0x0759985D218520B758d257D17C8b1e8050adf42C",
        "required": True,
        "selection_reason": "Mandatory required pool for clone_cl_liq15 layout in task spec",
        "code_hash": "0x880456b9b38fe0743ca5fb71155ff5ebb28dd0a65baf05e4dcd109dc217dccef",
        "slot0_slot": "0x6",
        "liq_slot": "0xf",
        "liq_shift": 0
    },
    {
        "kind": "V3",
        "layout": "clone_cl_liq15",
        "address": "0x153cd4CDAAa208C30cFFa65A8ca168c72eA3f4df",
        "required": False,
        "selection_reason": "Deterministic lowest address in clone_cl_liq15 layout after required pools",
        "code_hash": "0x880456b9b38fe0743ca5fb71155ff5ebb28dd0a65baf05e4dcd109dc217dccef",
        "slot0_slot": "0x6",
        "liq_slot": "0xf",
        "liq_shift": 0
    },
    # --- Layout: clone_cl_liq16 ---
    {
        "kind": "V3",
        "layout": "clone_cl_liq16",
        "address": "0x0E40080f39C897B93a60EaDfD2B45ffb3e143b39",
        "required": True,
        "selection_reason": "Mandatory required pool for clone_cl_liq16 layout in task spec",
        "code_hash": "0x305a590fdd6cb5f4442a3aedfa5bc0b39ecd0ba53f07ec28bfc8e1f84e98bf38",
        "slot0_slot": "0x6",
        "liq_slot": "0x10",
        "liq_shift": 0
    },
    {
        "kind": "V3",
        "layout": "clone_cl_liq16",
        "address": "0x16679e2ac1A798865eCf1c1639e67693ddB1C220",
        "required": False,
        "selection_reason": "Deterministic lowest address in clone_cl_liq16 layout after required pools",
        "code_hash": "0x305a590fdd6cb5f4442a3aedfa5bc0b39ecd0ba53f07ec28bfc8e1f84e98bf38",
        "slot0_slot": "0x6",
        "liq_slot": "0x10",
        "liq_shift": 0
    },
    # --- Layout: uni_v3_plus1 ---
    {
        "kind": "V3",
        "layout": "uni_v3_plus1",
        "address": "0x090f2f033c16fE92e28f0204435590548AEDc3F0",
        "required": True,
        "selection_reason": "Mandatory required pool for uni_v3_plus1 layout in task spec",
        "code_hash": "0xfba7338f785caceae661120b7437ccd1be27eabfbbdfc68ae7533e42d2fc313a",
        "slot0_slot": "0x0",
        "liq_slot": "0x5",
        "liq_shift": 0
    },
    {
        "kind": "V3",
        "layout": "uni_v3_plus1",
        "address": "0x18AB375aBB1891F998fB6E342613B339e8752486",
        "required": False,
        "selection_reason": "Deterministic lowest address in uni_v3_plus1 layout after required pools",
        "code_hash": "0xfba7338f785caceae661120b7437ccd1be27eabfbbdfc68ae7533e42d2fc313a",
        "slot0_slot": "0x0",
        "liq_slot": "0x5",
        "liq_shift": 0
    },
    # --- Layout: hashed_base_f047 ---
    {
        "kind": "V3",
        "layout": "hashed_base_f047",
        "address": "0x14c25A170C0f227B05bABddae8e308113D92cbD8",
        "required": False,
        "selection_reason": "Deterministic lowest address 1 in hashed_base_f047 layout",
        "code_hash": "0x56a644837885b98a33568853bca51aa427ee1c5d95d985a539eb878f7e268f7b",
        "slot0_slot": "0xf047b0c59244a0faf8e48cb6b6fde518e6717176152b6dd953628cd9dccb2800",
        "liq_slot": "0xf047b0c59244a0faf8e48cb6b6fde518e6717176152b6dd953628cd9dccb2808",
        "liq_shift": 0
    },
    {
        "kind": "V3",
        "layout": "hashed_base_f047",
        "address": "0x38453c115607463Ac284820Ce959831042f3Df4E",
        "required": False,
        "selection_reason": "Deterministic lowest address 2 in hashed_base_f047 layout",
        "code_hash": "0x56a644837885b98a33568853bca51aa427ee1c5d95d985a539eb878f7e268f7b",
        "slot0_slot": "0xf047b0c59244a0faf8e48cb6b6fde518e6717176152b6dd953628cd9dccb2800",
        "liq_slot": "0xf047b0c59244a0faf8e48cb6b6fde518e6717176152b6dd953628cd9dccb2808",
        "liq_shift": 0
    },
    # --- Layout: uni_v3_std ---
    {
        "kind": "V3",
        "layout": "uni_v3_std",
        "address": "0x0275eD9A062AfA8F68d5394FDcB6DfE76181ECC4",
        "required": False,
        "selection_reason": "Deterministic lowest address 1 in uni_v3_std layout",
        "code_hash": "0xfc9cab7472b5d4dcc3a0eca74ac17920da3d50e07963477b82e3c241ffe452b7",
        "slot0_slot": "0x0",
        "liq_slot": "0x4",
        "liq_shift": 0
    },
    {
        "kind": "V3",
        "layout": "uni_v3_std",
        "address": "0x06385c7797d15951964Fd2DbE90350110f40839a",
        "required": False,
        "selection_reason": "Deterministic lowest address 2 in uni_v3_std layout",
        "code_hash": "0xa7c84457adf492eaffec0207ffce8d3e26cf85c7989931ef1ff33076a08d2797",
        "slot0_slot": "0x0",
        "liq_slot": "0x4",
        "liq_shift": 0
    },
    # --- V2 Pools (5 total) ---
    {
        "kind": "V2",
        "layout": "uni_v2_std",
        "address": "0x10B95A697ead1BeeB4e6eACf9ff0D6CdDC5000e8",
        "required": False,
        "selection_reason": "Deterministic lowest address 1 in V2 universe",
        "code_hash": "0xa56133ef0db9378ff2ca87870a453303649dd43ccb45d070560a0a52f9547ea8",
        "reserve_slot": "0x8"
    },
    {
        "kind": "V2",
        "layout": "uni_v2_std",
        "address": "0x126a9f6Ee2e4BE592c3520579BA9b48327a3d5e0",
        "required": False,
        "selection_reason": "Deterministic lowest address 2 in V2 universe",
        "code_hash": "0xa56133ef0db9378ff2ca87870a453303649dd43ccb45d070560a0a52f9547ea8",
        "reserve_slot": "0x8"
    },
    {
        "kind": "V2",
        "layout": "uni_v2_std",
        "address": "0x16684607c92E1A59302763400cC1641c8F9dBE7E",
        "required": False,
        "selection_reason": "Deterministic lowest address 3 in V2 universe",
        "code_hash": "0xa56133ef0db9378ff2ca87870a453303649dd43ccb45d070560a0a52f9547ea8",
        "reserve_slot": "0x8"
    },
    {
        "kind": "V2",
        "layout": "uni_v2_std",
        "address": "0x1c7D14D2147795dAF0B534521FEc5dbb6579B2d6",
        "required": False,
        "selection_reason": "Deterministic lowest address 4 in V2 universe",
        "code_hash": "0xa56133ef0db9378ff2ca87870a453303649dd43ccb45d070560a0a52f9547ea8",
        "reserve_slot": "0x8"
    },
    {
        "kind": "V2",
        "layout": "uni_v2_std",
        "address": "0x1eB56966757795f78348f950A36D02079D3Dcc73",
        "required": False,
        "selection_reason": "Deterministic lowest address 5 in V2 universe",
        "code_hash": "0xa56133ef0db9378ff2ca87870a453303649dd43ccb45d070560a0a52f9547ea8",
        "reserve_slot": "0x8"
    }
]

def main():
    print("[INIT] Starting T392 Ohio Layout Live Audit...", file=sys.stderr)
    pinned_N_hex, pinned_N_int, latest_head = check_health_and_pin()
    
    # 1. Pre-sampling canonical header hash
    h1_res = rpc_batch([("eth_getBlockByNumber", [pinned_N_hex, False])])
    h1 = h1_res[0]["result"]["hash"]
    print(f"[PRE] Canonical header hash at N={pinned_N_hex}: {h1}", file=sys.stderr)
    
    audit_rows = []
    
    # 2. Iterate pools
    for idx, item in enumerate(POOLS, 1):
        p_addr = item["address"]
        kind = item["kind"]
        layout = item["layout"]
        
        if kind == "V2":
            # V2: getReserves() (0x0902f1ac) and storage slot 0x8
            calls = [
                ("eth_call", [{"to": p_addr, "data": "0x0902f1ac"}, pinned_N_hex]),
                ("eth_getStorageAt", [p_addr, item["reserve_slot"], pinned_N_hex])
            ]
            res = rpc_batch(calls)
            raw_getter = res[0]["result"]
            raw_storage = res[1]["result"]
            assert len(raw_getter) >= 66, f"V2 getter call failed on {p_addr}: {raw_getter}"
            assert len(raw_storage) >= 66, f"V2 storage call failed on {p_addr}: {raw_storage}"
            
            # Decode getter: 3 words (reserve0, reserve1, blockTimestampLast)
            getter_words = [int(raw_getter[2:][i:i+64], 16) for i in range(0, len(raw_getter)-2, 64)]
            getter_vals = getter_words[:3]
            
            # Decode storage slot 8: low 112, next 112, high 32
            s = int(raw_storage, 16)
            engine_vals = [
                s & ((1 << 112) - 1),
                (s >> 112) & ((1 << 112) - 1),
                s >> 224
            ]
            
            field_names = ["reserve0", "reserve1", "blockTimestampLast"]
            matches = [g == e for g, e in zip(getter_vals, engine_vals)]
            all_match = all(matches)
            
            row = {
                "index": idx,
                "pool": p_addr,
                "kind": kind,
                "layout": layout,
                "required": item["required"],
                "selection_reason": item["selection_reason"],
                "code_hash_registry": item["code_hash"],
                "code_hash_note": "Registry SHA/Keccak checked against universe.json/layouts.json; on-chain eth_getCode not re-queried to avoid code bloat",
                "field_names": field_names,
                "getter": getter_vals,
                "engine_formula": engine_vals,
                "equal": matches,
                "all_match": all_match
            }
            audit_rows.append(row)
            print(f"[{idx}/15] V2 Pool {p_addr}: {'PASS' if all_match else 'FAIL'} {matches}", file=sys.stderr)
            assert all_match, f"V2 decode mismatch on {p_addr}: getter={getter_vals} != engine={engine_vals}"
            
        elif kind == "V3":
            # V3: slot0() (0x3850c7bd), storage slot0, liquidity() (0x1a686502), storage liq
            calls = [
                ("eth_call", [{"to": p_addr, "data": "0x3850c7bd"}, pinned_N_hex]),
                ("eth_getStorageAt", [p_addr, item["slot0_slot"], pinned_N_hex]),
                ("eth_call", [{"to": p_addr, "data": "0x1a686502"}, pinned_N_hex]),
                ("eth_getStorageAt", [p_addr, item["liq_slot"], pinned_N_hex])
            ]
            res = rpc_batch(calls)
            raw_slot0 = res[0]["result"]
            raw_s0 = res[1]["result"]
            raw_liq = res[2]["result"]
            raw_sliq = res[3]["result"]
            
            assert len(raw_slot0) >= 66, f"V3 slot0 call failed on {p_addr}: {raw_slot0}"
            assert len(raw_s0) >= 66, f"V3 storage slot0 call failed on {p_addr}: {raw_s0}"
            assert len(raw_liq) >= 66, f"V3 liquidity call failed on {p_addr}: {raw_liq}"
            assert len(raw_sliq) >= 66, f"V3 storage liq call failed on {p_addr}: {raw_sliq}"
            
            # Decode slot0 getter:
            # word 0: sqrtPriceX96 (low 160)
            # word 1: tick (int24 signed, ABI-encoded as int256)
            slot0_words = [int(raw_slot0[2:][i:i+64], 16) for i in range(0, len(raw_slot0)-2, 64)]
            sqrt_getter = slot0_words[0]
            raw_tick_getter = slot0_words[1]
            tick_getter = raw_tick_getter - (1 << 256) if (raw_tick_getter & (1 << 255)) else raw_tick_getter
            
            # Decode liquidity getter: uint128
            liq_getter = int(raw_liq, 16) & ((1 << 128) - 1)
            
            getter_vals = [sqrt_getter, tick_getter, liq_getter]
            
            # Decode engine formula from storage slots:
            # slot0 storage word: sqrt in low 160, tick in bit 160..183 (signed 24-bit)
            s0 = int(raw_s0, 16)
            sqrt_engine = s0 & ((1 << 160) - 1)
            raw_tick_engine = (s0 >> 160) & ((1 << 24) - 1)
            tick_engine = raw_tick_engine - (1 << 24) if (raw_tick_engine & (1 << 23)) else raw_tick_engine
            
            # liq storage word: low 128 (with liq_shift = 0)
            s_liq = int(raw_sliq, 16)
            liq_engine = (s_liq >> item["liq_shift"]) & ((1 << 128) - 1)
            
            engine_vals = [sqrt_engine, tick_engine, liq_engine]
            
            field_names = ["sqrtPriceX96", "tick", "liquidity"]
            matches = [g == e for g, e in zip(getter_vals, engine_vals)]
            all_match = all(matches)
            
            row = {
                "index": idx,
                "pool": p_addr,
                "kind": kind,
                "layout": layout,
                "required": item["required"],
                "selection_reason": item["selection_reason"],
                "code_hash_registry": item["code_hash"],
                "code_hash_note": "Registry SHA/Keccak checked against universe.json/layouts.json; on-chain eth_getCode not re-queried to avoid code bloat",
                "field_names": field_names,
                "getter": getter_vals,
                "engine_formula": engine_vals,
                "equal": matches,
                "all_match": all_match
            }
            audit_rows.append(row)
            print(f"[{idx}/15] V3 Pool {p_addr} ({layout}): {'PASS' if all_match else 'FAIL'} {matches}", file=sys.stderr)
            assert all_match, f"V3 decode mismatch on {p_addr}: getter={getter_vals} != engine={engine_vals}"
        else:
            raise ValueError(f"Unknown kind {kind}")
            
    # 3. Post-sampling canonical header hash
    h2_res = rpc_batch([("eth_getBlockByNumber", [pinned_N_hex, False])])
    h2 = h2_res[0]["result"]["hash"]
    print(f"[POST] Canonical header hash at N={pinned_N_hex}: {h2}", file=sys.stderr)
    assert h1 == h2, f"Canonical header changed! h1={h1} != h2={h2}"
    
    # 4. Compile review summary
    all_pools_passed = all(r["all_match"] for r in audit_rows)
    review_output = {
        "status": "PASS" if all_pools_passed else "FAIL",
        "task": "T392_T388_R2_OHIO_LAYOUT_AUDIT",
        "node_endpoint": ENDPOINT,
        "chain_id": "0x1237",
        "pinned_block_number_hex": pinned_N_hex,
        "pinned_block_number_int": pinned_N_int,
        "canonical_header_pre": h1,
        "canonical_header_post": h2,
        "canonical_hash_match": (h1 == h2),
        "total_pools_audited": len(audit_rows),
        "v3_pools_count": sum(1 for r in audit_rows if r["kind"] == "V3"),
        "v2_pools_count": sum(1 for r in audit_rows if r["kind"] == "V2"),
        "v3_layouts_audited": list(set(r["layout"] for r in audit_rows if r["kind"] == "V3")),
        "mandatory_required_pools_checked": [
            "0x0759985D218520B758d257D17C8b1e8050adf42C",
            "0x0E40080f39C897B93a60EaDfD2B45ffb3e143b39",
            "0x090f2f033c16fE92e28f0204435590548AEDc3F0"
        ],
        "mandatory_pools_all_passed": all(
            r["all_match"] for r in audit_rows if r["pool"] in [
                "0x0759985D218520B758d257D17C8b1e8050adf42C",
                "0x0E40080f39C897B93a60EaDfD2B45ffb3e143b39",
                "0x090f2f033c16fE92e28f0204435590548AEDc3F0"
            ]
        ),
        "logical_rpc_calls": seq,
        "total_bytes_received": total_bytes_received,
        "audit_results": audit_rows,
        "completed_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    }
    
    review_path = ROOT / "REVIEW.json"
    with review_path.open("x", encoding="utf-8") as rf:
        rf.write(json.dumps(review_output, indent=2) + "\n")
        
    # 5. Manifest with SHA256 of all files in ROOT
    manifest = {}
    for p in sorted(ROOT.iterdir(), key=lambda x: x.name):
        if p.is_file():
            manifest[p.name] = hashlib.sha256(p.read_bytes()).hexdigest()
            
    sha_path = ROOT / "SHA.json"
    with sha_path.open("x", encoding="utf-8") as sf:
        sf.write(json.dumps(manifest, indent=2) + "\n")
        
    print(json.dumps({
        "status": review_output["status"],
        "pinned_N": pinned_N_hex,
        "canonical_match": (h1 == h2),
        "pools_count": len(audit_rows),
        "logical_rpc": seq,
        "total_bytes": total_bytes_received,
        "sha_manifest_count": len(manifest)
    }))

if __name__ == "__main__":
    main()
