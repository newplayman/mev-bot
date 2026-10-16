#!/usr/bin/env python3
"""Build data-derived historical sample audit from immutable raw inputs."""

from __future__ import annotations

import json
import os
import sys

from closure_contracts import loan_net_status, sample_transfer_rate
from safe_tax_collector_v3 import exclusive_bytes
from tax_evidence import SUCCESS_SEQUENCES, load_raw_pairs, summarize_case, verify_old_ledger


AMD_ROOT = "/data2/liq-t377-luna-20261016T055950Z"


def main() -> int:
    base = os.path.join(AMD_ROOT, "inputs")
    pairs = load_raw_pairs(os.path.join(base, "raw_requests"), os.path.join(base, "raw_responses"))
    ledger = verify_old_ledger(pairs, os.path.join(base, "prior_t373", "requests_ledger.jsonl"))
    summary = json.load(open(os.path.join(base, "prior_t373", "tax_proof_summary.json"), "rb"))
    cases = []
    for sim_id, trace_id in SUCCESS_SEQUENCES:
        case = summarize_case(pairs, sim_id, trace_id)
        loan = loan_net_status(case.get("loan_borrowed"), case.get("loan_repaid"))
        case["loan_repayment_status"] = loan
        case["pre_supplement_sample_status"] = "PARTIAL" if case["supplemented_balance_keys"] < 10 or not case["all_holder_balance_deltas_match_transfer_net"] else "CLOSED"
        case["transfer_segment_rates"] = [
            {"token": row["token"], "amount": row["amount"], "received": row["amount"], "sample_rate": sample_transfer_rate(row["amount"], row["amount"])}
            for row in case["transfer_events"]
        ]
        cases.append(case)
    out = {
        "task": "T377", "input_pair_count": len(pairs),
        "all_ids_match": all(row["id_match"] for row in pairs.values()),
        "old_ledger": ledger,
        "historical_success_cases": len(cases), "historical_cases": cases,
        "distinct_tokens_in_success_cases": sorted({token for case in cases for token in case["tokens"]}),
        "universe_tokens": summary.get("total_universe_tokens"), "untested_tokens": summary.get("untested_tokens_count"),
        "production_eligible": False,
    }
    path = os.path.join(base, "offline_audit.json")
    exclusive_bytes(path, json.dumps(out, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8") + b"\n")
    print(json.dumps({"output": path, "pairs": len(pairs), "cases": len(cases), "distinct_tokens": len(out["distinct_tokens_in_success_cases"]), "sample_closed_before_missing_holder_balances": sum(row["pre_supplement_sample_status"] == "CLOSED" for row in cases)}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
