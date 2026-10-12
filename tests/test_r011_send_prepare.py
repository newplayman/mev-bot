import builtins
import socket
import sys
import json
import threading
import io
import http.client
import urllib.error
from decimal import Decimal
from eth_account import Account
from eth_utils import keccak

import pytest

from scripts.liq_wsnet.r011_send_prepare import (
    Config, GateError, canonical_winner, make_schedule, redact, validate_config,
    run_mock, LiveRequest, validate_live_request, validate_live_config,
    run_live_benchmark, GlobalRateLimit,
)
from scripts.liq_wsnet import r011_send_prepare as r011


def good(**kw):
    values = dict(chain_id=4663, eoa="0x" + "ab" * 20, gas_limit=21000,
                  max_fee_gwei=Decimal("1"), eth_usd=Decimal("3000"), usd_source="user quote")
    values.update(kw)
    return Config(**values)


def test_dry_planner_has_zero_io_and_never_opens_key(monkeypatch, capsys):
    def denied(*a, **kw):
        raise AssertionError("network or file I/O attempted")
    monkeypatch.setattr(socket, "socket", denied)
    monkeypatch.setattr(builtins, "open", denied)
    monkeypatch.setattr(sys, "argv", ["r011_send_prepare.py", "--dry-run"])
    from scripts.liq_wsnet.r011_send_prepare import main
    assert main() == 0
    output = capsys.readouterr().out
    assert '"socket_io": false' in output and '"key_open": false' in output
    assert '"broadcast": false' in output
    rows = make_schedule(seed=7)
    assert len(rows) == 30
    assert all(set(row["send_order"]) == set(row["matchup"]) for row in rows)
    for route in ("eira_az3", "blockrazor_us", "rh_official"):
        assert sum(route in row["matchup"] for row in rows) == 20


def test_budget_counts_every_possible_contender_and_rejects_over_one_dollar():
    with pytest.raises(GateError, match="USD budget"):
        validate_config(good(max_fee_gwei=Decimal("100000")))


def test_chain_id_mismatch_fails_closed():
    with pytest.raises(GateError, match="4663"):
        validate_config(good(chain_id=1))


def test_unknown_nonce_outcome_is_not_a_winner_or_retry_instruction():
    assert canonical_winner({"eira_az3": "ack", "blockrazor_us": "unknown"}) is None
    assert canonical_winner({"eira_az3": "canonical", "blockrazor_us": "canonical"}) is None
    assert canonical_winner({"eira_az3": "canonical", "blockrazor_us": "ack"}) == "eira_az3"


@pytest.mark.parametrize("kwargs", [
    {"max_fee_gwei": Decimal("0")}, {"max_fee_gwei": None}, {"eth_usd": None},
])
def test_bad_or_unknown_fee_inputs_reject(kwargs):
    with pytest.raises(GateError):
        validate_config(good(**kwargs))


def test_config_diagnostics_are_redacted():
    assert redact("api_key=secret123 Authorization: Bearer") == "api_key=[REDACTED] Authorization: [REDACTED]"


def test_send_http_error_preserves_bounded_redacted_body_and_metadata(monkeypatch):
    now=[20.0]
    class Limiter:
        def wait(self,deadline=None): return 0.0
    class Response:
        status=403; headers={}; will_close=True
        def __init__(self): self.body=io.BytesIO(b"error code: 1010 0x"+b"ab"*80)
        def read1(self,n): return self.body.read(n)
        def close(self): pass
    class Connection:
        def __init__(self,*a,**kw): self.sock=type('Sock',(),{'fileno':lambda self:11})(); self.closed=False
        def request(self,*a,**kw): pass
        def getresponse(self): return Response()
        def close(self): self.closed=True
    monkeypatch.setattr(r011.http.client,"HTTPSConnection",Connection)
    transport=r011.JsonRpcTransport(rate_limit=Limiter(),clock=lambda:now[0])
    route={"name":"rh_official","endpoint":"https://rpc.invalid","auth":{"type":"none"},
           "send_method":"eth_sendRawTransaction"}
    with pytest.raises(GateError) as caught:
        transport.call(route,"eth_sendRawTransaction",["0x"+"ab"*80],deadline=30)
    exc=caught.value
    assert exc.http_status==403 and exc.response_body_head.startswith("error code: 1010")
    assert len(exc.response_body_head.encode())<=512
    assert "ab"*80 not in exc.response_body_head and exc.error_type=="HTTPError"
    assert exc.elapsed_ms is not None and exc.connection_reused is False


