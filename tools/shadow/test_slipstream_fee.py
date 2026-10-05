#!/usr/bin/env python3
"""
tools/shadow/test_slipstream_fee.py -- Tests for Aerodrome Slipstream dynamic fee modeling.

Covers:
  1. Offline formula fixtures from MODELING_FEASIBILITY_CN.md §1 & validate_slip_fee.json
  2. TickTimeline TWAP integral & step function event reconstruction
  3. Insufficient observation fail-closed (window not full < 600s, gap, config missing)
  4. Fallback getFee on signal (--slipstream-dynfee-fallback-getfee on|off)
  5. Default-off byte-level equivalence & unlisted factories unaffected
  6. Detection hurdle and local2 quote layer dynamic fee parity & fee_source labeling
  7. Registry fee mismatch counting
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

from tools.shadow.amm_state import PoolState
from tools.shadow.pipeline import (
    AtomicRotatingJsonlWriter,
    BlockLocalTimeTable,
    PipelineConfig,
    SignalPipeline,
)
from tools.shadow.runner import compute_subscription_topics
from tools.shadow.slipstream_fee import (
    DEFAULT_FACTORY_PARAMS,
    DEFAULT_MODULE_FOR_FACTORY,
    FACTORY_5481,
    FACTORY_AA58,
    MODULE_5481,
    MODULE_AA58,
    SEL_DYNAMIC_FEE_CONFIG,
    SEL_DEFAULT_FEE_CAP,
    SEL_DEFAULT_SCALING_FACTOR,
    SEL_SECONDS_AGO,
    SEL_GET_FEE,
    SEL_SWAP_FEE_MODULE,
    SEL_TICK_SPACING_TO_FEE,
    SlipstreamPoolTracker,
    SlipstreamTimeline,
    compute_slipstream_fee,
    trunc_div,
)
from tools.test_local_prescreen_audit import _close, _wait
from tools.test_shadow_lq2 import FeeChain, _fee_models
from tools.shadow.local_state import LocalStateStore


# ---------------------------------------------------------------------------
# Offline Fixture Data (from real on-chain probe validate_slip_fee.json)
# ---------------------------------------------------------------------------

OFFLINE_FIXTURES = [
    # 5481: base=2000, default_cap=10000, default_scale=10_000_000 (10 pips/tick)
    {
        "pool": "0x1937215e6fa2f9f1cdd5192b623634be38af77cc",
        "fac": "5481",
        "cfg": (2000, 0, 0),
        "tick": -285264,
        "twap": -285334,
        "delta": 70,
        "expected_fee": 2700,
    },
    {
        "pool": "0x153cd4cdaaa208c30cffa65a8ca168c72ea3f4df",
        "fac": "5481",
        "cfg": (2000, 0, 0),
        "tick": -296932,
        "twap": -296957,
        "delta": 25,
        "expected_fee": 2250,
    },
    {
        "pool": "0x2201331156e62457bae56ed6664aaae51276088b",
        "fac": "5481",
        "cfg": (2000, 0, 0),
        "tick": 298165,
        "twap": 298396,
        "delta": 231,
        "expected_fee": 4310,
    },
    # 5481: custom scale=5_000_000 (5 pips/tick), delta=0
    {
        "pool": "0x0759985d218520b758d257d17c8b1e8050adf42c",
        "fac": "5481",
        "cfg": (100, 3000, 5000000),
        "tick": -197337,
        "twap": -197337,
        "delta": 0,
        "expected_fee": 100,
    },
    # 5481: custom cap=5000, scale=10_000_000, delta=65 -> 1900 + 650 = 2550
    {
        "pool": "0x01eee4a5bf66cad762393a493fcf46ea9f5b0b92",
        "fac": "5481",
        "cfg": (1900, 5000, 10000000),
        "tick": 12683,
        "twap": 12618,
        "delta": 65,
        "expected_fee": 2550,
    },
    # aa58: default_cap=50000, default_scale=0 -> scale=0 -> fee=base
    {
        "pool": "0xf08a6daf67ba8c8c6c28f56df2d4a5bafddf9ed3",
        "fac": "aa58",
        "cfg": (0, 0, 0),
        "tsfee": 3000,
        "tick": 85288,
        "twap": 85288,
        "delta": 0,
        "expected_fee": 3000,
    },
    {
        "pool": "0xf40a2abe896c819fbfa72d9520e845dea65115f5",
        "fac": "aa58",
        "cfg": (0, 0, 0),
        "tsfee": 10000,
        "tick": 156970,
        "twap": 156970,
        "delta": 0,
        "expected_fee": 10000,
    },
]


def test_offline_formula_matches_onchain_getfee():
    """Validates formula on all offline real fixtures from MODELING_FEASIBILITY_CN.md."""
    for fix in OFFLINE_FIXTURES:
        fac = fix["fac"]
        def_params = DEFAULT_FACTORY_PARAMS[FACTORY_5481 if fac == "5481" else FACTORY_AA58]
        tsfee = fix.get("tsfee", 0)
        fee = compute_slipstream_fee(
            cfg=fix["cfg"],
            default_cap=def_params["cap"],
            default_scale=def_params["scale"],
            tick=fix["tick"],
            twap_tick=fix["twap"],
            tick_spacing_fee=tsfee,
        )
        assert fee == fix["expected_fee"], (
            f"Fixture for {fix['pool']} failed: got {fee}, expected {fix['expected_fee']}"
        )


def test_fee_formula_cap_enforcement():
    """Verifies that cap is strictly enforced when base + delta * scale exceeds cap."""
    cfg = (2000, 3000, 10_000_000)  # cap is 3000
    fee = compute_slipstream_fee(
        cfg=cfg,
        default_cap=10000,
        default_scale=10_000_000,
        tick=500,
        twap_tick=0,  # delta=500 -> delta*scale/1e6 = 5000 -> 2000 + 5000 = 7000 > cap 3000
    )
    assert fee == 3000


def test_fee_formula_scale_precision_and_abs():
    """Verifies absolute value and scale precision // 1_000_000."""
    cfg = (1000, 10000, 10_000_000)
    # Negative delta: tick < twap_tick
    fee_neg = compute_slipstream_fee(
        cfg=cfg,
        default_cap=10000,
        default_scale=10_000_000,
        tick=-100,
        twap_tick=50,  # delta = |-150| = 150 -> 150 * 10 = 1500 -> 2500
    )
    assert fee_neg == 2500

    fee_pos = compute_slipstream_fee(
        cfg=cfg,
        default_cap=10000,
        default_scale=10_000_000,
        tick=200,
        twap_tick=50,  # delta = 150 -> 2500
    )
    assert fee_pos == 2500


def test_trunc_div():
    """Verifies Solidity integer division truncation toward zero."""
    assert trunc_div(10, 3) == 3
    assert trunc_div(-10, 3) == -3
    assert trunc_div(10, -3) == -3
    assert trunc_div(-10, -3) == 3
    assert trunc_div(0, 5) == 0


def test_slipstream_timeline_twap_reconstruction():
    """
    Reconstructs twapTick step function over integer seconds:
    feed(ts, tick_after) with same-second override and integral calculation.
    """
    tl = SlipstreamTimeline(t0=1000, tick0=100)
    # From 1000 to 1200, tick is 100
    # At 1200, swap changes tick to 200
    tl.feed(1200, 200)
    # At 1400, swap changes tick to 300
    tl.feed(1400, 300)
    # Same second (1400), later swap in same second changes tick to 350
    tl.feed(1400, 350)
    # At 1600, query TWAP over window [1000, 1600] (600s)
    # Segments:
    # [1000, 1200]: 200s * 100 = 20,000
    # [1200, 1400]: 200s * 200 = 40,000
    # [1400, 1600]: 200s * 350 = 70,000
    twap = tl.twap_tick(now=1600)
    assert twap == 216


def test_slipstream_timeline_window_not_full_fail_closed():
    """If timeline does not cover the full 600s window, twap_tick returns None."""
    # Anchor at 1100, but now is 1600 -> window start is 1000. 1100 > 1000 -> window not full!
    tl = SlipstreamTimeline(t0=1100, tick0=100)
    tl.feed(1300, 200)
    twap = tl.twap_tick(now=1600, window_seconds=600)
    assert twap is None


def test_slipstream_timeline_gap_detected():
    """If timestamp sequence goes backward or gap is flagged, twap_tick returns None."""
    tl = SlipstreamTimeline(t0=1000, tick0=100)
    tl.feed(1200, 200)
    # Timestamp goes backward (out of order log arrival)
    tl.feed(1150, 150)
    assert tl.gap_detected is True
    assert tl.twap_tick(now=1600, window_seconds=600) is None


# ---------------------------------------------------------------------------
# Pipeline Integration & Equivalence Tests
# ---------------------------------------------------------------------------

POOL_SLIPSTREAM = "0x5481000000000000000000000000000000000001"
POOL_V2 = "0x2222222222222222222222222222222222222222"
WETH_ADDR = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
USDG_ADDR = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
V2_SYNC_TOPIC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"
V3_SWAP_TOPIC = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
FEE_TABLE = {"0xf1": {"fee_numerator": 30, "fee_denominator": 10_000, "source": "test", "verified": True}}


def make_watchlist(factory: str = FACTORY_5481, static_fee: int = 3000) -> Dict[str, Any]:
    return {
        POOL_SLIPSTREAM: {
            "pool": POOL_SLIPSTREAM,
            "address": POOL_SLIPSTREAM,
            "token0": WETH_ADDR,
            "token1": USDG_ADDR,
            "factory": factory,
            "fee": static_fee,
            "fee_bps": static_fee / 100.0,
            "tickSpacing": 10,
            "tick_spacing": 10,
            "is_v2": False,
            "is_v3": True,
            "is_v4": False,
            "venue": "slipstream_v3",
            "usd_volume": 1_000_000.0,
        },
        POOL_V2: {
            "pool": POOL_V2,
            "address": POOL_V2,
            "token0": WETH_ADDR,
            "token1": USDG_ADDR,
            "factory": "0xf1",
            "fee_bps": 30,
            "is_v2": True,
            "is_v3": False,
            "is_v4": False,
            "venue": "v2",
            "usd_volume": 1_000_000.0,
        },
    }


class SlipChain(FeeChain):
    """FeeChain + the DynamicSwapFeeModule parameter getters (defaultFeeCap / defaultScalingFactor /
    secondsAgo) that the fix2 (M2) fail-closed verification needs. `module_params` maps module address ->
    (cap, scale, secondsAgo); `fail_params` makes every one of those reads fail (multicall sub-call AND
    plain eth_call). `dyn_cfg` is what module.dynamicFeeConfig(pool) answers (base, cap, scale)."""

    def __init__(self, *a: Any, module_params: Optional[Dict[str, Any]] = None, fail_params: bool = False, factory_modules: Optional[Dict[str, str]] = None, **kw: Any):
        super().__init__(*a, **kw)
        self.module_params = {
            MODULE_5481.lower(): (10000, 10_000_000, 600),
            MODULE_AA58.lower(): (50000, 0, 600),
        }
        for k, v in (module_params or {}).items():
            self.module_params[k.lower()] = v
        self.factory_modules = {k.lower(): v.lower() for k, v in DEFAULT_MODULE_FOR_FACTORY.items()}
        for k, v in (factory_modules or {}).items():
            self.factory_modules[k.lower()] = v.lower()
        self.fail_params = fail_params
        self.param_reads = 0
        self.dyn_cfg = (2000, 0, 0)

    def _v3_field(self, to: str, cd: bytes):
        if "0x" + cd[:4].hex() == SEL_SWAP_FEE_MODULE:
            mod = self.factory_modules.get(to.lower())
            if mod:
                return True, bytes.fromhex(mod[2:].rjust(64, "0"))
            return False, b""
        if "0x" + cd[:4].hex() == SEL_DYNAMIC_FEE_CONFIG and to.lower() in self.module_params:
            return True, b"".join(bytes.fromhex(_w_hex(x)) for x in self.dyn_cfg)
        idx = {SEL_DEFAULT_FEE_CAP: 0, SEL_DEFAULT_SCALING_FACTOR: 1, SEL_SECONDS_AGO: 2}.get("0x" + cd[:4].hex())
        if idx is not None and to.lower() in self.module_params:
            self.param_reads += 1
            if self.fail_params:
                return False, b""
            return True, bytes.fromhex(_w_hex(self.module_params[to.lower()][idx]))
        return super()._v3_field(to, cd)


def make_pipeline(
    tmp_path: Path,
    factories: str = "",
    fallback_getfee: str = "off",
    custom_client: Optional[Any] = None,
    cfg_extra: Optional[Dict[str, Any]] = None,
) -> SignalPipeline:
    wl = make_watchlist()
    slip_factories = frozenset(f.strip().lower() for f in factories.split(",") if f.strip())
    cfg = PipelineConfig(
        eth_price_usd=2500.0,
        base_fee_wei=1_000_000_000,
        run_mode="live",
        run_id="slip-test",
        quote_mode="local2",
        local2_microbatch=False,
        local2_verify_sample_pct=0.0,
        v2_fee_table=FEE_TABLE,
        min_net_profit_usd=-1e18,
        async_quoting=False,
        local_bootstrap_mode="batch",
        local_bootstrap_workers=1,
        slipstream_dynfee_factories=slip_factories,
        slipstream_dynfee_fallback_getfee=(fallback_getfee == "on"),
        **(cfg_extra or {}),
    )
    v3_models = {POOL_SLIPSTREAM: _fee_models()[list(_fee_models().keys())[0]]}
    client = custom_client or SlipChain({POOL_SLIPSTREAM: 3000}, v3=v3_models)
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    p = SignalPipeline(watchlist=wl, client=client, writer=writer, config=cfg)
    p.feed_head = 200
    return p


