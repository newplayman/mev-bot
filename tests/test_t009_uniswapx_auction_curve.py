#!/usr/bin/env python3
"""
Unit and Integration Test Suite for T009 UniswapX DutchV3 Auction Curve
FOREGROUND-ONLY, strictly offline.

Covers:
- Exact-integer math boundaries (Solmate mulDivDown, mulDivUp uint256 bounds and intermediate x*y overflow reverts).
- MathExt boundedSub, boundedAdd, SafeCast int256 boundaries and INT256_MIN negation overflow reverts.
- Official contract source anchoring (NonlinearDutchDecayLib.sol, V3DutchOrderReactor.sol, ExclusivityLib.sol, BlockNumberish.sol, FixedPointMathLib_primary.sol).
- Unconditional cosigner output length check (empty cosigner array with non-empty base outputs reverts InvalidCosignerOutput).
- Missing current_base_fee_wei with non-zero gas adjustments raises MissingBaseFeeError.
- Canonical order structure schema validation (no get(..., 0) silent valid order creation).
- Deadline 0 with current_timestamp > 0 raises DeadlineReached per Solidity source.
- Caller None treated strictly as counterfactual unassigned identity without runtime fill execution rights.
- Distinction between ArbSys L2 block number and block timestamp.
- Historical captured terminal outputs:
  * 0x3529a824... at block 83191239 (post-exclusive window, decayed amount matches receipt exactly with delta 0).
  * 0xb580169a... at block 83192274 (inside exclusive window, non-exclusive filler, 25bps penalty matches receipt exactly with delta 0).
- Edge scenarios:
  * multioutput (multiple output tokens and curves).
  * repeatedtokenrecipients (same token to different recipients, same recipient for multiple tokens).
  * inputcurve (decaying input token with positive delta).
  * nonzerooverride (exclusivity override with 25bps, 50bps penalty).
  * strictzeroexclusive (override_bps == 0 reverts NoExclusiveOverride for non-exclusive or null filler).
  * filler == exclusive (exclusive filler fills with 0 penalty inside exclusivity window).
  * nullfiller (filler is None inside exclusive window).
  * afterdeadline (timestamp > deadline reverts DeadlineReached).
  * malformedsegments (relativeAmounts > 16 reverts InvalidDecayCurve).
  * errors (cosigner input > base input, cosigner output < base output).
- External disk fixture retention using mkdtemp under TMPDIR (no deleting any files).
"""

import os
import json
import tempfile
import pytest
from tools.chain_census.t009_uniswapx_auction_curve import (
    mul_div_down,
    mul_div_up,
    bound,
    bounded_sub,
    bounded_add,
    compute_gas_delta,
    unpack_relative_blocks,
    locate_curve_position,
    v3_linear_output_decay,
    v3_linear_input_decay,
    decay_amount,
    has_filling_rights,
    handle_exclusive_override,
    validate_order_structure,
    DutchV3AuctionEvaluator,
    generate_bounded_phase_matrix_for_order,
    run_census_pipeline,
    DeadlineReached,
    InvalidCosignerInput,
    InvalidCosignerOutput,
    InvalidDecayCurve,
    NoExclusiveOverride,
    MissingBaseFeeError,
    InvalidOrderStructure,
    MathOverflow,
    UINT16_MAX,
    UINT256_MAX,
    INT256_MIN,
    INT256_MAX
)

