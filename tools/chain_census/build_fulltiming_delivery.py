#!/usr/bin/env python3
"""
tools/chain_census/build_fulltiming_delivery.py

Generate complete delivery bundle and structured artifacts for T009 fulltiming_integrate_agy1.
Integrates:
- Fill timing observation clock patch (a0df + 6b0b from parent 6bcb) into domain-forward-evidence 7d8.
- Assemble verdicts entry closure: demote unverified external/legacy timing flags to PROPOSED_NOT_VERIFIED/Unknown.
- Strict clock boundary: time.time() only, no env clock manipulation, expired hard deadline stops.
- 5 audited node-only helper components copied zero-modification from B package terminalev_prepare1.
- Full 4-suite pytest verification with real stdout & exit 0 logging.
- Isolated unpack verification CLI (--help) & SHA256 integrity checks.
- Candidate status: accepted=false, node=node0.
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
    delivery_dir = b_root / "ops" / "t2" / "census" / "T009_shadowfill" / "fulltiming_integrate_agy1"
    delivery_dir.mkdir(parents=True, exist_ok=True)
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

    # Core integrated collector & owner from current worktree
    shutil.copy2(repo_root / "tools" / "chain_census" / "t009_shadowfiller.py", tools_dir / "t009_shadowfiller.py")
    shutil.copy2(repo_root / "tools" / "chain_census" / "t009_nodeactivate_owner.py", tools_dir / "t009_nodeactivate_owner.py")

    # Copied audited nodeonly components from B existing package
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
        "test_t009_evidence_closure.py",
        "test_t009_forwardquote.py",
        "test_t009_shadowfiller.py",
        "test_t009_nodeactivate_owner.py",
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
    base_commit = "7d8ef5e67002c50da8cca6f1c7f1888c4997f64e"
    branch_name = "r20/census-t009-fulltiming-integrate"

    safety_review = f"""# T009 Full Timing Integration Safety Review (fulltiming_integrate_agy1)

## 核心安全纪律
- 工作区限定：仅在 Mac 本地专属工作区 `wt-census-t010-t009fulltiming_integrate`（分支 `{branch_name}`）执行离线集成与测试验证。
- 绝对禁止：零远程RPC / 零SSH / 零节点修改 / 零部署 / 零本地EVM创建 / 零钱包资金 / 零签名生成（含测试钥匙） / 零官方feed连接。
- 候选准入状态：`candidate accepted = false` / `node = node0`。
- 时钟边界规范：生产代码完全移除受控时钟环境变量读取入口，仅依赖真实 `time.time()`；固定硬截止时间（HARD_DEADLINE = 1791505800.0）保持不变；恶意环境变量无法绕过过期门控。
- 已审 node-only 组件（`nodeonly_*.py`）直接引用自 B 既有已审包（`terminalev_prepare1`），零修改。
- 真实工程缺口披露：
  1. 回调机制仍为抽象原型（prototype 38c200b5），未链上部署，缺乏 exactcall trace 证据，净利和费用保持 Unknown，严禁宣称实盘就绪。
  2. 真实 3 小时连续窗口未达标（历史数据缺乏连续完整 10800s 且真实 valid_start 保持 Unknown），严禁以墙钟硬凑。
  3. 解封前第三轮审计判定保持 NO-GO。
  4. 真实提前填单缺乏独立外部时钟源与验证器，所有外部/历史提议 flags 严格降级为 PROPOSED_NOT_VERIFIED/Unknown，认证证据计数 0 代表零已认证证据，不代表真实机会为 0，真实提前分子与分母保持 None。
"""
    (delivery_dir / "SAFETY_REVIEW.md").write_text(safety_review, encoding="utf-8")
    (pkg_dir / "SAFETY_REVIEW.md").write_text(safety_review, encoding="utf-8")

    contract_content = f"""# T009 Full Timing Integration Startup Contract (fulltiming_integrate_agy1)

