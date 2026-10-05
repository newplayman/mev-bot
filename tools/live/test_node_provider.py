"""R20-NODE-PROVIDER tests: the operator's own Nitro node as the ONE read channel (engine --node-read-http / --node-read-ws /
--node-read-allow-host, --ru-limit-mode, --node-max-lag-blocks).  Fully offline: fake transports / nodes, no socket.

Pinned here: (1) the allow-host rules (exact RFC1918 IPv4, plain http/ws only for that host), (2) the node URL can NEVER be a send target,
(3) every read transport of the runner points at the node (never at the public RPC / Chainstack), (4) the startup self-check (chain id, lag),
(5) the shadow session wiring (provider config, RU limit off still counts), (6) fail-closed while the node's logs WS is not healthy,
(7) every default (no new switch) is unchanged."""
from __future__ import annotations

import argparse
import dataclasses
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest

import tools.live.engine as E
import tools.live.live_runner as lr
import tools.live.live_submitter as ls
from tools.live import node_provider as np_
from tools.live._live_run_test_support import L2_HEAD, Env, FakeNode, FakeSend, make_order
from tools.live.node_provider import (
    NodeConfigError, NodeStartupCheckFailed, assert_not_node_send_target, check_node_startup, is_rfc1918_ipv4, is_send_method,
    validate_node_read_endpoints,
)
from tools.live.test_engine import EE, mk_order, order_dict, read_jsonl, run_one, timing  # noqa: F401  (ee fixture is imported below)
from tools.live.test_engine import ee  # noqa: F401  (pytest fixture)
from tools.shadow.ws_feed import FeedController, FeedHealth

NODE_HOST = "172.31.19.150"
NODE_HTTP = f"http://{NODE_HOST}:8547"
NODE_WS = f"ws://{NODE_HOST}:8548"
NODE_KW = dict(node_read_http=NODE_HTTP, node_read_ws=NODE_WS, node_read_allow_host=NODE_HOST)
OFFICIAL = "https://rpc.mainnet.chain.robinhood.com"
SEQ = "https://sequencer.mainnet.chain.robinhood.com"


@pytest.fixture
def env(tmp_path, monkeypatch):
    return Env(tmp_path, mp=monkeypatch)


# ===================================================================================================================
# 1. address rules
# ===================================================================================================================
@pytest.mark.parametrize("host,ok", [
    ("10.0.0.0", True), ("10.255.255.255", True), ("11.0.0.1", False), ("9.255.255.255", False),
    ("172.16.0.0", True), ("172.31.19.150", True), ("172.31.255.255", True), ("172.15.255.255", False), ("172.32.0.0", False),
    ("192.168.0.1", True), ("192.168.255.255", True), ("192.167.255.255", False), ("192.169.0.0", False),
    ("127.0.0.1", False), ("0.0.0.0", False), ("8.8.8.8", False), ("169.254.1.1", False), ("100.64.0.1", False),
    ("::1", False), ("fd00::1", False), ("::ffff:172.31.19.150", False), ("localhost", False), ("node.example.com", False),
    ("", False), (" ", False), ("172.31.019.150", False), ("172.31.19", False), ("172.31.19.150/32", False),
])
def test_is_rfc1918_ipv4(host, ok):
    assert is_rfc1918_ipv4(host) is ok


def test_is_rfc1918_ipv4_rejects_non_strings():
    for bad in (None, 5, b"10.0.0.1", ["10.0.0.1"]):
        assert is_rfc1918_ipv4(bad) is False  # type: ignore[arg-type]


def test_valid_node_endpoints_are_normalised():
    assert validate_node_read_endpoints(NODE_HTTP, NODE_WS, NODE_HOST) == (NODE_HTTP, NODE_WS, NODE_HOST)
    assert validate_node_read_endpoints(f"http://{NODE_HOST}", f"ws://{NODE_HOST}/", NODE_HOST) == (f"http://{NODE_HOST}:80", f"ws://{NODE_HOST}:80", NODE_HOST)
    assert validate_node_read_endpoints(f"https://{NODE_HOST}:8547", f"wss://{NODE_HOST}:8548", NODE_HOST)[:2] == (f"https://{NODE_HOST}:8547", f"wss://{NODE_HOST}:8548")
    assert validate_node_read_endpoints(None, None, None) == (None, None, None)
    assert validate_node_read_endpoints("", "", "") == (None, None, None)


def test_http_and_ws_come_together_or_not_at_all():
    with pytest.raises(NodeConfigError, match="together"):
        validate_node_read_endpoints(NODE_HTTP, None, NODE_HOST)
    with pytest.raises(NodeConfigError, match="together"):
        validate_node_read_endpoints(None, NODE_WS, NODE_HOST)
    with pytest.raises(NodeConfigError, match="requires"):
        validate_node_read_endpoints(None, None, NODE_HOST)  # an allow-host alone is a half-configured node mode
    with pytest.raises(NodeConfigError, match="required"):
        validate_node_read_endpoints(NODE_HTTP, NODE_WS, None)
    with pytest.raises(NodeConfigError, match="required"):
        validate_node_read_endpoints(NODE_HTTP, NODE_WS, "")


@pytest.mark.parametrize("allow", ["8.8.8.8", "127.0.0.1", "172.32.0.1", "172.15.0.1", "192.169.1.1", "11.1.1.1", "localhost",
                                   "node.example.com", "::1", "172.31.19.150/32", "172.31.19.*", "0.0.0.0"])
