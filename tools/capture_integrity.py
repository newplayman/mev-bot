#!/usr/bin/env python3
"""
ATS Capture Integrity & Continuous Gap Inspection Tool (Audit 13 Task R13-F)

Strictly satisfies Audit 13 Task R13-F Requirement 1:
1. Purely offline, read-only inspection.
2. Scans all eth_getLogs records across data/raw_capture/*/ to extract fromBlock / toBlock.
3. Merges contiguous/overlapping intervals to establish covered blocks.
4. Identifies all gaps in the [earliest_block, latest_durable_block] span.
5. Emits reports/audit8/CAPTURE_INTEGRITY.json containing:
   - covered_intervals_count
   - gaps list (start_block, end_block, span_blocks)
   - coverage_rate and total_span_blocks
   - input_manifest with per-segment sha256 checksums and byte counts
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    from tools.topic_categories import load_topics_and_categories, classify_topic_key
except ImportError:  # executed as a script / imported with tools/ on sys.path
    from topic_categories import load_topics_and_categories, classify_topic_key

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LOCAL_RAW = ROOT / "data" / "raw_capture"
DEFAULT_WORKSPACE_RAW = Path("/home/u00/Documents/ChatGPT/work/RH_ATOMIC_TURNOVER_SHADOW_v1.1/data/raw_capture")
DEFAULT_OUTPUT_FILE = ROOT / "reports" / "audit8" / "CAPTURE_INTEGRITY.json"

LOGS_RANGE_PATTERN = re.compile(
    r"fromBlock=(0x[0-9a-fA-F]+|\d+),\s*toBlock=(0x[0-9a-fA-F]+|\d+)"
)


_SHA256_CACHE: Dict[Tuple[str, float, int], str] = {}


def compute_file_sha256(path: Path) -> str:
    """Computes standard sha256 hex digest for a file, cached by (path, mtime, size)."""
    stat = path.stat()
    cache_key = (str(path.resolve()), stat.st_mtime, stat.st_size)
    if cache_key in _SHA256_CACHE:
        return _SHA256_CACHE[cache_key]

    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    digest = "0x" + h.hexdigest()
    _SHA256_CACHE[cache_key] = digest
    return digest


def parse_block_value(val_str: str) -> Optional[int]:
    """Parses hex or decimal block string to integer."""
    if not val_str:
        return None
    val_str = val_str.strip()
    try:
        if val_str.startswith("0x") or val_str.startswith("0X"):
            return int(val_str, 16)
        return int(val_str)
    except ValueError:
        return None


def extract_log_interval(record: Dict[str, Any]) -> Optional[Tuple[int, int]]:
    """
    Extracts (from_block, to_block) from an eth_getLogs record.
    Checks params_summary string first, then payload_json params if summary fails.
    """
    # 1. Inspect params_summary
    summary = record.get("params_summary")
    if summary:
        m = LOGS_RANGE_PATTERN.search(str(summary))
        if m:
            b1 = parse_block_value(m.group(1))
            b2 = parse_block_value(m.group(2))
            if b1 is not None and b2 is not None and b2 >= b1:
                return (b1, b2)

    # 2. Fallback to payload_json params if available
    payload = record.get("payload_json")
    if isinstance(payload, dict):
        params = payload.get("params")
        if isinstance(params, list) and params:
            filter_obj = params[0]
            if isinstance(filter_obj, dict):
                fb_str = filter_obj.get("fromBlock")
                tb_str = filter_obj.get("toBlock")
                if fb_str and tb_str:
                    b1 = parse_block_value(str(fb_str))
                    b2 = parse_block_value(str(tb_str))
                    if b1 is not None and b2 is not None and b2 >= b1:
                        return (b1, b2)

    return None


def merge_intervals(intervals: List[Tuple[int, int]]) -> List[List[int]]:
    """
    Sorts and merges overlapping or contiguous integer intervals.
    e.g. [1, 10] and [11, 20] merge into [1, 20].
    """
    if not intervals:
        return []

    sorted_ivs = sorted(intervals, key=lambda x: (x[0], x[1]))
    merged: List[List[int]] = []

    for start, end in sorted_ivs:
        if not merged:
            merged.append([start, end])
        else:
            prev_start, prev_end = merged[-1]
            if start <= prev_end + 1:
                merged[-1][1] = max(prev_end, end)
            else:
                merged.append([start, end])

    return merged


def resolve_raw_dir(
    custom_raw_dir: Optional[Path] = None,
    workspace_root: Optional[Path] = None,
) -> Path:
    """Resolves directory containing raw_capture segments."""
    if custom_raw_dir is not None:
        return custom_raw_dir
    if workspace_root is not None:
        return workspace_root / "data" / "raw_capture"
    env_ws = os.environ.get("ATS_WORKSPACE_ROOT")
    if env_ws:
        return Path(env_ws) / "data" / "raw_capture"
    if DEFAULT_LOCAL_RAW.exists():
        return DEFAULT_LOCAL_RAW
    if DEFAULT_WORKSPACE_RAW.exists():
        return DEFAULT_WORKSPACE_RAW
    return DEFAULT_LOCAL_RAW


def scan_raw_capture(
    raw_dir: Path,
) -> Tuple[List[Tuple[int, int]], List[Dict[str, Any]]]:
    """
    Scans all segment_*.jsonl files in raw_dir subdirectories.
    Returns:
      intervals: list of (from_block, to_block)
      manifest_entries: list of file metadata dicts
    """
    intervals: List[Tuple[int, int]] = []
    manifest_entries: List[Dict[str, Any]] = []

    if not raw_dir.exists():
        return intervals, manifest_entries

    run_dirs = sorted([d for d in raw_dir.iterdir() if d.is_dir()])

    for run_dir in run_dirs:
        segment_files = sorted(run_dir.glob("segment_*.jsonl"))
        for seg_file in segment_files:
            file_sha = compute_file_sha256(seg_file)
            file_size = seg_file.stat().st_size
            rec_count = 0
            log_records = 0

            with open(seg_file, "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    line_str = line.strip()
                    if not line_str:
                        continue
                    rec_count += 1
                    try:
                        record = json.loads(line_str)
                    except Exception:
                        continue

                    if record.get("method") == "eth_getLogs":
                        iv = extract_log_interval(record)
                        if iv is not None:
                            intervals.append(iv)
                            log_records += 1

            manifest_entries.append({
                "file_path": str(seg_file),
                "run_id": run_dir.name,
                "file_name": seg_file.name,
                "byte_size": file_size,
                "sha256": file_sha,
                "record_count": rec_count,
                "eth_getlogs_count": log_records,
            })

    return intervals, manifest_entries


def inspect_capture_integrity(
    raw_dir: Optional[Path] = None,
    workspace_root: Optional[Path] = None,
    output_file: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Performs full integrity scan and computes gap coverage.
    Writes reports/audit8/CAPTURE_INTEGRITY.json.
    """
    resolved_raw = resolve_raw_dir(custom_raw_dir=raw_dir, workspace_root=workspace_root)
    out_path = output_file or DEFAULT_OUTPUT_FILE

    intervals, manifest = scan_raw_capture(resolved_raw)

    merged = merge_intervals(intervals)

    if not merged:
        report: Dict[str, Any] = {
            "schema_version": "ats-capture-integrity/1.0",
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "raw_capture_dir": str(resolved_raw),
            "status": "DEGENERATE_NO_RAW_DATA",
            "files_scanned_count": len(manifest),
            "eth_getlogs_records_count": 0,
            "earliest_block": None,
            "latest_durable_block": None,
            "total_span_blocks": 0,
            "total_covered_blocks": 0,
            "coverage_rate": 0.0,
            "coverage_percentage": "0.00%",
            "covered_intervals_count": 0,
            "covered_intervals": [],
            "gaps_count": 0,
            "total_gap_blocks": 0,
            "gaps": [],
            "input_manifest": manifest,
        }
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)
        return report

    earliest = merged[0][0]
    latest = merged[-1][1]
    total_span = latest - earliest + 1
    total_covered = sum(e - s + 1 for s, e in merged)
    coverage_rate = total_covered / total_span if total_span > 0 else 0.0

    gaps: List[Dict[str, int]] = []
    total_gap_blocks = 0
    for i in range(len(merged) - 1):
        g_start = merged[i][1] + 1
        g_end = merged[i + 1][0] - 1
        g_span = g_end - g_start + 1
        if g_span > 0:
            gaps.append({
                "gap_index": len(gaps) + 1,
                "start_block": g_start,
                "end_block": g_end,
                "span_blocks": g_span,
            })
            total_gap_blocks += g_span

    covered_intervals_list = [
        {"start_block": s, "end_block": e, "span_blocks": e - s + 1}
        for s, e in merged
    ]

    report = {
        "schema_version": "ats-capture-integrity/1.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "raw_capture_dir": str(resolved_raw),
        "status": "VERIFIED_OFFLINE",
        "files_scanned_count": len(manifest),
        "eth_getlogs_records_count": len(intervals),
        "earliest_block": earliest,
        "latest_durable_block": latest,
        "total_span_blocks": total_span,
        "total_covered_blocks": total_covered,
        "coverage_rate": round(coverage_rate, 8),
        "coverage_percentage": f"{coverage_rate * 100.0:.4f}%",
        "covered_intervals_count": len(merged),
        "covered_intervals": covered_intervals_list,
        "gaps_count": len(gaps),
        "total_gap_blocks": total_gap_blocks,
        "gaps": gaps,
        "input_manifest": manifest,
    }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    return report


