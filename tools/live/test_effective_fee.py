#!/usr/bin/env python3
"""
tools/live/test_effective_fee.py -- Tests for effective fee hurdle, residual margin cap,
and V3 dynamic fee margin (Forensics 2026-10-05 revert fix).
"""
import copy
import json
import math
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict

import pytest

from tools.live.arbplan import ArbPlan, build_guards_for_plan
from tools.live.live_plan import (
    LivePlanConfig,
    PLAN_GUARD_RESIDUAL_NONPOSITIVE,
    PLAN_MIN_EFFECTIVE_EXCESS,
    build_live_plan,
)
from tools.live.live_runner import RunnerConfig, validate_config
from tools.live.range_guard import compute_v3_v4_bounds
from tools.shadow.local_state import LocalTickWindow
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
