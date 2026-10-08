#!/usr/bin/env python3
"""
Unit tests for T009 UniswapX Final Window Aggregator.

Covers all required edge and failure modes specified in SPEC:
1. test_gt_2h_planned_but_crashed (>2h planned but crashed)
2. test_real_finish_too_early (real finish too early)
3. test_full_window_vs_gaps (full window vs gaps)
4. test_initial_created_not_first_seen (initial created not first seen)
5. test_frozen_prefix (frozen prefix byte & sha256)
6. test_duplicate_conflict (duplicate conflict payload poisoning)
7. test_swapper_nonce (swapper & nonce strict matching)
8. test_header_agreement (parent header & log metadata strict agreement)
9. test_removed_string_false (removed string 'false' rejected as INVALID_FIELD)
10. test_schedule_equal_end (schedule equal end decay boundary <=0 vs >0)
11. test_multi_token_units (multi-token units integer per-token, no USD peg)
12. test_cross_clock_offset (cross clock offset UNKNOWN, no guessed +/-1s)
13. test_last_poll_boundary (lastPoll boundary cutoff UNKNOWN)
"""

import os
import json
import tempfile
import pytest

from tools.chain_census.t009_uniswapx_window_final import (
    decode_fill_log,
    process_and_dedup_fill_logs,
    analyze_api_poll_stream,
    parse_raw_slices,
    reconcile_final_window,
    run_window_aggregation,
    compute_file_sha256,
    clean_hex,
    ROBINHOOD_CHAIN_ID,
    REACTOR_ADDRESS_CANONICAL,
    FILL_EVENT_TOPIC0,
    MIN_DURATION_SECONDS,
    DecodedFill,
    ApiOrderRecord,
)

SAMPLE_ORDER_HASH_VALID = "0x66cc88cfd721c9ec08d2bd3b50aa41b11e0019cc3a37b7df5e3e6fc866e81db3"
SAMPLE_FILLER_VALID = "0x000000000000000000000000bec4ae1d903434bc4de512d8d507ceb52ac6bb46"
SAMPLE_SWAPPER_VALID = "0x000000000000000000000000eb1aa0beaacb1afe87a98049618790801e4f9688"
SAMPLE_DATA_NONCE = "0x000000000000000000000000000000000000000000000000000000000000007b"  # 123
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
    block_timestamp="0x6ac75a4c",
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
        "blockTimestamp": block_timestamp,
    }


def test_gt_2h_planned_but_crashed():
    """
    Scenario: Script planned >= 2h (7200s), but crashed after 1500s.
    Aggregation must detect that real elapsed time was < 7200s,
    must NOT certify >=2h purely from script planned state, and must report差值 and IN_PROGRESS/PARTIAL.
    """
    poll_records = [
        {"started_epoch": 1000.0, "finished_epoch": 1001.0, "raw_response": {"orders": []}},
        {"started_epoch": 2500.0, "finished_epoch": 2501.0, "raw_response": {"orders": []}},
    ]
    _, _, stats = analyze_api_poll_stream(poll_records)
    assert stats["api_elapsed_seconds"] == 1500.0
    assert stats["api_ge_2h"] is False

    report = reconcile_final_window(
        combined_api_orders={},
        decoded_fills=[],
        canonical_abi_orders={},
        api_stats=stats,
        chain_log_stats={"total_raw": 0, "valid": 0, "header_metadata_mismatches": 0},
        slice_coverage={"total_slices": 0, "continuous": False},
        frozen_manifest={},
        runtime_probe_meta={},
        window_timing_meta={"is_interim": True},
    )
    duration_crit = report["dynamic_verdicts"]["window_duration_criterion"]
    assert duration_crit["verdict_met"] is False
    assert duration_crit["difference_seconds"] == -5700.0
    assert "未达标" in duration_crit["verdict_prose"]


def test_real_finish_too_early():
    """
    Scenario: Process terminated after 6303.2s (< 7200s required).
    Must mark ge_2h as False, compute exact difference of -896.8s, and label as interim/partial.
    """
    poll_records = [
        {"started_epoch": 1000.0, "finished_epoch": 1000.0, "raw_response": {"orders": []}},
        {"started_epoch": 7303.2, "finished_epoch": 7303.2, "raw_response": {"orders": []}},
    ]
    _, _, stats = analyze_api_poll_stream(poll_records)
    assert stats["api_elapsed_seconds"] == 6303.2
    assert stats["api_ge_2h"] is False

    report = reconcile_final_window(
        combined_api_orders={},
        decoded_fills=[],
        canonical_abi_orders={},
        api_stats=stats,
        chain_log_stats={"total_raw": 0, "valid": 0, "header_metadata_mismatches": 0},
        slice_coverage={"total_slices": 1, "continuous": True},
        frozen_manifest={},
        runtime_probe_meta={},
        window_timing_meta={"is_interim": True},
    )
    diff = report["dynamic_verdicts"]["window_duration_criterion"]["difference_seconds"]
    assert abs(diff - (-896.8)) < 0.01


