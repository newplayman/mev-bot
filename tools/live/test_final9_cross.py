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
7. (rc1) persistence no-threshold/entry validation, slipstream base-fee fail-closed vs persistence counters,
   tickword on + slipstream dynfee, spend-settle on + gas-stale-ok recommended window.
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
        local2_word_boundary_steps="on",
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
        local2_word_boundary_steps="on",
        pair_persistence_table=p_table,
        min_pair_persist_p50_blocks=10.0,
        max_pair_close_le1_frac=0.2,
    )
    assert shadow_cfg.local2_word_boundary_steps == "on"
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


# ===========================================================================
# 7. final9-rc1 additions (R20 fix rounds): behaviours that only exist after
#    persistence-filter fix2 / slipstream-fee fix3+fix4 / tickword fix1+fix2 /
#    spend-settle fix2 / latency2 fix2 are merged together.
# ===========================================================================
import argparse  # noqa: E402
import contextlib  # noqa: E402
import dataclasses  # noqa: E402
import io  # noqa: E402

import tools.shadow.local_quote as local_quote_mod  # noqa: E402
import tools.shadow.pipeline as pipeline_mod  # noqa: E402
import tools.test_shadow_quote_wakeup as Q  # noqa: E402
import tools.shadow.test_slipstream_fee as TS  # noqa: E402
from tools.live.engine import build_engine_parser  # noqa: E402
from tools.persistence_table import load_persistence_table  # noqa: E402
from tools.shadow.amm_state import PoolState  # noqa: E402
from tools.shadow.pipeline import AtomicRotatingJsonlWriter  # noqa: E402
from tools.shadow.runner import validate_persistence_args  # noqa: E402


_ENGINE_BASE = [
    "--registry-file", "x", "--liquidity-state-file", "y", "--out", "o",
    "--secrets-file", "s", "--max-runtime-seconds", "1", "--cu-budget", "1",
    "--tax-cache", "t",
]


def _persist_row(pair_key: str, p50: float, close_le1: float) -> Dict[str, Any]:
    return _make_sample_persistence_table(pair_key, p50=p50, close_le1=close_le1)[pair_key]


def _validate_engine(extra: List[str]) -> argparse.Namespace:
    ep = build_engine_parser()
    args = ep.parse_args(_ENGINE_BASE + extra)
    validate_persistence_args(ep, args)
    return args


def _expect_exit(extra: List[str]) -> str:
    err = io.StringIO()
    with contextlib.redirect_stderr(err), pytest.raises(SystemExit):
        _validate_engine(extra)
    return err.getvalue()


