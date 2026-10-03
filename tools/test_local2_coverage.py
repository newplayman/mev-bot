"""tools/test_local2_coverage.py -- Tests for local2 coverage improvements (R20-L2COV):
  A. PARTIAL_GRID policy (interior vs strict)
  B. V2 fee table additions (0xc802a440... 0 bps, 0xa95da9b9... 25 bps)
  C. Unsupported V3 variant registry (Algebra & non-standard V3 factories/pools)
  D. Eager bootstrap speedup (10 rps default under local2, hot score queue prioritization)
  E. MISSING_BASE_FEE backoff retry and startup refresh
"""
from __future__ import annotations

import copy
import json
import math
import queue
import random
import tempfile
import time
import tomllib
from dataclasses import fields
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict
from unittest.mock import MagicMock

import pytest

import tools.shadow.local_quote as lq
import tools.shadow.runner as runner_mod
from tools.radar_full_scanner import USDG_ADDR, WETH_ADDR
from tools.shadow.amm_math.tickmath import get_sqrt_ratio_at_tick
from tools.shadow.local_quote import (
    GridEval,
    LocalPrescreenResult,
    is_partial_grid_interior,
    local_prescreen_estimate,
    partial_grid_reason,
)
from tools.shadow.local_state import LocalTickWindow, canonical_pool_key
from tools.shadow.pipeline import FeeResolution, PipelineConfig, SignalPipeline, fee_bps_for
from tools.shadow.quote import QuoteResult
from tools.shadow.runner import SessionHooks, build_parser, run_session
from tools.shadow.shadow_order import ShadowOrder
from tools.shadow.unsupported_variants import (
    DEFAULT_UNSUPPORTED_V3_VARIANTS_PATH,
    UnsupportedV3Variants,
    load_unsupported_v3_variants,
)


# ---------------------------------------------------------------------------
# Task A: PARTIAL_GRID interior vs strict
# ---------------------------------------------------------------------------

def _res(grid: Dict[tuple[int, int], Any], best: tuple[int, int], net: Dict[tuple[int, int], float] | None = None) -> LocalPrescreenResult:
    ge = {k: ((g, 1, 1, "OK") if g is not None else (None, None, None, "STATE_RANGE_INCOMPLETE")) for k, g in grid.items()}
    gn = net if net is not None else {}
    bd, bs = best
    return LocalPrescreenResult(
        ok=True,
        reason="OK",
        best_dir=bd,
        best_size=bs,
        best_gross=grid[best],
        best_net_usd=gn.get(best),
        grid_evals=ge,
        grid_net_usd=gn,
        partial_grid_reason=partial_grid_reason(ge),
    )


def test_partial_grid_interior_crested():
    """When the best size is strictly inside the computable range and has a larger
    size with strictly lower net profit (profit curve has crested), is_partial_grid_interior is True."""
    grid_evals: Dict[tuple[int, int], GridEval] = {
        (1, 100): (10, 100, 110, "OK"),
        (1, 200): (25, 200, 225, "OK"),
        (1, 300): (18, 300, 318, "OK"),
        (1, 400): (None, None, None, "OUT_OF_WINDOW"),
    }
    grid_net_usd = {
        (1, 100): 5.0,
        (1, 200): 15.0,  # Best
        (1, 300): 8.0,   # Larger size, strictly lower profit -> Crested!
        (1, 400): None,
    }
    res = LocalPrescreenResult(
        ok=True,
        reason="OK",
        best_dir=1,
        best_size=200,
        best_gross=25,
        best_net_usd=15.0,
        grid_evals=grid_evals,
        grid_net_usd=grid_net_usd,
        partial_grid_reason=partial_grid_reason(grid_evals),
    )
    assert res.partial_grid_reason is not None
    assert is_partial_grid_interior(res) is True


def test_partial_grid_interior_at_boundary():
    """When the best size is at the boundary of computable sizes (the maximum
    computable size), the curve may still be rising, so is_partial_grid_interior is False."""
    grid_evals: Dict[tuple[int, int], GridEval] = {
        (1, 100): (10, 100, 110, "OK"),
        (1, 200): (20, 200, 220, "OK"),
        (1, 300): (30, 300, 330, "OK"),  # Best, and no larger computable point exists
        (1, 400): (None, None, None, "OUT_OF_WINDOW"),
    }
    grid_net_usd = {
        (1, 100): 5.0,
        (1, 200): 12.0,
        (1, 300): 20.0,
        (1, 400): None,
    }
    res = LocalPrescreenResult(
        ok=True,
        reason="OK",
        best_dir=1,
        best_size=300,
        best_gross=30,
        best_net_usd=20.0,
        grid_evals=grid_evals,
        grid_net_usd=grid_net_usd,
        partial_grid_reason=partial_grid_reason(grid_evals),
    )
    assert res.partial_grid_reason is not None
    assert is_partial_grid_interior(res) is False


