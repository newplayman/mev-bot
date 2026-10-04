#!/usr/bin/env python3
"""
Unit and end-to-end tests for live plan and live runner hook allowlist integration.
Covers validations V5, V6, V7, C3, C4, C5, C6 and reviewer witnesses L2, L3, L5, L6, W2.
"""
import json
import math
import os
import sys
from pathlib import Path
from typing import Optional
import pytest
from Crypto.Hash import keccak
from eth_account.typed_transactions import TypedTransaction
from hexbytes import HexBytes

from tools.live.arbplan import LegSpec, EXECUTE_ARB_SELECTOR
from tools.live.governor import USDG_ADDR, WETH_ADDR
from tools.live.limits import LimitsError, _parse_allowed_v4_hooks, load_live_limits
from tools.live.live_plan import (
    PLAN_POOL_TYPE_HOOKED_V4,
    PLAN_POOL_TYPE_HOOKED_V4_DYNAMIC_FEE,
    PLAN_POOL_HOOK_DENIED,
    HookGate,
    LivePlanConfig,
    build_live_plan,
    compute_gross_min_profit,
)
from tools.live.live_runner import LiveRunner, RunnerConfig
from tools.live._live_run_test_support import Env, LIMITS_TOML, FakeSend, POOL_B, make_order
from tools.live.build_pins import load_build_pins
from tools.live.test_guard_gate import GuardGateFakeNode
from tools.live.test_live_plan import cfg, plan_for
from tools.shadow.hook_policy import HookPolicyError, load_hook_policy

HOOK_T1 = "0xd405e0dff2d0cc7eaa48b3aec2e3f2456c072000"
HOOK_T2 = "0xc52fc52698479e42f0da9a8a75296ec3871454c0"
HOOK_F4F = "0xf4f48bf7c0333ab56d418bdd5118d48674d6d040"
HOOK_UNALLOWED = "0x1111111111111111111111111111111111111111"
ASRD_HOOK = "0xe5e702641ea86f4ae6cc3cdaed2b886f976be044"
ZERO = "0x" + "0" * 40
L2_HEAD = 77_000_050
NOW = 1_790_000_000
GAS_PRICE = 20_000_000
ETH_USD = 2700.0


def addr_with_flags(flags: int, salt: int = 0x1234) -> str:
    return "0x" + f"{(salt << 14) | flags:040x}"


def _entry(addr: str, tier="T2", extra=1000, gate="true", ev="x") -> str:
    return f'[hooks."{addr}"]\ntier = "{tier}"\nextra_gas = {extra}\ngate = {gate}\nevidence = "{ev}"\n'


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


def _gate_calls(node):
    return [
        c for c in node.calls
        if c["method"] == "eth_call"
        and c["params"][0].get("to", "").lower() == node.executor.lower()
        and c["params"][0].get("data", "").startswith(EXECUTE_ARB_SELECTOR)
    ]


def _sent_gas(send):
    raw = HexBytes(send.payloads[-1]["params"][0])
    return TypedTransaction.from_bytes(raw).as_dict()["gas"] if raw[0] < 0x7F else None


def _e2e_env(tmp_path, monkeypatch, signed_table: str, shadow_hooks=(HOOK_T2, HOOK_T1), allow_hooked="false", max_gas_cap=None, shadow_deny=()):
    env = Env(tmp_path, mp=monkeypatch)
    txt = LIMITS_TOML.replace("allow_hooked_v4 = false", f"allow_hooked_v4 = {allow_hooked}")
    if max_gas_cap is not None:
        txt = txt.replace("max_gas_wei_per_trade = 2000000000000000", f"max_gas_wei_per_trade = {int(max_gas_cap)}")
    env.limits.write_text(txt + signed_table)
    shadow = tmp_path / "shadow_allow.toml"
    deny_lines = f'deny_pools = {json.dumps(list(shadow_deny))}\n' if shadow_deny else ""
    shadow_content = deny_lines + "".join(
        _entry(h, "T2" if h in (HOOK_T2, HOOK_F4F) else "T1",
               300000 if h == HOOK_T2 else (20000 if h == HOOK_F4F else 0),
               "true" if h in (HOOK_T2, HOOK_F4F) else "false")
        for h in shadow_hooks
    )
    shadow.write_text(shadow_content)
    return env, shadow


SIGNED_BOTH = f'\n[plan.allowed_v4_hooks."{HOOK_T2}"]\ngate = true\nextra_gas = 300000\n[plan.allowed_v4_hooks."{HOOK_T1}"]\ngate = false\nextra_gas = 0\n'


