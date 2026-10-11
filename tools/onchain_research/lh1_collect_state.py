#!/usr/bin/env python3
"""Collect bounded, historical pool snapshots with a local-freshness gate."""
import argparse
import fcntl
import hashlib
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from lh1_head_gate import probe
from keccak_topic import keccak256

POOL_MANAGER = "0x8366a39cc670b4001a1121b8f6a443a643e40951"
V2_TOKEN0 = "0x0dfe1681"
V2_TOKEN1 = "0xd21220a7"
V2_RESERVES = "0x0902f1ac"
EXTSLOAD_SELECTOR = "0x" + keccak256(b"extsload(bytes32)").hex()[:8]


def slot_base(pool_id):
    pool = bytes.fromhex(pool_id[2:])
    return int.from_bytes(keccak256(pool + (6).to_bytes(32, "big")), "big")


def snapshot_blocks(block_number):
    return {"liquidation_block": block_number,
            "tminus60_approx_b528": block_number - 528,
            "liquidation_preblock": block_number - 1,
            "post_liquidation_10min_approx_b6000": block_number + 6000}


def parse_pools(tx):
    pools = {}
    for event in tx.get("v2_swap_events_fresh_receipt", []) or []:
        pool = event.get("pool")
        if isinstance(pool, str):
            pools.setdefault(pool.lower(), {"protocol": "v2", "pool": pool.lower(), "pool_id": None})
    for event in tx.get("v4_swap_events_fresh_receipt", []) or []:
        pool_id = event.get("pool_id")
        pool = event.get("pool")
        if isinstance(pool_id, str) and isinstance(pool, str):
            pools.setdefault((pool.lower(), pool_id.lower()),
                             {"protocol": "v4", "pool": pool.lower(), "pool_id": pool_id.lower()})
    return list(pools.values())


def _rpc_batch(url, calls, timeout_s=12.0):
    requests = [{"jsonrpc": "2.0", "id": i + 1, "method": method, "params": params}
                for i, (method, params, _) in enumerate(calls)]
    body = json.dumps(requests, separators=(",", ":")).encode()
    request = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    started = time.time_ns()
    with urllib.request.urlopen(request, timeout=timeout_s) as response:
        raw = response.read()
        http_status = response.status
    parsed = json.loads(raw)
    if not isinstance(parsed, list):
        raise ValueError("batch response is not a list")
    by_id = {item.get("id"): item for item in parsed if isinstance(item, dict)}
    records = []
    for request_obj, (_, _, label) in zip(requests, calls):
        response_obj = by_id.get(request_obj["id"])
        records.append({"id": request_obj["id"], "label": label, "method": request_obj["method"],
                        "params": request_obj["params"], "request": request_obj,
                        "response": response_obj, "id_match": response_obj is not None
                        and response_obj.get("id") == request_obj["id"]})
    return {"started_utc_ns": started, "http_status": http_status,
            "request_body": body.decode(), "response_body": raw.decode(),
            "request_sha256": hashlib.sha256(body).hexdigest(),
            "response_sha256": hashlib.sha256(raw).hexdigest(), "calls": records}


def _result(call_record):
    response = call_record.get("response") or {}
    if "error" in response:
        return None
    return response.get("result")


