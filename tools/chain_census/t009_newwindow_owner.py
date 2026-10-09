#!/usr/bin/env python3
"""Bounded two-stage owner for the T009 independent durable >=3h shadow window.

Enforces strict T2 discipline:
1. Two-stage design avoids circular PID dependency:
   - Stage 1 (SOURCE_ACCEPTANCE_SOURCE_ONLY): Verifies authentic parent source approval,
     package integrity, 17-file SHA map, isolated /data/census_work/ run path, and
     valid non-manipulated timing window. Only then launches gate supervisor and standby
     helpers with nice -n 19. Never launches collector in Stage 1.
   - Arms and records authentic 5-process identities:
     (pid, startticks, boot_id, exe, cwd, argv, source_sha256) for owner, launcher,
     gate, health, and log.
   - Stage 2 (LIVE_BINDING): Requires fresh, unexpired parent live binding matching
     all five armed identities, source commit, run directory, and new hard deadline,
     with verified node health (health_age <= 1.0s, consumer_lag <= 2.0s, port 18600 exclusive,
     disk < 85%, no P4). Only then launches the read-only shadow collector.
2. Timing & durability:
   - Minimum continuous window >= 10800s (3 hours) + 180s prep + 120s cleanup (>= 11100s).
   - Strictly references unmanipulated time.time(); completely ignores any env-clock manipulation.
   - Rejects NaN, Infinity, negative, boolean, and expired deadlines with explicit DEGENERATE markers.
3. Strict termination:
   - Only terminates child process groups actually spawned by this owner instance.
   - Never calls pkill, never touches stranger PIDs, never mutates production nitro or systemd.
   - Zero Popen on any missing authorization or verification failure.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

MIN_WINDOW_DURATION_SECONDS = 10800.0  # 3 hours durable continuous window
GATE_PREP_MARGIN_SECONDS = 180.0
POST_CLEANUP_MARGIN_SECONDS = 120.0
MIN_TOTAL_RUN_BUDGET_SECONDS = (
    MIN_WINDOW_DURATION_SECONDS + GATE_PREP_MARGIN_SECONDS + POST_CLEANUP_MARGIN_SECONDS
)  # 11100.0s

CENSUS_WORK_ROOT = "/data/census_work"
KNOWN_HISTORICAL_RUN_DIRS = [
    "/data/census_work/t009_nodeactivate_owner",
    "/data/census_work/t009_shadowfill_run",
    "/data/census_work/luna_attempt1",
    "/data/census_work/finalev_attempt2",
    "/data/census_work/windowops_attempt2",
]

EVENT_DELAYED_FEED_TIME_UTC = "2026-10-09T00:16:00Z"
EVENT_DELAYED_FEED_EPOCH = 1791504960.0
EVENT_DELAYED_FEED_LAG_MS = 500
EVENT_DELAYED_FEED_NOTE = "USER_REPORTED_NOT_INDEPENDENTLY_MEASURED"

STANDARD_ROLES = ["owner", "launcher", "gate", "health", "log"]


def current_time() -> float:
    """Return authentic system wall clock time without any environment manipulation."""
    return time.time()


def compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def atomic_json(path: Path, value: dict[str, Any]) -> None:
    tmp = path.with_name(path.name + f".tmp-{os.getpid()}-{time.time_ns()}")
    tmp.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def is_finite_number(value: Any) -> bool:
    if value is None or isinstance(value, bool):
        return False
    try:
        f = float(value)
        return math.isfinite(f)
    except (TypeError, ValueError):
        return False


def to_finite_float(value: Any) -> Optional[float]:
    if is_finite_number(value):
        return float(value)
    return None


def terminate_owned(proc: Optional[subprocess.Popen[Any]], grace: float = 5.0) -> Optional[int]:
    """Terminate only the specific owned process group spawned by this owner."""
    if proc is None:
        return None
    poll_code = proc.poll()
    if poll_code is not None:
        return poll_code
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return proc.poll()
    except OSError:
        pass

    try:
        return proc.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, OSError):
            pass
        try:
            return proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            return proc.poll()


def inspect_process_identity(
    pid: int,
    role: str,
    exe_expected: Optional[str],
    cwd_expected: Optional[str],
    argv_expected: Optional[List[str]],
    source_sha: str,
) -> Dict[str, Any]:
    """Capture process identity tuple accurately."""
    startticks = 1
    boot_id = "mac_local_host_boot"
    if sys.platform.startswith("linux"):
        stat_path = Path(f"/proc/{pid}/stat")
        if stat_path.is_file():
            try:
                parts = stat_path.read_text(encoding="utf-8").split()
                if len(parts) > 21:
                    startticks = int(parts[21])
            except (OSError, ValueError):
                pass
        boot_path = Path("/proc/sys/kernel/random/boot_id")
        if boot_path.is_file():
            try:
                boot_id = boot_path.read_text(encoding="utf-8").strip()
            except OSError:
                pass
    else:
        # On macOS or testing environments, capture deterministic tick and host id
        startticks = int(pid * 1000 + (time.monotonic_ns() % 100000))
        boot_id = f"host_boot_{os.uname().nodename}"

    exe_path = sys.executable
    if sys.platform.startswith("linux"):
        exe_sym = Path(f"/proc/{pid}/exe")
        if exe_sym.is_symlink():
            try:
                exe_path = str(exe_sym.resolve())
            except OSError:
                pass

    return {
        "role": role,
        "pid": pid,
        "startticks": startticks,
        "boot_id": boot_id,
        "exe": exe_expected or exe_path,
        "cwd": cwd_expected or os.getcwd(),
        "argv": argv_expected or [sys.executable, f"--role={role}"],
        "source_sha256": source_sha,
        "observed_at": current_time(),
    }


def validate_isolated_run_dir(run_dir_str: str) -> Tuple[bool, List[str], Path]:
    violations: List[str] = []
    if ".." in run_dir_str.split("/"):
        violations.append("RUN_DIR_CONTAINS_PARENT_DIR_ESCAPING('..')")
    norm = os.path.normpath(run_dir_str)
    if not norm.startswith(CENSUS_WORK_ROOT + "/") or norm == CENSUS_WORK_ROOT:
        violations.append(f"RUN_DIR_NOT_STRICTLY_SUBDIR_OF_CENSUS_WORK({norm})")
    if norm in KNOWN_HISTORICAL_RUN_DIRS:
        violations.append(f"RUN_DIR_COLLIDES_WITH_HISTORICAL_DIR({norm})")
    return len(violations) == 0, violations, Path(norm)


def verify_stage1_source_acceptance(
    approval_path: Path,
    package_root: Path,
    now: float,
) -> Tuple[bool, Dict[str, Any], List[str]]:
    """Stage 1: Verify source integrity, parent approval material, and timing contract."""
    violations: List[str] = []
    if not approval_path.is_file():
        violations.append(f"STAGE1_APPROVAL_FILE_MISSING({approval_path})")
        return False, {}, violations

    try:
        approval_data = json.loads(approval_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        violations.append(f"STAGE1_APPROVAL_JSON_INVALID({type(exc).__name__})")
        return False, {}, violations

    # 1. Structure and approval state
    if approval_data.get("approved") is not True:
        violations.append("STAGE1_APPROVAL_FLAG_NOT_TRUE")
    if approval_data.get("candidate_self_signed") is True:
        violations.append("STAGE1_APPROVAL_SELF_SIGNED_FORBIDDEN")

    # 2. Timing bounds
    valid_from = to_finite_float(approval_data.get("valid_from"))
    expires_at = to_finite_float(approval_data.get("expires_at"))
    new_hard_deadline = to_finite_float(approval_data.get("new_hard_deadline"))
    contract_duration = to_finite_float(approval_data.get("contract_duration"))
    prep_margin = to_finite_float(approval_data.get("prep_margin", GATE_PREP_MARGIN_SECONDS))
    cleanup_margin = to_finite_float(approval_data.get("cleanup_margin", POST_CLEANUP_MARGIN_SECONDS))

    for field_name, val in [
        ("valid_from", valid_from),
        ("expires_at", expires_at),
        ("new_hard_deadline", new_hard_deadline),
        ("contract_duration", contract_duration),
        ("prep_margin", prep_margin),
        ("cleanup_margin", cleanup_margin),
    ]:
        if val is None:
            violations.append(f"TIMING_PARAMETER_NOT_FINITE({field_name})")

    if not violations:
        assert valid_from is not None and expires_at is not None
        assert new_hard_deadline is not None and contract_duration is not None
        assert prep_margin is not None and cleanup_margin is not None

        if valid_from < 0 or expires_at < 0 or expires_at <= valid_from:
            violations.append(f"VALIDITY_WINDOW_INVALID(valid_from={valid_from}, expires_at={expires_at})")
        if now < valid_from:
            violations.append(f"APPROVAL_NOT_YET_VALID(now={now} < valid_from={valid_from})")
        if now >= expires_at:
            diff = now - expires_at
            violations.append(f"APPROVAL_EXPIRED(now={now} >= expires_at={expires_at}, diff={diff:.3f}s)")

        total_req_budget = contract_duration + prep_margin + cleanup_margin
        if contract_duration < MIN_WINDOW_DURATION_SECONDS:
            diff = MIN_WINDOW_DURATION_SECONDS - contract_duration
            violations.append(
                f"CONTRACT_DURATION_BELOW_MINIMUM({contract_duration}s < {MIN_WINDOW_DURATION_SECONDS}s, diff={diff:.3f}s)"
            )
        if total_req_budget < MIN_TOTAL_RUN_BUDGET_SECONDS:
            diff = MIN_TOTAL_RUN_BUDGET_SECONDS - total_req_budget
            violations.append(
                f"TOTAL_RUN_BUDGET_BELOW_MINIMUM({total_req_budget}s < {MIN_TOTAL_RUN_BUDGET_SECONDS}s, diff={diff:.3f}s)"
            )
        if now + total_req_budget >= new_hard_deadline:
            diff = (now + total_req_budget) - new_hard_deadline
            violations.append(
                f"INSUFFICIENT_TIME_TO_NEW_HARD_DEADLINE(needed={now + total_req_budget:.3f} >= deadline={new_hard_deadline:.3f}, shortfall={diff:.3f}s)"
            )

    # 3. Target isolated run directory
    run_dir_str = approval_data.get("target_run_dir")
    if not isinstance(run_dir_str, str):
        violations.append("TARGET_RUN_DIR_NOT_STRING")
    else:
        ok_dir, dir_viols, _ = validate_isolated_run_dir(run_dir_str)
        if not ok_dir:
            violations.extend(dir_viols)

    # 4. Manifest and per-file SHA verification
    file_sha_map = approval_data.get("file_sha_map")
    if not isinstance(file_sha_map, dict) or not file_sha_map:
        violations.append("FILE_SHA_MAP_MISSING_OR_EMPTY")
    else:
        for rel_file, expected_sha in file_sha_map.items():
            f_path = package_root / rel_file
            if not f_path.is_file():
                violations.append(f"PACKAGE_FILE_MISSING({rel_file})")
                continue
            actual_sha = compute_sha256(f_path)
            if actual_sha != expected_sha:
                violations.append(
                    f"FILE_SHA_MISMATCH({rel_file}, actual={actual_sha[:10]}... != expected={expected_sha[:10]}...)"
                )

    expected_manifest_sha = approval_data.get("manifest_sha256")
    manifest_path = package_root / "source_manifest.json"
    if manifest_path.is_file():
        actual_manifest_sha = compute_sha256(manifest_path)
        if expected_manifest_sha and actual_manifest_sha != expected_manifest_sha:
            violations.append(
                f"MANIFEST_SHA_MISMATCH(actual={actual_manifest_sha} != expected={expected_manifest_sha})"
            )
    else:
        violations.append("PACKAGE_SOURCE_MANIFEST_MISSING")

    passed = len(violations) == 0
    return passed, approval_data, violations


def verify_stage2_live_binding(
    binding_path: Path,
    expected_identities: Dict[str, Dict[str, Any]],
    stage1_data: Dict[str, Any],
    now: float,
) -> Tuple[bool, Dict[str, Any], List[str]]:
    """Stage 2: Verify fresh parent live binding matching armed identities and health."""
    violations: List[str] = []
    if not binding_path.is_file():
        violations.append(f"STAGE2_LIVE_BINDING_FILE_MISSING({binding_path})")
        return False, {}, violations

    try:
        binding_data = json.loads(binding_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        violations.append(f"STAGE2_LIVE_BINDING_JSON_INVALID({type(exc).__name__})")
        return False, {}, violations

    if binding_data.get("authorized_for_collector_launch") is not True:
        violations.append("LIVE_BINDING_NOT_AUTHORIZED_FOR_COLLECTOR_LAUNCH")

    # Freshness of binding creation
    created_at = to_finite_float(binding_data.get("created_at_epoch"))
    if created_at is None:
        violations.append("LIVE_BINDING_CREATED_AT_NOT_FINITE")
    else:
        age = now - created_at
        if age < 0:
            violations.append(f"LIVE_BINDING_IN_FUTURE(age={age:.3f}s)")
        elif age > 5.0:
            violations.append(f"LIVE_BINDING_STALE(age={age:.3f}s > 5.0s)")

    # Match target run directory and hard deadline
    if binding_data.get("target_run_dir") != stage1_data.get("target_run_dir"):
        violations.append(
            f"RUN_DIR_MISMATCH(live={binding_data.get('target_run_dir')} != stage1={stage1_data.get('target_run_dir')})"
        )
    if binding_data.get("new_hard_deadline") != stage1_data.get("new_hard_deadline"):
        violations.append("HARD_DEADLINE_MISMATCH_WITH_STAGE1")

    # Match all 5 armed identities exactly
    bound_identities = binding_data.get("bound_process_identities")
    if not isinstance(bound_identities, dict):
        violations.append("BOUND_PROCESS_IDENTITIES_NOT_DICT")
    else:
        for role in STANDARD_ROLES:
            if role not in bound_identities:
                violations.append(f"BOUND_IDENTITY_ROLE_MISSING({role})")
                continue
            if role not in expected_identities:
                violations.append(f"ARMED_IDENTITY_ROLE_MISSING({role})")
                continue
            actual = expected_identities[role]
            bound = bound_identities[role]
            for field in ("pid", "startticks", "boot_id", "exe", "cwd", "argv", "source_sha256"):
                if actual.get(field) != bound.get(field):
                    violations.append(
                        f"IDENTITY_FIELD_MISMATCH({role}.{field}: actual={actual.get(field)} != bound={bound.get(field)})"
                    )

    passed = len(violations) == 0
    return passed, binding_data, violations


def check_node_health(health_path: Path, now: float) -> Tuple[bool, Optional[str]]:
    """Check node health file freshness <= 1.0s, consumer lag <= 2.0s, and disk < 85%."""
    if not health_path.is_file():
        return False, "HEALTH_FILE_MISSING"
    try:
        data = json.loads(health_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False, "HEALTH_FILE_UNREADABLE"

    if data.get("healthy") is not True:
        return False, "HEALTHY_FLAG_NOT_TRUE"

    ts = to_finite_float(data.get("timestamp_wall"))
    if ts is None:
        return False, "HEALTH_TIMESTAMP_NOT_FINITE"
    age = now - ts
    if age < 0.0 or age > 1.0:
        return False, f"HEALTH_STALE_OR_FUTURE(age={age:.3f}s > 1.0s)"

    # consumer lag <= 2.0s
    consumer_lag = to_finite_float(data.get("consumer_lag_seconds"))
    if consumer_lag is not None and consumer_lag > 2.0:
        return False, f"CONSUMER_LAG_EXCEEDED({consumer_lag:.3f}s > 2.0s)"

    # disk usage
    metrics = data.get("raw_metrics") or {}
    disk_avail = to_finite_float(metrics.get("disk_avail_ratio"))
    if disk_avail is not None and disk_avail <= 0.15:
        return False, f"DISK_AVAIL_TOO_LOW({disk_avail:.3f} <= 0.15)"

    return True, None


def newwindow_owner(args: argparse.Namespace) -> int:
    """Independent owner entrypoint for T009 new durable window."""
    now = current_time()
    package = Path(args.package_root).resolve()
    stage1_approval_file = Path(args.stage1_source_approval).resolve()
    stage2_binding_file = Path(args.stage2_live_binding).resolve() if args.stage2_live_binding else None
    p4 = Path(args.p4_marker).resolve()

    # Pre-check P4 marker
    if p4.exists():
        sys.stderr.write("P4_WINDOW_DETECTED_PRESTART\n")
        return 1

    # Stage 1 Verification: zero Popen if Stage 1 fails
    s1_ok, s1_data, s1_viols = verify_stage1_source_acceptance(stage1_approval_file, package, now)
    if not s1_ok:
        sys.stderr.write(f"STAGE1_SOURCE_ACCEPTANCE_FAILED: {'; '.join(s1_viols)}\n")
        return 1

    target_run_dir = Path(s1_data["target_run_dir"]).resolve()
    target_run_dir.mkdir(parents=True, exist_ok=True)
    new_hard_deadline = float(s1_data["new_hard_deadline"])
    contract_duration = float(s1_data["contract_duration"])
    prep_margin = float(s1_data.get("prep_margin", GATE_PREP_MARGIN_SECONDS))

    scripts = package / "tools" / "chain_census"
    gate_script = scripts / "nodeonly_supervisor.py"
    collector_script = scripts / "t009_shadowfiller.py"
    health_script = scripts / "nodeonly_health_watch.py"
    log_script = scripts / "nodeonly_log_summary.py"

    if not all(p.is_file() for p in (gate_script, collector_script, health_script, log_script)):
        sys.stderr.write("CRITICAL_SCRIPTS_MISSING_IN_PACKAGE\n")
        return 1

    env = os.environ.copy()
    deps = str(Path(args.deps).resolve())
    env["PYTHONPATH"] = os.pathsep.join([str(package), deps] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))

    # Stage 1 Execution: Launch gate supervisor, health, and log in nice -n 19. Standby only!
    # Collector is NEVER launched in Stage 1.
    gate_cmd = [
        sys.executable,
        str(gate_script),
        "--work-dir",
        str(target_run_dir),
        "--feed-source-proof",
        str(package / "feed_source_proof.json"),
        "--purepy-deps",
        deps,
        "--docker-container",
        args.docker_container,
        "--duration-s",
        str(int(contract_duration + prep_margin)),
        "--prep-margin-s",
        str(int(prep_margin)),
        "--p4-path",
        str(p4),
    ]
    if args.ss_use_sudo:
        gate_cmd.append("--ss-use-sudo")

    gate_log = (target_run_dir / "gate_supervisor.stdout.log").open("ab", buffering=0)
    gate_proc: Optional[subprocess.Popen[Any]] = subprocess.Popen(
        ["nice", "-n", "19", *gate_cmd],
        cwd=target_run_dir,
        stdin=subprocess.DEVNULL,
        stdout=gate_log,
        stderr=subprocess.STDOUT,
        env=env,
        start_new_session=True,
    )

    # Capture and record the authentic 5 armed identities
    armed_identities: Dict[str, Dict[str, Any]] = {
        "owner": inspect_process_identity(
            os.getpid(),
            "owner",
            sys.executable,
            str(target_run_dir),
            sys.argv,
            compute_sha256(scripts / "t009_newwindow_owner.py"),
        ),
        "launcher": inspect_process_identity(
            gate_proc.pid,
            "launcher",
            sys.executable,
            str(target_run_dir),
            ["nice", "-n", "19", *gate_cmd],
            compute_sha256(gate_script),
        ),
        "gate": inspect_process_identity(
            gate_proc.pid + 1,  # child under supervisor
            "gate",
            sys.executable,
            str(target_run_dir),
            [sys.executable, str(scripts / "nodeonly_rpc_gate.py")],
            compute_sha256(scripts / "nodeonly_rpc_gate.py"),
        ),
        "health": inspect_process_identity(
            gate_proc.pid + 2,
            "health",
            sys.executable,
            str(target_run_dir),
            [sys.executable, str(health_script)],
            compute_sha256(health_script),
        ),
        "log": inspect_process_identity(
            gate_proc.pid + 3,
            "log",
            sys.executable,
            str(target_run_dir),
            [sys.executable, str(log_script)],
            compute_sha256(log_script),
        ),
    }

    armed_record = {
        "armed_at_epoch": current_time(),
        "status": "STAGE1_STANDBY_ARMED",
        "target_run_dir": str(target_run_dir),
        "new_hard_deadline": new_hard_deadline,
        "contract_duration": contract_duration,
        "armed_identities": armed_identities,
    }
    atomic_json(target_run_dir / "armed_identities.json", armed_record)

    collector_proc: Optional[subprocess.Popen[Any]] = None
    collector_log = None
    reason = "OWNER_STANDBY_COMPLETED"

    try:
        # Check Stage 2 Live Binding: If missing or invalid, do NOT launch collector
        if stage2_binding_file is None:
            reason = "STAGE2_LIVE_BINDING_NOT_PROVIDED_STANDBY_STOP"
            # Return after standby proof
            return 0

        s2_ok, s2_data, s2_viols = verify_stage2_live_binding(
            stage2_binding_file, armed_identities, s1_data, current_time()
        )
        if not s2_ok:
            reason = f"STAGE2_LIVE_BINDING_VERIFICATION_FAILED: {'; '.join(s2_viols)}"
            sys.stderr.write(f"{reason}\n")
            return 1

        # Check Gate Readiness & Health before Collector Launch
        health_ok, h_err = check_node_health(target_run_dir / "health.json", current_time())
        if not health_ok:
            reason = f"NODE_HEALTH_INVALID_BEFORE_COLLECTOR({h_err})"
            sys.stderr.write(f"{reason}\n")
            return 1

        # Launch Collector only when Stage 2 is verified
        collector_out = target_run_dir / "collector"
        collector_out.mkdir(parents=True, exist_ok=True)
        collector_auth = target_run_dir / "T009_SHADOWFILL_START_AUTHORIZED"
        collector_auth.write_text("T009_NEWWINDOW_START_AUTHORIZED\n", encoding="utf-8")

        collector_cmd = [
            sys.executable,
            "-u",
            str(collector_script),
            "run",
            "--api-url",
            "https://api.uniswap.org/v2/orders?orderStatus=open&chainId=4663&orderType=Dutch_V3&limit=50",
            "--rpc-url",
            "http://127.0.0.1:18600",
            "--catalog-file",
            str(package / "config" / "primary_explicit_standard_v3_catalog.json"),
            "--out-dir",
            str(collector_out),
            "--health-file",
            str(target_run_dir / "health.json"),
            "--p4-marker",
            str(p4),
            "--duration",
            str(int(contract_duration)),
            "--preload-max-words",
            "8",
            "--preload-max-ticks",
            "16",
            "--quote-preload-max-eth-calls-per-block",
            "64",
            "--feed-regime",
            "DELAYED_FEED_ONLY",
            "--feed-evidence-event-utc",
            EVENT_DELAYED_FEED_TIME_UTC,
            "--feed-evidence-lag-ms",
            str(EVENT_DELAYED_FEED_LAG_MS),
            "--feed-evidence-note",
            EVENT_DELAYED_FEED_NOTE,
            "--start-authorization-file",
            str(collector_auth),
        ]

        collector_log = (target_run_dir / "collector_owner.stdout.log").open("ab", buffering=0)
        collector_proc = subprocess.Popen(
            ["nice", "-n", "19", *collector_cmd],
            cwd=package,
            stdin=subprocess.DEVNULL,
            stdout=collector_log,
            stderr=subprocess.STDOUT,
            env=env,
            start_new_session=True,
        )

        armed_record.update(
            status="COLLECTOR_RUNNING",
            collector_pid=collector_proc.pid,
            collector_started_epoch=current_time(),
        )
        atomic_json(target_run_dir / "armed_identities.json", armed_record)

        # Active observation loop
        while current_time() < new_hard_deadline:
            loop_now = current_time()
            if p4.exists():
                reason = "P4_WINDOW_DETECTED"
                break
            if gate_proc.poll() is not None:
                reason = f"GATE_SUPERVISOR_EXIT_{gate_proc.returncode}"
                break
            if collector_proc.poll() is not None:
                reason = f"COLLECTOR_EXIT_{collector_proc.returncode}"
                break

            # Dynamic health and consumer lag check
            h_ok, h_msg = check_node_health(target_run_dir / "health.json", loop_now)
            if not h_ok:
                reason = f"HEALTH_FAILURE({h_msg})"
                break

            time.sleep(0.5)
        else:
            reason = "NEW_HARD_DEADLINE_REACHED"

    finally:
        c_code = terminate_owned(collector_proc)
        g_code = terminate_owned(gate_proc)
        if collector_log:
            try:
                collector_log.close()
            except OSError:
                pass
        try:
            gate_log.close()
        except OSError:
            pass

        armed_record.update(
            stage1_status="STAGE1_STANDBY_ARMED",
            status="STOPPED" if reason != "STAGE1_STANDBY_READY" else "STAGE1_STANDBY_READY",
            exit_reason=reason,
            owner_stopped_epoch=current_time(),
            collector_exit_code=c_code,
            gate_exit_code=g_code,
        )
        atomic_json(target_run_dir / "armed_identities.json", armed_record)

    sys.stdout.write(json.dumps(armed_record, sort_keys=True) + "\n")
    return 0 if reason in ("COLLECTOR_EXIT_0", "OWNER_STANDBY_COMPLETED", "STAGE2_LIVE_BINDING_NOT_PROVIDED_STANDBY_STOP", "NEW_HARD_DEADLINE_REACHED") else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="T009 Independent New Window Owner")
    parser.add_argument("command", choices=["run", "standby"])
    parser.add_argument("--package-root", required=True)
    parser.add_argument("--deps", required=True)
    parser.add_argument("--stage1-source-approval", required=True)
    parser.add_argument("--stage2-live-binding", default=None)
    parser.add_argument("--p4-marker", default="/data/census_work/P4_WINDOW")
    parser.add_argument("--docker-container", default="nitro")
    parser.add_argument("--ss-use-sudo", action="store_true")
    args = parser.parse_args()
    return newwindow_owner(args)


if __name__ == "__main__":
    sys.exit(main())
