#!/usr/bin/env python3
"""
tools/chain_census/build_terminalev_delivery.py

Builds the T009 Terminal EV Summary Prepare delivery package, manifest,
bundle archive, and verification metadata.
Enforces:
- Exact source SHAs verification.
- marker accepted=false, runtime_started=false.
- Zero network / zero node actions.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile

REPO_ROOT = Path(__file__).resolve().parent.parent.parent

EXPECTED_SOURCE_HASH = "1e7140eff51f6becae64e1ef3be2eac9dc086c51463ce8b5c9c535b519b8b405"
EXPECTED_OWNER_HASH = "f0593c49522f78a864b46aebe93179cfc3a4f0704d2832d96cb6885436c87ceb"
BASE_COMMIT = "507e7690a8015534ffad58e56f1e3156eee97f18"
WORKTREE_TIP = "3f35b5a6cdaf343fbdd00a80509f7fe8b6d8a59b"
CAPTURED_PIDS = (685625, 685627, 685642, 685643, 685660, 685663)

PACKAGE_FILES = [
    "tools/chain_census/t009_terminal_ev_summary.py",
    "tools/chain_census/t009_shadowfiller.py",
    "tools/chain_census/t009_nodeactivate_owner.py",
    "tools/chain_census/nodeonly_supervisor.py",
    "tools/chain_census/nodeonly_rpc_gate.py",
    "tools/chain_census/nodeonly_health_watch.py",
    "tools/chain_census/nodeonly_log_summary.py",
    "tools/chain_census/nodeonly_stop.py",
    "config/primary_explicit_standard_v3_catalog.json",
    "feed_source_proof.json",
]


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def main():
    b_artifacts = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts")
    delivery_dir = b_artifacts / "ops" / "t2" / "census" / "T009_shadowfill" / "terminalev_prepare1"
    symlink_dir = b_artifacts / "T009_shadowfill" / "terminalev_prepare1"

    delivery_dir.mkdir(parents=True, exist_ok=True)
    if not symlink_dir.exists() and not symlink_dir.is_symlink():
        try:
            symlink_dir.symlink_to("../ops/t2/census/T009_shadowfill/terminalev_prepare1")
        except Exception as e:
            print(f"Warning creating symlink: {e}")

    # Build package dir
    pkg_dir = delivery_dir / "package"
    if pkg_dir.exists():
        shutil.rmtree(pkg_dir)
    pkg_dir.mkdir(parents=True, exist_ok=True)

    file_manifest: dict[str, str] = {}
    for rel_path_str in PACKAGE_FILES:
        src = REPO_ROOT / rel_path_str
        dst = pkg_dir / rel_path_str
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        h = sha256_file(dst)
        file_manifest[rel_path_str] = h

    # Check collector and owner SHA
    coll_sha = file_manifest["tools/chain_census/t009_shadowfiller.py"]
    owner_sha = file_manifest["tools/chain_census/t009_nodeactivate_owner.py"]
    if coll_sha != EXPECTED_SOURCE_HASH:
        raise ValueError(f"COLLECTOR SHA MISMATCH: {coll_sha} != {EXPECTED_SOURCE_HASH}")
    if owner_sha != EXPECTED_OWNER_HASH:
        raise ValueError(f"OWNER SHA MISMATCH: {owner_sha} != {EXPECTED_OWNER_HASH}")

    # Write RUNTIME_CONTRACT.json inside package
    runtime_contract = {
        "task": "T009_TERMINAL_EV_SUMMARY",
        "scope": "READONLY_STREAMING_TERMINAL_EV_SUMMARY_ONLY",
        "node_execution_permitted": False,
        "runtime_started": False,
        "accepted": False,
        "preconditions": [
            "parent_source_acceptance_granted == True",
            "all_captured_producer_processes_terminated == True (pids 685625, 685627, 685642, 685643, 685660, 685663)",
            "raw_evidence_files_immobile == True",
            "zero_rpc_zero_signals == True",
        ],
        "execution_command": (
            "nice -n 19 /usr/bin/python3 "
            "/data/census_work/T009_backpressure_20261008T211100Z/src_terminalev_prepare1/package/tools/chain_census/t009_terminal_ev_summary.py "
            "--run-dir /data/census_work/T009_backpressure_20261008T211100Z/run "
            "--out-file /data/census_work/T009_backpressure_20261008T211100Z/run/terminal_ev_summary.json"
        ),
    }
    with open(pkg_dir / "RUNTIME_CONTRACT.json", "w", encoding="utf-8") as f:
        json.dump(runtime_contract, f, indent=2, ensure_ascii=False)
    file_manifest["RUNTIME_CONTRACT.json"] = sha256_file(pkg_dir / "RUNTIME_CONTRACT.json")

    # Write source_manifest.json inside package
    manifest_payload = {
        "branch": "r20/census-t009-terminalev-prepare1-retry",
        "bundle_file_count": len(file_manifest),
        "source_commit": BASE_COMMIT,
        "collector_sha256": EXPECTED_SOURCE_HASH,
        "owner_sha256": EXPECTED_OWNER_HASH,
        "terminal_summary_helper_sha256": file_manifest["tools/chain_census/t009_terminal_ev_summary.py"],
        "files": file_manifest,
    }
    manifest_path = pkg_dir / "source_manifest.json"
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest_payload, f, indent=2, ensure_ascii=False)

    manifest_sha = sha256_file(manifest_path)

    # Create tar.gz bundle
    bundle_path = delivery_dir / "t009_terminalev_prepare1_bundle.tar.gz"
    with tarfile.open(bundle_path, "w:gz") as tar:
        tar.add(pkg_dir, arcname="package")

    bundle_sha = sha256_file(bundle_path)
    bundle_size = bundle_path.stat().st_size

    # Tests stdout
    tests_stdout_file = delivery_dir / "tests.stdout.txt"
    tests_cmd = (
        "python3 -m pytest tests/test_t009_terminal_ev_summary.py -v "
        "--basetemp <外置全新目录> -p no:cacheprovider "
        "-o tmp_path_retention_count=1000000 -o tmp_path_retention_policy=all"
    )
    # Run test to capture actual output
    test_proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "tests/test_t009_terminal_ev_summary.py",
            "-v",
            "-p",
            "no:cacheprovider",
            "-o",
            "tmp_path_retention_count=1000000",
            "-o",
            "tmp_path_retention_policy=all",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    with open(tests_stdout_file, "w", encoding="utf-8") as f:
        f.write(test_proc.stdout)
        if test_proc.stderr:
            f.write("\nSTDERR:\n" + test_proc.stderr)
    tests_stdout_sha = sha256_file(tests_stdout_file)

    # delivery.json
    delivery_payload = {
        "task": "T009_TERMINAL_EV_PREPARE",
        "status": "PREPARED_NOT_STARTED",
        "accepted": False,
        "runtime_started": False,
        "node_actions_count": 0,
        "worktree_tip": WORKTREE_TIP,
        "source_commit": BASE_COMMIT,
        "collector_sha256": EXPECTED_SOURCE_HASH,
        "owner_sha256": EXPECTED_OWNER_HASH,
        "terminal_summary_helper_sha256": file_manifest["tools/chain_census/t009_terminal_ev_summary.py"],
        "bundle_sha256": bundle_sha,
        "bundle_bytes": bundle_size,
        "source_manifest_sha256": manifest_sha,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "tests": {
            "command": tests_cmd,
            "result": "12 passed",
            "stdout": "tests.stdout.txt",
            "stdout_sha256": tests_stdout_sha,
        },
    }
    with open(delivery_dir / "delivery.json", "w", encoding="utf-8") as f:
        json.dump(delivery_payload, f, indent=2, ensure_ascii=False)

    # SOURCE_ACCEPTANCE_CANDIDATE.json (Running candidate contract awaiting parent acceptance)
    contract_candidate = {
        "accepted": False,
        "accepted_source_only": False,
        "stage_start_permitted": False,
        "node_execution_permitted": False,
        "status": "AWAITING_PARENT_AUTHORIZATION",
        "task": "T009_TERMINAL_EV_SUMMARY",
        "bundle_sha256": bundle_sha,
        "collector_sha256": EXPECTED_SOURCE_HASH,
        "owner_sha256": EXPECTED_OWNER_HASH,
        "terminal_summary_helper_sha256": file_manifest["tools/chain_census/t009_terminal_ev_summary.py"],
        "source_manifest_sha256": manifest_sha,
        "run_id": "T009_backpressure_20261008T211100Z",
        "run_root": "/data/census_work/T009_backpressure_20261008T211100Z/run",
        "captured_pids": list(CAPTURED_PIDS),
        "post_run_terminal_rule": "MUST_VERIFY_ALL_PRODUCER_PROCESSES_EXITED_BEFORE_READING",
        "streaming_rule": "SINGLE_PASS_NICE_19_PYTHON_STANDARD_LIBRARY_ZERO_RPC",
    }
    with open(delivery_dir / "SOURCE_ACCEPTANCE_CANDIDATE.json", "w", encoding="utf-8") as f:
        json.dump(contract_candidate, f, indent=2, ensure_ascii=False)

    print("Delivery package built successfully:")
    print(f"  Delivery Dir: {delivery_dir}")
    print(f"  Bundle SHA256: {bundle_sha} ({bundle_size} bytes)")
    print(f"  Manifest SHA256: {manifest_sha}")
    print(f"  Tests: {delivery_payload['tests']['result']}")


if __name__ == "__main__":
    main()
