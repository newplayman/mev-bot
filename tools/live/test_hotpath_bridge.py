#!/usr/bin/env python3
"""tools/live/test_hotpath_bridge.py -- Unit and integration tests for HotpathBridge.

Tests Python-side hotpath bridge against a fake Rust hotpath peer over Unix socket/socketpair.
Verifies CTL_INTERFACE_v0.3 (398d5aa) invariants, Governor accounting, and fail-closed behaviors.
"""

from __future__ import annotations

from decimal import Decimal
import json
from pathlib import Path
import socket
import tempfile
import time
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock
import pytest

from tools.live.governor import (
    Governor,
    GovernorConfig,
    WETH_ADDR,
    USDG_ADDR,
    USDC_ADDR,
)
from tools.live.hotpath_bridge import (
    BridgeConfig,
    DummyShadowOrder,
    HotpathBridge,
    MAX_LEASE_ORDERS,
    MAX_LEASE_SPEND_WEI,
    ReadRpcClient,
    main as hotpath_bridge_main,
)
from tools.live.receipt_ledger import (
    ARB_EXECUTED_TOPIC0,
    ARB_SKIPPED_TOPIC0,
    ReceiptLedger,
)
from tools.live.live_runner import settle_order_receipt
from tools.live.limits import load_live_limits


def _word(n: int) -> str:
    return n.to_bytes(32, "big").hex()


def _pad(a: str) -> str:
    return "0x" + a.lower().replace("0x", "").zfill(64)


def arb_skipped_log(guard_index: int, observed: int, address: str = "0x" + "aa" * 20) -> Dict[str, Any]:
    return {
        "address": address,
        "topics": [ARB_SKIPPED_TOPIC0],
        "data": "0x" + _word(guard_index) + _word(observed),
    }


def arb_executed_log(
    realized: int, address: str = "0x" + "aa" * 20, token_quote: str = WETH_ADDR
) -> Dict[str, Any]:
    return {
        "address": address,
        "topics": [ARB_EXECUTED_TOPIC0, _pad(token_quote), _pad(USDG_ADDR)],
        "data": "0x" + _word(1) + _word(10**18) + _word(1000) + _word(realized),
    }


def load_jsonl(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    out = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


class FakeRpcClient:
    """Mock read RPC client for test isolation."""

    def __init__(self, nonce: int = 10) -> None:
        self.nonces: Dict[str, int] = {}
        self.default_nonce = nonce
        self.receipts: Dict[str, Dict[str, Any]] = {}
        self.balance_wei = 10**18
        self.balance_error: Optional[Exception] = None

    def get_balance(self, address: str, block: str = "latest") -> int:
        if self.balance_error is not None:
            raise self.balance_error
        return self.balance_wei

    def get_nonce(self, address: str, block: str = "pending") -> int:
        return self.nonces.get(address.lower(), self.default_nonce)

    def get_receipt(self, tx_hash: str) -> Optional[Dict[str, Any]]:
        return self.receipts.get(tx_hash.lower())

    def set_raw_receipt(self, tx_hash: str, raw: Dict[str, Any]) -> None:
        self.receipts[tx_hash.lower()] = dict(raw)

    def set_receipt(
        self,
        tx_hash: str,
        status: int = 1,
        gas_used: int = 21000,
        effective_gas_price: int = 1_000_000_000,
        logs: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        self.receipts[tx_hash.lower()] = {
            "transactionHash": tx_hash.lower(),
            "status": hex(status),
            "gasUsed": hex(gas_used),
            "effectiveGasPrice": hex(effective_gas_price),
            "blockNumber": "0x100",
            "logs": logs or [],
        }


_DEFAULT_DELTAS = object()


class FakeRustPeer:
    """Fake Rust rh-hotpath peer communicating over socket."""

    def __init__(self, sock: socket.socket) -> None:
        self.sock = sock
        self.sock.setblocking(False)
        self.buffer = ""
        self.seq = 0

    def send(self, msg_type: str, **payload: Any) -> Dict[str, Any]:
        self.seq += 1
        msg = {
            "type": msg_type,
            "seq": self.seq,
            "ts_ms": int(time.time() * 1000),
            **payload,
        }
        data = json.dumps(msg, separators=(",", ":")) + "\n"
        self.sock.sendall(data.encode("utf-8"))
        return msg

    def send_hello(
        self,
        instance_id: str = "rh-test-1",
        version: Optional[str] = "0.3",
        mode: str = "live",
        address: str = "0x1111111111111111111111111111111111111111",
        executor: str = "0x2222222222222222222222222222222222222222",
        state_flock_held: bool = True,
        armed: bool = True,
        local_nonce: int = 10,
        open_orders: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "instance_id": instance_id,
            "mode": mode,
            "address": address,
            "executor": executor,
            "state_flock_held": state_flock_held,
            "armed": armed,
            "local_nonce": local_nonce,
            "open_orders": open_orders or [],
        }
        if version is not None:
            payload["version"] = version
        return self.send("hello", **payload)

    def send_order_sent(
        self,
        order_id: str,
        lease_id: str,
        tx_hash: str,
        nonce: int = 10,
        worst_case_wei: int = 1_000_000_000_000,
        quote_block: int = 1000,
        head_block_at_send: int = 1000,
        journal_seq: int = 1,
        t_int_ns: int = 123456,
    ) -> Dict[str, Any]:
        return self.send(
            "order_sent",
            order_id=order_id,
            lease_id=lease_id,
            nonce=nonce,
            tx_hash=tx_hash,
            worst_case_wei=worst_case_wei,
            quote_block=quote_block,
            head_block_at_send=head_block_at_send,
            journal_seq=journal_seq,
            t_int_ns=t_int_ns,
        )

    def send_order_outcome(
        self,
        order_id: str,
        result: str = "success",
        gas_spent_wei: int = 500_000_000_000,
        block: int = 1001,
        receipt_status: int = 1,
        token_deltas: Any = _DEFAULT_DELTAS,
        tx_hash: Optional[str] = None,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "order_id": order_id,
            "result": result,
            "gas_spent_wei": gas_spent_wei,
            "block": block,
            "receipt_status": receipt_status,
            "token_deltas": [] if token_deltas is _DEFAULT_DELTAS else token_deltas,
        }
        if tx_hash is not None:
            payload["tx_hash"] = tx_hash
        return self.send("order_outcome", **payload)

    def read_msgs(self) -> List[Dict[str, Any]]:
        msgs: List[Dict[str, Any]] = []
        try:
            while True:
                data = self.sock.recv(65536)
                if not data:
                    break
                self.buffer += data.decode("utf-8")
        except BlockingIOError:
            pass

        while "\n" in self.buffer:
            line, self.buffer = self.buffer.split("\n", 1)
            line = line.strip()
            if line:
                msgs.append(json.loads(line))
        return msgs


class MockClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, delta: float) -> None:
        self.now += delta


def make_test_governor(tmp_path: Path, **cfg_overrides: Any) -> Governor:
    tmp_path.mkdir(parents=True, exist_ok=True)
    state_file = tmp_path / "governor_state.json"
    audit_log = tmp_path / "governor_audit.jsonl"
    kill_switch = tmp_path / "LIVE_STOP"
    if kill_switch.exists():
        kill_switch.unlink()

    defaults: Dict[str, Any] = dict(
        live_trading_env_flag=True,
        live_trading_config_flag=True,
        max_borrow_wei_per_trade_by_asset={
            WETH_ADDR: 10 * 10**18,
            USDG_ADDR: 50_000 * 10**6,
            USDC_ADDR: 50_000 * 10**6,
        },
        max_gas_wei_per_trade=500_000_000_000_000,  # 5e14 wei
        max_gas_wei_per_day=50_000_000_000_000_000,  # 5e16 wei
        max_loss_usd_per_day=500.0,
        max_consecutive_failures=3,
        total_stop_loss_usd=2000.0,
        stop_loss_baseline_usd=0.0,
        state_file=state_file,
        audit_log_path=audit_log,
        kill_switch_file=kill_switch,
        reservation_ttl_seconds=120.0,
    )
    defaults.update(cfg_overrides)
    cfg = GovernorConfig(**defaults)
    return Governor(cfg)


def _clean_ledger_records(path: Path) -> List[Dict[str, Any]]:
    recs = load_jsonl(path)
    cleaned = []
    for r in recs:
        # 账本不认识 lease，过滤非订单的 lease pending 报警
        if r.get("event") == "alert" and str(r.get("order_id", "")).startswith("lease:"):
            continue
        c = dict(r)
        c.pop("ts", None)
        c.pop("seq", None)
        if "reservation" in c and isinstance(c["reservation"], dict):
            res = dict(c["reservation"])
            res.pop("created_at_utc", None)
            c["reservation"] = res
        if "settlement" in c and isinstance(c["settlement"], dict):
            s = dict(c["settlement"])
            s.pop("settled_at_utc", None)
            c["settlement"] = s
        cleaned.append(c)
    return cleaned


def bound_run_polls(bridge: HotpathBridge, max_polls: int = 200) -> Dict[str, int]:
    """Cap run() poll iterations so a behavior regression fails instead of hanging.

    Sets stop_requested after max_polls; callers must assert counter["polls"] < max_polls.
    """
    counter = {"polls": 0, "max": max_polls}
    orig = bridge.poll_once

    def bounded() -> None:
        counter["polls"] += 1
        if counter["polls"] >= max_polls:
            bridge.stop_requested = True
        orig()

    bridge.poll_once = bounded  # type: ignore[method-assign]
    return counter


def setup_bridge_and_peer(
    tmp_path: Path,
    gov: Optional[Governor] = None,
    rpc: Optional[FakeRpcClient] = None,
    clock: Optional[MockClock] = None,
    monotonic: Optional[MockClock] = None,
    grant_leases: bool = True,
    executor_address: Optional[str] = "0x2222222222222222222222222222222222222222",
    state_dir: Optional[Path] = None,
    accept_mock_live: bool = False,
    read_rpc_url: Optional[str] = None,
    limits_file: Optional[Path] = None,
    ctl_sock: Optional[Path] = None,
    out_dir: Optional[Path] = None,
) -> Tuple[HotpathBridge, FakeRustPeer, MockClock, FakeRpcClient]:
    clock = clock or MockClock()
    mono = monotonic or clock
    gov = gov or make_test_governor(tmp_path)
    rpc = rpc or FakeRpcClient(nonce=42)

    if accept_mock_live and read_rpc_url is None:
        read_rpc_url = "http://127.0.0.1:8545"

    s_bridge, s_peer = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    cfg = BridgeConfig(
        ctl_sock=ctl_sock or (tmp_path / "ctl.sock"),
        out_dir=out_dir or (tmp_path / "out"),
        state_dir=state_dir or tmp_path,
        grant_leases=grant_leases,
        receipt_timeout_s=30.0,
        heartbeat_timeout_s=3.0,
        executor_address=executor_address,
        accept_mock_live=accept_mock_live,
        read_rpc_url=read_rpc_url,
        limits_file=limits_file or (tmp_path / "live_limits.toml"),
    )
    bridge = HotpathBridge(cfg, gov, rpc, clock=clock, monotonic=mono)
    bridge.attach_socket(s_bridge)
    peer = FakeRustPeer(s_peer)
    return bridge, peer, clock, rpc


# ==============================================================================
# TESTS
# ==============================================================================

def test_lease_balance_floor_from_limits_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LIVE_TRADING", "true")
    limits_path = tmp_path / "lease_limits.toml"
    limits_text = Path("config/live_limits.placeholder.toml").read_text()
    limits_path.write_text(limits_text.replace("min_eoa_balance_wei = 500000000000000", "min_eoa_balance_wei = 1").replace("stop_loss_baseline_usd = 0.0", "stop_loss_baseline_usd = 100.0"))
    cli_governors: List[Governor] = []
    monkeypatch.setattr(HotpathBridge, "run", lambda self: (cli_governors.append(self.gov) or 0))
    assert hotpath_bridge_main(["--state-dir", str(tmp_path / "cli-state"), "--out-dir", str(tmp_path / "cli-out"),
                               "--limits-file", str(limits_path)]) == 0
    assert cli_governors[0].config.min_eoa_balance_wei == 1
    loaded = load_live_limits(limits_path, state_dir=tmp_path / "gov", allow_unapproved=True,
                              live_trading_env_flag=True, live_trading_config_flag=True)
    gov = make_test_governor(tmp_path, min_eoa_balance_wei=loaded.governor.min_eoa_balance_wei)
    rpc = FakeRpcClient(nonce=42)
    bridge, peer, _, _ = setup_bridge_and_peer(tmp_path, gov=gov, rpc=rpc, limits_file=limits_path)
    peer.send_hello(mode="live", armed=True, state_flock_held=True, local_nonce=42)
    bridge.poll_once()
    assert len([m for m in peer.read_msgs() if m.get("type") == "grant_lease"]) == 1, load_jsonl(bridge.events_path)
    granted = [e for e in load_jsonl(bridge.events_path) if e.get("kind") == "LEASE_GRANTED"][-1]
    assert granted["eoa_balance_wei"] == rpc.balance_wei
    assert granted["min_eoa_balance_wei"] == 1


def test_read_rpc_client_get_balance_parses_hex_and_uses_latest():
    client = ReadRpcClient("http://127.0.0.1:8545")
    calls: List[Any] = []
    client._call = lambda method, params: (calls.append((method, params)) or "0x2a")  # type: ignore[method-assign]
    assert client.get_balance("0x1111111111111111111111111111111111111111") == 42
    assert calls == [("eth_getBalance", ["0x1111111111111111111111111111111111111111", "latest"])]


@pytest.mark.parametrize("balance, error, address, expected", [
    (0, None, "0x1111111111111111111111111111111111111111", "LEASE_EVALUATE_REJECTED"),
    (10**18, RuntimeError("RPC down"), "0x1111111111111111111111111111111111111111", "EOA_BALANCE_RPC_ERROR"),
    (10**18, None, "", "NO_RPC_OR_ADDRESS"),
])
def test_lease_balance_fail_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                  balance: int, error: Optional[Exception], address: str, expected: str):
    monkeypatch.setenv("LIVE_TRADING", "true")
    rpc = FakeRpcClient(nonce=42)
    rpc.balance_wei = balance
    rpc.balance_error = error
    gov = make_test_governor(tmp_path, min_eoa_balance_wei=1)
    bridge, peer, _, _ = setup_bridge_and_peer(tmp_path, gov=gov, rpc=rpc)
    peer.send_hello(mode="live", armed=True, state_flock_held=True, local_nonce=42, address=address)
    bridge.poll_once()
    assert bridge.active_lease is None
    assert not any(m.get("type") == "grant_lease" for m in peer.read_msgs())
    events = load_jsonl(bridge.events_path)
    assert any(e.get("reason") == expected or e.get("kind") == expected for e in events)


