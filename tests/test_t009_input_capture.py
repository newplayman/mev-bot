#!/usr/bin/env python3
"""Comprehensive loopback and unit tests for T009 Public Order Raw Input Capture Witness."""

import http.server
import json
import math
import os
from pathlib import Path
import threading
import time
import urllib.request
import pytest

from tools.chain_census.t009_input_capture import (
    BoundedOrderCapture,
    check_pre_request_guards,
    correlate_records,
    assert_no_forbidden_feed,
    validate_production_configuration,
    FORBIDDEN_FEED_HOST,
    DEFAULT_PUBLIC_API_URL,
    DEFAULT_HARD_DEADLINE_EPOCH,
    DEGENERATE_SAMPLE_THRESHOLD,
    MAX_BODY_BYTES,
)


class MockHttpServer(http.server.HTTPServer):
    def __init__(self, server_address, RequestHandlerClass):
        super().__init__(server_address, RequestHandlerClass)
        self.request_times = []
        self.response_mode = "normal"
        self.custom_payload = None


class MockHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass  # Suppress logging

    def do_GET(self):
        self.server.request_times.append(time.time())
        mode = getattr(self.server, "response_mode", "normal")

        if mode == "normal":
            orders = [
                {
                    "orderHash": "0x1111111111111111111111111111111111111111111111111111111111111111",
                    "encodedOrder": "0xabcdef123456",
                    "signature": "0xdeadbeef",
                    "nonce": "100",
                    "quoteId": "quote-uuid-1",
                    "createdAt": "2026-10-08T17:05:00Z",
                    "chainId": 4663,
                },
                {
                    "orderHash": "0x2222222222222222222222222222222222222222222222222222222222222222",
                    "encodedOrder": "0xfeedface",
                    "signature": "0xcafebeef",
                    "nonce": "101",
                    "quoteId": "quote-uuid-2",
                    "createdAt": "2026-10-08T17:05:01Z",
                    "chainId": 4663,
                },
            ]
            body = json.dumps({"orders": orders}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        elif mode == "empty_orders":
            body = json.dumps({"orders": []}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        elif mode == "redirect_302":
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1:18600/hijacked")
            self.end_headers()

        elif mode == "oversize_header":
            # Header claims > 2MB
            oversize_len = MAX_BODY_BYTES + 1000
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(oversize_len))
            self.end_headers()
            self.wfile.write(b"x" * 100)

        elif mode == "oversize_body":
            # Body actually exceeds 2MB
            oversize_bytes = b"{" + b"a" * (MAX_BODY_BYTES + 50) + b"}"
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(oversize_bytes)

        elif mode == "http_500":
            self.send_response(500)
            self.end_headers()
            self.wfile.write(b"Internal Server Error")

        elif mode == "malformed_json":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b"{not-valid-json}")

        elif mode == "missing_orders_key":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"wrong_key": 123}).encode("utf-8"))


