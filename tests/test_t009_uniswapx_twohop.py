"""
tests/test_t009_uniswapx_twohop.py

Unit test suite for T009 UniswapX two-hop composition plans and geometric evaluator.
FOREGROUND ONLY, OFFLINE ONLY, NO NETWORK, NO FUNDS, NO RPC.

Covers all 11 required scenarios from specification:
1. tokendirection: Swap direction (zero_for_one True/False) derived strictly from pool token0/token1.
2. nativeexplicit: Explicit native wrapper proposal: Native (0x0) != WETH (0x0bd7...), withdrawTo reactor.
3. feeunknown: Missing fee handled as UNKNOWN, never defaulted to 0.
4. hookmissing: V4 hooks unverified / missing hooks classified as V4_UNKNOWN.
5. onelegmissing: Missing Leg 1 or Leg 2 pool prevents route creation.
6. MIDcontinuity: Token continuity violation (Leg 1 out != Leg 2 in) caught and rejected.
7. fixedhashwrong: Head block number / hash mismatch caught and rejected.
8. fullinputpartial: Full input integer conservation; Leg 2 input derives from Leg 1 actual quote output, not copied baseInput.
9. multicandidateallquoted: Deterministic ranking and bounding to max 4 routes and max 16 pool getter sets.
10. rawnegative: Missing state at observed head yields UNKNOWN, never negative or fabricated 0 profit.
11. missingbalancewithnonceclear: Swapper balance deficiency caught even when nonce is clear.
12. executor_compatibility: ArbExecutorV1 lacks 0x585da628; prototype _executeOnewayAmms is abstract.
"""

import pytest
import os
import sys
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.chain_census.t009_uniswapx_twohop import (
    NATIVE_SENTINEL,
    WETH_ADDRESS,
    TARGET_HASH_1,
    TARGET_HASH_2,
    NonceClearOrderScope,
    PoolMetadata,
    ConcreteTwoHopRoute,
    TwoHopGeometricEvaluator,
    load_evidence,
    enumerate_twohop_routes,
    rank_and_bound_routes,
    generate_bounded_request_plans,
    audit_executor_compatibility,
    assemble_census_verdicts
)
from tools.shadow.amm_math.tickmath import get_sqrt_ratio_at_tick


@pytest.fixture
def loaded_evidence():
    return load_evidence()


# -----------------------------------------------------------------------------
# 1. tokendirection
# -----------------------------------------------------------------------------
def test_tokendirection():
    """
    Verifies that swap direction (zero_for_one) is determined strictly by token0/token1
    order in the pool, and that token mismatch returns None.
    """
    pool_raw = {
        "venue": "uniswap_v3",
        "factory": "0x1f7d7550b1b028f7571e69a784071f0205fd2efa",
        "fee": 500,
        "is_v3": True,
        "hooks": None,
        "token0": "0x0bd7d308f8e1639fab988df18a8011f41eacad73", # WETH
        "token1": "0x5fc5360d0400a0fd4f2af552add042d716f1d168", # 5fc
        "usd_volume": 1000000.0
    }
    pool = PoolMetadata("0xpool123", pool_raw)

    # Selling token0 for token1 -> zero_for_one is True
    dir_0_to_1 = pool.determine_direction(pool_raw["token0"], pool_raw["token1"])
    assert dir_0_to_1 is True

    # Selling token1 for token0 -> zero_for_one is False
    dir_1_to_0 = pool.determine_direction(pool_raw["token1"], pool_raw["token0"])
    assert dir_1_to_0 is False

    # Selling an unrelated token -> returns None
    dir_unrelated = pool.determine_direction("0xdeadbeefdeadbeefdeadbeefdeadbeefdeadbeef", pool_raw["token1"])
    assert dir_unrelated is None


