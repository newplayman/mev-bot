"""
tools/live/test_send_path_probe.py -- Offline tests for send_path_probe.py (fix1: F1-F16).

Everything is offline (mock RPC / transports / feed / clock / engine check; real signer on throw-away keys).
Covers:
- F1  eth_call from=wallet + dual condition (guarded "0x" AND unguarded must revert; transport failure is not a revert)
- F2  BlockRazor Bearer header only, 0xdeadbeef auth check (once, hash ignored), preflight only selected paths
- F3  --key-file / --executor-address required, no dummy key
- F4  real feed trigger (SeqFeedSource), pre-armed tx, stale rebuild, drain of stale feed events, trigger->send
- F5  rate-limit wait happens while arming (before the trigger), send_tx never sleeps
- F6  fail-closed engine detection, no substring exemptions, argv parsing
- F7  credentials never in URL / ledger / exception / stdout / stderr (token with '#?@')
- F8  missing / empty / 0644 secret file refuses at start-up (selected channels only)
- F9  nonce / balance read failure aborts, pending==latest, balance floor, limits file enforced
- F10 engine + kill file checked immediately before the send
- F11 loop-level safety rules (kill, engine, nonce, broadcast failure, non-skip, boundaries, constants, transport options)
- F12 report fields, F13 whitelist, F14 read RPC budget / 429 backoff
"""
from __future__ import annotations

import asyncio
import dataclasses
import inspect
import json
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from unittest.mock import MagicMock, patch

import pytest
import requests
from eth_account import Account
from eth_utils import keccak

from tools.live._live_test_support import (
    EXECUTOR,
    POOL_V3,
    USDG,
    WETH,
    make_signer,
    write_key_file,
)
from tools.live.executor_signer import ExecutorSigner, Redacted
from tools.live.receipt_ledger import ARB_EXECUTED_TOPIC0, ARB_SKIPPED_TOPIC0
from tools.live.arbplan_decode import (
    decode_execute_arb_calldata,
    decode_execute_arb_guarded_calldata,
)
import tools.live.send_path_probe as spp
from tools.live.send_path_probe import (
    ABSOLUTE_MAX_PER_PATH,
    ABSOLUTE_MAX_TOTAL_SPEND_WEI,
    CLI_ARMED_FLAG,
    PROBE_AMOUNT_IN,
    PROBE_GAS_LIMIT,
    ChannelSender,
    EiraSender,
    EngineGuardStale,
    EngineRunningError,
    EngineWatcher,
    NonSkipReceipt,
    PollFeedSource,
    ProbeHalted,
    ProbeLedgerEntry,
    ProbeRefused,
    ProbeTransport,
    ReadRpcRateLimiter,
    ReceiptTimeout,
    RpcResponse,
    SendPathProbe,
    SeqFeedSource,
    SpendCapExceeded,
    argv_is_engine,
    check_no_engine_running,
    check_probe_kill_file,
    construct_probe_plan,
    enforce_limits_on_probe,
    find_engine_pids,
    generate_report,
    load_probe_secret_file,
    main,
    register_secret,
    scrub_text,
    select_v3_pool,
    simulate_probe_tx,
    validate_feed_url,
    validate_probe_url,
    verify_and_parse_receipt,
)

SEQ_URL = "https://sequencer.mainnet.chain.robinhood.com"
EIRA_URL = "https://send-use2-az2.eiranodes.dev"
BR_URL = "https://us.robinhood.blockrazor.io"
READ_URL = "https://rpc.mainnet.chain.robinhood.com"
B0 = 70_000_000


# ---------------------------------------------------------------------------
# Fixtures / fakes
# ---------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def no_real_network(monkeypatch):
    """Safety tripwire: fail immediately if any real network I/O is attempted."""
    def fail_connect(*args, **kwargs):
        raise AssertionError("Real network access attempted during offline test!")

    monkeypatch.setattr(socket.socket, "connect", fail_connect)
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", fail_connect)


@pytest.fixture(autouse=True)
def reset_secrets():
    spp._REGISTERED_SECRETS.clear()
    yield
    spp._REGISTERED_SECRETS.clear()


@pytest.fixture
def sleeps(monkeypatch):
    """Replace time.sleep by a recorder (no real waiting); returns the list of requested sleeps."""
    rec: List[float] = []
    monkeypatch.setattr(time, "sleep", lambda s: rec.append(float(s)))
    return rec


def _raw_hash(raw_hex: str) -> str:
    return "0x" + keccak(bytes.fromhex(raw_hex[2:])).hex()


class FakeTransport(ProbeTransport):
    """In-memory mock transport (no sockets). eth_call enforces from == owner (onlyOwner) like the real executor."""

    def __init__(self, endpoint_url: str = SEQ_URL, owner: Optional[str] = None, current_block: Optional[int] = None, **kwargs: Any) -> None:
        self.endpoint_url = endpoint_url
        self.headers = kwargs.get("headers", {}) or {}
        self.calls: List[Tuple[str, list]] = []
        self.handlers: Dict[str, Any] = {}
        self.rate_limiter = kwargs.get("rate_limiter", None)
        self.owner = owner
        self._current_block = current_block if current_block is not None else B0

    @property
    def current_block(self) -> int:
        if "eth_blockNumber" in self.handlers:
            h = self.handlers["eth_blockNumber"]
            try:
                res = h([])
                if isinstance(res, RpcResponse):
                    res = res.result
                if isinstance(res, str):
                    return int(res, 16)
                if isinstance(res, int):
                    return res
            except Exception:
                pass
        return self._current_block

    @current_block.setter
    def current_block(self, val: int) -> None:
        self._current_block = val

    def set_handler(self, method: str, handler: Any) -> None:
        self.handlers[method] = handler

    def count(self, method: str) -> int:
        return sum(1 for m, _ in self.calls if m == method)

    @staticmethod
    def _ok(result: Any, rtt: float = 1.5) -> RpcResponse:
        return RpcResponse(http_status=200, body={"result": result}, error=None, result=result, rtt_ms=rtt)

    @staticmethod
    def _revert(msg: str) -> RpcResponse:
        return RpcResponse(http_status=200, body={"error": {"code": -32000, "message": msg}}, error=msg)

    def post_json_rpc(self, method: str, params: list, req_id: int = 1) -> RpcResponse:
        self.calls.append((method, params))
        if method in self.handlers:
            resp = self.handlers[method](params)
            if isinstance(resp, RpcResponse):
                return resp
            return self._ok(resp, 2.5)

        if method == "eth_chainId":
            return self._ok("0x1237", 2.0)
        if method == "eth_blockNumber":
            return self._ok(hex(self.current_block))
        if method == "eth_gasPrice":
            return self._ok(hex(20_000_000))
        if method == "eth_getBalance":
            return self._ok(hex(10**18))
        if method == "eth_getTransactionCount":
            return self._ok("0x5")
        if method == "eth_call":
            call_obj = params[0] if params and isinstance(params[0], dict) else {}
            data = call_obj.get("data", "")
            if data == "0x3850c7bd":  # slot0
                return self._ok("0x" + hex(100_000_000_000_000)[2:].zfill(64))
            frm = call_obj.get("from")
            if not frm or (self.owner is not None and frm.lower() != self.owner.lower()):
                return self._revert("execution reverted: ONLY_OWNER")
            max_block = None
            if data.startswith("0x5e24f239"):
                try:
                    max_block = decode_execute_arb_calldata(data)["maxBlockNumber"]
                except Exception:
                    pass
            elif data.startswith("0x38c73b70"):
                try:
                    max_block = decode_execute_arb_guarded_calldata(data)["maxBlockNumber"]
                except Exception:
                    pass
            if max_block is not None and max_block < self.current_block:
                return self._revert("execution reverted: BLOCK_TOO_HIGH")
            if data.startswith("0x5e24f239"):  # unguarded executeArb: INSUFFICIENT_PROFIT
                return self._revert("execution reverted: INSUFFICIENT_PROFIT")
            if data.startswith("0x38c73b70"):  # guarded executeArbGuarded: skip path, returns 0x
                return self._ok("0x")
            return self._ok("0x")
        if method == "eth_sendRawTransaction":
            raw = params[0]
            if raw == "0xdeadbeef":  # BlockRazor auth check
                auth = self.headers.get("Authorization", "")
                if auth.startswith("Bearer ") and len(auth) > 7:
                    return self._ok("0x" + "c0" * 32, 6.5)
                return RpcResponse(http_status=401, body=None, error="Unauthorized", result=None, rtt_ms=6.5)
            return self._ok(_raw_hash(raw), 3.0)
        return RpcResponse(http_status=400, body=None, error=f"Unhandled method {method}", result=None, rtt_ms=1.0)


def make_mock_receipt(
    status: int = 1,
    is_skip: bool = True,
    block_num: int = B0 + 1,
    tx_index: int = 3,
    gas_used: int = 46_000,
    effective_gas_price: int = 25_000_000,
    executor: str = EXECUTOR,
) -> Dict[str, Any]:
    logs = []
    if is_skip:
        data = (0).to_bytes(32, "big").hex() + (999).to_bytes(32, "big").hex()
        logs.append({"address": executor.lower(), "topics": [ARB_SKIPPED_TOPIC0], "data": "0x" + data})
    else:
        data = (
            (1).to_bytes(32, "big").hex() + (1000).to_bytes(32, "big").hex()
            + (1).to_bytes(32, "big").hex() + (500).to_bytes(32, "big").hex()
        )
        logs.append({
            "address": executor.lower(),
            "topics": [ARB_EXECUTED_TOPIC0, "0x" + WETH[2:].zfill(64), "0x" + USDG[2:].zfill(64)],
            "data": "0x" + data,
        })
    return {
        "status": hex(status),
        "blockNumber": hex(block_num),
        "transactionIndex": hex(tx_index),
        "gasUsed": hex(gas_used),
        "effectiveGasPrice": hex(effective_gas_price),
        "logs": logs,
    }


def create_test_limits_file(
    tmp_path: Path,
    approved: bool = True,
    weth_cap: int = 10**16,
    gas_per_trade: int = 2_000_000_000_000_000,
    gas_per_day: int = 10_000_000_000_000_000,
    min_eoa: int = 500_000_000_000_000,
    stages: bool = True,
) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    p = tmp_path / "test_limits.toml"
    content = f"""
[meta]
approved_by_user = {'true' if approved else 'false'}
status = "TEST"

[governor]
max_borrow_wei_per_trade = {{ WETH = {weth_cap}, USDG = 50000000, USDC = 50000000 }}
max_gas_wei_per_trade = {gas_per_trade}
max_gas_wei_per_day = {gas_per_day}
max_loss_usd_per_day = 20.0
max_consecutive_failures = 3
total_stop_loss_usd = 50.0
stop_loss_baseline_usd = 100.0
day_boundary_tz = "UTC"
min_eoa_balance_wei = {min_eoa}
reservation_ttl_seconds = 120.0
inflight_worst_loss_usd_default = 0.0

[plan]
gas_limit_est = 700000
gas_buffer = 1.5
target_net_usd = 0.03
slack_blocks = 25
slack_seconds = 3
allow_hooked_v4 = false
allow_algebra = false
"""
    if stages:
        content += "\n[stages.window]\nmax_orders_total = 100\n"
    p.write_text(content.strip(), encoding="utf-8")
    return p


def load_test_limits(tmp_path: Path, **kw: Any):
    from tools.live.limits import load_live_limits
    path = create_test_limits_file(tmp_path / "lim", **kw)
    return load_live_limits(path, state_dir=tmp_path / "gov", eth_usd=2700.0, stage="window" if kw.get("stages", True) else None)


class ListFeed:
    """Feed source with queued events; optional drain() semantics."""

    def __init__(self, events: List[Tuple[int, int, float]]) -> None:
        self.events = list(events)

    def __iter__(self):
        return self

    def __next__(self):
        if not self.events:
            raise StopIteration
        return self.events.pop(0)


def ev(block: int, n: int = 0) -> Tuple[int, int, float]:
    return (block, 1_000_000_000 + n * 100_000_000, 1_800_000_000.0 + n * 0.1)


def make_probe(
    tmp_path: Path,
    *,
    paths: Tuple[str, ...] = ("A",),
    reader: Optional[FakeTransport] = None,
    sender_transports: Optional[Dict[str, FakeTransport]] = None,
    engine_check: Optional[Callable[[], None]] = None,
    signer: Optional[ExecutorSigner] = None,
    **kw: Any,
) -> Tuple[SendPathProbe, FakeTransport, Dict[str, FakeTransport]]:
    signer = signer or make_signer(executor_version="v2")
    reader = reader or FakeTransport(READ_URL, owner=signer.address)
    if reader.owner is None:
        reader.owner = signer.address
    sender_transports = sender_transports or {}
    senders: Dict[str, ChannelSender] = {}
    urls = {"A": SEQ_URL, "B": EIRA_URL, "C": BR_URL}
    for p in paths:
        tr = sender_transports.setdefault(p, FakeTransport(urls[p]))
        cls = EiraSender if p == "B" else ChannelSender
        senders[p] = cls(p, urls[p], tr)
    # deterministic tests: the engine watcher thread only does its initial check (poll 1 h) and the cache never
    # goes stale (max age 60 s) unless a test says otherwise
    kw.setdefault("engine_poll_s", 3600.0)
    kw.setdefault("engine_max_age_s", 60.0)
    probe = SendPathProbe(
        signer=signer,
        reader=reader,
        senders=senders,
        pool_address=POOL_V3,
        out_dir=tmp_path / "probe_out",
        paths=list(paths),
        engine_check=engine_check if engine_check is not None else (lambda: None),
        **kw,
    )
    return probe, reader, sender_transports


def ledger_lines(tmp_path: Path) -> List[Dict[str, Any]]:
    f = tmp_path / "probe_out" / "probe_ledger.jsonl"
    return [json.loads(x) for x in f.read_text().splitlines() if x]


def skip_receipts(reader: FakeTransport, blocks: Optional[List[int]] = None, **kw: Any) -> None:
    it = iter(blocks) if blocks is not None else None

    def h(params):
        b = next(it) if it is not None else B0 + 1
        return make_mock_receipt(status=1, is_skip=True, block_num=b, **kw)

    reader.set_handler("eth_getTransactionReceipt", h)


