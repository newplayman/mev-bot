#!/usr/bin/env python3
"""
tools/test_rpc_push_bench.py -- Offline unit and integration tests for tools.rpc_push_bench.
Zero external network calls, zero live secrets, zero SSH, zero transactions.
"""
from __future__ import annotations

import asyncio
import json
import socket
from pathlib import Path
from typing import Any, Dict, List, Optional
import pytest

from tools.rpc_push_bench import (
    ArrivalRecorder,
    DEFAULT_LOG_TOPICS,
    REDACTED,
    RpcWsEndpointWorker,
    SecretRedactor,
    _hex_to_int,
    _read_dotenv,
    compute_percentiles,
    format_markdown_summary,
    generate_benchmark_summary,
    load_endpoints_config,
    resolve_endpoint_url,
    run_benchmark,
)


def _get_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_read_dotenv_and_url_resolution(tmp_path: Path):
    dotenv_file = tmp_path / ".env.test"
    dotenv_file.write_text(
        "\n".join([
            "# Test secrets",
            "RH_SHADOW_RPC_WS_URL=wss://chainstack.example.com/ws/key123",
            "ATS_ALCHEMY_RH_HTTP=https://alchemy.example.com/v2/key456",
            "ATS_QUICKNODE_RH_HTTP=https://quicknode.example.com/key789",
            "ATS_DRPC_RH_HTTP=https://lb.drpc.org/ogrpc?network=robinhood&dkey=drpc_key_abc",
            "ATS_CUSTOM_RH_WS=wss://custom.example.com/feed",
        ]),
        encoding="utf-8",
    )

    env = _read_dotenv(dotenv_file)
    assert env["RH_SHADOW_RPC_WS_URL"] == "wss://chainstack.example.com/ws/key123"

    # Chainstack
    cs_url = resolve_endpoint_url("chainstack", env)
    assert cs_url == "wss://chainstack.example.com/ws/key123"

    # Alchemy (https -> wss)
    alc_url = resolve_endpoint_url("alchemy", env)
    assert alc_url == "wss://alchemy.example.com/v2/key456"

    # QuickNode (https -> wss)
    qn_url = resolve_endpoint_url("quicknode", env)
    assert qn_url == "wss://quicknode.example.com/key789"

    # dRPC (https -> wss and /ogrpc -> /ogws)
    drpc_url = resolve_endpoint_url("drpc", env)
    assert drpc_url == "wss://lb.drpc.org/ogws?network=robinhood&dkey=drpc_key_abc"

    # Custom
    custom_url = resolve_endpoint_url("custom", env)
    assert custom_url == "wss://custom.example.com/feed"

    # Unconfigured
    missing_url = resolve_endpoint_url("nonexistent", env)
    assert missing_url is None


def test_load_endpoints_config_and_redaction(tmp_path: Path, monkeypatch):
    dotenv_file = tmp_path / ".env.test"
    dotenv_file.write_text(
        "RH_SHADOW_RPC_WS_URL=wss://chainstack.com/token_from_file\n",
        encoding="utf-8",
    )
    # Process env override
    monkeypatch.setenv("ATS_ALCHEMY_RH_WS", "wss://alchemy.com/token_from_env")

    redactor = SecretRedactor()
    configured_urls, statuses = load_endpoints_config(
        secrets_file=dotenv_file,
        endpoint_names=["chainstack", "alchemy", "quicknode"],
        redactor=redactor,
    )

    assert statuses["chainstack"] is True
    assert statuses["alchemy"] is True
    assert statuses["quicknode"] is False
    assert configured_urls["chainstack"] == "wss://chainstack.com/token_from_file"
    assert configured_urls["alchemy"] == "wss://alchemy.com/token_from_env"
    assert "quicknode" not in configured_urls

    # Redaction checks
    raw_text = "Connecting to wss://chainstack.com/token_from_file and token_from_env failed!"
    clean_text = redactor.redact(raw_text)
    assert "token_from_file" not in clean_text
    assert "token_from_env" not in clean_text
    assert REDACTED in clean_text


