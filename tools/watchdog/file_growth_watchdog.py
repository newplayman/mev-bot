#!/usr/bin/env python3
"""Standalone liveness and file growth watchdog."""

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path


def log_alert(alert_file, notify_cmd, alert_dict):
    line = json.dumps(alert_dict, ensure_ascii=False)
    print(line, flush=True)
    if alert_file:
        try:
            Path(alert_file).parent.mkdir(parents=True, exist_ok=True)
            with open(alert_file, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception as e:
            sys.stderr.write(f"Alert file write error: {e}\n")
    if notify_cmd and alert_dict.get("check") != "notify":
        detail = None
        try:
            res = subprocess.run(notify_cmd, shell=True, input=line, text=True, timeout=30, capture_output=True)
            if res.returncode != 0:
                detail = f"command failed (rc={res.returncode}): {(res.stderr or res.stdout or '').strip()}"
        except Exception as e:
            detail = f"command exception: {type(e).__name__}: {e}"
        if detail:
            log_alert(alert_file, None, {
                "ts_utc": datetime.now(timezone.utc).isoformat(), "name": alert_dict.get("name", "watchdog"),
                "level": "ALERT", "check": "notify", "target": notify_cmd, "detail": detail})


def check_process(pid, pgrep):
    if pid is not None:
        try:
            os.kill(pid, 0)
            return True, "OK", f"pid {pid} alive"
        except ProcessLookupError:
            return False, "DEAD", f"pid {pid} is dead"
        except PermissionError:
            return True, "OK", f"pid {pid} alive (perm denied on sig 0)"
        except Exception as e:
            return False, "DEAD", f"pid {pid} probe failed: {e}"
    if pgrep:
        try:
            res = subprocess.run(["pgrep", "-f", pgrep], capture_output=True, text=True)
            self_pids = {os.getpid(), os.getppid()}
            matched = [int(p) for p in res.stdout.split() if p.isdigit() and int(p) not in self_pids]
            return (True, "OK", f"pgrep '{pgrep}' matched pid(s): {matched}") if matched else (False, "DEAD", f"pgrep '{pgrep}' matched no process (DEAD)")
        except Exception as e:
            return False, "DEAD", f"pgrep probe failed: {e}"
    return True, "OK", "no process monitor"


def check_file_growth(path_str, max_stall, tstate, now):
    p = Path(path_str)
    if not p.exists():
        return False, "MISSING", f"file does not exist: {path_str}"
    try:
        cur_size, cur_mtime = p.stat().st_size, p.stat().st_mtime
    except Exception as e:
        return False, "ERROR", f"stat failed: {e}"
    last_size, last_mtime = tstate.get("last_size"), tstate.get("last_mtime", 0.0)
    last_growth = tstate.get("last_growth_ts")
    if last_size is None:
        init_ts = min(now, cur_mtime)
        tstate["last_size"], tstate["last_mtime"], tstate["last_growth_ts"] = cur_size, cur_mtime, init_ts
        stall = now - init_ts
        return (False, "STALL", f"stalled for {int(stall)}s > {int(max_stall)}s (size {cur_size}B)") if stall > max_stall else (True, "OK", f"initial check (size {cur_size}B)")
    if cur_size > last_size or cur_mtime > last_mtime:
        tstate["last_size"], tstate["last_mtime"], tstate["last_growth_ts"] = cur_size, cur_mtime, now
        return True, "OK", f"growing (size {cur_size}B)"
    stall = max(0.0, now - (last_growth if last_growth is not None else cur_mtime))
    if stall > max_stall:
        return False, "STALL", f"stalled for {int(stall)}s > {int(max_stall)}s (size {cur_size}B)"
    return True, "OK", f"no growth for {int(stall)}s <= {int(max_stall)}s"


def check_heartbeat(path_str, max_age, now):
    p = Path(path_str)
    if not p.exists():
        return False, "MISSING", f"heartbeat missing: {path_str}"
    try:
        age = now - p.stat().st_mtime
        return (False, "STALE", f"heartbeat stale: age {int(age)}s > {int(max_age)}s") if age > max_age else (True, "OK", f"heartbeat fresh: age {int(age)}s <= {int(max_age)}s")
    except Exception as e:
        return False, "ERROR", f"heartbeat stat failed: {e}"


def run_checks(args, state, now):
    checks = []
    if args.pid is not None or args.pgrep:
        target = f"pid:{args.pid}" if args.pid is not None else f"pgrep:{args.pgrep}"
        ok, sub, detail = check_process(args.pid, args.pgrep)
        checks.append(("process", target, ok, sub, detail))
    for item in (args.watch_file or []):
        path, max_stall = item.rsplit(":", 1)
        tstate = state.setdefault(f"watch_file:{path}", {})
        ok, sub, detail = check_file_growth(path, float(max_stall), tstate, now)
        checks.append(("watch_file", path, ok, sub, detail))
    for item in (args.heartbeat or []):
        path, max_age = item.rsplit(":", 1)
        ok, sub, detail = check_heartbeat(path, float(max_age), now)
        checks.append(("heartbeat", path, ok, sub, detail))
    return checks


def step(args, state, now=None):
    now = now if now is not None else time.time()
    now_iso = datetime.now(timezone.utc).isoformat()
    if args.self_heartbeat:
        try:
            Path(args.self_heartbeat).parent.mkdir(parents=True, exist_ok=True)
            Path(args.self_heartbeat).write_text(now_iso + "\n", encoding="utf-8")
        except Exception as e:
            sys.stderr.write(f"Self-heartbeat failed: {e}\n")
    for ctype, target, ok, subcode, detail in run_checks(args, state, now):
        key = f"{ctype}:{target}"
        tstate = state.setdefault(key, {})
        prev_status, cur_status = tstate.get("status", "OK"), ("OK" if ok else subcode)
        level = None
        if prev_status == "OK" and cur_status != "OK":
            level = "ALERT"
        elif prev_status != "OK" and cur_status == "OK":
            level = "RECOVERED"
        elif prev_status != "OK" and cur_status != "OK" and (now - tstate.get("last_alert_ts", 0) >= args.remind_sec):
            level = "REMIND"
        tstate["status"] = cur_status
        if level:
            tstate["last_alert_ts"] = now
            alert = {"ts_utc": now_iso, "name": args.name, "level": level, "check": ctype, "target": target, "detail": detail}
            log_alert(args.alert_file, args.notify_cmd, alert)
            if level == "ALERT" and args.stop_marker:
                try:
                    smp = Path(args.stop_marker)
                    smp.parent.mkdir(parents=True, exist_ok=True)
                    if not smp.exists():
                        smp.write_text(json.dumps(alert, ensure_ascii=False) + "\n", encoding="utf-8")
                except Exception as e:
                    sys.stderr.write(f"Stop-marker failed: {e}\n")


def load_state(path):
    if path and Path(path).exists():
        try:
            return json.loads(Path(path).read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_state(path, state):
    if path:
        try:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_text(json.dumps(state, indent=2), encoding="utf-8")
        except Exception as e:
            sys.stderr.write(f"Save state failed: {e}\n")


def build_parser():
    p = argparse.ArgumentParser(description="Standalone watchdog")
    params = [
        ("--name", {"default": "watchdog"}), ("--pid", {"type": int, "default": None}),
        ("--pgrep", {"default": None}), ("--watch-file", {"action": "append", "default": []}),
        ("--heartbeat", {"action": "append", "default": []}), ("--alert-file", {"default": None}),
        ("--stop-marker", {"default": None}), ("--state-file", {"default": None}),
        ("--notify-cmd", {"default": None}), ("--interval", {"type": float, "default": 60.0}),
        ("--remind-sec", {"type": float, "default": 1800.0}), ("--once", {"action": "store_true"}),
        ("--self-heartbeat", {"default": None}),
    ]
    for opt, kwargs in params:
        p.add_argument(opt, **kwargs)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    state = load_state(args.state_file)
    try:
        while True:
            step(args, state)
            save_state(args.state_file, state)
            if args.once:
                break
            time.sleep(args.interval)
    except KeyboardInterrupt:
        save_state(args.state_file, state)
    return 0


if __name__ == "__main__":
    sys.exit(main())
