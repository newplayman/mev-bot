#!/usr/bin/env python3
"""
tools/block_time_index.py: Block timestamp index and interpolation tool (R14-COV).
Zero RPC, Zero Network.

Extracts (block, ts) anchors from eth_getLogs records in sealed segments,
provides piecewise linear interpolation for block <-> timestamp conversions,
and executes leave-one-out cross-validation (LOOCV) fit self-checks.
"""

from __future__ import annotations

import argparse
from bisect import bisect_left
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import statistics
import sys
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from segment_io import iter_segment_files, normalized_segment_key, open_segment_text

DEFAULT_INTEGRITY_PATH = ROOT / "reports" / "audit8" / "CAPTURE_INTEGRITY.json"
DEFAULT_ANCHORS_PATH = ROOT / "data" / "block_time_anchors.json"


def compute_sha256(file_path: Path) -> str:
    """Computes SHA-256 hex digest of a file."""
    h = hashlib.sha256()
    with open(file_path, "rb") as fp:
        while chunk := fp.read(65536):
            h.update(chunk)
    return h.hexdigest()


def build_anchors(
    segment_paths: Iterable[Path | str],
    step_blocks: int = 500,
) -> List[Tuple[int, int]]:
    """
    Extracts (block, ts) anchors from eth_getLogs records in segment files.
    - Keeps all unique blocks or downsamples by step_blocks (default 500).
    - Always preserves the first and last block of each segment.
    - Discards invalid non-positive timestamps (ts <= 0).
    """
    raw_anchors_by_file: List[List[Tuple[int, int]]] = []

    for p in segment_paths:
        seg_file = Path(p)
        if not seg_file.is_file():
            continue
        file_anchors_map: Dict[int, int] = {}
        try:
            with open_segment_text(seg_file) as fp:
                for line in fp:
                    line_s = line.strip()
                    if not line_s:
                        continue
                    try:
                        rec = json.loads(line_s)
                    except Exception:
                        continue

                    logs: List[Dict[str, Any]] = []
                    if isinstance(rec, dict):
                        if "payload_json" in rec and isinstance(rec["payload_json"], dict):
                            res = rec["payload_json"].get("result")
                            if isinstance(res, list):
                                logs = res
                        elif "blockNumber" in rec:
                            logs = [rec]
                    elif isinstance(rec, list):
                        logs = rec

                    for log in logs:
                        if not isinstance(log, dict):
                            continue
                        bn_raw = log.get("blockNumber")
                        ts_raw = log.get("blockTimestamp")
                        if bn_raw is None or ts_raw is None:
                            continue
                        try:
                            bn = int(bn_raw, 16) if isinstance(bn_raw, str) else int(bn_raw)
                            ts = int(ts_raw, 16) if isinstance(ts_raw, str) else int(ts_raw)
                        except Exception:
                            continue
                        if bn > 0 and ts > 0:
                            file_anchors_map[bn] = ts
        except Exception as e:
            print(f"[!] Warning reading segment {seg_file}: {e}", file=sys.stderr)

        if file_anchors_map:
            sorted_file_anchors = sorted(file_anchors_map.items(), key=lambda x: x[0])
            if step_blocks > 0 and len(sorted_file_anchors) > 2:
                sampled: List[Tuple[int, int]] = [sorted_file_anchors[0]]
                last_b = sorted_file_anchors[0][0]
                for b, t in sorted_file_anchors[1:-1]:
                    if b - last_b >= step_blocks:
                        sampled.append((b, t))
                        last_b = b
                if sorted_file_anchors[-1][0] > sampled[-1][0]:
                    sampled.append(sorted_file_anchors[-1])
                raw_anchors_by_file.append(sampled)
            else:
                raw_anchors_by_file.append(sorted_file_anchors)

    return merge_anchors(*raw_anchors_by_file)