def test_allow_host_must_be_a_private_ipv4_literal(allow):
    with pytest.raises(NodeConfigError, match="RFC1918"):
        validate_node_read_endpoints(f"http://{allow}:8547", f"ws://{allow}:8548", allow)


@pytest.mark.parametrize("http,ws", [
    ("http://8.8.8.8:8547", "ws://8.8.8.8:8548"),  # public plain http / ws, even with a matching (public) allow-host: rejected as non-private
    ("http://rpc.mainnet.chain.robinhood.com", "ws://rpc.mainnet.chain.robinhood.com"),
    ("http://10.0.0.1:8547", f"ws://{NODE_HOST}:8548"),  # private but not the allow-host
    (f"http://{NODE_HOST}:8547", "ws://10.0.0.1:8548"),
    ("http://172.31.19.151:8547", "ws://172.31.19.151:8548"),  # a neighbour, not the exact host
    (f"ftp://{NODE_HOST}:8547", NODE_WS), (NODE_HTTP, f"http://{NODE_HOST}:8548"), (f"ws://{NODE_HOST}:8547", NODE_WS),
    (f"http://user:pw@{NODE_HOST}:8547", NODE_WS), (f"http://{NODE_HOST}:8547/rpc", NODE_WS), (f"http://{NODE_HOST}:8547/?k=v", NODE_WS),
    (f"http://{NODE_HOST}:8547#f", NODE_WS), (f"http://{NODE_HOST}:99999", NODE_WS), (f"http://{NODE_HOST}:abc", NODE_WS),
    (f"http://{NODE_HOST} :8547", NODE_WS), (f"http://{NODE_HOST}%2f:8547", NODE_WS),
    ("http://", NODE_WS), ("172.31.19.150:8547", NODE_WS), (f"http://[::ffff:{NODE_HOST}]:8547", NODE_WS),
])
def test_bad_node_urls_are_refused(http, ws):
    with pytest.raises(NodeConfigError):
        validate_node_read_endpoints(http, ws, NODE_HOST)


def test_public_http_is_refused_even_when_it_is_the_allow_host():
    """The plain-http carve-out exists ONLY for an RFC1918 host: a public host can neither be the allow-host nor use plain http/ws."""
    for h in ("8.8.8.8", "1.1.1.1", "34.1.2.3"):
        with pytest.raises(NodeConfigError):
            validate_node_read_endpoints(f"http://{h}:8547", f"ws://{h}:8548", h)
        with pytest.raises(NodeConfigError):
            validate_node_read_endpoints(f"https://{h}", f"wss://{h}", h)


# ===================================================================================================================
# 2. the node URL can never be a send target
# ===================================================================================================================
def test_official_sequencer_hosts_are_pinned_to_the_submitters():
    assert np_.OFFICIAL_SEQUENCER_HOSTS == ls.LIVE_ALLOWED_SEQUENCER_HOSTS
    assert np_.OFFICIAL_READ_RPC_URL == ls.READ_RPC_URL and np_.CHAIN_ID == ls.CHAIN_ID


def test_send_target_ok_only_for_the_official_sequencer():
    assert_not_node_send_target(SEQ)  # no raise
    assert_not_node_send_target(SEQ, allow_host=NODE_HOST, node_http_url=NODE_HTTP, node_ws_url=NODE_WS)


@pytest.mark.parametrize("url", [NODE_HTTP, f"https://{NODE_HOST}", NODE_WS, "http://10.1.2.3", "https://192.168.1.1:8547", "https://172.16.0.5",
                                 "http://sequencer.mainnet.chain.robinhood.com",  # plain http even to the right host
                                 OFFICIAL, "https://evil.example.com", "https://sequencer.mainnet.chain.robinhood.com.evil.com", "", "not a url",
                                 "https://127.0.0.1"])
def test_a_node_a_private_ip_or_any_other_host_is_refused_as_send_target(url):
    with pytest.raises(NodeConfigError):
        assert_not_node_send_target(url)
    with pytest.raises(NodeConfigError):
        assert_not_node_send_target(url, allow_host=NODE_HOST, node_http_url=NODE_HTTP, node_ws_url=NODE_WS)


def test_each_send_target_check_fires_on_its_own():
    """Every guard is individually necessary: with a non-private, non-official stand-in host only ONE of them applies at a time."""
    h = "node.example.com"
    with pytest.raises(NodeConfigError, match="allow-host"):
        assert_not_node_send_target(f"https://{h}", allow_host=h)
    with pytest.raises(NodeConfigError, match="node URL host"):
        assert_not_node_send_target(f"https://{h}", node_http_url=f"http://{h}:8547")
    with pytest.raises(NodeConfigError, match="node URL host"):
        assert_not_node_send_target(f"https://{h}", node_ws_url=f"ws://{h}:8548")
    with pytest.raises(NodeConfigError, match="private IP"):
        assert_not_node_send_target(NODE_HTTP)
    with pytest.raises(NodeConfigError, match="official"):
        assert_not_node_send_target(f"https://{h}")
    with pytest.raises(NodeConfigError, match="official"):
        assert_not_node_send_target("http://sequencer.mainnet.chain.robinhood.com")


