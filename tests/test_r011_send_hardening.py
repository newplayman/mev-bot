"""Offline regression fixtures for the independent R011C send review."""
import threading
import json

import pytest
from eth_account import Account

from scripts.liq_wsnet.r011_send_prepare import GateError, GlobalRateLimit, JsonRpcTransport
from tests.test_r011_send_prepare import FakeSigner, MockTransport, live_config


def test_eth_account_bytes_are_encoded_as_json_rpc_data_with_prefix():
    account = Account.create()
    raw = account.sign_transaction({
        "chainId": 4663, "nonce": 0, "to": account.address, "value": 0,
        "data": "0x", "gas": 21000, "maxFeePerGas": 1_000_000_000,
        "maxPriorityFeePerGas": 1_000_000_000, "type": 2,
    }).raw_transaction
    assert isinstance(raw, bytes) and not raw.hex().startswith("0x")
    wire_parameter = "0x" + raw.hex()
    assert wire_parameter.startswith("0x")
    assert len(wire_parameter) % 2 == 0
    assert all(c in "0123456789abcdefABCDEF" for c in wire_parameter[2:])


def test_preflight_route_chain_mismatch_stops_before_key_read_or_signing(monkeypatch, tmp_path):
    from pathlib import Path
    signer = FakeSigner()
    config = live_config(signer)
    config["routes"]["blockrazor_us"]["expected_chain_id"] = 1

    class BadRouteTransport(MockTransport):
        def call(self, route, method, params):
            if method == "eth_chainId" and route.get("expected_chain_id"):
                return hex(route["expected_chain_id"])
            return super().call(route, method, params)

    from scripts.liq_wsnet.r011_send_prepare import validate_live_config, run_live_benchmark
    validated = validate_live_config(config, acknowledged=True)
    monkeypatch.setattr(Path, "read_bytes", lambda *args, **kwargs: (_ for _ in ()).throw(
        AssertionError("key read happened before preflight completed")))
    with pytest.raises(GateError, match="chainId mismatch"):
        run_live_benchmark(validated, transport=BadRouteTransport(signer),
                           journal_path=tmp_path / "audit.jsonl", task_run_id="preflight")
    assert signer.signed == []


def test_user_eth_usd_upper_bound_is_required_and_used_for_budget():
    from scripts.liq_wsnet.r011_send_prepare import validate_live_config
    signer = FakeSigner()
    config = live_config(signer)
    config["eth_usd_upper_bound"] = "1000000000"
    with pytest.raises(GateError, match="USD budget"):
        validate_live_config(config, acknowledged=True)


@pytest.mark.parametrize("ack_mode", ["empty", "mismatch", "error"])
def test_bad_send_ack_is_unknown_and_never_starts_another_pair(ack_mode, tmp_path):
    from scripts.liq_wsnet.r011_send_prepare import validate_live_config, run_live_benchmark
    signer = FakeSigner()
    config = validate_live_config(live_config(signer), acknowledged=True)
    transport = MockTransport(signer, ack_mode=ack_mode)
    with pytest.raises(GateError, match="UNKNOWN"):
        run_live_benchmark(config, transport=transport, signer=signer, sleep=lambda _: None,
                           journal_path=tmp_path / f"audit-{ack_mode}.jsonl", task_run_id="ack-fixture")
    assert len(signer.signed) == 2
    assert len(transport.sent) == 2
    assert any(method == "eth_getTransactionReceipt" for method, _ in transport.events)
    assert all(tx["nonce"] == 5 for tx, _ in signer.signed)


def test_b3_limiter_wait_invalidates_pair_before_either_broadcast(tmp_path):
    from scripts.liq_wsnet.r011_send_prepare import run_live_benchmark, validate_live_config
    signer = FakeSigner()
    config = validate_live_config(live_config(signer), acknowledged=True)
    class SlowLimiterTransport(MockTransport):
        def prepare_send(self, route): return 0.006
    transport = SlowLimiterTransport(signer)
    path = tmp_path / "limiter-invalid.jsonl"
    with pytest.raises(GateError, match="UNKNOWN"):
        run_live_benchmark(config, transport=transport, signer=signer, sleep=lambda _: None,
                           journal_path=path, task_run_id="limiter-invalid")
    assert transport.sent == []
    assert any(row["status"] == "INVALID" for row in map(json.loads, path.read_text().splitlines()))