# ---------------------------------------------------------------------------
# F13 whitelist / validation
# ---------------------------------------------------------------------------
def test_endpoint_whitelist_refusal():
    for u in (
        SEQ_URL, "https://send.eiranodes.dev", "https://send-use2-az1.eiranodes.dev", EIRA_URL,
        "https://send-use2-az3.eiranodes.dev", BR_URL, "https://robinhood.blockrazor.io", READ_URL,
    ):
        assert validate_probe_url(u) == u
    assert len(spp.ALLOWED_PROBE_HOSTS) == 8

    for bad in (
        BR_URL + "/test_token",
        BR_URL + ":8443",
        "http://sequencer.mainnet.chain.robinhood.com",
        "https://evil.com",
        "https://user:pass@sequencer.mainnet.chain.robinhood.com",
        "https://sequencer.mainnet.chain.robinhood.com.evil.com",
        "https://sequencer.mainnet.chain.robinhood.com?x=1",
    ):
        with pytest.raises(ProbeRefused):
            validate_probe_url(bad)

    # credential-looking URL must not be echoed (F7)
    for bad in ("https://us.robinhood.blockrazor.io/SECRET#TOKEN?", "https://us.robinhood.blockrazor.io/SECRET tok@en"):
        with pytest.raises(ProbeRefused) as exc:
            validate_probe_url(bad)
        assert "SECRET" not in str(exc.value)


def test_feed_url_whitelist():
    assert validate_feed_url("wss://feed.mainnet.chain.robinhood.com") == "wss://feed.mainnet.chain.robinhood.com"
    for bad in ("ws://feed.mainnet.chain.robinhood.com", "wss://evil.example", "wss://feed.mainnet.chain.robinhood.com/x",
                "wss://u:p@feed.mainnet.chain.robinhood.com"):
        with pytest.raises(ProbeRefused):
            validate_feed_url(bad)
    with pytest.raises(ProbeRefused):
        SeqFeedSource("wss://evil.example")


def test_absolute_caps_refuse(tmp_path: Path):
    with pytest.raises(ProbeRefused, match="exceeds absolute maximum"):
        make_probe(tmp_path, per_path=ABSOLUTE_MAX_PER_PATH + 1)
    with pytest.raises(ProbeRefused, match="exceeds absolute maximum"):
        make_probe(tmp_path, max_total_spend_wei=ABSOLUTE_MAX_TOTAL_SPEND_WEI + 1)
    # the ceilings themselves are allowed
    make_probe(tmp_path, per_path=ABSOLUTE_MAX_PER_PATH, max_total_spend_wei=ABSOLUTE_MAX_TOTAL_SPEND_WEI)


# ---------------------------------------------------------------------------
# F7/F8 secrets
# ---------------------------------------------------------------------------
def test_secret_file_perms_and_no_leak(tmp_path: Path):
    secret_content = b"my_super_secret_token_#?@"
    key_file = tmp_path / "test.key"
    key_file.write_bytes(secret_content)

    for bad_mode in (0o640, 0o660, 0o644, 0o700, 0o666, 0o604):
        key_file.chmod(bad_mode)
        with pytest.raises(ProbeRefused, match="0600"):
            load_probe_secret_file(str(key_file))

    key_file.chmod(0o600)
    redacted = load_probe_secret_file(str(key_file))
    assert repr(redacted) == "Redacted(****)" and str(redacted) == "Redacted(****)"
    assert secret_content.decode() not in repr(redacted)

    symlink_file = tmp_path / "symlink.key"
    symlink_file.symlink_to(key_file)
    with pytest.raises(ProbeRefused, match="symlink"):
        load_probe_secret_file(str(symlink_file))

    with pytest.raises(ProbeRefused, match="does not exist"):
        load_probe_secret_file(str(tmp_path / "nonexistent.key"))

    empty_file = tmp_path / "empty.key"
    empty_file.write_bytes(b"")
    empty_file.chmod(0o600)
    with pytest.raises(ProbeRefused, match="empty"):
        load_probe_secret_file(str(empty_file))


def test_scrub_text_and_exception_messages():
    register_secret(Redacted(b"tok#?@SECRET123"))
    assert "SECRET123" not in scrub_text("failure talking to https://x/tok#?@SECRET123 now")
    assert "SECRET123" not in str(ProbeRefused("bad tok#?@SECRET123"))
    assert "SECRET123" not in str(ProbeHalted("halt tok#?@SECRET123"))
    assert "abc123tokenvalue" not in scrub_text("Authorization: Bearer abc123tokenvalue")
    assert "hunter22" not in scrub_text("https://user:hunter22@sequencer.mainnet.chain.robinhood.com")
    # hex key variants (with and without 0x, upper-case)
    key_hex = "ab" * 32
    register_secret(key_hex)
    assert key_hex not in scrub_text(f"key=0x{key_hex}") and key_hex.upper() not in scrub_text(key_hex.upper())


def test_transport_exception_text_not_kept():
    sess = MagicMock()
    sess.post.side_effect = RuntimeError("proxy error with header X-Api-Key: SECRETKEY99")
    t = ProbeTransport(EIRA_URL, session=sess)
    res = t.post_json_rpc("eth_chainId", [])
    assert res.http_status == 0 and res.error == "RuntimeError"
    assert "SECRETKEY99" not in repr(res)


def test_rpc_error_text_is_scrubbed():
    register_secret("RPCLEAK#?@tok77")
    sess = MagicMock()
    resp = MagicMock(status_code=200)
    resp.json.return_value = {"error": {"code": -32000, "message": "bad key RPCLEAK#?@tok77"}}
    sess.post.return_value = resp
    res = ProbeTransport(EIRA_URL, session=sess).post_json_rpc("eth_sendRawTransaction", ["0x00"])
    assert res.error is not None and "RPCLEAK" not in res.error


# ---------------------------------------------------------------------------
# F6 engine detection (fail-closed, no substring exemptions)
# ---------------------------------------------------------------------------
def test_engine_running_refuses_with_injected_check():
    with pytest.raises(EngineRunningError, match="Live engine is currently running"):
        check_no_engine_running(proc_check=lambda: [12345])
    check_no_engine_running(proc_check=lambda: [])


def test_argv_is_engine_matching():
    assert argv_is_engine("/usr/bin/python3 -m tools.live.engine --limits /home/agy/secrets/limits.toml")
    assert argv_is_engine("python3 -u -m tools.live.engine --secrets-file /x/test_send_path_probe")
    assert argv_is_engine("python3 -mtools.live.engine")
    assert argv_is_engine("python3 /home/u/repo/tools/live/engine.py --x")
    # substring only: NOT an engine process
    assert not argv_is_engine("ssh host pgrep -f tools.live.engine")
    assert not argv_is_engine("bash -c grep tools.live.engine file")
    assert not argv_is_engine("python3 -m tools.live.send_path_probe preflight")
    assert not argv_is_engine("python3 -m tools.live.engine_other")
    assert not argv_is_engine("vim tools/live/engine.py")


def test_find_engine_pids_excludes_only_self_and_ancestors():
    ps = (
        "  PID  PPID ARGS\n"
        "  100     1 /sbin/init\n"
        "  200   100 bash -c python3 -m tools.live.engine --x\n"   # ancestor chain (parent shell): excluded
        "  300   200 python3 -m tools.live.send_path_probe preflight\n"  # self
        "  400     1 /usr/bin/python3 -m tools.live.engine --limits /home/agy/limits.toml\n"  # 'agy' engine: DETECTED
        "  500     1 python3 -m tools.live.engine --test_send_path_probe\n"  # 'test_send_path_probe' engine: DETECTED
    )
    assert find_engine_pids(ps, self_pid=300) == [400, 500]
    assert find_engine_pids(ps, self_pid=999) == [200, 400, 500]


def test_engine_check_ps_parsing_and_fail_closed():
    ps_out = (
        "  PID  PPID ARGS\n"
        " 1000     1 /usr/bin/python3 -m tools.live.engine --limits /home/agy/secrets/limits.toml\n"
    )
    with patch("subprocess.run") as run:
        run.return_value = subprocess.CompletedProcess(args=[], returncode=0, stdout=ps_out, stderr="")
        with pytest.raises(EngineRunningError, match="1000"):
            check_no_engine_running()
        assert run.call_args[0][0] == ["ps", "-eo", "pid,ppid,args"]

    clean = "  PID  PPID ARGS\n  1000     1 /usr/bin/python3 -m something.else\n"
    with patch("subprocess.run") as run:
        run.return_value = subprocess.CompletedProcess(args=[], returncode=0, stdout=clean, stderr="")
        check_no_engine_running()

    # ps exits non-zero -> refuse (even when it printed a plausible, engine-free table)
    with patch("subprocess.run") as run:
        run.return_value = subprocess.CompletedProcess(args=[], returncode=1, stdout=clean, stderr="error")
        with pytest.raises(ProbeRefused, match="exit code 1"):
            check_no_engine_running()
    # ps missing / timing out -> refuse (fail-closed)
    for exc in (FileNotFoundError("ps"), subprocess.TimeoutExpired("ps", 10), OSError("boom")):
        with patch("subprocess.run", side_effect=exc):
            with pytest.raises(ProbeRefused, match="Failed to inspect"):
                check_no_engine_running()
    # empty output -> refuse
    with patch("subprocess.run") as run:
        run.return_value = subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")
        with pytest.raises(ProbeRefused, match="empty output"):
            check_no_engine_running()


def test_kill_file_halts(tmp_path: Path):
    kill_file = tmp_path / "PROBE_STOP"
    check_probe_kill_file(str(kill_file))
    kill_file.write_text("STOP")
    with pytest.raises(ProbeHalted, match="Kill file"):
        check_probe_kill_file(str(kill_file))
    # unreadable parent -> fail closed
    with pytest.raises(ProbeHalted):
        check_probe_kill_file(str(tmp_path / "no_such_dir" / "STOP"))


# ---------------------------------------------------------------------------
# F1 construction + dual-condition simulation
# ---------------------------------------------------------------------------
def test_probe_tx_construction_and_guaranteed_skip():
    observed = 100_000_000
    ref_block = 70_000_000
    ref_time = 1_700_000_000.0
    constructed = construct_probe_plan(POOL_V3, observed, current_block=ref_block, current_time=ref_time)
    assert (constructed.guard.lo, constructed.guard.hi) == (1, 10)
    assert not (constructed.guard.lo <= observed <= constructed.guard.hi)
    assert constructed.guard.kind == 2
    assert constructed.guard.target == POOL_V3
    assert constructed.plan.amount_in == PROBE_AMOUNT_IN == 1000
    assert constructed.plan.min_profit == 1
    assert constructed.calldata_hex.startswith("0x38c73b70")
    assert constructed.sim_calldata.startswith("0x5e24f239")

    # Time and block margin assertions: plan must give sufficient margin (+60 >= 30 margin)
    assert constructed.plan.deadline == int(ref_time) + 60
    assert constructed.plan.max_block_number == ref_block + 60
    assert constructed.plan.deadline - int(ref_time) >= 30
    assert constructed.plan.max_block_number - ref_block >= 30

    # Ensure calldata encodes the exact same margins
    decoded_guarded = decode_execute_arb_guarded_calldata(constructed.calldata_hex)
    assert decoded_guarded["deadline"] == int(ref_time) + 60
    assert decoded_guarded["maxBlockNumber"] == ref_block + 60
    assert decoded_guarded["deadline"] - int(ref_time) >= 30
    assert decoded_guarded["maxBlockNumber"] - ref_block >= 30

    decoded_sim = decode_execute_arb_calldata(constructed.sim_calldata)
    assert decoded_sim["deadline"] == int(ref_time) + 60
    assert decoded_sim["maxBlockNumber"] == ref_block + 60
    assert decoded_sim["deadline"] - int(ref_time) >= 30
    assert decoded_sim["maxBlockNumber"] - ref_block >= 30

    # tiny observed price (uninitialised-like): interval still excludes it
    c2 = construct_probe_plan(POOL_V3, 50, current_block=ref_block, current_time=ref_time)
    assert not (c2.guard.lo <= 50 <= c2.guard.hi)


def test_probe_plan_guard_range_strictly_excludes_observed():
    with pytest.raises(ProbeRefused, match="Safety violation: guard range"):
        construct_probe_plan(POOL_V3, 50, current_block=B0, current_time=1_800_000_000.0, guard_lo=10, guard_hi=100)
    with pytest.raises(ProbeRefused, match="Safety violation: guard range"):
        construct_probe_plan(POOL_V3, 100, current_block=B0, current_time=1_800_000_000.0, guard_lo=10, guard_hi=100)  # inclusive upper bound
    with pytest.raises(ProbeRefused, match="Safety violation: guard range"):
        construct_probe_plan(POOL_V3, 10, current_block=B0, current_time=1_800_000_000.0, guard_lo=10, guard_hi=100)  # inclusive lower bound


def test_dual_condition_simulation():
    owner = "0x" + "11" * 20
    reader = FakeTransport(READ_URL, owner=owner)
    guarded = "0x38c73b70" + "aa" * 20
    unguarded = "0x5e24f239" + "bb" * 20

    # healthy: guarded -> "0x", unguarded reverts
    simulate_probe_tx(reader, EXECUTOR, guarded, unguarded, owner)
    # every eth_call carries from = wallet
    assert all(p[0]["from"] == owner for m, p in reader.calls if m == "eth_call")

    # wrong / missing from -> the (modelled) onlyOwner revert refuses
    with pytest.raises(ProbeRefused, match="guarded simulation failed"):
        simulate_probe_tx(reader, EXECUTOR, guarded, unguarded, "0x" + "22" * 20)
    with pytest.raises(ProbeRefused, match="from = wallet"):
        simulate_probe_tx(reader, EXECUTOR, guarded, unguarded, "")

    # guarded returns non-0x
    reader.set_handler("eth_call", lambda p: RpcResponse(200, {"result": "0x1234"}, None, "0x1234"))
    with pytest.raises(ProbeRefused, match="expected return '0x'"):
        simulate_probe_tx(reader, EXECUTOR, guarded, unguarded, owner)

    # guarded reverts
    reader.set_handler("eth_call", lambda p: RpcResponse(200, {"error": "revert"}, "revert", None))
    with pytest.raises(ProbeRefused, match="guarded simulation failed"):
        simulate_probe_tx(reader, EXECUTOR, guarded, unguarded, owner)

    # unguarded does NOT revert (plan is profitable!) -> refuse
    reader.set_handler("eth_call", lambda p: RpcResponse(200, {"result": "0x"}, None, "0x"))
    with pytest.raises(ProbeRefused, match="did not revert"):
        simulate_probe_tx(reader, EXECUTOR, guarded, unguarded, owner)

    # unguarded fails by TRANSPORT (HTTP 500 / network error) -> inconclusive, NOT a revert -> refuse
    for bad in (RpcResponse(500, None, "Internal", None), RpcResponse(0, None, "ConnectionError", None),
                RpcResponse(429, None, "rate", None)):
        def h(p, bad=bad):
            return RpcResponse(200, {"result": "0x"}, None, "0x") if p[0]["data"] == guarded else bad
        reader.set_handler("eth_call", h)
        with pytest.raises(ProbeRefused, match="inconclusive"):
            simulate_probe_tx(reader, EXECUTOR, guarded, unguarded, owner)


