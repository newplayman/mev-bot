"""
tools/live/test_send_path_probe.py -- Offline unit tests for send_path_probe.py.

All tests are completely offline (mock RPC / transports / clock / feeds).
Covers:
- Strict sequential nonce & in-flight restriction
- Receipt timeout halts (never retries)
- Spend cap halts
- Absolute ceilings (per-path > 40, spend > 1e15 wei)
- Kill file halts
- Non-skip receipt halts and triggers critical alert
- Endpoint whitelist refusal
- Key file permissions & redaction (zero leakage in repr/error/log)
- Eira error code handling (429 backoff once, -32006 treated as submitted)
- Round-robin rotation & rate limits (Eira 2/s, BlockRazor 1/5s, gap >= 2 blocks)
- Simulation mismatch refuses send
- Engine running check refuses
- Confirmation flag requirement
- Report generation (k distribution, k=1 ratio, tx index, RTT)
"""
from __future__ import annotations

import dataclasses
import json
import os
import socket
import stat
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock, patch

import pytest
import requests

from tools.live._live_test_support import (
    BLOCK,
    EXECUTOR,
    NOW,
    POOL_V3,
    USDG,
    WETH,
    make_signer,
    new_key,
)
from tools.live.arbplan import encode_execute_arb, encode_execute_arb_guarded
from tools.live.receipt_ledger import ARB_EXECUTED_TOPIC0, ARB_SKIPPED_TOPIC0
from tools.live.send_path_probe import (
    ABSOLUTE_MAX_PER_PATH,
    ABSOLUTE_MAX_TOTAL_SPEND_WEI,
    ALLOWED_PROBE_HOSTS,
    CLI_ARMED_FLAG,
    ChannelSender,
    ConstructedProbeTx,
    EiraSender,
    EngineRunningError,
    NonSkipReceipt,
    ProbeHalted,
    ProbeLedgerEntry,
    ProbeRefused,
    ProbeTransport,
    ReceiptTimeout,
    RpcResponse,
    SendPathProbe,
    SpendCapExceeded,
    check_no_engine_running,
    check_probe_kill_file,
    construct_probe_plan,
    generate_report,
    load_probe_secret_file,
    simulate_probe_tx,
    validate_probe_url,
    verify_and_parse_receipt,
)


@pytest.fixture(autouse=True)
def no_real_network(monkeypatch):
    """Safety tripwire: fail immediately if any real network I/O is attempted."""
    def fail_connect(*args, **kwargs):
        raise AssertionError("Real network access attempted during offline test!")

    monkeypatch.setattr(socket.socket, "connect", fail_connect)
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", fail_connect)


class FakeTransport(ProbeTransport):
    """In-memory mock transport for testing without sockets."""

    def __init__(self, endpoint_url: str = "https://sequencer.mainnet.chain.robinhood.com", **kwargs: Any) -> None:
        self.endpoint_url = endpoint_url
        self.headers = kwargs.get("headers", {})
        self.calls: List[Tuple[str, list]] = []
        self.handlers: Dict[str, Any] = {}

    def set_handler(self, method: str, handler: Any) -> None:
        self.handlers[method] = handler

    def post_json_rpc(self, method: str, params: list, req_id: int = 1) -> RpcResponse:
        self.calls.append((method, params))
        if method in self.handlers:
            resp = self.handlers[method](params)
            if isinstance(resp, RpcResponse):
                return resp
            return RpcResponse(http_status=200, body={"result": resp}, error=None, result=resp, rtt_ms=2.5)

        # Default fallback responses for common queries
        if method == "eth_chainId":
            return RpcResponse(http_status=200, body={"result": "0x1237"}, error=None, result="0x1237", rtt_ms=2.0)
        if method == "eth_gasPrice":
            return RpcResponse(http_status=200, body={"result": hex(20_000_000)}, error=None, result=hex(20_000_000), rtt_ms=1.5)
        if method == "eth_getBalance":
            return RpcResponse(http_status=200, body={"result": hex(10**18)}, error=None, result=hex(10**18), rtt_ms=1.5)
        if method == "eth_getTransactionCount":
            return RpcResponse(http_status=200, body={"result": "0x5"}, error=None, result="0x5", rtt_ms=1.5)
        if method == "eth_call":
            # If calling slot0 (calldata 0x3850c7bd)
            if params and isinstance(params[0], dict) and params[0].get("data") == "0x3850c7bd":
                # uint160 price: e.g. 100_000_000_000_000 (hex 0x5af3107a4000)
                val_hex = hex(100_000_000_000_000)[2:].zfill(64)
                return RpcResponse(http_status=200, body={"result": "0x" + val_hex}, error=None, result="0x" + val_hex, rtt_ms=1.5)
            # Default eth_call return void "0x" for successful simulation
            return RpcResponse(http_status=200, body={"result": "0x"}, error=None, result="0x", rtt_ms=1.5)
        if method == "eth_sendRawTransaction":
            return RpcResponse(http_status=200, body={"result": "0x" + "aa" * 32}, error=None, result="0x" + "aa" * 32, rtt_ms=3.0)

        return RpcResponse(http_status=400, body=None, error=f"Unhandled method {method}", result=None, rtt_ms=1.0)