def extract_anchors_from_radar_report(
    report_input: Path | str | Dict[str, Any],
) -> List[Tuple[int, int]]:
    """
    Extracts (open_block, block_timestamp) anchors from verified_opportunities in a radar report.
    Discards invalid timestamps or blocks (<= 0).
    """
    if isinstance(report_input, (str, Path)):
        p = Path(report_input)
        if not p.is_file():
            return []
        try:
            with open(p, "r", encoding="utf-8") as fp:
                data = json.load(fp)
        except Exception as e:
            print(f"[!] Warning reading radar report {p}: {e}", file=sys.stderr)
            return []
    elif isinstance(report_input, dict):
        data = report_input
    else:
        return []

    anchors_map: Dict[int, int] = {}
    for ep in data.get("verified_opportunities", []):
        if not isinstance(ep, dict):
            continue
        ob = ep.get("open_block")
        ts = ep.get("block_timestamp")
        if ob is None or ts is None:
            continue
        try:
            b_val = int(ob, 16) if isinstance(ob, str) and ob.startswith("0x") else int(ob)
            t_val = int(ts, 16) if isinstance(ts, str) and ts.startswith("0x") else int(ts)
        except Exception:
            continue
        if b_val > 0 and t_val > 0:
            anchors_map[b_val] = t_val

    return sorted(anchors_map.items(), key=lambda x: x[0])


def load_anchors_from_file(anchors_path: Path | str) -> List[Tuple[int, int]]:
    """Loads existing (block, ts) anchors from block_time_anchors.json if present."""
    p = Path(anchors_path)
    if not p.is_file():
        return []
    loaded_map: Dict[int, int] = {}
    try:
        with open(p, "r", encoding="utf-8") as fp:
            data = json.load(fp)
            for item in data.get("anchors", []):
                if isinstance(item, (list, tuple)) and len(item) >= 2:
                    try:
                        b_val = int(item[0])
                        t_val = int(round(float(item[1])))
                        if b_val > 0 and t_val > 0:
                            loaded_map[b_val] = t_val
                    except Exception:
                        continue
    except Exception as e:
        print(f"[!] Warning reading anchors file {p}: {e}", file=sys.stderr)
    return sorted(loaded_map.items(), key=lambda x: x[0])


def merge_anchors(*anchor_sources: Iterable[Tuple[int, int | float]]) -> List[Tuple[int, int]]:
    """
    Merges anchors from multiple sources:
    (a) radar report verified_opportunities (open_block + block_timestamp > 0)
    (b) existing data/block_time_anchors.json (if present)
    (c) log blockTimestamp (> 0)
    Deduplicates by block number and sorts by block number ascending.
    """
    merged_map: Dict[int, int] = {}
    for src in anchor_sources:
        if not src:
            continue
        for item in src:
            if not isinstance(item, (list, tuple)) or len(item) < 2:
                continue
            try:
                b_val = int(item[0])
                t_val = int(round(float(item[1])))
                if b_val > 0 and t_val > 0:
                    merged_map[b_val] = t_val
            except Exception:
                continue
    return sorted(merged_map.items(), key=lambda x: x[0])


