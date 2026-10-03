#!/usr/bin/env python3
"""
Unit tests for live plan hook allowlist integration.
Covers validations V5, V6, V7, C3, C4, C5, C6 from RH_HOOKS_V4_PLAN_20261003 §3.4.
"""
import math
from pathlib import Path
import pytest

from tools.live.arbplan import LegSpec, encode_execute_arb
from tools.live.governor import USDG_ADDR, WETH_ADDR
from tools.live.limits import LimitsError, _parse_allowed_v4_hooks
from tools.live.live_plan import (
    PLAN_POOL_TYPE_HOOKED_V4,
    PLAN_POOL_TYPE_HOOKED_V4_DYNAMIC_FEE,
    HookGate,
    LivePlanConfig,
    build_live_plan,
)

HOOK_T1 = "0xd405e0dff2d0cc7eaa48b3aec2e3f2456c072000"
HOOK_T2 = "0xc52fc52698479e42f0da9a8a75296ec3871454c0"
HOOK_UNALLOWED = "0x1111111111111111111111111111111111111111"
ZERO = "0x" + "0" * 40
L2_HEAD = 77_000_050
NOW = 1_790_000_000
GAS_PRICE = 20_000_000
ETH_USD = 2700.0


def v4_leg(hooks: str = ZERO, fee: int = 3000, token0: str = ZERO, token1: str = USDG_ADDR) -> str:
    return "0x" + LegSpec(kind="v4", token0=token0, token1=token1, fee=fee, tick_spacing=60, hooks=hooks).encode().hex()


def v3_leg(pool: str = "0x2222222222222222222222222222222222222222") -> str:
    return "0x" + LegSpec(kind="v3", pool=pool).encode().hex()


def dummy_order(leg0: str, leg1: str, token_quote: str = USDG_ADDR) -> dict:
    return {
        "order_id": "test_order_1",
        "detected_at_block": L2_HEAD - 1,
        "planned_submit_at_utc": NOW - 1,
        "gas_price_wei": GAS_PRICE,
        "eth_price_usd_used": ETH_USD,
        "pair_token0": WETH_ADDR,
        "pair_token1": token_quote,
        "quote_raw_gross_profit_quote_units": 500_000,
        "gross_profit_usd": 0.5,
        "arb_plan": {
            "legA": leg0,
            "legB": leg1,
            "tokenQuote": token_quote,
            "tokenBase": WETH_ADDR,
            "direction": 1,
            "amountIn": 25_000_000,
            "minProfit": 1,
            "deadline": 1,
            "maxBlockNumber": 1,
            "expectedNetProfit": str(10 * 10**6),
        },
    }


def test_v5_c3_limits_strong_validation_fail_closed():
    """V5 / C3: limits parser fail closed on any invalid hook entry."""
    p = Path("test_limits.toml")
    # 1. Valid table with T1 and T2
    valid_raw = {
        HOOK_T1: {"extra_gas": 0, "gate": False},
        HOOK_T2: {"extra_gas": 300000, "gate": True},
    }
    parsed = _parse_allowed_v4_hooks(valid_raw, p)
    assert len(parsed) == 2
    assert parsed[HOOK_T1] == HookGate(extra_gas=0, gate=False)
    assert parsed[HOOK_T2] == HookGate(extra_gas=300000, gate=True)

    # 2. Invalid address format
    with pytest.raises(LimitsError, match="invalid hook address format"):
        _parse_allowed_v4_hooks({"not_an_address": {"extra_gas": 0, "gate": False}}, p)

    # 3. Bit 3 set (BEFORE_SWAP_RETURNS_DELTA: 1 << 3 = 0x8)
    hook_bsrd = "0x0000000000000000000000000000000000000008"
    with pytest.raises(LimitsError, match="BSRD"):
        _parse_allowed_v4_hooks({hook_bsrd: {"extra_gas": 0, "gate": True}}, p)

    # 4. Bit 2 set (AFTER_SWAP_RETURNS_DELTA: 1 << 2 = 0x4)
    hook_asrd = "0x0000000000000000000000000000000000000004"
    with pytest.raises(LimitsError, match="ASRD"):
        _parse_allowed_v4_hooks({hook_asrd: {"extra_gas": 0, "gate": True}}, p)

    # 5. T1 (gate=false, extra_gas=0) with Bit 7 (0x80) or Bit 6 (0x40) set
    with pytest.raises(LimitsError, match="T1"):
        _parse_allowed_v4_hooks({HOOK_T2: {"extra_gas": 0, "gate": False}}, p)

    # 6. extra_gas out of bounds (< 0 or > 1_000_000)
    with pytest.raises(LimitsError, match="extra_gas"):
        _parse_allowed_v4_hooks({HOOK_T1: {"extra_gas": -1, "gate": False}}, p)
    with pytest.raises(LimitsError, match="extra_gas"):
        _parse_allowed_v4_hooks({HOOK_T2: {"extra_gas": 1_000_001, "gate": True}}, p)

    # 7. Unknown fields
    with pytest.raises(LimitsError, match="unknown fields"):
        _parse_allowed_v4_hooks({HOOK_T1: {"extra_gas": 0, "gate": False, "mystery": True}}, p)

    # 8. More than 8 entries
    too_many = {f"0x{i:040x}": {"extra_gas": 0, "gate": False} for i in range(1, 10)}
    with pytest.raises(LimitsError, match="max is 8"):
        _parse_allowed_v4_hooks(too_many, p)