def test_full_window_vs_gaps():
    """
    Scenario: Continuous slices [100, 199], [200, 299] must report continuous=True, gap_count=0.
    Gapped slices [100, 199], [250, 300] must report continuous=False, gap_count=1, missing_segments=[(200, 249)].
    """
    continuous_slices = [
        json.dumps({"from_block": 100, "to_block": 199, "raw_logs": []}),
        json.dumps({"from_block": 200, "to_block": 299, "raw_logs": []}),
    ]
    _, _, cov_cont = parse_raw_slices(continuous_slices)
    assert cov_cont["continuous"] is True
    assert cov_cont["gap_count"] == 0

    gapped_slices = [
        json.dumps({"from_block": 100, "to_block": 199, "raw_logs": []}),
        json.dumps({"from_block": 250, "to_block": 300, "raw_logs": []}),
    ]
    _, _, cov_gap = parse_raw_slices(gapped_slices)
    assert cov_gap["continuous"] is False
    assert cov_gap["gap_count"] == 1
    assert cov_gap["missing_segments"] == [(200, 249)]


def test_initial_created_not_first_seen():
    """
    Scenario: Initial response has createdAt=1791449328 (server timestamp),
    HTTP finished_epoch=1791449363.430625, and started_epoch=1791449362.170955.
    First seen time MUST strictly be finished_epoch (1791449363.430625), NOT createdAt.
    """
    initial_sample = [{
        "orderHash": SAMPLE_ORDER_HASH_VALID,
        "createdAt": 1791449328,
        "swapper": "0xeb1aa0beaacb1afe87a98049618790801e4f9688",
        "nonce": "123",
    }]
    actual_finished_epoch = 1791449363.430625
    init_by_hash, _, _ = analyze_api_poll_stream(
        [],
        initial_sample_orders=initial_sample,
        initial_observed_epoch=actual_finished_epoch,
    )
    rec = init_by_hash[SAMPLE_ORDER_HASH_VALID]
    assert rec.first_seen_epoch == actual_finished_epoch
    assert rec.first_seen_epoch != rec.created_at


def test_frozen_prefix():
    """
    Scenario: File hashing must strictly freeze bytes and SHA-256.
    Altering any content must alter the hash.
    """
    with tempfile.NamedTemporaryFile("w+", delete=False) as tf:
        tf.write('{"sample": "data"}\n')
        tf_path = tf.name

    try:
        b1, sha1 = compute_file_sha256(tf_path)
        assert b1 > 0
        assert len(sha1) == 64

        with open(tf_path, "a") as f:
            f.write('{"extra": "byte"}\n')

        b2, sha2 = compute_file_sha256(tf_path)
        assert b2 > b1
        assert sha1 != sha2
    finally:
        pass  # Respect no deleting/cleanup rule, file retained under tmp


def test_duplicate_conflict():
    """
    Scenario: Conflicting payloads on the same (blockHash, txHash, logIndex)
    must permanently POISON the identity key.
    Neither entry can remain VALID.
    """
    log1 = create_mock_raw_log(topic1=SAMPLE_ORDER_HASH_VALID, data="0x0000000000000000000000000000000000000000000000000000000000000001")
    # Different orderHash under same identity key
    diff_hash = "0x0960fa8de8a5ae273c736b2d25c3b07eb5c62a7bd0562013433d30eac3df4b65"
    log2 = create_mock_raw_log(topic1=diff_hash, data="0x0000000000000000000000000000000000000000000000000000000000000001")

    valid_fills, stats = process_and_dedup_fill_logs([log1, log2])
    assert len(valid_fills) == 0
    assert stats["duplicate_conflict"] == 1
    assert stats["valid"] == 0