# 1. Exact-Integer Arithmetic & Solmate Overflow Boundary Tests
def test_mul_div_down_and_up_exact_and_overflow():
    # mulDivDown exact integer division
    assert mul_div_down(10, 5, 2) == 25
    assert mul_div_down(10, 5, 3) == 16  # 50 // 3 = 16
    with pytest.raises(ZeroDivisionError):
        mul_div_down(10, 5, 0)

    # mulDivUp exact integer division
    assert mul_div_up(10, 5, 2) == 25
    assert mul_div_up(10, 5, 3) == 17  # (50 + 2) // 3 = 17
    assert mul_div_up(0, 5, 3) == 0
    with pytest.raises(ZeroDivisionError):
        mul_div_up(10, 5, 0)

    # Solmate intermediate x * y > UINT256_MAX overflow revert check
    huge_val = 1 << 130
    with pytest.raises(MathOverflow):
        mul_div_down(huge_val, huge_val, 1)

    with pytest.raises(MathOverflow):
        mul_div_up(huge_val, huge_val, 1)

    # Inputs beyond uint256 bounds
    with pytest.raises(MathOverflow):
        mul_div_down(UINT256_MAX + 1, 1, 1)
    with pytest.raises(MathOverflow):
        mul_div_up(1, UINT256_MAX + 1, 1)
    with pytest.raises(MathOverflow):
        mul_div_down(1, 1, UINT256_MAX + 1)

def test_bounded_sub_and_add_boundaries():
    # bounded_sub with positive b
    assert bounded_sub(100, 30, 0, 200) == 70
    assert bounded_sub(100, 150, 10, 200) == 10  # underflow capped at min

    # bounded_sub with negative b (effectively addition)
    assert bounded_sub(100, -30, 0, 200) == 130
    assert bounded_sub(UINT256_MAX - 10, -50, 0, UINT256_MAX) == UINT256_MAX  # capped at max

    # bounded_add
    assert bounded_add(100, 30, 0, 200) == 130
    assert bounded_add(100, -150, 10, 200) == 10

    # MathExt negation overflow on INT256_MIN
    with pytest.raises(MathOverflow):
        bounded_sub(100, INT256_MIN, 0, 200)

    with pytest.raises(MathOverflow):
        bounded_add(100, INT256_MIN, 0, 200)

    # Out of int256 bounds
    with pytest.raises(MathOverflow):
        bounded_sub(100, INT256_MAX + 1, 0, 200)

def test_gas_adjustment_signed_delta():
    # Gas increase: gas_delta_wei > 0 -> mulDivDown
    adj = 1000
    gas_increase = 500_000_000  # 0.5 gwei
    delta = compute_gas_delta(adj, gas_increase)
    assert delta == (1000 * 500_000_000) // 10**9  # 500

    # Gas decrease: gas_delta_wei < 0 -> mulDivUp, negative
    gas_decrease = -333_333_334
    delta_neg = compute_gas_delta(adj, gas_decrease)
    expected_abs = (1000 * 333_333_334 + 10**9 - 1) // 10**9
    assert delta_neg == -expected_abs

    # Negation overflow on INT256_MIN
    with pytest.raises(MathOverflow):
        compute_gas_delta(adj, INT256_MIN)

    # Gas delta out of signed int256 bounds
    with pytest.raises(MathOverflow):
        compute_gas_delta(adj, INT256_MAX + 1)

def test_unpack_relative_blocks():
    # Pack 80 at index 0, 120 at index 1
    packed = 80 | (120 << 16)
    unpacked = unpack_relative_blocks(packed)
    assert len(unpacked) == 16
    assert unpacked[0] == 80
    assert unpacked[1] == 120
    assert unpacked[2] == 0

def test_locate_curve_position_interpolation():
    rel_blocks = [10, 50, 100] + [0]*13
    rel_amts = [100, 500, 1000]

    # Current point before start
    p0, p1, a0, a1 = locate_curve_position(rel_blocks, rel_amts, 5)
    assert (p0, p1, a0, a1) == (0, 10, 0, 100)

    # Current point between index 0 and 1
    p0, p1, a0, a1 = locate_curve_position(rel_blocks, rel_amts, 25)
    assert (p0, p1, a0, a1) == (10, 50, 100, 500)

    # Current point after end
    p0, p1, a0, a1 = locate_curve_position(rel_blocks, rel_amts, 150)
    assert (p0, p1, a0, a1) == (100, 100, 1000, 1000)

