"""Offline integration and unit tests for L1 JSON-RPC Round-Robin Proxy.

Standard library + pytest only.
Runs completely offline using in-process HTTP servers on 127.0.0.1.
"""

from __future__ import annotations

import http.server
import json
import os
import socket
import tempfile
import threading
import time
from typing import Any
import urllib.error
import urllib.request
import uuid

import pytest

from ops.node.l1_rr_proxy import (
    ProxyRequestHandler,
    ThreadingProxyServer,
    build_coordinator,
    get_utc_day,
    parse_keys_file,
)


class MockUpstreamHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    # Dynamic class attributes set per test server instance
    request_log: list[dict[str, Any]]
    handlers_by_key: dict[str, Any]

    def log_message(self, format: str, *args: Any) -> None:
        pass

    def do_POST(self) -> None:
        path = self.path
        # Expected path format: /v2/{key}
        key = path.split("/v2/")[-1].split("?")[0] if "/v2/" in path else ""

        length = int(self.headers.get("Content-Length", 0))
        raw_body = self.rfile.read(length)
        try:
            parsed = json.loads(raw_body.decode("utf-8"))
        except Exception:
            parsed = None

        self.request_log.append(
            {
                "key": key,
                "path": path,
                "raw_body": raw_body,
                "parsed": parsed,
            }
        )

        handler_fn = self.handlers_by_key.get(key)
        if handler_fn:
            status_code, resp_bytes, content_type = handler_fn(key, parsed)
        else:
            # Default response
            req_id = parsed.get("id") if isinstance(parsed, dict) else 1
            status_code = 200
            resp_bytes = json.dumps(
                {"jsonrpc": "2.0", "result": f"default_ok_{key}", "id": req_id}
            ).encode("utf-8")
            content_type = "application/json"

        self.send_response(status_code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(resp_bytes)))
        self.end_headers()
        self.wfile.write(resp_bytes)


class MockUpstreamServer:
    def __init__(self) -> None:
        self.request_log: list[dict[str, Any]] = []
        self.handlers_by_key: dict[str, Any] = {}

        class CustomHandler(MockUpstreamHandler):
            pass

        CustomHandler.request_log = self.request_log
        CustomHandler.handlers_by_key = self.handlers_by_key

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), CustomHandler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(
            target=lambda: self.server.serve_forever(poll_interval=0.02), daemon=True
        )
        self.thread.start()
        self.url_template = f"http://127.0.0.1:{self.port}/v2/{{key}}"

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2.0)


def start_test_proxy(
    keys: list[str],
    url_template: str,
    max_rps: float = 100.0,
    daily_cu_cap: int = 600000,
    max_attempts: int = 6,
    timeout_s: float = 5.0,
    state_file: str | None = None,
) -> tuple[ThreadingProxyServer, Any, str, threading.Thread]:
    coordinator = build_coordinator(
        keys=keys,
        url_template=url_template,
        max_rps=max_rps,
        daily_cu_cap=daily_cu_cap,
        max_attempts=max_attempts,
        timeout_s=timeout_s,
        state_file=state_file,
    )

    class CustomHandler(ProxyRequestHandler):
        pass

    CustomHandler.coordinator = coordinator

    server = ThreadingProxyServer(("127.0.0.1", 0), CustomHandler)
    server.daemon_threads = True
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    proxy_url = f"http://127.0.0.1:{port}"
    return server, coordinator, proxy_url, thread


def stop_test_proxy(server: ThreadingProxyServer, thread: threading.Thread) -> None:
    server.shutdown()
    server.server_close()
    thread.join(timeout=2.0)


def rpc_call(
    proxy_url: str, payload: dict | list, timeout: float = 5.0
) -> tuple[int, Any, bytes]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"{proxy_url}/",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            return resp.status, json.loads(body.decode("utf-8")), body
    except urllib.error.HTTPError as e:
        body = e.read()
        try:
            parsed = json.loads(body.decode("utf-8"))
        except Exception:
            parsed = None
        return e.code, parsed, body