def test_swapper_nonce():
    """
    Scenario: API swapper or nonce mismatching on-chain Fill must reject match
    and be classified as MISMATCH_SWAPPER_NONCE.
    """
    # Order with swapper A and nonce 123
    order = ApiOrderRecord(
        order_hash=SAMPLE_ORDER_HASH_VALID,
        chain_id=ROBINHOOD_CHAIN_ID,
        order_type="Dutch_V3",
        order_status="open",
        swapper="0xeb1aa0beaacb1afe87a98049618790801e4f9688",
        nonce="123",
        created_at=None,
        deadline=None,
        first_seen_epoch=1000.0,
        last_seen_epoch=1000.0,
        seen_poll_count=1,
        cosigner_decay_start_block=83185527,
        cosigner_exclusive_filler="0xbec4ae1d903434bc4de512d8d507ceb52ac6bb46",
        cosigner_input_override=None,
        cosigner_output_overrides=[],
        encoded_order="",
        signature="",
        disappeared_from_api=False,
    )
    # Fill with swapper B (different swapper)
    fill = DecodedFill(
        order_hash=SAMPLE_ORDER_HASH_VALID,
        filler="0xbec4ae1d903434bc4de512d8d507ceb52ac6bb46",
        swapper="0x000000000000000000000000000000000000dead",  # mismatch
        nonce=123,
        block_number=83185520,
        block_hash=SAMPLE_BLOCK_HASH,
        tx_hash=SAMPLE_TX_HASH,
        log_index=1,
        removed=False,
        source_payload={},
        validation_status="VALID",
    )
    report = reconcile_final_window(
        combined_api_orders={SAMPLE_ORDER_HASH_VALID: order},
        decoded_fills=[fill],
        canonical_abi_orders={},
        api_stats={"api_elapsed_seconds": 7200.0, "api_ge_2h": True, "pollstream_polls_total": 1, "pollstream_cache_cap_50_hits": 0, "combined_unique_api_orders": 1},
        chain_log_stats={"total_raw": 1, "valid": 1, "header_metadata_mismatches": 0},
        slice_coverage={"total_slices": 1, "continuous": True},
        frozen_manifest={},
        runtime_probe_meta={},
        window_timing_meta={"is_interim": False},
    )
    assert report["populations"]["pop_a_matched_fills"] == 0
    assert report["populations"]["pop_a_mismatch_swapper_nonce"] == 1
    assert report["populations"]["pop_b_unobserved_fills"] == 1


def test_header_agreement():
    """
    Scenario: If log blockNumber or timestamp contradicts known header metadata for the same blockHash,
    it must be flagged as HEADER_LOG_METADATA_MISMATCH.
    """
    log1 = create_mock_raw_log(block_number="0x10", block_hash=SAMPLE_BLOCK_HASH)
    # Log 2 has same blockHash but different blockNumber
    log2 = create_mock_raw_log(block_number="0x20", block_hash=SAMPLE_BLOCK_HASH, log_index="0x3e")

    valid_fills, stats = process_and_dedup_fill_logs([log1, log2])
    assert stats["header_metadata_mismatches"] == 1
    assert len(valid_fills) == 1


def test_removed_string_false():
    """
    Scenario: removed field with string value 'false' or missing must be rejected as INVALID_FIELD.
    Must be strict boolean False.
    """
    log_str_false = create_mock_raw_log()
    log_str_false["removed"] = "false"  # String!
    dec1 = decode_fill_log(log_str_false)
    assert dec1.validation_status == "INVALID_FIELD"

    log_missing = create_mock_raw_log()
    del log_missing["removed"]
    dec2 = decode_fill_log(log_missing)
    assert dec2.validation_status == "INVALID_FIELD"

    log_valid = create_mock_raw_log(removed=False)
    dec3 = decode_fill_log(log_valid)
    assert dec3.validation_status == "VALID"


