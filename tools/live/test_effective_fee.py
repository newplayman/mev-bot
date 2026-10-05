#!/usr/bin/env python3
"""
tools/live/test_effective_fee.py -- Tests for effective fee hurdle, residual margin cap,
and V3 dynamic fee margin (Forensics 2026-10-05 revert fix).
"""
import copy
import json
import math
import queue
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict
from unittest.mock import MagicMock, patch

import pytest

from tools.live.arbplan import ArbPlan, build_guards_for_plan
from tools.live.live_plan import (
    LivePlanConfig,
    PLAN_GUARD_RESIDUAL_NONPOSITIVE,
    PLAN_MIN_EFFECTIVE_EXCESS,
    PLAN_MIN_PROFIT_UNREACHABLE,
    build_live_plan,
)
from tools.live.live_runner import RunnerConfig, validate_config
from tools.live.range_guard import compute_v2_reserves_box, compute_v3_v4_bounds
from tools.shadow.local_state import LocalStateStore, LocalTickWindow
from tools.shadow.pipeline import PipelineConfig, PipelineStats, SignalPipeline

# Forensic data from block 80507010
FORENSIC_ORDER: Dict[str, Any] = {
    "target_block": 80507010,
    "direction": 1,
    "flashloan_amount_wei": 300000000,
    "size_in_wei": 300000000,
    "tokenQuote": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
    "tokenBase": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
    "pair_token0": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
    "pair_token1": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
    "pool_cheap": "0x16679e2ac1a798865ecf1c1639e67693ddb1c220",
    "pool_expensive": "0xd313d79d9d6a714e7bdf02fc42a2c27ede7e51928ffd605126fe9e1192630cf8",
    "quote_raw_gross_profit_quote_units": 101150,
    "quote_raw_leg1_out": 110993144425259478,
    "quote_raw_leg2_out": 300101150,
    "gap_bps": 41.090022121312124,
    "hurdle_bps": 30.83,
    "excess_bps": 10.260022121312126,
    "guard_status": "OK",
    "guard_observed": [
        {
            "block": 80507010,
            "kind": 2,
            "log_index": 265,
            "pool": "0x16679e2ac1a798865ecf1c1639e67693ddb1c220",
            "value": 4118796190321871394695930,
        },
        {
            "block": 80507007,
            "kind": 3,
            "log_index": 0,
            "pool": "0xd313d79d9d6a714e7bdf02fc42a2c27ede7e51928ffd605126fe9e1192630cf8",
            "value": 4127249586796456089257653,
        },
    ],
    "arb_plan": {
        "amountIn": 300000000,
        "deadline": 1791174866,
        "direction": 1,
        "legA": "0x16679e2ac1a798865ecf1c1639e67693ddb1c220",
        "legB": "0x00000000000000000000000000000000000000000000000000000000000000000000000000000000000000005fc5360d0400a0fd4f2af552add042d716f1d1680000000000000000000000000000000000000000000000000000000000000bb8000000000000000000000000000000000000000000000000000000000000003c0000000000000000000000000000000000000000000000000000000000000000",
        "maxBlockNumber": 80507012,
        "minProfit": 71534,
        "tokenBase": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
        "tokenQuote": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
    },
}


def test_effective_fee_hurdle_in_pipeline():
    """Requirement 1: effective-fee-hurdle updates hurdle_bps and excess_bps to match quote effective fee."""
    from unittest.mock import MagicMock

    p = SignalPipeline.__new__(SignalPipeline)
    p.config = PipelineConfig(
        effective_fee_hurdle="off",
        base_fee_wei=20126000,
        eth_price_usd=2705.0,
        min_net_profit_usd=0.0,
        emit_arbplan=False,
    )
    p.stats = PipelineStats()
    p.last_market_refs = {}
    p.late_log_tracker = MagicMock(enabled=False)
    p.on_order = None
    p.governor = None
    p.writer = MagicMock()
    p._s8_order_fields = MagicMock(return_value={})
    p._count_lag_raw = MagicMock()
    p._register_closing_watch = MagicMock()
    p._write_order = MagicMock()
    p._evaluate_governor = MagicMock()

    class DummySignal:
        block_number = 80507010
        pair = ("0x0bd7d308f8e1639fab988df18a8011f41eacad73", "0x5fc5360d0400a0fd4f2af552add042d716f1d168")
        pool_cheap = "0x16679e2ac1a798865ecf1c1639e67693ddb1c220"
        pool_expensive = "0xd313d79d9d6a714e7bdf02fc42a2c27ede7e51928ffd605126fe9e1192630cf8"
        hurdle_bps = 30.83
        gap_bps = 41.09
        excess_bps = 10.26

    class DummyQuote:
        ok = True
        reason = ""
        tok_quote = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
        tok_base = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
        direction = 1
        size_quote_units = 300000000
        gross_profit_quote_units = 101150
        tok_quote_decimals = 6
        fee_pips_leg1 = 82
        fee_pips_leg2 = 3499
        model_cheap = 1
        model_expensive = 3

    meta_cheap = {"is_v3": True, "fee": 82}
    meta_exp = {
        "is_v4": True,
        "fee": 3000,
        "token0": "0x0000000000000000000000000000000000000000",
        "token1": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        "tickSpacing": 60,
        "hooks": "0x0000000000000000000000000000000000000000",
    }

    # 1. off mode: hurdle and excess unchanged
    order_off = p._finalize_quote_result(
        DummySignal(), meta_cheap, meta_exp, 1791174746.0, DummyQuote(), 0.1, 0, 0
    )
    assert order_off is not None
    assert math.isclose(order_off.hurdle_bps, 30.83, rel_tol=1e-5)
    assert math.isclose(order_off.excess_bps, 10.26, rel_tol=1e-5)
    assert p.stats.fee_hurdle_mismatch == 0

    # 2. on mode: hurdle becomes (82 + 3499) / 100 = 35.81 bps, excess drops by ~4.98 bps
    p.config = PipelineConfig(
        effective_fee_hurdle="on",
        base_fee_wei=20126000,
        eth_price_usd=2705.0,
        min_net_profit_usd=0.0,
        emit_arbplan=False,
    )
    order_on = p._finalize_quote_result(
        DummySignal(), meta_cheap, meta_exp, 1791174746.0, DummyQuote(), 0.1, 0, 0
    )
    assert order_on is not None
    assert math.isclose(order_on.hurdle_bps, 35.81, rel_tol=1e-5)
    assert math.isclose(order_on.excess_bps, 41.09 - 35.81, rel_tol=1e-5)
    assert p.stats.fee_hurdle_mismatch == 1


def test_v3_onchain_fee_margin():
    """Requirement 2: LocalTickWindow effective_onchain_fee_pips includes margin_pips."""
    win = LocalTickWindow(
        fee_pips=82,
        onchain_fee_margin_pips=20,
    )
    # Default without onchain fee read: effective fee is None
    assert win.effective_onchain_fee_pips is None

    # Set onchain fee to 96 (like block 80507009)
    win.onchain_fee_pips = 96
    assert win.effective_onchain_fee_pips == 116  # 96 + 20


