"""
tests/test_t009_uniswapx_gas_frontier.py

Pure unit tests for T009 UniswapX Pure Integer Gas Break-Even Frontier Analysis.
Adheres strictly to user rules:
- Unattended foreground only, offline only, no RPC/network.
- Test meaningful mismatchfreeze, negative/zero remainder, missingresult, otherERC20feeunknown,
  sameheadwrongproxy, native distinct, partialnonce, multipleoutputs, gasexactfeeinteger scenarios.
- Source/runtime equivalence gaps explicit (prototype routing abstract has no measured gas).
- Negative inputs flip gasfrontier, no clippingloss0.
- Raw 10 competitor gas independent reconcile (diff 0 wei), 3 historical native settlement sum (diff 0 wei).
"""

from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

import pytest

# Ensure repo root is on sys.path
REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.chain_census.t009_uniswapx_gas_frontier import (
    AEWETH_PROXY_ADDRESS,
    NATIVE_ADDRESS,
    HISTORICAL_3_NATIVE_SETTLEMENT_SUM,
    HISTORICAL_10_RECEIPT_GAS_PRODUCT_SUM,
    DEFAULT_SAMEHEAD_BASE_FEE_WEI,
    COMPETITOR_GAS_MIN,
    COMPETITOR_GAS_MEDIAN,
    COMPETITOR_GAS_MAX,
    COMPETITOR_GAS_SPREAD,
    compute_effective_gas_price,
    compute_gas_fee_wei,
    compute_net_margin_wei,
    compute_break_even_gas_units,
    freeze_evidence_integrity,
    reconcile_competitor_receipts,
    evaluate_order_frontier,
    assemble_dynamic_verdicts,
    run_gas_frontier_analysis,
    EvidenceFreezeReport,
    CompetitorReconciliationReport,
    OrderGasFrontierEvaluation,
    OverallFrontierVerdicts
)


REAL_CENSUS_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census")
REAL_OUT_DIR = REAL_CENSUS_DIR / "T009_uniswapxgasfrontier"


# =============================================================================
# 1. Evidence Freeze & Mismatch Tests
# =============================================================================

def test_evidence_freeze_mismatch_detection(tmp_path):
    """Verifies that tampering with captures or eval report triggers UNKNOWN_INTEGRITY_MISMATCH."""
    cap_file = tmp_path / "captures.jsonl"
    eval_file = tmp_path / "forward_evaluation_report.json"

    cap_lines = [
        {"order_hash": "0x1111111111111111111111111111111111111111111111111111111111111111"},
        {"order_hash": "0x2222222222222222222222222222222222222222222222222222222222222222"}
    ]
    cap_file.write_text("\n".join(json.dumps(l) for l in cap_lines) + "\n")
    actual_cap_sha = hashlib.sha256(cap_file.read_bytes()).hexdigest()

    # Scenario A: SHA mismatch (eval claims different captures SHA)
    eval_payload = {
        "captures_file_sha256": "0xfakesha256tampered",
        "evaluations": [
            {"record_index": 0, "order_hash": "0x1111111111111111111111111111111111111111111111111111111111111111"},
            {"record_index": 1, "order_hash": "0x2222222222222222222222222222222222222222222222222222222222222222"}
        ]
    }
    eval_file.write_text(json.dumps(eval_payload))

    report, _, _ = freeze_evidence_integrity(cap_file, eval_file)
    assert not report.captures_sha_match
    assert report.integrity_status == "UNKNOWN_INTEGRITY_MISMATCH"
    assert "vs reported=" in report.captures_sha_diff

    # Scenario B: Order hash sequence mismatch
    eval_payload["captures_file_sha256"] = actual_cap_sha
    eval_payload["evaluations"][1]["order_hash"] = "0x9999999999999999999999999999999999999999999999999999999999999999"
    eval_file.write_text(json.dumps(eval_payload))

    report2, _, _ = freeze_evidence_integrity(cap_file, eval_file)
    assert report2.captures_sha_match
    assert not report2.order_identity_match
    assert report2.integrity_status == "UNKNOWN_INTEGRITY_MISMATCH"
    assert len(report2.order_identity_mismatches) == 1
    assert report2.order_identity_mismatches[0]["record_index"] == 1


# =============================================================================
# 2. Negative & Zero Remainder Sensitivity Tests (No Clipping Loss 0)
# =============================================================================