def test_default_off_equivalence(tmp_path: Path):
    """When --slipstream-dynfee-factories is empty, no Slipstream keys or extra topics exist."""
    p = make_pipeline(tmp_path, factories="")
    summary = p.stats_summary()
    assert "slipstream_pools_tracked" not in summary
    assert "fee_untrusted_reasons" not in summary
    assert "fee_computed_vs_registry_mismatch" not in summary
    _close(p)


def test_window_not_full_fails_closed(tmp_path: Path):
    """When enabled but window < 600s, signal is skipped and reasons are counted."""
    p = make_pipeline(tmp_path, factories=FACTORY_5481, fallback_getfee="off")

    # Bootstrap pool
    req_status = p._request_window_async(p.watchlist[POOL_SLIPSTREAM], 200)
    assert req_status == "queued"
    _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 1)[1])

    tracker = p._slipstream_trackers.get(POOL_SLIPSTREAM)
    assert tracker is not None
    tracker.cfg = (2000, 10000, 10_000_000)

    # Initial state
    win = p.local_state_store.windows[POOL_SLIPSTREAM]
    p.store.states[POOL_SLIPSTREAM] = PoolState(
        pool=POOL_SLIPSTREAM,
        venue="v3",
        pair=(WETH_ADDR, USDG_ADDR),
        price=1.0,
        block_number=200,
        tx_hash="0x0",
        log_index=0,
        updated_local_monotonic_ns=1000,
        updated_wall_utc=1000.0,
        sqrt_price_x96=win.sqrt_price_x96,
        liquidity=win.liquidity,
        tick=win.tick or 0,
    )

    # Wire onchain block timestamp for block 200
    p.on_new_head(200, 1000, header_timestamp=1600)

    # Send a V2 Sync log to trigger signal, but timeline has NO observations yet (window not full)
    r0 = 10**18
    r1 = int(1.05 * 10**18)
    data = "0x" + r0.to_bytes(32, "big").hex() + r1.to_bytes(32, "big").hex()
    sync_log = {
        "address": POOL_V2,
        "topics": [V2_SYNC_TOPIC],
        "data": data,
        "blockNumber": hex(200),
        "transactionHash": "0x1",
        "logIndex": hex(1),
    }
    orders = p.handle_log(sync_log, 1000)
    assert len(orders) == 0  # Fail-closed: untrusted pool emits NO orders!
    assert p.stats.signals_skipped_onchain_fee_untrusted >= 1
    assert p._slipstream_untrusted_reasons.get("SLIPSTREAM_WINDOW_NOT_FULL", 0) >= 1
    _close(p)


def test_dynamic_fee_used_in_hurdle_and_quote(tmp_path: Path):
    """
    When timeline has full 600s coverage, dynamic fee formula computes effective fee,
    hurdle and quote both use it, and fee_source is labeled 'slipstream_dyn'.
    """
    p = make_pipeline(tmp_path, factories=FACTORY_5481, fallback_getfee="off")

    # Bootstrap pool
    req_status = p._request_window_async(p.watchlist[POOL_SLIPSTREAM], 200)
    assert req_status == "queued"
    _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 1)[1])

    tracker = p._slipstream_trackers.get(POOL_SLIPSTREAM)
    assert tracker is not None
    # cfg: base=2000, cap=10000, scale=10_000_000 (10 pips/tick)
    tracker.cfg = (2000, 10000, 10_000_000)

    win = p.local_state_store.windows[POOL_SLIPSTREAM]
    current_tick = win.tick or 0
    # Prime timeline: full 600s observation with delta = 70
    now_ts = 1600
    tracker.timeline.pts.clear()
    tracker.timeline.feed(now_ts - 600, current_tick - 70)

    p.store.states[POOL_SLIPSTREAM] = PoolState(
        pool=POOL_SLIPSTREAM,
        venue="v3",
        pair=(WETH_ADDR, USDG_ADDR),
        price=1.0,
        block_number=200,
        tx_hash="0x0",
        log_index=0,
        updated_local_monotonic_ns=1000,
        updated_wall_utc=float(now_ts),
        sqrt_price_x96=win.sqrt_price_x96,
        liquidity=win.liquidity,
        tick=current_tick,
    )

    # Wire onchain block timestamp for block 200 to now_ts
    p.on_new_head(200, 1000, header_timestamp=int(now_ts))

    r0 = 10**18
    r1 = int(1.05 * 10**18)
    data = "0x" + r0.to_bytes(32, "big").hex() + r1.to_bytes(32, "big").hex()
    sync_log = {
        "address": POOL_V2,
        "topics": [V2_SYNC_TOPIC],
        "data": data,
        "blockNumber": hex(200),
        "transactionHash": "0x1",
        "logIndex": hex(1),
    }
    orders = p.handle_log(sync_log, 1000)
    assert len(orders) == 1
    ord0 = orders[0]
    # Check that fee was computed as 2700 pips (27 bps)
    assert win.onchain_fee_pips == 2700
    assert ord0.fee_source_cheap == "slipstream_dyn"

    summary = p.stats_summary()
    assert summary["slipstream_pools_tracked"] == 1
    # Registry fee was 3000, dynamic fee is 2700 -> mismatch counted
    assert summary["fee_computed_vs_registry_mismatch"] >= 1
    _close(p)


def test_fallback_getfee_when_observations_insufficient(tmp_path: Path):
    """
    When --slipstream-dynfee-fallback-getfee is on, insufficient observations trigger
    a single getFee eth_call, allowing the signal to be quoted.
    """
    class MockClient(SlipChain):
        def __init__(self):
            v3_models = {POOL_SLIPSTREAM: _fee_models()[list(_fee_models().keys())[0]]}
            super().__init__({POOL_SLIPSTREAM: 3000}, v3=v3_models)
            self.getfee_called = 0

        def call_raw(self, method: str, params: Any) -> Dict[str, Any]:
            if method == "eth_call" and params and isinstance(params[0], dict):
                data = params[0].get("data", "")
                if data.startswith(SEL_GET_FEE):
                    self.getfee_called += 1
                    # Return 2500 pips (0x9c4)
                    return {"ok": True, "result": "0x" + hex(2500)[2:].rjust(64, "0")}
            return super().call_raw(method, params)

    mock_c = MockClient()
    p = make_pipeline(tmp_path, factories=FACTORY_5481, fallback_getfee="on", custom_client=mock_c)

    req_status = p._request_window_async(p.watchlist[POOL_SLIPSTREAM], 200)
    assert req_status == "queued"
    _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 1)[1])

    tracker = p._slipstream_trackers.get(POOL_SLIPSTREAM)
    assert tracker is not None
    tracker.cfg = (2000, 10000, 10_000_000)
    tracker.module = MODULE_5481

    win = p.local_state_store.windows[POOL_SLIPSTREAM]
    p.store.states[POOL_SLIPSTREAM] = PoolState(
        pool=POOL_SLIPSTREAM,
        venue="v3",
        pair=(WETH_ADDR, USDG_ADDR),
        price=1.0,
        block_number=200,
        tx_hash="0x0",
        log_index=0,
        updated_local_monotonic_ns=1000,
        updated_wall_utc=1000.0,
        sqrt_price_x96=win.sqrt_price_x96,
        liquidity=win.liquidity,
        tick=win.tick or 0,
    )

    r0 = 10**18
    r1 = int(1.05 * 10**18)
    data = "0x" + r0.to_bytes(32, "big").hex() + r1.to_bytes(32, "big").hex()
    sync_log = {
        "address": POOL_V2,
        "topics": [V2_SYNC_TOPIC],
        "data": data,
        "blockNumber": hex(200),
        "transactionHash": "0x1",
        "logIndex": hex(1),
    }

    orders = p.handle_log(sync_log, 1000)
    assert mock_c.getfee_called == 1
    assert len(orders) == 1
    assert win.onchain_fee_pips == 2500
    assert orders[0].fee_source_cheap == "slipstream_dyn"
    _close(p)


def test_unlisted_factory_unaffected(tmp_path: Path):
    """Pools from factories not in --slipstream-dynfee-factories are unaffected."""
    UNLISTED_FACTORY = "0x9999999999999999999999999999999999999999"
    wl = make_watchlist(factory=UNLISTED_FACTORY, static_fee=3000)
    p = make_pipeline(tmp_path, factories=FACTORY_5481)
    # The pool in watchlist has UNLISTED_FACTORY, not FACTORY_5481
    p.watchlist[POOL_SLIPSTREAM]["factory"] = UNLISTED_FACTORY

    assert p._is_slipstream_pool(p.watchlist[POOL_SLIPSTREAM]) is False
    _close(p)


def test_detection_hurdle_uses_dynamic_fee_to_pass_signal(tmp_path: Path):
    """
    If detection layer hurdle still used static fee (e.g. 500 bps), a signal with small excess (e.g. 60 bps)
    would fail to clear the hurdle (500 + 30 = 530 > 60).
    With dynamic fee (base 100 pips = 1 bps), the hurdle is cleared (1 + 30 = 31 < 60) and detected.
    """
    p = make_pipeline(tmp_path, factories=FACTORY_5481, fallback_getfee="off")
    # Set high static fee (500 bps = 5000 pips) in watchlist
    p.watchlist[POOL_SLIPSTREAM]["fee"] = 5000
    p.watchlist[POOL_SLIPSTREAM]["fee_bps"] = 50.0

    req_status = p._request_window_async(p.watchlist[POOL_SLIPSTREAM], 200)
    assert req_status == "queued"
    _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 1)[1])

    tracker = p._slipstream_trackers.get(POOL_SLIPSTREAM)
    assert tracker is not None
    # Dynamic config: base=100 (1 bps), cap=10000, scale=0 (so fee is strictly 100 pips = 1 bps)
    tracker.cfg = (100, 10000, 0)

    win = p.local_state_store.windows[POOL_SLIPSTREAM]
    now_ts = 1600
    tracker.timeline.pts.clear()
    current_tick = win.tick or 0
    tracker.timeline.feed(now_ts - 600, current_tick)

    p.store.states[POOL_SLIPSTREAM] = PoolState(
        pool=POOL_SLIPSTREAM,
        venue="v3",
        pair=(WETH_ADDR, USDG_ADDR),
        price=1.0,
        block_number=200,
        tx_hash="0x0",
        log_index=0,
        updated_local_monotonic_ns=1000,
        updated_wall_utc=float(now_ts),
        sqrt_price_x96=win.sqrt_price_x96,
        liquidity=win.liquidity,
        tick=current_tick,
    )
    # Wire onchain block timestamp for block 200 to now_ts
    p.on_new_head(200, 1000, header_timestamp=int(now_ts))

    # V2 reserve price ratio = 1.0040 (gap = 40 bps).
    # If static fee 50 bps was used: hurdle = 50 + 30 = 80 bps > 40 bps -> excess < 0 (no signal!)
    # But dynamic fee is 1 bps: hurdle = 1 + 30 = 31 bps < 40 bps -> excess = 9 bps > 0 (signal detected!)
    r0 = 10**18
    r1 = int(1.0040 * 10**18)
    data = "0x" + r0.to_bytes(32, "big").hex() + r1.to_bytes(32, "big").hex()
    sync_log = {
        "address": POOL_V2,
        "topics": [V2_SYNC_TOPIC],
        "data": data,
        "blockNumber": hex(200),
        "transactionHash": "0x1",
        "logIndex": hex(1),
    }
    p.handle_log(sync_log, 1000)
    assert p.stats.signals_detected == 1
    _close(p)


def test_local_quote_uses_dynamic_fee_not_registry_fee():
    """Verifies local_quote uses window.onchain_fee_pips when present instead of pool_meta['fee']."""
    from tools.shadow.local_quote import _quote_one_leg
    from tools.shadow.local_state import LocalTickWindow

    win_dyn = LocalTickWindow(
        ticks={-1000: 10**18, 0: 10**18, 1000: -10**18},
        min_observed_tick=-1000,
        max_observed_tick=1000,
        tick_spacing=10,
        fee_pips=3000,
        initialized=True,
        sqrt_price_x96=79228162514264337593543950336,
        liquidity=10**18,
        tick=0,
    )
    win_dyn.onchain_fee_pips = 100  # dynamic fee 100 (1 bps)

    win_static = LocalTickWindow(
        ticks={-1000: 10**18, 0: 10**18, 1000: -10**18},
        min_observed_tick=-1000,
        max_observed_tick=1000,
        tick_spacing=10,
        fee_pips=3000,
        initialized=True,
        sqrt_price_x96=79228162514264337593543950336,
        liquidity=10**18,
        tick=0,
    )
    win_static.onchain_fee_pips = None

    meta = {
        "pool": POOL_SLIPSTREAM,
        "token0": WETH_ADDR,
        "token1": USDG_ADDR,
        "fee": 3000,  # registry fee 3000 (30 bps)
        "tickSpacing": 10,
        "is_v3": True,
        "is_v4": False,
    }

    state = PoolState(
        pool=POOL_SLIPSTREAM,
        venue="v3",
        pair=(WETH_ADDR, USDG_ADDR),
        price=1.0,
        block_number=200,
        tx_hash="0x0",
        log_index=0,
        updated_local_monotonic_ns=1000,
        updated_wall_utc=1000.0,
        sqrt_price_x96=win_dyn.sqrt_price_x96,
        liquidity=win_dyn.liquidity,
        tick=0,
    )

    info_dyn: Dict[str, Any] = {}
    info_static: Dict[str, Any] = {}
    _quote_one_leg(meta, state, {POOL_SLIPSTREAM: win_dyn}, WETH_ADDR, 10**14, None, info=info_dyn)
    _quote_one_leg(meta, state, {POOL_SLIPSTREAM: win_static}, WETH_ADDR, 10**14, None, info=info_static)
    assert info_dyn.get("fee_pips") == 100
    assert info_static.get("fee_pips") == 3000


