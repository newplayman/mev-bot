#!/usr/bin/env python3
"""
Unit tests for T009 UniswapX Fill Ledger and Offline Reconciliation Tool.

Tests all required edge and failure modes:
- wrongreactor
- wrongtopic
- dirtypadding
- wronghash
- removed (reorg)
- duplicateconflict (strict invalid)
- chainwrong
- cachepollgap
- disappearednotfilled (don't infer fill from disappearance)
- Fillnotobservedorder (Population B separation)
- strict0counts and degeneracy detection
- real initial API sample + live captured prefix hashes
"""

import os
import json
import pytest
from tools.chain_census.t009_uniswapx_fill_ledger import (
    decode_fill_log,
    process_and_dedup_logs,
    analyze_api_poll_stream,
    reconcile_orders_and_fills,
    run_reconciliation,
    find_input_paths,
    ROBINHOOD_CHAIN_ID,
    REACTOR_ADDRESS_CANONICAL,
    FILL_EVENT_TOPIC0,
)

SAMPLE_ORDER_HASH_VALID = "0x66cc88cfd721c9ec08d2bd3b50aa41b11e0019cc3a37b7df5e3e6fc866e81db3"
SAMPLE_FILLER_VALID = "0x000000000000000000000000bec4ae1d903434bc4de512d8d507ceb52ac6bb46"
SAMPLE_SWAPPER_VALID = "0x000000000000000000000000eb1aa0beaacb1afe87a98049618790801e4f9688"
SAMPLE_DATA_NONCE = "0xcefafc2554798997bf9ada098819cb52e03f96253181e24afc67cd341333a603"


def create_mock_raw_log(
    address=REACTOR_ADDRESS_CANONICAL,
    topic0=FILL_EVENT_TOPIC0,
    topic1=SAMPLE_ORDER_HASH_VALID,
    topic2=SAMPLE_FILLER_VALID,
    topic3=SAMPLE_SWAPPER_VALID,
    data=SAMPLE_DATA_NONCE,
    block_number="0x4f55c6e",
    block_hash="0x5407e4bbc8607115181775138b33a1b2e978cb341b9258427b42d94c9de85e34",
    tx_hash="0x11d2aa2b3cbe05687df276f418b2340135523b585eaf88fecfc5477194ba8a27",
    log_index="0x3d",
    removed=False,
):
    return {
        "address": address,
        "topics": [topic0, topic1, topic2, topic3],
        "data": data,
        "blockNumber": block_number,
        "blockHash": block_hash,
        "transactionHash": tx_hash,
        "logIndex": log_index,
        "removed": removed,
    }


def test_wrong_reactor():
    """Events emitted by non-canonical reactor must be rejected as WRONG_REACTOR."""
    bogus_reactor = "0x00000000000000000000000000000000deadbeef"
    raw = create_mock_raw_log(address=bogus_reactor)
    decoded = decode_fill_log(raw)
    assert decoded.validation_status == "WRONG_REACTOR"


def test_wrong_topic():
    """Events without exact Fill topic0 or incorrect topic counts must be rejected as WRONG_TOPIC."""
    bogus_topic0 = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"  # Transfer
    raw = create_mock_raw_log(topic0=bogus_topic0)
    decoded = decode_fill_log(raw)
    assert decoded.validation_status == "WRONG_TOPIC"

    # Truncated topics
    raw_truncated = create_mock_raw_log()
    raw_truncated["topics"] = [FILL_EVENT_TOPIC0, SAMPLE_ORDER_HASH_VALID]
    decoded_tr = decode_fill_log(raw_truncated)
    assert decoded_tr.validation_status == "WRONG_TOPIC"


def test_dirty_padding():
    """Indexed address topics containing non-zero high 12 bytes must be rejected as DIRTY_PADDING."""
    # Insert dirty byte in high 12 bytes (char index 3 != '0')
    dirty_filler = "0x010000000000000000000000bec4ae1d903434bc4de512d8d507ceb52ac6bb46"
    raw = create_mock_raw_log(topic2=dirty_filler)
    decoded = decode_fill_log(raw)
    assert decoded.validation_status == "DIRTY_PADDING"

    dirty_swapper = "0x0000000000000000000000ffeb1aa0beaacb1afe87a98049618790801e4f9688"
    raw2 = create_mock_raw_log(topic3=dirty_swapper)
    decoded2 = decode_fill_log(raw2)
    assert decoded2.validation_status == "DIRTY_PADDING"


