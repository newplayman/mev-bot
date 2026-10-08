#!/usr/bin/env python3
"""nodeonly_supervisor.py: Bounded owner supervisor for node-only gate package.

Supervises three child processes under nice -n 19:
  1. log_guard (nodeonly_log_summary.py)
  2. observer (nodeonly_health_watch.py)
  3. gate (nodeonly_rpc_gate.py)

Enforces:
  - Strict bounded hard deadline (satisfying T009 >= 3h and T007 2x >= 60min, never exceeding 2026-10-09T00:30Z)
  - Pre-flight checks: root disk free > 15% (usage < 85%), P4_WINDOW absent, port 18600 available, current feed zero
  - True readiness verification: observer generates fresh (<=1.0s) healthy status AND gate port is actively bound and connectable (not merely PID presence)
  - Exact child process tree lifecycle termination via SIGTERM -> wait(5s) -> SIGKILL
  - Immediate exit on P4_WINDOW without automatic resume
  - Zero pre-written conclusions; all verdict reasons and state summaries assembled dynamically from variables
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

HARD_CEILING_UTC_EPOCH = 1791505800  # 2026-10-09T00:30:00Z (86400s after 10-08T00:30Z)


def check_port_free(host: str, port: int) -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.settimeout(0.5)
        res = s.connect_ex((host, port))
        return res != 0
    finally:
        s.close()


def check_port_connectable(host: str, port: int, timeout_s: float = 1.0) -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.settimeout(timeout_s)
        res = s.connect_ex((host, port))
        return res == 0
    finally:
        s.close()


def check_root_disk(path: str = "/", min_ratio: float = 0.15) -> Tuple[bool, float, float]:
    try:
        st = os.statvfs(path)
        avail_ratio = st.f_bavail / st.f_blocks if st.f_blocks > 0 else 0.0
        usage_ratio = 1.0 - avail_ratio
        return (avail_ratio > min_ratio), avail_ratio, usage_ratio
    except Exception:
        return False, 0.0, 1.0


def check_current_feed_zero() -> Tuple[bool, List[str]]:
    """Checks that no processes on local node are directly connecting to official feed domain."""
    banned_keywords = ("feed.mainnet.chain.robinhood.com", "wss://feed.mainnet")
    offenders: List[str] = []
    try:
        p = subprocess.run(["ps", "-ef"], capture_output=True, text=True, timeout=5)
        for line in p.stdout.splitlines():
            if any(k in line for k in banned_keywords) and "nodeonly_supervisor" not in line and "grep" not in line:
                offenders.append(line.strip())
    except Exception:
        pass
    return (len(offenders) == 0), offenders


class Supervisor:
    def __init__(
        self,
        work_dir: Path,
        p4_path: Path,
        target_duration_s: float = 10800.0,
        port: int = 18600,
        disk_check_path: str = "/",
        disk_min_avail_ratio: float = 0.15,
        hard_ceiling_epoch: Optional[float] = None,
    ):
        self.work_dir = work_dir.resolve()
        self.p4_path = p4_path.resolve()
        self.port = port
        self.disk_check_path = disk_check_path
        self.disk_min_avail_ratio = disk_min_avail_ratio
        self.hard_ceiling_epoch = HARD_CEILING_UTC_EPOCH if hard_ceiling_epoch is None else hard_ceiling_epoch
        self.start_epoch = time.time()
        self.start_mono = time.monotonic()

        # Hard ceiling check
        remaining_to_ceiling = self.hard_ceiling_epoch - self.start_epoch
        if remaining_to_ceiling <= 0:
            raise RuntimeError(
                f"HARD_CEILING_EXCEEDED: current_epoch={self.start_epoch:.1f} >= ceiling_epoch={self.hard_ceiling_epoch:.1f}"
            )

        self.allowed_duration_s = min(target_duration_s, remaining_to_ceiling)
        self.deadline_epoch = self.start_epoch + self.allowed_duration_s
        self.deadline_mono = self.start_mono + self.allowed_duration_s

        self.children: Dict[str, subprocess.Popen] = {}
        self.children_meta: Dict[str, Dict[str, Any]] = {}
        self.stopped = False
        self.exit_reason = "UNSTARTED"

    def stop_signal(self, signum: int, frame: Any) -> None:
        self.stopped = True
        self.exit_reason = f"INTERRUPT_SIGNAL_{signum}"

    def spawn(self, name: str, cmd: List[str], env_extra: Optional[Dict[str, str]] = None) -> subprocess.Popen:
        log_file = self.work_dir / f"{name}.log"
        env = {**os.environ}
        if env_extra:
            env.update(env_extra)

        full_cmd = ["nice", "-n", "19"] + cmd
        f = log_file.open("ab")
        p = subprocess.Popen(
            full_cmd,
            stdin=subprocess.DEVNULL,
            stdout=f,
            stderr=subprocess.STDOUT,
            cwd=str(self.work_dir),
            start_new_session=True,
            env=env,
        )
        self.children[name] = p
        self.children_meta[name] = {
            "pid": p.pid,
            "cmd": full_cmd,
            "spawned_epoch": time.time(),
        }

        # Write atomic gate_pids.json
        pids_file = self.work_dir / "gate_pids.json"
        pids_payload = {
            "started_epoch": self.start_epoch,
            "deadline_epoch": self.deadline_epoch,
            "allowed_duration_s": round(self.allowed_duration_s, 2),
            "children": {
                k: {
                    "pid": p.pid,
                    "cmd": self.children_meta[k]["cmd"],
                }
                for k, p in self.children.items()
            },
        }
        tmp_pids = pids_file.with_suffix(".tmp")
        tmp_pids.write_text(json.dumps(pids_payload, indent=2) + "\n", encoding="utf-8")
        tmp_pids.replace(pids_file)

        return p

    def preflight_check(self) -> None:
        if self.p4_path.exists():
            raise RuntimeError("PREFLIGHT_FAIL_P4_WINDOW_EXISTS")

        disk_ok, avail_ratio, usage_ratio = check_root_disk(self.disk_check_path, min_ratio=self.disk_min_avail_ratio)
        if not disk_ok:
            raise RuntimeError(
                f"PREFLIGHT_FAIL_ROOT_DISK_USAGE_EXCEEDED: usage={usage_ratio:.3f}>0.850, avail={avail_ratio:.3f}<=0.150"
            )

        if not check_port_free("127.0.0.1", self.port):
            raise RuntimeError(f"PREFLIGHT_FAIL_PORT_BUSY_127.0.0.1:{self.port}")

        feed_zero_ok, offenders = check_current_feed_zero()
        if not feed_zero_ok:
            raise RuntimeError(f"PREFLIGHT_FAIL_CURRENT_FEED_NONZERO: found_offenders={offenders[:2]}")

    def terminate_all_children(self) -> None:
        for name, p in self.children.items():
            if p.poll() is None:
                try:
                    os.killpg(p.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass

        # Wait up to 5 seconds for graceful exit
        t_end = time.monotonic() + 5.0
        for name, p in self.children.items():
            rem = max(0.1, t_end - time.monotonic())
            try:
                p.wait(timeout=rem)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                    p.wait(timeout=2.0)
                except (ProcessLookupError, subprocess.TimeoutExpired):
                    pass

    def run(
        self,
        node_ws: str = "ws://127.0.0.1:8548",
        upstream_rpc: str = "http://127.0.0.1:8547",
        py_deps: Optional[str] = None,
        mock_log_file: Optional[str] = None,
    ) -> int:
        signal.signal(signal.SIGTERM, self.stop_signal)
        signal.signal(signal.SIGINT, self.stop_signal)

        self.preflight_check()

        env_extra = {}
        if py_deps:
            env_extra["PYTHONPATH"] = py_deps

        health_file = self.work_dir / "health.json"
        log_flags_file = self.work_dir / "node_log_flags.log"
        stats_file = self.work_dir / "gate_stats.jsonl"
        readiness_file = self.work_dir / "gate_readiness.json"

        try:
            # 1. Spawn log guard
            log_guard_cmd = [
                sys.executable,
                str(self.work_dir / "nodeonly_log_summary.py"),
                str(log_flags_file),
                str(int(self.allowed_duration_s)),
                "--p4-path",
                str(self.p4_path),
            ]
            if mock_log_file:
                log_guard_cmd += ["--mock-log-input", str(mock_log_file)]
            self.spawn("log_guard", log_guard_cmd, env_extra=env_extra)

            # 2. Spawn health observer
            obs_cmd = [
                sys.executable,
                str(self.work_dir / "nodeonly_health_watch.py"),
                "--node-ws",
                node_ws,
                "--out-file",
                str(health_file),
                "--pause-file",
                str(self.p4_path),
                "--node-log-file",
                str(log_flags_file),
                "--freshness-threshold-s",
                "1.0",
            ]
            self.spawn("observer", obs_cmd, env_extra=env_extra)

            # 3. Wait for real observer health readiness (up to 90s)
            start_wait = time.monotonic()
            healthy_observed = False
            while time.monotonic() - start_wait < 90.0:
                if self.p4_path.exists():
                    raise RuntimeError("P4_WINDOW_OBSERVED_DURING_INIT")
                if any(p.poll() is not None for p in self.children.values()):
                    exited = {k: p.poll() for k, p in self.children.items() if p.poll() is not None}
                    raise RuntimeError(f"HEALTH_CHILD_PREMATURE_EXIT_{exited}")

                if health_file.exists():
                    try:
                        h = json.loads(health_file.read_text(encoding="utf-8"))
                        if (
                            h.get("healthy") is True
                            and h.get("fail_closed") is False
                            and 0 <= (time.time() - float(h.get("timestamp_wall", 0))) <= 1.0
                        ):
                            healthy_observed = True
                            break
                    except (ValueError, KeyError, TypeError):
                        pass
                time.sleep(0.1)

            if not healthy_observed:
                raise RuntimeError("HEALTH_START_TIMEOUT_NO_FRESH_HEALTH_WITHIN_90S")

            # 4. Spawn RPC gate
            gate_cmd = [
                sys.executable,
                str(self.work_dir / "nodeonly_rpc_gate.py"),
                "--listen",
                f"127.0.0.1:{self.port}",
                "--upstream",
                upstream_rpc,
                "--max-rps",
                "0",
                "--health-file",
                str(health_file),
                "--max-health-age-s",
                "1.0",
                "--pause-file",
                str(self.p4_path),
                "--stats",
                str(stats_file),
            ]
            self.spawn("gate", gate_cmd, env_extra=env_extra)

            # 5. Verify true gate readiness by active socket connection
            gate_bound = False
            bind_start = time.monotonic()
            while time.monotonic() - bind_start < 10.0:
                if check_port_connectable("127.0.0.1", self.port):
                    gate_bound = True
                    break
                time.sleep(0.1)

            if not gate_bound:
                raise RuntimeError("GATE_BIND_VERIFICATION_FAILED_NOT_CONNECTABLE")

            readiness_data = {
                "verified_epoch": time.time(),
                "gate_port": self.port,
                "gate_bound": True,
                "healthy_observed": True,
                "observer_health_snapshot": h.get("status"),
            }
            readiness_file.write_text(json.dumps(readiness_data, indent=2) + "\n", encoding="utf-8")
            self.exit_reason = "RUNNING"

            # 6. Main supervision loop until deadline
            while time.monotonic() < self.deadline_mono and not self.stopped:
                if self.p4_path.exists():
                    self.exit_reason = "P4_WINDOW_DETECTED"
                    (self.work_dir / "P4_SEEN").write_text("P4_WINDOW observed; stopping\n", encoding="utf-8")
                    break

                disk_ok, avail_ratio, usage_ratio = check_root_disk(self.disk_check_path, min_ratio=self.disk_min_avail_ratio)
                if not disk_ok:
                    self.exit_reason = f"ROOT85_STOP_usage={usage_ratio:.3f}>0.850_avail={avail_ratio:.3f}<=0.150"
                    break

                # Child termination monitor
                for name, p in self.children.items():
                    code = p.poll()
                    if code is not None:
                        self.exit_reason = f"OWN_CHILD_EXIT_{name}_exit={code}"
                        self.stopped = True
                        break

                if self.stopped:
                    break

                time.sleep(0.25)

            if not self.stopped and time.monotonic() >= self.deadline_mono:
                self.exit_reason = "WINDOW_END_HARD_DEADLINE_REACHED"

        except BaseException as ex:
            self.exit_reason = f"EXCEPTION_{type(ex).__name__}_{str(ex)}"
        finally:
            self.terminate_all_children()

            finished_epoch = time.time()
            elapsed_s = finished_epoch - self.start_epoch
            final_p4_present = self.p4_path.exists()

            final_record = {
                "started_epoch": self.start_epoch,
                "finished_epoch": finished_epoch,
                "elapsed_s": round(elapsed_s, 2),
                "deadline_epoch": self.deadline_epoch,
                "hard_ceiling_epoch": HARD_CEILING_UTC_EPOCH,
                "reason": self.exit_reason,
                "p4_detected": final_p4_present,
                "children": {
                    k: {
                        "pid": self.children_meta[k]["pid"],
                        "cmd": self.children_meta[k]["cmd"],
                        "exit": p.poll(),
                    }
                    for k, p in self.children.items()
                },
            }
            final_file = self.work_dir / "gate_final.json"
            final_file.write_text(json.dumps(final_record, indent=2) + "\n", encoding="utf-8")

        return 0 if self.exit_reason in ("RUNNING", "WINDOW_END_HARD_DEADLINE_REACHED") else 1


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="nodeonly_supervisor: Owner supervisor for node gate")
    p.add_argument("--work-dir", required=True, help="Working directory for gate run")
    p.add_argument("--p4-path", default="/data/census_work/P4_WINDOW", help="P4 window flag path")
    p.add_argument("--node-ws", default="ws://127.0.0.1:8548", help="Node WebSocket address")
    p.add_argument("--upstream-rpc", default="http://127.0.0.1:8547", help="Node HTTP RPC address")
    p.add_argument("--port", type=int, default=18600, help="Listen port for gate (default: 18600)")
    p.add_argument("--duration-s", type=float, default=10800.0, help="Target duration in seconds (default 3h)")
    p.add_argument("--purepy-deps", default=None, help="Optional PYTHONPATH for dependencies")
    p.add_argument("--mock-log-file", default=None, help="Optional mock log file for testing")
    return p.parse_args()


def main() -> int:
    args = parse_args()
    sup = Supervisor(
        work_dir=Path(args.work_dir),
        p4_path=Path(args.p4_path),
        target_duration_s=args.duration_s,
        port=args.port,
    )
    return sup.run(
        node_ws=args.node_ws,
        upstream_rpc=args.upstream_rpc,
        py_deps=args.purepy_deps,
        mock_log_file=args.mock_log_file,
    )


if __name__ == "__main__":
    sys.exit(main())