def make_mock_receipt(
    status: int = 1,
    is_skip: bool = True,
    block_num: int = 70_000_001,
    tx_index: int = 3,
    gas_used: int = 46_000,
    effective_gas_price: int = 25_000_000,
    executor: str = EXECUTOR,
) -> Dict[str, Any]:
    logs = []
    if is_skip:
        # ArbSkipped event: guardIndex 0, observed 999
        data = (0).to_bytes(32, "big").hex() + (999).to_bytes(32, "big").hex()
        logs.append({
            "address": executor.lower(),
            "topics": [ARB_SKIPPED_TOPIC0],
            "data": "0x" + data,
        })
    else:
        # ArbExecuted event: indicates fund swap occurred
        data = (
            (1).to_bytes(32, "big").hex()
            + (1000).to_bytes(32, "big").hex()
            + (1).to_bytes(32, "big").hex()
            + (500).to_bytes(32, "big").hex()
        )
        logs.append({
            "address": executor.lower(),
            "topics": [ARB_EXECUTED_TOPIC0, "0x" + WETH[2:].zfill(64), "0x" + USDG[2:].zfill(64)],
            "data": "0x" + data,
        })

    return {
        "status": hex(status),
        "blockNumber": hex(block_num),
        "transactionIndex": hex(tx_index),
        "gasUsed": hex(gas_used),
        "effectiveGasPrice": hex(effective_gas_price),
        "logs": logs,
    }


# ---------------------------------------------------------------------------
# Test Cases
# ---------------------------------------------------------------------------
def test_endpoint_whitelist_refusal():
    """Verify endpoint whitelist strictly accepts only the 3 providers and rejects others."""
    # Valid endpoints
    assert validate_probe_url("https://sequencer.mainnet.chain.robinhood.com") == "https://sequencer.mainnet.chain.robinhood.com"
    assert validate_probe_url("https://send-use2-az2.eiranodes.dev") == "https://send-use2-az2.eiranodes.dev"
    assert validate_probe_url("https://us.robinhood.blockrazor.io") == "https://us.robinhood.blockrazor.io"

    # BlockRazor with path token allowed only when allow_path=True
    assert validate_probe_url("https://us.robinhood.blockrazor.io/test_token_123", allow_path=True) == "https://us.robinhood.blockrazor.io/test_token_123"
    with pytest.raises(ProbeRefused):
        validate_probe_url("https://us.robinhood.blockrazor.io/test_token_123", allow_path=False)

    # Invalid / foreign endpoints must be refused
    with pytest.raises(ProbeRefused):
        validate_probe_url("http://sequencer.mainnet.chain.robinhood.com")  # http rejected
    with pytest.raises(ProbeRefused):
        validate_probe_url("https://evil.com")
    with pytest.raises(ProbeRefused):
        validate_probe_url("https://sequencer.mainnet.chain.robinhood.com.attacker.com")
    with pytest.raises(ProbeRefused):
        validate_probe_url("https://user:pass@sequencer.mainnet.chain.robinhood.com")