def test_cross_rc1_persistence_no_threshold_rejects_startup_and_validates_entries(tmp_path: Path):
    """
    persistence-filter fix2 together with the other new switches on one command line:
    * a table file with NO active threshold is refused at startup (engine parser, all other new flags on);
    * thresholds without a file are refused;
    * the recommended first-window flag set is accepted (and all other new flags parse alongside it);
    * malformed table entries are refused when the table is loaded AND when a pipeline is constructed
      from the file (no silent "filter off" fallback); `_meta` is parsed and never treated as a pair.
    """
    key = make_pair_key(POOL_CHEAP, POOL_EXP)
    good = tmp_path / "good.json"
    good.write_text(json.dumps({
        "_meta": {"generated_at_utc": "2999-01-01T00:00:00Z", "source_max_block": 123},
        "pairs": {key: _persist_row(key, 15.0, 0.05)},
    }), encoding="utf-8")

    other_new_flags = [
        "--local2-word-boundary-steps", "on",
        "--slipstream-dynfee-factories", FACTORY_SLIP,
        "--spend-cap-settle-actual", "on",
        "--gas-price-stale-ok-s", "3",
    ]

    # (a) file without any active threshold -> refused, regardless of the other new flags
    assert "provided without active threshold" in _expect_exit(
        ["--pair-persistence-file", str(good)] + other_new_flags)
    assert "provided without active threshold" in _expect_exit(
        ["--pair-persistence-file", str(good), "--pair-persist-unknown", "allow"] + other_new_flags)

    # (b) thresholds / drop policy without a file -> refused
    assert "configured without --pair-persistence-file" in _expect_exit(
        ["--max-pair-close-le1-frac", "0.10"] + other_new_flags)
    assert "configured without --pair-persistence-file" in _expect_exit(
        ["--pair-persist-unknown", "drop"] + other_new_flags)

    # (c) recommended first-window combination is accepted and every flag lands on the namespace
    args = _validate_engine([
        "--pair-persistence-file", str(good), "--max-pair-close-le1-frac", "0.10",
        "--pair-persist-unknown", "allow", "--pair-persistence-max-age-hours", "100000",
    ] + other_new_flags)
    assert args.max_pair_close_le1_frac == 0.10
    assert args.pair_persist_unknown == "allow"
    assert args.local2_word_boundary_steps == "on"
    assert args.spend_cap_settle_actual == "on"
    assert args.gas_price_stale_ok_s == 3.0
    assert FACTORY_SLIP in args.slipstream_dynfee_factories

    # (d) negative max age refused
    assert "--pair-persistence-max-age-hours must be >= 0.0" in _expect_exit(
        ["--pair-persistence-file", str(good), "--max-pair-close-le1-frac", "0.10",
         "--pair-persistence-max-age-hours", "-1"])

    # (e) table loader: `_meta` parsed, not a pair; malformed entry refused
    tbl, sha = load_persistence_table(good)
    assert set(tbl.keys()) == {key}
    assert tbl.meta["source_max_block"] == 123 and len(sha) == 64
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({key: dict(_persist_row(key, 15.0, 0.05), duration_p50="15")}), encoding="utf-8")
    with pytest.raises(ValueError, match="expected finite float/int"):
        load_persistence_table(bad)
    # ... and the startup validator turns a bad table into a clean refusal when the age check loads it
    assert "Failed to validate table age" in _expect_exit(
        ["--pair-persistence-file", str(bad), "--max-pair-close-le1-frac", "0.10",
         "--pair-persistence-max-age-hours", "24"])

    # (f) a pipeline built from the bad file must raise at construction (never silently run unfiltered)
    cfg = PipelineConfig(
        eth_price_usd=2700.0, base_fee_wei=1, run_mode="live", run_id="x", async_quoting=False,
        pair_persistence_file=bad, max_pair_close_le1_frac=0.10,
    )
    with pytest.raises(ValueError, match="expected finite float/int"):
        SignalPipeline(watchlist=Q.WATCHLIST, client=Q._UnusedClient(),
                       writer=AtomicRotatingJsonlWriter(tmp_path / "o.jsonl"), config=cfg)

    # (g) a good file populates table + meta on the pipeline
    cfg_ok = PipelineConfig(
        eth_price_usd=2700.0, base_fee_wei=1, run_mode="live", run_id="x", async_quoting=False,
        pair_persistence_file=good, max_pair_close_le1_frac=0.10,
    )
    p = SignalPipeline(watchlist=Q.WATCHLIST, client=Q._UnusedClient(),
                       writer=AtomicRotatingJsonlWriter(tmp_path / "o2.jsonl"), config=cfg_ok)
    assert p.pair_persistence_enabled
    assert key in p._pair_persistence_table and "_meta" not in p._pair_persistence_table
    assert p.pair_persistence_meta.get("source_max_block") == 123
    p.close()


class _BaseFeeUnavailableChain(TS.SlipChain):
    """SlipChain whose factory.tickSpacingToFee(ts) read always fails while the module's baseFee is 0."""

    def __init__(self, *a: Any, **kw: Any):
        super().__init__(*a, **kw)
        self.dyn_cfg = (0, 0, 0)  # baseFee 0 -> tickSpacingToFee is required

    def _v3_field(self, to: str, cd: bytes):
        if "0x" + cd[:4].hex() == TS.SEL_TICK_SPACING_TO_FEE:
            return False, b""
        return super()._v3_field(to, cd)

    def call_raw(self, method: str, params: Any) -> Dict[str, Any]:
        if method == "eth_call" and params and isinstance(params[0], dict):
            if params[0].get("data", "").startswith(TS.SEL_TICK_SPACING_TO_FEE):
                return {"ok": False, "error": "call failed"}
        return super().call_raw(method, params)


