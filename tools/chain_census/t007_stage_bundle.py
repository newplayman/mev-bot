#!/usr/bin/env python3
"""T-007 节点三级执行 Stage 打包与脚本生成器 (Stage Packager)。

功能：
1. 本地组装目标节点目录 /data/census_work/t007_shadow_expansion/stageprepare；
2. 包含预飞 (preflight)、stage 部署、launch 启动、status 查询、精确 own stop 脚本；
3. 冻结原 T018 引擎参数，仅 watchlist 在 Phase A 与 Phase B 之间变化；
4. 引用节点本机原路径 54MB pair_persistence.json，不拉到 Mac；
5. 精确 own stop 绝不 touch 全局 P4。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import shutil
import stat
import sys
from typing import Any

DEFAULT_STAGE_BASE_DIR = "/data/census_work/t007_shadow_expansion/nodepacket"
ORIGINAL_INPUTS_DIR = "/home/ubuntu/hotpath/t018_inputs_601901e86935"
ORIGINAL_PAIR_PERSISTENCE = f"{ORIGINAL_INPUTS_DIR}/pair_persistence.json"
NODE_BINARY_PATH = "/home/ubuntu/hotpath/t018_build_9c6884f0f1c923ffa84c197da8913b9856125939/rh-engine-shadow"
EXPECTED_BINARY_SHA = "8c5c52dc39d2d2132041c4fd41bf0a6256f118a1d2792acac9c3bf8107b941ab"
EXPECTED_PAIR_PERSISTENCE_SHA = "ccd34de3613dfda7ac3473803998f1bd84830eb0b2ce648ed4b1fbfcb05b7e61"

KNOWN_INPUT_SHAS = {
    "watchlist.json": "83d328569691e28a01cb691333fb8534e8fcb17a939bf344cd2850e8e8125ea3",
    "extended78_watchlist.json": "6a9f45618b760d603a1103c80fafe86fb83bcf3d6cbe93cf37cb9a565efcb265",
    "pool_whitelist.json": "73ac9f5ce3550e8bd3a6d0a7b65bd99bdb037211dd53d99298c35c59db9d0308",
    "plan_config.json": "bde4fd80e964a9c048f02768b24af46d63fb7a036fdea0dadeda9df09551f6ba",
    "tax_cache.json": "69007d951fdd32e78a586a71867679391f0b3932232f047d1b33a968a0f9fafc",
    "pair_persistence.json": "ccd34de3613dfda7ac3473803998f1bd84830eb0b2ce648ed4b1fbfcb05b7e61",
}


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


DEFAULT_GATE_COMMIT_SHA = "b4aee9a7c34089c42c73a7db4cbadd450db57a31"
GATE_SUPERVISOR_SOURCE_SHA = "ec1e79a1f7200c0e08a30dc6507fc135a4ab0e6f497d8c79a6cf1a0e532d96ac"


def generate_stage_package(
    dest_dir: pathlib.Path,
    source_inputs_dir: pathlib.Path,
    repo_root: pathlib.Path,
    gate_commit_sha: str = DEFAULT_GATE_COMMIT_SHA,
    stage_base_dir: str = DEFAULT_STAGE_BASE_DIR,
) -> dict[str, Any]:
    dest_dir.mkdir(parents=True, exist_ok=True)
    inputs_out = dest_dir / "inputs"
    inputs_out.mkdir(parents=True, exist_ok=True)
    tools_out = dest_dir / "tools" / "chain_census"
    tools_out.mkdir(parents=True, exist_ok=True)
    scripts_out = dest_dir / "scripts"
    scripts_out.mkdir(parents=True, exist_ok=True)
    run_dir = dest_dir / "run"
    run_dir.mkdir(parents=True, exist_ok=True)

    # 1. 拷贝输入文件底稿（除 54MB pair_persistence.json 外，pair_persistence 在节点通过软链接接入）
    copied_inputs = {}
    for filename in ["watchlist.json", "extended78_watchlist.json", "pool_whitelist.json", "plan_config.json", "tax_cache.json"]:
        src = source_inputs_dir / filename
        if not src.is_file():
            # 兼容别名
            if filename == "extended78_watchlist.json":
                src = source_inputs_dir / "extended_watchlist.json"
        if src.is_file():
            dst = inputs_out / filename
            shutil.copy2(src, dst)
            copied_inputs[filename] = sha256_file(dst)

    # 2. 拷贝必要的 Python 工具源码
    tools_src_dir = repo_root / "tools" / "chain_census"
    copied_tools = {}
    tool_files = [
        "__init__.py",
        "t007_shadow_expansion_supervisor.py",
        "t007_shadow_expansion_fillsim.py",
        "t007_shadow_expansion_analyzer.py",
        "t007_shadow_expansion_inputs.py",
        "t007_shadow_expansion_probe.py",
        "t007_own_stop.py",
        "t007_gate_owner.py",
        "nodeonly_rpc_gate.py",
        "nodeonly_supervisor.py",
        "nodeonly_health_watch.py",
        "nodeonly_log_summary.py",
        "nodeonly_stop.py",
        "t007_netmetrics_cli.py",
        "t007_netmetrics_collector_adapter.py",
        "t007_netmetrics_observability.py",
        "t007_netmetrics_reducer.py",
    ]
    for tf in tool_files:
        src = tools_src_dir / tf
        if src.is_file():
            dst = tools_out / tf
            shutil.copy2(src, dst)
            copied_tools[tf] = sha256_file(dst)

    # 3. 构造节点实验配置 node_experiment_bundle.json
    node_bundle = {
        "experiment_id": "T007_SHADOW_EXPANSION_STAGEPREPARE_V2",
        "status": "PREPARED_NOT_RUN",
        "discipline": "串行单engine执行，从健康readiness+真实ingest起算，每组>=3600有效秒，全局P4只读，禁止stop触碰P4",
        "gate_binding": {
            "gate_commit_sha": gate_commit_sha,
            "gate_supervisor_source_sha": GATE_SUPERVISOR_SOURCE_SHA,
            "current_accepted_default_sha": DEFAULT_GATE_COMMIT_SHA,
            "independent_gate_dir": f"{stage_base_dir}/gate",
            "independent_gate_health": f"{stage_base_dir}/gate/run/health.json",
            "expired_t009_v6_health_status": "EXPIRED_STOPPED_REJECTED",
            "t009_coordination_status": "T009_V6_STOPPED_GATE_NOT_ALIVE",
            "port_cpu_coordination": {
                "gate_port": 18600,
                "engine_concurrency_limit": 1,
                "process_nice": 19,
                "policy": "reuse_active_or_run_independent_or_queue_serial",
                "rules": [
                    "PORT_18600_EXCLUSIVE_OR_SHARED_RUNNING",
                    "NO_SECOND_GATE_SPAWNED_ON_OCCUPIED_PORT",
                    "NO_KILLING_OTHER_LINE_PROCESSES",
                    "SERIAL_SINGLE_ENGINE_EXECUTION_MAX_1",
                    "NO_TOUCH_GLOBAL_P4"
                ]
            },
            "rpc_url": "http://127.0.0.1:18600",
            "no_second_gate": True,
            "no_interfere_with_owner": True,
            "old_failed_runs_rejected": True,
            "unverified_gate_status": "BLOCKED_WAITING_RUNNING_GATE",
        },
        "metadata_coverage_audit": {
            "total_candidate_pools": 3759,
            "phase_a_baseline_pools": 3023,
            "phase_b_extended_pools": 3101,
            "supplement_resolved_pools": 78,
            "unresolved_uncovered_pools": 658,
            "unresolved_policy": "STRICT_EXCLUSION_NO_MOCK_METADATA",
            "reason": "658 pools lack on-chain poolId/token/fee metadata, fake support strictly banned"
        },
        "sampling_discipline": {
            "sample_interval_max_s": 0.5,
            "verification_mode": "two_endpoint_verified_intervals",
            "health_max_staleness_s": 1.0,
            "reject_future_timestamp": True,
            "reject_nan_inf": True,
            "reject_missing_fields": True,
            "reject_arrival_age_gt_1s": True,
            "root_disk_max_pct": 85.0,
            "root_disk_unknown_stops": True,
            "stop_on_gap": True,
            "no_pseudo_continuous_stitching": True,
        },
        "node_environment": {
            "stage_dir": stage_base_dir,
            "inputs_dir": f"{stage_base_dir}/inputs",
            "run_dir": f"{stage_base_dir}/run",
            "binary_path": NODE_BINARY_PATH,
            "binary_sha256": EXPECTED_BINARY_SHA,
            "original_pair_persistence": ORIGINAL_PAIR_PERSISTENCE,
            "pair_persistence_sha256": EXPECTED_PAIR_PERSISTENCE_SHA,
        },
        "frozen_engine_scalars": {
            "mode": "shadow",
            "quote_mode": "block-final",
            "node_ws": "ws://127.0.0.1:8548",
            "rpc_url": "http://127.0.0.1:18600",
            "max_head_age_ms": "300",
            "head_stale_halt_ms": "600000",
            "nonce_ahead_grace_ns": "500000000",
            "poller_stale_bound_ns": "2000000000",
            "poller_continuous_stale_halt_ns": "10000000000",
            "min_block_margin": "15",
            "min_deadline_margin_s": "1.5",
            "eth_usd_start": "2577.5",
            "eth_price_usd": "2577.5",
            "max_quote_lag_blocks": "100",
            "duration_s": "3900",
            "shadow_owner_address": "0x25fdb76eb2208a6f03231ef3fc8076cabd316726",
        },
        "input_sha256": KNOWN_INPUT_SHAS,
        "phases": ["phase_a", "phase_b"],
        "phase_configs": {
            "phase_a": {
                "phase_name": "phase_a",
                "label": "T018基线池 (3023池)",
                "watchlist_file": "watchlist.json",
                "required_valid_seconds": 3600.0,
                "max_wall_seconds": 4800.0,
                "sample_interval_s": 0.2,
                "stop_on_gap": True,
                "rpc_url": "http://127.0.0.1:18600",
                "binary_path": NODE_BINARY_PATH,
                "binary_sha256": EXPECTED_BINARY_SHA,
                "input_dir": f"{stage_base_dir}/inputs",
                "input_sha256": KNOWN_INPUT_SHAS,
            },
            "phase_b": {
                "phase_name": "phase_b",
                "label": "扩展并集池 (3101池，增量78解析)",
                "watchlist_file": "extended78_watchlist.json",
                "required_valid_seconds": 3600.0,
                "max_wall_seconds": 4800.0,
                "sample_interval_s": 0.2,
                "stop_on_gap": True,
                "rpc_url": "http://127.0.0.1:18600",
                "binary_path": NODE_BINARY_PATH,
                "binary_sha256": EXPECTED_BINARY_SHA,
                "input_dir": f"{stage_base_dir}/inputs",
                "input_sha256": KNOWN_INPUT_SHAS,
            },
        },
    }
    bundle_path = dest_dir / "node_experiment_bundle.json"
    bundle_path.write_text(json.dumps(node_bundle, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # 3.1 运行时路径注入合同 (Runtime Interface Contract)
    runtime_contract = {
        "contract": "T007_GATE_RUNTIME_COORDINATION_CONTRACT",
        "version": "v2.0",
        "description": "独立 Node-Only Gate (18600) 与 T009 修复后共享/串行调度合同，严禁第二 Gate 冲突，严禁杀其它线",
        "gate_port": 18600,
        "rpc_url": "http://127.0.0.1:18600",
        "gate_commit_sha": gate_commit_sha,
        "gate_supervisor_source_sha": GATE_SUPERVISOR_SOURCE_SHA,
        "independent_gate": {
            "work_dir": f"{stage_base_dir}/gate",
            "health_path": f"{stage_base_dir}/gate/run/health.json",
            "pid_path": f"{stage_base_dir}/gate/run/gate.pid",
            "mode": "NODE_ONLY_WITH_LOG_GUARD"
        },
        "expired_t009_v6_health": {
            "path": "/data/census_work/T009_nodeactivate_luna_v6_20261008T1702Z/run/health.json",
            "status": "EXPIRED_STOPPED_REJECTED",
            "reason": "T009 v6 has STOPPED; health file is historical artifact, strictly rejected as stale"
        },
        "metadata_coverage_audit": {
            "total_candidates": 3759,
            "baseline_3023_included": True,
            "extended_78_included": True,
            "missing_658_rejected_fake_support": True,
            "unresolved_uncovered_count": 658,
            "policy": "STRICT_EXCLUSION_NO_MOCK_METADATA"
        },
        "rules": {
            "no_second_gate": True,
            "no_interfere_with_owner": True,
            "no_reuse_old_failed_run_health": True,
            "fail_closed_if_not_running": True,
            "unverified_status": "BLOCKED_WAITING_RUNNING_GATE"
        },
        "port_and_cpu_coordination_rules": {
            "port_18600_exclusive_or_shared": True,
            "no_second_gate_on_occupied_port": True,
            "no_killing_other_line_processes": True,
            "serial_single_engine_max_1": True,
            "cpu_nice_level": 19,
            "fail_closed_if_not_running": True,
            "unverified_status": "BLOCKED_WAITING_RUNNING_GATE"
        },
        "injectable_runtime_parameters": {
            "health_file": {
                "description": "指向当前活跃健康 running gate 的 health.json 绝对路径",
                "default_candidate": f"{stage_base_dir}/gate/run/health.json",
                "validation": "文件存在且 age <= 1.0s，且 healthy=true，且 mode=NODE_ONLY_WITH_LOG_GUARD"
            }
        }
    }
    (dest_dir / "RUNTIME_INTERFACE_CONTRACT.json").write_text(
        json.dumps(runtime_contract, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    # 4. 生成可执行脚本
    # 4.0 start_gate.sh (拉起独立 gate 监听 18600，nice 19)
    start_gate_sh = f"""#!/usr/bin/env bash
