"""R20-LIVE (A2) tests: tools.live.live_plan.build_live_plan."""
from __future__ import annotations

import math
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict

import pytest

from tools.live import live_plan
from tools.live.arbplan import LegSpec, encode_execute_arb
from tools.live.governor import USDG_ADDR, WETH_ADDR
from tools.live.live_plan import (
    PLAN_AMOUNT_EXCEEDS_CAP,
    PLAN_BAD_AMOUNT,
    PLAN_BAD_INPUT,
    PLAN_L2_BLOCK_IMPLAUSIBLE,
    PLAN_MIN_PROFIT_UNREACHABLE,
    PLAN_NO_ARB_PLAN,
    PLAN_NOT_TWO_LEG_LOOP,
    PLAN_POOL_TYPE_ALGEBRA,
    PLAN_POOL_TYPE_HOOKED_V4,
    PLAN_POOL_TYPE_UNKNOWN,
    PLAN_SELF_CHECK_FAILED,
    PLAN_TOKEN_NOT_WHITELISTED,
    LivePlanConfig,
    build_live_plan,
    classify_leg,
    compute_gross_min_profit,
    load_algebra_pools,
)
from tools.live.verify_arbplan_calldata import decode_execute_arb_calldata

POOL_A = "0x1111111111111111111111111111111111111111"
POOL_B = "0x2222222222222222222222222222222222222222"
HOOK = "0x3333333333333333333333333333333333333333"
OTHER_TOKEN = "0x4444444444444444444444444444444444444444"
ZERO = "0x" + "0" * 40

L2_HEAD = 77_000_050
NOW = 1_790_000_000
GAS_PRICE = 20_000_000  # wei
ETH_USD = 2700.0


def v3_leg(pool: str) -> str:
    return "0x" + LegSpec(kind="v3", pool=pool).encode().hex()


def v4_leg(hooks: str = ZERO, token0: str = ZERO, token1: str = USDG_ADDR) -> str:
    return "0x" + LegSpec(kind="v4", token0=token0, token1=token1, fee=3000, tick_spacing=60, hooks=hooks).encode().hex()


def v2_leg(pool: str = POOL_A) -> str:
    return "0x" + LegSpec(kind="v2", pool=pool, fee_bps=30).encode().hex()


def make_order(**over: Any) -> Dict[str, Any]:
    plan = {
        "legA": v3_leg(POOL_A),
        "legB": v3_leg(POOL_B),
        "tokenQuote": USDG_ADDR,
        "tokenBase": WETH_ADDR,
        "direction": 1,
        "amountIn": 25_000_000,
        "minProfit": 1,
        "deadline": 1,
        "maxBlockNumber": 1,
    }
    plan.update(over.pop("plan", {}))
    order: Dict[str, Any] = {
        "arb_plan": plan,
        "pair_token0": WETH_ADDR,
        "pair_token1": USDG_ADDR,
        "quote_raw_gross_profit_quote_units": 500_000,  # 0.5 USDG
        "gross_profit_usd": 0.5,
        "est_net_profit_usd": 0.4,
        "tax_cost_usd": 0.0,
        "detected_at_block": 77_000_000,
    }
    order.update(over)
    return order


def cfg(**over: Any) -> LivePlanConfig:
    base: Dict[str, Any] = dict(
        max_amount_in_by_asset={USDG_ADDR: 50_000_000, WETH_ADDR: 20_000_000_000_000_000},
    )
    base.update(over)
    return LivePlanConfig(**base)


def plan_for(order: Dict[str, Any], c: LivePlanConfig | None = None, **over: Any):
    kwargs: Dict[str, Any] = dict(
        l2_head_block=L2_HEAD, now_unix=NOW, gas_price_wei=GAS_PRICE, eth_usd=ETH_USD, quote_token_usd=1.0,
        cfg=c or cfg(),
    )
    kwargs.update(over)
    return build_live_plan(order, **kwargs)


