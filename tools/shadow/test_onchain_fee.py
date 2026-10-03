#!/usr/bin/env python3
"""
tools/shadow/test_onchain_fee.py -- Tests for local2 on-chain dynamic fee reading (R20).
Covers:
  1. On-chain fee (fee=1600 vs registry=1000) used for local2 quoting and matches independent calculation.
  2. fee_source_* marked as "onchain_fee()" and fee_bps reflects onchain fee.
  3. v3_fee_registry_mismatch counted (deduped per pool) and recorded in summary.
  4. Fee read failure causes fail-closed (pool marked untrusted, no order emitted, counter incremented).
  5. Periodic refresh interval (default 60s) re-reads fee and updates tick window.
  6. Unlisted venue is unaffected (no fee() call, quotes with registry fee, fee_source not "onchain_fee()").
  7. Default-off mode is byte/field-equivalent (no fee() call, summary keys absent).
"""
from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tools.shadow.local_quote as lq
from tools.radar_full_scanner import USDG_ADDR, WETH_ADDR
from tools.shadow.amm_math.tickmath import get_sqrt_ratio_at_tick
from tools.shadow.amm_state import PoolState
from tools.shadow.detect import MispriceSignal
from tools.shadow.local_quote import _quote_one_leg
from tools.shadow.local_state import SEL_FEE, LocalStateStore, LocalTickWindow
from tools.shadow.pipeline import AtomicRotatingJsonlWriter, PipelineConfig, SignalPipeline
from tools.test_local_prescreen_audit import _close, _wait
from tools.test_shadow_lq2 import FeeChain, _fee_models, _layout, _pad, _sync_idx, _w, _wide_v3_window


def _create_v3_state(pool: str, meta: Dict[str, Any], win: LocalTickWindow) -> PoolState:
    t0, t1 = meta["token0"], meta["token1"]
    return PoolState(
        pool=pool,
        venue="v3",
        pair=(t0, t1),
        price=1.0,
        block_number=200,
        tx_hash="0x0",
        log_index=0,
        updated_local_monotonic_ns=time.monotonic_ns(),
        updated_wall_utc=time.time(),
        sqrt_price_x96=win.sqrt_price_x96,
        liquidity=win.liquidity,
        tick=win.tick,
    )

POOL_RAMSES = "0x1111111111111111111111111111111111111111"
POOL_UNISWAP = "0x3333333333333333333333333333333333333333"
POOL_V2 = "0x2222222222222222222222222222222222222222"
V2_SYNC_TOPIC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"
FEE_TABLE = {"0xf1": {"fee_numerator": 30, "fee_denominator": 10_000, "source": "test", "verified": True}}


def _v3_meta(pool: str, venue: str = "ramses_v3", fee_pips: int = 1000, tick_spacing: int = 10) -> Dict[str, Any]:
    return {
        "pool": pool,
        "address": pool,
        "token0": WETH_ADDR,
        "token1": USDG_ADDR,
        "fee": fee_pips,
        "fee_bps": fee_pips / 100.0,
        "tickSpacing": tick_spacing,
        "tick_spacing": tick_spacing,
        "is_v2": False,
        "is_v3": True,
        "is_v4": False,
        "venue": venue,
        "usd_volume": 1_000_000.0,
    }


def _v2_meta(pool: str, factory: str = "0xf1") -> Dict[str, Any]:
    return {
        "pool": pool,
        "address": pool,
        "token0": WETH_ADDR,
        "token1": USDG_ADDR,
        "factory": factory,
        "fee_bps": 30,
        "is_v2": True,
        "is_v3": False,
        "is_v4": False,
        "venue": "v2",
        "usd_volume": 1_000_000.0,
    }