class BlockTimeIndex:
    """
    Piecewise linear interpolation index for block number <-> unix timestamp.
    Does NOT extrapolate: returns None for queries outside the observed anchor range.
    """

    def __init__(self, anchors: Sequence[Tuple[int, int | float]]):
        dedup_map: Dict[int, float] = {}
        for b, t in anchors:
            dedup_map[int(b)] = float(t)
        self.sorted_anchors: List[Tuple[int, float]] = sorted(dedup_map.items(), key=lambda x: x[0])
        self.blocks: List[int] = [b for b, _ in self.sorted_anchors]
        self.timestamps: List[float] = [t for _, t in self.sorted_anchors]

        self.ts_sorted_anchors: List[Tuple[int, float]] = sorted(dedup_map.items(), key=lambda x: (x[1], x[0]))
        self.ts_blocks: List[int] = [b for b, _ in self.ts_sorted_anchors]
        self.ts_values: List[float] = [t for _, t in self.ts_sorted_anchors]

    def __len__(self) -> int:
        return len(self.sorted_anchors)

    @property
    def min_block(self) -> Optional[int]:
        return self.blocks[0] if self.blocks else None

    @property
    def max_block(self) -> Optional[int]:
        return self.blocks[-1] if self.blocks else None

    @property
    def min_timestamp(self) -> Optional[float]:
        return self.ts_values[0] if self.ts_values else None

    @property
    def max_timestamp(self) -> Optional[float]:
        return self.ts_values[-1] if self.ts_values else None

    def block_to_ts(self, b: int | float) -> Optional[float]:
        """
        Converts block number to unix timestamp using piecewise linear interpolation.
        Returns None if b is outside [min_block, max_block].
        """
        if not self.blocks:
            return None
        b_val = float(b)
        if b_val < self.blocks[0] or b_val > self.blocks[-1]:
            return None

        idx = bisect_left(self.blocks, b_val)
        if idx < len(self.blocks) and self.blocks[idx] == b_val:
            return self.timestamps[idx]

        b1, b2 = self.blocks[idx - 1], self.blocks[idx]
        ts1, ts2 = self.timestamps[idx - 1], self.timestamps[idx]
        if b2 == b1:
            return ts1
        ratio = (b_val - b1) / (b2 - b1)
        return ts1 + ratio * (ts2 - ts1)

    def ts_to_block(self, ts: int | float) -> Optional[int]:
        """
        Converts unix timestamp to block number using piecewise linear interpolation.
        Returns None if ts is outside [min_timestamp, max_timestamp].
        """
        if not self.ts_values:
            return None
        ts_val = float(ts)
        if ts_val < self.ts_values[0] or ts_val > self.ts_values[-1]:
            return None

        idx = bisect_left(self.ts_values, ts_val)
        if idx < len(self.ts_values) and self.ts_values[idx] == ts_val:
            return self.ts_blocks[idx]

        b1, b2 = self.ts_blocks[idx - 1], self.ts_blocks[idx]
        ts1, ts2 = self.ts_values[idx - 1], self.ts_values[idx]
        if ts2 == ts1:
            return b1
        ratio = (ts_val - ts1) / (ts2 - ts1)
        return int(round(b1 + ratio * (b2 - b1)))


def load_integrity_and_build_index(
    report_data_or_ops: Dict[str, Any] | List[Dict[str, Any]],
    integrity_path: Optional[Path | str] = None,
    anchors_path: Optional[Path | str] = None,
) -> Tuple[Optional[BlockTimeIndex], Optional[Dict[str, Any]]]:
    """
    Shared helper for resummarize and hourly refresh (R14-COV R3):
    1. Loads integrity from integrity_path (default reports/audit8/CAPTURE_INTEGRITY.json).
       When missing or invalid, runs as NOT_EVALUATED (integrity_data=None) and logs an explanation.
    2. Builds BlockTimeIndex by merging anchors extracted from verified_opportunities in
       report_data_or_ops with any file anchors from anchors_path (default data/block_time_anchors.json).
    Returns (block_time_index, integrity_data).
    """
    if integrity_path in (False, "NONE", "none"):
        integrity_p = None
    elif integrity_path is not None:
        integrity_p = Path(integrity_path)
    else:
        integrity_p = DEFAULT_INTEGRITY_PATH

    integrity_data: Optional[Dict[str, Any]] = None
    if integrity_p is not None and integrity_p.is_file():
        try:
            with open(integrity_p, "r", encoding="utf-8") as f:
                integrity_data = json.load(f)
        except Exception as e:
            print(f"[*] Warning: Failed to parse integrity file at {integrity_p}: {e}; running coverage evaluation as NOT_EVALUATED.")
            integrity_data = None
    else:
        missing_target = integrity_p if integrity_p is not None else "None"
        print(f"[*] Integrity file not found at {missing_target}; running coverage evaluation as NOT_EVALUATED.")
        integrity_data = None

    anc_p = Path(anchors_path) if anchors_path is not None else DEFAULT_ANCHORS_PATH
    file_anchors = load_anchors_from_file(anc_p) if anc_p.is_file() else []

    if isinstance(report_data_or_ops, dict):
        radar_anchors = extract_anchors_from_radar_report(report_data_or_ops)
    elif isinstance(report_data_or_ops, list):
        radar_anchors = extract_anchors_from_radar_report({"verified_opportunities": report_data_or_ops})
    else:
        radar_anchors = []

    merged_anchors = merge_anchors(radar_anchors, file_anchors)
    block_time_idx: Optional[BlockTimeIndex] = BlockTimeIndex(merged_anchors) if merged_anchors else None

    return block_time_idx, integrity_data


