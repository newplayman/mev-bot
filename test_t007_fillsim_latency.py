#!/usr/bin/env python3
"""
Unit and regression tests for T007 fillsim latency diagnostics.
Validates strict finite number parsing, degeneracy detection,
dynamic verdict reversal, counter conservation, 6-word ABI decoding,
label-only outcome rejection, timing coverage constraints, late-stage rejection,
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
    parse_strict_int_block,
    parse_strict_int_ns,
    verify_counter_conservation,
    verify_executed_event_proof,
    verify_skipped_event_proof,
)


def test_parse_strict_finite_booleans_and_invalids():
    """Verify strict non-boolean finite filtering rejects bools, NaNs, Infs, and negatives."""
    assert parse_strict_finite(True) is None
    assert parse_strict_finite(False) is None
    assert parse_strict_finite(None) is None

    assert parse_strict_finite(float("nan")) is None
    assert parse_strict_finite(float("inf")) is None
    assert parse_strict_finite(float("-inf")) is None

    assert parse_strict_finite(-1.5) is None
    assert parse_strict_finite(-0.0001) is None
    assert parse_strict_finite(-1.5, allow_negative=True) == -1.5

    assert parse_strict_finite(0) == 0.0
    assert parse_strict_finite(42.5) == 42.5
    assert parse_strict_finite("12.34") == 12.34
    assert parse_strict_finite("invalid_str") is None


def test_parse_strict_int_ns_rejects_float_and_non_int():
    """
    Regression: parse_strict_int_ns(1.9) previously became 1.
    Verify strict rejection of floats, bools, and non-pure-integer strings.
    """
    # Floats must be strictly rejected (1.9 must NOT become 1)
    assert parse_strict_int_ns(1.9) is None
    assert parse_strict_int_ns(1.0) is None
    assert parse_strict_int_ns(0.0) is None
    assert parse_strict_int_ns(-1.9) is None

    # Booleans are rejected
    assert parse_strict_int_ns(True) is None
    assert parse_strict_int_ns(False) is None
    assert parse_strict_int_ns(None) is None

    # Negative integers rejected
    assert parse_strict_int_ns(-100) is None

    # Strings with decimals or letters rejected
    assert parse_strict_int_ns("1.9") is None
    assert parse_strict_int_ns("100ns") is None
    assert parse_strict_int_ns("0x10") is None

    # Valid pure integer or pure digit string accepted
    assert parse_strict_int_ns(218682455644647) == 218682455644647
    assert parse_strict_int_ns("218682455644647") == 218682455644647
    assert parse_strict_int_ns(0) == 0
    assert parse_strict_int_ns("0") == 0


def test_parse_strict_int_block_and_offset_validation():
    """Verify block number parsing strictly rejects float/bool and retains illegal offsets as UNKNOWN."""
    assert parse_strict_int_block(True) is None
    assert parse_strict_int_block(False) is None
    assert parse_strict_int_block(82845404.5) is None
    assert parse_strict_int_block("82845404.0") is None
    assert parse_strict_int_block(None) is None
    assert parse_strict_int_block(82845404) == 82845404
    assert parse_strict_int_block("82845404") == 82845404

    # Conservation verification retains illegal offset rows as unknown_offset_rows
    test_rows = [
        {"pipeline": "test", "candidate_seq": 1, "quote_block": 100, "target_block": 101},  # q+1
        {"pipeline": "test", "candidate_seq": 1, "quote_block": 100, "target_block": 102},  # q+2
        {"pipeline": "test", "candidate_seq": 2, "quote_block": 100, "target_block": 100},  # diff 0 illegal
        {"pipeline": "test", "candidate_seq": 2, "quote_block": 100, "target_block": 105},  # diff 5 illegal
        {"pipeline": "test", "candidate_seq": 3, "quote_block": 100.5, "target_block": 101},  # float illegal
    ]
    cons = verify_counter_conservation(test_rows, None)
    assert cons["test"]["total_offset_rows"] == 5
    assert cons["test"]["q1_rows_count"] == 1
    assert cons["test"]["q2_rows_count"] == 1
    assert cons["test"]["unknown_offset_rows_count"] == 3


def test_compute_field_distribution_and_degeneracy():
    """Verify field distribution calculation and degeneracy detection."""
    zero_dist = compute_field_distribution([])
    assert zero_dist["count"] == 0
    assert zero_dist["is_degenerate"] is True
    assert zero_dist["degradation_reason"] == "ZERO_SAMPLE_SIZE"
    assert zero_dist["p50"] is None

    small_dist = compute_field_distribution([10.0, 20.0, 30.0])
    assert small_dist["count"] == 3
    assert small_dist["is_degenerate"] is True
    assert "BELOW_MINIMUM" in small_dist["degradation_reason"]
    assert small_dist["mean"] == 20.0
    assert small_dist["p50"] == 20.0

    valid_dist = compute_field_distribution([10.0, 20.0, 30.0, 40.0, 50.0])
    assert valid_dist["count"] == 5
    assert valid_dist["is_degenerate"] is False
    assert valid_dist["degradation_reason"] is None
    assert valid_dist["mean"] == 30.0
    assert valid_dist["p50"] == 30.0
    assert valid_dist["max"] == 50.0

    with_none = compute_field_distribution([10.0, None, 20.0, False, 30.0, 40.0, 50.0])
    assert with_none["count"] == 5
    assert with_none["mean"] == 30.0


def test_decode_typed_6word_executed_event():
    """Verify 6-word ABI decoding with address padding and direction verification."""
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

    # Direction 0 or 3 is invalid
    bad_dir_word0 = "0000000000000000000000000000000000000000000000000000000000000000"
    bad_dir_event = {"topics": [topic0, topic1, topic2], "data": "0x" + bad_dir_word0 + word1 + word2 + word3}
    decoded_bad_dir = decode_typed_6word_executed_event(bad_dir_event)
    assert decoded_bad_dir["decoded"] is False
    assert decoded_bad_dir["error"] == "DIRECTION_OUT_OF_RANGE"

    # Address padding invalid (less than 24 zeros)
    bad_pad_topic1 = "0x0000000000000000000000015fc5360d0400a0fd4f2af552add042d716f1d168"
    decoded_bad_pad = decode_typed_6word_executed_event(
        {"topics": [topic0, bad_pad_topic1, topic2], "data": data}
    )
    assert decoded_bad_pad["decoded"] is False
    assert decoded_bad_pad["error"] == "ADDRESS_PADDING_INVALID"


def test_classify_label_only_outcome_rejected_as_unknown():
    """
    Regression: label-only outcome ARBEXECUTED was treated as E without proof.
    Verify that row without strict raw known executor log + ok=True is classified as UNKNOWN.
    """
    # 1. Label-only without proof -> MUST BE UNKNOWN
    assert classify_fillsim_row_outcome({"outcome": "ArbExecuted"}) == "UNKNOWN"
    assert classify_fillsim_row_outcome({"outcome": "ArbSkipped"}) == "UNKNOWN"

    # 2. Incomplete proof (eth_call not ok) -> MUST BE UNKNOWN
    mock_valid_e = {
        "outcome": "ArbExecuted",
        "eth_call": {"ok": True},
        "debug_trace_call": {"ok": True},
        "events": [
            {
                "kind": "ArbExecuted",
                "raw": {
                    "address": "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d",
                    "topics": [
                        "0xaad62317a1adea53a1a5b6e3daf935218b8d5af1f8e60be144be4b7c89801be1",
                        "0x0000000000000000000000005fc5360d0400a0fd4f2af552add042d716f1d168",
                        "0x0000000000000000000000000bd7d308f8e1639fab988df18a8011f41eacad73",
                    ],
                    "data": (
                        "0x"
                        + "0000000000000000000000000000000000000000000000000000000000000001"
                        + "0000000000000000000000000000000000000000000000000000000011e1a300"
                        + "0000000000000000000000000000000000000000000000000000000000014849"
                        + "000000000000000000000000000000000000000000000000000000000003ea06"
                    ),
                },
            }
        ],
    }
    assert classify_fillsim_row_outcome(mock_valid_e) == "E"

    # Make eth_call.ok = False -> must become UNKNOWN
    mock_bad_call = dict(mock_valid_e)
    mock_bad_call["eth_call"] = {"ok": False}
    assert classify_fillsim_row_outcome(mock_bad_call) == "UNKNOWN"

    # 3. Valid S with proof
    mock_valid_s = {
        "outcome": "ArbSkipped",
        "eth_call": {"ok": True},
        "debug_trace_call": {"ok": True},
        "events": [
            {
                "kind": "ArbSkipped",
                "raw": {
                    "address": "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d",
                    "topics": [
                        "0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad"
                    ],
                    "data": (
                        "0x"
                        + "0000000000000000000000000000000000000000000000000000000000000000"
                        + "0000000000000000000000000000000000000000000000000000000000001234"
                    ),
                },
            }
        ],
    }
    assert classify_fillsim_row_outcome(mock_valid_s) == "S"

    # 4. Other diagnostics
    assert classify_fillsim_row_outcome({"outcome": "CHAIN_REVERT"}) == "revert"
    assert classify_fillsim_row_outcome({"eth_call_outcome": "CHAIN_REVERT"}) == "revert"
    assert classify_fillsim_row_outcome({"outcome": "UNREACHED_TARGET_AT_STOP"}) == "missingtargetstate"
    assert classify_fillsim_row_outcome({"outcome": "LATE_STATE", "late_stage": "before_candidate_eth_call"}) == "latebeforeethcall"
    assert classify_fillsim_row_outcome({"outcome": "LATE_STATE", "late_stage": "before_debug_trace_call"}) == "latebeforetrace"
    assert classify_fillsim_row_outcome({"outcome": "TRACE_TRANSPORT_ERROR"}) == "errors"


def test_late_stages_and_timing_coverage_reject_pass():
    """
    Regression: all 5 rows latebeforetrace with normal p95 was previously judged AVAILABLE_VALIDATED.
    Verify that latebeforetrace/ethcall and timing_count < total_rows strictly FAIL verdict.
    """
    # Case 1: 5 rows all latebeforetrace, p95 is 15ms (under 100ms threshold) -> MUST FAIL
    verdict_late = assemble_availability_verdict(
        pipeline="test_pipe",
        offset=1,
        category_counts={"latebeforetrace": 5},
        complete_timing_dist={"count": 5, "p95": 15.0},
        latency_threshold_ms=100.0,
    )
    assert verdict_late["status"] == "NEGATIVE_DEFICIENT"
    assert verdict_late["verdict_code"] == "FAIL"
    assert "晚于阶段不得PASS" in verdict_late["verdict_text"]

    # Case 2: timing_sample_size < total_rows denominator (e.g. 5 total rows but only 4 timing records) -> MUST FAIL
    verdict_missing_timing = assemble_availability_verdict(
        pipeline="test_pipe",
        offset=1,
        category_counts={"E": 5},
        complete_timing_dist={"count": 4, "p95": 15.0},  # count 4 < total 5
        latency_threshold_ms=100.0,
    )
    assert verdict_missing_timing["status"] == "NEGATIVE_DEFICIENT"
    assert verdict_missing_timing["verdict_code"] == "FAIL"
    assert "时序覆盖不全不得PASS" in verdict_missing_timing["verdict_text"]

    # Case 3: Illegal offset (not 1 or 2) -> MUST FAIL
    verdict_bad_offset = assemble_availability_verdict(
        pipeline="test_pipe",
        offset="UNKNOWN",
        category_counts={"E": 5},
        complete_timing_dist={"count": 5, "p95": 15.0},
        latency_threshold_ms=100.0,
    )
    assert verdict_bad_offset["status"] == "NEGATIVE_DEFICIENT"
    assert verdict_bad_offset["verdict_code"] == "FAIL"
    assert "非法或未知 offset" in verdict_bad_offset["verdict_text"]

    # Case 4: Zero defects, 100% timing coverage, P95 within margin -> PASSES DIAGNOSTIC
    verdict_good = assemble_availability_verdict(
        pipeline="test_pipe",
        offset=1,
        category_counts={"E": 10, "S": 10},
        complete_timing_dist={"count": 20, "p95": 35.0},
        latency_threshold_ms=100.0,
    )
    assert verdict_good["status"] == "DIAGNOSTIC_PASS"
    assert verdict_good["verdict_code"] == "PASS"
    assert verdict_good["actual_fills_validated"] is False
    assert "诊断阈值=100.0ms" in verdict_good["verdict_text"]
    assert "耗时低于阈值，差值=65.0ms" in verdict_good["verdict_text"]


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

    block_final_rows = [r for r in independent_results if r.get("pipeline") == "block-final"]
    legacy_rows = [r for r in independent_results if r.get("pipeline") == "legacy"]
    assert len(block_final_rows) == 40
    assert len(legacy_rows) == 178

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

    # Verdict checks:
    # block-final fails because of candidate_seq 17 UNKNOWN_PREPLAN_TERMINAL (timing count 19 < 20 and unknown=1)
    bf_q1_verdict = analysis["verdicts"]["block-final_q+1"]
    assert bf_q1_verdict["status"] == "NEGATIVE_DEFICIENT"
    assert bf_q1_verdict["verdict_code"] == "FAIL"
    assert "时序覆盖不全不得PASS" in bf_q1_verdict["verdict_text"]
    assert "存在未通过规范验证或未知态记录数=1" in bf_q1_verdict["verdict_text"]

    bf_q2_verdict = analysis["verdicts"]["block-final_q+2"]
    assert bf_q2_verdict["status"] == "NEGATIVE_DEFICIENT"
    assert bf_q2_verdict["verdict_code"] == "FAIL"

    # legacy passes because 89/89 timing coverage, 1 E and 88 S strictly verified, P95 < 100ms
    leg_q1_verdict = analysis["verdicts"]["legacy_q+1"]
    assert leg_q1_verdict["status"] == "DIAGNOSTIC_PASS"
    assert leg_q1_verdict["verdict_code"] == "PASS"

    leg_q2_verdict = analysis["verdicts"]["legacy_q+2"]
    assert leg_q2_verdict["status"] == "DIAGNOSTIC_PASS"
    assert leg_q2_verdict["verdict_code"] == "PASS"

    # Affirm no actual fills validated
    assert analysis["typed_6word_executed_abi_manifest"]["actual_fills_validated"] is False
    assert analysis["diagnostic_correlation_disclaimer"]["actual_fills_validated"] is False


def test_future_baseline_missing_handled_gracefully():
    """Verify that a missing future baseline is reported gracefully without fabricating data."""
    non_existent_future = Path("/tmp/non_existent_future_fillsim.jsonl")
    analysis = analyze_fillsim_latency(DEFAULT_T018_FILLSIM, future_path=non_existent_future)
    manifest = analysis["source_manifest"]
    assert manifest["future_baseline_status"] == "FUTURE_BASELINE_MISSING"
    assert "not yet available" in manifest["future_baseline_note"]