def test_is_send_method():
    for m in ("eth_sendRawTransaction", "eth_sendRawTransactionConditional", "eth_sendTransaction"):
        assert is_send_method(m)
    for m in ("eth_call", "eth_blockNumber", "eth_getTransactionReceipt", "eth_chainId", "", None, 5):
        assert not is_send_method(m)


def test_a_node_endpoint_validates_only_with_the_private_flag_and_never_otherwise():
    # without allow_rfc1918 the old rule holds: plain http / private IP are refused even when the host is allow-listed
    with pytest.raises(ls.SendRefused):
        ls.validate_endpoint(NODE_HTTP, frozenset({NODE_HOST}), "x")
    with pytest.raises(ls.SendRefused):
        ls.validate_endpoint(f"https://{NODE_HOST}:8547", frozenset({NODE_HOST}), "x")  # custom port: refused by the default rule
    assert ls.validate_endpoint(f"https://{NODE_HOST}", frozenset({NODE_HOST}), "x") == f"https://{NODE_HOST}"  # (unchanged https allow-list behaviour)
    # with it: exactly the allow-listed private host, http or https, normalised with the port
    assert ls.validate_endpoint(NODE_HTTP, frozenset({NODE_HOST}), "x", allow_rfc1918=True) == NODE_HTTP
    assert ls.validate_endpoint(f"https://{NODE_HOST}", frozenset({NODE_HOST}), "x", allow_rfc1918=True) == f"https://{NODE_HOST}:443"
    for bad in ("http://172.31.19.151:8547", "http://8.8.8.8:8547", f"ftp://{NODE_HOST}", f"http://u:p@{NODE_HOST}", f"{NODE_HTTP}/x", f"{NODE_HTTP}?a=1",
                f"{NODE_HTTP}#f", "http://", f"http://{NODE_HOST}:99999", f"http://{NODE_HOST}\n"):
        with pytest.raises(ls.SendRefused):
            ls.validate_endpoint(bad, frozenset({NODE_HOST}), "x", allow_rfc1918=True)
    # a PUBLIC host stays https-only / unreachable through the private carve-out, even when it is on the allow-list
    for pub in (OFFICIAL, "http://rpc.mainnet.chain.robinhood.com", SEQ, "http://8.8.8.8"):
        with pytest.raises(ls.SendRefused):
            ls.validate_endpoint(pub, frozenset({"rpc.mainnet.chain.robinhood.com", "sequencer.mainnet.chain.robinhood.com", "8.8.8.8"}), "x", allow_rfc1918=True)
    with pytest.raises(ls.SendRefused):
        ls.validate_endpoint("http://rpc.mainnet.chain.robinhood.com", ls.LIVE_ALLOWED_READ_HOSTS, "x")  # the default rule: https only
    assert ls.validate_endpoint(OFFICIAL, ls.LIVE_ALLOWED_READ_HOSTS, "x") == OFFICIAL  # ... and the default result is unchanged


class _Resp:
    status_code = 200

    @staticmethod
    def json() -> Dict[str, Any]:
        return {"jsonrpc": "2.0", "id": 1, "result": "0x1"}


class _Sess:
    def __init__(self) -> None:
        self.posts: List[str] = []

    def post(self, url, **kw):
        self.posts.append(url)
        return _Resp()

    def close(self) -> None:
        pass


def _transport(url, hosts, **kw):
    t = ls.HttpTransport(url, hosts, **kw)
    t._session = _Sess()  # type: ignore[assignment]
    return t


def test_a_node_transport_refuses_every_send_and_never_touches_the_wire():
    t = _transport(NODE_HTTP, frozenset({NODE_HOST}), allow_rfc1918=True)
    for m in ("eth_sendRawTransaction", "eth_sendRawTransactionConditional", "eth_sendTransaction"):
        with pytest.raises(ls.SendRefused, match="send target refused"):
            t.post({"jsonrpc": "2.0", "id": 1, "method": m, "params": ["0x00"]})
    assert t._session.posts == []  # type: ignore[attr-defined]
    # reads are fine on it
    assert t.post({"jsonrpc": "2.0", "id": 1, "method": "eth_blockNumber", "params": []}).http_status == 200
    assert t._session.posts == [NODE_HTTP]  # type: ignore[attr-defined]


def test_the_sequencer_transport_still_sends_and_a_read_host_transport_cannot():
    seq = _transport(SEQ, ls.LIVE_ALLOWED_SEQUENCER_HOSTS)
    assert seq.post({"jsonrpc": "2.0", "id": 1, "method": "eth_sendRawTransaction", "params": ["0x00"]}).http_status == 200
    assert seq._session.posts == [SEQ]  # type: ignore[attr-defined]
    rd = _transport(OFFICIAL, ls.LIVE_ALLOWED_READ_HOSTS)  # (the public read RPC is not a send target either)
    with pytest.raises(ls.SendRefused):
        rd.post({"jsonrpc": "2.0", "id": 1, "method": "eth_sendRawTransaction", "params": ["0x00"]})
    assert rd._session.posts == []  # type: ignore[attr-defined]


def test_the_submitter_config_cannot_name_a_node_as_the_sequencer(tmp_path):
    for url in (NODE_HTTP, f"https://{NODE_HOST}", f"https://{NODE_HOST}:8547", OFFICIAL, "https://evil.example.com"):
        with pytest.raises(ls.SendRefused):
            ls.SubmitterConfig(out_dir=str(tmp_path), mode="refuse", sequencer_url=url)


