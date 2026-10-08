#!/usr/bin/env python3
"""
Unit tests for T009/T010 Actual Fill Cashflows and Gas Ledger Analysis.
Strictly offline, foreground-only, retaining all created fixture directories under external TMPDIR.
Tests cover:
- malformedtopic
- hash mismatch
- dupFill
- cumulative gas vs receipt gasUsed segregation
- different token safe delta guard (cannot sum/diff distinct tokens)
- native ETH unknown trace guard
- actual source guard (missing file -> NOT_RUN)
- synthetic vs actual partition tables
- degenerate sample size detection
- dynamic verdict assembly without pre-cooked sentences
"""

import copy
import json
import os
import sys
import tempfile
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.chain_census.t009_actual_fill_cashflows import (
    CHAIN_ID_EXPECTED_INT,
    NATIVE_CURRENCY_ADDRESS,
    TOPIC_ERC20_TRANSFER,
    TOPIC_REACTOR_FILL,
    TokenDenominationMismatchError,
    analyze_cohort_fill_cashflows,
    analyze_single_fill_receipt,
    clean_hex_address,
    format_criterion,
    parse_erc20_transfer_log,
    parse_fill_event_log,
    safe_token_delta,
)

RECEIPTS_ACTUAL_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_primary_three_fill_receipts_actual.json"
)
PREFIX_CHECK_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_primary_node_prefix_fill_1353Z_independent_check.json"
)
NODEPAIRED_CHECK_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_primary_nodepaired_prefix_independent_check.json"
)


def create_retained_tmpdir(prefix: str = "t010_test_") -> Path:
    """Create a temporary directory under external TMPDIR without any cleanup or deletion."""
    base_tmp = os.environ.get("TMPDIR", "/Volumes/My Passport/Local-Migrations/codex-t2/tmp")
    p = Path(tempfile.mkdtemp(prefix=prefix, dir=base_tmp))
    return p


def test_actual_production_data_end_to_end():
    """Verify end-to-end analysis on actual production artifacts."""
    out_dir = create_retained_tmpdir("actual_prod_run_")
    result = analyze_cohort_fill_cashflows(
        receipts_path=RECEIPTS_ACTUAL_PATH,
        prefix_path=PREFIX_CHECK_PATH,
        nodepaired_path=NODEPAIRED_CHECK_PATH,
        out_dir=out_dir,
        fixture_mode=False,
    )
    
    assert result["partition"] == "ACTUAL_PRODUCTION"
    assert result["sample_size"] == 3
    assert result["is_sample_degenerate"] is True
    assert "DEGENERATE" in result["degenerate_statement"]
    assert result["chain_id"] == CHAIN_ID_EXPECTED_INT
    assert len(result["tx_rows"]) == 3
    
    # Check gas fee in wei matches sum
    sum_fee = sum(r["gas_ledger"]["execution_gas_fee_wei"] for r in result["tx_rows"])
    assert result["gas_aggregate_wei"]["total_execution_gas_fee_wei"] == sum_fee
    assert sum_fee == 119420401018000
    
    # Check artifact outputs exist in out_dir
    assert (out_dir / "t009_actual_fill_cashflows_report.json").exists()
    assert (out_dir / "t009_actual_fill_cashflows_table.json").exists()
    assert (out_dir / "REPORT_T010_ACTUAL_FILL_CASHFLOWS_CN.md").exists()


def test_malformed_topic_rejections():
    """Test malformed Fill topic validations (count != 4 or incorrect topic0)."""
    # Malformed count (<4)
    log_too_few = {
        "address": "0x000000007a1c8e570011eedf86a2a35593013cba",
        "topics": [TOPIC_REACTOR_FILL, "0x" + "11" * 32],
        "data": "0x01",
    }
    with pytest.raises(ValueError, match="malformed_fill_topic_count"):
        parse_fill_event_log(log_too_few)
        
    # Malformed topic0
    log_wrong_topic0 = {
        "address": "0x000000007a1c8e570011eedf86a2a35593013cba",
        "topics": [
            "0x0000000000000000000000000000000000000000000000000000000000000000",
            "0x" + "11" * 32,
            "0x" + "00" * 12 + "22" * 20,
            "0x" + "00" * 12 + "33" * 20,
        ],
        "data": "0x01",
    }
    with pytest.raises(ValueError, match="malformed_fill_topic0"):
        parse_fill_event_log(log_wrong_topic0)