def test_negative_remainder_sensitivity_no_clipping():
    """Verifies that negative raw_amm_remaining yields deeper negative net margins without clipping to zero."""
    raw_rem = -20365456  # Actual value from record 1
    base_fee = 20000000
    prio_fee = 1000
    eff_price = compute_effective_gas_price(base_fee, prio_fee)
    assert eff_price == 20001000

    gas_units = 194115  # Competitor MIN
    gas_fee = compute_gas_fee_wei(gas_units, eff_price)
    assert gas_fee == 194115 * 20001000  # 3882494115000 wei

    net_margin = compute_net_margin_wei(raw_rem, gas_fee)
    expected_margin = -20365456 - 3882494115000
    assert net_margin == expected_margin
    assert net_margin < 0
    # Strict assertion: NO clipping to zero!
    assert net_margin != 0

    # Break-even gas units floor must also be negative
    be_units = compute_break_even_gas_units(raw_rem, eff_price)
    assert be_units == -20365456 // 20001000
    assert be_units < 0


def test_zero_remainder_break_even():
    """Verifies that zero raw_amm_remaining produces zero break_even_gas_units and strictly negative net margin."""
    raw_rem = 0
    base_fee = 20000000
    eff_price = compute_effective_gas_price(base_fee, 0)
    be_units = compute_break_even_gas_units(raw_rem, eff_price)
    assert be_units == 0  # Allowed gas is exactly 0

    gas_fee = compute_gas_fee_wei(100000, eff_price)
    net_margin = compute_net_margin_wei(raw_rem, gas_fee)
    assert net_margin == -gas_fee
    assert net_margin < 0


# =============================================================================
# 3. Missing Result & Non-Exact Quote Tests
# =============================================================================

def test_missing_result_or_no_exact_quote():
    """Verifies orders without candidate pools or zero best AMM output do not consume raw_amm_remaining."""
    ev_no_pools = {
        "record_index": 0,
        "order_hash": "0xaaa",
        "has_capture": True,
        "input_token": "0x111",
        "output_token": "0x222",
        "candidate_pools_count": 0,
        "best_raw_amm_output": 0,
        "raw_amm_remaining": -1000000,
        "disqualification_reasons": ["NO_POOLS_AVAILABLE"]
    }
    scenarios = {"MIN": 194115}
    order_eval = evaluate_order_frontier(ev_no_pools, DEFAULT_SAMEHEAD_BASE_FEE_WEI, scenarios)

    assert not order_eval.has_exact_supported_quote
    assert order_eval.quote_status == "UNKNOWN_NO_EXACT_QUOTE"
    assert len(order_eval.sensitivity_grid) == 0
    assert order_eval.break_even_gas_units_floor is None


# =============================================================================
# 4. Token Classification & Native Conversion Tests
# =============================================================================

def test_other_erc20_fee_unknown_no_price_assumptions():
    """Verifies regular ERC-20 output gas conversion is marked UNKNOWN without assumption of USD/ETH price."""
    ev_erc20 = {
        "record_index": 1,
        "order_hash": "0xbbb",
        "has_capture": True,
        "input_token": "0x117cc2133c37b721f49de2a7a74833232b3b4c0c",
        "output_token": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        "candidate_pools_count": 3,
        "best_raw_amm_output": 7756398649,
        "raw_amm_remaining": -20365456,
        "native_bridge_status": "NONE"
    }
    scenarios = {"MIN": 194115}
    order_eval = evaluate_order_frontier(ev_erc20, DEFAULT_SAMEHEAD_BASE_FEE_WEI, scenarios)

    assert order_eval.has_exact_supported_quote
    assert order_eval.gas_conversion_capability == "UNKNOWN_NO_EXECUTABLE_NATIVE_CONVERSION_QUOTE"
    assert "无法折算，原因是" in order_eval.conversion_reason
    assert "禁止USDG=USD或任何价格快照假设" in order_eval.conversion_reason


def test_samehead_wrong_proxy_or_unproven_native():
    """Verifies Native output without 1:1 backing proof is flagged CONDITIONAL_NATIVE_BACKING_UNPROVEN."""
    ev_native_unproven = {
        "record_index": 11,
        "order_hash": "0xccc",
        "has_capture": True,
        "input_token": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        "output_token": NATIVE_ADDRESS,
        "candidate_pools_count": 0,
        "best_raw_amm_output": 0,
        "raw_amm_remaining": -10025000000000000000,
        "native_bridge_status": "CONDITIONAL_GEOMETRY_ONLY"
    }
    scenarios = {"MIN": 194115}
    order_eval = evaluate_order_frontier(ev_native_unproven, DEFAULT_SAMEHEAD_BASE_FEE_WEI, scenarios)

    assert order_eval.is_native_output
    assert order_eval.gas_conversion_capability == "CONDITIONAL_NATIVE_BACKING_UNPROVEN"
    assert "缺乏经证明的1:1代理实现与资金池背书" in order_eval.conversion_reason