def test_assert_official_send_target_converts_to_send_refused():
    ls._assert_official_send_target(SEQ)
    for bad in (NODE_HTTP, f"https://{NODE_HOST}", "https://evil.example.com"):
        with pytest.raises(ls.SendRefused):
            ls._assert_official_send_target(bad)


def _live_node_runner(env, monkeypatch, node=None, **over):
    """A started LIVE runner in node mode (fake node = the read transport, FakeSend = the sequencer, a fake official RPC for the self-check)."""
    node = node or FakeNode(estimate=600_000)
    node.auto_receipt = True
    send = FakeSend(node)
    r = env.runner("live", node, send=send, stage="canary", max_orders=1, max_rpc_calls=500, out_dir=env.tmp / "live_out", env=None,
                   **{**NODE_KW, **over})
    r._official_startup_transport = FakeNode()
    return r, node, send


def test_live_node_mode_sends_only_to_the_sequencer_transport_and_a_node_sequencer_url_sends_nothing(env, monkeypatch):
    r, node, send = _live_node_runner(env, monkeypatch)
    r.startup()
    r.process_order(make_order(idx=1))
    assert r.m.sent == 1
    sent = [p for p in send.payloads if p.get("method") == "eth_sendRawTransaction"]
    assert len(sent) == 1
    assert "eth_sendRawTransaction" not in node.methods(), "a send must never reach the node's (read) transport"


def test_live_a_tampered_sequencer_url_naming_the_node_refuses_the_send(env, monkeypatch):
    r, node, send = _live_node_runner(env, monkeypatch)
    r.startup()
    sub = r.submitter._sub  # the LiveSubmitter inside the adapter
    object.__setattr__(sub.cfg, "sequencer_url", NODE_HTTP)  # what a mutated / bypassed config would look like
    r.process_order(make_order(idx=2))
    assert r.m.sent == 0
    assert not [p for p in send.payloads if p.get("method", "").startswith("eth_send")], "NOTHING may go out when the send target is the node"
    assert "eth_sendRawTransaction" not in node.methods()


# ===================================================================================================================
# 3. runner config + every read transport is the node
# ===================================================================================================================
def _cfg(env, mode="refuse", **over):
    return env.cfg(mode, **over)


@pytest.mark.parametrize("over,needle", [
    (dict(node_read_http=NODE_HTTP), "together"),
    (dict(node_read_ws=NODE_WS), "together"),
    (dict(node_read_allow_host=NODE_HOST), "requires"),
    (dict(node_read_http=NODE_HTTP, node_read_ws=NODE_WS), "required"),
    (dict(node_read_http="http://8.8.8.8:8547", node_read_ws="ws://8.8.8.8:8548", node_read_allow_host="8.8.8.8"), "RFC1918"),
    (dict(node_read_http=NODE_HTTP, node_read_ws=NODE_WS, node_read_allow_host="172.31.19.151"), "match"),
    (dict(node_read_http=f"http://{NODE_HOST}:8547/x", node_read_ws=NODE_WS, node_read_allow_host=NODE_HOST), "path"),
    (dict(sequencer_url=NODE_HTTP, **NODE_KW), "sequencer"),  # (a send target on the node is refused at config time, never mind the submitter's own check)
    (dict(sequencer_url=f"https://{NODE_HOST}", **NODE_KW), "sequencer send target"),
    (dict(ru_limit_mode="off"), "requires the node"),
    (dict(ru_limit_mode="bogus"), "ru-limit-mode"),
    (dict(node_max_lag_blocks=-1), "node-max-lag-blocks"),
    (dict(node_max_lag_blocks=True), "node-max-lag-blocks"),
    (dict(node_read_http=NODE_HTTP, node_read_ws=NODE_WS, node_read_allow_host=NODE_HOST, fast_read_endpoint_env="X"), "ONE read channel"),
])
def test_runner_config_refuses_bad_node_settings(env, over, needle):
    with pytest.raises(lr.ConfigError, match=needle):
        lr.validate_config(_cfg(env, **over))


def test_runner_config_accepts_node_mode_and_ru_off_only_with_it(env):
    lr.validate_config(_cfg(env, **NODE_KW))
    lr.validate_config(_cfg(env, ru_limit_mode="off", **NODE_KW))
    lr.validate_config(_cfg(env, ru_limit_mode="chainstack", node_max_lag_blocks=0, **NODE_KW))


def test_defaults_are_off():
    f = {x.name: x.default for x in dataclasses.fields(lr.RunnerConfig)}
    assert (f["node_read_http"], f["node_read_ws"], f["node_read_allow_host"], f["ru_limit_mode"], f["node_max_lag_blocks"]) == (None, None, None, "chainstack", 3)
    p = E.build_engine_parser()
    a = p.parse_args(["--registry-file", "/x", "--liquidity-state-file", "/y", "--out", "/z", "--cu-budget", "1", "--max-runtime-seconds", "1",
                      "--tax-cache", "/t", "--mode", "refuse"])
    assert (a.node_read_http, a.node_read_ws, a.node_read_allow_host, a.ru_limit_mode, a.node_max_lag_blocks, a.ru_budget_per_hour) == (None, None, None, "chainstack", 3, 80000)
    cfg = lr.config_from_args(a)
    assert (cfg.node_read_http, cfg.node_read_ws, cfg.node_read_allow_host, cfg.ru_limit_mode, cfg.node_max_lag_blocks) == (None, None, None, "chainstack", 3)


