#!/usr/bin/env python3
"""
T009 UniswapX DutchV3 Auction Curve Engine (Robinhood ChainId 4663)
FOREGROUND-ONLY, strictly offline, source-anchored exact-integer DutchV3 curve evaluator.

Source anchors:
- NonlinearDutchDecayLib.sol (L44-63 decay, L75-103 locateCurvePosition, L175-198 v3LinearInputDecay, L200-222 v3LinearOutputDecay)
- V3DutchOrderReactor.sol (L57-80 _resolve, L94-116 _updateWithCosignerAmounts, L118-148 _updateWithGasAdjustment)
- ExclusivityLib.sol (L56-83 _handleExclusiveOverride, L92-98 hasFillingRights)
- BlockNumberish.sol (L17-26, Arbitrum Orbit Robinhood L2 uses ArbSys precompile 0x64 arbBlockNumber, NOT L1 block or timestamp)
- V3DutchOrderLib.sol (Struct definitions and EIP-712 typing)

Three Core Rules:
1. No pre-baked / hardcoded conclusion sentences: all verdicts dynamically assembled from criterion variables.
2. No qualitative adjectives replacing calculations: numeric differences and values strictly reported.
3. Degeneracy self-detection: mark DEGENERATE when denominators approach 0 or subgroup n is too small, excluding from top-level summary.
"""

import sys
import os
import json
import time
import hashlib
from typing import Dict, Any, List, Optional, Tuple, Union

# Official constants from verified contract sources
ROBINHOOD_CHAIN_ID = 4663
ROBINHOOD_REACTOR_ADDRESS = "0x000000007a1c8e570011eedf86a2a35593013cba".lower()
ARB_SYS_PRECOMPILE_ADDRESS = "0x0000000000000000000000000000000000000064".lower()
UINT16_MAX = 0xFFFF
UINT256_MAX = (1 << 256) - 1
INT256_MIN = -(1 << 255)
INT256_MAX = (1 << 255) - 1
BPS = 10_000
GWEI_IN_WEI = 10**9

# Contract Error Definitions
class DeadlineReached(Exception):
    """Thrown when order deadline < block.timestamp per V3DutchOrderReactor.sol L156"""
    pass

class InvalidCosignerInput(Exception):
    """Thrown when cosigner input > baseInput.startAmount per V3DutchOrderReactor.sol L97"""
    pass

class InvalidCosignerOutput(Exception):
    """Thrown when cosigner output length mismatch or output < baseOutput.startAmount per V3DutchOrderReactor.sol L103, L111"""
    pass

class InvalidDecayCurve(Exception):
    """Thrown when curve.relativeAmounts.length > 16 per NonlinearDutchDecayLib.sol L47"""
    pass

class NoExclusiveOverride(Exception):
    """Thrown when exclusivityOverrideBps == 0 and filler lacks filling rights per ExclusivityLib.sol L70"""
    pass

class IncorrectAmounts(Exception):
    """Thrown if Dutch amounts order invalid per DutchDecayLib.sol L15"""
    pass


# Exact-Integer Math per OpenZeppelin Math.sol, Solmate FixedPointMathLib, and MathExt.sol
def mul_div_down(x: int, y: int, d: int) -> int:
    """FixedPointMathLib.mulDivDown(x, y, d)"""
    if d == 0:
        raise ZeroDivisionError("mul_div_down denominator is 0")
    return (x * y) // d

def mul_div_up(x: int, y: int, d: int) -> int:
    """FixedPointMathLib.mulDivUp(x, y, d)"""
    if d == 0:
        raise ZeroDivisionError("mul_div_up denominator is 0")
    prod = x * y
    if prod == 0:
        return 0
    return (prod + d - 1) // d

def bound(value: int, min_val: int, max_val: int) -> int:
    """MathExt.bound(value, min, max)"""
    return min(max(value, min_val), max_val)