def _hooked_order(env, hook_a, hook_b=None, fee_a=500, fee_b=1000):
    la = v4_leg(hook_a, fee_a)
    lb = v4_leg(hook_b, fee_b, token0="0x" + "00" * 20) if hook_b else v3_leg(POOL_B)
    pa = "0x" + keccak.new(digest_bits=256).update(bytes.fromhex(la[2:])).hexdigest()
    guards = [{"pool": pa, "value": 10**18, "block": 77000000, "log_index": 1}]
    wl = [pa[2:]]
    if hook_b:
        pb = "0x" + keccak.new(digest_bits=256).update(bytes.fromhex(lb[2:])).hexdigest()
        guards.append({"pool": pb, "value": 2 * 10**18, "block": 77000000, "log_index": 2})
        wl.append(pb[2:])
    else:
        guards.append({"pool": POOL_B, "value": 2 * 10**18, "block": 77000000, "log_index": 2})
    env.pools.write_text(json.dumps(["0x" + w for w in wl] + [POOL_B, "0x1111111111111111111111111111111111111111"]))
    return make_order(idx=1, guard_observed=guards, plan={"legA": la, "legB": lb})


def _run_live(env, tmp_path, order, shadow, name, hooks_flag=True, receipt=True, version="v2", **rkw):
    pins = load_build_pins(version=version)
    node = GuardGateFakeNode(estimate=600_000, runtime_code=pins.runtime)
    node.auto_receipt = receipt
    node.receipt_profit = 300_000
    send = FakeSend(node)
    kw = dict(executor_version=version, live_fast_path=True, v2_guard_replaces_gate=True, state_dir=tmp_path / name)
    if version == "v1":
        kw.update(live_fast_path=False, v2_guard_replaces_gate=False)
    if hooks_flag:
        kw["v4_hook_allowlist"] = str(shadow)
    kw.update(rkw)
    r = env.runner("live", node, send=send, **kw)
    return r, node, send


# ==============================================================================
# Limits and Static Validation Tests
# ==============================================================================

def test_v5_c3_limits_strong_validation_fail_closed():
    """V5 / C3: limits parser fail closed on any invalid hook entry."""
    p = Path("test_limits.toml")
    valid_raw = {
        HOOK_T1: {"extra_gas": 0, "gate": False},
        HOOK_T2: {"extra_gas": 300000, "gate": True},
    }
    parsed = _parse_allowed_v4_hooks(valid_raw, p)
    assert len(parsed) == 2
    assert parsed[HOOK_T1] == HookGate(extra_gas=0, gate=False)
    assert parsed[HOOK_T2] == HookGate(extra_gas=300000, gate=True)

    with pytest.raises(LimitsError, match="invalid hook address format"):
        _parse_allowed_v4_hooks({"not_an_address": {"extra_gas": 0, "gate": False}}, p)

    hook_bsrd = "0x0000000000000000000000000000000000000008"
    with pytest.raises(LimitsError, match="BSRD"):
        _parse_allowed_v4_hooks({hook_bsrd: {"extra_gas": 0, "gate": True}}, p)

    hook_asrd = "0x0000000000000000000000000000000000000004"
    with pytest.raises(LimitsError, match="ASRD"):
        _parse_allowed_v4_hooks({hook_asrd: {"extra_gas": 0, "gate": True}}, p)

    with pytest.raises(LimitsError, match="T1"):
        _parse_allowed_v4_hooks({HOOK_T2: {"extra_gas": 0, "gate": False}}, p)

    with pytest.raises(LimitsError, match="extra_gas"):
        _parse_allowed_v4_hooks({HOOK_T1: {"extra_gas": -1, "gate": False}}, p)
    with pytest.raises(LimitsError, match="extra_gas"):
        _parse_allowed_v4_hooks({HOOK_T2: {"extra_gas": 1_000_001, "gate": True}}, p)

    with pytest.raises(LimitsError, match="unknown fields"):
        _parse_allowed_v4_hooks({HOOK_T1: {"extra_gas": 0, "gate": False, "mystery": True}}, p)

    too_many = {f"0x{i:040x}": {"extra_gas": 0, "gate": False} for i in range(1, 10)}
    with pytest.raises(LimitsError, match="max is 8"):
        _parse_allowed_v4_hooks(too_many, p)


def test_v5b_signed_address_strict_hex():
    """L4d: Signed table strictly rejects underscores and invalid characters."""
    p = Path("test_limits.toml")
    weird = "0x" + "d405e0dff2d0cc7eaa48b3aec2e3f2456c07_000"[:40]
    with pytest.raises(LimitsError, match="invalid hook address format"):
        _parse_allowed_v4_hooks({weird: {"gate": False}}, p)


@pytest.mark.parametrize("flags", [0x80, 0x40])
def test_w2_2_signed_table_swap_bits_single_bit_check(flags):
    """W2_2 & R42/R43: Signed loader rejects gate=false with BEFORE_SWAP (bit7) or AFTER_SWAP (bit6)."""
    p = Path("test_limits.toml")
    a = addr_with_flags(flags | 0x1000)
    with pytest.raises(LimitsError, match="T1"):
        _parse_allowed_v4_hooks({a: {"extra_gas": 0, "gate": False}}, p)
    # But gate=true is accepted
    res = _parse_allowed_v4_hooks({a: {"extra_gas": 0, "gate": True}}, p)
    assert res[a].gate is True


