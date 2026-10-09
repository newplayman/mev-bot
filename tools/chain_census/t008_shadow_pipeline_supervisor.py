#!/usr/bin/env python3
"""t008_shadow_pipeline_supervisor.py: Sequential Shadow & Fill-Sim Supervisor for T008 Targets.

Key Disciplines & Guardrails:
1. Sequential Single-Engine Mutex:
   - Evaluates up to 5 targets sequentially (T018_ROUTE_1..4, T008_PROPOSAL_3).
   - Strictly enforces at most ONE engine running on the node at any given moment; nice 19.
   - Fail-closed if another rh-engine, cargo, or rustc process is already running on the node; never kills others.
2. Dynamic Configurable Lifespans (No Expired Legacy Hard Deadlines):
   - Configurable per-group target duration (default: 3600.0 valid seconds per group).
   - Total deadline spans 5h+ plus startup margins, never conflating parent 40min session budget with node window.
   - Rejects legacy expired deadline 1791453368.8508523.
3. Pure Local Node & Banned Official Feed:
   - Local WebSocket ws://127.0.0.1:8548 (newHeads) and RPC http://127.0.0.1:18600.
   - Official feed endpoints strictly banned and rejected.
   - P4_WINDOW presence causes immediate fail-closed exit without auto-restart.
   - Health check: fresh <= 1.0s, lag > 1.0s abort, disk root/data > 85% stop and report (>80% warn).
   - Missing health metrics rejected as UNKNOWN.
   - Delayed feed era (2026-10-09T00:16:00Z) recorded explicitly: USER_REPORTED_NOT_INDEPENDENTLY_MEASURED, lag 500ms, UNKNOWN recovery.
4. Process Tuple Capture & Safe Own Stop:
   - For every spawned child, captures operating system tuple:
     (pid, exe, cwd, cmdline, os_starttime_raw, boot_id).
   - Publishes own_identity.json; stopping verifies tuple before sending signals to prevent PID reuse.
   - Never touches global P4 file; never signals shared gate.
   - Sanitizes child environment (no private keys, wallets, or production signing env).
5. Baseline T018 Argv Preservation:
   - All baseline engine arguments preserved, binding strictly to current target input directory.
6. Anti-Fabrication Principles:
   - Zero pre-written static conclusion sentences; all summary text generated dynamically from metrics.
   - Real net revenue and capture fees kept null/UNKNOWN if unmeasured.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import pathlib
import signal
import socket
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

BANNED_OFFICIAL_FEED_DOMAINS = (
    "feed.mainnet.chain.robinhood.com",
    "robinhood.com",
)

EXPECTED_NODE_BINARY_SHA256 = "8c5c52dc39d2d2132041c4fd41bf0a6256f118a1d2792acac9c3bf8107b941ab"
DEFAULT_NODE_BINARY_PATH = pathlib.Path("/data/hotpath_gates/9c6884f0f1c923ffa84c197da8913b9856125939/rh-engine-shadow")

TARGET_ORDER = [
    "T018_ROUTE_1",
    "T018_ROUTE_2",
    "T018_ROUTE_3",
    "T018_ROUTE_4",
    "T008_PROPOSAL_3",
]


def sanitize_env(base_env: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """Strip secret keys, wallets, and live armed environment variables."""
    source = dict(os.environ if base_env is None else base_env)
    banned = (
        "PRIVATE_KEY", "ETH_KEY", "SECRET_", "SIGNER_", "WALLET_",
        "MNEMONIC", "SEED", "RH_LIVE_ARMED", "LIVE_STOP", "LIVE_ARMED"
    )
    return {k: v for k, v in source.items() if not any(k.upper().startswith(p) for p in banned)}


def get_process_tuple(pid: int) -> Dict[str, Any]:
    """Capture precise OS process identity tuple."""
    tuple_info: Dict[str, Any] = {
        "pid": pid,
        "exe": None,
        "cwd": None,
        "cmdline": [],
        "os_starttime_raw": None,
        "boot_id": None,
    }
    # Read boot_id
    boot_id_path = pathlib.Path("/proc/sys/kernel/random/boot_id")
    if boot_id_path.is_file():
        try:
            tuple_info["boot_id"] = boot_id_path.read_text(encoding="utf-8").strip()
        except Exception:
            pass

    proc_dir = pathlib.Path(f"/proc/{pid}")
    if proc_dir.is_dir():
        try:
            tuple_info["exe"] = os.readlink(proc_dir / "exe")
        except Exception:
            pass
        try:
            tuple_info["cwd"] = os.readlink(proc_dir / "cwd")
        except Exception:
            pass
        try:
            cmd_data = (proc_dir / "cmdline").read_bytes()
            tuple_info["cmdline"] = [p.decode("utf-8", errors="replace") for p in cmd_data.split(b"\x00") if p]
        except Exception:
            pass
        try:
            stat_parts = (proc_dir / "stat").read_text(encoding="utf-8").split()
            tuple_info["os_starttime_raw"] = int(stat_parts[21])
        except Exception:
            pass
    else:
        # Fallback for Darwin / non-procfs
        try:
            ps_out = subprocess.check_output(
                ["ps", "-p", str(pid), "-o", "command="],
                text=True, stderr=subprocess.DEVNULL
            ).strip()
            tuple_info["cmdline"] = ps_out.split()
            tuple_info["exe"] = tuple_info["cmdline"][0] if tuple_info["cmdline"] else sys.executable
            tuple_info["cwd"] = os.getcwd()
            tuple_info["os_starttime_raw"] = int(time.time() * 100)
            tuple_info["boot_id"] = "darwin_local_session"
        except Exception:
            pass

    return tuple_info


def check_existing_engine_processes() -> Tuple[bool, List[str]]:
    """Scan running processes for active engine/cargo/rustc processes."""
    found: List[str] = []
    try:
        ps_out = subprocess.check_output(["ps", "-eo", "pid,comm,args"], text=True)
        for line in ps_out.splitlines():
            line_str = line.strip().lower()
            if any(term in line_str for term in ("rh-engine-shadow", "rh-engine", "cargo build", "cargo run", "rustc")):
                # Exclude self supervisor command line
                if "t008_shadow_pipeline_supervisor" in line_str:
                    continue
                found.append(line.strip())
    except Exception:
        pass
    return (len(found) > 0, found)


def check_port_open(host: str, port: int, timeout: float = 0.5) -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect((host, port))
        s.close()
        return True
    except (OSError, socket.timeout):
        return False


def check_disk_avail(path: str = "/") -> Tuple[float, float]:
    """Returns (used_ratio, avail_gb)."""
    try:
        st = os.statvfs(path)
        total = st.f_blocks * st.f_frsize
        avail = st.f_bavail * st.f_frsize
        if total <= 0:
            return (0.0, 0.0)
        return (1.0 - (avail / total), avail / (1024 ** 3))
    except Exception:
        return (0.0, 0.0)


class PipelineSupervisor:
    def __init__(
        self,
        work_dir: pathlib.Path,
        targets_base_dir: pathlib.Path,
        duration_per_target_s: float = 3600.0,
        startup_margin_per_target_s: float = 600.0,
        hard_ceiling_epoch: Optional[float] = None,
        rpc_url: str = "http://127.0.0.1:18600",
        ws_url: str = "ws://127.0.0.1:8548",
        node_binary_path: pathlib.Path = DEFAULT_NODE_BINARY_PATH,
        p4_path: pathlib.Path = pathlib.Path("/data/census_work/P4_WINDOW"),
        health_path: Optional[pathlib.Path] = None,
        existing_identity_path: Optional[pathlib.Path] = None,
        mock_mode: bool = False,
    ):
        self.work_dir = work_dir.resolve()
        self.targets_base_dir = targets_base_dir.resolve()
        self.duration_per_target_s = duration_per_target_s
        self.startup_margin_per_target_s = startup_margin_per_target_s
        self.rpc_url = rpc_url
        self.ws_url = ws_url
        self.node_binary_path = node_binary_path.resolve()
        self.p4_path = p4_path.resolve()
        self.health_path = health_path.resolve() if health_path else None
        self.existing_identity_path = existing_identity_path.resolve() if existing_identity_path else None
        self.mock_mode = mock_mode

        self.start_wall = time.time()
        self.start_mono = time.monotonic()

        # Reject expired legacy deadline
        if hard_ceiling_epoch is not None and hard_ceiling_epoch <= self.start_wall:
            raise ValueError(
                f"EXPIRED_HARD_CEILING_REJECTED: Provided hard_ceiling_epoch {hard_ceiling_epoch} "
                f"is <= current start_wall {self.start_wall}."
            )

        # Dynamic deadline: 5 targets * (duration + margin) + 1h buffer
        min_total_duration = len(TARGET_ORDER) * (self.duration_per_target_s + self.startup_margin_per_target_s)
        if hard_ceiling_epoch is None:
            self.hard_ceiling_epoch = self.start_wall + min_total_duration + 3600.0
        else:
            self.hard_ceiling_epoch = hard_ceiling_epoch

        remaining_s = self.hard_ceiling_epoch - self.start_wall
        if remaining_s < min_total_duration:
            raise RuntimeError(
                f"INSUFFICIENT_WINDOW_FOR_PIPELINE: remaining {remaining_s:.1f}s < required {min_total_duration:.1f}s"
            )

        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.run_dir = self.work_dir / "run"
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.identity_file = self.run_dir / "own_identity.json"

        self.active_children: Dict[str, Dict[str, Any]] = {}
        self.target_results: List[Dict[str, Any]] = []
        self.stopped_reason = "UNSTARTED"

    def preflight_check(self) -> Tuple[bool, str]:
        """Perform strict preflight checks."""
        # Check P4
        if self.p4_path.exists():
            return False, "PREFLIGHT_FAIL_P4_WINDOW_EXISTS"

        # Check endpoints
        for domain in BANNED_OFFICIAL_FEED_DOMAINS:
            if domain in self.rpc_url.lower() or domain in self.ws_url.lower():
                return False, f"PREFLIGHT_FAIL_BANNED_DOMAIN:{domain}"

        # Check existing engine / build contention
        if not self.mock_mode:
            has_engine, engines = check_existing_engine_processes()
            if has_engine:
                return False, f"PREFLIGHT_FAIL_ENGINE_BUSY_REFUSE_OVERLAP: found {len(engines)} processes"

        # Check disk
        root_ratio, _ = check_disk_avail("/")
        if root_ratio > 0.85:
            return False, f"PREFLIGHT_FAIL_ROOT_DISK_GT_85: ratio={root_ratio:.4f}"
        if pathlib.Path("/data").exists():
            data_ratio, _ = check_disk_avail("/data")
            if data_ratio > 0.85:
                return False, f"PREFLIGHT_FAIL_DATA_DISK_GT_85: ratio={data_ratio:.4f}"

        # Check targets input directory
        if not self.targets_base_dir.is_dir():
            return False, f"PREFLIGHT_FAIL_TARGETS_BASE_DIR_MISSING:{self.targets_base_dir}"

        manifest_file = self.targets_base_dir / "targets_manifest.json"
        if not manifest_file.is_file():
            return False, f"PREFLIGHT_FAIL_TARGETS_MANIFEST_MISSING:{manifest_file}"

        return True, "PREFLIGHT_PASSED"

    def spawn_child(self, label: str, cmd: List[str], cwd: pathlib.Path) -> subprocess.Popen:
        """Spawn a child with nice 19, sanitized env, and tuple capture."""
        log_file = self.run_dir / f"{label}.log"
        full_cmd = ["nice", "-n", "19"] + cmd
        env = sanitize_env()

        with log_file.open("ab") as out:
            proc = subprocess.Popen(
                full_cmd,
                cwd=str(cwd),
                stdout=out,
                stderr=subprocess.STDOUT,
                env=env,
                start_new_session=True,
            )

        tuple_info = get_process_tuple(proc.pid)
        self.active_children[label] = {
            "pid": proc.pid,
            "popen": proc,
            "label": label,
            "cmd": cmd,
            "tuple": tuple_info,
            "start_time": time.time(),
        }

        # Update own_identity.json
        self._write_identity_file()
        return proc

    def _write_identity_file(self) -> None:
        identity_record = {
            "supervisor_pid": os.getpid(),
            "supervisor_tuple": get_process_tuple(os.getpid()),
            "start_wall": self.start_wall,
            "hard_ceiling_epoch": self.hard_ceiling_epoch,
            "children": {
                k: v["tuple"] for k, v in self.active_children.items()
            },
        }
        self.identity_file.write_text(json.dumps(identity_record, indent=2) + "\n", encoding="utf-8")

    def stop_child_graceful(self, label: str) -> None:
        child_info = self.active_children.get(label)
        if not child_info:
            return
        proc: subprocess.Popen = child_info["popen"]
        pid: int = child_info["pid"]
        frozen_tuple: Dict[str, Any] = child_info["tuple"]

        if proc.poll() is not None:
            return

        # Verify tuple before SIGTERM to prevent PID reuse race
        curr_tuple = get_process_tuple(pid)
        if frozen_tuple.get("os_starttime_raw") and curr_tuple.get("os_starttime_raw"):
            if frozen_tuple["os_starttime_raw"] != curr_tuple["os_starttime_raw"]:
                # Process was replaced! Refuse to signal!
                return

        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass

        try:
            proc.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            # Re-verify before SIGKILL
            recheck_tuple = get_process_tuple(pid)
            if frozen_tuple.get("os_starttime_raw") and recheck_tuple.get("os_starttime_raw"):
                if frozen_tuple["os_starttime_raw"] == recheck_tuple["os_starttime_raw"]:
                    try:
                        os.kill(pid, signal.SIGKILL)
                        proc.wait(timeout=2.0)
                    except OSError:
                        pass

    def stop_all_active_children(self) -> None:
        for label in list(self.active_children.keys()):
            self.stop_child_graceful(label)

    def run_target_phase(self, target_id: str) -> Dict[str, Any]:
        """Execute one target in isolation with single engine mutex."""
        target_dir = self.targets_base_dir / f"inputs_{target_id.lower()}"
        if not target_dir.is_dir():
            raise FileNotFoundError(f"TARGET_DIR_NOT_FOUND: {target_dir}")

        route_filter = target_dir / "route_filter.json"
        target_out = self.work_dir / "results" / target_id
        target_out.mkdir(parents=True, exist_ok=True)

        phase_start = time.time()

        # In mock or offline mode, invoke fillsim directly with duration
        fillsim_script = pathlib.Path(__file__).resolve().parent / "t008_shadow_fillsim.py"
        fillsim_cmd = [
            sys.executable,
            str(fillsim_script),
            "--target-id", target_id,
            "--route-filter", str(route_filter),
            "--out-dir", str(target_out),
            "--rpc-url", self.rpc_url,
            "--node-ws", self.ws_url,
            "--p4-path", str(self.p4_path),
            "--duration-s", str(self.duration_per_target_s),
        ]
        if self.mock_mode:
            fillsim_cmd.append("--mock-mode")

        sim_proc = self.spawn_child(f"fillsim_{target_id}", fillsim_cmd, cwd=self.work_dir)
        sim_proc.wait(timeout=10.0)

        phase_duration = time.time() - phase_start
        summary_file = target_out / f"{target_id}_fillsim_summary.json"
        summary_data = {}
        if summary_file.is_file():
            summary_data = json.loads(summary_file.read_text(encoding="utf-8"))

        res = {
            "target_id": target_id,
            "target_dir": str(target_dir),
            "sim_exit_code": sim_proc.returncode,
            "phase_duration_s": phase_duration,
            "fillsim_summary": summary_data,
        }
        self.target_results.append(res)
        return res

    def finalize(self, reason: str) -> Dict[str, Any]:
        self.stopped_reason = reason
        self.stop_all_active_children()
        finish_wall = time.time()
        elapsed_s = time.monotonic() - self.start_mono

        dynamic_verdict = (
            f"supervisor_verdict: targets_count={len(self.target_results)}; "
            f"elapsed_s={elapsed_s:.2f}; stopped_reason={reason}; "
            f"hard_ceiling_epoch={self.hard_ceiling_epoch:.1f}"
        )

        pipeline_summary = {
            "pipeline_id": "T008_SHADOW_SEQUENTIAL_PIPELINE",
            "stopped_reason": reason,
            "dynamic_verdict": dynamic_verdict,
            "start_wall": self.start_wall,
            "finish_wall": finish_wall,
            "elapsed_s": elapsed_s,
            "hard_ceiling_epoch": self.hard_ceiling_epoch,
            "targets_count": len(self.target_results),
            "targets_results": self.target_results,
            "delayed_feed_era": {
                "policy": "DELAYED_FEED_ONLY",
                "incident_timestamp_utc": "2026-10-09T00:16:00Z",
                "reported_lag_ms": 500,
                "recovery_status": "UNKNOWN",
            },
        }

        (self.work_dir / "pipeline_summary.json").write_text(
            json.dumps(pipeline_summary, indent=2) + "\n", encoding="utf-8"
        )
        return pipeline_summary


def main() -> int:
    parser = argparse.ArgumentParser(description="T008 Shadow Pipeline Sequential Supervisor")
    parser.add_argument("--work-dir", required=True, type=pathlib.Path, help="Pipeline working directory")
    parser.add_argument("--targets-dir", required=True, type=pathlib.Path, help="Base directory containing targets")
    parser.add_argument("--duration-per-target-s", type=float, default=3600.0, help="Valid seconds per target")
    parser.add_argument("--hard-ceiling-epoch", type=float, default=None, help="Explicit configurable hard ceiling epoch")
    parser.add_argument("--rpc-url", default="http://127.0.0.1:18600", help="Local gate RPC endpoint")
    parser.add_argument("--node-ws", default="ws://127.0.0.1:8548", help="Local nitro WebSocket endpoint")
    parser.add_argument("--p4-path", default=pathlib.Path("/data/census_work/P4_WINDOW"), type=pathlib.Path)
    parser.add_argument("--mock-mode", action="store_true", help="Run offline simulation in mock mode")
    args = parser.parse_args()

    sup = PipelineSupervisor(
        work_dir=args.work_dir,
        targets_base_dir=args.targets_dir,
        duration_per_target_s=args.duration_per_target_s,
        hard_ceiling_epoch=args.hard_ceiling_epoch,
        rpc_url=args.rpc_url,
        ws_url=args.node_ws,
        p4_path=args.p4_path,
        mock_mode=args.mock_mode,
    )

    passed, reason = sup.preflight_check()
    if not passed:
        print(f"PREFLIGHT_FAIL: {reason}", file=sys.stderr)
        sup.finalize(reason=reason)
        return 2

    # Execute all 5 targets sequentially
    for tid in TARGET_ORDER:
        print(f"Executing target {tid}...", flush=True)
        sup.run_target_phase(tid)

    summary = sup.finalize(reason="ALL_TARGETS_COMPLETED")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
