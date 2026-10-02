# TEST_FIXTURE_ONLY
"""
tools/live/test_latency_probe.py -- unit tests for tools/live/latency_probe.py.

EVERYTHING here is mocked: no socket is ever opened, no real key is used, nothing is
broadcast. Keys used are throw-away values generated inside pytest tmp dirs by the
tests themselves (never funded, never persisted outside tmp). The "sequencer" is a
FakeSendTransport, the read RPC a FakeChain behind the real Reader, time is SimClock.

eth_account is NOT a declared repo dependency (requirements-dev.txt); tests that need
real signing / keystore / key generation use pytest.importorskip("eth_account").
"""
from __future__ import annotations

import argparse
import ast
import base64
import copy
import json
import logging
import os
import pickle
import stat
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

import tools.live.latency_probe as lp
from tools.shadow import seq_feed

ADDR = "0x" + "11" * 20
GAS_PRICE = 20_000_000  # 0.02 gwei
MAX_FEE = 30_000_000  # gasPrice * 1.5 headroom
WORST = 21000 * MAX_FEE


def keccak(b: bytes) -> str:
    return "0x" + seq_feed._keccak256(b).hex()


# ---------------------------------------------------------------------------
# fakes
# ---------------------------------------------------------------------------
class FakeChain:
    def __init__(self, **kw: Any) -> None:
        self.chain_id = kw.get("chain_id", 4663)
        self.gas_price = kw.get("gas_price", GAS_PRICE)
        self.prio = kw.get("prio", 0)
        self.nonce = kw.get("nonce", 7)
        self.pending_extra = kw.get("pending_extra", 0)  # pending-only txs present at start
        self.balance = kw.get("balance", 5 * 10**15)
        self.block = kw.get("block", 5000)
        self.estimate: Optional[int] = kw.get("estimate", 21000)
        self.sent: List[str] = []
        self.no_receipts = kw.get("no_receipts", False)
        self.pending_lag = 0  # next N "pending" nonce reads return nonce-1 (read-node lag)
        self.read_calls: List[str] = []
        self.receipt_override: Any = kw.get("receipt_override")  # callable(hash) -> anything

        self.storage: Dict[Tuple[str, str], str] = kw.get("storage", {})
        self.logs: List[Dict[str, Any]] = kw.get("logs", [])

    def accept(self, h: str) -> None:
        self.balance -= 21000 * GAS_PRICE  # what the real receipt (gasUsed * effectiveGasPrice) would cost
        self.nonce += 1
        self.sent.append(h)

    def get_storage(self, addr: str, slot: str) -> str:
        return self.storage.get((addr.lower(), slot.lower()), "0x" + "0" * 64)

    def get_logs(self, filter_obj: Dict[str, Any]) -> List[Dict[str, Any]]:
        return self.logs

    def receipt(self, h: str) -> Any:
        if self.receipt_override is not None and h in self.sent:
            return self.receipt_override(h)
        if self.no_receipts or h not in self.sent:
            return None
        i = self.sent.index(h)
        return {
            "blockNumber": hex(1000 + i // 3), "transactionIndex": hex(i % 3), "gasUsed": hex(21000),
            "effectiveGasPrice": hex(GAS_PRICE), "status": "0x1", "gasUsedForL1": "0x1f4", "l1BlockNumber": "0x99",
        }


class FakeReadTransport:
    def __init__(self, chain: FakeChain, clock: Optional[lp.SimClock] = None) -> None:
        self.chain = chain
        self.clock = clock
        self.receipt_times: List[float] = []

    def post(self, payload: Dict[str, Any], fresh: bool = False) -> lp.TransportResult:
        c, m, p = self.chain, payload["method"], payload["params"]
        c.read_calls.append(m)
        if m == "eth_getTransactionReceipt" and self.clock is not None:
            self.receipt_times.append(self.clock.monotonic())
        if m == "eth_chainId":
            r: Any = hex(c.chain_id)
        elif m == "eth_gasPrice":
            r = hex(c.gas_price)
        elif m == "eth_maxPriorityFeePerGas":
            r = hex(c.prio)
        elif m == "eth_getTransactionCount":
            lag = 0
            if p[1] == "pending" and c.pending_lag > 0:
                c.pending_lag -= 1
                lag = -1
            r = hex(c.nonce + lag + (c.pending_extra if p[1] == "pending" else 0))
        elif m == "eth_getBalance":
            r = hex(c.balance)
        elif m == "eth_blockNumber":
            r = hex(c.block)
        elif m == "eth_estimateGas":
            if c.estimate is None:
                return lp.TransportResult(200, {"jsonrpc": "2.0", "id": 1, "error": {"code": -32000, "message": "x"}}, None, "reused")
            r = hex(c.estimate)
        elif m == "eth_getTransactionReceipt":
            r = c.receipt(p[0])
        elif m == "eth_getStorageAt":
            r = c.get_storage(p[0], p[1])
        elif m == "eth_getLogs":
            r = c.get_logs(p[0])
        else:
            raise AssertionError(f"unexpected read method {m}")
        return lp.TransportResult(200, {"jsonrpc": "2.0", "id": 1, "result": r}, None, "reused")


class FakeSendTransport:
    """Stand-in for the sequencer. script(idx, payload, self) may return a TransportResult."""

    def __init__(self, clock: lp.SimClock, chain: FakeChain, watcher: Optional[lp.FeedWatcher] = None,
                 rtt: float = 0.004, fresh_extra: float = 0.040, feed_delay: Optional[float] = None,
                 rtts: Optional[List[float]] = None, script: Any = None) -> None:
        self.clock, self.chain, self.watcher = clock, chain, watcher
        self.rtt, self.fresh_extra, self.feed_delay, self.rtts, self.script = rtt, fresh_extra, feed_delay, rtts, script
        self.calls: List[Any] = []
        self.send_chain_id = 4663
        self.mode = "sendonly"  # how the sequencer answers eth_chainId (see _chain_id_response)
        self.stray_methods: List[str] = []
        self.chain_id_fresh: List[bool] = []

    def _chain_id_response(self) -> lp.TransportResult:
        m = self.mode
        if m == "sendonly":  # what sequencer.mainnet.chain.robinhood.com really does
            return err_code(-32601, "the method eth_chainId does not exist/is not available")
        if m == "result":
            return lp.TransportResult(200, {"jsonrpc": "2.0", "id": 1, "result": hex(self.send_chain_id)}, None, "reused")
        if m == "unreachable":
            return lp.TransportResult(None, None, "ConnectTimeout", "new")
        if m == "http500":
            return lp.TransportResult(500, None, None, "reused")
        if m == "http403_method_missing":
            return err_code(-32601, "the method eth_chainId does not exist/is not available", status=403)
        if m == "other_error":
            return err_code(-32000, "rate limit exceeded")
        if m == "bad_json":
            return lp.TransportResult(200, None, "invalid_json", "reused")
        raise AssertionError(m)

    def post(self, payload: Dict[str, Any], fresh: bool = False) -> lp.TransportResult:
        if payload["method"] == "eth_chainId":  # preflight cross-check of the send endpoint
            self.chain_id_calls = getattr(self, "chain_id_calls", 0) + 1
            self.chain_id_fresh.append(fresh)
            self.clock.advance(self.rtt + (self.fresh_extra if fresh else 0.0))
            return self._chain_id_response()
        if payload["method"] not in ("eth_sendRawTransaction", "eth_sendRawTransactionConditional"):
            self.stray_methods.append(payload["method"])  # the real sequencer serves send methods only
            return err_code(-32601, f"the method {payload['method']} does not exist/is not available")
        self.calls.append((payload, fresh))
        idx = len(self.calls)
        t0 = self.clock.monotonic()
        rtt = (self.rtts[idx - 1] if self.rtts else self.rtt) + (self.fresh_extra if fresh else 0.0)
        if self.script:
            r = self.script(idx, payload, self)
            if r is not None:
                self.clock.advance(rtt)
                return r
        conn = "new" if (fresh or idx == 1) else "reused"
        method = payload["method"]
        raw = bytes.fromhex(payload["params"][0][2:])
        h = keccak(raw)
        if method.endswith("Conditional"):
            body: Dict[str, Any] = {"jsonrpc": "2.0", "id": 1, "error": {"code": -32003, "message": "TimestampMax condition not met"}}
        else:
            self.chain.accept(h)
            body = {"jsonrpc": "2.0", "id": 1, "result": h}
            if self.feed_delay is not None and self.watcher is not None:
                self.clock._mono = t0 + self.feed_delay
                self.watcher.on_tx_hashes(self.chain.nonce, [h])
                self.clock._mono = t0
        self.clock.advance(rtt)
        return lp.TransportResult(200, body, None, conn)


class FakeSigner:
    address = ADDR

    def __init__(self) -> None:
        self.signed: List[Dict[str, Any]] = []

    def sign_self_transfer(self, nonce: int, max_fee: int, max_prio: int, gas: int):
        tx = {"type": 2, "chainId": 4663, "nonce": nonce, "to": ADDR, "value": 0, "gas": gas,
              "maxFeePerGas": max_fee, "maxPriorityFeePerGas": max_prio, "data": "0x"}
        self.signed.append(tx)
        raw = b"\x02" + json.dumps(tx, sort_keys=True).encode()
        return raw, keccak(raw)


class Env:
    pass


def sub(base: Path, name: str) -> Path:
    d = base / name
    d.mkdir()
    return d


def make(tmp_path: Path, *, chain: Optional[FakeChain] = None, signer: Any = None, feed_delay: Optional[float] = None,
         rtts: Optional[List[float]] = None, script: Any = None, mode: str = "live", rtt: float = 0.004, **cfg_kw: Any) -> Env:
    e = Env()
    e.clock = lp.SimClock()
    e.chain = chain or FakeChain()
    base: Dict[str, Any] = dict(
        mode=mode, kill_file=str(tmp_path / "KILL"), out_dir=str(tmp_path / "out"), max_txs=5, settle_seconds=0.0,
        receipt_timeout_seconds=2.0, new_conn_every=0, max_spend_wei=3 * 10**15,
        handshake_probes=3,
    )
    base.update(cfg_kw)
    e.cfg = lp.ProbeConfig(**base)
    e.watcher = lp.FeedWatcher(e.clock)
    e.feed = lp.NullFeed(e.watcher)
    e.transport = FakeSendTransport(e.clock, e.chain, e.watcher, feed_delay=feed_delay, rtts=rtts, script=script, rtt=rtt)
    e.signer = signer or FakeSigner()
    e.read_transport = FakeReadTransport(e.chain, e.clock)
    e.reader = lp.Reader(e.read_transport)
    e.writer = lp.RecordWriter(e.cfg.out_dir)
    if mode == "live":
        e.probe = lp.Probe(e.cfg, clock=e.clock, writer=e.writer, reader=e.reader, transport=e.transport,
                           signer=e.signer, feed=e.feed, armed=True)
    else:
        e.probe = lp.Probe(e.cfg, clock=e.clock, writer=e.writer, reader=e.reader, address=ADDR)
    return e


def records(e: Env) -> List[Dict[str, Any]]:
    return [json.loads(line) for line in Path(e.cfg.out_dir, "records.jsonl").read_text().splitlines()]


def send_methods(e: Env) -> List[str]:
    return [p["method"] for p, _ in e.transport.calls]


def err(message: str, status: int = 200) -> lp.TransportResult:
    return lp.TransportResult(status, {"jsonrpc": "2.0", "id": 1, "error": {"code": -32000, "message": message}}, None, "reused")


# ---------------------------------------------------------------------------
# 1. dry-run never signs / sends
# ---------------------------------------------------------------------------
class ExplodingSigner(FakeSigner):
    def sign_self_transfer(self, *a):  # pragma: no cover - must never run
        raise AssertionError("dry-run must not sign")


def test_dry_run_does_not_sign_or_send(tmp_path: Path):
    e = make(tmp_path, mode="dry-run", max_txs=8)
    summary = e.probe.run()
    assert summary["simulated"] is True and summary["stop_reason"] == "max_txs" and summary["n_sent_normal"] == 8
    assert e.transport.calls == [] and e.chain.read_calls == []  # no network at all (even reads)
    recs = [r for r in records(e) if r["kind"] == "send"]
    assert len(recs) == 8 and all(r["tx_hash"] is None and r["simulated"] for r in recs)
    assert [r["nonce"] for r in recs] == list(range(8))


def test_dry_run_send_raw_is_refused(tmp_path: Path):
    e = make(tmp_path, mode="dry-run")
    with pytest.raises(lp.SendRefused):
        e.probe._send_raw(b"\x02abc")


def test_dry_run_main_is_fully_offline(tmp_path: Path, monkeypatch, capsys):
    def boom(*a, **k):
        raise AssertionError("dry-run must not build a network transport")

    monkeypatch.setattr(lp, "HttpTransport", boom)
    monkeypatch.setattr(lp, "ProbeSigner", boom)
    rc = lp.main(["run", "--out-dir", str(tmp_path / "o"), "--kill-file", str(tmp_path / "K"), "--max-txs", "4",
                  "--conditional-tests", "2"], env={})
    assert rc == 0
    out = capsys.readouterr().out
    assert "[plan]" in out and "mode=dry-run" in out
    summary = json.loads((tmp_path / "o" / "summary.json").read_text())
    assert summary["simulated"] is True and summary["n_conditional"] == 2 and summary["n_sent_normal"] == 2


def test_dry_run_dryrun_probe_with_signer_never_signs(tmp_path: Path):
    e = make(tmp_path, mode="dry-run")
    e.probe.signer = ExplodingSigner()
    assert e.probe.run()["stop_reason"] == "max_txs"


# ---------------------------------------------------------------------------
# 2. live arming
# ---------------------------------------------------------------------------
def _key_file(tmp_path: Path, mode: int = 0o600, dir_mode: int = 0o700, content: Optional[str] = None) -> Path:
    d = tmp_path / "secrets"
    d.mkdir(exist_ok=True)
    os.chmod(d, 0o700)
    p = d / "k"
    p.write_text(content if content is not None else os.urandom(32).hex() + "\n")
    os.chmod(p, mode)
    os.chmod(d, dir_mode)  # last, so the write above always works
    return p


def _args(**kw: Any) -> argparse.Namespace:
    base = dict(i_understand_this_sends_real_transactions=True, key_file=None, sequencer_url=lp.SEQUENCER_URL)
    base.update(kw)
    return argparse.Namespace(**base)


def test_check_live_armed_ok(tmp_path: Path):
    kf = _key_file(tmp_path)
    assert lp.check_live_armed(_args(key_file=str(kf)), {"RH_PROBE_ARMED": "1"}) == []


@pytest.mark.parametrize("missing", ["flag", "env", "keyfile", "key_path", "host"])
def test_check_live_armed_each_missing_condition_refuses(tmp_path: Path, missing: str):
    kf = _key_file(tmp_path)
    args, env = _args(key_file=str(kf)), {"RH_PROBE_ARMED": "1"}
    if missing == "flag":
        args.i_understand_this_sends_real_transactions = False
    elif missing == "env":
        env = {}
    elif missing == "keyfile":
        args.key_file = None
    elif missing == "key_path":
        args.key_file = str(tmp_path / "nope")
    elif missing == "host":
        args.sequencer_url = "https://evil.example.com"
    assert lp.check_live_armed(args, env)
    assert lp.check_live_armed(_args(key_file=str(kf), sequencer_url="http://sequencer.mainnet.chain.robinhood.com"), env)  # https only


def test_env_value_must_be_exactly_1(tmp_path: Path):
    kf = _key_file(tmp_path)
    for v in ("0", "true", "", "yes"):
        assert lp.check_live_armed(_args(key_file=str(kf)), {"RH_PROBE_ARMED": v})


def _forbid_network(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("must have refused before any transport/signer was built")

    monkeypatch.setattr(lp, "HttpTransport", boom)
    monkeypatch.setattr(lp, "ProbeSigner", boom)
    monkeypatch.setattr(lp, "FeedThread", boom)


def test_main_live_refused_without_flag_or_env(tmp_path: Path, monkeypatch, capsys):
    _forbid_network(monkeypatch)
    kf = _key_file(tmp_path)
    base = ["run", "--mode", "live", "--key-file", str(kf), "--out-dir", str(tmp_path / "o")]
    assert lp.main(base + ["--i-understand-this-sends-real-transactions"], env={}) == 3  # no env
    assert lp.main(base, env={"RH_PROBE_ARMED": "1"}) == 3  # no flag
    assert lp.main(["run", "--mode", "live", "--i-understand-this-sends-real-transactions",
                    "--out-dir", str(tmp_path / "o")], env={"RH_PROBE_ARMED": "1"}) == 3  # no key file
    assert "LIVE REFUSED" in capsys.readouterr().err
    assert not (tmp_path / "o").exists()


def test_probe_constructor_refuses_unarmed_live(tmp_path: Path):
    e = make(tmp_path)
    with pytest.raises(lp.SendRefused):
        lp.Probe(e.cfg, clock=e.clock, writer=e.writer, reader=e.reader, transport=e.transport, signer=e.signer,
                 feed=e.feed, armed=False)


# ---------------------------------------------------------------------------
# 3. key-file permissions
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("mode", [0o644, 0o640, 0o660, 0o400, 0o700])
def test_bad_file_mode_refused(tmp_path: Path, mode: int):
    kf = _key_file(tmp_path, mode=mode)
    assert any("0600" in p for p in lp.check_key_file_perms(str(kf)))


@pytest.mark.parametrize("dir_mode", [0o755, 0o750, 0o777, 0o500])
def test_bad_dir_mode_refused(tmp_path: Path, dir_mode: int):
    kf = _key_file(tmp_path, dir_mode=dir_mode)
    try:
        assert any("0700" in p for p in lp.check_key_file_perms(str(kf)))
    finally:
        os.chmod(kf.parent, 0o700)


def test_symlink_and_missing_key_refused(tmp_path: Path):
    kf = _key_file(tmp_path)
    link = kf.parent / "link"
    link.symlink_to(kf)
    assert any("symlink" in p for p in lp.check_key_file_perms(str(link)))
    assert lp.check_key_file_perms(str(kf.parent / "missing"))
    assert lp.check_key_file_perms(str(kf.parent))  # a directory is not a key file


def test_main_live_refused_on_bad_key_perms(tmp_path: Path, monkeypatch):
    _forbid_network(monkeypatch)
    kf = _key_file(tmp_path, mode=0o644)
    rc = lp.main(["run", "--mode", "live", "--i-understand-this-sends-real-transactions", "--key-file", str(kf),
                  "--out-dir", str(tmp_path / "o")], env={"RH_PROBE_ARMED": "1"})
    assert rc == 3


# ---------------------------------------------------------------------------
# 4. secrets never leak
# ---------------------------------------------------------------------------
def test_redacted_everywhere():
    secret = bytes(range(32))
    r = lp.Redacted(secret)
    hexs = secret.hex()
    for s in (repr(r), str(r), f"{r}", f"{r!r}", "%s" % r, format(r, ">20"), json.dumps({"k": str(r)}), repr([r]), repr({"k": r})):
        assert hexs not in s and "Redacted" in s
    for fn in (pickle.dumps, copy.copy, copy.deepcopy):
        with pytest.raises(TypeError):
            fn(r)
    with pytest.raises(AttributeError):
        r._v = b"x"
    assert r.reveal() == secret


def test_load_key_errors_do_not_leak_contents(tmp_path: Path):
    junk = "SECRETSECRETSECRET-not-a-key"
    kf = _key_file(tmp_path, content=junk)
    with pytest.raises(lp.KeyFileError) as ei:
        lp.load_key(str(kf))
    assert "SECRET" not in str(ei.value) and "SECRET" not in repr(ei.value)
    ks = _key_file(tmp_path, content='{"crypto": "SECRETKEYSTORE"}')
    with pytest.raises(lp.KeyFileError) as ei:
        lp.load_key(str(ks))  # no password file
    assert "SECRET" not in str(ei.value)


def test_load_key_raw_hex_with_and_without_0x(tmp_path: Path):
    h = os.urandom(32).hex()
    for content in (h + "\n", "0x" + h):
        kf = _key_file(tmp_path, content=content)
        assert lp.load_key(str(kf)).reveal() == bytes.fromhex(h)


def test_end_to_end_real_signer_no_leak_and_correct_tx(tmp_path: Path, caplog):
    pytest.importorskip("eth_account")
    from eth_account import Account

    key = os.urandom(32)
    signer = lp.ProbeSigner(lp.Redacted(key))
    assert key.hex() not in repr(signer) and key.hex() not in str(signer)
    with pytest.raises(TypeError):
        pickle.dumps(signer)
    chain = FakeChain()
    e = make(tmp_path, signer=signer, chain=chain, max_txs=3, conditional_tests=1)
    with caplog.at_level(logging.DEBUG):
        summary = e.probe.run()
    assert summary["stop_reason"] == "max_txs" and summary["n_sent_normal"] == 2 and summary["n_conditional"] == 1
    # the raw txs handed to the transport decode to exactly what the contract says
    raws = [bytes.fromhex(p["params"][0][2:]) for p, _ in e.transport.calls]
    from eth_account.typed_transactions import TypedTransaction
    from hexbytes import HexBytes

    for i, raw in enumerate(raws):
        tx = TypedTransaction.from_bytes(HexBytes(raw)).as_dict()
        assert tx["chainId"] == 4663 and tx["value"] == 0 and tx["gas"] == 21000
        assert "0x" + bytes(tx["to"]).hex() == signer.address.lower()
        assert tx["nonce"] == [7, 7, 8][i]  # conditional (rejected) then two normals
        assert tx["maxFeePerGas"] == MAX_FEE
        assert Account.recover_transaction(raw).lower() == signer.address.lower()
    blob = caplog.text + Path(e.cfg.out_dir, "records.jsonl").read_text() + Path(e.cfg.out_dir, "summary.json").read_text()
    assert key.hex() not in blob


def test_no_key_in_exception_paths(tmp_path: Path):
    """An exception raised inside signing is recorded by class name only."""
    class LeakySigner(FakeSigner):
        def sign_self_transfer(self, *a):
            raise RuntimeError("the key is 0xDEADBEEFSECRET")

    e = make(tmp_path, signer=LeakySigner())
    summary = e.probe.run()
    assert summary["stop_reason"] == "unexpected_exception" and summary["stop_detail"] == "RuntimeError"
    assert "SECRET" not in Path(e.cfg.out_dir, "stop.json").read_text()
    assert e.transport.calls == []


# ---------------------------------------------------------------------------
# 5. transaction shape, plan
# ---------------------------------------------------------------------------
def test_tx_fields_and_nonce_progression(tmp_path: Path):
    e = make(tmp_path, max_txs=4)
    e.probe.run()
    assert [t["nonce"] for t in e.signer.signed] == [7, 8, 9, 10]  # from pending, then local increment
    t = e.signer.signed[0]
    assert t["to"] == ADDR and t["value"] == 0 and t["gas"] == 21000 and t["chainId"] == 4663 and t["type"] == 2
    assert t["maxFeePerGas"] == MAX_FEE and t["maxPriorityFeePerGas"] == 0
    assert set(send_methods(e)) == {"eth_sendRawTransaction"}


def test_fees_respect_cap_and_priority_clamp():
    cfg = lp.ProbeConfig(max_fee_gwei=Decimal("0.03"))
    assert lp.fees_for(cfg, 25_000_000, 10**9) == (30_000_000, 30_000_000)  # 1.5x=37.5M clamped to cap; prio clamped to maxFee
    with pytest.raises(lp.PlanError):
        lp.fees_for(cfg, 31_000_000, 0)


def test_plan_errors_send_nothing(tmp_path: Path):
    cases = [
        FakeChain(gas_price=300_000_000),  # above 0.2 gwei cap
        FakeChain(estimate=60_000),  # estimate above gas limit
        FakeChain(pending_extra=1),  # pending txs at start
        FakeChain(chain_id=1),  # wrong chain
        FakeChain(balance=10**12),  # below spend cap
    ]
    for i, ch in enumerate(cases):
        e = make(sub(tmp_path, f"c{i}"), chain=ch)
        s = e.probe.run()
        assert s["stop_reason"] == "plan_error", i
        assert e.transport.calls == [] and e.signer.signed == []


def test_predicted_plan_dry_run():
    cfg = lp.ProbeConfig(max_spend_wei=int(3.3 * WORST), window_seconds=1000)
    st = lp.ChainState(4663, GAS_PRICE, 0, 0, 0, 5 * 10**15, 0, None)
    plan = lp.build_plan(cfg, ADDR, st)
    assert plan.worst_cost_per_tx == WORST and plan.planned_txs == 3 and plan.predicted_stop == "max_spend"


# ---------------------------------------------------------------------------
# 6. hard stops
# ---------------------------------------------------------------------------
def test_max_txs_stops(tmp_path: Path):
    e = make(tmp_path, max_txs=6)
    s = e.probe.run()
    assert s["stop_reason"] == "max_txs" and len(e.transport.calls) == 6


def test_rate_limit_enforced(tmp_path: Path):
    e = make(tmp_path, max_txs=5, max_rate_per_sec=1.0)
    e.probe.run()
    starts = [r["send_start_mono"] for r in records(e) if r["kind"] == "send"]
    assert all(b - a >= 1.0 - 1e-6 for a, b in zip(starts, starts[1:]))
    e2 = make(sub(tmp_path, "x"), max_txs=5, max_rate_per_sec=2.0)
    e2.probe.run()
    starts = [r["send_start_mono"] for r in records(e2) if r["kind"] == "send"]
    gaps = [b - a for a, b in zip(starts, starts[1:])]
    assert all(g >= 0.5 - 1e-6 for g in gaps) and max(gaps) < 0.6


def test_spend_cap_stops_before_exceeding(tmp_path: Path):
    e = make(tmp_path, max_txs=100, max_spend_wei=3 * WORST + 5)
    s = e.probe.run()
    assert s["stop_reason"] == "max_spend" and len(e.transport.calls) == 3
    assert e.probe.spent_upper == 3 * WORST <= 3 * WORST + 5
    # exact boundary: cap == 2*worst allows exactly 2
    e2 = make(sub(tmp_path, "b"), max_txs=100, max_spend_wei=2 * WORST,
              chain=FakeChain(balance=10**16))
    e2.probe.run()
    assert len(e2.transport.calls) == 2 and e2.probe.stop_reason == "max_spend"


def test_window_stops(tmp_path: Path):
    e = make(tmp_path, max_txs=100, window_seconds=4.5)
    s = e.probe.run()
    assert s["stop_reason"] == "window" and len(e.transport.calls) == 5


def test_kill_file_stops_immediately(tmp_path: Path):
    def script(idx, payload, t):
        if idx == 3:
            (tmp_path / "KILL").write_text("stop")
        return None

    e = make(tmp_path, max_txs=50, script=script)
    s = e.probe.run()
    assert s["stop_reason"] == "kill_file" and len(e.transport.calls) == 3
    assert lp.NORMAL_STOP_REASONS >= {"kill_file"}


def test_kill_file_present_at_start_sends_nothing(tmp_path: Path):
    (tmp_path / "KILL").write_text("x")
    e = make(tmp_path)
    assert e.probe.run()["stop_reason"] == "kill_file" and e.transport.calls == []


@pytest.mark.parametrize(
    "message,reason",
    [("nonce too low: next nonce 9", "nonce_conflict"), ("replacement transaction underpriced", "nonce_conflict"),
     ("already known", "nonce_conflict"), ("sender blocked by compliance policy", "compliance_reject"),
     ("insufficient funds for gas", "send_rejected")],
)
def test_errors_stop_without_retry(tmp_path: Path, message: str, reason: str):
    e = make(tmp_path, max_txs=10, script=lambda idx, p, t: err(message) if idx == 2 else None)
    s = e.probe.run()
    assert s["stop_reason"] == reason and len(e.transport.calls) == 2  # exactly one failed call, no retry
    assert s["n_sent_normal"] == 1
    assert any(r["kind"] == "send_failed" for r in records(e))
    assert e.probe.nonce == 8  # failed tx did not advance the nonce
    assert lp.NORMAL_STOP_REASONS.isdisjoint({reason})


def test_transport_error_and_5xx_stop_and_count_spend(tmp_path: Path):
    e = make(tmp_path, max_txs=10, script=lambda i, p, t: lp.TransportResult(None, None, "ReadTimeout", "reused") if i == 2 else None)
    s = e.probe.run()
    assert s["stop_reason"] == "transport_error" and len(e.transport.calls) == 2
    assert e.probe.spent_upper == 2 * WORST  # ambiguous send is counted against the cap
    e2 = make(sub(tmp_path, "h"), script=lambda i, p, t: lp.TransportResult(502, None, None, "reused"))
    assert e2.probe.run()["stop_reason"] == "unexpected_response" and len(e2.transport.calls) == 1


def test_hash_mismatch_stops(tmp_path: Path):
    bad = lambda i, p, t: lp.TransportResult(200, {"result": "0x" + "ab" * 32}, None, "reused")  # noqa: E731
    e = make(tmp_path, script=bad)
    assert e.probe.run()["stop_reason"] == "hash_mismatch" and len(e.transport.calls) == 1


def test_nonce_mismatch_detected_periodically(tmp_path: Path):
    e = make(tmp_path, max_txs=50, nonce_check_every=2)
    # after 2nd send, someone else bumps pending nonce
    orig = e.transport.script

    def script(idx, payload, t):
        if idx == 2:
            t.chain.pending_extra = 1
        return orig(idx, payload, t) if orig else None

    e.transport.script = script
    s = e.probe.run()
    assert s["stop_reason"] == "nonce_mismatch" and len(e.transport.calls) == 2


def test_fee_spike_above_cap_stops(tmp_path: Path):
    e = make(tmp_path, max_txs=30, fee_refresh_every=2)

    def script(idx, payload, t):
        if idx == 2:
            t.chain.gas_price = 500_000_000
        return None

    e.transport.script = script
    assert e.probe.run()["stop_reason"] == "plan_error" and len(e.transport.calls) == 2


# ---------------------------------------------------------------------------
# 7. conditional tests
# ---------------------------------------------------------------------------
def test_conditional_tests_expected_rejection(tmp_path: Path):
    e = make(tmp_path, max_txs=5, conditional_tests=2)
    s = e.probe.run()
    methods = send_methods(e)
    assert methods[:2] == ["eth_sendRawTransactionConditional"] * 2 and methods[2:] == ["eth_sendRawTransaction"] * 3
    for p, _ in e.transport.calls[:2]:
        opts = p["params"][1]
        assert set(opts) == {"timestampMax"} and opts["timestampMax"] < int(e.clock.utc_epoch()) - 100  # can never hold
        assert "blockNumberMax" not in opts  # Nitro block numbers in conditions are L1 numbers; we do not guess them
    assert [t["nonce"] for t in e.signer.signed] == [7, 7, 7, 8, 9]  # rejected conditionals never consume a nonce
    assert s["n_conditional"] == 2 and s["n_sent_normal"] == 3 and s["stop_reason"] == "max_txs"
    assert [c["outcome"] for c in s["conditional_outcomes"]] == ["rejected", "rejected"]
    assert s["conditional_outcomes"][0]["rpc_error"]["message"] == "TimestampMax condition not met"
    assert s["conditional_balance_delta_wei"] == 0  # no charge for rejected conditionals
    assert s["spend_upper_bound_wei"] == 5 * WORST  # but counted conservatively against the cap


def test_conditional_default_is_zero(tmp_path: Path):
    e = make(tmp_path, max_txs=3)
    e.probe.run()
    assert "eth_sendRawTransactionConditional" not in send_methods(e)


def test_conditional_unexpected_acceptance_stops(tmp_path: Path):
    def script(idx, payload, t):
        raw = bytes.fromhex(payload["params"][0][2:])
        t.chain.accept(keccak(raw))
        return lp.TransportResult(200, {"result": keccak(raw)}, None, "reused")

    e = make(tmp_path, max_txs=10, conditional_tests=3, script=script)
    s = e.probe.run()
    assert s["stop_reason"] == "conditional_unexpectedly_accepted" and len(e.transport.calls) == 1
    assert e.probe.nonce == 8  # an accepted one did consume the nonce


def test_conditional_error_kinds_stop(tmp_path: Path):
    e = make(tmp_path, conditional_tests=2, script=lambda i, p, t: lp.TransportResult(None, None, "ConnectTimeout", "new"))
    assert e.probe.run()["stop_reason"] == "transport_error" and len(e.transport.calls) == 1
    e2 = make(sub(tmp_path, "k"), conditional_tests=2,
              script=lambda i, p, t: err("address blocked by compliance"))
    assert e2.probe.run()["stop_reason"] == "compliance_reject"


# ---------------------------------------------------------------------------
# 8. feed matching + summary
# ---------------------------------------------------------------------------
def test_feed_watcher_first_seen_only_for_watched_hashes():
    clock = lp.SimClock()
    w = lp.FeedWatcher(clock)
    w.watch("0xAB" + "00" * 31)
    clock.advance(1.5)
    w.on_tx_hashes(10, ["0x" + "cd" * 32, "0xab" + "00" * 31])
    clock.advance(1.0)
    w.on_tx_hashes(11, ["0xab" + "00" * 31])  # later duplicates ignored
    t, blk = w.get("0xab" + "00" * 31)
    assert t == pytest.approx(1001.5) and blk == 10
    assert w.get("0x" + "cd" * 32) is None


def test_feed_frame_decoding_feeds_watcher():
    """Real seq_feed decoder: a kind-4 message, and the same tx nested in a kind-3 batch."""
    raw = b"\x02" + b"some-signed-tx-bytes"
    h = keccak(raw)
    clock = lp.SimClock()
    w = lp.FeedWatcher(clock)
    w.watch(h)
    client = seq_feed.SeqFeedClient(on_block=lambda b, ns: None, on_tx_hashes=w.on_tx_hashes)
    inner = b"\x04" + raw
    batch = b"\x03" + len(inner).to_bytes(8, "big") + inner
    for l2 in (base64.b64encode(b"\x04" + b"other").decode(), base64.b64encode(batch).decode()):
        clock.advance(0.25)
        frame = {"version": 1, "messages": [{"sequenceNumber": 4242, "message": {"message": {"header": {"kind": 3}, "l2Msg": l2}}}]}
        client._handle_frame(json.dumps(frame))
    t, blk = w.get(h)
    assert blk == 4242 and t == pytest.approx(1000.5)


def test_feed_timing_in_records_and_summary(tmp_path: Path):
    e = make(tmp_path, max_txs=4, feed_delay=0.010, rtt=0.004)
    s = e.probe.run()
    finals = [r for r in records(e) if r["kind"] == "final"]
    assert len(finals) == 4
    for f in finals:
        assert f["send_to_feed_ms"] == pytest.approx(10.0, abs=1e-6)  # feed time - send_start
        assert f["ack_to_feed_ms"] == pytest.approx(6.0, abs=1e-6)  # feed time - ack (feed after ack)
        assert f["feed_sequence_number"] >= 8
    assert s["feed_matched"] == 4 and s["latency_ms"]["send_to_feed"]["p50"] == pytest.approx(10.0)


def test_feed_before_ack_gives_negative_ack_to_feed(tmp_path: Path):
    e = make(tmp_path, max_txs=2, feed_delay=0.001, rtt=0.004)
    e.probe.run()
    f = [r for r in records(e) if r["kind"] == "final"][0]
    assert f["send_to_feed_ms"] == pytest.approx(1.0) and f["ack_to_feed_ms"] == pytest.approx(-3.0)


def test_unmatched_feed_leaves_fields_absent(tmp_path: Path):
    e = make(tmp_path, max_txs=2)  # no feed events
    s = e.probe.run()
    assert s["feed_matched"] == 0 and s["latency_ms"]["send_to_feed"]["n"] == 0
    assert "send_to_feed_ms" not in [r for r in records(e) if r["kind"] == "final"][0]


def test_percentile_linear_interpolation():
    assert lp.percentile([], 50) is None
    assert lp.percentile([5.0], 99) == 5.0
    v = [1.0, 2.0, 3.0, 4.0, 5.0]
    assert lp.percentile(v, 50) == 3.0
    assert lp.percentile(v, 90) == pytest.approx(4.6)
    assert lp.percentile(v, 99) == pytest.approx(4.96)
    assert lp.percentile(v, 0) == 1.0 and lp.percentile(v, 100) == 5.0
    assert lp.stats(v)["min"] == 1.0 and lp.stats(v)["n"] == 5


def test_summary_statistics(tmp_path: Path):
    e = make(tmp_path, max_txs=5, rtts=[0.001, 0.002, 0.003, 0.004, 0.005], feed_delay=0.002)
    s = e.probe.run()
    rtt = s["latency_ms"]["rtt_all"]
    assert rtt["n"] == 5 and rtt["p50"] == pytest.approx(3.0) and rtt["p90"] == pytest.approx(4.6) and rtt["p99"] == pytest.approx(4.96)
    assert s["n_sent_normal"] == 5 and s["n_attempts"] == 5
    assert s["spend_upper_bound_wei"] == 5 * WORST
    assert s["spend_actual_wei"] == 5 * 21000 * GAS_PRICE  # from receipts: gasUsed * effectiveGasPrice
    assert s["receipts_found"] == 5 and s["distinct_blocks"] == 2
    assert s["balance_start_wei"] == 5 * 10**15 and s["balance_end_wei"] == 5 * 10**15 - 5 * 21000 * GAS_PRICE
    assert s["pending_txs_at_end"] is False and s["nonce_local"] == 12 == s["nonce_latest_end"]
    finals = [r for r in records(e) if r["kind"] == "final"]
    assert finals[0]["block_number"] == 1000 and finals[0]["transaction_index"] == 0
    assert finals[0]["l1_fields"] == {"gasUsedForL1": "0x1f4", "l1BlockNumber": "0x99"}
    assert json.loads(Path(e.cfg.out_dir, "summary.json").read_text())["stop_reason"] == "max_txs"


def test_summary_splits_connection_types_and_flags_pending(tmp_path: Path):
    e = make(tmp_path, max_txs=6, new_conn_every=3, rtt=0.004, chain=FakeChain(no_receipts=True))
    s = e.probe.run()
    conns = [r["conn"] for r in records(e) if r["kind"] == "send"]
    assert conns == ["new", "reused", "new", "reused", "reused", "new"]  # 1st ever, then fresh on 3rd and 6th
    # seq=1 is reported on its own and excluded from both stats: new = seq 3,6 ; reused = seq 2,4,5
    assert s["latency_ms"]["rtt_new_conn"]["n"] == 2 and s["latency_ms"]["rtt_reused_conn"]["n"] == 3
    assert s["latency_ms"]["rtt_new_conn"]["p50"] == pytest.approx(44.0)
    assert s["first_send"]["seq"] == 1 and s["first_send"]["kind"] == "normal" and s["first_send"]["rtt_ms"] == pytest.approx(4.0)
    assert s["latency_ms"]["rtt_all"]["n"] == 6
    assert s["latency_ms"]["rtt_reused_conn"]["p50"] == pytest.approx(4.0)
    assert s["receipts_found"] == 0 and s["pending_txs_at_end"] is True  # no receipts => still pending
    assert [c[1] for c in e.transport.calls] == [False, False, True, False, False, True]


def test_pending_at_end_from_nonce(tmp_path: Path):
    e = make(tmp_path, max_txs=2)
    e.transport.script = lambda i, p, t: (setattr(t.chain, "pending_extra", 1) or None) if i == 2 else None
    s = e.probe.run()
    assert s["pending_txs_at_end"] is True and s["nonce_pending_end"] == s["nonce_latest_end"] + 1


def test_abnormal_stop_saves_scene_and_summary(tmp_path: Path):
    e = make(tmp_path, max_txs=10, script=lambda i, p, t: err("boom") if i == 3 else None)
    s = e.probe.run()
    stop = json.loads(Path(e.cfg.out_dir, "stop.json").read_text())
    assert stop["reason"] == "send_rejected" and stop["detail"] == "boom" and stop["n_attempts"] == 3
    assert s["n_sent_normal"] == 2 and s["receipts_found"] == 2  # finalize still ran (read-only)
    kinds = [r["kind"] for r in records(e)]
    assert kinds.count("send") == 2 and kinds.count("send_failed") == 1 and kinds[-1] == "stop"


# ---------------------------------------------------------------------------
# 9. structure / audit friendliness
# ---------------------------------------------------------------------------
def test_broadcast_method_names_only_inside__send_raw():
    src = Path(lp.__file__).read_text()
    tree = ast.parse(src)
    targets = {"eth_sendRawTransaction", "eth_sendRawTransactionConditional"}
    hits: List[str] = []

    def walk(node: ast.AST, fn: Optional[str]) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            fn = node.name
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in targets:
            hits.append(fn or "<module>")
        for c in ast.iter_child_nodes(node):
            walk(c, fn)

    walk(tree, None)
    assert sorted(hits) == ["_send_raw", "_send_raw"]
    for banned in ("eth_sendTransaction", "eth_sign", "personal_sign", "os.environ.get(\"PRIVATE", "argv_key"):
        assert banned not in src


def test_reader_refuses_non_read_methods():
    r = lp.Reader(FakeReadTransport(FakeChain()))
    for m in ("eth_sendRawTransaction", "eth_sendRawTransactionConditional", "eth_sendTransaction", "eth_sign", "personal_sign"):
        with pytest.raises(lp.RpcError):
            r.call(m, ["0x00"])
    assert r.call("eth_chainId") == hex(4663)


def test_reader_surfaces_rpc_and_transport_errors():
    class T:
        def __init__(self, res): self.res = res
        def post(self, payload, fresh=False): return self.res

    with pytest.raises(lp.RpcError) as ei:
        lp.Reader(T(lp.TransportResult(200, {"error": {"code": -1, "message": "m"}}, None, "reused"))).call("eth_chainId")
    assert ei.value.code == -1
    with pytest.raises(lp.RpcError):
        lp.Reader(T(lp.TransportResult(None, None, "ConnectError", "new"))).call("eth_chainId")


def test_http_transport_uses_nodelay_and_keepalive_session():
    requests = pytest.importorskip("requests")
    t = lp.HttpTransport("https://sequencer.invalid", 1.0)
    s = t._new_session()
    assert isinstance(s, requests.Session)
    opts = s.get_adapter("https://sequencer.invalid").poolmanager.connection_pool_kw["socket_options"]
    import socket
    assert (socket.IPPROTO_TCP, socket.TCP_NODELAY, 1) in opts


def test_http_transport_connection_bookkeeping(monkeypatch):
    requests = pytest.importorskip("requests")
    calls: List[Any] = []

    class FakeResp:
        status_code = 200
        def json(self): return {"result": "0x1"}

    class FakeSession:
        def post(self, url, **kw):
            calls.append((id(self), url))
            return FakeResp()
        def close(self): calls.append("closed")

    t = lp.HttpTransport("https://sequencer.invalid", 1.0)
    monkeypatch.setattr(t, "_new_session", lambda: FakeSession())
    assert t.post({}).conn == "new" and t.post({}).conn == "reused" and t.post({}).conn == "reused"
    fresh = t.post({}, fresh=True)
    assert fresh.conn == "new" and "closed" in calls
    assert t.post({}).conn == "reused"  # long-lived session untouched by the fresh one
    assert len({c[0] for c in calls if c != "closed"}) == 2


def test_http_transport_error_reports_class_only(monkeypatch):
    pytest.importorskip("requests")

    class Boom:
        def post(self, *a, **k): raise ConnectionError("https://secret-rpc.example/KEY123 refused")
        def close(self): pass

    t = lp.HttpTransport("https://secret-rpc.example/KEY123", 1.0)
    monkeypatch.setattr(t, "_new_session", lambda: Boom())
    r = t.post({})
    assert r.error == "ConnectionError" and "KEY123" not in repr(r)
    assert t.post({}).conn == "new"  # session dropped -> next call reconnects


# ---------------------------------------------------------------------------
# 10. config validation
# ---------------------------------------------------------------------------
def test_hard_ceilings_reject_reckless_flags(tmp_path: Path, capsys):
    for flags in (["--max-rate-per-sec", "50"], ["--max-spend-eth", "1"], ["--max-txs", "100000"],
                  ["--max-fee-gwei", "100"], ["--gas-limit", "20000"], ["--max-rate-per-sec", "0"],
                  ["--conditional-tests", "999"]):
        assert lp.main(["run", "--out-dir", str(tmp_path / "o"), *flags], env={}) == 2, flags
    assert not (tmp_path / "o").exists()


def test_defaults_match_contract():
    args = lp._build_parser().parse_args([])
    cfg, errs = lp.config_from_args(args, {})
    assert errs == [] and cfg.mode == "dry-run" and cfg.max_txs == 300 and cfg.max_rate_per_sec == 1.0
    assert cfg.max_spend_wei == 3 * 10**15 and cfg.max_fee_gwei == Decimal("0.2") and cfg.conditional_tests == 0
    assert cfg.kill_file == "~/rh/secrets/PROBE_STOP" and cfg.gas_limit == 21000


# ---------------------------------------------------------------------------
# 11. generate-key / print-address
# ---------------------------------------------------------------------------
def test_generate_key_permissions_no_overwrite_prints_only_address(tmp_path: Path, capsys):
    pytest.importorskip("eth_account")
    out = tmp_path / "newdir" / "probe_key"
    assert lp.main(["generate-key", "--out", str(out)], env={}) == 0
    printed = capsys.readouterr()
    addr = printed.out.strip()
    assert addr.startswith("0x") and len(addr) == 42 and "\n" not in addr
    key_hex = out.read_text().strip()
    assert len(key_hex) == 64 and key_hex not in printed.out + printed.err
    assert stat.S_IMODE(out.stat().st_mode) == 0o600 and stat.S_IMODE(out.parent.stat().st_mode) == 0o700
    assert lp.check_key_file_perms(str(out)) == []
    # refuses to overwrite, file untouched
    assert lp.main(["generate-key", "--out", str(out)], env={}) == 2
    assert out.read_text().strip() == key_hex
    # --print-address agrees and prints only the address
    assert lp.main(["run", "--key-file", str(out), "--print-address"], env={}) == 0
    again = capsys.readouterr().out.strip().splitlines()[-1]
    assert again == addr and key_hex not in again


def test_generate_key_refuses_loose_existing_dir_and_symlink(tmp_path: Path, capsys):
    pytest.importorskip("eth_account")
    d = tmp_path / "loose"
    d.mkdir()
    os.chmod(d, 0o755)
    assert lp.main(["generate-key", "--out", str(d / "k")], env={}) == 2
    assert not (d / "k").exists()
    ok = tmp_path / "ok"
    ok.mkdir()
    os.chmod(ok, 0o700)
    (ok / "target").write_text("precious")
    (ok / "k").symlink_to(ok / "target")
    assert lp.main(["generate-key", "--out", str(ok / "k")], env={}) == 2
    assert (ok / "target").read_text() == "precious"


def test_generated_keys_are_distinct(tmp_path: Path, capsys):
    pytest.importorskip("eth_account")
    a = lp.generate_key_file(str(tmp_path / "a" / "k"))
    b = lp.generate_key_file(str(tmp_path / "b" / "k"))
    assert a != b


def test_print_address_refuses_bad_perms(tmp_path: Path, capsys):
    kf = _key_file(tmp_path, mode=0o644)
    assert lp.main(["run", "--key-file", str(kf), "--print-address"], env={}) == 3
    assert capsys.readouterr().out == ""


def test_keystore_loading_with_password_file(tmp_path: Path):
    pytest.importorskip("eth_account")
    from eth_account import Account

    key = os.urandom(32)
    ks = Account.encrypt(key, "pw-for-test", kdf="pbkdf2", iterations=1000)
    kf = _key_file(tmp_path, content=json.dumps(ks))
    pw = tmp_path / "secrets" / "pw"
    pw.write_text("pw-for-test\n")
    os.chmod(pw, 0o600)
    assert lp.load_key(str(kf), str(pw)).reveal() == key
    pw.write_text("wrong\n")
    with pytest.raises(lp.KeyFileError) as ei:
        lp.load_key(str(kf), str(pw))
    assert "wrong" not in str(ei.value) and key.hex() not in str(ei.value)
    os.chmod(pw, 0o644)
    with pytest.raises(lp.KeyFileError):
        lp.load_key(str(kf), str(pw))


# ===========================================================================
# Review round 2 (security review REQUEST_CHANGES): items 1-9 + mutation survivors
# ===========================================================================
import signal  # noqa: E402

import tools.live.probe_signer as ps  # noqa: E402


def err_code(code: int, message: str, status: int = 200) -> lp.TransportResult:
    return lp.TransportResult(status, {"jsonrpc": "2.0", "id": 1, "error": {"code": code, "message": message}}, None, "reused")


# ---- item 1: strict numbers, fees strictly positive ----
@pytest.mark.parametrize("bad", [None, True, False, -1, "-0x1", "0x", "", "12", "0x-1", "0xzz", " 0x1", "0x1_0", 1.5, [], {}])
def test_hex_int_rejects_malformed_negative_and_bool(bad):
    with pytest.raises(lp.RpcError):
        lp._hex_int(bad)


def test_hex_int_accepts_quantities():
    assert lp._hex_int("0x0") == 0 and lp._hex_int("0x1f4") == 500 and lp._hex_int(7) == 7


def test_fees_for_rejects_zero_negative_and_cap_breaks():
    cfg = lp.ProbeConfig()
    for gp, pr in ((0, 0), (-5, 0), (GAS_PRICE, -1), (cfg.max_fee_cap_wei + 1, 0)):
        with pytest.raises(lp.PlanError):
            lp.fees_for(cfg, gp, pr)
    mf, pr = lp.fees_for(cfg, 1, 0)
    assert 0 < mf <= cfg.max_fee_cap_wei and pr == 0
    with pytest.raises(lp.PlanError):
        lp.fees_for(lp.ProbeConfig(gas_limit=lp.HARD_MAX_GAS + 1), GAS_PRICE, 0)
    st = lp.ChainState(4663, 0, 0, 0, 0, 5 * 10**15, 0, None)
    with pytest.raises(lp.PlanError):
        lp.build_plan(lp.ProbeConfig(), ADDR, st)  # zero gas price would make worst-case cost 0 => unbounded spend


@pytest.mark.parametrize("bad_price,reason", [(0, "plan_error"), (-1, "read_error"), (10**12, "plan_error")])
def test_refresh_fees_bad_values_stop_and_spend_never_decreases(tmp_path: Path, bad_price: int, reason: str):
    e = make(tmp_path, max_txs=30, fee_refresh_every=2)
    seen: List[int] = []

    def script(idx, payload, t):
        seen.append(e.probe.spent_upper)
        if idx == 2:
            t.chain.gas_price = bad_price
        return None

    e.transport.script = script
    s = e.probe.run()
    assert s["stop_reason"] == reason and len(e.transport.calls) == 2
    assert seen == sorted(seen)  # never decreases
    assert e.probe.spent_upper == 2 * WORST == s["spend_upper_bound_wei"]
    assert e.probe.plan.worst_cost_per_tx == WORST and e.probe.fees[0] == MAX_FEE  # plan untouched by the bad refresh


def test_preflight_zero_gas_price_sends_nothing(tmp_path: Path):
    e = make(tmp_path, chain=FakeChain(gas_price=0))
    assert e.probe.run()["stop_reason"] == "plan_error" and e.transport.calls == []


# ---- item 2: scene always written; signals ----
def _scene(e: Env) -> Dict[str, Any]:
    stop = json.loads(Path(e.cfg.out_dir, "stop.json").read_text())
    summ = json.loads(Path(e.cfg.out_dir, "summary.json").read_text())
    return {"stop": stop, "summary": summ}


@pytest.mark.parametrize("receipt", [
    lambda h: "garbage", lambda h: {"blockNumber": "0x1"}, lambda h: {"blockNumber": "0x-1", "transactionIndex": "0x0",
                                                                          "gasUsed": "0x1", "effectiveGasPrice": "0x1"},
    lambda h: [1, 2, 3], lambda h: {"blockNumber": True, "transactionIndex": "0x0", "gasUsed": "0x1", "effectiveGasPrice": "0x1"},
])
def test_malformed_receipts_still_write_stop_and_summary(tmp_path: Path, receipt):
    e = make(tmp_path, max_txs=3, chain=FakeChain(receipt_override=receipt))
    s = e.probe.run()
    sc = _scene(e)
    assert sc["stop"]["reason"] == "max_txs" and sc["summary"]["stop_reason"] == "max_txs"
    assert s["finalize_error"]  # recorded, not raised
    assert sc["summary"]["finalize_error"] and sc["stop"]["finalize_error"]
    assert sc["summary"]["receipts_found"] == 0 and sc["summary"]["n_sent_normal"] == 3


def test_good_and_bad_receipts_mixed_keep_good_ones(tmp_path: Path):
    chain = FakeChain()

    def mixed(h):
        i = chain.sent.index(h)
        if i == 1:
            return {"blockNumber": "0x1"}  # missing fields
        return {"blockNumber": hex(1000 + i), "transactionIndex": "0x0", "gasUsed": hex(21000), "effectiveGasPrice": hex(GAS_PRICE)}

    chain.receipt_override = mixed
    e = make(tmp_path, max_txs=3, chain=chain)
    s = e.probe.run()
    assert s["receipts_found"] == 2 and s["finalize_error"] == ["RpcError"]
    finals = [r for r in records(e) if r["kind"] == "final"]
    assert [("receipt_error" in f) for f in finals] == [False, True, False]
    assert "block_number" not in finals[1]  # partial parse is not merged


def test_finalize_and_final_records_exceptions_still_write_scene(tmp_path: Path):
    e = make(tmp_path, max_txs=2)
    e.probe._finalize_live = lambda: (_ for _ in ()).throw(TypeError("boom"))
    s = e.probe.run()
    assert s["finalize_error"] == ["TypeError"] and _scene(e)["stop"]["reason"] == "max_txs"
    e2 = make(sub(tmp_path, "b"), max_txs=2)
    e2.probe._final_records = lambda extra: (_ for _ in ()).throw(ValueError("x"))
    s2 = e2.probe.run()
    assert s2["finalize_error"] == ["ValueError"] and s2["n_sent_normal"] == 2
    assert _scene(e2)["summary"]["stop_reason"] == "max_txs"
    e3 = make(sub(tmp_path, "c"), max_txs=2)
    e3.probe.summarize = lambda finals, extra: (_ for _ in ()).throw(KeyError("k"))
    e3.probe.run()
    sc = _scene(e3)
    assert sc["summary"]["finalize_error"] == ["KeyError"] and sc["summary"]["n_attempts"] == 2


def test_sigterm_sets_stop_then_writes_scene(tmp_path: Path):
    e = make(tmp_path, max_txs=50)
    e.transport.script = lambda idx, p, t: e.probe._on_signal(signal.SIGTERM, None) if idx == 2 else None
    s = e.probe.run()
    sc = _scene(e)
    assert s["stop_reason"] == "signal_SIGTERM" == sc["stop"]["reason"] == sc["summary"]["stop_reason"]
    assert len(e.transport.calls) == 2 and s["receipts_found"] == 2  # read-only finalize still ran
    assert "signal_SIGTERM" not in lp.NORMAL_STOP_REASONS  # exit code non-zero


def test_sigint_before_first_send(tmp_path: Path):
    e = make(tmp_path)
    e.probe._on_signal(signal.SIGINT, None)
    assert e.probe.run()["stop_reason"] == "signal_SIGINT" and e.transport.calls == []


def test_stop_json_written_at_stop_time_even_if_finish_never_runs(tmp_path: Path):
    e = make(tmp_path)
    e.probe._stop("kill_file", "x")
    assert json.loads(Path(e.cfg.out_dir, "stop.json").read_text())["reason"] == "kill_file"


def test_run_main_installs_and_restores_signal_handlers(tmp_path: Path, monkeypatch):
    before = {sg: signal.getsignal(sg) for sg in (signal.SIGTERM, signal.SIGINT)}
    seen: Dict[str, Any] = {}

    def fake_run(self):
        seen["term"] = signal.getsignal(signal.SIGTERM)
        seen["int"] = signal.getsignal(signal.SIGINT)
        seen["probe"] = self
        return {"stop_reason": "max_txs", "n_attempts": 0, "spend_upper_bound_eth": "0"}

    monkeypatch.setattr(lp.Probe, "run", fake_run)
    assert lp.main(["run", "--out-dir", str(tmp_path / "o")], env={}) == 0
    assert seen["term"].__self__ is seen["probe"] and seen["int"].__self__ is seen["probe"]
    assert {sg: signal.getsignal(sg) for sg in before} == before


# ---- item 3: restricted signer ----
def _good_tx(addr: str = ADDR) -> Dict[str, Any]:
    return {"type": 2, "chainId": 4663, "nonce": 3, "to": addr, "value": 0, "gas": 21000,
            "maxFeePerGas": 30_000_000, "maxPriorityFeePerGas": 0, "data": "0x"}


def test_probe_signer_surface_is_restricted():
    assert ps.__all__ == ["ProbeSigner", "SignRefused", "HARD_MAX_GAS", "HARD_MAX_FEE", "CHAIN_ID"]
    assert not hasattr(ps.ProbeSigner, "sign") and not hasattr(ps, "sign")
    assert hasattr(ps.ProbeSigner, "sign_self_transfer")
    assert ps.HARD_MAX_GAS == 100_000 and lp.HARD_MAX_GAS == ps.HARD_MAX_GAS
    assert lp.HARD_MAX_FEE_GWEI * lp.WEI_PER_GWEI == ps.HARD_MAX_FEE == 2 * 10**9
    doc = (Path(ps.__file__).parent / "signer.py").read_text()
    assert "probe_signer" in doc and "latency_probe" in doc  # documented exception in signer.py


_MUTATIONS = {
    "to_other": ("to", "0x" + "22" * 20), "to_none": ("to", None), "to_empty": ("to", ""),
    "value_1": ("value", 1), "value_true": ("value", True), "value_str": ("value", "0x0"),
    "data_payload": ("data", "0xdeadbeef"), "data_zero_byte": ("data", "0x00"), "data_bytes": ("data", b"\x01"),
    "data_none": ("data", None), "data_list": ("data", []),
    "chain_1": ("chainId", 1), "chain_true": ("chainId", True), "chain_str": ("chainId", "4663"),
    "type_0": ("type", 0), "type_1": ("type", 1), "type_4": ("type", 4),
    "gas_over": ("gas", ps.HARD_MAX_GAS + 1), "gas_zero": ("gas", 0), "gas_neg": ("gas", -1), "gas_true": ("gas", True),
    "fee_over": ("maxFeePerGas", ps.HARD_MAX_FEE + 1), "fee_zero": ("maxFeePerGas", 0), "fee_neg": ("maxFeePerGas", -1),
    "fee_float": ("maxFeePerGas", 1e7), "prio_over_fee": ("maxPriorityFeePerGas", 30_000_001),
    "prio_neg": ("maxPriorityFeePerGas", -1), "nonce_neg": ("nonce", -1), "nonce_true": ("nonce", True),
    "nonce_str": ("nonce", "3"),
    "access_list": ("accessList", []), "extra_key": ("gasPrice", 1), "extra_data2": ("input", "0x"),
}


@pytest.mark.parametrize("name", sorted(_MUTATIONS))
def test_assert_self_transfer_rejects_each_mutation(name: str):
    ps._assert_self_transfer(_good_tx(), ADDR)  # baseline passes
    tx = _good_tx()
    k, v = _MUTATIONS[name]
    tx[k] = v
    with pytest.raises(ps.SignRefused):
        ps._assert_self_transfer(tx, ADDR)


def test_assert_self_transfer_missing_key_and_boundaries():
    tx = _good_tx()
    del tx["data"]
    with pytest.raises(ps.SignRefused):
        ps._assert_self_transfer(tx, ADDR)
    with pytest.raises(ps.SignRefused):
        ps._assert_self_transfer("not a dict", ADDR)  # type: ignore[arg-type]
    for data in ("", "0x", b""):
        ps._assert_self_transfer({**_good_tx(), "data": data}, ADDR)
    ps._assert_self_transfer({**_good_tx(), "gas": ps.HARD_MAX_GAS, "maxFeePerGas": ps.HARD_MAX_FEE,
                              "maxPriorityFeePerGas": ps.HARD_MAX_FEE}, ADDR)
    ps._assert_self_transfer({**_good_tx(), "to": ADDR.upper().replace("0X", "0x")}, ADDR)  # case-insensitive address


class _SpyAcct:
    address = ADDR

    def sign_transaction(self, tx):  # pragma: no cover - must never be reached by a refused tx
        raise AssertionError("signing must not be reached")


def _signer_with_spy(monkeypatch) -> "ps.ProbeSigner":
    pytest.importorskip("eth_account")
    signer = ps.ProbeSigner(lp.Redacted(os.urandom(32)))
    object.__setattr__(signer, "_acct", _SpyAcct())
    object.__setattr__(signer, "_address", ADDR)
    return signer


@pytest.mark.parametrize("name", sorted(_MUTATIONS))
def test_public_path_refuses_mutated_tx_without_signing(monkeypatch, name: str):
    signer = _signer_with_spy(monkeypatch)
    k, v = _MUTATIONS[name]
    orig = ps.ProbeSigner._build

    def mutated(self, *a):
        tx = orig(self, *a)
        tx[k] = v
        return tx

    monkeypatch.setattr(ps.ProbeSigner, "_build", mutated)
    with pytest.raises(ps.SignRefused):
        signer.sign_self_transfer(3, 30_000_000, 0, 21000)


@pytest.mark.parametrize("args", [
    (3, 30_000_000, 0, ps.HARD_MAX_GAS + 1), (3, ps.HARD_MAX_FEE + 1, 0, 21000), (3, 0, 0, 21000),
    (3, 30_000_000, 30_000_001, 21000), (-1, 30_000_000, 0, 21000), (True, 30_000_000, 0, 21000),
    (3, 30_000_000, -1, 21000), (3, 30_000_000, 0, 0),
])
def test_public_path_refuses_bad_parameters_without_signing(monkeypatch, args):
    signer = _signer_with_spy(monkeypatch)
    with pytest.raises(ps.SignRefused):
        signer.sign_self_transfer(*args)


def test_probe_signer_signs_exact_shape_and_hides_key():
    pytest.importorskip("eth_account")
    from eth_account import Account
    from eth_account.typed_transactions import TypedTransaction
    from hexbytes import HexBytes

    key = os.urandom(32)
    signer = ps.ProbeSigner(lp.Redacted(key))
    assert key.hex() not in repr(signer) + str(signer)
    with pytest.raises(TypeError):
        pickle.dumps(signer)
    raw, h = signer.sign_self_transfer(5, 30_000_000, 1000, 21000)
    assert h == keccak(raw)
    tx = TypedTransaction.from_bytes(HexBytes(raw)).as_dict()
    assert tx["nonce"] == 5 and tx["value"] == 0 and tx["gas"] == 21000 and tx["chainId"] == 4663
    assert "0x" + bytes(tx["to"]).hex() == signer.address.lower() and bytes(tx["data"]) == b""
    assert tx["maxFeePerGas"] == 30_000_000 and tx["maxPriorityFeePerGas"] == 1000 and not tx.get("accessList")
    assert Account.recover_transaction(raw).lower() == signer.address.lower()


# ---- item 4: receipt polling limits ----
def test_receipt_polling_rate_and_total_time_bounded(tmp_path: Path):
    e = make(tmp_path, max_txs=30, max_rate_per_sec=5, chain=FakeChain(no_receipts=True), receipt_timeout_seconds=5.0)
    e.probe.run()
    t = e.read_transport.receipt_times
    assert len(t) > 30  # polled more than one round
    assert all(b - a >= lp.RECEIPT_MIN_INTERVAL - 1e-9 for a, b in zip(t, t[1:]))  # <= 10 reads/s
    assert t[-1] - t[0] <= 5.0 + 1e-6
    assert len(t) <= int(5.0 / lp.RECEIPT_MIN_INTERVAL) + 2


def test_receipt_total_time_hard_capped_and_sleeps_between_rounds(tmp_path: Path):
    e = make(tmp_path, max_txs=2, chain=FakeChain(no_receipts=True), receipt_timeout_seconds=10_000.0)
    e.probe.run()
    t = e.read_transport.receipt_times
    assert t[-1] - t[0] <= lp.HARD_MAX_RECEIPT_SECONDS + 1e-6
    rounds = [b - a for a, b in zip(t[::2], t[2::2])]  # 2 txs per round
    assert rounds and all(r >= lp.RECEIPT_ROUND_SLEEP - 1e-9 for r in rounds[:-1])


def test_receipt_timeout_config_bounds():
    p = lp._build_parser()
    for v in ("121", "-1", "nan", "inf"):
        cfg, errs = lp.config_from_args(p.parse_args([f"--receipt-timeout-seconds={v}"]), {})
        assert cfg is None and errs, v
    cfg, errs = lp.config_from_args(p.parse_args(["--receipt-timeout-seconds=120"]), {})
    assert errs == []


# ---- item 5: read endpoint ----
def _armed_args(tmp_path: Path, **kw: Any) -> argparse.Namespace:
    return _args(key_file=str(_key_file(tmp_path)), **kw)


def test_read_rpc_url_flag_is_gone_from_argv():
    with pytest.raises(SystemExit):
        lp._build_parser().parse_args(["--read-rpc-url", "https://x.example/KEY"])
    assert "read-rpc-url" not in " ".join(a for act in lp._build_parser()._actions for a in act.option_strings)


@pytest.mark.parametrize("url,ok", [
    ("https://rpc.mainnet.chain.robinhood.com", True),
    ("https://rpc.mainnet.chain.robinhood.com/", True),
    ("http://rpc.mainnet.chain.robinhood.com", False),
    ("https://sequencer.mainnet.chain.robinhood.com", False),  # the sequencer does not serve reads: not a read host
    ("https://rpc.evil.example/KEY123", False),
    ("ftp://sequencer.mainnet.chain.robinhood.com", False),
    ("not a url", False),
])
def test_live_read_endpoint_allowlist(tmp_path: Path, url: str, ok: bool):
    args = _armed_args(tmp_path)
    assert (lp.check_live_armed(args, {"RH_PROBE_ARMED": "1", "RH_PROBE_READ_RPC": url}) == []) is ok


def test_live_read_endpoint_explicit_host_allow(tmp_path: Path):
    env = {"RH_PROBE_ARMED": "1", "RH_PROBE_READ_RPC": "https://rpc.provider.example/v2/SECRETKEY"}
    assert lp.check_live_armed(_armed_args(tmp_path), env)
    assert lp.check_live_armed(_armed_args(tmp_path, allow_read_rpc_host="other.example"), env)
    assert lp.check_live_armed(_armed_args(tmp_path, allow_read_rpc_host=""), env)
    assert lp.check_live_armed(_armed_args(tmp_path, allow_read_rpc_host="RPC.Provider.Example"), env) == []
    plain_http = {"RH_PROBE_ARMED": "1", "RH_PROBE_READ_RPC": "http://rpc.provider.example/"}
    assert lp.check_live_armed(_armed_args(tmp_path, allow_read_rpc_host="rpc.provider.example"), plain_http)
    problems = " ".join(lp.check_live_armed(_armed_args(tmp_path), env))
    assert "SECRETKEY" not in problems  # refusal text never echoes the keyed URL


def test_read_url_only_from_env(tmp_path: Path):
    p = lp._build_parser()
    cfg, errs = lp.config_from_args(p.parse_args([]), {"RH_PROBE_READ_RPC": "https://rpc.example/KEY"})
    assert errs == [] and cfg.read_rpc_url == "https://rpc.example/KEY"
    cfg, _ = lp.config_from_args(p.parse_args([]), {})
    assert cfg.read_rpc_url == lp.READ_RPC_URL == "https://rpc.mainnet.chain.robinhood.com"
    assert cfg.sequencer_url == lp.SEQUENCER_URL  # send endpoint unchanged


@pytest.mark.parametrize("url", ["https://user:pw@sequencer.mainnet.chain.robinhood.com", "https://sequencer.mainnet.chain.robinhood.com/v2/KEY",
                                 "https://sequencer.mainnet.chain.robinhood.com/?key=abc"])
def test_keyed_sequencer_url_in_argv_rejected(url: str):
    cfg, errs = lp.config_from_args(lp._build_parser().parse_args(["--sequencer-url", url]), {})
    assert cfg is None and any("sequencer-url" in x for x in errs)
    assert "KEY" not in " ".join(errs) and "abc" not in " ".join(errs)


def test_preflight_chain_id_checked_on_read_endpoint_only(tmp_path: Path):
    e = make(tmp_path, chain=FakeChain(chain_id=1))  # READ endpoint reports the wrong chain
    s = e.probe.run()
    assert s["stop_reason"] == "plan_error" and "chain id 1" in s["stop_detail"]
    assert e.transport.calls == [] and e.signer.signed == []
    e3 = make(sub(tmp_path, "ok"), max_txs=1)  # sequencer only knows send methods; reads fine
    assert e3.probe.run()["n_sent_normal"] == 1
    assert e3.transport.chain_id_calls == 1 + 3 + 1  # reachability + 3 handshakes + warm-up (all eth_chainId)


def test_send_endpoint_only_accepts_send_methods_and_all_reads_use_the_read_endpoint(tmp_path: Path):
    e = make(tmp_path, max_txs=4, conditional_tests=1, fee_refresh_every=2, nonce_check_every=2)
    s = e.probe.run()
    assert s["stop_reason"] == "max_txs" and s["n_sent_normal"] == 3
    assert e.transport.stray_methods == []  # the send endpoint never saw a read method
    assert {p["method"] for p, _ in e.transport.calls} == {"eth_sendRawTransaction", "eth_sendRawTransactionConditional"}
    reads = set(e.chain.read_calls)
    assert {"eth_chainId", "eth_gasPrice", "eth_maxPriorityFeePerGas", "eth_getTransactionCount", "eth_getBalance",
            "eth_blockNumber", "eth_estimateGas", "eth_getTransactionReceipt"} <= reads  # all served by the read endpoint
    assert e.chain.read_calls.count("eth_chainId") == 1  # verified once, on the read endpoint


def test_nonce_and_balance_checks_run_on_the_read_endpoint(tmp_path: Path):
    e = make(tmp_path, max_txs=6, conditional_tests=2, nonce_check_every=2)
    e.probe.run()
    assert e.transport.stray_methods == []
    # preflight(2) + after each conditional(2) + periodic every 2 normals (2 of 4) + finalize(2)
    assert e.chain.read_calls.count("eth_getTransactionCount") >= 2 + 2 + 2 + 2
    assert e.chain.read_calls.count("eth_getBalance") >= 4  # preflight, before/after conditional, finalize


def test_default_send_endpoint_answer_is_a_valid_handshake_sample(tmp_path: Path):
    e = make(tmp_path, max_txs=2, handshake_probes=3)
    s = e.probe.run()
    hs = [r for r in records(e) if r["kind"] == "handshake"]
    assert len(hs) == 3 and all(h["error_code"] == -32601 for h in hs)  # error responses are samples, not failures
    assert s["handshake"]["n"] == 3 and s["handshake"]["error_codes"] == [-32601]
    assert s["handshake"]["rtt_ms"]["p50"] == pytest.approx(44.0)
    wu = [r for r in records(e) if r["kind"] == "warmup"][0]
    assert wu["error_code"] == -32601 and s["warmup_error_code"] == -32601 and s["warmup_rtt_ms"] == pytest.approx(4.0)
    assert s["stop_reason"] == "max_txs"


@pytest.mark.parametrize("mode", ["unreachable", "http500", "http403_method_missing", "other_error", "bad_json"])
def test_send_endpoint_unreachable_or_unusable_is_plan_error(tmp_path: Path, mode: str):
    e = make(tmp_path)
    e.transport.mode = mode
    s = e.probe.run()
    assert s["stop_reason"] == "plan_error" and "send endpoint not usable" in s["stop_detail"]
    assert e.transport.calls == [] and e.signer.signed == [] and e.transport.chain_id_calls == 1  # stopped at preflight
    assert Path(e.cfg.out_dir, "stop.json").exists() and Path(e.cfg.out_dir, "summary.json").exists()


def test_send_endpoint_answering_chain_id_is_fine_if_4663_else_plan_error(tmp_path: Path):
    e = make(tmp_path, max_txs=1)
    e.transport.mode = "result"
    assert e.probe.run()["n_sent_normal"] == 1
    e2 = make(sub(tmp_path, "w"))
    e2.transport.mode, e2.transport.send_chain_id = "result", 1
    s = e2.probe.run()
    assert s["stop_reason"] == "plan_error" and e2.transport.calls == []


def test_read_endpoint_wrong_chain_even_if_send_endpoint_is_fine(tmp_path: Path):
    e = make(tmp_path, chain=FakeChain(chain_id=1337))
    e.transport.mode = "result"
    assert e.probe.run()["stop_reason"] == "plan_error" and e.transport.calls == []


@pytest.mark.parametrize("mode", ["unreachable", "http500", "other_error", "bad_json"])
def test_handshake_failures_are_real_failures(tmp_path: Path, mode: str):
    e = make(tmp_path, handshake_probes=2)
    orig = e.transport._chain_id_response
    n = []

    def late_break():  # preflight reachability OK, then the endpoint degrades
        n.append(1)
        if len(n) == 1:
            return orig()
        e.transport.mode = mode
        return orig()

    e.transport._chain_id_response = late_break
    s = e.probe.run()
    assert s["stop_reason"] == "read_error" and e.transport.calls == [] and s["handshake"]["n"] == 0


def test_dry_run_read_chain_probes_send_endpoint_but_never_sends(tmp_path: Path):
    e = make(tmp_path, mode="dry-run", max_txs=3, dry_run_read_chain=True, handshake_probes=2)
    probe = lp.Probe(e.cfg, clock=e.clock, writer=e.writer, reader=e.reader, address=ADDR, transport=e.transport)
    s = probe.run()
    assert s["simulated"] and s["stop_reason"] == "max_txs" and s["n_sent_normal"] == 3
    assert e.transport.calls == []  # no send method ever reached the transport (dry-run)
    assert e.transport.chain_id_calls == 1 + 2 + 1 and e.transport.stray_methods == []
    assert s["handshake"]["error_codes"] == [-32601]
    with pytest.raises(lp.SendRefused):
        probe._send_raw(b"\x02abc")


def test_dry_run_read_chain_send_endpoint_down_is_plan_error(tmp_path: Path):
    e = make(tmp_path, mode="dry-run", dry_run_read_chain=True)
    e.transport.mode = "unreachable"
    probe = lp.Probe(e.cfg, clock=e.clock, writer=e.writer, reader=e.reader, address=ADDR, transport=e.transport)
    assert probe.run()["stop_reason"] == "plan_error"


def test_classify_send_endpoint_probe_unit():
    R = lp.TransportResult
    f = lp.classify_send_endpoint_probe
    assert f(R(200, {"error": {"code": -32601, "message": "x"}}, None, "new"))[:2] == (True, -32601)
    assert f(R(200, {"error": {"code": -32000, "message": "the method eth_chainId does not exist/is not available"}}, None, "new"))[0]
    assert f(R(200, {"result": "0x1237"}, None, "new"))[:2] == (True, None)
    for bad in (R(200, {"result": "0x1"}, None, "new"), R(200, {"result": "zz"}, None, "new"), R(200, {}, None, "new"),
                R(200, {"error": {"code": -32000, "message": "boom"}}, None, "new"), R(200, [], None, "new"),
                R(201, {"error": {"code": -32601, "message": "x"}}, None, "new"), R(None, None, "ConnectError", "new"),
                R(200, {"error": "str"}, None, "new")):
        assert f(bad)[0] is False


def test_live_read_host_default_and_docs():
    assert lp.READ_RPC_URL == "https://rpc.mainnet.chain.robinhood.com"
    assert "rpc.mainnet.chain.robinhood.com" in lp.LIVE_ALLOWED_READ_HOSTS
    assert "sequencer.mainnet.chain.robinhood.com" not in lp.LIVE_ALLOWED_READ_HOSTS


# ---- item 6: conditional whitelist ----
@pytest.mark.parametrize("msg,expected_match", [
    ("TimestampMax condition not met", "timestamp_max"),
    ("timestampmax condition not met", "timestamp_max"),
    ("TIMESTAMPMAX CONDITION NOT MET", "timestamp_max"),
    ("conditions check failed for old state:TimestampMax condition not met", "old_state:timestamp_max"),
    ("conditions check failed for old state: TimestampMax condition not met", "old_state:timestamp_max"),
])
@pytest.mark.parametrize("code", [-32003, -32000])
def test_conditional_expected_rejections_whitelisted(tmp_path: Path, msg: str, expected_match: str, code: int):
    e = make(tmp_path, max_txs=4, conditional_tests=2, script=lambda i, p, t: err_code(code, msg) if i <= 2 else None)
    s = e.probe.run()
    assert s["stop_reason"] == "max_txs" and s["n_conditional"] == 2 and s["n_sent_normal"] == 2
    cond = [r for r in records(e) if r["kind"] == "conditional"]
    assert [c["rejection_match"] for c in cond] == [expected_match] * 2
    assert cond[0]["rpc_error"] == {"code": code, "message": msg}  # original text preserved
    assert s["conditional_outcomes"][0]["rpc_error"]["message"] == msg


@pytest.mark.parametrize("code,msg,reason", [
    (-32000, "insufficient funds for gas * price + value", "conditional_unexpected_rejection"),
    (-32601, "the method eth_sendRawTransactionConditional does not exist/is not available", "conditional_unexpected_rejection"),
    (-32601, "condition not met", "conditional_unexpected_rejection"),  # method-not-found never whitelisted
    (-32602, "invalid argument 1: json: cannot unmarshal", "conditional_unexpected_rejection"),
    (-32000, "internal error", "conditional_unexpected_rejection"),
    (-32003, "nonce too low", "nonce_conflict"),
    (-32003, "sender blocked by compliance", "compliance_reject"),
    (-32000, "rate limit exceeded", "conditional_unexpected_rejection"),
    # review round 3: code -32003 alone must NOT whitelist anything
    (-32003, "insufficient funds for gas * price + value", "conditional_unexpected_rejection"),
    (-32003, "rate limit exceeded", "conditional_unexpected_rejection"),
    (-32003, "transaction underpriced", "conditional_unexpected_rejection"),
    (-32003, "gas limit exceeded", "conditional_unexpected_rejection"),
    (-32003, "max fee per gas less than block base fee", "conditional_unexpected_rejection"),
    (-32003, "insufficient balance", "conditional_unexpected_rejection"),
    (-32003, "anything at all", "conditional_unexpected_rejection"),
    (-32003, "", "conditional_unexpected_rejection"),
    # exclusion words veto even an otherwise matching phrase
    (-32003, "conditions not met: insufficient funds", "conditional_unexpected_rejection"),
    (-32003, "block number out of range (rate limited)", "conditional_unexpected_rejection"),
    (-32003, "conditions not met, gas too low", "conditional_unexpected_rejection"),
    # phrase alone (wrong / missing code) is not enough either
    (-32000, "block number out of range", "conditional_unexpected_rejection"),
    (-32000, "conditions not met", "conditional_unexpected_rejection"),
    (-32000, "blockNumberMax exceeded", "conditional_unexpected_rejection"),
    (-32602, "options check failed", "conditional_unexpected_rejection"),
    # loose fragments of the old regex are no longer phrases
    (-32003, "block number max", "conditional_unexpected_rejection"),
    (-32003, "blockNumberMax", "conditional_unexpected_rejection"),
    (-32003, "conditions failed", "conditional_unexpected_rejection"),
])
def test_conditional_unexpected_rejections_stop(tmp_path: Path, code: int, msg: str, reason: str):
    e = make(tmp_path, max_txs=10, conditional_tests=3, script=lambda i, p, t: err_code(code, msg))
    s = e.probe.run()
    assert s["stop_reason"] == reason and s["stop_detail"] == msg  # original text kept
    assert len(e.transport.calls) == 1 and s["n_sent_normal"] == 0  # no further sends, no retry
    failed = [r for r in records(e) if r["kind"] == "conditional_failed"]
    assert failed and failed[0]["rpc_error"]["message"] == msg
    assert reason not in lp.NORMAL_STOP_REASONS


def test_match_expected_conditional_rejection_unit():
    f = lp.match_expected_conditional_rejection

    # 6 phrases x 2 error codes
    phrases = [
        ("BlockNumberMin condition not met", "blocknumber_min"),
        ("BlockNumberMax condition not met", "blocknumber_max"),
        ("TimestampMin condition not met", "timestamp_min"),
        ("TimestampMax condition not met", "timestamp_max"),
        ("Storage slot value condition not met", "slot_value"),
        ("Storage root hash condition not met", "storage_root"),
    ]
    for code in (-32003, -32000):
        for text, kind in phrases:
            assert f({"code": code, "message": text}) == kind
            assert f({"code": code, "message": text.lower()}) == kind
            assert f({"code": code, "message": text.upper()}) == kind
            # with old state prefix (with and without space after colon)
            assert f({"code": code, "message": f"conditions check failed for old state:{text}"}) == f"old_state:{kind}"
            assert f({"code": code, "message": f"conditions check failed for old state: {text}"}) == f"old_state:{kind}"

    # Veto codes
    for veto_code in (-32601, -32602, -32005):
        assert f({"code": veto_code, "message": "Storage slot value condition not met"}) is None

    # Other codes
    for other_code in (-32001, -32002, 1, 0, 200):
        assert f({"code": other_code, "message": "Storage slot value condition not met"}) is None

    # Nonce errors veto
    for nonce_msg in ("nonce too low", "nonce too high", "already known", "replacement transaction"):
        assert f({"code": -32003, "message": f"{nonce_msg}: Storage slot value condition not met"}) is None

    # Compliance errors veto
    for comp_msg in ("compliance", "sanction", "blocked address", "blacklist"):
        assert f({"code": -32003, "message": f"{comp_msg}: Storage slot value condition not met"}) is None

    # Exclusion words veto
    assert f({"code": -32003, "message": "max fee per gas less than block base fee"}) is None
    assert f({"code": -32003, "message": "insufficient funds: Storage slot value condition not met"}) is None
    assert f({"code": -32000, "message": "gas limit exceeded: BlockNumberMax condition not met"}) is None

    # Unrelated message on -32000 / -32003
    assert f({"code": -32000, "message": "rate limit exceeded"}) is None
    assert f({"code": -32000, "message": "internal error"}) is None
    assert f({"code": -32003, "message": "anything at all"}) is None
    assert f({"code": -32003, "message": ""}) is None
    assert f({"code": -32003, "message": "conditions not met"}) is None

    # Malformed inputs
    assert f(None) is None and f("x") is None and f({}) is None  # type: ignore[arg-type]


# ---- item 7: finite / bounded config ----
@pytest.mark.parametrize("flag", ["--max-rate-per-sec", "--window-seconds", "--fee-headroom", "--settle-seconds",
                                  "--receipt-timeout-seconds", "--http-timeout"])
@pytest.mark.parametrize("val", ["nan", "inf", "-inf", "NaN", "Infinity"])
def test_float_flags_reject_nan_inf(flag: str, val: str):
    cfg, errs = lp.config_from_args(lp._build_parser().parse_args([f"{flag}={val}"]), {})
    assert cfg is None and errs and "finite" in errs[0]


@pytest.mark.parametrize("flag", ["--max-spend-eth", "--max-fee-gwei", "--assume-gas-price-gwei", "--assume-balance-eth"])
@pytest.mark.parametrize("val", ["NaN", "sNaN", "Infinity", "-Infinity", "nan", "inf"])
def test_decimal_flags_reject_nan_inf(flag: str, val: str):
    cfg, errs = lp.config_from_args(lp._build_parser().parse_args([f"{flag}={val}"]), {})
    assert cfg is None and errs  # must not crash with InvalidOperation either


def test_gas_limit_bounds():
    p = lp._build_parser()
    assert lp.config_from_args(p.parse_args(["--gas-limit", "100000"]), {})[1] == []
    for v in ("100001", "20999", "0", "-5"):
        assert lp.config_from_args(p.parse_args([f"--gas-limit={v}"]), {})[0] is None, v
    assert lp.main(["run", "--gas-limit", "100001"], env={}) == 2


# ---- item 8: trust_env ----
def test_http_session_ignores_environment(monkeypatch):
    pytest.importorskip("requests")
    monkeypatch.setenv("HTTPS_PROXY", "http://evil-proxy.invalid:3128")
    monkeypatch.setenv("https_proxy", "http://evil-proxy.invalid:3128")
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", "/nonexistent/ca.pem")
    s = lp.HttpTransport("https://sequencer.invalid", 1.0)._new_session()
    assert s.trust_env is False
    merged = s.merge_environment_settings("https://sequencer.invalid/", {}, None, None, None)
    assert merged["proxies"] == {} and merged["verify"] is True


# ---- item 9: output permissions + gitignore ----
def test_output_dir_0700_and_files_0600_even_with_umask_0(tmp_path: Path):
    old = os.umask(0)
    try:
        e = make(tmp_path, max_txs=2)
        e.probe.run()
    finally:
        os.umask(old)
    out = Path(e.cfg.out_dir)
    assert stat.S_IMODE(out.stat().st_mode) == 0o700
    for name in ("records.jsonl", "summary.json", "stop.json"):
        assert stat.S_IMODE((out / name).stat().st_mode) == 0o600, name


def test_existing_output_dir_must_already_be_0700_and_is_not_chmodded(tmp_path: Path, capsys):
    d = tmp_path / "loose"
    d.mkdir()
    os.chmod(d, 0o755)
    with pytest.raises(lp.ProbeError):
        lp.RecordWriter(str(d))
    assert stat.S_IMODE(d.stat().st_mode) == 0o755
    assert lp.main(["run", "--out-dir", str(d)], env={}) == 2
    ok = tmp_path / "ok"
    ok.mkdir()
    os.chmod(ok, 0o700)
    lp.RecordWriter(str(ok)).write_json("x.json", {"a": 1})
    assert stat.S_IMODE((ok / "x.json").stat().st_mode) == 0o600


def test_preexisting_loose_file_is_tightened(tmp_path: Path):
    d = tmp_path / "o"
    w = lp.RecordWriter(str(d))
    (d / "summary.json").write_text("{}")
    os.chmod(d / "summary.json", 0o666)
    w.write_json("summary.json", {"a": 1})
    assert stat.S_IMODE((d / "summary.json").stat().st_mode) == 0o600


def test_probe_out_is_gitignored():
    root = Path(lp.__file__).resolve().parents[2]
    assert "probe_out/" in (root / ".gitignore").read_text().splitlines()


# ---- surviving mutants: keystore password-file permissions, docs ----
@pytest.mark.parametrize("mode", [0o640, 0o604, 0o620, 0o602, 0o644, 0o660, 0o666, 0o610, 0o601])
def test_password_file_any_group_or_world_bit_is_rejected(tmp_path: Path, mode: int):
    pytest.importorskip("eth_account")
    kf = _key_file(tmp_path, content='{"crypto": {}}')
    pw = tmp_path / "secrets" / "pw"
    pw.write_text("pw\n")
    os.chmod(pw, mode)
    with pytest.raises(lp.KeyFileError, match="password file rejected"):
        lp.load_key(str(kf), str(pw))


@pytest.mark.parametrize("mode", [0o600, 0o400])
def test_password_file_owner_only_modes_pass_the_perm_gate(tmp_path: Path, mode: int):
    pytest.importorskip("eth_account")
    kf = _key_file(tmp_path, content='{"crypto": {}}')
    pw = tmp_path / "secrets" / "pw"
    pw.write_text("pw\n")
    os.chmod(pw, mode)
    with pytest.raises(lp.KeyFileError, match="cannot decrypt"):  # got past the gate, failed on the fake keystore
        lp.load_key(str(kf), str(pw))


def test_password_file_symlink_missing_and_directory_rejected(tmp_path: Path):
    kf = _key_file(tmp_path, content='{"crypto": {}}')
    real = tmp_path / "secrets" / "real_pw"
    real.write_text("pw")
    os.chmod(real, 0o600)
    link = tmp_path / "secrets" / "link_pw"
    link.symlink_to(real)
    for target in (link, tmp_path / "secrets" / "nope", tmp_path / "secrets"):
        with pytest.raises(lp.KeyFileError, match="password file rejected"):
            lp.load_key(str(kf), str(target))
    assert lp.check_secret_file_perms(str(real)) == []


def test_keystore_requires_password_file_arg(tmp_path: Path):
    kf = _key_file(tmp_path, content='{"crypto": {}}')
    with pytest.raises(lp.KeyFileError, match="requires --keystore-password-file"):
        lp.load_key(str(kf), None)


def test_eth_account_install_instruction_documented():
    for mod in (lp, ps):
        assert "pip install eth-account==0.13.7" in (mod.__doc__ or "")


# ===========================================================================
# Review round 3: measurement method, signals, unparsed receipts, owner checks
# ===========================================================================
# ---- measurement: handshake stats, warm-up, seq=1, real connection counter ----
def test_handshake_probes_run_fresh_before_window_and_are_free(tmp_path: Path):
    e = make(tmp_path, max_txs=3, handshake_probes=4)
    s = e.probe.run()
    # preflight (reused) , 4 handshakes (all fresh), warm-up (same long-lived session, not fresh)
    assert e.transport.chain_id_fresh == [False, True, True, True, True, False]
    hs = [r for r in records(e) if r["kind"] == "handshake"]
    assert len(hs) == 4 and all(h["fresh"] for h in hs)
    assert s["handshake"]["n"] == 4 and s["handshake"]["rtt_ms"]["p50"] == pytest.approx(44.0)  # 4ms + 40ms handshake
    assert s["warmup_rtt_ms"] == pytest.approx(4.0)
    kinds = [r["kind"] for r in records(e)]
    assert kinds.index("warmup") > max(i for i, k in enumerate(kinds) if k == "handshake")
    assert kinds.index("warmup") < kinds.index("send")  # warm-up precedes the first send
    assert e.probe.spent_upper == 3 * WORST  # handshakes/warm-up spend nothing
    assert all(p["method"] != "eth_chainId" for p, _ in e.transport.calls)  # never counted as sends


def test_window_opens_after_handshake_and_warmup(tmp_path: Path):
    e = make(tmp_path, max_txs=100, handshake_probes=50, window_seconds=2.5)  # handshakes alone take ~7s sim time
    s = e.probe.run()
    assert s["stop_reason"] == "window" and s["n_sent_normal"] == 3  # sends at 0,1,2 of the WINDOW, not eaten by handshakes


def test_handshake_zero_disables_it(tmp_path: Path):
    e = make(tmp_path, max_txs=2, handshake_probes=0)
    s = e.probe.run()
    assert e.transport.chain_id_fresh == [False, False]  # preflight + warm-up only
    assert s["handshake"]["n"] == 0 and s["handshake"]["rtt_ms"]["n"] == 0


def test_kill_file_during_handshake_stops_before_any_send(tmp_path: Path):
    e = make(tmp_path, handshake_probes=5)
    (tmp_path / "KILL").write_text("x")
    s = e.probe.run()
    assert s["stop_reason"] == "kill_file" and e.transport.calls == [] and s["handshake"]["n"] == 0


def test_handshake_read_failure_stops_without_sending(tmp_path: Path):
    e = make(tmp_path, handshake_probes=2)
    orig = e.transport.post

    def flaky(payload, fresh=False):
        if payload["method"] == "eth_chainId" and fresh:
            return lp.TransportResult(None, None, "ConnectTimeout", "new")
        return orig(payload, fresh=fresh)

    e.transport.post = flaky
    s = e.probe.run()
    assert s["stop_reason"] == "read_error" and e.transport.calls == []


def test_dry_run_simulates_handshake_and_warmup(tmp_path: Path):
    e = make(tmp_path, mode="dry-run", max_txs=3, handshake_probes=5)
    s = e.probe.run()
    assert s["simulated"] and s["handshake"]["n"] == 5 and s["warmup_rtt_ms"] == pytest.approx(5.0)
    assert e.transport.calls == [] and e.chain.read_calls == []


def test_handshake_probes_config():
    p = lp._build_parser()
    cfg, errs = lp.config_from_args(p.parse_args([]), {})
    assert errs == [] and cfg.handshake_probes == 10
    assert lp.config_from_args(p.parse_args(["--handshake-probes", "0"]), {})[1] == []
    for v in ("-1", "101"):
        assert lp.config_from_args(p.parse_args([f"--handshake-probes={v}"]), {})[0] is None


def test_first_send_reported_separately_even_when_conditional(tmp_path: Path):
    e = make(tmp_path, max_txs=4, conditional_tests=1, new_conn_every=0)
    s = e.probe.run()
    assert s["first_send"]["seq"] == 1 and s["first_send"]["kind"] == "conditional"
    assert s["latency_ms"]["rtt_reused_conn"]["n"] == 3  # seq 2,3,4 (normal txs); seq 1 excluded


class _Pool:
    value = 0  # stands in for ConnCounter.value


class _PoolSession:
    """Stands in for requests.Session with a real-looking urllib3 pool counter."""

    def __init__(self, opens: List[bool]) -> None:
        self.pool = _Pool()
        self.opens = list(opens)
        self._adapter = type("A", (), {"conn_counter": self.pool})()

    def get_adapter(self, url):
        return self._adapter

    def post(self, url, **kw):
        if self.opens.pop(0):
            self.pool.value += 1  # pool really created a socket
        return type("R", (), {"status_code": 200, "json": lambda _s: {"result": "0x1"}})()

    def close(self):
        pass


def test_connection_type_from_urllib3_pool_counter_not_heuristic(monkeypatch):
    t = lp.HttpTransport("https://sequencer.invalid", 1.0)
    sess = _PoolSession([True, False, False, True, False])  # 4th: server dropped the idle keep-alive -> silent reconnect
    monkeypatch.setattr(t, "_new_session", lambda: sess)
    res = [t.post({}) for _ in range(5)]
    assert [r.conn for r in res] == ["new", "reused", "reused", "new", "reused"]
    assert {r.conn_source for r in res} == {"urllib3_connect_counter"}


def test_fresh_session_is_new_with_its_own_source(monkeypatch):
    t = lp.HttpTransport("https://sequencer.invalid", 1.0)
    monkeypatch.setattr(t, "_new_session", lambda: _PoolSession([True]))
    r = t.post({}, fresh=True)
    assert r.conn == "new" and r.conn_source == "fresh_session"


def test_connection_type_falls_back_to_heuristic_and_says_so(monkeypatch):
    class Plain:  # no get_adapter: counter unavailable
        def post(self, url, **kw):
            return type("R", (), {"status_code": 200, "json": lambda _s: {}})()

        def close(self):
            pass

    t = lp.HttpTransport("https://sequencer.invalid", 1.0)
    monkeypatch.setattr(t, "_new_session", lambda: Plain())
    a, b = t.post({}), t.post({})
    assert (a.conn, b.conn) == ("new", "reused") and a.conn_source == b.conn_source == "heuristic"


def test_connect_failure_counts_as_new_connection(monkeypatch):
    class Boom(_PoolSession):
        def post(self, url, **kw):
            self.pool.value += 1  # socket created, then the request blew up
            raise TimeoutError("x")

    t = lp.HttpTransport("https://sequencer.invalid", 1.0)
    monkeypatch.setattr(t, "_new_session", lambda: Boom([]))
    r = t.post({})
    assert r.error == "TimeoutError" and r.conn == "new" and r.conn_source == "urllib3_connect_counter"


def test_conn_source_recorded_in_records_and_summary(tmp_path: Path):
    e = make(tmp_path, max_txs=2)
    s = e.probe.run()
    assert all(r["conn_source"] == "heuristic" for r in records(e) if r["kind"] == "send")  # fake transport
    assert s["conn_detection"] == ["heuristic"]
    e2 = make(sub(tmp_path, "d"), mode="dry-run", max_txs=2)
    assert e2.probe.run()["conn_detection"] == ["simulated"]


def test_docstring_states_pool_counter_method_and_limits():
    doc = lp.HttpTransport.__doc__
    assert "connect()" in doc and "LIMITS" in doc and "heuristic" in doc


# ---- signals ----
def test_signal_after_stop_reason_already_set_still_shrinks_finalize(tmp_path: Path):
    e = make(tmp_path, max_txs=2, chain=FakeChain(no_receipts=True), settle_seconds=50.0, receipt_timeout_seconds=100.0,
             handshake_probes=0)

    def script(idx, payload, t):
        if idx == 2:
            e.probe._stop("kill_file")  # a reason is already set ...
            e.probe._on_signal(signal.SIGTERM, None)  # ... and then a signal arrives
        return None

    e.transport.script = script
    s = e.probe.run()
    t = e.read_transport.receipt_times
    assert s["stop_reason"] == "kill_file"  # original reason preserved
    assert t[0] - e.probe._last_send_start < 1.0  # settle sleep (50s) skipped
    assert t[-1] - t[0] <= lp.SIGNAL_FINALIZE_SECONDS + 1e-6  # receipts wait capped at a few seconds, not 100
    assert _scene(e)["stop"]["signals_received"] == ["SIGTERM"] and _scene(e)["stop"]["reason"] == "kill_file"


def test_signal_during_finalize_cuts_the_deadline(tmp_path: Path):
    e = make(tmp_path, max_txs=2, chain=FakeChain(no_receipts=True), settle_seconds=0.0, receipt_timeout_seconds=100.0,
             handshake_probes=0)
    orig = e.read_transport.post
    fired = []

    def post(payload, fresh=False):
        if payload["method"] == "eth_getTransactionReceipt" and not fired:
            fired.append(1)
            e.probe._on_signal(signal.SIGINT, None)
        return orig(payload, fresh=fresh)

    e.read_transport.post = post
    e.probe.run()
    t = e.read_transport.receipt_times
    assert t[-1] - t[0] <= lp.SIGNAL_FINALIZE_SECONDS + 0.2


def test_second_signal_writes_stop_json_then_exits_immediately(tmp_path: Path):
    e = make(tmp_path, max_txs=50)

    def script(idx, payload, t):
        if idx == 2:
            e.probe._on_signal(signal.SIGINT, None)
            e.probe._on_signal(signal.SIGINT, None)  # second Ctrl-C
        return None

    e.transport.script = script
    with pytest.raises(SystemExit) as ei:
        e.probe.run()
    assert ei.value.code == 130 and len(e.transport.calls) == 2
    stop = json.loads(Path(e.cfg.out_dir, "stop.json").read_text())
    assert stop["reason"] == "signal_SIGINT" and stop["signals_received"] == ["SIGINT", "SIGINT"]
    assert "second signal" in stop["detail"] and stop["n_attempts"] >= 1


def test_second_signal_keeps_existing_reason_in_stop_json(tmp_path: Path):
    e = make(tmp_path)
    e.probe._stop("max_spend")
    e.probe._on_signal(signal.SIGTERM, None)
    with pytest.raises(SystemExit):
        e.probe._on_signal(signal.SIGTERM, None)
    assert json.loads(Path(e.cfg.out_dir, "stop.json").read_text())["reason"] == "max_spend"


# ---- receipts_unparsed_count / lower-bound labelling ----
def test_unparsed_receipts_counted_and_spend_labelled_lower_bound(tmp_path: Path):
    e = make(tmp_path, max_txs=3, chain=FakeChain(receipt_override=lambda h: "garbage"))
    s = e.probe.run()
    assert s["receipts_unparsed_count"] == 3 and s["spend_actual_kind"] == "lower_bound"
    assert "lower bound" in s["spend_actual_note"] and "下界" in s["spend_actual_note"]
    assert s["spend_actual_wei"] == 0  # number itself is still reported, but flagged as a floor


def test_partially_unparsed_receipts_lower_bound(tmp_path: Path):
    chain = FakeChain()

    def mixed(h):
        i = chain.sent.index(h)
        if i == 1:
            return {"blockNumber": "0x1"}
        return {"blockNumber": hex(1000 + i), "transactionIndex": "0x0", "gasUsed": hex(21000), "effectiveGasPrice": hex(GAS_PRICE)}

    chain.receipt_override = mixed
    e = make(tmp_path, max_txs=3, chain=chain)
    s = e.probe.run()
    assert s["receipts_unparsed_count"] == 1 and s["receipts_found"] == 2 and s["spend_actual_kind"] == "lower_bound"
    assert s["spend_actual_wei"] == 2 * 21000 * GAS_PRICE


def test_all_receipts_parsed_spend_is_exact(tmp_path: Path):
    e = make(tmp_path, max_txs=3)
    s = e.probe.run()
    assert s["receipts_unparsed_count"] == 0 and s["receipts_missing_count"] == 0
    assert s["spend_actual_kind"] == "exact" and s["spend_actual_note"] is None


def test_missing_receipts_also_lower_bound(tmp_path: Path):
    e = make(tmp_path, max_txs=3, chain=FakeChain(no_receipts=True))
    s = e.probe.run()
    assert s["receipts_unparsed_count"] == 0 and s["receipts_missing_count"] == 3 and s["spend_actual_kind"] == "lower_bound"


def test_dry_run_has_no_spend_actual_label(tmp_path: Path):
    s = make(tmp_path, mode="dry-run", max_txs=2).probe.run()
    assert s["spend_actual_kind"] is None and s["receipts_unparsed_count"] == 0


# ---- owner checks (surviving mutant) ----
def test_password_file_owned_by_someone_else_is_rejected(tmp_path: Path, monkeypatch):
    pytest.importorskip("eth_account")
    kf = _key_file(tmp_path, content='{"crypto": {}}')
    pw = tmp_path / "secrets" / "pw"
    pw.write_text("pw\n")
    os.chmod(pw, 0o600)
    assert lp.check_secret_file_perms(str(pw)) == []
    real_uid = os.getuid()
    monkeypatch.setattr(lp.os, "getuid", lambda: real_uid + 1)
    probs = lp.check_secret_file_perms(str(pw))
    assert any("not owned" in p for p in probs)
    with pytest.raises(lp.KeyFileError, match="password file rejected"):
        lp.load_key(str(kf), str(pw))


def test_key_file_owned_by_someone_else_is_rejected(tmp_path: Path, monkeypatch):
    kf = _key_file(tmp_path)
    assert lp.check_key_file_perms(str(kf)) == []
    real_uid = os.getuid()
    monkeypatch.setattr(lp.os, "getuid", lambda: real_uid + 1)
    assert any("not owned" in p for p in lp.check_key_file_perms(str(kf)))


# ===========================================================================
# Review round 4: no under-counted sends on abort; real connect() counter
# ===========================================================================
import shutil  # noqa: E402
import ssl  # noqa: E402
import subprocess  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer  # noqa: E402


def _read_stop(e: Env) -> Dict[str, Any]:
    return json.loads(Path(e.cfg.out_dir, "stop.json").read_text())


def test_charge_then_send_books_spend_and_in_flight_before_the_transport_is_called(tmp_path: Path):
    e = make(tmp_path, max_txs=3)
    snaps: List[Dict[str, Any]] = []

    def script(idx, payload, t):
        snaps.append(_read_stop(e))  # what a crash at this exact moment would leave behind
        return None

    e.transport.script = script
    e.probe.run()
    for i, st in enumerate(snaps, start=1):
        assert st["n_attempts"] == i and st["spend_upper_bound_wei"] == i * WORST
        fl = st["in_flight"]
        assert fl["seq"] == i and fl["nonce"] == 7 + i - 1 and fl["worst_wei"] == WORST and fl["conditional"] is False
        assert fl["tx_hash"].startswith("0x") and len(fl["tx_hash"]) == 66
    assert _read_stop(e)["in_flight"] is None  # cleared once the outcomes were persisted


def test_two_sigints_mid_send_cover_every_send_that_reached_the_transport(tmp_path: Path):
    e = make(tmp_path, max_txs=50)

    def script(idx, payload, t):
        if idx == 2:
            e.probe._on_signal(signal.SIGINT, None)
            e.probe._on_signal(signal.SIGINT, None)  # second Ctrl-C while the send is in flight
        return None

    e.transport.script = script
    with pytest.raises(SystemExit) as ei:
        e.probe.run()
    assert ei.value.code == 130
    handed = len(e.transport.calls)
    assert handed == 2  # the in-flight send was allowed to finish and was not abandoned
    stop = _read_stop(e)
    assert stop["n_attempts"] == handed and stop["spend_upper_bound_wei"] == handed * WORST
    assert stop["in_flight"] is None and stop["reason"] == "signal_SIGINT" and stop["signals_received"] == ["SIGINT", "SIGINT"]
    summ = json.loads(Path(e.cfg.out_dir, "summary.json").read_text())  # summary exists too
    assert summ["n_attempts"] == handed and summ["spend_upper_bound_wei"] == handed * WORST and summ["n_sent_normal"] == 2
    assert summ["receipts_found"] == 2  # the short finalize still ran its read-only receipt pass before re-raising
    assert [r["kind"] for r in records(e)].count("send") == 2  # the in-flight send's record was persisted


def test_two_sigints_mid_conditional_send(tmp_path: Path):
    e = make(tmp_path, max_txs=10, conditional_tests=2,
             script=lambda i, p, t: (e.probe._on_signal(signal.SIGTERM, None), e.probe._on_signal(signal.SIGTERM, None), None)[-1] if i == 1 else None)
    with pytest.raises(SystemExit):
        e.probe.run()
    stop = _read_stop(e)
    assert len(e.transport.calls) == 1 == stop["n_attempts"] and stop["spend_upper_bound_wei"] == WORST
    assert stop["in_flight"] is None and Path(e.cfg.out_dir, "summary.json").exists()
    assert [r["kind"] for r in records(e)].count("conditional") == 1
    # the deferred exit happens right after the send record: no post-send nonce verification read was issued
    assert e.chain.read_calls.count("eth_getTransactionCount") == 4  # preflight latest+pending, finalize latest+pending


@pytest.mark.parametrize("exc,reason", [(KeyboardInterrupt, "aborted_KeyboardInterrupt"), (SystemExit, "aborted_SystemExit")])
def test_baseexception_inside_transport_keeps_in_flight_and_writes_scene(tmp_path: Path, exc, reason: str):
    def script(idx, payload, t):
        if idx == 2:
            raise exc()
        return None

    e = make(tmp_path, max_txs=50, script=script)
    with pytest.raises(exc):
        e.probe.run()
    stop = _read_stop(e)
    assert stop["reason"] == reason and stop["n_attempts"] == 2 and stop["spend_upper_bound_wei"] == 2 * WORST
    fl = stop["in_flight"]  # outcome unknown => recorded truthfully, not cleared
    assert fl and fl["seq"] == 2 and fl["nonce"] == 8 and fl["worst_wei"] == WORST
    summ = json.loads(Path(e.cfg.out_dir, "summary.json").read_text())
    assert summ["n_attempts"] == 2 and summ["spend_upper_bound_wei"] == 2 * WORST and summ["stop_reason"] == reason


def test_second_signal_outside_a_send_still_writes_stop_and_summary(tmp_path: Path):
    e = make(tmp_path, max_txs=3, chain=FakeChain(no_receipts=True), handshake_probes=0)
    orig = e.read_transport.post
    fired: List[int] = []

    def post(payload, fresh=False):
        if payload["method"] == "eth_getTransactionReceipt" and not fired:
            fired.append(1)
            e.probe._on_signal(signal.SIGTERM, None)
            e.probe._on_signal(signal.SIGTERM, None)  # raises SystemExit in the middle of finalize
        return orig(payload, fresh=fresh)

    e.read_transport.post = post
    with pytest.raises(SystemExit) as ei:
        e.probe.run()
    assert ei.value.code == 130
    stop = _read_stop(e)
    assert stop["n_attempts"] == 3 and stop["spend_upper_bound_wei"] == 3 * WORST and stop["in_flight"] is None
    summ = json.loads(Path(e.cfg.out_dir, "summary.json").read_text())
    assert summ["n_attempts"] == 3 and summ["n_sent_normal"] == 3


def test_signals_during_shutdown_are_only_recorded(tmp_path: Path):
    e = make(tmp_path)
    e.probe._finishing = True
    e.probe._signalled = True
    e.probe._on_signal(signal.SIGINT, None)  # must not raise
    assert e.probe.signals == ["SIGINT"]


def test_deferred_abort_flag_only_when_in_send_and_already_signalled(tmp_path: Path):
    e = make(tmp_path)
    e.probe._in_send = True
    e.probe._on_signal(signal.SIGINT, None)  # first signal: never aborts
    assert not e.probe._abort_after_send
    e.probe._on_signal(signal.SIGINT, None)  # second, in critical section: deferred
    assert e.probe._abort_after_send


def test_stop_json_rewrite_is_atomic_and_leaves_no_tmp_files(tmp_path: Path):
    e = make(tmp_path, max_txs=3)
    e.probe.run()
    assert [p.name for p in Path(e.cfg.out_dir).iterdir() if p.name.endswith(".tmp")] == []
    assert stat.S_IMODE(Path(e.cfg.out_dir, "stop.json").stat().st_mode) == 0o600


# ---- real HTTPS loopback: the connect() counter sees the pool requests really uses ----
@pytest.fixture
def tls_server(tmp_path: Path):
    openssl = shutil.which("openssl")
    if not openssl:
        pytest.skip("openssl CLI not available")
    crt, key = tmp_path / "t.crt", tmp_path / "t.key"  # throw-away TLS test cert, unrelated to any wallet key
    r = subprocess.run([openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(crt),
                        "-days", "1", "-subj", "/CN=localhost"], capture_output=True)
    if r.returncode != 0:
        pytest.skip("openssl could not generate a test certificate")

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"  # keep-alive

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(n)
            body = b'{"jsonrpc":"2.0","id":1,"result":"0x1237"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()  # NOTE: no "Connection: close" header, even when we then drop the socket
            self.wfile.write(body)
            if self.server.drop_after_response:
                self.server.drop_after_response = False
                self.close_connection = True  # server-side idle drop: socket closed without telling the client

        def log_message(self, *a):
            pass

    class S(ThreadingHTTPServer):
        daemon_threads = True
        accepts = 0
        drop_after_response = False

        def get_request(self):
            conn = super().get_request()
            self.accepts += 1
            return conn

    srv = S(("127.0.0.1", 0), H)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(str(crt), str(key))
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    yield srv
    srv.shutdown()
    srv.server_close()


def _insecure_transport(srv) -> "lp.HttpTransport":
    pytest.importorskip("requests")
    import urllib3

    urllib3.disable_warnings()
    t = lp.HttpTransport(f"https://127.0.0.1:{srv.server_address[1]}", 5.0)
    orig = t._new_session

    def insecure():
        s = orig()
        s.verify = False  # TEST ONLY: self-signed loopback cert; production sessions keep verification on
        return s

    t._new_session = insecure  # type: ignore[assignment]
    return t


def test_real_https_loopback_new_then_reused_then_new_after_server_drop(tls_server):
    t = _insecure_transport(tls_server)
    r1, r2 = t.post({"method": "eth_chainId"}), t.post({"method": "eth_chainId"})
    assert r1.error is None and r1.body["result"] == "0x1237" and r1.http_status == 200
    assert (r1.conn, r2.conn) == ("new", "reused")
    assert {r1.conn_source, r2.conn_source} == {"urllib3_connect_counter"}
    assert tls_server.accepts == 1  # the second request really rode the same socket

    tls_server.drop_after_response = True
    r3 = t.post({"method": "eth_chainId"})  # served on the old socket, then the server drops it
    assert r3.conn == "reused" and r3.error is None
    time.sleep(0.3)  # let the FIN arrive
    r4 = t.post({"method": "eth_chainId"})
    r5 = t.post({"method": "eth_chainId"})
    assert (r4.conn, r5.conn) == ("new", "reused") and r4.error is None
    assert r4.conn_source == r5.conn_source == "urllib3_connect_counter"
    assert tls_server.accepts == 2
    # the counter equals what the server really accepted (regression: the old pool lookup always read 0)
    assert t._session.get_adapter(t.url).conn_counter.value == tls_server.accepts == 2


def test_real_https_loopback_fresh_session_and_counts(tls_server):
    t = _insecure_transport(tls_server)
    t.post({})
    f = t.post({}, fresh=True)
    assert f.conn == "new" and f.conn_source == "fresh_session" and f.error is None
    assert tls_server.accepts == 2
    assert t.post({}).conn == "reused"  # long-lived session untouched by the fresh one
    assert tls_server.accepts == 2


def test_real_https_loopback_probe_records_connection_types(tls_server, tmp_path: Path):
    """The Reader/handshake path on a real socket: every fresh handshake is a real new connection."""
    t = _insecure_transport(tls_server)
    rd = lp.Reader(t)
    assert rd.call("eth_chainId") == "0x1237"
    before = tls_server.accepts
    for _ in range(3):
        rd.call("eth_chainId", fresh=True)
    assert tls_server.accepts == before + 3


def test_real_connect_failure_is_new_with_counter_source():
    pytest.importorskip("requests")
    import socket as _s

    sk = _s.socket()
    sk.bind(("127.0.0.1", 0))
    port = sk.getsockname()[1]
    sk.close()  # nothing listens here now
    t = lp.HttpTransport(f"https://127.0.0.1:{port}", 1.0)
    r = t.post({})
    assert r.error and r.conn == "new" and r.conn_source == "urllib3_connect_counter"
    assert t._session is None  # dropped so the next attempt reconnects


def test_adapter_installs_counting_connection_classes():
    pytest.importorskip("requests")
    requests, cls = lp._nodelay_adapter()
    a = cls()
    pools = a.poolmanager.pool_classes_by_scheme
    assert pools["https"].ConnectionCls.__name__ == "_CountingHTTPS" and pools["http"].ConnectionCls.__name__ == "_CountingHTTP"
    assert a.conn_counter.value == 0


def test_real_plain_http_loopback_counter_covers_http_scheme_too():
    pytest.importorskip("requests")

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            body = b'{"result":"0x1"}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        t = lp.HttpTransport(f"http://127.0.0.1:{srv.server_address[1]}", 3.0)
        a, b = t.post({}), t.post({})
        assert (a.conn, b.conn) == ("new", "reused") and a.conn_source == "urllib3_connect_counter"
    finally:
        srv.shutdown()
        srv.server_close()


def test_main_dry_run_read_chain_wires_read_endpoint_and_sequencer_probes(tmp_path: Path, monkeypatch, capsys):
    """main(): reads go to the public RPC endpoint (default), the sequencer only gets eth_chainId probes."""
    clock = lp.SimClock()
    chain = FakeChain()
    read_t = FakeReadTransport(chain)
    send_t = FakeSendTransport(clock, chain)
    built: List[str] = []

    def factory(url, timeout=5.0):
        built.append(url)
        return {lp.READ_RPC_URL: read_t, lp.SEQUENCER_URL: send_t}[url]

    monkeypatch.setattr(lp, "HttpTransport", factory)
    rc = lp.main(["run", "--dry-run-read-chain", "--max-txs", "2", "--handshake-probes", "2", "--out-dir", str(tmp_path / "o"),
                  "--kill-file", str(tmp_path / "K")], env={})
    assert rc == 0 and sorted(built) == sorted([lp.READ_RPC_URL, lp.SEQUENCER_URL])
    assert "eth_gasPrice" in chain.read_calls and "eth_getTransactionCount" in chain.read_calls
    assert send_t.calls == [] and send_t.stray_methods == [] and send_t.chain_id_calls == 1 + 2 + 1
    summ = json.loads((tmp_path / "o" / "summary.json").read_text())
    assert summ["simulated"] and summ["handshake"]["n"] == 2 and summ["handshake"]["error_codes"] == [-32601]
    # RH_PROBE_READ_RPC still overrides the read endpoint
    built.clear()
    other = "https://rpc.other.example/KEYVALUE"
    monkeypatch.setattr(lp, "HttpTransport", lambda url, timeout=5.0: (built.append(url), read_t if url == other else send_t)[1])
    assert lp.main(["run", "--dry-run-read-chain", "--max-txs", "1", "--handshake-probes", "0", "--out-dir", str(tmp_path / "o2"),
                    "--kill-file", str(tmp_path / "K")], env={"RH_PROBE_READ_RPC": other}) == 0
    assert other in built and lp.READ_RPC_URL not in built


# ===========================================================================
# Review round 6 (first real run): L1-block semantics, spend accounting, nonce lag
# ===========================================================================
def test_conditional_uses_timestamp_max_120s_in_the_past(tmp_path: Path):
    seen: List[Any] = []

    def script(idx, payload, t):
        if payload["method"].endswith("Conditional"):
            seen.append((int(t.clock.utc_epoch()), payload["params"][1]))
        return None

    e = make(tmp_path, max_txs=3, conditional_tests=2, script=script)
    e.probe.run()
    assert len(seen) == 2
    for now, opts in seen:
        assert opts == {"timestampMax": now - 120}  # exactly 120 s before "now"; an int, as accepted by the node
    assert e.chain.read_calls.count("eth_blockNumber") == 1  # preflight only: no L2 block number feeds the condition


def test_conditional_dry_run_option_shape(tmp_path: Path):
    e = make(tmp_path, mode="dry-run", max_txs=3, conditional_tests=2)
    e.probe.run()
    conds = [r for r in records(e) if r["kind"] == "conditional"]
    assert len(conds) == 2 and all(set(c["options"]) == {"timestampMax"} for c in conds)


def test_docstring_explains_l1_block_numbers_in_conditions():
    src = Path(lp.__file__).read_text()
    assert "L1 block" in src and "timestampMax" in src


def _accepted_conditional_script(e_holder):
    def script(idx, payload, t):
        if payload["method"].endswith("Conditional"):
            raw = bytes.fromhex(payload["params"][0][2:])
            t.chain.accept(keccak(raw))
            return lp.TransportResult(200, {"result": keccak(raw)}, None, "reused")
        return None
    return script


def test_unexpectedly_accepted_conditional_is_receipt_tracked_and_counted(tmp_path: Path):
    e = make(tmp_path, max_txs=5, conditional_tests=1, script=_accepted_conditional_script(None))
    s = e.probe.run()
    assert s["stop_reason"] == "conditional_unexpectedly_accepted" and s["n_sent_normal"] == 0
    assert s["spend_tracked_txs"] == 1 and s["receipts_found"] == 1  # its receipt WAS fetched
    assert s["spend_actual_wei"] == 21000 * GAS_PRICE == s["spend_balance_diff_wei"]
    assert s["spend_actual_kind"] == "exact" and s["spend_actual_note"] is None
    fin = [r for r in records(e) if r["kind"] == "final"]
    assert len(fin) == 1 and fin[0]["tracked_kind"] == "conditional_accepted" and "block_number" in fin[0]
    assert s["latency_ms"]["rtt_all"]["n"] == 0  # not mixed into the normal-send latency stats


def test_accepted_conditional_without_receipt_is_lower_bound_not_exact_zero(tmp_path: Path):
    """The first real run: receipts_found=0 but the balance had dropped. Must not say 'exact 0'."""
    e = make(tmp_path, max_txs=5, conditional_tests=1, script=_accepted_conditional_script(None),
             chain=FakeChain(no_receipts=True))
    s = e.probe.run()
    assert s["receipts_found"] == 0 and s["spend_actual_wei"] == 0
    assert s["spend_actual_kind"] == "lower_bound" != "exact"
    assert s["spend_balance_diff_wei"] == 21000 * GAS_PRICE  # the independent cross-check shows the real cost
    assert str(21000 * GAS_PRICE) in s["spend_actual_note"] and "lower bound" in s["spend_actual_note"]
    assert s["receipts_missing_count"] == 1 and s["pending_txs_at_end"] is True


def test_ambiguous_send_is_tracked_and_makes_spend_a_lower_bound(tmp_path: Path):
    def script(idx, payload, t):
        if idx == 2:
            return lp.TransportResult(None, None, "ReadTimeout", "reused")  # timed out: may or may not be on chain
        return None

    e = make(tmp_path, max_txs=5, script=script, chain=FakeChain())
    s = e.probe.run()
    assert s["stop_reason"] == "transport_error" and s["n_sent_normal"] == 1
    assert s["spend_tracked_txs"] == 2 and s["receipts_found"] == 1 and s["receipts_missing_count"] == 1
    assert s["spend_actual_kind"] == "lower_bound"
    fin = [r for r in records(e) if r["kind"] == "final"]
    assert [f["tracked_kind"] for f in fin] == ["ok", "ambiguous"]
    assert s["latency_ms"]["rtt_all"]["n"] == 1  # the timed-out send is not a latency sample


def test_rejected_send_is_not_tracked(tmp_path: Path):
    e = make(tmp_path, max_txs=5, script=lambda i, p, t: err("insufficient funds") if i == 2 else None)
    s = e.probe.run()
    assert s["spend_tracked_txs"] == 1 and s["spend_actual_kind"] == "exact"


def test_balance_diff_reported_and_cross_checked(tmp_path: Path):
    e = make(tmp_path, max_txs=3)
    s = e.probe.run()
    assert s["spend_balance_diff_wei"] == 3 * 21000 * GAS_PRICE == s["spend_actual_wei"]
    assert s["spend_balance_diff_eth"] == str(Decimal(3 * 21000 * GAS_PRICE) / lp.WEI_PER_ETH)
    assert s["spend_actual_kind"] == "exact" and s["balance_start_wei"] - s["balance_end_wei"] == s["spend_balance_diff_wei"]


def test_balance_diff_mismatch_is_flagged(tmp_path: Path):
    e = make(tmp_path, max_txs=3)
    e.transport.script = lambda i, p, t: setattr(t.chain, "balance", t.chain.balance - 777) if i == 3 else None  # hidden outflow
    s = e.probe.run()
    assert s["spend_actual_kind"] == "mismatch"
    assert s["spend_balance_diff_wei"] == s["spend_actual_wei"] + 777 and "mismatch" in s["spend_actual_note"]


def test_dry_run_has_no_spend_kind_or_balance_diff(tmp_path: Path):
    s = make(tmp_path, mode="dry-run", max_txs=2).probe.run()
    assert s["spend_actual_kind"] is None and s["spend_balance_diff_wei"] is None and s["spend_tracked_txs"] == 0


# ---- nonce verification: lag vs external tx ----
def test_nonce_pending_ahead_stops_immediately_without_retry(tmp_path: Path):
    e = make(tmp_path, max_txs=10, nonce_check_every=1)
    e.transport.script = lambda i, p, t: setattr(t.chain, "pending_extra", 1) if i == 1 else None
    t0 = e.clock.monotonic()
    s = e.probe.run()
    assert s["stop_reason"] == "nonce_mismatch" and "external" in s["stop_detail"] and len(e.transport.calls) == 1
    pend_reads = e.chain.read_calls.count("eth_getTransactionCount")
    assert pend_reads == 2 + 1 + 2  # preflight latest+pending, ONE verify read, finalize latest+pending


def test_nonce_pending_behind_is_retried_and_recovers(tmp_path: Path):
    e = make(tmp_path, max_txs=3, nonce_check_every=1)
    e.transport.script = lambda i, p, t: setattr(t.chain, "pending_lag", 3) if i == 1 else None
    s = e.probe.run()
    assert s["stop_reason"] == "max_txs" and s["n_sent_normal"] == 3  # lag of 3 reads self-healed within the window


def test_nonce_pending_persistently_behind_stops_after_about_three_seconds(tmp_path: Path):
    e = make(tmp_path, max_txs=10, nonce_check_every=1)
    e.transport.script = lambda i, p, t: setattr(t.chain, "pending_lag", 10**9) if i == 1 else None
    s = e.probe.run()
    assert s["stop_reason"] == "nonce_mismatch" and "not visible" in s["stop_detail"] and len(e.transport.calls) == 1
    # it kept re-reading: ~3 s / 0.25 s poll
    assert 12 <= e.chain.read_calls.count("eth_getTransactionCount") - 4 <= 15


def test_nonce_lag_constants():
    assert lp.NONCE_LAG_RETRY_SECONDS == 3.0 and lp.NONCE_LAG_POLL_SECONDS <= 0.5


def test_live_allowed_read_hosts_constant_exact():
    assert lp.LIVE_ALLOWED_READ_HOSTS == frozenset({"rpc.mainnet.chain.robinhood.com"})
    assert lp.LIVE_ALLOWED_SEQUENCER_HOSTS == frozenset({"sequencer.mainnet.chain.robinhood.com"})
    assert lp.LIVE_ALLOWED_READ_HOSTS.isdisjoint(lp.LIVE_ALLOWED_SEQUENCER_HOSTS)


# ---------------------------------------------------------------------------
# knownAccounts (ka) condition tests
# ---------------------------------------------------------------------------
def test_hex32_formatting_unit():
    assert lp.format_hex32(0) == "0x" + "0" * 64
    assert lp.format_hex32(1) == "0x" + "0" * 63 + "1"
    assert lp.format_hex32((1 << 256) - 1) == "0x" + "f" * 64
    with pytest.raises(ValueError):
        lp.format_hex32(-1)
    with pytest.raises(ValueError):
        lp.format_hex32(1 << 256)

    assert lp.to_hex32(0) == "0x" + "0" * 64
    assert lp.to_hex32("0x0") == "0x" + "0" * 64
    assert lp.to_hex32("0x1") == "0x" + "0" * 63 + "1"
    assert lp.to_hex32("1") == "0x" + "0" * 63 + "1"

    # XOR 1: 0 becomes 1, 1 becomes 0, length remains 66
    v0 = int(lp.to_hex32(0), 16) ^ 1
    assert lp.to_hex32(v0) == "0x" + "0" * 63 + "1"
    v1 = int(lp.to_hex32(1), 16) ^ 1
    assert lp.to_hex32(v1) == "0x" + "0" * 64


def test_ka_cli_config_parsing():
    p = lp._build_parser()
    args = p.parse_args([
        "--ka-tests", "ka_wrong,ka_right,ka_fresh",
        "--ka-stable-address", "0xD5285F7F548794EB09e1834A94B7a344Fd72bFE9",
        "--ka-stable-slot", "0",
        "--ka-fresh-tries", "4",
        "--ka-ttl-s", "20",
        "--skip-latency-window",
    ])
    cfg, errs = lp.config_from_args(args, {})
    assert cfg is not None and not errs
    assert cfg.ka_tests == ("ka_wrong", "ka_right", "ka_fresh")
    assert cfg.ka_stable_address == "0xD5285F7F548794EB09e1834A94B7a344Fd72bFE9"
    assert cfg.ka_stable_slot == 0
    assert cfg.ka_fresh_tries == 4
    assert cfg.ka_ttl_s == 20
    assert cfg.skip_latency_window is True

    # Bad ka-tests
    args_bad = p.parse_args(["--ka-tests", "ka_wrong,invalid_test"])
    cfg_bad, errs_bad = lp.config_from_args(args_bad, {})
    assert cfg_bad is None and any("unknown test" in e for e in errs_bad)

    # Bad ka-stable-address
    args_bad_addr = p.parse_args(["--ka-stable-address", "0x123"])
    cfg_bad, errs_bad = lp.config_from_args(args_bad_addr, {})
    assert cfg_bad is None and any("--ka-stable-address" in e for e in errs_bad)

    # Bad ka-fresh-tries
    for bad_tries in ("0", "6"):
        args_bad_t = p.parse_args(["--ka-fresh-tries", bad_tries])
        cfg_bad, errs_bad = lp.config_from_args(args_bad_t, {})
        assert cfg_bad is None and any("--ka-fresh-tries" in e for e in errs_bad)

    # Bad ka-ttl-s
    for bad_ttl in ("0", "31"):
        args_bad_ttl = p.parse_args(["--ka-ttl-s", bad_ttl])
        cfg_bad, errs_bad = lp.config_from_args(args_bad_ttl, {})
        assert cfg_bad is None and any("--ka-ttl-s" in e for e in errs_bad)


def test_ka_wrong_unexpectedly_accepted_stops_probe(tmp_path: Path):
    def script(i, p, t):
        if p["method"] == "eth_sendRawTransactionConditional":
            return lp.TransportResult(200, {"jsonrpc": "2.0", "id": 1, "result": "0x" + "aa" * 32}, None, "reused")
        return None

    e = make(tmp_path, max_txs=5, ka_tests=("ka_wrong", "ka_right"), skip_latency_window=True, script=script)
    s = e.probe.run()
    assert s["stop_reason"] == "ka_wrong_unexpectedly_accepted"
    ka_tests_run = [r["test"] for r in records(e) if r.get("kind") == "ka_test"]
    assert ka_tests_run == ["ka_wrong"]
    assert s["ka_results"][0]["outcome"] == "accepted_unexpectedly"


def test_ka_right_rejected_stops_subsequent_ka(tmp_path: Path):
    def script(i, p, t):
        if p["method"] == "eth_sendRawTransactionConditional":
            opts = p["params"][1]
            return err_code(-32003, "Storage slot value condition not met")
        return None

    e = make(tmp_path, max_txs=5, ka_tests=("ka_wrong", "ka_right", "ka_fresh"), skip_latency_window=True, script=script)
    s = e.probe.run()
    assert s["stop_reason"] == "ka_tests_done"
    ka_recs = [r for r in records(e) if r.get("kind") == "ka_test"]
    assert len(ka_recs) == 2
    assert ka_recs[0]["test"] == "ka_wrong" and ka_recs[0]["outcome"] == "rejected"
    assert ka_recs[1]["test"] == "ka_right" and ka_recs[1]["outcome"] == "rejected"
    assert "ka_fresh" not in [r["test"] for r in ka_recs]


def test_ka_fresh_race_then_old_state_stops(tmp_path: Path):
    call_count = 0

    def script(i, p, t):
        nonlocal call_count
        if p["method"] == "eth_sendRawTransactionConditional":
            call_count += 1
            if call_count == 1:
                return err_code(-32003, "Storage slot value condition not met")
            return err_code(-32003, "conditions check failed for old state: Storage slot value condition not met")
        return None

    chain = FakeChain(block=5000)
    chain.logs = [{"address": "0x88e6a0c2ddd26feeb64f039a2c41296fcb3f5640", "blockNumber": hex(4999)}]
    e = make(tmp_path, max_txs=5, chain=chain, ka_tests=("ka_fresh",), ka_fresh_tries=4, skip_latency_window=True, script=script)
    s = e.probe.run()
    assert s["stop_reason"] == "ka_tests_done"
    ka_recs = [r for r in records(e) if r.get("kind") == "ka_test"]
    assert len(ka_recs) == 2
    assert ka_recs[0]["outcome"] == "race_condition" and ka_recs[0]["classification"] == "slot_value"
    assert ka_recs[1]["outcome"] == "stopped_old_state" and ka_recs[1]["classification"] == "old_state:slot_value"
    assert ka_recs[1]["swap_block"] == 4999


def test_ka_fresh_accepted_stops(tmp_path: Path):
    def script(i, p, t):
        if p["method"] == "eth_sendRawTransactionConditional":
            raw = bytes.fromhex(p["params"][0][2:])
            h = keccak(raw)
            t.chain.accept(h)
            return lp.TransportResult(200, {"jsonrpc": "2.0", "id": 1, "result": h}, None, "reused")
        return None

    chain = FakeChain(block=5000)
    chain.logs = [{"address": "0x88e6a0c2ddd26feeb64f039a2c41296fcb3f5640", "blockNumber": hex(4999)}]
    e = make(tmp_path, max_txs=5, chain=chain, ka_tests=("ka_fresh",), ka_fresh_tries=3, skip_latency_window=True, script=script)
    s = e.probe.run()
    assert s["stop_reason"] == "ka_tests_done"
    ka_recs = [r for r in records(e) if r.get("kind") == "ka_test"]
    assert len(ka_recs) == 1
    assert ka_recs[0]["outcome"] == "accepted"
    assert ka_recs[0]["classification"] == "accepted"
    assert ka_recs[0]["receipt"]["status"] == 1
    assert ka_recs[0]["receipt"]["gas_used"] == 21000


def test_ka_fresh_hits_tries_limit(tmp_path: Path):
    def script(i, p, t):
        if p["method"] == "eth_sendRawTransactionConditional":
            return err_code(-32003, "Storage slot value condition not met")
        return None

    chain = FakeChain(block=5000)
    chain.logs = [{"address": "0x88e6a0c2ddd26feeb64f039a2c41296fcb3f5640", "blockNumber": hex(4999)}]
    e = make(tmp_path, max_txs=5, chain=chain, ka_tests=("ka_fresh",), ka_fresh_tries=3, skip_latency_window=True, script=script)
    s = e.probe.run()
    assert s["stop_reason"] == "ka_tests_done"
    ka_recs = [r for r in records(e) if r.get("kind") == "ka_test"]
    assert len(ka_recs) == 3
    assert all(r["outcome"] == "race_condition" for r in ka_recs)


def test_ka_dry_run_no_network_and_prints_options(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    e = make(tmp_path, mode="dry-run", ka_tests=("ka_wrong", "ka_right", "ka_fresh"),
             skip_latency_window=True, assume_nonce=7)
    s = e.probe.run()
    out = capsys.readouterr().out
    assert "[ka_test:ka_wrong] options=" in out
    assert "[ka_test:ka_right] options=" in out
    assert "[ka_test:ka_fresh try=1] options=" in out

    assert "ka_results" in s
    assert len(s["ka_results"]) >= 3
    wrong_res = next(r for r in s["ka_results"] if r["test"] == "ka_wrong")
    assert wrong_res["outcome"] == "rejected"
    assert wrong_res["classification"] == "slot_value"
    right_res = next(r for r in s["ka_results"] if r["test"] == "ka_right")
    assert right_res["outcome"] == "accepted"


def test_ka_respects_kill_file(tmp_path: Path):
    e = make(tmp_path, ka_tests=("ka_wrong", "ka_right"), skip_latency_window=True)
    Path(e.cfg.kill_file).write_text("STOP")
    s = e.probe.run()
    assert s["stop_reason"] == "kill_file"
    assert len(e.transport.calls) == 0


def test_ka_respects_max_spend(tmp_path: Path):
    # max_spend_wei is only enough for 1 tx; 2nd ka attempt stops by max_spend
    script = lambda i, p, t: err_code(-32003, "Storage slot value condition not met")
    e = make(tmp_path, max_txs=5, max_spend_wei=WORST, ka_tests=("ka_wrong", "ka_right"),
             skip_latency_window=True, script=script)
    s = e.probe.run()
    assert s["stop_reason"] == "max_spend"
    assert len(s["ka_results"]) == 1
    assert s["ka_results"][0]["test"] == "ka_wrong"


def test_ka_right_full_receipt_and_balance_accounting(tmp_path: Path):
    def script(i, p, t):
        if p["method"] == "eth_sendRawTransactionConditional":
            raw = bytes.fromhex(p["params"][0][2:])
            h = keccak(raw)
            t.chain.accept(h)
            return lp.TransportResult(200, {"jsonrpc": "2.0", "id": 1, "result": h}, None, "reused")
        return None

    e = make(tmp_path, max_txs=5, ka_tests=("ka_right",), skip_latency_window=True, script=script)
    s = e.probe.run()
    assert s["stop_reason"] == "ka_tests_done"
    assert s["spend_actual_kind"] == "exact"
    assert s["spend_actual_wei"] == 21000 * GAS_PRICE
    assert s["spend_balance_diff_wei"] == 21000 * GAS_PRICE
    assert len(s["ka_results"]) == 1
    assert s["ka_results"][0]["outcome"] == "accepted"
    assert s["ka_results"][0]["receipt_status"] == 1
    assert s["ka_results"][0]["gas_used"] == 21000
