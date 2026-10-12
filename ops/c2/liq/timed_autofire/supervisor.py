#!/usr/bin/env python3
"""Fail-closed persistent C006 round supervisor. It never bypasses the watcher gates."""
from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

import watcher


def atomic(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("." + path.name + ".tmp")
    with tmp.open("w") as f:
        json.dump(obj, f, sort_keys=True); f.write("\n"); f.flush(); os.fsync(f.fileno())
    os.replace(tmp, path)


def append(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n")
        f.flush(); os.fsync(f.fileno())


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")


def stop_present(paths: list[str]) -> str | None:
    return next((p for p in paths if Path(p).exists()), None)


def validate(cfg: dict, state: dict) -> str | None:
    if stop_present(cfg["stop_paths"]): return "STOP present: " + str(stop_present(cfg["stop_paths"]))
    if time.time() >= float(cfg["hard_cutoff_epoch"]): return "hard cutoff reached"
    if state.get("stopped"): return "watcher persistent stopped state"
    if watcher.attempts_today(state) >= int(cfg.get("daily_attempt_cap", 20)): return "daily attempt cap"
    try:
        digest = hashlib.sha256(Path(cfg["runner_path"]).read_bytes()).hexdigest()
        if digest != cfg["runner_sha256"]: return "runner SHA mismatch"
        journal = Path(cfg["journal_path"])
        if journal.exists():
            for line in journal.read_text().splitlines():
                if line: json.loads(line)
    except (OSError, ValueError, json.JSONDecodeError): return "journal/SHA unreadable or inconsistent"
    try:
        watcher_cfg = json.loads(Path(cfg["watcher_config"]).read_text())
        if not watcher.budget_ok(watcher_cfg): return "budget unknown or cap exceeded"
    except (OSError, ValueError, KeyError, TypeError): return "watcher/budget config unknown"
    return None


def terminate_owned(proc: subprocess.Popen, grace: float) -> int | None:
    if proc.poll() is not None: return proc.returncode
    try: os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError: pass
    try: return proc.wait(timeout=grace)
    except subprocess.TimeoutExpired: return None  # Never hard-kill or retry an uncertain child.


def run(cfg: dict, clock=time.time, sleep=time.sleep) -> int:
    state_path = Path(cfg["supervisor_state"])
    state = json.loads(state_path.read_text()) if state_path.exists() else {
        "version": 1, "rounds": [], "stopped": False, "next_round_at": 0,
        "hour_launches": [], "day_attempts": {}}
    if state.get("stopped"): return 3
    while clock() < float(cfg["hard_cutoff_epoch"]):
        reason = validate(cfg, state)
        if reason:
            state.update(stopped=True, stop_reason=reason, updated_at=now_iso()); atomic(state_path, state)
            append(Path(cfg["event_log"]), {"ts": now_iso(), "message": "[BLOCKED] C006 supervisor " + reason})
            return 3
        delay = max(float(state.get("next_round_at", 0)) - clock(), 0)
        if delay: sleep(min(delay, float(cfg.get("poll_seconds", 1)))); continue
        hour = [t for t in state.get("hour_launches", []) if clock() - t < 3600]
        if len(hour) >= int(cfg.get("hourly_renewal_cap", 4)):
            state["hour_launches"] = hour; atomic(state_path, state); sleep(1); continue
        # Reserve before spawn: a crash cannot create a burst on restart.
        stamp = clock(); hour.append(stamp); state["hour_launches"] = hour
        day = dt.datetime.fromtimestamp(stamp, dt.timezone.utc).date().isoformat()
        state.setdefault("day_attempts", {})[day] = int(state["day_attempts"].get(day, 0)) + 1
        if state["day_attempts"][day] > int(cfg.get("daily_supervisor_round_cap", 20)):
            state.update(stopped=True, stop_reason="daily supervisor round cap", updated_at=now_iso())
            atomic(state_path, state); return 3
        state["next_round_at"] = stamp + max(5, float(cfg.get("min_renewal_spacing_s", 5)))
        state["rounds"].append({"pid": None, "started_at": now_iso(), "status": "RESERVED"})
        atomic(state_path, state)
        round_deadline = min(clock() + min(2700, int(cfg.get("round_seconds", 2700))),
                             float(cfg["hard_cutoff_epoch"]))
        child = subprocess.Popen(cfg["watcher_argv"] + ["--round-deadline-epoch", str(round_deadline)], start_new_session=True, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
        state["rounds"][-1].update(pid=child.pid, status="RUNNING"); atomic(state_path, state)
        while child.poll() is None:
            if stop_present(cfg["stop_paths"]):
                code = terminate_owned(child, float(cfg.get("term_grace_s", 5)))
                state["rounds"][-1].update(status="STOPPED", exit_code=code, finished_at=now_iso())
                state.update(stopped=True, stop_reason="STOP appeared during owned round",
                             child_exit=code, updated_at=now_iso()); atomic(state_path, state)
                append(Path(cfg["event_log"]), {"ts": now_iso(), "message": "[BLOCKED] C006 supervisor STOP during round"})
                return 3
            if clock() >= float(cfg["hard_cutoff_epoch"]):
                code = terminate_owned(child, float(cfg.get("term_grace_s", 5)))
                state.update(stopped=True, stop_reason="hard cutoff during round", child_exit=code); atomic(state_path, state)
                return 3
            sleep(min(2, float(cfg.get("poll_seconds", 1))))
        code = child.wait()  # Actual status from this Popen only; adopted/gone PID is never normal.
        ws = json.loads(Path(cfg["watcher_state"]).read_text())
        state["rounds"][-1].update(exit_code=code, finished_at=now_iso())
        failure = validate(cfg, ws)
        normal = code == 0 and ws.get("round_exit", {}).get("kind") == "NORMAL_DEADLINE" and not failure and not ws.get("stopped") and not ws.get("terminal_failure")
        if not normal:
            why = failure or ws.get("terminal_failure") or ("watcher stopped" if ws.get("stopped") else "exit status UNKNOWN/non-normal")
            state.update(stopped=True, stop_reason=why, updated_at=now_iso());
            state["rounds"][-1]["status"] = "TERMINAL"
            atomic(state_path, state)
            append(Path(cfg["event_log"]), {"ts": now_iso(), "message": "[BLOCKED] C006 supervisor " + why})
            return 3
        state["rounds"][-1]["status"] = "NORMAL_DEADLINE"
        atomic(state_path, state)
        state = json.loads(state_path.read_text())
        sleep(max(5, float(cfg.get("min_renewal_spacing_s", 5))))
    state.update(stopped=True, stop_reason="hard cutoff reached", updated_at=now_iso()); atomic(state_path, state)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(); ap.add_argument("--config", required=True); args = ap.parse_args()
    cfg = json.loads(Path(args.config).read_text())
    lock = Path(cfg["supervisor_lock"]); lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("a+") as f:
        try: fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError: return 4
        Path(cfg["supervisor_pid"]).write_text(str(os.getpid()) + "\n")
        return run(cfg)


if __name__ == "__main__": raise SystemExit(main())
