import hashlib
import json

from tools.shadow.w3leg_window_metrics import analyze_records

SHA = "a" * 64
EXEC_SHA = "b" * 64
CLOCK_NODE = {"source": "linux-monotonic", "host_id": "nitro-node-1", "epoch_id": "boot-abc"}
CLOCK_MAC = {"source": "mac-monotonic", "host_id": "mac-mini-1", "epoch_id": "boot-xyz"}
TEST_HELPER_RUNTIME = "0x60006000"
TEST_HELPER_RUNTIME_SHA = hashlib.sha256(bytes.fromhex(TEST_HELPER_RUNTIME[2:])).hexdigest()
G2_HELPER = "0x0000000000000000000000000000000000004663"
G2_WETH = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
G2_WETH_SLOT51 = "0x49b8509a260f0928e384fcf182b881525dafbf8a09d547eaea145b050f5d29e7"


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
    assert result.unknown_record_count == 0
    assert result.raw_pool_touch_count == 1
    assert result.raw_diagnostic_span_seconds == 4.1
    assert result.raw_pool_touches_per_diagnostic_hour == 1 * 3600 / 4.1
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


def _diagnostic_pump_rows(*, bad_parent=False, one_qb1_error=False):
    segment = "seg-pump-1"
    qb_hash = "0x" + "a" * 64
    qb1_hash = "0x" + "b" * 64
    terminal = {"number": 23, "hash": qb1_hash, "parent_hash": "0x" + ("c" if bad_parent else "a") * 64,
                "mono_ns": 5_000_000_000}
    rows = [
        control(segment, "READY", 1_000_000_000),
        ("pump.jsonl", {"stream_id": segment, "segment_id": segment,
            "type": "HEALTH_GUARDRAIL_CONFIG", "max_head_lag_s": 2.0,
            "continuous_mismatch_threshold_s": 30.0,
            "single_block_action": "DROP_BLOCK_AND_RECORD",
            "continuous_mismatch_action": "TERMINATE_SESSION", "socket_silence_checked": True}),
        ("pump.jsonl", {"stream_id": segment, "type": "CANONICAL_HEAD", "number": 22,
                        "hash": qb_hash, "parent_hash": "0x" + "9" * 64,
                        "mono_ns": 1_500_000_000, "clock_identity": CLOCK_NODE}),
        ("pump.jsonl", {"stream_id": segment, "type": "FILTERED_LOG", "block_number": "0x16",
                        "block_hash": qb_hash, "address": "0xpool", "mono_ns": 2_000_000_000,
                        "clock_identity": CLOCK_NODE}),
        ("pump.jsonl", {"stream_id": segment, "type": "CANONICAL_HEAD", "number": 23,
                        "hash": qb1_hash, "parent_hash": qb_hash, "mono_ns": terminal["mono_ns"],
                        "clock_identity": CLOCK_NODE}),
    ]
    closeout_cases = []
    qb1_gross = ["100", "-200", "300", "-400"]
    routes_amounts = [("forward", "1000000000000000"), ("reverse", "1000000000000000"),
                      ("forward", "10000000000000000"), ("reverse", "10000000000000000")]
    for index, (route, amount) in enumerate(routes_amounts):
        case_id = f"{segment}:22:{route}:{amount}"
        for phase in ("qb", "qb_plus_1"):
            block_number = 22 if phase == "qb" else 23
            block_hash = qb_hash if phase == "qb" else qb1_hash
            rpc_case_id = case_id
            start = 3_000_000_000 if phase == "qb" else 5_100_000_000
            done = 4_000_000_000 if phase == "qb" else 6_000_000_000
            status = "UNSIGNED_ETH_CALL_OK"
            gross = str(-index - 1) if phase == "qb" else qb1_gross[index]
            error = None
            if one_qb1_error and phase == "qb_plus_1" and index == 0:
                status, gross, error = "RPC_TIMEOUT", None, "fixture timeout"
            case_event_id = case_id
            if status == "UNSIGNED_ETH_CALL_OK":
                numeric_gross = int(gross)
                words = [0] * 15
                words[12] = int(amount)
                words[13] = int(amount) + numeric_gross
                words[14] = numeric_gross % (1 << 256)
                reverse = 1 if route == "reverse" else 0
                calldata = "0x0a3395f5" + format(int(amount), "064x") + format(reverse, "064x")
                response_raw = "0x" + "".join(format(word, "064x") for word in words)
            else:
                calldata, response_raw = "0x0a3395f5" + format(int(amount), "064x") + format(0, "064x"), {"code": -32000}
            for rpc_index in range(6):
                request_ns = start + 100_000_000 + rpc_index * 100_000_000
                response_ns = request_ns + 50_000_000
                method = "eth_getCode" if rpc_index < 3 else ("eth_getBlockByNumber" if rpc_index < 5 else "eth_call")
                is_eth_call = method == "eth_call"
                code_raw = "0x60006000"
                response_value = response_raw if is_eth_call else (code_raw if method == "eth_getCode" else {"number": "0x16"})
                code_params = ["0x" + format(rpc_index + 1, "040x"), "0x16" if phase == "qb" else "0x17"]
                response_text = json.dumps(code_raw, sort_keys=True, separators=(",", ":"))
                rows.append(("pump.jsonl", {
                    "stream_id": segment, "segment_id": segment, "clock_identity": CLOCK_NODE,
                    "type": "G2_DIAGNOSTIC_RPC", "case_id": rpc_case_id, "phase": phase,
                    "phase_block_number": block_number, "phase_block_hash": block_hash,
                    "method": method,
                    "params": (code_params if method == "eth_getCode" else ([{"to": G2_HELPER, "data": calldata}, "0x16" if phase == "qb" else "0x17",
                        {G2_HELPER: {"code": TEST_HELPER_RUNTIME}, G2_WETH: {"stateDiff": {G2_WETH_SLOT51: "0x" + format(int(amount), "064x")}}}]
                        if is_eth_call else ["latest", False])),
                    "response_raw": response_value,
                    **({"response_sha256": hashlib.sha256(response_text.encode()).hexdigest(),
                        "response_bytes": len(response_text.encode())} if method == "eth_getCode" else {}),
                    "request_mono_ns": request_ns, "response_mono_ns": response_ns,
                }))
            row = {
                "stream_id": segment, "segment_id": segment, "clock_identity": CLOCK_NODE,
                "type": "G2_DIAGNOSTIC_CASE", "mode": "DIAGNOSTIC_COMPARE_ONLY",
                "case_id": case_event_id,
                "block_number": block_number, "block_hash": block_hash, "route_id": route,
                "amount_in_weth": amount, "phase": phase, "status": status,
                "gross_delta_wei": gross, "started_mono_ns": start, "completed_mono_ns": done,
                "phase_block_number": block_number, "phase_block_hash": block_hash,
                "health_valid": True, "health_epoch_start": 0, "health_epoch_end": 0,
                "log_receive_mono_ns": 2_000_000_000,
                "rpc_count": 6, "error": error, "formal_candidate_qualified": False,
                "qualification": "UNKNOWN",
            }
            rows.append(("pump.jsonl", row))
            closeout_cases.append({
                "case_id": case_id, "phase": phase, "status": status,
                "gross_delta_wei": gross, "completed_mono_ns": done, "rpc_count": 6,
                "late": False, "terminal_observed": True, "error": error,
                "formal_candidate_qualified": False,
            })
    rows.extend([
        ("pump.jsonl", {"stream_id": segment, "segment_id": segment, "clock_identity": CLOCK_NODE,
                         "type": "G2_DIAGNOSTIC_CLOSEOUT", "mono_ns": 7_000_000_000,
                         "block_number": 22, "block_hash": qb_hash, "touch_mono_ns": 2_000_000_000,
                         "next_head_terminal": terminal, "terminal_observed": not bad_parent,
                         "cases": closeout_cases, "cases_expected": 8, "cases_observed": 8,
                         "health_valid": True,
                         "late_count": 0, "drop_counts": {"busy": 1, "duplicate_touch": 2},
                         "drop_events": [], "formal_candidate_qualified": False,
                         "qualification": "UNKNOWN"}),
        control(segment, "END", 11_000_000_000),
    ])
    return rows


