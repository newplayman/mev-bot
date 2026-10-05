#!/usr/bin/env python3
"""
tools/live/gen_p2_golden.py -- Offline deterministic golden generator for Rust fast-path P2 (plan + sign).

Generates byte-exact test vectors for:
  - ArbPlan construction
  - PoolGuard derivation (exact and profit_band)
  - executeArbGuarded calldata encoding
  - EIP-1559 transaction signing (raw tx bytes + tx hash)
  - Signer refusal edge cases and LivePlan rejection codes

Outputs p2_golden.jsonl to the specified directory.
All keys are fixed deterministic test-only keys (NEVER read from environment or key files).
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import eth_abi
from Crypto.Hash import keccak
from eth_account import Account

from tools.live.arbplan import (
    ArbPlan,
    PoolGuard,
    POOL_MANAGER,
    encode_execute_arb,
    encode_execute_arb_calldata,
    encode_execute_arb_guarded,
)
from tools.live.executor_signer import (
    ExecutorSigner,
    Redacted,
    SignRefused,
    EXECUTE_ARB_SELECTOR_LITERAL,
    EXECUTE_ARB_GUARDED_SELECTOR_LITERAL,
    DEFAULT_MAX_GAS_LIMIT,
    DEFAULT_MAX_FEE_PER_GAS_WEI,
    DEFAULT_MAX_DEADLINE_HORIZON_S,
    DEFAULT_MAX_BLOCK_HORIZON,
)
from tools.live.live_plan import (
    LivePlanConfig,
    PLAN_AMOUNT_EXCEEDS_CAP,
    PLAN_BAD_AMOUNT,
    PLAN_BAD_INPUT,
    PLAN_GUARD_RESIDUAL_NONPOSITIVE,
    PLAN_L2_BLOCK_IMPLAUSIBLE,
    PLAN_MIN_EFFECTIVE_EXCESS,
    PLAN_MIN_PROFIT_UNREACHABLE,
    PLAN_NOT_TWO_LEG_LOOP,
    PLAN_POOL_TYPE_ALGEBRA,
    PLAN_POOL_TYPE_UNKNOWN,
    PLAN_TOKEN_NOT_WHITELISTED,
    build_live_plan,
)

# ==============================================================================
# TEST ONLY -- Fixed deterministic offline testing key derived from constant seed.
# NEVER use in production or connect to live networks.
# ==============================================================================
TEST_SEED = b"p2_golden_deterministic_test_seed_15dbb6e_offline_only"
TEST_PRIVATE_KEY_BYTES = hashlib.sha256(TEST_SEED).digest()
TEST_PRIVATE_KEY_HEX = "0x" + TEST_PRIVATE_KEY_BYTES.hex()
TEST_SIGNER_ADDRESS = Account.from_key(TEST_PRIVATE_KEY_BYTES).address

EXECUTOR_ADDRESS = "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D"
CHAIN_ID = 4663

# Whitelisted Tokens
WETH = "0x0bd7d308f8e1639fab988df18a8011f41eacad73".lower()
USDC = "0x5fc5360d0400a0fd4f2af552add042d716f1d168".lower()
USDT = "0x38b2d137f8646b2b48981442c5b967d8f4bc9243".lower()

ALLOWED_TOKENS = [WETH, USDC, USDT]
MAX_AMOUNT_IN_BY_TOKEN = {
    USDC: 500_000_000,           # 500 USDC (6 decimals)
    USDT: 500_000_000,           # 500 USDT (6 decimals)
    WETH: 10 * 10**18,           # 10 WETH (18 decimals)
}
TOKEN_DECIMALS = {
    USDC: 6,
    USDT: 6,
    WETH: 18,
}

# Whitelisted Pools
# V2 Pairs
PAIR_V2_A = "0x1111111111111111111111111111111111111111".lower()
PAIR_V2_B = "0x2222222222222222222222222222222222222222".lower()

# V3 Pools
POOL_V3_UNI = "0x3333333333333333333333333333333333333333".lower()
POOL_V3_RAMSES = "0x4444444444444444444444444444444444444444".lower()
POOL_V3_OTHER = "0x5555555555555555555555555555555555555555".lower()

# V4 Pools (PoolKey ABI encoded)
T0_UW = min(USDC, WETH)
T1_UW = max(USDC, WETH)

LEG_V4_STD = eth_abi.encode(
    ["address", "address", "uint24", "int24", "address"],
    [T0_UW, T1_UW, 3000, 60, "0x0000000000000000000000000000000000000000"],
)
POOL_ID_V4_STD = "0x" + keccak.new(digest_bits=256, data=LEG_V4_STD).hexdigest().lower()

LEG_V4_PROTOFEE = eth_abi.encode(
    ["address", "address", "uint24", "int24", "address"],
    [T0_UW, T1_UW, 500, 10, "0x0000000000000000000000000000000000000000"],
)
POOL_ID_V4_PROTOFEE = "0x" + keccak.new(digest_bits=256, data=LEG_V4_PROTOFEE).hexdigest().lower()

LEG_V4_HIGHFEE = eth_abi.encode(
    ["address", "address", "uint24", "int24", "address"],
    [T0_UW, T1_UW, 10000, 120, "0x0000000000000000000000000000000000000000"],
)
POOL_ID_V4_HIGHFEE = "0x" + keccak.new(digest_bits=256, data=LEG_V4_HIGHFEE).hexdigest().lower()

ALLOWED_POOLS = [
    PAIR_V2_A,
    PAIR_V2_B,
    POOL_V3_UNI,
    POOL_V3_RAMSES,
    POOL_V3_OTHER,
    POOL_ID_V4_STD,
    POOL_ID_V4_PROTOFEE,
    POOL_ID_V4_HIGHFEE,
]

# Non-whitelisted dummy assets for refusal tests
TOKEN_NOT_WHITELISTED = "0x9999999999999999999999999999999999999999".lower()
POOL_NOT_WHITELISTED = "0x8888888888888888888888888888888888888888".lower()
POOL_ALGEBRA_KNOWN = "0x6666666666666666666666666666666666666666".lower()


def make_v2_leg(pair: str, fee_bps: int = 30) -> bytes:
    kind_bytes = (2).to_bytes(32, "big")
    pair_bytes = bytes.fromhex(pair.lower().removeprefix("0x")).rjust(32, b"\x00")
    fee_bytes = fee_bps.to_bytes(32, "big")
    return kind_bytes + pair_bytes + fee_bytes


def make_v3_leg(pool: str) -> bytes:
    return bytes.fromhex(pool.lower().removeprefix("0x"))


def get_default_signer() -> ExecutorSigner:
    return ExecutorSigner(
        Redacted(TEST_PRIVATE_KEY_BYTES),
        executor_address=EXECUTOR_ADDRESS,
        allowed_tokens=ALLOWED_TOKENS,
        allowed_pools=ALLOWED_POOLS,
        max_amount_in_by_token=MAX_AMOUNT_IN_BY_TOKEN,
        max_gas_limit=DEFAULT_MAX_GAS_LIMIT,
        max_fee_per_gas=DEFAULT_MAX_FEE_PER_GAS_WEI,
        max_deadline_horizon_s=DEFAULT_MAX_DEADLINE_HORIZON_S,
        max_block_horizon=DEFAULT_MAX_BLOCK_HORIZON,
        executor_version="v2",
    )


# Catalog of Venues
VENUES: Dict[str, Dict[str, Any]] = {
    "v2_a": {
        "kind": "v2",
        "target": PAIR_V2_A,
        "leg": make_v2_leg(PAIR_V2_A, 30),
        "obs": {"pool": PAIR_V2_A, "reserve0": 10 * 10**18, "reserve1": 30_000 * 10**6},
    },
    "v2_b": {
        "kind": "v2",
        "target": PAIR_V2_B,
        "leg": make_v2_leg(PAIR_V2_B, 25),
        "obs": {"pool": PAIR_V2_B, "reserve0": 12 * 10**18, "reserve1": 36_000 * 10**6},
    },
    "v3_uni": {
        "kind": "v3",
        "target": POOL_V3_UNI,
        "leg": make_v3_leg(POOL_V3_UNI),
        "obs": {"pool": POOL_V3_UNI, "value": 4_000_000_000_000_000_000_000_000},
    },
    "v3_ramses": {
        "kind": "v3",
        "target": POOL_V3_RAMSES,
        "leg": make_v3_leg(POOL_V3_RAMSES),
        "venue_name": "ramses_v3",
        "obs": {"pool": POOL_V3_RAMSES, "value": 4_050_000_000_000_000_000_000_000},
    },
    "v3_other": {
        "kind": "v3",
        "target": POOL_V3_OTHER,
        "leg": make_v3_leg(POOL_V3_OTHER),
        "venue_name": "other_v3_factory_0x1ac9db4a",
        "obs": {"pool": POOL_V3_OTHER, "value": 4_020_000_000_000_000_000_000_000},
    },
    "v4_std": {
        "kind": "v4",
        "target": POOL_MANAGER.lower(),
        "pool_id": POOL_ID_V4_STD,
        "leg": LEG_V4_STD,
        "obs": {"poolId": POOL_ID_V4_STD, "value": 4_100_000_000_000_000_000_000_000},
    },
    "v4_protofee": {
        "kind": "v4",
        "target": POOL_MANAGER.lower(),
        "pool_id": POOL_ID_V4_PROTOFEE,
        "leg": LEG_V4_PROTOFEE,
        "protocol_fee": 2048500,
        "obs": {"poolId": POOL_ID_V4_PROTOFEE, "value": 4_120_000_000_000_000_000_000_000},
    },
    "v4_highfee": {
        "kind": "v4",
        "target": POOL_MANAGER.lower(),
        "pool_id": POOL_ID_V4_HIGHFEE,
        "leg": LEG_V4_HIGHFEE,
        "obs": {"poolId": POOL_ID_V4_HIGHFEE, "value": 4_080_000_000_000_000_000_000_000},
    },
}

# The 9 representative venue combinations to cover all pairs of {V2, V3, V4}
VENUE_PAIRS: List[Tuple[str, str, str]] = [
    ("v2_v2", "v2_a", "v2_b"),
    ("v2_v3", "v2_a", "v3_uni"),
    ("v3_v2", "v3_uni", "v2_a"),
    ("v3_v3", "v3_ramses", "v3_other"),        # covers dynamic V3 fee venues ramses_v3 & other_v3
    ("v2_v4", "v2_a", "v4_std"),
    ("v4_v2", "v4_std", "v2_a"),
    ("v3_v4", "v3_uni", "v4_protofee"),        # covers V4 protocolFee
    ("v4_v3", "v4_protofee", "v3_ramses"),     # covers V4 protocolFee + ramses_v3
    ("v4_v4", "v4_std", "v4_highfee"),
]


def _build_ok_sample(
    case_id: str,
    v_a_key: str,
    v_b_key: str,
    direction: int,
    band_mode: str,
    residual_gas_mode: str,
    amount_in: int,
    excess_bps: float,
    gross_profit: int,
    nonce: int,
    l2_head_block: int = 80507010,
    now_unix: int = 1791174746,
    gas_price_wei: int = 20_126_000,
    gas_limit: int = 600_000,
    max_fee_per_gas: int = 50_000_000,
    max_priority_fee_per_gas: int = 0,
    min_effective_excess_bps: float = 3.0,
    signer: Optional[ExecutorSigner] = None,
) -> Dict[str, Any]:
    if signer is None:
        signer = get_default_signer()

    va = VENUES[v_a_key]
    vb = VENUES[v_b_key]

    token_quote = USDC
    token_base = WETH
    t0 = min(token_quote, token_base)
    t1 = max(token_quote, token_base)

    leg_a = va["leg"]
    leg_b = vb["leg"]

    guard_observed = [copy.deepcopy(va["obs"]), copy.deepcopy(vb["obs"])]

    order = {
        "direction": direction,
        "tokenQuote": token_quote,
        "tokenBase": token_base,
        "pair_token0": t0,
        "pair_token1": t1,
        "flashloan_amount_wei": amount_in,
        "size_in_wei": amount_in,
        "excess_bps": excess_bps,
        "guard_status": "OK",
        "guard_observed": guard_observed,
        "quote_raw_gross_profit_quote_units": gross_profit,
        "venue_a": va.get("venue_name", va["kind"]),
        "venue_b": vb.get("venue_name", vb["kind"]),
        "arb_plan": {
            "legA": "0x" + leg_a.hex(),
            "legB": "0x" + leg_b.hex(),
            "tokenQuote": token_quote,
            "tokenBase": token_base,
            "direction": direction,
            "amountIn": amount_in,
        },
    }

    cfg = LivePlanConfig(
        max_amount_in_by_asset=MAX_AMOUNT_IN_BY_TOKEN,
        quote_tokens=TOKEN_DECIMALS,
        executor_version="v2",
        v2_guard_band=band_mode,
        v2_guard_residual_cap="on",
        v2_guard_residual_gas=residual_gas_mode,
        min_effective_excess_bps=min_effective_excess_bps,
        require_base_tax_clear=False,
    )

    res = build_live_plan(
        order,
        l2_head_block=l2_head_block,
        now_unix=now_unix,
        gas_price_wei=gas_price_wei,
        eth_usd=2705.0,
        quote_token_usd=1.0,
        cfg=cfg,
        gas_limit_est=gas_limit,
    )
    if not res.ok:
        raise ValueError(f"Failed to build ok sample {case_id}: {res.reject_code} {res.reject_detail}")

    signed = signer.sign_execute_arb(
        res.calldata,
        nonce=nonce,
        gas_limit=gas_limit,
        max_fee_per_gas=max_fee_per_gas,
        max_priority_fee_per_gas=max_priority_fee_per_gas,
        current_block=l2_head_block,
        now=float(now_unix),
        sim_calldata=res.sim_calldata,
    )

    # Decode guards for human/Rust inspectability
    from tools.live.arbplan_decode import decode_execute_arb_guarded_calldata
    d_guarded = decode_execute_arb_guarded_calldata(res.calldata)

    plan_dict = {
        "legA": "0x" + res.plan.leg_a.hex().lower(),
        "legB": "0x" + res.plan.leg_b.hex().lower(),
        "tokenQuote": res.plan.token_quote.lower(),
        "tokenBase": res.plan.token_base.lower(),
        "direction": res.plan.direction,
        "amountIn": res.plan.amount_in,
        "minProfit": res.plan.min_profit,
        "deadline": res.plan.deadline,
        "maxBlockNumber": res.plan.max_block_number,
    }

    return {
        "case_id": case_id,
        "expected": "ok",
        "inputs": {
            "order": order,
            "l2_head_block": l2_head_block,
            "now_unix": now_unix,
            "gas_price_wei": gas_price_wei,
            "eth_usd": 2705.0,
            "quote_token_usd": 1.0,
            "gas_limit": gas_limit,
            "nonce": nonce,
            "max_fee_per_gas": max_fee_per_gas,
            "max_priority_fee_per_gas": max_priority_fee_per_gas,
            "config": {
                "executor_version": "v2",
                "v2_guard_band": band_mode,
                "v2_guard_residual_cap": "on",
                "v2_guard_residual_gas": residual_gas_mode,
                "min_effective_excess_bps": min_effective_excess_bps,
            },
        },
        "plan": plan_dict,
        "guards": d_guarded["guards"],
        "calldata_hex": res.calldata,
        "raw_tx_hex": "0x" + signed.raw.hex(),
        "tx_hash": signed.tx_hash,
    }


def generate_ok_samples() -> List[Dict[str, Any]]:
    """Generates >= 300 OK samples covering all combinations and variants."""
    samples: List[Dict[str, Any]] = []
    signer = get_default_signer()

    # 18 topologies (9 pairs * 2 directions) * 2 guard bands * 2 residual gas modes = 72 configurations.
    # Generating 5 diverse parameter variations per config = 360 ok samples.
    var_profiles = [
        # var_idx, amount_in, excess_bps, gross_profit, nonce_offset, gas_price, gas_limit
        (1, 100_000_000, 25.0, 500_000, 0, 20_126_000, 600_000),      # Standard trade
        (2, 5_000_000, 12.0, 350_000, 1, 18_000_000, 500_000),        # Smaller trade
        (3, 500_000_000, 60.0, 1_500_000, 2, 25_000_000, 750_000),    # Exact cap boundary
        (4, 50_000_000, 3.5, 450_000, 3, 22_000_000, 580_000),        # Near min_effective_excess
        (5, 200_000_000, 30.0, 600_000, 4, 21_000_000, 650_000),      # Medium trade
    ]

    for pair_name, va_key, vb_key in VENUE_PAIRS:
        for direction in (1, 2):
            for band_mode in ("profit_band", "exact"):
                for gas_mode in ("once", "double"):
                    for (v_idx, amt, excess, gross, n_off, g_price, g_lim) in var_profiles:
                        case_id = f"ok_{pair_name}_d{direction}_{band_mode}_{gas_mode}_var{v_idx}"
                        sample = _build_ok_sample(
                            case_id=case_id,
                            v_a_key=va_key,
                            v_b_key=vb_key,
                            direction=direction,
                            band_mode=band_mode,
                            residual_gas_mode=gas_mode,
                            amount_in=amt,
                            excess_bps=excess,
                            gross_profit=gross,
                            nonce=n_off,
                            gas_price_wei=g_price,
                            gas_limit=g_lim,
                            signer=signer,
                        )
                        samples.append(sample)

    # 10 special boundary OK samples
    # Boundary 1: minProfit exactly reachable (est_gross == minProfit) in exact band mode
    # To compute exact minProfit, build once with dummy gross then set gross = minProfit
    sample_base = _build_ok_sample(
        "ok_boundary_min_profit_exact_hit",
        "v2_a", "v3_uni", 1, "exact", "once",
        amount_in=100_000_000, excess_bps=10.0, gross_profit=500_000, nonce=10, signer=signer
    )
    exact_min_profit = sample_base["plan"]["minProfit"]
    sample_exact_min = _build_ok_sample(
        "ok_boundary_min_profit_exact_hit",
        "v2_a", "v3_uni", 1, "exact", "once",
        amount_in=100_000_000, excess_bps=10.0, gross_profit=exact_min_profit, nonce=10, signer=signer
    )
    samples.append(sample_exact_min)

    # Boundary 2: amountIn exactly equals cap (500_000_000)
    samples.append(_build_ok_sample(
        "ok_boundary_amount_in_exact_cap",
        "v3_uni", "v4_std", 1, "profit_band", "once",
        amount_in=500_000_000, excess_bps=20.0, gross_profit=800_000, nonce=11, signer=signer
    ))

    # Boundary 3: min_effective_excess_bps exactly hit (excess_bps == 3.0)
    samples.append(_build_ok_sample(
        "ok_boundary_min_effective_excess_exact_hit",
        "v2_a", "v2_b", 2, "profit_band", "once",
        amount_in=80_000_000, excess_bps=3.0, gross_profit=500_000, nonce=12,
        min_effective_excess_bps=3.0, signer=signer
    ))

    # Boundary 4: residual_gas once rescued (in double, residual <= 0; in once, residual > 0 and passes)
    # min_profit_raw is ~87164, gas is ~38100. Gross 101150: double residual < 0, once residual > 0.
    samples.append(_build_ok_sample(
        "ok_boundary_residual_gas_once_rescued",
        "v3_uni", "v4_protofee", 1, "profit_band", "once",
        amount_in=300_000_000, excess_bps=10.26, gross_profit=101_150, nonce=13, signer=signer
    ))

    # Boundary 5: High excess fallback exact in profit_band (excess_bps > 1000.0 triggers fallback exact)
    samples.append(_build_ok_sample(
        "ok_boundary_high_excess_fallback_exact",
        "v2_a", "v3_uni", 1, "profit_band", "once",
        amount_in=100_000_000, excess_bps=1200.0, gross_profit=1_000_000, nonce=14, signer=signer
    ))

    # Boundary 6: High gas price (500 gwei / within limit)
    samples.append(_build_ok_sample(
        "ok_boundary_high_gas_price",
        "v4_std", "v4_highfee", 2, "profit_band", "once",
        amount_in=150_000_000, excess_bps=40.0, gross_profit=2_500_000, nonce=15,
        gas_price_wei=200_000_000, max_fee_per_gas=500_000_000, signer=signer
    ))

    # Boundary 7: Deadline close to execution (slack_seconds=3, deadline=now+3)
    samples.append(_build_ok_sample(
        "ok_boundary_slack_seconds_standard",
        "v2_b", "v4_protofee", 1, "profit_band", "double",
        amount_in=90_000_000, excess_bps=15.0, gross_profit=600_000, nonce=16, signer=signer
    ))

    # Boundary 8: Max priority fee per gas equals max fee per gas
    samples.append(_build_ok_sample(
        "ok_boundary_prio_fee_equals_max_fee",
        "v3_ramses", "v2_a", 2, "profit_band", "once",
        amount_in=120_000_000, excess_bps=22.0, gross_profit=700_000, nonce=17,
        max_fee_per_gas=40_000_000, max_priority_fee_per_gas=40_000_000, signer=signer
    ))

    # Boundary 9: Large block number (high L2 block number)
    samples.append(_build_ok_sample(
        "ok_boundary_large_block_number",
        "v4_protofee", "v2_b", 1, "exact", "once",
        amount_in=110_000_000, excess_bps=18.0, gross_profit=550_000, nonce=18,
        l2_head_block=99_999_999, signer=signer
    ))

    # Boundary 10: Nonce at high value (e.g. 1000000)
    samples.append(_build_ok_sample(
        "ok_boundary_high_nonce",
        "v3_other", "v4_std", 2, "profit_band", "once",
        amount_in=130_000_000, excess_bps=20.0, gross_profit=650_000, nonce=1_000_000, signer=signer
    ))

    return samples


def generate_refuse_samples() -> List[Dict[str, Any]]:
    """Generates comprehensive refuse samples covering EVERY signer and plan rule."""
    refuses: List[Dict[str, Any]] = []
    signer = get_default_signer()

    # Pre-generate a valid base transaction and plan for mutation
    base_ok = _build_ok_sample(
        "base_for_mutation", "v2_a", "v3_uni", 1, "profit_band", "once",
        amount_in=100_000_000, excess_bps=25.0, gross_profit=500_000, nonce=0, signer=signer
    )
    base_calldata = base_ok["calldata_hex"]
    base_inputs = base_ok["inputs"]
    l2_head = base_inputs["l2_head_block"]
    now_unix = base_inputs["now_unix"]

    # Re-derive sim_calldata for base
    plan_obj = ArbPlan(
        leg_a=bytes.fromhex(base_ok["plan"]["legA"][2:]),
        leg_b=bytes.fromhex(base_ok["plan"]["legB"][2:]),
        token_quote=base_ok["plan"]["tokenQuote"],
        token_base=base_ok["plan"]["tokenBase"],
        direction=base_ok["plan"]["direction"],
        amount_in=base_ok["plan"]["amountIn"],
        min_profit=base_ok["plan"]["minProfit"],
        deadline=base_ok["plan"]["deadline"],
        max_block_number=base_ok["plan"]["maxBlockNumber"],
    )
    base_sim_calldata = encode_execute_arb_calldata(plan_obj)

    # --------------------------------------------------------------------------
    # 1. Signer Top-Level Transaction Rails (M01-M04, M08-M09, S27, S40-S42)
    # --------------------------------------------------------------------------

    # R01: type != 2
    def _test_tx_refuse(rule_id: str, desc: str, expected_err: str, mutate_tx: Any) -> None:
        tx = {
            "type": 2,
            "chainId": CHAIN_ID,
            "nonce": 0,
            "to": EXECUTOR_ADDRESS,
            "value": 0,
            "gas": 600_000,
            "maxFeePerGas": 50_000_000,
            "maxPriorityFeePerGas": 0,
            "data": base_calldata,
        }
        mutate_tx(tx)
        try:
            signer._assert_tx(tx, float(now_unix), l2_head, sim_calldata=base_sim_calldata)
            raise AssertionError(f"Rule {rule_id} failed to refuse!")
        except SignRefused as ex:
            actual_err = str(ex)
            assert actual_err == expected_err, f"Rule {rule_id} mismatch: got {actual_err!r}, want {expected_err!r}"
            refuses.append({
                "case_id": rule_id,
                "rule": desc,
                "expected": "refuse",
                "stage": "signer",
                "error": actual_err,
                "inputs": {
                    "tx": tx,
                    "now": float(now_unix),
                    "current_block": l2_head,
                    "sim_calldata": base_sim_calldata,
                },
            })

    _test_tx_refuse("refuse_signer_type_not_2", "type must be 2 (EIP-1559)", "type must be 2 (EIP-1559)", lambda tx: tx.update({"type": 1}))
    _test_tx_refuse("refuse_signer_chain_id_mismatch", "chainId must be 4663", "chainId must be 4663", lambda tx: tx.update({"chainId": 1}))
    _test_tx_refuse("refuse_signer_value_nonzero", "value must be 0", "value must be 0", lambda tx: tx.update({"value": 1000}))
    _test_tx_refuse("refuse_signer_to_not_executor", "to must be pinned executor", "to must be the pinned ArbExecutorV1 address", lambda tx: tx.update({"to": "0x1111111111111111111111111111111111111111"}))
    _test_tx_refuse("refuse_signer_extra_keys", "tx unexpected keys (accessList disallowed)", "tx has unexpected fields (accessList and extra keys are not allowed)", lambda tx: tx.update({"accessList": []}))
    _test_tx_refuse("refuse_signer_gas_zero", "gas <= 0", "gas out of bounds", lambda tx: tx.update({"gas": 0}))
    _test_tx_refuse("refuse_signer_gas_exceeds_max", "gas > max_gas", "gas out of bounds", lambda tx: tx.update({"gas": DEFAULT_MAX_GAS_LIMIT + 1}))
    _test_tx_refuse("refuse_signer_fee_zero", "maxFeePerGas <= 0", "maxFeePerGas out of bounds", lambda tx: tx.update({"maxFeePerGas": 0}))
    _test_tx_refuse("refuse_signer_fee_exceeds_max", "maxFeePerGas > max_fee", "maxFeePerGas out of bounds", lambda tx: tx.update({"maxFeePerGas": DEFAULT_MAX_FEE_PER_GAS_WEI + 1}))
    _test_tx_refuse("refuse_signer_prio_exceeds_fee", "maxPriorityFeePerGas > maxFeePerGas", "maxPriorityFeePerGas out of bounds", lambda tx: tx.update({"maxPriorityFeePerGas": tx["maxFeePerGas"] + 1}))
    _test_tx_refuse("refuse_signer_nonce_negative", "nonce < 0", "nonce must be an int in [0, 2**64)", lambda tx: tx.update({"nonce": -1}))
    _test_tx_refuse("refuse_signer_nonce_too_large", "nonce > 2**64-1", "nonce must be an int in [0, 2**64)", lambda tx: tx.update({"nonce": 2**64}))
    _test_tx_refuse("refuse_signer_nonce_bool", "nonce is bool", "nonce must be an int in [0, 2**64)", lambda tx: tx.update({"nonce": True}))

    # --------------------------------------------------------------------------
    # 2. Signer Time / Block / Floor Checks
    # --------------------------------------------------------------------------
    base_tx = {
        "type": 2,
        "chainId": CHAIN_ID,
        "nonce": 0,
        "to": EXECUTOR_ADDRESS,
        "value": 0,
        "gas": 600_000,
        "maxFeePerGas": 50_000_000,
        "maxPriorityFeePerGas": 0,
        "data": base_calldata,
    }

    # now <= 0
    try:
        signer._assert_tx(base_tx, 0.0, l2_head, sim_calldata=base_sim_calldata)
        raise AssertionError("Failed to refuse now <= 0")
    except SignRefused as ex:
        refuses.append({
            "case_id": "refuse_signer_now_nonpositive",
            "rule": "now must be positive finite",
            "expected": "refuse",
            "stage": "signer",
            "error": str(ex),
            "inputs": {
                "tx": base_tx,
                "now": 0.0,
                "current_block": l2_head,
                "sim_calldata": base_sim_calldata,
            },
        })

    # min_profit_floor <= 0
    try:
        signer.sign_execute_arb(
            base_calldata,
            nonce=0,
            gas_limit=600000,
            max_fee_per_gas=50000000,
            max_priority_fee_per_gas=0,
            current_block=l2_head,
            now=float(now_unix),
            min_profit_floor=0,
            sim_calldata=base_sim_calldata,
        )
        raise AssertionError("Failed to refuse min_profit_floor <= 0")
    except SignRefused as ex:
        refuses.append({
            "case_id": "refuse_signer_min_profit_floor_invalid",
            "rule": "min_profit_floor must be positive int",
            "expected": "refuse",
            "stage": "signer",
            "error": str(ex),
            "inputs": {
                "calldata": base_calldata,
                "sim_calldata": base_sim_calldata,
                "min_profit_floor": 0,
                "now": float(now_unix),
                "current_block": l2_head,
            },
        })

    # minProfit < min_profit_floor
    try:
        high_floor = base_ok["plan"]["minProfit"] + 1000
        signer.sign_execute_arb(
            base_calldata,
            nonce=0,
            gas_limit=600000,
            max_fee_per_gas=50000000,
            max_priority_fee_per_gas=0,
            current_block=l2_head,
            now=float(now_unix),
            min_profit_floor=high_floor,
            sim_calldata=base_sim_calldata,
        )
        raise AssertionError("Failed to refuse minProfit < floor")
    except SignRefused as ex:
        refuses.append({
            "case_id": "refuse_signer_min_profit_below_floor",
            "rule": "minProfit below floor",
            "expected": "refuse",
            "stage": "signer",
            "error": str(ex),
            "inputs": {
                "calldata": base_calldata,
                "sim_calldata": base_sim_calldata,
                "min_profit_floor": high_floor,
                "now": float(now_unix),
                "current_block": l2_head,
            },
        })

    # --------------------------------------------------------------------------
    # 3. Calldata & sim_calldata validation rails (v2 guarded)
    # --------------------------------------------------------------------------
    # data not 0x hex
    _test_tx_refuse("refuse_signer_calldata_not_hex", "data not 0x hex", "data must be a 0x hex string", lambda tx: tx.update({"data": "1234"}))

    # wrong selector
    _test_tx_refuse("refuse_signer_calldata_wrong_selector", "calldata selector invalid", "calldata selector must be executeArb or executeArbGuarded", lambda tx: tx.update({"data": "0x12345678" + base_calldata[10:]}))

    # calldata truncated
    _test_tx_refuse("refuse_signer_calldata_truncated", "calldata does not decode", "calldata does not decode as an executeArbGuarded plan", lambda tx: tx.update({"data": base_calldata[:200]}))

    # sim_calldata is None
    try:
        signer._validate_plan_calldata(base_calldata, float(now_unix), l2_head, sim_calldata=None)
        raise AssertionError("Failed to refuse missing sim_calldata")
    except SignRefused as ex:
        refuses.append({
            "case_id": "refuse_signer_sim_calldata_missing",
            "rule": "sim_calldata required for v2 guarded",
            "expected": "refuse",
            "stage": "signer",
            "error": str(ex),
            "inputs": {
                "calldata": base_calldata,
                "sim_calldata": None,
                "now": float(now_unix),
                "current_block": l2_head,
            },
        })

    # sim_calldata not 0x hex
    try:
        signer._validate_plan_calldata(base_calldata, float(now_unix), l2_head, sim_calldata="not_hex")
        raise AssertionError("Failed to refuse non-hex sim_calldata")
    except SignRefused as ex:
        refuses.append({
            "case_id": "refuse_signer_sim_calldata_not_hex",
            "rule": "sim_calldata must be 0x hex",
            "expected": "refuse",
            "stage": "signer",
            "error": str(ex),
            "inputs": {
                "calldata": base_calldata,
                "sim_calldata": "not_hex",
                "now": float(now_unix),
                "current_block": l2_head,
            },
        })

    # sim_calldata selector not executeArb
    sc_wrong_sel = "0x12345678" + base_sim_calldata[10:]
    try:
        signer._validate_plan_calldata(base_calldata, float(now_unix), l2_head, sim_calldata=sc_wrong_sel)
        raise AssertionError("Failed to refuse wrong sim_calldata selector")
    except SignRefused as ex:
        refuses.append({
            "case_id": "refuse_signer_sim_calldata_wrong_selector",
            "rule": "sim_calldata selector must be executeArb",
            "expected": "refuse",
            "stage": "signer",
            "error": str(ex),
            "inputs": {
                "calldata": base_calldata,
                "sim_calldata": sc_wrong_sel,
                "now": float(now_unix),
                "current_block": l2_head,
            },
        })

    # sim_calldata does not decode
    sc_trunc = base_sim_calldata[:100]
    try:
        signer._validate_plan_calldata(base_calldata, float(now_unix), l2_head, sim_calldata=sc_trunc)
        raise AssertionError("Failed to refuse truncated sim_calldata")
    except SignRefused as ex:
        refuses.append({
            "case_id": "refuse_signer_sim_calldata_truncated",
            "rule": "sim_calldata decode fail",
            "expected": "refuse",
            "stage": "signer",
            "error": str(ex),
            "inputs": {
                "calldata": base_calldata,
                "sim_calldata": sc_trunc,
                "now": float(now_unix),
                "current_block": l2_head,
            },
        })

    # sim_calldata not canonical (dirty trailing bytes)
    sc_not_canon = base_sim_calldata + "deadbeef"
    try:
        signer._validate_plan_calldata(base_calldata, float(now_unix), l2_head, sim_calldata=sc_not_canon)
        raise AssertionError("Failed to refuse non-canonical sim_calldata")
    except SignRefused as ex:
        refuses.append({
            "case_id": "refuse_signer_sim_calldata_not_canonical",
            "rule": "sim_calldata not in canonical form",
            "expected": "refuse",
            "stage": "signer",
            "error": str(ex),
            "inputs": {
                "calldata": base_calldata,
                "sim_calldata": sc_not_canon,
                "now": float(now_unix),
                "current_block": l2_head,
            },
        })

    # plan in guarded calldata does not match simulation plan (e.g. amountIn mismatch)
    mismatch_plan = copy.copy(plan_obj)
    mismatch_plan.amount_in += 1
    mismatch_sim = encode_execute_arb_calldata(mismatch_plan)
    try:
        signer._validate_plan_calldata(base_calldata, float(now_unix), l2_head, sim_calldata=mismatch_sim)
        raise AssertionError("Failed to refuse plan mismatch")
    except SignRefused as ex:
        refuses.append({
            "case_id": "refuse_signer_sim_plan_mismatch_amount_in",
            "rule": "guarded plan matches simulation plan",
            "expected": "refuse",
            "stage": "signer",
            "error": str(ex),
            "inputs": {
                "calldata": base_calldata,
                "sim_calldata": mismatch_sim,
                "now": float(now_unix),
                "current_block": l2_head,
            },
        })

    # guarded calldata not canonical (dirty trailing bytes)
    cd_not_canon = base_calldata + "00"
    try:
        signer._validate_plan_calldata(cd_not_canon, float(now_unix), l2_head, sim_calldata=base_sim_calldata)
        raise AssertionError("Failed to refuse non-canonical guarded calldata")
    except SignRefused as ex:
        refuses.append({
            "case_id": "refuse_signer_guarded_calldata_not_canonical",
            "rule": "guarded calldata is in canonical form",
            "expected": "refuse",
            "stage": "signer",
            "error": str(ex),
            "inputs": {
                "calldata": cd_not_canon,
                "sim_calldata": base_sim_calldata,
                "now": float(now_unix),
                "current_block": l2_head,
            },
        })

    # --------------------------------------------------------------------------
    # 4. Guard Validation Rails (kind, bounds, which, pool coverage)
    # --------------------------------------------------------------------------
    from tools.live.arbplan_decode import decode_execute_arb_guarded_calldata
    d_g = decode_execute_arb_guarded_calldata(base_calldata)
    guards_raw = [
        PoolGuard(
            kind=g["kind"],
            target=g["target"],
            pool_id=g["poolId"],
            lo=g["lo"],
            hi=g["hi"],
            which=g["which"],
        )
        for g in d_g["guards"]
    ]

    def _test_guard_refuse(rule_id: str, desc: str, expected_err: str, custom_guards: List[PoolGuard]) -> None:
        cd = encode_execute_arb_guarded(plan_obj, custom_guards)
        try:
            signer._validate_plan_calldata(cd, float(now_unix), l2_head, sim_calldata=base_sim_calldata)
            raise AssertionError(f"Rule {rule_id} failed to refuse!")
        except SignRefused as ex:
            actual_err = str(ex)
            assert actual_err == expected_err, f"Rule {rule_id} mismatch: got {actual_err!r}, want {expected_err!r}"
            refuses.append({
                "case_id": rule_id,
                "rule": desc,
                "expected": "refuse",
                "stage": "signer",
                "error": actual_err,
                "inputs": {
                    "calldata": cd,
                    "sim_calldata": base_sim_calldata,
                },
            })

    # guards count 0
    _test_guard_refuse("refuse_signer_guards_count_zero", "guards count must be 1..4", "guards count must be between 1 and 4", [])

    # guards count > 4 (5 guards)
    g_extra = copy.deepcopy(guards_raw) + [copy.deepcopy(guards_raw[0])] * (5 - len(guards_raw))
    _test_guard_refuse("refuse_signer_guards_count_exceeded", "guards count must be 1..4", "guards count must be between 1 and 4", g_extra)

    # guard lo > hi
    g_lo_hi = [copy.deepcopy(g) for g in guards_raw]
    g_lo_hi[0].lo = g_lo_hi[0].hi + 1
    # Bypass PoolGuard __post_init__ check to test signer's check
    object.__setattr__(g_lo_hi[0], "lo", g_lo_hi[0].hi + 1)
    _test_guard_refuse("refuse_signer_guard_lo_gt_hi", "guard lo > hi", "guard lo > hi", g_lo_hi)

    # guard kind 1 which invalid (which = 2)
    g_which_inv = [copy.deepcopy(g) for g in guards_raw]
    object.__setattr__(g_which_inv[0], "which", 2)
    _test_guard_refuse("refuse_signer_guard_which_invalid_v2", "guard which invalid for kind 1", "guard which invalid for kind 1", g_which_inv)

    # guard kind 1 target mismatch (not in plan)
    g_tgt_mismatch = [copy.deepcopy(g) for g in guards_raw]
    object.__setattr__(g_tgt_mismatch[0], "target", "0x1234567890123456789012345678901234567890")
    _test_guard_refuse("refuse_signer_guard_target_mismatch_v2", "guard kind 1 target must be a V2 pair in the plan", "guard kind 1 target must be a V2 pair in the plan", g_tgt_mismatch)

    # guard kind 2 which must be 0
    # In base_ok, legB is V3 (guards_raw[2] is kind 2)
    g_v3_which = [copy.deepcopy(g) for g in guards_raw]
    object.__setattr__(g_v3_which[2], "which", 1)
    _test_guard_refuse("refuse_signer_guard_which_nonzero_v3", "guard which must be 0 for kind 2", "guard which must be 0 for kind 2", g_v3_which)

    # guard kind 2 target mismatch
    g_v3_tgt = [copy.deepcopy(g) for g in guards_raw]
    object.__setattr__(g_v3_tgt[2], "target", "0x1234567890123456789012345678901234567890")
    _test_guard_refuse("refuse_signer_guard_target_mismatch_v3", "guard kind 2 target must be a V3 pool in the plan", "guard kind 2 target must be a V3 pool in the plan", g_v3_tgt)

    # V2 pool requires both reserve0 and reserve1 guards (drop reserve1 guard)
    g_missing_r1 = [guards_raw[0], guards_raw[2]]
    _test_guard_refuse("refuse_signer_guard_v2_missing_reserve1", "V2 requires reserve0 and reserve1", f"V2 pool {PAIR_V2_A} requires both reserve0 and reserve1 guards", g_missing_r1)

    # V3 pool requires sqrtPrice guard (drop V3 guard)
    g_missing_v3 = [guards_raw[0], guards_raw[1]]
    _test_guard_refuse("refuse_signer_guard_v3_missing", "V3 requires sqrtPrice guard", f"V3 pool {POOL_V3_UNI} requires a sqrtPrice guard", g_missing_v3)

    # V4 Guard checks: build a V4 plan and test V4 guard rules
    base_v4 = _build_ok_sample(
        "base_v4", "v4_std", "v3_uni", 1, "profit_band", "once",
        amount_in=100_000_000, excess_bps=20.0, gross_profit=500_000, nonce=0, signer=signer
    )
    plan_v4 = ArbPlan(
        leg_a=bytes.fromhex(base_v4["plan"]["legA"][2:]),
        leg_b=bytes.fromhex(base_v4["plan"]["legB"][2:]),
        token_quote=base_v4["plan"]["tokenQuote"],
        token_base=base_v4["plan"]["tokenBase"],
        direction=base_v4["plan"]["direction"],
        amount_in=base_v4["plan"]["amountIn"],
        min_profit=base_v4["plan"]["minProfit"],
        deadline=base_v4["plan"]["deadline"],
        max_block_number=base_v4["plan"]["maxBlockNumber"],
    )
    sim_v4 = encode_execute_arb_calldata(plan_v4)
    d_v4 = decode_execute_arb_guarded_calldata(base_v4["calldata_hex"])
    guards_v4 = [
        PoolGuard(
            kind=g["kind"],
            target=g["target"],
            pool_id=g["poolId"],
            lo=g["lo"],
            hi=g["hi"],
            which=g["which"],
        )
        for g in d_v4["guards"]
    ]

    # guard kind 3 which != 0
    g_v4_which = [copy.deepcopy(g) for g in guards_v4]
    object.__setattr__(g_v4_which[0], "which", 1)
    cd_v4_which = encode_execute_arb_guarded(plan_v4, g_v4_which)
    try:
        signer._validate_plan_calldata(cd_v4_which, float(now_unix), l2_head, sim_calldata=sim_v4)
        raise AssertionError("Failed to refuse V4 which != 0")
    except SignRefused as ex:
        refuses.append({
            "case_id": "refuse_signer_guard_which_nonzero_v4",
            "rule": "guard which must be 0 for kind 3",
            "expected": "refuse",
            "stage": "signer",
            "error": str(ex),
            "inputs": {"calldata": cd_v4_which, "sim_calldata": sim_v4},
        })

    # guard kind 3 target must be PoolManager
    g_v4_tgt = [copy.deepcopy(g) for g in guards_v4]
    object.__setattr__(g_v4_tgt[0], "target", "0x1234567890123456789012345678901234567890")
    cd_v4_tgt = encode_execute_arb_guarded(plan_v4, g_v4_tgt)
    try:
        signer._validate_plan_calldata(cd_v4_tgt, float(now_unix), l2_head, sim_calldata=sim_v4)
        raise AssertionError("Failed to refuse V4 target not PoolManager")
    except SignRefused as ex:
        refuses.append({
            "case_id": "refuse_signer_guard_v4_target_not_pool_manager",
            "rule": "guard kind 3 target must be PoolManager",
            "expected": "refuse",
            "stage": "signer",
            "error": str(ex),
            "inputs": {"calldata": cd_v4_tgt, "sim_calldata": sim_v4},
        })

    # guard kind 3 poolId not in plan
    g_v4_pid = [copy.deepcopy(g) for g in guards_v4]
    object.__setattr__(g_v4_pid[0], "pool_id", "0x" + "aa" * 32)
    cd_v4_pid = encode_execute_arb_guarded(plan_v4, g_v4_pid)
    try:
        signer._validate_plan_calldata(cd_v4_pid, float(now_unix), l2_head, sim_calldata=sim_v4)
        raise AssertionError("Failed to refuse V4 poolId mismatch")
    except SignRefused as ex:
        refuses.append({
            "case_id": "refuse_signer_guard_v4_pool_id_mismatch",
            "rule": "guard kind 3 poolId not in plan",
            "expected": "refuse",
            "stage": "signer",
            "error": str(ex),
            "inputs": {"calldata": cd_v4_pid, "sim_calldata": sim_v4},
        })

    # V4 pool requires sqrtPrice guard (drop V4 guard)
    cd_missing_v4 = encode_execute_arb_guarded(plan_v4, [guards_v4[1]])
    try:
        signer._validate_plan_calldata(cd_missing_v4, float(now_unix), l2_head, sim_calldata=sim_v4)
        raise AssertionError("Failed to refuse missing V4 guard")
    except SignRefused as ex:
        refuses.append({
            "case_id": "refuse_signer_guard_v4_missing",
            "rule": "V4 pool requires sqrtPrice guard",
            "expected": "refuse",
            "stage": "signer",
            "error": str(ex),
            "inputs": {"calldata": cd_missing_v4, "sim_calldata": sim_v4},
        })

    # --------------------------------------------------------------------------
    # 5. ArbPlan Value & Horizon Rails (M05, M06, M07, M10-M12, M19-M20, S22, S25-S26, S28-S29)
    # --------------------------------------------------------------------------
    def _test_plan_field_refuse(rule_id: str, desc: str, expected_err: str, mutate_plan: Any, now_val: Optional[float] = None, block_val: Optional[int] = None) -> None:
        p_mut = copy.copy(plan_obj)
        mutate_plan(p_mut)
        cd = encode_execute_arb_guarded(p_mut, guards_raw)
        sim = encode_execute_arb_calldata(p_mut)
        t_now = float(now_unix) if now_val is None else now_val
        blk = l2_head if block_val is None else block_val
        try:
            signer._validate_plan_calldata(cd, t_now, blk, sim_calldata=sim)
            raise AssertionError(f"Rule {rule_id} failed to refuse!")
        except SignRefused as ex:
            actual_err = str(ex)
            assert actual_err == expected_err, f"Rule {rule_id} mismatch: got {actual_err!r}, want {expected_err!r}"
            refuses.append({
                "case_id": rule_id,
                "rule": desc,
                "expected": "refuse",
                "stage": "signer",
                "error": actual_err,
                "inputs": {
                    "calldata": cd,
                    "sim_calldata": sim,
                    "now": t_now,
                    "current_block": blk,
                },
            })

    # minProfit <= 0
    _test_plan_field_refuse("refuse_signer_min_profit_zero", "minProfit <= 0", "minProfit must be > 0", lambda p: setattr(p, "min_profit", 0))

    # direction not in {1, 2}
    _test_plan_field_refuse("refuse_signer_direction_zero", "direction 0 invalid", "direction must be 1 or 2", lambda p: setattr(p, "direction", 0))
    _test_plan_field_refuse("refuse_signer_direction_three", "direction 3 invalid", "direction must be 1 or 2", lambda p: setattr(p, "direction", 3))

    # current_block <= L2_BLOCK_SANITY_MIN (1000)
    _test_plan_field_refuse("refuse_signer_current_block_implausible", "current_block <= 1000", "current_block must be an L2-scale block number", lambda p: None, block_val=1000)

    # deadline <= now
    _test_plan_field_refuse("refuse_signer_deadline_expired", "deadline <= now", "deadline is not in the future", lambda p: setattr(p, "deadline", now_unix))

    # deadline > now + horizon (horizon=120)
    _test_plan_field_refuse("refuse_signer_deadline_too_far", "deadline > now + horizon", "deadline is too far in the future", lambda p: setattr(p, "deadline", now_unix + 121))

    # maxBlockNumber <= current_block
    _test_plan_field_refuse("refuse_signer_max_block_expired", "maxBlockNumber <= current_block", "maxBlockNumber is not after the current block", lambda p: setattr(p, "max_block_number", l2_head))

    # maxBlockNumber > current_block + horizon (horizon=600)
    _test_plan_field_refuse("refuse_signer_max_block_too_far", "maxBlockNumber > current_block + horizon", "maxBlockNumber is too far ahead", lambda p: setattr(p, "max_block_number", l2_head + 601))

    # tokenQuote == tokenBase
    _test_plan_field_refuse("refuse_signer_token_quote_equals_base", "tokenQuote == tokenBase", "tokenQuote and tokenBase must differ", lambda p: setattr(p, "token_base", p.token_quote))

    # tokenQuote not whitelisted
    _test_plan_field_refuse("refuse_signer_token_quote_not_whitelisted", "tokenQuote not whitelisted", "tokenQuote is not whitelisted", lambda p: setattr(p, "token_quote", TOKEN_NOT_WHITELISTED))

    # tokenBase not whitelisted
    _test_plan_field_refuse("refuse_signer_token_base_not_whitelisted", "tokenBase not whitelisted", "tokenBase is not whitelisted", lambda p: setattr(p, "token_base", TOKEN_NOT_WHITELISTED))

    # amountIn <= 0
    _test_plan_field_refuse("refuse_signer_amount_in_zero", "amountIn <= 0", "amountIn out of bounds", lambda p: setattr(p, "amount_in", 0))

    # amountIn > cap (USDC cap = 500_000_000)
    _test_plan_field_refuse("refuse_signer_amount_in_exceeds_cap", "amountIn > cap", "amountIn out of bounds", lambda p: setattr(p, "amount_in", 500_000_001))

    # legA pool not whitelisted (provide matching guards so guard validation passes and pool whitelist check fires)
    g_not_wl_a = [
        PoolGuard(kind=1, target=POOL_NOT_WHITELISTED, pool_id=b"\x00" * 32, lo=100, hi=200, which=0),
        PoolGuard(kind=1, target=POOL_NOT_WHITELISTED, pool_id=b"\x00" * 32, lo=100, hi=200, which=1),
        guards_raw[2],
    ]
    p_not_wl_a = copy.copy(plan_obj)
    p_not_wl_a.leg_a = make_v2_leg(POOL_NOT_WHITELISTED)
    cd_not_wl_a = encode_execute_arb_guarded(p_not_wl_a, g_not_wl_a)
    sim_not_wl_a = encode_execute_arb_calldata(p_not_wl_a)
    try:
        signer._validate_plan_calldata(cd_not_wl_a, float(now_unix), l2_head, sim_calldata=sim_not_wl_a)
        raise AssertionError("Failed to refuse legA pool not whitelisted")
    except SignRefused as ex:
        assert str(ex) == "legA pool is not whitelisted"
        refuses.append({
            "case_id": "refuse_signer_leg_a_pool_not_whitelisted",
            "rule": "legA pool not whitelisted",
            "expected": "refuse",
            "stage": "signer",
            "error": str(ex),
            "inputs": {"calldata": cd_not_wl_a, "sim_calldata": sim_not_wl_a},
        })

    # legB pool not whitelisted
    g_not_wl_b = [
        guards_raw[0],
        guards_raw[1],
        PoolGuard(kind=2, target=POOL_NOT_WHITELISTED, pool_id=b"\x00" * 32, lo=100, hi=200, which=0),
    ]
    p_not_wl_b = copy.copy(plan_obj)
    p_not_wl_b.leg_b = make_v3_leg(POOL_NOT_WHITELISTED)
    cd_not_wl_b = encode_execute_arb_guarded(p_not_wl_b, g_not_wl_b)
    sim_not_wl_b = encode_execute_arb_calldata(p_not_wl_b)
    try:
        signer._validate_plan_calldata(cd_not_wl_b, float(now_unix), l2_head, sim_calldata=sim_not_wl_b)
        raise AssertionError("Failed to refuse legB pool not whitelisted")
    except SignRefused as ex:
        assert str(ex) == "legB pool is not whitelisted"
        refuses.append({
            "case_id": "refuse_signer_leg_b_pool_not_whitelisted",
            "rule": "legB pool not whitelisted",
            "expected": "refuse",
            "stage": "signer",
            "error": str(ex),
            "inputs": {"calldata": cd_not_wl_b, "sim_calldata": sim_not_wl_b},
        })

    # unknown leg kind
    p_unknown = copy.copy(plan_obj)
    p_unknown.leg_a = b"\x12" * 15
    cd_unknown = encode_execute_arb_guarded(p_unknown, guards_raw)
    sim_unknown = encode_execute_arb_calldata(p_unknown)
    try:
        signer._validate_plan_calldata(cd_unknown, float(now_unix), l2_head, sim_calldata=sim_unknown)
        raise AssertionError("Failed to refuse unknown leg kind")
    except SignRefused as ex:
        assert str(ex) == "unknown leg kind in plan"
        refuses.append({
            "case_id": "refuse_signer_leg_kind_unknown",
            "rule": "unknown leg kind",
            "expected": "refuse",
            "stage": "signer",
            "error": str(ex),
            "inputs": {"calldata": cd_unknown, "sim_calldata": sim_unknown},
        })

    # --------------------------------------------------------------------------
    # 6. LivePlan (Planning Phase) Refusal Rules
    # --------------------------------------------------------------------------
    def _test_live_plan_refuse(
        rule_id: str,
        desc: str,
        expected_code: str,
        mutate_order: Optional[Any] = None,
        mutate_cfg: Optional[Any] = None,
        override_inputs: Optional[Dict[str, Any]] = None,
    ) -> None:
        o = copy.deepcopy(base_inputs["order"])
        if mutate_order:
            mutate_order(o)

        cfg_dict = dict(
            max_amount_in_by_asset=MAX_AMOUNT_IN_BY_TOKEN,
            quote_tokens=TOKEN_DECIMALS,
            executor_version="v2",
            v2_guard_band="profit_band",
            v2_guard_residual_cap="on",
            v2_guard_residual_gas="once",
            min_effective_excess_bps=3.0,
            require_base_tax_clear=False,
        )
        if mutate_cfg:
            mutate_cfg(cfg_dict)
        cfg = LivePlanConfig(**cfg_dict)

        kw = dict(
            l2_head_block=l2_head,
            now_unix=now_unix,
            gas_price_wei=20_126_000,
            eth_usd=2705.0,
            quote_token_usd=1.0,
            cfg=cfg,
            gas_limit_est=600_000,
        )
        if override_inputs:
            kw.update(override_inputs)

        res = build_live_plan(o, **kw)
        assert res.ok is False, f"Rule {rule_id} did not reject!"
        assert res.reject_code == expected_code, f"Rule {rule_id} code mismatch: got {res.reject_code}, want {expected_code}"

        refuses.append({
            "case_id": rule_id,
            "rule": desc,
            "expected": "refuse",
            "stage": "plan",
            "reject_code": res.reject_code,
            "error": res.reject_detail,
            "inputs": {
                "order": o,
                "config": cfg_dict,
                "l2_head_block": kw["l2_head_block"],
                "now_unix": kw["now_unix"],
                "gas_price_wei": kw["gas_price_wei"],
                "eth_usd": kw["eth_usd"],
                "quote_token_usd": kw["quote_token_usd"],
                "gas_limit_est": kw["gas_limit_est"],
            },
        })

    # PLAN_MIN_PROFIT_UNREACHABLE: gross profit < minProfit
    _test_live_plan_refuse(
        "refuse_plan_min_profit_unreachable",
        "PLAN_MIN_PROFIT_UNREACHABLE",
        PLAN_MIN_PROFIT_UNREACHABLE,
        mutate_order=lambda o: o.update({"quote_raw_gross_profit_quote_units": 1000}),
    )

    # PLAN_AMOUNT_EXCEEDS_CAP: amountIn > configured cap
    _test_live_plan_refuse(
        "refuse_plan_amount_exceeds_cap",
        "PLAN_AMOUNT_EXCEEDS_CAP",
        PLAN_AMOUNT_EXCEEDS_CAP,
        mutate_order=lambda o: o["arb_plan"].update({"amountIn": 500_000_001}),
    )

    # PLAN_BAD_AMOUNT: amountIn <= 0
    _test_live_plan_refuse(
        "refuse_plan_bad_amount",
        "PLAN_BAD_AMOUNT",
        PLAN_BAD_AMOUNT,
        mutate_order=lambda o: o["arb_plan"].update({"amountIn": 0}),
    )

    # PLAN_MIN_EFFECTIVE_EXCESS: excess_bps < min_effective_excess_bps (3.0)
    _test_live_plan_refuse(
        "refuse_plan_min_effective_excess",
        "PLAN_MIN_EFFECTIVE_EXCESS",
        PLAN_MIN_EFFECTIVE_EXCESS,
        mutate_order=lambda o: o.update({"excess_bps": 2.5}),
        mutate_cfg=lambda c: c.update({"min_effective_excess_bps": 3.0}),
    )

    # PLAN_GUARD_RESIDUAL_NONPOSITIVE: residual_bps <= 0 under residual cap
    # With min_profit ~78996 and gas ~32664, gross=85000 is > minProfit but < minProfit + gas in double mode
    _test_live_plan_refuse(
        "refuse_plan_guard_residual_nonpositive",
        "PLAN_GUARD_RESIDUAL_NONPOSITIVE",
        PLAN_GUARD_RESIDUAL_NONPOSITIVE,
        mutate_order=lambda o: o.update({"quote_raw_gross_profit_quote_units": 85000}),
        mutate_cfg=lambda c: c.update({"v2_guard_residual_gas": "double"}),
    )

    # PLAN_TOKEN_NOT_WHITELISTED: tokenQuote not in config quote_tokens
    def _mutate_unwhitelisted_token(o: Dict[str, Any]) -> None:
        o["tokenQuote"] = TOKEN_NOT_WHITELISTED
        o["arb_plan"]["tokenQuote"] = TOKEN_NOT_WHITELISTED
        tb = o["tokenBase"]
        o["pair_token0"] = min(TOKEN_NOT_WHITELISTED, tb)
        o["pair_token1"] = max(TOKEN_NOT_WHITELISTED, tb)

    _test_live_plan_refuse(
        "refuse_plan_token_not_whitelisted",
        "PLAN_TOKEN_NOT_WHITELISTED",
        PLAN_TOKEN_NOT_WHITELISTED,
        mutate_order=_mutate_unwhitelisted_token,
    )

    # PLAN_NOT_TWO_LEG_LOOP: direction not in {1, 2}
    _test_live_plan_refuse(
        "refuse_plan_not_two_leg_loop_direction",
        "PLAN_NOT_TWO_LEG_LOOP",
        PLAN_NOT_TWO_LEG_LOOP,
        mutate_order=lambda o: (o.update({"direction": 0}), o["arb_plan"].update({"direction": 0})),
    )

    # PLAN_NOT_TWO_LEG_LOOP: tokenQuote == tokenBase
    _test_live_plan_refuse(
        "refuse_plan_not_two_leg_loop_same_tokens",
        "PLAN_NOT_TWO_LEG_LOOP",
        PLAN_NOT_TWO_LEG_LOOP,
        mutate_order=lambda o: (o.update({"tokenBase": o["tokenQuote"]}), o["arb_plan"].update({"tokenBase": o["tokenQuote"]})),
    )

    # PLAN_POOL_TYPE_UNKNOWN: malformed leg bytes
    _test_live_plan_refuse(
        "refuse_plan_pool_type_unknown",
        "PLAN_POOL_TYPE_UNKNOWN",
        PLAN_POOL_TYPE_UNKNOWN,
        mutate_order=lambda o: o["arb_plan"].update({"legA": "0x1234"}),
    )

    # PLAN_POOL_TYPE_ALGEBRA: Algebra pool rejected when allow_algebra is False
    leg_alg = make_v3_leg(POOL_ALGEBRA_KNOWN)
    _test_live_plan_refuse(
        "refuse_plan_pool_type_algebra",
        "PLAN_POOL_TYPE_ALGEBRA",
        PLAN_POOL_TYPE_ALGEBRA,
        mutate_order=lambda o: o["arb_plan"].update({"legA": "0x" + leg_alg.hex()}),
        mutate_cfg=lambda c: c.update({"algebra_pools": frozenset([POOL_ALGEBRA_KNOWN]), "allow_algebra": False}),
    )

    # PLAN_L2_BLOCK_IMPLAUSIBLE: l2_head <= 1000
    _test_live_plan_refuse(
        "refuse_plan_l2_block_implausible",
        "PLAN_L2_BLOCK_IMPLAUSIBLE",
        PLAN_L2_BLOCK_IMPLAUSIBLE,
        override_inputs={"l2_head_block": 1000},
    )

    # PLAN_BAD_INPUT: now_unix <= 0
    _test_live_plan_refuse(
        "refuse_plan_bad_input_now",
        "PLAN_BAD_INPUT",
        PLAN_BAD_INPUT,
        override_inputs={"now_unix": 0},
    )

    # PLAN_BAD_INPUT: gas_price_wei <= 0
    _test_live_plan_refuse(
        "refuse_plan_bad_input_gas_price",
        "PLAN_BAD_INPUT",
        PLAN_BAD_INPUT,
        override_inputs={"gas_price_wei": 0},
    )

    return refuses


def _json_default(obj: Any) -> Any:
    if isinstance(obj, (set, frozenset)):
        return sorted(list(obj))
    if isinstance(obj, (bytes, bytearray)):
        return "0x" + bytes(obj).hex()
    if isinstance(obj, Decimal):
        return str(obj)
    raise TypeError(f"Object of type {type(obj)} is not JSON serializable")


def generate_all(out_dir: Path) -> Tuple[int, int, Dict[str, int]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / "p2_golden.jsonl"

    ok_samples = generate_ok_samples()
    refuse_samples = generate_refuse_samples()

    # Rule coverage stats
    rule_counts: Dict[str, int] = {}
    for r in refuse_samples:
        rule_counts[r["case_id"]] = rule_counts.get(r["case_id"], 0) + 1

    lines = []
    for s in ok_samples:
        lines.append(json.dumps(s, sort_keys=True, default=_json_default) + "\n")
    for s in refuse_samples:
        lines.append(json.dumps(s, sort_keys=True, default=_json_default) + "\n")

    out_file.write_text("".join(lines), encoding="utf-8")
    return len(ok_samples), len(refuse_samples), rule_counts


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate P2 fast-path golden samples.")
    parser.add_argument("--out", required=True, help="Output directory for p2_golden.jsonl")
    args = parser.parse_args()

    out_path = Path(args.out).resolve()
    n_ok, n_refuse, rules = generate_all(out_path)
    print(f"Generated {n_ok} ok samples and {n_refuse} refuse samples across {len(rules)} refusal rules.")
    print(f"Output: {out_path / 'p2_golden.jsonl'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
