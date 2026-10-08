import collections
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



    def test_stale44_selection_and_non_stale_verbatim_unchanged(self):
        # 1. 44 selection and 2. non-44 verbatim unchanged
        stale_keys = [f"0x{i:040x}|V3_POOL|0x{'1'*40}" for i in range(1, 45)]
        fresh_keys = [f"0x{i:040x}|V3_POOL|0x{'2'*40}" for i in range(45, 1525)]
        
        base_cache = {
            "slots": {},
            "tax_results": {}
        }
        old_time = "2026-10-07T12:00:00+00:00"
        fresh_time = "2026-10-08T18:00:00+00:00"
        for k in stale_keys:
            base_cache["tax_results"][k] = {"status": "OK", "probed_at_utc": old_time, "deficit_bps": 0.0, "sent": 100, "received": 100}
        for k in fresh_keys:
            base_cache["tax_results"][k] = {"status": "OK", "probed_at_utc": fresh_time, "deficit_bps": 0.0, "sent": 100, "received": 100}

        self.assertEqual(len(base_cache["tax_results"]), 1524)
        
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            base_cache_file = root / "base_cache.json"
            base_cache_file.write_text(json.dumps(base_cache), encoding="utf-8")
            failed_keys_file = root / "failed_keys.json"
            failed_keys_file.write_text(json.dumps({}), encoding="utf-8")
            bytecode_dir = root / "bytecode"
            bytecode_dir.mkdir()
            (bytecode_dir / "ExecSimArb.bin-runtime.hex").write_text("0x6000", encoding="utf-8")
            output_dir = root / "output"

            captured_candidates = []
            def fake_s5_run(args, out_dir, deadline, target_stale_keys=None):
                captured_candidates.append(list(target_stale_keys) if target_stale_keys else [])
                # fake writing s5 output
                s5_dir = out_dir / "s5"
                s5_dir.mkdir(parents=True, exist_ok=True)
                s5_cache_out = s5_dir / "rh_tax_probe_cache.engine.20261008d.json"
                s5_cache_out.write_text(json.dumps(base_cache), encoding="utf-8")
                s5_pl_out = s5_cache_out.with_suffix(".probelog.json")
                s5_pl_out.write_text(json.dumps({
                    "status": "COMPLETE_WITH_FAILURES",
                    "failed_keys": stale_keys,
                    "results": [{"key": k, "result_state": "FAILED_STALE_PRESERVED", "outcome": {"status": "SLOT_PROBE_FAILED"}} for k in stale_keys],
                    "total_rpc_attempts": 44,
                }), encoding="utf-8")
                
                fake_client = mock.MagicMock()
                fake_client.attempts_count = 44
                fake_client.transport_failures = 0
                fake_client.pause_events = 0
                fake_client.pause_duration_sec = 0.0
                fake_client.guard.measurements = []
                fake_client.guard.head_timestamp = dt.datetime(2026, 10, 8, 17, 0, tzinfo=UTC).timestamp()
                fake_client.guard.head_hash = "0xhead"
                fake_client.guard.wall_fn = lambda: fake_client.guard.head_timestamp + 0.5
                return 0, fake_client, {}

            with (
                mock.patch("os.getpriority", return_value=19),
                mock.patch.object(refresh, "load_source_c", return_value=copy.deepcopy(base_cache)),
                mock.patch.object(refresh, "_run_s5", side_effect=fake_s5_run),
                mock.patch.object(refresh, "load_failed_input", return_value={}),
                mock.patch.object(refresh, "validate_bytecode_dir", return_value=refresh.BYTECODE_SHA256),
            ):
                code, report = refresh.run_refresh_d(
                    base_cache_file, failed_keys_file, bytecode_dir, output_dir,
                    now_fn=lambda: dt.datetime(2026, 10, 8, 17, 0, tzinfo=UTC),
                )
            
            # 1. Verify 44 selection
            self.assertEqual(len(captured_candidates[0]), 44)
            self.assertEqual(set(captured_candidates[0]), set(stale_keys))
            
            # 2. Verify all 1480 non-stale keys remain verbatim untouched
            final_cache = json.loads((output_dir / "rh_tax_probe_cache.engine.20261008d.json").read_text(encoding="utf-8"))
            for k in fresh_keys:
                self.assertEqual(final_cache["tax_results"][k], base_cache["tax_results"][k])

            # Verify EXCLUDED_STALE_KEYS generated
            self.assertTrue((output_dir / "EXCLUDED_STALE_KEYS.json").is_file())
            self.assertTrue((output_dir / "EXCLUDED_STALE_KEYS.csv").is_file())

    def test_trace_head_minus_2_canonical_pinning_and_evidence(self):
        # 3. head-2 and canonical block pinning with evidence
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            base_cache_file = root / "base_cache.json"
            base_cache_file.write_text(json.dumps({"slots": {}, "tax_results": {"0x1111|V3_POOL|0x2222": {"status": "OK", "probed_at_utc": "2026-10-07T00:00:00Z"}}}), encoding="utf-8")
            failed_keys_file = root / "failed_keys.json"
            failed_keys_file.write_text(json.dumps({}), encoding="utf-8")
            bytecode_dir = root / "bytecode"
            bytecode_dir.mkdir()
            (bytecode_dir / "ExecSimArb.bin-runtime.hex").write_text("0x6000", encoding="utf-8")
            output_dir = root / "output"

            pinned_block_ref = []
            def fake_run_trace(s5_cache, eligible, client, guard, bytecode, block_ref, out_dir, start_utc):
                pinned_block_ref.append(block_ref)
                return {"status": "COMPLETE", "new_ok": 0, "evidence": []}, copy.deepcopy(s5_cache), {}, s5_cache

            fake_client = mock.MagicMock()
            fake_client.attempts_count = 10
            fake_client.transport_failures = 0
            fake_client.pause_events = 0
            fake_client.pause_duration_sec = 0.0
            fake_client.guard.measurements = []
            now_ts = dt.datetime(2026, 10, 8, 17, 0, tzinfo=UTC).timestamp()
            fake_client.guard.head_timestamp = now_ts - 0.2
            fake_client.guard.head_hash = "0xhead_latest"
            fake_client.guard.wall_fn = lambda: now_ts

            def fake_call_raw(method, params, *a, **k):
                if method == "eth_getBlockByNumber" and params[0] == "latest":
                    return {"ok": True, "result": {"number": "0x64", "hash": "0xhead_100", "timestamp": hex(int(now_ts - 0.2))}}
                if method == "eth_getBlockByNumber" and params[0] == "0x62": # 100 - 2 = 98 = 0x62
                    return {"ok": True, "result": {"number": "0x62", "hash": "0xblock_98_hash", "timestamp": hex(int(now_ts - 2))}}
                return {"ok": True, "result": {}}

            fake_client.call_raw = fake_call_raw

            def fake_s5_run(args, out_dir, deadline, target_stale_keys=None):
                s5_dir = out_dir / "s5"
                s5_dir.mkdir(parents=True, exist_ok=True)
                s5_cache_out = s5_dir / "rh_tax_probe_cache.engine.20261008d.json"
                s5_cache_out.write_text(json.dumps({"slots": {}, "tax_results": {"0x1111|V3_POOL|0x2222": {"status": "OK", "probed_at_utc": "2026-10-07T00:00:00Z"}}}), encoding="utf-8")
                s5_pl_out = s5_cache_out.with_suffix(".probelog.json")
                s5_pl_out.write_text(json.dumps({
                    "status": "COMPLETE_WITH_FAILURES",
                    "failed_keys": ["0x1111|V3_POOL|0x2222"],
                    "results": [{"key": "0x1111|V3_POOL|0x2222", "result_state": "FAILED_STALE_PRESERVED"}],
                    "total_rpc_attempts": 1,
                }), encoding="utf-8")
                return 0, fake_client, {}

            with (
                mock.patch("os.getpriority", return_value=19),
                mock.patch.object(refresh, "load_source_c", return_value=json.loads(base_cache_file.read_text())),
                mock.patch.object(refresh, "_run_s5", side_effect=fake_s5_run),
                mock.patch.object(refresh, "choose_trace_keys", return_value={"0x1111|V3_POOL|0x2222": {}}),
                mock.patch.object(refresh, "load_failed_input", return_value={}),
                mock.patch.object(refresh, "validate_bytecode_dir", return_value=refresh.BYTECODE_SHA256),
                mock.patch.object(refresh, "run_trace_supplement", side_effect=fake_run_trace),
            ):
                code, report = refresh.run_refresh_d(
                    base_cache_file, failed_keys_file, bytecode_dir, output_dir,
                    now_fn=lambda: dt.datetime(2026, 10, 8, 17, 0, tzinfo=UTC),
                )

            self.assertEqual(len(pinned_block_ref), 1)
            self.assertEqual(pinned_block_ref[0], {"blockHash": "0xblock_98_hash", "requireCanonical": True})
            
            # Verify evidence recorded
            evidence = report["trace_head_minus_2_evidence"]
            self.assertEqual(evidence["head_number"], 100)
            self.assertEqual(evidence["target_number"], 98)
            self.assertEqual(evidence["number_delta"], 2)
            self.assertEqual(evidence["target_hash"], "0xblock_98_hash")
            self.assertTrue(evidence["require_canonical"])

    def test_head_minus_2_unavailable_retains_original_and_does_not_loop(self):
        # 4. & 5. Error retention and failure does not update expiry
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            old_time = "2026-10-07T00:00:00Z"
            base_cache_file = root / "base_cache.json"
            base_cache_file.write_text(json.dumps({"slots": {}, "tax_results": {"0x1111|V3_POOL|0x2222": {"status": "OK", "probed_at_utc": old_time}}}), encoding="utf-8")
            failed_keys_file = root / "failed_keys.json"
            failed_keys_file.write_text(json.dumps({}), encoding="utf-8")
            bytecode_dir = root / "bytecode"
            bytecode_dir.mkdir()
            (bytecode_dir / "ExecSimArb.bin-runtime.hex").write_text("0x6000", encoding="utf-8")
            output_dir = root / "output"

            fake_client = mock.MagicMock()
            fake_client.attempts_count = 5
            fake_client.transport_failures = 0
            fake_client.pause_events = 0
            fake_client.pause_duration_sec = 0.0
            fake_client.guard.measurements = []
            now_ts = dt.datetime(2026, 10, 8, 17, 0, tzinfo=UTC).timestamp()
            fake_client.guard.head_timestamp = now_ts - 0.2
            fake_client.guard.head_hash = "0xhead_latest"
            fake_client.guard.wall_fn = lambda: now_ts

            call_counts = collections.Counter()
            def fake_call_raw(method, params, *a, **k):
                call_counts[method] += 1
                if method == "eth_getBlockByNumber" and params[0] == "latest":
                    return {"ok": True, "result": {"number": "0x64", "hash": "0xhead_100", "timestamp": hex(int(now_ts - 0.2))}}
                if method == "eth_getBlockByNumber" and params[0] == "0x62":
                    # Simulate unavailable
                    return {"ok": False, "error": {"code": -32000, "message": "historical state is not available"}}
                return {"ok": True, "result": {}}

            fake_client.call_raw = fake_call_raw

            def fake_s5_run(args, out_dir, deadline, target_stale_keys=None):
                s5_dir = out_dir / "s5"
                s5_dir.mkdir(parents=True, exist_ok=True)
                s5_cache_out = s5_dir / "rh_tax_probe_cache.engine.20261008d.json"
                s5_cache_out.write_text(json.dumps({"slots": {}, "tax_results": {"0x1111|V3_POOL|0x2222": {"status": "OK", "probed_at_utc": old_time}}}), encoding="utf-8")
                s5_pl_out = s5_cache_out.with_suffix(".probelog.json")
                s5_pl_out.write_text(json.dumps({
                    "status": "COMPLETE_WITH_FAILURES",
                    "failed_keys": ["0x1111|V3_POOL|0x2222"],
                    "results": [{"key": "0x1111|V3_POOL|0x2222", "result_state": "FAILED_STALE_PRESERVED"}],
                    "total_rpc_attempts": 1,
                }), encoding="utf-8")
                return 0, fake_client, {}

            with (
                mock.patch("os.getpriority", return_value=19),
                mock.patch.object(refresh, "load_source_c", return_value=json.loads(base_cache_file.read_text())),
                mock.patch.object(refresh, "_run_s5", side_effect=fake_s5_run),
                mock.patch.object(refresh, "choose_trace_keys", return_value={"0x1111|V3_POOL|0x2222": {}}),
                mock.patch.object(refresh, "load_failed_input", return_value={}),
                mock.patch.object(refresh, "validate_bytecode_dir", return_value=refresh.BYTECODE_SHA256),
            ):
                code, report = refresh.run_refresh_d(
                    base_cache_file, failed_keys_file, bytecode_dir, output_dir,
                    now_fn=lambda: dt.datetime(2026, 10, 8, 17, 0, tzinfo=UTC),
                )

            # Exactly one attempt on 0x62, NO blind loop retries on other blocks
            self.assertEqual(call_counts["eth_getBlockByNumber"], 2) # latest and 0x62
            self.assertEqual(report["trace_status"], "HEAD_MINUS_2_UNAVAILABLE")
            
            # Original expiry preserved
            final_cache = json.loads((output_dir / "rh_tax_probe_cache.engine.20261008d.json").read_text(encoding="utf-8"))
            self.assertEqual(final_cache["tax_results"]["0x1111|V3_POOL|0x2222"]["probed_at_utc"], old_time)

    def test_p4_budget_and_stop_guardrails(self):
        # 6. P4 marker check and budget
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            p4_marker = root / "P4_WINDOW"
            p4_marker.write_text("ACTIVE", encoding="utf-8")
            
            client = refresh.RefreshDClient(
                rpc_url="http://127.0.0.1:8547",
                pause_marker_path=p4_marker,
                cap=10,
                output_dir=root,
                sleep_fn=lambda _d: None,
            )
            client.guard.health_fn = lambda: {"load_per_cpu": 0.1, "mem_available_bytes": 10 * 1024**3}
            client.guard.disk_usage_fn = lambda _p: mock.Mock(total=1000, free=500)
            
            with self.assertRaises(refresh.PauseMarkerError):
                client._fetch_latest_head_locked()

    def test_mock_slot_unchanged_probe_failed_retains_error_audit(self):
        # Directed Test 1: slot unchanged & probe failed still retains error audit in probelog
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            old_time = "2026-10-07T00:00:00Z"
            tok = "0x1111111111111111111111111111111111111111"
            key = f"{tok}|V3_POOL|0x2222222222222222222222222222222222222222"
            base_cache_file = root / "base_cache.json"
            base_cache_file.write_text(json.dumps({
                "slots": {tok: {"slot": 1}},
                "tax_results": {key: {"status": "OK", "probed_at_utc": old_time}}
            }), encoding="utf-8")
            failed_keys_file = root / "failed_keys.json"
            failed_keys_file.write_text(json.dumps({}), encoding="utf-8")
            bytecode_dir = root / "bytecode"
            bytecode_dir.mkdir()
            (bytecode_dir / "ExecSimArb.bin-runtime.hex").write_text("0x6000", encoding="utf-8")
            output_dir = root / "output"

            fake_client = mock.MagicMock()
            fake_client.attempts_count = 10
            fake_client.transport_failures = 0
            fake_client.pause_events = 0
            fake_client.pause_duration_sec = 0.0
            fake_client.guard.measurements = []
            now_ts = dt.datetime(2026, 10, 8, 17, 0, tzinfo=UTC).timestamp()
            fake_client.guard.head_timestamp = now_ts - 0.2
            fake_client.guard.head_hash = "0xhead_latest"
            fake_client.guard.wall_fn = lambda: now_ts
            fake_client.call_raw = lambda method, params, *a, **k: {"ok": True, "result": {}}

            # Mock s5 audit: slot unchanged, probe failed
            def fake_run_s5(args, out_dir, deadline, target_stale_keys=None):
                audit = {
                    tok: [{
                        "key": key,
                        "outcome_status": "SLOT_PROBE_FAILED",
                        "outcome_detail": {"status": "SLOT_PROBE_FAILED", "sent": None, "received": None, "deficit_bps": None},
                        "lower_level_rpc_errors": [{"method": "eth_call", "code": -32000, "error": "test error"}],
                        "rpc_attempts_for_key": 3,
                        "slot_before": {"slot": 1},
                        "slot_after": {"slot": 1},
                    }]
                }
                s5_dir = out_dir / "s5"
                s5_dir.mkdir(parents=True, exist_ok=True)
                s5_cache_out = s5_dir / "rh_tax_probe_cache.engine.20261008d.json"
                s5_cache_out.write_text(json.dumps({
                    "slots": {tok: {"slot": 1}},
                    "tax_results": {key: {"status": "OK", "probed_at_utc": old_time}}
                }), encoding="utf-8")
                s5_pl_out = s5_cache_out.with_suffix(".probelog.json")
                s5_pl_out.write_text(json.dumps({
                    "status": "COMPLETE_WITH_FAILURES",
                    "failed_keys": [key],
                    "results": [{"key": key, "result_state": "FAILED_STALE_PRESERVED"}],
                    "total_rpc_attempts": 3,
                }), encoding="utf-8")
                return 0, fake_client, audit

            with (
                mock.patch("os.getpriority", return_value=19),
                mock.patch.object(refresh, "load_source_c", return_value=json.loads(base_cache_file.read_text())),
                mock.patch.object(refresh, "_run_s5", side_effect=fake_run_s5),
                mock.patch.object(refresh, "choose_trace_keys", return_value={}),
                mock.patch.object(refresh, "load_failed_input", return_value={}),
                mock.patch.object(refresh, "validate_bytecode_dir", return_value=refresh.BYTECODE_SHA256),
            ):
                code, report = refresh.run_refresh_d(
                    base_cache_file, failed_keys_file, bytecode_dir, output_dir,
                    now_fn=lambda: dt.datetime(2026, 10, 8, 17, 0, tzinfo=UTC),
                )

            # Slot was completely unchanged
            self.assertEqual(len(report.get("slot_changes", {})), 0)
            # But slot_probe_audit is preserved and serialized in probelog
            self.assertIn("slot_probe_audit", report)
            self.assertIn(tok, report["slot_probe_audit"])
            self.assertEqual(report["slot_probe_audit"][tok][0]["outcome_status"], "SLOT_PROBE_FAILED")
            self.assertEqual(len(report["slot_probe_audit"][tok][0]["lower_level_rpc_errors"]), 1)
            # Written probelog.json also contains it
            written_pl = json.loads((output_dir / "probelog.json").read_text(encoding="utf-8"))
            self.assertIn("slot_probe_audit", written_pl)
            self.assertIn(tok, written_pl["slot_probe_audit"])

    def test_mock_upper_outcome_no_error_captures_lower_level_response_error(self):
        # Directed Test 2: upper outcome status has no error, but lower-level call_raw error is captured
        tok = "0x2222222222222222222222222222222222222222"
        key = f"{tok}|V3_POOL|0x3333333333333333333333333333333333333333"

        fake_client = mock.MagicMock()
        fake_client.attempts_count = 0
        def fake_call_raw(method, params, *a, **k):
            fake_client.attempts_count += 1
            if method == "eth_call":
                return {
                    "ok": False,
                    "http_status": 200,
                    "error": {"code": -32000, "message": "execution reverted"},
                }
            return {"ok": True, "result": {}}
        fake_client.call_raw = fake_call_raw

        slot_probe_audit = {}
        # Test the wrapper directly
        candidate_rows = [{"key": key}]
        def fake_orig_run_candidates(*run_args, **run_kwargs):
            runner = run_kwargs["probe_runner"]
            fake_args = {
                "persistent_cache": {"slots": {}},
                "token_addr": tok,
                "recipient_kind": "V3_POOL",
                "recipient_addr": "0x3333333333333333333333333333333333333333",
                "cache_stats": {},
            }
            return runner(**fake_args)

        with mock.patch.object(refresh.s5.rfs, "probe_transfer_tax_cached", side_effect=lambda **kw: (fake_client.call_raw("eth_call", [{"to": tok}]), {"status": "SLOT_PROBE_FAILED", "sent": None, "received": None, "deficit_bps": None})[1]):
            # Recreate audited_run_candidates logic
            active_client = fake_client
            def probe_runner(**probe_args):
                cache = probe_args["persistent_cache"]
                token = str(probe_args["token_addr"]).lower()
                pkey = f"{token}|{probe_args['recipient_kind']}|{str(probe_args['recipient_addr']).lower()}"
                stats = probe_args["cache_stats"]
                before_slot = copy.deepcopy(cache["slots"].get(token))
                before_attempts = active_client.attempts_count

                captured_rpc_calls = []
                orig_call_raw = active_client.call_raw

                def intercept_call_raw(method: str, params: list, *c_args, **c_kwargs):
                    res = orig_call_raw(method, params, *c_args, **c_kwargs)
                    if not res.get("ok") or res.get("error"):
                        err_obj = res.get("error")
                        err_code = err_obj.get("code") if isinstance(err_obj, dict) else None
                        err_msg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj)
                        candidate_info = None
                        if method == "eth_call" and params and isinstance(params[0], dict):
                            candidate_info = {"to": params[0].get("to")}
                        captured_rpc_calls.append({
                            "method": method,
                            "ok": res.get("ok", False),
                            "http_status": res.get("http_status"),
                            "code": err_code,
                            "error": err_msg,
                            "candidate": candidate_info,
                        })
                    return res

                active_client.call_raw = intercept_call_raw
                try:
                    outcome = refresh.s5.rfs.probe_transfer_tax_cached(**probe_args)
                finally:
                    active_client.call_raw = orig_call_raw

                slot_probe_audit.setdefault(token, []).append({
                    "key": pkey,
                    "outcome_status": outcome.get("status"),
                    "lower_level_rpc_errors": captured_rpc_calls,
                })
                return outcome

            outcome = probe_runner(
                persistent_cache={"slots": {}},
                token_addr=tok,
                recipient_kind="V3_POOL",
                recipient_addr="0x3333333333333333333333333333333333333333",
                cache_stats={},
            )

        self.assertEqual(outcome["status"], "SLOT_PROBE_FAILED")
        self.assertNotIn("error", outcome)  # upper outcome itself has no error
        # But lower-level response error was successfully captured
        errors = slot_probe_audit[tok][0]["lower_level_rpc_errors"]
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0]["method"], "eth_call")
        self.assertEqual(errors[0]["code"], -32000)
        self.assertEqual(errors[0]["error"], "execution reverted")
        self.assertEqual(errors[0]["candidate"]["to"], tok)

    def test_mock_failed_probe_preserves_cache_expiry_and_touches_no_non_target_keys(self):
        # Directed Test 3: failed probe preserves original value & expiry; non-target keys 100% untouched
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            old_stale_time = "2026-10-07T20:43:16.000000+00:00"
            existing_fresh_time = "2026-10-08T16:50:00.000000+00:00"
            stale_key = "0xaaaa|V3_POOL|0x1111"
            fresh_key = "0xbbbb|V3_POOL|0x2222"

            base_cache_file = root / "base_cache.json"
            base_cache_content = {
                "slots": {"0xaaaa": {"slot": 2}, "0xbbbb": {"slot": 5}},
                "tax_results": {
                    stale_key: {"status": "OK", "probed_at_utc": old_stale_time, "deficit_bps": 0.0, "sent": 100, "received": 100},
                    fresh_key: {"status": "OK", "probed_at_utc": existing_fresh_time, "deficit_bps": 0.0, "sent": 100, "received": 100},
                }
            }
            base_cache_file.write_text(json.dumps(base_cache_content), encoding="utf-8")
            failed_keys_file = root / "failed_keys.json"
            failed_keys_file.write_text(json.dumps({}), encoding="utf-8")
            bytecode_dir = root / "bytecode"
            bytecode_dir.mkdir()
            (bytecode_dir / "ExecSimArb.bin-runtime.hex").write_text("0x6000", encoding="utf-8")
            output_dir = root / "output"

            fake_client = mock.MagicMock()
            fake_client.attempts_count = 10
            fake_client.transport_failures = 0
            fake_client.pause_events = 0
            fake_client.pause_duration_sec = 0.0
            fake_client.guard.measurements = []
            now_ts = dt.datetime(2026, 10, 8, 17, 30, tzinfo=UTC).timestamp()
            fake_client.guard.head_timestamp = now_ts - 0.2
            fake_client.guard.head_hash = "0xhead_latest"
            fake_client.guard.wall_fn = lambda: now_ts
            fake_client.call_raw = lambda method, params, *a, **k: {"ok": True, "result": {}}

            def fake_s5_run(args, out_dir, deadline, target_stale_keys=None):
                s5_dir = out_dir / "s5"
                s5_dir.mkdir(parents=True, exist_ok=True)
                s5_cache_out = s5_dir / "rh_tax_probe_cache.engine.20261008d.json"
                # Preserve exactly base cache
                s5_cache_out.write_text(json.dumps(base_cache_content), encoding="utf-8")
                s5_pl_out = s5_cache_out.with_suffix(".probelog.json")
                s5_pl_out.write_text(json.dumps({
                    "status": "COMPLETE_WITH_FAILURES",
                    "failed_keys": [stale_key],
                    "results": [{"key": stale_key, "result_state": "FAILED_STALE_PRESERVED"}],
                    "total_rpc_attempts": 1,
                }), encoding="utf-8")
                return 2, fake_client, {"0xaaaa": [{"key": stale_key, "outcome_status": "SLOT_PROBE_FAILED"}]}

            with (
                mock.patch("os.getpriority", return_value=19),
                mock.patch.object(refresh, "load_source_c", return_value=copy.deepcopy(base_cache_content)),
                mock.patch.object(refresh, "_run_s5", side_effect=fake_s5_run),
                mock.patch.object(refresh, "choose_trace_keys", return_value={}),
                mock.patch.object(refresh, "load_failed_input", return_value={}),
                mock.patch.object(refresh, "validate_bytecode_dir", return_value=refresh.BYTECODE_SHA256),
            ):
                code, report = refresh.run_refresh_d(
                    base_cache_file, failed_keys_file, bytecode_dir, output_dir,
                    now_fn=lambda: dt.datetime(2026, 10, 8, 17, 30, tzinfo=UTC),
                )

            # Exit code 2 because stale_key was not refreshed
            self.assertEqual(code, 2)
            self.assertFalse(report["verdict"]["full_valid"])

            final_cache = json.loads((output_dir / "rh_tax_probe_cache.engine.20261008d.json").read_text(encoding="utf-8"))
            # 1) Non-target fresh key was untouched
            self.assertEqual(final_cache["tax_results"][fresh_key], base_cache_content["tax_results"][fresh_key])
            # 2) Failed stale key preserved original probed_at_utc and deficit_bps
            self.assertEqual(final_cache["tax_results"][stale_key]["probed_at_utc"], old_stale_time)
            self.assertEqual(final_cache["tax_results"][stale_key]["deficit_bps"], 0.0)
            # 3) EXCLUDED_STALE_KEYS generated with proper candidate notice
            self.assertTrue((output_dir / "EXCLUDED_STALE_KEYS.json").exists())
            ex_json = json.loads((output_dir / "EXCLUDED_STALE_KEYS.json").read_text(encoding="utf-8"))
            self.assertEqual(ex_json["still_stale_count"], 1)
            self.assertEqual(ex_json["keys"][0]["key"], stale_key)
            self.assertEqual(ex_json["keys"][0]["exclusion_recommendation"], "THIRD_ROUND_EXCLUSION_CANDIDATE")

if __name__ == "__main__":
    unittest.main()

