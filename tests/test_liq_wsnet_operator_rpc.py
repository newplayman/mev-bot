import json
import re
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
    official_profile = overrides.pop("official_profile", False)
    rows = [{"name": "official", "provider": "robinhood_public_rpc",
             "enabled": True, "url_env": "LIQ_TEST_RPC_URL", "pinned_url": "https://one.invalid", "max_rps": 5,
             "capabilities": METHODS},
            {"name": "official2", "provider": "robinhood_public_rpc",
             "enabled": True, "url_env": "LIQ_TEST_RPC_URL2", "pinned_url": "https://two.invalid", "max_rps": 2,
             "capabilities": METHODS}]
    measurements = {"schema": "rh-rpc-pool-measurements-v1", "chain_id": 4663,
        "endpoints": [{"name": row["name"], "provider": row["provider"],
            "chain_id": 4663, "endpoint_url": row["pinned_url"], "methods_supported": METHODS, "safe_max_rps": 5}
            for row in rows]}
    if official_profile:
        rows[0].update({"name": "rh_official", "url_env": "LIQ_TEST_RPC_URL",
                        "pinned_url": "https://rpc.mainnet.chain.robinhood.com"})
        measurements["endpoints"][0].update({"name": "rh_official",
            "endpoint_url": "https://rpc.mainnet.chain.robinhood.com"})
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


def test_r_g02_generated_pool_and_raw_probe_normalize_fail_closed(tmp_path, monkeypatch):
    import hashlib
    fixture_root = Path(__file__).parent / "fixtures" / "liq_wsnet"
    pool = tmp_path / "rh_rpc_pool.json"
    probe = tmp_path / "live_probe_raw.json"
    pool.write_bytes((fixture_root / "rh_rpc_pool_r_g02_sanitized.json").read_bytes())
    probe.write_bytes((fixture_root / "rh_rpc_pool_r_g02_probe_sanitized.json").read_bytes())
    pool_sha = "0x" + hashlib.sha256(pool.read_bytes()).hexdigest()
    probe_sha = "0x" + hashlib.sha256(probe.read_bytes()).hexdigest()
    env = {"LIQ_RPC_URL_RH_POCKET": "https://redacted.invalid",
           "LIQ_RPC_LIMITER_STATE_PATH": str(tmp_path / "limiter-state")}
    endpoints, state = load_verified_pool(pool, trusted_pool_sha256=pool_sha,
        trusted_measurement_sha256=probe_sha, measurement_evidence_path=probe,
        trusted_limiter_state_path=Path(env["LIQ_RPC_LIMITER_STATE_PATH"]),
        expected_chain_id=4663, environ=env)
    assert state == Path(env["LIQ_RPC_LIMITER_STATE_PATH"])
    assert [endpoint.name for endpoint in endpoints] == ["rh_pocket"]
    endpoint = endpoints[0]
    assert endpoint.url == env["LIQ_RPC_URL_RH_POCKET"]
    wrong_url_env = {**env, "LIQ_RPC_URL_RH_POCKET": "https://wrong.invalid"}
    with pytest.raises(OperatorRpcError, match="runtime RPC URL differs"):
        load_verified_pool(pool, trusted_pool_sha256=pool_sha,
            trusted_measurement_sha256=probe_sha, measurement_evidence_path=probe,
            trusted_limiter_state_path=Path(env["LIQ_RPC_LIMITER_STATE_PATH"]),
            expected_chain_id=4663, environ=wrong_url_env)
    assert endpoint.max_rps == 2.0 and endpoint.max_getlogs_span == 5000
    assert endpoint.capabilities == frozenset({"eth_chainId", "eth_blockNumber", "eth_getBlockByNumber", "eth_call", "eth_getCode", "eth_getLogs"})
    assert "eth_sendRawTransaction" not in endpoint.capabilities
    assert "eth_getBalance" not in endpoint.capabilities and "eth_getTransactionCount" not in endpoint.capabilities

    monkeypatch.setenv("LIQ_RPC_URL_RH_POCKET", env["LIQ_RPC_URL_RH_POCKET"])
    monkeypatch.setenv("LIQ_RPC_LIMITER_STATE_PATH", env["LIQ_RPC_LIMITER_STATE_PATH"])
    adapter = PublicRpcAdapter(pool, trusted_pool_sha256=pool_sha,
        trusted_measurement_sha256=probe_sha, measurement_evidence_path=probe,
        trusted_limiter_state_path=Path(env["LIQ_RPC_LIMITER_STATE_PATH"]),
        expected_chain_id=4663, opener=lambda *_a, **_k: pytest.fail("out-of-range logs must not reach transport"),
        gate_factory=lambda *_a: NoWait())
    with pytest.raises(OperatorRpcError, match="range exceeds endpoint-specific"):
        adapter.read("eth_getLogs", [{"fromBlock":"0x1","toBlock":"0x1389"}])

    conflicting_env = {**env, "LIQ_RPC_LIMITER_STATE_PATH": str(tmp_path / "other-ledger")}
    with pytest.raises(OperatorRpcError, match="conflicts with trusted shared limiter"):
        load_verified_pool(pool, trusted_pool_sha256=pool_sha,
            trusted_measurement_sha256=probe_sha, measurement_evidence_path=probe,
            trusted_limiter_state_path=Path(env["LIQ_RPC_LIMITER_STATE_PATH"]),
            expected_chain_id=4663, environ=conflicting_env)

    tampered = json.loads(pool.read_text())
    tampered["endpoints"][0]["capabilities"]["eth_getLogs"] = False
    pool.write_text(json.dumps(tampered, sort_keys=True))
    with pytest.raises(OperatorRpcError, match="pool file does not match externally pinned"):
        load_verified_pool(pool, trusted_pool_sha256=pool_sha,
            trusted_measurement_sha256=probe_sha, measurement_evidence_path=probe,
            trusted_limiter_state_path=Path(env["LIQ_RPC_LIMITER_STATE_PATH"]),
            expected_chain_id=4663, environ=env)


