#!/usr/bin/env python3
"""T-007 影子实验串行机器监督器 (Sequential Supervisor)。

核心特性与守门：
1. 节点 CPU 协调与串行执行：组间串行执行 Phase A (基线) 与 Phase B (扩展并集)，
   严禁同时启动两个引擎！节点同一时间最多 1 个 engine 运行，nice 19。
2. 严格健康护栏：
   - 仅走 18600 研究网关 (拒绝裸 8547 端口连接)；
   - fresh <= 1.0s，持续 lag > 1.0s 立即停；
   - P4_WINDOW 存在立即停；
   - root 磁盘使用率 > 85% 立即停；
   - WS 8548 只读订阅。
3. 严格有效时间门禁：
   - 单组实际有效影子时间 >= 3600s (从 engine startup_ready / node_ingest 就绪开始计，bootstrap 不计)；
   - 单组独立硬截止 <= 4800s；
   - 全实验总硬截止 <= 10800s (3小时)；
   - 任何一组有效时间 < 3600s 拒不合格。
4. 退出状态审计：
   - 所有子进程 (engine, fillsim) 退出码必须严格为 0；
   - 任何子进程非 0 立即拒绝 COMPLETE 并标明原因。
5. 预飞哈希强校验 (Fail-Closed)：
   - 二进制与全部输入文件在启动前严格校验 SHA256，任何不匹配或缺失立即拒绝。
   - 不在节点构建，全部路径重定位至 /data/census_work 规范目录。
6. 断联保护与自主收尾：
   - 监督器独立在后台运行，断联后自行在达到有效时间或硬截止时收尾，不依赖 40min 父级 SSH 会话。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import pathlib
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from typing import Any

try:
    from tools.chain_census.t007_own_stop import (
        BaseProcessIdentityReader,
        LinuxProcIdentityReader,
        MockTestProcessIdentityReader,
        MacTestProcessIdentityReader,
    )
except ImportError:
    from t007_own_stop import (  # type: ignore
        BaseProcessIdentityReader,
        LinuxProcIdentityReader,
        MockTestProcessIdentityReader,
        MacTestProcessIdentityReader,
    )

T018_SUPERVISOR_SHA256 = "ab655a8d2779a46365979f175176210ab628cd40c161fb9ef0529e18a8b80b0a"
P4_WINDOW_PATH = pathlib.Path("/data/census_work/P4_WINDOW")
RPC_PAUSE_PATH = pathlib.Path("/home/u00/tri3/RPC_PAUSE")

KNOWN_BINARY_SHA256 = "8c5c52dc39d2d2132041c4fd41bf0a6256f118a1d2792acac9c3bf8107b941ab"
KNOWN_INPUT_SHAS = {
    "watchlist.json": "83d328569691e28a01cb691333fb8534e8fcb17a939bf344cd2850e8e8125ea3",
    "pool_whitelist.json": "73ac9f5ce3550e8bd3a6d0a7b65bd99bdb037211dd53d99298c35c59db9d0308",
    "plan_config.json": "bde4fd80e964a9c048f02768b24af46d63fb7a036fdea0dadeda9df09551f6ba",
    "tax_cache.json": "69007d951fdd32e78a586a71867679391f0b3932232f047d1b33a968a0f9fafc",
    "pair_persistence.json": "ccd34de3613dfda7ac3473803998f1bd84830eb0b2ce648ed4b1fbfcb05b7e61",
}

# Frozen from T018's node_dual_shadow_supervisor.py common argv. Only file/output
# paths and the watchlist range may vary between T007 phases.
T018_ENGINE_SCALARS = {
    "mode": "shadow", "quote_mode": "block-final",
    "node_ws": "ws://127.0.0.1:8548", "rpc_url": "http://127.0.0.1:18600",
    "max_head_age_ms": "300", "head_stale_halt_ms": "600000",
    "nonce_ahead_grace_ns": "500000000", "poller_stale_bound_ns": "2000000000",
    "poller_continuous_stale_halt_ns": "10000000000", "min_block_margin": "15",
    "min_deadline_margin_s": "1.5", "eth_usd_start": "2577.5",
    "eth_price_usd": "2577.5", "max_quote_lag_blocks": "100", "duration_s": "3900",
    "shadow_owner_address": "0x25fdb76eb2208a6f03231ef3fc8076cabd316726",
}


def build_engine_argv(phase_cfg: dict[str, Any], input_dir: pathlib.Path,
                      phase_dir: pathlib.Path, diag_dir: pathlib.Path,
                      candidates_out: pathlib.Path) -> list[str]:
    """Build actual child argv and reject any drift from frozen T018 settings."""
    flags = dict(T018_ENGINE_SCALARS)
    flags.update({k: str(v) for k, v in phase_cfg.get("engine_flags", {}).items()})
    for key, expected in T018_ENGINE_SCALARS.items():
        if flags.get(key) != expected:
            raise ValueError(f"FAIL_CLOSED: T018 engine flag drift {key}: {flags.get(key)!r} != {expected!r}")
    if phase_cfg.get("rpc_url", flags["rpc_url"]) != flags["rpc_url"]:
        raise ValueError("FAIL_CLOSED: phase rpc_url differs from frozen T018 rpc_url")
    required_pair = input_dir / "pair_persistence.json"
    if not required_pair.is_file():
        raise FileNotFoundError(f"FAIL_CLOSED: required pair persistence missing: {required_pair}")
    expected_pair_sha = phase_cfg.get("input_sha256", {}).get(
        "pair_persistence.json", KNOWN_INPUT_SHAS["pair_persistence.json"])
    actual_pair_sha = hashlib.sha256(required_pair.read_bytes()).hexdigest()
    if actual_pair_sha != expected_pair_sha:
        raise ValueError(f"FAIL_CLOSED: pair_persistence.json SHA mismatch: expected {expected_pair_sha}, got {actual_pair_sha}")

    watchlist = input_dir / phase_cfg.get("watchlist_file", "watchlist.json")
    if not watchlist.is_file():
        raise FileNotFoundError(f"FAIL_CLOSED: watchlist missing: {watchlist}")
    expected_watchlist_sha = phase_cfg.get("input_sha256", {}).get(watchlist.name)
    if expected_watchlist_sha:
        actual_watchlist_sha = hashlib.sha256(watchlist.read_bytes()).hexdigest()
        if actual_watchlist_sha != expected_watchlist_sha:
            raise ValueError(f"FAIL_CLOSED: {watchlist.name} SHA mismatch: expected {expected_watchlist_sha}, got {actual_watchlist_sha}")
    argv = [str(phase_cfg.get("binary_path", "")), "run"]
    path_args = [
        ("watchlist", watchlist), ("tax-cache", input_dir / "tax_cache.json"),
        ("pair-persistence", required_pair), ("pool-whitelist", input_dir / "pool_whitelist.json"),
        ("plan-config", input_dir / "plan_config.json"),
    ]
    argv.extend(["--mode", flags["mode"]])
    for key, path in path_args:
        argv.extend([f"--{key}", str(path)])
    for key in ("node_ws", "rpc_url", "max_head_age_ms", "head_stale_halt_ms",
                "nonce_ahead_grace_ns", "poller_stale_bound_ns", "poller_continuous_stale_halt_ns",
                "min_block_margin", "min_deadline_margin_s", "eth_usd_start", "eth_price_usd",
                "max_quote_lag_blocks", "duration_s", "shadow_owner_address"):
        argv.extend([f"--{key.replace('_', '-')}", flags[key]])
    argv.extend(["--ctl-sock", str(phase_dir / "ctl.sock"),
                 "--state-dir", str(phase_dir / "state"), "--diag-dir", str(diag_dir),
                 "--shadow-candidates-out", str(candidates_out),
                 "--quote-mode", flags["quote_mode"]])
    return argv


def audit_engine_argv(argv: list[str]) -> dict[str, Any]:
    """Machine-check the actual command tokens immediately before spawn."""
    pairs = dict(zip(argv[2::2], argv[3::2]))
    observed = {f"--{key.replace('_', '-')}": value for key, value in T018_ENGINE_SCALARS.items()}
    checks = {flag: {"expected": value, "actual": pairs.get(flag), "pass": pairs.get(flag) == value}
              for flag, value in observed.items()}
    rpc_url = pairs.get("--rpc-url", "")
    urls_safe = rpc_url == "http://127.0.0.1:18600" and "feed.mainnet.chain.robinhood.com" not in " ".join(argv)
    return {"checks": checks, "all_pass": all(row["pass"] for row in checks.values()) and urls_safe,
            "rpc_url": rpc_url, "urls_safe": urls_safe, "argv_tokens": argv}





DEFAULT_GATE_COMMIT_SHA = "b4aee9a7c34089c42c73a7db4cbadd450db57a31"
GATE_SUPERVISOR_SOURCE_SHA = "ec1e79a1f7200c0e08a30dc6507fc135a4ab0e6f497d8c79a6cf1a0e532d96ac"


def check_root_disk_usage(mount_point: str = "/") -> float:
    """获取根盘使用率百分比。读取失败 Unknown 必须抛出异常停止，绝不返回 0.0。"""
    env_mock = os.environ.get("MOCK_DISK_USAGE_PCT")
    if env_mock is not None:
        if str(env_mock).upper() in ("UNKNOWN", "FAIL", "ERROR"):
            raise RuntimeError("ROOT_DISK_USAGE_UNKNOWN: 根盘读取模拟失败 (MOCK)")
        try:
            return float(env_mock)
        except ValueError:
            raise RuntimeError(f"ROOT_DISK_USAGE_UNKNOWN: 无效的模拟磁盘值: {env_mock}")
    try:
        usage = shutil.disk_usage(mount_point)
        if usage.total <= 0:
            raise RuntimeError("ROOT_DISK_USAGE_UNKNOWN: 根盘总空间 <= 0")
        return (usage.used / usage.total) * 100.0
    except Exception as exc:
        raise RuntimeError(f"ROOT_DISK_USAGE_UNKNOWN: 根盘读取失败: {exc}")


def _check_no_nan_or_inf(data: Any, path: str = "") -> str | None:
    """递归检查任意结构中是否存在 NaN 或 Inf，发现即返回错误描述。"""
    if isinstance(data, (float, int)) and not isinstance(data, bool):
        if math.isnan(data):
            return f"FAIL_CLOSED_NAN_DETECTED: path={path}"
        if math.isinf(data):
            return f"FAIL_CLOSED_INF_DETECTED: path={path}"
    elif isinstance(data, dict):
        for k, v in data.items():
            err = _check_no_nan_or_inf(v, f"{path}.{k}" if path else str(k))
            if err:
                return err
    elif isinstance(data, list):
        for idx, item in enumerate(data):
            err = _check_no_nan_or_inf(item, f"{path}[{idx}]")
            if err:
                return err
    return None


def validate_nodeonly_health(
    payload: dict[str, Any],
    now_wall: float | None = None,
    max_staleness_s: float = 1.0,
) -> dict[str, Any]:
    """严格校验 nodeonly health.json 是否满足健康护栏，全部异常均 fail-closed。

    强制护栏：
    1. 最大记录年龄 <= 1.0s (max_staleness_s = 1.0)；
    2. 严格拒绝任何未来 timestamp (ts > wall_now 立即拒绝，容忍度严格为 0.0s)；
    3. 严格拒绝 NaN 与 Inf；
    4. 严格拒绝字段缺失或类型异常；
    5. 严格拒绝不健康 (healthy is not True, fail_closed is not False, p4_pause_detected is not False)；
    6. 严格拒绝 log_guard 失效 (log_guard.healthy is not True)；
    7. 严格拒绝 nodearrivalage > 1.0s 及负数异常；
    8. 严格拒绝官方 feed 探针 (feed_relative_lag 必须为 None，mode 必须为 NODE_ONLY_WITH_LOG_GUARD)；
    9. 绝不将裸 RPC / getBlock 冒充健康。
    """
    if not isinstance(payload, dict):
        return {
            "healthy": False,
            "fail_closed": True,
            "reason": "FAIL_CLOSED_PAYLOAD_NOT_DICT",
            "lag_s": None,
        }

    # 全局 NaN / Inf 深度扫描
    nan_inf_err = _check_no_nan_or_inf(payload)
    if nan_inf_err:
        return {
            "healthy": False,
            "fail_closed": True,
            "reason": nan_inf_err,
            "lag_s": None,
        }

    required_keys = [
        "mode", "timestamp_wall", "healthy", "fail_closed",
        "raw_metrics", "log_guard", "p4_pause_detected", "feed_relative_lag",
    ]
    for key in required_keys:
        if key not in payload:
            return {
                "healthy": False,
                "fail_closed": True,
                "reason": f"FAIL_CLOSED_MISSING_REQUIRED_FIELD: key={key!r}",
                "lag_s": None,
            }

    if payload["mode"] != "NODE_ONLY_WITH_LOG_GUARD":
        return {
            "healthy": False,
            "fail_closed": True,
            "reason": f"FAIL_CLOSED_INVALID_MODE: mode={payload['mode']!r} != 'NODE_ONLY_WITH_LOG_GUARD'",
            "lag_s": None,
        }

    if payload["feed_relative_lag"] is not None:
        return {
            "healthy": False,
            "fail_closed": True,
            "reason": f"FAIL_CLOSED_FEED_RELATIVE_LAG_NON_NULL: feed_relative_lag={payload['feed_relative_lag']!r} != None",
            "lag_s": None,
        }

    p4_detected = payload["p4_pause_detected"]
    if not isinstance(p4_detected, bool):
        return {
            "healthy": False,
            "fail_closed": True,
            "reason": "FAIL_CLOSED_INVALID_P4_PAUSE_DETECTED_TYPE",
            "lag_s": None,
        }
    if p4_detected:
        return {
            "healthy": False,
            "fail_closed": True,
            "reason": "FAIL_CLOSED_P4_PAUSE_DETECTED",
            "lag_s": None,
            "p4_pause_detected": True,
        }

    if not isinstance(payload["fail_closed"], bool) or payload["fail_closed"]:
        return {
            "healthy": False,
            "fail_closed": True,
            "reason": "FAIL_CLOSED_FLAG_TRUE",
            "lag_s": None,
        }

    if not isinstance(payload["healthy"], bool) or not payload["healthy"]:
        return {
            "healthy": False,
            "fail_closed": True,
            "reason": "FAIL_CLOSED_HEALTHY_FLAG_FALSE",
            "lag_s": None,
        }

    ts = payload["timestamp_wall"]
    if isinstance(ts, bool) or not isinstance(ts, (int, float)):
        return {
            "healthy": False,
            "fail_closed": True,
            "reason": "FAIL_CLOSED_INVALID_TIMESTAMP_TYPE",
            "lag_s": None,
        }
    if math.isnan(ts) or math.isinf(ts):
        return {
            "healthy": False,
            "fail_closed": True,
            "reason": "FAIL_CLOSED_TIMESTAMP_NAN_OR_INF",
            "lag_s": None,
        }

    wall_now = time.time() if now_wall is None else now_wall
    # 拒绝任何未来 timestamp (容忍度严格为 0.0s)
    if ts > wall_now:
        future_skew = ts - wall_now
        return {
            "healthy": False,
            "fail_closed": True,
            "reason": f"FAIL_CLOSED_FUTURE_TIMESTAMP: ts={ts:.6f} > wall_now={wall_now:.6f} (future_skew={future_skew:.6f}s > 0.0s)",
            "lag_s": None,
        }
    # 最大记录年龄 <= 1s
    if wall_now - ts > max_staleness_s:
        stale = wall_now - ts
        diff_stale = stale - max_staleness_s
        return {
            "healthy": False,
            "fail_closed": True,
            "reason": f"FAIL_CLOSED_HEALTH_RECORD_STALE: stale={stale:.6f}s > {max_staleness_s:.6f}s (diff={diff_stale:.6f}s)",
            "lag_s": None,
        }

    raw = payload["raw_metrics"]
    if not isinstance(raw, dict):
        return {
            "healthy": False,
            "fail_closed": True,
            "reason": "FAIL_CLOSED_RAW_METRICS_NOT_DICT",
            "lag_s": None,
        }
    if "node_arrival_age_s" not in raw:
        return {
            "healthy": False,
            "fail_closed": True,
            "reason": "FAIL_CLOSED_MISSING_NODE_ARRIVAL_AGE",
            "lag_s": None,
        }

    age = raw["node_arrival_age_s"]
    if age is None or isinstance(age, bool) or not isinstance(age, (int, float)):
        return {
            "healthy": False,
            "fail_closed": True,
            "reason": "FAIL_CLOSED_INVALID_NODE_ARRIVAL_AGE_TYPE",
            "lag_s": None,
        }
    if math.isnan(age) or math.isinf(age):
        return {
            "healthy": False,
            "fail_closed": True,
            "reason": "FAIL_CLOSED_NODE_ARRIVAL_AGE_NAN_OR_INF",
            "lag_s": None,
        }
    if age < 0.0:
        return {
            "healthy": False,
            "fail_closed": True,
            "reason": f"FAIL_CLOSED_NEGATIVE_ARRIVAL_AGE: age={age:.6f}s < 0.0s",
            "lag_s": float(age),
        }
    if age > 1.0:
        diff_gt = age - 1.0
        return {
            "healthy": False,
            "fail_closed": True,
            "reason": f"FAIL_CLOSED_NODE_ARRIVAL_AGE_GT_1S: age={age:.6f}s > 1.0s (diff={diff_gt:.6f}s)",
            "lag_s": float(age),
        }

    log_guard = payload["log_guard"]
    if not isinstance(log_guard, dict):
        return {
            "healthy": False,
            "fail_closed": True,
            "reason": "FAIL_CLOSED_LOG_GUARD_NOT_DICT",
            "lag_s": None,
        }
    if log_guard.get("healthy") is not True:
        return {
            "healthy": False,
            "fail_closed": True,
            "reason": "FAIL_CLOSED_LOG_GUARD_UNHEALTHY",
            "lag_s": float(age),
        }

    return {
        "healthy": True,
        "fail_closed": False,
        "reason": f"NODEONLY_HEALTHY: age={float(age):.6f}s <= 1.0s, stale={wall_now - ts:.6f}s <= {max_staleness_s:.6f}s",
        "lag_s": float(age),
        "timestamp_wall": float(ts),
        "p4_pause_detected": False,
        "raw_metrics": raw,
        "payload": payload,
    }


def check_gate_health(
    rpc_url: str = "http://127.0.0.1:18600",
    health_file: pathlib.Path | str | None = None,
    now_wall: float | None = None,
    timeout_s: float = 2.0,
) -> dict[str, Any]:
    """检查 nodeonly health 状态。禁止把裸 getBlock 检查叫健康。"""
    parsed = urllib.parse.urlparse(rpc_url)
    if parsed.port == 8547:
        raise RuntimeError("BARE_PORT_8547_REFUSED: 严禁裸连生产 8547 端口，必须使用 18600 只读研究网关")

    # 若提供了可注入的健康路径，读取并严格校验 schema
    if health_file is not None:
        hf = pathlib.Path(health_file)
        if not hf.is_file():
            return {
                "healthy": False,
                "fail_closed": True,
                "reason": f"FAIL_CLOSED_HEALTH_FILE_NOT_FOUND: file={hf}",
                "lag_s": None,
            }
        try:
            content = hf.read_text(encoding="utf-8")
            payload = json.loads(content)
        except Exception as exc:
            return {
                "healthy": False,
                "fail_closed": True,
                "reason": f"FAIL_CLOSED_HEALTH_FILE_PARSE_ERROR: err={type(exc).__name__}",
                "lag_s": None,
            }
        return validate_nodeonly_health(payload, now_wall=now_wall)

    # 严禁将裸 getBlock 调用当做健康依据
    return {
        "healthy": False,
        "fail_closed": True,
        "reason": "FAIL_CLOSED_NO_NODEONLY_HEALTH_GATE: 严禁将裸getBlock调用当做健康依赖，必须注入nodeonly health schema",
        "lag_s": None,
    }


def check_or_reuse_gate(
    rpc_url: str = "http://127.0.0.1:18600",
    health_file: pathlib.Path | str | None = None,
    timeout_s: float = 1.0,
) -> dict[str, Any]:
    """检查 18600 RPC Gate 状态，遵守节点单 Gate 与无冲突复用规则。

    纪律：
    1. 若 18600 端口已被监听（如由 T009 启动）：
       - 本包严禁启动第二 Gate！
       - 严禁干扰、终止或触碰其 Owner 进程！
       - 校验其健康状况：若通过 nodeonly 护栏，则显式复用已验 fresh gate；
       - 若未就绪，则支持排队等待其就绪。
    2. 若 18600 端口空闲，方可按规范独立启动绑定的父最终接受 SHA Gate。
    """
    parsed = urllib.parse.urlparse(rpc_url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 18600
    if port == 8547:
        raise RuntimeError("BARE_PORT_8547_REFUSED: 严禁裸连生产 8547 端口，必须使用 18600 只读研究网关")

    # 探测端口是否已在运行
    port_open = False
    try:
        with socket.create_connection((host, port), timeout=timeout_s):
            port_open = True
    except Exception:
        port_open = False

    if port_open:
        # 已有 Gate 在运行，必须遵守“不启第二gate、不干扰其owner”原则
        gate_info = check_gate_health(rpc_url=rpc_url, health_file=health_file)
        if gate_info.get("healthy"):
            return {
                "action": "REUSE_FRESH_GATE",
                "gate_occupied": True,
                "fresh_and_healthy": True,
                "rpc_url": rpc_url,
                "owner_interfered": False,
                "reason": f"EXPLICIT_REUSE: 18600 已由现有 Owner 监听并验证为 fresh & healthy (lag={gate_info.get('lag_s')})",
                "gate_info": gate_info,
            }
        else:
            return {
                "action": "QUEUE_WAIT",
                "gate_occupied": True,
                "fresh_and_healthy": False,
                "rpc_url": rpc_url,
                "owner_interfered": False,
                "reason": f"GATE_OCCUPIED_UNHEALTHY: 18600 已被占用但未达到健康就绪状态 ({gate_info.get('reason')})，排队等待而不启动冲突 Gate",
                "gate_info": gate_info,
            }

    return {
        "action": "STANDALONE_GATE_ALLOWED",
        "gate_occupied": False,
        "fresh_and_healthy": False,
        "rpc_url": rpc_url,
        "owner_interfered": False,
        "reason": "PORT_18600_FREE: 端口未被占用，支持按绑定 Gate SHA 独立启动",
        "gate_info": None,
    }


def enforce_guardrails(
    rpc_url: str = "http://127.0.0.1:18600",
    health_file: pathlib.Path | str | None = None,
    max_disk_pct: float = 85.0,
    check_p4: bool = True,
    check_pause: bool = True,
    check_disk: bool = True,
    check_gate: bool = True,
    now_wall: float | None = None,
) -> dict[str, Any]:
    """执行全部护栏检查。任何违反立即抛出 RuntimeError。"""
    if check_p4 and P4_WINDOW_PATH.exists():
        raise RuntimeError("P4_WINDOW_PRESENT: 全局 P4 信号激活，只读拦截")

    if check_pause and RPC_PAUSE_PATH.exists():
        raise RuntimeError("RPC_PAUSE_PRESENT")

    disk_pct = None
    if check_disk:
        disk_pct = check_root_disk_usage("/")
        if disk_pct > max_disk_pct:
            diff_gt = disk_pct - max_disk_pct
            raise RuntimeError(f"ROOT_DISK_USAGE_GT_85: {disk_pct:.2f}% > {max_disk_pct:.2f}% (diff={diff_gt:.2f}%)")

    gate_info = None
    if check_gate:
        gate_info = check_gate_health(rpc_url=rpc_url, health_file=health_file, now_wall=now_wall)
        if not gate_info.get("healthy"):
            reason = gate_info.get("reason", "UNKNOWN_UNHEALTHY")
            lag = gate_info.get("lag_s")
            raise RuntimeError(f"GATE_UNHEALTHY: {reason} (lag={lag})")
        if gate_info.get("p4_pause_detected"):
            raise RuntimeError("P4_WINDOW_PRESENT: 网关报告 p4_pause_detected")

    return {
        "p4_window": False,
        "rpc_pause": False,
        "disk_usage_pct": disk_pct,
        "gate": gate_info,
    }


def check_no_competing_engines(exclude_pids: set[int] | None = None) -> None:
    """检查系统是否已存在正在运行的 rh-engine 进程（确保节点唯一 engine）。"""
    exclude = exclude_pids or set()
    proc_dir = pathlib.Path("/proc")
    if not proc_dir.is_dir():
        return  # 非 Linux 环境跳过

    for pid_dir in proc_dir.iterdir():
        if not pid_dir.name.isdigit():
            continue
        try:
            pid = int(pid_dir.name)
            if pid in exclude:
                continue
            cmdline_file = pid_dir / "cmdline"
            if cmdline_file.exists():
                cmdline = cmdline_file.read_bytes().decode("utf-8", errors="replace")
                if "rh-engine" in cmdline or "rh_engine" in cmdline:
                    raise RuntimeError(f"COMPETING_ENGINE_PROCESS_DETECTED: PID {pid} is already running rh-engine")
        except (OSError, ValueError):
            continue


def validate_single_phase_completion(
    children: dict[str, subprocess.Popen[Any]],
    ready_time: float,
    last_alive_time: float,
    ended_time: float,
    required_valid_s: float = 3600.0,
    accumulated_valid_s: float | None = None,
) -> dict[str, Any]:
    """严格审计单组运行完成度与有效时长。禁止用形容词替代计算。"""
    returncodes = {label: proc.poll() for label, proc in children.items()}
    still_running = [label for label, rc in returncodes.items() if rc is None]
    if still_running:
        raise RuntimeError(f"CHILDREN_STILL_RUNNING_{','.join(sorted(still_running))}")

    for label, rc in returncodes.items():
        if rc != 0:
            raise RuntimeError(f"{label}_NONZERO_EXIT_{rc}")

    valid_seconds = accumulated_valid_s if accumulated_valid_s is not None else (last_alive_time - ready_time)
    if valid_seconds < required_valid_s:
        diff_s = required_valid_s - valid_seconds
        raise RuntimeError(f"VALID_SHADOW_TIME_LT_3600S: actual={valid_seconds:.2f}s < required={required_valid_s:.2f}s (diff={diff_s:.2f}s)")

    return {
        "valid": True,
        "valid_seconds": valid_seconds,
        "returncodes": returncodes,
    }


def _selftest_child(code: int, delay_s: float) -> subprocess.Popen[Any]:
    return subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import time,sys; time.sleep(float(sys.argv[1])); sys.exit(int(sys.argv[2]))",
            str(delay_s),
            str(code),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def self_test() -> None:
    """运行离线自检：全面验证退出码检测、3600s边界检测、护栏检测、裸 8547 拦截等。"""
    checks = []

    # 1. 验证 last-child 退出码非 0 拒绝
    p_eng = _selftest_child(0, 0.02)
    p_sim = _selftest_child(2, 0.05)
    children_nonzero = {"engine": p_eng, "fillsim": p_sim}
    p_eng.wait()
    p_sim.wait()
    try:
        validate_single_phase_completion(children_nonzero, 0.0, 3601.0, 3602.0, 3600.0)
        raise AssertionError("fillsim exit 2 未被拒绝！")
    except RuntimeError as exc:
        assert str(exc) == "fillsim_NONZERO_EXIT_2", str(exc)
        checks.append({"check": "last_child_exit_2_rejected", "result": "PASS", "reason": str(exc)})

    # 2. 验证有效时间 3599s 拒绝
    p_eng = _selftest_child(0, 0.01)
    p_sim = _selftest_child(0, 0.02)
    children_short = {"engine": p_eng, "fillsim": p_sim}
    p_eng.wait()
    p_sim.wait()
    try:
        validate_single_phase_completion(children_short, 0.0, 3599.0, 3601.0, 3600.0)
        raise AssertionError("3599s 有效时间未被拒绝！")
    except RuntimeError as exc:
        assert "VALID_SHADOW_TIME_LT_3600S" in str(exc), str(exc)
        checks.append({"check": "valid_time_3599s_rejected", "result": "PASS", "reason": str(exc)})

    # 3. 验证有效时间 3600s 接受
    p_eng = _selftest_child(0, 0.01)
    p_sim = _selftest_child(0, 0.02)
    children_exact = {"engine": p_eng, "fillsim": p_sim}
    p_eng.wait()
    p_sim.wait()
    res_exact = validate_single_phase_completion(children_exact, 0.0, 3600.0, 3601.0, 3600.0)
    assert res_exact["valid"] is True
    checks.append({"check": "valid_time_3600s_accepted", "result": "PASS", "valid_seconds": res_exact["valid_seconds"]})

    # 4. 验证 P4_WINDOW 存在时拦截
    fake_p4 = pathlib.Path("/tmp/test_t007_fake_p4_window")
    fake_p4.write_text("ACTIVE\n", encoding="utf-8")
    orig_p4 = globals()["P4_WINDOW_PATH"]
    globals()["P4_WINDOW_PATH"] = fake_p4
    try:
        enforce_guardrails(check_pause=False, check_disk=False, check_gate=False)
        raise AssertionError("P4_WINDOW 未被拦截！")
    except RuntimeError as exc:
        assert str(exc) == "P4_WINDOW_PRESENT", str(exc)
        checks.append({"check": "p4_window_guard", "result": "PASS", "reason": str(exc)})
    finally:
        globals()["P4_WINDOW_PATH"] = orig_p4

    # 5. 验证 root > 85% 拦截
    try:
        enforce_guardrails(max_disk_pct=0.0001, check_p4=False, check_pause=False, check_gate=False)
        raise AssertionError("root > 85% 磁盘满未被拦截！")
    except RuntimeError as exc:
        assert "ROOT_DISK_USAGE_GT_85" in str(exc), str(exc)
        checks.append({"check": "root_disk_guard", "result": "PASS", "reason": str(exc)})

    # 6. 验证裸 8547 端口拦截
    try:
        check_gate_health("http://127.0.0.1:8547")
        raise AssertionError("裸 8547 端口未被拦截！")
    except RuntimeError as exc:
        assert "BARE_PORT_8547_REFUSED" in str(exc), str(exc)
        checks.append({"check": "bare_8547_guard", "result": "PASS", "reason": str(exc)})

    print(json.dumps({"self_test": "PASS", "checks": checks}, indent=2, ensure_ascii=False))


class T007SequentialSupervisor:
    """串行监督器运行主体，协调 Phase A 与 Phase B 顺序执行。"""

    def __init__(
        self,
        config_path: pathlib.Path,
        work_dir: pathlib.Path,
        fillsim_script: pathlib.Path | None = None,
        health_file: pathlib.Path | None = None,
        identity_reader: BaseProcessIdentityReader | None = None,
    ):
        self.config_path = config_path
        self.cfg = json.loads(config_path.read_text(encoding="utf-8"))
        self.work_dir = work_dir
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.state_file = self.work_dir / "supervisor_state.json"
        self.events_log = self.work_dir / "supervisor_events.jsonl"
        self.identity_file = self.work_dir / "own_identity.json"
        self.current_phase_name = ""
        self.children: dict[str, subprocess.Popen[Any]] = {}
        self.logs: list[Any] = []
        self.fillsim_script = fillsim_script or (pathlib.Path(__file__).resolve().parent / "t007_shadow_expansion_fillsim.py")
        self.health_file = health_file or (pathlib.Path(self.cfg["health_file"]) if "health_file" in self.cfg else None)

        if identity_reader is not None:
            if not getattr(identity_reader, "is_test_reader", False):
                raise ValueError("INVALID_READER: Injected reader must be explicitly declared as test reader")
            self.identity_reader = identity_reader
        else:
            if sys.platform.startswith("linux"):
                self.identity_reader = LinuxProcIdentityReader()
            else:
                # 非 Linux 平台 (Mac 本机测试环境) 走专用的 Mac 测试 reader，严禁生产绕门
                self.identity_reader = MacTestProcessIdentityReader()
        self._init_supervisor_identity()

    def _init_supervisor_identity(self) -> None:
        """初始化落盘 supervisor 自身精确身份，防 PID 复用。"""
        sup_id = self.identity_reader.capture_identity(
            pid=os.getpid(),
            role="supervisor",
            expected_argv=list(sys.argv),
            cwd=str(self.work_dir),
        )
        boot_id = self.identity_reader.read_boot_id()
        payload = {
            "version": "1.0",
            "work_dir": str(self.work_dir.resolve()),
            "boot_id": boot_id,
            "supervisor": sup_id,
            "children": {},
            "created_at_wall": time.time(),
        }
        self.identity_file.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        # 兼容旧 supervisor.pid 文件
        (self.work_dir / "supervisor.pid").write_text(f"{os.getpid()}\n", encoding="utf-8")

    def _update_child_identities(self, child_identities: dict[str, dict[str, Any]]) -> None:
        """增量记录衍生子进程精确身份至 own_identity.json。"""
        try:
            if self.identity_file.is_file():
                data = json.loads(self.identity_file.read_text(encoding="utf-8"))
            else:
                data = {
                    "version": "1.0",
                    "work_dir": str(self.work_dir.resolve()),
                    "boot_id": self.identity_reader.read_boot_id(),
                    "supervisor": {"pid": os.getpid(), "role": "supervisor"},
                    "children": {},
                }
            data.setdefault("children", {}).update(child_identities)
            data["updated_at_wall"] = time.time()
            self.identity_file.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        except Exception as exc:
            print(f"WARN: Failed to update child identities to {self.identity_file}: {exc}", file=sys.stderr)

    def emit_event(self, record: dict[str, Any]) -> None:
        payload = {"wall": time.time(), "phase": self.current_phase_name, **record}
        with self.events_log.open("a", encoding="utf-8") as f:
            f.write(json.dumps(payload, ensure_ascii=False) + "\n")
        print(json.dumps(payload, ensure_ascii=False), flush=True)

    def write_state(self, state: dict[str, Any]) -> None:
        self.state_file.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    def stop_current_children(self, stop_marker: pathlib.Path | None = None) -> None:
        if stop_marker is not None and not stop_marker.exists():
            stop_marker.write_text("STOP\n", encoding="utf-8")
        for label, proc in self.children.items():
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
        deadline = time.monotonic() + 20.0
        for label, proc in self.children.items():
            if proc.poll() is None:
                try:
                    proc.wait(timeout=max(0.1, deadline - time.monotonic()))
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    proc.wait(timeout=5.0)
        for log in self.logs:
            try:
                log.close()
            except Exception:
                pass
        self.logs.clear()
        self.children.clear()

    def verify_inputs_and_binary(self, phase_cfg: dict[str, Any], is_mock_test: bool = False) -> None:
        """Fail-Closed 校验二进制与输入文件 SHA256。"""
        # 1. 校验输入文件
        input_dir = pathlib.Path(phase_cfg.get("input_dir", self.cfg.get("input_dir", "")))
        input_shas = phase_cfg.get("input_sha256", self.cfg.get("input_sha256", KNOWN_INPUT_SHAS))
        for filename, expected_sha in input_shas.items():
            file_p = input_dir / filename
            if not file_p.exists():
                raise FileNotFoundError(f"FAIL_CLOSED: 关键输入文件不存在: {file_p}")
            actual_sha = hashlib.sha256(file_p.read_bytes()).hexdigest()
            if actual_sha != expected_sha:
                raise ValueError(f"FAIL_CLOSED: 输入文件哈希不匹配: {filename} (expected {expected_sha}, got {actual_sha})")

        # 2. 校验引擎二进制 (若非 mock 测试)
        if not is_mock_test:
            binary_p = pathlib.Path(phase_cfg.get("binary_path", self.cfg.get("binary_path", "")))
            expected_bin_sha = phase_cfg.get("binary_sha256", self.cfg.get("binary_sha256", KNOWN_BINARY_SHA256))
            if not binary_p.exists():
                raise FileNotFoundError(f"FAIL_CLOSED: 引擎二进制不存在: {binary_p}")
            actual_bin_sha = hashlib.sha256(binary_p.read_bytes()).hexdigest()
            if actual_bin_sha != expected_bin_sha:
                raise ValueError(f"FAIL_CLOSED: 引擎二进制哈希不匹配: (expected {expected_bin_sha}, got {actual_bin_sha})")

    def run_single_phase(
        self,
        phase_name: str,
        phase_cfg: dict[str, Any],
        is_mock_test: bool = False,
        health_file: pathlib.Path | None = None,
    ) -> dict[str, Any]:
        """运行单组影子（同一时刻最多 1 个 engine，采集计时从健康 readiness + 真实 ingest 起算）。"""
        self.current_phase_name = phase_name
        phase_dir = self.work_dir / phase_name
        phase_dir.mkdir(parents=True, exist_ok=True)
        stop_marker = phase_dir / "PHASE_STOP"

        self.emit_event({"record": "phase_start", "phase": phase_name, "config": phase_cfg})
        started_mono = time.monotonic()
        ingest_ready_mono: float | None = None
        accumulated_valid_s: float = 0.0
        last_sample_mono = started_mono
        last_alive_time: float | None = None
        ended_time: float | None = None
        next_health = time.monotonic() + 15.0
        next_progress = time.monotonic() + 30.0
        current_gap_start: float | None = None
        health_loss_gaps: list[dict[str, Any]] = []

        required_valid_s = float(phase_cfg.get("required_valid_seconds", 3600.0))
        max_wall_s = float(phase_cfg.get("max_wall_seconds", 4800.0))
        rpc_url = phase_cfg.get("rpc_url", "http://127.0.0.1:18600")
        health_file_to_use = health_file or self.health_file or (pathlib.Path(phase_cfg["health_file"]) if "health_file" in phase_cfg else None)

        # 严格护栏校验 1: stop_on_gap 强制为 True，任何 False 配置硬拒 (Fail-closed，绝不能累加断段认证连续3600)
        if phase_cfg.get("stop_on_gap") is False or self.cfg.get("stop_on_gap") is False:
            raise ValueError("FAIL_CLOSED_STOP_ON_GAP_MUST_BE_TRUE: stop_on_gap cannot be configured to False; pseudo-continuous stitching is strictly forbidden.")
        stop_on_gap = True

        # 严格护栏校验 2: 采样步长 <= 0.5s，超限硬拒
        configured_step = float(phase_cfg.get("sample_interval_s", 0.2))
        if configured_step > 0.5:
            raise ValueError(f"FAIL_CLOSED_SAMPLE_INTERVAL_EXCEEDS_0_5S: configured sample_interval_s={configured_step:.3f}s > 0.5s")
        sample_step_s = configured_step

        # 严格护栏校验 3: 所有 mock env/config 生产运行严格拒绝
        if not is_mock_test:
            if "mock_engine_cmd" in phase_cfg or "synthetic" in phase_cfg:
                raise ValueError("FAIL_CLOSED_MOCK_CONFIG_FORBIDDEN_IN_PRODUCTION: mock parameters detected in non-mock production mode")
            if "MOCK_DISK_USAGE_PCT" in os.environ or "MOCK_P4_WINDOW" in os.environ:
                raise ValueError("FAIL_CLOSED_MOCK_ENV_FORBIDDEN_IN_PRODUCTION: mock environment variables detected in production run")

        # 校验哈希 (Fail-Closed)
        self.verify_inputs_and_binary(phase_cfg, is_mock_test=is_mock_test)

        # 确保无竞争 engine 进程
        check_no_competing_engines()

        # 准备路径
        diag_dir = phase_dir / "diag"
        diag_dir.mkdir(parents=True, exist_ok=True)
        candidates_out = diag_dir / "shadow_candidates.jsonl"
        fillsim_out = phase_dir / "fillsim.jsonl"
        metrics_out = diag_dir / "metrics.json"
        engine_log = phase_dir / "engine.log"
        fillsim_log = phase_dir / "fillsim.log"

        input_dir = pathlib.Path(phase_cfg.get("input_dir", self.cfg.get("input_dir", "")))
        watchlist_file = phase_cfg.get("watchlist_file", "watchlist.json")
        watchlist_p = input_dir / watchlist_file

        # 构造 fillsim 命令 (显式 18600，对齐脚本名)
        sim_cmd = [
            "nice", "-n", "19", sys.executable, str(self.fillsim_script),
            "--candidate", f"{phase_name}={candidates_out}",
            "--metrics", f"{phase_name}={metrics_out}",
            "--observer-log", f"{phase_name}={engine_log}",
            "--output", str(fillsim_out),
            "--http-url", rpc_url,
            "--duration-s", str(int(required_valid_s) + 600),
            "--stop-file", str(stop_marker),
        ]
        if is_mock_test:
            sim_cmd.append("--synthetic")
        if "complement_pools" in phase_cfg:
            sim_cmd.extend(["--complement-pools", str(phase_cfg["complement_pools"])])

        # 构造 engine 命令
        binary_p = phase_cfg.get("binary_path", self.cfg.get("binary_path", ""))
        engine_cmd = ["nice", "-n", "19", *build_engine_argv(
            phase_cfg, input_dir, phase_dir, diag_dir, candidates_out)]
        engine_audit = audit_engine_argv(engine_cmd[3:])
        if not engine_audit["all_pass"]:
            raise RuntimeError(f"FAIL_CLOSED: actual engine argv audit failed: {engine_audit['checks']}")
        self.emit_event({"record": "engine_argv_audit", "phase": phase_name,
                         "source": "T018 node_dual_shadow_supervisor_next.py frozen common args",
                         **engine_audit})

        if is_mock_test and phase_cfg.get("mock_engine_cmd"):
            engine_cmd = phase_cfg["mock_engine_cmd"]

        try:
            # 预飞护栏检查 (必须通过 nodeonly health 检查)
            initial_guard = enforce_guardrails(
                rpc_url=rpc_url,
                health_file=health_file_to_use,
                check_gate=not is_mock_test or health_file_to_use is not None,
                check_disk=not is_mock_test,
            )
            last_guard_passed = True
            self.emit_event({"record": "preflight_guard_pass", "guard": initial_guard})

            # 先启动 fillsim
            f_sim = fillsim_log.open("a", encoding="utf-8")
            self.logs.append(f_sim)
            p_sim = subprocess.Popen(sim_cmd, stdout=f_sim, stderr=subprocess.STDOUT, start_new_session=True)
            self.children["fillsim"] = p_sim

            # 再启动 engine (唯一定义的单 engine)
            f_eng = engine_log.open("a", encoding="utf-8")
            self.logs.append(f_eng)
            p_eng = subprocess.Popen(engine_cmd, stdout=f_eng, stderr=subprocess.STDOUT, start_new_session=True)
            self.children["engine"] = p_eng

            # 捕获子进程精确身份并增量写入 own_identity.json
            sim_id = self.identity_reader.capture_identity(
                pid=p_sim.pid,
                role="fillsim",
                expected_argv=sim_cmd,
                cwd=str(self.work_dir),
            )
            eng_id = self.identity_reader.capture_identity(
                pid=p_eng.pid,
                role="engine",
                expected_argv=engine_cmd,
                cwd=str(self.work_dir),
            )
            self._update_child_identities({"fillsim": sim_id, "engine": eng_id})
            self.emit_event({
                "record": "spawned",
                "pids": {"fillsim": p_sim.pid, "engine": p_eng.pid},
                "identities": {"fillsim": sim_id, "engine": eng_id},
            })

            # 采样步长与 stop_on_gap 已在循环前通过严格护栏校验 (sample_step_s <= 0.5s, stop_on_gap=True)

            while True:
                time.sleep(sample_step_s)
                now_mono = time.monotonic()
                tick_delta = now_mono - last_sample_mono

                # 硬截止检查
                if now_mono - started_mono > max_wall_s:
                    diff_dl = required_valid_s - accumulated_valid_s
                    self.stop_current_children(stop_marker)
                    raise RuntimeError(f"HARD_DEADLINE_EXCEEDED_{max_wall_s}S: accumulated={accumulated_valid_s:.2f}s < required={required_valid_s:.2f}s (diff={diff_dl:.2f}s)")

                # 全局 P4 信号检查 (只读，检测到全停且不恢复)
                if P4_WINDOW_PATH.exists():
                    self.emit_event({"record": "p4_window_detected", "time": now_mono})
                    self.stop_current_children(stop_marker)
                    raise RuntimeError("P4_WINDOW_PRESENT: 全局 P4 信号激活，立即全停且不恢复")

                # 每次 <= 0.5s 查完整 health、P4、磁盘护栏
                current_guard_passed = False
                guard_err: str | None = None
                if not is_mock_test or health_file_to_use is not None:
                    try:
                        guard_res = enforce_guardrails(
                            rpc_url=rpc_url,
                            health_file=health_file_to_use,
                            check_p4=True,
                            check_disk=not is_mock_test,
                            check_gate=True,
                        )
                        current_guard_passed = True
                    except RuntimeError as exc:
                        current_guard_passed = False
                        guard_err = str(exc)
                        # 严重护栏违规（P4出现、根盘>85、根盘读取未知）：立即停止 own 并记录 gap 并退出！
                        if any(term in guard_err for term in ["P4_WINDOW", "BARE_PORT", "ROOT_DISK"]):
                            self.emit_event({"record": "fatal_guardrail_violation", "reason": guard_err, "time": now_mono})
                            if current_gap_start is None:
                                current_gap_start = last_sample_mono
                            gap_dur = now_mono - current_gap_start
                            health_loss_gaps.append({
                                "gap_start_mono": current_gap_start,
                                "gap_end_mono": now_mono,
                                "gap_duration_s": gap_dur,
                                "reason": guard_err,
                            })
                            self.stop_current_children(stop_marker)
                            raise
                else:
                    current_guard_passed = True

                # 观察 engine 就绪与真实 ingest (双重 readiness)
                if ingest_ready_mono is None:
                    if engine_log.exists():
                        log_text = engine_log.read_text(encoding="utf-8", errors="replace")
                        if "[block-final] startup_ready" in log_text or "node_ingest" in log_text:
                            ingest_ready_mono = now_mono
                            self.emit_event({"record": "engine_ingest_ready", "ready_elapsed_s": now_mono - started_mono})
                    if candidates_out.exists() and candidates_out.stat().st_size > 0:
                        if ingest_ready_mono is None:
                            ingest_ready_mono = now_mono
                            self.emit_event({"record": "engine_candidates_ingest_ready", "ready_elapsed_s": now_mono - started_mono})

                # 两端检查有效时间计算：仅两端检查均通过的实际间隔计有效！
                if ingest_ready_mono is not None:
                    if last_guard_passed and current_guard_passed:
                        accumulated_valid_s += tick_delta
                        if current_gap_start is not None:
                            gap_dur = now_mono - current_gap_start
                            health_loss_gaps.append({
                                "gap_start_mono": current_gap_start,
                                "gap_end_mono": now_mono,
                                "gap_duration_s": gap_dur,
                                "reason": "HEALTH_RESTORED",
                            })
                            self.emit_event({"record": "health_restored", "gap_duration_s": gap_dur})
                            current_gap_start = None
                    else:
                        # 至少一端检查未通过：不拼接伪连续，本间隔不计入有效时间！
                        if current_gap_start is None:
                            current_gap_start = last_sample_mono
                            self.emit_event({"record": "health_loss_gap_start", "reason": guard_err, "time": now_mono})
                        # 异常 stop 并记录 gap，不拼接伪连续 >=3600
                        if stop_on_gap and guard_err is not None:
                            gap_dur = now_mono - current_gap_start
                            health_loss_gaps.append({
                                "gap_start_mono": current_gap_start,
                                "gap_end_mono": now_mono,
                                "gap_duration_s": gap_dur,
                                "reason": f"STOP_ON_GAP: {guard_err}",
                            })
                            self.stop_current_children(stop_marker)
                            raise RuntimeError(f"GUARD_GAP_DETECTED_STOP: {guard_err} (gap_duration={gap_dur:.3f}s)")

                # 轮询子进程
                all_exited = True
                for label, proc in self.children.items():
                    rc = proc.poll()
                    if rc is None:
                        all_exited = False
                        last_alive_time = now_mono
                    else:
                        if rc != 0:
                            self.stop_current_children(stop_marker)
                            raise RuntimeError(f"{label}_NONZERO_EXIT_{rc}")

                # 若有效时长达标，通知收尾并终止子进程
                if ingest_ready_mono is not None and accumulated_valid_s >= required_valid_s:
                    if not stop_marker.exists():
                        stop_marker.write_text("STOP\n", encoding="utf-8")
                        self.emit_event({"record": "target_duration_reached", "accumulated_valid_s": accumulated_valid_s})
                    if ended_time is None:
                        ended_time = now_mono
                    if last_alive_time is None:
                        last_alive_time = now_mono
                    self.stop_current_children(stop_marker)
                    break

                if now_mono >= next_progress:
                    self.emit_event({
                        "record": "progress",
                        "valid_s": accumulated_valid_s,
                        "ingest_ready": ingest_ready_mono is not None,
                        "health_loss_gaps_count": len(health_loss_gaps),
                        "children": {l: p.poll() for l, p in self.children.items()},
                    })
                    next_progress = now_mono + 30.0

                if all_exited:
                    break

                last_guard_passed = current_guard_passed
                last_sample_mono = now_mono

            if ingest_ready_mono is None:
                raise RuntimeError("ENGINE_NEVER_REACHED_READY")
            if last_alive_time is None or ended_time is None:
                raise RuntimeError("PHASE_EXIT_EVENT_MISSING")

            completion = validate_single_phase_completion(
                self.children,
                ingest_ready_mono,
                last_alive_time,
                ended_time,
                required_valid_s=required_valid_s,
                accumulated_valid_s=accumulated_valid_s,
            )
            return {
                "phase": phase_name,
                "status": "COMPLETE",
                "valid": True,
                "valid_seconds": completion["valid_seconds"],
                "health_loss_gaps": health_loss_gaps,
                "returncodes": completion["returncodes"],
            }
        finally:
            self.stop_current_children(stop_marker)

    def run_all_phases_sequential(
        self,
        is_mock_test: bool = False,
        health_file: pathlib.Path | None = None,
    ) -> dict[str, Any]:
        """按序运行 Phase A 与 Phase B，保证同时最多 1 个 engine。"""
        total_start = time.monotonic()
        results: dict[str, Any] = {}
        phases = self.cfg.get("phases", ["phase_a", "phase_b"])

        try:
            for phase_name in phases:
                now_mono = time.monotonic()
                if now_mono - total_start > 10800.0:
                    raise RuntimeError("EXPERIMENT_TOTAL_HARD_DEADLINE_10800S_EXCEEDED")

                phase_cfg = self.cfg["phase_configs"][phase_name]
                phase_res = self.run_single_phase(
                    phase_name,
                    phase_cfg,
                    is_mock_test=is_mock_test,
                    health_file=health_file,
                )
                results[phase_name] = phase_res

                # 阶段间歇确保清理完成
                time.sleep(2.0)
                check_no_competing_engines()

            total_elapsed = time.monotonic() - total_start
            final_summary = {
                "status": "ALL_COMPLETE",
                "total_elapsed_s": total_elapsed,
                "phases": results,
            }
            self.write_state(final_summary)
            return final_summary
        except Exception as exc:
            final_summary = {
                "status": "FAILED",
                "reason": f"{type(exc).__name__}: {exc}",
                "total_elapsed_s": time.monotonic() - total_start,
                "phases": results,
            }
            self.write_state(final_summary)
            raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=pathlib.Path, help="实验配置 JSON 路径")
    parser.add_argument("--work-dir", type=pathlib.Path, default=pathlib.Path("/data/census_work/t007_run"), help="工作目录")
    parser.add_argument("--fillsim-script", type=pathlib.Path, default=None, help="fillsim 采集器脚本路径")
    parser.add_argument("--health-file", type=pathlib.Path, default=None, help="注入的 nodeonly health.json 路径")
    parser.add_argument("--self-test", action="store_true", help="运行离线自检")
    args = parser.parse_args(argv)

    if args.self_test:
        self_test()
        return 0

    if not args.config:
        parser.error("缺少 --config 参数 (或使用 --self-test)")

    supervisor = T007SequentialSupervisor(
        config_path=args.config,
        work_dir=args.work_dir,
        fillsim_script=args.fillsim_script,
        health_file=args.health_file,
    )
    try:
        supervisor.run_all_phases_sequential(health_file=args.health_file)
        return 0
    except Exception as exc:
        print(f"SUPERVISOR_FAILED: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
