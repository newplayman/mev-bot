"""R20-LIVE-SIGN: offline tests for tools/live/live_submitter.py.

No network: socket.connect and HttpTransport.post are patched to fail, and every transport used here is an
in-memory fake. NOTE: the live path is exercised ONLY against those fakes (that is how the key checks,
charge-then-send ordering and failure handling are tested); nothing here can reach a real endpoint."""
from __future__ import annotations

import argparse
import ast
import json
import os
import socket
import stat
from pathlib import Path
from typing import Any, Dict, Optional

import pytest
from eth_account import Account
from eth_utils import keccak

from tools.live import live_submitter as ls
from tools.live.executor_signer import SignRefused
from tools.live.governor import Governor, GovernorConfig
from tools.live._live_test_support import (
    BLOCK, MAX_AMOUNT, NOW, SIGN_KW, USDG, FakeOrder, FakeRead, FakeSend, calldata, make_signer,
)

ROOT = Path(__file__).resolve().parent.parent.parent
GOOD_ENV = {"RH_LIVE_ARMED": "1"}
WORST = SIGN_KW["gas_limit"] * SIGN_KW["max_fee_per_gas"]  # 1.5e14 wei


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("network access attempted in an offline test")

    monkeypatch.setattr(socket.socket, "connect", boom)
    monkeypatch.setattr(ls.HttpTransport, "post", boom)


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
    def __init__(self, tmp_path: Path, mode: str = "live", env: Optional[Dict[str, str]] = None, cli: bool = True,
                 gov: Any = "default", send: Optional[FakeSend] = None, read: Optional[FakeRead] = None,
                 max_spend: int = ls.DEFAULT_MAX_SPEND_WEI, out: str = "out", **cfg_kw: Any) -> None:
        self.tmp = tmp_path
        self.kill = tmp_path / "LIVE_STOP"
        self.send = send if send is not None else FakeSend()
        self.read = read if read is not None else FakeRead()
        self.gov = make_gov(tmp_path) if gov == "default" else gov
        self.clock = ls.SimClock(epoch=float(NOW))
        self.signer = make_signer()
        self.cfg = ls.SubmitterConfig(
            out_dir=str(tmp_path / out), mode=mode, i_understand_this_sends_real_transactions=cli,
            kill_file=str(self.kill), max_spend_wei=max_spend, **cfg_kw,
        )
        self.env = dict(GOOD_ENV) if env is None else env
        self.sub = ls.LiveSubmitter(
            self.cfg, self.signer, governor=self.gov, send_transport=self.send, read_transport=self.read,
            clock=self.clock, env=self.env,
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
        return json.loads((Path(self.sub.out_dir) / "state.json").read_text())


def assert_nothing_charged(r: Rig) -> None:
    assert r.send.payloads == []
    assert r.sub.spent_upper == 0 and r.sub.in_flight is None and r.sub.n_sent == 0
    if r.gov is not None:
        assert r.gov.state.pending_orders == {} and r.gov.state.daily_gas_wei_reserved == 0
    assert not (Path(r.sub.out_dir) / "state.json").exists()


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
    lines = src.splitlines()
    for i, line in enumerate(lines, 1):
        if "eth_sendRawTransaction" in line:
            assert fn_node.lineno <= i <= fn_node.end_lineno, f"broadcast literal outside _send_raw at line {i}"
    for banned in ("eth_sendTransaction", "eth_sign", "personal_sign", "os.environ.get(\"PRIVATE", "argv_key"):
        assert banned not in src
    # no other module in tools/live may carry the literals either (the probe branch's code is not ours)
    for other in ("executor_signer.py", "signer.py", "submitter.py", "arbplan.py", "governor.py"):
        assert "eth_sendRawTransaction" not in (ROOT / "tools" / "live" / other).read_text()


def test_send_transport_only_touched_in_init_and_send_raw():
    tree = ast.parse((ROOT / "tools" / "live" / "live_submitter.py").read_text())
    users = set()

    def walk(node: ast.AST, fn: Optional[str]) -> None:
        if isinstance(node, ast.FunctionDef):
            fn = node.name
        if isinstance(node, ast.Attribute) and node.attr == "_send_transport":
            users.add(fn)
        for c in ast.iter_child_nodes(node):
            walk(c, fn)

    walk(tree, None)
    assert users == {"__init__", "_send_raw"}


def test_reader_allowlist_and_refusals():
    assert ls.READ_ONLY_METHODS >= {
        "eth_call", "eth_estimateGas", "eth_getTransactionReceipt", "eth_getTransactionCount", "eth_blockNumber", "eth_getBalance",
    }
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
    r = ls.Reader(FakeRead())
    for m in ("eth_sendRawTransaction", "eth_sendRawTransactionConditional", "eth_sendTransaction", "eth_sign", "personal_sign",
              "debug_traceCall", "eth_getLogs"):
        with pytest.raises(ls.RpcError):
            r.call(m, [])
    assert r.call("eth_blockNumber") == hex(BLOCK)


# ---------------------------------------------------------------------------
# endpoints / config
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "url",
    [
        "http://sequencer.mainnet.chain.robinhood.com",
        "https://sequencer.mainnet.chain.robinhood.com.evil.com",
        "https://evil.com@sequencer.mainnet.chain.robinhood.com",
        "https://sequencer.mainnet.chain.robinhood.com@evil.com",
        "https://sequencer.mainnet.chain.robinhood.com:8443",
        "https://example.com",
        "https://sequencer.mainnet.chain.robinhood.com/x?k=v",
        "",
    ],
)
def test_sequencer_host_allowlist(url, tmp_path):
    with pytest.raises(ls.SendRefused):
        ls.SubmitterConfig(out_dir=str(tmp_path / "o"), sequencer_url=url)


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
    with pytest.raises(ls.SendRefused):
        ls.SubmitterConfig(out_dir=str(tmp_path / "o"), max_spend_wei=0)


