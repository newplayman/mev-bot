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
import hashlib
import math
from pathlib import Path
import pytest
import tools.chain_census.t009_final_ev_aggregator as aggregator_module
from tools.chain_census.t009_callback_fee_prepare import _canonical_call_hash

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


def _h(byte: str) -> str:
    return "0x" + byte * 64


def _attach_quote_proof(row: dict, quote_id: str = "q-1") -> None:
    row.setdefault("run_id", "run-test")
    row.setdefault("source_id", "source-test")
    row.setdefault("quote_completion_epoch", 1002.0)
    row.setdefault("block_hash", _h("a"))
    row["quote_status"] = "VALID_QUOTE"
    row["quote_evidence"] = {
        "quote_id": quote_id,
        "order_hash": row["order_hash"],
        "source_id": row["source_id"],
        "run_id": row["run_id"],
        "completed_epoch": row["quote_completion_epoch"],
        "block_hash": row["block_hash"],
        "amount_out_raw": row["best_quote_out_raw"],
    }


def _gas_proof(row: dict, gas_cost: int) -> dict:
    gas_used = 1
    gas_price = gas_cost // gas_used
    return {
        "chain_id": 4663,
        "evidence_kind": "OUR_CALLBACK_RECEIPT",
        "run_id": row["run_id"],
        "source_id": row["source_id"],
        "callback_address": "0x" + "1" * 40,
        "callback_event_topic0": _h("2"),
        "receipt": {
            "transactionHash": _h("3"),
            "blockHash": _h("4"),
            "blockNumber": 83477700,
            "status": 1,
            "gasUsed": gas_used,
            "effectiveGasPrice": gas_price,
            "logs": [{"address": "0x" + "1" * 40, "topics": [_h("2"), row["order_hash"]]}],
        },
    }


def _fill_proof(oh: str, run_id: str = "run-test", source_id: str = "source-test",
                epoch: float = 1005.0, block: int = 83477700) -> dict:
    fill_address = "0x" + "8" * 40
    fill_topic = _h("9")
    return {
        "order_hash": oh,
        "run_id": run_id,
        "source_id": source_id,
        "fill_contract_address": fill_address,
        "fill_event_topic0": fill_topic,
        "receipt_completion_epoch": epoch,
        "receipt": {
            "transactionHash": _h("5"),
            "blockHash": _h("6"),
            "blockNumber": block,
            "status": 1,
            "logs": [{"address": fill_address, "logIndex": 0, "topics": [fill_topic, oh]}],
        },
    }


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
    assert "5000000000000000 raw units" in v_row.scalar_residual_pct_str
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
    for i, row in enumerate(rows):
        _attach_quote_proof(row, f"q-{i}")
        row["callback_gas_evidence"] = _gas_proof(row, 500)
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
    fill_row = _fill_proof(oh, epoch=1000.0, block=83477600)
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
    _attach_quote_proof(eval_row)
    eval_file.write_text(json.dumps(eval_row) + "\n")

    aggregator = FinalEVAggregator(eval_path=eval_file, fill_events_path=fill_file)
    aggregator.load_inputs()
    aggregator.audit_all_evaluations_strictly()

    v_row = aggregator.validated_rows[0]
    # Firstseen was 999.0, but quote_completion was 1001.0 >= fill 1000.0
    assert v_row.timing_causality_status == "QUOTE_NOT_BEFORE_FILL_RECEIPT_OBSERVATION"
    assert v_row.fill_event_time_precision == "RECEIPT_COMPLETION_OBSERVATION"
    assert v_row.actual_fill_epoch == 1000.0
    assert v_row.can_claim_net_positive is False


def test_quote_before_receipt_observation_same_block_has_unknown_intrablock_order(tmp_path: Path):
    eval_file = tmp_path / "evaluations.jsonl"
    fill_file = tmp_path / "fill_events.jsonl"
    oh = "0xsameblockfill0000000000000000000000000000000000000000000000000002"
    fill_file.write_text(json.dumps(_fill_proof(oh, epoch=1005.0, block=83477600)) + "\n")
    row = {
        "order_hash": oh, "block_number": 83477600, "quote_completion_epoch": 1002.0,
        "input_token": "0x1111111111111111111111111111111111111111",
        "output_token": "0x" + "0" * 40, "required_output_raw": 100,
        "best_quote_out_raw": 500, "gas_status": "PROVEN_GAS_MEASURED",
        "proven_gas_cost_wei": 10,
    }
    _attach_quote_proof(row)
    row["callback_gas_evidence"] = _gas_proof(row, 10)
    eval_file.write_text(json.dumps(row) + "\n")
    agg = FinalEVAggregator(eval_path=eval_file, fill_events_path=fill_file)
    agg.load_inputs(); agg.audit_all_evaluations_strictly()
    result = agg.validated_rows[0]
    assert result.fill_observation_epoch == 1005.0
    assert result.fill_block_timestamp is None
    assert result.timing_causality_status == "SAME_OR_LATER_BLOCK_INTRA_BLOCK_ORDER_UNKNOWN"
    assert result.can_claim_net_positive is False


