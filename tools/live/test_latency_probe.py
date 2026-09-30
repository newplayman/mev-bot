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
        self.read_calls: List[str] = []

    def accept(self, h: str) -> None:
        self.nonce += 1
        self.sent.append(h)

    def receipt(self, h: str) -> Optional[Dict[str, Any]]:
        if self.no_receipts or h not in self.sent:
            return None
        i = self.sent.index(h)
        return {
            "blockNumber": hex(1000 + i // 3), "transactionIndex": hex(i % 3), "gasUsed": hex(21000),
            "effectiveGasPrice": hex(GAS_PRICE), "status": "0x1", "gasUsedForL1": "0x1f4", "l1BlockNumber": "0x99",
        }


class FakeReadTransport:
    def __init__(self, chain: FakeChain) -> None:
        self.chain = chain

    def post(self, payload: Dict[str, Any], fresh: bool = False) -> lp.TransportResult:
        c, m, p = self.chain, payload["method"], payload["params"]
        c.read_calls.append(m)
        if m == "eth_chainId":
            r: Any = hex(c.chain_id)
        elif m == "eth_gasPrice":
            r = hex(c.gas_price)
        elif m == "eth_maxPriorityFeePerGas":
            r = hex(c.prio)
        elif m == "eth_getTransactionCount":
            r = hex(c.nonce + (c.pending_extra if p[1] == "pending" else 0))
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

    def post(self, payload: Dict[str, Any], fresh: bool = False) -> lp.TransportResult:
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
            body: Dict[str, Any] = {"jsonrpc": "2.0", "id": 1, "error": {"code": -32003, "message": "condition not met"}}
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

    def sign(self, tx: Dict[str, Any]):
        self.signed.append(dict(tx))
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
    )
    base.update(cfg_kw)
    e.cfg = lp.ProbeConfig(**base)
    e.watcher = lp.FeedWatcher(e.clock)
    e.feed = lp.NullFeed(e.watcher)
    e.transport = FakeSendTransport(e.clock, e.chain, e.watcher, feed_delay=feed_delay, rtts=rtts, script=script, rtt=rtt)
    e.signer = signer or FakeSigner()
    e.reader = lp.Reader(FakeReadTransport(e.chain))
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
    def sign(self, tx):  # pragma: no cover - must never run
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
    monkeypatch.setattr(lp, "EthAccountSigner", boom)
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
    monkeypatch.setattr(lp, "EthAccountSigner", boom)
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
    signer = lp.EthAccountSigner(lp.Redacted(key))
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
        def sign(self, tx):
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
        assert p["params"][1]["blockNumberMax"] < e.chain.block  # can never be satisfied
    assert [t["nonce"] for t in e.signer.signed] == [7, 7, 7, 8, 9]  # rejected conditionals never consume a nonce
    assert s["n_conditional"] == 2 and s["n_sent_normal"] == 3 and s["stop_reason"] == "max_txs"
    assert [c["outcome"] for c in s["conditional_outcomes"]] == ["rejected", "rejected"]
    assert s["conditional_outcomes"][0]["rpc_error"]["message"] == "condition not met"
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
    assert s["balance_start_wei"] == 5 * 10**15 and s["balance_end_wei"] == 5 * 10**15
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
    assert s["latency_ms"]["rtt_new_conn"]["n"] == 3 and s["latency_ms"]["rtt_reused_conn"]["n"] == 3
    assert s["latency_ms"]["rtt_new_conn"]["p50"] == pytest.approx(44.0)  # [4 (first ever), 44, 44]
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