def test_send_json_rpc_error_branch_keeps_safe_diagnostics(monkeypatch):
    class Limiter:
        def wait(self,deadline=None): return 0.0
    class Response:
        status=200; headers={}; will_close=False
        def __init__(self): self.body=io.BytesIO(b'{"error":{"code":-32000,"message":"error code: 1010"}}')
        def read1(self,n): return self.body.read(n)
    class Connection:
        def __init__(self,*a,**kw): self.sock=type('Sock',(),{'fileno':lambda self:12})(); self.closed=False
        def request(self,*a,**kw): pass
        def getresponse(self): return Response()
        def close(self): self.closed=True
    monkeypatch.setattr(r011.http.client,"HTTPSConnection",Connection)
    transport=r011.JsonRpcTransport(rate_limit=Limiter())
    route={"name":"rh_official","endpoint":"https://rpc.invalid","auth":{"type":"none"},
           "send_method":"eth_sendRawTransaction"}
    with pytest.raises(GateError) as caught:
        transport.call(route,"eth_sendRawTransaction",["0x"+"cd"*80])
    assert caught.value.error_type=="JsonRpcError" and caught.value.http_status==200
    assert caught.value.response_body_head.startswith('{"error"')
    assert "cd"*80 not in caught.value.response_body_head and caught.value.elapsed_ms is not None


def test_send_idle_socket_is_replaced_once_before_request(monkeypatch):
    now=[20.0]; created=[]
    class Limiter:
        def wait(self,deadline=None): return 0.0
    class Response:
        status=200; headers={}; will_close=False
        def __init__(self): self.body=io.BytesIO(('{"jsonrpc":"2.0","result":"0x'+'11'*32+'"}').encode())
        def read1(self,n): return self.body.read(n)
    class LiveSocket:
        def __init__(self,fd): self.fd=fd; self.timeout=None
        def fileno(self): return self.fd
        def getsockopt(self,*_a): return 0
        def pending(self): return 0
        def gettimeout(self): return self.timeout
        def settimeout(self,value): self.timeout=value
        def recv(self,*_a): raise BlockingIOError()
    class Connection:
        def __init__(self,*a,**kw):
            self.sock=LiveSocket(len(created)+20); self.closed=False; self.requests=0; created.append(self)
        def request(self,*a,**kw): self.requests+=1
        def getresponse(self): return Response()
        def close(self): self.closed=True
    monkeypatch.setattr(r011.http.client,"HTTPSConnection",Connection)
    monkeypatch.setattr(r011.select,"select",lambda readers,writers,errors,timeout:([],[],[]))
    transport=r011.JsonRpcTransport(rate_limit=Limiter(),clock=lambda:now[0],send_idle_reconnect_seconds=15)
    route={"name":"rh_official","endpoint":"https://rpc.invalid","auth":{"type":"none"},
           "send_method":"eth_sendRawTransaction"}
    key=transport._endpoint_key(route['endpoint']); old=Connection()
    transport.connections[key]=old; transport.connection_state[key]={"socket_identity":transport._socket_identity(old.sock),"warmed_at":0.0}
    result=transport.call(route,"eth_sendRawTransaction",["0x00"],deadline=30)
    assert result=="0x"+"11"*32 and len(created)==2
    assert transport.connections[key] is created[-1] and id(old)!=transport.metadata_on_current_thread()["connection_id"] and old.closed
    assert created[-1].requests==1 and transport.metadata_on_current_thread()["idle_reconnect"] is True


