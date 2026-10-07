#!/usr/bin/env python3
"""
tests/test_feed_stage0_t002_analysis.py -- Offline Unit & Regression Tests for T002 Analyzer.

Coverage:
1. Truncated boundary (malformed envelopes, partial lengths)
2. Repeated feed messages (earliest original arrival preserved, duplicate coverage)
3. Negative lead times (logs before feed, negative values preserved without outlier clipping)
4. Unknown / Unsupported transaction types (not dropped, counted in inventory)
5. Dual-axis classification & Router vs V4 overlap
6. Internal Arbitrum transactions (0x64..0x7f) isolation during block comparison
7. Realistic fixture integration (verifying real pilot data without signing)
"""

import gzip
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.feed_stage0_decoder import keccak256
from tools.feed_stage0_t002_analysis import (
    FeedStage0T002Analyzer,
    calc_interpolated_stats,
    load_formal_inputs,
    CONFIGURED_CANONICAL_ROUTERS,
    V4_POOL_MANAGER_ADDRESS,
    TOPIC_V2_SWAP,
    TOPIC_V4_SWAP,
)

FIXTURES_FORMAL_INPUTS = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T002-capture/formal-inputs.jsonl")
FIXTURES_PILOT_FEED = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T002-capture/volume-pilot-feed.jsonl.gz")


