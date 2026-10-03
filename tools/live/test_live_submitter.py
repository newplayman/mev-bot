"""R20-LIVE-SIGN: offline tests for tools/live/live_submitter.py.

No network: socket.connect and requests' HTTP adapter are patched to fail, and every transport used here is an
in-memory fake (except the HttpTransport tests, which patch requests.Session.post). NOTE: the live path is
exercised ONLY against those fakes (that is how the key checks, charge-then-send ordering and failure handling
are tested); nothing here can reach a real endpoint. Live mode only accepts the real clock and the real
os.environ, so tests patch ``time.time/monotonic/sleep`` (see sim_time) and use monkeypatch.setenv."""
from __future__ import annotations

import argparse
import ast
import errno
import json
import os
import signal
import socket
import stat
import threading
from pathlib import Path
from typing import Any, Dict, Optional

import pytest
import requests
from eth_account import Account
from eth_utils import keccak

from tools.live import live_submitter as ls
from tools.live.executor_signer import SignRefused
from tools.live.governor import Governor, GovernorConfig
from tools.live._live_test_support import (  # noqa: F401  (sim_time is a fixture)
    BLOCK, EXECUTOR, MAX_AMOUNT, NOW, SIGN_KW, USDG, WETH, FakeOrder, FakeRead, FakeSend, calldata, make_signer, sim_time,
)

ROOT = Path(__file__).resolve().parent.parent.parent
WORST = SIGN_KW["gas_limit"] * SIGN_KW["max_fee_per_gas"]  # 1.5e14 wei


@pytest.fixture(autouse=True)
def _no_network(monkeypatch, sim_time):
    def boom(*a, **k):
        raise AssertionError("network access attempted in an offline test")

    monkeypatch.setattr(socket.socket, "connect", boom)
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", boom)


def make_gov(tmp_path: Path, live: bool = True, per_trade: int = 10**15, per_day: int = 10**16, env_flag: Optional[bool] = None,
             config_flag: Optional[bool] = None) -> Governor:
    cfg = GovernorConfig(
        live_trading_env_flag=live if env_flag is None else env_flag,
        live_trading_config_flag=live if config_flag is None else config_flag,
        max_borrow_wei_per_trade_by_asset={USDG: 100 * 10**6},
        max_gas_wei_per_trade=per_trade,
        max_gas_wei_per_day=per_day,
        max_loss_usd_per_day=20.0,
        max_consecutive_failures=3,
        total_stop_loss_usd=50.0,
        kill_switch_file=tmp_path / "GOV_KILL",
        audit_log_path=tmp_path / "gov_audit.jsonl",
        state_file=tmp_path / "gov_state.json",
    )
    return Governor(cfg)


def sub(tmp_path: Path, name: str) -> Path:
    d = tmp_path / name
    d.mkdir(mode=0o700)
    return d


class Rig:
    """One submitter wired to fakes. Live rigs use the real clock (time patched by sim_time) and os.environ
    (set through monkeypatch), exactly as production would."""

    def __init__(self, tmp_path: Path, monkeypatch, mode: str = "live", env: Optional[Dict[str, str]] = None, cli: bool = True,
                 gov: Any = "default", send: Optional[FakeSend] = None, read: Optional[FakeRead] = None,
                 max_spend: int = ls.DEFAULT_MAX_SPEND_WEI, out: str = "out", signer: Any = None,
                 armed_env: Optional[str] = "1", live_trading_env: Optional[str] = "1", **cfg_kw: Any) -> None:
        self.tmp, self.mp = tmp_path, monkeypatch
        self.kill = tmp_path / "LIVE_STOP"
        self.state_file = str(tmp_path / "st" / "state.json")
        self.send = send if send is not None else FakeSend()
        self.read = read if read is not None else FakeRead()
        self.gov = make_gov(tmp_path) if gov == "default" else gov
        self.signer = signer or make_signer()
        self.read.address = self.signer.address
        self.cfg = ls.SubmitterConfig(
            out_dir=str(tmp_path / out), mode=mode, i_understand_this_sends_real_transactions=cli,
            kill_file=str(self.kill), max_spend_wei=max_spend, state_file=self.state_file, **cfg_kw,
        )
        for name, val in (("RH_LIVE_ARMED", armed_env), ("LIVE_TRADING", live_trading_env)):
            if val is None:
                monkeypatch.delenv(name, raising=False)
            else:
                monkeypatch.setenv(name, val)
        self.sub = ls.LiveSubmitter(
            self.cfg, self.signer, governor=self.gov, send_transport=self.send, read_transport=self.read,
            env=(None if mode == "live" else ({} if env is None else env)),
        )

    def submit(self, data: Optional[str] = None, order: Any = "default", order_id: str = "o1", **over: Any):
        kw: Dict[str, Any] = dict(SIGN_KW)
        kw.pop("current_block")
        kw.pop("now")
        kw.update(over)
        return self.sub.submit(
            data if data is not None else calldata(), order_id=order_id, order=FakeOrder() if order == "default" else order, **kw
        )

    def state(self) -> Dict[str, Any]:
        return json.loads(Path(self.state_file).read_text())

    def another(self, **kw: Any) -> ls.LiveSubmitter:
        """A second submitter on the SAME config/state (the first one must be closed, or the lock refuses)."""
        return ls.LiveSubmitter(self.cfg, self.signer, governor=self.gov, send_transport=kw.pop("send", FakeSend()),
                                read_transport=kw.pop("read", FakeRead(address=self.signer.address)), env=None, **kw)


def assert_nothing_charged(r: Rig) -> None:
    assert r.send.payloads == []
    assert r.sub.spent_upper == 0 and r.sub.in_flight is None and r.sub.n_sent == 0
    if r.gov is not None:
        assert r.gov.state.pending_orders == {} and r.gov.state.daily_gas_wei_reserved == 0
    if r.cfg.mode == "live":
        st = r.state()
        assert st["spent_upper_wei"] == 0 and st["in_flight"] is None and st["seen_order_ids"] == []
    else:
        assert not os.path.exists(r.state_file)


# ---------------------------------------------------------------------------
# structure: single broadcast exit
# ---------------------------------------------------------------------------
def test_broadcast_method_names_only_inside__send_raw():
    path = ROOT / "tools" / "live" / "live_submitter.py"
    src = path.read_text()
    tree = ast.parse(src)
    targets = {"eth_sendRawTransaction", "eth_sendRawTransactionConditional"}
    hits = []

    def walk(node: ast.AST, fn: Optional[str]) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            fn = node.name
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in targets:
            hits.append(fn or "<module>")
        for c in ast.iter_child_nodes(node):
            walk(c, fn)

    walk(tree, None)
    assert sorted(hits) == ["_send_raw", "_send_raw"]
    # raw text (docstrings and comments included): every occurrence lies within _send_raw's own line range
    fn_node = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "_send_raw")
    for i, line in enumerate(src.splitlines(), 1):
        if "eth_sendRawTransaction" in line:
            assert fn_node.lineno <= i <= fn_node.end_lineno, f"broadcast literal outside _send_raw at line {i}"
    for banned in ("eth_sendTransaction", "eth_sign", "personal_sign", "os.environ.get(\"PRIVATE", "argv_key"):
        assert banned not in src
    for other in ("executor_signer.py", "arbplan_decode.py", "signer.py", "submitter.py", "arbplan.py", "governor.py"):
        assert "eth_sendRawTransaction" not in (ROOT / "tools" / "live" / other).read_text()


def test_send_transport_only_touched_in_init_and_send_raw():
    src = (ROOT / "tools" / "live" / "live_submitter.py").read_text()
    tree = ast.parse(src)
    users = set()

    def walk(node: ast.AST, fn: Optional[str]) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            fn = node.name
        if isinstance(node, ast.Attribute) and node.attr == "_send_transport":
            users.add(fn)
        elif isinstance(node, ast.Constant) and node.value == "_send_transport":
            users.add(fn)
        elif isinstance(node, ast.Name) and node.id == "_send_transport":
            users.add(fn)
        for c in ast.iter_child_nodes(node):
            walk(c, fn)

    walk(tree, None)
    assert users == {"__init__", "_send_raw", "_send_keepalive_ping"}

    ping_fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "_send_keepalive_ping")
    methods_in_ping = set()
    for n in ast.walk(ping_fn):
        if isinstance(n, ast.Constant) and isinstance(n.value, str):
            if n.value.startswith("eth_"):
                methods_in_ping.add(n.value)
    assert methods_in_ping == {"eth_chainId"}, f"Unexpected RPC methods in _send_keepalive_ping: {methods_in_ping}"


def test_reader_allowlist_and_refusals():
    assert ls.READ_ONLY_METHODS >= {
        "eth_call", "eth_estimateGas", "eth_getTransactionReceipt", "eth_getTransactionCount", "eth_blockNumber", "eth_getBalance",
        "eth_getCode",  # R20-LIVE-RUN: executor runtime-code self-check
    }
    assert not {"eth_sendRawTransaction", "eth_sendRawTransactionConditional", "eth_sendTransaction"} & ls.READ_ONLY_METHODS

    class Permissive:  # would happily answer ANY method: only the Reader's own allow-list can refuse
        def __init__(self):
            self.methods = []

        def post(self, payload):
            self.methods.append(payload["method"])
            return ls.TransportResult(200, {"jsonrpc": "2.0", "id": payload["id"], "result": "0x1"}, None)

    perm = Permissive()
    pr = ls.Reader(perm)
    for m in ("eth_sendRawTransaction", "eth_sendRawTransactionConditional", "eth_sendTransaction", "eth_sign", "personal_sign",
              "debug_traceCall", "eth_getLogs", "eth_accounts"):
        with pytest.raises(ls.RpcError):
            pr.call(m, [])
    assert perm.methods == []  # refused before reaching the transport
    for m in sorted(ls.READ_ONLY_METHODS):
        assert pr.call(m, []) == "0x1"


def test_reader_requires_http_200_and_matching_jsonrpc_id():
    def reader(status=200, body=None, error=None):
        class T:
            def post(self, payload):
                b = {"jsonrpc": "2.0", "id": payload["id"], "result": "0x1"} if body is None else body(payload)
                return ls.TransportResult(status, b, error)

        return ls.Reader(T())

    assert reader().call("eth_blockNumber") == "0x1"
    for st in (201, 204, 302, 400, 500):
        with pytest.raises(ls.RpcError, match="http status"):
            reader(status=st).call("eth_blockNumber")
    with pytest.raises(ls.RpcError, match="mismatch"):
        reader(body=lambda p: {"jsonrpc": "2.0", "id": p["id"] + 1, "result": "0x1"}).call("eth_blockNumber")
    with pytest.raises(ls.RpcError, match="mismatch"):
        reader(body=lambda p: {"jsonrpc": "2.0", "result": "0x1"}).call("eth_blockNumber")
    with pytest.raises(ls.RpcError, match="mismatch"):
        reader(body=lambda p: {"jsonrpc": "1.0", "id": p["id"], "result": "0x1"}).call("eth_blockNumber")
    with pytest.raises(ls.RpcError):
        reader(error="ConnectTimeout").call("eth_blockNumber")