def test_schedule_equal_end():
    """
    Scenario: fill.block_number <= decay_start_block vs > decay_start_block.
    When fill.block == decay_start, it must be classified as BLOCK_MINUS_DECAY_LEQ_ZERO (<=0).
    When fill.block > decay_start, it must be BLOCK_MINUS_DECAY_GT_ZERO (>0).
    """
    decay_start = 83185500
    order = ApiOrderRecord(
        order_hash=SAMPLE_ORDER_HASH_VALID,
        chain_id=ROBINHOOD_CHAIN_ID,
        order_type="Dutch_V3",
        order_status="open",
        swapper=clean_hex(SAMPLE_SWAPPER_VALID),
        nonce="123",
        created_at=None,
        deadline=None,
        first_seen_epoch=1000.0,
        last_seen_epoch=1000.0,
        seen_poll_count=1,
        cosigner_decay_start_block=decay_start,
        cosigner_exclusive_filler=clean_hex(SAMPLE_FILLER_VALID),
        cosigner_input_override=None,
        cosigner_output_overrides=[],
        encoded_order="",
        signature="",
        disappeared_from_api=False,
    )
    # 1. Equal: fill.block_number == decay_start
    fill_eq = DecodedFill(
        order_hash=SAMPLE_ORDER_HASH_VALID,
        filler=clean_hex(SAMPLE_FILLER_VALID),
        swapper=clean_hex(SAMPLE_SWAPPER_VALID),
        nonce=123,
        block_number=decay_start,  # Equal
        block_hash=SAMPLE_BLOCK_HASH,
        tx_hash=SAMPLE_TX_HASH,
        log_index=1,
        removed=False,
        source_payload={},
        validation_status="VALID",
    )
    rep_eq = reconcile_final_window(
        combined_api_orders={SAMPLE_ORDER_HASH_VALID: order},
        decoded_fills=[fill_eq],
        canonical_abi_orders={},
        api_stats={"api_elapsed_seconds": 7200.0, "api_ge_2h": True, "pollstream_polls_total": 1, "pollstream_cache_cap_50_hits": 0, "combined_unique_api_orders": 1},
        chain_log_stats={"total_raw": 1, "valid": 1, "header_metadata_mismatches": 0},
        slice_coverage={"total_slices": 1, "continuous": True},
        frozen_manifest={},
        runtime_probe_meta={},
        window_timing_meta={"is_interim": False},
    )
    assert rep_eq["decision_counts"]["block_minus_decay_leq_zero"] == 1
    assert rep_eq["decision_counts"]["block_minus_decay_gt_zero"] == 0

    # 2. Greater: fill.block_number > decay_start
    fill_gt = DecodedFill(
        order_hash=SAMPLE_ORDER_HASH_VALID,
        filler=clean_hex(SAMPLE_FILLER_VALID),
        swapper=clean_hex(SAMPLE_SWAPPER_VALID),
        nonce=123,
        block_number=decay_start + 5,  # Greater
        block_hash=SAMPLE_BLOCK_HASH,
        tx_hash=SAMPLE_TX_HASH,
        log_index=1,
        removed=False,
        source_payload={},
        validation_status="VALID",
    )
    rep_gt = reconcile_final_window(
        combined_api_orders={SAMPLE_ORDER_HASH_VALID: order},
        decoded_fills=[fill_gt],
        canonical_abi_orders={},
        api_stats={"api_elapsed_seconds": 7200.0, "api_ge_2h": True, "pollstream_polls_total": 1, "pollstream_cache_cap_50_hits": 0, "combined_unique_api_orders": 1},
        chain_log_stats={"total_raw": 1, "valid": 1, "header_metadata_mismatches": 0},
        slice_coverage={"total_slices": 1, "continuous": True},
        frozen_manifest={},
        runtime_probe_meta={},
        window_timing_meta={"is_interim": False},
    )
    assert rep_gt["decision_counts"]["block_minus_decay_leq_zero"] == 0
    assert rep_gt["decision_counts"]["block_minus_decay_gt_zero"] == 1


def test_multi_token_units():
    """
    Scenario: Multi-token orders (e.g. token A with 18 decimals, token B with 6 decimals).
    Amounts must be tracked as raw integer per token; NO unit mixing, NO USD peg conversion.
    """
    token_a = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    token_b = "0xccee82fe024c36fa15e1005ede3e9e4787e23d09"
    abi_orders = {
        SAMPLE_ORDER_HASH_VALID.lower(): {
            "order_hash": SAMPLE_ORDER_HASH_VALID,
            "input": {"token": token_a, "start_amount": "98421357"},
            "outputs": [{"token": token_b, "start_amount": "3320654396596933843"}],
        }
    }
    order = ApiOrderRecord(
        order_hash=SAMPLE_ORDER_HASH_VALID,
        chain_id=ROBINHOOD_CHAIN_ID,
        order_type="Dutch_V3",
        order_status="open",
        swapper=clean_hex(SAMPLE_SWAPPER_VALID),
        nonce="123",
        created_at=None,
        deadline=None,
        first_seen_epoch=1000.0,
        last_seen_epoch=1000.0,
        seen_poll_count=1,
        cosigner_decay_start_block=None,
        cosigner_exclusive_filler=None,
        cosigner_input_override=None,
        cosigner_output_overrides=[],
        encoded_order="",
        signature="",
        disappeared_from_api=False,
    )
    report = reconcile_final_window(
        combined_api_orders={SAMPLE_ORDER_HASH_VALID: order},
        decoded_fills=[],
        canonical_abi_orders=abi_orders,
        api_stats={"api_elapsed_seconds": 7200.0, "api_ge_2h": True, "pollstream_polls_total": 1, "pollstream_cache_cap_50_hits": 0, "combined_unique_api_orders": 1},
        chain_log_stats={"total_raw": 0, "valid": 0, "header_metadata_mismatches": 0},
        slice_coverage={"total_slices": 1, "continuous": True},
        frozen_manifest={},
        runtime_probe_meta={},
        window_timing_meta={"is_interim": False},
    )
    tm = {entry["token"]: entry for entry in report["token_metrics"]}
    assert token_a in tm
    assert tm[token_a]["input_raw_amount_integer"] == "98421357"
    assert token_b in tm
    assert tm[token_b]["output_raw_amount_integer"] == "3320654396596933843"
    assert report["dynamic_verdicts"]["uncaptured_dimensions"]["dollar_per_hour"] == "UNKNOWN"


