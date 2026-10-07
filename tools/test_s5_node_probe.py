#!/usr/bin/env python3
"""Local-only regression tests for T-004 transport and checkpoint behavior."""
from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from tools import r13h4_exec_sim, radar_full_scanner as rfs, rh_tax_probe_cache as cache_mod, run_probe_s5
from tools.node_readonly_rpc_client import (
    BudgetExceeded,
    DisallowedRpcMethodError,
    NodeReadOnlyRpcClient,
    PauseMarkerError,
    ProbeInterrupted,
    TransportFailure,
)


TOKEN = "0x1111111111111111111111111111111111111111"
RECIPIENT = "0x2222222222222222222222222222222222222222"
KEY = f"{TOKEN}|V2_PAIR|{RECIPIENT}"


def _external_temp(prefix: str) -> Path:
    base = Path(os.environ["TMPDIR"])
    base.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=prefix, dir=base))


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps = []

    def clock(self) -> float:
        return self.now

    def sleep(self, duration: float) -> None:
        self.sleeps.append(duration)
        self.now += duration


class _RpcServer:
    def __init__(self, responder):
        self.count = 0
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers["Content-Length"])
                request = json.loads(self.rfile.read(length))
                owner.count += 1
                status, body = responder(owner.count, request)
                encoded = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def log_message(self, *_args):
                return

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