def test_send_replaces_peer_closed_socket_even_before_idle_threshold(monkeypatch):
    class Limiter:
        def wait(self,deadline=None): return 0.0
    class DeadPeerSocket:
        def __init__(self): self.timeout=None
        def fileno(self): return 41
        def getsockopt(self,*_a): return 0
        def pending(self): return 0
        def gettimeout(self): return self.timeout
        def settimeout(self,value): self.timeout=value
        def recv(self,*_a): return b""
    class Response:
        status=200; headers={}; will_close=False
        def __init__(self): self.body=io.BytesIO((('{"result":"0x'+'22'*32+'"}')).encode())
        def read1(self,n): return self.body.read(n)
    created=[]
    class Connection:
        def __init__(self,*a,**kw): self.sock=DeadPeerSocket(); self.closed=False; self.requests=0; created.append(self)
        def request(self,*a,**kw): self.requests+=1
        def getresponse(self): return Response()
        def close(self): self.closed=True
    monkeypatch.setattr(r011.http.client,"HTTPSConnection",Connection)
    monkeypatch.setattr(r011.select,"select",lambda readers,writers,errors,timeout:(readers,[],[]))
    transport=r011.JsonRpcTransport(rate_limit=Limiter(),clock=lambda:10.0,send_idle_reconnect_seconds=15)
    route={"name":"rh_official","endpoint":"https://rpc.invalid","auth":{"type":"none"},
           "send_method":"eth_sendRawTransaction"}
    key=transport._endpoint_key(route['endpoint']); old=Connection()
    transport.connections[key]=old; transport.connection_state[key]={"socket_identity":transport._socket_identity(old.sock),"warmed_at":9.0}
    result=transport.call(route,"eth_sendRawTransaction",["0x01"],deadline=20)
    assert result=="0x"+"22"*32 and old.closed and len(created)==2
    assert id(old)!=transport.metadata_on_current_thread()["connection_id"]
    assert old.requests==0 and created[-1].requests==1
    assert transport.metadata_on_current_thread()["socket_age_s"]==1.0


def test_mock_state_machine_stops_on_unknown_before_next_round():
    schedule = make_schedule(seed=4, pair_counts=(1, 1, 1))
    pair = schedule[0]["matchup"]
    replay = run_mock(schedule, [{pair[0]: "ack", pair[1]: "timeout"}, {}])
    assert replay["halted"] is True
    assert replay["next_round_started"] is False
    assert replay["results"] == [{"round": 1, "result": "UNKNOWN"}]


def test_mock_state_machine_advances_only_after_unique_canonical_receipt():
    schedule = make_schedule(seed=4, pair_counts=(1, 1, 1))
    outcomes = [{row["matchup"][0]: "canonical", row["matchup"][1]: "ack"}
                for row in schedule]
    replay = run_mock(schedule, outcomes)
    assert replay["halted"] is False
    assert [row["result"] for row in replay["results"]] == ["WIN", "WIN", "WIN"]


def test_mock_two_canonical_receipts_is_draw_and_halts():
    schedule = make_schedule(seed=4, pair_counts=(1, 1, 1))
    pair = schedule[0]["matchup"]
    replay = run_mock(schedule, [{pair[0]: "canonical", pair[1]: "canonical"}])
    assert replay["halted"] is True
    assert replay["results"] == [{"round": 1, "result": "DRAW"}]


def test_live_guard_requires_ack_and_all_route_references():
    req = LiveRequest(False, "/user/key", "https://eira", "https://br", "https://rh", 3)
    with pytest.raises(GateError, match="ack-live-risk"):
        validate_live_request(req)
    req = LiveRequest(True, "/user/key", "https://eira", "https://br", None, 3)
    with pytest.raises(GateError, match="three approved"):
        validate_live_request(req)


class FakeSigner:
    def __init__(self):
        self.account = Account.create()
        self.address = self.account.address
        self.signed = []
        self.tx_by_raw = {}
    def sign_transaction(self, tx):
        signed = self.account.sign_transaction(tx)
        self.signed.append((dict(tx), bytes(signed.raw_transaction)))
        self.tx_by_raw[bytes(signed.raw_transaction).hex()] = dict(tx)
        return signed


