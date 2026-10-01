"""R20-LIVE (A2) tests: tools.live.live_plan.build_live_plan."""
from __future__ import annotations

import math
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, Optional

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
    PLAN_TAX_NONZERO,
    PLAN_TAX_STALE,
    PLAN_TAX_UNKNOWN,
    PLAN_TOKEN_NOT_WHITELISTED,
    LivePlanConfig,
    build_live_plan,
    classify_leg,
    compute_gross_min_profit,
    load_algebra_pools,
)
from tools.live.verify_arbplan_calldata import decode_execute_arb_calldata
from tools.shadow.pool_watchlist import V4_POOL_MANAGER_ADDRESS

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


def iso(unix: float) -> str:
    return datetime.fromtimestamp(unix, tz=timezone.utc).isoformat()


def tax_entry(deficit: Optional[float] = 0.0, *, age: float = 100.0, status: str = "OK", rule_version: int = 1) -> Dict[str, Any]:
    return {
        "status": status, "deficit_bps": deficit, "sent": 10**18, "received": 10**18,
        "rule_version": rule_version, "probed_at_utc": iso(NOW - age),
    }


def tax_cache(token: str, *, entries: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
    """A cache in the real rh_tax_probe_cache.json shape with zero-tax fresh entries for `token` on every
    recipient the tests use (V3 pools A/B, V2 pair A, the V4 PoolManager); `entries` overrides by key."""
    res = {}
    for kind, recipient in (("V3_POOL", POOL_A), ("V3_POOL", POOL_B), ("V2_PAIR", POOL_A), ("V4_POOLMANAGER", V4_POOL_MANAGER_ADDRESS)):
        res[f"{token.lower()}|{kind}|{recipient.lower()}"] = tax_entry()
    res.update(entries or {})
    return {"schema_version": "ats-tax-probe-cache/1.0", "slots": {}, "tax_results": res, "meta": {}}


def key(token: str, kind: str, recipient: str) -> str:
    return f"{token.lower()}|{kind}|{recipient.lower()}"


def full_tax_cache(**kw: Any) -> Dict[str, Any]:
    c = tax_cache(WETH_ADDR, **kw)
    c["tax_results"].update(tax_cache(OTHER_TOKEN)["tax_results"])
    c["tax_results"].update(tax_cache(USDG_ADDR)["tax_results"])
    return c


def cfg(**over: Any) -> LivePlanConfig:
    base: Dict[str, Any] = dict(
        max_amount_in_by_asset={USDG_ADDR: 50_000_000, WETH_ADDR: 20_000_000_000_000_000},
        tax_cache=full_tax_cache(),
        gas_limit_est=1_000_000,  # the formula tests below are worked with 1,000,000 gas; the real default is pinned in test_defaults_*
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
    assert res.plan.max_block_number == L2_HEAD + 5
    assert res.plan.max_block_number != 77_000_000 + 2  # the legacy "trigger block + 2"
    assert res.plan.deadline == NOW + 2
    decoded = decode_execute_arb_calldata(res.calldata)
    assert decoded["maxBlockNumber"] == L2_HEAD + 5
    assert decoded["deadline"] == NOW + 2
    assert decoded["minProfit"] == res.min_profit_raw


def test_defaults_gas_limit_est_600k_and_slack_5_blocks_2_seconds():
    # R2 diagnosis: real estimateGas 384k-535k -> 600,000; the public RPC head lags 2-6 blocks -> 5 blocks of slack
    d = LivePlanConfig()
    assert d.gas_limit_est == 600_000
    assert d.slack_blocks == 5 and d.slack_seconds == 2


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


def test_only_the_quote_token_is_whitelisted_and_quote_tokens_param_extends_it():
    assert plan_for(make_order(plan={"tokenQuote": OTHER_TOKEN}, pair_token1=OTHER_TOKEN)).reject_code == PLAN_TOKEN_NOT_WHITELISTED
    # tokenBase is NOT whitelisted: a non-whitelisted base with a clean tax record is fine
    assert plan_for(make_order(plan={"tokenBase": OTHER_TOKEN}, pair_token0=OTHER_TOKEN)).ok
    extended = cfg(quote_tokens={WETH_ADDR: 18, USDG_ADDR: 6, OTHER_TOKEN: 18},
                   max_amount_in_by_asset={OTHER_TOKEN: 10**18})
    assert plan_for(make_order(plan={"tokenQuote": OTHER_TOKEN, "tokenBase": WETH_ADDR, "amountIn": 10**17},
                               pair_token0=WETH_ADDR, pair_token1=OTHER_TOKEN,
                               quote_raw_gross_profit_quote_units=2 * 10**17), extended, quote_token_usd=1.0).ok


# --------------------------------------------------------------------------- tokenBase transfer-tax gate
def test_clean_fresh_zero_tax_cache_allows_and_both_legs_are_checked():
    assert plan_for(make_order()).ok
    cache = full_tax_cache(entries={key(WETH_ADDR, "V3_POOL", POOL_B): tax_entry(25.0)})
    res = plan_for(make_order(), cfg(tax_cache=cache))
    assert res.reject_code == PLAN_TAX_NONZERO and "V3_POOL" in res.reject_detail  # the second leg alone is enough


def test_missing_cache_empty_cache_or_missing_entry_is_tax_unknown():
    assert plan_for(make_order(), cfg(tax_cache=None)).reject_code == PLAN_TAX_UNKNOWN
    assert plan_for(make_order(), cfg(tax_cache={"tax_results": {}})).reject_code == PLAN_TAX_UNKNOWN
    cache = full_tax_cache()
    del cache["tax_results"][key(WETH_ADDR, "V3_POOL", POOL_A)]
    assert plan_for(make_order(), cfg(tax_cache=cache)).reject_code == PLAN_TAX_UNKNOWN
    # a cache that only knows OTHER tokens says nothing about WETH
    assert plan_for(make_order(), cfg(tax_cache=tax_cache(OTHER_TOKEN))).reject_code == PLAN_TAX_UNKNOWN


@pytest.mark.parametrize("entry", [
    tax_entry(None),                       # no numeric deficit
    tax_entry(0.0, status="SLOT_PROBE_FAILED"),
    tax_entry(0.0, status="TAX_PROBE_FAILED"),
    tax_entry(0.0, rule_version=2),        # measured under a different rule
    {"status": "OK", "deficit_bps": 0.0, "rule_version": 1},  # no timestamp
    {"status": "OK", "deficit_bps": 0.0, "rule_version": 1, "probed_at_utc": "garbage"},
])
def test_unusable_entries_are_tax_unknown_never_zero_tax(entry):
    cache = full_tax_cache(entries={key(WETH_ADDR, "V3_POOL", POOL_A): entry})
    assert plan_for(make_order(), cfg(tax_cache=cache)).reject_code == PLAN_TAX_UNKNOWN


def test_stale_entry_uses_the_caches_24h_ttl_and_future_timestamps_are_stale():
    old = full_tax_cache(entries={key(WETH_ADDR, "V3_POOL", POOL_A): tax_entry(0.0, age=24 * 3600 + 1)})
    assert plan_for(make_order(), cfg(tax_cache=old)).reject_code == PLAN_TAX_STALE
    edge = full_tax_cache(entries={key(WETH_ADDR, "V3_POOL", POOL_A): tax_entry(0.0, age=24 * 3600)})
    assert plan_for(make_order(), cfg(tax_cache=edge)).ok  # age <= ttl is fresh, same rule as get_cached_tax_result
    future = full_tax_cache(entries={key(WETH_ADDR, "V3_POOL", POOL_A): tax_entry(0.0, age=-60)})
    assert plan_for(make_order(), cfg(tax_cache=future)).reject_code == PLAN_TAX_STALE
    assert live_plan._tax_gate.DEFAULT_TTL_SECONDS == 24 * 3600
    # custom ttl and a tax-time override (health tooling)
    assert plan_for(make_order(), cfg(tax_cache=old, tax_ttl_seconds=3 * 24 * 3600)).ok
    two_days = full_tax_cache(entries={k: tax_entry(0.0, age=2 * 24 * 3600) for k in full_tax_cache()["tax_results"]})
    assert plan_for(make_order(), cfg(tax_cache=two_days)).reject_code == PLAN_TAX_STALE
    assert plan_for(make_order(), cfg(tax_cache=two_days), tax_now_unix=NOW - 2 * 24 * 3600 + 3600).ok  # as of an earlier moment


def test_nonzero_tax_is_refused_and_tolerance_is_strict_by_default():
    cache = full_tax_cache(entries={key(WETH_ADDR, "V3_POOL", POOL_A): tax_entry(0.01)})
    assert plan_for(make_order(), cfg(tax_cache=cache)).reject_code == PLAN_TAX_NONZERO
    negative = full_tax_cache(entries={key(WETH_ADDR, "V3_POOL", POOL_A): tax_entry(-5.0)})
    assert plan_for(make_order(), cfg(tax_cache=negative)).reject_code == PLAN_TAX_NONZERO
    assert plan_for(make_order(), cfg(tax_cache=cache, tax_tolerance_bps=0.5)).ok


def test_precedence_nonzero_over_unknown_over_stale():
    cache = full_tax_cache(entries={
        key(WETH_ADDR, "V3_POOL", POOL_A): tax_entry(0.0, age=10 * 24 * 3600),  # stale
        key(WETH_ADDR, "V3_POOL", POOL_B): tax_entry(None),                       # unknown
    })
    assert plan_for(make_order(), cfg(tax_cache=cache)).reject_code == PLAN_TAX_UNKNOWN
    cache["tax_results"][key(WETH_ADDR, "V3_POOL", POOL_B)] = tax_entry(100.0)    # nonzero
    assert plan_for(make_order(), cfg(tax_cache=cache)).reject_code == PLAN_TAX_NONZERO


def test_leg_kinds_map_to_the_shadow_cache_recipient_keys():
    # V2 leg -> V2_PAIR|pair ; V4 leg -> V4_POOLMANAGER|PoolManager. Dropping those entries must refuse.
    for leg, kind, recipient in ((v2_leg(POOL_A), "V2_PAIR", POOL_A), (v4_leg(), "V4_POOLMANAGER", V4_POOL_MANAGER_ADDRESS)):
        order = make_order(plan={"legB": leg})
        assert plan_for(order).ok
        cache = full_tax_cache()
        del cache["tax_results"][key(WETH_ADDR, kind, recipient)]
        assert plan_for(order, cfg(tax_cache=cache)).reject_code == PLAN_TAX_UNKNOWN


def test_tax_gate_can_only_be_bypassed_by_the_explicit_analysis_flag():
    assert LivePlanConfig().require_base_tax_clear is True
    assert plan_for(make_order(), cfg(tax_cache=None, require_base_tax_clear=False)).ok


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
