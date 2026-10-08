#!/usr/bin/env python3
"""
Unit and regression test suite for T007 Fillsim Offset Survival and Payout Preservation Tool.

Tests:
1. Strict type checking and rejection of bool/non-int block numbers.
2. Declared ABI 6-word decode verification for ArbExecuted events.
3. Meaningful fixtures:
   - duplicateconflict: conflicting records for the same candidate offset
   - missingoffset: candidates with missing offset 1 or offset 2
   - extraoffset: candidate records with offset 3 or invalid offsets
   - boolblock: quote_block or target_block supplied as boolean
   - differentassets: q1 and q2 with mismatched quote/base tokens
   - q1zero: q1 profit is zero, leading to denominator degeneration
   - amountdifferentfromcalldata: calldata amountIn differing from candidate plan
4. Dynamic verdict inversion test (negative outcome flips assembled statement without static sentences).
5. Real frozen data regression verification (block-final 20 candidates, 7 executed, legacy degenerate).
"""

from decimal import Decimal
import json
import os
from pathlib import Path
import tempfile
from typing import Any, Dict, List
import pytest

from tools.chain_census.t007_offset_survival import (
    ARB_EXECUTED_TOPIC0,
    ARB_SKIPPED_TOPIC0,
    DEFAULT_BF_DIAG_PATH,
    DEFAULT_FILLSIM_PATH,
    DEFAULT_FROZEN_SOURCE_PATH,
    DEFAULT_LEGACY_DIAG_PATH,
    DEFAULT_MANIFEST_PATH,
    KNOWN_EXECUTOR,
    MIN_SAMPLE_SIZE_NON_DEGENERATE,
    assemble_dynamic_verdict,
    compute_file_sha256,
    compute_sha256,
    decode_abi_word,
    decode_executed_event_strict,
    decode_skipped_event_strict,
    evaluate_offset_survival,
    extract_calldata_amount_in,
    parse_and_validate_row,
    parse_strict_int,
    run_census_analysis,
)


def make_retained_temp_dir() -> Path:
    """Create a temporary directory under external TMPDIR and retain it without deletion."""
    tmp_root = os.environ.get("TMPDIR", "/tmp")
    d = tempfile.mkdtemp(prefix="t007h_test_retained_", dir=tmp_root)
    return Path(d)


def create_sample_executed_event(
    token_quote: str = "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
    token_base: str = "0x83a49b808f8d5e02cb2931cd2352988f498e5ba3",
    direction: int = 2,
    amount_in: int = 25000000,
    min_profit: int = 84068,
    realized_profit: int = 973414,
    executor: str = KNOWN_EXECUTOR,
) -> Dict[str, Any]:
    """Helper to build a strictly conformant ArbExecuted raw log event."""
    topic1 = "0x" + token_quote.lower().removeprefix("0x").rjust(64, "0")
    topic2 = "0x" + token_base.lower().removeprefix("0x").rjust(64, "0")

    w0 = hex(direction).removeprefix("0x").rjust(64, "0")
    w1 = hex(amount_in).removeprefix("0x").rjust(64, "0")
    w2 = hex(min_profit).removeprefix("0x").rjust(64, "0")
    w3 = hex(realized_profit).removeprefix("0x").rjust(64, "0")
    data = "0x" + w0 + w1 + w2 + w3

    return {
        "raw": {
            "address": executor,
            "topics": [ARB_EXECUTED_TOPIC0, topic1, topic2],
            "data": data,
        }
    }


def create_sample_skipped_event(
    guard_index: int = 0,
    observed: int = 34978940485835144443645586497292,
    executor: str = KNOWN_EXECUTOR,
) -> Dict[str, Any]:
    """Helper to build a strictly conformant ArbSkipped raw log event."""
    w0 = hex(guard_index).removeprefix("0x").rjust(64, "0")
    w1 = hex(observed).removeprefix("0x").rjust(64, "0")
    data = "0x" + w0 + w1
    return {
        "raw": {
            "address": executor,
            "topics": [ARB_SKIPPED_TOPIC0],
            "data": data,
        }
    }


