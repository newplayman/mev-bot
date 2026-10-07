#!/usr/bin/env python3
"""
test_t019_assetpaths.py: Unit tests for T019 closed-cycle cash asset-path analysis.

Tests:
1. rawtoken_precision: Big integer arithmetic without float precision loss.
2. missinglegs: Detection and isolation of records lacking sufficient pools/legs.
3. mixedassets: Strict token denomination separation, no cross-asset summing or assumed USD.
4. dedup_repeated_tx: Deduplication of duplicate transaction hashes.
5. absentvenue: Explicit UNKNOWN tagging for absent venue protocols; no guessing.
6. status1_swap_distinct: Explicit distinction between status1 swaps and confirmed cash cycles.
7. degenerate_detection: Explicit tagging of small cohorts (n < 5) as DEGENERATE.
8. dynamic_verdict_flipping: Dynamic assembly of verdict text without static hardcoded strings.
9. live_evidence_reconciliation: End-to-end reconciliation against supplied evidence inputs.
"""

import json
from decimal import Decimal
from pathlib import Path
import pytest

from tools.chain_census.t019_assetpaths import (
    CONDITIONAL_DECIMALS,
    DEGENERATE_MIN_N,
    analyze_assetpaths,
    calculate_actor_token_concentration,
    deduplicate_records,
    validate_cash_record,
)


def test_rawtoken_precision():
    """Verify raw integer token amounts preserve exact big integer precision."""
    # Example raw amounts from WETH and USDG
    large_weth_raw = 106414273977919
    large_weth_raw_2 = 9896138191198
    total_raw = large_weth_raw + large_weth_raw_2
    
    assert total_raw == 116310412169117
    assert isinstance(total_raw, int)

    # Decimal division preserves exact digits without IEEE-754 float drift
    weth_decimals = 18
    d_total = Decimal(total_raw) / (Decimal(10) ** weth_decimals)
    expected_str = "0.000116310412169117"
    assert str(d_total) == expected_str


def test_missinglegs():
    """Verify records with missing or insufficient legs (< 2 pools) are rejected."""
    # Missing pools
    record_no_pools = {
        "tx_hash": "0x1111",
        "actor_id": "0xaaa->0xbbb",
        "raw_cash": 100,
        "cycle_token": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
    }
    res1 = validate_cash_record(record_no_pools)
    assert not res1.is_valid
    assert res1.rejection_reason == "MISSING_OR_INSUFFICIENT_POOLS"

    # Only 1 pool (insufficient legs for cycle)
    record_one_pool = {
        "tx_hash": "0x2222",
        "actor_id": "0xaaa->0xbbb",
        "raw_cash": 100,
        "cycle_token": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        "pools": ["0xpool1"],
    }
    res2 = validate_cash_record(record_one_pool)
    assert not res2.is_valid
    assert res2.rejection_reason == "MISSING_OR_INSUFFICIENT_POOLS"

    # Invalid pool format
    record_bad_pool = {
        "tx_hash": "0x3333",
        "actor_id": "0xaaa->0xbbb",
        "raw_cash": 100,
        "cycle_token": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        "pools": ["0xpool1", "invalid_addr"],
    }
    res3 = validate_cash_record(record_bad_pool)
    assert not res3.is_valid
    assert res3.rejection_reason == "INVALID_POOL_ADDRESS_IN_PATH"


def test_mixedassets():
    """Verify that different token denominations are never added together."""
    token_a = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"  # USDG
    token_b = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"  # WETH
    
    injected_data = {
        "selected_transactions": 2,
        "candidate_cycles": 2,
        "strict_cash_unknown_reasons": {},
        "all_actor_rows": [],
        "strict_plain_cash_subset": [
            {
                "tx_hash": "0x111",
                "actor_id": "0xactorA->0xcontractB",
                "cycle_token": token_a,
                "raw_cash": 5000,
                "pools": ["0xpool1", "0xpool2"],
            },
            {
                "tx_hash": "0x222",
                "actor_id": "0xactorA->0xcontractB",
                "cycle_token": token_b,
                "raw_cash": 7000000,
                "pools": ["0xpool1", "0xpool2"],
            },
        ],
    }

    results = analyze_assetpaths(
        spray_accounting_path=Path("dummy"),
        injected_data=injected_data,
    )

    token_dist = results["token_distribution"]
    # Check separate accounting
    assert token_a in token_dist
    assert token_b in token_dist
    assert token_dist[token_a]["total_raw_cash_integer"] == 5000
    assert token_dist[token_b]["total_raw_cash_integer"] == 7000000
    # There should NOT be any combined total asset sum
    assert "combined_cash_sum" not in results["scope_measured"]