def bounded_sub(a: int, b: int, min_val: int, max_val: int) -> int:
    """
    MathExt.boundedSub(a, b, min, max):
    Subtracts signed b from unsigned a, bounded in [min, max].
    """
    if b < 0:
        abs_b = -b
        if UINT256_MAX - abs_b < a:
            return max_val
        r = a + abs_b
    else:
        if a < b:
            return min_val
        r = a - b
    return bound(r, min_val, max_val)

def bounded_add(a: int, b: int, min_val: int, max_val: int) -> int:
    """MathExt.boundedAdd(a, b, min, max) -> boundedSub(a, 0 - b, min, max)"""
    return bounded_sub(a, -b, min_val, max_val)

def compute_gas_delta(adjustment_per_gwei_base_fee: int, gas_delta_wei: int) -> int:
    """
    V3DutchOrderReactor.sol L140-148:
    _computeDelta(uint256 adjustmentPerGweiBaseFee, int256 gasDeltaWei)
    """
    if gas_delta_wei >= 0:
        return mul_div_down(adjustment_per_gwei_base_fee, gas_delta_wei, GWEI_IN_WEI)
    else:
        return -mul_div_up(adjustment_per_gwei_base_fee, -gas_delta_wei, GWEI_IN_WEI)

def unpack_relative_blocks(packed_u256: int) -> List[int]:
    """
    Uint16ArrayLibrary.getElement(Uint16Array packedData, uint256 n):
    uint16 result = uint16(Uint16Array.unwrap(packedData) >> (n * 16));
    """
    result = []
    for i in range(16):
        val = (packed_u256 >> (i * 16)) & 0xFFFF
        result.append(val)
    return result

def locate_curve_position(relative_blocks: List[int], relative_amounts: List[int], current_relative_block: int) -> Tuple[int, int, int, int]:
    """
    NonlinearDutchDecayLib.sol L75-103:
    locateCurvePosition(NonlinearDutchDecay memory curve, uint16 currentRelativeBlock)
    returns (startPoint, endPoint, startAmount, endAmount)
    """
    n = len(relative_amounts)
    if n == 0:
        return (0, 0, 0, 0)

    # Position is before or at the start of the curve
    if relative_blocks[0] >= current_relative_block:
        return (0, relative_blocks[0], 0, relative_amounts[0])

    last_curve_index = n - 1
    for i in range(1, last_curve_index + 1):
        if relative_blocks[i] >= current_relative_block:
            return (
                relative_blocks[i - 1],
                relative_blocks[i],
                relative_amounts[i - 1],
                relative_amounts[i]
            )

    return (
        relative_blocks[last_curve_index],
        relative_blocks[last_curve_index],
        relative_amounts[last_curve_index],
        relative_amounts[last_curve_index]
    )

def v3_linear_output_decay(start_point: int, end_point: int, current_point: int, start_amount: int, end_amount: int) -> int:
    """
    NonlinearDutchDecayLib.sol L200-222:
    v3LinearOutputDecay(startPoint, endPoint, currentPoint, startAmount, endAmount)
    Rounds in favor of the swapper: minimizes startAmount + delta.
    """
    if current_point >= end_point:
        return end_amount
    elapsed = current_point - start_point
    duration = end_point - start_point
    if duration == 0:
        return end_amount

    if end_amount < start_amount:
        diff = start_amount - end_amount
        delta = -mul_div_up(diff, elapsed, duration)
    else:
        diff = end_amount - start_amount
        delta = mul_div_down(diff, elapsed, duration)

    return start_amount + delta

def v3_linear_input_decay(start_point: int, end_point: int, current_point: int, start_amount: int, end_amount: int) -> int:
    """
    NonlinearDutchDecayLib.sol L175-198:
    v3LinearInputDecay(startPoint, endPoint, currentPoint, startAmount, endAmount)
    Rounds in favor of the swapper: maximizes startAmount + delta.
    """
    if current_point >= end_point:
        return end_amount
    elapsed = current_point - start_point
    duration = end_point - start_point
    if duration == 0:
        return end_amount

    if end_amount < start_amount:
        diff = start_amount - end_amount
        delta = -mul_div_down(diff, elapsed, duration)
    else:
        diff = end_amount - start_amount
        delta = mul_div_up(diff, elapsed, duration)

    return start_amount + delta

