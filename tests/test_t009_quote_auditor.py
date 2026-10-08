"""Tests for T009 independent integer quote and profitability auditor (Attempt 2).

Strictly validates:
1. Intermediate row flip detection (per-row independent audit; intermediate change changes verdict).
2. Native token same output unit integer subtraction without fabricated oracle requirement.
3. Sentinel missing quote (quote=0 on wrapper missing tagged Unknown, not endogenous 0 quote).
4. Temporal state ledger (evaluated for N blocks then rejected for nonce_used; no blanket rejection).
5. Distinct cost currency vs output token (quote and required share output currency; gas vs output distinct).
6. Scalar residual verified vs AMM pool math unproven (unmeasured gas is Unknown, not unviable).
7. Pure integer math correctness.
8. Full end-to-end integration and reconciliation against actual 53 evaluation records.
"""
from __future__ import annotations

import json
from pathlib import Path
import pytest

from tools.chain_census.t009_quote_auditor import (
    QuoteAuditor,
    compute_swap_step_integer,
    get_amount0_delta,
    get_amount1_delta,
    mul_div,
    mul_div_rounding_up,
    normalize_address,
)


def test_independent_integer_math_pure_and_exact():
    """Verify independent pure integer math against known Uniswap V3 values."""
    a = 1000
    b = 300
    denom = 7
    assert mul_div(a, b, denom) == 42857
    assert mul_div_rounding_up(a, b, denom) == 42858

    with pytest.raises(ZeroDivisionError):
        mul_div(a, b, 0)
    with pytest.raises(ZeroDivisionError):
        mul_div_rounding_up(a, b, 0)

    sqrt_p = 79228162514264337593543950336
    target_p = 79228162514264337593543950336 * 2
    liquidity = 10**18

    delta1_down = get_amount1_delta(sqrt_p, target_p, liquidity, round_up=False)
    delta1_up = get_amount1_delta(sqrt_p, target_p, liquidity, round_up=True)
    assert delta1_down > 0
    assert delta1_up >= delta1_down

    next_p, in_used, out_amt, fee = compute_swap_step_integer(
        sqrt_ratio_current=sqrt_p,
        sqrt_ratio_target=target_p,
        liquidity=liquidity,
        amount_remaining=10**15,
        fee_pips=3000,
    )
    assert in_used > 0
    assert out_amt > 0
    assert fee > 0
    assert isinstance(next_p, int)
    assert isinstance(in_used, int)
    assert isinstance(out_amt, int)
    assert isinstance(fee, int)


def test_intermediate_row_flip(tmp_path: Path):
    """Verify that every evaluation row is audited independently and intermediate flips change the verdict.

    Row 0: negative spread (-100)
    Row 1: Dutch decay causes required to drop, flipping spread to positive (+50)
    Row 2: further Dutch decay, positive spread (+100)
    Auditor must detect the flip and NOT let e0 dictate the entire order's verdict.
    """
    eval_file = tmp_path / "evaluations.jsonl"
    api_file = tmp_path / "api_poll.jsonl"

    oh = "0xfliporder0000000000000000000000000000000000000000000000000000000001"
    rows = [
        {
            "order_hash": oh,
            "block_number": 83477100,
            "block_hash": "0xblk100",
            "input_token": "0x1111111111111111111111111111111111111111",
            "output_token": "0x2222222222222222222222222222222222222222",
            "required_output_raw": 1000,
            "best_quote_out_raw": 900,
            "route_used": "TWO_HOP",
            "gas_status": "GAS_UNMEASURED",
        },
        {
            "order_hash": oh,
            "block_number": 83477101,
            "block_hash": "0xblk101",
            "input_token": "0x1111111111111111111111111111111111111111",
            "output_token": "0x2222222222222222222222222222222222222222",
            "required_output_raw": 850,  # Decayed!
            "best_quote_out_raw": 900,
            "route_used": "TWO_HOP",
            "gas_status": "GAS_UNMEASURED",
        },
        {
            "order_hash": oh,
            "block_number": 83477102,
            "block_hash": "0xblk102",
            "input_token": "0x1111111111111111111111111111111111111111",
            "output_token": "0x2222222222222222222222222222222222222222",
            "required_output_raw": 800,  # Further Decayed!
            "best_quote_out_raw": 900,
            "route_used": "TWO_HOP",
            "gas_status": "GAS_UNMEASURED",
        },
    ]
    eval_file.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    api_file.write_text(json.dumps({"metadata": {"order_summaries": [{"order_hash": oh}]}}) + "\n")

    auditor = QuoteAuditor(eval_path=eval_file, api_poll_path=api_file)
    auditor.load_inputs()
    auditor.audit_all_evaluated_rows()
    auditor.build_temporal_ledgers()
    summary = auditor.generate_summary()

    # All 3 rows audited independently
    assert len(auditor.evaluated_rows) == 3
    r0 = auditor.evaluated_rows[0]
    r1 = auditor.evaluated_rows[1]
    r2 = auditor.evaluated_rows[2]

    assert r0.scalar_residual_raw == -100
    assert r0.is_gross_positive is False

    assert r1.scalar_residual_raw == 50
    assert r1.is_gross_positive is True

    assert r2.scalar_residual_raw == 100
    assert r2.is_gross_positive is True

    # Intermediate flip successfully detected
    assert summary.intermediate_row_flip_detected is True
    assert "发生判据翻转" in summary.intermediate_row_flip_details
    assert summary.eval_rows_gross_positive_count == 2
    assert summary.eval_rows_negative_spread_count == 1


