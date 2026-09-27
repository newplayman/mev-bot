#!/usr/bin/env python3
"""
BSC raw-segment retention sweep (R18-O1).

Moves ".sealed" BSC forward-capture segments older than --days (default 14)
from <data_dir>/segments/ into a cold-storage directory (default
<data_dir>/cold_segments/). This NEVER deletes data -- only moves it -- so a
wrong --days value, a bad cold-dir path, or any other operator mistake is
recoverable by moving the files back; nothing is destroyed. See
docs/r18/DISPATCH_R18_CN.md O1.5 and deploy/R18_RUNBOOK_CN.md for the
operator-facing rollback procedure.

Segment age is taken from the segment's own timestamp in manifest.json
(sealed_at_utc for a normally-sealed segment, recovered_at_utc for one
recovered as truncated by tools/bsc_forward_capture.py's crash-recovery path)
when available -- that is the moment the data actually became immutable, not
whatever mtime a copy/rsync/tar happened to leave behind. Falling back to the
file's own mtime only when no manifest entry exists for it (e.g. an operator
copied a segment in by hand without its manifest.json).

Only files ending in exactly ".sealed" are ever swept. ".sealed.truncated"
segments (see tools/bsc_forward_capture.py's SegmentManager class docstring)
are deliberately left alone: they need a main-reviewer's eyes, not a timer.

Dry-run by default; pass --apply to actually move files.

Usage:
  python3 tools/retention_sweep.py                        # dry run, default 14 days
  python3 tools/retention_sweep.py --days 7 --apply         # actually move
  python3 tools/retention_sweep.py --data-dir data/bsc_forward --cold-dir /mnt/cold/bsc_forward --apply
  python3 tools/retention_sweep.py --json                   # machine-readable plan
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = ROOT / "data" / "bsc_forward"
DEFAULT_RETENTION_DAYS = 14.0


def parse_iso8601(s: str) -> datetime:
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def load_manifest_timestamps(data_dir: Path) -> Dict[str, str]:
    """
    Returns {filename: iso8601_timestamp} covering both manifest.sealed_segments
    (sealed_at_utc) and manifest.truncated_segments (recovered_at_utc). Never
    raises: a missing or unreadable manifest.json just means every segment
    falls back to its file mtime.
    """
    manifest_file = data_dir / "manifest.json"
    result: Dict[str, str] = {}
    if not manifest_file.exists():
        return result
    try:
        with open(manifest_file, "r", encoding="utf-8") as f:
            manifest = json.load(f)
    except Exception:
        return result

    for s in manifest.get("sealed_segments", []) or []:
        fn = s.get("filename")
        ts = s.get("sealed_at_utc")
        if fn and ts:
            result[fn] = ts
    for s in manifest.get("truncated_segments", []) or []:
        fn = s.get("filename")
        ts = s.get("recovered_at_utc")
        if fn and ts:
            result[fn] = ts
    return result


def segment_age_days(path: Path, manifest_ts_by_name: Dict[str, str], now: datetime) -> float:
    ts = manifest_ts_by_name.get(path.name)
    if ts:
        try:
            sealed_at = parse_iso8601(ts)
            return (now - sealed_at).total_seconds() / 86400.0
        except Exception:
            pass
    mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
    return (now - mtime).total_seconds() / 86400.0


def plan_sweep(data_dir: Path, days: float, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """
    Read-only: returns the list of segments eligible to move, without
    touching disk. Each item: {"path": Path, "age_days": float, "size_bytes": int}.
    """
    now = now or datetime.now(timezone.utc)
    segments_dir = data_dir / "segments"
    if not segments_dir.exists():
        return []
    manifest_ts_by_name = load_manifest_timestamps(data_dir)

    plan: List[Dict[str, Any]] = []
    for p in sorted(segments_dir.glob("*.sealed")):
        # Path.glob("*.sealed") already excludes "*.sealed.truncated" (it does
        # not end in exactly ".sealed"), but the check is kept explicit here
        # since "never sweep a truncated segment" is a safety property this
        # tool must hold even if the glob pattern above ever changes.
        if not p.is_file() or p.name.endswith(".sealed.truncated"):
            continue
        age_days = segment_age_days(p, manifest_ts_by_name, now)
        if age_days >= days:
            plan.append(
                {
                    "path": p,
                    "age_days": round(age_days, 2),
                    "size_bytes": p.stat().st_size,
                }
            )
    return plan


def apply_sweep(plan: List[Dict[str, Any]], cold_dir: Path) -> List[Dict[str, Any]]:
    """
    Moves each planned segment into cold_dir (created if needed), preserving
    its filename. Uses shutil.move (a rename when cold_dir is on the same
    filesystem, copy-then-remove-source otherwise): either way the source
    segment is never left partially written and never simply deleted -- a
    copy-then-remove always has both the source AND a byte-identical
    destination on disk simultaneously before the source is unlinked.
    A destination that already exists is skipped and reported rather than
    overwritten (should not happen -- segment filenames are unique -- but
    "never overwrite" is a harder guarantee worth keeping even so).
    """
    cold_dir.mkdir(parents=True, exist_ok=True)
    moved: List[Dict[str, Any]] = []
    for item in plan:
        src: Path = item["path"]
        dst = cold_dir / src.name
        if dst.exists():
            print(
                f"[retention_sweep] SKIP (destination already exists, not overwriting): {dst}",
                file=sys.stderr,
            )
            continue
        shutil.move(str(src), str(dst))
        moved.append({"from": str(src), "to": str(dst), "size_bytes": item["size_bytes"]})
    return moved


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Move BSC raw-capture segments older than --days into cold storage. "
            "Dry-run by default; NEVER deletes -- only moves."
        )
    )
    parser.add_argument(
        "--data-dir", type=Path, default=DEFAULT_DATA_DIR,
        help=f"BSC forward-capture data dir containing segments/ and manifest.json (default: {DEFAULT_DATA_DIR})",
    )
    parser.add_argument(
        "--cold-dir", type=Path, default=None,
        help="Cold storage destination directory (default: <data-dir>/cold_segments)",
    )
    parser.add_argument(
        "--days", type=float, default=DEFAULT_RETENTION_DAYS,
        help=f"Move segments sealed more than this many days ago (default: {DEFAULT_RETENTION_DAYS})",
    )
    parser.add_argument(
        "--apply", action="store_true",
        help="Actually move files. Without this flag, only prints the plan (dry run, the default).",
    )
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON instead of text")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)

    data_dir: Path = args.data_dir
    cold_dir: Path = args.cold_dir or (data_dir / "cold_segments")

    plan = plan_sweep(data_dir, args.days)

    if not args.apply:
        result = {
            "mode": "dry_run",
            "data_dir": str(data_dir),
            "cold_dir": str(cold_dir),
            "retention_days": args.days,
            "candidate_count": len(plan),
            "candidate_bytes": sum(i["size_bytes"] for i in plan),
            "candidates": [
                {"filename": i["path"].name, "age_days": i["age_days"], "size_bytes": i["size_bytes"]}
                for i in plan
            ],
        }
        if args.json:
            print(json.dumps(result, indent=2))
        else:
            print(
                f"[retention_sweep] DRY RUN: {len(plan)} segment(s) >= {args.days}d old "
                f"({result['candidate_bytes']} bytes) would move {data_dir / 'segments'} -> {cold_dir}"
            )
            for i in plan:
                print(f"  would move: {i['path'].name}  age={i['age_days']}d  size={i['size_bytes']}B")
            print("[retention_sweep] pass --apply to actually move these files (nothing is ever deleted)")
        return 0

    moved = apply_sweep(plan, cold_dir)
    result = {
        "mode": "apply",
        "data_dir": str(data_dir),
        "cold_dir": str(cold_dir),
        "retention_days": args.days,
        "moved_count": len(moved),
        "moved_bytes": sum(m["size_bytes"] for m in moved),
        "moved": moved,
    }
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(
            f"[retention_sweep] moved {len(moved)} segment(s) ({result['moved_bytes']} bytes) "
            f"{data_dir / 'segments'} -> {cold_dir}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
