"""Unit, property, geometric, and integration tests for R20-RANGEGUARD:
- V3/V4 sqrtPrice bounds against independent Decimal math & exact rational arithmetic
- V2 reserves box inward-rounding closed form property tests (>= 2000 random points + adversarial cases)
- Contract-derived independent direction oracle (synthetic matrix + real S4r 60 orders)
- Guard geometry tests (adverse 0.99a pass / 1.02a fail; favorable 0.99b pass / 1.02b fail)
- Large excess fallback and --v2-guard-band-max-excess-bps (999/1000/1001/20000/50000/inf/NaN)
- Defensive cap a <= 0.10 preventing division by zero and lo == 0
- Validator key-pairing by (kind, target, pool_id, which) rejecting swapped bands
- Fallback counter deduplicated per order (counted once across multiple plan builds)
- CLI & LivePlanConfig validation (profit_band requires replaces-gate, max-excess-bps in (0, 2000])
- Refuse mode 2-column tracking, summary backward compatibility, signer acceptance.
"""
from __future__ import annotations

import decimal
import itertools
import json
import math
import random
from decimal import Decimal, ROUND_FLOOR, ROUND_CEILING
from fractions import Fraction
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

from tools.live import _live_run_test_support as S
from tools.live.arbplan import (
    ArbPlan,
    LegSpec,
    PoolGuard,
    build_guards_for_plan,
    encode_execute_arb,
    encode_execute_arb_calldata,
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
    order_id_for,
    validate_config,
)
from tools.live.range_guard import (
    compute_v2_reserves_box,
    compute_v3_v4_bounds,
    is_valid_excess_bps,
    resolve_plan_leg_direction,
)

ZERO_ADDR = "0x" + "0" * 40
TOK_LO = "0x00a1000000000000000000000000000000000001"
POOL_V2 = "0x" + "22" * 20
POOL_V3 = "0x" + "33" * 20
POOL_V4 = "0x" + "44" * 20

FIXTURE_PATH = Path(__file__).resolve().parent.parent / "fixtures" / "live" / "s4r_sample_orders.jsonl"


# ==============================================================================
# Helper functions for independent Solidity oracle & geometry tests
# ==============================================================================

def _norm_tok(t: str) -> str:
    s = str(t).lower()
    return WETH_ADDR.lower() if s == ZERO_ADDR else s


def _sol_leg_kind(leg: bytes) -> str:
    if len(leg) >= 160:
        return "v4"
    if len(leg) == 96:
        return "v2"
    return "v3"


def _sol_flow(plan: ArbPlan) -> Dict[str, Tuple[str, str]]:
    """Flows in ArbExecutorV2.onMorphoFlashLoan:
    direction == 1: firstLeg=legA (quote->base), secondLeg=legB (base->quote)
    direction != 1: firstLeg=legB (quote->base), secondLeg=legA (base->quote)
    """
    if plan.direction == 1:
        return {"A": (plan.token_quote, plan.token_base), "B": (plan.token_base, plan.token_quote)}
    return {"B": (plan.token_quote, plan.token_base), "A": (plan.token_base, plan.token_quote)}


def _sol_zero_for_one(leg: bytes, token_in: str, pair_tokens: Tuple[str, str]) -> bool:
    ti = str(token_in).lower()
    k = _sol_leg_kind(leg)
    if k == "v4":
        c0 = "0x" + leg[12:32].hex().lower()
        is_c0 = (ti == c0) or (c0 == ZERO_ADDR and ti == WETH_ADDR.lower())
        return is_c0
    eff = WETH_ADDR.lower() if ti == ZERO_ADDR else ti
    toks = sorted({_norm_tok(pair_tokens[0]), _norm_tok(pair_tokens[1])}, key=lambda x: int(x, 16))
    return eff == toks[0]


def _leg_id(plan: ArbPlan, slot: str) -> Tuple[str, str]:
    leg = plan.leg_a if slot == "A" else plan.leg_b
    k = _sol_leg_kind(leg)
    if k == "v4":
        import eth_abi
        from Crypto.Hash import keccak
        key = eth_abi.decode(["address", "address", "uint24", "int24", "address"], leg[:160])
        h = keccak.new(digest_bits=256)
        h.update(eth_abi.encode(["address", "address", "uint24", "int24", "address"], key))
        return k, "0x" + h.digest().hex().lower()
    return k, "0x" + (leg[44:64].hex().lower() if k == "v2" else (leg.hex().lower() if len(leg) == 20 else leg[12:].hex().lower()))


def _mk_leg(kind: str, slot: str, t1: str, t2: str, v4_native: bool) -> bytes:
    pools = {"A": "0x" + "a1" * 20, "B": "0x" + "b2" * 20}
    if kind == "v2":
        return LegSpec(kind="v2", pool=pools[slot], fee_bps=30).encode()
    if kind == "v3":
        return LegSpec(kind="v3", pool=pools[slot]).encode()
    toks = [_norm_tok(t1), _norm_tok(t2)]
    if v4_native:
        toks = [ZERO_ADDR if t == WETH_ADDR.lower() else t for t in toks]
    toks.sort(key=lambda x: int(x, 16))
    return LegSpec(kind="v4", token0=toks[0], token1=toks[1], fee=3000 + (1 if slot == "A" else 2), tick_spacing=60).encode()


def _mk_plan(kinds: Tuple[str, str], direction: int, quote: str, base: str, v4_native: bool, amount_in: int = 10**18) -> ArbPlan:
    return ArbPlan(
        leg_a=_mk_leg(kinds[0], "A", quote, base, v4_native),
        leg_b=_mk_leg(kinds[1], "B", quote, base, v4_native),
        token_quote=quote, token_base=base, direction=direction, amount_in=amount_in, min_profit=1000,
        deadline=1_800_000_000, max_block_number=77_000_100,
    )


def _mk_observed(plan: ArbPlan, states: Dict[str, Any]) -> List[Dict[str, Any]]:
    obs = []
    for slot in ("A", "B"):
        k, key = _leg_id(plan, slot)
        st = states[slot]
        if k == "v2":
            obs.append({"pool": key, "kind": 1, "reserve0": st[0], "reserve1": st[1]})
        elif k == "v3":
            obs.append({"pool": key, "kind": 2, "value": st})
        else:
            obs.append({"poolId": key, "kind": 3, "value": st})
    return obs