def test_normal_lifecycle_grant_sent_outcome_ack_next(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LIVE_TRADING", "true")
    bridge, peer, clock, rpc = setup_bridge_and_peer(tmp_path)

    # 1. Hello from Rust
    peer.send_hello(mode="live", armed=True, state_flock_held=True, local_nonce=42)
    bridge.poll_once()

    # 2. Python issues grant_lease
    msgs = peer.read_msgs()
    grants = [m for m in msgs if m["type"] == "grant_lease"]
    assert len(grants) == 1
    grant = grants[0]
    lease_id = grant["lease_id"]
    assert grant["nonce_expected"] == 42
    assert grant["max_orders"] == MAX_LEASE_ORDERS
    assert bridge.gov.state.pending_orders.get(f"lease:{lease_id}") is not None

    # 3. Rust sends order_sent
    tx_hash = "0x" + "a1" * 32
    rpc.set_receipt(tx_hash, status=1, gas_used=100000, effective_gas_price=10**9)  # 1e14 wei
    peer.send_order_sent(
        order_id="o1",
        lease_id=lease_id,
        tx_hash=tx_hash,
        worst_case_wei=200_000_000_000_000,
    )
    bridge.poll_once()

    assert bridge.in_flight_order_id == "o1"
    assert bridge.gov.state.pending_orders.get("o1") is not None
    # Lease reservation overwritten to remaining
    lease_res = bridge.gov.state.pending_orders[f"lease:{lease_id}"]
    assert lease_res["gas_wei_estimate"] == grant["max_spend_wei"] - 200_000_000_000_000

    # 4. Rust reports outcome
    peer.send_order_outcome(
        order_id="o1",
        result="success",
        gas_spent_wei=100_000_000_000_000,
        tx_hash=tx_hash,
    )
    bridge.poll_once()

    # Outcome ack received
    acks = [m for m in peer.read_msgs() if m["type"] == "outcome_ack"]
    assert len(acks) == 1
    ack = acks[0]
    assert ack["order_id"] == "o1"
    assert ack["governor_ok"] is True
    assert bridge.in_flight_order_id is None
    assert "o1" not in bridge.gov.state.pending_orders
    assert bridge.gov.state.daily_gas_wei_used == 100_000_000_000_000

    # 5. Next order can be sent
    tx_hash2 = "0x" + "a2" * 32
    rpc.set_receipt(tx_hash2, status=1, gas_used=50000, effective_gas_price=10**9)
    peer.send_order_sent(
        order_id="o2",
        lease_id=lease_id,
        tx_hash=tx_hash2,
        worst_case_wei=100_000_000_000_000,
    )
    bridge.poll_once()
    assert bridge.in_flight_order_id == "o2"


def test_violation_sent_before_ack_revokes_lease(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LIVE_TRADING", "true")
    bridge, peer, clock, rpc = setup_bridge_and_peer(tmp_path)

    peer.send_hello(mode="live", armed=True, state_flock_held=True)
    bridge.poll_once()
    grant = [m for m in peer.read_msgs() if m["type"] == "grant_lease"][0]
    lease_id = grant["lease_id"]

    # Send first order
    tx1 = "0x" + "11" * 32
    tx2 = "0x" + "22" * 32
    peer.send_order_sent(order_id="o1", lease_id=lease_id, tx_hash=tx1, worst_case_wei=1000)
    bridge.poll_once()
    assert bridge.in_flight_order_id == "o1"

    # Second order sent before outcome_ack -> violation!
    peer.send_order_sent(order_id="o2", lease_id=lease_id, tx_hash=tx2, worst_case_wei=1000)
    bridge.poll_once()

    revokes = [m for m in peer.read_msgs() if m["type"] == "revoke_lease"]
    assert len(revokes) == 1
    assert "ORDER_SENT_BEFORE_PREVIOUS_ACK" in revokes[0]["reason"]
    assert bridge.active_lease is None
    assert f"lease:{lease_id}" not in bridge.gov.state.pending_orders


def test_heartbeat_timeout_revokes_lease(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LIVE_TRADING", "true")
    bridge, peer, clock, rpc = setup_bridge_and_peer(tmp_path)

    peer.send_hello(mode="live", armed=True, state_flock_held=True)
    bridge.poll_once()
    grant = [m for m in peer.read_msgs() if m["type"] == "grant_lease"][0]
    lease_id = grant["lease_id"]

    # Peer is silent; advance clock past heartbeat timeout (3s)
    clock.advance(3.5)
    bridge.poll_once()

    revokes = [m for m in peer.read_msgs() if m["type"] == "revoke_lease"]
    assert len(revokes) == 1
    assert "HEARTBEAT_TIMEOUT" in revokes[0]["reason"]
    assert bridge.active_lease is None


def test_kill_file_present_revokes_lease(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LIVE_TRADING", "true")
    bridge, peer, clock, rpc = setup_bridge_and_peer(tmp_path)

    peer.send_hello(mode="live", armed=True, state_flock_held=True)
    bridge.poll_once()
    grant = [m for m in peer.read_msgs() if m["type"] == "grant_lease"][0]
    lease_id = grant["lease_id"]
    assert bridge.active_lease is not None

    # Create kill file
    kill_file = Path(bridge.gov.config.kill_switch_file)
    kill_file.write_text("STOP\n")

    clock.advance(1.1)
    bridge.poll_once()

    revokes = [m for m in peer.read_msgs() if m["type"] == "revoke_lease"]
    assert len(revokes) == 1
    assert bridge.active_lease is None
    assert f"lease:{lease_id}" not in bridge.gov.state.pending_orders


def test_consecutive_failures_trips_governor_ok_false(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LIVE_TRADING", "true")
    gov = make_test_governor(tmp_path, max_consecutive_failures=2)
    bridge, peer, clock, rpc = setup_bridge_and_peer(tmp_path, gov=gov)

    peer.send_hello(mode="live", armed=True, state_flock_held=True)
    bridge.poll_once()
    grant = [m for m in peer.read_msgs() if m["type"] == "grant_lease"][0]
    lease_id = grant["lease_id"]

    # Order 1: revert
    tx1 = "0x" + "11" * 32
    rpc.set_receipt(tx1, status=0, gas_used=21000, effective_gas_price=10**9)
    peer.send_order_sent(order_id="o1", lease_id=lease_id, tx_hash=tx1, worst_case_wei=50000)
    bridge.poll_once()
    peer.send_order_outcome(order_id="o1", result="revert", gas_spent_wei=21000 * 10**9, tx_hash=tx1)
    bridge.poll_once()

    ack1 = [m for m in peer.read_msgs() if m["type"] == "outcome_ack"][-1]
    assert ack1["governor_ok"] is True  # 1 failure < 2

    # Order 2: revert -> trips limit!
    tx2 = "0x" + "22" * 32
    rpc.set_receipt(tx2, status=0, gas_used=21000, effective_gas_price=10**9)
    peer.send_order_sent(order_id="o2", lease_id=lease_id, tx_hash=tx2, worst_case_wei=50000)
    bridge.poll_once()
    peer.send_order_outcome(order_id="o2", result="revert", gas_spent_wei=21000 * 10**9, tx_hash=tx2)
    bridge.poll_once()

    msgs = peer.read_msgs()
    ack2 = [m for m in msgs if m["type"] == "outcome_ack"][-1]
    assert ack2["governor_ok"] is False  # consecutive_failures == 2 -> false!
    revokes = [m for m in msgs if m["type"] == "revoke_lease"]
    assert len(revokes) >= 1
    assert bridge.active_lease is None


def test_receipt_mismatch_with_rust_revokes_and_alerts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LIVE_TRADING", "true")
    bridge, peer, clock, rpc = setup_bridge_and_peer(tmp_path)

    peer.send_hello(mode="live", armed=True, state_flock_held=True)
    bridge.poll_once()
    grant = [m for m in peer.read_msgs() if m["type"] == "grant_lease"][0]
    lease_id = grant["lease_id"]

    tx_hash = "0x" + "99" * 32
    # Receipt has gas = 10000 * 10^9
    rpc.set_receipt(tx_hash, status=1, gas_used=10000, effective_gas_price=10**9)

    peer.send_order_sent(order_id="o1", lease_id=lease_id, tx_hash=tx_hash, worst_case_wei=50000)
    bridge.poll_once()

    # Rust claims gas was 20000 * 10^9 (MISMATCH!)
    peer.send_order_outcome(
        order_id="o1",
        result="success",
        gas_spent_wei=20000 * 10**9,
        tx_hash=tx_hash,
    )
    bridge.poll_once()

    # Lease revoked due to mismatch
    revokes = [m for m in peer.read_msgs() if m["type"] == "revoke_lease"]
    assert len(revokes) == 1
    assert "OUTCOME_MISMATCH" in revokes[0]["reason"]

    # Verify event logged in bridge_events.jsonl
    events = [json.loads(line) for line in bridge.events_path.read_text().splitlines()]
    mismatch_events = [e for e in events if e.get("kind") == "OUTCOME_GAS_MISMATCH"]
    assert len(mismatch_events) == 1

    # Real receipt gas was recorded in governor (not the fake Rust gas)
    assert bridge.gov.state.daily_gas_wei_used == 10000 * 10**9


def test_receipt_timeout_settles_expired_unknown_full_amount(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LIVE_TRADING", "true")
    bridge, peer, clock, rpc = setup_bridge_and_peer(tmp_path)

    peer.send_hello(mode="live", armed=True, state_flock_held=True)
    bridge.poll_once()
    grant = [m for m in peer.read_msgs() if m["type"] == "grant_lease"][0]
    lease_id = grant["lease_id"]

    # Sent order with 70000 worst-case
    tx_hash = "0x" + "40" * 32
    peer.send_order_sent(order_id="o_lost", lease_id=lease_id, tx_hash=tx_hash, worst_case_wei=70000)
    bridge.poll_once()

    # Rust reports outcome, but RPC has NO receipt
    peer.send_order_outcome(order_id="o_lost", result="expired_unknown", gas_spent_wei=0, tx_hash=tx_hash)
    bridge.poll_once()

    # Should be settled as expired_unknown with full reserved gas charged
    assert bridge.gov.state.daily_gas_wei_used == 70000
    assert bridge.gov.state.expired_unknown_count == 1
    assert "o_lost" not in bridge.gov.state.pending_orders


def test_bridge_restart_reconcile_and_exact_match_with_python_engine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("LIVE_TRADING", "true")

    # Setup Gov 1 (Bridge path) and Gov 2 (Direct Python path)
    gov_bridge = make_test_governor(tmp_path / "bridge_gov")
    gov_direct = make_test_governor(tmp_path / "direct_gov")

    # In Gov 1, simulate leftovers before restart
    gov_bridge.reserve("lease:stale_lease_from_crash", 6_000_000_000_000_000)
    gov_bridge.reserve("unsettled_open_1", 200_000_000_000)
    assert "lease:stale_lease_from_crash" in gov_bridge.state.pending_orders

    # 1. Startup reconcile releases stale lease
    bridge, peer, clock, rpc = setup_bridge_and_peer(tmp_path, gov=gov_bridge)
    bridge.startup_reconcile()
    assert "lease:stale_lease_from_crash" not in gov_bridge.state.pending_orders

    # 2. Rust connects with open_orders containing unsettled_open_1
    tx_open = "0x" + "33" * 32
    rpc.set_receipt(tx_open, status=1, gas_used=25000, effective_gas_price=10**9)
    peer.send_hello(
        mode="live",
        armed=True,
        state_flock_held=True,
        open_orders=[{"order_id": "unsettled_open_1", "tx_hash": tx_open, "nonce": 42}],
    )
    bridge.poll_once()

    # Verify unsettled_open_1 was settled during startup
    assert "unsettled_open_1" not in gov_bridge.state.pending_orders
    assert gov_bridge.state.daily_gas_wei_used == 25000 * 10**9

    # 3. Direct python path performs the same:
    pnl_open = -float(Decimal(25000 * 10**9) / Decimal(10**18) * Decimal("2000.0"))
    gov_direct.reserve("unsettled_open_1", 200_000_000_000)
    gov_direct.record_outcome("unsettled_open_1", "success", pnl_open, 25000 * 10**9)

    # 4. Now execute a new order through bridge
    grant = [m for m in peer.read_msgs() if m["type"] == "grant_lease"][0]
    lease_id = grant["lease_id"]

    tx2 = "0x" + "44" * 32
    rpc.set_receipt(tx2, status=1, gas_used=40000, effective_gas_price=10**9)
    peer.send_order_sent(order_id="new_order_2", lease_id=lease_id, tx_hash=tx2, worst_case_wei=100_000_000_000)
    bridge.poll_once()

    peer.send_order_outcome(order_id="new_order_2", result="success", gas_spent_wei=40000 * 10**9, tx_hash=tx2)
    bridge.poll_once()

    # Direct python path executes new_order_2
    pnl_tx2 = -float(Decimal(40000 * 10**9) / Decimal(10**18) * Decimal("2000.0"))
    gov_direct.reserve("new_order_2", 100_000_000_000)
    gov_direct.record_outcome("new_order_2", "success", pnl_tx2, 40000 * 10**9)

    # Clean up bridge lease reservation for fair comparison
    bridge.revoke_lease("CLEAN_TEST_COMPLETION")

    # Verify exact match between Bridge accounting and direct Python engine
    assert gov_bridge.state.orders_total == gov_direct.state.orders_total
    assert gov_bridge.state.daily_gas_wei_used == gov_direct.state.daily_gas_wei_used
    assert gov_bridge.state.daily_loss_usd == gov_direct.state.daily_loss_usd
    assert gov_bridge.state.consecutive_failures == gov_direct.state.consecutive_failures
    assert len(gov_bridge.state.pending_orders) == len(gov_direct.state.pending_orders)


def test_state_flock_not_held_refuses_lease(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LIVE_TRADING", "true")
    bridge, peer, clock, rpc = setup_bridge_and_peer(tmp_path)

    # Rust reports state_flock_held = False
    peer.send_hello(mode="live", armed=True, state_flock_held=False)
    bridge.poll_once()

    # No lease should be granted
    msgs = peer.read_msgs()
    grants = [m for m in msgs if m["type"] == "grant_lease"]
    assert len(grants) == 0
    assert bridge.active_lease is None


def test_nonce_expected_passed_correctly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LIVE_TRADING", "true")
    rpc = FakeRpcClient(nonce=88)
    bridge, peer, clock, _ = setup_bridge_and_peer(tmp_path, rpc=rpc)

    peer.send_hello(
        mode="live",
        armed=True,
        state_flock_held=True,
        address="0x5555555555555555555555555555555555555555",
    )
    bridge.poll_once()

    grants = [m for m in peer.read_msgs() if m["type"] == "grant_lease"]
    assert len(grants) == 1
    assert grants[0]["nonce_expected"] == 88


def test_lease_renewal_refreshes_ttl(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LIVE_TRADING", "true")
    bridge, peer, clock, rpc = setup_bridge_and_peer(tmp_path)

    peer.send_hello(mode="live", armed=True, state_flock_held=True)
    bridge.poll_once()
    grant = [m for m in peer.read_msgs() if m["type"] == "grant_lease"][0]
    lease_id = grant["lease_id"]
    lease_order_id = f"lease:{lease_id}"

    orig_created_at = bridge.gov.state.pending_orders[lease_order_id]["created_at_utc"]

    # Advance clock across 35s while peer stays active (sending lease_ack)
    for _ in range(17):
        clock.advance(2.0)
        peer.send("lease_ack", lease_id=lease_id, orders_left=3, spend_left_wei=1000)
        bridge.poll_once()

    # Heartbeat was sent with lease_ttl_refreshed=True
    hbs = [m for m in peer.read_msgs() if m["type"] == "heartbeat"]
    assert len(hbs) >= 1
    assert any(h.get("lease_ttl_refreshed") is True for h in hbs)

    # Verify Governor created_at_utc was refreshed
    new_created_at = bridge.gov.state.pending_orders[lease_order_id]["created_at_utc"]
    assert new_created_at > orig_created_at


def test_ledger_protection_on_restart_with_unsettled_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """5.a 账本保护：用一份含未结条目（已 register+bind、Governor pending 中）的真实格式 state_dir 启动桥接
    断言账本文件条目与 Governor pending 未被改动（字节级比较），未结条目仍可被随后的 receipt 正常结算。
    """
    monkeypatch.setenv("LIVE_TRADING", "true")
    state_dir = tmp_path / "live_state"
    gov_dir = state_dir / "governor"
    gov_dir.mkdir(parents=True, exist_ok=True)
    gov = make_test_governor(gov_dir)
    executor_addr = "0x" + "ee" * 20

    # 1. 先用真实 ReceiptLedger 预置未结订单（模拟前次运行崩溃现场）
    ledger_dir = state_dir / "ledger"
    ledger_init = ReceiptLedger(
        ledger_dir,
        gov,
        executor_address=executor_addr,
        clock=lambda: 1000.0,
    )
    oid = "ord_unsettled_real_1"
    tx_hash = "0x" + "55" * 32
    nonce = 8
    worst_wei = 100_000_000_000
    worst_usd = 0.2
    ledger_init.register_order(oid, gas_wei_estimate=worst_wei, worst_loss_usd=worst_usd)
    ledger_init.bind_tx(oid, tx_hash, nonce)

    # 验证此时现场状态
    ledger_log = ledger_dir / "receipt_ledger.jsonl"
    assert ledger_log.exists()
    bytes_before = ledger_log.read_bytes()
    pending_before = json.loads(json.dumps(gov.state.pending_orders))
    assert oid in pending_before
    assert len(pending_before) == 1

    # 2. 启动桥接（指向相同真实 state_dir）
    clock = MockClock(1005.0)
    rpc = FakeRpcClient()
    bridge, peer, _, _ = setup_bridge_and_peer(
        tmp_path,
        gov=gov,
        rpc=rpc,
        clock=clock,
        executor_address=executor_addr,
        state_dir=state_dir,
    )
    bridge.startup_reconcile()

    # 断言：账本文件条目与 Governor pending 未被改动（字节级或逐条比较）
    bytes_after_start = ledger_log.read_bytes()
    assert bytes_after_start == bytes_before, "桥接启动不得破坏已有真实账本文件"
    assert gov.state.pending_orders == pending_before, "桥接启动不得篡改 Governor pending_orders"

    # 3. 断言未结条目仍可被随后的 receipt 正常结算
    raw_rcpt = {
        "transactionHash": tx_hash,
        "status": 1,
        "gasUsed": 30000,
        "effectiveGasPrice": 10**9,
        "blockNumber": 10005,
        "logs": [arb_executed_log(realized=5 * 10**16, address=executor_addr, token_quote=WETH_ADDR)],
    }
    rpc.set_raw_receipt(tx_hash, raw_rcpt)

    peer.send_hello(
        mode="live",
        armed=True,
        state_flock_held=True,
        executor=executor_addr,
        open_orders=[{"order_id": oid, "tx_hash": tx_hash}],
    )
    bridge.poll_once()

    # 断言：已成功结算
    assert oid not in gov.state.pending_orders
    assert gov.state.daily_gas_wei_used == 30000 * 10**9
    entry = bridge.ledger.get(oid)
    assert entry is not None
    assert entry["state"] == "settled"
    assert entry["settlement"]["result"] == "success"


def test_production_liverunner_exact_match_3_receipts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """5.b 同构一致性：同一组 3 类 receipt (ArbSkipped, status=0, ArbExecuted 盈利)，
    (i) 用真实 LiveRunner 的 ledger+Governor 走 register_order->bind_tx->settle_order_receipt,
    (ii) 走桥接；
    断言两边 receipt_ledger.jsonl 内容（去掉时间戳字段后）与 Governor 状态逐字段相等，
    且 Governor.record_outcome 每单只被调用一次（spy 计数）。
    """
    monkeypatch.setenv("LIVE_TRADING", "true")

    executor_addr = "0x" + "aa" * 20
    eth_usd = 2000.0

    # 构造 3 类真实形态 receipt:
    # 1. ArbSkipped (status=1, logs 包含 ArbSkipped event)
    tx_skip = "0x" + "11" * 32
    rcpt_skip = {
        "transactionHash": tx_skip,
        "status": 1,
        "gasUsed": 30000,
        "effectiveGasPrice": 10**9,
        "blockNumber": 10001,
        "logs": [arb_skipped_log(guard_index=1, observed=1000, address=executor_addr)],
    }

    # 2. status=0 回滚 (status=0, logs=[])
    tx_revert = "0x" + "22" * 32
    rcpt_revert = {
        "transactionHash": tx_revert,
        "status": 0,
        "gasUsed": 21000,
        "effectiveGasPrice": 10**9,
        "blockNumber": 10002,
        "logs": [],
    }

    # 3. ArbExecuted 成功且有利润 (status=1, logs 包含 ArbExecuted event, realizedProfit = 0.05 WETH = 100 USD)
    tx_exec = "0x" + "33" * 32
    rcpt_exec = {
        "transactionHash": tx_exec,
        "status": 1,
        "gasUsed": 40000,
        "effectiveGasPrice": 10**9,
        "blockNumber": 10003,
        "logs": [arb_executed_log(realized=5 * 10**16, address=executor_addr, token_quote=WETH_ADDR)],
    }

    orders = [
        ("ord_1_skip", tx_skip, 1, 100_000_000_000, "skipped_onchain", rcpt_skip),
        ("ord_2_revert", tx_revert, 2, 100_000_000_000, "revert", rcpt_revert),
        ("ord_3_exec", tx_exec, 3, 100_000_000_000, "success", rcpt_exec),
    ]

    # -------------------------------------------------------------
    # (a) 现网 LiveRunner 结算与 Governor 记账路径
    # -------------------------------------------------------------
    path_runner = tmp_path / "live_runner"
    (path_runner / "gov").mkdir(parents=True, exist_ok=True)
    gov_runner = make_test_governor(path_runner / "gov")
    runner_record_calls: List[str] = []
    orig_record_runner = gov_runner.record_outcome
    def spy_record_runner(order_id: str, *args: Any, **kwargs: Any) -> None:
        runner_record_calls.append(order_id)
        return orig_record_runner(order_id, *args, **kwargs)
    gov_runner.record_outcome = spy_record_runner  # type: ignore[assignment]

    ledger_runner = ReceiptLedger(
        path_runner / "ledger",
        gov_runner,
        executor_address=executor_addr,
        executor_version="v2",
    )
    journal_runner = path_runner / "runner_orders.jsonl"
    journal_runner.parent.mkdir(parents=True, exist_ok=True)

    for oid, txh, nonce, worst_wei, expected_res, raw_rcpt in orders:
        worst_usd = worst_wei / 1e18 * float(eth_usd)
        # 现网发单前在 ledger 登记
        ledger_runner.register_order(oid, gas_wei_estimate=worst_wei, worst_loss_usd=worst_usd, target_block=1000)
        ledger_runner.bind_tx(oid, txh, nonce)
        # 真实调用 live_runner.settle_order_receipt
        sr = settle_order_receipt(ledger_runner, raw_rcpt, eth_usd=eth_usd)
        # 现网记账函数写入 journal (live_runner.py:3549)
        with open(journal_runner, "a", encoding="utf-8") as f:
            rec = {
                "order_id": oid,
                "outcome": "settled",
                "result": sr.result,
                "gas_wei": sr.gas_wei,
                "gross_usd": sr.gross_usd,
                "pnl_usd": sr.pnl_usd,
            }
            f.write(json.dumps(rec, separators=(",", ":")) + "\n")

    # -------------------------------------------------------------
    # (b) 桥接路径
    # -------------------------------------------------------------
    path_bridge = tmp_path / "bridge"
    (path_bridge / "gov").mkdir(parents=True, exist_ok=True)
    gov_bridge = make_test_governor(path_bridge / "gov")
    bridge_record_calls: List[str] = []
    orig_record_bridge = gov_bridge.record_outcome
    def spy_record_bridge(order_id: str, *args: Any, **kwargs: Any) -> None:
        bridge_record_calls.append(order_id)
        return orig_record_bridge(order_id, *args, **kwargs)
    gov_bridge.record_outcome = spy_record_bridge  # type: ignore[assignment]

    bridge, peer, clock, rpc = setup_bridge_and_peer(
        path_bridge,
        gov=gov_bridge,
        executor_address=executor_addr,
        state_dir=path_bridge,
    )
    bridge.startup_reconcile()

    # 握手带有 executor 地址
    peer.send_hello(
        mode="live",
        armed=True,
        state_flock_held=True,
        executor=executor_addr,
        open_orders=[],
    )
    bridge.poll_once()

    grants = [m for m in peer.read_msgs() if m["type"] == "grant_lease"]
    assert len(grants) == 1
    lease_id = grants[0]["lease_id"]

    for oid, txh, nonce, worst_wei, expected_res, raw_rcpt in orders:
        rpc.set_raw_receipt(txh, raw_rcpt)
        peer.send_order_sent(
            order_id=oid,
            lease_id=lease_id,
            tx_hash=txh,
            nonce=nonce,
            worst_case_wei=worst_wei,
        )
        bridge.poll_once()

        # Rust 上报 outcome
        peer.send_order_outcome(
            order_id=oid,
            result=expected_res,
            gas_spent_wei=raw_rcpt["gasUsed"] * raw_rcpt["effectiveGasPrice"],
            tx_hash=txh,
        )
        bridge.poll_once()

        acks = [m for m in peer.read_msgs() if m["type"] == "outcome_ack"]
        assert len(acks) > 0
        assert acks[-1]["order_id"] == oid

    # 释放 lease 预留以做等价比较
    bridge.revoke_lease("TEST_COMPLETE")

    # -------------------------------------------------------------
    # 断言逐字段相等
    # -------------------------------------------------------------
    # 1. Governor.record_outcome 每单只被调用一次 (spy 计数)
    expected_order_ids = [o[0] for o in orders]
    assert runner_record_calls == expected_order_ids
    assert bridge_record_calls == expected_order_ids, f"桥接 record_outcome 调用异常: {bridge_record_calls}"

    # 2. receipt_ledger.jsonl 内容（去掉时间戳字段后）逐字段相等
    clean_ledger_runner = _clean_ledger_records(path_runner / "ledger" / "receipt_ledger.jsonl")
    clean_ledger_bridge = _clean_ledger_records(path_bridge / "ledger" / "receipt_ledger.jsonl")
    assert len(clean_ledger_runner) == len(clean_ledger_bridge) == 9  # 3 orders * (register + bind_tx + settle)
    assert clean_ledger_runner == clean_ledger_bridge, "两边 receipt_ledger.jsonl 内容去时间戳后必须逐字段相等"

    # 3. runner_orders 的 settled 记录 (result, gas_wei, gross_usd, pnl_usd)
    recs_runner = [r for r in load_jsonl(journal_runner) if r.get("outcome") == "settled"]
    recs_bridge = [r for r in load_jsonl(bridge.journal_path) if r.get("outcome") == "settled"]
    assert len(recs_runner) == len(recs_bridge) == 3

    for r_run, r_bri in zip(recs_runner, recs_bridge):
        assert r_bri["order_id"] == r_run["order_id"]
        assert r_bri["result"] == r_run["result"]
        assert r_bri["gas_wei"] == r_run["gas_wei"]
        assert pytest.approx(r_bri["gross_usd"], abs=1e-6) == r_run["gross_usd"]
        assert pytest.approx(r_bri["pnl_usd"], abs=1e-6) == r_run["pnl_usd"]

    # 4. Governor 状态 (orders_total, daily_gas_wei_used, daily_loss_usd, consecutive_failures, pending_orders)
    assert gov_bridge.state.orders_total == gov_runner.state.orders_total
    assert gov_bridge.state.daily_gas_wei_used == gov_runner.state.daily_gas_wei_used
    assert pytest.approx(gov_bridge.state.daily_loss_usd, abs=1e-6) == gov_runner.state.daily_loss_usd
    assert pytest.approx(gov_bridge.state.cumulative_loss_from_baseline_usd, abs=1e-6) == gov_runner.state.cumulative_loss_from_baseline_usd
    assert gov_bridge.state.consecutive_failures == gov_runner.state.consecutive_failures
    assert gov_bridge.state.pending_orders == gov_runner.state.pending_orders


def test_timeout_path_isomorphic_exact_match(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """5.c 超时路径两边一致：
    (i) LiveRunner 端走 register_order -> bind_tx -> settle_expired_unknown,
    (ii) 桥接端走 order_sent -> 无 receipt 超时 -> settle_expired_unknown；
    断言两边 receipt_ledger.jsonl 内容（去时间戳后）与 Governor 状态逐字段相等，
    且 Governor.record_outcome 每单只被调用一次。
    """
    monkeypatch.setenv("LIVE_TRADING", "true")
    executor_addr = "0x" + "cc" * 20
    eth_usd = 2000.0
    oid = "ord_timeout_1"
    tx_hash = "0x" + "99" * 32
    nonce = 20
    worst_wei = 80_000_000_000

    # -------------------------------------------------------------
    # (a) LiveRunner 超时路径
    # -------------------------------------------------------------
    path_runner = tmp_path / "timeout_runner"
    gov_runner = make_test_governor(path_runner / "gov")
    runner_calls: List[str] = []
    orig_rec_runner = gov_runner.record_outcome
    def spy_runner(order_id: str, *a: Any, **kw: Any) -> None:
        runner_calls.append(order_id)
        return orig_rec_runner(order_id, *a, **kw)
    gov_runner.record_outcome = spy_runner  # type: ignore[assignment]

    ledger_runner = ReceiptLedger(
        path_runner / "ledger",
        gov_runner,
        executor_address=executor_addr,
    )
    worst_usd = worst_wei / 1e18 * float(eth_usd)
    ledger_runner.register_order(oid, gas_wei_estimate=worst_wei, worst_loss_usd=worst_usd, target_block=1000)
    ledger_runner.bind_tx(oid, tx_hash, nonce)
    sr_runner = ledger_runner.settle_expired_unknown(oid)
    assert sr_runner.result == "expired_unknown"

    # -------------------------------------------------------------
    # (b) 桥接超时路径
    # -------------------------------------------------------------
    path_bridge = tmp_path / "timeout_bridge"
    gov_bridge = make_test_governor(path_bridge / "gov")
    bridge_calls: List[str] = []
    orig_rec_bridge = gov_bridge.record_outcome
    def spy_bridge(order_id: str, *a: Any, **kw: Any) -> None:
        bridge_calls.append(order_id)
        return orig_rec_bridge(order_id, *a, **kw)
    gov_bridge.record_outcome = spy_bridge  # type: ignore[assignment]

    bridge, peer, _, rpc = setup_bridge_and_peer(
        path_bridge,
        gov=gov_bridge,
        executor_address=executor_addr,
        state_dir=path_bridge,
    )
    bridge.startup_reconcile()
    peer.send_hello(mode="live", armed=True, state_flock_held=True, executor=executor_addr, open_orders=[])
    bridge.poll_once()

    grants = [m for m in peer.read_msgs() if m["type"] == "grant_lease"]
    assert len(grants) == 1
    lease_id = grants[0]["lease_id"]

    # 1. sent
    peer.send_order_sent(
        order_id=oid,
        lease_id=lease_id,
        tx_hash=tx_hash,
        nonce=nonce,
        worst_case_wei=worst_wei,
    )
    bridge.poll_once()

    # 2. outcome, RPC 无 receipt (None)
    peer.send_order_outcome(
        order_id=oid,
        result="expired_unknown",
        gas_spent_wei=0,
        tx_hash=tx_hash,
    )
    bridge.poll_once()

    acks = [m for m in peer.read_msgs() if m["type"] == "outcome_ack"]
    assert len(acks) == 1
    assert acks[0]["order_id"] == oid

    bridge.revoke_lease("TEST_COMPLETE")

    # -------------------------------------------------------------
    # 断言同构相等
    # -------------------------------------------------------------
    assert runner_calls == [oid]
    assert bridge_calls == [oid], f"桥接超时 record_outcome 次数异常: {bridge_calls}"

    clean_runner = _clean_ledger_records(path_runner / "ledger" / "receipt_ledger.jsonl")
    clean_bridge = _clean_ledger_records(path_bridge / "ledger" / "receipt_ledger.jsonl")
    assert clean_runner == clean_bridge, "超时路径两边 receipt_ledger.jsonl 内容去时间戳后必须完全一致"

    assert gov_bridge.state.orders_total == gov_runner.state.orders_total
    assert gov_bridge.state.daily_gas_wei_used == gov_runner.state.daily_gas_wei_used == worst_wei
    assert gov_bridge.state.expired_unknown_count == gov_runner.state.expired_unknown_count == 1
    assert gov_bridge.state.pending_orders == gov_runner.state.pending_orders


def test_order_outcome_without_tx_hash_backtracks_sent_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """When order_outcome omits tx_hash, bridge backtracks tx_hash from sent records."""
    monkeypatch.setenv("LIVE_TRADING", "true")
    bridge, peer, clock, rpc = setup_bridge_and_peer(tmp_path)

    peer.send_hello(mode="live", armed=True, state_flock_held=True)
    bridge.poll_once()
    grant = [m for m in peer.read_msgs() if m["type"] == "grant_lease"][0]
    lease_id = grant["lease_id"]

    tx_hash = "0x" + "77" * 32
    rpc.set_receipt(tx_hash, status=1, gas_used=25000, effective_gas_price=10**9)

    # 1. order_sent 附带 tx_hash
    peer.send_order_sent(
        order_id="o_backtrack",
        lease_id=lease_id,
        tx_hash=tx_hash,
        nonce=15,
        worst_case_wei=60000,
    )
    bridge.poll_once()

    # 2. order_outcome 故意不传 tx_hash (None) -> 在 v0.3 属于协议违规
    peer.send_order_outcome(
        order_id="o_backtrack",
        result="success",
        gas_spent_wei=25000 * 10**9,
        tx_hash=None,
    )
    bridge.poll_once()

    # 3. 桥接判定协议违规，revoke + halted，保留回溯仅用于日志
    assert bridge.halted is True
    assert bridge.halt_reason == "PROTOCOL_VIOLATION_OUTCOME_MISSING_TX_HASH"
    assert bridge.active_lease is None

    revokes = [m for m in peer.read_msgs() if m["type"] == "revoke_lease"]
    assert len(revokes) == 1
    assert "PROTOCOL_VIOLATION_OUTCOME_MISSING_TX_HASH" in revokes[0]["reason"]

    # 确认回溯的 sent tx_hash 记录在事件中
    events = [json.loads(line) for line in bridge.events_path.read_text().splitlines() if line]
    violation_events = [e for e in events if e.get("kind") == "PROTOCOL_VIOLATION_OUTCOME_MISSING_TX_HASH"]
    assert len(violation_events) == 1
    assert violation_events[0]["backtracked_tx_hash"] == tx_hash


def test_missing_receipt_with_valid_tx_hash_fails_closed_expired_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """When tx_hash is valid but receipt is not found on RPC, bridge settles expired_unknown."""
    monkeypatch.setenv("LIVE_TRADING", "true")
    bridge, peer, clock, rpc = setup_bridge_and_peer(tmp_path)

    peer.send_hello(mode="live", armed=True, state_flock_held=True)
    bridge.poll_once()
    grant = [m for m in peer.read_msgs() if m["type"] == "grant_lease"][0]
    lease_id = grant["lease_id"]

    tx_hash = "0x" + "88" * 32
    # 1. order_sent 附带 tx_hash
    peer.send_order_sent(
        order_id="o_notx",
        lease_id=lease_id,
        tx_hash=tx_hash,
        nonce=16,
        worst_case_wei=80000,
    )
    bridge.poll_once()

    # 2. order_outcome 附带相同 tx_hash，但 RPC 上无 receipt
    peer.send_order_outcome(
        order_id="o_notx",
        result="success",
        gas_spent_wei=20000,
        tx_hash=tx_hash,
    )
    bridge.poll_once()

    # 3. 查不到回执: 立即 revoke lease 并按 expired_unknown 全额记账
    revokes = [m for m in peer.read_msgs() if m["type"] == "revoke_lease"]
    assert len(revokes) == 1
    assert "MISSING_RECEIPT_OR_TX_HASH" in revokes[0]["reason"]
    assert bridge.gov.state.daily_gas_wei_used == 80000
    assert bridge.gov.state.expired_unknown_count == 1
    assert "o_notx" not in bridge.gov.state.pending_orders


def test_order_sent_missing_or_invalid_nonce_revokes_halts_and_prevents_zero_binding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Protocol violation: missing/non-int nonce in order_sent must revoke lease, halt, and never write nonce 0."""
    monkeypatch.setenv("LIVE_TRADING", "true")
    bridge, peer, clock, rpc = setup_bridge_and_peer(tmp_path)

    peer.send_hello(mode="live", armed=True, state_flock_held=True)
    bridge.poll_once()
    grant = [m for m in peer.read_msgs() if m["type"] == "grant_lease"][0]
    lease_id = grant["lease_id"]

    # Send order_sent with missing nonce
    tx_hash = "0x" + "aa" * 32
    # Bypass FakeRustPeer default nonce by sending raw message
    peer.send(
        "order_sent",
        order_id="bad_nonce_order",
        lease_id=lease_id,
        tx_hash=tx_hash,
        worst_case_wei=200_000_000_000,
        quote_block=1000,
        nonce=None,  # Missing nonce
    )
    bridge.poll_once()

    # 1. Lease must be revoked and bridge must enter halted state
    assert bridge.halted is True
    assert bridge.halt_reason == "PROTOCOL_VIOLATION_MISSING_NONCE"
    assert bridge.active_lease is None

    revokes = [m for m in peer.read_msgs() if m["type"] == "revoke_lease"]
    assert len(revokes) == 1
    assert "PROTOCOL_VIOLATION_MISSING_NONCE" in revokes[0]["reason"]

    # 2. Bridge must NOT write to ledger or Governor with nonce 0
    assert bridge.ledger.get("bad_nonce_order") is None
    assert "bad_nonce_order" not in bridge.gov.state.pending_orders

    # 3. Subsequent lease grant must be refused
    assert bridge.maybe_grant_lease() is None

    # 4. Check bridge_events.jsonl contains halted and violation events
    events = [json.loads(line) for line in bridge.events_path.read_text().splitlines() if line]
    violation_events = [e for e in events if e.get("kind") == "PROTOCOL_VIOLATION_MISSING_NONCE"]
    halt_events = [e for e in events if e.get("kind") == "BRIDGE_HALTED"]
    assert len(violation_events) == 1
    assert len(halt_events) == 1


def test_startup_unknown_open_order_conservative_cap_and_alert(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Unknown open_order must register with conservative cap (not 50000 wei) and emit alert event; missing config rejects startup."""
    monkeypatch.setenv("LIVE_TRADING", "true")
    cap_spend_wei = 2_000_000_000_000_000  # 2e15
    cap_gas_wei = 1_500_000_000_000_000    # 1.5e15
    gov = make_test_governor(tmp_path / "gov", max_gas_wei_per_trade=cap_gas_wei)
    rpc = FakeRpcClient(nonce=10)

    s_bridge, s_peer = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    cfg = BridgeConfig(
        ctl_sock=tmp_path / "ctl.sock",
        out_dir=tmp_path / "out",
        state_dir=tmp_path,
        grant_leases=True,
        max_spend_wei=cap_spend_wei,
        max_gas_wei_per_order=cap_gas_wei,
    )
    bridge = HotpathBridge(cfg, gov, rpc, clock=MockClock())
    bridge.attach_socket(s_bridge)
    peer = FakeRustPeer(s_peer)

    # Unknown open order
    tx_unk = "0x" + "bb" * 32
    rpc.set_receipt(tx_unk, status=1, gas_used=30000, effective_gas_price=10**9)
    peer.send_hello(
        mode="live",
        armed=True,
        state_flock_held=True,
        open_orders=[{"order_id": "unknown_ord_1", "tx_hash": tx_unk, "nonce": 12}],
    )
    bridge.poll_once()

    # Entry must have been registered with conservative cap = max(1.5e15, 2e15) = 2e15 (NOT 50000)
    entry = bridge.ledger.get("unknown_ord_1")
    assert entry is not None
    assert entry["reservation"]["gas_wei_estimate"] == max(cap_spend_wei, cap_gas_wei)
    assert entry["reservation"]["gas_wei_estimate"] != 50000

    # OPEN_ORDER_UNKNOWN_TO_LEDGER event must be logged
    events = [json.loads(line) for line in bridge.events_path.read_text().splitlines() if line]
    unknown_events = [e for e in events if e.get("kind") == "OPEN_ORDER_UNKNOWN_TO_LEDGER"]
    assert len(unknown_events) == 1
    assert unknown_events[0]["order_id"] == "unknown_ord_1"

    # Test missing max_spend_wei rejects startup on unknown order
    s_b2, s_p2 = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    cfg_bad = BridgeConfig(
        ctl_sock=tmp_path / "ctl2.sock",
        out_dir=tmp_path / "out2",
        state_dir=tmp_path / "state2",
        grant_leases=True,
        max_spend_wei=None,  # Missing
    )
    gov2 = make_test_governor(tmp_path / "gov2")
    bridge2 = HotpathBridge(cfg_bad, gov2, rpc, clock=MockClock())
    bridge2.attach_socket(s_b2)
    peer2 = FakeRustPeer(s_p2)
    peer2.send_hello(
        mode="live",
        armed=True,
        state_flock_held=True,
    )
    with pytest.raises(RuntimeError, match="max_spend_wei missing from bridge config"):
        bridge2.reconcile_open_orders([{"order_id": "unk_no_cap", "tx_hash": tx_unk, "nonce": 13}])
    assert bridge2.halted is True
    assert bridge2.maybe_grant_lease() is None


def test_startup_bind_tx_conflict_halts_and_refuses_lease(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """bind_tx error during startup reconcile must log error, halt, and not issue lease."""
    monkeypatch.setenv("LIVE_TRADING", "true")
    bridge, peer, clock, rpc = setup_bridge_and_peer(tmp_path)

    # 1. Pre-register and bind an existing order with tx_conflicting
    tx_conflict = "0x" + "cc" * 32
    bridge.ledger.register_order("existing_ord", gas_wei_estimate=100000, worst_loss_usd=0.1)
    bridge.ledger.bind_tx("existing_ord", tx_conflict, nonce=50)

    # 2. Rust hello reports a new open_order attempting to bind the same tx_conflict
    peer.send_hello(
        mode="live",
        armed=True,
        state_flock_held=True,
        open_orders=[{"order_id": "conflicting_open_ord", "tx_hash": tx_conflict, "nonce": 50}],
    )
    bridge.poll_once()

    # 3. Must enter halted state and not issue lease
    assert bridge.halted is True
    assert "BIND_TX_FAILED" in (bridge.halt_reason or "")
    assert bridge.maybe_grant_lease() is None

    msgs = peer.read_msgs()
    grants = [m for m in msgs if m["type"] == "grant_lease"]
    assert len(grants) == 0

    events = [json.loads(line) for line in bridge.events_path.read_text().splitlines() if line]
    bind_err_events = [e for e in events if e.get("kind") == "STARTUP_BIND_TX_ERROR"]
    assert len(bind_err_events) == 1
    assert bind_err_events[0]["order_id"] == "conflicting_open_ord"


# ==============================================================================
# CTL INTERFACE v0.3 TESTS
# ==============================================================================

def test_v03_outcome_matching_tx_hash_and_deltas_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """v0.3 normal outcome: valid tx_hash matching order_sent and matching token_deltas."""
    monkeypatch.setenv("LIVE_TRADING", "true")
    executor = "0x2222222222222222222222222222222222222222"
    bridge, peer, clock, rpc = setup_bridge_and_peer(tmp_path, executor_address=executor)

    peer.send_hello(mode="live", armed=True, state_flock_held=True, version="0.3", executor=executor)
    bridge.poll_once()
    grant = [m for m in peer.read_msgs() if m["type"] == "grant_lease"][0]
    lease_id = grant["lease_id"]

    tx_hash = "0x" + "33" * 32
    token_addr = "0x" + "44" * 20
    # Set receipt with ArbExecuted profit of 1500 units of token_addr
    log = arb_executed_log(1500, address=executor, token_quote=token_addr)
    rpc.set_receipt(tx_hash, status=1, gas_used=30000, effective_gas_price=10**9, logs=[log])

    peer.send_order_sent(
        order_id="v03_norm_1",
        lease_id=lease_id,
        tx_hash=tx_hash,
        nonce=20,
        worst_case_wei=100000,
    )
    bridge.poll_once()

    # Outcome with matching tx_hash and matching token_deltas
    peer.send_order_outcome(
        order_id="v03_norm_1",
        result="success",
        gas_spent_wei=30000 * 10**9,
        tx_hash=tx_hash,
        token_deltas=[{"token": token_addr, "holder": executor, "amount": "1500"}],
    )
    bridge.poll_once()

    acks = [m for m in peer.read_msgs() if m["type"] == "outcome_ack"]
    assert len(acks) == 1
    assert acks[0]["order_id"] == "v03_norm_1"
    assert acks[0]["governor_ok"] is True
    assert bridge.halted is False
    assert bridge.active_lease is not None


def test_v03_outcome_tx_hash_mismatch_halts_and_revokes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """v0.3 violation: outcome tx_hash differs from order_sent tx_hash -> protocol violation halt."""
    monkeypatch.setenv("LIVE_TRADING", "true")
    bridge, peer, clock, rpc = setup_bridge_and_peer(tmp_path)

    peer.send_hello(mode="live", armed=True, state_flock_held=True, version="0.3")
    bridge.poll_once()
    grant = [m for m in peer.read_msgs() if m["type"] == "grant_lease"][0]
    lease_id = grant["lease_id"]

    tx1 = "0x" + "11" * 32
    tx2 = "0x" + "22" * 32
    rpc.set_receipt(tx1, status=1, gas_used=20000, effective_gas_price=10**9)

    peer.send_order_sent(order_id="v03_mis_1", lease_id=lease_id, tx_hash=tx1, nonce=21, worst_case_wei=50000)
    bridge.poll_once()

    # Outcome reports tx2 instead of tx1 -> mismatch violation!
    peer.send_order_outcome(
        order_id="v03_mis_1",
        result="success",
        gas_spent_wei=20000 * 10**9,
        tx_hash=tx2,
    )
    bridge.poll_once()

    assert bridge.halted is True
    assert bridge.halt_reason == "PROTOCOL_VIOLATION_OUTCOME_TX_HASH_MISMATCH"
    assert bridge.active_lease is None

    revokes = [m for m in peer.read_msgs() if m["type"] == "revoke_lease"]
    assert len(revokes) == 1
    assert "PROTOCOL_VIOLATION_OUTCOME_TX_HASH_MISMATCH" in revokes[0]["reason"]

    events = [json.loads(line) for line in bridge.events_path.read_text().splitlines() if line]
    violation_events = [e for e in events if e.get("kind") == "PROTOCOL_VIOLATION_OUTCOME_TX_HASH_MISMATCH"]
    assert len(violation_events) == 1
    assert violation_events[0]["received_tx_hash"] == tx2
    assert violation_events[0]["expected_tx_hash"] == tx1


def test_v03_heartbeat_idle_lease_ack_maintains_liveness_and_accepts_null(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """v0.3 Rust heartbeat: periodic lease_ack (including lease_id=null) refreshes last_rx_from_rust and prevents timeout."""
    monkeypatch.setenv("LIVE_TRADING", "true")
    bridge, peer, clock, rpc = setup_bridge_and_peer(tmp_path)

    peer.send_hello(mode="live", armed=True, state_flock_held=True, version="0.3")
    bridge.poll_once()
    assert bridge.active_lease is not None

    # Advance clock 1s at a time, sending lease_ack(lease_id=None) each time (Rust idle heartbeat)
    for _ in range(5):
        clock.advance(1.0)
        peer.send("lease_ack", lease_id=None, orders_left=0, spend_left_wei=0)
        bridge.poll_once()

    # Total elapsed 5s > 3s timeout threshold, but active because idle lease_ack kept it alive
    assert bridge.rust_silent is False
    assert bridge.active_lease is not None
    assert bridge.halted is False


def test_v03_rust_silence_3s_revokes_and_does_not_auto_recover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """v0.3 Rust silence: >3s without messages revokes lease and stops leasing; subsequent non-hello message does not auto-recover lease."""
    monkeypatch.setenv("LIVE_TRADING", "true")
    bridge, peer, clock, rpc = setup_bridge_and_peer(tmp_path)

    peer.send_hello(mode="live", armed=True, state_flock_held=True, version="0.3")
    bridge.poll_once()
    grant = [m for m in peer.read_msgs() if m["type"] == "grant_lease"][0]
    lease_id = grant["lease_id"]

    # Rust goes silent for 3.5s
    clock.advance(3.5)
    bridge.poll_once()

    # 1. Lease revoked with RUST_SILENT event
    assert bridge.rust_silent is True
    assert bridge.active_lease is None
    revokes = [m for m in peer.read_msgs() if m["type"] == "revoke_lease"]
    assert len(revokes) == 1
    assert "RUST_SILENT" in revokes[0]["reason"]

    events = [json.loads(line) for line in bridge.events_path.read_text().splitlines() if line]
    silent_events = [e for e in events if e.get("kind") == "RUST_SILENT"]
    assert len(silent_events) == 1

    # 2. Rust sends lease_ack -> last_rx_from_rust refreshed, but bridge does NOT auto-grant lease
    clock.advance(0.5)
    peer.send("lease_ack", lease_id=None, orders_left=0, spend_left_wei=0)
    bridge.poll_once()

    assert bridge.rust_silent is True
    assert bridge.active_lease is None
    assert bridge.maybe_grant_lease() is None

    # 3. Rust re-handshakes with hello -> reconciles and grants new lease
    peer.send_hello(mode="live", armed=True, state_flock_held=True, version="0.3")
    bridge.poll_once()

    assert bridge.rust_silent is False
    assert bridge.active_lease is not None
    new_grants = [m for m in peer.read_msgs() if m["type"] == "grant_lease"]
    assert len(new_grants) == 1


def test_v03_token_deltas_bad_holder_halts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """v0.3 token_deltas: holder != configured executor_address -> protocol violation halt."""
    monkeypatch.setenv("LIVE_TRADING", "true")
    executor = "0x2222222222222222222222222222222222222222"
    bridge, peer, clock, rpc = setup_bridge_and_peer(tmp_path, executor_address=executor)

    peer.send_hello(mode="live", armed=True, state_flock_held=True, version="0.3", executor=executor)
    bridge.poll_once()
    grant = [m for m in peer.read_msgs() if m["type"] == "grant_lease"][0]
    lease_id = grant["lease_id"]

    tx_hash = "0x" + "55" * 32
    rpc.set_receipt(tx_hash, status=1, gas_used=20000, effective_gas_price=10**9)

    peer.send_order_sent(order_id="bad_holder_ord", lease_id=lease_id, tx_hash=tx_hash, nonce=25, worst_case_wei=50000)
    bridge.poll_once()

    # Wrong holder address reported by Rust
    wrong_holder = "0x" + "99" * 20
    peer.send_order_outcome(
        order_id="bad_holder_ord",
        result="success",
        gas_spent_wei=20000 * 10**9,
        tx_hash=tx_hash,
        token_deltas=[{"token": "0x" + "11" * 20, "holder": wrong_holder, "amount": "100"}],
    )
    bridge.poll_once()

    assert bridge.halted is True
    assert "PROTOCOL_VIOLATION_TOKEN_DELTAS" in (bridge.halt_reason or "")
    assert bridge.active_lease is None

    events = [json.loads(line) for line in bridge.events_path.read_text().splitlines() if line]
    violation_events = [e for e in events if e.get("kind") == "PROTOCOL_VIOLATION_TOKEN_DELTAS_STRUCTURE"]
    assert len(violation_events) == 1
    assert "HOLDER_MISMATCH" in violation_events[0]["reason"]


def test_v03_token_deltas_invalid_structure_halts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """v0.3 token_deltas: non-list, non-decimal amount, or invalid hex -> protocol violation halt."""
    monkeypatch.setenv("LIVE_TRADING", "true")
    executor = "0x2222222222222222222222222222222222222222"
    bridge, peer, clock, rpc = setup_bridge_and_peer(tmp_path, executor_address=executor)

    peer.send_hello(mode="live", armed=True, state_flock_held=True, version="0.3", executor=executor)
    bridge.poll_once()
    grant = [m for m in peer.read_msgs() if m["type"] == "grant_lease"][0]
    lease_id = grant["lease_id"]

    tx_hash = "0x" + "66" * 32
    rpc.set_receipt(tx_hash, status=1, gas_used=20000, effective_gas_price=10**9)

    peer.send_order_sent(order_id="bad_struct_ord", lease_id=lease_id, tx_hash=tx_hash, nonce=26, worst_case_wei=50000)
    bridge.poll_once()

    # Hex amount "0x100" instead of decimal string "-100" or "256"
    peer.send_order_outcome(
        order_id="bad_struct_ord",
        result="success",
        gas_spent_wei=20000 * 10**9,
        tx_hash=tx_hash,
        token_deltas=[{"token": "0x" + "11" * 20, "holder": executor, "amount": "0x100"}],
    )
    bridge.poll_once()

    assert bridge.halted is True
    assert "PROTOCOL_VIOLATION_TOKEN_DELTAS" in (bridge.halt_reason or "")
    assert bridge.active_lease is None


def test_v03_token_deltas_mismatch_with_receipt_revokes_and_alerts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """v0.3 token_deltas: valid structure but amounts differ from receipt -> revoke lease + OUTCOME_DELTAS_MISMATCH alert."""
    monkeypatch.setenv("LIVE_TRADING", "true")
    executor = "0x2222222222222222222222222222222222222222"
    bridge, peer, clock, rpc = setup_bridge_and_peer(tmp_path, executor_address=executor)

    peer.send_hello(mode="live", armed=True, state_flock_held=True, version="0.3", executor=executor)
    bridge.poll_once()
    grant = [m for m in peer.read_msgs() if m["type"] == "grant_lease"][0]
    lease_id = grant["lease_id"]

    tx_hash = "0x" + "77" * 32
    token_addr = "0x" + "44" * 20
    # Receipt shows profit of 1000
    log = arb_executed_log(1000, address=executor, token_quote=token_addr)
    rpc.set_receipt(tx_hash, status=1, gas_used=30000, effective_gas_price=10**9, logs=[log])

    peer.send_order_sent(order_id="ord_delta_mis", lease_id=lease_id, tx_hash=tx_hash, nonce=27, worst_case_wei=60000)
    bridge.poll_once()

    # Rust falsely reports profit of 2000 -> mismatch with receipt!
    peer.send_order_outcome(
        order_id="ord_delta_mis",
        result="success",
        gas_spent_wei=30000 * 10**9,
        tx_hash=tx_hash,
        token_deltas=[{"token": token_addr, "holder": executor, "amount": "2000"}],
    )
    bridge.poll_once()

    # Not halted, but revoked with OUTCOME_DELTAS_MISMATCH event
    assert bridge.halted is False
    revokes = [m for m in peer.read_msgs() if m["type"] == "revoke_lease"]
    assert len(revokes) == 1
    assert "OUTCOME_MISMATCH_WITH_RECEIPT" in revokes[0]["reason"]

    events = [json.loads(line) for line in bridge.events_path.read_text().splitlines() if line]
    mismatch_events = [e for e in events if e.get("kind") == "OUTCOME_DELTAS_MISMATCH"]
    assert len(mismatch_events) == 1
    assert mismatch_events[0]["rust_deltas"] == {token_addr.lower(): 2000}
    assert mismatch_events[0]["receipt_deltas"] == {token_addr.lower(): 1000}


def test_v03_hello_version_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """v0.3 hello version check fail-closed: missing, 0.4, 1.0 halt with ALERT; unknown ext does not halt."""
    monkeypatch.setenv("LIVE_TRADING", "true")

    # Case 1: version is '0.4' -> ALERT HELLO_REJECTED_VERSION + halt, lease refused
    bridge1, peer1, _, _ = setup_bridge_and_peer(tmp_path / "t1")
    peer1.send_hello(mode="live", armed=True, state_flock_held=True, version="0.4")
    bridge1.poll_once()

    assert bridge1.active_lease is None
    assert bridge1.halted is True
    assert "HELLO_UNSUPPORTED_VERSION" in (bridge1.halt_reason or "")
    grants1 = [m for m in peer1.read_msgs() if m["type"] == "grant_lease"]
    assert len(grants1) == 0
    events1 = load_jsonl(bridge1.events_path)
    reject_events = [e for e in events1 if e.get("alert") == "HELLO_REJECTED_VERSION"]
    assert len(reject_events) == 1
    assert reject_events[0]["version"] == "0.4"

    # Case 2: version is omitted (None) -> ALERT HELLO_REJECTED_VERSION + halt, lease refused
    bridge2, peer2, _, _ = setup_bridge_and_peer(tmp_path / "t2")
    peer2.send_hello(mode="live", armed=True, state_flock_held=True, version=None)
    bridge2.poll_once()

    assert bridge2.active_lease is None
    assert bridge2.halted is True
    assert "HELLO_UNSUPPORTED_VERSION" in (bridge2.halt_reason or "")
    grants2 = [m for m in peer2.read_msgs() if m["type"] == "grant_lease"]
    assert len(grants2) == 0
    events2 = load_jsonl(bridge2.events_path)
    reject_events2 = [e for e in events2 if e.get("alert") == "HELLO_REJECTED_VERSION"]
    assert len(reject_events2) == 1
    assert reject_events2[0]["version"] is None

    # Case 3: version is '1.0' -> ALERT HELLO_REJECTED_VERSION + halt, lease refused
    bridge3, peer3, _, _ = setup_bridge_and_peer(tmp_path / "t3")
    peer3.send_hello(mode="live", armed=True, state_flock_held=True, version="1.0")
    bridge3.poll_once()

    assert bridge3.active_lease is None
    assert bridge3.halted is True
    assert "HELLO_UNSUPPORTED_VERSION" in (bridge3.halt_reason or "")

    # Case 4: unknown ext -> HELLO_UNKNOWN_EXT logged, does NOT halt, lease granted
    bridge4, peer4, _, _ = setup_bridge_and_peer(tmp_path / "t4")
    peer4.send(
        "hello",
        instance_id="rh-test-ext",
        version="0.3",
        mode="live",
        address="0x1111111111111111111111111111111111111111",
        executor="0x2222222222222222222222222222222222222222",
        state_flock_held=True,
        armed=True,
        local_nonce=10,
        open_orders=[],
        ext=["unknown_feature_xyz"],
    )
    bridge4.poll_once()

    assert bridge4.halted is False
    assert bridge4.active_lease is not None
    events4 = load_jsonl(bridge4.events_path)
    unknown_ext_events = [e for e in events4 if e.get("kind") == "HELLO_UNKNOWN_EXT"]
    assert len(unknown_ext_events) == 1
    assert unknown_ext_events[0]["ext"] == "unknown_feature_xyz"


# ==============================================================================
# MOCK-LIVE TESTS
# ==============================================================================


def test_mock_live_preflight_forbidden_paths(tmp_path: Path):
    """Test mock-live preflight fails closed when paths are under /home/ubuntu/rh (including symlinks)."""
    # 1. --state-dir under /home/ubuntu/rh
    cfg = BridgeConfig(
        ctl_sock=tmp_path / "ctl.sock",
        out_dir=tmp_path / "out",
        state_dir=Path("/home/ubuntu/rh/state"),
        accept_mock_live=True,
        read_rpc_url="http://127.0.0.1:8545",
    )
    with pytest.raises(SystemExit) as exc:
        HotpathBridge(cfg, make_test_governor(tmp_path))
    assert exc.value.code != 0

    # 2. --out-dir under /home/ubuntu/rh
    cfg = BridgeConfig(
        ctl_sock=tmp_path / "ctl.sock",
        out_dir=Path("/home/ubuntu/rh/logs"),
        state_dir=tmp_path / "state",
        accept_mock_live=True,
        read_rpc_url="http://127.0.0.1:8545",
    )
    with pytest.raises(SystemExit) as exc:
        HotpathBridge(cfg, make_test_governor(tmp_path))
    assert exc.value.code != 0

    # 3. --ctl-sock under /home/ubuntu/rh
    cfg = BridgeConfig(
        ctl_sock=Path("/home/ubuntu/rh/run/ctl.sock"),
        out_dir=tmp_path / "out",
        state_dir=tmp_path / "state",
        accept_mock_live=True,
        read_rpc_url="http://127.0.0.1:8545",
    )
    with pytest.raises(SystemExit) as exc:
        HotpathBridge(cfg, make_test_governor(tmp_path))
    assert exc.value.code != 0

    # 4. Governor state_file under /home/ubuntu/rh
    gov = make_test_governor(tmp_path, state_file=Path("/home/ubuntu/rh/gov_state.json"))
    cfg = BridgeConfig(
        ctl_sock=tmp_path / "ctl.sock",
        out_dir=tmp_path / "out",
        state_dir=tmp_path / "state",
        accept_mock_live=True,
        read_rpc_url="http://127.0.0.1:8545",
    )
    with pytest.raises(SystemExit) as exc:
        HotpathBridge(cfg, gov)
    assert exc.value.code != 0

    # 5. Governor audit_log_path under /home/ubuntu/rh
    gov = make_test_governor(tmp_path, audit_log_path=Path("/home/ubuntu/rh/gov_audit.jsonl"))
    with pytest.raises(SystemExit) as exc:
        HotpathBridge(cfg, gov)
    assert exc.value.code != 0

    # 6. Governor kill_switch_file under /home/ubuntu/rh
    gov = make_test_governor(tmp_path, kill_switch_file=Path("/home/ubuntu/rh/LIVE_STOP"))
    with pytest.raises(SystemExit) as exc:
        HotpathBridge(cfg, gov)
    assert exc.value.code != 0

    # 7. Symlink escape check: ctl.sock symlink points into /home/ubuntu/rh
    symlink_sock = tmp_path / "escape.sock"
    try:
        import os
        os.symlink("/home/ubuntu/rh/run/ctl.sock", symlink_sock)
        cfg_symlink = BridgeConfig(
            ctl_sock=symlink_sock,
            out_dir=tmp_path / "out",
            state_dir=tmp_path / "state",
            accept_mock_live=True,
            read_rpc_url="http://127.0.0.1:8545",
        )
        with pytest.raises(SystemExit) as exc:
            HotpathBridge(cfg_symlink, make_test_governor(tmp_path))
        assert exc.value.code != 0
    finally:
        if symlink_sock.is_symlink() or symlink_sock.exists():
            symlink_sock.unlink()


def test_mock_live_preflight_limits_file(tmp_path: Path):
    """Test mock-live preflight rejects limits file under /home/ubuntu/rh/secrets/."""
    # Negative 1: direct secrets path
    cfg = BridgeConfig(
        ctl_sock=tmp_path / "ctl.sock",
        out_dir=tmp_path / "out",
        state_dir=tmp_path / "state",
        limits_file=Path("/home/ubuntu/rh/secrets/live_limits.approved.toml"),
        accept_mock_live=True,
        read_rpc_url="http://127.0.0.1:8545",
    )
    with pytest.raises(SystemExit) as exc:
        HotpathBridge(cfg, make_test_governor(tmp_path))
    assert exc.value.code != 0

    # Negative 2: symlink pointing into secrets
    symlink_limits = tmp_path / "symlink_limits.toml"
    try:
        import os
        os.symlink("/home/ubuntu/rh/secrets/live_limits.approved.toml", symlink_limits)
        cfg_symlink = BridgeConfig(
            ctl_sock=tmp_path / "ctl.sock",
            out_dir=tmp_path / "out",
            state_dir=tmp_path / "state",
            limits_file=symlink_limits,
            accept_mock_live=True,
            read_rpc_url="http://127.0.0.1:8545",
        )
        with pytest.raises(SystemExit) as exc:
            HotpathBridge(cfg_symlink, make_test_governor(tmp_path))
        assert exc.value.code != 0
    finally:
        if symlink_limits.is_symlink() or symlink_limits.exists():
            symlink_limits.unlink()


def test_mock_live_preflight_rpc_url(tmp_path: Path):
    """Test mock-live preflight enforces loopback-only RPC URL."""
    # Negative 1: external IP
    cfg1 = BridgeConfig(
        ctl_sock=tmp_path / "ctl.sock",
        out_dir=tmp_path / "out",
        state_dir=tmp_path / "state",
        accept_mock_live=True,
        read_rpc_url="http://192.168.1.1:8545",
    )
    with pytest.raises(SystemExit) as exc:
        HotpathBridge(cfg1, make_test_governor(tmp_path))
    assert exc.value.code != 0

    # Negative 2: public node domain
    cfg2 = BridgeConfig(
        ctl_sock=tmp_path / "ctl.sock",
        out_dir=tmp_path / "out",
        state_dir=tmp_path / "state",
        accept_mock_live=True,
        read_rpc_url="https://arbitrum-one.publicnode.com",
    )
    with pytest.raises(SystemExit) as exc:
        HotpathBridge(cfg2, make_test_governor(tmp_path))
    assert exc.value.code != 0

    # Negative 3: None RPC URL
    cfg3 = BridgeConfig(
        ctl_sock=tmp_path / "ctl.sock",
        out_dir=tmp_path / "out",
        state_dir=tmp_path / "state",
        accept_mock_live=True,
        read_rpc_url=None,
    )
    with pytest.raises(SystemExit) as exc:
        HotpathBridge(cfg3, make_test_governor(tmp_path))
    assert exc.value.code != 0

    # Positive 1: 127.0.0.1
    cfg_ok1 = BridgeConfig(
        ctl_sock=tmp_path / "ctl.sock",
        out_dir=tmp_path / "out_ok1",
        state_dir=tmp_path / "state_ok1",
        accept_mock_live=True,
        read_rpc_url="http://127.0.0.1:8545",
    )
    b1 = HotpathBridge(cfg_ok1, make_test_governor(tmp_path / "gov_ok1"))
    assert b1 is not None

    # Positive 2: localhost
    cfg_ok2 = BridgeConfig(
        ctl_sock=tmp_path / "ctl.sock",
        out_dir=tmp_path / "out_ok2",
        state_dir=tmp_path / "state_ok2",
        accept_mock_live=True,
        read_rpc_url="http://localhost:8545",
    )
    b2 = HotpathBridge(cfg_ok2, make_test_governor(tmp_path / "gov_ok2"))
    assert b2 is not None


def test_mock_live_banner_and_event_logged(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    """Test mock-live test mode prints banner and logs MOCK_LIVE_ENABLED event."""
    bridge, peer, clock, rpc = setup_bridge_and_peer(
        tmp_path,
        accept_mock_live=True,
        read_rpc_url="http://127.0.0.1:8545",
    )
    captured = capsys.readouterr()
    assert "MOCK-LIVE TEST MODE (loopback only)" in captured.out or "MOCK-LIVE TEST MODE (loopback only)" in captured.err

    events = [json.loads(line) for line in bridge.events_path.read_text().splitlines() if line]
    mock_events = [e for e in events if e.get("kind") == "MOCK_LIVE_ENABLED"]
    assert len(mock_events) == 1


def test_mode_and_switch_matrix_4_quadrants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Test the 4 quadrants of (accept_mock_live, mode) matrix."""
    monkeypatch.setenv("LIVE_TRADING", "true")

    # Q1: accept_mock_live=False, mode="live" -> GRANTED
    b1, p1, _, _ = setup_bridge_and_peer(tmp_path / "q1", accept_mock_live=False)
    p1.send_hello(mode="live", armed=True, state_flock_held=True, local_nonce=10)
    b1.poll_once()
    assert b1.active_lease is not None
    assert len([m for m in p1.read_msgs() if m["type"] == "grant_lease"]) == 1

    # Q2: accept_mock_live=False, mode="mock-live" -> REFUSED with reason=mock_live_not_accepted
    b2, p2, _, _ = setup_bridge_and_peer(tmp_path / "q2", accept_mock_live=False)
    p2.send_hello(mode="mock-live", armed=True, state_flock_held=True, local_nonce=10)
    b2.poll_once()
    assert b2.active_lease is None
    assert len([m for m in p2.read_msgs() if m["type"] == "grant_lease"]) == 0
    ev2 = [json.loads(line) for line in b2.events_path.read_text().splitlines() if line]
    lease_refused = [e for e in ev2 if e.get("kind") == "LEASE_NOT_GRANTED"]
    assert len(lease_refused) >= 1
    assert lease_refused[-1]["reason"] == "mock_live_not_accepted"

    # Q3: accept_mock_live=True, mode="mock-live" -> GRANTED
    b3, p3, _, _ = setup_bridge_and_peer(tmp_path / "q3", accept_mock_live=True)
    p3.send_hello(mode="mock-live", armed=True, state_flock_held=True, local_nonce=10)
    b3.poll_once()
    assert b3.active_lease is not None
    assert len([m for m in p3.read_msgs() if m["type"] == "grant_lease"]) == 1

    # Q4: accept_mock_live=True, mode="live" -> REFUSED (prevent connecting real rust)
    b4, p4, _, _ = setup_bridge_and_peer(tmp_path / "q4", accept_mock_live=True)
    p4.send_hello(mode="live", armed=True, state_flock_held=True, local_nonce=10)
    b4.poll_once()
    assert b4.active_lease is None
    assert len([m for m in p4.read_msgs() if m["type"] == "grant_lease"]) == 0
    ev4 = [json.loads(line) for line in b4.events_path.read_text().splitlines() if line]
    lease_refused4 = [e for e in ev4 if e.get("kind") == "LEASE_NOT_GRANTED"]
    assert len(lease_refused4) >= 1
    assert "live_mode_rejected_in_mock_live" in lease_refused4[-1]["reason"]


def test_mock_live_full_lifecycle_grant_sent_outcome_ack(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Test full grant->sent->outcome->ack lifecycle with fake peer in mock-live mode."""
    monkeypatch.setenv("LIVE_TRADING", "true")
    bridge, peer, clock, rpc = setup_bridge_and_peer(
        tmp_path,
        accept_mock_live=True,
        read_rpc_url="http://127.0.0.1:8545",
    )

    # 1. Hello from fake Rust peer in mock-live mode
    peer.send_hello(mode="mock-live", armed=True, state_flock_held=True, local_nonce=77)
    bridge.poll_once()

    # 2. Bridge issues grant_lease
    grants = [m for m in peer.read_msgs() if m["type"] == "grant_lease"]
    assert len(grants) == 1
    grant = grants[0]
    lease_id = grant["lease_id"]
    assert grant["nonce_expected"] == 42
    assert bridge.active_lease is not None

    # 3. Rust sends order_sent
    tx_hash = "0x" + "bb" * 32
    rpc.set_receipt(tx_hash, status=1, gas_used=50000, effective_gas_price=10**9)
    peer.send_order_sent(
        order_id="mock_ord_1",
        lease_id=lease_id,
        tx_hash=tx_hash,
        nonce=42,
        worst_case_wei=200_000_000_000_000,
    )
    bridge.poll_once()
    assert bridge.in_flight_order_id == "mock_ord_1"

    # 4. Rust sends order_outcome
    peer.send_order_outcome(
        order_id="mock_ord_1",
        result="success",
        gas_spent_wei=50000 * 10**9,
        tx_hash=tx_hash,
    )
    bridge.poll_once()

    # 5. Bridge verifies receipt and responds with outcome_ack
    assert bridge.in_flight_order_id is None
    acks = [m for m in peer.read_msgs() if m["type"] == "outcome_ack"]
    assert len(acks) == 1
    assert acks[0]["order_id"] == "mock_ord_1"
    assert acks[0]["governor_ok"] is True


def test_peer_disconnect_after_outcome_ack_clean_exit_no_write_and_releases_lease(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("LIVE_TRADING", "true")
    bridge, peer, clock, rpc = setup_bridge_and_peer(tmp_path)

    # 1. Hello from Rust
    peer.send_hello(mode="live", armed=True, state_flock_held=True, local_nonce=42)
    bridge.poll_once()

    # 2. Grant lease
    msgs = peer.read_msgs()
    grants = [m for m in msgs if m["type"] == "grant_lease"]
    assert len(grants) == 1
    lease_id = grants[0]["lease_id"]
    assert f"lease:{lease_id}" in bridge.gov.state.pending_orders
    assert bridge.active_lease is not None

    # 3. Order sent
    tx_hash = "0x" + "c1" * 32
    rpc.set_receipt(tx_hash, status=1, gas_used=50000, effective_gas_price=10**9)
    peer.send_order_sent(
        order_id="ord_ack_then_close",
        lease_id=lease_id,
        tx_hash=tx_hash,
        worst_case_wei=200_000_000_000_000,
    )
    bridge.poll_once()

    # 4. Order outcome
    peer.send_order_outcome(
        order_id="ord_ack_then_close",
        result="success",
        gas_spent_wei=50000 * 10**9,
        tx_hash=tx_hash,
    )
    bridge.poll_once()

    # 5. Outcome ack received by peer
    acks = [m for m in peer.read_msgs() if m["type"] == "outcome_ack"]
    assert len(acks) == 1
    assert acks[0]["order_id"] == "ord_ack_then_close"

    # Fake peer closes socket after outcome_ack
    peer.sock.close()

    # Bridge polls socket -> detects connection closed
    bridge.poll_once()

    # Invariants verification:
    # (a) No recursion error occurred
    # (b) Disconnected state set
    assert bridge.disconnected is True
    assert bridge.halted is True
    assert bridge.halt_reason == "CONNECTION_CLOSED"
    assert bridge.active_lease is None
    # (c) Lease reservation in Governor released
    assert f"lease:{lease_id}" not in bridge.gov.state.pending_orders

    # (d) Zero writes after disconnect
    bridge.send_msg("heartbeat")
    bridge.revoke_lease("post_disconnect_test")
    events = load_jsonl(bridge.events_path)
    kinds = [e.get("kind") for e in events]
    assert "CONNECTION_CLOSED" in kinds
    assert "LEASE_REVOKED" in kinds
    assert "BRIDGE_HALTED" in kinds

    # (e) Non-zero exit code on clean exit
    exit_code = bridge.run()
    assert exit_code == 1


def test_disconnected_send_msg_suppresses_socket_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("LIVE_TRADING", "true")
    bridge, peer, clock, rpc = setup_bridge_and_peer(tmp_path)

    # Use a mock connection to verify sendall invocations
    mock_conn = MagicMock()
    bridge._conn = mock_conn

    # Mark as disconnected
    bridge.disconnected = True

    # Attempt to send message
    msg = bridge.send_msg("heartbeat", test=True)
    assert msg["type"] == "heartbeat"
    # When disconnected, must not write to socket at all (KILLS M27)
    assert mock_conn.sendall.call_count == 0


def test_halt_idempotency_and_no_recursion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("LIVE_TRADING", "true")
    bridge, peer, clock, rpc = setup_bridge_and_peer(tmp_path)

    # Initial state
    assert bridge.halted is False
    assert bridge.halt_reason is None

    # First halt
    bridge.halt("first_reason")
    assert bridge.halted is True
    assert bridge.halt_reason == "first_reason"

    # Second and third halt calls must be completely no-op (idempotent, KILLS M28)
    bridge.halt("second_reason")
    bridge.halt("third_reason")

    assert bridge.halt_reason == "first_reason"

    # Check events: BRIDGE_HALTED must be emitted exactly once
    events = load_jsonl(bridge.events_path)
    halt_events = [e for e in events if e.get("kind") == "BRIDGE_HALTED"]
    assert len(halt_events) == 1
    assert halt_events[0]["reason"] == "first_reason"


def test_lease_alert_in_ledger_does_not_halt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("LIVE_TRADING", "true")
    bridge, peer, clock, rpc = setup_bridge_and_peer(tmp_path)

    # Hello and grant lease -> Governor will have lease:lease-1
    peer.send_hello(mode="live", armed=True, state_flock_held=True, local_nonce=10)
    bridge.poll_once()

    msgs = peer.read_msgs()
    grants = [m for m in msgs if m["type"] == "grant_lease"]
    assert len(grants) == 1
    lease_id = grants[0]["lease_id"]
    assert f"lease:{lease_id}" in bridge.gov.state.pending_orders

    # Now ledger syncs with Governor (e.g. during settlement or manual sync)
    report = bridge.ledger.sync_with_governor()

    # Verify that ledger reported lease:* as unknown_to_ledger and committed alert
    assert f"lease:{lease_id}" in report["governor_pending_unknown_to_ledger"]
    lease_alerts = [
        a for a in bridge.ledger.alerts
        if a.get("kind") == "GOVERNOR_PENDING_NOT_IN_LEDGER" and str(a.get("order_id", "")).startswith("lease:")
    ]
    assert len(lease_alerts) >= 1

    # Bridge filters out lease:* alerts
    unexpected = bridge.get_unexpected_ledger_alerts()
    assert len(unexpected) == 0

    # Bridge MUST NOT be halted because of lease:* alert
    assert bridge.halted is False
    assert bridge.is_governor_ok() is True


def test_heartbeat_omits_lease_id_when_no_active_lease(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """F2: CTL_INTERFACE_v0.3 heartbeat: omit lease_id when no active lease to avoid Rust get_string null rejection."""
    monkeypatch.setenv("LIVE_TRADING", "true")
    bridge, peer, clock, rpc = setup_bridge_and_peer(tmp_path)

    # Before hello: no active lease. Advance clock to trigger heartbeat
    assert bridge.active_lease is None
    clock.advance(1.5)
    bridge.poll_once()

    msgs = peer.read_msgs()
    hbs = [m for m in msgs if m["type"] == "heartbeat"]
    assert len(hbs) >= 1
    hb = hbs[0]
    # lease_id must be omitted (not present as key, and definitely not null)
    assert "lease_id" not in hb

    # Now send hello and grant lease
    peer.send_hello(mode="live", armed=True, state_flock_held=True, local_nonce=10)
    bridge.poll_once()
    assert bridge.active_lease is not None
    active_id = bridge.active_lease["lease_id"]

    # Trigger heartbeat with active lease
    clock.advance(1.5)
    bridge.poll_once()
    msgs2 = peer.read_msgs()
    hbs2 = [m for m in msgs2 if m["type"] == "heartbeat"]
    assert len(hbs2) >= 1
    hb2 = hbs2[-1]
    assert "lease_id" in hb2
    assert hb2["lease_id"] == active_id


def test_drain_on_halt_with_receipt_arrived(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LIVE_TRADING", "true")
    bridge, peer, clock, rpc = setup_bridge_and_peer(tmp_path)

    # 1. Hello and grant lease
    peer.send_hello(mode="live", armed=True, state_flock_held=True, local_nonce=10)
    bridge.poll_once()
    assert bridge.active_lease is not None
    lease_id = bridge.active_lease["lease_id"]

    # 2. Rust sends order_sent
    oid = "drain_ord_1"
    tx_hash = "0x" + "aa" * 32
    nonce = 10
    worst_wei = 100_000_000_000
    peer.send(
        "order_sent",
        order_id=oid,
        lease_id=lease_id,
        nonce=nonce,
        tx_hash=tx_hash,
        worst_case_wei=worst_wei,
        quote_block=1000,
        head_block_at_send=1000,
        journal_seq=1,
        t_int_ns=123,
    )
    bridge.poll_once()
    assert oid in bridge.gov.state.pending_orders
    assert bridge.ledger.get(oid)["state"] == "submitted"

    # 3. Rust sends halted message
    peer.send("halted", reason="critical_error")
    bridge.poll_once()
    assert bridge.halted is True
    assert bridge.draining is True
    assert bridge.active_lease is None

    # Order is still unsettled
    assert oid in bridge.gov.state.pending_orders

    # 4. Receipt arrives during drain
    rcpt = {
        "transactionHash": tx_hash,
        "status": 1,
        "gasUsed": 40000,
        "effectiveGasPrice": 10**9,
        "blockNumber": 1001,
        "logs": [],
    }
    rpc.set_raw_receipt(tx_hash, rcpt)

    # Poll once: order is drained and settled
    bridge.poll_once()
    assert bridge.draining is False
    assert oid not in bridge.gov.state.pending_orders
    assert bridge.ledger.get(oid)["state"] == "settled"
    assert bridge.gov.state.daily_gas_wei_used == 40000 * 10**9

    # Verify run() returns exit code 1
    exit_code = bridge.run()
    assert exit_code == 1


def test_drain_timeout_settles_expired_unknown_and_alerts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LIVE_TRADING", "true")
    bridge, peer, clock, rpc = setup_bridge_and_peer(tmp_path)
    bridge.cfg.drain_timeout_s = 60.0

    # 1. Hello and grant lease
    peer.send_hello(mode="live", armed=True, state_flock_held=True, local_nonce=10)
    bridge.poll_once()
    lease_id = bridge.active_lease["lease_id"]

    # 2. Rust sends order_sent
    oid = "drain_ord_timeout"
    tx_hash = "0x" + "bb" * 32
    nonce = 10
    worst_wei = 100_000_000_000
    peer.send(
        "order_sent",
        order_id=oid,
        lease_id=lease_id,
        nonce=nonce,
        tx_hash=tx_hash,
        worst_case_wei=worst_wei,
        quote_block=1000,
        head_block_at_send=1000,
        journal_seq=1,
        t_int_ns=123,
    )
    bridge.poll_once()

    # 3. Halt
    bridge.halt("manual_emergency_halt")
    assert bridge.draining is True
    assert oid in bridge.gov.state.pending_orders

    # Advance clock past drain_timeout_s without receipt
    clock.advance(65.0)
    bridge.poll_once()

    assert bridge.draining is False
    assert oid not in bridge.gov.state.pending_orders
    entry = bridge.ledger.get(oid)
    assert entry["state"] == "settled"
    assert entry["settlement"]["result"] == "expired_unknown"
    # Full worst-case gas booked in Governor
    assert bridge.gov.state.daily_gas_wei_used == worst_wei

    # Alert event recorded
    events = load_jsonl(bridge.events_path)
    timeout_alerts = [e for e in events if e.get("alert") == "DRAIN_TIMEOUT_EXPIRED_UNKNOWN" or e.get("kind") == "DRAIN_TIMEOUT_EXPIRED_UNKNOWN"]
    assert len(timeout_alerts) >= 1
    assert timeout_alerts[0]["order_id"] == oid


def test_drain_unbroadcast_intent_preserves_reservation_and_alerts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LIVE_TRADING", "true")
    bridge, peer, clock, rpc = setup_bridge_and_peer(tmp_path)

    # Register an intent directly in ledger without tx_hash (unbroadcast intent)
    oid = "intent_without_tx"
    worst_wei = 50_000_000_000
    worst_usd = 0.1
    bridge.ledger.register_order(oid, gas_wei_estimate=worst_wei, worst_loss_usd=worst_usd)
    assert oid in bridge.gov.state.pending_orders

    # Trigger halt
    bridge.halt("pre_broadcast_failure")

    # Invariant: Governor reservation MUST be preserved, not released, not cleared!
    assert oid in bridge.gov.state.pending_orders
    assert bridge.gov.state.pending_orders[oid]["gas_wei_estimate"] == worst_wei
    assert bridge.ledger.get(oid)["state"] != "settled"

    # Alert recorded
    events = load_jsonl(bridge.events_path)
    unbroadcast_alerts = [e for e in events if e.get("alert") == "DRAIN_UNBROADCAST_INTENT_UNKNOWN" or e.get("kind") == "DRAIN_UNBROADCAST_INTENT_UNKNOWN"]
    assert len(unbroadcast_alerts) >= 1
    assert unbroadcast_alerts[0]["order_id"] == oid


def test_drain_on_connection_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LIVE_TRADING", "true")
    bridge, peer, clock, rpc = setup_bridge_and_peer(tmp_path)

    peer.send_hello(mode="live", armed=True, state_flock_held=True, local_nonce=10)
    bridge.poll_once()
    lease_id = bridge.active_lease["lease_id"]

    oid = "conn_closed_ord"
    tx_hash = "0x" + "cc" * 32
    peer.send(
        "order_sent",
        order_id=oid,
        lease_id=lease_id,
        nonce=10,
        tx_hash=tx_hash,
        worst_case_wei=60000,
        quote_block=1000,
        head_block_at_send=1000,
        journal_seq=1,
        t_int_ns=123,
    )
    bridge.poll_once()
    assert oid in bridge.gov.state.pending_orders

    # Peer closes socket
    peer.sock.close()
    bridge.poll_once()

    assert bridge.disconnected is True
    assert bridge.halted is True
    assert bridge.draining is True

    # Receipt arrives
    rcpt = {
        "transactionHash": tx_hash,
        "status": 1,
        "gasUsed": 21000,
        "effectiveGasPrice": 10**9,
        "blockNumber": 1002,
        "logs": [],
    }
    rpc.set_raw_receipt(tx_hash, rcpt)

    bridge.poll_once()
    assert bridge.draining is False
    assert oid not in bridge.gov.state.pending_orders
    assert bridge.ledger.get(oid)["state"] == "settled"
    assert bridge.gov.state.daily_gas_wei_used == 21000 * 10**9


def test_startup_reconcile_independent_of_empty_rust_hello(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LIVE_TRADING", "true")
    state_dir = tmp_path / "recon_state"
    gov_dir = state_dir / "governor"
    gov_dir.mkdir(parents=True, exist_ok=True)
    gov = make_test_governor(gov_dir)
    executor_addr = "0x" + "ee" * 20

    # 1. Preset unsettled order in ledger and Governor
    ledger_dir = state_dir / "ledger"
    ledger_init = ReceiptLedger(
        ledger_dir,
        gov,
        executor_address=executor_addr,
        clock=lambda: 1000.0,
    )
    oid = "ord_restart_independent_1"
    tx_hash = "0x" + "dd" * 32
    nonce = 8
    worst_wei = 100_000_000_000
    worst_usd = 0.2
    ledger_init.register_order(oid, gas_wei_estimate=worst_wei, worst_loss_usd=worst_usd)
    ledger_init.bind_tx(oid, tx_hash, nonce)

    # Receipt is available on RPC before bridge starts
    rpc = FakeRpcClient()
    rcpt = {
        "transactionHash": tx_hash,
        "status": 1,
        "gasUsed": 25000,
        "effectiveGasPrice": 10**9,
        "blockNumber": 1005,
        "logs": [],
    }
    rpc.set_raw_receipt(tx_hash, rcpt)

    # 2. Start bridge with this state_dir
    clock = MockClock(1005.0)
    bridge, peer, _, _ = setup_bridge_and_peer(
        tmp_path,
        gov=gov,
        rpc=rpc,
        clock=clock,
        executor_address=executor_addr,
        state_dir=state_dir,
    )

    # startup_reconcile independently settles it without Rust hello
    bridge.startup_reconcile()

    assert oid not in gov.state.pending_orders
    assert bridge.ledger.get(oid)["state"] == "settled"
    assert gov.state.daily_gas_wei_used == 25000 * 10**9

    # 3. Rust sends hello with EMPTY open_orders
    peer.send_hello(
        mode="live",
        armed=True,
        state_flock_held=True,
        executor=executor_addr,
        open_orders=[],
        local_nonce=9,
    )
    bridge.poll_once()

    # Mismatch check: independently settled oid does NOT emit ledger_extra (de-noised)
    events = load_jsonl(bridge.events_path)
    mismatches = [e for e in events if e.get("kind") == "RECONCILE_MISMATCH"]
    assert not any(m.get("side") == "ledger_extra" and m.get("order_id") == oid for m in mismatches)

    # Now lease can be granted because order is already settled
    assert bridge.active_lease is not None


def test_drain_ignores_rust_messages_and_refuses_lease(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LIVE_TRADING", "true")
    bridge, peer, clock, rpc = setup_bridge_and_peer(tmp_path)

    # 1. Complete hello so bridge has live keys satisfied and is eligible for leases
    bridge.startup_reconciled = True
    peer.send_hello(mode="live", armed=True, state_flock_held=True, local_nonce=10)
    bridge.poll_once()
    assert bridge.active_lease is not None
    # Drain initial grant_lease from peer message queue
    peer.read_msgs()

    # Clear active_lease so maybe_grant_lease would otherwise issue a new lease
    bridge.active_lease = None

    # Preset an in-flight order with tx_hash so drain stays active awaiting receipt
    oid = "drain_gate_ord"
    tx_hash = "0x" + "ff" * 32
    bridge.ledger.register_order(oid, gas_wei_estimate=50000, worst_loss_usd=0.1)
    bridge.ledger.bind_tx(oid, tx_hash, 1)

    # Put bridge into drain state (with halted=False)
    bridge.enter_drain("testing_drain_gate")
    assert bridge.draining is True
    assert bridge.halted is False

    # Attempt to call maybe_grant_lease directly: MUST return None because draining=True (KILLS M30)
    assert bridge.maybe_grant_lease() is None

    # Rust sends messages during drain
    peer.send("lease_ack", lease_id="fake_lease", orders_left=3, spend_left_wei=1000)
    bridge.poll_once()

    # Must NOT grant lease!
    assert bridge.active_lease is None
    msgs = peer.read_msgs()
    grants = [m for m in msgs if m["type"] == "grant_lease"]
    assert len(grants) == 0

    # Events show messages were ignored in drain
    events = load_jsonl(bridge.events_path)
    ignored = [e for e in events if e.get("kind") == "DRAIN_RUST_MSG_IGNORED"]
    assert len(ignored) >= 1


def test_startup_reconcile_receipt_none_waits_and_refuses_lease_then_settles_and_grants(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("LIVE_TRADING", "true")
    state_dir = tmp_path / "recon_none_state"
    gov_dir = state_dir / "governor"
    gov_dir.mkdir(parents=True, exist_ok=True)
    gov = make_test_governor(gov_dir)
    executor_addr = "0x" + "ee" * 20

    # 1. Preset unsettled order in ledger and Governor
    ledger_dir = state_dir / "ledger"
    ledger_init = ReceiptLedger(ledger_dir, gov, executor_address=executor_addr, clock=lambda: 1000.0)
    oid = "ord_unsettled_wait_receipt"
    tx_hash = "0x" + "a1" * 32
    nonce = 15
    worst_wei = 100_000_000_000
    worst_usd = 0.2
    ledger_init.register_order(oid, gas_wei_estimate=worst_wei, worst_loss_usd=worst_usd)
    ledger_init.bind_tx(oid, tx_hash, nonce)

    # RPC returns None for receipt initially
    rpc = FakeRpcClient(nonce=16)

    bridge, peer, clock, _ = setup_bridge_and_peer(
        tmp_path,
        gov=gov,
        rpc=rpc,
        clock=MockClock(1000.0),
        executor_address=executor_addr,
        state_dir=state_dir,
    )

    # 2. Rust connects and sends hello
    peer.send_hello(mode="live", armed=True, state_flock_held=True, executor=executor_addr, local_nonce=16)
    bridge.poll_once()

    # Invariant: startup_reconciled remains False, active_lease is None, no grant_lease sent
    assert bridge.startup_reconciled is False
    assert bridge.active_lease is None
    assert oid in gov.state.pending_orders
    assert gov.state.daily_gas_wei_used == 0
    msgs = peer.read_msgs()
    assert [m for m in msgs if m["type"] == "grant_lease"] == []

    # 3. Receipt arrives on chain
    rpc.set_receipt(tx_hash, status=1, gas_used=30000, effective_gas_price=10**9)
    bridge.poll_once()

    # Now settled! Order removed from pending, exact gas billed to daily_gas_wei_used, lease granted
    assert bridge.startup_reconciled is True
    assert oid not in gov.state.pending_orders
    assert bridge.ledger.get(oid)["state"] == "settled"
    assert gov.state.daily_gas_wei_used == 30000 * 10**9  # 3e13 wei constant
    msgs2 = peer.read_msgs()
    grants = [m for m in msgs2 if m["type"] == "grant_lease"]
    assert len(grants) == 1
    assert bridge.active_lease is not None


def test_startup_reconcile_timeout_final_poll_settles_expired_unknown_and_grants(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("LIVE_TRADING", "true")
    state_dir = tmp_path / "recon_timeout_state"
    gov_dir = state_dir / "governor"
    gov_dir.mkdir(parents=True, exist_ok=True)
    gov = make_test_governor(gov_dir)
    executor_addr = "0x" + "ee" * 20

    ledger_dir = state_dir / "ledger"
    ledger_init = ReceiptLedger(ledger_dir, gov, executor_address=executor_addr, clock=lambda: 1000.0)
    oid = "ord_unsettled_timeout"
    tx_hash = "0x" + "b2" * 32
    nonce = 20
    worst_wei = 100_000_000_000
    worst_usd = 0.2
    ledger_init.register_order(oid, gas_wei_estimate=worst_wei, worst_loss_usd=worst_usd)
    ledger_init.bind_tx(oid, tx_hash, nonce)

    rpc = FakeRpcClient(nonce=21)
    clock = MockClock(1000.0)

    bridge, peer, _, _ = setup_bridge_and_peer(
        tmp_path,
        gov=gov,
        rpc=rpc,
        clock=clock,
        executor_address=executor_addr,
        state_dir=state_dir,
    )

    peer.send_hello(mode="live", armed=True, state_flock_held=True, executor=executor_addr, local_nonce=21)
    bridge.poll_once()

    assert bridge.startup_reconciled is False
    assert bridge.active_lease is None
    assert oid in gov.state.pending_orders
    assert gov.state.daily_gas_wei_used == 0

    # Advance clock beyond default startup_reconcile_timeout_s (120s)
    clock.advance(125.0)
    # Peer keeps heartbeat active
    peer.send("lease_ack", lease_id=None, orders_left=0, spend_left_wei=0)
    bridge.poll_once()

    # Must do final poll (still None), settle as expired_unknown for full worst amount, emit ALERT
    assert bridge.startup_reconciled is True
    assert oid not in gov.state.pending_orders
    assert bridge.ledger.get(oid)["state"] == "settled"
    assert gov.state.daily_gas_wei_used == 100_000_000_000  # full worst wei constant
    events = load_jsonl(bridge.events_path)
    timeout_alerts = [e for e in events if e.get("kind") == "ALERT" and e.get("alert") == "STARTUP_RECONCILE_TIMEOUT_EXPIRED_UNKNOWN"]
    assert len(timeout_alerts) == 1
    assert timeout_alerts[0]["order_id"] == oid
    assert timeout_alerts[0]["tx_hash"] == tx_hash

    # Lease granted after timeout settlement completes
    assert bridge.active_lease is not None
    msgs = peer.read_msgs()
    grants = [m for m in msgs if m["type"] == "grant_lease"]
    assert len(grants) == 1


def test_startup_reconcile_no_rpc_with_unsettled_halts_refuses_lease(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("LIVE_TRADING", "true")
    state_dir = tmp_path / "recon_no_rpc_state"
    gov_dir = state_dir / "governor"
    gov_dir.mkdir(parents=True, exist_ok=True)
    gov = make_test_governor(gov_dir)
    executor_addr = "0x" + "ee" * 20

    ledger_dir = state_dir / "ledger"
    ledger_init = ReceiptLedger(ledger_dir, gov, executor_address=executor_addr, clock=lambda: 1000.0)
    oid = "ord_no_rpc"
    tx_hash = "0x" + "c3" * 32
    ledger_init.register_order(oid, gas_wei_estimate=50000, worst_loss_usd=0.1)
    ledger_init.bind_tx(oid, tx_hash, 5)

    bridge, peer, _, _ = setup_bridge_and_peer(
        tmp_path,
        gov=gov,
        rpc=None,  # No RPC client!
        executor_address=executor_addr,
        state_dir=state_dir,
    )
    bridge.rpc = None

    bridge.startup_reconcile_step()

    # Fail-closed: halted, startup_reconciled remains False, no lease
    assert bridge.halted is True
    assert bridge.halt_reason == "STARTUP_NO_RPC_WITH_UNSETTLED"
    assert bridge.startup_reconciled is False
    assert bridge.active_lease is None


def test_startup_reconcile_repeated_hello_does_not_re_settle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("LIVE_TRADING", "true")
    state_dir = tmp_path / "recon_repeat_hello"
    gov_dir = state_dir / "governor"
    gov_dir.mkdir(parents=True, exist_ok=True)
    gov = make_test_governor(gov_dir)
    executor_addr = "0x" + "ee" * 20

    ledger_dir = state_dir / "ledger"
    ledger_init = ReceiptLedger(ledger_dir, gov, executor_address=executor_addr, clock=lambda: 1000.0)
    oid = "ord_repeat_hello_1"
    tx_hash = "0x" + "d4" * 32
    ledger_init.register_order(oid, gas_wei_estimate=100000, worst_loss_usd=0.2)
    ledger_init.bind_tx(oid, tx_hash, 10)

    rpc = FakeRpcClient(nonce=11)
    rpc.set_receipt(tx_hash, status=1, gas_used=40000, effective_gas_price=10**9)

    bridge, peer, _, _ = setup_bridge_and_peer(
        tmp_path,
        gov=gov,
        rpc=rpc,
        executor_address=executor_addr,
        state_dir=state_dir,
    )

    # First hello settles the order
    peer.send_hello(
        mode="live",
        armed=True,
        state_flock_held=True,
        executor=executor_addr,
        open_orders=[{"order_id": oid, "tx_hash": tx_hash, "nonce": 10}],
        local_nonce=11,
    )
    bridge.poll_once()

    assert bridge.startup_reconciled is True
    assert gov.state.daily_gas_wei_used == 40000 * 10**9
    recorded_used = gov.state.daily_gas_wei_used

    # Second hello with the same order must NOT re-settle or double count gas
    peer.send_hello(
        mode="live",
        armed=True,
        state_flock_held=True,
        executor=executor_addr,
        open_orders=[{"order_id": oid, "tx_hash": tx_hash, "nonce": 10}],
        local_nonce=11,
    )
    bridge.poll_once()

    assert gov.state.daily_gas_wei_used == recorded_used


def test_run_drain_in_loop_settles_and_exits_code_1(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LIVE_TRADING", "true")
    state_dir = tmp_path / "run_drain_state"
    gov_dir = state_dir / "governor"
    gov_dir.mkdir(parents=True, exist_ok=True)
    gov = make_test_governor(gov_dir)
    executor_addr = "0x" + "ee" * 20

    ledger_dir = state_dir / "ledger"
    ledger_init = ReceiptLedger(ledger_dir, gov, executor_address=executor_addr, clock=lambda: 1000.0)
    oid = "ord_run_drain"
    tx_hash = "0x" + "11" * 32
    worst_wei = 100_000_000_000
    ledger_init.register_order(oid, gas_wei_estimate=worst_wei, worst_loss_usd=0.2)
    ledger_init.bind_tx(oid, tx_hash, 1)

    class CountingRpc(FakeRpcClient):
        def __init__(self):
            super().__init__(nonce=2)
            self.calls = 0

        def get_receipt(self, h: str):
            self.calls += 1
            if self.calls == 1:
                return None
            return {
                "transactionHash": h.lower(),
                "status": hex(1),
                "gasUsed": hex(40000),
                "effectiveGasPrice": hex(10**9),
                "blockNumber": "0x100",
                "logs": [],
            }

    rpc = CountingRpc()
    clock = MockClock(1000.0)

    bridge, peer, _, _ = setup_bridge_and_peer(
        tmp_path,
        gov=gov,
        rpc=rpc,
        clock=clock,
        executor_address=executor_addr,
        state_dir=state_dir,
    )
    bridge.cfg.poll_interval_s = 0.0001

    peer.send_hello(mode="live", armed=True, state_flock_held=True, executor=executor_addr, local_nonce=2)
    peer.send("halted", reason="HALTED_IN_RUN_TEST")

    polls = bound_run_polls(bridge)
    exit_code = bridge.run()
    assert polls["polls"] < polls["max"], "run() did not finish drain within poll bound"

    # Must exit code 1 (kills N11)
    assert exit_code == 1
    # Must have completed drain in loop (kills N12)
    assert bridge.halted is True
    assert bridge.draining is False
    assert bridge.ledger.get(oid)["state"] == "settled"
    assert gov.state.daily_gas_wei_used == 40000 * 10**9
    assert oid not in gov.state.pending_orders


def test_run_drain_timeout_in_loop_settles_worst_and_exits_code_1(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LIVE_TRADING", "true")
    state_dir = tmp_path / "run_drain_timeout_state"
    gov_dir = state_dir / "governor"
    gov_dir.mkdir(parents=True, exist_ok=True)
    gov = make_test_governor(gov_dir)
    executor_addr = "0x" + "ee" * 20

    ledger_dir = state_dir / "ledger"
    ledger_init = ReceiptLedger(ledger_dir, gov, executor_address=executor_addr, clock=lambda: 1000.0)
    oid = "ord_run_drain_timeout"
    tx_hash = "0x" + "22" * 32
    worst_wei = 80_000_000_000
    ledger_init.register_order(oid, gas_wei_estimate=worst_wei, worst_loss_usd=0.16)
    ledger_init.bind_tx(oid, tx_hash, 1)

    rpc = FakeRpcClient(nonce=2)

    class SteppingClock:
        def __init__(self):
            self.now = 1000.0
            self.calls = 0

        def __call__(self):
            self.calls += 1
            if self.calls <= 2:
                return 1000.0
            # advances on every read so both startup and drain timeouts can elapse
            return 1000.0 + 20.0 * (self.calls - 2)

    step_clock = SteppingClock()

    bridge, peer, _, _ = setup_bridge_and_peer(
        tmp_path,
        gov=gov,
        rpc=rpc,
        clock=step_clock,
        executor_address=executor_addr,
        state_dir=state_dir,
    )
    bridge.cfg.poll_interval_s = 0.0001
    bridge.cfg.drain_timeout_s = 10.0

    peer.send_hello(mode="live", armed=True, state_flock_held=True, executor=executor_addr, local_nonce=2)
    peer.send("halted", reason="HALTED_FOR_TIMEOUT_RUN")

    polls = bound_run_polls(bridge)
    exit_code = bridge.run()
    assert polls["polls"] < polls["max"], "run() did not finish drain within poll bound"

    assert exit_code == 1
    assert bridge.halted is True
    assert bridge.draining is False
    assert bridge.ledger.get(oid)["state"] == "settled"
    assert gov.state.daily_gas_wei_used == 80_000_000_000
    assert oid not in gov.state.pending_orders


def test_drain_timeout_with_monotonic_clock_and_wall_clock_rewind(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LIVE_TRADING", "true")
    wall_clock = MockClock(10000.0)
    mono_clock = MockClock(100.0)

    bridge, peer, _, rpc = setup_bridge_and_peer(
        tmp_path,
        clock=wall_clock,
        monotonic=mono_clock,
    )
    bridge.cfg.drain_timeout_s = 60.0

    peer.send_hello(mode="live", armed=True, state_flock_held=True, local_nonce=10)
    bridge.poll_once()
    lease_id = bridge.active_lease["lease_id"]

    oid = "ord_drain_mono"
    tx_hash = "0x" + "c1" * 32
    worst_wei = 150_000_000_000
    peer.send(
        "order_sent",
        order_id=oid,
        lease_id=lease_id,
        nonce=10,
        tx_hash=tx_hash,
        worst_case_wei=worst_wei,
        quote_block=1000,
        head_block_at_send=1000,
        journal_seq=1,
        t_int_ns=123,
    )
    bridge.poll_once()

    bridge.halt("manual_halt_for_mono_test")
    assert bridge.draining is True
    assert oid in bridge.gov.state.pending_orders

    # Rewind wall clock drastically, but advance monotonic past timeout
    wall_clock.advance(-5000.0)
    mono_clock.advance(65.0)

    bridge.poll_once()

    assert bridge.draining is False
    assert oid not in bridge.gov.state.pending_orders
    entry = bridge.ledger.get(oid)
    assert entry["state"] == "settled"
    assert entry["settlement"]["result"] == "expired_unknown"
    assert bridge.gov.state.daily_gas_wei_used == worst_wei


def test_drain_timeout_tick_polls_receipt_before_worst(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LIVE_TRADING", "true")
    wall_clock = MockClock(1000.0)
    mono_clock = MockClock(100.0)

    bridge, peer, _, rpc = setup_bridge_and_peer(
        tmp_path,
        clock=wall_clock,
        monotonic=mono_clock,
    )
    bridge.cfg.drain_timeout_s = 60.0

    peer.send_hello(mode="live", armed=True, state_flock_held=True, local_nonce=10)
    bridge.poll_once()
    lease_id = bridge.active_lease["lease_id"]

    oid = "ord_drain_poll_on_timeout"
    tx_hash = "0x" + "c2" * 32
    worst_wei = 150_000_000_000
    peer.send(
        "order_sent",
        order_id=oid,
        lease_id=lease_id,
        nonce=10,
        tx_hash=tx_hash,
        worst_case_wei=worst_wei,
        quote_block=1000,
        head_block_at_send=1000,
        journal_seq=1,
        t_int_ns=123,
    )
    bridge.poll_once()

    bridge.halt("manual_halt_for_final_poll")
    assert bridge.draining is True

    # Advance monotonic past timeout, and simultaneously set receipt in RPC
    mono_clock.advance(65.0)
    rpc.set_receipt(tx_hash, status=1, gas_used=30000, effective_gas_price=10**9)

    bridge.poll_once()

    assert bridge.draining is False
    assert oid not in bridge.gov.state.pending_orders
    entry = bridge.ledger.get(oid)
    assert entry["state"] == "settled"
    assert entry["settlement"]["result"] == "success"
    # Settled with actual receipt gas rather than worst_wei
    expected_gas_wei = 30000 * 10**9
    assert bridge.gov.state.daily_gas_wei_used == expected_gas_wei


def test_startup_reconcile_rpc_exception_halts_and_denies_lease(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Kills N2: startup reconcile RPC exception must halt bridge and not grant lease."""
    monkeypatch.setenv("LIVE_TRADING", "true")
    state_dir = tmp_path / "n2_state"
    gov_dir = state_dir / "governor"
    gov_dir.mkdir(parents=True, exist_ok=True)
    gov = make_test_governor(gov_dir)
    executor_addr = "0x" + "ee" * 20

    ledger_dir = state_dir / "ledger"
    ledger_init = ReceiptLedger(ledger_dir, gov, executor_address=executor_addr, clock=lambda: 1000.0)
    oid = "ord_n2_rpc_err"
    tx_hash = "0x" + "a1" * 32
    ledger_init.register_order(oid, gas_wei_estimate=100_000_000_000, worst_loss_usd=0.2)
    ledger_init.bind_tx(oid, tx_hash, 1)

    class ErrorRpc(FakeRpcClient):
        def get_receipt(self, h: str):
            raise RuntimeError("RPC_UNAVAILABLE_N2")

    rpc = ErrorRpc()
    bridge, peer, _, _ = setup_bridge_and_peer(
        tmp_path,
        gov=gov,
        rpc=rpc,
        executor_address=executor_addr,
        state_dir=state_dir,
    )

    bridge.startup_reconcile()

    assert bridge.halted is True
    assert "STARTUP_ORDER_RECEIPT_ERROR" in (bridge.halt_reason or "")
    assert bridge.startup_reconciled is False

    # Send hello, ensure no lease is granted
    peer.send_hello(mode="live", armed=True, state_flock_held=True, executor=executor_addr, local_nonce=1)
    bridge.poll_once()

    assert bridge.active_lease is None
    msgs = peer.read_msgs()
    assert not any(m.get("type") == "grant_lease" for m in msgs)


def test_reconcile_mismatch_reports_rust_extra(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Kills N6: reconcile_open_orders must detect and log side=rust_extra."""
    monkeypatch.setenv("LIVE_TRADING", "true")
    bridge, peer, _, _ = setup_bridge_and_peer(tmp_path)

    rust_oid = "rust_unseen_order_123"
    peer.send_hello(
        mode="live",
        armed=True,
        state_flock_held=True,
        open_orders=[{"order_id": rust_oid, "tx_hash": "0x" + "99" * 32}],
        local_nonce=5,
    )
    bridge.poll_once()

    events = load_jsonl(bridge.events_path)
    rust_extra_events = [
        e for e in events
        if e.get("kind") == "RECONCILE_MISMATCH" and e.get("side") == "rust_extra" and e.get("order_id") == rust_oid
    ]
    assert len(rust_extra_events) == 1


def test_reconcile_mismatch_reports_unsettled_ledger_extra(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Kills N16: reconcile_open_orders must report ledger_extra for orders still unsettled."""
    monkeypatch.setenv("LIVE_TRADING", "true")
    state_dir = tmp_path / "n16_state"
    gov_dir = state_dir / "governor"
    gov_dir.mkdir(parents=True, exist_ok=True)
    gov = make_test_governor(gov_dir)
    executor_addr = "0x" + "ee" * 20

    ledger_dir = state_dir / "ledger"
    ledger_init = ReceiptLedger(ledger_dir, gov, executor_address=executor_addr, clock=lambda: 1000.0)
    oid = "ord_unsettled_no_tx"
    ledger_init.register_order(oid, gas_wei_estimate=100_000_000_000, worst_loss_usd=0.2)
    # No tx_hash, so it remains unsettled and cannot be settled by startup_reconcile

    bridge, peer, _, _ = setup_bridge_and_peer(
        tmp_path,
        gov=gov,
        executor_address=executor_addr,
        state_dir=state_dir,
    )
    bridge.startup_reconcile()

    peer.send_hello(
        mode="live",
        armed=True,
        state_flock_held=True,
        executor=executor_addr,
        open_orders=[],
        local_nonce=5,
    )
    bridge.poll_once()

    events = load_jsonl(bridge.events_path)
    ledger_extra_events = [
        e for e in events
        if e.get("kind") == "RECONCILE_MISMATCH" and e.get("side") == "ledger_extra" and e.get("order_id") == oid
    ]
    assert len(ledger_extra_events) == 1


def test_drain_timer_not_reset_by_incoming_rust_messages(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Kills N7: incoming Rust messages during drain must not reset drain_start_time."""
    monkeypatch.setenv("LIVE_TRADING", "true")
    mono = MockClock(100.0)
    bridge, peer, _, _ = setup_bridge_and_peer(tmp_path, monotonic=mono)
    bridge.cfg.drain_timeout_s = 60.0

    peer.send_hello(mode="live", armed=True, state_flock_held=True, local_nonce=10)
    bridge.poll_once()
    lease_id = bridge.active_lease["lease_id"]

    oid = "ord_n7_drain_reset"
    tx_hash = "0x" + "77" * 32
    peer.send(
        "order_sent",
        order_id=oid,
        lease_id=lease_id,
        nonce=10,
        tx_hash=tx_hash,
        worst_case_wei=50_000_000_000,
        quote_block=1000,
        head_block_at_send=1000,
        journal_seq=1,
        t_int_ns=123,
    )
    bridge.poll_once()

    bridge.halt("manual_halt_for_n7")
    assert bridge.draining is True
    initial_drain_start = bridge.drain_start_time

    # Advance 40s and send messages from Rust
    mono.advance(40.0)
    peer.send("heartbeat", governor_ok=True, daily_remaining_wei=10**18)
    peer.send("ping")
    bridge.poll_once()

    # Drain start time must remain the original timestamp
    assert bridge.drain_start_time == initial_drain_start
    assert bridge.draining is True

    # Advance 25s more (total 65s > 60s) and poll
    mono.advance(25.0)
    bridge.poll_once()

    # Must have completed drain via timeout
    assert bridge.draining is False
    assert bridge.ledger.get(oid)["state"] == "settled"
    assert bridge.ledger.get(oid)["settlement"]["result"] == "expired_unknown"


def test_startup_reconciled_gate_blocks_lease_grant(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Kills N8: startup_reconciled gate must prevent granting lease when unsettled orders remain."""
    monkeypatch.setenv("LIVE_TRADING", "true")
    state_dir = tmp_path / "n8_state"
    gov_dir = state_dir / "governor"
    gov_dir.mkdir(parents=True, exist_ok=True)
    gov = make_test_governor(gov_dir)
    executor_addr = "0x" + "ee" * 20

    ledger_dir = state_dir / "ledger"
    ledger_init = ReceiptLedger(ledger_dir, gov, executor_address=executor_addr, clock=lambda: 1000.0)
    oid = "ord_n8_gate"
    tx_hash = "0x" + "88" * 32
    ledger_init.register_order(oid, gas_wei_estimate=100_000_000_000, worst_loss_usd=0.2)
    ledger_init.bind_tx(oid, tx_hash, 1)

    rpc = FakeRpcClient()  # get_receipt returns None

    bridge, peer, _, _ = setup_bridge_and_peer(
        tmp_path,
        gov=gov,
        rpc=rpc,
        executor_address=executor_addr,
        state_dir=state_dir,
    )

    bridge.startup_reconcile_step()
    assert bridge.startup_reconciled is False

    # Rust sends valid live hello
    peer.send_hello(mode="live", armed=True, state_flock_held=True, executor=executor_addr, local_nonce=1)
    bridge.poll_once()

    assert bridge.startup_reconciled is False
    assert bridge.active_lease is None
    msgs = peer.read_msgs()
    assert not any(m.get("type") == "grant_lease" for m in msgs)


def test_unacked_outcomes_settled_consistent_acks_once_and_preserves_governor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """B2: Settled consistent outcome is acked once (deduped) and does not alter Governor."""
    monkeypatch.setenv("LIVE_TRADING", "true")
    state_dir = tmp_path / "b2_state"
    gov_dir = state_dir / "governor"
    gov_dir.mkdir(parents=True, exist_ok=True)
    gov = make_test_governor(gov_dir)
    executor_addr = "0x" + "ee" * 20

    ledger_dir = state_dir / "ledger"
    ledger_init = ReceiptLedger(ledger_dir, gov, executor_address=executor_addr, clock=lambda: 1000.0)
    oid = "ord_b2_consistent"
    tx_hash = "0x" + "33" * 32
    gas_wei_used = 21000 * 10**9
    ledger_init.register_order(oid, gas_wei_estimate=100_000_000_000, worst_loss_usd=0.2)
    ledger_init.bind_tx(oid, tx_hash, 1)

    rpc = FakeRpcClient()
    rcpt = {
        "transactionHash": tx_hash,
        "status": 1,
        "gasUsed": 21000,
        "effectiveGasPrice": 10**9,
        "blockNumber": 1005,
        "logs": [],
    }
    rpc.set_raw_receipt(tx_hash, rcpt)

    bridge, peer, _, _ = setup_bridge_and_peer(
        tmp_path,
        gov=gov,
        rpc=rpc,
        executor_address=executor_addr,
        state_dir=state_dir,
    )
    bridge.startup_reconcile()

    initial_used = gov.state.daily_gas_wei_used
    assert initial_used == gas_wei_used
    assert oid not in gov.state.pending_orders

    # Send hello with unacked_outcomes containing duplicate identical items
    outcome_item = {
        "order_id": oid,
        "tx_hash": tx_hash,
        "result": "success",
        "gas_spent_wei": gas_wei_used,
        "block": 1005,
        "receipt_status": 1,
        "token_deltas": [],
    }
    peer.send(
        "hello",
        instance_id="rh-b2-1",
        version="0.3",
        mode="live",
        address="0x1111111111111111111111111111111111111111",
        executor=executor_addr,
        state_flock_held=True,
        armed=True,
        local_nonce=5,
        open_orders=[],
        ext=["unacked_outcomes"],
        unacked_outcomes=[outcome_item, outcome_item],
    )
    bridge.poll_once()

    # Governor state must NOT be modified
    assert gov.state.daily_gas_wei_used == initial_used
    assert oid not in gov.state.pending_orders

    # Exactly 1 outcome_ack sent
    msgs = peer.read_msgs()
    acks = [m for m in msgs if m.get("type") == "outcome_ack"]
    assert len(acks) == 1
    assert acks[0]["order_id"] == oid

    # Lease granted after unacked outcomes processed
    grants = [m for m in msgs if m.get("type") == "grant_lease"]
    assert len(grants) == 1
    assert bridge.active_lease is not None

    events = load_jsonl(bridge.events_path)
    acked_events = [e for e in events if e.get("kind") == "UNACKED_OUTCOME_ACKED"]
    assert len(acked_events) == 1


def test_unacked_outcomes_conflict_halts_without_ack(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """B2: Outcome conflict halts with ALERT UNACKED_OUTCOME_CONFLICT without ack."""
    monkeypatch.setenv("LIVE_TRADING", "true")
    state_dir = tmp_path / "b2_conflict_state"
    gov_dir = state_dir / "governor"
    gov_dir.mkdir(parents=True, exist_ok=True)
    gov = make_test_governor(gov_dir)
    executor_addr = "0x" + "ee" * 20

    ledger_dir = state_dir / "ledger"
    ledger_init = ReceiptLedger(ledger_dir, gov, executor_address=executor_addr, clock=lambda: 1000.0)
    oid = "ord_b2_conflict"
    tx_hash = "0x" + "44" * 32
    ledger_init.register_order(oid, gas_wei_estimate=100_000_000_000, worst_loss_usd=0.2)
    ledger_init.bind_tx(oid, tx_hash, 1)

    rpc = FakeRpcClient()
    rcpt = {
        "transactionHash": tx_hash,
        "status": 1,
        "gasUsed": 21000,
        "effectiveGasPrice": 10**9,
        "blockNumber": 1005,
        "logs": [],
    }
    rpc.set_raw_receipt(tx_hash, rcpt)

    bridge, peer, _, _ = setup_bridge_and_peer(
        tmp_path,
        gov=gov,
        rpc=rpc,
        executor_address=executor_addr,
        state_dir=state_dir,
    )
    bridge.startup_reconcile()

    # Rust reports revert instead of success
    outcome_item = {
        "order_id": oid,
        "tx_hash": tx_hash,
        "result": "revert",
        "gas_spent_wei": 21000 * 10**9,
    }
    peer.send(
        "hello",
        instance_id="rh-b2-2",
        version="0.3",
        mode="live",
        address="0x1111111111111111111111111111111111111111",
        executor=executor_addr,
        state_flock_held=True,
        armed=True,
        local_nonce=5,
        open_orders=[],
        ext=["unacked_outcomes"],
        unacked_outcomes=[outcome_item],
    )
    bridge.poll_once()

    assert bridge.halted is True
    assert "UNACKED_OUTCOME_CONFLICT" in (bridge.halt_reason or "")
    assert bridge.active_lease is None

    msgs = peer.read_msgs()
    acks = [m for m in msgs if m.get("type") == "outcome_ack"]
    assert len(acks) == 0

    events = load_jsonl(bridge.events_path)
    conflict_events = [e for e in events if e.get("alert") == "UNACKED_OUTCOME_CONFLICT"]
    assert len(conflict_events) == 1
    assert conflict_events[0]["rust_result"] == "revert"
    assert conflict_events[0]["ledger_result"] == "success"


def test_unacked_outcomes_expired_unknown_conflict_halts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """B2: Expired unknown ledger order conflicting with Rust success reports ALERT and halts."""
    monkeypatch.setenv("LIVE_TRADING", "true")
    state_dir = tmp_path / "b2_exp_state"
    gov_dir = state_dir / "governor"
    gov_dir.mkdir(parents=True, exist_ok=True)
    gov = make_test_governor(gov_dir)
    executor_addr = "0x" + "ee" * 20

    ledger_dir = state_dir / "ledger"
    ledger_init = ReceiptLedger(ledger_dir, gov, executor_address=executor_addr, clock=lambda: 1000.0)
    oid = "ord_b2_exp_unknown"
    tx_hash = "0x" + "55" * 32
    ledger_init.register_order(oid, gas_wei_estimate=100_000_000_000, worst_loss_usd=0.2)
    ledger_init.bind_tx(oid, tx_hash, 1)
    ledger_init.settle_expired_unknown(oid)

    rpc = FakeRpcClient()
    bridge, peer, _, _ = setup_bridge_and_peer(
        tmp_path,
        gov=gov,
        rpc=rpc,
        executor_address=executor_addr,
        state_dir=state_dir,
    )
    bridge.startup_reconcile()

    outcome_item = {
        "order_id": oid,
        "tx_hash": tx_hash,
        "result": "success",
        "gas_spent_wei": 21000 * 10**9,
    }
    peer.send(
        "hello",
        instance_id="rh-b2-3",
        version="0.3",
        mode="live",
        address="0x1111111111111111111111111111111111111111",
        executor=executor_addr,
        state_flock_held=True,
        armed=True,
        local_nonce=5,
        open_orders=[],
        ext=["unacked_outcomes"],
        unacked_outcomes=[outcome_item],
    )
    bridge.poll_once()

    assert bridge.halted is True
    assert "UNACKED_OUTCOME_CONFLICT" in (bridge.halt_reason or "")
    msgs = peer.read_msgs()
    assert not any(m.get("type") == "outcome_ack" for m in msgs)


def test_unacked_outcomes_unknown_order_halts_without_ack(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """B2: Unknown order in unacked_outcomes halts with ALERT UNACKED_OUTCOME_UNKNOWN_ORDER."""
    monkeypatch.setenv("LIVE_TRADING", "true")
    bridge, peer, _, _ = setup_bridge_and_peer(tmp_path)

    peer.send(
        "hello",
        instance_id="rh-b2-4",
        version="0.3",
        mode="live",
        address="0x1111111111111111111111111111111111111111",
        executor="0x2222222222222222222222222222222222222222",
        state_flock_held=True,
        armed=True,
        local_nonce=5,
        open_orders=[],
        ext=["unacked_outcomes"],
        unacked_outcomes=[{
            "order_id": "ord_ghost_unknown",
            "tx_hash": "0x" + "66" * 32,
            "result": "success",
            "gas_spent_wei": 21000 * 10**9,
        }],
    )
    bridge.poll_once()

    assert bridge.halted is True
    assert "UNACKED_OUTCOME_UNKNOWN_ORDER" in (bridge.halt_reason or "")
    msgs = peer.read_msgs()
    assert not any(m.get("type") == "outcome_ack" for m in msgs)


def test_unacked_outcomes_tx_mismatch_halts_without_ack(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """B2: tx_hash mismatch in unacked_outcomes halts with ALERT UNACKED_OUTCOME_TX_MISMATCH."""
    monkeypatch.setenv("LIVE_TRADING", "true")
    state_dir = tmp_path / "b2_tx_state"
    gov_dir = state_dir / "governor"
    gov_dir.mkdir(parents=True, exist_ok=True)
    gov = make_test_governor(gov_dir)
    executor_addr = "0x" + "ee" * 20

    ledger_dir = state_dir / "ledger"
    ledger_init = ReceiptLedger(ledger_dir, gov, executor_address=executor_addr, clock=lambda: 1000.0)
    oid = "ord_b2_tx_diff"
    ledger_init.register_order(oid, gas_wei_estimate=100_000_000_000, worst_loss_usd=0.2)
    ledger_init.bind_tx(oid, "0x" + "11" * 32, 1)

    rpc = FakeRpcClient()
    rcpt = {
        "transactionHash": "0x" + "11" * 32,
        "status": 1,
        "gasUsed": 21000,
        "effectiveGasPrice": 10**9,
        "blockNumber": 1005,
        "logs": [],
    }
    rpc.set_raw_receipt("0x" + "11" * 32, rcpt)

    bridge, peer, _, _ = setup_bridge_and_peer(
        tmp_path,
        gov=gov,
        rpc=rpc,
        executor_address=executor_addr,
        state_dir=state_dir,
    )
    bridge.startup_reconcile()

    peer.send(
        "hello",
        instance_id="rh-b2-5",
        version="0.3",
        mode="live",
        address="0x1111111111111111111111111111111111111111",
        executor=executor_addr,
        state_flock_held=True,
        armed=True,
        local_nonce=5,
        open_orders=[],
        ext=["unacked_outcomes"],
        unacked_outcomes=[{
            "order_id": oid,
            "tx_hash": "0x" + "99" * 32,  # Differs from ledger
            "result": "success",
            "gas_spent_wei": 21000 * 10**9,
        }],
    )
    bridge.poll_once()

    assert bridge.halted is True
    assert "UNACKED_OUTCOME_TX_MISMATCH" in (bridge.halt_reason or "")
    msgs = peer.read_msgs()
    assert not any(m.get("type") == "outcome_ack" for m in msgs)


def test_unacked_outcomes_unsettled_settles_via_a1_then_acks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """B2: Unsettled order waits for A1 settlement, then compares and acks."""
    monkeypatch.setenv("LIVE_TRADING", "true")
    state_dir = tmp_path / "b2_unsettled_state"
    gov_dir = state_dir / "governor"
    gov_dir.mkdir(parents=True, exist_ok=True)
    gov = make_test_governor(gov_dir)
    executor_addr = "0x" + "ee" * 20

    ledger_dir = state_dir / "ledger"
    ledger_init = ReceiptLedger(ledger_dir, gov, executor_address=executor_addr, clock=lambda: 1000.0)
    oid = "ord_b2_delayed"
    tx_hash = "0x" + "ab" * 32
    gas_wei_expected = 25000 * 10**9
    ledger_init.register_order(oid, gas_wei_estimate=100_000_000_000, worst_loss_usd=0.2)
    ledger_init.bind_tx(oid, tx_hash, 1)

    rpc = FakeRpcClient()  # Initially returns None for receipt

    bridge, peer, _, _ = setup_bridge_and_peer(
        tmp_path,
        gov=gov,
        rpc=rpc,
        executor_address=executor_addr,
        state_dir=state_dir,
    )

    outcome_item = {
        "order_id": oid,
        "tx_hash": tx_hash,
        "result": "success",
        "gas_spent_wei": gas_wei_expected,
    }
    peer.send(
        "hello",
        instance_id="rh-b2-6",
        version="0.3",
        mode="live",
        address="0x1111111111111111111111111111111111111111",
        executor=executor_addr,
        state_flock_held=True,
        armed=True,
        local_nonce=5,
        open_orders=[],
        ext=["unacked_outcomes"],
        unacked_outcomes=[outcome_item],
    )
    # First poll: receipt unavailable, not reconciled, no ack, no lease
    bridge.poll_once()
    assert bridge.startup_reconciled is False
    assert bridge.unacked_processed is False
    assert bridge.active_lease is None
    msgs1 = peer.read_msgs()
    assert not any(m.get("type") == "outcome_ack" for m in msgs1)

    # Now receipt arrives
    rpc.set_receipt(tx_hash, status=1, gas_used=25000, effective_gas_price=10**9)

    # Second poll: A1 settles order, then process_unacked_outcomes matches and acks, then grants lease
    bridge.poll_once()
    assert bridge.startup_reconciled is True
    assert bridge.unacked_processed is True
    assert bridge.active_lease is not None

    msgs2 = peer.read_msgs()
    acks = [m for m in msgs2 if m.get("type") == "outcome_ack"]
    assert len(acks) == 1
    assert acks[0]["order_id"] == oid


def test_unacked_outcomes_field_without_ext_declaration_halts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """B2: unacked_outcomes field present without ext declaration halts with ALERT."""
    monkeypatch.setenv("LIVE_TRADING", "true")
    bridge, peer, _, _ = setup_bridge_and_peer(tmp_path)

    peer.send(
        "hello",
        instance_id="rh-b2-7",
        version="0.3",
        mode="live",
        address="0x1111111111111111111111111111111111111111",
        executor="0x2222222222222222222222222222222222222222",
        state_flock_held=True,
        armed=True,
        local_nonce=5,
        open_orders=[],
        ext=[],  # Ext NOT declared!
        unacked_outcomes=[],
    )
    bridge.poll_once()

    assert bridge.halted is True
    assert "UNACKED_OUTCOMES_EXT_UNDECLARED" in (bridge.halt_reason or "")
    assert bridge.active_lease is None
    events = load_jsonl(bridge.events_path)
    assert any(e.get("alert") == "UNACKED_OUTCOMES_EXT_UNDECLARED" for e in events)


def test_unacked_outcomes_lease_gate_blocks_lease_until_processed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """B2: Lease gate blocks lease grant while unacked_processed is False."""
    monkeypatch.setenv("LIVE_TRADING", "true")
    bridge, peer, _, _ = setup_bridge_and_peer(tmp_path)

    bridge.startup_reconciled = True
    peer.send_hello(mode="live", armed=True, state_flock_held=True, local_nonce=5)
    bridge.poll_once()
    assert bridge.active_lease is not None
    peer.read_msgs()

    # Clear lease and set unacked_processed = False
    bridge.revoke_lease("TEST_GATE")
    assert bridge.active_lease is None
    bridge.unacked_processed = False

    # maybe_grant_lease must refuse while unacked_processed is False
    lease = bridge.maybe_grant_lease()
    assert lease is None
    assert bridge.active_lease is None

    # Once unacked_processed is True, lease is granted
    bridge.unacked_processed = True
    lease = bridge.maybe_grant_lease()
    assert lease is not None
    assert bridge.active_lease is not None


def test_startup_reconcile_timeout_final_poll_settles_receipt_if_available(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """A1 timeout tick: final poll succeeds if receipt arrives just in time."""
    monkeypatch.setenv("LIVE_TRADING", "true")
    state_dir = tmp_path / "recon_timeout_final_poll_state"
    gov_dir = state_dir / "governor"
    gov_dir.mkdir(parents=True, exist_ok=True)
    gov = make_test_governor(gov_dir)
    executor_addr = "0x" + "ee" * 20

    ledger_dir = state_dir / "ledger"
    ledger_init = ReceiptLedger(ledger_dir, gov, executor_address=executor_addr, clock=lambda: 1000.0)
    oid = "ord_unsettled_timeout_final_ok"
    tx_hash = "0x" + "b3" * 32
    nonce = 20
    worst_wei = 100_000_000_000
    worst_usd = 0.2
    ledger_init.register_order(oid, gas_wei_estimate=worst_wei, worst_loss_usd=worst_usd)
    ledger_init.bind_tx(oid, tx_hash, nonce)

    rpc = FakeRpcClient(nonce=21)
    clock = MockClock(1000.0)

    bridge, peer, _, _ = setup_bridge_and_peer(
        tmp_path,
        gov=gov,
        rpc=rpc,
        clock=clock,
        executor_address=executor_addr,
        state_dir=state_dir,
    )

    peer.send_hello(mode="live", armed=True, state_flock_held=True, executor=executor_addr, local_nonce=21)
    bridge.poll_once()

    assert bridge.startup_reconciled is False
    assert oid in gov.state.pending_orders

    # Advance clock past timeout, and simultaneously set receipt in RPC
    clock.advance(125.0)
    rpc.set_receipt(tx_hash, status=1, gas_used=30000, effective_gas_price=10**9)

    peer.send("lease_ack", lease_id=None, orders_left=0, spend_left_wei=0)
    bridge.poll_once()

    # Must settle from receipt in final poll, NOT expired_unknown
    assert bridge.startup_reconciled is True
    assert oid not in gov.state.pending_orders
    assert bridge.ledger.get(oid)["state"] == "settled"
    assert bridge.ledger.get(oid)["settlement"]["result"] == "success"
    assert gov.state.daily_gas_wei_used == 30000 * 10**9
    events = load_jsonl(bridge.events_path)
    assert not any(e.get("alert") == "STARTUP_RECONCILE_TIMEOUT_EXPIRED_UNKNOWN" for e in events)



def test_run_continues_polling_during_drain_until_late_receipt_settles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Kills N12: run() must keep polling after halt until the late receipt settles the order."""
    monkeypatch.setenv("LIVE_TRADING", "true")
    state_dir = tmp_path / "run_late_receipt_state"
    gov_dir = state_dir / "governor"
    gov_dir.mkdir(parents=True, exist_ok=True)
    gov = make_test_governor(gov_dir)
    executor_addr = "0x" + "ee" * 20

    ledger_init = ReceiptLedger(state_dir / "ledger", gov, executor_address=executor_addr, clock=lambda: 1000.0)
    oid = "ord_run_late_receipt"
    tx_hash = "0x" + "31" * 32
    ledger_init.register_order(oid, gas_wei_estimate=80_000_000_000, worst_loss_usd=0.16)
    ledger_init.bind_tx(oid, tx_hash, 1)

    rpc = FakeRpcClient(nonce=2)
    clock = MockClock(1000.0)
    bridge, peer, _, _ = setup_bridge_and_peer(
        tmp_path, gov=gov, rpc=rpc, clock=clock, executor_address=executor_addr, state_dir=state_dir
    )
    bridge.cfg.poll_interval_s = 0.0001
    bridge.cfg.drain_timeout_s = 1000.0
    bridge.cfg.startup_reconcile_timeout_s = 1000.0

    peer.send_hello(mode="live", armed=True, state_flock_held=True, executor=executor_addr, local_nonce=2)
    peer.send("halted", reason="HALTED_LATE_RECEIPT")

    polls = bound_run_polls(bridge, max_polls=60)
    inner = bridge.poll_once  # bounded wrapper

    def delayed() -> None:
        # receipt only becomes visible on the 8th poll, long after halt has started the drain
        if polls["polls"] == 7:
            rpc.set_receipt(tx_hash, status=1, gas_used=40000, effective_gas_price=10**9)
        inner()

    bridge.poll_once = delayed  # type: ignore[method-assign]

    exit_code = bridge.run()

    assert polls["polls"] < polls["max"], "run() did not settle within poll bound"
    assert polls["polls"] >= 8
    assert exit_code == 1
    assert bridge.halted is True
    assert bridge.draining is False
    assert bridge.ledger.get(oid)["state"] == "settled"
    assert bridge.ledger.get(oid)["settlement"]["result"] == "success"
    assert gov.state.daily_gas_wei_used == 40000 * 10**9
    assert oid not in gov.state.pending_orders


def test_drain_timeout_not_reset_by_ignored_rust_messages(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Kills N7: Rust messages ignored during drain must not restart the drain timer."""
    monkeypatch.setenv("LIVE_TRADING", "true")
    wall_clock = MockClock(10000.0)
    mono_clock = MockClock(100.0)
    bridge, peer, _, rpc = setup_bridge_and_peer(tmp_path, clock=wall_clock, monotonic=mono_clock)
    bridge.cfg.drain_timeout_s = 60.0

    oid = "ord_drain_msgs_timer"
    tx_hash = "0x" + "32" * 32
    bridge.ledger.register_order(oid, gas_wei_estimate=50_000_000_000, worst_loss_usd=0.1)
    bridge.ledger.bind_tx(oid, tx_hash, 1)
    bridge.enter_drain("msgs_reset_timer_test")
    assert bridge.draining is True

    for _ in range(3):
        mono_clock.advance(25.0)
        peer.send("lease_ack", lease_id="x", orders_left=1, spend_left_wei=1)
        bridge.poll_once()
        if not bridge.draining:
            break

    # 75s of monotonic time elapsed > 60s timeout: worst-case booked despite continuous peer chatter
    assert bridge.draining is False
    assert bridge.ledger.get(oid)["settlement"]["result"] == "expired_unknown"
    assert bridge.gov.state.daily_gas_wei_used == 50_000_000_000
    assert oid not in bridge.gov.state.pending_orders


def test_maybe_grant_lease_direct_requires_startup_reconciled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Kills N8: the lease gate itself must refuse when startup_reconciled is False."""
    monkeypatch.setenv("LIVE_TRADING", "true")
    bridge, peer, _, _ = setup_bridge_and_peer(tmp_path)
    peer.send_hello(mode="live", armed=True, state_flock_held=True, local_nonce=10)
    bridge.poll_once()
    assert bridge.active_lease is not None
    peer.read_msgs()

    bridge.active_lease = None
    bridge.startup_reconciled = False
    bridge.unacked_processed = True
    assert bridge.maybe_grant_lease() is None
    assert bridge.active_lease is None
    assert not any(m.get("type") == "grant_lease" for m in peer.read_msgs())

    bridge.startup_reconciled = True
    assert bridge.maybe_grant_lease() is not None


def test_startup_reconcile_timeout_final_poll_rpc_exception_halts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Kills N2 (timeout branch): RPC exception in the final poll must halt, not book worst and proceed."""
    monkeypatch.setenv("LIVE_TRADING", "true")
    state_dir = tmp_path / "n2t_state"
    gov_dir = state_dir / "governor"
    gov_dir.mkdir(parents=True, exist_ok=True)
    gov = make_test_governor(gov_dir)
    executor_addr = "0x" + "ee" * 20

    ledger_init = ReceiptLedger(state_dir / "ledger", gov, executor_address=executor_addr, clock=lambda: 1000.0)
    oid = "ord_n2t_rpc_err"
    tx_hash = "0x" + "a2" * 32
    ledger_init.register_order(oid, gas_wei_estimate=100_000_000_000, worst_loss_usd=0.2)
    ledger_init.bind_tx(oid, tx_hash, 1)

    class FlakyRpc(FakeRpcClient):
        fail = False

        def get_receipt(self, h: str):
            if self.fail:
                raise RuntimeError("RPC_UNAVAILABLE_N2T")
            return None

    rpc = FlakyRpc()
    clock = MockClock(1000.0)
    bridge, peer, _, _ = setup_bridge_and_peer(
        tmp_path, gov=gov, rpc=rpc, clock=clock, executor_address=executor_addr, state_dir=state_dir
    )
    bridge.startup_reconcile_step()
    assert bridge.startup_reconciled is False
    assert bridge.halted is False

    clock.advance(500.0)
    rpc.fail = True
    bridge.startup_reconcile_step()

    assert bridge.halted is True
    assert "STARTUP_ORDER_RECEIPT_ERROR" in (bridge.halt_reason or "")
    assert bridge.startup_reconciled is False
    assert bridge.ledger.get(oid)["state"] != "settled"


# ------------------------------ fix6b ------------------------------

_FIX6B_CAP_WEI = 2_000_000_000_000_000
_FIX6B_EXEC = "0x" + "ee" * 20


def _fix6b_open_order_bridge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, rpc: Optional[FakeRpcClient] = None):
    monkeypatch.setenv("LIVE_TRADING", "true")
    clock = MockClock(1000.0)
    bridge, peer, _, rpc = setup_bridge_and_peer(
        tmp_path, rpc=rpc or FakeRpcClient(nonce=10), clock=clock, executor_address=_FIX6B_EXEC
    )
    bridge.cfg.max_spend_wei = _FIX6B_CAP_WEI
    bridge.cfg.max_gas_wei_per_order = _FIX6B_CAP_WEI
    return bridge, peer, clock, rpc


def _fix6b_grants(peer: FakeRustPeer) -> List[Dict[str, Any]]:
    return [m for m in peer.read_msgs() if m.get("type") == "grant_lease"]


def test_open_order_with_tx_hash_and_no_receipt_blocks_lease_then_settles_from_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """MAJOR-3 probe P1: Rust open order with tx_hash and no receipt must not release a lease."""
    bridge, peer, clock, rpc = _fix6b_open_order_bridge(tmp_path, monkeypatch)
    tx = "0x" + "c1" * 32
    peer.send_hello(
        executor=_FIX6B_EXEC, open_orders=[{"order_id": "o1", "tx_hash": tx, "nonce": 10}]
    )
    bridge.poll_once()
    bridge.poll_once()

    assert bridge.startup_reconciled is False
    assert bridge.active_lease is None
    assert _fix6b_grants(peer) == []
    assert "o1" in bridge.gov.state.pending_orders
    assert bridge.gov.state.pending_orders["o1"]["gas_wei_estimate"] == _FIX6B_CAP_WEI
    assert not any(k.startswith("lease:") for k in bridge.gov.state.pending_orders)
    assert bridge.ledger.get("o1")["state"] != "settled"
    assert bridge.halted is False

    # receipt arrives: settled from receipt, then (and only then) lease is granted
    rpc.set_receipt(tx, status=1, gas_used=30000, effective_gas_price=10**9)
    bridge.poll_once()
    assert bridge.ledger.get("o1")["state"] == "settled"
    assert "o1" not in bridge.gov.state.pending_orders
    assert bridge.gov.state.daily_gas_wei_used == 30000 * 10**9
    assert bridge.startup_reconciled is True
    assert bridge.active_lease is not None


def test_open_order_with_tx_hash_timeout_final_poll_then_worst_and_alert(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    bridge, peer, clock, rpc = _fix6b_open_order_bridge(tmp_path, monkeypatch)
    tx = "0x" + "c2" * 32
    peer.send_hello(
        executor=_FIX6B_EXEC, open_orders=[{"order_id": "o2", "tx_hash": tx, "nonce": 10}]
    )
    bridge.poll_once()
    bridge.poll_once()
    assert bridge.active_lease is None

    # timeout tick: final poll finds the receipt -> settled from receipt, not worst
    clock.advance(500.0)
    rpc.set_receipt(tx, status=1, gas_used=30000, effective_gas_price=10**9)
    bridge.poll_once()
    assert bridge.ledger.get("o2")["settlement"]["result"] == "success"
    assert bridge.gov.state.daily_gas_wei_used == 30000 * 10**9
    events = load_jsonl(bridge.events_path)
    assert not any(e.get("alert") == "STARTUP_RECONCILE_TIMEOUT_EXPIRED_UNKNOWN" for e in events)


def test_open_order_with_tx_hash_timeout_without_receipt_books_worst_and_reopens_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    bridge, peer, clock, rpc = _fix6b_open_order_bridge(tmp_path, monkeypatch)
    tx = "0x" + "c3" * 32
    peer.send_hello(
        executor=_FIX6B_EXEC, open_orders=[{"order_id": "o3", "tx_hash": tx, "nonce": 10}]
    )
    bridge.poll_once()
    bridge.poll_once()
    assert bridge.active_lease is None

    clock.advance(500.0)
    bridge.poll_once()
    assert bridge.ledger.get("o3")["settlement"]["result"] == "expired_unknown"
    assert bridge.gov.state.daily_gas_wei_used == _FIX6B_CAP_WEI
    assert "o3" not in bridge.gov.state.pending_orders
    events = load_jsonl(bridge.events_path)
    assert any(
        e.get("alert") == "STARTUP_RECONCILE_TIMEOUT_EXPIRED_UNKNOWN" and e.get("order_id") == "o3" for e in events
    )
    # gate reopened only after worst-case booking; whether a lease then issues is up to Governor limits
    assert bridge.startup_reconciled is True


def test_open_order_with_tx_hash_and_no_rpc_halts_without_lease(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    bridge, peer, clock, rpc = _fix6b_open_order_bridge(tmp_path, monkeypatch)
    bridge.rpc = None
    tx = "0x" + "c4" * 32
    peer.send_hello(
        executor=_FIX6B_EXEC, open_orders=[{"order_id": "o4", "tx_hash": tx, "nonce": 10}]
    )
    bridge.poll_once()
    bridge.poll_once()

    assert bridge.halted is True
    assert "STARTUP_NO_RPC_WITH_UNSETTLED" in (bridge.halt_reason or "")
    assert bridge.active_lease is None
    assert _fix6b_grants(peer) == []
    assert "o4" in bridge.gov.state.pending_orders


def _fix6b_settled_order_bridge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str):
    monkeypatch.setenv("LIVE_TRADING", "true")
    state_dir = tmp_path / name
    gov_dir = state_dir / "governor"
    gov_dir.mkdir(parents=True, exist_ok=True)
    gov = make_test_governor(gov_dir)
    ledger_init = ReceiptLedger(state_dir / "ledger", gov, executor_address=_FIX6B_EXEC, clock=lambda: 1000.0)
    oid = "ord_" + name
    tx = "0x" + "d5" * 32
    ledger_init.register_order(oid, gas_wei_estimate=100_000_000_000, worst_loss_usd=0.2)
    ledger_init.bind_tx(oid, tx, 1)
    rpc = FakeRpcClient()
    rpc.set_receipt(tx, status=1, gas_used=21000, effective_gas_price=10**9)
    bridge, peer, _, _ = setup_bridge_and_peer(
        tmp_path, gov=gov, rpc=rpc, executor_address=_FIX6B_EXEC, state_dir=state_dir
    )
    bridge.startup_reconcile()
    assert bridge.ledger.get(oid)["state"] == "settled"
    return bridge, peer, gov, oid, tx


def _fix6b_hello_unacked(peer: FakeRustPeer, items: List[Dict[str, Any]]) -> None:
    peer.send(
        "hello",
        instance_id="rh-fix6b",
        version="0.3",
        mode="live",
        address="0x1111111111111111111111111111111111111111",
        executor=_FIX6B_EXEC,
        state_flock_held=True,
        armed=True,
        local_nonce=5,
        open_orders=[],
        ext=["unacked_outcomes"],
        unacked_outcomes=items,
    )


def test_unacked_outcome_gas_conflict_with_matching_result_halts_without_ack(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Kills Q12: result equal but gas_spent_wei differs from the on-chain ledger -> conflict, no ack."""
    bridge, peer, gov, oid, tx = _fix6b_settled_order_bridge(tmp_path, monkeypatch, "gasconf")
    used_before = gov.state.daily_gas_wei_used
    assert used_before == 21000 * 10**9
    _fix6b_hello_unacked(
        peer, [{"order_id": oid, "tx_hash": tx, "result": "success", "gas_spent_wei": 21000 * 10**9 + 1}]
    )
    bridge.poll_once()

    assert bridge.halted is True
    assert "UNACKED_OUTCOME_CONFLICT" in (bridge.halt_reason or "")
    assert bridge.active_lease is None
    assert not any(m.get("type") == "outcome_ack" for m in peer.read_msgs())
    assert gov.state.daily_gas_wei_used == used_before
    ev = [e for e in load_jsonl(bridge.events_path) if e.get("alert") == "UNACKED_OUTCOME_CONFLICT"]
    assert len(ev) == 1
    assert ev[0]["rust_gas"] == 21000 * 10**9 + 1
    assert ev[0]["ledger_gas"] == 21000 * 10**9


def test_second_hello_with_new_unacked_outcome_is_processed_before_lease(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """fix6b-2: each hello's unacked set is processed afresh; ghost order on 2nd hello halts, no ack/lease."""
    bridge, peer, gov, oid, tx = _fix6b_settled_order_bridge(tmp_path, monkeypatch, "rehello")
    _fix6b_hello_unacked(peer, [])
    bridge.poll_once()
    assert bridge.unacked_processed is True
    assert bridge.active_lease is not None
    peer.read_msgs()
    bridge.active_lease = None  # lease revoked/expired; Rust re-sends hello

    ghost = {"order_id": "ghost_1", "tx_hash": "0x" + "ab" * 32, "result": "success", "gas_spent_wei": 1}
    good = {"order_id": oid, "tx_hash": tx, "result": "success", "gas_spent_wei": 21000 * 10**9}
    _fix6b_hello_unacked(peer, [good, ghost])
    bridge.poll_once()

    assert bridge.halted is True
    assert "UNACKED_OUTCOME_UNKNOWN_ORDER" in (bridge.halt_reason or "")
    assert bridge.unacked_processed is False
    assert bridge.active_lease is None
    assert _fix6b_grants(peer) == []
    assert gov.state.daily_gas_wei_used == 21000 * 10**9


def test_second_hello_with_consistent_unacked_outcome_acks_once_then_leases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    bridge, peer, gov, oid, tx = _fix6b_settled_order_bridge(tmp_path, monkeypatch, "rehello2")
    _fix6b_hello_unacked(peer, [])
    bridge.poll_once()
    peer.read_msgs()
    bridge.active_lease = None

    good = {"order_id": oid, "tx_hash": tx, "result": "success", "gas_spent_wei": 21000 * 10**9}
    _fix6b_hello_unacked(peer, [good])
    bridge.poll_once()

    msgs = peer.read_msgs()
    assert len([m for m in msgs if m.get("type") == "outcome_ack"]) == 1
    assert bridge.halted is False
    assert bridge.unacked_processed is True
    assert bridge.active_lease is not None
    assert gov.state.daily_gas_wei_used == 21000 * 10**9
