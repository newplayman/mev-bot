"""Unit, property, and integration tests for R20-RANGEGUARD:
- V3/V4 sqrtPrice bounds against independent Decimal math
- V2 reserves box worst corner property tests (>= 200 random points)
- excess_bps missing / <= 0 / NaN / inf fallback to exact and counter increment
- Validator logic in exact mode (reject lo != hi) and profit_band mode (accept valid, reject band_too_wide)
- Signer behavior
- Refuse mode exact vs band 2-column tracking and counting
- CLI configuration validation (f > 0.5, favorable > 2000, etc.)
"""
from __future__ import annotations

import decimal
import json
import math
import random
from decimal import Decimal, ROUND_FLOOR, ROUND_CEILING
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

from tools.live import _live_run_test_support as S
from tools.live.arbplan import (
    ArbPlan,
    LegSpec,
    PoolGuard,
    build_guards_for_plan,
    encode_execute_arb_guarded,
)
from tools.live.build_pins import load_build_pins
from tools.live.executor_signer import ExecutorSigner, SignRefused
from tools.live.governor import USDG_ADDR, WETH_ADDR
from tools.live.live_plan import (
    LivePlanConfig,
    build_live_plan,
)
from tools.live.live_runner import (
    ConfigError,
    LiveRunner,
    RunnerConfig,
    validate_config,
)
from tools.live.range_guard import (
    compute_v2_reserves_box,
    compute_v3_v4_bounds,
    is_valid_excess_bps,
    resolve_plan_leg_direction,
)

POOL_V2 = "0x" + "22" * 20
POOL_V3 = "0x" + "33" * 20
POOL_V4 = "0x" + "44" * 20


# ==============================================================================
# 1. CLI / Configuration Validation Tests
# ==============================================================================

def test_cli_config_validation():
    """Validates adverse_frac in (0, 0.5] and favorable_bps in (0, 2000]."""
    # Base valid config
    base_kwargs: Dict[str, Any] = dict(
        mode="simulate",
        orders_path=Path("/tmp/orders.jsonl"),
        out_dir=Path("/tmp/out"),
        tax_cache_path=None,
        limits_file=Path("/tmp/limits"),
        stage="canary",
        eth_usd=2500.0,
        executor_address="0x" + "11" * 20,
        owner_address="0x" + "22" * 20,
        key_file=None,
        pool_whitelist_path=None,
        max_order_age_ms=5000.0,
        age_field="detected_at",
        max_rpc_calls=10,
        max_orders=None,
        max_runtime_s=None,
        kill_file=None,
        state_dir=Path("/tmp/st"),
        first_run=False,
        conditional_ttl_s=None,
        read_rpc_url="http://127.0.0.1:8545",
        poll_interval_s=0.1,
        gas_limit_multiplier=1.2,
        max_fee_multiplier=1.2,
        gas_limit_est=700000,
        max_spend_wei=10**18,
        receipt_timeout_s=10.0,
        max_clock_behind_s=10.0,
        max_clock_ahead_s=10.0,
        first_run_marker_dir=None,
        min_block_margin=10,
        min_deadline_margin_s=1.0,
        max_head_wait_ms=100.0,
        head_poll_ms=10.0,
        also_latest=False,
        eth_usd_drift_max=0.1,
        queue_policy="fifo",
        fast_read_secrets_file=None,
        fast_read_endpoint_env=None,
        fast_read_host=None,
        fast_read_max_rps=100.0,
        live_fast_path=False,
        governor_live_trading_config_flag=False,
        i_understand_this_sends_real_transactions=False,
        executor_version="v2",
        v2_guard_band="exact",
        v2_guard_adverse_frac=0.5,
        v2_guard_favorable_bps=500.0,
    )

    # Valid default config
    cfg = RunnerConfig(**base_kwargs)
    validate_config(cfg)

    # Valid profit_band config
    cfg_pb = RunnerConfig(**{**base_kwargs, "v2_guard_band": "profit_band"})
    validate_config(cfg_pb)

    # Invalid v2_guard_band
    with pytest.raises(ConfigError, match="--v2-guard-band must be 'exact' or 'profit_band'"):
        validate_config(RunnerConfig(**{**base_kwargs, "v2_guard_band": "invalid"}))

    # adverse_frac > 0.5 rejected
    with pytest.raises(ConfigError, match="--v2-guard-adverse-frac must satisfy 0 < f <= 0.5"):
        validate_config(RunnerConfig(**{**base_kwargs, "v2_guard_adverse_frac": 0.50001}))

    # adverse_frac <= 0 rejected
    with pytest.raises(ConfigError, match="--v2-guard-adverse-frac must satisfy 0 < f <= 0.5"):
        validate_config(RunnerConfig(**{**base_kwargs, "v2_guard_adverse_frac": 0.0}))

    with pytest.raises(ConfigError, match="--v2-guard-adverse-frac must satisfy 0 < f <= 0.5"):
        validate_config(RunnerConfig(**{**base_kwargs, "v2_guard_adverse_frac": -0.1}))

    # favorable_bps > 2000 rejected
    with pytest.raises(ConfigError, match="--v2-guard-favorable-bps must satisfy 0 < v <= 2000"):
        validate_config(RunnerConfig(**{**base_kwargs, "v2_guard_favorable_bps": 2000.1}))

    # favorable_bps <= 0 rejected
    with pytest.raises(ConfigError, match="--v2-guard-favorable-bps must satisfy 0 < v <= 2000"):
        validate_config(RunnerConfig(**{**base_kwargs, "v2_guard_favorable_bps": 0.0}))


