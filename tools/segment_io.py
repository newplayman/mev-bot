#!/usr/bin/env python3
"""
Segment I/O and Gzip Abstraction Helper for ATS Raw Capture.

Provides uniform file discovery, key normalization, transparent gzip reading,
and streaming sha256 verification across raw_capture segments.
"""

from __future__ import annotations

import gzip
import hashlib
import os
import re
from pathlib import Path
from typing import IO, Any, Dict, List, Optional, Tuple, Union

SEGMENT_FILENAME_PATTERN = re.compile(r"^segment_.*\.jsonl(\.gz)?$")


def normalized_segment_key(path: Union[str, Path]) -> str:
    """
    Normalizes a segment file path or name by stripping a trailing '.gz'.
    Ensures that 'segment_000000.jsonl.gz' and 'segment_000000.jsonl'
    produce the exact same key string (e.g. for cursors and duplicate tracking).
    """
    path_str = str(path)
    if path_str.endswith(".gz"):
        return path_str[:-3]
    return path_str


def is_segment_filename(name: str) -> bool:
    """Returns True if the filename matches raw capture segment pattern."""
    return bool(SEGMENT_FILENAME_PATTERN.match(name))


def open_segment_text(
    path: Union[str, Path],
    mode: str = "rt",
    encoding: str = "utf-8",
    errors: str = "replace",
) -> IO[Any]:
    """
    Opens a segment file in text mode, transparently decompressing if it ends in '.gz'.
    Can be used as a context manager: `with open_segment_text(path) as f:`.
    """
    path_str = str(path)
    gz_mode = mode
    if "t" not in gz_mode and "b" not in gz_mode:
        gz_mode = gz_mode + "t"
    if path_str.endswith(".gz"):
        return gzip.open(path, mode=gz_mode, encoding=encoding, errors=errors)
    return open(path, mode=mode, encoding=encoding, errors=errors)


def compute_uncompressed_sha256(
    path: Union[str, Path],
    chunk_size: int = 65536,
) -> str:
    """
    Computes sha256 over uncompressed bytes with bounded memory (streaming).
    Returns '0x' prefixed hex digest.
    For '.gz' files, decompresses on the fly and hashes the uncompressed stream.
    Raises gzip/zlib/IO errors if the compressed file is corrupted.
    """
    path_obj = Path(path)
    h = hashlib.sha256()

    if str(path_obj).endswith(".gz"):
        with gzip.open(path_obj, "rb") as gz:
            while chunk := gz.read(chunk_size):
                h.update(chunk)
    else:
        with open(path_obj, "rb") as f:
            while chunk := f.read(chunk_size):
                h.update(chunk)

    return "0x" + h.hexdigest()


def verify_gzip_integrity(
    path: Union[str, Path],
    expected_uncompressed_sha256: Optional[str] = None,
    chunk_size: int = 65536,
) -> bool:
    """
    Verifies that a '.gz' file can be decompressed cleanly without corruption.
    If expected_uncompressed_sha256 is provided, verifies that computed sha256 matches.
    Returns True if valid, False otherwise.
    """
    path_obj = Path(path)
    if not path_obj.exists():
        return False

    h = hashlib.sha256()
    try:
        with gzip.open(path_obj, "rb") as gz:
            while chunk := gz.read(chunk_size):
                if expected_uncompressed_sha256 is not None:
                    h.update(chunk)
    except Exception:
        return False

    if expected_uncompressed_sha256 is not None:
        digest = "0x" + h.hexdigest()
        exp_clean = expected_uncompressed_sha256.lower()
        if not exp_clean.startswith("0x"):
            exp_clean = "0x" + exp_clean
        if digest.lower() != exp_clean:
            return False

    return True


def find_run_segments_with_duplicates(
    run_dir: Path,
    prefer_uncompressed: bool = True,
) -> Tuple[List[Path], int]:
    """
    Discovers all segment files in run_dir (.jsonl and .jsonl.gz).
    When both X.jsonl and X.jsonl.gz exist:
      - Counts once
      - Prefers .jsonl (if prefer_uncompressed is True) or .jsonl.gz
      - Increments duplicate count
    Returns: (selected_segment_paths_sorted, duplicate_count)
    """
    if not run_dir.exists() or not run_dir.is_dir():
        return [], 0

    all_files = sorted(
        [
            p
            for p in run_dir.iterdir()
            if p.is_file() and is_segment_filename(p.name)
        ],
        key=lambda p: p.name,
    )

    by_stem: Dict[str, Dict[str, Path]] = {}
    for p in all_files:
        norm_name = normalized_segment_key(p.name)
        if norm_name not in by_stem:
            by_stem[norm_name] = {}
        if p.name.endswith(".gz"):
            by_stem[norm_name]["gz"] = p
        else:
            by_stem[norm_name]["raw"] = p

    selected: List[Path] = []
    duplicate_count = 0

    for norm_name in sorted(by_stem.keys()):
        forms = by_stem[norm_name]
        has_raw = "raw" in forms
        has_gz = "gz" in forms

        if has_raw and has_gz:
            duplicate_count += 1
            if prefer_uncompressed:
                selected.append(forms["raw"])
            else:
                selected.append(forms["gz"])
        elif has_raw:
            selected.append(forms["raw"])
        elif has_gz:
            selected.append(forms["gz"])

    selected.sort(key=lambda p: normalized_segment_key(p.name))
    return selected, duplicate_count


def iter_segment_files(
    run_dir: Path,
    prefer_uncompressed: bool = True,
) -> List[Path]:
    """
    Discovers segment files in run_dir with duplicate deduplication.
    Convenience wrapper around find_run_segments_with_duplicates.
    """
    selected, _ = find_run_segments_with_duplicates(
        run_dir, prefer_uncompressed=prefer_uncompressed
    )
    return selected


def resolve_segment_path(
    run_dir: Path,
    file_name: str,
) -> Optional[Path]:
    """
    Resolves a segment path under run_dir given a file_name (e.g. from MANIFEST.json).
    Checks exact match first, then checks with '.gz' suffix if uncompressed does not exist,
    or strips '.gz' if given a .gz filename but only uncompressed exists.
    """
    p = run_dir / file_name
    if p.exists():
        return p

    if file_name.endswith(".gz"):
        uncompressed = run_dir / file_name[:-3]
        if uncompressed.exists():
            return uncompressed
    else:
        compressed = run_dir / (file_name + ".gz")
        if compressed.exists():
            return compressed

    return None