# ---------------------------------------------------------------------------
# F2 BlockRazor / preflight
# ---------------------------------------------------------------------------
def test_preflight_c_auth_check_only_selected_paths(tmp_path: Path, sleeps):
    token = "test_bearer_token_xyz"
    c_tr = FakeTransport(BR_URL, headers={"Authorization": f"Bearer {token}"})
    probe, reader, trs = make_probe(tmp_path, paths=("C",), sender_transports={"C": c_tr})
    report = probe.run_preflight(probe.signer.address)
    # exactly one eth_sendRawTransaction("0xdeadbeef") auth check, no eth_chainId on BlockRazor
    assert [(m, p) for m, p in c_tr.calls] == [("eth_sendRawTransaction", ["0xdeadbeef"])]
    assert "0xdeadbeef" in report["rtt_stats"]["C"]["auth_check"]
    assert "ignored" in report["rtt_stats"]["C"]["auth_check"]
    assert set(report["rtt_stats"]) == {"C"}

    # without / with a bad header -> 401 -> refuse
    bad = FakeTransport(BR_URL, headers={})
    probe2, _, _ = make_probe(tmp_path / "b", paths=("C",), sender_transports={"C": bad})
    with pytest.raises(ProbeRefused, match="authentication failed"):
        probe2.run_preflight(probe2.signer.address)

    # unexpected status -> refuse
    other = FakeTransport(BR_URL, headers={"Authorization": "Bearer x"})
    other.set_handler("eth_sendRawTransaction", lambda p: RpcResponse(400, None, "Invalid JSON request method", None))
    probe3, _, _ = make_probe(tmp_path / "c", paths=("C",), sender_transports={"C": other})
    with pytest.raises(ProbeRefused, match="unexpected status 400"):
        probe3.run_preflight(probe3.signer.address)

    # preflight of A only never touches C-style send methods
    a_tr = FakeTransport(SEQ_URL)
    probe4, _, _ = make_probe(tmp_path / "d", paths=("A",), sender_transports={"A": a_tr})
    probe4.run_preflight(probe4.signer.address)
    assert a_tr.count("eth_sendRawTransaction") == 0 and a_tr.count("eth_chainId") == 10


def test_preflight_ignores_unselected_senders(tmp_path: Path, sleeps):
    """Even if a sender object for C exists, preflight of --paths A must not touch it."""
    signer = make_signer(executor_version="v2")
    reader = FakeTransport(READ_URL, owner=signer.address)
    a_tr = FakeTransport(SEQ_URL)
    c_tr = FakeTransport(BR_URL, headers={"Authorization": "Bearer x"})
    probe = SendPathProbe(
        signer=signer, reader=reader,
        senders={"A": ChannelSender("A", SEQ_URL, a_tr), "C": ChannelSender("C", BR_URL, c_tr, min_interval_s=5.0)},
        pool_address=POOL_V3, out_dir=tmp_path / "o", paths=["A"], engine_check=lambda: None,
    )
    report = probe.run_preflight(signer.address)
    assert set(report["rtt_stats"]) == {"A"} and c_tr.calls == []


def test_preflight_flow(tmp_path: Path, sleeps):
    probe, reader, _ = make_probe(tmp_path, paths=("A",))
    report = probe.run_preflight(probe.signer.address)
    assert report["eoa_address"] == probe.signer.address
    assert "OK_SKIPPED" in report["sim_status"]
    assert report["latest_nonce"] == report["pending_nonce"] == 5
    assert report["est_total_spend_wei"] == 20 * 50_000 * 20_000_000
    # dual simulation really ran from the wallet
    calls = [p for m, p in reader.calls if m == "eth_call" and p[0].get("data") != "0x3850c7bd"]
    assert len(calls) == 2 and all(c[0]["from"] == probe.signer.address for c in calls)


def test_preflight_engine_running_refuses(tmp_path: Path):
    def boom():
        raise EngineRunningError("engine!")
    probe, _, _ = make_probe(tmp_path, engine_check=boom)
    with pytest.raises(EngineRunningError):
        probe.run_preflight(probe.signer.address)


# ---------------------------------------------------------------------------
# F9 start-up state
# ---------------------------------------------------------------------------
def test_read_start_state_failures_abort(tmp_path: Path):
    probe, reader, _ = make_probe(tmp_path)
    eoa = probe.signer.address
    assert probe.read_start_state(eoa) == (10**18, 5)

    for method in ("eth_getBalance", "eth_getTransactionCount"):
        reader.set_handler(method, lambda p: RpcResponse(500, None, "boom", None))
        with pytest.raises(ProbeRefused, match="Failed to read"):
            probe.read_start_state(eoa)
        reader.handlers.pop(method)
    # garbage result
    reader.set_handler("eth_getBalance", lambda p: "not-hex")
    with pytest.raises(ProbeRefused, match="Failed to read"):
        probe.read_start_state(eoa)
    reader.handlers.pop("eth_getBalance")
    # only the latest-nonce read fails
    reader.set_handler(
        "eth_getTransactionCount",
        lambda p: "0x5" if p[1] == "pending" else RpcResponse(0, None, "ConnectionError", None),
    )
    with pytest.raises(ProbeRefused, match="latest nonce"):
        probe.read_start_state(eoa)


def test_nonce_reconciliation_mismatch_refuses(tmp_path: Path):
    probe, reader, _ = make_probe(tmp_path)
    reader.set_handler("eth_getTransactionCount", lambda p: "0xa" if p[1] == "pending" else "0x9")
    with pytest.raises(ProbeRefused, match="Pending nonce .* does not match latest nonce"):
        probe.read_start_state(probe.signer.address)


def test_min_balance_floor(tmp_path: Path):
    probe, reader, _ = make_probe(tmp_path, min_balance_wei=2 * 10**15)
    reader.set_handler("eth_getBalance", lambda p: hex(2 * 10**15 - 1))
    with pytest.raises(ProbeRefused, match="below required minimum"):
        probe.read_start_state(probe.signer.address)
    reader.set_handler("eth_getBalance", lambda p: hex(2 * 10**15))  # exactly at floor is fine
    assert probe.read_start_state(probe.signer.address)[0] == 2 * 10**15

    # limits-file floor applies too
    limits = load_test_limits(tmp_path, min_eoa=3 * 10**15)
    probe2, reader2, _ = make_probe(tmp_path / "x", min_balance_wei=10**15, limits=limits)
    reader2.set_handler("eth_getBalance", lambda p: hex(2 * 10**15))
    with pytest.raises(ProbeRefused, match="below required minimum"):
        probe2.read_start_state(probe2.signer.address)


def test_loop_refuses_low_balance_and_existing_ledger(tmp_path: Path):
    probe, reader, trs = make_probe(tmp_path, min_balance_wei=2 * 10**15)
    with pytest.raises(ProbeRefused, match="below required minimum"):
        probe.run_probe_loop(ListFeed([ev(B0)]), 1, 1000)
    assert trs["A"].count("eth_sendRawTransaction") == 0

    out = tmp_path / "probe_out"
    out.mkdir(parents=True, exist_ok=True)
    (out / "probe_ledger.jsonl").write_text("{}\n")
    with pytest.raises(ProbeRefused, match="already exists"):
        probe.run_probe_loop(ListFeed([ev(B0)]), 1, 10**18)
    assert trs["A"].count("eth_sendRawTransaction") == 0


def test_no_fallback_on_block_or_gas_price_failure(tmp_path: Path):
    probe, reader, trs = make_probe(tmp_path)
    reader.set_handler("eth_gasPrice", lambda p: RpcResponse(500, None, "x", None))
    with pytest.raises(ProbeRefused, match="gas price"):
        probe.run_probe_loop(ListFeed([ev(B0)]), 1, 10**18)
    reader.handlers.pop("eth_gasPrice")
    reader.set_handler("eth_blockNumber", lambda p: RpcResponse(0, None, "ConnectionError", None))
    probe2, _, _ = make_probe(tmp_path / "y", reader=reader)
    with pytest.raises(ProbeRefused, match="block number"):
        probe2._arm_next_tx("A", 1, 20_000_000)
    assert trs["A"].count("eth_sendRawTransaction") == 0


def test_limits_enforced(tmp_path: Path):
    limits = load_test_limits(tmp_path)
    enforce_limits_on_probe(limits, max_total_spend_wei=3 * 10**14)

    with pytest.raises(ProbeRefused, match="WETH cap"):
        enforce_limits_on_probe(load_test_limits(tmp_path / "a", weth_cap=500), max_total_spend_wei=3 * 10**14)
    with pytest.raises(ProbeRefused, match="max_gas_wei_per_day"):
        enforce_limits_on_probe(load_test_limits(tmp_path / "b", gas_per_day=10**14), max_total_spend_wei=3 * 10**14)
    with pytest.raises(ProbeRefused, match="max_gas_wei_per_trade"):
        enforce_limits_on_probe(load_test_limits(tmp_path / "c", gas_per_trade=10**12), max_total_spend_wei=3 * 10**14)

    # per-tx gas cap is also checked against the ACTUAL maxFee when arming / preflight
    tight = load_test_limits(tmp_path / "d", gas_per_trade=PROBE_GAS_LIMIT * 10**8 + 1)
    probe, reader, _ = make_probe(tmp_path / "e", limits=tight)
    reader.set_handler("eth_gasPrice", lambda p: hex(10**9))  # maxFee = 2 gwei -> worst case 3e14 > cap
    with pytest.raises(ProbeRefused, match="exceeds limits cap"):
        probe._arm_next_tx("A", 1, 10**9)


# ---------------------------------------------------------------------------
# Main loop: nonce / feed trigger / ledger
# ---------------------------------------------------------------------------
def test_strict_sequential_nonce_round_robin_and_ledger(tmp_path: Path, monkeypatch, sleeps):
    signed_nonces: List[int] = []
    real_sign = ExecutorSigner.sign_execute_arb

    def mock_sign(self, *a, **kw):
        signed_nonces.append(kw.get("nonce"))
        return real_sign(self, *a, **kw)

    monkeypatch.setattr(ExecutorSigner, "sign_execute_arb", mock_sign)

    probe, reader, trs = make_probe(tmp_path, paths=("A", "B", "C"), per_path=2)
    skip_receipts(reader, [B0 + 1, B0 + 3, B0 + 5, B0 + 7, B0 + 9, B0 + 11], gas_used=45_000)
    feed = ListFeed([ev(B0 + 2 * i, i) for i in range(10)])
    probe.run_probe_loop(feed, start_nonce=10, eoa_balance_wei=10**18)

    assert signed_nonces == [10, 11, 12, 13, 14, 15]
    assert probe.order_seq == 6
    assert probe.path_counts == {"A": 2, "B": 2, "C": 2}
    assert probe.cumulative_spent_wei == 6 * 45_000 * 25_000_000
    lines = ledger_lines(tmp_path)
    assert [x["path"] for x in lines] == ["A", "B", "C", "A", "B", "C"]
    assert [x["feed_block"] for x in lines] == [B0 + 2 * i for i in range(6)]
    for line in lines:
        assert line["is_skipped"] is True and line["k"] == 1 and line["error"] is None
        assert line["trigger_to_send_ms"] >= 0.0 and line["send_to_receipt_ms"] >= 0.0
        assert line["channel_hash_mismatch"] is False
    # one tx per nonce: exactly 6 broadcasts, none repeated
    sent = [p[0] for tr in trs.values() for m, p in tr.calls if m == "eth_sendRawTransaction"]
    assert len(sent) == 6 and len(set(sent)) == 6
    meta = json.loads((tmp_path / "probe_out" / "run_meta.json").read_text())
    assert meta["feed_mode"] == "feed" and meta["start_nonce"] == 10


def test_channel_hash_mismatch_recorded(tmp_path: Path):
    probe, reader, trs = make_probe(tmp_path)
    skip_receipts(reader)
    trs["A"].set_handler("eth_sendRawTransaction", lambda p: "0x" + "ab" * 32)
    probe.run_probe_loop(ListFeed([ev(B0)]), 1, 10**18)
    assert ledger_lines(tmp_path)[0]["channel_hash_mismatch"] is True


def test_trigger_to_send_latency_recorded(tmp_path: Path):
    probe, reader, _ = make_probe(tmp_path)
    skip_receipts(reader)

    def feed():
        yield (B0, time.monotonic_ns() - 3_000_000, time.time())  # block "arrived" 3 ms ago

    probe.run_probe_loop(feed(), 1, 10**18)
    line = ledger_lines(tmp_path)[0]
    assert 3.0 <= line["trigger_to_send_ms"] < 5_000.0
    assert line["send_start_mono_ns"] >= line["feed_arrival_mono_ns"] + 3_000_000
    assert line["send_end_mono_ns"] >= line["send_start_mono_ns"]
    assert line["send_rtt_ms"] == pytest.approx((line["send_end_mono_ns"] - line["send_start_mono_ns"]) / 1e6)