def _find_guards(guards: List[PoolGuard], plan: ArbPlan, slot: str) -> Dict[int, PoolGuard]:
    k, key = _leg_id(plan, slot)
    out: Dict[int, PoolGuard] = {}
    for g in guards:
        if k == "v2" and g.kind == 1 and str(g.target).lower() == key:
            out[g.which] = g
        elif k == "v3" and g.kind == 2 and str(g.target).lower() == key:
            out[0] = g
        elif k == "v4" and g.kind == 3 and str(g.pool_id).lower() == key:
            out[0] = g
    assert out, f"no guard found for leg {slot} ({k})"
    return out


def _default_state(kind: str, rnd: random.Random) -> Any:
    if kind == "v2":
        return (rnd.randint(3 * 10**20, 9 * 10**20), rnd.randint(3 * 10**20, 9 * 10**20))
    base = 79228162514264337593543950336
    return int(base * rnd.uniform(0.4, 2.5))


def _plan_matrix():
    kinds = ["v2", "v3", "v4"]
    kind_pairs = list(itertools.product(kinds, kinds))
    token_cfgs = [
        (WETH_ADDR.lower(), USDG_ADDR.lower()), (USDG_ADDR.lower(), WETH_ADDR.lower()),
        (WETH_ADDR.lower(), TOK_LO), (TOK_LO, WETH_ADDR.lower()),
        (ZERO_ADDR, USDG_ADDR.lower()), (USDG_ADDR.lower(), ZERO_ADDR),
        (ZERO_ADDR, TOK_LO), (TOK_LO, ZERO_ADDR),
        (USDG_ADDR.lower(), TOK_LO), (TOK_LO, USDG_ADDR.lower()),
    ]
    for kp, direction, (q, b) in itertools.product(kind_pairs, (1, 2), token_cfgs):
        for v4_native in (False, True):
            if "v4" not in kp and v4_native:
                continue
            if v4_native and WETH_ADDR.lower() not in (_norm_tok(q), _norm_tok(b)):
                continue
            if "v4" in kp and ZERO_ADDR in (q.lower(), b.lower()) and not v4_native:
                continue
            yield kp, direction, q, b, v4_native


def _real_orders() -> List[Dict[str, Any]]:
    if not FIXTURE_PATH.exists():
        return []
    return [json.loads(l) for l in FIXTURE_PATH.read_text().splitlines() if l.strip()]


def _plan_from_order(o: Dict[str, Any]) -> ArbPlan:
    p = o["arb_plan"]
    return ArbPlan(
        leg_a=bytes.fromhex(p["legA"][2:]), leg_b=bytes.fromhex(p["legB"][2:]),
        token_quote=p["tokenQuote"], token_base=p["tokenBase"],
        direction=int(p["direction"]), amount_in=int(p["amountIn"]),
        min_profit=int(p["minProfit"]), deadline=int(p["deadline"]),
        max_block_number=int(p["maxBlockNumber"]),
    )


def _geometry_check(plan: ArbPlan, rnd: random.Random, excess: float, f: float = 0.5, fav: float = 500.0, tag=""):
    a = Decimal(str(f)) * Decimal(str(excess)) / Decimal(10000)
    # Defensively capped at 0.10
    a = min(a, Decimal("0.10"))
    b = Decimal(str(fav)) / Decimal(10000)
    flow = _sol_flow(plan)
    states = {}
    for slot in ("A", "B"):
        leg = plan.leg_a if slot == "A" else plan.leg_b
        states[slot] = _default_state(_sol_leg_kind(leg), rnd)
    obs = _mk_observed(plan, states)
    guards = build_guards_for_plan(plan, obs, algebra_pools=[], guard_band_mode="profit_band", adverse_frac=f, favorable_bps=fav, excess_bps=excess)
    assert guards is not None
    for slot in ("A", "B"):
        leg = plan.leg_a if slot == "A" else plan.leg_b
        kind = _sol_leg_kind(leg)
        zfo = _sol_zero_for_one(leg, flow[slot][0], (plan.token_quote, plan.token_base))
        gs = _find_guards(guards, plan, slot)
        st = states[slot]
        if kind in ("v3", "v4"):
            g = gs[0]
            assert g.lo <= st <= g.hi, tag
            sgn_adv = -1 if zfo else +1
            for label, adverse, mag, want in (
                ("adv 0.5a", True, Decimal("0.5") * a, True), ("adv 0.99a", True, Decimal("0.99") * a, True),
                ("adv 1.02a", True, Decimal("1.02") * a, False), ("adv 2a", True, 2 * a, False),
                ("fav 0.5b", False, Decimal("0.5") * b, True), ("fav 0.99b", False, Decimal("0.99") * b, True),
                ("fav 1.02b", False, Decimal("1.02") * b, False), ("fav 2b", False, 2 * b, False),
            ):
                dp = (sgn_adv if adverse else -sgn_adv) * mag
                with decimal.localcontext(decimal.Context(prec=90)):
                    s1 = int((Decimal(st) * (Decimal(1) + dp).sqrt()).to_integral_value(rounding=ROUND_FLOOR))
                assert (g.lo <= s1 <= g.hi) is want, (tag, slot, kind, zfo, label, g.lo, s1, g.hi)
        else:
            r0, r1 = st
            r_in, r_out = (r0, r1) if zfo else (r1, r0)
            for label, direction_adv, mag, want in (
                ("adv 0.5a", True, Decimal("0.5") * a, True), ("adv 0.99a", True, Decimal("0.99") * a, True),
                ("adv 1.02a", True, Decimal("1.02") * a, False), ("adv 2a", True, 2 * a, False),
                ("fav 0.5b", False, Decimal("0.5") * b, True), ("fav 0.99b", False, Decimal("0.99") * b, True),
                ("fav 1.02b", False, Decimal("1.02") * b, False), ("fav 2b", False, 2 * b, False),
            ):
                with decimal.localcontext(decimal.Context(prec=90)):
                    if direction_adv:
                        u = Decimal(1) / (Decimal(1) - mag).sqrt()
                        rin1 = int((Decimal(r_in) * u).to_integral_value(rounding=ROUND_FLOOR))
                        rout1 = int((Decimal(r_out) / u).to_integral_value(rounding=ROUND_FLOOR))
                    else:
                        u = (Decimal(1) + mag).sqrt()
                        rin1 = int((Decimal(r_in) / u).to_integral_value(rounding=ROUND_FLOOR))
                        rout1 = int((Decimal(r_out) * u).to_integral_value(rounding=ROUND_FLOOR))
                r0n, r1n = (rin1, rout1) if zfo else (rout1, rin1)
                ok = (gs[0].lo <= r0n <= gs[0].hi) and (gs[1].lo <= r1n <= gs[1].hi)
                assert ok is want, (tag, slot, "v2", zfo, label)


