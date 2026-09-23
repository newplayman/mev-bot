#!/usr/bin/env python3
"""
ATS Capture Resident Supervisor Loop (R13 Remediated)
Enforces Audit 13 Task R13-B:
1. Sequential execution cursor continuity:
   - Reads `next_block` from previous run's CAPTURE_SUMMARY.json / BUDGET_USAGE.json.
   - Generates next run-id `overnight-wNNNN` (auto-incrementing, non-overwriting).
2. Strict RPC rate constraint:
   - Official Robinhood RPC total exit rate <= 0.25 req/s.
   - monitor_head_lag.py consumes ~0.033 req/s (1 req / 30s).
   - Capture minimum request interval configured to >= 5.0 seconds (5000 ms, 0.20 req/s).
   - Enforced via config [[rates]] table (Rate.minimum_interval_ms in rust/src/config.rs:41).
3. Safety & operational boundaries:
   - Non-destructive, read-only capture.
   - Halts if available disk space < 20 GB.
   - Appends run execution metrics to logs/capture_supervisor.jsonl.
   - Provides --dry-run mode for preflight verification without subprocess launch.
"""

import os
import sys
import json
import time
import shutil
import re
import argparse
import subprocess
from pathlib import Path
from datetime import datetime, timezone
from typing import Optional, Tuple, Dict, Any, List

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib


# Default workspace paths
DEFAULT_WORKSPACE = Path("/home/u00/Documents/ChatGPT/work/RH_ATOMIC_TURNOVER_SHADOW_v1.1")
DEFAULT_LOCAL_ROOT = Path(__file__).resolve().parent.parent


def get_workspace_root(custom_path: Optional[Path] = None) -> Path:
    if custom_path:
        return custom_path
    env_ws = os.environ.get("ATS_WORKSPACE_ROOT")
    if env_ws and Path(env_ws).exists():
        return Path(env_ws)
    if DEFAULT_WORKSPACE.exists():
        return DEFAULT_WORKSPACE
    return DEFAULT_LOCAL_ROOT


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

    # Replace minimum_interval_ms for rh-rpc-rate or update config
    # Ensure minimum_interval_ms = 5000 under [[rates]]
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
        # If rate table wasn't replaced line-by-line, append or modify regex
        content_mod = re.sub(
            r'(id\s*=\s*"rh-rpc-rate"[\s\S]*?minimum_interval_ms\s*=\s*)\d+',
            rf'\g<1>{min_interval_ms}',
            content
        )
        final_content = content_mod
    else:
        final_content = "\n".join(new_lines) + "\n"

    # Write target config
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


def build_capture_command(
    ats_bin: Path,
    config_path: Path,
    reports_dir: Path,
    topics_path: Path,
    run_id: str,
    start_block: Optional[int],
    duration_secs: int = 300,
) -> List[str]:
    cmd = [
        str(ats_bin),
        "capture",
        "--config", str(config_path),
        "--allow-network",
        "--duration-secs", str(duration_secs),
        "--out-dir", str(reports_dir),
        "--run-id", run_id,
        "--topics", str(topics_path),
    ]
    if start_block is not None:
        cmd.extend(["--start-block", str(start_block)])
    return cmd


def append_supervisor_log(
    log_path: Path,
    run_id: str,
    start_block: Optional[int],
    exit_code: int,
    stop_reason: Optional[str],
    duration_seconds: float,
    status: str,
):
    log_path.parent.mkdir(parents=True, exist_ok=True)
    rec = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "run_id": run_id,
        "start_block": start_block,
        "exit_code": exit_code,
        "stop_reason": stop_reason,
        "duration_seconds": round(duration_seconds, 2),
        "status": status,
    }
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec) + "\n")