def compute_fit_check(
    anchors: Sequence[Tuple[int, int | float]],
    k: int = 1,
    max_error_threshold_seconds: float = 60.0,
    min_anchors_threshold: int = 10,
) -> Dict[str, Any]:
    """
    Leave-one-out cross-validation (LOOCV) fit self-check:
    - Tests leaving out every k-th anchor (default k=1).
    - Measures interpolation error against left/right neighbors.
    - If max error > max_error_threshold_seconds (default 60.0s) or anchor count < min_anchors_threshold (default 10),
      flags fit_status as DEGENERATE.
    """
    n = len(anchors)
    if n < 3:
        fit_status = "DEGENERATE"
        deg_reason = f"锚点数不足以执行留一法自检 (n={n} < {min_anchors_threshold}，门槛: {min_anchors_threshold})"
        return {
            "fit_status": fit_status,
            "max_error_threshold_seconds": max_error_threshold_seconds,
            "min_anchors_threshold": min_anchors_threshold,
            "tested_points_count": 0,
            "max_error_seconds": None,
            "p50_error_seconds": None,
            "p90_error_seconds": None,
            "max_anchor_gap_blocks": 0,
            "fit_degenerate_reason": deg_reason,
            "fitted_seconds_per_block": None,
        }

    b_span = anchors[-1][0] - anchors[0][0]
    ts_span = anchors[-1][1] - anchors[0][1]
    slope = (ts_span / b_span) if b_span > 0 else None

    errors: List[float] = []
    step = max(1, k)
    test_indices = list(range(1, n - 1, step))

    for i in test_indices:
        b_prev, ts_prev = anchors[i - 1]
        b_curr, ts_curr = anchors[i]
        b_next, ts_next = anchors[i + 1]
        if b_next == b_prev:
            interp_ts = float(ts_prev)
        else:
            interp_ts = float(ts_prev) + (b_curr - b_prev) * (float(ts_next) - float(ts_prev)) / (b_next - b_prev)
        errors.append(abs(interp_ts - float(ts_curr)))

    max_err = max(errors) if errors else 0.0
    p50_err = statistics.median(errors) if errors else 0.0
    if len(errors) >= 10:
        p90_err = statistics.quantiles(errors, n=10)[8]
    elif errors:
        sorted_errs = sorted(errors)
        idx90 = min(len(sorted_errs) - 1, int(round(0.9 * (len(sorted_errs) - 1))))
        p90_err = sorted_errs[idx90]
    else:
        p90_err = 0.0

    max_gap = max(anchors[i][0] - anchors[i - 1][0] for i in range(1, n))

    # Threshold checks
    is_deg = False
    deg_reasons = []
    if n < min_anchors_threshold:
        is_deg = True
        deg_reasons.append(f"锚点数不足 (n={n} < {min_anchors_threshold}，门槛: {min_anchors_threshold})")
    if max_err > max_error_threshold_seconds:
        is_deg = True
        deg_reasons.append(
            f"留一法插值最大误差 {max_err:.4f}s > {max_error_threshold_seconds:.1f}s 门槛 (门槛: {max_error_threshold_seconds:.1f}s)"
        )

    fit_status = "DEGENERATE" if is_deg else "VALID"
    deg_reason = "；".join(deg_reasons) if is_deg else None

    return {
        "fit_status": fit_status,
        "max_error_threshold_seconds": max_error_threshold_seconds,
        "min_anchors_threshold": min_anchors_threshold,
        "tested_points_count": len(errors),
        "max_error_seconds": round(max_err, 4),
        "p50_error_seconds": round(p50_err, 4),
        "p90_error_seconds": round(p90_err, 4),
        "max_anchor_gap_blocks": max_gap,
        "fit_degenerate_reason": deg_reason,
        "fitted_seconds_per_block": round(slope, 6) if slope is not None else None,
    }