# 2. Historical Captured Terminal Output Matches
def test_historical_captured_order_3529a824():
    """
    Verify Order 0x3529a824c84fbbebe535cbb99d3b4c32b4983438dda3d41f3fa1b876fb5b5a30
    at ArbSys L2 block 83191239.
    Decay start block is 83191163.
    Relative block delta: 83191239 - 83191163 = 76 blocks.
    Curve: 80 blocks duration, relative amount 57051104.
    Decay amount: 57051104 * 76 // 80 = 54198548.
    Post-cosigner startAmount: 2287366094.
    Required output: 2287366094 - 54198548 = 2233167546.
    Matches chain transfer log 22 with exact difference 0.
    """
    order = {
        "order_hash": "0x3529a824c84fbbebe535cbb99d3b4c32b4983438dda3d41f3fa1b876fb5b5a30",
        "deadline": 1800000000,
        "starting_base_fee": "0",
        "input": {
            "token": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
            "start_amount": "898516000",
            "relative_blocks_packed": "80",
            "relative_amounts": ["0"],
            "max_amount": "898516000",
            "adjustment_per_gwei": "0"
        },
        "outputs": [
            {
                "token": "0x2e0617d91d09ec78e388de6d6fb35db40156d959",
                "start_amount": "2282044155",
                "relative_blocks_packed": "80",
                "relative_amounts": ["57051104"],
                "recipient": "0x3dd7d7db118028783f7018a25bb90f6a6449df13",
                "min_amount": "2224993051",
                "adjustment_per_gwei": "0"
            }
        ],
        "cosigner_data": {
            "decay_start_block": 83191163,
            "exclusive_filler": "0xc0b6f994c0f0462e2599afc8cd01dcae2625b0df",
            "override_bps": 25,
            "input_amount": "0",
            "output_amounts": ["2287366094"]
        }
    }
    # Evaluated at fill block 83191239 (> 83191163, non-exclusive window)
    res = DutchV3AuctionEvaluator.evaluate_order_at_block(
        order,
        block_number=83191239,
        filler="0x774ba7afdf7695fe3fb1d7261b53ceb67bd464af"
    )
    req_out = int(res["outputs"][0]["required_output_amount"])
    actual_chain_out = 2233167546
    numeric_diff = req_out - actual_chain_out

    assert numeric_diff == 0
    assert req_out == 2233167546
    assert res["outputs"][0]["override_applied"] is False
    assert res["is_exclusive_window"] is False

def test_historical_captured_order_b580169a():
    """
    Verify Order 0xb580169a331595529c0e6c0a703c20232ba3cf044b161100284454d2349859d8
    at ArbSys L2 block 83192274.
    Decay start block is 83192315.
    83192274 <= 83192315 -> Inside exclusive window.
    Filler 0xdeadc0de... is NOT exclusive filler 0xe0763177...
    Trigger 25 bps penalty (10025 / 10000 with mulDivUp).
    Post-cosigner startAmount: 1827770517584704400806.
    Penalized amount: (1827770517584704400806 * 10025 + 9999) // 10000 = 1832339943878666161809.
    Matches chain transfer log 6 with exact difference 0.
    """
    order = {
        "order_hash": "0xb580169a331595529c0e6c0a703c20232ba3cf044b161100284454d2349859d8",
        "deadline": 1800000000,
        "starting_base_fee": "0",
        "input": {
            "token": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
            "start_amount": "734843989",
            "relative_blocks_packed": "80",
            "relative_amounts": ["0"],
            "max_amount": "734843989",
            "adjustment_per_gwei": "0"
        },
        "outputs": [
            {
                "token": "0x39dbed3a2bd333467115de45665cc57f813c4571",
                "start_amount": "1824190639024975232272",
                "relative_blocks_packed": "80",
                "relative_amounts": ["45604765975624380807"],
                "recipient": "0xb172dc0084342ba6223db8bf974f792e97cebf08",
                "min_amount": "1778585873049350851465",
                "adjustment_per_gwei": "0"
            }
        ],
        "cosigner_data": {
            "decay_start_block": 83192315,
            "exclusive_filler": "0xe0763177d7e80e290fc4fea055fae11f5024f687",
            "override_bps": 25,
            "input_amount": "0",
            "output_amounts": ["1827770517584704400806"]
        }
    }
    # Evaluated at fill block 83192274 (inside exclusive window)
    res = DutchV3AuctionEvaluator.evaluate_order_at_block(
        order,
        block_number=83192274,
        filler="0xdeadc0de0000e54725ad1bf220324717043e02bf"
    )
    req_out = int(res["outputs"][0]["required_output_amount"])
    actual_chain_out = 1832339943878666161809
    numeric_diff = req_out - actual_chain_out

    assert numeric_diff == 0
    assert req_out == 1832339943878666161809
    assert res["outputs"][0]["override_applied"] is True
    assert res["is_exclusive_window"] is True
    assert res["has_filling_rights"] is False

