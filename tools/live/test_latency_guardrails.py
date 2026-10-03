"""Tests for latency guardrails:
1. Head anchor background refresh (--head-anchor-refresh {off, background}, --head-anchor-refresh-s)
2. Deduplicate reserve fsync (--dedupe-reserve-fsync {off, on}) + crash recovery identicalness
3. Event-driven await head in v2 guard path (--await-head-mode {poll, event})
4. Receipt poll interval (--receipt-poll-interval-s) and async post-settlement (--async-post-settlement {off, on})
"""
from __future__ import annotations

import copy
import dataclasses
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

from tools.live import _live_run_test_support as S
from tools.live import live_runner as lr
from tools.live import live_submitter as ls
from tools.live import governor as gov
from tools.live.governor import Governor, GovernorConfig
from tools.live.receipt_ledger import ReceiptLedger


# ===========================================================================
# 1. Config validation tests
# ===========================================================================
def test_config_validation_latency_guardrails(tmp_path: Path) -> None:
    env = S.Env(tmp_path)
    base_cfg = env.cfg("simulate")

    # head_anchor_refresh validation
    with pytest.raises(lr.ConfigError, match="--head-anchor-refresh must be"):
        lr.validate_config(dataclasses.replace(base_cfg, head_anchor_refresh="invalid"))

    # head_anchor_refresh_s validation (1 <= v <= 10)
    with pytest.raises(lr.ConfigError, match="--head-anchor-refresh-s must be between 1.0 and 10.0"):
        lr.validate_config(dataclasses.replace(base_cfg, head_anchor_refresh_s=0.5))
    with pytest.raises(lr.ConfigError, match="--head-anchor-refresh-s must be between 1.0 and 10.0"):
        lr.validate_config(dataclasses.replace(base_cfg, head_anchor_refresh_s=10.5))
    lr.validate_config(dataclasses.replace(base_cfg, head_anchor_refresh_s=1.0))
    lr.validate_config(dataclasses.replace(base_cfg, head_anchor_refresh_s=10.0))

    # dedupe_reserve_fsync validation
    with pytest.raises(lr.ConfigError, match="--dedupe-reserve-fsync must be"):
        lr.validate_config(dataclasses.replace(base_cfg, dedupe_reserve_fsync="bad"))
    lr.validate_config(dataclasses.replace(base_cfg, dedupe_reserve_fsync="on"))

    # await_head_mode validation
    with pytest.raises(lr.ConfigError, match="--await-head-mode must be"):
        lr.validate_config(dataclasses.replace(base_cfg, await_head_mode="bad"))
    lr.validate_config(dataclasses.replace(base_cfg, await_head_mode="event"))

    # receipt_poll_interval_s validation (0.1 <= v <= 1.0)
    with pytest.raises(lr.ConfigError, match="--receipt-poll-interval-s must be between 0.1 and 1.0"):
        lr.validate_config(dataclasses.replace(base_cfg, receipt_poll_interval_s=0.05))
    with pytest.raises(lr.ConfigError, match="--receipt-poll-interval-s must be between 0.1 and 1.0"):
        lr.validate_config(dataclasses.replace(base_cfg, receipt_poll_interval_s=1.5))
    lr.validate_config(dataclasses.replace(base_cfg, receipt_poll_interval_s=0.1))
    lr.validate_config(dataclasses.replace(base_cfg, receipt_poll_interval_s=1.0))

    # async_post_settlement validation
    with pytest.raises(lr.ConfigError, match="--async-post-settlement must be"):
        lr.validate_config(dataclasses.replace(base_cfg, async_post_settlement="bad"))
    lr.validate_config(dataclasses.replace(base_cfg, async_post_settlement="on"))


def test_submitter_config_validation_latency_guardrails(tmp_path: Path) -> None:
    # SubmitterConfig direct validation
    with pytest.raises(ls.SendRefused, match="dedupe_reserve_fsync must be"):
        ls.SubmitterConfig(out_dir=str(tmp_path), dedupe_reserve_fsync="invalid")

    with pytest.raises(ls.SendRefused, match="receipt_poll_interval_s must be between 0.1 and 1.0"):
        ls.SubmitterConfig(out_dir=str(tmp_path), receipt_poll_interval_s=0.05)
    with pytest.raises(ls.SendRefused, match="receipt_poll_interval_s must be between 0.1 and 1.0"):
        ls.SubmitterConfig(out_dir=str(tmp_path), receipt_poll_interval_s=1.1)

    c = ls.SubmitterConfig(out_dir=str(tmp_path), dedupe_reserve_fsync="on", receipt_poll_interval_s=0.2)
    assert c.dedupe_reserve_fsync == "on" and c.receipt_poll_interval_s == 0.2


# ===========================================================================
# 2. Head anchor background refresh tests
# ===========================================================================
class FakeAnchorTransport:
    def __init__(self, block_number: int = 77_000_000) -> None:
        self.block_number = block_number
        self.calls: List[Dict[str, Any]] = []
        self.closed = False
        self.fail = False

    def post(self, payload: Dict[str, Any]) -> ls.TransportResult:
        self.calls.append(dict(payload))
        if self.fail:
            return ls.TransportResult(500, None, "server error")
        return ls.TransportResult(200, {"jsonrpc": "2.0", "id": payload["id"], "result": hex(self.block_number)}, None)

    def close(self) -> None:
        self.closed = True


def test_head_anchor_refresh_default_off(tmp_path: Path) -> None:
    env = S.Env(tmp_path)
    r = env.runner("simulate", head_anchor_refresh="off", head_provider=lambda: 77_000_100)
    assert r._bg_anchor_refresher is None
    s = r.summary()
    assert "head_anchor_fallback_sync" not in s
    assert "head_anchor_refresh_ok" not in s


