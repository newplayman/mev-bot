#!/usr/bin/env python3
"""Recheck the exact historical call, amount, code and control-slot bindings."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from tax_evidence import EXECUTOR, OWNER, RUNTIME_SHA256, SUCCESS_SEQUENCES, load_raw_pairs

ROOT = Path(__file__).resolve().parent.parent


def code_hash(code):
    if not isinstance(code, str) or not code.startswith("0x"):
        return None
    return hashlib.sha256(bytes.fromhex(code[2:])).hexdigest()


def main():
    pairs = load_raw_pairs(str(ROOT / "raw_requests"), str(ROOT / "raw_responses"))
    prior = json.loads((ROOT / "inputs" / "prior_t373" / "tax_proof_summary.json").read_bytes())
    supplement_path = next((ROOT / "online" / name / "supplement_summary.json") for name in os.listdir(ROOT / "online") if (ROOT / "online" / name / "supplement_summary.json").is_file())
    supplement = json.loads(supplement_path.read_bytes())
    cases = []
    for sim_id, trace_id in SUCCESS_SEQUENCES:
        old_request = pairs[sim_id]["request"]
        old_response = pairs[sim_id]["response"]
        trace_request = pairs[trace_id]["request"]
        run_case = next(row for row in supplement["cases"] if row["source_rpc_ids"] == [sim_id, trace_id])
        new_request_path = supplement_path.parent / run_case["new_request_file"]
        new_request_bytes = new_request_path.read_bytes()
        new_request = json.loads(new_request_bytes)
        old_group = old_request["params"][0]["blockStateCalls"][0]
        new_group = new_request["params"][0]["blockStateCalls"][0]
        trace_tx = trace_request["params"][0]
        old_tx = old_group["calls"][6]
        new_tx = new_group["calls"][run_case["insertion"]["amended_swap_index"]]
        trace_override = trace_request["params"][2]["stateOverrides"]
        old_override = old_group["stateOverrides"]
        new_override = new_group["stateOverrides"]
        executor_override = next((value for key, value in old_override.items() if key.lower() == EXECUTOR), {})
        state_diff = executor_override.get("stateDiff", {})
        code = executor_override.get("code")
        slot_owner = state_diff.get("0x" + "0" * 64)
        slot_paused = state_diff.get("0x" + "0" * 63 + "1")
        slot_locked = state_diff.get("0x" + "0" * 63 + "2")
        expected_amount = prior["detailed_results"][0 if sim_id == 12 else 1].get("amount_in")
        arb_amount = run_case["case_evidence"].get("arb_executed_n", [{}])[0].get("amount_in")
        loan_amount = run_case["case_evidence"].get("loan_borrowed")
        tx_fields_equal = all(old_tx.get(key) == new_tx.get(key) for key in old_tx) and all(
            old_tx.get(key, "0x0") == trace_tx.get(key, "0x0") for key in ("from", "to", "data", "gas", "value")
        )
        exact_override_equal = old_override == trace_override == new_override
        code_ok = code_hash(code) == RUNTIME_SHA256
        amount_equal = expected_amount == arb_amount == loan_amount
        state_bindings = {
            "executor": EXECUTOR, "accounts": sorted(key.lower() for key in old_override),
            "storage_slots": sorted(state_diff), "owner_slot": slot_owner,
            "paused_slot_1": slot_paused, "locked_slot_2": slot_locked,
            "owner_slot_matches_eoa": isinstance(slot_owner, str) and slot_owner.lower().endswith(OWNER[2:]),
            "no_token_or_pool_override": sorted(key.lower() for key in old_override) == [EXECUTOR],
            "runtime_sha256": code_hash(code), "runtime_matches": code_ok,
        }
        cases.append({
            "source_ids": [sim_id, trace_id], "parent_tag": old_request["params"][1],
            "new_parent_tag": new_request["params"][1], "transaction_from": old_tx.get("from"),
            "transaction_to": old_tx.get("to"), "transaction_value": old_tx.get("value", "0x0"),
            "transaction_gas": old_tx.get("gas"), "calldata_sha256_hex_bytes": hashlib.sha256(bytes.fromhex(old_tx["data"][2:])).hexdigest(),
            "calldata_sha256_hex_text": hashlib.sha256(old_tx["data"].encode()).hexdigest(),
            "old_transaction_equals_new_transaction": old_tx == new_tx,
            "old_simulation_equals_trace_fields": tx_fields_equal,
            "amount_in_from_prior_summary": expected_amount, "amount_in_from_ArbExecutedN": arb_amount,
            "loan_disbursed_amount": loan_amount, "amount_binding_equal": amount_equal,
            "override_object_equal_old_trace_new": exact_override_equal,
            "insertion_contract": run_case["insertion"], "state_bindings": state_bindings,
            "new_request_sha256": hashlib.sha256(new_request_bytes).hexdigest(),
            "binding_complete": bool(tx_fields_equal and old_tx == new_tx and exact_override_equal and code_ok and amount_equal and state_bindings["owner_slot_matches_eoa"] and state_bindings["no_token_or_pool_override"] and run_case["insertion"]["parent_tag_preserved"]),
        })
    result = {"cases": cases, "all_bindings_complete": len(cases) == 2 and all(row["binding_complete"] for row in cases)}
    output = ROOT / "analysis" / "transaction_override_binding.json"
    with output.open("x", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False, sort_keys=True, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    print(json.dumps({"output": str(output), "cases": len(cases), "all_bindings_complete": result["all_bindings_complete"]}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