def test_forensics_regression_block_80507010():
    """Requirement 5: Forensics regression test for block 80507010 order."""
    s0_v4 = 4127249586796456089257653
    adverse_frac = 0.5
    fav_bps = 500.0

    # 1. Baseline off mode: excess is 10.26 bps, guard tolerance is 5.13 bps
    excess_off = 10.260022
    lo_off, hi_off = compute_v3_v4_bounds(
        s0_v4, zero_for_one=True, excess_bps=excess_off, adverse_frac=adverse_frac, favorable_bps=fav_bps
    )
    assert lo_off == 4126190809201518427832345

    # Drift of -5.1 bps in price (adverse for zero_for_one)
    s_drift = int(Decimal(str(s0_v4)) * Decimal(str(math.sqrt(1 - 5.1 / 10000))))
    assert lo_off <= s_drift <= hi_off, "off mode guard must pass the -5.1 bps drift (reproducing the revert bug)"

    # 2. On mode with effective fee and residual cap
    # Effective fee: excess drops to 5.28 bps
    excess_on = 41.090022 - 35.81  # 5.28 bps

    # Residual margin calculation:
    # gross = 101,150; minProfit = 71,534; gas_cost ~ 25,851; residual = 3,765
    # residual_bps = 3,765 / 300,000,000 * 10,000 = 0.1255 bps
    # residual_cap_bps = 0.1255 / 2 = 0.0628 bps
    residual_cap = 0.0628
    lo_on, hi_on = compute_v3_v4_bounds(
        s0_v4,
        zero_for_one=True,
        excess_bps=excess_on,
        adverse_frac=adverse_frac,
        favorable_bps=fav_bps,
        residual_cap_bps=residual_cap,
    )
    assert lo_on == 4127236627212406969484235
    # The adverse bandwidth tightened from 5.13 bps to 0.0628 bps
    assert lo_on > lo_off

    # In on mode, the -5.1 bps drift is strictly rejected!
    assert not (lo_on <= s_drift <= hi_on), "on mode guard must reject -5.1 bps drift"


def test_live_plan_residual_cap_and_nonpositive():
    """Requirement 3: build_live_plan caps bandwidth by residual margin, and rejects if residual <= 0."""
    base_order = copy.deepcopy(FORENSIC_ORDER)
    # Set sufficient gross profit so residual > 0 in test 2
    base_order["quote_raw_gross_profit_quote_units"] = 250000
    cfg_base = LivePlanConfig(
        max_amount_in_by_asset={"0x5fc5360d0400a0fd4f2af552add042d716f1d168": 500000000},
        quote_tokens={"0x5fc5360d0400a0fd4f2af552add042d716f1d168": 6},
        executor_version="v2",
        v2_guard_band="profit_band",
        require_base_tax_clear=False,
    )

    # 1. Default (off): builds ok
    cfg_off = copy.copy(cfg_base)
    res_off = build_live_plan(
        base_order,
        l2_head_block=80507010,
        now_unix=1791174746,
        gas_price_wei=20126000,
        eth_usd=2705.0,
        quote_token_usd=1.0,
        cfg=cfg_off,
    )
    assert res_off.ok is True
    assert "residual_cap_bps" not in res_off.breakdown

    # 2. Residual cap on: builds ok with residual_cap_bps populated
    cfg_on = copy.copy(cfg_base)
    object.__setattr__(cfg_on, "v2_guard_residual_cap", "on")
    res_on = build_live_plan(
        base_order,
        l2_head_block=80507010,
        now_unix=1791174746,
        gas_price_wei=20126000,
        eth_usd=2705.0,
        quote_token_usd=1.0,
        cfg=cfg_on,
    )
    assert res_on.ok is True
    assert "residual_cap_bps" in res_on.breakdown
    assert res_on.breakdown["residual_cap_bps"] > 0
    # Guard bandwidth must be bounded by residual_cap_bps and exactly half of residual_bps
    assert res_on.breakdown["residual_cap_bps"] < 10.0
    assert math.isclose(res_on.breakdown["residual_cap_bps"], res_on.breakdown["residual_bps"] / 2.0, rel_tol=1e-5)

    # 3. Residual nonpositive: when gross is barely enough for minProfit but not gas
    order_low_margin = copy.deepcopy(base_order)
    # Required minProfit with gas_limit=700k, gas_price=20126000, eth=2705 is around 60k - 70k.
    # Set gross to exactly minProfit (leaving 0 for gas)
    order_low_margin["quote_raw_gross_profit_quote_units"] = res_on.min_profit_raw
    res_low = build_live_plan(
        order_low_margin,
        l2_head_block=80507010,
        now_unix=1791174746,
        gas_price_wei=20126000,
        eth_usd=2705.0,
        quote_token_usd=1.0,
        cfg=cfg_on,
    )
    assert res_low.ok is False
    assert res_low.reject_code == PLAN_GUARD_RESIDUAL_NONPOSITIVE


def test_v4_effective_fee_includes_protocol_fee():
    """Requirement 1/2: v4_effective_fee_pips includes protocol fee from slot0."""
    from tools.shadow.local_quote import v4_effective_fee_pips

    class FakeWin:
        v4_protocol_fee = 2048500  # 500 pips
        v4_lp_fee = 3000

    fee, src = v4_effective_fee_pips({"fee": 3000}, None, FakeWin(), zero_for_one=True)
    assert fee == 3499
    assert src == "SLOT0"


def test_build_guards_for_plan_residual_cap():
    """Requirement 3: build_guards_for_plan takes residual_cap_bps into account."""
    plan = ArbPlan(
        leg_a=bytes.fromhex("16679e2ac1a798865ecf1c1639e67693ddb1c220"),
        leg_b=bytes.fromhex(FORENSIC_ORDER["arb_plan"]["legB"][2:]),
        token_quote="0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        token_base="0x0bd7d308f8e1639fab988df18a8011f41eacad73",
        direction=1,
        amount_in=300000000,
        min_profit=71534,
        deadline=1791174866,
        max_block_number=80507012,
    )
    observed = FORENSIC_ORDER["guard_observed"]
    # excess=10.0, adverse_frac=0.5 -> 5.0 bps. With residual_cap_bps=0.1 bps, bounds tighten.
    guards_capped = build_guards_for_plan(
        plan, observed, guard_band_mode="profit_band", adverse_frac=0.5,
        favorable_bps=500.0, excess_bps=10.0, residual_cap_bps=0.1,
    )
    guards_nocap = build_guards_for_plan(
        plan, observed, guard_band_mode="profit_band", adverse_frac=0.5,
        favorable_bps=500.0, excess_bps=10.0, residual_cap_bps=None,
    )
    assert guards_capped is not None and guards_nocap is not None
    assert guards_capped[1].lo > guards_nocap[1].lo

    # Test eff_a taking min with residual_cap_bps prevents fallback exact when adverse_frac * excess > 0.10:
    guards_large = build_guards_for_plan(
        plan, observed, guard_band_mode="profit_band", adverse_frac=0.5,
        favorable_bps=500.0, excess_bps=3000.0, max_excess_bps=5000.0,
        residual_cap_bps=50.0,
    )
    # In unmutated code, eff_a = min(1500, 50) = 50 bps <= 0.10 -> use_band = True (lo != hi)
    # If eff_a does not take min, 0.5 * 3000 = 1500 bps > 0.10 -> fallback exact (lo == hi)
    assert guards_large is not None
    assert guards_large[1].lo != guards_large[1].hi


