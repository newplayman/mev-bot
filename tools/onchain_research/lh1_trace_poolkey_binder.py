#!/usr/bin/env python3
"""Merge canonical Initialize events and trace-extracted PoolKeys into canonical-equivalent bindings."""
import argparse
import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List

from keccak_topic import keccak256
from lh1_trace_poolkey import (
    POOL_MANAGER,
    extract_trace_v4_swaps,
    make_pool_binding_from_trace,
)


def bind_pools(
    trace_raw_path: Path,
    canonical_init_path: Path,
    output_path: Path,
    ledger_output_path: Path,
) -> Dict[str, Any]:
    # 1. Load canonical initializations
    bindings: Dict[str, Dict[str, Any]] = {}
    if canonical_init_path and Path(canonical_init_path).is_file():
        for line in Path(canonical_init_path).read_text().splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            pid = row.get("pool_id", "").lower()
            if pid and row.get("canonical_status") == "VERIFIED":
                if "binding_source" not in row:
                    row["binding_source"] = "CANONICAL_INITIALIZE"
                bindings[pid] = row

    # 2. Parse trace raw file to find PoolManager.swap calls and extract PoolKeys
    # Also index block and tx receipts for block hash and tx index
    tx_meta: Dict[str, Dict[str, Any]] = {}
    traces_by_tx: Dict[str, Dict[str, Any]] = {}

    for line in Path(trace_raw_path).read_text().splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        tx = record.get("tx", "").lower()
        req_res = record.get("request_result", {})
        method = req_res.get("method")
        res = req_res.get("response", {}).get("result")

        if method == "eth_getTransactionReceipt" and isinstance(res, dict):
            tx_meta.setdefault(tx, {})["block_hash"] = res.get("blockHash", "").lower()
            tx_meta.setdefault(tx, {})["block_number"] = int(res.get("blockNumber", "0x0"), 16)
            tx_meta.setdefault(tx, {})["transaction_index"] = int(res.get("transactionIndex", "0x0"), 16)
            tx_meta.setdefault(tx, {})["receipt_sha256"] = req_res.get("response_sha256")
        elif method == "debug_traceTransaction" and isinstance(res, dict):
            traces_by_tx[tx] = {
                "trace": res,
                "request_sha256": req_res.get("request_sha256"),
                "response_sha256": req_res.get("response_sha256"),
            }

    # 3. For any pool_id not yet bound, extract PoolKey from traces
    trace_bindings_count = 0
    ledger_entries = []

    for tx, trace_data in sorted(traces_by_tx.items()):
        meta = tx_meta.get(tx, {})
        b_num = meta.get("block_number", 0)
        b_hash = meta.get("block_hash", "")
        tx_idx = meta.get("transaction_index", 0)

        swaps = extract_trace_v4_swaps(trace_data["trace"], POOL_MANAGER)
        for s in swaps:
            pid = s["pool_id"].lower()
            if pid not in bindings:
                # Create binding
                binding = make_pool_binding_from_trace(
                    pool_info=s,
                    tx_hash=tx,
                    block_number=b_num,
                    block_hash=b_hash,
                    transaction_index=tx_idx,
                    source_request_sha256=trace_data.get("request_sha256"),
                    source_response_sha256=trace_data.get("response_sha256"),
                    emitter=POOL_MANAGER,
                )
                bindings[pid] = binding
                trace_bindings_count += 1

                ledger_entries.append({
                    "kind": "TRACE_POOLKEY_KECCAK",
                    "pool_id": pid,
                    "pool_key": {
                        "currency0": binding["currency0"],
                        "currency1": binding["currency1"],
                        "fee": binding["fee_raw"],
                        "tick_spacing": binding["tick_spacing"],
                        "hooks": binding["hooks"],
                    },
                    "tx_hash": tx,
                    "block_number": b_num,
                    "block_hash": b_hash,
                    "raw_pool_key_hex": s["pool_key_hex"],
                    "keccak_verified": True,
                })

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w") as out:
        for pid in sorted(bindings):
            out.write(json.dumps(bindings[pid], sort_keys=True, separators=(",", ":")) + "\n")

    if ledger_output_path:
        ledger_output_path = Path(ledger_output_path)
        ledger_output_path.parent.mkdir(parents=True, exist_ok=True)
        with ledger_output_path.open("w") as lout:
            for entry in ledger_entries:
                lout.write(json.dumps(entry, sort_keys=True, separators=(",", ":")) + "\n")

    return {
        "total_bindings": len(bindings),
        "trace_bindings": trace_bindings_count,
        "canonical_bindings": len(bindings) - trace_bindings_count,
        "bound_pool_ids": sorted(bindings.keys()),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trace-raw", type=Path, required=True)
    parser.add_argument("--canonical-init", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--ledger-out", type=Path)
    args = parser.parse_args()

    result = bind_pools(args.trace_raw, args.canonical_init, args.out, args.ledger_out)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
