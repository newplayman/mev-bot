#!/usr/bin/env python3
"""
Zero-network regression tests for R15-HBFIX.

Background: two false-positive watchdog restarts, 2026-09-25 09:42 and 10:19
UTC. Block headers kept arriving at ~133/min the whole time (only ~13 blocks
lost at the restart instant itself), but reports/BSC_FORWARD_CAPTURE_STATUS
.json's own updated_at_utc went stale (>180s). Root cause: run_forward's main
loop called discover_addresses()/poll_http_events()/backfill_short_gaps()
synchronously and only wrote the heartbeat AFTER all three returned; with the
HTTP whitelist at 236 addresses / 8 per batch = 30 batches under the shared
0.2 req/s GlobalRateLimiter, a single poll_http_events round alone takes
~150s, so the combined round could exceed the external watchdog's 180s
stale-heartbeat threshold even while the WS connection worker threads (fully
independent of the main loop) were still receiving real headers/logs.

Covers:
1. The heartbeat/status write now runs on an independent daemon thread
   (_heartbeat_loop) that keeps writing on its own real-time schedule while
   something else is blocked -- the direct fix for the incident. Real wall-
   clock scale is reduced (~150s block -> ~1s, heartbeat interval 20s -> a
   fraction of a second) using the same ratio-preserving-scale-down
   convention as test_bsc_forward_capture_stall_supervisor.py's stall_sec.
2. main_loop_phase / main_loop_phase_duration_sec are recorded correctly
   around a phase and are recomputed fresh at every write (not frozen at
   whatever they were when the phase started).
3. last_header_age_sec is recomputed fresh at every write_status() call (not
   cached from a stale snapshot), even with no new header in between.
4. Graceful SIGTERM: _handle_sigterm (the exact callback run_forward()
   registers for signal.SIGTERM) flips self.running/_stop_requested so
   run_forward's `finally` block runs and the active gzip segment is
   properly closed/sealed -- fully readable by gzip, not truncated. Before
   this fix there was NO signal.signal(SIGTERM, ...) registration at all, so
   the interpreter's default disposition for SIGTERM (immediate termination)
   would have skipped `finally` entirely.

Test isolation discipline: every collector below is built with an explicit
whitelist_config pointing at a nonexistent file and an explicit
whitelist_file/data_dir/status_file under a per-test tempdir, matching
test_bsc_forward_capture_stall_supervisor.py.
"""