def test_native_same_output_unit(tmp_path: Path):
    """Verify that native token output quote and required are both native wei and can be subtracted directly."""
    eval_file = tmp_path / "evaluations.jsonl"
    api_file = tmp_path / "api_poll.jsonl"

    oh = "0xnativeorder000000000000000000000000000000000000000000000000000002"
    # Both quote and required in native wei
    eval_data = {
        "order_hash": oh,
        "block_number": 83477200,
        "block_hash": "0xblk200",
        "input_token": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",  # USDC
        "output_token": "0x0000000000000000000000000000000000000000",  # Native ETH
        "required_output_raw": 200000000000000000,  # 0.20 ETH in wei
        "best_quote_out_raw": 210000000000000000,   # 0.21 ETH in wei
        "route_used": "SINGLE_HOP",
        "gas_status": "GAS_UNMEASURED",
    }
    eval_file.write_text(json.dumps(eval_data) + "\n")
    api_file.write_text(json.dumps({"metadata": {"order_summaries": [{"order_hash": oh}]}}) + "\n")

    auditor = QuoteAuditor(eval_path=eval_file, api_poll_path=api_file)
    auditor.load_inputs()
    auditor.audit_all_evaluated_rows()
    auditor.build_temporal_ledgers()
    summary = auditor.generate_summary()

    row = auditor.evaluated_rows[0]
    assert row.is_native_output is True
    # Can be subtracted directly because both are in native output wei units
    assert row.scalar_residual_raw == 10000000000000000  # +0.01 ETH in wei
    assert row.is_gross_positive is True
    assert "+10000000000000000 (+5.00%)" in row.scalar_residual_pct_str
    assert "SAME_CURRENCY_NATIVE_WEI_DIRECT_INTEGER_SUBTRACTION" == row.currency_match_status
    # Does NOT fabricate oracle conversion requirement
    assert "CANNOT_CONVERT" not in row.scalar_residual_pct_str


def test_sentinel_quote_missing_unknown(tmp_path: Path):
    """Verify that quote=0 due to NATIVE_WRAPPER_MISSING_PROOF is tagged as a sentinel missing value (Unknown)."""
    eval_file = tmp_path / "evaluations.jsonl"
    api_file = tmp_path / "api_poll.jsonl"

    oh = "0xsentinelorder0000000000000000000000000000000000000000000000000003"
    eval_data = {
        "order_hash": oh,
        "block_number": 83477300,
        "block_hash": "0xblk300",
        "input_token": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        "output_token": "0x0000000000000000000000000000000000000000",
        "required_output_raw": 207539262052904860,
        "best_quote_out_raw": 0,
        "typed_failure_reason": "NATIVE_WRAPPER_MISSING_PROOF",
        "gas_status": "GAS_UNMEASURED",
    }
    eval_file.write_text(json.dumps(eval_data) + "\n")
    api_file.write_text(json.dumps({"metadata": {"order_summaries": [{"order_hash": oh}]}}) + "\n")

    auditor = QuoteAuditor(eval_path=eval_file, api_poll_path=api_file)
    auditor.load_inputs()
    auditor.audit_all_evaluated_rows()
    auditor.build_temporal_ledgers()
    summary = auditor.generate_summary()

    row = auditor.evaluated_rows[0]
    assert row.is_quote_sentinel_missing is True
    assert row.scalar_residual_raw is None
    assert row.is_gross_positive is False
    assert "哨兵值" in row.scalar_residual_pct_str
    assert "无法折算" in row.scalar_residual_pct_str
    assert summary.eval_rows_sentinel_quote_missing_count == 1


