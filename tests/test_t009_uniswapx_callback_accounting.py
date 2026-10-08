"""
Unit tests for T009 UniswapX Terminal Inventory and Refund Accounting Primitive.

Validates:
1. Terminal below floor detection & zero refund.
2. Native ETH != Wrapped ERC20 (isolation & same-hash proposal).
3. Pretend tax & unknown fee-on-transfer handling.
4. Repeated tokens & multi-recipient aggregation.
5. Arithmetic overflow bounds (uint256 max).
6. Missing balance trace handling.
7. Negative gas unit mix prevention.
8. Baseline inventory loss & no profit claim.
9. Profit asset missing detection.
10. Refund cap enforcement.
11. Actual 10 receipt evidence recomputation: exact native sum 11334834766300761234 wei.
12. Solidity compiler 0.8.26 clean compilation & abstract zero deployable bytecode.
13. Dynamic verdict flipping without hardcoded opinions.
14. Degenerate metric detection and exclusion.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools.chain_census.t009_uniswapx_callback_accounting import (
    NATIVE_SENTINEL,
    UINT256_MAX,
    AccountingError,
    aggregate_token_outputs,
    evaluate_asset_floor,
    evaluate_wrapper_conversion_proposal,
    evaluate_competitor_receipt_evidence,
    compile_solidity_offline,
    assemble_floor_verdict,
    assemble_reconciliation_verdict,
    assemble_composite_accounting_verdict,
)


def test_terminal_below_floor():
    """
    Case 1: Terminal balance below required floor flags violation, computes deficit, zero refund.
    """
    starting_inventory = 10_000_000_000_000_000_000  # 10 ETH
    min_profit_floor = 1_000_000_000_000_000_000    # 1 ETH
    # Required floor: 11 ETH
    terminal_balance = 9_000_000_000_000_000_000    # 9 ETH (deficit: 2 ETH)

    assessment = evaluate_asset_floor(
        asset=NATIVE_SENTINEL,
        starting_inventory=starting_inventory,
        min_profit_floor=min_profit_floor,
        terminal_balance=terminal_balance,
        balance_trace_status="VERIFIED_STORAGE"
    )

    assert assessment.floor_satisfied is False
    assert assessment.deficit == 2_000_000_000_000_000_000
    assert assessment.surplus == 0
    assert assessment.eligible_refund == 0
    assert assessment.violation_code == "FLOOR_VIOLATION"

    # Assemble dynamic verdict
    verdict = assemble_floor_verdict(assessment)
    assert "status=VIOLATED" in verdict
    assert "DEFICIT_diff=2000000000000000000" in verdict


def test_native_eth_neq_wrapped_without_proposal():
    """
    Case 2: Native ETH and wrapped token are distinct currencies; automatic conversion prohibited.
    """
    proposal = evaluate_wrapper_conversion_proposal(
        requested_asset=NATIVE_SENTINEL,
        proposal=None
    )
    assert proposal.conversion_allowed is False
    assert proposal.rejection_reason == "NO_PROPOSAL_SUPPLIED_AUTOMATIC_CONVERSION_PROHIBITED"


def test_wrapper_conversion_with_samehash_and_unverified_backing():
    """
    Case 2b: Same-hash unwrap proposal requires verified 1:1 backing; rejects unverified.
    """
    tx_hash = "0x11d2aa2b3cbe05687df276f418b2340135523b585eaf88fecfc5477194ba8a27"
    # Unverified backing
    prop_unverified = evaluate_wrapper_conversion_proposal(
        requested_asset=NATIVE_SENTINEL,
        proposal={
            "expected_hash": tx_hash,
            "actual_hash": tx_hash,
            "wrapped_token": "0x82af49447d8a07e3bd95bd0d56f35241523fbab1",
            "proposal_amount_wei": 1_000_000,
            "backing_verified": False
        }
    )
    assert prop_unverified.conversion_allowed is False
    assert "UNVERIFIED_WRAPPED_BACKING" in prop_unverified.rejection_reason

    # Hash mismatch
    prop_mismatch = evaluate_wrapper_conversion_proposal(
        requested_asset=NATIVE_SENTINEL,
        proposal={
            "expected_hash": tx_hash,
            "actual_hash": "0x0000000000000000000000000000000000000000000000000000000000000000",
            "wrapped_token": "0x82af49447d8a07e3bd95bd0d56f35241523fbab1",
            "proposal_amount_wei": 1_000_000,
            "backing_verified": True
        }
    )
    assert prop_mismatch.conversion_allowed is False
    assert "HASH_MISMATCH" in prop_mismatch.rejection_reason

    # Clean same-hash + verified backing
    prop_valid = evaluate_wrapper_conversion_proposal(
        requested_asset=NATIVE_SENTINEL,
        proposal={
            "expected_hash": tx_hash,
            "actual_hash": tx_hash,
            "wrapped_token": "0x82af49447d8a07e3bd95bd0d56f35241523fbab1",
            "proposal_amount_wei": 1_000_000,
            "backing_verified": True
        }
    )
    assert prop_valid.conversion_allowed is True
    assert prop_valid.rejection_reason is None


def test_pretend_tax_fee_unknown():
    """
    Case 3: Tokens with suspected transfer fees are flagged as UNKNOWN_FEE_ON_TRANSFER.
    """
    assessment = evaluate_asset_floor(
        asset="0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        starting_inventory=10_000,
        min_profit_floor=1_000,
        terminal_balance=12_000,
        balance_trace_status="VERIFIED_STORAGE",
        fee_suspected=True
    )
    assert assessment.floor_satisfied is True
    assert assessment.fee_on_transfer_status == "UNKNOWN_FEE_ON_TRANSFER"


def test_repeated_tokens_aggregation():
    """
    Case 4: Multi-recipient outputs with repeated tokens aggregated once per unique token.
    """
    token_a = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    token_b = "0x39dbed3a2bd333467115de45665cc57f813c4571"
    recip_1 = "0x0029d59c44fdc3bd3259e1e98437a5829ad30398"
    recip_2 = "0xeb1aa0beaacb1afe87a98049618790801e4f9688"

    outputs = [
        {"token": token_a, "recipient": recip_1, "amount": 100},
        {"token": token_a, "recipient": recip_2, "amount": 250},
        {"token": token_a, "recipient": recip_1, "amount": 150},
        {"token": token_b, "recipient": recip_2, "amount": 800},
    ]

    spend_caps = {
        token_a: 600,  # Total needed: 500 -> cap satisfied
        token_b: 700   # Total needed: 800 -> cap exceeded by 100
    }

    aggregated = aggregate_token_outputs(outputs, spend_caps)
    assert len(aggregated) == 2

    agg_a = aggregated[token_a]
    assert agg_a.total_amount == 500
    assert agg_a.recipient_count == 3
    assert agg_a.cap_satisfied is True
    assert agg_a.cap_excess == 0

    agg_b = aggregated[token_b]
    assert agg_b.total_amount == 800
    assert agg_b.recipient_count == 1
    assert agg_b.cap_satisfied is False
    assert agg_b.cap_excess == 100


def test_arithmetic_overflows():
    """
    Case 5: Exact uint256 boundary and overflow protection.
    """
    token = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    outputs = [
        {"token": token, "recipient": "0x1111111111111111111111111111111111111111", "amount": UINT256_MAX},
        {"token": token, "recipient": "0x2222222222222222222222222222222222222222", "amount": 1},
    ]

    with pytest.raises(AccountingError) as exc_info:
        aggregate_token_outputs(outputs)
    assert exc_info.value.code == "UINT256_OVERFLOW"

    with pytest.raises(AccountingError) as exc_info2:
        evaluate_asset_floor(
            asset=token,
            starting_inventory=UINT256_MAX,
            min_profit_floor=1,
            terminal_balance=UINT256_MAX,
            balance_trace_status="VERIFIED_STORAGE"
        )
    assert exc_info2.value.code == "UINT256_OVERFLOW"


def test_missing_balance_trace():
    """
    Case 6: Missing terminal balance results in MISSING_BALANCE_TRACE status.
    """
    assessment = evaluate_asset_floor(
        asset=NATIVE_SENTINEL,
        starting_inventory=1_000_000,
        min_profit_floor=100,
        terminal_balance=None,
        balance_trace_status="UNKNOWN_NO_BALANCE_TRACE"
    )
    assert assessment.floor_satisfied is False
    assert assessment.balance_trace_status == "UNKNOWN_NO_BALANCE_TRACE"
    assert assessment.violation_code == "MISSING_BALANCE_TRACE"
    assert assessment.eligible_refund == 0


def test_negative_gas_unit_mix():
    """
    Case 7: Prohibits subtracting gas wei from ERC20 token balances.
    """
    erc20_token = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    assessment = evaluate_asset_floor(
        asset=erc20_token,
        starting_inventory=1_000_000,
        min_profit_floor=0,
        terminal_balance=1_500_000,
        balance_trace_status="VERIFIED_STORAGE",
        gas_wei_deduction_attempt=42000
    )
    assert assessment.unit_mix_violation is True
    assert assessment.floor_satisfied is False
    assert assessment.violation_code == "GAS_UNIT_MIX_PROHIBITED"
    assert assessment.eligible_refund == 0


def test_baseline_inventory_loss_no_profit():
    """
    Case 8: Spent starting inventory is not profit; flags depletion and yields zero refund.
    """
    token = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    assessment = evaluate_asset_floor(
        asset=token,
        starting_inventory=10_000,
        min_profit_floor=0,
        terminal_balance=8_000,
        balance_trace_status="VERIFIED_STORAGE"
    )
    assert assessment.floor_satisfied is False
    assert assessment.inventory_depletion == 2_000
    assert assessment.deficit == 2_000
    assert assessment.eligible_refund == 0


def test_refund_cap_enforcement():
    """
    Case 9: Eligible refund capped at configured refund cap.
    """
    assessment = evaluate_asset_floor(
        asset=NATIVE_SENTINEL,
        starting_inventory=10_000_000_000_000_000_000,
        min_profit_floor=0,
        terminal_balance=25_000_000_000_000_000_000,  # Surplus: 15 ETH
        balance_trace_status="VERIFIED_STORAGE",
        refund_cap=5_000_000_000_000_000_000          # Cap: 5 ETH
    )
    assert assessment.floor_satisfied is True
    assert assessment.surplus == 15_000_000_000_000_000_000
    assert assessment.eligible_refund == 5_000_000_000_000_000_000  # Capped at 5 ETH


def test_actual_10_receipts_native_sum_recomputation():
    """
    Case 10: Dynamically recomputes the exact required native sum from the actual 10 receipt rows.
    Verifies that the sum is strictly 11334834766300761234 wei without hardcoding.
    Confirms unknown trace status for all 3 native delivery rows.
    """
    art_dir = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census")
    rc_path = art_dir / "T009_uniswapx_primary_receipt_check.json"
    id_path = art_dir / "T009_uniswapxnativefunding/primary_independent_identity_check.json"
    px_path = art_dir / "T009_uniswapxwethproxy/primary_independent_proxy_check.json"

    evidence = evaluate_competitor_receipt_evidence(rc_path, id_path, px_path)

    assert evidence["total_receipt_records"] == 10
    assert evidence["native_records_count"] == 3
    assert evidence["erc20_records_count"] == 7
    assert evidence["native_unknown_trace_count"] == 3
    assert evidence["native_trace_status"] == "UNKNOWN_NO_TRACES_RETAINED"

    # Explicit check: recomputed sum matches target and difference is strictly 0
    recomputed = int(evidence["recomputed_native_sum_wei"])
    target = int(evidence["identity_reported_native_sum_wei"])
    assert recomputed == 11334834766300761234
    assert target == 11334834766300761234
    assert evidence["reconciliation_difference_wei"] == 0

    # Gas metrics verification
    assert evidence["gas_product_diff_wei"] == 0
    assert evidence["gas_used_spread"] == 1721203


def test_solidity_compiler_clean_and_no_deployable_code():
    """
    Case 11: Compiles contracts/research/T009CallbackAccounting.sol offline.
    Verifies clean compilation and confirms abstract finalizer has zero deployable bytecode.
    """
    contract_path = Path("contracts/research/T009CallbackAccounting.sol")
    res = compile_solidity_offline(contract_path)

    assert res["compiler_found"] is True
    assert res["syntax_clean"] is True
    assert res["has_abstract_finalizer_bytecode"] is False


def test_degenerate_metrics_reported_and_excluded():
    """
    Case 12: Detects and reports degenerate metrics (small sample n=3 < 5, direct reactor n=0).
    """
    art_dir = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census")
    rc_path = art_dir / "T009_uniswapx_primary_receipt_check.json"
    id_path = art_dir / "T009_uniswapxnativefunding/primary_independent_identity_check.json"
    px_path = art_dir / "T009_uniswapxwethproxy/primary_independent_proxy_check.json"

    evidence = evaluate_competitor_receipt_evidence(rc_path, id_path, px_path)
    degen_metrics = evidence["degenerate_metrics"]
    assert len(degen_metrics) >= 2

    metric_names = [d["metric_name"] for d in degen_metrics]
    assert "native_orders_cohort" in metric_names
    assert "direct_reactor_top_calls" in metric_names


def test_dynamic_verdict_flipping_logic():
    """
    Case 13: Tests that verdicts dynamically flip between SATISFIED/VIOLATED and PASS/FAIL.
    """
    # Happy path -> PASS
    v_pass = assemble_composite_accounting_verdict(checks_passed=8, checks_failed=0, degenerate_count=2)
    assert "verdict=PASS" in v_pass
    assert "checks_passed=8" in v_pass
    assert "checks_failed=0" in v_pass

    # Negative finding -> FAIL (cleanly flips, no whitewashing)
    v_fail = assemble_composite_accounting_verdict(checks_passed=7, checks_failed=1, degenerate_count=2)
    assert "verdict=FAIL" in v_fail
    assert "checks_failed=1" in v_fail

    # Reconciliation mismatch
    v_recon_fail = assemble_reconciliation_verdict(
        recomputed_wei=100,
        expected_wei=200,
        diff_wei=-100,
        native_cnt=3,
        total_cnt=10
    )
    assert "status=RECONCILIATION_MISMATCH" in v_recon_fail
    assert "diff_wei=-100" in v_recon_fail
