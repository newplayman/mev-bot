#!/usr/bin/env python3
"""
Unit tests for T009 UniswapX Receipt Accounting and Offline Reconciliation Tool.

Tests all required edge and failure modes:
1. multiorder same tx gas (single gas total, per-order allocation UNKNOWN)
2. failedreceipt (status=0 rejected)
3. wronghash/block (txHash, blockHash, blockNumber mismatches rejected)
4. duplicate conflict (duplicate logIndex conflict rejected)
5. dirtyTransfer (high 12 bytes dirty padding and removed logs rejected)
6. missinggasprice (effectiveGasPrice absent handled gracefully)
7. missingnativeflow (no zero default when tx body/traces absent)
8. fee-on-transfer unobserved balance (cash impact UNKNOWN without snapshots)
9. real captured inputs accounting (full end-to-end reconciliation)
10. metric degeneracy self-detection (records < 1 flagged as DEGENERATE)
11. official sources sha256 and anchor verification
"""

import os
import sys
import json
import pytest
from pathlib import Path

# Ensure repo root is on sys.path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.chain_census.t009_uniswapx_receipts import (
    decode_fill_event,
    decode_transfer_event,
    account_single_receipt,
    run_receipt_accounting,
    compute_official_source_hashes,
    is_zero_padded_address,
    normalize_address,
    ROBINHOOD_CHAIN_ID,
    REACTOR_ADDRESS_CANONICAL,
    FILL_EVENT_TOPIC0,
    TRANSFER_EVENT_TOPIC0,
    OFFICIAL_SOURCES_PROOFS,
)

SAMPLE_TX_HASH = "0x11d2aa2b3cbe05687df276f418b2340135523b585eaf88fecfc5477194ba8a27"
SAMPLE_BLOCK_HASH = "0x5407e4bbc8607115181775138b33a1b2e978cb341b9258427b42d94c9de85e34"
SAMPLE_BLOCK_NUM = 83188846
SAMPLE_ORDER_HASH_1 = "0x66cc88cfd721c9ec08d2bd3b50aa41b11e0019cc3a37b7df5e3e6fc866e81db3"
SAMPLE_ORDER_HASH_2 = "0x77dd88cfd721c9ec08d2bd3b50aa41b11e0019cc3a37b7df5e3e6fc866e81dc4"
SAMPLE_FILLER_ADDR = "0xbec4ae1d903434bc4de512d8d507ceb52ac6bb46"
SAMPLE_SWAPPER_ADDR = "0xeb1aa0beaacb1afe87a98049618790801e4f9688"
SAMPLE_RECIPIENT_ADDR = "0x1111111111111111111111111111111111111111"
SAMPLE_SENDER_ADDR = "0xd206704a8478314904f8fea8f2ecda2600280acb"
SAMPLE_TOKEN_ADDR = "0x5fc5360ddb0c410940381f212261e40eb1bb1b2e"


def make_fill_log(
    order_hash=SAMPLE_ORDER_HASH_1,
    filler=SAMPLE_FILLER_ADDR,
    swapper=SAMPLE_SWAPPER_ADDR,
    nonce=1001,
    log_index="0x3d",
    reactor=REACTOR_ADDRESS_CANONICAL,
    dirty_filler=False,
    dirty_swapper=False,
    removed=False
):
    filler_hex = filler.lower().replace("0x", "")
    swapper_hex = swapper.lower().replace("0x", "")
    t2_pad = "ff0000000000000000000000" if dirty_filler else "000000000000000000000000"
    t3_pad = "ee0000000000000000000000" if dirty_swapper else "000000000000000000000000"
    return {
        "address": reactor,
        "topics": [
            FILL_EVENT_TOPIC0,
            order_hash,
            f"0x{t2_pad}{filler_hex}",
            f"0x{t3_pad}{swapper_hex}"
        ],
        "data": hex(nonce),
        "logIndex": log_index,
        "removed": removed
    }