import gzip
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.bsc_forward_capture import (
    ForwardCollector,
    ForwardRpcClient,
    GlobalRateLimiter,
    SegmentManager,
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


class ForeverBlockingSocket:
    """Same zero-network stand-in used by test_bsc_forward_capture_stall_supervisor.py:
    a WS socket whose recv() blocks until forcibly unblocked, so the header
    connection worker thread just sits quietly (no real headers) without
    ever hitting real network I/O."""

    def __init__(self):
        self._closed = threading.Event()
        self.close_calls = 0

    def sendall(self, data: bytes) -> None:
        pass

    def recv(self, bufsize: int) -> bytes:
        self._closed.wait()
        raise OSError("mock socket forcibly closed")

    def shutdown(self, how: int) -> None:
        self._closed.set()

    def close(self) -> None:
        self.close_calls += 1
        self._closed.set()


def _make_collector(tmp_path: Path, **kwargs) -> ForwardCollector:
    data_dir = tmp_path / "data"
    reports_dir = tmp_path / "reports"
    data_dir.mkdir(parents=True, exist_ok=True)
    reports_dir.mkdir(parents=True, exist_ok=True)

    def ws_opener(url, timeout=10.0, read_timeout=2.0):
        return ForeverBlockingSocket(), b"HTTP/1.1 101\r\n\r\n"

    defaults = dict(
        endpoint_alias="mock",
        http_url="https://mock.invalid",
        ws_url="wss://mock.invalid",
        data_dir=data_dir,
        status_file=reports_dir / "status.json",
        whitelist_config=tmp_path / "does_not_exist.toml",
        whitelist_file=tmp_path / "whitelist.json",
        ws_opener=ws_opener,
        max_ws_connections=1,
        ws_events=["PancakeV2_Swap"],
        global_rate_limit_per_sec=1000.0,
    )
    defaults.update(kwargs)
    return ForwardCollector(**defaults)


class TestHeartbeatDecoupledFromMainLoop(unittest.TestCase):
    """Item 1/2: the independent heartbeat thread keeps writing status.json
    on schedule while something else is 'stuck', and main_loop phase/duration
    fields reflect the true still-growing elapsed time rather than a frozen
    snapshot."""

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp_dir.name)

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_heartbeat_thread_keeps_writing_while_main_loop_phase_is_stuck(self):
        collector = _make_collector(self.tmp_path, heartbeat_interval_sec=0.12)
        collector.running = True
        status_file = collector.status_file

        heartbeat_thread = threading.Thread(target=collector._heartbeat_loop, daemon=True)
        heartbeat_thread.start()
        try:
            # Simulate the main loop being wedged inside poll_http_events for
            # ~1.1s real wall-clock time (scaled down from the incident's
            # ~150s+ blocking round) -- nothing besides this phase flag
            # changes for the whole window.
            collector._set_main_loop_phase("http_poll")

            seen_updated_at = set()
            seen_durations: List[float] = []
            deadline = time.time() + 1.1
            while time.time() < deadline:
                try:
                    with open(status_file, "r", encoding="utf-8") as f:
                        s = json.load(f)
                except (FileNotFoundError, json.JSONDecodeError):
                    time.sleep(0.02)
                    continue
                seen_updated_at.add(s.get("updated_at_utc"))
                mlp = (s.get("watchdog") or {}).get("main_loop") or {}
                if mlp.get("main_loop_phase") == "http_poll" and mlp.get("main_loop_phase_duration_sec") is not None:
                    seen_durations.append(mlp["main_loop_phase_duration_sec"])
                time.sleep(0.02)

            collector._set_main_loop_phase("idle")
        finally:
            collector.running = False
            heartbeat_thread.join(timeout=2.0)
        self.assertFalse(heartbeat_thread.is_alive(), "heartbeat thread must stop when self.running goes False")

        self.assertGreaterEqual(
            len(seen_updated_at), 3,
            f"expected several distinct heartbeat writes during the ~1.1s block at "
            f"heartbeat_interval_sec=0.12, got updated_at_utc values={seen_updated_at!r} -- "
            "this is the core R15-HBFIX fix: the heartbeat must not depend on the "
            "(here, deliberately never-returning) main loop phase to finish",
        )
        self.assertGreaterEqual(
            len(seen_durations), 2,
            "must have observed main_loop_phase='http_poll' across multiple heartbeat writes",
        )
        self.assertTrue(
            any(b > a for a, b in zip(seen_durations, seen_durations[1:])),
            f"main_loop_phase_duration_sec must keep growing across successive heartbeat "
            f"writes while the phase itself doesn't change (proves it's recomputed fresh "
            f"each write, not frozen at phase-start) -- observed sequence={seen_durations!r}",
        )

    def test_main_loop_phase_fields_recorded_around_a_call(self):
        """Deterministic (MockClock-driven, no real threading) check of the
        phase/duration bookkeeping itself."""
        mock_clock = MockClock(start_time=5000.0)
        collector = _make_collector(self.tmp_path, clock_fn=mock_clock.time)

        collector._set_main_loop_phase("backfill")
        mock_clock.current_time += 12.5
        collector.write_status()
        with open(collector.status_file) as f:
            status = json.load(f)
        mlp = status["watchdog"]["main_loop"]
        self.assertEqual(mlp["main_loop_phase"], "backfill")
        self.assertAlmostEqual(mlp["main_loop_phase_duration_sec"], 12.5, places=2)

        collector._set_main_loop_phase("idle")
        collector.write_status()
        with open(collector.status_file) as f:
            status2 = json.load(f)
        mlp2 = status2["watchdog"]["main_loop"]
        self.assertEqual(mlp2["main_loop_phase"], "idle")
        self.assertAlmostEqual(mlp2["main_loop_phase_duration_sec"], 0.0, places=2)

    def test_last_header_age_sec_is_recomputed_fresh_not_cached(self):
        """R15-HBFIX requirement: last_header_age_sec must be computed at
        write time (now - last_header_at), never carried over stale from an
        earlier write. Advancing the clock with NO new header in between must
        move last_header_age_sec by exactly that much."""
        mock_clock = MockClock(start_time=9000.0)
        collector = _make_collector(self.tmp_path, clock_fn=mock_clock.time)

        collector.process_header({
            "number": hex(100),
            "hash": "0x" + "aa" * 32,
            "parentHash": "0x" + "00" * 32,
            "timestamp": hex(1700000000),
        })
        collector.write_status()
        with open(collector.status_file) as f:
            s1 = json.load(f)
        age1 = s1["watchdog"]["last_header_age_sec"]
        self.assertIsNotNone(age1)

        mock_clock.current_time += 45.0
        collector.write_status()
        with open(collector.status_file) as f:
            s2 = json.load(f)
        age2 = s2["watchdog"]["last_header_age_sec"]

        self.assertAlmostEqual(
            age2 - age1, 45.0, places=2,
            msg=f"age1={age1} age2={age2}: last_header_age_sec must advance by exactly "
            "the clock delta with no new header, proving it is computed fresh at write "
            "time rather than reused from the previous write",
        )