def test_pipeline_min_effective_excess_bps():
    """Requirement 4: SignalPipeline drops order when excess < min_effective_excess_bps."""
    from unittest.mock import MagicMock

    p = SignalPipeline.__new__(SignalPipeline)
    p.config = PipelineConfig(
        effective_fee_hurdle="on",
        min_effective_excess_bps=10.0,  # hurdle=35.81, excess=5.28 < 10.0
        base_fee_wei=20126000,
        eth_price_usd=2705.0,
        min_net_profit_usd=0.0,
        emit_arbplan=False,
    )
    p.stats = PipelineStats()
    p.last_market_refs = {}
    p.late_log_tracker = MagicMock(enabled=False)
    p.on_order = None
    p.governor = None
    p.writer = MagicMock()
    p._s8_order_fields = MagicMock(return_value={})
    p._count_lag_raw = MagicMock()
    p._register_closing_watch = MagicMock()
    p._write_order = MagicMock()
    p._evaluate_governor = MagicMock()

    class DummySignal:
        block_number = 80507010
        pair = ("0x0bd7d308f8e1639fab988df18a8011f41eacad73", "0x5fc5360d0400a0fd4f2af552add042d716f1d168")
        pool_cheap = "0x16679e2ac1a798865ecf1c1639e67693ddb1c220"
        pool_expensive = "0xd313d79d9d6a714e7bdf02fc42a2c27ede7e51928ffd605126fe9e1192630cf8"
        hurdle_bps = 30.83
        gap_bps = 41.09
        excess_bps = 10.26

    class DummyQuote:
        ok = True
        reason = ""
        tok_quote = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
        tok_base = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
        direction = 1
        size_quote_units = 300000000
        gross_profit_quote_units = 101150
        tok_quote_decimals = 6
        fee_pips_leg1 = 82
        fee_pips_leg2 = 3499
        model_cheap = 1
        model_expensive = 3

    meta_cheap = {"is_v3": True, "fee": 82}
    meta_exp = {
        "is_v4": True,
        "fee": 3000,
        "token0": "0x0000000000000000000000000000000000000000",
        "token1": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        "tickSpacing": 60,
        "hooks": "0x0000000000000000000000000000000000000000",
    }

    order = p._finalize_quote_result(
        DummySignal(), meta_cheap, meta_exp, 1791174746.0, DummyQuote(), 0.1, 0, 0
    )
    assert order is None
    assert p.stats.orders_dropped_min_effective_excess == 1


def test_min_effective_excess_bps():
    """Requirement 4: min-effective-excess-bps rejects when excess < X."""
    base_order = copy.deepcopy(FORENSIC_ORDER)
    base_order["excess_bps"] = 5.28

    cfg = LivePlanConfig(
        max_amount_in_by_asset={"0x5fc5360d0400a0fd4f2af552add042d716f1d168": 500000000},
        quote_tokens={"0x5fc5360d0400a0fd4f2af552add042d716f1d168": 6},
        min_effective_excess_bps=6.0,
        require_base_tax_clear=False,
    )

    res = build_live_plan(
        base_order,
        l2_head_block=80507010,
        now_unix=1791174746,
        gas_price_wei=20126000,
        eth_usd=2705.0,
        quote_token_usd=1.0,
        cfg=cfg,
    )
    assert res.ok is False
    assert res.reject_code == PLAN_MIN_EFFECTIVE_EXCESS


def test_config_validation():
    """Test config validation for new flags."""
    base = dict(
        mode="simulate",
        orders_path=None,
        out_dir=Path("/tmp"),
        tax_cache_path=Path("/tmp"),
        executor_version="v2",
        live_fast_path=True,
        v2_guard_replaces_gate=True,
        order_source="external",
    )

    # Valid
    validate_config(RunnerConfig(**base, v2_guard_band="profit_band", v2_guard_residual_cap="on"))
    validate_config(RunnerConfig(**base, min_effective_excess_bps=5.0))
    validate_config(RunnerConfig(**base, effective_fee_hurdle="on"))

    # v2_guard_residual_cap on requires profit_band
    with pytest.raises(Exception):
        validate_config(RunnerConfig(**base, v2_guard_band="exact", v2_guard_residual_cap="on"))

    # min_effective_excess_bps < 0
    with pytest.raises(Exception):
        validate_config(RunnerConfig(**base, min_effective_excess_bps=-1.0))


# ---------------------------------------------------------------------------
# Requirement 1 & 2 additions: Mutants R1-R12, R14-R17 + End-to-end on mode
# ---------------------------------------------------------------------------
FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "shadow_order_80507010.json"


