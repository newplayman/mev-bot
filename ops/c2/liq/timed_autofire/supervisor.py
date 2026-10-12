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
    if stop_present(cfg["stop_paths"]): return "PROBE_STOP present: " + str(stop_present(cfg["stop_paths"]))
    if time.time() >= float(cfg["hard_cutoff_epoch"]): return "hard cutoff reached"
    financial = json.loads(Path(cfg["watcher_state"]).read_text())
    if financial.get("stopped"): return "watcher persistent stopped state"
    if financial.get("terminal_failure"): return "watcher terminal failure: " + str(financial["terminal_failure"])
    state = financial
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


def remote_probe_stop(cfg: dict) -> tuple[bool | None, str]:
    argv = [cfg["ssh_bin"], "-T", "-i", cfg["ssh_key_path"], "-o", "BatchMode=yes",
            "-o", "ConnectTimeout=3", cfg["ssh_destination"],
            "python3 -c " + __import__("shlex").quote(
                "import os; print('STOP' if os.path.exists(" + repr(cfg["remote_probe_stop_path"]) + ") else 'CLEAR')")]
    try:
        cp = subprocess.run(argv, capture_output=True, timeout=4, check=False)
    except (OSError, subprocess.TimeoutExpired): return None, "remote STOP check UNKNOWN"
    if cp.returncode: return None, "remote STOP check UNKNOWN"
    out = cp.stdout.decode(errors="replace").strip()
    return (True, "remote PROBE_STOP") if out == "STOP" else ((False, "") if out == "CLEAR" else (None, "remote STOP check UNKNOWN"))


def normal_job_exit(code: int, state: dict) -> bool:
    """Use the captured child result; historical helper errors cannot veto a normal round."""
    if code != 0 or state.get("round_exit", {}).get("kind") != "NORMAL_DEADLINE" or state.get("stopped"):
        state["last_status"] = "UNKNOWN"
        return False
    state["last_status"] = "NORMAL_DEADLINE"
    state.pop("terminal_failure", None)
    state.pop("last_error", None)
    return True