def test_diagnostic_pump_counts_helper_outcomes_only_after_exact_link_and_closed_window():
    result = analyze_records(_diagnostic_pump_rows(), required_streams=["seg-pump-1"],
                             trusted_g2_helper_runtime_sha256s={TEST_HELPER_RUNTIME_SHA})
    pump = result.diagnostic_pump
    assert result.common_window_verified is True
    assert result.common_window_duration_seconds == 10.0
    assert result.unique_route_qb == 0
    assert result.unknown_record_count == 0
    assert pump["unique_touch_count"] == 1
    assert pump["unique_route_case_count"] == 4
    assert pump["expected_phase_case_count"] == 8
    assert pump["phase_status_counts"]["qb"] == {"UNSIGNED_ETH_CALL_OK": 4}
    assert pump["phase_status_counts"]["qb_plus_1"] == {"UNSIGNED_ETH_CALL_OK": 4}
    assert len(pump["raw_eth_call_numeric_audit"]) == 8
    assert all(x["numeric_match"] and x["calldata_amount_match"]
               and x["calldata_route_match"] and x["calldata_block_match"]
               and x["gross_matches_balance_delta"]
               and x["helper_runtime_trusted"] and x["synthetic_input_amount_match"]
               and x["initial_weth_matches_synthetic_amount"]
               for x in pump["raw_eth_call_numeric_audit"])
    assert pump["valid_closed_diagnostic_case_set_count"] == 1
    assert pump["qb_forward_helper_success_count"] == 4
    assert pump["qb_plus_1_helper_success_count"] == 4
    assert pump["qb_plus_1_helper_gross_positive_count"] == 2
    assert pump["raw_counterfactual_sum_not_executable_wei"] == -200
    assert pump["raw_counterfactual_sum_status"] == "RAW_COUNTERFACTUAL_SUM_NOT_EXECUTABLE"
    assert pump["best_positive_gross_per_touch_upper_bound_wei"] == 300
    assert pump["best_positive_gross_per_touch_upper_bound_status"] == "COUNTERFACTUAL_MAX_ZERO_OR_CASE_GROSS_NOT_EXECUTABLE"