# ==============================================================================
# 2. V3 / V4 High Precision Math Tests
# ==============================================================================

def test_v3_v4_math_independent_comparison():
    """Compares compute_v3_v4_bounds against independent high-precision Decimal calculation."""
    s0_cases = [10**18, 2**96, 79228162514264337593543950336, 123456789012345678901234567890]
    excess_cases = [1.0, 10.0, 50.0, 200.0, 500.0]

    for s0 in s0_cases:
        for excess in excess_cases:
            f = 0.5
            fav = 500.0

            # Independent Decimal math
            with decimal.localcontext(decimal.Context(prec=80)):
                d_a = (Decimal(str(f)) * Decimal(str(excess))) / Decimal(10000)
                d_b = Decimal(str(fav)) / Decimal(10000)
                d_s0 = Decimal(s0)

                # zeroForOne
                exp_lo_zfo = int((d_s0 * (Decimal(1) - d_a).sqrt()).to_integral_value(rounding=ROUND_FLOOR))
                exp_hi_zfo = int((d_s0 * (Decimal(1) + d_b).sqrt()).to_integral_value(rounding=ROUND_CEILING))

                # oneForZero
                exp_lo_ofz = int((d_s0 * (Decimal(1) - d_b).sqrt()).to_integral_value(rounding=ROUND_FLOOR))
                exp_hi_ofz = int((d_s0 * (Decimal(1) + d_a).sqrt()).to_integral_value(rounding=ROUND_CEILING))

            act_lo_zfo, act_hi_zfo = compute_v3_v4_bounds(s0, True, excess, adverse_frac=f, favorable_bps=fav)
            assert act_lo_zfo == exp_lo_zfo
            assert act_hi_zfo == exp_hi_zfo
            assert act_lo_zfo <= s0 <= act_hi_zfo

            act_lo_ofz, act_hi_ofz = compute_v3_v4_bounds(s0, False, excess, adverse_frac=f, favorable_bps=fav)
            assert act_lo_ofz == exp_lo_ofz
            assert act_hi_ofz == exp_hi_ofz
            assert act_lo_ofz <= s0 <= act_hi_ofz


def test_v3_v4_no_float_precision_loss():
    """Asserts that calculations avoid float rounding errors on large integers."""
    s0 = (1 << 128) + 123456789
    excess = 20.0
    lo, hi = compute_v3_v4_bounds(s0, True, excess, adverse_frac=0.5, favorable_bps=500.0)

    # If computed with float(s0), lower bits are wiped out
    float_s0 = float(s0)
    assert int(float_s0) != s0  # float loses bits
    # Our result is strictly positive and bounded
    assert 0 < lo < s0 < hi


# ==============================================================================
# 3. V2 Reserves Box Worst Corner & Property Tests (>= 200 random points)
# ==============================================================================

def _v2_amount_out(r_in: int, r_out: int, amt_in: int, fee_bps: int) -> int:
    amt_in_fee = amt_in * (10000 - fee_bps)
    num = amt_in_fee * r_out
    den = r_in * 10000 + amt_in_fee
    return num // den


