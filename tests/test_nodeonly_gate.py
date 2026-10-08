"""tests/test_nodeonly_gate.py: Strict local unit and loopback integration tests for Node-Only Gate.

Enforces:
  - Zero external network requests (strictly 127.0.0.1 ephemeral local sockets).
  - No temporary file deletion (fixtures preserved in permanent test directory).
  - Official sequencer feed URL ban verification.
  - NewHeads frame validation, parsing, and reorg detection.
  - Health observer freshness deadline (fresh <= 1.0s, stale > 1.0s -> fail-closed).
  - Nitro log guard behind/backlog/source-error/disk-error fail-closed.
  - RPC gate allowlist: read-only headers/eth_call/callTracer permitted; send/filter-mutation/admin denied.
  - End-to-end integration across fake WS server, fake HTTP upstream, health watch, and RPC gate.
  - Supervisor pre-flight, port collision, hard ceiling, and child process lifecycle.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

from tools.chain_census.nodeonly_health_watch import (
    NodeOnlyHealthObserver,
    validate_new_head_frame,
    validate_node_url,
    BANNED_OFFICIAL_FEED_DOMAINS,
)
from tools.chain_census.nodeonly_log_summary import check_root_disk_available
from tools.chain_census.nodeonly_rpc_gate import (
    NodeOnlyGate,
    is_debug_trace_call_allowed,
    is_method_allowed,
    is_request_allowed,
    make_handler,
)
from tools.chain_census.nodeonly_supervisor import (
    HARD_CEILING_UTC_EPOCH,
    Supervisor,
    check_current_feed_zero,
    check_port_connectable,
    check_port_free,
)
from tools.chain_census.nodeonly_stop import verify_and_stop_supervisor


def get_ephemeral_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(scope="session")
def persistent_test_dir() -> Path:
    base = Path.cwd() / "evidence" / "test_run_artifacts"
    base.mkdir(parents=True, exist_ok=True)
    run_dir = base / f"run_{int(time.time())}_{os.getpid()}"
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


# =========================================================================
# SCOPE 1 & 2: Official Feed Ban & Local URL Validation
# =========================================================================

def test_official_feed_ban_rejection() -> None:
    for domain in BANNED_OFFICIAL_FEED_DOMAINS:
        with pytest.raises(ValueError, match="STRICT_FEED_BAN_VIOLATION"):
            validate_node_url(f"wss://{domain}/")

    # Non-local IP should be rejected
    with pytest.raises(ValueError, match="STRICT_LOCAL_GATE_VIOLATION"):
        validate_node_url("ws://192.168.1.100:8548")

    # Local loopback valid
    validate_node_url("ws://127.0.0.1:8548")
    validate_node_url("ws://localhost:8548")


# =========================================================================
# SCOPE 2: NewHeads Frame Parsing, Validation & Reorg Detection
# =========================================================================

def test_newhead_frame_validation() -> None:
    # 1. Valid Ack frame
    ack_frame = {"jsonrpc": "2.0", "id": 1, "result": "0x1234abcd"}
    valid, parsed, detail = validate_new_head_frame(ack_frame)
    assert valid is True
    assert parsed["is_ack"] is True
    assert parsed["sub_id"] == "0x1234abcd"

    # 2. Valid newHead frame
    valid_head = {
        "jsonrpc": "2.0",
        "method": "eth_subscription",
        "params": {
            "subscription": "0x1234abcd",
            "result": {
                "number": "0x10",
                "hash": "0x" + "a" * 64,
                "parentHash": "0x" + "b" * 64,
                "timestamp": "0x65000000",
            },
        },
    }
    valid, parsed, detail = validate_new_head_frame(valid_head)
    assert valid is True
    assert parsed["is_ack"] is False
    assert parsed["number"] == 16
    assert parsed["hash"] == "0x" + "a" * 64
    assert parsed["parent_hash"] == "0x" + "b" * 64

    # 3. Invalid headers: bad hash length, non-hex number, unsupported method
    bad_hash = {
        "jsonrpc": "2.0",
        "method": "eth_subscription",
        "params": {"subscription": "0x1", "result": {"number": "0x1", "hash": "0x1234"}},
    }
    valid, _, _ = validate_new_head_frame(bad_hash)
    assert valid is False

    bad_num = {
        "jsonrpc": "2.0",
        "method": "eth_subscription",
        "params": {"subscription": "0x1", "result": {"number": "not_hex", "hash": "0x" + "c" * 64}},
    }
    valid, _, _ = validate_new_head_frame(bad_num)
    assert valid is False


def test_observer_reorg_detection() -> None:
    obs = NodeOnlyHealthObserver(node_ws_url="ws://127.0.0.1:8548")
    t0 = time.monotonic()
    w0 = time.time()

    head1 = {
        "jsonrpc": "2.0",
        "method": "eth_subscription",
        "params": {
            "subscription": "0x1",
            "result": {
                "number": "0x64",  # 100
                "hash": "0x" + "1" * 64,
                "parentHash": "0x" + "0" * 64,
            },
        },
    }
    assert obs.record_node_frame(head1, recv_mono=t0, recv_wall=w0) is True
    assert obs.reorg_count == 0

    # Height regression reorg (100 -> 99)
    head_reorg = {
        "jsonrpc": "2.0",
        "method": "eth_subscription",
        "params": {
            "subscription": "0x1",
            "result": {
                "number": "0x63",  # 99
                "hash": "0x" + "2" * 64,
                "parentHash": "0x" + "0" * 64,
            },
        },
    }
    assert obs.record_node_frame(head_reorg, recv_mono=t0 + 0.1, recv_wall=w0 + 0.1) is True
    assert obs.reorg_count == 1
    assert "HEIGHT_REGRESSION" in obs.last_reorg_details["kind"]


# =========================================================================
# SCOPE 2: Freshness <= 1.0s and Fail-Closed Verification
# =========================================================================

def test_observer_strict_freshness_fail_closed(persistent_test_dir: Path) -> None:
    log_file = persistent_test_dir / "test_freshness_log.log"
    log_file.write_text(f"OK {json.dumps({'matched_lines': 0, 'source_error': False, 'observed_epoch': time.time()})}\n")

    obs = NodeOnlyHealthObserver(
        node_ws_url="ws://127.0.0.1:8548",
        node_log_file=str(log_file),
        freshness_threshold_s=1.0,
        disk_check_path="/Volumes/My Passport",
    )
    obs.node_connected = True

    t_now = time.monotonic()
    w_now = time.time()

    # Step 1: Recent observation (0.2s old) -> HEALTHY
    head = {
        "jsonrpc": "2.0",
        "method": "eth_subscription",
        "params": {"subscription": "0x1", "result": {"number": "0x10", "hash": "0x" + "a" * 64}},
    }
    obs.record_node_frame(head, recv_mono=t_now - 0.2, recv_wall=w_now - 0.2)
    ev = obs.evaluate()
    assert ev["healthy"] is True
    assert ev["fail_closed"] is False
    assert ev["status"] == "HEALTHY_NODE_ONLY"
    assert ev["feed_relative_lag"] is None
    assert ev["mode"] == "NODE_ONLY_WITH_LOG_GUARD"

    # Step 2: Stale observation (1.1s old, exceeds 1.0s) -> FAIL CLOSED
    obs.last_node_obs.recv_mono = t_now - 1.10
    obs.last_node_obs.recv_wall = w_now - 1.10
    ev_stale = obs.evaluate()
    assert ev_stale["healthy"] is False
    assert ev_stale["fail_closed"] is True
    assert ev_stale["status"] == "NODE_STALE_OR_DISCONNECTED"
    assert "diff=" in ev_stale["verdict_reason"]


def test_root_disk_threshold_fail_closed(persistent_test_dir: Path) -> None:
    log_file = persistent_test_dir / "test_disk_log.log"
    log_file.write_text(f"OK {json.dumps({'matched_lines': 0, 'source_error': False, 'observed_epoch': time.time()})}\n")

    # When disk_min_avail_ratio is set very high (e.g. 0.99), available space is < 99% -> triggers root disk exceeded
    obs = NodeOnlyHealthObserver(
        node_ws_url="ws://127.0.0.1:8548",
        node_log_file=str(log_file),
        freshness_threshold_s=1.0,
        disk_min_avail_ratio=0.99,
        disk_check_path="/Volumes/My Passport",
    )
    obs.node_connected = True
    head = {
        "jsonrpc": "2.0",
        "method": "eth_subscription",
        "params": {"subscription": "0x1", "result": {"number": "0x10", "hash": "0x" + "a" * 64}},
    }
    obs.record_node_frame(head, recv_mono=time.monotonic(), recv_wall=time.time())
    ev = obs.evaluate()
    assert ev["healthy"] is False
    assert ev["fail_closed"] is True
    assert ev["status"] == "ROOT_DISK_USAGE_EXCEEDED"
    assert "root_usage_ratio=" in ev["verdict_reason"]


def test_observer_nitro_log_guard_fail_closed(persistent_test_dir: Path) -> None:
    log_file = persistent_test_dir / "test_log_guard.log"
    obs = NodeOnlyHealthObserver(
        node_ws_url="ws://127.0.0.1:8548",
        node_log_file=str(log_file),
        freshness_threshold_s=1.0,
        disk_check_path="/Volumes/My Passport",
    )
    obs.node_connected = True
    t_now = time.monotonic()
    w_now = time.time()
    head = {
        "jsonrpc": "2.0",
        "method": "eth_subscription",
        "params": {"subscription": "0x1", "result": {"number": "0x10", "hash": "0x" + "a" * 64}},
    }
    obs.record_node_frame(head, recv_mono=t_now - 0.1, recv_wall=w_now - 0.1)

    # 1. Missing log file -> fail closed
    obs.node_log_file = str(log_file.with_name("missing_test_log_guard.log"))
    ev = obs.evaluate()
    assert ev["healthy"] is False
    assert ev["fail_closed"] is True
    assert "NODE_LOG_FILE_NOT_FOUND" in ev["status"]

    # 2. Behind/Backlog in log -> fail closed
    log_payload = {"matched_lines": 3, "source_error": False, "observed_epoch": time.time()}
    obs.node_log_file = str(log_file)
    log_file.write_text(f"behind backlog {json.dumps(log_payload)}\n")
    ev_behind = obs.evaluate()
    assert ev_behind["healthy"] is False
    assert ev_behind["fail_closed"] is True
    assert "NODE_LOG_BEHIND_BACKLOG_MATCHES_3" in ev_behind["status"]

    # 3. Source error in log -> fail closed
    log_payload_err = {"matched_lines": 0, "source_error": True, "source_detail": "timeout", "observed_epoch": time.time()}
    log_file.write_text(f"behind backlog {json.dumps(log_payload_err)}\n")
    ev_err = obs.evaluate()
    assert ev_err["healthy"] is False
    assert ev_err["fail_closed"] is True
    assert "NODE_LOG_SOURCE_ERROR" in ev_err["status"]

    # 4. Stale log (>30s) -> fail closed
    log_payload_old = {"matched_lines": 0, "source_error": False, "observed_epoch": time.time() - 40.0}
    log_file.write_text(f"OK {json.dumps(log_payload_old)}\n")
    ev_old = obs.evaluate()
    assert ev_old["healthy"] is False
    assert ev_old["fail_closed"] is True
    assert "NODE_LOG_STALE" in ev_old["status"]


def test_observer_p4_immediate_pause(persistent_test_dir: Path) -> None:
    p4_file = persistent_test_dir / "P4_WINDOW"
    log_file = persistent_test_dir / "p4_log.log"
    log_file.write_text(f"OK {json.dumps({'matched_lines': 0, 'source_error': False, 'observed_epoch': time.time()})}\n")

    p4_file.write_text("PAUSE_ACTIVE\n")
    obs = NodeOnlyHealthObserver(
        node_ws_url="ws://127.0.0.1:8548",
        node_log_file=str(log_file),
        pause_file=str(p4_file),
        disk_check_path="/Volumes/My Passport",
    )
    obs.node_connected = True
    ev = obs.evaluate()
    assert ev["healthy"] is False
    assert ev["fail_closed"] is True
    assert ev["status"] == "P4_PAUSED"


# =========================================================================
# SCOPE 1: RPC Gate Allowlist, Denials, and debug_traceCall
# =========================================================================

def test_rpc_gate_method_filtering() -> None:
    # Read-only allowed methods
    allowed_methods = [
        "eth_blockNumber",
        "eth_getBlockByNumber",
        "eth_call",
        "eth_getTransactionReceipt",
        "eth_gasPrice",
        "eth_estimateGas",
    ]
    for m in allowed_methods:
        assert is_method_allowed(m) is True, f"Method {m} should be allowed"

    # Strictly forbidden send and admin methods
    denied_methods = [
        "eth_sendRawTransaction",
        "eth_sendTransaction",
        "eth_sign",
        "personal_unlockAccount",
        "admin_peers",
        "txpool_content",
    ]
    for m in denied_methods:
        assert is_method_allowed(m) is False, f"Method {m} should be denied"

    # Filter mutation methods MUST be denied
    filter_mutations = [
        "eth_newBlockFilter",
        "eth_newFilter",
        "eth_uninstallFilter",
        "eth_getFilterChanges",
        "eth_getFilterLogs",
    ]
    for m in filter_mutations:
        assert is_method_allowed(m) is False, f"Filter mutation method {m} must be denied"


def test_rpc_gate_debug_trace_call_rules() -> None:
    # Valid callTracer debug_traceCall
    valid_call = {
        "method": "debug_traceCall",
        "params": [
            {
                "from": "0x1111111111111111111111111111111111111111",
                "to": "0x2222222222222222222222222222222222222222",
                "data": "0x123456",
                "gas": "0x100000",
                "value": "0x0",
            },
            "latest",
            {"tracer": "callTracer", "tracerConfig": {"withLog": True}},
        ],
    }
    allowed, reason = is_debug_trace_call_allowed(valid_call)
    assert allowed is True, f"Valid debug_traceCall rejected: {reason}"

    # Invalid: non-zero value
    value_call = {
        "method": "debug_traceCall",
        "params": [
            {
                "from": "0x1111111111111111111111111111111111111111",
                "to": "0x2222222222222222222222222222222222222222",
                "data": "0x123456",
                "gas": "0x100000",
                "value": "0x1",
            },
            "latest",
            {"tracer": "callTracer"},
        ],
    }
    allowed, reason = is_debug_trace_call_allowed(value_call)
    assert allowed is False
    assert "forbidden_non_zero_value" in reason

    # Invalid: stateOverrides injection
    override_call = {
        "method": "debug_traceCall",
        "params": [
            {
                "from": "0x1111111111111111111111111111111111111111",
                "to": "0x2222222222222222222222222222222222222222",
                "data": "0x123456",
                "gas": "0x100000",
                "value": "0x0",
            },
            "latest",
            {"tracer": "callTracer", "stateOverrides": {"0x...": {}}},
        ],
    }
    allowed, reason = is_debug_trace_call_allowed(override_call)
    assert allowed is False
    assert "state_or_block_overrides_forbidden" in reason

    # Invalid: non-callTracer tracer
    other_tracer = {
        "method": "debug_traceCall",
        "params": [
            {"from": "0x1111", "to": "0x2222", "data": "0x", "gas": "0x1000", "value": "0x0"},
            "latest",
            {"tracer": "prestateTracer"},
        ],
    }
    allowed, reason = is_debug_trace_call_allowed(other_tracer)
    assert allowed is False
    assert "expected_callTracer" in reason


# =========================================================================
# SCOPE 4: End-to-End Loopback Server Integration (Fake WS + Upstream + Gate)
# =========================================================================

class MockUpstreamHandler(BaseHTTPRequestHandler):
    def log_message(self, *args: Any) -> None:
        pass

    def do_POST(self) -> None:
        length = int(self.headers.get("content-length", 0))
        body = self.rfile.read(length)
        req = json.loads(body)
        calls = req if isinstance(req, list) else [req]
        resp = []
        for c in calls:
            method = c.get("method")
            cid = c.get("id")
            if method == "eth_blockNumber":
                resp.append({"jsonrpc": "2.0", "id": cid, "result": "0x100"})
            elif method == "debug_traceCall":
                resp.append({"jsonrpc": "2.0", "id": cid, "result": {"type": "CALL", "from": "0x1", "to": "0x2", "gasUsed": "0x5208"}})
            else:
                resp.append({"jsonrpc": "2.0", "id": cid, "result": "0x0"})

        out_data = json.dumps(resp[0] if not isinstance(req, list) else resp).encode("utf-8")
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(out_data)))
        self.end_headers()
        self.wfile.write(out_data)


def test_full_loopback_rpc_gate_e2e(persistent_test_dir: Path) -> None:
    # 1. Start mock HTTP upstream on random ephemeral port
    upstream_port = get_ephemeral_port()
    upstream_srv = HTTPServer(("127.0.0.1", upstream_port), MockUpstreamHandler)
    up_thread = threading.Thread(target=upstream_srv.serve_forever, daemon=True)
    up_thread.start()

    # 2. Setup health file
    health_file = persistent_test_dir / "e2e_health.json"
    health_data = {
        "mode": "NODE_ONLY_WITH_LOG_GUARD",
        "timestamp_wall": time.time(),
        "timestamp_monotonic": time.monotonic(),
        "healthy": True,
        "fail_closed": False,
        "status": "HEALTHY_NODE_ONLY",
        "verdict_reason": "e2e_init",
        "feed_relative_lag": None,
    }
    health_file.write_text(json.dumps(health_data, indent=2))

    # 3. Start NodeOnlyGate
    gate_port = get_ephemeral_port()
    import argparse
    gate_args = argparse.Namespace(
        listen=f"127.0.0.1:{gate_port}",
        upstream=f"http://127.0.0.1:{upstream_port}",
        max_rps=0.0,
        timeout_s=5.0,
        health_file=str(health_file),
        max_health_age_s=1.0,
        pause_file=str(persistent_test_dir / "E2E_P4"),
        disk_check_path="/Volumes/My Passport",
        disk_min_avail_ratio=0.15,
        stats=None,
    )
    gate = NodeOnlyGate(gate_args)
    handler = make_handler(gate)
    gate_srv = HTTPServer(("127.0.0.1", gate_port), handler)
    gate_thread = threading.Thread(target=gate_srv.serve_forever, daemon=True)
    gate_thread.start()

    try:
        # Client request helper
        def rpc_call(method: str, params: list = None) -> Tuple[int, dict]:
            payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or []}).encode("utf-8")
            req = urllib.request.Request(f"http://127.0.0.1:{gate_port}", data=payload, headers={"content-type": "application/json"})
            with urllib.request.urlopen(req, timeout=3.0) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))

        # Test A: Allowed eth_blockNumber while healthy
        status, res = rpc_call("eth_blockNumber")
        assert status == 200
        assert res.get("result") == "0x100"

        # Test B: Denied eth_sendRawTransaction
        status, res = rpc_call("eth_sendRawTransaction", ["0x1234"])
        assert status == 200
        assert "error" in res
        assert res["error"]["code"] == -32601
        assert "denied by nodeonly_rpc_gate" in res["error"]["message"]

        # Test C: Allowed fillsim debug_traceCall
        trace_params = [
            {"from": "0x1111111111111111111111111111111111111111", "to": "0x2222222222222222222222222222222222222222", "data": "0x", "gas": "0x1000", "value": "0x0"},
            "latest",
            {"tracer": "callTracer"},
        ]
        status, res = rpc_call("debug_traceCall", trace_params)
        assert status == 200
        assert "result" in res
        assert res["result"]["gasUsed"] == "0x5208"

        # Test D: Stale health file triggers gate pause / fail closed
        health_data["timestamp_wall"] = time.time() - 2.5
        health_file.write_text(json.dumps(health_data, indent=2))
        is_paused, reason = gate.is_paused()
        assert is_paused is True
        assert "HEALTH_FILE_STALE" in reason

    finally:
        gate_srv.shutdown()
        upstream_srv.shutdown()


# =========================================================================
# SCOPE 3: Supervisor Preflight, Deadline & Child Lifecycle Tests
# =========================================================================

def test_supervisor_preflight_and_bounds(persistent_test_dir: Path) -> None:
    work_dir = persistent_test_dir / "sup_test"
    work_dir.mkdir(parents=True, exist_ok=True)
    p4_file = work_dir / "P4_WINDOW"

    # Preflight fails if P4 exists
    p4_file.write_text("PAUSE\n")
    sup = Supervisor(
        work_dir=work_dir,
        p4_path=p4_file,
        target_duration_s=7200.0,
        port=18600,
        disk_check_path="/Volumes/My Passport",
    )
    with pytest.raises(RuntimeError, match="PREFLIGHT_FAIL_P4_WINDOW_EXISTS"):
        sup.preflight_check()

    # Missing feed-source proof is fail-closed even when the local port is free.
    assert check_port_free("127.0.0.1", sup.port) is True
    no_p4_sup = Supervisor(
        work_dir=work_dir / "no_p4_workdir",
        p4_path=work_dir / "P4_WINDOW_ABSENT",
        target_duration_s=7200.0,
        port=get_ephemeral_port(),
        disk_check_path="/Volumes/My Passport",
        test_mode=True,
    )
    with pytest.raises(RuntimeError, match="PREFLIGHT_FAIL_FEED_NOT_ZERO_OR_UNKNOWN"):
        no_p4_sup.preflight_check()

    # Hard ceiling check: duration must not exceed 2026-10-09T00:30Z
    assert sup.deadline_epoch <= HARD_CEILING_UTC_EPOCH
    assert sup.allowed_duration_s <= (HARD_CEILING_UTC_EPOCH - sup.start_epoch)


def test_supervisor_nonzero_child_lifecycle(persistent_test_dir: Path) -> None:
    work_dir = persistent_test_dir / "sup_child_test"
    work_dir.mkdir(parents=True, exist_ok=True)
    p4_file = work_dir / "P4_WINDOW"

    sup = Supervisor(
        work_dir=work_dir,
        p4_path=p4_file,
        target_duration_s=10.0,
        port=get_ephemeral_port(),
        disk_check_path="/Volumes/My Passport",
    )
    # Spawn a child that exits immediately with non-zero exit code
    p = sup.spawn("failing_child", [sys.executable, "-c", "import sys; sys.exit(42)"])
    p.wait(timeout=3.0)

    # Monitor should capture child exit and exit with error
    exited = p.poll()
    assert exited == 42
    sup.terminate_all_children()


@pytest.mark.asyncio
async def test_real_websocket_streaming_integration(persistent_test_dir: Path) -> None:
    import websockets

    ws_port = get_ephemeral_port()
    sub_id = "0x9876543210abcdef"
    headers_to_send = [
        {
            "jsonrpc": "2.0",
            "method": "eth_subscription",
            "params": {
                "subscription": sub_id,
                "result": {
                    "number": hex(1000 + i),
                    "hash": "0x" + f"{i:02x}" * 32,
                    "parentHash": "0x" + f"{max(0, i-1):02x}" * 32,
                    "timestamp": hex(int(time.time())),
                },
            },
        }
        for i in range(1, 4)
    ]

    async def fake_node_ws(websocket):
        # 1. Receive subscription request
        msg = await websocket.recv()
        req = json.loads(msg)
        assert req.get("method") == "eth_subscribe"
        # Send ack
        await websocket.send(json.dumps({"jsonrpc": "2.0", "id": req.get("id", 1), "result": sub_id}))

        # Send newHeads events
        for h in headers_to_send:
            await asyncio.sleep(0.05)
            await websocket.send(json.dumps(h))

        # Keep alive briefly
        await asyncio.sleep(0.2)

    async with websockets.serve(fake_node_ws, "127.0.0.1", ws_port):
        log_file = persistent_test_dir / "real_ws_log.log"
        log_file.write_text(f"OK {json.dumps({'matched_lines': 0, 'source_error': False, 'observed_epoch': time.time()})}\n")
        health_out = persistent_test_dir / "real_ws_health.json"

        obs = NodeOnlyHealthObserver(
            node_ws_url=f"ws://127.0.0.1:{ws_port}",
            node_log_file=str(log_file),
            freshness_threshold_s=1.0,
            disk_check_path="/Volumes/My Passport",
        )
        stop_event = asyncio.Event()

        from tools.chain_census.nodeonly_health_watch import run_driver
        driver_task = asyncio.create_task(
            run_driver(
                node_ws=f"ws://127.0.0.1:{ws_port}",
                out_file=str(health_out),
                observer=obs,
                eval_interval_s=0.05,
                stop_event=stop_event,
            )
        )

        # Wait for headers to stream and evaluate
        await asyncio.sleep(0.3)
        stop_event.set()
        await driver_task

        assert obs.subscription_id == sub_id
        assert obs.total_frames_received >= 3
        assert obs.highest_node_head >= 1003
        assert health_out.exists()
        h_data = json.loads(health_out.read_text(encoding="utf-8"))
        assert h_data["healthy"] is True
        assert h_data["fail_closed"] is False
        assert h_data["raw_metrics"]["node_head_number"] >= 1003


def test_log_summary_mock_cli(persistent_test_dir: Path) -> None:
    mock_log = persistent_test_dir / "docker_mock.log"
    mock_log.write_text("2026-10-08T15:00:00Z nitro: synced normally\n2026-10-08T15:00:01Z nitro: block execution ok\n")

    out_flags = persistent_test_dir / "cli_flags.log"
    import subprocess
    p = subprocess.run(
        [
            sys.executable,
            "tools/chain_census/nodeonly_log_summary.py",
            str(out_flags),
            "1.0",
            "--test-mode",
            "--mock-log-input",
            str(mock_log),
            "--sample-interval-s",
            "0.2",
            "--disk-check-path",
            "/Volumes/My Passport",
        ],
        capture_output=True,
        text=True,
        timeout=5,
    )
    assert p.returncode == 0
    assert out_flags.exists()
    content = out_flags.read_text()
    assert content.startswith("OK ")
    meta = json.loads(content[3:])
    assert meta["matched_lines"] == 0
    assert meta["source_error"] is False


# =========================================================================
# SCOPE 4: Newly Added Strict Integration Counterexample Tests
# =========================================================================

def test_negative_explicit_docker_container_argv(persistent_test_dir: Path) -> None:
    """1. Explicit --docker-container must be passed and recognized; default nitro rejected."""
    work_dir = persistent_test_dir / "case1_container_argv"
    work_dir.mkdir(parents=True, exist_ok=True)
    p4 = work_dir / "P4_WINDOW"

    sup = Supervisor(
        work_dir=work_dir,
        p4_path=p4,
        target_duration_s=10.0,
        prep_margin_s=10.0,
        disk_check_path="/Volumes/My Passport",
        docker_container="custom_nitro_prod_instance_01",
        test_mode=False,
    )
    assert sup.docker_container == "custom_nitro_prod_instance_01"

    sup_no_src = Supervisor(
        work_dir=work_dir,
        p4_path=p4,
        target_duration_s=10.0,
        prep_margin_s=10.0,
        disk_check_path="/Volumes/My Passport",
        docker_container=None,
        authorized_reader_file=None,
        test_mode=False,
    )
    with pytest.raises(RuntimeError, match="PREFLIGHT_FAIL_NO_LOG_SOURCE"):
        sup_no_src.preflight_check()


def test_negative_missing_log_source_refusal(persistent_test_dir: Path) -> None:
    """2. Refuses to start if no source is provided (CLI level)."""
    out_flags = persistent_test_dir / "flags_no_src.log"
    import subprocess
    p = subprocess.run(
        [
            sys.executable,
            "tools/chain_census/nodeonly_log_summary.py",
            str(out_flags),
            "1.0",
        ],
        capture_output=True,
        text=True,
        timeout=5,
    )
    assert p.returncode == 72
    assert "REFUSE_TO_START_NO_LOG_SOURCE" in p.stderr


def test_negative_mock_in_production_refusal(persistent_test_dir: Path) -> None:
    """3. Refuses mock input when running in production mode (absence of --test-mode)."""
    fake_log = persistent_test_dir / "fake.log"
    fake_log.write_text("OK line\n")
    out_flags = persistent_test_dir / "flags_mock_prod.log"
    import subprocess

    # log_summary rejects mock without --test-mode
    p = subprocess.run(
        [
            sys.executable,
            "tools/chain_census/nodeonly_log_summary.py",
            str(out_flags),
            "1.0",
            "--mock-log-input",
            str(fake_log),
        ],
        capture_output=True,
        text=True,
        timeout=5,
    )
    assert p.returncode == 71
    assert "REFUSE_TO_START_MOCK_IN_PRODUCTION" in p.stderr

    # Supervisor preflight also rejects mock_log_file when test_mode is False
    work_dir = persistent_test_dir / "case3_mock_prod"
    work_dir.mkdir(parents=True, exist_ok=True)
    sup = Supervisor(
        work_dir=work_dir,
        p4_path=work_dir / "P4",
        target_duration_s=10.0,
        prep_margin_s=10.0,
        disk_check_path="/Volumes/My Passport",
        docker_container="nitro_actual",
        test_mode=False,
    )
    with pytest.raises(RuntimeError, match="PREFLIGHT_FAIL_MOCK_IN_PRODUCTION"):
        sup.preflight_check(mock_log_file=str(fake_log))


def test_negative_feed_zero_unknown_ps_ss_refusal(monkeypatch: pytest.MonkeyPatch, persistent_test_dir: Path) -> None:
    """4. Feed zero check fails closed if ps or ss fails / returns unknown; never swallows errors."""
    import subprocess as sp_mod

    # Case 4a: ps fails (nonzero exit)
    def fake_run_ps_fail(*args: Any, **kwargs: Any) -> Any:
        cmd = args[0] if args else kwargs.get("args")
        if cmd and cmd[0] == "ps":
            return sp_mod.CompletedProcess(args=cmd, returncode=1, stdout="", stderr="ps failed")
        return sp_mod.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")

    ips = ["104.20.46.209", "104.20.24.117", "172.66.147.70"]
    proof = {"source": "retained FEEDZERO command record", "timestamp_utc": "2026-10-08T15:08:06Z", "scope": "observed feed IPs", "command": "ss -tanp | grep existing feed IPs", "known_feed_ips": ips}
    monkeypatch.setattr(subprocess, "run", fake_run_ps_fail)
    ok, reason, details = check_current_feed_zero(ips, source_proof=proof)
    assert ok is False
    assert "PS_COMMAND_FAILED" in reason
    assert details["ps_status"] == "PS_NONZERO_EXIT_1"

    # Case 4b: ps succeeds but socket check fails with no attestation -> UNKNOWN socket failclosed
    def fake_run_ss_fail(*args: Any, **kwargs: Any) -> Any:
        cmd = args[0] if args else kwargs.get("args")
        if cmd and cmd[0] == "ps":
            return sp_mod.CompletedProcess(args=cmd, returncode=0, stdout="1234 python /usr/bin/python", stderr="")
        return sp_mod.CompletedProcess(args=cmd, returncode=127, stdout="", stderr="ss command not found")

    monkeypatch.setattr(subprocess, "run", fake_run_ss_fail)
    ok2, reason2, details2 = check_current_feed_zero(ips, allow_external_attestation=False, source_proof=proof)
    assert ok2 is False
    assert "UNKNOWN_SOCKET_STATE_CANNOT_VERIFY_ZERO_FAILCLOSED" in reason2


def test_feed_socket_ownership_requires_proof_and_exact_nitro(monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess as sp_mod

    ips = ["104.20.0.0/16", "172.66.0.0/16"]
    proof = {"source": "retained read-only command record", "timestamp_utc": "2026-10-08T15:08:06Z", "scope": "observed feed IP ranges", "command": "ss -tanp | grep existing feed IP ranges", "known_feed_ips": ips}

    def install_outputs(ps_output: str, ss_output: str, ss_code: int = 0) -> None:
        def fake_run(cmd: List[str], **kwargs: Any) -> Any:
            if cmd[0] == "ps":
                return sp_mod.CompletedProcess(args=cmd, returncode=0, stdout=ps_output, stderr="")
            return sp_mod.CompletedProcess(args=cmd, returncode=ss_code, stdout=ss_output, stderr="")
        monkeypatch.setattr(subprocess, "run", fake_run)

    assert check_current_feed_zero(None, source_proof=proof)[0] is False

    # An existing Nitro-owned socket is allowed only when ss PID and ps executable agree.
    socket = "ESTAB 0 0 172.31.19.150:46382 172.66.147.70:443 users:((\"nitro\",pid=409016,fd=3588))"
    nitro_ps = "409016 nitro /usr/bin/nitro --node.feed.input.url=wss://feed.mainnet.chain.robinhood.com\n"
    install_outputs(nitro_ps, socket)
    ok, reason, details = check_current_feed_zero(ips, source_proof=proof)
    assert ok is True
    assert details["nitro_socket_count"] == 1
    assert details["nitro_config_reference_pids"] == [409016]

    # A process containing the word nitro in another executable is not trusted.
    install_outputs("409016 not-nitro-helper /usr/bin/not-nitro-helper --arg=feed.mainnet.chain.robinhood.com\n", socket)
    ok, reason, details = check_current_feed_zero(ips, source_proof=proof)
    assert ok is False and "PS_BANNED_KEYWORD_FOUND" in reason
    assert "comm=not-nitro-helper" in details["offenders"][0]

    # A forged nitro comm name does not override a different executable basename.
    install_outputs("409016 nitro /usr/bin/nitro-wrapper --arg=feed.mainnet.chain.robinhood.com\n", socket)
    ok, reason, details = check_current_feed_zero(ips, source_proof=proof)
    assert ok is False and "PS_BANNED_KEYWORD_FOUND" in reason
    assert "executable=nitro-wrapper" in details["offenders"][0]

    # A socket PID absent from the successful ps snapshot is also unverified.
    unknown_pid_socket = socket.replace("pid=409016", "pid=999999")
    install_outputs(nitro_ps, unknown_pid_socket)
    ok, reason, details = check_current_feed_zero(ips, source_proof=proof)
    assert ok is False and "NON_NITRO" in reason and "UNKNOWN" in details["offenders"][0]

    # A matching socket without ss PID ownership evidence is unknown and fail-closed.
    install_outputs(nitro_ps, "ESTAB 0 0 172.31.19.150:46382 172.66.147.70:443 users:((\"nitro\",fd=3588))")
    ok, reason, details = check_current_feed_zero(ips, source_proof=proof)
    assert ok is False and "UNKNOWN_FEED_SOCKET_OWNER" in reason

    install_outputs(nitro_ps, "", ss_code=127)
    ok, reason, details = check_current_feed_zero(ips, source_proof=proof)
    assert ok is False and "UNKNOWN_SOCKET_STATE" in reason


def test_exact_nitro_feed_configuration_reference_is_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess as sp_mod
    ips = ["104.20.46.209"]
    proof = {"source": "retained read-only command record", "timestamp_utc": "2026-10-08T15:08:06Z", "scope": "observed feed IP", "command": "sudo ss -tanp", "known_feed_ips": ips}
    ps = "409016 nitro /usr/local/bin/nitro --node.feed.input.url=wss://feed.mainnet.chain.robinhood.com\n"
    ss = "ESTAB 0 0 172.31.19.150:46382 104.20.46.209:443 users:((\"nitro\",pid=409016,fd=3588))"
    def fake_run(cmd: List[str], **kwargs: Any) -> Any:
        out = ps if cmd[0] == "ps" else ss
        return sp_mod.CompletedProcess(args=cmd, returncode=0, stdout=out, stderr="")
    monkeypatch.setattr(subprocess, "run", fake_run)
    ok, reason, details = check_current_feed_zero(ips, source_proof=proof, ss_use_sudo=True)
    assert ok is True, reason
    assert details["nitro_config_reference_pids"] == [409016]
    assert details["nitro_socket_count"] == 1


def test_nitro_like_or_non_nitro_feed_reference_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess as sp_mod
    ips = ["104.20.46.209"]
    proof = {"source": "retained read-only command record", "timestamp_utc": "2026-10-08T15:08:06Z", "scope": "observed feed IP", "command": "sudo ss -tanp", "known_feed_ips": ips}
    cases = [
        "409016 nitro-helper /usr/local/bin/nitro-helper --arg=feed.mainnet.chain.robinhood.com\n",
        "409016 nitro /usr/local/bin/nitro-wrapper --arg=feed.mainnet.chain.robinhood.com\n",
        "409016 docker /usr/bin/docker run --node.feed.input.url=wss://feed.mainnet.chain.robinhood.com\n",
    ]
    for ps in cases:
        def fake_run(cmd: List[str], **kwargs: Any) -> Any:
            out = ps if cmd[0] == "ps" else ""
            return sp_mod.CompletedProcess(args=cmd, returncode=0, stdout=out, stderr="")
        monkeypatch.setattr(subprocess, "run", fake_run)
        ok, reason, details = check_current_feed_zero(ips, source_proof=proof, ss_use_sudo=True)
        assert ok is False and "PS_BANNED_KEYWORD_FOUND" in reason
        assert details["ss_checked"] is False


def test_unknown_feed_socket_owner_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess as sp_mod
    ips = ["104.20.46.209"]
    proof = {"source": "retained read-only command record", "timestamp_utc": "2026-10-08T15:08:06Z", "scope": "observed feed IP", "command": "sudo ss -tanp", "known_feed_ips": ips}
    ps = "409016 nitro /usr/local/bin/nitro\n"
    ss = "ESTAB 0 0 172.31.19.150:46382 104.20.46.209:443 users:((\"nitro\",fd=3588))"
    def fake_run(cmd: List[str], **kwargs: Any) -> Any:
        out = ps if cmd[0] == "ps" else ss
        return sp_mod.CompletedProcess(args=cmd, returncode=0, stdout=out, stderr="")
    monkeypatch.setattr(subprocess, "run", fake_run)
    ok, reason, details = check_current_feed_zero(ips, source_proof=proof, ss_use_sudo=True)
    assert ok is False and "UNKNOWN_FEED_SOCKET_OWNER" in reason
    assert details["unknown_owner_count"] == 1


def test_docker_nitro_container_config_reference_without_docker_socket_is_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess as sp_mod
    ips = ["104.20.46.209", "172.66.147.70"]
    proof = {"source": "retained read-only command record", "timestamp_utc": "2026-10-08T15:08:06Z", "scope": "observed feed IP", "command": "sudo ss -tanp", "known_feed_ips": ips}
    # Relevant command-line fragment copied from the live node preflight at 16:34Z.
    ps = (
        "408971 docker /usr/bin/docker run --rm --name nitro --network host "
        "--node.feed.input.url=wss://feed.mainnet.chain.robinhood.com,wss://delayed-feed.mainnet.chain.robinhood.com\n"
        "409016 nitro /usr/local/bin/nitro --node.feed.input.url=wss://feed.mainnet.chain.robinhood.com\n"
    )
    ss = "ESTAB 0 0 172.31.19.150:46382 104.20.46.209:443 users:((\"nitro\",pid=409016,fd=3588))"
    calls: List[List[str]] = []
    def fake_run(cmd: List[str], **kwargs: Any) -> Any:
        calls.append(cmd)
        if cmd[0] == "ps": return sp_mod.CompletedProcess(args=cmd, returncode=0, stdout=ps, stderr="")
        if cmd[0] == "docker": return sp_mod.CompletedProcess(args=cmd, returncode=0, stdout="409016\n", stderr="")
        return sp_mod.CompletedProcess(args=cmd, returncode=0, stdout=ss, stderr="")
    monkeypatch.setattr(subprocess, "run", fake_run)
    ok, reason, details = check_current_feed_zero(ips, source_proof=proof, ss_use_sudo=True)
    assert ok is True, reason
    assert calls == [
        ["ps", "-eo", "pid=,comm=,args="],
        ["sudo", "-n", "ss", "-tanp"],
        ["docker", "inspect", "--format", "{{.State.Pid}}", "nitro"],
    ]
    assert details["docker_container_evidence"][0]["inspected_nitro_pid"] == 409016
    assert details["docker_container_evidence"][0]["known_feed_socket_owner_pids"] == [409016]


def test_docker_nitro_container_with_own_known_feed_socket_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess as sp_mod
    ips = ["104.20.46.209"]
    proof = {"source": "retained read-only command record", "timestamp_utc": "2026-10-08T15:08:06Z", "scope": "observed feed IP", "command": "sudo ss -tanp", "known_feed_ips": ips}
    ps = (
        "408971 docker /usr/bin/docker run --rm --name nitro --network host --node.feed.input.url=wss://feed.mainnet.chain.robinhood.com\n"
        "409016 nitro /usr/local/bin/nitro\n"
    )
    ss = "ESTAB 0 0 172.31.19.150:46382 104.20.46.209:443 users:((\"docker\",pid=408971,fd=12))"
    def fake_run(cmd: List[str], **kwargs: Any) -> Any:
        if cmd[0] == "ps": out = ps
        elif cmd[0] == "docker": out = "409016\n"
        else: out = ss
        return sp_mod.CompletedProcess(args=cmd, returncode=0, stdout=out, stderr="")
    monkeypatch.setattr(subprocess, "run", fake_run)
    ok, reason, details = check_current_feed_zero(ips, source_proof=proof, ss_use_sudo=True)
    assert ok is False and "NON_NITRO" in reason
    assert details["docker_container_evidence"] == []
    assert any("docker" in item for item in details["offenders"])


def test_feed_ss_sudo_mode_is_fixed_readonly_argv_and_failclosed(monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess as sp_mod

    ips = ["104.20.46.209"]
    proof = {"source": "retained read-only command record", "timestamp_utc": "2026-10-08T15:08:06Z", "scope": "observed feed IP", "command": "sudo ss -tanp", "known_feed_ips": ips}
    socket = "ESTAB 0 0 172.31.19.150:46382 104.20.46.209:443 users:((\"nitro\",pid=409016,fd=3588))"
    calls: List[List[str]] = []

    def fake_allowed(cmd: List[str], **kwargs: Any) -> Any:
        calls.append(cmd)
        if cmd[0] == "ps":
            return sp_mod.CompletedProcess(args=cmd, returncode=0, stdout="409016 nitro /usr/bin/nitro\n", stderr="")
        return sp_mod.CompletedProcess(args=cmd, returncode=0, stdout=socket, stderr="")

    monkeypatch.setattr(subprocess, "run", fake_allowed)
    ok, reason, details = check_current_feed_zero(ips, source_proof=proof, ss_use_sudo=True)
    assert ok is True
    assert calls == [["ps", "-eo", "pid=,comm=,args="], ["sudo", "-n", "ss", "-tanp"]]
    assert details["ss_command"] == ["sudo", "-n", "ss", "-tanp"]

    def fake_sudo_refused(cmd: List[str], **kwargs: Any) -> Any:
        if cmd[0] == "ps":
            return sp_mod.CompletedProcess(args=cmd, returncode=0, stdout="409016 nitro /usr/bin/nitro\n", stderr="")
        assert cmd == ["sudo", "-n", "ss", "-tanp"]
        return sp_mod.CompletedProcess(args=cmd, returncode=1, stdout="", stderr="sudo: a password is required")

    monkeypatch.setattr(subprocess, "run", fake_sudo_refused)
    denied, denied_reason, denied_details = check_current_feed_zero(ips, source_proof=proof, ss_use_sudo=True)
    assert denied is False
    assert "UNKNOWN_SOCKET_STATE_CANNOT_VERIFY_ZERO_FAILCLOSED" in denied_reason
    assert denied_details["ss_status"] == "SOCKET_CMD_NONZERO_EXIT_1"

    def fake_direct_default(cmd: List[str], **kwargs: Any) -> Any:
        if cmd[0] == "ps":
            return sp_mod.CompletedProcess(args=cmd, returncode=0, stdout="409016 nitro /usr/bin/nitro\n", stderr="")
        assert cmd == ["ss", "-tanp"]
        return sp_mod.CompletedProcess(args=cmd, returncode=127, stdout="", stderr="not found")

    monkeypatch.setattr(subprocess, "run", fake_direct_default)
    default_denied, _, default_details = check_current_feed_zero(ips, source_proof=proof)
    assert default_denied is False
    assert default_details["ss_command"] == ["ss", "-tanp"]


@pytest.mark.asyncio
async def test_packaged_supervisor_subprocess_loopback_readiness_rpc_and_stop(persistent_test_dir: Path) -> None:
    """Unpacks the delivery layout and exercises real supervisor/child processes over loopback only."""
    import tarfile
    import websockets

    package_root = persistent_test_dir / "packaged_supervisor_e2e"
    package_root.mkdir(parents=True, exist_ok=True)
    archive = package_root / "nodeonly_bundle.tar.gz"
    proof_source = persistent_test_dir / "feed_source_proof_fixture.json"
    feed_ips = ["104.20.46.209", "104.20.24.117", "172.66.147.70"]
    proof_source.write_text(json.dumps({
        "source": "test fixture derived from retained read-only evidence",
        "timestamp_utc": "2026-10-08T15:08:06Z", "scope": "known feed ranges",
        "command": "sudo ss -tanp | grep -E '104\\.20\\.|172\\.66\\.|feed' || true", "known_feed_ips": feed_ips,
    }), encoding="utf-8")
    source_files = [
        "nodeonly_health_watch.py", "nodeonly_log_summary.py", "nodeonly_rpc_gate.py",
        "nodeonly_supervisor.py", "nodeonly_stop.py",
    ]
    with tarfile.open(archive, "w:gz") as bundle:
        for name in source_files:
            bundle.add(Path("tools/chain_census") / name, arcname=f"tools/chain_census/{name}")
        bundle.add(proof_source, arcname="feed_source_proof.json")
    with tarfile.open(archive, "r:gz") as bundle:
        bundle.extractall(package_root, filter="data")

    # Exercise the same public pure-Python vendor dependency that the node runner must stage separately.
    vendor_archive = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_runtime/websockets-15.0.1-purepy.tar.gz")
    vendor_root = package_root / "vendor"
    vendor_root.mkdir()
    with tarfile.open(vendor_archive, "r:gz") as bundle:
        bundle.extractall(vendor_root, filter="data")
    vendor_probe = subprocess.run([
        sys.executable, "-c", "import websockets; print(websockets.__version__); print(websockets.__file__)",
    ], capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(vendor_root)}, timeout=5)
    assert vendor_probe.returncode == 0, vendor_probe.stderr
    assert vendor_probe.stdout.splitlines()[0] == "15.0.1"
    assert str(vendor_root) in vendor_probe.stdout.splitlines()[1]

    ws_port, upstream_port, gate_port = get_ephemeral_port(), get_ephemeral_port(), get_ephemeral_port()
    upstream_srv = HTTPServer(("127.0.0.1", upstream_port), MockUpstreamHandler)
    threading.Thread(target=upstream_srv.serve_forever, daemon=True).start()
    p4_path = package_root / "P4_WINDOW_ABSENT"
    mock_log = package_root / "mock_nitro.log"
    mock_log.write_text("nitro synced normally\n", encoding="utf-8")
    proof_path = package_root / "feed_source_proof.json"
    fake_bin = package_root / "fake_bin"
    fake_bin.mkdir()
    import shutil
    real_ps = shutil.which("ps")
    assert real_ps is not None
    (fake_bin / "ps").write_text(
        f"#!{sys.executable}\nimport subprocess, sys\n"
        "if '-eo' in sys.argv: print('1234 python /usr/bin/python')\n"
        f"else: sys.exit(subprocess.call([{real_ps!r}, *sys.argv[1:]]))\n",
        encoding="utf-8",
    )
    (fake_bin / "ss").write_text(f"#!{sys.executable}\nprint('State Recv-Q Send-Q Local Address:Port Peer Address:Port Process')\n", encoding="utf-8")
    (fake_bin / "ps").chmod(0o755)
    (fake_bin / "ss").chmod(0o755)
    env = {**os.environ, "PATH": str(fake_bin) + os.pathsep + os.environ.get("PATH", "")}
    headers = 0

    async def fake_node(websocket: Any) -> None:
        nonlocal headers
        request = json.loads(await websocket.recv())
        await websocket.send(json.dumps({"jsonrpc": "2.0", "id": request.get("id", 1), "result": "0xfeed"}))
        while True:
            headers += 1
            number = headers
            head = {"jsonrpc": "2.0", "method": "eth_subscription", "params": {"subscription": "0xfeed", "result": {
                "number": hex(number), "hash": "0x" + f"{number:02x}" * 32,
                "parentHash": "0x" + f"{max(0, number - 1):02x}" * 32, "timestamp": hex(int(time.time())),
            }}}
            await websocket.send(json.dumps(head))
            await asyncio.sleep(0.2)

    async with websockets.serve(fake_node, "127.0.0.1", ws_port):
        supervisor = package_root / "tools/chain_census/nodeonly_supervisor.py"
        proc = subprocess.Popen([
            sys.executable, str(supervisor), "--work-dir", str(package_root), "--p4-path", str(p4_path),
            "--node-ws", f"ws://127.0.0.1:{ws_port}", "--upstream-rpc", f"http://127.0.0.1:{upstream_port}",
            "--port", str(gate_port), "--duration-s", "30", "--prep-margin-s", "0", "--test-mode",
            "--mock-log-file", str(mock_log), "--feed-source-proof", str(proof_path),
            "--disk-check-path", "/Volumes/My Passport",
            "--purepy-deps", str(vendor_root),
        ], cwd=package_root, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            ready_path = package_root / "gate_readiness.json"
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline and not ready_path.exists() and proc.poll() is None:
                await asyncio.sleep(0.1)
            assert proc.poll() is None, (proc.stdout.read() if proc.stdout else "supervisor exited")
            readiness = json.loads(ready_path.read_text(encoding="utf-8"))
            assert readiness["gate_bound"] is True and readiness["healthy_observed"] is True
            payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "eth_call", "params": [{"to": "0x1", "data": "0x"}, "latest"]}).encode()
            request = urllib.request.Request(f"http://127.0.0.1:{gate_port}", data=payload, headers={"content-type": "application/json"})
            with urllib.request.urlopen(request, timeout=3) as response:
                assert json.loads(response.read())["result"] == "0x0"
            stop = subprocess.run([
                sys.executable, str(package_root / "tools/chain_census/nodeonly_stop.py"), "--work-dir", str(package_root),
            ], cwd=package_root, env=env, capture_output=True, text=True, timeout=15)
            assert stop.returncode == 0, stop.stdout + stop.stderr
            assert proc.wait(timeout=5) == 1
            final = json.loads((package_root / "gate_final.json").read_text(encoding="utf-8"))
            assert final["reason"] == "INTERRUPT_SIGNAL_15"
            assert final["children"] and all(child["exit"] is not None for child in final["children"].values())

            # Reuse the unpacked package for a second bounded run; a local test marker must stop only its own tree.
            p4_run = package_root / "p4_window_case"
            p4_run.mkdir()
            p4_marker = p4_run / "P4_WINDOW"
            p4_proc = subprocess.Popen([
                sys.executable, str(supervisor), "--work-dir", str(p4_run), "--p4-path", str(p4_marker),
                "--node-ws", f"ws://127.0.0.1:{ws_port}", "--upstream-rpc", f"http://127.0.0.1:{upstream_port}",
                "--port", str(gate_port), "--duration-s", "30", "--prep-margin-s", "0", "--test-mode",
                "--mock-log-file", str(mock_log), "--feed-source-proof", str(proof_path),
                "--disk-check-path", "/Volumes/My Passport",
                "--purepy-deps", str(vendor_root),
            ], cwd=package_root, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            p4_ready = p4_run / "gate_readiness.json"
            p4_deadline = time.monotonic() + 15
            while time.monotonic() < p4_deadline and not p4_ready.exists() and p4_proc.poll() is None:
                await asyncio.sleep(0.1)
            assert p4_proc.poll() is None and p4_ready.exists()
            p4_marker.write_text("local test trigger\n", encoding="utf-8")
            assert p4_proc.wait(timeout=10) == 1
            p4_final = json.loads((p4_run / "gate_final.json").read_text(encoding="utf-8"))
            assert p4_final["reason"] == "P4_WINDOW_DETECTED"
            assert p4_final["p4_detected"] is True
            assert p4_final["children"] and all(child["exit"] is not None for child in p4_final["children"].values())
            assert (p4_run / "P4_SEEN").exists()
        finally:
            if proc.poll() is None:
                proc.send_signal(15)
                proc.wait(timeout=10)
            if "p4_proc" in locals() and p4_proc.poll() is None:
                p4_proc.send_signal(15)
                p4_proc.wait(timeout=10)
            upstream_srv.shutdown()


def test_negative_safe_stop_no_p4_touch(persistent_test_dir: Path) -> None:
    """5. Targeted safe stop only touches own supervisor PID and NEVER creates or touches P4_WINDOW."""
    work_dir = persistent_test_dir / "case5_safe_stop"
    work_dir.mkdir(parents=True, exist_ok=True)
    p4_path = work_dir / "P4_WINDOW"
    assert not p4_path.exists()

    # Create dummy supervisor pid file pointing to non-existent PID
    pid_file = work_dir / "supervisor.pid.json"
    fake_pid_record = {
        "supervisor_pid": 99999999,  # Non-existent PID
        "cmd": ["python3", "tools/chain_census/nodeonly_supervisor.py", "--work-dir", str(work_dir)],
        "work_dir": str(work_dir),
    }
    pid_file.write_text(json.dumps(fake_pid_record), encoding="utf-8")

    success, reason, meta = verify_and_stop_supervisor(work_dir, timeout_s=1.0)
    assert success is True
    assert "ALREADY_DEAD" in reason
    assert not p4_path.exists(), "STOP MUST NEVER TOUCH OR CREATE P4_WINDOW"

    # Mismatched identity test: PID is alive, but command line does not match
    fake_pid_record["supervisor_pid"] = os.getpid()
    fake_pid_record["cmd"] = ["other_binary_not_supervisor"]
    pid_file.write_text(json.dumps(fake_pid_record), encoding="utf-8")

    success_mismatch, reason_mismatch, _ = verify_and_stop_supervisor(work_dir, timeout_s=1.0)
    assert success_mismatch is False
    assert "PID_IDENTITY_MISMATCH" in reason_mismatch
    assert not p4_path.exists(), "STOP MUST NEVER TOUCH OR CREATE P4_WINDOW"


def test_negative_health_schema_nan_inf_future_failclosed(persistent_test_dir: Path) -> None:
    """6. Numerical fields with NaN, Inf, future timestamps, or invalid types trigger typed fail-closed."""
    work_dir = persistent_test_dir / "case6_schema_nan"
    work_dir.mkdir(parents=True, exist_ok=True)
    h_file = work_dir / "health_nan.json"

    import argparse
    from tools.chain_census.nodeonly_rpc_gate import NodeOnlyGate
    args = argparse.Namespace(
        max_rps=0.0,
        health_file=str(h_file),
        max_health_age_s=1.0,
        pause_file=None,
        disk_check_path="/Volumes/My Passport",
        disk_min_avail_ratio=0.15,
        timeout_s=1.0,
        stats=None,
    )
    gate = NodeOnlyGate(args)

    # 6a. NaN timestamp_wall
    h_file.write_text(json.dumps({
        "healthy": True,
        "fail_closed": False,
        "timestamp_wall": float("nan"),
    }), encoding="utf-8")
    ok, reason = gate.check_health_file()
    assert ok is False
    assert "NON_FINITE" in reason

    # 6b. Future timestamp_wall (> now + 0.5s)
    h_file.write_text(json.dumps({
        "healthy": True,
        "fail_closed": False,
        "timestamp_wall": time.time() + 100.0,
    }), encoding="utf-8")
    ok, reason = gate.check_health_file()
    assert ok is False
    assert "FUTURE_TIMESTAMP" in reason

    # 6c. NaN in raw_metrics (node_arrival_age_s is NaN)
    h_file.write_text(json.dumps({
        "healthy": True,
        "fail_closed": False,
        "timestamp_wall": time.time(),
        "raw_metrics": {
            "node_arrival_age_s": float("nan"),
        }
    }), encoding="utf-8")
    ok, reason = gate.check_health_file()
    assert ok is False
    assert "RAW_METRIC_node_arrival_age_s_NON_FINITE" in reason

    # 6d. Check health observer check_log_file typed failures on NaN/future
    log_flag_file = work_dir / "log_flags_nan.log"
    obs = NodeOnlyHealthObserver(
        node_ws_url="ws://127.0.0.1:8548",
        node_log_file=str(log_flag_file),
    )

    # NaN observed_epoch
    log_flag_file.write_text('OK {"observed_epoch": "nan", "matched_lines": 0}\n', encoding="utf-8")
    l_ok, l_reason, _ = obs.check_log_file()
    assert l_ok is False
    assert "NON_FINITE" in l_reason

    # Future observed_epoch
    future_epoch = time.time() + 30.0
    log_flag_file.write_text(f'OK {{"observed_epoch": {future_epoch}, "matched_lines": 0}}\n', encoding="utf-8")
    l_ok2, l_reason2, _ = obs.check_log_file()
    assert l_ok2 is False
    assert "FUTURE_TIMESTAMP" in l_reason2


def test_negative_recheck_health_immediately_before_forward(persistent_test_dir: Path) -> None:
    """7. Gate re-verifies health immediately before actual network upstream forwarding; refuses if degraded."""
    work_dir = persistent_test_dir / "case7_recheck_upstream"
    work_dir.mkdir(parents=True, exist_ok=True)
    h_file = work_dir / "health_recheck.json"

    # Start with valid health
    h_file.write_text(json.dumps({
        "healthy": True,
        "fail_closed": False,
        "timestamp_wall": time.time(),
    }), encoding="utf-8")

    import argparse
    from tools.chain_census.nodeonly_rpc_gate import NodeOnlyGate
    args = argparse.Namespace(
        max_rps=0.0,
        health_file=str(h_file),
        max_health_age_s=1.0,
        pause_file=None,
        disk_check_path="/Volumes/My Passport",
        disk_min_avail_ratio=0.15,
        timeout_s=1.0,
        stats=None,
        upstream="http://127.0.0.1:8547",
    )
    gate = NodeOnlyGate(args)

    # Initial admission check passes
    gate.wait_admission(1)

    # Now health degrades right before upstream() executes
    h_file.write_text(json.dumps({
        "healthy": False,
        "fail_closed": True,
        "timestamp_wall": time.time(),
        "status": "NODE_STALE",
    }), encoding="utf-8")

    # Calling upstream must re-check health and abort
    with pytest.raises(RuntimeError, match="GATE_CLOSED_BEFORE_UPSTREAM_FORWARD"):
        gate.upstream(b'{"jsonrpc":"2.0","method":"eth_blockNumber","params":[],"id":1}')