# -------------------------------------------------------------------------
# Test 1: Strict type guard for bool and non-int blocks
# -------------------------------------------------------------------------
def test_strict_int_and_bool_block_rejection():
    assert parse_strict_int(12345) == 12345
    assert parse_strict_int("82840111") == 82840111
    assert parse_strict_int("0x1234") == 0x1234
    assert parse_strict_int(True) is None  # bool True strictly rejected!
    assert parse_strict_int(False) is None  # bool False strictly rejected!
    assert parse_strict_int(None) is None
    assert parse_strict_int("invalid_text") is None

    # Test bool in row parsing
    row_bool_quote = {
        "schema": "shadow_fillsim_result_v1",
        "pipeline": "block-final",
        "order_id": "ord-test",
        "candidate_seq": 1,
        "quote_block": True,  # bool block!
        "target_block": 82840112,
        "outcome": "ArbSkipped",
        "eth_call": {"ok": True}, "debug_trace_call": {"ok": True},  # explicit injected model proof
    }
    parsed, err = parse_and_validate_row(row_bool_quote)
    assert parsed is None
    assert "QUOTE_BLOCK_TYPE_ERROR_OR_BOOL" in str(err)

    row_bool_target = {
        "schema": "shadow_fillsim_result_v1",
        "pipeline": "block-final",
        "order_id": "ord-test",
        "candidate_seq": 1,
        "quote_block": 82840111,
        "target_block": False,  # bool block!
        "outcome": "ArbSkipped",
        "eth_call": {"ok": True}, "debug_trace_call": {"ok": True},  # explicit injected model proof
    }
    parsed, err = parse_and_validate_row(row_bool_target)
    assert parsed is None
    assert "TARGET_BLOCK_TYPE_ERROR_OR_BOOL" in str(err)


# -------------------------------------------------------------------------
# Test 2: Declared ABI 6-word event decode verification
# -------------------------------------------------------------------------
def test_decode_executed_event_strict_and_failure_modes():
    good_ev = create_sample_executed_event(
        token_quote="0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        token_base="0x83a49b808f8d5e02cb2931cd2352988f498e5ba3",
        direction=2,
        amount_in=25000000,
        min_profit=84068,
        realized_profit=973414,
    )
    ok, data, err = decode_executed_event_strict(good_ev["raw"])
    assert ok is True
    assert err is None
    assert data["token_quote"].lower() == "0x5fc5360d0400a0fd4f2af552add042d716f1d168".lower()
    assert data["token_base"].lower() == "0x83a49b808f8d5e02cb2931cd2352988f498e5ba3".lower()
    assert data["direction"] == 2
    assert data["amount_in"] == 25000000
    assert data["min_profit"] == 84068
    assert data["realized_profit_quote_raw"] == 973414

    # Address mismatch test
    bad_addr_ev = dict(good_ev["raw"])
    bad_addr_ev["address"] = "0x0000000000000000000000000000000000000001"
    ok, data, err = decode_executed_event_strict(bad_addr_ev)
    assert ok is False
    assert "ADDRESS_MISMATCH" in str(err)

    # Topics length mismatch test
    bad_topics_ev = dict(good_ev["raw"])
    bad_topics_ev["topics"] = [ARB_EXECUTED_TOPIC0]
    ok, data, err = decode_executed_event_strict(bad_topics_ev)
    assert ok is False
    assert "TOPICS_COUNT_MISMATCH" in str(err)

    # Data length mismatch test
    bad_data_ev = dict(good_ev["raw"])
    bad_data_ev["data"] = "0x1234"
    ok, data, err = decode_executed_event_strict(bad_data_ev)
    assert ok is False
    assert "DATA_LENGTH_MISMATCH" in str(err)