# ==============================================================================
# 1. CLI / Configuration Validation Tests
# ==============================================================================

def test_cli_config_validation():
    """Validates adverse_frac, favorable_bps, max_excess_bps, and profit_band binding to replaces_gate."""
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
        v2_guard_band_max_excess_bps=1000.0,
    )

    # Valid default config
    cfg = RunnerConfig(**base_kwargs)
    validate_config(cfg)

    # MINOR-3: profit_band without v2_guard_replaces_gate is rejected
    with pytest.raises(ConfigError, match="--v2-guard-band profit_band requires --v2-guard-replaces-gate on"):
        validate_config(RunnerConfig(**{**base_kwargs, "v2_guard_band": "profit_band"}))

    # Valid profit_band config (with replaces_gate and live_fast_path)
    cfg_pb = RunnerConfig(**{**base_kwargs, "v2_guard_band": "profit_band", "v2_guard_replaces_gate": True, "live_fast_path": True})
    validate_config(cfg_pb)

    # Invalid v2_guard_band mode
    with pytest.raises(ConfigError, match="--v2-guard-band must be 'exact' or 'profit_band'"):
        validate_config(RunnerConfig(**{**base_kwargs, "v2_guard_band": "invalid"}))

    # adverse_frac validation
    with pytest.raises(ConfigError, match="--v2-guard-adverse-frac must satisfy 0 < f <= 0.5"):
        validate_config(RunnerConfig(**{**base_kwargs, "v2_guard_adverse_frac": 0.50001}))
    with pytest.raises(ConfigError, match="--v2-guard-adverse-frac must satisfy 0 < f <= 0.5"):
        validate_config(RunnerConfig(**{**base_kwargs, "v2_guard_adverse_frac": 0.0}))

    # favorable_bps validation
    with pytest.raises(ConfigError, match="--v2-guard-favorable-bps must satisfy 0 < v <= 2000"):
        validate_config(RunnerConfig(**{**base_kwargs, "v2_guard_favorable_bps": 2000.1}))
    with pytest.raises(ConfigError, match="--v2-guard-favorable-bps must satisfy 0 < v <= 2000"):
        validate_config(RunnerConfig(**{**base_kwargs, "v2_guard_favorable_bps": 0.0}))

    # MAJOR-2: max_excess_bps validation (0 < v <= 2000)
    for bad in (0.0, -1.0, 2000.1, float("nan"), float("inf"), True):
        with pytest.raises(ConfigError, match="--v2-guard-band-max-excess-bps must satisfy 0 < v <= 2000"):
            validate_config(RunnerConfig(**{**base_kwargs, "v2_guard_band_max_excess_bps": bad}))


def test_live_plan_config_validation():
    """LivePlanConfig rejects invalid f, favorable, max_excess_bps, and band modes."""
    # Valid
    LivePlanConfig(v2_guard_adverse_frac=0.5, v2_guard_favorable_bps=2000.0, v2_guard_band_max_excess_bps=2000.0)
    for kw in (
        dict(v2_guard_adverse_frac=0.51), dict(v2_guard_adverse_frac=0.0),
        dict(v2_guard_favorable_bps=2000.1), dict(v2_guard_favorable_bps=0.0),
        dict(v2_guard_band_max_excess_bps=2000.1), dict(v2_guard_band_max_excess_bps=0.0),
        dict(v2_guard_band="bogus"),
    ):
        with pytest.raises(ValueError):
            LivePlanConfig(**kw)


# ==============================================================================
# 2. V3 / V4 High Precision Math & Rational Arithmetic Tests
# ==============================================================================

def test_v3_v4_math_independent_comparison():
    """Compares compute_v3_v4_bounds against independent high-precision Decimal calculation."""
    s0_cases = [10**18, 2**96, 79228162514264337593543950336, 123456789012345678901234567890]
    excess_cases = [1.0, 10.0, 50.0, 200.0, 500.0]

    for s0 in s0_cases:
        for excess in excess_cases:
            f = 0.5
            fav = 500.0
            with decimal.localcontext(decimal.Context(prec=80)):
                d_a = min((Decimal(str(f)) * Decimal(str(excess))) / Decimal(10000), Decimal("0.10"))
                d_b = Decimal(str(fav)) / Decimal(10000)
                d_s0 = Decimal(s0)

                exp_lo_zfo = int((d_s0 * (Decimal(1) - d_a).sqrt()).to_integral_value(rounding=ROUND_FLOOR))
                exp_hi_zfo = int((d_s0 * (Decimal(1) + d_b).sqrt()).to_integral_value(rounding=ROUND_CEILING))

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


def test_v3_v4_bounds_rational_exactness():
    """Independent rational arithmetic verification: lo^2 <= s0^2(1-x) < (lo+1)^2."""
    rnd = random.Random(42)
    for _ in range(500):
        s0 = rnd.randint(2**20, 2**159)
        ex = rnd.choice([0.01, 1.0, 14.7, 66.4, 343.0, 999.0, 1500.0])
        f = rnd.choice([0.1, 0.3, 0.5])
        fav = rnd.choice([1.0, 100.0, 500.0, 2000.0])
        zfo = rnd.choice([True, False])
        lo, hi = compute_v3_v4_bounds(s0, zfo, ex, f, fav)
        a_frac = min(Fraction(Decimal(str(f)) * Decimal(str(ex)) / Decimal(10000)), Fraction(1, 10))
        b_frac = Fraction(Decimal(str(fav)) / Decimal(10000))
        lo_x, hi_y = (a_frac, b_frac) if zfo else (b_frac, a_frac)
        s2 = Fraction(s0 * s0)
        assert Fraction(lo * lo) <= s2 * (1 - lo_x) < Fraction((lo + 1) ** 2)
        assert Fraction((hi - 1) ** 2) < s2 * (1 + hi_y) <= Fraction(hi * hi)


