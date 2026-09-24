#!/usr/bin/env python3
"""
Unit tests for the R14-BSCINT capture watchdog (tools/bsc_forward_capture.py).
Zero-network, zero-real-sleep: all timing is driven by an injected MockClock
(clock_fn/sleep_fn), so these tests are deterministic and fast regardless of
the configured stall/backoff/rate-limit thresholds.

Covers the watchdog requirements from the R14-BSC integration task:
1. GlobalRateLimiter is a real token bucket: first `capacity` acquisitions are
   free, further ones are spaced at 1/max_rate_per_sec, and get_stats()
   reports the observed rate from actual acquisitions/elapsed time (not a
   hardcoded claim).
2. ForwardRpcClient (HTTP) and _conn_worker (WS connect/subscribe) draw from
   the SAME GlobalRateLimiter instance, so the combined WS+HTTP request rate
   to the endpoint is bounded, not just each source individually.
3. A WS connection that stops producing real data (header for conn 0,
   messages for other conns) for > stall_sec is detected and force-reconnected,
   even though nothing ever raised a socket exception (round-4's actual
   failure mode: SSL read timeouts were silently ignored forever).
4. Reconnect backoff escalates on repeated quick connect-then-die cycles
   (round-4's bug was resetting backoff merely because a connect succeeded)
   and only resets to the base value after reconnect_stable_sec of connected,
   non-stalled operation.
5. Status file watchdog fields (last_header_age_sec, stall_events,
   reconnect_events, global_rate_limiter stats) are populated from the same
   ground truth used above, and last_header_age_sec keeps growing across
   write_status() heartbeats when no real header has arrived -- i.e. the
   heartbeat ticking does NOT by itself imply data is flowing.
"""

import json
import ssl
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import List

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.bsc_forward_capture import (
    GlobalRateLimiter,
    ForwardRpcClient,
    SegmentManager,
    ForwardCollector,
    DEFAULT_GLOBAL_RATE_LIMIT_PER_SEC,
)


class MockClock:
    """Same pattern as test_bsc_forward_capture.MockClock: time only advances
    when .sleep() is called (or the test bumps .current_time directly to
    simulate silent elapsed time with no scheduled wait)."""

    def __init__(self, start_time: float = 1000.0):
        self.current_time = start_time
        self.sleep_history: List[float] = []
        self._lock = threading.Lock()

    def time(self) -> float:
        with self._lock:
            return self.current_time

    def sleep(self, seconds: float):
        with self._lock:
            self.sleep_history.append(seconds)
            self.current_time += seconds


class MockWsSocket:
    def __init__(self):
        self.ack_stage = 0
        # R14-BSCSTALL: this mock's read behavior is driven by fake_read_ws_frame
        # (a module-level monkeypatch of read_ws_frame), NOT by actually calling
        # recv() below -- so for the supervisor's forced shutdown()/close() to
        # have any observable effect, fake_read_ws_frame must check this flag
        # itself and raise, mirroring what a real forcibly-closed socket's next
        # recv() would do.
        self.closed = False

    def sendall(self, data):
        pass

    def recv(self, bufsize):
        return b""

    def shutdown(self, how):
        self.closed = True

    def close(self):
        self.closed = True


def _wait_until(predicate, timeout_sec: float = 2.0, poll_sec: float = 0.005) -> bool:
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(poll_sec)
    return predicate()