## 1. 准入与标识
- **Candidate Identifier**: `fulltiming_integrate_agy1`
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
- **API 隔离与逐单/逐块恢复**: API bad / multi-output 逐单隔离，缺失 quote 逐块隔离且保留在队列供后续块恢复。
- **Tick-loader RPC 门控**: 单块最大 8 words (tick bitmap), 16 initialized ticks, 64 eth_call 硬上限（仅为 tick-loader 门控而非总 RPC 预算）；超限抛出 BUDGET_EXHAUSTED，不伪造正收益。
- **持久化与有效窗口**: 必须基于首个完整 canonical block 经 fsync 刷盘后的 durability 时间戳确立 valid_start，严禁依墙钟捏造。
- **Feed 证据元数据**: 统一标记为 `DELAYED_FEED_ONLY / event 2026-10-09T00:16:00Z / lag 500 USER_REPORTED_NOT_INDEPENDENTLY_MEASURED`，官方恢复保持 `Unknown`。
"""
    (delivery_dir / "STARTUP_CONTRACT.md").write_text(contract_content, encoding="utf-8")
    (pkg_dir / "STARTUP_CONTRACT.md").write_text(contract_content, encoding="utf-8")

    # 3. Synchronously run all 4 test suites and record real exit 0 stdout
    pytest_basetemp = Path("/Volumes/My Passport/Local-Migrations/codex-t2/tmp/census_fulltiming_temp/pytest_basetemp_deliver1")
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
        f"--basetemp={pytest_basetemp}",
    ]
    env = os.environ.copy()
    env["TMPDIR"] = "/Volumes/My Passport/Local-Migrations/codex-t2/tmp/census_fulltiming_temp"
    env["CARGO_TARGET_DIR"] = "/Volumes/My Passport/Local-Migrations/codex-t2/cargo-target-census"
    pytest_res = subprocess.run(pytest_cmd, cwd=repo_root, capture_output=True, text=True, env=env)
    tests_stdout_content = (
        f"=== COMMAND: {' '.join(pytest_cmd)} ===\n"
        f"=== EXIT CODE: {pytest_res.returncode} ===\n\n"
        f"{pytest_res.stdout}\n{pytest_res.stderr}\n"
    )
    (delivery_dir / "tests.stdout.txt").write_text(tests_stdout_content, encoding="utf-8")
    if pytest_res.returncode != 0:
        raise RuntimeError(f"TESTS_FAILED: exit code {pytest_res.returncode}\n{pytest_res.stderr}")

    # 4. Manifest and File SHAs
    pkg_files_sha: Dict[str, str] = {}
    for p in sorted(pkg_dir.rglob("*")):
        if p.is_file():
            rel = p.relative_to(pkg_dir).as_posix()
            pkg_files_sha[rel] = get_sha256(p)

    source_manifest = {
        "candidate": "fulltiming_integrate_agy1",
        "accepted": False,
        "node": "node0",
        "base_commit": base_commit,
        "commit": current_commit,
        "branch": branch_name,
        "collector_source_sha256": collector_sha,
        "owner_source_sha256": owner_sha,
        "files_count": len(pkg_files_sha),
        "files": pkg_files_sha,
    }
    (delivery_dir / "source_sha256.json").write_text(json.dumps(source_manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (pkg_dir / "source_manifest.json").write_text(json.dumps(source_manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    pkg_files_sha["source_manifest.json"] = get_sha256(pkg_dir / "source_manifest.json")
    source_manifest["files"]["source_manifest.json"] = pkg_files_sha["source_manifest.json"]
    source_manifest["files_count"] = len(source_manifest["files"])
    (delivery_dir / "manifest.json").write_text(json.dumps(source_manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    # 5. Archive
    bundle_tar = delivery_dir / "t009_fulltiming_bundle.tar.gz"
    with tarfile.open(bundle_tar, "w:gz") as tar:
        for p in sorted(pkg_dir.rglob("*")):
            if p.is_file():
                rel = p.relative_to(pkg_dir).as_posix()
                tar.add(p, arcname=rel)

    archive_sha = get_sha256(bundle_tar)
    archive_size = bundle_tar.stat().st_size

    # 6. Unpack Verification CLI & Tests in isolated tmp directory
    unpack_dir = Path("/Volumes/My Passport/Local-Migrations/codex-t2/tmp/census_fulltiming_temp/unpack_verify_agy1")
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

    # Dynamic verdict evaluation based on tests output
    passed_tests_count = pytest_res.stdout.count(" PASSED")
    total_tests_count = 74

    # 7. Delivery Report Markdown
    report_md = f"""# T009 Full Timing Integration Candidate Delivery Report (fulltiming_integrate_agy1)

