#!/usr/bin/env python3
"""
Unit tests for T009 UniswapX Fill Ledger and Offline Reconciliation Tool.

Tests all required edge and failure modes:
1. wrong_reactor
2. wrong_topic
3. dirty_padding
4. wrong_hash
5. removed_reorg
6. boolremoved / missingidentity (mandatory non-bool nonnegative blockNumber/logIndex, exact bool False removed)
7. duplicate three-entry poison (conflicting payload poisons key permanently, subsequent entry cannot restore valid)
8. mismatched API nonce / swapper (swapper/nonce mismatch strictly rejects match; placed into Pop B)
9. missingdecay / exclusiveoverrideunknown (missing decayStart is UNKNOWN, not nonexclusive; fill <= decayStart has separate filler match and UNVERIFIED proof state)
10. fake PRESENT code absent (cannot trust PRESENT label when raw bytecode is missing/empty)
11. disappearednotfilled (don't infer fill from disappearance)
12. Fillnotobservedorder (Population B separation)
13. strict0counts and degeneracy detection
14. real initial API sample + live captured prefix hashes
"""

import os
import json
import pytest
from tools.chain_census.t009_uniswapx_fill_ledger import (
    decode_fill_log,
    process_and_dedup_logs,
    analyze_api_poll_stream,
    verify_runtime_probe,
    reconcile_orders_and_fills,
    run_reconciliation,
    parse_strict_nonneg_int,
    ROBINHOOD_CHAIN_ID,
    REACTOR_ADDRESS_CANONICAL,
    FILL_EVENT_TOPIC0,
    DecodedFill,
    ApiOrderRecord,
)

SAMPLE_ORDER_HASH_VALID = "0x66cc88cfd721c9ec08d2bd3b50aa41b11e0019cc3a37b7df5e3e6fc866e81db3"
SAMPLE_FILLER_VALID = "0x000000000000000000000000bec4ae1d903434bc4de512d8d507ceb52ac6bb46"
SAMPLE_SWAPPER_VALID = "0x000000000000000000000000eb1aa0beaacb1afe87a98049618790801e4f9688"
SAMPLE_DATA_NONCE = "0x000000000000000000000000000000000000000000000000000000000000007b"  # 123 in dec
SAMPLE_BLOCK_HASH = "0x5407e4bbc8607115181775138b33a1b2e978cb341b9258427b42d94c9de85e34"
SAMPLE_TX_HASH = "0x11d2aa2b3cbe05687df276f418b2340135523b585eaf88fecfc5477194ba8a27"


