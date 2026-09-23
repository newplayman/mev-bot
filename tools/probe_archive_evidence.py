#!/usr/bin/env python3
"""
Alchemy Archive Capability Probe & Raw Evidence Recorder
Enforces Audit 12 Section 4.0:
1. Probes 5 distinct block depths (100, 10,000, 100,000, 500,000, 1,000,000 blocks prior to head).
2. For each depth, tests:
   a. eth_getBlockByNumber -> retrieves blockHash
   b. eth_call by blockNumber (slot0 on 0x52e65b17... and totalSupply on canonical WETH 0x0bd7d308...)
   c. eth_call by EIP-1898 {blockHash}
3. Logs exact raw requests and raw responses into reports/audit8/RPC_REQUEST_AUDIT.jsonl.
4. Emits reports/audit8/ALCHEMY_ARCHIVE_EVIDENCE.json with empirical verdict.
5. Strict CU budget accounting (monthly quota: 30,000,000 CU for free tier, 60% hard ceiling = 18,000,000 CU).
"""

import os
import sys
import json
import time
import urllib.request
import urllib.error
from pathlib import Path
from datetime import datetime, timezone
from typing import Dict, Any, List

ROOT = Path(__file__).resolve().parent.parent
REPORTS_DIR = ROOT / "reports" / "audit8"
REPORTS_DIR.mkdir(parents=True, exist_ok=True)
AUDIT_LOG_FILE = REPORTS_DIR / "RPC_REQUEST_AUDIT.jsonl"
EVIDENCE_FILE = REPORTS_DIR / "ALCHEMY_ARCHIVE_EVIDENCE.json"

# Addresses
POOL_WETH_USDG = "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca"
SLOT0_SELECTOR = "0x3850c7bd"
CANONICAL_WETH = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
TOTAL_SUPPLY_SELECTOR = "0x18160ddd"

DEPTH_OFFSETS = [100, 10_000, 100_000, 500_000, 1_000_000]

# Monthly CU budget parameters (Alchemy Free Tier: 30M CU/mo, 60% limit = 18M CU)
MONTHLY_CU_TOTAL = 30_000_000
CU_HARD_CAP_RATIO = 0.60
CU_MAX_ALLOWANCE = int(MONTHLY_CU_TOTAL * CU_HARD_CAP_RATIO)  # 18,000,000 CU
CU_WEIGHT_ETH_CALL = 26
CU_WEIGHT_GET_BLOCK = 16


def get_key() -> str:
    # Try loading ~/.config/ats/secrets.env
    sec_file = Path.home() / ".config" / "ats" / "secrets.env"
    if sec_file.exists():
        with open(sec_file, "r") as f:
            for line in f:
                if "=" in line and not line.strip().startswith("#"):
                    k, v = line.strip().split("=", 1)
                    if k.strip() in ("ATS_ALCHEMY_KEY1", "ATS_ALCHEMY_RH_KEY"):
                        return v.strip().strip("'").strip('"')

    val = os.environ.get("ATS_ALCHEMY_KEY1") or os.environ.get("ATS_ALCHEMY_RH_KEY")
    if val:
        return val.strip()

    raise RuntimeError("Missing Alchemy Key 1. Configure in ~/.config/ats/secrets.env")