def test_reader_surfaces_json_rpc_error_objects():
    class T:
        def __init__(self, body):
            self.body = body

        def post(self, payload):
            return ls.TransportResult(200, {"jsonrpc": "2.0", "id": payload["id"], **self.body}, None)

    with pytest.raises(ls.RpcError, match="boom") as ei:
        ls.Reader(T({"error": {"code": -32000, "message": "boom"}})).call("eth_blockNumber")
    assert ei.value.code == -32000 and ei.value.kind == "rpc" and ei.value.data is None
    assert ls.Reader(T({"result": None})).call("eth_blockNumber") is None  # a null result is not an error
    # R20-LIVE-RUN: the revert payload travels with the error (bounded string only)
    with pytest.raises(ls.RpcError) as e2:
        ls.Reader(T({"error": {"code": 3, "message": "execution reverted", "data": "0x08c379a0"}})).call("eth_call", [{}, "latest"])
    assert e2.value.data == "0x08c379a0" and e2.value.code == 3 and e2.value.kind == "rpc"
    for bad in ({"x": 1}, 5, ["0x"], "0x" + "ab" * 3000):
        with pytest.raises(ls.RpcError) as e3:
            ls.Reader(T({"error": {"code": 3, "message": "m", "data": bad}})).call("eth_call", [{}, "latest"])
        assert e3.value.data is None
    assert ls.RpcError("m").data is None and ls.RpcError("m", 1, "rpc", "0x01").data == "0x01"


# ---------------------------------------------------------------------------
# endpoints / config
# ---------------------------------------------------------------------------
BAD_URLS = [
    "http://sequencer.mainnet.chain.robinhood.com",
    "https://sequencer.mainnet.chain.robinhood.com.evil.com",
    "https://evil.com@sequencer.mainnet.chain.robinhood.com",
    "https://sequencer.mainnet.chain.robinhood.com@evil.com",
    "https://sequencer.mainnet.chain.robinhood.com:8443",
    "https://example.com",
    "https://sequencer.mainnet.chain.robinhood.com/x?k=v",
    "https://sequencer.mainnet.chain.robinhood.com?",
    "https://sequencer.mainnet.chain.robinhood.com#",
    "https://sequencer.mainnet.chain.robinhood.com\t",
    "https://sequencer.mainnet.chain.robinhood.com\n/",
    "https://\tsequencer.mainnet.chain.robinhood.com",
    " https://sequencer.mainnet.chain.robinhood.com",
    "https://sequencer.mainnet.chain.robinhood.com\\@evil.com",
    "https://sequencer.mainnet.chain.robinhood.com/\r\nX: y",
    "https://sequencer.mainnet.chain.robinhood.com.",
    "https://sequencer.mainnet.chain.robinhood.com%2f@evil.com",
    "https://sequencer.mainnet.chain.robinhood.com\x00",
    "https://sequencer.mainnet.chain.robinhood.com\x7f",
    "https://sequencer.mainnet.chain.robinhood.com。",
    "",
]


@pytest.mark.parametrize("url", BAD_URLS)
def test_sequencer_host_allowlist(url, tmp_path):
    with pytest.raises(ls.SendRefused):
        ls.SubmitterConfig(out_dir=str(tmp_path / "o"), sequencer_url=url)
    with pytest.raises(ls.SendRefused):
        ls.validate_endpoint(url, ls.LIVE_ALLOWED_SEQUENCER_HOSTS, "x")


def test_endpoint_is_normalised_and_returned():
    assert ls.validate_endpoint("HTTPS://Sequencer.Mainnet.Chain.Robinhood.com/", ls.LIVE_ALLOWED_SEQUENCER_HOSTS, "x") == \
        "https://sequencer.mainnet.chain.robinhood.com"
    assert ls.validate_endpoint("https://rpc.mainnet.chain.robinhood.com:443", ls.LIVE_ALLOWED_READ_HOSTS, "x") == \
        "https://rpc.mainnet.chain.robinhood.com"
    c = ls.SubmitterConfig(out_dir="o", sequencer_url="https://SEQUENCER.mainnet.chain.robinhood.com/")
    assert c.sequencer_url == "https://sequencer.mainnet.chain.robinhood.com"  # the config carries the normalised url
    assert ls.HttpTransport("https://RPC.mainnet.chain.robinhood.com/", ls.LIVE_ALLOWED_READ_HOSTS).url == \
        "https://rpc.mainnet.chain.robinhood.com"


def test_read_host_allowlist(tmp_path):
    for url in ("https://sequencer.mainnet.chain.robinhood.com", "http://rpc.mainnet.chain.robinhood.com", "https://evil.example"):
        with pytest.raises(ls.SendRefused):
            ls.SubmitterConfig(out_dir=str(tmp_path / "o"), read_rpc_url=url)
    ls.SubmitterConfig(out_dir=str(tmp_path / "o"))  # defaults are on the list
    with pytest.raises(ls.SendRefused):
        ls.HttpTransport("https://evil.example", ls.LIVE_ALLOWED_READ_HOSTS)


def test_config_validation(tmp_path):
    with pytest.raises(ls.SendRefused):
        ls.SubmitterConfig(out_dir=str(tmp_path / "o"), mode="send")
    for bad in (0, -1, True, 1.5, ls.ABSOLUTE_MAX_SPEND_WEI + 1):
        with pytest.raises(ls.SendRefused):
            ls.SubmitterConfig(out_dir=str(tmp_path / "o"), max_spend_wei=bad)
    ls.SubmitterConfig(out_dir=str(tmp_path / "o"), max_spend_wei=ls.ABSOLUTE_MAX_SPEND_WEI)
    assert ls.ABSOLUTE_MAX_SPEND_WEI == 10**16 and ls.DEFAULT_MAX_SPEND_WEI <= ls.ABSOLUTE_MAX_SPEND_WEI


def test_cli_flag_parsing(tmp_path):
    p = argparse.ArgumentParser()
    ls.add_cli_arguments(p)
    a = p.parse_args(["--mode", "live", "--i-understand-this-sends-real-transactions"])
    c = ls.config_from_args(a, str(tmp_path / "o"), kill_file=str(tmp_path / "K"), state_file=str(tmp_path / "s.json"))
    assert c.mode == "live" and c.i_understand_this_sends_real_transactions is True
    c = ls.config_from_args(p.parse_args(["--mode", "live"]), str(tmp_path / "o"), kill_file=str(tmp_path / "K"),
                            state_file=str(tmp_path / "s.json"))
    assert c.i_understand_this_sends_real_transactions is False
    assert ls.config_from_args(p.parse_args([]), str(tmp_path / "o")).mode == "refuse"  # default is refuse
    with pytest.raises(SystemExit):
        p.parse_args(["--mode", "yolo"])


def test_out_dir_must_be_private(tmp_path, monkeypatch):
    d = tmp_path / "wide"
    d.mkdir()
    os.chmod(d, 0o755)
    with pytest.raises(ls.SendRefused, match="0700"):
        Rig(tmp_path, monkeypatch, out="wide")
    real = tmp_path / "real"
    real.mkdir(mode=0o700)
    os.symlink(real, tmp_path / "lnk")
    with pytest.raises(ls.SendRefused, match="symlink"):
        Rig(tmp_path, monkeypatch, out="lnk")


# ---------------------------------------------------------------------------
# live-mode construction restrictions (review minor 9) and B2 kill-file config
# ---------------------------------------------------------------------------
def test_live_rejects_injected_env_and_simulated_clock(tmp_path, monkeypatch):
    r = Rig(sub(tmp_path, "a"), monkeypatch)
    r.sub.close()
    with pytest.raises(ls.SendRefused, match="os.environ"):
        ls.LiveSubmitter(r.cfg, r.signer, governor=r.gov, send_transport=FakeSend(), read_transport=FakeRead(), env={"RH_LIVE_ARMED": "1"})
    with pytest.raises(ls.SendRefused, match="real clock"):
        ls.LiveSubmitter(r.cfg, r.signer, governor=r.gov, send_transport=FakeSend(), read_transport=FakeRead(),
                         clock=ls.SimClock(epoch=float(NOW)))

    class Sub(ls.RealClock):
        pass

    with pytest.raises(ls.SendRefused, match="real clock"):  # exact RealClock only, not a subclass
        ls.LiveSubmitter(r.cfg, r.signer, governor=r.gov, send_transport=FakeSend(), read_transport=FakeRead(), clock=Sub())
    ok = ls.LiveSubmitter(r.cfg, r.signer, governor=r.gov, send_transport=FakeSend(), read_transport=FakeRead(), clock=ls.RealClock())
    ok.close()


def test_live_config_requires_absolute_kill_and_state_paths(tmp_path):
    base = dict(out_dir=str(tmp_path / "o"), mode="live", state_file=str(tmp_path / "s" / "state.json"))
    ls.SubmitterConfig(kill_file=str(tmp_path / "K"), **base)  # control
    for bad in ("", "~/LIVE_STOP", "LIVE_STOP", "./K", "~", str(tmp_path / "missing_dir" / "K")):
        with pytest.raises(ls.SendRefused):
            ls.SubmitterConfig(kill_file=bad, **base)
    with pytest.raises(ls.SendRefused, match="state_file"):
        ls.SubmitterConfig(out_dir=str(tmp_path / "o"), mode="live", kill_file=str(tmp_path / "K"))
    with pytest.raises(ls.SendRefused, match="state_file"):
        ls.SubmitterConfig(out_dir=str(tmp_path / "o"), mode="live", kill_file=str(tmp_path / "K"), state_file="rel/state.json")
    f = tmp_path / "afile"
    f.write_text("x")
    with pytest.raises(ls.SendRefused):  # parent is a file, not a directory
        ls.SubmitterConfig(kill_file=str(f / "K"), **base)
    # non-live modes keep the convenient default (expanded ~)
    c = ls.SubmitterConfig(out_dir=str(tmp_path / "o"), mode="refuse")
    assert c.kill_path == os.path.expanduser(ls.DEFAULT_KILL_FILE) and not c.kill_path.startswith("~")