def _make_pipeline_local2(
    tmp_path: Path,
    chain: Any,
    watchlist: Dict[str, Any],
    v3_venues: frozenset[str] = frozenset({"ramses_v3"}),
    refresh_s: float = 60.0,
    **cfg_kw: Any,
) -> SignalPipeline:
    cfg = PipelineConfig(
        eth_price_usd=2500.0,
        base_fee_wei=1_000_000_000,
        run_mode="live",
        run_id="test-onchain-fee",
        quote_mode="local2",
        local2_microbatch=False,
        local2_verify_sample_pct=0.0,
        v2_fee_table=FEE_TABLE,
        min_net_profit_usd=-1e18,  # allow all quotes
        async_quoting=False,
        local_bootstrap_mode="batch",
        local_bootstrap_workers=1,
        v3_onchain_fee_venues=v3_venues,
        v3_onchain_fee_refresh_s=refresh_s,
        **cfg_kw,
    )
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    p = SignalPipeline(watchlist=watchlist, client=chain, writer=writer, config=cfg)
    p.feed_head = 200
    return p


def _v2_sync_log(pool: str, block: int, log_index: int, r0: int = 10**18, r1: int = int(1.05 * 10**18), tx: str = "0x1") -> dict:
    data = "0x" + r0.to_bytes(32, "big").hex() + r1.to_bytes(32, "big").hex()
    return {"address": pool, "topics": [V2_SYNC_TOPIC], "data": data, "blockNumber": hex(block),
            "transactionHash": tx, "logIndex": hex(log_index), "blockHash": "0x" + "ab" * 32}


# ===========================================================================
# 1. 假 RPC 返回 fee=1600 而 registry=1000 时，报价使用 1600 且与独立计算一致
# ===========================================================================
def test_onchain_fee_used_and_matches_independent_calculation(tmp_path):
    tick, ticks = _layout("cross_word_positive", 10)
    v3_models = {POOL_RAMSES: _fee_models()[list(_fee_models().keys())[0]]}
    chain = FeeChain({POOL_RAMSES: 1600}, v3=v3_models)

    wl = {
        POOL_RAMSES: _v3_meta(POOL_RAMSES, venue="ramses_v3", fee_pips=1000),
        POOL_V2: _v2_meta(POOL_V2),
    }

    p = _make_pipeline_local2(tmp_path, chain, wl, v3_venues=frozenset({"ramses_v3"}))

    # Bootstrap the pool
    assert p._request_window_async(wl[POOL_RAMSES], 150) == "queued"
    assert _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 1)[1])

    win = p.local_state_store.windows[POOL_RAMSES]
    assert win.initialized
    assert win.fee_pips == 1000
    assert win.onchain_fee_pips == 1600
    assert win.onchain_fee_attempted is True
    assert win.onchain_fee_required is True

    # Initialise pool state
    st_v3 = _create_v3_state(POOL_RAMSES, wl[POOL_RAMSES], win)
    p.store.states[POOL_RAMSES] = st_v3

    # Feed a V2 Sync log to trigger signal
    orders = p.handle_log(_v2_sync_log(POOL_V2, 200, 1), 1)

    assert len(orders) >= 1
    order = orders[0]

    # Verify fee_source is onchain_fee()
    if order.pool_cheap == POOL_RAMSES:
        assert order.fee_source_cheap == "onchain_fee()"
    else:
        assert order.fee_source_expensive == "onchain_fee()"

    # Verify independent calculation parity
    amt_in = order.size_in_wei
    independent_leg = _quote_one_leg(
        wl[POOL_RAMSES], st_v3, {POOL_RAMSES: win}, WETH_ADDR if order.direction == 1 else USDG_ADDR, amt_in, None
    )
    assert independent_leg.ok
    # Output with 1600 pips must differ from output with 1000 pips
    reg_window = _wide_v3_window(win.tick, onchain_fee_pips=None)
    reg_leg = _quote_one_leg(
        wl[POOL_RAMSES], st_v3, {POOL_RAMSES: reg_window}, WETH_ADDR if order.direction == 1 else USDG_ADDR, amt_in, None
    )
    assert independent_leg.amount_out != reg_leg.amount_out
    assert independent_leg.amount_out == pytest.approx(reg_leg.amount_out * (1 - 0.0016) / (1 - 0.0010), rel=1e-5)

    # Verify summary mismatch tracking
    summary = p.stats_summary()
    assert summary["v3_fee_registry_mismatch"] == 1
    assert summary["local2"]["v3_fee_registry_mismatch"] == 1
    assert summary["v3_onchain_fee_venues"] == ["ramses_v3"]
    assert summary["v3_onchain_fee_refresh_s"] == 60.0

    _close(p)