def test_b1_estimated_gas_margin_and_l1_component_accounting(tmp_path):
    from scripts.liq_wsnet.r011_send_prepare import run_live_benchmark, validate_live_config
    signer = FakeSigner()
    raw = live_config(signer)
    raw["gas_margin"] = 1000
    raw["gas_hard_limit"] = 22001
    config = validate_live_config(raw, acknowledged=True)
    class L1GasTransport(MockTransport):
        def call(self, route, method, params):
            result = super().call(route, method, params)
            if method == "eth_getTransactionReceipt" and result:
                result["gasUsed"] = "0x55f0"  # 22000 = 21000 intrinsic + 1000 L1
                result["gasUsedForL1"] = "0x3e8"
            return result
    path = tmp_path / "l1-gas.jsonl"
    run_live_benchmark(config, transport=L1GasTransport(signer), signer=signer, sleep=lambda _: None,
                       journal_path=path, task_run_id="l1-gas")
    assert {tx[0]["gas"] for tx in signer.signed} == {22000, 22001}
    assert any(row["status"] == "RECEIPT" and row["gas_used"] == 22000 and row["gas_used_for_l1"] == 1000
               for row in map(json.loads, path.read_text().splitlines()))


def test_b2_only_explicit_nonce_dedup_errors_are_loss_ack():
    from scripts.liq_wsnet.r011_send_prepare import classify_send_error
    for text in ("nonce too low", "already known", "known transaction", "transaction already imported"):
        assert classify_send_error(text) == "LOSS_ACK"
    for text in ("nonce too high", "timeout", "HTTP 429", "malformed response"):
        assert classify_send_error(text) == "UNKNOWN"


def test_m2_key_text_validation_is_strict_and_non_echoing():
    from scripts.liq_wsnet.r011_send_prepare import validate_key_text
    sample = "a" * 64
    assert validate_key_text(" 0x" + sample + "\n") == "0x" + sample
    for bad in ("x" * 63, "x" * 65, b"x" * 32, "not-a-key"):
        with pytest.raises(GateError, match="key file could not be loaded") as caught:
            validate_key_text(bad)
        assert "x" * 8 not in str(caught.value)


def test_midrun_unknown_keeps_prior_winner_and_current_nonce_hashes(tmp_path):
    from scripts.liq_wsnet.r011_send_prepare import run_live_benchmark, validate_live_config

    signer = FakeSigner()
    config = validate_live_config(live_config(signer), acknowledged=True)
    config["timeout_seconds"] = 0.001

    class MidRunUnknownTransport(MockTransport):
        def call(self, route, method, params):
            if method == "eth_getTransactionReceipt":
                tx_hash = params[0]
                matching_nonce = next((item[0] for item in self.sent if item[5] == tx_hash), None)
                if matching_nonce == 6:
                    return None
            return super().call(route, method, params)

    transport = MidRunUnknownTransport(signer)
    journal_path = tmp_path / "partial-run.jsonl"
    with pytest.raises(GateError, match="journal_ref=|UNKNOWN") as caught:
        run_live_benchmark(config, transport=transport, signer=signer, sleep=lambda _: None,
                           journal_path=journal_path, task_run_id="partial-two-pair")
    content = journal_path.read_text()
    records = [json.loads(line) for line in content.splitlines()]
    assert caught.value.journal_ref.startswith("sha256:")
    assert len(transport.sent) == 4
    assert any(row["status"] == "CANONICAL_WINNER" and row["nonce"] == 5 for row in records)
    pending = [row for row in records if row["status"] == "PENDING" and row["nonce"] == 6]
    assert len(pending) == 2 and all(row["result"].startswith("0x") for row in pending)
    assert not any(row["nonce"] == 7 for row in records)
    assert all({"task_run_id", "nonce", "route", "status", "spend_usd", "result", "errorclass"} <= set(row)
               for row in records)
    assert all(secret not in content for _, secret in [("raw", raw.hex()) for _, raw in signer.signed])
    assert all(word not in content.lower() for word in ("authorization", "api_key", "private_key", "rawsig"))


def test_journal_flush_failure_prevents_any_broadcast(tmp_path, monkeypatch):
    from scripts.liq_wsnet import r011_send_prepare as runner

    signer = FakeSigner()
    config = runner.validate_live_config(live_config(signer), acknowledged=True)
    transport = MockTransport(signer)
    original = runner.SafetyJournal.append

    def fail_pending(self, **fields):
        if fields.get("status") == "PENDING":
            raise GateError("journal flush failed; fail closed before send", self.ref)
        return original(self, **fields)

    monkeypatch.setattr(runner.SafetyJournal, "append", fail_pending)
    path = tmp_path / "flush-failure.jsonl"
    with pytest.raises(GateError, match="flush failed"):
        runner.run_live_benchmark(config, transport=transport, signer=signer,
                                  journal_path=path, task_run_id="flush-failure")
    assert transport.sent == []
    assert len(signer.signed) == 2
    assert '"status":"RUN_START"' in path.read_text()


