#!/usr/bin/env python3
"""Bounded owner for the T009 read-only collector and its node-only gate.

This process owns only the exact gate-supervisor and collector process groups it
starts. It never removes files, touches global stop/P4 markers, or resumes after
any health failure. Run it in its own session (for example via nohup/setsid).
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from typing import Any

HARD_DEADLINE = 1791505800.0
COLLECTOR_SECONDS = 11100
# The gate reservation includes the full collector target plus a bounded 180 s
# allowance for gate-side preparation (120 s) and shutdown/owner observation (60 s).
GATE_SECONDS = 11280
PREP_MARGIN_SECONDS = 120
AUTH_SENTINEL = "T009_SHADOWFILL_START_AUTHORIZED"


def atomic_json(path: Path, value: dict[str, Any]) -> None:
    tmp = path.with_name(path.name + ".owner-tmp")
    tmp.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def terminate_owned(proc: subprocess.Popen[bytes] | None, grace: float = 5.0) -> int | None:
    if proc is None or proc.poll() is not None:
        return None if proc is None else proc.poll()
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return proc.poll()
    try:
        return proc.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            return proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            return None


def fresh_readiness(path: Path, now: float, max_age: float = 1.0) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        age = now - float(data["verified_epoch"])
        if data.get("gate_bound") is True and data.get("healthy_observed") is True and 0 <= age <= max_age:
            return data
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return None


def current_time() -> float:
    controlled = os.environ.get("CENSUS_CONTROLLED_CLOCK_EPOCH")
    if controlled is not None:
        try:
            base = float(controlled)
            if not hasattr(current_time, "_start_real"):
                current_time._start_real = time.time()
            return base + (time.time() - current_time._start_real)
        except ValueError:
            pass
    return time.time()


def startup_budget_available(now: float) -> bool:
    """Require the full gate reservation and explicit prep margin before starting."""
    return now + GATE_SECONDS + PREP_MARGIN_SECONDS < HARD_DEADLINE


def owner(args: argparse.Namespace) -> int:
    root = Path(args.work_dir).resolve()
    package = Path(args.package_root).resolve()
    scripts = package / "tools" / "chain_census"
    gate = scripts / "nodeonly_supervisor.py"
    collector = scripts / "t009_shadowfiller.py"
    p4 = Path(args.p4_marker)
    auth = root / "T009_SHADOWFILL_START_AUTHORIZED"
    if not root.is_dir() or not all(p.is_file() for p in (gate, collector, package / "feed_source_proof.json")):
        raise RuntimeError("PACKAGE_OR_RUN_DIRECTORY_MISSING")
    if not startup_budget_available(current_time()):
        raise RuntimeError("INSUFFICIENT_TIME_TO_HARD_DEADLINE")
    if p4.exists():
        raise RuntimeError("P4_WINDOW_EXISTS")
    auth.write_text(AUTH_SENTINEL + "\n", encoding="utf-8")

    env = os.environ.copy()
    deps = str(Path(args.deps).resolve())
    env["PYTHONPATH"] = os.pathsep.join([str(package), deps] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    gate_cmd = [sys.executable, str(gate), "--work-dir", str(root),
                "--feed-source-proof", str(package / "feed_source_proof.json"),
                "--purepy-deps", deps, "--docker-container", args.docker_container,
                "--duration-s", str(GATE_SECONDS), "--prep-margin-s", str(PREP_MARGIN_SECONDS),
                "--p4-path", str(p4)]
    if args.ss_use_sudo:
        gate_cmd.append("--ss-use-sudo")
    gate_log = (root / "gate_owner.stdout.log").open("ab", buffering=0)
    gate_proc = subprocess.Popen(["nice", "-n", "19", *gate_cmd], cwd=root,
                                 stdin=subprocess.DEVNULL, stdout=gate_log,
                                 stderr=subprocess.STDOUT, env=env, start_new_session=True)
    record: dict[str, Any] = {
        "owner_pid": os.getpid(), "owner_started_epoch": current_time(),
        "hard_deadline_epoch": HARD_DEADLINE, "collector_target_valid_seconds": COLLECTOR_SECONDS,
        "gate_target_seconds": GATE_SECONDS, "gate_pid": gate_proc.pid,
        "gate_argv": ["nice", "-n", "19", *gate_cmd], "collector_pid": None,
        "collector_argv": None, "collector_started_epoch": None,
        "collector_valid_start_rule": "collector internal clock begins only after first full canonical block is evaluated and JSONL flushed",
        "status": "WAITING_FOR_GATE_READINESS", "exit_reason": None,
    }
    atomic_json(root / "owner_state.json", record)
    collector_proc: subprocess.Popen[bytes] | None = None
    collector_log = None
    reason = "OWNER_STOPPED"
    try:
        while current_time() < HARD_DEADLINE:
            now = current_time()
            if p4.exists():
                reason = "P4_WINDOW_DETECTED"
                break
            if gate_proc.poll() is not None:
                reason = f"GATE_OWNER_EXIT_{gate_proc.returncode}"
                break
            if collector_proc is None:
                ready = fresh_readiness(root / "gate_readiness.json", now)
                if ready is None:
                    time.sleep(0.2)
                    continue
                # The readiness artifact is written only after health and port checks.
                if ready.get("gate_port") != 18600:
                    reason = "GATE_READINESS_PORT_MISMATCH"
                    break
                argv = [sys.executable, "-u", str(collector), "run",
                        "--api-url", "https://api.uniswap.org/v2/orders?orderStatus=open&chainId=4663&orderType=Dutch_V3&limit=50",
                        "--rpc-url", "http://127.0.0.1:18600",
                        "--catalog-file", str(package / "config" / "primary_explicit_standard_v3_catalog.json"),
                        "--out-dir", str(root / "collector"), "--health-file", str(root / "health.json"),
                        "--p4-marker", str(p4), "--duration", str(COLLECTOR_SECONDS),
                        "--preload-max-words", "8",
                        "--preload-max-ticks", "16",
                        "--quote-preload-max-eth-calls-per-block", "64",
                        "--feed-regime", "DELAYED_FEED_ONLY",
                        "--feed-evidence-event-utc", "00:16Z",
                        "--feed-evidence-lag-ms", "500",
                        "--feed-evidence-note", "USER_REPORTED_NOT_INDEPENDENTLY_MEASURED",
                        "--start-authorization-file", str(auth)]
                collector_log = (root / "collector_owner.stdout.log").open("ab", buffering=0)
                collector_proc = subprocess.Popen(["nice", "-n", "19", *argv], cwd=package,
                                                  stdin=subprocess.DEVNULL, stdout=collector_log,
                                                  stderr=subprocess.STDOUT, env=env, start_new_session=True)
                record.update(status="COLLECTOR_RUNNING", collector_pid=collector_proc.pid,
                              collector_argv=["nice", "-n", "19", *argv],
                              collector_started_epoch=time.time(), gate_ready=ready)
                atomic_json(root / "owner_state.json", record)
            elif collector_proc.poll() is not None:
                reason = f"COLLECTOR_EXIT_{collector_proc.returncode}"
                break
            else:
                try:
                    health = json.loads((root / "health.json").read_text(encoding="utf-8"))
                    health_age = now - float(health.get("timestamp_wall", 0.0))
                    metrics = health.get("raw_metrics") or {}
                    if health.get("healthy") is not True or not 0 <= health_age <= 1.0:
                        reason = f"HEALTH_STALE_OR_UNHEALTHY_age_s={health_age:.3f}"
                        break
                    free_ratio = float(metrics.get("disk_avail_ratio", 0.0))
                    if free_ratio <= 0.15:
                        reason = f"ROOT_FREE_RATIO_STOP={free_ratio}"
                        break
                    if health.get("feed_relative_lag") is not None or health.get("mode") != "NODE_ONLY_WITH_LOG_GUARD":
                        reason = "HEALTH_SOURCE_OR_LAG_CONTRACT_INVALID"
                        break
                except (OSError, ValueError, TypeError):
                    reason = "HEALTH_STATUS_UNREADABLE"
                    break
            time.sleep(0.5)
        else:
            reason = "HARD_DEADLINE_REACHED"
    except BaseException as exc:
        reason = f"OWNER_EXCEPTION_{type(exc).__name__}_{exc}"
    finally:
        c_code = terminate_owned(collector_proc)
        g_code = terminate_owned(gate_proc)
        if collector_log:
            collector_log.close()
        gate_log.close()
        valid_start_file = root / "collector" / "valid_window_start.json"
        actual_valid_start = None
        if valid_start_file.is_file():
            try:
                start_data = json.loads(valid_start_file.read_text(encoding="utf-8"))
                actual_valid_start = start_data.get("valid_start_epoch")
            except Exception:
                pass
        record.update(status="STOPPED", exit_reason=reason, owner_finished_epoch=time.time(),
                      collector_exit_code=c_code, gate_supervisor_exit_code=g_code,
                      p4_present_at_stop=p4.exists(),
                      collector_valid_start_epoch=actual_valid_start)
        atomic_json(root / "owner_state.json", record)
    print(json.dumps(record, sort_keys=True))
    return 0 if reason in ("COLLECTOR_EXIT_0", "HARD_DEADLINE_REACHED") else 1


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("run", choices=["run"])
    p.add_argument("--work-dir", required=True)
    p.add_argument("--package-root", required=True)
    p.add_argument("--deps", required=True)
    p.add_argument("--p4-marker", default="/data/census_work/P4_WINDOW")
    p.add_argument("--docker-container", required=True)
    p.add_argument("--ss-use-sudo", action="store_true")
    return owner(p.parse_args())


if __name__ == "__main__":
    sys.exit(main())