class TestGlobalRateLimiter(unittest.TestCase):
    def test_burst_then_throttled_token_bucket_math(self):
        """capacity=1.0 lets the first acquire through free; every subsequent
        acquire must wait 1/max_rate_per_sec, verified against the mock clock
        (not just "didn't crash")."""
        mock = MockClock(start_time=0.0)
        limiter = GlobalRateLimiter(
            max_rate_per_sec=0.2, capacity=1.0, clock_fn=mock.time, sleep_fn=mock.sleep
        )
        waits = [limiter.acquire() for _ in range(6)]

        self.assertEqual(waits[0], 0.0, "first acquire should consume the free burst token")
        for i, w in enumerate(waits[1:], start=1):
            self.assertAlmostEqual(
                w, 5.0, delta=0.01,
                msg=f"acquire #{i} should wait ~5.0s (1/0.2) for a fresh token, got {w}",
            )
        self.assertAlmostEqual(mock.current_time, 25.0, delta=0.01)

        stats = limiter.get_stats()
        self.assertEqual(stats["total_acquires"], 6)
        self.assertAlmostEqual(stats["elapsed_sec"], 25.0, delta=0.01)
        observed = stats["observed_rate_per_sec"]
        # 6 acquires / 25s = 0.24 req/s -- converges to 0.2 as more requests are made
        # (the first, free, burst token is what keeps it above 0.2 here); it must
        # never be reported as exactly the configured cap regardless of behavior.
        self.assertAlmostEqual(observed, 6.0 / 25.0, delta=1e-6)
        self.assertGreater(observed, 0.2)

    def test_observed_rate_converges_to_configured_cap_over_more_acquisitions(self):
        mock = MockClock(start_time=0.0)
        limiter = GlobalRateLimiter(
            max_rate_per_sec=0.2, capacity=1.0, clock_fn=mock.time, sleep_fn=mock.sleep
        )
        for _ in range(50):
            limiter.acquire()
        observed = limiter.get_stats()["observed_rate_per_sec"]
        # With one free burst token amortized over 50 acquisitions, the gap to
        # 0.2 must have shrunk a lot compared to the 6-acquisition case above.
        self.assertAlmostEqual(observed, 50.0 / mock.current_time, delta=1e-6)
        self.assertLess(abs(observed - 0.2), 0.01)


class TestSharedBudget(unittest.TestCase):
    def test_http_client_and_ws_connects_draw_from_the_same_limiter(self):
        """This is the mechanism, not just the intent, behind '总请求（WS 连接/
        订阅 + HTTP）<= 0.2 次/秒的长期均值': ForwardRpcClient._wait_for_rate_limit
        must call the SAME GlobalRateLimiter.acquire() that _conn_worker calls
        for WS connects/subscribes, so interleaving them still yields the
        correct combined spacing."""
        mock = MockClock(start_time=0.0)
        limiter = GlobalRateLimiter(
            max_rate_per_sec=0.2, capacity=1.0, clock_fn=mock.time, sleep_fn=mock.sleep
        )
        client = ForwardRpcClient(
            min_interval_sec=0.001,  # negligible: isolate the shared-limiter effect
            clock_fn=mock.time,
            sleep_fn=mock.sleep,
            global_limiter=limiter,
        )

        limiter.acquire()  # simulated WS connect #1 (consumes the free burst token)
        client._wait_for_rate_limit("bsc-rpc.publicnode.com")  # simulated HTTP call #1
        limiter.acquire()  # simulated WS connect #2
        client._wait_for_rate_limit("bsc-rpc.publicnode.com")  # simulated HTTP call #2

        stats = limiter.get_stats()
        self.assertEqual(stats["total_acquires"], 4)
        # 1 free + 3 paid acquisitions at 5.0s apart = 15.0s total.
        self.assertAlmostEqual(mock.current_time, 15.0, delta=0.01)

    def test_http_client_without_global_limiter_is_unaffected(self):
        """Backward compatibility: a ForwardRpcClient built without a
        global_limiter (e.g. existing tests, or standalone scripts) must not
        be forced to wait on a limiter it was never given."""
        mock = MockClock(start_time=0.0)
        client = ForwardRpcClient(
            min_interval_sec=0.001, clock_fn=mock.time, sleep_fn=mock.sleep
        )
        for _ in range(5):
            client._wait_for_rate_limit("bsc-rpc.publicnode.com")
        # min_interval_sec=0.001 is the only throttle in play; 5 calls cost far
        # less than the 5.0s/call the shared 0.2 req/s limiter would impose.
        self.assertLess(mock.current_time, 0.1)


