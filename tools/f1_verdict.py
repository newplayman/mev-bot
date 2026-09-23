#!/usr/bin/env python3
"""
F1 Verdict Gate Tool (R13 Remediated - B2)
Enforces Audit 13 Task R13-B & R13-B2:
1. Purely objective, programmatic verdict calculation:
   - Reads authentic time-series from F1_HEAD_LAG_MONITOR.json (with safe snapshotting).
   - Filters samples by `--since-utc`. If not provided, defaults to the start timestamp of the
     latest continuous run in logs/capture_supervisor.jsonl.
   - If no since timestamp exists (supervisor has never run), outputs `F1_UNDECIDED_NO_SUPERVISED_WINDOW`.
   - Identifies the most recent continuous window spanning >= 2 hours with sampling gap <= 90s.
   - Computes empirical lag_blocks percentiles (p50, p95, min, max, n).
2. Binary evaluation logic:
   - If qualified window found:
       p95 < 600 -> F1_PASS
       p95 >= 600 -> F1_HOT_PATH_INFEASIBLE_ON_FREE_RPC
   - If no window of >= 2 hours exists:
       -> F1_UNDECIDED_INSUFFICIENT_WINDOW (quantifying missing seconds).
3. Zero hardcoded verdict strings; verdict dynamically generated via comparison operators.
4. Emits reports/audit8/F1_VERDICT.json with input SHA-256 and window timestamps.
"""

import os
import sys
import json
import hashlib
import argparse
from pathlib import Path
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LOCAL_MONITOR = ROOT / "reports" / "audit8" / "F1_HEAD_LAG_MONITOR.json"
DEFAULT_WORKSPACE_MONITOR = Path("/home/u00/Documents/ChatGPT/work/RH_ATOMIC_TURNOVER_SHADOW_v1.1/reports/audit8/F1_HEAD_LAG_MONITOR.json")
DEFAULT_LOCAL_LOG = ROOT / "logs" / "capture_supervisor.jsonl"
DEFAULT_WORKSPACE_LOG = Path("/home/u00/Documents/ChatGPT/work/RH_ATOMIC_TURNOVER_SHADOW_v1.1/logs/capture_supervisor.jsonl")
DEFAULT_OUTPUT = ROOT / "reports" / "audit8" / "F1_VERDICT.json"

REQUIRED_WINDOW_SECONDS = 7200.0  # 2 hours
MAX_SAMPLE_GAP_SECONDS = 90.0    # 90 seconds
LAG_THRESHOLD_BLOCKS = 600        # p95 threshold


def compute_bytes_sha256(data: bytes) -> str:
    h = hashlib.sha256()
    h.update(data)
    return "0x" + h.hexdigest()


def parse_iso_utc(ts_str: str) -> datetime:
    clean_ts = ts_str.replace("Z", "+00:00")
    dt = datetime.fromisoformat(clean_ts)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def get_latest_supervised_since(supervisor_log_path: Optional[Path]) -> Optional[datetime]:
    """
    Scans capture_supervisor.jsonl and extracts the start timestamp of the latest
    continuous execution session. Returns None if the file is absent, empty, or
    contains no active capture runs.
    """
    if not supervisor_log_path or not supervisor_log_path.exists():
        return None

    records = []
    try:
        with open(supervisor_log_path, "r", encoding="utf-8") as f:
            for line in f:
                line_str = line.strip()
                if not line_str:
                    continue
                try:
                    data = json.loads(line_str)
                    ts_str = data.get("timestamp_utc")
                    if not ts_str:
                        continue
                    dt = parse_iso_utc(ts_str)
                    records.append({
                        "dt": dt,
                        "timestamp_utc": ts_str,
                        "status": data.get("status"),
                        "stop_reason": data.get("stop_reason"),
                        "exit_code": data.get("exit_code"),
                        "duration_seconds": data.get("duration_seconds", 0.0),
                    })
                except Exception:
                    continue
    except Exception:
        return None

    if not records:
        return None

    records.sort(key=lambda x: x["dt"])

    # Check if there are any real capture executions (not just startup halts)
    has_actual_runs = any(r.get("status") in ["SUCCESS", "FAILED"] for r in records)
    if not has_actual_runs:
        return None

    idx = len(records) - 1
    while idx > 0:
        prev_rec = records[idx - 1]
        if prev_rec.get("status") == "HALTED":
            break
        gap = (records[idx]["dt"] - prev_rec["dt"]).total_seconds()
        if gap > 1800.0:  # Gap > 30 minutes indicates interrupted daemon execution
            break
        idx -= 1

    return records[idx]["dt"]