def http_get(proxy_url: str, path: str, timeout: float = 5.0) -> tuple[int, bytes]:
    req = urllib.request.Request(f"{proxy_url}{path}", method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


@pytest.fixture
def mock_upstream():
    srv = MockUpstreamServer()
    yield srv
    srv.stop()


def test_round_robin_distribution_across_3_upstreams(mock_upstream):
    """Verify requests spread evenly in round-robin order across 3 upstreams."""
    keys = ["key_rr1", "key_rr2", "key_rr3"]
    proxy_server, coordinator, proxy_url, thread = start_test_proxy(
        keys=keys, url_template=mock_upstream.url_template, max_rps=100.0
    )
    try:
        for i in range(6):
            status, resp, _ = rpc_call(
                proxy_url,
                {"jsonrpc": "2.0", "method": "eth_blockNumber", "id": i + 1},
            )
            assert status == 200
            assert resp["id"] == i + 1

        # Check order of keys contacted by upstream
        handled_keys = [entry["key"] for entry in mock_upstream.request_log]
        expected_keys = [
            "key_rr1",
            "key_rr2",
            "key_rr3",
            "key_rr1",
            "key_rr2",
            "key_rr3",
        ]
        assert handled_keys == expected_keys

        # Check /stats
        stats = coordinator.get_stats()
        assert stats["upstreams"]["u1"]["requests"] == 2
        assert stats["upstreams"]["u2"]["requests"] == 2
        assert stats["upstreams"]["u3"]["requests"] == 2
        assert stats["totals"]["requests"] == 6
        assert stats["totals"]["ok"] == 6
    finally:
        stop_test_proxy(proxy_server, thread)


def test_failover_on_http_429_and_jsonrpc_rate_limit(mock_upstream):
    """Verify failover when upstream returns HTTP 429 and JSON-RPC -32005 rate limit."""
    keys = ["key_fail1", "key_fail2", "key_fail3"]

    def handle_fail(key: str, parsed: Any):
        if key == "key_fail1":
            # Return HTTP 429
            return 429, b'{"error": "Too Many Requests"}', "application/json"
        elif key == "key_fail2":
            # Return JSON-RPC -32005 rate limit error
            req_id = parsed.get("id") if isinstance(parsed, dict) else 1
            body = json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32005, "message": "rate limit exceeded"},
                }
            ).encode("utf-8")
            return 200, body, "application/json"
        else:
            # key_fail3 returns success
            req_id = parsed.get("id") if isinstance(parsed, dict) else 1
            body = json.dumps(
                {"jsonrpc": "2.0", "result": "recovered_via_u3", "id": req_id}
            ).encode("utf-8")
            return 200, body, "application/json"

    mock_upstream.handlers_by_key["key_fail1"] = handle_fail
    mock_upstream.handlers_by_key["key_fail2"] = handle_fail
    mock_upstream.handlers_by_key["key_fail3"] = handle_fail

    proxy_server, coordinator, proxy_url, thread = start_test_proxy(
        keys=keys, url_template=mock_upstream.url_template, max_rps=100.0
    )
    try:
        # Request 1: should attempt key_fail1 (429), failover to key_fail2 (-32005),
        # failover to key_fail3 (200 OK)
        status, resp, _ = rpc_call(
            proxy_url, {"jsonrpc": "2.0", "method": "eth_blockNumber", "id": 100}
        )
        assert status == 200
        assert resp["result"] == "recovered_via_u3"
        assert resp["id"] == 100

        stats = coordinator.get_stats()
        # u1 and u2 triggered rate limits
        assert stats["upstreams"]["u1"]["rate_limited"] == 1
        assert stats["upstreams"]["u2"]["rate_limited"] == 1
        assert stats["upstreams"]["u3"]["ok"] == 1

        # Both u1 and u2 must be in cooldown
        assert coordinator.upstreams[0].is_in_cooldown(time.monotonic())
        assert coordinator.upstreams[1].is_in_cooldown(time.monotonic())
    finally:
        stop_test_proxy(proxy_server, thread)