# -------------------------------------------------------------------------
# Test 3: Meaningful fixture - Duplicate Conflict
# -------------------------------------------------------------------------
def test_fixture_duplicate_conflict():
    r1 = {
        "schema": "shadow_fillsim_result_v1",
        "pipeline": "block-final",
        "order_id": "ord-dup-test",
        "candidate_seq": 10,
        "quote_block": 100,
        "target_block": 101,  # offset 1
        "outcome": "ArbExecuted",
        "eth_call": {"ok": True}, "debug_trace_call": {"ok": True},  # explicit injected model proof
        "events": [create_sample_executed_event(realized_profit=1000)],
        "calldata": "0x38c73b70" + "00" * 32,
    }
    # Duplicate with conflicting outcome & profit
    r2 = {
        "schema": "shadow_fillsim_result_v1",
        "pipeline": "block-final",
        "order_id": "ord-dup-test",
        "candidate_seq": 10,
        "quote_block": 100,
        "target_block": 101,  # offset 1 duplicate!
        "outcome": "ArbSkipped",
        "eth_call": {"ok": True}, "debug_trace_call": {"ok": True},  # explicit injected model proof
        "events": [create_sample_skipped_event()],
        "calldata": "0x38c73b70" + "11" * 32,
    }
    r3 = {
        "schema": "shadow_fillsim_result_v1",
        "pipeline": "block-final",
        "order_id": "ord-dup-test",
        "candidate_seq": 10,
        "quote_block": 100,
        "target_block": 102,  # offset 2
        "outcome": "ArbExecuted",
        "eth_call": {"ok": True}, "debug_trace_call": {"ok": True},  # explicit injected model proof
        "events": [create_sample_executed_event(realized_profit=1000)],
        "calldata": "0x38c73b70" + "00" * 32,
    }

    eval_res = evaluate_offset_survival([r1, r2, r3])
    bf_res = eval_res["pipeline_results"]["block-final"]
    assert len(bf_res["duplicate_conflicts"]) == 1
    dup = bf_res["duplicate_conflicts"][0]
    assert dup["candidate_key"] == ("ord-dup-test", 10, 100)
    assert dup["offset"] == 1


# -------------------------------------------------------------------------
# Test 4: Meaningful fixture - Missing Offset
# -------------------------------------------------------------------------
def test_fixture_missing_offset():
    # Only offset 1 supplied, offset 2 missing
    r1 = {
        "schema": "shadow_fillsim_result_v1",
        "pipeline": "block-final",
        "order_id": "ord-miss-1",
        "candidate_seq": 1,
        "quote_block": 100,
        "target_block": 101,  # offset 1 only
        "outcome": "ArbExecuted",
        "eth_call": {"ok": True}, "debug_trace_call": {"ok": True},  # explicit injected model proof
        "events": [create_sample_executed_event()],
    }
    # Only offset 2 supplied, offset 1 missing
    r2 = {
        "schema": "shadow_fillsim_result_v1",
        "pipeline": "block-final",
        "order_id": "ord-miss-2",
        "candidate_seq": 2,
        "quote_block": 200,
        "target_block": 202,  # offset 2 only
        "outcome": "ArbSkipped",
        "eth_call": {"ok": True}, "debug_trace_call": {"ok": True},  # explicit injected model proof
        "events": [create_sample_skipped_event()],
    }

    eval_res = evaluate_offset_survival([r1, r2])
    bf_res = eval_res["pipeline_results"]["block-final"]
    assert len(bf_res["missing_offset_candidates"]) == 2
    missing_map = {m["candidate_key"]: m["missing"] for m in bf_res["missing_offset_candidates"]}
    assert missing_map[("ord-miss-1", 1, 100)] == "offset_2"
    assert missing_map[("ord-miss-2", 2, 200)] == "offset_1"
    assert "E->MISSING" in bf_res["transition_table"]
    assert "MISSING->S" in bf_res["transition_table"]