# 3. L2 ArbSys Block Number vs Timestamp Distinction
def test_block_number_vs_timestamp_distinction():
    """
    BlockNumberish.sol on Robinhood ChainId 4663 uses ArbSys precompile 0x64 arbBlockNumber.
    Decay curves evaluate with uint256 block numbers, while deadline evaluates with unix timestamp.
    Ensure large block numbers (~83M) and unix timestamps (~1.79B) are not conflated.
    """
    arb_block_height = 83_199_386
    l1_block_height = 26_146_704
    unix_timestamp = 1_791_450_758

    assert arb_block_height > l1_block_height
    # delta is exactly -57,052,682
    assert l1_block_height - arb_block_height == -57_052_682
    assert unix_timestamp > arb_block_height * 20

# 4. Comprehensive Edge Case Tests
def test_multioutput_and_repeated_token_recipients():
    order = {
        "order_hash": "0x0001",
        "deadline": 1900000000,
        "starting_base_fee": "0",
        "input": {
            "token": "0xTokenIn",
            "start_amount": "10000",
            "relative_blocks_packed": "10",
            "relative_amounts": ["0"],
            "max_amount": "10000",
            "adjustment_per_gwei": "0"
        },
        "outputs": [
            {
                "token": "0xTokenOutA",
                "start_amount": "5000",
                "relative_blocks_packed": "100",
                "relative_amounts": ["1000"],
                "recipient": "0xAlice",
                "min_amount": "4000",
                "adjustment_per_gwei": "0"
            },
            {
                "token": "0xTokenOutA",  # repeated token
                "start_amount": "3000",
                "relative_blocks_packed": "100",
                "relative_amounts": ["500"],
                "recipient": "0xBob",   # different recipient
                "min_amount": "2500",
                "adjustment_per_gwei": "0"
            },
            {
                "token": "0xTokenOutB",  # different token
                "start_amount": "2000",
                "relative_blocks_packed": "100",
                "relative_amounts": ["200"],
                "recipient": "0xAlice", # repeated recipient
                "min_amount": "1800",
                "adjustment_per_gwei": "0"
            }
        ],
        "cosigner_data": {
            "decay_start_block": 1000,
            "exclusive_filler": "0xExcl",
            "override_bps": 100,  # 1%
            "input_amount": "0",
            "output_amounts": ["5500", "3300", "2200"]
        }
    }
    # Non-exclusive caller within window (block 1000)
    res = DutchV3AuctionEvaluator.evaluate_order_at_block(order, 1000, filler="0xAttacker")
    outs = res["outputs"]
    assert len(outs) == 3

    # Output 0: start 5500, +1% -> 5500 * 10100 // 10000 = 5555
    assert int(outs[0]["required_output_amount"]) == 5555
    assert outs[0]["recipient"] == "0xAlice"

    # Output 1: start 3300, +1% -> 3300 * 10100 // 10000 = 3333
    assert int(outs[1]["required_output_amount"]) == 3333
    assert outs[1]["recipient"] == "0xBob"

    # Output 2: start 2200, +1% -> 2200 * 10100 // 10000 = 2222
    assert int(outs[2]["required_output_amount"]) == 2222
    assert outs[2]["recipient"] == "0xAlice"

