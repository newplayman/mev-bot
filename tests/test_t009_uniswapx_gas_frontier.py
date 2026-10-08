"""
tests/test_t009_uniswapx_gas_frontier.py

Pure unit tests for T009 UniswapX Pure Integer Gas Break-Even Frontier Analysis.
Adheres strictly to user rules:
- Unattended foreground only, offline only, no RPC/network.
- Mutation tests covering:
  1) ERC20 scale cannot be subtracted from gas wei (net grid None, DEGENERATE, claimcurrency_unknown).
  2) Missing proof tag / unproven proxy backing cannot be defaulted to supported.
  3) Wrong hash sequence or tampered capture SHA detected as UNKNOWN_INTEGRITY_MISMATCH.
  4) Per-order fees variation verified from respective samehead headers (no global fallback).
  5) Missing fee header strictly results in UNKNOWN_MISSING_HEADER_BASE_FEE.
  6) Even median 10 receipts mathematically defined as Fraction average of lower and upper medians.
  7) None quote (raw_amm_remaining is None) strictly NOT consumed.
  8) Pure integer arithmetic without clipping loss 0 on attested native/WETH.
  9) Independent reconcile: 144555121310000 wei competitor gas product (diff 0),
     11334834766300761234 wei native settlement sum is settlement NOT gas/PNL (diff 0).
  10) Full pipeline and artifacts verification with frozen raw byte reproduction.
"""

from dataclasses import asdict
from fractions import Fraction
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
    WETH_PROOF_ATTESTED_HEAD_HASH,
    HISTORICAL_3_NATIVE_SETTLEMENT_SUM,
    HISTORICAL_10_RECEIPT_GAS_PRODUCT_SUM,
    COMPETITOR_GAS_MIN,
    COMPETITOR_GAS_LOWER_MEDIAN,
    COMPETITOR_GAS_UPPER_MEDIAN,
    COMPETITOR_GAS_EXACT_MEDIAN,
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
# 1. Evidence Freeze & Tamper/Wrong Hash Detection Tests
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

    # Scenario B: Wrong order hash sequence mismatch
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
# 2. ERC20 Scale Cannot Subtract Gas Wei (Net Grid DEGENERATE)
# =============================================================================

def test_erc20_scale_cannot_subtract_gas_wei():
    """
    Verifies that for ordinary ERC20 tokens:
    - raw_amm_remaining CANNOT subtract gas_fee in wei.
    - sensitivity_grid is None and labeled DEGENERATE.
    - break_even_gas_units_floor is None.
    - claimcurrency_unknown is True.
    - raw token remainder is retained in original currency units.
    """
    ev_erc20 = {
        "record_index": 1,
        "order_hash": "0x94bd7a4c00000000000000000000000000000000000000000000000000000000",
        "has_capture": True,
        "head_hash": "0xbe94f5af181d7a7a8f3d0b477149bd577d9eeaef1eff1f0d577e50f3f3fbc033",
        "input_token": "0x117cc2133c37b721f49de2a7a74833232b3b4c0c",
        "output_token": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",  # ERC20
        "candidate_pools_count": 3,
        "best_raw_amm_output": 7756398649,
        "raw_amm_remaining": -20365456,
        "native_bridge_status": "NOT_NATIVE"
    }
    cap_line = {
        "order_hash": ev_erc20["order_hash"],
        "capture": {
            "header_capture": {
                "response": {
                    "result": {
                        "baseFeePerGas": "0x1312d00",  # 20,000,000 wei
                        "hash": ev_erc20["head_hash"]
                    }
                }
            }
        }
    }
    scenarios = {"MIN": 194115}
    order_eval = evaluate_order_frontier(ev_erc20, cap_line, scenarios)

    assert order_eval.has_exact_supported_quote is True
    assert order_eval.can_convert_to_native_wei is False
    assert order_eval.claimcurrency_unknown is True
    assert order_eval.gas_conversion_capability == "UNKNOWN_NO_EXECUTABLE_NATIVE_CONVERSION_QUOTE"
    assert "无法折算，原因是产出代币" in order_eval.conversion_reason

    # Critical assertions: NO net grid, NO break-even gas units, NO subtraction with gas wei!
    assert order_eval.sensitivity_grid is None
    assert order_eval.break_even_gas_units_floor is None
    assert order_eval.is_break_even_viable is False
    assert "TOKEN_CONVERSION_UNKNOWN_DEGENERATE_EXCLUDED_FROM_NET_GRID" in str(order_eval.grid_degeneracy_reason)
    assert order_eval.raw_token_remainder_currency == "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    assert order_eval.raw_amm_remaining == -20365456