set -euo pipefail
echo "[start_gate] Starting independent node-only gate on port 18600..."
mkdir -p {stage_base_dir}/gate/run

python3 {stage_base_dir}/tools/chain_census/t007_gate_owner.py start \\
    --work-dir "{stage_base_dir}/gate" \\
    --tools-dir "{stage_base_dir}/tools/chain_census" \\
    --port 18600 \\
    --upstream "http://127.0.0.1:8547" \\
    --ws-url "ws://127.0.0.1:8548" \\
    --p4-marker "/data/census_work/P4_WINDOW"
"""
    start_gate_sh_file = scripts_out / "start_gate.sh"
    start_gate_sh_file.write_text(start_gate_sh, encoding="utf-8")
    start_gate_sh_file.chmod(start_gate_sh_file.stat().st_mode | stat.S_IEXEC)

    # 4.0.1 stop_gate.sh (精确停止独立 gate，不杀其它线，不碰 P4)
    stop_gate_sh = f"""#!/usr/bin/env bash
set -euo pipefail
echo "[stop_gate] Stopping independent gate safely..."

python3 {stage_base_dir}/tools/chain_census/t007_gate_owner.py stop \\
    --work-dir "{stage_base_dir}/gate"
"""
    stop_gate_sh_file = scripts_out / "stop_gate.sh"
    stop_gate_sh_file.write_text(stop_gate_sh, encoding="utf-8")
    stop_gate_sh_file.chmod(stop_gate_sh_file.stat().st_mode | stat.S_IEXEC)

    # 4.1 stage.sh (非覆盖引用，禁止 -f，禁止破坏旧 fixedpath)
    stage_sh = f"""#!/usr/bin/env bash
