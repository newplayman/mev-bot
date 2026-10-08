#!/usr/bin/env python3
"""T-007 精确会话独立停止工具 (Own Stop Tool)。

严格纪律与红线：
1. 精确定向：仅停止当前会话工作目录下的 supervisor 及衍生 engine/fillsim 子进程。
2. 绝对禁止 touch 全局 P4：
   - 拒用 NODEONLY_GATE/prepare 中的 'touch /data/census_work/P4_WINDOW' 全局停机方式！
   - 全局 P4 是不可逆的只读信号，严禁本任务的任何停止逻辑创建或修改全局 P4 文件。
3. 动态拼装判据：所有结论句必须由判据变量与实际时间数值动态组装，严禁写死结论或形容词。
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import signal
import sys
import time
from typing import Any

GLOBAL_P4_PATHS = [
    pathlib.Path("/data/census_work/P4_WINDOW"),
    pathlib.Path("/home/ubuntu/hotpath/P4_WINDOW"),
]


def stop_pid_graceful(pid: int, timeout_s: float = 15.0) -> dict[str, Any]:
    """对单个进程先发 SIGTERM，超时未退出再发 SIGKILL。"""
    start_time = time.monotonic()
    try:
        os.kill(pid, 0)
    except OSError:
        return {
            "pid": pid,
            "status": "ALREADY_EXITED",
            "elapsed_s": 0.0,
            "signal_used": "NONE",
        }

    try:
        os.kill(pid, signal.SIGTERM)
        signal_used = "SIGTERM"
    except OSError as exc:
        return {
            "pid": pid,
            "status": "SIGNAL_ERROR",
            "error": str(exc),
            "elapsed_s": 0.0,
            "signal_used": "SIGTERM",
        }

    deadline = time.monotonic() + timeout_s
    exited = False
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
            time.sleep(0.2)
        except OSError:
            exited = True
            break

    if not exited:
        try:
            os.kill(pid, signal.SIGKILL)
            signal_used = "SIGKILL"
            time.sleep(0.2)
        except OSError:
            pass

    elapsed = time.monotonic() - start_time
    return {
        "pid": pid,
        "status": "TERMINATED",
        "elapsed_s": round(elapsed, 4),
        "signal_used": signal_used,
    }


def execute_own_stop(work_dir: pathlib.Path, timeout_s: float = 15.0) -> dict[str, Any]:
    """针对工作目录下的特定会话执行精确自身停止，绝不碰全局 P4。"""
    # 记录停止前全局 P4 是否存在（只读检查）
    p4_states_before = {str(p): p.exists() for p in GLOBAL_P4_PATHS}

    pid_file = work_dir / "supervisor.pid"
    pids_to_stop: list[int] = []

    if pid_file.is_file():
        try:
            raw_text = pid_file.read_text(encoding="utf-8").strip()
            if raw_text.isdigit():
                pids_to_stop.append(int(raw_text))
        except Exception:
            pass

    # 从 events.jsonl 中查找衍生子进程 PID
    events_file = work_dir / "supervisor_events.jsonl"
    if events_file.is_file():
        try:
            for line in events_file.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                evt = json.loads(line)
                if evt.get("record") == "spawned" and "pids" in evt:
                    for child_label, child_pid in evt["pids"].items():
                        if isinstance(child_pid, int) and child_pid not in pids_to_stop:
                            pids_to_stop.append(child_pid)
        except Exception:
            pass

    stop_results = []
    for pid in pids_to_stop:
        res = stop_pid_graceful(pid, timeout_s=timeout_s)
        stop_results.append(res)

    # 停止后再次验证全局 P4 状态，确保未被创建
    p4_states_after = {str(p): p.exists() for p in GLOBAL_P4_PATHS}
    global_p4_touched = any(
        (not p4_states_before[k]) and p4_states_after[k]
        for k in p4_states_before
    )

    if global_p4_touched:
        raise RuntimeError("FATAL_DISCIPLINE_VIOLATION: own_stop 过程中全局 P4 状态被意外创建！立即停止！")

    terminated_count = sum(1 for r in stop_results if r["status"] == "TERMINATED")
    already_exited_count = sum(1 for r in stop_results if r["status"] == "ALREADY_EXITED")

    verdict_reason = (
        f"精确自身停止完成: 扫描到 {len(pids_to_stop)} 个会话 PID, 成功终止 {terminated_count} 个, "
        f"事前已退出 {already_exited_count} 个. "
        f"全局 P4 触碰={global_p4_touched} (P4_WINDOW_TOUCHED={global_p4_touched}), "
        f"完全限制在 own session 目录 {work_dir}."
    )

    return {
        "status": "STOPPED",
        "work_dir": str(work_dir),
        "pids_scanned": pids_to_stop,
        "terminated_count": terminated_count,
        "already_exited_count": already_exited_count,
        "results": stop_results,
        "global_p4_touched": global_p4_touched,
        "p4_states_after": p4_states_after,
        "verdict_reason": verdict_reason,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", type=pathlib.Path, required=True, help="会话工作目录")
    parser.add_argument("--timeout-s", type=float, default=15.0, help="优雅终止等待超时")
    args = parser.parse_args(argv)

    try:
        report = execute_own_stop(work_dir=args.work_dir, timeout_s=args.timeout_s)
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0
    except Exception as exc:
        err = {"status": "FAILED", "reason": f"{type(exc).__name__}: {exc}"}
        print(json.dumps(err, indent=2, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