def test_partial_grid_interior_flat_peak():
    """When a larger size has equal (not strictly lower) profit, it is not strictly interior."""
    grid_evals: Dict[tuple[int, int], GridEval] = {
        (1, 100): (10, 100, 110, "OK"),
        (1, 200): (20, 200, 220, "OK"),
        (1, 300): (20, 300, 320, "OK"),  # Same net profit as best_size
        (1, 400): (None, None, None, "OUT_OF_WINDOW"),
    }
    grid_net_usd = {
        (1, 100): 5.0,
        (1, 200): 15.0,  # Best
        (1, 300): 15.0,  # Equal, not strictly lower
        (1, 400): None,
    }
    res = LocalPrescreenResult(
        ok=True,
        reason="OK",
        best_dir=1,
        best_size=200,
        best_gross=20,
        best_net_usd=15.0,
        grid_evals=grid_evals,
        grid_net_usd=grid_net_usd,
        partial_grid_reason=partial_grid_reason(grid_evals),
    )
    assert res.partial_grid_reason is not None
    assert is_partial_grid_interior(res) is False


def test_partial_grid_fallback_to_gross_profit():
    """If net profit is missing from grid_net_usd, fall back to comparing gross profit."""
    grid_evals: Dict[tuple[int, int], GridEval] = {
        (1, 100): (10, 100, 110, "OK"),
        (1, 200): (30, 200, 230, "OK"),
        (1, 300): (20, 300, 320, "OK"),  # Gross profit lower than best_gross
        (1, 400): (None, None, None, "LIQUIDITY"),
    }
    res = LocalPrescreenResult(
        ok=True,
        reason="OK",
        best_dir=1,
        best_size=200,
        best_gross=30,
        best_net_usd=None,
        grid_evals=grid_evals,
        grid_net_usd={},
        partial_grid_reason=partial_grid_reason(grid_evals),
    )
    assert is_partial_grid_interior(res) is True


def test_KILLER_A1_interior_is_limited_to_best_dir():
    """Kills M1. Direction 1 peaks at its LAST computable size (curve may still rise);
    direction 2 has a larger, lower computable point. Must NOT be interior."""
    r = _res({(1, 100): 5, (1, 200): 9, (1, 300): None, (2, 100): 1, (2, 200): 2, (2, 300): 1}, (1, 200))
    assert r.partial_grid_reason is not None
    assert is_partial_grid_interior(r) is False


def test_KILLER_A2_gross_tie_is_not_interior():
    """Kills M3 (gross fallback '<' vs '<='). Equal gross profit at larger size is not interior."""
    r = _res({(1, 100): 5, (1, 200): 9, (1, 300): 9, (1, 400): None}, (1, 200))
    assert is_partial_grid_interior(r) is False


def _mk_pipeline_res():
    ge = {
        (1, 100): (10, 1, 1, "OK"),
        (1, 200): (25, 1, 1, "OK"),
        (1, 300): (18, 1, 1, "OK"),
        (1, 400): (None, None, None, "STATE_RANGE_INCOMPLETE"),
    }
    q = QuoteResult(
        ok=True,
        reason="OK",
        size_quote_units=200,
        direction=1,
        leg1_out=1,
        leg2_out=2,
        gross_profit_quote_units=25,
        tok_quote=USDG_ADDR,
        tok_base=WETH_ADDR,
        tok_quote_decimals=6,
    )
    return LocalPrescreenResult(
        ok=True,
        reason="OK",
        best_dir=1,
        best_size=200,
        best_gross=25,
        best_net_usd=15.0,
        grid_evals=ge,
        grid_net_usd={(1, 100): 5.0, (1, 200): 15.0, (1, 300): 8.0},
        partial_grid_reason=partial_grid_reason(ge),
        best_quote=q,
    )


def _drive_pipeline(policy: str, res_factory=_mk_pipeline_res):
    cfg = PipelineConfig(
        quote_mode="local2",
        local2_partial_grid_policy=policy,
        eth_price_usd=3000.0,
        base_fee_wei=10 ** 8,
    )
    p = SignalPipeline(watchlist={}, client=MagicMock(), writer=MagicMock(), config=cfg)
    p.close()
    orig = lq.local_prescreen_estimate
    lq.local_prescreen_estimate = lambda **kw: res_factory()
    emitted = []
    try:
        p._finalize_quote_result = lambda **kw: (emitted.append(kw) or SimpleNamespace(est_net_profit_usd=15.0, order_id="x"))
        p._request_window_async = lambda *a, **k: "disabled"
        sig = SimpleNamespace(
            pair=(WETH_ADDR, USDG_ADDR),
            pool_cheap="0x" + "a1" * 20,
            pool_expensive="0x" + "a2" * 20,
            block_number=100,
        )
        order = p._execute_local2_estimate_and_order(sig, {}, {}, {}, None, 0.0, {})
    finally:
        lq.local_prescreen_estimate = orig
    return order, dict(p.stats.local2_untrusted_by_reason), p.stats.local2_orders_emitted, p.stats.local2_partial_grid_interior_trusted, emitted