# ---------------------------------------------------------------------------
# Witnesses & Mutation-Killing Tests (W1-W5, X1-X23, F4-F7)
# ---------------------------------------------------------------------------

def _w_bytes(x: int) -> bytes:
    return (x % (1 << 256)).to_bytes(32, "big")


def _w_hex(x: int) -> str:
    return _w_bytes(x).hex()


def test_w1_sticky_gap_recoverable():
    """W1: One out-of-order timestamp triggers reset, but full 600s re-accumulation recovers trustworthiness."""
    t = SlipstreamPoolTracker(pool="0x" + "11" * 20, factory=FACTORY_5481, cfg=(2000, 0, 0))
    t.on_swap(1000, 100)
    t.on_swap(1100, 110)
    t.on_swap(1099, 111)  # out-of-order by 1 s -> triggers reset & gap flag
    assert t.timeline.gap_detected is True
    # In next 30 swaps across 1800s, timeline re-warms past 600s
    for i in range(1, 30):
        t.on_swap(1200 + i * 60, 120 + i)
    fee, reason = t.get_effective_fee(3200, 150)
    assert fee is not None
    assert reason is None
    assert t.timeline.gap_detected is False


def test_w2_idle_pool_anchor():
    """W2: Idle pool seeded with slot0.tick anchor at bootstrap can quote after 600s warm-up."""
    t = SlipstreamPoolTracker(pool="0x" + "11" * 20, factory=FACTORY_5481, cfg=(2000, 0, 0))
    t.set_anchor(anchor_ts=1000, anchor_tick=100)
    # 2 hours later, no swap occurred
    tw = t.timeline.twap_tick(8200)
    assert tw == 100
    fee, reason = t.get_effective_fee(8200, 100)
    assert fee is not None
    assert reason is None


def test_w3_backfill_resets_timeline():
    """W3: Reconnect / backfill with backwards block numbers resets timeline and fails closed during warm-up."""
    bf = SlipstreamPoolTracker(pool="0x" + "11" * 20, factory=FACTORY_5481, cfg=(2000, 0, 0))
    bf.on_swap(500, 300, block_number=200)
    bf.on_swap(300, 100, block_number=190)  # backwards block number -> reset
    assert bf.timeline.gap_detected is True
    # At now=620 (only 120s after reset), window is not full
    fee, reason = bf.get_effective_fee(620, 300)
    assert fee is None
    assert reason in ("SLIPSTREAM_WINDOW_NOT_FULL", "SLIPSTREAM_SEQUENCE_GAP")


def test_w4_x1_negative_tick_trunc_div():
    """W4 & X1: Solidity trunc_div truncates toward zero on negative ticks (Solidity signed integer division)."""
    # Live pool 0x153cd4cd: integ = -296984 * 600 - 60 (average -296984.1)
    # trunc_div gives -296984, whereas Python // floor division gives -296985
    tl = SlipstreamTimeline()
    tl.feed(1000, -296984)
    tl.feed(1540, -296985)
    tw = tl.twap_tick(now=1600)
    assert tw == -296984  # kills X1: floor // would produce -296985


def test_w5_pipeline_block_timestamp_semantic():
    """W5: SignalPipeline._get_block_timestamp does NOT use arrival times or wall clock."""
    import inspect
    from tools.shadow import pipeline as P
    src = inspect.getsource(P.SignalPipeline._get_block_timestamp)
    bad_lines = [l.strip() for l in src.splitlines() if "source_arrival" in l or "_wall_utc" in l or "_table.get" in l]
    assert bad_lines == []


def test_x7_gap_flag_ignored_in_twap_tick():
    """Kills X7: gap_detected must cause twap_tick to return None."""
    tl = SlipstreamTimeline(t0=1000, tick0=100)
    tl.gap_detected = True
    assert tl.twap_tick(now=1600) is None


def test_x8_gap_flag_ignored_in_get_effective_fee():
    """Kills X8: gap_detected must cause get_effective_fee to return SLIPSTREAM_SEQUENCE_GAP."""
    tracker = SlipstreamPoolTracker(pool="0x1", factory=FACTORY_5481, cfg=(2000, 10000, 10_000_000))
    tracker.timeline.pts.append((1000, 100))
    tracker.timeline.gap_detected = True
    fee, reason = tracker.get_effective_fee(1600, 100)
    assert fee is None
    assert reason == "SLIPSTREAM_SEQUENCE_GAP"


def test_x9_prune_anchor_boundary():
    """Kills X9: prune must keep points at boundary (<= cutoff vs < cutoff)."""
    tl = SlipstreamTimeline()
    tl.pts.append((900, 50))
    tl.pts.append((1000, 100))
    tl.pts.append((1200, 200))
    tl.prune(now=1600, window_seconds=600)  # cutoff = 1000; pts[1][0] == 1000
    assert len(tl.pts) == 2
    assert tl.pts[0] == (1000, 100)


def test_x10_integral_segment_end_clamp():
    """Kills X10: integral segment end must clamp to b, not use nxt directly."""
    tl = SlipstreamTimeline()
    tl.pts.append((1000, 100))
    tl.pts.append((1500, 200))
    # Window [1000, 1200]: length is 200, integral is 200 * 100 = 20000
    integ = tl.integral(1000, 1200)
    assert integ == 20000


def test_x11_swap_with_none_ts_flags_gap():
    """Kills X11: on_swap with None block_ts must flag gap_detected."""
    tracker = SlipstreamPoolTracker(pool="0x1", factory=FACTORY_5481)
    tracker.on_swap(None, 100)
    assert tracker.timeline.gap_detected is True
    assert tracker.last_untrusted_reason == "SLIPSTREAM_NO_TIMESTAMP"


def test_x13_factory_case_insensitive(tmp_path: Path):
    """Kills X13: factory matching must be case-insensitive."""
    p = make_pipeline(tmp_path, factories=FACTORY_5481.lower())
    assert p._is_slipstream_pool({"factory": FACTORY_5481.upper(), "is_v3": True}) is True
    _close(p)


def test_x14_x15_hurdle_pips_to_bps_precision(tmp_path: Path):
    """Kills X14 & X15: verifies pips/100.0 (bps) precision on detection hurdle for both legs."""
    p = make_pipeline(tmp_path, factories=FACTORY_5481, fallback_getfee="off")
    p.watchlist[POOL_SLIPSTREAM]["fee"] = 500  # 500 pips = 5.0 bps
    p.watchlist[POOL_SLIPSTREAM]["fee_bps"] = 5.0

    req_status = p._request_window_async(p.watchlist[POOL_SLIPSTREAM], 200)
    _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 1)[1])

    tracker = p._slipstream_trackers.get(POOL_SLIPSTREAM)
    assert tracker is not None
    # Dynamic fee = 500 pips = 5.0 bps
    tracker.cfg = (500, 10000, 0)
    win = p.local_state_store.windows[POOL_SLIPSTREAM]
    now_ts = 1600
    tracker.timeline.pts.clear()
    current_tick = win.tick or 0
    tracker.timeline.feed(now_ts - 600, current_tick)

    p.store.states[POOL_SLIPSTREAM] = PoolState(
        pool=POOL_SLIPSTREAM,
        venue="v3",
        pair=(WETH_ADDR, USDG_ADDR),
        price=1.0,
        block_number=200,
        tx_hash="0x0",
        log_index=0,
        updated_local_monotonic_ns=1000,
        updated_wall_utc=float(now_ts),
        sqrt_price_x96=win.sqrt_price_x96,
        liquidity=win.liquidity,
        tick=current_tick,
    )
    p.on_new_head(200, 1000, header_timestamp=int(now_ts))

    # V2 fee = 30 bps. Total hurdle = 5.0 + 30.0 = 35.0 bps.
    # Spread = 32.0 bps (1.0032).
    # Since 32.0 < 35.0, this does NOT clear the hurdle!
    # If mutant divides by 10000 (/10000 -> 0.05 bps), hurdle would be 30.05 < 32.0 -> false signal detected.
    r0 = 10**18
    r1 = int(1.0032 * 10**18)
    data = "0x" + r0.to_bytes(32, "big").hex() + r1.to_bytes(32, "big").hex()
    sync_log = {
        "address": POOL_V2,
        "topics": [V2_SYNC_TOPIC],
        "data": data,
        "blockNumber": hex(200),
        "transactionHash": "0x1",
        "logIndex": hex(1),
    }
    p.handle_log(sync_log, 1000)
    assert p.stats.signals_detected == 0  # Kills X15 (leg B)

    # Now trigger with POOL_SLIPSTREAM as updated (state_a) to kill X14 (leg A)
    # Set V2 price back to 1.0
    p.store.states[POOL_V2].reserve0 = 10**18
    p.store.states[POOL_V2].reserve1 = 10**18
    p.store.states[POOL_V2].price = 1.0
    # Slipstream sqrt_price_x96 corresponding to price 1.0032
    sqrt_p = int((1.0032 ** 0.5) * (2 ** 96))
    swap_slip = {
        "address": POOL_SLIPSTREAM,
        "topics": [V3_SWAP_TOPIC, "0x" + "00" * 12 + "aa" * 20, "0x" + "00" * 12 + "bb" * 20],
        "data": "0x" + _w_hex(10**15) + _w_hex(-10**15) + _w_hex(sqrt_p) + _w_hex(win.liquidity) + _w_hex(current_tick),
        "blockNumber": hex(200),
        "transactionHash": "0x2",
        "logIndex": hex(2),
    }
    p.handle_log(swap_slip, 1000)
    assert p.stats.signals_detected == 0  # Kills X14 (leg A)
    _close(p)


def test_x16_handle_log_feeds_tracker(tmp_path: Path):
    """Kills X16: Swap logs processed by handle_log must feed the pool tracker."""
    p = make_pipeline(tmp_path, factories=FACTORY_5481, fallback_getfee="off")
    p._request_window_async(p.watchlist[POOL_SLIPSTREAM], 200)
    _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 1)[1])

    tracker = p._slipstream_trackers[POOL_SLIPSTREAM]
    win = p.local_state_store.windows[POOL_SLIPSTREAM]

    p.on_new_head(201, 1000, header_timestamp=1700)
    swap_log = {
        "address": POOL_SLIPSTREAM,
        "topics": [V3_SWAP_TOPIC, "0x" + "00" * 12 + "aa" * 20, "0x" + "00" * 12 + "bb" * 20],
        "data": "0x" + _w_hex(10**15) + _w_hex(-10**15) + _w_hex(win.sqrt_price_x96) + _w_hex(win.liquidity) + _w_hex(win.tick + 25),
        "blockNumber": hex(201),
        "transactionHash": "0x201",
        "logIndex": hex(1),
    }
    p.handle_log(swap_log, 1000)
    assert len(tracker.timeline.pts) >= 1
    assert tracker.timeline.pts[-1] == (1700, win.tick + 25)  # Kills X16
    _close(p)


def test_x17_fallback_getfee_respects_cu_budget(tmp_path: Path):
    """Kills X17: fallback getFee must return None when cu_budget is exceeded."""
    class RespChain(FeeChain):
        def call_raw(self, method: str, params: Any) -> Dict[str, Any]:
            if method == "eth_call" and params and isinstance(params[0], dict):
                data = params[0].get("data", "")
                if data.startswith(SEL_GET_FEE):
                    return {"ok": True, "result": "0x" + _w_hex(2500)}
            return super().call_raw(method, params)

    c = RespChain({POOL_SLIPSTREAM: 3000})
    p = make_pipeline(tmp_path, factories=FACTORY_5481, fallback_getfee="on", custom_client=c)
    p.config.cu_budget = 100
    p.stats.cu_used = 150
    fee = p._call_slipstream_getfee_fallback(MODULE_5481, POOL_SLIPSTREAM)
    assert fee is None  # Kills X17
    _close(p)