def test_end_to_end_on_mode_and_calldata_guard_bounds():
    """Requirement 2 & R16: End-to-end test from real quote to ShadowOrder to live plan to guard encoding.

    Uses real pool_state_*_pre_quote from block 80507010 forensic row.
    Asserts:
      - cap on rejects with GUARD_RESIDUAL_NONPOSITIVE
      - cap off matches d4a1faa behavior and calldata guard bounds
      - sufficient gross with cap on tightens guard bounds compared to cap off (kills R16)
    """
    from tools.shadow.local_quote import local_quote_two_leg
    from tools.live.arbplan_decode import decode_execute_arb_guarded_calldata

    fx = json.loads(FIXTURE_PATH.read_text())
    st_c_dict = fx["pool_state_cheap_pre_quote"]
    st_e_dict = fx["pool_state_expensive_pre_quote"]
    st_c = SimpleNamespace(**st_c_dict)
    st_e = SimpleNamespace(**st_e_dict)

    tok_quote = fx["arb_plan"]["tokenQuote"]
    tok_base = fx["arb_plan"]["tokenBase"]

    meta_c = {
        "pool": fx["pool_cheap"],
        "is_v3": True,
        "fee": 82,
        "token0": fx["pair_token0"],
        "token1": fx["pair_token1"],
        "tickSpacing": 60,
        "venue": st_c_dict["venue"],
    }
    meta_e = {
        "pool": fx["pool_expensive"],
        "is_v4": True,
        "fee": 3000,
        "token0": "0x0000000000000000000000000000000000000000",
        "token1": fx["pair_token1"],
        "tickSpacing": 60,
        "hooks": "0x0000000000000000000000000000000000000000",
        "venue": "v4",
    }

    win_c = LocalTickWindow(
        fee_pips=82,
        sqrt_price_x96=st_c.sqrt_price_x96,
        tick=st_c.tick,
        liquidity=st_c.liquidity,
        initialized=True,
        min_observed_tick=-887272,
        max_observed_tick=887272,
        tick_spacing=60,
    )
    win_e = LocalTickWindow(
        fee_pips=3000,
        sqrt_price_x96=st_e.sqrt_price_x96,
        tick=st_e.tick,
        liquidity=st_e.liquidity,
        v4_protocol_fee=2048500,
        v4_lp_fee=3000,
        initialized=True,
        min_observed_tick=-887272,
        max_observed_tick=887272,
        tick_spacing=60,
    )
    windows = {fx["pool_cheap"].lower(): win_c, fx["pool_expensive"].lower(): win_e}

    # 1. Real quote
    quote_res, _ = local_quote_two_leg(
        tok_quote, tok_base, fx["size_in_wei"],
        meta_c, meta_e,
        st_c, st_e,
        windows,
        tok_quote_decimals=6,
        direction=fx["direction"],
    )
    assert quote_res.ok is True
    assert quote_res.gross_profit_quote_units == 101150 == fx["quote_raw_gross_profit_quote_units"]
    assert quote_res.leg1_out == 110993144425259478 == fx["quote_raw_leg1_out"]
    assert quote_res.leg2_out == 300101150 == fx["quote_raw_leg2_out"]
    assert quote_res.fee_pips_leg1 == 82
    assert quote_res.fee_pips_leg2 == 3499

    # 2. Pipeline ShadowOrder
    class Signal:
        block_number = fx["target_block"]
        pair = (fx["pair_token0"], fx["pair_token1"])
        pool_cheap = fx["pool_cheap"]
        pool_expensive = fx["pool_expensive"]
        hurdle_bps = fx["hurdle_bps"]
        gap_bps = fx["gap_bps"]
        excess_bps = fx["excess_bps"]

    p = SignalPipeline.__new__(SignalPipeline)
    p.stats = PipelineStats()
    p.last_market_refs = {}
    p.late_log_tracker = MagicMock(enabled=False)
    p.on_order = None
    p.governor = None
    p.writer = MagicMock()
    p._s8_order_fields = MagicMock(return_value={})
    p._count_lag_raw = MagicMock()
    p._register_closing_watch = MagicMock()
    p._write_order = MagicMock()
    p._evaluate_governor = MagicMock()

    # on mode
    p.config = PipelineConfig(
        effective_fee_hurdle="on",
        base_fee_wei=fx["gas_price_wei"],
        eth_price_usd=2705.034872135779,
        min_net_profit_usd=0.0,
        emit_arbplan=False,
    )
    order_on = p._finalize_quote_result(
        Signal(), meta_c, meta_e, fx["detected_at_utc"], quote_res, 0.1, 0, 0
    )
    assert order_on is not None
    assert math.isclose(order_on.hurdle_bps, (82 + 3499) / 100.0, rel_tol=1e-5)
    assert math.isclose(order_on.excess_bps, fx["gap_bps"] - 35.81, rel_tol=1e-5)
    assert p.stats.fee_hurdle_mismatch == 1

    # off mode
    p.config = PipelineConfig(
        effective_fee_hurdle="off",
        base_fee_wei=fx["gas_price_wei"],
        eth_price_usd=2705.034872135779,
        min_net_profit_usd=0.0,
        emit_arbplan=False,
    )
    order_off = p._finalize_quote_result(
        Signal(), meta_c, meta_e, fx["detected_at_utc"], quote_res, 0.1, 0, 0
    )
    assert order_off is not None
    assert math.isclose(order_off.hurdle_bps, fx["hurdle_bps"], rel_tol=1e-5)
    assert math.isclose(order_off.excess_bps, fx["excess_bps"], rel_tol=1e-5)

    # 3. Live plan & Guard calldata
    order_dict_on = copy.deepcopy(fx)
    order_dict_on["hurdle_bps"] = order_on.hurdle_bps
    order_dict_on["excess_bps"] = order_on.excess_bps
    order_dict_on["tokenQuote"] = tok_quote
    order_dict_on["tokenBase"] = tok_base

    cfg_cap_on = LivePlanConfig(
        max_amount_in_by_asset={tok_quote: 500000000},
        quote_tokens={tok_quote: 6},
        executor_version="v2",
        v2_guard_band="profit_band",
        v2_guard_residual_cap="on",
        require_base_tax_clear=False,
    )
    plan_cap_on = build_live_plan(
        order_dict_on,
        l2_head_block=fx["target_block"],
        now_unix=1791174746,
        gas_price_wei=fx["gas_price_wei"],
        eth_usd=2705.034872135779,
        quote_token_usd=1.0,
        cfg=cfg_cap_on,
    )
    assert plan_cap_on.ok is False
    assert plan_cap_on.reject_code == PLAN_GUARD_RESIDUAL_NONPOSITIVE

    # cap off mode matches d4a1faa exactly
    order_dict_off = copy.deepcopy(fx)
    order_dict_off["tokenQuote"] = tok_quote
    order_dict_off["tokenBase"] = tok_base
    cfg_cap_off = LivePlanConfig(
        max_amount_in_by_asset={tok_quote: 500000000},
        quote_tokens={tok_quote: 6},
        executor_version="v2",
        v2_guard_band="profit_band",
        v2_guard_residual_cap="off",
        require_base_tax_clear=False,
    )
    plan_cap_off = build_live_plan(
        order_dict_off,
        l2_head_block=fx["target_block"],
        now_unix=1791174746,
        gas_price_wei=fx["gas_price_wei"],
        eth_usd=2705.034872135779,
        quote_token_usd=1.0,
        cfg=cfg_cap_off,
    )
    assert plan_cap_off.ok is True
    d_off = decode_execute_arb_guarded_calldata(plan_cap_off.calldata)
    guards_off = d_off["guards"]
    assert len(guards_off) == 2
    assert guards_off[0]["lo"] == 4014505941524992110691163
    assert guards_off[0]["hi"] == 4119852528364242662386354
    assert guards_off[1]["lo"] == 4126190809188998080396672
    assert guards_off[1]["hi"] == 4229172331473038165374720

    # Test R16 kill: when residual_cap_bps < adverse_frac * excess_bps, cap on tightens V4 lower bound
    order_dict_tight = copy.deepcopy(order_dict_on)
    # minProfit ~ 87164, gas ~ 38100 -> gross 155264 gives residual_raw ~ 30000 -> residual_bps ~ 1.0 -> residual_cap_bps ~ 0.5 bps < 2.64 bps
    order_dict_tight["quote_raw_gross_profit_quote_units"] = 155264
    plan_cap_tight = build_live_plan(
        order_dict_tight,
        l2_head_block=fx["target_block"],
        now_unix=1791174746,
        gas_price_wei=fx["gas_price_wei"],
        eth_usd=2705.034872135779,
        quote_token_usd=1.0,
        cfg=cfg_cap_on,
    )
    plan_nocap = build_live_plan(
        order_dict_tight,
        l2_head_block=fx["target_block"],
        now_unix=1791174746,
        gas_price_wei=fx["gas_price_wei"],
        eth_usd=2705.034872135779,
        quote_token_usd=1.0,
        cfg=cfg_cap_off,
    )
    assert plan_cap_tight.ok is True and plan_nocap.ok is True
    d_tight = decode_execute_arb_guarded_calldata(plan_cap_tight.calldata)
    d_nocap = decode_execute_arb_guarded_calldata(plan_nocap.calldata)
    guards_tight = d_tight["guards"]
    guards_nocap = d_nocap["guards"]
    # V4 adverse lower bound is strictly tightened by residual cap (4127146... > 4126704...)
    assert guards_tight[1]["lo"] > guards_nocap[1]["lo"]