def test_cross_clock_offset():
    """
    Scenario: Cross-clock offset between serverwall createdAt and clientwall epoch
    cannot be guessed with +/-1s; must explicitly be labeled UNKNOWN.
    """
    order = ApiOrderRecord(
        order_hash=SAMPLE_ORDER_HASH_VALID,
        chain_id=ROBINHOOD_CHAIN_ID,
        order_type="Dutch_V3",
        order_status="open",
        swapper=clean_hex(SAMPLE_SWAPPER_VALID),
        nonce="123",
        created_at=1791449328,
        deadline=None,
        first_seen_epoch=1791449363.430625,
        last_seen_epoch=1791449363.430625,
        seen_poll_count=1,
        cosigner_decay_start_block=None,
        cosigner_exclusive_filler=None,
        cosigner_input_override=None,
        cosigner_output_overrides=[],
        encoded_order="",
        signature="",
        disappeared_from_api=False,
    )
    report = reconcile_final_window(
        combined_api_orders={SAMPLE_ORDER_HASH_VALID: order},
        decoded_fills=[],
        canonical_abi_orders={},
        api_stats={"api_elapsed_seconds": 7200.0, "api_ge_2h": True, "pollstream_polls_total": 1, "pollstream_cache_cap_50_hits": 0, "combined_unique_api_orders": 1},
        chain_log_stats={"total_raw": 0, "valid": 0, "header_metadata_mismatches": 0},
        slice_coverage={"total_slices": 1, "continuous": True},
        frozen_manifest={},
        runtime_probe_meta={},
        window_timing_meta={"is_interim": False},
    )
    row = report["population_a_rows"][0]
    assert row["client_wall_offset"] == "UNKNOWN"


def test_last_poll_boundary():
    """
    Scenario: Order open at last poll cutoff without matched on-chain Fill.
    Status at cutoff must be classified as UNKNOWN (cannot infer filled, nor permanently unfillable).
    """
    order = ApiOrderRecord(
        order_hash=SAMPLE_ORDER_HASH_VALID,
        chain_id=ROBINHOOD_CHAIN_ID,
        order_type="Dutch_V3",
        order_status="open",
        swapper=clean_hex(SAMPLE_SWAPPER_VALID),
        nonce="123",
        created_at=None,
        deadline=None,
        first_seen_epoch=1000.0,
        last_seen_epoch=7200.0,
        seen_poll_count=10,
        cosigner_decay_start_block=None,
        cosigner_exclusive_filler=None,
        cosigner_input_override=None,
        cosigner_output_overrides=[],
        encoded_order="",
        signature="",
        disappeared_from_api=False,
    )
    report = reconcile_final_window(
        combined_api_orders={SAMPLE_ORDER_HASH_VALID: order},
        decoded_fills=[],
        canonical_abi_orders={},
        api_stats={"api_elapsed_seconds": 7200.0, "api_ge_2h": True, "pollstream_polls_total": 10, "pollstream_cache_cap_50_hits": 0, "combined_unique_api_orders": 1},
        chain_log_stats={"total_raw": 0, "valid": 0, "header_metadata_mismatches": 0},
        slice_coverage={"total_slices": 1, "continuous": True},
        frozen_manifest={},
        runtime_probe_meta={},
        window_timing_meta={"is_interim": False},
    )
    row = report["population_a_rows"][0]
    assert row["cutoff_status"] == "UNKNOWN"
    assert row["reconciliation_category"] == "ACTIVE_OPEN_AT_CUTOFF"


def test_preset_2h_planned_but_no_final():
    """
    Scenario: Observer state file indicates 7200s planned runtime, but observer_final_file
    is missing. Aggregator MUST NOT certify >=2h purely from state, MUST label is_interim=True,
    and MUST classify conservation_status as NO_FINAL_FILE or STATE_ALONE_NOT_CERTIFIED.
    """
    tmp_dir = tempfile.mkdtemp()
    state_file = os.path.join(tmp_dir, "sampler_state.json")
    with open(state_file, "w") as f:
        json.dump({"pid": 94117, "started_epoch": 1000.0, "deadline_epoch": 8200.0}, f)

    poll_file = os.path.join(tmp_dir, "poll.jsonl")
    with open(poll_file, "w") as f:
        f.write(json.dumps({"finished_epoch": 1000.0, "http_status": 200, "raw_response": {"orders": []}}) + "\n")

    meta_file = os.path.join(tmp_dir, "meta.json")
    with open(meta_file, "w") as f:
        json.dump({"finished_epoch": 1000.0}, f)

    resp_file = os.path.join(tmp_dir, "resp.json")
    with open(resp_file, "w") as f:
        json.dump({"orders": []}, f)

    slice_file = os.path.join(tmp_dir, "slice.jsonl")
    with open(slice_file, "w") as f:
        f.write("")

    abi_file = os.path.join(tmp_dir, "abi.json")
    with open(abi_file, "w") as f:
        json.dump({"orders": []}, f)

    report = run_window_aggregation(
        api_poll_file=poll_file,
        initial_response_file=resp_file,
        initial_metadata_file=meta_file,
        raw_slices_file=slice_file,
        abi_check_file=abi_file,
        observer_final_file=None,  # No final file!
        observer_state_file=state_file,
    )
    assert report["window_timing"]["is_interim"] is True
    assert report["observer_verification"]["certified"] is False
    assert report["observer_verification"]["conservation_status"] == "STATE_ALONE_NOT_CERTIFIED"


