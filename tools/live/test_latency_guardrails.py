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


# ===========================================================================
# 6. Review Round 2 Fixes & Mutation Witnesses
# ===========================================================================

def test_r2_default_off_implausible_feed_head_does_not_poison_max_head(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tools.live.test_engine import EE, L2_HEAD

    class _Pipe:
        def __init__(self, head: int) -> None:
            self.feed_head = head

        def current_feed_head(self) -> int:
            return self.feed_head

    ee = EE(tmp_path, monkeypatch)
    eng = ee.started("refuse")
    eng._pipeline = _Pipe(L2_HEAD + 100_000)
    r = eng.runner
    r._note_head(L2_HEAD)
    before = r._max_head
    assert r._provider_head() is None and r.m.head_provider_rejected == 1
    head = r._head()
    eng.on_shutdown_begin()
    assert r._max_head == before and head == before, f"_max_head {before} -> {r._max_head}; _head() = {head}"


def test_r2b_default_off_pipeline_hook_does_not_poison_max_head(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tools.live.test_engine import EE, L2_HEAD

    class _Pipe:
        def __init__(self, head: int) -> None:
            self.feed_head = head

        def current_feed_head(self) -> int:
            return self.feed_head

        def on_new_head(self, n: int, ns: int) -> None:
            self.feed_head = n

    ee = EE(tmp_path, monkeypatch)
    eng = ee.started("refuse")
    pipe = _Pipe(L2_HEAD)
    eng.on_started(pipe, None)
    r = eng.runner
    r._note_head(L2_HEAD)
    pipe.on_new_head(L2_HEAD + 100_000, time.monotonic_ns())
    got = r._max_head
    eng.on_shutdown_begin()
    assert got == L2_HEAD, f"_max_head became {got} without plausibility check"


def _create_test_runner(tmp_path: Path, mp: pytest.MonkeyPatch, *, async_mode: str = "off", max_orders: int = 3, **over: Any):
    env = S.Env(tmp_path, mp=mp)
    node = S.FakeNode(nonce=0)
    node.auto_receipt = True
    send = S.FakeSend(node)
    over.setdefault("max_rpc_calls", 500)
    r = env.runner("live", node=node, send=send, stage="window", max_orders=max_orders, nonce_local=True, async_post_settlement=async_mode, **over)
    r.startup()
    return env, node, send, r


def test_r1_off_mode_halted_submitter_ends_run_with_exit_code_4(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env, node, send, r = _create_test_runner(tmp_path, monkeypatch, async_mode="off", max_orders=1)
    r.submitter._sub._halt("test_halt")
    r.process_order(S.make_order(idx=100, plan={"amountIn": 25_000_000}))
    assert len(send.payloads) == 0
    assert (r.exit_code, r.stop_reason) == (lr.EXIT_FAULT, "submitter_halted")
    r.finish()


def test_r1_off_mode_stop_requested_during_evaluation_still_sends(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env, node, send, r = _create_test_runner(tmp_path, monkeypatch, async_mode="off", max_orders=1)
    node.call_hook = lambda tx, blk: (r.request_stop("shutdown"), None)[1]
    r.process_order(S.make_order(idx=100, plan={"amountIn": 25_000_000}))
    assert len(send.payloads) == 1
    r.finish()


def test_r1_off_mode_fault_does_not_overwrite_earlier_stop_reason(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env, node, send, r = _create_test_runner(tmp_path, monkeypatch, async_mode="off", max_orders=1)
    r.request_stop("max_orders_reached")
    r._fault("x")
    assert (r.stop_reason, r.exit_code) == ("max_orders_reached", lr.EXIT_FAULT)
    r.finish()


def test_r4_notify_head_returns_fast_during_slow_rpc(tmp_path: Path) -> None:
    import statistics

    env = S.Env(tmp_path)
    node = S.FakeNode(block=77_000_000)
    r = env.runner("refuse", node=node, clock=ls.RealClock(), live_fast_path=True, executor_version="v2",
                   v2_guard_replaces_gate=True, await_head_mode="event", max_head_wait_ms=1500.0, head_poll_ms=20.0)
    r._note_head(77_000_000)
    orig = node.post

    def slow(payload: Dict[str, Any]) -> Any:
        if payload.get("method") == "eth_blockNumber":
            threading.Event().wait(0.4)
        return orig(payload)

    node.post = slow  # type: ignore[assignment]
    th = threading.Thread(target=lambda: r._await_head(quote_block=77_000_005, head=77_000_000, expires_epoch=None))
    th.start()
    time.sleep(0.15)
    samples: List[float] = []
    for _ in range(10):
        t0 = time.monotonic()
        r.notify_head(77_000_001)
        samples.append((time.monotonic() - t0) * 1000.0)
    r.request_stop("test")
    th.join(5.0)
    med_ms = statistics.median(samples)
    assert med_ms <= 5.0, f"notify_head blocked median {med_ms:.2f} ms (> 5ms); samples={samples}"


def test_dedupe_reserve_full_field_comparison_non_tautological(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env = S.Env(tmp_path, mp=monkeypatch)
    node = S.FakeNode()
    send = S.FakeSend(node)
    r = env.runner("live", node=node, send=send, stage="window", dedupe_reserve_fsync="on", max_orders=2)
    r.startup()
    sub = r.submitter._sub
    g = r.governor
    oid = "TEST_ORDER_DEDUPE"
    g.reserve(oid, 500_000, 77_000_010, worst_loss_usd=0.2, persist=True)

    persists = []
    orig_reserve = g.reserve

    def mock_reserve(order_id: str, gas_wei: int, target_block: Optional[int] = None, worst_loss_usd: Optional[float] = None, persist: bool = True, **kw: Any) -> None:
        persists.append(persist)
        return orig_reserve(order_id, gas_wei, target_block, worst_loss_usd=worst_loss_usd, persist=persist, **kw)

    monkeypatch.setattr(g, "reserve", mock_reserve)

    class DummySigned:
        gas_limit = 50_000
        max_fee_per_gas = 10
        tx_hash = "0x" + "11" * 32
        nonce = 0

    class OrderDifferentTarget:
        target_block = 77_000_020
        worst_loss_usd = 0.2

    sub._check_caps_and_charge(oid, DummySigned(), "0x" + "22" * 32, live=True, order=OrderDifferentTarget())
    assert len(persists) == 1 and persists[0] is True, f"Target block changed but persist was {persists[0]}"

    persists.clear()
    sub.in_flight = None
    sub.seen_order_ids.clear()
    sub.seen_calldata_hashes.clear()
    sub._write_state()

    class OrderIdentical:
        target_block = 77_000_020
        worst_loss_usd = 0.2

    sub._check_caps_and_charge(oid, DummySigned(), "0x" + "33" * 32, live=True, order=OrderIdentical())
    assert len(persists) == 1 and persists[0] is False, f"All fields identical but persist was {persists[0]}"


def test_dedupe_crash_recovery_submitter_layer_identicalness(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def simulate_crash_recovery(dedupe_flag: str) -> Dict[str, Any]:
        p = tmp_path / f"layer_{dedupe_flag}"
        env = S.Env(p, mp=monkeypatch)
        node = S.FakeNode(nonce=5)
        send = S.FakeSend(node)
        r = env.runner("live", node=node, send=send, stage="window", dedupe_reserve_fsync=dedupe_flag, max_orders=1)
        r.startup()
        o = S.make_order(idx=100, plan={"amountIn": 25_000_000})
        r.process_order(o)
        sub = r.submitter._sub
        state_file = Path(sub._state_path)
        gov_file = r.governor.config.state_file
        ledger_file = r.ledger.log_path

        sub_data = json.loads(state_file.read_text()) if state_file.exists() else {}
        gov_data = json.loads(gov_file.read_text()) if gov_file.exists() else {}
        ledger_data = [json.loads(line) for line in ledger_file.read_text().splitlines()] if ledger_file.exists() else []

        flight = sub_data.get("in_flight") or {}
        norm_flight = {k: v for k, v in flight.items() if k != "tx_hash"}

        r.finish()
        return {
            "n_sent": sub_data.get("n_sent"),
            "seen": sub_data.get("seen_order_ids"),
            "flight_norm": norm_flight,
            "gov_reserved": gov_data.get("daily_gas_wei_reserved"),
            "gov_used": gov_data.get("daily_gas_wei_used"),
            "ledger_entries": len(ledger_data),
        }

    off_view = simulate_crash_recovery("off")
    on_view = simulate_crash_recovery("on")
    assert off_view == on_view, f"Recovery views differ: off={off_view}, on={on_view}"


# --- Mutation Killers N01, N05, N06, N07, N08, N10, N14, N15 ---

def test_n01_fresh_balance_drop_detected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env, node, send, r = _create_test_runner(tmp_path, monkeypatch, async_mode="on", max_orders=2)

    captured_bals = []
    orig_sub = r.submitter.submit

    def mock_submit(*a: Any, **kw: Any) -> Any:
        captured_bals.append(kw.get("eoa_balance_wei"))
        return orig_sub(*a, **kw)

    monkeypatch.setattr(r.submitter, "submit", mock_submit)

    class FakeBalCache:
        def __init__(self) -> None:
            self.seq = [2 * 10**18, 2 * 10**18, 2 * 10**18, 3 * 10**18]

        def get_balance(self) -> int:
            if self.seq:
                return self.seq.pop(0)
            return 3 * 10**18

        def update(self, val: int) -> None:
            pass

        def refresh(self) -> None:
            pass

        def stats(self) -> Dict[str, Any]:
            return {}

    r._balance_cache = FakeBalCache()  # type: ignore

    r.process_order(S.make_order(idx=100, plan={"amountIn": 25_000_000}))

    r.submitter._sub.in_flight = None
    r.submitter._sub._write_state()
    r.process_order(S.make_order(idx=101, plan={"amountIn": 26_000_000}))

    assert len(captured_bals) == 2
    assert captured_bals[1] == 3 * 10**18, f"Order 2 did not use fresh balance: {captured_bals[1]}"
    r.finish()


def test_n05_engine_hooks_pipeline_on_new_head(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tools.live.test_engine import EE

    class _Pipe:
        def __init__(self, head: int) -> None:
            self.feed_head = head

        def current_feed_head(self) -> int:
            return self.feed_head

        def on_new_head(self, n: int, ns: int) -> None:
            self.feed_head = n

    ee = EE(tmp_path, monkeypatch)
    eng = ee.started("refuse")
    pipe = _Pipe(77_000_000)
    eng.on_started(pipe, None)
    notified = []
    orig_notify = eng.runner.notify_head
    eng.runner.notify_head = lambda h=None: (notified.append(h), orig_notify(h))[1]  # type: ignore
    pipe.on_new_head(77_000_003, time.monotonic_ns())
    eng.on_shutdown_begin()
    assert 77_000_003 in notified, "pipeline on_new_head hook did not call runner.notify_head"


def test_final7_m2_engine_on_new_head_notifies_before_and_after_and_on_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tools.live.test_engine import EE
    events = []

    class _Pipe:
        def __init__(self) -> None:
            self.fail = False

        def on_new_head(self, n: int, ns: int) -> None:
            events.append(("pipe_on_new_head", n))
            if self.fail:
                raise RuntimeError("pipe error")

    ee = EE(tmp_path, monkeypatch)
    eng = ee.started("refuse")
    pipe = _Pipe()
    eng.on_started(pipe, None)

    orig_notify = eng.runner.notify_head
    eng.runner.notify_head = lambda h=None: (events.append(("notify_head", h)), orig_notify(h))[1]  # type: ignore

    # 1. Normal execution: notify_head before and after
    events.clear()
    pipe.on_new_head(77_000_010, time.monotonic_ns())
    assert events == [
        ("notify_head", 77_000_010),
        ("pipe_on_new_head", 77_000_010),
        ("notify_head", 77_000_010),
    ]

    # 2. When orig_on_new_head raises exception: both notify_head are still called (before and after in finally)
    events.clear()
    pipe.fail = True
    with pytest.raises(RuntimeError, match="pipe error"):
        pipe.on_new_head(77_000_011, time.monotonic_ns())
    assert events == [
        ("notify_head", 77_000_011),
        ("pipe_on_new_head", 77_000_011),
        ("notify_head", 77_000_011),
    ]
    eng.on_shutdown_begin()


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_n06_worker_base_exception_faults_runner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env, node, send, r = _create_test_runner(tmp_path, monkeypatch, async_mode="on", max_orders=1)

    def die(oid: str) -> None:
        raise SystemExit("worker killed")

    r._after_settlement = die  # type: ignore
    r.process_order(S.make_order(idx=100, plan={"amountIn": 25_000_000}))
    if r._post_settlement_thread is not None:
        r._post_settlement_thread.join(5.0)
    assert r.stopped is True, "Worker BaseException did not set runner.stopped"
    assert r.exit_code == lr.EXIT_FAULT, f"Expected exit_code {lr.EXIT_FAULT}, got {r.exit_code}"
    assert r.stop_reason == "post_settlement_failed"


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_n07_worker_error_is_latched_and_never_cleared(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env, node, send, r = _create_test_runner(tmp_path, monkeypatch, async_mode="on", max_orders=3)

    def die(oid: str) -> None:
        raise SystemExit("worker died")

    r._after_settlement = die  # type: ignore
    r.process_order(S.make_order(idx=100, plan={"amountIn": 25_000_000}))
    if r._post_settlement_thread is not None:
        r._post_settlement_thread.join(5.0)

    with pytest.raises(SystemExit):
        r.process_order(S.make_order(idx=101, plan={"amountIn": 26_000_000}))

    with pytest.raises(SystemExit):
        r.process_order(S.make_order(idx=102, plan={"amountIn": 27_000_000}))

    assert r._post_settlement_error is not None, "Worker error was cleared after first raise"


def test_n08_persist_false_keeps_in_memory_created_at_utc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_time = [1_800_000_000.0]
    monkeypatch.setattr(gov.time, "time", lambda: fake_time[0])
    sf = tmp_path / "gov_state.json"
    g = Governor(GovernorConfig(state_file=sf, kill_switch_file=tmp_path / "k"))
    g.reserve("O1", 100, 10, worst_loss_usd=0.1, persist=True)
    orig_created = g.state.pending_orders["O1"]["created_at_utc"]
    assert orig_created == 1_800_000_000.0

    fake_time[0] += 50.0
    g.reserve("O1", 100, 10, worst_loss_usd=0.1, persist=False)
    new_created = g.state.pending_orders["O1"]["created_at_utc"]
    assert new_created == orig_created, f"In-memory created_at_utc was refreshed under persist=False: {new_created} != {orig_created}"


def test_n10_budgeted_transport_lock_serializes_post() -> None:
    from tools.live.live_rpc import BudgetedTransport

    class FakeInner:
        def post(self, payload: Dict[str, Any]) -> ls.TransportResult:
            return ls.TransportResult(200, {"id": payload.get("id"), "result": "0x1"}, None)

    bt = BudgetedTransport(FakeInner(), max_calls=10)
    bt._lock.acquire()
    executed = threading.Event()

    def call_post() -> None:
        bt.post({"jsonrpc": "2.0", "id": 1, "method": "eth_blockNumber"})
        executed.set()

    t = threading.Thread(target=call_post)
    t.start()
    t.join(0.05)
    is_blocked = not executed.is_set()
    bt._lock.release()
    t.join(1.0)
    assert is_blocked, "BudgetedTransport.post did not serialize on self._lock!"
    assert executed.is_set()


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_n14_finish_catches_worker_failure_and_sets_exit_fault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env, node, send, r = _create_test_runner(tmp_path, monkeypatch, async_mode="on", max_orders=1)

    def die(oid: str) -> None:
        raise RuntimeError("background check exploded")

    r._after_settlement = die  # type: ignore
    r.process_order(S.make_order(idx=100, plan={"amountIn": 25_000_000}))
    r.finish()
    assert r.exit_code == lr.EXIT_FAULT, f"Expected exit_code {lr.EXIT_FAULT}, got {r.exit_code}"


def test_n15_async_fault_overwrites_clean_stop_reason(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env, node, send, r = _create_test_runner(tmp_path, monkeypatch, async_mode="on", max_orders=1)
    r.request_stop("max_orders_reached")
    assert r.stop_reason == "max_orders_reached"
    r._fault("nonce_mismatch_halt")
    assert r.stop_reason == "nonce_mismatch_halt", f"Expected 'nonce_mismatch_halt', got {r.stop_reason}"
    r.finish()


def test_equiv_behavior_async_post_settlement_on_vs_off_clean(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Equivalent behavior for item 4: both on and off process orders cleanly and match journal outcomes when no error occurs."""
    env_off, node_off, send_off, r_off = _create_test_runner(tmp_path / "off", monkeypatch, async_mode="off", max_orders=2)
    r_off.process_order(S.make_order(idx=100, plan={"amountIn": 25_000_000}))
    r_off.process_order(S.make_order(idx=101, plan={"amountIn": 26_000_000}))
    r_off.finish()

    env_on, node_on, send_on, r_on = _create_test_runner(tmp_path / "on", monkeypatch, async_mode="on", max_orders=2)
    r_on.process_order(S.make_order(idx=100, plan={"amountIn": 25_000_000}))
    r_on.process_order(S.make_order(idx=101, plan={"amountIn": 26_000_000}))
    r_on.finish()

    assert len(send_off.payloads) == len(send_on.payloads) == 2
    assert r_off.exit_code == r_on.exit_code == 0
    assert r_off.stop_reason == r_on.stop_reason == "max_orders_reached"


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_L1_async_on_deferred_aux_finish_flushes_after_the_worker_has_finished(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env, node, send, r = _create_test_runner(tmp_path, monkeypatch, async_mode="on", max_orders=1, durability_mode="deferred_aux")
    orig = r._after_settlement

    def slow(oid: str) -> None:
        time.sleep(0.4)
        orig(oid)
        r._event("late_worker_event", order_id=oid)

    r._after_settlement = slow  # type: ignore[assignment]
    r.process_order(S.make_order(idx=100, plan={"amountIn": 25_000_000}))
    r.finish()
    pending = list(r.durability._pending_paths)
    assert pending == [], f"aux appends of the worker still pending (never fsynced) after finish(): {[p.name for p in pending]}"


def test_L2_engine_hook_updates_feed_head_before_notify(tmp_path: Path) -> None:
    from tools.live.test_engine import EE, L2_HEAD

    class _Pipe:
        def __init__(self, head: int) -> None:
            self.feed_head = head

        def current_feed_head(self) -> int:
            return self.feed_head

        def on_new_head(self, n: int, ns: int) -> None:
            self.feed_head = n

    seen: List[Any] = []
    with pytest.MonkeyPatch.context() as mp:
        ee = EE(tmp_path, mp)
        eng = ee.started("refuse")
        pipe = _Pipe(L2_HEAD)
        eng.on_started(pipe, None)
        r = eng.runner
        orig_notify = r.notify_head

        def spy(h=None):
            seen.append(pipe.current_feed_head())
            return orig_notify(h)

        r.notify_head = spy  # type: ignore[assignment]
        pipe.on_new_head(L2_HEAD + 3, time.monotonic_ns())
        eng.on_shutdown_begin()
    assert len(seen) == 2 and seen[-1] == L2_HEAD + 3, f"feed head visible at notify time: {seen} (new head {L2_HEAD + 3}); waiter would fall back to an RPC"


def test_z06_rpc_lock_serialises_concurrent_chain_reads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env, node, send, r = _create_test_runner(tmp_path, monkeypatch, async_mode="off")
    assert hasattr(r, "_rpc_lock")
    cur, peak, lock = [0], [0], threading.Lock()
    orig_post = node.post

    def post(payload: Dict[str, Any]) -> Any:
        with lock:
            cur[0] += 1
            peak[0] = max(peak[0], cur[0])
        try:
            time.sleep(0.05)
            return orig_post(payload)
        finally:
            with lock:
                cur[0] -= 1

    node.post = post  # type: ignore[assignment]
    ths = [threading.Thread(target=r.chain.block_number) for _ in range(4)]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    assert peak[0] == 1, f"Expected peak concurrent chain reads to be 1 under _rpc_lock, got {peak[0]}"


def test_budgeted_transport_timeout_proxy_and_concurrency_counting() -> None:
    from tools.live.live_rpc import BudgetedTransport, BUDGET_EXHAUSTED_ERROR

    class FakeInner:
        def __init__(self) -> None:
            self.timeout: Optional[float] = 12.0
            self.received_timeouts: List[Optional[float]] = []
            self.lock = threading.Lock()
            self.cur_concurrent = 0
            self.peak_concurrent = 0

        def post(self, payload: Dict[str, Any], timeout: Optional[float] = None) -> ls.TransportResult:
            with self.lock:
                self.received_timeouts.append(timeout)
                self.cur_concurrent += 1
                self.peak_concurrent = max(self.peak_concurrent, self.cur_concurrent)
            time.sleep(0.01)
            with self.lock:
                self.cur_concurrent -= 1
            return ls.TransportResult(200, {"id": payload.get("id"), "result": "0x1"}, None)

    inner = FakeInner()
    bt = BudgetedTransport(inner, max_calls=25)

    # 1. timeout property proxy get and set
    assert bt.timeout == 12.0
    bt.timeout = 5.5
    assert inner.timeout == 5.5
    assert bt.timeout == 5.5

    # 2. post passes timeout to inner
    res = bt.post({"jsonrpc": "2.0", "id": 1, "method": "eth_blockNumber"}, timeout=3.0)
    assert res.http_status == 200
    assert inner.received_timeouts[-1] == 3.0
    assert bt.calls == 1
    assert bt.remaining == 24

    # 3. Concurrent posts: counter lock protects counters, inner.post is outside lock
    threads = []
    def do_post(i: int) -> None:
        bt.post({"jsonrpc": "2.0", "id": i, "method": "eth_call"}, timeout=1.0)

    for i in range(30):
        t = threading.Thread(target=do_post, args=(i,))
        threads.append(t)
        t.start()
    for t in threads:
        t.join()

    # Total attempts = 1 + 30 = 31, max_calls = 25
    assert bt.calls == 25
    assert bt.remaining == 0
    assert bt.refused == 6
    assert bt.by_method["eth_blockNumber"] == 1
    assert bt.by_method["eth_call"] == 24
    # Because inner.post is outside the count lock, peak concurrent posts should be > 1
    assert inner.peak_concurrent > 1, f"inner.post should execute concurrently, peak was {inner.peak_concurrent}"