def test_engine_cli_carries_the_new_switches():
    p = E.build_engine_parser()
    a = p.parse_args(["--registry-file", "/x", "--liquidity-state-file", "/y", "--out", "/z", "--cu-budget", "1", "--max-runtime-seconds", "1",
                      "--tax-cache", "/t", "--mode", "refuse", "--node-read-http", NODE_HTTP, "--node-read-ws", NODE_WS,
                      "--node-read-allow-host", NODE_HOST, "--ru-limit-mode", "off", "--node-max-lag-blocks", "5"])
    c = lr.config_from_args(a)
    assert (c.node_read_http, c.node_read_ws, c.node_read_allow_host, c.ru_limit_mode, c.node_max_lag_blocks) == (NODE_HTTP, NODE_WS, NODE_HOST, "off", 5)
    with pytest.raises(SystemExit):
        p.parse_args(["--registry-file", "/x", "--liquidity-state-file", "/y", "--out", "/z", "--cu-budget", "1", "--max-runtime-seconds", "1",
                      "--tax-cache", "/t", "--mode", "refuse", "--ru-limit-mode", "bogus"])


class _RecT(ls.HttpTransport):
    """An HttpTransport that records its (normalised) URL and can never reach a network."""
    made: List[str] = []

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        _RecT.made.append(self.url)

    def post(self, payload, timeout=None):  # noqa: ARG002
        raise AssertionError("no network in tests")


def test_every_read_transport_of_a_node_mode_runner_is_the_node(env, monkeypatch):
    """The read, sync-gas, balance, head-anchor and gas-price transports are all built on the node; the public RPC / Chainstack is never opened."""
    monkeypatch.setattr(ls, "HttpTransport", _RecT)
    _RecT.made = []
    r = lr.LiveRunner(_cfg(env, "refuse", **NODE_KW), send_transport=FakeSend(FakeNode()), clock=env.clock)
    r._make_balance_cache(None)
    r._make_head_anchor_refresher(None)
    r._make_gas_price_cache(None)
    assert _RecT.made and set(_RecT.made) == {NODE_HTTP}, _RecT.made


def test_a_default_runner_still_reads_the_public_rpc_only(env, monkeypatch):
    monkeypatch.setattr(ls, "HttpTransport", _RecT)
    _RecT.made = []
    r = lr.LiveRunner(_cfg(env, "refuse"), send_transport=FakeSend(FakeNode()), clock=env.clock)
    r._make_balance_cache(None)
    r._make_head_anchor_refresher(None)
    r._make_gas_price_cache(None)
    assert _RecT.made and set(_RecT.made) == {OFFICIAL}, _RecT.made


def test_node_mode_reads_go_to_the_injected_node_transport_and_none_to_the_official_rpc(env):
    node = FakeNode(estimate=600_000)
    off = FakeNode()
    send = FakeSend(node)
    r = env.runner("refuse", node, send=send, **NODE_KW)
    r._official_startup_transport = off
    r.startup()
    r.process_order(make_order(idx=1))
    assert node.calls and not any(m.startswith("eth_send") for m in node.methods())
    assert off.methods() == ["eth_blockNumber"], "the official RPC is asked ONE thing: its head (the startup lag check)"
    assert not [p for p in send.payloads if p.get("method", "").startswith("eth_send")]  # refuse mode: nothing is sent at all


# ===================================================================================================================
# 4. startup self-check
# ===================================================================================================================
class _R:
    """A reader double for check_node_startup: call(method, params) -> scripted result."""

    def __init__(self, **res: Any) -> None:
        self.res, self.calls = res, []

    def call(self, method: str, params: list) -> Any:
        self.calls.append(method)
        v = self.res[method]
        if isinstance(v, Exception):
            raise v
        return v


def test_check_node_startup_ok_and_boundaries():
    n = _R(eth_chainId="0x1237", eth_blockNumber=hex(1000))
    assert check_node_startup(n, _R(eth_blockNumber=hex(1003)), max_lag_blocks=3) == (1000, 1003)  # lag == max: fine
    assert check_node_startup(_R(eth_chainId="0x1237", eth_blockNumber=hex(1005)), _R(eth_blockNumber=hex(1000)), max_lag_blocks=3) == (1005, 1000)  # ahead
    assert n.calls == ["eth_chainId", "eth_blockNumber"]
    assert check_node_startup(_R(eth_chainId=4663, eth_blockNumber=1000), _R(eth_blockNumber=1000), max_lag_blocks=0) == (1000, 1000)


def test_check_node_startup_refuses_a_wrong_chain_id():
    for cid in ("0x1", "0x1238", "0x0", hex(4662)):
        with pytest.raises(NodeStartupCheckFailed, match="chainId mismatch"):
            check_node_startup(_R(eth_chainId=cid, eth_blockNumber=hex(1)), _R(eth_blockNumber=hex(1)))