def test_diagnostic_pump_requires_health_contract_stable_phase_refs_and_raw_code_hashes():
    rows = _diagnostic_pump_rows()
    result = analyze_records(rows, required_streams=["seg-pump-1"],
                             trusted_g2_helper_runtime_sha256s={TEST_HELPER_RUNTIME_SHA})
    pump = result.diagnostic_pump
    assert pump["health_guardrail_audit"]["valid_segment_count"] == 1
    assert pump["health_guardrail_audit"]["expected_policy"]["max_head_lag_s"] == 2.0
    assert pump["health_guardrail_audit"]["expected_policy"]["continuous_mismatch_threshold_s"] == 30.0
    assert pump["raw_eth_get_code_integrity_failure_count"] == 0
    assert len(pump["raw_eth_get_code_audit"]) == 24
    expected_raw_code_sha = hashlib.sha256(bytes.fromhex("60006000")).hexdigest()
    assert {row["raw_code_sha256"] for row in pump["raw_eth_get_code_audit"]} == {expected_raw_code_sha}
    assert all(row["producer_response_sha256_matches"] and row["producer_response_bytes_matches"]
               for row in pump["raw_eth_get_code_audit"])
    assert pump["valid_closed_diagnostic_case_set_count"] == 1
    assert all(audit["raw_code_rpc_complete"] and audit["phase_block_reference_matches"]
               and audit["stable_case_id_rpc_match"] for audit in pump["raw_eth_call_numeric_audit"])

    invalidated_rows = _diagnostic_pump_rows()
    target_id = "seg-pump-1:22:forward:1000000000000000"
    for _, rec in invalidated_rows:
        if rec.get("type") == "G2_DIAGNOSTIC_CASE" and rec.get("case_id") == target_id and rec.get("phase") == "qb_plus_1":
            rec["health_valid"] = False
            rec["health_epoch_end"] = 1
        if rec.get("type") == "G2_DIAGNOSTIC_CLOSEOUT":
            rec["health_valid"] = False
            for case in rec["cases"]:
                if case.get("case_id") == target_id:
                    case["health_valid"] = False
    invalidated_rows.append(("pump.jsonl", {
        "stream_id": "seg-pump-1", "segment_id": "seg-pump-1", "clock_identity": CLOCK_NODE,
        "type": "HEALTH_GUARDRAIL_TRANSITION", "status": "UNHEALTHY", "source": "NEW_HEAD",
        "observed_lag_s": 2.1, "max_head_lag_s": 2.0,
        "continuous_mismatch_threshold_s": 30.0, "health_epoch": 1,
        "block_number": 23, "block_hash": "0x" + "b" * 64, "mono_ns": 5_500_000_000,
    }))
    invalidated_rows.append(("pump.jsonl", {
        "stream_id": "seg-pump-1", "segment_id": "seg-pump-1", "clock_identity": CLOCK_NODE,
        "type": "G2_DIAGNOSTIC_HEALTH_INVALIDATE", "invalidated_case_ids": [target_id],
        "mono_ns": 5_500_000_000,
    }))
    invalidated = analyze_records(invalidated_rows, required_streams=["seg-pump-1"],
                                  trusted_g2_helper_runtime_sha256s={TEST_HELPER_RUNTIME_SHA}).diagnostic_pump
    assert invalidated["health_guardrail_audit"]["health_invalidation_case_count"] == 4
    assert invalidated["health_guardrail_audit"]["transition_boundary_invalidated_case_count"] == 4
    assert invalidated["health_invalid_closeout_count"] == 1
    assert invalidated["valid_closed_diagnostic_case_set_count"] == 0
    assert invalidated["qb_plus_1_helper_gross_positive_count"] == 0

    transition_only_rows = _diagnostic_pump_rows()
    transition_only_rows.append(("pump.jsonl", {
        "stream_id": "seg-pump-1", "segment_id": "seg-pump-1", "clock_identity": CLOCK_NODE,
        "type": "HEALTH_GUARDRAIL_TRANSITION", "status": "UNHEALTHY", "source": "NEW_HEAD",
        "observed_lag_s": 2.1, "max_head_lag_s": 2.0,
        "continuous_mismatch_threshold_s": 30.0, "health_epoch": 1,
        "block_number": 23, "block_hash": "0x" + "b" * 64, "mono_ns": 5_500_000_000,
    }))
    transition_only = analyze_records(transition_only_rows, required_streams=["seg-pump-1"],
                                      trusted_g2_helper_runtime_sha256s={TEST_HELPER_RUNTIME_SHA}).diagnostic_pump
    assert transition_only["health_guardrail_audit"]["transition_boundary_invalidated_case_count"] == 4
    assert transition_only["valid_closed_diagnostic_case_set_count"] == 0

    bad_config_rows = _diagnostic_pump_rows()
    for _, rec in bad_config_rows:
        if rec.get("type") == "HEALTH_GUARDRAIL_CONFIG":
            rec["max_head_lag_s"] = 60.0
    bad_config = analyze_records(bad_config_rows, required_streams=["seg-pump-1"],
                                 trusted_g2_helper_runtime_sha256s={TEST_HELPER_RUNTIME_SHA}).diagnostic_pump
    assert bad_config["health_guardrail_audit"]["valid_segment_count"] == 0
    assert bad_config["valid_closed_diagnostic_case_set_count"] == 0

    bad_transition_rows = _diagnostic_pump_rows()
    bad_transition_rows.append(("pump.jsonl", {
        "stream_id": "seg-pump-1", "segment_id": "seg-pump-1", "clock_identity": CLOCK_NODE,
        "type": "HEALTH_GUARDRAIL_TRANSITION", "status": "HEALTHY", "source": "NEW_HEAD",
        "observed_lag_s": 0.1, "max_head_lag_s": 60.0,
        "continuous_mismatch_threshold_s": 30.0, "health_epoch": 1,
        "block_number": 23, "block_hash": "0x" + "b" * 64, "mono_ns": 6_500_000_000,
    }))
    bad_transition = analyze_records(bad_transition_rows, required_streams=["seg-pump-1"],
                                     trusted_g2_helper_runtime_sha256s={TEST_HELPER_RUNTIME_SHA}).diagnostic_pump
    assert bad_transition["health_guardrail_audit"]["valid_segment_count"] == 0
    assert bad_transition["health_guardrail_audit"]["invalid_transition_segment_ids"] == ["seg-pump-1"]
    assert bad_transition["valid_closed_diagnostic_case_set_count"] == 0

    bad_raw_rows = _diagnostic_pump_rows()
    for _, rec in bad_raw_rows:
        if rec.get("type") == "G2_DIAGNOSTIC_RPC" and rec.get("method") == "eth_getCode":
            rec["response_raw"] = "0x6001"
            break
    bad_raw = analyze_records(bad_raw_rows, required_streams=["seg-pump-1"],
                              trusted_g2_helper_runtime_sha256s={TEST_HELPER_RUNTIME_SHA}).diagnostic_pump
    assert bad_raw["raw_eth_get_code_integrity_failure_count"] == 1
    assert bad_raw["valid_closed_diagnostic_case_set_count"] == 0

    bad_phase_ref_rows = _diagnostic_pump_rows()
    for _, rec in bad_phase_ref_rows:
        if (rec.get("type") == "G2_DIAGNOSTIC_RPC" and rec.get("method") == "eth_getCode"
                and rec.get("phase") == "qb_plus_1"):
            rec["phase_block_number"] = 22
            break
    bad_phase_ref = analyze_records(bad_phase_ref_rows, required_streams=["seg-pump-1"],
                                    trusted_g2_helper_runtime_sha256s={TEST_HELPER_RUNTIME_SHA}).diagnostic_pump
    assert bad_phase_ref["raw_eth_get_code_integrity_failure_count"] == 1
    assert bad_phase_ref["valid_closed_diagnostic_case_set_count"] == 0

    groups = pump["direction_amount_metrics"]
    assert groups["forward:1000000000000000"]["signed_gross_delta_wei_samples"] == [100]
    assert groups["forward:1000000000000000"]["observed_independent_case_per_hour"] == 360
    assert groups["forward:1000000000000000"]["positive_gross_count_per_hour"] == 360
    assert groups["reverse:1000000000000000"]["signed_gross_delta_wei_samples"] == [-200]
    assert groups["reverse:1000000000000000"]["positive_gross_rate_status"] == "COMPUTED_DIAGNOSTIC_CASES"
    assert "qb_plus_1_gross_delta_wei_per_hour" not in pump
    assert pump["rpc_case_latency"]["case_sample_count"] == 8
    assert pump["rpc_case_latency"]["p50_ms"] == 300
    assert pump["rpc_case_latency"]["p99_ms"] == 300
    assert pump["phase_case_wall_duration"]["qb"]["case_sample_count"] == 4
    assert pump["phase_case_wall_duration"]["qb"]["p50_ms"] == 1000
    assert pump["phase_case_wall_duration"]["qb"]["p99_ms"] == 1000
    assert pump["phase_case_wall_duration"]["qb_plus_1"]["p50_ms"] == 900
    assert pump["qB_trigger_to_case_completion"]["case_sample_count"] == 4
    assert pump["qB_trigger_to_case_completion"]["p50_ms"] == 2000
    assert pump["qB_trigger_to_case_completion"]["p99_ms"] == 2000
    assert pump["qB_trigger_to_four_case_batch_completion"]["touch_group_sample_count"] == 1
    assert pump["qB_trigger_to_four_case_batch_completion"]["p50_ms"] == 2000
    assert pump["qB_trigger_to_four_case_batch_completion"]["terminal_remaining_p50_ms"] == 1000
    assert pump["qb_done_to_exact_terminal"]["remaining_ms_samples"] == [1000] * 4
    assert pump["qb_done_to_exact_terminal"]["positive_remaining_fraction"] == 1.0
    assert pump["qb_done_to_exact_terminal"]["p50_remaining_ms"] == 1000
    assert "not a feed-lead" in pump["qb_done_to_exact_terminal"]["interpretation"]
    assert pump["production_contract_fill_rate"] == "UNKNOWN"
    assert pump["formal_candidate_qualified_count"] is None