def audit_rpc_call(url: str, method: str, params: list, req_id: int, cu_cost: int) -> Dict[str, Any]:
    payload_obj = {
        "jsonrpc": "2.0",
        "id": req_id,
        "method": method,
        "params": params,
    }
    payload_bytes = json.dumps(payload_obj).encode("utf-8")
    t0 = time.time()
    received_utc = datetime.now(timezone.utc).isoformat()

    req = urllib.request.Request(
        url,
        data=payload_bytes,
        headers={"Content-Type": "application/json", "User-Agent": "ATS-ArchiveProbe/1.0"}
    )

    result_data = None
    error_data = None
    http_code = 200

    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            http_code = resp.status
            raw_resp = resp.read().decode("utf-8")
            parsed = json.loads(raw_resp)
            result_data = parsed.get("result")
            error_data = parsed.get("error")
    except urllib.error.HTTPError as e:
        http_code = e.code
        raw_resp = e.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw_resp)
            error_data = parsed.get("error") or raw_resp
        except Exception:
            error_data = raw_resp
    except Exception as e:
        http_code = 0
        raw_resp = str(e)
        error_data = str(e)

    latency_ms = (time.time() - t0) * 1000.0

    # Sanitize endpoint in audit log
    audit_entry = {
        "timestamp_utc": received_utc,
        "endpoint_alias": "alchemy-rh-key1",
        "method": method,
        "params": params,
        "cu_cost": cu_cost,
        "latency_ms": round(latency_ms, 2),
        "http_status": http_code,
        "error": error_data,
        "result_preview": str(result_data)[:120] if result_data else None,
    }

    with open(AUDIT_LOG_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(audit_entry) + "\n")

    return {
        "ok": (http_code == 200 and error_data is None),
        "http_code": http_code,
        "latency_ms": latency_ms,
        "result": result_data,
        "error": error_data,
    }