# -------------------------------------------------------------------------
# Test 5: Meaningful fixture - Extra Offset (offset 3)
# -------------------------------------------------------------------------
def test_fixture_extra_offset():
    r_extra = {
        "schema": "shadow_fillsim_result_v1",
        "pipeline": "block-final",
        "order_id": "ord-extra",
        "candidate_seq": 5,
        "quote_block": 100,
        "target_block": 103,  # offset 3!
        "outcome": "ArbExecuted",
        "eth_call": {"ok": True}, "debug_trace_call": {"ok": True},  # explicit injected model proof
        "events": [create_sample_executed_event()],
    }
    eval_res = evaluate_offset_survival([r_extra])
    assert eval_res["summary"]["extra_offset_records_count"] == 1
    assert eval_res["extra_offset_records"][0]["offset"] == 3


# -------------------------------------------------------------------------
# Test 6: Meaningful fixture - Different Assets
# -------------------------------------------------------------------------
def test_fixture_different_assets():
    # q1 has USDG quote token, q2 has WETH quote token
    r_q1 = {
        "schema": "shadow_fillsim_result_v1",
        "pipeline": "block-final",
        "order_id": "ord-diff-assets",
        "candidate_seq": 1,
        "quote_block": 500,
        "target_block": 501,
        "outcome": "ArbExecuted",
        "eth_call": {"ok": True}, "debug_trace_call": {"ok": True},  # explicit injected model proof
        "events": [create_sample_executed_event(token_quote="0x5fc5360d0400a0fd4f2af552add042d716f1d168", realized_profit=100)],
    }
    r_q2 = {
        "schema": "shadow_fillsim_result_v1",
        "pipeline": "block-final",
        "order_id": "ord-diff-assets",
        "candidate_seq": 1,
        "quote_block": 500,
        "target_block": 502,
        "outcome": "ArbExecuted",
        "eth_call": {"ok": True}, "debug_trace_call": {"ok": True},  # explicit injected model proof
        "events": [create_sample_executed_event(token_quote="0x0bd7d308f8e1639fab988df18a8011f41eacad73", realized_profit=200)],
    }

    eval_res = evaluate_offset_survival([r_q1, r_q2])
    bf_res = eval_res["pipeline_results"]["block-final"]
    payouts = bf_res["payout_comparisons"]
    assert len(payouts) == 1
    assert payouts[0]["same_token"] is False
    assert payouts[0]["is_degenerate"] is True
    assert payouts[0]["degradation_reason"] == "DIFFERENT_ASSETS_NO_AGGREGATE"
    assert payouts[0]["integer_diff_raw"] is None
    assert payouts[0]["retained_fraction"] is None


# -------------------------------------------------------------------------
# Test 7: Meaningful fixture - Q1 Zero Denominator Degeneracy
# -------------------------------------------------------------------------
def test_fixture_q1_zero_denominator():
    r_q1 = {
        "schema": "shadow_fillsim_result_v1",
        "pipeline": "block-final",
        "order_id": "ord-zero-denom",
        "candidate_seq": 1,
        "quote_block": 600,
        "target_block": 601,
        "outcome": "ArbExecuted",
        "eth_call": {"ok": True}, "debug_trace_call": {"ok": True},  # explicit injected model proof
        "events": [create_sample_executed_event(realized_profit=0)],  # q1 profit is 0!
    }
    r_q2 = {
        "schema": "shadow_fillsim_result_v1",
        "pipeline": "block-final",
        "order_id": "ord-zero-denom",
        "candidate_seq": 1,
        "quote_block": 600,
        "target_block": 602,
        "outcome": "ArbExecuted",
        "eth_call": {"ok": True}, "debug_trace_call": {"ok": True},  # explicit injected model proof
        "events": [create_sample_executed_event(realized_profit=500)],
    }

    eval_res = evaluate_offset_survival([r_q1, r_q2])
    bf_res = eval_res["pipeline_results"]["block-final"]
    payouts = bf_res["payout_comparisons"]
    assert len(payouts) == 1
    assert payouts[0]["is_degenerate"] is True
    assert payouts[0]["degradation_reason"] == "DENOMINATOR_ZERO_OR_NEGATIVE"
    assert payouts[0]["retained_fraction"] is None
    # Integer difference can still be computed as 500 - 0 = 500
    assert payouts[0]["integer_diff_raw"] == 500


