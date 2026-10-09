"""Comprehensive Offline Test Suite for T009 Final EV Strict Aggregator.

Strictly validates all first-principles disciplines and counter-examples:
1. Missing fields rejection (no get(..., 0) or int(None) fabricating 0).
2. Boolean value rejection for amounts/blocks/timestamps.
3. Float / NaN / Inf rejection for raw token amounts and blocks.
4. Sentinel quote 0 recognition as Unknown (never negative spread).
5. Native same unit exact integer subtraction without oracle demand.
6. Gas unmeasured treated as Unknown (never unviable, never net positive).
7. Prohibit competitor gas borrowing.
8. Mismatched fee currency without exchange rate stays Unknown.
9. Intermediate row flip detection (per-row independent evaluation).
10. Quote later than or equal to Fill rejection (causality enforcement).
11. Receiver firstseen cannot substitute quote completion epoch.
12. Exit code 0 does not certify 3 hours window.
13. Mixed run provenance prohibition.
14. 5-tier deduplicated denominators and independent DEGENERATE tagging.
15. Deduplication: only maximum net yield per order, no double counting.
16. Exact replay of actual legacy 53 evaluation records.
17. Bounded stream summary <= 32 KB.
18. Static security assertion: ZERO private key or signature generation.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
import pytest

from tools.chain_census.t009_final_ev_aggregator import (
    CanonicalBlockFooter,
    DenominatorTier,
    FinalEVAggregator,
    FinalEVSummary,
    MAX_STREAM_SUMMARY_BYTES,
    MIN_WINDOW_DURATION_SECONDS,
    ValidatedEvaluationRow,
    validate_strict_float_epoch,
    validate_strict_integer,
)


# ==============================================================================
# 1. Strict Typed Input Validation Tests
# ==============================================================================

def test_validate_strict_integer_rejects_bool_and_nan():
    """Verify that validate_strict_integer rejects boolean values and NaN."""
    # In Python, isinstance(True, int) is True! Aggregator must reject it.
    with pytest.raises(TypeError, match="must not be a boolean"):
        validate_strict_integer(True, "test_field")
    with pytest.raises(TypeError, match="must not be a boolean"):
        validate_strict_integer(False, "test_field")

    # Reject floats
    with pytest.raises(TypeError, match="must be integer, got float"):
        validate_strict_integer(123.45, "test_field")

    # Reject NaN and Inf
    with pytest.raises(ValueError, match="cannot be NaN or Inf"):
        validate_strict_integer(float("nan"), "test_field")
    with pytest.raises(ValueError, match="cannot be NaN or Inf"):
        validate_strict_integer(float("inf"), "test_field")

    # Reject None when not allowed
    with pytest.raises(ValueError, match="is required and cannot be None"):
        validate_strict_integer(None, "test_field", allow_none=False)

    # Valid integers
    assert validate_strict_integer(123456, "test_field") == 123456
    assert validate_strict_integer("78910", "test_field") == 78910
    assert validate_strict_integer(None, "test_field", allow_none=True) is None


def test_validate_strict_float_epoch_rejects_bool_and_nan():
    """Verify that validate_strict_float_epoch rejects boolean values and NaN."""
    with pytest.raises(TypeError, match="must not be a boolean"):
        validate_strict_float_epoch(True, "epoch_field")
    with pytest.raises(ValueError, match="cannot be NaN or Inf"):
        validate_strict_float_epoch(float("nan"), "epoch_field")
    with pytest.raises(ValueError, match="cannot be NaN or Inf"):
        validate_strict_float_epoch(float("inf"), "epoch_field")

    assert validate_strict_float_epoch(1791479000.5, "epoch_field") == 1791479000.5
    assert validate_strict_float_epoch("1791479000.5", "epoch_field") == 1791479000.5


def test_missing_required_fields_rejected(tmp_path: Path):
    """Verify that missing fields are recorded as invalid rather than defaulted to 0."""
    eval_file = tmp_path / "evaluations.jsonl"
    # Row missing required_output_raw and best_quote_out_raw
    invalid_row = {
        "order_hash": "0xinvalid00000000000000000000000000000000000000000000000000000001",
        "block_number": 83477100,
        "input_token": "0x1111111111111111111111111111111111111111",
        "output_token": "0x2222222222222222222222222222222222222222",
        # required_output_raw missing!
    }
    eval_file.write_text(json.dumps(invalid_row) + "\n")

    aggregator = FinalEVAggregator(eval_path=eval_file)
    aggregator.load_inputs()
    aggregator.audit_all_evaluations_strictly()

    assert len(aggregator.validated_rows) == 0
    assert len(aggregator.invalid_input_rows) == 1
    assert "required_output_raw is required" in aggregator.invalid_input_rows[0]["error"]


# ==============================================================================
# 2. Sentinel 0 Quote, Native Output, and Gas Unmeasured
# ==============================================================================

def test_sentinel_quote_zero_is_unknown_not_negative(tmp_path: Path):
    """Verify that quote 0 caused by missing wrapper proof is tagged Unknown, not negative spread."""
    eval_file = tmp_path / "evaluations.jsonl"
    oh = "0xsentinel00000000000000000000000000000000000000000000000000000002"
    row = {
        "order_hash": oh,
        "block_number": 83477200,
        "block_hash": "0xblk200",
        "input_token": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        "output_token": "0x0000000000000000000000000000000000000000",  # Native ETH
        "required_output_raw": 200000000000000000,
        "best_quote_out_raw": 0,
        "typed_failure_reason": "NATIVE_WRAPPER_MISSING_PROOF",
        "gas_status": "GAS_UNMEASURED",
    }
    eval_file.write_text(json.dumps(row) + "\n")

    aggregator = FinalEVAggregator(eval_path=eval_file)
    aggregator.load_inputs()
    aggregator.audit_all_evaluations_strictly()
    aggregator.aggregate_order_net_ev()
    summary = aggregator.build_summary()

    v_row = aggregator.validated_rows[0]
    assert v_row.quote_status == "SENTINEL_MISSING_UNKNOWN"
    assert v_row.scalar_residual_raw is None
    assert v_row.is_gross_positive is False
    assert "无法折算" in v_row.scalar_residual_pct_str

    order_summary = aggregator.order_summaries[oh]
    assert order_summary.unviability_verdict == "UNKNOWN_NOT_UNVIABLE"
    assert summary.gross_negative_orders_count == 0
    assert summary.gross_unknown_orders_count == 1


def test_native_same_unit_direct_integer_subtraction(tmp_path: Path):
    """Verify that native ETH required and quote are in same wei units and subtract directly."""
    eval_file = tmp_path / "evaluations.jsonl"
    oh = "0xnativewei0000000000000000000000000000000000000000000000000000003"
    row = {
        "order_hash": oh,
        "block_number": 83477300,
        "block_hash": "0xblk300",
        "input_token": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        "output_token": "0x0000000000000000000000000000000000000000",
        "required_output_raw": 100000000000000000,  # 0.1 ETH
        "best_quote_out_raw": 105000000000000000,   # 0.105 ETH
        "gas_status": "GAS_UNMEASURED",
    }
    eval_file.write_text(json.dumps(row) + "\n")

    aggregator = FinalEVAggregator(eval_path=eval_file)
    aggregator.load_inputs()
    aggregator.audit_all_evaluations_strictly()

    v_row = aggregator.validated_rows[0]
    assert v_row.is_native_output is True
    assert v_row.scalar_residual_raw == 5000000000000000
    assert v_row.is_gross_positive is True
    assert "+5000000000000000 (+5.00%)" in v_row.scalar_residual_pct_str
    assert v_row.currency_match_status == "SAME_CURRENCY_NATIVE_WEI_DIRECT_INTEGER_SUBTRACTION"
    # Gas unmeasured keeps net profit status Unknown, not net claimable
    assert v_row.net_profit_status == "UNKNOWN_GAS_UNMEASURED_NOT_UNVIABLE"
    assert v_row.can_claim_net_positive is False


def test_prohibit_competitor_gas_borrowing(tmp_path: Path):
    """Verify that attempting to borrow competitor gas is flagged as prohibited."""
    eval_file = tmp_path / "evaluations.jsonl"
    oh = "0xcompetitorgas000000000000000000000000000000000000000000000000004"
    row = {
        "order_hash": oh,
        "block_number": 83477400,
        "input_token": "0x1111111111111111111111111111111111111111",
        "output_token": "0x2222222222222222222222222222222222222222",
        "required_output_raw": 1000,
        "best_quote_out_raw": 1200,
        "competitor_receipt_gas_borrowed": True,  # PROHIBITED!
        "proven_gas_cost_wei": 50000,
    }
    eval_file.write_text(json.dumps(row) + "\n")

    aggregator = FinalEVAggregator(eval_path=eval_file)
    aggregator.load_inputs()
    aggregator.audit_all_evaluations_strictly()

    v_row = aggregator.validated_rows[0]
    assert v_row.gas_status == "COMPETITOR_GAS_BORROWED_PROHIBITED"
    assert v_row.can_claim_net_positive is False


# ==============================================================================
# 3. Intermediate Row Flip & Temporal Causality
# ==============================================================================

def test_intermediate_row_flip_detection(tmp_path: Path):
    """Verify that Dutch decay flip is preserved independently across rows."""
    eval_file = tmp_path / "evaluations.jsonl"
    oh = "0xflip00000000000000000000000000000000000000000000000000000000005"
    rows = [
        {
            "order_hash": oh,
            "block_number": 83477500,
            "input_token": "0x1111111111111111111111111111111111111111",
            "output_token": "0x2222222222222222222222222222222222222222",
            "required_output_raw": 1000,
            "best_quote_out_raw": 900,  # Negative: -100
        },
        {
            "order_hash": oh,
            "block_number": 83477501,
            "input_token": "0x1111111111111111111111111111111111111111",
            "output_token": "0x2222222222222222222222222222222222222222",
            "required_output_raw": 850,  # Decayed!
            "best_quote_out_raw": 900,  # Positive: +50
        },
    ]
    eval_file.write_text("\n".join(json.dumps(r) for r in rows) + "\n")

    aggregator = FinalEVAggregator(eval_path=eval_file)
    aggregator.load_inputs()
    aggregator.audit_all_evaluations_strictly()
    aggregator.aggregate_order_net_ev()

    assert len(aggregator.validated_rows) == 2
    assert aggregator.validated_rows[0].scalar_residual_raw == -100
    assert aggregator.validated_rows[0].is_gross_positive is False
    assert aggregator.validated_rows[1].scalar_residual_raw == 50
    assert aggregator.validated_rows[1].is_gross_positive is True

    # Order summary keeps best gross residual (+50)
    order_summary = aggregator.order_summaries[oh]
    assert order_summary.best_gross_residual_raw == 50
    assert order_summary.is_gross_positive is True


def test_quote_later_than_fill_rejected(tmp_path: Path):
    """Verify that quote completion epoch later than actual Fill epoch is rejected."""
    eval_file = tmp_path / "evaluations.jsonl"
    fill_file = tmp_path / "fill_events.jsonl"
    oh = "0xlatefill00000000000000000000000000000000000000000000000000000006"

    # Fill occurred at epoch 1000.0, block 83477600
    fill_row = {
        "order_hash": oh,
        "fill_epoch": 1000.0,
        "fill_block": 83477600,
        "fill_tx_hash": "0xtxfill001",
    }
    fill_file.write_text(json.dumps(fill_row) + "\n")

    # Evaluation finished quote computation at epoch 1001.0 (LATER than fill!)
    eval_row = {
        "order_hash": oh,
        "block_number": 83477600,
        "quote_completion_epoch": 1001.0,
        "receiver_firstseen_epoch": 999.0,  # Firstseen was earlier, but quote finished LATER!
        "input_token": "0x1111111111111111111111111111111111111111",
        "output_token": "0x2222222222222222222222222222222222222222",
        "required_output_raw": 1000,
        "best_quote_out_raw": 1200,
        "gas_status": "PROVEN_GAS_MEASURED",
        "proven_gas_cost_wei": 50000,
    }
    eval_file.write_text(json.dumps(eval_row) + "\n")

    aggregator = FinalEVAggregator(eval_path=eval_file, fill_events_path=fill_file)
    aggregator.load_inputs()
    aggregator.audit_all_evaluations_strictly()

    v_row = aggregator.validated_rows[0]
    # Firstseen was 999.0, but quote_completion was 1001.0 >= fill 1000.0
    assert v_row.timing_causality_status == "QUOTE_LATER_THAN_OR_EQUAL_TO_FILL_REJECTED"
    assert v_row.can_claim_net_positive is False


def test_quote_preceded_fill_rejected_when_currency_mismatch_without_fx_proof(tmp_path: Path):
    """Verify that ERC20 gross profit without FX rate stays UNKNOWN and CANNOT claim net positive."""
    eval_file = tmp_path / "evaluations.jsonl"
    fill_file = tmp_path / "fill_events.jsonl"
    oh = "0xerc20mismatch000000000000000000000000000000000000000000000000007"

    fill_row = {
        "order_hash": oh,
        "fill_epoch": 1005.0,
        "fill_block": 83477700,
        "fill_tx_hash": "0xtxfill_erc20",
    }
    fill_file.write_text(json.dumps(fill_row) + "\n")

    eval_row = {
        "order_hash": oh,
        "block_number": 83477699,
        "quote_completion_epoch": 1002.0,
        "input_token": "0x1111111111111111111111111111111111111111",
        "output_token": "0x2222222222222222222222222222222222222222",  # ERC20 output token
        "required_output_raw": 1000,
        "best_quote_out_raw": 1200,  # +200 token units gross residual
        "gas_status": "PROVEN_GAS_MEASURED",
        "proven_gas_cost_wei": 50000,  # 50000 wei gas cost
        "callback_gas_proven": True,
        # NO token_eth_rate_wei! Missing currency FX proof!
    }
    eval_file.write_text(json.dumps(eval_row) + "\n")

    aggregator = FinalEVAggregator(eval_path=eval_file, fill_events_path=fill_file)
    aggregator.load_inputs()
    aggregator.audit_all_evaluations_strictly()

    v_row = aggregator.validated_rows[0]
    assert v_row.timing_causality_status == "QUOTE_PRECEDED_FILL_CAUSALLY_VALID"
    # Currency mismatch without FX proof MUST be UNKNOWN and can_claim MUST be False
    assert v_row.net_profit_status == "NET_UNKNOWN_CURRENCY_MISMATCH_NO_FX_PROOF"
    assert v_row.can_claim_net_positive is False


def test_quote_preceded_fill_rejected_when_gas_exceeds_gross_same_currency(tmp_path: Path):
    """Verify that same currency Native ETH residual <= proven gas cost results in net negative (CANNOT claim)."""
    eval_file = tmp_path / "evaluations.jsonl"
    fill_file = tmp_path / "fill_events.jsonl"
    oh = "0xgasexceeds0000000000000000000000000000000000000000000000000000008"

    fill_row = {
        "order_hash": oh,
        "fill_epoch": 1005.0,
        "fill_block": 83477700,
        "fill_tx_hash": "0xtxfill_gasexceeds",
    }
    fill_file.write_text(json.dumps(fill_row) + "\n")

    eval_row = {
        "order_hash": oh,
        "block_number": 83477699,
        "quote_completion_epoch": 1002.0,
        "input_token": "0x1111111111111111111111111111111111111111",
        "output_token": "0x0000000000000000000000000000000000000000",  # Native ETH (wei)
        "required_output_raw": 100000,
        "best_quote_out_raw": 150000,  # Gross residual +50000 wei
        "gas_status": "PROVEN_GAS_MEASURED",
        "proven_gas_cost_wei": 70000,  # Gas 70000 wei > Gross 50000 wei!
        "callback_gas_proven": True,
    }
    eval_file.write_text(json.dumps(eval_row) + "\n")

    aggregator = FinalEVAggregator(eval_path=eval_file, fill_events_path=fill_file)
    aggregator.load_inputs()
    aggregator.audit_all_evaluations_strictly()

    v_row = aggregator.validated_rows[0]
    assert v_row.timing_causality_status == "QUOTE_PRECEDED_FILL_CAUSALLY_VALID"
    assert v_row.net_residual_raw == -20000  # 50000 - 70000 = -20000
    assert v_row.net_profit_status == "NET_NEGATIVE_GAS_EXCEEDS_GROSS"
    assert v_row.can_claim_net_positive is False


def test_quote_preceded_fill_accepted_when_native_gas_strictly_deducted(tmp_path: Path):
    """Verify that same currency Native ETH net positive after proven gas deduction CAN claim."""
    eval_file = tmp_path / "evaluations.jsonl"
    fill_file = tmp_path / "fill_events.jsonl"
    oh = "0xprovennetclaim000000000000000000000000000000000000000000000000009"

    fill_row = {
        "order_hash": oh,
        "fill_epoch": 1005.0,
        "fill_block": 83477700,
        "fill_tx_hash": "0xtxfill_provennet",
    }
    fill_file.write_text(json.dumps(fill_row) + "\n")

    eval_row = {
        "order_hash": oh,
        "block_number": 83477699,
        "quote_completion_epoch": 1002.0,
        "input_token": "0x1111111111111111111111111111111111111111",
        "output_token": "0x0000000000000000000000000000000000000000",  # Native ETH (wei)
        "required_output_raw": 100000,
        "best_quote_out_raw": 200000,  # Gross residual +100000 wei
        "gas_status": "PROVEN_GAS_MEASURED",
        "proven_gas_cost_wei": 40000,  # Gas 40000 wei
        "callback_gas_proven": True,
    }
    eval_file.write_text(json.dumps(eval_row) + "\n")

    aggregator = FinalEVAggregator(eval_path=eval_file, fill_events_path=fill_file)
    aggregator.load_inputs()
    aggregator.audit_all_evaluations_strictly()

    v_row = aggregator.validated_rows[0]
    assert v_row.timing_causality_status == "QUOTE_PRECEDED_FILL_CAUSALLY_VALID"
    assert v_row.net_residual_raw == 60000  # 100000 - 40000 = +60000 wei
    assert v_row.net_profit_status == "NET_POSITIVE_PROVEN"
    assert v_row.can_claim_net_positive is True


def test_typed_failure_positive_quote_treated_as_unknown(tmp_path: Path):
    """Verify that typed failure with positive quote is rejected as VALID_QUOTE and stays Unknown."""
    eval_file = tmp_path / "evaluations.jsonl"
    oh = "0xtypedfail00000000000000000000000000000000000000000000000000000010"
    row = {
        "order_hash": oh,
        "block_number": 83477800,
        "input_token": "0x1111111111111111111111111111111111111111",
        "output_token": "0x2222222222222222222222222222222222222222",
        "required_output_raw": 1000,
        "best_quote_out_raw": 1500,  # Positive amount, BUT failed!
        "typed_failure_reason": "SIMULATION_REVERTED_ON_CHAIN",
    }
    eval_file.write_text(json.dumps(row) + "\n")

    aggregator = FinalEVAggregator(eval_path=eval_file)
    aggregator.load_inputs()
    aggregator.audit_all_evaluations_strictly()

    v_row = aggregator.validated_rows[0]
    assert v_row.quote_status == "TYPED_FAILURE_UNKNOWN"
    assert v_row.scalar_residual_raw is None
    assert v_row.is_gross_positive is False
    assert v_row.can_claim_net_positive is False


def test_arbitrary_gas_string_prohibited_as_measured(tmp_path: Path):
    """Verify that arbitrary strings purporting to be measured gas are downgraded to GAS_UNMEASURED."""
    eval_file = tmp_path / "evaluations.jsonl"
    oh = "0xarbitrarygas0000000000000000000000000000000000000000000000000011"
    row = {
        "order_hash": oh,
        "block_number": 83477850,
        "input_token": "0x1111111111111111111111111111111111111111",
        "output_token": "0x0000000000000000000000000000000000000000",
        "required_output_raw": 1000,
        "best_quote_out_raw": 1200,
        "gas_status": "ESTIMATED_PROVEN_GAS",  # Non-standard arbitrary string!
        "proven_gas_cost_wei": 30000,
    }
    eval_file.write_text(json.dumps(row) + "\n")

    aggregator = FinalEVAggregator(eval_path=eval_file)
    aggregator.load_inputs()
    aggregator.audit_all_evaluations_strictly()

    v_row = aggregator.validated_rows[0]
    assert v_row.gas_status == "GAS_UNMEASURED"
    assert v_row.can_claim_net_positive is False


def test_fill_missing_proof_rejected(tmp_path: Path):
    """Verify that fill record missing tx hash or block cannot certify fill causality."""
    eval_file = tmp_path / "evaluations.jsonl"
    fill_file = tmp_path / "fill_events.jsonl"
    oh = "0xincompletefill00000000000000000000000000000000000000000000000012"

    # Fill record missing fill_tx_hash!
    fill_row = {
        "order_hash": oh,
        "fill_epoch": 1005.0,
        # fill_tx_hash MISSING!
    }
    fill_file.write_text(json.dumps(fill_row) + "\n")

    eval_row = {
        "order_hash": oh,
        "block_number": 83477890,
        "quote_completion_epoch": 1002.0,
        "input_token": "0x1111111111111111111111111111111111111111",
        "output_token": "0x0000000000000000000000000000000000000000",
        "required_output_raw": 1000,
        "best_quote_out_raw": 2000,
        "gas_status": "PROVEN_GAS_MEASURED",
        "proven_gas_cost_wei": 500,
        "callback_gas_proven": True,
    }
    eval_file.write_text(json.dumps(eval_row) + "\n")

    aggregator = FinalEVAggregator(eval_path=eval_file, fill_events_path=fill_file)
    aggregator.load_inputs()
    aggregator.audit_all_evaluations_strictly()

    v_row = aggregator.validated_rows[0]
    assert v_row.actual_fill_proven is False
    assert v_row.timing_causality_status == "FILL_PROOF_INCOMPLETE_UNPROVEN"
    assert v_row.can_claim_net_positive is False


def test_mutually_exclusive_scenarios_deduplicated_per_order(tmp_path: Path):
    """Verify that multiple evaluations of the same order keep only maximum net yield without double counting."""
    eval_file = tmp_path / "evaluations.jsonl"
    fill_file = tmp_path / "fill_events.jsonl"
    oh = "0xmultiplescenario000000000000000000000000000000000000000000000013"

    fill_row = {
        "order_hash": oh,
        "fill_epoch": 2000.0,
        "fill_block": 83478000,
        "fill_tx_hash": "0xtxfill_multi",
    }
    fill_file.write_text(json.dumps(fill_row) + "\n")

    rows = [
        {
            "order_hash": oh,
            "block_number": 83477900,
            "quote_completion_epoch": 1000.0,
            "input_token": "0x1111111111111111111111111111111111111111",
            "output_token": "0x0000000000000000000000000000000000000000",
            "required_output_raw": 10000,
            "best_quote_out_raw": 12000,  # Gross +2000, Gas 500 => Net +1500
            "gas_status": "PROVEN_GAS_MEASURED",
            "proven_gas_cost_wei": 500,
            "callback_gas_proven": True,
        },
        {
            "order_hash": oh,
            "block_number": 83477901,
            "quote_completion_epoch": 1001.0,
            "input_token": "0x1111111111111111111111111111111111111111",
            "output_token": "0x0000000000000000000000000000000000000000",
            "required_output_raw": 10000,
            "best_quote_out_raw": 13000,  # Gross +3000, Gas 500 => Net +2500 (Higher!)
            "gas_status": "PROVEN_GAS_MEASURED",
            "proven_gas_cost_wei": 500,
            "callback_gas_proven": True,
        },
    ]
    eval_file.write_text("\n".join(json.dumps(r) for r in rows) + "\n")

    aggregator = FinalEVAggregator(eval_path=eval_file, fill_events_path=fill_file)
    aggregator.load_inputs()
    aggregator.audit_all_evaluations_strictly()
    aggregator.aggregate_order_net_ev()

    assert len(aggregator.order_summaries) == 1
    o_sum = aggregator.order_summaries[oh]
    assert o_sum.best_gross_residual_raw == 3000
    assert o_sum.best_net_residual_raw == 2500  # Kept max net, no double counting
    assert o_sum.is_net_claimable is True


# ==============================================================================
# 4. Window & Provenance Verification
# ==============================================================================

def test_eval_spans_3h_without_footers_rejected(tmp_path: Path):
    """Verify that eval timestamps spanning >= 3h without canonical footers CANNOT certify 3h window."""
    eval_file = tmp_path / "evaluations.jsonl"
    rows = [
        {
            "order_hash": "0xevalspan000000000000000000000000000000000000000000000000000001",
            "block_number": 83470000,
            "evaluation_node_epoch": 1000.0,
            "input_token": "0x1111111111111111111111111111111111111111",
            "output_token": "0x2222222222222222222222222222222222222222",
            "required_output_raw": 1000,
            "best_quote_out_raw": 900,
        },
        {
            "order_hash": "0xevalspan000000000000000000000000000000000000000000000000000002",
            "block_number": 83478000,
            "evaluation_node_epoch": 13000.0,  # 12000s span (> 10800s = 3h!)
            "input_token": "0x1111111111111111111111111111111111111111",
            "output_token": "0x2222222222222222222222222222222222222222",
            "required_output_raw": 1000,
            "best_quote_out_raw": 900,
        },
    ]
    eval_file.write_text("\n".join(json.dumps(r) for r in rows) + "\n")

    # NO footers file provided!
    aggregator = FinalEVAggregator(eval_path=eval_file)
    aggregator.load_inputs()
    res = aggregator.verify_window_and_provenance()

    assert res.window_duration_seconds == 12000.0
    # MUST be UNKNOWN / rejected, never qualified!
    assert res.is_3h_duration_satisfied is False
    assert res.is_window_qualified is False
    assert res.window_verdict == "WINDOW_UNKNOWN_NO_CANONICAL_FOOTERS_EVAL_SPANS_UNPROVEN"
    # missing count must reflect gap between block 83470000 and 83478000, not hardcoded 0
    assert res.missing_gap_blocks_count > 0
    assert res.block_continuity_rate < 0.01


def test_footer_with_gaps_or_hash_breaks_rejected(tmp_path: Path):
    """Verify that footers with gaps, hash breaks, or default/legacy run IDs are rejected."""
    footers_file = tmp_path / "footers.jsonl"
    # Scenario A: Gaps (missing 5 blocks)
    f1 = {
        "block_number": 83470000,
        "block_hash": "0xblk1",
        "parent_hash": "0xblk0",
        "block_timestamp": 1000,
        "processing_epoch": 1000.0,
        "run_id": "test_run_1",
    }
    f2 = {
        "block_number": 83470005,  # Gap: blocks 83470001..83470004 missing!
        "block_hash": "0xblk2",
        "parent_hash": "0xblk1",
        "block_timestamp": 12000,
        "processing_epoch": 12000.0,  # 11000s duration (>= 10800s)
        "run_id": "test_run_1",
    }
    footers_file.write_text("\n".join(json.dumps(f) for f in [f1, f2]) + "\n")

    aggregator = FinalEVAggregator(block_footers_path=footers_file)
    aggregator.load_inputs()
    res = aggregator.verify_window_and_provenance()

    assert res.missing_gap_blocks_count == 4
    assert res.is_window_qualified is False
    assert "WINDOW_INCOMPLETE_GAPS_DETECTED" in res.window_verdict

    # Scenario B: Default run ID unqualified
    f1_default = {
        "block_number": 83470000,
        "block_hash": "0xblk1",
        "parent_hash": "0xblk0",
        "block_timestamp": 1000,
        "processing_epoch": 1000.0,
        "run_id": "default_run",  # Unqualified!
    }
    f2_default = {
        "block_number": 83470001,
        "block_hash": "0xblk2",
        "parent_hash": "0xblk1",
        "block_timestamp": 12000,
        "processing_epoch": 12000.0,
        "run_id": "default_run",
    }
    footers_file.write_text("\n".join(json.dumps(f) for f in [f1_default, f2_default]) + "\n")

    aggregator2 = FinalEVAggregator(block_footers_path=footers_file)
    aggregator2.load_inputs()
    res2 = aggregator2.verify_window_and_provenance()
    assert res2.is_window_qualified is False
    assert res2.window_verdict == "DEFAULT_OR_LEGACY_RUN_UNQUALIFIED"


def test_exit_zero_only_insufficient_for_3h(tmp_path: Path):
    """Verify that exit code 0 on a 294.7-second run cannot certify 3-hour window."""
    footers_file = tmp_path / "footers.jsonl"
    f1 = {
        "block_number": 83477000,
        "block_hash": "0xblk1",
        "parent_hash": "0xblk0",
        "block_timestamp": 1791479000,
        "processing_epoch": 1791479009.37,
        "run_id": "run_attempt_short",
    }
    f2 = {
        "block_number": 83477500,
        "block_hash": "0xblk500",
        "parent_hash": "0xblk499",
        "block_timestamp": 1791479294,
        "processing_epoch": 1791479304.07,  # 294.7 seconds later
        "run_id": "run_attempt_short",
        "collector_exit_code": 0,  # Exit code 0!
    }
    footers_file.write_text("\n".join(json.dumps(f) for f in [f1, f2]) + "\n")

    aggregator = FinalEVAggregator(block_footers_path=footers_file)
    aggregator.load_inputs()
    res = aggregator.verify_window_and_provenance()

    assert res.is_3h_duration_satisfied is False
    assert res.exit_code_zero_only_insufficient is True
    assert "LESS_THAN_10800S" in res.window_verdict
    assert round(res.window_duration_seconds, 1) == 294.7


def test_mixed_run_provenance_prohibited(tmp_path: Path):
    """Verify that mixing different run_ids triggers MIXED_RUN_PROVENANCE_PROHIBITED."""
    footers_file = tmp_path / "footers.jsonl"
    f1 = {
        "block_number": 83477000,
        "block_hash": "0xblk1",
        "parent_hash": "0xblk0",
        "block_timestamp": 1791470000,
        "processing_epoch": 1791470000.0,
        "run_id": "run_A",
    }
    f2 = {
        "block_number": 83488000,
        "block_hash": "0xblk8000",
        "parent_hash": "0xblk7999",
        "block_timestamp": 1791482000,
        "processing_epoch": 1791482000.0,  # 12000s duration (>= 10800s)
        "run_id": "run_B",  # Different run_id!
    }
    footers_file.write_text("\n".join(json.dumps(f) for f in [f1, f2]) + "\n")

    aggregator = FinalEVAggregator(block_footers_path=footers_file)
    aggregator.load_inputs()
    res = aggregator.verify_window_and_provenance()

    assert res.mixed_run_detected is True
    assert res.window_verdict == "MIXED_RUN_PROVENANCE_PROHIBITED"


# ==============================================================================
# 5. 5-Tier Denominators and DEGENERATE Tagging
# ==============================================================================

def test_five_tier_denominators_and_degeneracy(tmp_path: Path):
    """Verify that all 5 tiers of denominators are calculated with independent DEGENERATE status."""
    api_file = tmp_path / "api_poll.jsonl"
    eval_file = tmp_path / "evaluations.jsonl"

    # API has 6 orders (>= 5, SUFFICIENT)
    api_orders = [f"0xorder0000000000000000000000000000000000000{i}" for i in range(6)]
    api_rows = [{"metadata": {"order_summaries": [{"order_hash": oh}]}} for oh in api_orders]
    api_file.write_text("\n".join(json.dumps(r) for r in api_rows) + "\n")

    # Only 2 orders evaluated (n=2 < 5, DEGENERATE)
    eval_rows = [
        {
            "order_hash": api_orders[0],
            "block_number": 83477100,
            "input_token": "0x1111111111111111111111111111111111111111",
            "output_token": "0x2222222222222222222222222222222222222222",
            "required_output_raw": 1000,
            "best_quote_out_raw": 900,
        },
        {
            "order_hash": api_orders[1],
            "block_number": 83477101,
            "input_token": "0x1111111111111111111111111111111111111111",
            "output_token": "0x2222222222222222222222222222222222222222",
            "required_output_raw": 1000,
            "best_quote_out_raw": 950,
        },
    ]
    eval_file.write_text("\n".join(json.dumps(r) for r in eval_rows) + "\n")

    aggregator = FinalEVAggregator(eval_path=eval_file, api_poll_path=api_file)
    aggregator.load_inputs()
    aggregator.audit_all_evaluations_strictly()
    aggregator.aggregate_order_net_ev()
    denoms = aggregator.calculate_denominators()

    assert denoms["unique_api_orders"].total_count == 6
    assert denoms["unique_api_orders"].is_degenerate is False  # n=6 >= 5

    assert denoms["unique_eval_orders"].total_count == 2
    assert denoms["unique_eval_orders"].is_degenerate is True  # n=2 < 5

    assert denoms["unique_net_claimable_orders"].total_count == 0
    assert denoms["unique_net_claimable_orders"].is_degenerate is True  # n=0 < 5


# ==============================================================================
# 6. Exact Replay of Actual Legacy 53 Records
# ==============================================================================

def test_exact_replay_of_legacy_53_records():
    """Verify exact replay of actual 53 evaluation records from attempt 2 evidence."""
    b_root = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_shadowfill")
    eval_file = b_root / "inputcapture_attempt2/collector_evidence/evaluations.jsonl"
    api_file = b_root / "inputcapture_attempt2/collector_evidence/api_poll_evidence.jsonl"
    stdout_file = b_root / "runningmonitor_attempt1/commands.stdout.log"
    summary_file = b_root / "runningmonitor_attempt1/summary.json"

    assert eval_file.exists(), f"Legacy eval file missing: {eval_file}"
    assert api_file.exists(), f"Legacy API file missing: {api_file}"

    aggregator = FinalEVAggregator(
        eval_path=eval_file,
        api_poll_path=api_file,
        stdout_log_path=stdout_file,
        summary_path=summary_file,
    )
    aggregator.load_inputs()
    w_res = aggregator.verify_window_and_provenance()
    aggregator.audit_all_evaluations_strictly()
    aggregator.aggregate_order_net_ev()
    summary = aggregator.build_summary()

    # Total row counts
    assert len(aggregator.validated_rows) == 53
    assert len(aggregator.invalid_input_rows) == 0

    # Denominators
    assert summary.denominators["unique_api_orders"].total_count == 4
    assert summary.denominators["unique_eval_orders"].total_count == 2
    assert summary.denominators["unique_eval_orders"].is_degenerate is True

    # Exact breakdown of the 53 evaluations:
    # Order A (0x3d08...): 18 rows with NATIVE_WRAPPER_MISSING_PROOF -> sentinel 0 (Unknown)
    # Order B (0xd67a...): 35 rows with quote 16758363380 < req 17134760272 -> scalar neg -376396892 (-2.20%)
    sentinel_rows = [r for r in aggregator.validated_rows if r.quote_status == "SENTINEL_MISSING_UNKNOWN"]
    neg_rows = [r for r in aggregator.validated_rows if r.scalar_residual_raw is not None and r.scalar_residual_raw < 0]
    unmeasured_gas_rows = [r for r in aggregator.validated_rows if r.gas_status == "GAS_UNMEASURED"]

    assert len(sentinel_rows) == 18
    assert len(neg_rows) == 35
    assert len(unmeasured_gas_rows) == 53
    assert summary.net_claimable_orders_count == 0

    # Duration check (294.7 seconds, < 10800s)
    assert w_res.is_3h_duration_satisfied is False
    assert round(w_res.window_duration_seconds, 1) == 294.7
    assert "LESS_THAN_10800S" in w_res.window_verdict

    # Prohibitions
    assert summary.prohibitions_check["prohibit_zero_gas_fee_adhered"] is True
    assert summary.prohibitions_check["prohibit_competitor_gas_borrowing_adhered"] is True


# ==============================================================================
# 7. Bounded Stream Summary Size Assertion
# ==============================================================================

def test_bounded_summary_size_strictly_under_32kb(tmp_path: Path):
    """Verify that the generated summary JSON is strictly <= 32 KB for streaming consumption."""
    eval_file = tmp_path / "evaluations.jsonl"
    eval_row = {
        "order_hash": "0xsizecheck0000000000000000000000000000000000000000000000000000008",
        "block_number": 83477800,
        "input_token": "0x1111111111111111111111111111111111111111",
        "output_token": "0x2222222222222222222222222222222222222222",
        "required_output_raw": 1000,
        "best_quote_out_raw": 900,
    }
    eval_file.write_text(json.dumps(eval_row) + "\n")

    aggregator = FinalEVAggregator(eval_path=eval_file)
    aggregator.load_inputs()
    aggregator.verify_window_and_provenance()
    aggregator.audit_all_evaluations_strictly()
    aggregator.aggregate_order_net_ev()
    summary = aggregator.build_summary()

    summary_bytes = json.dumps(json.loads(json.dumps(summary, default=lambda o: o.__dict__))).encode("utf-8")
    assert len(summary_bytes) <= MAX_STREAM_SUMMARY_BYTES
    # Ensure it's reasonably compact (< 10 KB)
    assert len(summary_bytes) < 16384


# ==============================================================================
# 8. Static Security Assertion: No Keys or Signatures
# ==============================================================================

def test_static_security_zero_keys_and_zero_signing():
    """Verify statically that the aggregator source file contains no signing or wallet creation."""
    src_file = Path("tools/chain_census/t009_final_ev_aggregator.py")
    assert src_file.exists()
    content = src_file.read_text(encoding="utf-8")

    forbidden_patterns = [
        "Account.create",
        "from_key",
        "sign_transaction",
        "unsafe_sign_hash",
        "eth_account",
        "web3.eth.account",
        "private_key",
        "generate_mnemonic",
    ]
    for pattern in forbidden_patterns:
        assert pattern not in content, f"Forbidden security pattern '{pattern}' found in source code!"