def test_non_retryable_32600_returned_as_is_without_failover(mock_upstream):
    """Verify non-retryable JSON-RPC errors (-32600) are returned directly without failover."""
    keys = ["key_nr1", "key_nr2"]

    def handle_nr(key: str, parsed: Any):
        if key == "key_nr1":
            body = json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": parsed.get("id"),
                    "error": {"code": -32600, "message": "Invalid request parameters"},
                }
            ).encode("utf-8")
            return 200, body, "application/json"
        req_id = parsed.get("id") if isinstance(parsed, dict) else 1
        return (
            200,
            json.dumps({"jsonrpc": "2.0", "result": "unexpected", "id": req_id}).encode(
                "utf-8"
            ),
            "application/json",
        )

    mock_upstream.handlers_by_key["key_nr1"] = handle_nr
    mock_upstream.handlers_by_key["key_nr2"] = handle_nr

    proxy_server, coordinator, proxy_url, thread = start_test_proxy(
        keys=keys, url_template=mock_upstream.url_template, max_rps=100.0
    )
    try:
        status, resp, _ = rpc_call(
            proxy_url, {"jsonrpc": "2.0", "method": "eth_call", "params": [], "id": 200}
        )
        assert status == 200
        assert "error" in resp
        assert resp["error"]["code"] == -32600
        assert resp["id"] == 200

        # Assert key_nr2 was never called
        keys_called = [e["key"] for e in mock_upstream.request_log]
        assert keys_called == ["key_nr1"]
    finally:
        stop_test_proxy(proxy_server, thread)


def test_cu_cap_skip_and_all_capped_error(mock_upstream):
    """Verify upstreams over daily CU cap are skipped and all-capped returns JSON-RPC error."""
    keys = ["key_cap1", "key_cap2"]
    # Set cap to 50 CU. eth_getLogs costs 75 CU, so one request will cap an upstream.
    proxy_server, coordinator, proxy_url, thread = start_test_proxy(
        keys=keys,
        url_template=mock_upstream.url_template,
        daily_cu_cap=50,
        max_rps=100.0,
    )
    try:
        # Request 1: eth_getLogs -> u1 (75 CU >= 50, now u1 capped)
        status, resp, _ = rpc_call(
            proxy_url, {"jsonrpc": "2.0", "method": "eth_getLogs", "params": [], "id": 1}
        )
        assert status == 200
        assert coordinator.upstreams[0].is_capped(50, get_utc_day())
        assert not coordinator.upstreams[1].is_capped(50, get_utc_day())

        # Request 2: eth_blockNumber (10 CU) -> should skip capped u1 and go to u2
        status, resp, _ = rpc_call(
            proxy_url, {"jsonrpc": "2.0", "method": "eth_blockNumber", "id": 2}
        )
        assert status == 200
        called_keys = [e["key"] for e in mock_upstream.request_log]
        assert called_keys == ["key_cap1", "key_cap2"]

        # Request 3: eth_getLogs (75 CU) -> should skip u1 and go to u2 (u2 now 10 + 75 = 85 CU >= 50, u2 capped)
        status, resp, _ = rpc_call(
            proxy_url, {"jsonrpc": "2.0", "method": "eth_getLogs", "params": [], "id": 3}
        )
        assert status == 200
        assert coordinator.upstreams[0].is_capped(50, get_utc_day())
        assert coordinator.upstreams[1].is_capped(50, get_utc_day())

        # Both upstreams are now capped. Upstream server should not receive any new requests!
        calls_before = len(mock_upstream.request_log)

        # Single request when all capped:
        status, resp, _ = rpc_call(
            proxy_url, {"jsonrpc": "2.0", "method": "eth_blockNumber", "id": 999}
        )
        assert status == 200
        assert resp["id"] == 999
        assert resp["error"]["code"] == -32005
        assert (
            resp["error"]["message"]
            == "l1_rr_proxy: all upstreams rate-limited or over daily cap"
        )

        # Batch request when all capped:
        batch_req = [
            {"jsonrpc": "2.0", "method": "eth_blockNumber", "id": 1001},
            {"jsonrpc": "2.0", "method": "eth_blockNumber", "id": 1002},
        ]
        status, resp, _ = rpc_call(proxy_url, batch_req)
        assert status == 200
        assert isinstance(resp, list)
        assert len(resp) == 2
        assert resp[0]["id"] == 1001
        assert resp[0]["error"]["code"] == -32005
        assert resp[1]["id"] == 1002
        assert resp[1]["error"]["code"] == -32005

        # Confirm no upstream requests were sent while all capped
        assert len(mock_upstream.request_log) == calls_before
    finally:
        stop_test_proxy(proxy_server, thread)


