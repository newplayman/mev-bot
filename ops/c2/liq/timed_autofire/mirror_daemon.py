#!/usr/bin/env python3
"""Bounded append-only Mac-to-Ohio C109 mirror; never connects to a feed."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import shlex
import sys
import tempfile
import time

REMOTE = '''import json, os, sys
p, offset, expected_ino = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
try:
 st = os.stat(p)
 if st.st_size != offset or (expected_ino and st.st_ino != expected_ino): raise SystemExit("REMOTE_CONFLICT")
except FileNotFoundError:
 if offset or expected_ino: raise SystemExit("REMOTE_MISSING")
 os.makedirs(os.path.dirname(p), exist_ok=True); open(p, "xb").close()
st = os.stat(p); data = sys.stdin.buffer.read()
with open(p, "ab") as f:
 f.write(data); f.flush(); os.fsync(f.fileno())
st = os.stat(p); print(json.dumps({"ino": st.st_ino, "size": st.st_size}))
'''


def atomic(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".mirror-")
    with os.fdopen(fd, "w") as f:
        json.dump(obj, f, sort_keys=True)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(name, path)


def sync_once(cfg: dict, state: dict) -> None:
    source = Path(cfg["source"])
    st = source.stat()
    if state.get("source_ino") not in (None, st.st_ino) or st.st_size < state["offset"]:
        raise RuntimeError("source inode changed or truncated")
    if cfg.get("source_prefix") and not str(source).startswith(cfg["source_prefix"]):
        raise RuntimeError("source path prefix mismatch")
    with source.open("rb") as f:
        f.seek(state["offset"])
        data = f.read(1_048_576)
    if not data:
        state["source_ino"] = st.st_ino
        return
    cmd = [cfg["ssh_bin"], "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
           *cfg.get("ssh_args", []), cfg["destination"],
           shlex.join(["python3", "-c", REMOTE, cfg["remote_path"],
                       str(state["offset"]), str(state.get("remote_ino", 0))])]
    result = subprocess.run(cmd, input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            timeout=8, check=False)
    if result.returncode:
        raise RuntimeError("remote append failed; " + result.stderr.decode(errors="replace")[:300])
    meta = json.loads(result.stdout)
    if meta["size"] != state["offset"] + len(data):
        raise RuntimeError("remote size acknowledgement mismatch")
    state.update(source_ino=st.st_ino, offset=meta["size"], remote_ino=meta["ino"],
                 sha256=hashlib.sha256(data).hexdigest(), last_ok=time.time(),
                 lag_bytes=max(0, source.stat().st_size-meta["size"]))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--round-deadline-epoch", type=float)
    a = ap.parse_args()
    cfg = json.loads(Path(a.config).read_text())
    deadline = min(float(cfg["deadline_epoch"]), a.round_deadline_epoch) if a.round_deadline_epoch else float(cfg["deadline_epoch"])
    lock_path = Path(cfg["guard_lock"])
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+") as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 4
        pid_file = Path(cfg["pid_file"])
        pid_file.parent.mkdir(parents=True, exist_ok=True)
        pid_file.write_text(str(os.getpid()) + "\n")
        state_path = Path(cfg["state_file"])
        state = json.loads(state_path.read_text()) if state_path.exists() else {"offset": 0}
        state.pop("round_exit", None)
        state.setdefault("started_at", time.time())
        atomic(state_path, state)
        if a.round_deadline_epoch is None:
            deadline = min(deadline, float(state["started_at"]) + min(2700, int(cfg.get("max_runtime_seconds", 2700))))
        while time.time() < deadline:
            if not Path(cfg["source"]).exists():
                time.sleep(max(1, min(10, int(cfg.get("poll_seconds", 2)))))
                continue
            try:
                sync_once(cfg, state)
                atomic(state_path, state)
            except Exception as e:
                state["last_error"] = f"{type(e).__name__}: {e}"
                state["terminal_failure"] = state["last_error"]
                state["last_status"] = "UNKNOWN"
                state["round_exit"] = {"kind": "TERMINAL", "at": time.time()}
                state["lag_bytes"] = max(0, Path(cfg["source"]).stat().st_size - state["offset"])
                atomic(state_path, state)
                print("[BLOCKED] mirror " + state["last_error"], file=sys.stderr, flush=True)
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