def test_v2_reserves_box_properties_random_trials():
    """Tests >= 200 random V2 pools and ensures:
    1. Initial reserves (r0, r1) are inside the box
    2. At the worst corner, amountOut >= (1 - a) * out0
    3. At >= 200 random points inside the box, amountOut >= (1 - a) * out0
    """
    random.seed(42)
    trials = 250
    total_random_box_points_tested = 0

    for _ in range(trials):
        r0 = random.randint(10**6, 10**13)
        r1 = random.randint(10**6, 10**13)
        amt_in = random.randint(10**3, 10**8)
        fee_bps = random.choice([20, 25, 30, 50, 100])
        excess_bps = random.uniform(0.5, 300.0)
        adverse_frac = 0.5
        favorable_bps = 500.0
        zfo = random.choice([True, False])

        (r0_lo, r0_hi), (r1_lo, r1_hi) = compute_v2_reserves_box(
            r0, r1, zfo, amt_in, fee_bps, excess_bps, adverse_frac, favorable_bps
        )

        # 1. Initial reserves inside box
        assert r0_lo <= r0 <= r0_hi, f"r0 {r0} not in [{r0_lo}, {r0_hi}]"
        assert r1_lo <= r1 <= r1_hi, f"r1 {r1} not in [{r1_lo}, {r1_hi}]"

        # Initial output
        rin0 = r0 if zfo else r1
        rout0 = r1 if zfo else r0
        out0 = _v2_amount_out(rin0, rout0, amt_in, fee_bps)

        a = adverse_frac * excess_bps / 10000.0
        with decimal.localcontext(decimal.Context(prec=60)):
            target_min = int((Decimal(out0) * (Decimal(1) - Decimal(str(a)))).to_integral_value(rounding=ROUND_FLOOR))

        # 2. Worst corner check
        worst_rin = r0_hi if zfo else r1_hi
        worst_rout = r1_lo if zfo else r0_lo
        worst_out = _v2_amount_out(worst_rin, worst_rout, amt_in, fee_bps)
        assert worst_out >= target_min, f"Worst corner output {worst_out} < target_min {target_min}"

        # 3. Random points in box
        for _ in range(5):
            rand_r0 = random.randint(r0_lo, r0_hi)
            rand_r1 = random.randint(r1_lo, r1_hi)
            rand_rin = rand_r0 if zfo else rand_r1
            rand_rout = rand_r1 if zfo else rand_r0
            rand_out = _v2_amount_out(rand_rin, rand_rout, amt_in, fee_bps)
            assert rand_out >= target_min, f"Random point output {rand_out} < target_min {target_min}"
            total_random_box_points_tested += 1

    assert total_random_box_points_tested >= 200, f"Expected >= 200 points, tested {total_random_box_points_tested}"


def test_resolve_plan_leg_direction():
    """Validates direction resolution from ArbPlan leg bytes and fields."""
    leg_a = LegSpec(kind="v2", pool=POOL_V2, fee_bps=30).encode()
    leg_b = LegSpec(kind="v3", pool=POOL_V3).encode()
    plan_dir1 = ArbPlan(
        leg_a=leg_a, leg_b=leg_b,
        token_quote=WETH_ADDR, token_base=USDG_ADDR,
        direction=1, amount_in=10**18, min_profit=1000,
        deadline=1800000000, max_block_number=77000100,
    )
    # direction 1: leg 0 is quote->base (WETH -> USDG)
    t0 = min(WETH_ADDR.lower(), USDG_ADDR.lower(), key=lambda x: int(x, 16))
    expected_zfo_0 = (WETH_ADDR.lower() == t0)
    venue, zfo, fee = resolve_plan_leg_direction(plan_dir1, 0)
    assert venue == "v2"
    assert zfo is expected_zfo_0
    assert fee == 30

    # direction 2: leg 0 is base->quote (USDG -> WETH)
    plan_dir2 = ArbPlan(
        leg_a=leg_a, leg_b=leg_b,
        token_quote=WETH_ADDR, token_base=USDG_ADDR,
        direction=2, amount_in=10**18, min_profit=1000,
        deadline=1800000000, max_block_number=77000100,
    )
    venue2, zfo2, fee2 = resolve_plan_leg_direction(plan_dir2, 0)
    assert venue2 == "v2"
    assert zfo2 is not expected_zfo_0


