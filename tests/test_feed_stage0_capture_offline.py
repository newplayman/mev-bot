#!/usr/bin/env python3
"""
tests/test_feed_stage0_capture_offline.py -- Zero-Network Offline Tests for T002 Capture.

Verifies:
1. Whitelist intersection, V2/V3 vs V4 separation, and topic triggers.
2. WebSocket frame parsing, partial buffering, and PMD decompression.
3. P4_WINDOW guard trip and fail-closed safety.
4. Shared rate limiter timing.
5. Dynamic volume projection calculations, DEGENERATE detection, and anti-falsification compliance.
"""

import gzip
import contextlib
import io
import json
import os
import struct
import tempfile
import time
import unittest
import zlib
from pathlib import Path

from tools.feed_stage0_capture import (
    MAX_V4_POOLIDS_PER_FILTER,
    TOPIC_V2_SWAP,
    TOPIC_V2_SYNC,
    TOPIC_V3_SWAP,
    TOPIC_V3_SWAP_ALGEBRA,
    TOPIC_V4_SWAP,
    V2V3_SWAP_SYNC_TOPICS,
    V4_POOL_MANAGER_ADDRESS,
    RawWSClient,
    SharedRateLimiter,
    check_p4_window,
    compute_sha256,
    derive_whitelist_intersection,
    load_input_keys,
)
from tools.feed_stage0_capture_local import compute_volume_projection