class MockTransport:
    def __init__(self, signer, ack_mode="match"):
        self.lock = threading.Lock()
        self.events = []
        self.sent = []
        self.winner = {}
        self.latest_nonce = 5
        self.signer = signer
        self.tx_by_raw = signer.tx_by_raw
        self.send_barrier = threading.Barrier(2)
        self.ack_mode = ack_mode

    def call(self, route, method, params):
        with self.lock:
            self.events.append((method, tuple(params)))
            if method == "eth_chainId":
                return hex(4663)
            if method == "eth_getCode":
                return "0x"
            if method == "eth_estimateGas":
                return "0x5208"
            if method == "eth_getBlockByNumber":
                return {"baseFeePerGas": "0x0", "hash": "0x" + "cd" * 32,
                        "number": params[0] if params[0] != "latest" else "0x64"}
            if method == "eth_getTransactionCount":
                return hex(self.latest_nonce)
            if method == "eth_sendRawTransaction":
                assert params[0].startswith("0x") and len(params[0]) > 2
                tx = self.tx_by_raw[params[0][2:]]
                tx_hash = "0x" + keccak(bytes.fromhex(params[0][2:])).hex()
                self.sent.append((tx["nonce"], tx["gas"], tx["to"], tx["value"], tx["data"], tx_hash))
                self.winner.setdefault(tx["nonce"], tx_hash)
                if len([item for item in self.sent if item[0] == tx["nonce"]]) == 2:
                    self.latest_nonce = tx["nonce"] + 1
                # Route requests must reach the mock concurrently behind this send barrier.
                barrier = self.send_barrier
            else:
                barrier = None
        if barrier:
            barrier.wait(timeout=1)
            if self.ack_mode == "empty":
                return ""
            if self.ack_mode == "mismatch":
                return "0x" + "00" * 32
            if self.ack_mode == "error":
                raise GateError("mock RPC send error")
            return tx_hash  # ACK is checked for correlation, never used to select winner.
        with self.lock:
            if method == "eth_getTransactionReceipt":
                tx_hash = params[0]
                for nonce, winner in self.winner.items():
                    if tx_hash == winner:
                        return {"blockNumber": "0x64", "blockHash": "0x" + "cd" * 32,
                                "gasUsed": "0x5208", "effectiveGasPrice": "0x3b9aca00",
                                "gasUsedForL1": "0x0", "transactionIndex": "0x0",
                                "transactionHash": tx_hash, "status": "0x1",
                                "from": self.signer.address, "to": self.signer.address}
                return None
            if method == "eth_blockNumber":
                return "0x64"
            raise AssertionError(f"unexpected mock RPC method: {method}")


def live_config(signer):
    routes = {name: {"endpoint": f"https://{name}.mock.invalid/rpc", "http_method": "POST",
                     "send_method": "eth_sendRawTransaction", "send_params": ["$raw_tx"],
                     "auth": {"type": "none"}}
              for name in ("eira_az3", "blockrazor_us", "rh_official")}
    return {"eoa": signer.address, "key_file": "/never-opened-in-mock", "starting_nonce": 5,
            "gas_limit": 21000, "max_fee_gwei": "1", "max_priority_fee_gwei": "1",
            "eth_usd": "3000", "usd_source": "fixture", "eth_usd_sha256": "a" * 64,
            "eth_usd_upper_bound": "3500",
            "eth_usd_asof_utc": "2026-10-09T00:00:00Z", "eth_usd_max_age_seconds": 999999,
            "fee_semantics_confirmed": True, "canonical_rpc": {"endpoint": "https://mock.invalid/canonical", "auth": {"type": "none"}},
            "confirmations": 1, "timeout_seconds": 2, "reorg_policy": "halt_on_reorg",
            "pair_counts": [1, 1, 1], "routes": routes, "reserve_factor": "1.1",
            "budget_usd": "1"}