def make_transfer_log(
    token=SAMPLE_TOKEN_ADDR,
    from_addr=SAMPLE_SWAPPER_ADDR,
    to_addr=SAMPLE_FILLER_ADDR,
    amount=5000000,
    log_index="0x10",
    dirty_from=False,
    dirty_to=False,
    removed=False
):
    from_hex = from_addr.lower().replace("0x", "")
    to_hex = to_addr.lower().replace("0x", "")
    t1_pad = "aa0000000000000000000000" if dirty_from else "000000000000000000000000"
    t2_pad = "bb0000000000000000000000" if dirty_to else "000000000000000000000000"
    return {
        "address": token,
        "topics": [
            TRANSFER_EVENT_TOPIC0,
            f"0x{t1_pad}{from_hex}",
            f"0x{t2_pad}{to_hex}"
        ],
        "data": hex(amount),
        "logIndex": log_index,
        "removed": removed
    }


def make_receipt_record(
    status="0x1",
    gas_used="0xc4433",
    effective_gas_price="0x13207c0",
    tx_hash=SAMPLE_TX_HASH,
    block_number=hex(SAMPLE_BLOCK_NUM),
    block_hash=SAMPLE_BLOCK_HASH,
    logs=None,
    tx_from=SAMPLE_SENDER_ADDR,
    tx_to=SAMPLE_FILLER_ADDR,
    transaction_body=None
):
    if logs is None:
        logs = [
            make_fill_log(),
            make_transfer_log()
        ]
    rec = {
        "tx_hash": tx_hash,
        "receipt_response": {
            "result": {
                "transactionHash": tx_hash,
                "blockHash": block_hash,
                "blockNumber": block_number,
                "status": status,
                "from": tx_from,
                "to": tx_to,
                "gasUsed": gas_used,
                "effectiveGasPrice": effective_gas_price,
                "logs": logs
            }
        }
    }
    if transaction_body is not None:
        rec["transaction"] = transaction_body
    return rec


def test_multiorder_same_tx_gas():
    """Verify multiple Fill in same transaction keeps one gas total and per-order allocation UNKNOWN."""
    fill1 = make_fill_log(order_hash=SAMPLE_ORDER_HASH_1, log_index="0x1")
    fill2 = make_fill_log(order_hash=SAMPLE_ORDER_HASH_2, log_index="0x2")
    tf1 = make_transfer_log(log_index="0x3")
    record = make_receipt_record(
        gas_used="0x1000",
        effective_gas_price="0x20",
        logs=[fill1, fill2, tf1]
    )
    acc = account_single_receipt(record)
    assert acc.validation_status == "VALID"
    assert acc.matched_fills_count == 2
    # Single gas total preserved: 0x1000 = 4096, 0x20 = 32 => 4096 * 32 = 131072 wei
    assert acc.gas_cost_l2_wei == 4096 * 32
    # Per-order gas allocation must be UNKNOWN
    assert acc.per_order_gas_allocation["status"] == "UNKNOWN"
    assert acc.per_order_gas_allocation["allocation_wei"] is None
    assert "Multiple Fill events (2)" in acc.per_order_gas_allocation["reason"]


def test_failed_receipt():
    """Verify failed receipt (status=0) is strictly rejected as INVALID."""
    record = make_receipt_record(status="0x0")
    acc = account_single_receipt(record)
    assert acc.validation_status == "INVALID"
    assert acc.receipt_status == 0
    assert any("Receipt status indicates failure: 0 != 1" in err for err in acc.validation_errors)


