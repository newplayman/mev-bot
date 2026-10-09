"""Offline regression tests for crash accounting and post-send invalid settlement."""
import json
from decimal import Decimal

import pytest

from scripts.liq_wsnet.r011_send_prepare import GateError, SafetyJournal
from tests.test_r011_send_prepare import FakeSigner, MockTransport, live_config


def test_b4_intent_and_signed_only_journal_stays_reserved_until_settled(tmp_path):
    path = tmp_path / "crash-window.jsonl"
    journal = SafetyJournal(path, "crash-run")
    journal.append(nonce=5, route="eira_az3", status="INTENT", spend_usd="0.12")
    journal.append(nonce=5, route="blockrazor_us", status="SIGNED", spend_usd="0.12",
                   result="0x" + "ab" * 32)
    journal.close()

    with pytest.raises(GateError, match="unresolved nonce"):
        SafetyJournal(path, "reopen-attempt")

    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"task_run_id": "crash-run", "nonce": 5, "route": "blockrazor_us",
                                 "status": "PENDING", "spend_usd": "0.12", "result": "0x" + "cd" * 32}) + "\n")
        stream.write(json.dumps({"task_run_id": "crash-run", "nonce": 5, "route": "eira_az3",
                                 "status": "SETTLED", "spend_usd": "0.01", "result": "0x" + "ab" * 32}) + "\n")
    reopened = SafetyJournal(path, "after-settlement")
    assert reopened.prior_spent == Decimal("0.01")
    assert reopened.route_samples["eira_az3"] == 1
    assert reopened.route_samples["blockrazor_us"] == 1
    reopened.close()


def test_post_send_route_exception_still_canonical_settles_and_excludes_sample(tmp_path):
    from scripts.liq_wsnet.r011_send_prepare import run_live_benchmark, validate_live_config

    signer = FakeSigner()
    config = live_config(signer)
    config["pair_counts"] = [1, 1, 1]
    config = validate_live_config(config, acknowledged=True)

    class ReconnectAfterSend(MockTransport):
        def __init__(self, signer):
            super().__init__(signer)
            self.failed_once = False
        def call(self, route, method, params):
            result = super().call(route, method, params)
            if method == "eth_sendRawTransaction":
                with self.lock:
                    should_fail = not self.failed_once
                    self.failed_once = True
                if should_fail:
                    raise GateError("simulated socket generation changed after broadcast")
            return result

    transport = ReconnectAfterSend(signer)
    journal_path = tmp_path / "settle-invalid-round.jsonl"
    with pytest.raises(GateError, match="UNKNOWN"):
        run_live_benchmark(config, transport=transport, signer=signer, sleep=lambda _: None,
                           journal_path=journal_path, task_run_id="invalid-settled")
    records = [json.loads(line) for line in journal_path.read_text().splitlines()]
    pair = [row for row in records if row.get("nonce") == 5]
    winner = next(row for row in pair if row["status"] == "CANONICAL_WINNER")
    settled = next(row for row in pair if row["status"] == "SETTLED")
    assert winner["result"].startswith("0x")
    assert settled["result"] == winner["result"]
    assert settled["round_status"] == "HALTED_SEND_ERROR" and settled["sample_valid"] is False
    assert not any(row.get("nonce") == 6 and row["status"] == "INTENT" for row in records)


def test_m1_same_http_connection_with_replaced_socket_is_not_reuse(monkeypatch):
    import io
    from scripts.liq_wsnet import r011_send_prepare as runner

    class Sock:
        def __init__(self, fd): self.fd = fd
        def fileno(self): return self.fd

    class Response:
        status = 200
        will_close = False
        def __init__(self): self.stream = io.BytesIO(b'{"result":"0x"}')
        def read(self, size=-1): return self.stream.read(size)

    class FakeConnection:
        def __init__(self): self.sock = Sock(7)
        def request(self, *args, **kwargs): self.sock = Sock(8)  # implicit reconnect, same object
        def getresponse(self): return Response()
        def close(self): self.sock = None

    class Limiter:
        def wait(self): return 0.0

    connection = FakeConnection()
    monkeypatch.setattr(runner.http.client, "HTTPSConnection", lambda *args, **kwargs: connection)
    transport = runner.JsonRpcTransport(rate_limit=Limiter())
    route = {"name": "route-a", "endpoint": "https://route-a.invalid", "send_method": "send"}
    key = transport._endpoint_key(route["endpoint"])
    transport.connections[key] = connection
    transport.connection_state[key] = {"socket_identity": transport._socket_identity(connection.sock),
                                       "warmed_at": transport.clock() - 2.0}
    transport.prepare_send(route)
    transport.call(route, "send", ["0x01"])
    metadata = transport.metadata_on_current_thread()
    assert metadata["connection_id"] == id(connection)
    assert metadata["reconnected"] is True
    assert metadata["connection_reused"] is False


