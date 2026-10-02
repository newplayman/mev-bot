"""
tools/live/test_engine.py -- Test suite for Engine v0 (tools.live.engine).
Verifies:
  1. on_order None / exception resilience in SignalPipeline
  2. End-to-end refuse mode (would_send only) and live mode (conditional sending)
  3. 1-slot mailbox (superseded, in_flight skip, stale discard)
  4. BalanceCache staleness and floor rejection
  5. NonceManager startup invariant, receipt mismatch halt, conditional rejection
  6. Kill file presence and startup guardrails
  7. Event loop non-blocking (< 1ms callback execution)
  8. Graceful shutdown waiting for receipt
  9. LiveSubmitter switches default behavior preservation
"""
from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json
import os
from pathlib import Path
import threading
import time
from typing import Any, Dict, List, Optional
import types
from unittest.mock import MagicMock

import pytest
from eth_account import Account

import tools.live.fast_read as fast_read
import tools.live.live_submitter as ls
from tools.live._live_run_test_support import (
    ETH_USD,
    EXECUTOR,
    GAS_PRICE,
    L2_HEAD,
    LIMITS_TOML,
    NOW,
    POOL_A,
    POOL_B,
    FakeNode,
    FakeSend,
    append_orders,
    make_order,
    tax_cache_at,
)
from tools.live._live_test_support import make_signer, write_key_file
from tools.live.build_pins import load_build_pins
from tools.live.engine import (
    AsyncOrderWriter,
    BalanceCache,
    Engine,
    GasPriceCache,
    NonceManager,
    OneSlotMailbox,
    build_engine_parser,
    calc_latency_stats,
)
from tools.live.executor_signer import ExecutorSigner
from tools.live.governor import Governor, add_governor_cli_arguments
from tools.live.live_plan import USDG_ADDR, WETH_ADDR
from tools.live.live_runner import ConfigError, GovOrder, OK_PROFIT, StartupCheckFailed, kill_file_present
from tools.live.receipt_ledger import ReceiptLedger
from tools.shadow.pipeline import PipelineConfig, PipelineStats, SignalPipeline
from tools.shadow.runner import SessionHooks, run_session
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter, ShadowOrder


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
@pytest.fixture
def engine_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Sets up a complete offline environment for engine testing."""
    key_bytes = bytes.fromhex("a1" * 32)
    acc = Account.from_key(key_bytes)
    signer_addr = acc.address
    key_file = Path(write_key_file(str(tmp_path / "keys"), name="key.txt", key=key_bytes))

    limits_file = tmp_path / "limits.toml"
    limits_file.write_text(LIMITS_TOML)

    tax_cache_file = tmp_path / "tax_cache.json"
    tax_cache_file.write_text(json.dumps(tax_cache_at(NOW)))

    out_dir = tmp_path / "out"
    out_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(out_dir, 0o700)
    orders_file = out_dir / "shadow_orders.jsonl"

    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(state_dir, 0o700)

    kill_file = tmp_path / "LIVE_STOP"
    pools_file = tmp_path / "pools.json"
    pools_file.write_text(json.dumps([POOL_A, POOL_B]))

    node = FakeNode(
        executor=EXECUTOR,
        runtime_code=load_build_pins().runtime,
        owner=signer_addr,
        balance=10**18,
        nonce=10,
        block=L2_HEAD,
        gas_price=GAS_PRICE,
    )
    send = FakeSend(node)
    clock = ls.SimClock(mono=1000.0, epoch=float(NOW))
    monkeypatch.setattr(time, "time", clock.utc_epoch)

    class CfgEnv:
        def __init__(self):
            self.tmp = tmp_path
            self.key_file = key_file
            self.limits_file = limits_file
            self.tax_cache_file = tax_cache_file
            self.out_dir = out_dir
            self.orders_file = orders_file
            self.state_dir = state_dir
            self.kill_file = kill_file
            self.pools_file = pools_file
            self.signer_addr = signer_addr
            self.node = node
            self.send = send
            self.clock = clock

        def make_args(self, mode="refuse", **over):
            args = build_engine_parser().parse_args([
                "--out", str(self.orders_file),
                "--registry-file", str(self.tmp / "reg.json"),
                "--liquidity-state-file", str(self.tmp / "liq.json"),
                "--max-runtime-seconds", "60",
                "--cu-budget", "1000000",
                "--eth-price-usd", "2500.0",
                "--mode", mode,
                "--stage", "window",
                "--state-dir", str(self.state_dir),
                "--tax-cache", str(self.tax_cache_file),
                "--limits-file", str(self.limits_file),
                "--executor-address", EXECUTOR,
                "--key-file", str(self.key_file),
                "--pool-whitelist", str(self.pools_file),
                "--kill-file", str(self.kill_file),
                "--conditional-ttl-s", "2",
                "--engine-max-order-age-ms", "400",
                "--engine-gas-limit", "910000",
            ])
            for k, v in over.items():
                setattr(args, k, v)
            return args

        def make_engine(self, args, **over):
            kw = dict(
                read_transport=self.node,
                send_transport=self.send,
                clock=self.clock,
            )
            kw.update(over)
            return Engine(args, **kw)

    return CfgEnv()


_SHADOW_ORDER_FIELDS = {f.name for f in dataclasses.fields(ShadowOrder)}


def make_shadow_order(now: float = NOW, idx: int = 1, **over) -> ShadowOrder:
    d = make_order(now, idx, **over)
    valid = {k: v for k, v in d.items() if k in _SHADOW_ORDER_FIELDS}
    return ShadowOrder(**valid)


# ---------------------------------------------------------------------------
# Test 1: on_order callback None and exception handling
# ---------------------------------------------------------------------------
def test_pipeline_on_order_none_and_exception(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    cfg = PipelineConfig(run_mode="refuse", base_fee_wei=100_000, eth_price_usd=2500.0)

    # 1. on_order is None
    p_none = SignalPipeline(watchlist={}, client=None, writer=writer, config=cfg, on_order=None)
    assert p_none.on_order is None
    summary = p_none.stats_summary()
    assert "on_order_errors" not in summary["stats"], "on_order_errors must not be emitted when on_order is None"

    # 2. on_order raises exception
    def failing_cb(order, timing):
        raise RuntimeError("boom")

    p_fail = SignalPipeline(watchlist={}, client=None, writer=writer, config=cfg, on_order=failing_cb)
    assert p_fail.stats.on_order_errors == 0

    fake_net = types.SimpleNamespace(
        ok=True,
        net_profit_usd=15.0,
        gross_profit_usd=20.0,
        gas_cost_usd=5.0,
        tax_cost_usd=0.0,
        size_asset=USDG_ADDR,
        flashloan_cap_wei=10**19,
        within_flashloan_cap=True,
        l1_fee_modeled=False,
    )
    monkeypatch.setattr("tools.shadow.pipeline.compute_net_profit_usd", lambda **kwargs: fake_net)
    monkeypatch.setattr("tools.shadow.pipeline.build_exec_sim_arb_v4_calldata", lambda **kwargs: "0xdeadbeef")

    # Create fake quote and call _finalize_quote_result directly
    fake_signal = types.SimpleNamespace(
        block_number=100,
        pair=(POOL_A, POOL_B),
        pool_cheap=POOL_A,
        pool_expensive=POOL_B,
        gap_bps=50.0,
        hurdle_bps=10.0,
        excess_bps=40.0,
    )
    fake_quote = types.SimpleNamespace(
        ok=True,
        direction="a_to_b",
        size_quote_units=1000,
        tok_quote=USDG_ADDR,
        tok_base=WETH_ADDR,
        gross_profit_quote_units=100,
        model_cheap="v3",
        model_expensive="v3",
        leg1_out=100,
        leg2_out=100,
        quote_calldata="",
    )

    order = p_fail._finalize_quote_result(
        signal=fake_signal,
        meta_cheap={"is_v3": True},
        meta_expensive={"is_v3": True},
        detected_at=time.time(),
        quote=fake_quote,
        local_quote_latency_ms=1.0,
        lag_blocks_at_signal=0,
        lag_blocks_at_quote=0,
        record_extra={"received_monotonic_ns": time.monotonic_ns(), "detect_monotonic_ns": time.monotonic_ns()},
    )
    assert order is not None, "Order emission must not fail when on_order raises"
    assert p_fail.stats.on_order_errors == 1, "on_order error must be counted in stats"


# ---------------------------------------------------------------------------
# Test 2: End-to-end refuse vs live mode
# ---------------------------------------------------------------------------
def test_end_to_end_refuse_vs_live(engine_env, monkeypatch):
    monkeypatch.setenv("LIVE_TRADING", "1")
    monkeypatch.setenv("RH_LIVE_ARMED", "1")

    # (a) Refuse mode: should only record would_send, never send to sequencer
    args_refuse = engine_env.make_args(mode="refuse")
    engine_refuse = engine_env.make_engine(args_refuse)
    engine_refuse.startup_checks()

    shadow_ord = make_shadow_order(NOW, 1, detected_at_block=L2_HEAD)
    timing = {
        "t_detect": time.monotonic_ns(),
        "t_order_built": time.monotonic_ns(),
        "t_log_arrival_ns": time.monotonic_ns(),
    }

    # Simulate callback
    engine_refuse.on_order_callback(shadow_ord, timing)
    # Process order
    item = engine_refuse.mailbox.get(timeout=0.5)
    assert item is not None
    engine_refuse._process_order(item[0], item[1])

    assert engine_refuse.would_send == 1
    assert engine_refuse.sent == 0
    assert len(engine_env.send.payloads) == 0, "Refuse mode must never send to sequencer"
    engine_refuse.close()

    # (b) Live mode: must send once with conditional options
    live_state = engine_env.tmp / "live_state_2"
    live_state.mkdir(parents=True, exist_ok=True)
    os.chmod(live_state, 0o700)
    args_live = engine_env.make_args(
        mode="live",
        stage="canary",
        max_orders=1,
        governor_live_trading_config_flag=True,
        i_understand_this_sends_real_transactions=True,
        first_run=True,
        state_dir=str(live_state),
    )
    engine_live = engine_env.make_engine(args_live)
    engine_live.startup_checks()

    engine_live.on_order_callback(shadow_ord, timing)
    item_live = engine_live.mailbox.get(timeout=0.5)
    assert item_live is not None
    engine_live._process_order(item_live[0], item_live[1])

    assert engine_live.sent == 1
    assert len(engine_env.send.payloads) == 1
    call_payload = engine_env.send.payloads[0]
    assert call_payload["method"].endswith("Conditional")
    params = call_payload["params"]
    assert len(params) == 2
    assert "timestampMax" in params[1]
    assert params[1]["timestampMax"] > int(time.time())
    engine_live.close()


# ---------------------------------------------------------------------------
# Test 3: 1-slot mailbox (superseded, in_flight skip, stale discard)
# ---------------------------------------------------------------------------
def test_mailbox_and_order_skips(engine_env):
    mailbox = OneSlotMailbox()
    ord1 = MagicMock()
    ord2 = MagicMock()
    ord3 = MagicMock()

    mailbox.put(ord1, {"idx": 1})
    mailbox.put(ord2, {"idx": 2})
    mailbox.put(ord3, {"idx": 3})

    assert mailbox.superseded_count == 2
    item = mailbox.get(timeout=0.1)
    assert item[0] is ord3
    assert item[1]["idx"] == 3
    assert mailbox.get(timeout=0.01) is None

    # Stale order drop
    args = engine_env.make_args(mode="refuse", engine_max_order_age_ms=10.0)
    engine = engine_env.make_engine(args)

    stale_order = make_shadow_order(NOW, 1)
    stale_timing = {
        "t_detect": time.monotonic_ns() - 500_000_000,  # 500ms old (> 10ms)
        "t_dequeued": time.monotonic_ns(),
    }
    engine._process_order(stale_order, stale_timing)
    assert engine.dropped_stale == 1
    assert engine.would_send == 0

    # In-flight order skip
    engine.in_flight_active.set()
    fresh_order = make_shadow_order(NOW, 2)
    fresh_timing = {
        "t_detect": time.monotonic_ns(),
        "t_dequeued": time.monotonic_ns(),
    }
    engine._process_order(fresh_order, fresh_timing)
    assert engine.skipped_in_flight == 1
    assert engine.would_send == 0


# ---------------------------------------------------------------------------
# Test 4: BalanceCache staleness and floor rejection
# ---------------------------------------------------------------------------
def test_balance_cache_and_floor(engine_env):
    reader = ls.Reader(engine_env.node)
    bcache = BalanceCache(reader, engine_env.signer_addr, stale_ttl_s=0.2)
    bcache.refresh()
    assert not bcache.is_stale()
    assert bcache.get_balance() == 10**18

    # Sleep past stale TTL
    time.sleep(0.25)
    assert bcache.is_stale()
    assert bcache.get_balance() is None

    # Engine rejects when balance cache is stale
    args = engine_env.make_args(mode="refuse")
    engine = engine_env.make_engine(args)
    engine.balance_cache = bcache
    order = make_shadow_order(NOW, 1)
    timing = {"t_detect": time.monotonic_ns(), "t_dequeued": time.monotonic_ns()}
    engine._process_order(order, timing)
    assert engine.skipped_balance_stale == 1
    assert engine.would_send == 0

    # Governor floor rejection
    bcache.refresh()
    engine_env.node.balance = 100  # way below min_eoa_balance_wei
    bcache.refresh()
    engine._process_order(order, timing)
    assert engine.rej_governor.get("eoa_balance_below_floor", 0) >= 1
    assert engine.would_send == 0


# ---------------------------------------------------------------------------
# Test 5: NonceManager invariants & mismatch halt
# ---------------------------------------------------------------------------
def test_nonce_manager_mismatch_and_conditional_rejection(engine_env, monkeypatch):
    reader = ls.Reader(engine_env.node)
    nm = NonceManager(reader, engine_env.signer_addr)

    # 1. Startup pending != latest check
    engine_env.node.pending_nonce = 12
    engine_env.node.nonce = 10
    with pytest.raises(StartupCheckFailed, match="nonce mismatch at startup"):
        nm.bootstrap()

    # Reset
    engine_env.node.pending_nonce = 10
    nm.bootstrap()
    assert nm.current_nonce() == 10

    # 2. Receipt check mismatch triggers halt
    assert nm.check_on_receipt(10) is True
    assert nm.halted is False

    assert nm.check_on_receipt(11) is False
    assert nm.halted is True
    assert "nonce_mismatch_halt" in [e["event"] for e in nm.events]

    # After halt, current_nonce raises SubmitterHalted
    with pytest.raises(ls.SubmitterHalted):
        nm.current_nonce()

    # 3. Conditional rejection keeps nonce unchanged
    monkeypatch.setenv("LIVE_TRADING", "1")
    monkeypatch.setenv("RH_LIVE_ARMED", "1")
    live_state = engine_env.tmp / "state_live_3"
    live_state.mkdir(parents=True, exist_ok=True)
    os.chmod(live_state, 0o700)
    args_live = engine_env.make_args(
        mode="live",
        stage="canary",
        max_orders=1,
        governor_live_trading_config_flag=True,
        i_understand_this_sends_real_transactions=True,
        first_run=True,
        state_dir=str(live_state),
    )
    engine_live = engine_env.make_engine(args_live)
    engine_live.startup_checks()
    start_nonce = engine_live.nonce_mgr.current_nonce()

    # Simulate conditional rejection reply
    engine_env.send.error = {"code": -32000, "message": "condition check failed: timestampMax exceeded"}
    order = make_shadow_order(NOW, 1)
    timing = {"t_detect": time.monotonic_ns(), "t_dequeued": time.monotonic_ns()}
    engine_live._process_order(order, timing)

    assert engine_live.conditional_rejected == 1
    assert engine_live.nonce_mgr.current_nonce() == start_nonce, "Nonce must not increment on conditional rejection"
    engine_live.close()


# ---------------------------------------------------------------------------
# Test 6: Kill file and startup guardrails
# ---------------------------------------------------------------------------
def test_kill_file_and_startup_guardrails(engine_env, monkeypatch):
    # 1. Kill file skips processing
    args = engine_env.make_args(mode="refuse")
    engine = engine_env.make_engine(args)
    engine_env.kill_file.write_text("HALT")

    order = make_shadow_order(NOW, 1)
    timing = {"t_detect": time.monotonic_ns(), "t_dequeued": time.monotonic_ns()}
    engine._process_order(order, timing)
    assert engine.skipped_kill_file == 1
    assert engine.would_send == 0

    # 2. Kill file at startup blocks initialization
    with pytest.raises(StartupCheckFailed, match="kill file"):
        engine.startup_checks()
    engine_env.kill_file.unlink()
    engine.close()

    # 3. Limits file unapproved
    engine_env.limits_file.write_text(LIMITS_TOML.replace('approved_by_user = true', 'approved_by_user = false'))
    monkeypatch.setenv("LIVE_TRADING", "1")
    monkeypatch.setenv("RH_LIVE_ARMED", "1")
    args_unapproved = engine_env.make_args(
        mode="live",
        stage="canary",
        max_orders=1,
        governor_live_trading_config_flag=True,
        i_understand_this_sends_real_transactions=True,
    )
    with pytest.raises(ConfigError, match="UNAPPROVED"):
        engine_env.make_engine(args_unapproved)

    # 4. Executor code hash mismatch
    engine_env.limits_file.write_text(LIMITS_TOML.replace('status = "TEST FIXTURE"', 'status = "APPROVED"'))
    engine_env.node.runtime_code = b"bad_bytecode_here"
    engine_with_code = engine_env.make_engine(args)
    with pytest.raises(StartupCheckFailed, match="executor code hash mismatch"):
        engine_with_code.startup_checks()
    engine_with_code.close()


# ---------------------------------------------------------------------------
# Test 7: Event loop thread is never blocked (< 1ms execution)
# ---------------------------------------------------------------------------
def test_on_order_callback_latency_non_blocking(engine_env):
    args = engine_env.make_args(mode="refuse")
    engine = engine_env.make_engine(args)

    order = make_shadow_order(NOW, 1)
    timing = {"t_detect": time.monotonic_ns()}

    t0 = time.perf_counter()
    engine.on_order_callback(order, timing)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert elapsed_ms < 1.0, f"on_order_callback took {elapsed_ms:.3f}ms, expected < 1ms"
    assert engine.orders_seen == 1


# ---------------------------------------------------------------------------
# Test 8: SIGTERM graceful shutdown waits for in-flight receipt
# ---------------------------------------------------------------------------
def test_graceful_shutdown_waits_receipt(engine_env):
    args = engine_env.make_args(mode="refuse")
    engine = engine_env.make_engine(args)

    # Simulate in-flight active
    engine.in_flight_active.set()

    def clear_in_flight_after_delay():
        time.sleep(0.1)
        engine.in_flight_active.clear()

    t = threading.Thread(target=clear_in_flight_after_delay)
    t.start()

    t0 = time.monotonic()
    engine.on_shutdown_begin()
    elapsed = time.monotonic() - t0

    assert elapsed >= 0.08, "Shutdown must wait for in_flight receipt"
    summary_path = engine_env.out_dir / "engine_summary.json"
    assert summary_path.is_file(), "engine_summary.json must be written on shutdown"


# ---------------------------------------------------------------------------
# Test 9: LiveSubmitter switches default behavior preserved
# ---------------------------------------------------------------------------
def test_live_submitter_switches_defaults(engine_env):
    sub_cfg = ls.SubmitterConfig(
        mode="refuse",
        state_file=str(engine_env.state_dir / "submitter_state.json"),
        out_dir=str(engine_env.out_dir),
        read_rpc_url=ls.READ_RPC_URL,
    )
    signer = make_signer(executor=EXECUTOR)

    # Default parameters: nonce_source="rpc", head_source=None
    submitter = ls.LiveSubmitter(sub_cfg, signer, read_transport=engine_env.node)
    assert submitter.nonce_source == "rpc"
    assert submitter.head_source is None

    # Verify invalid nonce_source raises ValueError
    with pytest.raises(ValueError, match="invalid nonce_source"):
        ls.LiveSubmitter(sub_cfg, signer, read_transport=engine_env.node, nonce_source="bogus")


# ---------------------------------------------------------------------------
# Test 10: Governor evaluate rejection blocks execution
# ---------------------------------------------------------------------------
def test_governor_evaluate_blocks_disallowed_orders(engine_env):
    args = engine_env.make_args(mode="refuse")
    engine = engine_env.make_engine(args)
    engine.startup_checks()

    # Configure governor with tight max_gas_wei_per_trade
    engine.governor.config = dataclasses.replace(engine.governor.config, max_gas_wei_per_trade=1)

    order = make_shadow_order(NOW, 1, detected_at_block=L2_HEAD)
    timing = {"t_detect": time.monotonic_ns(), "t_order_built": time.monotonic_ns()}

    engine._process_order(order, timing)
    assert len(engine.rej_governor) > 0, "Governor must reject order exceeding borrow limit"
    assert engine.would_send == 0, "Disallowed order must not increment would_send"
    engine.close()


# ---------------------------------------------------------------------------
# Test 11: Final gate eth_call failure blocks execution
# ---------------------------------------------------------------------------
def test_final_gate_blocks_dead_at_latest(engine_env):
    args = engine_env.make_args(mode="refuse")
    engine = engine_env.make_engine(args)
    engine.startup_checks()

    # Simulate node revert on eth_call
    engine_env.node.call_error = {"code": 3, "message": "execution reverted: DEAD_PROFIT"}
    order = make_shadow_order(NOW, 1, detected_at_block=L2_HEAD)
    timing = {"t_detect": time.monotonic_ns(), "t_order_built": time.monotonic_ns()}

    engine._process_order(order, timing)
    assert engine.skipped_dead_at_latest == 1, "Failed gate must increment skipped_dead_at_latest"
    assert engine.would_send == 0, "Dead order must not increment would_send"
    engine.close()

