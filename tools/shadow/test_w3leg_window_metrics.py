from tools.shadow.w3leg_window_metrics import analyze_records

SHA = "a" * 64
EXEC_SHA = "b" * 64
CLOCK_NODE = {"source": "linux-monotonic", "host_id": "nitro-node-1", "epoch_id": "boot-abc"}
CLOCK_MAC = {"source": "mac-monotonic", "host_id": "mac-mini-1", "epoch_id": "boot-xyz"}


def control(stream, typ, t, **extra):
    extra.setdefault("clock_identity", CLOCK_NODE)
    return ("capture.jsonl", {"stream_id": stream, "type": typ, "monotonic_ns": t, **extra})


def producer_candidate(**extra):
    return {
        "candidate_id": "candidate-1",
        "route_id": "route-x",
        "pools": ["pool-a", "pool-b", "pool-c"],
        "tokens": ["0xtoken"],
        "canonical_block_hash": "0xqbhash",
        "block_number": 22,
        "qb_quote_status": "CONDITIONAL_GROSS_POSITIVE",
        "qb_gross_profit": "10",
        "qb_is_eligible": True,
        "qb1_quote_status": "CONDITIONAL_GROSS_POSITIVE",
        "qb1_gross_profit": "1000000",
        "qb1_mutually_exclusive_status": "QB1_PROFITABLE",
        "simulated_fill_rate_status": "NOT_RUN",
        "quote_token_decimals": 6,
        "quote_token_metadata_source_sha256": SHA,
        "timing_info": {
            "event_receipt_monotonic_ns": 1_100_000_000,
            "quote_completed_timestamp_ns": 1_200_000_000,
            "next_head_received_monotonic_ns": 1_300_000_000,
            "clock_identity": CLOCK_NODE,
        },
        "quote_completed_timestamp_ns": 1_200_000_000,
        **extra,
    }


def test_candidate_before_common_ready_is_excluded_from_rate_and_gross():
    rows = [
        control("heads", "READY", 1_000_000_000),
        control("heads", "HEARTBEAT", 3_000_000_000),
        control("heads", "END", 4_000_000_000),
        control("candidate", "READY", 1_500_000_000),
        control("candidate", "END", 3_500_000_000),
        ("capture.jsonl", {"stream_id": "candidate", **producer_candidate()}),
        ("capture.jsonl", {"stream_id": "candidate", **producer_candidate(candidate_id="duplicate")}),
        control("candidate", "PRICE_POINT", 2_000_000_000, token="0xtoken", usd_per_token=2.0, price_source_sha256=SHA),
    ]
    result = analyze_records(rows, required_streams=["heads", "candidate"])
    assert result.common_window_verified is True
    assert result.common_window_duration_seconds == 2.0
    assert result.common_window_intervals_ns == [[1_500_000_000, 3_500_000_000]]
    assert result.unique_route_qb == 1
    assert result.duplicate_rows == 1
    assert result.outside_common_window_count == 1
    assert result.in_window_candidate_count == 0
    assert result.candidate_per_hour == 0.0
    assert result.qualified_count == 0
    assert result.forward_qualified_count == 0
    assert result.gross_positive_qb1_count == 0
    assert result.gross_profit_raw_by_token == {}
    assert result.contract_fill_rate == "UNKNOWN"


def test_in_window_producer_candidate_and_trusted_metadata_price_are_counted():
    candidate = producer_candidate()
    candidate["timing_info"].update({
        "event_receipt_monotonic_ns": 1_600_000_000,
        "quote_completed_timestamp_ns": 1_700_000_000,
        "next_head_received_monotonic_ns": 1_800_000_000,
    })
    candidate["quote_completed_timestamp_ns"] = 1_700_000_000
    rows = [
        control("heads", "READY", 1_000_000_000),
        control("heads", "END", 4_000_000_000),
        control("candidate", "READY", 1_500_000_000),
        control("candidate", "END", 3_500_000_000),
        ("capture.jsonl", {"stream_id": "candidate", **candidate}),
        control("candidate", "PRICE_POINT", 2_000_000_000, token="0xtoken", usd_per_token=2.0, price_source_sha256=SHA),
    ]
    result = analyze_records(rows, required_streams=["heads", "candidate"],
                             trusted_token_metadata_sha256s={SHA}, trusted_price_source_sha256s={SHA})
    assert result.common_window_duration_seconds == 2.0
    assert result.in_window_candidate_count == 1
    assert result.qualified_count == 1
    assert result.forward_qualified_count == 1
    assert result.gross_positive_qb1_count == 1
    assert result.gross_profit_raw_by_token == {"0xtoken": 1_000_000}
    assert result.token_decimals_evidence["0xtoken"]["decimals"] == 6
    assert result.usd_gross == 2.0
    assert result.contract_fill_rate == "UNKNOWN"


def test_contract_fill_requires_external_executor_sha_allowlist():
    candidate = producer_candidate(execution_evidence={
        "trusted": True,
        "kind": "UNSIGNED_3HOP_ETH_CALL",
        "executed": True,
        "filled": True,
        "executor_sha256": EXEC_SHA,
    })
    rows = [
        control("s", "READY", 1_000_000_000),
        control("s", "END", 2_000_000_000),
        ("capture.jsonl", {"stream_id": "s", **candidate}),
    ]
    without_root = analyze_records(rows, required_streams=["s"])
    with_root = analyze_records(rows, required_streams=["s"], trusted_executor_sha256s={EXEC_SHA})
    assert without_root.contract_fill_rate == "UNKNOWN"
    assert with_root.contract_fill_rate == 1.0
    assert with_root.contract_fill_denominator == 1


