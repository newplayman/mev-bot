#!/usr/bin/env python3
"""Create the offline T009 new window closure delivery from the current checkout."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import uuid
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
    tmp_base = Path("/Volumes/My Passport/Local-Migrations/codex-t2/tmp/pytest_t009_newwindowclosure_luna1_reviewfix")
    tmp_base.mkdir(parents=True, exist_ok=True)

    cmd = [
        sys.executable,
        "-m",
        "pytest",
        "tests/test_t009_newwindow_contract.py",
        "tests/test_t009_evidence_closure.py",
        "tests/test_t009_forwardquote.py",
        "tests/test_t009_nodeactivate_owner.py",
        "tests/test_t009_shadowfiller.py",
        "-v",
        f"--basetemp={tmp_base / (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '_' + uuid.uuid4().hex)}",
        "-p",
        "no:cacheprovider",
        "-o", "tmp_path_retention_count=1000000",
        "-o", "tmp_path_retention_policy=all",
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
    delivery_dir = b_root / "ops" / "t2" / "census" / "T009_shadowfill" / "newwindowclosure_luna1_reviewfix"
    delivery_dir.mkdir(parents=True, exist_ok=True)

    # Load 7d8 reference manifest if available
    ref_dir = b_root / "ops" / "t2" / "census" / "T009_shadowfill" / "fullpipeline_integrate_agy2"
    ref_7d8_manifest_path = ref_dir / "manifest.json"
    ref_7d8_sha_path = ref_dir / "source_sha256.json"
    ref_7d8_package = ref_dir / "package"
    ref_7d8_archive = ref_dir / "t009_fullpipeline_bundle.tar.gz"
    ref_7d8_manifest = None
    if ref_7d8_manifest_path.is_file():
        ref_7d8_manifest = json.loads(ref_7d8_manifest_path.read_text(encoding="utf-8"))
    ref_7d8_sha_manifest = json.loads(ref_7d8_sha_path.read_text(encoding="utf-8")) if ref_7d8_sha_path.is_file() else None

    reference_map_consistent = False
    if ref_7d8_manifest and ref_7d8_sha_manifest:
        outer_files = ref_7d8_manifest.get("files", {}) if isinstance(ref_7d8_manifest.get("files"), dict) else {}
        inner_files = ref_7d8_sha_manifest.get("files", {}) if isinstance(ref_7d8_sha_manifest.get("files"), dict) else {}
        reference_map_consistent = (
            set(outer_files) == set(STANDARD_CLOSURE_FILES)
            and set(inner_files) == set(STANDARD_CLOSURE_FILES)
            and all(outer_files.get(path) == inner_files.get(path) for path in set(outer_files) - {"source_manifest.json"})
            and ref_7d8_manifest.get("commit") == ref_7d8_sha_manifest.get("commit")
        )

    # Build the current offline candidate against the real reference package.
    contract_data = generate_candidate_contract(
        repo_root=ref_7d8_package if ref_7d8_package.is_dir() else repo_root,
        preparer_root=repo_root,
        output_dir=delivery_dir,
        expected_manifest=ref_7d8_manifest,
        expected_manifest_sha256=hashlib.sha256(json.dumps(ref_7d8_manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest() if ref_7d8_manifest else None,
        expected_commit=ref_7d8_manifest.get("commit") if ref_7d8_manifest else None,
        package_file_sha_map=ref_7d8_manifest.get("files") if ref_7d8_manifest else None,
        package_sha256=compute_sha256(ref_7d8_archive) if ref_7d8_archive.is_file() else None,
        actual_package_path=ref_7d8_archive if ref_7d8_archive.is_file() else None,
        parent_approval=None,
        preflight_evidence=None,  # No authentic fresh node preflight run yet
        data_sample=None,  # No synthetic dummy data injected!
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

    # Ship the complete verified reference closure, including docs and manifests
    # that are not present in this preparer's checkout.
    for rel_f in STANDARD_CLOSURE_FILES:
        if rel_f not in files_to_package:
            if (ref_7d8_package / rel_f).is_file() or (repo_root / rel_f).is_file():
                files_to_package.append(rel_f)
            else:
                raise FileNotFoundError(f"required closure file unavailable: {rel_f}")

    package_sha256_map = {}
    for rel_f in files_to_package:
        src = ref_7d8_package / rel_f if rel_f in STANDARD_CLOSURE_FILES and (ref_7d8_package / rel_f).is_file() else repo_root / rel_f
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
    closure = contract_data["source_manifest_closure"]
    report_file = delivery_dir / "REPORT.md"
    report_file.write_text(
        "# [DONE] T-009 新窗口合同校验器 reviewfix\n\n"
        "envclock 检查现在只针对真实启动入口可达的 Python runtime closure；17 项来源文件仍逐项绑定 SHA。\n\n"
        f"- Reference package commit：`{closure['source_package_commit']}`；preparer commit：`{git_info['head_commit']}`。\n"
        f"- reference package 内容完整：`{closure['source_integrity_verified']}`；runtime files：{len(closure['runtime_closure']['files'])}；envclock violations：{closure['envclock_violations_count']}。\n"
        f"- 父批准：`{closure['parent_approved']}`；closure 状态：`{closure['closure_status']}`。因缺少五角色 expected bindings 和完整父批准材料，状态仍为 NOT_APPROVED。\n"
        f"- preflight：`{contract_data['preflight_binding_specification']['current_preflight_evaluation']['preflight_status']}`；node runs：`{contract_data['node_runs_count']}`；node action permitted：`{contract_data['node_action_permitted']}`。\n"
        f"- 交付包 SHA256：`{compute_sha256(delivery_dir / 't009_newwindow_contract_bundle.tar.gz')}`。\n"
        f"- 最终测试 exit：`{test_results['exit_code']}`；stdout SHA256：`{test_results['stdout_sha256']}`。\n"
        "- 反例：真实 7d8 package 内容完整但未批准；非 runtime 测试文件中的 envclock 字符串不影响源码完整性；若生产启动 argv 引用 tests/ 下 Python 文件，该文件仍纳入扫描。\n"
        "- 第一版时序失败与完整重跑证据保留在 `../newwindowclosure_luna1/REPORT.md`，未覆盖。\n"
        "- 未执行节点、SSH、RPC、网络、EVM、密钥、资金或部署操作。\n",
        encoding="utf-8",
    )
    report_sha256 = compute_sha256(report_file)

    delivery_manifest = {
        "artifact_package": "newwindowclosure_luna1_reviewfix",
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
        "reference_package_validation": {
            "manifest_path": str(ref_7d8_manifest_path),
            "source_sha256_path": str(ref_7d8_sha_path),
            "archive_path": str(ref_7d8_archive),
            "archive_sha256_observed_locally": compute_sha256(ref_7d8_archive) if ref_7d8_archive.is_file() else None,
            "outer_inner_sha_maps_consistent_except_internal_self_entry": reference_map_consistent,
            "validated_package_closure": contract_data["source_manifest_closure"],
            "parent_approval_present": contract_data["source_manifest_closure"]["parent_approved"],
        },
        "test_results": test_results,
        "packaged_files_sha256": package_sha256_map,
        "tarball_sha256": compute_sha256(tar_path),
        "report_sha256": report_sha256,
        "notes": [
            "Candidate/source admission remains not approved without complete parent-bound material",
            "Offline test suite uses fresh external basetemp, disabled cache and retained fixtures",
            "No node execution, RPC, key, wallet, EVM, or deployment action was performed",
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
        "report_sha256": report_sha256,
    }, indent=2))

    return test_results["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