class TestFeedStage0CaptureOffline(unittest.TestCase):

    def test_topics_match_engine_triggers(self):
        """Verifies topics strictly include V2 Sync, V2 Swap, V3 Swap, and Algebra variant."""
        self.assertEqual(len(V2V3_SWAP_SYNC_TOPICS), 4)
        self.assertIn("0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1", V2V3_SWAP_SYNC_TOPICS)
        self.assertIn("0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822", V2V3_SWAP_SYNC_TOPICS)
        self.assertIn("0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67", V2V3_SWAP_SYNC_TOPICS)
        self.assertIn("0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83", V2V3_SWAP_SYNC_TOPICS)
        self.assertEqual(TOPIC_V4_SWAP, "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f")
        self.assertEqual(V4_POOL_MANAGER_ADDRESS, "0x8366a39cc670b4001a1121b8f6a443a643e40951")

    def test_derive_whitelist_intersection(self):
        """Tests intersection computation and separating V2/V3 from V4 pool IDs."""
        v2_addr1 = "0x" + "11" * 20
        v2_addr2 = "0x" + "22" * 20
        v4_id1 = "0x" + "aa" * 32
        v4_id2 = "0x" + "bb" * 32

        with contextlib.nullcontext(tempfile.mkdtemp(dir=os.environ["TMPDIR"])) as tmpdir:
            pw_path = Path(tmpdir) / "pool_whitelist.json"
            wl_path = Path(tmpdir) / "watchlist.json"

            pw_path.write_text(json.dumps([v2_addr1, v2_addr2, v4_id1, "0x" + "33" * 20]))
            wl_path.write_text(json.dumps([v2_addr1, v4_id1, v4_id2]))

            meta = derive_whitelist_intersection(str(pw_path), str(wl_path))
            self.assertEqual(meta["total_whitelist"], 4)
            self.assertEqual(meta["total_watchlist"], 3)
            self.assertEqual(meta["intersection_total"], 2)
            self.assertEqual(meta["v2v3_count"], 3)
            self.assertEqual(meta["v4_count"], 1)
            self.assertEqual(meta["v2v3_addresses"], sorted([v2_addr1, v2_addr2, "0x" + "33" * 20]))
            self.assertEqual(meta["v4_pool_ids"], [v4_id1.lower()])

    def test_whitelist_fail_closed_on_empty(self):
        with contextlib.nullcontext(tempfile.mkdtemp(dir=os.environ["TMPDIR"])) as tmpdir:
            pw_path = Path(tmpdir) / "pw.json"
            wl_path = Path(tmpdir) / "wl.json"
            pw_path.write_text("[]")
            wl_path.write_text("[]")
            with self.assertRaises(ValueError):
                derive_whitelist_intersection(str(pw_path), str(wl_path))

    def test_p4_window_guard(self):
        with contextlib.nullcontext(tempfile.mkdtemp(dir=os.environ["TMPDIR"])) as tmpdir:
            guard_file = Path(tmpdir) / "P4_WINDOW"
            self.assertFalse(check_p4_window(str(guard_file)))
            guard_file.touch()
            self.assertTrue(check_p4_window(str(guard_file)))

    def test_shared_rate_limiter(self):
        limiter = SharedRateLimiter(max_rps=5.0)  # interval 0.2s
        t0 = time.monotonic()
        limiter.acquire()
        limiter.acquire()
        t1 = time.monotonic()
        self.assertGreaterEqual(t1 - t0, 0.18)

    def test_ws_frame_pull_unmasked_text(self):
        """Simulates server frame arrival and tests raw WS parsing."""
        class DummyWS(RawWSClient):
            def __init__(self):
                self.b = b""
                self.parts = []
                self.z = None
                self.reset_z = False
                self.compressed = False
                self.closed = False

        client = DummyWS()
        payload = b'{"hello":"world"}'
        # Build server unmasked text frame (fin=1, opcode=1, len=len(payload))
        frame = bytes([0x81, len(payload)]) + payload

        # Test partial frame buffering
        client.b = frame[:3]
        msgs = client.pull_frames()
        self.assertEqual(len(msgs), 0)

        # Append remaining
        client.b += frame[3:]
        msgs = client.pull_frames()
        self.assertEqual(len(msgs), 1)
        mono, wall, raw_bytes = msgs[0]
        self.assertEqual(raw_bytes, payload)
        self.assertGreater(mono, 0)
        self.assertGreater(wall, 0)

    def test_ws_frame_pmd_decompression(self):
        """Tests permessage-deflate compressed frame decompression."""
        class DummyWS(RawWSClient):
            def __init__(self):
                self.b = b""
                self.parts = []
                self.z = zlib.decompressobj(-15)
                self.reset_z = False
                self.compressed = False
                self.closed = False

        client = DummyWS()
        orig_text = b'{"status":"ok","data":"abcdefgh12345678"}'
        # Compress using raw deflate
        comp_obj = zlib.compressobj(wbits=-15)
        compressed = comp_obj.compress(orig_text) + comp_obj.flush(zlib.Z_SYNC_FLUSH)
        if compressed.endswith(b"\x00\x00\xff\xff"):
            compressed = compressed[:-4]

        # Server compressed frame: fin=1, rsv1=1 (0x40), opcode=1 -> 0xc1
        frame = bytes([0xC1, len(compressed)]) + compressed
        client.b = frame
        msgs = client.pull_frames()
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0][2], orig_text)

    def test_volume_projection_degenerate(self):
        """Anti-falsification: checks that zero or near-zero samples report DEGENERATE."""
        res_zero_time = compute_volume_projection(raw_bytes=1000, gz_bytes=100, elapsed_s=0.1)
        self.assertEqual(res_zero_time["status"], "DEGENERATE")
        self.assertEqual(res_zero_time["verdict"], "DEGENERATE_SAMPLE_TOO_SMALL")

        res_zero_bytes = compute_volume_projection(raw_bytes=0, gz_bytes=0, elapsed_s=60.0)
        self.assertEqual(res_zero_bytes["status"], "DEGENERATE")
        self.assertEqual(res_zero_bytes["verdict"], "DEGENERATE_SAMPLE_TOO_SMALL")

    def test_volume_projection_normal_and_exceeded(self):
        """Verifies calculation with exact diffs, without fixed adjectives."""
        # Scenario 1: Normal within cap (e.g. 500 KB raw in 60s -> compressed ~100 KB)
        res = compute_volume_projection(
            raw_bytes=600_000,
            gz_bytes=120_000,
            elapsed_s=60.0,
            max_cap_bytes=20_000_000_000,
        )
        self.assertEqual(res["status"], "OK")
        self.assertTrue(res["is_within_cap"])
        self.assertEqual(res["verdict"], "CAP_WITHIN_BUDGET")
        self.assertIn("diff:", res["verdict_detail"])
        self.assertGreater(res["cap_diff_gib"], 18.0)

        # Scenario 2: Huge stream exceeding 20GB in 2 hours
        res_huge = compute_volume_projection(
            raw_bytes=200_000_000,
            gz_bytes=100_000_000,
            elapsed_s=10.0,  # 10 MB/s compressed -> 72 GB in 2h
            max_cap_bytes=20_000_000_000,
        )
        self.assertEqual(res_huge["status"], "OK")
        self.assertFalse(res_huge["is_within_cap"])
        self.assertEqual(res_huge["verdict"], "CAP_EXCEEDED")
        self.assertLess(res_huge["cap_diff_gib"], 0.0)

    def test_local_capture_runner_offline_mock(self):
        """End-to-end test of LocalCaptureRunner reading a simulated streaming stdout."""
        from tools.feed_stage0_capture_local import LocalCaptureRunner, parse_args
        import subprocess

        with contextlib.nullcontext(tempfile.mkdtemp(dir=os.environ["TMPDIR"])) as tmpdir:
            out_dir = Path(tmpdir) / "capture_out"
            out_dir.mkdir()

            # Create mock script that outputs simulated JSONL stream then exits
            mock_script = Path(tmpdir) / "mock_node.py"
            mock_script.write_text(
                "import json, time, sys\n"
                "print(json.dumps({'kind':'start','pid':9999,'mono_ns':1,'wall_ns':1}), flush=True)\n"
                "print(json.dumps({'kind':'channels_ready','mono_ns':2,'wall_ns':2}), flush=True)\n"
                "print(json.dumps({'kind':'feed','seq':100,'mono_ns':3,'wall_ns':3,'raw':{'data':'feed1'}}), flush=True)\n"
                "print(json.dumps({'kind':'head','block_number':500,'mono_ns':4,'wall_ns':4,'raw':{}}), flush=True)\n"
                "print(json.dumps({'kind':'logs','mono_ns':5,'wall_ns':5,'raw':{}}), flush=True)\n"
                "print(json.dumps({'kind':'rpc_block','block_number':500,'mono_ns_req':6,'mono_ns_resp':7,'raw':{}}), flush=True)\n"
                "print(json.dumps({'kind':'progress','counts':{'feed':1,'head':1,'logs':1,'rpc_block':1}}), flush=True)\n"
                "print(json.dumps({'kind':'end','status':'COMPLETED','mono_ns':8,'wall_ns':8,'elapsed_s':1.0}), flush=True)\n"
            )

            args = parse_args(["--mode=pilot60", "--duration=1", f"--out-dir={out_dir}"])
            runner = LocalCaptureRunner(args)

            # Patch build_node_command to execute our mock script
            runner.build_node_command = lambda: ["python3", str(mock_script)]

            ret = runner.run()
            self.assertEqual(ret, 0)
            self.assertEqual(runner.final_status, "COMPLETED")
            self.assertEqual(runner.node_pid, 9999)
            self.assertEqual(runner.counts.get("feed"), 1)
            self.assertEqual(runner.counts.get("head"), 1)
            self.assertEqual(runner.counts.get("logs"), 1)
            self.assertEqual(runner.counts.get("rpc_block"), 1)

            # Verify gzip output file is valid gzip and contains all lines
            self.assertTrue(runner.data_path.exists())
            with gzip.open(runner.data_path, "rt", encoding="utf-8") as gz_in:
                lines = [json.loads(line) for line in gz_in if line.strip()]
            self.assertEqual(len(lines), 8)
            self.assertEqual(lines[0]["kind"], "start")
            self.assertEqual(lines[-1]["kind"], "end")

            # Verify summary json exists and contains projection
            self.assertTrue(runner.summary_path.exists())
            summary = json.loads(runner.summary_path.read_text(encoding="utf-8"))
            self.assertIn("volume_projection_2h", summary)
            self.assertEqual(summary["volume_projection_2h"]["status"], "DEGENERATE")


if __name__ == "__main__":
    unittest.main()