def test_native_distinct_from_erc20():
    """Verifies that Native ETH address(0) is fundamentally treated differently from normal ERC20."""
    ev_native = {
        "record_index": 99,
        "order_hash": "0xddd",
        "has_capture": True,
        "input_token": "0x111",
        "output_token": NATIVE_ADDRESS,
        "candidate_pools_count": 1,
        "best_raw_amm_output": 1000,
        "raw_amm_remaining": 500,
        "native_bridge_status": "NONE"
    }
    scenarios = {"MIN": 194115}
    eval_nat = evaluate_order_frontier(ev_native, DEFAULT_SAMEHEAD_BASE_FEE_WEI, scenarios)
    assert eval_nat.is_native_output
    assert eval_nat.gas_conversion_capability == "SUPPORTED_NATIVE_OR_WETH_1TO1"


# =============================================================================
# 5. Blocking Flags & Nonce Retention Tests
# =============================================================================

def test_multiple_outputs_scenario():
    """Verifies handling of multiple outputs scenario where any unsupported token triggers UNKNOWN conversion."""
    ev_multi = {
        "record_index": 55,
        "order_hash": "0xmulti",
        "has_capture": True,
        "input_token": "0x111",
        "output_token": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        "candidate_pools_count": 2,
        "best_raw_amm_output": 5000000,
        "raw_amm_remaining": -1000000,
        "outputs": [
            {"token": "0x5fc5360d0400a0fd4f2af552add042d716f1d168", "amount": 3000000},
            {"token": "0x98096d17e57c6b7381eb0927df4e741002eeea6e", "amount": 2000000}
        ]
    }
    scenarios = {"MIN": 194115}
    order_eval = evaluate_order_frontier(ev_multi, DEFAULT_SAMEHEAD_BASE_FEE_WEI, scenarios)

    assert order_eval.has_exact_supported_quote
    assert order_eval.gas_conversion_capability == "UNKNOWN_NO_EXECUTABLE_NATIVE_CONVERSION_QUOTE"
    assert "无法折算，原因是" in order_eval.conversion_reason


def test_partial_nonce_and_blocking_flags_retained():
    """Verifies all blocking flags (nonce, expiry, exclusivity, allowance) are retained."""
    ev = {
        "record_index": 14,
        "order_hash": "0xeee",
        "has_capture": True,
        "input_token": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        "output_token": "0xec262a7511458e0be0974cf9d924d51b32bb9824",
        "candidate_pools_count": 4,
        "best_raw_amm_output": 25194419739296673373,
        "raw_amm_remaining": -205130891740277350,
        "nonce_status": "ALREADY_FILLED_OR_CANCELLED",
        "is_expired": False,
        "is_exclusive_blocked": True,
        "balance_sufficient": False,
        "allowance_sufficient": True,
        "fill_corroborated_by_logs": True,
        "has_unsupported_curved_input": False,
        "disqualification_reasons": ["NONCE_USED", "BALANCE_INSUFFICIENT"]
    }
    scenarios = {"MIN": 194115}
    order_eval = evaluate_order_frontier(ev, DEFAULT_SAMEHEAD_BASE_FEE_WEI, scenarios)

    assert order_eval.blocking_flags["nonce_status"] == "ALREADY_FILLED_OR_CANCELLED"
    assert order_eval.blocking_flags["is_exclusive_blocked"] is True
    assert order_eval.blocking_flags["balance_sufficient"] is False
    assert order_eval.blocking_flags["fill_corroborated_by_logs"] is True
    assert "NONCE_USED" in order_eval.blocking_flags["disqualification_reasons"]


# =============================================================================
# 6. Gas Exact Fee Pure Integer Scenarios
# =============================================================================

def test_gas_exact_fee_pure_integer_extreme():
    """Verifies pure integer arithmetic under extreme values without precision loss."""
    raw_rem = 10**24  # 1,000,000 ETH
    base_fee = 50 * 10**9  # 50 Gwei
    priority_fee = 2 * 10**9  # 2 Gwei
    eff_price = compute_effective_gas_price(base_fee, priority_fee)
    assert eff_price == 52 * 10**9

    gas_units = 2100000
    gas_fee = compute_gas_fee_wei(gas_units, eff_price)
    assert gas_fee == 2100000 * 52000000000
    assert isinstance(gas_fee, int)

    net_margin = compute_net_margin_wei(raw_rem, gas_fee)
    assert net_margin == 10**24 - (2100000 * 52000000000)
    assert isinstance(net_margin, int)

    be_units = compute_break_even_gas_units(raw_rem, eff_price)
    assert be_units == 10**24 // 52000000000
    assert isinstance(be_units, int)