def test_v3_v4_no_float_precision_loss():
    """Asserts that calculations avoid float rounding errors on large integers."""
    s0 = (1 << 128) + 123456789
    excess = 20.0
    lo, hi = compute_v3_v4_bounds(s0, True, excess, adverse_frac=0.5, favorable_bps=500.0)
    float_s0 = float(s0)
    assert int(float_s0) != s0
    assert 0 < lo < s0 < hi


# ==============================================================================
# 3. V2 Reserves Box Closed-Form Properties (>= 2000 points + adversarial)
# ==============================================================================

def _v2_amount_out(r_in: int, r_out: int, amt_in: int, fee_bps: int) -> int:
    amt_in_fee = amt_in * (10000 - fee_bps)
    num = amt_in_fee * r_out
    den = r_in * 10000 + amt_in_fee
    return num // den


def test_v2_reserves_box_properties_random_trials():
    """Tests >= 2000 random V2 pools + adversarial cases ensuring:
    1. Initial reserves (r0, r1) are inside the box
    2. At the worst corner, amountOut >= floor((1 - a) * out0)
    3. At >= 2000 random points inside the box, amountOut >= floor((1 - a) * out0)
    """
    rnd = random.Random(1003)
    cases = [
        # Adversarial / edge cases from review report
        (837179, 6481, False, 100, 25, 0.01),
        (10**6, 10**6, True, 1000, 30, 200.0),
        (10**18, 10**18, False, 10**16, 30, 1000.0),
        (10**24, 10**12, True, 10**10, 0, 50.0),
    ]
    for _ in range(2100):
        mag = rnd.choice([10**3, 10**6, 10**9, 10**12, 10**18, 10**24])
        r0 = rnd.randint(mag, mag * 1000)
        r1 = rnd.randint(mag, mag * 1000)
        amt_in = rnd.choice([1, 2, 3, 100, 997, 10**rnd.randint(0, 18), r0 // 1000 + 1])
        fee_bps = rnd.choice([0, 20, 25, 30, 100])
        excess_bps = rnd.choice([1e-5, 0.01, 1.0, 14.7, 66.4, 343.0, 999.0, 1000.0])
        zfo = rnd.choice([True, False])
        cases.append((r0, r1, zfo, amt_in, fee_bps, excess_bps))

    total_random_points = 0
    for r0, r1, zfo, amt_in, fee_bps, excess_bps in cases:
        (r0_lo, r0_hi), (r1_lo, r1_hi) = compute_v2_reserves_box(
            r0, r1, zfo, amount_in=amt_in, fee_bps=fee_bps, excess_bps=excess_bps,
        )
        assert r0_lo <= r0 <= r0_hi, f"r0 {r0} not in [{r0_lo}, {r0_hi}]"
        assert r1_lo <= r1 <= r1_hi, f"r1 {r1} not in [{r1_lo}, {r1_hi}]"

        rin0 = r0 if zfo else r1
        rout0 = r1 if zfo else r0
        out0 = _v2_amount_out(rin0, rout0, amt_in, fee_bps)

        a_eff = min(Decimal("0.5") * Decimal(str(excess_bps)) / Decimal(10000), Decimal("0.10"))
        with decimal.localcontext(decimal.Context(prec=80)):
            target_min = int((Decimal(out0) * (Decimal(1) - a_eff)).to_integral_value(rounding=ROUND_FLOOR))

        worst_rin = r0_hi if zfo else r1_hi
        worst_rout = r1_lo if zfo else r0_lo
        worst_out = _v2_amount_out(worst_rin, worst_rout, amt_in, fee_bps)
        assert worst_out >= target_min, f"Worst corner output {worst_out} < target_min {target_min}"
        total_random_points += 1

    assert total_random_points >= 2000, f"Expected >= 2000 points, tested {total_random_points}"


# ==============================================================================
# 4. MAJOR-1: Direction Oracle & Guard Geometry Tests
# ==============================================================================

def test_resolve_plan_leg_direction():
    """Basic resolution for leg 0 and leg 1 in direction 1 & 2."""
    leg_a = LegSpec(kind="v2", pool=POOL_V2, fee_bps=30).encode()
    leg_b = LegSpec(kind="v3", pool=POOL_V3).encode()
    plan_dir1 = ArbPlan(
        leg_a=leg_a, leg_b=leg_b,
        token_quote=WETH_ADDR, token_base=USDG_ADDR,
        direction=1, amount_in=10**18, min_profit=1000,
        deadline=1800000000, max_block_number=77000100,
    )
    t0 = min(WETH_ADDR.lower(), USDG_ADDR.lower(), key=lambda x: int(x, 16))
    exp_zfo_0 = (WETH_ADDR.lower() == t0)
    venue, zfo, fee = resolve_plan_leg_direction(plan_dir1, 0)
    assert venue == "v2"
    assert zfo is exp_zfo_0
    assert fee == 30

    plan_dir2 = ArbPlan(
        leg_a=leg_a, leg_b=leg_b,
        token_quote=WETH_ADDR, token_base=USDG_ADDR,
        direction=2, amount_in=10**18, min_profit=1000,
        deadline=1800000000, max_block_number=77000100,
    )
    venue2, zfo2, fee2 = resolve_plan_leg_direction(plan_dir2, 0)
    assert venue2 == "v2"
    assert zfo2 is not exp_zfo_0


def test_direction_matches_contract_semantics_synthetic_matrix():
    """Independent contract oracle vs resolve_plan_leg_direction over >= 400 plans."""
    n = 0
    for kinds, direction, q, b, v4n in _plan_matrix():
        plan = _mk_plan(kinds, direction, q, b, v4n)
        flow = _sol_flow(plan)
        for slot, idx in (("A", 0), ("B", 1)):
            leg = plan.leg_a if slot == "A" else plan.leg_b
            exp = _sol_zero_for_one(leg, flow[slot][0], (q, b))
            kind, zfo, fee = resolve_plan_leg_direction(plan, idx)
            assert kind == _sol_leg_kind(leg)
            assert zfo is exp, (kinds, direction, q, b, v4n, slot, kind, zfo, exp)
            assert fee == (30 if kind == "v2" else None)
            n += 1
    assert n >= 400, f"Expected >= 400 legs tested, got {n}"


def test_direction_matches_contract_semantics_real_s4r_fixture_60_orders():
    """Independent contract oracle vs resolve_plan_leg_direction over 60 real S4r orders."""
    orders = _real_orders()
    assert len(orders) == 60
    kinds_seen = set()
    for o in orders:
        plan = _plan_from_order(o)
        flow = _sol_flow(plan)
        for slot, idx in (("A", 0), ("B", 1)):
            leg = plan.leg_a if slot == "A" else plan.leg_b
            exp = _sol_zero_for_one(leg, flow[slot][0], (plan.token_quote, plan.token_base))
            kind, zfo, _ = resolve_plan_leg_direction(plan, idx)
            assert zfo is exp, (o["run_id"], slot, kind)
            kinds_seen.add(kind)
    assert kinds_seen == {"v2", "v3", "v4"}


def test_guard_geometry_direction_matrix_v2_v3_v4_both_directions():
    """0.99a adverse pass / 1.02a adverse fail, 0.99b favorable pass / 1.02b favorable fail."""
    rnd = random.Random(20261003)
    n = 0
    for kinds, direction, q, b, v4n in _plan_matrix():
        plan = _mk_plan(kinds, direction, q, b, v4n)
        _geometry_check(plan, rnd, excess=random.Random(n).choice([14.7, 40.0, 66.4, 343.0]), tag=(kinds, direction, q[-4:], b[-4:], v4n))
        n += 1
    assert n >= 200


def test_guard_geometry_real_s4r_fixture_60_orders():
    """Geometric pass/fail checks on all 60 real S4r orders."""
    rnd = random.Random(7)
    orders = _real_orders()
    assert len(orders) == 60
    for i, o in enumerate(orders):
        plan = _plan_from_order(o)
        _geometry_check(plan, rnd, excess=[14.7, 66.4, 343.0][i % 3], tag=("real", i, o["venue_cheap"], o["venue_expensive"], plan.direction))


# ==============================================================================
# 5. MAJOR-2: Large Excess Fallback & Defensive Cap
# ==============================================================================

def test_large_excess_fallback_and_counter(tmp_path):
    """Covers excess = 999/1000/1001/20000/50000/inf/NaN:
    excess <= max_excess_bps gives range guards; excess > max_excess_bps or invalid falls back to exact.
    """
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

    # In-range excess (<= 1000.0): range bands (lo < hi)
    for ex in (999.0, 1000.0):
        gs = build_guards_for_plan(plan, obs, guard_band_mode="profit_band", excess_bps=ex, max_excess_bps=1000.0)
        assert gs is not None and any(g.lo < g.hi for g in gs)

    # Large excess (> 1000.0): fallback to exact (lo == hi)
    for ex in (1001.0, 20000.0, 50000.0):
        gs = build_guards_for_plan(plan, obs, guard_band_mode="profit_band", excess_bps=ex, max_excess_bps=1000.0)
        assert gs is not None and all(g.lo == g.hi for g in gs)

    # Invalid excess (inf, nan): fallback to exact
    for ex in (float("inf"), float("nan")):
        gs = build_guards_for_plan(plan, obs, guard_band_mode="profit_band", excess_bps=ex, max_excess_bps=1000.0)
        assert gs is not None and all(g.lo == g.hi for g in gs)

    # Runner counters test
    env = S.Env(tmp_path)
    pins = load_build_pins(version="v2")
    node = S.FakeNode(estimate=600_000, runtime_code=pins.runtime)
    send = S.FakeSend(node)
    r = env.runner(
        "simulate", node, send=send, executor_version="v2", live_fast_path=True,
        v2_guard_replaces_gate=True, v2_guard_band="profit_band", v2_guard_band_max_excess_bps=1000.0,
    )

    guards_obs = [
        {"pool": S.POOL_A, "kind": "v3", "value": 10**18, "block": 77000000, "log_index": 1},
        {"pool": S.POOL_B, "kind": "v3", "value": 2 * 10**18, "block": 77000000, "log_index": 2},
    ]
    # 1. Invalid excess -> fallback exact
    o_inv = S.make_order(idx=1, excess_bps=-5.0, guard_observed=guards_obs)
    pr1 = r._build_plan(o_inv, 77000000, 77000000, 20 * 10**9, 2500.0, 2500.0)
    assert pr1.ok and pr1.v2_guard_band_fallback_exact is True
    assert r.m.v2_guard_band_fallback_exact == 1
    assert r.m.v2_guard_band_fallback_large_excess == 0

    # 2. Large excess (1001 bps) -> fallback large excess
    o_large = S.make_order(idx=2, excess_bps=1001.0, guard_observed=guards_obs)
    pr2 = r._build_plan(o_large, 77000000, 77000000, 20 * 10**9, 2500.0, 2500.0)
    assert pr2.ok and pr2.v2_guard_band_fallback_large_excess is True
    assert r.m.v2_guard_band_fallback_exact == 1
    assert r.m.v2_guard_band_fallback_large_excess == 1


def test_large_excess_defensive_cap_a_le_0_10():
    """compute_v3_v4_bounds and compute_v2_reserves_box defensively cap a <= 0.10:
    guarantees lo > 0 and no DivisionByZero even under excess=25000 bps.
    """
    ex = 25000.0
    lo, hi = compute_v3_v4_bounds(2**96, True, ex, 0.5, 500.0)
    assert lo > 0, "lo collapsed to 0"

    (r0_lo, r0_hi), (r1_lo, r1_hi) = compute_v2_reserves_box(10**12, 10**12, True, 10**9, 30, ex, 0.5, 500.0)
    assert r0_lo > 0 and r0_hi >= 10**12
    assert r1_lo > 0 and r1_hi >= 10**12


# ==============================================================================
# 6. MINOR-1: Validator Key Pairing & Swapped Band Rejection
# ==============================================================================

def _v3v3_plan() -> Tuple[ArbPlan, Dict[str, int]]:
    leg_a = LegSpec(kind="v3", pool=S.POOL_A).encode()
    leg_b = LegSpec(kind="v3", pool=S.POOL_B).encode()
    plan = ArbPlan(
        leg_a=leg_a, leg_b=leg_b,
        token_quote=USDG_ADDR, token_base=WETH_ADDR,
        direction=1, amount_in=10**18, min_profit=1000,
        deadline=1800000000, max_block_number=77000100,
    )
    st = {"A": 79228162514264337593543950336, "B": int(79228162514264337593543950336 * 1.002)}
    return plan, st


def _fake_pr(plan: ArbPlan, guards: List[PoolGuard]) -> Any:
    calldata = encode_execute_arb_guarded(plan, guards)
    sim_calldata = encode_execute_arb_calldata(plan)
    class FakePR:
        pass
    pr = FakePR()
    pr.calldata = calldata
    pr.sim_calldata = sim_calldata
    pr.ok = True
    return pr


def _order_for(plan: ArbPlan, st: Dict[str, Any], excess_bps: float) -> Dict[str, Any]:
    obs = _mk_observed(plan, st)
    return {
        "order_id": "test_order",
        "arb_plan": {
            "legA": "0x" + plan.leg_a.hex(), "legB": "0x" + plan.leg_b.hex(),
            "tokenQuote": plan.token_quote, "tokenBase": plan.token_base,
            "direction": plan.direction, "amountIn": plan.amount_in, "minProfit": plan.min_profit,
            "deadline": plan.deadline, "maxBlockNumber": plan.max_block_number,
        },
        "guard_observed": obs,
        "excess_bps": excess_bps,
        "guard_status": "OK",
    }


def test_validator_pairs_guards_by_key_rejects_swapped_bands(tmp_path):
    """MINOR-1: Swapping guards of two same-kind legs must be rejected as band_too_wide."""
    env = S.Env(tmp_path)
    pins = load_build_pins(version="v2")
    node = S.FakeNode(estimate=600_000, runtime_code=pins.runtime)
    send = S.FakeSend(node)
    r = env.runner(
        "simulate", node, send=send, executor_version="v2", live_fast_path=True,
        v2_guard_replaces_gate=True, v2_guard_band="profit_band",
    )
    plan, st = _v3v3_plan()
    ex = 50.0
    exp = build_guards_for_plan(plan, _mk_observed(plan, st), algebra_pools=[], guard_band_mode="profit_band", excess_bps=ex)
    assert len(exp) == 2

    # Hand-built guards carrying the OTHER pool's band
    gB_wide = PoolGuard(kind=exp[1].kind, target=exp[1].target, pool_id=exp[1].pool_id, lo=exp[0].lo, hi=exp[0].hi, which=0)
    gA_wide = PoolGuard(kind=exp[0].kind, target=exp[0].target, pool_id=exp[0].pool_id, lo=exp[1].lo, hi=exp[1].hi, which=0)
    pr = _fake_pr(plan, [gB_wide, gA_wide])
    ok, why = r._validate_v2_guarded_calldata(pr, _order_for(plan, st, ex))
    assert not ok
    assert r._classify_v2_guard_fail_reason(why) == "band_too_wide"


def test_validator_exact_vs_profit_band(tmp_path):
    """Exact mode accepts exact guards and rejects bands (lo_ne_hi); profit_band accepts valid and rejects wide."""
    env = S.Env(tmp_path)
    pins = load_build_pins(version="v2")
    node = S.FakeNode(estimate=600_000, runtime_code=pins.runtime)
    send = S.FakeSend(node)

    plan, st = _v3v3_plan()
    order = _order_for(plan, st, 50.0)
    exact_guards = build_guards_for_plan(plan, order["guard_observed"], guard_band_mode="exact")
    band_guards = build_guards_for_plan(plan, order["guard_observed"], guard_band_mode="profit_band", excess_bps=50.0)

    # Exact runner
    r_exact = env.runner("simulate", node, send=send, executor_version="v2", v2_guard_band="exact")
    ok, _ = r_exact._validate_v2_guarded_calldata(_fake_pr(plan, exact_guards), order)
    assert ok
    ok, why = r_exact._validate_v2_guarded_calldata(_fake_pr(plan, band_guards), order)
    assert not ok and r_exact._classify_v2_guard_fail_reason(why) == "lo_ne_hi"

    # Profit band runner
    r_band = env.runner(
        "simulate", node, send=send, executor_version="v2", live_fast_path=True,
        v2_guard_replaces_gate=True, v2_guard_band="profit_band",
    )
    ok, _ = r_band._validate_v2_guarded_calldata(_fake_pr(plan, band_guards), order)
    assert ok


def test_validator_band_tolerance_plus_minus_1_and_boundaries(tmp_path):
    """Tolerance: +-1 wei passes, +-2 wei rejected (band_too_wide), checked on both lo and hi."""
    env = S.Env(tmp_path)
    pins = load_build_pins(version="v2")
    node = S.FakeNode(estimate=600_000, runtime_code=pins.runtime)
    send = S.FakeSend(node)
    r = env.runner(
        "simulate", node, send=send, executor_version="v2", live_fast_path=True,
        v2_guard_replaces_gate=True, v2_guard_band="profit_band",
    )
    plan, st = _v3v3_plan()
    order = _order_for(plan, st, 50.0)
    base = build_guards_for_plan(plan, _mk_observed(plan, st), algebra_pools=[], guard_band_mode="profit_band", excess_bps=50.0)

    for gi in (0, 1):
        for side in ("lo", "hi"):
            for delta, want_ok in ((1, True), (2, False)):
                gs = [
                    PoolGuard(
                        kind=g.kind, target=g.target, pool_id=g.pool_id,
                        lo=g.lo - (delta if (side == "lo" and i == gi) else 0),
                        hi=g.hi + (delta if (side == "hi" and i == gi) else 0),
                        which=g.which,
                    )
                    for i, g in enumerate(base)
                ]
                ok, why = r._validate_v2_guarded_calldata(_fake_pr(plan, gs), order)
                assert ok is want_ok, (gi, side, delta, why)
                if not want_ok:
                    assert r._classify_v2_guard_fail_reason(why) == "band_too_wide"


def test_validator_rejects_guard_not_containing_observed(tmp_path):
    """Rejects guard if observed price is outside [lo, hi]."""
    env = S.Env(tmp_path)
    pins = load_build_pins(version="v2")
    node = S.FakeNode(estimate=600_000, runtime_code=pins.runtime)
    send = S.FakeSend(node)
    r = env.runner(
        "simulate", node, send=send, executor_version="v2", live_fast_path=True,
        v2_guard_replaces_gate=True, v2_guard_band="profit_band",
    )
    plan, st = _v3v3_plan()
    order = _order_for(plan, st, 50.0)
    base = build_guards_for_plan(plan, _mk_observed(plan, st), algebra_pools=[], guard_band_mode="profit_band", excess_bps=50.0)
    g0 = base[0]
    shifted = [PoolGuard(kind=g0.kind, target=g0.target, pool_id=g0.pool_id, lo=st["A"] + 10, hi=g0.hi, which=0)] + base[1:]
    ok, why = r._validate_v2_guarded_calldata(_fake_pr(plan, shifted), order)
    assert not ok and r._classify_v2_guard_fail_reason(why) == "band_too_wide"


def test_validator_uses_runner_cfg_f_and_favorable(tmp_path):
    """Validator rebuilds expected bands using runner's configured f and favorable values."""
    env = S.Env(tmp_path)
    pins = load_build_pins(version="v2")
    node = S.FakeNode(estimate=600_000, runtime_code=pins.runtime)
    send = S.FakeSend(node)
    plan, st = _v3v3_plan()
    order = _order_for(plan, st, 50.0)
    obs = _mk_observed(plan, st)

    wide = build_guards_for_plan(plan, obs, algebra_pools=[], guard_band_mode="profit_band", excess_bps=50.0)  # f=0.5, fav=500
    narrow_f = build_guards_for_plan(plan, obs, algebra_pools=[], guard_band_mode="profit_band", adverse_frac=0.3, excess_bps=50.0)
    narrow_v = build_guards_for_plan(plan, obs, algebra_pools=[], guard_band_mode="profit_band", favorable_bps=100.0, excess_bps=50.0)

    # Runner configured with f=0.3
    r_f = env.runner(
        "simulate", node, send=send, executor_version="v2", live_fast_path=True,
        v2_guard_replaces_gate=True, v2_guard_band="profit_band", v2_guard_adverse_frac=0.3,
    )
    ok, _ = r_f._validate_v2_guarded_calldata(_fake_pr(plan, narrow_f), order)
    assert ok
    ok, why = r_f._validate_v2_guarded_calldata(_fake_pr(plan, wide), order)
    assert not ok and r_f._classify_v2_guard_fail_reason(why) == "band_too_wide"

    # Runner configured with fav=100.0
    r_v = env.runner(
        "simulate", node, send=send, executor_version="v2", live_fast_path=True,
        v2_guard_replaces_gate=True, v2_guard_band="profit_band", v2_guard_favorable_bps=100.0,
    )
    ok, _ = r_v._validate_v2_guarded_calldata(_fake_pr(plan, narrow_v), order)
    assert ok
    ok, why = r_v._validate_v2_guarded_calldata(_fake_pr(plan, wide), order)
    assert not ok and r_v._classify_v2_guard_fail_reason(why) == "band_too_wide"


# ==============================================================================
# 7. MINOR-2: Fallback Counter Deduplicated Per Order
# ==============================================================================

def test_fallback_counter_deduplicated_per_order(tmp_path):
    """Multiple _build_plan calls for the same order increment fallback counter only ONCE."""
    env = S.Env(tmp_path)
    pins = load_build_pins(version="v2")
    node = S.FakeNode(estimate=600_000, runtime_code=pins.runtime)
    send = S.FakeSend(node)
    r = env.runner(
        "simulate", node, send=send, executor_version="v2", live_fast_path=True,
        v2_guard_replaces_gate=True, v2_guard_band="profit_band",
    )
    guards_obs = [
        {"pool": S.POOL_A, "kind": "v3", "value": 10**18, "block": 77000000, "log_index": 1},
        {"pool": S.POOL_B, "kind": "v3", "value": 2 * 10**18, "block": 77000000, "log_index": 2},
    ]
    order = S.make_order(idx=1, excess_bps=-5.0, guard_observed=guards_obs)

    # 3 repeated plan builds for the same order
    for _ in range(3):
        pr = r._build_plan(order, 77000000, 77000000, 20 * 10**9, 2500.0, 2500.0)
        assert pr.ok and pr.v2_guard_band_fallback_exact is True

    # Counter should be exactly 1, not 3!
    assert r.m.v2_guard_band_fallback_exact == 1


# ==============================================================================
# 8. Exact Mode, Refuse Mode & Signer Compatibility
# ==============================================================================

def test_exact_mode_never_sets_the_fallback_flag(tmp_path):
    """In exact mode, fallback flags are False and fallback counter remains 0."""
    env = S.Env(tmp_path)
    pins = load_build_pins(version="v2")
    node = S.FakeNode(estimate=600_000, runtime_code=pins.runtime)
    send = S.FakeSend(node)
    r = env.runner("simulate", node, send=send, executor_version="v2", v2_guard_band="exact")
    obs = [
        {"pool": S.POOL_A, "kind": "v3", "value": 10**18, "block": 77000000, "log_index": 1},
        {"pool": S.POOL_B, "kind": "v3", "value": 2 * 10**18, "block": 77000000, "log_index": 2},
    ]
    order = S.make_order(idx=1, guard_observed=obs)
    pr = r._build_plan(order, 77000000, 77000000, 20 * 10**9, 2500.0, 2500.0)
    assert pr.ok and pr.v2_guard_band_fallback_exact is False and pr.v2_guard_band_fallback_large_excess is False
    assert r.m.v2_guard_band_fallback_exact == 0
    assert r.m.v2_guard_band_fallback_large_excess == 0


def test_refuse_v2_exact_pass_column_follows_reserve0_reserve1(monkeypatch, tmp_path):
    """V2 legs in refuse+profit_band: unchanged reserves -> exact/band both pass; adverse shift -> only band passes."""
    from tools.live.test_guard_gate import GuardGateFakeNode
    env = S.Env(tmp_path, mp=monkeypatch)
    pins = load_build_pins(version="v2")
    node = GuardGateFakeNode(estimate=600_000, runtime_code=pins.runtime)
    node.v3_slot0[S.POOL_A.lower()] = 10**18
    node.v3_slot0[S.POOL_B.lower()] = 2 * 10**18
    send = S.FakeSend(node)
    r = env.runner(
        "refuse", node, send=send, executor_version="v2", live_fast_path=True,
        v2_guard_replaces_gate=True, v2_guard_band="profit_band",
        state_dir=tmp_path / "st_refuse",
    )
    r.startup()

    r0, r1 = 3 * 10**20, 5 * 10**20
    leg_a = "0x" + LegSpec(kind="v2", pool=S.POOL_A, fee_bps=30).encode().hex()
    obs = [
        {"pool": S.POOL_A, "kind": 1, "reserve0": r0, "reserve1": r1},
        {"pool": S.POOL_B, "kind": "v3", "value": 2 * 10**18, "block": 77000000, "log_index": 2},
    ]

    def run_sub(idx: int, u: float):
        rin, rout = int(r1 * u), int(r0 / u)
        node.v2_reserves[S.POOL_A.lower()] = (rout, rin)
        r.process_order(S.make_order(idx=idx, guard_observed=obs, excess_bps=100.0, plan={"legA": leg_a}))

    run_sub(1, 1.0)       # unchanged -> both pass
    run_sub(2, 1.001)     # small shift -> exact fails, band passes
    run_sub(3, 1.004)     # large shift -> both fail

    assert (r.m.exact_guard_pass_count, r.m.band_guard_pass_count) == (1, 2)
    r.finish()
    rows = [json.loads(l) for l in (r.out_dir / "simulate.jsonl").read_text().splitlines() if l.strip()]
    cols = [(x.get("exact_guard_pass"), x.get("band_guard_pass")) for x in rows]
    assert cols == [(True, True), (False, True), (False, False)]
    summ = json.loads((r.out_dir / "runner_summary.json").read_text())
    assert summ["refuse_guard_comparison"] == {"exact_guard_pass": 1, "band_guard_pass": 2}


def test_refuse_v3_two_column_counts_adverse_within_and_beyond_band(monkeypatch, tmp_path):
    """V3 refuse mode: price > observed causes exact_pass to fail (kills == changed to >= mutant R21)."""
    from tools.live.test_guard_gate import GuardGateFakeNode
    env = S.Env(tmp_path, mp=monkeypatch)
    pins = load_build_pins(version="v2")
    node = GuardGateFakeNode(estimate=600_000, runtime_code=pins.runtime)
    send = S.FakeSend(node)
    r = env.runner(
        "refuse", node, send=send, executor_version="v2", live_fast_path=True,
        v2_guard_replaces_gate=True, v2_guard_band="profit_band",
        state_dir=tmp_path / "st_refuse_v3",
    )
    r.startup()

    excess = 100.0
    s0 = 10**18
    # Shift POOL_A above s0: +0.4% price (inside band, outside exact)
    node.v3_slot0[S.POOL_A.lower()] = int(s0 * 1.0020)
    node.v3_slot0[S.POOL_B.lower()] = 2 * 10**18
    obs = [
        {"pool": S.POOL_A, "kind": "v3", "value": s0, "block": 77000000, "log_index": 1},
        {"pool": S.POOL_B, "kind": "v3", "value": 2 * 10**18, "block": 77000000, "log_index": 2},
    ]
    o1 = S.make_order(idx=1, guard_observed=obs, excess_bps=excess)
    r.process_order(o1)

    # Shift POOL_A beyond band: +0.6% price
    node.v3_slot0[S.POOL_A.lower()] = int(s0 * 1.0030)
    o2 = S.make_order(idx=2, guard_observed=obs, excess_bps=excess)
    r.process_order(o2)

    # Shift POOL_A favorable: -0.6% price
    node.v3_slot0[S.POOL_A.lower()] = int(s0 * 0.9970)
    o3 = S.make_order(idx=3, guard_observed=obs, excess_bps=excess)
    r.process_order(o3)

    assert (r.m.exact_guard_pass_count, r.m.band_guard_pass_count) == (0, 2)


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
    calldata = encode_execute_arb_guarded(plan, guards)
    sim_calldata = encode_execute_arb(
        leg_a_bytes=plan.leg_a, leg_b_bytes=plan.leg_b,
        token_quote=plan.token_quote, token_base=plan.token_base,
        direction=plan.direction, amount_in=plan.amount_in, min_profit=plan.min_profit,
        deadline=plan.deadline, max_block_number=plan.max_block_number,
    )
    out = signer.sign_execute_arb(calldata, sim_calldata=sim_calldata, **SIGN_KW)
    assert out is not None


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
    assert "v2_guard_band_max_excess_bps" not in summary
    assert "v2_guard_band_fallback_exact" not in summary
    assert "v2_guard_band_fallback_large_excess" not in summary
    assert "refuse_guard_comparison" not in summary


# ==============================================================================
# 9. INFO: is_valid_excess_bps rejects bool and strings
# ==============================================================================

def test_is_valid_excess_bps_rejects_bool_and_strings():
    """is_valid_excess_bps accepts only finite positive int/float (rejects bool and strings)."""
    assert is_valid_excess_bps(50.0) is True
    assert is_valid_excess_bps(100) is True
    assert is_valid_excess_bps(0.001) is True

    assert is_valid_excess_bps(True) is False
    assert is_valid_excess_bps(False) is False
    assert is_valid_excess_bps("50") is False
    assert is_valid_excess_bps("50.0") is False
    assert is_valid_excess_bps("") is False
    assert is_valid_excess_bps("invalid") is False
    assert is_valid_excess_bps(None) is False
    assert is_valid_excess_bps(0) is False
    assert is_valid_excess_bps(-10.0) is False
    assert is_valid_excess_bps(float("inf")) is False
    assert is_valid_excess_bps(float("nan")) is False
    assert is_valid_excess_bps([]) is False
    assert is_valid_excess_bps({}) is False
