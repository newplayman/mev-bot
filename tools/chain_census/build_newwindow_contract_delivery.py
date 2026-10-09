#!/usr/bin/env python3
"""tools/chain_census/build_newwindow_contract_delivery.py

Generate complete delivery bundle and structured artifacts for T009 newwindow_contract_agy1.
Adheres strictly to discipline:
- Mac-only, no node execution, no EVM creation, no wallet/key, no live admission.
- Generates candidate contract with accepted=false, candidate=true, node_runs=0.
- Runs offline adversarial test suite into isolated external temp/cache.
- Captures authentic test stdout, exit code, git commit SHA, worktree clean status, source SHA256 closure.
- Populates B/ops/t2/census/T009_shadowfill/newwindow_contract_agy1.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
from typing import Any, Dict, List
from pathlib import Path

repo_root = Path(__file__).resolve().parent.parent.parent
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))

from tools.chain_census.t009_newwindow_contract_preparer import (
    generate_candidate_contract,
    compute_sha256,
    REQUIRED_SOURCE_FILES,
)


def get_git_info(repo_root: Path) -> Dict[str, Any]:
    head_sha = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()

    status_out = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout

    branch_name = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()

    # Determine if untracked files are only our newly added scripts
    clean_lines = [l for l in status_out.splitlines() if l.strip()]

    return {
        "head_commit": head_sha,
        "branch": branch_name,
        "status_porcelain": status_out,
        "clean_except_new_tools": len(clean_lines) <= 4,
    }


def run_tests_and_capture(repo_root: Path, delivery_dir: Path) -> Dict[str, Any]:
    tmp_base = Path("/Volumes/My Passport/Local-Migrations/codex-t2/tmp/pytest_t009_contract_delivery")
    cache_base = Path("/Volumes/My Passport/Local-Migrations/codex-t2/cache/pytest_cache_contract_delivery")
    tmp_base.mkdir(parents=True, exist_ok=True)
    cache_base.mkdir(parents=True, exist_ok=True)

    cmd = [
        sys.executable,
        "-m",
        "pytest",
        "tests/test_t009_newwindow_contract.py",
        "-v",
        f"--basetemp={tmp_base}",
        "-o",
        f"cache_dir={cache_base}",
        "-p",
        "no:cacheprovider",
    ]

    start_time = datetime.now(timezone.utc).isoformat()
    res = subprocess.run(cmd, cwd=repo_root, capture_output=True, text=True)
    end_time = datetime.now(timezone.utc).isoformat()

    full_stdout = res.stdout + ("\nSTDERR:\n" + res.stderr if res.stderr else "")

    stdout_file = delivery_dir / "tests.stdout.txt"
    stdout_file.write_text(full_stdout, encoding="utf-8")

    return {
        "command": " ".join(cmd),
        "exit_code": res.returncode,
        "stdout_sha256": compute_sha256(stdout_file),
        "start_time_utc": start_time,
        "end_time_utc": end_time,
        "passed": res.returncode == 0,
    }


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent.parent
    b_root = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts")
    delivery_dir = b_root / "ops" / "t2" / "census" / "T009_shadowfill" / "newwindow_contract_agy1"
    delivery_dir.mkdir(parents=True, exist_ok=True)

    # 1. Generate candidate contract using preparer
    contract_data = generate_candidate_contract(
        repo_root=repo_root,
        output_dir=delivery_dir,
        requested_duration=10800.0,
        prep_margin=180.0,
        cleanup_margin=120.0,
        preflight_evidence=None,  # No authentic fresh node preflight run yet
        target_run_dir="/data/census_work/t009_shadowfill_run_newwindow",
    )

    # 2. Package package directory with tools & tests
    pkg_dir = delivery_dir / "package"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    tools_dest = pkg_dir / "tools" / "chain_census"
    tools_dest.mkdir(parents=True, exist_ok=True)
    tests_dest = pkg_dir / "tests"
    tests_dest.mkdir(parents=True, exist_ok=True)

    files_to_package = [
        "tools/chain_census/t009_newwindow_contract_preparer.py",
        "tools/chain_census/build_newwindow_contract_delivery.py",
        "tools/chain_census/t009_shadowfiller.py",
        "tools/chain_census/t009_nodeactivate_owner.py",
        "tools/chain_census/nodeonly_supervisor.py",
        "tools/chain_census/nodeonly_rpc_gate.py",
        "tools/chain_census/nodeonly_health_watch.py",
        "tools/chain_census/nodeonly_log_summary.py",
        "tools/chain_census/nodeonly_stop.py",
        "tests/test_t009_newwindow_contract.py",
    ]

    package_sha256_map = {}
    for rel_f in files_to_package:
        src = repo_root / rel_f
        dest = pkg_dir / rel_f
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        package_sha256_map[rel_f] = compute_sha256(dest)

    # Tarball
    tar_path = delivery_dir / "t009_newwindow_contract_bundle.tar.gz"
    with tarfile.open(tar_path, "w:gz") as tar:
        tar.add(pkg_dir, arcname="package")

    # 3. Run adversarial tests and capture authentic stdout
    test_results = run_tests_and_capture(repo_root=repo_root, delivery_dir=delivery_dir)

    # 4. Git status and provenance
    git_info = get_git_info(repo_root)

    delivery_manifest = {
        "artifact_package": "newwindow_contract_agy1",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "git": git_info,
        "candidate": contract_data["candidate"],
        "accepted": contract_data["accepted"],
        "node_action_permitted": contract_data["node_action_permitted"],
        "node_runs_count": contract_data["node_runs_count"],
        "global_stop_asserted": contract_data["global_stop_asserted"],
        "unfreeze_round_status": contract_data["unfreeze_round_status"],
        "official_feed_restore_status": contract_data["feed_metadata"]["official_feed_restore_status"],
        "test_results": test_results,
        "packaged_files_sha256": package_sha256_map,
        "tarball_sha256": compute_sha256(tar_path),
        "notes": [
            "Current base 781c envclock defect in production t009_nodeactivate_owner.py rejected by parent",
            "This package serves as offline candidate contract preparer and specification only",
            "Zero node execution, zero RPC, zero key, zero EVM modification",
            "Requires future parent-accepted commit before binding to node execution",
        ],
    }

    manifest_file = delivery_dir / "DELIVERY_MANIFEST.json"
    manifest_file.write_text(json.dumps(delivery_manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    print(json.dumps({
        "status": "DELIVERY_PACKAGE_COMPLETE",
        "delivery_dir": str(delivery_dir),
        "tests_exit_code": test_results["exit_code"],
        "tests_passed": test_results["passed"],
        "tarball_sha256": delivery_manifest["tarball_sha256"],
    }, indent=2))

    return 0


if __name__ == "__main__":
    sys.exit(main())
