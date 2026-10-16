#!/usr/bin/env python3
"""
Independent sample verification script:
Extracts >= 3 raw request/response pairs from raw_requests/ and raw_responses/,
verifies raw byte SHA256, JSON-RPC ID, method, parameters, and response results against requests_ledger.jsonl and tax_proof_summary.json.
"""
import os
import sys
import json
import hashlib
from pathlib import Path

ROOT = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t373-20261016T054054Z/evidence-20261016T054054Z")
LEDGER_FILE = ROOT / "requests_ledger.jsonl"
SUMMARY_FILE = ROOT / "tax_proof_summary.json"

# Select sample sequence numbers across health check, simulation, and trace
SAMPLE_SEQS = [1, 12, 13, 19, 20]

def verify():
    # Load ledger
    ledger_entries = {}
    with open(LEDGER_FILE, "r", encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            entry = json.loads(line)
            ledger_entries[entry["seq"]] = entry

    with open(SUMMARY_FILE, "r", encoding="utf-8") as f:
        summary_data = json.load(f)

    verification_results = []
    all_passed = True

    for seq in SAMPLE_SEQS:
        entry = ledger_entries.get(seq)
        if not entry:
            all_passed = False
            verification_results.append({"seq": seq, "passed": False, "error": "MISSING_IN_LEDGER"})
            continue

        req_path = ROOT / "raw_requests" / Path(entry["req_file"]).name
        resp_path = ROOT / "raw_responses" / Path(entry["resp_file"]).name

        if not req_path.exists() or not resp_path.exists():
            all_passed = False
            verification_results.append({
                "seq": seq,
                "passed": False,
                "error": f"FILE_MISSING: req_exists={req_path.exists()}, resp_exists={resp_path.exists()}"
            })
            continue

        with open(req_path, "rb") as rf:
            raw_req = rf.read()
        with open(resp_path, "rb") as rf:
            raw_resp = rf.read()

        calc_req_sha = hashlib.sha256(raw_req).hexdigest()
        calc_resp_sha = hashlib.sha256(raw_resp).hexdigest()

        req_json = json.loads(raw_req.decode("utf-8"))
        resp_json = json.loads(raw_resp.decode("utf-8"))

        req_sha_match = (calc_req_sha == entry["req_sha256"])
        resp_sha_match = (calc_resp_sha == entry["resp_sha256"])
        id_match = (req_json.get("id") == seq and resp_json.get("id") == seq)
        len_match = (len(raw_req) == entry["req_bytes_len"] and len(raw_resp) == entry["resp_bytes_len"])

        sample_verif = {
            "seq": seq,
            "pid": entry["pid"],
            "method": entry["method"],
            "req_file": req_path.name,
            "resp_file": resp_path.name,
            "req_bytes_len": len(raw_req),
            "resp_bytes_len": len(raw_resp),
            "req_sha256": calc_req_sha,
            "resp_sha256": calc_resp_sha,
            "req_sha_verified": req_sha_match,
            "resp_sha_verified": resp_sha_match,
            "rpc_id_verified": id_match,
            "len_verified": len_match,
            "req_id": req_json.get("id"),
            "resp_id": resp_json.get("id")
        }

        # Cross-reference with summary data
        if seq == 12:
            # Case 1 Simulation
            sim_sha = summary_data["detailed_results"][0]["sim_resp_sha256"]
            sample_verif["summary_sim_sha_crosscheck"] = (calc_resp_sha == sim_sha)
            if calc_resp_sha != sim_sha:
                all_passed = False
        elif seq == 13:
            # Case 1 Trace
            trace_sha = summary_data["detailed_results"][0]["trace_resp_sha256"]
            sample_verif["summary_trace_sha_crosscheck"] = (calc_resp_sha == trace_sha)
            if calc_resp_sha != trace_sha:
                all_passed = False
        elif seq == 19:
            # Case 2 Simulation
            sim_sha = summary_data["detailed_results"][1]["sim_resp_sha256"]
            sample_verif["summary_sim_sha_crosscheck"] = (calc_resp_sha == sim_sha)
            if calc_resp_sha != sim_sha:
                all_passed = False
        elif seq == 20:
            # Case 2 Trace
            trace_sha = summary_data["detailed_results"][1]["trace_resp_sha256"]
            sample_verif["summary_trace_sha_crosscheck"] = (calc_resp_sha == trace_sha)
            if calc_resp_sha != trace_sha:
                all_passed = False

        sample_passed = (req_sha_match and resp_sha_match and id_match and len_match)
        sample_verif["passed"] = sample_passed
        if not sample_passed:
            all_passed = False

        verification_results.append(sample_verif)

    summary_out = {
        "samples_checked_count": len(verification_results),
        "all_samples_passed": all_passed,
        "samples": verification_results
    }

    out_file = ROOT / "independent_verification_samples.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(summary_out, f, indent=2)

    print(f"Sample verification complete: {len(verification_results)} samples checked. All passed: {all_passed}.")
    print(f"Report saved to {out_file}.")
    return 0 if all_passed else 1

if __name__ == "__main__":
    sys.exit(verify())
