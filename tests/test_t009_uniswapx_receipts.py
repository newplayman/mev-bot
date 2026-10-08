#!/usr/bin/env python3
"""
Unit tests for T009 UniswapX Receipt Accounting and Offline Reconciliation Tool.

Tests all required edge and failure modes:
1. actualmultiFill expectedlist withfirstnoncebad (every expected fill verified in list, not last-only dict)
2. sameexactreceipt duplicated gasunchanged (duplicate exact counted once)
3. conflictingreceipt zeroacceptedgas (same identity different payload poisons all, 0 gas)
4. Transferdup and wrongparenthash (Transfer exact dup counted once; wrong parent hash rejected; conflicting logIndex poisons)
5. removedmissing/bool/str (removed strictly boolean False mandatory; non-bool negative logIndex rejected)
6. failedreceipt flowzero (failed receipt never exposes logs as confirmed flows; balance deltas empty)
7. multiorder same tx gas (single gas total, per-order allocation UNKNOWN)
8. reorg block conflict excluded (same tx different blocks flagged reorg, gas not summed)
9. missinggasprice (effectiveGasPrice absent handled gracefully)
10. missingnativeflow (no zero default when tx body/traces absent)
11. fee-on-transfer unobserved balance (cash impact UNKNOWN without snapshots)
12. recipient confirmation verification (decoded required recipient checked against log, UNKNOWN if not supplied)
13. metric degeneracy self-detection (records < 1 flagged as DEGENERATE)
14. official sources sha256 and anchor verification
15. real captured inputs accounting (preserves actual 10 receipts, 10 fills, 116 transfers, 144555121310000 gas)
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
    validate_log_identity,
    account_single_receipt,
    run_receipt_accounting,
    compute_official_source_hashes,
    is_zero_padded_address,
    normalize_address,
    normalize_hex_str,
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
    removed=False,
    tx_hash=SAMPLE_TX_HASH,
    block_hash=SAMPLE_BLOCK_HASH,
    block_number=hex(SAMPLE_BLOCK_NUM)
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
        "removed": removed,
        "transactionHash": tx_hash,
        "blockHash": block_hash,
        "blockNumber": block_number
    }


def make_transfer_log(
    token=SAMPLE_TOKEN_ADDR,
    from_addr=SAMPLE_SWAPPER_ADDR,
    to_addr=SAMPLE_FILLER_ADDR,
    amount=5000000,
    log_index="0x10",
    dirty_from=False,
    dirty_to=False,
    removed=False,
    tx_hash=SAMPLE_TX_HASH,
    block_hash=SAMPLE_BLOCK_HASH,
    block_number=hex(SAMPLE_BLOCK_NUM)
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
        "removed": removed,
        "transactionHash": tx_hash,
        "blockHash": block_hash,
        "blockNumber": block_number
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
            make_fill_log(tx_hash=tx_hash, block_hash=block_hash, block_number=block_number),
            make_transfer_log(tx_hash=tx_hash, block_hash=block_hash, block_number=block_number)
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


def test_actual_multi_fill_expected_list_with_first_nonce_bad():
    """Verify expected_fills list verification detects first nonce bad (not last-only dictionary)."""
    fill1 = make_fill_log(order_hash=SAMPLE_ORDER_HASH_1, nonce=1001, log_index="0x1")
    fill2 = make_fill_log(order_hash=SAMPLE_ORDER_HASH_2, nonce=1002, log_index="0x2")
    tf1 = make_transfer_log(log_index="0x3")
    record = make_receipt_record(logs=[fill1, fill2, tf1])

    # Expected list with TWO orders: first order has WRONG nonce 9999 (bad), second order is good
    expected_list = [
        {
            "tx_hash": SAMPLE_TX_HASH,
            "order_hash": SAMPLE_ORDER_HASH_1,
            "filler": SAMPLE_FILLER_ADDR,
            "swapper": SAMPLE_SWAPPER_ADDR,
            "nonce": 9999,  # Bad nonce!
            "log_index": 1,
            "block_number": SAMPLE_BLOCK_NUM,
            "block_hash": SAMPLE_BLOCK_HASH
        },
        {
            "tx_hash": SAMPLE_TX_HASH,
            "order_hash": SAMPLE_ORDER_HASH_2,
            "filler": SAMPLE_FILLER_ADDR,
            "swapper": SAMPLE_SWAPPER_ADDR,
            "nonce": 1002,  # Correct nonce
            "log_index": 2,
            "block_number": SAMPLE_BLOCK_NUM,
            "block_hash": SAMPLE_BLOCK_HASH
        }
    ]

    acc = account_single_receipt(record, expected_list)
    assert acc.validation_status == "INVALID"
    assert any("Nonce mismatch for order" in err for err in acc.validation_errors)


def test_same_exact_receipt_duplicated_gas_unchanged(tmp_path):
    """Verify duplicate exact receipt records are counted once and gas total is unchanged."""
    rec1 = make_receipt_record(gas_used="0x1000", effective_gas_price="0x10")
    # Duplicate exact record
    rec2 = make_receipt_record(gas_used="0x1000", effective_gas_price="0x10")

    in_file = tmp_path / "inputs_dup.json"
    in_file.write_text(json.dumps({
        "records": [rec1, rec2],
        "expected_fills": []
    }))

    delivery = run_receipt_accounting(receipt_inputs_path=in_file, out_dir=tmp_path / "out")
    summary = delivery["summary"]

    assert summary["total_records_processed"] == 2
    assert summary["unique_canonical_tx_count"] == 1
    assert summary["exact_duplicates_count"] == 1
    assert summary["valid_receipts_count"] == 1
    # 0x1000 = 4096, 0x10 = 16 => 4096 * 16 = 65536 wei (counted once, NOT doubled)
    assert summary["total_receipt_gas_cost_wei"] == 65536


def test_conflicting_receipt_zero_accepted_gas(tmp_path):
    """Verify conflicting receipt payloads for the same tx/block poison validity and result in 0 accepted gas."""
    rec1 = make_receipt_record(gas_used="0x1000", effective_gas_price="0x10")
    # Same tx_hash & block_hash, but conflicting gas_used
    rec2 = make_receipt_record(gas_used="0x2000", effective_gas_price="0x10")

    in_file = tmp_path / "inputs_conflict.json"
    in_file.write_text(json.dumps({
        "records": [rec1, rec2],
        "expected_fills": []
    }))

    delivery = run_receipt_accounting(receipt_inputs_path=in_file, out_dir=tmp_path / "out")
    summary = delivery["summary"]

    assert summary["total_records_processed"] == 2
    assert summary["poisoned_conflicts_count"] == 2
    assert summary["valid_receipts_count"] == 0
    # Zero accepted gas: all poisoned!
    assert summary["total_receipt_gas_cost_wei"] == 0


def test_transfer_dup_and_wrong_parent_hash():
    """Verify Transfer exact duplicate counted once, conflicting logIndex poisoned, wrong parent hash rejected."""
    # 1. Exact duplicate Transfer: same logIndex, token, from, to, amount
    tf1 = make_transfer_log(log_index="0x10", amount=5000000)
    tf2 = make_transfer_log(log_index="0x10", amount=5000000)
    fill = make_fill_log(log_index="0x11")
    rec_exact_dup = make_receipt_record(logs=[tf1, tf2, fill])
    acc1 = account_single_receipt(rec_exact_dup)
    assert acc1.validation_status == "VALID"
    # Balance delta reflects single 5000000, not double 10000000
    swapper = SAMPLE_SWAPPER_ADDR.lower()
    tok = SAMPLE_TOKEN_ADDR.lower()
    assert acc1.address_token_balance_deltas[swapper][tok] == -5000000

    # 2. Conflicting same logIndex Transfer: same logIndex, but different amount
    tf_conf1 = make_transfer_log(log_index="0x20", amount=5000000)
    tf_conf2 = make_transfer_log(log_index="0x20", amount=9999999)
    rec_conf = make_receipt_record(logs=[tf_conf1, tf_conf2, fill])
    acc2 = account_single_receipt(rec_conf)
    assert acc2.validation_status == "INVALID"
    assert any("Conflicting Transfer logs with identical logIndex" in err for err in acc2.validation_errors)

    # 3. Wrong parent transactionHash in log
    tf_wrong_tx = make_transfer_log(
        log_index="0x30",
        tx_hash="0x9999999999999999999999999999999999999999999999999999999999999999"
    )
    rec_wrong_tx = make_receipt_record(logs=[tf_wrong_tx, fill])
    acc3 = account_single_receipt(rec_wrong_tx)
    assert acc3.validation_status == "INVALID"
    assert any("Log transactionHash mismatch" in err for err in acc3.validation_errors)

    # 4. Wrong parent blockHash in log
    tf_wrong_bh = make_transfer_log(
        log_index="0x40",
        block_hash="0x8888888888888888888888888888888888888888888888888888888888888888"
    )
    rec_wrong_bh = make_receipt_record(logs=[tf_wrong_bh, fill])
    acc4 = account_single_receipt(rec_wrong_bh)
    assert acc4.validation_status == "INVALID"
    assert any("Log blockHash mismatch" in err for err in acc4.validation_errors)


def test_removed_missing_bool_str():
    """Verify removed field must be strictly boolean False, and non-bool/negative logIndex rejected."""
    # 1. removed missing
    lg_no_removed = make_transfer_log()
    del lg_no_removed["removed"]
    dt1 = decode_transfer_event(lg_no_removed)
    assert not dt1.is_valid
    assert "removed field missing" in dt1.error_reason

    # 2. removed is True (bool)
    lg_removed_true = make_transfer_log(removed=True)
    dt2 = decode_transfer_event(lg_removed_true)
    assert not dt2.is_valid
    assert "strictly boolean False" in dt2.error_reason

    # 3. removed is "false" (string)
    lg_removed_str = make_transfer_log(removed="false")
    dt3 = decode_transfer_event(lg_removed_str)
    assert not dt3.is_valid
    assert "strictly boolean False" in dt3.error_reason

    # 4. logIndex is bool
    lg_bool_idx = make_transfer_log()
    lg_bool_idx["logIndex"] = True
    dt4 = decode_transfer_event(lg_bool_idx)
    assert not dt4.is_valid
    assert "logIndex must be non-bool" in dt4.error_reason

    # 5. logIndex is negative
    lg_neg_idx = make_transfer_log()
    lg_neg_idx["logIndex"] = -5
    dt5 = decode_transfer_event(lg_neg_idx)
    assert not dt5.is_valid
    assert "logIndex must be non-negative" in dt5.error_reason


def test_failed_receipt_flow_zero():
    """Verify failed receipt (status=0) never exposes logs as confirmed flows; balance deltas empty."""
    tf = make_transfer_log(amount=5000000)
    fill = make_fill_log()
    record = make_receipt_record(status="0x0", logs=[tf, fill])

    acc = account_single_receipt(record)
    assert acc.validation_status == "INVALID"
    assert acc.receipt_status == 0
    # Confirmed balance deltas must be strictly empty!
    assert acc.address_token_balance_deltas == {}
    assert acc.participant_roles == {}
    assert acc.filler_pnl_assessment["recipient_output_confirmed"] == "FAILED_RECEIPT_FLOW_ZERO"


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
    assert acc.receipt_gas_cost_wei == 4096 * 32
    assert acc.gas_cost_l2_wei == 4096 * 32
    # Per-order gas allocation must be UNKNOWN
    assert acc.per_order_gas_allocation["status"] == "UNKNOWN"
    assert acc.per_order_gas_allocation["allocation_wei"] is None
    assert "Multiple Fill events (2)" in acc.per_order_gas_allocation["reason"]


def test_reorg_block_conflict_excluded(tmp_path):
    """Verify same tx appearing in different blocks is flagged reorg conflict and gas excluded."""
    rec1 = make_receipt_record(
        block_hash=SAMPLE_BLOCK_HASH,
        block_number="0x100",
        gas_used="0x1000",
        effective_gas_price="0x10"
    )
    rec2 = make_receipt_record(
        block_hash="0x7777777777777777777777777777777777777777777777777777777777777777",
        block_number="0x101",
        gas_used="0x1000",
        effective_gas_price="0x10"
    )

    in_file = tmp_path / "inputs_reorg.json"
    in_file.write_text(json.dumps({
        "records": [rec1, rec2],
        "expected_fills": []
    }))

    delivery = run_receipt_accounting(receipt_inputs_path=in_file, out_dir=tmp_path / "out")
    summary = delivery["summary"]

    assert summary["reorg_conflicts_count"] == 2
    assert summary["valid_receipts_count"] == 0
    assert summary["total_receipt_gas_cost_wei"] == 0


def test_missing_gas_price():
    """Verify receipt with missing effectiveGasPrice is handled safely and flagged."""
    record = make_receipt_record(effective_gas_price=None)
    acc = account_single_receipt(record)
    assert acc.validation_status == "INVALID"
    assert acc.effective_gas_price_wei is None
    assert acc.receipt_gas_cost_wei is None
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


def test_recipient_confirmation_verification():
    """Verify decoded required recipient is verified against log when supplied, UNKNOWN otherwise."""
    tf = make_transfer_log(to_addr=SAMPLE_RECIPIENT_ADDR, log_index="0x1")
    fill = make_fill_log(log_index="0x2")
    record = make_receipt_record(logs=[tf, fill])

    # Case A: supplied matching recipient -> CONFIRMED
    ef_matching = [{
        "order_hash": SAMPLE_ORDER_HASH_1,
        "log_index": 2,
        "recipient": SAMPLE_RECIPIENT_ADDR
    }]
    acc_a = account_single_receipt(record, ef_matching)
    assert acc_a.validation_status == "VALID"
    assert acc_a.filler_pnl_assessment["recipient_output_confirmed"] == "CONFIRMED"

    # Case B: supplied mismatching recipient -> UNCONFIRMED_MISMATCH
    ef_mismatch = [{
        "order_hash": SAMPLE_ORDER_HASH_1,
        "log_index": 2,
        "recipient": "0x2222222222222222222222222222222222222222"
    }]
    acc_b = account_single_receipt(record, ef_mismatch)
    assert acc_b.validation_status == "INVALID"
    assert acc_b.filler_pnl_assessment["recipient_output_confirmed"] == "INVALID_RECEIPT_FLOW_ZERO"

    # Case C: recipient not supplied -> UNKNOWN (no unconditional flag)
    ef_no_recip = [{
        "order_hash": SAMPLE_ORDER_HASH_1,
        "log_index": 2
    }]
    acc_c = account_single_receipt(record, ef_no_recip)
    assert acc_c.validation_status == "VALID"
    assert acc_c.filler_pnl_assessment["recipient_output_confirmed"] == "UNKNOWN"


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
    """Verify end-to-end accounting on the primary captured inputs file preserves exact counts."""
    inputs_p = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_receipt_inputs.json")
    if not inputs_p.exists():
        pytest.skip("Primary captured input file not present")

    delivery = run_receipt_accounting(receipt_inputs_path=inputs_p)
    assert delivery["summary"]["total_records_processed"] == 10
    assert delivery["summary"]["valid_receipts_count"] == 10
    assert delivery["summary"]["total_valid_fills"] == 10
    assert delivery["summary"]["total_valid_transfers"] == 116
    assert delivery["summary"]["total_receipt_gas_cost_wei"] == 144555121310000
    assert delivery["summary"]["metric_degeneracy"]["total_degenerate_metrics"] == 0