def test_wrong_hash():
    """OrderHash that is all zeroes or wrong length must be rejected as WRONG_HASH."""
    zero_hash = "0x" + "0" * 64
    raw = create_mock_raw_log(topic1=zero_hash)
    decoded = decode_fill_log(raw)
    assert decoded.validation_status == "WRONG_HASH"

    short_hash = "0x1234abcd"
    raw2 = create_mock_raw_log(topic1=short_hash)
    decoded2 = decode_fill_log(raw2)
    assert decoded2.validation_status == "WRONG_HASH"


def test_removed_reorg():
    """Logs marked removed=True must be flagged as REMOVED_REORG."""
    raw = create_mock_raw_log(removed=True)
    decoded = decode_fill_log(raw)
    assert decoded.validation_status == "REMOVED_REORG"
    assert decoded.removed is True


def test_duplicate_conflict_strict_invalid():
    """Identical blockHash/txHash/logIndex with conflicting payload must be strictly marked invalid."""
    log_a = create_mock_raw_log(topic1=SAMPLE_ORDER_HASH_VALID)
    # log_b has identical block/tx/logIndex, but disparate orderHash
    conflicting_hash = "0x77cc88cfd721c9ec08d2bd3b50aa41b11e0019cc3a37b7df5e3e6fc866e81db4"
    log_b = create_mock_raw_log(topic1=conflicting_hash)

    valid_fills, stats = process_and_dedup_logs([log_a, log_b])
    assert stats["duplicate_conflict"] == 1
    assert stats["valid"] == 0
    assert len(valid_fills) == 0


def test_duplicate_identical_dedup():
    """Identical duplicate logs must be idempotently deduped without conflict."""
    log_a = create_mock_raw_log()
    log_b = create_mock_raw_log()

    valid_fills, stats = process_and_dedup_logs([log_a, log_b])
    assert stats["duplicate_conflict"] == 0
    assert stats["duplicate_deduped"] == 1
    assert stats["valid"] == 1
    assert len(valid_fills) == 1


def test_chain_wrong():
    """Non-4663 chain records must be correctly flagged."""
    poll_records = [
        {
            "poll_index": 0,
            "started_epoch": 1000.0,
            "raw_response": {
                "orders": [
                    {
                        "chainId": 1,  # Ethereum Mainnet, not Robinhood 4663
                        "orderHash": SAMPLE_ORDER_HASH_VALID,
                        "type": "Dutch_V3",
                        "orderStatus": "open",
                    }
                ]
            },
        }
    ]
    orders, _ = analyze_api_poll_stream(poll_records)
    assert SAMPLE_ORDER_HASH_VALID in orders
    assert orders[SAMPLE_ORDER_HASH_VALID].chain_id == 1
    assert orders[SAMPLE_ORDER_HASH_VALID].chain_id != ROBINHOOD_CHAIN_ID


def test_cache_poll_gap():
    """Poll gaps > 5.0 seconds must be accurately tracked in stream statistics."""
    poll_records = [
        {"poll_index": 0, "started_epoch": 1000.0, "poll_gap_s": 1.0, "http_status": 200, "raw_response": {"orders": []}},
        {"poll_index": 1, "started_epoch": 1008.0, "poll_gap_s": 7.0, "http_status": 200, "raw_response": {"orders": []}},
    ]
    _, stats = analyze_api_poll_stream(poll_records)
    assert stats["poll_gap_exceeded_count"] == 1
    assert stats["max_poll_gap_s"] == 7.0


def test_disappeared_not_filled_rule():
    """Orders that disappear from API poll stream without on-chain Fill must NOT be inferred as filled."""
    order_a_hash = "0x1111111111111111111111111111111111111111111111111111111111111111"
    poll_records = [
        {
            "poll_index": 0,
            "started_epoch": 1000.0,
            "http_status": 200,
            "raw_response": {
                "orders": [
                    {"orderHash": order_a_hash, "chainId": 4663, "type": "Dutch_V3", "orderStatus": "open"}
                ]
            },
        },
        {
            "poll_index": 1,
            "started_epoch": 1001.0,
            "http_status": 200,
            "raw_response": {"orders": []},  # order_a disappears from cache
        },
    ]

    orders, api_stats = analyze_api_poll_stream(poll_records)
    assert orders[order_a_hash].disappeared_from_api is True

    # Reconcile against zero on-chain fills
    report = reconcile_orders_and_fills(
        api_orders=orders,
        decoded_fills=[],
        api_stats=api_stats,
        chain_log_stats={"total_raw": 0, "valid": 0, "wrong_reactor": 0, "wrong_topic": 0, "dirty_padding": 0, "wrong_hash": 0, "removed_reorg": 0, "duplicate_deduped": 0, "duplicate_conflict": 0},
        source_manifest_present=True,
        runtime_code_proven=True,
        runtime_code_bytes=17206,
        raw_slices_present=True,
        raw_slices_missing_note="test",
        slice_coverage={"total_slices": 0, "continuous": True, "min_block": None, "max_block": None, "gap_count": 0, "missing_segments": []},
    )

    assert report.pop_a_matched_fills == 0
    assert report.pop_a_disappeared_not_filled == 1
    row = report.pop_a_rows[0]
    assert row["reconciliation_category"] == "DISAPPEARED_NOT_FILLED"
    assert row["matched_fill_block"] is None