def test_latency_metrics_definition_and_timestamps(tmp_path: Path):
    """trigger_to_send_ms MUST use t_send_start (not t_send_end).
    send_to_receipt_ms MUST use t_send_start (not t_send_end) and measure until receipt reception."""
    probe, reader, _ = make_probe(tmp_path)
    skip_receipts(reader)

    orig_send_tx = probe.senders["A"].send_tx
    def slow_send_tx(raw):
        time.sleep(0.030)  # 30 ms
        return orig_send_tx(raw)

    orig_poll = probe.poll_receipt
    def slow_poll(tx_hash):
        time.sleep(0.040)  # 40 ms
        return orig_poll(tx_hash)

    probe.senders["A"].send_tx = slow_send_tx
    probe.poll_receipt = slow_poll

    feed_mono = time.monotonic_ns() - 10_000_000  # arrived 10 ms ago
    def feed():
        yield (B0, feed_mono, time.time())

    probe.run_probe_loop(feed(), 1, 10**18)
    line = ledger_lines(tmp_path)[0]

    expected_trig = (line["send_start_mono_ns"] - line["feed_arrival_mono_ns"]) / 1_000_000.0
    wrong_trig = (line["send_end_mono_ns"] - line["feed_arrival_mono_ns"]) / 1_000_000.0
    assert abs(line["trigger_to_send_ms"] - expected_trig) < 0.1
    # send_tx took >= 30ms, so wrong_trig is > 20ms higher
    assert (wrong_trig - line["trigger_to_send_ms"]) >= 20.0

    # send_to_receipt_ms is from send_start to receipt poll completion (>= 30ms send + 40ms poll = 70ms)
    assert line["send_to_receipt_ms"] >= 60.0
    # If send_to_receipt_ms used send_end, it would be around 40ms, not >= 60ms
    assert line["send_to_receipt_ms"] >= (line["send_rtt_ms"] + 30.0)


def test_loop_ledger_error_is_scrubbed(tmp_path: Path):
    register_secret("LEAKME#?@token9")
    probe, reader, _ = make_probe(tmp_path)

    def boom(params):
        raise RuntimeError("upstream said tok LEAKME#?@token9")

    reader.set_handler("eth_getTransactionReceipt", boom)
    with pytest.raises(RuntimeError):
        probe.run_probe_loop(ListFeed([ev(B0)]), 1, 10**18)
    text = (tmp_path / "probe_out" / "probe_ledger.jsonl").read_text()
    assert "LEAKME" not in text and "RuntimeError" in text


def test_secret_header_value_validation():
    from tools.live.send_path_probe import secret_header_value
    assert secret_header_value(Redacted(b"abc#?@123"), "x") == "abc#?@123"
    for bad in (b"QQhas spaceQQ", b"QQnew\nlineQQ", b"QQcaf\xc3\xa9QQ", b"QQtab\txQQ"):
        with pytest.raises(ProbeRefused) as ei:
            secret_header_value(Redacted(bad), "BlockRazor token")
        assert "QQ" not in str(ei.value)


def test_receipt_timeout_halts_without_resend(tmp_path: Path, sleeps):
    probe, reader, trs = make_probe(tmp_path, per_path=3, receipt_timeout_s=0.05)
    reader.set_handler("eth_getTransactionReceipt", lambda p: None)
    with pytest.raises(ReceiptTimeout):
        probe.run_probe_loop(ListFeed([ev(B0), ev(B0 + 2, 1), ev(B0 + 4, 2)]), 1, 10**18)
    assert trs["A"].count("eth_sendRawTransaction") == 1
    lines = ledger_lines(tmp_path)
    assert len(lines) == 1 and lines[0]["error"].startswith("ReceiptTimeout")


def test_non_skip_receipt_halts_and_accrues_cost(tmp_path: Path, sleeps):
    probe, reader, trs = make_probe(tmp_path, per_path=3)
    reader.set_handler(
        "eth_getTransactionReceipt",
        lambda p: make_mock_receipt(status=1, is_skip=False, gas_used=50_000, effective_gas_price=20_000_000),
    )
    with pytest.raises(NonSkipReceipt, match="ArbExecuted"):
        probe.run_probe_loop(ListFeed([ev(B0), ev(B0 + 2, 1), ev(B0 + 4, 2)]), 1, 10**18)
    assert probe.cumulative_spent_wei == 50_000 * 20_000_000
    assert trs["A"].count("eth_sendRawTransaction") == 1  # loop stopped: no second tx
    lines = ledger_lines(tmp_path)
    assert len(lines) == 1 and lines[0]["cost_wei"] == 50_000 * 20_000_000
    assert lines[0]["error"].startswith("NonSkipReceipt") and lines[0]["is_skipped"] is False
    assert probe.path_counts["A"] == 0


def test_failed_status_receipt_halts(tmp_path: Path, sleeps):
    probe, reader, trs = make_probe(tmp_path, per_path=2)
    reader.set_handler("eth_getTransactionReceipt", lambda p: make_mock_receipt(status=0, is_skip=True))
    with pytest.raises(NonSkipReceipt, match="status"):
        probe.run_probe_loop(ListFeed([ev(B0), ev(B0 + 2, 1)]), 1, 10**18)
    assert trs["A"].count("eth_sendRawTransaction") == 1


def test_spend_cap_halts(tmp_path: Path, sleeps):
    probe, reader, trs = make_probe(tmp_path, per_path=10, max_total_spend_wei=2 * 10**12)
    skip_receipts(reader, gas_used=46_000, effective_gas_price=25_000_000)  # 1.15e12 per tx
    with pytest.raises(SpendCapExceeded):
        probe.run_probe_loop(ListFeed([ev(B0 + 2 * i, i) for i in range(6)]), 1, 10**18)
    assert trs["A"].count("eth_sendRawTransaction") == 2  # stops right after crossing the cap
    assert len(ledger_lines(tmp_path)) == 2  # each tx booked exactly once


def test_spend_cap_exact_equality_boundary(tmp_path: Path, sleeps):
    """When cumulative_spent_wei EXACTLY equals max_total_spend_wei, it MUST halt immediately (>= not >)."""
    cap = 10**12
    probe, reader, trs = make_probe(tmp_path, per_path=10, max_total_spend_wei=cap)
    # 50,000 gas * 20,000,000 wei = 1,000,000,000,000 wei (1e12)
    skip_receipts(reader, gas_used=50_000, effective_gas_price=20_000_000)
    with pytest.raises(SpendCapExceeded):
        probe.run_probe_loop(ListFeed([ev(B0 + 2 * i, i) for i in range(5)]), 1, 10**18)
    assert probe.cumulative_spent_wei == cap
    assert trs["A"].count("eth_sendRawTransaction") == 1  # halts immediately on exact equality
    assert len(ledger_lines(tmp_path)) == 1


def test_broadcast_failure_halts(tmp_path: Path, sleeps):
    probe, reader, trs = make_probe(tmp_path, per_path=3)
    trs["A"].set_handler("eth_sendRawTransaction", lambda p: RpcResponse(500, None, "Internal Error", None))
    with pytest.raises(ProbeHalted, match="broadcast failed"):
        probe.run_probe_loop(ListFeed([ev(B0), ev(B0 + 2, 1)]), 1, 10**18)
    assert trs["A"].count("eth_sendRawTransaction") == 1  # no retry / second tx
    lines = ledger_lines(tmp_path)
    assert len(lines) == 1 and lines[0]["error"].startswith("BroadcastFailed")
    assert probe.path_counts["A"] == 0

    # JSON-RPC error on HTTP 200 also halts
    probe2, _, trs2 = make_probe(tmp_path / "z", per_path=3)
    trs2["A"].set_handler("eth_sendRawTransaction", lambda p: RpcResponse(200, {"error": {"code": -32000}}, "nonce too low", None))
    with pytest.raises(ProbeHalted, match="broadcast failed"):
        probe2.run_probe_loop(ListFeed([ev(B0), ev(B0 + 2, 1)]), 1, 10**18)


def test_per_path_boundary_and_exact_count(tmp_path: Path, sleeps):
    probe, reader, trs = make_probe(tmp_path, per_path=1)
    skip_receipts(reader)
    probe.run_probe_loop(ListFeed([ev(B0 + 2 * i, i) for i in range(5)]), 1, 10**18)
    assert probe.path_counts["A"] == 1 and probe.order_seq == 1
    assert trs["A"].count("eth_sendRawTransaction") == 1


def test_block_step_interval_enforced(tmp_path: Path, sleeps):
    probe, reader, _ = make_probe(tmp_path, per_path=2, block_step_interval=2)
    skip_receipts(reader)
    probe.run_probe_loop(ListFeed([ev(B0), ev(B0 + 1, 1), ev(B0 + 2, 2)]), 1, 10**18)
    assert [x["feed_block"] for x in ledger_lines(tmp_path)] == [B0, B0 + 2]


def test_stale_armed_tx_rebuild_resimulates(tmp_path: Path, monkeypatch, sleeps):
    signed_raws: List[str] = []
    real_sign = ExecutorSigner.sign_execute_arb

    def mock_sign(self, *a, **kw):
        r = real_sign(self, *a, **kw)
        signed_raws.append("0x" + r.raw.hex())
        return r

    monkeypatch.setattr(ExecutorSigner, "sign_execute_arb", mock_sign)
    probe, reader, trs = make_probe(tmp_path, per_path=1, max_stale_blocks=5)
    skip_receipts(reader)
    # first feed block is 10 blocks past the pre-simulation: rebuild + skip; the next one triggers
    probe.run_probe_loop(ListFeed([ev(B0 + 10, 1), ev(B0 + 12, 2)]), 1, 10**18)
    assert len(signed_raws) == 2
    sent = [p[0] for m, p in trs["A"].calls if m == "eth_sendRawTransaction"]
    assert sent == [signed_raws[1]]  # the stale pre-signed tx was NEVER sent
    assert [x["feed_block"] for x in ledger_lines(tmp_path)] == [B0 + 12]
    # re-simulated: 2 dual simulations (4 non-slot0 eth_calls)
    assert sum(1 for m, p in reader.calls if m == "eth_call" and p[0].get("data") != "0x3850c7bd") == 4


def test_stale_boundary_exact(tmp_path: Path, sleeps):
    probe, reader, trs = make_probe(tmp_path, per_path=1, max_stale_blocks=5)
    skip_receipts(reader)
    probe.run_probe_loop(ListFeed([ev(B0 + 5, 1)]), 1, 10**18)  # exactly M blocks: still fresh
    assert trs["A"].count("eth_sendRawTransaction") == 1


class DrainFeed:
    """Feed whose queue holds STALE events at arm time; drain() drops them and fresh events arrive afterwards."""

    def __init__(self, stale: List[Tuple[int, int, float]], fresh_after_drain: List[List[Tuple[int, int, float]]]):
        self.queue = list(stale)
        self.fresh = list(fresh_after_drain)
        self.drains = 0

    def drain(self) -> int:
        n = len(self.queue)
        self.queue = list(self.fresh.pop(0)) if self.fresh else []
        self.drains += 1
        return n

    def __iter__(self):
        return self

    def __next__(self):
        if not self.queue:
            raise StopIteration
        return self.queue.pop(0)


def test_stale_feed_events_are_drained(tmp_path: Path, sleeps):
    probe, reader, trs = make_probe(tmp_path, per_path=2)
    skip_receipts(reader)
    feed = DrainFeed(
        stale=[ev(B0 - 40, 1), ev(B0 - 38, 2)],
        fresh_after_drain=[[ev(B0 + 4, 3)], [ev(B0 + 8, 4)]],
    )
    probe.run_probe_loop(feed, 1, 10**18)
    assert [x["feed_block"] for x in ledger_lines(tmp_path)] == [B0 + 4, B0 + 8]
    assert feed.drains == 2  # after the first arm and after the second arm


def test_rate_limit_wait_happens_before_trigger(tmp_path: Path, sleeps):
    """F5: the C window (5 s) is waited out while ARMING; nothing sleeps between feed arrival and send."""
    c_tr = FakeTransport(BR_URL, headers={"Authorization": "Bearer t0k3n"})
    at_send: List[float] = []
    real_default = c_tr.post_json_rpc

    def on_send(params):
        at_send.append(sum(sleeps))
        return _raw_hash(params[0])

    c_tr.set_handler("eth_sendRawTransaction", on_send)
    probe, reader, _ = make_probe(tmp_path, paths=("C",), sender_transports={"C": c_tr}, per_path=2)
    probe.senders["C"].min_interval_s = 5.0
    skip_receipts(reader)

    at_yield: List[float] = []

    def feed():
        at_yield.append(sum(sleeps))
        yield ev(B0, 0)
        at_yield.append(sum(sleeps))
        yield ev(B0 + 2, 1)

    probe.run_probe_loop(feed(), 1, 10**18)
    assert len(at_send) == 2
    assert at_yield[1] >= 4.5, "second arm must have waited the rate-limit window before the trigger"
    assert at_send[1] == at_yield[1], "no sleeping between the feed arrival and the send"
    assert at_send[0] == at_yield[0]


def test_send_tx_never_sleeps(sleeps):
    tr = FakeTransport(BR_URL)
    s = ChannelSender("C", BR_URL, tr, min_interval_s=5.0)
    s.last_send_mono = time.monotonic()
    assert s.is_rate_limit_ready() is False
    s.send_tx("0xabcd")
    assert sleeps == []


def test_zero_rpc_on_trigger_path(tmp_path: Path, sleeps):
    """From the moment a feed item arrives to the moment send_tx is invoked,
    ZERO RPC calls (reader or transports) must be made."""
    probe, reader, trs = make_probe(tmp_path, per_path=1)
    skip_receipts(reader)

    counts: Dict[str, int] = {}
    called = [False]

    def feed():
        counts["r_at_feed"] = len(reader.calls)
        counts["t_at_feed"] = len(trs["A"].calls)
        yield ev(B0, 0)

    orig_send_tx = probe.senders["A"].send_tx
    def spy_send_tx(raw_tx_hex):
        r_at_send = len(reader.calls)
        t_at_send = len(trs["A"].calls)
        assert r_at_send == counts["r_at_feed"], f"Reader called on trigger path: {r_at_send - counts['r_at_feed']} extra calls"
        assert t_at_send == counts["t_at_feed"], f"Transport called on trigger path: {t_at_send - counts['t_at_feed']} extra calls"
        called[0] = True
        return orig_send_tx(raw_tx_hex)

    probe.senders["A"].send_tx = spy_send_tx
    probe.run_probe_loop(feed(), 1, 10**18)
    assert called[0] is True