def test_x18_x19_bootstrap_cfg_and_tickspacing_parsing(tmp_path: Path):
    """Kills X18 & X19: verifies bootstrap cfg cap/scale word order and tickSpacingToFee reading."""
    class CustomChain(SlipChain):
        def _v3_field(self, to: str, cd: bytes):
            sel = "0x" + cd[:4].hex()
            if sel == SEL_DYNAMIC_FEE_CONFIG:
                return True, bytes.fromhex(_w_hex(0) + _w_hex(3000) + _w_hex(5000000))
            if sel == SEL_TICK_SPACING_TO_FEE:
                return True, bytes.fromhex(_w_hex(2500))
            if sel == SEL_DEFAULT_FEE_CAP:
                return True, bytes.fromhex(_w_hex(10000))
            if sel == SEL_DEFAULT_SCALING_FACTOR:
                return True, bytes.fromhex(_w_hex(10_000_000))
            if sel == SEL_SECONDS_AGO:
                return True, bytes.fromhex(_w_hex(600))
            return super()._v3_field(to, cd)

        def call_raw(self, method: str, params: Any) -> Dict[str, Any]:
            if method == "eth_call" and params and isinstance(params[0], dict):
                data = params[0].get("data", "")
                if data.startswith(SEL_DYNAMIC_FEE_CONFIG):
                    # return (base=0, cap=3000, scale=5000000)
                    return {"ok": True, "result": "0x" + _w_hex(0) + _w_hex(3000) + _w_hex(5000000)}
                if data.startswith(SEL_TICK_SPACING_TO_FEE):
                    return {"ok": True, "result": "0x" + _w_hex(2500)}
                if data.startswith(SEL_DEFAULT_FEE_CAP):
                    return {"ok": True, "result": "0x" + _w_hex(10000)}
                if data.startswith(SEL_DEFAULT_SCALING_FACTOR):
                    return {"ok": True, "result": "0x" + _w_hex(10_000_000)}
                if data.startswith(SEL_SECONDS_AGO):
                    return {"ok": True, "result": "0x" + _w_hex(600)}
            return super().call_raw(method, params)

    custom_c = CustomChain({POOL_SLIPSTREAM: 3000}, v3={POOL_SLIPSTREAM: _fee_models()[list(_fee_models().keys())[0]]})
    p = make_pipeline(tmp_path, factories=FACTORY_5481, custom_client=custom_c)

    p._request_window_async(p.watchlist[POOL_SLIPSTREAM], 200)
    _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 1)[1])

    win = p.local_state_store.windows[POOL_SLIPSTREAM]
    assert win.slipstream_cfg == (0, 3000, 5000000)
    assert win.slipstream_cfg[1] == 3000      # Kills X19: cap must not be scale
    assert win.slipstream_cfg[2] == 5000000   # Kills X19: scale must not be cap
    assert win.slipstream_tick_spacing_fee == 2500  # Kills X18: tsfee must be 2500
    _close(p)


def test_x21_local2_prescreen_requires_onchain_fee(tmp_path: Path):
    """Kills X21: local2 prescreen drops signal when onchain_fee_pips is None."""
    from tools.shadow.detect import MispriceSignal
    p = make_pipeline(tmp_path, factories=FACTORY_5481, fallback_getfee="off")
    p._request_window_async(p.watchlist[POOL_SLIPSTREAM], 200)
    _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 1)[1])

    win = p.local_state_store.windows[POOL_SLIPSTREAM]
    win.onchain_fee_pips = None  # Force None to test prescreen rejection

    p.store.states[POOL_SLIPSTREAM] = PoolState(
        pool=POOL_SLIPSTREAM, venue="v3", pair=(WETH_ADDR, USDG_ADDR), price=1.0,
        block_number=200, tx_hash="0x0", log_index=0, updated_local_monotonic_ns=1000,
        updated_wall_utc=1600.0, sqrt_price_x96=win.sqrt_price_x96, liquidity=win.liquidity, tick=win.tick or 0,
    )
    p.store.states[POOL_V2] = PoolState(
        pool=POOL_V2, venue="v2", pair=(WETH_ADDR, USDG_ADDR), price=1.0,
        block_number=200, tx_hash="0x0", log_index=0, updated_local_monotonic_ns=1000,
        updated_wall_utc=1600.0, reserve0=10**18, reserve1=int(1.05 * 10**18),
    )

    sig = MispriceSignal(
        pool_cheap=POOL_SLIPSTREAM,
        pool_expensive=POOL_V2,
        pair=(WETH_ADDR, USDG_ADDR),
        price_cheap=1.0,
        price_expensive=1.05,
        gap_bps=500.0,
        hurdle_bps=40.0,
        excess_bps=460.0,
        fee_cheap_bps=10.0,
        fee_expensive_bps=30.0,
        usd_volume_cheap=1e6,
        usd_volume_expensive=1e6,
        block_number=200,
        detected_local_monotonic_ns=1000,
    )
    res = p._execute_local2_estimate_and_order(
        sig, p.watchlist[POOL_SLIPSTREAM], p.watchlist[POOL_V2], {}, 1000, time.time(), {}
    )
    assert res is None
    assert p.stats.local2_untrusted_by_reason.get("SLIPSTREAM_UNTRUSTED", 0) >= 1  # Kills X21
    _close(p)


def test_x23_summary_fee_untrusted_reasons(tmp_path: Path):
    """Kills X23: summary must include fee_untrusted_reasons dict."""
    p = make_pipeline(tmp_path, factories=FACTORY_5481)
    summary = p.stats_summary()
    assert "fee_untrusted_reasons" in summary  # Kills X23
    assert isinstance(summary["fee_untrusted_reasons"], dict)
    _close(p)


def test_f4_f6_cli_validation():
    """Validates F4 (rejects fallback getFee on hot path) and F6 (rejects legacy bootstrap with slipstream)."""
    from tools.shadow.runner import build_parser, validate_prescreen_args
    parser = build_parser()

    # F6: legacy + slipstream
    args_f6 = parser.parse_args([
        "--registry-file", "dummy", "--liquidity-state-file", "dummy",
        "--out", "out/o.jsonl", "--max-runtime-seconds", "10",
        "--cu-budget", "100", "--quote-mode", "local2",
        "--slipstream-dynfee-factories", FACTORY_5481,
        "--local-bootstrap-mode", "legacy",
    ])
    with pytest.raises(SystemExit):
        validate_prescreen_args(parser, args_f6)

    # F4: fallback getfee enabled
    args_f4 = parser.parse_args([
        "--registry-file", "dummy", "--liquidity-state-file", "dummy",
        "--out", "out/o.jsonl", "--max-runtime-seconds", "10",
        "--cu-budget", "100", "--quote-mode", "local2",
        "--slipstream-dynfee-fallback-getfee", "on",
    ])
    with pytest.raises(SystemExit):
        validate_prescreen_args(parser, args_f4)


def test_f5_module_parameters_mismatch_fails_closed(tmp_path: Path):
    """F5: When module default params do not match hardcoded model constants, bootstrap fails closed."""
    class BadModuleChain(FeeChain):
        def call_raw(self, method: str, params: Any) -> Dict[str, Any]:
            if method == "eth_call" and params and isinstance(params[0], dict):
                data = params[0].get("data", "")
                if data.startswith(SEL_DEFAULT_FEE_CAP):
                    # Return mismatched cap 9999 (model expects 10000)
                    return {"ok": True, "result": "0x" + _w_hex(9999)}
                if data.startswith(SEL_DEFAULT_SCALING_FACTOR):
                    return {"ok": True, "result": "0x" + _w_hex(10_000_000)}
                if data.startswith(SEL_SECONDS_AGO):
                    return {"ok": True, "result": "0x" + _w_hex(600)}
            return super().call_raw(method, params)

    bad_c = BadModuleChain({POOL_SLIPSTREAM: 3000}, v3={POOL_SLIPSTREAM: _fee_models()[list(_fee_models().keys())[0]]})
    p = make_pipeline(tmp_path, factories=FACTORY_5481, custom_client=bad_c)
    p._request_window_async(p.watchlist[POOL_SLIPSTREAM], 200)
    _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_failed == 1)[1])
    win = p.local_state_store.windows[POOL_SLIPSTREAM]
    assert win.initialized is False
    assert "SLIPSTREAM_PARAMS_MISMATCH" in win.init_reason
    assert p.prescreen_stats.bootstrap_jobs_failed >= 1
    assert p.local_state_store.slipstream_params_mismatch_count >= 1
    _close(p)




# ---------------------------------------------------------------------------
# fix2 (round-2 review M1-M5 + INFO): fail-closed param verification with TTL, bounded wait for the
# on-chain block timestamp, block_number on the production path, capability-probed seq_feed callback,
# end-to-end feed -> runner -> engine -> pipeline wiring, anchor installation, idle-gap re-anchoring.
# ---------------------------------------------------------------------------

FIXTURE_FEED = Path(__file__).resolve().parent.parent / "fixtures" / "seqfeed" / "rh_seq_feed_raw_2026-09-26T0714Z.jsonl"


def _swap_log(win: Any, block: int, tick: int, li: int = 1) -> Dict[str, Any]:
    return {
        "address": POOL_SLIPSTREAM,
        "topics": [V3_SWAP_TOPIC, "0x" + "00" * 12 + "aa" * 20, "0x" + "00" * 12 + "bb" * 20],
        "data": "0x" + _w_hex(10**15) + _w_hex(-10**15) + _w_hex(win.sqrt_price_x96) + _w_hex(win.liquidity) + _w_hex(tick),
        "blockNumber": hex(block),
        "transactionHash": "0x%x" % (block * 100 + li),
        "logIndex": hex(li),
    }


def _boot(p: SignalPipeline, anchor_ts: Optional[int] = None, block: int = 200):
    """Bootstrap the Slipstream pool at `block` (the feed head); optionally with the pinned block's on-chain ts known."""
    if anchor_ts is not None:
        p.on_new_head(block, 1000, header_timestamp=anchor_ts)  # (local2 mode: also queues the eager bootstrap)
    assert p._request_window_async(p.watchlist[POOL_SLIPSTREAM], block) in ("queued", "in_flight")
    _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 1)[1])
    return p._slipstream_trackers[POOL_SLIPSTREAM], p.local_state_store.windows[POOL_SLIPSTREAM]


def _fixture_frames() -> List[str]:
    frames = [ln.rstrip("\n") for ln in FIXTURE_FEED.read_text().splitlines() if ln.strip()]
    assert len(frames) >= 3
    return frames


def _expected_feed_blocks(frames: List[str]) -> Dict[int, int]:
    from tools.shadow.seq_feed import SEQUENCE_TO_BLOCK_OFFSET
    out: Dict[int, int] = {}
    for fr in frames:
        for m in json.loads(fr)["messages"]:
            out[int(m["sequenceNumber"]) + SEQUENCE_TO_BLOCK_OFFSET] = int(m["message"]["message"]["header"]["timestamp"])
    return out


def _runner_with_pipeline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """runner.main() with --block-clock feed + Slipstream factories, every network piece faked; returns
    (the REAL SignalPipeline runner built, the on_block closure runner.py handed to SeqFeedClient)."""
    import sys
    from tools import test_shadow_runner_offsetchecker_wiring as W
    from tools.shadow import runner as runner_mod

    W._patch_common(monkeypatch, tmp_path, "feed")
    built: List[SignalPipeline] = []
    real = runner_mod.SignalPipeline

    def spy(*a: Any, **kw: Any) -> SignalPipeline:
        built.append(real(*a, **kw))
        return built[-1]

    monkeypatch.setattr(runner_mod, "SignalPipeline", spy)
    monkeypatch.setattr(sys, "argv", sys.argv + ["--quote-mode", "local2", "--slipstream-dynfee-factories", FACTORY_5481])
    runner_mod.main()
    assert len(built) == 1
    built[0].set_feed_health_check(None)  # the faked WsFeedRunner's health object is not a full FeedHealth
    return built[0], W._RecordingSeqFeedClient.last_instance.on_block


def test_e2e_feed_frames_reach_pipeline_with_onchain_timestamps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """M4/Y9/Y10: real recorded sequencer frames -> SeqFeedClient -> the on_block closure runner.py builds ->
    SignalPipeline.on_new_head: every block's on-chain header.timestamp must be stored under its block number."""
    from tools.shadow.seq_feed import SeqFeedClient
    pipeline, on_block = _runner_with_pipeline(tmp_path, monkeypatch)
    frames = _fixture_frames()
    expected = _expected_feed_blocks(frames)
    client = SeqFeedClient(on_block=on_block)
    for fr in frames:
        client._handle_frame(fr)
    assert client.stats.blocks_delivered == len(expected)
    assert pipeline._onchain_block_timestamps == expected
    blk = sorted(expected)[0]
    assert pipeline._get_block_timestamp(blk) == expected[blk]
    _close(pipeline)


def test_e2e_engine_hook_forwards_header_timestamp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """M4/Y10: the same path with the live Engine's on_new_head hook installed in between (*args/**kwargs)."""
    import threading
    from tools.live.engine import Engine
    from tools.shadow.seq_feed import SeqFeedClient
    pipeline, on_block = _runner_with_pipeline(tmp_path, monkeypatch)

    class _Runner:
        def __init__(self) -> None:
            self.heads: List[int] = []

        def notify_head(self, b: int) -> None:
            self.heads.append(b)

    eng = object.__new__(Engine)
    eng._thread = None
    eng._stop = threading.Event()
    eng._stop.set()  # start_executor() becomes a no-op
    eng.runner = _Runner()
    eng.late_log_tracker = getattr(pipeline, "late_log_tracker", None)
    eng.on_started(pipeline, None)

    frames = _fixture_frames()
    expected = _expected_feed_blocks(frames)
    client = SeqFeedClient(on_block=on_block)
    for fr in frames:
        client._handle_frame(fr)
    assert pipeline._onchain_block_timestamps == expected
    assert sorted(set(eng.runner.heads)) == sorted(expected)
    _close(pipeline)