def test_cli_flag_parsing(tmp_path):
    p = argparse.ArgumentParser()
    ls.add_cli_arguments(p)
    a = p.parse_args(["--mode", "live", "--i-understand-this-sends-real-transactions"])
    c = ls.config_from_args(a, str(tmp_path / "o"))
    assert c.mode == "live" and c.i_understand_this_sends_real_transactions is True
    c = ls.config_from_args(p.parse_args(["--mode", "live"]), str(tmp_path / "o"))
    assert c.i_understand_this_sends_real_transactions is False
    assert ls.config_from_args(p.parse_args([]), str(tmp_path / "o")).mode == "refuse"  # default is refuse
    with pytest.raises(SystemExit):
        p.parse_args(["--mode", "yolo"])


def test_out_dir_must_be_private(tmp_path):
    d = tmp_path / "wide"
    d.mkdir()
    os.chmod(d, 0o755)
    with pytest.raises(ls.SendRefused, match="0700"):
        Rig(tmp_path, out="wide")
    real = tmp_path / "real"
    real.mkdir(mode=0o700)
    os.symlink(real, tmp_path / "lnk")
    with pytest.raises(ls.SendRefused, match="symlink"):
        Rig(tmp_path, out="lnk")


# ---------------------------------------------------------------------------
# dry_sign / refuse
# ---------------------------------------------------------------------------
def test_dry_sign_writes_private_file_and_touches_nothing_else(tmp_path):
    send, read = FakeSend(), FakeRead()
    clock = ls.SimClock(epoch=float(NOW))
    cfg = ls.SubmitterConfig(out_dir=str(tmp_path / "o"), mode="dry_sign", kill_file=str(tmp_path / "K"))
    signer = make_signer()
    sub = ls.LiveSubmitter(cfg, signer, send_transport=send, clock=clock, env=GOOD_ENV)  # no reader: fully offline
    res = sub.submit(calldata(), order_id="d1", nonce=3, gas_limit=1_000_000, max_fee_per_gas=10**8,
                     max_priority_fee_per_gas=0, current_block=BLOCK)
    assert res.sent is False and res.mode == "dry_sign" and res.signed_path
    assert send.payloads == [] and read.methods == []
    st = os.lstat(res.signed_path)
    assert stat.S_IMODE(st.st_mode) == 0o600
    assert stat.S_IMODE(os.stat(os.path.dirname(res.signed_path)).st_mode) == 0o700
    rec = json.loads(Path(res.signed_path).read_text())
    assert rec["NOT_BROADCAST"] is True and rec["to"] == signer.executor_address
    assert Account.recover_transaction(bytes.fromhex(rec["raw_tx"][2:])) == signer.address
    assert sub.spent_upper == 0 and sub.in_flight is None
    with pytest.raises(FileExistsError):  # same tx again: never overwrite a signed artefact
        sub.submit(calldata(), order_id="d1", nonce=3, gas_limit=1_000_000, max_fee_per_gas=10**8,
                   max_priority_fee_per_gas=0, current_block=BLOCK)


