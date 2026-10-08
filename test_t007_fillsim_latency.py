#!/usr/bin/env python3
"""
Unit and regression tests for T007 fillsim latency diagnostics.
Validates strict finite number parsing, degeneracy detection,
dynamic verdict reversal, counter conservation, 6-word ABI decoding,
and independent raw parse reconciliation against T018 ground truth.
"""

import json
import math
import os
from pathlib import Path
from typing import Any, Dict, List

import pytest

from tools.chain_census.t007_fillsim_latency import (
    DEFAULT_T018_FILLSIM,
    MIN_SAMPLE_SIZE_NON_DEGENERATE,
    analyze_fillsim_latency,
    assemble_availability_verdict,
    classify_fillsim_row_outcome,
    compute_field_distribution,
    compute_file_sha256,
    decode_typed_6word_executed_event,
    parse_strict_finite,
    parse_strict_int_ns,
    verify_counter_conservation,
)


def test_parse_strict_finite_booleans_and_invalids():
    """Verify strict non-boolean finite filtering rejects bools, NaNs, Infs, and negatives."""
    # Booleans are subclasses of int in Python; must be explicitly rejected
    assert parse_strict_finite(True) is None
    assert parse_strict_finite(False) is None
    assert parse_strict_finite(None) is None

    # Invalid floats
    assert parse_strict_finite(float("nan")) is None
    assert parse_strict_finite(float("inf")) is None
    assert parse_strict_finite(float("-inf")) is None

    # Negative RTT rejected by default
    assert parse_strict_finite(-1.5) is None
    assert parse_strict_finite(-0.0001) is None
    # Allowed when explicitly specified
    assert parse_strict_finite(-1.5, allow_negative=True) == -1.5

    # Valid non-negative finite numbers
    assert parse_strict_finite(0) == 0.0
    assert parse_strict_finite(42.5) == 42.5
    assert parse_strict_finite("12.34") == 12.34
    assert parse_strict_finite("invalid_str") is None


def test_parse_strict_int_ns():
    """Verify monotonic nanoseconds parsing."""
    assert parse_strict_int_ns(True) is None
    assert parse_strict_int_ns(False) is None
    assert parse_strict_int_ns(None) is None
    assert parse_strict_int_ns(-100) is None
    assert parse_strict_int_ns(218682455644647) == 218682455644647
    assert parse_strict_int_ns("218682455644647") == 218682455644647


def test_compute_field_distribution_and_degeneracy():
    """Verify field distribution calculation and degeneracy detection."""
    # Zero sample size is degenerate
    zero_dist = compute_field_distribution([])
    assert zero_dist["count"] == 0
    assert zero_dist["is_degenerate"] is True
    assert zero_dist["degradation_reason"] == "ZERO_SAMPLE_SIZE"
    assert zero_dist["p50"] is None

    # Small sample size (n < 5) is degenerate
    small_dist = compute_field_distribution([10.0, 20.0, 30.0])
    assert small_dist["count"] == 3
    assert small_dist["is_degenerate"] is True
    assert "BELOW_MINIMUM" in small_dist["degradation_reason"]
    assert small_dist["mean"] == 20.0
    assert small_dist["p50"] == 20.0

    # Non-degenerate sample size (n >= 5)
    valid_dist = compute_field_distribution([10.0, 20.0, 30.0, 40.0, 50.0])
    assert valid_dist["count"] == 5
    assert valid_dist["is_degenerate"] is False
    assert valid_dist["degradation_reason"] is None
    assert valid_dist["mean"] == 30.0
    assert valid_dist["p50"] == 30.0
    assert valid_dist["max"] == 50.0

    # Missing timestamps (None, invalid) are ignored and do not count as zero
    with_none = compute_field_distribution([10.0, None, 20.0, False, 30.0, 40.0, 50.0])
    assert with_none["count"] == 5
    assert with_none["mean"] == 30.0