def test_realcomplete_runtime_vs_shorter_http_span_dual_metric():
    """
    Scenario: Real complete observer runtime elapsed 7200.084s (>= 7200s),
    while first-to-last HTTP 200 finished epoch response span is 7194.8s (< 7200s due to startup/tail delay).
    Dual metrics must be independently reported:
    - runtime_wall_seconds: 7200.084s (Certified)
    - response_span_seconds: 7194.8s
    Neither is faked or confounded.
    """
    tmp_dir = tempfile.mkdtemp()
    final_file = os.path.join(tmp_dir, "sampler_final.json")
    with open(final_file, "w") as f:
        json.dump({
            "started_epoch": 1000.0,
            "finished_epoch": 8200.084,
            "elapsed_s": 7200.084,
            "stop": "BUDGET_7200S",
            "counts": {"polls": 2, "http_ok": 2, "http_error": 0},
        }, f)

    poll_file = os.path.join(tmp_dir, "poll.jsonl")
    with open(poll_file, "w") as f:
        # First poll finished at 1002.0, last poll finished at 8196.8 -> span = 7194.8s
        f.write(json.dumps({"finished_epoch": 1002.0, "http_status": 200, "raw_response": {"orders": []}}) + "\n")
        f.write(json.dumps({"finished_epoch": 8196.8, "http_status": 200, "raw_response": {"orders": []}}) + "\n")

    meta_file = os.path.join(tmp_dir, "meta.json")
    with open(meta_file, "w") as f:
        json.dump({"finished_epoch": 1000.0}, f)

    resp_file = os.path.join(tmp_dir, "resp.json")
    with open(resp_file, "w") as f:
        json.dump({"orders": []}, f)

    slice_file = os.path.join(tmp_dir, "slice.jsonl")
    with open(slice_file, "w") as f:
        f.write("")

    abi_file = os.path.join(tmp_dir, "abi.json")
    with open(abi_file, "w") as f:
        json.dump({"orders": []}, f)

    report = run_window_aggregation(
        api_poll_file=poll_file,
        initial_response_file=resp_file,
        initial_metadata_file=meta_file,
        raw_slices_file=slice_file,
        abi_check_file=abi_file,
        observer_final_file=final_file,
    )
    assert report["window_timing"]["runtime_wall_seconds"] == 7200.084
    assert report["window_timing"]["runtime_ge_2h"] is True
    assert report["observer_verification"]["certified"] is True
    assert abs(report["window_timing"]["response_span_seconds"] - 7194.8) < 1e-3
    assert report["window_timing"]["is_interim"] is False


