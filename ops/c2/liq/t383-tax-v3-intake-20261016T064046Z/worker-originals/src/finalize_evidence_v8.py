#!/usr/bin/env python3
"""Recompute T377 closure from preserved raw bytes and recorded results."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import sys
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(__file__))

from closure_contracts import loan_net_status, sample_transfer_rate
from tax_evidence import (
    ARB_EXECUTED_TOPIC, EXECUTOR, LENDER, OWNER, RUNTIME_SHA256, SUCCESS_SEQUENCES,
    event_signature, load_raw_pairs, sha256, transfer_events, trace_transfer_calls,
    verify_old_ledger,
)


def trace_frame_audit(trace_response):
    actual = []
    delegate_frames = []

    def walk(node):
        if not isinstance(node, dict):
            return
        frame = str(node.get("type", node.get("callType", ""))).upper()
        data = node.get("input", node.get("data", ""))
        if isinstance(data, str):
            selector = data[:10].lower()
            body = data[10:]
            if selector == "0xa9059cbb" and len(body) >= 128:
                row = {"token": str(node.get("to", "")).lower(), "from": str(node.get("from", "")).lower(), "to": "0x" + body[:64][-40:].lower(), "amount": int(body[64:128], 16), "frame_type": frame}
            elif selector == "0x23b872dd" and len(body) >= 192:
                row = {"token": str(node.get("to", "")).lower(), "from": "0x" + body[:64][-40:].lower(), "to": "0x" + body[64:128][-40:].lower(), "amount": int(body[128:192], 16), "frame_type": frame}
            else:
                row = None
            if row and frame == "DELEGATECALL":
                delegate_frames.append(row)
            elif row and frame in ("CALL", "STATICCALL"):
                actual.append(row)
        for child in node.get("calls") or []:
            walk(child)

    walk(trace_response.get("result"))
    return actual, delegate_frames


def command_record(path):
    rows = [json.loads(line) for line in open(path, "rb") if line.strip()]
    return rows[-1] if rows else {}


def audit_online_runs(online_root):
    request_count = 0
    response_count = 0
    byte_count = 0
    id_matches = True
    ledger_checks = []
    files = []
    for name in sorted(os.listdir(online_root)):
        run = os.path.join(online_root, name)
        if not os.path.isdir(run):
            continue
        ledger_path = os.path.join(run, "rpc_ledger.jsonl")
        request_dir = os.path.join(run, "raw_requests")
        response_dir = os.path.join(run, "raw_responses")
        requests = {}
        responses = {}
        for leaf in sorted(os.listdir(request_dir)):
            path = os.path.join(request_dir, leaf)
            raw = open(path, "rb").read()
            body = json.loads(raw)
            requests[body.get("id")] = (raw, body)
            files.append({"path": os.path.relpath(path, ROOT), "sha256": sha256(raw), "size_bytes": len(raw)})
        for leaf in sorted(os.listdir(response_dir)):
            path = os.path.join(response_dir, leaf)
            raw = open(path, "rb").read()
            body = json.loads(raw)
            responses[body.get("id")] = (raw, body)
            files.append({"path": os.path.relpath(path, ROOT), "sha256": sha256(raw), "size_bytes": len(raw)})
        request_count += len(requests)
        response_count += len(responses)
        pair_ok = set(requests) == set(responses)
        id_matches = id_matches and pair_ok and all(requests[k][1].get("id") == responses[k][1].get("id") for k in requests)
        lines = [json.loads(line) for line in open(ledger_path, "rb") if line.strip()]
        request_rows = [row for row in lines if row.get("status") == "REQUEST_STORED"]
        byte_count += sum(int(row.get("request_bytes", 0)) for row in request_rows)
        byte_count += sum(int(row.get("response_bytes", 0)) for row in lines if isinstance(row.get("response_bytes"), int))
        request_sha_ok = True
        response_sha_ok = True
        method_status = Counter()
        for row in request_rows:
            key = row.get("id")
            pair = requests.get(key)
            request_sha_ok = request_sha_ok and pair is not None and sha256(pair[0]) == row.get("request_sha256")
            method_status[row.get("method", "UNKNOWN")] += 1
        for row in lines:
            if row.get("response_file"):
                path = os.path.join(run, row["response_file"])
                body = open(path, "rb").read()
                response_sha_ok = response_sha_ok and sha256(body) == row.get("response_sha256")
        ledger_checks.append({
            "run": name, "request_count": len(requests), "response_count": len(responses),
            "all_ids_match": pair_ok, "request_sha_rows_match": request_sha_ok,
            "response_sha_rows_match": response_sha_ok, "methods": dict(method_status),
        })
    return {
        "request_count": request_count, "response_count": response_count,
        "all_ids_match": id_matches, "captured_bytes": byte_count,
        "ledger_checks": ledger_checks, "raw_files": files,
    }


def code_audit(pairs, tokens):
    code_rows = []
    for request_id, pair in sorted(pairs.items()):
        request = pair["request"]
        if request.get("method") != "eth_getCode":
            continue
        address = str(request.get("params", [None])[0]).lower()
        if address not in tokens:
            continue
        result = pair["response"].get("result")
        if not isinstance(result, str) or not result.startswith("0x") or len(result) % 2:
            code_bytes = b""
            status = "UNKNOWN"
        else:
            code_bytes = bytes.fromhex(result[2:])
            status = "OK" if code_bytes else "EMPTY_CODE"
        code_rows.append({
            "request_id": request_id, "token": address, "status": status,
            "code_bytes": len(code_bytes), "code_sha256": sha256(code_bytes) if code_bytes else None,
            "request_id_matches": pair["id_match"],
        })
    per_token = {}
    for token in tokens:
        rows = [row for row in code_rows if row["token"] == token]
        per_token[token] = {
            "observations": len(rows), "all_nonempty": bool(rows) and all(row["status"] == "OK" and row["request_id_matches"] for row in rows),
            "code_hashes": sorted({row["code_sha256"] for row in rows if row["code_sha256"]}),
        }
    return {"token_code_observations": code_rows, "per_token": per_token}



def implementation_code_audit(pairs, supplement):
    by_case = {}
    global_tokens = defaultdict(list)
    for case in supplement["cases"]:
        sim_id, trace_id = case["source_rpc_ids"]
        root = pairs[trace_id]["response"].get("result", {})
        implementation_map = defaultdict(set)
        direct_tokens = set()
        def walk(node, storage_context=None):
            if not isinstance(node, dict):
                return
            frame = str(node.get("type", node.get("callType", ""))).upper()
            current_context = str(node.get("to", "")).lower() if frame in ("CALL", "STATICCALL") else storage_context
            data = node.get("input", node.get("data", ""))
            if isinstance(data, str) and data[:10].lower() in ("0xa9059cbb", "0x23b872dd"):
                if frame == "DELEGATECALL" and current_context:
                    implementation_map[current_context].add(str(node.get("to", "")).lower())
                elif frame == "CALL":
                    direct_tokens.add(str(node.get("to", "")).lower())
            for child in node.get("calls") or []:
                walk(child, current_context)
        walk(root)
        parent_tag = pairs[sim_id]["request"]["params"][1].lower()
        token_rows = {}
        for token in case["case_evidence"].get("tokens", []):
            targets = sorted(implementation_map.get(token) or ({token} if token in direct_tokens else set()))
            observations = []
            for target in targets:
                candidates = [row for row in pairs.values() if row["request"].get("method") == "eth_getCode" and str(row["request"].get("params", [""])[0]).lower() == target and str(row["request"].get("params", ["", ""])[1]).lower() == parent_tag]
                if not candidates:
                    observations.append({"address": target, "status": "UNKNOWN", "code_bytes": None, "code_sha256": None, "request_id": None})
                    continue
                candidate = candidates[0]
                result = candidate["response"].get("result")
                if not candidate["id_match"] or not isinstance(result, str) or not result.startswith("0x") or len(result) % 2:
                    status, code_bytes = "UNKNOWN", b""
                else:
                    code_bytes = bytes.fromhex(result[2:])
                    status = "OK" if code_bytes else "EMPTY_CODE"
                observations.append({"address": target, "status": status, "code_bytes": len(code_bytes), "code_sha256": sha256(code_bytes) if code_bytes else None, "request_id": candidate["request"]["id"]})
            verified = bool(targets) and len(observations) == len(targets) and all(row["status"] == "OK" for row in observations)
            token_rows[token] = {"observed_implementation_or_token_code": targets, "observations": observations, "verified": verified}
            global_tokens[token].extend(observations)
        by_case[str(sim_id)] = {"state_block": parent_tag, "tokens": token_rows}
    per_token = {}
    for token, rows in global_tokens.items():
        per_token[token] = {"observations": rows, "all_nonempty": bool(rows) and all(row["status"] == "OK" for row in rows)}
    return {"by_case": by_case, "per_token": per_token}

def main() -> int:
    prior_dir = os.path.join(ROOT, "inputs", "prior_t373")
    pairs = load_raw_pairs(os.path.join(ROOT, "raw_requests"), os.path.join(ROOT, "raw_responses"))
    old_ledger = verify_old_ledger(pairs, os.path.join(prior_dir, "requests_ledger.jsonl"))
    online = audit_online_runs(os.path.join(ROOT, "online"))
    supplement_path = next(os.path.join(ROOT, "online", name, "supplement_summary.json") for name in os.listdir(os.path.join(ROOT, "online")) if os.path.isfile(os.path.join(ROOT, "online", name, "supplement_summary.json")))
    supplement = json.load(open(supplement_path, "rb"))
    prior_summary = json.load(open(os.path.join(prior_dir, "tax_proof_summary.json"), "rb"))
    intake = json.load(open(os.path.join(ROOT, "analysis", "intake_manifest.json"), "rb"))
    token_addresses = sorted({token for row in supplement["cases"] for token in row["case_evidence"]["tokens"]})
    code = implementation_code_audit(pairs, supplement)
    token_code_ok = bool(code["per_token"]) and all(row["all_nonempty"] for row in code["per_token"].values())
    ledger_hashes_match = all(row["request_sha_rows_match"] and row["response_sha_rows_match"] for row in online["ledger_checks"])
    within_caps = online["request_count"] <= 128 and online["response_count"] == online["request_count"] and online["captured_bytes"] <= 64 * 1024 * 1024
    sample_rows = []
    for sim_id, trace_id in SUCCESS_SEQUENCES:
        case = next(row for row in supplement["cases"] if row["source_rpc_ids"] == [sim_id, trace_id])
        evidence = case["case_evidence"]
        trace_response = pairs[trace_id]["response"]
        direct_frames, delegate_frames = trace_frame_audit(trace_response)
        events = evidence["transfer_events"]
        direct_counter = Counter((row["token"], row["from"], row["to"], row["amount"]) for row in direct_frames)
        event_counter = Counter((row["token"], row["from"], row["to"], row["amount"]) for row in events)
        weth = events[0]["token"] if events else None
        mid_tokens = sorted({row["token"] for row in events if row["token"] != weth})
        intermediate = mid_tokens[0] if len(mid_tokens) == 1 else None
        pool0 = next((row["to"] for row in events if row["token"] == weth and row["from"] == EXECUTOR and row["to"] != LENDER), None)
        pool1 = next((row["to"] for row in events if row["token"] == intermediate and row["from"] == EXECUTOR), None)
        transfer_ledger = []
        for event in events:
            if event["from"] == LENDER and event["to"] == EXECUTOR and event["token"] == weth:
                segment = "loan_disbursement"
            elif event["from"] == EXECUTOR and event["to"] == LENDER and event["token"] == weth:
                segment = "loan_repayment"
            elif event["from"] == EXECUTOR and event["to"] == pool0 and event["token"] == weth:
                segment = "leg0_input"
            elif event["from"] == pool0 and event["to"] == EXECUTOR and event["token"] == intermediate:
                segment = "leg0_output"
            elif event["from"] == EXECUTOR and event["to"] == pool1 and event["token"] == intermediate:
                segment = "leg1_input"
            elif event["from"] == pool1 and event["to"] == EXECUTOR and event["token"] == weth:
                segment = "leg1_output"
            else:
                segment = "UNCLASSIFIED"
            matched_call = next((row for row in direct_frames if (row["token"], row["from"], row["to"], row["amount"]) == (event["token"], event["from"], event["to"], event["amount"])), None)
            transfer_ledger.append({
                "segment": segment, "token": event["token"], "sender": event["from"], "recipient": event["to"],
                "actual_transfer_amount": event["amount"], "call_amount": matched_call["amount"] if matched_call else None,
                "call_matches_event": matched_call is not None,
                "sample_transfer_rate": sample_transfer_rate(matched_call["amount"], event["amount"]) if matched_call else {"status": "UNKNOWN", "bps": None},
            })
        segment_map = {row["segment"]: row for row in transfer_ledger}
        required_segments = {"loan_disbursement", "leg0_input", "leg0_output", "leg1_input", "leg1_output", "loan_repayment"}
        segment_classification_complete = len(transfer_ledger) == 6 and set(segment_map) == required_segments and pool0 is not None and pool1 is not None and intermediate is not None
        complete_leg_amount_linkage = bool(segment_classification_complete and
            segment_map["loan_disbursement"]["actual_transfer_amount"] == segment_map["leg0_input"]["actual_transfer_amount"] and
            segment_map["leg0_output"]["actual_transfer_amount"] == segment_map["leg1_input"]["actual_transfer_amount"] and
            segment_map["loan_disbursement"]["actual_transfer_amount"] == segment_map["loan_repayment"]["actual_transfer_amount"])
        leg_profit = segment_map["leg1_output"]["actual_transfer_amount"] - segment_map["loan_repayment"]["actual_transfer_amount"] if segment_classification_complete else None
        balance_rows = evidence["balance_rows"]
        holders = sorted({row["holder"] for row in balance_rows})
        loan = loan_net_status(evidence.get("loan_borrowed"), evidence.get("loan_repaid"))
        owner_rows = [row for row in balance_rows if row["holder"] == OWNER]
        lender_rows = [row for row in balance_rows if row["holder"] == LENDER]
        simulated = pairs[sim_id]["response"]
        trace_req = pairs[trace_id]["request"]
        old_block = simulated.get("result", [{}])[0]
        old_tx = pairs[sim_id]["request"]["params"][0]["blockStateCalls"][0]["calls"][6]
        trace_tx = trace_req.get("params", [{}])[0]
        new_run = os.path.dirname(supplement_path)
        new_req_raw = open(os.path.join(new_run, case["new_request_file"]), "rb").read()
        new_resp_raw = open(os.path.join(new_run, case["new_response_file"]), "rb").read()
        new_req = json.loads(new_req_raw)
        new_resp = json.loads(new_resp_raw)
        new_calls = new_req["params"][0]["blockStateCalls"][0]["calls"]
        new_tx = new_calls[case["insertion"]["amended_swap_index"]]
        calldata_bound = (
            old_tx == new_tx
            and old_tx.get("data") == trace_tx.get("data")
            and old_tx.get("from", "").lower() == trace_tx.get("from", "").lower()
            and old_tx.get("to", "").lower() == trace_tx.get("to", "").lower()
            and old_tx.get("gas") == trace_tx.get("gas")
            and new_req["params"][1] == pairs[sim_id]["request"]["params"][1]
        )
        override_bound = evidence.get("override_audit", {}).get("status") == "OK" and evidence.get("override_audit", {}).get("runtime_sha256") == RUNTIME_SHA256
        exact_balance_coverage = len(balance_rows) == 10 and len(holders) == 5 and all(row.get("matches") is True for row in balance_rows)
        all_transfer_pairs = len(events) == 6 and direct_counter == event_counter and len(delegate_frames) > 0 and all(row["call_matches_event"] for row in transfer_ledger)
        event = evidence.get("arb_executed_n", [{}])[0] if len(evidence.get("arb_executed_n", [])) == 1 else {}
        case_code_ok = all(row["verified"] for row in code["by_case"].get(str(sim_id), {}).get("tokens", {}).values())
        profit_amount_linkage = event.get("profit") == leg_profit
        event_bound = (
            event.get("emitter") == EXECUTOR and event.get("topic0") == ARB_EXECUTED_TOPIC
            and event.get("data_bytes") == 96 and event.get("leg_count") == 2
            and event.get("amount_in") == evidence.get("loan_borrowed")
            and event.get("profit") == next((row["diff"] for row in balance_rows if row["holder"] == EXECUTOR and row["token"] == weth), None)
        )
        canonical_parent = case.get("parent_hash_before") == case.get("parent_hash_after") == old_block.get("parentHash")
        parent_number_match = int(case.get("parent_block_number", -1)) == int(pairs[sim_id]["request"]["params"][1], 16)
        target_match = case.get("target_block_number") == old_block.get("number") and case.get("target_parent_hash") == old_block.get("parentHash")
        new_event_match = case.get("new_transfer_events_match_old") and case.get("new_arb_event_matches_old")
        shared_balances_match = case.get("shared_original_balance_values_match")
        sample_closed = all((
            old_ledger["hash_rows_match"], online["all_ids_match"], ledger_hashes_match, within_caps, token_code_ok, case_code_ok, calldata_bound, override_bound,
            exact_balance_coverage, all_transfer_pairs, segment_classification_complete, complete_leg_amount_linkage, profit_amount_linkage, event_bound, canonical_parent,
            parent_number_match, target_match, new_event_match, shared_balances_match,
            loan["status"] == "BALANCED", case.get("historical_sample_closed") is True,
        ))
        sample_rows.append({
            "source_rpc_ids": [sim_id, trace_id], "historical_sample_closed": sample_closed,
            "state_block_number": case["parent_block_number"], "state_block_hash_before": case["parent_hash_before"],
            "state_block_hash_after": case["parent_hash_after"], "target_simulation_header": {"number": old_block.get("number"), "hash": old_block.get("hash"), "parentHash": old_block.get("parentHash")},
            "calldata_bound_to_old_trace": calldata_bound, "runtime_owner_control_override_bound": override_bound,
            "override_audit": evidence["override_audit"], "token_code_ok": case_code_ok, "borrowed": evidence["loan_borrowed"],
            "repaid": evidence["loan_repaid"], "loan_net_status": loan,
            "arb_executed_n": event, "transfer_ledger": transfer_ledger, "pool0": pool0, "pool1": pool1, "intermediate_token": intermediate, "segment_classification_complete": segment_classification_complete, "complete_leg_amount_linkage": complete_leg_amount_linkage, "profit_amount_linkage": profit_amount_linkage,
            "actual_call_transfer_count": len(direct_frames), "delegatecall_duplicate_frames_excluded": len(delegate_frames),
            "transfer_calls_match_transfer_logs": direct_counter == event_counter,
            "all_holder_balance_rows_match": exact_balance_coverage, "holders": holders,
            "balance_rows": balance_rows, "owner_balance_rows": owner_rows, "lender_balance_rows": lender_rows,
            "all_holder_balance_deltas_match_transfer_net": evidence["all_holder_balance_deltas_match_transfer_net"],
            "supplemented_response_matches_original_events": new_event_match,
            "common_old_balance_values_match": shared_balances_match,
            "simulate_gas_used": evidence.get("simulate_gas_used"), "trace_gas_used": evidence.get("trace_gas_used"),
            "simulate_minus_trace_gas": evidence.get("simulate_gas_used") - evidence.get("trace_gas_used") if isinstance(evidence.get("simulate_gas_used"), int) and isinstance(evidence.get("trace_gas_used"), int) else None,
            "gas_fee_status": "UNKNOWN", "native_value": old_tx.get("value", "0x0"),
            "new_supplement_request_sha256": sha256(new_req_raw), "new_supplement_response_sha256": sha256(new_resp_raw),
        })
    tested_tokens = token_addresses
    token_addresses = sorted({entry["token"] for row in sample_rows for entry in row["transfer_ledger"]})
    third_sim = pairs[26]["response"].get("result", [{}])[0].get("calls", [])
    third_trace = pairs[27]["response"].get("result", {})
    test_record = command_record(os.path.join(ROOT, "commands", "cmd-010.jsonl"))
    test_stdout = base64.b64decode(test_record.get("stdout_b64", "")) + base64.b64decode(test_record.get("stderr_b64", ""))
    passed_test_run = test_record.get("returncode") == 0 and b"Ran 13 tests" in test_stdout and b"OK" in test_stdout
    token_matrix = json.load(open(os.path.join(prior_dir, "token_matrix.json"), "rb"))
    matrix_status_counts = Counter(str(row.get("status", "UNKNOWN")) for row in token_matrix)
    eligible_recommendations = [row.get("production_eligible_recommendation") for row in token_matrix]
    matrix_all_ineligible = len(token_matrix) == 139 and len(eligible_recommendations) == 139 and all(value is False for value in eligible_recommendations)
    out = {
        "token_matrix_audit": {"rows": len(token_matrix), "status_counts": dict(matrix_status_counts), "production_eligible_recommendation_all_false": matrix_all_ineligible},
        "task": "T377", "author": {"model": "gpt-6-luna", "effort": "xhigh", "dispatch_pid": 91894, "independent_reviewer": None, "review_mode": "author_self_check"},
        "historical_input": {"raw_pairs": len(pairs), "raw_ids_match": all(pair["id_match"] for pair in pairs.values()), "old_ledger": old_ledger,
            "old_159_manifest_forbidden_scan_drift": intake["old_159_manifest_forbidden_scan_drift"], "requested_root_check_present": intake["root_check"]["present"]},
        "online_collection": {"node": "http://127.0.0.1:8547 via SSH d3-111-claude", "rpc_calls_including_failed_health": online["request_count"],
            "response_count": online["response_count"], "raw_ids_match": online["all_ids_match"], "cumulative_raw_bytes": online["captured_bytes"],
            "limits": {"logical": 128, "bytes": 64 * 1024 * 1024, "response": 16 * 1024 * 1024}, "run_ledgers": online["ledger_checks"],
            "initial_health": supplement["initial_health"], "final_health": supplement["final_health"],
            "current_run_pid": supplement["pid"], "current_run_logical_calls": supplement["current_run_logical_calls"]},
        "runtime_sha256_expected": RUNTIME_SHA256, "token_code_audit": code, "task_ledger_hashes_match": ledger_hashes_match, "within_caps": within_caps,
        "successful_historical_samples": sample_rows,
        "third_historical_sample": {"sequence": [26, 27], "swap_status": third_sim[6].get("status") if len(third_sim) > 6 else None,
            "trace_error": third_trace.get("error"), "tax_evidence_used": False},
        "coverage": {"tokens_total": len(token_matrix),
            "tokens_tested_in_successful_samples": len(token_addresses), "tested_token_addresses": token_addresses,
            "tokens_untested": matrix_status_counts.get("UNTESTED", 0),
            "eligible_all_false": matrix_all_ineligible,
            "global_tax_status": "UNKNOWN", "global_strategy_net_status": "UNKNOWN", "production_eligible": False},
        "tests": {"passed": passed_test_run, "passed_run": "cmd-010.jsonl", "test_stdout_sha256": sha256(test_stdout),
            "initial_fixture_run": "cmd-007.jsonl", "initial_fixture_run_failed": command_record(os.path.join(ROOT, "commands", "cmd-007.jsonl")).get("returncode") != 0},
        "conclusion_status": "TWO_HISTORICAL_SAMPLES_CLOSED" if len(sample_rows) == 2 and all(row["historical_sample_closed"] for row in sample_rows) else "PARTIAL_OR_UNKNOWN",
        "scope_status": "GLOBAL_UNKNOWN_WITH_UNTESTED_TOKENS" if intake["old_sample_summary_counts"]["tokens_untested"] else "SAMPLE_SCOPE_ONLY",
    }
    output_path = os.path.join(ROOT, "analysis", "final_audit_v8.json")
    with open(output_path, "x", encoding="utf-8") as handle:
        json.dump(out, handle, ensure_ascii=False, sort_keys=True, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    print(json.dumps({"output": output_path, "conclusion": out["conclusion_status"], "sample_closure": [row["historical_sample_closed"] for row in sample_rows], "global_tax": out["coverage"]["global_tax_status"], "code_ok": token_code_ok, "tests_passed": passed_test_run}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