def test_overlapping_stream_gaps_are_subtracted_once_from_common_window():
    in_gap = producer_candidate()
    in_gap["timing_info"].update({
        "event_receipt_monotonic_ns": 2_500_000_000,
        "quote_completed_timestamp_ns": 2_600_000_000,
        "next_head_received_monotonic_ns": 2_700_000_000,
    })
    in_gap["quote_completed_timestamp_ns"] = 2_600_000_000
    rows = [
        control("a", "READY", 1_000_000_000),
        control("a", "GAP", 2_000_000_000, resume_monotonic_ns=3_000_000_000),
        control("a", "END", 5_000_000_000),
        control("b", "READY", 1_000_000_000),
        control("b", "GAP", 2_000_000_000, resume_monotonic_ns=3_000_000_000),
        control("b", "END", 5_000_000_000),
        ("capture.jsonl", {"stream_id": "a", **in_gap}),
    ]
    result = analyze_records(rows, required_streams=["a", "b"])
    assert result.common_window_verified is True
    assert result.common_window_duration_seconds == 3.0
    assert result.common_window_intervals_ns == [[1_000_000_000, 2_000_000_000], [3_000_000_000, 5_000_000_000]]
    assert result.outside_common_window_count == 1
    assert result.gross_positive_qb1_count == 0


def test_duplicate_terminal_conflict_is_counted_and_epoch_clock_does_not_qualify():
    candidate = producer_candidate()
    conflicting = producer_candidate(candidate_id="second", qb1_mutually_exclusive_status="QB1_UNPROFITABLE")
    epoch_only = producer_candidate(candidate_id="epoch", route_id="route-y", canonical_block_hash="0xqbhash2")
    epoch_only["timing_info"] = {"event_receipt_utc": "2026-10-08T00:00:00Z", "next_head_received_epoch_s": 1_900_000_000}
    rows = [
        control("s", "READY", 1_000_000_000),
        control("s", "END", 3_000_000_000),
        ("capture.jsonl", {"stream_id": "s", **candidate}),
        ("capture.jsonl", {"stream_id": "s", **conflicting}),
        ("capture.jsonl", {"stream_id": "s", **epoch_only}),
    ]
    result = analyze_records(rows, required_streams=["s"])
    assert result.duplicate_conflict_count == 1
    assert result.forward_qualified_count == 0
    assert result.unknown_candidate_clock_count == 1
    assert result.gross_positive_qb1_count == 0
    assert result.qb1_math_rate_denominator == 0
    assert result.candidate_outcomes[0]["status"] == "CONFLICTING_DUPLICATE_TERMINAL"


def test_controls_are_not_candidates_and_unverified_raw_span_stays_diagnostic_only():
    rows = [
        ("raw.jsonl", {"type": "CANONICAL_HEAD", "mono_ns": 10_000_000_000}),
        ("raw.jsonl", {"type": "FILTERED_LOG", "mono_ns": 14_000_000_000, "address": "0xPool", "block_hash": "0x1"}),
        ("raw.jsonl", {"type": "CLOSEOUT_EOF", "mono_ns": 14_100_000_000}),
        ("raw.jsonl", {"type": "INPUT_BINDING"}),
        ("raw.jsonl", {"type": "HEARTBEAT", "mono_ns": 14_000_000_000}),
    ]
    result = analyze_records(rows)
    assert result.unique_route_qb == 0
    assert result.raw_pool_touch_count == 1
    assert result.raw_diagnostic_span_seconds == 4.1
    assert result.raw_pool_touches_per_diagnostic_hour == 1 * 3600 / 4.1
    assert result.unknown_record_count == 0
    assert result.common_window_verified is False
    assert result.candidate_per_hour is None
    assert result.status == "DEGENERATE"


def test_clock_identity_mismatch_rejects_cross_host_monotonic_intersection():
    rows = [
        control("node", "READY", 1_000_000_000),
        control("node", "END", 3_000_000_000),
        control("mac", "READY", 1_000_000_000, clock_identity=CLOCK_MAC),
        control("mac", "END", 3_000_000_000, clock_identity=CLOCK_MAC),
    ]
    result = analyze_records(rows, required_streams=["node", "mac"])
    assert result.common_window_verified is False
    assert result.common_window_duration_seconds is None
    assert result.common_window_reason == "CLOCK_IDENTITY_MISMATCH_ACROSS_STREAMS"


def test_candidate_missing_matching_clock_identity_is_not_forward_qualified():
    candidate = producer_candidate()
    del candidate["timing_info"]["clock_identity"]
    rows = [
        control("s", "READY", 1_000_000_000),
        control("s", "END", 3_000_000_000),
        ("capture.jsonl", {"stream_id": "s", **candidate}),
    ]
    result = analyze_records(rows, required_streams=["s"])
    assert result.common_window_verified is True
    assert result.unknown_candidate_clock_count == 1
    assert result.forward_qualified_count == 0
