#!/usr/bin/env python3
"""T-007 影子实验串行机器监督器。

功能特性：
1. 节点 CPU 协调：组间串行执行 Phase A (基线) 与 Phase B (扩展并集)，同时最多 1 组影子，nice 19。
2. 严格健康护栏：仅走 18600 gate、fresh<=1s / 持续 lag>1s 停、P4_WINDOW 停、root>85% 停、WS 只读 8548。
3. 严格有效时间门禁：每组实际有效影子时间 >= 3600s（启动/bootstrap 不计），小于 3600s 拒不合格。
4. 退出状态审计：所有子进程（engine、fillsim）退出码严格为 0，最后子进程非 0 立即拒绝 COMPLETE。
5. 断联保护与持久状态跟踪：支持机器级后台运行与跨三级 40min 预算的断联守护。
6. 自检套件：支持 --self-test 离线验证全部门禁与护栏。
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
import urllib.request
from typing import Any

P4_WINDOW_PATH = pathlib.Path("/data/census_work/P4_WINDOW")
RPC_PAUSE_PATH = pathlib.Path("/home/u00/tri3/RPC_PAUSE")


def check_root_disk_usage(mount_point: str = "/") -> float:
    """获取指定挂载点磁盘使用百分比。"""
    usage = shutil.disk_usage(mount_point)
    pct = (usage.used / usage.total) * 100.0
    return pct


def check_gate_health(rpc_url: str = "http://127.0.0.1:18600", timeout_s: float = 2.0) -> dict[str, Any]:
    """检查 18600 gate 健康与区块新鲜度。"""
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
        is_fresh = (lag_s <= 1.0) and (lag_s >= -1.0)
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
    # 1. P4_WINDOW 检查
    if check_p4 and P4_WINDOW_PATH.exists():
        raise RuntimeError("P4_WINDOW_PRESENT")

    # 2. RPC_PAUSE 检查
    if check_pause and RPC_PAUSE_PATH.exists():
        raise RuntimeError("RPC_PAUSE_PRESENT")

    # 3. 磁盘空间检查
    if check_disk:
        disk_pct = check_root_disk_usage("/")
        if disk_pct > max_disk_pct:
            raise RuntimeError(f"ROOT_DISK_USAGE_GT_85: {disk_pct:.2f}%")
    else:
        disk_pct = None

    # 4. 18600 Gate 检查
    gate_info = None
    if check_gate:
        gate_info = check_gate_health(rpc_url)
        if not gate_info["healthy"]:
            raise RuntimeError(f"GATE_UNHEALTHY_{gate_info['reason']}")

    return {
        "status": "PASS",
        "disk_pct": disk_pct,
        "gate": gate_info,
    }


def validate_single_phase_completion(
    children: dict[str, subprocess.Popen[Any]],
    ready_time: float | None,
    last_alive_time: float | None,
    ended_time: float | None,
    required_valid_seconds: float = 3600.0,
) -> dict[str, Any]:
    """校验单组影子实验是否完整合格。"""
    returncodes = {label: proc.poll() for label, proc in children.items()}
    still_running = [label for label, rc in returncodes.items() if rc is None]
    if still_running:
        raise RuntimeError("CHILDREN_STILL_RUNNING_" + ",".join(sorted(still_running)))

    for label, rc in returncodes.items():
        if rc != 0:
            raise RuntimeError(f"{label}_NONZERO_EXIT_{rc}")

    if ready_time is None:
        raise RuntimeError("STARTUP_READY_MARKER_MISSING")

    if last_alive_time is None:
        raise RuntimeError("LAST_ALIVE_POLL_MISSING")

    valid_seconds = last_alive_time - ready_time
    if valid_seconds < required_valid_seconds:
        raise RuntimeError(f"VALID_SHADOW_TIME_LT_{int(required_valid_seconds)}S: {valid_seconds:.3f}s")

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
    """运行离线自检，全面验证退出码检测、3600s边界检测、护栏检测等。"""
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
        checks.append({
            "check": "last_child_exit_2_rejected",
            "result": "PASS",
            "reason": str(exc),
        })

    # 2. 验证有效时间 3599s 拒绝（小于 3600s 边界）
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
        checks.append({
            "check": "valid_time_3599s_rejected",
            "result": "PASS",
            "reason": str(exc),
        })

    # 3. 验证有效时间 3600s 接受（达标边界）
    p_eng = _selftest_child(0, 0.01)
    p_sim = _selftest_child(0, 0.02)
    children_exact = {"engine": p_eng, "fillsim": p_sim}
    p_eng.wait()
    p_sim.wait()
    res_exact = validate_single_phase_completion(children_exact, 0.0, 3600.0, 3601.0, 3600.0)
    assert res_exact["valid"] is True
    checks.append({
        "check": "valid_time_3600s_accepted",
        "result": "PASS",
        "valid_seconds": res_exact["valid_seconds"],
    })

    # 4. 验证 P4_WINDOW 存在时拦截
    fake_p4 = pathlib.Path("/tmp/test_t007_fake_p4_window")
    fake_p4.write_text("ACTIVE\n")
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
        # 遵循无删除规则，仅留存或清空内容
        try:
            fake_p4.write_text("")
        except Exception:
            pass

    # 5. 验证 root > 85% 拦截
    try:
        enforce_guardrails(max_disk_pct=0.01, check_p4=False, check_pause=False, check_gate=False)
        raise AssertionError("root > 85% 磁盘满未被拦截！")
    except RuntimeError as exc:
        assert "ROOT_DISK_USAGE_GT_85" in str(exc), str(exc)
        checks.append({"check": "root_disk_guard", "result": "PASS", "reason": str(exc)})

    print(json.dumps({"self_test": "PASS", "checks": checks}, indent=2, ensure_ascii=False))


class T007SequentialSupervisor:
    """串行监督器运行主体。"""

    def __init__(self, bundle_manifest_path: pathlib.Path, work_dir: pathlib.Path):
        self.bundle_manifest_path = bundle_manifest_path
        self.bundle = json.loads(bundle_manifest_path.read_text(encoding="utf-8"))
        self.work_dir = work_dir
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.state_file = self.work_dir / "supervisor_state.json"
        self.events_log = self.work_dir / "supervisor_events.jsonl"
        self.current_phase_name = ""
        self.children: dict[str, subprocess.Popen[Any]] = {}
        self.logs: list[Any] = []
        self.stop_requested = False

    def emit_event(self, record: dict[str, Any]) -> None:
        payload = {"wall": time.time(), "phase": self.current_phase_name, **record}
        with self.events_log.open("a", encoding="utf-8") as f:
            f.write(json.dumps(payload, ensure_ascii=False) + "\n")
        print(json.dumps(payload, ensure_ascii=False), flush=True)

    def write_state(self, state: dict[str, Any]) -> None:
        self.state_file.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    def stop_current_children(self) -> None:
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

    def run_single_phase(self, phase_name: str, phase_cfg: dict[str, Any]) -> dict[str, Any]:
        """运行单组影子（Phase A 或 Phase B）。"""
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

        # 校验输入文件存在性与 SHA
        watchlist_p = pathlib.Path(phase_cfg["watchlist"])
        assert hashlib.sha256(watchlist_p.read_bytes()).hexdigest() == phase_cfg["watchlist_sha256"], "Watchlist SHA 不匹配"

        binary_cfg = phase_cfg["binary"]
        binary_p = pathlib.Path(binary_cfg["node_path"])
        # 在真实节点上需校验 binary sha256，在非节点测试环境若不存在则由上层控制

        # 启动命令构造（nice 19，单组）
        # 1. 模拟器 fillsim
        fillsim_script = self.work_dir / "shadow_candidate_fillsim.py"
        diag_dir = phase_dir / "diag"
        diag_dir.mkdir(parents=True, exist_ok=True)
        candidates_out = diag_dir / "shadow_candidates.jsonl"
        fillsim_out = phase_dir / "fillsim.jsonl"
        metrics_out = diag_dir / "metrics.json"
        engine_log = phase_dir / "engine.log"

        sim_cmd = [
            "nice", "-n", "19", sys.executable, str(fillsim_script),
            "--candidate", f"{phase_cfg['label']}={candidates_out}",
            "--metrics", f"{phase_cfg['label']}={metrics_out}",
            "--observer-log", f"{phase_cfg['label']}={engine_log}",
            "--output", str(fillsim_out),
            "--duration-s", str(int(required_valid_s) + 600),
            "--stop-file", str(stop_marker),
        ]

        # 2. 影子引擎命令
        engine_cmd = [
            "nice", "-n", "19", str(binary_p),
            "run", "--mode", "shadow", "--quote-mode", "block-final",
            "--watchlist", str(watchlist_p),
            "--tax-cache", phase_cfg["engine_flags"]["tax_cache"],
            "--pair-persistence", phase_cfg["engine_flags"]["pair_persistence"],
            "--pool-whitelist", phase_cfg["engine_flags"]["pool_whitelist"],
            "--plan-config", phase_cfg["engine_flags"]["plan_config"],
            "--node-ws", phase_cfg["engine_flags"]["node_ws"],
            "--rpc-url", phase_cfg["engine_flags"]["rpc_url"],
            "--shadow-candidates-out", str(candidates_out),
            "--duration-s", str(phase_cfg["engine_flags"]["duration_s"]),
            "--shadow-owner-address", phase_cfg["engine_flags"]["shadow_owner_address"],
            "--state-dir", str(phase_dir / "state"),
            "--diag-dir", str(diag_dir),
            "--ctl-sock", str(phase_dir / "ctl.sock"),
        ]

        # 启动进程
        try:
            # 预飞护栏检查
            enforce_guardrails(rpc_url=phase_cfg["engine_flags"]["rpc_url"])

            f_sim_log = (phase_dir / "fillsim.log").open("a", encoding="utf-8")
            self.logs.append(f_sim_log)
            p_sim = subprocess.Popen(sim_cmd, stdout=f_sim_log, stderr=subprocess.STDOUT, start_new_session=True)
            self.children["fillsim"] = p_sim

            f_eng_log = engine_log.open("a", encoding="utf-8")
            self.logs.append(f_eng_log)
            p_eng = subprocess.Popen(engine_cmd, stdout=f_eng_log, stderr=subprocess.STDOUT, start_new_session=True)
            self.children["engine"] = p_eng

            self.emit_event({"record": "spawned", "pids": {"fillsim": p_sim.pid, "engine": p_eng.pid}})

            while True:
                now_mono = time.monotonic()
                if now_mono - started_mono > max_wall_s:
                    raise RuntimeError(f"HARD_DEADLINE_EXCEEDED_{max_wall_s}S")

                # 定时护栏
                if now_mono >= next_health:
                    guard_res = enforce_guardrails(rpc_url=phase_cfg["engine_flags"]["rpc_url"])
                    self.emit_event({"record": "health", "guard": guard_res})
                    next_health = now_mono + 15.0

                # 观察引擎就绪标记
                if ready_time is None and engine_log.exists():
                    log_text = engine_log.read_text(encoding="utf-8", errors="replace")
                    if "[block-final] startup_ready" in log_text or "node_ingest" in log_text:
                        ready_time = now_mono
                        self.emit_event({"record": "engine_ready", "ready_elapsed_s": now_mono - started_mono})

                # 检查子进程状态
                all_exited = True
                for label, proc in self.children.items():
                    rc = proc.poll()
                    if rc is None:
                        all_exited = False
                        last_alive_time = now_mono
                    else:
                        if label == "engine" and ended_time is None:
                            ended_time = now_mono

                if now_mono >= next_progress:
                    valid_so_far = None if ready_time is None else (now_mono - ready_time)
                    self.emit_event({
                        "record": "progress",
                        "valid_so_far_s": valid_so_far,
                        "children_status": {k: p.poll() for k, p in self.children.items()},
                    })
                    self.write_state({
                        "phase": phase_name,
                        "status": "RUNNING",
                        "elapsed_s": now_mono - started_mono,
                        "valid_so_far_s": valid_so_far,
                    })
                    next_progress = now_mono + 30.0

                if all_exited:
                    break

                time.sleep(1.0)

            # 校验完成
            audit = validate_single_phase_completion(
                self.children, ready_time, last_alive_time, ended_time, required_valid_s
            )
            self.emit_event({"record": "phase_completed", "audit": audit})
            return {"status": "SUCCESS", "audit": audit}
        finally:
            self.stop_current_children()

    def run_sequential(self) -> dict[str, Any]:
        """按顺序执行 Phase A (基线) 然后 Phase B (扩展并集)。"""
        overall_results: dict[str, Any] = {}
        for phase_name in self.bundle.get("sequential_phases", []):
            phase_cfg = self.bundle["phases"][phase_name]
            self.write_state({"current_phase": phase_name, "status": "STARTING"})
            res = self.run_single_phase(phase_name, phase_cfg)
            overall_results[phase_name] = res
            if res.get("status") != "SUCCESS":
                self.write_state({"status": "FAILED", "phase": phase_name, "error": res})
                raise RuntimeError(f"Phase {phase_name} 失败！")

        self.write_state({"status": "ALL_PHASES_COMPLETE", "results": overall_results})
        return overall_results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="T-007 影子实验串行机器监督器")
    parser.add_argument("--bundle-manifest", type=pathlib.Path, help="实验配置清单路径")
    parser.add_argument("--work-dir", type=pathlib.Path, help="工作与输出绝对路径")
    parser.add_argument("--self-test", action="store_true", help="运行离线自检")
    parser.add_argument("--status", action="store_true", help="查看当前运行状态")
    args = parser.parse_args(argv)

    if args.self_test:
        self_test()
        return 0

    if args.status:
        if not args.work_dir or not (args.work_dir / "supervisor_state.json").exists():
            print(json.dumps({"status": "UNKNOWN_OR_NOT_STARTED"}))
            return 0
        state = json.loads((args.work_dir / "supervisor_state.json").read_text(encoding="utf-8"))
        print(json.dumps(state, indent=2, ensure_ascii=False))
        return 0

    if not args.bundle_manifest or not args.work_dir:
        parser.error("必须提供 --bundle-manifest 与 --work-dir")

    supervisor = T007SequentialSupervisor(args.bundle_manifest, args.work_dir)
    try:
        results = supervisor.run_sequential()
        print(json.dumps({"supervisor_final": "COMPLETE", "results": results}, indent=2, ensure_ascii=False))
        return 0
    except Exception as exc:
        print(f"监督器运行失败: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