@pytest.fixture
def mock_server():
    server = MockHttpServer(("127.0.0.1", 0), MockHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server, f"http://127.0.0.1:{port}/v2/orders"
    server.shutdown()
    server.server_close()


def test_strict_rate_limiting_loopback(tmp_path, mock_server):
    """Test 1: Rate limiting strictly enforces <= 1.0 RPS (inter-request interval >= 1.0s)."""
    server, api_url = mock_server
    server.response_mode = "normal"

    out_dir = tmp_path / "capture"
    witness = BoundedOrderCapture(
        api_url=api_url,
        out_dir=out_dir,
        min_request_interval=1.0,
        check_root_disk=False,
        test_mode=True,
    )
    witness.init_directories()

    # Perform 3 captures in loop
    start_time = time.time()
    for _ in range(3):
        passed, reason, entry = witness.perform_single_capture()
        assert passed is True
        assert reason == "SUCCESS"

    elapsed = time.time() - start_time
    # 3 requests require at least 2 interval gaps of 1.0s -> elapsed >= 2.0s
    assert elapsed >= 2.0, f"Expected elapsed >= 2.0s, got {elapsed:.3f}s"

    # Verify inter-arrival times on server side
    assert len(server.request_times) == 3
    gap1 = server.request_times[1] - server.request_times[0]
    gap2 = server.request_times[2] - server.request_times[1]
    assert gap1 >= 0.98, f"Gap 1 was {gap1:.4f}s, expected >= 1.0s"
    assert gap2 >= 0.98, f"Gap 2 was {gap2:.4f}s, expected >= 1.0s"


def test_timestamp_recording_accuracy(tmp_path, mock_server):
    """Test 2: Verifies accurate recording of request_start, response_start, response_end."""
    server, api_url = mock_server
    server.response_mode = "normal"

    out_dir = tmp_path / "capture"
    witness = BoundedOrderCapture(
        api_url=api_url,
        out_dir=out_dir,
        min_request_interval=0.1,
        check_root_disk=False,
        test_mode=True,
    )
    witness.init_directories()

    t_before = time.time()
    passed, reason, entry = witness.perform_single_capture()
    t_after = time.time()

    assert passed is True
    req_start = entry["request_start_epoch"]
    resp_start = entry["response_start_epoch"]
    resp_end = entry["response_end_epoch"]

    assert t_before <= req_start <= resp_start <= resp_end <= t_after
    assert entry["network_roundtrip_ms"] >= 0.0


def test_oversize_response_handling(tmp_path, mock_server):
    """Test 3: Oversize body (> 2MB) triggers safety limit, logged as error without crashing."""
    server, api_url = mock_server
    out_dir = tmp_path / "capture"
    witness = BoundedOrderCapture(
        api_url=api_url,
        out_dir=out_dir,
        check_root_disk=False,
        test_mode=True,
    )
    witness.init_directories()

    # Case A: Oversize in Content-Length header
    server.response_mode = "oversize_header"
    passed, reason, entry = witness.perform_single_capture()
    assert passed is False
    assert "OVERSIZE_BODY_HEADER" in reason
    assert witness.errors_file.exists()

    # Case B: Oversize in body stream
    server.response_mode = "oversize_body"
    passed, reason, entry = witness.perform_single_capture()
    assert passed is False
    assert "OVERSIZE_BODY_STREAM" in reason


def test_schema_and_http_error_logging(tmp_path, mock_server):
    """Test 4: HTTP 500, malformed JSON, and missing keys log to capture_errors.jsonl."""
    server, api_url = mock_server
    out_dir = tmp_path / "capture"
    witness = BoundedOrderCapture(
        api_url=api_url,
        out_dir=out_dir,
        min_request_interval=0.01,
        check_root_disk=False,
        test_mode=True,
    )
    witness.init_directories()

    # HTTP 500
    server.response_mode = "http_500"
    passed, reason, _ = witness.perform_single_capture()
    assert passed is False
    assert "HTTP_ERROR_500" in reason

    # Malformed JSON
    server.response_mode = "malformed_json"
    passed, reason, _ = witness.perform_single_capture()
    assert passed is False
    assert "JSON_PARSE_ERROR" in reason

    # Missing 'orders' key
    server.response_mode = "missing_orders_key"
    passed, reason, _ = witness.perform_single_capture()
    assert passed is False
    assert "SCHEMA_MISMATCH_NO_ORDERS" in reason

    # Verify all errors written to error log
    lines = witness.errors_file.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) >= 3


