"""Tests for T009 independent integer quote and profitability auditor.

Strictly follows:
- No floating-point math deciding profitability.
- Explicit DEGENERATE flagging on small samples (n < 5).
- Strictly dynamic verdict string assembly.
- Unit currency mismatch isolation.
- Unmeasured gas prohibition against zero fee assumption.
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
    # Test mul_div and mul_div_rounding_up
    a = 1000
    b = 300
    denom = 7
    # 300000 // 7 = 42857, remainder 1
    assert mul_div(a, b, denom) == 42857
    assert mul_div_rounding_up(a, b, denom) == 42858

    with pytest.raises(ZeroDivisionError):
        mul_div(a, b, 0)
    with pytest.raises(ZeroDivisionError):
        mul_div_rounding_up(a, b, 0)

    # Test amount deltas
    sqrt_p = 79228162514264337593543950336  # 1.0 (Q96)
    target_p = 79228162514264337593543950336 * 2  # 2.0
    liquidity = 10**18

    # delta1 should be positive and exact
    delta1_down = get_amount1_delta(sqrt_p, target_p, liquidity, round_up=False)
    delta1_up = get_amount1_delta(sqrt_p, target_p, liquidity, round_up=True)
    assert delta1_down > 0
    assert delta1_up >= delta1_down

    # swap step integer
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


def test_native_wrapper_missing_and_currency_isolation(tmp_path: Path):
    """Verify that native token output without wrapper proof forces quote to 0 and blocks hard subtraction."""
    eval_file = tmp_path / "evaluations.jsonl"
    api_file = tmp_path / "api_poll.jsonl"

    eval_data = {
        "order_hash": "0x3d0876be7391a8524517d9b3b591604c626f325534c856305e92806426127f62",
        "block_number": 83477389,
        "input_token": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",  # USDC
        "output_token": "0x0000000000000000000000000000000000000000",  # Native ETH
        "required_output_raw": 207539262052904860,
        "best_quote_out_raw": 0,
        "gross_spread_raw": None,
        "is_gross_positive": False,
        "gas_status": "GAS_UNMEASURED",
        "can_claim_net_positive": False,
        "typed_failure_reason": "NATIVE_WRAPPER_MISSING_PROOF",
        "route_used": None,
    }
    eval_file.write_text(json.dumps(eval_data) + "\n")

    api_data = {
        "metadata": {
            "order_summaries": [
                {"order_hash": "0x3d0876be7391a8524517d9b3b591604c626f325534c856305e92806426127f62"}
            ]
        }
    }
    api_file.write_text(json.dumps(api_data) + "\n")

    auditor = QuoteAuditor(eval_path=eval_file, api_poll_path=api_file)
    auditor.load_inputs()
    auditor.audit_unique_orders()
    summary = auditor.generate_summary()

    order = auditor.unique_orders["0x3d0876be7391a8524517d9b3b591604c626f325534c856305e92806426127f62"]
    assert order.has_native_output is True
    assert order.best_quote_out_raw == 0
    assert order.is_gross_positive is False
    assert "CANNOT_CONVERT" in order.gross_spread_percent_str
    assert summary.different_currency_hard_subtraction_prohibited_adherence is True


def test_two_hop_negative_gross_spread_exact_calculation(tmp_path: Path):
    """Verify that two-hop quote below required output yields exact integer negative spread."""
    eval_file = tmp_path / "evaluations.jsonl"
    api_file = tmp_path / "api_poll.jsonl"

    # Order B: quote=16758363380, req=17134760272, delta=-376396892 (-2.20%)
    eval_data = {
        "order_hash": "0xd67a01bc47c0a3fd0b4945616595fce37812a2fab0e86e165558677a002561ff",
        "block_number": 83477477,
        "input_token": "0x39dbed3a2bd333467115de45665cc57f813c4571",
        "output_token": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        "required_output_raw": 17134760272,
        "best_quote_out_raw": 16758363380,
        "gross_spread_raw": -376396892,
        "is_gross_positive": False,
        "gas_status": "GAS_UNMEASURED",
        "can_claim_net_positive": False,
        "typed_failure_reason": None,
        "route_used": "TWO_HOP",
    }
    eval_file.write_text(json.dumps(eval_data) + "\n")

    api_data = {
        "metadata": {
            "order_summaries": [
                {"order_hash": "0xd67a01bc47c0a3fd0b4945616595fce37812a2fab0e86e165558677a002561ff"}
            ]
        }
    }
    api_file.write_text(json.dumps(api_data) + "\n")

    auditor = QuoteAuditor(eval_path=eval_file, api_poll_path=api_file)
    auditor.load_inputs()
    auditor.audit_unique_orders()
    summary = auditor.generate_summary()

    order = auditor.unique_orders["0xd67a01bc47c0a3fd0b4945616595fce37812a2fab0e86e165558677a002561ff"]
    assert order.route_used == "TWO_HOP"
    assert order.gross_spread_raw == -376396892
    assert order.is_gross_positive is False
    assert "-376396892 (-2.20%)" in order.gross_spread_percent_str
    assert order.can_claim_net_positive is False
    assert summary.total_gross_positive_orders == 0


def test_unmeasured_gas_prohibits_zero_fee_assumption(tmp_path: Path):
    """Verify that unmeasured gas strictly rejects claiming net positive profit."""
    eval_file = tmp_path / "evaluations.jsonl"
    api_file = tmp_path / "api_poll.jsonl"

    eval_data = {
        "order_hash": "0xmockpositiveorder111111111111111111111111111111111111111111111111",
        "block_number": 83477000,
        "input_token": "0x1111111111111111111111111111111111111111",
        "output_token": "0x2222222222222222222222222222222222222222",
        "required_output_raw": 1000,
        "best_quote_out_raw": 1200,  # Gross spread +200
        "gross_spread_raw": 200,
        "is_gross_positive": True,
        "gas_status": "GAS_UNMEASURED",
        "proven_gas_cost_wei": None,
        "can_claim_net_positive": False,  # Correctly rejected because gas unmeasured
        "typed_failure_reason": None,
        "route_used": "SINGLE_HOP",
    }
    eval_file.write_text(json.dumps(eval_data) + "\n")

    api_data = {
        "metadata": {
            "order_summaries": [
                {"order_hash": "0xmockpositiveorder111111111111111111111111111111111111111111111111"}
            ]
        }
    }
    api_file.write_text(json.dumps(api_data) + "\n")

    auditor = QuoteAuditor(eval_path=eval_file, api_poll_path=api_file)
    auditor.load_inputs()
    auditor.audit_unique_orders()
    summary = auditor.generate_summary()

    order = auditor.unique_orders["0xmockpositiveorder111111111111111111111111111111111111111111111111"]
    assert order.is_gross_positive is True
    assert order.can_claim_net_positive is False
    assert summary.zero_gas_assumption_prohibited_adherence is True


def test_sample_degeneracy_and_dynamic_verdict_assembly(tmp_path: Path):
    """Verify that sample size n < 5 is tagged DEGENERATE and verdict is fully dynamic."""
    eval_file = tmp_path / "evaluations.jsonl"
    api_file = tmp_path / "api_poll.jsonl"

    # Only 2 unique orders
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
    auditor.audit_unique_orders()
    summary = auditor.generate_summary()

    assert summary.sample_degeneracy_status == "DEGENERATE"
    assert "DEGENERATE" in summary.dynamic_verdict_summary
    assert "eval_unique_n=2" in summary.dynamic_verdict_summary
    assert "api_unique_n=2" in summary.dynamic_verdict_summary


def test_full_real_evidence_integration_and_reconciliation():
    """Verify full end-to-end audit on actual local T009 evidence artifacts."""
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
    auditor.audit_unique_orders()
    summary = auditor.generate_summary()

    # Exact facts verification
    assert summary.total_raw_evaluations == 53
    assert summary.total_raw_api_polls == 295
    assert summary.total_unique_api_orders == 4
    assert summary.total_unique_eval_orders == 2
    assert summary.sample_degeneracy_status == "DEGENERATE"

    # Exactly 0 gross positive and 0 net claimable
    assert summary.total_gross_positive_orders == 0
    assert summary.total_net_claimable_orders == 0

    # Strict prohibitions
    assert summary.zero_gas_assumption_prohibited_adherence is True
    assert summary.competitor_tx_gas_borrowing_prohibited_adherence is True
    assert summary.different_currency_hard_subtraction_prohibited_adherence is True

    # Check 4 unique orders
    oh_native = "0x3d0876be7391a8524517d9b3b591604c626f325534c856305e92806426127f62"
    oh_twohop = "0xd67a01bc47c0a3fd0b4945616595fce37812a2fab0e86e165558677a002561ff"
    oh_rej1 = "0xba683022ec145401681fff93fd053dc74154238e228cf2572ac773b6fdb26245"
    oh_rej2 = "0x00a823e63f20e11cc43132ac7ae26e352da606981f3de7dbb3bef5df49bf9fce"

    assert oh_native in auditor.unique_orders
    assert oh_twohop in auditor.unique_orders
    assert oh_rej1 in auditor.unique_orders
    assert oh_rej2 in auditor.unique_orders

    o_native = auditor.unique_orders[oh_native]
    assert o_native.eval_count == 18
    assert o_native.typed_failure_reason == "NATIVE_WRAPPER_MISSING_PROOF"
    assert o_native.best_quote_out_raw == 0

    o_twohop = auditor.unique_orders[oh_twohop]
    assert o_twohop.eval_count == 35
    assert o_twohop.route_used == "TWO_HOP"
    assert o_twohop.gross_spread_raw == -376396892
    assert o_twohop.is_gross_positive is False

    o_rej1 = auditor.unique_orders[oh_rej1]
    assert o_rej1.admission_status == "REJECTED_PERMIT2_NONCE_USED"
    assert o_rej1.eval_count == 0

    o_rej2 = auditor.unique_orders[oh_rej2]
    assert o_rej2.admission_status == "REJECTED_PERMIT2_NONCE_USED"
    assert o_rej2.eval_count == 0