def test_dedup_repeated_tx():
    """Verify duplicate transaction hashes are detected and deduplicated."""
    records = [
        {"tx_hash": "0xabc", "raw_cash": 100},
        {"tx_hash": "0xdef", "raw_cash": 200},
        {"tx_hash": "0xabc", "raw_cash": 100},  # duplicate
    ]
    deduped, dup_count = deduplicate_records(records)
    assert dup_count == 1
    assert len(deduped) == 2
    assert [r["tx_hash"] for r in deduped] == ["0xabc", "0xdef"]


def test_absentvenue():
    """Verify absent venue protocol names are explicitly marked UNKNOWN."""
    injected_data = {
        "selected_transactions": 1,
        "candidate_cycles": 1,
        "strict_cash_unknown_reasons": {},
        "all_actor_rows": [],
        "strict_plain_cash_subset": [
            {
                "tx_hash": "0x111",
                "actor_id": "0xactorA->0xcontractB",
                "cycle_token": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
                "raw_cash": 5000,
                "pools": ["0xpool1", "0xpool2"],
            }
        ],
    }

    results = analyze_assetpaths(
        spray_accounting_path=Path("dummy"),
        injected_data=injected_data,
    )

    leg_dist = results["leg_count_distribution"]
    assert leg_dist["2_legs"]["venue_protocol_metadata"] == "UNKNOWN"
    
    top_paths = results["top_pool_paths"]
    assert top_paths[0]["venue_protocols"] == ["UNKNOWN", "UNKNOWN"]
    assert "venue_protocol_name" in results["missing_fields"]


def test_status1_swap_distinct():
    """Verify receipt status1Swap count is kept distinct from confirmed cash cycles."""
    injected_data = {
        "selected_transactions": 10,
        "candidate_cycles": 2,
        "strict_cash_unknown_reasons": {},
        "all_actor_rows": [
            {
                "from": "0xactorA",
                "to": "0xcontractB",
                "n": 10,
                "status1": 8,
                "with_standard_swap_status1": 8,
                "strict_plain_n": 2,
            }
        ],
        "strict_plain_cash_subset": [
            {
                "tx_hash": "0x111",
                "actor_id": "0xactorA->0xcontractB",
                "cycle_token": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
                "raw_cash": 100,
                "pools": ["0xpool1", "0xpool2"],
            },
            {
                "tx_hash": "0x222",
                "actor_id": "0xactorA->0xcontractB",
                "cycle_token": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
                "raw_cash": 200,
                "pools": ["0xpool1", "0xpool2"],
            },
        ],
    }

    results = analyze_assetpaths(
        spray_accounting_path=Path("dummy"),
        injected_data=injected_data,
    )

    actor_rec = results["actor_reconciliation"]["0xactorA->0xcontractB"]
    assert actor_rec["receipt_status1_swap_count"] == 8
    assert actor_rec["confirmed_cash_cycles_count"] == 2
    assert actor_rec["difference_status1_vs_confirmed"] == 6
    assert actor_rec["ratio_over_all_attempts"] == 0.2  # 2 / 10
    assert actor_rec["ratio_over_swap_success"] == 0.25 # 2 / 8

    # Prohibited terminology check
    assert results["qualified_subset_ratios"]["prohibited_terminology_notice"] == (
        "CANNOT_CALL_PROFIT_PROBABILITY_DUE_TO_MISSING_POPULATION"
    )