def test_dry_sign_needs_current_block_when_offline(tmp_path):
    cfg = ls.SubmitterConfig(out_dir=str(tmp_path / "o"), mode="dry_sign", kill_file=str(tmp_path / "K"))
    sub = ls.LiveSubmitter(cfg, make_signer(), clock=ls.SimClock(epoch=float(NOW)), env=GOOD_ENV)
    with pytest.raises(ls.SendRefused, match="current_block"):
        sub.submit(calldata(), order_id="d1", nonce=3, gas_limit=1_000_000, max_fee_per_gas=10**8, max_priority_fee_per_gas=0)


def test_refuse_mode_runs_full_flow_and_refuses_at_send_raw(tmp_path):
    r = Rig(tmp_path, mode="refuse", env={}, cli=False, gov=make_gov(tmp_path, live=False))
    with pytest.raises(ls.SendRefused, match="mode is 'refuse'"):
        r.submit()
    assert r.send.payloads == []
    # the flow DID run: it read the head block + pending nonce, and the Governor evaluated (audit log written)
    assert r.read.methods == ["eth_blockNumber", "eth_getTransactionCount"]
    assert (tmp_path / "gov_audit.jsonl").exists()
    assert_nothing_charged(r)
    assert r.sub.halted is None  # a refusal is not a halt


def test_refuse_mode_still_enforces_signer_and_nonce_and_kill(tmp_path):
    r = Rig(tmp_path, mode="refuse", gov=None)
    with pytest.raises(SignRefused):
        r.submit(data=calldata(min_profit=0))
    r.read.pending = 99
    with pytest.raises(ls.NonceMismatch):
        r.submit()
    r2 = Rig(sub(tmp_path, "x"), mode="refuse", gov=None)
    r2.kill.write_text("stop")
    with pytest.raises(ls.SendRefused, match="kill file"):
        r2.submit()


# ---------------------------------------------------------------------------
# the four keys
# ---------------------------------------------------------------------------
KEY_CASES = {
    "mode_not_live": dict(mode="refuse"),
    "env_missing": dict(env={}),
    "env_wrong_value": dict(env={"RH_LIVE_ARMED": "true"}),
    "env_zero": dict(env={"RH_LIVE_ARMED": "0"}),
    "cli_flag_missing": dict(cli=False),
    "governor_missing": dict(gov=None),
}


@pytest.mark.parametrize("name", sorted(KEY_CASES))
def test_missing_any_key_refuses_before_anything_is_charged(tmp_path, name):
    r = Rig(tmp_path, **KEY_CASES[name])
    with pytest.raises(ls.SendRefused):
        r.submit()
    assert_nothing_charged(r)
    if name != "mode_not_live":  # refuse mode intentionally runs the (read-only) flow up to the choke point
        assert r.read.methods == []  # live with a missing key is refused before even reading the chain
    with pytest.raises(ls.SendRefused):  # and the choke point itself refuses independently
        r.sub._send_raw(b"\x02\x01")
    assert r.send.payloads == []


@pytest.mark.parametrize("env_flag,config_flag", [(False, True), (True, False), (False, False)])
def test_governor_live_trading_needs_both_governor_flags(tmp_path, env_flag, config_flag):
    gov = make_gov(tmp_path, env_flag=env_flag, config_flag=config_flag)
    r = Rig(tmp_path, gov=gov)
    with pytest.raises(ls.SendRefused, match="Governor LIVE_TRADING"):
        r.submit()
    assert_nothing_charged(r)
    with pytest.raises(ls.SendRefused):
        r.sub._send_raw(b"\x02\x01")
    assert r.send.payloads == []