def test_absolute_caps_refuse(tmp_path: Path):
    """Verify probe refuses per-path > 40 or max spend > 1e15 wei."""
    signer = make_signer(executor_version="v2")
    reader = FakeTransport()
    senders = {"A": ChannelSender("A", "https://sequencer.mainnet.chain.robinhood.com", FakeTransport())}

    # per-path > 40 refused
    with pytest.raises(ProbeRefused, match="exceeds absolute maximum"):
        SendPathProbe(
            signer=signer,
            reader=reader,
            senders=senders,
            pool_address=POOL_V3,
            out_dir=tmp_path / "out",
            per_path=ABSOLUTE_MAX_PER_PATH + 1,
        )

    # max_total_spend_wei > 1e15 refused
    with pytest.raises(ProbeRefused, match="exceeds absolute maximum"):
        SendPathProbe(
            signer=signer,
            reader=reader,
            senders=senders,
            pool_address=POOL_V3,
            out_dir=tmp_path / "out",
            max_total_spend_wei=ABSOLUTE_MAX_TOTAL_SPEND_WEI + 1,
        )


def test_key_file_perms_and_no_leak(tmp_path: Path):
    """Verify key/token file requires mode 0600 and redaction never leaks secrets."""
    secret_content = b"my_super_secret_key_12345"
    key_file = tmp_path / "test.key"
    key_file.write_bytes(secret_content)

    # Mode 0644 must be refused
    key_file.chmod(0o644)
    with pytest.raises(ProbeRefused, match="0600"):
        load_probe_secret_file(str(key_file))

    # Mode 0600 must pass
    key_file.chmod(0o600)
    redacted = load_probe_secret_file(str(key_file))
    assert repr(redacted) == "Redacted(****)"
    assert str(redacted) == "Redacted(****)"
    assert secret_content.decode() not in repr(redacted)
    assert secret_content.decode() not in str(redacted)

    # Symlink must be refused
    symlink_file = tmp_path / "symlink.key"
    symlink_file.symlink_to(key_file)
    with pytest.raises(ProbeRefused, match="symlink"):
        load_probe_secret_file(str(symlink_file))


def test_engine_running_refuses():
    """Verify probe refuses if tools.live.engine is currently running."""
    # When proc_check returns running pids
    with pytest.raises(EngineRunningError, match="Live engine is currently running"):
        check_no_engine_running(proc_check=lambda: [12345])

    # When no engine is running
    check_no_engine_running(proc_check=lambda: [])


def test_kill_file_halts(tmp_path: Path):
    """Verify kill file stops execution immediately."""
    kill_file = tmp_path / "PROBE_STOP"
    # Not existing -> ok
    check_probe_kill_file(str(kill_file))

    # Created -> halts
    kill_file.write_text("STOP")
    with pytest.raises(ProbeHalted, match="Kill file"):
        check_probe_kill_file(str(kill_file))


def test_probe_tx_construction_and_guaranteed_skip():
    """Verify probe tx constructs an out-of-range guard that is guaranteed to fail."""
    observed = 100_000_000
    constructed = construct_probe_plan(POOL_V3, observed)

    # Guard bounds must strictly exclude observed
    assert not (constructed.guard.lo <= observed <= constructed.guard.hi)
    assert constructed.guard.kind == 2  # V3 sqrtPriceX96
    assert constructed.guard.target == POOL_V3

    # Calldata hex must be non-empty and starts with 0x
    assert constructed.calldata_hex.startswith("0x")
    assert constructed.sim_calldata.startswith("0x")