def test_quote_preceded_fill_rejected_when_currency_mismatch_without_fx_proof(tmp_path: Path):
    """Verify that ERC20 gross profit without FX rate stays UNKNOWN and CANNOT claim net positive."""
    eval_file = tmp_path / "evaluations.jsonl"
    fill_file = tmp_path / "fill_events.jsonl"
    oh = "0xerc20mismatch000000000000000000000000000000000000000000000000007"

    fill_row = _fill_proof(oh)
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
    _attach_quote_proof(eval_row)
    eval_row["callback_gas_evidence"] = _gas_proof(eval_row, 50000)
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

    fill_row = _fill_proof(oh)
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
    _attach_quote_proof(eval_row)
    eval_row["callback_gas_evidence"] = _gas_proof(eval_row, 70000)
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

    fill_row = _fill_proof(oh)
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
    _attach_quote_proof(eval_row)
    eval_row["callback_gas_evidence"] = _gas_proof(eval_row, 40000)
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


def test_positive_scalar_without_quote_identity_or_real_gas_stays_unknown(tmp_path: Path):
    eval_file = tmp_path / "evaluations.jsonl"
    row = {
        "order_hash": "0xunknownquote00000000000000000000000000000000000000000000000001",
        "block_number": 99,
        "block_hash": _h("a"),
        "input_token": "0x" + "1" * 40,
        "output_token": "0x" + "2" * 40,
        "required_output_raw": 100,
        "best_quote_out_raw": 300,
        "gas_status": "PROVEN_GAS_MEASURED",
        "proven_gas_cost_wei": 1,
        "callback_gas_proven": True,
    }
    eval_file.write_text(json.dumps(row) + "\n")
    agg = FinalEVAggregator(eval_path=eval_file)
    agg.load_inputs()
    agg.audit_all_evaluations_strictly()
    result = agg.validated_rows[0]
    assert result.quote_status == "QUOTE_IDENTITY_UNPROVEN"
    assert result.scalar_residual_raw == 200
    assert result.gas_status == "GAS_UNMEASURED"
    assert result.net_profit_status.startswith("UNKNOWN_")
    assert result.can_claim_net_positive is False


def test_foreign_chain_weth_address_cannot_substitute_rh_native_oracle(tmp_path: Path):
    eval_file = tmp_path / "evaluations.jsonl"
    fill_file = tmp_path / "fill_events.jsonl"
    oh = "0xforeignweth0000000000000000000000000000000000000000000000000002"
    row = {
        "order_hash": oh,
        "block_number": 83477699,
        "input_token": "0x" + "1" * 40,
        "output_token": "0x82af49447d8a07e3bd95bd0d56f35241523fbab1",
        "required_output_raw": 100,
        "best_quote_out_raw": 300,
        "gas_status": "PROVEN_GAS_MEASURED",
        "proven_gas_cost_wei": 10,
    }
    _attach_quote_proof(row)
    row["callback_gas_evidence"] = _gas_proof(row, 10)
    fill_file.write_text(json.dumps(_fill_proof(oh)) + "\n")
    eval_file.write_text(json.dumps(row) + "\n")
    agg = FinalEVAggregator(eval_path=eval_file, fill_events_path=fill_file)
    agg.load_inputs()
    agg.audit_all_evaluations_strictly()
    result = agg.validated_rows[0]
    assert result.is_native_output is False
    assert result.net_profit_status == "NET_UNKNOWN_CURRENCY_MISMATCH_NO_FX_PROOF"
    assert result.can_claim_net_positive is False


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

    fill_row = _fill_proof(oh, epoch=2000.0, block=83478000)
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
    for i, row in enumerate(rows):
        _attach_quote_proof(row, f"q-multi-{i}")
        row["gas_status"] = "PROVEN_GAS_MEASURED"
        row["callback_gas_evidence"] = _gas_proof(row, 500)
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