# -----------------------------------------------------------------------------
# 2. nativeexplicit
# -----------------------------------------------------------------------------
def test_nativeexplicit(loaded_evidence):
    """
    Verifies Order 2 native output (0x0) != WETH (0x0bd7...).
    When explicit_wrapper_proposal is True, Leg 2 trades into WETH and routes
    through local wrapper proposal (aeWETH.withdrawTo(trustedReactor, out.amount)).
    """
    order2 = NonceClearOrderScope(TARGET_HASH_2, loaded_evidence)
    assert order2.output_token == NATIVE_SENTINEL
    assert order2.output_token != WETH_ADDRESS
    assert order2.explicit_wrapper_proposal is True

    routes, stats = enumerate_twohop_routes(order2, loaded_evidence.get("watchlist", {}))
    assert len(routes) > 0
    assert stats["requires_native_unwrap"] is True

    # Every route must declare requires_native_unwrap == True
    for r in routes:
        assert r.requires_native_unwrap is True
        # Target token for leg 2 pool is WETH (0x0bd7...)
        leg2_tokens = {r.leg2_pool.token0.lower(), r.leg2_pool.token1.lower()}
        assert WETH_ADDRESS.lower() in leg2_tokens


# -----------------------------------------------------------------------------
# 3. feeunknown
# -----------------------------------------------------------------------------
def test_feeunknown():
    """
    Verifies that a pool with missing/unknown fee is marked UNKNOWN and never defaulted to 0.
    """
    pool_raw = {
        "venue": "uniswap_v3",
        "fee": None, # Missing fee
        "is_v3": True,
        "token0": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
        "token1": "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    }
    pool = PoolMetadata("0xpoolunknownfee", pool_raw)
    assert pool.fee is None

    # Dummy route
    r = ConcreteTwoHopRoute(
        route_id="test-fee-unknown",
        order_hash="0x0814b9dd",
        token_in=pool_raw["token0"],
        mid_token=pool_raw["token1"],
        token_out=pool_raw["token0"],
        leg1_pool=pool,
        leg2_pool=pool
    )
    # Mock states
    state = {"head_block": 100, "sqrt_price_x96": get_sqrt_ratio_at_tick(0), "liquidity": 10**18}
    order_mock = NonceClearOrderScope("0x0814b9dd")
    order_mock.head_block = 100
    order_mock.signed_input_amount = 1000

    res = TwoHopGeometricEvaluator.evaluate_route_geometry(r, order_mock, state, state)
    assert res["quote_status"] == "UNKNOWN"
    assert "FEE_UNKNOWN_CANNOT_DEFAULT_ZERO" in res["failure_reason"]


# -----------------------------------------------------------------------------
# 4. hookmissing
# -----------------------------------------------------------------------------
def test_hookmissing():
    """
    Verifies that V4 pools or pools with unverified hooks are classified as V4_UNKNOWN
    rather than standard V3.
    """
    pool_v4_raw = {
        "venue": "uniswap_v4",
        "fee": 1200,
        "is_v3": False,
        "hooks": "0x0000000000000000000000000000000000000000",
        "token0": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        "token1": "0xa30fa36db767ad9ed3f7a60fc79526fb4d56d344"
    }
    pool_v4 = PoolMetadata("0xv4pool", pool_v4_raw)
    assert pool_v4.source_class() == "V4_UNKNOWN"

    pool_v3_raw = {
        "venue": "uniswap_v3",
        "fee": 3000,
        "is_v3": True,
        "hooks": None,
        "token0": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        "token1": "0xa30fa36db767ad9ed3f7a60fc79526fb4d56d344"
    }
    pool_v3 = PoolMetadata("0xv3pool", pool_v3_raw)
    assert pool_v3.source_class() == "STANDARD_V3"


# -----------------------------------------------------------------------------
# 5. onelegmissing
# -----------------------------------------------------------------------------
def test_onelegmissing():
    """
    Verifies that when a token has no available Leg 1 or Leg 2 pools in the graph,
    cardinality is 0 and no invalid routes are fabricated.
    """
    order_mock = NonceClearOrderScope("0xdeadbeef")
    order_mock.input_token = "0xnonexistenttoken1"
    order_mock.output_token = "0xnonexistenttoken2"
    order_mock.intermediate_mid_token = "0xnonexistentmid"
    order_mock.explicit_wrapper_proposal = False

    empty_watchlist = {"pools": {}}
    routes, stats = enumerate_twohop_routes(order_mock, empty_watchlist)
    assert len(routes) == 0
    assert stats["leg1_candidates_count"] == 0
    assert stats["leg2_candidates_count"] == 0
    assert stats["total_cardinality"] == 0


# -----------------------------------------------------------------------------
# 6. MIDcontinuity
# -----------------------------------------------------------------------------
def test_MIDcontinuity():
    """
    Verifies that if Leg 1 output token does not strictly match Leg 2 input token,
    is_mid_continuous is False and evaluator rejects with TOKEN_CONTINUITY_VIOLATION_MID_MISMATCH.
    """
    p1 = PoolMetadata("0xp1", {
        "venue": "uniswap_v3", "fee": 500, "is_v3": True,
        "token0": "0xtokenA", "token1": "0xtokenB_mid"
    })
    p2 = PoolMetadata("0xp2", {
        "venue": "uniswap_v3", "fee": 500, "is_v3": True,
        "token0": "0xtokenC_different", "token1": "0xtokenD_out"
    })

    # Leg 1 outputs tokenB_mid, but Leg 2 inputs tokenC_different
    r = ConcreteTwoHopRoute(
        route_id="discontinuous-route",
        order_hash="0x0814b9dd",
        token_in="0xtokenA",
        mid_token="0xtokenB_mid",
        token_out="0xtokenD_out",
        leg1_pool=p1,
        leg2_pool=p2
    )

    assert r.is_mid_continuous is False

    order_mock = NonceClearOrderScope("0x0814b9dd")
    order_mock.head_block = 100
    order_mock.signed_input_amount = 1000

    res = TwoHopGeometricEvaluator.evaluate_route_geometry(r, order_mock)
    assert res["quote_status"] == "GEOMETRY_INVALID"
    assert res["failure_reason"] == "TOKEN_CONTINUITY_VIOLATION_MID_MISMATCH"


# -----------------------------------------------------------------------------
# 7. fixedhashwrong
# -----------------------------------------------------------------------------
def test_fixedhashwrong():
    """
    Verifies that head block hash / number mismatch between route state and order is caught and rejected.
    """
    p1 = PoolMetadata("0xp1", {
        "venue": "uniswap_v3", "fee": 500, "is_v3": True,
        "token0": "0xtokenA", "token1": "0xtokenB_mid"
    })
    p2 = PoolMetadata("0xp2", {
        "venue": "uniswap_v3", "fee": 500, "is_v3": True,
        "token0": "0xtokenB_mid", "token1": "0xtokenC_out"
    })
    r = ConcreteTwoHopRoute(
        route_id="mismatch-route",
        order_hash="0x0814b9dd",
        token_in="0xtokenA",
        mid_token="0xtokenB_mid",
        token_out="0xtokenC_out",
        leg1_pool=p1,
        leg2_pool=p2
    )

    order_mock = NonceClearOrderScope("0x0814b9dd")
    order_mock.head_block = 83224859 # Expected head
    order_mock.signed_input_amount = 1000

    # Provided state has a DIFFERENT head block
    wrong_state = {
        "head_block": 99999999, # Mismatch!
        "sqrt_price_x96": get_sqrt_ratio_at_tick(0),
        "liquidity": 10**18
    }

    res = TwoHopGeometricEvaluator.evaluate_route_geometry(r, order_mock, wrong_state, wrong_state)
    assert res["quote_status"] == "STATE_MISMATCH"
    assert res["failure_reason"] == "LEG1_HEAD_BLOCK_HASH_MISMATCH"


# -----------------------------------------------------------------------------
# 8. fullinputpartial
# -----------------------------------------------------------------------------
def test_fullinputpartial():
    """
    Verifies full input-output integer conservation:
    Leg 2 input amount MUST strictly derive from Leg 1 actual full quote output,
    NOT copied from baseInput.
    """
    p1 = PoolMetadata("0xp1", {
        "venue": "uniswap_v3", "fee": 3000, "is_v3": True,
        "token0": "0xtokenA", "token1": "0xtokenB_mid"
    })
    p2 = PoolMetadata("0xp2", {
        "venue": "uniswap_v3", "fee": 3000, "is_v3": True,
        "token0": "0xtokenB_mid", "token1": "0xtokenC_out"
    })
    r = ConcreteTwoHopRoute(
        route_id="test-conservation",
        order_hash="0x0814b9dd",
        token_in="0xtokenA",
        mid_token="0xtokenB_mid",
        token_out="0xtokenC_out",
        leg1_pool=p1,
        leg2_pool=p2
    )

    order_mock = NonceClearOrderScope("0x0814b9dd")
    order_mock.head_block = 83224859
    order_mock.signed_input_amount = 1_000_000_000
    order_mock.signed_min_output = 500_000_000

    state1 = {"head_block": 83224859, "sqrt_price_x96": get_sqrt_ratio_at_tick(0), "liquidity": 10**22}
    state2 = {"head_block": 83224859, "sqrt_price_x96": get_sqrt_ratio_at_tick(0), "liquidity": 10**22}

    res = TwoHopGeometricEvaluator.evaluate_route_geometry(r, order_mock, state1, state2)
    assert res["quote_status"] == "QUOTED_EXACT_INTEGER"
    # Verify second leg input matches Leg 1 output EXACTLY
    assert res["leg2_input_derived"] == res["leg1_output_mid"]
    # And verify Leg 2 input is NOT the base input (it decreased due to fee/spread)
    assert res["leg2_input_derived"] != order_mock.signed_input_amount


# -----------------------------------------------------------------------------
# 9. multicandidateallquoted
# -----------------------------------------------------------------------------
def test_multicandidateallquoted(loaded_evidence):
    """
    Verifies that multi-candidate routes for both orders are deterministically ranked
    and bounded:
    - Max 4 routes per order (total bounded <= 8 routes)
    - Max 16 unique pool getter sets total across both orders.
    """
    order1 = NonceClearOrderScope(TARGET_HASH_1, loaded_evidence)
    order2 = NonceClearOrderScope(TARGET_HASH_2, loaded_evidence)

    routes1, stats1 = enumerate_twohop_routes(order1, loaded_evidence.get("watchlist", {}))
    routes2, stats2 = enumerate_twohop_routes(order2, loaded_evidence.get("watchlist", {}))

    bounded1 = rank_and_bound_routes(routes1, max_routes=4)
    bounded2 = rank_and_bound_routes(routes2, max_routes=4)

    assert len(bounded1) <= 4
    assert len(bounded2) <= 4

    plans1 = generate_bounded_request_plans(order1, bounded1)
    plans2 = generate_bounded_request_plans(order2, bounded2)

    total_unique_pools = len(set(list(plans1["pool_getter_sets"].keys()) + list(plans2["pool_getter_sets"].keys())))
    assert total_unique_pools <= 16


# -----------------------------------------------------------------------------
# 10. rawnegative
# -----------------------------------------------------------------------------
def test_rawnegative(loaded_evidence):
    """
    Verifies that missing tick states at observed head yield status UNKNOWN
    and raw profit / net output as UNKNOWN, never negative or fabricated 0.
    """
    order1 = NonceClearOrderScope(TARGET_HASH_1, loaded_evidence)
    routes1, _ = enumerate_twohop_routes(order1, loaded_evidence.get("watchlist", {}))
    bounded1 = rank_and_bound_routes(routes1, max_routes=4)

    # When state is None (missing at observed head)
    res = TwoHopGeometricEvaluator.evaluate_route_geometry(bounded1[0], order1, leg1_state=None, leg2_state=None)

    assert res["quote_status"] == "UNKNOWN"
    assert res["failure_reason"] == "MISSING_TICK_STATE_AT_HEAD_BLOCK"
    assert res["raw_profit"] == "UNKNOWN"
    assert res["net_output_amount"] == "UNKNOWN"
    assert "DEGENERATE" in res["degradation_notice"]


# -----------------------------------------------------------------------------
# 11. missingbalancewithnonceclear
# -----------------------------------------------------------------------------
def test_missingbalancewithnonceclear(loaded_evidence):
    """
    Verifies that even if nonce is clear (nonce_used == False), if swapper balance
    is less than signed input, balance_ok is False and prerequisites_satisfied is False.
    """
    order_mock = NonceClearOrderScope(TARGET_HASH_1, loaded_evidence)
    # Manually mutate swapper balance to below input amount
    order_mock.runtime_data = dict(order_mock.runtime_data)
    order_mock.runtime_data["swapper_balance"] = str(order_mock.signed_input_amount - 1000)
    order_mock.runtime_data["nonce_used"] = False

    prereqs = order_mock.evaluate_prerequisites()
    assert prereqs["nonce_ok"] is True
    assert prereqs["balance_ok"] is False
    assert prereqs["balance_delta"] < 0
    assert prereqs["prerequisites_satisfied"] is False


# -----------------------------------------------------------------------------
# 12. executor_compatibility
# -----------------------------------------------------------------------------
def test_executor_compatibility(loaded_evidence):
    """
    Verifies ArbExecutorV1 lacks UniswapX callback selector (0x585da628)
    and prototype defines _executeOnewayAmms as abstract.
    """
    audit = audit_executor_compatibility(loaded_evidence)
    assert audit["arb_executor_v1_has_selector_0x585da628"] is False
    assert audit["prototype__executeOnewayAmms_is_abstract"] is True
    assert audit["executor_compatible"] is False


# -----------------------------------------------------------------------------
# 13. injected_supported_legs_integer_math_roundtrip
# -----------------------------------------------------------------------------
def test_injected_supported_legs_integer_math_roundtrip(loaded_evidence):
    """
    Verifies pure 9c integer AMM math evaluation with injected supported legs:
    - Zero floating point leakage (all ints)
    - Full input integer conservation (in2 == out1)
    - Deliverable output matches aeWETH 1:1 unwrap for native sentinel
    - Exact delta vs signed min output computed
    """
    order2 = NonceClearOrderScope(TARGET_HASH_2, loaded_evidence)
    routes2, _ = enumerate_twohop_routes(order2, loaded_evidence.get("watchlist", {}))
    bounded2 = rank_and_bound_routes(routes2, max_routes=1)
    route = bounded2[0]

    # Injected high-liquidity states at same head block
    state1 = {
        "head_block": order2.head_block,
        "sqrt_price_x96": get_sqrt_ratio_at_tick(0),
        "liquidity": 10**24
    }
    state2 = {
        "head_block": order2.head_block,
        "sqrt_price_x96": get_sqrt_ratio_at_tick(0),
        "liquidity": 10**24
    }

    eval_res = TwoHopGeometricEvaluator.evaluate_route_geometry(route, order2, state1, state2)

    assert eval_res["quote_status"] == "QUOTED_EXACT_INTEGER"
    assert isinstance(eval_res["leg1_input"], int)
    assert isinstance(eval_res["leg1_output_mid"], int)
    assert isinstance(eval_res["leg2_input_derived"], int)
    assert isinstance(eval_res["deliverable_output"], int)
    assert eval_res["leg2_input_derived"] == eval_res["leg1_output_mid"]
    assert eval_res["wrapper_settlement"] == "aeWETH_WITHDRAW_TO_REACTOR_1_TO_1"
    assert isinstance(eval_res["output_delta"], int)