def test_seq_feed_callback_signature_probe_two_three_and_varargs():
    """INFO: the 3rd argument is passed iff the callback can take it; decided by signature, not by TypeError."""
    from tools.shadow.seq_feed import SeqFeedClient
    fr = _fixture_frames()[0]
    two: List[Any] = []
    three: List[Any] = []
    var: List[Any] = []
    SeqFeedClient(on_block=lambda b, ns: two.append((b, ns)))._handle_frame(fr)
    SeqFeedClient(on_block=lambda b, ns, ts=None: three.append((b, ts)))._handle_frame(fr)
    SeqFeedClient(on_block=lambda *a: var.append(a))._handle_frame(fr)
    exp = _expected_feed_blocks([fr])
    assert [b for b, _ in two] == list(exp) and all(len(x) == 2 for x in two)
    assert three == list(exp.items())
    assert [(a[0], a[2]) for a in var] == list(exp.items())


def test_seq_feed_downstream_typeerror_calls_callback_once():
    """INFO: a TypeError raised INSIDE the downstream callback must not trigger a second (legacy-signature) call."""
    from tools.shadow.seq_feed import SeqFeedClient
    fr = _fixture_frames()[0]
    calls: List[Any] = []

    def cb(b: int, ns: int, ts: Optional[int] = None) -> None:
        calls.append(ts)
        raise TypeError("bug inside the downstream handler")

    client = SeqFeedClient(on_block=cb)
    with pytest.raises(TypeError):
        client._handle_frame(fr)
    assert len(calls) == 1 and calls[0] is not None


def test_seq_feed_reprobes_when_callback_replaced():
    from tools.shadow.seq_feed import SeqFeedClient
    fr = _fixture_frames()[0]
    got: List[Any] = []
    client = SeqFeedClient(on_block=lambda b, ns: got.append(("two", b)))
    client._handle_frame(fr)
    client.on_block = lambda b, ns, ts: got.append(("three", ts))
    client._handle_frame(fr)
    assert got[0][0] == "two" and got[-1][0] == "three" and got[-1][1] is not None


def test_default_off_never_stores_block_timestamps(tmp_path: Path):
    """Equivalence: without --slipstream-dynfee-factories on_new_head keeps no timestamp table at all."""
    p = make_pipeline(tmp_path, factories="")
    p.on_new_head(201, 1000, header_timestamp=1700)
    assert p._onchain_block_timestamps == {}
    assert p._slipstream_pending_pools == set()
    _close(p)


def test_pipeline_installs_anchor_from_pinned_block_ts_and_slot0_tick(tmp_path: Path):
    """M4/Y1/Y13/Y14/Y16: window install seeds the timeline with (on-chain ts of the PINNED block, slot0 tick)."""
    p = make_pipeline(tmp_path, factories=FACTORY_5481)
    p._onchain_block_timestamps[201] = 5555  # decoy: the ts of a block that is NOT the pinned one
    tracker, win = _boot(p, anchor_ts=1000, block=200)
    assert win.pinned_block == 200 and win.tick is not None
    assert list(tracker.timeline.pts) == [(1000, win.tick)]
    assert tracker.last_block_number == 200
    assert tracker.timeline.gap_detected is False
    _close(p)


def test_pipeline_without_pinned_ts_installs_no_anchor(tmp_path: Path):
    p = make_pipeline(tmp_path, factories=FACTORY_5481)
    tracker, win = _boot(p, anchor_ts=None)
    assert list(tracker.timeline.pts) == []
    _close(p)


def test_m3_pipeline_passes_block_number_to_tracker(tmp_path: Path):
    """M3: the production path hands the log's block number to on_swap (regression detection is live)."""
    p = make_pipeline(tmp_path, factories=FACTORY_5481)
    tracker, win = _boot(p, anchor_ts=1000)
    seen: List[Any] = []
    orig = tracker.on_swap

    def spy(block_ts: Any, tick: int, block_number: Any = None) -> None:
        seen.append((block_ts, tick, block_number))
        orig(block_ts, tick, block_number=block_number)

    tracker.on_swap = spy  # type: ignore[method-assign]
    p.on_new_head(201, 1000, header_timestamp=1002)
    p.handle_log(_swap_log(win, 201, win.tick + 5), 1000)
    assert seen == [(1002, win.tick + 5, 201)]
    assert tracker.last_block_number == 201
    assert tracker.max_seen_block == 201
    _close(p)


def test_m3_block_number_regression_resets_timeline_and_flags_gap():
    """M3: tracker-level -- a log block number going backwards (even with a non-decreasing second) -> gap."""
    t = SlipstreamPoolTracker(pool="0x" + "11" * 20, factory=FACTORY_5481, cfg=(2000, 0, 0))
    t.on_swap(1000, 100, block_number=10)
    t.on_swap(1000, 101, block_number=11)
    t.on_swap(1000, 102, block_number=9)  # same second, older block
    assert t.timeline.gap_detected is True
    assert t.last_untrusted_reason == "SLIPSTREAM_SEQUENCE_GAP"
    assert t.timeline.gap_resets == 1


def test_m1_swap_before_feed_frame_waits_then_is_folded_in(tmp_path: Path):
    """M1: a Swap log that beats its feed frame must NOT wipe the timeline; it waits (bounded) for the block ts."""
    p = make_pipeline(tmp_path, factories=FACTORY_5481)
    tracker, win = _boot(p, anchor_ts=1000)
    p.handle_log(_swap_log(win, 201, win.tick + 3), 1000)  # block 201 has no on-chain ts yet
    assert len(tracker.pending) == 1
    assert list(tracker.timeline.pts) == [(1000, win.tick)]  # anchor untouched
    assert tracker.timeline.gap_detected is False and tracker.timeline.gap_resets == 0
    assert p._slipstream_untrusted_reasons.get("SLIPSTREAM_NO_TIMESTAMP", 0) == 0
    assert tracker.get_effective_fee(1700, win.tick) == (None, "SLIPSTREAM_PENDING_TIMESTAMP")
    p.on_new_head(201, 2000, header_timestamp=1002)  # the frame shows up
    assert len(tracker.pending) == 0 and not p._slipstream_pending_pools
    assert list(tracker.timeline.pts)[-1] == (1002, win.tick + 3)
    assert tracker.timeline.gap_detected is False
    assert tracker.last_block_number == 201 and tracker.max_seen_block == 201
    _close(p)


def test_m1_pending_swaps_keep_order_behind_an_unresolved_one(tmp_path: Path):
    p = make_pipeline(tmp_path, factories=FACTORY_5481)
    tracker, win = _boot(p, anchor_ts=1000)
    p.on_new_head(202, 1000, header_timestamp=1002)  # 202's ts known, 201's not
    p.feed_head = 200
    p.handle_log(_swap_log(win, 201, win.tick + 1), 1000)
    p.handle_log(_swap_log(win, 202, win.tick + 2), 1000)  # must queue BEHIND 201 although its ts is known
    assert [(b, t) for b, t, _ in tracker.pending] == [(201, win.tick + 1), (202, win.tick + 2)]
    assert list(tracker.timeline.pts) == [(1000, win.tick)]
    p.on_new_head(201, 2000, header_timestamp=1001)
    assert list(tracker.timeline.pts) == [(1000, win.tick), (1001, win.tick + 1), (1002, win.tick + 2)]
    assert tracker.timeline.gap_detected is False and not tracker.pending
    _close(p)


def test_m1_pending_times_out_after_max_age_and_marks_gap(tmp_path: Path):
    p = make_pipeline(tmp_path, factories=FACTORY_5481)
    tracker, win = _boot(p, anchor_ts=1000)
    clk = [100.0]
    p._slipstream_clock = lambda: clk[0]
    p.handle_log(_swap_log(win, 201, win.tick + 3), 1000)
    clk[0] = 101.9  # 1.9 s <= 2 s: still waiting
    p.on_new_head(200, 3000)
    assert len(tracker.pending) == 1 and tracker.timeline.gap_detected is False
    clk[0] = 102.1  # > 2 s: give up
    p.on_new_head(200, 4000)
    assert len(tracker.pending) == 0 and not p._slipstream_pending_pools
    assert tracker.timeline.gap_detected is True and list(tracker.timeline.pts) == []
    assert tracker.timeline.gap_resets == 1
    assert p._slipstream_untrusted_reasons.get("SLIPSTREAM_NO_TIMESTAMP", 0) == 1
    assert tracker.last_untrusted_reason == "SLIPSTREAM_NO_TIMESTAMP"
    _close(p)


def test_m1_pending_times_out_when_feed_head_runs_more_than_three_blocks_ahead(tmp_path: Path):
    p = make_pipeline(tmp_path, factories=FACTORY_5481)
    tracker, win = _boot(p, anchor_ts=1000)
    p._slipstream_clock = lambda: 100.0  # time never expires: only the block bound can
    p.handle_log(_swap_log(win, 201, win.tick + 3), 1000)
    p.on_new_head(204, 3000, header_timestamp=1010)  # head - blk == 3: still waiting
    assert len(tracker.pending) == 1 and tracker.timeline.gap_detected is False
    p.on_new_head(205, 4000, header_timestamp=1011)  # 4 > 3: give up
    assert len(tracker.pending) == 0 and tracker.timeline.gap_detected is True
    assert p._slipstream_untrusted_reasons.get("SLIPSTREAM_NO_TIMESTAMP", 0) == 1
    _close(p)


def test_m1_pending_queue_overflow_gives_up():
    t = SlipstreamPoolTracker(pool="0x" + "11" * 20, factory=FACTORY_5481, cfg=(2000, 0, 0))
    for i in range(5):
        t.defer_swap(100 + i, 10 + i, 0.0)
    assert t.flush_pending(lambda b: None, 0.0, 100, max_entries=4) is True
    assert not t.pending and t.timeline.gap_detected


def test_mark_gap_clears_timeline_and_recovery_needs_a_fresh_600_seconds():
    t = SlipstreamPoolTracker(pool="0x" + "11" * 20, factory=FACTORY_5481, cfg=(2000, 0, 0))
    t.on_swap(1000, 100)
    t.mark_gap()
    assert t.timeline.gap_detected is True and list(t.timeline.pts) == []
    t.on_swap(1100, 101)  # first swap after the gap: recovery needs a fresh 600 s from HERE
    assert t.timeline.gap_detected is True and t.timeline._reset_ts == 1100
    t.on_swap(1699, 102)
    assert t.timeline.gap_detected is True
    t.on_swap(1700, 103)
    assert t.timeline.gap_detected is False


def test_gap_recovery_needs_a_full_600_seconds_after_reset():
    """Y2: the gap flag clears only once 600 s have accumulated since the reset point (599 s: still gap)."""
    tl = SlipstreamTimeline()
    tl.feed(1000, 100)
    tl.feed(900, 50)  # backwards: reset at 900, gap
    assert tl.gap_detected and list(tl.pts) == [(900, 50)] and tl.gap_resets == 1
    tl.feed(1000, 60)
    assert tl.gap_detected is True
    tl.feed(1499, 61)  # 599 s after the reset
    assert tl.gap_detected is True
    tl.feed(1500, 62)  # 600 s
    assert tl.gap_detected is False


def test_backward_timestamp_replaces_the_timeline_with_the_new_point():
    """Y12: a backwards timestamp RESETS (pts = [that point]); it is not just flagged."""
    tl = SlipstreamTimeline()
    tl.feed(1000, 100)
    tl.feed(1100, 110)
    tl.feed(1099, 111)
    assert list(tl.pts) == [(1099, 111)]
    assert tl.gap_detected is True and tl.gap_resets == 1 and tl._reset_ts == 1099


def test_m5_reanchor_after_gap_from_slot0(tmp_path: Path):
    """M5: after a gap, the next window install re-seeds the idle pool from the fresh slot0 tick + pinned ts."""
    p = make_pipeline(tmp_path, factories=FACTORY_5481)
    tracker, win = _boot(p, anchor_ts=1000)
    tracker.on_swap(1100, 7, block_number=201)
    tracker.on_swap(1099, 8, block_number=202)  # backwards second -> reset + gap, idle afterwards
    assert tracker.timeline.gap_detected is True
    tracker.max_seen_block = 202
    p.on_new_head(210, 5000, header_timestamp=1300)
    p.feed_head = 210
    assert p._request_window_async(p.watchlist[POOL_SLIPSTREAM], 210, force=True) == "queued"
    _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 2)[1])
    win2 = p.local_state_store.windows[POOL_SLIPSTREAM]
    assert win2.pinned_block == 210
    assert tracker.timeline.gap_detected is False
    assert list(tracker.timeline.pts) == [(1300, win2.tick)]
    assert tracker.get_effective_fee(1899, win2.tick)[1] == "SLIPSTREAM_WINDOW_NOT_FULL"
    assert tracker.get_effective_fee(1900, win2.tick)[1] is None
    _close(p)