def test_pending_pair_is_fsynced_before_route_calls_and_settled_journal_can_continue(tmp_path):
    from scripts.liq_wsnet import r011_send_prepare as runner

    signer = FakeSigner()
    config = runner.validate_live_config(live_config(signer), acknowledged=True)
    path = tmp_path / "exclusive.jsonl"

    class ObservePendingTransport(MockTransport):
        def call(self, route, method, params):
            if method == "eth_sendRawTransaction":
                records = [json.loads(line) for line in path.read_text().splitlines()]
                nonce = 5 + len(self.sent) // 2
                pending = [row for row in records
                           if row["status"] == "PENDING" and row["nonce"] == nonce]
                assert len(pending) == 2
            return super().call(route, method, params)

    transport = ObservePendingTransport(signer)
    runner.run_live_benchmark(config, transport=transport, signer=signer, sleep=lambda _: None,
                              journal_path=path, task_run_id="exclusive-run")
    retry_transport = MockTransport(signer)
    retry_transport.latest_nonce = 8
    config["starting_nonce"] = 8
    runner.run_live_benchmark(config, transport=retry_transport, signer=signer,
                              journal_path=path, task_run_id="explicit-retry")
    assert len(retry_transport.sent) == 6


def test_live_cli_prints_only_safe_journal_reference(monkeypatch, tmp_path, capsys):
    import hashlib
    import os
    import sys
    from scripts.liq_wsnet import r011_send_prepare as runner

    config_path = tmp_path / "private-token-config.json"
    journal_path = tmp_path / "private-token-journal.jsonl"
    monkeypatch.setattr(sys, "argv", ["runner", "--live", "--ack-live-risk",
                                      "--config-file", str(config_path),
                                      "--journal-file", str(journal_path),
                                      "--task-run-id", "cli-fixture"])
    monkeypatch.setattr(runner, "load_live_config", lambda _: {})
    monkeypatch.setattr(runner, "validate_live_config", lambda config, acknowledged: config)
    monkeypatch.setattr(runner, "run_live_benchmark", lambda *args, **kwargs: [])
    assert runner.main() == 0
    output = capsys.readouterr().out
    expected_ref = "sha256:" + hashlib.sha256(os.fsencode(os.path.abspath(journal_path))).hexdigest()
    assert expected_ref in output
    assert str(journal_path) not in output and "private-token" not in output


def test_missing_receipt_block_hash_is_controlled_unknown_with_journal(tmp_path):
    from scripts.liq_wsnet.r011_send_prepare import run_live_benchmark, validate_live_config

    signer = FakeSigner()
    config = validate_live_config(live_config(signer), acknowledged=True)

    class MissingBlockHashTransport(MockTransport):
        def call(self, route, method, params):
            result = super().call(route, method, params)
            if method == "eth_getTransactionReceipt" and result:
                result.pop("blockHash", None)
            return result

    path = tmp_path / "receipt-schema.jsonl"
    with pytest.raises(GateError, match="UNKNOWN") as caught:
        run_live_benchmark(config, transport=MissingBlockHashTransport(signer), signer=signer,
                           sleep=lambda _: None, journal_path=path, task_run_id="receipt-schema")
    assert not isinstance(caught.value.__cause__, KeyError)
    records = [json.loads(line) for line in path.read_text().splitlines()]
    assert any(row["errorclass"] == "receipt_schema" and row["status"] == "UNKNOWN"
               for row in records)


def test_endpoint_host_port_aliases_share_rate_limiter_and_concurrent_cap():
    now = [0.0]
    clock_lock = threading.Lock()

    def clock():
        with clock_lock:
            return now[0]

    def sleep(delta):
        with clock_lock:
            now[0] += delta

    transport = JsonRpcTransport(clock=clock)
    aliases = ["https://RPC.Example.invalid/rpc", "https://rpc.example.invalid:443/send"]
    limiter_a = transport._limiter_for(aliases[0])
    limiter_b = transport._limiter_for(aliases[1])
    assert limiter_a is limiter_b
    limiter_a.clock = clock
    limiter_a.sleeper = sleep
    threads = [threading.Thread(target=limiter_a.wait) for _ in range(4)]
    for thread in threads: thread.start()
    for thread in threads: thread.join(timeout=2)
    assert all(not thread.is_alive() for thread in threads)
    assert now[0] >= 1.0


