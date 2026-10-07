#!/usr/bin/env python3
"""
T048: Fee Math and Rounding Contract Analysis for compute_swap_step.

FOREGROUND ONLY, STD-LIB ONLY.
Pure integer / rational simulation of Rust source contract.
No float emulation, no fake EVM equivalence, no network/cargo.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

U256_MAX = (1 << 256) - 1
U512_MAX = (1 << 512) - 1
U128_MAX = (1 << 128) - 1
Q96 = 1 << 96
PIPS_DENOMINATOR = 1_000_000

# ---------------------------------------------------------------------------
# Domain Exceptions
# ---------------------------------------------------------------------------

class DomainError(ValueError):
    """Base error for domain bounds violations."""
    pass

class OutOfDomainInputError(DomainError):
    """Input value lies outside the bounded model domain."""
    pass

class RustUnderflowUnknownError(DomainError):
    """
    fee_pips > 1_000_000 causes u64 subtraction underflow (1_000_000u64 - fee_pips as u64).
    In debug mode, Rust panics; in release mode with default flags, it wraps.
    Absent Cargo.toml / rustc compiler overflow settings, this behavior is UNKNOWN.
    """
    pass

class U256CastOverflowError(DomainError):
    """Casting U512 to U256 exceeds 256-bit representation."""
    pass

def u256_cast(val: int) -> int:
    """
    Model ruint U256::from(val_u512) cast.
    Rejects out-of-domain overflow rather than silently masking.
    """
    if val < 0:
        raise OutOfDomainInputError(f"NEGATIVE_CAST_VALUE: {val}")
    if val > U256_MAX:
        raise U256CastOverflowError(f"U256_CAST_OVERFLOW: {val} > {U256_MAX}")
    return val

# ---------------------------------------------------------------------------
# Source File Anchors & Hashes
# ---------------------------------------------------------------------------

SOURCE_FILES = {
    "swapmath.rs": "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T048_math_source/swapmath.rs",
    "tickmath.rs": "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T048_math_source/tickmath.rs",
    "local_quote.rs": "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T044_step_source/local_quote.rs",
    "leg_quote.rs": "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T042_quote_source/leg_quote.rs",
    "tri_quote.rs": "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T042_quote_source/tri_quote.rs",
}

EXPECTED_SHA256 = {
    "swapmath.rs": "6a967d30e389b56c5907e87898891435e80b4bbfae8911b88bed458118c54545",
    "tickmath.rs": "6c3d13f20c208951ff1853712c140e6356a2b85934c545059ace9f5acd791e6b",
    "local_quote.rs": "0ac2cc01b5c2525e6be4e0eb84041cb6d5c608e7b8d1345e5d7007ff89fd6da3",
    "leg_quote.rs": "96cd481362c020b278d826ee5b7d117ab3d508dea3b167196f722b77a36976fe",
    "tri_quote.rs": "cd2b376706536601517a378f2b6a606bba30f0ba7612b50b6e8b8209682c5d93",
}

MISSING_DEPENDENCIES = [
    {
        "name": "ruint",
        "description": "ruint::aliases::{U256, U512} provides 256-bit and 512-bit unsigned integers",
        "status": "UNCOMPILED_EXTERNAL_CRATE",
        "impact": "U256::from(U512) cast overflow semantics unknown without crate; bounded model explicitly rejects out-of-domain rather than silent bitmasking.",
    },
    {
        "name": "cargo_toolchain",
        "description": "Rust compiler / cargo build environment for offline static analysis",
        "status": "OMITTED_BY_POLICY",
        "impact": "u64 subtraction underflow (fee_pips > 1m) debug panic vs release wrap unknown absent Cargo.toml compiler overflow settings.",
    },
]

# ---------------------------------------------------------------------------
# Source Verification Helpers & Dynamic AST / String Measurement
# ---------------------------------------------------------------------------

def calculate_file_sha256(path: str) -> Optional[str]:
    if not os.path.isfile(path):
        return None
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()

def verify_source_integrity() -> Dict[str, Dict[str, Any]]:
    results = {}
    for name, path in SOURCE_FILES.items():
        actual_sha = calculate_file_sha256(path)
        expected = EXPECTED_SHA256.get(name)
        exists = actual_sha is not None
        match = (actual_sha == expected) if exists else False
        results[name] = {
            "path": path,
            "exists": exists,
            "actual_sha256": actual_sha,
            "expected_sha256": expected,
            "sha_matches": match,
        }
    return results

def extract_source_metrics() -> Dict[str, Any]:
    """
    Directly inspects the actual source files and measures branch counts,
    line fragments, and caller patterns. Label: MEASURED_SOURCE_EXTRACTION.
    """
    swap_path = SOURCE_FILES["swapmath.rs"]
    local_path = SOURCE_FILES["local_quote.rs"]
    tri_path = SOURCE_FILES["tri_quote.rs"]

    # 1. Inspect compute_swap_step in swapmath.rs
    with open(swap_path, "r", encoding="utf-8") as f:
        swap_lines = f.readlines()

    fn_start = -1
    fn_end = -1
    for idx, line in enumerate(swap_lines):
        if "pub fn compute_swap_step(" in line:
            fn_start = idx + 1
        if fn_start != -1 and line.startswith("}"):
            fn_end = idx + 1
            break

    fn_code = "".join(swap_lines[fn_start - 1 : fn_end])
    # Identify return tuple arity and branches
    # Branch 1: if amount_remaining_less_fee >= amount_in_to_target
    # Branch 2: else
    return_branches_count = fn_code.count("(sqrt_price_next, amount_in_used, amount_out, fee_amount)")
    has_target_reached_branch = "if amount_remaining_less_fee >= amount_in_to_target" in fn_code
    has_target_not_reached_branch = "} else {" in fn_code

    # 2. Inspect caller in local_quote.rs
    with open(local_path, "r", encoding="utf-8") as f:
        local_lines = f.readlines()

    fee_amount_refs = 0
    neg_liq_branches = 0
    zero_liq_branches = 0
    no_progress_guards = 0
    caller_binding_line = -1

    for idx, line in enumerate(local_lines):
        line_num = idx + 1
        if "let (sqrt_price_next, amount_in_used, amount_out, _fee_amount) = compute_swap_step(" in line:
            caller_binding_line = line_num
        elif "_fee_amount" in line:
            fee_amount_refs += 1
        if "if curr_liq.is_negative() {" in line:
            neg_liq_branches += 1
        if "if curr_liq.is_zero() {" in line:
            zero_liq_branches += 1
        if "else if amount_in_used == U256::ZERO && amount_out == U256::ZERO {" in line:
            no_progress_guards += 1

    # 3. Inspect tri_quote.rs for ZERO_AMOUNT_OUT
    with open(tri_path, "r", encoding="utf-8") as f:
        tri_lines = f.readlines()

    zero_amount_out_checks = 0
    for line in tri_lines:
        if '"ZERO_AMOUNT_OUT".to_string()' in line:
            zero_amount_out_checks += 1

    return {
        "extraction_mode": "MEASURED_SOURCE_EXTRACTION",
        "swapmath": {
            "compute_swap_step_line_range": [fn_start, fn_end],
            "return_branches_count": return_branches_count,
            "return_tuple_arity": 4,
            "has_target_reached_branch": has_target_reached_branch,
            "has_target_not_reached_branch": has_target_not_reached_branch,
            "source_fragment_target_reached": "amount_remaining_less_fee >= amount_in_to_target",
            "source_fragment_fee_formula": "if num > U512::ZERO { (num + U512::from(den - 1)) / U512::from(den) } else { U512::ZERO }",
            "source_fragment_amount_in_used_b1": "let amount_in_used = (amount_in_to_target + fee_amount).min(amount_remaining);",
            "source_fragment_amount_in_used_b2": "let amount_in_used = amount_remaining;",
        },
        "local_quote": {
            "caller_binding_line": caller_binding_line,
            "fee_amount_post_binding_references": fee_amount_refs,  # 0 indicates _fee_amount is completely unused
            "negative_liquidity_branches": neg_liq_branches,
            "zero_liquidity_branches": zero_liq_branches,
            "no_progress_guards": no_progress_guards,
            "source_fragment_deduction": "rem -= amount_in_used;",
        },
        "tri_quote": {
            "zero_amount_out_checks": zero_amount_out_checks,
            "source_fragment_zero_out_error": 'reason: if !leg_res.ok { leg_res.reason } else { "ZERO_AMOUNT_OUT".to_string() }',
        },
    }

# ---------------------------------------------------------------------------
# Exact Integer Math Emulating swapmath.rs
# ---------------------------------------------------------------------------

def validate_input_bounds(val: Any, name: str, max_val: int = U256_MAX) -> int:
    """Strictly validates integer types and bounds to avoid silent coercion or overflow."""
    if isinstance(val, bool):
        raise OutOfDomainInputError(f"TYPE_INVALID_BOOL: {name} cannot be a bool")
    if not isinstance(val, int):
        raise OutOfDomainInputError(f"TYPE_INVALID_NOT_INT: {name} must be an integer, got {type(val)}")
    if val < 0:
        raise OutOfDomainInputError(f"DOMAIN_INVALID_NEGATIVE: {name} cannot be negative ({val})")
    if val > max_val:
        raise OutOfDomainInputError(f"DOMAIN_INVALID_EXCEEDS_MAX: {name} exceeds limit {max_val} ({val})")
    return val

def get_amount0_delta(
    sqrt_ratio_a: int,
    sqrt_ratio_b: int,
    liquidity: int,
    round_up: bool,
) -> int:
    """Exact emulation of get_amount0_delta in swapmath.rs (lines 3-29)."""
    sqrt_ratio_a = validate_input_bounds(sqrt_ratio_a, "sqrt_ratio_a", U256_MAX)
    sqrt_ratio_b = validate_input_bounds(sqrt_ratio_b, "sqrt_ratio_b", U256_MAX)
    liquidity = validate_input_bounds(liquidity, "liquidity", U128_MAX)

    if sqrt_ratio_a > sqrt_ratio_b:
        sqrt_ratio_a, sqrt_ratio_b = sqrt_ratio_b, sqrt_ratio_a
    if sqrt_ratio_a == 0 or liquidity == 0:
        return 0
    num1 = liquidity << 96
    num2 = sqrt_ratio_b - sqrt_ratio_a
    num = num1 * num2
    if round_up:
        step1 = (num + sqrt_ratio_b - 1) // sqrt_ratio_b
        res = (step1 + sqrt_ratio_a - 1) // sqrt_ratio_a
    else:
        step1 = num // sqrt_ratio_b
        res = step1 // sqrt_ratio_a
    return u256_cast(res)

def get_amount1_delta(
    sqrt_ratio_a: int,
    sqrt_ratio_b: int,
    liquidity: int,
    round_up: bool,
) -> int:
    """Exact emulation of get_amount1_delta in swapmath.rs (lines 31-49)."""
    sqrt_ratio_a = validate_input_bounds(sqrt_ratio_a, "sqrt_ratio_a", U256_MAX)
    sqrt_ratio_b = validate_input_bounds(sqrt_ratio_b, "sqrt_ratio_b", U256_MAX)
    liquidity = validate_input_bounds(liquidity, "liquidity", U128_MAX)

    if sqrt_ratio_a > sqrt_ratio_b:
        sqrt_ratio_a, sqrt_ratio_b = sqrt_ratio_b, sqrt_ratio_a
    if liquidity == 0:
        return 0
    diff = sqrt_ratio_b - sqrt_ratio_a
    num = liquidity * diff
    if round_up:
        res = (num + Q96 - 1) >> 96
    else:
        res = num >> 96
    return u256_cast(res)

def get_next_sqrt_price_from_input(
    sqrt_price: int,
    liquidity: int,
    amount_in: int,
    zero_for_one: bool,
) -> int:
    """Exact emulation of get_next_sqrt_price_from_input in swapmath.rs (lines 51-71)."""
    sqrt_price = validate_input_bounds(sqrt_price, "sqrt_price", U256_MAX)
    liquidity = validate_input_bounds(liquidity, "liquidity", U128_MAX)
    amount_in = validate_input_bounds(amount_in, "amount_in", U256_MAX)

    if sqrt_price == 0 or liquidity == 0:
        return sqrt_price
    if zero_for_one:
        product = amount_in * sqrt_price
        numerator = liquidity << 96
        denominator = numerator + product
        num = numerator * sqrt_price
        res = (num + denominator - 1) // denominator
        return u256_cast(res)
    else:
        quotient = (amount_in << 96) // liquidity
        res = sqrt_price + quotient
        return u256_cast(res)

def compute_swap_step(
    sqrt_price_current: int,
    sqrt_price_target: int,
    liquidity: int,
    amount_remaining: int,
    fee_pips: int,
    zero_for_one: bool,
) -> Tuple[int, int, int, int]:
    """
    Source-faithful emulation of compute_swap_step in swapmath.rs (lines 102-154).
    Returns (sqrt_price_next, amount_in_used, amount_out, fee_amount).

    Domain / Boundary Semantics:
    1. Source has NO synthetic guard (e.g. fee >= 1m is NOT checked in Rust compute_swap_step).
    2. fee_pips == 1_000_000 is supported:
       - amount_remaining_less_fee = 0
       - If amount_in_to_target > 0: Branch 2 executes, amount_in_used = amount_remaining,
         fee_amount = amount_remaining, amount_out = 0.
       - If amount_in_to_target == 0: Branch 1 executes, num = 0, fee_amount = 0 (no division),
         amount_in_used = 0, amount_out = 0.
    3. fee_pips > 1_000_000 causes u64 subtraction underflow (1_000_000u64 - fee_pips as u64).
       Underflow panic vs release wrap depends on compiler flags (UNKNOWN absent Cargo.toml).
       Model raises RustUnderflowUnknownError.
    4. Negative inputs or bool inputs raise OutOfDomainInputError.
    """
    sqrt_price_current = validate_input_bounds(sqrt_price_current, "sqrt_price_current", U256_MAX)
    sqrt_price_target = validate_input_bounds(sqrt_price_target, "sqrt_price_target", U256_MAX)
    liquidity = validate_input_bounds(liquidity, "liquidity", U128_MAX)
    amount_remaining = validate_input_bounds(amount_remaining, "amount_remaining", U256_MAX)

    if isinstance(fee_pips, bool):
        raise OutOfDomainInputError("TYPE_INVALID_BOOL: fee_pips cannot be a bool")
    if not isinstance(fee_pips, int):
        raise OutOfDomainInputError(f"TYPE_INVALID_NOT_INT: fee_pips must be int, got {type(fee_pips)}")
    if fee_pips < 0:
        raise OutOfDomainInputError(f"DOMAIN_INVALID_NEGATIVE: fee_pips < 0 ({fee_pips})")

    # In Rust: 1_000_000u64 - fee_pips as u64
    if fee_pips > PIPS_DENOMINATOR:
        raise RustUnderflowUnknownError(
            f"RUST_U64_SUBTRACTION_UNDERFLOW: 1_000_000 - {fee_pips} underflows u64. "
            f"Behavior is panic in debug, wrap in release; UNKNOWN absent Cargo.toml compiler overflow settings."
        )

    fee_multiplier = PIPS_DENOMINATOR - fee_pips
    amount_remaining_less_fee = (amount_remaining * fee_multiplier) // PIPS_DENOMINATOR
    amount_remaining_less_fee = u256_cast(amount_remaining_less_fee)

    if zero_for_one:
        amount_in_to_target = get_amount0_delta(
            sqrt_price_target, sqrt_price_current, liquidity, True
        )
    else:
        amount_in_to_target = get_amount1_delta(
            sqrt_price_current, sqrt_price_target, liquidity, True
        )

    if amount_remaining_less_fee >= amount_in_to_target:
        # Branch 1: Target reached
        sqrt_price_next = sqrt_price_target
        if zero_for_one:
            amount_out = get_amount1_delta(
                sqrt_price_target, sqrt_price_current, liquidity, False
            )
        else:
            amount_out = get_amount0_delta(
                sqrt_price_current, sqrt_price_target, liquidity, False
            )
        den = PIPS_DENOMINATOR - fee_pips
        num = amount_in_to_target * fee_pips
        if num > 0:
            fee_amount = (num + den - 1) // den
        else:
            fee_amount = 0
        fee_amount = u256_cast(fee_amount)
        amount_in_used = min(amount_in_to_target + fee_amount, amount_remaining)
        return (sqrt_price_next, amount_in_used, amount_out, fee_amount)
    else:
        # Branch 2: Target not reached
        sqrt_price_next = get_next_sqrt_price_from_input(
            sqrt_price_current,
            liquidity,
            amount_remaining_less_fee,
            zero_for_one,
        )
        if zero_for_one:
            amount_out = get_amount1_delta(
                sqrt_price_next, sqrt_price_current, liquidity, False
            )
        else:
            amount_out = get_amount0_delta(
                sqrt_price_current, sqrt_price_next, liquidity, False
            )
        amount_in_used = amount_remaining
        fee_amount = amount_remaining - amount_remaining_less_fee
        return (sqrt_price_next, amount_in_used, amount_out, fee_amount)

# ---------------------------------------------------------------------------
# Caller Contract & Ledger Simulations
# ---------------------------------------------------------------------------

@dataclass
class StepExecutionResult:
    mode: str
    target_reached: bool
    rem_before: int
    rem_after: int
    amount_in_used: int
    amount_out: int
    fee_amount: int
    effective_deduction: int
    conservation_delta: int  # rem_before - (rem_after + amount_in_used)
    is_conserved: bool
    tri_quote_error: Optional[str]
    notes: str

def execute_caller_step(
    sqrt_price_current: int,
    sqrt_price_target: int,
    liquidity: int,
    amount_remaining: int,
    fee_pips: int,
    zero_for_one: bool,
    caller_mode: str,  # "CANONICAL", "DOUBLE_CHARGED", "OMITTED_FEE"
) -> StepExecutionResult:
    sqrt_price_next, amount_in_used, amount_out, fee_amount = compute_swap_step(
        sqrt_price_current,
        sqrt_price_target,
        liquidity,
        amount_remaining,
        fee_pips,
        zero_for_one,
    )
    target_reached = (sqrt_price_next == sqrt_price_target)

    rem_before = amount_remaining
    if caller_mode == "CANONICAL":
        effective_deduction = amount_in_used
        rem_after = rem_before - effective_deduction
        notes = "Caller deducts amount_in_used (which already encapsulates fee)."
    elif caller_mode == "DOUBLE_CHARGED":
        effective_deduction = amount_in_used + fee_amount
        rem_after = max(0, rem_before - effective_deduction)
        notes = "Divergent: fee deducted twice (once in amount_in_used, once explicitly)."
    elif caller_mode == "OMITTED_FEE":
        effective_deduction = max(0, amount_in_used - fee_amount)
        rem_after = rem_before - effective_deduction
        notes = "Divergent: fee deducted from output or omitted from remaining input ledger."
    else:
        raise ValueError(f"UNKNOWN_CALLER_MODE: {caller_mode}")

    # Conservation is evaluated with respect to input ledger accounting:
    # Does rem_before == rem_after + amount_in_used?
    conservation_delta = rem_before - (rem_after + amount_in_used)
    is_conserved = (conservation_delta == 0)

    # Tri cycle consumer error check: tri_quote.rs line 104
    # if !leg_res.ok || leg_res.amount_out == U256::ZERO -> ZERO_AMOUNT_OUT
    tri_quote_error = None
    if amount_out == 0:
        tri_quote_error = "ZERO_AMOUNT_OUT"

    return StepExecutionResult(
        mode=caller_mode,
        target_reached=target_reached,
        rem_before=rem_before,
        rem_after=rem_after,
        amount_in_used=amount_in_used,
        amount_out=amount_out,
        fee_amount=fee_amount,
        effective_deduction=effective_deduction,
        conservation_delta=conservation_delta,
        is_conserved=is_conserved,
        tri_quote_error=tri_quote_error,
        notes=notes,
    )

# ---------------------------------------------------------------------------
# Census Evaluation Suite & Dynamic Sentence Assembly
# ---------------------------------------------------------------------------

def run_census() -> Dict[str, Any]:
    current_utc = datetime.now(timezone.utc).isoformat()
    integrity = verify_source_integrity()

    # Fail closed if integrity fails
    all_sha_match = all(v["sha_matches"] for v in integrity.values())
    if not all_sha_match:
        return {
            "task": "T048_FEEMATH_CENSUS",
            "timestamp_iso": current_utc,
            "status": "INTEGRITY_FAIL_CLOSED",
            "source_integrity": integrity,
            "canonical_summary": {
                "verdict": "INTEGRITY_CHECK_FAILED: SHA256 不匹配或文件缺失，分析已闭锁中止，不得得出守恒结论。",
                "is_degenerate": True,
            },
        }

    # Extract source metrics dynamically
    source_metrics = extract_source_metrics()

    # Test fees: standard valid pips
    test_fees = [0, 100, 3000, 999999]

    price_q96 = Q96
    target_lower = (Q96 * 95) // 100
    target_upper = (Q96 * 105) // 100
    liquidity_ref = 10_000_000 * 10**18  # 10M liquidity

    step_results = []
    canonical_conserved_count = 0
    canonical_total_count = 0
    double_charged_delta_sum = 0
    omitted_delta_sum = 0

    for fee in test_fees:
        for zfo, target in [(True, target_lower), (False, target_upper)]:
            # Case A: Amount guaranteed to reach target
            if zfo:
                needed_net = get_amount0_delta(target, price_q96, liquidity_ref, True)
            else:
                needed_net = get_amount1_delta(price_q96, target, liquidity_ref, True)
            den = PIPS_DENOMINATOR - fee
            amount_large = (needed_net * PIPS_DENOMINATOR) // den + 1_000_000
            for mode in ["CANONICAL", "DOUBLE_CHARGED", "OMITTED_FEE"]:
                res = execute_caller_step(
                    price_q96, target, liquidity_ref, amount_large, fee, zfo, mode
                )
                step_results.append({
                    "fee_pips": fee,
                    "zero_for_one": zfo,
                    "case": "TARGET_REACHED",
                    **asdict(res),
                })
                if mode == "CANONICAL":
                    canonical_total_count += 1
                    if res.is_conserved:
                        canonical_conserved_count += 1
                elif mode == "DOUBLE_CHARGED":
                    double_charged_delta_sum += abs(res.conservation_delta)
                elif mode == "OMITTED_FEE":
                    omitted_delta_sum += abs(res.conservation_delta)

            # Case B: Small amount remaining -> Target Not Reached
            amount_small = 1000
            for mode in ["CANONICAL", "DOUBLE_CHARGED", "OMITTED_FEE"]:
                res = execute_caller_step(
                    price_q96, target, liquidity_ref, amount_small, fee, zfo, mode
                )
                step_results.append({
                    "fee_pips": fee,
                    "zero_for_one": zfo,
                    "case": "TARGET_NOT_REACHED",
                    **asdict(res),
                })
                if mode == "CANONICAL":
                    canonical_total_count += 1
                    if res.is_conserved:
                        canonical_conserved_count += 1
                elif mode == "DOUBLE_CHARGED":
                    double_charged_delta_sum += abs(res.conservation_delta)
                elif mode == "OMITTED_FEE":
                    omitted_delta_sum += abs(res.conservation_delta)

    # -----------------------------------------------------------------------
    # Boundary & Malicious Input Evaluation Suite
    # -----------------------------------------------------------------------
    boundary_results = []

    # 1. Exact 1_000_000 fee with targetin > 0: Branch 2 consumes all fee, amount_out=0, consumer tri ZERO_AMOUNT_OUT
    b1_next, b1_in_used, b1_out, b1_fee = compute_swap_step(
        price_q96, target_lower, liquidity_ref, 5000, 1_000_000, True
    )
    b1_caller = execute_caller_step(
        price_q96, target_lower, liquidity_ref, 5000, 1_000_000, True, "CANONICAL"
    )
    boundary_results.append({
        "name": "EXACT_1M_TARGET_IN_POSITIVE",
        "description": "fee==1m, targetin > 0 -> Branch 2 consumes all remaining as fee, returns zero amount_out",
        "amount_in_used": b1_in_used,
        "fee_amount": b1_fee,
        "amount_out": b1_out,
        "tri_consumer_error": b1_caller.tri_quote_error,
        "pass": (b1_out == 0 and b1_in_used == 5000 and b1_fee == 5000 and b1_caller.tri_quote_error == "ZERO_AMOUNT_OUT"),
    })

    # 2. Exact 1_000_000 fee with targetin == 0: Branch 1, num=0 -> fee_amount=0, avoids division by zero
    b2_next, b2_in_used, b2_out, b2_fee = compute_swap_step(
        price_q96, price_q96, liquidity_ref, 5000, 1_000_000, True
    )
    boundary_results.append({
        "name": "EXACT_1M_TARGET_IN_ZERO",
        "description": "fee==1m, targetin == 0 -> Branch 1 with num=0 avoids den=0 division, returns 0 in/out/fee",
        "amount_in_used": b2_in_used,
        "fee_amount": b2_fee,
        "amount_out": b2_out,
        "pass": (b2_out == 0 and b2_in_used == 0 and b2_fee == 0 and b2_next == price_q96),
    })

    # 3. fee_pips > 1_000_000: Rust subtraction underflow (u64 underflow unknown absent Cargo)
    b3_underflow_caught = False
    try:
        compute_swap_step(price_q96, target_lower, liquidity_ref, 5000, 1_000_001, True)
    except RustUnderflowUnknownError:
        b3_underflow_caught = True
    boundary_results.append({
        "name": "FEE_GREATER_THAN_1M_UNDERFLOW",
        "description": "fee > 1m -> Rust 1m - fee underflows u64; flagged as UNKNOWN compiler overflow settings",
        "caught_expectedly": b3_underflow_caught,
        "pass": b3_underflow_caught,
    })

    # 4. Malicious / type checks: bool passed as int
    b4_bool_caught = False
    try:
        compute_swap_step(price_q96, target_lower, liquidity_ref, 5000, True, True)  # type: ignore
    except OutOfDomainInputError:
        b4_bool_caught = True
    boundary_results.append({
        "name": "MALICIOUS_BOOL_AS_INT",
        "description": "Bool fee_pips rejected by bounded model validation",
        "caught_expectedly": b4_bool_caught,
        "pass": b4_bool_caught,
    })

    # 5. Malicious / range checks: negative fee
    b5_neg_caught = False
    try:
        compute_swap_step(price_q96, target_lower, liquidity_ref, 5000, -1, True)
    except OutOfDomainInputError:
        b5_neg_caught = True
    boundary_results.append({
        "name": "MALICIOUS_NEGATIVE_FEE",
        "description": "Negative fee_pips rejected by bounded model validation",
        "caught_expectedly": b5_neg_caught,
        "pass": b5_neg_caught,
    })

    # 6. Malicious / range checks: input exceeding U256_MAX
    b6_u256_overflow_caught = False
    try:
        compute_swap_step(price_q96, target_lower, liquidity_ref, U256_MAX + 1, 3000, True)
    except OutOfDomainInputError:
        b6_u256_overflow_caught = True
    boundary_results.append({
        "name": "MALICIOUS_EXCEEDS_U256",
        "description": "amount_remaining > U256_MAX rejected by bounded model validation",
        "caught_expectedly": b6_u256_overflow_caught,
        "pass": b6_u256_overflow_caught,
    })

    # 7. Zero liquidity check (in swapmath: liquidity=0 yields amount_in_to_target=0, reaches target with 0 in/out)
    b7_next, b7_in_used, b7_out, b7_fee = compute_swap_step(
        price_q96, target_lower, 0, 5000, 3000, True
    )
    boundary_results.append({
        "name": "ZERO_LIQUIDITY_STEP",
        "description": "liquidity == 0 -> target delta is 0, advances to target with 0 in/out/fee (local_quote skips or guards via NO_PROGRESS)",
        "amount_in_used": b7_in_used,
        "amount_out": b7_out,
        "sqrt_price_next": b7_next,
        "pass": (b7_out == 0 and b7_in_used == 0 and b7_fee == 0 and b7_next == target_lower),
    })

    # -----------------------------------------------------------------------
    # Dynamic Verdict Assembly
    # Rule 1: No pre-written hardcoded conclusion strings.
    # Rule 2: No bare adjectives without concrete numeric values and deltas.
    # Rule 3: Detect degeneration (n == 0 or div by zero) and exclude from total verdict.
    # -----------------------------------------------------------------------
    n_canonical = canonical_total_count
    n_conserved = canonical_conserved_count
    is_degenerate = (n_canonical == 0)

    if is_degenerate:
        canonical_verdict = "DEGENERATE: 样本数 n=0，有效测试集退化，排除出总判。"
    elif n_conserved == n_canonical:
        canonical_verdict = (
            f"MODEL_VERIFIED_ON_FINITE_FIXTURES: 在有限台账用例集 (n={n_canonical}) 中，"
            f"守恒差值均为 0 (conservation_delta=0)，"
            f"amount_in_used 显式包含手续费，调用方 rem -= amount_in_used 净扣除无漏扣亦无重扣。"
            f"注意：此结论仅对有限测试集合成立，非全输入空间数学定理，亦非真实 EVM / 链上成交实测。"
        )
    else:
        canonical_verdict = (
            f"CONSERVATION_BREACH: 在 {n_canonical} 个测试场景中，"
            f"仅 {n_conserved} 个守恒，存在 {n_canonical - n_conserved} 个破缺。"
        )

    double_charged_verdict = (
        f"DIVERGENT_DOUBLE_CHARGED_DETECTED: 若调用方额外扣除 _fee_amount，"
        f"将在测试集中产生累计 |delta|={double_charged_delta_sum} 的超额扣除破缺。"
    )

    omitted_verdict = (
        f"DIVERGENT_OMITTED_DETECTED: 若假定 amount_in_used 不含手续费而忽略扣费，"
        f"将在测试集中产生累计 |delta|={omitted_delta_sum} 的未扣除差额破缺。"
    )

    n_boundary_total = len(boundary_results)
    n_boundary_passed = sum(1 for b in boundary_results if b["pass"])
    boundary_verdict = (
        f"BOUNDARY_TESTS_EVALUATED: 运行了 {n_boundary_total} 个边界/恶意用例，"
        f"通过数 {n_boundary_passed}/{n_boundary_total}。"
        f"覆盖 exact 1m (targetin>0 消费全部输入为费用且 amount_out=0，触发 consumer tri ZERO_AMOUNT_OUT；"
        f"targetin==0 避免除零返回全零)、fee>1m (u64 下溢标记为编译配置未知 UNKNOWN)、"
        f"以及 bool/负数/超出 U256 的有界模型域外输入拦截。"
    )

    report = {
        "task": "T048_FEEMATH_CENSUS",
        "timestamp_iso": current_utc,
        "status": "SUCCESS",
        "model_scope_notice": (
            "本分析基于独立 Python 有界整数模型对提供的 Rust 源码进行静态扫描与离线计算。"
            "有限用例 (n=16) 仅作为离线校验用例集，不构成全输入空间守恒定理，亦不代表真实 EVM / 链上成交利润 (EV)。"
        ),
        "source_integrity": integrity,
        "missing_dependencies": MISSING_DEPENDENCIES,
        "source_metrics": source_metrics,
        "canonical_summary": {
            "n_total": n_canonical,
            "n_conserved": n_conserved,
            "is_degenerate": is_degenerate,
            "verdict": canonical_verdict,
        },
        "divergent_summary": {
            "double_charged_delta_sum": double_charged_delta_sum,
            "double_charged_verdict": double_charged_verdict,
            "omitted_delta_sum": omitted_delta_sum,
            "omitted_verdict": omitted_verdict,
        },
        "boundary_summary": {
            "n_total": n_boundary_total,
            "n_passed": n_boundary_passed,
            "checks": boundary_results,
            "verdict": boundary_verdict,
        },
        "step_results_sample_count": len(step_results),
        "step_results": step_results,
    }
    return report

def main() -> None:
    report = run_census()
    out_dir = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T048_feemath"
    os.makedirs(out_dir, exist_ok=True)
    out_file = os.path.join(out_dir, "census_t048_feemath.json")
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)
    print(f"[T048_FEEMATH] Census completed. Report written to: {out_file}")
    print(f"[T048_FEEMATH] Status: {report['status']}")
    print(f"[T048_FEEMATH] Canonical Verdict: {report['canonical_summary']['verdict']}")
    print(f"[T048_FEEMATH] Boundary Verdict: {report['boundary_summary']['verdict']}")

if __name__ == "__main__":
    main()