def test_wrong_hash_or_block():
    """Verify txHash, blockHash, or blockNumber mismatches against expected fill are rejected."""
    expected_fill = {
        "tx_hash": SAMPLE_TX_HASH,
        "block_number": SAMPLE_BLOCK_NUM,
        "block_hash": SAMPLE_BLOCK_HASH,
        "order_hash": SAMPLE_ORDER_HASH_1
    }

    # 1. Wrong tx_hash
    rec_wrong_tx = make_receipt_record(tx_hash="0x2222222222222222222222222222222222222222222222222222222222222222")
    acc_wrong_tx = account_single_receipt(rec_wrong_tx, expected_fill)
    assert acc_wrong_tx.validation_status == "INVALID"
    assert any("txHash mismatch" in err for err in acc_wrong_tx.validation_errors)

    # 2. Wrong block_number
    rec_wrong_blk = make_receipt_record(block_number="0x999999")
    acc_wrong_blk = account_single_receipt(rec_wrong_blk, expected_fill)
    assert acc_wrong_blk.validation_status == "INVALID"
    assert any("blockNumber mismatch" in err for err in acc_wrong_blk.validation_errors)

    # 3. Wrong block_hash
    rec_wrong_bhash = make_receipt_record(block_hash="0x0000000000000000000000000000000000000000000000000000000000000000")
    acc_wrong_bhash = account_single_receipt(rec_wrong_bhash, expected_fill)
    assert acc_wrong_bhash.validation_status == "INVALID"
    assert any("blockHash mismatch" in err for err in acc_wrong_bhash.validation_errors)


def test_duplicate_conflict():
    """Verify duplicate Fill logIndex conflicts within the same receipt are rejected."""
    fill1 = make_fill_log(order_hash=SAMPLE_ORDER_HASH_1, log_index="0x3d")
    fill2 = make_fill_log(order_hash=SAMPLE_ORDER_HASH_1, log_index="0x3d")  # Duplicate index!
    record = make_receipt_record(logs=[fill1, fill2])
    acc = account_single_receipt(record)
    assert acc.validation_status == "INVALID"
    assert any("Duplicate Fill logIndex conflicts detected" in err for err in acc.validation_errors)


def test_dirty_transfer():
    """Verify ERC20 Transfer logs with dirty padding or removed status are rejected."""
    dirty_from_log = make_transfer_log(dirty_from=True, log_index="0x1")
    dirty_to_log = make_transfer_log(dirty_to=True, log_index="0x2")
    removed_log = make_transfer_log(removed=True, log_index="0x3")

    dt1 = decode_transfer_event(dirty_from_log)
    assert not dt1.is_valid
    assert "Dirty padding in from address" in dt1.error_reason

    dt2 = decode_transfer_event(dirty_to_log)
    assert not dt2.is_valid
    assert "Dirty padding in to address" in dt2.error_reason

    dt3 = decode_transfer_event(removed_log)
    assert not dt3.is_valid
    assert "Transfer log marked removed" in dt3.error_reason


def test_missing_gas_price():
    """Verify receipt with missing effectiveGasPrice is handled safely and flagged."""
    record = make_receipt_record(effective_gas_price=None)
    acc = account_single_receipt(record)
    assert acc.validation_status == "INVALID"
    assert acc.effective_gas_price_wei is None
    assert acc.gas_cost_l2_wei is None
    assert any("EffectiveGasPrice missing from receipt" in err for err in acc.validation_errors)


def test_missing_native_flow():
    """Verify missing transaction body/traces yields UNKNOWN native flow without zero default."""
    record = make_receipt_record(transaction_body=None)
    acc = account_single_receipt(record)
    assert acc.native_flow_analysis["status"] == "UNKNOWN"
    assert acc.native_flow_analysis["value_wei"] is None
    assert "no zero default" in acc.native_flow_analysis["reason"]


def test_fee_on_transfer_unobserved_balance():
    """Verify Fee-on-transfer is flagged as UNKNOWN without actual balance snapshots."""
    record = make_receipt_record()
    acc = account_single_receipt(record)
    assert acc.fee_on_transfer_assessment["status"] == "UNKNOWN"
    assert "without actual balance snapshots" in acc.fee_on_transfer_assessment["reason"]