set -euo pipefail
echo "[stage] Preparing node directory structure..."
mkdir -p {stage_base_dir}/inputs {stage_base_dir}/run {stage_base_dir}/gate/run {stage_base_dir}/tools/chain_census

# 建立 54MB pair_persistence.json 软链接 (严格非覆盖 ln -s，绝不破坏旧 fixedpath)
TARGET_PAIR="{stage_base_dir}/inputs/pair_persistence.json"
if [ -e "$TARGET_PAIR" ] || [ -L "$TARGET_PAIR" ]; then
    echo "[stage] Target pair_persistence.json already exists, keeping existing non-destructive reference."
elif [ -f "{ORIGINAL_PAIR_PERSISTENCE}" ]; then
    ln -s "{ORIGINAL_PAIR_PERSISTENCE}" "$TARGET_PAIR"
    echo "[stage] Non-destructive link created for pair_persistence.json."
else
    echo "[stage] FAIL_CLOSED: Original pair_persistence.json not found at {ORIGINAL_PAIR_PERSISTENCE}" >&2
    exit 1
fi

echo "[stage] Staging complete."
"""
    stage_sh_file = scripts_out / "stage.sh"
    stage_sh_file.write_text(stage_sh, encoding="utf-8")
    stage_sh_file.chmod(stage_sh_file.stat().st_mode | stat.S_IEXEC)

    # 4.2 preflight.sh
    preflight_sh = f"""#!/usr/bin/env bash