def test_residual_cap_deducts_gas_and_bps_unit():
    """Mutants R1, R2: residual_raw must deduct gas_cost_raw and residual_bps uses 10000 (bps)."""
    base_order = copy.deepcopy(FORENSIC_ORDER)
    cfg = LivePlanConfig(
        max_amount_in_by_asset={"0x5fc5360d0400a0fd4f2af552add042d716f1d168": 500000000},
        quote_tokens={"0x5fc5360d0400a0fd4f2af552add042d716f1d168": 6},
        executor_version="v2",
        v2_guard_band="profit_band",
        v2_guard_residual_cap="on",
        require_base_tax_clear=False,
    )

    # 1. R1: gross between minProfit and minProfit + gas must be rejected
    # min_profit_raw is ~87164, gas is ~38100. Gross 101150 is > minProfit but < minProfit+gas.
    base_order["quote_raw_gross_profit_quote_units"] = 101150
    res = build_live_plan(
        base_order,
        l2_head_block=80507010,
        now_unix=1791174746,
        gas_price_wei=20126000,
        eth_usd=2705.034872135779,
        quote_token_usd=1.0,
        cfg=cfg,
    )
    assert res.ok is False
    assert res.reject_code == PLAN_GUARD_RESIDUAL_NONPOSITIVE

    # 2. R1 & R2: when gross=300000, residual_bps must match exact formula with gas deducted and factor 10000
    base_order["quote_raw_gross_profit_quote_units"] = 300000
    res2 = build_live_plan(
        base_order,
        l2_head_block=80507010,
        now_unix=1791174746,
        gas_price_wei=20126000,
        eth_usd=2705.034872135779,
        quote_token_usd=1.0,
        cfg=cfg,
    )
    assert res2.ok is True
    gas_cost_raw = (Decimal(str(res2.breakdown["gas_cost_usd_est"])) / Decimal("1.0")) * Decimal(10**6)
    expected_residual_raw = Decimal(300000) - Decimal(res2.breakdown["min_profit_raw"]) - gas_cost_raw
    expected_residual_bps = float((expected_residual_raw / Decimal(300000000)) * Decimal(10000))
    assert math.isclose(res2.breakdown["residual_bps"], expected_residual_bps, rel_tol=1e-5)
    # Unit check: with factor 10000 it is ~5.82 bps; with factor 1000 it would be ~0.582 bps
    assert res2.breakdown["residual_bps"] > 2.0


def test_runner_pre_send_guard_rederive_with_residual_cap(tmp_path):
    """Mutant R3: runner pre-send guard re-derivation must include residual_cap_bps."""
    from tools.live import _live_run_test_support as S
    from tools.live.build_pins import load_build_pins

    order = copy.deepcopy(FORENSIC_ORDER)
    order["quote_raw_gross_profit_quote_units"] = 300000
    order["excess_bps"] = 5.28
    cfg = LivePlanConfig(
        max_amount_in_by_asset={order["tokenQuote"]: 500000000},
        quote_tokens={order["tokenQuote"]: 6},
        executor_version="v2",
        v2_guard_band="profit_band",
        v2_guard_residual_cap="on",
        require_base_tax_clear=False,
    )
    pr = build_live_plan(
        order,
        l2_head_block=80507010,
        now_unix=1791174746,
        gas_price_wei=20126000,
        eth_usd=2705.034872135779,
        quote_token_usd=1.0,
        cfg=cfg,
    )
    assert pr.ok is True

    env = S.Env(tmp_path)
    pins = load_build_pins(version="v2")
    node = S.FakeNode(estimate=600_000, runtime_code=pins.runtime)
    send = S.FakeSend(node)
    runner = env.runner(
        "simulate",
        node,
        send=send,
        executor_version="v2",
        live_fast_path=True,
        v2_guard_replaces_gate=True,
        v2_guard_band="profit_band",
        v2_guard_residual_cap="on",
    )
    ok, why = runner._validate_v2_guarded_calldata(pr, order)
    assert ok is True, f"validation failed: {why}"

    # Mutant R3 kill: if calldata was built with wide band (no cap) but order has residual_cap_bps,
    # the unmutated runner must reject it as 'band too wide'.
    # If mutant R3 drops residual_cap_bps during re-derivation, it would mistakenly accept it!
    cfg_nocap = LivePlanConfig(
        max_amount_in_by_asset={order["tokenQuote"]: 500000000},
        quote_tokens={order["tokenQuote"]: 6},
        executor_version="v2",
        v2_guard_band="profit_band",
        v2_guard_residual_cap="off",
        require_base_tax_clear=False,
    )
    pr_wide = build_live_plan(
        order,
        l2_head_block=80507010,
        now_unix=1791174746,
        gas_price_wei=20126000,
        eth_usd=2705.034872135779,
        quote_token_usd=1.0,
        cfg=cfg_nocap,
    )
    pr_wide.breakdown["residual_cap_bps"] = 0.0628
    ok_wide, why_wide = runner._validate_v2_guarded_calldata(pr_wide, order)
    assert ok_wide is False
    assert "band too wide" in why_wide


def test_quote_and_fraction_margin_signs():
    """Mutants R4, R5: quote margin and _leg_fee_fraction must add (not subtract) onchain_fee_margin_pips."""
    from tools.shadow.local_quote import _leg_fee_fraction, _quote_one_leg

    win = LocalTickWindow(
        fee_pips=82,
        onchain_fee_pips=96,
        onchain_fee_margin_pips=20,
        initialized=True,
        min_observed_tick=-887272,
        max_observed_tick=887272,
        tick_spacing=60,
    )

    # R4: _quote_one_leg
    meta = {
        "pool": "0x16679e2ac1a798865ecf1c1639e67693ddb1c220",
        "is_v3": True,
        "fee": 82,
        "token0": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
        "tickSpacing": 60,
    }
    state = SimpleNamespace(
        sqrt_price_x96=4118796190321871394695930,
        tick=79047,
        liquidity=311347860093268794,
    )
    info = {}
    res = _quote_one_leg(
        meta, state, {meta["pool"].lower(): win},
        token_in="0x0bd7d308f8e1639fab988df18a8011f41eacad73",
        amount_in=1000000,
        v2_fee_table=None,
        info=info,
    )
    assert res.ok is True
    # fee_pips must be 96 + 20 = 116 (not 96 - 20 = 76)
    assert info["fee_pips"] == 116

    # R5: _leg_fee_fraction
    frac = _leg_fee_fraction(meta, None, win, "0x0bd7d308f8e1639fab988df18a8011f41eacad73", None)
    assert frac is not None
    assert math.isclose(frac, 116 / 1_000_000, rel_tol=1e-7)