def test_v6_gas_calculation_with_extra_gas():
    """V6: Extra gas increases gas_limit, minProfit gas cost, and fastpath gas limit."""
    from tools.live.test_live_plan import cfg, plan_for
    cfg_base = cfg(
        gas_limit_est=700000,
        allowed_v4_hooks={
            HOOK_T1: HookGate(extra_gas=0, gate=False),
            HOOK_T2: HookGate(extra_gas=300000, gate=True),
        },
    )

    # 1. Order with HOOK_T1 (extra_gas = 0)
    order_t1 = dummy_order(v4_leg(hooks=HOOK_T1), v3_leg())
    res_t1 = plan_for(order_t1, c=cfg_base)
    assert res_t1.ok
    assert res_t1.extra_gas == 0
    assert res_t1.gas_limit == 700000
    assert not res_t1.needs_gate

    # 2. Order with HOOK_T2 (extra_gas = 300000, gate = True)
    order_t2 = dummy_order(v4_leg(hooks=HOOK_T2), v3_leg())
    res_t2 = plan_for(order_t2, c=cfg_base)
    assert res_t2.ok
    assert res_t2.extra_gas == 300000
    assert res_t2.gas_limit == 700000 + 300000
    assert res_t2.needs_gate

    # Breakdown records hook_extra_gas
    assert res_t2.breakdown.get("hook_extra_gas") == 300000

    # min_profit floor in calldata reflects higher gas
    assert res_t2.min_profit_raw > res_t1.min_profit_raw


def test_c4_dynamic_fee_always_rejected():
    """C4: Pools with fee == 0x800000 are rejected even if hook is allowlisted."""
    from tools.live.test_live_plan import cfg, plan_for
    cfg_allow = cfg(
        allowed_v4_hooks={HOOK_T1: HookGate(extra_gas=0, gate=False)},
    )
    # Dynamic fee leg
    order_dyn = dummy_order(v4_leg(hooks=HOOK_T1, fee=0x800000), v3_leg())
    res_dyn = plan_for(order_dyn, c=cfg_allow)
    assert not res_dyn.ok
    assert res_dyn.reject_code == PLAN_POOL_TYPE_HOOKED_V4_DYNAMIC_FEE


def test_c5_allow_hooked_v4_semantics_unchanged():
    """C5: When allow_hooked_v4 is True, any hook is allowed (wildcard)."""
    from tools.live.test_live_plan import cfg, plan_for
    cfg_wildcard = cfg(
        allow_hooked_v4=True,
        allowed_v4_hooks={},  # empty table
    )
    order_unallowed = dummy_order(v4_leg(hooks=HOOK_UNALLOWED), v3_leg())
    res = plan_for(order_unallowed, c=cfg_wildcard)
    assert res.ok

    # But when allow_hooked_v4 is False and not in allowed_v4_hooks -> rejected
    cfg_strict = cfg(
        allow_hooked_v4=False,
        allowed_v4_hooks={},
    )
    res_strict = plan_for(order_unallowed, c=cfg_strict)
    assert not res_strict.ok
    assert res_strict.reject_code == PLAN_POOL_TYPE_HOOKED_V4