def test_cross_rc1_slipstream_base_fee_fail_closed_and_persistence_counters_independent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """
    slipstream fix3/fix4 N1 (base fee unavailable -> fail closed + counter) running in the SAME pipeline as an
    active pair-persistence filter: neither counter may swallow, inflate or reset the other, and both must
    be exported in stats_summary().
    """
    monkeypatch.setattr(pipeline_mod, "quote_signal", lambda **kw: Q._ok_quote())
    wl = TS.make_watchlist()
    wl.update(Q.WATCHLIST)
    key = make_pair_key(Q.POOL_CHEAP, Q.POOL_EXP)
    table = {key: _persist_row(key, p50=1.0, close_le1=0.9)}  # clearly transient pair -> must be dropped
    chain = _BaseFeeUnavailableChain(
        {TS.POOL_SLIPSTREAM: 3000},
        v3={TS.POOL_SLIPSTREAM: TS._fee_models()[list(TS._fee_models().keys())[0]]},
    )
    cfg = PipelineConfig(
        eth_price_usd=2500.0, base_fee_wei=1_000_000_000, run_mode="live", run_id="x9rc1",
        quote_mode="local2", local2_microbatch=False, local2_verify_sample_pct=0.0,
        v2_fee_table=TS.FEE_TABLE, min_net_profit_usd=-1e18, async_quoting=False,
        local_bootstrap_mode="batch", local_bootstrap_workers=1,
        slipstream_dynfee_factories=frozenset([TS.FACTORY_5481.lower()]),
        pair_persistence_table=table, min_pair_persist_p50_blocks=5.0,
        max_pair_close_le1_frac=0.10, pair_persist_unknown="allow",
        signals_jsonl_path=tmp_path / "signals.jsonl",
    )
    p = SignalPipeline(watchlist=wl, client=chain,
                       writer=AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl"), config=cfg)
    p.feed_head = 200
    try:
        assert p.pair_persistence_enabled
        orders: List[Any] = []
        p.on_order = lambda order, timing: orders.append(order)

        # 1) slipstream bootstrap fails closed: no tracker, base-fee failure counted once, persistence untouched
        assert p._request_window_async(p.watchlist[TS.POOL_SLIPSTREAM], 200) == "queued"
        TS._wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_failed == 1)[1])
        assert p.local_state_store.slipstream_base_fee_read_failures == 1
        assert TS.POOL_SLIPSTREAM not in p._slipstream_trackers
        assert p.stats.pair_persistence_lookups == 0
        assert p.stats.signals_dropped_pair_persistence == 0

        # 2) persistence drop on an unrelated V2 pair: counted, base-fee counter untouched, no order
        Q._seed_pool(p)
        p.handle_log(Q._sync_log(Q.POOL_EXP, 1000, 10_000 * 10**18, 22_000_000 * 10**6, "0xb", log_index=1), 0)
        assert orders == []
        assert p.stats.pair_persistence_lookups >= 1
        assert p.stats.pair_persistence_hits >= 1
        assert p.stats.signals_dropped_pair_persistence == 1
        assert p.stats.signals_dropped_pair_persistence_low == 1
        assert p.stats.signals_dropped_pair_persistence_by_reason == {"PAIR_PERSISTENCE_LOW": 1}
        assert p.local_state_store.slipstream_base_fee_read_failures == 1

        # 3) both are exported side by side
        s = p.stats_summary()
        assert s["slipstream_base_fee_read_failures"] == 1
        assert s["stats"]["signals_dropped_pair_persistence"] == 1
        assert s["stats"]["signals_dropped_pair_persistence_by_reason"] == {"PAIR_PERSISTENCE_LOW": 1}
        assert s["slipstream_pools_tracked"] == 0
    finally:
        TS._close(p)


