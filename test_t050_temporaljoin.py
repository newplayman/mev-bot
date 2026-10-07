#!/usr/bin/env python3
"""
test_t050_temporaljoin.py: Comprehensive test suite for T050 temporal join & observation window audit.

Tests:
1. Disjoint window detection: non-overlapping block windows yield disjoint status and zero intersection.
2. Overlapping window detection: overlapping block windows yield matching count and temporal alignment.
3. Duplicate quoted rows & dedup: multiple quotes on the same block/pools/tokens counted and deduped.
4. Missing & invalid block handling: non-integer values rejected as invalid/unknown.
5. Strict bool checking: True/False rejected as invalid blocks despite Python int inheritance.
6. Misleading interval overlap but empty sets: intervals span overlapping numbers while discrete sets are empty.
7. Single-count cash conservation: exact 146 partition conservation across structural buckets.
8. Degenerate detection: sample sizes n < 5 flagged DEGENERATE and separated from valid sets.
9. Dynamic verdict inversion: verdict text inverts cleanly when underlying variables flip.
10. End-to-end execution on actual evidence files: verifies exact real numbers and artifact generation.

Note: No file deletion / cleanup per core rules (fixtures retained under mkdtemp).
"""

import copy
import json
import os
import sys
import tempfile
from pathlib import Path
import pytest

from tools.chain_census.t050_temporaljoin import (
    DEFAULT_DECISIONS_PATH,
    DEFAULT_OUT_DIR,
    DEFAULT_SPRAY_PATH,
    DEFAULT_T047_PATH,
    DEGENERATE_MIN_N,
    USDG_ADDRESS,
    WETH_ADDRESS,
    analyze_block_series,
    analyze_tri_decisions,
    assemble_dynamic_bucket_verdict,
    assemble_macro_verdict,
    compute_temporal_join_overlap,
    extract_cash_dataset,
    parse_strict_block_number,
    preregistered_future_observation_protocol,
    quantify_structural_buckets_temporal_alignment,
    run_t050_analysis,
)


def test_strict_bool_validation():
    """Booleans (True/False) must be strictly rejected as invalid blocks, not parsed as 1/0."""
    assert parse_strict_block_number(True) is None
    assert parse_strict_block_number(False) is None
    assert parse_strict_block_number(82648105) == 82648105
    assert parse_strict_block_number("82648105") is None
    assert parse_strict_block_number(82648105.0) is None
    assert parse_strict_block_number(None) is None

    series = analyze_block_series([82648105, True, False, 82648106, "invalid", None, 82648107])
    assert series["valid_count"] == 3
    assert series["invalid_count"] == 4
    assert series["bool_count"] == 2
    assert series["unique_count"] == 3
    assert series["min_block"] == 82648105
    assert series["max_block"] == 82648107


def test_disjoint_windows():
    """Two sets with zero block intersection must be flagged disjoint with correct head gap."""
    cash_blocks = analyze_block_series([100, 101, 102])
    tri_blocks = analyze_tri_decisions([
        {"block": 200, "block_ts": 1000.0, "cycle": {"pools": ["0x1"], "tokens": ["0xa"]}},
        {"block": 201, "block_ts": 1001.0, "cycle": {"pools": ["0x2"], "tokens": ["0xb"]}},
    ])

    overlap = compute_temporal_join_overlap(cash_blocks, tri_blocks)
    assert overlap["is_disjoint"] is True
    assert overlap["intersection_count"] == 0
    assert overlap["qb_plus_one_count"] == 0
    assert overlap["head_gap_blocks"] == 98  # 200 - 102 = 98
    assert overlap["intervals_have_numerical_overlap"] is False


def test_overlapping_windows():
    """Overlapping block sets must report exact intersection and alignment."""
    cash_blocks = analyze_block_series([100, 101, 102])
    tri_blocks = analyze_tri_decisions([
        {"block": 102, "block_ts": 1000.0, "cycle": {"pools": ["0x1"], "tokens": ["0xa"]}},
        {"block": 103, "block_ts": 1001.0, "cycle": {"pools": ["0x2"], "tokens": ["0xb"]}},
    ])

    overlap = compute_temporal_join_overlap(cash_blocks, tri_blocks)
    assert overlap["is_disjoint"] is False
    assert overlap["intersection_count"] == 1
    assert overlap["intersection_blocks"] == [102]
    assert overlap["qb_plus_one_count"] == 2  # 101+1=102 and 102+1=103 both in tri_set
    assert overlap["qb_plus_one_blocks"] == [101, 102]