def test_pool_requires_verified_chain_and_endpoint_limit(tmp_path):
    path, pool_hash, evidence_hash = _pool(tmp_path, verification_status="UNKNOWN")
    with pytest.raises(OperatorRpcError, match="externally approved"):
        load_verified_pool(path, trusted_pool_sha256=pool_hash,
            trusted_measurement_sha256=evidence_hash, expected_chain_id=4663,
            environ={"LIQ_TEST_RPC_URL": "https://one.invalid"})
    path, pool_hash, evidence_hash = _pool(tmp_path)
    with pytest.raises(OperatorRpcError, match="max_rps"):
        config = json.loads(path.read_text())
        config["endpoints"][0]["max_rps"] = 5.01
        path.write_text(json.dumps(config))
        pool_raw = json.dumps(config, sort_keys=True).encode()
        path.write_bytes(pool_raw)
        load_verified_pool(path, trusted_pool_sha256="0x" + __import__("hashlib").sha256(pool_raw).hexdigest(),
            trusted_measurement_sha256=evidence_hash, expected_chain_id=4663,
            environ={"LIQ_TEST_RPC_URL": "https://one.invalid"})


def test_read_rotates_after_429_without_logging_url(tmp_path, monkeypatch):
    monkeypatch.setenv("LIQ_TEST_RPC_URL", "https://one.invalid")
    monkeypatch.setenv("LIQ_TEST_RPC_URL2", "https://two.invalid")
    path, pool_hash, evidence_hash = _pool(tmp_path)
    attempts = []
    def opener(request, timeout):
        assert request.get_header("User-agent") == "RH-Liq-Shadow/1.0"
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


def test_blockrazor_stays_disabled_by_default():
    adapter = BlockRazorAdapter()
    with pytest.raises(OperatorRpcError, match="BlockRazor route disabled"):
        adapter.submit_raw_transaction(b"synthetic", authorization=None)


