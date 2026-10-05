#!/usr/bin/env python3
"""tools/live/test_hotpath_bridge.py -- Unit and integration tests for HotpathBridge.

Tests Python-side hotpath bridge against a fake Rust hotpath peer over Unix socket/socketpair.
Verifies CTL_INTERFACE_v0.2 invariants, Governor accounting, and fail-closed behaviors.
"""

from __future__ import annotations

from decimal import Decimal
import json
from pathlib import Path
import socket
import tempfile
import time
from typing import Any, Dict, List, Optional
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
)
from tools.live.receipt_ledger import (
    ARB_EXECUTED_TOPIC0,
    ARB_SKIPPED_TOPIC0,
    ReceiptLedger,
)
from tools.live.live_runner import settle_order_receipt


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
        version: str = "0.2.0",
        mode: str = "live",
        address: str = "0x1111111111111111111111111111111111111111",
        executor: str = "0x2222222222222222222222222222222222222222",
        state_flock_held: bool = True,
        armed: bool = True,
        local_nonce: int = 10,
        open_orders: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        return self.send(
            "hello",
            instance_id=instance_id,
            version=version,
            mode=mode,
            address=address,
            executor=executor,
            state_flock_held=state_flock_held,
            armed=armed,
            local_nonce=local_nonce,
            open_orders=open_orders or [],
        )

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
        token_deltas: Optional[Any] = None,
        tx_hash: Optional[str] = None,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "order_id": order_id,
            "result": result,
            "gas_spent_wei": gas_spent_wei,
            "block": block,
            "receipt_status": receipt_status,
            "token_deltas": token_deltas,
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


def setup_bridge_and_peer(
    tmp_path: Path,
    gov: Optional[Governor] = None,
    rpc: Optional[FakeRpcClient] = None,
    clock: Optional[MockClock] = None,
    grant_leases: bool = True,
    executor_address: Optional[str] = None,
) -> Tuple[HotpathBridge, FakeRustPeer, MockClock, FakeRpcClient]:
    clock = clock or MockClock()
    gov = gov or make_test_governor(tmp_path)
    rpc = rpc or FakeRpcClient(nonce=42)

    s_bridge, s_peer = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    cfg = BridgeConfig(
        ctl_sock=tmp_path / "ctl.sock",
        out_dir=tmp_path / "out",
        state_dir=tmp_path,
        grant_leases=grant_leases,
        receipt_timeout_s=30.0,
        heartbeat_timeout_s=3.0,
        executor_address=executor_address,
    )
    bridge = HotpathBridge(cfg, gov, rpc, clock=clock)
    bridge.attach_socket(s_bridge)
    peer = FakeRustPeer(s_peer)
    return bridge, peer, clock, rpc


# ==============================================================================
# TESTS
# ==============================================================================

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
    peer.send_order_sent(order_id="o1", lease_id=lease_id, tx_hash="0x1111", worst_case_wei=1000)
    bridge.poll_once()
    assert bridge.in_flight_order_id == "o1"

    # Second order sent before outcome_ack -> violation!
    peer.send_order_sent(order_id="o2", lease_id=lease_id, tx_hash="0x2222", worst_case_wei=1000)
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
        open_orders=[{"order_id": "unsettled_open_1", "tx_hash": tx_open}],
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