def test_each_key_is_independent_in_send_raw(tmp_path):
    r = Rig(tmp_path)
    r.sub._require_keys()  # control: all four turned => no refusal
    assert r.sub._refusal_reasons() == []
    r.env.pop("RH_LIVE_ARMED")
    assert len(r.sub._refusal_reasons()) == 1
    r.env["RH_LIVE_ARMED"] = "1"
    r.gov.config.live_trading_config_flag = False
    assert len(r.sub._refusal_reasons()) == 1


def test_env_is_read_at_call_time_not_cached(tmp_path):
    r = Rig(tmp_path)
    r.env["RH_LIVE_ARMED"] = "0"
    with pytest.raises(ls.SendRefused):
        r.submit()
    r.env["RH_LIVE_ARMED"] = "1"
    assert r.submit().sent is True


def test_governor_must_allow_the_order(tmp_path):
    r = Rig(tmp_path)
    with pytest.raises(ls.SendRefused, match="Governor did not allow"):
        r.submit(order=FakeOrder(flashloan_amount_wei=10**12))  # far above the Governor's per-trade borrow cap
    assert_nothing_charged(r)
    r2 = Rig(sub(tmp_path, "b"))
    with pytest.raises(ls.SendRefused, match="requires a Governor and an order"):
        r2.submit(order=None)
    assert r2.send.payloads == []


# ---------------------------------------------------------------------------
# live path (fake transports only)
# ---------------------------------------------------------------------------
def test_live_happy_path_with_fake_transport(tmp_path):
    r = Rig(tmp_path)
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
    assert stat.S_IMODE(os.lstat(Path(r.sub.out_dir) / "state.json").st_mode) == 0o600
    # read side only used read methods
    assert set(r.read.methods) <= ls.READ_ONLY_METHODS


def test_charge_then_send_ordering(tmp_path):
    r = Rig(tmp_path)
    seen: Dict[str, Any] = {}

    class Spy(FakeSend):
        def post(self, payload):
            seen["in_flight"] = r.sub.in_flight
            seen["spent"] = r.sub.spent_upper
            seen["reserved"] = r.gov.state.daily_gas_wei_reserved
            seen["on_disk"] = json.loads((Path(r.sub.out_dir) / "state.json").read_text())
            return super().post(payload)

    r.send = Spy()
    r.sub._send_transport = r.send
    r.submit()
    assert seen["in_flight"] is not None and seen["spent"] == WORST and seen["reserved"] == WORST
    assert seen["on_disk"]["spent_upper_wei"] == WORST and seen["on_disk"]["in_flight"] is not None


def test_only_one_in_flight(tmp_path):
    r = Rig(tmp_path)
    r.submit()
    r.read.pending = 8
    with pytest.raises(ls.SendRefused, match="in flight"):
        r.submit(order_id="o2", nonce=8)
    assert len(r.send.payloads) == 1


def test_spend_cap_is_enforced_before_send(tmp_path):
    r = Rig(tmp_path, max_spend=WORST - 1)
    with pytest.raises(ls.SpendCapExceeded):
        r.submit()
    assert_nothing_charged(r)
    r = Rig(sub(tmp_path, "ok"))
    r.sub.spent_upper = r.cfg.max_spend_wei - WORST  # exactly at the cap after this tx: allowed
    assert r.submit().sent is True
    assert r.sub.spent_upper == r.cfg.max_spend_wei


def test_cumulative_spend_persists_across_restart(tmp_path):
    r = Rig(tmp_path, max_spend=WORST)
    r.submit()
    r.sub.poll_receipt(timeout_seconds=0)  # nothing yet: stays in flight
    r.sub.in_flight = None  # a human resolved it
    r.sub.halted = None
    r.sub._write_state()
    sub2 = ls.LiveSubmitter(r.cfg, r.signer, governor=r.gov, send_transport=FakeSend(), read_transport=FakeRead(pending=8),
                            clock=r.clock, env=r.env)
    assert sub2.spent_upper == WORST
    with pytest.raises(ls.SpendCapExceeded):
        sub2.submit(calldata(), order_id="o2", order=FakeOrder(), nonce=8, gas_limit=1_500_000, max_fee_per_gas=10**8,
                    max_priority_fee_per_gas=0)