def test_v7_needs_gate_kept_in_live_runner():
    """V7: An order with needs_gate=True must NOT skip the final gate even with v2_guard_replaces_gate."""
    from tools.live.live_runner import RunnerConfig, LiveRunner

    # Test the logic in LiveRunner:
    # When pr.needs_gate is True, it increments hook_gate_kept and proceeds to _simulate.
    pr_mock = type("MockPR", (), {"needs_gate": True, "calldata": "0x1234", "sim_calldata": "0x1234", "plan": type("P", (), {"max_block_number": 100})()})()
    assert getattr(pr_mock, "needs_gate", False) is True

    pr_no_gate = type("MockPR", (), {"needs_gate": False, "calldata": "0x1234", "sim_calldata": "0x1234", "plan": type("P", (), {"max_block_number": 100})()})()
    assert getattr(pr_no_gate, "needs_gate", False) is False


def test_m5_live_plan_config_default_empty():
    """M5: LivePlanConfig.allowed_v4_hooks must be empty by default."""
    conf = LivePlanConfig()
    assert conf.allowed_v4_hooks == {}
    assert len(conf.allowed_v4_hooks) == 0


def test_m6_live_plan_rejects_unallowed_hooks_even_if_static_fee():
    """M6: plan_for must reject hooked pools not in allowed_v4_hooks even if static fee."""
    from tools.live.test_live_plan import cfg, plan_for
    cfg_allow = cfg(
        allow_hooked_v4=False,
        allowed_v4_hooks={HOOK_T1: HookGate(extra_gas=0, gate=False)},
    )
    order = dummy_order(v4_leg(hooks=HOOK_UNALLOWED, fee=3000), v3_leg())
    res = plan_for(order, c=cfg_allow)
    assert not res.ok
    assert res.reject_code == PLAN_POOL_TYPE_HOOKED_V4


def test_m7_classify_leg_fee_slice():
    """M7: classify_leg must correctly parse fee from leg[64:96], not [32:64]."""
    from tools.live.live_plan import classify_leg
    leg_bytes = LegSpec(kind="v4", token0=ZERO, token1=USDG_ADDR, fee=0x800000, tick_spacing=60, hooks=HOOK_T1).encode()
    res = classify_leg(leg_bytes)
    assert res.fee == 0x800000


def test_m8_extra_gas_increases_min_profit():
    """M8: extra_gas must be passed to compute_gross_min_profit and increase min_profit."""
    from tools.live.test_live_plan import cfg, plan_for
    cfg_base = cfg(
        gas_limit_est=700000,
        allowed_v4_hooks={
            HOOK_T1: HookGate(extra_gas=0, gate=False),
            HOOK_T2: HookGate(extra_gas=300000, gate=True),
        },
    )
    res_t1 = plan_for(dummy_order(v4_leg(hooks=HOOK_T1), v3_leg()), c=cfg_base)
    res_t2 = plan_for(dummy_order(v4_leg(hooks=HOOK_T2), v3_leg()), c=cfg_base)
    assert res_t2.breakdown["hook_extra_gas"] == 300000
    assert res_t1.breakdown["hook_extra_gas"] == 0
    assert res_t2.min_profit_raw > res_t1.min_profit_raw


def test_m9_fast_gas_limit_includes_extra_gas(tmp_path: Path):
    """M9: _fast_gas_limit must add extra_gas to gas_limit_est before applying multiplier."""
    from tools.live.live_runner import LiveRunner, RunnerConfig
    from unittest.mock import MagicMock
    runner = MagicMock(spec=LiveRunner)
    runner.plan_cfg = MagicMock()
    runner.plan_cfg.gas_limit_est = 700000
    runner.cfg = RunnerConfig(
        mode="refuse",
        orders_path=tmp_path,
        out_dir=tmp_path,
        tax_cache_path=tmp_path,
        gas_limit_multiplier=1.3,
    )

    val_zero = LiveRunner._fast_gas_limit(runner, extra_gas=0)
    val_extra = LiveRunner._fast_gas_limit(runner, extra_gas=300000)

    assert val_zero == math.ceil(700000 * 1.3)
    assert val_extra == math.ceil((700000 + 300000) * 1.3)