def test_v6_gas_calculation_with_extra_gas():
    """V6: Extra gas increases gas_limit and minProfit floor."""
    cfg_base = cfg(
        gas_limit_est=700000,
        allowed_v4_hooks={
            HOOK_T1: HookGate(extra_gas=0, gate=False),
            HOOK_T2: HookGate(extra_gas=300000, gate=True),
        },
    )

    res_t1 = plan_for(dummy_order(v4_leg(hooks=HOOK_T1), v3_leg()), c=cfg_base)
    assert res_t1.ok and res_t1.extra_gas == 0 and res_t1.gas_limit == 700000 and not res_t1.needs_gate

    res_t2 = plan_for(dummy_order(v4_leg(hooks=HOOK_T2), v3_leg()), c=cfg_base)
    assert res_t2.ok and res_t2.extra_gas == 300000 and res_t2.gas_limit == 1_000_000 and res_t2.needs_gate
    assert res_t2.breakdown.get("hook_extra_gas") == 300000
    assert res_t2.min_profit_raw > res_t1.min_profit_raw


def test_c4_dynamic_fee_always_rejected():
    """C4: Pools with fee == 0x800000 are rejected even if hook is allowlisted."""
    cfg_allow = cfg(allowed_v4_hooks={HOOK_T1: HookGate(extra_gas=0, gate=False)})
    order_dyn = dummy_order(v4_leg(hooks=HOOK_T1, fee=0x800000), v3_leg())
    res_dyn = plan_for(order_dyn, c=cfg_allow)
    assert not res_dyn.ok
    assert res_dyn.reject_code == PLAN_POOL_TYPE_HOOKED_V4_DYNAMIC_FEE


def test_c5_allow_hooked_v4_semantics_unchanged():
    """C5: When allow_hooked_v4 is True, any hook is allowed (wildcard)."""
    cfg_wildcard = cfg(allow_hooked_v4=True, allowed_v4_hooks={})
    res = plan_for(dummy_order(v4_leg(hooks=HOOK_UNALLOWED), v3_leg()), c=cfg_wildcard)
    assert res.ok

    cfg_strict = cfg(allow_hooked_v4=False, allowed_v4_hooks={})
    res_strict = plan_for(dummy_order(v4_leg(hooks=HOOK_UNALLOWED), v3_leg()), c=cfg_strict)
    assert not res_strict.ok
    assert res_strict.reject_code == PLAN_POOL_TYPE_HOOKED_V4


def test_m5_live_plan_config_default_empty():
    """M5: LivePlanConfig.allowed_v4_hooks must be empty by default."""
    conf = LivePlanConfig()
    assert conf.allowed_v4_hooks == {}


def test_m6_live_plan_rejects_unallowed_hooks_even_if_static_fee():
    """M6: plan_for must reject hooked pools not in allowed_v4_hooks even if static fee."""
    cfg_allow = cfg(allow_hooked_v4=False, allowed_v4_hooks={HOOK_T1: HookGate(extra_gas=0, gate=False)})
    res = plan_for(dummy_order(v4_leg(hooks=HOOK_UNALLOWED, fee=3000), v3_leg()), c=cfg_allow)
    assert not res.ok and res.reject_code == PLAN_POOL_TYPE_HOOKED_V4


def test_m7_classify_leg_fee_slice():
    """M7: classify_leg must correctly parse fee from leg[64:96]."""
    from tools.live.live_plan import classify_leg
    leg_bytes = LegSpec(kind="v4", token0=ZERO, token1=USDG_ADDR, fee=0x800000, tick_spacing=60, hooks=HOOK_T1).encode()
    res = classify_leg(leg_bytes)
    assert res.fee == 0x800000


def test_m8_extra_gas_increases_min_profit():
    """M8: extra_gas increases min_profit."""
    cfg_base = cfg(
        gas_limit_est=700000,
        allowed_v4_hooks={
            HOOK_T1: HookGate(extra_gas=0, gate=False),
            HOOK_T2: HookGate(extra_gas=300000, gate=True),
        },
    )
    res_t1 = plan_for(dummy_order(v4_leg(hooks=HOOK_T1), v3_leg()), c=cfg_base)
    res_t2 = plan_for(dummy_order(v4_leg(hooks=HOOK_T2), v3_leg()), c=cfg_base)
    assert res_t2.min_profit_raw > res_t1.min_profit_raw