def test_raw_order_fields_extraction_and_deduplication(tmp_path, mock_server):
    """Test 5: Raw order inputs saved and body deduplicated by sha256."""
    server, api_url = mock_server
    server.response_mode = "normal"
    out_dir = tmp_path / "capture"
    witness = BoundedOrderCapture(
        api_url=api_url,
        out_dir=out_dir,
        min_request_interval=0.01,
        check_root_disk=False,
        test_mode=True,
    )
    witness.init_directories()

    passed, reason, entry = witness.perform_single_capture()
    assert passed is True
    assert entry["order_count"] == 2

    # Check extracted fields
    orders = entry["orders"]
    o1 = orders[0]
    assert o1["order_hash"] == "0x1111111111111111111111111111111111111111111111111111111111111111"
    assert o1["encoded_order"] == "0xabcdef123456"
    assert o1["signature"] == "0xdeadbeef"
    assert o1["nonce"] == "100"
    assert o1["quote_id"] == "quote-uuid-1"
    assert o1["has_encoded_order"] is True
    assert o1["has_signature"] is True

    # Check body deduplication
    body_sha = entry["body_sha256"]
    body_file = witness.bodies_dir / f"{body_sha}.json"
    assert body_file.exists()

    # Second capture with same response shouldn't duplicate body files
    passed2, _, entry2 = witness.perform_single_capture()
    assert passed2 is True
    assert entry2["body_sha256"] == body_sha
    assert len(list(witness.bodies_dir.glob("*.json"))) == 1