def main() -> int:
    parser = argparse.ArgumentParser(
        description="ATS Capture Integrity & Continuous Gap Inspection Tool"
    )
    parser.add_argument(
        "--raw-dir",
        type=Path,
        default=None,
        help="Path to raw_capture directory containing run subdirectories",
    )
    parser.add_argument(
        "--workspace-root",
        type=Path,
        default=None,
        help="Workspace root containing data/raw_capture",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_FILE,
        help="Output report destination (default: reports/audit8/CAPTURE_INTEGRITY.json)",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Suppress console output",
    )
    args = parser.parse_args()

    report = inspect_capture_integrity(
        raw_dir=args.raw_dir,
        workspace_root=args.workspace_root,
        output_file=args.output,
    )

    if not args.quiet:
        print(f"\n=======================================================")
        print(f"  ATS Capture Integrity Scan: {report['status']}")
        print(f"=======================================================")
        print(f"  Raw Directory:      {report['raw_capture_dir']}")
        print(f"  Files Scanned:      {report['files_scanned_count']}")
        print(f"  eth_getLogs Count:  {report['eth_getlogs_records_count']}")
        print(f"  Earliest Block:     {report['earliest_block']}")
        print(f"  Latest Durable:     {report['latest_durable_block']}")
        print(f"  Total Span:         {report['total_span_blocks']:,} blocks" if report['total_span_blocks'] else "  Total Span: 0")
        print(f"  Covered Blocks:     {report['total_covered_blocks']:,} blocks" if report['total_covered_blocks'] else "  Covered Blocks: 0")
        print(f"  Coverage:           {report['coverage_percentage']} ({report['covered_intervals_count']} intervals)")
        print(f"  Gaps Detected:      {report['gaps_count']} (total {report['total_gap_blocks']:,} blocks)" if report['total_gap_blocks'] else f"  Gaps Detected: {report['gaps_count']}")
        if report["gaps"]:
            print("\n  Top Gaps (Earliest to Latest):")
            for g in report["gaps"][:10]:
                print(f"    - Gap #{g['gap_index']}: {g['start_block']:,} -> {g['end_block']:,} ({g['span_blocks']:,} blocks)")
        print(f"\n  Report saved to:    {args.output}")
        print(f"=======================================================\n")

    return 0


if __name__ == "__main__":
    sys.exit(main())
