"""R20-LIVE-SIGN: shared offline fixtures for test_executor_signer.py / test_live_submitter.py.
Everything here is in-memory: random throw-away keys (never funded), fake transports (no sockets)."""
from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import pytest
from eth_account import Account
from eth_utils import keccak

from tools.live.arbplan import encode_execute_arb
from tools.live.executor_signer import ExecutorSigner, Redacted
from tools.live.live_submitter import SimClock, TransportResult

NOW = 1_800_000_000
BLOCK = 72_000_000
USDG = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
WETH = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
OTHER_TOKEN = "0x" + "99" * 20
POOL_V3 = "0x" + "a1" * 20
POOL_V2 = "0x" + "b2" * 20
POOL_BAD = "0x" + "c3" * 20
V4_KEY = (
    bytes.fromhex(USDG[2:].zfill(64)) + bytes.fromhex(WETH[2:].zfill(64)) + (500).to_bytes(32, "big")
    + (10).to_bytes(32, "big") + b"\x00" * 32
)
V4_POOL_ID = "0x" + keccak(V4_KEY).hex()
MAX_AMOUNT = {USDG: 100 * 10**6, WETH: 10**17}


def v3_leg(pool: str = POOL_V3) -> bytes:
    return bytes.fromhex(pool[2:])


def v2_leg(pair: str = POOL_V2, fee: int = 30) -> bytes:
    return (2).to_bytes(32, "big") + bytes.fromhex(pair[2:].zfill(64)) + fee.to_bytes(32, "big")


def calldata(**over: Any) -> str:
    kw: Dict[str, Any] = dict(
        leg_a_bytes=v3_leg(), leg_b_bytes=v2_leg(), token_quote=USDG, token_base=WETH, direction=1,
        amount_in=50 * 10**6, min_profit=1000, deadline=NOW + 30, max_block_number=BLOCK + 5,
    )
    kw.update(over)
    return encode_execute_arb(**kw)


def new_key() -> Redacted:
    return Redacted(bytes(Account.create().key))


def make_signer(executor: Optional[str] = None, **over: Any) -> ExecutorSigner:
    executor = executor or EXECUTOR
    kw: Dict[str, Any] = dict(
        executor_address=executor,
        allowed_tokens=[USDG, WETH],
        allowed_pools=[POOL_V3, POOL_V2, V4_POOL_ID],
        max_amount_in_by_token=MAX_AMOUNT,
        clock=lambda: NOW,
    )
    kw.update(over)
    return ExecutorSigner(new_key(), **kw)


EXECUTOR = Account.create().address  # checksummed, throw-away
SIGN_KW = dict(nonce=7, gas_limit=1_500_000, max_fee_per_gas=10**8, max_priority_fee_per_gas=0, current_block=BLOCK, now=NOW)


def write_key_file(dirpath: str, name: str = "key", key: Optional[bytes] = None, mode: int = 0o600, dir_mode: int = 0o700) -> str:
    os.makedirs(dirpath, exist_ok=True)
    os.chmod(dirpath, dir_mode)
    path = os.path.join(dirpath, name)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write((key or bytes(Account.create().key)).hex() + "\n")
    os.chmod(path, mode)
    return path


@pytest.fixture
def sim_time(monkeypatch):
    """Simulated time for the REAL clock: live mode only accepts RealClock, so tests patch the ``time`` functions
    RealClock calls instead. sleep() advances virtual time instantly. Import this fixture into a test module and
    request it (or use it via a Rig)."""
    clock = SimClock(epoch=float(NOW))
    monkeypatch.setattr(time, "time", clock.utc_epoch)
    monkeypatch.setattr(time, "monotonic", clock.monotonic)
    monkeypatch.setattr(time, "sleep", clock.sleep)
    return clock


class FakeSend:
    """Records every payload; replies with the hash of the raw tx (like a healthy sequencer) unless overridden."""

    def __init__(self, reply: Optional[Dict[str, Any]] = None, http_status: int = 200, error: Optional[str] = None) -> None:
        self.payloads: List[Dict[str, Any]] = []
        self.reply, self.http_status, self.error = reply, http_status, error

    def post(self, payload: Dict[str, Any]) -> TransportResult:
        self.payloads.append(payload)
        if self.error:
            return TransportResult(None, None, self.error)
        if self.reply is not None:
            body = dict(self.reply)
            body.setdefault("jsonrpc", "2.0")
            body.setdefault("id", payload["id"])
            return TransportResult(self.http_status, body, None)
        raw = bytes.fromhex(payload["params"][0][2:])
        return TransportResult(200, {"jsonrpc": "2.0", "id": payload["id"], "result": "0x" + keccak(raw).hex()}, None)


class FakeRead:
    """Read endpoint fake. It ASSERTS the params of every call (nonce reconcile must ask the signer EOA for
    "pending"; receipts must ask for the in-flight hash) and can inject transport failures per method."""

    def __init__(self, pending: int = 7, block: int = BLOCK, receipts: Optional[Dict[str, Any]] = None,
                 address: Optional[str] = None, fail: Optional[Dict[str, int]] = None) -> None:
        self.pending, self.block, self.receipts = pending, block, receipts or {}
        self.address = address  # set by the Rig to the signer EOA
        self.fail = dict(fail or {})
        self.methods: List[str] = []

    def post(self, payload: Dict[str, Any]) -> TransportResult:
        m = payload["method"]
        self.methods.append(m)
        if self.fail.get(m, 0) > 0:
            self.fail[m] -= 1
            return TransportResult(None, None, "ConnectTimeout")
        if m == "eth_blockNumber":
            assert payload["params"] == []
            res: Any = hex(self.block)
        elif m == "eth_getTransactionCount":
            if self.address is not None:
                assert payload["params"] == [self.address, "pending"], payload["params"]
            res = hex(self.pending)
        elif m == "eth_getTransactionReceipt":
            assert len(payload["params"]) == 1 and isinstance(payload["params"][0], str)
            res = self.receipts.get(payload["params"][0])
        else:
            return TransportResult(200, {"jsonrpc": "2.0", "id": payload["id"], "error": {"code": -32601, "message": "nope"}}, None)
        return TransportResult(200, {"jsonrpc": "2.0", "id": payload["id"], "result": res}, None)


@dataclass
class FakeOrder:
    flashloan_amount_wei: int = 50 * 10**6
    flashloan_asset: str = "USDG"
    gas_estimate_units: int = 1_000_000
    gas_price_wei: int = 20_000_000
    gas_cost_usd: float = 0.01
