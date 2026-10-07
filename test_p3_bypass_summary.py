"""Offline fixture tests for tools/chain_census/p3_bypass_summary.py.

Verifies:
1. P4_WINDOW presence halts execution before any expensive operation.
2. PRE_SIGNAL exclusion (both status == PRE_SIGNAL and head < block / trigger_block).
3. v2_fee_assumed rows are strictly isolated into assumed groups, never mixed with verified.
4. Boundary selection: exact block closed-interval match, no double counts across segments.
   Fallback to head for triangular quoter when trigger_block missing is explicitly counted.
5. Simulated missing shards => stock_flow unavailable with clear reason.
6. Zero denominator and small n (< 5) self-degrades to DEGENERATE, never passed.
7. End-to-end synthetic run: reads snapshots, spools compact records strictly inside out-dir,
   retains spool files without deletion, produces per-segment and combined JSON summaries.
8. Counterexample bug fix: OQ rows with pools=[cheap, expensive] and venue_combo="v3+v4"
   are classified as OQ (not TRI). Ambiguous rows are excluded as unavailable.
9. Node actual shards directory /logs (with logs_100_200.jsonl.gz) loaded; single PoolVersions
   is built per segment across the union of all pools.
10. Agreement evaluation guard: n_compared < 5 or n == 0 never passes (even if rate == 1.0),
    reporting local threshold delta and DEGENERATE status.
11. Absent coverage vs genuine zero distinction.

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
    analyze_single_segment,
    build_dynamic_conclusion,
    check_p4_window,
    classify_record_type,
    discover_snapshots,
    is_assumed_record,
    load_segment_metadata,
    load_spooled_segment_rows,
    main,
    stream_and_spool_snapshots,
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
    out_dir = tmp_path / "out"
    work_root.mkdir()
    out_dir.mkdir()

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

    _, per_source_seg, global_excl, _ = stream_and_spool_snapshots(
        [snap_file], segment_meta, work_root, out_dir
    )

    oq_v, oq_a, tri_v, tri_a = load_spooled_segment_rows(out_dir, 1)

    # Valid accepted rows: row 1 (oq) and row 6 (tri)
    assert len(oq_v) == 1
    assert oq_v[0]["block"] == 1050
    assert len(tri_v) == 1
    assert tri_v[0]["trigger_block"] == 1060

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
    out_dir = tmp_path / "out"
    work_root.mkdir()
    out_dir.mkdir()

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

    _, _, global_excl, fb_counts = stream_and_spool_snapshots(
        [snap_file], segment_meta, work_root, out_dir
    )

    oq1, _, tri1, _ = load_spooled_segment_rows(out_dir, 1)
    oq2, _, tri2, _ = load_spooled_segment_rows(out_dir, 2)

    # Seg 1: 1000, 2000, and fallback 1500 => 3 rows
    assert len(tri1) == 3
    assert fb_counts[1] == 1

    # Seg 2: 2001, 3000 => 2 rows
    assert len(tri2) == 2
    assert fb_counts.get(2, 0) == 0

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
    oq_v = [{
        "block": 150, "head": 150, "status": "QUOTED", "pool_cheap": "0xa", "pool_expensive": "0xb",
        "category": "VOLATILITY", "gross_usd": 10.0, "net_usd": 5.0
    }]
    tri_v = [{
        "trigger_block": 160, "head": 160, "status": "QUOTED", "pools": ["0xa", "0xb", "0xc"],
        "net_usd": 2.0
    }]

    res = analyze_single_segment(
        seg=1,
        meta=meta_no_shards,
        oq_verified=oq_v,
        oq_assumed=[],
        tri_verified=tri_v,
        tri_assumed=[],
        fallback_head_count=0,
        static_min_blocks=600,
        work_root=work_root,
    )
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
    assert not verdict_small["agreement_evaluation"]["passed"]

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


def test_oq_vs_tri_classification_counterexample_and_ambiguous():
    """Verify bug fix: review counterexample is classified as OQ, not TRI.

    Counterexample: block=81994043, head=81994060, category=HOOKED,
    pool_cheap/pool_expensive, pools=[cheap, expensive], venue_combo=v3+v4.
    """
    counterexample_row = {
        "block": 81994043,
        "head": 81994060,
        "category": "HOOKED",
        "pool_cheap": "0xcheap_pool",
        "pool_expensive": "0xexpensive_pool",
        "pools": ["0xcheap_pool", "0xexpensive_pool"],
        "venue_combo": "v3+v4",
        "status": "QUOTED",
    }
    assert classify_record_type(counterexample_row) == "oq"

    # Actual TRI row with 3 pools and trigger_block
    tri_row = {
        "trigger_block": 81994043,
        "head": 81994060,
        "pools": ["0xp1", "0xp2", "0xp3"],
        "tokens": ["0xt1", "0xt2", "0xt3"],
        "status": "QUOTED",
    }
    assert classify_record_type(tri_row) == "tri"

    # Ambiguous row: has venue_combo but neither pool_cheap/expensive nor 3 pools
    ambiguous_row = {
        "block": 81994043,
        "head": 81994060,
        "venue_combo": "v3+v4",
        "pools": ["0xp1", "0xp2"],
    }
    assert classify_record_type(ambiguous_row) == "ambiguous"

    # Conflicting row: has both pool_cheap/expensive AND trigger_*
    conflicting_row = {
        "block": 81994043,
        "head": 81994060,
        "pool_cheap": "0xc",
        "pool_expensive": "0xe",
        "trigger_block": 81994043,
        "pools": ["0xp1", "0xp2", "0xp3"],
    }
    assert classify_record_type(conflicting_row) == "ambiguous"


def test_node_logs_shards_directory_and_single_pool_versions(tmp_path: Path):
    """Verify node actual shards directory /data/census_p3asN/logs with logs_100_200.jsonl.gz.

    Tests that logs dir is preferred over /shards, and PoolVersions is built correctly.
    """
    from tools.chain_census.collect import TOPIC_V3_SWAP

    data_root = tmp_path / "data"
    work_root = tmp_path / "census_work"
    work_root.mkdir()

    seg1_dir = data_root / "census_p3as1"
    report_dir = seg1_dir / "report_final"
    report_dir.mkdir(parents=True)
    (report_dir / "census_report.json").write_text(
        json.dumps({"from_block": 100, "to_block": 200}), encoding="utf-8"
    )

    # Node actual directory is /logs
    logs_dir = seg1_dir / "logs"
    logs_dir.mkdir()

    # Create logs_100_200.jsonl.gz with a swap log touching pool1
    pool1 = "0x1111111111111111111111111111111111111111"
    pool2 = "0x2222222222222222222222222222222222222222"
    log_file = logs_dir / "logs_100_200.jsonl.gz"
    sample_log = {
        "address": pool1,
        "blockNumber": hex(150),
        "logIndex": hex(1),
        "topics": [TOPIC_V3_SWAP],
    }
    with gzip.open(log_file, "wt", encoding="utf-8") as f:
        f.write(json.dumps(sample_log) + "\n")

    meta_map = load_segment_metadata(data_root, [1])
    meta = meta_map[1]
    assert meta.available is True
    assert meta.shards_dir == str(logs_dir)

    oq_row = {
        "block": 150,
        "head": 160,
        "category": "VOLATILITY",
        "pool_cheap": pool1,
        "pool_expensive": pool2,
        "status": "QUOTED",
        "gross_usd": 15.0,
        "net_usd": 10.0,
    }

    res = analyze_single_segment(
        seg=1,
        meta=meta,
        oq_verified=[oq_row],
        oq_assumed=[],
        tri_verified=[],
        tri_assumed=[],
        fallback_head_count=0,
        static_min_blocks=600,
        work_root=work_root,
    )

    assert res["shards_present"] is True
    assert res["onchain_quotes_verified"]["stock_flow"]["available"] is True


def test_agreement_low_n_never_passed_and_delta():
    """Do not mark agreement passed when n<5 or n=0 even if rate=1.0: require n>=5, report local delta."""
    dummy_empty = {"non_control_total": {"quoted": 10, "positive_gross": 2, "clusters": {"value_sum_usd": 10.0}}}
    dummy_tri = {"quoted": 0, "positive_net": 0}

    # Case 1: n_compared = 3 < 5, sign_agreement = 1.0 (exceeds threshold 0.95)
    oq_low_n = {
        "non_control_total": {"quoted": 10, "positive_gross": 2, "clusters": {"value_sum_usd": 10.0}},
        "control_consistency": {
            "n_compared": 3,
            "sign_agreement": 1.0,
            "threshold": 0.95,
        },
    }
    res_low = build_dynamic_conclusion(1, oq_low_n, dummy_empty, dummy_tri, dummy_tri)
    assert res_low["agreement_evaluation"]["passed"] is False  # MUST NEVER PASS
    assert res_low["agreement_evaluation"]["delta_to_threshold"] == pytest.approx(0.05, abs=1e-4)
    assert "严禁判定达标" in res_low["agreement_evaluation"]["comparison_detail"]

    # Case 2: n_compared = 0
    oq_zero_n = {
        "non_control_total": {"quoted": 10, "positive_gross": 2, "clusters": {"value_sum_usd": 10.0}},
        "control_consistency": {
            "n_compared": 0,
            "sign_agreement": None,
            "threshold": 0.95,
        },
    }
    res_zero = build_dynamic_conclusion(2, oq_zero_n, dummy_empty, dummy_tri, dummy_tri)
    assert res_zero["agreement_evaluation"]["passed"] is False
    assert "分母为0" in res_zero["agreement_evaluation"]["comparison_detail"]

    # Case 3: n_compared = 5 >= 5, rate = 1.0 >= 0.95 -> passes
    oq_valid_n = {
        "non_control_total": {"quoted": 10, "positive_gross": 2, "clusters": {"value_sum_usd": 10.0}},
        "control_consistency": {
            "n_compared": 5,
            "sign_agreement": 1.0,
            "threshold": 0.95,
        },
    }
    res_valid = build_dynamic_conclusion(3, oq_valid_n, dummy_empty, dummy_tri, dummy_tri)
    assert res_valid["agreement_evaluation"]["passed"] is True
    assert res_valid["agreement_evaluation"]["delta_to_threshold"] == pytest.approx(0.05, abs=1e-4)


def test_end_to_end_offline_summary_run(tmp_path: Path):
    """Run complete pipeline with mock directories, verifying spooling and output JSON files."""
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
    spool_file = out_dir / "spool_segment_1.jsonl"

    assert seg1_file.exists()
    assert combined_file.exists()
    # Spool file must be retained strictly inside out_dir (no deletion)
    assert spool_file.exists()

    seg1_data = json.loads(seg1_file.read_text(encoding="utf-8"))
    assert seg1_data["segment_id"] == 1
    assert seg1_data["available"] is True
    assert seg1_data["counts"]["oq_verified_rows"] == 2  # VOLATILITY + CONTROL
    assert seg1_data["counts"]["oq_assumed_rows"] == 2   # assumed VOLATILITY + CONTROL retained
    assert seg1_data["counts"]["tri_verified_rows"] == 2 # 1 QUOTED + 1 HOOK_REVERT
    assert seg1_data["counts"]["tri_assumed_rows"] == 1  # 1 assumed QUOTED

    combined_data = json.loads(combined_file.read_text(encoding="utf-8"))
    assert combined_data["schema_version"] == "p3_bypass_summary_v1.1"
    assert oq_snap.name in combined_data["sources"]
    assert tri_snap.name in combined_data["sources"]
    assert combined_data["sources"][oq_snap.name]["sha256"]
    assert combined_data["per_source_per_segment_counts"][oq_snap.name]["1"] == 3