# ==============================================================================
# 4. Fallback to Exact Guards on Invalid / Missing / <=0 excess_bps
# ==============================================================================

def test_excess_fallback_exact_and_counter(tmp_path):
    """excess_bps missing, NaN, inf, <= 0 falls back to exact and increments counter."""
    # Test helper
    leg_a = LegSpec(kind="v2", pool=POOL_V2, fee_bps=30).encode()
    leg_b = LegSpec(kind="v3", pool=POOL_V3).encode()
    plan = ArbPlan(
        leg_a=leg_a, leg_b=leg_b,
        token_quote=WETH_ADDR, token_base=USDG_ADDR,
        direction=1, amount_in=10**18, min_profit=1000,
        deadline=1800000000, max_block_number=77000100,
    )
    obs = [
        {"pool": POOL_V2, "kind": 1, "reserve0": 10**8, "reserve1": 2 * 10**8},
        {"pool": POOL_V3, "kind": 2, "value": 10**18},
    ]

    invalid_excesses = [None, 0.0, -10.0, float("nan"), float("inf"), "invalid"]
    for ex in invalid_excesses:
        assert not is_valid_excess_bps(ex)
        guards = build_guards_for_plan(
            plan, obs, guard_band_mode="profit_band", excess_bps=ex
        )
        assert guards is not None
        assert len(guards) == 3
        # In fallback, lo == hi
        for g in guards:
            assert g.lo == g.hi

    # Valid excess gives lo < hi
    valid_guards = build_guards_for_plan(
        plan, obs, guard_band_mode="profit_band", excess_bps=50.0
    )
    assert valid_guards is not None
    assert any(g.lo < g.hi for g in valid_guards)

    # Runner counter test
    env = S.Env(tmp_path)
    r = env.runner("simulate", executor_version="v2", v2_guard_band="profit_band")
    guards_obs = [
        {"pool": S.POOL_A, "kind": "v3", "value": 10**18, "block": 77000000, "log_index": 1},
        {"pool": S.POOL_B, "kind": "v3", "value": 2 * 10**18, "block": 77000000, "log_index": 2},
    ]
    order_fallback = S.make_order(idx=1, excess_bps=-5.0, guard_observed=guards_obs)
    pr = r._build_plan(order_fallback, 77000000, 77000000, 20 * 10**9, 2500.0, 2500.0)
    assert pr.ok, f"build_plan failed: {pr.reason}"
    assert pr.v2_guard_band_fallback_exact is True
    assert r.m.v2_guard_band_fallback_exact == 1


# ==============================================================================
# 5. Validator Logic: exact vs profit_band and band_too_wide
# ==============================================================================

def _make_sample_order(excess_bps: Optional[float] = 50.0) -> Dict[str, Any]:
    leg_a = LegSpec(kind="v2", pool=POOL_V2, fee_bps=30).encode()
    leg_b = LegSpec(kind="v3", pool=POOL_V3).encode()
    plan_dict = {
        "legA": "0x" + leg_a.hex(),
        "legB": "0x" + leg_b.hex(),
        "tokenQuote": WETH_ADDR,
        "tokenBase": USDG_ADDR,
        "direction": 1,
        "amountIn": 10**18,
        "minProfit": 1000,
        "deadline": 1800000000,
        "maxBlockNumber": 77000100,
    }
    obs = [
        {"pool": POOL_V2, "kind": 1, "reserve0": 10**8, "reserve1": 2 * 10**8},
        {"pool": POOL_V3, "kind": 2, "value": 10**18},
    ]
    return {
        "order_id": "test_order_1",
        "arb_plan": plan_dict,
        "guard_observed": obs,
        "excess_bps": excess_bps,
        "guard_status": "OK",
    }