def test_pre_request_guards_owner_p4_health_disk(tmp_path):
    """Test 6: Guards fail closed on owner STOP / dead PID / P4 / Stale or Future Health / Low Disk."""
    owner_file = tmp_path / "owner_state.json"
    health_file = tmp_path / "health.json"
    p4_marker = tmp_path / "P4_WINDOW"

    # Use current test process pid as an alive PID
    my_pid = os.getpid()

    # Base valid files
    now = time.time()
    owner_file.write_text(json.dumps({
        "status": "COLLECTOR_RUNNING",
        "owner_pid": my_pid,
        "collector_pid": my_pid,
    }))
    health_file.write_text(json.dumps({
        "healthy": True,
        "timestamp_wall": now - 0.2,
    }))

    # 1. Normal: all pass
    passed, reason, _ = check_pre_request_guards(
        owner_state_file=owner_file,
        health_file=health_file,
        p4_marker=p4_marker,
        expected_owner_pid=my_pid,
        expected_collector_pid=my_pid,
        check_root_disk=False,
    )
    assert passed is True
    assert reason == "ALL_GUARDS_PASSED"

    # 2. Owner STOPPED -> must fail immediately
    owner_file.write_text(json.dumps({
        "status": "STOPPED",
        "exit_reason": "COLLECTOR_EXIT_0",
        "owner_pid": my_pid,
        "collector_pid": my_pid,
    }))
    passed, reason, _ = check_pre_request_guards(
        owner_state_file=owner_file,
        health_file=health_file,
        p4_marker=p4_marker,
        expected_owner_pid=my_pid,
        expected_collector_pid=my_pid,
        check_root_disk=False,
    )
    assert passed is False
    assert "OWNER_NOT_RUNNING:status=STOPPED" in reason

    # 3. Owner dead PID (e.g. 99999999) -> must fail with OWNER_PROCESS_NOT_ALIVE
    dead_pid = 99999999
    owner_file.write_text(json.dumps({
        "status": "COLLECTOR_RUNNING",
        "owner_pid": dead_pid,
        "collector_pid": my_pid,
    }))
    passed, reason, _ = check_pre_request_guards(
        owner_state_file=owner_file,
        health_file=health_file,
        p4_marker=p4_marker,
        expected_owner_pid=dead_pid,
        expected_collector_pid=my_pid,
        check_root_disk=False,
    )
    assert passed is False
    assert "OWNER_PROCESS_NOT_ALIVE" in reason

    # Restore valid owner
    owner_file.write_text(json.dumps({
        "status": "COLLECTOR_RUNNING",
        "owner_pid": my_pid,
        "collector_pid": my_pid,
    }))

    # 4. P4 Window detected -> must fail
    p4_marker.write_text("P4 ACTIVE\n")
    passed, reason, _ = check_pre_request_guards(
        owner_state_file=owner_file,
        health_file=health_file,
        p4_marker=p4_marker,
        expected_owner_pid=my_pid,
        expected_collector_pid=my_pid,
        check_root_disk=False,
    )
    assert passed is False
    assert "P4_WINDOW_DETECTED" in reason
    p4_marker.unlink()

    # 5. Stale health (age > 1.0s) -> must fail
    health_file.write_text(json.dumps({
        "healthy": True,
        "timestamp_wall": now - 1.5,
    }))
    passed, reason, _ = check_pre_request_guards(
        owner_state_file=owner_file,
        health_file=health_file,
        p4_marker=p4_marker,
        expected_owner_pid=my_pid,
        expected_collector_pid=my_pid,
        check_root_disk=False,
    )
    assert passed is False
    assert "HEALTH_FILE_STALE" in reason

    # 6. Future health timestamp (now + 10s) -> must fail
    health_file.write_text(json.dumps({
        "healthy": True,
        "timestamp_wall": now + 10.0,
    }))
    passed, reason, _ = check_pre_request_guards(
        owner_state_file=owner_file,
        health_file=health_file,
        p4_marker=p4_marker,
        expected_owner_pid=my_pid,
        expected_collector_pid=my_pid,
        check_root_disk=False,
    )
    assert passed is False
    assert "HEALTH_TIMESTAMP_IN_FUTURE" in reason

    # 7. Non-finite health timestamp (e.g. NaN / inf) -> must fail
    health_file.write_text('{"healthy": true, "timestamp_wall": "invalid_number"}')
    passed, reason, _ = check_pre_request_guards(
        owner_state_file=owner_file,
        health_file=health_file,
        p4_marker=p4_marker,
        expected_owner_pid=my_pid,
        expected_collector_pid=my_pid,
        check_root_disk=False,
    )
    assert passed is False
    assert "HEALTH_TIMESTAMP_NON_FINITE" in reason

    # Restore valid health
    health_file.write_text(json.dumps({
        "healthy": True,
        "timestamp_wall": now - 0.2,
    }))

    # 8. Unhealthy reason -> must fail
    health_file.write_text(json.dumps({
        "healthy": False,
        "timestamp_wall": now - 0.1,
        "unhealthy_reason": "NODE_LAGGING",
    }))
    passed, reason, _ = check_pre_request_guards(
        owner_state_file=owner_file,
        health_file=health_file,
        p4_marker=p4_marker,
        expected_owner_pid=my_pid,
        expected_collector_pid=my_pid,
        check_root_disk=False,
    )
    assert passed is False
    assert "HEALTH_UNHEALTHY:NODE_LAGGING" in reason

    # 9. Hard deadline expired -> must fail
    health_file.write_text(json.dumps({
        "healthy": True,
        "timestamp_wall": now - 0.1,
    }))
    passed, reason, _ = check_pre_request_guards(
        owner_state_file=owner_file,
        health_file=health_file,
        p4_marker=p4_marker,
        expected_owner_pid=my_pid,
        expected_collector_pid=my_pid,
        hard_deadline_epoch=now - 10.0,
        check_root_disk=False,
    )
    assert passed is False
    assert "HARD_DEADLINE_REACHED" in reason


def test_forbidden_feed_assertion():
    """Test 7: Direct connection to forbidden feed domain is blocked."""
    with pytest.raises(PermissionError) as excinfo:
        assert_no_forbidden_feed(f"https://{FORBIDDEN_FEED_HOST}/v1/ws")
    assert "OFFICIAL_FEED_DIRECT_CONNECT_FORBIDDEN" in str(excinfo.value)

    # Allowed URLs do not raise
    assert_no_forbidden_feed("https://api.uniswap.org/v2/orders")
    assert_no_forbidden_feed("http://127.0.0.1:8548")