def test_decode_typed_6word_executed_event():
    """Verify 6-word ABI decoding and declaration security statement."""
    # Synthetic 6-word log: 3 topics + 4 data words (256 hex chars)
    topic0 = "0xaad62317a1adea53a1a5b6e3daf935218b8d5af1f8e60be144be4b7c89801be1"
    topic1 = "0x0000000000000000000000005fc5360d0400a0fd4f2af552add042d716f1d168"
    topic2 = "0x0000000000000000000000000bd7d308f8e1639fab988df18a8011f41eacad73"
    word0 = "0000000000000000000000000000000000000000000000000000000000000001"  # direction = 1
    word1 = "0000000000000000000000000000000000000000000000000000000011e1a300"  # amount_in = 300000000
    word2 = "0000000000000000000000000000000000000000000000000000000000014849"  # min_profit = 84041
    word3 = "000000000000000000000000000000000000000000000000000000000003ea06"  # realized_profit = 256518
    data = "0x" + word0 + word1 + word2 + word3

    raw_event = {"topics": [topic0, topic1, topic2], "data": data}
    decoded = decode_typed_6word_executed_event(raw_event)
    assert decoded["decoded"] is True
    assert decoded["token_quote"] == "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    assert decoded["token_base"] == "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
    assert decoded["direction"] == 1
    assert decoded["amount_in"] == "300000000"
    assert decoded["min_profit"] == "84041"
    assert decoded["realized_profit_quote_raw"] == "256518"
    assert decoded["attestation_status"] == "DECLARATION_BASED_DECODE_NOT_CONTRACT_ATTESTED"

    # Malformed data length (not 4 words)
    malformed_event = {"topics": [topic0, topic1, topic2], "data": "0x1234"}
    decoded_malformed = decode_typed_6word_executed_event(malformed_event)
    assert decoded_malformed["decoded"] is False
    assert decoded_malformed["error"] == "DATA_LENGTH_NOT_4_WORDS"


def test_classify_fillsim_row_outcome():
    """Verify proper classification of all fillsim outcome variants."""
    assert classify_fillsim_row_outcome({"outcome": "ArbExecuted"}) == "E"
    assert classify_fillsim_row_outcome({"outcome": "ArbSkipped"}) == "S"
    assert classify_fillsim_row_outcome({"outcome": "CHAIN_REVERT"}) == "revert"
    assert classify_fillsim_row_outcome({"eth_call_outcome": "CHAIN_REVERT"}) == "revert"
    assert classify_fillsim_row_outcome({"outcome": "UNREACHED_TARGET_AT_STOP"}) == "missingtargetstate"
    assert classify_fillsim_row_outcome({"outcome": "UNKNOWN_BLOCK_LOOKUP"}) == "missingtargetstate"
    assert classify_fillsim_row_outcome({"outcome": "LATE_STATE", "late_stage": "before_candidate_eth_call"}) == "latebeforeethcall"
    assert classify_fillsim_row_outcome({"outcome": "LATE_STATE", "late_stage": "before_debug_trace_call"}) == "latebeforetrace"
    assert classify_fillsim_row_outcome({"outcome": "TRACE_TRANSPORT_ERROR"}) == "errors"
    assert classify_fillsim_row_outcome({"outcome": "UNKNOWN_PREPLAN_TERMINAL"}) == "UNKNOWN"


def test_assemble_availability_verdict_dynamic_reversal():
    """
    Verify verdicts assemble dynamically from criteria variables and flip
    without hardcoded conclusion sentences (Rules 1, 2, 3).
    """
    # Degenerate: n = 2 < MIN_SAMPLE_SIZE_NON_DEGENERATE
    deg_verdict = assemble_availability_verdict(
        pipeline="test_pipe",
        offset=1,
        category_counts={"E": 2},
        complete_timing_dist={"count": 2, "p95": 10.0},
    )
    assert deg_verdict["status"] == "DEGENERATE"
    assert deg_verdict["is_degenerate"] is True
    assert "DEGENERATE" in deg_verdict["verdict_code"]

    # Deficient/Negative: contains UNKNOWN or errors
    bad_verdict = assemble_availability_verdict(
        pipeline="test_pipe",
        offset=1,
        category_counts={"E": 10, "S": 10, "UNKNOWN": 2},
        complete_timing_dist={"count": 20, "p95": 25.0},
        latency_threshold_ms=100.0,
    )
    assert bad_verdict["status"] == "NEGATIVE_DEFICIENT"
    assert bad_verdict["verdict_code"] == "FAIL"
    assert "UNKNOWN 记录数=2" in bad_verdict["verdict_text"]
    assert bad_verdict["negative_acceptable"] is True

    # Deficient/Negative: P95 latency exceeds threshold
    slow_verdict = assemble_availability_verdict(
        pipeline="test_pipe",
        offset=1,
        category_counts={"E": 10, "S": 10},
        complete_timing_dist={"count": 20, "p95": 150.0},
        latency_threshold_ms=100.0,
    )
    assert slow_verdict["status"] == "NEGATIVE_DEFICIENT"
    assert slow_verdict["verdict_code"] == "FAIL"
    assert "超过阈值=100.0ms（超额差值=+50.0ms）" in slow_verdict["verdict_text"]

    # Validated: all zero defects and P95 within margin
    good_verdict = assemble_availability_verdict(
        pipeline="test_pipe",
        offset=1,
        category_counts={"E": 10, "S": 10},
        complete_timing_dist={"count": 20, "p95": 35.0},
        latency_threshold_ms=100.0,
    )
    assert good_verdict["status"] == "AVAILABLE_VALIDATED"
    assert good_verdict["verdict_code"] == "PASS"
    assert "裕度差值=65.0ms" in good_verdict["verdict_text"]