def test_hash_mismatch_detection():
    """Test mismatch detection for order_hash and tx_hash."""
    with open(RECEIPTS_ACTUAL_PATH, "r") as f:
        data = json.load(f)
    row0 = copy.deepcopy(data["receipt_rows"][0])
    
    # Intentionally corrupt transactionHash
    row0["receipt"]["transactionHash"] = "0x" + "99" * 32
    
    with open(PREFIX_CHECK_PATH, "r") as f:
        pref = json.load(f)
    pref_map = {r["order_hash"].lower(): r for r in pref["rows"]}
    
    with open(NODEPAIRED_CHECK_PATH, "r") as f:
        node = json.load(f)
    node_map = {r["order_hash"].lower(): r for r in node["rows"]}
    
    analyzed = analyze_single_fill_receipt(
        row_data=row0,
        prefix_map=pref_map,
        nodepaired_map=node_map,
        chain_id_observed=CHAIN_ID_EXPECTED_INT,
        row_index=0,
    )
    
    tx_match_crit = next(c for c in analyzed["criteria"] if c["criterion_name"] == "transaction_hash_match")
    assert tx_match_crit["passed"] is False
    assert tx_match_crit["verdict"] == "FAIL"
    assert tx_match_crit["raw_difference"] == "HASH_MISMATCH"


def test_duplicate_fill_rejection():
    """Test duplicate Fill event rejection (dupFill)."""
    with open(RECEIPTS_ACTUAL_PATH, "r") as f:
        data = json.load(f)
    row0 = copy.deepcopy(data["receipt_rows"][0])
    
    # Duplicate the Fill log in receipt logs
    fill_log = [l for l in row0["receipt"]["logs"] if l.get("topics") and l["topics"][0].lower() == TOPIC_REACTOR_FILL][0]
    row0["receipt"]["logs"].append(copy.deepcopy(fill_log))
    
    with open(PREFIX_CHECK_PATH, "r") as f:
        pref = json.load(f)
    pref_map = {r["order_hash"].lower(): r for r in pref["rows"]}
    
    with open(NODEPAIRED_CHECK_PATH, "r") as f:
        node = json.load(f)
    node_map = {r["order_hash"].lower(): r for r in node["rows"]}
    
    with pytest.raises(ValueError, match="duplicate_fill_events"):
        analyze_single_fill_receipt(
            row_data=row0,
            prefix_map=pref_map,
            nodepaired_map=node_map,
            chain_id_observed=CHAIN_ID_EXPECTED_INT,
            row_index=0,
        )


def test_cumulative_gas_confusion_guard():
    """Verify gasUsed is strictly segregated from cumulativeGasUsed."""
    with open(RECEIPTS_ACTUAL_PATH, "r") as f:
        data = json.load(f)
    row0 = data["receipt_rows"][0]
    
    gas_used = int(row0["receipt"]["gasUsed"], 16)
    cumulative_gas = int(row0["receipt"]["cumulativeGasUsed"], 16)
    eff_price = int(row0["receipt"]["effectiveGasPrice"], 16)
    
    # Cumulative gas must exceed gasUsed because previous txs ran in block
    assert cumulative_gas > gas_used
    diff_gas = cumulative_gas - gas_used
    assert diff_gas == 791172
    
    # Correct execution fee uses gasUsed, NOT cumulativeGasUsed
    correct_fee = gas_used * eff_price
    wrong_fee = cumulative_gas * eff_price
    assert wrong_fee != correct_fee
    assert wrong_fee - correct_fee == diff_gas * eff_price


def test_different_token_safe_delta_guard():
    """Verify that different token denominations cannot be subtracted or summed together."""
    token_a = "0x98096d17e191b3da1d5f99a6d7b3584351b11e18"
    token_b = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    
    # Same token works
    diff_same = safe_token_delta(token_a, 1000, token_a, 400)
    assert diff_same == 600
    
    # Different token raises TokenDenominationMismatchError
    with pytest.raises(TokenDenominationMismatchError, match="cannot_sum_or_diff_different_tokens"):
        safe_token_delta(token_a, 1000, token_b, 400)