# --------------------------------------------------------------------------- minProfit
def test_min_profit_is_gross_basis_and_exact():
    # 1,000,000 gas x 20,000,000 wei = 2e13 wei = 2e-5 ETH x 2700 = $0.054; x1.5 = 0.081; + 0.03 = $0.111
    res = plan_for(make_order())
    assert res.ok, res.reject_detail
    assert res.min_profit_raw == 111_000
    assert res.plan.min_profit == 111_000
    assert res.breakdown["gas_cost_usd_est"] == pytest.approx(0.054)
    assert res.breakdown["required_gross_usd"] == pytest.approx(0.111)


def test_min_profit_covers_gas_tax_and_target_never_est_net_fraction():
    # est_net is deliberately wildly different from the formula's answer: any 0.95 x est_net derivation
    # (the old basis) would give 380,000 here, not 111,000.
    order = make_order(est_net_profit_usd=0.4, tax_cost_usd=0.0)
    res = plan_for(order)
    assert res.min_profit_raw != int(0.95 * 400_000)
    assert res.min_profit_raw == 111_000
    # and with tax in the order, the floor moves by exactly the tax
    taxed = plan_for(make_order(tax_cost_usd=0.02))
    assert taxed.min_profit_raw == 131_000


def test_min_profit_rounds_up_never_down():
    # 0.111 / 0.999 = 0.111111... USDG = 111111.11 raw -> must be 111112
    res = plan_for(make_order(), quote_token_usd=0.999)
    assert res.ok
    assert res.min_profit_raw == 111_112
    raw, _ = compute_gross_min_profit(
        gas_limit_est=1_000_000, gas_price_wei=GAS_PRICE, eth_usd=ETH_USD, gas_buffer=1.5,
        tax_cost_usd=0.0, target_net_usd=0.03, quote_token_usd=0.999, decimals=6,
    )
    assert raw == math.ceil(Decimal("0.111") / Decimal("0.999") * 10**6)


def test_min_profit_weth_quote_uses_18_decimals_and_eth_price():
    order = make_order(
        plan={"tokenQuote": WETH_ADDR, "tokenBase": USDG_ADDR, "amountIn": 10**16},
        quote_raw_gross_profit_quote_units=10**15,
    )
    res = plan_for(order, quote_token_usd=ETH_USD)
    assert res.ok, res.reject_detail
    # $0.111 / $2700 per ETH = 4.1111e-5 ETH -> ceil in wei
    assert res.min_profit_raw == math.ceil(Decimal("0.111") / Decimal("2700") * 10**18)


def test_gas_limit_override_and_buffer_scale_the_floor():
    low = plan_for(make_order(), gas_limit_est=500_000)
    high = plan_for(make_order(), gas_limit_est=1_500_000)
    assert low.min_profit_raw < 111_000 < high.min_profit_raw
    assert plan_for(make_order(), cfg(gas_buffer=2.0)).min_profit_raw == 138_000  # 0.054*2 + 0.03


def test_unreachable_when_gross_below_floor_and_boundary_is_reachable():
    below = plan_for(make_order(quote_raw_gross_profit_quote_units=110_999))
    assert not below.ok and below.reject_code == PLAN_MIN_PROFIT_UNREACHABLE and below.plan is None
    assert below.calldata == ""
    exact = plan_for(make_order(quote_raw_gross_profit_quote_units=111_000))
    assert exact.ok


def test_gross_falls_back_to_usd_field_when_raw_units_absent():
    order = make_order(gross_profit_usd=0.05)
    del order["quote_raw_gross_profit_quote_units"]
    res = plan_for(order)
    assert res.reject_code == PLAN_MIN_PROFIT_UNREACHABLE
    order["gross_profit_usd"] = 0.2
    assert plan_for(order).ok