def test_check_node_startup_refuses_a_lagging_node():
    with pytest.raises(NodeStartupCheckFailed, match="lagging"):
        check_node_startup(_R(eth_chainId="0x1237", eth_blockNumber=hex(1000)), _R(eth_blockNumber=hex(1004)), max_lag_blocks=3)
    with pytest.raises(NodeStartupCheckFailed, match="lagging"):
        check_node_startup(_R(eth_chainId="0x1237", eth_blockNumber=hex(1000)), _R(eth_blockNumber=hex(1001)), max_lag_blocks=0)
    assert check_node_startup(_R(eth_chainId="0x1237", eth_blockNumber=hex(1000)), _R(eth_blockNumber=hex(1004)), max_lag_blocks=4)[0] == 1000


def test_check_node_startup_refuses_garbage():
    for kw in (dict(eth_chainId="zz", eth_blockNumber="0x1"), dict(eth_chainId=None, eth_blockNumber="0x1"), dict(eth_chainId="0x1237", eth_blockNumber="nope"),
               dict(eth_chainId="0x1237", eth_blockNumber=None)):
        with pytest.raises(NodeStartupCheckFailed):
            check_node_startup(_R(**kw), _R(eth_blockNumber="0x1"))
    with pytest.raises(NodeStartupCheckFailed, match="official"):
        check_node_startup(_R(eth_chainId="0x1237", eth_blockNumber="0x1"), _R(eth_blockNumber="bad"))


_N = [0]


def _startup(env, node, official, **over):
    _N[0] += 1  # (one out dir / submitter state lock per runner)
    r = env.runner("refuse", node, send=FakeSend(node), out_dir=env.tmp / f"out_{_N[0]}", **{**NODE_KW, **over})
    r._official_startup_transport = official
    r.startup()
    return r


def test_startup_passes_when_the_node_is_in_sync(env):
    r = _startup(env, FakeNode(block=L2_HEAD), FakeNode(block=L2_HEAD + 3))
    c = [x for x in r.startup_checks if x["check"] == "node_startup_sync"]
    assert len(c) == 1 and c[0]["ok"] and f"node_block={L2_HEAD}" in c[0]["detail"] and f"official_block={L2_HEAD + 3}" in c[0]["detail"]


def test_startup_is_refused_when_the_node_lags_the_official_rpc(env):
    with pytest.raises(lr.StartupCheckFailed, match="node_startup_sync.*lagging"):
        _startup(env, FakeNode(block=L2_HEAD), FakeNode(block=L2_HEAD + 4))
    # --node-max-lag-blocks is honoured both ways
    _startup(env, FakeNode(block=L2_HEAD), FakeNode(block=L2_HEAD + 9), node_max_lag_blocks=9)
    with pytest.raises(lr.StartupCheckFailed, match="node_startup_sync"):
        _startup(env, FakeNode(block=L2_HEAD), FakeNode(block=L2_HEAD + 1), node_max_lag_blocks=0)


def test_startup_is_refused_when_the_node_is_on_another_chain(env):
    n = FakeNode()
    n.chain_id = 1
    with pytest.raises(lr.StartupCheckFailed, match="chain_id"):
        _startup(env, n, FakeNode())


def test_startup_is_refused_when_the_official_rpc_cannot_be_read(env):
    class Down:
        def post(self, payload, timeout=None):
            return ls.TransportResult(None, None, "ConnectionError")

    with pytest.raises(lr.StartupCheckFailed, match="node_startup_sync.*failed"):
        _startup(env, FakeNode(), Down())


def test_a_default_startup_does_not_ask_the_official_rpc(env):
    node = FakeNode()
    r = env.runner("refuse", node, send=FakeSend(node))
    off = FakeNode()
    r._official_startup_transport = off
    r.startup()
    assert off.calls == [] and not [c for c in r.startup_checks if c["check"] == "node_startup_sync"]


# ===================================================================================================================
# 5. the shadow session: provider config + RU limit
# ===================================================================================================================
def _session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **extra: Any):
    """run_session with fakes (the pattern of test_persistence_filter): returns (ret, captured)."""
    import tools.shadow.runner as runner_mod

    reg, liq, sec, out = tmp_path / "reg.json", tmp_path / "liq.json", tmp_path / "sec.json", tmp_path / "out.jsonl"
    for f in (reg, liq, sec):
        f.write_text("{}", encoding="utf-8")
    argv = ["--registry-file", str(reg), "--liquidity-state-file", str(liq), "--out", str(out), "--secrets-file", str(sec),
            "--max-runtime-seconds", "1", "--cu-budget", "1", "--eth-price-usd", "2700.0", "--block-clock", "newheads"]
    args = runner_mod.build_parser().parse_args(argv)
    for k, v in extra.items():  # the engine-only attributes (the engine parser declares them; the plain shadow parser does not)
        setattr(args, k, v)
    cap: Dict[str, Any] = {"loaded": 0, "clients": [], "feeds": [], "pipeline": None}

    monkeypatch.setattr(runner_mod, "build_runtime_watchlist", lambda *a, **kw: ({}, {"after_prune": {"pricing_ref_pools": 1}}))
    monkeypatch.setattr(runner_mod, "load_v2_fee_table", lambda *a, **kw: {})
    monkeypatch.setattr(runner_mod, "load_default_gas_estimate", lambda *a, **kw: (150000, "default"))

    def fake_load(*a, **kw):
        cap["loaded"] += 1
        return SimpleNamespace(http_url="https://chainstack.invalid/KEY", ws_url="wss://chainstack.invalid/KEY")

    monkeypatch.setattr(runner_mod, "load_provider_config", fake_load)

    class FakeClient:
        request_count = 0

        def __init__(self, cfg, *a, **kw):
            cap["clients"].append(cfg)

        def stats(self):
            return {}

    class FakeFeed:
        message_counts: Dict[str, int] = {}

        def __init__(self, *a, **kw):
            cap["feeds"].append(kw)

        async def run_forever(self, max_runtime_seconds=None):
            pass

        def is_alive(self):
            return True

        def stats(self):
            return {}

        def health(self):
            return FeedHealth(healthy=True, has_unresolved_data_gap=False)

    monkeypatch.setattr(runner_mod, "JsonRpcHttpClient", FakeClient)
    monkeypatch.setattr(runner_mod, "WsFeedRunner", FakeFeed)

    def on_started(pipeline, loop):
        cap["pipeline"] = pipeline
        cap["budget_per_hour"] = pipeline.config.ru_budget_per_hour
        cap["ru_budget"] = pipeline.ru_budget
        pipeline._record_ru("eth_call", n=3)
        cap["counted"] = dict(pipeline.ru_meter.cumulative_counts)
        cap["tokens"] = None if pipeline.ru_budget is None else pipeline.ru_budget.tokens

    ret = runner_mod.run_session(args, hooks=runner_mod.SessionHooks(on_started=on_started))
    return ret, cap


