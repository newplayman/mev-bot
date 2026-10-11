# T114: mode is option, positional --execute was rejected by argparse.
#!/usr/bin/env python3
"""Safely request the live Mac NC launcher to stop at its current child boundary."""
from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
import time
from dataclasses import dataclass


@dataclass(frozen=True)
class Proc:
    pid: int
    ppid: int
    start: str
    state: str
    command: str


class ProcTable:
    def get(self, pid: int) -> Proc | None:
        r = subprocess.run(
            ["ps", "-ww", "-p", str(pid), "-o", "pid=,ppid=,lstart=,state=,command="],
            text=True, capture_output=True, check=False,
        )
        line = r.stdout.strip()
        if r.returncode or not line:
            return None
        fields = line.split(None, 8)
        if len(fields) != 9:
            raise RuntimeError(f"cannot parse ps identity for pid={pid}")
        return Proc(int(fields[0]), int(fields[1]), " ".join(fields[2:7]), fields[7], fields[8])

    def children(self, pid: int) -> list[int]:
        r = subprocess.run(["pgrep", "-P", str(pid)], text=True, capture_output=True, check=False)
        return sorted(int(x) for x in r.stdout.split() if x.isdigit())


def same(table: ProcTable, pin: Proc) -> bool:
    cur = table.get(pin.pid)
    return cur is not None and (cur.pid, cur.ppid, cur.start, cur.command) == (pin.pid, pin.ppid, pin.start, pin.command)


def require_matches(table: ProcTable, pid: int, contains: str, label: str) -> Proc:
    p = table.get(pid)
    if p is None or contains not in p.command:
        raise RuntimeError(f"{label} command/identity mismatch; no signal sent")
    return p


def run(mode: str, runner_pid: int, launcher_pid: int, child_pid: int, max_wait: int,
        table: ProcTable | None = None, sleeper=time.sleep, monotonic=time.monotonic,
        signal_fn=os.kill, aggregate_wait: int = 240) -> int:
    table = table or ProcTable()
    runner = require_matches(table, runner_pid, "CAMPAIGN_RUNNER_T086.py", "runner")
    launcher = require_matches(table, launcher_pid, "nc_launch.py", "launcher")
    child = require_matches(table, child_pid, "evm_arb_census.py", "child")
    if "--data-dir" not in launcher.command or "campaign_20261011T064927Z" not in launcher.command:
        raise RuntimeError("launcher campaign arguments mismatch; no signal sent")
    if "--chain-id" not in child.command or "campaign_20261011T064927Z" not in child.command:
        raise RuntimeError("child campaign arguments mismatch; no signal sent")
    if launcher.ppid != runner.pid or child.ppid != launcher.pid:
        raise RuntimeError("PPID chain mismatch; no signal sent")
    children = table.children(launcher.pid)
    if children != [child.pid]:
        raise RuntimeError(f"DEGENERATE: expected one child [{child.pid}], found {children}; no signal sent")
    print(f"runner pid={runner.pid} ppid={runner.ppid} start={runner.start} command={runner.command}")
    print(f"launcher pid={launcher.pid} ppid={launcher.ppid} start={launcher.start} command={launcher.command}")
    print(f"child pid={child.pid} ppid={child.ppid} start={child.start} command={child.command}")
    print(f"action={'dry-run only' if mode == '--dry-run' else 'STOP launcher; await child Z; TERM+CONT launcher; await runner+launcher exit'} max_wait_s={max_wait}")
    if mode == "--dry-run":
        return 0
    for pin in (runner, launcher, child):
        if not same(table, pin):
            raise RuntimeError("PID identity changed during preflight; no signal sent")
    if table.children(launcher.pid) != [child.pid]:
        raise RuntimeError("child set changed during preflight; no signal sent")

    stopped = False
    try:
        signal_fn(launcher.pid, signal.SIGSTOP)
        stopped = True
        # A stopped parent cannot reap the child. Only the exact pinned child in Z
        # proves a natural boundary; disappearance/race is ambiguous and aborts.
        deadline = monotonic() + max_wait
        while True:
            if not same(table, launcher):
                raise RuntimeError("launcher identity changed while paused")
            current = table.get(child.pid)
            if current is None or (current.pid, current.ppid, current.start) != (child.pid, child.ppid, child.start):
                raise RuntimeError(f"pinned child disappeared or PID was reused; expected={(child.pid, child.ppid, child.start)} observed={current}; launcher resumed, no TERM sent")
            if current.state.startswith("Z"):
                break
            if current.command != child.command:
                raise RuntimeError("child command changed while live; launcher resumed, no TERM sent")
            if current.ppid != launcher.pid:
                raise RuntimeError("child PPID changed before natural exit")
            if table.children(launcher.pid) != [child.pid]:
                raise RuntimeError("child set changed while paused")
            if monotonic() >= deadline:
                raise TimeoutError("child boundary timeout; launcher resumed, no TERM sent")
            sleeper(0.25)

        # TERM is queued to the paused launcher only after its child is a zombie.
        signal_fn(launcher.pid, signal.SIGTERM)
        signal_fn(launcher.pid, signal.SIGCONT)
        stopped = False
        deadline = monotonic() + aggregate_wait
        while monotonic() < deadline:
            if table.get(launcher.pid) is None and table.get(runner.pid) is None:
                print("launcher and runner exited; natural child boundary and parent reaping observed")
                return 0
            # PID reuse is treated as exit only for the pinned original identity.
            if not same(table, launcher) and table.get(launcher.pid) is not None:
                raise RuntimeError("launcher PID reused while awaiting exit")
            if not same(table, runner) and table.get(runner.pid) is not None:
                raise RuntimeError("runner PID reused while awaiting exit")
            sleeper(0.5)
        raise TimeoutError("launcher/runner aggregate exit timeout; no process was killed")
    finally:
        if stopped and same(table, launcher):
            signal_fn(launcher.pid, signal.SIGCONT)
            print("recovery=SIGCONT original launcher")


def main() -> int:
    ap = argparse.ArgumentParser()
    group=ap.add_mutually_exclusive_group()
    group.add_argument("--execute", action="store_true")
    group.add_argument("--dry-run", action="store_true")
    ap.add_argument("runner_pid", type=int)
    ap.add_argument("launcher_pid", type=int)
    ap.add_argument("child_pid", type=int)
    ap.add_argument("--max-wait", type=int, default=7200)
    ap.add_argument("--aggregate-wait", type=int, default=240)
    a = ap.parse_args()
    if min(a.runner_pid, a.launcher_pid, a.child_pid) < 1 or min(a.max_wait, a.aggregate_wait) < 1:
        ap.error("PIDs and bounded waits must be positive")
    try:
        def interrupted(signum, _frame):
            raise InterruptedError(f"received signal {signum}; recovery path will resume the pinned launcher")
        signal.signal(signal.SIGINT, interrupted)
        signal.signal(signal.SIGTERM, interrupted)
        return run("--execute" if a.execute else "--dry-run", a.runner_pid, a.launcher_pid, a.child_pid, a.max_wait, aggregate_wait=a.aggregate_wait)
    except Exception as exc:
        print(f"handover=ABORT reason={type(exc).__name__}:{exc}", file=sys.stderr)
        return 5


if __name__ == "__main__":
    raise SystemExit(main())
