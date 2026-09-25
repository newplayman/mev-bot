#!/usr/bin/env python3
"""
tools/cu_ledger.py: R15-RADARFIX shared, cross-workspace Alchemy
compute-unit (CU) ledger.

Problem this closes: each tool that talks to Alchemy (tools/rh_radar_hourly.py,
tools/stock_arb_hourly.py via tools/alchemy_audit_client.py, and any other
checkout/worktree that imports that same client) writes its own LOCAL
reports/audit8/RPC_REQUEST_AUDIT.jsonl -- scoped to whatever directory that
particular checkout's ROOT resolves to. A monthly-CU guard that only reads
ONE of those local files (e.g. rh_radar_hourly.py's own
compute_monthly_cu_guard(), prior to this ledger) undercounts the TRUE
month-to-date usage against a given physical Alchemy key whenever the same
key is also used from a different checkout/worktree -- which is exactly
what an investigation across this machine's workspaces
(reports/audit8/RPC_REQUEST_AUDIT.jsonl under
~/Documents/ChatGPT/work/ATS_*_wt/ and ATS_*_chk/, see
tools/cu_ledger_backfill.py) found: dozens of worktree checkouts each with
their own real, independently-growing audit file for the SAME key.

Design:
- Records are keyed by key_env: the API key's ENVIRONMENT VARIABLE NAME
  (e.g. "ATS_ALCHEMY_KEY1"), never the key value itself. This module never
  reads, stores, or logs an actual API key -- only the env-var name that
  identifies which key a given CU charge was against, exactly like
  tools/bsc_alchemy_client.py already does for its own audit log via
  endpoint_alias (this module generalizes that same "identify the key by a
  stable alias, never its value" discipline across workspaces).
- One shared, append-only JSONL ledger file (default
  ~/.local/state/ats/cu_ledger.jsonl, overridable via the
  ATS_CU_LEDGER_FILE env var or an explicit ledger_file argument) that any
  workspace on this machine can append to and read from.
- record() appends one line under an flock(LOCK_EX) exclusive lock so
  concurrent writers (a real hourly run in one workspace, a backfill run,
  a manual test in another worktree) never interleave partial writes or
  clobber each other -- flock is held only around the single append+fsync,
  never around the whole process, so it cannot deadlock a caller that
  never reads while holding it.
- month_to_date() takes a shared LOCK_SH read lock, sums `cu` for every
  record matching key_env whose `ts` falls in the same UTC calendar month
  as now_utc, and returns status "MISSING" (ledger file does not exist --
  distinct from "OK" with month_to_date_cu=0.0, which means the ledger
  exists but has no matching entries this month; these are different facts
  and must never be conflated) or "OK".
- Every record also carries `source` (caller-supplied provenance -- e.g. a
  report path or an audit-file path a backfill entry was derived from) and
  `recorded_at_utc` (when the ledger write happened, distinct from `ts`,
  the CU-consumption timestamp being recorded) so a later audit can trace
  where a given number came from.

This module performs zero RPC and zero network I/O; it only appends to /
reads a local JSONL file.
"""

from __future__ import annotations

import fcntl
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

LEDGER_SCHEMA_VERSION = "ats-cu-ledger/1.0"

DEFAULT_LEDGER_FILE = Path(
    os.environ.get("ATS_CU_LEDGER_FILE")
    or str(Path.home() / ".local" / "state" / "ats" / "cu_ledger.jsonl")
)


def record(
    key_env: str,
    cu: float,
    source: str,
    ts: Optional[datetime] = None,
    ledger_file: Path = DEFAULT_LEDGER_FILE,
) -> Dict[str, Any]:
    """
    Appends one CU-consumption record to the shared ledger.

    key_env: the API key's environment-variable NAME (e.g.
      "ATS_ALCHEMY_KEY1"), never the key value.
    cu: the CU amount this record contributes (a single call's cu_cost, or
      an aggregated sum -- callers decide the granularity; month_to_date()
      simply sums whatever `cu` values match).
    source: free-text provenance (e.g. an hourly report path, or an
      audit-file path a backfill row was aggregated from). Never fabricated
      by this module -- always caller-supplied.
    ts: the UTC timestamp this CU consumption is attributed to (defaults to
      now). This is what month_to_date()'s calendar-month match uses --
      distinct from recorded_at_utc below, which is when the ledger WRITE
      happened (relevant for backfill rows, whose ts is historical but
      whose recorded_at_utc is "just now").

    Returns the record dict actually written (including recorded_at_utc).
    """
    ts = ts or datetime.now(timezone.utc)
    entry: Dict[str, Any] = {
        "schema_version": LEDGER_SCHEMA_VERSION,
        "key_env": key_env,
        "cu": float(cu),
        "source": source,
        "ts": ts.isoformat(),
        "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    ledger_path = Path(ledger_file)
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    with open(ledger_path, "a", encoding="utf-8") as f:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        try:
            f.write(json.dumps(entry) + "\n")
            f.flush()
            os.fsync(f.fileno())
        finally:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)
    return entry


def month_to_date(
    key_env: str,
    now_utc: Optional[datetime] = None,
    ledger_file: Path = DEFAULT_LEDGER_FILE,
) -> Dict[str, Any]:
    """
    Sums `cu` for every ledger record whose key_env matches and whose `ts`
    falls in the same UTC calendar month as now_utc.

    Returns status:
    - "MISSING": ledger_file does not exist (or could not be opened at
      all) -- callers must NOT treat this the same as "OK" with
      month_to_date_cu=0.0; "no ledger" and "ledger says zero" are
      different facts (see caller compute_monthly_cu_guard() in
      tools/rh_radar_hourly.py for how the distinction is used: a missing
      ledger falls back to the pre-ledger single-audit-file logic, a
      present-but-empty-for-this-key ledger is trusted as zero).
    - "OK": ledger_file exists and was read (possibly with zero matching
      lines, in which case month_to_date_cu is 0.0, not None).

    now_utc: injectable "current time" for deterministic tests (defaults to
      real datetime.now(timezone.utc) when None).
    """
    now_utc = now_utc or datetime.now(timezone.utc)
    ledger_path = Path(ledger_file)
    if not ledger_path.is_file():
        return {
            "status": "MISSING",
            "key_env": key_env,
            "month_to_date_cu": None,
            "lines_matched": 0,
            "lines_parsed": 0,
            "ledger_file": str(ledger_path),
        }

    try:
        with open(ledger_path, "r", encoding="utf-8") as f:
            fcntl.flock(f.fileno(), fcntl.LOCK_SH)
            try:
                lines = f.readlines()
            finally:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
    except Exception as e:
        return {
            "status": "MISSING",
            "key_env": key_env,
            "month_to_date_cu": None,
            "lines_matched": 0,
            "lines_parsed": 0,
            "ledger_file": str(ledger_path),
            "reason": f"Error reading {ledger_path}: {e}",
        }

    total = 0.0
    lines_matched = 0
    lines_parsed = 0
    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except Exception:
            continue
        if rec.get("key_env") != key_env:
            continue
        ts_raw = rec.get("ts")
        cu = rec.get("cu")
        if ts_raw is None or cu is None:
            continue
        try:
            ts = datetime.fromisoformat(ts_raw)
        except Exception:
            continue
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        lines_parsed += 1
        if ts.year == now_utc.year and ts.month == now_utc.month:
            total += float(cu)
            lines_matched += 1

    return {
        "status": "OK",
        "key_env": key_env,
        "month_to_date_cu": total,
        "lines_matched": lines_matched,
        "lines_parsed": lines_parsed,
        "ledger_file": str(ledger_path),
    }