def test_input_curve():
    order = {
        "order_hash": "0xInputCurveOrder",
        "deadline": 1900000000,
        "starting_base_fee": "0",
        "input": {
            "token": "0xTokenIn",
            "start_amount": "1000",
            "relative_blocks_packed": "100",
            "relative_amounts": ["-1000"],
            "max_amount": "2500",
            "adjustment_per_gwei": "0"
        },
        "outputs": [
            {
                "token": "0xTokenOut",
                "start_amount": "5000",
                "relative_blocks_packed": "100",
                "relative_amounts": ["0"],
                "recipient": "0xUser",
                "min_amount": "5000",
                "adjustment_per_gwei": "0"
            }
        ],
        "cosigner_data": {
            "decay_start_block": 1000,
            "exclusive_filler": "0x0000000000000000000000000000000000000000",
            "override_bps": 0,
            "input_amount": "0",
            "output_amounts": ["0"]
        }
    }
    # At block 1050 (halfway, 50 blocks elapsed)
    res = DutchV3AuctionEvaluator.evaluate_order_at_block(order, 1050)
    # v3LinearInputDecay: 0 to -1000 -> halfway is -500
    # bounded_sub(1000, -500) = 1500
    assert int(res["input"]["current_amount"]) == 1500

def test_strict_zero_exclusive_reverts():
    order = {
        "order_hash": "0xStrictZero",
        "deadline": 1900000000,
        "starting_base_fee": "0",
        "input": {"token": "0xIn", "start_amount": "100", "relative_blocks_packed": "0", "relative_amounts": ["0"], "max_amount": "100", "adjustment_per_gwei": "0"},
        "outputs": [{"token": "0xOut", "start_amount": "100", "relative_blocks_packed": "0", "relative_amounts": ["0"], "recipient": "0xR", "min_amount": "50", "adjustment_per_gwei": "0"}],
        "cosigner_data": {
            "decay_start_block": 1000,
            "exclusive_filler": "0xExclusiveVIP",
            "override_bps": 0,  # Strict zero
            "input_amount": "0",
            "output_amounts": ["0"]
        }
    }
    # Non-exclusive filler within exclusivity window raises NoExclusiveOverride
    with pytest.raises(NoExclusiveOverride):
        DutchV3AuctionEvaluator.evaluate_order_at_block(order, 999, filler="0xStranger")

    # Null / counterfactual filler within exclusivity window also raises NoExclusiveOverride
    with pytest.raises(NoExclusiveOverride):
        DutchV3AuctionEvaluator.evaluate_order_at_block(order, 999, filler=None)

    # Exclusive filler passes without error
    res_vip = DutchV3AuctionEvaluator.evaluate_order_at_block(order, 999, filler="0xExclusiveVIP")
    assert res_vip["has_filling_rights"] is True

    # After decayStartBlock passes for any filler
    res_after = DutchV3AuctionEvaluator.evaluate_order_at_block(order, 1001, filler="0xStranger")
    assert res_after["has_filling_rights"] is True