# =============================================================================
# 7. Source/Runtime Equivalence Gap Verification
# =============================================================================

def test_source_runtime_equivalence_gaps_explicit():
    """Verifies explicit assertion that callback research prototype has NO measured gas."""
    rec_chk = REAL_CENSUS_DIR / "T009_uniswapx_primary_receipt_check.json"
    reconcile_report = reconcile_competitor_receipts(rec_chk)
    assert reconcile_report.our_callback_measured_gas is None
    assert reconcile_report.callback_gas_status == "ABSTRACT_PROTOTYPE_HAS_NO_MEASURED_GAS"


# =============================================================================
# 8. Competitor 10 Receipts Gas Reconciliation & Settlement Clarification
# =============================================================================

def test_competitor_10_receipts_independent_reconcile():
    """
    Reconciles competitor 10 receipts from real evidence:
    - Min=194115, Median=684708, Max=1915318, Spread=1721203.
    - Product sum == 144555121310000 wei, Diff == 0 wei.
    """
    rec_chk = REAL_CENSUS_DIR / "T009_uniswapx_primary_receipt_check.json"
    reconcile_report = reconcile_competitor_receipts(rec_chk)

    assert reconcile_report.total_receipts == 10
    assert reconcile_report.gas_used_min == COMPETITOR_GAS_MIN
    assert reconcile_report.gas_used_median == COMPETITOR_GAS_MEDIAN
    assert reconcile_report.gas_used_max == COMPETITOR_GAS_MAX
    assert reconcile_report.gas_used_spread == COMPETITOR_GAS_SPREAD
    assert reconcile_report.gas_product_sum_wei == HISTORICAL_10_RECEIPT_GAS_PRODUCT_SUM
    assert reconcile_report.gas_product_diff_wei == 0
    assert reconcile_report.reconciliation_matched is True


def test_historical_3_native_settlement_sum_not_gas_pnl():
    """
    Verifies that the sum of 3 historical native outputs equals 11334834766300761234 wei,
    and explicitly asserts it is settlement amount, NOT gas/PNL.
    """
    rec_chk = REAL_CENSUS_DIR / "T009_uniswapx_primary_receipt_check.json"
    reconcile_report = reconcile_competitor_receipts(rec_chk)

    assert reconcile_report.native_receipts_count == 3
    assert reconcile_report.native_settlement_sum_wei == HISTORICAL_3_NATIVE_SETTLEMENT_SUM
    assert reconcile_report.native_settlement_diff_wei == 0
    assert reconcile_report.native_settlement_matched is True
    assert "settlement amount" in reconcile_report.settlement_nature_clarification
    assert "绝非执行者Filler消耗的Gas成本或利润PNL" in reconcile_report.settlement_nature_clarification


# =============================================================================
# 9. End-to-End Analysis & Artifacts Integrity Match
# =============================================================================

def test_full_pipeline_artifacts_and_dynamic_verdicts(tmp_path):
    """Executes full analysis against real census data and verifies output files match dynamic verdicts."""
    out_dir = tmp_path / "T009_uniswapxgasfrontier"
    rep, grid, rec, delivery = run_gas_frontier_analysis(REAL_CENSUS_DIR, out_dir)

    assert delivery["status"] == "COMPLETED"
    assert delivery["evidence_verified"] is True
    assert delivery["competitor_reconciled"] is True
    assert delivery["negative_verdict_accepted"] is True

    # Check artifacts exist on disk
    for art_name in delivery["artifacts_delivered"]:
        art_path = out_dir / art_name
        assert art_path.exists(), f"Artifact {art_name} not found"
        data = json.loads(art_path.read_text())
        assert isinstance(data, dict)

    # Dynamic verdict check: zero hardcoded sentences, negative conclusion unvarnished
    verdict_sentences = rep["overall_verdicts"]["verdict_sentences"]
    assert len(verdict_sentences) >= 4
    assert any("凭据完整性与竞品对账" in s for s in verdict_sentences)
    assert any("历史结算口径澄清" in s for s in verdict_sentences)
    assert any("前向样本报价与代币边界" in s for s in verdict_sentences)
    assert any("经济盈亏平衡前沿测算" in s for s in verdict_sentences)
    assert any("不予粉饰" in s for s in verdict_sentences)