class TestFeedStage0T002Analysis(unittest.TestCase):
    def setUp(self):
        # Create dedicated temporary directory outside workspace in TMPDIR
        self.tmpdir = tempfile.mkdtemp(prefix="t002-analysis-test-")
        self.outdir = Path(self.tmpdir) / "output"
        self.outdir.mkdir(parents=True, exist_ok=True)

        # Create minimal formal inputs file
        self.formal_inputs = Path(self.tmpdir) / "formal-inputs.jsonl"
        with open(self.formal_inputs, "w", encoding="utf-8") as f:
            f.write(json.dumps({"kind": "preflight"}) + "\n")
            f.write(json.dumps({
                "kind": "formal_input",
                "name": "pool_whitelist.json",
                "value": [
                    "0x1111111111111111111111111111111111111111",
                    "0x4444444444444444444444444444444444444444444444444444444444444444",
                    "0x5555555555555555555555555555555555555555555555555555555555555555",
                ],
            }) + "\n")
            f.write(json.dumps({
                "kind": "formal_input",
                "name": "watchlist.json",
                "value": {
                    "pools": {
                        "0x1111111111111111111111111111111111111111": {
                            "is_v3": False,
                            "is_v4": False,
                            "venue": "uniswap_v2",
                        },
                        "0x4444444444444444444444444444444444444444444444444444444444444444": {
                            "is_v3": False,
                            "is_v4": True,
                            "hooks": "0x0000000000000000000000000000000000000000",
                            "venue": "uniswap_v4",
                        },
                        "0x5555555555555555555555555555555555555555555555555555555555555555": {
                            "is_v3": False,
                            "is_v4": True,
                            "hooks": "0xd405e0dff2d0cc7eaa48b3aec2e3f2456c072000",
                            "venue": "uniswap_v4",
                        },
                    }
                },
            }) + "\n")

    def tearDown(self):
        # Preserve test evidence; deletion is forbidden.
        pass

    def test_truncated_boundary_rejection(self):
        """Test malformed JSON and truncated feed frames without crash."""
        capture_file = Path(self.tmpdir) / "truncated.jsonl"
        with open(capture_file, "w", encoding="utf-8") as f:
            f.write("NOT_A_JSON_STRING\n")
            f.write(json.dumps({"kind": "feed", "mono_ns": 100}) + "\n")  # Missing raw
            f.write(json.dumps({"kind": "feed", "mono_ns": 101, "raw": "BAD_JSON_RAW"}) + "\n")

        analyzer = FeedStage0T002Analyzer(self.formal_inputs, capture_file, self.outdir)
        res = analyzer.run_pipeline()
        self.assertEqual(res["feed_inventory"]["frames_count"], 2)
        self.assertEqual(len(analyzer.frame_decode_errors), 3)

    def test_repeated_feed_earliest_arrival(self):
        """Test earliest original arrival when identical tx is repeated."""
        import base64
        # Construct fake raw tx
        tx_raw = bytes([0xC0])  # Minimal legacy-style prefix for test
        tx_hash = "0x" + keccak256(tx_raw).hex()

        # Build feed msg
        inner_l2 = bytes([4]) + tx_raw  # kind 4 (signed)
        l2_b64 = base64.b64encode(inner_l2).decode("ascii")
        feed_doc = {
            "version": 1,
            "messages": [{
                "sequenceNumber": 10,
                "message": {"message": {"header": {"kind": 3}, "l2Msg": l2_b64}},
            }]
        }

        capture_file = Path(self.tmpdir) / "repeated.jsonl"
        with open(capture_file, "w", encoding="utf-8") as f:
            f.write(json.dumps({"kind": "start", "mono_ns": 1000}) + "\n")
            f.write(json.dumps({"kind": "channels_ready", "mono_ns": 2000}) + "\n")
            # Frame 1 at mono 5000
            f.write(json.dumps({"kind": "feed", "mono_ns": 5000, "wall_ns": 5000, "raw": feed_doc}) + "\n")
            # Frame 2 (repeat) at mono 6000
            f.write(json.dumps({"kind": "feed", "mono_ns": 6000, "wall_ns": 6000, "raw": feed_doc}) + "\n")
            # Log arrives at mono 5500
            f.write(json.dumps({
                "kind": "logs",
                "mono_ns": 5500,
                "wall_ns": 5500,
                "raw": {
                    "address": "0x1111111111111111111111111111111111111111",
                    "transactionHash": tx_hash,
                    "logIndex": "0x1",
                    "topics": [TOPIC_V2_SWAP],
                }
            }) + "\n")
            f.write(json.dumps({"kind": "end", "elapsed_s": 10.0, "mono_ns": 10000}) + "\n")

        analyzer = FeedStage0T002Analyzer(self.formal_inputs, capture_file, self.outdir)
        res = analyzer.run_pipeline()

        # Should match earliest mono 5000: lead = (5500 - 5000) / 1e6 = 0.5 ms
        entry = analyzer.feed_tx_index[tx_hash]
        self.assertEqual(entry.earliest_mono_ns, 5000)
        self.assertEqual(entry.repeat_count, 2)
        self.assertEqual(res["feed_inventory"]["repeat_tx_count"], 1)

        # Check lead time
        leads = res["lead_time_distributions"]["by_event"]["v2"]
        self.assertEqual(leads["n"], 1)
        self.assertAlmostEqual(leads["min"], 0.0005, places=6)

    def test_negative_lead_time_preserved(self):
        """Test negative lead times (logs arrived before feed) are preserved without clipping."""
        import base64
        tx_raw = bytes([0xC0])
        tx_hash = "0x" + keccak256(tx_raw).hex()
        l2_b64 = base64.b64encode(bytes([4]) + tx_raw).decode("ascii")
        feed_doc = {
            "version": 1,
            "messages": [{
                "sequenceNumber": 20,
                "message": {"message": {"header": {"kind": 3}, "l2Msg": l2_b64}},
            }]
        }

        capture_file = Path(self.tmpdir) / "negative_lead.jsonl"
        with open(capture_file, "w", encoding="utf-8") as f:
            f.write(json.dumps({"kind": "start", "mono_ns": 1000}) + "\n")
            f.write(json.dumps({"kind": "channels_ready", "mono_ns": 500000}) + "\n")
            # Log arrived early at mono 1000000 (1ms)
            f.write(json.dumps({
                "kind": "logs",
                "mono_ns": 1000000,
                "wall_ns": 1000000,
                "raw": {
                    "address": "0x1111111111111111111111111111111111111111",
                    "transactionHash": tx_hash,
                    "logIndex": "0x0",
                    "topics": [TOPIC_V2_SWAP],
                }
            }) + "\n")
            # Feed arrived late at mono 5000000 (5ms)
            f.write(json.dumps({"kind": "feed", "mono_ns": 5000000, "wall_ns": 5000000, "raw": feed_doc}) + "\n")
            f.write(json.dumps({"kind": "end", "elapsed_s": 10.0, "mono_ns": 10000000}) + "\n")

        analyzer = FeedStage0T002Analyzer(self.formal_inputs, capture_file, self.outdir)
        res = analyzer.run_pipeline()

        # lead = (1_000_000 - 5_000_000) / 1e6 = -4.0 ms
        leads = res["lead_time_distributions"]["by_event"]["v2"]
        self.assertEqual(leads["n"], 1)
        self.assertEqual(leads["negative_n"], 1)
        self.assertAlmostEqual(leads["min"], -4.0, places=4)

    def test_unknown_tx_types_inventory(self):
        """Test unsupported transaction types are retained in inventory rather than dropped."""
        import base64
        # BlobTx 0x03 and arbitrary unknown 0x08 wrapped inside batch (kind 3)
        seg1 = bytes([4, 0x03, 0x01])
        seg2 = bytes([4, 0x08, 0x02])
        batch_body = len(seg1).to_bytes(8, "big") + seg1 + len(seg2).to_bytes(8, "big") + seg2
        l2_batch = bytes([3]) + batch_body
        l2_b64 = base64.b64encode(l2_batch).decode("ascii")

        # Create feed with 2 unknown txs
        feed_doc = {
            "version": 1,
            "messages": [{
                "sequenceNumber": 30,
                "message": {"message": {"header": {"kind": 3}, "l2Msg": l2_b64}},
            }]
        }
        capture_file = Path(self.tmpdir) / "unknown_tx.jsonl"
        with open(capture_file, "w", encoding="utf-8") as f:
            f.write(json.dumps({"kind": "channels_ready", "mono_ns": 0}) + "\n")
            f.write(json.dumps({"kind": "feed", "mono_ns": 1000, "raw": feed_doc}) + "\n")

        analyzer = FeedStage0T002Analyzer(self.formal_inputs, capture_file, self.outdir)
        analyzer.run_pipeline()
        self.assertEqual(len(analyzer.unsupported_items), 2)
        reasons = [u["reason"] for u in analyzer.unsupported_items]
        self.assertIn("unsupported_tx_type_0x03_blobtx", reasons)
        self.assertIn("unknown_tx_prefix_0x08", reasons)

    def test_toproute_vs_v4_overlap(self):
        """Test dual-axis classification: router to-target touching V4 pool."""
        from tools.test_feed_stage0_decoder import REAL_TYPE2_TX
        import base64

        tx_hash = "0x" + keccak256(REAL_TYPE2_TX).hex()
        l2_b64 = base64.b64encode(bytes([4]) + REAL_TYPE2_TX).decode("ascii")
        feed_doc = {
            "version": 1,
            "messages": [{
                "sequenceNumber": 40,
                "message": {"message": {"header": {"kind": 3}, "l2Msg": l2_b64}},
            }]
        }

        v4_pool_id = "0x5555555555555555555555555555555555555555555555555555555555555555"
        capture_file = Path(self.tmpdir) / "v4_overlap.jsonl"
        with open(capture_file, "w", encoding="utf-8") as f:
            f.write(json.dumps({"kind": "channels_ready", "mono_ns": 0}) + "\n")
            f.write(json.dumps({"kind": "feed", "mono_ns": 1000, "raw": feed_doc}) + "\n")
            f.write(json.dumps({
                "kind": "logs",
                "mono_ns": 2000,
                "wall_ns": 2000,
                "raw": {
                    "address": V4_POOL_MANAGER_ADDRESS,
                    "transactionHash": tx_hash,
                    "logIndex": "0x0",
                    "topics": [TOPIC_V4_SWAP, v4_pool_id],
                }
            }) + "\n")
            f.write(json.dumps({"kind": "end", "status": "COMPLETED", "mono_ns": 3000}) + "\n")

        analyzer = FeedStage0T002Analyzer(self.formal_inputs, capture_file, self.outdir)
        res = analyzer.run_pipeline()

        v4_exp = res["classification_summary"]["v4_exposure"]
        self.assertEqual(v4_exp["total_v4_txs"], 1)
        self.assertEqual(v4_exp["hooked_v4_txs"], 1)
        self.assertEqual(v4_exp["nohook_v4_txs"], 0)
        self.assertEqual(v4_exp["nonzero_hook_metadata_txs"], 1)

    def test_internal_transaction_subtraction(self):
        """Test explicit subtraction of Arbitrum internal transactions (0x64..0x7f)."""
        tx1 = "0x" + "aa" * 32
        tx_internal = "0x" + "bb" * 32

        analyzer = FeedStage0T002Analyzer(self.formal_inputs, self.formal_inputs, self.outdir)
        # Feed sequence 5 maps to block 50 by observed hash and exact ordering.
        analyzer.feed_valid_sequences.add(5)
        analyzer.feed_sequence_numbers.add(5)
        analyzer.feed_sequence_hashes.append((5, tx1))

        # Mock RPC block with 1 user tx and 1 internal tx (0x64)
        analyzer.rpc_blocks[50] = [
            {"hash": tx_internal, "type": "0x64"},
            {"hash": tx1, "type": "0x2"},
        ]
        analyzer.rpc_block_meta[50] = {"hash": "0xblock"}
        analyzer.head_hashes[50] = "0xblock"

        comp = analyzer.run_sampled_block_comparison()
        self.assertEqual(comp["n_sampled_blocks"], 1)
        self.assertEqual(comp["signed_user_exact_matches"], 1)
        self.assertEqual(comp["exact_matches"], 0)  # Differs on full-block exact because internal tx exists!
        self.assertEqual(comp["records"][0]["rpc_internal_tx_count"], 1)

    def test_known_system_payloads_have_no_signed_hashes_and_reject_truncation(self):
        import base64
        from tools.feed_stage0_t002_analysis import classify_known_system_message
        rid = "0x" + "12" * 32
        deposit = {"header": {"kind": 12, "requestId": rid}, "l2Msg": base64.b64encode(b"\0" * 52).decode()}
        self.assertEqual(classify_known_system_message(deposit), "EthDeposit")
        deposit["l2Msg"] = base64.b64encode(b"\0" * 51).decode()
        with self.assertRaises(ValueError): classify_known_system_message(deposit)
        retry = {"header": {"kind": 9, "requestId": rid}, "l2Msg": base64.b64encode(b"\0" * 288).decode()}
        self.assertEqual(classify_known_system_message(retry), "SubmitRetryable")
        retry["l2Msg"] = base64.b64encode(b"\0" * 289).decode()
        with self.assertRaises(ValueError): classify_known_system_message(retry)
        posting = {"header": {"kind": 13}, "l2Msg": base64.b64encode(b"\0" * 156).decode(), "batchGasCost": 42000}
        self.assertEqual(classify_known_system_message(posting), "BatchPostingReport")
        del posting["batchGasCost"]
        with self.assertRaises(ValueError): classify_known_system_message(posting)
        self.assertIsNone(classify_known_system_message({"header": {"kind": 99}}))

    def test_200_signed_user_blocks_pass_with_separate_internal_txs(self):
        analyzer = FeedStage0T002Analyzer(self.formal_inputs, self.formal_inputs, self.outdir)
        for n in range(200):
            h = "0x" + format(n + 1000, "064x")
            bh = "0x" + format(n + 10000, "064x")
            analyzer.feed_valid_sequences.add(n)
            analyzer.feed_sequence_hashes.append((n, h))
            analyzer.rpc_blocks[n] = [{"hash": "0x" + format(n + 20000, "064x"), "type": "0x6a"}, {"hash": h, "type": "0x2"}]
            analyzer.rpc_block_meta[n] = {"hash": bh}
            analyzer.head_hashes[n] = bh
        r = analyzer.run_sampled_block_comparison()
        self.assertEqual(r["gate_status"], "PASS")
        self.assertEqual(r["signed_user_exact_matches"], 200)
        self.assertEqual(r["exact_matches"], 0)
        # An explicit missing empty message must fail even alongside calibrated samples.
        analyzer.rpc_blocks[300] = []
        analyzer.rpc_block_meta[300] = {"hash": "0x" + "ab" * 32}
        analyzer.head_hashes[300] = "0x" + "ab" * 32
        r = analyzer.run_sampled_block_comparison()
        self.assertEqual(r["signed_user_exact_matches"], 200)
        self.assertEqual(r["gate_status"], "FAIL")

    def test_200_empty_rpc_blocks_without_explicit_feed_messages_degenerate(self):
        analyzer = FeedStage0T002Analyzer(self.formal_inputs, self.formal_inputs, self.outdir)
        for n in range(200):
            analyzer.rpc_blocks[n] = []
            analyzer.rpc_block_meta[n] = {"hash": f"0x{n:064x}"}
            analyzer.head_hashes[n] = f"0x{n:064x}"
        comp = analyzer.run_sampled_block_comparison()
        self.assertNotEqual(comp["gate_status"], "PASS")

    def test_rpc_missing_type_or_unknown_type_rejected_from_gate(self):
        analyzer = FeedStage0T002Analyzer(self.formal_inputs, self.formal_inputs, self.outdir)
        analyzer.rpc_blocks[1] = [{"hash": "0x" + "11" * 32}]
        analyzer.rpc_block_meta[1] = {"hash": "0xblock"}
        analyzer.head_hashes[1] = "0xblock"
        self.assertGreater(analyzer.run_sampled_block_comparison()["incomplete_rpc_metadata"], 0)
        analyzer.rpc_blocks[1] = [{"hash": "0x" + "11" * 32, "type": "0x5"}]
        comp = analyzer.run_sampled_block_comparison()
        self.assertGreater(comp["unsupported_rpc_types"], 0)
        self.assertNotEqual(comp["gate_status"], "PASS")

    def test_removed_log_reorg_and_ready_window(self):
        analyzer = FeedStage0T002Analyzer(self.formal_inputs, self.formal_inputs, self.outdir)
        analyzer.channels_ready_record = {"mono_ns": 100}
        analyzer.end_record = {"mono_ns": 300}
        base = {"address": "0x1111111111111111111111111111111111111111", "transactionHash": "0x" + "ab" * 32,
                "blockNumber": "0x1", "blockHash": "0xblock", "logIndex": "0x0", "topics": [TOPIC_V2_SWAP]}
        analyzer._handle_logs_record({"raw": dict(base)}, 50, 50)
        analyzer._handle_logs_record({"raw": dict(base)}, 150, 150)
        self.assertEqual(len(analyzer.log_event_records), 1)
        analyzer._handle_logs_record({"raw": dict(base, removed=True)}, 200, 200)
        self.assertEqual(len(analyzer.log_event_records), 0)

    def test_unique_tx_is_counted_once_globally_and_in_each_venue(self):
        analyzer = FeedStage0T002Analyzer(self.formal_inputs, self.formal_inputs, self.outdir)
        analyzer.channels_ready_record = {"mono_ns": 0}; analyzer.end_record = {"mono_ns": 1000}
        for venue in ("V2", "V4"):
            analyzer._handle_logs_record({"raw": {"address": V4_POOL_MANAGER_ADDRESS if venue == "V4" else "0x1111111111111111111111111111111111111111",
                "transactionHash": "0x" + "cd" * 32, "blockHash": "0x1", "logIndex": "0x" + ("0" if venue == "V2" else "1"),
                "topics": [TOPIC_V4_SWAP, "0x" + "55" * 32] if venue == "V4" else [TOPIC_V2_SWAP]}}, 200, 200)
        data = analyzer.compute_lead_time_distributions()
        self.assertEqual(data["whitelist_unique_tx_count"], 1)
        self.assertEqual(data["by_unique_tx"]["all"]["total_denominator"], 1)
        self.assertEqual(data["by_unique_tx"]["v2"]["total_denominator"], 1)
        self.assertEqual(data["by_unique_tx"]["v4"]["total_denominator"], 1)

    def test_partial_observations_remain_descriptive_without_synthetic_end(self):
        analyzer = FeedStage0T002Analyzer(self.formal_inputs, self.formal_inputs, self.outdir)
        analyzer.channels_ready_record = {"mono_ns": 100}
        self.assertIsNone(analyzer.end_record)
        analyzer._handle_logs_record({"raw": {"address": "0x1111111111111111111111111111111111111111",
            "transactionHash": "0x" + "ef" * 32, "blockHash": "0x1", "logIndex": "0x0",
            "topics": [TOPIC_V2_SWAP]}}, 200, 200)
        self.assertEqual(analyzer.compute_lead_time_distributions()["whitelist_event_count"], 1)
        self.assertEqual(analyzer.classify_trigger_transactions()[1]["total_trigger_txs"], 1)
        self.assertIsNone(analyzer.end_record)

    def test_realistic_pilot_fixture_e2e(self):
        """End-to-end integration test over realistic volume-pilot fixture."""
        if not FIXTURES_PILOT_FEED.is_file() or not FIXTURES_FORMAL_INPUTS.is_file():
            self.skipTest("Pilot fixtures not found in sibling workspace")

        analyzer = FeedStage0T002Analyzer(
            formal_inputs_path=FIXTURES_FORMAL_INPUTS,
            capture_path=FIXTURES_PILOT_FEED,
            outdir=self.outdir,
        )
        res = analyzer.run_pipeline()

        # Verify pilot inventory matching parent specifications
        self.assertEqual(res["feed_inventory"]["total_tx_encountered"], 4857)
        self.assertEqual(res["feed_inventory"]["tx_type_breakdown"]["2"], 4421)
        self.assertEqual(res["feed_inventory"]["tx_type_breakdown"]["0"], 395)
        self.assertEqual(res["feed_inventory"]["tx_type_breakdown"]["1"], 27)
        self.assertEqual(res["feed_inventory"]["tx_type_breakdown"]["4"], 14)
        self.assertEqual(res["feed_inventory"]["internal_arbitrum_tx_count"], 0)

        # Artifacts exist and are non-empty
        self.assertTrue((self.outdir / "result.json").exists())
        self.assertTrue((self.outdir / "distributions_and_comparisons.jsonl").exists())
        self.assertTrue((self.outdir / "event_lead_times.jsonl").exists())
        self.assertTrue((self.outdir / "tx_lead_times.jsonl").exists())


if __name__ == "__main__":
    unittest.main()