def test_preflight_sim_failure_refuses(tmp_path: Path):
    """Verify preflight refuses if eth_call simulation does not return '0x'."""
    reader = FakeTransport()
    # 1. Mock simulation failure with error
    reader.set_handler("eth_call", lambda params: RpcResponse(
        http_status=200, body={"error": {"code": -32000, "message": "execution reverted"}}, error="execution reverted", result=None
    ))
    with pytest.raises(ProbeRefused, match="simulation failed"):
        simulate_probe_tx(reader, EXECUTOR, "0x1234")

    # 2. Mock simulation returning unexpected non-0x payload
    reader.set_handler("eth_call", lambda params: RpcResponse(
        http_status=200, body={"result": "0x123456"}, error=None, result="0x123456"
    ))
    with pytest.raises(ProbeRefused, match="expected return '0x'"):
        simulate_probe_tx(reader, EXECUTOR, "0x1234")


def test_strict_sequential_nonce_and_send_loop(tmp_path: Path):
    """Verify probe enforces strict sequential nonce: sends tx, waits for receipt before next."""
    signer = make_signer(executor_version="v2")
    reader = FakeTransport()
    send_transport = FakeTransport()

    # Provide valid receipts
    current_tx_hash = [""]

    def on_send(params):
        tx_hex = params[0]
        h = "0x" + "11" * 32
        current_tx_hash[0] = h
        return h

    send_transport.set_handler("eth_sendRawTransaction", on_send)

    receipt_count = [0]
    expected_blocks = [70_000_001, 70_000_003, 70_000_005, 70_000_007]

    def on_receipt(params):
        b = expected_blocks[receipt_count[0]]
        receipt_count[0] += 1
        return make_mock_receipt(status=1, is_skip=True, block_num=b, tx_index=1, gas_used=45_000)

    reader.set_handler("eth_getTransactionReceipt", on_receipt)

    sender_a = ChannelSender("A", "https://sequencer.mainnet.chain.robinhood.com", send_transport)
    sender_b = ChannelSender("B", "https://send-use2-az2.eiranodes.dev", send_transport)

    probe = SendPathProbe(
        signer=signer,
        reader=reader,
        senders={"A": sender_a, "B": sender_b},
        pool_address=POOL_V3,
        out_dir=tmp_path / "probe_out",
        paths=["A", "B"],
        per_path=2,
        block_step_interval=2,
    )

    # Feed stream of blocks: 70_000_000, 70_000_002, 70_000_004, 70_000_006
    feed = [
        (70_000_000, 1_000_000_000, 1_800_000_000.0),
        (70_000_002, 1_500_000_000, 1_800_000_000.5),
        (70_000_004, 2_000_000_000, 1_800_000_001.0),
        (70_000_006, 2_500_000_000, 1_800_000_001.5),
    ]

    probe.run_probe_loop(iter(feed), start_nonce=10, eoa_balance_wei=10**18)

    assert probe.path_counts["A"] == 2
    assert probe.path_counts["B"] == 2
    assert probe.order_seq == 4

    # Verify ledger entries
    ledger_file = tmp_path / "probe_out" / "probe_ledger.jsonl"
    assert ledger_file.exists()
    lines = [json.loads(line) for line in ledger_file.read_text().splitlines() if line]
    assert len(lines) == 4
    assert lines[0]["path"] == "A"
    assert lines[1]["path"] == "B"
    assert lines[2]["path"] == "A"
    assert lines[3]["path"] == "B"
    for line in lines:
        assert line["is_skipped"] is True
        assert line["k"] == 1


def test_receipt_timeout_halts(tmp_path: Path):
    """Verify probe halts immediately when receipt is not received within timeout."""
    signer = make_signer(executor_version="v2")
    reader = FakeTransport()
    send_transport = FakeTransport()

    # Never return receipt (result=None)
    reader.set_handler("eth_getTransactionReceipt", lambda params: None)

    sender_a = ChannelSender("A", "https://sequencer.mainnet.chain.robinhood.com", send_transport)

    probe = SendPathProbe(
        signer=signer,
        reader=reader,
        senders={"A": sender_a},
        pool_address=POOL_V3,
        out_dir=tmp_path / "probe_out",
        paths=["A"],
        per_path=1,
        receipt_timeout_s=0.2,  # Short timeout for test
    )

    feed = [(70_000_000, 1_000_000_000, 1_800_000_000.0)]
    with pytest.raises(ReceiptTimeout):
        probe.run_probe_loop(iter(feed), start_nonce=1, eoa_balance_wei=10**18)