def test_eval_then_reject_temporal_ledger(tmp_path: Path):
    """Verify that an order evaluated across blocks and subsequently rejected is preserved in the temporal ledger."""
    eval_file = tmp_path / "evaluations.jsonl"
    api_file = tmp_path / "api_poll.jsonl"
    stdout_file = tmp_path / "commands.stdout.log"

    oh = "0xevalthenreject0000000000000000000000000000000000000000000000000004"

    # 3 evaluations between block 83477389 and 83477391
    eval_lines = [
        json.dumps({
            "order_hash": oh,
            "block_number": 83477389 + i,
            "evaluation_node_epoch": 1791479290.0 + i * 0.1,
            "input_token": "0x1111",
            "output_token": "0x2222",
            "required_output_raw": 1000,
            "best_quote_out_raw": 950,
            "gas_status": "GAS_UNMEASURED",
        })
        for i in range(3)
    ]
    eval_file.write_text("\n".join(eval_lines) + "\n")

    api_file.write_text(json.dumps({"metadata": {"order_summaries": [{"order_hash": oh}]}}) + "\n")

    # 2 rejections at block 83477418 and 83477428
    rej_lines = [
        json.dumps({
            "type": "order_rejected",
            "order_hash": oh,
            "block_number": 83477418,
            "api_response_epoch": 1791479293.38,
            "reason": "NONCE_ALREADY_USED",
        }),
        json.dumps({
            "type": "order_rejected",
            "order_hash": oh,
            "block_number": 83477428,
            "api_response_epoch": 1791479294.38,
            "reason": "NONCE_ALREADY_USED",
        }),
    ]
    stdout_file.write_text("\n".join(rej_lines) + "\n")

    auditor = QuoteAuditor(
        eval_path=eval_file,
        api_poll_path=api_file,
        stdout_log_path=stdout_file,
    )
    auditor.load_inputs()
    auditor.audit_all_evaluated_rows()
    auditor.build_temporal_ledgers()
    summary = auditor.generate_summary()

    ledger = auditor.temporal_ledgers[oh]
    assert ledger.admission_lifecycle_status == "EVALUATED_THEN_REJECTED_NONCE_USED"
    assert ledger.eval_count == 3
    assert ledger.eval_blocks_min == 83477389
    assert ledger.eval_blocks_max == 83477391
    assert ledger.rejection_count == 2
    assert ledger.rejection_blocks_min == 83477418
    assert ledger.rejection_blocks_max == 83477428
    assert "严禁全局定性为'仅拒入从未评估'" in ledger.lifecycle_narrative
    assert ledger.chain_event_proof_status == "UNKNOWN_NO_CHAIN_RECEIPT_OR_CANCEL_EVENT_LOGGED"