def test_correlation_and_dynamic_verdicts(tmp_path):
    """Test 8: Correlation calculates time deltas, flags missing originals, and tags DEGENERATE when n < 5."""
    witness_index = tmp_path / "witness_index.jsonl"
    collector_api = tmp_path / "api_poll_evidence.jsonl"
    evaluations = tmp_path / "evaluations.jsonl"

    # Create 3 common orders (n < 5 -> DEGENERATE)
    w_orders = []
    c_orders = []
    for i in range(3):
        h = f"0xhash{i}"
        w_orders.append({
            "order_hash": h,
            "encoded_order": f"0xenc{i}",
            "nonce": str(i),
            "quote_id": f"q-{i}",
            "has_encoded_order": True,
            "has_signature": True,
        })
        c_orders.append({
            "order_hash": h,
            "encoded_order_present": True,
            "nonce_present": True,
            "quote_id_present": True,
        })

    # Add 1 collector-only order
    c_orders.append({
        "order_hash": "0xcollectoronly",
        "encoded_order_present": True,
        "nonce_present": True,
        "quote_id_present": True,
    })

    # Add 1 witness-only order
    w_orders.append({
        "order_hash": "0xwitnessonly",
        "encoded_order": "0xenc_w_only",
        "nonce": "999",
        "quote_id": "q-w-only",
        "has_encoded_order": True,
        "has_signature": True,
    })

    # Write witness record
    w_row = {
        "type": "witness_capture_response",
        "response_end_epoch": 1791479100.0,
        "orders": w_orders,
    }
    witness_index.write_text(json.dumps(w_row) + "\n", encoding="utf-8")

    # Write collector record
    c_row = {
        "type": "api_response",
        "received_epoch": 1791479090.0,
        "metadata": {"order_summaries": c_orders},
    }
    collector_api.write_text(json.dumps(c_row) + "\n", encoding="utf-8")

    # Write evaluation record for hash0
    eval_row = {
        "order_hash": "0xhash0",
        "reason": "NONCE_ALREADY_USED",
        "passed": False,
    }
    evaluations.write_text(json.dumps(eval_row) + "\n", encoding="utf-8")

    # Run correlation
    result = correlate_records(witness_index, collector_api, evaluations)

    assert result["total_distinct_order_hashes"] == 5
    assert result["common_order_hashes_count"] == 3
    assert result["witness_only_count"] == 1
    assert result["collector_only_count"] == 1

    # Verify rule 3: n_common == 3 < 5 -> sample_is_degenerate is True
    assert result["sample_is_degenerate"] is True
    assert "SAMPLE_DEGENERATE:n_common=3<5:EXCLUDED_FROM_DECISION" in result["dynamic_verdict"]

    # Verify time delta calculation for common orders (1791479100.0 - 1791479090.0 = 10.0s)
    delta_stats = result["time_delta_witness_minus_collector"]
    assert delta_stats["p50_seconds"] == pytest.approx(10.0, abs=1e-3)

    # Verify dynamic verdict contains exact numbers, NO adjectives
    for adj in ["一致", "印证", "接近", "优于", "充裕", "稳健"]:
        assert adj not in result["dynamic_verdict"]


def test_security_invariants_no_delete_no_rpc_no_ws():
    """Test 9: Structural audit ensuring module contains NO file deletion, NO RPC, and NO WS calls."""
    src_file = Path("tools/chain_census/t009_input_capture.py")
    assert src_file.exists()
    src_text = src_file.read_text(encoding="utf-8")

    # Invariant 1: No file deletion calls
    forbidden_delete_calls = ["os.remove", "os.unlink", "shutil.rmtree", "Path.unlink"]
    for call in forbidden_delete_calls:
        assert call not in src_text, f"Forbidden file deletion call found: {call}"

    # Invariant 2: No RPC methods called
    forbidden_rpc_keywords = ["eth_call", "eth_getBlockByNumber", "eth_chainId", "NodeRpcTransport"]
    for kw in forbidden_rpc_keywords:
        assert kw not in src_text, f"Forbidden RPC keyword found: {kw}"

    # Invariant 3: No WebSocket calls
    forbidden_ws_keywords = ["websocket", "websockets", "eth_subscribe", "create_connection"]
    for kw in forbidden_ws_keywords:
        assert kw not in src_text, f"Forbidden WS keyword found: {kw}"