def test_wait_rate_limit_enforced(sleeps):
    s = ChannelSender("C", BR_URL, FakeTransport(BR_URL), min_interval_s=2.0)
    s.last_send_mono = time.monotonic() - 1.0
    ticks: List[int] = []
    waited = s.wait_rate_limit(on_tick=lambda: ticks.append(1))
    assert 0.9 <= sum(sleeps) <= 1.1 and abs(waited - sum(sleeps)) < 1e-6
    assert len(ticks) == len(sleeps) >= 1  # kill-file hook runs every slice
    # window already satisfied -> no sleep
    sleeps.clear()
    s.last_send_mono = time.monotonic() - 10.0
    assert s.wait_rate_limit() == 0.0 and sleeps == []
    assert s.is_rate_limit_ready() is True
    # interval 0 -> never waits
    assert ChannelSender("A", SEQ_URL, FakeTransport()).wait_rate_limit() == 0.0


def test_wait_rate_limit_kill_aware(tmp_path: Path, sleeps):
    kill = tmp_path / "STOP"
    s = ChannelSender("C", BR_URL, FakeTransport(BR_URL), min_interval_s=5.0)
    s.last_send_mono = time.monotonic()

    def tick():
        check_probe_kill_file(str(kill))
        kill.write_text("x")

    with pytest.raises(ProbeHalted, match="Kill file"):
        s.wait_rate_limit(on_tick=tick)


# ---------------------------------------------------------------------------
# F10 / F11 loop-level safety rules
# ---------------------------------------------------------------------------
def test_loop_kill_file_checked_at_loop_top(tmp_path: Path, sleeps):
    kill = tmp_path / "PROBE_STOP"
    probe, reader, trs = make_probe(tmp_path, per_path=3, kill_file=str(kill))
    skip_receipts(reader)

    def feed():
        yield ev(B0, 0)
        kill.write_text("HALT")
        yield ev(B0 + 1, 1)  # skipped by the block-step rule: only the loop-top kill check can notice

    with pytest.raises(ProbeHalted, match="Kill file"):
        probe.run_probe_loop(feed(), 1, 10**18)
    assert probe.path_counts["A"] == 1


def test_kill_file_checked_synchronously_immediately_before_send(tmp_path: Path, sleeps, monkeypatch):
    """The kill file is a SYNCHRONOUS stat as the very last check: it fires even when the cached engine state
    (checked just before) was clear and the kill file appeared after the loop-top check."""
    kill = tmp_path / "PROBE_STOP"
    real_assert = EngineWatcher.assert_clear

    def assert_then_kill(self):
        real_assert(self)
        kill.write_text("HALT")  # appears right after the (cached) engine verdict, before the kill check

    monkeypatch.setattr(EngineWatcher, "assert_clear", assert_then_kill)
    probe, reader, trs = make_probe(tmp_path, per_path=2, kill_file=str(kill))
    skip_receipts(reader)
    with pytest.raises(ProbeHalted, match="Kill file"):
        probe.run_probe_loop(ListFeed([ev(B0)]), 1, 10**18)
    assert trs["A"].count("eth_sendRawTransaction") == 0


def test_engine_appearing_mid_run_stops_before_next_send(tmp_path: Path, sleeps):
    """An engine that appears after the first tx: the watcher tick observes it, the pre-send cache read refuses."""
    started = [False]

    def engine_check():
        if started[0]:
            raise EngineRunningError("Engine started during run")

    probe, reader, trs = make_probe(tmp_path, per_path=3, engine_check=engine_check)
    skip_receipts(reader)

    def feed():
        yield ev(B0, 0)
        started[0] = True
        probe._engine_watcher.refresh()  # == what the background tick does within <= poll_s
        yield ev(B0 + 2, 1)

    with pytest.raises(EngineRunningError):
        probe.run_probe_loop(feed(), 1, 10**18)
    assert trs["A"].count("eth_sendRawTransaction") == 1


def test_engine_synchronously_checked_when_arming(tmp_path: Path, sleeps):
    """Arming runs a FULL synchronous check even if the watcher cache still says clear."""
    started = [False]

    def engine_check():
        if started[0]:
            raise EngineRunningError("Engine started right before arming")

    probe, reader, trs = make_probe(tmp_path, per_path=3, engine_check=engine_check)

    def on_receipt(params):
        started[0] = True  # after tx 1 was sent, before tx 2 is armed; the watcher cache is NOT refreshed
        return make_mock_receipt(block_num=B0 + 1)

    reader.set_handler("eth_getTransactionReceipt", on_receipt)
    with pytest.raises(EngineRunningError):
        probe.run_probe_loop(ListFeed([ev(B0), ev(B0 + 2, 1)]), 1, 10**18)
    assert trs["A"].count("eth_sendRawTransaction") == 1


def test_stale_engine_cache_refuses_send_and_halts(tmp_path: Path, sleeps):
    probe, reader, trs = make_probe(tmp_path, per_path=2, engine_poll_s=3600.0, engine_max_age_s=1e-9)
    skip_receipts(reader)
    with pytest.raises(EngineGuardStale, match="stale"):
        probe.run_probe_loop(ListFeed([ev(B0)]), 1, 10**18)
    assert trs["A"].count("eth_sendRawTransaction") == 0
    assert issubclass(EngineGuardStale, ProbeHalted)


def test_dead_engine_watcher_refuses_send(tmp_path: Path, sleeps, monkeypatch):
    def start_dead(self):
        self.refresh()
        self._thread = threading.Thread(target=lambda: None)
        self._thread.start()
        self._thread.join()

    monkeypatch.setattr(EngineWatcher, "start", start_dead)
    probe, reader, trs = make_probe(tmp_path, per_path=2)
    skip_receipts(reader)
    with pytest.raises(EngineGuardStale, match="not running"):
        probe.run_probe_loop(ListFeed([ev(B0)]), 1, 10**18)
    assert trs["A"].count("eth_sendRawTransaction") == 0


def test_engine_ps_failure_makes_loop_refuse(tmp_path: Path, sleeps):
    """ps failing in the background tick -> state 'unavailable' -> no send, halt."""
    broken = [False]

    def engine_check():
        if broken[0]:
            raise ProbeRefused("Failed to inspect processes via ps (exit code 1)")

    probe, reader, trs = make_probe(tmp_path, per_path=3, engine_check=engine_check)
    skip_receipts(reader)

    def feed():
        yield ev(B0, 0)
        broken[0] = True
        probe._engine_watcher.refresh()
        yield ev(B0 + 2, 1)

    with pytest.raises(EngineGuardStale, match="unavailable"):
        probe.run_probe_loop(feed(), 1, 10**18)
    assert trs["A"].count("eth_sendRawTransaction") == 1


def test_engine_watcher_states_with_fake_clock():
    now = [100.0]
    state: Dict[str, Any] = {"exc": None}

    def check():
        if state["exc"] is not None:
            raise state["exc"]

    w = EngineWatcher(check, poll_s=3600, max_age_s=0.25, clock=lambda: now[0])
    # never checked / thread not started -> not clear
    with pytest.raises(EngineGuardStale):
        w.assert_clear()
    w._thread = threading.Thread(target=lambda: time.sleep(5), daemon=True)  # a live thread
    w._thread.start()
    with pytest.raises(EngineGuardStale, match="stale"):
        w.assert_clear()  # no successful check yet
    w.refresh()
    w.assert_clear()  # fresh and clear
    now[0] += 0.25
    w.assert_clear()  # exactly at max age is still fine
    now[0] += 0.001
    with pytest.raises(EngineGuardStale, match="stale"):
        w.assert_clear()
    # ps failure -> unavailable, then recovers with the next good check
    state["exc"] = ProbeRefused("Failed to inspect processes via ps")
    w.refresh()
    with pytest.raises(EngineGuardStale, match="unavailable"):
        w.assert_clear()
    state["exc"] = FileNotFoundError("ps")
    w.refresh()
    with pytest.raises(EngineGuardStale, match="unavailable"):
        w.assert_clear()
    state["exc"] = None
    w.refresh()
    w.assert_clear()
    # an engine sighting is LATCHED: later clean checks do not clear it
    state["exc"] = EngineRunningError("Live engine is currently running (PIDs: [9])")
    w.refresh()
    with pytest.raises(EngineRunningError):
        w.assert_clear()
    state["exc"] = None
    w.refresh()
    with pytest.raises(EngineRunningError):
        w.assert_clear()


def test_engine_watcher_background_thread_refreshes_and_stops():
    calls = []
    ev3 = threading.Event()

    def check():
        calls.append(1)
        if len(calls) >= 4:
            ev3.set()

    w = EngineWatcher(check, poll_s=0.01, max_age_s=5.0)
    w.start()
    try:
        assert ev3.wait(5.0), "background thread must keep re-checking"
        w.assert_clear()
    finally:
        w.stop()
    w._thread.join(2.0)
    assert not w._thread.is_alive()
    with pytest.raises(EngineGuardStale, match="not running"):
        w.assert_clear()


def test_pre_send_check_time_recorded(tmp_path: Path, monkeypatch):
    real_assert = EngineWatcher.assert_clear

    def slow_assert(self):
        end = time.monotonic_ns() + 4_000_000
        while time.monotonic_ns() < end:
            pass
        real_assert(self)

    monkeypatch.setattr(EngineWatcher, "assert_clear", slow_assert)
    probe, reader, _ = make_probe(tmp_path)
    skip_receipts(reader)
    probe.run_probe_loop(ListFeed([ev(B0)]), 1, 10**18)
    line = ledger_lines(tmp_path)[0]
    assert line["pre_send_check_ms"] >= 4.0
    data, md = generate_report(tmp_path / "probe_out")
    assert data["by_path"]["A"]["pre_send_check_p50_ms"] >= 4.0 and "engine+kill checks" in md


def test_pre_send_path_runs_no_ps(tmp_path: Path):
    """The engine check on the trigger path is a cache read: the sync checker is NOT called per trigger."""
    calls = [0]

    def engine_check():
        calls[0] += 1

    probe, reader, _ = make_probe(tmp_path, per_path=1, engine_check=engine_check)
    skip_receipts(reader)
    n_before = [0]

    def feed():
        n_before[0] = calls[0]
        yield ev(B0)

    probe.run_probe_loop(feed(), 1, 10**18)
    assert calls[0] == n_before[0]  # no engine check call between the trigger and the send


def test_engine_checked_at_loop_start(tmp_path: Path):
    def boom():
        raise EngineRunningError("engine running")
    probe, reader, trs = make_probe(tmp_path, engine_check=boom)
    with pytest.raises(EngineRunningError):
        probe.run_probe_loop(ListFeed([]), 1, 10**18)  # empty feed: only the start-up check can refuse
    assert trs["A"].count("eth_sendRawTransaction") == 0
    assert not (tmp_path / "probe_out" / "run_meta.json").exists()  # refused before anything was written


def test_loop_kill_file_present_at_start(tmp_path: Path):
    kill = tmp_path / "STOP"
    kill.write_text("x")
    probe, _, trs = make_probe(tmp_path, kill_file=str(kill))
    with pytest.raises(ProbeHalted):
        probe.run_probe_loop(ListFeed([]), 1, 10**18)  # empty feed: only the start-up check can halt
    assert trs["A"].count("eth_sendRawTransaction") == 0
    assert not (tmp_path / "probe_out" / "run_meta.json").exists()


def test_loop_simulation_failure_refuses(tmp_path: Path):
    probe, reader, trs = make_probe(tmp_path)
    reader.set_handler(
        "eth_call",
        lambda p: ("0x" + hex(100_000_000_000_000)[2:].zfill(64)) if p[0].get("data") == "0x3850c7bd" else "0x",
    )  # unguarded call does NOT revert
    with pytest.raises(ProbeRefused, match="did not revert"):
        probe.run_probe_loop(ListFeed([ev(B0)]), 1, 10**18)
    assert trs["A"].count("eth_sendRawTransaction") == 0


def test_loop_rejects_missing_from(tmp_path: Path):
    """The modelled onlyOwner revert hits a simulation from a foreign address: nothing may be sent."""
    probe, reader, trs = make_probe(tmp_path)
    reader.owner = "0x" + "99" * 20
    with pytest.raises(ProbeRefused, match="guarded simulation failed"):
        probe.run_probe_loop(ListFeed([ev(B0)]), 1, 10**18)
    assert trs["A"].count("eth_sendRawTransaction") == 0


def test_poll_receipt_kill_check(tmp_path: Path):
    kill = tmp_path / "POLL_STOP"
    probe, reader, _ = make_probe(tmp_path, kill_file=str(kill))

    def on_receipt(params):
        kill.write_text("STOP")
        return None

    reader.set_handler("eth_getTransactionReceipt", on_receipt)
    with pytest.raises(ProbeHalted, match="Kill file"):
        probe.poll_receipt("0x" + "aa" * 32)


def test_transport_security_and_options():
    t = ProbeTransport(SEQ_URL)
    assert t._session.trust_env is False
    with patch.object(t._session, "post") as mock_post:
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"result": "0x1"}
        mock_post.return_value = mock_resp
        t.post_json_rpc("eth_blockNumber", [])
        _, kwargs = mock_post.call_args
        assert kwargs.get("allow_redirects") is False
        assert mock_post.call_args[0][0] == SEQ_URL  # URL never carries a credential
    # headers (credentials) live in the session headers, not in the URL
    t2 = ProbeTransport(EIRA_URL, headers={"X-Api-Key": "KEY#?@123"})
    assert t2._session.headers["X-Api-Key"] == "KEY#?@123" and "KEY" not in t2.endpoint_url


def test_probe_sign_parameters(tmp_path: Path, monkeypatch):
    """gas_limit 150k, amountIn 1000, maxFee = 2x gasPrice (A18-A20)."""
    signed_kwargs: Dict[str, Any] = {}
    captured: Dict[str, Any] = {}
    real_sign = ExecutorSigner.sign_execute_arb

    def mock_sign(self, *a, **kw):
        signed_kwargs.update(kw)
        r = real_sign(self, *a, **kw)
        captured["raw"] = r.raw
        return r

    monkeypatch.setattr(ExecutorSigner, "sign_execute_arb", mock_sign)
    probe, _, _ = make_probe(tmp_path)
    probe._arm_next_tx("A", 7, 100_000_000)
    assert PROBE_GAS_LIMIT == 150_000 and PROBE_AMOUNT_IN == 1000
    assert signed_kwargs["gas_limit"] == 150_000
    assert signed_kwargs["max_fee_per_gas"] == 200_000_000
    assert signed_kwargs["max_priority_fee_per_gas"] == 10_000_000
    assert signed_kwargs["nonce"] == 7
    assert signed_kwargs["sim_calldata"].startswith("0x5e24f239")
    # the signed tx really is executeArbGuarded to the executor with value 0
    from eth_account.typed_transactions import TypedTransaction
    from hexbytes import HexBytes
    decoded = TypedTransaction.from_bytes(HexBytes(captured["raw"])).as_dict()
    assert decoded["gas"] == 150_000 and decoded["value"] == 0
    assert "0x" + bytes(decoded["to"]).hex() == probe.signer.executor_address.lower()
    assert bytes(decoded["data"]).hex().startswith("38c73b70")

    # floor: tiny gas price still gets the 0.1 gwei floor
    probe._arm_next_tx("A", 8, 1)
    assert signed_kwargs["max_fee_per_gas"] == 10**8