# -------------------------------------------------------------------------
# Test 8: Meaningful fixture - Amount Different from Calldata
# -------------------------------------------------------------------------
def test_fixture_amount_different_from_calldata():
    # Construct calldata where word 7 (amountIn) is 1000
    w7_amount = hex(1000).removeprefix("0x").rjust(64, "0")
    dummy_words = ["00" * 32 for _ in range(12)]
    dummy_words[7] = w7_amount
    calldata = "0x38c73b70" + "".join(dummy_words)

    # 1. Matching case
    row_match = {
        "schema": "shadow_fillsim_result_v1",
        "pipeline": "block-final",
        "order_id": "ord-amt-test",
        "candidate_seq": 1,
        "quote_block": 100,
        "target_block": 101,
        "calldata": calldata,
        "amount_in": 1000,
    }
    parsed, err = parse_and_validate_row(row_match)
    assert err is None
    assert parsed["calldata_amount_mismatch"] is False

    # 2. Mismatching case (plan declares 9999, calldata has 1000)
    row_mismatch = {
        "schema": "shadow_fillsim_result_v1",
        "pipeline": "block-final",
        "order_id": "ord-amt-test",
        "candidate_seq": 1,
        "quote_block": 100,
        "target_block": 101,
        "calldata": calldata,
        "plan": {"amountIn": "0x270f"},  # 9999 != 1000
    }
    parsed, err = parse_and_validate_row(row_mismatch)
    assert err is None
    assert parsed["calldata_amount_mismatch"] is True


# -------------------------------------------------------------------------
# Test 9: Dynamic Verdict Inversion (Negative Outcome Flips Statement)
# -------------------------------------------------------------------------
def test_dynamic_verdict_inversion_negative_outcome():
    # Scenario A: Zero survival rate (E->S only, 0/5 survived)
    verdict_negative = assemble_dynamic_verdict(
        pipeline="test-pipe",
        total_candidates=10,
        q1_total=5,
        q2_total=5,
        q1_exec=5,
        q2_exec=0,
        shared_exec=0,
        transitions={"E->S": 5, "S->S": 5},
        payout_comparisons=[],
        is_degenerate=False,
        degradation_reasons=[],
    )
    assert verdict_negative["survival_rate_pct"] == 0.0
    stmt = verdict_negative["assembled_statement"]
    assert "存活率计算值：0.0%（0/5）" in stmt
    assert "E->S=5" in stmt
    assert "无 E->E 存活样本" in stmt

    # Scenario B: Degenerate sample size (n=2 < 5)
    verdict_degen = assemble_dynamic_verdict(
        pipeline="test-degen",
        total_candidates=2,
        q1_total=2,
        q2_total=2,
        q1_exec=2,
        q2_exec=2,
        shared_exec=2,
        transitions={"E->E": 2},
        payout_comparisons=[],
        is_degenerate=True,
        degradation_reasons=["SAMPLE_TOO_SMALL"],
    )
    stmt_degen = verdict_degen["assembled_statement"]
    assert "DEGENERATE 并排除出总执行判决" in stmt_degen
    assert "SAMPLE_TOO_SMALL" in stmt_degen