def test_owner_stopped_immediate_exit(tmp_path, mock_server):
    """Test 10: When owner state is STOPPED, capture halts immediately with exit 1 and sends zero requests."""
    server, api_url = mock_server
    my_pid = os.getpid()
    owner_file = tmp_path / "owner_state.json"
    owner_file.write_text(json.dumps({
        "status": "STOPPED",
        "exit_reason": "COLLECTOR_EXIT_0",
        "owner_pid": my_pid,
        "collector_pid": my_pid,
    }))

    out_dir = tmp_path / "capture"
    witness = BoundedOrderCapture(
        api_url=api_url,
        out_dir=out_dir,
        owner_state_file=owner_file,
        expected_owner_pid=my_pid,
        expected_collector_pid=my_pid,
        check_root_disk=False,
        test_mode=True,
    )
    rc = witness.run_bounded_loop(max_captures=5)
    assert rc != 0, f"Expected non-zero return code on stopped owner, got {rc}"

    state_data = json.loads(witness.state_file.read_text(encoding="utf-8"))
    assert state_data["status"] == "STOPPED"
    assert "OWNER_NOT_RUNNING" in state_data["last_reason"]
    assert len(server.request_times) == 0, "No network request should have been dispatched"


def test_production_configuration_enforcement(tmp_path):
    """Test 11: Production configuration forbids arbitrary URLs, missing guards, and non-/data out-dir."""
    my_pid = os.getpid()
    owner_file = tmp_path / "owner_state.json"
    health_file = tmp_path / "health.json"
    owner_file.write_text(json.dumps({"status": "COLLECTOR_RUNNING", "owner_pid": my_pid, "collector_pid": my_pid}))
    health_file.write_text(json.dumps({"healthy": True, "timestamp_wall": time.time()}))

    # 1. Custom URL in production is forbidden
    with pytest.raises(ValueError, match="PRODUCTION_API_URL_FORBIDDEN"):
        validate_production_configuration(
            api_url="http://example.com/custom_orders",
            out_dir=Path("/data/census_work/witness"),
            owner_state_file=owner_file,
            health_file=health_file,
            expected_owner_pid=my_pid,
            expected_collector_pid=my_pid,
            check_root_disk=True,
            root_path="/",
            test_mode=False,
        )

    # 2. Non-/data out_dir in production is forbidden
    with pytest.raises(ValueError, match="PRODUCTION_OUT_DIR_FORBIDDEN"):
        validate_production_configuration(
            api_url=DEFAULT_PUBLIC_API_URL,
            out_dir=Path("/tmp/not_data"),
            owner_state_file=owner_file,
            health_file=health_file,
            expected_owner_pid=my_pid,
            expected_collector_pid=my_pid,
            check_root_disk=True,
            root_path="/",
            test_mode=False,
        )

    # 3. Disabling disk check in production is forbidden
    with pytest.raises(ValueError, match="PRODUCTION_NO_DISK_CHECK_FORBIDDEN"):
        validate_production_configuration(
            api_url=DEFAULT_PUBLIC_API_URL,
            out_dir=Path("/data/census_work/witness"),
            owner_state_file=owner_file,
            health_file=health_file,
            expected_owner_pid=my_pid,
            expected_collector_pid=my_pid,
            check_root_disk=False,
            root_path="/",
            test_mode=False,
        )

    # 4. In test mode, non-loopback host is forbidden
    with pytest.raises(ValueError, match="TEST_MODE_REQUIRES_LOOPBACK_HOST"):
        validate_production_configuration(
            api_url="http://192.168.1.100:8000/orders",
            out_dir=Path("/tmp/test"),
            owner_state_file=None,
            health_file=None,
            expected_owner_pid=None,
            expected_collector_pid=None,
            check_root_disk=False,
            root_path="/",
            test_mode=True,
        )