set -euo pipefail
HEALTH_FILE="${{1:-{stage_base_dir}/gate/run/health.json}}"
echo "[preflight] Running read-only preflight check with health_file=$HEALTH_FILE..."

python3 {stage_base_dir}/tools/chain_census/t007_shadow_expansion_probe.py \\
    --binary-path "{NODE_BINARY_PATH}" \\
    --pair-persistence "{ORIGINAL_PAIR_PERSISTENCE}" \\
    --health-file "$HEALTH_FILE" \\
    --rpc-url "http://127.0.0.1:18600"
"""
    preflight_sh_file = scripts_out / "preflight.sh"
    preflight_sh_file.write_text(preflight_sh, encoding="utf-8")
    preflight_sh_file.chmod(preflight_sh_file.stat().st_mode | stat.S_IEXEC)

    # 4.3 launch.sh
    launch_sh = f"""#!/usr/bin/env bash
set -euo pipefail
HEALTH_FILE="${{1:-{stage_base_dir}/gate/run/health.json}}"

echo "[launch] Verifying preflight prerequisites first..."
if ! python3 {stage_base_dir}/tools/chain_census/t007_shadow_expansion_probe.py \\
    --binary-path "{NODE_BINARY_PATH}" \\
    --pair-persistence "{ORIGINAL_PAIR_PERSISTENCE}" \\
    --health-file "$HEALTH_FILE" \\
    --rpc-url "http://127.0.0.1:18600"; then
    echo "[launch] FAIL_CLOSED: Preflight blocked! Gate unverified or prerequisites missing. Refusing launch."
    exit 2
