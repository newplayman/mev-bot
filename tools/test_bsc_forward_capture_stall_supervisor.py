#!/usr/bin/env python3
"""
Zero-network regression tests for R14-BSCSTALL.

Covers:
1. Root-cause repro: a WS connection whose recv() blocks forever (no exception,
   no timeout -- simulating whatever OS/TLS-level condition made read_ws_frame's
   settimeout()-based timeout never fire during the 2026-09-24 ~19:00-21:16 UTC
   incident, PID 2876106) defeats the OLD architecture where stall detection was
   embedded in the same thread/loop as the blocking read: with only the
   connection-worker thread running (no supervisor), stall_events/reconnect_events
   stay empty and the thread stays blocked for many multiples of stall_sec.
2. Fix verification: with the independent supervisor thread
   (ForwardCollector._stall_supervisor_loop) also running, the exact same
   permanently-blocking socket IS detected within a bounded number of
   stall_supervisor_tick_sec ticks, a stall_event is recorded, the socket is
   force-closed (unblocking the wedged recv()), and the connection thread
   reconnects (reconnect_events recorded).
3. Give-up-and-exit-nonzero: after max_consecutive_header_stalls consecutive
   supervisor-forced header stalls with no real header recovered in between,
   run_forward's return code is 1 (so systemd Restart=on-failure fires) rather
   than 0.
4. HTTP-poll -> segment-writer wiring: logs returned by poll_http_events() are
   actually persisted to the sealed segment file (not merely counted in
   recent_http_polls) -- this is the doubt-2 wiring the incident's audit
   suspected might silently drop data.

Test isolation discipline: every collector below is built with an explicit
whitelist_config pointing at a nonexistent file and an explicit whitelist_file /
data_dir / status_file under a per-test tempdir, so nothing here reads or writes
the real repo's config/bsc_http_whitelist.toml or a shared manifest.json.
"""

import gzip
import json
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
    ForwardCollector,
    ForwardRpcClient,
    SegmentManager,
)


class ForeverBlockingSocket:
    """
    Mock WS socket whose recv() blocks forever until forcibly unblocked -- a
    deterministic, zero-network stand-in for "the OS-level read timeout never
    fires", regardless of the underlying physical/TLS cause. This is exactly
    the scenario the old architecture (stall check embedded in the same thread
    as the blocking read, tools/bsc_forward_capture.py _conn_worker) could not
    detect, because the thread running that check never got control back.
    """

    def __init__(self):
        self._closed = threading.Event()
        self.sendall_calls: List[bytes] = []
        self.shutdown_calls: List[int] = []
        self.close_calls = 0
        self.recv_calls = 0

    def sendall(self, data: bytes) -> None:
        self.sendall_calls.append(data)

    def recv(self, bufsize: int) -> bytes:
        self.recv_calls += 1
        # Blocks until something closes/shuts this mock down -- exactly the
        # forced-close a supervisor thread is supposed to perform from outside.
        self._closed.wait()
        raise OSError("mock socket forcibly closed")

    def shutdown(self, how: int) -> None:
        self.shutdown_calls.append(how)
        self._closed.set()

    def close(self) -> None:
        self.close_calls += 1
        self._closed.set()


def _make_collector(tmp_path: Path, ws_opener, **kwargs) -> ForwardCollector:
    data_dir = tmp_path / "data"
    reports_dir = tmp_path / "reports"
    data_dir.mkdir(parents=True, exist_ok=True)
    reports_dir.mkdir(parents=True, exist_ok=True)
    defaults = dict(
        endpoint_alias="mock",
        http_url="https://mock.invalid",
        ws_url="wss://mock.invalid",
        data_dir=data_dir,
        status_file=reports_dir / "status.json",
        whitelist_config=tmp_path / "does_not_exist.toml",
        whitelist_file=tmp_path / "whitelist.json",
        ws_opener=ws_opener,
        max_ws_connections=4,
        # The production default (0.2 req/s, capacity 1.0) is deliberately
        # tiny and would make connect+subscribe alone take ~10s of real
        # rate-limiter sleeping before a single _conn_worker ever reaches its
        # first recv() -- these tests are about stall DETECTION timing, not
        # the (separately tested) rate limiter, so give it a generous budget.
        global_rate_limit_per_sec=1000.0,
    )
    defaults.update(kwargs)
    return ForwardCollector(**defaults)