# -------------------------------------------------------------------------
# Test 10: Real Frozen Data End-to-End Regression Verification
# -------------------------------------------------------------------------
def test_real_data_end_to_end_verification():
    retained_out_dir = make_retained_temp_dir()
    results = run_census_analysis(
        fillsim_path=DEFAULT_FILLSIM_PATH,
        manifest_path=DEFAULT_MANIFEST_PATH,
        out_dir=retained_out_dir,
        bf_diag_path=DEFAULT_BF_DIAG_PATH,
        legacy_diag_path=DEFAULT_LEGACY_DIAG_PATH,
        frozen_source_path=DEFAULT_FROZEN_SOURCE_PATH,
        future_baseline_path=None,
    )

    # 1. Manifest verification
    manifest = results["evidence_manifest"]
    assert manifest["fillsim"]["sha256"] == "07c92404a40d1b0deb5324890a4d44966f9048149e96409d11757f20514e4cd6"
    assert manifest["future_baseline"]["status"] == "FUTURE_BASELINE_MISSING"

    # 2. Block-final pipeline numbers
    pipe_results = results["evaluation"]["pipeline_results"]
    assert "block-final" in pipe_results
    bf = pipe_results["block-final"]
    assert bf["total_candidates"] == 20
    assert bf["raw_count_q1_executed"] == 7
    assert bf["raw_count_q2_executed"] == 7
    assert bf["shared_executed_plans_count"] == 7
    assert bf["same_plan_set_identical"] is True
    assert bf["is_sample_degenerate"] is False
    assert bf["duplicate_conflicts"] == []
    assert bf["immutability_violations"] == []
    assert bf["missing_offset_candidates"] == []

    bf_verdict = bf["dynamic_verdict"]
    assert bf_verdict["survival_rate_pct"] == 100.0
    assert bf_verdict["valid_payout_pairs_count"] == 7
    assert bf_verdict["avg_retention_pct"] == 99.1593
    assert bf_verdict["diff_by_token_quote_raw"]["0x5fc5360d0400a0fd4f2af552add042d716f1d168"] == -57679
    assert bf_verdict["diff_by_token_quote_raw"]["0x0bd7d308f8e1639fab988df18a8011f41eacad73"] == 0

    # 3. Legacy pipeline numbers
    assert "legacy" in pipe_results
    leg = pipe_results["legacy"]
    assert leg["total_candidates"] == 89
    assert leg["raw_count_q1_executed"] == 1
    assert leg["raw_count_q2_executed"] == 1
    assert leg["is_sample_degenerate"] is True  # n=1 < 5 triggers DEGENERATE
    assert "EXECUTED_SAMPLE_SIZE_BELOW_MINIMUM_5" in leg["degradation_reasons"]

    # 4. JSON file written and matches
    json_path = retained_out_dir / "offset_survival_analysis.json"
    assert json_path.is_file()
    saved_data = json.loads(json_path.read_text(encoding="utf-8"))
    assert saved_data["task"] == "T007h_offset_survival"
    assert saved_data["evaluation"]["pipeline_results"]["block-final"]["raw_count_q1_executed"] == 7


def test_primary_padding_uint8_and_rpc_mutations():
    import copy
    import tools.chain_census.t007_offset_survival as m
    import json
    source = next(json.loads(line) for line in m.DEFAULT_FILLSIM_PATH.open() if json.loads(line).get("outcome") == "ArbExecuted")
    log = source["events"][0]["raw"]
    assert m.decode_executed_event_strict(log)[0] is True
    bad = copy.deepcopy(log)
    bad["topics"][1] = "0x1" + bad["topics"][1][3:]
    assert m.decode_executed_event_strict(bad)[0] is False
    bad = copy.deepcopy(log)
    bad["data"] = "0x" + format(256, "064x") + bad["data"][66:]
    assert m.decode_executed_event_strict(bad)[0] is False
    row = copy.deepcopy(source)
    row["eth_call"]["ok"] = False
    assert m.parse_and_validate_row(row)[0]["verified_status"] == "UNKNOWN_RPC_PROOF_MISSING"
    row = copy.deepcopy(source)
    row["quote_block"] = str(row["quote_block"])
    assert m.parse_and_validate_row(row)[0] is None


def test_primary_v1_amount_field_matches_declared_plan():
    import tools.chain_census.t007_offset_survival as m
    import json
    rows = (m.DEFAULT_LEGACY_DIAG_PATH).open()
    for line in rows:
        row = json.loads(line)
        co = row.get("candidate_order", {})
        cd = co.get("arb_executor_v1_calldata")
        plan = co.get("arb_plan", {})
        if cd and "amountIn" in plan:
            assert m.extract_calldata_amount_in(cd) == int(plan["amountIn"])
            return
    raise AssertionError("real V1 candidate evidence missing")