def test_m5_no_reanchor_if_a_newer_swap_was_seen_or_pending():
    t = SlipstreamPoolTracker(pool="0x" + "11" * 20, factory=FACTORY_5481, cfg=(2000, 0, 0))
    t.on_swap(1000, 100, block_number=10)
    t.on_swap(999, 99, block_number=11)  # gap
    t.max_seen_block = 15
    assert t.reanchor_if_gap(2000, 5, block_number=12) is False  # a swap at block 15 is newer than the anchor
    t.max_seen_block = 12
    t.defer_swap(13, 1, 0.0)
    assert t.reanchor_if_gap(2000, 5, block_number=12) is False  # pending swap
    t.pending.clear()
    assert t.reanchor_if_gap(2000, 5, block_number=None) is False
    assert t.reanchor_if_gap(2000, 5, block_number=12) is True
    assert list(t.timeline.pts) == [(2000, 5)] and t.timeline.gap_detected is False and t.last_block_number == 12
    # not in gap -> untouched
    assert t.reanchor_if_gap(3000, 9, block_number=20) is False


def test_m2_param_read_failure_fails_closed(tmp_path: Path):
    """M2: if the module parameter reads fail (multicall sub-calls AND eth_call fallback) the window is NOT trusted."""
    v3 = {POOL_SLIPSTREAM: _fee_models()[list(_fee_models().keys())[0]]}
    chain = SlipChain({POOL_SLIPSTREAM: 3000}, v3=v3, fail_params=True)
    p = make_pipeline(tmp_path, factories=FACTORY_5481, custom_client=chain)
    p._request_window_async(p.watchlist[POOL_SLIPSTREAM], 200)
    _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_failed == 1)[1])
    win = p.local_state_store.windows[POOL_SLIPSTREAM]
    assert win.initialized is False
    assert win.init_reason == "SLIPSTREAM_PARAMS_MISMATCH: READ_FAILED"
    assert p.local_state_store.slipstream_params_mismatch_count >= 1
    assert FACTORY_5481.lower() in p._slipstream_params_bad
    _close(p)


def _store_init(chain: Any, store: Any, block: int = 100, slipstream_factory: str = FACTORY_5481):
    return store.init_v3_window(
        chain, POOL_SLIPSTREAM, None, 3000, block_ref=hex(block), current_block=block, slipstream_factory=slipstream_factory,
    )


@pytest.mark.parametrize("params", [(9999, 10_000_000, 600), (10000, 9_999_999, 600), (10000, 10_000_000, 300)])
def test_m2_each_param_mismatch_fails_closed(params):
    """Y6 & co: defaultFeeCap, defaultScalingFactor and secondsAgo are each enforced."""
    from tools.shadow.local_state import LocalStateStore
    v3 = {POOL_SLIPSTREAM: _fee_models()[list(_fee_models().keys())[0]]}
    chain = SlipChain({POOL_SLIPSTREAM: 3000}, v3=v3, module_params={MODULE_5481: params})
    store = LocalStateStore(bootstrap_mode="batch")
    win = _store_init(chain, store)
    assert win.initialized is False and win.init_reason == "SLIPSTREAM_PARAMS_MISMATCH"
    assert store.slipstream_params_mismatch_count == 1 and store.slipstream_params_read_failures == 0
    ok_chain = SlipChain({POOL_SLIPSTREAM: 3000}, v3=v3)
    assert _store_init(ok_chain, LocalStateStore(bootstrap_mode="batch")).init_reason == "OK"


def test_m2_verification_is_cached_only_for_the_ttl(monkeypatch: pytest.MonkeyPatch):
    """M2: the 'verified' flag expires after slipstream_params_refresh_s; a failing re-verification fails closed."""
    import types
    from tools.shadow import local_state as ls
    clock = [1000.0]
    monkeypatch.setattr(ls, "time", types.SimpleNamespace(
        monotonic=lambda: clock[0], monotonic_ns=time.monotonic_ns, time=time.time, sleep=time.sleep))
    v3 = {POOL_SLIPSTREAM: _fee_models()[list(_fee_models().keys())[0]]}
    chain = SlipChain({POOL_SLIPSTREAM: 3000}, v3=v3)
    store = ls.LocalStateStore(bootstrap_mode="batch", slipstream_params_refresh_s=100.0)
    assert _store_init(chain, store).initialized
    assert chain.param_reads == 3
    clock[0] += 99.0
    assert _store_init(chain, store).initialized
    assert chain.param_reads == 3  # cached inside the TTL
    clock[0] += 2.0  # 101 s since verification
    assert _store_init(chain, store).initialized
    assert chain.param_reads == 6  # re-verified
    # now the owner changes a default AFTER the TTL: the re-verification must catch it
    chain.module_params[MODULE_5481.lower()] = (9999, 10_000_000, 600)
    clock[0] += 101.0
    win = _store_init(chain, store)
    assert win.initialized is False and win.init_reason == "SLIPSTREAM_PARAMS_MISMATCH"
    # ... and a read failure after the TTL is fail-closed too (the stale 'verified' is not trusted)
    chain.module_params[MODULE_5481.lower()] = (10000, 10_000_000, 600)
    clock[0] += 1.0
    assert _store_init(chain, store).initialized  # verified again
    chain.fail_params = True
    clock[0] += 101.0
    win = _store_init(chain, store)
    assert win.initialized is False and win.init_reason == "SLIPSTREAM_PARAMS_MISMATCH: READ_FAILED"
    assert store.slipstream_params_read_failures == 1


def test_m2_ttl_defaults_to_refresh_interval_and_pipeline_wires_config(tmp_path: Path):
    from tools.shadow.local_state import LocalStateStore
    assert LocalStateStore(refresh_interval_seconds=123.0).slipstream_params_refresh_s == 123.0
    assert LocalStateStore(slipstream_params_refresh_s=7.0).slipstream_params_refresh_s == 7.0
    p = make_pipeline(tmp_path, factories=FACTORY_5481, cfg_extra={"v3_onchain_fee_refresh_s": 77.0})
    assert p.local_state_store.slipstream_params_refresh_s == 77.0
    _close(p)


def test_m2_failed_reverification_makes_factory_untrusted_until_it_verifies_again(tmp_path: Path):
    """M2: a failed refresh keeps the old window, but the factory's quoting stops (PARAMS_UNVERIFIED) until a
    later bootstrap verifies the module parameters again."""
    v3 = {POOL_SLIPSTREAM: _fee_models()[list(_fee_models().keys())[0]]}
    chain = SlipChain({POOL_SLIPSTREAM: 3000}, v3=v3)
    p = make_pipeline(tmp_path, factories=FACTORY_5481, custom_client=chain)
    tracker, win = _boot(p, anchor_ts=1000)
    tracker.cfg = (2000, 10000, 10_000_000)
    tracker.timeline.pts.clear()
    tracker.timeline.feed(1000, win.tick)
    p.store.states[POOL_SLIPSTREAM] = PoolState(
        pool=POOL_SLIPSTREAM, venue="v3", pair=(WETH_ADDR, USDG_ADDR), price=1.0, block_number=200, tx_hash="0x0",
        log_index=0, updated_local_monotonic_ns=1000, updated_wall_utc=1700.0, sqrt_price_x96=win.sqrt_price_x96,
        liquidity=win.liquidity, tick=win.tick,
    )
    p.on_new_head(201, 1000, header_timestamp=1700)

    def sync(li: int) -> Dict[str, Any]:
        r0, r1 = 10**18, int(1.05 * 10**18)
        return {"address": POOL_V2, "topics": [V2_SYNC_TOPIC],
                "data": "0x" + r0.to_bytes(32, "big").hex() + r1.to_bytes(32, "big").hex(),
                "blockNumber": hex(201), "transactionHash": "0x%x" % li, "logIndex": hex(li)}

    assert len(p.handle_log(sync(1), 1000)) == 1  # trusted baseline: quoted
    chain.fail_params = True
    p.feed_head = 202
    assert p._request_window_async(p.watchlist[POOL_SLIPSTREAM], 202, force=True) == "queued"
    _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_failed == 1)[1])
    assert p.local_state_store.windows[POOL_SLIPSTREAM].initialized is True  # old good window kept ...
    assert FACTORY_5481.lower() in p._slipstream_params_bad
    assert len(p.handle_log(sync(2), 1000)) == 0  # ... but the factory is no longer trusted
    assert p._slipstream_untrusted_reasons.get("SLIPSTREAM_PARAMS_UNVERIFIED", 0) >= 1
    chain.fail_params = False
    p._bootstrap_fail_until.clear()
    assert p._request_window_async(p.watchlist[POOL_SLIPSTREAM], 202, force=True) == "queued"
    _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 2)[1])
    assert FACTORY_5481.lower() not in p._slipstream_params_bad
    _close(p)


def test_y11_registry_mismatch_counted_once_per_pool(tmp_path: Path):
    """Y11: fee_computed_vs_registry_mismatch is per pool, not per evaluation."""
    p = make_pipeline(tmp_path, factories=FACTORY_5481)
    tracker, win = _boot(p, anchor_ts=1000)
    tracker.cfg = (2000, 10000, 10_000_000)  # fee 2000 != registry 3000
    tracker.timeline.pts.clear()
    tracker.timeline.feed(1000, win.tick)
    p.store.states[POOL_SLIPSTREAM] = PoolState(
        pool=POOL_SLIPSTREAM, venue="v3", pair=(WETH_ADDR, USDG_ADDR), price=1.0, block_number=200, tx_hash="0x0",
        log_index=0, updated_local_monotonic_ns=1000, updated_wall_utc=1700.0, sqrt_price_x96=win.sqrt_price_x96,
        liquidity=win.liquidity, tick=win.tick,
    )
    p.on_new_head(201, 1000, header_timestamp=1700)
    r0, r1 = 10**18, int(1.05 * 10**18)
    for li in (1, 2, 3):
        p.handle_log({"address": POOL_V2, "topics": [V2_SYNC_TOPIC],
                      "data": "0x" + r0.to_bytes(32, "big").hex() + (r1 + li).to_bytes(32, "big").hex(),
                      "blockNumber": hex(201), "transactionHash": "0x%x" % li, "logIndex": hex(li)}, 1000)
    assert p._slipstream_mismatch_pools == {POOL_SLIPSTREAM}
    assert p._fee_computed_vs_registry_mismatch == 1
    _close(p)


def test_y18_every_bootstrap_eth_call_is_counted():
    """Y18: tickSpacingToFee, dynamicFeeConfig and the parameter reads all count in bootstrap_calls."""
    from tools.shadow.local_state import LocalStateStore

    class BaseZeroChain(SlipChain):
        def _v3_field(self, to: str, cd: bytes):
            if to.lower() == MODULE_5481.lower() and "0x" + cd[:4].hex() == SEL_DYNAMIC_FEE_CONFIG:
                return False, b""  # forces the lone-eth_call cfg path (served by call_raw below)
            return super()._v3_field(to, cd)

        def call_raw(self, method: str, params: Any) -> Dict[str, Any]:
            data = params[0].get("data", "") if isinstance(params[0], dict) else ""
            if method == "eth_call" and data.startswith(SEL_DYNAMIC_FEE_CONFIG):
                self.requests.append({"to": params[0]["to"], "sel": SEL_DYNAMIC_FEE_CONFIG, "ref": params[1], "nsub": 1, "n": len(self.requests) + 1})
                return {"ok": True, "result": "0x" + _w_hex(0) + _w_hex(0) + _w_hex(0)}
            if method == "eth_call" and data.startswith(SEL_TICK_SPACING_TO_FEE):
                self.requests.append({"to": params[0]["to"], "sel": SEL_TICK_SPACING_TO_FEE, "ref": params[1], "nsub": 1, "n": len(self.requests) + 1})
                return {"ok": True, "result": "0x" + _w_hex(2500)}
            return super().call_raw(method, params)

    v3 = {POOL_SLIPSTREAM: _fee_models()[list(_fee_models().keys())[0]]}
    chain = BaseZeroChain({POOL_SLIPSTREAM: 3000}, v3=v3)
    store = LocalStateStore(bootstrap_mode="batch")
    win = _store_init(chain, store)
    assert win.initialized and win.slipstream_cfg == (0, 0, 0) and win.slipstream_tick_spacing_fee == 2500
    sels = [r["sel"] for r in chain.requests]
    assert SEL_TICK_SPACING_TO_FEE in sels
    assert store.bootstrap_calls == len(chain.requests) == win.bootstrap_calls


def test_m1_expiry_is_also_checked_when_another_swap_arrives(tmp_path: Path):
    """M1: no on_new_head needed -- the next Swap log of the pool also expires an over-aged queue."""
    p = make_pipeline(tmp_path, factories=FACTORY_5481)
    tracker, win = _boot(p, anchor_ts=1000)
    clk = [100.0]
    p._slipstream_clock = lambda: clk[0]
    p.handle_log(_swap_log(win, 201, win.tick + 1, li=1), 1000)
    assert len(tracker.pending) == 1
    clk[0] = 103.0
    p.handle_log(_swap_log(win, 201, win.tick + 2, li=2), 1000)
    assert len(tracker.pending) == 0 and tracker.timeline.gap_detected is True
    assert p._slipstream_untrusted_reasons.get("SLIPSTREAM_NO_TIMESTAMP", 0) == 1
    _close(p)