def test_batch_cu_sum(mock_upstream):
    """Verify batch request calculates CU sum over all elements."""
    keys = ["key_batch1"]
    proxy_server, coordinator, proxy_url, thread = start_test_proxy(
        keys=keys, url_template=mock_upstream.url_template, max_rps=100.0
    )
    try:
        # Batch: eth_getBlockByNumber (16) + eth_call (26) + eth_chainId (0) + unknown (20) = 62 CU
        batch_req = [
            {"jsonrpc": "2.0", "method": "eth_getBlockByNumber", "id": 1},
            {"jsonrpc": "2.0", "method": "eth_call", "id": 2},
            {"jsonrpc": "2.0", "method": "eth_chainId", "id": 3},
            {"jsonrpc": "2.0", "method": "custom_query", "id": 4},
        ]
        status, resp, _ = rpc_call(proxy_url, batch_req)
        assert status == 200

        stats = coordinator.get_stats()
        assert stats["upstreams"]["u1"]["cu_today"] == 62
    finally:
        stop_test_proxy(proxy_server, thread)


def test_state_file_persistence_across_two_proxy_instances(mock_upstream):
    """Verify CU accounting persists to state file atomically and reloads across restarts."""
    keys = ["key_state1", "key_state2"]
    state_file = os.path.join(tempfile.gettempdir(), f"test_state_{uuid.uuid4().hex}.json")

    try:
        # Instance 1: perform eth_getLogs (75 CU) on u1
        srv1, coord1, url1, th1 = start_test_proxy(
            keys=keys,
            url_template=mock_upstream.url_template,
            state_file=state_file,
            max_rps=100.0,
        )
        status, resp, _ = rpc_call(
            url1, {"jsonrpc": "2.0", "method": "eth_getLogs", "id": 1}
        )
        assert status == 200
        stop_test_proxy(srv1, th1)

        # Verify state file content on disk
        assert os.path.exists(state_file)
        with open(state_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        today = get_utc_day()
        assert data["u1"][today] == 75

        # Instance 2: start new proxy instance with same state file
        srv2, coord2, url2, th2 = start_test_proxy(
            keys=keys,
            url_template=mock_upstream.url_template,
            state_file=state_file,
            max_rps=100.0,
        )
        stats2 = coord2.get_stats()
        assert stats2["upstreams"]["u1"]["cu_today"] == 75
        assert stats2["upstreams"]["u2"]["cu_today"] == 0

        # Request 1 in instance 2: goes to u1 (starts at index 0) -> eth_call (26 CU) -> 75 + 26 = 101 CU
        status, resp, _ = rpc_call(url2, {"jsonrpc": "2.0", "method": "eth_call", "id": 2})
        assert status == 200

        # Request 2 in instance 2: goes to u2 -> eth_blockNumber (10 CU) -> 10 CU
        status, resp, _ = rpc_call(url2, {"jsonrpc": "2.0", "method": "eth_blockNumber", "id": 3})
        assert status == 200

        stop_test_proxy(srv2, th2)

        # Check updated state file on disk
        with open(state_file, "r", encoding="utf-8") as f:
            updated_data = json.load(f)
        assert updated_data["u1"][today] == 101
        assert updated_data["u2"][today] == 10
    finally:
        if os.path.exists(state_file):
            try:
                os.unlink(state_file)
            except OSError:
                pass


def test_global_rps_limiter_waits_instead_of_failing(mock_upstream):
    """Verify global token bucket rate limiter causes requests to wait instead of failing."""
    keys = ["key_rps1"]
    # Set max_rps to 10.0 (1 token every 0.1s)
    proxy_server, coordinator, proxy_url, thread = start_test_proxy(
        keys=keys,
        url_template=mock_upstream.url_template,
        max_rps=10.0,
    )
    try:
        t0 = time.monotonic()
        # Send 4 requests sequentially
        num_reqs = 4
        for i in range(num_reqs):
            status, resp, _ = rpc_call(
                proxy_url, {"jsonrpc": "2.0", "method": "eth_blockNumber", "id": i}
            )
            assert status == 200
        elapsed = time.monotonic() - t0

        # With capacity >= 1 and 4 requests at 10 rps:
        # At least 3 intervals of 0.1s = 0.3s (allow tolerance >= 0.25s)
        assert elapsed >= 0.25, f"Elapsed time {elapsed:.3f}s was less than expected pacing"
    finally:
        stop_test_proxy(proxy_server, thread)


def test_secret_hygiene_no_fake_keys_in_logs_stats_or_state(
    mock_upstream, capsys, monkeypatch
):
    """Verify secret keys and full URLs never leak into stdout, stderr, /stats, or state file."""
    fake_key1 = "ATS_SECRET_KEY_ALPHA_XYZ_99999"
    fake_key2 = "ATS_SECRET_KEY_BETA_UVW_88888"
    keys = [fake_key1, fake_key2]

    state_file = os.path.join(
        tempfile.gettempdir(), f"test_hygiene_{uuid.uuid4().hex}.json"
    )

    def handle_hygiene(key: str, parsed: Any):
        if key == fake_key1:
            # Trigger 429 rate limit
            return 429, b'{"error": "rate limit"}', "application/json"
        req_id = parsed.get("id") if isinstance(parsed, dict) else 1
        return (
            200,
            json.dumps({"jsonrpc": "2.0", "result": "ok", "id": req_id}).encode("utf-8"),
            "application/json",
        )

    mock_upstream.handlers_by_key[fake_key1] = handle_hygiene
    mock_upstream.handlers_by_key[fake_key2] = handle_hygiene

    proxy_server, coordinator, proxy_url, thread = start_test_proxy(
        keys=keys,
        url_template=mock_upstream.url_template,
        state_file=state_file,
        max_rps=100.0,
    )
    try:
        # Send request that fails on u1 and retries on u2
        status, resp, raw_resp = rpc_call(
            proxy_url, {"jsonrpc": "2.0", "method": "eth_blockNumber", "id": 1}
        )
        assert status == 200

        # Fetch /stats
        status, stats_bytes = http_get(proxy_url, "/stats")
        assert status == 200
        stats_text = stats_bytes.decode("utf-8")

        # Compact stats print check
        compact_line = coordinator.format_compact_stats()

        captured = capsys.readouterr()
        all_logs = captured.out + captured.err + compact_line

        # State file text
        state_text = ""
        if os.path.exists(state_file):
            with open(state_file, "r", encoding="utf-8") as f:
                state_text = f.read()

        # Assert no secrets in any channel
        for secret in [fake_key1, fake_key2]:
            assert secret not in all_logs, f"Secret leaked in stdout/stderr: {secret}"
            assert secret not in stats_text, f"Secret leaked in /stats: {secret}"
            assert secret not in state_text, f"Secret leaked in state file: {secret}"
            assert secret not in raw_resp.decode(
                "utf-8"
            ), f"Secret leaked in response: {secret}"

        # Assert labels u1 and u2 are used instead
        assert "u1" in stats_text
        assert "u2" in stats_text
        assert "u1" in state_text
        assert "u2" in state_text
    finally:
        stop_test_proxy(proxy_server, thread)
        if os.path.exists(state_file):
            try:
                os.unlink(state_file)
            except OSError:
                pass


def test_get_health_and_root(mock_upstream):
    """Verify GET / and GET /health return 200 'ok', while other GET paths return 404."""
    keys = ["key_health"]
    proxy_server, coordinator, proxy_url, thread = start_test_proxy(
        keys=keys, url_template=mock_upstream.url_template, max_rps=100.0
    )
    try:
        status, body = http_get(proxy_url, "/health")
        assert status == 200
        assert body == b"ok"

        status, body = http_get(proxy_url, "/")
        assert status == 200
        assert body == b"ok"

        status, body = http_get(proxy_url, "/nonexistent")
        assert status == 404
        assert body == b"Not Found"
    finally:
        stop_test_proxy(proxy_server, thread)


def test_parse_keys_file_logic():
    """Verify parsing dotenv file with unordered keys, quotes, and comments."""
    dotenv_content = """
    # Alchemy keys for proxy
    ATS_ALCHEMY_KEY2="key_two"
    ATS_ALCHEMY_KEY1=key_one
    ATS_ALCHEMY_KEY10='key_ten'
    OTHER_VARIABLE=ignored
    """
    tmp_path = os.path.join(tempfile.gettempdir(), f"test_keys_{uuid.uuid4().hex}.env")
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            f.write(dotenv_content)
        parsed = parse_keys_file(tmp_path)
        # Should be sorted numerically by index: 1, 2, 10
        assert parsed == ["key_one", "key_two", "key_ten"]
    finally:
        if os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
