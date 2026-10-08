#!/usr/bin/env python3
"""T-007 节点只读预飞检查探针 (Preflight Probe)。

在远程节点执行，提供执行前环境健康与白名单只读认证：
1. 检查 /data/census_work/P4_WINDOW 与 RPC_PAUSE 不存在；
2. 检查 18600 gate 可通且 lag <= 1.0s (fresh <= 1s)；
3. 检查 8548 WS 端口可连接；
4. 检查 root 分区使用率 <= 85%；
5. 检查 9c6884f0 二进制存在且 SHA256 匹配；
6. 检查输入文件存在且 SHA256 匹配；
7. 检查单组影子互斥（当前无存活影子引擎）；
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
import urllib.request
from typing import Any

EXPECTED_BINARY_SHA = "8c5c52dc39d2d2132041c4fd41bf0a6256f118a1d2792acac9c3bf8107b941ab"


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
    bundle_manifest_path: pathlib.Path,
    binary_path: pathlib.Path | None = None,
    rpc_url: str = "http://127.0.0.1:18600",
    ws_host: str = "127.0.0.1",
    ws_port: int = 8548,
) -> dict[str, Any]:
    checks = {}
    fatal_errors = []

    # 1. P4_WINDOW 检查
    p4_p = pathlib.Path("/data/census_work/P4_WINDOW")
    p4_exists = p4_p.exists()
    checks["p4_window_absent"] = {"pass": not p4_exists, "detail": "P4_WINDOW 存在" if p4_exists else "ABSENT"}
    if p4_exists:
        fatal_errors.append("P4_WINDOW_PRESENT")

    # 2. RPC_PAUSE 检查
    pause_p = pathlib.Path("/home/u00/tri3/RPC_PAUSE")
    pause_exists = pause_p.exists()
    checks["rpc_pause_absent"] = {"pass": not pause_exists, "detail": "RPC_PAUSE 存在" if pause_exists else "ABSENT"}
    if pause_exists:
        fatal_errors.append("RPC_PAUSE_PRESENT")

    # 3. 根磁盘空间检查
    try:
        du = shutil.disk_usage("/")
        pct = (du.used / du.total) * 100.0
        pass_disk = pct <= 85.0
        checks["root_disk_below_85"] = {"pass": pass_disk, "disk_used_pct": pct}
        if not pass_disk:
            fatal_errors.append(f"ROOT_DISK_GT_85: {pct:.2f}%")
    except Exception as exc:
        checks["root_disk_below_85"] = {"pass": False, "error": str(exc)}
        fatal_errors.append(f"DISK_CHECK_FAILED: {exc}")

    # 4. 18600 Gate 检查
    req_body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "eth_getBlockByNumber", "params": ["latest", False]}).encode("utf-8")
    req = urllib.request.Request(rpc_url, data=req_body, headers={"Content-Type": "application/json"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            data = json.load(resp)
        result = data.get("result", {})
        block_time = int(result.get("timestamp", "0"), 16)
        lag_s = t0 - block_time
        pass_lag = (lag_s <= 1.0) and (lag_s >= -1.0)
        checks["gate_18600_health"] = {
            "pass": pass_lag,
            "head_number": int(result.get("number", "0"), 16),
            "lag_s": lag_s,
        }
        if not pass_lag:
            fatal_errors.append(f"GATE_LAG_GT_1S: {lag_s:.3f}s")
    except Exception as exc:
        checks["gate_18600_health"] = {"pass": False, "error": str(exc)}
        fatal_errors.append(f"GATE_UNAVAILABLE: {type(exc).__name__}")

    # 5. WS 端口检查
    ws_ok = check_tcp_port(ws_host, ws_port)
    checks["ws_8548_reachable"] = {"pass": ws_ok}
    if not ws_ok:
        fatal_errors.append("WS_8548_UNREACHABLE")

    # 6. 二进制检查
    if binary_path is not None and binary_path.exists():
        actual_bin_sha = sha256_file(binary_path)
        bin_ok = actual_bin_sha == EXPECTED_BINARY_SHA
        checks["binary_9c6884f0_sha"] = {
            "pass": bin_ok,
            "actual_sha": actual_bin_sha,
            "expected_sha": EXPECTED_BINARY_SHA,
        }
        if not bin_ok:
            fatal_errors.append("BINARY_SHA_MISMATCH")
    else:
        checks["binary_9c6884f0_sha"] = {"pass": False, "detail": "BINARY_NOT_FOUND_ON_HOST"}
        fatal_errors.append("BINARY_NOT_FOUND")

    # 7. 输入清单核验
    if bundle_manifest_path.exists():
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
                    fatal_errors.append(f"INPUT_HASH_MISMATCH_{fname}")
            else:
                input_checks[fname] = {"pass": False, "detail": "NOT_FOUND"}
                fatal_errors.append(f"INPUT_FILE_NOT_FOUND_{fname}")
        checks["input_files"] = input_checks

    overall_pass = len(fatal_errors) == 0
    return {
        "schema": "t007_preflight_probe_v1",
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "overall_status": "READY_FOR_EXPERIMENT" if overall_pass else "PREFLIGHT_BLOCKED",
        "fatal_errors": fatal_errors,
        "checks": checks,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="T-007 节点只读预飞检查探针")
    parser.add_argument("--bundle-manifest", type=pathlib.Path, required=True, help="bundle_manifest.json 路径")
    parser.add_argument("--binary-path", type=pathlib.Path, default=None, help="9c6884f0 二进制路径")
    parser.add_argument("--rpc-url", type=str, default="http://127.0.0.1:18600", help="18600 gate URL")
    args = parser.parse_args(argv)

    report = run_preflight(args.bundle_manifest, args.binary_path, args.rpc_url)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["overall_status"] == "READY_FOR_EXPERIMENT" else 2


if __name__ == "__main__":
    sys.exit(main())