def test_distinct_cost_currency_vs_output(tmp_path: Path):
    """Verify that quote and required share output currency, while gas cost is unmeasured/unconverted."""
    eval_file = tmp_path / "evaluations.jsonl"
    api_file = tmp_path / "api_poll.jsonl"

    oh = "0xcostcurrency00000000000000000000000000000000000000000000000000005"
    eval_data = {
        "order_hash": oh,
        "block_number": 83477400,
        "input_token": "0x39dbed3a2bd333467115de45665cc57f813c4571",
        "output_token": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",  # USDC units
        "required_output_raw": 1000000,
        "best_quote_out_raw": 1050000,  # Gross +50000 USDC
        "gas_status": "GAS_UNMEASURED",
        "proven_gas_cost_wei": None,
        "can_claim_net_positive": False,
    }
    eval_file.write_text(json.dumps(eval_data) + "\n")
    api_file.write_text(json.dumps({"metadata": {"order_summaries": [{"order_hash": oh}]}}) + "\n")

    auditor = QuoteAuditor(eval_path=eval_file, api_poll_path=api_file)
    auditor.load_inputs()
    auditor.audit_all_evaluated_rows()
    auditor.build_temporal_ledgers()
    summary = auditor.generate_summary()

    row = auditor.evaluated_rows[0]
    # Quote and required are both in USDC output units
    assert row.scalar_residual_raw == 50000
    assert row.is_gross_positive is True
    # Gas is unmeasured, net profit is strictly UNKNOWN
    assert row.gas_status == "GAS_UNMEASURED"
    assert row.net_profit_status == "UNKNOWN_GAS_UNMEASURED_NOT_UNVIABLE"
    assert row.can_claim_net_positive is False
    assert summary.zero_gas_assumption_prohibited_adherence is True


def test_scalar_residual_vs_amm_pool_math_unproven(tmp_path: Path):
    """Verify that scalar residual is verified while AMM pool math is tagged UNPROVEN due to missing proofs."""
    eval_file = tmp_path / "evaluations.jsonl"
    api_file = tmp_path / "api_poll.jsonl"

    oh = "0xammmath0000000000000000000000000000000000000000000000000000000006"
    eval_data = {
        "order_hash": oh,
        "block_number": 83477500,
        "input_token": "0x1111",
        "output_token": "0x2222",
        "required_output_raw": 5000,
        "best_quote_out_raw": 4800,
        "route_used": "TWO_HOP",
        "gas_status": "GAS_UNMEASURED",
    }
    eval_file.write_text(json.dumps(eval_data) + "\n")
    api_file.write_text(json.dumps({"metadata": {"order_summaries": [{"order_hash": oh}]}}) + "\n")

    auditor = QuoteAuditor(eval_path=eval_file, api_poll_path=api_file)
    auditor.load_inputs()
    auditor.audit_all_evaluated_rows()
    auditor.build_temporal_ledgers()
    summary = auditor.generate_summary()

    row = auditor.evaluated_rows[0]
    assert row.scalar_residual_raw == -200
    assert row.amm_quote_replication_status == "SCALAR_RESIDUAL_AUDITED_AMM_MATH_UNPROVEN"
    assert "缺原始链上池状态" in row.amm_quote_replication_note
    assert summary.amm_pool_math_verification_status == "UNPROVEN_DUE_TO_MISSING_POOL_STATE_AND_RAW_SIG"
    # Gas unmeasured is UNKNOWN, not unviable
    assert "UNKNOWN_NOT_UNVIABLE" in summary.dynamic_verdict_summary


def test_sample_degeneracy_and_dynamic_verdict_assembly(tmp_path: Path):
    """Verify that sample size n < 5 unique evaluated orders is tagged DEGENERATE and verdict is dynamic."""
    eval_file = tmp_path / "evaluations.jsonl"
    api_file = tmp_path / "api_poll.jsonl"

    eval_lines = [
        json.dumps({
            "order_hash": f"0xorder_{i}",
            "block_number": 83477000 + i,
            "input_token": "0x1111",
            "output_token": "0x2222",
            "required_output_raw": 100,
            "best_quote_out_raw": 90,
            "gas_status": "GAS_UNMEASURED",
            "can_claim_net_positive": False,
        })
        for i in range(2)
    ]
    eval_file.write_text("\n".join(eval_lines) + "\n")

    api_lines = [
        json.dumps({"metadata": {"order_summaries": [{"order_hash": f"0xorder_{i}"}]}})
        for i in range(2)
    ]
    api_file.write_text("\n".join(api_lines) + "\n")

    auditor = QuoteAuditor(eval_path=eval_file, api_poll_path=api_file)
    auditor.load_inputs()
    auditor.audit_all_evaluated_rows()
    auditor.build_temporal_ledgers()
    summary = auditor.generate_summary()

    assert summary.sample_degeneracy_status == "DEGENERATE"
    assert "sample_status=DEGENERATE" in summary.dynamic_verdict_summary
    assert "eval_unique_orders_n=2" in summary.dynamic_verdict_summary


