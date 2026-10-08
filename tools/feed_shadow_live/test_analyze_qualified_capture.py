import unittest

from tools.feed_shadow_live.analyze_qualified_capture import (
    QualifiedCaptureAnalyzer,
    T009_RETRY_TAG,
)


TOPIC_V2 = "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"
TOPIC_V4 = "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f"
V4_MANAGER = "0x8366a39cc670b4001a1121b8f6a443a643e40951"
POOL = "0x" + "11" * 20
TX = "0x" + "22" * 32
BLOCK = "0x" + "33" * 32
V4_ID = "0x" + "44" * 32


def observed(row):
    return {"kind": "observed", "collector": row}


def lifecycle(analyzer, *, ready=100, end=1_800_000_000_100, status="COMPLETED", clean=True, exit_ok=True, whitelist=None):
    start = {"kind": "start", "clock_implementation": "clock_gettime(CLOCK_MONOTONIC)"}
    if whitelist is not None:
        v2v3, v4 = whitelist
        start["inputs"] = {
            "capture_scope": "full_whitelist",
            "v2v3_addresses": v2v3,
            "v4_pool_ids": v4,
            "v2v3_count": len(v2v3),
            "v4_count": len(v4),
            "whitelist_total": len(v2v3) + len(v4),
            "pool_whitelist_sha256": "a" * 64,
            "watchlist_sha256": "b" * 64,
        }
    analyzer.consume(1, observed(start))
    analyzer.consume(2, observed({"kind": "channels_ready", "mono_ns": ready}))
    analyzer.consume(3, observed({"kind": "end", "mono_ns": end, "status": status}))
    analyzer.consume(4, {"kind": "summary", "input_closed": True, "result": {"early_pipe_close": not clean}})
    analyzer.consume(5, {"kind": "collector_exit", "successful": exit_ok})
    analyzer.consume(6, causal_candidate(88, 100_000_000))


def qualified_prediction(*, data="0x" + "00" * 64, done=120):
    return {
        "kind": "simulation_result",
        "schema": "feed_shadow_live.automatic_prefetch.v1",
        "status": "QUALIFIED_BLOCK_PREDICTION",
        "qualified": True,
        "prediction_counted": True,
        "block_output_attempts": 1,
        "execution_mode": "HOT",
        "hot_path_rpc_calls": 0,
        "feed_received_mono_ns": 100,
        "prediction_done_mono_ns": done,
        "result": {
            "schema": "feed_sequential_shadow.output.v1",
            "status": "NITRO_REVM_SEQUENTIAL_COMPLETE",
            "block_number": 88,
            # Feed candidate hash is not a canonical post-header binding.
            "block_hash": "0x" + "99" * 32,
            "decoded_tx_count": 1,
            "decoded_hashes_match_expected": True,
            "qualification": {
            "qualified": True,
            "gates": {
                "parent_anchor": True,
                "prefix_complete": True,
                "environment_complete": True,
                "chain_id_matches": True,
                "l1_context_complete": True,
                "arbos_semantics_supported": True,
            },
        },
            "tx_results": [{
                "tx_hash": TX,
                "status": "SUCCESS",
                "error": None,
                "logs": [{"address": POOL, "topics": [TOPIC_V2], "data": data}],
            }],
        },
    }


def actual_log(log_index, *, data="0x" + "00" * 64, mono=110):
    log = {
        "address": POOL,
        "blockHash": BLOCK,
        "blockNumber": "0x58",
        "transactionHash": TX,
        "transactionIndex": "0x0",
        "logIndex": hex(log_index),
        "topics": [TOPIC_V2],
        "data": data,
        "removed": False,
    }
    import json
    return observed({"kind": "logs", "mono_ns": mono, "raw": json.dumps({"params": {"result": log}})})


def causal_candidate(number=88, feed_mono=100):
    return {"kind": "causal_input_candidate", "mapping": {"locked_before_feed": True},
            "child_header_known_fields": {"number": hex(number)}, "feed_source_mono_ns": feed_mono}


