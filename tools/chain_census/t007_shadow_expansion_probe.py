#!/usr/bin/env python3
"""T-007 节点只读预飞检查探针 (Preflight Probe)。

在远程节点执行，提供执行前环境健康与白名单只读认证：
1. 检查 /data/census_work/P4_WINDOW 与 RPC_PAUSE 不存在（只读，绝不创建）；
2. 检查 nodeonly 健康网关 schema (通过注入的 health.json 验证 timestamp_wall, healthy, fail_closed, arrival_age<=1.0s, log_guard 等；严禁将裸 getBlock 视作健康)；
3. 检查 8548 WS 端口可连接；
4. 检查 root 分区使用率 <= 85%；
5. 检查 9c6884f0 二进制存在且 SHA256 精确匹配 8c5c52dc39d2d2132041c4fd41bf0a6256f118a1d2792acac9c3bf8107b941ab；
6. 检查输入文件存在且 SHA256 匹配，包含本机原路径 54MB pair_persistence.json (SHA ccd34de3613dfda7ac3473803998f1bd84830eb0b2ce648ed4b1fbfcb05b7e61)；
7. 检查单组影子引擎互斥（当前无存活 rh-engine 进程）；
8. 输出机器可读 JSON，供下一级执行者审计。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import shutil
import socket
import sys
import time
from typing import Any

from tools.chain_census.t007_shadow_expansion_supervisor import (
    validate_nodeonly_health,
    check_gate_health,
    check_no_competing_engines,
    check_root_disk_usage,
    check_or_reuse_gate,
)

EXPECTED_BINARY_SHA = "8c5c52dc39d2d2132041c4fd41bf0a6256f118a1d2792acac9c3bf8107b941ab"
EXPECTED_PAIR_PERSISTENCE_SHA = "ccd34de3613dfda7ac3473803998f1bd84830eb0b2ce648ed4b1fbfcb05b7e61"
DEFAULT_PAIR_PERSISTENCE_PATH = pathlib.Path("/home/ubuntu/hotpath/t018_inputs_601901e86935/pair_persistence.json")


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def check_tcp_port(host: str, port: int, timeout_s: float = 2.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout_s):
            return True
    except Exception:
        return False


def run_preflight(
    bundle_manifest_path: pathlib.Path | None = None,
    binary_path: pathlib.Path | None = None,
    rpc_url: str = "http://127.0.0.1:18600",
    ws_host: str = "127.0.0.1",
    ws_port: int = 8548,
    health_file: pathlib.Path | None = None,
    pair_persistence_path: pathlib.Path | None = None,
    now_wall: float | None = None,
) -> dict[str, Any]:
    checks: dict[str, Any] = {}
    fatal_errors: list[str] = []

    # 1. P4_WINDOW 只读检查
    p4_p = pathlib.Path("/data/census_work/P4_WINDOW")
    p4_exists = p4_p.exists()
    checks["p4_window_absent"] = {"pass": not p4_exists, "detail": "P4_WINDOW_PRESENT" if p4_exists else "ABSENT"}
    if p4_exists:
        fatal_errors.append("P4_WINDOW_PRESENT: 全局 P4 信号激活，禁止启动")

    # 2. RPC_PAUSE 只读检查
    pause_p = pathlib.Path("/home/u00/tri3/RPC_PAUSE")
    pause_exists = pause_p.exists()
    checks["rpc_pause_absent"] = {"pass": not pause_exists, "detail": "RPC_PAUSE_PRESENT" if pause_exists else "ABSENT"}
    if pause_exists:
        fatal_errors.append("RPC_PAUSE_PRESENT")

    # 3. 根磁盘空间检查 (读取失败 Unknown 必须停止而非 0.0，>85% 必须停止)
    try:
        pct = check_root_disk_usage("/")
        pass_disk = pct <= 85.0
        checks["root_disk_below_85"] = {
            "pass": pass_disk,
            "disk_used_pct": round(pct, 2),
            "diff_to_threshold": round(85.0 - pct, 2),
        }
        if not pass_disk:
            diff_gt = pct - 85.0
            fatal_errors.append(f"ROOT_DISK_GT_85: {pct:.2f}% > 85.00% (diff={diff_gt:.2f}%)")
    except Exception as exc:
        checks["root_disk_below_85"] = {"pass": False, "error": str(exc)}
        fatal_errors.append(f"DISK_CHECK_FAILED: {exc}")

    # 4. 单 engine 进程互斥检查
    try:
        check_no_competing_engines()
        checks["single_engine_mutex"] = {"pass": True, "detail": "NO_COMPETING_ENGINE"}
    except RuntimeError as exc:
        checks["single_engine_mutex"] = {"pass": False, "detail": str(exc)}
        fatal_errors.append(str(exc))

    # 5. Nodeonly 健康网关检查与复用检查 (严禁使用裸 getBlock 检查)
    gate_reuse_info = check_or_reuse_gate(rpc_url=rpc_url, health_file=health_file)
    gate_info = check_gate_health(rpc_url=rpc_url, health_file=health_file, now_wall=now_wall)
    gate_pass = gate_info.get("healthy", False)
    checks["gate_18600_health"] = {
        "pass": gate_pass,
        "detail": gate_info.get("reason"),
        "lag_s": gate_info.get("lag_s"),
        "fail_closed": gate_info.get("fail_closed", True),
        "gate_reuse_action": gate_reuse_info.get("action"),
    }
    if not gate_pass:
        fatal_errors.append(f"GATE_UNHEALTHY: {gate_info.get('reason')}")

    # 6. WS 端口检查
    ws_ok = check_tcp_port(ws_host, ws_port)
    checks["ws_8548_reachable"] = {"pass": ws_ok}
    if not ws_ok:
        fatal_errors.append(f"WS_PORT_UNREACHABLE_{ws_host}_{ws_port}")

    # 7. 二进制检查
    bin_target = binary_path or pathlib.Path("/home/ubuntu/hotpath/t018_build_9c6884f0f1c923ffa84c197da8913b9856125939/rh-engine-shadow")
    if bin_target.exists():
        actual_bin_sha = sha256_file(bin_target)
        bin_ok = (actual_bin_sha == EXPECTED_BINARY_SHA)
        checks["binary_9c6884f0_sha"] = {
            "pass": bin_ok,
            "actual_sha": actual_bin_sha,
            "expected_sha": EXPECTED_BINARY_SHA,
            "path": str(bin_target),
        }
        if not bin_ok:
            fatal_errors.append(f"BINARY_SHA_MISMATCH: expected {EXPECTED_BINARY_SHA}, got {actual_bin_sha}")
    else:
        checks["binary_9c6884f0_sha"] = {"pass": False, "detail": f"BINARY_NOT_FOUND: {bin_target}"}
        fatal_errors.append(f"BINARY_NOT_FOUND: {bin_target}")

    # 8. 54MB pair_persistence.json 本机原路径检查
    pair_target = pair_persistence_path or DEFAULT_PAIR_PERSISTENCE_PATH
    if pair_target.exists():
        pair_sha = sha256_file(pair_target)
        pair_ok = (pair_sha == EXPECTED_PAIR_PERSISTENCE_SHA)
        pair_size_bytes = pair_target.stat().st_size
        checks["pair_persistence_original_path"] = {
            "pass": pair_ok,
            "path": str(pair_target),
            "size_bytes": pair_size_bytes,
            "actual_sha": pair_sha,
            "expected_sha": EXPECTED_PAIR_PERSISTENCE_SHA,
        }
        if not pair_ok:
            fatal_errors.append(f"PAIR_PERSISTENCE_SHA_MISMATCH: expected {EXPECTED_PAIR_PERSISTENCE_SHA}, got {pair_sha}")
    else:
        checks["pair_persistence_original_path"] = {"pass": False, "detail": f"NOT_FOUND: {pair_target}"}
        fatal_errors.append(f"PAIR_PERSISTENCE_MISSING: {pair_target}")

    # 9. 输入清单核验 (若传入 bundle_manifest_path)
    if bundle_manifest_path is not None and bundle_manifest_path.exists():
        try:
            bundle = json.loads(bundle_manifest_path.read_text(encoding="utf-8"))
            input_audit = bundle.get("audit", {})
            file_hashes = input_audit.get("file_hashes", {})
            inputs_dir = pathlib.Path(bundle.get("audit", {}).get("inputs_dir", ""))
            input_checks = {}
            for fname, expected_hash in file_hashes.items():
                fpath = inputs_dir / fname
                if fpath.exists():
                    act_hash = sha256_file(fpath)
                    match = act_hash == expected_hash
                    input_checks[fname] = {"pass": match, "sha": act_hash}
                    if not match:
                        fatal_errors.append(f"INPUT_HASH_MISMATCH_{fname}: expected {expected_hash}, got {act_hash}")
                else:
                    input_checks[fname] = {"pass": False, "detail": "NOT_FOUND"}
                    fatal_errors.append(f"INPUT_FILE_NOT_FOUND_{fname}")
            checks["input_files"] = input_checks
        except Exception as exc:
            checks["input_manifest_parse"] = {"pass": False, "error": str(exc)}
            fatal_errors.append(f"INPUT_MANIFEST_PARSE_ERROR: {exc}")

    overall_pass = len(fatal_errors) == 0
    verdict_reason = (
        f"预飞检查{'通过' if overall_pass else '阻断'}: "
        f"发现致命错误数={len(fatal_errors)}, "
        f"二进制SHA符合={checks.get('binary_9c6884f0_sha', {}).get('pass', False)}, "
        f"PairPersistence符合={checks.get('pair_persistence_original_path', {}).get('pass', False)}, "
        f"网关健康={gate_pass}, 全局P4不存在={not p4_exists}."
    )

    return {
        "schema": "t007_preflight_probe_v2",
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "overall_status": "READY_FOR_EXPERIMENT" if overall_pass else "PREFLIGHT_BLOCKED",
        "fatal_errors": fatal_errors,
        "verdict_reason": verdict_reason,
        "checks": checks,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle-manifest", type=pathlib.Path, default=None, help="bundle_manifest.json 路径")
    parser.add_argument("--binary-path", type=pathlib.Path, default=None, help="9c6884f0 二进制路径")
    parser.add_argument("--health-file", type=pathlib.Path, default=None, help="注入的 nodeonly health.json 路径")
    parser.add_argument("--pair-persistence", type=pathlib.Path, default=None, help="本机原路径 pair_persistence.json 路径")
    parser.add_argument("--rpc-url", type=str, default="http://127.0.0.1:18600", help="18600 gate URL")
    args = parser.parse_args(argv)

    report = run_preflight(
        bundle_manifest_path=args.bundle_manifest,
        binary_path=args.binary_path,
        rpc_url=args.rpc_url,
        health_file=args.health_file,
        pair_persistence_path=args.pair_persistence,
    )
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["overall_status"] == "READY_FOR_EXPERIMENT" else 2


if __name__ == "__main__":
    sys.exit(main())