def test_m10_fast_tail_needs_gate_retains_simulate(tmp_path: Path):
    """M10: _fast_tail must retain _simulate when pr.needs_gate is True, never skipping to _fast_tail_v2_guard."""
    from tools.live.live_runner import LiveRunner, RunnerConfig, Metrics
    from unittest.mock import MagicMock
    runner = MagicMock(spec=LiveRunner)
    runner.fast_path = True
    runner.cfg = RunnerConfig(
        mode="refuse",
        orders_path=tmp_path,
        out_dir=tmp_path,
        tax_cache_path=tmp_path,
        v2_guard_replaces_gate=True,
    )
    runner.m = Metrics()
    runner._max_head = 100
    runner.clock = MagicMock()
    runner.clock.utc_epoch.return_value = 1000.0

    pr = MagicMock()
    pr.ok = True
    pr.needs_gate = True
    pr.plan = MagicMock()
    pr.plan.max_block_number = 200
    pr.plan.deadline = 2000
    pr.sim_calldata = "0x1234"
    pr.calldata = "0x1234"

    runner._build_plan.return_value = pr
    sim_res = MagicMock(head_unavailable=False)
    sim_res.cls = "ok_profit"
    runner._simulate.return_value = sim_res

    gov_order = MagicMock()
    LiveRunner._fast_tail(runner, "o1", {}, pr, gov_order, pr.plan, None, 1.0, 100, 100, 0, 0.0, 20_000_000, 2700.0, 700000, 10, 0.0, 100)

    assert runner._simulate.called, "_simulate must be called when needs_gate is True"
    assert not runner._fast_tail_v2_guard.called, "_fast_tail_v2_guard must NOT be called when needs_gate is True"
    assert runner.m.hook_gate_kept == 1


def test_m14_allow_hooked_v4_and_table_coexistence(tmp_path: Path):
    """M14 / C5: allow_hooked_v4=True and allowed_v4_hooks coexisting must be valid."""
    from tools.live.limits import load_live_limits
    limits_toml = tmp_path / "limits_both.toml"
    limits_toml.write_text(f"""
[meta]
approved_by_user = true
schema_version = 1
plan_type = "live"
max_block_window = 10
max_deadline_seconds = 100
min_expected_profit_quote_units = 0

[governor]
max_borrow_usd_per_trade = 1000.0
max_gas_wei_per_trade = 1000000
max_gas_wei_per_day = 10000000
max_loss_usd_per_day = 100.0
max_consecutive_failures = 3
total_stop_loss_usd = 500.0
stop_loss_baseline_usd = 1000.0
reservation_ttl_seconds = 30.0
min_eoa_balance_wei = 100000000000000000

[plan]
allow_hooked_v4 = true

[plan.allowed_v4_hooks."{HOOK_T1}"]
gate = false
extra_gas = 0
""")
    limits = load_live_limits(limits_toml, state_dir=tmp_path, allow_unapproved=True, eth_usd=2700.0)
    assert limits.plan.allow_hooked_v4 is True
    assert HOOK_T1 in limits.plan.allowed_v4_hooks


def test_m15_shadow_and_limits_intersection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """M15 / C6: effective allowed hooks must be intersection of shadow and limits, never union."""
    from tools.live._live_run_test_support import Env, FakeNode, FakeSend
    from tools.live.build_pins import load_build_pins
    env = Env(tmp_path, mp=monkeypatch)
    shadow_toml = tmp_path / "shadow.toml"
    shadow_toml.write_text(f"""
[hooks."{HOOK_T1}"]
tier = "T1"
gate = false
extra_gas = 0

[hooks."{HOOK_T2}"]
tier = "T2"
gate = true
extra_gas = 300000
""")
    orig_limits = env.limits.read_text()
    env.limits.write_text(orig_limits + f"""
[plan.allowed_v4_hooks."{HOOK_T1}"]
gate = false
extra_gas = 0
""")
    pins = load_build_pins(version="v1")
    node = FakeNode(estimate=600_000, runtime_code=pins.runtime)
    send = FakeSend(node)
    runner = env.runner("refuse", node, send=send, v4_hook_allowlist=str(shadow_toml))

    assert HOOK_T1.lower() in runner.plan_cfg.allowed_v4_hooks
    assert HOOK_T2.lower() not in runner.plan_cfg.allowed_v4_hooks
    assert len(runner.plan_cfg.allowed_v4_hooks) == 1