def test_receipt_verification():
    empty = {"status": "0x1", "blockNumber": "0x10", "transactionIndex": "0x1", "gasUsed": "0x1000", "logs": []}
    with pytest.raises(NonSkipReceipt, match="did not emit ArbSkipped"):
        verify_and_parse_receipt(empty, EXECUTOR)
    with pytest.raises(NonSkipReceipt, match="ArbExecuted"):
        verify_and_parse_receipt(make_mock_receipt(is_skip=False), EXECUTOR)
    with pytest.raises(NonSkipReceipt, match="status"):
        verify_and_parse_receipt(make_mock_receipt(status=0), EXECUTOR)
    assert verify_and_parse_receipt(make_mock_receipt(block_num=77, tx_index=5), EXECUTOR) == (True, 77, 5)


# ---------------------------------------------------------------------------
# Eira (B) behaviour
# ---------------------------------------------------------------------------
def test_eira_error_codes(sleeps):
    transport = FakeTransport(EIRA_URL)
    sender = EiraSender("B", EIRA_URL, transport)
    attempts = [0]

    def mock_send(params):
        attempts[0] += 1
        if attempts[0] == 1:
            return RpcResponse(http_status=429, body={"error": {"code": -32005, "message": "rate limit exceeded"}}, error="rate limit", result=None)
        return RpcResponse(http_status=200, body={"result": "0x1234"}, error=None, result="0x1234")

    transport.set_handler("eth_sendRawTransaction", mock_send)
    res, retried = sender.send_tx("0xabcd")
    assert res.http_status == 200 and retried is True and attempts[0] == 2

    # -32005 on HTTP 200 also backs off once; the second 429 is returned to the caller (-> failure / halt)
    transport.set_handler("eth_sendRawTransaction", lambda p: RpcResponse(429, {"error": {"code": -32005}}, "rl", None))
    res_b, retried_b = sender.send_tx("0xabcd")
    assert retried_b is True and res_b.http_status == 429

    transport.set_handler(
        "eth_sendRawTransaction",
        lambda p: RpcResponse(200, {"error": {"code": -32006, "message": "already submitted"}}, "already submitted", None),
    )
    res2, retried2 = sender.send_tx("0xabcd")
    assert res2.error is None and res2.result == "already_submitted_other_az" and retried2 is False


def test_eira_32006_is_not_a_failure_in_loop(tmp_path: Path, sleeps):
    probe, reader, trs = make_probe(tmp_path, paths=("B",), per_path=1)
    trs["B"].set_handler(
        "eth_sendRawTransaction",
        lambda p: RpcResponse(200, {"error": {"code": -32006, "message": "dup"}}, "dup", None),
    )
    skip_receipts(reader)
    probe.run_probe_loop(ListFeed([ev(B0)]), 1, 10**18)
    assert probe.path_counts["B"] == 1


def test_eira_429_twice_halts_loop(tmp_path: Path, sleeps):
    probe, reader, trs = make_probe(tmp_path, paths=("B",), per_path=2)
    trs["B"].set_handler("eth_sendRawTransaction", lambda p: RpcResponse(429, {"error": {"code": -32005}}, "rl", None))
    with pytest.raises(ProbeHalted, match="broadcast failed"):
        probe.run_probe_loop(ListFeed([ev(B0), ev(B0 + 2, 1)]), 1, 10**18)
    assert trs["B"].count("eth_sendRawTransaction") == 2  # original + exactly one backoff retry
    assert ledger_lines(tmp_path)[0]["retried_429"] is True


# ---------------------------------------------------------------------------
# F14 read RPC budget / 429 backoff
# ---------------------------------------------------------------------------
def test_read_rpc_budget_and_rps(sleeps):
    lim = ReadRpcRateLimiter(max_rps=4.0, max_calls=3)
    lim.acquire()
    lim.acquire()  # second call immediately after the first: must wait ~0.25 s
    assert sum(sleeps) > 0.2
    lim.acquire()
    with pytest.raises(ProbeHalted, match="budget"):
        lim.acquire()


def test_read_rpc_429_backoff(sleeps):
    sess = MagicMock()
    r429 = MagicMock(status_code=429)
    r429.json.return_value = {}
    r200 = MagicMock(status_code=200)
    r200.json.return_value = {"result": "0x1"}
    sess.post.side_effect = [r429, r429, r200]
    t = ProbeTransport(READ_URL, session=sess, rate_limiter=ReadRpcRateLimiter(max_rps=0, max_calls=10))
    res = t.post_json_rpc("eth_blockNumber", [])
    assert res.http_status == 200 and res.result == "0x1" and sess.post.call_count == 3
    assert sleeps == [1.0, 2.0]  # exponential backoff

    # a persistent 429 returns 429 (never loops forever)
    sess2 = MagicMock()
    sess2.post.return_value = r429
    t2 = ProbeTransport(READ_URL, session=sess2, rate_limiter=ReadRpcRateLimiter(max_rps=0, max_calls=10))
    assert t2.post_json_rpc("eth_blockNumber", []).http_status == 429
    assert sess2.post.call_count == 3


# ---------------------------------------------------------------------------
# F4 feed sources
# ---------------------------------------------------------------------------
class FakeSeqClient:
    blocks: List[int] = []
    raise_after: Optional[Exception] = None
    hang = False

    def __init__(self, on_block, feed_url):
        self.on_block = on_block
        self.feed_url = feed_url

    async def run_forever(self):
        for b in type(self).blocks:
            self.on_block(b, time.monotonic_ns())
            await asyncio.sleep(0)
        if type(self).raise_after is not None:
            raise type(self).raise_after
        if type(self).hang:
            await asyncio.sleep(2.0)


def _factory(blocks, raise_after=None, hang=False):
    cls = type("C", (FakeSeqClient,), {"blocks": list(blocks), "raise_after": raise_after, "hang": hang})
    return lambda on_block, url: cls(on_block, url)


def test_seq_feed_source_yields_blocks_in_order_and_drains():
    src = SeqFeedSource(client_factory=_factory([B0, B0 + 1, B0 + 2], hang=True), poll_s=0.05)
    got = [next(src) for _ in range(3)]
    assert [g[0] for g in got] == [B0, B0 + 1, B0 + 2]
    assert all(isinstance(g[1], int) and isinstance(g[2], float) for g in got)
    # queue holds more -> drain discards them
    src._on_block(B0 + 5, 1)
    src._on_block(B0 + 6, 2)
    assert src.drain() == 2 and src._q.empty()
    assert src.client.feed_url == "wss://feed.mainnet.chain.robinhood.com"


def test_seq_feed_source_drops_oldest_when_full():
    src = SeqFeedSource(client_factory=_factory([]), queue_max=3)
    for b in range(1, 6):
        src._on_block(b, b)
    assert [src._q.get_nowait()[0] for _ in range(3)] == [3, 4, 5]


def test_seq_feed_source_thread_death_and_stall_halt():
    src = SeqFeedSource(client_factory=_factory([], raise_after=RuntimeError("ws gone")), poll_s=0.05, stall_timeout_s=0.3)
    with pytest.raises(ProbeHalted, match="terminated.*RuntimeError"):
        next(src)
    stalled = SeqFeedSource(client_factory=_factory([], hang=True), stall_timeout_s=0.2, poll_s=0.05)
    with pytest.raises(ProbeHalted, match="stalled"):
        next(stalled)


def test_seq_feed_client_interface_compat():
    from tools.shadow.seq_feed import SeqFeedClient
    params = inspect.signature(SeqFeedClient.__init__).parameters
    assert "on_block" in params and "feed_url" in params
    assert inspect.iscoroutinefunction(SeqFeedClient.run_forever)


def test_poll_feed_source_yields_new_blocks_only(sleeps):
    reader = FakeTransport(READ_URL)
    seq = iter([hex(B0), hex(B0), hex(B0 + 1), "bad", hex(B0 + 3)])
    reader.set_handler("eth_blockNumber", lambda p: next(seq))
    src = PollFeedSource(reader)
    assert [next(src)[0] for _ in range(3)] == [B0, B0 + 1, B0 + 3]
    assert src.drain() == 0


# ---------------------------------------------------------------------------
# F12 report
# ---------------------------------------------------------------------------
def _write_ledger(run_dir: Path, entries: List[ProbeLedgerEntry]) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    with open(run_dir / "probe_ledger.jsonl", "w", encoding="utf-8") as f:
        for e in entries:
            f.write(json.dumps(dataclasses.asdict(e)) + "\n")


def test_report_generation(tmp_path: Path):
    run_dir = tmp_path / "run_report"
    entries = [
        ProbeLedgerEntry(1, "A", B0, 1.8e9, 1000, 1050, 1100, 50.0, 50.0, 200, "0xa1", 200.0, B0 + 1, 1, 1, 46000, 20000000, 920000000000, True, False, None),
        ProbeLedgerEntry(2, "A", B0 + 2, 1.8e9, 2000, 2040, 2100, 60.0, 40.0, 200, "0xa2", 210.0, B0 + 4, 2, 5, 46000, 20000000, 920000000000, True, False, None),
        ProbeLedgerEntry(3, "B", B0 + 4, 1.8e9, 3000, 3030, 3070, 40.0, 30.0, 200, "0xb1", 150.0, B0 + 5, 1, 0, 46000, 20000000, 920000000000, True, False, None),
        ProbeLedgerEntry(4, "B", B0 + 6, 1.8e9, 4000, 4030, 4070, 40.0, 30.0, 200, "0xb2", 150.0, B0 + 7, 1, 0, 46000, 20000000, 920000000000, True, True, None),  # 429-retried: excluded from k
        ProbeLedgerEntry(5, "C", B0 + 8, 1.8e9, 5000, 5030, 5070, 9.0, 3.0, 200, "0xc1", 180.0, B0 + 9, 1, 2, 50000, 20000000, 1000000000000, False, False, "NonSkipReceipt: CRITICAL ArbExecuted"),
    ]
    _write_ledger(run_dir, entries)
    (run_dir / "run_meta.json").write_text(json.dumps({"feed_mode": "feed"}))

    data, md = generate_report(run_dir, eth_usd=2500.0)
    assert data["total_probes"] == 5 and data["feed_mode"] == "feed"
    a, b, c = data["by_path"]["A"], data["by_path"]["B"], data["by_path"]["C"]
    assert a["k1_ratio"] == 0.5 and b["k1_ratio"] == 1.0 and b["valid_receipts"] == 1 and b["retried_429_count"] == 1
    assert a["k_distribution"]["k=2"] == 1 and a["tx_index_min"] == 1 and a["tx_index_max"] == 5
    assert a["trigger_to_send_p50_ms"] == 40.0 and a["trigger_to_send_p90_ms"] == 50.0
    assert a["send_to_receipt_p50_ms"] == 200.0
    assert a["send_rtt_p50_ms"] == 50.0
    assert data["failures_by_reason"] == {"NonSkipReceipt": 1}
    # the non-skip receipt's cost IS booked (F12)
    assert c["total_spent_wei"] == 1_000_000_000_000 and c["valid_receipts"] == 0 and c["failures"] == 1
    assert data["total_spent_wei"] == 4 * 920_000_000_000 + 1_000_000_000_000
    assert "时间基准=官方 Sequencer Feed" in md and "NonSkipReceipt" in md and "Trig->Send" in md
    assert (a["tx_index_hist"] == {"1": 1, "5": 1})


def test_report_marks_poll_time_base_from_run_meta(tmp_path: Path):
    run_dir = tmp_path / "run_poll"
    _write_ledger(run_dir, [
        ProbeLedgerEntry(1, "A", B0, 1.8e9, 1000, 1050, 1100, 50.0, 50.0, 200, "0xa1", 200.0, B0 + 1, 1, 1, 46000, 20000000, 920000000000, True, False, None),
    ])
    (run_dir / "run_meta.json").write_text(json.dumps({"feed_mode": "poll"}))
    data, md = generate_report(run_dir)
    assert data["feed_mode"] == "poll" and "轮询" in md and "警告" in md
    # explicit override wins; missing meta -> unknown
    assert generate_report(run_dir, feed_mode="feed")[0]["feed_mode"] == "feed"
    (run_dir / "run_meta.json").unlink()
    assert generate_report(run_dir)[0]["feed_mode"] == "unknown"


def test_report_missing_ledger_refuses(tmp_path: Path):
    with pytest.raises(ProbeRefused):
        generate_report(tmp_path)


# ---------------------------------------------------------------------------
# main() CLI: F3 / F7 / F8 / F9 end-to-end with mocked transports
# ---------------------------------------------------------------------------
TOKEN_C = "brTOK#?@SECRETtokenC"
KEY_B = "eiraKEY#?@SECRETkeyB"