def test_KILLER_A4_pipeline_policy_wiring_strict_rejects_interior_accepts():
    """Kills M5 (policy compare inverted) and M6 (partial grid never rejects):
    Drives the REAL SignalPipeline._execute_local2_estimate_and_order path."""
    o_s, unt_s, n_s, trust_s, em_s = _drive_pipeline("strict")
    assert o_s is None and unt_s == {"PARTIAL_GRID": 1} and n_s == 0 and trust_s == 0

    o_i, unt_i, n_i, trust_i, em_i = _drive_pipeline("interior")
    assert o_i is not None and unt_i == {} and n_i == 1 and trust_i == 1
    assert em_i[0]["record_extra"].get("local2_partial_grid_interior") is True

    def boundary():
        r = _mk_pipeline_res()
        r.grid_evals[(1, 300)] = (30, 1, 1, "OK")
        r.grid_net_usd[(1, 300)] = 20.0
        r.best_size, r.best_gross, r.best_net_usd = 300, 30, 20.0
        return r

    for pol in ("strict", "interior"):
        o, unt, n, t, _ = _drive_pipeline(pol, boundary)
        assert o is None and unt == {"PARTIAL_GRID": 1} and t == 0


_P2, _P3 = "0x" + "a1" * 20, "0x" + "b2" * 20
_FEE_TABLE = {"0xf1": {"fee_numerator": 30, "fee_denominator": 10000, "source": "t", "verified": True}}


def _tick_for_price(p: float) -> int:
    return int(math.floor(math.log(p) / math.log(1.0001)))