class TestConnWorkerWatchdog(unittest.TestCase):
    """
    These tests run tools.bsc_forward_capture.ForwardCollector._conn_worker in
    a real background thread against a mocked socket (ws_opener/read_ws_frame),
    so they need REAL wall-clock timing (time.monotonic / time.sleep), not a
    manually-advanced mock clock: a mock clock's sleep_fn returns instantly, so
    nothing would pace the worker thread and it would race through many
    connect/backoff cycles before the test's polling loop -- which itself only
    advances via real time.sleep -- ever got scheduled. Real, small (tens to
    hundreds of ms) thresholds keep this fast while still being deterministic
    enough: the properties under test (escalate vs. reset, stall vs. no-stall)
    differ by 2x or more, well outside normal scheduling jitter.

    R14-BSCSTALL update: stall DETECTION no longer lives inside _conn_worker's
    own read loop (see tools/bsc_forward_capture.py's
    DEFAULT_STALL_SUPERVISOR_TICK_SEC comment for why that was a structural
    dead end -- it could not survive the very failure it was meant to catch:
    a blocking read that never returns at all, as opposed to this file's
    simulated SSL timeouts, which DO return promptly and repeatedly). It now
    lives in the independent `_stall_supervisor_loop` thread, so every test
    below that expects a stall to be detected must run that thread alongside
    `_conn_worker`, via `_start_worker_and_supervisor`.
    """

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self.temp_dir.name)
        self.data_dir = self.temp_path / "data"
        self.reports_dir = self.temp_path / "reports"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.reports_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self.temp_dir.cleanup()

    def _make_collector(self, ws_opener, **overrides):
        mgr = SegmentManager(data_dir=self.data_dir, min_free_gb=1.0)
        permissive_limiter = GlobalRateLimiter(
            max_rate_per_sec=1000.0, capacity=1000.0
        )
        kwargs = dict(
            data_dir=self.data_dir,
            segment_manager=mgr,
            ws_events=["PancakeV2_Swap"],  # single topic -> single connection (conn 0 only)
            clock_fn=time.monotonic,
            ws_opener=ws_opener,
            rate_limiter=permissive_limiter,
            # Fast enough that the supervisor's own poll interval is never the
            # bottleneck against this file's tens-to-hundreds-of-ms stall_sec
            # thresholds, unless a test overrides it explicitly.
            stall_supervisor_tick_sec=overrides.pop("stall_supervisor_tick_sec", 0.02),
        )
        kwargs.update(overrides)
        return ForwardCollector(**kwargs)

    def _start_worker_and_supervisor(self, collector, conn_idx: int = 0):
        """
        R14-BSCSTALL: stall detection lives in the independent supervisor
        thread now (see class docstring), so any test that expects a stall to
        be caught must run both threads, exactly like run_forward() does in
        production.
        """
        collector.running = True
        worker = threading.Thread(
            target=collector._conn_worker, args=(conn_idx,), daemon=True
        )
        supervisor = threading.Thread(
            target=collector._stall_supervisor_loop, daemon=True
        )
        worker.start()
        supervisor.start()
        return worker, supervisor

    def _stop_worker_and_supervisor(self, collector, threads) -> None:
        collector.running = False
        for t in threads:
            t.join(timeout=2.0)

    def test_stall_detection_forces_reconnect_without_any_socket_exception(self):
        """Reproduces round-4's actual failure mode: the socket never raises,
        never sends a close frame, it just stops producing anything but SSL
        read-timeout errors forever. Only an explicit staleness check (not
        'did read() throw') can catch this."""
        sockets_created: List[MockWsSocket] = []

        def ws_opener(url, timeout=10.0, read_timeout=2.0):
            s = MockWsSocket()
            sockets_created.append(s)
            return s, b"HTTP/1.1 101 Switching Protocols\r\n\r\n"

        def fake_read_ws_frame(ss):
            if ss.closed:
                # R14-BSCSTALL: the supervisor's forced shutdown()/close() from
                # another thread is what a real socket's next recv() would
                # surface as an ordinary OSError -- mirror that here so the
                # mock's behavior actually changes in response, exactly like
                # the real socket the supervisor is designed to unblock.
                raise OSError("mock socket forcibly closed by supervisor")
            if ss.ack_stage == 0:
                ss.ack_stage = 1
                return 0x1, json.dumps(
                    {"jsonrpc": "2.0", "id": 1, "result": "0xheads"}
                ).encode("utf-8")
            if ss.ack_stage == 1:
                ss.ack_stage = 2
                return 0x1, json.dumps(
                    {"jsonrpc": "2.0", "id": 2, "result": "0xlogs"}
                ).encode("utf-8")
            # Connected and subscribed, but the endpoint has gone silent: every
            # further read just times out at the SSL layer, exactly like a
            # publicnode connection that stopped pushing anything. No sleep
            # here -- read_ws_frame returns instantly, same as a real SSL
            # socket's recv() would once its own timeout fires; the *content*
            # of "no data" is what must be caught, not an artificial delay --
            # detecting THIS (a read that keeps "succeeding" with nothing new)
            # is now the supervisor's job, which is why it must run alongside
            # the worker in this test (see _start_worker_and_supervisor).
            raise ssl.SSLError("the read operation timed out")

        import tools.bsc_forward_capture as bfc
        orig_read = bfc.read_ws_frame
        bfc.read_ws_frame = fake_read_ws_frame

        stall_sec = 0.15
        collector = self._make_collector(ws_opener, stall_sec=stall_sec)
        threads = self._start_worker_and_supervisor(collector)
        try:
            self.assertTrue(
                _wait_until(lambda: len(sockets_created) >= 1),
                "worker never opened its first connection",
            )
            self.assertTrue(
                _wait_until(lambda: sockets_created[0].ack_stage == 2),
                "worker never completed its subscribe handshake",
            )

            # Let real wall-clock time pass with the connection "up" (SSL
            # timeouts only, no real data) well past stall_sec. Detection is
            # now the independent supervisor thread's job (R14-BSCSTALL): it
            # notices last_header_at has gone stale and force-closes the
            # socket, which is what makes the worker open a second connection.
            self.assertTrue(
                _wait_until(lambda: len(sockets_created) >= 2, timeout_sec=3.0),
                "worker did not reconnect after the connection went stale",
            )
        finally:
            self._stop_worker_and_supervisor(collector, threads)
            bfc.read_ws_frame = orig_read

        self.assertGreaterEqual(len(collector.stall_events), 1)
        self.assertEqual(collector.stall_events[0]["kind"], "no_new_header")
        self.assertEqual(collector.stall_events[0]["conn_idx"], 0)
        self.assertGreaterEqual(collector.stall_events[0]["age_sec"], stall_sec)

        self.assertGreaterEqual(len(collector.reconnect_events), 1)
        self.assertIn("stall_timeout", collector.reconnect_events[0]["reason"])

    def test_backoff_escalates_on_quick_deaths_and_resets_only_after_stable_period(self):
        """Round-4's bug: backoff was reset to base the instant a connect
        succeeded, even if the socket died again a moment later, producing a
        reconnect storm. This asserts the opposite: backoff must keep
        escalating across quick connect-then-die cycles, and must reset to
        base ONLY once a connection has stayed up and stall-free for
        reconnect_stable_sec."""
        sockets_created: List[MockWsSocket] = []

        def ws_opener(url, timeout=10.0, read_timeout=2.0):
            s = MockWsSocket()
            sockets_created.append(s)
            return s, b"HTTP/1.1 101 Switching Protocols\r\n\r\n"

        def fake_read_ws_frame(ss):
            if ss.closed:
                # See the sibling test above: a supervisor-forced shutdown()/
                # close() must actually change this mock's behavior, exactly
                # like it would a real socket's next recv().
                raise OSError("mock socket forcibly closed by supervisor")
            if ss.ack_stage == 0:
                ss.ack_stage = 1
                return 0x1, json.dumps(
                    {"jsonrpc": "2.0", "id": 1, "result": "0xheads"}
                ).encode("utf-8")
            if ss.ack_stage == 1:
                ss.ack_stage = 2
                return 0x1, json.dumps(
                    {"jsonrpc": "2.0", "id": 2, "result": "0xlogs"}
                ).encode("utf-8")
            idx = sockets_created.index(ss)
            if idx < 2:
                # Connections #1 and #2 (0-indexed 0,1): ack fine, then die
                # immediately -- essentially no wall-clock time passes in
                # between, exactly like round-4's connect-then-instantly-die
                # cycles.
                raise Exception("simulated immediate post-subscribe death")
            # Connection #3 onward: stays "up" (SSL read timeouts only) until
            # the supervisor thread's independent staleness check (R14-BSCSTALL)
            # forces it closed via ss.closed above.
            raise ssl.SSLError("the read operation timed out")

        import tools.bsc_forward_capture as bfc
        orig_read = bfc.read_ws_frame
        bfc.read_ws_frame = fake_read_ws_frame

        stall_sec = 0.3
        reconnect_stable_sec = 0.3
        collector = self._make_collector(
            ws_opener,
            stall_sec=stall_sec,
            reconnect_base_backoff_sec=0.05,
            reconnect_max_backoff_sec=1.0,
            reconnect_stable_sec=reconnect_stable_sec,
        )
        threads = self._start_worker_and_supervisor(collector)
        try:
            self.assertTrue(_wait_until(lambda: len(collector.reconnect_events) >= 2, timeout_sec=3.0))
            # Connections #1 and #2 died instantly (connected_duration ~ 0) ->
            # backoff must escalate 0.05 -> 0.1 -> 0.2, and must NOT reset.
            ev0, ev1 = collector.reconnect_events[0], collector.reconnect_events[1]
            self.assertFalse(ev0["backoff_reset"])
            self.assertAlmostEqual(ev0["next_backoff_sec"], 0.1, delta=0.02)
            self.assertFalse(ev1["backoff_reset"])
            self.assertAlmostEqual(ev1["next_backoff_sec"], 0.2, delta=0.02)
            self.assertLess(ev0["connected_duration_sec"], reconnect_stable_sec / 2)
            self.assertLess(ev1["connected_duration_sec"], reconnect_stable_sec / 2)

            self.assertTrue(_wait_until(lambda: len(sockets_created) >= 3, timeout_sec=3.0))
            self.assertTrue(_wait_until(lambda: sockets_created[2].ack_stage == 2, timeout_sec=3.0))

            # Connection #3 stays "up" (idle, SSL timeouts) -- wait for real
            # time to pass reconnect_stable_sec so the stall detector (using
            # the same threshold here) is what ends this connection and earns
            # the backoff reset.
            self.assertTrue(_wait_until(lambda: len(collector.reconnect_events) >= 3, timeout_sec=3.0))
        finally:
            self._stop_worker_and_supervisor(collector, threads)
            bfc.read_ws_frame = orig_read

        ev2 = collector.reconnect_events[2]
        self.assertGreaterEqual(ev2["connected_duration_sec"], reconnect_stable_sec)
        self.assertTrue(
            ev2["backoff_reset"],
            f"backoff should reset after a {reconnect_stable_sec}s stable connection, got {ev2}",
        )
        self.assertAlmostEqual(ev2["next_backoff_sec"], 0.05, delta=0.02)


