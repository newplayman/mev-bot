#!/usr/bin/env python3
"""Offline unit tests for Host-level RPC Guard (host_rpc_guard.py).

Tests:
1. Two processes (multiprocessing) targeting the same host have requests spaced >= 1.0 s apart.
2. Ban file prevents network requests (raises HostBanned).
3. HTTP 429 triggers 600 s ban and writes an event to events.jsonl.
4. Permanent ban (until_epoch=4102444800) prevents requests indefinitely.
5. Requests to different hosts do not block each other.
"""
from __future__ import annotations

import json
import multiprocessing
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from research import host_rpc_guard


def _worker_acquire(guard_dir: str, host: str, min_interval: float, result_queue: multiprocessing.Queue):
    """Worker process helper for multiprocessing rate-limit test."""
    try:
        t_start = time.time()
        with host_rpc_guard.acquire(host, min_interval=min_interval, guard_dir=Path(guard_dir)):
            t_acquired = time.time()
            time.sleep(0.05)  # simulate brief in-flight request
            t_done = time.time()
        result_queue.put({"success": True, "start": t_start, "acquired": t_acquired, "done": t_done})
    except Exception as exc:
        result_queue.put({"success": False, "error": str(exc)})


class HostRpcGuardTest(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.guard_path = Path(self.tmp_dir.name)
        self.orig_native_env = os.environ.pop("C112_NATIVE_RATE_STATE_PATH", None)
        self.orig_env = os.environ.get("C2_RPC_GUARD_DIR")
        os.environ["C2_RPC_GUARD_DIR"] = str(self.guard_path)

    def tearDown(self):
        if self.orig_native_env is not None:
            os.environ["C112_NATIVE_RATE_STATE_PATH"] = self.orig_native_env
        if self.orig_env is not None:
            os.environ["C2_RPC_GUARD_DIR"] = self.orig_env
        else:
            os.environ.pop("C2_RPC_GUARD_DIR", None)
        self.tmp_dir.cleanup()

    def test_multiprocess_same_host_interval_ge_one_second(self):
        """1. Two processes requesting the same host have interval >= 1.0 s."""
        host = "https://rpc1.example.org"
        q: multiprocessing.Queue = multiprocessing.Queue()

        p1 = multiprocessing.Process(
            target=_worker_acquire,
            args=(str(self.guard_path), host, 1.0, q),
        )
        p2 = multiprocessing.Process(
            target=_worker_acquire,
            args=(str(self.guard_path), host, 1.0, q),
        )

        p1.start()
        # Ensure p1 starts and acquires first or contends
        time.sleep(0.02)
        p2.start()

        p1.join(timeout=10)
        p2.join(timeout=10)

        results = [q.get(timeout=2), q.get(timeout=2)]
        self.assertTrue(results[0]["success"], f"p1 failed: {results[0]}")
        self.assertTrue(results[1]["success"], f"p2 failed: {results[1]}")

        # Sort by acquired timestamp
        results.sort(key=lambda r: r["acquired"])
        interval = results[1]["acquired"] - results[0]["acquired"]
        self.assertGreaterEqual(interval, 0.98, f"Interval {interval:.4f}s is less than 1.0s")

    def test_ban_prevents_request(self):
        """2. When ban file exists and is not expired, HostBanned is raised without making requests."""
        host = "banned.example.org"
        host_rpc_guard.record_ban(
            host=host,
            duration_s=600.0,
            reason="Test ban active",
            guard_dir=self.guard_path,
        )

        executed = False
        with self.assertRaises(host_rpc_guard.HostBanned) as ctx:
            with host_rpc_guard.acquire(host, guard_dir=self.guard_path):
                executed = True

        self.assertFalse(executed, "Request executed despite active ban")
        self.assertIn("banned.example.org", str(ctx.exception))
        self.assertIn("Test ban active", str(ctx.exception))

    def test_429_reports_ban_600s_and_writes_event(self):
        """3. Reporting HTTP 429 writes a 600s ban file and logs to events.jsonl."""
        url = "https://api.testprovider.com/v1"
        cleaned_host = host_rpc_guard.extract_host(url)
        self.assertEqual(cleaned_host, "api.testprovider.com")

        now_before = time.time()
        host_rpc_guard.report_rate_limit(
            url,
            reason="HTTP 429 rate limit",
            guard_dir=self.guard_path,
            duration_s=600.0,
        )
        now_after = time.time()

        ban_file = self.guard_path / f"{cleaned_host}.ban"
        self.assertTrue(ban_file.exists(), "Ban file was not created")

        ban_data = json.loads(ban_file.read_text(encoding="utf-8"))
        self.assertAlmostEqual(ban_data["until_epoch"], now_before + 600.0, delta=2.0)
        self.assertEqual(ban_data["reason"], "HTTP 429 rate limit")
        self.assertIn("utc", ban_data)

        # Check events.jsonl
        events_file = self.guard_path / "events.jsonl"
        self.assertTrue(events_file.exists(), "events.jsonl was not created")
        lines = events_file.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(lines), 1)

        event = json.loads(lines[0])
        self.assertEqual(event["host"], cleaned_host)
        self.assertEqual(event["event"], "ban")
        self.assertEqual(event["reason"], "HTTP 429 rate limit")
        self.assertAlmostEqual(event["until_epoch"], ban_data["until_epoch"], delta=0.01)

    def test_permanent_ban_blocks_indefinitely(self):
        """4. Permanent ban (until_epoch=4102444800, year 2100) blocks requests."""
        host = "mainnet.base.org"
        host_rpc_guard.record_ban(
            host=host,
            reason="tier-1 18:05Z: Mac stops using mainnet.base.org",
            guard_dir=self.guard_path,
            until_epoch=host_rpc_guard.PERMANENT_BAN_EPOCH,
        )

        with self.assertRaises(host_rpc_guard.HostBanned) as ctx:
            with host_rpc_guard.acquire(host, guard_dir=self.guard_path):
                pass

        self.assertEqual(ctx.exception.until_epoch, host_rpc_guard.PERMANENT_BAN_EPOCH)
        self.assertEqual(ctx.exception.host, host)

    def test_different_hosts_do_not_block_each_other(self):
        """5. Different hosts do not contend on locks or rate intervals."""
        host_a = "https://host-a.network"
        host_b = "https://host-b.network"

        t_start = time.time()
        with host_rpc_guard.acquire(host_a, min_interval=1.0, guard_dir=self.guard_path):
            pass

        # Acquiring host_b immediately afterwards should not be delayed by host_a
        with host_rpc_guard.acquire(host_b, min_interval=1.0, guard_dir=self.guard_path):
            pass

        t_elapsed = time.time() - t_start
        self.assertLess(t_elapsed, 0.5, f"Different hosts took {t_elapsed:.4f}s, expected < 0.5s")


if __name__ == "__main__":
    unittest.main()