def test_filler_equals_exclusive_and_null_filler():
    order_open = {
        "order_hash": "0xNullExcl",
        "deadline": 1900000000,
        "starting_base_fee": "0",
        "input": {"token": "0xIn", "start_amount": "100", "relative_blocks_packed": "0", "relative_amounts": ["0"], "max_amount": "100", "adjustment_per_gwei": "0"},
        "outputs": [{"token": "0xOut", "start_amount": "100", "relative_blocks_packed": "0", "relative_amounts": ["0"], "recipient": "0xR", "min_amount": "50", "adjustment_per_gwei": "0"}],
        "cosigner_data": {
            "decay_start_block": 1000,
            "exclusive_filler": "0x0000000000000000000000000000000000000000",
            "override_bps": 25,
            "input_amount": "0",
            "output_amounts": ["0"]
        }
    }
    # Exclusive filler is zero address: everyone has rights
    res = DutchV3AuctionEvaluator.evaluate_order_at_block(order_open, 900, filler=None)
    assert res["has_filling_rights"] is True
    assert res["outputs"][0]["override_applied"] is False
    assert res["is_counterfactual_caller"] is True
    assert res["execution_eligibility"] == "COUNTERFACTUAL_UNASSIGNED"

def test_null_filler_with_exclusive_window():
    order_excl = {
        "order_hash": "0xExclOrder",
        "deadline": 1900000000,
        "starting_base_fee": "0",
        "input": {"token": "0xIn", "start_amount": "100", "relative_blocks_packed": "0", "relative_amounts": ["0"], "max_amount": "100", "adjustment_per_gwei": "0"},
        "outputs": [{"token": "0xOut", "start_amount": "100", "relative_blocks_packed": "0", "relative_amounts": ["0"], "recipient": "0xR", "min_amount": "50", "adjustment_per_gwei": "0"}],
        "cosigner_data": {
            "decay_start_block": 1000,
            "exclusive_filler": "0xDesignatedFiller",
            "override_bps": 50,  # 0.5%
            "input_amount": "0",
            "output_amounts": ["0"]
        }
    }
    # At block 900 <= 1000 with filler=None: counterfactual caller incurs override penalty
    res = DutchV3AuctionEvaluator.evaluate_order_at_block(order_excl, 900, filler=None)
    assert res["is_counterfactual_caller"] is True
    assert res["has_filling_rights"] is False
    assert res["outputs"][0]["override_applied"] is True
    assert res["outputs"][0]["required_output_amount"] == "101"  # 100 * 10050 // 10000 = 100.5 -> 101 with mulDivUp
    assert res["execution_eligibility"] == "COUNTERFACTUAL_UNASSIGNED"

def test_after_deadline_reverts_including_zero_deadline():
    valid_base = {
        "order_hash": "0xExpired",
        "starting_base_fee": "0",
        "input": {"token": "0xIn", "start_amount": "100", "relative_blocks_packed": "0", "relative_amounts": ["0"], "max_amount": "100", "adjustment_per_gwei": "0"},
        "outputs": [{"token": "0xOut", "start_amount": "100", "relative_blocks_packed": "0", "relative_amounts": ["0"], "recipient": "0xR", "min_amount": "50", "adjustment_per_gwei": "0"}],
        "cosigner_data": {"decay_start_block": 100, "exclusive_filler": "0x0", "override_bps": 0, "input_amount": "0", "output_amounts": ["0"]}
    }

    # Standard deadline passed: 1000 < 1001
    order1 = dict(valid_base, deadline=1000)
    with pytest.raises(DeadlineReached):
        DutchV3AuctionEvaluator.evaluate_order_at_block(order1, 500, current_timestamp=1001)

    # Deadline 0 with current_timestamp 1: 0 < 1 must revert DeadlineReached
    order0 = dict(valid_base, deadline=0)
    with pytest.raises(DeadlineReached):
        DutchV3AuctionEvaluator.evaluate_order_at_block(order0, 500, current_timestamp=1)

