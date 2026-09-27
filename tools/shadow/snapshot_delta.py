#!/usr/bin/env python3
"""
tools/shadow/snapshot_delta.py -- R20: read-only helper to inspect periodic
stats snapshots from <run-dir>/stats_snapshots.jsonl.

Computes window increase for quote_fail_reasons.MISSING_ETH_PRICE,
stats.eth_price_never_set, and quotes_attempted delta.

Exits with code 2 if the snapshot file is missing or empty.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Tuple


def _snapshot_epoch_seconds(snap: Dict[str, Any]) -> float:
    ts_val = snap.get("ts_utc")
    if ts_val is not None:
        if isinstance(ts_val, (int, float)):
            return float(ts_val)
        if isinstance(ts_val, str):
            try:
                dt = datetime.fromisoformat(ts_val.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt.timestamp()
            except Exception:
                pass
    return float(snap.get("elapsed_s", 0.0))


def resolve_snapshot_file(run_dir: Path) -> Path:
    p = Path(run_dir)
    if p.is_file():
        return p
    return p / "stats_snapshots.jsonl"


def load_snapshots(snapshot_file: Path) -> List[Dict[str, Any]]:
    if not snapshot_file.exists():
        print(f"[!] ERROR: snapshot file does not exist: {snapshot_file}", file=sys.stderr)
        sys.exit(2)

    try:
        raw_text = snapshot_file.read_text(encoding="utf-8")
    except Exception as e:
        print(f"[!] ERROR: unable to read snapshot file {snapshot_file}: {e}", file=sys.stderr)
        sys.exit(2)

    lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
    if not lines:
        print(f"[!] ERROR: snapshot file is empty: {snapshot_file}", file=sys.stderr)
        sys.exit(2)

    snapshots: List[Dict[str, Any]] = []
    for line_idx, line in enumerate(lines, 1):
        try:
            snapshots.append(json.loads(line))
        except json.JSONDecodeError as e:
            print(f"[!] WARNING: line {line_idx} in {snapshot_file} is not valid JSON: {e}", file=sys.stderr)
            continue

    if not snapshots:
        print(f"[!] ERROR: snapshot file contains no valid JSON lines: {snapshot_file}", file=sys.stderr)
        sys.exit(2)

    return snapshots


def _missing_eth_price_counter(snap: Dict[str, Any]) -> int:
    stats = snap.get("stats") or {}
    fail_reasons = stats.get("quote_fail_reasons") or {}
    return int(fail_reasons.get("MISSING_ETH_PRICE", 0))


def _quotes_attempted_counter(snap: Dict[str, Any]) -> int:
    stats = snap.get("stats") or {}
    return int(stats.get("quotes_attempted", 0))


def _reset_safe_increase(window_snapshots: List[Dict[str, Any]], counter_fn) -> Tuple[int, bool]:
    """Sums max(0, curr - prev) across consecutive snapshots in the window
    (Prometheus-style counter `increase()`), instead of a single
    latest-minus-baseline subtraction. A live shadow run's PipelineStats
    counters only ever go UP within one process -- but stats_snapshots.jsonl
    is opened in append mode, so if the runner crashes and is restarted
    against the same --out directory, the next process starts every counter
    back at 0 and appends into the SAME file. A naive latest-baseline
    subtraction spanning that restart produces a negative, silently-"OK"
    delta that hides real failures accrued after the restart. Returns
    (window_increase, counter_reset_detected)."""
    if len(window_snapshots) < 2:
        return 0, False
    total = 0
    reset_detected = False
    prev = counter_fn(window_snapshots[0])
    for snap in window_snapshots[1:]:
        curr = counter_fn(snap)
        if curr < prev:
            # Counter dropped -- treat as a reset: the process (and its
            # counters) restarted between these two snapshots, so whatever
            # `curr` has accumulated since is a fresh increase from 0.
            reset_detected = True
            total += curr
        else:
            total += curr - prev
        prev = curr
    return total, reset_detected


def compute_snapshot_delta(
    snapshots: List[Dict[str, Any]],
    window_seconds: float = 3600.0,
    anomaly_threshold: float = 50.0,
) -> Dict[str, Any]:
    latest = snapshots[-1]
    latest_epoch = _snapshot_epoch_seconds(latest)
    target_epoch = latest_epoch - window_seconds
    earliest_epoch = _snapshot_epoch_seconds(snapshots[0])

    if len(snapshots) < 2 or earliest_epoch > target_epoch + 1e-6:
        baseline_idx = 0
        window_truncated = True
    else:
        window_truncated = False
        baseline_idx = min(
            range(len(snapshots)),
            key=lambda i: abs(_snapshot_epoch_seconds(snapshots[i]) - target_epoch),
        )
    baseline = snapshots[baseline_idx]
    window_snapshots = snapshots[baseline_idx:]

    baseline_epoch = _snapshot_epoch_seconds(baseline)
    actual_window_seconds = max(0.0, latest_epoch - baseline_epoch)

    latest_stats = latest.get("stats") or {}

    eth_price_never_set = bool(latest_stats.get("eth_price_never_set", False))

    latest_missing = _missing_eth_price_counter(latest)
    missing_increase, missing_reset = _reset_safe_increase(window_snapshots, _missing_eth_price_counter)

    latest_quotes_attempted = _quotes_attempted_counter(latest)
    quotes_attempted_delta, quotes_reset = _reset_safe_increase(window_snapshots, _quotes_attempted_counter)

    counter_reset_detected = missing_reset or quotes_reset

    price_source_anomaly = bool(missing_increase > anomaly_threshold)

    insufficient_snapshots = len(snapshots) < 2
    degradation_notes: List[str] = []
    if insufficient_snapshots:
        degradation_notes.append(f"insufficient snapshots: count={len(snapshots)} (< 2)")
    if window_truncated:
        degradation_notes.append(
            f"window truncated: requested {window_seconds:.1f}s, actual window spans {actual_window_seconds:.1f}s"
        )
    if counter_reset_detected:
        degradation_notes.append(
            "counter reset detected within window (process likely restarted against the same run-dir); "
            "window increase computed reset-safe (sum of non-negative consecutive deltas)"
        )

    # ANTI-FABRICATION: conclusion strictly assembled from variables, flippable with data, no adjectives
    conclusion_parts: List[str] = []
    if price_source_anomaly:
        conclusion_parts.append(
            f"ANOMALY: MISSING_ETH_PRICE increase={missing_increase} > threshold={anomaly_threshold}"
        )
    else:
        conclusion_parts.append(
            f"OK: MISSING_ETH_PRICE increase={missing_increase} <= threshold={anomaly_threshold}"
        )
    if eth_price_never_set:
        conclusion_parts.append("eth_price_never_set=True")
    if degradation_notes:
        conclusion_parts.append(f"CRITERIA_DEGRADED({'; '.join(degradation_notes)})")

    conclusion = " | ".join(conclusion_parts)

    return {
        "latest_snapshot_ts": latest.get("ts_utc"),
        "baseline_snapshot_ts": baseline.get("ts_utc"),
        "snapshot_count": len(snapshots),
        "window_seconds_requested": window_seconds,
        "window_seconds_actual": round(actual_window_seconds, 3),
        "window_truncated": window_truncated,
        "insufficient_snapshots": insufficient_snapshots,
        "counter_reset_detected": counter_reset_detected,
        "degraded_criteria": bool(degradation_notes),
        "degradation_notes": degradation_notes,
        "eth_price_never_set": eth_price_never_set,
        "missing_eth_price_cumulative": latest_missing,
        "missing_eth_price_window_increase": missing_increase,
        "MISSING_ETH_PRICE_cumulative": latest_missing,
        "MISSING_ETH_PRICE_window_increase": missing_increase,
        "quotes_attempted_counter_name": "quotes_attempted",
        "quotes_attempted_cumulative": latest_quotes_attempted,
        "quotes_attempted_delta": quotes_attempted_delta,
        "anomaly_threshold": anomaly_threshold,
        "price_source_anomaly": price_source_anomaly,
        "conclusion": conclusion,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="R20: snapshot_delta -- compute stats delta over a sliding time window from stats_snapshots.jsonl"
    )
    parser.add_argument(
        "--run-dir",
        type=Path,
        required=True,
        help="Path to the shadow run directory containing stats_snapshots.jsonl (or direct path to JSONL file).",
    )
    parser.add_argument(
        "--window-seconds",
        type=float,
        default=3600.0,
        help="Sliding time window in seconds (default: 3600.0).",
    )
    parser.add_argument(
        "--anomaly-threshold",
        type=float,
        default=50.0,
        help="Threshold for MISSING_ETH_PRICE increase above which price_source_anomaly is true (default: 50.0).",
    )

    args = parser.parse_args()

    snapshot_file = resolve_snapshot_file(args.run_dir)
    snapshots = load_snapshots(snapshot_file)
    delta = compute_snapshot_delta(
        snapshots=snapshots,
        window_seconds=args.window_seconds,
        anomaly_threshold=args.anomaly_threshold,
    )
    print(json.dumps(delta, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