def test_mock_executor_signs_distinct_same_nonce_intents_and_barriers_rounds(monkeypatch, tmp_path):
    import builtins
    from pathlib import Path
    def denied(*a, **kw):
        raise AssertionError("mock executor must not open files or sockets")
    monkeypatch.setattr(builtins, "open", denied)
    monkeypatch.setattr(socket, "socket", denied)
    monkeypatch.setattr(socket, "socket", denied)
    signer = FakeSigner()  # Ephemeral in-memory fixture key; no key file is created.
    monkeypatch.setattr(Path, "read_bytes", denied)
    cfg = validate_live_config(live_config(signer), acknowledged=True)
    transport = MockTransport(signer)
    rows = run_live_benchmark(cfg, transport=transport, signer=signer, sleep=lambda _: None,
                              journal_path=tmp_path / "audit.jsonl", task_run_id="fixture-run")
    assert len(rows) == 3
    assert [row["nonce"] for row in rows] == [5, 6, 7]
    for nonce in (5, 6, 7):
        pair = [tx for tx in transport.sent if tx[0] == nonce]
        assert len(pair) == 2
        assert {tx[1] for tx in pair} == {21000, 21001}
        assert len({tx[5] for tx in pair}) == 2
        assert all(tx[2:5] == (signer.address, 0, "0x") for tx in pair)
    # A later nonce is never queried until the previous pair has both been sent and receipts checked.
    pending_indices = [i for i, event in enumerate(transport.events)
                       if event[0] == "eth_getTransactionCount" and event[1][1] == "pending"]
    receipt_indices = [i for i, event in enumerate(transport.events)
                       if event[0] == "eth_getTransactionReceipt"]
    assert len(pending_indices) == 4 and len(receipt_indices) == 6
    first_send = next(i for i, event in enumerate(transport.events)
                      if event[0] == "eth_sendRawTransaction")
    assert sum(event[0] == "eth_chainId" for event in transport.events[:first_send]) == 4
    assert sum(event[0] == "eth_getCode" for event in transport.events[:first_send]) == 1
    assert sum(event[0] == "eth_getTransactionCount" for event in transport.events[:first_send]) == 4
    assert max(receipt_indices[:2]) < pending_indices[2]
    assert max(receipt_indices[2:4]) < pending_indices[3]
    assert all(row["winner"] in row["hashes"] for row in rows)


def test_live_config_fails_closed_when_economics_or_quote_evidence_missing():
    signer = FakeSigner()
    cfg = live_config(signer)
    cfg["fee_semantics_confirmed"] = False
    with pytest.raises(GateError, match="fee semantics"):
        validate_live_config(cfg, acknowledged=True)
    cfg = live_config(signer)
    cfg["eth_usd_sha256"] = ""
    with pytest.raises(GateError, match="incomplete"):
        validate_live_config(cfg, acknowledged=True)


@pytest.mark.parametrize("value", [-1, float("nan"), float("inf"), True, "6"])
def test_min_round_interval_rejects_invalid_values(value):
    cfg = live_config(FakeSigner())
    cfg["min_round_interval_seconds"] = value
    with pytest.raises(GateError, match="minimum round interval"):
        validate_live_config(cfg, acknowledged=True)