def test_canonical_footer_run_requires_bound_owner_terminal_and_all_streams(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(aggregator_module, "MIN_WINDOW_DURATION_SECONDS", 2.0)
    footer_path = tmp_path / "footers.jsonl"
    eval_path = tmp_path / "evaluations.jsonl"
    api_path = tmp_path / "api.jsonl"
    fill_path = tmp_path / "fills.jsonl"
    summary_path = tmp_path / "summary.json"
    owner_path = tmp_path / "owner.json"
    f1_hash, f2_hash = _h("1"), _h("2")
    common = {"type": "block_footer", "run_id": "run-canonical", "source_id": "source-canonical",
              "consumer_lag_s": 0.2, "complete": True, "status": "COMPLETE", "evaluation_count": 1}
    footers = [
        {**common, "block_number": 1, "block_hash": f1_hash, "parent_hash": _h("0"),
         "block_timestamp": 1000, "epoch": 1000.0},
        {**common, "block_number": 2, "block_hash": f2_hash, "parent_hash": f1_hash,
         "block_timestamp": 1003, "epoch": 1003.0},
    ]
    footer_path.write_text("\n".join(json.dumps(f) for f in footers) + "\n")
    evals = [
        {"run_id": "run-canonical", "source_id": "source-canonical", "block_number": 1, "block_hash": f1_hash},
        {"run_id": "run-canonical", "source_id": "source-canonical", "block_number": 2, "block_hash": f2_hash},
    ]
    eval_path.write_text("\n".join(json.dumps(e) for e in evals) + "\n")
    api_path.write_text(json.dumps({"metadata": {"order_summaries": []}}) + "\n")
    fill_path.write_text("")
    summary_path.write_text(json.dumps({"run_id": "run-canonical", "source_id": "source-canonical", "terminal_status": "complete"}))
    owner_path.write_text(json.dumps({"status": "EXITED", "exit_code": 0, "pid": 4321,
        "run_id": "run-canonical", "source_id": "source-canonical",
        "evidence_path": str(summary_path), "evidence_sha256": __import__("hashlib").sha256(summary_path.read_bytes()).hexdigest()}))

    agg = FinalEVAggregator(eval_path=eval_path, api_poll_path=api_path,
        block_footers_path=footer_path, fill_events_path=fill_path,
        summary_path=summary_path, owner_status_path=owner_path)
    agg.load_inputs()
    verdict = agg.verify_window_and_provenance()
    assert verdict.is_window_qualified is True
    assert verdict.is_3h_duration_satisfied is True
    assert verdict.window_duration_seconds == 3.0
    assert verdict.footer_completeness_proven is True
    assert verdict.source_run_bound is True
    assert verdict.evaluation_binding_proven is True
    assert verdict.owner_terminal_bound is True
    assert verdict.files_stable is True
    assert verdict.required_streams_present is True

    owner_path.write_text(json.dumps({"status": "EXITED", "exit_code": 0, "pid": 4321,
        "run_id": "run-canonical", "source_id": "source-canonical",
        "evidence_path": str(footer_path), "evidence_sha256": __import__("hashlib").sha256(footer_path.read_bytes()).hexdigest()}))
    rebound = FinalEVAggregator(eval_path=eval_path, api_poll_path=api_path,
        block_footers_path=footer_path, fill_events_path=fill_path,
        summary_path=summary_path, owner_status_path=owner_path)
    rebound.load_inputs()
    rebound_verdict = rebound.verify_window_and_provenance()
    assert rebound_verdict.is_window_qualified is False
    assert rebound_verdict.is_3h_duration_satisfied is True


def test_real_t009_v6_runtime_schema_binds_heads_manifest_and_owner_without_fake_fields():
    """Read the captured v6 schema; absent parentHash and a running owner stay explicit."""
    b_root = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_shadowfill/nodeactivate_luna")
    run_root = b_root / "runtime_start_20261008T1702Z/snapshot_20261008T1705Z/collector"
    agg = FinalEVAggregator(
        eval_path=run_root / "evaluations.jsonl",
        api_poll_path=run_root / "api_poll_evidence.jsonl",
        block_footers_path=run_root / "runtime_evidence.jsonl",
        owner_status_path=b_root / "runtime_start_20261008T1702Z/snapshot_20261008T1705Z/owner_state.json",
        source_manifest_path=b_root / "final/node_package_v6/source_manifest.json",
        execution_record_path=b_root / "runtime_execution_v6_snapshot_20261008T1705Z.json",
        collector_source_path=b_root / "final/node_package_v6/tools/chain_census/t009_shadowfiller.py",
        run_root=run_root,
        sampling_gaps_path=run_root / "sampling_gaps.jsonl",
    )
    agg.load_inputs()
    result = agg.verify_window_and_provenance()
    assert len(agg.footers) == len(agg.head_records) == 1552
    assert agg.derived_source_id == "e2a69b48f260769741b45e7851add7a8717a40d48ab964f35d325988d8d70e74"
    assert result.head_footer_binding_proven is True
    assert result.parent_hash_chain_status == "UNAVAILABLE_PARENT_HASH_ABSENT"
    assert result.source_run_bound is True
    assert result.owner_terminal_status == "COLLECTOR_RUNNING"
    assert result.owner_terminal_bound is False
    assert result.is_window_qualified is False
    assert result.window_duration_seconds < 10800


def test_readonly_callback_simulation_requires_full_bound_call_and_fee_math(tmp_path: Path):
    manifest_path = tmp_path / "source_manifest.json"
    manifest_path.write_text(json.dumps({"collector_sha256": "a" * 64}))
    agg = FinalEVAggregator(source_manifest_path=manifest_path)
    agg.derived_run_id = "derived:test-run"
    agg.derived_source_id = "a" * 64
    block_hash = _h("a")
    order_hash = "0xsimulated00000000000000000000000000000000000000000000000000000001"
    code = bytes.fromhex("60006000")  # TEST_ONLY bytecode; no deployment is asserted.
    code_hash = __import__("hashlib").sha256(code).hexdigest()
    caller = "0x" + "2" * 40
    call = {"from": caller, "to": "0x" + "1" * 40, "data": "0x12345678", "value": 0,
            "helper_runtime_code_sha256": code_hash, "helper_source_sha256": "66" * 32}
    callback_sha = __import__("hashlib").sha256(bytes.fromhex("5678")).hexdigest()
    call["callback_data_sha256"] = callback_sha
    call_hash = _canonical_call_hash(call)
    request = {"from": caller, "to": call["to"], "data": call["data"], "value": "0x0",
               "blockHash": block_hash, "requireCanonical": True}
    manifest_sha = __import__("hashlib").sha256(manifest_path.read_bytes()).hexdigest()
    deployment = {"chain_id": 4663, "address": call["to"], "block_hash": block_hash,
        "runtime_code": "0x" + code.hex(), "runtime_code_sha256": code_hash,
        "deployment_status": "OBSERVED_NONEMPTY_RUNTIME_CODE",
        "observations": [
            {"method": "eth_chainId", "request": {}, "result": "0x1237"},
            {"method": "eth_getBlockByHash", "request": {"blockHash": block_hash, "requireCanonical": True},
             "result": {"hash": block_hash}},
            {"method": "eth_getCode", "request": {"address": call["to"], "blockHash": block_hash,
             "requireCanonical": True}, "result": "0x" + code.hex()},
        ]}
    proof = {
        "mode": "READONLY_CALLBACK_SIMULATION", "deployment_status": "CODE_HASH_BOUND_AT_RECORDED_BLOCK",
        "deployment_evidence": deployment, "helper_runtime_code_sha256": code_hash,
        "helper_source_sha256": "66" * 32, "chain_id": 4663,
        "run_id": agg.derived_run_id, "source_id": agg.derived_source_id,
        "source_sha256": agg.derived_source_id, "source_manifest_sha256": manifest_sha,
        "order_hash": order_hash, "block_number": 10, "block_hash": block_hash,
        "route_used": "route-1", "call_input": call, "call_sha256": call_hash,
        "quote_output_raw": 200000, "simulation_started_epoch": 200.0, "simulation_completed_epoch": 203.0,
        "callback_data_sha256": callback_sha,
        "gross_evidence": {"order_hash": order_hash, "source_sha256": agg.derived_source_id,
            "source_manifest_sha256": manifest_sha, "block_hash": block_hash,
            "quote_output_raw": 200000, "required_output_raw": 100000,
            "profit_token": "0x0000000000000000000000000000000000000000",
            "quote_completed_epoch": 199.0, "quote_request_sha256": "77" * 32,
            "quote_response_sha256": "88" * 32, "route_used": "route-1",
            "callback_data_sha256": callback_sha, "execution_call_sha256": call_hash},
        "observations": [
            {"method": "eth_call", "block_hash": block_hash, "request": request,
             "result": "0x" + "0" * 63 + "1", "completed_epoch": 200.5},
            {"method": "eth_estimateGas", "block_hash": block_hash, "request": request,
             "result": "0x64", "completed_epoch": 201.0},
            {"method": "debug_traceCall", "block_hash": block_hash, "request": request,
             "result": {"failed": False, "gasUsed": "0x64"}, "completed_epoch": 201.5},
        ],
        "fee_components": {"base_fee_per_gas_wei": 10, "priority_fee_per_gas_wei": 2,
            "max_fee_per_gas_wei": 20, "effective_gas_price_wei": 12,
            "l1_data_fee_wei": 0, "total_fee_wei": 1200},
    }
    args = (proof, {}, order_hash, 10, block_hash, "route-1", 200000, 100000, True)
    net, status, proven = agg._validate_readonly_simulation(*args)
    assert (net, status, proven) == (None, "SIMULATED_NET_UNKNOWN", False)
    agg.owner_terminal_status = "STOPPED"
    net, status, proven = agg._validate_readonly_simulation(*args)
    assert (net, status, proven) == (98800, "SIMULATED_NET_POSITIVE", True)

    proof["block_hash"] = _h("b")
    net, status, proven = agg._validate_readonly_simulation(*args)
    assert (net, status, proven) == (None, "SIMULATED_NET_UNKNOWN", False)


def _packetresume_test_only_fixture(tmp_path: Path, *, owner_finished_epoch: float = 11810.0,
                                    wrong_run: bool = False, missing_head_hash: bool = False,
                                    tamper_before_load: bool = False):
    """TEST_ONLY bounded 3-hour shape using the packetresume real schema and exact source hashes."""
    package = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_shadowfill/packetresume_attempt1/package")
    local_run = tmp_path / "TEST_ONLY" / "run" / "collector"
    local_run.mkdir(parents=True)
    remote_stage = Path("/data/census_work/TEST_ONLY_RUN")
    remote_root = remote_stage / "run"
    remote_out = remote_root / "collector"
    collector_script = remote_stage / "package/tools/chain_census/t009_shadowfiller.py"
    owner = {
        "fixture_class": "TEST_ONLY_SYNTHETIC_EPOCHS_AND_BLOCKS",
        "status": "STOPPED", "exit_reason": "COLLECTOR_EXIT_0",
        "owner_finished_epoch": owner_finished_epoch,
        "collector_started_epoch": 900.0, "collector_pid": 1234,
        "collector_exit_code": 0, "gate_supervisor_exit_code": 0,
        "collector_target_valid_seconds": 11100,
        "collector_argv": ["python3", "-u", str(collector_script), "run",
            "--out-dir", str(remote_root / "wrong" / "collector" if wrong_run else remote_out),
            "--duration", "11100"],
        "gate_argv": ["python3", str(remote_stage / "package/tools/chain_census/nodeonly_supervisor.py"),
            "--work-dir", str(remote_root)],
    }
    owner_path = tmp_path / "owner_state.json"
    owner_path.write_text(json.dumps(owner) + "\n")
    runtime_records = []
    for i, epoch in enumerate((1000.0, 6400.0, 11800.0)):
        block = 9000 + i
        block_hash = _h(str(i + 1))
        head = {"type": "head", "number": block, "hash": block_hash,
                "timestamp": int(epoch), "received_epoch": epoch - 0.5}
        if missing_head_hash and i == 1:
            head.pop("hash")
        footer = {"type": "block_footer", "block_number": block, "block_hash": block_hash,
                  "block_timestamp": int(epoch), "received_epoch": epoch - 0.5,
                  "evaluation_node_epoch": epoch - 0.4, "consumer_lag_s": 0.5,
                  "complete": True, "status": "COMPLETE", "evaluation_count": 0,
                  "epoch": epoch}
        runtime_records.extend((head, footer))
    runtime_path = local_run / "runtime_evidence.jsonl"
    runtime_path.write_text("".join(json.dumps(record) + "\n" for record in runtime_records))
    eval_path = local_run / "evaluations.jsonl"; eval_path.write_text("")
    api_path = local_run / "api_poll_evidence.jsonl"; api_path.write_text("")
    gaps_path = local_run / "sampling_gaps.jsonl"; gaps_path.write_text("")
    manifest_path = package / "source_manifest.json"
    interface_path = package / "runtime_interface.json"
    collector_source = package / "tools/chain_census/t009_shadowfiller.py"
    owner_source = package / "tools/chain_census/t009_nodeactivate_owner.py"
    bound_paths = {
        "runtime_evidence.jsonl": runtime_path,
        "evaluations.jsonl": eval_path,
        "api_poll_evidence.jsonl": api_path,
        "sampling_gaps.jsonl": gaps_path,
        "owner_state.json": owner_path,
    }
    evidence = {}
    for basename, path in bound_paths.items():
        digest = hashlib.sha256()
        size = 0
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk); size += len(chunk)
        evidence[basename] = {"sha256": digest.hexdigest(), "bytes": size}
    manifest = json.loads(manifest_path.read_text())
    digest = hashlib.sha256()
    with manifest_path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    manifest_sha = digest.hexdigest()
    execution_record = {
        "fixture_class": "TEST_ONLY_SYNTHETIC_EPOCHS_AND_BLOCKS",
        "run_root": str(remote_root), "stage_root": str(remote_stage),
        "local_run_root": str(local_run.resolve()),
        "collector_source_sha256": manifest["collector_source_sha256"],
        "owner_source_sha256": manifest["owner_source_sha256"],
        "source_manifest_sha256": manifest_sha,
        "runtime_interface_sha256": aggregator_module.sha256_path(interface_path),
        "accepted_commit": manifest["commit"], "evidence": evidence,
    }
    execution_path = tmp_path / "execution_record.json"
    execution_path.write_text(json.dumps(execution_record) + "\n")
    if tamper_before_load:
        with runtime_path.open("a", encoding="utf-8") as f:
            f.write(" ")
    agg = FinalEVAggregator(
        eval_path=eval_path, api_poll_path=api_path, block_footers_path=runtime_path,
        owner_status_path=owner_path,
        source_manifest_path=manifest_path,
        execution_record_path=execution_path,
        collector_source_path=collector_source,
        runtime_interface_path=interface_path,
        owner_source_path=owner_source,
        run_root=local_run, sampling_gaps_path=gaps_path,
    )
    return agg, runtime_path