# =============================================================================
# 3. Missing Proof Tag / Unproven Proxy Backing Tests
# =============================================================================

def test_missing_proof_tag_unproven_native():
    """Verifies Native output marked CONDITIONAL_GEOMETRY_ONLY cannot be defaulted to supported."""
    ev_native_unproven = {
        "record_index": 0,
        "order_hash": "0x7c9055c300000000000000000000000000000000000000000000000000000000",
        "has_capture": False,
        "head_hash": None,
        "input_token": "0xaa07a0e9",
        "output_token": NATIVE_ADDRESS,
        "candidate_pools_count": 0,
        "best_raw_amm_output": 0,
        "raw_amm_remaining": None,
        "native_bridge_status": "CONDITIONAL_GEOMETRY_ONLY"
    }
    scenarios = {"MIN": 194115}
    order_eval = evaluate_order_frontier(ev_native_unproven, None, scenarios)

    assert order_eval.is_native_output is True
    assert order_eval.can_convert_to_native_wei is False
    assert order_eval.claimcurrency_unknown is True
    assert order_eval.gas_conversion_capability == "CONDITIONAL_NATIVE_BACKING_UNPROVEN"
    assert order_eval.has_exact_supported_quote is False
    assert order_eval.sensitivity_grid is None


def test_weth_head_hash_mismatch_unproven():
    """Verifies WETH output with mismatched or unproven head hash cannot be defaulted to supported."""
    ev_weth = {
        "record_index": 10,
        "order_hash": "0xdeadbeef00000000000000000000000000000000000000000000000000000000",
        "has_capture": True,
        "head_hash": "0xwrongheadhash99999999999999999999999999999999999999999999999999",
        "input_token": "0x111",
        "output_token": AEWETH_PROXY_ADDRESS,
        "candidate_pools_count": 2,
        "best_raw_amm_output": 1000000000,
        "raw_amm_remaining": 500000000,
        "native_bridge_status": "NOT_NATIVE"
    }
    cap_line = {
        "order_hash": ev_weth["order_hash"],
        "capture": {
            "header_capture": {
                "response": {
                    "result": {
                        "baseFeePerGas": "0x1312d00",
                        "hash": ev_weth["head_hash"]
                    }
                }
            }
        }
    }
    weth_proof = {
        "attested_head_hash": WETH_PROOF_ATTESTED_HEAD_HASH  # 0x4100496eb...
    }
    order_eval = evaluate_order_frontier(ev_weth, cap_line, {"MIN": 194115}, weth_proof)

    assert order_eval.is_weth_proxy_output is True
    assert order_eval.can_convert_to_native_wei is False
    assert order_eval.gas_conversion_capability == "UNKNOWN_WETH_PROOF_MISMATCH"
    assert order_eval.sensitivity_grid is None
    assert order_eval.break_even_gas_units_floor is None


# =============================================================================
# 4. Attested WETH 1:1 Matching Scenario (Pure Integer Arithmetic)
# =============================================================================

def test_attested_weth_samehead_computes_pure_integer_grid():
    """Verifies that when WETH proof strictly matches SAMEhead, pure integer gas grid is computed."""
    ev_weth_matched = {
        "record_index": 20,
        "order_hash": "0xmatched00000000000000000000000000000000000000000000000000000000",
        "has_capture": True,
        "head_hash": WETH_PROOF_ATTESTED_HEAD_HASH,
        "input_token": "0x111",
        "output_token": AEWETH_PROXY_ADDRESS,
        "candidate_pools_count": 2,
        "best_raw_amm_output": 5000000000000000000,
        "raw_amm_remaining": -50000000000000000,  # -0.05 ETH (negative)
        "native_bridge_status": "NOT_NATIVE"
    }
    cap_line = {
        "order_hash": ev_weth_matched["order_hash"],
        "capture": {
            "header_capture": {
                "response": {
                    "result": {
                        "baseFeePerGas": "0x1312d00",  # 20,000,000 wei
                        "hash": WETH_PROOF_ATTESTED_HEAD_HASH
                    }
                }
            }
        }
    }
    weth_proof = {"attested_head_hash": WETH_PROOF_ATTESTED_HEAD_HASH}
    order_eval = evaluate_order_frontier(ev_weth_matched, cap_line, {"MIN": 194115}, weth_proof)

    assert order_eval.can_convert_to_native_wei is True
    assert order_eval.claimcurrency_unknown is False
    assert order_eval.gas_conversion_capability == "SUPPORTED_WETH_SAMEHEAD_1TO1"
    assert order_eval.sensitivity_grid is not None
    assert len(order_eval.sensitivity_grid) == 4  # 4 priority fees

    # Pure integer floor division & negative margin retention (no clipping to 0)
    grid_0 = order_eval.sensitivity_grid[0]
    assert grid_0["priority_fee_wei"] == 0
    assert grid_0["effective_gas_price_wei"] == 20000000
    assert grid_0["gas_fee_wei"] == 194115 * 20000000
    assert grid_0["net_margin_wei"] == -50000000000000000 - (194115 * 20000000)
    assert grid_0["net_margin_wei"] < 0
    assert grid_0["break_even_gas_units_floor"] == -50000000000000000 // 20000000
    assert grid_0["break_even_gas_units_floor"] < 0