def test_governor_gas_caps_are_enforced(tmp_path):
    r = Rig(tmp_path, gov=make_gov(tmp_path, per_trade=WORST - 1))
    with pytest.raises(ls.SpendCapExceeded, match="per-trade"):
        r.submit()
    assert_nothing_charged(r)
    d = sub(tmp_path, "d")
    r = Rig(d)
    r.gov = make_gov(d, per_day=WORST + 5)
    r.sub.governor = r.gov
    r.gov.state.daily_gas_wei_used = 10
    with pytest.raises(ls.SpendCapExceeded, match="daily"):
        r.submit()
    assert r.send.payloads == []


def test_kill_file_checked_before_signing_and_before_send(tmp_path):
    r = Rig(tmp_path)
    r.kill.write_text("stop")
    spy = []
    real = r.signer.sign_execute_arb
    r.sub.signer = type("S", (), {"sign_execute_arb": lambda self, *a, **k: spy.append(1) or real(*a, **k), "address": r.signer.address})()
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

    r2 = Rig(d, read=KillOnNonce())
    with pytest.raises(ls.SendRefused, match="before send"):
        r2.submit()
    assert r2.send.payloads == [] and r2.sub.spent_upper == 0 and r2.sub.in_flight is None
    assert r2.gov.state.pending_orders == {}


def test_nonce_mismatch_stops_and_persists_halt(tmp_path):
    for pending in (8, 6):
        r = Rig(sub(tmp_path, f"n{pending}"), read=FakeRead(pending=pending))
        with pytest.raises(ls.NonceMismatch):
            r.submit()
        assert r.send.payloads == [] and r.sub.spent_upper == 0 and r.gov.state.pending_orders == {}
        assert r.sub.halted == "nonce_mismatch"
        with pytest.raises(ls.SubmitterHalted):
            r.submit()
        # a restarted process on the same out_dir stays halted until a human clears the state file
        sub2 = ls.LiveSubmitter(r.cfg, r.signer, governor=r.gov, send_transport=FakeSend(), read_transport=FakeRead(),
                                clock=r.clock, env=r.env)
        with pytest.raises(ls.SubmitterHalted):
            sub2.submit(calldata(), order_id="o2", order=FakeOrder(), nonce=7, gas_limit=1_500_000, max_fee_per_gas=10**8,
                        max_priority_fee_per_gas=0)


def test_signer_refusal_charges_nothing(tmp_path):
    r = Rig(tmp_path)
    with pytest.raises(SignRefused):
        r.submit(data=calldata(min_profit=0))
    with pytest.raises(SignRefused):
        r.submit(gas_limit=10**9)
    assert_nothing_charged(r)


def test_order_id_validation(tmp_path):
    r = Rig(tmp_path)
    for bad in ("", "a b", "../x", "x" * 81, None, 5):
        with pytest.raises(ls.SendRefused):
            r.submit(order_id=bad)
    assert_nothing_charged(r)


# ---------------------------------------------------------------------------
# conditional transactions
# ---------------------------------------------------------------------------
def test_conditional_send_uses_conditional_method_inside_send_raw(tmp_path):
    r = Rig(tmp_path)
    opts = {"timestampMax": NOW + 20}
    res = r.submit(options=opts)
    p = r.send.payloads[0]
    assert p["method"] == "eth_sendRawTransactionConditional" and p["params"][1] == opts
    assert res.note == "eth_sendRawTransactionConditional"


def test_plain_send_when_no_timestamp_max(tmp_path):
    for opts in (None, {}):
        r = Rig(sub(tmp_path, "p" + str(len(str(opts)))))
        r.submit(options=opts)
        assert r.send.payloads[0]["method"] == "eth_sendRawTransaction"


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
    ],
)
def test_bad_conditional_options_refused_before_charge(tmp_path, opts):
    r = Rig(tmp_path)
    with pytest.raises(ls.SendRefused):
        r.submit(options=opts)
    assert_nothing_charged(r)