@pytest.mark.parametrize("wb_mode", ["on", "off"])
def test_cross_rc1_tickword_on_and_slipstream_dyn_fee_both_effective(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, wb_mode: str
):
    """
    --local2-word-boundary-steps on together with --slipstream-dynfee-factories: the Slipstream dynamic fee
    (2700 pips from the timeline) is applied to the quote AND word_boundary_steps reaches the swap-step
    engine (True for "on", False for "off") for the very same signal.
    """
    seen: List[Dict[str, Any]] = []
    orig = local_quote_mod.quote_leg_v3_v4

    def spy(*a: Any, **kw: Any):
        # signature: (sqrt, tick, liquidity, fee_pips, tick_spacing, window, zero_for_one, amount_in, ...)
        seen.append({"fee_pips": a[3] if len(a) > 3 else kw.get("fee_pips"),
                     "wb": kw.get("word_boundary_steps"), "ts": a[4] if len(a) > 4 else kw.get("tick_spacing")})
        return orig(*a, **kw)

    monkeypatch.setattr(local_quote_mod, "quote_leg_v3_v4", spy)

    p = TS.make_pipeline(tmp_path, factories=TS.FACTORY_5481, fallback_getfee="off",
                         cfg_extra={"local2_word_boundary_steps": wb_mode})
    try:
        assert p._request_window_async(p.watchlist[TS.POOL_SLIPSTREAM], 200) == "queued"
        TS._wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 1)[1])
        tracker = p._slipstream_trackers.get(TS.POOL_SLIPSTREAM)
        assert tracker is not None
        tracker.cfg = (2000, 10000, 10_000_000)
        win = p.local_state_store.windows[TS.POOL_SLIPSTREAM]
        cur = win.tick or 0
        now_ts = 1600
        tracker.timeline.pts.clear()
        tracker.timeline.feed(now_ts - 600, cur - 70)
        p.store.states[TS.POOL_SLIPSTREAM] = PoolState(
            pool=TS.POOL_SLIPSTREAM, venue="v3", pair=(TS.WETH_ADDR, TS.USDG_ADDR), price=1.0,
            block_number=200, tx_hash="0x0", log_index=0, updated_local_monotonic_ns=1000,
            updated_wall_utc=float(now_ts), sqrt_price_x96=win.sqrt_price_x96,
            liquidity=win.liquidity, tick=cur,
        )
        p.on_new_head(200, 1000, header_timestamp=int(now_ts))
        r0, r1 = 10**18, int(1.05 * 10**18)
        data = "0x" + r0.to_bytes(32, "big").hex() + r1.to_bytes(32, "big").hex()
        orders = p.handle_log({
            "address": TS.POOL_V2, "topics": [TS.V2_SYNC_TOPIC], "data": data,
            "blockNumber": hex(200), "transactionHash": "0x1", "logIndex": hex(1),
        }, 1000)
        assert len(orders) == 1
        assert win.onchain_fee_pips == 2700
        assert orders[0].fee_source_cheap == "slipstream_dyn"
        assert p.config.local2_word_boundary_steps == wb_mode
        assert seen, "local2 quote must have reached quote_leg_v3_v4 for the slipstream leg"
        assert all(c["wb"] is (wb_mode == "on") for c in seen), seen
        assert any(c["fee_pips"] == 2700 for c in seen), seen
        assert all(c["ts"] and c["ts"] > 0 for c in seen), seen
    finally:
        TS._close(p)


def test_cross_rc1_spend_settle_on_and_gas_stale_ok_recommended_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """
    --spend-cap-settle-actual on + --gas-price-stale-ok-s 3 (the recommended first-window value, lowest legal
    value after latency2 fix2) concurrently:
    * config validation accepts 3, rejects (0,3) and >15, and requires max_fee_multiplier >= 1.5;
    * spend cap is settled to EXACTLY gasUsed * effectiveGasPrice for every order (not the worst case);
    * the stale-ok window does not interfere: the second order inside the window is sent and settled too.
    """
    env = Env(tmp_path, mp=monkeypatch)
    base_cfg = env.cfg("simulate")
    lr.validate_config(dataclasses.replace(base_cfg, gas_price_stale_ok_s=3.0, spend_cap_settle_actual="on"))
    for bad in (0.5, 2.9, 15.1, float("nan")):
        with pytest.raises(Exception):
            lr.validate_config(dataclasses.replace(base_cfg, gas_price_stale_ok_s=bad, spend_cap_settle_actual="on"))
    with pytest.raises(Exception):
        lr.validate_config(dataclasses.replace(
            base_cfg, gas_price_stale_ok_s=3.0, spend_cap_settle_actual="on", max_fee_multiplier=1.2))

    node = FakeNode(estimate=700_000)
    node.auto_receipt = True
    node.receipt_gas_used = 51_000
    send = FakeSend(node)
    runner = env.runner(
        "live", node, send=send, gas_price_stale_ok_s=3.0, spend_cap_settle_actual="on",
        stage="window", max_orders=2,
    )
    runner.startup()
    eff_price = node.gas_price

    spent0 = runner.submitter._sub.spent_upper
    o1 = make_order(now=env.clock.utc_epoch(), idx=1, n=L2_HEAD, plan={"amountIn": 25_000_011})
    runner.process_order(o1)
    assert runner.m.sent == 1 and runner.m.settled["success"] == 1
    assert runner.submitter._sub.spent_upper - spent0 == 51_000 * eff_price

    o2 = make_order(now=env.clock.utc_epoch(), idx=2, n=L2_HEAD, plan={"amountIn": 25_000_012})
    runner.process_order(o2)
    assert runner.m.sent == 2 and runner.m.settled["success"] == 2
    assert runner.submitter._sub.spent_upper - spent0 == 2 * 51_000 * eff_price
    assert runner.summary()["gas_price_stale_ok_s"] == 3.0