class TestNodeReadonlyRpcClient(unittest.TestCase):
    def test_loopback_http_returns_legacy_call_raw_schema(self):
        server = _RpcServer(lambda _n, req: (200, {"jsonrpc": "2.0", "id": req["id"], "result": "0x2a"}))
        try:
            client = NodeReadOnlyRpcClient(server.url, pause_marker_path="")
            result = client.call_raw("eth_call", [{"to": TOKEN}, "latest"])
            self.assertEqual(set(result), {"ok", "http_status", "latency_ms", "result", "error", "sha256", "cu_cost"})
            self.assertEqual((result["ok"], result["http_status"], result["result"], result["cu_cost"]), (True, 200, "0x2a", 26))
            self.assertTrue(client.cu_cost_is_estimate)
            self.assertEqual(client.attempts_count, 1)
        finally:
            server.close()

    def test_failed_http_attempt_consumes_hard_cap(self):
        server = _RpcServer(lambda _n, _req: (503, {"error": "unavailable"}))
        try:
            client = NodeReadOnlyRpcClient(server.url, cap=1, pause_marker_path="")
            first = client.call_raw("eth_call", [])
            self.assertFalse(first["ok"])
            self.assertEqual(client.attempts_count, 1)
            with self.assertRaises(BudgetExceeded):
                client.call_raw("eth_call", [])
            self.assertEqual(server.count, 1)
            self.assertEqual(client.attempts_count, 1)
        finally:
            server.close()

    def test_redirect_is_not_followed_or_counted_as_a_second_send(self):
        server = _RpcServer(lambda _n, _req: (302, {"error": "redirect"}))
        try:
            # The server emits a Location header through a small wrapper so no external
            # endpoint is ever contacted; the client must treat the redirect as failure.
            original = server.server.RequestHandlerClass.do_POST

            def redirect(self):
                length = int(self.headers["Content-Length"])
                json.loads(self.rfile.read(length))
                server.count += 1
                self.send_response(302)
                self.send_header("Location", "https://example.invalid/third-party")
                self.send_header("Content-Length", "0")
                self.end_headers()

            server.server.RequestHandlerClass.do_POST = redirect
            client = NodeReadOnlyRpcClient(server.url, cap=4, pause_marker_path="")
            response = client.call_raw("eth_call", [])
            self.assertFalse(response["ok"])
            self.assertEqual(response["http_status"], 302)
            self.assertEqual(server.count, 1)
            self.assertEqual(client.attempts_count, 1)
            self.assertEqual(client.transport_failures, 1)
            with self.assertRaises(TransportFailure):
                client.call_raw("eth_call", [])
            self.assertEqual(server.count, 1)
        finally:
            server.server.RequestHandlerClass.do_POST = original
            server.close()

    def test_json_rpc_error_keeps_original_slot_search_continuation(self):
        def respond(number, request):
            if number == 1:
                return 200, {"jsonrpc": "2.0", "id": request["id"], "error": {"code": -32000, "message": "slot revert"}}
            return 200, {"jsonrpc": "2.0", "id": request["id"], "result": "0x499602d2"}

        server = _RpcServer(respond)
        try:
            client = NodeReadOnlyRpcClient(server.url, cap=4, pause_marker_path="")
            slot, _key, note = r13h4_exec_sim.probe_storage_slot(client, TOKEN, RECIPIENT, max_slots=3)
            self.assertEqual(slot, 1)
            self.assertIn("slot 1", note)
            self.assertEqual(server.count, 2)
            self.assertEqual(client.transport_failures, 0)
        finally:
            server.close()

    def test_default_ignores_legacy_ats_endpoint_and_rejects_remote_urls(self):
        with mock.patch.dict(os.environ, {"ATS_RPC_URL": "https://example.invalid/v2/secret"}, clear=False):
            os.environ.pop("RH_NODE_RPC_URL", None)
            client = NodeReadOnlyRpcClient(pause_marker_path=None)
        self.assertEqual(client.rpc_url, "http://127.0.0.1:8547")
        for rate in (0, float("nan"), float("inf"), float("-inf")):
            with self.subTest(rate=rate), self.assertRaises(ValueError):
                NodeReadOnlyRpcClient(rate_limit=rate)
        for url in ("https://127.0.0.1:8547", "http://example.com:8547", "http://user:pass@127.0.0.1:8547"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                NodeReadOnlyRpcClient(url)

    def test_pause_appearing_during_rate_wait_forces_pause_and_rate_recheck(self):
        server = _RpcServer(lambda _n, req: (200, {"jsonrpc": "2.0", "id": req["id"], "result": "0x1"}))
        marker = _external_temp("s5-pause-") / "P4_WINDOW"
        clock = _Clock()
        sleep_calls = 0
        marker_present = {"value": False}
        original_stat = Path.stat

        def marker_stat(path, *args, **kwargs):
            if path == marker:
                if marker_present["value"]:
                    return object()
                raise FileNotFoundError(path)
            return original_stat(path, *args, **kwargs)

        def wakeable_sleep(duration):
            nonlocal sleep_calls
            sleep_calls += 1
            if sleep_calls == 1:
                marker_present["value"] = True
                clock.now += 0.1  # interrupted/early wake before rate interval elapsed
            elif marker_present["value"]:
                marker_present["value"] = False
                clock.now += 0.1
            else:
                clock.now += duration

        try:
            with mock.patch.object(Path, "stat", marker_stat):
                client = NodeReadOnlyRpcClient(server.url, rate_limit=2, pause_marker_path=marker,
                                               pause_check_interval=0.05, clock_fn=clock.clock, sleep_fn=wakeable_sleep)
                client.call_raw("eth_call", [])
                client.call_raw("eth_call", [])
            self.assertEqual(server.count, 2)
            self.assertEqual(client.pause_events, 1)
            self.assertEqual(sleep_calls, 3)
            self.assertAlmostEqual(clock.now, 0.5, places=6)
        finally:
            server.close()

    def test_pause_marker_stat_error_fails_closed_and_cancellation_sends_nothing(self):
        server = _RpcServer(lambda _n, req: (200, {"jsonrpc": "2.0", "id": req["id"], "result": "0x1"}))
        marker = _external_temp("s5-marker-error-") / "P4_WINDOW"
        client = NodeReadOnlyRpcClient(server.url, pause_marker_path=marker)
        original_stat = Path.stat

        def denied_stat(path, *args, **kwargs):
            if path == marker:
                raise PermissionError("injected marker stat denial")
            return original_stat(path, *args, **kwargs)

        try:
            with mock.patch.object(Path, "stat", denied_stat):
                with self.assertRaises(PauseMarkerError):
                    client.call_raw("eth_call", [])
            self.assertEqual(server.count, 0)
            event = threading.Event()
            event.set()
            cancelled = NodeReadOnlyRpcClient(server.url, pause_marker_path="", cancel_event=event)
            with self.assertRaises(ProbeInterrupted):
                cancelled.call_raw("eth_call", [])
            with self.assertRaises(DisallowedRpcMethodError):
                NodeReadOnlyRpcClient(server.url, pause_marker_path="").call_raw("eth_sendRawTransaction", ["0x00"])
            self.assertEqual(server.count, 0)
        finally:
            server.close()

    def test_deadline_interrupts_while_pause_marker_remains_present(self):
        server = _RpcServer(lambda _n, req: (200, {"jsonrpc": "2.0", "id": req["id"], "result": "0x1"}))
        marker = _external_temp("s5-deadline-pause-") / "P4_WINDOW"
        clock = _Clock()
        original_stat = Path.stat

        def always_paused(path, *args, **kwargs):
            if path == marker:
                return object()
            return original_stat(path, *args, **kwargs)

        try:
            with mock.patch.object(Path, "stat", always_paused):
                client = NodeReadOnlyRpcClient(server.url, pause_marker_path=marker, pause_check_interval=0.1,
                                               clock_fn=clock.clock, sleep_fn=clock.sleep, deadline_monotonic=0.15)
                with self.assertRaisesRegex(ProbeInterrupted, "DEADLINE_REACHED"):
                    client.call_raw("eth_call", [])
            self.assertEqual(server.count, 0)
            self.assertEqual(client.attempts_count, 0)
        finally:
            server.close()


class TestS5CheckpointAndCache(unittest.TestCase):
    def setUp(self):
        self.root = _external_temp("s5-run-")
        self.cache = {"schema_version": cache_mod.CACHE_SCHEMA_VERSION, "slots": {}, "tax_results": {},
                      "meta": {"observed_slot_probe_cu_samples": [], "observed_slot_probe_cu_avg": None}}
        self.row = {"tok_base": TOKEN, "recipient_kind": "V2_PAIR", "recipient": RECIPIENT,
                    "order_count": 0, "state": "REFRESH", "slot_known": False, "key": KEY}
        self.signature = "test-signature"
        self.out = self.root / "fresh-cache.json"
        self.cp = self.out.with_suffix(".checkpoint.json")
        self.log = self.out.with_suffix(".probelog.json")

    def client(self, cap=10):
        return NodeReadOnlyRpcClient("http://127.0.0.1:8547", cap=cap, pause_marker_path="")

    def test_old_failed_key_is_restored_exactly_and_new_failure_is_not_cached(self):
        old = {"status": "OK", "sent": 1, "received": 1, "deficit_bps": 0,
               "rule_version": 999, "probed_at_utc": "2020-01-01T00:00:00+00:00"}
        self.cache["tax_results"][KEY] = old
        client = self.client()

        def failed_probe(**_kwargs):
            return {"status": "TAX_PROBE_FAILED", "sent": None, "received": None, "deficit_bps": None}

        summary = run_probe_s5.run_candidates([self.row], self.cache, client, "0x1234", self.signature,
                                               self.out, self.cp, self.log, probe_runner=failed_probe)
        self.assertEqual(self.cache["tax_results"][KEY], old)
        self.assertEqual(summary["failed_keys"], [KEY])
        self.assertTrue(self.cp.is_file())

        new_key = f"{TOKEN}|V3_POOL|{RECIPIENT}"
        new_row = dict(self.row, recipient_kind="V3_POOL", key=new_key)
        new_cache = {"schema_version": cache_mod.CACHE_SCHEMA_VERSION, "slots": {}, "tax_results": {}, "meta": {}}
        new_out = self.root / "new-cache.json"
        run_probe_s5.run_candidates([new_row], new_cache, self.client(), "0x1234", "new-signature", new_out,
                                    new_out.with_suffix(".checkpoint.json"), new_out.with_suffix(".probelog.json"),
                                    probe_runner=failed_probe)
        self.assertNotIn(new_key, new_cache["tax_results"])

    def test_budget_stop_preserves_old_key_and_resume_skips_only_successful_keys(self):
        old = {"status": "OK", "sent": 3, "received": 2, "deficit_bps": 3333,
               "rule_version": 7, "probed_at_utc": "2026-01-01T00:00:00+00:00"}
        self.cache["tax_results"][KEY] = old
        stopped = self.client(cap=1)
        stopped.attempts_count = 1
        first = run_probe_s5.run_candidates([self.row], self.cache, stopped, "0x1234", self.signature,
                                             self.out, self.cp, self.log)
        self.assertEqual(self.cache["tax_results"][KEY], old)
        self.assertEqual(first["unprocessed_keys"], [KEY])
        checkpoint = json.loads(self.cp.read_text(encoding="utf-8"))
        self.assertEqual(checkpoint["attempts_count"], 1)

        resumed = self.client(cap=3)
        resumed.attempts_count = checkpoint["attempts_count"]
        resumed.req_counter = checkpoint["req_counter"]
        resumed.lane_cu_consumed = checkpoint["lane_cu_consumed_estimate"]

        def successful_cached_probe(**kwargs):
            # Exercise the unchanged persistent-cache success writer through its original API.
            def successful_probe(client, _bc, token, _recipient, slot_cache, probe_amount):
                client.lane_cu_consumed += 26
                client.attempts_count += 1
                client.req_counter += 1
                slot_cache[token.lower()] = (4, "0xslotkey")
                return {"status": "OK", "sent": probe_amount, "received": probe_amount - 1,
                        "deficit_bps": 1.0}
            kwargs["probe_fn"] = successful_probe
            return rfs.probe_transfer_tax_cached(**kwargs)

        summary = run_probe_s5.run_candidates([self.row], checkpoint["cache"], resumed, "0x1234", self.signature,
                                               self.out, self.cp, self.log, initial_results=checkpoint["results"],
                                               initial_completed=checkpoint["completed_keys"],
                                               initial_attempted=checkpoint["attempted_keys"],
                                               initial_stats=checkpoint["stats"],
                                               probe_runner=successful_cached_probe)
        self.assertEqual(summary["status"], "COMPLETE")
        self.assertEqual(self.out.is_file(), True)
        saved = json.loads(self.out.read_text(encoding="utf-8"))
        self.assertEqual(saved["tax_results"][KEY]["status"], "OK")
        self.assertIn(TOKEN, saved["slots"])
        self.assertEqual(summary["total_rpc_attempts"], 2)

    def test_normalization_deduplicates_and_candidates_are_not_budget_pruned(self):
        mixed = f" {TOKEN.upper()} | v2_pair | {RECIPIENT.upper()} "
        self.assertEqual(run_probe_s5.normalize_key(mixed), KEY)
        extra = run_probe_s5.read_extra_keys([], [mixed, KEY])
        self.assertEqual(extra, [KEY])
        rows = run_probe_s5.build_candidates(self.cache, {}, extra * 20,
                                              run_probe_s5._parse_utc("2026-10-10T00:00:00Z"), 86400)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["key"], KEY)


if __name__ == "__main__":
    unittest.main(verbosity=2)
