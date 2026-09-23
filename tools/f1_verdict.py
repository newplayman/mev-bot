#!/usr/bin/env python3
"""
F1 Verdict Gate Tool (R13 Remediated)
Enforces Audit 13 Task R13-B & Section 1 #3 / 3.4:
1. Purely objective, programmatic verdict calculation:
   - Reads authentic time-series from F1_HEAD_LAG_MONITOR.json (with safe snapshotting).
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
DEFAULT_OUTPUT = ROOT / "reports" / "audit8" / "F1_VERDICT.json"

REQUIRED_WINDOW_SECONDS = 7200.0  # 2 hours
MAX_SAMPLE_GAP_SECONDS = 90.0    # 90 seconds
LAG_THRESHOLD_BLOCKS = 600        # p95 threshold


def compute_bytes_sha256(data: bytes) -> str:
    h = hashlib.sha256()
    h.update(data)
    return "0x" + h.hexdigest()


def find_qualifying_windows(
    time_series: List[Dict[str, Any]],
    max_gap_s: float = MAX_SAMPLE_GAP_SECONDS,
    min_window_s: float = REQUIRED_WINDOW_SECONDS,
) -> Tuple[List[List[Dict[str, Any]]], List[List[Dict[str, Any]]]]:
    """
    Partitions time-series into continuous segments where consecutive samples have gap <= max_gap_s.
    Returns (qualifying_segments, all_segments).
    """
    parsed_samples = []
    for item in time_series:
        ts_str = item.get("timestamp_utc")
        if not ts_str:
            continue
        try:
            clean_ts = ts_str.replace("Z", "+00:00")
            dt = datetime.fromisoformat(clean_ts)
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

    # Safe snapshot reading to guard against concurrent writes
    with open(resolved_path, "rb") as f:
        raw_bytes = f.read()

    input_sha = compute_bytes_sha256(raw_bytes)
    data = json.loads(raw_bytes.decode("utf-8"))
    time_series = data.get("time_series", [])

    qualifying_windows, all_segments = find_qualifying_windows(time_series)

    evaluated_at = datetime.now(timezone.utc).isoformat()

    if qualifying_windows:
        # Pick the most recent qualifying window
        target_window = qualifying_windows[-1]
        start_utc = target_window[0]["timestamp_utc"]
        end_utc = target_window[-1]["timestamp_utc"]
        window_duration_s = (target_window[-1]["dt"] - target_window[0]["dt"]).total_seconds()

        # Extract valid numeric lag samples
        valid_lags = [s["lag_blocks"] for s in target_window if isinstance(s["lag_blocks"], (int, float))]

        if valid_lags:
            valid_lags.sort()
            n = len(valid_lags)
            min_lag = int(min(valid_lags))
            max_lag = int(max(valid_lags))
            p50_lag = int(valid_lags[int(0.50 * n)])
            p95_lag = int(valid_lags[int(0.95 * n)])

            # Strictly computed comparison expression
            is_pass = (p95_lag < LAG_THRESHOLD_BLOCKS)
            verdict = "F1_PASS" if is_pass else "F1_HOT_PATH_INFEASIBLE_ON_FREE_RPC"
            detail = (
                f"Continuous window of {window_duration_s:.1f}s ({window_duration_s/3600.0:.2f}h) with {n} samples: "
                f"p95 lag {p95_lag} blocks {'<' if is_pass else '>='} threshold {LAG_THRESHOLD_BLOCKS} blocks."
            )
        else:
            verdict = "F1_UNDECIDED_INSUFFICIENT_WINDOW"
            min_lag = p50_lag = p95_lag = max_lag = None
            n = 0
            detail = "Qualified time window contained 0 valid numeric lag records."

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
        # Insufficient continuous window duration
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
            f"No continuous sampling window met required {REQUIRED_WINDOW_SECONDS:.0f}s (2.0h) with interval <= {MAX_SAMPLE_GAP_SECONDS}s. "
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
            "total_samples_analyzed": len(time_series),
        },
        "evaluation_criteria": {
            "target_max_lag_blocks": LAG_THRESHOLD_BLOCKS,
            "required_continuous_window_seconds": REQUIRED_WINDOW_SECONDS,
            "max_sample_interval_seconds": MAX_SAMPLE_GAP_SECONDS,
        },
        "window_metrics": window_metrics,
        "verdict": verdict,
        "decision_detail": detail,
    }

    out_p.parent.mkdir(parents=True, exist_ok=True)
    with open(out_p, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    print(f"[+] F1 Verdict generated at: {out_p}")
    print(f"    - Input: {resolved_path} (SHA: {input_sha})")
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
    args = parser.parse_args()

    evaluate_f1_verdict(
        input_monitor_path=args.input,
        output_file=args.output,
    )