def test_round_interval_anchors_later_send_start_and_zero_is_unthrottled(tmp_path):
    from scripts.liq_wsnet import r011_send_prepare as runner
    class FakeClock:
        def __init__(self): self.value = 0.0; self.lock = threading.Lock()
        def __call__(self):
            with self.lock:
                current = self.value
                self.value += 0.1  # deterministic thread scheduling skew
                return current
        def sleep(self, delay):
            with self.lock: self.value += delay

    signer = FakeSigner()
    cfg = validate_live_config(live_config(signer), acknowledged=True)
    cfg["min_round_interval_seconds"] = 6
    clock = FakeClock()
    sleeps = []
    def sleep(delay): sleeps.append(delay); clock.sleep(delay)
    journal = tmp_path / "interval.jsonl"
    run_live_benchmark(cfg, transport=MockTransport(signer), signer=signer, sleep=sleep,
                       journal_path=journal, task_run_id="interval", clock=clock)
    starts = [json.loads(line) for line in journal.read_text().splitlines()
              if json.loads(line).get("status") == "SEND_START"]
    rows = [json.loads(line) for line in journal.read_text().splitlines()]
    by_nonce = {}
    for item in starts: by_nonce.setdefault(item["nonce"], []).append(item["send_start_mono_ns"])
    assert all(min(by_nonce[n + 1]) - max(by_nonce[n]) >= 6_000_000_000
               for n in (5, 6))
    assert sum(delay >= 5 for delay in sleeps) == 2
    for ack in (row for row in rows if row.get("status") == "ACK"):
        start = next(row for row in starts if row["nonce"] == ack["nonce"] and row["route"] == ack["route"])
        assert 0 <= ack["ack_latency_ms"] < 1000
        assert ack["send_end_mono_ns"] - start["send_start_mono_ns"] == pytest.approx(ack["ack_latency_ms"] * 1_000_000)

    zero_signer = FakeSigner()
    zero = live_config(zero_signer)
    zero = validate_live_config(zero, acknowledged=True)
    zero_sleeps = []
    run_live_benchmark(zero, transport=MockTransport(zero_signer), signer=zero_signer,
                       sleep=zero_sleeps.append, journal_path=tmp_path / "zero.jsonl",
                       task_run_id="zero")
    assert not any(delay >= 5 for delay in zero_sleeps)


def test_send_exception_diagnostics_never_stringify_untrusted_exceptions():
    from scripts.liq_wsnet.r011_send_prepare import _classify_send_exception, _send_diagnostic
    class SecretException(Exception):
        def __str__(self): raise AssertionError("exception text must not be read")
    exc = SecretException("PRIVATE_MARKER")
    assert _classify_send_exception(exc) == "UNKNOWN"
    assert _send_diagnostic(exc) == ("SecretException", None)
    assert _classify_send_exception(GateError("already known")) == "LOSS_ACK"
    assert _classify_send_exception(SecretException("already known")) == "UNKNOWN"


def test_loss_ack_latency_uses_send_start_monotonic_nanoseconds(tmp_path):
    class FakeClock:
        def __init__(self): self.value = 100.0; self.lock = threading.Lock()
        def __call__(self):
            with self.lock:
                current = self.value; self.value += 0.01; return current
    class LossAckTransport(MockTransport):
        def call(self, route, method, params):
            result = super().call(route, method, params)
            if method == "eth_sendRawTransaction" and route["endpoint"].startswith("https://blockrazor_us."):
                raise GateError("already known")
            return result
    signer = FakeSigner()
    cfg = validate_live_config(live_config(signer), acknowledged=True)
    journal = tmp_path / "loss-ack.jsonl"
    run_live_benchmark(cfg, transport=LossAckTransport(signer), signer=signer, sleep=lambda _: None,
                       journal_path=journal, task_run_id="loss-ack", clock=FakeClock())
    rows = [json.loads(line) for line in journal.read_text().splitlines()]
    starts = {(row["nonce"], row["route"]): row["send_start_mono_ns"] for row in rows
              if row.get("status") == "SEND_START"}
    losses = [row for row in rows if row.get("status") == "LOSS_ACK"]
    assert losses
    for row in losses:
        delta_ns = row["send_end_mono_ns"] - starts[(row["nonce"], row["route"])]
        assert 0 <= row["ack_latency_ms"] < 1000
        assert delta_ns == pytest.approx(row["ack_latency_ms"] * 1_000_000)


def test_send_http_error_journals_root_class_and_status_without_text(tmp_path):
    import urllib.error
    class HTTPFailTransport(MockTransport):
        def call(self, route, method, params):
            result = super().call(route, method, params)
            if method == "eth_sendRawTransaction" and route["endpoint"].startswith("https://blockrazor_us."):
                try:
                    raise urllib.error.HTTPError(route["endpoint"], 429, "PRIVATE_MARKER", {}, io.BytesIO(b"TOKEN_MARKER"))
                except urllib.error.HTTPError:
                    raise GateError("route HTTP request failed; diagnostic redacted") from None
            return result

    signer = FakeSigner()
    cfg = validate_live_config(live_config(signer), acknowledged=True)
    journal = tmp_path / "http-error.jsonl"
    with pytest.raises(GateError, match="UNKNOWN"):
        run_live_benchmark(cfg, transport=HTTPFailTransport(signer), signer=signer,
                           sleep=lambda _: None, journal_path=journal, task_run_id="http-error")
    rows = [json.loads(line) for line in journal.read_text().splitlines()]
    failure = next(row for row in rows if row.get("status") == "UNKNOWN" and row.get("route") == "blockrazor_us")
    assert failure["exc_class"] == "HTTPError" and failure["http_status"] == 429
    assert "PRIVATE_MARKER" not in journal.read_text() and "TOKEN_MARKER" not in journal.read_text()