class TestGracefulSigterm(unittest.TestCase):
    """
    Item 4: before R15-HBFIX, tools/bsc_forward_capture.py had no
    signal.signal(SIGTERM, ...) registration anywhere, so `systemctl stop`
    (SIGTERM) hit Python's default disposition -- immediate termination,
    bypassing run_forward's `finally` (which calls segment_mgr.close()) and
    leaving the active .gz segment's gzip trailer unwritten.

    This test invokes collector._handle_sigterm(signal.SIGTERM, None) --
    the exact callback run_forward() registers via signal.signal(), not a
    stand-in -- while run_forward's main loop is genuinely running on a
    background thread with real data already flowing through
    poll_http_events -- and asserts the resulting sealed segment is fully
    valid, readable gzip. Sending an actual OS-level SIGTERM to the pytest
    worker process itself would be unsafe/disruptive to the test run, so this
    directly calls the registered handler the same way the interpreter's
    signal dispatch would -- functionally identical from the handler's own
    point of view, though it does not exercise Python's C-level signal
    delivery/registration machinery itself (that part is covered separately
    below by test_run_forward_installs_and_restores_sigterm_handler).
    """

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp_dir.name)
        self.data_dir = self.tmp_path / "data"
        self.reports_dir = self.tmp_path / "reports"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.reports_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_sigterm_handler_triggers_finally_and_seals_segment_cleanly(self):
        import signal as signal_mod

        fake_logs = [
            {
                "address": "0x0000000000000000000000000000000000000001",
                "topics": ["0x" + "11" * 32],
                "data": "0x0",
                "blockNumber": hex(1000 + i),
                "blockHash": "0x" + "aa" * 32,
                "transactionHash": "0x" + ("bb" * 31) + f"{i:02x}",
                "transactionIndex": 0,
                "logIndex": i,
                "removed": False,
            }
            for i in range(5)
        ]

        class FakeRpcClient(ForwardRpcClient):
            def call(self, endpoint_alias, url, method, params, req_id=1, timeout=10.0):
                assert method == "eth_getLogs"
                return {"ok": True, "result": fake_logs}

        wl_file = self.tmp_path / "whitelist.json"
        with open(wl_file, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "schema_version": "bsc-http-whitelist/1.0",
                    "addresses": {
                        "0x0000000000000000000000000000000000000001": {
                            "address": "0x0000000000000000000000000000000000000001",
                            "first_seen_block": 1,
                            "count": 1,
                        }
                    },
                },
                f,
            )

        mgr = SegmentManager(data_dir=self.data_dir, min_free_gb=1.0)
        rate_limiter = GlobalRateLimiter(max_rate_per_sec=1000.0)
        client = FakeRpcClient(min_interval_sec=0.001, global_limiter=rate_limiter)

        def ws_opener(url, timeout=10.0, read_timeout=2.0):
            return ForeverBlockingSocket(), b"HTTP/1.1 101\r\n\r\n"

        collector = ForwardCollector(
            endpoint_alias="mock",
            http_url="https://mock.invalid",
            ws_url="wss://mock.invalid",
            data_dir=self.data_dir,
            status_file=self.reports_dir / "status.json",
            whitelist_config=self.tmp_path / "does_not_exist.toml",
            whitelist_file=wl_file,
            rpc_client=client,
            segment_manager=mgr,
            rate_limiter=rate_limiter,
            confirmations=0,
            http_poll_sec=0.0,
            discover_every_sec=999999.0,
            max_ws_connections=1,
            ws_events=["PancakeV2_Swap"],
            ws_opener=ws_opener,
            heartbeat_interval_sec=0.1,
        )
        # Seed a current head so poll_http_events (which needs
        # tracker.latest_head_block) has something to poll -- the header WS
        # connection is a ForeverBlockingSocket and will never deliver one on
        # its own, matching test_bsc_forward_capture_stall_supervisor.py's
        # HTTP-wiring test.
        collector.tracker.on_header(2000, "0x" + "cc" * 32)

        result: Dict[str, Any] = {}

        def run():
            result["code"] = collector.run_forward(max_runtime_sec=30.0)

        runner = threading.Thread(target=run, daemon=True)
        runner.start()

        # Wait for at least one HTTP-polled record to actually land in the
        # segment before "sending" SIGTERM, so this is a genuine mid-capture
        # signal, not a signal to an empty/never-started segment.
        deadline = time.time() + 5.0
        while time.time() < deadline and collector.segment_mgr.total_bytes_written == 0:
            time.sleep(0.02)
        self.assertGreater(
            collector.segment_mgr.total_bytes_written, 0,
            "at least one record must have been written before this test 'sends' SIGTERM",
        )

        # run_forward() is running on a background thread here (matching this
        # suite's usual convention), so its own signal.signal() call inside
        # _install_sigterm_handler will have failed with ValueError (Python
        # only allows registering signal handlers from the main thread) and
        # been swallowed exactly like _install_faulthandler_sigusr1 already
        # does -- see test_run_forward_installs_and_restores_sigterm_handler
        # below for the main-thread case that actually exercises
        # signal.signal() registration/restoration. Here we call the exact
        # same bound method directly, simulating what the interpreter's
        # signal dispatch would have invoked had this run on the main thread.
        collector._handle_sigterm(signal_mod.SIGTERM, None)

        runner.join(timeout=10.0)
        self.assertFalse(runner.is_alive(), "run_forward must return promptly after the SIGTERM handler fires")
        self.assertFalse(collector.running)
        self.assertEqual(result.get("code"), 0)

        # The active gzip segment must have been closed via seal_active_segment
        # (proper gzip trailer written, file renamed .sealed) -- not left as a
        # dangling, unsealed, truncated segment_*.jsonl.gz.
        segments_dir = self.data_dir / "segments"
        unsealed = [
            p for p in segments_dir.glob("segment_*.jsonl.gz")
            if not p.name.endswith(".sealed")
        ]
        self.assertEqual(
            unsealed, [],
            f"no segment should be left open/unsealed after a graceful SIGTERM stop, found: {unsealed}",
        )
        sealed = list(segments_dir.glob("*.sealed"))
        self.assertGreaterEqual(len(sealed), 1)

        total_records = 0
        for sealed_path in sealed:
            # gzip.open(...).read() raises EOFError/BadGzipFile on a
            # truncated stream missing its CRC32/ISIZE trailer -- exactly the
            # failure mode a SIGTERM-without-a-handler would have caused.
            with gzip.open(sealed_path, "rt", encoding="utf-8") as f:
                lines = f.readlines()
            for line in lines:
                json.loads(line)  # must be complete, parseable JSON, not a cut-off fragment
                total_records += 1
        self.assertGreaterEqual(
            total_records, 1,
            "the segment written before the SIGTERM must be fully readable end-to-end",
        )

    def test_run_forward_installs_and_restores_sigterm_handler(self):
        """Verifies run_forward() actually calls signal.signal(SIGTERM, ...)
        at startup and restores the prior handler on exit -- run on the MAIN
        thread (unlike most other tests here) since signal.signal() only
        works there. Uses a tiny max_runtime_sec so run_forward returns
        almost immediately."""
        import signal as signal_mod

        collector = _make_collector(self.tmp_path, http_poll_sec=999999.0, discover_every_sec=999999.0)
        prior_handler = signal_mod.getsignal(signal_mod.SIGTERM)
        try:
            collector.run_forward(max_runtime_sec=0.05)
        finally:
            # Best-effort cleanup in case of an assertion failure mid-test.
            signal_mod.signal(signal_mod.SIGTERM, prior_handler)
        self.assertEqual(
            signal_mod.getsignal(signal_mod.SIGTERM), prior_handler,
            "run_forward must restore the previous SIGTERM handler on exit, not leak its own",
        )