class MainEnv:
    def __init__(self, tmp_path: Path, monkeypatch) -> None:
        self.tmp = tmp_path
        self.secrets = tmp_path / "secrets"
        self.secrets.mkdir(mode=0o700)
        self.key = write_key_file(str(self.secrets), "live_key")
        self.key_hex = Path(self.key).read_text().strip()
        self.eira = self._w("eira_send.key", KEY_B)
        self.br = self._w("blockrazor_send.token", TOKEN_C)
        self.wl = tmp_path / "pools.json"
        self.wl.write_text(json.dumps([POOL_V3]))
        self.limits = create_test_limits_file(tmp_path / "limits")
        self.created: List[FakeTransport] = []
        self.reader_handlers: Dict[str, Any] = {}
        self.sender_handlers: Dict[str, Any] = {}
        self.engine_ok = True

        def factory(url, **kw):
            t = FakeTransport(url, **kw)
            if url == READ_URL:
                for m, h in self.reader_handlers.items():
                    t.set_handler(m, h)
            else:
                for m, h in self.sender_handlers.items():
                    t.set_handler(m, h)
            self.created.append(t)
            return t

        monkeypatch.setattr(spp, "ProbeTransport", factory)
        monkeypatch.setattr(spp, "check_no_engine_running", lambda *a, **k: None)

    def _w(self, name: str, content: str) -> str:
        p = self.secrets / name
        p.write_text(content)
        p.chmod(0o600)
        return str(p)

    def args(self, sub: str = "preflight", paths: str = "A", extra: Optional[List[str]] = None) -> List[str]:
        a = [
            sub,
            "--key-file", self.key, "--executor-address", EXECUTOR, "--pool-whitelist", str(self.wl),
            "--limits-file", str(self.limits), "--limits-stage", "window", "--paths", paths,
            "--eira-key-file", self.eira, "--blockrazor-token-file", self.br,
            "--kill-file", str(self.tmp / "STOP"),
        ]
        if sub == "run":
            a += [CLI_ARMED_FLAG, "--out-dir", str(self.tmp / "out")]
        return a + (extra or [])


@pytest.fixture
def menv(tmp_path, monkeypatch, sleeps):
    return MainEnv(tmp_path, monkeypatch)


def test_main_requires_key_file_and_executor(tmp_path: Path):
    for sub in ("preflight", "run"):
        for drop in ("--key-file", "--executor-address"):
            argv = [sub, "--key-file", "k", "--executor-address", EXECUTOR, "--pool-whitelist", "w", "--limits-file", "l"]
            if sub == "run":
                argv.append(CLI_ARMED_FLAG)
            i = argv.index(drop)
            del argv[i:i + 2]
            with pytest.raises(SystemExit):
                main(argv)
    # run without the armed flag
    with pytest.raises(SystemExit):
        main(["run", "--key-file", "k", "--executor-address", EXECUTOR, "--pool-whitelist", "w", "--limits-file", "l"])


def test_main_preflight_ok_headers_only_no_credentials_in_urls(menv, capsys):
    rc = main(menv.args("preflight", paths="A,B,C"))
    out = capsys.readouterr()
    assert rc == 0, out.err
    by_url = {t.endpoint_url: t for t in menv.created}
    assert by_url[EIRA_URL].headers == {"X-Api-Key": KEY_B}
    assert by_url[BR_URL].headers == {"Authorization": f"Bearer {TOKEN_C}"}
    assert by_url[SEQ_URL].headers == {}
    for t in menv.created:
        assert KEY_B not in t.endpoint_url and TOKEN_C not in t.endpoint_url and menv.key_hex not in t.endpoint_url
    # BlockRazor: one 0xdeadbeef auth check, never eth_chainId; the key never reaches any transport call
    assert [(m, p) for m, p in by_url[BR_URL].calls] == [("eth_sendRawTransaction", ["0xdeadbeef"])]
    all_calls = json.dumps([c for t in menv.created for c in t.calls])
    assert menv.key_hex not in all_calls and KEY_B not in all_calls and TOKEN_C not in all_calls
    # nothing leaked on stdout / stderr
    for text in (out.out, out.err):
        assert TOKEN_C not in text and KEY_B not in text and menv.key_hex not in text
    assert "Preflight Report" in out.out and "OK_SKIPPED" in out.out and "Path C" in out.out
    # preflight signs nothing and sends nothing real
    assert not any(m == "eth_sendRawTransaction" and p != ["0xdeadbeef"] for t in menv.created for m, p in t.calls)


def test_main_preflight_only_selected_channels_created(menv):
    assert main(menv.args("preflight", paths="A")) == 0
    assert {t.endpoint_url for t in menv.created} == {READ_URL, SEQ_URL}


@pytest.mark.parametrize("which", ["eira", "br"])
@pytest.mark.parametrize("defect", ["missing", "empty", "mode"])
def test_main_missing_or_bad_secret_refuses_before_any_transport(menv, capsys, which, defect):
    path = Path(getattr(menv, which))
    if defect == "missing":
        path = path.with_name("nonexistent")
        setattr(menv, which, str(path))
    elif defect == "empty":
        path.write_text("")
    else:
        path.chmod(0o644)
    paths = "A,B" if which == "eira" else "A,C"
    assert main(menv.args("run", paths=paths)) == 2
    err = capsys.readouterr().err
    assert "REFUSED" in err
    assert menv.created == []  # refused before ANY transport / network object exists
    # ... but an UNselected channel's bad secret file is irrelevant
    assert main(menv.args("preflight", paths="A")) == 0


def test_main_bad_signer_key_refuses(menv, capsys):
    Path(menv.key).chmod(0o644)
    assert main(menv.args("preflight")) == 2 and "0600" in capsys.readouterr().err
    assert menv.created == []


def test_main_exception_text_is_scrubbed(menv, capsys):
    def boom(params):
        raise RuntimeError(f"connect failed to https://rpc/?k={TOKEN_C} key={menv.key_hex} {KEY_B}")

    menv.reader_handlers["eth_getBalance"] = boom
    rc = main(menv.args("preflight", paths="A,B,C"))
    err = capsys.readouterr().err
    assert rc == 4 and "ERROR: RuntimeError" in err
    for sec in (TOKEN_C, KEY_B, menv.key_hex):
        assert sec not in err
    # a ProbeRefused carrying the token is scrubbed too
    menv.reader_handlers["eth_getBalance"] = lambda p: (_ for _ in ()).throw(ProbeRefused(f"oops {TOKEN_C}"))
    rc2 = main(menv.args("preflight", paths="A,C"))
    err2 = capsys.readouterr().err
    assert rc2 == 2 and TOKEN_C not in err2


def test_main_prints_scrubbed_even_if_secret_registered_late(menv, capsys, monkeypatch):
    """Defence in depth: main() scrubs again when printing (a secret registered after the exception was built)."""
    def fake_impl(args):
        err = ProbeRefused("refused around LATESECRET#?@99")
        register_secret("LATESECRET#?@99")
        raise err

    monkeypatch.setattr(spp, "_main_impl", fake_impl)
    assert main(menv.args()) == 2
    assert "LATESECRET" not in capsys.readouterr().err


def test_main_bad_executor_address_refused_before_transports(menv, capsys):
    argv = menv.args()
    argv[argv.index("--executor-address") + 1] = "0x1234"
    assert main(argv) == 2 and "executor-address" in capsys.readouterr().err
    assert menv.created == []


def test_main_engine_running_and_kill_file_exit_codes(menv, capsys, monkeypatch):
    def running(*a, **k):
        raise EngineRunningError("Live engine is currently running (PIDs: [1])")

    monkeypatch.setattr(spp, "check_no_engine_running", running)
    assert main(menv.args("preflight")) == 2 and "REFUSED" in capsys.readouterr().err
    assert menv.created == []
    monkeypatch.setattr(spp, "check_no_engine_running", lambda *a, **k: None)
    (menv.tmp / "STOP").write_text("x")
    assert main(menv.args("preflight")) == 2 and "Kill file" in capsys.readouterr().err


def test_main_limits_enforced(menv, capsys):
    menv.limits = create_test_limits_file(menv.tmp / "unapp", approved=False)
    assert main(menv.args()) == 2 and "not approved" in capsys.readouterr().err

    menv.limits = create_test_limits_file(menv.tmp / "lowcap", weth_cap=500)
    assert main(menv.args()) == 2 and "WETH cap" in capsys.readouterr().err

    menv.limits = create_test_limits_file(menv.tmp / "day", gas_per_day=10**13)
    assert main(menv.args()) == 2 and "max_gas_wei_per_day" in capsys.readouterr().err

    menv.limits = create_test_limits_file(menv.tmp / "trade", gas_per_trade=10**12)
    assert main(menv.args()) == 2 and "max_gas_wei_per_trade" in capsys.readouterr().err

    menv.limits = create_test_limits_file(menv.tmp / "ok")
    # file defines stages but no --limits-stage given
    argv = menv.args()
    i = argv.index("--limits-stage")
    del argv[i:i + 2]
    assert main(argv) == 2 and "stages" in capsys.readouterr().err
    assert main(menv.args()) == 0

    # missing limits file
    menv.limits = menv.tmp / "nope.toml"
    assert main(menv.args()) == 2 and "does not exist" in capsys.readouterr().err
    assert menv.created and all(t.endpoint_url in (READ_URL, SEQ_URL) for t in menv.created)


def test_main_limits_signer_cap_applies(menv):
    """The signer is built with the limits file's per-token amountIn caps (not hard-coded numbers)."""
    captured: Dict[str, Any] = {}
    real_from = ExecutorSigner.from_key_file.__func__

    def spy(cls, path, **kw):
        captured.update(kw)
        return real_from(cls, path, **kw)

    with patch.object(ExecutorSigner, "from_key_file", classmethod(spy)):
        assert main(menv.args()) == 0
    assert captured["max_amount_in_by_token"][WETH] == 10**16
    assert captured["executor_version"] == "v2"


def test_main_limits_wired_to_probe(menv, capsys, monkeypatch):
    """main() must wire the parsed limits object to SendPathProbe; passing limits=None is fatal."""
    passed_limits = []
    real_init = SendPathProbe.__init__

    def spy_init(self, *a, **kw):
        passed_limits.append(kw.get("limits"))
        real_init(self, *a, **kw)

    monkeypatch.setattr(SendPathProbe, "__init__", spy_init)
    rc = main(menv.args("preflight"))
    assert rc == 0
    assert len(passed_limits) == 1
    assert passed_limits[0] is not None
    assert passed_limits[0].approved is True

    # Functional test: when governor min_eoa_balance in limits is higher than balance,
    # probe rejects with code 2. If limits was None, this check would be bypassed.
    menv.limits = create_test_limits_file(menv.tmp / "high_floor", min_eoa=2 * 10**18)
    assert main(menv.args("preflight")) == 2
    assert "below required minimum 2000000000000000000" in capsys.readouterr().err


def test_main_pool_must_be_whitelisted_and_paths_validated(menv, capsys):
    assert main(menv.args(extra=["--pool", "0x" + "ee" * 20])) == 2 and "whitelist" in capsys.readouterr().err
    assert main(menv.args(paths="A,D")) == 2 and "--paths" in capsys.readouterr().err
    assert main(menv.args(paths="A,A")) == 2
    assert main(menv.args(paths="")) == 2


def test_select_v3_pool_first_v3_not_first_entry():
    v2 = "0x" + "b2" * 20
    v4 = "0x" + "d4" * 32
    v3a, v3b = "0x" + "a1" * 20, "0x" + "a3" * 20
    reader = FakeTransport(READ_URL)

    def eth_call(params):
        to = params[0]["to"]
        if to in (v2,):
            return RpcResponse(200, {"error": {"code": -32000, "message": "execution reverted"}}, "execution reverted")
        return "0x" + hex(100_000_000_000_000)[2:].zfill(64)

    reader.set_handler("eth_call", eth_call)
    assert select_v3_pool(reader, [v2, v4, v3a, v3b]) == v3a  # skips the V2 pair and the V4 id
    assert select_v3_pool(reader, [v3b, v3a]) == v3b
    with pytest.raises(ProbeRefused, match="No V3 pool"):
        select_v3_pool(reader, [v2, v4])
    with pytest.raises(ProbeRefused, match="No V3 pool"):
        select_v3_pool(reader, [])
    # V4 ids are never probed
    assert all(p[0]["to"] != v4 for m, p in reader.calls if m == "eth_call")
    # explicit pool must be readable
    assert select_v3_pool(reader, [v2, v3a], v3a) == v3a
    with pytest.raises(ProbeRefused):
        select_v3_pool(reader, [v2, v3a], v2)


def test_main_probe_pool_is_first_v3_pool(menv, capsys):
    v2 = "0x" + "b2" * 20
    menv.wl.write_text(json.dumps([v2, POOL_V3]))
    seen: List[str] = []

    def eth_call(params):
        to = params[0].get("to")
        if params[0].get("data") == "0x3850c7bd":
            seen.append(to)
            if to == v2:
                return RpcResponse(200, {"error": {"code": -32000, "message": "execution reverted"}}, "execution reverted")
            return "0x" + hex(100_000_000_000_000)[2:].zfill(64)
        frm = params[0].get("from")
        data = params[0].get("data", "")
        if data.startswith("0x5e24f239"):
            return RpcResponse(200, {"error": {"code": -32000, "message": "execution reverted: INSUFFICIENT_PROFIT"}}, "x")
        return "0x"

    menv.reader_handlers["eth_call"] = eth_call
    assert main(menv.args("preflight")) == 0, capsys.readouterr().err
    assert seen[0] == v2 and POOL_V3 in seen  # tried the first entry, fell through to the V3 pool
    # whitelist without any V3 pool -> refuse to start
    menv.wl.write_text(json.dumps([v2]))
    assert main(menv.args("preflight")) == 2 and "No V3 pool" in capsys.readouterr().err


def test_main_start_state_failures(menv, capsys):
    menv.reader_handlers["eth_getTransactionCount"] = lambda p: "0xa" if p[1] == "pending" else "0x9"
    assert main(menv.args("preflight")) == 2 and "Pending nonce" in capsys.readouterr().err
    menv.reader_handlers["eth_getTransactionCount"] = lambda p: RpcResponse(0, None, "ConnectionError", None)
    assert main(menv.args("preflight")) == 2 and "Failed to read" in capsys.readouterr().err
    menv.reader_handlers.pop("eth_getTransactionCount")
    menv.reader_handlers["eth_getBalance"] = lambda p: hex(1000)
    assert main(menv.args("preflight")) == 2 and "below required minimum" in capsys.readouterr().err


class _NeverSeqFeed:
    def __init__(self, *a, **k):
        raise AssertionError("poll mode must not start the sequencer feed")