def test_head_anchor_refresh_background_uses_public_rpc_and_exits(tmp_path: Path) -> None:
    env = S.Env(tmp_path)
    anchor_transport = FakeAnchorTransport(block_number=77_000_100)
    feed_head = 77_000_105

    r = env.runner(
        "refuse",
        head_provider=lambda: feed_head,
        head_anchor_refresh="background",
        head_anchor_refresh_s=1.0,
        head_anchor_transport=anchor_transport,
    )
    assert r._bg_anchor_refresher is not None
    # Trigger one refresh manually or wait
    r._bg_anchor_refresher.refresh()
    assert len(anchor_transport.calls) >= 1
    # Ensure it didn't count against budgeted transport
    assert r.budget.calls == 0

    # Hot path provider head should use feed head without synchronous RPC
    ph = r._provider_head()
    assert ph == feed_head
    assert r.m.head_anchor_fallback_sync == 0

    # Summary reporting
    s = r.summary()
    assert s["head_anchor_fallback_sync"] == 0
    assert s["head_anchor_refresh_ok"] >= 1

    # Safe exit join
    r.finish()
    assert not r._bg_anchor_refresher.is_alive()
    assert anchor_transport.closed


def test_head_anchor_refresher_default_endpoint_is_public_rpc(tmp_path: Path) -> None:
    env = S.Env(tmp_path)
    # With head_provider: starts anchor thread on public RPC
    r = env.runner("simulate", head_anchor_refresh="background", head_provider=lambda: 77_000_100)
    assert r._bg_anchor_refresher is not None
    # Must use public read RPC, never fast read transport
    assert getattr(r._bg_anchor_refresher.reader.transport, "url", None) == "https://rpc.mainnet.chain.robinhood.com"
    r.finish()
    # Without head_provider (m5): does not start thread
    r_no = env.runner("simulate", head_anchor_refresh="background")
    assert r_no._bg_anchor_refresher is None
    r_no.finish()


def test_head_anchor_refresh_stale_fallback_sync(tmp_path: Path) -> None:
    env = S.Env(tmp_path)
    anchor_transport = FakeAnchorTransport(block_number=77_000_100)

    clock = ls.SimClock(mono=1000.0, epoch=1_800_000_000.0)
    node = S.FakeNode()
    node.clock = clock

    r = env.runner(
        "refuse",
        node=node,
        clock=clock,
        head_provider=lambda: 77_000_105,
        head_anchor_refresh="background",
        head_anchor_transport=anchor_transport,
    )
    r._bg_anchor_refresher.refresh()
    assert r._provider_head() == 77_000_105

    # Advance clock past PROVIDER_ANCHOR_MAX_AGE_S (30s)
    clock.advance(35.0)

    # Provider head should fail due to anchor age > 30s and fall back to sync
    assert r._provider_head() is None
    assert r.m.head_anchor_fallback_sync == 1

    # A sync head read should re-anchor
    head = r._head(need=77_000_100)
    assert head >= 77_000_100
    r.finish()


def test_head_anchor_refresh_thread_error_fallback_sync(tmp_path: Path) -> None:
    env = S.Env(tmp_path)
    anchor_transport = FakeAnchorTransport(block_number=77_000_100)
    anchor_transport.fail = True

    r = env.runner(
        "refuse",
        head_provider=lambda: 77_000_105,
        head_anchor_refresh="background",
        head_anchor_transport=anchor_transport,
    )
    r._bg_anchor_refresher.refresh()
    assert r._bg_anchor_refresher.has_error

    # Should fall back to sync and increment head_anchor_fallback_sync
    assert r._provider_head() is None
    assert r.m.head_anchor_fallback_sync == 1
    r.finish()


# ===========================================================================
# 3. Dedupe reserve fsync & Crash Recovery tests
# ===========================================================================
def test_dedupe_reserve_fsync_skips_persist_when_identical(tmp_path: Path) -> None:
    state_file = tmp_path / "gov_state" / "governor_state.json"
    state_file.parent.mkdir(parents=True, exist_ok=True)
    g = Governor(GovernorConfig(state_file=state_file, kill_switch_file=tmp_path / "kill"))

    # Initial reserve (persisted)
    g.reserve("order-1", 100_000, target_block=12345, worst_loss_usd=0.5, persist=True)
    mtime1 = state_file.stat().st_mtime_ns

    time.sleep(0.01)
    # Dedupe reserve (identical amount & target) -> persist=False
    g.reserve("order-1", 100_000, target_block=12345, worst_loss_usd=0.5, persist=False)
    mtime2 = state_file.stat().st_mtime_ns
    assert mtime1 == mtime2, "File must not be written when persist=False"

    # Non-identical amount -> persist=True
    time.sleep(0.01)
    g.reserve("order-1", 120_000, target_block=12345, worst_loss_usd=0.5, persist=True)
    mtime3 = state_file.stat().st_mtime_ns
    assert mtime3 > mtime2, "File must be written when amount changed"