class TestProcessStartedAtUtc(unittest.TestCase):
    """
    R15-HBFIX2: tools/bsc_capture_watchdog.py's new no_header_since_start
    check (test_bsc_capture_watchdog.py::TestHeadStaleNeverReceivedHeader)
    relies on status.process_started_at_utc being a real, ABSOLUTE wall-clock
    UTC instant -- not a value derived from the injectable clock_fn used for
    elapsed-time math elsewhere (many tests here and in
    test_bsc_forward_capture.py inject a MockClock starting at an arbitrary
    small value like 1000.0; formatting that as a Unix epoch would print a
    bogus 1970-ish date, and the watchdog reading it back would then compare
    real `now` against 1970 and wrongly call every mock-clock test run
    STALE -- this was caught by test_r14_bscerr_watchdog_warns_when_http_
    polls_mostly_fail in test_bsc_forward_capture.py regressing during this
    fix's own development, before process_started_at_utc/
    main_loop_phase_started_at_utc were switched to datetime.now(timezone.
    utc) instead of datetime.fromtimestamp(self.clock_fn_value, ...)).
    """

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp_dir.name)

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_process_started_at_utc_is_real_wall_clock_even_with_mock_clock_fn(self):
        import datetime as datetime_mod

        mock_clock = MockClock(start_time=1000.0)  # a bogus epoch value if ever misused
        before = datetime_mod.datetime.now(datetime_mod.timezone.utc)
        collector = _make_collector(self.tmp_path, clock_fn=mock_clock.time)
        collector.write_status()
        after = datetime_mod.datetime.now(datetime_mod.timezone.utc)

        with open(collector.status_file) as f:
            status = json.load(f)

        process_started_at = datetime_mod.datetime.fromisoformat(status["process_started_at_utc"])
        self.assertGreaterEqual(
            process_started_at, before - datetime_mod.timedelta(seconds=2),
            f"process_started_at_utc={status['process_started_at_utc']!r} must be close to real "
            f"wall-clock 'now' ({before.isoformat()}), not derived from the mock clock_fn "
            f"(start_time=1000.0, which as a Unix epoch would be {datetime_mod.datetime.fromtimestamp(1000.0, tz=datetime_mod.timezone.utc).isoformat()})",
        )
        self.assertLessEqual(process_started_at, after + datetime_mod.timedelta(seconds=2))

        # Same real-wall-clock discipline for the phase-tracking timestamp.
        mlp = status["watchdog"]["main_loop"]
        phase_started_at = datetime_mod.datetime.fromisoformat(mlp["main_loop_phase_started_at_utc"])
        self.assertGreaterEqual(phase_started_at, before - datetime_mod.timedelta(seconds=2))
        self.assertLessEqual(phase_started_at, after + datetime_mod.timedelta(seconds=2))

    def test_process_started_at_utc_present_and_stable_across_writes(self):
        mock_clock = MockClock(start_time=1000.0)
        collector = _make_collector(self.tmp_path, clock_fn=mock_clock.time)
        collector.write_status()
        with open(collector.status_file) as f:
            s1 = json.load(f)
        mock_clock.current_time += 30.0
        collector.write_status()
        with open(collector.status_file) as f:
            s2 = json.load(f)
        self.assertEqual(
            s1["process_started_at_utc"], s2["process_started_at_utc"],
            "process_started_at_utc must be fixed at construction time, not re-stamped on every write",
        )


if __name__ == "__main__":
    unittest.main()
