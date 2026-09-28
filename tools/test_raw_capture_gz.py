#!/usr/bin/env python3
"""
Unit tests for raw_capture transparent gzip (.jsonl.gz) support and compress_raw_capture.py tool.
Tests conform strictly to synthetic fixtures without network or RPC calls.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import shutil
import time
from pathlib import Path
from typing import Any, Dict, List

import pytest

from tools.segment_io import (
    compute_uncompressed_sha256,
    find_run_segments_with_duplicates,
    iter_segment_files,
    normalized_segment_key,
    open_segment_text,
    resolve_segment_path,
    verify_gzip_integrity,
)
from tools.compress_raw_capture import (
    compress_raw_capture,
    find_protected_newest_runs,
    resolve_configured_raw_capture_root,
)
from tools.capture_integrity import (
    inspect_capture_integrity,
    scan_raw_capture,
)
from tools.stock_arb_hourly import (
    find_newly_sealed_segments as stock_arb_find_segments,
    load_cursor as stock_arb_load_cursor,
)
from tools.rh_radar_hourly import (
    find_newly_sealed_segments as rh_radar_find_segments,
    load_cursor as rh_radar_load_cursor,
)


def _make_dummy_log(block_number: int, address: str = "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca") -> Dict[str, Any]:
    return {
        "address": address,
        "blockNumber": hex(block_number),
        "transactionHash": "0x" + hashlib.sha256(f"tx_{block_number}".encode()).hexdigest(),
        "topics": ["0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"],
        "data": "0x" + "0" * 320,
    }


def _create_synthetic_segment(
    seg_path: Path,
    from_block: int,
    to_block: int,
    is_gz: bool = False,
) -> str:
    lines = []
    for b in range(from_block, to_block + 1):
        rec = {
            "method": "eth_getLogs",
            "received_utc": "2026-09-28T12:00:00Z",
            "params_summary": f"[fromBlock={hex(b)}, toBlock={hex(b)}]",
            "payload_json": {
                "params": [{"fromBlock": hex(b), "toBlock": hex(b)}],
                "result": [_make_dummy_log(b)],
            },
        }
        lines.append(json.dumps(rec) + "\n")
    content = "".join(lines).encode("utf-8")
    sha256_uncompressed = "0x" + hashlib.sha256(content).hexdigest()

    if is_gz:
        with gzip.open(seg_path, "wb") as f:
            f.write(content)
    else:
        with open(seg_path, "wb") as f:
            f.write(content)

    return sha256_uncompressed


def test_segment_io_helpers(tmp_path: Path):
    plain_seg = tmp_path / "segment_000000.jsonl"
    gz_seg = tmp_path / "segment_000001.jsonl.gz"

    sha0 = _create_synthetic_segment(plain_seg, 100, 105, is_gz=False)
    sha1 = _create_synthetic_segment(gz_seg, 106, 110, is_gz=True)

    # Test normalized_segment_key
    assert normalized_segment_key(plain_seg.name) == "segment_000000.jsonl"
    assert normalized_segment_key(gz_seg.name) == "segment_000001.jsonl"
    assert normalized_segment_key("run1/segment_000001.jsonl.gz") == "run1/segment_000001.jsonl"

    # Test open_segment_text
    with open_segment_text(plain_seg) as f:
        lines0 = list(f)
        assert len(lines0) == 6
    with open_segment_text(gz_seg) as f:
        lines1 = list(f)
        assert len(lines1) == 5

    # Test compute_uncompressed_sha256
    assert compute_uncompressed_sha256(plain_seg) == sha0
    assert compute_uncompressed_sha256(gz_seg) == sha1

    # Test verify_gzip_integrity
    assert verify_gzip_integrity(gz_seg) is True
    assert verify_gzip_integrity(gz_seg, expected_uncompressed_sha256=sha1) is True
    assert verify_gzip_integrity(gz_seg, expected_uncompressed_sha256=sha0) is False
    corrupt_gz = tmp_path / "corrupt.jsonl.gz"
    corrupt_gz.write_bytes(b"\x1f\x8b\x08\x00corrupted-junk-payload")
    assert verify_gzip_integrity(corrupt_gz) is False

    # Test iter_segment_files & resolve_segment_path
    segs = iter_segment_files(tmp_path)
    assert len(segs) == 2
    assert segs[0].name == "segment_000000.jsonl"
    assert segs[1].name == "segment_000001.jsonl.gz"

    resolved0 = resolve_segment_path(tmp_path, "segment_000000.jsonl")
    assert resolved0 == plain_seg
    resolved1 = resolve_segment_path(tmp_path, "segment_000001.jsonl")
    assert resolved1 == gz_seg


def test_capture_integrity_identical_before_after_compression(tmp_path: Path):
    """
    Integrity report must be identical for a run dir before and after compressing its segments:
    same gaps, same counts, same coverage, same block span.
    """
    run_dir = tmp_path / "raw_capture" / "overnight-w0001"
    run_dir.mkdir(parents=True)

    # Segment 0: blocks 100..150
    # Segment 1: blocks 155..200 (creating an intentional gap 151..154 to verify same gaps before/after)
    seg0 = run_dir / "segment_000000.jsonl"
    seg1 = run_dir / "segment_000001.jsonl"

    sha0 = _create_synthetic_segment(seg0, 100, 150, is_gz=False)
    sha1 = _create_synthetic_segment(seg1, 155, 200, is_gz=False)

    manifest_data = [
        {"file_name": "segment_000000.jsonl", "sha256": sha0, "byte_size": seg0.stat().st_size},
        {"file_name": "segment_000001.jsonl", "sha256": sha1, "byte_size": seg1.stat().st_size},
    ]
    manifest_file = run_dir / "MANIFEST.json"
    manifest_file.write_text(json.dumps(manifest_data), encoding="utf-8")

    # 1. Report BEFORE compression
    report_before = inspect_capture_integrity(
        raw_dir=tmp_path / "raw_capture",
        output_file=tmp_path / "report_before.json",
    )
    assert report_before["status"] == "VERIFIED_OFFLINE"
    assert report_before["eth_getlogs_records_count"] == 97
    assert report_before["gaps_count"] == 1
    assert report_before["gaps"] == [{"gap_index": 1, "start_block": 151, "end_block": 154, "span_blocks": 4}]
    assert report_before["segment_errors_count"] == 0

    # 2. Compress segment_000000.jsonl in place to .jsonl.gz and delete .jsonl
    seg0_gz = run_dir / "segment_000000.jsonl.gz"
    with open(seg0, "rb") as f_in, gzip.open(seg0_gz, "wb") as f_out:
        shutil.copyfileobj(f_in, f_out)
    seg0.unlink()

    # MANIFEST is strictly unchanged! It still references segment_000000.jsonl with sha0.
    # 3. Report AFTER compression
    report_after = inspect_capture_integrity(
        raw_dir=tmp_path / "raw_capture",
        output_file=tmp_path / "report_after.json",
    )
    assert report_after["status"] == "VERIFIED_OFFLINE"
    assert report_after["eth_getlogs_records_count"] == report_before["eth_getlogs_records_count"]
    assert report_after["gaps_count"] == report_before["gaps_count"]
    assert report_after["gaps"] == report_before["gaps"]
    assert report_after["segment_errors_count"] == report_before["segment_errors_count"]
    assert report_after["earliest_block"] == report_before["earliest_block"]
    assert report_after["latest_durable_block"] == report_before["latest_durable_block"]
    assert report_after["total_covered_blocks"] == report_before["total_covered_blocks"]
    assert report_after["coverage_rate"] == report_before["coverage_rate"]


def test_duplicate_forms_counted_once(tmp_path: Path):
    """
    If both X.jsonl and X.jsonl.gz exist, count once (prefer .jsonl) and report DUPLICATE_SEGMENT_FORMS.
    """
    run_dir = tmp_path / "raw_capture" / "overnight-w0001"
    run_dir.mkdir(parents=True)

    seg0 = run_dir / "segment_000000.jsonl"
    seg0_gz = run_dir / "segment_000000.jsonl.gz"

    sha0 = _create_synthetic_segment(seg0, 100, 120, is_gz=False)
    # Gz has same or identical content
    with open(seg0, "rb") as f_in, gzip.open(seg0_gz, "wb") as f_out:
        shutil.copyfileobj(f_in, f_out)

    manifest_data = [
        {"file_name": "segment_000000.jsonl", "sha256": sha0, "byte_size": seg0.stat().st_size},
    ]
    (run_dir / "MANIFEST.json").write_text(json.dumps(manifest_data), encoding="utf-8")

    report = inspect_capture_integrity(
        raw_dir=tmp_path / "raw_capture",
        output_file=tmp_path / "report_dup.json",
    )
    assert report["duplicate_segment_forms"] == 1
    assert report["DUPLICATE_SEGMENT_FORMS"] == 1
    # eth_getlogs_records_count should be 21 (100 to 120), NOT doubled (42)
    assert report["eth_getlogs_records_count"] == 21


def test_corrupt_gz_reported_as_error(tmp_path: Path):
    """
    A corrupt .gz segment must surface as a segment error (not silently skipped, not treated as a gap without reason).
    """
    run_dir = tmp_path / "raw_capture" / "overnight-w0001"
    run_dir.mkdir(parents=True)

    seg0_gz = run_dir / "segment_000000.jsonl.gz"
    seg0_gz.write_bytes(b"\x1f\x8b\x08\x00this-is-corrupted-data")

    manifest_data = [
        {"file_name": "segment_000000.jsonl", "sha256": "0x1234567890abcdef", "byte_size": 100},
    ]
    (run_dir / "MANIFEST.json").write_text(json.dumps(manifest_data), encoding="utf-8")

    report = inspect_capture_integrity(
        raw_dir=tmp_path / "raw_capture",
        output_file=tmp_path / "report_corrupt.json",
    )
    assert report["segment_errors_count"] > 0
    assert report["status"] == "SEGMENT_CORRUPTION_ERROR"


def test_cursor_key_normalization_stock_arb(tmp_path: Path):
    """
    Cursor keys in stock_arb_hourly must treat a.jsonl and a.jsonl.gz as the SAME segment.
    Compression from .jsonl to .jsonl.gz must not trigger re-processing.
    """
    raw_dir = tmp_path / "raw_capture"
    run_dir = raw_dir / "overnight-w0001"
    run_dir.mkdir(parents=True)

    seg0 = run_dir / "segment_000000.jsonl"
    _create_synthetic_segment(seg0, 100, 110, is_gz=False)
    seg1 = run_dir / "segment_000001.jsonl"
    _create_synthetic_segment(seg1, 111, 120, is_gz=False)

    (run_dir / "MANIFEST.json").write_text(
        json.dumps([
            {"file_name": "segment_000000.jsonl", "sealed": True},
            {"file_name": "segment_000001.jsonl", "sealed": True},
        ]),
        encoding="utf-8",
    )

    # 1. State cursor has already processed segment_000000.jsonl
    cursor_file = tmp_path / "cursor.json"
    cursor_data = {
        "processed_segments": {
            "overnight-w0001/segment_000000.jsonl": {"sha256": "0xabc", "size": 123},
        }
    }
    cursor_file.write_text(json.dumps(cursor_data), encoding="utf-8")
    loaded_cursor = stock_arb_load_cursor(cursor_file)

    # Newly sealed segments discovery
    new_segs = stock_arb_find_segments(raw_dir, loaded_cursor)
    assert len(new_segs) == 1
    assert new_segs[0][2] == "overnight-w0001/segment_000001.jsonl"

    # 2. Compress segment_000000.jsonl -> segment_000000.jsonl.gz
    seg0_gz = run_dir / "segment_000000.jsonl.gz"
    with open(seg0, "rb") as f_in, gzip.open(seg0_gz, "wb") as f_out:
        shutil.copyfileobj(f_in, f_out)
    seg0.unlink()

    # Discover again: segment_000000.jsonl.gz must NOT be treated as new!
    new_segs_after = stock_arb_find_segments(raw_dir, loaded_cursor)
    assert len(new_segs_after) == 1
    assert new_segs_after[0][2] == "overnight-w0001/segment_000001.jsonl"


def test_cursor_key_normalization_rh_radar(tmp_path: Path):
    """
    Cursor keys in rh_radar_hourly must normalize keys by stripping .gz.
    """
    raw_dir = tmp_path / "raw_capture"
    run_dir = raw_dir / "overnight-w0001"
    run_dir.mkdir(parents=True)

    seg0 = run_dir / "segment_000000.jsonl"
    _create_synthetic_segment(seg0, 100, 110, is_gz=False)
    seg1 = run_dir / "segment_000001.jsonl"
    _create_synthetic_segment(seg1, 111, 120, is_gz=False)

    (run_dir / "MANIFEST.json").write_text(
        json.dumps([
            {"file_name": "segment_000000.jsonl", "sealed": True},
            {"file_name": "segment_000001.jsonl", "sealed": True},
        ]),
        encoding="utf-8",
    )

    # Cursor has segment_000000.jsonl
    cursor_file = tmp_path / "rh_cursor.json"
    cursor_data = {
        "processed_segments": {
            "overnight-w0001/segment_000000.jsonl": {"sha256": "0xabc", "size": 123},
        }
    }
    cursor_file.write_text(json.dumps(cursor_data), encoding="utf-8")
    loaded_cursor = rh_radar_load_cursor(cursor_file)

    # Compress segment_000000 to .gz
    seg0_gz = run_dir / "segment_000000.jsonl.gz"
    with open(seg0, "rb") as f_in, gzip.open(seg0_gz, "wb") as f_out:
        shutil.copyfileobj(f_in, f_out)
    seg0.unlink()

    new_segs = rh_radar_find_segments(raw_dir, loaded_cursor)
    # Only segment_000001 should be returned, segment_000000 was already processed
    assert len(new_segs) == 1
    assert new_segs[0][0] == "overnight-w0001/segment_000001.jsonl"


def test_compress_tool_protection_rules_and_safety(tmp_path: Path):
    """
    Compress tool:
    - Refuses to run if target path is not the configured raw_capture root.
    - Skips highest-numbered overnight-w* and gapfill-* runs.
    - Skips runs younger than min_age_hours.
    - Dry-run makes zero file modifications.
    - Verification failure preserves the original file.
    """
    raw_root = tmp_path / "raw_capture"
    raw_root.mkdir()

    # 1. Target path safety check
    other_dir = tmp_path / "other_dir"
    other_dir.mkdir()
    with pytest.raises(ValueError, match="Refusing to run"):
        compress_raw_capture(raw_dir=other_dir, configured_root=raw_root)

    # 2. Setup run directories
    # Run 1: overnight-w0001 (old: 50h old) -> eligible
    r_w1 = raw_root / "overnight-w0001"
    r_w1.mkdir()
    seg_w1 = r_w1 / "segment_000000.jsonl"
    sha_w1 = _create_synthetic_segment(seg_w1, 100, 110)
    (r_w1 / "MANIFEST.json").write_text(json.dumps([{"file_name": "segment_000000.jsonl", "sha256": sha_w1}]))

    # Run 2: overnight-w0002 (old: 50h old) -> highest overnight-w* -> protected!
    r_w2 = raw_root / "overnight-w0002"
    r_w2.mkdir()
    seg_w2 = r_w2 / "segment_000000.jsonl"
    _create_synthetic_segment(seg_w2, 200, 210)

    # Run 3: gapfill-0001 (old: 50h old) -> eligible
    r_gf1 = raw_root / "gapfill-0001"
    r_gf1.mkdir()
    seg_gf1 = r_gf1 / "segment_000000.jsonl"
    sha_gf1 = _create_synthetic_segment(seg_gf1, 300, 310)
    (r_gf1 / "MANIFEST.json").write_text(json.dumps([{"file_name": "segment_000000.jsonl", "sha256": sha_gf1}]))

    # Run 4: gapfill-0002 (old: 50h old) -> highest gapfill-* -> protected!
    r_gf2 = raw_root / "gapfill-0002"
    r_gf2.mkdir()
    seg_gf2 = r_gf2 / "segment_000000.jsonl"
    _create_synthetic_segment(seg_gf2, 400, 410)

    # Run 5: overnight-w0000 (young: 10h old) -> young run -> skipped!
    r_w0 = raw_root / "overnight-w0000"
    r_w0.mkdir()
    seg_w0 = r_w0 / "segment_000000.jsonl"
    _create_synthetic_segment(seg_w0, 50, 60)

    # Set directory mtimes:
    now = time.time()
    t_50h = now - 50 * 3600
    t_10h = now - 10 * 3600
    os.utime(r_w1, (t_50h, t_50h))
    os.utime(r_w2, (t_50h, t_50h))
    os.utime(r_gf1, (t_50h, t_50h))
    os.utime(r_gf2, (t_50h, t_50h))
    os.utime(r_w0, (t_10h, t_10h))

    # 3. Test find_protected_newest_runs
    protected = find_protected_newest_runs([r_w1, r_w2, r_gf1, r_gf2, r_w0])
    assert "overnight-w0002" in protected
    assert "gapfill-0002" in protected

    # 4. Dry run test: zero files modified or created
    dry_summary = compress_raw_capture(
        raw_dir=raw_root,
        configured_root=raw_root,
        min_age_hours=48.0,
        dry_run=True,
        now_ts=now,
    )
    assert dry_summary["dry_run"] is True
    assert "overnight-w0002" in dry_summary["skipped_protected_runs"]
    assert "gapfill-0002" in dry_summary["skipped_protected_runs"]
    assert "overnight-w0000" in dry_summary["skipped_young_runs"]
    assert dry_summary["compressed_count"] == 2  # overnight-w0001 and gapfill-0001 would compress
    assert seg_w1.exists()
    assert not (r_w1 / "segment_000000.jsonl.gz").exists()

    # 5. Verification failure keeps original file test
    def failing_verifier(gz_path: Path, expected_sha: str):
        return False, "synthetic forced verification failure"

    fail_summary = compress_raw_capture(
        raw_dir=raw_root,
        configured_root=raw_root,
        min_age_hours=48.0,
        dry_run=False,
        now_ts=now,
        verifier_fn=failing_verifier,
    )
    assert fail_summary["status"] == "PARTIAL_FAILURE"
    assert fail_summary["verification_failures_count"] == 2
    # Original .jsonl files MUST be kept untouched!
    assert seg_w1.exists()
    assert seg_gf1.exists()
    # Bad .gz must be deleted
    assert not (r_w1 / "segment_000000.jsonl.gz").exists()

    # 6. Real run test (with valid verifier):
    real_summary = compress_raw_capture(
        raw_dir=raw_root,
        configured_root=raw_root,
        min_age_hours=48.0,
        dry_run=False,
        now_ts=now,
    )
    assert real_summary["status"] == "PASS"
    assert real_summary["compressed_count"] == 2
    assert real_summary["verification_failures_count"] == 0

    # Protected runs remained untouched
    assert seg_w2.exists()
    assert not (r_w2 / "segment_000000.jsonl.gz").exists()
    assert seg_gf2.exists()
    assert not (r_gf2 / "segment_000000.jsonl.gz").exists()
    # Young run remained untouched
    assert seg_w0.exists()
    assert not (r_w0 / "segment_000000.jsonl.gz").exists()

    # Eligible runs: original removed, .gz created, decompressed matches sha256
    assert not seg_w1.exists()
    gz_w1 = r_w1 / "segment_000000.jsonl.gz"
    assert gz_w1.exists()
    assert compute_uncompressed_sha256(gz_w1) == sha_w1

    assert not seg_gf1.exists()
    gz_gf1 = r_gf1 / "segment_000000.jsonl.gz"
    assert gz_gf1.exists()
    assert compute_uncompressed_sha256(gz_gf1) == sha_gf1

    # MANIFEST.json must not have been modified
    manifest_content = (r_w1 / "MANIFEST.json").read_text(encoding="utf-8")
    assert "segment_000000.jsonl" in manifest_content
