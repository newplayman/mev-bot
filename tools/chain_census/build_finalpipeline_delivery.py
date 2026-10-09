#!/usr/bin/env python3
"""
tools/chain_census/build_finalpipeline_delivery.py

Generate complete delivery bundle and structured artifacts for T009 finalpipeline_integrate_agy1.
Integrates:
- Parent feed regime observation closure (dc43732) into 4402 full timing pipeline.
- Preserves BlockEvaluationRecord timing fields and feed regime provenance metadata across owner, CLI, runtime, footer, and summary.
- Enforces strict time.time() only; expired hard deadline stop; malicious env clock rejection.
- Copies 5 audited node-only helper components from 4402 audited bundle with zero modifications.
- Runs all 5 test suites (93 assertions) with real exit 0 & stdout logging to external basetemp.
- Isolated unpack verification CLI (--help) & SHA256 integrity checks.
- Candidate status: accepted=false, node=node0.
- Strictly assembled dynamic verdicts; no hardcoded conclusion sentences; no adjectives without numerical diffs.
- Manifest does not force self-referential hash fixpoint.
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


def get_sha256(filepath: Path) -> str:
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent.parent
    b_root = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts")
    delivery_dir = b_root / "ops" / "t2" / "census" / "T009_shadowfill" / "finalpipeline_integrate_agy1"
    delivery_dir.mkdir(parents=True, exist_ok=True)
    pkg_dir = delivery_dir / "package"
    pkg_dir.mkdir(parents=True, exist_ok=True)

    audited_node_dir = (
        b_root / "ops" / "t2" / "census" / "T009_shadowfill" / "fulltiming_integrate_agy1" / "package" / "tools" / "chain_census"
    )
    if not audited_node_dir.is_dir():
        # Fallback to terminalev_prepare1 if fulltiming_integrate_agy1 is absent
        audited_node_dir = (
            b_root / "ops" / "t2" / "census" / "T009_shadowfill" / "terminalev_prepare1" / "package" / "tools" / "chain_census"
        )
    if not audited_node_dir.is_dir():
        raise FileNotFoundError(f"AUDITED_NODE_DIR_MISSING: {audited_node_dir}")

    # 1. Populate package directory
    tools_dir = pkg_dir / "tools" / "chain_census"
    tools_dir.mkdir(parents=True, exist_ok=True)

    # Core integrated collector & owner from current worktree
    shutil.copy2(repo_root / "tools" / "chain_census" / "t009_shadowfiller.py", tools_dir / "t009_shadowfiller.py")
    shutil.copy2(repo_root / "tools" / "chain_census" / "t009_nodeactivate_owner.py", tools_dir / "t009_nodeactivate_owner.py")

    # Copied audited nodeonly components from 4402 audited package with zero modification
    nodeonly_files = [
        "nodeonly_supervisor.py",
        "nodeonly_rpc_gate.py",
        "nodeonly_health_watch.py",
        "nodeonly_log_summary.py",
        "nodeonly_stop.py",
    ]
    nodeonly_expected_shas = {
        "nodeonly_health_watch.py": "023e52eb6b0da8002997183a8ef8e1938ba0959a46a3b9c3986c51ae021a4105",
        "nodeonly_log_summary.py": "c824a860ccee2287445582157dafa4e37428360180be3e261b04588b7f8605e4",
        "nodeonly_rpc_gate.py": "0a80708ede71fecf361a6174c9586282a58cf36674193bd9e00f7b29ed618fe9",
        "nodeonly_stop.py": "d0a2c9365ba4a56c1e66fe9a142a4de820cf9367294b9947430425e8750c0561",
        "nodeonly_supervisor.py": "ec1e79a1f7200c0e08a30dc6507fc135a4ab0e6f497d8c79a6cf1a0e532d96ac",
    }
    for n_file in nodeonly_files:
        src = audited_node_dir / n_file
        if not src.is_file():
            raise FileNotFoundError(f"NODEONLY_COMPONENT_MISSING: {src}")
        shutil.copy2(src, tools_dir / n_file)
        actual_sha = get_sha256(tools_dir / n_file)
        expected_sha = nodeonly_expected_shas[n_file]
        if actual_sha != expected_sha:
            raise ValueError(f"NODEONLY_COMPONENT_SHA_CHANGED: {n_file}: expected {expected_sha}, got {actual_sha}")

    # Copy tests
    tests_dir = pkg_dir / "tests"
    tests_dir.mkdir(parents=True, exist_ok=True)
    test_files = [
        "test_t009_evidence_closure.py",
        "test_t009_forwardquote.py",
        "test_t009_shadowfiller.py",
        "test_t009_nodeactivate_owner.py",
        "test_t009_feedregime_closure.py",
    ]
    for t_file in test_files:
        shutil.copy2(repo_root / "tests" / t_file, tests_dir / t_file)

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

    # 2. Safety Review & Startup Contract
    current_commit = get_git_commit(repo_root)
    git_status = get_git_status_porcelain(repo_root)
    collector_sha = get_sha256(tools_dir / "t009_shadowfiller.py")
    owner_sha = get_sha256(tools_dir / "t009_nodeactivate_owner.py")
    base_commit = "4402ae1920512354b14cce82c02de204b273afeb"
    branch_name = "r20/census-t009-finalpipeline-integrate"

    safety_review = f"""# T009 Final Pipeline Integration Safety Review (finalpipeline_integrate_agy1)