class TestStallSupervisorRootCause(unittest.TestCase):
    """Item (a): stall-detection root cause repro + fix verification."""

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp_dir.name)

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_blocked_read_loop_never_detected_without_supervisor(self):
        """
        Root-cause repro: with ONLY _conn_worker running (pre-fix architecture --
        stall check coupled to the blocked read loop's own call stack), a socket
        whose recv() blocks forever produces stall_events == [] and
        reconnect_events == [] indefinitely, exactly matching the incident's
        observed stall_events=0 / reconnect_events=0 over a 2.27h freeze, even
        though wall-clock time has advanced many multiples of stall_sec.
        """
        mock_socket = ForeverBlockingSocket()

        def ws_opener(url, timeout=10.0, read_timeout=2.0):
            return mock_socket, b"HTTP/1.1 101\r\n\r\n"

        collector = _make_collector(
            self.tmp_path, ws_opener, stall_sec=0.2, max_ws_connections=1,
            ws_events=["PancakeV2_Swap"],
        )
        collector.running = True

        worker = threading.Thread(target=collector._conn_worker, args=(0,), daemon=True)
        worker.start()
        try:
            # Give the mock time to actually enter the blocking recv(), and let
            # real wall-clock time pass well beyond stall_sec (0.2s) -- 1.0s is
            # 5x the threshold.
            time.sleep(1.0)

            self.assertEqual(
                collector.stall_events, [],
                "pre-fix repro expects NO stall detected while the read loop "
                "is the only thing that could have detected it and is itself "
                "blocked inside recv()",
            )
            self.assertEqual(collector.reconnect_events, [])
            self.assertTrue(
                worker.is_alive(),
                "the connection worker thread must still be wedged inside "
                "recv() -- this is the exact condition that made the incident's "
                "in-process watchdog silently useless",
            )
            self.assertGreaterEqual(mock_socket.recv_calls, 1)
        finally:
            # Manual cleanup standing in for what the supervisor would have
            # done: stop the loop and unblock the socket so the thread exits.
            collector.running = False
            mock_socket.close()
            worker.join(timeout=2.0)
            self.assertFalse(worker.is_alive(), "test cleanup must not leak threads")

    def test_supervisor_detects_and_recovers_from_permanently_blocked_read(self):
        """
        Fix verification: with the independent supervisor thread also running,
        the SAME permanently-blocking socket is detected within a bounded
        number of ticks, recorded as a stall_event, force-closed (unblocking
        the wedged recv()), and the connection reconnects (reconnect_events
        recorded) -- using a monotonic-clock-driven thread with no dependency
        on the stuck read loop's own call stack.
        """
        sockets_created: List[ForeverBlockingSocket] = []

        def ws_opener(url, timeout=10.0, read_timeout=2.0):
            s = ForeverBlockingSocket()
            sockets_created.append(s)
            return s, b"HTTP/1.1 101\r\n\r\n"

        collector = _make_collector(
            self.tmp_path,
            ws_opener,
            stall_sec=0.2,
            stall_supervisor_tick_sec=0.05,
            max_ws_connections=1,
            ws_events=["PancakeV2_Swap"],
            reconnect_base_backoff_sec=0.05,
            reconnect_max_backoff_sec=0.2,
        )
        collector.running = True

        worker = threading.Thread(target=collector._conn_worker, args=(0,), daemon=True)
        supervisor = threading.Thread(target=collector._stall_supervisor_loop, daemon=True)
        worker.start()
        supervisor.start()
        try:
            deadline = time.time() + 5.0
            while time.time() < deadline and not collector.stall_events:
                time.sleep(0.05)

            self.assertTrue(
                collector.stall_events,
                "supervisor must detect the permanently-blocked connection "
                "independently of the wedged read loop",
            )
            self.assertEqual(collector.stall_events[0]["conn_idx"], 0)
            self.assertEqual(collector.stall_events[0]["kind"], "no_new_header")

            # The first socket the mock opener created must have been forced
            # closed by the supervisor (not by the test) to unblock its recv().
            # _record_stall_event() (which is what just made stall_events
            # non-empty above) and _force_close_connection() run sequentially
            # on the supervisor thread with no I/O in between, but the GIL can
            # still preempt between those two Python-level statements -- so
            # poll briefly rather than asserting the instant stall_events
            # becomes visible to this (different) thread.
            first_socket = sockets_created[0]
            deadline = time.time() + 5.0
            while time.time() < deadline and not first_socket._closed.is_set():
                time.sleep(0.02)
            self.assertTrue(
                first_socket._closed.is_set(),
                "supervisor must forcibly shut down/close the wedged socket",
            )
            self.assertTrue(first_socket.shutdown_calls or first_socket.close_calls)

            # The connection worker must notice the forced closure and
            # reconnect (a second mock socket gets created by the opener).
            deadline = time.time() + 5.0
            while time.time() < deadline and len(sockets_created) < 2:
                time.sleep(0.05)
            self.assertGreaterEqual(
                len(sockets_created), 2,
                "connection worker must reconnect after the supervisor's forced "
                "close unblocks its recv()",
            )

            deadline = time.time() + 5.0
            while time.time() < deadline and not collector.reconnect_events:
                time.sleep(0.05)
            self.assertTrue(collector.reconnect_events)
            self.assertEqual(
                collector.reconnect_events[0]["reason"],
                "stall_timeout_no_new_header",
            )
        finally:
            collector.running = False
            for s in sockets_created:
                s.close()
            worker.join(timeout=2.0)
            supervisor.join(timeout=2.0)
            self.assertFalse(worker.is_alive())
            self.assertFalse(supervisor.is_alive())

    def test_give_up_after_max_consecutive_header_stalls_exits_nonzero(self):
        """
        run_forward must return a non-zero exit code once the header
        connection has stalled max_consecutive_header_stalls times in a row
        with no real header recovered in between -- this is what lets
        systemd's Restart=on-failure actually restart the process instead of
        an indefinitely-reconnecting-in-place loop that never resolves the
        underlying stall (the incident's actual failure mode: it needed an
        external SIGTERM+restart to recover at all).
        """
        sockets_created: List[ForeverBlockingSocket] = []

        def ws_opener(url, timeout=10.0, read_timeout=2.0):
            s = ForeverBlockingSocket()
            sockets_created.append(s)
            return s, b"HTTP/1.1 101\r\n\r\n"

        collector = _make_collector(
            self.tmp_path,
            ws_opener,
            stall_sec=0.1,
            stall_supervisor_tick_sec=0.02,
            max_ws_connections=1,
            ws_events=["PancakeV2_Swap"],
            reconnect_base_backoff_sec=0.02,
            reconnect_max_backoff_sec=0.05,
            max_consecutive_header_stalls=3,
            http_poll_sec=999999.0,
            discover_every_sec=999999.0,
        )

        result = {}

        def run():
            result["code"] = collector.run_forward(max_runtime_sec=30.0)

        runner = threading.Thread(target=run, daemon=True)
        runner.start()
        runner.join(timeout=10.0)

        self.assertFalse(runner.is_alive(), "run_forward must give up and return, not hang")
        self.assertEqual(result.get("code"), 1)
        self.assertTrue(collector.give_up)
        self.assertGreaterEqual(collector.consecutive_header_stalls, 3)
        self.assertIn("consecutive header stalls", collector.give_up_reason or "")

        for s in sockets_created:
            s.close()


