#!/usr/bin/env python3
"""Execute the T378 main CLI and five field mutations plus manifest self-wash."""
from __future__ import annotations
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

ROOT = Path(sys.argv[1]).resolve()
SCRIPT = ROOT / "scripts" / "liq_posthoc_candidate_cli_v10.py"
GUARD = ROOT / "tests" / "offline_socket_guard.py"
BASE_MANIFEST = ROOT / "inputs" / "manifest-v3.json"
BASE = json.loads(BASE_MANIFEST.read_bytes())
RUN_ID = "t378-" + str(time.time_ns()) + "-" + uuid.uuid4().hex[:8]
RECORD_PATH = ROOT / "out" / (RUN_ID + "-command-records.jsonl")
with RECORD_PATH.open("xb") as records:
    results = []
    base_candidate_path = BASE["candidates_path"]
    base_raw = (ROOT / base_candidate_path).read_bytes()
    base_rows = [json.loads(x) for x in base_raw.splitlines() if x.strip()]
    if len(base_rows) != 2:
        raise SystemExit("EXPECTED_TWO_T373_CANDIDATES")

    def digest(raw):
        return hashlib.sha256(raw).hexdigest()

    def exclusive(path, raw):
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as out:
            out.write(raw)
            out.flush()

    def add_entry(manifest, relative):
        raw = (ROOT / relative).read_bytes()
        manifest["artifacts"] = [x for x in manifest["artifacts"] if x.get("path") != relative]
        manifest["artifacts"].append({"path": relative, "bytes": len(raw), "sha256": digest(raw)})

    def serialize_rows(rows):
        return b"".join((json.dumps(x, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode() for x in rows)

    def run_case(name, manifest_path, manifest_raw, candidate_path, guarded=False):
        out_rel = "out/" + RUN_ID + "-" + name
        command = [sys.executable, str(GUARD), str(SCRIPT)]
        command += ["--root", str(ROOT), "--manifest", str(manifest_path),
                    "--manifest-sha256", digest(manifest_raw), "--candidates", candidate_path,
                    "--out-dir", out_rel]
        completed = subprocess.run(command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
        stdout_rel = "out/" + RUN_ID + "-" + name + ".stdout.bin"
        stderr_rel = "out/" + RUN_ID + "-" + name + ".stderr.bin"
        exclusive(ROOT / stdout_rel, completed.stdout)
        exclusive(ROOT / stderr_rel, completed.stderr)
        row = {"name": name, "argv": command, "returncode": completed.returncode,
               "stdout_path": stdout_rel, "stdout_sha256": digest(completed.stdout), "stdout_bytes": len(completed.stdout),
               "stderr_path": stderr_rel, "stderr_sha256": digest(completed.stderr), "stderr_bytes": len(completed.stderr),
               "out_report_path": out_rel + "/report.json", "socket_guarded": True}
        records.write((json.dumps(row, sort_keys=True) + "\n").encode())
        records.flush()
        report_path = ROOT / out_rel / "report.json"
        report = json.loads(report_path.read_bytes()) if report_path.is_file() else None
        results.append({"name": name, "returncode": completed.returncode, "report": report})
        return report

    base_report = run_case("baseline-offline-socket-guard", BASE_MANIFEST, BASE_MANIFEST.read_bytes(), base_candidate_path, True)
    if not base_report or base_report.get("rpc", {}).get("http_requests") != 0:
        results[-1]["assertion"] = "DEFAULT_NETWORK_ACCESS_NOT_ZERO"
    elif not all(x.get("source_binding", {}).get("status") == "BOUND_DIAGNOSTIC_SOURCE"
                 and x.get("event", {}).get("decode_status") == "DECODED" and x.get("gas_used") is not None
                 and x.get("status") == "UNKNOWN" and x.get("net_profit_wei") is None
                 for x in base_report.get("results", [])):
        results[-1]["assertion"] = "REAL_T373_EVENT_GAS_BINDING_OR_UNKNOWN_GATE_MISMATCH"

    mutations = {
        "tamper-calldata": lambda p: p.update({"calldata": p["calldata"][:-1] + ("0" if p["calldata"][-1] != "0" else "1")}),
        "tamper-quote": lambda p: p.update({"local_quote_ref": {"manifest_path": "inputs/t373/independent_verification_samples.json", "record_id": "forged"}}),
        "tamper-id": lambda p: p.update({"expected_request_id": int(p["expected_request_id"]) + 8000}),
        "tamper-parent": lambda p: p.update({"parent_hash": "0x" + "11" * 32}),
        "tamper-prefix": lambda p: p.update({"prefix_index": 999999, "trigger_index": 999999}),
    }
    for name, mutate in mutations.items():
        rows = copy.deepcopy(base_rows)
        mutate(rows[0]["candidate_payload"])
        candidate_rel = "inputs/tamper/" + RUN_ID + "-" + name + ".jsonl"
        candidate_raw = serialize_rows(rows)
        exclusive(ROOT / candidate_rel, candidate_raw)
        manifest = copy.deepcopy(BASE)
        manifest["candidates_path"] = candidate_rel
        add_entry(manifest, candidate_rel)
        manifest_rel = "inputs/tamper/" + RUN_ID + "-" + name + "-manifest.json"
        manifest_raw = (json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode()
        exclusive(ROOT / manifest_rel, manifest_raw)
        report = run_case(name, ROOT / manifest_rel, manifest_raw, candidate_rel)
        if not report or not all(x.get("status") == "UNKNOWN" for x in report.get("results", [])):
            results[-1]["assertion"] = "TAMPER_NOT_UNKNOWN"

    # Change both candidate source reference and input artifact manifest hash; pinned T373 source must still reject.
    rows = copy.deepcopy(base_rows)
    summary_rel = "inputs/tamper/" + RUN_ID + "-mutated-summary.json"
    summary = json.loads((ROOT / "inputs/t373/tax_proof_summary.json").read_bytes())
    summary["detailed_results"][0]["amount_in"] = int(summary["detailed_results"][0]["amount_in"]) + 1
    summary_raw = (json.dumps(summary, sort_keys=True, indent=2) + "\n").encode()
    exclusive(ROOT / summary_rel, summary_raw)
    rows[0]["candidate_payload"]["source_path"] = summary_rel
    rows[0]["candidate_payload"]["source_sha256"] = digest(summary_raw)
    rows[0]["raw_refs"]["source_path"] = summary_rel
    candidate_rel = "inputs/tamper/" + RUN_ID + "-manifest-selfwash.jsonl"
    candidate_raw = serialize_rows(rows)
    exclusive(ROOT / candidate_rel, candidate_raw)
    manifest = copy.deepcopy(BASE)
    manifest["candidates_path"] = candidate_rel
    add_entry(manifest, summary_rel)
    add_entry(manifest, candidate_rel)
    manifest_rel = "inputs/tamper/" + RUN_ID + "-manifest-selfwash.json"
    manifest_raw = (json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode()
    exclusive(ROOT / manifest_rel, manifest_raw)
    report = run_case("manifest-selfwash", ROOT / manifest_rel, manifest_raw, candidate_rel)
    if not report or report.get("results", [{}])[0].get("source_binding", {}).get("status") != "UNKNOWN":
        results[-1]["assertion"] = "PINNED_SOURCE_MANIFEST_SELFWASH_ACCEPTED"

    failed = [x["name"] for x in results if x.get("assertion") or x.get("returncode") != 0]
    summary = {"run_id": RUN_ID, "candidate_n": 2, "test_n": len(results), "failed": failed,
               "commands_path": RECORD_PATH.relative_to(ROOT).as_posix(),
               "results": [{"name": x["name"], "returncode": x["returncode"], "assertion": x.get("assertion"),
                            "statuses": [r.get("status") for r in x.get("report", {}).get("results", [])] if x.get("report") else [],
                            "first_case_reasons": x.get("report", {}).get("results", [{}])[0].get("reasons", []) if x.get("report") else []}
                           for x in results]}
    summary_raw = (json.dumps(summary, sort_keys=True, indent=2) + "\n").encode()
    summary_path = ROOT / "out" / (RUN_ID + "-test-summary.json")
    exclusive(summary_path, summary_raw)
    print(json.dumps({"run_id": RUN_ID, "test_n": len(results), "failed": failed,
                      "summary_path": summary_path.relative_to(ROOT).as_posix(),
                      "commands_path": RECORD_PATH.relative_to(ROOT).as_posix()}, sort_keys=True))
    if failed:
        raise SystemExit(1)