def run_jobs(cfg: dict, clock=time.time, sleep=time.sleep) -> int:
    """Own and renew concurrent Ohio/Mac jobs; each job's existing state file is preserved."""
    path = Path(cfg["supervisor_state"])
    state = json.loads(path.read_text()) if path.exists() else {"version": 1, "stopped": False, "jobs": {}, "hour_launches": []}
    # A reservation without a known child status is never adopted as normal or relaunched.
    if any(j.get("rounds") and j["rounds"][-1].get("status") in ("RESERVED", "RUNNING") for j in state.get("jobs", {}).values()):
        state.update(stopped=True, stop_reason="supervisor restart with child status UNKNOWN"); atomic(path, state); return 3
    if state.get("stopped"): return 3
    if float(state.get("next_launch_at", 0)) > clock(): sleep(float(state["next_launch_at"]) - clock())
    children = {}
    try:
        if cfg.get("financial_validation", True):
            reason = validate(cfg, state)
            if reason: raise RuntimeError(reason)
        for j in cfg["jobs"]:
            if j.get("stop_mode", "local") == "local" and stop_present(j["stop_paths"]): raise RuntimeError("PROBE_STOP present before launch")
            if j.get("stop_mode") == "remote":
                remote, why = remote_probe_stop(j)
                if remote is None or remote: raise RuntimeError(why or "remote PROBE_STOP")
        for job in cfg["jobs"]:
            jstate = state.setdefault("jobs", {}).setdefault(job["name"], {"rounds": []})
            duration = int(job.get("first_round_seconds", cfg.get("round_seconds", 2700))) if not jstate["rounds"] else int(job.get("round_seconds", cfg.get("round_seconds", 2700)))
            jstate["rounds"].append({"status": "RESERVED", "started_at": now_iso()}); atomic(path, state)
            child = subprocess.Popen(job["argv"] + ["--round-deadline-epoch", str(min(clock()+min(2700, duration), float(cfg["hard_cutoff_epoch"])))],
                                     start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            children[job["name"]] = child
            jstate["rounds"][-1].update(pid=child.pid, status="RUNNING")
            atomic(path, state)
        while children:
            now = clock()
            if now >= float(cfg["hard_cutoff_epoch"]): raise RuntimeError("hard cutoff reached")
            bad = validate(cfg, state) if cfg.get("financial_validation", True) else None
            stop_cfg = next((j for j in cfg["jobs"] if j.get("stop_mode", "local") == "local"), None)
            stop = stop_present(stop_cfg["stop_paths"]) if stop_cfg else None
            remote_cfg = next((j for j in cfg["jobs"] if j.get("stop_mode") == "remote"), None)
            if remote_cfg:
                remote, why = remote_probe_stop(remote_cfg)
                if remote is None: raise RuntimeError(why)
                if remote: raise RuntimeError(why)
            if bad or stop: raise RuntimeError(bad or ("PROBE_STOP present: " + str(stop)))
            for name, child in list(children.items()):
                if child.poll() is None: continue
                code = child.wait(); job = next(j for j in cfg["jobs"] if j["name"] == name)
                js = json.loads(Path(job["state_path"]).read_text())
                jr = state["jobs"][name]["rounds"][-1]
                jr.update(exit_code=code, finished_at=now_iso())
                normal = normal_job_exit(code, js)
                atomic(Path(job["state_path"]), js)
                state["jobs"][name]["last_status"] = js["last_status"]
                if not normal: raise RuntimeError(name + " exit UNKNOWN/non-normal")
                jr["status"] = "NORMAL_DEADLINE"; del children[name]
                hour = [t for t in state.get("hour_launches", []) if now-t < 3600]
                while len(hour) >= int(cfg.get("hourly_renewal_cap", 4)) and clock() < float(cfg["hard_cutoff_epoch"]):
                    sleep(min(max(1, float(cfg.get("poll_seconds", 2))), max(1, hour[0]+3600-clock())))
                    now = clock(); hour = [t for t in hour if now-t < 3600]
                if clock() >= float(cfg["hard_cutoff_epoch"]): raise RuntimeError("hard cutoff reached")
                sleep(max(5, float(cfg.get("min_renewal_spacing_s", 5))))
                job = next(j for j in cfg["jobs"] if j["name"] == name)
                restart_reason = validate(cfg, state) if cfg.get("financial_validation", True) else None
                if restart_reason: raise RuntimeError(restart_reason)
                if job.get("stop_mode", "local") == "local" and stop_present(job["stop_paths"]): raise RuntimeError("PROBE_STOP before renewal")
                if job.get("stop_mode", "local") == "remote":
                    remote, why = remote_probe_stop(job)
                    if remote is None or remote: raise RuntimeError(why or "remote PROBE_STOP")
                stamp = clock(); hour.append(stamp); state["hour_launches"] = hour
                state["next_launch_at"] = stamp + max(5, float(cfg.get("min_renewal_spacing_s", 5)))
                state["jobs"][name]["rounds"].append({"status": "RESERVED", "started_at": now_iso()}); atomic(path, state)
                sleep(max(5, float(cfg.get("min_renewal_spacing_s", 5))))
                gate = validate(cfg, state) if cfg.get("financial_validation", True) else None
                if gate: raise RuntimeError(gate)
                if job.get("stop_mode", "local") == "local" and stop_present(job["stop_paths"]): raise RuntimeError("PROBE_STOP before renewal spawn")
                if job.get("stop_mode") == "remote":
                    remote, why = remote_probe_stop(job)
                    if remote is None or remote: raise RuntimeError(why or "remote PROBE_STOP before renewal spawn")
                child = subprocess.Popen(job["argv"] + ["--round-deadline-epoch", str(min(clock()+min(2700, int(job.get("round_seconds", cfg.get("round_seconds", 2700)))), float(cfg["hard_cutoff_epoch"])))], start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                state["jobs"][name]["rounds"][-1].update(pid=child.pid, status="RUNNING"); atomic(path, state); children[name] = child
            sleep(min(2, float(cfg.get("poll_seconds", 1))))
        return 0
    except Exception as e:
        # Preserve evidence and stop only process groups launched by this supervisor.
        exits = {name: terminate_owned(p, float(cfg.get("term_grace_s", 5))) for name, p in children.items()}
        for name, code in exits.items():
            state["jobs"][name]["rounds"][-1].update(status="STOPPED", exit_code=code, finished_at=now_iso())
        state.update(stopped=True, stop_reason=str(e), child_exits=exits, updated_at=now_iso()); atomic(path, state)
        append(Path(cfg["event_log"]), {"ts": now_iso(), "message": "[BLOCKED] C006 supervisor " + str(e)})
        return 3


def terminate_owned(proc: subprocess.Popen, grace: float) -> int | None:
    if proc.poll() is not None: return proc.returncode
    try: os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError: pass
    try: return proc.wait(timeout=grace)
    except subprocess.TimeoutExpired: return None  # Never hard-kill or retry an uncertain child.


def run(cfg: dict, clock=time.time, sleep=time.sleep) -> int:
    if cfg.get("jobs"):
        return run_jobs(cfg, clock, sleep)
    state_path = Path(cfg["supervisor_state"])
    state = json.loads(state_path.read_text()) if state_path.exists() else {
        "version": 1, "rounds": [], "stopped": False, "next_round_at": 0,
        "hour_launches": [], "day_attempts": {}}
    if state.get("rounds") and state["rounds"][-1].get("status") in ("RESERVED", "RUNNING"):
        state.update(stopped=True, stop_reason="supervisor restart with child status UNKNOWN"); atomic(state_path, state); return 3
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
        renewing = bool(state["rounds"])
        if renewing and len(hour) >= int(cfg.get("hourly_renewal_cap", 4)):
            state["hour_launches"] = hour; atomic(state_path, state); sleep(1); continue
        # Reserve before spawn: a crash cannot create a burst on restart.
        stamp = clock()
        if renewing: hour.append(stamp)
        state["hour_launches"] = hour
        day = dt.datetime.fromtimestamp(stamp, dt.timezone.utc).date().isoformat()
        state.setdefault("day_attempts", {})[day] = int(state["day_attempts"].get(day, 0)) + 1
        state.setdefault("day_attempts", {}).setdefault(day, 0)
        state["next_round_at"] = stamp + max(5, float(cfg.get("min_renewal_spacing_s", 5)))
        state["rounds"].append({"pid": None, "started_at": now_iso(), "status": "RESERVED"})
        atomic(state_path, state)
        duration = int(cfg.get("first_round_seconds", cfg.get("round_seconds", 2700))) if len(state["rounds"]) == 1 else int(cfg.get("round_seconds", 2700))
        round_deadline = min(clock() + min(2700, duration),
                             float(cfg["hard_cutoff_epoch"]))
        child = subprocess.Popen(cfg["watcher_argv"] + ["--round-deadline-epoch", str(round_deadline)], start_new_session=True, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
        state["rounds"][-1].update(pid=child.pid, status="RUNNING"); atomic(state_path, state)
        while child.poll() is None:
            try:
                watcher_state = json.loads(Path(cfg["watcher_state"]).read_text())
                active_failure = validate(cfg, state)
            except (OSError, ValueError, json.JSONDecodeError):
                watcher_state, active_failure = {}, "watcher state UNKNOWN"
            if stop_present(cfg["stop_paths"]) or active_failure or watcher_state.get("stopped") or watcher_state.get("terminal_failure"):
                code = terminate_owned(child, float(cfg.get("term_grace_s", 5)))
                state["rounds"][-1].update(status="STOPPED", exit_code=code, finished_at=now_iso())
                state.update(stopped=True, stop_reason=active_failure or watcher_state.get("terminal_failure") or "PROBE_STOP appeared during owned round",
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
        failure = validate(cfg, state)
        normal = code == 0 and ws.get("round_exit", {}).get("kind") == "NORMAL_DEADLINE" and not failure and not ws.get("stopped") and not ws.get("terminal_failure")
        if not normal:
            why = failure or ws.get("terminal_failure") or ("watcher stopped" if ws.get("stopped") else "exit status UNKNOWN/non-normal")
            state.update(stopped=True, stop_reason=why, updated_at=now_iso());
            state["rounds"][-1]["status"] = "TERMINAL"
            atomic(state_path, state)
            append(Path(cfg["event_log"]), {"ts": now_iso(), "message": "[BLOCKED] C006 supervisor " + why})
            return 3
        state["rounds"][-1]["status"] = "NORMAL_DEADLINE"
        state["next_round_at"] = stamp + max(5, float(cfg.get("min_renewal_spacing_s", 5)))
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
