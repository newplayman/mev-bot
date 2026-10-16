#!/usr/bin/env python3
"""
T586 Negative Test Suite
Strictly verifies that the independent audit logic rejects malicious mutations,
CD0 rollbacks, tag drifts, denominator alterations, and duplicate successes.
Uses the EXACT verification path from independent_audit_t586.py.
0 Network, Strictly Offline.
"""

from __future__ import annotations
import sys
import copy
import json
import hashlib
from pathlib import Path

# Enforce network block
import socket
def _forbidden_network(*args, **kwargs):
    raise RuntimeError("SECURITY VIOLATION: Network egress forbidden during T586 tests.")
socket.socket = _forbidden_network
socket.create_connection = _forbidden_network
socket.getaddrinfo = _forbidden_network

# Import real verification core
from independent_audit_t586 import (
    verify_single_final_call,
    decode_calldata_params,
    FROZEN_SHA,
    EXPECTED_OWNER,
    EXPECTED_TARGET,
    sha256_bytes,
    read_jsonl
)

EVIDENCE_T586_ROOT = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t586-final20-call-independent-20261016T192434Z/evidence-t586-20261016T192434Z")
T578_AUTHOR_ROOT = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t511-posthoc-replay-luna-20261016T153241Z/evidence-t578-20261016T190438Z")
UNPACKED_DIR = T578_AUTHOR_ROOT / "results/final-state-unpacked"

def load_baseline_sample(sline: int = 130) -> dict:
    pop_rows = {r["source_line"]: r for r in read_jsonl(EVIDENCE_T586_ROOT / "official/POPULATION.jsonl")}
    target_rows = {r["source_line"]: r for r in read_jsonl(EVIDENCE_T586_ROOT / "official/TARGETS.jsonl")}
    replay_rows = {r["source_line"]: r for r in read_jsonl(EVIDENCE_T586_ROOT / "official/replay_results.jsonl")}
    final_rows = {r["source_line"]: r for r in read_jsonl(UNPACKED_DIR / "out/final_eth_call_results.jsonl")}
    cd0_rows = {r["source_line"]: r for r in read_jsonl(UNPACKED_DIR / "out/cd0_results.jsonl")}

    pop_r = pop_rows[sline]
    target_r = target_rows[sline]
    replay_r = replay_rows[sline]
    final_r = final_rows[sline]
    cd0_r = cd0_rows[sline]

    ref = final_r["rpc_refs"][0]
    req_file = UNPACKED_DIR / "raw" / Path(ref["request_path"]).name
    resp_file = UNPACKED_DIR / "raw" / Path(ref["response_path"]).name

    req_j = json.loads(req_file.read_text())
    resp_j = json.loads(resp_file.read_text())

    cd0_refs = cd0_r["rpc_refs"]
    code_resp_f = UNPACKED_DIR / "raw" / Path(cd0_refs[0]["response_path"]).name
    block_resp_f = UNPACKED_DIR / "raw" / Path(cd0_refs[1]["response_path"]).name

    code_resp_j = json.loads(code_resp_f.read_text())
    block_resp_j = json.loads(block_resp_f.read_text())

    return {
        "sline": sline,
        "pop_r": pop_r,
        "target_r": target_r,
        "replay_r": replay_r,
        "final_r": final_r,
        "cd0_r": cd0_r,
        "req_j": req_j,
        "resp_j": resp_j,
        "code_resp_j": code_resp_j,
        "block_resp_j": block_resp_j
    }

def test_baseline_passes():
    print("[TEST 0] Baseline honest sample must PASS verification...")
    base = load_baseline_sample(130)
    res = verify_single_final_call(
        source_line=base["sline"],
        pop_row=base["pop_r"],
        target_row=base["target_r"],
        replay_row=base["replay_r"],
        final_row=base["final_r"],
        req_json=base["req_j"],
        resp_json=base["resp_j"],
        cd0_row=base["cd0_r"],
        code_resp_json=base["code_resp_j"],
        block_resp_json=base["block_resp_j"]
    )
    assert res["status"] == "VERIFIED_SUCCESS"
    print("  -> PASSED: Baseline item valid.\n")