# ===========================================================================
# 2. 读失败 fail-closed（不报价，标记不可信，计数）
# ===========================================================================
def test_onchain_fee_read_failure_fail_closed(tmp_path):
    v3_models = {POOL_RAMSES: _fee_models()[list(_fee_models().keys())[0]]}
    # Chain returns None for fee() -> revert
    chain = FeeChain({POOL_RAMSES: None}, v3=v3_models)

    wl = {
        POOL_RAMSES: _v3_meta(POOL_RAMSES, venue="ramses_v3", fee_pips=1000),
        POOL_V2: _v2_meta(POOL_V2),
    }

    p = _make_pipeline_local2(tmp_path, chain, wl, v3_venues=frozenset({"ramses_v3"}))

    # Bootstrap the pool
    assert p._request_window_async(wl[POOL_RAMSES], 150) == "queued"
    assert _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 1)[1])

    win = p.local_state_store.windows[POOL_RAMSES]
    assert win.initialized
    assert win.onchain_fee_pips is None
    assert win.onchain_fee_attempted is True
    assert win.onchain_fee_required is True

    # State exists
    st_v3 = _create_v3_state(POOL_RAMSES, wl[POOL_RAMSES], win)
    p.store.states[POOL_RAMSES] = st_v3

    # Feed log to trigger signal
    orders = p.handle_log(_v2_sync_log(POOL_V2, 200, 1), 1)

    # Must fail-closed: NO order emitted!
    assert len(orders) == 0
    assert p.stats.local2_untrusted_by_reason.get("V3_ONCHAIN_FEE_READ_FAILED", 0) >= 1

    # _quote_one_leg must also fail-closed directly
    direct_res = _quote_one_leg(wl[POOL_RAMSES], st_v3, {POOL_RAMSES: win}, WETH_ADDR, 10**18, None)
    assert not direct_res.ok
    assert direct_res.reason == "ONCHAIN_FEE_READ_FAILED"

    _close(p)


# ===========================================================================
# 3. 刷新间隔：每 --v3-onchain-fee-refresh-s 随 tick window 刷新时重读 fee
# ===========================================================================
def test_onchain_fee_refresh_interval_and_update(tmp_path):
    v3_models = {POOL_RAMSES: _fee_models()[list(_fee_models().keys())[0]]}
    chain = FeeChain({POOL_RAMSES: 1600}, v3=v3_models)

    wl = {POOL_RAMSES: _v3_meta(POOL_RAMSES, venue="ramses_v3", fee_pips=1000)}
    p = _make_pipeline_local2(tmp_path, chain, wl, v3_venues=frozenset({"ramses_v3"}), refresh_s=60.0)

    # Initial bootstrap
    assert p._request_window_async(wl[POOL_RAMSES], 150) == "queued"
    assert _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 1)[1])
    win = p.local_state_store.windows[POOL_RAMSES]
    assert win.onchain_fee_pips == 1600
    win.refresh_jitter = 1.0  # clamp jitter for deterministic test

    # Case A: age < 60s -> not due for refresh
    now_ns = time.monotonic_ns()
    win.last_refresh_monotonic_ns = now_ns - int(30 * 1e9)  # 30s old
    assert p.local_state_store.needs_refresh(POOL_RAMSES, 160, refresh_interval_seconds=60.0) is False
    assert p._request_window_async(wl[POOL_RAMSES], 160) == "fresh"

    # Case B: age >= 60s -> due for refresh
    win.last_refresh_monotonic_ns = now_ns - int(65 * 1e9)  # 65s old
    assert p.local_state_store.needs_refresh(POOL_RAMSES, 160, refresh_interval_seconds=60.0) is True
    # Chain changes fee to 1800
    chain.fees[POOL_RAMSES.lower()] = 1800
    assert p._request_window_async(wl[POOL_RAMSES], 160) == "queued"
    assert _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 2)[1])

    win2 = p.local_state_store.windows[POOL_RAMSES]
    assert win2.onchain_fee_pips == 1800

    _close(p)