def test_send_raw_itself_refuses_bad_options(tmp_path):
    r = Rig(tmp_path)
    with pytest.raises(ls.SendRefused):
        r.sub._send_raw(b"\x02\x01", {"blockNumberMax": 1})
    assert r.send.payloads == []


# ---------------------------------------------------------------------------
# failures stop everything; nothing is ever retried
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "send,reason",
    [
        (FakeSend(reply={"error": {"code": -32000, "message": "nonce too low"}}), "nonce_conflict"),
        (FakeSend(reply={"error": {"code": -32000, "message": "address blocked by compliance"}}), "compliance_reject"),
        (FakeSend(reply={"error": {"code": -32000, "message": "insufficient funds"}}), "send_rejected"),
        (FakeSend(error="ConnectTimeout"), "transport_error"),
        (FakeSend(reply={"result": "0x" + "ab" * 32}), "hash_mismatch"),
        (FakeSend(reply={"foo": 1}), "unexpected_response"),
        (FakeSend(reply={"result": "0x" + "ab" * 32}, http_status=502), "hash_mismatch"),
    ],
)
def test_any_unexpected_send_outcome_halts_without_retry(tmp_path, send, reason):
    r = Rig(tmp_path, send=send)
    with pytest.raises(ls.SubmitterHalted, match=reason):
        r.submit()
    assert len(send.payloads) == 1  # exactly one attempt
    assert r.sub.halted == reason and r.sub.in_flight is not None  # may be on chain: stays tracked
    with pytest.raises(ls.SubmitterHalted):
        r.submit(order_id="o2")
    assert len(send.payloads) == 1  # still one: no automatic retry, no further sends
    assert r.state()["halted"] == reason


def test_exception_in_transport_halts(tmp_path):
    class Boom(FakeSend):
        def post(self, payload):
            self.payloads.append(payload)
            raise RuntimeError("kaboom")

    send = Boom()
    r = Rig(tmp_path, send=send)
    with pytest.raises(ls.SubmitterHalted, match="RuntimeError"):
        r.submit()
    assert len(send.payloads) == 1 and r.sub.halted.startswith("unexpected_error")
    with pytest.raises(ls.SubmitterHalted):
        r.submit(order_id="o2")
    assert len(send.payloads) == 1


def test_corrupt_state_or_unresolved_in_flight_at_start_halts(tmp_path):
    r = Rig(tmp_path)
    r.submit()  # leaves in_flight in state.json
    sub2 = ls.LiveSubmitter(r.cfg, r.signer, governor=r.gov, send_transport=FakeSend(), read_transport=FakeRead(),
                            clock=r.clock, env=r.env)
    assert sub2.halted == "in_flight_unresolved_at_start"
    (Path(r.sub.out_dir) / "state.json").write_text("{not json")
    sub3 = ls.LiveSubmitter(r.cfg, r.signer, governor=r.gov, send_transport=FakeSend(), read_transport=FakeRead(),
                            clock=r.clock, env=r.env)
    assert sub3.halted == "state_file_corrupt"


# ---------------------------------------------------------------------------
# receipts (read-only, rate limited)
# ---------------------------------------------------------------------------
def _receipt(**over):
    rc = {"blockNumber": hex(BLOCK + 2), "status": "0x1", "gasUsed": hex(400_000), "effectiveGasPrice": hex(20_000_000),
          "gasUsedForL1": hex(1234), "l1BlockNumber": hex(26_000_000)}
    rc.update(over)
    return rc


def test_poll_receipt_parses_and_clears_in_flight(tmp_path):
    r = Rig(tmp_path)
    res = r.submit()
    r.read.receipts[res.tx_hash] = _receipt()
    parsed = r.sub.poll_receipt(timeout_seconds=5)
    assert parsed["status"] == 1 and parsed["gas_used"] == 400_000
    assert parsed["actual_cost_wei"] == 400_000 * 20_000_000
    assert parsed["l1_fields"]["gasUsedForL1"] == hex(1234)
    assert r.sub.in_flight is None and r.state()["in_flight"] is None


