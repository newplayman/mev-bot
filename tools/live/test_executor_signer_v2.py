#!/usr/bin/env python3
"""
tools/live/test_executor_signer_v2.py -- Tests for ArbExecutorV2 support in ExecutorSigner.
"""
from __future__ import annotations

import eth_abi
import pytest
from eth_account import Account
from eth_account.typed_transactions import TypedTransaction
from hexbytes import HexBytes

from tools.live import executor_signer as es
from tools.live.arbplan import (
    ArbPlan,
    LegSpec,
    PoolGuard,
    POOL_MANAGER,
    encode_execute_arb_guarded,
    encode_execute_arb,
)
from tools.live._live_test_support import (
    BLOCK,
    EXECUTOR,
    NOW,
    POOL_V2,
    POOL_V3,
    SIGN_KW,
    USDG,
    WETH,
    make_signer,
)

POOL_V4 = "0x4444444444444444444444444444444444444444"

OUTER_ABI_TYPES = [
    "(bytes,bytes,address,address,uint8,uint256,uint256,uint256,uint256)",
    "(uint8,address,bytes32,uint256,uint256,uint8)[]",
]


def _make_v2_plan(kind_b: str = "v3") -> ArbPlan:
    leg_a = LegSpec(kind="v2", pool=POOL_V2, fee_bps=30).encode()
    if kind_b == "v3":
        leg_b = LegSpec(kind="v3", pool=POOL_V3).encode()
    elif kind_b == "v4":
        leg_b = LegSpec(kind="v4", pool=POOL_V4, token0=WETH, token1=USDG, fee=3000, tick_spacing=60).encode()
    else:
        raise ValueError(kind_b)
    return ArbPlan(
        leg_a=leg_a,
        leg_b=leg_b,
        token_quote=USDG,
        token_base=WETH,
        direction=1,
        amount_in=10_000_000,
        min_profit=500_000,
        deadline=NOW + 30,
        max_block_number=BLOCK + 5,
    )


def _plan_tuple(plan: ArbPlan):
    return (
        plan.leg_a,
        plan.leg_b,
        bytes.fromhex(plan.token_quote[2:]),
        bytes.fromhex(plan.token_base[2:]),
        plan.direction,
        plan.amount_in,
        plan.min_profit,
        plan.deadline,
        plan.max_block_number,
    )


def test_v2_signer_signs_guarded_calldata_successfully():
    """V2 signer accepts valid guarded calldata with 0, 1, and 3 guards."""
    signer = make_signer(executor_version="v2", allowed_pools=[POOL_V2, POOL_V3])
    plan = _make_v2_plan("v3")

    guards = [
        PoolGuard(kind=1, target=POOL_V2, lo=100, hi=100, which=0),
        PoolGuard(kind=1, target=POOL_V2, lo=200, hi=200, which=1),
        PoolGuard(kind=2, target=POOL_V3, lo=300, hi=300),
    ]
    calldata = encode_execute_arb_guarded(plan, guards)

    out = signer.sign_execute_arb(calldata, **SIGN_KW)
    assert Account.recover_transaction(out.raw) == signer.address
    d = TypedTransaction.from_bytes(HexBytes(out.raw)).as_dict()
    assert "0x" + bytes(d["to"]).hex() == EXECUTOR.lower()


def test_v2_signer_also_accepts_v1_execute_arb():
    """V2 signer accepts legacy executeArb selector as well."""
    signer = make_signer(executor_version="v2", allowed_pools=[POOL_V2, POOL_V3])
    plan = _make_v2_plan("v3")
    v1_calldata = encode_execute_arb(
        leg_a_bytes=plan.leg_a,
        leg_b_bytes=plan.leg_b,
        token_quote=plan.token_quote,
        token_base=plan.token_base,
        direction=plan.direction,
        amount_in=plan.amount_in,
        min_profit=plan.min_profit,
        deadline=plan.deadline,
        max_block_number=plan.max_block_number,
    )
    out = signer.sign_execute_arb(v1_calldata, **SIGN_KW)
    assert Account.recover_transaction(out.raw) == signer.address


def test_v1_signer_refuses_guarded_calldata():
    """V1 signer refuses executeArbGuarded selector."""
    signer = make_signer(executor_version="v1", allowed_pools=[POOL_V2, POOL_V3])
    plan = _make_v2_plan("v3")
    calldata = encode_execute_arb_guarded(plan, [PoolGuard(kind=2, target=POOL_V3, lo=10, hi=10)])

    with pytest.raises(es.SignRefused, match=r"^calldata selector must be executeArb"):
        signer.sign_execute_arb(calldata, **SIGN_KW)



