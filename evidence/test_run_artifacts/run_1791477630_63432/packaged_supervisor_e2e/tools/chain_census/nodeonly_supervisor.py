#!/usr/bin/env python3
"""nodeonly_supervisor.py: Bounded owner supervisor for node-only gate package.

Supervises three child processes under nice -n 19:
  1. log_guard (nodeonly_log_summary.py)
  2. observer (nodeonly_health_watch.py)
  3. gate (nodeonly_rpc_gate.py)

Enforces:
  - Strict bounded hard deadline (satisfying T009 >= 3h and T007 2x >= 60min, never exceeding 2026-10-09T00:30Z).
  - Preparation duration margin enforcement: window must accommodate full 3h collection + prep margin. Prep duration never masquerades as valid collection duration.
  - Source closure: explicit --docker-container or authorized log reader required. Unverified default nitro container rejected. Mock input strictly forbidden in production.
  - Strict pre-flight checks: root disk free > 15% (usage < 85%), P4_WINDOW absent, port 18600 available.
  - Read-only ps/ss feed zero verification: ps errors are not swallowed (yields UNKNOWN/failclosed); ps alone does not certify socket zeroing; no external DNS/feed probes.
  - True readiness verification: observer generates fresh (<=1.0s) healthy status AND gate port is actively bound and connectable.
  - Exact own supervisor PID lifecycle management; safe stop targets only own verified PID, never touches P4_WINDOW.
  - Immediate exit on P4_WINDOW without automatic resume.
  - Zero pre-written conclusions; all verdict reasons and state summaries assembled dynamically from variables.
"""
from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import os
import re
import shlex
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

HARD_CEILING_UTC_EPOCH = 1791505800.0  # 2026-10-09T00:30:00Z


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