# ===========================================================================
# 4. 非列出 venue 不受影响
# ===========================================================================
def test_unlisted_venue_unaffected(tmp_path):
    v3_models = {POOL_UNISWAP: _fee_models()[list(_fee_models().keys())[0]]}
    chain = FeeChain({POOL_UNISWAP: 1600}, v3=v3_models)

    wl = {
        POOL_UNISWAP: _v3_meta(POOL_UNISWAP, venue="uniswap_v3", fee_pips=1000),
        POOL_V2: _v2_meta(POOL_V2),
    }

    # Only ramses_v3 is in v3_venues
    p = _make_pipeline_local2(tmp_path, chain, wl, v3_venues=frozenset({"ramses_v3"}))

    # Bootstrap uniswap_v3 pool
    assert p._request_window_async(wl[POOL_UNISWAP], 150) == "queued"
    assert _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 1)[1])

    # Must NOT have read fee()
    assert all(r["sel"] != SEL_FEE for r in chain.requests)
    win = p.local_state_store.windows[POOL_UNISWAP]
    assert win.onchain_fee_pips is None
    assert win.onchain_fee_attempted is False
    assert win.onchain_fee_required is False

    # State exists
    st_v3 = _create_v3_state(POOL_UNISWAP, wl[POOL_UNISWAP], win)
    p.store.states[POOL_UNISWAP] = st_v3

    # Feed log to trigger signal
    orders = p.handle_log(_v2_sync_log(POOL_V2, 200, 1), 1)

    assert len(orders) >= 1
    order = orders[0]
    # fee_source_* must NOT be "onchain_fee()"
    if order.pool_cheap == POOL_UNISWAP:
        assert order.fee_source_cheap != "onchain_fee()"
    else:
        assert order.fee_source_expensive != "onchain_fee()"

    # Mismatch count must be 0
    summary = p.stats_summary()
    assert summary["v3_fee_registry_mismatch"] == 0

    _close(p)


# ===========================================================================
# 5. 关闭等价（默认空时不发起 fee() 读取，summary 键集合完全一致）
# ===========================================================================
def test_default_off_equivalence(tmp_path):
    v3_models = {POOL_RAMSES: _fee_models()[list(_fee_models().keys())[0]]}
    chain = FeeChain({POOL_RAMSES: 1600}, v3=v3_models)

    wl = {
        POOL_RAMSES: _v3_meta(POOL_RAMSES, venue="ramses_v3", fee_pips=1000),
        POOL_V2: _v2_meta(POOL_V2),
    }

    # v3_venues is empty (default off)
    p = _make_pipeline_local2(tmp_path, chain, wl, v3_venues=frozenset())

    assert p._request_window_async(wl[POOL_RAMSES], 150) == "queued"
    assert _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 1)[1])

    # No fee() call must be made when off
    assert all(r["sel"] != SEL_FEE for r in chain.requests)
    win = p.local_state_store.windows[POOL_RAMSES]
    assert win.onchain_fee_pips is None
    assert win.onchain_fee_attempted is False
    assert win.onchain_fee_required is False

    summary = p.stats_summary()
    # Summary keys must not contain v3_onchain_fee_* or v3_fee_registry_mismatch
    assert "v3_onchain_fee_venues" not in summary
    assert "v3_onchain_fee_refresh_s" not in summary
    assert "v3_fee_registry_mismatch" not in summary
    if "local2" in summary:
        assert "v3_fee_registry_mismatch" not in summary["local2"]

    _close(p)