fi

echo "[launch] Preflight OK. Spawning supervisor in background..."
nohup python3 {stage_base_dir}/tools/chain_census/t007_shadow_expansion_supervisor.py \\
    --config {stage_base_dir}/node_experiment_bundle.json \\
    --work-dir {stage_base_dir}/run \\
    --health-file "$HEALTH_FILE" \\
    --fillsim-script {stage_base_dir}/tools/chain_census/t007_shadow_expansion_fillsim.py \\
    > {stage_base_dir}/run/supervisor.stdout.log 2>&1 < /dev/null &

SUP_PID=$!
echo $SUP_PID > {stage_base_dir}/run/supervisor.pid
echo "[launch] Supervisor started with PID $SUP_PID."
"""
    launch_sh_file = scripts_out / "launch.sh"
    launch_sh_file.write_text(launch_sh, encoding="utf-8")
    launch_sh_file.chmod(launch_sh_file.stat().st_mode | stat.S_IEXEC)

    # 4.4 status.sh
    status_sh = f"""#!/usr/bin/env bash
set -euo pipefail
if [ -f "{stage_base_dir}/run/supervisor.pid" ]; then
    PID=$(cat "{stage_base_dir}/run/supervisor.pid")
    if ps -p "$PID" > /dev/null 2>&1; then
        echo "[status] Supervisor PID $PID is RUNNING."
    else
        echo "[status] Supervisor PID $PID is NOT RUNNING."
    fi
else
    echo "[status] No supervisor.pid found."
fi

if [ -f "{stage_base_dir}/run/supervisor_state.json" ]; then
    echo "[status] Recent state:"
    cat "{stage_base_dir}/run/supervisor_state.json"
fi
"""
    status_sh_file = scripts_out / "status.sh"
    status_sh_file.write_text(status_sh, encoding="utf-8")
    status_sh_file.chmod(status_sh_file.stat().st_mode | stat.S_IEXEC)

    # 4.5 own_stop.sh (严格禁止 touch 全局 P4！)
    own_stop_sh = f"""#!/usr/bin/env bash
set -euo pipefail
echo "[own_stop] Executing exact session stop without modifying global P4..."

python3 {stage_base_dir}/tools/chain_census/t007_own_stop.py \\
    --work-dir "{stage_base_dir}/run" \\
    --timeout-s 15.0
"""
    own_stop_sh_file = scripts_out / "own_stop.sh"
    own_stop_sh_file.write_text(own_stop_sh, encoding="utf-8")
    own_stop_sh_file.chmod(own_stop_sh_file.stat().st_mode | stat.S_IEXEC)
    # 计算全部文件 SHA
    manifest_files = {}
    for p in dest_dir.rglob("*"):
        if p.is_file():
            rel = str(p.relative_to(dest_dir))
            manifest_files[rel] = sha256_file(p)

    manifest = {
        "schema": "t007_stage_package_manifest_v1",
        "dest_dir": str(dest_dir),
        "stage_base_dir": stage_base_dir,
        "files_count": len(manifest_files),
        "files_sha256": manifest_files,
        "copied_inputs": copied_inputs,
        "copied_tools": copied_tools,
    }
    manifest_file = dest_dir / "package_manifest.json"
    manifest_file.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest-dir", type=pathlib.Path, required=True, help="打包输出目标目录")
    parser.add_argument("--inputs-dir", type=pathlib.Path, required=True, help="输入底稿目录")
    parser.add_argument("--stage-base-dir", type=str, default=DEFAULT_STAGE_BASE_DIR, help="节点 stage 绝对目录")
    parser.add_argument("--gate-commit-sha", type=str, default=DEFAULT_GATE_COMMIT_SHA, help="绑定 Gate Commit SHA")
    args = parser.parse_args(argv)

    repo_root = pathlib.Path(__file__).resolve().parent.parent.parent
    manifest = generate_stage_package(
        dest_dir=args.dest_dir,
        source_inputs_dir=args.inputs_dir,
        repo_root=repo_root,
        gate_commit_sha=args.gate_commit_sha,
        stage_base_dir=args.stage_base_dir,
    )
    print(json.dumps({"status": "STAGE_PACKAGE_GENERATED", "manifest": manifest}, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