# ---------------------------------------------------------------------------
# B2: the kill file fails CLOSED
# ---------------------------------------------------------------------------
def test_kill_file_absent_means_no_kill_and_present_means_kill(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    assert r.sub._kill_file_present() is False
    r.kill.write_text("x")
    assert r.sub._kill_file_present() is True


def test_kill_file_permission_error_counts_as_triggered(tmp_path, monkeypatch):
    kd = tmp_path / "kd"
    kd.mkdir(mode=0o700)
    r = Rig(tmp_path, monkeypatch)
    cfg = ls.SubmitterConfig(out_dir=str(tmp_path / "o2"), mode="live", i_understand_this_sends_real_transactions=True,
                             kill_file=str(kd / "LIVE_STOP"), state_file=str(tmp_path / "st2" / "state.json"))
    s2 = ls.LiveSubmitter(cfg, r.signer, governor=r.gov, send_transport=FakeSend(), read_transport=FakeRead())
    try:
        assert s2._kill_file_present() is False
        os.chmod(kd, 0)  # the file may or may not exist: lstat cannot tell -> must be treated as KILL
        assert s2._kill_file_present() is True
        with pytest.raises(ls.SendRefused, match="kill file"):
            s2._check_kill("x")
    finally:
        os.chmod(kd, 0o700)
        s2.close()


def test_kill_file_dangling_symlink_counts_as_triggered(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    os.symlink("/nonexistent/target", r.kill)
    assert r.sub._kill_file_present() is True
    r.kill.unlink()
    os.symlink(str(tmp_path), r.kill)  # even a symlink to a live directory is "something is there"
    assert r.sub._kill_file_present() is True


def test_kill_file_other_oserrors_count_as_triggered(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    real = os.lstat

    def fail(path, *a, **k):
        if str(path) == str(r.kill):
            raise OSError(errno.EIO, "io error")
        return real(path, *a, **k)

    monkeypatch.setattr(os, "lstat", fail)
    assert r.sub._kill_file_present() is True

    def eloop(path, *a, **k):
        if str(path) == str(r.kill):
            raise OSError(errno.ELOOP, "loop")
        return real(path, *a, **k)

    monkeypatch.setattr(os, "lstat", eloop)
    assert r.sub._kill_file_present() is True
    monkeypatch.setattr(os, "lstat", real)
    f = tmp_path / "plain"
    f.write_text("x")
    cfg = ls.SubmitterConfig(out_dir=str(tmp_path / "o3"), mode="refuse", kill_file=str(f / "LIVE_STOP"))
    s3 = ls.LiveSubmitter(cfg, r.signer, env={}, read_transport=FakeRead())
    assert s3._kill_file_present() is True  # NotADirectoryError is not FileNotFoundError
    s3.close()


def test_kill_file_empty_path_and_vanished_parent_count_as_triggered(tmp_path, monkeypatch):
    cfg = ls.SubmitterConfig(out_dir=str(tmp_path / "o"), mode="refuse", kill_file="")
    s = ls.LiveSubmitter(cfg, make_signer(), env={}, read_transport=FakeRead())
    assert s._kill_file_present() is True  # no path configured => triggered, never "no kill"
    s.close()
    kd = tmp_path / "kd"
    kd.mkdir()
    r = Rig(sub(tmp_path, "rr"), monkeypatch)
    cfg = ls.SubmitterConfig(out_dir=str(tmp_path / "o9"), mode="live", i_understand_this_sends_real_transactions=True,
                             kill_file=str(kd / "K"), state_file=str(tmp_path / "s9" / "state.json"))
    s9 = ls.LiveSubmitter(cfg, r.signer, governor=r.gov, send_transport=FakeSend(), read_transport=FakeRead())
    assert s9._kill_file_present() is False
    kd.rmdir()
    assert s9._kill_file_present() is True
    s9.close()


def test_kill_file_checked_before_signing_and_before_send(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    r.kill.write_text("stop")
    spy = []
    real = r.signer.sign_execute_arb
    r.sub.signer = type("S", (), {"sign_execute_arb": lambda self, *a, **k: spy.append(1) or real(*a, **k), "address": r.signer.address,
                                  "executor_address": r.signer.executor_address})()
    with pytest.raises(ls.SendRefused, match="before signing"):
        r.submit()
    assert spy == []
    assert_nothing_charged(r)
    r.kill.unlink()

    # the kill file appears AFTER signing (during the nonce read): the second check must catch it
    d = sub(tmp_path, "k2")
    kill = d / "LIVE_STOP"

    class KillOnNonce(FakeRead):
        def post(self, payload):
            if payload["method"] == "eth_getTransactionCount":
                kill.write_text("stop")
            return super().post(payload)

    r2 = Rig(d, monkeypatch, read=KillOnNonce())
    with pytest.raises(ls.SendRefused, match="before send"):
        r2.submit()
    assert r2.send.payloads == [] and r2.sub.spent_upper == 0 and r2.sub.in_flight is None
    assert r2.gov.state.pending_orders == {}


# ---------------------------------------------------------------------------
# dry_sign / refuse
# ---------------------------------------------------------------------------
def test_dry_sign_writes_private_file_and_touches_nothing_else(tmp_path):
    send, read = FakeSend(), FakeRead()
    cfg = ls.SubmitterConfig(out_dir=str(tmp_path / "o"), mode="dry_sign", kill_file=str(tmp_path / "K"))
    signer = make_signer()
    s = ls.LiveSubmitter(cfg, signer, send_transport=send, env={})  # no reader: fully offline
    res = s.submit(calldata(), order_id="d1", nonce=3, gas_limit=1_000_000, max_fee_per_gas=10**8,
                   max_priority_fee_per_gas=0, current_block=BLOCK)
    assert res.sent is False and res.mode == "dry_sign" and res.signed_path
    assert send.payloads == [] and read.methods == []
    st = os.lstat(res.signed_path)
    assert stat.S_IMODE(st.st_mode) == 0o600
    assert stat.S_IMODE(os.stat(os.path.dirname(res.signed_path)).st_mode) == 0o700
    rec = json.loads(Path(res.signed_path).read_text())
    assert rec["NOT_BROADCAST"] is True and rec["to"] == signer.executor_address
    assert Account.recover_transaction(bytes.fromhex(rec["raw_tx"][2:])) == signer.address
    # review minor 3: the artefact is a bearer tx; it carries and advertises its expiry
    assert rec["expires_at"] == NOW + 30 and res.expires_at == NOW + 30 and rec["max_block_number"] == BLOCK + 5
    assert "BEARER" in rec["WARNING"]
    assert os.path.basename(res.signed_path) == f"signed_3_{res.tx_hash[2:12]}_exp{NOW + 30}.json"
    assert s.spent_upper == 0 and s.in_flight is None
    with pytest.raises(FileExistsError):  # same tx again: never overwrite a signed artefact
        s.submit(calldata(), order_id="d2", nonce=3, gas_limit=1_000_000, max_fee_per_gas=10**8,
                 max_priority_fee_per_gas=0, current_block=BLOCK)
    s.close()
    assert "bearer" in (ROOT / "tools" / "live" / "live_submitter.py").read_text().lower()


def test_dry_sign_needs_current_block_when_offline(tmp_path):
    cfg = ls.SubmitterConfig(out_dir=str(tmp_path / "o"), mode="dry_sign", kill_file=str(tmp_path / "K"))
    s = ls.LiveSubmitter(cfg, make_signer(), env={})
    with pytest.raises(ls.SendRefused, match="current_block"):
        s.submit(calldata(), order_id="d1", nonce=3, gas_limit=1_000_000, max_fee_per_gas=10**8, max_priority_fee_per_gas=0)
    s.close()


def test_refuse_mode_runs_full_flow_and_refuses_at_send_raw(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch, mode="refuse", env={}, cli=False, gov=make_gov(tmp_path, live=False))
    with pytest.raises(ls.SendRefused, match="mode is 'refuse'"):
        r.submit()
    assert r.send.payloads == []
    # the flow DID run: it read the head block + pending nonce, and the Governor evaluated (audit log written)
    assert r.read.methods == ["eth_blockNumber", "eth_getTransactionCount"]
    assert (tmp_path / "gov_audit.jsonl").exists()
    assert_nothing_charged(r)
    assert r.sub.halted is None  # a refusal is not a halt


def test_refuse_mode_still_enforces_signer_and_nonce_and_kill(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch, mode="refuse", gov=None)
    with pytest.raises(SignRefused):
        r.submit(data=calldata(min_profit=0))
    r.read.pending = 99
    with pytest.raises(ls.NonceMismatch):
        r.submit()
    r2 = Rig(sub(tmp_path, "x"), monkeypatch, mode="refuse", gov=None)
    r2.kill.write_text("stop")
    with pytest.raises(ls.SendRefused, match="kill file"):
        r2.submit()


# ---------------------------------------------------------------------------
# the four keys
# ---------------------------------------------------------------------------
KEY_CASES = {
    "mode_not_live": dict(mode="refuse"),
    "env_missing": dict(armed_env=None),
    "env_wrong_value": dict(armed_env="true"),
    "env_zero": dict(armed_env="0"),
    "cli_flag_missing": dict(cli=False),
    "governor_missing": dict(gov=None),
    "governor_env_var_missing": dict(live_trading_env=None),
    "governor_env_var_false": dict(live_trading_env="false"),
}


@pytest.mark.parametrize("name", sorted(KEY_CASES))
def test_missing_any_key_refuses_before_anything_is_charged(tmp_path, monkeypatch, name):
    r = Rig(tmp_path, monkeypatch, **KEY_CASES[name])
    with pytest.raises(ls.SendRefused):
        r.submit()
    assert_nothing_charged(r)
    if name != "mode_not_live":  # refuse mode intentionally runs the (read-only) flow up to the choke point
        assert r.read.methods == []  # live with a missing key is refused before even reading the chain
    with pytest.raises(ls.SendRefused):  # and the choke point itself refuses independently
        r.sub._send_raw(signed_for(r))
    assert r.send.payloads == []


def signed_for(r: Rig, **over: Any):
    kw = dict(SIGN_KW)
    kw.update(over)
    return r.signer.sign_execute_arb(calldata(), **kw)


@pytest.mark.parametrize("env_flag,config_flag", [(False, True), (True, False), (False, False)])
def test_governor_live_trading_needs_both_governor_flags(tmp_path, monkeypatch, env_flag, config_flag):
    gov = make_gov(tmp_path, env_flag=env_flag, config_flag=config_flag)
    r = Rig(tmp_path, monkeypatch, gov=gov)
    with pytest.raises(ls.SendRefused, match="Governor LIVE_TRADING"):
        r.submit()
    assert_nothing_charged(r)
    with pytest.raises(ls.SendRefused):
        r.sub._send_raw(signed_for(r))
    assert r.send.payloads == []


def test_each_key_is_independent_in_send_raw(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    r.sub._require_keys()  # control: all four turned => no refusal
    assert r.sub._refusal_reasons() == []
    monkeypatch.delenv("RH_LIVE_ARMED")
    assert len(r.sub._refusal_reasons()) == 1
    monkeypatch.setenv("RH_LIVE_ARMED", "1")
    r.gov.config.live_trading_config_flag = False
    assert len(r.sub._refusal_reasons()) == 1


def test_key4_rereads_live_trading_env_var_on_every_call(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    assert r.sub._governor_live_trading() is True
    monkeypatch.setenv("LIVE_TRADING", "0")  # flipped AFTER the Governor config was built with the flag True
    assert r.sub._governor_live_trading() is False
    with pytest.raises(ls.SendRefused, match="Governor LIVE_TRADING"):
        r.submit()
    monkeypatch.setenv("LIVE_TRADING", "true")
    assert r.sub._governor_live_trading() is True


def test_keys_use_the_real_os_environ(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    assert r.sub._env is os.environ  # not a copy, not an injected dict
    monkeypatch.setenv("RH_LIVE_ARMED", "0")
    with pytest.raises(ls.SendRefused, match="RH_LIVE_ARMED"):
        r.submit()
    monkeypatch.delenv("RH_LIVE_ARMED")
    with pytest.raises(ls.SendRefused, match="RH_LIVE_ARMED"):
        r.submit()
    monkeypatch.setenv("RH_LIVE_ARMED", "1")
    assert r.submit().sent is True
    for v in ("true", "yes", "01", " 1", "1 "):
        monkeypatch.setenv("RH_LIVE_ARMED", v)
        assert any("RH_LIVE_ARMED" in x for x in r.sub._refusal_reasons())


def test_governor_must_allow_the_order(tmp_path, monkeypatch):
    big_signer = make_signer(max_amount_in_by_token={USDG: 10**13})
    r = Rig(tmp_path, monkeypatch, signer=big_signer)
    big = FakeOrder(flashloan_amount_wei=10**12)  # far above the Governor's per-trade borrow cap (100e6)
    with pytest.raises(ls.SendRefused, match="Governor did not allow"):
        r.submit(data=calldata(amount_in=10**12), order=big)
    assert_nothing_charged(r)
    r2 = Rig(sub(tmp_path, "b"), monkeypatch)
    with pytest.raises(ls.SendRefused, match="requires a Governor and an order"):
        r2.submit(order=None)
    assert r2.send.payloads == []


# ---------------------------------------------------------------------------
# M1: the order the Governor evaluates must describe the calldata being signed
# ---------------------------------------------------------------------------
def test_order_must_match_calldata_amount_and_asset(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    with pytest.raises(ls.SendRefused, match="flashloan_amount_wei"):
        r.submit(order=FakeOrder(flashloan_amount_wei=1))  # order says 1 wei, calldata amountIn is 50e6
    with pytest.raises(ls.SendRefused, match="flashloan_amount_wei"):
        r.submit(order=FakeOrder(flashloan_amount_wei=50 * 10**6 + 1))
    with pytest.raises(ls.SendRefused, match="flashloan_asset"):  # order says USDG, calldata borrows WETH
        r.submit(data=calldata(token_quote=WETH, token_base=USDG, amount_in=10**17),
                 order=FakeOrder(flashloan_amount_wei=10**17, flashloan_asset="USDG"))
    with pytest.raises(ls.SendRefused, match="flashloan_asset"):
        r.submit(order=FakeOrder(flashloan_asset="WETH"))
    with pytest.raises(ls.SendRefused, match="flashloan_asset"):
        r.submit(order=FakeOrder(flashloan_asset="bogus"))
    with pytest.raises(ls.SendRefused, match="flashloan_asset"):
        r.submit(order=FakeOrder(flashloan_asset=None))
    with pytest.raises(ls.SendRefused, match="flashloan_amount_wei"):
        r.submit(order=FakeOrder(flashloan_amount_wei=True))
    assert_nothing_charged(r)
    # controls: label, lowercase address, and checksummed-case address all resolve to the same tokenQuote
    for i, asset in enumerate(("USDG", "usdg", USDG, USDG.upper().replace("0X", "0x"))):
        d = sub(tmp_path, f"ok{i}")
        rr = Rig(d, monkeypatch)
        assert rr.submit(order=FakeOrder(flashloan_asset=asset)).sent is True


def test_zero_address_asset_is_weth(tmp_path, monkeypatch):
    zero = "0x" + "00" * 20
    r = Rig(tmp_path, monkeypatch)
    weth_plan = r.signer.sign_execute_arb(calldata(token_quote=WETH, token_base=USDG, amount_in=10**17), **SIGN_KW).plan
    usdg_plan = r.signer.sign_execute_arb(calldata(), **SIGN_KW).plan
    r.sub._check_order_binding(FakeOrder(flashloan_asset=zero, flashloan_amount_wei=10**17), weth_plan)  # 0x0 == WETH: ok
    with pytest.raises(ls.SendRefused, match="flashloan_asset"):  # 0x0 == WETH, but the plan borrows USDG
        r.sub._check_order_binding(FakeOrder(flashloan_asset=zero), usdg_plan)
    with pytest.raises(ls.SendRefused, match="flashloan_asset"):  # and a USDG order cannot describe a WETH plan
        r.sub._check_order_binding(FakeOrder(flashloan_asset="USDG", flashloan_amount_wei=10**17), weth_plan)


def test_order_binding_also_enforced_outside_live(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch, mode="refuse", gov=None)
    with pytest.raises(ls.SendRefused, match="flashloan_amount_wei"):
        r.submit(order=FakeOrder(flashloan_amount_wei=1))


# ---------------------------------------------------------------------------
# live path (fake transports only)
# ---------------------------------------------------------------------------
def test_live_happy_path_with_fake_transport(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    res = r.submit()
    assert res.sent is True and res.mode == "live" and res.nonce_reconciled is True
    assert len(r.send.payloads) == 1
    p = r.send.payloads[0]
    assert p["method"] == "eth_sendRawTransaction" and len(p["params"]) == 1
    assert Account.recover_transaction(bytes.fromhex(p["params"][0][2:])) == r.signer.address
    assert res.tx_hash == "0x" + keccak(bytes.fromhex(p["params"][0][2:])).hex()
    assert r.sub.in_flight["tx_hash"] == res.tx_hash and r.sub.spent_upper == WORST
    assert r.gov.state.pending_orders["o1"]["gas_wei_estimate"] == WORST
    assert r.gov.state.daily_gas_wei_reserved == WORST
    st = r.state()
    assert st["spent_upper_wei"] == WORST and st["in_flight"]["order_id"] == "o1" and st["sent"][0]["tx_hash"] == res.tx_hash
    assert stat.S_IMODE(os.lstat(r.state_file).st_mode) == 0o600
    assert set(r.read.methods) <= ls.READ_ONLY_METHODS
    # M4: the nonce was reconciled against the signer EOA's PENDING count (FakeRead asserts the params)
    assert "eth_getTransactionCount" in r.read.methods


def test_exact_wire_format_of_plain_and_conditional_sends(tmp_path, monkeypatch):
    """Expected JSON written out by hand (NOT derived from the code under test). Plain: Ethereum JSON-RPC
    eth_sendRawTransaction(raw). Conditional: Arbitrum/Nitro eth_sendRawTransactionConditional(raw, options) with
    options a JSON object whose timestampMax is a JSON NUMBER -- exactly what the RH sequencer evaluated in the
    latency-probe run w1b (2026-10-01: timestampMax in the past -> -32000 "TimestampMax condition not met";
    see HANDOFF_20260929_ADDENDUM_CN.md lines 55-56)."""
    r = Rig(tmp_path, monkeypatch)
    r.submit()
    raw_hex = r.send.payloads[0]["params"][0]
    assert r.send.payloads[0] == {"jsonrpc": "2.0", "id": 1, "method": "eth_sendRawTransaction", "params": [raw_hex]}
    r2 = Rig(sub(tmp_path, "c"), monkeypatch)
    r2.submit(options={"timestampMax": NOW + 20})
    p = r2.send.payloads[0]
    raw2 = p["params"][0]
    assert raw2.startswith("0x02")  # EIP-1559 typed envelope
    assert p == {"jsonrpc": "2.0", "id": 1, "method": "eth_sendRawTransactionConditional",
                 "params": [raw2, {"timestampMax": NOW + 20}]}
    wire = json.dumps(p, sort_keys=True)
    assert f'"timestampMax": {NOW + 20}}}' in wire  # a bare number, not a hex string, not quoted
    assert list(p["params"][1]) == ["timestampMax"] and type(p["params"][1]["timestampMax"]) is int


def test_charge_then_send_ordering(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    seen: Dict[str, Any] = {}

    class Spy(FakeSend):
        def post(self, payload):
            seen["in_flight"] = r.sub.in_flight
            seen["spent"] = r.sub.spent_upper
            seen["reserved"] = r.gov.state.daily_gas_wei_reserved
            seen["on_disk"] = json.loads(Path(r.state_file).read_text())
            return super().post(payload)

    r.send = Spy()
    r.sub._send_transport = r.send
    r.submit()
    assert seen["in_flight"] is not None and seen["spent"] == WORST and seen["reserved"] == WORST
    assert seen["on_disk"]["spent_upper_wei"] == WORST and seen["on_disk"]["in_flight"] is not None
    assert seen["on_disk"]["seen_order_ids"] == ["o1"]


def test_only_one_in_flight(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    r.submit()
    r.read.pending = 8
    with pytest.raises(ls.SendRefused, match="in flight"):
        r.submit(order_id="o2", nonce=8, data=calldata(min_profit=2000))
    assert len(r.send.payloads) == 1


def test_spend_cap_is_enforced_before_send(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch, max_spend=WORST - 1)
    with pytest.raises(ls.SpendCapExceeded):
        r.submit()
    assert_nothing_charged(r)
    r = Rig(sub(tmp_path, "ok"), monkeypatch)
    r.sub.spent_upper = r.cfg.max_spend_wei - WORST  # exactly at the cap after this tx: allowed
    r.sub._write_state()
    assert r.submit().sent is True
    assert r.sub.spent_upper == r.cfg.max_spend_wei


def test_cumulative_spend_persists_across_restart(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch, max_spend=WORST)
    res = r.submit()
    r.read.receipts[res.tx_hash] = _receipt()
    assert r.sub.poll_receipt(timeout_seconds=1) is not None  # settled: in-flight slot freed
    r.sub.close()
    sub2 = ls.LiveSubmitter(r.cfg, r.signer, governor=r.gov, send_transport=FakeSend(), read_transport=FakeRead(pending=8, address=r.signer.address))
    assert sub2.spent_upper == WORST and sub2.halted is None
    with pytest.raises(ls.SpendCapExceeded):
        sub2.submit(calldata(min_profit=3000), order_id="o2", order=FakeOrder(), nonce=8, gas_limit=1_500_000, max_fee_per_gas=10**8,
                    max_priority_fee_per_gas=0)
    sub2.close()


def test_governor_gas_caps_are_enforced(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch, gov=make_gov(tmp_path, per_trade=WORST - 1))
    with pytest.raises(ls.SpendCapExceeded, match="per-trade"):
        r.submit()
    assert_nothing_charged(r)
    d = sub(tmp_path, "d")
    r = Rig(d, monkeypatch, gov=make_gov(d, per_day=WORST + 5))
    r.gov.state.daily_gas_wei_used = 10
    with pytest.raises(ls.SpendCapExceeded, match="daily"):
        r.submit()
    assert r.send.payloads == []


def test_nonce_mismatch_stops_and_persists_halt(tmp_path, monkeypatch):
    for pending in (8, 6):
        r = Rig(sub(tmp_path, f"n{pending}"), monkeypatch, read=FakeRead(pending=pending))
        with pytest.raises(ls.NonceMismatch):
            r.submit()
        assert r.send.payloads == [] and r.sub.spent_upper == 0 and r.gov.state.pending_orders == {}
        assert r.sub.halted == "nonce_mismatch"
        with pytest.raises(ls.SubmitterHalted):
            r.submit()
        # a restarted process on the same state stays halted until a human clears the state file
        r.sub.close()
        sub2 = ls.LiveSubmitter(r.cfg, r.signer, governor=r.gov, send_transport=FakeSend(), read_transport=FakeRead())
        with pytest.raises(ls.SubmitterHalted):
            sub2.submit(calldata(), order_id="o2", order=FakeOrder(), nonce=7, gas_limit=1_500_000, max_fee_per_gas=10**8,
                        max_priority_fee_per_gas=0)
        sub2.close()


def test_signer_refusal_charges_nothing(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    with pytest.raises(SignRefused):
        r.submit(data=calldata(min_profit=0))
    with pytest.raises(SignRefused):
        r.submit(gas_limit=10**9)
    assert_nothing_charged(r)


def test_min_profit_floor_is_passed_through_to_the_signer(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    with pytest.raises(SignRefused, match="floor"):
        r.submit(min_profit_floor=1001)  # calldata minProfit is 1000
    assert_nothing_charged(r)
    assert r.submit(min_profit_floor=1000).sent is True


def test_order_id_validation(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    for bad in ("", "a b", "../x", "x" * 81, None, 5, "abc\n", "abc\n\n", "\nabc", "a\x00b", "é"):
        with pytest.raises(ls.SendRefused):
            r.submit(order_id=bad)
    assert_nothing_charged(r)


# ---------------------------------------------------------------------------
# conditional transactions
# ---------------------------------------------------------------------------
def test_conditional_send_uses_conditional_method_inside_send_raw(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    opts = {"timestampMax": NOW + 20}
    res = r.submit(options=opts)
    p = r.send.payloads[0]
    assert p["method"] == "eth_sendRawTransactionConditional" and p["params"][1] == opts
    assert res.note == "eth_sendRawTransactionConditional"


def test_plain_send_when_no_options_and_empty_options_are_illegal(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    r.submit(options=None)
    assert r.send.payloads[0]["method"] == "eth_sendRawTransaction"
    r2 = Rig(sub(tmp_path, "e"), monkeypatch)
    with pytest.raises(ls.SendRefused):  # review minor 12: {} is illegal, not silently "plain"
        r2.submit(options={})
    assert_nothing_charged(r2)


@pytest.mark.parametrize(
    "opts",
    [
        {"blockNumberMax": 123},
        {"timestampMax": NOW + 20, "blockNumberMax": 123},
        {"timestampMax": NOW - 1},
        {"timestampMax": NOW},
        {"timestampMax": NOW + 10**6},
        {"timestampMax": float(NOW + 20)},
        {"timestampMax": True},
        {"timestampMax": str(NOW + 20)},
        {"knownAccounts": {}},
        {},
    ],
)
def test_bad_conditional_options_refused_before_charge(tmp_path, monkeypatch, opts):
    r = Rig(tmp_path, monkeypatch)
    with pytest.raises(ls.SendRefused):
        r.submit(options=opts)
    assert_nothing_charged(r)


def test_options_are_snapshotted_at_entry(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    opts = {"timestampMax": NOW + 20}

    class Mutating(FakeRead):
        def post(self, payload):
            opts["timestampMax"] = NOW + 10**9  # the caller mutates its dict while submit() is running
            opts["blockNumberMax"] = 1
            return super().post(payload)

    r.read.post = Mutating(address=r.signer.address).post
    r.submit(options=opts)
    assert r.send.payloads[0]["params"][1] == {"timestampMax": NOW + 20}


def test_send_raw_self_defence_on_options(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    signed = signed_for(r)
    r.sub.in_flight = {"tx_hash": signed.tx_hash}
    for bad in ({"blockNumberMax": 1}, {}, {"timestampMax": NOW - 5}, {"timestampMax": NOW + 10**6}, {"timestampMax": 1.5}):
        with pytest.raises(ls.SendRefused):
            r.sub._send_raw(signed, bad)
    assert r.send.payloads == []


# ---------------------------------------------------------------------------
# M2: _send_raw defends itself
# ---------------------------------------------------------------------------
def test_send_raw_requires_the_charged_in_flight_transaction(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    signed = signed_for(r)
    with pytest.raises(ls.SendRefused, match="in-flight"):  # nothing charged => nothing may be sent (PoC P4)
        r.sub._send_raw(signed)
    assert r.send.payloads == [] and r.sub.spent_upper == 0
    r.sub.in_flight = {"tx_hash": "0x" + "ab" * 32}
    with pytest.raises(ls.SendRefused, match="in-flight"):  # a different tx than the charged one
        r.sub._send_raw(signed)
    assert r.send.payloads == []


def test_send_raw_checks_keccak_of_raw(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    signed = signed_for(r)
    r.sub.in_flight = {"tx_hash": signed.tx_hash}
    forged = type(signed)(raw=signed.raw + b"\x00", tx_hash=signed.tx_hash, nonce=signed.nonce, to=signed.to,
                          gas_limit=signed.gas_limit, max_fee_per_gas=signed.max_fee_per_gas,
                          max_priority_fee_per_gas=signed.max_priority_fee_per_gas, plan=signed.plan)
    with pytest.raises(ls.SendRefused, match="keccak"):
        r.sub._send_raw(forged)
    assert r.send.payloads == []
    r.sub._send_raw(signed)  # control
    assert len(r.send.payloads) == 1


def test_send_raw_rejects_raw_bytes_and_non_signed_objects(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    for bad in (b"\x02\x01", "0x02", None, {"raw": b"x"}):
        with pytest.raises(ls.SendRefused):
            r.sub._send_raw(bad)
    assert r.send.payloads == []
    # a duck-typed look-alike that even carries the in-flight tx_hash and a matching raw is still refused
    import types

    signed = signed_for(r)
    r.sub.in_flight = {"tx_hash": signed.tx_hash}
    fake = types.SimpleNamespace(raw=signed.raw, tx_hash=signed.tx_hash, nonce=signed.nonce)
    with pytest.raises(ls.SendRefused, match="SignedExecArb"):
        r.sub._send_raw(fake)
    assert r.send.payloads == []


def test_send_raw_rechecks_the_kill_file(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    signed = signed_for(r)
    r.sub.in_flight = {"tx_hash": signed.tx_hash}
    r.kill.write_text("stop")
    with pytest.raises(ls.SendRefused, match="at broadcast"):
        r.sub._send_raw(signed)
    assert r.send.payloads == []


def test_send_raw_detects_json_rpc_id_mismatch(tmp_path, monkeypatch):
    class WrongId(FakeSend):
        def post(self, payload):
            res = super().post(payload)
            res.body["id"] = 999
            return res

    r = Rig(tmp_path, monkeypatch, send=WrongId())
    with pytest.raises(ls.SubmitterHalted, match="transport_error"):
        r.submit()
    assert len(r.send.payloads) == 1 and r.sub.in_flight is not None


# ---------------------------------------------------------------------------
# failures stop everything; nothing is ever retried
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "mk,reason",
    [
        (lambda: FakeSend(reply={"error": {"code": -32000, "message": "nonce too low"}}), "nonce_conflict"),
        (lambda: FakeSend(reply={"error": {"code": -32000, "message": "address blocked by compliance"}}), "compliance_reject"),
        (lambda: FakeSend(reply={"error": {"code": -32000, "message": "insufficient funds"}}), "send_rejected"),
        (lambda: FakeSend(error="ConnectTimeout"), "transport_error"),
        (lambda: FakeSend(reply={"result": "0x" + "ab" * 32}), "hash_mismatch"),
        (lambda: FakeSend(reply={"foo": 1}), "unexpected_response"),
        (lambda: FakeSend(reply={"result": "0x" + "ab" * 32}, http_status=502), "hash_mismatch"),
        (lambda: FakeSend(reply={"error": {"code": -32000, "message": "TimestampMax condition not met"}}), "send_rejected"),  # NOT conditional
    ],
)
def test_any_unexpected_send_outcome_halts_without_retry(tmp_path, monkeypatch, mk, reason):
    send = mk()
    r = Rig(tmp_path, monkeypatch, send=send)
    with pytest.raises(ls.SubmitterHalted, match=reason):
        r.submit()
    assert len(send.payloads) == 1  # exactly one attempt
    assert r.sub.halted == reason and r.sub.in_flight is not None  # may be on chain: stays tracked
    with pytest.raises(ls.SubmitterHalted):
        r.submit(order_id="o2")
    assert len(send.payloads) == 1  # still one: no automatic retry, no further sends
    assert r.state()["halted"] == reason


@pytest.mark.parametrize("status", [201, 204, 301, 302, 307, 400, 500, 502])
def test_non_200_send_is_a_failure_even_with_a_valid_looking_body(tmp_path, monkeypatch, status):
    class Weird(FakeSend):
        def post(self, payload):
            res = super().post(payload)
            res.http_status = status
            return res

    r = Rig(tmp_path, monkeypatch, send=Weird())
    with pytest.raises(ls.SubmitterHalted):
        r.submit()
    assert r.sub.halted is not None and r.sub.in_flight is not None


def test_exception_in_transport_halts(tmp_path, monkeypatch):
    class Boom(FakeSend):
        def post(self, payload):
            self.payloads.append(payload)
            raise RuntimeError("kaboom")

    send = Boom()
    r = Rig(tmp_path, monkeypatch, send=send)
    with pytest.raises(ls.SubmitterHalted, match="RuntimeError"):
        r.submit()
    assert len(send.payloads) == 1 and r.sub.halted.startswith("unexpected_error")
    with pytest.raises(ls.SubmitterHalted):
        r.submit(order_id="o2")
    assert len(send.payloads) == 1


def test_corrupt_state_or_unresolved_in_flight_at_start_halts(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    r.submit()  # leaves in_flight in the state file
    r.sub.close()
    sub2 = r.another()
    assert sub2.halted == "in_flight_unresolved_at_start"
    sub2.close()
    Path(r.state_file).write_text("{not json")
    sub3 = r.another()
    assert sub3.halted == "state_file_corrupt"
    sub3.close()


# ---------------------------------------------------------------------------
# minor 1: conditional rejection is the one expected, free rejection
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("code,msg", [(-32000, "TimestampMax condition not met"), (-32003, "conditions not satisfied"),
                                      (-32000, "options check failed")])
def test_conditional_rejection_releases_everything_and_does_not_halt(tmp_path, monkeypatch, code, msg):
    send = FakeSend(reply={"error": {"code": code, "message": msg}})
    r = Rig(tmp_path, monkeypatch, send=send)
    res = r.submit(options={"timestampMax": NOW + 20})
    assert res.sent is False and res.note == "conditional_rejected"
    assert r.sub.halted is None and r.sub.in_flight is None
    assert r.sub.spent_upper == 0 and r.sub.n_sent == 0  # the sequencer rejected it for free: charge released
    assert r.gov.state.pending_orders == {} and r.gov.state.daily_gas_wei_reserved == 0
    st = r.state()
    assert st["spent_upper_wei"] == 0 and st["in_flight"] is None and st["halted"] is None and st["sent"] == []
    # nonce unchanged (the caller re-uses 7) and the order may be retried by the CALLER with a fresh condition
    send.reply = None
    res2 = r.submit(options={"timestampMax": NOW + 25})
    assert res2.sent is True and res2.nonce == SIGN_KW["nonce"]
    assert r.sub.spent_upper == WORST


@pytest.mark.parametrize(
    "reply,http",
    [
        ({"error": {"code": -32000, "message": "insufficient funds for gas"}}, 200),
        ({"error": {"code": -32000, "message": "TimestampMax condition not met; nonce too low"}}, 200),
        ({"error": {"code": -32000, "message": "TimestampMax condition not met, rate limit"}}, 200),
        ({"error": {"code": -32000, "message": "address blocked by compliance condition not met"}}, 200),
        ({"error": {"code": -32602, "message": "TimestampMax condition not met"}}, 200),  # wrong code
        ({"error": {"code": -32000, "message": "something else entirely"}}, 200),
        ({"error": {"code": -32000, "message": "TimestampMax condition not met"}}, 502),  # not HTTP 200
        ({"result": "0x" + "ab" * 32}, 200),
    ],
)
def test_other_conditional_rejections_still_halt(tmp_path, monkeypatch, reply, http):
    r = Rig(tmp_path, monkeypatch, send=FakeSend(reply=reply, http_status=http))
    with pytest.raises(ls.SubmitterHalted):
        r.submit(options={"timestampMax": NOW + 20})
    assert r.sub.halted is not None and r.sub.in_flight is not None and r.sub.spent_upper == WORST


def test_conditional_rejection_phrase_only_counts_for_conditional_sends(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch, send=FakeSend(reply={"error": {"code": -32000, "message": "TimestampMax condition not met"}}))
    with pytest.raises(ls.SubmitterHalted):  # plain send: that message is NOT the expected rejection
        r.submit()
    assert r.sub.in_flight is not None


# ---------------------------------------------------------------------------
# B1: process / thread safety of the in-flight slot and the spend cap
# ---------------------------------------------------------------------------
def test_second_instance_on_the_same_state_is_refused_by_the_lock(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    with pytest.raises(ls.SendRefused, match="state lock"):
        r.another()
    assert r.submit().sent is True  # the first one is unaffected
    with pytest.raises(ls.SendRefused, match="state lock"):
        r.another()
    assert len(r.send.payloads) == 1
    # a different out_dir does not help: the lock follows the STATE file
    cfg2 = ls.SubmitterConfig(out_dir=str(tmp_path / "other_out"), mode="live", i_understand_this_sends_real_transactions=True,
                              kill_file=str(r.kill), state_file=r.state_file)
    with pytest.raises(ls.SendRefused, match="state lock"):
        ls.LiveSubmitter(cfg2, r.signer, governor=r.gov, send_transport=FakeSend(), read_transport=FakeRead())
    r.sub.close()  # releasing the lock lets the next instance start (and it sees the unresolved in-flight)
    assert r.another().halted == "in_flight_unresolved_at_start"


def test_lock_file_is_flock_exclusive_nonblocking(tmp_path, monkeypatch):
    import fcntl

    r = Rig(tmp_path, monkeypatch)
    fd = os.open(r.state_file + ".lock", os.O_RDWR)
    try:
        with pytest.raises(OSError):
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # held by r.sub for its whole life
    finally:
        os.close(fd)
    r.sub.close()
    fd = os.open(r.state_file + ".lock", os.O_RDWR)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # released by close()
    os.close(fd)


def test_two_threads_submitting_concurrently_send_exactly_one(tmp_path, monkeypatch):
    """Both threads are held at the Governor reservation (after the disk reload, before anything is booked).
    Only the submit mutex keeps the second one out of that window; without it both would charge and send."""
    for trial in range(6):
        d = sub(tmp_path, f"t{trial}")
        bar = threading.Barrier(2, timeout=0.3)
        r = Rig(d, monkeypatch)
        real_reserve = r.gov.reserve

        def slow_reserve(*a, **k):
            try:
                bar.wait()
            except threading.BrokenBarrierError:
                pass
            return real_reserve(*a, **k)

        r.gov.reserve = slow_reserve
        results = []

        def go(i):
            try:
                results.append(r.submit(data=calldata(min_profit=1000 + i), order_id=f"t{i}"))
            except Exception as ex:  # noqa: BLE001
                results.append(ex)

        ts = [threading.Thread(target=go, args=(i,)) for i in range(2)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        assert len(r.send.payloads) == 1, trial
        assert sum(1 for x in results if getattr(x, "sent", False) is True) == 1
        assert sum(1 for x in results if isinstance(x, ls.SendRefused)) == 1
        assert r.sub.spent_upper == WORST


def test_without_the_lock_the_disk_reload_still_blocks_a_second_in_flight(tmp_path, monkeypatch):
    """Belt and braces: even if the flock were somehow bypassed, charge re-reads the state file."""
    r = Rig(tmp_path, monkeypatch)
    monkeypatch.setattr(ls.LiveSubmitter, "_acquire_lock", lambda self: None)
    other_send = FakeSend()
    b = ls.LiveSubmitter(r.cfg, r.signer, governor=r.gov, send_transport=other_send,
                         read_transport=FakeRead(address=r.signer.address))
    assert r.submit().sent is True  # A charges + sends; B's memory still says "nothing in flight, spent 0"
    assert b.in_flight is None and b.spent_upper == 0
    with pytest.raises(ls.SendRefused, match="in flight"):
        b.submit(calldata(min_profit=2000), order_id="b1", order=FakeOrder(), nonce=7, gas_limit=1_500_000,
                 max_fee_per_gas=10**8, max_priority_fee_per_gas=0)
    assert other_send.payloads == [] and len(r.send.payloads) == 1


def test_disk_reload_reconciles_spent_upper_across_instances(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch, max_spend=2 * WORST - 1)
    res = r.submit()
    r.read.receipts[res.tx_hash] = _receipt()
    r.sub.poll_receipt(timeout_seconds=1)  # slot freed; spent_upper persisted as WORST
    monkeypatch.setattr(ls.LiveSubmitter, "_acquire_lock", lambda self: None)
    b = ls.LiveSubmitter(r.cfg, r.signer, governor=r.gov, send_transport=FakeSend(), read_transport=FakeRead(pending=8, address=r.signer.address))
    b.spent_upper = 0  # B's memory is stale
    with pytest.raises(ls.SpendCapExceeded):  # but charge re-reads WORST from disk: WORST + WORST > cap
        b.submit(calldata(min_profit=2000), order_id="b1", order=FakeOrder(), nonce=8, gas_limit=1_500_000,
                 max_fee_per_gas=10**8, max_priority_fee_per_gas=0)


def test_state_file_removed_behind_our_back_halts(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    os.unlink(r.state_file)
    with pytest.raises(ls.SubmitterHalted, match="state file"):
        r.submit()
    assert r.send.payloads == []


# ---------------------------------------------------------------------------
# M5: state binding, replay protection, Governor duplicate ids
# ---------------------------------------------------------------------------
def test_state_file_is_bound_to_signer_chain_and_executor(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    st = r.state()
    assert st["binding"] == {"address": r.signer.address, "chainId": 4663, "executor": r.signer.executor_address}
    r.sub.close()
    other_signer = make_signer()  # a different EOA
    with pytest.raises(ls.SendRefused, match="bound to a different"):
        ls.LiveSubmitter(r.cfg, other_signer, governor=r.gov, send_transport=FakeSend(), read_transport=FakeRead())
    other_exec = make_signer(executor=Account.create().address)
    other_exec_same_key = other_exec  # different executor (and different key): still refused
    with pytest.raises(ls.SendRefused, match="bound to a different"):
        ls.LiveSubmitter(r.cfg, other_exec_same_key, governor=r.gov, send_transport=FakeSend(), read_transport=FakeRead())
    # the lock was released on the failed construction
    r.another().close()


def test_state_binding_chain_id_mismatch(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    r.sub.close()
    st = json.loads(Path(r.state_file).read_text())
    st["binding"]["chainId"] = 1
    Path(r.state_file).write_text(json.dumps(st))
    with pytest.raises(ls.SendRefused, match="bound to a different"):
        r.another()


def test_state_path_is_independent_of_out_dir(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch, out="out_a")
    r.submit()
    r.sub.close()
    cfg_b = ls.SubmitterConfig(out_dir=str(tmp_path / "out_b"), mode="live", i_understand_this_sends_real_transactions=True,
                               kill_file=str(r.kill), state_file=r.state_file)
    b = ls.LiveSubmitter(cfg_b, r.signer, governor=r.gov, send_transport=FakeSend(), read_transport=FakeRead())
    assert b.halted == "in_flight_unresolved_at_start" and b.spent_upper == WORST  # same state despite a new out_dir
    b.close()


def test_replay_protection_refuses_reused_order_id_and_calldata(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    res = r.submit()
    r.read.receipts[res.tx_hash] = _receipt()
    r.sub.poll_receipt(timeout_seconds=1)
    r.read.pending = 8
    with pytest.raises(ls.SendRefused, match="already submitted"):  # same order_id, different calldata
        r.submit(order_id="o1", nonce=8, data=calldata(min_profit=2000))
    with pytest.raises(ls.SendRefused, match="already submitted"):  # same calldata, new order_id
        r.submit(order_id="o2", nonce=8)
    assert len(r.send.payloads) == 1
    assert r.submit(order_id="o3", nonce=8, data=calldata(min_profit=3000)).sent is True  # genuinely new
    # persisted: a restarted process still refuses the replay
    r.read.receipts[r.sub.in_flight["tx_hash"]] = _receipt()
    r.sub.poll_receipt(timeout_seconds=1)
    r.sub.close()
    s2 = r.another(read=FakeRead(pending=9, address=r.signer.address))
    with pytest.raises(ls.SendRefused, match="already submitted"):
        s2.submit(calldata(), order_id="o9", order=FakeOrder(), nonce=9, gas_limit=1_500_000, max_fee_per_gas=10**8,
                  max_priority_fee_per_gas=0)
    s2.close()


def test_governor_release_reservation(tmp_path):
    g = make_gov(tmp_path)
    g.reserve("x", 5)
    assert g.release_reservation("x") is True and g.state.daily_gas_wei_reserved == 0 and g.state.pending_orders == {}
    assert g.release_reservation("x") is False
    g.reserve("y", 9)
    g.reserve("y", 11)  # shared Governor API unchanged: re-reserving overwrites
    assert g.state.daily_gas_wei_reserved == 11


class WLGovernor(Governor):
    """Governor with the R20-LIVE API surface (reserve(worst_loss_usd=...), evaluate(eoa_balance_wei=...))."""

    seen_balance: Any = "never-called"

    def reserve(self, order_id, gas_wei_estimate, target_block=None, worst_loss_usd=None):
        super().reserve(order_id, gas_wei_estimate, target_block)
        if worst_loss_usd is not None:
            self.state.pending_orders[order_id]["worst_loss_usd"] = float(worst_loss_usd)
            self._persist_state()

    def evaluate(self, order, order_id, *, eoa_balance_wei=None, eoa_equity_usd=None):
        self.seen_balance = eoa_balance_wei
        return super().evaluate(order, order_id)


class LegacyGovernor(Governor):
    """A Governor that predates the R20-LIVE keywords: reserve() has no worst_loss_usd, evaluate() no eoa_balance_wei.
    (The merged Governor knows both, so the submitter's keyword-sniffing compatibility is only exercised by this.)"""

    def reserve(self, order_id, gas_wei_estimate, target_block=None):
        return super().reserve(order_id, gas_wei_estimate, target_block)

    def evaluate(self, order, order_id):
        return super().evaluate(order, order_id)


def make_legacy_gov(tmp_path: Path, **kw: Any) -> LegacyGovernor:
    return LegacyGovernor(make_gov(tmp_path, **kw).config)


def make_wl_gov(tmp_path: Path, **kw: Any) -> WLGovernor:
    g = make_gov(tmp_path, **kw)
    return WLGovernor(g.config)


def test_charge_upgrades_the_runners_prereservation_and_keeps_its_metadata(tmp_path, monkeypatch):
    """R20-LIVE-RUN item 2: the ledger reserves the order (worst_loss_usd, target block) BEFORE submitting; the
    submitter's charge must keep both, set the gas to the exact worst case and never lower an existing gas
    reservation."""
    r = Rig(tmp_path, monkeypatch, gov=make_wl_gov(tmp_path))
    r.gov.reserve("o1", 5, 77, worst_loss_usd=0.5)
    r.submit()
    entry = r.gov.state.pending_orders["o1"]
    assert entry["worst_loss_usd"] == 0.5 and entry["target_block"] == 77
    assert entry["gas_wei_estimate"] == WORST and r.gov.state.daily_gas_wei_reserved == WORST
    # a pre-reservation LARGER than the worst case is never lowered
    d = sub(tmp_path, "big")
    r2 = Rig(d, monkeypatch, gov=make_wl_gov(d))
    r2.gov.reserve("o1", 2 * WORST, 99, worst_loss_usd=1.25)
    r2.submit()
    e2 = r2.gov.state.pending_orders["o1"]
    assert e2["gas_wei_estimate"] == 2 * WORST and e2["target_block"] == 99 and e2["worst_loss_usd"] == 1.25
    assert r2.gov.state.daily_gas_wei_reserved == 2 * WORST


def test_prereservation_is_not_double_counted_against_the_daily_cap(tmp_path, monkeypatch):
    d = sub(tmp_path, "cap")
    gov = make_wl_gov(d, per_day=WORST + 3 * 10**13)  # + the order's own gas estimate used by Governor.evaluate
    r = Rig(d, monkeypatch, gov=gov)
    gov.reserve("o1", WORST, 77, worst_loss_usd=0.5)  # the runner's own reservation already uses the whole day budget
    assert r.submit().sent is True  # ...which must not block ITS OWN order
    assert gov.state.daily_gas_wei_reserved == WORST
    d2 = sub(tmp_path, "cap2")
    gov2 = make_wl_gov(d2, per_day=WORST + 3 * 10**13)
    r2 = Rig(d2, monkeypatch, gov=gov2)
    gov2.reserve("other", 4 * 10**13, 1)  # but somebody ELSE's reservation does count
    with pytest.raises(ls.SpendCapExceeded, match="daily"):
        r2.submit()


def test_charge_with_a_governor_that_predates_worst_loss_usd(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch, gov=make_legacy_gov(tmp_path))  # reserve() has no worst_loss_usd keyword
    r.gov.reserve("o1", 5, 77)
    r.submit()
    entry = r.gov.state.pending_orders["o1"]
    assert entry["target_block"] == 77 and entry["gas_wei_estimate"] == WORST and "worst_loss_usd" not in entry


def test_persist_failure_restores_the_runners_prereservation(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch, gov=make_wl_gov(tmp_path))
    r.gov.reserve("o1", 5, 77, worst_loss_usd=0.5)
    real = ls.LiveSubmitter._write_state

    def boom(self):
        raise OSError(errno.ENOSPC, "disk full")

    monkeypatch.setattr(ls.LiveSubmitter, "_write_state", boom)
    with pytest.raises(ls.SendRefused, match="cannot persist"):
        r.submit()
    monkeypatch.setattr(ls.LiveSubmitter, "_write_state", real)
    entry = r.gov.state.pending_orders["o1"]  # the ledger's reservation survives exactly as it was
    assert entry["gas_wei_estimate"] == 5 and entry["target_block"] == 77 and entry["worst_loss_usd"] == 0.5
    assert r.send.payloads == []


def test_submit_forwards_the_eoa_balance_to_the_governor(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch, gov=make_wl_gov(tmp_path))
    r.submit(eoa_balance_wei=123_456_789)
    assert r.gov.seen_balance == 123_456_789
    d = sub(tmp_path, "nb")
    r2 = Rig(d, monkeypatch, gov=make_wl_gov(d))
    r2.submit()
    assert r2.gov.seen_balance is None  # not supplied => the Governor sees None (its floor then fails closed)
    d3 = sub(tmp_path, "plain")
    r3 = Rig(d3, monkeypatch, gov=make_legacy_gov(d3))  # a Governor without the keyword: never passed, no TypeError
    assert r3.submit(eoa_balance_wei=5).sent is True


def test_unwritable_state_aborts_before_sending(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    real = ls.LiveSubmitter._write_state

    def boom(self):
        raise OSError(errno.ENOSPC, "disk full")

    monkeypatch.setattr(ls.LiveSubmitter, "_write_state", boom)
    with pytest.raises(ls.SendRefused, match="cannot persist"):
        r.submit()
    monkeypatch.setattr(ls.LiveSubmitter, "_write_state", real)
    assert r.send.payloads == [] and r.sub.spent_upper == 0 and r.sub.in_flight is None
    assert r.gov.state.pending_orders == {} and r.sub.seen_order_ids == []


# ---------------------------------------------------------------------------
# M3: the REAL HttpTransport (requests.Session.post patched to capture)
# ---------------------------------------------------------------------------
class _Resp:
    def __init__(self, status=200, body=None, json_error=False):
        self.status_code, self._body, self._json_error = status, body, json_error

    def json(self):
        if self._json_error:
            raise ValueError("no json")
        return self._body


def _capture(monkeypatch, resp):
    calls = []

    def fake_post(self, url, **kw):
        calls.append((self, url, kw))
        return resp

    monkeypatch.setattr(requests.Session, "post", fake_post)
    return calls


def test_http_transport_never_follows_redirects_and_ignores_env(monkeypatch):
    calls = _capture(monkeypatch, _Resp(200, {"jsonrpc": "2.0", "id": 1, "result": "0x1"}))
    t = ls.HttpTransport("https://sequencer.mainnet.chain.robinhood.com", ls.LIVE_ALLOWED_SEQUENCER_HOSTS, timeout=3.0)
    res = t.post({"jsonrpc": "2.0", "id": 1, "method": "eth_blockNumber", "params": []})
    assert res.http_status == 200 and res.body["result"] == "0x1" and res.error is None
    session, url, kw = calls[0]
    assert kw["allow_redirects"] is False
    assert kw["timeout"] == 3.0
    assert "verify" not in kw and "cert" not in kw and "proxies" not in kw  # TLS verification stays at its default (on)
    assert session.verify is True and session.trust_env is False
    assert url == "https://sequencer.mainnet.chain.robinhood.com"
    assert session.headers["Content-Type"] == "application/json"
    assert json.loads(kw["data"])["method"] == "eth_blockNumber"
    t.close()


def test_http_transport_ignores_proxy_environment(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://evil.example:3128")
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", "/tmp/evil-ca.pem")
    t = ls.HttpTransport("https://rpc.mainnet.chain.robinhood.com", ls.LIVE_ALLOWED_READ_HOSTS)
    s = t._new_session()
    assert s.trust_env is False and s.verify is True
    assert s.merge_environment_settings(t.url, {}, None, None, None)["proxies"] == {}
    assert s.merge_environment_settings(t.url, {}, None, None, None)["verify"] is True


@pytest.mark.parametrize("status", [301, 302, 307, 308])
def test_redirect_is_a_failure_for_reads_and_sends(tmp_path, monkeypatch, status):
    calls = _capture(monkeypatch, _Resp(status, {"jsonrpc": "2.0", "id": 1, "result": "0x1"}))
    t = ls.HttpTransport("https://rpc.mainnet.chain.robinhood.com", ls.LIVE_ALLOWED_READ_HOSTS)
    with pytest.raises(ls.RpcError, match="http status"):
        ls.Reader(t).call("eth_blockNumber")
    # a 302 on the SEND endpoint (real HttpTransport, constructed by the submitter itself): halt, in-flight kept
    r = Rig(tmp_path, monkeypatch, send=None)
    r.sub._send_transport = ls.HttpTransport(r.cfg.sequencer_url, ls.LIVE_ALLOWED_SEQUENCER_HOSTS)
    with pytest.raises(ls.SubmitterHalted, match="send failed"):
        r.submit()
    assert r.sub.in_flight is not None and r.sub.halted in ("hash_mismatch", "unexpected_response")
    assert all(kw["allow_redirects"] is False for _, _, kw in calls)


def test_non_200_with_valid_json_is_a_failure(monkeypatch):
    for status in (201, 400, 500):
        _capture(monkeypatch, _Resp(status, {"jsonrpc": "2.0", "id": 1, "result": "0x1"}))
        t = ls.HttpTransport("https://rpc.mainnet.chain.robinhood.com", ls.LIVE_ALLOWED_READ_HOSTS)
        with pytest.raises(ls.RpcError, match="http status"):
            ls.Reader(t).call("eth_blockNumber")


def test_invalid_json_and_connection_errors_are_failures(monkeypatch):
    _capture(monkeypatch, _Resp(200, json_error=True))
    t = ls.HttpTransport("https://rpc.mainnet.chain.robinhood.com", ls.LIVE_ALLOWED_READ_HOSTS)
    res = t.post({"id": 1})
    assert res.error == "invalid_json" and res.body is None
    with pytest.raises(ls.RpcError, match="transport"):
        ls.Reader(t).call("eth_blockNumber")

    def boom(self, url, **kw):
        raise requests.ConnectionError("secret-url-should-not-leak")

    monkeypatch.setattr(requests.Session, "post", boom)
    res = t.post({"id": 1})
    assert res.error == "ConnectionError" and "secret" not in str(res)


def test_http_transport_host_check_cannot_be_bypassed_by_normalisation():
    for bad in ("https://RPC.mainnet.chain.robinhood.com.evil.com", "https://rpc.mainnet.chain.robinhood.com@evil.com",
                "https://rpc.mainnet.chain.robinhood.com\n"):
        with pytest.raises(ls.SendRefused):
            ls.HttpTransport(bad, ls.LIVE_ALLOWED_READ_HOSTS)


# ---------------------------------------------------------------------------
# minor 17: read retries (reads only)
# ---------------------------------------------------------------------------
def test_reads_are_retried_up_to_three_times(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch, read=FakeRead(fail={"eth_blockNumber": 3, "eth_getTransactionCount": 3}))
    assert r.submit().sent is True  # 3 failures then success, for both reads
    assert r.read.methods.count("eth_blockNumber") == 4 and r.read.methods.count("eth_getTransactionCount") == 4
    assert len(r.send.payloads) == 1


def test_read_failure_beyond_three_retries_halts_and_never_sends(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch, read=FakeRead(fail={"eth_blockNumber": 4}))
    with pytest.raises(ls.SubmitterHalted, match="read failed"):
        r.submit()
    assert r.read.methods.count("eth_blockNumber") == 4 and r.send.payloads == [] and r.sub.halted == "read_error"
    r2 = Rig(sub(tmp_path, "n"), monkeypatch, read=FakeRead(fail={"eth_getTransactionCount": 4}))
    with pytest.raises(ls.SubmitterHalted, match="read failed"):
        r2.submit()
    assert r2.send.payloads == [] and r2.sub.spent_upper == 0


def test_a_failed_send_is_never_retried(tmp_path, monkeypatch):
    send = FakeSend(error="ConnectTimeout")
    r = Rig(tmp_path, monkeypatch, send=send)
    with pytest.raises(ls.SubmitterHalted):
        r.submit()
    assert len(send.payloads) == 1


# ---------------------------------------------------------------------------
# minor 18: SIGTERM / SIGINT
# ---------------------------------------------------------------------------
def test_signal_writes_stop_json_and_exits(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    with pytest.raises(SystemExit) as ei:
        r.sub._on_signal(signal.SIGTERM, None)
    assert ei.value.code == 130
    rec = json.loads((Path(r.sub.out_dir) / "stop.json").read_text())
    assert rec["reason"] == "signal_SIGTERM" and rec["spent_upper_wei"] == 0
    assert stat.S_IMODE(os.lstat(Path(r.sub.out_dir) / "stop.json").st_mode) == 0o600
    with pytest.raises(ls.SubmitterHalted, match="stop requested"):
        r.submit()
    assert r.send.payloads == [] and r.read.methods == []


def test_signal_during_a_submit_is_deferred_until_the_send_is_booked(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)

    class SignalDuringSend(FakeSend):
        def post(self, payload):
            r.sub._on_signal(signal.SIGINT, None)  # arrives while the broadcast is in progress: must NOT raise here
            return super().post(payload)

    r.send = SignalDuringSend()
    r.sub._send_transport = r.send
    with pytest.raises(SystemExit):
        r.submit()
    assert len(r.send.payloads) == 1  # the send completed and was booked before exiting
    rec = json.loads((Path(r.sub.out_dir) / "stop.json").read_text())
    assert rec["reason"] == "signal_SIGINT" and rec["in_flight"]["order_id"] == "o1" and rec["spent_upper_wei"] == WORST
    assert r.state()["in_flight"]["order_id"] == "o1" and r.state()["sent"]


def test_install_signal_handlers_registers_both(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    old = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
    try:
        r.sub.install_signal_handlers()
        assert signal.getsignal(signal.SIGTERM) == r.sub._on_signal and signal.getsignal(signal.SIGINT) == r.sub._on_signal
    finally:
        for s, h in old.items():
            signal.signal(s, h)


# ---------------------------------------------------------------------------
# receipts (read-only, rate limited)
# ---------------------------------------------------------------------------
def _receipt(**over):
    rc = {"blockNumber": hex(BLOCK + 2), "status": "0x1", "gasUsed": hex(400_000), "effectiveGasPrice": hex(20_000_000),
          "gasUsedForL1": hex(1234), "l1BlockNumber": hex(26_000_000)}
    rc.update(over)
    return rc


def test_poll_receipt_parses_and_clears_in_flight(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    res = r.submit()
    r.read.receipts[res.tx_hash] = _receipt(transactionHash=res.tx_hash)
    parsed = r.sub.poll_receipt(timeout_seconds=5)
    assert parsed["status"] == 1 and parsed["gas_used"] == 400_000
    assert parsed["actual_cost_wei"] == 400_000 * 20_000_000
    assert parsed["l1_fields"]["gasUsedForL1"] == hex(1234)
    assert r.sub.in_flight is None and r.state()["in_flight"] is None


def test_poll_receipt_returns_the_raw_receipt_with_logs(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    res = r.submit()
    rc = _receipt(logs=[{"topics": ["0x01"], "data": "0x"}], transactionHash=res.tx_hash)
    r.read.receipts[res.tx_hash] = rc
    parsed = r.sub.poll_receipt(timeout_seconds=5)
    assert parsed["raw"] == rc and parsed["raw"]["logs"][0]["topics"] == ["0x01"]


def test_receipt_for_another_transaction_halts(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    res = r.submit()
    r.read.receipts[res.tx_hash] = _receipt(transactionHash="0x" + "cd" * 32)
    with pytest.raises(ls.SubmitterHalted):
        r.sub.poll_receipt(timeout_seconds=1)
    assert r.sub.halted == "malformed_receipt"


def test_poll_receipt_is_rate_limited_and_bounded(tmp_path, monkeypatch, sim_time):
    r = Rig(tmp_path, monkeypatch)
    r.submit()
    times = []
    orig = r.read.post

    def rec(payload):
        if payload["method"] == "eth_getTransactionReceipt":
            times.append(sim_time.monotonic())
        return orig(payload)

    r.read.post = rec
    t0 = sim_time.monotonic()
    assert r.sub.poll_receipt(timeout_seconds=3) is None  # never appears
    assert r.sub.in_flight is not None  # stays tracked, a human/reconciler must resolve it
    assert all(b - a >= ls.RECEIPT_MIN_INTERVAL - 1e-9 for a, b in zip(times, times[1:]))
    assert len(times) <= 3 * 10 + 1
    assert sim_time.monotonic() - t0 < 3 + 1  # bounded
    t1 = sim_time.monotonic()
    r.sub.poll_receipt(timeout_seconds=10**6)  # an absurd timeout is clamped
    assert sim_time.monotonic() - t1 <= ls.HARD_MAX_RECEIPT_SECONDS + 1


def test_receipt_reads_are_spaced_even_across_separate_polls(tmp_path, monkeypatch, sim_time):
    r = Rig(tmp_path, monkeypatch)
    r.submit()
    times = []
    orig = r.read.post

    def rec(payload):
        if payload["method"] == "eth_getTransactionReceipt":
            times.append(sim_time.monotonic())
        return orig(payload)

    r.read.post = rec
    for _ in range(20):
        r.sub.poll_receipt(timeout_seconds=0)
    assert len(times) == 20
    assert all(b - a >= ls.RECEIPT_MIN_INTERVAL - 1e-9 for a, b in zip(times, times[1:]))  # <= 10 reads/s


def test_malformed_receipt_halts(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    res = r.submit()
    r.read.receipts[res.tx_hash] = _receipt(status="banana")
    with pytest.raises(ls.SubmitterHalted):
        r.sub.poll_receipt(timeout_seconds=1)
    assert r.sub.halted == "malformed_receipt"


def test_receipt_poll_asks_for_the_in_flight_hash(tmp_path, monkeypatch):
    seen = []
    r = Rig(tmp_path, monkeypatch)
    res = r.submit()
    orig = r.read.post

    def rec(payload):
        if payload["method"] == "eth_getTransactionReceipt":
            seen.append(payload["params"])
        return orig(payload)

    r.read.post = rec
    r.sub.poll_receipt(timeout_seconds=0)
    assert seen == [[res.tx_hash]]


def test_current_block_is_the_max_of_the_submitters_own_read_and_the_callers(tmp_path, monkeypatch):
    """A load-balanced RPC may answer older than the caller's earlier read: the signer's maxBlock window must be
    checked against the HIGHER of the two."""
    r = Rig(tmp_path, monkeypatch)  # the submitter's own read says BLOCK
    with pytest.raises(SignRefused, match="maxBlockNumber"):
        r.submit(current_block=BLOCK + 10**6)  # the caller saw a (much) newer head: the window check must use it
    assert_nothing_charged(r)
    d = sub(tmp_path, "lower")
    r2 = Rig(d, monkeypatch)
    assert r2.submit(current_block=BLOCK - 5).sent is True  # a caller value below the own read changes nothing


def test_release_start_halt_never_lifts_a_halt_while_a_tx_is_still_in_flight_V10(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    assert r.submit().sent is True and r.sub.in_flight is not None  # a charged, unresolved transaction
    r.sub.halted = "in_flight_unresolved_at_start"
    r.sub._write_state()
    assert r.sub.release_start_halt() is False and r.sub.halted == "in_flight_unresolved_at_start"
    assert r.state()["halted"] == "in_flight_unresolved_at_start"  # and nothing was persisted as lifted
    # once the slot is empty (receipt booked) the same halt IS lifted, and only that halt
    r.sub.in_flight = None
    r.sub._write_state()
    assert r.sub.release_start_halt() is True and r.sub.halted is None and r.state()["halted"] is None
    r.sub.halted = "send_refused_after_charge"
    assert r.sub.release_start_halt() is False and r.sub.halted == "send_refused_after_charge"  # other halts need a human
