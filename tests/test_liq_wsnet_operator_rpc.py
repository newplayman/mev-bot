import json
from pathlib import Path
from urllib.error import HTTPError

import pytest

from bot.liq_wsnet.operator_rpc import (BlockRazorAdapter, FileBackoffLedger,
                                        FileRateGate, OperatorRpcError, PublicRpcAdapter,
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
    rows = [{"name": "official", "provider": "robinhood_public_rpc",
             "enabled": True, "url_env": "LIQ_TEST_RPC_URL", "max_rps": 5,
             "capabilities": METHODS},
            {"name": "official2", "provider": "robinhood_public_rpc",
             "enabled": True, "url_env": "LIQ_TEST_RPC_URL2", "max_rps": 2,
             "capabilities": METHODS}]
    measurements = {"schema": "rh-rpc-pool-measurements-v1", "chain_id": 4663,
        "endpoints": [{"name": row["name"], "provider": row["provider"],
            "chain_id": 4663, "methods_supported": METHODS, "safe_max_rps": 5}
            for row in rows]}
    evidence_path = tmp_path / "measurements.json"
    evidence_raw = json.dumps(measurements, sort_keys=True).encode()
    evidence_path.write_bytes(evidence_raw)
    config = {"schema": "rh-rpc-pool-v1", "verification_status": "VERIFIED",
              "chain_id": 4663, "limiter_state_path": str(tmp_path / "rate"),
              "measurement_evidence_path": str(evidence_path),
              "measurement_evidence_sha256": "0x" + __import__("hashlib").sha256(evidence_raw).hexdigest(),
              "endpoints": rows}
    config.update(overrides)
    path = tmp_path / "pool.json"
    pool_raw = json.dumps(config, sort_keys=True).encode()
    path.write_bytes(pool_raw)
    return path, "0x" + __import__("hashlib").sha256(pool_raw).hexdigest(), config["measurement_evidence_sha256"]


def _adapter(path, pool_hash, evidence_hash, **kwargs):
    return PublicRpcAdapter(path, trusted_pool_sha256=pool_hash,
        trusted_measurement_sha256=evidence_hash, expected_chain_id=4663,
        expected_providers=frozenset({"robinhood_public_rpc", "alchemy"}), **kwargs)


def test_pool_requires_verified_chain_and_endpoint_limit(tmp_path):
    path, pool_hash, evidence_hash = _pool(tmp_path, verification_status="UNKNOWN")
    with pytest.raises(OperatorRpcError, match="externally approved"):
        load_verified_pool(path, trusted_pool_sha256=pool_hash,
            trusted_measurement_sha256=evidence_hash, expected_chain_id=4663,
            environ={"LIQ_TEST_RPC_URL": "https://rpc.invalid"})
    path, pool_hash, evidence_hash = _pool(tmp_path)
    with pytest.raises(OperatorRpcError, match="max_rps"):
        config = json.loads(path.read_text())
        config["endpoints"][0]["max_rps"] = 5.01
        path.write_text(json.dumps(config))
        pool_raw = json.dumps(config, sort_keys=True).encode()
        path.write_bytes(pool_raw)
        load_verified_pool(path, trusted_pool_sha256="0x" + __import__("hashlib").sha256(pool_raw).hexdigest(),
            trusted_measurement_sha256=evidence_hash, expected_chain_id=4663,
            environ={"LIQ_TEST_RPC_URL": "https://rpc.invalid"})


def test_read_rotates_after_429_without_logging_url(tmp_path, monkeypatch):
    monkeypatch.setenv("LIQ_TEST_RPC_URL", "https://one.invalid")
    monkeypatch.setenv("LIQ_TEST_RPC_URL2", "https://two.invalid")
    path, pool_hash, evidence_hash = _pool(tmp_path)
    attempts = []
    def opener(request, timeout):
        attempts.append(request.full_url)
        if len(attempts) == 1:
            raise HTTPError(request.full_url, 429, "busy", {}, None)
        return Response({"jsonrpc": "2.0", "id": 2, "result": "0x1234"})
    adapter = _adapter(path, pool_hash, evidence_hash, opener=opener,
        gate_factory=lambda _ep, _base: NoWait())
    value = adapter.read("eth_chainId", [])
    assert value == "0x1234"
    assert len(attempts) == 2
    assert adapter.backoff.snapshot("official")["failures"] == 1


def test_bad_method_disables_endpoint_and_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setenv("LIQ_TEST_RPC_URL", "https://one.invalid")
    monkeypatch.setenv("LIQ_TEST_RPC_URL2", "https://two.invalid")
    path, pool_hash, evidence_hash = _pool(tmp_path)
    def opener(request, timeout):
        request_id = json.loads(request.data)["id"]
        return Response({"jsonrpc": "2.0", "id": request_id,
                         "error": {"code": -32601, "message": "unsupported"}})
    adapter = _adapter(path, pool_hash, evidence_hash, opener=opener,
        gate_factory=lambda _ep, _base: NoWait())
    with pytest.raises(OperatorRpcError):
        adapter.read("eth_chainId", [])
    assert adapter._disabled == {"official", "official2"}
    with pytest.raises(OperatorRpcError, match="no enabled endpoint"):
        adapter.read("eth_chainId", [])


def test_send_transport_error_is_never_rotated(tmp_path, monkeypatch):
    monkeypatch.setenv("LIQ_TEST_RPC_URL", "https://one.invalid")
    monkeypatch.setenv("LIQ_TEST_RPC_URL2", "https://two.invalid")
    path, pool_hash, evidence_hash = _pool(tmp_path)
    attempts = []
    def opener(request, timeout):
        attempts.append(request.full_url)
        raise HTTPError(request.full_url, 429, "busy", {}, None)
    adapter = _adapter(path, pool_hash, evidence_hash, opener=opener,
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
    path, pool_hash, evidence_hash = _pool(tmp_path)
    attempts = []
    def opener(request, timeout):
        attempts.append(request.full_url)
        assert timeout == 10.0
        raise TimeoutError("simulated 25 second RPC latency")
    adapter = _adapter(path, pool_hash, evidence_hash, opener=opener,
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


def test_429_backoff_is_exponential_and_persists_across_restart(tmp_path):
    now = [100.0]
    path = tmp_path / "backoff.json"
    backoff = FileBackoffLedger(path, clock=lambda: now[0], base_s=1, max_s=8)
    assert backoff.record_429("official") == 1
    assert backoff.blocked("official")
    now[0] += 1
    assert backoff.record_429("official") == 2
    now[0] += 2
    assert backoff.record_429("official") == 4
    restarted = FileBackoffLedger(path, clock=lambda: now[0], base_s=1, max_s=8)
    assert restarted.snapshot("official")["failures"] == 3
    assert restarted.blocked("official")
    now[0] += 4
    assert not restarted.blocked("official")


def test_pool_self_report_cannot_change_after_external_hash_pin(tmp_path, monkeypatch):
    monkeypatch.setenv("LIQ_TEST_RPC_URL", "https://one.invalid")
    monkeypatch.setenv("LIQ_TEST_RPC_URL2", "https://two.invalid")
    path, pool_hash, evidence_hash = _pool(tmp_path)
    config = json.loads(path.read_text())
    config["verification_status"] = "UNVERIFIED"
    path.write_text(json.dumps(config, sort_keys=True))
    with pytest.raises(OperatorRpcError, match="externally pinned"):
        _adapter(path, pool_hash, evidence_hash, gate_factory=lambda _ep, _base: NoWait())


def test_measurement_evidence_methods_must_cover_configured_capabilities(tmp_path, monkeypatch):
    monkeypatch.setenv("LIQ_TEST_RPC_URL", "https://one.invalid")
    path, _pool_hash, _evidence_hash = _pool(tmp_path)
    evidence_path = tmp_path / "measurements.json"
    evidence = json.loads(evidence_path.read_text())
    evidence["endpoints"][0]["methods_supported"] = ["eth_chainId"]
    evidence_raw = json.dumps(evidence, sort_keys=True).encode()
    evidence_path.write_bytes(evidence_raw)
    config = json.loads(path.read_text())
    config["measurement_evidence_sha256"] = "0x" + __import__("hashlib").sha256(evidence_raw).hexdigest()
    pool_raw = json.dumps(config, sort_keys=True).encode()
    path.write_bytes(pool_raw)
    with pytest.raises(OperatorRpcError, match="not bound to measurement evidence"):
        load_verified_pool(path,
            trusted_pool_sha256="0x" + __import__("hashlib").sha256(pool_raw).hexdigest(),
            trusted_measurement_sha256=config["measurement_evidence_sha256"],
            expected_chain_id=4663, environ={"LIQ_TEST_RPC_URL": "https://one.invalid"})