def test_absolute_block_vs_duration_head_decay():
    """
    Scenario: decay_start_block is an absolute block height (~83200000), NOT a duration!
    Aggregator must:
    1. Store absolute height under decay_start_block_positions.
    2. Compute observed_head_to_decay_blocks against observed first head block.
    3. Return 0 if exclusiveFiller is zero address or inputOverride present.
    4. Return UNKNOWN if head block is missing.
    5. NEVER estimate block duration via createdAt.
    """
    # Case A: with head block 83185000 and decay_start_block 83185500 -> diff 500
    order_a = ApiOrderRecord(
        order_hash=SAMPLE_ORDER_HASH_VALID,
        chain_id=ROBINHOOD_CHAIN_ID,
        order_type="Dutch_V3",
        order_status="open",
        swapper=clean_hex(SAMPLE_SWAPPER_VALID),
        nonce="1",
        created_at=1791449328,
        deadline=None,
        first_seen_epoch=1000.0,
        last_seen_epoch=1000.0,
        seen_poll_count=1,
        cosigner_decay_start_block=83185500,
        cosigner_exclusive_filler=clean_hex(SAMPLE_FILLER_VALID),
        cosigner_input_override=None,
        cosigner_output_overrides=[],
        encoded_order="",
        signature="",
        disappeared_from_api=False,
    )
    rep_a = reconcile_final_window(
        combined_api_orders={SAMPLE_ORDER_HASH_VALID: order_a},
        decoded_fills=[],
        canonical_abi_orders={},
        api_stats={"api_elapsed_seconds": 7200.0, "api_ge_2h": True, "pollstream_polls_total": 1, "pollstream_cache_cap_50_hits": 0, "combined_unique_api_orders": 1},
        chain_log_stats={"total_raw": 0, "valid": 0, "header_metadata_mismatches": 0},
        slice_coverage={"total_slices": 1, "continuous": True, "min_block": 83185000},
        frozen_manifest={},
        runtime_probe_meta={},
        window_timing_meta={"is_interim": False},
    )
    assert rep_a["decision_counts"]["decay_start_block_positions"] == [83185500]
    assert rep_a["decision_counts"]["observed_head_to_decay_blocks"] == [500]

    # Case B: zero address exclusiveFiller -> observed_head_to_decay_blocks == 0
    order_b = ApiOrderRecord(
        order_hash="0x0960fa8de8a5ae273c736b2d25c3b07eb5c62a7bd0562013433d30eac3df4b65",
        chain_id=ROBINHOOD_CHAIN_ID,
        order_type="Dutch_V3",
        order_status="open",
        swapper=clean_hex(SAMPLE_SWAPPER_VALID),
        nonce="2",
        created_at=1791449328,
        deadline=None,
        first_seen_epoch=1000.0,
        last_seen_epoch=1000.0,
        seen_poll_count=1,
        cosigner_decay_start_block=83185500,
        cosigner_exclusive_filler="0x0000000000000000000000000000000000000000",  # Zero address!
        cosigner_input_override=None,
        cosigner_output_overrides=[],
        encoded_order="",
        signature="",
        disappeared_from_api=False,
    )
    rep_b = reconcile_final_window(
        combined_api_orders={"0x0960fa8de8a5ae273c736b2d25c3b07eb5c62a7bd0562013433d30eac3df4b65": order_b},
        decoded_fills=[],
        canonical_abi_orders={},
        api_stats={"api_elapsed_seconds": 7200.0, "api_ge_2h": True, "pollstream_polls_total": 1, "pollstream_cache_cap_50_hits": 0, "combined_unique_api_orders": 1},
        chain_log_stats={"total_raw": 0, "valid": 0, "header_metadata_mismatches": 0},
        slice_coverage={"total_slices": 1, "continuous": True, "min_block": 83185000},
        frozen_manifest={},
        runtime_probe_meta={},
        window_timing_meta={"is_interim": False},
    )
    assert rep_b["decision_counts"]["observed_head_to_decay_blocks"] == [0]

    # Case C: missing head block -> observed_head_to_decay_blocks == "UNKNOWN"
    rep_c = reconcile_final_window(
        combined_api_orders={SAMPLE_ORDER_HASH_VALID: order_a},
        decoded_fills=[],
        canonical_abi_orders={},
        api_stats={"api_elapsed_seconds": 7200.0, "api_ge_2h": True, "pollstream_polls_total": 1, "pollstream_cache_cap_50_hits": 0, "combined_unique_api_orders": 1},
        chain_log_stats={"total_raw": 0, "valid": 0, "header_metadata_mismatches": 0},
        slice_coverage={"total_slices": 0, "continuous": False, "min_block": None},  # No head block!
        frozen_manifest={},
        runtime_probe_meta={},
        window_timing_meta={"is_interim": False},
    )
    assert rep_c["decision_counts"]["observed_head_to_decay_blocks"] == ["UNKNOWN"]


def test_missing_initial_epoch_no_hardcode():
    """
    Scenario: initial_metadata_file missing or finished_epoch is omitted.
    Aggregator MUST NOT hardcode official timestamp 1791449363.430625;
    first_seen_epoch must be None and reported as UNKNOWN.
    """
    tmp_dir = tempfile.mkdtemp()
    meta_file = os.path.join(tmp_dir, "empty_meta.json")
    with open(meta_file, "w") as f:
        json.dump({"http_status": 200}, f)  # missing finished_epoch!

    poll_file = os.path.join(tmp_dir, "poll.jsonl")
    with open(poll_file, "w") as f:
        f.write("")

    resp_file = os.path.join(tmp_dir, "resp.json")
    with open(resp_file, "w") as f:
        json.dump({
            "orders": [{
                "orderHash": SAMPLE_ORDER_HASH_VALID,
                "swapper": SAMPLE_SWAPPER_VALID,
                "nonce": "1",
            }]
        }, f)

    slice_file = os.path.join(tmp_dir, "slice.jsonl")
    with open(slice_file, "w") as f:
        f.write("")

    abi_file = os.path.join(tmp_dir, "abi.json")
    with open(abi_file, "w") as f:
        json.dump({"orders": []}, f)

    report = run_window_aggregation(
        api_poll_file=poll_file,
        initial_response_file=resp_file,
        initial_metadata_file=meta_file,
        raw_slices_file=slice_file,
        abi_check_file=abi_file,
    )
    rec = report["population_a_rows"][0]
    assert rec["first_seen_epoch"] == "UNKNOWN"


