"""Offline fixture tests for tools/chain_census/p3_bypass_summary.py.

Verifies:
1. P4_WINDOW presence halts execution before any expensive operation.
2. PRE_SIGNAL exclusion (both status == PRE_SIGNAL and head < block / trigger_block).
3. v2_fee_assumed rows are strictly isolated into assumed groups, never mixed with verified.
4. Boundary selection: exact block closed-interval match, no double counts across segments.
   Fallback to head for triangular quoter when trigger_block missing is explicitly counted.
5. Simulated missing shards => stock_flow unavailable with clear reason.
6. Zero denominator and small n (< 5) self-degrades to DEGENERATE, never passed.
7. End-to-end synthetic run: reads snapshots, groups once, writes JSONs strictly inside out-dir.
Zero network / RPC / deletion operations.
"""

from __future__ import annotations

import gzip
import json
import os
from pathlib import Path
from typing import Any, Dict, List
import pytest

from tools.chain_census.p3_bypass_summary import (
    P4WindowActiveError,
    SegmentMetadata,
    SegmentRowsAccumulator,
    analyze_segment,
    build_dynamic_conclusion,
    check_p4_window,
    discover_snapshots,
    is_assumed_record,
    is_tri_record,
    load_segment_metadata,
    main,
    stream_snapshots_to_segments,
)


def test_p4_window_guard(tmp_path: Path):
    """Refuse execution immediately when P4_WINDOW exists."""
    work_root = tmp_path / "census_work"
    work_root.mkdir()
    check_p4_window(work_root)  # Should not raise

    p4_flag = work_root / "P4_WINDOW"
    p4_flag.touch()

    with pytest.raises(P4WindowActiveError, match="P4_WINDOW 标志文件存在"):
        check_p4_window(work_root)

    # Calling main with P4_WINDOW active should raise P4WindowActiveError
    out_dir = tmp_path / "out"
    with pytest.raises(P4WindowActiveError):
        main(["--work-root", str(work_root), "--out-dir", str(out_dir)])


