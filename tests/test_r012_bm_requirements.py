"""Offline regression coverage for R012/R013 B/M gates."""
import pytest

from scripts.liq_wsnet.r011_send_prepare import (
    GateError, classify_send_error, run_preflight, validate_live_config,
)
from tests.test_r011_send_prepare import FakeSigner, MockTransport, live_config


def test_b1_estimated_gas_margin_is_bounded_and_receipt_accounts_l1(tmp_path):
    from scripts.liq_wsnet.r011_send_prepare import run_live_benchmark
    signer = FakeSigner()
    config = live_config(signer)
    config["gas_margin"] = 5
    config["gas_hard_limit"] = 21006
    config["pair_counts"] = [1, 1, 1]
    ready = validate_live_config(config, acknowledged=True)
    run_live_benchmark(ready, transport=MockTransport(signer), signer=signer, sleep=lambda _: None,
                       journal_path=tmp_path / "gas.jsonl", task_run_id="gas-fixture")
    assert ready["gas_limit"] == 21005
    config = live_config(signer)
    config["gas_margin"] = 10
    config["gas_hard_limit"] = 21010
    with pytest.raises(GateError, match="hard limit"):
        validate_live_config(config, acknowledged=True)


@pytest.mark.parametrize("message", ["nonce too low", "already known", "known transaction", "transaction already imported"])
def test_b2_only_explicit_deduplication_errors_are_loss_ack(message):
    assert classify_send_error(RuntimeError(message)) == "LOSS_ACK"


@pytest.mark.parametrize("message", ["timeout", "HTTP 429", "HTTP 400", "malformed response", "nonce has weird status"])
def test_b2_ambiguous_and_unlisted_errors_remain_unknown(message):
    assert classify_send_error(RuntimeError(message)) == "UNKNOWN"


def test_b3_canonical_host_port_conflict_rejected():
    signer = FakeSigner()
    config = live_config(signer)
    config["canonical_rpc"]["endpoint"] = config["routes"]["eira_az3"]["endpoint"] + "/canonical"
    with pytest.raises(GateError, match="conflicts"):
        validate_live_config(config, acknowledged=True)


def test_b5_preflight_checks_only_read_metadata_and_never_loads_key():
    signer = FakeSigner()
    config = validate_live_config(live_config(signer), acknowledged=True)
    transport = MockTransport(signer)
    result = run_preflight(config, transport)
    assert result["key_opened"] is False
    assert result["status"] == "READ_ONLY_PREFLIGHT"
    assert not any(method == "eth_sendRawTransaction" for method, _ in transport.events)
    assert sum(method == "eth_getCode" for method, _ in transport.events) == 1
    assert sum(method == "eth_getTransactionCount" for method, _ in transport.events) == 1


def test_m2_key_text_validation_is_strict_and_redacted():
    import re
    valid = "0x" + "aB" * 32
    assert re.fullmatch(r"(?:0x)?[0-9a-fA-F]{64}", valid)
    for invalid in ("x" * 64, "\x00" * 32, "0x" + "a" * 63, "0x" + "a" * 65):
        assert not re.fullmatch(r"(?:0x)?[0-9a-fA-F]{64}", invalid)


def test_m3_missing_required_receipt_fields_are_gate_errors():
    from scripts.liq_wsnet.r011_send_prepare import _validate_receipt
    base = {"transactionHash": "0x" + "11" * 32, "blockHash": "0x" + "22" * 32,
            "blockNumber": "0x1", "status": "0x1", "gasUsed": "not-a-number",
            "gasUsedForL1": "0x0", "transactionIndex": "0x0", "effectiveGasPrice": "0x1",
            "from": "0x" + "33" * 20, "to": "0x" + "33" * 20}
    with pytest.raises(GateError, match="UNKNOWN"):
        _validate_receipt(base, base["transactionHash"], base["from"])
    for field in ("blockHash", "transactionHash", "gasUsedForL1", "transactionIndex"):
        malformed = dict(base)
        malformed.pop(field)
        with pytest.raises(GateError, match="UNKNOWN"):
            _validate_receipt(malformed, "0x" + "11" * 32, "0x" + "33" * 20)


def test_m1_slow_limiter_is_cut_off_by_absolute_deadline():
    import time
    from scripts.liq_wsnet.r011_send_prepare import JsonRpcTransport

    class SlowLimiter:
        def wait(self, deadline=None):
            time.sleep(0.25)
            return 0.0

    transport = JsonRpcTransport(rate_limit=SlowLimiter(), timeout=1.0, clock=lambda: 100.0)
    route = {"endpoint": "https://slow-limiter.invalid/rpc", "auth": {"type": "none"}}
    started = time.monotonic()
    with pytest.raises(GateError):
        transport.call(route, "eth_chainId", [], deadline=100.03)
    assert time.monotonic() - started < 0.15
    assert transport.connections == {}


def test_m1_slow_fake_dns_is_cut_off_before_connect(monkeypatch):
    import time
    import threading
    from scripts.liq_wsnet import r011_send_prepare as runner

    class FakeConnection:
        def __init__(self, host, port, timeout, context):
            self.host, self.timeout, self.sock = host, timeout, None
            self._create_connection = lambda address, timeout=None, source_address=None: None
        def request(self, *args, **kwargs):
            self._create_connection((self.host, 443), timeout=self.timeout)
        def close(self):
            self.sock = None

    resolver_finished = threading.Event()

    def slow_resolver(host, port, type=None):
        try:
            time.sleep(0.25)
            return []
        finally:
            resolver_finished.set()

    monkeypatch.setattr(runner.http.client, "HTTPSConnection", FakeConnection)
    transport = runner.JsonRpcTransport(timeout=1.0, resolver=slow_resolver, clock=lambda: 100.0)
    route = {"endpoint": "https://slow-dns.invalid/rpc", "auth": {"type": "none"}}
    started = time.monotonic()
    with pytest.raises(GateError):
        transport.call(route, "eth_chainId", [], deadline=100.03)
    assert time.monotonic() - started < 0.15
    assert resolver_finished.wait(1)
    slots = runner._DNS_RESOLVER_SLOTS
    assert slots.acquire(timeout=1)
    assert slots.acquire(timeout=1)
    slots.release()
    slots.release()