def test_b4_parent_gap_fixture_remains_unresolved_on_reopen(tmp_path):
    from pathlib import Path
    from scripts.liq_wsnet.r011_send_prepare import SafetyJournal
    source = Path("/Volumes/My Passport/Local-Migrations/codex-t2/tmp/r012-parent-ledger-7kyqttf6/gap.jsonl")
    target = tmp_path / "gap-copy.jsonl"
    target.write_bytes(source.read_bytes())
    with pytest.raises(GateError, match="unresolved nonce"):
        SafetyJournal(target, "new-run")


def test_b4_route_samples_count_every_participating_route_across_runs(tmp_path):
    from scripts.liq_wsnet.r011_send_prepare import SafetyJournal
    path = tmp_path / "route-participation.jsonl"
    journal = SafetyJournal(path, "prior-run")
    for route in ("eira_az3", "blockrazor_us"):
        journal.append(nonce=41, route=route, status="PENDING", spend_usd="0.01")
    journal.append(nonce=41, route="blockrazor_us", status="CANONICAL_WINNER")
    journal.append(nonce=41, route="*", status="SETTLED", spend_usd="0.02")
    journal.close()
    reopened = SafetyJournal(path, "next-run")
    assert reopened.route_samples["eira_az3"] == 1
    assert reopened.route_samples["blockrazor_us"] == 1
    reopened.close()


def test_b5_chain_identity_does_not_claim_send_capability():
    from scripts.liq_wsnet.r011_send_prepare import run_preflight
    class ReadOnlyTransport:
        def call(self, route, method, params):
            if method == "eth_chainId": return "0x1237"
            if method == "eth_getCode": return "0x"
            if method == "eth_getTransactionCount": return "0x2"
            if method == "eth_getBlockByNumber": return {"baseFeePerGas": "0x10"}
            if method == "eth_estimateGas": return "0x5208"
            raise AssertionError("unexpected preflight method")
    cfg = {"canonical_rpc": {"endpoint": "https://canonical.invalid"},
           "eoa": "0x" + "ab" * 20,
           "routes": {name: {"endpoint": f"https://{name}.invalid"} for name in ("eira", "br")}}
    result = run_preflight(cfg, ReadOnlyTransport())
    assert all(row["identity"] == "PASS" and row["send_support"] == "UNKNOWN"
               for row in result["routes"].values())


def test_m1_persistent_https_reuse_metadata_is_call_thread_local(monkeypatch):
    import io
    from scripts.liq_wsnet import r011_send_prepare as runner
    class NoopLimiter:
        def wait(self): return 0.0
    made = []
    class FakeResponse:
        status = 200
        will_close = False
        def __init__(self): self.stream = io.BytesIO(b'{"result":"ok"}')
        def read(self, size=-1): return self.stream.read(size)
    class FakeSocket:
        def fileno(self): return 17
    class FakeConnection:
        def __init__(self, *args, **kwargs): self.sock = FakeSocket(); made.append(self)
        def request(self, *args, **kwargs): pass
        def getresponse(self): return FakeResponse()
        def close(self): pass
    monkeypatch.setattr(runner.http.client, "HTTPSConnection", FakeConnection)
    transport = runner.JsonRpcTransport(rate_limit=NoopLimiter())
    route = {"name": "route-a", "endpoint": "https://route-a.invalid"}
    results = []
    for _ in range(2):
        def worker():
            transport.prepare_send(route)
            transport.call(route, "eth_chainId", [])
            results.append(transport.metadata_on_current_thread())
        if results:
            key = transport._endpoint_key(route["endpoint"])
            transport.connection_state[key]["warmed_at"] = transport.clock() - 2.0
        thread = threading.Thread(target=worker)
        thread.start(); thread.join(timeout=2)
        assert not thread.is_alive()
    assert len(made) == 1
    assert [row["connection_reused"] for row in results] == [False, True]
    assert all(row["route"] == "route-a" for row in results)


def test_slow_drip_read_obeys_absolute_deadline_with_in_memory_socket_and_clock():
    now = [0.0]
    timeouts = []

    class FakeSocket:
        def settimeout(self, timeout): timeouts.append(timeout)

    class FakeResponse:
        def __init__(self):
            self.fp = type("FP", (), {"raw": type("Raw", (), {"_sock": FakeSocket()})()})()
            self.reads = 0

        def read(self, size):
            self.reads += 1
            if self.reads == 1:
                now[0] += 0.6
                return b"{"  # first slow chunk arrives within the one second budget
            now[0] += timeouts[-1]
            raise TimeoutError("simulated slow-drip socket deadline")

    transport = JsonRpcTransport(clock=lambda: now[0])
    with pytest.raises(TimeoutError, match="slow-drip"):
        transport._read_bounded(FakeResponse(), deadline=1.0)
    assert timeouts == [1.0, pytest.approx(0.4)]
    assert now[0] == pytest.approx(1.0)