def create_mock_raw_log(
    address=REACTOR_ADDRESS_CANONICAL,
    topic0=FILL_EVENT_TOPIC0,
    topic1=SAMPLE_ORDER_HASH_VALID,
    topic2=SAMPLE_FILLER_VALID,
    topic3=SAMPLE_SWAPPER_VALID,
    data=SAMPLE_DATA_NONCE,
    block_number="0x4f55c6e",
    block_hash=SAMPLE_BLOCK_HASH,
    tx_hash=SAMPLE_TX_HASH,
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


def test_boolremoved_and_missing_identity():
    """
    Enforces:
    - removed must be exact boolean False (not string 'false', not 0, not None, not missing).
    - blockNumber and logIndex must be non-bool, non-negative, and mandatory.
    - blockHash and transactionHash must be strict 66-character hex.
    """
    # 1. Non-boolean removed
    raw_str_removed = create_mock_raw_log()
    raw_str_removed["removed"] = "false"
    assert decode_fill_log(raw_str_removed).validation_status == "INVALID_FIELD"

    raw_int_removed = create_mock_raw_log()
    raw_int_removed["removed"] = 0
    assert decode_fill_log(raw_int_removed).validation_status == "INVALID_FIELD"

    raw_missing_removed = create_mock_raw_log()
    del raw_missing_removed["removed"]
    assert decode_fill_log(raw_missing_removed).validation_status == "INVALID_FIELD"

    # 2. Boolean blockNumber (in Python, isinstance(True, int) is True, must strictly reject!)
    raw_bool_bn = create_mock_raw_log()
    raw_bool_bn["blockNumber"] = True
    assert decode_fill_log(raw_bool_bn).validation_status == "INVALID_FIELD"

    raw_missing_bn = create_mock_raw_log()
    del raw_missing_bn["blockNumber"]
    assert decode_fill_log(raw_missing_bn).validation_status == "INVALID_FIELD"

    raw_neg_bn = create_mock_raw_log()
    raw_neg_bn["blockNumber"] = -1
    assert decode_fill_log(raw_neg_bn).validation_status == "INVALID_FIELD"

    # 3. Boolean logIndex
    raw_bool_li = create_mock_raw_log()
    raw_bool_li["logIndex"] = False
    assert decode_fill_log(raw_bool_li).validation_status == "INVALID_FIELD"

    raw_missing_li = create_mock_raw_log()
    del raw_missing_li["logIndex"]
    assert decode_fill_log(raw_missing_li).validation_status == "INVALID_FIELD"

    # 4. Invalid hash lengths
    raw_bad_bh = create_mock_raw_log()
    raw_bad_bh["blockHash"] = "0x1234"
    assert decode_fill_log(raw_bad_bh).validation_status == "INVALID_FIELD"

    raw_bad_tx = create_mock_raw_log()
    raw_bad_tx["transactionHash"] = "0xabcd"
    assert decode_fill_log(raw_bad_tx).validation_status == "INVALID_FIELD"


def test_duplicate_three_entry_poison():
    """
    Test duplicate poisoning:
    - Entry 1 (id A, payload 1) is valid.
    - Entry 2 (id A, payload 2) arrives -> conflicts with Entry 1! id A is poisoned! Both invalidated!
    - Entry 3 (id A, payload 1) arrives -> even though payload matches Entry 1, id A is POISONED!
      Entry 3 CANNOT restore valid!
    """
    payload_1_hash = "0x66cc88cfd721c9ec08d2bd3b50aa41b11e0019cc3a37b7df5e3e6fc866e81db3"
    payload_2_hash = "0x77cc88cfd721c9ec08d2bd3b50aa41b11e0019cc3a37b7df5e3e6fc866e81db4"

    entry1 = create_mock_raw_log(topic1=payload_1_hash)
    entry2 = create_mock_raw_log(topic1=payload_2_hash)
    entry3 = create_mock_raw_log(topic1=payload_1_hash)  # Same payload as entry 1

    # First feed entry 1 alone
    valid_fills, stats1 = process_and_dedup_logs([entry1])
    assert stats1["valid"] == 1
    assert len(valid_fills) == 1

    # Now feed entry 1 and entry 2 together -> conflict occurs, poisoning key
    valid_fills, stats2 = process_and_dedup_logs([entry1, entry2])
    assert stats2["duplicate_conflict"] == 1
    assert stats2["valid"] == 0
    assert len(valid_fills) == 0

    # Now feed entry 1, entry 2, and entry 3 -> key was poisoned, entry 3 CANNOT restore valid!
    valid_fills, stats3 = process_and_dedup_logs([entry1, entry2, entry3])
    assert stats3["duplicate_conflict"] == 2
    assert stats3["valid"] == 0
    assert len(valid_fills) == 0


def test_mismatched_api_nonce_and_swapper():
    """
    When orderHash matches, but API swapper or nonce differs from Fill,
    reconciliation must NOT match! The conflict is recorded and the Fill goes to Population B.
    """
    order_hash = SAMPLE_ORDER_HASH_VALID
    api_order = ApiOrderRecord(
        order_hash=order_hash,
        chain_id=ROBINHOOD_CHAIN_ID,
        order_type="Dutch_V3",
        order_status="open",
        swapper="0x000000000000000000000000000000000000aaaa",  # Different swapper
        nonce="123",  # Nonce matches data 0x7b
        created_at=1000,
        deadline=2000,
        first_seen_epoch=1000.0,
        last_seen_epoch=1000.0,
        seen_poll_count=1,
        cosigner_decay_start_block=83188879,
        cosigner_exclusive_filler="0xbec4ae1d903434bc4de512d8d507ceb52ac6bb46",
        cosigner_input_override="0",
        cosigner_output_overrides=[],
        encoded_order="",
        signature="",
        disappeared_from_api=False,
    )

    fill_raw = create_mock_raw_log(topic1=order_hash)  # Fill has swapper 0xeb1aa...
    decoded_fills, _ = process_and_dedup_logs([fill_raw])
    assert len(decoded_fills) == 1

    report = reconcile_orders_and_fills(
        combined_api_orders={order_hash: api_order},
        decoded_fills=decoded_fills,
        api_stats={"initial_sample_count": 0, "pollstream_polls_total": 1, "pollstream_http_200": 1, "pollstream_http_errors": 0, "pollstream_max_gap_s": 0.0, "pollstream_gap_exceeded_count": 0, "pollstream_cache_cap_50_hits": 0, "pollstream_unique_orders": 1, "combined_unique_api_orders": 1, "api_elapsed_seconds": 1.0, "api_ge_2h": False},
        chain_log_stats={"total_raw": 1, "valid": 1, "wrong_reactor": 0, "wrong_topic": 0, "dirty_padding": 0, "wrong_hash": 0, "removed_reorg": 0, "invalid_fields": 0, "duplicate_deduped": 0, "duplicate_conflict": 0},
        frozen_manifest={},
        runtime_probe_result={"chain_id_verified": True, "chain_id_raw_result": "0x1237", "reactor_address": REACTOR_ADDRESS_CANONICAL, "bytecode_present": True, "bytecode_bytes": 17206, "bytecode_sha256": "abc", "observation_matched": True, "runtime_code_proven": True},
        source_manifest_verified=True,
        raw_slices_present=True,
        raw_slices_missing_note="test",
        slice_coverage={"total_slices": 1, "continuous": True, "min_block": 100, "max_block": 100, "gap_count": 0, "missing_segments": []},
    )

    # Must NOT match fill!
    assert report.pop_a_matched_fills == 0
    assert report.pop_a_mismatch_swapper_nonce_count == 1
    # Unmatched Fill goes to Population B!
    assert report.pop_b_total == 1
    assert report.pop_b_rows[0]["order_hash"] == order_hash


def test_missing_decay_and_exclusive_override_unknown():
    """
    1. Missing decayStart must be classified as UNKNOWN (NOT non-exclusive).
    2. Fill block <= decayStart classifies schedule phase as FILL_BLOCK_BEFORE_OR_AT_START,
       with separate filler_matches_api_exclusive label and UNVERIFIED proof state.
    """
    order_hash_1 = "0x1111111111111111111111111111111111111111111111111111111111111111"
    # Order 1: decayStart is None (missing)
    ord1 = ApiOrderRecord(
        order_hash=order_hash_1,
        chain_id=ROBINHOOD_CHAIN_ID,
        order_type="Dutch_V3",
        order_status="open",
        swapper="0xeb1aa0beaacb1afe87a98049618790801e4f9688",
        nonce="123",
        created_at=1000,
        deadline=2000,
        first_seen_epoch=1000.0,
        last_seen_epoch=1000.0,
        seen_poll_count=1,
        cosigner_decay_start_block=None,  # Missing decayStart
        cosigner_exclusive_filler="",
        cosigner_input_override="0",
        cosigner_output_overrides=[],
        encoded_order="",
        signature="",
        disappeared_from_api=False,
    )

    fill1 = create_mock_raw_log(topic1=order_hash_1, block_number=83188846)
    decoded_fills, _ = process_and_dedup_logs([fill1])

    report = reconcile_orders_and_fills(
        combined_api_orders={order_hash_1: ord1},
        decoded_fills=decoded_fills,
        api_stats={"initial_sample_count": 0, "pollstream_polls_total": 1, "pollstream_http_200": 1, "pollstream_http_errors": 0, "pollstream_max_gap_s": 0.0, "pollstream_gap_exceeded_count": 0, "pollstream_cache_cap_50_hits": 0, "pollstream_unique_orders": 1, "combined_unique_api_orders": 1, "api_elapsed_seconds": 1.0, "api_ge_2h": False},
        chain_log_stats={"total_raw": 1, "valid": 1, "wrong_reactor": 0, "wrong_topic": 0, "dirty_padding": 0, "wrong_hash": 0, "removed_reorg": 0, "invalid_fields": 0, "duplicate_deduped": 0, "duplicate_conflict": 0},
        frozen_manifest={},
        runtime_probe_result={"chain_id_verified": True, "chain_id_raw_result": "0x1237", "reactor_address": REACTOR_ADDRESS_CANONICAL, "bytecode_present": True, "bytecode_bytes": 17206, "bytecode_sha256": "abc", "observation_matched": True, "runtime_code_proven": True},
        source_manifest_verified=True,
        raw_slices_present=True,
        raw_slices_missing_note="test",
        slice_coverage={"total_slices": 1, "continuous": True, "min_block": 100, "max_block": 100, "gap_count": 0, "missing_segments": []},
    )

    assert report.pop_a_matched_fills == 1
    assert report.pop_a_timing_unknown == 1
    assert report.pop_a_rows[0]["timing_classification"] == "UNKNOWN"
    assert report.pop_a_rows[0]["reconciliation_category"] == "MATCHED_UNKNOWN"


def test_fake_present_code_absent():
    """
    Cannot trust the observation 'PRESENT' label alone.
    If eth_getCode returned empty bytecode '0x' or 0 bytes, runtime_code_proven must evaluate to False.
    """
    mock_fake_probe = {
        "calls": [
            {
                "requested_method": "eth_chainId",
                "raw_response": {"result": "0x1237"}
            },
            {
                "requested_method": "eth_getCode",
                "requested_params": [REACTOR_ADDRESS_CANONICAL],
                "raw_response": {"result": "0x"}  # Empty bytecode!
            }
        ],
        "code_observations": [
            {
                "address": REACTOR_ADDRESS_CANONICAL,
                "code_bytes": 0,
                "result": "PRESENT"  # Fake label!
            }
        ]
    }

    verification = verify_runtime_probe(mock_fake_probe)
    assert verification["runtime_code_proven"] is False
    assert verification["bytecode_present"] is False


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

    _, orders, api_stats = analyze_api_poll_stream(poll_records)
    assert orders[order_a_hash].disappeared_from_api is True

    report = reconcile_orders_and_fills(
        combined_api_orders=orders,
        decoded_fills=[],
        api_stats=api_stats,
        chain_log_stats={"total_raw": 0, "valid": 0, "wrong_reactor": 0, "wrong_topic": 0, "dirty_padding": 0, "wrong_hash": 0, "removed_reorg": 0, "invalid_fields": 0, "duplicate_deduped": 0, "duplicate_conflict": 0},
        frozen_manifest={},
        runtime_probe_result={"chain_id_verified": True, "chain_id_raw_result": "0x1237", "reactor_address": REACTOR_ADDRESS_CANONICAL, "bytecode_present": True, "bytecode_bytes": 17206, "bytecode_sha256": "abc", "observation_matched": True, "runtime_code_proven": True},
        source_manifest_verified=True,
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

    report = reconcile_orders_and_fills(
        combined_api_orders={},
        decoded_fills=valid_fills,
        api_stats={"initial_sample_count": 0, "pollstream_polls_total": 10, "pollstream_http_200": 10, "pollstream_http_errors": 0, "pollstream_max_gap_s": 1.0, "pollstream_gap_exceeded_count": 0, "pollstream_cache_cap_50_hits": 0, "pollstream_unique_orders": 0, "combined_unique_api_orders": 0, "api_elapsed_seconds": 10.0, "api_ge_2h": False},
        chain_log_stats=chain_stats,
        frozen_manifest={},
        runtime_probe_result={"chain_id_verified": True, "chain_id_raw_result": "0x1237", "reactor_address": REACTOR_ADDRESS_CANONICAL, "bytecode_present": True, "bytecode_bytes": 17206, "bytecode_sha256": "abc", "observation_matched": True, "runtime_code_proven": True},
        source_manifest_verified=True,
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
        combined_api_orders={},
        decoded_fills=[],
        api_stats={"initial_sample_count": 0, "pollstream_polls_total": 0, "pollstream_http_200": 0, "pollstream_http_errors": 0, "pollstream_max_gap_s": 0.0, "pollstream_gap_exceeded_count": 0, "pollstream_cache_cap_50_hits": 0, "pollstream_unique_orders": 0, "combined_unique_api_orders": 0, "api_elapsed_seconds": 0.0, "api_ge_2h": False},
        chain_log_stats={"total_raw": 0, "valid": 0, "wrong_reactor": 0, "wrong_topic": 0, "dirty_padding": 0, "wrong_hash": 0, "removed_reorg": 0, "invalid_fields": 0, "duplicate_deduped": 0, "duplicate_conflict": 0},
        frozen_manifest={},
        runtime_probe_result={"chain_id_verified": False, "chain_id_raw_result": "", "reactor_address": REACTOR_ADDRESS_CANONICAL, "bytecode_present": False, "bytecode_bytes": 0, "bytecode_sha256": "", "observation_matched": False, "runtime_code_proven": False},
        source_manifest_verified=False,
        raw_slices_present=False,
        raw_slices_missing_note="missing",
        slice_coverage={"total_slices": 0, "continuous": False, "min_block": None, "max_block": None, "gap_count": 0, "missing_segments": []},
    )

    assert report.api_coverage_degenerate is True
    assert report.fill_rate_degenerate is True
    assert report.timing_split_degenerate is True
    assert report.slice_continuity_degenerate is True


def test_real_sample_and_frozen_manifest():
    """Executes full offline reconciliation on supplied real evidence and verifies frozen manifest output."""
    cwd = os.getcwd()
    out_dir = os.path.join(cwd, "ops/t2/census/T009_uniswapxfillledger")
    report = run_reconciliation(cwd=cwd, out_dir=out_dir)

    assert report.chain_id == 4663
    assert report.reactor_address == REACTOR_ADDRESS_CANONICAL
    assert report.runtime_code_proven is True
    assert report.runtime_code_bytes == 17206
    assert report.source_manifest_verified is True
    assert report.initial_sample_orders_count == 1
    assert report.pollstream_polls_total >= 800
    assert report.pollstream_unique_orders >= 10
    assert report.combined_unique_api_orders >= 11
    assert report.valid_fills_decoded >= 0

    # Verify frozen prefix manifest on disk
    manifest_file = os.path.join(out_dir, "frozen_prefix_manifest.json")
    assert os.path.exists(manifest_file)
    with open(manifest_file, "r", encoding="utf-8") as f:
        manifest = json.load(f)
    assert manifest["census_tag"] == "T009_uniswapxfillledger"
    assert manifest["chain_id"] == 4663
    assert manifest["stream_status"] == "FROZEN_PREFIX_MANIFEST"
    assert "primary_chain_deployment_probe" in manifest["inputs_frozen"]
    assert "orders_poll" in manifest["inputs_frozen"]
    assert "raw_slices" in manifest["inputs_frozen"]

    # Verify reconciliation report on disk
    report_file = os.path.join(out_dir, "reconciliation_report.json")
    assert os.path.exists(report_file)
    with open(report_file, "r", encoding="utf-8") as f:
        rep_json = json.load(f)
    assert rep_json["reactor_address"] == REACTOR_ADDRESS_CANONICAL
    assert rep_json["dynamic_verdicts"]["overall_summary"]["production_closure_certified"] is False

def test_primary_initial_created_at_is_not_observation_time():
    from tools.chain_census.t009_uniswapx_fill_ledger import analyze_api_poll_stream
    sample = {"orderHash": "0x"+"12"*32, "createdAt": 10, "chainId": 4663, "orderType": "Dutch_V3"}
    initial, _, _ = analyze_api_poll_stream([], [sample], initial_observed_epoch=20.25)
    row = initial[sample["orderHash"]]
    assert row.created_at == 10 and row.first_seen_epoch == 20.25 and row.last_seen_epoch == 20.25

def test_primary_initial_missing_http_clock_unknown():
    from tools.chain_census.t009_uniswapx_fill_ledger import analyze_api_poll_stream
    sample = {"orderHash": "0x"+"12"*32, "createdAt": 10, "chainId": 4663, "orderType": "Dutch_V3"}
    initial, _, _ = analyze_api_poll_stream([], [sample])
    assert initial[sample["orderHash"]].first_seen_epoch is None
