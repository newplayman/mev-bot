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
import re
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
BRIDGE_SOURCE = Path(__file__).resolve().parent / "t010_live_marker_bridge.py"
SOURCE_SHA = "102ad0affbc92aaa37585e39d73d33f85c8e46abb54564ec29c43899d7e7bd4d"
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
PACKAGE_FILE_COUNT = 21
OWNER_MAX_BLOCKS = 1200
OWNER_MAX_SECONDS = 120.0
OWNER_MAX_ARM_WAIT_SECONDS = 300.0
FEED_REGIME = "DELAYED_FEED_ONLY"
FEED_REGIME_EVENT_UTC = "2026-10-09T00:16:00Z"
FEED_LAG_MS_USER_REPORTED = 500
FEED_REGIME_EVIDENCE = "USER_REPORTED_NOT_INDEPENDENTLY_MEASURED"


class ClosureError(RuntimeError):
    pass


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def validate_capture_budget(max_blocks: Any, max_seconds: Any) -> Tuple[int, float]:
    if isinstance(max_blocks, bool) or not isinstance(max_blocks, int) or not 1 <= max_blocks <= OWNER_MAX_BLOCKS:
        raise ClosureError(f"CAPTURE_MAX_BLOCKS_OUT_OF_RANGE:1..{OWNER_MAX_BLOCKS}")
    if isinstance(max_seconds, bool) or not isinstance(max_seconds, (int, float)):
        raise ClosureError("CAPTURE_MAX_SECONDS_NOT_NUMERIC")
    max_seconds = float(max_seconds)
    if not math.isfinite(max_seconds) or not 0.0 < max_seconds <= OWNER_MAX_SECONDS:
        raise ClosureError(f"CAPTURE_MAX_SECONDS_OUT_OF_RANGE:(0,{OWNER_MAX_SECONDS:g}]")
    return max_blocks, max_seconds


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


def package_manifest_path() -> Path:
    return Path(__file__).resolve().parents[2] / "manifest.json"


def verify_package_manifest(path: Path) -> Dict[str, Any]:
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ClosureError(f"PACKAGE_MANIFEST_UNREADABLE:{type(exc).__name__}") from exc
    files = manifest.get("files")
    if manifest.get("format") != "T010_OWNER_GATE_EXECUTABLE_PACKAGE_V1":
        raise ClosureError("PACKAGE_MANIFEST_FORMAT_MISMATCH")
    manifest_count = manifest.get("file_count")
    if manifest_count not in (PACKAGE_FILE_COUNT, PACKAGE_FILE_COUNT + 1) or not isinstance(files, list) or len(files) != manifest_count:
        raise ClosureError("PACKAGE_MANIFEST_FILE_COUNT_MISMATCH")
    root = path.parent.resolve()
    seen = set()
    for entry in files:
        rel = entry.get("path")
        expected = entry.get("sha256")
        if not isinstance(rel, str) or rel in seen or Path(rel).is_absolute() or ".." in Path(rel).parts:
            raise ClosureError("PACKAGE_MANIFEST_INVALID_PATH")
        seen.add(rel)
        candidate = (root / rel).resolve(strict=False)
        if root not in candidate.parents or not candidate.is_file():
            raise ClosureError(f"PACKAGE_FILE_MISSING_OR_ESCAPES_ROOT:{rel}")
        if sha256_file(candidate) != expected:
            raise ClosureError(f"PACKAGE_FILE_SHA_MISMATCH:{rel}")
    if manifest.get("source_sha256") != SOURCE_SHA:
        raise ClosureError("PACKAGE_OWNER_SOURCE_SHA_MISMATCH")
    if manifest.get("helper_bundle_sha256") != HELPER_SHA:
        raise ClosureError("PACKAGE_HELPER_BUNDLE_SHA_MISMATCH")
    if manifest.get("launcher_sha256") != sha256_file(Path(__file__)):
        raise ClosureError("PACKAGE_LAUNCHER_SHA_MISMATCH")
    if manifest.get("component_hashes") != component_hashes():
        raise ClosureError("PACKAGE_COMPONENT_HASHES_MISMATCH")
    return manifest


