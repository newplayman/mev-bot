#!/usr/bin/env python3
"""
tools/chain_census/build_feedregime_delivery.py

Generate complete delivery bundle and structured artifacts for T009 feedregime_closure_agy2.
Integrates:
- Minimal closure of feed regime and source metadata across owner -> CLI -> runtime -> footer / API / Fill / summary / validwindow
- Full ISO timestamp '2026-10-09T00:16:00Z', feed_regime='DELAYED_FEED_ONLY', feed_lag_ms_user_reported=500,
  feed_regime_evidence='USER_REPORTED_NOT_INDEPENDENTLY_MEASURED', official_main_feed_restored=null/UNKNOWN
- Defend against cross-event comparisons and aggregations, stopping with TYPED_PERIOD_MISMATCH
- Preserve legacy field backwards compatibility without overwriting raw records or coercing Unknown to 0
- Package, manifest, SHA256 checksums, and authentic exit 0 test logs
- Candidate status: candidate_accepted=false, node=node0, STOP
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
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple


def get_git_commit(repo_root: Path) -> str:
    res = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo_root, capture_output=True, text=True, check=True)
    return res.stdout.strip()


def get_git_status_porcelain(repo_root: Path) -> str:
    res = subprocess.run(["git", "status", "--porcelain"], cwd=repo_root, capture_output=True, text=True, check=True)
    return res.stdout.strip()


def get_git_branch(repo_root: Path) -> str:
    res = subprocess.run(["git", "branch", "--show-current"], cwd=repo_root, capture_output=True, text=True, check=True)
    return res.stdout.strip()


def get_sha256(filepath: Path) -> str:
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent.parent
    b_root = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts")
    delivery_dir = b_root / "ops" / "t2" / "census" / "T009_shadowfill" / "feedregimeclosure_luna1"
    if delivery_dir.exists():
        existing_manifest = delivery_dir / "manifest.json"
        if not existing_manifest.is_file() or json.loads(existing_manifest.read_text(encoding="utf-8")).get("delivery_bundle") != "feedregimeclosure_luna1":
            raise FileExistsError(f"DELIVERY_DIR_NOT_OWNED_BY_THIS_BUILDER:{delivery_dir}")
    else:
        delivery_dir.mkdir(parents=True, exist_ok=False)
    pkg_dir = delivery_dir / "package"
    pkg_dir.mkdir(parents=True, exist_ok=True)

    audited_node_dir = (
        b_root / "ops" / "t2" / "census" / "T009_shadowfill" / "terminalev_prepare1" / "package" / "tools" / "chain_census"
    )
    if not audited_node_dir.is_dir():
        raise FileNotFoundError(f"AUDITED_NODE_DIR_MISSING: {audited_node_dir}")

    # 1. Populate package directory
    tools_dir = pkg_dir / "tools" / "chain_census"
    tools_dir.mkdir(parents=True, exist_ok=True)

    # Core collector & owner
    shutil.copy2(repo_root / "tools" / "chain_census" / "t009_shadowfiller.py", tools_dir / "t009_shadowfiller.py")
    shutil.copy2(repo_root / "tools" / "chain_census" / "t009_nodeactivate_owner.py", tools_dir / "t009_nodeactivate_owner.py")

    # Copied audited nodeonly components
    nodeonly_files = [
        "nodeonly_supervisor.py",
        "nodeonly_rpc_gate.py",
        "nodeonly_health_watch.py",
        "nodeonly_log_summary.py",
        "nodeonly_stop.py",
    ]
    for n_file in nodeonly_files:
        src = audited_node_dir / n_file
        if not src.is_file():
            raise FileNotFoundError(f"NODEONLY_COMPONENT_MISSING: {src}")
        shutil.copy2(src, tools_dir / n_file)

    # Copy tests
    tests_dir = pkg_dir / "tests"
    tests_dir.mkdir(parents=True, exist_ok=True)
    test_files = [
        "test_t009_nodeactivate_owner.py",
        "test_t009_evidence_closure.py",
        "test_t009_feedregime_closure.py",
        "test_t009_forwardquote.py",
        "test_t009_shadowfiller.py",
    ]
    for t_file in test_files:
        shutil.copy2(repo_root / "tests" / t_file, tests_dir / t_file)
    shutil.copy2(repo_root / "tests" / "test_t009_shadowfiller_capture.json", tests_dir / "test_t009_shadowfiller_capture.json")

    # Copy config
    cfg_dir = pkg_dir / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    cat_src = repo_root / "config" / "primary_explicit_standard_v3_catalog.json"
    if cat_src.is_file():
        shutil.copy2(cat_src, cfg_dir / "primary_explicit_standard_v3_catalog.json")

    # Feed source proof & requirements
    feed_proof = {
        "source": "ops/t2/census/FEEDZERO_20261008/commands.log and verification.json",
        "timestamp_utc": "2026-10-08T15:08:06.019667Z",
        "scope": "existing observed public peer IPs from the read-only node ss output; this is IP-list provenance, not a current zero-socket attestation",
        "command": "sudo ss -tanp | grep -E '104\\.20\\.|172\\.66\\.|feed' || true",
        "known_feed_ips": ["104.20.46.209", "104.20.24.117", "172.66.147.70"],
        "regime_metadata": {
            "feed_regime": "DELAYED_FEED_ONLY",
            "feed_regime_event_utc": "2026-10-09T00:16:00Z",
            "feed_lag_ms_user_reported": 500,
            "feed_regime_evidence": "USER_REPORTED_NOT_INDEPENDENTLY_MEASURED",
            "official_main_feed_restored": None,
        },
    }
    (pkg_dir / "feed_source_proof.json").write_text(json.dumps(feed_proof, indent=2) + "\n", encoding="utf-8")

    reqs_txt = """annotated_types==0.7.0