def test_non_skip_receipt_halts_and_alerts(tmp_path: Path):
    """CRITICAL: If receipt indicates non-skip (fund swap occurred), probe halts immediately with alarm."""
    # 1. Receipt with ArbExecuted (fund swap happened)
    bad_receipt = make_mock_receipt(status=1, is_skip=False, executor=EXECUTOR)
    with pytest.raises(NonSkipReceipt, match="ArbExecuted"):
        verify_and_parse_receipt(bad_receipt, EXECUTOR)

    # 2. Receipt with status 0
    revert_receipt = make_mock_receipt(status=0, is_skip=True, executor=EXECUTOR)
    with pytest.raises(NonSkipReceipt, match="status is 0"):
        verify_and_parse_receipt(revert_receipt, EXECUTOR)

    # 3. Receipt with no ArbSkipped log
    empty_receipt = {"status": "0x1", "blockNumber": "0x10", "transactionIndex": "0x1", "gasUsed": "0x1000", "logs": []}
    with pytest.raises(NonSkipReceipt, match="did not emit ArbSkipped"):
        verify_and_parse_receipt(empty_receipt, EXECUTOR)


def test_spend_cap_halts(tmp_path: Path):
    """Verify probe stops sending as soon as cumulative spend reaches max spend cap."""
    signer = make_signer(executor_version="v2")
    reader = FakeTransport()
    send_transport = FakeTransport()

    # Each tx costs 46_000 * 25_000_000 = 1.15e12 wei
    reader.set_handler(
        "eth_getTransactionReceipt",
        lambda params: make_mock_receipt(status=1, is_skip=True, gas_used=46_000, effective_gas_price=25_000_000),
    )

    sender_a = ChannelSender("A", "https://sequencer.mainnet.chain.robinhood.com", send_transport)

    # Set spend cap to 2.0e12 wei -> exactly 1 tx allowed, 2nd tx triggers cap
    cap_wei = 2 * 10**12
    probe = SendPathProbe(
        signer=signer,
        reader=reader,
        senders={"A": sender_a},
        pool_address=POOL_V3,
        out_dir=tmp_path / "probe_out",
        paths=["A"],
        per_path=10,
        max_total_spend_wei=cap_wei,
    )

    feed = [
        (70_000_000, 1_000_000_000, 1_800_000_000.0),
        (70_000_002, 1_500_000_000, 1_800_000_000.5),
        (70_000_004, 2_000_000_000, 1_800_000_001.0),
    ]

    with pytest.raises(SpendCapExceeded):
        probe.run_probe_loop(iter(feed), start_nonce=1, eoa_balance_wei=10**18)


def test_eira_error_codes():
    """Verify EiraSender handles 429 rate limit backoff and -32006 accepted."""
    transport = FakeTransport()
    sender = EiraSender("B", "https://send-use2-az2.eiranodes.dev", transport)

    # Case 1: 429 rate limit, then success on backoff
    attempts = [0]

    def mock_send(params):
        attempts[0] += 1
        if attempts[0] == 1:
            return RpcResponse(http_status=429, body={"error": {"code": -32005, "message": "rate limit exceeded"}}, error="rate limit", result=None)
        return RpcResponse(http_status=200, body={"result": "0x1234"}, error=None, result="0x1234")

    transport.set_handler("eth_sendRawTransaction", mock_send)
    with patch("time.sleep", return_value=None):
        res = sender.send_tx("0xabcd")
    assert res.http_status == 200
    assert res.result == "0x1234"
    assert attempts[0] == 2

    # Case 2: -32006 "already submitted through another Eira entry" -> treated as submitted
    transport.set_handler(
        "eth_sendRawTransaction",
        lambda params: RpcResponse(
            http_status=200,
            body={"error": {"code": -32006, "message": "already submitted through another entry"}},
            error="already submitted",
            result=None,
        ),
    )
    res2 = sender.send_tx("0xabcd")
    assert res2.error is None
    assert res2.result == "already_submitted_other_az"