def test_diagnostic_pump_retains_qb1_failure_drop_and_abort_without_success_rate():
    rows = _diagnostic_pump_rows(bad_parent=True, one_qb1_error=True)
    segment = "seg-pump-1"
    rows.append(("pump.jsonl", {"stream_id": segment, "segment_id": segment,
        "clock_identity": CLOCK_NODE, "type": "G2_DIAGNOSTIC_DROP", "reason": "busy"}))
    rows.append(("pump.jsonl", {"stream_id": segment, "segment_id": segment,
        "clock_identity": CLOCK_NODE, "type": "G2_DIAGNOSTIC_DROP", "reason": "duplicate_touch"}))
    rows.append(("pump.jsonl", {"stream_id": segment, "segment_id": segment,
        "clock_identity": CLOCK_NODE, "type": "G2_DIAGNOSTIC_ABORT",
        "active_window": {"block_number": 22, "block_hash": "0x" + "a" * 64,
                          "expected_case_ids": ["seg-pump-1:22:forward:1000000000000000"]},
        "missing_cases": [{"case_id": "seg-pump-1:22:forward:1000000000000000",
                           "phase": "qb_plus_1", "status": "NULL_ABORTED", "gross_delta_wei": None}]}))
    result = analyze_records(rows, required_streams=[segment],
                             trusted_g2_helper_runtime_sha256s={TEST_HELPER_RUNTIME_SHA})
    pump = result.diagnostic_pump
    assert pump["phase_status_counts"]["qb_plus_1"]["RPC_TIMEOUT"] == 1
    assert pump["phase_status_counts"]["qb_plus_1"]["NULL_ABORTED"] == 1
    assert pump["drop_reason_counts"] == {"busy": 1, "duplicate_touch": 1}
    assert pump["closeout_drop_reason_counts"] == {"busy": 1, "duplicate_touch": 2}
    assert pump["abort_missing_case_count"] == 1
    assert pump["expected_phase_case_count"] == 10
    assert pump["linked_parent_closeout_count"] == 0
    assert pump["raw_counterfactual_sum_not_executable_wei"] is None
    assert pump["gross_per_hour_status"] == "NO_AGGREGATE_GROSS_PER_HOUR_REPORTED"
    assert pump["production_contract_fill_rate"] == "UNKNOWN"