def test_m14_allow_hooked_v4_and_table_coexistence(tmp_path: Path):
    """M14 / C5: allow_hooked_v4=True and allowed_v4_hooks coexisting prints WARNING."""
    limits_toml = tmp_path / "limits_both.toml"
    limits_toml.write_text(f"""
[meta]
approved_by_user = true
status = "TEST"
[governor]
max_borrow_usd_per_trade = 1000.0
max_gas_wei_per_trade = 1000000
max_gas_wei_per_day = 10000000
max_loss_usd_per_day = 100.0
max_consecutive_failures = 3
total_stop_loss_usd = 500.0
stop_loss_baseline_usd = 1000.0
day_boundary_tz = "UTC"
min_eoa_balance_wei = 100000000000000000
reservation_ttl_seconds = 30.0
inflight_worst_loss_usd_default = 0.0
[stages.canary]
max_orders_total = 1
[stages.window]
max_orders_total = 20
[plan]
allow_hooked_v4 = true
[plan.allowed_v4_hooks."{HOOK_T1}"]
gate = false
extra_gas = 0
""")
    limits = load_live_limits(limits_toml, state_dir=tmp_path / "gov", allow_unapproved=True, eth_usd=2700.0, stage="window")
    assert limits.plan.allow_hooked_v4 is True
    assert HOOK_T1 in limits.plan.allowed_v4_hooks


# ==============================================================================
# Reviewer Witness Ports (L2, L3, W2, L5, L6)
# ==============================================================================

def test_l2_two_c52_legs_gas_and_min_profit():
    """L2 & R6: Two C52 legs sum extra_gas, and minProfit matches independent formula."""
    tab = {HOOK_T2: HookGate(300000, True), HOOK_T1: HookGate(0, False)}
    leg_c52_1 = v4_leg(HOOK_T2, fee=500)
    leg_c52_2 = v4_leg(HOOK_T2, fee=1000, token0="0x" + "00" * 20)
    order_2c52 = dummy_order(leg_c52_1, leg_c52_2)

    cfg_run = cfg(gas_limit_est=700000, allowed_v4_hooks=tab)
    r2 = plan_for(order_2c52, c=cfg_run)
    assert r2.ok and r2.extra_gas == 600000 and r2.gas_limit == 1_300_000 and r2.needs_gate

    r1 = plan_for(dummy_order(leg_c52_1, v3_leg()), c=cfg_run)
    r0 = plan_for(dummy_order(v4_leg(HOOK_T1, fee=500), v3_leg()), c=cfg_run)
    assert r0.min_profit_raw < r1.min_profit_raw < r2.min_profit_raw

    ref, _ = compute_gross_min_profit(
        gas_limit_est=1_300_000,
        gas_price_wei=GAS_PRICE,
        eth_usd=ETH_USD,
        gas_buffer=1.5,
        tax_cost_usd=0.0,
        target_net_usd=0.03,
        quote_token_usd=1.0,
        decimals=6,
    )
    assert r2.min_profit_raw == ref


def test_w2_1_needs_gate_and_extra_gas_independent_of_leg_order():
    """W2_1 & R6 & R28: Gate and extra_gas are independent of leg ordering."""
    tab = {HOOK_T2: HookGate(300000, True), HOOK_T1: HookGate(0, False), HOOK_F4F: HookGate(20000, True)}
    for a, b in ((HOOK_T2, HOOK_T1), (HOOK_T1, HOOK_T2), (HOOK_F4F, HOOK_T1), (HOOK_T1, HOOK_F4F)):
        r = plan_for(dummy_order(v4_leg(a, 500), v4_leg(b, 1000, token0="0x" + "00" * 20)), c=cfg(allowed_v4_hooks=tab))
        assert r.ok and r.needs_gate is True, (a, b)
        assert r.extra_gas == tab[a].extra_gas + tab[b].extra_gas, (a, b)

    for a, b in ((HOOK_T2, HOOK_UNALLOWED), (HOOK_UNALLOWED, HOOK_T2)):
        r = plan_for(dummy_order(v4_leg(a, 500), v4_leg(b, 1000, token0="0x" + "00" * 20)), c=cfg(allowed_v4_hooks=tab))
        assert not r.ok, (a, b)

    r_none = plan_for(dummy_order(v4_leg(HOOK_T1, 500), v4_leg(HOOK_T1, 1000, token0="0x" + "00" * 20)), c=cfg(allowed_v4_hooks=tab))
    assert r_none.ok and r_none.needs_gate is False and r_none.extra_gas == 0


def test_l3_fast_gas_limit_covers_two_c52_legs(tmp_path: Path):
    """L3: _fast_gas_limit correctly accounts for 600,000 extra gas."""
    from unittest.mock import MagicMock
    runner = MagicMock(spec=LiveRunner)
    runner.plan_cfg = MagicMock()
    runner.plan_cfg.gas_limit_est = 700000
    runner.cfg = RunnerConfig(mode="refuse", orders_path=tmp_path, out_dir=tmp_path, tax_cache_path=tmp_path, gas_limit_multiplier=1.3)
    assert LiveRunner._fast_gas_limit(runner, extra_gas=600000) == math.ceil(1_300_000 * 1.3)
    assert LiveRunner._fast_gas_limit(runner) == math.ceil(700000 * 1.3)


