import base64
import gzip
import io
import json
import unittest

from tools.feed_stage0_decoder import keccak256
from tools.feed_shadow_live.analyze_capture import CaptureAnalyzer, CaptureError, _iter_stream


TX_RAW = b"\xc0"  # Hash-only extractor fixture; not a signed transaction claim.
TX_HASH = "0x" + keccak256(TX_RAW).hex()
TOPIC_V2 = "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"
TOPIC_V2_SYNC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"
TOPIC_V3 = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
TOPIC_ALGEBRA = "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83"
TOPIC_V4 = "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f"
MANAGER = "0x8366a39cc670b4001a1121b8f6a443a643e40951"


def observed(collector, receive=9_000_000_000):
    return {"kind": "observed", "received_mono_ns": receive, "collector": collector}


def feed_event(mono=1_000):
    payload = bytes([4]) + TX_RAW
    raw = {"messages": [{"sequenceNumber": 50, "message": {"message": {
        "header": {"kind": 3}, "l2Msg": base64.b64encode(payload).decode()
    }}}]}
    return observed({"kind": "feed", "mono_ns": mono, "seq": 50, "raw": json.dumps(raw)})


def log_event(pool_type, mono, tx_hash=TX_HASH, removed=False, log_index="0x1"):
    topic = {"V2": TOPIC_V2, "V2_SYNC": TOPIC_V2_SYNC, "V3": TOPIC_V3, "ALGEBRA": TOPIC_ALGEBRA, "V4": TOPIC_V4}[pool_type]
    address = MANAGER if pool_type == "V4" else "0x" + "11" * 20
    topics = [topic]
    if pool_type == "V4":
        topics.append("0x" + "22" * 32)
    log = {"address": address, "blockHash": "0x" + "33" * 32, "blockNumber": "0x10",
           "transactionHash": tx_hash, "logIndex": log_index, "topics": topics, "removed": removed}
    raw = {"params": {"result": log}}
    return observed({"kind": "logs", "mono_ns": mono, "raw": json.dumps(raw)})