def test_production_liverunner_exact_match_3_receipts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Test exact match across 3 real receipt types between LiveRunner path and Bridge path."""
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
    ledger_runner = ReceiptLedger(
        path_runner / "ledger",
        gov_runner,
        executor_address=executor_addr,
        executor_version="v2",
    )
    journal_runner = path_runner / "runner_orders.jsonl"
    journal_runner.parent.mkdir(parents=True, exist_ok=True)

    for oid, txh, nonce, worst_wei, expected_res, raw_rcpt in orders:
        worst_usd = float(Decimal(worst_wei) / Decimal(10**18) * Decimal(str(eth_usd)))
        # 现网发单前在 ledger 登记
        ledger_runner.register_order(oid, gas_wei_estimate=worst_wei, worst_loss_usd=worst_usd)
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
    bridge, peer, clock, rpc = setup_bridge_and_peer(
        path_bridge,
        gov=gov_bridge,
        executor_address=executor_addr,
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
    # 1. runner_orders 的 settled 记录 (result, gas_wei, gross_usd, pnl_usd)
    recs_runner = [r for r in load_jsonl(journal_runner) if r.get("outcome") == "settled"]
    recs_bridge = [r for r in load_jsonl(bridge.journal_path) if r.get("outcome") == "settled"]
    assert len(recs_runner) == len(recs_bridge) == 3

    for r_run, r_bri in zip(recs_runner, recs_bridge):
        assert r_bri["order_id"] == r_run["order_id"]
        assert r_bri["result"] == r_run["result"]
        assert r_bri["gas_wei"] == r_run["gas_wei"]
        assert pytest.approx(r_bri["gross_usd"], abs=1e-6) == r_run["gross_usd"]
        assert pytest.approx(r_bri["pnl_usd"], abs=1e-6) == r_run["pnl_usd"]

    # 2. Governor 状态 (orders_total, daily_gas_wei_used, daily_loss_usd, consecutive_failures, pending_orders)
    assert gov_bridge.state.orders_total == gov_runner.state.orders_total
    assert gov_bridge.state.daily_gas_wei_used == gov_runner.state.daily_gas_wei_used
    assert pytest.approx(gov_bridge.state.daily_loss_usd, abs=1e-6) == gov_runner.state.daily_loss_usd
    assert gov_bridge.state.consecutive_failures == gov_runner.state.consecutive_failures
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

    # 2. order_outcome 故意不传 tx_hash (None)
    peer.send_order_outcome(
        order_id="o_backtrack",
        result="success",
        gas_spent_wei=25000 * 10**9,
        tx_hash=None,
    )
    bridge.poll_once()

    # 3. 桥接成功根据 order_id 回溯 sent 记录获取 tx_hash 并结算
    acks = [m for m in peer.read_msgs() if m["type"] == "outcome_ack"]
    assert len(acks) == 1
    assert acks[0]["order_id"] == "o_backtrack"
    assert acks[0]["governor_ok"] is True
    assert bridge.gov.state.daily_gas_wei_used == 25000 * 10**9
    assert "o_backtrack" not in bridge.gov.state.pending_orders


def test_missing_tx_hash_fails_closed_expired_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """When tx_hash is missing in both sent and outcome, bridge fails closed and charges expired_unknown."""
    monkeypatch.setenv("LIVE_TRADING", "true")
    bridge, peer, clock, rpc = setup_bridge_and_peer(tmp_path)

    peer.send_hello(mode="live", armed=True, state_flock_held=True)
    bridge.poll_once()
    grant = [m for m in peer.read_msgs() if m["type"] == "grant_lease"][0]
    lease_id = grant["lease_id"]

    # 1. order_sent 也没有 tx_hash (传空)
    peer.send_order_sent(
        order_id="o_notx",
        lease_id=lease_id,
        tx_hash="",
        nonce=16,
        worst_case_wei=80000,
    )
    bridge.poll_once()

    # 2. order_outcome 同样没有 tx_hash
    peer.send_order_outcome(
        order_id="o_notx",
        result="success",
        gas_spent_wei=20000,
        tx_hash=None,
    )
    bridge.poll_once()

    # 3. 缺字段 fail-closed: 立即 revoke lease 并按 expired_unknown 全额记账
    revokes = [m for m in peer.read_msgs() if m["type"] == "revoke_lease"]
    assert len(revokes) == 1
    assert "MISSING_RECEIPT_OR_TX_HASH" in revokes[0]["reason"]
    assert bridge.gov.state.daily_gas_wei_used == 80000
    assert bridge.gov.state.expired_unknown_count == 1
    assert "o_notx" not in bridge.gov.state.pending_orders