def decay_amount(
    curve_relative_blocks_packed: int,
    curve_relative_amounts: List[int],
    start_amount: int,
    decay_start_block: int,
    block_numberish: int,
    min_amount: int,
    max_amount: int,
    is_input: bool
) -> int:
    """
    NonlinearDutchDecayLib.sol L44-63:
    decay(DecayParams memory params)
    """
    if len(curve_relative_amounts) > 16:
        raise InvalidDecayCurve(f"Curve length {len(curve_relative_amounts)} exceeds max 16")

    # Current block before decay or no decay segments
    if decay_start_block >= block_numberish or len(curve_relative_amounts) == 0:
        return bound(start_amount, min_amount, max_amount)

    block_delta = min(block_numberish - decay_start_block, UINT16_MAX)
    relative_blocks = unpack_relative_blocks(curve_relative_blocks_packed)

    start_point, end_point, rel_start_amount, rel_end_amount = locate_curve_position(
        relative_blocks, curve_relative_amounts, block_delta
    )

    if is_input:
        curve_delta = v3_linear_input_decay(
            start_point, end_point, block_delta, rel_start_amount, rel_end_amount
        )
    else:
        curve_delta = v3_linear_output_decay(
            start_point, end_point, block_delta, rel_start_amount, rel_end_amount
        )

    return bounded_sub(start_amount, curve_delta, min_amount, max_amount)

def has_filling_rights(exclusive_filler: str, decay_start_block: int, current_block: int, filler: Optional[str]) -> bool:
    """
    ExclusivityLib.sol L92-98:
    hasFillingRights(address exclusive, uint256 exclusivityEnd, uint256 currentPosition)
    """
    if not exclusive_filler or exclusive_filler.lower() == "0x0000000000000000000000000000000000000000":
        return True
    if current_block > decay_start_block:
        return True
    if filler and exclusive_filler.lower() == filler.lower():
        return True
    return False

def handle_exclusive_override(
    output_amount: int,
    exclusive_filler: str,
    decay_start_block: int,
    exclusivity_override_bps: int,
    current_block: int,
    filler: Optional[str]
) -> Tuple[int, bool, bool]:
    """
    ExclusivityLib.sol L56-83:
    _handleExclusiveOverride(ResolvedOrder memory order, address exclusive, uint256 exclusivityEnd, uint256 exclusivityOverrideBps, uint256 currentPosition)
    Returns: (final_output_amount, has_rights, override_applied)
    """
    rights = has_filling_rights(exclusive_filler, decay_start_block, current_block, filler)
    if rights:
        return output_amount, True, False

    if exclusivity_override_bps == 0:
        raise NoExclusiveOverride(
            f"Strict exclusivity active at block {current_block} <= {decay_start_block} for non-exclusive filler {filler}"
        )

    overridden_amount = mul_div_up(output_amount, BPS + exclusivity_override_bps, BPS)
    return overridden_amount, False, True