def test_missing_http_status_not_assumed_ok():
    """
    Scenario: Poll record is missing http_status field.
    It MUST NOT be assumed as 200, but counted as http_error!
    """
    poll_records = [
        {"finished_epoch": 1000.0, "raw_response": {"orders": []}},  # missing http_status
        {"finished_epoch": 1001.0, "http_status": "200", "raw_response": {"orders": []}},  # string "200", not int
        {"finished_epoch": 1002.0, "http_status": 200, "raw_response": {"orders": []}},  # valid int 200
    ]
    _, _, stats = analyze_api_poll_stream(poll_records)
    assert stats["pollstream_http_200"] == 1
    assert stats["pollstream_http_errors"] == 2


def test_raw_gap_calculated_from_finished():
    """
    Scenario: poll_gap_s must be calculated from adjacent finished_epoch timestamps,
    not from blindly trusting arbitrary or missing poll_gap_s fields.
    """
    poll_records = [
        {"finished_epoch": 1000.0, "http_status": 200, "raw_response": {"orders": []}},
        {"finished_epoch": 1007.5, "http_status": 200, "raw_response": {"orders": []}},  # gap 7.5s
        {"finished_epoch": 1009.0, "http_status": 200, "raw_response": {"orders": []}},  # gap 1.5s
    ]
    _, _, stats = analyze_api_poll_stream(poll_records)
    assert abs(stats["pollstream_max_gap_s"] - 7.5) < 1e-4
    assert stats["pollstream_gap_exceeded_count"] == 1


def test_freeze_inputs_local_copy_and_newlines():
    """
    Scenario: When out_dir is provided, inputs must be frozen and copied
    verbatim into out_dir/frozen_inputs/, preserving exact CRLF/LF newlines,
    and SHA-256 must match between source and replica.
    """
    tmp_src_dir = tempfile.mkdtemp()
    tmp_out_dir = tempfile.mkdtemp()

    test_src = os.path.join(tmp_src_dir, "test_lines.txt")
    # Write mixed CRLF and LF newlines
    raw_bytes = b"line1\r\nline2\nline3\r\n"
    with open(test_src, "wb") as f:
        f.write(raw_bytes)

    frozen = run_window_aggregation(
        api_poll_file=test_src,
        initial_response_file=test_src,
        initial_metadata_file=test_src,
        raw_slices_file=test_src,
        abi_check_file=test_src,
        out_dir=tmp_out_dir,
    )
    manifest = frozen["frozen_manifest"]
    for k in ["api_poll_file", "raw_slices_file"]:
        item = manifest[k]
        assert item["verified"] is True
        assert os.path.exists(item["local_copy_path"])
        with open(item["local_copy_path"], "rb") as rf:
            assert rf.read() == raw_bytes


def test_uncovered_canonical_abi_marked_unknown():
    """
    Scenario: Order not present in Canonical ABI check file.
    Its token amounts must NOT be silently set to 0.
    Must be marked as ABI_NOT_COVERED_UNKNOWN, with amount summary accounting.
    """
    order = ApiOrderRecord(
        order_hash=SAMPLE_ORDER_HASH_VALID,
        chain_id=ROBINHOOD_CHAIN_ID,
        order_type="Dutch_V3",
        order_status="open",
        swapper=clean_hex(SAMPLE_SWAPPER_VALID),
        nonce="1",
        created_at=None,
        deadline=None,
        first_seen_epoch=1000.0,
        last_seen_epoch=1000.0,
        seen_poll_count=1,
        cosigner_decay_start_block=None,
        cosigner_exclusive_filler=None,
        cosigner_input_override=None,
        cosigner_output_overrides=[],
        encoded_order="",
        signature="",
        disappeared_from_api=False,
    )
    # Empty canonical_abi_orders:
    report = reconcile_final_window(
        combined_api_orders={SAMPLE_ORDER_HASH_VALID: order},
        decoded_fills=[],
        canonical_abi_orders={},  # empty!
        api_stats={"api_elapsed_seconds": 7200.0, "api_ge_2h": True, "pollstream_polls_total": 1, "pollstream_cache_cap_50_hits": 0, "combined_unique_api_orders": 1},
        chain_log_stats={"total_raw": 0, "valid": 0, "header_metadata_mismatches": 0},
        slice_coverage={"total_slices": 1, "continuous": True},
        frozen_manifest={},
        runtime_probe_meta={},
        window_timing_meta={"is_interim": False},
    )
    assert report["abi_coverage"]["covered_orders"] == 0
    assert report["abi_coverage"]["uncovered_orders"] == 1
    assert len(report["token_metrics"]) == 0
    row = report["population_a_rows"][0]
    assert row["abi_coverage"] == "ABI_NOT_COVERED_UNKNOWN"