def test_t018_ground_truth_reconciliation_against_independent_raw_parse():
    """
    Independently parse T018 fillsim.jsonl without using analysis module logic,
    and verify exact equality of row counts, categories, and conservation invariants.
    """
    assert DEFAULT_T018_FILLSIM.is_file(), f"T018 log missing: {DEFAULT_T018_FILLSIM}"

    # Independent raw parse
    raw_lines = []
    independent_results = []
    independent_run_end = None
    with DEFAULT_T018_FILLSIM.open("r", encoding="utf-8") as f:
        for line in f:
            line_str = line.strip()
            if not line_str:
                continue
            raw_lines.append(line_str)
            obj = json.loads(line_str)
            if obj.get("schema") == "shadow_fillsim_result_v1":
                independent_results.append(obj)
            elif obj.get("schema") == "shadow_fillsim_run_end_v1":
                independent_run_end = obj

    assert len(raw_lines) == 219
    assert len(independent_results) == 218
    assert independent_run_end is not None

    # Independent count of pipelines and outcomes
    block_final_rows = [r for r in independent_results if r.get("pipeline") == "block-final"]
    legacy_rows = [r for r in independent_results if r.get("pipeline") == "legacy"]
    assert len(block_final_rows) == 40
    assert len(legacy_rows) == 178

    # Block-final breakdown: 14 ArbExecuted, 24 ArbSkipped, 2 UNKNOWN_PREPLAN_TERMINAL
    bf_executed = sum(1 for r in block_final_rows if r.get("outcome") == "ArbExecuted")
    bf_skipped = sum(1 for r in block_final_rows if r.get("outcome") == "ArbSkipped")
    bf_unknown = sum(1 for r in block_final_rows if r.get("outcome") == "UNKNOWN_PREPLAN_TERMINAL")
    assert bf_executed == 14
    assert bf_skipped == 24
    assert bf_unknown == 2

    # Legacy breakdown: 2 ArbExecuted, 176 ArbSkipped
    leg_executed = sum(1 for r in legacy_rows if r.get("outcome") == "ArbExecuted")
    leg_skipped = sum(1 for r in legacy_rows if r.get("outcome") == "ArbSkipped")
    assert leg_executed == 2
    assert leg_skipped == 176

    # Run tool analysis and compare
    analysis = analyze_fillsim_latency(DEFAULT_T018_FILLSIM)

    manifest = analysis["source_manifest"]
    assert manifest["total_lines_read"] == 219
    assert manifest["result_rows_count"] == 218
    assert manifest["input_sha256"] == "07c92404a40d1b0deb5324890a4d44966f9048149e96409d11757f20514e4cd6"

    # Counter conservation comparison
    cons = analysis["counter_conservation"]
    assert cons["block-final"]["distinct_candidate_seqs_count"] == 20
    assert cons["block-final"]["total_offset_rows"] == 40
    assert cons["block-final"]["q1_rows_count"] == 20
    assert cons["block-final"]["q2_rows_count"] == 20
    assert cons["block-final"]["sent_transactions_count"] == 0

    assert cons["legacy"]["distinct_candidate_seqs_count"] == 89
    assert cons["legacy"]["total_offset_rows"] == 178
    assert cons["legacy"]["q1_rows_count"] == 89
    assert cons["legacy"]["q2_rows_count"] == 89
    assert cons["legacy"]["sent_transactions_count"] == 0

    # Timing distribution counts
    bf_q1_timings = analysis["pipeline_offset_diagnostics"]["block-final_q+1"]["timings"]
    # 20 rows minus 1 UNKNOWN_PREPLAN_TERMINAL = 19 valid timestamps
    assert bf_q1_timings["head_to_simulation_issue_ms"]["count"] == 19
    assert bf_q1_timings["head_to_simulation_complete_ms"]["count"] == 19
    assert bf_q1_timings["head_to_simulation_complete_ms"]["p95"] == 41.5985


def test_future_baseline_missing_handled_gracefully():
    """Verify that a missing future baseline is reported gracefully without fabricating data."""
    non_existent_future = Path("/tmp/non_existent_future_fillsim.jsonl")
    analysis = analyze_fillsim_latency(DEFAULT_T018_FILLSIM, future_path=non_existent_future)
    manifest = analysis["source_manifest"]
    assert manifest["future_baseline_status"] == "FUTURE_BASELINE_MISSING"
    assert "not yet available" in manifest["future_baseline_note"]