def test_session_default_loads_the_secrets_provider_and_keeps_the_ru_budget(tmp_path, monkeypatch):
    ret, cap = _session(tmp_path, monkeypatch)
    assert ret == 0 and cap["loaded"] == 1
    assert cap["clients"][0].ws_url == "wss://chainstack.invalid/KEY"
    assert cap["budget_per_hour"] == 80000 and cap["ru_budget"] is not None and cap["counted"] == {"eth_call": 3}
    assert cap["tokens"] < 80000


def test_session_node_mode_uses_the_node_for_http_and_ws_and_never_loads_chainstack(tmp_path, monkeypatch):
    ret, cap = _session(tmp_path, monkeypatch, **NODE_KW)
    assert ret == 0
    assert cap["loaded"] == 0, "Chainstack's provider config (env / --secrets-file) must not even be read in node mode"
    assert [(c.http_url, c.ws_url) for c in cap["clients"]] == [(NODE_HTTP, NODE_WS)]
    assert [f["ws_url"] for f in cap["feeds"]] == [NODE_WS]
    assert cap["budget_per_hour"] == 80000  # ru_limit_mode defaults to chainstack even in node mode: the ladder is still on


def test_session_ru_limit_off_still_counts_but_never_limits(tmp_path, monkeypatch):
    ret, cap = _session(tmp_path, monkeypatch, ru_limit_mode="off", **NODE_KW)
    assert ret == 0
    assert cap["budget_per_hour"] is None and cap["ru_budget"] is None and cap["tokens"] is None
    assert cap["counted"] == {"eth_call": 3}, "RU is still metered with the limiter off"
    assert cap["pipeline"]._ru_degrade_level == 0


def test_session_ru_off_cannot_be_used_on_chainstack(tmp_path, monkeypatch, capsys):
    with pytest.raises(SystemExit) as ei:
        _session(tmp_path, monkeypatch, ru_limit_mode="off")
    assert ei.value.code == 1 and "ru-limit-mode off requires" in capsys.readouterr().err


@pytest.mark.parametrize("extra", [
    dict(node_read_http="http://8.8.8.8:8547", node_read_ws="ws://8.8.8.8:8548", node_read_allow_host="8.8.8.8"),
    dict(node_read_http=NODE_HTTP, node_read_ws=NODE_WS, node_read_allow_host="172.31.19.151"),
    dict(node_read_http=NODE_HTTP, node_read_ws=None, node_read_allow_host=NODE_HOST),
    dict(node_read_http=None, node_read_ws=None, node_read_allow_host=NODE_HOST),
])
def test_session_refuses_a_bad_node_config_before_connecting_anything(tmp_path, monkeypatch, extra, capsys):
    with pytest.raises(SystemExit) as ei:
        _session(tmp_path, monkeypatch, **extra)
    assert ei.value.code == 1 and "node read endpoints" in capsys.readouterr().err


def test_node_provider_config_validates_a_second_time():
    from tools.shadow.provider import node_provider_config
    cfg = node_provider_config(NODE_HTTP, NODE_WS, NODE_HOST)
    assert (cfg.http_url, cfg.ws_url) == (NODE_HTTP, NODE_WS)
    for bad in [("http://8.8.8.8", "ws://8.8.8.8", "8.8.8.8"), (NODE_HTTP, None, NODE_HOST), (None, None, None), (NODE_HTTP, NODE_WS, "10.0.0.1")]:
        with pytest.raises(RuntimeError):
            node_provider_config(*bad)


# ===================================================================================================================
# 6. fail closed while the node's logs WS is not healthy
# ===================================================================================================================
class HealthPipe:
    """The engine's view of the shadow pipeline in node mode: current_feed_head() + _feed_health()."""

    def __init__(self, health: Any = FeedHealth(healthy=True, has_unresolved_data_gap=False), head: int = L2_HEAD) -> None:
        self.health, self.head = health, head

    def current_feed_head(self):
        return self.head

    def _feed_health(self):
        if isinstance(self.health, Exception):
            raise self.health
        return self.health