def _blockrazor_test_authorization(tmp_path, route="blockrazor", rpc_alias="rh_official"):
    import hashlib
    from bot.liq_wsnet.operator import LiveAuthorization
    evidence_paths = []
    for name in ("level1", "c1", "c2"):
        path = tmp_path / (name + ".json")
        path.write_text("{}")
        evidence_paths.append((path, hashlib.sha256(path.read_bytes()).hexdigest()))
    record = tmp_path / "level1-record.json"
    record.write_text("{}")
    record_hash = hashlib.sha256(record.read_bytes()).hexdigest()
    doc = {"route":route, "level1_approval":{"evidence_path":str(evidence_paths[0][0]), "evidence_sha256":evidence_paths[0][1]},
           "C1":{"evidence_path":str(evidence_paths[1][0]), "evidence_sha256":evidence_paths[1][1]},
           "C2":{"evidence_path":str(evidence_paths[2][0]), "evidence_sha256":evidence_paths[2][1]},
           "clock_source":{"rpc_endpoint_alias":rpc_alias}}
    canonical = json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()
    auth = LiveAuthorization(doc, hashlib.sha256(canonical).hexdigest())
    object.__setattr__(auth, "_authorized", True)
    object.__setattr__(auth, "_trusted_approval_path", record)
    object.__setattr__(auth, "_trusted_approval_sha256", record_hash)
    return auth


def test_blockrazor_enabled_route_fails_closed_without_runtime_token_reference(tmp_path, monkeypatch):
    monkeypatch.delenv("LIQ_TEST_BR_TOKEN",raising=False)
    with pytest.raises(OperatorRpcError,match="token environment reference is not configured"):
        BlockRazorAdapter(enabled=True,token_env="LIQ_TEST_BR_TOKEN",state_path=tmp_path/"br-state")


def test_blockrazor_official_request_is_one_param_redacted_and_rate_gated(tmp_path, monkeypatch):
    from bot.liq_wsnet.operator import _OPERATOR_DISPATCH_PERMIT
    monkeypatch.setenv("LIQ_TEST_BR_TOKEN", "synthetic-token-do-not-log")
    auth = _blockrazor_test_authorization(tmp_path)
    observed = []
    def opener(request, timeout):
        observed.append((request.full_url, request.get_header("Authorization"),
                         json.loads(request.data), timeout))
        return Response({"jsonrpc":"2.0", "id":1, "result":"0x" + "ab" * 32})
    waits = []
    class Gate:
        def wait(self): waits.append("wait")
    adapter = BlockRazorAdapter(enabled=True, token_env="LIQ_TEST_BR_TOKEN",
        state_path=tmp_path / "br-state", opener=opener, gate_factory=lambda _path, rps: (
            waits.append(rps) or Gate()))
    tx_hash = adapter.submit_raw_transaction(b"\x01\x02", authorization=auth,
                                               dispatch_permit=_OPERATOR_DISPATCH_PERMIT)
    assert tx_hash == "0x" + "ab" * 32
    url, authorization, body, timeout = observed[0]
    assert url == "https://us.robinhood.blockrazor.io"
    assert authorization == "Bearer synthetic-token-do-not-log"
    assert body["method"] == "eth_sendRawTransaction" and body["params"] == ["0x0102"]
    assert timeout == 10.0 and waits == [0.2, "wait"]
    assert "synthetic-token-do-not-log" not in repr(adapter.backoff.snapshot(adapter._RATE_KEY))