def test_poll_receipt_is_rate_limited_and_bounded(tmp_path):
    r = Rig(tmp_path)
    r.submit()
    times = []
    orig = r.read.post

    def rec(payload):
        if payload["method"] == "eth_getTransactionReceipt":
            times.append(r.clock.monotonic())
        return orig(payload)

    r.read.post = rec
    t0 = r.clock.monotonic()
    assert r.sub.poll_receipt(timeout_seconds=3) is None  # never appears
    assert r.sub.in_flight is not None  # stays tracked, a human/reconciler must resolve it
    assert all(b - a >= ls.RECEIPT_MIN_INTERVAL - 1e-9 for a, b in zip(times, times[1:]))
    assert len(times) <= 3 * 10 + 1
    assert r.clock.monotonic() - t0 < 3 + 1  # bounded
    # an absurd timeout is clamped
    t1 = r.clock.monotonic()
    r.sub.poll_receipt(timeout_seconds=10**6)
    assert r.clock.monotonic() - t1 <= ls.HARD_MAX_RECEIPT_SECONDS + 1


def test_receipt_reads_are_spaced_even_across_separate_polls(tmp_path):
    r = Rig(tmp_path)
    r.submit()
    times = []
    orig = r.read.post

    def rec(payload):
        if payload["method"] == "eth_getTransactionReceipt":
            times.append(r.clock.monotonic())
        return orig(payload)

    r.read.post = rec
    for _ in range(20):
        r.sub.poll_receipt(timeout_seconds=0)
    assert len(times) == 20
    assert all(b - a >= ls.RECEIPT_MIN_INTERVAL - 1e-9 for a, b in zip(times, times[1:]))  # <= 10 reads/s


def test_malformed_receipt_halts(tmp_path):
    r = Rig(tmp_path)
    res = r.submit()
    r.read.receipts[res.tx_hash] = _receipt(status="banana")
    with pytest.raises(ls.SubmitterHalted):
        r.sub.poll_receipt(timeout_seconds=1)
    assert r.sub.halted == "malformed_receipt"


# ---------------------------------------------------------------------------
# R20-LIVE-RUN integration changes
# ---------------------------------------------------------------------------
def test_run_get_code_is_on_the_read_allow_list_and_broadcast_is_not():
    assert "eth_getCode" in ls.READ_ONLY_METHODS
    assert not {"eth_sendRawTransaction", "eth_sendRawTransactionConditional", "eth_sendTransaction"} & ls.READ_ONLY_METHODS


def test_run_rpc_error_carries_the_revert_data():
    class T:
        def post(self, payload):
            return ls.TransportResult(200, {"jsonrpc": "2.0", "id": 1, "error": {"code": 3, "message": "execution reverted", "data": "0x08c379a0"}}, None)

    with pytest.raises(ls.RpcError) as e:
        ls.Reader(T()).call("eth_call", [{}, "latest"])
    assert e.value.data == "0x08c379a0" and e.value.code == 3 and e.value.kind == "rpc"


def test_run_poll_receipt_returns_the_raw_receipt_for_event_parsing(tmp_path):
    r = Rig(tmp_path)
    res = r.submit()
    rc = _receipt(logs=[{"topics": ["0x01"], "data": "0x"}])
    r.read.receipts[res.tx_hash] = rc
    assert r.sub.poll_receipt(timeout_seconds=5)["raw"] == rc


def test_run_submit_forwards_the_eoa_balance_to_the_governor(tmp_path):
    r = Rig(tmp_path)
    seen = {}
    orig = r.gov.evaluate

    def spy(order, order_id, **kw):
        seen.update(kw)
        return orig(order, order_id, **kw)

    r.gov.evaluate = spy
    r.submit(eoa_balance_wei=123_456_789)
    assert seen == {"eoa_balance_wei": 123_456_789}


def test_run_charge_keeps_the_callers_worst_loss_and_target_block(tmp_path):
    r = Rig(tmp_path)
    r.gov.reserve("o1", 5, 77, worst_loss_usd=0.5)  # the ledger's reservation, made before the send
    r.submit()
    entry = r.gov.state.pending_orders["o1"]
    assert entry["worst_loss_usd"] == 0.5 and entry["target_block"] == 77
    assert entry["gas_wei_estimate"] == 1_500_000 * 10**8  # replaced by the exact worst-case charge