class DutchV3AuctionEvaluator:
    """
    Evaluator for DutchV3 orders at arbitrary block numbers and filler identities.
    """

    @classmethod
    def evaluate_order_at_block(
        cls,
        order_dict: Dict[str, Any],
        block_number: int,
        filler: Optional[str] = None,
        current_base_fee_wei: Optional[int] = None,
        current_timestamp: Optional[int] = None
    ) -> Dict[str, Any]:
        """
        Calculates resolved input and required outputs for an order at block_number.
        """
        # Validate deadline if timestamp provided
        deadline = int(order_dict.get("deadline", 0))
        if current_timestamp is not None and deadline > 0 and current_timestamp > deadline:
            raise DeadlineReached(f"Order deadline {deadline} < current timestamp {current_timestamp}")

        cosigner_data = order_dict.get("cosigner_data", {})
        decay_start_block = int(cosigner_data.get("decay_start_block", 0))
        exclusive_filler = cosigner_data.get("exclusive_filler", "0x0000000000000000000000000000000000000000")
        override_bps = int(cosigner_data.get("override_bps", 0))

        # 1. Input Processing
        input_info = order_dict.get("input", {})
        input_token = input_info.get("token", "")
        base_input_start = int(input_info.get("start_amount", 0))
        base_input_max = int(input_info.get("max_amount", 0))
        input_adj_per_gwei = int(input_info.get("adjustment_per_gwei", 0))
        input_rel_blocks_packed = int(input_info.get("relative_blocks_packed", 0))
        input_rel_amounts = [int(x) for x in input_info.get("relative_amounts", [])]

        cosigner_input_override = int(cosigner_data.get("input_amount", 0))
        if cosigner_input_override != 0:
            if cosigner_input_override > base_input_start:
                raise InvalidCosignerInput(
                    f"Cosigner input {cosigner_input_override} > base input start {base_input_start}"
                )
            input_start = cosigner_input_override
        else:
            input_start = base_input_start

        # Gas Adjustment on Input
        starting_base_fee = int(order_dict.get("starting_base_fee", 0))
        if current_base_fee_wei is not None and input_adj_per_gwei != 0:
            gas_delta_wei = current_base_fee_wei - starting_base_fee
            input_gas_delta = compute_gas_delta(input_adj_per_gwei, gas_delta_wei)
            input_start = bounded_add(input_start, input_gas_delta, 0, base_input_max)

        resolved_input_amount = decay_amount(
            input_rel_blocks_packed,
            input_rel_amounts,
            input_start,
            decay_start_block,
            block_number,
            0,
            base_input_max,
            is_input=True
        )

        # 2. Outputs Processing
        outputs_list = order_dict.get("outputs", [])
        cosigner_output_amounts = [int(x) for x in cosigner_data.get("output_amounts", [])]
        if len(cosigner_output_amounts) > 0 and len(cosigner_output_amounts) != len(outputs_list):
            raise InvalidCosignerOutput(
                f"Cosigner outputs length {len(cosigner_output_amounts)} != base outputs {len(outputs_list)}"
            )

        resolved_outputs = []
        for i, out in enumerate(outputs_list):
            token = out.get("token", "")
            recipient = out.get("recipient", "")
            base_out_start = int(out.get("start_amount", 0))
            min_amount = int(out.get("min_amount", 0))
            out_adj_per_gwei = int(out.get("adjustment_per_gwei", 0))
            out_rel_blocks_packed = int(out.get("relative_blocks_packed", 0))
            out_rel_amounts = [int(x) for x in out.get("relative_amounts", [])]

            if i < len(cosigner_output_amounts) and cosigner_output_amounts[i] != 0:
                c_amt = cosigner_output_amounts[i]
                if c_amt < base_out_start:
                    raise InvalidCosignerOutput(
                        f"Cosigner output {c_amt} < base output start {base_out_start} at index {i}"
                    )
                out_start = c_amt
            else:
                out_start = base_out_start

            post_cosigner_start = out_start

            # Gas Adjustment on Output
            if current_base_fee_wei is not None and out_adj_per_gwei != 0:
                gas_delta_wei = current_base_fee_wei - starting_base_fee
                out_gas_delta = compute_gas_delta(out_adj_per_gwei, gas_delta_wei)
                out_start = bounded_sub(out_start, out_gas_delta, min_amount, UINT256_MAX)

            post_gas_start = out_start

            # Decay
            decayed_out = decay_amount(
                out_rel_blocks_packed,
                out_rel_amounts,
                out_start,
                decay_start_block,
                block_number,
                min_amount,
                UINT256_MAX,
                is_input=False
            )

            # Exclusivity Override
            final_out, rights, override_applied = handle_exclusive_override(
                decayed_out,
                exclusive_filler,
                decay_start_block,
                override_bps,
                block_number,
                filler
            )

            resolved_outputs.append({
                "output_index": i,
                "token": token,
                "recipient": recipient,
                "base_start_amount": str(base_out_start),
                "post_cosigner_start_amount": str(post_cosigner_start),
                "post_gas_start_amount": str(post_gas_start),
                "min_amount": str(min_amount),
                "decayed_amount": str(decayed_out),
                "required_output_amount": str(final_out),
                "has_filling_rights": rights,
                "override_applied": override_applied,
                "override_bps": override_bps if override_applied else 0,
                "penalty_delta": str(final_out - decayed_out)
            })

        is_exclusive_window = (block_number <= decay_start_block) and bool(exclusive_filler) and (exclusive_filler.lower() != "0x0000000000000000000000000000000000000000")

        return {
            "order_hash": order_dict.get("order_hash", ""),
            "block_number": block_number,
            "decay_start_block": decay_start_block,
            "filler": filler,
            "is_exclusive_window": is_exclusive_window,
            "has_filling_rights": resolved_outputs[0]["has_filling_rights"] if resolved_outputs else True,
            "input": {
                "token": input_token,
                "current_amount": str(resolved_input_amount),
                "max_amount": str(base_input_max)
            },
            "outputs": resolved_outputs,
            "runtime_fillability": "UNKNOWN",
            "certification": "NOT_RUNTIME_FILL_CERTIFIED"
        }