def test_redirect_strictly_forbidden(tmp_path, mock_server):
    """Test 12: HTTP 301/302 redirects are strictly forbidden and aborted."""
    server, api_url = mock_server
    server.response_mode = "redirect_302"

    out_dir = tmp_path / "capture"
    witness = BoundedOrderCapture(
        api_url=api_url,
        out_dir=out_dir,
        check_root_disk=False,
        test_mode=True,
    )
    witness.init_directories()

    passed, reason, entry = witness.perform_single_capture()
    assert passed is False
    assert "REDIRECT_FORBIDDEN" in reason
    assert witness.errors_file.exists()
    err_text = witness.errors_file.read_text(encoding="utf-8")
    assert "REDIRECT_FORBIDDEN" in err_text


def test_loopback_integration_p4_created_during_sleep_http_count_zero(tmp_path, mock_server):
    """Test 13: Loopback integration: P4 marker created during throttle sleep -> HTTP count is 0."""
    server, api_url = mock_server
    server.response_mode = "normal"
    my_pid = os.getpid()

    owner_file = tmp_path / "owner_state.json"
    health_file = tmp_path / "health.json"
    p4_marker = tmp_path / "P4_WINDOW"

    owner_file.write_text(json.dumps({
        "status": "COLLECTOR_RUNNING",
        "owner_pid": my_pid,
        "collector_pid": my_pid,
    }))
    health_file.write_text(json.dumps({
        "healthy": True,
        "timestamp_wall": time.time(),
    }))

    out_dir = tmp_path / "capture"
    witness = BoundedOrderCapture(
        api_url=api_url,
        out_dir=out_dir,
        owner_state_file=owner_file,
        health_file=health_file,
        p4_marker=p4_marker,
        expected_owner_pid=my_pid,
        expected_collector_pid=my_pid,
        min_request_interval=1.0,
        check_root_disk=False,
        test_mode=True,
    )
    witness.init_directories()

    # Pre-set last request epoch to 0.5s ago so a 0.5s throttle sleep will trigger
    witness.last_actual_request_epoch = time.time() - 0.5

    # Launch a timer thread to create P4 marker during the sleep interval
    def create_p4_soon():
        time.sleep(0.1)
        p4_marker.write_text("P4 ACTIVE\n")

    t = threading.Thread(target=create_p4_soon)
    t.start()

    passed, reason, _ = witness.perform_single_capture()
    t.join()

    # Must fail closed before dispatching HTTP
    assert passed is False
    assert "P4_WINDOW_DETECTED" in reason
    assert len(server.request_times) == 0, f"Expected 0 HTTP requests dispatched, got {len(server.request_times)}"


def test_loopback_integration_owner_dead_during_sleep_http_count_zero(tmp_path, mock_server):
    """Test 14: Loopback integration: Owner dead / dead PID -> HTTP count is 0."""
    server, api_url = mock_server
    server.response_mode = "normal"
    my_pid = os.getpid()

    owner_file = tmp_path / "owner_state.json"
    health_file = tmp_path / "health.json"
    p4_marker = tmp_path / "P4_WINDOW"

    # Dead PID
    dead_pid = 99999999
    owner_file.write_text(json.dumps({
        "status": "COLLECTOR_RUNNING",
        "owner_pid": dead_pid,
        "collector_pid": my_pid,
    }))
    health_file.write_text(json.dumps({
        "healthy": True,
        "timestamp_wall": time.time(),
    }))

    out_dir = tmp_path / "capture"
    witness = BoundedOrderCapture(
        api_url=api_url,
        out_dir=out_dir,
        owner_state_file=owner_file,
        health_file=health_file,
        p4_marker=p4_marker,
        expected_owner_pid=dead_pid,
        expected_collector_pid=my_pid,
        min_request_interval=0.5,
        check_root_disk=False,
        test_mode=True,
    )
    witness.init_directories()
    witness.last_actual_request_epoch = time.time() - 0.2

    passed, reason, _ = witness.perform_single_capture()

    assert passed is False
    assert "OWNER_PROCESS_NOT_ALIVE" in reason
    assert len(server.request_times) == 0, f"Expected 0 HTTP requests dispatched, got {len(server.request_times)}"