def test_pre_signal_exclusion_and_corrupt_fields(tmp_path: Path):
    """PRE_SIGNAL rows and head < trigger/block are excluded; corrupt fields rejected."""
    work_root = tmp_path / "work"
    work_root.mkdir()

    snap_file = work_root / "oq_p3a.snapshot.jsonl.gz"
    rows: List[Dict[str, Any]] = [
        # 1. Normal valid onchain quoter row
        {
            "block": 1050,
            "head": 1051,
            "category": "VOLATILITY",
            "pool_cheap": "0xpool1",
            "pool_expensive": "0xpool2",
            "status": "QUOTED",
            "gross_usd": 12.5,
            "net_usd": 8.5,
        },
        # 2. Excluded: status == PRE_SIGNAL
        {
            "block": 1050,
            "head": 1051,
            "category": "VOLATILITY",
            "pool_cheap": "0xpool1",
            "pool_expensive": "0xpool2",
            "status": "PRE_SIGNAL",
            "gross_usd": 10.0,
        },
        # 3. Excluded: head < block (head lag / unconfirmed)
        {
            "block": 1050,
            "head": 1049,
            "category": "VOLATILITY",
            "pool_cheap": "0xpool1",
            "pool_expensive": "0xpool2",
            "status": "QUOTED",
            "gross_usd": 15.0,
        },
        # 4. Excluded: corrupt / missing block
        {
            "block": None,
            "head": 1050,
            "category": "VOLATILITY",
            "pool_cheap": "0xpool1",
            "pool_expensive": "0xpool2",
            "status": "QUOTED",
        },
        # 5. Tri row excluded: head < trigger_block
        {
            "trigger_block": 1060,
            "head": 1058,
            "pools": ["0xp1", "0xp2", "0xp3"],
            "tokens": ["0xt1", "0xt2", "0xt3"],
            "status": "QUOTED",
        },
        # 6. Tri row valid
        {
            "trigger_block": 1060,
            "head": 1061,
            "pools": ["0xp1", "0xp2", "0xp3"],
            "tokens": ["0xt1", "0xt2", "0xt3"],
            "status": "QUOTED",
            "net_usd": 5.0,
        },
    ]

    with gzip.open(snap_file, "wt", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
        f.write("{invalid_json_line\n")  # corrupt line

    segment_meta = {
        1: SegmentMetadata(
            segment_id=1,
            available=True,
            from_block=1000,
            to_block=2000,
        )
    }

    acc, source_stats, per_source_seg, global_excl = stream_snapshots_to_segments(
        [snap_file], segment_meta, work_root
    )

    # Valid accepted rows: row 1 (oq) and row 6 (tri)
    assert len(acc[1].oq_verified) == 1
    assert acc[1].oq_verified[0]["block"] == 1050
    assert len(acc[1].tri_verified) == 1
    assert acc[1].tri_verified[0]["trigger_block"] == 1060

    # Exclusions count checks
    assert global_excl["pre_signal_status"] == 1
    assert global_excl["head_lag_pre_signal"] == 2  # row 3 and row 5
    assert global_excl["missing_or_corrupt_fields"] == 2  # row 4 and syntax error line


def test_assumed_isolated():
    """Rows with v2_fee_assumed or v2_fee_assumed_legs must be strictly isolated."""
    row_v_bool = {"v2_fee_assumed": False}
    row_v_none = {}
    row_a_bool = {"v2_fee_assumed": True}
    row_a_list = {"v2_fee_assumed": [False, True, False]}
    row_a_legs = {"v2_fee_assumed_legs": [True, False]}

    assert not is_assumed_record(row_v_bool)
    assert not is_assumed_record(row_v_none)
    assert is_assumed_record(row_a_bool)
    assert is_assumed_record(row_a_list)
    assert is_assumed_record(row_a_legs)


def test_boundary_no_double_count_and_fallback(tmp_path: Path):
    """Closed interval [from_block, to_block] avoids double counting. Fallback to head is tracked."""
    work_root = tmp_path / "work"
    work_root.mkdir()

    snap_file = work_root / "tri_p3a.snapshot.jsonl.gz"
    rows: List[Dict[str, Any]] = [
        # In Seg 1 exact lower bound: 1000
        {"trigger_block": 1000, "head": 1000, "pools": ["0x1", "0x2", "0x3"], "status": "QUOTED"},
        # In Seg 1 exact upper bound: 2000
        {"trigger_block": 2000, "head": 2005, "pools": ["0x1", "0x2", "0x3"], "status": "QUOTED"},
        # In Seg 2 exact lower bound: 2001
        {"trigger_block": 2001, "head": 2005, "pools": ["0x1", "0x2", "0x3"], "status": "QUOTED"},
        # In Seg 2 exact upper bound: 3000
        {"trigger_block": 3000, "head": 3000, "pools": ["0x1", "0x2", "0x3"], "status": "QUOTED"},
        # Out of segments range: 999
        {"trigger_block": 999, "head": 1000, "pools": ["0x1", "0x2", "0x3"], "status": "QUOTED"},
        # Out of segments range: 3001
        {"trigger_block": 3001, "head": 3005, "pools": ["0x1", "0x2", "0x3"], "status": "QUOTED"},
        # Fallback head test: trigger_block missing, fallback to head 1500 (in Seg 1)
        {"head": 1500, "pools": ["0x1", "0x2", "0x3"], "status": "QUOTED"},
    ]

    with gzip.open(snap_file, "wt", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")

    segment_meta = {
        1: SegmentMetadata(segment_id=1, available=True, from_block=1000, to_block=2000),
        2: SegmentMetadata(segment_id=2, available=True, from_block=2001, to_block=3000),
    }

    acc, _, _, global_excl = stream_snapshots_to_segments([snap_file], segment_meta, work_root)

    # Seg 1: 1000, 2000, and fallback 1500 => 3 rows
    assert len(acc[1].tri_verified) == 3
    assert acc[1].fallback_head_count == 1

    # Seg 2: 2001, 3000 => 2 rows
    assert len(acc[2].tri_verified) == 2
    assert acc[2].fallback_head_count == 0

    # Out of range: 999, 3001 => 2 rows
    assert global_excl["out_of_segments_range"] == 2


def test_simulated_missing_shards_unavailable(tmp_path: Path):
    """When shards are missing, stock_flow must report available: False."""
    work_root = tmp_path / "work"
    work_root.mkdir()

    meta_no_shards = SegmentMetadata(
        segment_id=1,
        available=True,
        from_block=100,
        to_block=200,
        shards_dir=None,
    )
    acc = SegmentRowsAccumulator(
        oq_verified=[{
            "block": 150, "head": 150, "status": "QUOTED", "pool_cheap": "0xa", "pool_expensive": "0xb",
            "category": "VOLATILITY", "gross_usd": 10.0, "net_usd": 5.0
        }],
        oq_assumed=[],
        tri_verified=[{
            "trigger_block": 160, "head": 160, "status": "QUOTED", "pools": ["0xa", "0xb", "0xc"],
            "net_usd": 2.0
        }],
        tri_assumed=[],
    )

    res = analyze_segment(1, meta_no_shards, acc, static_min_blocks=600, work_root=work_root)
    assert res["available"] is True
    assert res["shards_present"] is False
    assert res["onchain_quotes_verified"]["stock_flow"]["available"] is False
    assert "NO_SHARDS" in res["onchain_quotes_verified"]["stock_flow"]["reason"]
    assert res["tri_quotes_verified"]["stock_flow"]["available"] is False
    assert "NO_SHARDS" in res["tri_quotes_verified"]["stock_flow"]["reason"]


def test_degenerate_detection_and_no_zero_denominator_pass():
    """A denominator of zero never means passed; n < 5 marks DEGENERATE."""
    # Degenerate case: quoted = 0
    empty_oq = {"non_control_total": {"quoted": 0, "positive_gross": 0, "clusters": {"value_sum_usd": 0.0}}}
    empty_tri = {"quoted": 0, "positive_net": 0}
    verdict_zero = build_dynamic_conclusion(1, empty_oq, empty_oq, empty_tri, empty_tri)
    assert verdict_zero["is_degenerate"] is True
    assert verdict_zero["verdict_code"] == "DEGENERATE"
    assert "分母为 0" in verdict_zero["conclusion_text"]
    assert not verdict_zero["agreement_evaluation"]["passed"]

    # Small n case: n = 2 < 5
    small_oq = {
        "non_control_total": {"quoted": 2, "positive_gross": 1, "clusters": {"value_sum_usd": 5.0}},
        "control_consistency": {"n_compared": 1, "sign_agreement": 1.0, "threshold": 0.95}
    }
    small_tri = {"quoted": 0, "positive_net": 0}
    verdict_small = build_dynamic_conclusion(2, small_oq, empty_oq, small_tri, empty_tri)
    assert verdict_small["is_degenerate"] is True
    assert verdict_small["verdict_code"] == "DEGENERATE"
    assert "样本过小" in verdict_small["conclusion_text"]

    # Normal case: n = 10, positive observed, numbers and differences explicit
    norm_oq = {
        "non_control_total": {"quoted": 10, "positive_gross": 4, "clusters": {"value_sum_usd": 25.5}},
        "control_consistency": {"n_compared": 10, "sign_agreement": 0.90, "threshold": 0.95}
    }
    norm_tri = {"quoted": 8, "positive_net": 2}
    verdict_norm = build_dynamic_conclusion(3, norm_oq, empty_oq, norm_tri, empty_tri)
    assert verdict_norm["is_degenerate"] is False
    assert verdict_norm["verdict_code"] == "POSITIVE_OBSERVED"
    assert "数值=0.9000，阈值=0.9500，差值=-0.0500" in verdict_norm["conclusion_text"]
    assert verdict_norm["agreement_evaluation"]["passed"] is False


def test_end_to_end_offline_summary_run(tmp_path: Path):
    """Run complete pipeline with mock directories, verifying output JSON files."""
    data_root = tmp_path / "data"
    work_root = tmp_path / "census_work"
    out_dir = tmp_path / "out_bypass"
    work_root.mkdir()
    data_root.mkdir()

    # Create segment 1 fixture with census_report.json
    seg1_dir = data_root / "census_p3as1" / "report_final"
    seg1_dir.mkdir(parents=True)
    (seg1_dir / "census_report.json").write_text(
        json.dumps({"from_block": 100, "to_block": 200, "blocks": 101}),
        encoding="utf-8"
    )

    # Create snapshot gzips
    snap_dir = work_root / "snapshots"
    snap_dir.mkdir()
    oq_snap = snap_dir / "oq_p3a.snapshot.jsonl.gz"
    tri_snap = snap_dir / "tri_p3a.snapshot.jsonl.gz"

    oq_rows = [
        {"block": 120, "head": 120, "category": "VOLATILITY", "pool_cheap": "0x1", "pool_expensive": "0x2", "status": "QUOTED", "gross_usd": 10.0, "net_usd": 5.0, "still_positive_next_block": True},
        {"block": 130, "head": 130, "category": "CONTROL", "pool_cheap": "0x1", "pool_expensive": "0x2", "status": "QUOTED", "engine_compare": {"engine_gross_raw": 100, "quoter_gross_raw": 100}},
        {"block": 140, "head": 140, "category": "VOLATILITY", "pool_cheap": "0x1", "pool_expensive": "0x2", "status": "QUOTED", "gross_usd": 20.0, "net_usd": 15.0, "v2_fee_assumed": True},
    ]
    with gzip.open(oq_snap, "wt", encoding="utf-8") as f:
        for r in oq_rows:
            f.write(json.dumps(r) + "\n")

    tri_rows = [
        {"trigger_block": 125, "head": 125, "pools": ["0x1", "0x2", "0x3"], "tokens": ["0xa", "0xb", "0xc"], "status": "QUOTED", "net_usd": 8.0, "still_positive_next_block": False},
        {"trigger_block": 135, "head": 135, "pools": ["0x1", "0x2", "0x3"], "tokens": ["0xa", "0xb", "0xc"], "status": "HOOK_REVERT", "revert": {"inner": {"status": "HOOK_REVERT", "hook_address": "0xh1"}}},
        {"trigger_block": 145, "head": 145, "pools": ["0x1", "0x2", "0x3"], "tokens": ["0xa", "0xb", "0xc"], "status": "QUOTED", "net_usd": 12.0, "v2_fee_assumed_legs": [True]},
    ]
    with gzip.open(tri_snap, "wt", encoding="utf-8") as f:
        for r in tri_rows:
            f.write(json.dumps(r) + "\n")

    rc = main([
        "--segments", "1",
        "--data-root", str(data_root),
        "--work-root", str(work_root),
        "--snapshots-dir", str(snap_dir),
        "--out-dir", str(out_dir),
    ])
    assert rc == 0

    seg1_file = out_dir / "segment_1_bypass_summary.json"
    combined_file = out_dir / "p3_bypass_combined_summary.json"
    assert seg1_file.exists()
    assert combined_file.exists()

    seg1_data = json.loads(seg1_file.read_text(encoding="utf-8"))
    assert seg1_data["segment_id"] == 1
    assert seg1_data["available"] is True
    assert seg1_data["counts"]["oq_verified_rows"] == 2  # VOLATILITY + CONTROL
    assert seg1_data["counts"]["oq_assumed_rows"] == 2   # assumed VOLATILITY + CONTROL retained
    assert seg1_data["counts"]["tri_verified_rows"] == 2 # 1 QUOTED + 1 HOOK_REVERT
    assert seg1_data["counts"]["tri_assumed_rows"] == 1  # 1 assumed QUOTED

    combined_data = json.loads(combined_file.read_text(encoding="utf-8"))
    assert combined_data["schema_version"] == "p3_bypass_summary_v1.0"
    assert oq_snap.name in combined_data["sources"]
    assert tri_snap.name in combined_data["sources"]
    assert combined_data["sources"][oq_snap.name]["sha256"]
    assert combined_data["per_source_per_segment_counts"][oq_snap.name]["1"] == 3