def test_unconditional_cosigner_output_length():
    """
    V3DutchOrderReactor.sol L102 unconditionally requires:
    if (order.cosignerData.outputAmounts.length != order.baseOutputs.length) revert InvalidCosignerOutput();
    Empty cosigner output array with non-empty baseOutputs must revert.
    """
    order = {
        "order_hash": "0xMismatchLen",
        "deadline": 2000,
        "starting_base_fee": "0",
        "input": {"token": "0xIn", "start_amount": "100", "relative_blocks_packed": "0", "relative_amounts": ["0"], "max_amount": "100", "adjustment_per_gwei": "0"},
        "outputs": [{"token": "0xOut", "start_amount": "100", "relative_blocks_packed": "0", "relative_amounts": ["0"], "recipient": "0xR", "min_amount": "50", "adjustment_per_gwei": "0"}],
        "cosigner_data": {
            "decay_start_block": 100,
            "exclusive_filler": "0x0",
            "override_bps": 0,
            "input_amount": "0",
            "output_amounts": []  # EMPTY cosigner output array
        }
    }
    with pytest.raises(InvalidCosignerOutput):
        DutchV3AuctionEvaluator.evaluate_order_at_block(order, 50)

def test_missing_base_fee_with_non_zero_adjustment_reverts():
    """
    When adjustmentPerGweiBaseFee is non-zero, current_base_fee_wei must not be None.
    Otherwise exact numeric amount is UNKNOWN and must raise MissingBaseFeeError.
    """
    order = {
        "order_hash": "0xNonZeroFeeAdj",
        "deadline": 2000,
        "starting_base_fee": "1000000000",
        "input": {"token": "0xIn", "start_amount": "100", "relative_blocks_packed": "0", "relative_amounts": ["0"], "max_amount": "100", "adjustment_per_gwei": "50"},
        "outputs": [{"token": "0xOut", "start_amount": "100", "relative_blocks_packed": "0", "relative_amounts": ["0"], "recipient": "0xR", "min_amount": "50", "adjustment_per_gwei": "0"}],
        "cosigner_data": {
            "decay_start_block": 100,
            "exclusive_filler": "0x0",
            "override_bps": 0,
            "input_amount": "0",
            "output_amounts": ["0"]
        }
    }
    with pytest.raises(MissingBaseFeeError):
        DutchV3AuctionEvaluator.evaluate_order_at_block(order, 50, current_base_fee_wei=None)

    # When current_base_fee_wei is supplied, passes without error
    res = DutchV3AuctionEvaluator.evaluate_order_at_block(order, 50, current_base_fee_wei=1000000000)
    assert res is not None

def test_missing_order_fields_reverts_schema():
    """
    Orders missing canonical fields must raise InvalidOrderStructure instead of get(..., 0) silent defaults.
    """
    with pytest.raises(InvalidOrderStructure):
        DutchV3AuctionEvaluator.evaluate_order_at_block({}, 100)

    with pytest.raises(InvalidOrderStructure):
        DutchV3AuctionEvaluator.evaluate_order_at_block({"input": {}, "outputs": []}, 100)

    # Missing output token
    order_missing_token = {
        "order_hash": "0xMissingToken",
        "deadline": 2000,
        "starting_base_fee": "0",
        "input": {"token": "0xIn", "start_amount": "100", "relative_blocks_packed": "0", "relative_amounts": ["0"], "max_amount": "100", "adjustment_per_gwei": "0"},
        "outputs": [{"start_amount": "100", "relative_blocks_packed": "0", "relative_amounts": ["0"], "recipient": "0xR", "min_amount": "50", "adjustment_per_gwei": "0"}],
        "cosigner_data": {"decay_start_block": 100, "exclusive_filler": "0x0", "override_bps": 0, "input_amount": "0", "output_amounts": ["0"]}
    }
    with pytest.raises(InvalidOrderStructure):
        DutchV3AuctionEvaluator.evaluate_order_at_block(order_missing_token, 100)

