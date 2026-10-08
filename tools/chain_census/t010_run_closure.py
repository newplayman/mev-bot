#!/usr/bin/env python3
"""Bounded T010 owner + node-only health/gate/log process closure.

This executable is for a future parent-authorized node stage.  It has no
default action: ``plan`` is offline, ``run`` requires a parent source marker,
and ``stop`` signals only exact live child identities recorded by this run.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

COMPONENTS = Path(__file__).resolve().parent / "nodeonly_components"
OWNER_SOURCE = Path(__file__).resolve().parent / "t010_tri_observer.py"
SOURCE_SHA = "319ac42636a9951f7f323eab4bfbc9bc751308021c63c31dcd164ba49bf80c1c"
HELPER_SHA = "0d4d48e9669a1c943c48fc07fbd29c32f8741f0b213624959c430607e97ecc62"
APPROVED_COMPONENTS = {
    "nodeonly_health_watch.py": "023e52eb6b0da8002997183a8ef8e1938ba0959a46a3b9c3986c51ae021a4105",
    "nodeonly_rpc_gate.py": "0a80708ede71fecf361a6174c9586282a58cf36674193bd9e00f7b29ed618fe9",
    "nodeonly_log_summary.py": "c824a860ccee2287445582157dafa4e37428360180be3e261b04588b7f8605e4",
    "nodeonly_supervisor.py": "ec1e79a1f7200c0e08a30dc6507fc135a4ab0e6f497d8c79a6cf1a0e532d96ac",
    "nodeonly_stop.py": "d0a2c9365ba4a56c1e66fe9a142a4de820cf9367294b9947430425e8750c0561",
}
RUN_ROOT = Path("/data/census_work")
P4_PATH = Path("/data/census_work/P4_WINDOW")
GATE_URL = "http://127.0.0.1:18600"
WS_URL = "ws://127.0.0.1:8548"


class ClosureError(RuntimeError):
    pass


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def component_hashes() -> Dict[str, str]:
    actual = {}
    for name, expected in APPROVED_COMPONENTS.items():
        path = COMPONENTS / name
        if not path.is_file():
            raise ClosureError(f"MISSING_COMPONENT:{name}")
        digest = sha256_file(path)
        if digest != expected:
            raise ClosureError(f"COMPONENT_SHA_MISMATCH:{name}:{digest}")
        actual[name] = digest
    return actual


def validate_source_acceptance(path: Path) -> Dict[str, Any]:
    try:
        marker = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ClosureError(f"SOURCE_ACCEPTANCE_UNREADABLE:{type(exc).__name__}") from exc
    if marker.get("accepted") is not True:
        raise ClosureError("SOURCE_ACCEPTANCE_NOT_ACCEPTED")
    if marker.get("sourceSHA") != SOURCE_SHA or marker.get("helperSHA") != HELPER_SHA:
        raise ClosureError("SOURCE_ACCEPTANCE_SHA_MISMATCH")
    if marker.get("launcherSHA") != sha256_file(Path(__file__)):
        raise ClosureError("SOURCE_ACCEPTANCE_LAUNCHER_SHA_MISMATCH")
    if marker.get("componentSHAs") != component_hashes():
        raise ClosureError("SOURCE_ACCEPTANCE_COMPONENT_SHA_MISMATCH")
    accepted_at = marker.get("accepted_at_utc")
    deadline = marker.get("hard_deadline_utc")
    if not isinstance(accepted_at, str) or not isinstance(deadline, str):
        raise ClosureError("SOURCE_ACCEPTANCE_MISSING_TIME_BOUNDS")
    try:
        accepted_dt = datetime.fromisoformat(accepted_at.replace("Z", "+00:00"))
        deadline_dt = datetime.fromisoformat(deadline.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ClosureError("SOURCE_ACCEPTANCE_INVALID_TIME_BOUNDS") from exc
    if accepted_dt.tzinfo is None or deadline_dt.tzinfo is None:
        raise ClosureError("SOURCE_ACCEPTANCE_TIMEZONE_REQUIRED")
    now = datetime.now(timezone.utc)
    if now >= deadline_dt.astimezone(timezone.utc):
        raise ClosureError("SOURCE_ACCEPTANCE_DEADLINE_EXPIRED")
    return marker


def validate_run_dir(run_id: str, run_dir: Path) -> Path:
    if not run_id or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for c in run_id):
        raise ClosureError("INVALID_RUN_ID")
    resolved = run_dir.resolve(strict=False)
    expected_parent = RUN_ROOT.resolve(strict=False)
    if resolved.parent != expected_parent or not resolved.name.startswith("T010_runtimebinding_actual_"):
        raise ClosureError("RUN_DIR_OUTSIDE_T010_ROOT")
    if resolved.exists():
        raise ClosureError("RUN_DIR_ALREADY_EXISTS")
    return resolved


def build_commands(
    *, run_id: str, run_dir: Path, deadline_utc: str, authorized_reader_file: Path,
    arm_wait_seconds: float,
) -> Dict[str, List[str]]:
    if not math.isfinite(arm_wait_seconds) or not 1 <= arm_wait_seconds <= 300:
        raise ClosureError("ARM_WAIT_OUT_OF_RANGE")
    if not authorized_reader_file.is_absolute():
        raise ClosureError("LOG_READER_PATH_MUST_BE_ABSOLUTE")
    py = sys.executable
    health = run_dir / "health.json"
    logs = run_dir / "node_log_flags.json"
    marker = run_dir / "gate_marker.json"
    common = ["--pause-file", str(P4_PATH), "--disk-check-path", "/"]
    return {
        "log": [py, str(COMPONENTS / "nodeonly_log_summary.py"), str(logs),
                str(int(arm_wait_seconds + 30)), "--authorized-reader-file", str(authorized_reader_file),
                "--p4-path", str(P4_PATH), "--disk-check-path", "/"],
        "health": [py, str(COMPONENTS / "nodeonly_health_watch.py"), "--node-ws", WS_URL,
                   "--out-file", str(health), "--node-log-file", str(logs),
                   "--freshness-threshold-s", "1.0", "--eval-interval-s", "0.1", *common],
        "gate": [py, str(COMPONENTS / "nodeonly_rpc_gate.py"), "--listen", "127.0.0.1:18600",
                 "--upstream", "http://127.0.0.1:8547", "--max-rps", "0", "--health-file", str(health),
                 "--max-health-age-s", "1.0", "--pause-file", str(P4_PATH), "--stats", str(run_dir / "gate_stats.jsonl"),
                 "--disk-check-path", "/"],
        "owner": [py, str(OWNER_SOURCE), "--mode", "owner-run", "--head-source", "nitro-ws",
                  "--newheads-url", WS_URL, "--rpc-url", GATE_URL, "--max-blocks", "6", "--max-seconds", "25",
                  "--deadline-utc", deadline_utc, "--gate-marker-file", str(marker), "--health-file", str(health),
                  "--p4-file", str(P4_PATH), "--expected-run", run_id, "--run-dir", str(run_dir),
                  "--arm-wait-seconds", str(arm_wait_seconds), "--expected-source-sha", SOURCE_SHA,
                  "--expected-helper-sha", HELPER_SHA, "--own-stop-file", str(run_dir / "OWN_STOP"),
                  "--out-dir", str(run_dir / "out")],
    }


def linux_proc_identity(pid: int) -> Dict[str, Any]:
    proc = Path(f"/proc/{pid}")
    stat = (proc / "stat").read_text(encoding="utf-8")
    # comm may contain spaces and parentheses; fields after final ')' start at field 3.
    tail = stat[stat.rfind(")") + 2:].split()
    start_ticks = int(tail[19])  # field 22, with tail[0] == field 3
    return {
        "pid": pid,
        "start_ticks": start_ticks,
        "boot_id": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
        "argv": [x.decode("utf-8", "replace") for x in (proc / "cmdline").read_bytes().split(b"\0") if x],
        "exe": os.readlink(proc / "exe"),
        "cwd": os.readlink(proc / "cwd"),
    }


def process_identity_matches(expected: Dict[str, Any], actual: Dict[str, Any]) -> bool:
    keys = ("pid", "start_ticks", "boot_id", "argv", "exe", "cwd")
    return all(expected.get(k) == actual.get(k) for k in keys)


def write_runtime_state(run_dir: Path, identities: Dict[str, Dict[str, Any]], *, phase: str) -> None:
    data = {
        "format": "T010_OWNER_GATE_RUNTIME_STATE_V1",
        "phase": phase,
        "run_id": run_dir.name.removeprefix("T010_runtimebinding_actual_"),
        "run_dir": str(run_dir),
        "owner_role": "T010_READONLY_OBSERVER",
        "sourceSHA": SOURCE_SHA,
        "helperSHA": HELPER_SHA,
        "processes": identities,
        "launcher_identity": linux_proc_identity(os.getpid()) if Path("/proc/sys/kernel/random/boot_id").exists() else None,
        "health_file": str(run_dir / "health.json"),
        "gate": GATE_URL,
        "head_source": WS_URL,
        "p4_path": str(P4_PATH),
        "freshness_limit_s": 1.0,
        "consumer_limit_s": 2.0,
        "root_usage_stop_pct": 85,
        "data_usage_stop_pct": 85,
        "max_blocks": 6,
        "max_seconds": 25,
        "arm_wait_max_s": 300,
    }
    tmp = run_dir / "runtime_state.json.tmp"
    tmp.write_text(json.dumps(data, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, run_dir / "runtime_state.json")


def stop_exact_children(
    identities: Dict[str, Dict[str, Any]], *, identity_reader: Callable[[int], Dict[str, Any]],
    signal_sender: Callable[[int, int], None],
) -> Dict[str, str]:
    """Graceful only: mismatched/dead identities are never signalled; no killpg/SIGKILL."""
    result: Dict[str, str] = {}
    for name, expected in identities.items():
        pid = int(expected["pid"])
        try:
            actual = identity_reader(pid)
        except (FileNotFoundError, ProcessLookupError):
            result[name] = "ALREADY_EXITED"
            continue
        except Exception as exc:
            result[name] = f"IDENTITY_READ_FAILED:{type(exc).__name__}"
            continue
        if not process_identity_matches(expected, actual):
            result[name] = "IDENTITY_MISMATCH_NO_SIGNAL"
            continue
        try:
            signal_sender(pid, signal.SIGTERM)
            result[name] = "SIGTERM_SENT_EXACT_IDENTITY"
        except ProcessLookupError:
            result[name] = "ALREADY_EXITED"
        except Exception as exc:
            result[name] = f"SIGTERM_FAILED:{type(exc).__name__}"
    return result


def _port_free(host: str = "127.0.0.1", port: int = 18600) -> bool:
    with socket.socket() as sock:
        sock.settimeout(0.25)
        return sock.connect_ex((host, port)) != 0


def _resource_snapshot() -> Dict[str, Any]:
    result = {}
    for label, path in (("root", Path("/")), ("data", Path("/data"))):
        usage = shutil.disk_usage(path)
        ratio = usage.free / usage.total
        result[label] = {"path": str(path), "free_ratio": ratio, "usage_pct": 100 * (1 - ratio),
                         "ok": ratio >= 0.15}
    return result


def validate_preflight(*, p4_present: bool, port_free: bool, resources: Dict[str, Any]) -> None:
    if p4_present:
        raise ClosureError("P4_PRESENT")
    if not port_free:
        raise ClosureError("OLD_OR_FOREIGN_GATE_LISTENER_OCCUPIES_18600")
    if not all(v.get("ok") is True for v in resources.values()):
        raise ClosureError("ROOT_OR_DATA_USAGE_OVER_85_PERCENT")


def _wait_health(path: Path, deadline: float, p4_path: Path = P4_PATH) -> None:
    while time.monotonic() < deadline:
        if p4_path.exists():
            raise ClosureError("P4_PRESENT_DURING_HEALTH_START")
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            age = time.time() - float(payload["timestamp_wall"])
            if payload.get("healthy") is True and payload.get("fail_closed") is False and 0 <= age <= 1.0:
                return
        except (OSError, ValueError, KeyError, TypeError):
            pass
        time.sleep(0.05)
    raise ClosureError("FRESH_HEALTH_NOT_READY_WITHIN_10S")


def _health_is_fresh(path: Path) -> bool:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        age = time.time() - float(payload["timestamp_wall"])
        return payload.get("healthy") is True and payload.get("fail_closed") is False and 0 <= age <= 1.0
    except (OSError, ValueError, KeyError, TypeError):
        return False


def run_closure(args: argparse.Namespace) -> int:
    # Execution is deliberately Linux-only and is not exercised by Mac tests.
    if not Path("/proc/sys/kernel/random/boot_id").exists():
        raise ClosureError("RUN_REQUIRES_LINUX_PROC_IDENTITY")
    os.nice(19)
    source_marker = validate_source_acceptance(Path(args.source_acceptance))
    run_dir = validate_run_dir(args.run_id, Path(args.run_dir))
    resources = _resource_snapshot()
    validate_preflight(p4_present=P4_PATH.exists(), port_free=_port_free(), resources=resources)
    component_hashes()
    commands = build_commands(run_id=args.run_id, run_dir=run_dir, deadline_utc=source_marker["hard_deadline_utc"],
                              authorized_reader_file=Path(args.authorized_reader_file),
                              arm_wait_seconds=args.arm_wait_seconds)
    run_dir.mkdir(parents=False, exist_ok=False)
    run_dir.chmod(0o700)
    (run_dir / "logs").mkdir(mode=0o700)
    identities: Dict[str, Dict[str, Any]] = {}
    children: Dict[str, subprocess.Popen] = {}

    def spawn(name: str) -> None:
        log = (run_dir / "logs" / f"{name}.log").open("ab")
        p = subprocess.Popen(commands[name], stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                             cwd=str(run_dir), start_new_session=True, close_fds=True)
        children[name] = p
        # Read exact /proc identity after launch; if it vanished, abort closed.
        ident = linux_proc_identity(p.pid)
        identities[name] = ident
        write_runtime_state(run_dir, identities, phase=f"STARTED_{name}")

    try:
        spawn("log")
        spawn("health")
        _wait_health(run_dir / "health.json", time.monotonic() + 10.0)
        spawn("gate")
        gate_deadline = time.monotonic() + 5.0
        while time.monotonic() < gate_deadline and _port_free():
            if children["gate"].poll() is not None:
                raise ClosureError("GATE_EXITED_BEFORE_BIND")
            time.sleep(0.05)
        if _port_free():
            raise ClosureError("GATE_BIND_TIMEOUT")
        spawn("owner")
        write_runtime_state(run_dir, identities, phase="ARMED_WAITING_PARENT_BINDING")
        hard_deadline = datetime.fromisoformat(
            source_marker["hard_deadline_utc"].replace("Z", "+00:00")
        ).timestamp()
        remaining_s = max(0.0, hard_deadline - time.time())
        arm_deadline = time.monotonic() + min(args.arm_wait_seconds + 25.0, remaining_s)
        while time.monotonic() < arm_deadline:
            if P4_PATH.exists():
                write_runtime_state(run_dir, identities, phase="STOP_P4_PRESENT")
                break
            resources_now = _resource_snapshot()
            if not all(v["ok"] for v in resources_now.values()):
                write_runtime_state(run_dir, identities, phase="STOP_ROOT_OR_DATA_OVER_85")
                break
            if not _health_is_fresh(run_dir / "health.json"):
                write_runtime_state(run_dir, identities, phase="STOP_HEALTH_STALE_OR_UNHEALTHY")
                break
            exited = {name: p.returncode for name, p in children.items() if p.poll() is not None}
            if exited:
                write_runtime_state(run_dir, identities, phase=f"STOP_CHILD_EXIT_{sorted(exited)}")
                break
            time.sleep(0.05)
        else:
            write_runtime_state(run_dir, identities, phase="STOP_ARM_OR_RUN_BUDGET_EXHAUSTED")
    finally:
        stop_result = stop_exact_children(identities, identity_reader=linux_proc_identity, signal_sender=os.kill)
        (run_dir / "own_stop_result.json").write_text(json.dumps(stop_result, indent=2, sort_keys=True) + "\n",
                                                        encoding="utf-8")
    return 0


def stop_run(run_dir: Path) -> Dict[str, str]:
    state = json.loads((run_dir / "runtime_state.json").read_text(encoding="utf-8"))
    if state.get("owner_role") != "T010_READONLY_OBSERVER" or state.get("run_dir") != str(run_dir.resolve()):
        raise ClosureError("RUNTIME_STATE_ROLE_OR_PATH_MISMATCH")
    identities = state.get("processes")
    if not isinstance(identities, dict) or not identities:
        raise ClosureError("RUNTIME_STATE_HAS_NO_LIVE_IDENTITIES")
    result = stop_exact_children(identities, identity_reader=linux_proc_identity, signal_sender=os.kill)
    (run_dir / "OWN_STOP").write_text("operator requested exact own-run stop\n", encoding="utf-8")
    return result


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="T010 independent owner + existing node-only gate process closure")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="future parent-authorized Linux run; starts only this run's read-only children")
    run.add_argument("--source-acceptance", required=True)
    run.add_argument("--run-id", required=True)
    run.add_argument("--run-dir", required=True)
    run.add_argument("--authorized-reader-file", required=True)
    run.add_argument("--arm-wait-seconds", type=float, default=120.0)
    stop = sub.add_parser("stop", help="SIGTERM only live exact children recorded for this run")
    stop.add_argument("--run-dir", required=True)
    plan = sub.add_parser("plan", help="offline print of exact role and component source contract")
    plan.add_argument("--run-id", required=True)
    plan.add_argument("--run-dir", required=True)
    plan.add_argument("--deadline-utc", required=True)
    plan.add_argument("--authorized-reader-file", required=True)
    plan.add_argument("--arm-wait-seconds", type=float, default=120.0)
    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            return run_closure(args)
        if args.command == "stop":
            print(json.dumps(stop_run(Path(args.run_dir).resolve()), sort_keys=True))
            return 0
        run_dir = validate_run_dir(args.run_id, Path(args.run_dir))
        cmds = build_commands(run_id=args.run_id, run_dir=run_dir, deadline_utc=args.deadline_utc,
                              authorized_reader_file=Path(args.authorized_reader_file),
                              arm_wait_seconds=args.arm_wait_seconds)
        payload = {"commands": cmds, "component_sha256": component_hashes(), "accepted": False,
                   "runtime_started": False, "node_requests": 0,
                   "owner_role": "T010_READONLY_OBSERVER", "max_blocks": 6, "max_seconds": 25,
                   "health_fresh_s": 1.0, "consumer_max_s": 2.0,
                   "root_and_data_usage_stop_pct": 85,
                   "stop_policy": "verified exact child PID/start_ticks/boot_id/argv/exe/cwd; SIGTERM only"}
        print(json.dumps(payload, indent=2, sort_keys=True))
        return 0
    except ClosureError as exc:
        print(f"STOP:{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