def test_detection_layer_margins_and_effective_fee():
    """Mutants R6, R7, R8, R17: detection layer margin signs, effective fee block, V4 zfo direction, non-venue margin."""
    from tools.shadow.local_state import LocalStateStore
    from tools.shadow.amm_state import PoolState

    p = SignalPipeline.__new__(SignalPipeline)
    p.config = PipelineConfig(
        effective_fee_hurdle="on",
        v3_onchain_fee_venues=["venue_foo"],
        v3_onchain_fee_margin_pips=20,
        v3_onchain_fee_max_age_s=600.0,
        min_pool_usd_volume=0,
    )
    p.stats = PipelineStats()
    p._hook_models_enabled = False
    p._hook_allowlist_enabled = False
    p._local2_mode = False
    p._slipstream_factories = set()
    p._slipstream_mismatch_pools = set()
    p._fee_computed_vs_registry_mismatch = 0
    p._is_slipstream_pool = lambda meta: False
    p._signal_pool_type_bucket = lambda sig, **kw: "v3/v4"

    pool_a = "0x1111111111111111111111111111111111111111"
    pool_b = "0x2222222222222222222222222222222222222222"

    meta_a = {"pool": pool_a, "is_v3": True, "fee": 100, "venue": "venue_foo", "usd_volume": 100000}
    meta_b = {"pool": pool_b, "is_v4": True, "fee": 3000, "venue": "v4", "usd_volume": 100000, "tickSpacing": 60}
    p.watchlist = {pool_a: meta_a, pool_b: meta_b}
    p._is_v3_onchain_fee_pool = lambda meta: meta.get("venue") == "venue_foo"

    p.local_state_store = LocalStateStore()
    win_a = LocalTickWindow(
        onchain_fee_pips=96,
        fee_last_confirmed_monotonic_ns=10**18,
        initialized=True,
    )
    win_b = LocalTickWindow(
        v4_protocol_fee=2048500,  # 500 pips zfo, 500 pips ofz
        v4_lp_fee=3000,
        initialized=True,
    )
    p.local_state_store.windows[pool_a.lower()] = win_a
    p.local_state_store.windows[pool_b.lower()] = win_b

    st_a = PoolState(pool=pool_a, venue="v3", pair=("0xaaa", "0xbbb"), price=1.0, block_number=1000, tx_hash="0x1", log_index=1, updated_local_monotonic_ns=0, updated_wall_utc=0.0, sqrt_price_x96=10**18, tick=0, liquidity=10**18)
    st_b = PoolState(pool=pool_b, venue="v4", pair=("0xaaa", "0xbbb"), price=1.0, block_number=1000, tx_hash="0x2", log_index=2, updated_local_monotonic_ns=0, updated_wall_utc=0.0, sqrt_price_x96=10**18, tick=0, liquidity=10**18)

    # 1. R6 & R7
    recorded = {}
    with patch("tools.shadow.pipeline.judge_pair", side_effect=lambda **kw: recorded.update(kw)):
        p._try_signal(st_a, st_b, {"blockNumber": 1000})

    # R6: fee_a_bps = 96/100 + 20/100 = 1.16 (if -, it would be 0.76)
    assert math.isclose(recorded["fee_a_bps"], 1.16, rel_tol=1e-5)
    # R7: fee_b_bps = 3499/100 = 34.99 (if disabled, registry fee 3000/100 = 30.0)
    assert math.isclose(recorded["fee_b_bps"], 34.99, rel_tol=1e-5)

    # 2. R8: V4 protocol fee zero_for_one direction
    # protocolFee low 12 bits = zfo (500 pips), high 12 bits = ofz (0 pips)
    win_b.v4_protocol_fee = 500
    recorded.clear()
    with patch("tools.shadow.pipeline.judge_pair", side_effect=lambda **kw: recorded.update(kw)):
        p._try_signal(st_a, st_b, {"blockNumber": 1000})
    # zfo=True -> 500 pips protocol fee -> 3499 pips = 34.99 bps. If flipped to False -> 0 protocol fee -> 30.0 bps.
    assert math.isclose(recorded["fee_b_bps"], 34.99, rel_tol=1e-5)

    # 3. R17: Non-venue V3 pool detection margin
    meta_a_nonvenue = {"pool": pool_a, "is_v3": True, "fee": 100, "venue": "other_venue", "usd_volume": 100000}
    p.watchlist[pool_a] = meta_a_nonvenue
    recorded.clear()
    with patch("tools.shadow.pipeline.judge_pair", side_effect=lambda **kw: recorded.update(kw)):
        p._try_signal(st_a, st_b, {"blockNumber": 1000})
    # fee_a_bps = (win.onchain_fee_pips + margin) / 100 = (96 + 20) / 100 = 1.16. If margin dropped -> 0.96.
    assert math.isclose(recorded["fee_a_bps"], 1.16, rel_tol=1e-5)


def test_range_guard_v2_box_residual_cap():
    """Mutant R9: compute_v2_reserves_box must apply residual_cap_bps to tighten bounds."""
    r0, r1 = 1000000000, 1000000000
    box_capped = compute_v2_reserves_box(
        r0, r1, zero_for_one=True, excess_bps=10.0, adverse_frac=0.5, favorable_bps=500.0, residual_cap_bps=0.5
    )
    box_nocap = compute_v2_reserves_box(
        r0, r1, zero_for_one=True, excess_bps=10.0, adverse_frac=0.5, favorable_bps=500.0, residual_cap_bps=None
    )
    # Capping at 0.5 bps vs 5.0 bps must strictly tighten the adverse boundaries
    assert box_capped[0][1] < box_nocap[0][1]
    assert box_capped[1][0] > box_nocap[1][0]


def test_min_effective_excess_bps_boundary():
    """Mutant R10: min_effective_excess_bps rejects strictly on excess < threshold (not <=)."""
    order = copy.deepcopy(FORENSIC_ORDER)
    order["excess_bps"] = 5.0
    cfg = LivePlanConfig(
        max_amount_in_by_asset={"0x5fc5360d0400a0fd4f2af552add042d716f1d168": 500000000},
        quote_tokens={"0x5fc5360d0400a0fd4f2af552add042d716f1d168": 6},
        min_effective_excess_bps=5.0,
        require_base_tax_clear=False,
    )
    res = build_live_plan(
        order,
        l2_head_block=80507010,
        now_unix=1791174746,
        gas_price_wei=20126000,
        eth_usd=2705.0,
        quote_token_usd=1.0,
        cfg=cfg,
    )
    # Exactly equal: excess (5.0) < min_effective_excess (5.0) is False -> must be accepted!
    assert res.ok is True