def test_degenerate_detection():
    """Verify cohorts with n < 5 are flagged as DEGENERATE and isolated."""
    # Cohort with n=1
    res1 = calculate_actor_token_concentration([1000])
    assert res1["is_degenerate"] is True
    assert "SAMPLE_TOO_SMALL" in res1["degenerate_reason"]

    # Cohort with n=4
    res4 = calculate_actor_token_concentration([100, 200, 300, 400])
    assert res4["is_degenerate"] is True
    assert "SAMPLE_TOO_SMALL" in res4["degenerate_reason"]

    # Cohort with n=5
    res5 = calculate_actor_token_concentration([100, 200, 300, 400, 500])
    assert res5["is_degenerate"] is False
    assert res5["degenerate_reason"] is None
    assert res5["top1_share"] == 500 / 1500


def test_dynamic_verdict_flipping():
    """Verify verdict sentences flip dynamically based on data criteria."""
    # 1. Clean data with exact reconciliation
    data_pass = {
        "selected_transactions": 2,
        "candidate_cycles": 2,
        "strict_cash_unknown_reasons": {},
        "all_actor_rows": [
            {"from": "0xactorA", "n": 2, "with_standard_swap_status1": 2, "strict_plain_n": 2}
        ],
        "strict_plain_cash_subset": [
            {
                "tx_hash": "0x111",
                "actor_id": "0xactorA->0xcontractB",
                "cycle_token": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
                "raw_cash": 100,
                "pools": ["0xpool1", "0xpool2"],
            },
            {
                "tx_hash": "0x222",
                "actor_id": "0xactorA->0xcontractB",
                "cycle_token": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
                "raw_cash": 200,
                "pools": ["0xpool1", "0xpool2"],
            },
        ],
    }
    res_pass = analyze_assetpaths(Path("dummy"), injected_data=data_pass)
    verdict_text_pass = res_pass["dynamic_verdict"]["verdict_text"]
    assert "对账状态判定为 PASS" in verdict_text_pass
    assert "输入完整性判定为 CLEAN" in verdict_text_pass

    # 2. Mutated data with discrepancy (candidate_cycles = 10, but subset has 2)
    data_fail = dict(data_pass)
    data_fail["candidate_cycles"] = 10
    res_fail = analyze_assetpaths(Path("dummy"), injected_data=data_fail)
    verdict_text_fail = res_fail["dynamic_verdict"]["verdict_text"]
    assert "对账状态判定为 FAIL" in verdict_text_fail
    assert "差值 8" in verdict_text_fail

    # 3. Mutated data with duplicate tx_hash
    data_dup = dict(data_pass)
    data_dup["strict_plain_cash_subset"] = [
        data_pass["strict_plain_cash_subset"][0],
        data_pass["strict_plain_cash_subset"][0], # duplicate
    ]
    res_dup = analyze_assetpaths(Path("dummy"), injected_data=data_dup)
    verdict_text_dup = res_dup["dynamic_verdict"]["verdict_text"]
    assert "输入清洗判定为 MUTATION_DETECTED" in verdict_text_dup