def check_current_feed_zero(
    known_feed_ips: Optional[List[str]] = None,
    allow_external_attestation: bool = False,
    external_attestation_file: Optional[Path] = None,
    source_proof: Optional[Dict[str, Any]] = None,
    ss_use_sudo: bool = False,
) -> Tuple[bool, str, Dict[str, Any]]:
    """Checks that no processes on local node are directly connecting to official feed domain or IPs.

    Strict rules:
      - Does NOT swallow ps errors; ps failure yields UNKNOWN and failclosed.
      - ps domain matching alone does NOT certify official socket zeroing.
      - Provides read-only ps + ss existing IP segments + own path inspection.
      - Strictly forbids DNS / external feed active probing.
      - Without exact evidence, fails closed or requires verified external attestation. Never falsely reports zero.
    """
    banned_keywords = ("feed.mainnet.chain.robinhood.com", "delayed-feed.mainnet.chain.robinhood.com", "wss://feed.mainnet")
    offenders: List[str] = []
    details: Dict[str, Any] = {
        "ps_checked": False,
        "ss_checked": False,
        "ps_status": "UNCHECKED",
        "ss_status": "UNCHECKED",
        "offenders": [],
        "socket_matches": [],
        "attestation_used": False,
        "source_proof": source_proof,
        "known_feed_ips": known_feed_ips or [],
        "matched_socket_count": 0,
        "nitro_socket_count": 0,
        "nitro_config_reference_pids": [],
        "docker_container_evidence": [],
        "unknown_owner_count": 0,
    }

    # Empty/absent IP evidence cannot establish that all relevant sockets were checked.
    if not known_feed_ips or not isinstance(source_proof, dict):
        details["ps_status"] = "NOT_RUN_MISSING_IP_SOURCE_PROOF"
        return False, "UNKNOWN_FEED_IPS_OR_SOURCE_PROOF_MISSING_FAILCLOSED", details
    required_proof = ("source", "timestamp_utc", "scope", "command")
    if any(not isinstance(source_proof.get(k), str) or not source_proof[k].strip() for k in required_proof):
        details["ps_status"] = "NOT_RUN_INVALID_IP_SOURCE_PROOF"
        return False, "UNKNOWN_FEED_IP_SOURCE_PROOF_INVALID_FAILCLOSED", details
    if source_proof.get("known_feed_ips") != known_feed_ips:
        details["ss_status"] = "SOURCE_PROOF_IP_LIST_MISMATCH"
        return False, "UNKNOWN_FEED_IP_SOURCE_PROOF_MISMATCH_FAILCLOSED", details
    try:
        from datetime import datetime
        proof_time = datetime.fromisoformat(source_proof["timestamp_utc"].replace("Z", "+00:00"))
        if proof_time.tzinfo is None or proof_time.utcoffset().total_seconds() != 0:
            raise ValueError("timestamp must be UTC")
    except ValueError:
        details["ss_status"] = "SOURCE_PROOF_TIMESTAMP_INVALID"
        return False, "UNKNOWN_FEED_IP_SOURCE_PROOF_TIMESTAMP_INVALID_FAILCLOSED", details
    try:
        feed_networks = [ipaddress.ip_network(ip, strict=False) for ip in known_feed_ips]
        if not feed_networks:
            raise ValueError("empty")
    except (TypeError, ValueError):
        details["ss_status"] = "INVALID_KNOWN_FEED_IPS"
        return False, "UNKNOWN_KNOWN_FEED_IPS_INVALID_FAILCLOSED", details

    # 1. ps inspection
    try:
        p = subprocess.run(["ps", "-eo", "pid=,comm=,args="], capture_output=True, text=True, timeout=5)
        if p.returncode != 0:
            details["ps_status"] = f"PS_NONZERO_EXIT_{p.returncode}"
            return False, f"PS_COMMAND_FAILED_EXIT_{p.returncode}", details
        details["ps_checked"] = True
        details["ps_status"] = "OK"
        process_names: Dict[int, Tuple[str, str, List[str]]] = {}
        docker_config_candidates: Dict[int, List[str]] = {}
        for line in p.stdout.splitlines():
            fields = line.strip().split(None, 2)
            if len(fields) != 3:
                continue
            try:
                pid = int(fields[0])
                comm = fields[1].strip()
                argv = shlex.split(fields[2].strip())
                executable = os.path.basename(argv[0]) if argv else ""
                process_names[pid] = (comm, executable, argv)
            except ValueError:
                continue
            has_feed_reference = any(k in fields[2] for k in banned_keywords)
            # Nitro is the sole process allowed to carry its official feed endpoint
            # configuration. A lookalike comm, argv[0], or another process remains
            # a fail-closed offender; the socket ownership check below still applies.
            exact_nitro = comm == "nitro" and executable == "nitro"
            if has_feed_reference and exact_nitro:
                details["nitro_config_reference_pids"].append(pid)
            elif has_feed_reference:
                exact_docker_run = (
                    comm == "docker" and executable == "docker" and len(argv) >= 4
                    and argv[1] == "run" and any(argv[i:i+2] == ["--name", "nitro"] for i in range(2, len(argv)-1))
                )
                if exact_docker_run:
                    docker_config_candidates[pid] = argv
                else:
                    offenders.append(f"pid={pid} comm={comm} executable={executable} domain_reference_present=true")
        details["offenders"] = offenders
    except Exception as ex:
        details["ps_status"] = f"PS_EXEC_ERROR_{type(ex).__name__}"
        return False, f"PS_COMMAND_EXCEPTION_{type(ex).__name__}", details

    if offenders:
        return False, f"PS_BANNED_KEYWORD_FOUND_n={len(offenders)}", details

    # 2. ss / socket check for known feed IPs or ports (read-only, no DNS lookup)
    socket_error = False
    socket_matches: List[str] = []
    feed_socket_owner_pids: Set[int] = set()

    # This flag selects one fixed read-only command; callers cannot supply sudo arguments.
    ss_cmd = ["sudo", "-n", "ss", "-tanp"] if ss_use_sudo else ["ss", "-tanp"]
    details["ss_command"] = ss_cmd

    try:
        sp = subprocess.run(ss_cmd, capture_output=True, text=True, timeout=5)
        if sp.returncode != 0:
            details["ss_status"] = f"SOCKET_CMD_NONZERO_EXIT_{sp.returncode}"
            socket_error = True
        else:
            details["ss_checked"] = True
            details["ss_status"] = "OK"
            active_states = {"ESTAB", "SYN-SENT", "SYN_SENT", "CLOSE-WAIT", "CLOSE_WAIT"}
            endpoint_re = re.compile(r"(?:\[([^\]]+)\]|([^:\s]+)):(\d+)$")
            owner_re = re.compile(r"pid=(\d+)")
            for line in sp.stdout.splitlines():
                fields = line.split()
                if len(fields) < 5 or fields[0].upper() not in active_states:
                    continue
                peer = fields[4]
                m = endpoint_re.search(peer)
                if not m:
                    continue
                try:
                    peer_ip = ipaddress.ip_address(m.group(1) or m.group(2))
                except ValueError:
                    continue
                if not any(peer_ip.version == net.version and peer_ip in net for net in feed_networks):
                    continue
                owner = owner_re.search(line)
                if not owner:
                    details["unknown_owner_count"] += 1
                    socket_matches.append(f"state={fields[0]} peer={peer} owner=UNKNOWN")
                    continue
                pid = int(owner.group(1))
                feed_socket_owner_pids.add(pid)
                identity = process_names.get(pid)
                comm, executable = identity[:2] if identity is not None else ("UNKNOWN", "UNKNOWN")
                if comm != "nitro" or executable != "nitro":
                    offenders.append(f"pid={pid} comm={comm} executable={executable} peer={peer}")
                    socket_matches.append(f"state={fields[0]} peer={peer} owner_pid={pid} owner_comm={comm} owner_executable={executable}")
                else:
                    details["nitro_socket_count"] += 1
            details["matched_socket_count"] = len(socket_matches)
            details["socket_matches"] = socket_matches
    except Exception as ex:
        details["ss_status"] = f"SOCKET_CMD_ERROR_{type(ex).__name__}"
        socket_error = True

    # The host's docker CLI can retain the Nitro feed configuration in its argv
    # despite having no feed connection. Permit only the exact `docker run
    # --name nitro` process when read-only Docker metadata maps that name to the
    # exact Nitro PID observed in `ps`, and every known-feed socket owner is that
    # Nitro PID. Any lookup error, unknown owner, or mismatching socket fails closed.
    if docker_config_candidates:
        if len(docker_config_candidates) != 1 or not details["ss_checked"] or socket_error or details["unknown_owner_count"]:
            offenders.extend(f"pid={pid} docker_nitro_parent_evidence_unavailable=true" for pid in docker_config_candidates)
        else:
            docker_pid, docker_argv = next(iter(docker_config_candidates.items()))
            try:
                inspect = subprocess.run(
                    ["docker", "inspect", "--format", "{{.State.Pid}}", "nitro"],
                    capture_output=True, text=True, timeout=5,
                )
                inspected_nitro_pid = int(inspect.stdout.strip()) if inspect.returncode == 0 else -1
            except (OSError, subprocess.SubprocessError, ValueError):
                inspected_nitro_pid = -1
            nitro_identity = process_names.get(inspected_nitro_pid)
            exact_nitro_present = nitro_identity is not None and nitro_identity[0] == "nitro" and nitro_identity[1] == "nitro"
            all_known_sockets_nitro_owned = all(pid == inspected_nitro_pid for pid in feed_socket_owner_pids)
            docker_pid_has_known_socket = docker_pid in feed_socket_owner_pids
            if (
                inspected_nitro_pid > 0 and exact_nitro_present
                and all_known_sockets_nitro_owned and not docker_pid_has_known_socket
            ):
                details["docker_container_evidence"].append({
                    "docker_pid": docker_pid, "docker_comm": "docker", "docker_executable": "docker",
                    "argv_mode": docker_argv[1], "container_name": "nitro",
                    "inspected_nitro_pid": inspected_nitro_pid,
                    "known_feed_socket_owner_pids": sorted(feed_socket_owner_pids),
                    "docker_pid_has_known_feed_socket": False,
                })
            else:
                offenders.append(
                    f"pid={docker_pid} docker_nitro_identity_or_socket_proof_failed="
                    f"inspected_nitro_pid={inspected_nitro_pid} exact_nitro={exact_nitro_present} "
                    f"known_socket_owners={sorted(feed_socket_owner_pids)} docker_has_socket={docker_pid_has_known_socket}"
                )

    if offenders:
        details["offenders"] = offenders
        return False, f"NON_NITRO_OR_UNVERIFIED_FEED_SOCKET_OR_PROCESS_n={len(offenders)}", details
    if socket_matches and details["unknown_owner_count"]:
        details["socket_matches"] = socket_matches
        return False, f"UNKNOWN_FEED_SOCKET_OWNER_n={details['unknown_owner_count']}_FAILCLOSED", details

    if socket_error:
        if allow_external_attestation and external_attestation_file and external_attestation_file.exists():
            try:
                att_data = json.loads(external_attestation_file.read_text(encoding="utf-8"))
                if att_data.get("socket_feed_zero_verified") is True:
                    details["attestation_used"] = True
                    return True, "FEED_ZERO_VERIFIED_VIA_EXTERNAL_ATTESTATION", details
            except Exception:
                pass
        return False, "UNKNOWN_SOCKET_STATE_CANNOT_VERIFY_ZERO_FAILCLOSED", details

    details["socket_matches"] = socket_matches
    return True, f"FEED_ZERO_VERIFIED_NO_NON_NITRO_SOCKET_matches={len(socket_matches)}_nitro={details['nitro_socket_count']}", details