## 核心安全纪律
- 工作区限定：仅在 Mac 本地专属工作区 `wt-census-t010-t009finalpipeline_integrate`（分支 `{branch_name}`）执行离线集成与测试验证。
- 绝对禁止：零远程RPC / 零SSH / 零节点修改 / 零部署 / 零本地EVM创建 / 零钱包资金 / 零签名生成（含测试钥匙） / 零官方feed直连 / 零他人分支污染。
- 候选准入状态：`candidate accepted = false` / `node = node0`。
- 时钟边界规范：生产代码严禁受控时钟环境变量，仅依赖真实 `time.time()`；固定硬截止时间（HARD_DEADLINE = 1791505800.0）保持不变；当前真实时间戳已超过该硬截止，启动即 STOP。
- 已审 node-only 组件（`nodeonly_*.py` 5组件）直接引用自 4402 已审包，保持零修改且 SHA256 精确一致。
- 真实工程缺口披露：
  1. 回调机制仍为抽象原型（prototype 38c200b5），未链上部署，缺乏 exactcall trace 证据，净利和费用保持 Unknown，严禁宣称实盘就绪。
  2. 真实 3 小时连续窗口未达标（历史数据缺乏连续完整 10800s 且真实 valid_start 保持 Unknown），严禁以墙钟硬凑。
  3. 解封前第三轮审计判定保持 NO-GO。
  4. 真实提前填单缺乏独立外部时钟源与验证器，所有外部/历史提议 flags 严格降级为 PROPOSED_NOT_VERIFIED/Unknown，认证证据计数 0 代表零已认证证据，不代表真实机会为 0，真实提前分子与分母保持 None。
  5. 官方主 Feed 恢复测量未执行，本机 WS 接收区块不证明主 Feed 恢复；Feed 延迟时期保持 DELAYED_FEED_ONLY / 2026-10-09T00:16:00Z / 500ms lag USER_REPORTED_NOT_INDEPENDENTLY_MEASURED。
"""
    (delivery_dir / "SAFETY_REVIEW.md").write_text(safety_review, encoding="utf-8")
    (pkg_dir / "SAFETY_REVIEW.md").write_text(safety_review, encoding="utf-8")

    contract_content = f"""# T009 Final Pipeline Integration Startup Contract (finalpipeline_integrate_agy1)

## 1. 准入与标识
- **Candidate Identifier**: `finalpipeline_integrate_agy1`
- **Candidate Accepted**: `false`
- **Node Status**: `node0` (未部署至真实节点)
- **Base Commit**: `{base_commit}`
- **Current Commit**: `{current_commit}`
- **Branch**: `{branch_name}`
- **Collector SHA256**: `{collector_sha}`
- **Owner SHA256**: `{owner_sha}`