def test_quote_freshness_is_checked_after_round_interval_sleep(monkeypatch, tmp_path):
    from datetime import datetime, timedelta, timezone
    from scripts.liq_wsnet import r011_send_prepare as runner
    class FakeDateTime(datetime):
        current = datetime(2026, 10, 10, tzinfo=timezone.utc)
        @classmethod
        def now(cls, tz=None): return cls.current
    monkeypatch.setattr(runner, "datetime", FakeDateTime)
    signer = FakeSigner()
    cfg = live_config(signer)
    cfg["eth_usd_asof_utc"] = FakeDateTime.current.isoformat()
    cfg["eth_usd_max_age_seconds"] = 2
    cfg["min_round_interval_seconds"] = 6
    cfg = validate_live_config(cfg, acknowledged=True)
    class AdvancingTransport(MockTransport):
        pass
    def sleep(delay): FakeDateTime.current += timedelta(seconds=delay)
    # One interval is applied between rounds, and the stale quote must stop before the second signature.
    with pytest.raises(GateError, match="quote became stale"):
        run_live_benchmark(cfg, transport=AdvancingTransport(signer), signer=signer,
                           sleep=sleep, journal_path=tmp_path / "stale.jsonl", task_run_id="stale",
                           clock=lambda: 10.0)
    assert len(signer.signed) == 2


def test_global_rate_limiter_allows_two_call_burst_but_caps_later_calls():
    now = [0.0]
    sleeps = []
    def sleep(delta):
        sleeps.append(delta)
        now[0] += delta
    limiter = GlobalRateLimit(clock=lambda: now[0], sleeper=sleep)
    limiter.wait()
    limiter.wait()
    limiter.wait()
    assert sleeps and sleeps[0] == pytest.approx(1.0)


def test_http_429_read_retries_bounded_but_send_is_never_retried(monkeypatch):
    from scripts.liq_wsnet import r011_send_prepare as runner
    class NoopLimiter:
        def wait(self):
            pass
    calls = []
    sleeps = []
    class FakeConnection:
        def __init__(self, *args, **kwargs): pass
        def close(self): pass
        def request(self, method, path, body=None, headers=None):
            calls.append((method, path, body))
        def getresponse(self):
            if len(calls) <= 2:
                class TooMany:
                    status = 429
                    headers = {}
                    will_close = True
                    def read(self, _size=-1): return b"rate limited"
                return TooMany()
            class Response:
                status = 200
                headers = {}
                will_close = False
                def __init__(self): self.stream = io.BytesIO(b'{"jsonrpc":"2.0","id":1,"result":"0x1"}')
                def read(self, size=-1): return self.stream.read(size)
            return Response()
    monkeypatch.setattr(runner.http.client, "HTTPSConnection", FakeConnection)
    transport = runner.JsonRpcTransport(rate_limit=NoopLimiter(), backoff_sleep=sleeps.append)
    read_route = {"endpoint": "https://mock.invalid", "http_method": "POST", "auth": {"type": "none"}}
    assert transport.call(read_route, "eth_chainId", []) == "0x1"
    assert len(calls) == 3 and sleeps == [0.25, 0.5]

    calls.clear()
    sleeps.clear()
    send_route = {**read_route, "send_method": "eth_sendRawTransaction"}
    with pytest.raises(GateError, match="HTTP request failed"):
        transport.call(send_route, "eth_sendRawTransaction", ["0x1234"])
    assert len(calls) == 1 and sleeps == []