def test_official_endpoint_gate_delay_is_checked_before_transport_opener(tmp_path, monkeypatch):
    from bot.liq_wsnet.operator import SendWindowCancelled, _OPERATOR_DISPATCH_PERMIT
    monkeypatch.setenv("LIQ_TEST_RPC_URL", "https://rpc.mainnet.chain.robinhood.com")
    monkeypatch.setenv("LIQ_TEST_RPC_URL2", "https://two.invalid")
    path, pool_hash, evidence_hash = _pool(tmp_path, official_profile=True)
    auth = _blockrazor_test_authorization(tmp_path, route="official_rpc")
    opener_calls = []
    def opener(request, timeout):
        opener_calls.append(request.full_url)
        return Response({"jsonrpc":"2.0", "id":1, "result":"0x"+"ab"*32})
    class SlowGate:
        def wait(self): pass
    adapter = _adapter(path, pool_hash, evidence_hash, opener=opener,
        gate_factory=lambda _endpoint, _base: SlowGate())
    def expired(): raise SendWindowCancelled("known pre-opener expiry")
    with pytest.raises(SendWindowCancelled, match="known pre-opener"):
        adapter.submit_raw_transaction(b"synthetic", authorization=auth,
            dispatch_permit=_OPERATOR_DISPATCH_PERMIT, dispatch_guard=expired)
    assert opener_calls == []


def test_blockrazor_health_check_uses_documented_post_and_empty_body(tmp_path, monkeypatch):
    monkeypatch.setenv("LIQ_TEST_BR_TOKEN", "synthetic-health-token")
    observed = []
    def opener(request, timeout):
        observed.append((request.full_url, request.get_method(), request.data,
                         request.get_header("Authorization"), timeout))
        return Response({})
    adapter = BlockRazorAdapter(enabled=True, token_env="LIQ_TEST_BR_TOKEN",
        state_path=tmp_path / "br-health-state", opener=opener)
    assert adapter.health_check()
    assert observed == [("https://us.robinhood.blockrazor.io/health", "POST", b"",
                         "Bearer synthetic-health-token", 10.0)]


def test_blockrazor_429_persists_cooldown_without_retry_or_region_rotation(tmp_path, monkeypatch):
    from bot.liq_wsnet.operator import _OPERATOR_DISPATCH_PERMIT
    monkeypatch.setenv("LIQ_TEST_BR_TOKEN", "synthetic-token")
    auth = _blockrazor_test_authorization(tmp_path)
    attempts = []
    def opener(request, timeout):
        attempts.append(request.full_url)
        raise HTTPError(request.full_url, 429, "busy", {}, None)
    class Gate:
        def wait(self): pass
    adapter = BlockRazorAdapter(enabled=True, token_env="LIQ_TEST_BR_TOKEN",
        state_path=tmp_path / "br-state", opener=opener,
        gate_factory=lambda _path, _rps: Gate())
    kwargs = {"authorization":auth, "dispatch_permit":_OPERATOR_DISPATCH_PERMIT}
    with pytest.raises(OperatorRpcError, match="HTTP 429.*not retried"):
        adapter.submit_raw_transaction(b"\xaa", **kwargs)
    with pytest.raises(OperatorRpcError, match="cooldown active"):
        adapter.submit_raw_transaction(b"\xbb", **kwargs)
    assert len(attempts) == 1 and attempts == ["https://us.robinhood.blockrazor.io"]
    assert adapter.backoff.snapshot(adapter._RATE_KEY)["failures"] == 1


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


def test_pinned_official_read_uses_one_endpoint_and_shared_ledgers(tmp_path, monkeypatch):
    monkeypatch.setenv("LIQ_TEST_RPC_URL", "https://one.invalid")
    monkeypatch.setenv("LIQ_TEST_RPC_URL2", "https://two.invalid")
    path, pool_hash, evidence_hash = _pool(tmp_path)
    requests = []
    def opener(request, timeout):
        requests.append(request.full_url)
        return Response({"jsonrpc":"2.0", "id":1, "result":"0x4663"})
    adapter = _adapter(path, pool_hash, evidence_hash, opener=opener,
        gate_factory=lambda _ep, _base: NoWait())
    assert adapter.read_pinned_endpoint("official2", "eth_chainId", []) == "0x4663"
    assert requests == ["https://two.invalid"]
    assert adapter.usage.snapshot()["normal"] == 1
    assert adapter.backoff.snapshot("official2")["failures"] == 0
    with pytest.raises(OperatorRpcError, match="absent, fallback-only"):
        adapter.read_pinned_endpoint("missing", "eth_chainId", [])
    assert requests == ["https://two.invalid"]