def _node_engine(ee, pipe, **over):
    node = ee.node
    eng = E.Engine(ee.parse("refuse", **{**NODE_KW, **over}), clock=ee.env.clock, read_transport=node, send_transport=ee.send,
                   balance_transport=ee.bnode, official_startup_transport=FakeNode())
    eng._pipeline = pipe
    ee.engines.append(eng)
    eng.runner.startup()
    return eng


@pytest.mark.parametrize("health", [
    FeedHealth(healthy=False, has_unresolved_data_gap=False),   # WS disconnected / reconnecting / gap-filling
    FeedHealth(healthy=False, has_unresolved_data_gap=True),
    FeedHealth(healthy=True, has_unresolved_data_gap=True),     # connected again but a backfill failed
    None,                                                       # no answer
    RuntimeError("boom"),                                       # the check itself failed
])
def test_node_mode_drops_orders_while_the_node_feed_is_not_healthy(ee, health):
    eng = _node_engine(ee, HealthPipe(health))
    n0 = len(ee.node.calls)
    run_one(eng, mk_order(1))
    assert eng.node_feed_unhealthy_drops == 1 and eng.dispatched == 0
    assert read_jsonl(eng.runner.out_dir / "runner_orders.jsonl") == [] and eng.runner.m.orders_seen == 0
    assert len(ee.node.calls) == n0, "an unhealthy feed order must not even cost a read"
    assert not [p for p in ee.send.payloads if p.get("method", "").startswith("eth_send")]
    ev = read_jsonl(eng.runner.out_dir / "runner_events.jsonl")
    assert [e["kind"] for e in ev if e["kind"] == "node_feed_unhealthy_drop"] == ["node_feed_unhealthy_drop"]
    assert eng.summary()["engine"]["node_provider"]["feed_unhealthy_drops"] == 1


def test_node_mode_drops_orders_without_any_pipeline(ee):
    eng = _node_engine(ee, None)
    eng._pipeline = None
    run_one(eng, mk_order(1))
    assert eng.node_feed_unhealthy_drops == 1 and eng.dispatched == 0


def test_node_mode_processes_orders_while_the_feed_is_healthy_and_stops_again_when_it_drops(ee):
    pipe = HealthPipe()
    eng = _node_engine(ee, pipe)
    run_one(eng, mk_order(1))
    assert eng.dispatched == 1 and eng.node_feed_unhealthy_drops == 0 and eng.runner.m.orders_seen == 1
    pipe.health = FeedHealth(healthy=False, has_unresolved_data_gap=False)  # the WS went away
    run_one(eng, mk_order(2))
    assert eng.dispatched == 1 and eng.node_feed_unhealthy_drops == 1 and eng.runner.m.orders_seen == 1
    pipe.health = FeedHealth(healthy=True, has_unresolved_data_gap=False)  # reconnected + backfilled
    run_one(eng, mk_order(3))
    assert eng.dispatched == 2 and eng.runner.m.orders_seen == 2


def test_node_mode_follows_the_real_feed_controller(ee):
    """The real FeedController states: connected + no gap = healthy; a disconnect or an open gap = dropped."""
    ctl = FeedController()
    pipe = HealthPipe()
    pipe._feed_health = ctl.health  # type: ignore[method-assign]
    eng = _node_engine(ee, pipe)
    run_one(eng, mk_order(1))
    assert eng.dispatched == 0 and eng.node_feed_unhealthy_drops == 1, "the controller starts RECONNECTING: not healthy before the first connect"
    ctl.on_ws_connected()
    run_one(eng, mk_order(2))
    assert eng.dispatched == 1
    ctl.on_ws_disconnected()
    run_one(eng, mk_order(3))
    assert eng.dispatched == 1 and eng.node_feed_unhealthy_drops == 2
    ctl.on_ws_connected()
    ctl.has_unresolved_data_gap = True
    run_one(eng, mk_order(4))
    assert eng.dispatched == 1 and eng.node_feed_unhealthy_drops == 3


def test_default_engine_does_not_gate_on_the_feed_health(ee):
    """Without --node-read-http nothing changes: an engine whose pipeline reports an unhealthy feed still processes (the pre-node behaviour)."""
    eng = ee.started("refuse")
    eng._pipeline = HealthPipe(FeedHealth(healthy=False, has_unresolved_data_gap=True))
    run_one(eng, mk_order(1))
    assert eng.dispatched == 1 and eng.node_feed_unhealthy_drops == 0 and "node_provider" not in eng.summary()["engine"]


def test_engine_summary_names_the_node_provider_only_in_node_mode(ee):
    eng = _node_engine(ee, HealthPipe(), ru_limit_mode="off")
    np_s = eng.summary()["engine"]["node_provider"]
    assert np_s == {"read_http": NODE_HTTP, "read_ws": NODE_WS, "ru_limit_mode": "off", "feed_unhealthy_drops": 0}
    json.dumps(eng.summary())


# ===================================================================================================================
# 7. the shadow provider / sources never gained a send path
# ===================================================================================================================
def test_shadow_package_still_has_no_signing_or_send_source():
    from tools.shadow.safety import assert_no_signing_source
    assert_no_signing_source(Path(__file__).resolve().parent.parent / "shadow")


def test_node_provider_module_is_stdlib_only_and_does_no_io():
    src = (Path(np_.__file__)).read_text()
    for token in ("import requests", "import socket", "urllib.request", "os.environ", "open("):
        assert token not in src, token
