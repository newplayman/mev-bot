#!/usr/bin/env python3
"""
ats-notify@.service helper (R18-O1).

Invoked by systemd via `OnFailure=ats-notify@%n.service` on any of this
repo's user units when that unit enters the "failed" state. Appends one
record to ~/r14_artifacts/alerts.log with a timestamp, the failed unit's
name, and a short `systemctl --user status` tail, then -- only if
$ATS_NOTIFY_CMD is set (normally via %h/.config/ats/runtime.env) -- runs that
command so an operator can wire in whatever their U26D notification channel
actually turns out to be. Per the R18 dispatch O1.3: "notification method
follows U26D's existing channel; write ~/r14_artifacts/alerts.log first when
there is no channel yet" -- alerts.log is therefore always written
regardless of whether ATS_NOTIFY_CMD is configured.

This script deliberately never raises or exits non-zero on a
notification-plumbing failure (missing systemctl, an unwritable alerts.log,
ATS_NOTIFY_CMD itself failing): an alerting side channel breaking must never
itself become a second incident, and OnFailure= firing already means
something else has already failed -- this unit's only job is best-effort
recording of that fact.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

DEFAULT_ALERTS_LOG = Path.home() / "r14_artifacts" / "alerts.log"
STATUS_TAIL_LINES = 30


def get_status_tail(unit: str, lines: int = STATUS_TAIL_LINES, runner=subprocess.run) -> str:
    """
    Runs `systemctl --user status <unit> --no-pager -l` and returns its last
    `lines` lines (stdout+stderr combined). Never raises: any failure to
    invoke systemctl at all is folded into the returned text instead, so the
    caller always has something to write to alerts.log.
    """
    try:
        proc = runner(
            ["systemctl", "--user", "status", unit, "--no-pager", "-l"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        combined = (proc.stdout or "") + (proc.stderr or "")
    except Exception as e:
        combined = f"(failed to run systemctl --user status {unit}: {type(e).__name__}: {e})"
    tail_lines = combined.splitlines()[-lines:]
    return "\n".join(tail_lines)


def format_alert(unit: str, status_tail: str, now: Optional[datetime] = None) -> str:
    now = now or datetime.now(timezone.utc)
    header = f"[{now.isoformat()}] OnFailure: unit={unit}"
    return header + "\n" + status_tail + "\n" + ("-" * 72) + "\n"


def append_alert(alerts_log: Path, alert_text: str) -> None:
    alerts_log.parent.mkdir(parents=True, exist_ok=True)
    with open(alerts_log, "a", encoding="utf-8") as f:
        f.write(alert_text)


def run_notify_cmd(unit: str, alerts_log: Path, runner=subprocess.run) -> Optional[int]:
    """
    Runs $ATS_NOTIFY_CMD, if set, with ATS_NOTIFY_UNIT and
    ATS_NOTIFY_ALERTS_LOG added to its environment so the command can
    reference either (e.g. `tail -n 5 "$ATS_NOTIFY_ALERTS_LOG" | mail -s
    "ATS alert: $ATS_NOTIFY_UNIT" ops@example.com`). Returns its exit code,
    or None if ATS_NOTIFY_CMD was not set. Never raises.
    """
    cmd = os.environ.get("ATS_NOTIFY_CMD")
    if not cmd:
        return None
    env = dict(os.environ)
    env["ATS_NOTIFY_UNIT"] = unit
    env["ATS_NOTIFY_ALERTS_LOG"] = str(alerts_log)
    try:
        proc = runner(cmd, shell=True, env=env, timeout=30)
        return proc.returncode
    except Exception as e:
        print(f"[ats_notify] ATS_NOTIFY_CMD failed: {type(e).__name__}: {e}", file=sys.stderr)
        return None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="OnFailure notifier: append to alerts.log, optionally run $ATS_NOTIFY_CMD.",
    )
    parser.add_argument(
        "--unit", required=True,
        help="The failed unit's name (ats-notify@.service passes systemd's %%i here)",
    )
    parser.add_argument("--alerts-log", type=Path, default=DEFAULT_ALERTS_LOG)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)

    status_tail = get_status_tail(args.unit)
    alert_text = format_alert(args.unit, status_tail)
    try:
        append_alert(args.alerts_log, alert_text)
    except Exception as e:
        print(f"[ats_notify] failed to write {args.alerts_log}: {type(e).__name__}: {e}", file=sys.stderr)

    rc = run_notify_cmd(args.unit, args.alerts_log)
    if rc is not None and rc != 0:
        print(f"[ats_notify] ATS_NOTIFY_CMD exited {rc}", file=sys.stderr)

    # Always exit 0: this is a best-effort notifier, never something that
    # should itself recursively trigger another OnFailure.
    return 0


if __name__ == "__main__":
    sys.exit(main())
