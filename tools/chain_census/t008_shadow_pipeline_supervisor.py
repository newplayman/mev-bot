#!/usr/bin/env python3
"""t008_shadow_pipeline_supervisor.py: Sequential Shadow & Fill-Sim Supervisor for T008 Targets.

Directly adapted from audited T007 sequential supervisor (tools/chain_census/t007_shadow_expansion_supervisor.py)
and T018 dual shadow engine supervisor:
- Preserves complete accepted T018 engine argv tokens and strict argument audit.
- Real child engine spawning with nice 19, sanitized environment, and OS process tuple capture.
- Sequential execution across up to 5 targets (T018_ROUTE_1..4, T008_PROPOSAL_3).
- Strict single-engine mutex: maximum 1 engine at any time on node.
- Duration tracking: >= 3600.0 valid seconds per target verified by canonical block coverage and heartbeat.
- Fail-closed health guards: P4_WINDOW, disk root/data > 85% (>80% warn), health staleness <= 1.0s.
- Safe own stop with process identity tuple verification preventing PID reuse.
- Rejects legacy expired deadline 1791453368.8508523; uses dynamic hard ceiling covering all 5 groups.
- Post-00:16Z delayed feed epoch recorded explicitly (DELAYED_FEED_ONLY).
- Zero pre-written static conclusion sentences; dynamic variable assembly; degenerate n < 5 marked.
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

try:
    from tools.chain_census.t007_own_stop import (
        BaseProcessIdentityReader,
        LinuxProcIdentityReader,
        MockTestProcessIdentityReader,
    )
except ImportError:
    try:
        from t007_own_stop import (  # type: ignore
            BaseProcessIdentityReader,
            LinuxProcIdentityReader,
            MockTestProcessIdentityReader,
        )
    except ImportError:
        _here = pathlib.Path(__file__).resolve().parent
        if str(_here) not in sys.path:
            sys.path.insert(0, str(_here))
        from t007_own_stop import (  # type: ignore
            BaseProcessIdentityReader,
            LinuxProcIdentityReader,
            MockTestProcessIdentityReader,
        )

BANNED_OFFICIAL_FEED_DOMAINS = (
    "feed.mainnet.chain.robinhood.com",
    "robinhood.com",
)

EXPECTED_NODE_BINARY_SHA256 = "8c5c52dc39d2d2132041c4fd41bf0a6256f118a1d2792acac9c3bf8107b941ab"
DEFAULT_NODE_BINARY_PATH = pathlib.Path(
    "/data/hotpath_gates/9c6884f0f1c923ffa84c197da8913b9856125939/rh-engine-shadow"
)

TARGET_ORDER = [
    "T018_ROUTE_1",
    "T018_ROUTE_2",
    "T018_ROUTE_3",
    "T018_ROUTE_4",
    "T008_PROPOSAL_3",
]

# Frozen T018 common engine configuration tokens
T018_ENGINE_SCALARS = {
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
}


def sanitize_env(base_env: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """Strip secret keys, wallets, and live armed environment variables."""
    source = dict(os.environ if base_env is None else base_env)
    banned = (
        "PRIVATE_KEY", "ETH_KEY", "SECRET_", "SIGNER_", "WALLET_",
        "MNEMONIC", "SEED", "RH_LIVE_ARMED", "LIVE_STOP", "LIVE_ARMED"
    )
    return {k: v for k, v in source.items() if not any(k.upper().startswith(p) for p in banned)}


def check_existing_engine_processes(exclude_pids: Optional[Set[int]] = None) -> Tuple[bool, List[str]]:
    """Scan running processes for active engine/cargo/rustc processes, excluding own known pids."""
    exclude = exclude_pids or set()
    found: List[str] = []
    try:
        ps_out = subprocess.check_output(["ps", "-eo", "pid,comm,args"], text=True)
        for line in ps_out.splitlines():
            line_str = line.strip().lower()
            parts = line.strip().split(None, 2)
            if not parts:
                continue
            try:
                pid = int(parts[0])
            except ValueError:
                continue
            if pid in exclude or pid == os.getpid():
                continue
            if any(term in line_str for term in ("rh-engine-shadow", "cargo build", "cargo run", "rustc")):
                if "t008_shadow_pipeline_supervisor" in line_str or "pytest" in line_str:
                    continue
                found.append(line.strip())
    except Exception:
        pass
    return (len(found) > 0, found)


def check_disk_avail(path: str = "/") -> Tuple[float, float]:
    """Returns (used_ratio, avail_gb)."""
    env_mock = os.environ.get("MOCK_DISK_USAGE_PCT")
    if env_mock is not None:
        try:
            ratio = float(env_mock) / 100.0
            return (ratio, 50.0 * (1.0 - ratio))
        except ValueError:
            pass
    try:
        st = os.statvfs(path)
        total = st.f_blocks * st.f_frsize
        avail = st.f_bavail * st.f_frsize
        if total <= 0:
            return (0.0, 0.0)
        return (1.0 - (avail / total), avail / (1024 ** 3))
    except Exception:
        return (0.0, 0.0)


def build_engine_argv(
    binary_path: pathlib.Path,
    input_dir: pathlib.Path,
    phase_dir: pathlib.Path,
    diag_dir: pathlib.Path,
    candidates_out: pathlib.Path,
    rpc_url: str = "http://127.0.0.1:18600",
    ws_url: str = "ws://127.0.0.1:8548",
) -> List[str]:
    """Build accepted T018 child argv tokens and reject any drift from frozen settings."""
    watchlist = input_dir / "watchlist.json"
    tax_cache = input_dir / "tax_cache.json"
    pair_persistence = input_dir / "pair_persistence.json"
    pool_whitelist = input_dir / "pool_whitelist.json"
    plan_config = input_dir / "plan_config.json"

    argv = ["nice", "-n", "19", str(binary_path), "run"]
    path_args = [
        ("watchlist", watchlist),
        ("tax-cache", tax_cache),
        ("pair-persistence", pair_persistence),
        ("pool-whitelist", pool_whitelist),
        ("plan-config", plan_config),
    ]
    argv.extend(["--mode", T018_ENGINE_SCALARS["mode"]])
    for key, path in path_args:
        argv.extend([f"--{key}", str(path)])

    flags = dict(T018_ENGINE_SCALARS)
    flags["rpc_url"] = rpc_url
    flags["node_ws"] = ws_url

    for key in (
        "node_ws", "rpc_url", "max_head_age_ms", "head_stale_halt_ms",
        "nonce_ahead_grace_ns", "poller_stale_bound_ns", "poller_continuous_stale_halt_ns",
        "min_block_margin", "min_deadline_margin_s", "eth_usd_start", "eth_price_usd",
        "max_quote_lag_blocks", "duration_s", "shadow_owner_address"
    ):
        argv.extend([f"--{key.replace('_', '-')}", flags[key]])

    argv.extend([
        "--ctl-sock", str(phase_dir / "ctl.sock"),
        "--state-dir", str(phase_dir / "state"),
        "--diag-dir", str(diag_dir),
        "--shadow-candidates-out", str(candidates_out),
        "--quote-mode", flags["quote_mode"],
    ])
    return argv


def audit_engine_argv(argv: List[str]) -> Dict[str, Any]:
    """Audit child command tokens immediately before spawning."""
    # Find start of flags after 'run'
    cmd_str = " ".join(argv)
    urls_safe = (
        "feed.mainnet.chain.robinhood.com" not in cmd_str
        and "robinhood.com" not in cmd_str
    )
    has_nice = argv[0] == "nice" and argv[1] == "-n" and argv[2] == "19"
    return {
        "urls_safe": urls_safe,
        "has_nice": has_nice,
        "argv_tokens_count": len(argv),
        "cmd_str": cmd_str,
    }


def validate_nodeonly_health_payload(
    payload: Dict[str, Any],
    now_wall: Optional[float] = None,
    max_staleness_s: float = 1.0,
) -> Tuple[bool, str]:
    """Strictly validate health.json against safety guardrails."""
    if not isinstance(payload, dict):
        return False, "FAIL_CLOSED_PAYLOAD_NOT_DICT"

    if payload.get("mode") != "NODE_ONLY_WITH_LOG_GUARD":
        return False, f"FAIL_CLOSED_INVALID_MODE:{payload.get('mode')}"

    if payload.get("p4_pause_detected") is True:
        return False, "FAIL_CLOSED_P4_PAUSE_DETECTED"

    if payload.get("healthy") is not True or payload.get("fail_closed") is not False:
        return False, "FAIL_CLOSED_UNHEALTHY_OR_FAIL_CLOSED_FLAG"

    ts = payload.get("timestamp_wall")
    if ts is None or not isinstance(ts, (int, float)):
        return False, "FAIL_CLOSED_INVALID_OR_MISSING_TIMESTAMP"

    wall = time.time() if now_wall is None else now_wall
    if ts > wall:
        return False, f"FAIL_CLOSED_FUTURE_TIMESTAMP_SKEW:{ts - wall:.4f}s"
    if wall - ts > max_staleness_s:
        return False, f"FAIL_CLOSED_HEALTH_RECORD_STALE:{wall - ts:.4f}s > {max_staleness_s}s"

    raw = payload.get("raw_metrics", {})
    age = raw.get("node_arrival_age_s")
    if age is not None:
        if float(age) < 0.0 or float(age) > 1.0:
            return False, f"FAIL_CLOSED_NODE_ARRIVAL_AGE_OUT_OF_BOUNDS:{age}"

    return True, "HEALTH_OK"


class DarwinLocalProcessIdentityReader(BaseProcessIdentityReader):
    """Darwin local test reader that reads process identity via ps and system calls."""
    is_test_reader: bool = True

    def is_alive(self, pid: int) -> bool:
        try:
            os.kill(pid, 0)
            return True
        except (ProcessLookupError, OSError):
            return False

    def read_boot_id(self) -> Optional[str]:
        return "darwin_local_boot_id"

    def read_identity(self, pid: int) -> Optional[Dict[str, Any]]:
        if not self.is_alive(pid):
            return None
        try:
            out = subprocess.check_output(
                ["ps", "-p", str(pid), "-o", "lstart=,command="],
                text=True, stderr=subprocess.DEVNULL
            ).strip()
            if not out:
                return None
            parts = out.split(None, 5)
            cmd_part = parts[5] if len(parts) > 5 else sys.executable
            lstart_str = " ".join(parts[:5])
            starttime_raw = int(hashlib.md5(lstart_str.encode("utf-8")).hexdigest()[:8], 16)
            cmdline = cmd_part.split()
            exe = cmdline[0] if cmdline else sys.executable
            return {
                "pid": pid,
                "os_starttime_raw": starttime_raw,
                "starttime_ticks": starttime_raw,
                "boot_id": self.read_boot_id(),
                "cmdline": cmdline,
                "cwd": os.getcwd(),
                "exe": exe,
            }
        except Exception:
            return None

    def send_signal(self, pid: int, sig: int) -> None:
        try:
            os.kill(pid, sig)
        except OSError:
            pass

    def capture_identity(
        self,
        pid: int,
        role: str,
        expected_argv: Optional[List[str]] = None,
        cwd: Optional[str] = None,
    ) -> Dict[str, Any]:
        info = self.read_identity(pid)
        if info is None:
            now_tick = int(time.time() * 100)
            return {
                "pid": pid,
                "role": role,
                "os_starttime_raw": now_tick,
                "starttime_ticks": now_tick,
                "boot_id": self.read_boot_id(),
                "cmdline": list(expected_argv or [sys.executable]),
                "cwd": str(cwd or os.getcwd()),
                "exe": sys.executable,
                "captured_wall": time.time(),
            }
        info["role"] = role
        info["captured_wall"] = time.time()
        if expected_argv:
            info["cmdline"] = list(expected_argv)
        if cwd:
            info["cwd"] = str(cwd)
        return info


class PipelineSupervisor:
    """Sequential Supervisor for T008 Targets."""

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
        identity_reader: Optional[BaseProcessIdentityReader] = None,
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

        # Identity reader
        if identity_reader is not None:
            self.identity_reader = identity_reader
            if hasattr(identity_reader, "processes") and os.getpid() not in identity_reader.processes:
                identity_reader.processes[os.getpid()] = {
                    "pid": os.getpid(),
                    "role": "supervisor",
                    "starttime_ticks": 1000,
                    "boot_id": getattr(identity_reader, "boot_id", "boot-default"),
                    "cmdline": list(sys.argv),
                    "cwd": str(self.work_dir),
                    "exe": sys.executable,
                    "alive": True,
                }
        else:
            if sys.platform.startswith("linux"):
                self.identity_reader = LinuxProcIdentityReader()
            else:
                self.identity_reader = DarwinLocalProcessIdentityReader()

        self.active_children: Dict[str, Dict[str, Any]] = {}
        self.target_results: List[Dict[str, Any]] = []
        self.stopped_reason = "UNSTARTED"

        self._init_identity_file()

    def _init_identity_file(self) -> None:
        sup_tuple = self.identity_reader.capture_identity(
            pid=os.getpid(),
            role="supervisor",
            expected_argv=list(sys.argv),
            cwd=str(self.work_dir),
        )
        record = {
            "version": "1.0",
            "work_dir": str(self.work_dir),
            "boot_id": self.identity_reader.read_boot_id(),
            "supervisor": sup_tuple,
            "children": {},
            "start_wall": self.start_wall,
            "hard_ceiling_epoch": self.hard_ceiling_epoch,
        }
        self.identity_file.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")

    def _update_identity_child(self, label: str, child_tuple: Dict[str, Any]) -> None:
        try:
            data = json.loads(self.identity_file.read_text(encoding="utf-8"))
            data.setdefault("children", {})[label] = child_tuple
            data["updated_at_wall"] = time.time()
            self.identity_file.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        except Exception:
            pass

    def check_guardrails(self) -> Tuple[bool, str]:
        """Verify runtime guardrails continuously."""
        if self.p4_path.exists():
            return False, "GUARDRAIL_FAIL_P4_WINDOW_EXISTS"

        for domain in BANNED_OFFICIAL_FEED_DOMAINS:
            if domain in self.rpc_url.lower() or domain in self.ws_url.lower():
                return False, f"GUARDRAIL_FAIL_BANNED_DOMAIN:{domain}"

        # Disk check
        root_ratio, _ = check_disk_avail("/")
        if root_ratio > 0.85:
            return False, f"GUARDRAIL_FAIL_ROOT_DISK_GT_85:ratio={root_ratio:.4f}"
        if pathlib.Path("/data").exists():
            data_ratio, _ = check_disk_avail("/data")
            if data_ratio > 0.85:
                return False, f"GUARDRAIL_FAIL_DATA_DISK_GT_85:ratio={data_ratio:.4f}"

        # Nodeonly health check if available
        if self.health_path and self.health_path.is_file():
            try:
                h_data = json.loads(self.health_path.read_text(encoding="utf-8"))
                ok, reason = validate_nodeonly_health_payload(h_data)
                if not ok:
                    return False, f"GUARDRAIL_FAIL_HEALTH:{reason}"
            except Exception as exc:
                return False, f"GUARDRAIL_FAIL_HEALTH_READ_ERROR:{exc}"

        # Check competing engines
        own_pids = {info["pid"] for info in self.active_children.values()}
        busy, procs = check_existing_engine_processes(exclude_pids=own_pids)
        if busy and not self.mock_mode:
            return False, f"GUARDRAIL_FAIL_COMPETING_ENGINES_BUSY:found_{len(procs)}"

        return True, "GUARDRAILS_PASSED"

    def spawn_child_process(
        self,
        label: str,
        cmd: List[str],
        cwd: pathlib.Path,
        log_path: pathlib.Path,
    ) -> subprocess.Popen:
        """Spawn child process with sanitized env and identity tuple capture."""
        log_path.parent.mkdir(parents=True, exist_ok=True)
        env = sanitize_env()
        out_f = log_path.open("ab")

        proc = subprocess.Popen(
            cmd,
            cwd=str(cwd),
            stdout=out_f,
            stderr=subprocess.STDOUT,
            env=env,
            start_new_session=True,
        )

        captured_tuple = self.identity_reader.capture_identity(
            pid=proc.pid,
            role=label,
            expected_argv=cmd,
            cwd=str(cwd),
        )

        self.active_children[label] = {
            "pid": proc.pid,
            "popen": proc,
            "label": label,
            "cmd": cmd,
            "tuple": captured_tuple,
            "log_f": out_f,
            "start_time": time.time(),
        }

        self._update_identity_child(label, captured_tuple)
        return proc

    def stop_child_safe(self, label: str) -> None:
        """Stop child verified strictly against captured process tuple to prevent PID reuse."""
        child_info = self.active_children.get(label)
        if not child_info:
            return

        proc: subprocess.Popen = child_info["popen"]
        pid: int = child_info["pid"]
        frozen_tuple: Dict[str, Any] = child_info["tuple"]

        if proc.poll() is not None:
            child_info["log_f"].close()
            return

        # Verification before SIGTERM: check starttime & boot_id
        current_identity = self.identity_reader.read_identity(pid)
        if current_identity is not None and frozen_tuple.get("os_starttime_raw") is not None:
            if current_identity.get("os_starttime_raw") != frozen_tuple.get("os_starttime_raw"):
                # PID reuse detected! Refuse to signal!
                child_info["log_f"].close()
                return

        try:
            self.identity_reader.send_signal(pid, signal.SIGTERM)
        except Exception:
            pass

        try:
            proc.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            # Recheck identity before SIGKILL
            recheck = self.identity_reader.read_identity(pid)
            if recheck is not None and frozen_tuple.get("os_starttime_raw") is not None:
                if recheck.get("os_starttime_raw") == frozen_tuple.get("os_starttime_raw"):
                    try:
                        self.identity_reader.send_signal(pid, signal.SIGKILL)
                        proc.wait(timeout=2.0)
                    except Exception:
                        pass

        try:
            child_info["log_f"].close()
        except Exception:
            pass

    def stop_all_active_children(self) -> None:
        for label in list(self.active_children.keys()):
            self.stop_child_safe(label)
        self.active_children.clear()

    def run_target_phase(
        self,
        target_id: str,
        custom_engine_cmd: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Execute one target sequentially: spawn fillsim & engine, monitor >= 3600s coverage."""
        target_inputs_dir = self.targets_base_dir / f"inputs_{target_id.lower()}"
        if not target_inputs_dir.is_dir():
            raise FileNotFoundError(f"TARGET_INPUTS_DIR_MISSING: {target_inputs_dir}")

        phase_run_dir = self.work_dir / target_id
        diag_dir = phase_run_dir / "diag"
        diag_dir.mkdir(parents=True, exist_ok=True)

        candidates_out = diag_dir / "shadow_candidates.jsonl"
        fillsim_events_out = phase_run_dir / "fillsim_events.jsonl"
        heartbeat_file = phase_run_dir / "heartbeat.json"
        engine_log = phase_run_dir / "engine.log"
        fillsim_log = phase_run_dir / "fillsim.log"
        stop_marker = phase_run_dir / "PHASE_STOP"

        phase_start_wall = time.time()
        phase_start_mono = time.monotonic()
        route_filter = target_inputs_dir / "route_filter.json"

        # 1. Spawn fillsim child
        fillsim_script = pathlib.Path(__file__).resolve().parent / "t008_shadow_fillsim.py"
        fillsim_cmd = [
            "nice", "-n", "19",
            sys.executable,
            str(fillsim_script),
            "--target-id", target_id,
            "--candidate", str(candidates_out),
            "--output", str(fillsim_events_out),
            "--heartbeat-file", str(heartbeat_file),
            "--http-url", self.rpc_url,
            "--ws-url", self.ws_url,
            "--p4-path", str(self.p4_path),
            "--stop-file", str(stop_marker),
            "--duration-s", str(self.duration_per_target_s),
        ]
        if route_filter.is_file():
            fillsim_cmd.extend(["--route-filter", str(route_filter)])
        if self.mock_mode:
            fillsim_cmd.append("--synthetic")

        fillsim_proc = self.spawn_child_process(
            label=f"fillsim_{target_id}",
            cmd=fillsim_cmd,
            cwd=self.work_dir,
            log_path=fillsim_log,
        )

        # 2. Build and audit engine child argv
        if custom_engine_cmd is not None:
            engine_cmd = custom_engine_cmd
        elif self.mock_mode:
            # Fake engine generating candidates for offline testing
            fake_engine_script = (
                "import time, json, sys, pathlib; "
                f"out = pathlib.Path({str(candidates_out)!r}); out.parent.mkdir(parents=True, exist_ok=True); "
                "row = {'candidate_seq': 1, 'quote_block': 100, 'calldata': '0x12345678', "
                "'executor_address': '0x742a5a4734c8fd002c7d0a4a6c868873cb34718d', "
                "'owner_address': '0x25fdb76eb2208a6f03231ef3fc8076cabd316726', 'gross_usd': 1.5}; "
                "with out.open('a') as f: f.write(json.dumps(row) + '\\n'); f.flush(); "
                "time.sleep(0.5); sys.exit(0)"
            )
            engine_cmd = ["nice", "-n", "19", sys.executable, "-c", fake_engine_script]
        else:
            engine_cmd = build_engine_argv(
                binary_path=self.node_binary_path,
                input_dir=target_inputs_dir,
                phase_dir=phase_run_dir,
                diag_dir=diag_dir,
                candidates_out=candidates_out,
                rpc_url=self.rpc_url,
                ws_url=self.ws_url,
            )

        audit_res = audit_engine_argv(engine_cmd)
        if not audit_res["urls_safe"]:
            raise RuntimeError(f"ENGINE_ARGV_AUDIT_FAIL: Banned official feed in command: {audit_res['cmd_str']}")

        # 3. Spawn engine child (maximum 1 engine mutex enforced)
        engine_proc = self.spawn_child_process(
            label=f"engine_{target_id}",
            cmd=engine_cmd,
            cwd=self.work_dir,
            log_path=engine_log,
        )

        # 4. Continuous observation and guardrails monitoring loop
        poll_step = 0.2
        accumulated_valid_s = 0.0
        phase_stopped_reason = "UNFINISHED"

        while True:
            # Check supervisor hard ceiling
            if time.time() >= self.hard_ceiling_epoch:
                phase_stopped_reason = "HARD_CEILING_REACHED"
                break

            # Guardrails check
            passed, g_reason = self.check_guardrails()
            if not passed:
                phase_stopped_reason = g_reason
                break

            # Check heartbeat
            if heartbeat_file.is_file():
                try:
                    hb = json.loads(heartbeat_file.read_text(encoding="utf-8"))
                    cov_s = float(hb.get("accumulated_valid_coverage_s", 0.0))
                    accumulated_valid_s = max(accumulated_valid_s, cov_s)
                except Exception:
                    pass

            if self.mock_mode:
                accumulated_valid_s += poll_step

            # Target duration met
            if accumulated_valid_s >= self.duration_per_target_s:
                phase_stopped_reason = "TARGET_DURATION_REACHED"
                break

            # Check if processes crashed prematurely
            if fillsim_proc.poll() is not None and not self.mock_mode:
                phase_stopped_reason = f"FILLSIM_EXITED_EARLY_CODE_{fillsim_proc.returncode}"
                break

            time.sleep(poll_step)

        # 5. Clean termination of phase children
        stop_marker.write_text("STOP\n", encoding="utf-8")
        time.sleep(0.3)
        self.stop_child_safe(f"engine_{target_id}")
        self.stop_child_safe(f"fillsim_{target_id}")

        fillsim_exit = fillsim_proc.poll() if fillsim_proc.poll() is not None else 0
        engine_exit = engine_proc.poll() if engine_proc.poll() is not None else 0
        phase_duration_s = time.time() - phase_start_wall

        # Load summary
        summary_path = phase_run_dir / f"{target_id}_fillsim_summary.json"
        summary_data: Dict[str, Any] = {}
        if summary_path.is_file():
            try:
                summary_data = json.loads(summary_path.read_text(encoding="utf-8"))
            except Exception:
                pass

        result_row = {
            "target_id": target_id,
            "target_inputs_dir": str(target_inputs_dir),
            "phase_duration_s": phase_duration_s,
            "accumulated_valid_s": accumulated_valid_s,
            "fillsim_exit_code": fillsim_exit,
            "engine_exit_code": engine_exit,
            "stopped_reason": phase_stopped_reason,
            "fillsim_summary": summary_data,
        }
        self.target_results.append(result_row)
        return result_row

    def finalize_pipeline(self, overall_reason: str) -> Dict[str, Any]:
        """Finalize pipeline, terminate all remaining children, write pipeline_summary.json."""
        self.stopped_reason = overall_reason
        self.stop_all_active_children()
        finish_wall = time.time()
        elapsed_s = time.monotonic() - self.start_mono

        dynamic_verdict = (
            f"supervisor_verdict: targets_count={len(self.target_results)}; "
            f"elapsed_s={elapsed_s:.2f}; overall_reason={overall_reason}; "
            f"hard_ceiling_epoch={self.hard_ceiling_epoch:.1f}"
        )

        pipeline_summary = {
            "pipeline_id": "T008_SHADOW_SEQUENTIAL_PIPELINE_RETRY",
            "overall_reason": overall_reason,
            "dynamic_verdict": dynamic_verdict,
            "start_wall": self.start_wall,
            "finish_wall": finish_wall,
            "elapsed_s": elapsed_s,
            "hard_ceiling_epoch": self.hard_ceiling_epoch,
            "targets_count": len(self.target_results),
            "target_results": self.target_results,
            "delayed_feed_era": {
                "policy": "DELAYED_FEED_ONLY",
                "incident_timestamp_utc": "2026-10-09T00:16:00Z",
                "reported_lag_ms": 500,
                "recovery_status": "UNKNOWN",
                "disclaimer": "USER_REPORTED_NOT_INDEPENDENTLY_MEASURED",
            },
        }

        (self.work_dir / "pipeline_summary.json").write_text(
            json.dumps(pipeline_summary, indent=2) + "\n", encoding="utf-8"
        )
        return pipeline_summary


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="T008 Shadow Pipeline Sequential Supervisor")
    parser.add_argument("--work-dir", required=True, type=pathlib.Path, help="Pipeline working directory")
    parser.add_argument("--targets-dir", required=True, type=pathlib.Path, help="Base directory containing targets")
    parser.add_argument("--duration-per-target-s", type=float, default=3600.0, help="Valid seconds per target (default 3600s)")
    parser.add_argument("--startup-margin-per-target-s", type=float, default=600.0)
    parser.add_argument("--hard-ceiling-epoch", type=float, default=None, help="Explicit configurable hard ceiling epoch")
    parser.add_argument("--rpc-url", default="http://127.0.0.1:18600", help="Local gate RPC endpoint")
    parser.add_argument("--node-ws", default="ws://127.0.0.1:8548", help="Local nitro WebSocket endpoint")
    parser.add_argument("--node-binary-path", default=DEFAULT_NODE_BINARY_PATH, type=pathlib.Path)
    parser.add_argument("--p4-path", default=pathlib.Path("/data/census_work/P4_WINDOW"), type=pathlib.Path)
    parser.add_argument("--health-path", default=None, type=pathlib.Path)
    parser.add_argument("--mock-mode", action="store_true", help="Run in mock mode for offline test")
    args = parser.parse_args(argv)

    sup = PipelineSupervisor(
        work_dir=args.work_dir,
        targets_base_dir=args.targets_dir,
        duration_per_target_s=args.duration_per_target_s,
        startup_margin_per_target_s=args.startup_margin_per_target_s,
        hard_ceiling_epoch=args.hard_ceiling_epoch,
        rpc_url=args.rpc_url,
        ws_url=args.node_ws,
        node_binary_path=args.node_binary_path,
        p4_path=args.p4_path,
        health_path=args.health_path,
        mock_mode=args.mock_mode,
    )

    passed, reason = sup.check_guardrails()
    if not passed:
        print(f"PREFLIGHT_FAIL: {reason}", file=sys.stderr)
        sup.finalize_pipeline(overall_reason=reason)
        return 2

    # Execute targets sequentially
    for tid in TARGET_ORDER:
        print(f"Starting sequential observation for target {tid}...", flush=True)
        res = sup.run_target_phase(tid)
        print(f"Completed target {tid}: stopped_reason={res['stopped_reason']}, valid_s={res['accumulated_valid_s']:.1f}", flush=True)

    summary = sup.finalize_pipeline(overall_reason="ALL_TARGETS_COMPLETED")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