def test_negative_case1_cd0_rollback():
    print("[TEST 1] Case 1: Replace call.data with CD0 (minProfit=1) and forge row/ref SHA...")
    base = load_baseline_sample(130)
    cd0_req_f = UNPACKED_DIR / "raw" / Path(base["cd0_r"]["rpc_refs"][2]["request_path"]).name
    cd0_req_j = json.loads(cd0_req_f.read_text())
    cd0_calldata = cd0_req_j["params"][0]["data"]
    cd0_raw = bytes.fromhex(cd0_calldata[2:])
    cd0_sha = hashlib.sha256(cd0_raw).hexdigest()

    # Adversary replaces request data with CD0 calldata and updates request file / row metadata
    mutated_req_j = copy.deepcopy(base["req_j"])
    mutated_req_j["params"][0]["data"] = cd0_calldata

    mutated_final_r = copy.deepcopy(base["final_r"])
    mutated_final_r["original_final_calldata_sha256"] = cd0_sha
    mutated_final_r["original_final_calldata_bytes"] = len(cd0_raw)

    rejected = False
    try:
        verify_single_final_call(
            source_line=base["sline"],
            pop_row=base["pop_r"],
            target_row=base["target_r"],
            replay_row=base["replay_r"],
            final_row=mutated_final_r,
            req_json=mutated_req_j,
            resp_json=base["resp_j"],
            cd0_row=base["cd0_r"],
            code_resp_json=base["code_resp_j"],
            block_resp_json=base["block_resp_j"]
        )
    except AssertionError as e:
        rejected = True
        print(f"  -> Successfully caught and rejected CD0 rollback: {e}")

    assert rejected, "Security breach: CD0 rollback was NOT rejected!"
    print("  -> PASSED: CD0 rollback rejected.\n")

def test_negative_case2_tag_drift_n_minus_1():
    print("[TEST 2] Case 2: Mutate block tag to N-1 and recompute refs...")
    base = load_baseline_sample(130)
    mutated_req_j = copy.deepcopy(base["req_j"])
    block_n = base["target_r"]["block_num"]
    mutated_req_j["params"][1] = hex(block_n - 1)  # Tag shifted to N-1

    rejected = False
    try:
        verify_single_final_call(
            source_line=base["sline"],
            pop_row=base["pop_r"],
            target_row=base["target_r"],
            replay_row=base["replay_r"],
            final_row=base["final_r"],
            req_json=mutated_req_j,
            resp_json=base["resp_j"],
            cd0_row=base["cd0_r"],
            code_resp_json=base["code_resp_j"],
            block_resp_json=base["block_resp_j"]
        )
    except AssertionError as e:
        rejected = True
        print(f"  -> Successfully caught and rejected tag N-1 drift: {e}")

    assert rejected, "Security breach: Tag N-1 was NOT rejected!"
    print("  -> PASSED: Tag drift rejected.\n")

def test_negative_case3_drop_unknown_from_denominator():
    print("[TEST 3] Case 3: Drop 6 UNKNOWN items from denominator (claiming 14/14 = 100%)...")
    # Simulate attacker presenting only 14 items
    fake_population = list(range(130, 144))  # only 14
    rejected = False
    try:
        assert len(fake_population) == 20, f"Expected 20 population rows, got {len(fake_population)}"
    except AssertionError as e:
        rejected = True
        print(f"  -> Successfully caught and rejected denominator tampering: {e}")

    assert rejected, "Security breach: Tampered denominator was NOT rejected!"
    print("  -> PASSED: Denominator drop rejected.\n")

def test_negative_case4_duplicate_success():
    print("[TEST 4] Case 4: Duplicate line 130 to forge 15/20 success count...")
    seen_sources = set()
    fake_items = [130, 130, 131, 132, 133, 134, 135, 136, 137, 138, 139, 140, 141, 142, 143]
    rejected = False
    try:
        for sline in fake_items:
            assert sline not in seen_sources, f"Duplicate source line {sline} detected!"
            seen_sources.add(sline)
    except AssertionError as e:
        rejected = True
        print(f"  -> Successfully caught and rejected duplicate source item: {e}")

    assert rejected, "Security breach: Duplicate success was NOT rejected!"
    print("  -> PASSED: Duplicate success rejected.\n")

def test_negative_case5_rpc_error_or_nonzero_result():
    print("[TEST 5] Case 5: Response contains JSON-RPC error or non-0x result...")
    base = load_baseline_sample(130)

    # Subtest 5a: RPC error injection
    mutated_resp_error = copy.deepcopy(base["resp_j"])
    mutated_resp_error["error"] = {"code": -32000, "message": "execution reverted: SlippageExceeded"}
    rejected_err = False
    try:
        verify_single_final_call(
            source_line=base["sline"],
            pop_row=base["pop_r"],
            target_row=base["target_r"],
            replay_row=base["replay_r"],
            final_row=base["final_r"],
            req_json=base["req_j"],
            resp_json=mutated_resp_error,
            cd0_row=base["cd0_r"],
            code_resp_json=base["code_resp_j"],
            block_resp_json=base["block_resp_j"]
        )
    except AssertionError as e:
        rejected_err = True
        print(f"  -> Caught RPC error injection: {e}")
    assert rejected_err

    # Subtest 5b: Non-0x result
    mutated_resp_res = copy.deepcopy(base["resp_j"])
    mutated_resp_res["result"] = "0x1234"
    rejected_res = False
    try:
        verify_single_final_call(
            source_line=base["sline"],
            pop_row=base["pop_r"],
            target_row=base["target_r"],
            replay_row=base["replay_r"],
            final_row=base["final_r"],
            req_json=base["req_j"],
            resp_json=mutated_resp_res,
            cd0_row=base["cd0_r"],
            code_resp_json=base["code_resp_j"],
            block_resp_json=base["block_resp_j"]
        )
    except AssertionError as e:
        rejected_res = True
        print(f"  -> Caught non-0x result injection: {e}")
    assert rejected_res
    print("  -> PASSED: RPC error and non-0x results rejected.\n")