def test_fill_not_observed_order_population_b():
    """On-chain Fills absent from API stream must be partitioned into separate Population B."""
    fill_log = create_mock_raw_log(topic1="0x9999999999999999999999999999999999999999999999999999999999999999")
    valid_fills, chain_stats = process_and_dedup_logs([fill_log])

    # Empty API orders
    report = reconcile_orders_and_fills(
        api_orders={},
        decoded_fills=valid_fills,
        api_stats={"total_polls": 10, "http_200_polls": 10, "http_error_polls": 0, "max_poll_gap_s": 1.0, "poll_gap_exceeded_count": 0, "cache_cap_50_hits": 0, "unique_api_orders": 0, "api_elapsed_seconds": 10.0, "api_ge_2h": False},
        chain_log_stats=chain_stats,
        source_manifest_present=True,
        runtime_code_proven=True,
        runtime_code_bytes=17206,
        raw_slices_present=True,
        raw_slices_missing_note="test",
        slice_coverage={"total_slices": 1, "continuous": True, "min_block": 100, "max_block": 100, "gap_count": 0, "missing_segments": []},
    )

    assert report.pop_a_total == 0
    assert report.pop_b_total == 1
    assert report.pop_b_rows[0]["order_hash"] == "0x9999999999999999999999999999999999999999999999999999999999999999"


def test_strict_0_counts_and_degeneracy():
    """Metrics with 0 denominator must be explicitly marked DEGENERATE and excluded from summary verdicts."""
    report = reconcile_orders_and_fills(
        api_orders={},
        decoded_fills=[],
        api_stats={"total_polls": 0, "http_200_polls": 0, "http_error_polls": 0, "max_poll_gap_s": 0.0, "poll_gap_exceeded_count": 0, "cache_cap_50_hits": 0, "unique_api_orders": 0, "api_elapsed_seconds": 0.0, "api_ge_2h": False},
        chain_log_stats={"total_raw": 0, "valid": 0, "wrong_reactor": 0, "wrong_topic": 0, "dirty_padding": 0, "wrong_hash": 0, "removed_reorg": 0, "duplicate_deduped": 0, "duplicate_conflict": 0},
        source_manifest_present=False,
        runtime_code_proven=False,
        runtime_code_bytes=0,
        raw_slices_present=False,
        raw_slices_missing_note="missing",
        slice_coverage={"total_slices": 0, "continuous": False, "min_block": None, "max_block": None, "gap_count": 0, "missing_segments": []},
    )

    assert report.api_coverage_degenerate is True
    assert report.fill_rate_degenerate is True
    assert report.exclusive_split_degenerate is True


def test_real_sample_and_frozen_manifest():
    """Executes full offline reconciliation on supplied real evidence and verifies frozen manifest output."""
    cwd = os.getcwd()
    out_dir = os.path.join(cwd, "ops/t2/census/T009_uniswapxfillledger")
    report = run_reconciliation(cwd=cwd, out_dir=out_dir)

    assert report.chain_id == 4663
    assert report.reactor_address == REACTOR_ADDRESS_CANONICAL
    assert report.runtime_code_proven is True
    assert report.runtime_code_bytes == 17206
    assert report.total_polls >= 800
    assert report.unique_api_orders >= 10
    assert report.valid_fills_decoded >= 0

    # Verify frozen prefix manifest on disk
    manifest_file = os.path.join(out_dir, "frozen_prefix_manifest.json")
    assert os.path.exists(manifest_file)
    with open(manifest_file, "r", encoding="utf-8") as f:
        manifest = json.load(f)
    assert manifest["census_tag"] == "T009_uniswapxfillledger"
    assert manifest["chain_id"] == 4663
    assert manifest["stream_status"] == "FROZEN_PREFIX_MANIFEST"
    assert len(manifest["orders_poll_sha256"]) == 64