def test_submitter_dedupe_reserve_logic(tmp_path: Path) -> None:
    def _make_signed(gas_limit: int, max_fee: int, nonce: int = 1) -> ls.SignedExecArb:
        return ls.SignedExecArb(
            raw=b"\x12",
            tx_hash=f"0x{nonce:064x}",
            nonce=nonce,
            to="0x" + "1" * 40,
            gas_limit=gas_limit,
            max_fee_per_gas=max_fee,
            max_priority_fee_per_gas=10,
            plan={},
        )

    env_on = S.Env(tmp_path / "on")
    r_on = env_on.runner("refuse", dedupe_reserve_fsync="on")
    sub_on = r_on.submitter._sub
    persists_on: List[bool] = []
    orig_res_on = sub_on.governor.reserve

    def mock_reserve_on(oid: str, gas: int, target_block: Optional[int] = None, worst_loss_usd: float = 0.0, persist: bool = True) -> None:
        persists_on.append(persist)
        return orig_res_on(oid, gas, target_block=target_block, worst_loss_usd=worst_loss_usd, persist=persist)

    sub_on.governor.reserve = mock_reserve_on
    sub_on._write_state()

    # Setup existing pending order in governor with gas=100_000, target=12345, worst_loss=0.5
    sub_on.governor.reserve("order-1", 100_000, target_block=12345, worst_loss_usd=0.5, persist=True)
    persists_on.clear()

    # Identical call (1000 * 100 = 100_000) -> should pass persist=False
    sub_on._check_caps_and_charge("order-1", _make_signed(1000, 100, nonce=1), "cd_hash_1", live=True)
    assert persists_on[-1] is False

    # Reset in_flight and replay protection between test charges
    sub_on.in_flight = None
    sub_on.seen_order_ids.clear()
    sub_on.seen_calldata_hashes.clear()
    sub_on._write_state()
    sub_on.governor.reserve("order-1", 100_000, target_block=12345, worst_loss_usd=0.5, persist=True)

    # Different amount (2000 * 100 = 200_000) -> should pass persist=True
    sub_on._check_caps_and_charge("order-1", _make_signed(2000, 100, nonce=2), "cd_hash_2", live=True)
    assert persists_on[-1] is True
    r_on.finish()

    # 2. dedupe_reserve_fsync="off"
    env_off = S.Env(tmp_path / "off")
    r_off = env_off.runner("refuse", dedupe_reserve_fsync="off")
    sub_off = r_off.submitter._sub
    sub_off._write_state()
    persists_off: List[bool] = []
    orig_res_off = sub_off.governor.reserve

    def mock_reserve_off(oid: str, gas: int, target_block: Optional[int] = None, worst_loss_usd: float = 0.0, persist: bool = True) -> None:
        persists_off.append(persist)
        return orig_res_off(oid, gas, target_block=target_block, worst_loss_usd=worst_loss_usd, persist=persist)

    sub_off.governor.reserve = mock_reserve_off

    sub_off.governor.reserve("order-2", 100_000, target_block=12345, worst_loss_usd=0.5, persist=True)
    persists_off.clear()

    # Identical call under OFF -> must still persist!
    sub_off._check_caps_and_charge("order-2", _make_signed(1000, 100, nonce=1), "cd_hash_3", live=True)
    assert persists_off[-1] is True
    r_off.finish()


def test_crash_recovery_identicalness_dedupe_reserve_fsync(tmp_path: Path) -> None:
    """Verifies that crashing before or after the deduplicated reserve yields identical state upon restart."""
    out_off = tmp_path / "off"
    out_on = tmp_path / "on"
    out_off.mkdir(); out_on.mkdir()

    cfg_off = ls.SubmitterConfig(out_dir=str(out_off), dedupe_reserve_fsync="off", mode="refuse")
    cfg_on = ls.SubmitterConfig(out_dir=str(out_on), dedupe_reserve_fsync="on", mode="refuse")

    state_off = tmp_path / "state_off" / "governor_state.json"
    state_on = tmp_path / "state_on" / "governor_state.json"
    state_off.parent.mkdir(parents=True, exist_ok=True)
    state_on.parent.mkdir(parents=True, exist_ok=True)

    g_off = Governor(GovernorConfig(state_file=state_off, kill_switch_file=tmp_path / "k1"))
    g_on = Governor(GovernorConfig(state_file=state_on, kill_switch_file=tmp_path / "k2"))

    # Step 1: First reserve (identical in both)
    g_off.reserve("O-1", 500_000, target_block=77000001, worst_loss_usd=0.2)
    g_on.reserve("O-1", 500_000, target_block=77000001, worst_loss_usd=0.2)

    # Crash Point A: Crash right before second reserve
    # Restart governor and check state
    g_off_restarted = Governor(GovernorConfig(state_file=state_off, kill_switch_file=tmp_path / "k1"))
    g_on_restarted = Governor(GovernorConfig(state_file=state_on, kill_switch_file=tmp_path / "k2"))
    assert g_off_restarted.state.orders_total == g_on_restarted.state.orders_total == 1
    assert g_off_restarted.state.daily_gas_wei_reserved == g_on_restarted.state.daily_gas_wei_reserved == 500_000
    assert g_off_restarted.state.pending_orders["O-1"]["target_block"] == g_on_restarted.state.pending_orders["O-1"]["target_block"] == 77000001

    # Step 2: Second reserve (identical parameters)
    # OFF mode persists, ON mode skips persist
    g_off.reserve("O-1", 500_000, target_block=77000001, worst_loss_usd=0.2, persist=True)
    g_on.reserve("O-1", 500_000, target_block=77000001, worst_loss_usd=0.2, persist=False)

    # Crash Point B: Crash right after second reserve
    g_off_restarted_b = Governor(GovernorConfig(state_file=state_off, kill_switch_file=tmp_path / "k1"))
    g_on_restarted_b = Governor(GovernorConfig(state_file=state_on, kill_switch_file=tmp_path / "k2"))
    assert g_off_restarted_b.state.orders_total == g_on_restarted_b.state.orders_total == 1
    assert g_off_restarted_b.state.daily_gas_wei_reserved == g_on_restarted_b.state.daily_gas_wei_reserved == 500_000
    assert g_off_restarted_b.state.pending_orders["O-1"]["target_block"] == g_on_restarted_b.state.pending_orders["O-1"]["target_block"] == 77000001
    assert g_off_restarted_b.state.pending_orders["O-1"]["gas_wei_estimate"] == g_on_restarted_b.state.pending_orders["O-1"]["gas_wei_estimate"] == 500_000