class Supervisor:
    def __init__(
        self,
        work_dir: Path,
        p4_path: Path,
        target_duration_s: float = 10800.0,
        prep_margin_s: float = 600.0,
        port: int = 18600,
        disk_check_path: str = "/",
        disk_min_avail_ratio: float = 0.15,
        hard_ceiling_epoch: Optional[float] = None,
        docker_container: Optional[str] = None,
        authorized_reader_file: Optional[str] = None,
        test_mode: bool = False,
        feed_source_proof: Optional[Dict[str, Any]] = None,
        known_feed_ips: Optional[List[str]] = None,
        ss_use_sudo: bool = False,
    ):
        self.work_dir = work_dir.resolve()
        self.p4_path = p4_path.resolve()
        self.target_duration_s = target_duration_s
        self.prep_margin_s = prep_margin_s
        self.port = port
        self.disk_check_path = disk_check_path
        self.disk_min_avail_ratio = disk_min_avail_ratio
        self.hard_ceiling_epoch = HARD_CEILING_UTC_EPOCH if hard_ceiling_epoch is None else hard_ceiling_epoch
        self.docker_container = docker_container
        self.authorized_reader_file = authorized_reader_file
        self.test_mode = test_mode
        self.feed_source_proof = feed_source_proof
        self.known_feed_ips = known_feed_ips
        self.ss_use_sudo = ss_use_sudo
        self.script_dir = Path(__file__).resolve().parent

        self.start_epoch = time.time()
        self.start_mono = time.monotonic()

        # Hard ceiling check with preparation margin
        remaining_to_ceiling = self.hard_ceiling_epoch - self.start_epoch
        required_total_s = self.target_duration_s + self.prep_margin_s
        if remaining_to_ceiling < required_total_s:
            raise RuntimeError(
                f"INSUFFICIENT_WINDOW_BEFORE_HARD_CEILING: remaining={remaining_to_ceiling:.1f}s < required={required_total_s:.1f}s "
                f"(duration={self.target_duration_s:.1f}s + prep_margin={self.prep_margin_s:.1f}s). "
                f"Hard ceiling {self.hard_ceiling_epoch:.1f} (2026-10-09T00:30:00Z) cannot be satisfied."
            )

        self.allowed_duration_s = min(self.target_duration_s, remaining_to_ceiling)
        self.deadline_epoch = self.start_epoch + self.allowed_duration_s
        self.deadline_mono = self.start_mono + self.allowed_duration_s

        # Explicit timing separation: preparation vs active collection
        self.prep_start_epoch = self.start_epoch
        self.prep_finish_epoch: Optional[float] = None
        self.prep_duration_s: Optional[float] = None
        self.active_collection_start_epoch: Optional[float] = None
        self.active_collection_duration_s: Optional[float] = None

        self.children: Dict[str, subprocess.Popen] = {}
        self.children_meta: Dict[str, Dict[str, Any]] = {}
        self.stopped = False
        self.exit_reason = "UNSTARTED"

        # Record own supervisor PID and launch metadata
        self.work_dir.mkdir(parents=True, exist_ok=True)
        sup_pid_record = {
            "supervisor_pid": os.getpid(),
            "cmd": sys.argv,
            "work_dir": str(self.work_dir),
            "started_epoch": self.start_epoch,
            "hard_ceiling_epoch": self.hard_ceiling_epoch,
            "target_duration_s": self.target_duration_s,
            "prep_margin_s": self.prep_margin_s,
        }
        (self.work_dir / "supervisor.pid.json").write_text(
            json.dumps(sup_pid_record, indent=2) + "\n", encoding="utf-8"
        )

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
            "supervisor_pid": os.getpid(),
            "started_epoch": self.start_epoch,
            "deadline_epoch": self.deadline_epoch,
            "allowed_duration_s": round(self.allowed_duration_s, 2),
            "prep_margin_s": self.prep_margin_s,
            "prep_duration_s": self.prep_duration_s,
            "active_collection_duration_s": self.active_collection_duration_s,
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

    def preflight_check(self, mock_log_file: Optional[str] = None) -> None:
        # P4 Window: strictly external read-only check
        if self.p4_path.exists():
            raise RuntimeError("PREFLIGHT_FAIL_P4_WINDOW_EXISTS")

        # Root disk threshold
        disk_ok, avail_ratio, usage_ratio = check_root_disk(self.disk_check_path, min_ratio=self.disk_min_avail_ratio)
        if not disk_ok:
            raise RuntimeError(
                f"PREFLIGHT_FAIL_ROOT_DISK_USAGE_EXCEEDED: usage={usage_ratio:.3f}>0.850, avail={avail_ratio:.3f}<=0.150"
            )

        # Port availability
        if not check_port_free("127.0.0.1", self.port):
            raise RuntimeError(f"PREFLIGHT_FAIL_PORT_BUSY_127.0.0.1:{self.port}")

        # Reject incomplete source/mode configuration before host process/socket inspection.
        if not self.test_mode:
            if mock_log_file:
                raise RuntimeError("PREFLIGHT_FAIL_MOCK_IN_PRODUCTION: Mock log input is strictly prohibited in production node run; requires --test-mode")
            if not self.docker_container and not self.authorized_reader_file:
                raise RuntimeError("PREFLIGHT_FAIL_NO_LOG_SOURCE: Explicit --docker-container or --authorized-reader-file must be provided; unverified default nitro container rejected.")

        # Official feed zero socket/process check
        feed_zero_ok, feed_reason, feed_details = check_current_feed_zero(
            known_feed_ips=self.known_feed_ips,
            source_proof=self.feed_source_proof,
            ss_use_sudo=self.ss_use_sudo,
        )
        if not feed_zero_ok:
            raise RuntimeError(f"PREFLIGHT_FAIL_FEED_NOT_ZERO_OR_UNKNOWN: reason={feed_reason}, details={feed_details}")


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

        self.preflight_check(mock_log_file=mock_log_file)

        env_extra = {}
        python_paths = [str(self.script_dir.parent.parent)]
        if py_deps:
            python_paths.append(py_deps)
        inherited = os.environ.get("PYTHONPATH")
        if inherited:
            python_paths.append(inherited)
        env_extra["PYTHONPATH"] = os.pathsep.join(python_paths)

        health_file = self.work_dir / "health.json"
        log_flags_file = self.work_dir / "node_log_flags.log"
        stats_file = self.work_dir / "gate_stats.jsonl"
        readiness_file = self.work_dir / "gate_readiness.json"

        try:
            # 1. Spawn log guard with explicit source arguments
            log_guard_cmd = [
                sys.executable,
                str(self.script_dir / "nodeonly_log_summary.py"),
                str(log_flags_file),
                str(int(self.allowed_duration_s)),
                "--p4-path",
                str(self.p4_path),
                "--disk-check-path",
                self.disk_check_path,
            ]
            if self.test_mode:
                log_guard_cmd.append("--test-mode")
            if mock_log_file and self.test_mode:
                log_guard_cmd += ["--mock-log-input", str(mock_log_file)]
            if self.docker_container:
                log_guard_cmd += ["--docker-container", str(self.docker_container)]
            if self.authorized_reader_file:
                log_guard_cmd += ["--authorized-reader-file", str(self.authorized_reader_file)]

            self.spawn("log_guard", log_guard_cmd, env_extra=env_extra)

            # 2. Spawn health observer
            obs_cmd = [
                sys.executable,
                str(self.script_dir / "nodeonly_health_watch.py"),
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
                "--disk-check-path",
                self.disk_check_path,
            ]
            self.spawn("observer", obs_cmd, env_extra=env_extra)

            # 3. Wait for real observer health readiness (up to 90s)
            start_wait = time.monotonic()
            healthy_observed = False
            last_health_status = "WAITING"
            while time.monotonic() - start_wait < 90.0:
                if self.p4_path.exists():
                    raise RuntimeError("P4_WINDOW_OBSERVED_DURING_INIT")
                if any(p.poll() is not None for p in self.children.values()):
                    exited = {k: p.poll() for k, p in self.children.items() if p.poll() is not None}
                    raise RuntimeError(f"HEALTH_CHILD_PREMATURE_EXIT_{exited}")

                if health_file.exists():
                    try:
                        h = json.loads(health_file.read_text(encoding="utf-8"))
                        last_health_status = h.get("status", "UNKNOWN")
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
                raise RuntimeError(f"HEALTH_START_TIMEOUT_NO_FRESH_HEALTH_WITHIN_90S_last_status={last_health_status}")

            # 4. Spawn RPC gate
            gate_cmd = [
                sys.executable,
                str(self.script_dir / "nodeonly_rpc_gate.py"),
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
                "--disk-check-path",
                self.disk_check_path,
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

            # Mark preparation complete, record exact prep duration vs active collection duration
            self.prep_finish_epoch = time.time()
            self.prep_duration_s = round(self.prep_finish_epoch - self.prep_start_epoch, 3)
            self.active_collection_start_epoch = self.prep_finish_epoch

            readiness_data = {
                "verified_epoch": time.time(),
                "prep_duration_s": self.prep_duration_s,
                "active_collection_start_epoch": self.active_collection_start_epoch,
                "gate_port": self.port,
                "gate_bound": True,
                "healthy_observed": True,
                "observer_health_snapshot": last_health_status,
            }
            readiness_file.write_text(json.dumps(readiness_data, indent=2) + "\n", encoding="utf-8")
            self.exit_reason = "RUNNING"

            # 6. Main supervision loop until deadline
            while time.monotonic() < self.deadline_mono and not self.stopped:
                if self.p4_path.exists():
                    self.exit_reason = "P4_WINDOW_DETECTED"
                    (self.work_dir / "P4_SEEN").write_text("P4_WINDOW observed; stopping\n", encoding="utf-8")
                    break

                disk_ok, avail_ratio, usage_ratio = check_root_disk(
                    self.disk_check_path, min_ratio=self.disk_min_avail_ratio
                )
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
            elapsed_total_s = finished_epoch - self.start_epoch
            final_p4_present = self.p4_path.exists()

            if self.active_collection_start_epoch is not None:
                self.active_collection_duration_s = max(0.0, round(finished_epoch - self.active_collection_start_epoch, 2))
            else:
                self.active_collection_duration_s = 0.0

            final_record = {
                "supervisor_pid": os.getpid(),
                "started_epoch": self.start_epoch,
                "finished_epoch": finished_epoch,
                "elapsed_total_s": round(elapsed_total_s, 2),
                "prep_duration_s": self.prep_duration_s,
                "active_collection_duration_s": self.active_collection_duration_s,
                "duration_measurement_discipline": "PREP_TIME_NEVER_MASQUERADES_AS_COLLECTION_TIME",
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
    p.add_argument("--disk-check-path", default="/", help="Filesystem path for disk health checks")
    p.add_argument("--duration-s", type=float, default=10800.0, help="Target duration in seconds (default 3h)")
    p.add_argument("--prep-margin-s", type=float, default=600.0, help="Preparation margin seconds (default 600s)")
    p.add_argument("--purepy-deps", default=None, help="Optional PYTHONPATH for dependencies")
    p.add_argument("--mock-log-file", default=None, help="Optional mock log file for testing (requires --test-mode)")
    p.add_argument("--docker-container", default=None, help="Explicit docker container name to inspect")
    p.add_argument("--authorized-reader-file", default=None, help="Authorized log reader file channel")
    p.add_argument("--feed-source-proof", required=False, help="JSON containing source, timestamp_utc, scope, command, and known_feed_ips")
    p.add_argument("--ss-use-sudo", action="store_true", help="Use only the fixed read-only argv: sudo -n ss -tanp")
    p.add_argument("--test-mode", action="store_true", help="Explicit flag required when running test mode")
    p.add_argument("--stop", action="store_true", help="Trigger safe target stop for supervisor in --work-dir")
    return p.parse_args()


def main() -> int:
    args = parse_args()
    if args.stop:
        from tools.chain_census.nodeonly_stop import verify_and_stop_supervisor
        success, reason, _ = verify_and_stop_supervisor(Path(args.work_dir))
        sys.stdout.write(f"safe_stop_success={success}; reason={reason}\n")
        return 0 if success else 1

    feed_source_proof = json.loads(Path(args.feed_source_proof).read_text(encoding="utf-8")) if args.feed_source_proof else None
    sup = Supervisor(
        work_dir=Path(args.work_dir),
        p4_path=Path(args.p4_path),
        target_duration_s=args.duration_s,
        prep_margin_s=args.prep_margin_s,
        port=args.port,
        disk_check_path=args.disk_check_path,
        docker_container=args.docker_container,
        authorized_reader_file=args.authorized_reader_file,
        test_mode=args.test_mode,
        feed_source_proof=feed_source_proof,
        known_feed_ips=(feed_source_proof.get("known_feed_ips") if feed_source_proof else None),
        ss_use_sudo=args.ss_use_sudo,
    )
    return sup.run(
        node_ws=args.node_ws,
        upstream_rpc=args.upstream_rpc,
        py_deps=args.purepy_deps,
        mock_log_file=args.mock_log_file,
    )


if __name__ == "__main__":
    sys.exit(main())