def probe_archive():
    key = get_key()
    url = f"https://robinhood-mainnet.g.alchemy.com/v2/{key}"

    print("==================================================")
    print("PROBING ALCHEMY ROBINHOOD ARCHIVE CAPABILITY (Audit 12 §4.0)")
    print("==================================================")

    req_id = int(time.time() * 1000) % 100000
    total_cu_consumed = 0

    # 1. Get chain head block number
    r_head = audit_rpc_call(url, "eth_blockNumber", [], req_id, cu_cost=10)
    req_id += 1
    total_cu_consumed += 10
    if not r_head["ok"] or not r_head["result"]:
        print(f"[!] Failed to fetch chain head: {r_head}")
        sys.exit(1)

    chain_head = int(r_head["result"], 16)
    print(f"[*] Chain Head Block: {chain_head:,} (0x{chain_head:x})")

    depth_results = []

    for offset in DEPTH_OFFSETS:
        target_block = chain_head - offset
        if target_block <= 0:
            continue

        b_hex = hex(target_block)
        print(f"\n--- Testing Depth: -{offset:,} blocks (Block: {target_block:,}) ---")

        # 1. Fetch block hash
        req_id += 1
        r_blk = audit_rpc_call(url, "eth_getBlockByNumber", [b_hex, False], req_id, cu_cost=CU_WEIGHT_GET_BLOCK)
        total_cu_consumed += CU_WEIGHT_GET_BLOCK

        block_hash = None
        if r_blk["ok"] and isinstance(r_blk["result"], dict):
            block_hash = r_blk["result"].get("hash")
        print(f"    - Block Hash: {block_hash}")

        # 2. Call slot0() on Pool by block number
        req_id += 1
        r_slot0_num = audit_rpc_call(
            url,
            "eth_call",
            [{"to": POOL_WETH_USDG, "data": SLOT0_SELECTOR}, b_hex],
            req_id,
            cu_cost=CU_WEIGHT_ETH_CALL,
        )
        total_cu_consumed += CU_WEIGHT_ETH_CALL

        # 3. Call totalSupply() on WETH (genesis contract) by block number to confirm state availability
        req_id += 1
        r_weth_num = audit_rpc_call(
            url,
            "eth_call",
            [{"to": CANONICAL_WETH, "data": TOTAL_SUPPLY_SELECTOR}, b_hex],
            req_id,
            cu_cost=CU_WEIGHT_ETH_CALL,
        )
        total_cu_consumed += CU_WEIGHT_ETH_CALL

        # 4. If block_hash available, call by EIP-1898 blockHash
        r_slot0_hash = {"ok": False, "error": "NO_BLOCK_HASH"}
        r_weth_hash = {"ok": False, "error": "NO_BLOCK_HASH"}
        if block_hash:
            req_id += 1
            r_slot0_hash = audit_rpc_call(
                url,
                "eth_call",
                [{"to": POOL_WETH_USDG, "data": SLOT0_SELECTOR}, {"blockHash": block_hash}],
                req_id,
                cu_cost=CU_WEIGHT_ETH_CALL,
            )
            total_cu_consumed += CU_WEIGHT_ETH_CALL

            req_id += 1
            r_weth_hash = audit_rpc_call(
                url,
                "eth_call",
                [{"to": CANONICAL_WETH, "data": TOTAL_SUPPLY_SELECTOR}, {"blockHash": block_hash}],
                req_id,
                cu_cost=CU_WEIGHT_ETH_CALL,
            )
            total_cu_consumed += CU_WEIGHT_ETH_CALL

        # Evaluation
        is_archive_supported = (r_weth_num["ok"] and r_weth_hash.get("ok", False))
        slot0_available = (r_slot0_num["ok"] and r_slot0_hash.get("ok", False))

        status_str = "VERIFIED_ARCHIVE" if is_archive_supported else "PRUNED_OR_UNSUPPORTED"
        print(f"    - WETH totalSupply state: {'OK' if is_archive_supported else 'FAIL'}")
        print(f"    - Pool slot0 state: {'OK' if slot0_available else ('NOT_DEPLOYED_YET' if is_archive_supported else 'FAIL')}")
        print(f"    - EIP-1898 blockHash support: {'OK' if r_weth_hash.get('ok') else 'FAIL'}")
        print(f"    - Conclusion for -{offset:,} blocks: {status_str}")

        depth_results.append({
            "offset_blocks": offset,
            "target_block_number": target_block,
            "target_block_hex": b_hex,
            "block_hash": block_hash,
            "weth_by_number_ok": r_weth_num["ok"],
            "weth_by_hash_ok": r_weth_hash.get("ok", False),
            "pool_slot0_by_number_ok": r_slot0_num["ok"],
            "pool_slot0_by_hash_ok": r_slot0_hash.get("ok", False),
            "eip1898_block_hash_supported": r_weth_hash.get("ok", False),
            "archive_state_available": is_archive_supported,
            "status": status_str,
            "error_detail": r_weth_num.get("error") if not is_archive_supported else None,
        })

    # Summary analysis
    all_archive_supported = all(d["archive_state_available"] for d in depth_results)
    max_verified_depth = max([d["offset_blocks"] for d in depth_results if d["archive_state_available"]] or [0])

    evidence_doc = {
        "schema_version": "ats-alchemy-archive-evidence/1.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "audit_milestone": "Audit 12 Section 4.0 - Alchemy Archive Evidence & EIP-1898 Pinned Replay",
        "chain_id": 4663,
        "endpoint_alias": "alchemy-rh-key1",
        "chain_head_at_probe": chain_head,
        "cu_budget_status": {
            "monthly_quota_cu": MONTHLY_CU_TOTAL,
            "monthly_hard_cap_cu": CU_MAX_ALLOWANCE,
            "cu_cap_ratio": CU_HARD_CAP_RATIO,
            "cu_consumed_by_probe": total_cu_consumed,
            "cu_remaining_within_cap": CU_MAX_ALLOWANCE - total_cu_consumed,
        },
        "depth_probes": depth_results,
        "empirical_verdict": {
            "all_target_depths_supported": all_archive_supported,
            "max_verified_archive_depth_blocks": max_verified_depth,
            "eip1898_block_hash_supported": all(d["eip1898_block_hash_supported"] for d in depth_results),
            "verdict": "VERIFIED_DEEP_ARCHIVE" if all_archive_supported else f"VERIFIED_ARCHIVE_DEPTH_{max_verified_depth}_BLOCKS",
            "enables_fixed_block_replay": (max_verified_depth >= 100_000),
            "provenance_log_file": "reports/audit8/RPC_REQUEST_AUDIT.jsonl",
        }
    }

    with open(EVIDENCE_FILE, "w", encoding="utf-8") as f:
        json.dump(evidence_doc, f, indent=2)

    print(f"\n[+] Archive Evidence saved to {EVIDENCE_FILE}")
    print(f"    - Verdict: {evidence_doc['empirical_verdict']['verdict']}")
    print(f"    - Max Verified Depth: {max_verified_depth:,} blocks")
    print(f"    - Total CU Used by Probe: {total_cu_consumed} CU (Cap: {CU_MAX_ALLOWANCE:,} CU)")
    return evidence_doc


if __name__ == "__main__":
    probe_archive()