def test_integer_balance_deltas_and_roles():
    """Verify integer balance deltas sum up accurately without controller inference."""
    tf1 = make_transfer_log(
        from_addr=SAMPLE_SWAPPER_ADDR,
        to_addr=SAMPLE_FILLER_ADDR,
        amount=1000000,
        log_index="0x1"
    )
    tf2 = make_transfer_log(
        from_addr=SAMPLE_FILLER_ADDR,
        to_addr=SAMPLE_RECIPIENT_ADDR,
        amount=950000,
        log_index="0x2"
    )
    fill = make_fill_log(
        order_hash=SAMPLE_ORDER_HASH_1,
        filler=SAMPLE_FILLER_ADDR,
        swapper=SAMPLE_SWAPPER_ADDR,
        log_index="0x3"
    )
    record = make_receipt_record(logs=[tf1, tf2, fill])
    acc = account_single_receipt(record)
    assert acc.validation_status == "VALID"

    deltas = acc.address_token_balance_deltas
    tok = SAMPLE_TOKEN_ADDR.lower()
    # Swapper sent 1000000 => delta is -1000000
    assert deltas[SAMPLE_SWAPPER_ADDR.lower()][tok] == -1000000
    # Filler received 1000000, sent 950000 => net delta is +50000
    assert deltas[SAMPLE_FILLER_ADDR.lower()][tok] == 50000
    # Recipient received 950000 => delta is +950000
    assert deltas[SAMPLE_RECIPIENT_ADDR.lower()][tok] == 950000

    # Participant roles distinguished
    assert "swapper" in acc.participant_roles[SAMPLE_SWAPPER_ADDR.lower()]
    assert "filler" in acc.participant_roles[SAMPLE_FILLER_ADDR.lower()]
    assert "recipient" in acc.participant_roles[SAMPLE_RECIPIENT_ADDR.lower()]


def test_metric_degeneracy_detection(tmp_path):
    """Verify tool detects and flags near-zero or empty sample sets as DEGENERATE."""
    empty_inputs = tmp_path / "empty_inputs.json"
    empty_inputs.write_text(json.dumps({"records": [], "expected_fills": []}))

    out_dir = tmp_path / "out"
    delivery = run_receipt_accounting(
        receipt_inputs_path=empty_inputs,
        out_dir=out_dir
    )
    summary = delivery["summary"]
    assert summary["total_records_processed"] == 0
    assert summary["metric_degeneracy"]["records_degenerate"] is True
    assert summary["metric_degeneracy"]["fills_degenerate"] is True
    assert summary["metric_degeneracy"]["transfers_degenerate"] is True
    assert any("[DEGENERATE]" in v for v in delivery["dynamic_verdicts"])


def test_official_sources_sha_and_anchors():
    """Verify official source proofs and anchors."""
    sources_dir = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_sources")
    if sources_dir.exists():
        proofs = compute_official_source_hashes(sources_dir)
        for fn in ["BaseReactor.sol", "ResolvedOrderLib.sol", "CurrencyLibrary.sol", "ReactorEvents.sol"]:
            assert fn in proofs
            assert proofs[fn]["file_present"] is True
            assert proofs[fn]["sha256_match"] is True


def test_real_captured_inputs_accounting():
    """Verify end-to-end accounting on the primary captured inputs file."""
    inputs_p = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_receipt_inputs.json")
    if not inputs_p.exists():
        pytest.skip("Primary captured input file not present")

    delivery = run_receipt_accounting(receipt_inputs_path=inputs_p)
    assert delivery["summary"]["total_records_processed"] == 10
    assert delivery["summary"]["valid_receipts_count"] == 10
    assert delivery["summary"]["total_valid_fills"] == 10
    assert delivery["summary"]["total_valid_transfers"] == 116
    assert delivery["summary"]["total_gas_l2_wei"] == 144555121310000
    assert delivery["summary"]["metric_degeneracy"]["total_degenerate_metrics"] == 0