class QualifiedCaptureAnalyzerTests(unittest.TestCase):
    def retry_lifecycle(self, analyzer, *, ready=10_000_000_000, duration_s=1500, tag=T009_RETRY_TAG, minimum=1500):
        end = ready + duration_s * 1_000_000_000
        analyzer.consume(1, observed({"kind": "start", "clock_implementation": "clock_gettime(CLOCK_MONOTONIC)"}))
        analyzer.consume(2, observed({"kind": "capture_plan", "retry_authorization_tag": tag,
                                     "minimum_valid_duration_s": minimum,
                                     "channels_ready_mono_ns": ready,
                                     "target_end_mono_ns": end,
                                     "stop_before_utc": "2026-10-08T14:19:00Z"}))
        analyzer.consume(3, observed({"kind": "channels_ready", "mono_ns": ready}))
        analyzer.consume(4, observed({"kind": "end", "mono_ns": end, "status": "COMPLETED"}))
        analyzer.consume(5, {"kind": "summary", "input_closed": True, "result": {"early_pipe_close": False}})
        analyzer.consume(6, {"kind": "collector_exit", "successful": True})

    def test_this_round_explicit_start_allows_exact_1500_second_window_only(self):
        ready = 10_000_000_000
        analyzer = QualifiedCaptureAnalyzer(capture_start_mono_ns=ready)
        self.retry_lifecycle(analyzer, ready=ready)
        analyzer.consume(7, qualified_prediction())
        result, _ = analyzer.result(gzip_eof_validated=True, source_sha256="a" * 64, source_size_bytes=1)
        self.assertEqual(result["status"], "COMPLETE")
        req = result["capture_requirements"]
        self.assertEqual(req["minimum_seconds"], 1500)
        self.assertEqual(req["raw_window_seconds"], 1500)
        self.assertEqual(req["effective_window_seconds"], 1500)
        self.assertEqual(req["retry_authorization_tag"], T009_RETRY_TAG)

        legacy = QualifiedCaptureAnalyzer()
        self.retry_lifecycle(legacy, ready=ready)
        old_result, _ = legacy.result(gzip_eof_validated=True, source_sha256="b" * 64, source_size_bytes=1)
        self.assertEqual(old_result["status"], "INELIGIBLE_CAPTURE")
        self.assertEqual(old_result["capture_requirements"]["minimum_seconds"], 1800)

    def test_mismatch_intervals_are_clipped_and_reduce_effective_eligibility(self):
        ready = 100_000_000_000
        analyzer = QualifiedCaptureAnalyzer(capture_start_mono_ns=ready)
        self.retry_lifecycle(analyzer, ready=ready, duration_s=1600)
        # Starts before capture and recovers 101 seconds after readiness: only
        # the 101 seconds inside the planned window are deducted.
        analyzer.consume(7, observed({"kind": "mismatch_started", "started_mono_ns": ready - 50_000_000_000, "reason": "HEAD_MISMATCH"}))
        analyzer.consume(8, observed({"kind": "mismatch_recovered", "started_mono_ns": ready - 50_000_000_000,
                                     "recovered_mono_ns": ready + 101_000_000_000, "duration_ns": 151_000_000_000,
                                     "reason": "HEAD_MISMATCH"}))
        result, _ = analyzer.result(gzip_eof_validated=True, source_sha256="c" * 64, source_size_bytes=1)
        req = result["capture_requirements"]
        self.assertEqual(req["raw_window_seconds"], 1600)
        self.assertEqual(req["mismatch_badspan_seconds"], 101)
        self.assertEqual(req["effective_window_seconds"], 1499)
        self.assertEqual(req["mismatch_intervals"][0]["start_mono_ns"], ready)
        self.assertEqual(result["status"], "INELIGIBLE_CAPTURE")

    def test_unrecovered_mismatch_is_deducted_through_planned_end(self):
        ready = 30_000_000_000
        analyzer = QualifiedCaptureAnalyzer(capture_start_mono_ns=ready)
        self.retry_lifecycle(analyzer, ready=ready, duration_s=1600)
        analyzer.consume(7, observed({"kind": "mismatch_started", "started_mono_ns": ready + 1400_000_000_000, "reason": "HEAD_SILENCE_OVER_2S"}))
        result, _ = analyzer.result(gzip_eof_validated=True, source_sha256="d" * 64, source_size_bytes=1)
        req = result["capture_requirements"]
        self.assertEqual(req["mismatch_badspan_seconds"], 200)
        self.assertEqual(req["effective_window_seconds"], 1400)
        self.assertTrue(req["mismatch_intervals"][0]["open_at_capture_end"])
        self.assertEqual(result["status"], "INELIGIBLE_CAPTURE")

    def test_predictions_inside_recovered_mismatch_are_excluded_from_net(self):
        ready = 35_000_000_000
        analyzer = QualifiedCaptureAnalyzer(capture_start_mono_ns=ready)
        self.retry_lifecycle(analyzer, ready=ready, duration_s=1501)
        pred = qualified_prediction(done=ready + 1_100_000_000)
        pred["feed_received_mono_ns"] = ready + 1_000_000_000
        analyzer.consume(7, pred)
        analyzer.consume(8, actual_log(1, mono=ready + 1_200_000_000))
        started = ready + 900_000_000
        analyzer.consume(9, observed({"kind": "mismatch_started", "started_mono_ns": started, "reason": "HEAD_MISMATCH"}))
        analyzer.consume(10, observed({"kind": "mismatch_recovered", "started_mono_ns": started,
                                      "recovered_mono_ns": ready + 1_900_000_000,
                                      "duration_ns": 1_000_000_000, "reason": "HEAD_MISMATCH"}))
        result, joins = analyzer.result(gzip_eof_validated=True, source_sha256="f" * 64, source_size_bytes=1)
        self.assertEqual(result["status"], "COMPLETE")
        self.assertEqual(result["qualified_prediction_blocks"], 0)
        self.assertEqual(result["capture_coverage"]["actual_log_denominator"], 1)
        self.assertEqual(result["capture_requirements"]["mismatch_affected_prediction_blocks"], [88])
        self.assertEqual(result["net_ms_actual_arrival_minus_prediction_done"]["status"], "UNKNOWN")
        self.assertEqual(joins, [])

    def test_late_block_discard_removes_prediction_and_net_but_keeps_actual_coverage(self):
        ready = 40_000_000_000
        analyzer = QualifiedCaptureAnalyzer(capture_start_mono_ns=ready)
        self.retry_lifecycle(analyzer, ready=ready, duration_s=1500)
        pred = qualified_prediction(done=ready + 20)
        pred["feed_received_mono_ns"] = ready + 10
        analyzer.consume(7, pred)
        analyzer.consume(8, actual_log(1, mono=ready + 30))
        # Discard arrives after prediction and actual log; final qualification
        # must still remove the whole affected block from prediction and NET.
        analyzer.consume(9, observed({"kind": "block_discarded", "feed_seq": 99, "number": 88,
                                    "hash": BLOCK, "mono_ns": ready + 40,
                                    "reason": "FEED_HEAD_PENDING_OVER_2S"}))
        result, joins = analyzer.result(gzip_eof_validated=True, source_sha256="e" * 64, source_size_bytes=1)
        self.assertEqual(result["qualified_prediction_blocks"], 0)
        self.assertEqual(result["capture_coverage"]["actual_log_denominator"], 1)
        self.assertEqual(result["capture_coverage"]["unqualified_or_uncovered_actual_logs"], 1)
        self.assertEqual(result["net_ms_actual_arrival_minus_prediction_done"]["status"], "UNKNOWN")
        self.assertEqual(joins, [])

    def test_complete_block_uses_full_actual_denominator_and_keeps_negative_net(self):
        analyzer = QualifiedCaptureAnalyzer()
        lifecycle(analyzer)
        analyzer.consume(6, qualified_prediction())
        analyzer.consume(7, actual_log(1))
        analyzer.consume(8, actual_log(2, data="0x" + "01" * 64))
        result, joins = analyzer.result(gzip_eof_validated=True, source_sha256="a" * 64, source_size_bytes=10)
        self.assertEqual(result["status"], "COMPLETE")
        self.assertEqual(result["qualified_block_conditional"]["actual_log_denominator"], 2)
        self.assertIsNone(result["qualified_prediction_log_count"])
        self.assertEqual(result["observed_prediction_topic_event_count"], 1)
        self.assertIsNone(result["qualified_block_conditional"]["prediction_precision"])
        self.assertIsNone(result["qualified_block_conditional"]["pool_type_metrics"]["V2"]["false_positive_predictions"])
        self.assertEqual(result["qualified_block_conditional"]["exact_payload_matches"], 1)
        self.assertEqual(result["qualified_block_conditional"]["conditional_exact_hitrate"], 0.5)
        self.assertEqual(result["qualified_block_conditional"]["pool_type_metrics"]["V2"]["unpredicted_actuals"], 1)
        self.assertLess(joins[0]["net_ms"], 0)
        self.assertEqual(result["net_ms_actual_arrival_minus_prediction_done"]["negative_n"], 1)

    def test_payload_mismatch_and_prediction_false_positive_are_not_dropped(self):
        analyzer = QualifiedCaptureAnalyzer()
        lifecycle(analyzer)
        analyzer.consume(6, qualified_prediction(data="0x" + "aa" * 64))
        analyzer.consume(7, actual_log(1, data="0x" + "bb" * 64))
        result, joins = analyzer.result(gzip_eof_validated=True, source_sha256="b" * 64, source_size_bytes=20)
        self.assertEqual(result["qualified_block_conditional"]["actual_log_denominator"], 1)
        self.assertEqual(result["qualified_block_conditional"]["exact_payload_matches"], 0)
        self.assertEqual(result["qualified_block_conditional"]["pool_type_metrics"]["V2"]["conditional_exact_hitrate"], 0.0)
        self.assertTrue(any(row["status"] == "PAYLOAD_MISMATCH" for row in joins))

    def test_actual_logs_from_unqualified_blocks_are_coverage_only_not_conditional_denominator(self):
        analyzer = QualifiedCaptureAnalyzer()
        lifecycle(analyzer)
        analyzer.consume(6, qualified_prediction())
        analyzer.consume(7, {
            "kind": "simulation_result",
            "status": "BLOCKED_RETRYABLE_REAP",
            "result": {
                "schema": "feed_sequential_shadow.output.v1",
                "status": "BLOCKED_RETRYABLE_REAP",
                "block_number": 89,
                "qualification": {"qualified": False, "reasons": ["retryable queue head may mutate"]},
            },
        })
        analyzer.consume(7, causal_candidate(89, 100))
        analyzer.consume(8, actual_log(1))
        other = actual_log(2)
        import json
        raw = json.loads(other["collector"]["raw"])
        raw["params"]["result"]["blockNumber"] = "0x59"
        other["collector"]["raw"] = json.dumps(raw)
        analyzer.consume(9, other)
        result, _ = analyzer.result(gzip_eof_validated=True, source_sha256="e" * 64, source_size_bytes=50)
        self.assertEqual(result["qualified_block_conditional"]["actual_log_denominator"], 1)
        self.assertEqual(result["capture_coverage"]["actual_log_denominator"], 2)
        self.assertEqual(result["capture_coverage"]["qualified_block_actual_logs"], 1)
        self.assertEqual(result["capture_coverage"]["unqualified_or_uncovered_actual_logs"], 1)
        self.assertEqual(result["capture_coverage"]["actual_logs_by_block_result_class"]["queue_or_retryable_skip"], 1)

    def test_plain_injected_boolean_never_counts_and_empty_qualified_n_is_null(self):
        analyzer = QualifiedCaptureAnalyzer()
        lifecycle(analyzer)
        analyzer.consume(5, actual_log(1))
        analyzer.consume(6, {"kind": "simulation_result", "qualified": True, "prediction_done_mono_ns": 1})
        result, _ = analyzer.result(gzip_eof_validated=True, source_sha256="c" * 64, source_size_bytes=30)
        self.assertEqual(result["qualified_prediction_blocks"], 0)
        self.assertEqual(result["capture_coverage"]["actual_log_denominator"], 1)
        self.assertEqual(result["rejected_prediction_records"]["missing_rust_block_output_schema"], 1)
        self.assertIsNone(result["qualified_block_conditional"]["conditional_exact_hitrate"])
        self.assertEqual(result["net_ms_actual_arrival_minus_prediction_done"]["status"], "UNKNOWN")

    def test_partial_or_short_capture_cannot_publish_qualified_metrics(self):
        analyzer = QualifiedCaptureAnalyzer()
        lifecycle(analyzer, end=1_000_000_000_100)
        analyzer.consume(6, qualified_prediction())
        analyzer.consume(7, actual_log(1))
        result, _ = analyzer.result(gzip_eof_validated=False, source_sha256="d" * 64, source_size_bytes=40)
        self.assertEqual(result["status"], "INELIGIBLE_CAPTURE")
        self.assertEqual(result["qualified_prediction_blocks"], 0)
        self.assertIsNone(result["qualified_block_conditional"]["conditional_exact_hitrate"])

    def test_complete_whitelist_filters_v2v3_and_v4_predictions_without_dropping_actuals(self):
        analyzer = QualifiedCaptureAnalyzer()
        v4_outside = "0x" + "55" * 32
        lifecycle(analyzer, whitelist=([POOL], [V4_ID]))
        prediction = qualified_prediction()
        prediction["result"]["tx_results"][0]["logs"].extend([
            {"address": "0x" + "66" * 20, "topics": [TOPIC_V2], "data": "0x" + "01" * 64},
            {"address": V4_MANAGER, "topics": [TOPIC_V4, V4_ID], "data": "0x" + "02" * 64},
            {"address": V4_MANAGER, "topics": [TOPIC_V4, v4_outside], "data": "0x" + "03" * 64},
        ])
        analyzer.consume(6, prediction)
        analyzer.consume(7, actual_log(1))
        v4_log = {
            "address": V4_MANAGER,
            "blockHash": BLOCK,
            "blockNumber": "0x58",
            "transactionHash": TX,
            "transactionIndex": "0x0",
            "logIndex": "0x2",
            "topics": [TOPIC_V4, V4_ID],
            "data": "0x" + "02" * 64,
            "removed": False,
        }
        import json
        analyzer.consume(8, observed({"kind": "logs", "mono_ns": 110, "raw": json.dumps({"params": {"result": v4_log}})}))
        result, _ = analyzer.result(gzip_eof_validated=True, source_sha256="f" * 64, source_size_bytes=60)
        metrics = result["qualified_block_conditional"]
        self.assertTrue(result["prediction_pool_scope"]["complete"])
        self.assertEqual(result["prediction_pool_scope"]["v2v3_address_count"], 1)
        self.assertEqual(result["prediction_pool_scope"]["v4_pool_id_count"], 1)
        self.assertEqual(metrics["actual_log_denominator"], 2)
        self.assertEqual(metrics["prediction_log_denominator"], 2)
        self.assertEqual(metrics["exact_payload_matches"], 2)
        self.assertEqual(metrics["conditional_exact_hitrate"], 1.0)
        self.assertEqual(metrics["prediction_precision"], 1.0)
        self.assertEqual(metrics["pool_type_metrics"]["V2"]["false_positive_predictions"], 0)
        self.assertEqual(metrics["pool_type_metrics"]["V4"]["false_positive_predictions"], 0)

    def test_positive_net_and_positive_ratio_calculation(self):
        analyzer = QualifiedCaptureAnalyzer()
        lifecycle(analyzer)
        # feed at 100ms, done at 120ms, actual at 150ms -> net = +30ms
        pred = qualified_prediction(done=120_000_000)
        pred["feed_received_mono_ns"] = 100_000_000
        analyzer.consume(6, pred)
        analyzer.consume(7, actual_log(1, mono=150_000_000))
        result, joins = analyzer.result(gzip_eof_validated=True, source_sha256="a" * 64, source_size_bytes=10)
        self.assertEqual(result["status"], "COMPLETE")
        net_stats = result["net_ms_actual_arrival_minus_prediction_done"]
        self.assertEqual(net_stats["positive_n"], 1)
        self.assertEqual(net_stats["negative_n"], 0)
        self.assertEqual(net_stats["positive_ratio"], 1.0)
        self.assertEqual(joins[0]["net_ms"], 30.0)

    def test_done_net_stays_primary_and_later_transport_or_consume_can_be_negative(self):
        analyzer = QualifiedCaptureAnalyzer()
        lifecycle(analyzer)
        pred = qualified_prediction(done=100_000_000)
        pred["result"]["prediction_transport_ready_mono_ns"] = 260_000_000
        pred["result"]["prediction_result_received_mono_ns"] = 280_000_000
        analyzer.consume(7, pred)
        analyzer.consume(8, actual_log(1, mono=250_000_000))
        result, joins = analyzer.result(gzip_eof_validated=True, source_sha256="a" * 64, source_size_bytes=10)

        # done is still the primary NET: 250ms - 100ms = +150ms.
        self.assertEqual(joins[0]["net_ms"], 150.0)
        self.assertEqual(result["net_ms_actual_arrival_minus_prediction_done"]["positive_ratio"], 1.0)
        # Later transport/consumer timestamps produce conservative negative NETs.
        self.assertEqual(joins[0]["prediction_transport_ready_mono_ns"], 260_000_000)
        self.assertEqual(joins[0]["prediction_result_received_mono_ns"], 280_000_000)
        self.assertEqual(joins[0]["actual_log_arrival_mono_ns"], 250_000_000)
        self.assertEqual(joins[0]["net_transport_ready_ms"], -10.0)
        self.assertEqual(joins[0]["net_result_consumed_ms"], -30.0)
        self.assertEqual(result["net_ms_actual_arrival_minus_prediction_transport_ready"]["positive_ratio"], 0.0)
        self.assertEqual(result["net_ms_actual_arrival_minus_prediction_result_consumed"]["negative_n"], 1)
        slow = result["slow_cluster_analysis"]["qualified_slow_cluster_alternative_net"]
        self.assertEqual(slow["all_events_in_slow_clusters"]["net_transport_ready"]["negative_n"], 1)
        self.assertEqual(slow["ge_100ms_events_only"]["net_result_consumed"]["p50_ms"], -30.0)

    def test_slow_cluster_dual_scoping(self):
        analyzer = QualifiedCaptureAnalyzer()
        lifecycle(analyzer)
        # Block 88: feed arrival at 100_000_000 ns, prediction done at 110_000_000 ns
        pred = qualified_prediction(done=110_000_000)
        pred["feed_received_mono_ns"] = 100_000_000
        pred["result"]["tx_results"][0]["logs"] = [
            {"address": POOL, "topics": [TOPIC_V2], "data": "0x" + "01" * 64},
            {"address": POOL, "topics": [TOPIC_V2], "data": "0x" + "02" * 64},
        ]
        analyzer.consume(6, pred)
        # Log 1: mono = 160_000_000 ns (lead = 60ms < 100ms, net = +50ms)
        analyzer.consume(7, actual_log(1, data="0x" + "01" * 64, mono=160_000_000))
        # Log 2: mono = 250_000_000 ns (lead = 150ms >= 100ms, net = +140ms)
        analyzer.consume(8, actual_log(2, data="0x" + "02" * 64, mono=250_000_000))
        result, joins = analyzer.result(gzip_eof_validated=True, source_sha256="b" * 64, source_size_bytes=10)
        self.assertEqual(result["status"], "COMPLETE")
        sc = result["slow_cluster_analysis"]
        self.assertEqual(sc["slow_cluster_block_count"], 1)
        # Scope A: all events in slow cluster (2 events)
        self.assertEqual(sc["all_events_in_slow_clusters"]["n"], 2)
        self.assertEqual(sc["all_events_in_slow_clusters"]["positive_n"], 2)
        self.assertEqual(sc["all_events_in_slow_clusters"]["positive_ratio"], 1.0)
        # Scope B: >= 100ms events only (1 event)
        self.assertEqual(sc["ge_100ms_events_only"]["n"], 1)
        self.assertEqual(sc["ge_100ms_events_only"]["p50_ms"], 140.0)
        self.assertEqual(sc["ge_100ms_events_only"]["positive_ratio"], 1.0)

    def test_hot_path_rpc_calls_nonzero_rejected(self):
        analyzer = QualifiedCaptureAnalyzer()
        lifecycle(analyzer)
        pred = qualified_prediction()
        pred["hot_path_rpc_calls"] = 1
        analyzer.consume(6, pred)
        analyzer.consume(7, actual_log(1))
        result, _ = analyzer.result(gzip_eof_validated=True, source_sha256="c" * 64, source_size_bytes=10)
        self.assertEqual(result["qualified_prediction_blocks"], 0)
        self.assertEqual(result["rejected_prediction_records"]["hot_path_rpc_calls_nonzero"], 1)

    def test_cold_or_background_worker_record_rejected(self):
        analyzer = QualifiedCaptureAnalyzer()
        lifecycle(analyzer)
        pred = qualified_prediction()
        pred["mode"] = "BACKGROUND"
        pred["execution_mode"] = "BACKGROUND"
        analyzer.consume(6, pred)
        analyzer.consume(7, actual_log(1))
        result, _ = analyzer.result(gzip_eof_validated=True, source_sha256="d" * 64, source_size_bytes=10)
        self.assertEqual(result["qualified_prediction_blocks"], 0)
        self.assertEqual(result["rejected_prediction_records"]["cold_or_background_worker_record"], 1)

    def test_unknown_conflicting_mode_and_rpc_bool_or_missing_are_rejected(self):
        cases = [
            (lambda p: p.update(execution_mode="MYSTERY"), "unknown_execution_mode"),
            (lambda p: p.update(mode="COLD"), "mode_and_execution_mode_conflict"),
            (lambda p: p.update(hot_path_rpc_calls=True), "hot_path_rpc_calls_invalid_bool"),
            (lambda p: p.pop("hot_path_rpc_calls"), "missing_hot_path_rpc_calls"),
        ]
        for mutate, reason in cases:
            with self.subTest(reason=reason):
                analyzer = QualifiedCaptureAnalyzer()
                lifecycle(analyzer)
                pred = qualified_prediction()
                mutate(pred)
                analyzer.consume(7, pred)
                result, _ = analyzer.result(gzip_eof_validated=True, source_sha256="d" * 64, source_size_bytes=10)
                self.assertEqual(result["qualified_prediction_blocks"], 0)
                self.assertEqual(result["rejected_prediction_records"][reason], 1)

    def test_slow_cluster_covers_unqualified_ready_window_blocks(self):
        analyzer = QualifiedCaptureAnalyzer()
        lifecycle(analyzer)
        analyzer.consume(7, causal_candidate(89, 100_000_000))
        analyzer.consume(8, {"kind": "simulation_result", "status": "HOT_MISS", "result": {
            "schema": "feed_sequential_shadow.output.v1", "status": "HOT_MISS_STATE_ABSENT",
            "block_number": 89, "qualification": {"qualified": False, "reasons": ["missing_state"]},
        }})
        other = actual_log(1, mono=250_000_000)
        import json
        raw = json.loads(other["collector"]["raw"])
        raw["params"]["result"]["blockNumber"] = "0x59"
        other["collector"]["raw"] = json.dumps(raw)
        analyzer.consume(9, other)
        result, _ = analyzer.result(gzip_eof_validated=True, source_sha256="e" * 64, source_size_bytes=10)
        sc = result["slow_cluster_analysis"]
        self.assertEqual(sc["slow_cluster_block_count"], 1)
        self.assertEqual(sc["missed_slow_cluster_block_count"], 1)
        self.assertEqual(sc["slow_cluster_coverage"]["slow_cluster_actual_logs_total"], 1)
        self.assertEqual(sc["slow_cluster_coverage"]["slow_cluster_exact_matches"], 0)

    def test_dual_coverage_denominators_and_missing_state_loss(self):
        analyzer = QualifiedCaptureAnalyzer()
        # Ready at 100 ns, end at 1_800_000_000_100 ns
        lifecycle(analyzer, ready=100)
        # Qualified block 88
        analyzer.consume(6, qualified_prediction())
        # Unqualified block 89 due to missing hot state
        analyzer.consume(7, {
            "kind": "simulation_result",
            "status": "HOT_MISS",
            "result": {
                "schema": "feed_sequential_shadow.output.v1",
                "status": "HOT_MISS_STATE_ABSENT",
                "block_number": 89,
                "qualification": {"qualified": False, "reasons": ["hot_miss: missing_account state_not_ready"]},
            },
        })
        analyzer.consume(7, causal_candidate(89, 100))
        # Log before ready gate (mono = 50 < 100)
        analyzer.consume(8, actual_log(1, mono=50))
        # Log in qualified block (mono = 110)
        analyzer.consume(9, actual_log(2, mono=110))
        # Log in block 89 (missing state block, mono = 120)
        other = actual_log(3, mono=120)
        import json
        raw = json.loads(other["collector"]["raw"])
        raw["params"]["result"]["blockNumber"] = "0x59"
        other["collector"]["raw"] = json.dumps(raw)
        analyzer.consume(10, other)

        result, _ = analyzer.result(gzip_eof_validated=True, source_sha256="e" * 64, source_size_bytes=10)
        cov = result["capture_coverage"]
        # Full capture includes log before ready (3 logs total)
        self.assertEqual(cov["full_capture_actual_log_denominator"], 3)
        # Ready window excludes log before ready (2 logs total)
        self.assertEqual(cov["ready_window_actual_log_denominator"], 2)
        # Missing state block categorized in coverage loss
        self.assertEqual(cov["actual_logs_by_block_result_class"]["missing_state"], 1)

    def test_empty_false_positive_when_exact_match(self):
        analyzer = QualifiedCaptureAnalyzer()
        lifecycle(analyzer, whitelist=([POOL], []))
        analyzer.consume(6, qualified_prediction())
        analyzer.consume(7, actual_log(1))
        result, _ = analyzer.result(gzip_eof_validated=True, source_sha256="f" * 64, source_size_bytes=10)
        pool_metrics = result["qualified_block_conditional"]["pool_type_metrics"]["V2"]
        self.assertEqual(pool_metrics["exact_payload_matches"], 1)
        self.assertEqual(pool_metrics["false_positive_predictions"], 0)
        self.assertEqual(pool_metrics["unpredicted_actuals"], 0)
        self.assertEqual(pool_metrics["prediction_precision"], 1.0)
        self.assertEqual(pool_metrics["conditional_exact_hitrate"], 1.0)

    def test_degenerate_and_unknown_handling(self):
        analyzer = QualifiedCaptureAnalyzer()
        lifecycle(analyzer)
        result, _ = analyzer.result(gzip_eof_validated=True, source_sha256="g" * 64, source_size_bytes=10)
        # No qualified blocks -> UNKNOWN
        self.assertEqual(result["net_ms_actual_arrival_minus_prediction_done"]["status"], "UNKNOWN")
        self.assertIsNone(result["net_ms_actual_arrival_minus_prediction_done"]["positive_ratio"])
        self.assertEqual(result["slow_cluster_analysis"]["status"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