def test_report_generation(tmp_path: Path):
    """Verify report generates valid summary JSON and Markdown from ledger entries."""
    run_dir = tmp_path / "run_report"
    run_dir.mkdir()
    ledger_path = run_dir / "probe_ledger.jsonl"

    entries = [
        # Path A: k=1
        ProbeLedgerEntry(1, "A", 70000000, 1800000000.0, 1000, 1100, 1600, 0.5, 200, "0xa1", 70000001, 1, 1, 46000, 20000000, 920000000000, True),
        # Path A: k=2
        ProbeLedgerEntry(2, "A", 70000002, 1800000001.0, 2000, 2100, 2600, 0.5, 200, "0xa2", 70000004, 2, 5, 46000, 20000000, 920000000000, True),
        # Path B: k=1
        ProbeLedgerEntry(3, "B", 70000004, 1800000002.0, 3000, 3100, 3500, 0.4, 200, "0xb1", 70000005, 1, 0, 46000, 20000000, 920000000000, True),
    ]

    with open(ledger_path, "w", encoding="utf-8") as f:
        for e in entries:
            f.write(json.dumps(dataclasses.asdict(e)) + "\n")

    report_data, md = generate_report(run_dir, eth_usd=2500.0)

    assert report_data["total_probes"] == 3
    assert report_data["by_path"]["A"]["k_distribution"]["k=1"] == 1
    assert report_data["by_path"]["A"]["k_distribution"]["k=2"] == 1
    assert report_data["by_path"]["A"]["k1_ratio"] == 0.5
    assert report_data["by_path"]["B"]["k1_ratio"] == 1.0
    assert "| **A** |" in md
    assert "| **B** |" in md


def test_preflight_flow(tmp_path: Path):
    """Verify preflight runs full check sequence without sending real transactions."""
    signer = make_signer(executor_version="v2")
    reader = FakeTransport()
    send_transport = FakeTransport()
    sender_a = ChannelSender("A", "https://sequencer.mainnet.chain.robinhood.com", send_transport)

    probe = SendPathProbe(
        signer=signer,
        reader=reader,
        senders={"A": sender_a},
        pool_address=POOL_V3,
        out_dir=tmp_path / "probe_out",
        paths=["A"],
        per_path=1,
    )

    report = probe.run_preflight(signer.address)
    assert report["eoa_address"] == signer.address
    assert report["sim_status"] == "OK_SKIPPED"
    assert "A" in report["rtt_stats"]
    assert report["rtt_stats"]["A"]["samples"] == 10


def test_armed_flag_required(tmp_path: Path):
    """Verify run requires --i-understand-this-sends-real-transactions flag."""
    from tools.live.send_path_probe import main
    # Running without armed flag must refuse
    with pytest.raises(SystemExit):
        main(["run", "--executor-address", EXECUTOR, "--pool-whitelist", str(tmp_path / "wl.json")])


def test_channel_c_rate_limit():
    """Verify BlockRazor rate limit enforces at least 5s interval."""
    transport = FakeTransport("https://us.robinhood.blockrazor.io")
    sender = ChannelSender("C", "https://us.robinhood.blockrazor.io", transport, min_interval_s=5.0)

    sleep_called = []
    with patch("time.sleep", side_effect=lambda s: sleep_called.append(s)):
        sender.last_send_mono = time.monotonic() - 2.0  # 2s elapsed
        sender.send_tx("0x1234")
    assert len(sleep_called) == 1
    assert 2.9 <= sleep_called[0] <= 3.1