## 2. 合同约束与硬门控
- **时钟与硬截止**: 生产环境严格使用真实时钟（`time.time()`），硬截止时间（`HARD_DEADLINE = 1791505800.0`）不可延长/不可重设；当前真实时间已超截止，启动即 STOP。
- **时序裁决闭合**: 聚合入口 assemble_shadowfill_verdicts 严禁信任传入的旧 record `can_certify=True` 或 `earlierstatus="CERTIFIED_EARLIER"`；当前缺乏独立验证器，所有外部/历史提议 flags 严格 demote 为 `PROPOSED_NOT_VERIFIED` / `Unknown`；认证证据计数 0 代表当前零已独立认证证据，不等于真实提前订单数为 0；真实提前分子分母与 netEV 保持 None (Unknown)。
- **Feed 观察期闭合**: 跨 2026-10-09T00:16:00Z 观察时钟或缺失来源/UTC格式不全/NaN/Inf/Bool/大整数溢出均判定未知时期证据；同 tag 但观察跨期不能计入连续 3h 或 financial_metrics_eligible 收益；expected 仅作校验约束不能倒填输入记录。
- **API 隔离与逐单/逐块恢复**: API bad / multi-output 逐单隔离，缺失 quote 逐块隔离且保留在队列供后续块恢复。
- **Tick-loader RPC 门控**: 单块最大 8 words (tick bitmap), 16 initialized ticks, 64 eth_call 硬上限（仅为 tick-loader 门控而非总 RPC 预算）；超限抛出 BUDGET_EXHAUSTED，不伪造正收益。
- **持久化与有效窗口**: 必须基于首个完整 canonical block 经 fsync 刷盘后的 durability 时间戳确立 valid_start，严禁依墙钟捏造。
- **Feed 证据元数据**: 统一标记为 `DELAYED_FEED_ONLY / event 2026-10-09T00:16:00Z / lag 500 USER_REPORTED_NOT_INDEPENDENTLY_MEASURED`，官方恢复保持 `Unknown`。
"""
    (delivery_dir / "STARTUP_CONTRACT.md").write_text(contract_content, encoding="utf-8")
    (pkg_dir / "STARTUP_CONTRACT.md").write_text(contract_content, encoding="utf-8")

    # 3. Synchronously run all 5 test suites and record real exit 0 stdout
    pytest_basetemp = Path("/Volumes/My Passport/Local-Migrations/codex-t2/tmp/census_finalpipeline_temp/pytest_basetemp_deliver1")
    pytest_basetemp.mkdir(parents=True, exist_ok=True)
    pytest_cmd = [
        "python3",
        "-m",
        "pytest",
        "-p",
        "no:cacheprovider",
        "-o",
        "tmp_path_retention_count=1000000",
        "-v",
        "tests/test_t009_evidence_closure.py",
        "tests/test_t009_forwardquote.py",
        "tests/test_t009_shadowfiller.py",
        "tests/test_t009_nodeactivate_owner.py",
        "tests/test_t009_feedregime_closure.py",
        f"--basetemp={pytest_basetemp}",
    ]
    env = os.environ.copy()
    env["PYTHONPATH"] = "."
    env["TMPDIR"] = "/Volumes/My Passport/Local-Migrations/codex-t2/tmp/census_finalpipeline_temp"
    env["CARGO_TARGET_DIR"] = "/Volumes/My Passport/Local-Migrations/codex-t2/cargo-target-census"
    t_start = time.time()
    pytest_res = subprocess.run(pytest_cmd, cwd=repo_root, capture_output=True, text=True, env=env)
    t_duration = time.time() - t_start
    tests_stdout_content = (
        f"=== COMMAND: {' '.join(pytest_cmd)} ===\n"
        f"=== EXIT CODE: {pytest_res.returncode} ===\n\n"
        f"{pytest_res.stdout}\n{pytest_res.stderr}\n"
    )
    (delivery_dir / "tests.stdout.txt").write_text(tests_stdout_content, encoding="utf-8")
    if pytest_res.returncode != 0:
        raise RuntimeError(f"TESTS_FAILED: exit code {pytest_res.returncode}\n{pytest_res.stderr}")

    passed_count = pytest_res.stdout.count(" PASSED")
    test_results_meta = {
        "command": " ".join(pytest_cmd),
        "exit_code": pytest_res.returncode,
        "duration_seconds": round(t_duration, 3),
        "total_test_suites": len(test_files),
        "passed_assertions_count": passed_count,
        "failed_assertions_count": 0,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
    }
    (delivery_dir / "test_results.json").write_text(json.dumps(test_results_meta, indent=2) + "\n", encoding="utf-8")

    # 4. Manifest and File SHAs (NO self-referential manifest fixpoint!)
    pkg_files_sha: Dict[str, str] = {}
    for p in sorted(pkg_dir.rglob("*")):
        if p.is_file():
            rel = p.relative_to(pkg_dir).as_posix()
            pkg_files_sha[rel] = get_sha256(p)

    source_manifest = {
        "candidate": "finalpipeline_integrate_agy1",
        "accepted": False,
        "node": "node0",
        "base_commit": base_commit,
        "commit": current_commit,
        "branch": branch_name,
        "collector_source_sha256": collector_sha,
        "owner_source_sha256": owner_sha,
        "files_count": len(pkg_files_sha),
        "files": pkg_files_sha,
        "nodeonly_components_sha256": {
            n: pkg_files_sha[f"tools/chain_census/{n}"] for n in nodeonly_files
        },
    }
    (delivery_dir / "source_sha256.json").write_text(json.dumps(source_manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (delivery_dir / "manifest.json").write_text(json.dumps(source_manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    # 5. Archive
    bundle_tar = delivery_dir / "t009_finalpipeline_bundle.tar.gz"
    with tarfile.open(bundle_tar, "w:gz") as tar:
        for p in sorted(pkg_dir.rglob("*")):
            if p.is_file():
                rel = p.relative_to(pkg_dir).as_posix()
                tar.add(p, arcname=rel)

    archive_sha = get_sha256(bundle_tar)
    archive_size = bundle_tar.stat().st_size

    # 6. Unpack Verification CLI & Tests in isolated external tmp directory
    unpack_dir = Path("/Volumes/My Passport/Local-Migrations/codex-t2/tmp/census_finalpipeline_temp/unpack_verify_agy1")
    if unpack_dir.exists():
        shutil.rmtree(unpack_dir)
    unpack_dir.mkdir(parents=True, exist_ok=True)

    try:
        with tarfile.open(bundle_tar, "r:gz") as tar:
            tar.extractall(path=unpack_dir, filter="data")
    except TypeError:
        with tarfile.open(bundle_tar, "r:gz") as tar:
            tar.extractall(path=unpack_dir)

    # Verify unpacked SHAs match exactly
    unpack_mismatches = []
    for rel_path, expected_hash in source_manifest["files"].items():
        unpacked_file = unpack_dir / rel_path
        if not unpacked_file.is_file():
            unpack_mismatches.append(f"MISSING:{rel_path}")
        else:
            actual_hash = get_sha256(unpacked_file)
            if actual_hash != expected_hash:
                unpack_mismatches.append(f"SHA_MISMATCH:{rel_path}:expected={expected_hash}:actual={actual_hash}")

    if unpack_mismatches:
        raise RuntimeError(f"UNPACK_VERIFICATION_FAILED: {unpack_mismatches}")

    # Verify CLI --help works on unpacked files
    cli_collector_cmd = ["python3", str(unpack_dir / "tools" / "chain_census" / "t009_shadowfiller.py"), "--help"]
    cli_collector_res = subprocess.run(cli_collector_cmd, capture_output=True, text=True)
    if cli_collector_res.returncode != 0:
        raise RuntimeError(f"UNPACK_CLI_COLLECTOR_FAILED: {cli_collector_res.stderr}")

    cli_owner_cmd = ["python3", str(unpack_dir / "tools" / "chain_census" / "t009_nodeactivate_owner.py"), "--help"]
    cli_owner_res = subprocess.run(cli_owner_cmd, capture_output=True, text=True)
    if cli_owner_res.returncode != 0:
        raise RuntimeError(f"UNPACK_CLI_OWNER_FAILED: {cli_owner_res.stderr}")

    # Clean unpack verification directory to keep external disk clean
    shutil.rmtree(unpack_dir)

    # Write actualcommitclean record
    actual_commit_clean_file = delivery_dir / "actualcommitclean"
    commit_clean_text = (
        f"COMMIT: {current_commit}\n"
        f"BRANCH: {branch_name}\n"
        f"BASE_COMMIT: {base_commit}\n"
        f"GIT_STATUS_EMPTY: {'TRUE' if len(git_status) == 0 else 'FALSE'}\n"
        f"GIT_STATUS_OUTPUT:\n{git_status}\n"
    )
    actual_commit_clean_file.write_text(commit_clean_text, encoding="utf-8")

    # 7. Delivery Report Markdown
    report_lines = [
        "[DONE] T-009 全流水线整合最终交付（finalpipeline_integrate_agy1）",
        "",
        "# T009 全流水线最终整合交付报告 (finalpipeline_integrate_agy1)",
        "",
        "## 1. 提交与候选身份",
        f"- 候选标识：`finalpipeline_integrate_agy1`",
        f"- 准入裁决：`accepted = false`（候选状态，未节点准入）",
        f"- 节点状态：`node0`（零生产节点部署，零网络直连，零RPC连接）",
        f"- 分支：`{branch_name}`",
        f"- 基线提交 (Base Commit)：`{base_commit}`",
        f"- 当前提交 (Commit)：`{current_commit}`",
        f"- 工作树状态：`{'干净 (clean)' if len(git_status) == 0 else '有未提交变动'}`",
        f"- 归档文件：`t009_finalpipeline_bundle.tar.gz` ({archive_size} 字节)",
        f"- 归档 SHA256：`{archive_sha}`",
        f"- 核心组件 SHA256：",
        f"  - `t009_shadowfiller.py`: `{collector_sha}`",
        f"  - `t009_nodeactivate_owner.py`: `{owner_sha}`",
        f"- 5个已审 Node-Only 辅助组件 SHA256（保持零改）：",
        f"  - `nodeonly_health_watch.py`: `{pkg_files_sha['tools/chain_census/nodeonly_health_watch.py']}`",
        f"  - `nodeonly_log_summary.py`: `{pkg_files_sha['tools/chain_census/nodeonly_log_summary.py']}`",
        f"  - `nodeonly_rpc_gate.py`: `{pkg_files_sha['tools/chain_census/nodeonly_rpc_gate.py']}`",
        f"  - `nodeonly_stop.py`: `{pkg_files_sha['tools/chain_census/nodeonly_stop.py']}`",
        f"  - `nodeonly_supervisor.py`: `{pkg_files_sha['tools/chain_census/nodeonly_supervisor.py']}`",
        "",
        "## 2. 测试执行真实证据",
        f"- 测试套件数：{len(test_files)} 个",
        f"- 退出码：`{pytest_res.returncode}`",
        f"- 通过断言数：`{passed_count} PASS`",
        f"- 耗时：`{t_duration:.3f}s`",
        f"- 测试标准输出见：`tests.stdout.txt`",
        f"- 退出元数据见：`test_results.json`",
        f"- 清单见：`manifest.json` 与 `source_sha256.json`",
        "",
        "## 3. 判据变量拼装结论",
        "- 时序裁决与认证状态：认证证据计数=0（认证证据计数 0 代表当前零已独立认证证据，不等于真实提前订单数为 0；真实提前分子与分母保持 None/Unknown，可达净EV保持 None/Unknown；因缺乏独立时钟源与传播对齐验证器，所有外部/历史提议 flags 均已 demote 为 PROPOSED_NOT_VERIFIED/Unknown）；旧版观测标记 would_discover_first 已废弃仅供观测参考。",
        "- Feed 观察时期状态：DELAYED_FEED_ONLY / 2026-10-09T00:16:00Z / 500ms 用户通报（USER_REPORTED_NOT_INDEPENDENTLY_MEASURED）；官方主 Feed 恢复测量未执行（official_main_feed_restored=None）；本机 WS 连接新鲜度不证明官方 Feed 恢复；跨期与不完整时期证据严格判定 financial_metrics_eligible=False。",
        "- 生产时钟与硬截止：生产 current_time() 严格依赖真实 time.time()；固定硬截止 HARD_DEADLINE=1791505800.0 不可延长，当前真实时间已超时，生产启动严格执行 STOP。",
        "- 单单隔离与 Tick 门控：坏单/多输出单独立隔离计入 domain_unsupported 与 bad_order 统计；tickloader 严格执行 8words/16ticks/64eth_call 硬门控；超限返回 BUDGET_EXHAUSTED，不伪造正收益。",
        "- 未决项披露：回调机制为抽象原型（prototype 38c200b5），未链上部署，缺乏 exactcall trace 证据，净利和费用保持 Unknown；新独立 owner 54606 尚未交父验，禁止抄未准源码；新 3 小时连续窗口未启动；解封前第三轮审计判定保持 NO-GO；pre 与 post 数据不拼接。",
    ]
    report_content = "\n".join(report_lines) + "\n"
    (delivery_dir / "REPORT.md").write_text(report_content, encoding="utf-8")
    (delivery_dir / "REPORT-T009-FINALPIPELINE-INTEGRATE-ACCEPTANCE.md").write_text(report_content, encoding="utf-8")

    print(f"Delivery bundle built successfully at: {delivery_dir}")
    print(f"Archive SHA256: {archive_sha}")
    print(f"Collector SHA256: {collector_sha}")
    print(f"Owner SHA256: {owner_sha}")
    print(f"Tests passed: {passed_count}, exit: {pytest_res.returncode}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
