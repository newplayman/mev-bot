"""Pure fake regressions for the BlockRazor send-only route."""
import json
import threading

import pytest

from scripts.liq_wsnet.r011_send_prepare import (
    GateError, JsonRpcTransport, _EXPECTED_SEND_ONLY_400,
    run_preflight, run_live_benchmark, validate_live_config,
)
from tests.test_r011_send_prepare import FakeSigner, MockTransport, live_config


class _Sock:
    def fileno(self):
        return 42


class _Response:
    will_close = False

    def __init__(self, status, body):
        self.status, self.body = status, body

    def read1(self, _size):
        body, self.body = self.body, b""
        return body


def test_send_only_http400_warms_same_socket_and_send_reuses(monkeypatch):
    now = [100.0]

    class FakeConnection:
        def __init__(self, *_args, **_kwargs):
            self.sock = _Sock()

        def request(self, _method, _path, body, **_kwargs):
            self.rpc = json.loads(body)

        def getresponse(self):
            if self.rpc["method"] == "eth_chainId":
                return _Response(400, b'{"error":"Invalid JSON request method"}')
            return _Response(200, b'{"result":"0x' + b"11" * 32 + b'"}')

        def close(self):
            self.sock = None

    monkeypatch.setattr("scripts.liq_wsnet.r011_send_prepare.http.client.HTTPSConnection", FakeConnection)
    transport = JsonRpcTransport(clock=lambda: now[0])
    route = {"name": "blockrazor_us", "endpoint": "https://br.invalid", "http_method": "POST",
             "read_methods": False, "send_method": "eth_sendRawTransaction", "auth": {"type": "none"}}
    assert transport.call(route, "eth_chainId", []) is _EXPECTED_SEND_ONLY_400
    socket_identity = transport.connection_state[("br.invalid", 443)]["socket_identity"]
    now[0] += 1.1
    transport.prepare_send(route)
    assert transport.reused_on_current_thread()
    assert transport.metadata_on_current_thread()["socket_identity"] == socket_identity
    assert transport.call(route, "eth_sendRawTransaction", ["0x00"]) == "0x" + "11" * 32
    metadata = transport.metadata_on_current_thread()
    assert metadata["connection_reused"] is True
    assert metadata["reconnected"] is False


@pytest.mark.parametrize("status,body,will_close", [
    (403, b'{"error":"Invalid JSON request method"}', False),
    (400, b'{"error":"some other bad request"}', False),
    (400, b'{"error":"Invalid JSON request method"}', True),
])
def test_send_only_does_not_accept_other_4xx_or_nonpersistent_warm(status, body, will_close, monkeypatch):
    class FakeConnection:
        def __init__(self, *_args, **_kwargs): self.sock = _Sock()
        def request(self, *_args, **_kwargs): pass
        def getresponse(self):
            response = _Response(status, body)
            response.will_close = will_close
            return response
        def close(self): self.sock = None

    monkeypatch.setattr("scripts.liq_wsnet.r011_send_prepare.http.client.HTTPSConnection", FakeConnection)
    route = {"name": "blockrazor_us", "endpoint": "https://br.invalid", "http_method": "POST",
             "read_methods": False, "send_method": "eth_sendRawTransaction", "auth": {"type": "none"}}
    with pytest.raises(GateError, match="request failed"):
        JsonRpcTransport(clock=lambda: 100.0).call(route, "eth_chainId", [])


def test_send_only_flag_keeps_preflight_gate_and_live_stub_send(tmp_path):
    signer = FakeSigner()
    raw = live_config(signer)
    raw["routes"]["blockrazor_us"]["read_methods"] = False
    config = validate_live_config(raw, acknowledged=True)

    class SendOnlyMock(MockTransport):
        local = threading.local()

        def call(self, route, method, params):
            if route.get("read_methods") is False and method == "eth_chainId":
                self.events.append((method, tuple(params)))
                return _EXPECTED_SEND_ONLY_400
            result = super().call(route, method, params)
            if method == "eth_sendRawTransaction":
                self.local.metadata = {"connection_reused": True, "reconnected": False,
                                       "socket_alive": True, "warm_seconds": 1.1}
            return result

        def metadata_on_current_thread(self):
            return getattr(self.local, "metadata", {})

        def reused_on_current_thread(self):
            return self.metadata_on_current_thread().get("connection_reused", False)

    transport = SendOnlyMock(signer)
    preflight = run_preflight(config, transport)
    assert preflight["routes"]["blockrazor_us"] == {
        "identity": "SKIPPED_SEND_ONLY", "readonly_reachability": "HTTP400_EXPECTED",
        "send_support": "UNKNOWN"}
    assert preflight["routes"]["eira_az3"]["identity"] == "PASS"
    assert preflight["routes"]["rh_official"]["identity"] == "PASS"
    result = run_live_benchmark(config, transport=transport, signer=signer, sleep=lambda _: None,
                                journal_path=tmp_path / "r022-send-only-journal.jsonl",
                                task_run_id="r022-send-only")
    assert len(result) == 3 and len(transport.sent) == 6


def test_send_only_flag_requires_json_boolean_and_default_route_still_checks_identity(tmp_path):
    signer = FakeSigner()
    raw = live_config(signer)
    raw["routes"]["blockrazor_us"]["read_methods"] = 0
    with pytest.raises(GateError, match="boolean"):
        validate_live_config(raw, acknowledged=True)

    raw = live_config(signer)
    class WrongChain(MockTransport):
        def call(self, route, method, params):
            if method == "eth_chainId" and route["endpoint"].endswith("blockrazor_us.mock.invalid/rpc"):
                return "0x1"
            return super().call(route, method, params)

    with pytest.raises(GateError, match="chainId mismatch"):
        run_live_benchmark(validate_live_config(raw, acknowledged=True), transport=WrongChain(signer),
                           signer=signer, sleep=lambda _: None,
                           journal_path=tmp_path / "r022-default-journal.jsonl",
                           task_run_id="r022-default")