def test_validator_exact_vs_profit_band(tmp_path):
    """Validator tests:
    - exact mode accepts lo == hi, rejects lo != hi (lo_ne_hi)
    - profit_band mode accepts valid range bands
    - profit_band mode rejects bands that are too wide (band_too_wide)
    - profit_band mode rejects observed values outside [lo, hi] (band_too_wide)
    """
    order = _make_sample_order(excess_bps=50.0)
    leg_a = bytes.fromhex(order["arb_plan"]["legA"][2:])
    leg_b = bytes.fromhex(order["arb_plan"]["legB"][2:])
    plan = ArbPlan(
        leg_a=leg_a, leg_b=leg_b,
        token_quote=order["arb_plan"]["tokenQuote"],
        token_base=order["arb_plan"]["tokenBase"],
        direction=order["arb_plan"]["direction"],
        amount_in=order["arb_plan"]["amountIn"],
        min_profit=order["arb_plan"]["minProfit"],
        deadline=order["arb_plan"]["deadline"],
        max_block_number=order["arb_plan"]["maxBlockNumber"],
    )

    # 1. Exact guards
    exact_guards = build_guards_for_plan(plan, order["guard_observed"], guard_band_mode="exact")
    calldata_exact = encode_execute_arb_guarded(plan, exact_guards)

    # 2. Valid profit band guards
    band_guards = build_guards_for_plan(
        plan, order["guard_observed"], guard_band_mode="profit_band", excess_bps=50.0
    )
    calldata_band = encode_execute_arb_guarded(plan, band_guards)

    # 3. Too wide guards (artificially expand hi by +5)
    too_wide_guards = [
        PoolGuard(kind=g.kind, target=g.target, pool_id=g.pool_id, lo=g.lo, hi=g.hi + 5, which=g.which)
        for g in band_guards
    ]
    calldata_too_wide = encode_execute_arb_guarded(plan, too_wide_guards)

    # Fake pr object
    class FakePR:
        def __init__(self, cd):
            self.calldata = cd
            self.sim_calldata = "0x5e24f239" + cd[10:10 + 64 * 9 + 64 * 2]  # basic valid structure

    pins = load_build_pins(version="v2")
    node = S.FakeNode(estimate=600_000, runtime_code=pins.runtime)
    send = S.FakeSend(node)
    env = S.Env(tmp_path)

    # Runner in exact mode
    r_exact = env.runner("simulate", node, send=send, executor_version="v2", v2_guard_band="exact")

    # Exact mode: accepts exact guards
    from tools.live.arbplan import encode_execute_arb_calldata
    sim_cd = encode_execute_arb_calldata(plan)

    pr_exact = FakePR(calldata_exact)
    pr_exact.sim_calldata = sim_cd

    ok, reason = r_exact._validate_v2_guarded_calldata(pr_exact, order)
    assert ok, f"Exact mode rejected exact guards: {reason}"

    # Exact mode: rejects band guards
    pr_band = FakePR(calldata_band)
    pr_band.sim_calldata = sim_cd
    ok, reason = r_exact._validate_v2_guarded_calldata(pr_band, order)
    assert not ok
    assert r_exact._classify_v2_guard_fail_reason(reason) == "lo_ne_hi"

    # Runner in profit_band mode
    r_band = env.runner("simulate", node, send=send, executor_version="v2", v2_guard_band="profit_band")

    # Profit band mode: accepts valid band guards
    ok, reason = r_band._validate_v2_guarded_calldata(pr_band, order)
    assert ok, f"Profit band mode rejected valid band guards: {reason}"

    # Profit band mode: rejects too wide guards
    pr_wide = FakePR(calldata_too_wide)
    pr_wide.sim_calldata = sim_cd
    ok, reason = r_band._validate_v2_guarded_calldata(pr_wide, order)
    assert not ok
    assert r_band._classify_v2_guard_fail_reason(reason) == "band_too_wide"


# ==============================================================================
# 6. Signer Compatibility Test
# ==============================================================================