def test_native_eth_cashflow_unknown_guard():
    """Verify native ETH output delivery without internal call trace is marked UNKNOWN."""
    with open(RECEIPTS_ACTUAL_PATH, "r") as f:
        data = json.load(f)
    row0 = data["receipt_rows"][0]
    
    with open(PREFIX_CHECK_PATH, "r") as f:
        pref = json.load(f)
    pref_map = {r["order_hash"].lower(): r for r in pref["rows"]}
    
    with open(NODEPAIRED_CHECK_PATH, "r") as f:
        node = json.load(f)
    node_map = {r["order_hash"].lower(): r for r in node["rows"]}
    
    analyzed = analyze_single_fill_receipt(
        row_data=row0,
        prefix_map=pref_map,
        nodepaired_map=node_map,
        chain_id_observed=CHAIN_ID_EXPECTED_INT,
        row_index=0,
    )
    
    out_rec = analyzed["directed_cashflows"]["output_reconciliation"]
    assert out_rec["token_type"] == "NATIVE_ETH"
    assert out_rec["token_address"] == NATIVE_CURRENCY_ADDRESS
    assert analyzed["directed_cashflows"]["profit_verdict"]["status"] == "UNKNOWN_UNVERIFIED"
    
    # Native ETH delivery trace criterion must fail / be UNKNOWN
    crit = next(c for c in analyzed["criteria"] if c["criterion_name"] == "swapper_native_eth_delivery_trace")
    assert crit["passed"] is False
    assert crit["observed_value"] == "NO_CALL_TRACE_AVAILABLE"
    assert crit["raw_difference"] == "UNKNOWN"


def test_actual_source_guard_missing_file():
    """Verify source guard when input file is not found (returns NOT_RUN)."""
    non_existent = Path("/non/existent/path/to/receipts_not_found.json")
    out_dir = create_retained_tmpdir("missing_input_test_")
    
    result = analyze_cohort_fill_cashflows(
        receipts_path=non_existent,
        prefix_path=PREFIX_CHECK_PATH,
        nodepaired_path=NODEPAIRED_CHECK_PATH,
        out_dir=out_dir,
    )
    
    assert result["execution_status"] == "NOT_RUN"
    assert "Input receipts file not found" in result["reason"]
    assert result["degenerate_flag"] == "DEGENERATE"
    assert (out_dir / "t009_actual_fill_cashflows_missing.json").exists()


def test_synthetic_vs_actual_partition_tables():
    """Verify that synthetic fixture mode vs actual production mode are strictly partitioned."""
    out_synth = create_retained_tmpdir("synth_mode_")
    res_synth = analyze_cohort_fill_cashflows(
        receipts_path=RECEIPTS_ACTUAL_PATH,
        prefix_path=PREFIX_CHECK_PATH,
        nodepaired_path=NODEPAIRED_CHECK_PATH,
        out_dir=out_synth,
        fixture_mode=True,
    )
    assert res_synth["partition"] == "SYNTHETIC_FIXTURE"
    with open(out_synth / "t009_actual_fill_cashflows_table.json") as f:
        synth_table = json.load(f)
    assert synth_table["partition"] == "SYNTHETIC_FIXTURE"
    
    out_actual = create_retained_tmpdir("actual_mode_")
    res_actual = analyze_cohort_fill_cashflows(
        receipts_path=RECEIPTS_ACTUAL_PATH,
        prefix_path=PREFIX_CHECK_PATH,
        nodepaired_path=NODEPAIRED_CHECK_PATH,
        out_dir=out_actual,
        fixture_mode=False,
    )
    assert res_actual["partition"] == "ACTUAL_PRODUCTION"
    with open(out_actual / "t009_actual_fill_cashflows_table.json") as f:
        actual_table = json.load(f)
    assert actual_table["partition"] == "ACTUAL_PRODUCTION"


def test_dynamic_verdict_assembly_flips_on_data():
    """Verify that verdicts are dynamically assembled without pre-cooked conclusion strings."""
    c_pass = format_criterion(
        name="dummy_test",
        passed=True,
        observed=100,
        expected=100,
        raw_diff=0,
        note="nominal",
    )
    assert c_pass["verdict"] == "PASS"
    assert "判定=PASS" in c_pass["statement"]
    assert "raw差值=0" in c_pass["statement"]
    
    c_fail = format_criterion(
        name="dummy_test",
        passed=False,
        observed=80,
        expected=100,
        raw_diff=-20,
        note="deficient",
    )
    assert c_fail["verdict"] == "FAIL"
    assert "判定=FAIL" in c_fail["statement"]
    assert "raw差值=-20" in c_fail["statement"]