def test_diagnostic_pump_redecodes_raw_eth_call_and_rejects_reported_gross_mismatch():
    rows = _diagnostic_pump_rows()
    for _, rec in rows:
        if rec.get("type") == "G2_DIAGNOSTIC_CASE" and rec.get("phase") == "qb_plus_1" and rec.get("route_id") == "forward" and rec.get("amount_in_weth") == "1000000000000000":
            rec["gross_delta_wei"] = "101"
        if rec.get("type") == "G2_DIAGNOSTIC_CLOSEOUT":
            for case in rec["cases"]:
                if case.get("phase") == "qb_plus_1" and case.get("case_id", "").endswith(":forward:1000000000000000"):
                    case["gross_delta_wei"] = "101"
    result = analyze_records(rows, required_streams=["seg-pump-1"],
                             trusted_g2_helper_runtime_sha256s={TEST_HELPER_RUNTIME_SHA})
    pump = result.diagnostic_pump
    bad = [x for x in pump["raw_eth_call_numeric_audit"] if x["phase"] == "qb_plus_1" and x["raw_gross_delta_wei"] == 100]
    assert len(bad) == 1
    assert bad[0]["producer_gross_delta_wei"] == "101"
    assert bad[0]["numeric_match"] is False
    assert bad[0]["gross_matches_balance_delta"] is True
    assert pump["successful_case_numeric_mismatch_count"] == 1
    assert pump["raw_counterfactual_sum_not_executable_wei"] is None
    assert pump["gross_per_hour_status"] == "NO_AGGREGATE_GROSS_PER_HOUR_REPORTED"