# --------------------------------------------------------------------------- maxBlock / deadline
def test_max_block_and_deadline_are_rederived_from_signing_time_head():
    order = make_order(detected_at_block=77_000_000)  # trigger block is long gone at signing time
    res = plan_for(order)
    assert res.ok
    assert res.plan.max_block_number == L2_HEAD + 3
    assert res.plan.max_block_number != 77_000_000 + 2  # the legacy "trigger block + 2"
    assert res.plan.deadline == NOW + 2
    decoded = decode_execute_arb_calldata(res.calldata)
    assert decoded["maxBlockNumber"] == L2_HEAD + 3
    assert decoded["deadline"] == NOW + 2
    assert decoded["minProfit"] == res.min_profit_raw


def test_slack_is_configurable():
    res = plan_for(make_order(), cfg(slack_blocks=7, slack_seconds=5))
    assert res.plan.max_block_number == L2_HEAD + 7
    assert res.plan.deadline == NOW + 5


def test_l1_scale_head_block_is_refused():
    res = plan_for(make_order(), l2_head_block=26_056_941)
    assert res.reject_code == PLAN_L2_BLOCK_IMPLAUSIBLE


# --------------------------------------------------------------------------- validations
def test_amount_must_be_positive_and_within_cap():
    assert plan_for(make_order(plan={"amountIn": 0})).reject_code == PLAN_BAD_AMOUNT
    assert plan_for(make_order(plan={"amountIn": -5})).reject_code == PLAN_BAD_AMOUNT
    assert plan_for(make_order(plan={"amountIn": 50_000_001})).reject_code == PLAN_AMOUNT_EXCEEDS_CAP
    assert plan_for(make_order(plan={"amountIn": 50_000_000})).ok
    # no cap configured for the quote asset: fail-closed
    assert plan_for(make_order(), cfg(max_amount_in_by_asset={})).reject_code == PLAN_AMOUNT_EXCEEDS_CAP


def test_token_whitelist_covers_quote_and_base_and_extras_extend_it():
    assert plan_for(make_order(plan={"tokenBase": OTHER_TOKEN}, pair_token0=OTHER_TOKEN)).reject_code == PLAN_TOKEN_NOT_WHITELISTED
    assert plan_for(make_order(plan={"tokenQuote": OTHER_TOKEN}, pair_token1=OTHER_TOKEN)).reject_code == PLAN_TOKEN_NOT_WHITELISTED
    extended = cfg(extra_tokens={OTHER_TOKEN: 18})
    assert plan_for(make_order(plan={"tokenBase": OTHER_TOKEN}, pair_token0=OTHER_TOKEN), extended).ok


def test_hooked_v4_refused_by_default_and_unhooked_v4_allowed():
    hooked = make_order(plan={"legA": v4_leg(hooks=HOOK)})
    res = plan_for(hooked)
    assert res.reject_code == PLAN_POOL_TYPE_HOOKED_V4
    assert plan_for(hooked, cfg(allow_hooked_v4=True)).ok
    assert plan_for(make_order(plan={"legA": v4_leg(hooks=ZERO)})).ok


def test_algebra_pool_refused_by_default():
    algebra = cfg(algebra_pools=frozenset({POOL_A}))
    res = plan_for(make_order(), algebra)
    assert res.reject_code == PLAN_POOL_TYPE_ALGEBRA
    assert plan_for(make_order(), cfg(algebra_pools=frozenset({POOL_A}), allow_algebra=True)).ok
    # a non-Algebra pool is untouched by the list
    assert plan_for(make_order(), cfg(algebra_pools=frozenset({OTHER_TOKEN}))).ok


def test_v2_leg_allowed_and_unknown_leg_refused():
    assert plan_for(make_order(plan={"legB": v2_leg()})).ok
    assert plan_for(make_order(plan={"legB": "0x" + "ab" * 50})).reject_code == PLAN_POOL_TYPE_UNKNOWN
    assert classify_leg(bytes.fromhex("ab" * 33)).kind == "unknown"