class TestHttpPollToSegmentWriterWiring(unittest.TestCase):
    """
    Item (b): confirms logs returned by poll_http_events() are actually
    persisted to the sealed segment file, not merely counted in
    recent_http_polls -- the wiring path the incident audit suspected of
    silently dropping data (segment file frozen at 114,529 bytes while
    recent_polls kept showing large logs_count entries).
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

    def test_polled_logs_are_written_to_sealed_segment(self):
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
            for i in range(7)
        ]

        class FakeRpcClient(ForwardRpcClient):
            def call(self, endpoint_alias, url, method, params, req_id=1, timeout=10.0):
                assert method == "eth_getLogs"
                return {"ok": True, "result": fake_logs}

        # Explicit whitelist_data (test isolation discipline: never rely on
        # the real repo's config/bsc_http_whitelist.toml or a shared
        # manifest.json).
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
        client = FakeRpcClient(min_interval_sec=0.001)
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
            confirmations=0,
        )
        collector.tracker.on_header(2000, "0x" + "cc" * 32)

        logs = collector.poll_http_events()
        self.assertEqual(len(logs), len(fake_logs))

        # recent_http_polls must reflect the same count the segment actually got.
        summary = collector.tracker.get_http_coverage_summary()
        self.assertEqual(summary["recent_polls"][-1]["logs_count"], len(fake_logs))

        mgr.close()
        sealed_files = list(self.data_dir.glob("segments/*.sealed"))
        self.assertEqual(len(sealed_files), 1)
        with gzip.open(sealed_files[0], "rt", encoding="utf-8") as f:
            written = [json.loads(line) for line in f]

        http_records = [r for r in written if r.get("source") == "http_whitelist"]
        self.assertEqual(
            len(http_records), len(fake_logs),
            "every log poll_http_events() reported as found must actually be "
            "persisted to the segment file, not just counted in "
            "recent_http_polls -- this is the doubt-2 wiring check",
        )
        self.assertEqual(
            sorted(r["logIndex"] for r in http_records),
            sorted(hex(i) for i in range(7)),
        )


if __name__ == "__main__":
    unittest.main()