def parse_time_series_samples(time_series: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    parsed_samples = []
    for item in time_series:
        if "dt" in item and isinstance(item["dt"], datetime):
            parsed_samples.append(item)
            continue
        ts_str = item.get("timestamp_utc")
        if not ts_str:
            continue
        try:
            dt = parse_iso_utc(ts_str)
            parsed_samples.append({
                "dt": dt,
                "timestamp_utc": ts_str,
                "chain_head": item.get("chain_head"),
                "durable_block": item.get("durable_block"),
                "lag_blocks": item.get("lag_blocks"),
            })
        except Exception:
            continue
    parsed_samples.sort(key=lambda x: x["dt"])
    return parsed_samples


def find_qualifying_windows(
    samples: List[Dict[str, Any]],
    max_gap_s: float = MAX_SAMPLE_GAP_SECONDS,
    min_window_s: float = REQUIRED_WINDOW_SECONDS,
) -> Tuple[List[List[Dict[str, Any]]], List[List[Dict[str, Any]]]]:
    """
    Partitions time-series into continuous segments where consecutive samples have gap <= max_gap_s.
    Returns (qualifying_segments, all_segments).
    """
    parsed_samples = parse_time_series_samples(samples)

    all_segments: List[List[Dict[str, Any]]] = []
    current_segment: List[Dict[str, Any]] = []

    for s in parsed_samples:
        if not current_segment:
            current_segment.append(s)
        else:
            prev_s = current_segment[-1]
            gap = (s["dt"] - prev_s["dt"]).total_seconds()
            if 0 <= gap <= max_gap_s:
                current_segment.append(s)
            else:
                all_segments.append(current_segment)
                current_segment = [s]

    if current_segment:
        all_segments.append(current_segment)

    qualifying: List[List[Dict[str, Any]]] = []
    for seg in all_segments:
        if len(seg) >= 2:
            dur = (seg[-1]["dt"] - seg[0]["dt"]).total_seconds()
            if dur >= min_window_s:
                qualifying.append(seg)

    return qualifying, all_segments


def evaluate_f1_verdict(
    input_monitor_path: Optional[Path] = None,
    output_file: Optional[Path] = None,
    since_utc: Optional[str] = None,
    supervisor_log_path: Optional[Path] = None,
) -> Dict[str, Any]:
    # Resolve monitor path
    resolved_path: Optional[Path] = None
    if input_monitor_path and input_monitor_path.exists():
        resolved_path = input_monitor_path
    elif DEFAULT_LOCAL_MONITOR.exists():
        resolved_path = DEFAULT_LOCAL_MONITOR
    elif DEFAULT_WORKSPACE_MONITOR.exists():
        resolved_path = DEFAULT_WORKSPACE_MONITOR
    else:
        raise FileNotFoundError(f"F1 Head Lag Monitor not found at {input_monitor_path or DEFAULT_LOCAL_MONITOR}")

    out_p = output_file or DEFAULT_OUTPUT

    # Resolve supervisor log path
    resolved_log_path: Optional[Path] = None
    if supervisor_log_path and supervisor_log_path.exists():
        resolved_log_path = supervisor_log_path
    elif DEFAULT_LOCAL_LOG.exists():
        resolved_log_path = DEFAULT_LOCAL_LOG
    elif DEFAULT_WORKSPACE_LOG.exists():
        resolved_log_path = DEFAULT_WORKSPACE_LOG

    # Determine since_dt
    since_dt: Optional[datetime] = None
    effective_since_str: Optional[str] = None
    if since_utc:
        since_dt = parse_iso_utc(since_utc)
        effective_since_str = since_utc
    else:
        since_dt = get_latest_supervised_since(resolved_log_path)
        effective_since_str = since_dt.isoformat() if since_dt else None

    # Safe snapshot reading
    with open(resolved_path, "rb") as f:
        raw_bytes = f.read()

    input_sha = compute_bytes_sha256(raw_bytes)
    data = json.loads(raw_bytes.decode("utf-8"))
    raw_time_series = data.get("time_series", [])
    parsed_samples = parse_time_series_samples(raw_time_series)

    evaluated_at = datetime.now(timezone.utc).isoformat()

    # Case 1: No supervised window (since is None because supervisor never ran)
    if since_dt is None:
        verdict = "F1_UNDECIDED_NO_SUPERVISED_WINDOW"
        detail = (
            "No active capture supervisor execution window detected (since_utc is null; capture supervisor has not executed). "
            "F1 lag evaluation requires empirical samples collected during supervised capture execution."
        )
        window_metrics = {
            "qualified_window_found": False,
            "window_start_utc": None,
            "window_end_utc": None,
            "window_duration_seconds": 0.0,
            "missing_duration_seconds": REQUIRED_WINDOW_SECONDS,
            "sample_count_n": 0,
            "min_lag_blocks": None,
            "p50_lag_blocks": None,
            "p95_lag_blocks": None,
            "max_lag_blocks": None,
        }
        report = {
            "schema_version": "ats-f1-verdict/1.0",
            "evaluated_at_utc": evaluated_at,
            "input_manifest": {
                "file_path": str(resolved_path),
                "sha256": input_sha,
                "total_samples_analyzed": len(parsed_samples),
                "supervisor_log_path": str(resolved_log_path) if resolved_log_path else None,
                "samples_after_since_filter": 0,
            },
            "evaluation_criteria": {
                "target_max_lag_blocks": LAG_THRESHOLD_BLOCKS,
                "required_continuous_window_seconds": REQUIRED_WINDOW_SECONDS,
                "max_sample_interval_seconds": MAX_SAMPLE_GAP_SECONDS,
                "since_utc": None,
            },
            "window_metrics": window_metrics,
            "verdict": verdict,
            "decision_detail": detail,
        }
        out_p.parent.mkdir(parents=True, exist_ok=True)
        with open(out_p, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)

        print(f"[+] F1 Verdict generated at: {out_p}")
        print(f"    - Input:           {resolved_path} (SHA: {input_sha})")
        print(f"    - Supervisor Log:  {resolved_log_path or 'None'}")
        print(f"    - Since UTC:       None")
        print(f"    - Final Verdict:   {verdict}")
        print(f"    - Detail:          {detail}")
        return report

    # Filter samples by since_dt (samples >= since_dt)
    filtered_samples = [s for s in parsed_samples if s["dt"] >= since_dt]
    qualifying_windows, all_segments = find_qualifying_windows(filtered_samples)

    if qualifying_windows:
        target_window = qualifying_windows[-1]
        start_utc = target_window[0]["timestamp_utc"]
        end_utc = target_window[-1]["timestamp_utc"]
        window_duration_s = (target_window[-1]["dt"] - target_window[0]["dt"]).total_seconds()

        valid_lags = [s["lag_blocks"] for s in target_window if isinstance(s["lag_blocks"], (int, float))]

        if valid_lags:
            valid_lags.sort()
            n = len(valid_lags)
            min_lag = int(min(valid_lags))
            max_lag = int(max(valid_lags))
            p50_lag = int(valid_lags[int(0.50 * n)])
            p95_lag = int(valid_lags[int(0.95 * n)])

            is_pass = (p95_lag < LAG_THRESHOLD_BLOCKS)
            verdict = "F1_PASS" if is_pass else "F1_HOT_PATH_INFEASIBLE_ON_FREE_RPC"
            detail = (
                f"Continuous window of {window_duration_s:.1f}s ({window_duration_s/3600.0:.2f}h) with {n} samples (since {effective_since_str}): "
                f"p95 lag {p95_lag} blocks {'<' if is_pass else '>='} threshold {LAG_THRESHOLD_BLOCKS} blocks."
            )
        else:
            verdict = "F1_UNDECIDED_INSUFFICIENT_WINDOW"
            min_lag = p50_lag = p95_lag = max_lag = None
            n = 0
            detail = f"Qualified time window since {effective_since_str} contained 0 valid numeric lag records."

        window_metrics = {
            "qualified_window_found": True,
            "window_start_utc": start_utc,
            "window_end_utc": end_utc,
            "window_duration_seconds": round(window_duration_s, 2),
            "missing_duration_seconds": 0.0,
            "sample_count_n": n,
            "min_lag_blocks": min_lag,
            "p50_lag_blocks": p50_lag,
            "p95_lag_blocks": p95_lag,
            "max_lag_blocks": max_lag,
        }
    else:
        longest_dur = 0.0
        best_seg = None
        for seg in all_segments:
            if len(seg) >= 2:
                dur = (seg[-1]["dt"] - seg[0]["dt"]).total_seconds()
                if dur > longest_dur:
                    longest_dur = dur
                    best_seg = seg

        missing_s = max(0.0, REQUIRED_WINDOW_SECONDS - longest_dur)
        verdict = "F1_UNDECIDED_INSUFFICIENT_WINDOW"
        detail = (
            f"Since {effective_since_str}, no continuous sampling window met required {REQUIRED_WINDOW_SECONDS:.0f}s (2.0h) with interval <= {MAX_SAMPLE_GAP_SECONDS}s. "
            f"Longest continuous segment was {longest_dur:.1f}s ({longest_dur/3600.0:.2f}h), "
            f"missing {missing_s:.1f}s ({missing_s/3600.0:.2f}h)."
        )
        window_metrics = {
            "qualified_window_found": False,
            "window_start_utc": best_seg[0]["timestamp_utc"] if best_seg else None,
            "window_end_utc": best_seg[-1]["timestamp_utc"] if best_seg else None,
            "window_duration_seconds": round(longest_dur, 2),
            "missing_duration_seconds": round(missing_s, 2),
            "sample_count_n": len(best_seg) if best_seg else 0,
            "min_lag_blocks": None,
            "p50_lag_blocks": None,
            "p95_lag_blocks": None,
            "max_lag_blocks": None,
        }

    report = {
        "schema_version": "ats-f1-verdict/1.0",
        "evaluated_at_utc": evaluated_at,
        "input_manifest": {
            "file_path": str(resolved_path),
            "sha256": input_sha,
            "total_samples_analyzed": len(parsed_samples),
            "supervisor_log_path": str(resolved_log_path) if resolved_log_path else None,
            "samples_after_since_filter": len(filtered_samples),
        },
        "evaluation_criteria": {
            "target_max_lag_blocks": LAG_THRESHOLD_BLOCKS,
            "required_continuous_window_seconds": REQUIRED_WINDOW_SECONDS,
            "max_sample_interval_seconds": MAX_SAMPLE_GAP_SECONDS,
            "since_utc": effective_since_str,
        },
        "window_metrics": window_metrics,
        "verdict": verdict,
        "decision_detail": detail,
    }

    out_p.parent.mkdir(parents=True, exist_ok=True)
    with open(out_p, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    print(f"[+] F1 Verdict generated at: {out_p}")
    print(f"    - Input:           {resolved_path} (SHA: {input_sha})")
    print(f"    - Supervisor Log:  {resolved_log_path or 'None'}")
    print(f"    - Since UTC:       {effective_since_str}")
    print(f"    - Samples Filtered: {len(filtered_samples)}/{len(parsed_samples)}")
    print(f"    - Qualified Window: {window_metrics['qualified_window_found']}")
    if window_metrics['qualified_window_found']:
        print(f"    - Window Duration:  {window_metrics['window_duration_seconds']}s")
        print(f"    - Samples (n):      {window_metrics['sample_count_n']}")
        print(f"    - p50 Lag:          {window_metrics['p50_lag_blocks']} blocks")
        print(f"    - p95 Lag:          {window_metrics['p95_lag_blocks']} blocks (Threshold < 600)")
    else:
        print(f"    - Longest Segment:  {window_metrics['window_duration_seconds']}s")
        print(f"    - Missing Duration: {window_metrics['missing_duration_seconds']}s")
    print(f"    - Final Verdict:    {verdict}")
    print(f"    - Detail:           {detail}")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="F1 Head Lag Verdict Evaluator")
    parser.add_argument("--input", type=Path, default=None, help="Path to F1_HEAD_LAG_MONITOR.json")
    parser.add_argument("--output", type=Path, default=None, help="Output path for F1_VERDICT.json")
    parser.add_argument("--since-utc", type=str, default=None, help="Filter samples on or after this ISO UTC timestamp")
    parser.add_argument("--supervisor-log", type=Path, default=None, help="Path to capture_supervisor.jsonl")
    args = parser.parse_args()

    evaluate_f1_verdict(
        input_monitor_path=args.input,
        output_file=args.output,
        since_utc=args.since_utc,
        supervisor_log_path=args.supervisor_log,
    )