def test_swap_with_missing_tick_clears_pending_and_marks_gap(tmp_path: Path):
    """Defensive branch (a V3 Swap without a decoded tick): drop everything queued, gap, NO_TIMESTAMP."""
    import dataclasses
    p = make_pipeline(tmp_path, factories=FACTORY_5481)
    tracker, win = _boot(p, anchor_ts=1000)
    p.handle_log(_swap_log(win, 201, win.tick + 1, li=1), 1000)  # no ts for 201 -> pending
    assert len(tracker.pending) == 1
    orig = p.store.update_from_log
    p.store.update_from_log = lambda log, **kw: dataclasses.replace(orig(log, **kw), tick=None)  # type: ignore[method-assign]
    p.handle_log(_swap_log(win, 201, win.tick + 2, li=2), 1000)
    assert len(tracker.pending) == 0 and not p._slipstream_pending_pools
    assert tracker.timeline.gap_detected is True and list(tracker.timeline.pts) == []
    assert p._slipstream_untrusted_reasons.get("SLIPSTREAM_NO_TIMESTAMP", 0) == 1
    _close(p)


def test_m2_failed_verification_is_not_trusted_on_an_immediate_retry():
    """Y17: a mismatch/failed verification is never served from the cache, even within the TTL."""
    from tools.shadow.local_state import LocalStateStore
    v3 = {POOL_SLIPSTREAM: _fee_models()[list(_fee_models().keys())[0]]}
    chain = SlipChain({POOL_SLIPSTREAM: 3000}, v3=v3, module_params={MODULE_5481: (9999, 10_000_000, 600)})
    store = LocalStateStore(bootstrap_mode="batch", slipstream_params_refresh_s=1e9)
    for n in (1, 2):
        win = _store_init(chain, store)
        assert win.initialized is False and win.init_reason == "SLIPSTREAM_PARAMS_MISMATCH"
        assert store.slipstream_params_mismatch_count == n and chain.param_reads == 3 * n


def test_m2_params_read_through_plain_eth_call_fallback_path():
    """M2: multicall sub-calls fail but the eth_call fallback answers: match -> OK, mismatch -> plain MISMATCH."""
    from tools.shadow.local_state import LocalStateStore

    class RawOnly(SlipChain):
        def __init__(self, cap: int, *a: Any, scale: int = 10_000_000, sec: int = 600, **kw: Any):
            super().__init__(*a, fail_params=True, **kw)
            self.cap = cap
            self.scale = scale
            self.sec = sec

        def call_raw(self, method: str, params: Any) -> Dict[str, Any]:
            data = params[0].get("data", "") if isinstance(params[0], dict) else ""
            to = params[0].get("to", "").lower() if isinstance(params[0], dict) else ""
            if method == "eth_call" and to == MODULE_5481.lower():
                if data.startswith(SEL_DEFAULT_FEE_CAP):
                    return {"ok": True, "result": "0x" + _w_hex(self.cap)}
                if data.startswith(SEL_DEFAULT_SCALING_FACTOR):
                    return {"ok": True, "result": "0x" + _w_hex(self.scale)}
                if data.startswith(SEL_SECONDS_AGO):
                    return {"ok": True, "result": "0x" + _w_hex(self.sec)}
            return super().call_raw(method, params)

    v3 = {POOL_SLIPSTREAM: _fee_models()[list(_fee_models().keys())[0]]}
    good = RawOnly(10000, {POOL_SLIPSTREAM: 3000}, v3=v3)
    st_ok = LocalStateStore(bootstrap_mode="batch")
    assert _store_init(good, st_ok).initialized
    assert st_ok.slipstream_params_mismatch_count == 0
    bad = RawOnly(9999, {POOL_SLIPSTREAM: 3000}, v3=v3)
    st_bad = LocalStateStore(bootstrap_mode="batch")
    win = _store_init(bad, st_bad)
    assert win.initialized is False and win.init_reason == "SLIPSTREAM_PARAMS_MISMATCH"
    assert st_bad.slipstream_params_read_failures == 0 and st_bad.slipstream_params_mismatch_count == 1
    bad_sec = RawOnly(10000, {POOL_SLIPSTREAM: 3000}, v3=v3, sec=300)  # secondsAgo changed
    win = _store_init(bad_sec, LocalStateStore(bootstrap_mode="batch"))
    assert win.initialized is False and win.init_reason == "SLIPSTREAM_PARAMS_MISMATCH"
    # Y6d: defaultScalingFactor comparison in plain eth_call fallback path
    bad_scale = RawOnly(10000, {POOL_SLIPSTREAM: 3000}, v3=v3, scale=9_999_999)
    win = _store_init(bad_scale, LocalStateStore(bootstrap_mode="batch"))
    assert win.initialized is False and win.init_reason == "SLIPSTREAM_PARAMS_MISMATCH"


def test_n1_tick_spacing_fee_read_failure_or_zero_fails_closed(tmp_path: Path):
    """N1: tickSpacingToFee read failure or zero base fee fails closed and increments slipstream_base_fee_read_failures."""
    from tools.shadow.local_state import LocalStateStore

    class FailTsFeeChain(SlipChain):
        def __init__(self, *a: Any, ts_fee: Optional[int] = None, fail_ts: bool = True, **kw: Any):
            super().__init__(*a, **kw)
            self.dyn_cfg = (0, 0, 0)  # base=0 requires tickSpacingToFee
            self.ts_fee = ts_fee
            self.fail_ts = fail_ts

        def _v3_field(self, to: str, cd: bytes):
            sel = "0x" + cd[:4].hex()
            if sel == SEL_TICK_SPACING_TO_FEE:
                if self.fail_ts:
                    return False, b""
                return True, bytes.fromhex(_w_hex(self.ts_fee or 0))
            return super()._v3_field(to, cd)

        def call_raw(self, method: str, params: Any) -> Dict[str, Any]:
            if method == "eth_call" and params and isinstance(params[0], dict):
                data = params[0].get("data", "")
                if data.startswith(SEL_TICK_SPACING_TO_FEE):
                    if self.fail_ts:
                        return {"ok": False, "error": "call failed"}
                    return {"ok": True, "result": "0x" + _w_hex(self.ts_fee or 0)}
            return super().call_raw(method, params)

    v3 = {POOL_SLIPSTREAM: _fee_models()[list(_fee_models().keys())[0]]}

    # Case 1: read failure
    chain_fail = FailTsFeeChain({POOL_SLIPSTREAM: 3000}, v3=v3, fail_ts=True)
    st1 = LocalStateStore(bootstrap_mode="batch")
    win1 = _store_init(chain_fail, st1)
    assert win1.initialized is False
    assert win1.init_reason == "SLIPSTREAM_BASE_FEE_UNAVAILABLE"
    assert st1.slipstream_base_fee_read_failures == 1

    # Case 2: read returns 0
    chain_zero = FailTsFeeChain({POOL_SLIPSTREAM: 3000}, v3=v3, fail_ts=False, ts_fee=0)
    st2 = LocalStateStore(bootstrap_mode="batch")
    win2 = _store_init(chain_zero, st2)
    assert win2.initialized is False
    assert win2.init_reason == "SLIPSTREAM_BASE_FEE_UNAVAILABLE"
    assert st2.slipstream_base_fee_read_failures == 1

    # Case 3: pipeline integration: job failed, base_fee_read_failures incremented on pipeline store
    p = make_pipeline(tmp_path, factories=FACTORY_5481, custom_client=chain_fail)
    p._request_window_async(p.watchlist[POOL_SLIPSTREAM], 200)
    _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_failed == 1)[1])
    assert p.local_state_store.slipstream_base_fee_read_failures == 1
    assert POOL_SLIPSTREAM not in p._slipstream_trackers
    _close(p)

    # Case 4: success when ts_fee > 0
    chain_ok = FailTsFeeChain({POOL_SLIPSTREAM: 3000}, v3=v3, fail_ts=False, ts_fee=100)
    st3 = LocalStateStore(bootstrap_mode="batch")
    win3 = _store_init(chain_ok, st3)
    assert win3.initialized is True
    assert win3.slipstream_tick_spacing_fee == 100
    assert st3.slipstream_base_fee_read_failures == 0


def test_n2_swaps_before_first_install_buffered_and_folded_in(tmp_path: Path):
    """N2: Swaps arriving while the first bootstrap is in flight are buffered and folded in at install time."""
    p = make_pipeline(tmp_path, factories=FACTORY_5481)
    p._onchain_block_timestamps.update({200: 1000, 201: 1010, 202: 1020, 203: 1030, 204: 1040, 210: 1300})
    p.feed_head = 200

    # Enqueue bootstrap at block 200
    assert p._request_window_async(p.watchlist[POOL_SLIPSTREAM], 200) in ("queued", "in_flight")

    # Swaps arrive while bootstrap is in flight (before pump_bootstrap_results)
    _orig_pump = p.pump_bootstrap_results
    p.pump_bootstrap_results = lambda *a, **k: None  # hold back pump
    class DummyW:
        sqrt_price_x96 = 2**96
        liquidity = 10**15
    dummy_w = DummyW()
    p.handle_log(_swap_log(dummy_w, 201, 2583), 1000)
    p.handle_log(_swap_log(dummy_w, 202, 2613), 1000)
    assert POOL_SLIPSTREAM not in p._slipstream_trackers
    assert len(p._slipstream_preinstall_swaps.get(POOL_SLIPSTREAM, [])) == 2

    # Restore pump and finish bootstrap install
    p.pump_bootstrap_results = _orig_pump
    _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 1)[1])
    assert POOL_SLIPSTREAM in p._slipstream_trackers
    tracker = p._slipstream_trackers[POOL_SLIPSTREAM]
    assert len(p._slipstream_preinstall_swaps.get(POOL_SLIPSTREAM, [])) == 0
    assert list(tracker.timeline.pts) == [(1000, 2553), (1010, 2583), (1020, 2613)]
    assert tracker.max_seen_block == 202

    # Next swap at 1300, tick 2613
    p.handle_log(_swap_log(dummy_w, 210, 2613), 1000)
    now = 1600
    fee_model, _ = tracker.get_effective_fee(now, 2613)

    # Oracle ground truth with all 4 swaps
    oracle_t = SlipstreamPoolTracker(pool=POOL_SLIPSTREAM, factory=FACTORY_5481, cfg=(2000, 0, 0))
    for ts, tk in ((1000, 2553), (1010, 2583), (1020, 2613), (1300, 2613)):
        oracle_t.on_swap(ts, tk)
    oracle_fee, _ = oracle_t.get_effective_fee(now, 2613)
    assert fee_model == oracle_fee == 2020
    _close(p)


def test_n4_factory_swap_fee_module_mismatch_fails_closed(tmp_path: Path):
    """N4: if factory.swapFeeModule() does not match DEFAULT_MODULE_FOR_FACTORY, fail-closed."""
    from tools.shadow.local_state import LocalStateStore

    # Mismatched module returned by factory
    bad_chain = SlipChain(
        {POOL_SLIPSTREAM: 3000},
        v3={POOL_SLIPSTREAM: _fee_models()[list(_fee_models().keys())[0]]},
        factory_modules={FACTORY_5481: "0x" + "88" * 20},
    )
    store = LocalStateStore(bootstrap_mode="batch")
    win = _store_init(bad_chain, store)
    assert win.initialized is False
    assert win.init_reason == "SLIPSTREAM_PARAMS_MISMATCH: MODULE_MISMATCH"
    assert store.slipstream_params_mismatch_count == 1

    # Pipeline integration: factory marked bad in _slipstream_params_bad
    p = make_pipeline(tmp_path, factories=FACTORY_5481, custom_client=bad_chain)
    p._request_window_async(p.watchlist[POOL_SLIPSTREAM], 200)
    _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_failed == 1)[1])
    assert FACTORY_5481.lower() in p._slipstream_params_bad
    _close(p)


def test_n33_multi_factory_params_bad_discards_only_current_factory(tmp_path: Path):
    """N33: success of factory B discards only factory B from _slipstream_params_bad, preserving factory A."""
    pool_aa58 = "0xaa58000000000000000000000000000000000001"
    v3 = {
        POOL_SLIPSTREAM: _fee_models()[list(_fee_models().keys())[0]],
        pool_aa58: _fee_models()[list(_fee_models().keys())[0]],
    }
    chain = SlipChain({POOL_SLIPSTREAM: 3000, pool_aa58: 3000}, v3=v3)
    p = make_pipeline(tmp_path, factories=f"{FACTORY_5481},{FACTORY_AA58}", custom_client=chain)
    p.watchlist[pool_aa58] = {
        "pool": pool_aa58,
        "address": pool_aa58,
        "token0": WETH_ADDR,
        "token1": USDG_ADDR,
        "factory": FACTORY_AA58,
        "fee": 3000,
        "fee_bps": 30.0,
        "tickSpacing": 10,
        "is_v2": False,
        "is_v3": True,
        "venue": "slipstream_v3",
    }

    # Wait for initial eager bootstrap of pool 1 to complete
    _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok >= 1)[1])

    # Factory 5481 is now marked bad (e.g. from subsequent failed verification)
    p._slipstream_params_bad.add(FACTORY_5481.lower())
    assert FACTORY_5481.lower() in p._slipstream_params_bad

    # Bootstrap pool from factory AA58
    assert p._request_window_async(p.watchlist[pool_aa58], 200) in ("queued", "in_flight")
    _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok >= 2)[1])

    # Factory 5481 MUST STILL BE in _slipstream_params_bad (Kills N33)
    assert FACTORY_5481.lower() in p._slipstream_params_bad
    assert FACTORY_AA58.lower() not in p._slipstream_params_bad
    _close(p)