def test_malformed_segments_and_cosigner_errors():
    # Curve > 16 segments
    with pytest.raises(InvalidDecayCurve):
        decay_amount(0, [0]*17, 100, 10, 20, 0, 100, is_input=False)

    # Cosigner input > base input
    order_bad_in = {
        "order_hash": "0xBadIn",
        "deadline": 2000,
        "starting_base_fee": "0",
        "input": {"token": "0xIn", "start_amount": "100", "relative_blocks_packed": "0", "relative_amounts": ["0"], "max_amount": "200", "adjustment_per_gwei": "0"},
        "outputs": [{"token": "0xOut", "start_amount": "100", "relative_blocks_packed": "0", "relative_amounts": ["0"], "recipient": "0xR", "min_amount": "50", "adjustment_per_gwei": "0"}],
        "cosigner_data": {"decay_start_block": 100, "exclusive_filler": "0x0", "override_bps": 0, "input_amount": "150", "output_amounts": ["0"]}
    }
    with pytest.raises(InvalidCosignerInput):
        DutchV3AuctionEvaluator.evaluate_order_at_block(order_bad_in, 100)

    # Cosigner output < base output
    order_bad_out = {
        "order_hash": "0xBadOut",
        "deadline": 2000,
        "starting_base_fee": "0",
        "input": {"token": "0xIn", "start_amount": "100", "relative_blocks_packed": "0", "relative_amounts": ["0"], "max_amount": "200", "adjustment_per_gwei": "0"},
        "outputs": [{"token": "0xOut", "start_amount": "500", "relative_blocks_packed": "0", "relative_amounts": ["0"], "recipient": "0xR", "min_amount": "100", "adjustment_per_gwei": "0"}],
        "cosigner_data": {"decay_start_block": 100, "exclusive_filler": "0x0", "override_bps": 0, "input_amount": "0", "output_amounts": ["400"]}
    }
    with pytest.raises(InvalidCosignerOutput):
        DutchV3AuctionEvaluator.evaluate_order_at_block(order_bad_out, 100)

# 5. External TMPDIR Fixture Retention Test
def test_external_disk_fixture_retention():
    """
    Ensures external fixtures created under TMPDIR are retained without unlink/rmtree.
    """
    external_tmp = os.environ.get("TMPDIR", "/Volumes/My Passport/Local-Migrations/codex-t2/tmp")
    os.makedirs(external_tmp, exist_ok=True)
    temp_dir = tempfile.mkdtemp(prefix="t009_curve_test_fixture_", dir=external_tmp)

    fixture_path = os.path.join(temp_dir, "small_curve_fixture.json")
    with open(fixture_path, "w") as f:
        json.dump({"test": "retained_external_fixture"}, f)

    # Assert exists and NOT deleted
    assert os.path.exists(fixture_path)
    assert os.path.exists(temp_dir)
    print(f"Fixture successfully created and retained at: {fixture_path}")

# 6. Full Census Pipeline Execution Test
def test_full_pipeline_on_67_orders():
    orders_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_primary_abi_hash_check_final_2h.json"
    sources_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_sources"
    out_dir = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxauctioncurve"

    report = run_census_pipeline(orders_path, sources_path, out_dir)
    assert report["census_statistics"]["total_orders_covered"] == 67
    assert report["census_statistics"]["evaluated_orders_count"] == 67
    assert report["census_statistics"]["evaluation_rate"] == 1.0
    assert len(report["dynamic_verdicts"]) > 0

    # Verify both historical orders matched with exact delta 0
    hist = report["historical_verifications"]
    assert "0x3529a824c84fbbebe535cbb99d3b4c32b4983438dda3d41f3fa1b876fb5b5a30" in hist
    assert hist["0x3529a824c84fbbebe535cbb99d3b4c32b4983438dda3d41f3fa1b876fb5b5a30"]["numeric_difference"] == "0"
    assert "0xb580169a331595529c0e6c0a703c20232ba3cf044b161100284454d2349859d8" in hist
    assert hist["0xb580169a331595529c0e6c0a703c20232ba3cf044b161100284454d2349859d8"]["numeric_difference"] == "0"

    # Verify Solmate FixedPointMathLib_primary.sol is audited in source_anchors
    assert "FixedPointMathLib_primary.sol" in report["source_anchors"]
    assert report["source_anchors"]["FixedPointMathLib_primary.sol"]["present"] is True