def test_terminal_gap_reason_remains_unknown_in_common_window():
    rows = [
        control("s", "READY", 1_000_000_000),
        control("s", "GAP", 2_000_000_000, gap_reason="TASK_CANCELLED"),
        control("s", "STREAM_END", 2_000_000_100),
    ]
    result = analyze_records(rows, required_streams=["s"])
    assert result.common_window_verified is False
    assert result.common_window_duration_seconds is None
    assert result.common_window_reason == "UNKNOWN_GAP_BOUNDARY"


def test_terminal_gap_keeps_only_heartbeat_verified_diagnostic_prefix():
    rows = _diagnostic_pump_rows()
    rows = [(source, rec) for source, rec in rows if rec.get("type") != "END"]
    rows.extend(control("seg-pump-1", "HEARTBEAT", t) for t in range(2_000_000_000, 8_000_000_000, 1_000_000_000))
    rows.extend([
        control("seg-pump-1", "GAP", 8_000_000_000, gap_reason="TASK_CANCELLED"),
        control("seg-pump-1", "STREAM_END", 8_100_000_000),
    ])
    result = analyze_records(rows, required_streams=["seg-pump-1"],
                             trusted_g2_helper_runtime_sha256s={TEST_HELPER_RUNTIME_SHA})
    pump = result.diagnostic_pump
    assert result.common_window_verified is False
    assert result.common_window_duration_seconds is None
    assert result.common_window_reason == "UNKNOWN_GAP_BOUNDARY"
    assert result.diagnostic_prefix_verified is True
    assert result.diagnostic_prefix_duration_seconds == 7.0
    assert result.stream_windows["seg-pump-1"]["unknown_gap_terminal"] is True
    assert result.stream_windows["seg-pump-1"]["heartbeat_prefix_complete"] is True
    assert pump["common_window_verified"] is False
    assert pump["diagnostic_prefix_duration_seconds"] == 7.0
    assert pump["direction_amount_metrics"]["forward:1000000000000000"]["observed_independent_case_per_hour"] == 3600 / 7
    assert pump["raw_counterfactual_sum_status"] == "RAW_COUNTERFACTUAL_SUM_NOT_EXECUTABLE"