def save_anchors_file(
    out_file: Path | str,
    all_anchors: Sequence[Tuple[int, int | float]],
    k_fold: int = 1,
    max_error_threshold: float = 60.0,
) -> Dict[str, Any]:
    """
    Builds the ats-block-time-anchors/1.0 JSON payload for an already merged,
    deduplicated, block-ascending anchors list, then writes it atomically
    (temp file + os.replace) to out_file. Creates parent directories and the
    file itself if they do not already exist. Used by both the CLI (main())
    and the hourly radar's per-run anchor refresh (R14-ANCHOR) so both paths
    share one schema and one atomic-write implementation.
    """
    out_p = Path(out_file)
    anchors_list: List[Tuple[int, int]] = [(int(b), int(round(float(t)))) for b, t in all_anchors]
    fit_check = compute_fit_check(
        anchors_list,
        k=k_fold,
        max_error_threshold_seconds=max_error_threshold,
    )
    out_data: Dict[str, Any] = {
        "schema_version": "ats-block-time-anchors/1.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "total_anchors_count": len(anchors_list),
        "earliest_block": anchors_list[0][0] if anchors_list else None,
        "latest_block": anchors_list[-1][0] if anchors_list else None,
        "fit_check": fit_check,
        "anchors": anchors_list,
    }

    out_p.parent.mkdir(parents=True, exist_ok=True)
    temp_out = out_p.with_suffix(".tmp")
    with open(temp_out, "w", encoding="utf-8") as out_fp:
        json.dump(out_data, out_fp, indent=2)
    temp_out.replace(out_p)
    return out_data


