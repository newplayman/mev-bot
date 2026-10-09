#!/usr/bin/env python3
"""tools/chain_census/build_newwindow_contract_delivery.py

Generate complete delivery bundle and structured artifacts for T009 newwindow_contract_agy2.
Adheres strictly to discipline:
- Mac-only, no node execution, no EVM creation, no wallet/key, no live admission.
- Generates candidate contract with accepted=false, candidate=true, node_runs=0, node_action_permitted=false.
- Re-verifies external 7d8 pipeline reference package but marks NOT_APPROVED due to absence of authentic parent admission.
- Runs offline adversarial test suite into isolated external temp/cache.
- Captures authentic test stdout, exit code, git commit SHA, worktree clean status, source SHA256 closure.
- Populates B/ops/t2/census/T009_shadowfill/newwindow_contract_agy2 without contaminating newwindow_contract_agy1.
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

repo_root = Path(__file__).resolve().parent.parent.parent
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))

from tools.chain_census.t009_newwindow_contract_preparer import (
    generate_candidate_contract,
    compute_sha256,
    STANDARD_CLOSURE_FILES,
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

    clean_lines = [l for l in status_out.splitlines() if l.strip()]

    return {
        "head_commit": head_sha,
        "branch": branch_name,
        "status_porcelain": status_out,
        "is_clean": len(clean_lines) == 0,
    }


def run_tests_and_capture(repo_root: Path, delivery_dir: Path) -> Dict[str, Any]:
    tmp_base = Path("/Volumes/My Passport/Local-Migrations/codex-t2/tmp/pytest_t009_contract_delivery_retry")
    cache_base = Path("/Volumes/My Passport/Local-Migrations/codex-t2/cache/pytest_cache_contract_delivery_retry")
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
    b_root = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts")
    delivery_dir = b_root / "ops" / "t2" / "census" / "T009_shadowfill" / "newwindow_contract_agy2"
    delivery_dir.mkdir(parents=True, exist_ok=True)

    # Load 7d8 reference manifest if available
    ref_7d8_manifest_path = b_root / "ops" / "t2" / "census" / "T009_shadowfill" / "fullpipeline_integrate_agy2" / "manifest.json"
    ref_7d8_manifest = None
    if ref_7d8_manifest_path.is_file():
        ref_7d8_manifest = json.loads(ref_7d8_manifest_path.read_text(encoding="utf-8"))

    # 1. Generate candidate contract using Attempt 2 preparer
    contract_data = generate_candidate_contract(
        repo_root=repo_root,
        output_dir=delivery_dir,
        expected_manifest=ref_7d8_manifest,
        expected_commit="7d8ef5e67002c50da8cca6f1c7f1888c4997f64e" if ref_7d8_manifest else None,
        parent_approval=None,  # Crucial discipline: No authentic parent admission material present!
        preflight_evidence=None,  # No authentic fresh node preflight run yet
        data_sample=None,  # No synthetic dummy data injected!
        target_run_dir="/data/census_work/t009_shadowfill_run_newwindow_retry",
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
        "tests/test_t009_newwindow_contract.py",
    ]

    # Include existing closure files if present in worktree
    for rel_f in STANDARD_CLOSURE_FILES:
        if (repo_root / rel_f).is_file() and rel_f not in files_to_package:
            files_to_package.append(rel_f)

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

    # Copy report to delivery directory if present
    report_file = repo_root / "REPORT-T009-NEWWINDOW-CONTRACT.md"
    if report_file.is_file():
        shutil.copy2(report_file, delivery_dir / "REPORT-T009-NEWWINDOW-CONTRACT.md")

    # 4. Git status and provenance
    git_info = get_git_info(repo_root)

    delivery_manifest = {
        "artifact_package": "newwindow_contract_agy2",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "git": git_info,
        "candidate": contract_data["candidate"],
        "accepted": contract_data["accepted"],
        "node_action_permitted": contract_data["node_action_permitted"],
        "node_runs_count": contract_data["node_runs_count"],
        "global_stop_asserted": contract_data["global_stop_asserted"],
        "unfreeze_round_status": contract_data["unfreeze_round_status"],
        "official_feed_restore_status": contract_data["feed_metadata"]["official_feed_restore_status"],
        "parent_approval_status": contract_data["parent_approval_status"],
        "test_results": test_results,
        "packaged_files_sha256": package_sha256_map,
        "tarball_sha256": compute_sha256(tar_path),
        "notes": [
            "Attempt 2 candidate newwindow contract preparer and full specification package",
            "Referenced external 7d8 pipeline candidate without declaring full parent approval",
            "Strict 5-process tuple bindings specified (owner/launcher/gate/health/log)",
            "Strict path isolation enforced under /data/census_work without parent directory escaping",
            "Strict timing budget >= 11100s enforced against unmanipulated time.time()",
            "Zero node execution, zero RPC, zero key, zero EVM modification, global STOP asserted",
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
