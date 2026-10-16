#!/usr/bin/env python3
"""Run two bounded read-only historical balance supplements through T377's collector."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import resource
import sys
from collections import Counter

from closure_contracts import loan_net_status
from safe_tax_collector_v3 import SafeRPCCollector, exclusive_bytes
from tax_evidence import (
    EXECUTOR, OWNER, RUNTIME_SHA256, SUCCESS_SEQUENCES, augment_balance_params,
    balance_observations, event_signature, load_raw_pairs, summarize_case, transfer_events, validate_overrides,
)


AMD_ROOT = "/data2/liq-t377-luna-20261016T055950Z"
PACER_ROOT = "/data2/liq-m3-four-gates-20261016T003232Z"


def json_bytes(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8") + b"\n"


def require_ok(result):
    if result.status != "OK" or result.response is None:
        raise RuntimeError(f"RPC result UNKNOWN for {result.request.get('method')}: {result.reason}")
    return result.response.get("result")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--enable-loopback-8547", action="store_true", required=True)
    args = parser.parse_args()
    resource.setrlimit(resource.RLIMIT_AS, (4 * 1024 * 1024 * 1024, 4 * 1024 * 1024 * 1024))
    sys.path.insert(0, PACER_ROOT)
    import rpc_pacer

    if not callable(getattr(rpc_pacer, "claim", None)):
        raise RuntimeError("shared pacer claim(task) missing")
    input_root = os.path.join(AMD_ROOT, "inputs")
    pairs = load_raw_pairs(os.path.join(input_root, "raw_requests"), os.path.join(input_root, "raw_responses"))
    old_analyses = {}
    for sim_id, trace_id in SUCCESS_SEQUENCES:
        old_analyses[sim_id] = summarize_case(pairs, sim_id, trace_id)
    run_name = "run-" + dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ") + f"-pid{os.getpid()}"
    run_path = os.path.join(AMD_ROOT, "online_runs", run_name)
    print(json.dumps({"run_path": run_path, "pid": os.getpid(), "priority_target": 10, "rss_limit_bytes": 4 * 1024**3}, sort_keys=True))
    collector = SafeRPCCollector(run_path, rpc_pacer, online_enabled=args.enable_loopback_8547)
    prior_calls = 0
    prior_bytes = 0
    for prior_name in sorted(os.listdir(os.path.join(AMD_ROOT, "online_runs"))):
        prior_ledger = os.path.join(AMD_ROOT, "online_runs", prior_name, "rpc_ledger.jsonl")
        if not os.path.isfile(prior_ledger):
            continue
        for line in open(prior_ledger, "rb"):
            if not line.strip():
                continue
            row = json.loads(line)
            if row.get("status") == "REQUEST_STORED":
                prior_calls += 1
                prior_bytes += row.get("request_bytes", 0)
            if isinstance(row.get("response_bytes"), int):
                prior_bytes += row["response_bytes"]
    collector.logical_count = prior_calls
    collector.total_bytes = prior_bytes
    initial_health = collector.wait_healthy()
    cases = []
    for (sim_id, trace_id), label in zip(SUCCESS_SEQUENCES, ("case1", "case2")):
        original = pairs[sim_id]["request"]
        original_response = pairs[sim_id]["response"]
        old = old_analyses[sim_id]
        overrides = old["override_audit"]
        if overrides.get("status") != "OK" or overrides.get("runtime_sha256") != RUNTIME_SHA256:
            raise RuntimeError("historical runtime/owner/override binding UNKNOWN")
        events = transfer_events(original_response)
        loan_rows = [row for row in events if row["from"] == old["transaction"]["to"].lower() or row["to"] == old["transaction"]["to"].lower()]
        lender = next((row["from"] for row in events if row["to"] == EXECUTOR and row["from"] != EXECUTOR), None)
        owner_slot = next((value for key, value in next(iter(original["params"][0]["blockStateCalls"][0]["stateOverrides"].values()))["stateDiff"].items() if key == "0x" + "0" * 64), None)
        owner = "0x" + owner_slot[-40:].lower() if isinstance(owner_slot, str) else None
        if not lender or owner != OWNER:
            raise RuntimeError("trace lender or state-bound owner UNKNOWN")
        params, insertion = augment_balance_params(original["params"], (lender, owner))
        if not all(insertion[key] for key in ("preserved_prefix", "preserved_transaction", "preserved_suffix", "state_overrides_preserved", "parent_tag_preserved")):
            raise RuntimeError("simulation construction changed a frozen input")
        parent_number = int(original["params"][1], 16)
        parent_tag = hex(parent_number)
        before = collector.rpc("eth_getBlockByNumber", [parent_tag, False], f"T377-{label}-parent-before")
        before_block = require_ok(before)
        before_hash = before_block.get("hash") if isinstance(before_block, dict) else None
        old_parent_hash = original_response["result"][0].get("parentHash")
        if not before_hash or before_hash.lower() != str(old_parent_hash).lower():
            raise RuntimeError("fixed parent block hash is not canonical to historical sample")
        simulated = collector.rpc("eth_simulateV1", params, f"T377-{label}-supplement")
        simulated_result = require_ok(simulated)
        if not isinstance(simulated_result, list) or len(simulated_result) != 1:
            raise RuntimeError("supplemented simulation header shape UNKNOWN")
        sim_calls = simulated_result[0].get("calls", [])
        amended_swap_index = insertion["amended_swap_index"]
        if len(sim_calls) != insertion["amended_call_count"] or sim_calls[amended_swap_index].get("status") != "0x1":
            raise RuntimeError("supplemented historical swap did not return success")
        target_header = simulated_result[0]
        if str(target_header.get("parentHash", "")).lower() != str(old_parent_hash).lower():
            raise RuntimeError("supplemented result parent hash differs from historical parent")
        after = collector.rpc("eth_getBlockByNumber", [parent_tag, False], f"T377-{label}-parent-after")
        after_block = require_ok(after)
        after_hash = after_block.get("hash") if isinstance(after_block, dict) else None
        if not after_hash or after_hash.lower() != before_hash.lower():
            raise RuntimeError("fixed parent block hash changed during sample")
        supplemental = {"request": simulated.request, "response": simulated.response}
        merged = summarize_case(pairs, sim_id, trace_id, supplemental)
        old_book = balance_observations(original, original_response)
        new_book = balance_observations(simulated.request, simulated.response)
        shared_balance_values_match = all(
            new_book.get(key, {}).get(side) == old_values.get(side)
            for key, old_values in old_book.items() for side in ("before", "after")
        )
        loan = loan_net_status(merged.get("loan_borrowed"), merged.get("loan_repaid"))
        old_block = original_response["result"][0]
        old_swap = old_block["calls"][6]
        new_swap = sim_calls[amended_swap_index]
        old_events = transfer_events(original_response)
        new_events = transfer_events({"result": simulated_result})
        transfer_events_match = Counter((x["token"], x["from"], x["to"], x["amount"]) for x in old_events) == Counter((x["token"], x["from"], x["to"], x["amount"]) for x in new_events)
        arb_events_match = event_signature(original_response) == event_signature({"result": simulated_result})
        target_header_match = all(target_header.get(k) == old_block.get(k) for k in ("number", "hash", "parentHash"))
        gas_observation_match = new_swap.get("gasUsed") == old_swap.get("gasUsed")
        sample_closed = bool(
            merged.get("historical_sample_closed")
            and merged.get("override_audit", {}).get("status") == "OK"
            and insertion["amended_call_count"] == 21
            and len(new_book) == 10 and shared_balance_values_match
            and loan.get("status") == "BALANCED"
            and transfer_events_match and arb_events_match and target_header_match and gas_observation_match
        )
        cases.append({
            "label": label, "source_rpc_ids": [sim_id, trace_id], "new_rpc_id": simulated.request["id"],
            "source_sim_request_sha256": pairs[sim_id]["request_sha256"],
            "source_trace_request_sha256": pairs[trace_id]["request_sha256"],
            "new_request_sha256": simulated.request_sha256, "new_response_sha256": simulated.response_sha256,
            "new_request_file": os.path.relpath(simulated.raw_request_path, run_path),
            "new_response_file": os.path.relpath(simulated.raw_response_path, run_path),
            "insertion": insertion, "parent_block_number": parent_number,
            "parent_hash_before": before_hash, "parent_hash_after": after_hash,
            "target_block_number": target_header.get("number"), "target_block_hash": target_header.get("hash"),
            "target_parent_hash": target_header.get("parentHash"),
            "shared_original_balance_values_match": shared_balance_values_match,
            "loan_repayment": loan, "case_evidence": merged,
            "new_transfer_events_match_old": transfer_events_match, "new_arb_event_matches_old": arb_events_match,
            "new_target_header_matches_old": target_header_match, "new_gas_used_matches_old": gas_observation_match,
            "historical_sample_closed": sample_closed,
        })
    final_health = collector.wait_healthy()
    summary = {
        "task": "T377", "pid": os.getpid(), "node": "http://127.0.0.1:8547",
        "chain_id_required": "0x1237", "initial_health": initial_health, "final_health": final_health,
        "logical_calls": collector.logical_count, "prior_logical_calls_in_task": prior_calls, "prior_captured_bytes_in_task": prior_bytes,
        "current_run_logical_calls": collector.sequence, "captured_request_response_bytes": collector.total_bytes,
        "limits": {"logical": collector.logical_limit, "cumulative_bytes": collector.total_bytes_limit, "single_response": collector.response_limit},
        "cases": cases, "all_historical_samples_closed": len(cases) == 2 and all(row["historical_sample_closed"] for row in cases),
        "production_eligible": False, "untested_tokens": 136,
    }
    out_path = os.path.join(run_path, "supplement_summary.json")
    exclusive_bytes(out_path, json_bytes(summary))
    print(json.dumps({"summary_path": out_path, "logical_calls": collector.logical_count, "bytes": collector.total_bytes, "closed": summary["all_historical_samples_closed"]}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