def test_only_two_leg_loops():
    assert plan_for(make_order(plan={"legB": "0x"})).reject_code == PLAN_NOT_TWO_LEG_LOOP
    assert plan_for(make_order(plan={"tokenBase": USDG_ADDR})).reject_code == PLAN_NOT_TWO_LEG_LOOP
    assert plan_for(make_order(plan={"direction": 3})).reject_code == PLAN_NOT_TWO_LEG_LOOP
    # a V4 leg on a different currency pair is not a loop on the plan's tokens
    wrong = make_order(plan={"legA": v4_leg(token0=OTHER_TOKEN, token1=USDG_ADDR)})
    assert plan_for(wrong).reject_code == PLAN_NOT_TWO_LEG_LOOP
    # order's own pair must match the plan tokens
    assert plan_for(make_order(pair_token0=OTHER_TOKEN)).reject_code == PLAN_NOT_TWO_LEG_LOOP


def test_missing_or_malformed_plan_and_bad_numeric_inputs():
    assert plan_for({"arbplan_error": "boom"}).reject_code == PLAN_NO_ARB_PLAN
    assert plan_for({"arb_plan": {"legA": "0x"}}).reject_code == PLAN_BAD_INPUT
    for bad in (dict(gas_price_wei=0), dict(eth_usd=0.0), dict(quote_token_usd=0.0), dict(now_unix=0), dict(eth_usd=float("nan"))):
        assert plan_for(make_order(), **bad).reject_code == PLAN_BAD_INPUT, bad


def test_business_refusals_never_raise():
    for order in ({}, {"arb_plan": None}, make_order(plan={"amountIn": "abc"})):
        res = plan_for(order)
        assert res.ok is False and res.reject_code


def test_self_check_catches_calldata_that_disagrees_with_the_plan(monkeypatch):
    real = live_plan.encode_execute_arb_calldata

    def tampered(plan):
        return encode_execute_arb(
            plan.leg_a, plan.leg_b, plan.token_quote, plan.token_base, plan.direction, plan.amount_in,
            plan.min_profit - 1, plan.deadline, plan.max_block_number,
        )

    monkeypatch.setattr(live_plan, "encode_execute_arb_calldata", tampered)
    res = plan_for(make_order())
    assert res.reject_code == PLAN_SELF_CHECK_FAILED and "minProfit" in res.reject_detail
    monkeypatch.setattr(live_plan, "encode_execute_arb_calldata", real)
    assert plan_for(make_order()).ok


def test_calldata_roundtrips_through_independent_decoder():
    res = plan_for(make_order())
    d = decode_execute_arb_calldata(res.calldata)
    assert d["amountIn"] == 25_000_000
    assert d["tokenQuote"].lower() == USDG_ADDR.lower()
    assert d["legA"] == v3_leg(POOL_A)


def test_config_validation():
    with pytest.raises(ValueError):
        LivePlanConfig(gas_buffer=0.9)
    with pytest.raises(ValueError):
        LivePlanConfig(gas_limit_est=0)
    with pytest.raises(ValueError):
        LivePlanConfig(slack_blocks=-1)


# --------------------------------------------------------------------------- algebra discovery
def test_load_algebra_pools_reads_curated_list_and_factory_members(tmp_path: Path):
    toml_path = tmp_path / "v.toml"
    toml_path.write_text(f'factories = ["0xFAC0"]\npools = ["{POOL_A.upper().replace("0X", "0x")}"]\n')
    reg = tmp_path / "reg.json"
    reg.write_text('{"pools": {"%s": {"factory": "0xfac0"}, "%s": {"factory": "0xother"}}}' % (POOL_B, OTHER_TOKEN))
    pools = load_algebra_pools(toml_path, reg)
    assert pools == frozenset({POOL_A, POOL_B})


def test_load_algebra_pools_from_repo_config_contains_known_sq5_pool():
    pools = load_algebra_pools()
    assert "0x7a35168956f129c032ec035cc47383a605a71df0" in pools
    assert len(pools) >= 7
