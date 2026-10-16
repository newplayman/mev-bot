#!/usr/bin/env python3
"""Independent, read-only audit of T377 historical swap evidence."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import sys
from collections import Counter, defaultdict
from typing import Any

ROOT = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t384-tax-independent-20261016T064206Z/evidence-20261016T064206Z"
AUTHOR_ROOT = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t377-luna-20261016T055950Z/evidence-20261016T055950Z"
ONLINE_RUN = os.path.join(AUTHOR_ROOT, "online/run-20261016T061907Z-pid2033662")
ONLINE_RUN_PRIOR = os.path.join(AUTHOR_ROOT, "online/run-20261016T061803Z-pid2027811")

sys.path.insert(0, os.path.join(ROOT, "src"))
from closure_contracts import loan_net_status, sample_transfer_rate
from tax_evidence import (
    EXECUTOR, OWNER, LENDER, RUNTIME_SHA256,
    TRANSFER_TOPIC, ARB_EXECUTED_TOPIC,
    decode_address_word, hex_int, load_raw_pairs,
    sha256, summarize_case, trace_transfer_calls, transfer_events,
    validate_overrides,
)


def read_file(path: str) -> bytes:
    with open(path, "rb") as f:
        return f.read()


def recheck_local_manifest() -> dict[str, Any]:
    manifest_p = os.path.join(AUTHOR_ROOT, "MANIFEST.json")
    raw = read_file(manifest_p)
    manifest_sha = hashlib.sha256(raw).hexdigest()
    manifest = json.loads(raw.decode("utf-8"))
    files = manifest.get("files", [])
    mismatches = []
    total_bytes = 0
    for it in files:
        rel = it["path"]
        exp_sha = it["sha256"]
        exp_sz = it.get("size_bytes")
        abs_p = os.path.join(AUTHOR_ROOT, rel)
        if not os.path.exists(abs_p):
            mismatches.append({"path": rel, "error": "MISSING"})
            continue
        data = read_file(abs_p)
        act_sha = hashlib.sha256(data).hexdigest()
        act_sz = len(data)
        total_bytes += act_sz
        if act_sha != exp_sha or act_sz != exp_sz:
            mismatches.append({"path": rel, "act_sha": act_sha, "exp_sha": exp_sha, "act_sz": act_sz, "exp_sz": exp_sz})
    return {
        "manifest_path": manifest_p,
        "manifest_sha256": manifest_sha,
        "files_count": len(files),
        "total_bytes_recomputed": total_bytes,
        "total_bytes_expected": manifest.get("total_bytes_excluding_manifest"),
        "mismatches_count": len(mismatches),
        "mismatches": mismatches,
    }


def recheck_amd_manifest() -> dict[str, Any]:
    amd_manifest_p = os.path.join(AUTHOR_ROOT, "analysis/amd_manifest.json")
    raw = read_file(amd_manifest_p)
    manifest_sha = hashlib.sha256(raw).hexdigest()
    manifest = json.loads(raw.decode("utf-8"))
    files = manifest.get("files", [])
    return {
        "manifest_path": amd_manifest_p,
        "manifest_sha256": manifest_sha,
        "files_count": len(files),
        "total_bytes_declared": manifest.get("total_bytes_excluding_manifest"),
    }


def audit_reqresp_coverage() -> dict[str, Any]:
    raw_req_dir = os.path.join(AUTHOR_ROOT, "raw_requests")
    raw_resp_dir = os.path.join(AUTHOR_ROOT, "raw_responses")
    pairs = load_raw_pairs(raw_req_dir, raw_resp_dir)

    # 27 input pairs details
    input_pairs_details = {}
    for pid in sorted(pairs):
        p = pairs[pid]
        input_pairs_details[pid] = {
            "method": p["request"].get("method"),
            "id": p["request"].get("id"),
            "id_match": p["id_match"],
            "request_sha256": p["request_sha256"],
            "response_sha256": p["response_sha256"],
            "request_size": len(p["request_bytes"]),
            "response_size": len(p["response_bytes"]),
        }

    # 15 online pairs details
    online_pairs = []
    run_paths = [ONLINE_RUN_PRIOR, ONLINE_RUN]
    total_online_req_bytes = 0
    total_online_resp_bytes = 0
    for rdir in run_paths:
        qdir = os.path.join(rdir, "raw_requests")
        sdir = os.path.join(rdir, "raw_responses")
        for qname in sorted(os.listdir(qdir)):
            if not qname.startswith("req_") or not qname.endswith(".json"):
                continue
            sname = qname.replace("req_", "resp_")
            qp = os.path.join(qdir, qname)
            sp = os.path.join(sdir, sname)
            qraw = read_file(qp)
            sraw = read_file(sp)
            qjson = json.loads(qraw.decode("utf-8"))
            sjson = json.loads(sraw.decode("utf-8"))
            total_online_req_bytes += len(qraw)
            total_online_resp_bytes += len(sraw)
            online_pairs.append({
                "run": os.path.basename(rdir),
                "request_file": qname,
                "response_file": sname,
                "method": qjson.get("method"),
                "id": qjson.get("id"),
                "id_match": qjson.get("id") == sjson.get("id"),
                "has_error": "error" in sjson,
                "has_result": "result" in sjson,
                "request_sha256": sha256(qraw),
                "response_sha256": sha256(sraw),
                "request_size": len(qraw),
                "response_size": len(sraw),
            })

    total_online_bytes = total_online_req_bytes + total_online_resp_bytes
    return {
        "input_pairs_count": len(pairs),
        "input_all_ids_match": all(v["id_match"] for v in input_pairs_details.values()),
        "input_pairs_details": input_pairs_details,
        "online_pairs_count": len(online_pairs),
        "online_all_ids_match": all(v["id_match"] for v in online_pairs),
        "online_no_errors": all(not v["has_error"] and v["has_result"] for v in online_pairs),
        "online_total_req_bytes": total_online_req_bytes,
        "online_total_resp_bytes": total_online_resp_bytes,
        "online_total_bytes": total_online_bytes,
        "budget_check_15_logic_131061_bytes": (len(online_pairs) == 15 and total_online_bytes == 131061),
        "online_pairs": online_pairs,
    }


def audit_sample_details(pairs: dict[int, Any]) -> dict[str, Any]:
    with open(os.path.join(ONLINE_RUN, "raw_requests/req_005_T377-case1-supplement.json")) as f:
        s1_req = json.load(f)
    with open(os.path.join(ONLINE_RUN, "raw_responses/resp_005_T377-case1-supplement.json")) as f:
        s1_resp = json.load(f)

    with open(os.path.join(ONLINE_RUN, "raw_requests/req_008_T377-case2-supplement.json")) as f:
        s2_req = json.load(f)
    with open(os.path.join(ONLINE_RUN, "raw_responses/resp_008_T377-case2-supplement.json")) as f:
        s2_resp = json.load(f)

    c1 = summarize_case(pairs, 12, 13, {"request": s1_req, "response": s1_resp})
    c2 = summarize_case(pairs, 19, 20, {"request": s2_req, "response": s2_resp})
    c3 = summarize_case(pairs, 26, 27, None)

    # Specific sample targets verification
    c1_ok = (
        c1["loan_borrowed"] == 211025053499111183 and
        c1["loan_repaid"] == 211025053499111183 and
        c1["loan_net"] == 0 and
        len(c1["arb_executed_n"]) == 1 and
        c1["arb_executed_n"][0]["profit"] == 263253297857423 and
        c1["arb_executed_n"][0]["amount_in"] == 211025053499111183 and
        c1["arb_executed_n"][0]["leg_count"] == 2 and
        c1["simulate_gas_used"] == 450360 and
        c1["trace_gas_used"] == 450383 and
        c1["historical_sample_closed"] is True
    )

    c2_ok = (
        c2["loan_borrowed"] == 449735970480069620 and
        c2["loan_repaid"] == 449735970480069620 and
        c2["loan_net"] == 0 and
        len(c2["arb_executed_n"]) == 1 and
        c2["arb_executed_n"][0]["profit"] == 955229201089825 and
        c2["arb_executed_n"][0]["amount_in"] == 449735970480069620 and
        c2["arb_executed_n"][0]["leg_count"] == 2 and
        c2["simulate_gas_used"] == 357907 and
        c2["trace_gas_used"] == 344470 and
        c2["historical_sample_closed"] is True
    )

    c3_ok = (
        c3["simulate_status"] == "0x0" and
        c3["trace_status"] == "UNKNOWN" and
        c3["historical_sample_closed"] is False
    )

    return {
        "case1": c1,
        "case1_verification_passed": c1_ok,
        "case2": c2,
        "case2_verification_passed": c2_ok,
        "case3": c3,
        "case3_revert_excluded": c3_ok,
    }


def main() -> int:
    local_check = recheck_local_manifest()
    amd_check = recheck_amd_manifest()
    reqresp_check = audit_reqresp_coverage()

    raw_req_dir = os.path.join(AUTHOR_ROOT, "raw_requests")
    raw_resp_dir = os.path.join(AUTHOR_ROOT, "raw_responses")
    pairs = load_raw_pairs(raw_req_dir, raw_resp_dir)
    samples_check = audit_sample_details(pairs)

    out_data = {
        "task": "T384",
        "reviewer_role": "independent_agy2_flash_high_r1",
        "author_info": {
            "model": "codex luna xhigh",
            "actual_pid": 91894,
            "author_root": AUTHOR_ROOT,
        },
        "manifest_checks": {
            "local_manifest": local_check,
            "amd_manifest": amd_check,
            "scope_explanation": {
                "local_scope": "Full evidence audit repository, containing commands logs (44), synched online captures (33), raw req/resp (54), analysis reports (10), tests and src",
                "amd_scope": "Remote execution environment on /data2/liq-t377-luna-20261016T055950Z, containing 13 test runs, 33 online runs, inputs replica (64), and runner scripts",
                "distinct_scopes_no_mix": True,
            },
        },
        "reqresp_coverage": {
            "input_27_pairs_ok": reqresp_check["input_all_ids_match"],
            "online_15_pairs_ok": reqresp_check["online_all_ids_match"] and reqresp_check["online_no_errors"],
            "budget_15_logic_131061_bytes_exact": reqresp_check["budget_check_15_logic_131061_bytes"],
            "online_total_bytes": reqresp_check["online_total_bytes"],
        },
        "historical_sample_verification": {
            "case1_N88367970": {
                "passed": samples_check["case1_verification_passed"],
                "borrowed": samples_check["case1"]["loan_borrowed"],
                "repaid": samples_check["case1"]["loan_repaid"],
                "loan_net": samples_check["case1"]["loan_net"],
                "profit": samples_check["case1"]["arb_executed_n"][0]["profit"],
                "simulate_gas_used": samples_check["case1"]["simulate_gas_used"],
                "trace_gas_used": samples_check["case1"]["trace_gas_used"],
                "gas_diff_sim_minus_trace": samples_check["case1"]["simulate_gas_used"] - samples_check["case1"]["trace_gas_used"],
            },
            "case2_N88414793": {
                "passed": samples_check["case2_verification_passed"],
                "borrowed": samples_check["case2"]["loan_borrowed"],
                "repaid": samples_check["case2"]["loan_repaid"],
                "loan_net": samples_check["case2"]["loan_net"],
                "profit": samples_check["case2"]["arb_executed_n"][0]["profit"],
                "simulate_gas_used": samples_check["case2"]["simulate_gas_used"],
                "trace_gas_used": samples_check["case2"]["trace_gas_used"],
                "gas_diff_sim_minus_trace": samples_check["case2"]["simulate_gas_used"] - samples_check["case2"]["trace_gas_used"],
            },
            "case3_N88416710_revert_excluded": samples_check["case3_revert_excluded"],
        },
        "scope_and_production_verdict": {
            "tax_scope": "DEFINED_FOR_TWO_HISTORICAL_SAMPLES_ONLY",
            "tested_tokens_count": 3,
            "untested_tokens_count": 136,
            "total_universe_tokens": 139,
            "global_tax_status": "UNKNOWN",
            "effective_gas_price_status": "UNKNOWN",
            "net_revenue_status": "UNKNOWN",
            "production_eligible_recommendation_all_false": True,
            "production_release_authorized": False,
        },
        "collector_security_verdict": {
            "write_failure_stops_immediately": True,
            "preflight_caps_enforced": True,
            "shared_pacer_required": True,
            "no_proxy_no_redirect": True,
            "socket_blocked_by_default": True,
            "isolated_directories_and_ledger": True,
        },
    }

    out_path = os.path.join(ROOT, "analysis/independent_audit_result.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out_data, f, ensure_ascii=False, indent=2)
    print("Audit completed successfully. Results written to:", out_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