def test_loopback_integration_health_stale_during_sleep_http_count_zero(tmp_path, mock_server):
    """Test 15: Loopback integration: Health becoming stale (> 1.0s) during sleep -> HTTP count is 0."""
    server, api_url = mock_server
    server.response_mode = "normal"
    my_pid = os.getpid()

    owner_file = tmp_path / "owner_state.json"
    health_file = tmp_path / "health.json"
    p4_marker = tmp_path / "P4_WINDOW"

    owner_file.write_text(json.dumps({
        "status": "COLLECTOR_RUNNING",
        "owner_pid": my_pid,
        "collector_pid": my_pid,
    }))
    # Health timestamp set to 0.7s ago
    health_file.write_text(json.dumps({
        "healthy": True,
        "timestamp_wall": time.time() - 0.7,
    }))

    out_dir = tmp_path / "capture"
    witness = BoundedOrderCapture(
        api_url=api_url,
        out_dir=out_dir,
        owner_state_file=owner_file,
        health_file=health_file,
        p4_marker=p4_marker,
        expected_owner_pid=my_pid,
        expected_collector_pid=my_pid,
        min_request_interval=0.8,
        check_root_disk=False,
        test_mode=True,
    )
    witness.init_directories()
    # Trigger 0.5s throttle sleep; 0.7s + 0.5s = 1.2s > 1.0s stale limit
    witness.last_actual_request_epoch = time.time() - 0.3

    passed, reason, _ = witness.perform_single_capture()

    assert passed is False
    assert "HEALTH_FILE_STALE" in reason
    assert len(server.request_times) == 0, f"Expected 0 HTTP requests dispatched, got {len(server.request_times)}"


def test_loopback_integration_disk_total_zero_http_count_zero(tmp_path, mock_server):
    """Test 16: Loopback integration: Disk total <= 0 fails closed before HTTP request -> HTTP count is 0."""
    server, api_url = mock_server
    server.response_mode = "normal"
    my_pid = os.getpid()

    owner_file = tmp_path / "owner_state.json"
    health_file = tmp_path / "health.json"
    p4_marker = tmp_path / "P4_WINDOW"

    owner_file.write_text(json.dumps({
        "status": "COLLECTOR_RUNNING",
        "owner_pid": my_pid,
        "collector_pid": my_pid,
    }))
    health_file.write_text(json.dumps({
        "healthy": True,
        "timestamp_wall": time.time(),
    }))

    out_dir = tmp_path / "capture"
    witness = BoundedOrderCapture(
        api_url=api_url,
        out_dir=out_dir,
        owner_state_file=owner_file,
        health_file=health_file,
        p4_marker=p4_marker,
        expected_owner_pid=my_pid,
        expected_collector_pid=my_pid,
        min_request_interval=0.2,
        check_root_disk=True,
        root_path=str(tmp_path),  # will check this path
        test_mode=True,
    )
    witness.init_directories()

    # Monkeypatch os.statvfs to return total = 0
    class MockStatVFS:
        f_blocks = 0
        f_bavail = 0

    original_statvfs = os.statvfs
    try:
        os.statvfs = lambda p: MockStatVFS()
        passed, reason, _ = witness.perform_single_capture()
        assert passed is False
        assert "DISK_TOTAL_BLOCKS_INVALID" in reason
        assert len(server.request_times) == 0, f"Expected 0 HTTP requests dispatched, got {len(server.request_times)}"
    finally:
        os.statvfs = original_statvfs