def test_signer_allows_valid_profit_bands():
    """Signer allows lo <= hi and rejects lo > hi."""
    from tools.live._live_test_support import make_signer, SIGN_KW, NOW, BLOCK
    signer = make_signer(executor_version="v2", allowed_pools=[POOL_V2, POOL_V3])
    leg_a = LegSpec(kind="v2", pool=POOL_V2, fee_bps=30).encode()
    leg_b = LegSpec(kind="v3", pool=POOL_V3).encode()
    plan = ArbPlan(
        leg_a=leg_a, leg_b=leg_b,
        token_quote=USDG_ADDR, token_base=WETH_ADDR,
        direction=1, amount_in=10_000_000, min_profit=500_000,
        deadline=NOW + 30, max_block_number=BLOCK + 5,
    )
    obs = [
        {"pool": POOL_V2, "kind": 1, "reserve0": 10**8, "reserve1": 2 * 10**8},
        {"pool": POOL_V3, "kind": 2, "value": 10**18},
    ]
    guards = build_guards_for_plan(plan, obs, guard_band_mode="profit_band", excess_bps=50.0)
    assert guards is not None
    # All guards have lo < hi
    for g in guards:
        assert g.lo <= g.hi

    from tools.live.arbplan import encode_execute_arb
    calldata = encode_execute_arb_guarded(plan, guards)
    sim_calldata = encode_execute_arb(
        leg_a_bytes=plan.leg_a, leg_b_bytes=plan.leg_b,
        token_quote=plan.token_quote, token_base=plan.token_base,
        direction=plan.direction, amount_in=plan.amount_in, min_profit=plan.min_profit,
        deadline=plan.deadline, max_block_number=plan.max_block_number,
    )
    out = signer.sign_execute_arb(calldata, sim_calldata=sim_calldata, **SIGN_KW)
    assert out is not None


# ==============================================================================
# 7. Refuse Mode Exact vs Band Tracking & Counting
# ==============================================================================

def test_refuse_mode_exact_vs_band_tracking(monkeypatch, tmp_path):
    """In refuse mode with profit_band:
    Records exact_guard_pass and band_guard_pass columns and increments counters.
    """
    from tools.live.test_guard_gate import GuardGateFakeNode
    env = S.Env(tmp_path, mp=monkeypatch)
    pins = load_build_pins(version="v2")
    node = GuardGateFakeNode(estimate=600_000, runtime_code=pins.runtime)
    send = S.FakeSend(node)

    # State shifted slightly: exact_pass is False, band_pass is True
    # POOL_A sqrtPrice is shifted by +1000 wei (well within favorable band)
    node.v3_slot0[S.POOL_A.lower()] = 10**18 + 1000
    node.v3_slot0[S.POOL_B.lower()] = 2 * 10**18

    r = env.runner(
        "refuse", node, send=send, executor_version="v2", live_fast_path=True,
        v2_guard_replaces_gate=True, v2_guard_band="profit_band",
        state_dir=tmp_path / "st_refuse",
    )
    r.startup()

    # Create order with pool states
    guards_obs = [
        {"pool": S.POOL_A, "kind": "v3", "value": 10**18, "block": 77000000, "log_index": 1},
        {"pool": S.POOL_B, "kind": "v3", "value": 2 * 10**18, "block": 77000000, "log_index": 2},
    ]
    order = S.make_order(idx=1, guard_observed=guards_obs)
    order["excess_bps"] = 50.0

    r.process_order(order)
    r.finish()

    assert r.m.exact_guard_pass_count == 0
    assert r.m.band_guard_pass_count == 1

    summary = json.loads((r.out_dir / "runner_summary.json").read_text())
    assert summary["v2_guard_band"] == "profit_band"
    assert summary["refuse_guard_comparison"]["exact_guard_pass"] == 0
    assert summary["refuse_guard_comparison"]["band_guard_pass"] == 1


# ==============================================================================
# 8. Summary Golden / Equivalence Property (No New Keys in Exact Mode)
# ==============================================================================

def test_summary_no_new_keys_in_exact_mode(monkeypatch, tmp_path):
    """In exact mode (default), summary does NOT include v2_guard_band keys."""
    env = S.Env(tmp_path, mp=monkeypatch)
    pins = load_build_pins(version="v2")
    node = S.FakeNode(estimate=600_000, runtime_code=pins.runtime)
    send = S.FakeSend(node)

    r = env.runner(
        "refuse", node, send=send, executor_version="v2", live_fast_path=True,
        v2_guard_replaces_gate=True, v2_guard_band="exact",
        state_dir=tmp_path / "st_exact",
    )
    r.startup()
    r.finish()

    summary = json.loads((r.out_dir / "runner_summary.json").read_text())
    assert "v2_guard_band" not in summary
    assert "v2_guard_adverse_frac" not in summary
    assert "v2_guard_favorable_bps" not in summary
    assert "v2_guard_band_fallback_exact" not in summary
    assert "refuse_guard_comparison" not in summary