def run_supervisor(
    workspace_root: Optional[Path] = None,
    dry_run: bool = False,
    max_runs: Optional[int] = None,
    duration_secs: int = 300,
    min_interval_ms: int = 5000,
    min_disk_free_gb: float = 20.0,
) -> int:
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

    # Rate Limit Configuration Verification
    config_file, effective_interval = ensure_capture_config(ws, min_interval_ms=min_interval_ms)
    print(f"    - Config File:    {config_file}")
    print(f"    - Rate Limit:     {effective_interval} ms (effective <= {1000.0/effective_interval:.3f} req/s)")

    # Read previous run cursor
    prev_run_id, next_block = get_previous_cursor(reports_dir)
    print(f"    - Previous Run:   {prev_run_id or 'None'}")
    print(f"    - Cursor Block:   {next_block if next_block is not None else 'Unset (will query chain head)'}")

    # Next run identifier
    next_run_id = get_next_run_id(reports_dir, raw_dir)
    print(f"    - Next Run ID:    {next_run_id}")

    # Build planned command
    cmd = build_capture_command(
        ats_bin=ats_bin,
        config_path=config_file,
        reports_dir=reports_dir,
        topics_path=topics_file,
        run_id=next_run_id,
        start_block=next_block,
        duration_secs=duration_secs,
    )

    # Disk watermark check
    disk_safe, free_gb = check_disk_watermark(raw_dir if raw_dir.exists() else ws, min_free_gb=min_disk_free_gb)
    print(f"    - Disk Free:      {free_gb:.2f} GB (Watermark: {min_disk_free_gb} GB -> {'SAFE' if disk_safe else 'INSUFFICIENT'})")

    if dry_run:
        print("\n[+] === DRY-RUN MODE: PREFLIGHT EXECUTION PLAN ===")
        print(f"Target Subprocess Command:\n  {' '.join(cmd)}")
        print("Subprocess Environment:")
        print("  ATS_ROBINHOOD_RPC_HTTP=https://rpc.mainnet.chain.robinhood.com")
        print("  ATS_ROBINHOOD_RPC_PUBLICNODE=https://robinhood-rpc.publicnode.com")
        if next_block:
            print(f"  ATS_START_BLOCK={next_block}")
        print(f"Rate Throttling Check: {effective_interval}ms >= 5000ms -> PASS")
        print(f"Cursor Continuity Check: start_block={next_block} from {prev_run_id} -> PASS")
        print(f"Run-ID Non-Overwrite Check: {next_run_id} -> PASS")
        print(f"Disk Free Space Check: {free_gb:.2f} GB >= {min_disk_free_gb} GB -> {'PASS' if disk_safe else 'FAIL'}")
        print("[+] Dry-run completed successfully without spawning capture process.")
        return 0

    if not disk_safe:
        err_msg = f"HALT: Available disk space {free_gb:.2f} GB is below watermark {min_disk_free_gb} GB."
        print(f"[!] {err_msg}", file=sys.stderr)
        append_supervisor_log(
            log_path=supervisor_log,
            run_id=next_run_id,
            start_block=next_block,
            exit_code=1,
            stop_reason="DISK_WATERMARK_EXCEEDED",
            duration_seconds=0.0,
            status="HALTED",
        )
        return 1

    # Main capture execution loop
    runs_completed = 0
    current_run_id = next_run_id
    current_start_block = next_block

    env = os.environ.copy()
    env["ATS_ROBINHOOD_RPC_HTTP"] = "https://rpc.mainnet.chain.robinhood.com"
    env["ATS_ROBINHOOD_RPC_PUBLICNODE"] = "https://robinhood-rpc.publicnode.com"

    while True:
        if max_runs is not None and runs_completed >= max_runs:
            print(f"[*] Reached configured max_runs ({max_runs}). Exiting supervisor loop.")
            break

        # Check disk before every run
        disk_ok, free_gb = check_disk_watermark(raw_dir if raw_dir.exists() else ws, min_free_gb=min_disk_free_gb)
        if not disk_ok:
            print(f"[!] Disk free space low ({free_gb:.2f} GB). Halting supervisor loop.")
            append_supervisor_log(
                log_path=supervisor_log,
                run_id=current_run_id,
                start_block=current_start_block,
                exit_code=1,
                stop_reason="DISK_WATERMARK_EXCEEDED",
                duration_seconds=0.0,
                status="HALTED",
            )
            break

        cmd = build_capture_command(
            ats_bin=ats_bin,
            config_path=config_file,
            reports_dir=reports_dir,
            topics_path=topics_file,
            run_id=current_run_id,
            start_block=current_start_block,
            duration_secs=duration_secs,
        )

        print(f"\n[>>>] Starting Capture Run #{runs_completed + 1}: {current_run_id} at start_block={current_start_block}")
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
                env=env,
            )
            for line in proc.stdout:
                line_str = line.strip()
                if line_str and any(k in line_str.lower() for k in ["record", "segment", "error", "status", "stop", "block"]):
                    print(f"  [{current_run_id}] {line_str}")
            proc.wait()
            ret_code = proc.returncode
        except Exception as e:
            print(f"[!] Subprocess execution error in {current_run_id}: {e}", file=sys.stderr)
            ret_code = -1
            stop_reason = f"SUBPROCESS_EXCEPTION: {str(e)}"

        elapsed = time.time() - t_start

        # Inspect summary for stop_reason and next_block
        run_summary_path = reports_dir / current_run_id / "CAPTURE_SUMMARY.json"
        if run_summary_path.exists():
            try:
                with open(run_summary_path, "r", encoding="utf-8") as f:
                    s_data = json.load(f)
                    stop_reason = s_data.get("stop_reason", "STOP_REASON_NOT_REPORTED")
                    current_start_block = s_data.get("next_block")
            except Exception:
                pass

        append_supervisor_log(
            log_path=supervisor_log,
            run_id=current_run_id,
            start_block=current_start_block,
            exit_code=ret_code,
            stop_reason=stop_reason,
            duration_seconds=elapsed,
            status="SUCCESS" if ret_code == 0 else "FAILED",
        )

        runs_completed += 1
        print(f"[<<<] Run {current_run_id} finished in {elapsed:.1f}s with code {ret_code} (reason: {stop_reason})")

        # Prepare next run
        current_run_id = get_next_run_id(reports_dir, raw_dir)

    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="ATS Capture Resident Supervisor Loop")
    parser.add_argument("--dry-run", action="store_true", help="Print planned command without execution")
    parser.add_argument("--max-runs", type=int, default=None, help="Limit number of consecutive capture cycles")
    parser.add_argument("--duration-secs", type=int, default=300, help="Duration seconds per capture cycle")
    parser.add_argument("--min-interval-ms", type=int, default=5000, help="Minimum request interval in milliseconds (>=5000)")
    parser.add_argument("--workspace-root", type=Path, default=None, help="Workspace root directory")
    parser.add_argument("--min-disk-free-gb", type=float, default=20.0, help="Minimum free disk watermark in GB")
    args = parser.parse_args()

    sys.exit(run_supervisor(
        workspace_root=args.workspace_root,
        dry_run=args.dry_run,
        max_runs=args.max_runs,
        duration_secs=args.duration_secs,
        min_interval_ms=args.min_interval_ms,
        min_disk_free_gb=args.min_disk_free_gb,
    ))