def test_packetresume_test_only_stopped_three_hour_classifies_duration_and_parent_hash_separately(tmp_path: Path):
    agg, _ = _packetresume_test_only_fixture(tmp_path)
    agg.load_inputs()
    result = agg.verify_window_and_provenance()
    assert result.is_3h_duration_satisfied is True
    assert result.window_duration_seconds == 10800.0
    assert result.head_footer_binding_proven is True
    assert result.parent_hash_chain_valid is False
    assert result.parent_hash_chain_status == "UNAVAILABLE_PARENT_HASH_ABSENT"
    assert result.owner_terminal_status == "STOPPED"
    assert result.owner_terminal_bound is True
    assert result.is_window_qualified is True
    assert result.window_verdict == "PARENT_HASH_UNAVAILABLE_HEADER_FOOTER_SEQUENCE_VERIFIED"


def test_packetresume_test_only_missing_hash_or_wrong_run_path_rejected(tmp_path: Path):
    missing, _ = _packetresume_test_only_fixture(tmp_path / "missing", missing_head_hash=True)
    missing.load_inputs(); missing_result = missing.verify_window_and_provenance()
    assert missing_result.is_3h_duration_satisfied is True
    assert missing_result.head_footer_binding_proven is False
    assert missing_result.is_window_qualified is False
    assert missing_result.invalid_input_count > 0

    mismatch, _ = _packetresume_test_only_fixture(tmp_path / "mismatch", wrong_run=True)
    mismatch.load_inputs(); mismatch_result = mismatch.verify_window_and_provenance()
    assert mismatch_result.is_3h_duration_satisfied is True
    assert mismatch_result.source_run_bound is False
    assert mismatch_result.is_window_qualified is False