class CaptureAnalyzerTests(unittest.TestCase):
    def test_exact_hash_match_classifies_pool_types_and_uses_collector_mono(self):
        analyzer = CaptureAnalyzer()
        analyzer.consume(1, observed({"kind": "start", "clock_implementation": "clock_gettime(CLOCK_MONOTONIC)",
                                      "feed_host": "feed.mainnet.chain.robinhood.com"}))
        analyzer.consume(2, observed({"kind": "channels_ready", "mono_ns": 900}))
        analyzer.consume(3, feed_event())
        for i, venue in enumerate(("V2", "V2_SYNC", "V3", "ALGEBRA", "V4"), 4):
            analyzer.consume(i, log_event(venue, 1_001_000, log_index=f"0x{i:x}"))
        # Rust queue receive timestamps deliberately differ and never enter the delta.
        result, events = analyzer.result(source_sha256="abc", source_size=1, mode="immutable-prefix", immutable=True)
        self.assertEqual(result["completeness"], "PARTIAL")
        self.assertEqual(result["trigger_log_denominator"], 5)
        self.assertEqual(result["feed_hash_matched_trigger_logs"], 5)
        self.assertEqual({x["pool_type"] for x in events}, {"V2", "V3", "ALGEBRA", "V4"})
        self.assertEqual({x["event_type"] for x in events}, {"SWAP", "SYNC"})
        self.assertEqual(result["pool_type_denominators"]["V2"]["trigger_log_denominator"], 2)
        self.assertTrue(all(x["feed_to_log_delta_ms"] == 1.0 for x in events))
        self.assertTrue(all(x["is_prediction_net"] is False for x in events))
        self.assertIsNone(result["qualified_hitrate"])
        self.assertIsNone(result["qualified_net_ms"])

    def test_missing_feed_hash_is_counted_as_gap_and_claims_do_not_qualify(self):
        analyzer = CaptureAnalyzer()
        analyzer.consume(1, observed({"kind": "start", "clock_implementation": "clock_gettime(CLOCK_MONOTONIC)"}))
        analyzer.consume(2, observed({"kind": "channels_ready", "mono_ns": 100}))
        other_hash = "0x" + "44" * 32
        analyzer.consume(3, log_event("V2", 200, tx_hash=other_hash))
        analyzer.consume(4, {"kind": "simulation_result", "qualified": True, "net_ms": 999})
        result, rows = analyzer.result(source_sha256="abc", source_size=2, mode="immutable-prefix", immutable=True)
        self.assertEqual(result["feed_hash_gap_unique_trigger_txs"], 1)
        self.assertEqual(result["untrusted_qualified_claims_ignored"], 1)
        self.assertEqual(result["qualified_prediction_count"], 0)
        self.assertIsNone(rows[0]["feed_to_log_delta_ms"])

    def test_removed_log_excluded_and_wrong_v4_emitter_unclassified(self):
        analyzer = CaptureAnalyzer()
        analyzer.consume(1, observed({"kind": "channels_ready", "mono_ns": 10}))
        removed = log_event("V2", 20)
        removed["collector"]["raw"] = json.dumps({"params": {"result": {
            "address": "0x" + "11" * 20, "blockHash": "0x" + "33" * 32, "blockNumber": "0x10",
            "transactionHash": TX_HASH, "logIndex": "0x1", "topics": [TOPIC_V2], "removed": True
        }}})
        analyzer.consume(2, removed)
        bad_v4 = log_event("V4", 30, log_index="0x2")
        bad_v4["collector"]["raw"] = bad_v4["collector"]["raw"].replace(MANAGER, "0x" + "55" * 20)
        analyzer.consume(3, bad_v4)
        result, rows = analyzer.result(source_sha256="abc", source_size=3, mode="immutable-prefix", immutable=True)
        self.assertEqual(result["removed_unique_logs_excluded"], 1)
        self.assertEqual(result["trigger_log_denominator"], 1)
        self.assertEqual(rows[0]["pool_type"], "UNCLASSIFIED_V4_IDENTITY")

    def test_truncated_gzip_stream_is_not_accepted_to_eof(self):
        truncated = gzip.compress(b'{"kind":"observed"}\n')[:-4]
        stream = gzip.GzipFile(fileobj=io.BytesIO(truncated), mode="rb")
        with self.assertRaises(CaptureError):
            list(_iter_stream(stream))

    def test_gzip_mode_needs_completed_end_and_summary_markers(self):
        analyzer = CaptureAnalyzer()
        analyzer.consume(1, observed({"kind": "channels_ready", "mono_ns": 10}))
        analyzer.consume(2, observed({"kind": "end", "status": "TERMINATED", "mono_ns": 20}))
        analyzer.consume(3, {"kind": "summary", "input_closed": True,
                             "result": {"early_pipe_close": False}})
        result, _ = analyzer.result(source_sha256="abc", source_size=3, mode="gzip-complete", immutable=False)
        self.assertEqual(result["completeness"], "PARTIAL")

    def test_only_clean_end_summary_and_successful_exit_can_be_complete(self):
        analyzer = CaptureAnalyzer()
        analyzer.consume(1, observed({"kind": "channels_ready", "mono_ns": 10}))
        analyzer.consume(2, observed({"kind": "end", "status": "COMPLETED", "mono_ns": 20}))
        analyzer.consume(3, {"kind": "summary", "input_closed": True,
                             "result": {"early_pipe_close": False}})
        analyzer.consume(4, {"kind": "collector_exit", "successful": True})
        result, _ = analyzer.result(source_sha256="abc", source_size=4, mode="gzip-complete", immutable=False)
        self.assertEqual(result["completeness"], "COMPLETE")


if __name__ == "__main__":
    unittest.main()