def test_m1_parallel_routes_keep_connection_metadata_on_their_call_threads(monkeypatch):
    import io
    import threading
    from scripts.liq_wsnet import r011_send_prepare as runner

    class Sock:
        def __init__(self, fd): self.fd = fd
        def fileno(self): return self.fd

    request_barrier = threading.Barrier(2)
    made = {}
    class Response:
        status = 200
        will_close = False
        def __init__(self): self.stream = io.BytesIO(b'{"result":"ok"}')
        def read(self, size=-1): return self.stream.read(size)

    class FakeConnection:
        def __init__(self, host, *args, **kwargs):
            self.host = host
            self.sock = Sock(len(made) + 10)
            made[host] = self
        def request(self, *args, **kwargs): request_barrier.wait(timeout=2)
        def getresponse(self): return Response()
        def close(self): self.sock = None

    class Limiter:
        def wait(self): return 0.0

    monkeypatch.setattr(runner.http.client, "HTTPSConnection", FakeConnection)
    transport = runner.JsonRpcTransport(rate_limit=Limiter())
    routes = [{"name": "route-a", "endpoint": "https://a.invalid/send"},
              {"name": "route-b", "endpoint": "https://b.invalid/send"}]
    for route in routes:
        key = transport._endpoint_key(route["endpoint"])
        connection = FakeConnection(route["endpoint"].split("//", 1)[1].split("/", 1)[0])
        transport.connections[key] = connection
        transport.connection_state[key] = {"socket_identity": transport._socket_identity(connection.sock),
                                            "warmed_at": transport.clock() - 2.0}

    results = []
    def worker(route):
        transport.prepare_send(route)
        transport.call(route, "send", ["0x01"])
        results.append(transport.metadata_on_current_thread())

    threads = [threading.Thread(target=worker, args=(route,)) for route in routes]
    for thread in threads: thread.start()
    for thread in threads: thread.join(timeout=3)
    assert all(not thread.is_alive() for thread in threads)
    assert {row["route"] for row in results} == {"route-a", "route-b"}
    assert len({row["connection_id"] for row in results}) == 2
    assert all(row["connection_reused"] and not row["reconnected"] for row in results)


def test_b2_ambiguous_send_error_checks_both_known_hashes_and_keeps_reservation(tmp_path):
    from scripts.liq_wsnet.r011_send_prepare import run_live_benchmark, validate_live_config

    signer = FakeSigner()
    config = live_config(signer)
    config["pair_counts"] = [1, 1, 1]
    config["timeout_seconds"] = 0.03
    config = validate_live_config(config, acknowledged=True)

    class AmbiguousUnresolved(MockTransport):
        def __init__(self, signer):
            super().__init__(signer)
            self.receipt_queries = []
        def call(self, route, method, params):
            if method == "eth_getTransactionReceipt":
                self.receipt_queries.append(params[0])
                return None
            if method == "eth_sendRawTransaction":
                result = super().call(route, method, params)
                with self.lock:
                    self.latest_nonce = 5
                if len(self.sent) == 1:
                    raise RuntimeError("ambiguous send failure")
                return result
            return super().call(route, method, params)

    transport = AmbiguousUnresolved(signer)
    journal_path = tmp_path / "unknown-send.jsonl"
    with pytest.raises(GateError, match="UNKNOWN"):
        run_live_benchmark(config, transport=transport, signer=signer, sleep=lambda _: None,
                           journal_path=journal_path, task_run_id="ambiguous-unresolved")
    records = [json.loads(line) for line in journal_path.read_text().splitlines()]
    known_hashes = {row["result"] for row in records if row["status"] == "PENDING"}
    assert len(known_hashes) == 2
    assert set(transport.receipt_queries) == known_hashes
    assert {tx["nonce"] for tx, _ in signer.signed} == {5}
    assert any(row["status"] == "UNKNOWN" and row["nonce"] == 5 for row in records)
    with pytest.raises(GateError, match="unresolved nonce"):
        SafetyJournal(journal_path, "must-not-reopen")