def test_misleading_interval_overlap_but_empty_sets():
    """Intervals that span overlapping min/max numbers but have disjoint discrete sets."""
    # Cash at 100 and 200 (span [100, 200])
    cash_blocks = analyze_block_series([100, 200])
    # Tri at 150 (span [150, 150], which lies within [100, 200])
    tri_blocks = analyze_tri_decisions([
        {"block": 150, "block_ts": 1000.0, "cycle": {"pools": ["0x1"], "tokens": ["0xa"]}},
    ])

    overlap = compute_temporal_join_overlap(cash_blocks, tri_blocks)
    # The intervals numerically overlap:
    assert overlap["intervals_have_numerical_overlap"] is True
    # But the discrete block sets are disjoint:
    assert overlap["intersection_count"] == 0
    assert overlap["is_disjoint"] is True


def test_duplicate_quoted_rows_and_dedup():
    """Duplicate quotes for the same block and cycle are counted and deduplicated."""
    tri_rows = [
        {"block": 100, "block_ts": 1000.0, "cycle": {"pools": ["p1", "p2"], "tokens": ["t1", "t2"]}},
        {"block": 100, "block_ts": 1000.1, "cycle": {"pools": ["p1", "p2"], "tokens": ["t1", "t2"]}},  # dup
        {"block": 100, "block_ts": 1000.2, "cycle": {"pools": ["p1", "p3"], "tokens": ["t1", "t3"]}},  # distinct
        {"block": 101, "block_ts": 1001.0, "cycle": {"pools": ["p1", "p2"], "tokens": ["t1", "t2"]}},  # distinct block
    ]

    analysis = analyze_tri_decisions(tri_rows)
    assert analysis["raw_rows"] == 4
    assert analysis["duplicate_quoted_rows"] == 1
    assert analysis["unique_quote_rows"] == 3
    assert analysis["unique_blocks_count"] == 2


def test_single_count_currency_conservation():
    """Partition conservation: raw currency sums and counts must match exactly without cross-conversion."""
    cases = [
        {"tx": "tx1", "bucket": "exact"},
        {"tx": "tx2", "bucket": "exact"},
        {"tx": "tx3", "bucket": "rotation"},
    ]
    cash_by_tx = {
        "tx1": {"block": 100, "cycle_token": USDG_ADDRESS, "raw_cash": 1000},
        "tx2": {"block": 101, "cycle_token": USDG_ADDRESS, "raw_cash": 2000},
        "tx3": {"block": 102, "cycle_token": WETH_ADDRESS, "raw_cash": 50000},
    }
    tri_set = {100}  # tx1 observed, tx2 & tx3 absent

    res = quantify_structural_buckets_temporal_alignment(cases, cash_by_tx, tri_set)
    assert res["total_cases_accounted"] == 3
    assert res["total_raw_by_token"][USDG_ADDRESS] == 3000
    assert res["total_raw_by_token"][WETH_ADDRESS] == 50000

    exact_b = res["results_by_bucket"]["exact"]
    assert exact_b["sameblock_observed_count"] == 1
    assert exact_b["sameblock_absent_count"] == 1
    assert exact_b["actionable_historical_capture"] == 1

    rot_b = res["results_by_bucket"]["rotation"]
    assert rot_b["sameblock_observed_count"] == 0
    assert rot_b["sameblock_absent_count"] == 1
    assert rot_b["actionable_historical_capture"] == "UNKNOWN"


def test_degenerate_detection():
    """Sample sizes n < 5 must be tagged DEGENERATE, while n >= 5 are SAMPLE_VALID."""
    stats_small = {
        "n": 3,
        "is_degenerate": True,
        "sameblock_observed_count": 0,
        "sameblock_absent_count": 3,
        "observability_ratio": 0.0,
    }
    verd_small = assemble_dynamic_bucket_verdict("rotation", stats_small)
    assert "[DEGENERATE n<5]" in verd_small

    stats_large = {
        "n": 23,
        "is_degenerate": False,
        "sameblock_observed_count": 0,
        "sameblock_absent_count": 23,
        "observability_ratio": 0.0,
    }
    verd_large = assemble_dynamic_bucket_verdict("absent_poolset", stats_large)
    assert "[SAMPLE_VALID n>=5]" in verd_large


def test_dynamic_verdict_inversion():
    """Verdict sentences must dynamically invert when input flags and counts flip."""
    join_disjoint = {
        "is_disjoint": True,
        "intersection_count": 0,
        "qb_plus_one_count": 0,
        "head_gap_blocks": 500,
        "intervals_have_numerical_overlap": False,
    }
    cash_a = {"min_block": 100, "max_block": 200, "valid_count": 10}
    tri_a = {
        "min_block": 700,
        "max_block": 800,
        "raw_rows": 50,
        "unique_quote_rows": 48,
        "duplicate_quoted_rows": 2,
        "unique_blocks_count": 30,
    }
    b_summary = {"total_raw_by_token": {USDG_ADDRESS: 1000}}

    macro_disjoint = assemble_macro_verdict(join_disjoint, cash_a, tri_a, True, b_summary)
    assert macro_disjoint["overall_status"] == "DISJOINT_HISTORICAL_WINDOW_ALIGNMENT_REQUIRED"
    assert "时间窗口不相交" in macro_disjoint["temporal_alignment_verdict"]
    assert "UNKNOWN" in macro_disjoint["temporal_alignment_verdict"]

    # Invert to overlapping
    join_overlap = {
        "is_disjoint": False,
        "intersection_count": 15,
        "qb_plus_one_count": 8,
        "head_gap_blocks": -50,
        "intervals_have_numerical_overlap": True,
    }
    macro_overlap = assemble_macro_verdict(join_overlap, cash_a, tri_a, True, b_summary)
    assert macro_overlap["overall_status"] == "TEMPORALLY_ALIGNED"
    assert "时间窗口存在同块交集" in macro_overlap["temporal_alignment_verdict"]
    assert "满足时间前置对齐条件" in macro_overlap["temporal_alignment_verdict"]