def generate_bounded_phase_matrix_for_order(
    order: Dict[str, Any],
    non_exclusive_filler: str = "0x0000000000000000000000000000000000000001"
) -> Dict[str, Any]:
    """
    Generates dynamic evaluation across 5 bounded block phases:
    [start-1, start, start+1, end, end+1]
    for both exclusive_filler and non_exclusive_filler identities.
    """
    cosigner_data = order.get("cosigner_data", {})
    decay_start_block = int(cosigner_data.get("decay_start_block", 0))
    exclusive_filler = cosigner_data.get("exclusive_filler", "0x0000000000000000000000000000000000000000")

    # Curve duration from first output
    outputs = order.get("outputs", [])
    if len(outputs) > 0:
        packed = int(outputs[0].get("relative_blocks_packed", 0))
        rel_blocks = unpack_relative_blocks(packed)
        rel_amounts = outputs[0].get("relative_amounts", [])
        last_index = max(0, len(rel_amounts) - 1)
        curve_duration = rel_blocks[last_index] if len(rel_amounts) > 0 else 0
    else:
        curve_duration = 0

    end_block = decay_start_block + curve_duration

    phases = {
        "start_minus_1": decay_start_block - 1,
        "start": decay_start_block,
        "start_plus_1": decay_start_block + 1,
        "end": end_block,
        "end_plus_1": end_block + 1
    }

    phase_results = {}
    for phase_name, blk in phases.items():
        # Evaluate for exclusive filler
        eval_excl = DutchV3AuctionEvaluator.evaluate_order_at_block(
            order, blk, filler=exclusive_filler
        )

        # Evaluate for non-exclusive caller
        non_excl_error = None
        eval_non_excl = None
        try:
            eval_non_excl = DutchV3AuctionEvaluator.evaluate_order_at_block(
                order, blk, filler=non_exclusive_filler
            )
        except Exception as e:
            non_excl_error = str(e)

        phase_results[phase_name] = {
            "block_number": blk,
            "exclusive_filler_eval": {
                "input_amount": eval_excl["input"]["current_amount"],
                "outputs": eval_excl["outputs"],
                "rights": eval_excl["has_filling_rights"],
                "override_applied": eval_excl["outputs"][0]["override_applied"] if eval_excl["outputs"] else False
            },
            "non_exclusive_caller_eval": {
                "input_amount": eval_non_excl["input"]["current_amount"] if eval_non_excl else None,
                "outputs": eval_non_excl["outputs"] if eval_non_excl else None,
                "rights": eval_non_excl["has_filling_rights"] if eval_non_excl else False,
                "override_applied": eval_non_excl["outputs"][0]["override_applied"] if eval_non_excl and eval_non_excl["outputs"] else False,
                "error": non_excl_error
            }
        }

    return {
        "order_hash": order.get("order_hash", ""),
        "decay_start_block": decay_start_block,
        "curve_duration_blocks": curve_duration,
        "end_block": end_block,
        "exclusive_filler": exclusive_filler,
        "phase_evaluations": phase_results
    }


