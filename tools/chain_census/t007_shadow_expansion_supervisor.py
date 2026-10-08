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
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from typing import Any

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


def check_root_disk_usage(mount_point: str = "/") -> float:
    env_mock = os.environ.get("MOCK_DISK_USAGE_PCT")
    if env_mock is not None:
        try:
            return float(env_mock)
        except ValueError:
            pass
    try:
        usage = shutil.disk_usage(mount_point)
        return (usage.used / usage.total) * 100.0
    except Exception:
        return 0.0


def check_gate_health(rpc_url: str = "http://127.0.0.1:18600", timeout_s: float = 2.0) -> dict[str, Any]:
    """检查 18600 研究网关健康度与最新区块延迟。"""
    parsed = urllib.parse.urlparse(rpc_url)
    if parsed.port == 8547:
        raise RuntimeError("BARE_PORT_8547_REFUSED: 严禁裸连生产 8547 端口，必须使用 18600 只读研究网关")

    req_body = json.dumps({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "eth_getBlockByNumber",
        "params": ["latest", False],
    }).encode("utf-8")
    req = urllib.request.Request(
        rpc_url,
        data=req_body,
        headers={"Content-Type": "application/json"},
    )
    wall_start = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            data = json.load(resp)
        result = data.get("result")
        if not result or "timestamp" not in result or "number" not in result:
            return {"healthy": False, "reason": "UNKNOWN_BLOCK_PAYLOAD", "lag_s": None}
        block_time = int(result["timestamp"], 16)
        lag_s = wall_start - block_time
        head_num = int(result["number"], 16)
        is_fresh = (-1.0 <= lag_s <= 1.0)
        return {
            "healthy": is_fresh,
            "head_number": head_num,
            "lag_s": lag_s,
            "reason": "HEALTHY" if is_fresh else ("LAG_GT_1S" if lag_s > 1.0 else "FUTURE_TIMESTAMP"),
        }
    except Exception as exc:
        return {"healthy": False, "reason": f"UNKNOWN_GATE_HEALTH_{type(exc).__name__}", "lag_s": None}