def validate_source_acceptance(
    path: Path, *, expected_run: str, expected_run_dir: Path,
    log_source: Dict[str, str], manifest_path: Optional[Path] = None,
    max_blocks: int = 6, max_seconds: float = 25.0, arm_wait_seconds: float = 300.0,
) -> Dict[str, Any]:
    max_blocks, max_seconds = validate_capture_budget(max_blocks, max_seconds)
    if (isinstance(arm_wait_seconds, bool) or not isinstance(arm_wait_seconds, (int, float))
            or not math.isfinite(float(arm_wait_seconds))
            or not 1.0 <= float(arm_wait_seconds) <= OWNER_MAX_ARM_WAIT_SECONDS):
        raise ClosureError("ARM_WAIT_OUT_OF_RANGE")
    arm_wait_seconds = float(arm_wait_seconds)
    try:
        marker = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ClosureError(f"SOURCE_ACCEPTANCE_UNREADABLE:{type(exc).__name__}") from exc
    if marker.get("accepted") is not True:
        raise ClosureError("SOURCE_ACCEPTANCE_NOT_ACCEPTED")
    if marker.get("sourceSHA") != SOURCE_SHA or marker.get("helperSHA") != HELPER_SHA:
        raise ClosureError("SOURCE_ACCEPTANCE_SHA_MISMATCH")
    if sha256_file(OWNER_SOURCE) != SOURCE_SHA:
        raise ClosureError("OWNER_SOURCE_FILE_SHA_MISMATCH")
    if marker.get("bridgeSHA") != sha256_file(BRIDGE_SOURCE):
        raise ClosureError("SOURCE_ACCEPTANCE_BRIDGE_SHA_MISMATCH")
    if marker.get("launcherSHA") != sha256_file(Path(__file__)):
        raise ClosureError("SOURCE_ACCEPTANCE_LAUNCHER_SHA_MISMATCH")
    if marker.get("componentSHAs") != component_hashes():
        raise ClosureError("SOURCE_ACCEPTANCE_COMPONENT_SHA_MISMATCH")
    if marker.get("run") != expected_run or marker.get("run_dir") != str(expected_run_dir.resolve(strict=False)):
        raise ClosureError("SOURCE_ACCEPTANCE_RUN_BINDING_MISMATCH")
    try:
        approved_budget = validate_capture_budget(marker.get("max_blocks"), marker.get("max_seconds"))
    except ClosureError as exc:
        raise ClosureError(f"SOURCE_ACCEPTANCE_CAPTURE_BUDGET_INVALID:{exc}") from exc
    if approved_budget != (max_blocks, max_seconds):
        raise ClosureError("SOURCE_ACCEPTANCE_CAPTURE_BUDGET_MISMATCH")
    if (marker.get("feed_regime") != FEED_REGIME
            or marker.get("feed_regime_event_utc") != FEED_REGIME_EVENT_UTC
            or marker.get("feed_lag_ms_user_reported") != FEED_LAG_MS_USER_REPORTED
            or marker.get("feed_regime_evidence") != FEED_REGIME_EVIDENCE):
        raise ClosureError("SOURCE_ACCEPTANCE_FEED_REGIME_MISMATCH")
    approved_arm_wait = marker.get("arm_wait_seconds")
    if (isinstance(approved_arm_wait, bool) or not isinstance(approved_arm_wait, (int, float))
            or not math.isfinite(float(approved_arm_wait)) or float(approved_arm_wait) != arm_wait_seconds):
        raise ClosureError("SOURCE_ACCEPTANCE_ARM_WAIT_MISMATCH")
    approved_log_source = marker.get("log_source")
    if not isinstance(approved_log_source, dict) or any(
        k not in {"type", "value", "expected_image"} for k in approved_log_source
    ):
        raise ClosureError("SOURCE_ACCEPTANCE_LOG_SOURCE_INVALID")
    if {k: approved_log_source.get(k) for k in ("type", "value")} != log_source:
        raise ClosureError("SOURCE_ACCEPTANCE_LOG_SOURCE_MISMATCH")
    if "expected_image" in approved_log_source and not isinstance(approved_log_source["expected_image"], str):
        raise ClosureError("SOURCE_ACCEPTANCE_EXPECTED_IMAGE_INVALID")
    if "expected_image" in approved_log_source and not approved_log_source["expected_image"].strip():
        raise ClosureError("SOURCE_ACCEPTANCE_EXPECTED_IMAGE_INVALID")
    actual_manifest_path = manifest_path or package_manifest_path()
    manifest = verify_package_manifest(actual_manifest_path)
    manifest_sha = sha256_file(actual_manifest_path)
    if marker.get("manifestSHA") != manifest_sha:
        raise ClosureError("SOURCE_ACCEPTANCE_MANIFEST_SHA_MISMATCH")
    if manifest.get("source_commit") != marker.get("source_commit"):
        raise ClosureError("SOURCE_ACCEPTANCE_COMMIT_MISMATCH")
    if marker.get("targetsSHA"):
        if not marker.get("targets_file"):
            raise ClosureError("SOURCE_ACCEPTANCE_MISSING_TARGETS_FILE")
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
    *, run_id: str, run_dir: Path, deadline_utc: str, log_source: Dict[str, str],
    arm_wait_seconds: float = 300.0, max_blocks: int = 6, max_seconds: float = 25.0,
    targets_file: Optional[Path] = None, expected_targets_sha: Optional[str] = None,
) -> Dict[str, List[str]]:
    max_blocks, max_seconds = validate_capture_budget(max_blocks, max_seconds)
    if not math.isfinite(arm_wait_seconds) or not 1 <= arm_wait_seconds <= 300:
        raise ClosureError("ARM_WAIT_OUT_OF_RANGE")
    if log_source.get("type") == "docker-container":
        container_name = log_source.get("value", "")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", container_name):
            raise ClosureError("INVALID_DOCKER_CONTAINER_NAME")
        log_args = ["--docker-container", container_name]
    elif log_source.get("type") == "authorized-reader-file":
        reader_file = Path(log_source.get("value", ""))
        if not reader_file.is_absolute():
            raise ClosureError("LOG_READER_PATH_MUST_BE_ABSOLUTE")
        log_args = ["--authorized-reader-file", str(reader_file)]
    else:
        raise ClosureError("LOG_SOURCE_TYPE_REQUIRED")
    py = sys.executable
    health = run_dir / "health.json"
    logs = run_dir / "node_log_flags.json"
    marker = run_dir / "gate_marker.json"
    common = ["--pause-file", str(P4_PATH), "--disk-check-path", "/"]
    owner_cmd = [py, str(OWNER_SOURCE), "--mode", "owner-run", "--head-source", "nitro-ws",
              "--feed-regime", FEED_REGIME,
              "--newheads-url", WS_URL, "--rpc-url", GATE_URL, "--max-blocks", str(max_blocks),
              "--max-seconds", str(max_seconds),
              "--deadline-utc", deadline_utc, "--gate-marker-file", str(marker), "--health-file", str(health),
              "--p4-file", str(P4_PATH), "--expected-run", run_id, "--run-dir", str(run_dir),
              "--arm-wait-seconds", str(arm_wait_seconds), "--expected-source-sha", SOURCE_SHA,
              "--expected-helper-sha", HELPER_SHA, "--own-stop-file", str(run_dir / "OWN_STOP"),
              "--out-dir", str(run_dir / "out")]
    if targets_file and expected_targets_sha:
        owner_cmd.extend(["--targets-file", str(targets_file), "--expected-targets-sha", expected_targets_sha])
    return {
        "log": [py, str(COMPONENTS / "nodeonly_log_summary.py"), str(logs),
                str(int(arm_wait_seconds + 30)), *log_args,
                "--p4-path", str(P4_PATH), "--disk-check-path", "/"],
        "health": [py, str(COMPONENTS / "nodeonly_health_watch.py"), "--node-ws", WS_URL,
                   "--out-file", str(health), "--node-log-file", str(logs),
                   "--freshness-threshold-s", "1.0", "--eval-interval-s", "0.1", *common],
        "gate": [py, str(COMPONENTS / "nodeonly_rpc_gate.py"), "--listen", "127.0.0.1:18600",
                 "--upstream", "http://127.0.0.1:8547", "--max-rps", "0", "--health-file", str(health),
                 "--max-health-age-s", "1.0", "--pause-file", str(P4_PATH), "--stats", str(run_dir / "gate_stats.jsonl"),
                 "--disk-check-path", "/"],
        "owner": owner_cmd,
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


def write_runtime_state(run_dir: Path, identities: Dict[str, Dict[str, Any]], *, phase: str,
                        max_blocks: int = 6, max_seconds: float = 25.0,
                        arm_wait_seconds: float = 300.0) -> None:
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
        "max_blocks": max_blocks,
        "max_seconds": max_seconds,
        "arm_wait_max_s": OWNER_MAX_ARM_WAIT_SECONDS,
        "arm_wait_seconds": arm_wait_seconds,
        "feed_regime": FEED_REGIME,
        "feed_regime_event_utc": FEED_REGIME_EVENT_UTC,
        "feed_lag_ms_user_reported": FEED_LAG_MS_USER_REPORTED,
        "feed_regime_evidence": FEED_REGIME_EVIDENCE,
        "nitro_local_newheads_is_primary_feed_latency": False,
        "compare_with_pre_event_runs": False,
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


def inspect_docker_log_source(
    container_name: str, *, expected_image: Optional[str] = None,
    run: Callable[..., Any] = subprocess.run,
) -> Dict[str, str]:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", container_name):
        raise ClosureError("INVALID_DOCKER_CONTAINER_NAME")
    try:
        proc = run(["docker", "inspect", "--format", "{{.Name}}\t{{.State.Running}}\t{{.Config.Image}}", container_name],
                   capture_output=True, text=True, timeout=5, check=False)
    except Exception as exc:
        raise ClosureError(f"DOCKER_INSPECT_FAILED:{type(exc).__name__}") from exc
    if getattr(proc, "returncode", 1) != 0:
        raise ClosureError("DOCKER_INSPECT_NONZERO")
    fields = (getattr(proc, "stdout", "") or "").strip().split("\t")
    if len(fields) != 3:
        raise ClosureError("DOCKER_INSPECT_OUTPUT_MALFORMED")
    actual_name, running, image = fields
    if actual_name != f"/{container_name}":
        raise ClosureError("DOCKER_INSPECT_NAME_MISMATCH")
    if running.lower() != "true":
        raise ClosureError("DOCKER_CONTAINER_NOT_RUNNING")
    if not image:
        raise ClosureError("DOCKER_CONTAINER_IMAGE_MISSING")
    if expected_image is not None and image != expected_image:
        raise ClosureError("DOCKER_CONTAINER_IMAGE_MISMATCH")
    return {"container_name": actual_name, "running": running.lower(), "image": image,
            "verification": "READ_ONLY_DOCKER_INSPECT"}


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
    run_dir = validate_run_dir(args.run_id, Path(args.run_dir))
    log_source = ({"type": "docker-container", "value": args.docker_container}
                  if args.docker_container else
                  {"type": "authorized-reader-file", "value": args.authorized_reader_file})
    source_marker = validate_source_acceptance(Path(args.source_acceptance), expected_run=args.run_id,
                                               expected_run_dir=run_dir, log_source=log_source,
                                               max_blocks=args.max_blocks, max_seconds=args.max_seconds,
                                               arm_wait_seconds=args.arm_wait_seconds)
    approved_source = source_marker["log_source"]
    docker_info = None
    if log_source["type"] == "docker-container":
        docker_info = inspect_docker_log_source(log_source["value"],
                                                expected_image=approved_source.get("expected_image"))
    else:
        reader_path = Path(log_source["value"])
        if not reader_path.is_absolute() or not reader_path.is_file():
            raise ClosureError("AUTHORIZED_LOG_READER_FILE_MISSING")
    resources = _resource_snapshot()
    validate_preflight(p4_present=P4_PATH.exists(), port_free=_port_free(), resources=resources)
    component_hashes()
    commands = build_commands(run_id=args.run_id, run_dir=run_dir, deadline_utc=source_marker["hard_deadline_utc"],
                              log_source=log_source,
                              arm_wait_seconds=args.arm_wait_seconds,
                              max_blocks=args.max_blocks, max_seconds=args.max_seconds)
    run_dir.mkdir(parents=False, exist_ok=False)
    run_dir.chmod(0o700)
    (run_dir / "logs").mkdir(mode=0o700)
    (run_dir / "log_source_preflight.json").write_text(json.dumps({"source": log_source,
                                                                   "docker_inspect": docker_info},
                                                                  sort_keys=True, indent=2) + "\n",
                                                          encoding="utf-8")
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
        write_runtime_state(run_dir, identities, phase=f"STARTED_{name}",
                            max_blocks=args.max_blocks, max_seconds=args.max_seconds,
                            arm_wait_seconds=args.arm_wait_seconds)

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
        write_runtime_state(run_dir, identities, phase="ARMED_WAITING_PARENT_BINDING",
                            max_blocks=args.max_blocks, max_seconds=args.max_seconds,
                            arm_wait_seconds=args.arm_wait_seconds)
        hard_deadline = datetime.fromisoformat(
            source_marker["hard_deadline_utc"].replace("Z", "+00:00")
        ).timestamp()
        remaining_s = max(0.0, hard_deadline - time.time())
        arm_deadline = time.monotonic() + min(args.arm_wait_seconds + args.max_seconds, remaining_s)
        while time.monotonic() < arm_deadline:
            if P4_PATH.exists():
                write_runtime_state(run_dir, identities, phase="STOP_P4_PRESENT", max_blocks=args.max_blocks,
                                    max_seconds=args.max_seconds, arm_wait_seconds=args.arm_wait_seconds)
                break
            resources_now = _resource_snapshot()
            if not all(v["ok"] for v in resources_now.values()):
                write_runtime_state(run_dir, identities, phase="STOP_ROOT_OR_DATA_OVER_85", max_blocks=args.max_blocks,
                                    max_seconds=args.max_seconds, arm_wait_seconds=args.arm_wait_seconds)
                break
            if not _health_is_fresh(run_dir / "health.json"):
                write_runtime_state(run_dir, identities, phase="STOP_HEALTH_STALE_OR_UNHEALTHY",
                                    max_blocks=args.max_blocks, max_seconds=args.max_seconds,
                                    arm_wait_seconds=args.arm_wait_seconds)
                break
            exited = {name: p.returncode for name, p in children.items() if p.poll() is not None}
            if exited:
                write_runtime_state(run_dir, identities, phase=f"STOP_CHILD_EXIT_{sorted(exited)}",
                                    max_blocks=args.max_blocks, max_seconds=args.max_seconds,
                                    arm_wait_seconds=args.arm_wait_seconds)
                break
            time.sleep(0.05)
        else:
            write_runtime_state(run_dir, identities, phase="STOP_ARM_OR_RUN_BUDGET_EXHAUSTED",
                                max_blocks=args.max_blocks, max_seconds=args.max_seconds,
                                arm_wait_seconds=args.arm_wait_seconds)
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
    run_source = run.add_mutually_exclusive_group(required=True)
    run_source.add_argument("--docker-container")
    run_source.add_argument("--authorized-reader-file")
    run.add_argument("--arm-wait-seconds", type=float, default=300.0)
    run.add_argument("--max-blocks", type=int, default=6)
    run.add_argument("--max-seconds", type=float, default=25.0)
    stop = sub.add_parser("stop", help="SIGTERM only live exact children recorded for this run")
    stop.add_argument("--run-dir", required=True)
    plan = sub.add_parser("plan", help="offline print of exact role and component source contract")
    plan.add_argument("--run-id", required=True)
    plan.add_argument("--run-dir", required=True)
    plan.add_argument("--source-acceptance", required=True)
    plan.add_argument("--deadline-utc", required=True)
    plan_source = plan.add_mutually_exclusive_group(required=True)
    plan_source.add_argument("--docker-container")
    plan_source.add_argument("--authorized-reader-file")
    plan.add_argument("--arm-wait-seconds", type=float, default=300.0)
    plan.add_argument("--max-blocks", type=int, default=6)
    plan.add_argument("--max-seconds", type=float, default=25.0)
    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            args.max_blocks, args.max_seconds = validate_capture_budget(args.max_blocks, args.max_seconds)
            return run_closure(args)
        if args.command == "stop":
            print(json.dumps(stop_run(Path(args.run_dir).resolve()), sort_keys=True))
            return 0
        run_dir = validate_run_dir(args.run_id, Path(args.run_dir))
        log_source = ({"type": "docker-container", "value": args.docker_container}
                      if args.docker_container else
                      {"type": "authorized-reader-file", "value": args.authorized_reader_file})
        source_marker = validate_source_acceptance(Path(args.source_acceptance), expected_run=args.run_id,
                                                   expected_run_dir=run_dir, log_source=log_source,
                                                   max_blocks=args.max_blocks, max_seconds=args.max_seconds,
                                                   arm_wait_seconds=args.arm_wait_seconds)
        if args.deadline_utc != source_marker["hard_deadline_utc"]:
            raise ClosureError("PLAN_DEADLINE_DIFFERS_FROM_SOURCE_ACCEPTANCE")
        docker_info = None
        cmds = build_commands(run_id=args.run_id, run_dir=run_dir, deadline_utc=args.deadline_utc,
                              log_source=log_source,
                              arm_wait_seconds=args.arm_wait_seconds,
                              max_blocks=args.max_blocks, max_seconds=args.max_seconds)
        payload = {"commands": cmds, "component_sha256": component_hashes(), "log_source": log_source,
                   "docker_inspect": docker_info, "accepted": False,
                   "runtime_started": False, "node_requests": 0,
                   "owner_role": "T010_READONLY_OBSERVER", "max_blocks": args.max_blocks,
                   "max_seconds": args.max_seconds,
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