# ===========================================================================
# 4. Event-driven await head in v2 guard path tests
# ===========================================================================
def test_await_head_event_mode_in_v2_guard_path(tmp_path: Path) -> None:
    env = S.Env(tmp_path)
    feed_head_box = [77_000_000]

    node = S.FakeNode()
    clock = ls.RealClock()

    r = env.runner(
        "refuse",
        node=node,
        clock=clock,
        live_fast_path=True,
        executor_version="v2",
        v2_guard_replaces_gate=True,
        await_head_mode="event",
        max_head_wait_ms=500.0,
        head_provider=lambda: feed_head_box[0],
    )
    # Initial anchor
    r._note_head(77_000_000)

    # In a separate thread, advance head to 77_000_005 after 50ms
    def _advance() -> None:
        time.sleep(0.05)
        feed_head_box[0] = 77_000_005
        r.notify_head(77_000_005)

    th = threading.Thread(target=_advance)
    th.start()

    head, wait_ms, reached = r._await_head(quote_block=77_000_005, head=77_000_000)
    th.join()

    assert reached is True
    assert head >= 77_000_005
    assert wait_ms < 400.0  # woke up by event, not polling timeout


def test_await_head_event_mode_timeout_semantics(tmp_path: Path) -> None:
    env = S.Env(tmp_path)
    clock = ls.RealClock()
    node = S.FakeNode(block=77_000_000)
    r = env.runner(
        "refuse",
        node=node,
        clock=clock,
        live_fast_path=True,
        executor_version="v2",
        v2_guard_replaces_gate=True,
        await_head_mode="event",
        max_head_wait_ms=50.0,
        head_provider=lambda: 77_000_000,
    )
    r._note_head(77_000_000)

    # Target is ahead and never reached
    head, wait_ms, reached = r._await_head(quote_block=77_000_010, head=77_000_000)
    assert reached is False
    assert wait_ms >= 40.0


def test_await_head_event_mode_does_not_affect_non_v2(tmp_path: Path) -> None:
    env = S.Env(tmp_path)
    # v2_guard_replaces_gate is False -> should still use poll loop
    clock = ls.SimClock(mono=1000.0, epoch=1_800_000_000.0)
    node = S.FakeNode(block=77_000_000)
    node.clock = clock

    r = env.runner(
        "refuse",
        node=node,
        clock=clock,
        live_fast_path=False,
        v2_guard_replaces_gate=False,
        await_head_mode="event",
        max_head_wait_ms=100.0,
        head_poll_ms=25.0,
        head_provider=lambda: 77_000_000,
    )
    r._note_head(77_000_000)

    # Advances by poll steps on SimClock
    head, wait_ms, reached = r._await_head(quote_block=77_000_010, head=77_000_000)
    assert reached is False
    assert wait_ms >= 99.0
    assert len([c for c in node.calls if c["method"] == "eth_blockNumber"]) >= 4


# ===========================================================================
# 5. Async post-settlement and receipt polling interval tests
# ===========================================================================
def test_receipt_poll_interval_setting(tmp_path: Path) -> None:
    env = S.Env(tmp_path)
    r = env.runner("refuse", receipt_poll_interval_s=0.2)
    assert r.cfg.receipt_poll_interval_s == 0.2
    assert r.submitter._sub.cfg.receipt_poll_interval_s == 0.2


