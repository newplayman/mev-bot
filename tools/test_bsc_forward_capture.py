#!/usr/bin/env python3
"""
Unit tests for BSC Forward Capture (tools/bsc_forward_capture.py).
Zero-network test conforming to Audit 12 Section 1.1 and R13-C/R14-BSCFWD.

Covers:
1. Topic list matches tools/census_incumbents.py (signatures and keccaks).
2. Block coverage state machine:
   - Continuous WS stream -> COVERED_WS (100% coverage).
   - WS disconnect / resubscribe -> GAP.
   - Short gap backfill -> COVERED_HTTP_BACKFILL.
   - Long gap (> max_backfill_blocks) -> remains GAP.
3. Block number jump identification (skipped headers marked GAP).
4. REORG identification (same block height with different hash).
5. Hourly segment rolling and sealed segment reopen prohibition.
6. Process restart recovery: seals existing segment and resumes without overwriting.
7. Disk guard safety valve: trips below threshold, stops writing, deletes nothing.
8. Rate limiting (mock clock): asserts <= 0.2 req/s (>= 5.0s interval) and exponential backoff.
9. Removed logs flag preservation.
10. Probe mode execution with mock WS/HTTP (request cap <= 30, p50/p90 / DEGENERATE rule).
"""

import os
import sys
import json
import gzip
import tempfile
import unittest
from pathlib import Path
from typing import Dict, Any, List

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import tools.census_incumbents as census
from tools.bsc_event_topics import EVENT_TABLE
from tools.bsc_forward_capture import (
    SUBSCRIBED_TOPICS,
    TOPIC_CATALOG,
    TOPIC_SET_SHA256,
    LEGACY_TOPIC_SET_SHA256,
    chunk_topics,
    compute_topic_set_sha256,
    DEFAULT_MAX_WS_CONNECTIONS,
    DEFAULT_WS_EVENTS,
    DEFAULT_HTTP_EVENTS,
    DEFAULT_WS_TOPICS,
    DEFAULT_HTTP_TOPICS,
    WhitelistManager,
    ForwardRpcClient,
    GlobalRateLimiter,
    SegmentManager,
    BlockCoverageTracker,
    ForwardCollector,
    run_forward_probe,
    save_status_atomic,
)


class MockClock:
    def __init__(self, start_time: float = 1000.0):
        self.current_time = start_time
        self.sleep_history: List[float] = []

    def time(self) -> float:
        return self.current_time

    def sleep(self, seconds: float):
        self.sleep_history.append(seconds)
        self.current_time += seconds