def test_v2_signer_refuses_more_than_4_guards():
    """Signer enforces MAX_GUARDS <= 4."""
    signer = make_signer(executor_version="v2", allowed_pools=[POOL_V2, POOL_V3])
    plan = _make_v2_plan("v3")

    g_tuples = [(2, bytes.fromhex(POOL_V3[2:]), b"\x00" * 32, i, i, 0) for i in range(5)]
    cd = "0x38c73b70" + eth_abi.encode(OUTER_ABI_TYPES, [_plan_tuple(plan), g_tuples]).hex()

    with pytest.raises(es.SignRefused, match=r"guards? count"):
        signer.sign_execute_arb(cd, **SIGN_KW)


def test_v2_signer_refuses_target_not_in_plan():
    """Signer checks target is one of the plan legs' pools."""
    signer = make_signer(executor_version="v2", allowed_pools=[POOL_V2, POOL_V3])
    plan = _make_v2_plan("v3")
    FOREIGN_POOL = "0x9999999999999999999999999999999999999999"
    calldata = encode_execute_arb_guarded(plan, [PoolGuard(kind=2, target=FOREIGN_POOL, lo=10, hi=10)])

    with pytest.raises(es.SignRefused, match="target"):
        signer.sign_execute_arb(calldata, **SIGN_KW)


def test_v2_signer_refuses_lo_greater_than_hi():
    """Signer checks lo <= hi."""
    signer = make_signer(executor_version="v2", allowed_pools=[POOL_V2, POOL_V3])
    plan = _make_v2_plan("v3")

    g_tuples = [(2, bytes.fromhex(POOL_V3[2:]), b"\x00" * 32, 20, 10, 0)]
    cd = "0x38c73b70" + eth_abi.encode(OUTER_ABI_TYPES, [_plan_tuple(plan), g_tuples]).hex()

    with pytest.raises(es.SignRefused, match=r"lo > hi"):
        signer.sign_execute_arb(cd, **SIGN_KW)


def test_v2_signer_refuses_kind3_without_v4_leg_match():
    """Signer requires kind 3 to match a V4 leg and target to be PoolManager."""
    signer = make_signer(executor_version="v2", allowed_pools=[POOL_V2, POOL_V3])
    plan_v3 = _make_v2_plan("v3")  # no V4 leg

    # target is POOL_MANAGER, but plan has no V4 leg with this poolId
    calldata = encode_execute_arb_guarded(
        plan_v3, [PoolGuard(kind=3, target=POOL_MANAGER, pool_id="0x" + "bb" * 32, lo=10, hi=10)]
    )
    with pytest.raises(es.SignRefused, match="poolId"):
        signer.sign_execute_arb(calldata, **SIGN_KW)


def test_v2_signer_refuses_kind3_wrong_target():
    """Signer requires kind 3 target to be POOL_MANAGER."""
    from Crypto.Hash import keccak

    plan_v4 = _make_v2_plan("v4")
    k = keccak.new(digest_bits=256)
    k.update(plan_v4.leg_b)
    real_pid = "0x" + k.hexdigest()

    signer = make_signer(executor_version="v2", allowed_pools=[POOL_V2, real_pid])

    # kind 3 with target != POOL_MANAGER
    calldata = encode_execute_arb_guarded(
        plan_v4, [PoolGuard(kind=3, target=POOL_V3, pool_id=real_pid, lo=10, hi=10)]
    )
    with pytest.raises(es.SignRefused, match="PoolManager"):
        signer.sign_execute_arb(calldata, **SIGN_KW)


def test_v2_signer_refuses_non_canonical_roundtrip():
    """Signer requires calldata to match canonical re-encoding byte-for-byte."""
    signer = make_signer(executor_version="v2", allowed_pools=[POOL_V2, POOL_V3])
    plan = _make_v2_plan("v3")
    calldata = encode_execute_arb_guarded(plan, [PoolGuard(kind=2, target=POOL_V3, lo=10, hi=10)])

    # Inject a non-zero byte in the high 12 bytes of tokenQuote (which is padded to 32 bytes)
    # The decoder will strip high 12 bytes and return tokenQuote, but re-encoder will write zeros
    dirty_calldata = calldata.replace(
        "000000000000000000000000" + plan.token_quote[2:],
        "000000000000000000000001" + plan.token_quote[2:],
        1,
    )
    assert dirty_calldata != calldata

    with pytest.raises(es.SignRefused, match="canonical"):
        signer.sign_execute_arb(dirty_calldata, **SIGN_KW)