def enforce_guardrails(
    rpc_url: str = "http://127.0.0.1:18600",
    max_disk_pct: float = 85.0,
    check_p4: bool = True,
    check_pause: bool = True,
    check_disk: bool = True,
    check_gate: bool = True,
) -> dict[str, Any]:
    """执行全部护栏检查。任何违反立即抛出 RuntimeError。"""
    if check_p4 and P4_WINDOW_PATH.exists():
        raise RuntimeError("P4_WINDOW_PRESENT")

    if check_pause and RPC_PAUSE_PATH.exists():
        raise RuntimeError("RPC_PAUSE_PRESENT")

    if check_disk:
        disk_pct = check_root_disk_usage("/")
        if disk_pct > max_disk_pct:
            raise RuntimeError(f"ROOT_DISK_USAGE_GT_85: {disk_pct:.2f}%")
    else:
        disk_pct = None

    gate_info = None
    if check_gate:
        gate_info = check_gate_health(rpc_url=rpc_url)
        if not gate_info["healthy"]:
            raise RuntimeError(f"GATE_UNHEALTHY: {gate_info['reason']} (lag={gate_info.get('lag_s')})")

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
) -> dict[str, Any]:
    """严格审计单组运行完成度与有效时长。"""
    returncodes = {label: proc.poll() for label, proc in children.items()}
    still_running = [label for label, rc in returncodes.items() if rc is None]
    if still_running:
        raise RuntimeError(f"CHILDREN_STILL_RUNNING_{','.join(sorted(still_running))}")

    for label, rc in returncodes.items():
        if rc != 0:
            raise RuntimeError(f"{label}_NONZERO_EXIT_{rc}")

    valid_seconds = last_alive_time - ready_time
    if valid_seconds < required_valid_s:
        raise RuntimeError(f"VALID_SHADOW_TIME_LT_3600S: actual={valid_seconds:.2f}s, required={required_valid_s:.2f}s")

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
    ):
        self.config_path = config_path
        self.cfg = json.loads(config_path.read_text(encoding="utf-8"))
        self.work_dir = work_dir
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.state_file = self.work_dir / "supervisor_state.json"
        self.events_log = self.work_dir / "supervisor_events.jsonl"
        self.current_phase_name = ""
        self.children: dict[str, subprocess.Popen[Any]] = {}
        self.logs: list[Any] = []
        self.fillsim_script = fillsim_script or (pathlib.Path(__file__).resolve().parent / "t007_shadow_expansion_fillsim.py")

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
    ) -> dict[str, Any]:
        """运行单组影子（同一时刻最多 1 个 engine）。"""
        self.current_phase_name = phase_name
        phase_dir = self.work_dir / phase_name
        phase_dir.mkdir(parents=True, exist_ok=True)
        stop_marker = phase_dir / "PHASE_STOP"

        self.emit_event({"record": "phase_start", "phase": phase_name, "config": phase_cfg})
        started_mono = time.monotonic()
        ready_time: float | None = None
        last_alive_time: float | None = None
        ended_time: float | None = None
        next_health = time.monotonic() + 15.0
        next_progress = time.monotonic() + 30.0

        required_valid_s = float(phase_cfg.get("required_valid_seconds", 3600.0))
        max_wall_s = float(phase_cfg.get("max_wall_seconds", 4800.0))
        rpc_url = phase_cfg.get("rpc_url", "http://127.0.0.1:18600")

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
            # 预飞护栏检查
            enforce_guardrails(rpc_url=rpc_url, check_gate=not is_mock_test, check_disk=not is_mock_test)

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

            self.emit_event({"record": "spawned", "pids": {"fillsim": p_sim.pid, "engine": p_eng.pid}})

            while True:
                now_mono = time.monotonic()
                if now_mono - started_mono > max_wall_s:
                    raise RuntimeError(f"HARD_DEADLINE_EXCEEDED_{max_wall_s}S")

                # 定期护栏
                if now_mono >= next_health:
                    if not is_mock_test:
                        guard_res = enforce_guardrails(rpc_url=rpc_url)
                        self.emit_event({"record": "health", "guard": guard_res})
                    next_health = now_mono + 15.0

                # 观察 engine 就绪
                if ready_time is None and engine_log.exists():
                    log_text = engine_log.read_text(encoding="utf-8", errors="replace")
                    if "[block-final] startup_ready" in log_text or "node_ingest" in log_text:
                        ready_time = now_mono
                        self.emit_event({"record": "engine_ready", "ready_elapsed_s": now_mono - started_mono})

                # 轮询子进程
                all_exited = True
                for label, proc in self.children.items():
                    rc = proc.poll()
                    if rc is None:
                        all_exited = False
                        last_alive_time = now_mono
                    else:
                        if label == "engine" and ended_time is None:
                            ended_time = now_mono
                        if rc != 0:
                            raise RuntimeError(f"{label}_NONZERO_EXIT_{rc}")

                # 若 engine 已正常退出且达标，通知 fillsim 停止
                if ready_time is not None and last_alive_time is not None:
                    valid_so_far = last_alive_time - ready_time
                    if valid_so_far >= required_valid_s and not stop_marker.exists():
                        stop_marker.write_text("STOP\n", encoding="utf-8")

                if now_mono >= next_progress:
                    self.emit_event({
                        "record": "progress",
                        "valid_s": None if ready_time is None or last_alive_time is None else last_alive_time - ready_time,
                        "children": {l: p.poll() for l, p in self.children.items()},
                    })
                    next_progress = now_mono + 30.0

                if all_exited:
                    break
                time.sleep(1.0)

            if ready_time is None:
                raise RuntimeError("ENGINE_NEVER_REACHED_READY")
            if last_alive_time is None or ended_time is None:
                raise RuntimeError("PHASE_EXIT_EVENT_MISSING")

            completion = validate_single_phase_completion(
                self.children,
                ready_time,
                last_alive_time,
                ended_time,
                required_valid_s=required_valid_s,
            )
            return {
                "phase": phase_name,
                "status": "COMPLETE",
                "valid_seconds": completion["valid_seconds"],
                "returncodes": completion["returncodes"],
            }
        finally:
            self.stop_current_children(stop_marker)

    def run_all_phases_sequential(self, is_mock_test: bool = False) -> dict[str, Any]:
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
                phase_res = self.run_single_phase(phase_name, phase_cfg, is_mock_test=is_mock_test)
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
    )
    try:
        supervisor.run_all_phases_sequential()
        return 0
    except Exception as exc:
        print(f"SUPERVISOR_FAILED: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