def test_full_real_evidence_integration_and_reconciliation():
    """Verify full end-to-end audit on actual local T009 evidence artifacts with 53 independent evaluations."""
    b_root = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_shadowfill")
    eval_file = b_root / "inputcapture_attempt2/collector_evidence/evaluations.jsonl"
    api_file = b_root / "inputcapture_attempt2/collector_evidence/api_poll_evidence.jsonl"
    summary_file = b_root / "runningmonitor_attempt1/summary.json"
    stdout_file = b_root / "runningmonitor_attempt1/commands.stdout.log"

    assert eval_file.exists(), f"Real eval file must exist: {eval_file}"
    assert api_file.exists(), f"Real API poll file must exist: {api_file}"

    auditor = QuoteAuditor(
        eval_path=eval_file,
        api_poll_path=api_file,
        summary_path=summary_file,
        stdout_log_path=stdout_file,
    )
    auditor.load_inputs()
    auditor.audit_all_evaluated_rows()
    auditor.build_temporal_ledgers()
    summary = auditor.generate_summary()

    # Exact facts verification across all 53 rows
    assert summary.total_raw_evaluations == 53
    assert len(auditor.evaluated_rows) == 53
    assert summary.total_raw_api_polls == 295
    assert summary.total_unique_api_orders == 4
    assert summary.total_unique_eval_orders == 2
    assert summary.sample_degeneracy_status == "DEGENERATE"

    # Row-level exact facts
    assert summary.eval_rows_gross_positive_count == 0
    assert summary.eval_rows_negative_spread_count == 35  # All 35 rows of Order B are -376396892
    assert summary.eval_rows_sentinel_quote_missing_count == 18  # All 18 rows of Order A are sentinel 0 (Unknown)
    assert summary.eval_rows_gas_unmeasured_count == 53
    assert summary.eval_rows_net_claimable_count == 0

    # Strict prohibitions adherence
    assert summary.zero_gas_assumption_prohibited_adherence is True
    assert summary.competitor_tx_gas_borrowing_prohibited_adherence is True
    assert summary.native_token_same_unit_handled_correctly is True
    assert summary.deployment_recommendation_prohibited_adherence is True

    # Temporal Ledger Check: Order A (0x3d08...)
    oh_a = "0x3d0876be7391a8524517d9b3b591604c626f325534c856305e92806426127f62"
    assert oh_a in auditor.temporal_ledgers
    ledger_a = auditor.temporal_ledgers[oh_a]
    assert ledger_a.eval_count == 18
    assert ledger_a.eval_blocks_min == 83477389
    assert ledger_a.eval_blocks_max == 83477406
    assert ledger_a.rejection_count == 22
    assert ledger_a.rejection_blocks_min == 83477418
    assert ledger_a.rejection_blocks_max == 83477507
    assert ledger_a.admission_lifecycle_status == "EVALUATED_THEN_REJECTED_NONCE_USED"

    # Temporal Ledger Check: Order B (0xd67a...)
    oh_b = "0xd67a01bc47c0a3fd0b4945616595fce37812a2fab0e86e165558677a002561ff"
    assert oh_b in auditor.temporal_ledgers
    ledger_b = auditor.temporal_ledgers[oh_b]
    assert ledger_b.eval_count == 35
    assert ledger_b.eval_blocks_min == 83477477
    assert ledger_b.eval_blocks_max == 83477511
    assert ledger_b.rejection_count == 0
    assert ledger_b.admission_lifecycle_status == "ADMITTED_AND_EVALUATED"

    # Temporal Ledger Check: Rejected before eval orders
    oh_rej1 = "0xba683022ec145401681fff93fd053dc74154238e228cf2572ac773b6fdb26245"
    oh_rej2 = "0x00a823e63f20e11cc43132ac7ae26e352da606981f3de7dbb3bef5df49bf9fce"
    assert auditor.temporal_ledgers[oh_rej1].admission_lifecycle_status == "REJECTED_BEFORE_EVALUATION"
    assert auditor.temporal_ledgers[oh_rej2].admission_lifecycle_status == "REJECTED_BEFORE_EVALUATION"