def test_generated_pool_read_probes_cannot_grant_send_and_official_route_is_pinned(tmp_path):
    import hashlib
    # Exercise the checked-in generated-pool and derived-measurement data shape.
    pool_source = Path("tools/onchain_research/rh_rpc_pool.json")
    measure_source = Path("ops/t2/liq/T001/clock-rpc-derived-probe.json")
    pool = tmp_path / "rh_rpc_pool.json"
    measure = tmp_path / "derived_measurement.json"
    pool.write_bytes(pool_source.read_bytes())
    measure.write_bytes(measure_source.read_bytes())
    pool_sha = hashlib.sha256(pool.read_bytes()).hexdigest()
    measure_sha = hashlib.sha256(measure.read_bytes()).hexdigest()
    limiter = tmp_path / "shared-limiter"
    env = {"LIQ_RPC_LIMITER_STATE_PATH": str(limiter)}
    generated = json.loads(pool.read_text())
    for row in generated["endpoints"]:
        if row.get("enabled") is True and row.get("tier") == 0:
            alias = row["alias"]
            env["LIQ_RPC_URL_" + re.sub(r"[^A-Z0-9]", "_", alias.upper())] = row["url"]

    calls = []
    def opener(request, timeout):
        calls.append((request.full_url, json.loads(request.data)))
        return Response({"jsonrpc": "2.0", "id": len(calls), "result": "0x" + "ab" * 32})
    class TestGate:
        def wait(self): pass
    import os
    prior = {key: os.environ.get(key) for key in env}
    try:
        os.environ.update(env)
        adapter = _adapter(pool, "0x" + pool_sha, "0x" + measure_sha,
            measurement_evidence_path=measure, trusted_limiter_state_path=limiter,
            opener=opener, gate_factory=lambda *_args: TestGate())
        assert "eth_sendRawTransaction" not in next(ep for ep in adapter.endpoints if ep.name == "rh_pocket").capabilities
        assert "eth_sendRawTransaction" not in next(ep for ep in adapter.endpoints if ep.name == "rh_official").capabilities
        auth = _blockrazor_test_authorization(tmp_path, route="official_rpc", rpc_alias="rh_official")
        from bot.liq_wsnet.operator import _OPERATOR_DISPATCH_PERMIT
        result = adapter.submit_raw_transaction(b"\x01", authorization=auth,
            dispatch_permit=_OPERATOR_DISPATCH_PERMIT)
        assert result == "0x" + "ab" * 32
        assert calls[0][0] == "https://rpc.mainnet.chain.robinhood.com"
        assert calls[0][1]["method"] == "eth_sendRawTransaction"
        assert len(calls) == 1

        research_auth = _blockrazor_test_authorization(tmp_path, route="official_rpc", rpc_alias="rh_pocket")
        with pytest.raises(OperatorRpcError, match="manifest must pin the rh_official"):
            adapter.submit_raw_transaction(b"\x02", authorization=research_auth,
                dispatch_permit=_OPERATOR_DISPATCH_PERMIT)
        assert len(calls) == 1

        wrong_env = {**env, "LIQ_RPC_URL_RH_OFFICIAL": "https://research.invalid"}
        with pytest.raises(OperatorRpcError, match="runtime RPC URL differs"):
            os.environ.update(wrong_env)
            _adapter(pool, "0x" + pool_sha, "0x" + measure_sha, measurement_evidence_path=measure,
                trusted_limiter_state_path=limiter,
                opener=opener, gate_factory=lambda *_args: TestGate())
        assert len(calls) == 1
    finally:
        for key, value in prior.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