def collect(summary_path, out_dir, deadline_utc, url="http://127.0.0.1:8547"):
    out_dir.mkdir(parents=True, exist_ok=True)
    checkpoint_path = out_dir / "checkpoint.json"
    ledger_path = out_dir / "rpc-ledger.jsonl"
    state_path = out_dir / "pool-state.jsonl"
    lease_path = Path.home() / "mev-research/liq/family-node-shared.lock"
    summary = json.loads(summary_path.read_text())
    transactions = [tx for tx in summary["transactions"]
                    if tx.get("verified_trace") and tx.get("receipt_flows_verified")]
    transactions.sort(key=lambda tx: (int(tx["source_block"]), int(tx.get("source_txIndex", 0)), tx["tx"]))
    last_tx = None
    if checkpoint_path.exists():
        try:
            last_tx = json.loads(checkpoint_path.read_text()).get("last_completed_tx")
        except (ValueError, OSError):
            last_tx = None
    resume = last_tx is None
    deadline = datetime.fromisoformat(deadline_utc.replace("Z", "+00:00")).timestamp()

    for tx in transactions:
        if not resume:
            if tx["tx"].lower() == str(last_tx).lower():
                resume = True
            continue
        if time.time() >= deadline:
            return {"state": "DEADLINE", "last_completed_tx": last_tx}
        pools = parse_pools(tx)
        checkpoint_label = f"{tx['tx']}/state-batch"
        while True:
            with lease_path.open("a+") as lease:
                try:
                    fcntl.flock(lease.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    time.sleep(60)
                    continue
                gate = probe(url, checkpoint=checkpoint_label)
                with ledger_path.open("a") as ledger:
                    ledger.write(json.dumps({"kind": "gate", "tx": tx["tx"], **gate.__dict__},
                                            sort_keys=True, separators=(",", ":")) + "\n")
                if gate.state != "PASS":
                    fcntl.flock(lease.fileno(), fcntl.LOCK_UN)
                    if time.time() + 60 >= deadline:
                        return {"state": "PAUSED_AT_DEADLINE", "reason": gate.reason,
                                "last_completed_tx": last_tx}
                    time.sleep(60)
                    continue

                block_number = int(tx["source_block"])
                target_blocks = snapshot_blocks(block_number)
                calls = []
                for label, block in target_blocks.items():
                    calls.append(("eth_getBlockByNumber", [hex(block), False], f"{label}:header"))
                for pool in pools:
                    for label, block in target_blocks.items():
                        if pool["protocol"] == "v2":
                            calls.extend([
                                ("eth_call", [{"to": pool["pool"], "data": V2_TOKEN0}, hex(block)], f"{label}:v2_token0:{pool['pool']}"),
                                ("eth_call", [{"to": pool["pool"], "data": V2_TOKEN1}, hex(block)], f"{label}:v2_token1:{pool['pool']}"),
                                ("eth_call", [{"to": pool["pool"], "data": V2_RESERVES}, hex(block)], f"{label}:v2_reserves:{pool['pool']}"),
                            ])
                        else:
                            base = slot_base(pool["pool_id"])
                            for slot_name, slot in (("slot0", base), ("liquidity", base + 3)):
                                calldata = EXTSLOAD_SELECTOR + hex(slot)[2:].zfill(64)
                                calls.append(("eth_call", [{"to": pool["pool"], "data": calldata}, hex(block)],
                                              f"{label}:v4_{slot_name}:{pool['pool_id']}"))
                if len(calls) > 100:
                    fcntl.flock(lease.fileno(), fcntl.LOCK_UN)
                    return {"state": "BATCH_LIMIT", "tx": tx["tx"], "batch_calls": len(calls),
                            "last_completed_tx": last_tx}
                try:
                    raw_batch = _rpc_batch(url, calls)
                except Exception as exc:
                    with ledger_path.open("a") as ledger:
                        ledger.write(json.dumps({"kind": "batch_error", "tx": tx["tx"],
                                                 "error_type": type(exc).__name__},
                                                sort_keys=True, separators=(",", ":")) + "\n")
                    fcntl.flock(lease.fileno(), fcntl.LOCK_UN)
                    return {"state": "BATCH_ERROR", "tx": tx["tx"], "error_type": type(exc).__name__,
                            "last_completed_tx": last_tx}
                with ledger_path.open("a") as ledger:
                    ledger.write(json.dumps({"kind": "rpc_batch", "tx": tx["tx"], **raw_batch},
                                            sort_keys=True, separators=(",", ":")) + "\n")
                values = {item["label"]: _result(item) for item in raw_batch["calls"]}
                record = {"tx": tx["tx"], "block": block_number, "tx_index": tx.get("source_txIndex"),
                          "source_block_hash": tx.get("block_hash"), "pools": pools,
                          "tminus60_basis": "B-528 approximate; target header timestamp recorded",
                          "state_values": values,
                          "hook_status": "UNKNOWN: Initialize binding not collected",
                          "tick_liquidity_net": "UNKNOWN: tickSpacing and initialized tick map not yet bound",
                          "snapshot_state": "COLLECTED" if all(v is not None for v in values.values()) else "PARTIAL"}
                with state_path.open("a") as states:
                    states.write(json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n")
                last_tx = tx["tx"]
                checkpoint_path.write_text(json.dumps({"last_completed_tx": last_tx,
                                                       "last_completed_block": block_number,
                                                       "next_pool_index": 0,
                                                       "completed_utc_ns": time.time_ns()},
                                                      sort_keys=True) + "\n")
                fcntl.flock(lease.fileno(), fcntl.LOCK_UN)
                print(json.dumps({"checkpoint": last_tx, "state": record["snapshot_state"],
                                  "calls": len(calls), "gate_age_seconds": gate.age_seconds},
                                 sort_keys=True), flush=True)
                break
    return {"state": "COMPLETE", "completed_tx_count": len(transactions), "last_completed_tx": last_tx}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--summary", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--deadline-utc", required=True)
    parser.add_argument("--rpc", default="http://127.0.0.1:8547")
    args = parser.parse_args()
    result = collect(args.summary, args.out, args.deadline_utc, args.rpc)
    print(json.dumps(result, sort_keys=True), flush=True)
    return 0 if result["state"] == "COMPLETE" else 2


if __name__ == "__main__":
    raise SystemExit(main())
