#!/usr/bin/env python3
"""
tools/compress_raw_capture.py: In-place gzip compressor for old sealed raw_capture segments.

Safety & Integrity invariants:
1. Refuses to run if target --raw-dir is not the configured raw_capture root.
2. Never compresses segments in the highest-numbered `overnight-w*` or `gapfill-*` run directory.
3. Only compresses run directories whose directory mtime is older than `--min-age-hours` (default 48).
4. Compresses ONLY sealed `segment_NNNNNN.jsonl` files.
5. Per file atomic workflow:
   gzip to `.gz.tmp` -> `fsync` -> rename to `.gz` -> verify gzip stream integrity and
   `sha256(decompressed) == MANIFEST sha256` (or `== sha256(original)` if MANIFEST lacks it)
   -> ONLY THEN `os.remove(original)`.
6. If verification fails, deletes the bad `.gz` / `.gz.tmp`, keeps the original `.jsonl` untouched,
   and reports the failure.
7. NEVER modifies or touches `MANIFEST.json`.
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

from segment_io import (
    compute_uncompressed_sha256,
    normalized_segment_key,
    verify_gzip_integrity,
)

DEFAULT_RAW_CAPTURE_ROOT = ROOT / "data" / "raw_capture"
DEFAULT_CONFIG_PATH = ROOT / "config" / "rh-observation.live.toml"


def _normalize_sha256(val: Optional[str]) -> Optional[str]:
    if not val or not isinstance(val, str):
        return None
    s = val.strip().lower()
    if s.startswith("0x"):
        s = s[2:]
    return s if s else None


def resolve_configured_raw_capture_root(config_path: Optional[Path] = None) -> Path:
    """Resolves the configured raw_capture root from env or config file, defaulting to data/raw_capture."""
    env_override = os.environ.get("ATS_RAW_CAPTURE_ROOT")
    if env_override:
        return Path(env_override).resolve()

    cfg_p = config_path or DEFAULT_CONFIG_PATH
    if cfg_p and cfg_p.is_file():
        try:
            if sys.version_info >= (3, 11):
                import tomllib
            else:
                import tomli as tomllib
            with open(cfg_p, "rb") as f:
                cfg = tomllib.load(f)
            raw_dir_cfg = (
                cfg.get("capture", {}).get("raw_dir")
                or cfg.get("raw_capture", {}).get("root_dir")
                or cfg.get("paths", {}).get("raw_capture_dir")
            )
            if raw_dir_cfg:
                p = Path(raw_dir_cfg)
                if not p.is_absolute():
                    p = ROOT / p
                return p.resolve()
        except Exception:
            pass

    return DEFAULT_RAW_CAPTURE_ROOT.resolve()


def _extract_run_number(run_name: str, prefix_pattern: str) -> Optional[Tuple[int, str]]:
    """Extracts (numeric_id, run_name) for matching run directories to find the highest-numbered run."""
    m = re.match(prefix_pattern, run_name)
    if not m:
        return None
    try:
        return (int(m.group(1)), run_name)
    except (ValueError, IndexError):
        return None


def find_protected_newest_runs(run_dirs: List[Path]) -> Set[str]:
    """
    Identifies the highest-numbered `overnight-w*` and highest-numbered `gapfill-*` run names.
    These active/latest runs are strictly excluded from compression.
    """
    protected: Set[str] = set()

    overnight_candidates: List[Tuple[int, str]] = []
    gapfill_candidates: List[Tuple[int, str]] = []

    for d in run_dirs:
        name = d.name
        ov = _extract_run_number(name, r"^overnight-w(\d+)")
        if ov is not None:
            overnight_candidates.append(ov)
            continue

        gf = _extract_run_number(name, r"^gapfill-(\d+)")
        if gf is not None:
            gapfill_candidates.append(gf)
            continue

    if overnight_candidates:
        overnight_candidates.sort(key=lambda x: (x[0], x[1]))
        protected.add(overnight_candidates[-1][1])

    if gapfill_candidates:
        gapfill_candidates.sort(key=lambda x: (x[0], x[1]))
        protected.add(gapfill_candidates[-1][1])

    return protected


def load_manifest_sha256_map(run_dir: Path) -> Dict[str, Dict[str, Any]]:
    """
    Reads MANIFEST.json in read-only mode without modifying it.
    Returns a mapping of normalized segment filename (e.g. 'segment_000000.jsonl') -> entry dict.
    """
    manifest_path = run_dir / "MANIFEST.json"
    result: Dict[str, Dict[str, Any]] = {}
    if not manifest_path.is_file():
        return result

    try:
        with open(manifest_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        entries: List[Dict[str, Any]] = []
        if isinstance(data, list):
            entries = [e for e in data if isinstance(e, dict)]
        elif isinstance(data, dict):
            segs = data.get("segments", [])
            if isinstance(segs, list):
                entries = [e for e in segs if isinstance(e, dict)]
        for item in entries:
            fname = item.get("file_name") or item.get("name") or item.get("file_path")
            if fname:
                norm_name = normalized_segment_key(Path(str(fname)).name)
                result[norm_name] = item
    except Exception:
        pass
    return result


def is_segment_sealed_for_compression(
    seg_path: Path,
    all_seg_keys_in_run: List[str],
    manifest_map: Dict[str, Dict[str, Any]],
) -> bool:
    """
    Determines whether a segment file is sealed and safe to compress:
    1. If present in MANIFEST.json and not explicitly marked `sealed: False`, it is sealed.
    2. If a higher-numbered segment exists in the same run directory, it is sealed.
    3. Otherwise, if MANIFEST.json is absent, sealed if file mtime is older than 600s.
    """
    norm_name = normalized_segment_key(seg_path.name)
    if norm_name in manifest_map:
        entry = manifest_map[norm_name]
        if entry.get("sealed") is False:
            return False
        return True

    if all_seg_keys_in_run and norm_name < max(all_seg_keys_in_run):
        return True

    if not manifest_map:
        try:
            age_sec = time.time() - seg_path.stat().st_mtime
            if age_sec >= 600:
                return True
        except OSError:
            return False

    return False


def verify_compressed_segment(gz_path: Path, expected_sha256_norm: str) -> Tuple[bool, str]:
    """
    Verifies that `gz_path` is a valid gzip stream and that its decompressed bytes
    match `expected_sha256_norm`.
    """
    if not verify_gzip_integrity(gz_path):
        return False, "gzip stream integrity check failed"

    try:
        actual_sha256 = compute_uncompressed_sha256(gz_path)
    except Exception as e:
        return False, f"decompression error during sha256 calculation: {e}"

    actual_norm = _normalize_sha256(actual_sha256)
    if actual_norm != expected_sha256_norm:
        return False, f"decompressed sha256 mismatch: got {actual_norm}, expected {expected_sha256_norm}"

    return True, "ok"


def compress_raw_capture(
    raw_dir: Path | str,
    configured_root: Optional[Path | str] = None,
    min_age_hours: float = 48.0,
    limit: Optional[int] = None,
    dry_run: bool = False,
    now_ts: Optional[float] = None,
    verifier_fn: Optional[Callable[[Path, str], Tuple[bool, str]]] = None,
) -> Dict[str, Any]:
    """
    Scans `raw_dir` and compresses eligible sealed segments in-place.
    Raises ValueError if `raw_dir` does not resolve to `configured_root`.
    """
    target_root = Path(raw_dir).resolve()
    expected_root = (
        Path(configured_root).resolve()
        if configured_root is not None
        else resolve_configured_raw_capture_root()
    )

    if target_root != expected_root:
        raise ValueError(
            f"Refusing to run: target path '{target_root}' is not the configured raw_capture root '{expected_root}'"
        )

    if not target_root.is_dir():
        raise ValueError(f"Target raw_capture root does not exist or is not a directory: '{target_root}'")

    current_time = now_ts if now_ts is not None else time.time()
    min_age_seconds = float(min_age_hours) * 3600.0
    verify_cb = verifier_fn or verify_compressed_segment

    run_dirs = sorted([d for d in target_root.iterdir() if d.is_dir()], key=lambda p: p.name)
    protected_runs = find_protected_newest_runs(run_dirs)

    skipped_protected_runs: List[str] = []
    skipped_young_runs: List[str] = []
    eligible_runs: List[Path] = []

    for r_dir in run_dirs:
        if r_dir.name in protected_runs:
            skipped_protected_runs.append(r_dir.name)
            continue

        try:
            dir_mtime = r_dir.stat().st_mtime
        except OSError:
            continue

        age_seconds = current_time - dir_mtime
        if age_seconds < min_age_seconds:
            skipped_young_runs.append(r_dir.name)
            continue

        eligible_runs.append(r_dir)

    compressed_files: List[Dict[str, Any]] = []
    skipped_unsealed: List[str] = []
    verification_failures: List[Dict[str, Any]] = []
    bytes_before_total = 0
    bytes_after_total = 0
    processed_count = 0

    for r_dir in eligible_runs:
        if limit is not None and processed_count >= limit:
            break

        try:
            orig_dir_stat = r_dir.stat()
            orig_dir_times = (orig_dir_stat.st_atime, orig_dir_stat.st_mtime)
        except OSError:
            orig_dir_times = None

        manifest_map = load_manifest_sha256_map(r_dir)
        all_jsonl = sorted(r_dir.glob("segment_*.jsonl"))
        all_gz = sorted(r_dir.glob("segment_*.jsonl.gz"))
        all_seg_keys = sorted(
            {normalized_segment_key(p.name) for p in all_jsonl}
            | {normalized_segment_key(p.name) for p in all_gz}
        )

        dir_modified = False
        for orig_path in all_jsonl:
            if limit is not None and processed_count >= limit:
                break

            if not orig_path.name.endswith(".jsonl") or orig_path.name.endswith(".jsonl.gz"):
                continue

            rel_str = f"{r_dir.name}/{orig_path.name}"
            if not is_segment_sealed_for_compression(orig_path, all_seg_keys, manifest_map):
                skipped_unsealed.append(rel_str)
                continue

            orig_size = orig_path.stat().st_size
            orig_sha256 = compute_uncompressed_sha256(orig_path)
            orig_sha_norm = _normalize_sha256(orig_sha256)
            assert orig_sha_norm is not None

            norm_name = normalized_segment_key(orig_path.name)
            manifest_entry = manifest_map.get(norm_name, {})
            manifest_sha_norm = _normalize_sha256(manifest_entry.get("sha256"))

            if manifest_sha_norm is not None:
                if orig_sha_norm != manifest_sha_norm:
                    verification_failures.append({
                        "segment": rel_str,
                        "stage": "pre_compress_manifest_check",
                        "reason": f"original file sha256 ({orig_sha_norm}) != MANIFEST sha256 ({manifest_sha_norm})",
                    })
                    continue
                expected_sha_norm = manifest_sha_norm
            else:
                expected_sha_norm = orig_sha_norm

            if dry_run:
                processed_count += 1
                bytes_before_total += orig_size
                compressed_files.append({
                    "segment": rel_str,
                    "dry_run": True,
                    "original_bytes": orig_size,
                    "expected_sha256": "0x" + expected_sha_norm,
                })
                continue

            tmp_gz_path = orig_path.with_name(orig_path.name + ".gz.tmp")
            gz_path = orig_path.with_name(orig_path.name + ".gz")

            try:
                orig_file_stat = orig_path.stat()
                with open(orig_path, "rb") as f_in:
                    with open(tmp_gz_path, "wb") as raw_out:
                        with gzip.GzipFile(
                            filename=orig_path.name,
                            mode="wb",
                            fileobj=raw_out,
                            mtime=int(orig_file_stat.st_mtime),
                        ) as gz_out:
                            while chunk := f_in.read(65536):
                                gz_out.write(chunk)
                        raw_out.flush()
                        os.fsync(raw_out.fileno())

                os.replace(tmp_gz_path, gz_path)
                dir_modified = True

                ok, reason = verify_cb(gz_path, expected_sha_norm)
                if not ok:
                    # Verification failed: remove bad .gz and preserve original .jsonl!
                    try:
                        if gz_path.exists():
                            os.remove(gz_path)
                    except OSError:
                        pass
                    verification_failures.append({
                        "segment": rel_str,
                        "stage": "post_compress_verify",
                        "reason": reason,
                    })
                    continue

                gz_size = gz_path.stat().st_size
                os.remove(orig_path)

                processed_count += 1
                bytes_before_total += orig_size
                bytes_after_total += gz_size
                compressed_files.append({
                    "segment": rel_str,
                    "compressed_segment": f"{r_dir.name}/{gz_path.name}",
                    "dry_run": False,
                    "original_bytes": orig_size,
                    "compressed_bytes": gz_size,
                    "sha256": "0x" + expected_sha_norm,
                })

            except Exception as exc:
                for cleanup_p in (tmp_gz_path, gz_path):
                    try:
                        if cleanup_p.exists():
                            os.remove(cleanup_p)
                    except OSError:
                        pass
                verification_failures.append({
                    "segment": rel_str,
                    "stage": "exception",
                    "reason": str(exc),
                })

        if dir_modified and orig_dir_times is not None:
            try:
                os.utime(r_dir, orig_dir_times)
            except OSError:
                pass

    status = "PASS" if not verification_failures else "PARTIAL_FAILURE"
    summary: Dict[str, Any] = {
        "schema_version": "ats-raw-capture-compress/1.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": status,
        "dry_run": dry_run,
        "raw_dir": str(target_root),
        "configured_root": str(expected_root),
        "min_age_hours": min_age_hours,
        "limit": limit,
        "protected_newest_runs": sorted(protected_runs),
        "skipped_protected_runs": sorted(skipped_protected_runs),
        "skipped_young_runs": sorted(skipped_young_runs),
        "eligible_runs_count": len(eligible_runs),
        "skipped_unsealed_segments": skipped_unsealed,
        "compressed_count": processed_count,
        "verification_failures_count": len(verification_failures),
        "verification_failures": verification_failures,
        "bytes_before": bytes_before_total,
        "bytes_after": bytes_after_total if not dry_run else None,
        "bytes_saved": (bytes_before_total - bytes_after_total) if not dry_run else None,
        "compressed_files": compressed_files,
    }
    return summary


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compress old sealed raw_capture segments (.jsonl -> .jsonl.gz) with strict sha256 verification."
    )
    parser.add_argument(
        "--raw-dir",
        type=str,
        default=str(DEFAULT_RAW_CAPTURE_ROOT),
        help="Path to target raw_capture directory (must match configured raw_capture root).",
    )
    parser.add_argument(
        "--min-age-hours",
        type=float,
        default=48.0,
        help="Minimum age of run directory mtime in hours before eligible for compression (default: 48).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum number of segment files to compress in this invocation.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="List segments that would be compressed without creating or deleting any files.",
    )
    args = parser.parse_args(argv)

    try:
        summary = compress_raw_capture(
            raw_dir=Path(args.raw_dir),
            min_age_hours=args.min_age_hours,
            limit=args.limit,
            dry_run=args.dry_run,
        )
    except ValueError as e:
        print(f"[ERROR] {e}", file=sys.stderr)
        return 2

    print(json.dumps(summary, indent=2))
    return 0 if summary["verification_failures_count"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
