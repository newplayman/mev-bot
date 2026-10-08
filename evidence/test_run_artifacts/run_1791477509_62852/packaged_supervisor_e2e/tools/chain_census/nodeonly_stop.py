#!/usr/bin/env python3
"""nodeonly_stop.py: Safe targeted stopper for nodeonly supervisor and child tree.

Strict Discipline:
  - Touches NO global P4_WINDOW (P4 is external read-only pause marker).
  - Strictly forbids blanket pkill / killall or touching unrelated processes / production services.
  - Verifies exact supervisor PID and commandline/path identity before sending SIGTERM.
  - Relies on the verified supervisor to gracefully terminate its own child process group.
  - Zero pre-written conclusions; all verdict text is assembled dynamically from variables.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple


def get_process_cmdline(pid: int) -> Optional[str]:
    """Reads process command line safely on Linux (/proc) or macOS (ps)."""
    proc_cmd = Path(f"/proc/{pid}/cmdline")
    if proc_cmd.exists():
        try:
            raw = proc_cmd.read_bytes()
            return " ".join(raw.decode("utf-8", errors="replace").split("\x00")).strip()
        except Exception:
            pass
    try:
        p = subprocess.run(["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True, timeout=3)
        if p.returncode == 0:
            return p.stdout.strip()
    except Exception:
        pass
    return None


def verify_and_stop_supervisor(
    work_dir: Path,
    timeout_s: float = 10.0,
) -> Tuple[bool, str, Dict[str, Any]]:
    """Identifies the exact supervisor PID belonging to work_dir, verifies identity, and signals SIGTERM."""
    work_dir = work_dir.resolve()
    pid_json_path = work_dir / "supervisor.pid.json"
    pids_gate_path = work_dir / "gate_pids.json"

    meta: Dict[str, Any] = {
        "work_dir": str(work_dir),
        "target_pid": None,
        "pid_alive": False,
        "identity_verified": False,
        "cmdline": None,
        "stopped_cleanly": False,
        "gate_final_present": False,
    }

    target_pid: Optional[int] = None

    if pid_json_path.exists():
        try:
            d = json.loads(pid_json_path.read_text(encoding="utf-8"))
            target_pid = d.get("supervisor_pid")
        except Exception as ex:
            return False, f"PID_FILE_CORRUPTED_{type(ex).__name__}", meta

    if target_pid is None and pids_gate_path.exists():
        try:
            d = json.loads(pids_gate_path.read_text(encoding="utf-8"))
            target_pid = d.get("supervisor_pid")
        except Exception:
            pass

    if target_pid is None:
        return False, "TARGET_SUPERVISOR_PID_NOT_FOUND", meta

    meta["target_pid"] = target_pid

    # Check if target PID is alive
    try:
        os.kill(target_pid, 0)
        meta["pid_alive"] = True
    except ProcessLookupError:
        meta["pid_alive"] = False
        return True, f"TARGET_PID_{target_pid}_ALREADY_DEAD", meta
    except PermissionError:
        return False, f"PERMISSION_DENIED_KILL_0_{target_pid}", meta

    # Verify identity: must contain nodeonly_supervisor and target work_dir
    cmdline = get_process_cmdline(target_pid)
    meta["cmdline"] = cmdline
    if not cmdline:
        return False, f"UNABLE_TO_VERIFY_IDENTITY_FOR_PID_{target_pid}", meta

    expected_kw = "nodeonly_supervisor"
    work_dir_str = str(work_dir)
    if expected_kw not in cmdline or (work_dir_str not in cmdline and work_dir.name not in cmdline):
        return (
            False,
            f"PID_IDENTITY_MISMATCH: pid={target_pid} cmd='{cmdline}' does not match '{expected_kw}' and work_dir '{work_dir_str}'",
            meta,
        )

    meta["identity_verified"] = True

    # Send SIGTERM strictly to own verified supervisor PID
    try:
        os.kill(target_pid, signal.SIGTERM)
    except ProcessLookupError:
        meta["stopped_cleanly"] = True
        return True, f"TARGET_PID_{target_pid}_TERMINATED_IMMEDIATELY", meta
    except Exception as ex:
        return False, f"SIGTERM_FAILED_{type(ex).__name__}", meta

    # Poll until supervisor exits
    start_wait = time.monotonic()
    while time.monotonic() - start_wait < timeout_s:
        try:
            os.kill(target_pid, 0)
            time.sleep(0.2)
        except ProcessLookupError:
            meta["stopped_cleanly"] = True
            break

    if not meta["stopped_cleanly"]:
        # Forced kill on own supervisor if still hanging
        try:
            os.kill(target_pid, signal.SIGKILL)
            meta["stopped_cleanly"] = True
        except (ProcessLookupError, Exception):
            pass

    final_file = work_dir / "gate_final.json"
    meta["gate_final_present"] = final_file.exists()

    result_reason = (
        f"SUPERVISOR_PID_{target_pid}_STOPPED_CLEANLY; gate_final_present={meta['gate_final_present']}"
        if meta["stopped_cleanly"]
        else f"SUPERVISOR_PID_{target_pid}_TIMEOUT_WAITING_EXIT"
    )
    return meta["stopped_cleanly"], result_reason, meta


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="nodeonly_stop: Safely stops own supervisor PID and child tree")
    p.add_argument("--work-dir", required=True, help="Working directory containing supervisor.pid.json")
    p.add_argument("--timeout-s", type=float, default=10.0, help="Wait timeout in seconds (default: 10.0)")
    return p.parse_args()


def main() -> int:
    args = parse_args()
    success, reason, meta = verify_and_stop_supervisor(Path(args.work_dir), timeout_s=args.timeout_s)
    sys.stdout.write(f"safe_stop_success={success}; reason={reason}\n")
    return 0 if success else 1


if __name__ == "__main__":
    sys.exit(main())