def test_gas_cost_raw_scaling_quote_usd_and_decimals():
    """Mutants R11, R12: gas_cost_raw scaling by quote_token_usd and decimals."""
    q = FORENSIC_ORDER["arb_plan"]["tokenQuote"]
    order = copy.deepcopy(FORENSIC_ORDER)
    order["tokenQuote"] = q
    order["tokenBase"] = FORENSIC_ORDER["arb_plan"]["tokenBase"]
    order["size_in_wei"] = 10**18
    order["arb_plan"]["amountIn"] = 10**18
    order["quote_raw_gross_profit_quote_units"] = int(0.05 * 10**18)
    order["excess_bps"] = 10.0

    cfg = LivePlanConfig(
        max_amount_in_by_asset={q: 10**20},
        quote_tokens={q: 18},
        executor_version="v2",
        v2_guard_band="profit_band",
        v2_guard_residual_cap="on",
        require_base_tax_clear=False,
    )
    # quote_token_usd = 2500.0, decimals = 18
    res = build_live_plan(
        order,
        l2_head_block=80507010,
        now_unix=1791174746,
        gas_price_wei=20126000,
        eth_usd=2500.0,
        quote_token_usd=2500.0,
        cfg=cfg,
    )
    # R11: if quote_token_usd is omitted from divisor, gas_cost_raw is 2500x too large, causing residual <= 0
    assert res.ok is True
    # R12: decimals must be 18 (not hardcoded 6).
    gas_usd = Decimal(str(res.breakdown["gas_cost_usd_est"]))
    gas_raw = (gas_usd / Decimal("2500.0")) * Decimal(10**18)
    expected_residual = Decimal(order["quote_raw_gross_profit_quote_units"]) - Decimal(res.breakdown["min_profit_raw"]) - gas_raw
    expected_residual_bps = float((expected_residual / Decimal(10**18)) * Decimal(10000))
    assert math.isclose(res.breakdown["residual_bps"], expected_residual_bps, rel_tol=1e-5)


def test_pipeline_effective_hurdle_fallback_single_leg_none():
    """Mutant R14 & Requirement 3: Pipeline falls back to registry hurdle and increments counter when fee is None."""
    p = SignalPipeline.__new__(SignalPipeline)
    p.config = PipelineConfig(
        effective_fee_hurdle="on",
        base_fee_wei=20126000,
        eth_price_usd=2705.0,
        min_net_profit_usd=0.0,
        emit_arbplan=False,
    )
    p.stats = PipelineStats()
    p.last_market_refs = {}
    p.late_log_tracker = MagicMock(enabled=False)
    p.on_order = None
    p.governor = None
    p.writer = MagicMock()
    p._s8_order_fields = MagicMock(return_value={})
    p._count_lag_raw = MagicMock()
    p._register_closing_watch = MagicMock()
    p._write_order = MagicMock()
    p._evaluate_governor = MagicMock()

    class DummySignal:
        block_number = 80507010
        pair = ("0x0bd7d308f8e1639fab988df18a8011f41eacad73", "0x5fc5360d0400a0fd4f2af552add042d716f1d168")
        pool_cheap = "0x16679e2ac1a798865ecf1c1639e67693ddb1c220"
        pool_expensive = "0xd313d79d9d6a714e7bdf02fc42a2c27ede7e51928ffd605126fe9e1192630cf8"
        hurdle_bps = 30.83
        gap_bps = 41.09
        excess_bps = 10.26

    class SingleLegNoneQuote:
        ok = True
        reason = ""
        tok_quote = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
        tok_base = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
        direction = 1
        size_quote_units = 300000000
        gross_profit_quote_units = 101150
        tok_quote_decimals = 6
        fee_pips_leg1 = 82
        fee_pips_leg2 = None  # Single leg is None
        model_cheap = 1
        model_expensive = 3

    meta_cheap = {"is_v3": True, "fee": 82}
    meta_exp = {
        "is_v4": True,
        "fee": 3000,
        "token0": "0x0000000000000000000000000000000000000000",
        "token1": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        "tickSpacing": 60,
        "hooks": "0x0000000000000000000000000000000000000000",
    }

    # R14 test: if and -> or mutant, float(None) throws TypeError
    order = p._finalize_quote_result(
        DummySignal(), meta_cheap, meta_exp, 1791174746.0, SingleLegNoneQuote(), 0.1, 0, 0
    )
    assert order is not None
    assert math.isclose(order.hurdle_bps, 30.83, rel_tol=1e-5)
    assert p.stats.fee_hurdle_fallback_registry == 1

    # Both legs None (best_quote=None fallback at line 5761)
    class BothLegsNoneQuote:
        ok = True
        reason = ""
        tok_quote = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
        tok_base = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
        direction = 1
        size_quote_units = 300000000
        gross_profit_quote_units = 101150
        tok_quote_decimals = 6
        model_cheap = 1
        model_expensive = 3

    order2 = p._finalize_quote_result(
        DummySignal(), meta_cheap, meta_exp, 1791174746.0, BothLegsNoneQuote(), 0.1, 0, 0
    )
    assert order2 is not None
    assert math.isclose(order2.hurdle_bps, 30.83, rel_tol=1e-5)
    assert p.stats.fee_hurdle_fallback_registry == 2


def test_pipeline_pump_bootstrap_installs_margin():
    """Mutant R15: pump_bootstrap_results installs v3_onchain_fee_margin_pips on window."""
    p = SignalPipeline.__new__(SignalPipeline)
    p.config = PipelineConfig(
        v3_onchain_fee_venues=["venue_foo"],
        v3_onchain_fee_margin_pips=20,
        local_state_refresh_jitter=0.0,
    )
    p._bootstrap_results = queue.Queue()
    p.local_state_store = LocalStateStore()
    p.prescreen_stats = type("PrescreenStats", (), {
        "bootstrap_jobs_ok": 0, "multicall_subcalls": 0, "multicall_subcall_failures": 0,
        "multicall_rpc_failures": 0, "bootstrap_requests": 0, "v3_fee_reads_ok": 0,
        "v3_fee_overrides": 0, "v3_fee_read_failures": 0,
    })()
    p.stats = type("Stats", (), {"cu_used": 0, "bootstrap_pump_exceptions": 0})()
    p._bootstrap_job_calls = []
    p._bootstrap_in_flight = set()
    p._bootstrap_inflight_est_cu = {}
    p._record_ru = lambda *a, **k: None
    p._eager_bootstrap_pools = set()
    p._bootstrap_fail_until = {}
    p._latest_fee_adjustment = {}
    p._buffered_mint_burn_logs = {}
    p._bootstrap_pending_logs = {}
    p._bootstrap_pending_log_total = 0
    p._slipstream_factories = set()
    p._local2_mode = False
    p._eager_todo = []
    p._eager_retry = []
    p._bootstrap_queue = None
    p.store = type("Store", (), {"states": {}})()
    p._get_watchlist_meta = lambda k: {"pool": k, "venue": "venue_foo", "is_v3": True}
    p._is_v3_onchain_fee_pool = lambda meta: meta.get("venue") == "venue_foo"
    p._is_slipstream_pool = lambda meta: False

    key = "0x1111111111111111111111111111111111111111"
    win = LocalTickWindow(initialized=True, onchain_fee_pips=96, fee_pips=96, onchain_fee_attempted=True)
    p._bootstrap_results.put((key, win, 1, 1000, None))

    p.pump_bootstrap_results()
    assert win.onchain_fee_margin_pips == 20