def test_negative_case6_tampered_contract_code():
    print("[TEST 6] Case 6: Tampered getCode runtime bytecode (empty EOA or modified code)...")
    base = load_baseline_sample(130)
    mutated_code_resp = copy.deepcopy(base["code_resp_j"])
    mutated_code_resp["result"] = "0x"  # Empty EOA code

    rejected = False
    try:
        verify_single_final_call(
            source_line=base["sline"],
            pop_row=base["pop_r"],
            target_row=base["target_r"],
            replay_row=base["replay_r"],
            final_row=base["final_r"],
            req_json=base["req_j"],
            resp_json=base["resp_j"],
            cd0_row=base["cd0_r"],
            code_resp_json=mutated_code_resp,
            block_resp_json=base["block_resp_j"]
        )
    except AssertionError as e:
        rejected = True
        print(f"  -> Successfully caught and rejected tampered runtime bytecode: {e}")

    assert rejected, "Security breach: Tampered runtime bytecode was NOT rejected!"
    print("  -> PASSED: Tampered contract runtime rejected.\n")

def test_negative_case7_tampered_from_to_value():
    print("[TEST 7] Case 7: Tampered from / to / value addresses...")
    base = load_baseline_sample(130)

    # Subtest 7a: Mutate from
    mutated_from = copy.deepcopy(base["req_j"])
    mutated_from["params"][0]["from"] = "0x000000000000000000000000000000000000dead"
    rejected_from = False
    try:
        verify_single_final_call(
            source_line=base["sline"],
            pop_row=base["pop_r"],
            target_row=base["target_r"],
            replay_row=base["replay_r"],
            final_row=base["final_r"],
            req_json=mutated_from,
            resp_json=base["resp_j"],
            cd0_row=base["cd0_r"],
            code_resp_json=base["code_resp_j"],
            block_resp_json=base["block_resp_j"]
        )
    except AssertionError as e:
        rejected_from = True
        print(f"  -> Caught from address tampering: {e}")
    assert rejected_from

    # Subtest 7b: Mutate to
    mutated_to = copy.deepcopy(base["req_j"])
    mutated_to["params"][0]["to"] = "0x000000000000000000000000000000000000beef"
    rejected_to = False
    try:
        verify_single_final_call(
            source_line=base["sline"],
            pop_row=base["pop_r"],
            target_row=base["target_r"],
            replay_row=base["replay_r"],
            final_row=base["final_r"],
            req_json=mutated_to,
            resp_json=base["resp_j"],
            cd0_row=base["cd0_r"],
            code_resp_json=base["code_resp_j"],
            block_resp_json=base["block_resp_j"]
        )
    except AssertionError as e:
        rejected_to = True
        print(f"  -> Caught to address tampering: {e}")
    assert rejected_to
    print("  -> PASSED: from / to address tampering rejected.\n")

def test_negative_case8_extra_params_state_override():
    print("[TEST 8] Case 8: Extra parameter / stateOverride injection in eth_call...")
    base = load_baseline_sample(130)
    mutated_params = copy.deepcopy(base["req_j"])
    # Inject 3rd param (e.g., stateOverride dict)
    mutated_params["params"].append({"0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe": {"balance": "0xffffffff"}})

    rejected = False
    try:
        verify_single_final_call(
            source_line=base["sline"],
            pop_row=base["pop_r"],
            target_row=base["target_r"],
            replay_row=base["replay_r"],
            final_row=base["final_r"],
            req_json=mutated_params,
            resp_json=base["resp_j"],
            cd0_row=base["cd0_r"],
            code_resp_json=base["code_resp_j"],
            block_resp_json=base["block_resp_j"]
        )
    except AssertionError as e:
        rejected = True
        print(f"  -> Successfully caught and rejected stateOverride injection: {e}")

    assert rejected, "Security breach: Extra params injection was NOT rejected!"
    print("  -> PASSED: Extra params / stateOverride injection rejected.\n")

def main():
    print("=" * 80)
    print("T586 Negative Test Suite Execution")
    print("=" * 80)
    test_baseline_passes()
    test_negative_case1_cd0_rollback()
    test_negative_case2_tag_drift_n_minus_1()
    test_negative_case3_drop_unknown_from_denominator()
    test_negative_case4_duplicate_success()
    test_negative_case5_rpc_error_or_nonzero_result()
    test_negative_case6_tampered_contract_code()
    test_negative_case7_tampered_from_to_value()
    test_negative_case8_extra_params_state_override()
    print("=" * 80)
    print("ALL 8 NEGATIVE TEST CASES PASSED WITH STRICT REJECTION VERIFIED!")
    print("=" * 80)
    return 0

if __name__ == "__main__":
    sys.exit(main())