def test_l5_e2e_gate_true_leg_runs_final_gate_under_guard_replaces_gate_on(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """L5: T1 (gate=false) skips final gate under v2_guard_replaces_gate=True in LIVE mode."""
    env, shadow = _e2e_env(tmp_path, monkeypatch, SIGNED_BOTH)
    o1 = _hooked_order(env, HOOK_T1)
    r, node, send = _run_live(env, tmp_path, o1, shadow, "st_t1")
    try:
        r.startup()
        n0 = len(node.calls)
        r.process_order(o1)
        calls = node.calls[n0:]
        assert len(_gate_calls(type("N", (), {"calls": calls, "executor": node.executor}))) == 0
        assert r.m.sent == 1 and r.m.v2_gate_skipped == 1 and r.m.hook_gate_kept == 0
    finally:
        r.finish()


def test_l5b_e2e_c52_leg_forces_the_final_gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """L5b & R7 & R8 & R24 & R45: C52 forces final gate in LIVE mode; gas limit includes extra_gas."""
    env, shadow = _e2e_env(tmp_path, monkeypatch, SIGNED_BOTH)
    o = _hooked_order(env, HOOK_T2)
    r, node, send = _run_live(env, tmp_path, o, shadow, "st_c52")
    try:
        r.startup()
        n0 = len(node.calls)
        r.process_order(o)
        calls = node.calls[n0:]
        gc = _gate_calls(type("N", (), {"calls": calls, "executor": node.executor}))
        assert len(gc) == 1, "gate=true leg must run exactly one final-gate eth_call"
        assert gc[0]["params"][1] == hex(r._max_head)
        assert r.m.hook_gate_kept == 1 and r.m.v2_gate_skipped == 0 and r.m.sent == 1 and r.m.hook_allowlist_orders >= 1
        assert _sent_gas(send) == math.ceil(1_000_000 * 1.3)
    finally:
        r.finish()


def test_l5c_e2e_c52_gate_revert_blocks_the_send(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """L5c: Revert in final gate stops transaction broadcast."""
    env, shadow = _e2e_env(tmp_path, monkeypatch, SIGNED_BOTH)
    o = _hooked_order(env, HOOK_T2)
    r, node, send = _run_live(env, tmp_path, o, shadow, "st_c52rev")
    node.call_error = {"code": 3, "message": "execution reverted"}
    try:
        r.startup()
        r.process_order(o)
        assert r.m.sent == 0 and not send.payloads and r.m.skipped_dead_at_latest == 1 and r.m.hook_gate_kept == 1
    finally:
        r.finish()


def test_l5d_e2e_two_c52_legs_gas_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """L5d: Two C52 legs produce sent gas of ceil(1,300,000 * 1.3)."""
    env, shadow = _e2e_env(tmp_path, monkeypatch, SIGNED_BOTH)
    o = _hooked_order(env, HOOK_T2, HOOK_T2)
    r, node, send = _run_live(env, tmp_path, o, shadow, "st_2c52")
    try:
        r.startup()
        r.process_order(o)
        assert r.m.sent == 1
        assert _sent_gas(send) == math.ceil(1_300_000 * 1.3)
        assert r.m.hook_gate_kept == 1
    finally:
        r.finish()


def test_l5e_e2e_max_gas_cap_sees_the_extra_gas(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """L5e & R4: Governor max_gas_wei_per_trade blocks C52 but allows T1 in fast-path."""
    from tools.live.live_runner import DEFAULT_MAX_FEE_MULTIPLIER
    max_fee = math.ceil(GAS_PRICE * DEFAULT_MAX_FEE_MULTIPLIER)
    cap = 910_000 * max_fee
    env, shadow = _e2e_env(tmp_path, monkeypatch, SIGNED_BOTH, max_gas_cap=cap)

    o1 = _hooked_order(env, HOOK_T1)
    r1, _, _ = _run_live(env, tmp_path, o1, shadow, "st_cap_t1")
    try:
        r1.startup()
        r1.process_order(o1)
        assert r1.m.sent == 1
    finally:
        r1.finish()

    o2 = _hooked_order(env, HOOK_T2)
    r2, _, send2 = _run_live(env, tmp_path, o2, shadow, "st_cap_c52")
    try:
        r2.startup()
        r2.process_order(o2)
        assert r2.m.sent == 0 and not send2.payloads and r2.m.rej_governor.get("max_gas_per_trade", 0) == 1
    finally:
        r2.finish()


def test_l5f_e2e_non_fast_path_governor_sees_extra_gas(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """L5f & R5: Governor gas check sees extra_gas in non-fast-path (v1)."""
    from tools.live.live_runner import DEFAULT_MAX_FEE_MULTIPLIER
    max_fee = math.ceil(GAS_PRICE * DEFAULT_MAX_FEE_MULTIPLIER)
    cap = 780_000 * max_fee
    env, shadow = _e2e_env(tmp_path, monkeypatch, SIGNED_BOTH, max_gas_cap=cap)

    o1 = _hooked_order(env, HOOK_T1)
    r1, _, _ = _run_live(env, tmp_path, o1, shadow, "st_nf_t1", version="v1")
    try:
        r1.startup()
        r1.process_order(o1)
        assert r1.m.sent == 1
    finally:
        r1.finish()

    o2 = _hooked_order(env, HOOK_T2)
    r2, _, send2 = _run_live(env, tmp_path, o2, shadow, "st_nf_c52", version="v1")
    try:
        r2.startup()
        r2.process_order(o2)
        assert r2.m.sent == 0 and not send2.payloads and r2.m.rej_governor.get("max_gas_per_trade", 0) == 1
    finally:
        r2.finish()


def test_l6_intersection_matrix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture):
    """L6 & R2: Effective allowed hooks = shadow ∩ signed, warnings on differences."""
    # 1. Shadow has T2 and T1, signed only has T1 -> effective is only T1, warning on T2
    env, shadow = _e2e_env(tmp_path, monkeypatch, f'\n[plan.allowed_v4_hooks."{HOOK_T1}"]\ngate = false\nextra_gas = 0\n')
    r, _, _ = _run_live(env, tmp_path, None, shadow, "st_i1")
    try:
        assert set(r.plan_cfg.allowed_v4_hooks) == {HOOK_T1}
    finally:
        r.finish()
    err = capsys.readouterr().err
    assert "WARNING" in err and HOOK_T2 in err

    # 2. No shadow flag given -> effective is empty even if signed table exists (kills R2!)
    (tmp_path / "x").mkdir()
    env2, shadow2 = _e2e_env(tmp_path / "x", monkeypatch, SIGNED_BOTH)
    r2, _, _ = _run_live(env2, tmp_path / "x", None, shadow2, "st_i2", hooks_flag=False)
    try:
        assert r2.plan_cfg.allowed_v4_hooks == {}
    finally:
        r2.finish()

    # 3. Shadow flag with empty signed table -> effective is empty
    (tmp_path / "y").mkdir()
    env3, shadow3 = _e2e_env(tmp_path / "y", monkeypatch, "")
    r3, _, _ = _run_live(env3, tmp_path / "y", None, shadow3, "st_i3")
    try:
        assert r3.plan_cfg.allowed_v4_hooks == {}
    finally:
        r3.finish()

    # 4. Signed has T1 and T2, shadow only has T1 -> effective is only T1
    (tmp_path / "z").mkdir()
    env4, shadow4 = _e2e_env(tmp_path / "z", monkeypatch, SIGNED_BOTH, shadow_hooks=(HOOK_T1,))
    r4, _, _ = _run_live(env4, tmp_path / "z", None, shadow4, "st_i4")
    try:
        assert set(r4.plan_cfg.allowed_v4_hooks) == {HOOK_T1}
    finally:
        r4.finish()


def test_l6b_effective_gate_comes_from_signed_table_not_shadow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """L6b & R1: Signed values take precedence over shadow values."""
    env, shadow = _e2e_env(tmp_path, monkeypatch, f'\n[plan.allowed_v4_hooks."{HOOK_T2}"]\ngate = true\nextra_gas = 1\n')
    r, _, _ = _run_live(env, tmp_path, None, shadow, "st_sg")
    try:
        assert r.plan_cfg.allowed_v4_hooks[HOOK_T2].extra_gas == 1
        assert r.plan_cfg.allowed_v4_hooks[HOOK_T2].gate is True
    finally:
        r.finish()


def test_l6c_bad_shadow_file_aborts_live_runner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """L6c: Bad shadow allowlist aborts live runner at startup."""
    env, _ = _e2e_env(tmp_path, monkeypatch, SIGNED_BOTH)
    bad = tmp_path / "bad_shadow.toml"
    bad.write_text(_entry(ASRD_HOOK, "T2"))
    with pytest.raises(HookPolicyError):
        _run_live(env, tmp_path, None, bad, "st_bad")


def test_live_plan_and_runner_enforce_deny_pools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Verify deny_pools enforcement at live plan layer and live runner e2e."""
    la = v4_leg(HOOK_T2, fee=500)
    pa = "0x" + keccak.new(digest_bits=256).update(bytes.fromhex(la[2:])).hexdigest().lower()

    # 1. Plan layer direct check
    cfg_deny = cfg(allowed_v4_hooks={HOOK_T2: HookGate(300000, True)}, deny_pools=frozenset({pa}))
    res = plan_for(dummy_order(la, v3_leg()), c=cfg_deny)
    assert not res.ok
    assert res.reject_code == PLAN_POOL_HOOK_DENIED

    # 2. Runner e2e with deny_pools loaded from shadow policy
    env, shadow = _e2e_env(tmp_path, monkeypatch, SIGNED_BOTH, shadow_deny=(pa,))
    o = _hooked_order(env, HOOK_T2)
    r, node, send = _run_live(env, tmp_path, o, shadow, "st_deny")
    try:
        r.startup()
        r.process_order(o)
        assert r.m.sent == 0
        assert r.m.rej_plan.get(PLAN_POOL_HOOK_DENIED, 0) == 1
    finally:
        r.finish()


def test_v7_needs_gate_kept_in_live_runner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """V7 rewritten: live runner with real process_order retains final gate for needs_gate=True."""
    env, shadow = _e2e_env(tmp_path, monkeypatch, SIGNED_BOTH)
    o = _hooked_order(env, HOOK_T2)
    r, node, send = _run_live(env, tmp_path, o, shadow, "st_v7_real")
    try:
        r.startup()
        n0 = len(node.calls)
        r.process_order(o)
        calls = node.calls[n0:]
        gc = _gate_calls(type("N", (), {"calls": calls, "executor": node.executor}))
        assert len(gc) == 1
        assert r.m.hook_gate_kept == 1
        assert r.m.sent == 1
    finally:
        r.finish()


def test_e2_closed_engine_summary_no_hook_keys(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """R37 & E2: In closed mode, engine summary must not contain hook allowlist keys."""
    from tools.live.test_engine import EE
    ee = EE(tmp_path, monkeypatch)
    eng = ee.started("refuse")
    s = eng.summary()
    assert not [k for k in s if "hook" in k.lower()], f"Unexpected hook keys in summary root: {s}"
    assert not [k for k in s.get("engine", {}) if "hook" in k.lower()], f"Unexpected hook keys in engine summary: {s.get('engine')}"


def test_allow_modeled_hook_dynfee_unit():
    """Unit tests for --allow-modeled-hook-dynfee."""
    from tools.shadow.v4_hook_models import V4HookModelRegistry, Hook64e9Model, HOOK_64E9
    from Crypto.Hash import keccak

    la = v4_leg(HOOK_64E9, fee=0x800000)
    pid = "0x" + keccak.new(digest_bits=256).update(bytes.fromhex(la[2:])).hexdigest().lower()
    order = dummy_order(la, v3_leg())

    # 1. Default off: rejected
    c_def = cfg(allowed_v4_hooks={HOOK_64E9: HookGate(0, False)})
    res1 = plan_for(order, c=c_def)
    assert not res1.ok
    assert res1.reject_code == PLAN_POOL_TYPE_HOOKED_V4_DYNAMIC_FEE

    # 2. On but hook not in v4_hook_models (even if model is trusted in registry): rejected
    m_trusted = Hook64e9Model()
    m_trusted.init_pool(pid, fee_pips=100, b_bps=1, enabled=True)
    reg_with_trusted = V4HookModelRegistry(frozenset([HOOK_64E9]))
    reg_with_trusted.models[HOOK_64E9] = m_trusted

    c_not_modeled = cfg(
        allowed_v4_hooks={HOOK_64E9: HookGate(0, False)},
        allow_modeled_hook_dynfee=True,
        v4_hook_models=frozenset(["0x" + "1" * 40]),
        v4_hook_model_registry=reg_with_trusted,
    )
    res2 = plan_for(order, c=c_not_modeled)
    assert not res2.ok
    assert res2.reject_code == PLAN_POOL_TYPE_HOOKED_V4_DYNAMIC_FEE

    # 3. On, hook in v4_hook_models, but untrusted in registry: rejected
    m = Hook64e9Model()
    m.init_pool(pid, fee_pips=100, b_bps=1, enabled=False)
    reg = V4HookModelRegistry(frozenset([HOOK_64E9]))
    reg.models[HOOK_64E9] = m
    c_untrusted = cfg(
        allowed_v4_hooks={HOOK_64E9: HookGate(0, False)},
        allow_modeled_hook_dynfee=True,
        v4_hook_models=frozenset([HOOK_64E9]),
        v4_hook_model_registry=reg,
    )
    res3 = plan_for(order, c=c_untrusted)
    assert not res3.ok
    assert res3.reject_code == PLAN_POOL_TYPE_HOOKED_V4_DYNAMIC_FEE

    # 4. On, hook in v4_hook_models and trusted: allowed
    m.init_pool(pid, fee_pips=100, b_bps=1, enabled=True)
    c_trusted = cfg(
        allowed_v4_hooks={HOOK_64E9: HookGate(0, False)},
        allow_modeled_hook_dynfee=True,
        v4_hook_models=frozenset([HOOK_64E9]),
        v4_hook_model_registry=reg,
    )
    res4 = plan_for(order, c=c_trusted)
    assert res4.ok


def test_allow_modeled_hook_dynfee_cli():
    """CLI argument tests for --allow-modeled-hook-dynfee."""
    from tools.live.live_runner import build_arg_parser

    parser = build_arg_parser()
    base = ["--out-dir", "/tmp", "--tax-cache", "/tmp", "--orders-file", "/tmp/orders.jsonl"]
    args_off = parser.parse_args(base + ["--allow-modeled-hook-dynfee", "off"])
    assert args_off.allow_modeled_hook_dynfee == "off"
    args_on = parser.parse_args(base + ["--allow-modeled-hook-dynfee", "on"])
    assert args_on.allow_modeled_hook_dynfee == "on"


def test_dynfee_order_claim_trusted_rejected_if_registry_untrusted():
    """Trust comes SOLELY from registry, never from order fields (kills M18)."""
    from tools.shadow.v4_hook_models import V4HookModelRegistry, Hook64e9Model, HOOK_64E9
    from Crypto.Hash import keccak

    la = v4_leg(HOOK_64E9, fee=0x800000)
    pid = "0x" + keccak.new(digest_bits=256).update(bytes.fromhex(la[2:])).hexdigest().lower()
    order = dummy_order(la, v3_leg())
    # Order claims trust via every spoofed field
    order["hook_model_trusted"] = True
    order["fee_source_cheap"] = "hook_model"
    order["pool_cheap"] = pid

    # 1. No registry injected -> REJECTED despite order claims
    c_none = cfg(
        allowed_v4_hooks={HOOK_64E9: HookGate(0, False)},
        allow_modeled_hook_dynfee=True,
        v4_hook_models=frozenset([HOOK_64E9]),
        v4_hook_model_registry=None,
    )
    res1 = plan_for(order, c=c_none)
    assert not res1.ok
    assert res1.reject_code == PLAN_POOL_TYPE_HOOKED_V4_DYNAMIC_FEE

    # 2. Registry injected but pool untrusted -> REJECTED despite order claims
    m = Hook64e9Model()
    m.init_pool(pid, fee_pips=100, b_bps=1, enabled=False)
    reg = V4HookModelRegistry(frozenset([HOOK_64E9]))
    reg.models[HOOK_64E9] = m
    c_untrusted = cfg(
        allowed_v4_hooks={HOOK_64E9: HookGate(0, False)},
        allow_modeled_hook_dynfee=True,
        v4_hook_models=frozenset([HOOK_64E9]),
        v4_hook_model_registry=reg,
    )
    res2 = plan_for(order, c=c_untrusted)
    assert not res2.ok
    assert res2.reject_code == PLAN_POOL_TYPE_HOOKED_V4_DYNAMIC_FEE

    # 3. Registry trusted -> ALLOWED
    m.init_pool(pid, fee_pips=100, b_bps=1, enabled=True)
    c_trusted = cfg(
        allowed_v4_hooks={HOOK_64E9: HookGate(0, False)},
        allow_modeled_hook_dynfee=True,
        v4_hook_models=frozenset([HOOK_64E9]),
        v4_hook_model_registry=reg,
    )
    res3 = plan_for(order, c=c_trusted)
    assert res3.ok


def test_engine_injects_registry_to_live_runner(tmp_path: Path):
    """Engine.on_started wires pipeline's hook_model_registry to LiveRunner."""
    from unittest.mock import MagicMock
    from tools.live._live_run_test_support import Env
    from tools.live.engine import Engine, build_engine_parser
    from tools.shadow.v4_hook_models import V4HookModelRegistry, HOOK_64E9

    env = Env(tmp_path)
    reg = V4HookModelRegistry(frozenset([HOOK_64E9]))
    parser = build_engine_parser()
    base = [
        "--mode", "refuse",
        "--stage", "canary",
        "--eth-usd", "2500",
        "--out", str(tmp_path / "out.jsonl"),
        "--tax-cache", str(env.tax),
        "--limits-file", str(env.limits),
        "--key-file", str(env.key),
        "--pool-whitelist", str(env.pools),
        "--allow-modeled-hook-dynfee", "on",
        "--v4-hook-models", HOOK_64E9,
        "--cu-budget", "1000",
        "--max-runtime-seconds", "60",
        "--registry-file", "data/pool_registry.json",
        "--liquidity-state-file", "data/liquidity_state.json",
    ]
    args = parser.parse_args(base)
    pipeline = MagicMock()
    pipeline.hook_model_registry = reg
    pipeline.config.hook_model_registry = reg
    pipeline.on_new_head = MagicMock()
    pipeline.late_log_tracker = None

    engine = Engine(args)
    assert engine.runner.plan_cfg.v4_hook_model_registry is None
    engine.on_started(pipeline, loop=None)
    assert engine.runner.plan_cfg.v4_hook_model_registry is reg