class TestBscForwardCapture(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self.temp_dir.name)
        self.data_dir = self.temp_path / "data"
        self.reports_dir = self.temp_path / "reports"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.reports_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self.temp_dir.cleanup()

    # 1. Topic list consistency
    def test_topic_list_matches_census_incumbents(self):
        """Verifies subscribed topics match unified EVENT_TABLE (7 topics) and are a superset of census.ALL_TOPICS (4 topics)."""
        unified_topics = {e.topic0.lower() for e in EVENT_TABLE}
        subscribed_set = {t.lower() for t in SUBSCRIBED_TOPICS}
        census_set = {t.lower() for t in census.ALL_TOPICS}

        self.assertEqual(
            subscribed_set,
            unified_topics,
            "SUBSCRIBED_TOPICS must equal tools/bsc_event_topics.py EVENT_TABLE topic0 set",
        )
        self.assertEqual(len(SUBSCRIBED_TOPICS), 7)
        self.assertEqual(len(census_set), 4)
        self.assertTrue(
            subscribed_set.issuperset(census_set),
            "SUBSCRIBED_TOPICS must be a superset of census_incumbents.ALL_TOPICS",
        )

        # Verify all catalog entries match compute_keccak_topic
        for item in TOPIC_CATALOG:
            computed = census.compute_keccak_topic(item["signature"])
            self.assertEqual(
                item["keccak"].lower(),
                computed.lower(),
                f"Topic keccak mismatch for {item['name']}",
            )
            self.assertIn(item["keccak"].lower(), subscribed_set)

    # 2. Block coverage state machine: continuous WS
    def test_coverage_continuous_ws(self):
        """Sequential unbroken headers produce COVERED_WS with 100% coverage."""
        tracker = BlockCoverageTracker(max_backfill_blocks=200)
        tracker.on_ws_connected()

        # Feed blocks 100, 101, 102, 103, 104, 105
        for b in range(100, 106):
            tracker.on_header(
                block_num=b,
                block_hash=f"0xhash{b}",
                parent_hash=f"0xhash{b-1}",
                timestamp=1700000000 + b,
            )

        summary = tracker.compute_summary()
        self.assertEqual(summary["head_block_span"], 6)
        self.assertEqual(summary["covered_ws_blocks"], 6)
        self.assertEqual(summary["covered_http_backfill_blocks"], 0)
        self.assertEqual(summary["gap_blocks"], 0)
        self.assertEqual(summary["coverage_ratio"], 1.0)
        self.assertEqual(summary["evaluation_status"], "PASS")

    # 3. Block number jump creates GAP
    def test_block_number_jump_creates_gap(self):
        """When block number jumps on continuous WS, missing blocks are marked GAP."""
        tracker = BlockCoverageTracker(max_backfill_blocks=200)
        tracker.on_ws_connected()

        # Initial block 100
        tracker.on_header(block_num=100, block_hash="0x100", timestamp=1000)
        # Block jumps to 104 (101, 102, 103 skipped)
        tracker.on_header(block_num=104, block_hash="0x104", timestamp=1004)

        summary = tracker.compute_summary()
        self.assertEqual(summary["head_block_span"], 5)  # 100..104 = 5 blocks
        self.assertEqual(summary["covered_ws_blocks"], 2)  # 100 and 104
        self.assertEqual(summary["gap_blocks"], 3)  # 101, 102, 103
        self.assertEqual(summary["coverage_ratio"], 0.4)

        intervals = summary["gap_intervals"]
        self.assertEqual(len(intervals), 1)
        self.assertEqual(intervals[0]["start_block"], 101)
        self.assertEqual(intervals[0]["end_block"], 103)
        self.assertEqual(intervals[0]["reason"], "block_number_jump")

    # 4. WS disconnect and resubscribe creates GAP
    def test_ws_disconnect_creates_gap(self):
        """WS disconnect downgrades interrupted block and marks reconnection gap."""
        tracker = BlockCoverageTracker(max_backfill_blocks=200)
        tracker.on_ws_connected()

        tracker.on_header(block_num=100, block_hash="0x100", timestamp=1000)
        tracker.on_header(block_num=101, block_hash="0x101", timestamp=1001)

        # Disconnect occurs after block 101
        tracker.on_ws_disconnected(reason="network_timeout")

        # Block 101 should be downgraded to GAP because WS disconnected post-head
        self.assertIn(101, tracker.gap_blocks)
        self.assertNotIn(101, tracker.covered_ws_blocks)

        # Reconnect occurs, next block seen is 105
        tracker.on_ws_connected()
        tracker.on_header(block_num=105, block_hash="0x105", timestamp=1005)

        # Blocks 102, 103, 104, 105 should all be GAP due to disconnect/resubscribe
        for b in [101, 102, 103, 104, 105]:
            self.assertIn(b, tracker.gap_blocks, f"Block {b} should be GAP")

        # Now on next unbroken block 106, it should be COVERED_WS
        tracker.on_header(block_num=106, block_hash="0x106", timestamp=1006)
        self.assertIn(106, tracker.covered_ws_blocks)

    # 5. Short gap backfill transitions to COVERED_HTTP_BACKFILL
    def test_short_gap_backfill_covered_http(self):
        """Short gap <= max_backfill_blocks transitions to COVERED_HTTP_BACKFILL upon success."""
        tracker = BlockCoverageTracker(max_backfill_blocks=200)
        tracker.on_ws_connected()

        tracker.on_header(block_num=100, block_hash="0x100", timestamp=1000)
        tracker.on_header(block_num=104, block_hash="0x104", timestamp=1004)

        # Eligible blocks: 101, 102, 103
        eligible = tracker.get_eligible_backfill_blocks()
        self.assertEqual(eligible, [101, 102, 103])

        # Backfill 101, 102, 103
        for b in eligible:
            tracker.on_backfill_success(b)

        summary = tracker.compute_summary()
        self.assertEqual(summary["gap_blocks"], 0)
        self.assertEqual(summary["covered_ws_blocks"], 2)
        self.assertEqual(summary["covered_http_backfill_blocks"], 3)
        self.assertEqual(summary["coverage_ratio"], 1.0)
        self.assertTrue(summary["gap_intervals"][0]["backfilled"])

    # 6. Long gap exceeds max_backfill remains GAP
    def test_long_gap_exceeds_max_backfill_remains_gap(self):
        """Gaps larger than max_backfill_blocks are not eligible and remain GAP."""
        tracker = BlockCoverageTracker(max_backfill_blocks=200)
        tracker.on_ws_connected()

        tracker.on_header(block_num=100, block_hash="0x100", timestamp=1000)
        # Jump by 250 blocks (exceeding 200)
        tracker.on_header(block_num=351, block_hash="0x351", timestamp=1251)

        eligible = tracker.get_eligible_backfill_blocks()
        self.assertEqual(
            eligible,
            [],
            "Gap of 250 blocks must not be eligible for backfill when max is 200",
        )

        summary = tracker.compute_summary()
        self.assertEqual(summary["gap_blocks"], 250)
        self.assertEqual(summary["covered_http_backfill_blocks"], 0)
        self.assertLess(summary["coverage_ratio"], 0.05)

    # 7. REORG identification
    def test_reorg_identification(self):
        """Header with same block height but different hash triggers REORG counter and event."""
        tracker = BlockCoverageTracker(max_backfill_blocks=200)
        tracker.on_ws_connected()

        tracker.on_header(block_num=100, block_hash="0xhash_canonical", timestamp=1000)
        self.assertEqual(tracker.reorg_count, 0)

        # Same height, alternative hash
        tracker.on_header(block_num=100, block_hash="0xhash_reorg", timestamp=1000)
        self.assertEqual(tracker.reorg_count, 1)
        self.assertEqual(len(tracker.reorg_events), 1)
        self.assertEqual(tracker.reorg_events[0]["block_number"], 100)
        self.assertEqual(tracker.reorg_events[0]["new_hash"], "0xhash_reorg")
        self.assertIn("0xhash_canonical", tracker.reorg_events[0]["previous_hashes"])

    # 8. Hourly segment rolling and sealed segment reopen prohibition
    def test_segment_hourly_rolling_and_sealed_cannot_reopen(self):
        """Hourly transition rolls and seals segment; sealed segments cannot be reopened."""
        mgr = SegmentManager(data_dir=self.data_dir, min_free_gb=1.0)

        # Write to Hour 1 (2026-09-24 10:00:00 UTC = 1790244000)
        t_hour1 = 1790244000.0
        mgr.write_record({"record_type": "log", "data": "hour1_record1"}, timestamp_s=t_hour1)
        mgr.write_record({"record_type": "log", "data": "hour1_record2"}, timestamp_s=t_hour1 + 60)

        active_name = mgr.active_file_path.name
        self.assertTrue(active_name.startswith("segment_20260924_10"))
        self.assertTrue((mgr.segments_dir / active_name).exists())

        # Write to Hour 2 (2026-09-24 11:00:00 UTC = 1790247600) -> Triggers roll and seal
        t_hour2 = 1790247600.0
        mgr.write_record({"record_type": "log", "data": "hour2_record1"}, timestamp_s=t_hour2)

        # Verify Hour 1 is now sealed
        sealed_name = active_name + ".sealed"
        self.assertTrue((mgr.segments_dir / sealed_name).exists())
        self.assertIn(sealed_name, mgr.sealed_filenames)

        # Attempt to reopen sealed segment must raise RuntimeError
        with self.assertRaises(RuntimeError) as ctx:
            mgr.open_segment_for_write(sealed_name)
        self.assertIn("cannot be reopened", str(ctx.exception))

        mgr.close()

    # 9. Process restart recovery
    def test_restart_resumes_without_overwriting(self):
        """Process restart seals prior active segment and writes to a new segment seq."""
        mgr1 = SegmentManager(data_dir=self.data_dir, min_free_gb=1.0)
        t0 = 1790244000.0
        mgr1.write_record({"record_type": "log", "seq": 1}, timestamp_s=t0)
        file1_name = mgr1.active_file_path.name
        # Leave mgr1 without clean close (simulating process restart / crash):
        # the gzip stream itself is fully closed (so the file is a complete,
        # valid gzip stream once its bytes reach the OS -- an abrupt-but-not-
        # corrupting stop), but seal_active_segment()/manifest bookkeeping
        # never ran, mirroring a process killed right after run_forward's
        # `finally` closed the segment but before the process fully exited.
        mgr1.active_gzip_handle.close()
        mgr1.active_raw_handle.flush()
        mgr1.active_raw_handle.close()

        # Manager 2 starts up on the same directory
        mgr2 = SegmentManager(data_dir=self.data_dir, min_free_gb=1.0)
        self.assertTrue((mgr2.segments_dir / (file1_name + ".sealed")).exists())
        self.assertIn(file1_name + ".sealed", mgr2.sealed_filenames)

        # Manager 2 writes record -> must be new sequence number
        mgr2.write_record({"record_type": "log", "seq": 2}, timestamp_s=t0)
        file2_name = mgr2.active_file_path.name
        self.assertNotEqual(file1_name, file2_name)
        self.assertGreater(mgr2.active_seq, 1)

        mgr2.close()

    # 9b. R18-O1: hard-kill interruption must never surface as a truncated
    # ".sealed" segment (root cause of reports/bsclat_run.log's 5/24
    # gzip-truncated sealed segments: a prior version of
    # _seal_prior_unsealed_segments renamed ANY leftover unsealed file
    # straight to ".sealed", including one whose gzip trailer was never
    # written because the process was hard-killed mid-write).
    def test_r18_hard_kill_never_seals_truncated_stream(self):
        """
        Simulates a genuine hard kill (SIGKILL/OOM/uncaught crash): the active
        segment's raw fd is closed directly, WITHOUT ever calling
        gzip.GzipFile.close() on it -- so the file on disk has real compressed
        data blocks but is missing its final deflate block + CRC32/ISIZE
        trailer, exactly reproducing "Compressed file ended before the
        end-of-stream marker was reached". No path in the fixed code may ever
        rename such a file to exactly "<...>.sealed".
        """
        mgr1 = SegmentManager(data_dir=self.data_dir, min_free_gb=1.0)
        t0 = 1790244000.0
        # Write enough records that the gzip stream has genuine compressed
        # data blocks flushed to the raw fd before the "kill" (a single tiny
        # record can sit entirely inside zlib's internal buffer and never
        # reach the raw fd at all, which would trivially satisfy "no trailer"
        # without exercising the interesting case of a stream that looks
        # substantially written).
        for i in range(200):
            mgr1.write_record({"record_type": "log", "seq": i, "pad": "x" * 200}, timestamp_s=t0)
        active_name = mgr1.active_file_path.name
        active_path = mgr1.segments_dir / active_name
        self.assertTrue(active_path.exists())

        # Hard kill: close only the raw fd, bypassing gzip's own close() (so
        # no trailer is ever written) -- this is what happens when SIGKILL/
        # OOM/an uncaught exception tears the process down without running
        # run_forward's `finally` -> segment_mgr.close(). Do NOT go through
        # seal_active_segment()/mgr1.close() here; that IS the graceful path
        # this test exists to bypass.
        mgr1.active_raw_handle.close()

        # Sanity: confirm this actually reproduces the historical failure
        # mode (EOFError on full decompression) before checking the fix.
        with self.assertRaises(EOFError):
            with gzip.open(active_path, "rb") as f:
                while f.read(1 << 16):
                    pass

        # "Process restart": a new SegmentManager scans the segments dir.
        mgr2 = SegmentManager(data_dir=self.data_dir, min_free_gb=1.0)

        # The core assertion: no file named exactly "<...>.sealed" anywhere
        # under segments_dir is a truncated gzip stream.
        sealed_files = list(mgr2.segments_dir.glob("*.sealed"))
        for sf in sealed_files:
            try:
                with gzip.open(sf, "rb") as f:
                    while f.read(1 << 16):
                        pass
            except EOFError:
                self.fail(f"{sf.name} is a truncated gzip stream but was sealed as '.sealed'")

        # The truncated file must exist somewhere, just not under the trusted
        # ".sealed" name -- it is not silently discarded, only distinctly
        # marked, and recorded under manifest.truncated_segments rather than
        # manifest.sealed_segments.
        self.assertFalse((mgr2.segments_dir / (active_name + ".sealed")).exists())
        truncated_path = mgr2.segments_dir / (active_name + ".sealed.truncated")
        self.assertTrue(truncated_path.exists(), "truncated segment should be recovered under a distinct name")
        self.assertNotIn(active_name + ".sealed", mgr2.sealed_filenames)

        manifest_file = self.data_dir / "manifest.json"
        with open(manifest_file, "r", encoding="utf-8") as f:
            manifest = json.load(f)
        sealed_names = {s["filename"] for s in manifest.get("sealed_segments", [])}
        self.assertNotIn(active_name + ".sealed", sealed_names)
        truncated_names = {s["filename"] for s in manifest.get("truncated_segments", [])}
        self.assertIn(active_name + ".sealed.truncated", truncated_names)

        # mgr2 must still be able to write new segments afterwards (recovery
        # does not wedge the manager).
        mgr2.write_record({"record_type": "log", "seq": 9999}, timestamp_s=t0)
        self.assertIsNotNone(mgr2.active_file_path)
        mgr2.close()

        new_sealed = list(mgr2.segments_dir.glob("*.sealed"))
        self.assertTrue(len(new_sealed) >= 1)
        with gzip.open(new_sealed[-1], "rb") as f:
            while f.read(1 << 16):
                pass  # must not raise

    # 9c. R18-O1: a graceful seal_active_segment() fsyncs the gzip trailer to
    # disk before the atomic os.replace() that gives the file its ".sealed"
    # name -- the "write to temp file, flush+fsync, os.replace, fsync dir"
    # recipe from the R18 dispatch.
    def test_r18_graceful_seal_is_atomic_and_complete(self):
        """A normal seal_active_segment() call (segment roll or close()) never
        leaves a ".sealed" file with a truncated gzip stream, and the
        pre-seal filename never coexists with its sealed counterpart."""
        mgr = SegmentManager(data_dir=self.data_dir, min_free_gb=1.0)
        t0 = 1790244000.0
        for i in range(50):
            mgr.write_record({"record_type": "log", "seq": i}, timestamp_s=t0)
        active_name = mgr.active_file_path.name
        active_path = mgr.segments_dir / active_name

        mgr.seal_active_segment()

        sealed_path = mgr.segments_dir / (active_name + ".sealed")
        self.assertTrue(sealed_path.exists())
        self.assertFalse(active_path.exists(), "pre-seal filename must not survive os.replace()")
        self.assertIsNone(mgr.active_gzip_handle)
        self.assertIsNone(mgr.active_raw_handle)

        with gzip.open(sealed_path, "rt", encoding="utf-8") as f:
            lines = f.readlines()
        self.assertEqual(len(lines), 50)
        for i, line in enumerate(lines):
            self.assertEqual(json.loads(line)["seq"], i)

        mgr.close()

    # 10. Disk guard safety valve
    def test_disk_guard_safety_valve(self):
        """Disk guard stops writing when free GB < min_free_gb and sets flag without deleting files."""
        mock_disk_free = 50.0  # Initially 50 GB free

        def disk_provider():
            return mock_disk_free

        mgr = SegmentManager(
            data_dir=self.data_dir,
            min_free_gb=20.0,
            disk_free_gb_fn=disk_provider,
        )

        # Write works normally
        written1 = mgr.write_record({"record_type": "log", "msg": "ok"})
        self.assertTrue(written1)
        self.assertFalse(mgr.disk_guard_tripped)

        # Disk drops below 20 GB
        mock_disk_free = 15.0
        written2 = mgr.write_record({"record_type": "log", "msg": "blocked"})
        self.assertFalse(written2)
        self.assertTrue(mgr.disk_guard_tripped)

        # Verify no files were deleted in segments directory
        files_count = len(list(mgr.segments_dir.glob("*")))
        self.assertGreater(files_count, 0)

        mgr.close()

    # 11. Rate limiting with mock clock
    def test_rate_limiting_mock_clock(self):
        """Asserts rate limit <= 0.2 req/s (>= 5.0s interval) is strictly enforced."""
        clock = MockClock(start_time=1000.0)
        client = ForwardRpcClient(
            audit_file=self.temp_path / "audit.jsonl",
            raw_dir=self.temp_path / "raw",
            min_interval_sec=5.0,
            clock_fn=clock.time,
            sleep_fn=clock.sleep,
        )

        alias = "test_endpoint"

        # Mock super().call by directly testing _wait_for_rate_limit & interval progression
        # Call 1: at t=1000.0
        client._wait_for_rate_limit(alias)
        client.last_request_time[alias] = clock.time()

        # Call 2 attempted immediately at t=1000.0
        client._wait_for_rate_limit(alias)
        # Should have slept 5.0 seconds
        self.assertEqual(clock.time(), 1005.0)
        self.assertIn(5.0, clock.sleep_history)
        client.last_request_time[alias] = clock.time()

        # Call 3 attempted at t=1007.0 (2 seconds later)
        clock.current_time = 1007.0
        client._wait_for_rate_limit(alias)
        # Should have slept remaining 3.0 seconds
        self.assertEqual(clock.time(), 1010.0)
        self.assertIn(3.0, clock.sleep_history)

    # 12. Removed logs flag preserved
    def test_removed_log_flag_recorded(self):
        """Removed logs with removed=True are preserved in segment records."""
        mgr = SegmentManager(data_dir=self.data_dir, min_free_gb=1.0)
        collector = ForwardCollector(
            data_dir=self.data_dir,
            status_file=self.reports_dir / "status.json",
            segment_manager=mgr,
        )

        sample_log = {
            "address": "0x0e09fabb73bd3ade0a17ecc321fd13a19e81ce82",
            "topics": [census.TOPIC_V2_SWAP],
            "data": "0x0",
            "blockNumber": 123456,
            "blockHash": "0xabc",
            "transactionHash": "0xtx",
            "transactionIndex": 0,
            "logIndex": 1,
            "removed": True,
        }
        collector.process_log(sample_log, source="ws")
        mgr.close()

        # Read sealed file and verify removed==True
        sealed_file = next(self.data_dir.glob("segments/*.sealed"))
        with gzip.open(sealed_file, "rt", encoding="utf-8") as f:
            lines = [json.loads(line) for line in f]

        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0]["removed"], True)
        self.assertEqual(lines[0]["source"], "ws")

    # 13. Probe mode zero-network mock
    def test_probe_mode_mock(self):
        """Zero-network test of run_forward_probe with mock RPC client and mock WS."""
        probe_output = self.reports_dir / "BSC_FORWARD_PROBE.json"

        # Mock ForwardRpcClient
        mock_client = ForwardRpcClient(
            audit_file=self.reports_dir / "test_audit.jsonl",
            raw_dir=self.temp_path / "raw",
            min_interval_sec=0.01,
        )

        def mock_call(endpoint_alias, url, method, params, req_id=1, timeout=10.0):
            mock_client.total_requests += 1
            if method == "eth_blockNumber":
                return {
                    "ok": True,
                    "http_status": 200,
                    "result": "0x75cd15",  # 7720213
                    "response_sha256": "fake_block_sha",
                    "error": None,
                }
            elif method == "eth_getLogs":
                return {
                    "ok": True,
                    "http_status": 200,
                    "result": [{"topics": [census.TOPIC_V2_SWAP]}],
                    "response_sha256": "fake_logs_sha",
                    "error": None,
                }
            return {"ok": False, "http_status": 404, "error": "unknown"}

        mock_client.call = mock_call

        # Mock WS socket that returns newHeads and logs frames
        class MockWsSocket:
            def __init__(self):
                self.calls = 0

            def sendall(self, data):
                pass

            def recv(self, bufsize):
                return b""

            def close(self):
                pass

        # Use mock frames generator: id=1 for heads, id=2,3,4 for 3 log chunks (3/3/1)
        mock_headers = [
            json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0xsub1"}).encode("utf-8"),
            json.dumps({"jsonrpc": "2.0", "id": 2, "result": "0xsub2"}).encode("utf-8"),
            json.dumps({"jsonrpc": "2.0", "id": 3, "result": "0xsub3"}).encode("utf-8"),
            json.dumps({"jsonrpc": "2.0", "id": 4, "result": "0xsub4"}).encode("utf-8"),
        ]

        # Add 6 mock newHeads notifications to test non-DEGENERATE block interval
        for i in range(6):
            mock_headers.append(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "method": "eth_subscription",
                        "params": {
                            "subscription": "0xsub1",
                            "result": {
                                "number": hex(100 + i),
                                "hash": f"0xhash{100+i}",
                                "parentHash": f"0xhash{99+i}",
                                "timestamp": hex(1700000000 + i * 3),
                            },
                        },
                    }
                ).encode("utf-8")
            )

        # Add WS log matching the HTTP getLogs mock for block 104 so ws_vs_http_block_check passes
        mock_headers.append(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "method": "eth_subscription",
                    "params": {
                        "subscription": "0xsub2",
                        "result": {
                            "blockNumber": hex(104),
                            "topics": [census.TOPIC_V2_SWAP],
                            "logIndex": "0x0",
                        },
                    },
                }
            ).encode("utf-8")
        )

        frame_idx = 0

        def mock_ws_opener(url):
            return MockWsSocket(), b"HTTP/1.1 101 Switching Protocols\r\n\r\n"

        import tools.bsc_forward_capture as bfc
        orig_read = bfc.read_ws_frame

        def mock_read_ws_frame(ss):
            nonlocal frame_idx
            if frame_idx < len(mock_headers):
                data = mock_headers[frame_idx]
                frame_idx += 1
                return 0x1, data
            # Done
            raise Exception("Mock WS end of stream")

        bfc.read_ws_frame = mock_read_ws_frame
        try:
            report = run_forward_probe(
                endpoint_alias="mock-endpoint",
                http_url="https://mock",
                ws_url="wss://mock",
                probe_duration_sec=1,
                output_file=probe_output,
                client=mock_client,
                ws_opener=mock_ws_opener,
            )
        finally:
            bfc.read_ws_frame = orig_read

        self.assertTrue(probe_output.exists())
        self.assertLessEqual(report["input_manifest"]["total_requests_in_run"], 30)
        self.assertTrue(report["tests"]["ws_newheads_subscription"]["supported"])
        self.assertTrue(report["tests"]["ws_logs_subscription"]["supported"])
        self.assertEqual(report["tests"]["ws_logs_subscription"]["subscription_count"], 3)
        self.assertTrue(report["tests"]["http_single_block_wildcard_getlogs"]["supported"])
        self.assertTrue(report["tests"]["ws_vs_http_block_check"]["all_diffs_zero"])
        self.assertEqual(report["overall_status"], "CAPABLE_FOR_FORWARD_CAPTURE")

        # Check block intervals
        block_int = report["tests"]["ws_observation"]["block_interval"]
        self.assertEqual(block_int["status"], "NORMAL")
        self.assertEqual(block_int["sample_size"], 5)
        self.assertIsNotNone(block_int["p50_sec"])
        self.assertIsNotNone(block_int["p90_sec"])

    # 14. Anti-falsification Rule 3: Degenerate span test
    def test_degenerate_coverage_reporting(self):
        """When span < 5, status must be reported as DEGENERATE per Rule 3."""
        tracker = BlockCoverageTracker(max_backfill_blocks=200)
        tracker.on_ws_connected()
        tracker.on_header(block_num=100, block_hash="0x100")
        tracker.on_header(block_num=101, block_hash="0x101")

        summary = tracker.compute_summary()
        self.assertEqual(summary["head_block_span"], 2)
        self.assertEqual(summary["evaluation_status"], "DEGENERATE")
        self.assertIn("DEGENERATE", summary["summary_text"])
        self.assertIn("Anti-Falsification Rule 3", summary["summary_text"])

    # 15. Probe test: interleaved push before confirmation and confirmation sandwiched between pushes
    def test_probe_interleaved_push_and_confirmation(self):
        """
        Reproduces production issue where log push notifications arrive BEFORE or
        SANDWICHED between subscription confirmation responses (id=2).
        Asserts supported=True, supported_basis='rpc_ack_and_subscription_push',
        and per_topic_counts correctly aggregated.
        """
        probe_output = self.reports_dir / "test_interleaved_probe.json"

        mock_client = ForwardRpcClient(
            audit_file=self.reports_dir / "test_audit2.jsonl",
            raw_dir=self.temp_path / "raw2",
            min_interval_sec=0.01,
        )

        def mock_call(endpoint_alias, url, method, params, req_id=1, timeout=10.0):
            mock_client.total_requests += 1
            if method == "eth_blockNumber":
                return {"ok": True, "http_status": 200, "result": "0x64", "error": None}
            elif method == "eth_getLogs":
                return {"ok": True, "http_status": 200, "result": [], "error": None}
            return {"ok": False, "http_status": 404, "error": "unknown"}

        mock_client.call = mock_call

        class MockWsSocket:
            def sendall(self, data):
                pass
            def recv(self, bufsize):
                return b""
            def close(self):
                pass

        # Frame order:
        # 1. newHeads confirmation (id=1)
        # 2. newHeads push
        # 3. logs push BEFORE logs confirmation (id=2)
        # 4. logs confirmation (id=2) sandwiched between pushes
        # 5. logs push AFTER logs confirmation
        # 6..10. more newHeads pushes
        v2_swap_topic = EVENT_TABLE[0].topic0
        v2_sync_topic = EVENT_TABLE[1].topic0
        v3_swap_topic = EVENT_TABLE[3].topic0

        mock_stream = [
            # 1. newHeads confirmation (id=1)
            json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0xsub_heads_001"}).encode("utf-8"),
            # 2. newHeads push
            json.dumps({
                "jsonrpc": "2.0",
                "method": "eth_subscription",
                "params": {
                    "subscription": "0xsub_heads_001",
                    "result": {
                        "number": "0x64",
                        "hash": "0xhash100",
                        "parentHash": "0xhash99",
                        "timestamp": "0x65000000",
                        "miner": "0xminer1",
                    },
                },
            }).encode("utf-8"),
            # 3. logs push BEFORE logs confirmation
            json.dumps({
                "jsonrpc": "2.0",
                "method": "eth_subscription",
                "params": {
                    "subscription": "0xsub_logs_002",
                    "result": {
                        "address": "0xpool1",
                        "topics": [v2_swap_topic],
                        "logIndex": "0x1",
                    },
                },
            }).encode("utf-8"),
            # 4. logs confirmation (id=2) sandwiched between pushes!
            json.dumps({"jsonrpc": "2.0", "id": 2, "result": "0xsub_logs_002"}).encode("utf-8"),
            # 5. logs push AFTER logs confirmation
            json.dumps({
                "jsonrpc": "2.0",
                "method": "eth_subscription",
                "params": {
                    "subscription": "0xsub_logs_002",
                    "result": {
                        "address": "0xpool2",
                        "topics": [v2_sync_topic],
                        "logIndex": "0x2",
                    },
                },
            }).encode("utf-8"),
            # 6. Another logs push for PancakeV3_Swap
            json.dumps({
                "jsonrpc": "2.0",
                "method": "eth_subscription",
                "params": {
                    "subscription": "0xsub_logs_002",
                    "result": {
                        "address": "0xpool3",
                        "topics": [v3_swap_topic],
                        "logIndex": "0x3",
                    },
                },
            }).encode("utf-8"),
        ]

        # Add 5 more newHeads frames for valid interval calculation
        for i in range(1, 6):
            mock_stream.append(
                json.dumps({
                    "jsonrpc": "2.0",
                    "method": "eth_subscription",
                    "params": {
                        "subscription": "0xsub_heads_001",
                        "result": {
                            "number": hex(100 + i),
                            "hash": f"0xhash{100+i}",
                            "parentHash": f"0xhash{99+i}",
                            "timestamp": hex(0x65000000 + i * 3),
                        },
                    },
                }).encode("utf-8")
            )

        frame_idx = 0
        def mock_ws_opener(url):
            return MockWsSocket(), b"HTTP/1.1 101 Switching Protocols\r\n\r\n"

        import tools.bsc_forward_capture as bfc
        orig_read = bfc.read_ws_frame

        def mock_read_ws_frame(ss):
            nonlocal frame_idx
            if frame_idx < len(mock_stream):
                data = mock_stream[frame_idx]
                frame_idx += 1
                return 0x1, data
            raise Exception("Mock WS end of stream")

        bfc.read_ws_frame = mock_read_ws_frame
        try:
            report = run_forward_probe(
                endpoint_alias="mock-interleaved",
                http_url="https://mock",
                ws_url="wss://mock",
                probe_duration_sec=1,
                max_topics_per_sub=7,
                output_file=probe_output,
                client=mock_client,
                ws_opener=mock_ws_opener,
            )
        finally:
            bfc.read_ws_frame = orig_read

        ws_logs = report["tests"]["ws_logs_subscription"]
        self.assertTrue(ws_logs["supported"])
        self.assertEqual(ws_logs["subscription_id"], "0xsub_logs_002")
        self.assertEqual(ws_logs["supported_basis"], "rpc_ack_and_subscription_push")
        self.assertTrue(ws_logs["rpc_confirmed"])

        obs = report["tests"]["ws_observation"]
        self.assertEqual(obs["logs_received_count"], 3)
        self.assertEqual(obs["per_topic_counts"]["PancakeV2_Swap"], 1)
        self.assertEqual(obs["per_topic_counts"]["PancakeV2_Sync"], 1)
        self.assertEqual(obs["per_topic_counts"]["PancakeV3_Swap"], 1)
        self.assertEqual(obs["per_topic_counts"]["PancakeInfinity_CL_Swap"], 0)

    # 16. Probe test: push received even if JSON-RPC confirmation never arrives
    def test_probe_push_only_without_confirmation(self):
        """When JSON-RPC id=2 ack never arrives but log pushes arrive, supported=True (basis=subscription_push_only)."""
        probe_output = self.reports_dir / "test_push_only_probe.json"

        mock_client = ForwardRpcClient(
            audit_file=self.reports_dir / "test_audit3.jsonl",
            raw_dir=self.temp_path / "raw3",
            min_interval_sec=0.01,
        )
        mock_client.call = lambda *args, **kwargs: {"ok": True, "http_status": 200, "result": "0x64", "error": None}

        class MockWsSocket:
            def sendall(self, data): pass
            def recv(self, bufsize): return b""
            def close(self): pass

        mock_stream = [
            # Only heads confirmation, NO logs confirmation
            json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0xsub_heads"}).encode("utf-8"),
            json.dumps({
                "jsonrpc": "2.0",
                "method": "eth_subscription",
                "params": {
                    "subscription": "0xsub_logs_push_only",
                    "result": {"topics": [EVENT_TABLE[0].topic0], "logIndex": "0x1"},
                },
            }).encode("utf-8"),
        ]

        frame_idx = 0
        import tools.bsc_forward_capture as bfc
        orig_read = bfc.read_ws_frame

        def mock_read_ws_frame(ss):
            nonlocal frame_idx
            if frame_idx < len(mock_stream):
                data = mock_stream[frame_idx]
                frame_idx += 1
                return 0x1, data
            raise Exception("Mock WS end of stream")

        bfc.read_ws_frame = mock_read_ws_frame
        try:
            report = run_forward_probe(
                endpoint_alias="mock-push-only",
                http_url="https://mock",
                ws_url="wss://mock",
                probe_duration_sec=1,
                max_topics_per_sub=7,
                output_file=probe_output,
                client=mock_client,
                ws_opener=lambda url: (MockWsSocket(), b"HTTP/1.1 101\r\n\r\n"),
            )
        finally:
            bfc.read_ws_frame = orig_read

        ws_logs = report["tests"]["ws_logs_subscription"]
        self.assertTrue(ws_logs["supported"])
        self.assertEqual(ws_logs["subscription_id"], "0xsub_logs_push_only")
        self.assertEqual(ws_logs["supported_basis"], "subscription_push_only")
        self.assertFalse(ws_logs["rpc_confirmed"])

    # 17. Block header records all newHeads fields
    def test_header_record_preserves_all_ws_newheads_fields(self):
        """Header records preserve all WS newHeads fields (miner, gasUsed, gasLimit, baseFeePerGas, extraData, etc.)."""
        mgr = SegmentManager(data_dir=self.data_dir, min_free_gb=1.0)
        collector = ForwardCollector(
            data_dir=self.data_dir,
            segment_manager=mgr,
        )

        ws_header_payload = {
            "number": "0x1000",
            "hash": "0xabc1234567890abcdef1234567890abcdef1234567890abcdef1234567890abc",
            "parentHash": "0xparent1234567890abcdef1234567890abcdef1234567890abcdef1234567890abc",
            "timestamp": "0x65000000",
            "miner": "0x4838b106fce9647bdf1e7877bf73ce8b0bad5f97",
            "gasUsed": "0x1e8480",
            "gasLimit": "0x1c9c380",
            "baseFeePerGas": "0x7",
            "extraData": "0x6275696c6465723031",
            "stateRoot": "0xstateroot00000000000000000000000000000000000000000000000000000000",
            "receiptsRoot": "0xreceiptsroot00000000000000000000000000000000000000000000000000000",
            "customBuilderTag": "builder_42",
        }

        collector.process_header(ws_header_payload, source="ws")
        mgr.close()

        # Read back the written segment file
        sealed_files = list((self.data_dir / "segments").glob("*.sealed"))
        self.assertEqual(len(sealed_files), 1)

        with gzip.open(sealed_files[0], "rt", encoding="utf-8") as f:
            line = f.readline()
            rec = json.loads(line)

        self.assertEqual(rec["record_type"], "header")
        self.assertEqual(rec["number"], "0x1000")
        self.assertEqual(rec["blockNumber"], "0x1000")
        self.assertEqual(rec["hash"], ws_header_payload["hash"])
        self.assertEqual(rec["parentHash"], ws_header_payload["parentHash"])
        self.assertEqual(rec["miner"], ws_header_payload["miner"])
        self.assertEqual(rec["gasUsed"], ws_header_payload["gasUsed"])
        self.assertEqual(rec["gasLimit"], ws_header_payload["gasLimit"])
        self.assertEqual(rec["baseFeePerGas"], ws_header_payload["baseFeePerGas"])
        self.assertEqual(rec["extraData"], ws_header_payload["extraData"])
        self.assertEqual(rec["stateRoot"], ws_header_payload["stateRoot"])
        self.assertEqual(rec["customBuilderTag"], "builder_42")
        self.assertEqual(rec["topic_set_sha256"], TOPIC_SET_SHA256)

    # 18. Process restart compatibility with topic_set_sha256 in manifest
    def test_restart_preserves_and_records_topic_set_sha256(self):
        """On restart in same data-dir, unsealed prior segments are sealed, seq increments, and topic_set_sha256 recorded."""
        # Step 1: Run manager with legacy R1 topics (4 census topics) without topic_set_sha256 in manifest
        legacy_manifest = {
            "schema_version": "bsc-forward-manifest/1.0",
            "created_at_utc": "2026-09-24T00:00:00Z",
            "updated_at_utc": "2026-09-24T00:00:00Z",
            "next_segment_seq": 1,
            "active_segment": None,
            "sealed_segments": [],
        }
        manifest_file = self.data_dir / "manifest.json"
        with open(manifest_file, "w", encoding="utf-8") as f:
            json.dump(legacy_manifest, f)

        mgr1 = SegmentManager(
            data_dir=self.data_dir,
            min_free_gb=1.0,
            subscribed_topics=census.ALL_TOPICS,
        )
        t0 = 1790244000.0
        mgr1.write_record({"record_type": "log", "seq": 1}, timestamp_s=t0)
        file1_name = mgr1.active_file_path.name
        # Leave mgr1 without clean close (crash simulation); see the matching
        # comment in test_restart_resumes_without_overwriting for why both
        # handles are closed here (this test exercises manifest/topic-set
        # recovery bookkeeping, not gzip-truncation recovery -- that has its
        # own dedicated test, test_r18_hard_kill_never_seals_truncated_stream).
        mgr1.active_gzip_handle.close()
        mgr1.active_raw_handle.flush()
        mgr1.active_raw_handle.close()

        # Step 2: New version (R2) starts up on the same data-dir
        mgr2 = SegmentManager(
            data_dir=self.data_dir,
            min_free_gb=1.0,
            subscribed_topics=SUBSCRIBED_TOPICS,
        )

        # file1 must be sealed and recorded in manifest
        sealed_file1 = file1_name + ".sealed"
        self.assertTrue((mgr2.segments_dir / sealed_file1).exists())
        self.assertIn(sealed_file1, mgr2.sealed_filenames)

        # Inspect manifest
        with open(manifest_file, "r", encoding="utf-8") as f:
            saved_manifest = json.load(f)

        self.assertEqual(saved_manifest["topic_set_sha256"], TOPIC_SET_SHA256)
        sealed_entry = next(s for s in saved_manifest["sealed_segments"] if s["filename"] == sealed_file1)
        self.assertEqual(sealed_entry["topic_set_sha256"], LEGACY_TOPIC_SET_SHA256)
        self.assertEqual(len(sealed_entry["subscribed_topics"]), 4)

        # mgr2 writes new segment
        mgr2.write_record({"record_type": "log", "seq": 2}, timestamp_s=t0)
        file2_name = mgr2.active_file_path.name
        self.assertNotEqual(file1_name, file2_name)
        self.assertGreater(mgr2.active_seq, 1)

        mgr2.close()

        with open(manifest_file, "r", encoding="utf-8") as f:
            final_manifest = json.load(f)

        sealed_entry2 = next(s for s in final_manifest["sealed_segments"] if s["filename"] == file2_name + ".sealed")
        self.assertEqual(sealed_entry2["topic_set_sha256"], TOPIC_SET_SHA256)
        self.assertEqual(len(sealed_entry2["subscribed_topics"]), 7)

    # 19. Requirement 1 & 6: 7 topics chunked into 3 subscriptions (3/3/1)
    def test_topics_chunked_into_three_subscriptions(self):
        """7 topics are partitioned into 3 WS subscriptions (3/3/1) with max_topics_per_sub=3."""
        chunks = chunk_topics(SUBSCRIBED_TOPICS, max_topics_per_sub=3)
        self.assertEqual(len(chunks), 3)
        self.assertEqual([len(c) for c in chunks], [3, 3, 1])

        # Verify topic distribution matches requirement
        v2_swap = EVENT_TABLE[0].topic0.lower()
        v2_sync = EVENT_TABLE[1].topic0.lower()
        v3_swap = EVENT_TABLE[2].topic0.lower()
        v4_swap = EVENT_TABLE[3].topic0.lower()
        cl_swap = EVENT_TABLE[4].topic0.lower()
        uni_swap = EVENT_TABLE[5].topic0.lower()
        venus_liq = EVENT_TABLE[6].topic0.lower()

        self.assertEqual([t.lower() for t in chunks[0]], [v2_swap, v2_sync, v3_swap])
        self.assertEqual([t.lower() for t in chunks[1]], [v4_swap, cl_swap, uni_swap])
        self.assertEqual([t.lower() for t in chunks[2]], [venus_liq])

        # topic_set_sha256 reflects grouping
        sha_chunked = compute_topic_set_sha256(chunks)
        sha_single = compute_topic_set_sha256([SUBSCRIBED_TOPICS])
        self.assertNotEqual(sha_chunked, sha_single)

        # ForwardCollector with all 7 topics initializes 3 groups
        collector = ForwardCollector(
            endpoint_alias="mock",
            http_url="https://mock",
            ws_url="wss://mock",
            data_dir=self.data_dir,
            max_topics_per_sub=3,
            ws_events=[e.name for e in EVENT_TABLE],
        )
        self.assertEqual(len(collector.subscription_groups), 3)
        self.assertEqual(collector.tracker.total_log_subscriptions, 3)

        # Default R5 ForwardCollector has 1 WS subscription group (3 WS events)
        default_col = ForwardCollector(
            endpoint_alias="mock",
            http_url="https://mock",
            ws_url="wss://mock",
            data_dir=self.data_dir,
            max_topics_per_sub=3,
        )
        self.assertEqual(len(default_col.subscription_groups), 1)
        self.assertEqual(default_col.num_connections, 1)

    # 20. Requirement 1 & 6: Subscription disconnect marks GAP with subscription index
    def test_subscription_disconnect_creates_gap_with_sub_index(self):
        """Any subscription failure/disconnect marks GAP with reason containing subscription index."""
        tracker = BlockCoverageTracker(max_backfill_blocks=100, total_log_subscriptions=3)
        tracker.on_ws_connected()
        tracker.on_subscription_active(0)
        tracker.on_subscription_active(1)
        tracker.on_subscription_active(2)

        # Feed blocks 100, 101, 102: all 3 subscriptions active
        tracker.on_header(100, "0xhash100")
        tracker.on_header(101, "0xhash101")
        tracker.on_header(102, "0xhash102")

        # Block 100 and 101 should be covered
        self.assertIn(100, tracker.covered_ws_blocks)
        self.assertIn(101, tracker.covered_ws_blocks)

        # Subscription 1 disconnects (e.g. dropped by remote endpoint)
        tracker.on_subscription_disconnected(1, reason="ws_sub_error_drop")

        # Block 103 arrives while sub 1 is disconnected
        tracker.on_header(103, "0xhash103")

        # Block 102 and 103 should be marked GAP, and gap reason must mention subscription 1
        self.assertIn(102, tracker.gap_blocks)
        self.assertIn(103, tracker.gap_blocks)
        reasons_102 = [g["reason"] for g in tracker.gap_intervals if g["start_block"] <= 102 <= g["end_block"]]
        self.assertTrue(any("subscription_1" in r or "sub_1" in r for r in reasons_102))
        self.assertTrue(any("ws_sub_error_drop" in r for r in reasons_102))

        # Reactivate sub 1 and advance: 104 is rebuild transition (GAP), 105 is continuously covered (COVERED_WS)
        tracker.on_subscription_active(1)
        tracker.on_header(104, "0xhash104")
        tracker.on_header(105, "0xhash105")
        self.assertIn(104, tracker.gap_blocks)
        self.assertIn(105, tracker.covered_ws_blocks)

    # 21. Requirement 3 & 6: ws_vs_http_block_check diff != 0 prevents CAPABLE status
    def test_ws_vs_http_block_check_diff_nonzero_not_capable(self):
        """When ws_vs_http_block_check diff != 0, overall_status must NOT be CAPABLE."""
        probe_output = self.reports_dir / "test_nonzero_diff_probe.json"

        mock_client = ForwardRpcClient(
            audit_file=self.reports_dir / "test_audit_diff.jsonl",
            raw_dir=self.temp_path / "raw_diff",
            min_interval_sec=0.01,
        )

        def mock_call(endpoint_alias, url, method, params, req_id=1, timeout=10.0):
            if method == "eth_blockNumber":
                return {"ok": True, "http_status": 200, "result": "0x64", "error": None}
            elif method == "eth_getLogs":
                # HTTP returns 3 logs for PancakeV2_Swap on tested block
                v2_swap_topic = EVENT_TABLE[0].topic0
                return {
                    "ok": True,
                    "http_status": 200,
                    "result": [
                        {"topics": [v2_swap_topic], "data": "0x", "logIndex": "0x0"},
                        {"topics": [v2_swap_topic], "data": "0x", "logIndex": "0x1"},
                        {"topics": [v2_swap_topic], "data": "0x", "logIndex": "0x2"},
                    ],
                    "error": None,
                }
            return {"ok": False, "http_status": 404, "error": "unknown"}

        mock_client.call = mock_call

        class MockWsSocket:
            def sendall(self, data): pass
            def recv(self, bufsize): return b""
            def close(self): pass

        # WS returns confirmations for 3 chunks (id=2, 3, 4) but ZERO logs on the tested block
        mock_stream = [
            json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0xsub_h"}).encode("utf-8"),
            json.dumps({"jsonrpc": "2.0", "id": 2, "result": "0xsub_l1"}).encode("utf-8"),
            json.dumps({"jsonrpc": "2.0", "id": 3, "result": "0xsub_l2"}).encode("utf-8"),
            json.dumps({"jsonrpc": "2.0", "id": 4, "result": "0xsub_l3"}).encode("utf-8"),
        ]
        for i in range(6):
            mock_stream.append(
                json.dumps({
                    "jsonrpc": "2.0",
                    "method": "eth_subscription",
                    "params": {
                        "subscription": "0xsub_h",
                        "result": {
                            "number": hex(100 + i),
                            "hash": f"0xhash{100+i}",
                            "parentHash": f"0xhash{99+i}",
                            "timestamp": hex(1700000000 + i * 3),
                        },
                    },
                }).encode("utf-8")
            )

        frame_idx = 0
        import tools.bsc_forward_capture as bfc
        orig_read = bfc.read_ws_frame

        def mock_read_ws_frame(ss):
            nonlocal frame_idx
            if frame_idx < len(mock_stream):
                data = mock_stream[frame_idx]
                frame_idx += 1
                return 0x1, data
            raise Exception("Mock WS end of stream")

        bfc.read_ws_frame = mock_read_ws_frame
        try:
            report = run_forward_probe(
                endpoint_alias="mock-diff",
                http_url="https://mock",
                ws_url="wss://mock",
                probe_duration_sec=1,
                output_file=probe_output,
                client=mock_client,
                ws_opener=lambda url: (MockWsSocket(), b"HTTP/1.1 101\r\n\r\n"),
            )
        finally:
            bfc.read_ws_frame = orig_read

        ws_check = report["tests"]["ws_vs_http_block_check"]
        self.assertFalse(ws_check["all_diffs_zero"])
        self.assertEqual(ws_check["status"], "FAIL")
        self.assertNotEqual(report["overall_status"], "CAPABLE_FOR_FORWARD_CAPTURE")

    # 22. Requirement 1 & 4: 3 independent WS connections dispatch logs separately
    def test_three_connections_dispatch_logs_separately(self):
        """Logs from 3 separate WS connections are dispatched with correct sub_index and recorded."""
        mgr = SegmentManager(data_dir=self.data_dir, min_free_gb=1.0)
        collector = ForwardCollector(
            data_dir=self.data_dir,
            segment_manager=mgr,
            max_topics_per_sub=3,
            max_ws_connections=4,
            ws_events=[e.name for e in EVENT_TABLE],
        )
        self.assertEqual(collector.num_connections, 3)

        # Connection 0 delivers header and group 0 logs (PancakeV2_Swap)
        collector.process_header({"number": "0x100", "hash": "0xhash100", "parentHash": "0xhash99", "timestamp": hex(int(1790244000))}, source="ws")
        log_conn0 = {
            "blockNumber": "0x100",
            "topics": [EVENT_TABLE[0].topic0],
            "data": "0xconn0",
            "logIndex": "0x0",
        }
        collector.process_log(log_conn0, source="ws", sub_idx=0)

        # Connection 1 delivers group 1 logs (PancakeV4_Swap)
        log_conn1 = {
            "blockNumber": "0x100",
            "topics": [EVENT_TABLE[3].topic0],
            "data": "0xconn1",
            "logIndex": "0x1",
        }
        collector.process_log(log_conn1, source="ws", sub_idx=1)

        # Connection 2 delivers group 2 logs (Venus_LiquidateBorrow)
        log_conn2 = {
            "blockNumber": "0x100",
            "topics": [EVENT_TABLE[6].topic0],
            "data": "0xconn2",
            "logIndex": "0x2",
        }
        collector.process_log(log_conn2, source="ws", sub_idx=2)

        self.assertEqual(collector.per_sub_counts[0], 1)
        self.assertEqual(collector.per_sub_counts[1], 1)
        self.assertEqual(collector.per_sub_counts[2], 1)

        mgr.close()

        # Verify records in sealed segment
        sealed_files = list((self.data_dir / "segments").glob("*.sealed"))
        self.assertGreaterEqual(len(sealed_files), 1)
        records = []
        for sf in sealed_files:
            with gzip.open(sf, "rt", encoding="utf-8") as f:
                for line in f:
                    records.append(json.loads(line))

        log_recs = [r for r in records if r.get("record_type") == "log"]
        self.assertEqual(len(log_recs), 3)
        self.assertEqual(log_recs[0]["sub_index"], 0)
        self.assertEqual(log_recs[1]["sub_index"], 1)
        self.assertEqual(log_recs[2]["sub_index"], 2)

    # 23. Requirement 1 & 4: Any connection disconnect creates GAP with connection index in reason
    def test_any_connection_disconnect_creates_gap_with_conn_index(self):
        """When any of the 3 WS connections disconnects, interrupted block becomes GAP and reason contains conn_X."""
        tracker = BlockCoverageTracker(max_backfill_blocks=100, total_log_subscriptions=3, total_connections=3)
        tracker.on_ws_connected()
        self.assertEqual(tracker.total_connections, 3)
        self.assertEqual(len(tracker.active_connections), 3)

        # Blocks 100, 101 arrive while all 3 connections are unbroken
        tracker.on_header(100, "0xhash100")
        tracker.on_header(101, "0xhash101")
        self.assertIn(100, tracker.covered_ws_blocks)
        self.assertIn(101, tracker.covered_ws_blocks)

        # Scenario A: Connection 1 disconnects post-head
        tracker.on_connection_disconnected(1, reason="network_reset")
        self.assertNotIn(101, tracker.covered_ws_blocks)
        self.assertIn(101, tracker.gap_blocks)
        # Reason must contain connection index 'conn_1'
        reasons_101 = [g["reason"] for g in tracker.gap_intervals if g["start_block"] <= 101 <= g["end_block"]]
        self.assertTrue(any("conn_1" in r for r in reasons_101), f"Reasons: {reasons_101}")

        # Block 102 arrives while connection 1 is down
        tracker.on_header(102, "0xhash102")
        self.assertIn(102, tracker.gap_blocks)
        reasons_102 = [g["reason"] for g in tracker.gap_intervals if g["start_block"] <= 102 <= g["end_block"]]
        self.assertTrue(any("conn_1" in r for r in reasons_102), f"Reasons: {reasons_102}")

        # Connection 1 reconnects
        tracker.on_connection_connected(1)
        # Block 103 arrives: reconnection transition gap
        tracker.on_header(103, "0xhash103")
        self.assertIn(103, tracker.gap_blocks)
        reasons_103 = [g["reason"] for g in tracker.gap_intervals if g["start_block"] <= 103 <= g["end_block"]]
        self.assertTrue(any("conn_1" in r for r in reasons_103), f"Reasons: {reasons_103}")

        # Block 104 arrives: unbroken across all connections -> COVERED_WS
        tracker.on_header(104, "0xhash104")
        self.assertIn(104, tracker.covered_ws_blocks)

        # Scenario B: Connection 2 disconnects post-head
        tracker.on_connection_disconnected(2, reason="sub2_dropped")
        self.assertNotIn(104, tracker.covered_ws_blocks)
        self.assertIn(104, tracker.gap_blocks)
        reasons_104 = [g["reason"] for g in tracker.gap_intervals if g["start_block"] <= 104 <= g["end_block"]]
        self.assertTrue(any("conn_2" in r for r in reasons_104), f"Reasons: {reasons_104}")

        # Scenario C: Connection 0 disconnects
        tracker.on_connection_disconnected(0, reason="timeout")
        tracker.on_header(105, "0xhash105")
        self.assertIn(105, tracker.gap_blocks)
        reasons_105 = [g["reason"] for g in tracker.gap_intervals if g["start_block"] <= 105 <= g["end_block"]]
        self.assertTrue(any("conn_0" in r for r in reasons_105), f"Reasons: {reasons_105}")

    # 24. Requirement 1 & 4: Exceeding --max-ws-connections raises error
    def test_max_ws_connections_exceeded_raises_error(self):
        """When required connections exceed --max-ws-connections, ValueError is raised."""
        # 7 topics chunked by 1 gives 7 connections. Default max_ws_connections is 4.
        with self.assertRaises(ValueError) as ctx:
            ForwardCollector(
                data_dir=self.data_dir,
                max_topics_per_sub=1,
                max_ws_connections=4,
                ws_events=[e.name for e in EVENT_TABLE],
            )
        self.assertIn("exceeds max_ws_connections", str(ctx.exception))

        # 3 groups with max_ws_connections=2 raises ValueError
        with self.assertRaises(ValueError) as ctx2:
            ForwardCollector(
                data_dir=self.data_dir,
                max_topics_per_sub=1,
                max_ws_connections=2,
            )
        self.assertIn("exceeds max_ws_connections", str(ctx2.exception))

        # run_forward_probe also validates max_ws_connections
        with self.assertRaises(ValueError) as ctx3:
            run_forward_probe(
                max_topics_per_sub=1,
                max_ws_connections=4,
                output_file=self.reports_dir / "unused.json",
            )
        self.assertIn("exceeds max_ws_connections", str(ctx3.exception))

    # 25. Requirement 2 & 4: Probe two-mode comparison and recommended_mode calculation
    def test_probe_dual_modes_comparison_and_recommended_mode(self):
        """Probe evaluates mode (a) single conn vs mode (b) multi conn, computes diffs and recommended_mode."""
        probe_output = self.reports_dir / "test_dual_mode_probe.json"

        mock_client = ForwardRpcClient(
            audit_file=self.reports_dir / "test_audit_dual.jsonl",
            raw_dir=self.temp_path / "raw_dual",
            min_interval_sec=0.01,
        )

        checked_block_num = 104
        group0_ev = EVENT_TABLE[0]  # Group 0
        group1_ev = EVENT_TABLE[3]  # Group 1 (2nd subscription chunk)
        http_test_logs = [
            {"topics": [group0_ev.topic0], "data": "0x", "logIndex": "0x0"},
            {"topics": [group0_ev.topic0], "data": "0x", "logIndex": "0x1"},
            {"topics": [group1_ev.topic0], "data": "0x", "logIndex": "0x2"},
            {"topics": [group1_ev.topic0], "data": "0x", "logIndex": "0x3"},
            {"topics": [group1_ev.topic0], "data": "0x", "logIndex": "0x4"},
        ]

        def mock_call(endpoint_alias, url, method, params, req_id=1, timeout=10.0):
            if method == "eth_blockNumber":
                return {"ok": True, "http_status": 200, "result": hex(checked_block_num), "error": None}
            elif method == "eth_getLogs":
                return {"ok": True, "http_status": 200, "result": http_test_logs, "error": None}
            return {"ok": False, "http_status": 404, "error": "unknown"}

        mock_client.call = mock_call

        class DualMockWsSocket:
            def __init__(self, name):
                self.name = name
                self.frames = []
            def sendall(self, data): pass
            def recv(self, bufsize): return b""
            def close(self): pass

        # Prepare mock streams:
        # Mode A (Single Conn): confirms id 1, 2, 3, 4; receives 6 headers;
        # BUT only delivers Group 0 logs (2 logs). Group 1 logs are TRUNCATED (0 logs).
        sock_mode_a = DualMockWsSocket("mode_a")
        sock_mode_a.frames = [
            json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0xsub_heads_a"}).encode("utf-8"),
            json.dumps({"jsonrpc": "2.0", "id": 2, "result": "0xsub_logs_a0"}).encode("utf-8"),
            json.dumps({"jsonrpc": "2.0", "id": 3, "result": "0xsub_logs_a1"}).encode("utf-8"),
            json.dumps({"jsonrpc": "2.0", "id": 4, "result": "0xsub_logs_a2"}).encode("utf-8"),
        ]
        for b in range(100, 106):
            sock_mode_a.frames.append(
                json.dumps({
                    "jsonrpc": "2.0",
                    "method": "eth_subscription",
                    "params": {"subscription": "0xsub_heads_a", "result": {"number": hex(b), "hash": f"0xhash{b}", "parentHash": f"0xhash{b-1}", "timestamp": hex(1700000000 + b * 3)}},
                }).encode("utf-8")
            )
        # Only group 0 logs on block 104
        sock_mode_a.frames.extend([
            json.dumps({"jsonrpc": "2.0", "method": "eth_subscription", "params": {"subscription": "0xsub_logs_a0", "result": {"blockNumber": hex(checked_block_num), "topics": [group0_ev.topic0], "logIndex": "0x0"}}}).encode("utf-8"),
            json.dumps({"jsonrpc": "2.0", "method": "eth_subscription", "params": {"subscription": "0xsub_logs_a0", "result": {"blockNumber": hex(checked_block_num), "topics": [group0_ev.topic0], "logIndex": "0x1"}}}).encode("utf-8"),
        ])

        # Mode B (Multi Conn):
        # Conn 0: confirms heads + group 0 logs; delivers headers 100..105 and group 0 logs (2 logs).
        sock_mode_b_0 = DualMockWsSocket("mode_b_0")
        sock_mode_b_0.frames = [
            json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0xsub_heads_b"}).encode("utf-8"),
            json.dumps({"jsonrpc": "2.0", "id": 2, "result": "0xsub_logs_b0"}).encode("utf-8"),
        ]
        for b in range(100, 106):
            sock_mode_b_0.frames.append(
                json.dumps({
                    "jsonrpc": "2.0",
                    "method": "eth_subscription",
                    "params": {"subscription": "0xsub_heads_b", "result": {"number": hex(b), "hash": f"0xhash{b}", "parentHash": f"0xhash{b-1}", "timestamp": hex(1700000000 + b * 3)}},
                }).encode("utf-8")
            )
        sock_mode_b_0.frames.extend([
            json.dumps({"jsonrpc": "2.0", "method": "eth_subscription", "params": {"subscription": "0xsub_logs_b0", "result": {"blockNumber": hex(checked_block_num), "topics": [group0_ev.topic0], "logIndex": "0x0"}}}).encode("utf-8"),
            json.dumps({"jsonrpc": "2.0", "method": "eth_subscription", "params": {"subscription": "0xsub_logs_b0", "result": {"blockNumber": hex(checked_block_num), "topics": [group0_ev.topic0], "logIndex": "0x1"}}}).encode("utf-8"),
        ])

        # Conn 1: confirms group 1 logs; delivers group 1 logs on block 104 (3 logs).
        sock_mode_b_1 = DualMockWsSocket("mode_b_1")
        sock_mode_b_1.frames = [
            json.dumps({"jsonrpc": "2.0", "id": 3, "result": "0xsub_logs_b1"}).encode("utf-8"),
            json.dumps({"jsonrpc": "2.0", "method": "eth_subscription", "params": {"subscription": "0xsub_logs_b1", "result": {"blockNumber": hex(checked_block_num), "topics": [group1_ev.topic0], "logIndex": "0x2"}}}).encode("utf-8"),
            json.dumps({"jsonrpc": "2.0", "method": "eth_subscription", "params": {"subscription": "0xsub_logs_b1", "result": {"blockNumber": hex(checked_block_num), "topics": [group1_ev.topic0], "logIndex": "0x3"}}}).encode("utf-8"),
            json.dumps({"jsonrpc": "2.0", "method": "eth_subscription", "params": {"subscription": "0xsub_logs_b1", "result": {"blockNumber": hex(checked_block_num), "topics": [group1_ev.topic0], "logIndex": "0x4"}}}).encode("utf-8"),
        ]

        # Conn 2: confirms group 2 logs; 0 logs on block 104 (matches HTTP 0 logs).
        sock_mode_b_2 = DualMockWsSocket("mode_b_2")
        sock_mode_b_2.frames = [
            json.dumps({"jsonrpc": "2.0", "id": 4, "result": "0xsub_logs_b2"}).encode("utf-8"),
        ]

        sockets_created = []
        def mock_dual_opener(url):
            if len(sockets_created) == 0:
                s = sock_mode_a
            elif len(sockets_created) == 1:
                s = sock_mode_b_0
            elif len(sockets_created) == 2:
                s = sock_mode_b_1
            else:
                s = sock_mode_b_2
            sockets_created.append(s)
            return s, b"HTTP/1.1 101 Switching Protocols\r\n\r\n"

        import tools.bsc_forward_capture as bfc
        orig_read = bfc.read_ws_frame

        def mock_dual_read(ss):
            if hasattr(ss, "frames") and len(ss.frames) > 0:
                return 0x1, ss.frames.pop(0)
            raise Exception("Mock socket EOF")

        bfc.read_ws_frame = mock_dual_read
        try:
            report = run_forward_probe(
                endpoint_alias="mock-dual",
                http_url="https://mock",
                ws_url="wss://mock",
                probe_duration_sec=1,
                max_topics_per_sub=3,
                max_ws_connections=4,
                probe_mode="both",
                output_file=probe_output,
                client=mock_client,
                ws_opener=mock_dual_opener,
            )
        finally:
            bfc.read_ws_frame = orig_read

        # Verify probe outputs
        self.assertEqual(report["recommended_mode"], "multi_connection_independent")
        self.assertIn("diff=", report["recommendation_reason"])
        self.assertEqual(report["overall_status"], "CAPABLE_FOR_FORWARD_CAPTURE")

        comparison = report["tests"]["modes_comparison"]
        self.assertEqual(comparison["mode_a_status"], "FAIL")
        self.assertEqual(comparison["mode_a_max_abs_diff"], 3)
        self.assertFalse(comparison["mode_a_all_diffs_zero"])
        self.assertEqual(comparison["mode_b_status"], "PASS")
        self.assertEqual(comparison["mode_b_max_abs_diff"], 0)
        self.assertTrue(comparison["mode_b_all_diffs_zero"])
        self.assertEqual(comparison["diff_of_max_abs_diff"], 3)

        # Per-topic comparison
        topic_comp = comparison["per_topic_diff_comparison"]
        self.assertEqual(topic_comp[group0_ev.name]["mode_a_single_conn"]["diff"], 0)
        self.assertEqual(topic_comp[group0_ev.name]["mode_b_multi_conn"]["diff"], 0)
        self.assertEqual(topic_comp[group1_ev.name]["mode_a_single_conn"]["diff"], -3)
        self.assertEqual(topic_comp[group1_ev.name]["mode_b_multi_conn"]["diff"], 0)
        self.assertEqual(topic_comp[group1_ev.name]["abs_diff_improvement"], 3)

    # 26. Anti-Falsification Rule 1 & 2: recommended_mode reverses dynamically when empirical data reverses
    def test_probe_recommended_mode_reverses_when_data_changes(self):
        """Recommended mode reverses based on empirical measurements and is never hardcoded."""
        probe_output = self.reports_dir / "test_reverse_probe.json"

        mock_client = ForwardRpcClient(
            audit_file=self.reports_dir / "test_audit_rev.jsonl",
            raw_dir=self.temp_path / "raw_rev",
            min_interval_sec=0.01,
        )

        checked_block_num = 200
        http_test_logs = [
            {"topics": [EVENT_TABLE[0].topic0], "data": "0x", "logIndex": "0x0"},
        ]

        def mock_call(endpoint_alias, url, method, params, req_id=1, timeout=10.0):
            if method == "eth_blockNumber":
                return {"ok": True, "http_status": 200, "result": hex(checked_block_num), "error": None}
            elif method == "eth_getLogs":
                return {"ok": True, "http_status": 200, "result": http_test_logs, "error": None}
            return {"ok": False, "http_status": 404, "error": "unknown"}

        mock_client.call = mock_call

        class DualMockWsSocket:
            def __init__(self, name):
                self.name = name
                self.frames = []
            def sendall(self, data): pass
            def recv(self, bufsize): return b""
            def close(self): pass

        # REVERSE CASE: Mode A has 0 diff (passes), Mode B has diff=1 (fails)
        sock_mode_a = DualMockWsSocket("mode_a")
        sock_mode_a.frames = [
            json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0xsub_heads_a"}).encode("utf-8"),
            json.dumps({"jsonrpc": "2.0", "id": 2, "result": "0xsub_logs_a0"}).encode("utf-8"),
        ]
        for b in range(196, 202):
            sock_mode_a.frames.append(
                json.dumps({
                    "jsonrpc": "2.0",
                    "method": "eth_subscription",
                    "params": {"subscription": "0xsub_heads_a", "result": {"number": hex(b), "hash": f"0xhash{b}", "parentHash": f"0xhash{b-1}", "timestamp": hex(1700000000 + b * 3)}},
                }).encode("utf-8")
            )
        # Mode A delivers the 1 log matching HTTP
        sock_mode_a.frames.append(
            json.dumps({"jsonrpc": "2.0", "method": "eth_subscription", "params": {"subscription": "0xsub_logs_a0", "result": {"blockNumber": hex(checked_block_num), "topics": [EVENT_TABLE[0].topic0], "logIndex": "0x0"}}}).encode("utf-8")
        )

        # Mode B: Conn 0 delivers headers, but ZERO logs on block 200 (ws=0 vs http=1 -> max_abs_diff=1, status=FAIL)
        sock_mode_b_0 = DualMockWsSocket("mode_b_0")
        sock_mode_b_0.frames = [
            json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0xsub_heads_b"}).encode("utf-8"),
            json.dumps({"jsonrpc": "2.0", "id": 2, "result": "0xsub_logs_b0"}).encode("utf-8"),
        ]
        for b in range(196, 202):
            sock_mode_b_0.frames.append(
                json.dumps({
                    "jsonrpc": "2.0",
                    "method": "eth_subscription",
                    "params": {"subscription": "0xsub_heads_b", "result": {"number": hex(b), "hash": f"0xhash{b}", "parentHash": f"0xhash{b-1}", "timestamp": hex(1700000000 + b * 3)}},
                }).encode("utf-8")
            )
        sock_mode_b_1 = DualMockWsSocket("mode_b_1")
        sock_mode_b_1.frames = [json.dumps({"jsonrpc": "2.0", "id": 3, "result": "0xsub_logs_b1"}).encode("utf-8")]
        sock_mode_b_2 = DualMockWsSocket("mode_b_2")
        sock_mode_b_2.frames = [json.dumps({"jsonrpc": "2.0", "id": 4, "result": "0xsub_logs_b2"}).encode("utf-8")]

        sockets_created = []
        def mock_dual_opener(url):
            if len(sockets_created) == 0:
                s = sock_mode_a
            elif len(sockets_created) == 1:
                s = sock_mode_b_0
            elif len(sockets_created) == 2:
                s = sock_mode_b_1
            else:
                s = sock_mode_b_2
            sockets_created.append(s)
            return s, b"HTTP/1.1 101 Switching Protocols\r\n\r\n"

        import tools.bsc_forward_capture as bfc
        orig_read = bfc.read_ws_frame

        def mock_dual_read(ss):
            if hasattr(ss, "frames") and len(ss.frames) > 0:
                return 0x1, ss.frames.pop(0)
            raise Exception("Mock socket EOF")

        bfc.read_ws_frame = mock_dual_read
        try:
            report = run_forward_probe(
                endpoint_alias="mock-reverse",
                http_url="https://mock",
                ws_url="wss://mock",
                probe_duration_sec=1,
                max_topics_per_sub=3,
                max_ws_connections=4,
                probe_mode="both",
                output_file=probe_output,
                client=mock_client,
                ws_opener=mock_dual_opener,
            )
        finally:
            bfc.read_ws_frame = orig_read

        # Verified: recommendation reverses to single_connection_multi_sub without hardcoding
        self.assertEqual(report["recommended_mode"], "single_connection_multi_sub")
        self.assertEqual(report["tests"]["modes_comparison"]["mode_a_status"], "PASS")
        self.assertEqual(report["tests"]["modes_comparison"]["mode_b_status"], "FAIL")

    # =========================================================================
    # R14-BSCFWD Round 5 Tests: Hybrid Capture (WS + HTTP Address Whitelist Polling)
    # =========================================================================

    def test_r5_classification_and_configuration(self):
        """Requirement 1 & 6: Configurable WS vs HTTP classification and 1 WS connection default."""
        # Default R5: 3 WS events (1 WS conn, 1 sub of 3 topics)
        col_default = ForwardCollector(
            endpoint_alias="mock",
            http_url="https://mock",
            ws_url="wss://mock",
            data_dir=self.data_dir,
        )
        self.assertEqual(col_default.ws_events, DEFAULT_WS_EVENTS)
        self.assertEqual(col_default.http_events, DEFAULT_HTTP_EVENTS)
        self.assertEqual(col_default.num_connections, 1)
        self.assertEqual(len(col_default.subscription_groups), 1)
        self.assertEqual(len(col_default.subscription_groups[0]), 3)

        # Manifest records event classification and sources
        manifest = col_default.segment_mgr.manifest
        self.assertIn("event_classification", manifest)
        self.assertEqual(manifest["event_classification"]["ws_events"], DEFAULT_WS_EVENTS)
        self.assertEqual(manifest["event_classification"]["http_events"], DEFAULT_HTTP_EVENTS)
        self.assertEqual(manifest["event_sources"]["PancakeV2_Swap"], "ws")
        self.assertEqual(manifest["event_sources"]["PancakeV3_Swap"], "http_whitelist")

        # Custom configuration
        custom_ws = ["PancakeV2_Swap"]
        custom_http = ["UniswapV3_Swap", "PancakeV3_Swap"]
        col_custom = ForwardCollector(
            endpoint_alias="mock",
            http_url="https://mock",
            ws_url="wss://mock",
            data_dir=self.data_dir,
            ws_events=custom_ws,
            http_events=custom_http,
        )
        self.assertEqual(col_custom.ws_events, custom_ws)
        self.assertEqual(col_custom.http_events, custom_http)
        self.assertEqual(col_custom.num_connections, 1)

    def test_r5_http_polling_window_and_chunking(self):
        """Requirement 2 & 6: Polling window [last_polled+1, head-confirmations] and chunking <= 5000 blocks."""
        mock_clock = MockClock(start_time=1000.0)
        rpc_calls = []

        class PollingRpcClient(ForwardRpcClient):
            def call(self, endpoint_alias, url, method, params, req_id=1, timeout=10.0):
                rpc_calls.append({"method": method, "params": params})
                return {"ok": True, "result": []}

        client = PollingRpcClient(min_interval_sec=0.001, clock_fn=mock_clock.time, sleep_fn=mock_clock.sleep)
        mgr = SegmentManager(data_dir=self.data_dir, min_free_gb=1.0)

        # Set up a whitelist so calls proceed
        wl_file = self.temp_path / "test_wl.json"
        with open(wl_file, "w") as f:
            json.dump({"schema_version": "bsc-http-whitelist/1.0", "addresses": {"0xpool1": {"address": "0xpool1", "first_seen_block": 100, "count": 1}}}, f)

        collector = ForwardCollector(
            endpoint_alias="mock",
            http_url="https://mock",
            ws_url="wss://mock",
            data_dir=self.data_dir,
            rpc_client=client,
            segment_manager=mgr,
            whitelist_file=wl_file,
            # R18-O1: isolate from the real config/bsc_http_whitelist.toml (a
            # nonexistent path here loads as empty, see WhitelistManager.
            # _load_config) so this test's assertions on RPC-call COUNT PER
            # BLOCK-SPAN-CHUNK stay about chunking, not about how many address
            # batches the production whitelist's ~116 addresses happen to
            # split into under whatever --http-address-batch default is
            # current (8, the PublicNode-safe default, as of R18-O1).
            whitelist_config=self.temp_path / "empty_wl_config.toml",
            confirmations=3,
            clock_fn=mock_clock.time,
        )

        # Case A: Latest head is block 1000. Target confirmed is 1000 - 3 = 997.
        collector.tracker.on_header(1000, "0xhash1000")
        logs = collector.poll_http_events()
        self.assertEqual(len(rpc_calls), 1)
        p = rpc_calls[0]["params"][0]
        self.assertEqual(int(p["fromBlock"], 16), 997)
        self.assertEqual(int(p["toBlock"], 16), 997)
        self.assertEqual(collector.last_http_polled_block, 997)

        # Case B: Head advances to block 7000. Target confirmed is 6997.
        # Window is [998, 6997] -> span 6000 blocks > 5000 max span.
        # Should chunk into [998, 5997] (5000 blocks) and [5998, 6997] (1000 blocks).
        rpc_calls.clear()
        collector.tracker.on_header(7000, "0xhash7000")
        collector.poll_http_events()
        self.assertEqual(len(rpc_calls), 2)
        p1 = rpc_calls[0]["params"][0]
        p2 = rpc_calls[1]["params"][0]
        self.assertEqual(int(p1["fromBlock"], 16), 998)
        self.assertEqual(int(p1["toBlock"], 16), 5997)
        self.assertEqual(int(p2["fromBlock"], 16), 5998)
        self.assertEqual(int(p2["toBlock"], 16), 6997)
        self.assertEqual(collector.last_http_polled_block, 6997)

        # Case C: No new confirmed blocks (from_block > to_block) -> 0 RPC calls
        rpc_calls.clear()
        collector.poll_http_events()
        self.assertEqual(len(rpc_calls), 0)

    def test_r5_http_address_batching(self):
        """Requirement 2 & 6: Address list batching <= --http-address-batch (default 200)."""
        mock_clock = MockClock(start_time=1000.0)
        rpc_calls = []

        class BatchRpcClient(ForwardRpcClient):
            def call(self, endpoint_alias, url, method, params, req_id=1, timeout=10.0):
                rpc_calls.append({"method": method, "params": params})
                return {"ok": True, "result": []}

        client = BatchRpcClient(min_interval_sec=0.001, clock_fn=mock_clock.time, sleep_fn=mock_clock.sleep)
        mgr = SegmentManager(data_dir=self.data_dir, min_free_gb=1.0)

        # Populate whitelist with 450 addresses
        wl_file = self.temp_path / "test_wl_batch.json"
        addrs = {f"0xaddr_{i:04d}": {"address": f"0xaddr_{i:04d}", "first_seen_block": 100, "count": 1} for i in range(450)}
        with open(wl_file, "w") as f:
            json.dump({"schema_version": "bsc-http-whitelist/1.0", "addresses": addrs}, f)

        collector = ForwardCollector(
            endpoint_alias="mock",
            http_url="https://mock",
            ws_url="wss://mock",
            data_dir=self.data_dir,
            rpc_client=client,
            segment_manager=mgr,
            whitelist_file=wl_file,
            # Isolate from the repo's real config/bsc_http_whitelist.toml (which may
            # legitimately hold real addresses): point at a nonexistent path so
            # WhitelistManager sees zero static/singleton addresses from config.
            whitelist_config=self.temp_path / "isolated_empty_whitelist_config.toml",
            http_address_batch=200,
            confirmations=3,
            clock_fn=mock_clock.time,
        )

        collector.tracker.on_header(1000, "0xhash1000")
        collector.poll_http_events()

        # 450 addresses with batch size 200 -> 3 batches: 200, 200, 50
        self.assertEqual(len(rpc_calls), 3)
        self.assertEqual(len(rpc_calls[0]["params"][0]["address"]), 200)
        self.assertEqual(len(rpc_calls[1]["params"][0]["address"]), 200)
        self.assertEqual(len(rpc_calls[2]["params"][0]["address"]), 50)

    def test_r5_dynamic_discovery_and_persistence(self):
        """Requirement 3 & 6: Dynamic discovery of new emitting addresses and atomic persistence to json."""
        mock_clock = MockClock(start_time=1000.0)
        topic_v3 = EVENT_TABLE[3].topic0  # PancakeV3_Swap
        mock_logs = [
            {"address": "0xnew_pool_a", "topics": [topic_v3], "blockNumber": hex(5000), "data": "0x", "logIndex": "0x0"},
            {"address": "0xnew_pool_b", "topics": [topic_v3], "blockNumber": hex(5000), "data": "0x", "logIndex": "0x1"},
        ]

        class DiscoveryRpcClient(ForwardRpcClient):
            def call(self, endpoint_alias, url, method, params, req_id=1, timeout=10.0):
                return {"ok": True, "result": mock_logs}

        client = DiscoveryRpcClient(min_interval_sec=0.001, clock_fn=mock_clock.time, sleep_fn=mock_clock.sleep)
        mgr = SegmentManager(data_dir=self.data_dir, min_free_gb=1.0)
        wl_file = self.temp_path / "test_discovery.json"

        collector = ForwardCollector(
            endpoint_alias="mock",
            http_url="https://mock",
            ws_url="wss://mock",
            data_dir=self.data_dir,
            rpc_client=client,
            segment_manager=mgr,
            whitelist_file=wl_file,
            # Isolate from the repo's real config/bsc_http_whitelist.toml (which may
            # legitimately hold real addresses): point at a nonexistent path so
            # WhitelistManager sees zero static/singleton addresses from config.
            whitelist_config=self.temp_path / "isolated_empty_whitelist_config.toml",
            confirmations=3,
            clock_fn=mock_clock.time,
        )

        collector.tracker.on_header(5003, "0xhash5003")  # Target confirmed = 5000
        recall_res = collector.discover_addresses()

        self.assertIsNotNone(recall_res)
        self.assertTrue(wl_file.exists())

        with open(wl_file, "r") as f:
            data = json.load(f)

        self.assertEqual(data["total_addresses"], 2)
        self.assertIn("0xnew_pool_a", data["addresses"])
        self.assertIn("0xnew_pool_b", data["addresses"])
        self.assertEqual(data["addresses"]["0xnew_pool_a"]["first_seen_block"], 5000)
        self.assertEqual(data["addresses"]["0xnew_pool_a"]["count"], 1)

    def test_r5_whitelist_recall_calculation(self):
        """Requirement 4 & 6: whitelist_recall calculation under normal and Anti-Falsification Rule 3 degenerate cases."""
        mock_clock = MockClock(start_time=1000.0)
        topic_v3 = EVENT_TABLE[3].topic0

        class DynamicRecallRpcClient(ForwardRpcClient):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.return_logs = []

            def call(self, endpoint_alias, url, method, params, req_id=1, timeout=10.0):
                return {"ok": True, "result": self.return_logs}

        client = DynamicRecallRpcClient(min_interval_sec=0.001, clock_fn=mock_clock.time, sleep_fn=mock_clock.sleep)
        mgr = SegmentManager(data_dir=self.data_dir, min_free_gb=1.0)
        wl_file = self.temp_path / "test_recall.json"

        # Prepopulate with 2 known addresses
        with open(wl_file, "w") as f:
            json.dump({
                "schema_version": "bsc-http-whitelist/1.0",
                "addresses": {
                    "0xknown_1": {"address": "0xknown_1", "first_seen_block": 100, "count": 1},
                    "0xknown_2": {"address": "0xknown_2", "first_seen_block": 100, "count": 1},
                },
            }, f)

        collector = ForwardCollector(
            endpoint_alias="mock",
            http_url="https://mock",
            ws_url="wss://mock",
            data_dir=self.data_dir,
            rpc_client=client,
            segment_manager=mgr,
            whitelist_file=wl_file,
            confirmations=3,
            clock_fn=mock_clock.time,
        )

        # Scenario A (Normal): 4 logs on block 6000. 2 from known whitelist, 2 from unknown
        client.return_logs = [
            {"address": "0xknown_1", "topics": [topic_v3], "blockNumber": hex(6000), "data": "0x", "logIndex": "0x0"},
            {"address": "0xknown_2", "topics": [topic_v3], "blockNumber": hex(6000), "data": "0x", "logIndex": "0x1"},
            {"address": "0xunknown_3", "topics": [topic_v3], "blockNumber": hex(6000), "data": "0x", "logIndex": "0x2"},
            {"address": "0xunknown_4", "topics": [topic_v3], "blockNumber": hex(6000), "data": "0x", "logIndex": "0x3"},
        ]
        collector.tracker.on_header(6003, "0xhash6003")
        rec_normal = collector.discover_addresses()

        self.assertEqual(rec_normal["status"], "NORMAL")
        self.assertEqual(rec_normal["wildcard_logs_count"], 4)
        self.assertEqual(rec_normal["whitelist_logs_count"], 2)
        self.assertEqual(rec_normal["whitelist_recall"], 0.5)
        self.assertEqual(rec_normal["diff_from_perfect"], -0.5)

        # Scenario B (Rule 3 Degenerate): 0 logs on block 7000
        client.return_logs = []
        collector.tracker.on_header(7003, "0xhash7003")
        rec_degen = collector.discover_addresses()

        self.assertEqual(rec_degen["status"], "DEGENERATE")
        self.assertIsNone(rec_degen["whitelist_recall"])
        self.assertEqual(rec_degen["wildcard_logs_count"], 0)
        self.assertIn("DEGENERATE per Anti-Falsification Rule 3", rec_degen["summary"])

    def test_r5_rate_limiting_shared_between_backfill_poll_and_discovery(self):
        """Requirement 2 & 6: Shared rate limiter enforces <= 0.2 req/s across backfill, polling, and discovery."""
        mock_clock = MockClock(start_time=1000.0)

        class SharedRpcClient(ForwardRpcClient):
            def call(self, endpoint_alias, url, method, params, req_id=1, timeout=10.0):
                return super().call(endpoint_alias, url, method, params, req_id, timeout)

            def _execute_http(self, url, payload, headers, timeout):
                # Return dummy response without network
                return 200, json.dumps({"jsonrpc": "2.0", "id": 1, "result": []}).encode("utf-8")

        client = SharedRpcClient(
            audit_file=self.temp_path / "audit.jsonl",
            raw_dir=self.temp_path / "raw",
            min_interval_sec=5.0,  # <= 0.2 req/s
            clock_fn=mock_clock.time,
            sleep_fn=mock_clock.sleep,
        )
        mgr = SegmentManager(data_dir=self.data_dir, min_free_gb=1.0)
        wl_file = self.temp_path / "test_shared_rl.json"
        with open(wl_file, "w") as f:
            json.dump({"schema_version": "bsc-http-whitelist/1.0", "addresses": {"0xpool1": {"address": "0xpool1", "first_seen_block": 100, "count": 1}}}, f)

        collector = ForwardCollector(
            endpoint_alias="mock",
            http_url="https://mock",
            ws_url="wss://mock",
            data_dir=self.data_dir,
            rpc_client=client,
            segment_manager=mgr,
            whitelist_file=wl_file,
            # R18-O1: isolate from the real config/bsc_http_whitelist.toml, as
            # in test_r5_http_polling_window_and_chunking above -- this test's
            # single dynamic address must stay the only address in play so
            # "1 poll = 1 request" continues to hold regardless of
            # --http-address-batch's current default.
            whitelist_config=self.temp_path / "empty_wl_config.toml",
            confirmations=3,
            clock_fn=mock_clock.time,
        )

        collector.tracker.on_header(1000, "0xhash1000")

        # Call 1: discover_addresses
        collector.discover_addresses()
        self.assertEqual(client.total_requests, 1)

        # Call 2: poll_http_events (must sleep 5.0s)
        collector.poll_http_events()
        self.assertEqual(client.total_requests, 2)
        self.assertGreaterEqual(len(mock_clock.sleep_history), 1)
        self.assertAlmostEqual(mock_clock.sleep_history[0], 5.0, places=2)

    def test_r5_coverage_accounting_and_scope_notice(self):
        """Requirement 4 & 6: Separate HTTP coverage accounting with scope notice and empty event tracking."""
        mock_clock = MockClock(start_time=1000.0)

        class EmptyWlRpcClient(ForwardRpcClient):
            def call(self, endpoint_alias, url, method, params, req_id=1, timeout=10.0):
                return {"ok": True, "result": []}

        client = EmptyWlRpcClient(min_interval_sec=0.001, clock_fn=mock_clock.time, sleep_fn=mock_clock.sleep)
        mgr = SegmentManager(data_dir=self.data_dir, min_free_gb=1.0)
        empty_wl_file = self.temp_path / "empty_wl.json"
        with open(empty_wl_file, "w") as f:
            json.dump({"schema_version": "bsc-http-whitelist/1.0", "addresses": {}}, f)

        status_file = self.reports_dir / "test_r5_status.json"
        collector = ForwardCollector(
            endpoint_alias="mock",
            http_url="https://mock",
            ws_url="wss://mock",
            data_dir=self.data_dir,
            status_file=status_file,
            rpc_client=client,
            segment_manager=mgr,
            whitelist_file=empty_wl_file,
            # Isolate from the repo's real config/bsc_http_whitelist.toml (which may
            # legitimately hold real addresses): point at a nonexistent path so
            # WhitelistManager sees zero static/singleton addresses from config.
            whitelist_config=self.temp_path / "isolated_empty_whitelist_config.toml",
            confirmations=3,
            clock_fn=mock_clock.time,
        )

        collector.tracker.on_header(2000, "0xhash2000")
        collector.poll_http_events()
        collector.write_status()

        self.assertTrue(status_file.exists())
        with open(status_file, "r") as f:
            status_data = json.load(f)

        self.assertIn("http_coverage", status_data)
        http_cov = status_data["http_coverage"]
        self.assertEqual(
            http_cov["coverage_scope_notice"],
            "HTTP 类仅覆盖白名单地址，白名单外的池不在覆盖内",
        )
        self.assertEqual(http_cov["whitelist_size"], 0)
        self.assertEqual(http_cov["last_polled_block"], 1997)
        # Empty whitelist was tracked for each HTTP event
        for ev in DEFAULT_HTTP_EVENTS:
            self.assertGreaterEqual(http_cov["whitelist_empty_events"][ev], 1)

    # --- R14-BSCERR: HTTP poll error visibility, batch-size auto-halving ---

    def test_r14_bscerr_403_batch_halving_failed_round_and_recovery(self):
        """
        Reproduces the exact publicnode failure mode from the R14-BSCERR
        background: eth_getLogs returns HTTP 403 for an address array >= 10.
        Before this fix, poll_http_events swallowed the failure in a bare
        `except Exception: pass` and record_http_poll recorded the round as
        if it had genuinely found 0 logs, with no error/http_status anywhere.
        This test asserts the round is instead recorded as failed (not
        silently empty), that the batch size is automatically halved and the
        SAME batch is retried (not skipped), that all retries go through the
        shared GlobalRateLimiter (so batch-halving can never itself push the
        request rate above the configured cap), and that a failed round's
        blocks are excluded from http_covered_blocks while a subsequent
        successful round (at the now-smaller batch size) IS counted.
        """
        mock_clock = MockClock(start_time=1000.0)
        rate_limiter = GlobalRateLimiter(max_rate_per_sec=0.2, clock_fn=mock_clock.time, sleep_fn=mock_clock.sleep)

        class Http403WhenLargeBatchClient(ForwardRpcClient):
            """Mimics publicnode: 403 for eth_getLogs address arrays >= 10."""

            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.batch_sizes_seen = []

            def call(self, endpoint_alias, url, method, params, req_id=1, timeout=10.0):
                # Mirrors ForwardRpcClient._wait_for_rate_limit's real behavior
                # (see test_bsc_watchdog.py::test_http_client_and_ws_connects_draw_from_the_same_limiter
                # for the proof that the REAL implementation does this on every
                # .call()): every attempt, including retries after a 403,
                # must draw one token from the shared global limiter.
                if self.global_limiter is not None:
                    self.global_limiter.acquire()
                addr = params[0].get("address", [])
                self.batch_sizes_seen.append(len(addr))
                if len(addr) >= 10:
                    return {
                        "ok": False,
                        "http_status": 403,
                        "error": {"code": 403, "message": "Forbidden: address batch too large"},
                    }
                return {"ok": True, "http_status": 200, "result": []}

        client = Http403WhenLargeBatchClient(
            min_interval_sec=0.001, clock_fn=mock_clock.time, sleep_fn=mock_clock.sleep,
            global_limiter=rate_limiter,
        )
        mgr = SegmentManager(data_dir=self.data_dir, min_free_gb=1.0)

        wl_file = self.temp_path / "test_403_wl.json"
        addrs = {
            f"0xaddr403_{i:02d}": {"address": f"0xaddr403_{i:02d}", "first_seen_block": 100, "count": 1}
            for i in range(12)
        }
        with open(wl_file, "w") as f:
            json.dump({"schema_version": "bsc-http-whitelist/1.0", "addresses": addrs}, f)

        status_file = self.reports_dir / "test_403_status.json"
        collector = ForwardCollector(
            endpoint_alias="mock",
            http_url="https://mock",
            ws_url="wss://mock",
            data_dir=self.data_dir,
            status_file=status_file,
            rpc_client=client,
            segment_manager=mgr,
            whitelist_file=wl_file,
            # Isolate from the repo's real config/bsc_http_whitelist.toml (see
            # commit 593a03c): point at a nonexistent path.
            whitelist_config=self.temp_path / "isolated_empty_whitelist_config.toml",
            http_address_batch=12,
            confirmations=3,
            clock_fn=mock_clock.time,
            sleep_fn=mock_clock.sleep,
            rate_limiter=rate_limiter,
        )

        # Round 1: 12 addresses in one batch (>= 10) -> 403 -> halve to 6 ->
        # retry as two 6-address sub-batches (< 10) -> both succeed.
        collector.tracker.on_header(1000, "0xhash1000")
        collector.poll_http_events()

        self.assertEqual(client.batch_sizes_seen, [12, 6, 6])
        self.assertEqual(collector.effective_http_address_batch, 6)
        self.assertLessEqual(collector.effective_http_address_batch, 9)
        self.assertEqual(len(collector.batch_adjustment_events), 1)
        adj = collector.batch_adjustment_events[0]
        self.assertEqual(adj["reason"], "http_403")
        self.assertEqual(adj["old_batch_size"], 12)
        self.assertEqual(adj["new_batch_size"], 6)

        # Every attempt (initial + both retries) drew from the SAME global
        # token bucket -- proves retries cannot bypass the rate limiter.
        self.assertEqual(rate_limiter.total_acquires, 3)

        round1 = collector.tracker.recent_http_polls[-1]
        self.assertTrue(round1["is_error"])
        self.assertEqual(round1["failed_batches"], 1)
        self.assertEqual(round1["ok_batches"], 2)
        self.assertEqual(len(round1["error_samples"]), 1)
        self.assertEqual(round1["error_samples"][0]["http_status"], 403)

        # The failed round's block(s) must NOT be counted as covered.
        self.assertEqual(collector.tracker.get_http_coverage_summary()["total_http_covered_blocks"], 0)

        # Round 2: head advances; addr_batches now split at the already-
        # shrunk effective size (6 < 10) from the start -> no more 403s ->
        # round succeeds outright and IS counted as covered.
        collector.tracker.on_header(1010, "0xhash1010")
        client.batch_sizes_seen.clear()
        collector.poll_http_events()

        self.assertEqual(client.batch_sizes_seen, [6, 6])
        round2 = collector.tracker.recent_http_polls[-1]
        self.assertFalse(round2["is_error"])
        self.assertEqual(round2["failed_batches"], 0)
        self.assertEqual(round2["ok_batches"], 2)
        covered_after = collector.tracker.get_http_coverage_summary()["total_http_covered_blocks"]
        self.assertEqual(covered_after, round2["span"])

        # Status file surfaces the same facts for the external watchdog.
        collector.write_status()
        with open(status_file) as f:
            status = json.load(f)
        self.assertEqual(status["effective_http_address_batch"], 6)
        self.assertEqual(len(status["http_batch_adjustment_events"]), 1)
        self.assertTrue(status["http_coverage"]["recent_polls"][-2]["is_error"])
        self.assertFalse(status["http_coverage"]["recent_polls"][-1]["is_error"])

    def test_r14_bscerr_watchdog_warns_when_http_polls_mostly_fail(self):
        """
        End-to-end tie between poll_http_events's failure recording and the
        external watchdog's http_poll_errors gate: a collector whose HTTP
        polls keep failing (batch already at floor size 1, endpoint still
        403s -- e.g. banned/misconfigured) writes a status file whose
        http_coverage.recent_polls the external watchdog reads and WARNs on.
        """
        from tools.bsc_capture_watchdog import evaluate as watchdog_evaluate
        from datetime import datetime, timezone

        mock_clock = MockClock(start_time=1000.0)
        rate_limiter = GlobalRateLimiter(max_rate_per_sec=0.2, clock_fn=mock_clock.time, sleep_fn=mock_clock.sleep)

        class AlwaysForbiddenClient(ForwardRpcClient):
            def call(self, endpoint_alias, url, method, params, req_id=1, timeout=10.0):
                return {"ok": False, "http_status": 403, "error": {"code": 403, "message": "Forbidden"}}

        client = AlwaysForbiddenClient(
            min_interval_sec=0.001, clock_fn=mock_clock.time, sleep_fn=mock_clock.sleep,
            global_limiter=rate_limiter,
        )
        mgr = SegmentManager(data_dir=self.data_dir, min_free_gb=1.0)
        wl_file = self.temp_path / "test_alwaysforbidden_wl.json"
        with open(wl_file, "w") as f:
            json.dump(
                {"schema_version": "bsc-http-whitelist/1.0",
                 "addresses": {"0xsolo": {"address": "0xsolo", "first_seen_block": 100, "count": 1}}},
                f,
            )

        status_file = self.reports_dir / "test_alwaysforbidden_status.json"
        collector = ForwardCollector(
            endpoint_alias="mock",
            http_url="https://mock",
            ws_url="wss://mock",
            data_dir=self.data_dir,
            status_file=status_file,
            rpc_client=client,
            segment_manager=mgr,
            whitelist_file=wl_file,
            whitelist_config=self.temp_path / "isolated_empty_whitelist_config.toml",
            http_address_batch=1,
            confirmations=3,
            clock_fn=mock_clock.time,
            sleep_fn=mock_clock.sleep,
            rate_limiter=rate_limiter,
        )

        head = 1000
        collector.tracker.on_header(head, f"0xhash{head}")
        for _ in range(4):
            collector.poll_http_events()
            head += 1
            collector.tracker.on_header(head, f"0xhash{head}")

        # Single-address batch (size 1) can't be halved further (floor is 1),
        # so every round is recorded as failed with no infinite loop.
        self.assertEqual(len(collector.tracker.recent_http_polls), 4)
        self.assertTrue(all(p["is_error"] for p in collector.tracker.recent_http_polls))

        collector.write_status()
        with open(status_file) as f:
            status = json.load(f)

        result = watchdog_evaluate(
            status,
            datetime.now(timezone.utc),
            stale_heartbeat_sec=180.0,
            stale_head_sec=120.0,
            reconnect_storm_per_min=10.0,
        )
        chk = result["checks"]["http_poll_errors"]
        self.assertEqual(chk["status"], "WARN")
        self.assertEqual(chk["failed_polls"], chk["total_polls"])
        self.assertIn("http_poll_errors", result["reasons"])
        self.assertEqual(result["overall"], "WARN")


if __name__ == "__main__":
    unittest.main()