def test_main_run_feed_mode_uses_seq_feed_source(menv, capsys, monkeypatch):
    created: Dict[str, Any] = {}

    class FakeSource:
        def __init__(self, url, **kw):
            created["url"] = url
            self.events = [ev(B0 + 2 * i, i) for i in range(4)]
            self.drains = 0

        def __iter__(self):
            return self

        def __next__(self):
            if not self.events:
                raise StopIteration
            return self.events.pop(0)

        def drain(self):
            self.drains += 1

    class _NeverPoll:
        def __init__(self, *a, **k):
            raise AssertionError("feed mode must not use the RPC poll fallback")

    monkeypatch.setattr(spp, "SeqFeedSource", FakeSource)
    monkeypatch.setattr(spp, "PollFeedSource", _NeverPoll)
    menv.reader_handlers["eth_getTransactionReceipt"] = lambda p: make_mock_receipt(block_num=B0 + 1)
    rc = main(menv.args("run", paths="A", extra=["--per-path", "2"]))  # default --feed-mode is "feed"
    out = capsys.readouterr()
    assert rc == 0, out.err
    assert created["url"] == "wss://feed.mainnet.chain.robinhood.com"
    meta = json.loads((menv.tmp / "out" / "run_meta.json").read_text())
    assert meta["feed_mode"] == "feed"
    assert "时间基准=官方 Sequencer Feed" in out.out
    # a foreign feed URL is refused before anything is created
    assert main(menv.args("run", paths="A", extra=["--feed-url", "wss://evil.example", "--out-dir", str(menv.tmp / "o2")])) == 2


def test_main_run_poll_mode_end_to_end(menv, capsys, monkeypatch):
    monkeypatch.setattr(spp, "SeqFeedSource", _NeverSeqFeed)
    blocks = iter(range(B0, B0 + 10_000))
    menv.reader_handlers["eth_blockNumber"] = lambda p: hex(next(blocks))
    menv.reader_handlers["eth_getTransactionReceipt"] = lambda p: make_mock_receipt(block_num=B0 + 3, gas_used=45_000)
    rc = main(menv.args("run", paths="A", extra=["--per-path", "2", "--feed-mode", "poll"]))
    out = capsys.readouterr()
    assert rc == 0, out.err
    out_dir = menv.tmp / "out"
    assert (out_dir / "probe_report.json").exists() and (out_dir / "probe_report.md").exists()
    meta = json.loads((out_dir / "run_meta.json").read_text())
    assert meta["feed_mode"] == "poll" and meta["start_nonce"] == 5
    rep = json.loads((out_dir / "probe_report.json").read_text())
    assert rep["feed_mode"] == "poll" and rep["by_path"]["A"]["total_sent"] == 2
    assert "轮询" in out.out and "轮询" in out.err  # warned loudly at start AND in the report
    for text in (out.out, out.err, (out_dir / "probe_ledger.jsonl").read_text()):
        assert menv.key_hex not in text
    # a second run into the same out-dir is refused (never append to an old ledger)
    assert main(menv.args("run", paths="A", extra=["--per-path", "2", "--feed-mode", "poll"])) == 2


def test_main_run_non_skip_is_loud_exit_3(menv, capsys, monkeypatch):
    monkeypatch.setattr(spp, "SeqFeedSource", _NeverSeqFeed)
    blocks = iter(range(B0, B0 + 10_000))
    menv.reader_handlers["eth_blockNumber"] = lambda p: hex(next(blocks))
    menv.reader_handlers["eth_getTransactionReceipt"] = lambda p: make_mock_receipt(is_skip=False)
    rc = main(menv.args("run", paths="A", extra=["--feed-mode", "poll"]))
    err = capsys.readouterr().err
    assert rc == 3 and "CRITICAL" in err and "HALTED" in err


def test_main_run_bc_channels_e2e_no_secret_leak(menv, capsys, monkeypatch):
    """B and C channels end-to-end: run_meta.json, probe_ledger.jsonl, report and stdout/stderr
    must NEVER contain the Eira API key or BlockRazor token (using secrets with '#?@')."""
    fake_eira_key = "eira_api_key_#?@_SUPERSECRET_987"
    fake_br_token = "br_token_#?@_SUPERSECRET_654"
    eira_p = menv.secrets / "eira_send.key"
    eira_p.write_text(fake_eira_key)
    eira_p.chmod(0o600)
    br_p = menv.secrets / "blockrazor_send.token"
    br_p.write_text(fake_br_token)
    br_p.chmod(0o600)

    monkeypatch.setattr(spp, "SeqFeedSource", _NeverSeqFeed)
    blocks = iter(range(B0, B0 + 10_000))
    menv.reader_handlers["eth_blockNumber"] = lambda p: hex(next(blocks))
    menv.reader_handlers["eth_getTransactionReceipt"] = lambda p: make_mock_receipt(block_num=B0 + 3, gas_used=45_000)

    menv.sender_handlers["eth_sendRawTransaction"] = lambda p: RpcResponse(
        200, {"jsonrpc": "2.0", "id": 1, "result": "0x" + "bb" * 32}, None, "0x" + "bb" * 32
    )

    rc = main(menv.args("run", paths="B,C", extra=["--per-path", "1", "--feed-mode", "poll"]))
    out = capsys.readouterr()
    assert rc == 0, out.err

    out_dir = menv.tmp / "out"
    assert (out_dir / "run_meta.json").exists()
    assert (out_dir / "probe_ledger.jsonl").exists()
    assert (out_dir / "probe_report.json").exists()
    assert (out_dir / "probe_report.md").exists()

    run_meta_text = (out_dir / "run_meta.json").read_text()
    ledger_text = (out_dir / "probe_ledger.jsonl").read_text()
    rep_json_text = (out_dir / "probe_report.json").read_text()
    rep_md_text = (out_dir / "probe_report.md").read_text()

    for secret in (fake_eira_key, fake_br_token, menv.key_hex):
        assert secret not in run_meta_text, f"{secret} leaked into run_meta.json"
        assert secret not in ledger_text, f"{secret} leaked into probe_ledger.jsonl"
        assert secret not in rep_json_text, f"{secret} leaked into probe_report.json"
        assert secret not in rep_md_text, f"{secret} leaked into probe_report.md"
        assert secret not in out.out, f"{secret} leaked into stdout"
        assert secret not in out.err, f"{secret} leaked into stderr"


def test_main_probe_halted_exit_code_is_3(menv, capsys, monkeypatch):
    """When ProbeHalted occurs during run (e.g. receipt timeout or broadcast fail), main() returns 3 (not 0)."""
    monkeypatch.setattr(spp, "SeqFeedSource", _NeverSeqFeed)
    blocks = iter(range(B0, B0 + 10_000))
    menv.reader_handlers["eth_blockNumber"] = lambda p: hex(next(blocks))
    def timeout_handler(params):
        raise ReceiptTimeout("Receipt timed out after 30.0s")
    menv.reader_handlers["eth_getTransactionReceipt"] = timeout_handler
    rc = main(menv.args("run", paths="A", extra=["--feed-mode", "poll"]))
    err = capsys.readouterr().err
    assert rc == 3
    assert "HALTED:" in err and "ReceiptTimeout" in err


def test_main_probe_refused_exit_code_is_2(menv, capsys):
    """When ProbeRefused occurs, main() returns 2 (not 0)."""
    rc = main(menv.args("preflight", paths="INVALID"))
    err = capsys.readouterr().err
    assert rc == 2
    assert "REFUSED:" in err


def test_main_keyboard_interrupt_during_receipt_poll_writes_ledger_and_exits_3(menv, capsys, monkeypatch):
    """When KeyboardInterrupt occurs during receipt polling:
    1. The ledger entry for the in-flight tx (including tx_hash) must be persisted.
    2. The run halts with exit code 3."""
    monkeypatch.setattr(spp, "SeqFeedSource", _NeverSeqFeed)
    blocks = iter(range(B0, B0 + 10_000))
    menv.reader_handlers["eth_blockNumber"] = lambda p: hex(next(blocks))

    def interrupt_receipt(params):
        raise KeyboardInterrupt("Simulated Ctrl-C while waiting for receipt")

    menv.reader_handlers["eth_getTransactionReceipt"] = interrupt_receipt

    rc = main(menv.args("run", paths="A", extra=["--feed-mode", "poll"]))
    out = capsys.readouterr()
    assert rc == 3
    assert "HALTED: ProbeHalted: Interrupted while waiting for receipt" in out.err

    out_dir = menv.tmp / "out"
    ledger_p = out_dir / "probe_ledger.jsonl"
    assert ledger_p.exists()
    lines = [json.loads(line) for line in ledger_p.read_text().strip().splitlines() if line]
    assert len(lines) == 1
    assert lines[0]["tx_hash"] is not None and lines[0]["tx_hash"].startswith("0x")
    assert "KeyboardInterrupt" in lines[0]["error"]
    assert lines[0]["path"] == "A"


def test_main_report_subcommand(tmp_path: Path, capsys):
    run_dir = tmp_path / "r"
    _write_ledger(run_dir, [
        ProbeLedgerEntry(1, "A", B0, 1.8e9, 1000, 1050, 1100, 50.0, 50.0, 200, "0xa1", 200.0, B0 + 1, 1, 1, 46000, 20000000, 920000000000, True, False, None),
    ])
    (run_dir / "run_meta.json").write_text(json.dumps({"feed_mode": "feed"}))
    assert main(["report", str(run_dir), "--eth-usd", "2500"]) == 0
    assert "Send Path Probe Report" in capsys.readouterr().out
    assert (run_dir / "probe_report.json").exists() and (run_dir / "probe_report.md").exists()
    assert main(["report", str(tmp_path / "missing")]) == 2


def test_probe_module_has_no_test_support_dependency():
    """F3: production code must not import the test-support module or generate throw-away keys."""
    src = Path(spp.__file__).read_text()
    assert "_live_test_support" not in src and "new_key" not in src and "Account.create" not in src


def test_construct_probe_plan_requires_current_block_and_time():
    """construct_probe_plan requires current_block and current_time as keyword-only arguments without defaults."""
    with pytest.raises(TypeError):
        construct_probe_plan(POOL_V3, 100_000_000)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        construct_probe_plan(POOL_V3, 100_000_000, current_time=1_800_000_000.0)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        construct_probe_plan(POOL_V3, 100_000_000, current_block=70_000_000)  # type: ignore[call-arg]


def test_mock_eth_call_reverts_block_too_high_when_max_block_behind_mock_tip():
    """Mock eth_call must revert with BLOCK_TOO_HIGH when calldata maxBlockNumber < mock current block."""
    owner = "0x" + "11" * 20
    reader = FakeTransport(READ_URL, owner=owner, current_block=80_500_000)

    # 1. Stale plan constructed with old block (maxBlockNumber = 70_000_060 < 80_500_000)
    stale_plan = construct_probe_plan(
        POOL_V3,
        100_000_000,
        current_block=70_000_000,
        current_time=1_800_000_000.0,
    )
    # Guarded call reverts BLOCK_TOO_HIGH
    res_guarded = reader.post_json_rpc(
        "eth_call",
        [{"from": owner, "to": EXECUTOR, "data": stale_plan.calldata_hex}, "latest"],
    )
    assert res_guarded.error == "execution reverted: BLOCK_TOO_HIGH"

    # Unguarded sim call also reverts BLOCK_TOO_HIGH instead of INSUFFICIENT_PROFIT
    res_unguarded = reader.post_json_rpc(
        "eth_call",
        [{"from": owner, "to": EXECUTOR, "data": stale_plan.sim_calldata}, "latest"],
    )
    assert res_unguarded.error == "execution reverted: BLOCK_TOO_HIGH"

    # simulate_probe_tx raises ProbeRefused due to BLOCK_TOO_HIGH
    with pytest.raises(ProbeRefused, match="BLOCK_TOO_HIGH"):
        simulate_probe_tx(reader, EXECUTOR, stale_plan.calldata_hex, stale_plan.sim_calldata, owner)

    # 2. Fresh plan with current_block = 80_500_000 (maxBlockNumber = 80_500_060 >= 80_500_000)
    fresh_plan = construct_probe_plan(
        POOL_V3,
        100_000_000,
        current_block=80_500_000,
        current_time=1_800_000_000.0,
    )
    res_fresh_guarded = reader.post_json_rpc(
        "eth_call",
        [{"from": owner, "to": EXECUTOR, "data": fresh_plan.calldata_hex}, "latest"],
    )
    assert res_fresh_guarded.result == "0x"
    assert res_fresh_guarded.error is None

    res_fresh_unguarded = reader.post_json_rpc(
        "eth_call",
        [{"from": owner, "to": EXECUTOR, "data": fresh_plan.sim_calldata}, "latest"],
    )
    assert res_fresh_unguarded.error == "execution reverted: INSUFFICIENT_PROFIT"

    # simulate_probe_tx passes without error
    simulate_probe_tx(reader, EXECUTOR, fresh_plan.calldata_hex, fresh_plan.sim_calldata, owner)


def test_preflight_and_run_pass_at_mock_block_80_500_000(tmp_path: Path):
    """Both preflight and run paths must succeed when mock current block is 80_500_000."""
    tip = 80_500_000

    # Path 1: Preflight
    signer = make_signer(executor_version="v2")
    reader_pre = FakeTransport(READ_URL, owner=signer.address, current_block=tip)
    probe_pre, _, _ = make_probe(tmp_path, paths=("A",), reader=reader_pre, signer=signer)
    rep = probe_pre.run_preflight(signer.address)
    assert rep["balance_wei"] == 10**18
    # Verify preflight read eth_blockNumber and constructed calldata with maxBlockNumber = tip + 60
    guarded_calls = [
        p[0]["data"] for m, p in reader_pre.calls
        if m == "eth_call" and p[0].get("data", "").startswith("0x38c73b70")
    ]
    assert len(guarded_calls) == 1
    decoded = decode_execute_arb_guarded_calldata(guarded_calls[0])
    assert decoded["maxBlockNumber"] == tip + 60

    # Path 2: Run
    run_dir = tmp_path / "run_80m"
    run_dir.mkdir()
    reader_run = FakeTransport(READ_URL, owner=signer.address, current_block=tip)
    probe_run, _, _ = make_probe(
        run_dir,
        paths=("A",),
        reader=reader_run,
        signer=signer,
    )
    skip_receipts(reader_run, [tip + 1])
    probe_run.run_probe_loop(ListFeed([ev(tip)]), 1, 10**18)
    lines = ledger_lines(run_dir)
    assert len(lines) == 1
    assert lines[0]["feed_block"] == tip
    assert lines[0]["is_skipped"] is True