def test_async_post_settlement_awaits_before_next_send(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env = S.Env(tmp_path, mp=monkeypatch)
    node = S.FakeNode(nonce=0)
    node.auto_receipt = True
    send = S.FakeSend(node)

    # Set up live runner in window stage
    r = env.runner(
        "live",
        node=node,
        send=send,
        stage="window",
        max_orders=2,
        nonce_local=True,
        async_post_settlement="on",
    )
    r.startup()

    gate = threading.Event()
    events: List[str] = []
    original_verify = r._verify_local_nonce

    def slow_verify(oid: str) -> None:
        gate.wait(timeout=2.0)
        original_verify(oid)
        events.append("verify_done")

    monkeypatch.setattr(r, "_verify_local_nonce", slow_verify)

    orig_submit = r.submitter.submit
    order2_submitted = threading.Event()

    def tracking_submit(*args: Any, **kwargs: Any) -> Any:
        oid = kwargs.get("order_id") or (args[1] if len(args) > 1 else None)
        if oid == "T1_101":
            order2_submitted.set()
        events.append("submit")
        return orig_submit(*args, **kwargs)

    monkeypatch.setattr(r.submitter, "submit", tracking_submit)

    # First order
    order1 = S.make_order(idx=100, plan={"amountIn": 25_000_000})
    r.process_order(order1)
    assert r.m.sent == 1
    assert events == ["submit"]  # verify is still blocked by gate

    reached_submit = threading.Event()
    orig_sub_method = r._submit

    def hook_submit(*args: Any, **kwargs: Any) -> Any:
        reached_submit.set()
        return orig_sub_method(*args, **kwargs)

    monkeypatch.setattr(r, "_submit", hook_submit)

    # Start processing order2 in background thread
    order2 = S.make_order(idx=101, plan={"amountIn": 26_000_000})
    t = threading.Thread(target=lambda: r.process_order(order2))
    t.start()

    # Wait until order2 actually reaches _submit and blocks on _await_post_settlement
    assert reached_submit.wait(timeout=2.0)
    order2_submitted.wait(timeout=0.25)
    # Order 2 MUST NOT have submitted yet because gate is still closed!
    assert not order2_submitted.is_set(), f"Next send must not occur before verification completes, got {events}"
    assert events == ["submit"], f"Next send must not occur before verification completes, got {events}"

    # Now release verification gate
    gate.set()
    t.join(timeout=2.0)
    assert not t.is_alive()
    assert r.m.sent == 2
    assert events[:3] == ["submit", "verify_done", "submit"], f"Got events: {events}"
    r.finish()


def test_async_post_settlement_off_is_synchronous(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env = S.Env(tmp_path, mp=monkeypatch)
    node = S.FakeNode(nonce=0)
    node.auto_receipt = True
    send = S.FakeSend(node)

    r = env.runner(
        "live",
        node=node,
        send=send,
        stage="window",
        max_orders=1,
        nonce_local=True,
        async_post_settlement="off",
    )
    r.startup()

    called_threads: List[str] = []
    orig_verify = r._verify_local_nonce

    def track_verify(oid: str) -> None:
        called_threads.append(threading.current_thread().name)
        orig_verify(oid)

    monkeypatch.setattr(r, "_verify_local_nonce", track_verify)

    order1 = S.make_order(idx=100)
    r.process_order(order1)
    assert len(called_threads) == 1
    assert called_threads[0] == threading.current_thread().name, "When off, post settlement must run on the calling thread"
    r.finish()


def test_async_post_settlement_nonce_mismatch_halts_and_prevents_send(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env = S.Env(tmp_path, mp=monkeypatch)
    node = S.FakeNode(nonce=0)
    node.auto_receipt = True
    send = S.FakeSend(node)

    r = env.runner(
        "live",
        node=node,
        send=send,
        stage="window",
        max_orders=2,
        nonce_local=True,
        async_post_settlement="on",
    )
    r.startup()

    # After first order sends with nonce 0, change node nonce to 99 so verification sees on-chain 99 > local 1
    node.nonce = 99

    # Start order 1
    order1 = S.make_order(idx=100, plan={"amountIn": 25_000_000})
    r.process_order(order1)

    # Wait for post settlement to halt the runner
    r._await_post_settlement()
    assert r.submitter.halted
    assert "nonce_mismatch" in str(r.stop_reason)

    # Attempt order 2 -> must not be sent
    order2 = S.make_order(idx=101, plan={"amountIn": 26_000_000})
    r.process_order(order2)
    assert r.m.sent == 1  # Only 1 sent, second was halted
    r.finish()


# ---------------------------------------------------------------------------
# Detailed review fix1 tests (F1, F2, m1-m6)
# ---------------------------------------------------------------------------
class FakePipelineForFeed:
    def __init__(self, head: int) -> None:
        self.head = head

    def current_feed_head(self) -> Optional[int]:
        return self.head


def test_F1_event_mode_engine_feed_arrival_wakes_faster_or_equal_to_poll(tmp_path: Path) -> None:
    """F1: Real Engine / feed callback path (NO manual notify_head calls).
    Feed advances after 80 ms from 77_000_000 to 77_000_005.
    event mode wait must be <= poll mode wait, reached must be True."""
    def run_with_mode(mode: str) -> Tuple[bool, float]:
        env = S.Env(tmp_path / mode)
        node = S.FakeNode(block=77_000_000)
        pipe = FakePipelineForFeed(77_000_000)
        r = env.runner(
            "refuse",
            node=node,
            clock=ls.RealClock(),
            live_fast_path=True,
            executor_version="v2",
            v2_guard_replaces_gate=True,
            await_head_mode=mode,
            max_head_wait_ms=1500.0,
            head_provider=pipe.current_feed_head,
        )
        r._note_head(77_000_000)

        def advance() -> None:
            time.sleep(0.08)
            pipe.head = 77_000_005

        th = threading.Thread(target=advance)
        th.start()
        t0 = time.monotonic()
        head, wait_ms, reached = r._await_head(quote_block=77_000_005, head=77_000_000)
        el = (time.monotonic() - t0) * 1000.0
        th.join()
        r.finish()
        return reached, el

    reached_poll, el_poll = run_with_mode("poll")
    reached_event, el_event = run_with_mode("event")
    assert reached_poll is True and el_poll < 600.0
    assert reached_event is True and el_event < 600.0
    assert el_event <= el_poll + 150.0


def test_F1_event_mode_abandons_wait_when_order_expires_like_poll(tmp_path: Path) -> None:
    """F1: Order expires in 0.15s, while max_head_wait_ms is 1500ms.
    Both event and poll must abandon the wait promptly and set _head_wait_expired=True."""
    for mode in ("poll", "event"):
        env = S.Env(tmp_path / mode)
        node = S.FakeNode(block=77_000_000)
        pipe = FakePipelineForFeed(77_000_000)
        r = env.runner(
            "refuse",
            node=node,
            clock=ls.RealClock(),
            live_fast_path=True,
            executor_version="v2",
            v2_guard_replaces_gate=True,
            await_head_mode=mode,
            max_head_wait_ms=1500.0,
            head_provider=pipe.current_feed_head,
        )
        t0 = time.monotonic()
        head, wait_ms, reached = r._await_head(
            quote_block=77_000_005, head=77_000_000, expires_epoch=r.clock.utc_epoch() + 0.15
        )
        el = (time.monotonic() - t0) * 1000.0
        assert reached is False
        assert r._head_wait_expired is True
        assert el < 600.0, f"mode {mode} did not abandon expired order promptly ({el} ms)"
        r.finish()


def test_F1_event_mode_feed_stalled_rpc_advances(tmp_path: Path) -> None:
    """F1: Feed stalled at 77_000_000, but public RPC reaches 77_000_005.
    event mode must fall back to checking RPC and reach target."""
    env = S.Env(tmp_path)
    node = S.FakeNode(block=77_000_000)
    pipe = FakePipelineForFeed(77_000_000)
    r = env.runner(
        "refuse",
        node=node,
        clock=ls.RealClock(),
        live_fast_path=True,
        executor_version="v2",
        v2_guard_replaces_gate=True,
        await_head_mode="event",
        max_head_wait_ms=500.0,
        head_provider=pipe.current_feed_head,
    )
    r._note_head(77_000_000)

    def rpc_advance() -> None:
        time.sleep(0.1)
        node.block = 77_000_005

    th = threading.Thread(target=rpc_advance)
    th.start()
    head, wait_ms, reached = r._await_head(quote_block=77_000_005, head=77_000_000)
    th.join()
    assert reached is True
    assert head >= 77_000_005
    r.finish()


def test_F1_event_mode_without_head_provider_matches_poll(tmp_path: Path) -> None:
    """F1: Without head_provider, event mode falls back to RPC just like poll."""
    res = {}
    for mode in ("poll", "event"):
        env = S.Env(tmp_path / mode)
        node = S.FakeNode(block=77_000_000)
        r = env.runner(
            "refuse",
            node=node,
            clock=ls.RealClock(),
            live_fast_path=True,
            executor_version="v2",
            v2_guard_replaces_gate=True,
            await_head_mode=mode,
            max_head_wait_ms=500.0,
            head_poll_ms=25.0,
        )

        def arrive() -> None:
            time.sleep(0.1)
            node.block = 77_000_005

        th = threading.Thread(target=arrive)
        th.start()
        head, wait_ms, reached = r._await_head(quote_block=77_000_005, head=77_000_000)
        th.join()
        res[mode] = reached
        r.finish()
    assert res["poll"] is True
    assert res["event"] is True


def test_F2_async_next_order_uses_refreshed_balance_eoa_floor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """F2: Order 2 must be evaluated against the balance from AFTER the refresh it waits for.
    If post-settlement balance is below EOA floor, order 2 is refused in both on and off modes."""
    def run_mode(mode: str) -> int:
        env = S.Env(tmp_path / mode, mp=monkeypatch)
        node = S.FakeNode(nonce=0)
        node.auto_receipt = True
        send = S.FakeSend(node)
        r = env.runner(
            "live",
            node=node,
            send=send,
            stage="window",
            max_orders=2,
            nonce_local=True,
            async_post_settlement=mode,
            balance_cache=True,
            balance_transport=node,
        )
        r.startup()
        floor = r.gov_floor_wei
        low = floor + 10**12  # Gas for order 2 will bring balance below floor
        node.on_receipt_poll = lambda h: setattr(node, "balance", low)

        # Order 1 sends
        r.process_order(S.make_order(idx=100, plan={"amountIn": 25_000_000}))
        # Order 2 evaluates and should be refused
        r.process_order(S.make_order(idx=101, plan={"amountIn": 26_000_000}))
        r.finish()
        return r.m.sent

    sent_off = run_mode("off")
    sent_on = run_mode("on")
    assert sent_off == 1
    assert sent_on == 1


def test_m1_worker_base_exception_latched_and_blocks_further_sends(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """m1: BaseException (e.g. SystemExit) in post-settlement worker is caught, latched,
    and blocks order 2. Also, if caller swallows exception, order 3 is STILL blocked."""
    env = S.Env(tmp_path, mp=monkeypatch)
    node = S.FakeNode(nonce=0)
    node.auto_receipt = True
    send = S.FakeSend(node)
    r = env.runner("live", node=node, send=send, stage="window", max_orders=3, nonce_local=True, async_post_settlement="on")
    r.startup()

    def die(oid: str) -> None:
        raise SystemExit("worker killed")

    r._after_settlement = die  # type: ignore[assignment]
    r.process_order(S.make_order(idx=100, plan={"amountIn": 25_000_000}))
    assert r.m.sent == 1

    # Second order should fail closed and not send
    try:
        r.process_order(S.make_order(idx=101, plan={"amountIn": 26_000_000}))
    except BaseException:
        pass
    assert r.m.sent == 1

    # Caller swallowed exception; third order MUST STILL not be sent (error latched)
    try:
        r.process_order(S.make_order(idx=102, plan={"amountIn": 27_000_000}))
    except BaseException:
        pass
    assert r.m.sent == 1
    r.finish()
    assert r.exit_code == lr.EXIT_FAULT


def test_m1_worker_exception_raises_and_blocks_further_sends(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """m1 / M01 / M02: standard Exception in worker is captured and re-raised by _await_post_settlement, blocking next send."""
    env = S.Env(tmp_path, mp=monkeypatch)
    node = S.FakeNode(nonce=0)
    node.auto_receipt = True
    send = S.FakeSend(node)
    r = env.runner("live", node=node, send=send, stage="window", max_orders=2, nonce_local=True, async_post_settlement="on")
    r.startup()

    def fail_check(oid: str) -> None:
        raise RuntimeError("worker exception")

    r._after_settlement = fail_check  # type: ignore[assignment]
    r.process_order(S.make_order(idx=100, plan={"amountIn": 25_000_000}))
    assert r.m.sent == 1

    # Second order must raise RuntimeError and NOT send
    with pytest.raises(RuntimeError, match="worker exception"):
        r.process_order(S.make_order(idx=101, plan={"amountIn": 26_000_000}))
    assert r.m.sent == 1
    r.finish()


def test_m1_thread_start_failure_does_not_hang(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """m1: If Thread.start fails, finish() must not hang waiting on done."""
    env = S.Env(tmp_path, mp=monkeypatch)
    node = S.FakeNode(nonce=0)
    node.auto_receipt = True
    send = S.FakeSend(node)
    r = env.runner("live", node=node, send=send, stage="window", max_orders=2, nonce_local=True, async_post_settlement="on")
    r.startup()

    real_start = threading.Thread.start

    def fail_start(self: threading.Thread) -> None:
        if self.name.startswith("post-settle"):
            raise RuntimeError("can't start new thread")
        return real_start(self)

    monkeypatch.setattr(threading.Thread, "start", fail_start)
    with pytest.raises(RuntimeError, match="can't start new thread"):
        r.process_order(S.make_order(idx=100, plan={"amountIn": 25_000_000}))

    # finish() must complete within 2s without hanging
    monkeypatch.setattr(threading.Thread, "start", real_start)
    done = threading.Event()
    th = threading.Thread(target=lambda: (r.finish(), done.set()))
    th.start()
    assert done.wait(2.0), "finish() hung after thread start failure"
    assert r.exit_code == lr.EXIT_FAULT


def test_m2_concurrent_node_post_peak_is_one(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """m2: Background check and main thread executor do not execute concurrent node.post calls."""
    env = S.Env(tmp_path, mp=monkeypatch)
    node = S.FakeNode(nonce=0)
    node.auto_receipt = True
    send = S.FakeSend(node)
    r = env.runner("live", node=node, send=send, stage="window", max_orders=2, nonce_local=True, async_post_settlement="on")
    r.startup()

    lock = threading.Lock()
    cur, peak = [0], [0]
    orig_post = node.post

    def post(payload: Dict[str, Any]) -> Any:
        with lock:
            cur[0] += 1
            peak[0] = max(peak[0], cur[0])
        try:
            if payload.get("method") == "eth_getTransactionCount":
                time.sleep(0.05)
            return orig_post(payload)
        finally:
            with lock:
                cur[0] -= 1

    node.post = post  # type: ignore[assignment]
    r.process_order(S.make_order(idx=100, plan={"amountIn": 25_000_000}))
    t = threading.Thread(target=lambda: r.process_order(S.make_order(idx=101, plan={"amountIn": 26_000_000})))
    t.start()
    t.join(5.0)
    r.finish()
    assert peak[0] == 1, f"peak concurrent node.post was {peak[0]}, expected 1"


def test_m2_temporary_429_does_not_halt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """m2: FastRateLimited during nonce check retries and succeeds, not halting."""
    env = S.Env(tmp_path, mp=monkeypatch)
    node = S.FakeNode(nonce=0)
    node.auto_receipt = True
    send = S.FakeSend(node)
    r = env.runner("live", node=node, send=send, stage="window", max_orders=1, nonce_local=True, async_post_settlement="on")
    r.startup()

    calls = [0]
    orig_nonce = r.chain.nonce

    def flaky_nonce(addr: str, tag: str) -> int:
        calls[0] += 1
        if calls[0] <= 2:
            raise lr.fast_read.FastRateLimited("temporary rate limit")
        return orig_nonce(addr, tag)

    monkeypatch.setattr(r.chain, "nonce", flaky_nonce)
    r.process_order(S.make_order(idx=100, plan={"amountIn": 25_000_000}))
    r.finish()
    assert r.submitter.halted is None
    assert r.exit_code == lr.EXIT_OK


def test_m3_nonce_check_failure_leaves_no_reservation_residue(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """m3: When nonce check fails, order 2 in _submit aborts before ledger.register_order and leaves no reservation."""
    env = S.Env(tmp_path, mp=monkeypatch)
    node = S.FakeNode(nonce=0)
    node.auto_receipt = True
    send = S.FakeSend(node)
    r = env.runner("live", node=node, send=send, stage="window", max_orders=2, nonce_local=True, async_post_settlement="on")
    r.startup()

    gate = threading.Event()
    orig_after = r._after_settlement

    def slow_after(oid: str) -> None:
        gate.wait(5.0)
        node.nonce = 99
        orig_after(oid)

    r._after_settlement = slow_after  # type: ignore[assignment]
    r.process_order(S.make_order(idx=100, plan={"amountIn": 25_000_000}))

    registered: List[str] = []
    orig_reg = r.ledger.register_order

    def hook_reg(oid: str, **kw: Any) -> None:
        registered.append(oid)
        return orig_reg(oid, **kw)

    monkeypatch.setattr(r.ledger, "register_order", hook_reg)
    th = threading.Thread(target=lambda: r.process_order(S.make_order(idx=101, plan={"amountIn": 26_000_000})))
    th.start()
    time.sleep(0.1)
    gate.set()
    th.join(5.0)
    r.finish()

    assert not any("101" in oid for oid in registered), f"order 101 was registered: {registered}"
    assert not any("101" in k for k in r.governor.state.pending_orders)
    assert r.stop_reason == "nonce_mismatch_halt"


def test_m4_dedupe_reserve_crash_recovery_with_ttl_expiry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """m4: register->charge > TTL scenario recovers consistently on vs off."""
    clock = {"t": 1_800_000_000.0}
    monkeypatch.setattr(gov.time, "time", lambda: clock["t"])

    def run(persist: bool) -> Dict[str, Any]:
        sf = tmp_path / f"p{persist}" / "governor_state.json"
        sf.parent.mkdir(parents=True)
        g = gov.Governor(gov.GovernorConfig(state_file=sf, kill_switch_file=tmp_path / "k"))
        g.reserve("O1", 500_000, 7, worst_loss_usd=0.2)
        clock["t"] += 200.0  # > reservation_ttl_seconds
        g.reserve("O1", 500_000, 7, worst_loss_usd=0.2, persist=persist)
        g2 = gov.Governor(gov.GovernorConfig(state_file=sf, kill_switch_file=tmp_path / "k"))
        clock["t"] -= 200.0
        return {"pending": sorted(g2.state.pending_orders), "reserved": g2.state.daily_gas_wei_reserved}

    off, on = run(True), run(False)
    assert off == on


def test_m5_anchor_hourly_rate_limit(tmp_path: Path) -> None:
    """m5: HeadAnchorRefresher enforces max_per_hour and marks has_error when exceeded."""
    env = S.Env(tmp_path)
    transport = FakeAnchorTransport(block_number=77_000_100)
    refresher = lr.HeadAnchorRefresher(ls.Reader(transport), on_anchor=lambda b, s: None, max_per_hour=3)
    for _ in range(3):
        assert refresher.refresh() == 77_000_100
        assert not refresher.has_error
    # 4th call exceeds hourly limit
    assert refresher.refresh() is None
    assert refresher.has_error
    assert refresher.last_error == "hour_limit_exceeded"


def test_m11_receipt_min_interval_floor() -> None:
    # M11: RECEIPT_MIN_INTERVAL lower bound must be >= 0.1
    assert ls.RECEIPT_MIN_INTERVAL >= 0.1


def test_m06_anchor_never_reads_through_paid_fast_endpoint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tools.live.test_engine import FAST_URL

    posted_urls: List[str] = []

    def mock_post(self: Any, payload: Dict[str, Any]) -> ls.TransportResult:
        posted_urls.append(getattr(self, "url", ""))
        return ls.TransportResult(200, {"jsonrpc": "2.0", "id": payload["id"], "result": hex(77_000_100)}, None)

    monkeypatch.setattr(ls.HttpTransport, "post", mock_post)
    env = S.Env(tmp_path)
    fast_node = S.FakeNode()
    r = env.runner(
        "refuse",
        env={"FAST_URL_VAR": FAST_URL},
        fast_transport=fast_node,
        fast_read_endpoint_env="FAST_URL_VAR",
        head_provider=lambda: 77_000_101,
        head_anchor_refresh="background",
        head_anchor_transport=None,
    )
    assert r.fast_limiter is not None
    assert r._bg_anchor_refresher.refresh() == 77_000_100
    assert len(fast_node.calls) == 0, "Anchor read went through fast endpoint"
    assert posted_urls and posted_urls[-1].startswith("https://rpc.mainnet.chain.robinhood.com")
    r.finish()


def test_m08_dead_anchor_thread_falls_back_to_sync(tmp_path: Path) -> None:
    env = S.Env(tmp_path)
    r2 = env.runner(
        "refuse",
        head_provider=lambda: 77_000_101,
        head_anchor_refresh="background",
        head_anchor_transport=FakeAnchorTransport(77_000_100),
    )
    r2._bg_anchor_refresher.refresh()
    assert r2._provider_head() == 77_000_101
    r2._bg_anchor_refresher._stop.set()
    r2._bg_anchor_refresher._thread.join(2.0)
    assert not r2._bg_anchor_refresher.is_alive()
    assert r2._provider_head() is None
    assert r2.m.head_anchor_fallback_sync >= 1
    r2.finish()


def test_m18_anchor_thread_does_not_lower_max_head(tmp_path: Path) -> None:
    env = S.Env(tmp_path)
    r3 = env.runner("refuse", head_provider=lambda: 77_000_200)
    r3._max_head = 77_000_200
    r3._on_bg_anchor(77_000_100, time.monotonic())
    assert r3._max_head == 77_000_200
    r3.finish()


def test_m09_event_mode_timeout_strictly_bounded(tmp_path: Path) -> None:
    env = S.Env(tmp_path)
    node_lag = S.FakeNode(block=77_000_000)
    r4 = env.runner(
        "refuse",
        node=node_lag,
        clock=ls.RealClock(),
        live_fast_path=True,
        executor_version="v2",
        v2_guard_replaces_gate=True,
        await_head_mode="event",
        max_head_wait_ms=100.0,
        head_provider=lambda: 77_000_000,
    )
    t0 = time.monotonic()
    r4._await_head(quote_block=77_000_010, head=77_000_000)
    elapsed = (time.monotonic() - t0) * 1000.0
    assert elapsed < 190.0, f"event mode wait took {elapsed}ms (>190ms), likely limit doubled"
    r4.finish()


def test_m10_receipt_poll_interval_applied(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env = S.Env(tmp_path, mp=monkeypatch)
    node_rec = S.FakeNode(nonce=0)
    node_rec.auto_receipt = False
    send_rec = S.FakeSend(node_rec)
    r5 = env.runner(
        "live",
        node=node_rec,
        send=send_rec,
        stage="window",
        max_orders=1,
        nonce_local=True,
        receipt_poll_interval_s=0.1,
        receipt_timeout_s=1.0,
        max_rpc_calls=500,
    )
    r5.startup()
    polls = [0]
    node_rec.on_receipt_poll = lambda h: polls.__setitem__(0, polls[0] + 1)
    r5.process_order(S.make_order(idx=100, plan={"amountIn": 25_000_000}))
    assert polls[0] >= 5, f"receipt poll interval 0.1 did not produce frequent polls ({polls[0]})"
    r5.finish()


def test_m16_anchor_refresh_rejects_non_positive_block() -> None:
    from tools.live.live_runner import HeadAnchorRefresher

    class ZeroReader:
        def call(self, method: str, *args):  # noqa: ARG002
            return "0x0"

    anchors = []
    refresher = HeadAnchorRefresher(
        reader=ZeroReader(),  # type: ignore
        on_anchor=lambda bn, t: anchors.append((bn, t)),
        refresh_interval_s=1.0,
        max_per_hour=1000,
        clock=ls.RealClock(),
    )
    res = refresher.refresh()
    assert res is None
    assert refresher.has_error is True
    assert refresher.refresh_failed == 1
    assert refresher.last_error == "ValueError"
    assert len(anchors) == 0