def find_sealed_segment_files(raw_dir: Path) -> List[Path]:
    """Discovers all sealed segment files under raw_dir."""
    sealed_files: List[Path] = []
    if not raw_dir.is_dir():
        return sealed_files

    # Check subdirectories
    subdirs = [d for d in raw_dir.iterdir() if d.is_dir()]
    if not subdirs:
        subdirs = [raw_dir]
    else:
        # Also include raw_dir itself in case segments are directly inside
        subdirs.append(raw_dir)

    for sdir in set(subdirs):
        manifest_path = sdir / "MANIFEST.json"
        run_manifest_path = sdir / "RUN_MANIFEST.json"

        manifest_data: Optional[Any] = None
        if manifest_path.is_file():
            try:
                with open(manifest_path, "r", encoding="utf-8") as mf:
                    manifest_data = json.load(mf)
            except Exception:
                pass
        elif run_manifest_path.is_file():
            try:
                with open(run_manifest_path, "r", encoding="utf-8") as rmf:
                    manifest_data = json.load(rmf)
            except Exception:
                pass

        seg_files = iter_segment_files(sdir)
        for sfile in seg_files:
            if manifest_data is not None:
                # If manifest explicitly marks file as unsealed
                if isinstance(manifest_data, list):
                    norm_sfile = normalized_segment_key(sfile.name)
                    match_item = next(
                        (
                            item
                            for item in manifest_data
                            if isinstance(item, dict)
                            and normalized_segment_key(str(item.get("file_name", ""))) == norm_sfile
                        ),
                        None,
                    )
                    if match_item is not None and match_item.get("sealed") is False:
                        continue
                elif isinstance(manifest_data, dict):
                    if manifest_data.get("sealed") is False:
                        continue
                sealed_files.append(sfile)
            else:
                # Without manifest, check mtime >= 10m
                try:
                    if (datetime.now().timestamp() - sfile.stat().st_mtime) >= 600:
                        sealed_files.append(sfile)
                except OSError:
                    pass

    return sorted(set(sealed_files))


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Extract (block, ts) anchors from radar reports, existing anchors, and sealed segments, and build linear interpolation index."
    )
    parser.add_argument("--raw-dir", type=str, default=None, help="Directory containing raw capture segments")
    parser.add_argument("--radar-report", type=str, default=None, help="Path to radar report (e.g. STOCK_TOKEN_ARB_RADAR.json) to extract anchors from verified_opportunities")
    parser.add_argument("--out", type=str, required=True, help="Output path for block_time_anchors.json")
    parser.add_argument("--cursor", type=str, default=None, help="Optional cursor file tracking processed segment sha256")
    parser.add_argument("--step-blocks", type=int, default=500, help="Downsampling step in blocks (default: 500)")
    parser.add_argument("--k-fold", type=int, default=1, help="Step k for leave-one-out cross validation (default: 1)")
    parser.add_argument("--max-error-threshold", type=float, default=60.0, help="Max error threshold in seconds for fit check (default: 60.0)")
    args = parser.parse_args()

    out_file = Path(args.out)
    cursor_file = Path(args.cursor) if args.cursor else out_file.with_suffix(".cursor.json")

    # (a) Radar report anchors
    radar_anchors: List[Tuple[int, int]] = []
    if args.radar_report:
        radar_p = Path(args.radar_report)
        if radar_p.is_file():
            radar_anchors = extract_anchors_from_radar_report(radar_p)
            print(f"[*] Extracted {len(radar_anchors)} anchors from radar report {radar_p}.")
        else:
            print(f"[!] Warning: radar report {radar_p} not found.", file=sys.stderr)

    # (b) Existing anchors from --out
    existing_anchors: List[Tuple[int, int]] = []
    if out_file.is_file():
        existing_anchors = load_anchors_from_file(out_file)
        if existing_anchors:
            print(f"[*] Loaded {len(existing_anchors)} existing anchors from {out_file}.")

    # (c) Segments from --raw-dir
    raw_anchors: List[Tuple[int, int]] = []
    cursor_data: Dict[str, Any] = {"processed_segments": {}}
    if args.raw_dir:
        raw_dir = Path(args.raw_dir)
        if cursor_file.is_file():
            try:
                with open(cursor_file, "r", encoding="utf-8") as cf:
                    cursor_data = json.load(cf)
            except Exception as e:
                print(f"[!] Warning reading cursor {cursor_file}: {e}", file=sys.stderr)

        processed_map: Dict[str, Dict[str, Any]] = cursor_data.get("processed_segments", {})
        sealed_files = find_sealed_segment_files(raw_dir)
        segments_to_process: List[Path] = []
        new_hashes: Dict[str, Dict[str, Any]] = {}

        for sfile in sealed_files:
            sha = compute_sha256(sfile)
            rel_key = str(sfile.relative_to(raw_dir)) if raw_dir in sfile.parents else sfile.name
            if rel_key in processed_map and processed_map[rel_key].get("sha256") == sha:
                continue
            segments_to_process.append(sfile)
            new_hashes[rel_key] = {
                "sha256": sha,
                "byte_size": sfile.stat().st_size,
                "processed_at_utc": datetime.now(timezone.utc).isoformat(),
            }

        print(f"[*] Found {len(sealed_files)} sealed segment files ({len(segments_to_process)} new to process).")
        raw_anchors = build_anchors(segments_to_process, step_blocks=args.step_blocks)

        processed_map.update(new_hashes)
        cursor_data["processed_segments"] = processed_map
        cursor_data["last_run_utc"] = datetime.now(timezone.utc).isoformat()
        cursor_data["total_segments_indexed"] = len(processed_map)

        cursor_file.parent.mkdir(parents=True, exist_ok=True)
        temp_cursor = cursor_file.with_suffix(".tmp")
        with open(temp_cursor, "w", encoding="utf-8") as cur_fp:
            json.dump(cursor_data, cur_fp, indent=2)
        temp_cursor.replace(cursor_file)

    # Merge (a), (b), (c)
    all_anchors = merge_anchors(radar_anchors, existing_anchors, raw_anchors)
    out_data = save_anchors_file(
        out_file,
        all_anchors,
        k_fold=args.k_fold,
        max_error_threshold=args.max_error_threshold,
    )
    fit_check = out_data["fit_check"]

    print(f"[✓] Saved {len(all_anchors)} anchors to {out_file}.")
    print(f"[*] Fit check: status={fit_check['fit_status']}, max_err={fit_check['max_error_seconds']}s (threshold: {fit_check['max_error_threshold_seconds']}s), p50_err={fit_check['p50_error_seconds']}s.")


if __name__ == "__main__":
    main()