def test_packetresume_test_only_late_owner_and_post_capture_raw_mutation_rejected(tmp_path: Path):
    late, _ = _packetresume_test_only_fixture(tmp_path / "late", owner_finished_epoch=11799.0)
    late.load_inputs(); late_result = late.verify_window_and_provenance()
    assert late_result.is_3h_duration_satisfied is True
    assert late_result.owner_terminal_bound is False
    assert late_result.is_window_qualified is False

    changed, runtime_path = _packetresume_test_only_fixture(tmp_path / "changed")
    changed.load_inputs()
    with runtime_path.open("a", encoding="utf-8") as f:
        f.write(" ")
    changed_result = changed.verify_window_and_provenance()
    assert changed_result.is_3h_duration_satisfied is True
    assert changed_result.active_mutating_detected is True
    assert changed_result.is_window_qualified is False

    prechanged, _ = _packetresume_test_only_fixture(tmp_path / "prechanged", tamper_before_load=True)
    prechanged.load_inputs(); prechanged_result = prechanged.verify_window_and_provenance()
    assert prechanged_result.is_3h_duration_satisfied is True
    assert prechanged_result.source_run_bound is False
    assert prechanged_result.is_window_qualified is False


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
        "type": "block_footer",
        "block_number": 83470000,
        "block_hash": _h("1"),
        "parent_hash": _h("0"),
        "block_timestamp": 1000,
        "epoch": 1000.0,
        "run_id": "test_run_1",
        "source_id": "source-test",
        "consumer_lag_s": 0.1,
        "complete": True,
        "status": "COMPLETE",
        "evaluation_count": 0,
    }
    f2 = {
        "type": "block_footer",
        "block_number": 83470005,  # Gap: blocks 83470001..83470004 missing!
        "block_hash": _h("2"),
        "parent_hash": _h("1"),
        "block_timestamp": 12000,
        "epoch": 12000.0,  # 11000s duration (>= 10800s)
        "run_id": "test_run_1",
        "source_id": "source-test",
        "consumer_lag_s": 0.1,
        "complete": True,
        "status": "COMPLETE",
        "evaluation_count": 0,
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
        "type": "block_footer",
        "block_number": 83470000,
        "block_hash": _h("1"),
        "parent_hash": _h("0"),
        "block_timestamp": 1000,
        "epoch": 1000.0,
        "run_id": "default_run",  # Unqualified!
        "source_id": "source-test",
        "consumer_lag_s": 0.1,
        "complete": True,
        "status": "COMPLETE",
        "evaluation_count": 0,
    }
    f2_default = {
        "type": "block_footer",
        "block_number": 83470001,
        "block_hash": _h("2"),
        "parent_hash": _h("1"),
        "block_timestamp": 12000,
        "epoch": 12000.0,
        "run_id": "default_run",
        "source_id": "source-test",
        "consumer_lag_s": 0.1,
        "complete": True,
        "status": "COMPLETE",
        "evaluation_count": 0,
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
        "type": "block_footer",
        "block_number": 83477000,
        "block_hash": _h("1"),
        "parent_hash": _h("0"),
        "block_timestamp": 1791479000,
        "epoch": 1791479009.37,
        "run_id": "run_attempt_short",
        "source_id": "source-test",
        "consumer_lag_s": 0.1,
        "complete": True,
        "status": "COMPLETE",
        "evaluation_count": 0,
    }
    f2 = {
        "type": "block_footer",
        "block_number": 83477500,
        "block_hash": _h("2"),
        "parent_hash": _h("1"),
        "block_timestamp": 1791479294,
        "epoch": 1791479304.07,  # 294.7 seconds later
        "run_id": "run_attempt_short",
        "source_id": "source-test",
        "consumer_lag_s": 0.1,
        "complete": True,
        "status": "COMPLETE",
        "evaluation_count": 0,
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
        "type": "block_footer",
        "block_number": 83477000,
        "block_hash": _h("1"),
        "parent_hash": _h("0"),
        "block_timestamp": 1791470000,
        "epoch": 1791470000.0,
        "run_id": "run_A",
        "source_id": "source-test",
        "consumer_lag_s": 0.1,
        "complete": True,
        "status": "COMPLETE",
        "evaluation_count": 0,
    }
    f2 = {
        "type": "block_footer",
        "block_number": 83488000,
        "block_hash": _h("2"),
        "parent_hash": _h("1"),
        "block_timestamp": 1791482000,
        "epoch": 1791482000.0,  # 12000s duration (>= 10800s)
        "run_id": "run_B",  # Different run_id!
        "source_id": "source-test",
        "consumer_lag_s": 0.1,
        "complete": True,
        "status": "COMPLETE",
        "evaluation_count": 0,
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
    assert summary.net_unviable_orders_count == 0
    assert summary.net_unknown_orders_count == 2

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