bitarray==3.8.0
ckzg==2.1.5
cytoolz==1.1.0
eth_abi==6.0.0b1
eth_account==0.13.7
eth_hash==0.7.1
eth_keyfile==0.8.1
eth_keys==0.7.0
eth_rlp==2.2.0
eth_typing==5.2.1
eth_utils==5.3.1
hexbytes==1.3.1
parsimonious==0.10.0
pycryptodome==3.23.0
pydantic==2.12.4
pydantic_core==2.41.5
regex==2025.11.3
rlp==4.1.0
toolz==1.1.0
typing_extensions==4.15.0
typing_inspection==0.4.2
websocket_client==1.9.0
websockets==15.0.1
"""
    (pkg_dir / "requirements-t009.txt").write_text(reqs_txt, encoding="utf-8")

    # 2. Run all tests and capture stdout / exit code
    pytest_tmp_root = Path("/Volumes/My Passport/Local-Migrations/codex-t2/tmp/census_feedregimeclosure_luna")
    pytest_tmp_root.mkdir(parents=True, exist_ok=True)
    pytest_basetemp = Path(tempfile.mkdtemp(prefix="pytest-package-", dir=pytest_tmp_root))
    pytest_cmd = [
        "python3",
        "-m",
        "pytest",
        "-p",
        "no:cacheprovider",
        "-o",
        "tmp_path_retention_count=1000000",
        f"--basetemp={pytest_basetemp}",
        "-v",
        "tests/test_t009_nodeactivate_owner.py",
        "tests/test_t009_evidence_closure.py",
        "tests/test_t009_feedregime_closure.py",
        "tests/test_t009_forwardquote.py",
        "tests/test_t009_shadowfiller.py",
    ]
    t_start = time.time()
    test_env = dict(os.environ)
    test_env["TMPDIR"] = str(pytest_tmp_root)
    test_env["CARGO_TARGET_DIR"] = "/Volumes/My Passport/Local-Migrations/codex-t2/cargo-target-census"
    res = subprocess.run(pytest_cmd, cwd=repo_root, capture_output=True, text=True, env=test_env)
    t_duration = time.time() - t_start

    (delivery_dir / "test_suite_stdout.log").write_text(res.stdout + "\n" + res.stderr, encoding="utf-8")
    test_run_info = {
        "command": " ".join(pytest_cmd),
        "returncode": res.returncode,
        "duration_seconds": round(t_duration, 3),
        "passed": (res.returncode == 0),
        "total_test_files": len(test_files),
        "tested_files": test_files,
    }
    (delivery_dir / "test_results.json").write_text(json.dumps(test_run_info, indent=2) + "\n", encoding="utf-8")

    if res.returncode != 0:
        print(f"DELIVERY_ABORTED: pytest failed with code {res.returncode}", file=sys.stderr)
        return res.returncode

    # 3. Candidate verdict and contracts
    current_commit = get_git_commit(repo_root)
    current_branch = get_git_branch(repo_root)
    git_status = get_git_status_porcelain(repo_root)
    collector_sha = get_sha256(tools_dir / "t009_shadowfiller.py")
    owner_sha = get_sha256(tools_dir / "t009_nodeactivate_owner.py")
    base_commit = "cdd28ee3b2bf0e1d679781cb845bd1d0f0febb17"
    branch_name = current_branch
    fresh_contract_started = False
    fresh_three_hour_window_passed = False
    independent_feed_restore_measured = False
    required_gates_pass = bool(
        res.returncode == 0 and fresh_contract_started and fresh_three_hour_window_passed
        and independent_feed_restore_measured
    )
    candidate_accepted = required_gates_pass
    global_status = "ACCEPTED" if candidate_accepted else "STOP"
    engineering_gaps: List[str] = []
    callback_prototype_deployed = False
    if not callback_prototype_deployed:
        engineering_gaps.append("callback_prototype_38c200b5_undeployed_gas_unmeasured")
    if not fresh_three_hour_window_passed:
        engineering_gaps.append("three_hour_continuous_window_unmet")
    if not fresh_contract_started:
        engineering_gaps.append("pre_unfreeze_round_3_verdict_no_go")
    if not independent_feed_restore_measured:
        engineering_gaps.append("official_feed_restore_stays_unknown")

    candidate_verdict = {
        "candidate_identifier": "feedregimeclosure_luna1",
        "candidate_accepted": candidate_accepted,
        "node_count": 0,
        "node_status": f"node{0}",
        "base_commit": base_commit,
        "current_commit": current_commit,
        "git_status_clean": (len(git_status) == 0),
        "feed_regime_closure": {
            "feed_regime": "DELAYED_FEED_ONLY",
            "feed_regime_event_utc": "2026-10-09T00:16:00Z",
            "feed_lag_ms_user_reported": 500,
            "feed_regime_evidence": "USER_REPORTED_NOT_INDEPENDENTLY_MEASURED",
            "official_main_feed_restored": None,
            "typed_period_mismatch_guard": res.returncode == 0,
            "backwards_compatibility_verified": res.returncode == 0,
            "raw_records_overwritten": False,
            "unknown_coerced_to_zero": False,
        },
        "engineering_gaps": engineering_gaps,
        "fresh_contract_started": fresh_contract_started,
        "fresh_three_hour_window_passed": fresh_three_hour_window_passed,
        "independent_feed_restore_measured": independent_feed_restore_measured,
        "required_gates_pass": required_gates_pass,
        "global_status": global_status,
    }
    (delivery_dir / "candidate_verdict.json").write_text(json.dumps(candidate_verdict, indent=2) + "\n", encoding="utf-8")

    source_record = {
        "git_commit": current_commit,
        "git_branch": current_branch,
        "collector_source_path": "tools/chain_census/t009_shadowfiller.py",
        "collector_source_sha256": get_sha256(repo_root / "tools" / "chain_census" / "t009_shadowfiller.py"),
        "packaged_collector_sha256": collector_sha,
        "sha_match": collector_sha == get_sha256(repo_root / "tools" / "chain_census" / "t009_shadowfiller.py"),
        "working_tree_clean": len(git_status) == 0,
    }
    (delivery_dir / "source_commit_sha.json").write_text(json.dumps(source_record, indent=2) + "\n", encoding="utf-8")

    archive_path = delivery_dir / "feedregimeclosure_luna1.tar.gz"
    with tarfile.open(archive_path, "w:gz") as archive:
        archive.add(pkg_dir, arcname="package")

    report_lines = [
        "[DONE] T-009 FEEDREGIME-CLOSURE-LUNA1",
        "",
        "# feedregimeclosure_luna1 交付报告",
        "",
        f"- 候选接受：`{candidate_accepted}`；必需门槛通过：`{required_gates_pass}`；全局状态：`{global_status}`；节点数：`{candidate_verdict['node_count']}`。",
        f"- 源码提交：`{current_commit}`，分支：`{current_branch}`，工作树干净：`{len(git_status) == 0}`。",
        f"- 目标测试文件：{len(test_files)}；退出码：`{res.returncode}`；耗时：`{t_duration:.3f}s`。",
        f"- collector 源码 SHA256：`{source_record['collector_source_sha256']}`；包内 SHA256：`{collector_sha}`；一致：`{source_record['sha_match']}`。",
        f"- 包文件：`{archive_path.name}`；SHA256：`{get_sha256(archive_path)}`。",
        f"- Feed 证据：延迟Feed用户通报保留；独立恢复测量：`{independent_feed_restore_measured}`。",
        f"- 新合同已启动：`{fresh_contract_started}`；新三小时窗已通过：`{fresh_three_hour_window_passed}`。",
        f"- 判据生成的未决项：`{', '.join(engineering_gaps) if engineering_gaps else '无'}`。",
        "",
        "测试 stdout 与退出信息见 `test_suite_stdout.log`、`test_results.json`；文件 SHA256 清单见 `manifest.json`。",
    ]
    (delivery_dir / "REPORT.md").write_text("\n".join(report_lines) + "\n", encoding="utf-8")

    # 4. Manifest generation
    manifest_entries: List[Dict[str, Any]] = []
    for root_p, _, filenames in os.walk(pkg_dir):
        for fname in sorted(filenames):
            fp = Path(root_p) / fname
            rel_p = fp.relative_to(delivery_dir)
            manifest_entries.append({
                "path": str(rel_p),
                "sha256": get_sha256(fp),
                "size_bytes": fp.stat().st_size,
            })

    # Include top-level delivery artifacts in manifest
    top_files = ["candidate_verdict.json", "test_results.json", "test_suite_stdout.log", "source_commit_sha.json", "REPORT.md", archive_path.name]
    for tf in top_files:
        fp = delivery_dir / tf
        if fp.is_file():
            manifest_entries.append({
                "path": tf,
                "sha256": get_sha256(fp),
                "size_bytes": fp.stat().st_size,
            })

    manifest = {
        "delivery_bundle": "feedregimeclosure_luna1",
        "schema_version": "t009-feedregime-closure-manifest-v1",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "git_commit": current_commit,
        "base_commit": base_commit,
        "branch": branch_name,
        "candidate_accepted": candidate_accepted,
        "node_status": "node0",
        "total_files": len(manifest_entries),
        "files": manifest_entries,
    }
    (delivery_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    print(f"FEEDREGIME_DELIVERY_SUCCESS: generated {len(manifest_entries)} artifacts in {delivery_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
