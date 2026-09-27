#!/usr/bin/env python3
"""
ATS Capture Resident Supervisor Loop (R13 Remediated - B2 & F: Resident Daemon + Auto-Gapfill)
Enforces Audit 13 Tasks R13-B, R13-B2, and R13-F:
1. Sequential execution cursor continuity:
   - Reads `next_block` from previous run's CAPTURE_SUMMARY.json / BUDGET_USAGE.json.
   - Refuses to start unanchored without a trusted `next_block` (HALTED_CURSOR_LOST).
   - Generates next run-id `overnight-wNNNN` for head catchup (auto-incrementing, non-overwriting).
2. Strict RPC rate constraint & pacing:
   - Official Robinhood RPC total exit rate <= 0.25 req/s.
   - Capture minimum request interval configured to >= 5.0 seconds (5000 ms, 0.20 req/s).
   - Mandatory inter-round wait of max(min_interval_ms/1000, 10) seconds.
   - Exponential backoff on failure (60s, 120s, 240s, 480s, capped at 900s).
   - Halts after 5 consecutive failures with exit 0 (HALTED_CONSECUTIVE_FAILURES).
3. Automated Gap Inspection & Backfill Scheduling (R13-F):
   - Periodic offline gap inspection every N rounds (configurable, default 6 rounds ~30 mins).
   - When gaps are detected, schedules bounded backfill for earliest gap using `ATS_END_BLOCK`.
   - Uses auto-incrementing non-overwriting run-id `gapfill-NNNN`.
   - Strict alternation: every 1 gapfill run is followed by at least 1 head catchup run.
   - Head lag safety valve: when chain head lag > 5,000 blocks, gapfill is deferred to prioritize head catchup.
   - Preserves head cursor continuity independently across gapfill runs.
4. Operational boundaries:
   - Non-destructive, read-only capture.
   - Halts if available disk space < 20 GB (DISK_WATERMARK_EXCEEDED) with exit
     code EXIT_DISK_WATERMARK_EXCEEDED (3) -- R18-O1: this halt is distinct
     from HALTED_CONSECUTIVE_FAILURES / HALTED_CURSOR_LOST below. Those two
     stay exit 0 by design (a genuinely bad cursor or a hard-failing capture
     binary should not auto-restart-loop under systemd); low disk is
     different -- it is usually transient (log rotation, retention sweep,
     an operator freeing space) and an operator/alerting pipeline should be
     told about it, so a non-zero, distinct exit code lets
     `OnFailure=ats-notify@%n.service` fire once the unit's restart budget
     is exhausted, instead of the supervisor quietly parking itself with a
     "clean stop" exit code that systemd and any alerting keyed on unit
     failure will never see.
   - Appends run execution metrics to logs/capture_supervisor.jsonl.
   - Provides --dry-run mode for preflight verification without subprocess launch.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

try:
    from tools.capture_integrity import inspect_capture_integrity
except ImportError:
    try:
        from capture_integrity import inspect_capture_integrity
    except ImportError:
        inspect_capture_integrity = None  # Handled dynamically if missing


# Default workspace paths
DEFAULT_LOCAL_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_WORKSPACE = DEFAULT_LOCAL_ROOT

# R18-O1: distinct, non-zero exit code for the low-disk halt so systemd's
# OnFailure=ats-notify@%n.service actually fires (see module docstring
# "Operational boundaries" for why this halt, alone, is not exit 0).
EXIT_DISK_WATERMARK_EXCEEDED = 3


def get_workspace_root(custom_path: Optional[Path] = None) -> Path:
    if custom_path:
        return custom_path
    env_ws = os.environ.get("ATS_WORKSPACE_ROOT")
    if env_ws and Path(env_ws).exists():
        return Path(env_ws)
    return DEFAULT_WORKSPACE


def get_previous_cursor(reports_dir: Path) -> Tuple[Optional[str], Optional[int]]:
    """
    Scans overnight reports for the latest completed run and extracts next_block.
    Checks CAPTURE_SUMMARY.json and BUDGET_USAGE.json.
    """
    if not reports_dir.exists():
        return None, None

    run_dirs = []
    for d in reports_dir.glob("overnight-w*"):
        if d.is_dir():
            m = re.match(r"^overnight-w(\d+)$", d.name)
            if m:
                run_dirs.append((int(m.group(1)), d))

    run_dirs.sort(key=lambda x: x[0], reverse=True)

    for _, d in run_dirs:
        # 1. Try CAPTURE_SUMMARY.json
        summary_file = d / "CAPTURE_SUMMARY.json"
        if summary_file.exists():
            try:
                with open(summary_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    nb = data.get("next_block")
                    if isinstance(nb, int) and nb > 0:
                        return d.name, nb
            except Exception:
                pass

        # 2. Try BUDGET_USAGE.json
        budget_file = d / "BUDGET_USAGE.json"
        if budget_file.exists():
            try:
                with open(budget_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    nb = data.get("next_block")
                    if isinstance(nb, int) and nb > 0:
                        return d.name, nb
            except Exception:
                pass

    return None, None


def get_next_run_id(reports_dir: Path, raw_capture_dir: Path) -> str:
    """
    Finds the highest existing overnight-wNNNN in both reports and raw_capture dirs,
    and returns an unused overnight-wNNNN strictly guaranteeing no overwrite.
    """
    max_idx = 0
    pattern = re.compile(r"^overnight-w(\d+)$")

    for p in (reports_dir, raw_capture_dir):
        if p.exists():
            for item in p.iterdir():
                m = pattern.match(item.name)
                if m:
                    idx = int(m.group(1))
                    if idx > max_idx:
                        max_idx = idx

    candidate_idx = max_idx + 1
    while (reports_dir / f"overnight-w{candidate_idx:04d}").exists() or \
          (raw_capture_dir / f"overnight-w{candidate_idx:04d}").exists():
        candidate_idx += 1

    return f"overnight-w{candidate_idx:04d}"


def get_next_gapfill_run_id(reports_dir: Path, raw_capture_dir: Path) -> str:
    """
    Finds the highest existing gapfill-NNNN in both reports and raw_capture dirs,
    and returns an unused gapfill-NNNN strictly guaranteeing no overwrite.
    """
    max_idx = 0
    pattern = re.compile(r"^gapfill-(\d+)$")

    for p in (reports_dir, raw_capture_dir):
        if p.exists():
            for item in p.iterdir():
                m = pattern.match(item.name)
                if m:
                    idx = int(m.group(1))
                    if idx > max_idx:
                        max_idx = idx

    candidate_idx = max_idx + 1
    while (reports_dir / f"gapfill-{candidate_idx:04d}").exists() or \
          (raw_capture_dir / f"gapfill-{candidate_idx:04d}").exists():
        candidate_idx += 1

    return f"gapfill-{candidate_idx:04d}"


def fetch_current_head_lag(workspace_root: Path) -> Optional[int]:
    """
    Inspects F1_HEAD_LAG_MONITOR.json in workspace to extract the latest observed head lag.
    """
    lag_file = workspace_root / "reports" / "audit8" / "F1_HEAD_LAG_MONITOR.json"
    if not lag_file.exists():
        # Fallback to local
        lag_file = DEFAULT_LOCAL_ROOT / "reports" / "audit8" / "F1_HEAD_LAG_MONITOR.json"

    if not lag_file.exists():
        return None

    try:
        data = json.loads(lag_file.read_text(encoding="utf-8"))
        lag = data.get("current_lag_blocks")
        if isinstance(lag, int):
            return lag
        ts = data.get("time_series", [])
        if ts and isinstance(ts, list):
            last_sample = ts[-1]
            if isinstance(last_sample, dict):
                sample_lag = last_sample.get("lag_blocks")
                if isinstance(sample_lag, int):
                    return sample_lag
    except Exception:
        pass

    return None


def schedule_next_capture_run(
    workspace_root: Path,
    reports_dir: Path,
    raw_capture_dir: Path,
    head_cursor_block: Optional[int],
    gaps: List[Dict[str, Any]],
    last_run_was_gapfill: bool,
    max_gapfill_lag: int = 5000,
) -> Tuple[bool, str, Optional[int], Optional[int], str]:
    """
    Evaluates whether the next capture run should be a bounded gapfill or head catchup.
    Returns:
      (is_gapfill, run_id, start_block, end_block, reason)
    """
    has_gaps = bool(gaps)
    allowed_to_gapfill = not last_run_was_gapfill
    current_lag = fetch_current_head_lag(workspace_root)
    lag_acceptable = (current_lag is None or current_lag <= max_gapfill_lag)

    if has_gaps and allowed_to_gapfill and lag_acceptable:
        earliest_gap = gaps[0]
        run_id = get_next_gapfill_run_id(reports_dir, raw_capture_dir)
        start_block = earliest_gap["start_block"]
        end_block = earliest_gap["end_block"]
        lag_disp = f"{current_lag:,}" if current_lag is not None else "unknown"
        reason = (
            f"Gap detected: blocks {start_block:,} -> {end_block:,} ({earliest_gap.get('span_blocks', 0):,} blocks). "
            f"Chain head lag ({lag_disp} blocks) <= {max_gapfill_lag:,}. Scheduled bounded gap backfill."
        )
        return True, run_id, start_block, end_block, reason

    # Head catchup
    run_id = get_next_run_id(reports_dir, raw_capture_dir)
    start_block = head_cursor_block
    end_block = None

    if has_gaps and allowed_to_gapfill and not lag_acceptable:
        reason = (
            f"Gap exists, but head lag ({current_lag:,} blocks) exceeds {max_gapfill_lag:,} block threshold. "
            f"Pausing gapfill to prioritize head catchup."
        )
    elif has_gaps and not allowed_to_gapfill:
        reason = "Alternating policy: previous run was gapfill. Running head catchup before next gapfill."
    else:
        reason = "Zero gaps detected. Running regular head catchup."

    return False, run_id, start_block, end_block, reason


def ensure_capture_config(
    workspace_root: Path,
    base_config_path: Optional[Path] = None,
    min_interval_ms: int = 5000,
) -> Tuple[Path, int]:
    """
    Ensures a TOML config file exists where [[rates]] rh-rpc-rate has minimum_interval_ms >= min_interval_ms.
    Returns (path_to_config, effective_minimum_interval_ms).
    """
    if min_interval_ms < 5000:
        raise ValueError(f"RPC rate safety constraint violated: interval must be >= 5000ms (got {min_interval_ms}ms)")

    base_p = base_config_path or (workspace_root / "config" / "rh-observation.live.toml")
    if not base_p.exists():
        base_p = workspace_root / "config" / "rh-observation.toml"

    if not base_p.exists():
        raise FileNotFoundError(f"Base config not found at {base_p}")

    target_cfg = workspace_root / "config" / "rh-observation.capture.toml"

    with open(base_p, "r", encoding="utf-8") as f:
        content = f.read()

    lines = content.splitlines()
    new_lines = []
    in_rh_rate = False
    interval_updated = False

    for line in lines:
        stripped = line.strip()
        if stripped == 'id = "rh-rpc-rate"':
            in_rh_rate = True
            new_lines.append(line)
        elif in_rh_rate and stripped.startswith("minimum_interval_ms"):
            new_lines.append(f"minimum_interval_ms = {min_interval_ms} # Enforced >= 5.0s per R13 rate constraint")
            in_rh_rate = False
            interval_updated = True
        elif in_rh_rate and (stripped.startswith("[[") or stripped.startswith("[")):
            in_rh_rate = False
            new_lines.append(line)
        else:
            new_lines.append(line)

    if not interval_updated:
        content_mod = re.sub(
            r'(id\s*=\s*"rh-rpc-rate"[\s\S]*?minimum_interval_ms\s*=\s*)\d+',
            rf'\g<1>{min_interval_ms}',
            content
        )
        final_content = content_mod
    else:
        final_content = "\n".join(new_lines) + "\n"

    target_cfg.parent.mkdir(parents=True, exist_ok=True)
    with open(target_cfg, "w", encoding="utf-8") as f:
        f.write(final_content)

    return target_cfg, min_interval_ms


def check_disk_watermark(path: Path, min_free_gb: float = 20.0) -> Tuple[bool, float]:
    """
    Checks if available disk space at path is >= min_free_gb.
    """
    total, used, free = shutil.disk_usage(path if path.exists() else path.parent)
    free_gb = free / (1024.0 ** 3)
    is_safe = free_gb >= min_free_gb
    return is_safe, free_gb


def calculate_backoff_seconds(consecutive_failures: int) -> float:
    """
    Exponential backoff: 60s, 120s, 240s, 480s, capped at 900s.
    """
    if consecutive_failures <= 0:
        return 0.0
    return float(min(60 * (2 ** (consecutive_failures - 1)), 900))


def calculate_inter_round_wait(min_interval_ms: int) -> float:
    """
    Ensures safe gap between consecutive ats runs: max(min_interval_ms / 1000, 10) seconds.
    """
    return float(max(min_interval_ms / 1000.0, 10.0))


def build_capture_command(
    ats_bin: Path,
    config_path: Path,
    reports_dir: Path,
    topics_path: Path,
    run_id: str,
    start_block: int,
    duration_secs: int = 300,
) -> List[str]:
    """
    Builds ats capture command. Strictly refuses to construct a command without a trusted start_block.
    """
    if start_block is None or not isinstance(start_block, int) or start_block <= 0:
        raise ValueError(f"CRITICAL: Refusing to build capture command without trusted start_block (got {start_block}).")
    cmd = [
        str(ats_bin),
        "capture",
        "--config", str(config_path),
        "--allow-network",
        "--duration-secs", str(duration_secs),
        "--out-dir", str(reports_dir),
        "--run-id", run_id,
        "--topics", str(topics_path),
        "--start-block", str(start_block),
    ]
    return cmd


def append_supervisor_log(
    log_path: Path,
    run_id: str,
    start_block: Optional[int],
    exit_code: int,
    stop_reason: Optional[str],
    duration_seconds: float,
    status: str,
    prev_run_id: Optional[str] = None,
    **extra: Any,
):
    log_path.parent.mkdir(parents=True, exist_ok=True)
    rec: Dict[str, Any] = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "run_id": run_id,
        "prev_run_id": prev_run_id,
        "start_block": start_block,
        "exit_code": exit_code,
        "stop_reason": stop_reason,
        "duration_seconds": round(duration_seconds, 2),
        "status": status,
    }
    rec.update(extra)
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec) + "\n")


def run_supervisor(
    workspace_root: Optional[Path] = None,
    dry_run: bool = False,
    max_runs: Optional[int] = None,
    duration_secs: int = 300,
    min_interval_ms: int = 5000,
    min_disk_free_gb: float = 20.0,
    inspection_interval_rounds: int = 6,
    max_gapfill_lag: int = 5000,
    gapfill_duration_secs: int = 20,
) -> int:
    if inspect_capture_integrity is None:
        print("[!] capture_integrity unavailable: gap inspection and auto-gapfill are DISABLED", file=sys.stderr, flush=True)
    ws = get_workspace_root(workspace_root)
    reports_dir = ws / "reports" / "audit8" / "overnight"
    raw_dir = ws / "data" / "raw_capture"
    logs_dir = ws / "logs"
    supervisor_log = logs_dir / "capture_supervisor.jsonl"
    ats_bin = ws / "rust" / "target" / "debug" / "ats"
    topics_file = ws / "config" / "topics.toml"

    print(f"[*] ATS Capture Supervisor initialized:")
    print(f"    - Workspace Root: {ws}")
    print(f"    - Reports Dir:    {reports_dir}")
    print(f"    - Binary:         {ats_bin}")
    print(f"    - Topics:         {topics_file}")
    print(f"    - Dry Run:        {dry_run}")
    print(f"    - Min Interval:   {min_interval_ms} ms (>= 5000 ms required)")
    print(f"    - Gap Inspection: every {inspection_interval_rounds} rounds (lag limit: {max_gapfill_lag} blocks)")

    # Rate Limit Configuration Verification
    config_file, effective_interval = ensure_capture_config(ws, min_interval_ms=min_interval_ms)
    print(f"    - Config File:    {config_file}")
    print(f"    - Rate Limit:     {effective_interval} ms (effective <= {1000.0/effective_interval:.3f} req/s)")

    # Read previous run cursor
    prev_run_id, head_cursor_block = get_previous_cursor(reports_dir)
    print(f"    - Previous Run:   {prev_run_id or 'None'}")
    print(f"    - Head Cursor:    {head_cursor_block if head_cursor_block is not None else 'UNSET / UNTRUSTED'}")

    # Initial offline gap inspection
    gaps: List[Dict[str, Any]] = []
    if inspect_capture_integrity is not None:
        try:
            integrity_report = inspect_capture_integrity(
                raw_dir=raw_dir,
                workspace_root=ws,
                output_file=ws / "reports" / "audit8" / "CAPTURE_INTEGRITY.json",
            )
            gaps = integrity_report.get("gaps", [])
            print(f"    - Gap Inspection: {len(gaps)} gap(s) found across {integrity_report.get('covered_intervals_count', 0)} interval(s) (coverage: {integrity_report.get('coverage_percentage', '0.00%')})")
        except Exception as e:
            print(f"    - Gap Inspection: Skipped/Error: {e}")

    # Check current chain head lag
    current_lag = fetch_current_head_lag(ws)
    print(f"    - Current Lag:    {f'{current_lag:,} blocks' if current_lag is not None else 'Unknown'}")

    # Disk watermark check
    disk_safe, free_gb = check_disk_watermark(raw_dir if raw_dir.exists() else ws, min_free_gb=min_disk_free_gb)
    print(f"    - Disk Free:      {free_gb:.2f} GB (Watermark: {min_disk_free_gb} GB -> {'SAFE' if disk_safe else 'INSUFFICIENT'})")

    head_cursor_valid = isinstance(head_cursor_block, int) and head_cursor_block > 0

    # Determine initial scheduled run
    is_gapfill, planned_run_id, planned_start_b, planned_end_b, sched_reason = schedule_next_capture_run(
        workspace_root=ws,
        reports_dir=reports_dir,
        raw_capture_dir=raw_dir,
        head_cursor_block=head_cursor_block,
        gaps=gaps,
        last_run_was_gapfill=False,
        max_gapfill_lag=max_gapfill_lag,
    )

    if dry_run:
        print("\n[+] === DRY-RUN MODE: PREFLIGHT EXECUTION PLAN ===")
        print(f"Scheduling Evaluation:")
        print(f"  - Action Type:     {'BOUNDED_GAPFILL' if is_gapfill else 'HEAD_CATCHUP'}")
        print(f"  - Run Identifier:  {planned_run_id}")
        print(f"  - Target Blocks:   start={planned_start_b} -> end={planned_end_b or 'head'}")
        print(f"  - Decision Reason: {sched_reason}")

        if not is_gapfill and not head_cursor_valid:
            print(f"[!] Cursor Continuity Check: FAIL (no trusted start_block from previous run '{prev_run_id}')")
            print("[!] HALTED_CURSOR_LOST: Capture supervisor refuses to start without explicit start-block.")
            return 0

        cmd = build_capture_command(
            ats_bin=ats_bin,
            config_path=config_file,
            reports_dir=reports_dir,
            topics_path=topics_file,
            run_id=planned_run_id,
            start_block=planned_start_b,
            duration_secs=gapfill_duration_secs if is_gapfill else duration_secs,
        )
        print(f"\nTarget Subprocess Command:\n  {' '.join(cmd)}")
        print("\nSubprocess Environment:")
        print("  ATS_ROBINHOOD_RPC_HTTP=https://rpc.mainnet.chain.robinhood.com")
        print("  ATS_ROBINHOOD_RPC_PUBLICNODE=https://robinhood-rpc.publicnode.com")
        print(f"  ATS_START_BLOCK={planned_start_b}")
        if is_gapfill and planned_end_b:
            print(f"  ATS_END_BLOCK={planned_end_b} (Bounded backfill parameter)")
        print(f"\nOperational Gates:")
        print(f"  - Rate Throttling Check:   {effective_interval}ms >= 5000ms -> PASS")
        print(f"  - Cursor Continuity Check: start_block={planned_start_b} -> PASS")
        print(f"  - Run-ID Unique Check:     {planned_run_id} -> PASS")
        print(f"  - Disk Free Space Check:   {free_gb:.2f} GB >= {min_disk_free_gb} GB -> {'PASS' if disk_safe else 'FAIL'}")
        print(f"  - Alternating Rule:        Next run will alternate to head catchup -> PASS")
        print("[+] Dry-run completed successfully without spawning capture process.")
        return 0

    if not disk_safe:
        err_msg = f"HALT: Available disk space {free_gb:.2f} GB is below watermark {min_disk_free_gb} GB."
        print(f"[!] {err_msg}", file=sys.stderr)
        append_supervisor_log(
            log_path=supervisor_log,
            run_id=planned_run_id,
            start_block=planned_start_b,
            exit_code=EXIT_DISK_WATERMARK_EXCEEDED,
            stop_reason="DISK_WATERMARK_EXCEEDED",
            duration_seconds=0.0,
            status="HALTED",
            prev_run_id=prev_run_id,
        )
        return EXIT_DISK_WATERMARK_EXCEEDED

    if not is_gapfill and not head_cursor_valid:
        err_msg = f"HALTED_CURSOR_LOST: Cannot determine trusted start_block from previous run ({prev_run_id}). Refusing unanchored capture."
        print(f"[!] {err_msg}", file=sys.stderr)
        append_supervisor_log(
            log_path=supervisor_log,
            run_id=planned_run_id,
            start_block=None,
            exit_code=0,
            stop_reason="HALTED_CURSOR_LOST",
            duration_seconds=0.0,
            status="HALTED",
            prev_run_id=prev_run_id,
        )
        return 0

    # Main capture execution loop
    runs_completed = 0
    consecutive_failures = 0
    last_run_was_gapfill = False
    current_head_cursor = head_cursor_block
    last_completed_run_id = prev_run_id

    env_base = os.environ.copy()
    env_base["ATS_ROBINHOOD_RPC_HTTP"] = "https://rpc.mainnet.chain.robinhood.com"
    env_base["ATS_ROBINHOOD_RPC_PUBLICNODE"] = "https://robinhood-rpc.publicnode.com"

    while True:
        if max_runs is not None and runs_completed >= max_runs:
            print(f"[*] Reached configured max_runs ({max_runs}). Exiting supervisor loop.")
            break

        # Periodic gap inspection every N rounds
        if inspect_capture_integrity is not None and runs_completed > 0 and (runs_completed % inspection_interval_rounds == 0):
            try:
                print(f"[*] Running periodic gap inspection (round #{runs_completed})...")
                integrity_report = inspect_capture_integrity(
                    raw_dir=raw_dir,
                    workspace_root=ws,
                    output_file=ws / "reports" / "audit8" / "CAPTURE_INTEGRITY.json",
                )
                gaps = integrity_report.get("gaps", [])
                print(f"    Inspection complete: {len(gaps)} gap(s) remaining (coverage: {integrity_report.get('coverage_percentage', '0.00%')})")
            except Exception as e:
                print(f"[!] Periodic gap inspection failed: {e}")

        # Check disk before every run
        disk_ok, free_gb = check_disk_watermark(raw_dir if raw_dir.exists() else ws, min_free_gb=min_disk_free_gb)
        if not disk_ok:
            print(f"[!] Disk free space low ({free_gb:.2f} GB). Halting supervisor loop.")
            append_supervisor_log(
                log_path=supervisor_log,
                run_id=get_next_run_id(reports_dir, raw_dir),
                start_block=current_head_cursor,
                exit_code=EXIT_DISK_WATERMARK_EXCEEDED,
                stop_reason="DISK_WATERMARK_EXCEEDED",
                duration_seconds=0.0,
                status="HALTED",
                prev_run_id=last_completed_run_id,
            )
            return EXIT_DISK_WATERMARK_EXCEEDED

        # Schedule run
        is_gapfill, cur_run_id, cur_start_b, cur_end_b, reason = schedule_next_capture_run(
            workspace_root=ws,
            reports_dir=reports_dir,
            raw_capture_dir=raw_dir,
            head_cursor_block=current_head_cursor,
            gaps=gaps,
            last_run_was_gapfill=last_run_was_gapfill,
            max_gapfill_lag=max_gapfill_lag,
        )

        # Cursor validation for head catchup
        if not is_gapfill and (cur_start_b is None or not isinstance(cur_start_b, int) or cur_start_b <= 0):
            print(f"[!] HALTED_CURSOR_LOST: start_block is missing/invalid. Halting supervisor loop.")
            append_supervisor_log(
                log_path=supervisor_log,
                run_id=cur_run_id,
                start_block=None,
                exit_code=0,
                stop_reason="HALTED_CURSOR_LOST",
                duration_seconds=0.0,
                status="HALTED",
                prev_run_id=last_completed_run_id,
            )
            return 0

        # Build command
        cmd = build_capture_command(
            ats_bin=ats_bin,
            config_path=config_file,
            reports_dir=reports_dir,
            topics_path=topics_file,
            run_id=cur_run_id,
            start_block=cur_start_b,
            # Short gapfill rounds keep the head lag within the F1 target while backfilling.
            duration_secs=gapfill_duration_secs if is_gapfill else duration_secs,
        )

        run_env = env_base.copy()
        run_env["ATS_START_BLOCK"] = str(cur_start_b)
        if is_gapfill and cur_end_b is not None:
            run_env["ATS_END_BLOCK"] = str(cur_end_b)
        elif "ATS_END_BLOCK" in run_env:
            del run_env["ATS_END_BLOCK"]

        run_type_label = "GAPFILL" if is_gapfill else "HEAD_CATCHUP"
        print(f"\n[>>>] Starting Capture Run #{runs_completed + 1} ({run_type_label}): {cur_run_id} at start_block={cur_start_b}")
        if is_gapfill:
            print(f"      Bounded target: blocks {cur_start_b} -> {cur_end_b}")
        print(f"      Reason: {reason}")

        t_start = time.time()
        ret_code = 0
        stop_reason = "UNKNOWN"

        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                cwd=str(ws),
                env=run_env,
            )
            for line in proc.stdout:
                line_str = line.strip()
                if line_str and any(k in line_str.lower() for k in ["record", "segment", "error", "status", "stop", "block"]):
                    print(f"  [{cur_run_id}] {line_str}")
            proc.wait()
            ret_code = proc.returncode
        except Exception as e:
            print(f"[!] Subprocess execution error in {cur_run_id}: {e}", file=sys.stderr)
            ret_code = -1
            stop_reason = f"SUBPROCESS_EXCEPTION: {str(e)}"

        elapsed = time.time() - t_start

        # Inspect summary
        run_summary_path = reports_dir / cur_run_id / "CAPTURE_SUMMARY.json"
        summary_loaded = False
        reported_next_block = None

        if run_summary_path.exists():
            try:
                with open(run_summary_path, "r", encoding="utf-8") as f:
                    s_data = json.load(f)
                    stop_reason = s_data.get("stop_reason", "STOP_REASON_NOT_REPORTED")
                    reported_next_block = s_data.get("next_block")
                    summary_loaded = True
            except Exception as e:
                stop_reason = f"SUMMARY_PARSE_ERROR: {str(e)}"
        else:
            if ret_code == 0:
                stop_reason = "SUMMARY_MISSING"

        # Evaluate outcome
        is_failure = (ret_code != 0) or (not summary_loaded)

        if is_failure:
            consecutive_failures += 1
            append_supervisor_log(
                log_path=supervisor_log,
                run_id=cur_run_id,
                start_block=cur_start_b,
                exit_code=ret_code,
                stop_reason=stop_reason,
                duration_seconds=elapsed,
                status="FAILED",
                prev_run_id=last_completed_run_id,
                consecutive_failures=consecutive_failures,
                run_type=run_type_label,
            )
            runs_completed += 1
            print(f"[<<<] Run {cur_run_id} FAILED (code {ret_code}, reason: {stop_reason}). Consecutive failures: {consecutive_failures}/5")

            if consecutive_failures >= 5:
                print(f"[!] HALTED_CONSECUTIVE_FAILURES: Reached {consecutive_failures} consecutive failures. Halting supervisor with exit 0.")
                append_supervisor_log(
                    log_path=supervisor_log,
                    run_id=cur_run_id,
                    start_block=cur_start_b,
                    exit_code=0,
                    stop_reason="HALTED_CONSECUTIVE_FAILURES",
                    duration_seconds=0.0,
                    status="HALTED",
                    prev_run_id=last_completed_run_id,
                    consecutive_failures=consecutive_failures,
                    run_type=run_type_label,
                )
                return 0

            # Exponential backoff: 60s, 120s, 240s, 480s, ... max 900s
            backoff_s = calculate_backoff_seconds(consecutive_failures)
            print(f"[*] Exponential backoff: sleeping for {backoff_s:.1f}s before retry...")
            if max_runs is not None and runs_completed >= max_runs:
                print(f"[*] Reached configured max_runs ({max_runs}). Exiting supervisor loop.")
                break
            time.sleep(backoff_s)
            continue

        # If not failure, check next_block cursor for head catchup
        if not is_gapfill:
            if reported_next_block is None or not isinstance(reported_next_block, int) or reported_next_block <= 0:
                append_supervisor_log(
                    log_path=supervisor_log,
                    run_id=cur_run_id,
                    start_block=cur_start_b,
                    exit_code=0,
                    stop_reason=stop_reason,
                    duration_seconds=elapsed,
                    status="SUCCESS",
                    prev_run_id=last_completed_run_id,
                    run_type=run_type_label,
                )
                runs_completed += 1
                print(f"[!] HALTED_CURSOR_LOST: Run {cur_run_id} finished but reported untrusted next_block ({reported_next_block}). Halting supervisor with exit 0.")
                append_supervisor_log(
                    log_path=supervisor_log,
                    run_id=get_next_run_id(reports_dir, raw_dir),
                    start_block=None,
                    exit_code=0,
                    stop_reason="HALTED_CURSOR_LOST",
                    duration_seconds=0.0,
                    status="HALTED",
                    prev_run_id=cur_run_id,
                )
                return 0

        # Successful run
        consecutive_failures = 0
        append_supervisor_log(
            log_path=supervisor_log,
            run_id=cur_run_id,
            start_block=cur_start_b,
            exit_code=0,
            stop_reason=stop_reason,
            duration_seconds=elapsed,
            status="SUCCESS",
            prev_run_id=last_completed_run_id,
            run_type=run_type_label,
            end_block=cur_end_b,
        )
        runs_completed += 1
        print(f"[<<<] Run {cur_run_id} finished successfully in {elapsed:.1f}s (stop_reason: {stop_reason}, next_block: {reported_next_block})")

        last_completed_run_id = cur_run_id

        if is_gapfill:
            last_run_was_gapfill = True
            # Re-inspect gaps immediately to reflect newly covered range
            if inspect_capture_integrity is not None:
                try:
                    integrity_report = inspect_capture_integrity(
                        raw_dir=raw_dir,
                        workspace_root=ws,
                        output_file=ws / "reports" / "audit8" / "CAPTURE_INTEGRITY.json",
                    )
                    gaps = integrity_report.get("gaps", [])
                except Exception:
                    pass
        else:
            last_run_was_gapfill = False
            current_head_cursor = reported_next_block

        if max_runs is not None and runs_completed >= max_runs:
            print(f"[*] Reached configured max_runs ({max_runs}). Exiting supervisor loop.")
            break

        # Inter-round pacing wait
        wait_s = calculate_inter_round_wait(min_interval_ms)
        print(f"[*] Inter-round pacing: waiting {wait_s:.1f}s before next round...")
        time.sleep(wait_s)

    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="ATS Capture Resident Supervisor Loop with Auto-Gapfill")
    parser.add_argument("--dry-run", action="store_true", help="Print planned command without execution")
    parser.add_argument("--max-runs", type=int, default=None, help="Limit number of consecutive capture cycles")
    parser.add_argument("--duration-secs", type=int, default=300, help="Duration seconds per capture cycle")
    parser.add_argument("--min-interval-ms", type=int, default=5000, help="Minimum request interval in milliseconds (>=5000)")
    parser.add_argument("--workspace-root", type=Path, default=None, help="Workspace root directory")
    parser.add_argument("--min-disk-free-gb", type=float, default=20.0, help="Minimum free disk watermark in GB")
    parser.add_argument("--inspection-interval-rounds", type=int, default=6, help="Rounds between gap inspections (default: 6)")
    parser.add_argument("--max-gapfill-lag", type=int, default=5000, help="Max chain head lag before pausing gapfill (default: 5000)")
    parser.add_argument("--gapfill-duration-secs", type=int, default=20, help="Duration seconds per gapfill round (default: 20)")
    args = parser.parse_args()

    sys.exit(run_supervisor(
        workspace_root=args.workspace_root,
        dry_run=args.dry_run,
        max_runs=args.max_runs,
        duration_secs=args.duration_secs,
        min_interval_ms=args.min_interval_ms,
        min_disk_free_gb=args.min_disk_free_gb,
        inspection_interval_rounds=args.inspection_interval_rounds,
        max_gapfill_lag=args.max_gapfill_lag,
        gapfill_duration_secs=args.gapfill_duration_secs,
    ))