def test_preregistered_future_observation_protocol():
    """Future observation protocol must specify 4-way matching and causal attestation fields."""
    proto = preregistered_future_observation_protocol()
    assert proto["mode"] == "READONLY_SHADOW_NO_FILLS"
    assert "raw_state" in proto["four_way_matched_prerequisites"]
    assert "quote_input" in proto["four_way_matched_prerequisites"]
    assert "profit_proof" in proto["four_way_matched_prerequisites"]
    assert "coherent_headers_receipts" in proto["four_way_matched_prerequisites"]
    assert "engine_ingest_monotonic_ns_strictly_less_than_block_commit" in proto["causal_trigger_attestation_fields"]
    assert proto["size_usd_hourly_status"] == "UNKNOWN_WITHOUT_COMPLETE_CASH_AND_GAS_ACCOUNTING"


def test_end_to_end_actual_evidence_execution():
    """End-to-end execution on actual artifacts: verify cash 146, tri 56354, disjointness, conservation."""
    # Retain temp dir per rules (no cleanup)
    tmp_out = Path(tempfile.mkdtemp(prefix="t050_test_"))

    report = run_t050_analysis(
        spray_path=DEFAULT_SPRAY_PATH,
        decisions_path=DEFAULT_DECISIONS_PATH,
        t047_path=DEFAULT_T047_PATH,
        out_dir=tmp_out,
    )

    # 1. Cash verification
    cash = report["cash_analysis"]
    assert cash["valid_count"] == 146
    assert cash["unique_count"] == 146
    assert cash["min_block"] == 82648105
    assert cash["max_block"] == 82732614
    assert cash["span_blocks"] == 84510
    assert cash["wall_clock_utc"] == "UNKNOWN"

    # 2. Tri verification
    tri = report["tri_analysis"]
    assert tri["raw_rows"] == 56354
    assert tri["duplicate_quoted_rows"] == 223
    assert tri["unique_quote_rows"] == 56131
    assert tri["unique_blocks_count"] == 4543
    assert tri["min_block"] == 82781129
    assert tri["max_block"] == 82798603
    assert tri["span_blocks"] == 17475
    assert tri["span_ts_seconds"] > 1790.0

    # 3. Disjoint verification
    join = report["join_overlap"]
    assert join["is_disjoint"] is True
    assert join["intersection_count"] == 0
    assert join["qb_plus_one_count"] == 0
    assert join["head_gap_blocks"] == 48515  # 82781129 - 82732614

    # 4. Denominators distinctness
    denoms = report["distinct_denominators"]
    assert denoms["actual_cash_denominator"] == 146
    assert denoms["tri_candidates_evaluated_denominator"] == 56354
    assert denoms["tri_unique_candidates_denominator"] == 56131
    assert denoms["tri_unique_blocks_denominator"] == 4543
    assert denoms["fill_denominator"] == 0

    # 5. Conservation
    cons = report["single_count_conservation"]
    assert cons["conservation_verified"] is True
    assert cons["total_cash_cases"] == 146
    assert cons["total_bucketed_cases"] == 146
    assert cons["total_raw_by_token"][USDG_ADDRESS] == 4014533
    assert cons["total_raw_by_token"][WETH_ADDRESS] == 116310412169117

    # 6. Bucket degeneracy & unknown capture
    b_res = report["structural_bucket_alignment"]
    assert b_res["rotation"]["is_degenerate"] is True
    assert b_res["reverse"]["is_degenerate"] is True
    assert b_res["4leg_shape"]["is_degenerate"] is True
    assert b_res["exact"]["is_degenerate"] is False
    assert b_res["absent_poolset"]["is_degenerate"] is False
    assert b_res["2leg_shape"]["is_degenerate"] is False

    for b_name, b_val in b_res.items():
        assert b_val["sameblock_observed_count"] == 0
        assert b_val["actionable_historical_capture"] == "UNKNOWN"

    # 7. Summary JSON file written
    summary_file = tmp_out / "t050_temporaljoin_summary.json"
    assert summary_file.is_file()
