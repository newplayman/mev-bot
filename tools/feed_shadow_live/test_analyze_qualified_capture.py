import unittest

from tools.feed_shadow_live.analyze_qualified_capture import (
    QualifiedCaptureAnalyzer,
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


def qualified_prediction(*, data="0x" + "00" * 64, done=120):
    return {
        "kind": "simulation_result",
        "schema": "feed_shadow_live.automatic_prefetch.v1",
        "status": "QUALIFIED_BLOCK_PREDICTION",
        "qualified": True,
        "prediction_counted": True,
        "block_output_attempts": 1,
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


class QualifiedCaptureAnalyzerTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