def test_arrival_recorder_idempotency_and_file_output(tmp_path: Path):
    out_file = tmp_path / "arrivals.jsonl"
    redactor = SecretRedactor()
    redactor.add("secret_key_9999")

    recorder = ArrivalRecorder(out_file=out_file, redactor=redactor)

    # First record
    ok1 = recorder.record(source="alchemy", type_="newHeads", block_number=100, time_wall=1700000000.1, time_mono=10.1)
    assert ok1 is True

    # Duplicate record (same source, type, block_number) -> should be ignored
    ok2 = recorder.record(source="alchemy", type_="newHeads", block_number=100, time_wall=1700000000.2, time_mono=10.2)
    assert ok2 is False

    # Different type on same block
    ok3 = recorder.record(source="alchemy", type_="logs", block_number=100, time_wall=1700000000.3, time_mono=10.3)
    assert ok3 is True

    recorder.close()

    lines = [json.loads(l) for l in out_file.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(lines) == 2
    assert lines[0]["source"] == "alchemy"
    assert lines[0]["type"] == "newHeads"
    assert lines[0]["block_number"] == 100
    assert lines[1]["type"] == "logs"


def test_compute_percentiles_accuracy():
    # Empty
    assert compute_percentiles([]) == {10: 0.0, 50: 0.0, 90: 0.0, 99: 0.0}

    # Single value
    p_single = compute_percentiles([42.5])
    assert p_single[50] == 42.5

    # 101 evenly spaced values: 0, 1, 2, ..., 100
    values = [float(i) for i in range(101)]
    pcts = compute_percentiles(values)
    assert pcts[10] == 10.0
    assert pcts[50] == 50.0
    assert pcts[90] == 90.0
    assert pcts[99] == 99.0


def test_summary_status_degenerate_threshold():
    recorder = ArrivalRecorder()

    # Feed has 120 blocks (0 to 119)
    for b in range(120):
        recorder.record("feed", "feed", b, time_wall=100.0 + b, time_mono=10.0 + b * 0.1)

    # Endpoint A has 105 blocks (>= 100 -> OK)
    for b in range(105):
        # Arrives 5ms earlier than feed
        recorder.record("source_a", "newHeads", b, time_wall=100.0 + b, time_mono=10.0 + b * 0.1 - 0.005)

    # Endpoint B has only 50 blocks (< 100 -> DEGENERATE)
    for b in range(50):
        # Arrives 10ms later than feed
        recorder.record("source_b", "newHeads", b, time_wall=100.0 + b, time_mono=10.0 + b * 0.1 + 0.010)

    summary = generate_benchmark_summary(
        recorder=recorder,
        configured_endpoints=["source_a", "source_b"],
        workers={},
    )

    s_a = summary["source_a"]["newHeads"]
    assert s_a["status"] == "OK"
    assert s_a["n"] == 105
    assert s_a["p50_ms"] == -5.0  # 5ms earlier than feed is negative
    assert s_a["earlier_than_feed_pct"] == 100.0

    s_b = summary["source_b"]["newHeads"]
    assert s_b["status"] == "DEGENERATE"
    assert s_b["n"] == 50
    assert s_b["p50_ms"] == 10.0
    assert s_b["earlier_than_feed_pct"] == 0.0


def test_rate_limit_checking():
    worker = RpcWsEndpointWorker(
        name="test",
        ws_url="ws://127.0.0.1:9999",
        recorder=ArrivalRecorder(),
        duration_s=1.0,
        redactor=SecretRedactor(),
        max_requests_per_hour=3,
    )
    assert worker._check_rate_limit() is True
    worker._record_request()
    worker._record_request()
    worker._record_request()
    # Now has 3 requests
    assert worker._check_rate_limit() is False


@pytest.mark.asyncio
async def test_offline_full_benchmark_mock_servers(tmp_path: Path):
    """
    Spawns mock Sequencer Feed server and mock RPC WS server.
    Validates complete benchmarking flow, outputs, and secret redaction.
    """
    import websockets

    feed_port = _get_free_port()
    rpc_port = _get_free_port()

    secret_token = "ultra_secret_rpc_token_xyz888"
    fake_rpc_url = f"ws://127.0.0.1:{rpc_port}/{secret_token}"
    fake_feed_url = f"ws://127.0.0.1:{feed_port}/feed"

    dotenv_path = tmp_path / ".env.offline"
    dotenv_path.write_text(f"RH_SHADOW_RPC_WS_URL={fake_rpc_url}\n", encoding="utf-8")

    TOTAL_BLOCKS = 105

    # Mock Sequencer Feed handler
    async def feed_handler(websocket):
        for b in range(TOTAL_BLOCKS):
            msg = {
                "version": 1,
                "messages": [
                    {
                        "sequenceNumber": b,
                        "message": {
                            "message": {
                                "header": {"kind": 3, "blockNumber": b, "timestamp": 1700000000 + b}
                            }
                        },
                    }
                ],
            }
            await websocket.send(json.dumps(msg))
            await asyncio.sleep(0.005)
        # Keep open until benchmark finishes
        try:
            await websocket.wait_closed()
        except Exception:
            pass

    # Mock RPC WS handler
    async def rpc_handler(websocket):
        new_heads_sub = "0xsub_heads_1"
        logs_sub = "0xsub_logs_2"
        while True:
            try:
                raw = await websocket.recv()
                req = json.loads(raw)
                req_id = req.get("id")
                params = req.get("params", [])
                if params and params[0] == "newHeads":
                    await websocket.send(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": new_heads_sub}))
                elif params and params[0] == "logs":
                    await websocket.send(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": logs_sub}))
                    # Start broadcasting push notifications once both are subscribed
                    break
            except Exception:
                return

        for b in range(TOTAL_BLOCKS):
            # Send newHeads frame
            head_frame = {
                "jsonrpc": "2.0",
                "method": "eth_subscription",
                "params": {
                    "subscription": new_heads_sub,
                    "result": {"number": hex(b), "hash": f"0xhash{b}"},
                },
            }
            await websocket.send(json.dumps(head_frame))

            # Send logs frame
            log_frame = {
                "jsonrpc": "2.0",
                "method": "eth_subscription",
                "params": {
                    "subscription": logs_sub,
                    "result": {"blockNumber": hex(b), "topics": [DEFAULT_LOG_TOPICS[0]]},
                },
            }
            await websocket.send(json.dumps(log_frame))
            await asyncio.sleep(0.005)

        try:
            await websocket.wait_closed()
        except Exception:
            pass

    async with websockets.serve(feed_handler, "127.0.0.1", feed_port), websockets.serve(
        rpc_handler, "127.0.0.1", rpc_port
    ):
        out_dir = tmp_path / "bench_out"
        # Run benchmark for 1.5 seconds
        summary = await run_benchmark(
            secrets_file=dotenv_path,
            endpoints=["chainstack", "alchemy"],  # alchemy unconfigured
            duration_s=1.5,
            out_dir=out_dir,
            feed_url=fake_feed_url,
        )

        assert out_dir.exists()
        arrivals_file = out_dir / "arrivals.jsonl"
        summary_json_file = out_dir / "summary.json"
        summary_md_file = out_dir / "summary.md"

        assert arrivals_file.exists()
        assert summary_json_file.exists()
        assert summary_md_file.exists()

        # Check endpoints status
        assert "chainstack" in summary["configured_endpoints"]
        assert "alchemy" in summary["unconfigured_endpoints"]

        # Check that chainstack results were computed
        cs_res = summary["results"]["chainstack"]
        assert cs_res["newHeads"]["n"] >= 100
        assert cs_res["newHeads"]["status"] == "OK"
        assert cs_res["logs"]["status"] == "OK"

        # Check that secret_token was NOT leaked into arrivals.jsonl, summary.json, summary.md
        arrivals_content = arrivals_file.read_text(encoding="utf-8")
        summary_json_content = summary_json_file.read_text(encoding="utf-8")
        summary_md_content = summary_md_file.read_text(encoding="utf-8")

        assert secret_token not in arrivals_content
        assert secret_token not in summary_json_content
        assert secret_token not in summary_md_content


@pytest.mark.asyncio
async def test_offline_reconnect_and_logs_rejection(tmp_path: Path):
    """
    Tests:
    1. Reconnect count increments when connection drops.
    2. Logs subscription rejection degrades to newHeads only and notes logs_unsupported=True.
    """
    import websockets

    rpc_port = _get_free_port()
    secret_token = "secret_reconnect_token_456"
    fake_rpc_url = f"ws://127.0.0.1:{rpc_port}/{secret_token}"

    dotenv_path = tmp_path / ".env.reconnect"
    dotenv_path.write_text(f"RH_SHADOW_RPC_WS_URL={fake_rpc_url}\n", encoding="utf-8")

    first_connection = True

    async def flaky_rpc_handler(websocket):
        nonlocal first_connection
        new_heads_sub = "0xsub_heads_flaky"
        raw = await websocket.recv()
        req = json.loads(raw)
        await websocket.send(json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": new_heads_sub}))

        # If logs requested, simulate error rejection
        raw_logs = await websocket.recv()
        req_logs = json.loads(raw_logs)
        await websocket.send(
            json.dumps({
                "jsonrpc": "2.0",
                "id": req_logs["id"],
                "error": {"code": -32602, "message": "filter without address not allowed"},
            })
        )

        if first_connection:
            first_connection = False
            # Force disconnect to trigger reconnect logic
            await websocket.close()
            return

        # On second connection, send one block then wait
        await websocket.send(
            json.dumps({
                "jsonrpc": "2.0",
                "method": "eth_subscription",
                "params": {"subscription": new_heads_sub, "result": {"number": "0x10"}},
            })
        )
        try:
            await websocket.wait_closed()
        except Exception:
            pass

    feed_port = _get_free_port()

    async def empty_feed_handler(websocket):
        try:
            await websocket.wait_closed()
        except Exception:
            pass

    async with websockets.serve(flaky_rpc_handler, "127.0.0.1", rpc_port), websockets.serve(
        empty_feed_handler, "127.0.0.1", feed_port
    ):
        out_dir = tmp_path / "flaky_out"
        summary = await run_benchmark(
            secrets_file=dotenv_path,
            endpoints=["chainstack"],
            duration_s=1.5,
            out_dir=out_dir,
            feed_url=f"ws://127.0.0.1:{feed_port}/feed",
        )

        cs_res = summary["results"]["chainstack"]
        # Reconnect count should be at least 1
        assert cs_res["reconnect_count"] >= 1
        # logs_unsupported should be True
        assert cs_res["logs_unsupported"] is True
        assert cs_res["logs"]["logs_unsupported"] is True
        assert cs_res["logs"]["status"] == "DEGENERATE"


def test_cli_execution(tmp_path: Path, capsys):
    """Verifies that the CLI entry point main() runs successfully and leaves no secrets in stdout."""
    from tools.rpc_push_bench import main

    dotenv_path = tmp_path / ".env.cli"
    secret_key = "secret_cli_token_999000"
    dotenv_path.write_text(f"RH_SHADOW_RPC_WS_URL=wss://test.io/{secret_key}\n", encoding="utf-8")
    out_dir = tmp_path / "cli_out"

    # Run for 0.1s against a dummy feed port that will immediately timeout/fail quietly
    dummy_port = _get_free_port()
    rc = main([
        "--secrets-file",
        str(dotenv_path),
        "--endpoints",
        "chainstack,alchemy",
        "--duration-s",
        "0.2",
        "--out",
        str(out_dir),
        "--feed-url",
        f"ws://127.0.0.1:{dummy_port}/feed",
    ])
    assert rc == 0
    assert (out_dir / "summary.json").exists()
    assert (out_dir / "summary.md").exists()
    assert (out_dir / "arrivals.jsonl").exists()

    captured = capsys.readouterr()
    assert secret_key not in captured.out
    assert secret_key not in captured.err
    assert "chainstack: configured=True" in captured.out
    assert "alchemy: configured=False" in captured.out


def test_multiple_secrets_files_precedence_and_redaction(tmp_path: Path):
    """
    Verifies that multiple secrets files are merged in order of appearance:
    earlier files take precedence and later files do not overwrite existing keys.
    Also verifies all secrets across files are redacted.
    """
    f1 = tmp_path / "secrets1.env"
    f2 = tmp_path / "secrets2.env"
    f3 = tmp_path / "secrets3.env"

    token_f1_alc = "secret_alc_token_111111"
    token_f1_drpc = "secret_drpc_token_111111"
    token_f2_drpc = "secret_drpc_token_222222"
    token_f2_qn = "secret_qn_token_222222"
    token_f3_qn = "secret_qn_token_333333"
    token_f3_cs = "secret_cs_token_333333"

    f1.write_text(
        f"ATS_ALCHEMY_RH_WS=wss://alchemy.example.com/v2/{token_f1_alc}\n"
        f"ATS_DRPC_RH_WS=wss://drpc.example.com/{token_f1_drpc}\n",
        encoding="utf-8",
    )
    f2.write_text(
        f"ATS_DRPC_RH_WS=wss://drpc.example.com/{token_f2_drpc}\n"
        f"ATS_QUICKNODE_RH_WS=wss://quicknode.example.com/{token_f2_qn}\n",
        encoding="utf-8",
    )
    f3.write_text(
        f"ATS_QUICKNODE_RH_WS=wss://quicknode.example.com/{token_f3_qn}\n"
        f"RH_SHADOW_RPC_WS_URL=wss://chainstack.example.com/{token_f3_cs}\n",
        encoding="utf-8",
    )

    redactor = SecretRedactor()
    urls, statuses = load_endpoints_config(
        secrets_file=[f1, f2, f3],
        endpoint_names=["chainstack", "alchemy", "drpc", "quicknode"],
        redactor=redactor,
    )

    assert statuses["alchemy"] is True
    assert statuses["drpc"] is True
    assert statuses["quicknode"] is True
    assert statuses["chainstack"] is True

    # Earlier file takes precedence: drpc comes from f1, not f2
    assert token_f1_drpc in urls["drpc"]
    assert token_f2_drpc not in urls["drpc"]

    # quicknode comes from f2, not f3
    assert token_f2_qn in urls["quicknode"]
    assert token_f3_qn not in urls["quicknode"]

    # alchemy comes from f1, chainstack from f3
    assert token_f1_alc in urls["alchemy"]
    assert token_f3_cs in urls["chainstack"]

    # Redaction checks: all configured tokens must be redacted
    test_str = f"urls: {urls['alchemy']}, {urls['drpc']}, {urls['quicknode']}, {urls['chainstack']}"
    redacted_str = redactor.redact(test_str)
    assert token_f1_alc not in redacted_str
    assert token_f1_drpc not in redacted_str
    assert token_f2_qn not in redacted_str
    assert token_f3_cs not in redacted_str
    assert REDACTED in redacted_str


@pytest.mark.asyncio
async def test_offline_newheads_only_mock_server(tmp_path: Path):
    """
    Verifies that when --newheads-only is enabled:
    1. The mock RPC server receives ZERO logs subscription requests.
    2. Only newHeads is subscribed.
    3. Summary records logs_subscribed=False.
    """
    import websockets

    feed_port = _get_free_port()
    rpc_port = _get_free_port()
    secret_token = "secret_newheads_token_777777"
    fake_rpc_url = f"ws://127.0.0.1:{rpc_port}/{secret_token}"
    fake_feed_url = f"ws://127.0.0.1:{feed_port}/feed"

    dotenv_path = tmp_path / ".env.newheads"
    dotenv_path.write_text(f"RH_SHADOW_RPC_WS_URL={fake_rpc_url}\n", encoding="utf-8")

    received_rpc_requests: List[Dict[str, Any]] = []

    async def rpc_handler(websocket):
        new_heads_sub = "0xsub_heads_only"
        async for raw in websocket:
            try:
                req = json.loads(raw)
            except Exception:
                continue
            received_rpc_requests.append(req)
            params = req.get("params", [])
            if params and params[0] == "newHeads":
                await websocket.send(json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": new_heads_sub}))
                # Immediately push a couple newHeads blocks
                for b in range(105):
                    head_frame = {
                        "jsonrpc": "2.0",
                        "method": "eth_subscription",
                        "params": {
                            "subscription": new_heads_sub,
                            "result": {"number": hex(b), "hash": f"0xhash{b}"},
                        },
                    }
                    await websocket.send(json.dumps(head_frame))
                    await asyncio.sleep(0.002)

    async def feed_handler(websocket):
        for b in range(105):
            msg = {
                "version": 1,
                "messages": [
                    {
                        "sequenceNumber": b,
                        "message": {
                            "message": {
                                "header": {"kind": 3, "blockNumber": b, "timestamp": 1700000000 + b}
                            }
                        },
                    }
                ],
            }
            await websocket.send(json.dumps(msg))
            await asyncio.sleep(0.002)
        try:
            await websocket.wait_closed()
        except Exception:
            pass

    async with websockets.serve(feed_handler, "127.0.0.1", feed_port), websockets.serve(
        rpc_handler, "127.0.0.1", rpc_port
    ):
        out_dir = tmp_path / "newheads_out"
        summary = await run_benchmark(
            secrets_file=dotenv_path,
            endpoints=["chainstack"],
            duration_s=1.0,
            out_dir=out_dir,
            feed_url=fake_feed_url,
            newheads_only=True,
        )

        # 1. Verify fake server received NO logs subscriptions
        assert len(received_rpc_requests) > 0
        for req in received_rpc_requests:
            params = req.get("params", [])
            assert "logs" not in params, f"Unexpected logs subscription received: {req}"
            assert req.get("method") == "eth_subscribe"
            assert params[0] == "newHeads"

        # 2. Verify summary outputs indicate logs_subscribed=False
        assert summary["logs_subscribed"] is False
        assert summary["newheads_only"] is True

        cs_res = summary["results"]["chainstack"]
        assert cs_res["logs_subscribed"] is False
        assert cs_res["logs"]["logs_subscribed"] is False
        assert cs_res["logs"]["n"] == 0
        assert cs_res["logs"]["status"] == "DEGENERATE"
        assert cs_res["newHeads"]["status"] == "OK"

        # Check summary.md
        md_text = (out_dir / "summary.md").read_text(encoding="utf-8")
        assert "- **Logs Subscribed**: false" in md_text

        # Check secret redaction
        json_text = (out_dir / "summary.json").read_text(encoding="utf-8")
        assert secret_token not in json_text
        assert secret_token not in md_text


def test_cli_multiple_secrets_and_newheads_only(tmp_path: Path, capsys):
    """
    Verifies that passing multiple --secrets-file and --newheads-only flags via CLI
    works correctly and leaves no secrets in stdout.
    """
    from tools.rpc_push_bench import main

    f1 = tmp_path / "env1"
    f2 = tmp_path / "env2"
    secret1 = "super_cli_secret_token_111"
    secret2 = "super_cli_secret_token_222"

    f1.write_text(f"RH_SHADOW_RPC_WS_URL=wss://test1.io/{secret1}\n", encoding="utf-8")
    f2.write_text(f"ATS_ALCHEMY_RH_WS=wss://test2.io/{secret2}\n", encoding="utf-8")

    out_dir = tmp_path / "cli_multi_out"
    dummy_port = _get_free_port()

    rc = main([
        "--secrets-file",
        str(f1),
        "--secrets-file",
        str(f2),
        "--newheads-only",
        "--endpoints",
        "chainstack,alchemy",
        "--duration-s",
        "0.2",
        "--out",
        str(out_dir),
        "--feed-url",
        f"ws://127.0.0.1:{dummy_port}/feed",
    ])
    assert rc == 0

    summary_json_file = out_dir / "summary.json"
    summary_md_file = out_dir / "summary.md"
    assert summary_json_file.exists()
    assert summary_md_file.exists()

    summary_data = json.loads(summary_json_file.read_text(encoding="utf-8"))
    assert summary_data["logs_subscribed"] is False
    assert summary_data["newheads_only"] is True
    assert "chainstack" in summary_data["configured_endpoints"]
    assert "alchemy" in summary_data["configured_endpoints"]

    captured = capsys.readouterr()
    assert secret1 not in captured.out
    assert secret2 not in captured.out
    assert secret1 not in summary_json_file.read_text(encoding="utf-8")
    assert secret2 not in summary_json_file.read_text(encoding="utf-8")
    assert secret1 not in summary_md_file.read_text(encoding="utf-8")
    assert secret2 not in summary_md_file.read_text(encoding="utf-8")