def test_v2_guard_residual_gas_modes():
    """
    Requirements:
    1. 同一订单在 double 与 once 下 residual_bps 相差恰为 gas_cost 折算 bps; breakdown 记录 residual_gas_mode;
    2. once 下 residual>0 但 double 下 <=0 的订单在 once 放行、守卫 cap=residual/2;
    3. once 下 est_gross < min_profit 仍被 PLAN_MIN_PROFIT_UNREACHABLE 拒（安全底线不变）。
    """
    base_order = copy.deepcopy(FORENSIC_ORDER)
    cfg_double = LivePlanConfig(
        max_amount_in_by_asset={"0x5fc5360d0400a0fd4f2af552add042d716f1d168": 500000000},
        quote_tokens={"0x5fc5360d0400a0fd4f2af552add042d716f1d168": 6},
        executor_version="v2",
        v2_guard_band="profit_band",
        v2_guard_residual_cap="on",
        v2_guard_residual_gas="double",
        require_base_tax_clear=False,
    )
    cfg_once = LivePlanConfig(
        max_amount_in_by_asset={"0x5fc5360d0400a0fd4f2af552add042d716f1d168": 500000000},
        quote_tokens={"0x5fc5360d0400a0fd4f2af552add042d716f1d168": 6},
        executor_version="v2",
        v2_guard_band="profit_band",
        v2_guard_residual_cap="on",
        v2_guard_residual_gas="once",
        require_base_tax_clear=False,
    )

    # 1. 同一订单在 double 与 once 下 residual_bps 相差恰为 gas_cost 折算 bps
    base_order["quote_raw_gross_profit_quote_units"] = 300000
    res_double = build_live_plan(
        base_order,
        l2_head_block=80507010,
        now_unix=1791174746,
        gas_price_wei=20126000,
        eth_usd=2705.034872135779,
        quote_token_usd=1.0,
        cfg=cfg_double,
    )
    res_once = build_live_plan(
        base_order,
        l2_head_block=80507010,
        now_unix=1791174746,
        gas_price_wei=20126000,
        eth_usd=2705.034872135779,
        quote_token_usd=1.0,
        cfg=cfg_once,
    )
    assert res_double.ok is True
    assert res_once.ok is True
    assert res_double.breakdown["residual_gas_mode"] == "double"
    assert res_once.breakdown["residual_gas_mode"] == "once"

    gas_cost_raw = (Decimal(str(res_once.breakdown["gas_cost_usd_est"])) / Decimal("1.0")) * Decimal(10**6)
    expected_gas_bps = float((gas_cost_raw / Decimal(300000000)) * Decimal(10000))
    diff_bps = res_once.breakdown["residual_bps"] - res_double.breakdown["residual_bps"]
    assert math.isclose(diff_bps, expected_gas_bps, rel_tol=1e-5)
    assert diff_bps > 0.5

    # 2. once 下 residual>0 但 double 下 <=0 的订单在 once 放行、守卫 cap=residual/2
    # min_profit_raw is ~87164, gas is ~38100.
    # Gross 101150: > minProfit, but in double: residual = 101150 - 87164 - 38100 < 0
    # in once: residual = 101150 - 87164 = 13986 > 0.
    base_order["quote_raw_gross_profit_quote_units"] = 101150
    res_double_border = build_live_plan(
        base_order,
        l2_head_block=80507010,
        now_unix=1791174746,
        gas_price_wei=20126000,
        eth_usd=2705.034872135779,
        quote_token_usd=1.0,
        cfg=cfg_double,
    )
    assert res_double_border.ok is False
    assert res_double_border.reject_code == PLAN_GUARD_RESIDUAL_NONPOSITIVE
    assert res_double_border.breakdown["residual_gas_mode"] == "double"
    assert res_double_border.breakdown["residual_bps"] <= 0.0

    res_once_border = build_live_plan(
        base_order,
        l2_head_block=80507010,
        now_unix=1791174746,
        gas_price_wei=20126000,
        eth_usd=2705.034872135779,
        quote_token_usd=1.0,
        cfg=cfg_once,
    )
    assert res_once_border.ok is True
    assert res_once_border.breakdown["residual_gas_mode"] == "once"
    assert res_once_border.breakdown["residual_bps"] > 0.0
    assert "residual_cap_bps" in res_once_border.breakdown
    assert math.isclose(res_once_border.breakdown["residual_cap_bps"], res_once_border.breakdown["residual_bps"] / 2.0, rel_tol=1e-5)

    # 3. once 下 est_gross < min_profit 仍被 PLAN_MIN_PROFIT_UNREACHABLE 拒（安全底线不变）
    base_order["quote_raw_gross_profit_quote_units"] = 50000  # < minProfit ~87164
    res_once_unreachable = build_live_plan(
        base_order,
        l2_head_block=80507010,
        now_unix=1791174746,
        gas_price_wei=20126000,
        eth_usd=2705.034872135779,
        quote_token_usd=1.0,
        cfg=cfg_once,
    )
    assert res_once_unreachable.ok is False
    assert res_once_unreachable.reject_code == PLAN_MIN_PROFIT_UNREACHABLE


def test_v2_guard_residual_gas_passthrough_and_validation(tmp_path):
    """
    Test default value, CLI parsing, validation, and LiveRunner plan_cfg passthrough.
    Kills mutants:
    - Default value changed from double to once
    - Runner pass-through of v2_guard_residual_gas dropped
    - Missing validation
    """
    from tools.live import _live_run_test_support as S
    from tools.live.live_runner import build_arg_parser, config_from_args

    # 1. Defaults are double
    assert LivePlanConfig().v2_guard_residual_gas == "double"
    import dataclasses
    assert {f.name: f.default for f in dataclasses.fields(RunnerConfig)}["v2_guard_residual_gas"] == "double"

    # 2. Validation
    base = dict(
        mode="simulate",
        orders_path=None,
        out_dir=Path("/tmp"),
        tax_cache_path=Path("/tmp"),
        executor_version="v2",
        live_fast_path=True,
        v2_guard_replaces_gate=True,
        order_source="external",
    )
    validate_config(RunnerConfig(**base, v2_guard_residual_gas="once"))
    validate_config(RunnerConfig(**base, v2_guard_residual_gas="double"))
    with pytest.raises(Exception):
        validate_config(RunnerConfig(**base, v2_guard_residual_gas="invalid"))

    with pytest.raises(ValueError):
        LivePlanConfig(v2_guard_residual_gas="invalid")

    # 3. CLI parsing
    parser = build_arg_parser()
    args_once = parser.parse_args(["--orders-file", "/x", "--out-dir", "/y", "--tax-cache", "/z", "--v2-guard-residual-gas", "once"])
    cfg_parsed = config_from_args(args_once)
    assert cfg_parsed.v2_guard_residual_gas == "once"

    # 4. LiveRunner passthrough to plan_cfg
    env = S.Env(tmp_path)
    node = S.FakeNode()
    runner = env.runner(
        "simulate",
        node,
        v2_guard_residual_gas="once",
    )
    assert runner.cfg.v2_guard_residual_gas == "once"
    assert runner.plan_cfg.v2_guard_residual_gas == "once"