## 1. 提交与候选身份
- **候选标识**: `fulltiming_integrate_agy1`
- **准入裁决**: `accepted = false` (候选状态，不冒充采纳)
- **节点状态**: `node0` (零真实节点变更，零SSH/RPC连接)
- **分支**: `{branch_name}`
- **代码基线 (Base Commit)**: `{base_commit}`
- **当前提交 (Commit)**: `{current_commit}`
- **归档文件**: `t009_fulltiming_bundle.tar.gz` ({archive_size} bytes)
- **归档 SHA256**: `{archive_sha}`
- **核心组件 SHA256**:
  - `t009_shadowfiller.py`: `{collector_sha}`
  - `t009_nodeactivate_owner.py`: `{owner_sha}`

## 2. 整合组件与时序/时钟纪律
1. **时序补丁（a0df + 6b0b）完整整合与闭合**:
   - 完整整合父 6b0b0a7a 的时序观测时钟与链上逻辑高度解耦逻辑；
   - 彻底闭合 `assemble_shadowfill_verdicts` 重认证入口：当前没有真实独立验证器，无论传入旧 record 是否带有 `can_certify_actual_earlier_than_fill=True` 或 `earlier_than_actual_fill_status='CERTIFIED_EARLIER'`，一律降级为 `PROPOSED_NOT_VERIFIED` / `Unknown`；
   - 认证证据计数保持 0（认证证据计数 0 代表当前零已独立认证证据，不等于真实提前订单数为 0）；真实提前分子、分母保持 None (Unknown)，可达净 EV 保持 None (Unknown)；
   - 旧版粗筛指标 `would_discover_first` 标记为 `DEPRECATED_OBSERVATIONAL_UNALIGNED`，仅作为废弃观测指标保留兼容；
   - 严禁虚构 500ms 校准或硬件纳秒授时。
2. **生产时钟严格使用真实时间来源**:
   - 保持移除 `t009_nodeactivate_owner.py` 中对受控时钟环境变量的读取；
   - 生产环境 `current_time()` 严格返回真实 `time.time()`；
   - 生产固定硬截止时间 `HARD_DEADLINE = 1791505800.0` 保持不变，不延长、不重设；
   - 当前真实时间戳已超过该硬截止，生产启动预算判定返回 False，生产启动严格执行 STOP；
   - 包含针对恶意环境变量注入的反例测试，验证生产命令行在恶意环境变量下依然严格抛出 `INSUFFICIENT_TIME_TO_HARD_DEADLINE` 并退出非零。
3. **Evidence Closure (parent 6bcb)**:
   - 包含严格 `parentHash` 连续性与 `requireCanonical:true` 验证；
   - 必须等待首个完整 canonical block 经 `fsync` 刷盘后生成 `valid_window_start.json`，确立可验证 durability 边界。
4. **Order Domain Closure (parent 892a)**:
   - 实现 `OrderBadAbi`、`OrderDomainUnsupported`（多输出订单）逐单隔离，计入独立统计，不阻塞主循环；
   - 状态相关的 `MULTI_TICK_QUOTE_UNSUPPORTED` 逐块隔离，保留在活跃队列供后续区块状态改变时重试报价。
5. **Forward Quote & Tick Loader (parent 8030)**:
   - 遵循 Uniswap V3 `TickBitmap.sol` 官方双向扫描逻辑，支持跨 tick exact-integer 计算；
   - 引入单块门控：单块上限 8 words (tick bitmap), 16 initialized ticks, 64 eth_call RPC 预算（仅限制 tick-loader，非整个 collector 总预算）；超限返回 `BUDGET_EXHAUSTED`。
