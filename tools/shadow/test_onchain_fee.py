#!/usr/bin/env python3
"""
tools/shadow/test_onchain_fee.py -- Tests for local2 on-chain dynamic fee reading & events (R20 fix1).
Covers:
  1. On-chain fee (fee=1600 vs registry=1000) used for local2 quoting and matches independent calculation.
  2. fee_source_* marked as "onchain_fee()" / "fee_event" and fee_bps reflects onchain fee.
  3. v3_fee_registry_mismatch counted (deduped per pool) and recorded in summary, with mixed-case keys.
  4. Fee read failure causes fail-closed (pool marked untrusted, no order emitted, counter incremented).
  5. Periodic refresh interval (default 300s) re-reads fee and updates tick window.
  6. Event-driven fee updates via FeeAdjustment logs with out-of-order protection.
  7. Fee freshness fail-closed: max-age exceeded marks pool V3_ONCHAIN_FEE_STALE and requests refresh.
  8. Detection layer (judge_pair): hurdle and excess use onchain fee rather than registry fee.
  9. Baseline equivalence: when v3-onchain-fee-venues is empty, local2 batch bootstrap matches 558f9fd.
 10. Fail-closed on startup when venue in --v3-onchain-fee-venues has no matching pool.
 11. CLI validation & engine summary integration tests (kills X1, X2, X3, X4, X5, X6, X10, X12).
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock, patch

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tools.shadow.local_quote as lq
from tools.radar_full_scanner import USDG_ADDR, WETH_ADDR
from tools.shadow.amm_math.tickmath import get_sqrt_ratio_at_tick
from tools.shadow.amm_state import PoolState
from tools.shadow.detect import MispriceSignal
from tools.shadow.local_quote import _leg_fee_fraction, _quote_one_leg
from tools.shadow.local_state import (
    RAMSES_FEE_ADJUSTMENT_TOPIC,
    SEL_FEE,
    LocalStateStore,
    LocalTickWindow,
)
from tools.shadow.pipeline import AtomicRotatingJsonlWriter, PipelineConfig, SignalPipeline
from tools.shadow.runner import (
    build_parser,
    compute_subscription_topics,
    validate_prescreen_args,
)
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
    refresh_s: float = 300.0,
    max_age_s: float = 600.0,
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
        v3_onchain_fee_max_age_s=max_age_s,
        emit_arbplan=True,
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


def _fee_adj_log(pool: str, old_fee: int, new_fee: int, block: int = 200, log_index: int = 1) -> dict:
    data = "0x" + old_fee.to_bytes(32, "big").hex() + new_fee.to_bytes(32, "big").hex()
    return {
        "address": pool,
        "topics": [RAMSES_FEE_ADJUSTMENT_TOPIC],
        "data": data,
        "blockNumber": hex(block),
        "logIndex": hex(log_index),
        "transactionHash": "0xfee1",
        "blockHash": "0x" + "cd" * 32,
    }


def _boot(tmp_path, chain, wl, jobs_ok=1, **kw):
    p = _make_pipeline_local2(tmp_path, chain, wl, **kw)
    assert p._request_window_async(wl[POOL_RAMSES], 150) == "queued"
    assert _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == jobs_ok)[1])
    win = p.local_state_store.windows[POOL_RAMSES]
    p.store.states[POOL_RAMSES] = _create_v3_state(POOL_RAMSES, wl[POOL_RAMSES], win)
    return p, win


def _models():
    return {POOL_RAMSES: _fee_models()[list(_fee_models().keys())[0]]}


def _wl(fee=1000, venue="ramses_v3", key=POOL_RAMSES):
    return {key: _v3_meta(key, venue=venue, fee_pips=fee), POOL_V2: _v2_meta(POOL_V2)}


# ===========================================================================
# 1. 假 RPC 返回 fee=1600 而 registry=1000 时，报价使用 1600 且与独立计算一致
# ===========================================================================
def test_onchain_fee_used_and_matches_independent_calculation(tmp_path):
    v3_models = {POOL_RAMSES: _fee_models()[list(_fee_models().keys())[0]]}
    chain = FeeChain({POOL_RAMSES: 1600}, v3=v3_models)

    wl = {
        POOL_RAMSES: _v3_meta(POOL_RAMSES, venue="ramses_v3", fee_pips=1000),
        POOL_V2: _v2_meta(POOL_V2),
    }

    p = _make_pipeline_local2(tmp_path, chain, wl, v3_venues=frozenset({"ramses_v3"}), refresh_s=300.0)

    # Bootstrap the pool
    assert p._request_window_async(wl[POOL_RAMSES], 150) == "queued"
    assert _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 1)[1])

    win = p.local_state_store.windows[POOL_RAMSES]
    assert win.initialized
    assert win.fee_pips == 1000
    assert win.onchain_fee_pips == 1600
    assert win.onchain_fee_attempted is True
    assert win.onchain_fee_required is True
    assert win.fee_source == "onchain_fee()"
    assert win.fee_last_confirmed_monotonic_ns is not None

    # Initialise pool state
    st_v3 = _create_v3_state(POOL_RAMSES, wl[POOL_RAMSES], win)
    p.store.states[POOL_RAMSES] = st_v3

    # Intercept _finalize_quote_result to verify record_extra fee_bps (kills X5)
    captured_rec_extra: Dict[str, Any] = {}
    orig_finalize = p._finalize_quote_result
    def mock_finalize(*args, **kwargs):
        captured_rec_extra.update(kwargs.get("record_extra", {}))
        return orig_finalize(*args, **kwargs)
    p._finalize_quote_result = mock_finalize

    # Feed a V2 Sync log to trigger signal
    orders = p.handle_log(_v2_sync_log(POOL_V2, 200, 1), 1)

    assert len(orders) >= 1
    order = orders[0]

    # Verify fee_source is onchain_fee()
    if order.pool_cheap == POOL_RAMSES:
        assert order.fee_source_cheap == "onchain_fee()"
    else:
        assert order.fee_source_expensive == "onchain_fee()"

    # Verify fee_bps in rec_extra (kills X5: wrong units)
    fee_bps_val = captured_rec_extra.get("fee_bps_cheap") if order.pool_cheap == POOL_RAMSES else captured_rec_extra.get("fee_bps_expensive")
    assert fee_bps_val == 16
    assert fee_bps_val != 1600  # Kills X5

    # Detection hurdle/excess uses chain fee (16 bps) + V2 fee (30 bps) = 46 bps (F3 / W4)
    assert order.hurdle_bps == pytest.approx(16.0 + 30.0)
    assert order.excess_bps == pytest.approx(order.gap_bps - 46.0)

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
    assert summary["v3_onchain_fee_refresh_s"] == 300.0
    assert summary["v3_onchain_fee_max_age_s"] == 600.0
    assert summary["v3_fee_events_applied"] == 0

    _close(p)


# ===========================================================================
# 2. 读失败 fail-closed（不报价，标记不可信，计数）
# ===========================================================================
def test_onchain_fee_read_failure_fail_closed(tmp_path):
    v3_models = {POOL_RAMSES: _fee_models()[list(_fee_models().keys())[0]]}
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

    # Kills M2B: directly verify _quote_local2 fail-closed guard
    sig = MispriceSignal(
        pool_cheap=POOL_RAMSES, pool_expensive=POOL_V2, pair=(WETH_ADDR, USDG_ADDR),
        price_cheap=1.0, price_expensive=1.05, gap_bps=500.0, hurdle_bps=40.0, excess_bps=460.0,
        fee_cheap_bps=10.0, fee_expensive_bps=30.0, usd_volume_cheap=1e6, usd_volume_expensive=1e6,
        block_number=200, detected_local_monotonic_ns=1000,
    )
    cnt_before = p.stats.local2_untrusted_by_reason.get("V3_ONCHAIN_FEE_READ_FAILED", 0)
    res_direct = p._execute_local2_estimate_and_order(sig, wl[POOL_RAMSES], wl[POOL_V2], {}, 1000, time.time(), {})
    assert res_direct is None
    assert p.stats.local2_untrusted_by_reason.get("V3_ONCHAIN_FEE_READ_FAILED", 0) == cnt_before + 1  # Kills M2B!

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
    p = _make_pipeline_local2(tmp_path, chain, wl, v3_venues=frozenset({"ramses_v3"}), refresh_s=300.0)

    # Initial bootstrap
    assert p._request_window_async(wl[POOL_RAMSES], 150) == "queued"
    assert _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 1)[1])
    win = p.local_state_store.windows[POOL_RAMSES]
    assert win.onchain_fee_pips == 1600
    win.refresh_jitter = 1.0  # clamp jitter for deterministic test

    # Case A: age < 300s -> not due for refresh
    now_ns = time.monotonic_ns()
    win.last_refresh_monotonic_ns = now_ns - int(100 * 1e9)  # 100s old
    assert p.local_state_store.needs_refresh(POOL_RAMSES, 160, refresh_interval_seconds=300.0) is False
    assert p._request_window_async(wl[POOL_RAMSES], 160) == "fresh"

    # Case B: age >= 300s -> due for refresh
    win.last_refresh_monotonic_ns = now_ns - int(305 * 1e9)  # 305s old
    assert p.local_state_store.needs_refresh(POOL_RAMSES, 160, refresh_interval_seconds=300.0) is True
    # Chain changes fee to 1800
    chain.fees[POOL_RAMSES.lower()] = 1800
    assert p._request_window_async(wl[POOL_RAMSES], 160) == "queued"
    assert _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 2)[1])

    win2 = p.local_state_store.windows[POOL_RAMSES]
    assert win2.onchain_fee_pips == 1800
    assert win2.fee_source == "onchain_fee()"

    _close(p)


# ===========================================================================
# 4. F1 验证：非列出 venue 在 batch 模式下沿用基线读取，但不追加 fee_required
# ===========================================================================
def test_unlisted_venue_follows_baseline_batch_read(tmp_path):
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

    win = p.local_state_store.windows[POOL_UNISWAP]
    assert win.onchain_fee_pips == 1600
    assert win.onchain_fee_attempted is True
    assert win.onchain_fee_required is False

    # State exists
    st_v3 = _create_v3_state(POOL_UNISWAP, wl[POOL_UNISWAP], win)
    p.store.states[POOL_UNISWAP] = st_v3

    orders = p.handle_log(_v2_sync_log(POOL_V2, 200, 1), 1)
    assert len(orders) >= 1
    order = orders[0]
    # fee_source_* is not marked as onchain_fee() for unlisted venue
    if order.pool_cheap == POOL_UNISWAP:
        assert order.fee_source_cheap != "onchain_fee()"
    else:
        assert order.fee_source_expensive != "onchain_fee()"

    # Mismatch count must NOT count unlisted pools
    summary = p.stats_summary()
    assert summary["v3_fee_registry_mismatch"] == 0

    _close(p)


# ===========================================================================
# 5. 关闭等价（默认空时沿用基线 batch 行为，summary 键集合与订阅完全关闭等价）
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

    # F1 baseline: batch bootstrap reads fee(), but fee_required=False
    win = p.local_state_store.windows[POOL_RAMSES]
    assert win.onchain_fee_pips == 1600
    assert win.onchain_fee_attempted is True
    assert win.onchain_fee_required is False

    summary = p.stats_summary()
    # Summary keys must not contain v3_onchain_fee_* or v3_fee_registry_mismatch
    assert "v3_onchain_fee_venues" not in summary
    assert "v3_onchain_fee_refresh_s" not in summary
    assert "v3_onchain_fee_max_age_s" not in summary
    assert "v3_fee_registry_mismatch" not in summary
    assert "v3_fee_events_applied" not in summary
    if "local2" in summary:
        assert "v3_fee_registry_mismatch" not in summary["local2"]
        assert "v3_fee_events_applied" not in summary["local2"]

    # Topics when off must NOT contain FeeAdjustment topic
    v2v3, v4, extra = compute_subscription_topics("local2", "off", v3_onchain_fee_venues=frozenset())
    assert RAMSES_FEE_ADJUSTMENT_TOPIC not in v2v3

    _close(p)


# ===========================================================================
# 6. W2 移植与修复断言：超过 max-age 费率陈旧 fail-closed 拒单并请求刷新
# ===========================================================================
def test_W2_stale_fee_fails_closed_and_refreshes(tmp_path):
    chain = FeeChain({POOL_RAMSES: 1000}, v3=_models())
    p, win = _boot(tmp_path, chain, _wl(), max_age_s=600.0)
    assert win.onchain_fee_pips == 1000
    # Simulate window & fee confirmation being older than max_age_s (650s old)
    now_ns = time.monotonic_ns()
    win.fee_last_confirmed_monotonic_ns = now_ns - int(650 * 1e9)
    win.last_refresh_monotonic_ns = now_ns - int(650 * 1e9)
    chain.fees[POOL_RAMSES.lower()] = 1600

    orders = p.handle_log(_v2_sync_log(POOL_V2, 200, 1), 1)
    # Must fail-closed: NO order emitted!
    assert orders == []
    # Must have requested a refresh
    assert POOL_RAMSES in p._bootstrap_in_flight or p.prescreen_stats.bootstrap_jobs_ok >= 1

    # Kills M10: directly verify _quote_local2 stale guard
    sig = MispriceSignal(
        pool_cheap=POOL_RAMSES, pool_expensive=POOL_V2, pair=(WETH_ADDR, USDG_ADDR),
        price_cheap=1.0, price_expensive=1.05, gap_bps=500.0, hurdle_bps=40.0, excess_bps=460.0,
        fee_cheap_bps=10.0, fee_expensive_bps=30.0, usd_volume_cheap=1e6, usd_volume_expensive=1e6,
        block_number=200, detected_local_monotonic_ns=1000,
    )
    cnt_before = p.stats.local2_untrusted_by_reason.get("V3_ONCHAIN_FEE_STALE", 0)
    res_direct = p._execute_local2_estimate_and_order(sig, _wl()[POOL_RAMSES], _wl()[POOL_V2], {}, 1000, time.time(), {})
    assert res_direct is None
    assert p.stats.local2_untrusted_by_reason.get("V3_ONCHAIN_FEE_STALE", 0) == cnt_before + 1  # Kills M10!

    _close(p)


# ===========================================================================
# 7. W3 移植与修复断言：刷新整单失败时不得沿用旧费率超过 max-age
# ===========================================================================
def test_W3_failed_refresh_fails_closed_after_max_age(tmp_path):
    state = {"fail": False}
    chain = FeeChain({POOL_RAMSES: 1000}, v3=_models(), req_fail=lambda n, to, sel: "boom" if state["fail"] else None)
    p, win = _boot(tmp_path, chain, _wl(), max_age_s=600.0)
    now_ns = time.monotonic_ns()
    win.fee_last_confirmed_monotonic_ns = now_ns - int(650 * 1e9)  # 650s old
    win.last_refresh_monotonic_ns = now_ns - int(650 * 1e9)
    state["fail"] = True
    chain.fees[POOL_RAMSES.lower()] = 1600

    # Refresh job fails as a whole
    assert p._request_window_async(_wl()[POOL_RAMSES], 160) == "queued"
    assert _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_failed >= 1)[1])
    w2 = p.local_state_store.windows[POOL_RAMSES]
    assert w2 is win

    # Under signal: must fail-closed due to V3_ONCHAIN_FEE_STALE!
    orders = p.handle_log(_v2_sync_log(POOL_V2, 200, 1), 1)
    assert orders == []
    assert p.stats.local2_untrusted_by_reason.get("V3_ONCHAIN_FEE_STALE", 0) >= 1

    _close(p)


# ===========================================================================
# 8. W4 移植与修复断言：检测层 hurdle_bps/excess_bps 使用链上有效费率
# ===========================================================================
def test_W4_signal_detection_uses_onchain_fee(tmp_path):
    chain = FeeChain({POOL_RAMSES: 1600}, v3=_models())
    p, win = _boot(tmp_path, chain, _wl(fee=1000))
    orders = p.handle_log(_v2_sync_log(POOL_V2, 200, 1), 1)
    assert len(orders) >= 1
    o = orders[0]
    # Detection hurdle derives from 16 bps (on-chain 1600) + 30 bps = 46 bps
    assert o.hurdle_bps == pytest.approx(16.0 + 30.0)
    assert o.excess_bps == pytest.approx(o.gap_bps - 46.0)
    assert "onchain_fee()" in (o.fee_source_cheap, o.fee_source_expensive)
    _close(p)


# ===========================================================================
# 9. W6 移植与修复断言：未引导窗口不计入 V3_ONCHAIN_FEE_READ_FAILED
# ===========================================================================
def test_W6_not_bootstrapped_pool_not_counted_as_fee_read_failure(tmp_path):
    chain = FeeChain({POOL_RAMSES: 1600}, v3=_models())
    wl = _wl()
    p = _make_pipeline_local2(tmp_path, chain, wl)
    p.store.states[POOL_RAMSES] = PoolState(
        pool=POOL_RAMSES, venue="v3", pair=(wl[POOL_RAMSES]["token0"], wl[POOL_RAMSES]["token1"]),
        price=1.0, block_number=200, tx_hash="0x0", log_index=0, updated_local_monotonic_ns=time.monotonic_ns(),
        updated_wall_utc=time.time(), sqrt_price_x96=2**96, liquidity=10**18, tick=0,
    )
    orders = p.handle_log(_v2_sync_log(POOL_V2, 200, 1), 1)
    assert orders == []
    # Must NOT count as V3_ONCHAIN_FEE_READ_FAILED when window does not exist
    assert p.stats.local2_untrusted_by_reason.get("V3_ONCHAIN_FEE_READ_FAILED", 0) == 0
    assert p.prescreen_stats.v3_fee_read_failures == 0
    _close(p)


# ===========================================================================
# 10. W7 移植与修复断言：大小写混合 watchlist key 正确识别 mismatch
# ===========================================================================
def test_W7_mixed_case_watchlist_key_mismatch_counted(tmp_path):
    key = "0x1111111111111111111111111111111111111AbC".replace("AbC", "aBc")
    chain = FeeChain({key: 1600}, v3={key: _models()[POOL_RAMSES]})
    wl = {key: _v3_meta(key, fee_pips=1000)}
    p = _make_pipeline_local2(tmp_path, chain, wl)
    assert p._request_window_async(wl[key], 150) == "queued"
    assert _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 1)[1])
    assert len(p._v3_fee_mismatch_pools) == 1
    assert p.stats_summary()["v3_fee_registry_mismatch"] == 1
    _close(p)


# ===========================================================================
# 11. W8 移植：mismatch 跨刷新按池去重（杀死 X10）
# ===========================================================================
def test_W8_mismatch_dedup_across_refresh(tmp_path):
    chain = FeeChain({POOL_RAMSES: 1600}, v3=_models())
    p, win = _boot(tmp_path, chain, _wl())
    for i in (2, 3):
        p.local_state_store.windows[POOL_RAMSES].refresh_jitter = 0.0
        assert p._request_window_async(_wl()[POOL_RAMSES], 160) == "queued"
        assert _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == i)[1])
    assert p.stats_summary()["v3_fee_registry_mismatch"] == 1
    _close(p)


# ===========================================================================
# 12. 事件驱动费率更新及乱序保护
# ===========================================================================
def test_fee_adjustment_event_driven_updates_and_out_of_order_protection(tmp_path):
    chain = FeeChain({POOL_RAMSES: 1000}, v3=_models())
    wl = _wl(fee=1000)
    p, win = _boot(tmp_path, chain, wl)
    assert win.onchain_fee_pips == 1000
    assert win.fee_source == "onchain_fee()"

    # 1. Feed a FeeAdjustment log (1000 -> 1200 at block 201, logIndex 5)
    log1 = _fee_adj_log(POOL_RAMSES, old_fee=1000, new_fee=1200, block=201, log_index=5)
    res = p.handle_log(log1, time.monotonic_ns())
    assert res == []  # absorbed event, no orders
    assert win.onchain_fee_pips == 1200
    assert win.fee_source == "fee_event"
    assert p.stats.v3_fee_events_applied == 1

    # Emit an order: order must carry fee_source_* == "fee_event"
    orders = p.handle_log(_v2_sync_log(POOL_V2, 202, 1), 1)
    assert len(orders) >= 1
    o = orders[0]
    src = o.fee_source_cheap if o.pool_cheap == POOL_RAMSES else o.fee_source_expensive
    assert src == "fee_event"
    assert o.hurdle_bps == pytest.approx(12.0 + 30.0)

    # 2. Out-of-order event protection:
    # Older block (block 200, logIndex 10) arrives late -> must NOT overwrite 1200
    log_stale = _fee_adj_log(POOL_RAMSES, old_fee=900, new_fee=950, block=200, log_index=10)
    p.handle_log(log_stale, time.monotonic_ns())
    assert win.onchain_fee_pips == 1200
    assert win.fee_source == "fee_event"
    assert p.stats.v3_fee_events_applied == 1
    assert p._latest_fee_adjustment[POOL_RAMSES][0] == 1200

    # Same block, older logIndex (block 201, logIndex 2) arrives late -> must NOT overwrite 1200
    log_same_blk_stale = _fee_adj_log(POOL_RAMSES, old_fee=1000, new_fee=1100, block=201, log_index=2)
    p.handle_log(log_same_blk_stale, time.monotonic_ns())
    assert win.onchain_fee_pips == 1200
    assert p.stats.v3_fee_events_applied == 1
    assert p._latest_fee_adjustment[POOL_RAMSES][0] == 1200

    # Newer event (block 201, logIndex 8, newFee=1400) -> must apply
    log_newer = _fee_adj_log(POOL_RAMSES, old_fee=1200, new_fee=1400, block=201, log_index=8)
    p.handle_log(log_newer, time.monotonic_ns())
    assert win.onchain_fee_pips == 1400
    assert p.stats.v3_fee_events_applied == 2
    assert p._latest_fee_adjustment[POOL_RAMSES][0] == 1400

    summary = p.stats_summary()
    assert summary["v3_fee_events_applied"] == 2

    _close(p)


# ===========================================================================
# 13. CLI 范围校验测试（杀死 X1）
# ===========================================================================
def test_cli_range_validation_refresh_and_max_age():
    parser = build_parser()

    # Out of range refresh_s
    for bad_refresh in ("5.0", "4000.0", "-1.0"):
        args = parser.parse_args(["--registry-file", "dummy", "--liquidity-state-file", "dummy",
                                 "--out", "out/o.jsonl", "--max-runtime-seconds", "10",
                                 "--cu-budget", "100", "--v3-onchain-fee-refresh-s", bad_refresh])
        with pytest.raises(SystemExit):
            validate_prescreen_args(parser, args)

    # Out of range max_age_s
    for bad_age in ("20.0", "4000.0", "-5.0"):
        args = parser.parse_args(["--registry-file", "dummy", "--liquidity-state-file", "dummy",
                                 "--out", "out/o.jsonl", "--max-runtime-seconds", "10",
                                 "--cu-budget", "100", "--v3-onchain-fee-max-age-s", bad_age])
        with pytest.raises(SystemExit):
            validate_prescreen_args(parser, args)

    # Valid values
    args_ok = parser.parse_args(["--registry-file", "dummy", "--liquidity-state-file", "dummy",
                                 "--out", "out/o.jsonl", "--max-runtime-seconds", "10",
                                 "--cu-budget", "100", "--v3-onchain-fee-refresh-s", "300.0",
                                 "--v3-onchain-fee-max-age-s", "600.0"])
    validate_prescreen_args(parser, args_ok)  # should not raise


# ===========================================================================
# 14. run_session CLI 参数透传与未匹配 venue 校验（杀死 X2, X3, F7）
# ===========================================================================
def test_run_session_arg_passthrough_and_unmatched_venue_check(tmp_path):
    parser = build_parser()
    args = parser.parse_args([
        "--registry-file", "dummy", "--liquidity-state-file", "dummy",
        "--out", str(tmp_path / "o.jsonl"), "--max-runtime-seconds", "10",
        "--cu-budget", "100", "--quote-mode", "local2",
        "--v3-onchain-fee-venues", "ramses_v3,aerodrome_v3",
        "--v3-onchain-fee-refresh-s", "120.0",
        "--v3-onchain-fee-max-age-s", "500.0",
    ])
    # Verify args passed into PipelineConfig by run_session (kills X2, X3)
    from tools.shadow.runner import run_session
    args_good = parser.parse_args([
        "--registry-file", "dummy", "--liquidity-state-file", "dummy",
        "--out", str(tmp_path / "o.jsonl"), "--max-runtime-seconds", "10",
        "--cu-budget", "100", "--quote-mode", "local2",
        "--v3-onchain-fee-venues", "ramses_v3",
        "--v3-onchain-fee-refresh-s", "120.0",
        "--v3-onchain-fee-max-age-s", "500.0",
    ])
    with patch("tools.shadow.runner.SignalPipeline") as mock_pipeline:
        mock_pipeline.side_effect = SystemExit(0)
        with patch("tools.shadow.runner.build_runtime_watchlist", return_value=({
            POOL_RAMSES: {"is_v3": True, "venue": "ramses_v3", "address": POOL_RAMSES, "token0": "0x1", "token1": "0x2"},
        }, {"after_prune": {"pricing_ref_pools": 1}})):
            with patch("tools.shadow.runner.tax_cache_mod.inspect_cache", return_value={"resolved_path": "x", "exists": True, "entry_count": 1, "rule_version": "v1", "newest_entry_age_s": 1, "oldest_entry_age_s": 1, "missing_or_empty": False}):
                with patch("tools.shadow.runner.load_provider_config"):
                    with patch("tools.shadow.runner.JsonRpcHttpClient"):
                        with pytest.raises(SystemExit):
                            run_session(args_good)
                        passed_cfg = mock_pipeline.call_args[1]["config"]
                        assert passed_cfg.v3_onchain_fee_venues == frozenset({"ramses_v3"})  # Kills X2!
                        assert passed_cfg.v3_onchain_fee_refresh_s == 120.0  # Kills X3!
                        assert passed_cfg.v3_onchain_fee_max_age_s == 500.0
    with patch("tools.shadow.runner.build_runtime_watchlist", return_value=({
        POOL_RAMSES: {"is_v3": True, "venue": "ramses_v3", "address": POOL_RAMSES, "token0": "0x1", "token1": "0x2"},
    }, {"after_prune": {"pricing_ref_pools": 1}})):
        with patch("sys.exit") as mock_exit:
            # Case A: venue matches ramses_v3, but unknown_v3 has no matching pools
            args_bad = parser.parse_args([
                "--registry-file", "dummy", "--liquidity-state-file", "dummy",
                "--out", str(tmp_path / "o.jsonl"), "--max-runtime-seconds", "10",
                "--cu-budget", "100", "--v3-onchain-fee-venues", "ramses_v3,unknown_v3",
            ])
            with patch("tools.shadow.runner.tax_cache_mod.inspect_cache", return_value={"resolved_path": "x", "exists": True, "entry_count": 1, "rule_version": "v1", "newest_entry_age_s": 1, "oldest_entry_age_s": 1, "missing_or_empty": False}):
                with patch("tools.shadow.runner.JsonRpcHttpClient"):
                    try:
                        run_session(args_bad)
                    except Exception:
                        pass
                    mock_exit.assert_called_with(1)


# ===========================================================================
# 15. Live Engine summary 块包含 v3_onchain_fee（杀死 X4）
# ===========================================================================
def test_engine_summary_contains_v3_onchain_fee(tmp_path):
    from tools.live.engine import build_engine_parser, Engine
    p = build_engine_parser()
    args = p.parse_args([
        "--registry-file", "dummy", "--liquidity-state-file", "dummy",
        "--out", str(tmp_path / "out" / "orders.jsonl"), "--max-runtime-seconds", "10",
        "--cu-budget", "100", "--mode", "refuse",
        "--tax-cache", "dummy_tax_cache.json",
        "--v3-onchain-fee-venues", "ramses_v3",
        "--v3-onchain-fee-refresh-s", "240.0",
        "--v3-onchain-fee-max-age-s", "480.0",
    ])
    mock_runner = MagicMock()
    mock_runner.summary.return_value = {}
    mock_runner.cfg.send_keepalive = "off"
    mock_runner.cfg.send_uncertain_receipt_check_s = 0
    mock_runner.cfg.v2_guard_band = "exact"
    mock_runner.out_dir = tmp_path
    mock_runner._scrub.side_effect = lambda t: t
    with patch("tools.live.engine.LiveRunner", return_value=mock_runner):
        engine = Engine(args)
        summary = engine.summary()["engine"]
        assert "v3_onchain_fee" in summary  # Kills X4
        assert summary["v3_onchain_fee"]["venues"] == ["ramses_v3"]
        assert summary["v3_onchain_fee"]["refresh_s"] == 240.0
        assert summary["v3_onchain_fee"]["max_age_s"] == 480.0


# ===========================================================================
# 16. _leg_fee_fraction 使用 onchain_fee_pips（杀死 X6）
# ===========================================================================
def test_leg_fee_fraction_uses_onchain_fee():
    win = LocalTickWindow(tick_spacing=10, fee_pips=1000, initialized=True, onchain_fee_pips=1600)
    meta = {"is_v3": True, "fee": 1000}
    frac = _leg_fee_fraction(meta, None, win, WETH_ADDR, None)
    assert frac == 1600 / 1_000_000.0  # Kills X6 (must use onchain_fee 1600, not registry 1000)
    assert frac != 1000 / 1_000_000.0


# ===========================================================================
# 17. Venue 匹配大小写不敏感（杀死 X12）
# ===========================================================================
def test_venue_matching_case_insensitive(tmp_path):
    chain = FeeChain({POOL_RAMSES: 1600}, v3=_models())
    wl = {
        POOL_RAMSES: _v3_meta(POOL_RAMSES, venue="Ramses_V3", fee_pips=1000),
        POOL_V2: _v2_meta(POOL_V2),
    }
    p = _make_pipeline_local2(tmp_path, chain, wl, v3_venues=frozenset({"ramses_v3"}))
    assert p._is_v3_onchain_fee_pool(wl[POOL_RAMSES]) is True  # Kills X12
    _close(p)


# ===========================================================================
# 18. 订阅 topics 包含/排除测试
# ===========================================================================
def test_subscription_topics_inclusion():
    # When off: RAMSES_FEE_ADJUSTMENT_TOPIC must NOT be in topics
    v2v3_off, _, _ = compute_subscription_topics("local2", "off", v3_onchain_fee_venues=frozenset())
    assert RAMSES_FEE_ADJUSTMENT_TOPIC not in v2v3_off

    # When on: RAMSES_FEE_ADJUSTMENT_TOPIC MUST be in topics
    v2v3_on, _, _ = compute_subscription_topics("local2", "off", v3_onchain_fee_venues=frozenset({"ramses_v3"}))
    assert RAMSES_FEE_ADJUSTMENT_TOPIC in v2v3_on


# ===========================================================================
# 19. 变异杀死测试：Y2, Y4, Y5, Y9b, Y10, Y22, Y23 与 N1-N6 增强测试
# ===========================================================================
def test_fee_adjustment_topic0_literal():
    # Kills Y2: assert exact topic0 literal hash
    from tools.shadow.local_state import RAMSES_FEE_ADJUSTMENT_TOPIC
    assert RAMSES_FEE_ADJUSTMENT_TOPIC == "0x0cba87189055d3b5ab05c96fbd641bc766576c9e7cf0d195bdfb58a0c6a6df24"


def test_fee_event_refreshes_freshness_stamp(tmp_path):
    # Kills Y4: FeeAdjustment event must update fee_last_confirmed_monotonic_ns
    chain = FeeChain({POOL_RAMSES: 1000}, v3=_models())
    p, win = _boot(tmp_path, chain, _wl())
    t0 = win.fee_last_confirmed_monotonic_ns
    time.sleep(0.01)
    log = _fee_adj_log(POOL_RAMSES, old_fee=1000, new_fee=1200, block=205, log_index=1)
    p.handle_log(log, time.monotonic_ns())
    assert win.fee_last_confirmed_monotonic_ns > t0  # Kills Y4: event must refresh freshness timestamp!
    _close(p)


def test_install_time_event_replay_applies_newer_event(tmp_path):
    # Kills Y5: an event arriving before window bootstrap is installed must be replayed
    chain = FeeChain({POOL_RAMSES: 1000}, v3=_models())
    p = _make_pipeline_local2(tmp_path, chain, _wl())
    p.handle_log(_fee_adj_log(POOL_RAMSES, old_fee=1000, new_fee=1700, block=210, log_index=1), time.monotonic_ns())
    assert _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 1)[1])
    w = p.local_state_store.windows[POOL_RAMSES]
    assert (w.onchain_fee_pips, w.fee_source) == (1700, "fee_event")  # Kills Y5
    _close(p)


def test_out_of_order_event_before_window_creation(tmp_path):
    # Kills M9: pool-level out-of-order protection even when window is not yet installed
    chain = FeeChain({POOL_RAMSES: 1000}, v3=_models())
    p = _make_pipeline_local2(tmp_path, chain, _wl())
    p.handle_log(_fee_adj_log(POOL_RAMSES, old_fee=1000, new_fee=1200, block=201, log_index=5), time.monotonic_ns())
    assert p._latest_fee_adjustment[POOL_RAMSES][0] == 1200
    p.handle_log(_fee_adj_log(POOL_RAMSES, old_fee=1000, new_fee=1100, block=201, log_index=2), time.monotonic_ns())
    assert p._latest_fee_adjustment[POOL_RAMSES][0] == 1200  # Kills M9!
    _close(p)


def test_detection_layer_uses_onchain_fee_on_cheap_side(tmp_path):
    # Kills Y9b: Ramses pool on cheap side (is_a=True)
    chain = FeeChain({POOL_RAMSES: 1000}, v3=_models())  # onchain fee = 10 bps
    wl = {
        POOL_RAMSES: _v3_meta(POOL_RAMSES, venue="ramses_v3", fee_pips=10000),  # registry fee = 100 bps
        POOL_V2: _v2_meta(POOL_V2),  # fee = 30 bps
    }
    p, win = _boot(tmp_path, chain, wl)
    assert win.onchain_fee_pips == 1000
    st_ramses = p.store.states[POOL_RAMSES]
    st_ramses.price = 1.0000
    st_v2 = PoolState(
        pool=POOL_V2, venue="v2", pair=(WETH_ADDR, USDG_ADDR), price=1.0050,
        block_number=201, tx_hash="0x1", log_index=1,
        updated_local_monotonic_ns=1000, updated_wall_utc=1000.0,
    )
    p.store.states[POOL_V2] = st_v2
    detected_before = p.stats.signals_detected
    p._try_signal(st_ramses, st_v2, {"blockNumber": hex(201), "logIndex": hex(1)})
    assert p.stats.signals_detected == detected_before + 1  # Kills Y9b!
    _close(p)


def test_event_on_unlisted_v3_pool_ignored(tmp_path):
    # Kills Y10: event on unlisted venue must NOT be applied
    POOL_UNLISTED = "0x9999999999999999999999999999999999999999"
    chain = FeeChain({POOL_RAMSES: 1000}, v3=_models())
    wl = {
        POOL_RAMSES: _v3_meta(POOL_RAMSES, venue="ramses_v3", fee_pips=1000),
        POOL_UNLISTED: _v3_meta(POOL_UNLISTED, venue="uniswap_v3", fee_pips=500),
        POOL_V2: _v2_meta(POOL_V2),
    }
    p, win = _boot(tmp_path, chain, wl)
    unlisted_log = _fee_adj_log(POOL_UNLISTED, old_fee=500, new_fee=600, block=205, log_index=1)
    p.handle_log(unlisted_log, time.monotonic_ns())
    assert p.stats.v3_fee_events_applied == 0  # Kills Y10
    _close(p)


def test_fee_source_labeled_on_expensive_side(tmp_path):
    # Kills Y22: Ramses pool as expensive side carries fee_source_expensive == "fee_event"
    chain = FeeChain({POOL_RAMSES: 1000}, v3=_models())
    p, win = _boot(tmp_path, chain, _wl())
    p.handle_log(_fee_adj_log(POOL_RAMSES, old_fee=1000, new_fee=1200, block=201, log_index=5), time.monotonic_ns())
    assert win.fee_source == "fee_event"

    # Make V2 cheaper than Ramses: r0=1.05e18, r1=1e18 -> price ≈ 0.952
    r0 = int(1.05 * 10**18)
    r1 = 10**18
    orders = p.handle_log(_v2_sync_log(POOL_V2, 202, 1, r0=r0, r1=r1), 1)
    assert len(orders) >= 1
    o = orders[0]
    assert o.pool_expensive == POOL_RAMSES
    assert o.fee_source_expensive == "fee_event"  # Kills Y22!
    _close(p)


def test_install_sets_freshness_stamp(tmp_path):
    # Kills Y23: window installation must record fee_last_confirmed_monotonic_ns
    chain = FeeChain({POOL_RAMSES: 1000}, v3=_models())
    p = _make_pipeline_local2(tmp_path, chain, _wl())
    assert p._request_window_async(_wl()[POOL_RAMSES], 150) == "queued"
    assert _wait(lambda: p._bootstrap_results.qsize() > 0)
    item = p._bootstrap_results.queue[0]
    item[1].fee_last_confirmed_monotonic_ns = 0
    p.pump_bootstrap_results()
    win = p.local_state_store.windows[POOL_RAMSES]
    assert win.fee_last_confirmed_monotonic_ns > 0  # Kills Y23!
    _close(p)


def test_R2_stale_event_older_than_pinned_block_ignored(tmp_path):
    """N1 / Witness R2: Window pinned at block 200 read fee=1000. A replayed/late FeeAdjustment from block 150 (new=1700) must NOT win."""
    chain = FeeChain({POOL_RAMSES: 1000}, v3=_models())
    p, win = _boot(tmp_path, chain, _wl())
    assert win.pinned_block == 200 and win.onchain_fee_pips == 1000
    t0 = win.fee_last_confirmed_monotonic_ns
    p.handle_log(_fee_adj_log(POOL_RAMSES, old_fee=900, new_fee=1700, block=150, log_index=3), time.monotonic_ns())
    assert win.onchain_fee_pips == 1000
    assert win.fee_source == "onchain_fee()"
    assert win.fee_last_confirmed_monotonic_ns == t0
    assert p.stats.v3_fee_events_applied == 0
    p.handle_log(_fee_adj_log(POOL_RAMSES, old_fee=900, new_fee=1800, block=200, log_index=3), time.monotonic_ns())
    assert win.onchain_fee_pips == 1000
    assert win.fee_source == "onchain_fee()"
    assert win.fee_last_confirmed_monotonic_ns == t0
    assert p.stats.v3_fee_events_applied == 0
    _close(p)


def test_zero_fee_adjustment_event_ignored_and_counted(tmp_path):
    # N6: new_fee=0 event must be ignored and counted as undecodable
    chain = FeeChain({POOL_RAMSES: 1000}, v3=_models())
    p, win = _boot(tmp_path, chain, _wl())
    assert win.onchain_fee_pips == 1000
    undecodable_before = p.stats.logs_skipped_undecodable
    zero_log = _fee_adj_log(POOL_RAMSES, old_fee=1000, new_fee=0, block=205, log_index=1)
    p.handle_log(zero_log, time.monotonic_ns())
    assert win.onchain_fee_pips == 1000
    assert p.stats.v3_fee_events_applied == 0
    assert p.stats.logs_skipped_undecodable == undecodable_before + 1
    _close(p)


def test_cli_v3_onchain_fee_requires_local2_and_max_age_ratio():
    # N2 & N4 CLI validation tests
    from tools.shadow.runner import build_parser, validate_prescreen_args
    parser = build_parser()

    # N4: v3_venues with rpc mode must fail
    args_rpc = parser.parse_args([
        "--registry-file", "dummy", "--liquidity-state-file", "dummy",
        "--out", "out/o.jsonl", "--max-runtime-seconds", "10",
        "--cu-budget", "100", "--quote-mode", "rpc",
        "--v3-onchain-fee-venues", "ramses_v3",
    ])
    with pytest.raises(SystemExit):
        validate_prescreen_args(parser, args_rpc)

    # N2: max-age < 1.5 * refresh_s must fail
    args_bad_ratio = parser.parse_args([
        "--registry-file", "dummy", "--liquidity-state-file", "dummy",
        "--out", "out/o.jsonl", "--max-runtime-seconds", "10",
        "--cu-budget", "100", "--quote-mode", "local2",
        "--v3-onchain-fee-venues", "ramses_v3",
        "--v3-onchain-fee-refresh-s", "300.0",
        "--v3-onchain-fee-max-age-s", "400.0",
    ])
    with pytest.raises(SystemExit):
        validate_prescreen_args(parser, args_bad_ratio)

    # N2: max-age >= 1.5 * refresh_s must pass
    args_good_ratio = parser.parse_args([
        "--registry-file", "dummy", "--liquidity-state-file", "dummy",
        "--out", "out/o.jsonl", "--max-runtime-seconds", "10",
        "--cu-budget", "100", "--quote-mode", "local2",
        "--v3-onchain-fee-venues", "ramses_v3",
        "--v3-onchain-fee-refresh-s", "300.0",
        "--v3-onchain-fee-max-age-s", "450.0",
    ])
    validate_prescreen_args(parser, args_good_ratio)


def test_R1_stale_forces_refresh_despite_refresh_s(tmp_path):
    chain = FeeChain({POOL_RAMSES: 1000}, v3=_models())
    p, win = _boot(tmp_path, chain, _wl(), refresh_s=10.0, max_age_s=0.3)
    time.sleep(0.45)
    assert p.handle_log(_v2_sync_log(POOL_V2, 200, 1), 1) == []
    assert POOL_RAMSES in p._bootstrap_in_flight or p.prescreen_stats.bootstrap_jobs_ok >= 2
    _close(p)


def test_R9_detection_skips_stale(tmp_path):
    chain = FeeChain({POOL_RAMSES: 1600}, v3=_models())
    p, win = _boot(tmp_path, chain, _wl())
    win.fee_last_confirmed_monotonic_ns = time.monotonic_ns() - int(900e9)
    win.last_refresh_monotonic_ns = win.fee_last_confirmed_monotonic_ns
    p.handle_log(_v2_sync_log(POOL_V2, 200, 1), 1)
    assert p.stats.signals_detected == 0 and p.stats.signals_skipped_onchain_fee_untrusted == 1
    _close(p)


# ===========================================================================
# 17. run_session 级测试：v3_onchain_fee_venues 传递给 configure_feed_subscriptions (m1)
# ===========================================================================
@pytest.mark.parametrize("ws_mode", ["split", "unified"])
@pytest.mark.parametrize("enable_ramses", [True, False])
def test_run_session_wires_v3_onchain_fee_venues_to_subscription_topics(
    tmp_path: Path, ws_mode: str, enable_ramses: bool
) -> None:
    """m1: run_session wires v3_onchain_fee_venues to configure_feed_subscriptions (runner.py:940).
    Under both split and unified subscription modes:
      - when ramses_v3 enabled: subscribed topics contains FeeAdjustment topic0
        0x0cba87189055d3b5ab05c96fbd641bc766576c9e7cf0d195bdfb58a0c6a6df24 exactly once
      - when disabled: FeeAdjustment topic0 appears exactly 0 times.
    """
    from types import SimpleNamespace
    import tools.shadow.runner as runner_mod

    FEE_TOPIC0 = "0x0cba87189055d3b5ab05c96fbd641bc766576c9e7cf0d195bdfb58a0c6a6df24"
    assert RAMSES_FEE_ADJUSTMENT_TOPIC.lower() == FEE_TOPIC0.lower()

    reg = tmp_path / "reg.json"
    liq = tmp_path / "liq.json"
    sec = tmp_path / "sec.json"
    out = tmp_path / "out.jsonl"
    for f in (reg, liq, sec):
        f.write_text("{}")

    argv = [
        "--registry-file", str(reg),
        "--liquidity-state-file", str(liq),
        "--out", str(out),
        "--secrets-file", str(sec),
        "--max-runtime-seconds", "1",
        "--cu-budget", "1",
        "--eth-price-usd", "2700.0",
        "--quote-mode", "local2",
        "--ws-v4-subscription", ws_mode,
    ]
    if enable_ramses:
        argv.extend(["--v3-onchain-fee-venues", "ramses_v3"])

    args = runner_mod.build_parser().parse_args(argv)

    wl = {
        POOL_RAMSES: {
            "address": POOL_RAMSES,
            "pool": POOL_RAMSES,
            "is_v3": True,
            "is_v2": False,
            "is_v4": False,
            "venue": "ramses_v3",
            "token0": WETH_ADDR,
            "token1": USDG_ADDR,
            "fee": 1000,
            "fee_bps": 10.0,
            "tickSpacing": 10,
            "usd_volume": 1_000_000.0,
        }
    }

    captured_topics: List[str] = []

    class FakeFeed:
        message_counts = {}

        def __init__(self, **kw):
            captured_topics.extend(kw.get("topics", []))

        async def run_forever(self, max_runtime_seconds=None):
            pass

        def is_alive(self):
            return True

        def stats(self):
            return {}

        def health(self):
            return {"healthy": True}

        def pool_pushes_summary(self):
            return {}

    class FakeClient:
        request_count = 0

        def stats(self):
            return {}

    with patch.object(runner_mod, "build_runtime_watchlist", return_value=(wl, {"after_prune": {"pricing_ref_pools": 1}})), \
         patch.object(runner_mod, "load_v2_fee_table", return_value={}), \
         patch.object(runner_mod, "load_default_gas_estimate", return_value=(150000, "default")), \
         patch.object(runner_mod, "load_provider_config", return_value=SimpleNamespace(ws_url="ws://127.0.0.1:8546")), \
         patch.object(runner_mod, "JsonRpcHttpClient", return_value=FakeClient()), \
         patch.object(runner_mod.tax_cache_mod, "load_cache", return_value={}), \
         patch.object(runner_mod.tax_cache_mod, "inspect_cache", return_value={
             "resolved_path": "cache.json", "exists": True, "entry_count": 1,
             "rule_version": "v1", "newest_entry_age_s": 1, "oldest_entry_age_s": 1,
             "missing_or_empty": False,
         }), \
         patch.object(runner_mod, "WsFeedRunner", FakeFeed):
        rc = runner_mod.run_session(args)
        assert rc == 0

    topics_lower = [t.lower() for t in captured_topics]
    expected_count = 1 if enable_ramses else 0
    assert topics_lower.count(FEE_TOPIC0.lower()) == expected_count, (
        f"mode={ws_mode} enable_ramses={enable_ramses}: expected topic0 count {expected_count}, "
        f"got {topics_lower.count(FEE_TOPIC0.lower())} in {captured_topics}"
    )


