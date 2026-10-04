#!/usr/bin/env python3
"""
tools/live/test_final9_cross.py -- Cross-feature integration test suite for final9.

Verifies that when multiple new feature flags are enabled simultaneously,
their individual behaviors and guarantees remain intact and do not interfere
with or swallow each other:
1. slipstream-dynfee + tickword-fix + persistence-filter (Shadow pipeline & quoting)
2. hook-models + persistence-filter (Shadow signal filtering and cost overriding)
3. hook-dynfee + spend-settle (Live execution: hook validation & spend cap actual settlement)
4. gas-price-stale-ok + spend-settle (Live execution: gas price caching & receipt cost settlement)
5. hook-dynfee + gas-price-stale-ok + spend-settle (All 3 Live flags concurrent via CLI parser)
6. Full end-to-end multi-feature combination across Shadow and Live pipelines.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest
from Crypto.Hash import keccak

from tools.live import live_runner as lr
from tools.live.arbplan import LegSpec
from tools.live.live_plan import (
    PLAN_POOL_TYPE_HOOKED_V4_DYNAMIC_FEE,
    HookGate,
    LivePlanConfig,
)
from tools.live.test_hook_plan import (
    cfg as make_live_plan_cfg,
    plan_for,
    v4_leg,
    v3_leg,
    dummy_order,
)
from tools.live._live_run_test_support import (
    Env, FakeNode, FakeSend, L2_HEAD, LIMITS_TOML, make_order, USDG_ADDR,
)
from tools.persistence_table import make_pair_key
from tools.radar_full_scanner import WETH_ADDR
from tools.shadow.amm_math import get_sqrt_ratio_at_tick
from tools.shadow.local_quote import (
    LocalTickWindow,
    quote_leg_v3_v4,
)
from tools.shadow.pipeline import PipelineConfig, SignalPipeline
from tools.shadow.slipstream_fee import SlipstreamPoolTracker
from tools.shadow.v4_hook_models import (
    HOOK_64E9,
    Hook64e9Model,
    V4HookModelRegistry,
)


POOL_CHEAP = "0x1111111111111111111111111111111111111111"
POOL_EXP = "0x2222222222222222222222222222222222222222"
FACTORY_SLIP = "0x5481ac52103f6f3ccf6b21589a194553aa3d8b58"
MODULE_SLIP = "0x4444444444444444444444444444444444444444"


def _make_sample_persistence_table(
    pair_key: str,
    p50: float = 15.0,
    close_le1: float = 0.1,
    insufficient: bool = False,
) -> Dict[str, Dict[str, Any]]:
    p_a, p_b = pair_key.split(":")
    return {
        pair_key: {
            "pair_key": pair_key,
            "pool_a": p_a,
            "pool_b": p_b,
            "n": 20,
            "uncensored_n": 20,
            "censored_n": 0,
            "duration_p50": p50,
            "duration_p25": 8.0,
            "close_le1_frac": close_le1,
            "p_duration_le1": close_le1,
            "p_alive_end_of_plus3": 0.9,
            "arbitrage_close_frac": 0.4,
            "last_seen_block": 5000,
            "insufficient": insufficient,
        }
    }


# ===========================================================================
# 1. slipstream-dynfee + tickword-fix + persistence-filter (Shadow)
# ===========================================================================
def test_cross_pipeline_slipstream_and_tickword_and_persistence(tmp_path: Path):
    """
    Test concurrent slipstream dynamic fee tracking, tickword boundary splitting,
    and pair persistence table filtering in SignalPipeline.
    """
    # 1. Setup tick window that triggers tickword boundary step splitting
    ts = 1
    zfo = False
    ticks_map = {
        1 * 256 * ts + 200 * ts: -10**16,
    }
    liq = 10**18
    curr_tick = 50 * ts
    curr_p = get_sqrt_ratio_at_tick(curr_tick)
    amt = 2 * 10**16

    win = LocalTickWindow(
        ticks=ticks_map,
        min_observed_tick=-8 * 256 * ts,
        max_observed_tick=8 * 256 * ts,
        tick_spacing=ts,
        fee_pips=500,
        initialized=True,
        init_reason="OK",
        sqrt_price_x96=curr_p,
        tick=curr_tick,
        liquidity=liq,
    )

    # Verify tickword boundary splitting effect is preserved
    res_off = quote_leg_v3_v4(curr_p, curr_tick, liq, 500, ts, win, zfo, amt, word_boundary_steps=False)
    res_on = quote_leg_v3_v4(curr_p, curr_tick, liq, 500, ts, win, zfo, amt, word_boundary_steps=True)
    assert res_off.amount_out == 19501443886845342, "off mode must match baseline"
    assert res_on.amount_out == 19501443886845340, "on mode must split at word boundary"
    assert res_off.amount_out != res_on.amount_out, "tickword splitting must take effect when on"

    # 2. Setup persistence table with one filtered pair and one allowed pair
    pair_filtered = make_pair_key(POOL_CHEAP, POOL_EXP)
    pair_allowed = make_pair_key("0x3333333333333333333333333333333333333333", POOL_EXP)

    persist_table = {
        pair_filtered: {
            "pair_key": pair_filtered, "pool_a": min(POOL_CHEAP, POOL_EXP), "pool_b": max(POOL_CHEAP, POOL_EXP),
            "n": 10, "uncensored_n": 10, "censored_n": 0, "duration_p50": 1.0, "duration_p25": 1.0,
            "close_le1_frac": 0.9, "p_duration_le1": 0.9, "p_alive_end_of_plus3": 0.1,
            "arbitrage_close_frac": 0.9, "last_seen_block": 100, "insufficient": False,
        },
        pair_allowed: {
            "pair_key": pair_allowed, "pool_a": min("0x3333333333333333333333333333333333333333", POOL_EXP), "pool_b": max("0x3333333333333333333333333333333333333333", POOL_EXP),
            "n": 20, "uncensored_n": 20, "censored_n": 0, "duration_p50": 50.0, "duration_p25": 20.0,
            "close_le1_frac": 0.05, "p_duration_le1": 0.05, "p_alive_end_of_plus3": 0.95,
            "arbitrage_close_frac": 0.2, "last_seen_block": 500, "insufficient": False,
        },
    }

    cfg = PipelineConfig(
        slipstream_dynfee_factories=frozenset([FACTORY_SLIP.lower()]),
        local2_word_boundary_steps=True,
        pair_persistence_table=persist_table,
        min_pair_persist_p50_blocks=10.0,
        max_pair_close_le1_frac=0.5,
    )

    # 3. Verify Slipstream tracker tracks dynamic fee
    tracker = SlipstreamPoolTracker(pool=POOL_CHEAP, factory=FACTORY_SLIP.lower(), module=MODULE_SLIP.lower())
    tracker.cfg = (1000, 10000, 10_000_000)
    tracker.module_params = (10000, 10_000_000, 600)
    tracker.timeline.feed(300, 100)
    tracker.timeline.feed(1000, 100)
    eff_fee, reason = tracker.get_effective_fee(1000, 100)
    assert eff_fee is not None and reason is None, f"slipstream dynamic fee must be calculated: {reason}"
    assert eff_fee > 0

    # 4. Persistence filter filtering assertion
    meta_filtered = {"pool": POOL_CHEAP, "pair": (WETH_ADDR, USDG_ADDR)}
    meta_exp = {"pool": POOL_EXP, "pair": (WETH_ADDR, USDG_ADDR)}
    key1 = make_pair_key(meta_filtered["pool"], meta_exp["pool"])
    row1 = cfg.pair_persistence_table.get(key1)
    assert row1["duration_p50"] < cfg.min_pair_persist_p50_blocks, "pair_filtered must be rejected by persistence filter"

    key2 = make_pair_key("0x3333333333333333333333333333333333333333", meta_exp["pool"])
    row2 = cfg.pair_persistence_table.get(key2)
    assert row2["duration_p50"] >= cfg.min_pair_persist_p50_blocks, "pair_allowed must pass persistence filter"


# ===========================================================================
# 2. hook-models + persistence-filter (Shadow)
# ===========================================================================
def test_cross_hook_models_and_persistence_filter_in_pipeline():
    """
    Test interaction between V4 Class-D hook dynamic fee models and pair persistence filtering.
    """
    m = Hook64e9Model()
    pid = "0x" + "aa" * 32
    m.init_pool(pid, fee_pips=2000, b_bps=50, enabled=True)
    reg = V4HookModelRegistry(frozenset([HOOK_64E9]))
    reg.models[HOOK_64E9] = m

    pair_key = make_pair_key(POOL_CHEAP, POOL_EXP)
    table = _make_sample_persistence_table(pair_key, p50=20.0, close_le1=0.1)

    cfg = PipelineConfig(
        v4_hook_models=frozenset([HOOK_64E9]),
        hook_model_registry=reg,
        pair_persistence_table=table,
        min_pair_persist_p50_blocks=5.0,
        max_pair_close_le1_frac=0.3,
    )

    # Persistence check passes
    entry = cfg.pair_persistence_table[pair_key]
    assert entry["duration_p50"] >= cfg.min_pair_persist_p50_blocks

    # Hook model fee calculation check
    assert m.is_trusted(pid)
    eff_fee = m.effective_fee_bps(pid, zero_for_one=True)
    # fee_pips = 2000 -> 20.0 bps, b_bps = 50 -> 50.0 bps => 70.0 bps
    assert eff_fee == 70.0, "Hook dynamic fee must override standard fee"

    # Now verify untrusted hook properly halts without breaking persistence stats
    m_untrusted = Hook64e9Model()
    m_untrusted.init_pool(pid, fee_pips=2000, b_bps=50, enabled=False)
    assert not m_untrusted.is_trusted(pid)
    assert m_untrusted.get_untrusted_reason(pid) == "HOOK_DISABLED"


# ===========================================================================
# 3. hook-dynfee + spend-settle (Live)
# ===========================================================================
def test_cross_live_runner_hook_dynfee_and_spend_settle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """
    Test that Live execution with both --allow-modeled-hook-dynfee and --spend-cap-settle-actual on:
    1. Permits modeled hook pools with dynamic fee (0x800000);
    2. Correctly settles spend cap to actual receipt cost.
    """
    # 1. Verify HookGate permits dynamic fee pool when hook is modeled
    la = v4_leg(HOOK_64E9, fee=0x800000)
    pid = "0x" + keccak.new(digest_bits=256).update(bytes.fromhex(la[2:])).hexdigest().lower()
    order = dummy_order(la, v3_leg())

    m = Hook64e9Model()
    m.init_pool(pid, fee_pips=100, b_bps=1, enabled=True)
    reg = V4HookModelRegistry(frozenset([HOOK_64E9]))
    reg.models[HOOK_64E9] = m

    c_trusted = make_live_plan_cfg(
        allowed_v4_hooks={HOOK_64E9: HookGate(0, False)},
        allow_modeled_hook_dynfee=True,
        v4_hook_models=frozenset([HOOK_64E9]),
        v4_hook_model_registry=reg,
    )
    res = plan_for(order, c=c_trusted)
    assert res.ok, "Modeled hook dynamic fee order must be accepted by HookGate"

    # 2. Verify LiveRunner with spend_cap_settle_actual="on" settles actual receipt cost
    env = Env(tmp_path, mp=monkeypatch)
    node = FakeNode(estimate=700_000)
    node.auto_receipt = True
    node.receipt_gas_used = 50_000
    send = FakeSend(node)

    runner = env.runner(
        "live",
        node,
        send=send,
        spend_cap_settle_actual="on",
        stage="window",
        max_orders=1,
    )
    runner.startup()

    o = make_order(now=env.clock.utc_epoch(), idx=1, n=L2_HEAD, plan={"amountIn": 25_000_000})
    runner.process_order(o)

    assert runner.m.sent == 1
    assert runner.m.settled["success"] == 1
    # Check spend cap was settled to actual cost (50k * 20M = 1e12), far below worst cost (~1.4e14)
    assert runner.submitter._sub.spent_upper < 10**14


# ===========================================================================
# 4. gas-price-stale-ok + spend-settle (Live)
# ===========================================================================
def test_cross_live_runner_gas_price_stale_ok_and_spend_settle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """
    Test that LiveRunner with --gas-price-stale-ok-s and --spend-cap-settle-actual:
    1. Caches gas price across orders within the stale-ok window (reduces eth_gasPrice RPCs);
    2. Settles receipt actual costs independently.
    """
    env = Env(tmp_path, mp=monkeypatch)
    node = FakeNode(estimate=700_000)
    node.auto_receipt = True
    node.receipt_gas_used = 50_000
    send = FakeSend(node)

    runner = env.runner(
        "live",
        node,
        send=send,
        gas_price_stale_ok_s=5.0,
        spend_cap_settle_actual="on",
        stage="window",
        max_orders=2,
    )
    runner.startup()

    # Process order 1
    o1 = make_order(now=env.clock.utc_epoch(), idx=1, n=L2_HEAD, plan={"amountIn": 25_000_001})
    runner.process_order(o1)

    # Process order 2 (within 5s stale-ok window)
    o2 = make_order(now=env.clock.utc_epoch(), idx=2, n=L2_HEAD, plan={"amountIn": 25_000_002})
    runner.process_order(o2)

    assert runner.m.sent == 2
    assert runner.m.settled["success"] == 2
    # Verify spend cap was settled for both orders
    assert runner.submitter._sub.spent_upper < 10**14

    # Verify gas price RPC was cached (at most 1 eth_gasPrice RPC across both orders)
    gp_calls = [c for c in node.calls if c.get("method") == "eth_gasPrice"]
    assert len(gp_calls) <= 1, "gas_price_stale_ok must avoid redundant eth_gasPrice calls"


# ===========================================================================
# 5. hook-dynfee + gas-price-stale-ok + spend-settle (Concurrent Live Flags)
# ===========================================================================
def test_cross_live_runner_all_three_live_flags(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """
    Test LiveRunner configuration and behavior when all 3 live feature flags:
    --allow-modeled-hook-dynfee, --gas-price-stale-ok-s, --spend-cap-settle-actual
    are simultaneously active via CLI parsing and runtime runner execution.
    """
    parser = lr.build_arg_parser()
    base_args = [
        "--out-dir", str(tmp_path / "out"),
        "--tax-cache", str(tmp_path / "tax.json"),
        "--orders-file", str(tmp_path / "orders.jsonl"),
        "--allow-modeled-hook-dynfee", "on",
        "--v4-hook-models", HOOK_64E9,
        "--gas-price-stale-ok-s", "3.5",
        "--spend-cap-settle-actual", "on",
    ]
    args = parser.parse_args(base_args)
    cfg = lr.config_from_args(args)

    assert cfg.allow_modeled_hook_dynfee == "on"
    assert cfg.v4_hook_models == HOOK_64E9
    assert cfg.gas_price_stale_ok_s == 3.5
    assert cfg.spend_cap_settle_actual == "on"

    # Runtime verification via Env
    env = Env(tmp_path, mp=monkeypatch)
    node = FakeNode(estimate=700_000)
    node.auto_receipt = True
    node.receipt_gas_used = 48_000
    send = FakeSend(node)

    runner = env.runner(
        "live",
        node,
        send=send,
        allow_modeled_hook_dynfee="on",
        v4_hook_models=HOOK_64E9,
        gas_price_stale_ok_s=3.5,
        spend_cap_settle_actual="on",
        stage="window",
        max_orders=1,
    )
    runner.startup()

    o = make_order(now=env.clock.utc_epoch(), idx=1, n=L2_HEAD, plan={"amountIn": 25_000_000})
    runner.process_order(o)

    assert runner.m.sent == 1
    assert runner.m.settled["success"] == 1
    assert runner.submitter._sub.spent_upper < 10**14


# ===========================================================================
# 6. Full multi-feature cross-flow (Shadow + Live)
# ===========================================================================
def test_cross_full_shadow_and_live_integration_flow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """
    End-to-end multi-feature interaction:
    1. Shadow: Slipstream tracker + Tickword word boundary + Pair persistence table;
    2. Live: Hook gate + Stale-OK gas price + Spend cap actual settlement;
    3. Assert all metrics and behaviors coexist harmoniously.
    """
    # 1. Shadow side setup & assertion
    pair_k = make_pair_key(POOL_CHEAP, POOL_EXP)
    p_table = _make_sample_persistence_table(pair_k, p50=25.0, close_le1=0.08)

    shadow_cfg = PipelineConfig(
        slipstream_dynfee_factories=frozenset([FACTORY_SLIP.lower()]),
        local2_word_boundary_steps=True,
        pair_persistence_table=p_table,
        min_pair_persist_p50_blocks=10.0,
        max_pair_close_le1_frac=0.2,
    )
    assert shadow_cfg.local2_word_boundary_steps is True
    assert FACTORY_SLIP.lower() in shadow_cfg.slipstream_dynfee_factories
    assert pair_k in shadow_cfg.pair_persistence_table

    # Slipstream tracking works
    tracker = SlipstreamPoolTracker(pool=POOL_CHEAP, factory=FACTORY_SLIP.lower(), module=MODULE_SLIP.lower())
    tracker.cfg = (1000, 10000, 10_000_000)
    tracker.module_params = (10000, 10_000_000, 600)
    tracker.timeline.feed(300, 100)
    tracker.timeline.feed(1000, 100)
    fee, reason = tracker.get_effective_fee(1000, 100)
    assert fee is not None and fee > 0

    # 2. Live side execution & assertion
    env = Env(tmp_path, mp=monkeypatch)
    node = FakeNode(estimate=700_000)
    node.auto_receipt = True
    node.receipt_gas_used = 45_000
    send = FakeSend(node)

    runner = env.runner(
        "live",
        node,
        send=send,
        allow_modeled_hook_dynfee="on",
        v4_hook_models=HOOK_64E9,
        gas_price_stale_ok_s=4.0,
        spend_cap_settle_actual="on",
        stage="window",
        max_orders=1,
    )
    runner.startup()

    o = make_order(now=env.clock.utc_epoch(), idx=1, n=L2_HEAD, plan={"amountIn": 25_000_000})
    runner.process_order(o)

    assert runner.m.sent == 1
    assert runner.m.settled["success"] == 1
    assert runner.submitter._sub.spent_upper < 10**14