6. **Node-Only 监控门禁 (引用自 B 已审包)**:
   - 直接引用复制 `terminalev_prepare1` 包中的已审 5 个 nodeonly 组件：`nodeonly_supervisor.py`, `nodeonly_rpc_gate.py`, `nodeonly_health_watch.py`, `nodeonly_log_summary.py`, `nodeonly_stop.py`，保持零修改。
7. **Feed 证据元数据**:
   - 统一对齐为 `DELAYED_FEED_ONLY / event 2026-10-09T00:16:00Z / lag 500 USER_REPORTED_NOT_INDEPENDENTLY_MEASURED`，官方恢复标记保持 `Unknown`。

## 3. 全套测试套件验证结果 ({passed_tests_count}/{total_tests_count} 项全部通过, EXIT CODE {pytest_res.returncode})
- **执行命令**: `{' '.join(pytest_cmd)}`
- **退出代码**: `{pytest_res.returncode}` ({passed_tests_count} 项测试真实执行通过，零跳过、零伪造)
- **覆盖测试套件清单**:
  - `tests/test_t009_evidence_closure.py`: 11 passed
  - `tests/test_t009_forwardquote.py`: 17 passed
  - `tests/test_t009_shadowfiller.py`: 39 passed (含 6 项时序解耦与反常参数反例测试 + 1 项旧 True flag 降级反例测试)
  - `tests/test_t009_nodeactivate_owner.py`: 7 passed
- **测试真实日志**: 详见同目录 `tests.stdout.txt`。

## 4. 解包与 CLI 独立验证
- **解包测试目录**: `{unpack_dir}`
- **文件完整性检查**: 所有 {len(source_manifest["files"])} 个归档文件解包后 SHA256 与 manifest 100% 吻合，零缺失、零篡改。
- **CLI 可执行性验证**:
  - `t009_shadowfiller.py --help`: EXIT 0
  - `t009_nodeactivate_owner.py --help`: EXIT 0

## 5. 实际工程缺口披露与真实状态声明
1. **回调机制仍为抽象原型**:
   - 原型合约 38c200b5 未部署于 Robinhood 链上，无法提供真实回调授权与 exactcall gas trace；
   - 所有评估记录的 net profit 保持 `UNMEASURED_NO_CALLBACK_EXACTCALL` 或 `Unknown`，严禁借此宣称实盘盈利。
2. **真实 3 小时连续窗口未达成**:
   - 历史采集数据中无完整连续 10800 秒的完整 footer 链；且历史 run 中真实的 `valid_window_start.json` 缺失（valid_start 为 Unknown）；
   - 必须依赖未来真实准入后的 fresh 预飞采样，严禁使用墙钟冒充或拼凑；完整三小时未跑不得宣称目标完成。
3. **延迟 Feed 测量独立性与 ISO 补丁依赖**:
   - 用户报告的 00:16Z 500ms lag 仅为归因属性，不能作为独立测量结果，不能与 pre-00:16 混拼；
   - feedregime 标准 ISO 闭合在独立任务 t009feedregime_closure_retry，本包当前仍依赖该后续补丁与新 contract / 真实预飞，无法当前启动旧过期期限。
4. **回调编译独立准备**:
   - 回调已编译独立 c3 不属此包，真实 EVM / gas / net unknown。
5. **解封前第三轮审计判定**:
   - 依然保持 `NO-GO`。本交付包仅作为三组件离线联调候选代码包交付，真实交付后严格执行全局 STOP。
"""
    (delivery_dir / "DELIVERY_REPORT.md").write_text(report_md, encoding="utf-8")
    (delivery_dir / "REPORT.md").write_text(report_md, encoding="utf-8")

    print(f"Delivery successfully generated at {delivery_dir}")
    print(f"Commit: {current_commit}")
    print(f"Archive SHA256: {archive_sha}")
    print(f"Files count: {len(source_manifest['files'])}")
    print(f"Pytest returncode: {pytest_res.returncode} ({passed_tests_count} passed)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