# =============================================================================
# 5. Per-Order Fees Variation & Missing Fee Tests
# =============================================================================

def test_per_order_fees_variation_no_global_fallback():
    """Verifies that each order extracts real distinct baseFee per capture header without global fallback."""
    ev_1 = {
        "order_hash": "0x111",
        "candidate_pools_count": 1,
        "best_raw_amm_output": 100,
        "raw_amm_remaining": -50,
        "output_token": NATIVE_ADDRESS,
        "native_bridge_status": "NONE"
    }
    cap_1 = {
        "capture": {
            "header_capture": {
                "response": {"result": {"baseFeePerGas": "0x1312d00"}}  # 20,000,000 wei
            }
        }
    }

    ev_2 = {
        "order_hash": "0x222",
        "candidate_pools_count": 1,
        "best_raw_amm_output": 100,
        "raw_amm_remaining": -50,
        "output_token": NATIVE_ADDRESS,
        "native_bridge_status": "NONE"
    }
    cap_2 = {
        "capture": {
            "header_capture": {
                "response": {"result": {"baseFeePerGas": "0x131d110"}}  # 20,042,000 wei
            }
        }
    }

    eval_1 = evaluate_order_frontier(ev_1, cap_1, {"MIN": 194115})
    eval_2 = evaluate_order_frontier(ev_2, cap_2, {"MIN": 194115})

    assert eval_1.samehead_base_fee_wei == 20000000
    assert eval_2.samehead_base_fee_wei == 20042000
    assert eval_1.samehead_base_fee_wei != eval_2.samehead_base_fee_wei


def test_missing_fee_header_strictly_unknown():
    """Verifies that missing header or missing baseFeePerGas is strictly marked UNKNOWN without fallback."""
    ev = {
        "order_hash": "0x333",
        "candidate_pools_count": 1,
        "best_raw_amm_output": 100,
        "raw_amm_remaining": 50,
        "output_token": NATIVE_ADDRESS,
        "native_bridge_status": "NONE"
    }
    cap_missing = {
        "capture": {
            "header_capture": {
                "response": {"result": None}
            }
        }
    }
    order_eval = evaluate_order_frontier(ev, cap_missing, {"MIN": 194115})
    assert order_eval.samehead_base_fee_wei is None
    assert order_eval.base_fee_status == "UNKNOWN_MISSING_HEADER_BASE_FEE"
    assert order_eval.sensitivity_grid is None
    assert "SAMEHEAD_BASE_FEE_MISSING_DEGENERATE" in str(order_eval.grid_degeneracy_reason)


# =============================================================================
# 6. None Quote (raw_amm_remaining is None) Strictly Not Consumed
# =============================================================================

