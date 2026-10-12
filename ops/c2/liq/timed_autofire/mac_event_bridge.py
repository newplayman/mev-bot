#!/usr/bin/env python3
"""Bounded Mac-side transport: mirror Ohio event records to local log/notify/C109 results."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import subprocess
import shlex
import sys
import tempfile
import time

REMOTE_READ = '''import json, os, sys
p, offset, limit = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
with open(p, "rb") as f:
 f.seek(offset); data=f.read(limit)
print(json.dumps({"next": offset+len(data), "data": data.decode("utf-8", "strict")}))
'''


def atomic(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".bridge-")
    with os.fdopen(fd, "w") as f:
        json.dump(value, f, sort_keys=True); f.write("\n"); f.flush(); os.fsync(f.fileno())
    os.replace(name, path)


def append(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, sort_keys=True, separators=(",", ":"))+"\n")
        f.flush(); os.fsync(f.fileno())


def main() -> int:
    ap = argparse.ArgumentParser(); ap.add_argument("--config", required=True); ap.add_argument("--round-deadline-epoch", type=float)
    a = ap.parse_args(); cfg = json.loads(Path(a.config).read_text())
    lock_path = Path(cfg["guard_lock"]); lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+") as lock:
        try: fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError: return 4
        pid = Path(cfg["pid_file"]); pid.parent.mkdir(parents=True, exist_ok=True); pid.write_text(str(os.getpid())+"\n")
        state_path = Path(cfg["state_file"])
        state = json.loads(state_path.read_text()) if state_path.exists() else {"offset": 0}
        state.pop("round_exit", None)
        state.setdefault("started_at", time.time())
        atomic(state_path, state)
        deadline = (min(float(cfg["deadline_epoch"]), a.round_deadline_epoch) if a.round_deadline_epoch else
                    min(float(cfg["deadline_epoch"]), float(state["started_at"]) + min(2700, int(cfg.get("max_runtime_seconds", 2700)))))
        while time.time() < deadline:
            cmd = [cfg["ssh_bin"], "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
                   *cfg.get("ssh_args", []), cfg["destination"],
                   shlex.join(["python3", "-c", REMOTE_READ, cfg["remote_events"], str(state["offset"]), "1048576"])]
            try:
                cp = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=8, check=False)
                if cp.returncode:
                    raise RuntimeError("remote event read failed")
                response = json.loads(cp.stdout)
                data = response["data"]
                consumed = 0
                for line in data.splitlines(keepends=True):
                    if not line.endswith("\n"):
                        break
                    event = json.loads(line)
                    append(Path(cfg["local_event_log"]), event)
                    msg = event.get("message", "")
                    if msg.startswith(("[DONE]", "[BLOCKED]")):
                        notify = subprocess.run([cfg["notify_bin"], msg], stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=8, check=False)
                        if notify.returncode:
                            raise RuntimeError("local t2-notify failed")
                    result = event.get("probe_result")
                    if isinstance(result, dict):
                        append(Path(cfg["probe_results_path"]), result)
                    consumed += len(line.encode("utf-8"))
                state["offset"] += consumed
                state["remote_size_seen"] = response["next"]
                state["lag_bytes"] = max(0, int(response["next"]) - state["offset"])
                atomic(state_path, state)
            except Exception as e:
                state["last_error"] = f"{type(e).__name__}: {e}"
                state["terminal_failure"] = state["last_error"]
                state["last_status"] = "UNKNOWN"
                state["round_exit"] = {"kind": "TERMINAL", "at": time.time()}
                atomic(state_path, state)
                print("[BLOCKED] event bridge " + state["last_error"], file=sys.stderr, flush=True)
                return 2
            time.sleep(max(1, min(10, int(cfg.get("poll_seconds", 2)))))
        state["round_exit"] = {"kind": "NORMAL_DEADLINE", "at": time.time()}
        state["last_status"] = "NORMAL_DEADLINE"
        state.pop("terminal_failure", None)
        state.pop("last_error", None)
        atomic(state_path, state)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