def test_live_evidence_reconciliation():
    """Verify complete analysis and reconciliation against real T006e evidence files."""
    spray_path = Path("../mev-bot-artifacts/ops/t2/census/T006e_primary/actual_spray_accounting.json")
    comp_path = Path("../mev-bot-artifacts/ops/t2/census/T006e_primary/cash_cost_subset_comparison.json")

    if not spray_path.is_file():
        pytest.skip(f"Live evidence file not found at {spray_path}")

    res = analyze_assetpaths(spray_accounting_path=spray_path, comparison_path=comp_path)

    # 1. Total counts
    assert res["scope_measured"]["window_transactions_total"] == 32157
    assert res["scope_measured"]["candidate_cycles_total"] == 279
    assert res["scope_measured"]["strict_plain_cash_subset_count"] == 146
    assert res["scope_measured"]["excluded_unwrapped_native_count"] == 101
    assert res["scope_measured"]["excluded_v4_count"] == 31
    assert res["scope_measured"]["excluded_missing_legs_count"] == 1
    
    # Candidate cycle arithmetic: 146 + 101 + 31 + 1 = 279
    assert res["reconciliation"]["candidate_cycles_reconciled"] is True
    assert res["reconciliation"]["candidate_cycles_difference"] == 0

    # 2. Token counts
    token_dist = res["token_distribution"]
    assert len(token_dist) == 2
    usdg_token = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    weth_token = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
    assert token_dist[usdg_token]["confirmed_tx_count"] == 135
    assert token_dist[weth_token]["confirmed_tx_count"] == 11
    assert token_dist[usdg_token]["total_raw_cash_integer"] == 4014533
    assert token_dist[weth_token]["total_raw_cash_integer"] == 116310412169117

    # 3. Leg count distribution: 2 legs = 108, 3 legs = 37, 4 legs = 1
    leg_dist = res["leg_count_distribution"]
    assert leg_dist["2_legs"]["tx_count"] == 108
    assert leg_dist["3_legs"]["tx_count"] == 37
    assert leg_dist["4_legs"]["tx_count"] == 1

    # 4. Status1 vs confirmed cash cycle separation
    ratios = res["qualified_subset_ratios"]
    assert ratios["cash_actors_total_status1_swaps"] == 431
    assert res["scope_measured"]["strict_plain_cash_subset_count"] == 146
    
    # 5. Cross check with cash comparison file
    comp_rec = res["reconciliation"]["comparison_file_reconciliation"]
    assert comp_rec["all_entries_matched"] is True

    # 6. Degenerate cohort tagging
    assert len(res["degenerate_cohorts"]) == 5
    assert len(res["valid_cohorts"]) == 3


def test_invalid_records_isolation():
    """Verify records with invalid or non-positive raw_cash or invalid tx_hash are isolated."""
    # Negative raw cash
    res_neg = validate_cash_record({
        "tx_hash": "0x123",
        "raw_cash": -50,
        "cycle_token": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        "pools": ["0xpool1", "0xpool2"],
    })
    assert not res_neg.is_valid
    assert res_neg.rejection_reason == "INVALID_OR_NON_POSITIVE_RAW_CASH"

    # Zero raw cash
    res_zero = validate_cash_record({
        "tx_hash": "0x123",
        "raw_cash": 0,
        "cycle_token": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        "pools": ["0xpool1", "0xpool2"],
    })
    assert not res_zero.is_valid
    assert res_zero.rejection_reason == "INVALID_OR_NON_POSITIVE_RAW_CASH"

    # Missing tx_hash
    res_notx = validate_cash_record({
        "raw_cash": 100,
        "cycle_token": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        "pools": ["0xpool1", "0xpool2"],
    })
    assert not res_notx.is_valid
    assert res_notx.rejection_reason == "INVALID_OR_MISSING_TX_HASH"


def test_unpriced_token_decimals_missing():
    """Verify unknown token decimals trigger explicit unconvertible reporting."""
    unknown_token = "0x9999999999999999999999999999999999999999"
    injected_data = {
        "selected_transactions": 1,
        "candidate_cycles": 1,
        "strict_cash_unknown_reasons": {},
        "all_actor_rows": [],
        "strict_plain_cash_subset": [
            {
                "tx_hash": "0x111",
                "actor_id": "0xactorA->0xcontractB",
                "cycle_token": unknown_token,
                "raw_cash": 5000,
                "pools": ["0xpool1", "0xpool2"],
            }
        ],
    }
    res = analyze_assetpaths(Path("dummy"), injected_data=injected_data)
    dist = res["token_distribution"][unknown_token]
    assert dist["conditional_units_total"] == "无法折算，原因是 TOKEN_DECIMALS_NOT_DOCUMENTED"
    
    actor_metrics = res["actor_token_concentration"]["0xactorA->0xcontractB"][unknown_token]
    assert actor_metrics["conditional_cash_units"] == "无法折算，原因是 TOKEN_DECIMALS_NOT_DOCUMENTED"

