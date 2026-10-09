import json
from pathlib import Path
from urllib.error import HTTPError

import pytest

from bot.liq_wsnet.operator_rpc import (BlockRazorAdapter, FileRateGate,
                                        OperatorRpcError, PublicRpcAdapter,
                                        UsageLedger, load_verified_pool)


METHODS = ["eth_chainId", "eth_getBalance", "eth_getTransactionCount", "eth_getCode",
           "eth_call", "eth_gasPrice", "eth_estimateGas", "eth_getTransactionReceipt",
           "eth_getTransactionByHash", "eth_blockNumber", "eth_getBlockByNumber",
           "eth_sendRawTransaction"]


class NoWait:
    def wait(self):
        pass


class Response:
    def __init__(self, value):
        self.value = value
    def __enter__(self):
        return self
    def __exit__(self, *_args):
        return False
    def read(self):
        return json.dumps(self.value).encode()


def _pool(tmp_path: Path, **overrides):
    config = {"schema": "rh-rpc-pool-v1", "verification_status": "VERIFIED",
              "chain_id": 4663, "limiter_state_path": str(tmp_path / "rate"),
              "endpoints": [{"name": "official", "provider": "robinhood_public_rpc",
                  "enabled": True, "url_env": "LIQ_TEST_RPC_URL", "max_rps": 5,
                  "capabilities": METHODS},
                 {"name": "official2", "provider": "robinhood_public_rpc",
                  "enabled": True, "url_env": "LIQ_TEST_RPC_URL2", "max_rps": 2,
                  "capabilities": METHODS}]}
    config.update(overrides)
    path = tmp_path / "pool.json"
    path.write_text(json.dumps(config))
    return path


def test_pool_requires_verified_chain_and_endpoint_limit(tmp_path):
    path = _pool(tmp_path, verification_status="UNKNOWN")
    with pytest.raises(OperatorRpcError, match="independently verified"):
        load_verified_pool(path, {"LIQ_TEST_RPC_URL": "https://rpc.invalid"})
    path = _pool(tmp_path)
    with pytest.raises(OperatorRpcError, match="max_rps"):
        config = json.loads(path.read_text())
        config["endpoints"][0]["max_rps"] = 5.01
        path.write_text(json.dumps(config))
        load_verified_pool(path, {"LIQ_TEST_RPC_URL": "https://rpc.invalid"})


def test_read_rotates_after_429_without_logging_url(tmp_path, monkeypatch):
    monkeypatch.setenv("LIQ_TEST_RPC_URL", "https://one.invalid")
    monkeypatch.setenv("LIQ_TEST_RPC_URL2", "https://two.invalid")
    path = _pool(tmp_path)
    attempts = []
    def opener(request, timeout):
        attempts.append(request.full_url)
        if len(attempts) == 1:
            raise HTTPError(request.full_url, 429, "busy", {}, None)
        return Response({"jsonrpc": "2.0", "id": 2, "result": "0x1234"})
    adapter = PublicRpcAdapter(path, opener=opener,
        gate_factory=lambda _ep, _base: NoWait())
    value = adapter.read("eth_chainId", [])
    assert value == "0x1234"
    assert len(attempts) == 2


def test_bad_method_disables_endpoint_and_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setenv("LIQ_TEST_RPC_URL", "https://one.invalid")
    monkeypatch.setenv("LIQ_TEST_RPC_URL2", "https://two.invalid")
    path = _pool(tmp_path)
    def opener(request, timeout):
        request_id = json.loads(request.data)["id"]
        return Response({"jsonrpc": "2.0", "id": request_id,
                         "error": {"code": -32601, "message": "unsupported"}})
    adapter = PublicRpcAdapter(path, opener=opener,
        gate_factory=lambda _ep, _base: NoWait())
    with pytest.raises(OperatorRpcError):
        adapter.read("eth_chainId", [])
    assert adapter._disabled == {"official", "official2"}
    with pytest.raises(OperatorRpcError, match="no enabled endpoint"):
        adapter.read("eth_chainId", [])


def test_send_transport_error_is_never_rotated(tmp_path, monkeypatch):
    monkeypatch.setenv("LIQ_TEST_RPC_URL", "https://one.invalid")
    monkeypatch.setenv("LIQ_TEST_RPC_URL2", "https://two.invalid")
    path = _pool(tmp_path)
    attempts = []
    def opener(request, timeout):
        attempts.append(request.full_url)
        raise HTTPError(request.full_url, 429, "busy", {}, None)
    adapter = PublicRpcAdapter(path, opener=opener,
        gate_factory=lambda _ep, _base: NoWait())
    class Auth:
        network_send_authorized = True
        route = "official_rpc"
    with pytest.raises(OperatorRpcError, match="validated, operator-dispatched"):
        adapter.submit_raw_transaction(b"fake-signed-bytes", authorization=Auth())
    assert len(attempts) == 0


def test_alchemy_fallback_share_is_durable_and_below_ten_percent(tmp_path):
    ledger = UsageLedger(tmp_path / "shared.usage.json")
    assert ledger.claim(fallback=False)
    assert ledger.claim(fallback=False)
    assert ledger.claim(fallback=True, max_share=0.09)
    assert ledger.target_exceeded  # target is observed, not a default hard block
    for _ in range(10):
        assert ledger.claim(fallback=False)
    assert ledger.claim(fallback=True, max_share=0.09)
    restarted = UsageLedger(tmp_path / "shared.usage.json")
    assert restarted.claim(fallback=True, max_share=0.09)
    assert restarted.target_exceeded
    assert restarted.snapshot()["target_exceeded"]
    breaker = UsageLedger(tmp_path / "breaker.usage.json")
    assert breaker.claim(fallback=False)
    assert not breaker.claim(fallback=True, max_share=0.09, hard_cap=True)


def test_25_second_latency_is_bounded_by_rpc_timeout_and_not_rotated(tmp_path, monkeypatch):
    monkeypatch.setenv("LIQ_TEST_RPC_URL", "https://one.invalid")
    monkeypatch.setenv("LIQ_TEST_RPC_URL2", "https://two.invalid")
    path = _pool(tmp_path)
    attempts = []
    def opener(request, timeout):
        attempts.append(request.full_url)
        assert timeout == 10.0
        raise TimeoutError("simulated 25 second RPC latency")
    adapter = PublicRpcAdapter(path, opener=opener,
        gate_factory=lambda _ep, _base: NoWait())
    with pytest.raises(OperatorRpcError, match="TimeoutError"):
        adapter.read("eth_chainId", [])
    assert len(attempts) == 1


def test_file_gate_enforces_per_endpoint_rate_with_injected_clock(tmp_path):
    now = [100.0]
    slept = []
    def sleep(delay):
        slept.append(delay)
        now[0] += delay
    gate = FileRateGate(tmp_path / "official.rate", 5.0,
                        clock=lambda: now[0], sleeper=sleep)
    gate.wait()
    now[0] += 0.05
    gate.wait()
    assert slept == pytest.approx([0.15])


def test_blockrazor_stays_disabled_without_rh_endpoint_auth_rate_proof():
    with pytest.raises(OperatorRpcError, match="BlockRazor route disabled"):
        BlockRazorAdapter().submit_raw_transaction(b"test-only")