class TestWatchdogStatusFile(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self.temp_dir.name)
        self.data_dir = self.temp_path / "data"
        self.reports_dir = self.temp_path / "reports"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.reports_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_last_header_age_keeps_growing_across_heartbeats_with_no_real_data(self):
        """The fix for '心跳在跳但数据不动': write_status() is the heartbeat and
        can be called any number of times, but last_header_age_sec must only
        reflect the last REAL header (process_header), never reset just
        because another heartbeat tick happened."""
        mock = MockClock(start_time=1000.0)
        mgr = SegmentManager(data_dir=self.data_dir, min_free_gb=1.0)
        status_file = self.reports_dir / "status.json"
        collector = ForwardCollector(
            data_dir=self.data_dir,
            segment_manager=mgr,
            status_file=status_file,
            clock_fn=mock.time,
            sleep_fn=mock.sleep,
        )

        collector.write_status()
        status = json.loads(status_file.read_text())
        wd = status["watchdog"]
        self.assertIsNone(wd["last_header_age_sec"])
        self.assertEqual(wd["stall_events_total"], 0)
        self.assertEqual(wd["reconnect_events_recent"], [])
        self.assertIn("global_rate_limiter", wd)
        self.assertEqual(
            wd["global_rate_limiter"]["max_rate_per_sec"], DEFAULT_GLOBAL_RATE_LIMIT_PER_SEC
        )

        collector.process_header(
            {"number": "0x64", "hash": "0xabc", "parentHash": "0xdef", "timestamp": "0x1"}
        )
        collector.write_status()
        status2 = json.loads(status_file.read_text())
        self.assertAlmostEqual(status2["watchdog"]["last_header_age_sec"], 0.0, delta=0.01)

        # Simulate 12s passing with the heartbeat firing again but NO new
        # header (e.g. only ping/pong keepalives occurred on the wire).
        mock.current_time += 12.0
        collector.write_status()
        status3 = json.loads(status_file.read_text())
        self.assertAlmostEqual(status3["watchdog"]["last_header_age_sec"], 12.0, delta=0.01)


if __name__ == "__main__":
    unittest.main()