def _build_case(rng: random.Random, half_width: int):
    eth = 3000.0
    ref = eth * 1e6 / 1e18
    d, sgn = rng.uniform(0.001, 0.03), rng.choice([1, -1])
    p3, p2 = ref * (1 + sgn * d), ref * (1 - sgn * d)
    d3, d2 = 10 ** rng.uniform(4.5, 6.8), 10 ** rng.uniform(4.5, 6.8)
    liq = int(math.sqrt((d3 / 2 / eth * 1e18) * (d3 / 2 * 1e6)))
    t = (_tick_for_price(p3) // 10) * 10
    win = LocalTickWindow(
        ticks={},
        min_observed_tick=t - half_width,
        max_observed_tick=t + half_width,
        tick_spacing=10,
        fee_pips=500,
        initialized=True,
        init_reason="OK",
        sqrt_price_x96=get_sqrt_ratio_at_tick(t),
        tick=t,
        liquidity=liq,
    )
    r0 = int(d2 / 2 / eth * 1e18)
    s2 = SimpleNamespace(reserve0=r0, reserve1=int(r0 * p2), sqrt_price_x96=None, tick=None, liquidity=None, block_number=1)
    s3 = SimpleNamespace(reserve0=None, reserve1=None, sqrt_price_x96=get_sqrt_ratio_at_tick(t), tick=t, liquidity=liq, block_number=1)
    m2 = {"pool": _P2, "token0": WETH_ADDR, "token1": USDG_ADDR, "fee": 30, "factory": "0xf1", "is_v3": False, "is_v4": False}
    m3 = {"pool": _P3, "token0": WETH_ADDR, "token1": USDG_ADDR, "fee": 500, "tickSpacing": 10, "factory": "0xf2", "is_v3": True, "is_v4": False}
    return win, s2, s3, m2, m3, p3 < p2


def _estimate(win, s2, s3, m2, m3, cheap_is_v3, **kw):
    sig = SimpleNamespace(
        pair=(WETH_ADDR, USDG_ADDR),
        pool_cheap=_P3 if cheap_is_v3 else _P2,
        pool_expensive=_P2 if cheap_is_v3 else _P3,
    )
    mc, me = (m3, m2) if cheap_is_v3 else (m2, m3)
    args = dict(
        eth_price_usd=3000.0,
        flashloan_cap_wei_by_asset=None,
        v2_fee_table=_FEE_TABLE,
        base_fee_wei=int(0.1e9),
        median_gas_used=300000,
    )
    args.update(kw)
    return local_prescreen_estimate(sig, mc, me, {_P3: s3, _P2: s2}, {_P3: win}, **args)


def test_KILLER_A7_grid_net_usd_is_populated_and_includes_tax():
    """Kills M12 (grid_net_usd never recorded) and M13 (tax ignored in grid_net_usd)."""
    rng = random.Random(5)
    win, s2, s3, m2, m3, ch = _build_case(rng, 1000)
    import tools.shadow.quote as quote_mod

    orig = quote_mod.lookup_cached_tax_status
    quote_mod.lookup_cached_tax_status = lambda **kw: SimpleNamespace(status="KNOWN", total_deficit_bps=50.0)
    try:
        r = _estimate(win, s2, s3, m2, m3, ch)
    finally:
        quote_mod.lookup_cached_tax_status = orig
    assert r.ok and r.grid_net_usd
    ok_pts = [k for k, v in r.grid_evals.items() if v[0] is not None]
    assert set(r.grid_net_usd) == set(ok_pts)
    from tools.shadow.sizing import compute_net_profit_usd, quote_units_to_usd

    for (d, sz) in ok_pts:
        gross = r.grid_evals[(d, sz)][0]
        q = QuoteResult(
            ok=True,
            reason="OK",
            size_quote_units=sz,
            direction=d,
            gross_profit_quote_units=gross,
            tok_quote=USDG_ADDR,
            tok_base=WETH_ADDR,
            tok_quote_decimals=6,
        )
        tax = quote_units_to_usd(sz, 6, USDG_ADDR, 3000.0) * 50.0 / 10000.0
        exp = compute_net_profit_usd(
            quote=q,
            eth_price_usd=3000.0,
            base_fee_wei=int(0.1e9),
            flashloan_cap_wei_by_asset={},
            tax_cost_usd=tax,
            median_gas_used=300000,
        ).net_profit_usd
        assert r.grid_net_usd[(d, sz)] == pytest.approx(exp, rel=1e-12)
    assert r.grid_net_usd[(r.best_dir, r.best_size)] == pytest.approx(r.best_net_usd, rel=1e-12)


def _real_order(want_partial: bool):
    rng = random.Random(2)
    for _ in range(600):
        win, s2, s3, m2, m3, ch = _build_case(rng, rng.choice([20, 50, 100, 300, 1000]))
        r = _estimate(win, s2, s3, m2, m3, ch)
        if not (r.ok and r.best_net_usd and r.best_net_usd > 0):
            continue
        if want_partial and not (r.partial_grid_reason is not None and is_partial_grid_interior(r)):
            continue
        if not want_partial and r.partial_grid_reason is not None:
            continue
        cfg = PipelineConfig(
            quote_mode="local2",
            eth_price_usd=3000.0,
            base_fee_wei=int(0.1e9),
            median_gas_used=300000,
            v2_fee_table=_FEE_TABLE,
            min_net_profit_usd=-1e18,
            local2_microbatch=False,
        )
        pipe = SignalPipeline(watchlist={_P2: m2, _P3: m3}, client=MagicMock(), writer=MagicMock(), config=cfg)
        try:
            pipe.local_state_store.windows[_P3] = win
            pipe.store.states[_P2], pipe.store.states[_P3] = s2, s3
            sig = SimpleNamespace(
                pair=(WETH_ADDR, USDG_ADDR),
                pool_cheap=(_P3 if ch else _P2),
                pool_expensive=(_P2 if ch else _P3),
                block_number=1,
                gap_bps=10,
                hurdle_bps=1,
                excess_bps=9,
                warmup=False,
            )
            mc, me = (m3, m2) if ch else (m2, m3)
            o = pipe._execute_local2_estimate_and_order(
                sig, mc, me, {"blockHash": "0x" + "ab" * 32, "logIndex": "0x1"}, None, 0.0, {}
            )
            return o, pipe.stats.local2_partial_grid_interior_trusted
        finally:
            pipe.close()
    raise AssertionError("no suitable synthetic market found")


def test_FIX_Aobs_interior_orders_are_flagged_full_grid_orders_keep_their_wire_shape():
    """Kills N11 (order JSON flag removed) and N12 (order property removed):
    Verifies that real finalize path flags interior orders and leaves full grid orders untouched."""
    o, n = _real_order(True)
    assert o is not None and n == 1
    assert getattr(o, "local2_partial_grid_interior", False) is True
    assert json.loads(o.to_json_line()).get("local2_partial_grid_interior") is True

    o2, n2 = _real_order(False)
    assert o2 is not None and n2 == 0
    assert getattr(o2, "local2_partial_grid_interior", False) is False
    assert "local2_partial_grid_interior" not in json.loads(o2.to_json_line())

    assert "local2_partial_grid_interior" not in {f.name for f in fields(ShadowOrder)}


# ---------------------------------------------------------------------------
# Task B: V2 Fee Table Additions
# ---------------------------------------------------------------------------

def test_v2_fee_table_0xc802_zero_fee():
    """Factory 0xc802a440... has fee=0 bps and is verified."""
    path = Path("config/v2_fee_table.toml")
    with open(path, "rb") as f:
        table = tomllib.load(f)
    f_meta = table["factories"].get("0xc802a440559cee8a66e2023403d34be9084a720e")
    assert f_meta is not None
    assert f_meta["fee_numerator"] == 0
    assert f_meta["fee_denominator"] == 10000
    assert f_meta["verified"] is True

    # Real registry pool for 0xc802: 0x7b1fb27b472730d6bde5b857393acdb00af72d37
    pool_meta = {
        "pool": "0x7b1fb27b472730d6bde5b857393acdb00af72d37",
        "factory": "0xc802a440559cee8a66e2023403d34be9084a720e",
        "is_v2": True,
        "is_v3": False,
        "is_v4": False,
    }
    res = fee_bps_for(pool_meta, v2_fee_table=table["factories"])
    assert res.ok is True
    assert res.fee_bps == 0.0
    assert res.fee_status == "VERIFIED"


def test_v2_fee_table_0xa95d_25bps():
    """Factory 0xa95da9b9... has fee=25 bps and is verified."""
    path = Path("config/v2_fee_table.toml")
    with open(path, "rb") as f:
        table = tomllib.load(f)
    f_meta = table["factories"].get("0xa95da9b9fcef09a07f99444fe9304457d6ecdcca")
    assert f_meta is not None
    assert f_meta["fee_numerator"] == 25
    assert f_meta["fee_denominator"] == 10000
    assert f_meta["verified"] is True

    # Real registry pool for 0xa95d: 0x2283688c7f3562b8e2ba5395a41dff31c5c94fa9
    pool_meta = {
        "pool": "0x2283688c7f3562b8e2ba5395a41dff31c5c94fa9",
        "factory": "0xa95da9b9fcef09a07f99444fe9304457d6ecdcca",
        "is_v2": True,
        "is_v3": False,
        "is_v4": False,
    }
    res = fee_bps_for(pool_meta, v2_fee_table=table["factories"])
    assert res.ok is True
    assert res.fee_bps == 25.0
    assert res.fee_status == "VERIFIED"


# ---------------------------------------------------------------------------
# Task C: Unsupported V3 Variants Registry
# ---------------------------------------------------------------------------

def test_unsupported_v3_variants_loaded():
    """All variant factories and pools are registered, derived dynamically from config file."""
    variants = load_unsupported_v3_variants()
    with open(DEFAULT_UNSUPPORTED_V3_VARIANTS_PATH, "rb") as f:
        data = tomllib.load(f)
    expected_pools = {str(p).strip().lower() for p in data.get("pools", [])}
    assert variants.pools == expected_pools

    expected_factories = {
        "0x16494a80e08bcb9285d87b67149d7b01774d82f8",
        "0xf03875b5ec5eac83cab83a6c2ab17844304aa7a0",
        "0x21fd9ab06cc927e66013e89b045c26b3ede7bb20",
        "0x28a57a4000049ccb5a2f272dcb5483bc692f304e",
        "0x10253594a832f967994b44f33411940533302acb",
        "0x43b2bf9f33036a02fc7a00935571c2a6b0108e66",
        "0x6fdf38f92ead1adfc04b73aaa947ab254f6c0916",
        "0x10f7d1ef77f58181484936170430df13539c5162",
    }
    assert expected_factories.issubset(variants.factories)

    # Check match by factory
    meta = {
        "is_v3": True,
        "is_v4": False,
        "factory": "0x21fd9ab06cc927e66013e89b045c26b3ede7bb20",
        "pool": "0x0907be085e82c08a77d6277731ec7a16e08f90e9",
    }
    assert variants.match(meta) == "0x21fd9ab06cc927e66013e89b045c26b3ede7bb20"

    # Check non-v3 pool is never matched
    v2_meta = {
        "is_v2": True,
        "is_v3": False,
        "is_v4": False,
        "factory": "0x21fd9ab06cc927e66013e89b045c26b3ede7bb20",
    }
    assert variants.match(v2_meta) is None


# ---------------------------------------------------------------------------
# Task D: Bootstrap Speedup & Hot Score Prioritization
# ---------------------------------------------------------------------------

def _drive_run_session(extra_args):
    tmp = Path(tempfile.mkdtemp())
    for n in ("reg.json", "liq.json", "sec.json"):
        (tmp / n).write_text("{}")
    args = build_parser().parse_args([
        "--registry-file", str(tmp / "reg.json"), "--liquidity-state-file", str(tmp / "liq.json"),
        "--out", str(tmp / "out.jsonl"), "--secrets-file", str(tmp / "sec.json"), "--max-runtime-seconds", "1",
        "--cu-budget", "1", "--eth-price-usd", "2700.0", "--block-clock", "newheads"] + list(extra_args))
    rec, undo = {}, []

    def patch(obj, name, val):
        undo.append((obj, name, getattr(obj, name)))
        setattr(obj, name, val)

    patch(runner_mod, "build_runtime_watchlist", lambda *a, **kw: ({}, {"after_prune": {"pricing_ref_pools": 1}}))
    patch(runner_mod, "load_v2_fee_table", lambda *a, **kw: {})
    patch(runner_mod, "load_default_gas_estimate", lambda *a, **kw: (150000, "default"))
    patch(runner_mod, "load_provider_config", lambda *a, **kw: SimpleNamespace(ws_url="ws://127.0.0.1:8546"))

    class FakeClient:
        request_count = 0

        def stats(self):
            return {}

    patch(runner_mod, "JsonRpcHttpClient", lambda *a, **kw: FakeClient())
    orig_rl = runner_mod.RpcRateLimiter

    def spy_rl(*a, **kw):
        rec["bootstrap_max_rps"] = kw.get("bootstrap_max_rps")
        return orig_rl(*a, **kw)

    patch(runner_mod, "RpcRateLimiter", spy_rl)

    class FakeFeed:
        message_counts = {}

        async def run_forever(self, max_runtime_seconds=None):
            pass

        def is_alive(self):
            return True

        def stats(self):
            return {}

        def health(self):
            return {"healthy": True}

    patch(runner_mod, "WsFeedRunner", lambda *a, **kw: FakeFeed())
    orig_init = runner_mod.SignalPipeline.__init__

    def spy_init(self, *a, **kw):
        rec["config"] = kw.get("config")
        orig_init(self, *a, **kw)

    patch(runner_mod.SignalPipeline, "__init__", spy_init)
    try:
        rec["ret"] = run_session(args, hooks=SessionHooks(on_started=lambda p, l: None))
    finally:
        for obj, name, old in reversed(undo):
            setattr(obj, name, old)
    return rec


def test_KILLER_A5_runner_defaults_policy_and_bootstrap_rps():
    """Kills M7/M8/M9: Effective values after run_session(), executing real runner logic."""
    r = _drive_run_session(["--quote-mode", "local2"])
    assert r["config"].local2_partial_grid_policy == "interior" and r["bootstrap_max_rps"] == 10.0
    assert r["config"].unsupported_v3_variants is not None  # C1 checked

    r = _drive_run_session([])
    assert r["config"].local2_partial_grid_policy == "strict" and r["bootstrap_max_rps"] == 4.0
    assert r["config"].unsupported_v3_variants is None

    r = _drive_run_session(["--quote-mode", "local2", "--rpc-bootstrap-max-rps", "4", "--local2-partial-grid-policy", "strict"])
    assert r["config"].local2_partial_grid_policy == "strict" and r["bootstrap_max_rps"] == 4.0

    r = _drive_run_session(["--rpc-bootstrap-max-rps", "7.5"])
    assert r["bootstrap_max_rps"] == 7.5


def test_FIX_C2_is_unsupported_exists_and_v2_guard_branch_is_live(tmp_path: Path):
    """Kills N8: UnsupportedV3Variants.is_unsupported exists and V2 guard branch in pipeline is live."""
    from tools.shadow.test_local2 import POOL_A, POOL_B, _sync_log
    from tools.test_shadow_local2_r2 import _make_v3_setup, _mk_pipe

    assert UnsupportedV3Variants(pools=frozenset({"0x" + "ab" * 20})).is_unsupported("0x" + "AB" * 20)
    orig = lq.local_prescreen_estimate
    lq.local_prescreen_estimate = lambda **kw: orig(**{**kw, "unsupported_v3_variants": None})
    out = {}
    try:
        for label, listed in (("ctl", None), ("lst", lambda b: [b])):
            sub_dir = tmp_path / label
            sub_dir.mkdir()
            over: Dict[str, Any] = {"executor_version": "v2"}
            if listed:
                over["unsupported_v3_variants"] = UnsupportedV3Variants(pools=frozenset(p.lower() for p in listed(POOL_B)))
            pipe = _mk_pipe(sub_dir, **over)
            try:
                _make_v3_setup(pipe)
                orders = pipe.handle_log(_sync_log(POOL_A, 100, 10 * 10 ** 18, 25_000 * 10 ** 6, "0x1", 1), 1)
                assert len(orders) == 1
                out[label] = (orders[0].guard_status, orders[0].arb_executor_v2_calldata)
            finally:
                pipe.close()
    finally:
        lq.local_prescreen_estimate = orig

    assert "ALGEBRA_POOL" not in out["ctl"][0]
    assert out["lst"][0].startswith("ALGEBRA_POOL:") and out["lst"][1] == ""


def test_eager_bootstrap_hot_score_prioritization():
    """When pools have signals, the eager bootstrap queue pops the pool with higher hot score first."""
    p1 = "0x1111111111111111111111111111111111111111"
    p2 = "0x2222222222222222222222222222222222222222"
    p3 = "0x3333333333333333333333333333333333333333"

    cfg = PipelineConfig(quote_mode="local2")
    pipe = SignalPipeline(
        watchlist={p: {"pool": p, "is_v3": True, "token0": "0x01", "token1": "0x02"} for p in (p1, p2, p3)},
        client=MagicMock(),
        writer=MagicMock(),
        config=cfg,
    )
    pipe.close()

    pipe._bootstrap_queue = queue.Queue(maxsize=100)
    pipe._eager_todo = [{"pool": p1}, {"pool": p2}, {"pool": p3}]

    # Initially FIFO: p1 has index 0
    # Now simulate signals: p3 has 5 signals, p2 has 2 signals
    pipe._pool_signal_counts[p3] = 5
    pipe._pool_last_signal_time[p3] = 100.0
    pipe._pool_signal_counts[p2] = 2
    pipe._pool_last_signal_time[p2] = 50.0

    popped = []
    pipe._current_feed_head = lambda: 123456
    pipe._request_window_async = lambda pmeta, current_block=None: popped.append(pmeta["pool"])

    pipe._pump_eager_bootstrap_queue()

    # The order popped should be p3 (score 5), p2 (score 2), p1 (score 0)
    assert popped == [p3, p2, p1]


def test_KILLER_D2_signal_detection_feeds_the_hot_score_counters(tmp_path: Path):
    """Kills M11: Verifies that real signals from handle_log increment pool signal counts."""
    from tools.shadow.test_local2 import POOL_A, POOL_B, _sync_log
    from tools.test_shadow_local2_r2 import _make_v3_setup, _mk_pipe

    pipe = _mk_pipe(tmp_path)
    try:
        _make_v3_setup(pipe)
        orders = pipe.handle_log(_sync_log(POOL_A, 100, 10 * 10 ** 18, 25_000 * 10 ** 6, "0x1", 1), 1)
        assert len(orders) == 1
        assert pipe._pool_signal_counts.get(canonical_pool_key(POOL_A)) == 1
        assert pipe._pool_signal_counts.get(canonical_pool_key(POOL_B)) == 1
        assert pipe._pool_last_signal_time.get(canonical_pool_key(POOL_A), 0.0) > 0.0
    finally:
        pipe.close()


# ---------------------------------------------------------------------------
# Task E: MISSING_BASE_FEE backoff retry and startup refresh
# ---------------------------------------------------------------------------

def test_market_refs_startup_refresh_local2():
    """Under quote_mode local2 with base_fee_wei=None, the first refresh fires immediately."""
    cfg = PipelineConfig(quote_mode="local2", base_fee_wei=None, eth_price_usd=None)
    pipe = SignalPipeline(watchlist={}, client=MagicMock(), writer=MagicMock(), config=cfg)
    try:
        assert pipe._last_market_refs_refresh_monotonic is None
    finally:
        pipe.close()


def test_market_refs_backoff_retry_on_failure():
    """Market refs refresh uses exponential backoff (2s, 4s, 8s... max 60s) on failure and resets on success."""
    cfg = PipelineConfig(
        quote_mode="local2",
        base_fee_wei=None,
        eth_price_usd=3000.0,
        market_refs_refresh_interval_seconds=60.0,
    )
    client = MagicMock()
    # 1. First attempt fails
    client.call_raw.return_value = {"ok": False, "error": "rate limit"}
    pipe = SignalPipeline(watchlist={}, client=client, writer=MagicMock(), config=cfg)
    try:
        t0 = 1000.0
        pipe._maybe_refresh_market_refs(now_monotonic=t0)
        assert pipe.stats.market_refs_refresh_failed == 1
        assert pipe.config.base_fee_wei is None
        assert pipe._market_refs_next_interval_s == 2.0
        assert pipe._market_refs_backoff_s == 4.0

        # Attempt after 1.0s -> should skip (interval is 2.0s)
        pipe._maybe_refresh_market_refs(now_monotonic=t0 + 1.0)
        assert pipe.stats.market_refs_refresh_failed == 1

        # Attempt after 2.1s -> should fire and fail again
        client.call_raw.return_value = {"ok": False, "error": "rate limit"}
        pipe._maybe_refresh_market_refs(now_monotonic=t0 + 2.1)
        assert pipe.stats.market_refs_refresh_failed == 2
        assert pipe._market_refs_next_interval_s == 4.0
        assert pipe._market_refs_backoff_s == 8.0

        # Attempt after 4.0s (t0 + 6.1s) -> should skip
        pipe._maybe_refresh_market_refs(now_monotonic=t0 + 5.0)
        assert pipe.stats.market_refs_refresh_failed == 2

        # Attempt after 6.2s -> should fire and succeed
        client.call_raw.return_value = {"ok": True, "result": hex(100_000_000)}
        pipe._maybe_refresh_market_refs(now_monotonic=t0 + 6.2)
        assert pipe.stats.market_refs_refreshed == 1
        assert pipe.config.base_fee_wei == 100_000_000
        # Backoff reset to 2.0s, interval reset to None (uses standard 60.0s)
        assert pipe._market_refs_next_interval_s is None
        assert pipe._market_refs_backoff_s == 2.0

        # Next check at t0 + 10.0s -> should skip because standard 60s is in effect
        pipe._maybe_refresh_market_refs(now_monotonic=t0 + 10.0)
        assert pipe.stats.market_refs_refreshed == 1
    finally:
        pipe.close()


def test_missing_base_fee_fails_closed_no_default_estimate():
    """When base_fee_wei is None, local_prescreen_estimate must return MISSING_BASE_FEE (fail closed),
    never falling back to any default base fee."""
    rng = random.Random(42)
    win, s2, s3, m2, m3, ch = _build_case(rng, 1000)
    res = _estimate(win, s2, s3, m2, m3, ch, base_fee_wei=None)
    assert res.ok is False
    assert res.reason == "MISSING_BASE_FEE"


def test_FIX_MBF2_backoff_schedule_cap_reset_and_fail_closed_sync_path():
    """Kills N3 (backoff has no 60s cap) and N7 (writes default base fee on failure):
    Verifies exponential backoff sequence [2, 4, 8, 16, 32, 60], 60s cap, fail closed, and reset on success."""
    cfg = PipelineConfig(quote_mode="local2", base_fee_wei=None, eth_price_usd=3000.0)
    client = MagicMock()
    pipe = SignalPipeline(watchlist={}, client=client, writer=MagicMock(), config=cfg)
    try:
        client.call_raw.return_value = {"ok": False, "error": "persistent failure"}
        t, fired = 1000.0, []
        for step in range(0, 400):
            before = client.call_raw.call_count
            pipe._maybe_refresh_market_refs(now_monotonic=t + step)
            if client.call_raw.call_count > before:
                fired.append(step)
            assert pipe.config.base_fee_wei is None
        gaps = [b - a for a, b in zip(fired, fired[1:])]
        assert gaps[:6] == [2, 4, 8, 16, 32, 60] and set(gaps[5:]) == {60}, gaps
        assert len(fired) <= 12

        # Success resets backoff and interval
        client.call_raw.return_value = {"ok": True, "result": hex(10 ** 8)}
        pipe._maybe_refresh_market_refs(now_monotonic=t + fired[-1] + 61)
        assert pipe.config.base_fee_wei == 10 ** 8 and pipe._market_refs_next_interval_s is None and pipe._market_refs_backoff_s == 2.0
        n = client.call_raw.call_count
        pipe._maybe_refresh_market_refs(now_monotonic=t + fired[-1] + 61 + 30)
        assert client.call_raw.call_count == n
    finally:
        pipe.close()


def test_market_refs_rpc_mode_failure_keeps_baseline_interval():
    """R1: Under default rpc mode, failure does NOT use short backoff, keeping baseline 60s retry cadence."""
    cfg = PipelineConfig(quote_mode="rpc", market_refs_refresh_interval_seconds=60.0)
    client = MagicMock()
    client.call_raw.return_value = {"ok": False, "error": "rate limit"}
    pipe = SignalPipeline(watchlist={}, client=client, writer=MagicMock(), config=cfg)
    try:
        t0 = pipe._last_market_refs_refresh_monotonic + 60.0
        pipe._maybe_refresh_market_refs(now_monotonic=t0)
        assert client.call_raw.call_count == 1
        assert pipe.stats.market_refs_refresh_failed == 1
        assert pipe._market_refs_next_interval_s is None
        # Attempt at t0 + 2.5s should NOT fire under rpc mode
        pipe._maybe_refresh_market_refs(now_monotonic=t0 + 2.5)
        assert client.call_raw.call_count == 1
        # Attempt at t0 + 60.1s should fire
        pipe._maybe_refresh_market_refs(now_monotonic=t0 + 60.1)
        assert client.call_raw.call_count == 2
    finally:
        pipe.close()


def test_market_refs_zero_or_negative_gas_price_fails_closed():
    """R2: When eth_gasPrice returns 0x0 or <= 0, treat as failure: do not write base_fee_wei,
    increment market_refs_nonpositive_gas_price, and enter backoff."""
    for bad_res in ("0x0", "0x00", 0, -1):
        cfg = PipelineConfig(quote_mode="local2", base_fee_wei=None)
        client = MagicMock()
        client.call_raw.return_value = {"ok": True, "result": bad_res}
        pipe = SignalPipeline(watchlist={}, client=client, writer=MagicMock(), config=cfg)
        try:
            pipe._maybe_refresh_market_refs(now_monotonic=1000.0)
            assert pipe.config.base_fee_wei is None
            assert pipe.stats.market_refs_nonpositive_gas_price == 1
            assert pipe.stats.market_refs_refresh_failed == 1
            assert pipe._market_refs_next_interval_s == 2.0
        finally:
            pipe.close()