def test_r1_n1_short_raw_tickspacing_rejected():
    """R1 / N1: short raw result (< 66 chars) from tickSpacingToFee must fail closed even if non-zero hex."""
    class ShortTsChain(SlipChain):
        def call_raw(self, method, params):
            if method == "eth_call" and params and isinstance(params[0], dict) and params[0].get("data", "").startswith(SEL_TICK_SPACING_TO_FEE):
                return {"ok": True, "result": "0x1234"}
            return super().call_raw(method, params)

        def _v3_field(self, to, cd):
            sel = "0x" + cd[:4].hex()
            if sel == SEL_DYNAMIC_FEE_CONFIG:
                return True, bytes.fromhex(_w_hex(0) * 3)
            if sel == SEL_TICK_SPACING_TO_FEE:
                return False, b""
            return super()._v3_field(to, cd)

    ch = ShortTsChain({POOL_SLIPSTREAM: 3000}, v3={POOL_SLIPSTREAM: _fee_models()[list(_fee_models().keys())[0]]})
    st = LocalStateStore(bootstrap_mode="batch")
    win = _store_init(ch, st)
    assert win.initialized is False
    assert win.init_reason == "SLIPSTREAM_BASE_FEE_UNAVAILABLE"
    assert st.slipstream_base_fee_read_failures == 1


def test_r10_n4_unknown_factory_module_discovery():
    """R10 / N4: unknown factory discovers module on-chain via swapFeeModule and reads dynamic fee configuration."""
    unk_fac = "0x9999999999999999999999999999999999999999"
    unk_mod = "0x8888888888888888888888888888888888888888"
    chain = SlipChain(
        {POOL_SLIPSTREAM: 3000},
        v3={POOL_SLIPSTREAM: _fee_models()[list(_fee_models().keys())[0]]},
        factory_modules={unk_fac: unk_mod},
        module_params={unk_mod: (10000, 10_000_000, 600)},
    )
    store = LocalStateStore(bootstrap_mode="batch")
    win = _store_init(chain, store, slipstream_factory=unk_fac)
    assert win.initialized is True
    assert win.slipstream_module == unk_mod.lower()


def test_r11_n4_module_mismatch_prefix_weak_comparison():
    """R11 / N4: module mismatch where first 10 hex characters match must still fail closed (full 20 bytes compare)."""
    same_prefix_mod = MODULE_5481[:10] + "0" * 32
    assert same_prefix_mod.lower() != MODULE_5481.lower()
    chain = SlipChain(
        {POOL_SLIPSTREAM: 3000},
        v3={POOL_SLIPSTREAM: _fee_models()[list(_fee_models().keys())[0]]},
        factory_modules={FACTORY_5481: same_prefix_mod},
    )
    store = LocalStateStore(bootstrap_mode="batch")
    win = _store_init(chain, store)
    assert win.initialized is False
    assert win.init_reason == "SLIPSTREAM_PARAMS_MISMATCH: MODULE_MISMATCH"
    assert store.slipstream_params_mismatch_count == 1


def test_r13_n4_swap_fee_module_read_failed_fails_closed():
    """R13 / N4: swapFeeModule sub-call revert or empty return fails closed as MODULE_MISMATCH."""
    class RevertingModuleChain(SlipChain):
        def _v3_field(self, to, cd):
            sel = "0x" + cd[:4].hex()
            if sel == SEL_SWAP_FEE_MODULE:
                return False, b""  # revert
            return super()._v3_field(to, cd)

    chain = RevertingModuleChain(
        {POOL_SLIPSTREAM: 3000},
        v3={POOL_SLIPSTREAM: _fee_models()[list(_fee_models().keys())[0]]},
    )
    store = LocalStateStore(bootstrap_mode="batch")
    win = _store_init(chain, store)
    assert win.initialized is False
    assert win.init_reason == "SLIPSTREAM_PARAMS_MISMATCH: MODULE_MISMATCH"
    assert store.slipstream_params_mismatch_count == 1


def test_r14_r15_n2_fold_skips_boundary_pinned_block(tmp_path: Path):
    """R14/R15 / N2: preinstall swaps with blk <= pinned_block must be skipped; only strictly > pinned are folded."""
    p = make_pipeline(tmp_path, factories=FACTORY_5481)
    p._onchain_block_timestamps.update({199: 990, 200: 1000, 201: 1010})
    p.feed_head = 200
    class DW:
        sqrt_price_x96 = 2**96
        liquidity = 10**15
    dw = DW()
    orig = p.pump_bootstrap_results
    p.pump_bootstrap_results = lambda *a, **k: None
    p._request_window_async(p.watchlist[POOL_SLIPSTREAM], 200)
    p.handle_log(_swap_log(dw, 199, 2500), 1000)
    p.handle_log(_swap_log(dw, 200, 2550), 1000)
    p.handle_log(_swap_log(dw, 201, 2600), 1000)
    p.pump_bootstrap_results = orig
    _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 1)[1])
    tr = p._slipstream_trackers[POOL_SLIPSTREAM]
    # Only blk 201 should be folded in after anchor at blk 200; 199 and 200 skipped
    assert len(tr.timeline.pts) == 2
    assert [pt[0] for pt in tr.timeline.pts] == [1000, 1010]
    assert [pt[1] for pt in tr.timeline.pts] == [2553, 2600]
    _close(p)


def test_r18_n2_fold_tick_none_marks_gap(tmp_path: Path):
    """R18 / N2: a preinstall swap with tick=None must mark gap fail-closed."""
    p = make_pipeline(tmp_path, factories=FACTORY_5481)
    p._onchain_block_timestamps[200] = 1000
    p._onchain_block_timestamps[201] = 1010
    p.feed_head = 200
    orig = p.pump_bootstrap_results
    p.pump_bootstrap_results = lambda *a, **k: None
    p._request_window_async(p.watchlist[POOL_SLIPSTREAM], 200)
    p._slipstream_preinstall_swaps.setdefault(POOL_SLIPSTREAM.lower(), []).append((201, None))
    p.pump_bootstrap_results = orig
    _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 1)[1])
    tr = p._slipstream_trackers[POOL_SLIPSTREAM]
    assert tr.timeline.gap_detected is True
    _close(p)


def test_r19_n2_fold_unknown_timestamp_deferred_not_dropped(tmp_path: Path):
    """R19 / N2: preinstall swap with unknown block timestamp must be deferred to pending, never dropped."""
    p = make_pipeline(tmp_path, factories=FACTORY_5481)
    p._onchain_block_timestamps[200] = 1000
    # block 201 timestamp missing
    p.feed_head = 200
    class DW:
        sqrt_price_x96 = 2**96
        liquidity = 10**15
    dw = DW()
    orig = p.pump_bootstrap_results
    p.pump_bootstrap_results = lambda *a, **k: None
    p._request_window_async(p.watchlist[POOL_SLIPSTREAM], 200)
    p.handle_log(_swap_log(dw, 201, 2600), 1000)
    p.pump_bootstrap_results = orig
    _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 1)[1])
    tr = p._slipstream_trackers[POOL_SLIPSTREAM]
    assert len(tr.pending) == 1
    assert POOL_SLIPSTREAM.lower() in p._slipstream_pending_pools
    fee, reason = tr.get_effective_fee(1600, 2600)
    assert fee is None
    assert reason == "SLIPSTREAM_PENDING_TIMESTAMP"
    _close(p)


def test_r20_n2_fold_preserves_order_when_pending_nonempty(tmp_path: Path):
    """R20 / N2: preinstall swap with known timestamp must defer if pending is nonempty to preserve order."""
    p = make_pipeline(tmp_path, factories=FACTORY_5481)
    p._onchain_block_timestamps[200] = 1000
    # block 201 timestamp missing; block 202 timestamp present
    p._onchain_block_timestamps[202] = 1020
    p.feed_head = 200
    class DW:
        sqrt_price_x96 = 2**96
        liquidity = 10**15
    dw = DW()
    orig = p.pump_bootstrap_results
    p.pump_bootstrap_results = lambda *a, **k: None
    p._request_window_async(p.watchlist[POOL_SLIPSTREAM], 200)
    p.handle_log(_swap_log(dw, 201, 2580), 1000)
    p.handle_log(_swap_log(dw, 202, 2610), 1000)
    p.pump_bootstrap_results = orig
    _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 1)[1])
    tr = p._slipstream_trackers[POOL_SLIPSTREAM]
    # Both swaps must be in pending to preserve FIFO ordering (blk 202 must not jump ahead)
    assert len(tr.pending) == 2
    assert len(tr.timeline.pts) == 1  # Only slot0 anchor point
    _close(p)


def test_n5_r4_buffer_overflow_fail_closed_and_cap_semantics(tmp_path: Path):
    """N5-r4: preinstall buffer cap is exactly 256. 256 swaps do not overflow; 257th triggers overflow,

    fails closed with SLIPSTREAM_PREINSTALL_BUFFER_OVERFLOW until successful reanchor.
    Counters exported to stats_summary.
    """
    class DW:
        sqrt_price_x96 = 2**96
        liquidity = 10**15
    dw = DW()

    # Case A: Exactly 256 swaps -> does NOT overflow
    p1 = make_pipeline(tmp_path / "p1", factories=FACTORY_5481)
    p1._onchain_block_timestamps.update({200: 1000, 201: 1010})
    p1.feed_head = 200
    orig1 = p1.pump_bootstrap_results
    p1.pump_bootstrap_results = lambda *a, **k: None
    p1._request_window_async(p1.watchlist[POOL_SLIPSTREAM], 200)
    for i in range(255):
        p1.handle_log(_swap_log(dw, 50 + i // 4, 2553, li=1 + i % 4), 1000)
    p1.handle_log(_swap_log(dw, 201, 2583), 1000)  # Total 256 swaps
    assert p1.slipstream_preinstall_buffer_overflow_count == 0
    p1.pump_bootstrap_results = orig1
    _wait(lambda: (p1.pump_bootstrap_results(), p1.prescreen_stats.bootstrap_jobs_ok == 1)[1])
    tr1 = p1._slipstream_trackers[POOL_SLIPSTREAM]
    assert tr1.timeline.gap_detected is False
    _close(p1)

    # Case B: 257 swaps -> OVERFLOWS, marks gap fail-closed
    p2 = make_pipeline(tmp_path / "p2", factories=FACTORY_5481)
    p2._onchain_block_timestamps.update({200: 1000, 201: 1010, 202: 1020, 210: 1300})
    p2.feed_head = 200
    orig2 = p2.pump_bootstrap_results
    p2.pump_bootstrap_results = lambda *a, **k: None
    p2._request_window_async(p2.watchlist[POOL_SLIPSTREAM], 200)
    for i in range(255):
        p2.handle_log(_swap_log(dw, 50 + i // 4, 2553, li=1 + i % 4), 1000)
    p2.handle_log(_swap_log(dw, 201, 2583), 1000)  # 256th
    p2.handle_log(_swap_log(dw, 202, 2613), 1000)  # 257th -> triggers overflow
    assert p2.slipstream_preinstall_buffer_overflow_count == 1
    p2.pump_bootstrap_results = orig2
    _wait(lambda: (p2.pump_bootstrap_results(), p2.prescreen_stats.bootstrap_jobs_ok == 1)[1])
    tr2 = p2._slipstream_trackers[POOL_SLIPSTREAM]
    assert tr2.timeline.gap_detected is True
    assert tr2.last_untrusted_reason == "SLIPSTREAM_PREINSTALL_BUFFER_OVERFLOW"
    fee, why = tr2.get_effective_fee(1600, 2613)
    assert fee is None
    assert why == "SLIPSTREAM_PREINSTALL_BUFFER_OVERFLOW"

    # Verify summary exports
    summ = p2.stats_summary()
    assert summ["slipstream_preinstall_buffer_overflow_count"] == 1
    assert "slipstream_base_fee_read_failures" in summ
    assert "slipstream_params_mismatch_count" in summ
    assert "slipstream_params_read_failures" in summ
    assert summ["fee_untrusted_reasons"].get("SLIPSTREAM_PREINSTALL_BUFFER_OVERFLOW") == 1

    # Reanchor recovery on subsequent successful refresh
    p2._onchain_block_timestamps[300] = 2000
    p2.feed_head = 300
    p2._request_window_async(p2.watchlist[POOL_SLIPSTREAM], 300, force=True)
    _wait(lambda: (p2.pump_bootstrap_results(), p2.prescreen_stats.bootstrap_jobs_ok == 2)[1])
    assert tr2.timeline.gap_detected is False
    _close(p2)