def test_v2_signer_accepts_when_sim_calldata_matches():
    """Signer succeeds when sim_calldata's plan matches guarded calldata's plan exactly."""
    signer = make_signer(executor_version="v2", allowed_pools=[POOL_V2, POOL_V3])
    plan = _make_v2_plan("v3")
    calldata = encode_execute_arb_guarded(plan, [PoolGuard(kind=2, target=POOL_V3, lo=10, hi=10)])
    sim_calldata = encode_execute_arb(
        leg_a_bytes=plan.leg_a,
        leg_b_bytes=plan.leg_b,
        token_quote=plan.token_quote,
        token_base=plan.token_base,
        direction=plan.direction,
        amount_in=plan.amount_in,
        min_profit=plan.min_profit,
        deadline=plan.deadline,
        max_block_number=plan.max_block_number,
    )

    out = signer.sign_execute_arb(calldata, sim_calldata=sim_calldata, **SIGN_KW)
    assert Account.recover_transaction(out.raw) == signer.address


@pytest.mark.parametrize(
    "tamper_field,tamper_val",
    [
        ("amount_in", 999),
        ("min_profit", 1),
        ("deadline", NOW + 999),
        ("max_block_number", BLOCK + 99),
        ("direction", 0),
        ("token_quote", "0x1111111111111111111111111111111111111111"),
        ("token_base", "0x2222222222222222222222222222222222222222"),
        ("leg_a", LegSpec(kind="v2", pool=POOL_V2, fee_bps=50).encode()),
        ("leg_b", LegSpec(kind="v2", pool=POOL_V2, fee_bps=30).encode()),
    ],
)
def test_v2_signer_refuses_when_sim_calldata_plan_mismatches(tamper_field, tamper_val):
    """Signer refuses if any plan field in sim_calldata differs from guarded calldata."""
    signer = make_signer(executor_version="v2", allowed_pools=[POOL_V2, POOL_V3])
    plan = _make_v2_plan("v3")
    calldata = encode_execute_arb_guarded(plan, [PoolGuard(kind=2, target=POOL_V3, lo=10, hi=10)])

    kw = {
        "leg_a_bytes": plan.leg_a,
        "leg_b_bytes": plan.leg_b,
        "token_quote": plan.token_quote,
        "token_base": plan.token_base,
        "direction": plan.direction,
        "amount_in": plan.amount_in,
        "min_profit": plan.min_profit,
        "deadline": plan.deadline,
        "max_block_number": plan.max_block_number,
    }
    field_map = {
        "amount_in": "amount_in",
        "min_profit": "min_profit",
        "deadline": "deadline",
        "max_block_number": "max_block_number",
        "direction": "direction",
        "token_quote": "token_quote",
        "token_base": "token_base",
        "leg_a": "leg_a_bytes",
        "leg_b": "leg_b_bytes",
    }
    kw[field_map[tamper_field]] = tamper_val

    tampered_sim = encode_execute_arb(**kw)
    with pytest.raises(es.SignRefused, match=r"plan in guarded calldata does not match simulation plan"):
        signer.sign_execute_arb(calldata, sim_calldata=tampered_sim, **SIGN_KW)


def test_v2_signer_refuses_when_sim_calldata_selector_invalid():
    """Signer refuses if sim_calldata does not have executeArb selector."""
    signer = make_signer(executor_version="v2", allowed_pools=[POOL_V2, POOL_V3])
    plan = _make_v2_plan("v3")
    calldata = encode_execute_arb_guarded(plan, [PoolGuard(kind=2, target=POOL_V3, lo=10, hi=10)])

    # Using guarded calldata as sim_calldata (selector 0x38c73b70 instead of 0x5e24f239)
    with pytest.raises(es.SignRefused, match=r"sim_calldata selector must be executeArb"):
        signer.sign_execute_arb(calldata, sim_calldata=calldata, **SIGN_KW)


def test_v2_signer_refuses_when_sim_calldata_non_canonical():
    """Signer refuses if sim_calldata is not canonical ABI encoding."""
    signer = make_signer(executor_version="v2", allowed_pools=[POOL_V2, POOL_V3])
    plan = _make_v2_plan("v3")
    calldata = encode_execute_arb_guarded(plan, [PoolGuard(kind=2, target=POOL_V3, lo=10, hi=10)])
    sim_calldata = encode_execute_arb(
        leg_a_bytes=plan.leg_a,
        leg_b_bytes=plan.leg_b,
        token_quote=plan.token_quote,
        token_base=plan.token_base,
        direction=plan.direction,
        amount_in=plan.amount_in,
        min_profit=plan.min_profit,
        deadline=plan.deadline,
        max_block_number=plan.max_block_number,
    )
    dirty_sim = sim_calldata.replace(
        "000000000000000000000000" + plan.token_quote[2:],
        "000000000000000000000001" + plan.token_quote[2:],
        1,
    )
    assert dirty_sim != sim_calldata

    with pytest.raises(es.SignRefused, match="sim_calldata.*canonical"):
        signer.sign_execute_arb(calldata, sim_calldata=dirty_sim, **SIGN_KW)