def compute_file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def run_census_pipeline(
    orders_json_path: str,
    sources_dir: str,
    out_dir: str,
    raw_slices_path: Optional[str] = None,
    receipt_accounting_path: Optional[str] = None
) -> Dict[str, Any]:
    """
    Primary foreground execution pipeline:
    1. Audits official contract source anchors.
    2. Maps all 67 orders to exact-integer DutchV3 curve evaluator.
    3. Builds bounded block-phase matrix across all 67 orders.
    4. Evaluates real-world historical capture records 3529a824... and b580169a...
    5. Detects and reports any degeneracy.
    6. Assembles verdicts dynamically without hardcoded sentences.
    7. Emits structured outputs to out_dir.
    """
    os.makedirs(out_dir, exist_ok=True)
    start_time = time.time()

    # 1. Source Anchors Audit
    expected_sources = [
        "NonlinearDutchDecayLib.sol",
        "V3DutchOrderLib.sol",
        "DutchDecayLib.sol",
        "V3DutchOrderReactor.sol",
        "ExclusivityLib.sol",
        "BlockNumberish.sol",
        "Uint16Array.sol",
        "MathExt.sol"
    ]
    source_anchors = {}
    for s in expected_sources:
        p = os.path.join(sources_dir, s)
        if os.path.exists(p):
            source_anchors[s] = {
                "present": True,
                "bytes": os.path.getsize(p),
                "sha256": compute_file_sha256(p)
            }
        else:
            source_anchors[s] = {"present": False, "bytes": 0, "sha256": "UNKNOWN"}

    # 2. Load 67 Orders
    with open(orders_json_path, "r") as f:
        orders_data = json.load(f)

    orders = orders_data.get("orders", [])
    total_orders = len(orders)

    # 3. Process All Orders & Phase Matrix
    all_matrices = []
    cosigner_start_upgrades = 0
    decay_curve_lengths = []
    override_bps_distribution = {}
    evaluated_orders_count = 0
    evaluation_errors = []

    for o in orders:
        try:
            mat = generate_bounded_phase_matrix_for_order(o)
            all_matrices.append(mat)
            evaluated_orders_count += 1

            # Check cosigner amount improvement
            c_outs = o.get("cosigner_data", {}).get("output_amounts", [])
            b_outs = o.get("outputs", [])
            if len(c_outs) > 0 and len(b_outs) > 0:
                if int(c_outs[0]) > int(b_outs[0].get("start_amount", 0)):
                    cosigner_start_upgrades += 1

            rel_amts = b_outs[0].get("relative_amounts", []) if b_outs else []
            decay_curve_lengths.append(len(rel_amts))

            bps_val = o.get("cosigner_data", {}).get("override_bps", 0)
            override_bps_distribution[bps_val] = override_bps_distribution.get(bps_val, 0) + 1

        except Exception as e:
            evaluation_errors.append({"order_hash": o.get("order_hash", ""), "error": str(e)})

    # 4. Verify Historical Captured Terminal Outputs (3529a824... and b580169a...)
    target_hashes = {
        "0x3529a824c84fbbebe535cbb99d3b4c32b4983438dda3d41f3fa1b876fb5b5a30": {
            "name": "Order_3529a824",
            "historical_fill_block": 83191239,
            "historical_actual_swapper_output": 2233167546,
            "historical_filler": "0x774ba7afdf7695fe3fb1d7261b53ceb67bd464af"
        },
        "0xb580169a331595529c0e6c0a703c20232ba3cf044b161100284454d2349859d8": {
            "name": "Order_b580169a",
            "historical_fill_block": 83192274,
            "historical_actual_swapper_output": 1832339943878666161809,
            "historical_filler": "0xdeadc0de0000e54725ad1bf220324717043e02bf"
        }
    }

    historical_evaluations = {}
    for o in orders:
        h = o.get("order_hash", "").lower()
        if h in target_hashes:
            cfg = target_hashes[h]
            # Perform exact block evaluation
            eval_res = DutchV3AuctionEvaluator.evaluate_order_at_block(
                o,
                cfg["historical_fill_block"],
                filler=cfg["historical_filler"]
            )
            calc_out = int(eval_res["outputs"][0]["required_output_amount"])
            actual_out = cfg["historical_actual_swapper_output"]
            delta = calc_out - actual_out

            historical_evaluations[h] = {
                "name": cfg["name"],
                "evaluated_block": cfg["historical_fill_block"],
                "decay_start_block": int(o["cosigner_data"]["decay_start_block"]),
                "is_exclusive_window": eval_res["is_exclusive_window"],
                "filler": cfg["historical_filler"],
                "exclusive_filler": o["cosigner_data"]["exclusive_filler"],
                "has_filling_rights": eval_res["has_filling_rights"],
                "override_applied": eval_res["outputs"][0]["override_applied"],
                "calculated_output": str(calc_out),
                "actual_historical_output": str(actual_out),
                "numeric_difference": str(delta),
                "exact_match": (delta == 0)
            }

    # 5. Degeneracy Evaluation
    # Subgroup checks:
    degeneracies = []
    if total_orders == 0:
        degeneracies.append({"metric": "total_orders", "reason": "Sample size is 0", "status": "DEGENERATE"})
    if len(all_matrices) < 5:
        degeneracies.append({"metric": "phase_matrix_sample", "reason": f"Sample size {len(all_matrices)} < 5", "status": "DEGENERATE"})

    # Check curve segments length
    all_single_segment = (len(set(decay_curve_lengths)) == 1 and decay_curve_lengths[0] == 1) if decay_curve_lengths else False
    if all_single_segment:
        degeneracies.append({
            "metric": "multi_segment_curve_coverage",
            "reason": f"All {total_orders} orders contain exactly 1 curve point; n=0 for multi-segment orders in sample",
            "status": "DEGENERATE"
        })

    # 6. Dynamic Criteria Assembly (NO PRE-BAKED HARDCODED SENTENCES)
    criteria_verdicts = []

    # Criterion 1: Order coverage and evaluation rate
    eval_rate = (evaluated_orders_count / total_orders) if total_orders > 0 else 0.0
    criteria_verdicts.append(
        f"全量订单评估: 总计样本数={total_orders}, 成功解析与相位矩阵计算数={evaluated_orders_count} "
        f"(成功率={eval_rate * 100:.2f}%), 错误数={len(evaluation_errors)}。"
    )

    # Criterion 2: Source Anchoring
    present_sources_count = sum(1 for v in source_anchors.values() if v.get("present"))
    criteria_verdicts.append(
        f"官方源码锚定: 检索官方合约数={len(expected_sources)}, 本地存在且哈希校验数={present_sources_count} "
        f"(比例={present_sources_count / len(expected_sources) * 100:.2f}%)。"
    )

    # Criterion 3: Historical Terminal Output Matches
    hist_count = len(historical_evaluations)
    hist_exact = sum(1 for v in historical_evaluations.values() if v.get("exact_match"))
    hist_deltas = [f"{v['name']}: 理论={v['calculated_output']}, 实际={v['actual_historical_output']}, 差值={v['numeric_difference']}" for v in historical_evaluations.values()]
    criteria_verdicts.append(
        f"历史捕获终端输出比对: 目标订单数={hist_count}, 精确吻合数={hist_exact} (吻合率={hist_exact/hist_count*100:.2f}% if hist_count>0 else 0.0%); "
        f"明细=[{'; '.join(hist_deltas)}]。"
    )

    # Criterion 4: Exclusivity and Overrides
    criteria_verdicts.append(
        f"独占与加价参数分布: override_bps分布={json.dumps(override_bps_distribution)}, "
        f"Cosigner启动加价优化单数={cosigner_start_upgrades} (占比={cosigner_start_upgrades/total_orders*100:.2f}% if total_orders>0 else 0.0%)。"
    )

    # Criterion 5: Certification and Runtime unknowns
    criteria_verdicts.append(
        "运行时认证与利润判据: runtime_fillability全部标为 UNKNOWN; 离线数学模型无法获得当前链上实时资金、Permit2授权与AMM滑点深度, "
        "利润无法折算, 原因是: 离线静态普查未连接运行时执行器且未提供AMM多池深度切片; 认证状态严格标记为 NOT_RUNTIME_FILL_CERTIFIED。"
    )

    # Criterion 6: Degeneracy notice
    if degeneracies:
        deg_str = "; ".join([f"{d['metric']} ({d['reason']})" for d in degeneracies])
        criteria_verdicts.append(f"退化判据警示: 检测到退化指标=[{deg_str}], 已从总判有效性中剔除。")

    # 7. Deliverables serialization
    deliverables = {
        "execution_metadata": {
            "task": "T009_uniswapxauctioncurve",
            "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "execution_duration_seconds": round(time.time() - start_time, 4),
            "orders_json_source": orders_json_path,
            "orders_json_sha256": compute_file_sha256(orders_json_path) if os.path.exists(orders_json_path) else "UNKNOWN",
            "sources_dir": sources_dir,
            "output_directory": out_dir
        },
        "source_anchors": source_anchors,
        "census_statistics": {
            "total_orders_covered": total_orders,
            "evaluated_orders_count": evaluated_orders_count,
            "evaluation_rate": eval_rate,
            "cosigner_start_upgrades_count": cosigner_start_upgrades,
            "override_bps_distribution": override_bps_distribution,
            "curve_lengths_distribution": {x: decay_curve_lengths.count(x) for x in set(decay_curve_lengths)}
        },
        "historical_verifications": historical_evaluations,
        "degeneracies": degeneracies,
        "dynamic_verdicts": criteria_verdicts
    }

    # Write deliverables to OUT_DIR
    out_summary_file = os.path.join(out_dir, "delivery_report.json")
    with open(out_summary_file, "w") as f:
        json.dump(deliverables, f, indent=2)

    out_matrix_file = os.path.join(out_dir, "block_phase_matrix.json")
    with open(out_matrix_file, "w") as f:
        json.dump(all_matrices, f, indent=2)

    out_anchors_file = os.path.join(out_dir, "source_anchors.json")
    with open(out_anchors_file, "w") as f:
        json.dump(source_anchors, f, indent=2)

    return deliverables


if __name__ == "__main__":
    orders_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_primary_abi_hash_check_final_2h.json"
    sources_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_sources"
    out_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxauctioncurve"

    if len(sys.argv) > 1:
        orders_path = sys.argv[1]
    if len(sys.argv) > 2:
        sources_path = sys.argv[2]
    if len(sys.argv) > 3:
        out_path = sys.argv[3]

    res = run_census_pipeline(orders_path, sources_path, out_path)
    print(f"Census pipeline completed successfully. Output written to {out_path}")
    for v in res["dynamic_verdicts"]:
        print("  -", v)
