import copy
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import node_readonly_rpc_client as nr
from tools import run_tax_refresh_d as refresh


UTC = dt.timezone.utc


class RefreshDTests(unittest.TestCase):
    def test_window_starts_after_12z_and_allows_one_hour_after_actual_start(self):
        with self.assertRaisesRegex(ValueError, "START_BEFORE_12Z"):
            refresh.validate_run_window(dt.datetime(2026, 10, 8, 11, 59, tzinfo=UTC))
        start = dt.datetime(2026, 10, 8, 12, 30, tzinfo=UTC)
        self.assertEqual(refresh.validate_run_window(start), dt.datetime(2026, 10, 8, 13, 30, tzinfo=UTC))
        after_13z = dt.datetime(2026, 10, 8, 13, 5, tzinfo=UTC)
        self.assertEqual(refresh.validate_run_window(after_13z), dt.datetime(2026, 10, 8, 14, 5, tzinfo=UTC))

    def test_dry_run_validates_inputs_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            absent_out = root / "never-created"
            with mock.patch.object(refresh, "load_source_c", return_value={"slots": {}, "tax_results": {"k": {}}}), \
                 mock.patch.object(refresh, "load_failed_input", return_value={}), \
                 mock.patch.object(refresh, "validate_bytecode_dir", return_value=refresh.BYTECODE_SHA256), \
                 mock.patch.object(refresh.s5, "build_candidates", return_value=[{}, {}]):
                code, report = refresh.run_refresh_d(
                    root / "source.json", root / "failed.json", root / "bytecode", absent_out,
                    dry_run=True,
                    now_fn=lambda: dt.datetime(2026, 10, 8, 12, 5, tzinfo=UTC),
                )
            self.assertEqual(code, 0)
            self.assertEqual(report["rpc_attempts"], 0)
            self.assertEqual(report["output_files_written"], 0)
            self.assertEqual(report["candidate_count"], 2)
            self.assertFalse(absent_out.exists())

    def test_source_hash_is_pinned(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "cache.json"
            source.write_text('{"slots":{},"tax_results":{}}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "SOURCE_C_SHA256_MISMATCH"):
                refresh.load_source_c(source)

    def test_trace_selection_and_merge_preserve_failed_records(self):
        keys = {"old", "other"}
        eligible = refresh.choose_trace_keys(["old", "outside", "other"], keys, {"old": {"x": 1}, "other": "bad"})
        self.assertEqual(eligible, {"old": {"x": 1}})
        start = dt.datetime(2026, 10, 8, 12, 1, tzinfo=UTC)
        original = {"slots": {"token": {"slot": 3}}, "tax_results": {"old": {"status": "OK", "probed_at_utc": "2026-10-07T00:00:00Z"}}}
        trace = copy.deepcopy(original)
        trace["tax_results"]["old"] = {"status": "OK", "probed_at_utc": "2026-10-08T12:02:00Z", "tax": 2}
        merged, origins = refresh.merge_trace_cache(original, trace, {"old"}, start)
        self.assertEqual(origins["old"], "TRACE_ACTUAL_FRESH")
        self.assertEqual(merged["tax_results"]["old"]["tax"], 2)
        self.assertEqual(original["tax_results"]["old"]["probed_at_utc"], "2026-10-07T00:00:00Z")

    def test_final_verdict_rejects_stale_non_ok_missing_and_extra(self):
        start = dt.datetime(2026, 10, 8, 12, 0, tzinfo=UTC)
        fresh = {"status": "OK", "probed_at_utc": "2026-10-08T12:00:01Z"}
        result = refresh.evaluate_final_verdict(
            ["a", "b", "c"],
            {"tax_results": {"a": fresh, "b": {"status": "ERROR", "probed_at_utc": "2026-10-07T00:00:00Z"}, "extra": fresh}},
            start,
        )
        self.assertFalse(result["full_valid"])
        self.assertEqual(result["missing_keys_count"], 1)
        self.assertEqual(result["unapproved_new_keys_count"], 1)
        self.assertEqual(result["status_non_ok_count"], 2)
        self.assertEqual(result["stale_keys_count"], 2)

    def test_zero_denominators_are_explicitly_degenerate(self):
        result = refresh.evaluate_final_verdict([], {"tax_results": {}}, dt.datetime.now(UTC))
        self.assertEqual(result["verdict_status"], "DEGENERATE")
        self.assertTrue(result["negative_outcome_acceptable"])

    def test_disk_guard_enforces_85_percent(self):
        class Usage:
            total = 100
            free = 14

        with self.assertRaisesRegex(RuntimeError, "DISK_USAGE_GT_85_PERCENT:root"):
            refresh.check_disk_limits(Path("/"), Path("/data"), lambda _path: Usage())

    def test_trace_round_uses_a_copy_without_only_eligible_keys(self):
        cache = {"slots": {"t": {"slot": 1}}, "tax_results": {"eligible": {"status": "OLD"}, "keep": {"status": "OK"}}}
        before = copy.deepcopy(cache["slots"])
        seen = {}

        def fake_round(client, work, failed, bytecode, block_ref, health_fn, output_dir, stop_after=500):
            seen["keys"] = set(work["tax_results"])
            seen["failed"] = set(failed)
            seen["stop_after"] = stop_after
            work["tax_results"]["eligible"] = {"status": "OK", "probed_at_utc": "2026-10-08T12:10:00Z"}
            return {"status": "COMPLETE", "stop_reason": None, "evidence": []}

        with mock.patch.object(refresh.trace_slots, "run_round", side_effect=fake_round):
            summary, merged, origins, work = refresh.run_trace_supplement(
                cache, {"eligible": {"key": "eligible"}}, object(), mock.Mock(), "0x00", {}, Path("/tmp"),
                dt.datetime(2026, 10, 8, 12, 0, tzinfo=UTC),
            )
        self.assertEqual(seen["keys"], {"keep"})
        self.assertEqual(seen["failed"], {"eligible"})
        self.assertEqual(seen["stop_after"], refresh.RPC_CAP)
        self.assertEqual(cache["slots"], before)
        self.assertEqual(origins["eligible"], "TRACE_ACTUAL_FRESH")
        self.assertEqual(merged["tax_results"]["eligible"]["status"], "OK")
        self.assertEqual(summary["status"], "COMPLETE")

    def test_guard_locked_refresh_advances_head_when_crossing_threshold(self):
        """Simulate head age crossing 2s after rate wait; locked refresh fetches new tip and passes."""
        import io
        with tempfile.TemporaryDirectory() as temp:
            out_dir = Path(temp)
            # Start 1.97s behind the latest block so the guard's first check passes.
            # The next call's real 10rps wait crosses the 2s boundary.
            current_wall = [1000.97]
            current_mono = [100.0]

            def advance_time(d):
                delta = max(d, 0.001)
                current_wall[0] += delta
                current_mono[0] += delta

            client = refresh.RefreshDClient(
                rpc_url="http://127.0.0.1:8547",
                output_dir=out_dir,
                rate_limit=10.0,
                clock_fn=lambda: current_mono[0],
                wall_fn=lambda: current_wall[0],
                sleep_fn=advance_time,
            )
            client.guard.health_fn = lambda: {"load_per_cpu": 0.1, "mem_available_bytes": 10 * 1024**3}
            client.guard.disk_usage_fn = lambda _p: mock.Mock(total=1000, free=500)

            # Seed head at t=999 (age = 1.97s before the rate-limit wait).
            client.guard.seed_head({
                "hash": "0x" + "a" * 64,
                "timestamp": hex(999),
            })
            client.last_call_monotonic = current_mono[0] - 0.05

            def mock_open(req, timeout=None):
                body = json.loads(req.data.decode("utf-8"))
                method = body["method"]
                if method == "eth_getBlockByNumber":
                    # Latest block produced at current integer second
                    latest_block = {
                        "hash": "0x" + "b" * 64,
                        "timestamp": hex(int(current_wall[0])),
                    }
                    resp_data = {"jsonrpc": "2.0", "id": body["id"], "result": latest_block}
                elif method == "eth_call":
                    resp_data = {"jsonrpc": "2.0", "id": body["id"], "result": "0x01"}
                else:
                    resp_data = {"jsonrpc": "2.0", "id": body["id"], "result": "0x"}
                raw = json.dumps(resp_data).encode("utf-8")
                m = io.BytesIO(raw)
                m.status = 200
                m.__enter__ = lambda *a: m
                m.__exit__ = lambda *a: None
                return m

            client._opener.open = mock_open

            # The 50ms rate wait pushes cached age over 2s. The locked guard must
            # fetch the actual latest tip before permitting the business call.
            res = client.call_raw("eth_call", [{"to": "0x" + "1" * 40, "data": "0x"}, "latest"])
            self.assertTrue(res.get("ok"))
            self.assertEqual(res.get("result"), "0x01")
            self.assertEqual(client.guard.head_hash, "0x" + "b" * 64)
            # Both eth_getBlockByNumber and eth_call consumed attempts
            self.assertGreaterEqual(client.attempts_count, 2)

    def test_guard_rejects_when_node_actually_stale(self):
        """When node stops producing blocks, refresh gets a stale block (>2s); guard strictly raises."""
        import io
        with tempfile.TemporaryDirectory() as temp:
            out_dir = Path(temp)
            current_wall = [1000.0]
            current_mono = [100.0]

            def advance_time(d):
                delta = max(d, 0.001)
                current_wall[0] += delta
                current_mono[0] += delta

            client = refresh.RefreshDClient(
                rpc_url="http://127.0.0.1:8547",
                output_dir=out_dir,
                rate_limit=10.0,
                clock_fn=lambda: current_mono[0],
                wall_fn=lambda: current_wall[0],
                sleep_fn=advance_time,
            )
            client.guard.health_fn = lambda: {"load_per_cpu": 0.1, "mem_available_bytes": 10 * 1024**3}
            client.guard.disk_usage_fn = lambda _p: mock.Mock(total=1000, free=500)

            # Seed with block at t=1000 (age = 0.0s)
            client.guard.seed_head({
                "hash": "0x" + "a" * 64,
                "timestamp": hex(1000),
            })

            # Advance 3 seconds (wall = 1003.0)
            advance_time(3.0)

            # Node returns latest block that is still stuck at t=1000 (age = 3.0s > 2.0s)
            stale_block = {
                "hash": "0x" + "c" * 64,
                "timestamp": hex(1000),
            }

            def mock_open(req, timeout=None):
                body = json.loads(req.data.decode("utf-8"))
                resp_data = {"jsonrpc": "2.0", "id": body["id"], "result": stale_block}
                raw = json.dumps(resp_data).encode("utf-8")
                m = io.BytesIO(raw)
                m.status = 200
                m.__enter__ = lambda *a: m
                m.__exit__ = lambda *a: None
                return m

            client._opener.open = mock_open

            with self.assertRaisesRegex(RuntimeError, "HEAD_STALE_GT_2S"):
                client.call_raw("eth_call", [{"to": "0x" + "1" * 40, "data": "0x"}, "latest"])

    def test_guard_rejects_on_p4_and_disk_limits(self):
        """Guard strictly rejects when P4 marker exists during refresh or disk exceeds 85%."""
        import time as pytime
        with tempfile.TemporaryDirectory() as temp:
            out_dir = Path(temp)
            p4_marker = out_dir / "P4_WINDOW"
            client = refresh.RefreshDClient(
                rpc_url="http://127.0.0.1:8547",
                output_dir=out_dir,
                pause_marker_path=p4_marker,
                sleep_fn=lambda _d: None,
            )
            client.guard.health_fn = lambda: {"load_per_cpu": 0.1, "mem_available_bytes": 10 * 1024**3}
            client.guard.disk_usage_fn = lambda _p: mock.Mock(total=1000, free=500)
            client.guard.seed_head({"hash": "0x" + "a" * 64, "timestamp": hex(int(pytime.time()))})

            # 1. P4 marker present during locked head refresh triggers PauseMarkerError
            p4_marker.write_text("active")
            with self.assertRaises(nr.PauseMarkerError):
                client._fetch_latest_head_locked()
            p4_marker.unlink()

            # 2. Disk usage > 85% strictly raises DISK_USAGE_GT_85_PERCENT
            client.guard.disk_usage_fn = lambda _p: mock.Mock(total=100, free=10)  # 90% used
            with self.assertRaisesRegex(RuntimeError, "DISK_USAGE_GT_85_PERCENT"):
                client.guard("eth_call")

    def test_locked_refresh_rechecks_p4_after_rate_wait(self):
        """A P4 marker created by the limiter sleep prevents the locked head RPC."""
        with tempfile.TemporaryDirectory() as temp:
            out_dir = Path(temp)
            p4_marker = out_dir / "P4_WINDOW"
            current_mono = [100.0]

            def sleep_and_raise_p4(delay):
                current_mono[0] += max(delay, 0.001)
                p4_marker.write_text("active")

            client = refresh.RefreshDClient(
                rpc_url="http://127.0.0.1:8547",
                output_dir=out_dir,
                pause_marker_path=p4_marker,
                rate_limit=10.0,
                clock_fn=lambda: current_mono[0],
                sleep_fn=sleep_and_raise_p4,
                cap=10,
            )
            client.guard.health_fn = lambda: {"load_per_cpu": 0.1, "mem_available_bytes": 10 * 1024**3}
            client.guard.disk_usage_fn = lambda _p: mock.Mock(total=1000, free=500)
            client.last_call_monotonic = current_mono[0] - 0.05

            def unexpected_open(_request, timeout=None):
                raise AssertionError("RPC must not be sent after P4 appears during rate wait")

            client._opener.open = unexpected_open
            with self.assertRaises(nr.PauseMarkerError):
                client._fetch_latest_head_locked()
            self.assertEqual(client.attempts_count, 0)

    def test_locked_refresh_rejects_budget_transport_and_deadline(self):
        """Internal head RPC uses the shared hard cap, stop-on-transport, and deadline."""
        with tempfile.TemporaryDirectory() as temp:
            out_dir = Path(temp)
            for reason, setup, expected, expected_attempts in (
                ("budget", lambda c: setattr(c, "attempts_count", 1), nr.BudgetExceeded, 1),
                ("transport", lambda c: setattr(c, "transport_failures", 1), nr.TransportFailure, 0),
            ):
                with self.subTest(reason=reason):
                    client = refresh.RefreshDClient(
                        rpc_url="http://127.0.0.1:8547", output_dir=out_dir, cap=1,
                    )
                    setup(client)
                    with self.assertRaises(expected):
                        client._fetch_latest_head_locked()
                    self.assertEqual(client.attempts_count, expected_attempts)

            current_mono = [100.0]

            def advance_to_deadline(delay):
                current_mono[0] += max(delay, 0.001)

            client = refresh.RefreshDClient(
                rpc_url="http://127.0.0.1:8547",
                output_dir=out_dir,
                rate_limit=10.0,
                clock_fn=lambda: current_mono[0],
                sleep_fn=advance_to_deadline,
                cap=10,
                deadline_monotonic=100.05,
            )
            client.last_call_monotonic = 100.0
            with self.assertRaisesRegex(nr.ProbeInterrupted, "DEADLINE_REACHED"):
                client._fetch_latest_head_locked()
            self.assertEqual(client.attempts_count, 0)

    def test_locked_refresh_rechecks_health_before_rpc(self):
        """A failed local health check after rate wait blocks the head request."""
        with tempfile.TemporaryDirectory() as temp:
            out_dir = Path(temp)
            client = refresh.RefreshDClient(
                rpc_url="http://127.0.0.1:8547",
                output_dir=out_dir,
                cap=10,
            )
            client.guard.health_fn = lambda: {"load_per_cpu": 0.1, "mem_available_bytes": 1}
            client.guard.disk_usage_fn = lambda _p: mock.Mock(total=1000, free=500)
            client._opener.open = mock.Mock(side_effect=AssertionError("RPC must not be sent"))
            with self.assertRaisesRegex(RuntimeError, "HEALTH_MEMORY_LOW"):
                client._fetch_latest_head_locked()
            self.assertEqual(client.attempts_count, 0)
            client._opener.open.assert_not_called()

    def test_locked_refresh_clips_timeout_to_run_deadline(self):
        """The inner head RPC cannot outlive the one-hour run deadline."""
        import io
        import time as pytime
        with tempfile.TemporaryDirectory() as temp:
            out_dir = Path(temp)
            current_mono = [100.0]
            client = refresh.RefreshDClient(
                rpc_url="http://127.0.0.1:8547",
                output_dir=out_dir,
                rate_limit=None,
                clock_fn=lambda: current_mono[0],
                deadline_monotonic=100.05,
                cap=10,
            )
            client.guard.health_fn = lambda: {"load_per_cpu": 0.1, "mem_available_bytes": 10 * 1024**3}
            client.guard.disk_usage_fn = lambda _p: mock.Mock(total=1000, free=500)
            seen = {}

            def mock_open(request, timeout=None):
                seen["timeout"] = timeout
                body = json.loads(request.data.decode("utf-8"))
                payload = {"jsonrpc": "2.0", "id": body["id"], "result": {
                    "hash": "0x" + "d" * 64,
                    "timestamp": hex(int(pytime.time())),
                }}
                response = io.BytesIO(json.dumps(payload).encode("utf-8"))
                response.status = 200
                response.__enter__ = lambda *a: response
                response.__exit__ = lambda *a: None
                return response

            client._opener.open = mock_open
            result = client._fetch_latest_head_locked()
            self.assertTrue(result["ok"])
            self.assertAlmostEqual(seen["timeout"], 0.05, places=6)

    def test_consecutive_20_plus_business_calls(self):
        """Consecutive 25 business calls advance head smoothly without deadlock, respecting caps."""
        import io
        with tempfile.TemporaryDirectory() as temp:
            out_dir = Path(temp)
            current_time = [1000.0]

            def advance_time(d):
                current_time[0] += max(d, 0.001)

            client = refresh.RefreshDClient(
                rpc_url="http://127.0.0.1:8547",
                output_dir=out_dir,
                rate_limit=10.0,
                cap=100,
                clock_fn=lambda: current_time[0],
                wall_fn=lambda: current_time[0],
                sleep_fn=advance_time,
            )
            client.guard.health_fn = lambda: {"load_per_cpu": 0.1, "mem_available_bytes": 10 * 1024**3}
            client.guard.disk_usage_fn = lambda _p: mock.Mock(total=1000, free=500)

            # Seed initial head at t=1000
            client.guard.seed_head({
                "hash": "0x" + "0" * 64,
                "timestamp": hex(int(current_time[0])),
            })

            def mock_open(req, timeout=None):
                body = json.loads(req.data.decode("utf-8"))
                method = body["method"]
                # Advance time by 0.05s per call
                current_time[0] += 0.05
                if method == "eth_getBlockByNumber":
                    resp_data = {"jsonrpc": "2.0", "id": body["id"], "result": {"hash": f"0x{int(current_time[0]):064x}", "timestamp": hex(int(current_time[0]))}}
                else:
                    resp_data = {"jsonrpc": "2.0", "id": body["id"], "result": f"0x{body['id']:08x}"}
                raw = json.dumps(resp_data).encode("utf-8")
                m = io.BytesIO(raw)
                m.status = 200
                m.__enter__ = lambda *a: m
                m.__exit__ = lambda *a: None
                return m

            client._opener.open = mock_open

            # Execute 25 business calls consecutively
            for i in range(25):
                res = client.call_raw("eth_call", [{"to": "0x" + "1" * 40, "data": "0x"}, "latest"])
                self.assertTrue(res.get("ok"))
                # Verify head age never exceeds 2.0s
                age = current_time[0] - client.guard.head_timestamp
                self.assertLessEqual(age, 2.0)

            self.assertGreaterEqual(client.attempts_count, 25)
            self.assertLessEqual(client.attempts_count, 100)


if __name__ == "__main__":
    unittest.main()