def test_none_quote_strictly_not_consumed():
    """Verifies that orders with raw_amm_remaining=None are strictly not consumed."""
    ev_none = {
        "record_index": 5,
        "order_hash": "0x555",
        "candidate_pools_count": 0,
        "best_raw_amm_output": 0,
        "raw_amm_remaining": None,
        "output_token": "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    }
    order_eval = evaluate_order_frontier(ev_none, None, {"MIN": 194115})
    assert order_eval.has_exact_supported_quote is False
    assert order_eval.quote_status == "UNKNOWN_NO_EXACT_QUOTE"
    assert order_eval.raw_amm_remaining is None
    assert order_eval.sensitivity_grid is None
    assert order_eval.break_even_gas_units_floor is None


# =============================================================================
# 7. Even Median 10 Competitor Receipts Mathematically Reconciled
# =============================================================================

def test_competitor_even_median_fraction_average():
    """
    Verifies that competitor 10 receipts gasUsed median is defined as Fraction average:
    - Lower median (idx 4) = 581180
    - Upper median (idx 5) = 788236
    - Exact median = Fraction(581180 + 788236, 2) = 684708
    - Not a discrete single observation point.
    """
    rec_chk = REAL_CENSUS_DIR / "T009_uniswapx_primary_receipt_check.json"
    reconcile_report = reconcile_competitor_receipts(rec_chk)

    assert reconcile_report.total_receipts == 10
    assert reconcile_report.gas_used_min == COMPETITOR_GAS_MIN
    assert reconcile_report.gas_used_lower_median == COMPETITOR_GAS_LOWER_MEDIAN
    assert reconcile_report.gas_used_upper_median == COMPETITOR_GAS_UPPER_MEDIAN
    assert reconcile_report.gas_used_exact_median == COMPETITOR_GAS_EXACT_MEDIAN
    assert reconcile_report.gas_used_max == COMPETITOR_GAS_MAX
    assert reconcile_report.gas_used_spread == COMPETITOR_GAS_SPREAD

    # Independent check of Fraction average
    frac = Fraction(reconcile_report.gas_used_lower_median + reconcile_report.gas_used_upper_median, 2)
    assert frac == 684708
    assert "非原始序列中单一离散样本点" in reconcile_report.gas_used_exact_median_note


def test_independent_reconcile_products_and_settlement_clarification():
    """
    Verifies independent sum of gas product and clarifies settlement amount:
    - sum(gasUsed * effectiveGasPrice) == 144555121310000 wei (diff 0) is competitor gas.
    - Historical 3 native outputs sum == 11334834766300761234 wei is settlement amount, NOT gas/PNL.
    """
    rec_chk = REAL_CENSUS_DIR / "T009_uniswapx_primary_receipt_check.json"
    reconcile_report = reconcile_competitor_receipts(rec_chk)

    assert reconcile_report.gas_product_sum_wei == HISTORICAL_10_RECEIPT_GAS_PRODUCT_SUM
    assert reconcile_report.gas_product_diff_wei == 0
    assert reconcile_report.reconciliation_matched is True
    assert reconcile_report.our_callback_measured_gas is None
    assert reconcile_report.callback_gas_status == "ABSTRACT_PROTOTYPE_HAS_NO_MEASURED_GAS"

    assert reconcile_report.native_receipts_count == 3
    assert reconcile_report.native_settlement_sum_wei == HISTORICAL_3_NATIVE_SETTLEMENT_SUM
    assert reconcile_report.native_settlement_diff_wei == 0
    assert reconcile_report.native_settlement_matched is True
    assert "settlement amount" in reconcile_report.settlement_nature_clarification
    assert "绝非执行者Filler消耗的Gas成本或利润PNL" in reconcile_report.settlement_nature_clarification


# =============================================================================
# 8. Full Pipeline & Artifacts Verification
# =============================================================================

def test_full_pipeline_artifacts_and_dynamic_verdicts(tmp_path):
    """Executes full analysis against real census data and verifies output files match dynamic verdicts."""
    out_dir = tmp_path / "T009_uniswapxgasfrontier"
    rep, grid, rec, delivery = run_gas_frontier_analysis(REAL_CENSUS_DIR, out_dir)

    assert delivery["status"] == "COMPLETED"
    assert delivery["evidence_verified"] is True
    assert delivery["competitor_reconciled"] is True
    assert delivery["negative_verdict_accepted"] is True
    assert delivery["total_orders_evaluated"] == 33
    assert delivery["orders_with_exact_quote"] == 11
    assert delivery["orders_with_native_or_weth_conversion"] == 0
    assert delivery["orders_claimcurrency_unknown"] == 33
    assert delivery["break_even_viable_orders"] == 0

    # Check artifacts exist on disk including frozen raw bytes
    expected_artifacts = [
        "gas_frontier_report.json",
        "order_break_even_grid.json",
        "competitor_gas_reconcile.json",
        "worker_delivery.json",
        "eval_frozen_input.json",
        "captures_prefix_frozen.jsonl"
    ]
    for art_name in expected_artifacts:
        art_path = out_dir / art_name
        assert art_path.exists(), f"Artifact {art_name} not found"

    # Dynamic verdict check: zero hardcoded sentences, negative conclusion unvarnished
    verdict_sentences = rep["overall_verdicts"]["verdict_sentences"]
    assert len(verdict_sentences) >= 4
    assert any("凭据完整性与竞品对账" in s for s in verdict_sentences)
    assert any("历史结算口径与竞品中位数澄清" in s for s in verdict_sentences)
    assert any("前向样本报价与代币边界" in s for s in verdict_sentences)
    assert any("经济盈亏平衡前沿测算" in s for s in verdict_sentences)
    assert any("不予粉饰" in s for s in verdict_sentences)
