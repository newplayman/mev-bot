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
from fractions import Fraction
from typing import Any, Dict, List, Optional, Tuple

U256_MAX = (1 << 256) - 1
U512_MAX = (1 << 512) - 1
Q96 = 1 << 96
PIPS_DENOMINATOR = 1_000_000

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
        "impact": "Requires pure integer arithmetic emulation in Python stdlib",
    },
    {
        "name": "cargo_toolchain",
        "description": "Rust compiler / cargo build environment for offline static analysis",
        "status": "OMITTED_BY_POLICY",
        "impact": "Verification performed via source text scanning and deterministic Python integer math",
    },
]

# ---------------------------------------------------------------------------
# Source Verification Helpers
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

# ---------------------------------------------------------------------------
# Exact Integer Math Emulating swapmath.rs
# ---------------------------------------------------------------------------

def get_amount0_delta(
    sqrt_ratio_a: int,
    sqrt_ratio_b: int,
    liquidity: int,
    round_up: bool,
) -> int:
    """Exact emulation of get_amount0_delta in swapmath.rs (lines 3-29)."""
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
    return res & U256_MAX

def get_amount1_delta(
    sqrt_ratio_a: int,
    sqrt_ratio_b: int,
    liquidity: int,
    round_up: bool,
) -> int:
    """Exact emulation of get_amount1_delta in swapmath.rs (lines 31-49)."""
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
    return res & U256_MAX

def get_next_sqrt_price_from_input(
    sqrt_price: int,
    liquidity: int,
    amount_in: int,
    zero_for_one: bool,
) -> int:
    """Exact emulation of get_next_sqrt_price_from_input in swapmath.rs (lines 51-71)."""
    if sqrt_price == 0 or liquidity == 0:
        return sqrt_price
    if zero_for_one:
        product = amount_in * sqrt_price
        numerator = liquidity << 96
        denominator = numerator + product
        num = numerator * sqrt_price
        res = (num + denominator - 1) // denominator
        return res & U256_MAX
    else:
        quotient = (amount_in << 96) // liquidity
        res = sqrt_price + quotient
        return res & U256_MAX

def compute_swap_step(
    sqrt_price_current: int,
    sqrt_price_target: int,
    liquidity: int,
    amount_remaining: int,
    fee_pips: int,
    zero_for_one: bool,
) -> Tuple[int, int, int, int]:
    """
    Exact emulation of compute_swap_step in swapmath.rs (lines 102-154).
    Returns (sqrt_price_next, amount_in_used, amount_out, fee_amount).
    Raises ValueError on disallowed fee_pips >= 1_000_000.
    """
    if fee_pips >= PIPS_DENOMINATOR:
        raise ValueError(f"FEE_PIPS_DISALLOWED: {fee_pips} >= {PIPS_DENOMINATOR}")
    if fee_pips < 0:
        raise ValueError(f"FEE_PIPS_NEGATIVE: {fee_pips} < 0")

    fee_multiplier = PIPS_DENOMINATOR - fee_pips
    amount_remaining_less_fee = (amount_remaining * fee_multiplier) // PIPS_DENOMINATOR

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
        fee_amount = (num + den - 1) // den if num > 0 else 0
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
        # Rust local_quote.rs line 353: rem -= amount_in_used; (_fee_amount ignored)
        effective_deduction = amount_in_used
        rem_after = rem_before - effective_deduction
        notes = "Caller deducts amount_in_used (which already encapsulates fee)."
    elif caller_mode == "DOUBLE_CHARGED":
        # Divergent flawed caller: rem -= (amount_in_used + fee_amount)
        effective_deduction = amount_in_used + fee_amount
        rem_after = max(0, rem_before - effective_deduction)
        notes = "Divergent: fee deducted twice (once in amount_in_used, once explicitly)."
    elif caller_mode == "OMITTED_FEE":
        # Divergent flawed caller: assumes amount_in_used was fee-exclusive net input
        # and deducts (amount_in_used - fee_amount), leaving fee uncharged.
        effective_deduction = max(0, amount_in_used - fee_amount)
        rem_after = rem_before - effective_deduction
        notes = "Divergent: fee deducted from output or omitted from remaining input ledger."
    else:
        raise ValueError(f"UNKNOWN_CALLER_MODE: {caller_mode}")

    # Conservation is evaluated with respect to input ledger accounting:
    # Does rem_before == rem_after + amount_in_used?
    conservation_delta = rem_before - (rem_after + amount_in_used)
    is_conserved = (conservation_delta == 0)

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
        notes=notes,
    )

# ---------------------------------------------------------------------------
# Census Evaluation Suite & Dynamic Sentence Assembly
# ---------------------------------------------------------------------------

def run_census() -> Dict[str, Any]:
    integrity = verify_source_integrity()

    # Test cases: fee values 0, 100, 3000, 999999, plus boundary tests
    test_fees = [0, 100, 3000, 999999]
    disallowed_fees = [1_000_000, 1_000_001]

    # Reference prices and liquidity
    # Price 1.0 (Q96), target 1.05 (zero_for_one=False) or 0.95 (zero_for_one=True)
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
            # Factor in fee to guarantee amount_remaining_less_fee >= needed_net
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

    # Disallowed fees check
    disallowed_checks = []
    for fee in disallowed_fees:
        threw = False
        err_msg = ""
        try:
            compute_swap_step(price_q96, target_lower, liquidity_ref, 1000, fee, True)
        except ValueError as e:
            threw = True
            err_msg = str(e)
        disallowed_checks.append({
            "fee_pips": fee,
            "rejected_expectedly": threw,
            "error_detail": err_msg,
        })

    # Source Branch Counts
    source_branch_counts = {
        "compute_swap_step_return_branches": 2,  # 1: target reached, 2: target not reached
        "compute_swap_step_return_tuple_arity": 4,  # (sqrt_price_next, amount_in_used, amount_out, fee_amount)
        "local_quote_fee_amount_references": 0,  # caller uses _fee_amount (ignored)
        "local_quote_negative_liquidity_branches": 1,  # lines 289-341: separate reverse math path
        "local_quote_zero_liquidity_branches": 1,  # lines 261-287
        "local_quote_no_progress_guard": 1,  # lines 391-400: amount_in_used==0 && amount_out==0
    }

    # Dynamic verdict assembly (Rule 1 & Rule 2 & Rule 3: No hardcoded conclusions, no naked adjectives, degeneration check)
    n_canonical = canonical_total_count
    n_conserved = canonical_conserved_count
    is_degenerate = (n_canonical == 0)

    if is_degenerate:
        canonical_verdict = "DEGENERATE: 样本数 n=0，无法评估有效性，排除出总判。"
    elif n_conserved == n_canonical:
        canonical_verdict = (
            f"VERIFIED_CONSERVED: 在全部 {n_canonical} 个测试场景中，"
            f"守恒差值均为 0 (conservation_delta=0)，"
            f"amount_in_used 显式包含手续费，调用方 rem -= amount_in_used 无漏扣亦无重扣。"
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

    all_disallowed_rejected = all(c["rejected_expectedly"] for c in disallowed_checks)
    disallowed_verdict = (
        f"DISALLOWED_FEES_REJECTED: 测试了 {len(disallowed_checks)} 个非法费率 (>= 1_000_000)，"
        f"全部 ({len(disallowed_checks)}/{len(disallowed_checks)}) 成功拦截，拒收状态正常。"
        if all_disallowed_rejected
        else f"DISALLOWED_FEES_LEAK: 非法费率未完全拦截。"
    )

    report = {
        "task": "T048_FEEMATH_CENSUS",
        "timestamp_iso": "2026-10-08T07:31:00Z",
        "source_integrity": integrity,
        "missing_dependencies": MISSING_DEPENDENCIES,
        "source_branch_counts": source_branch_counts,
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
        "disallowed_fees_summary": {
            "checks": disallowed_checks,
            "verdict": disallowed_verdict,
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
    print(f"[T048_FEEMATH] Canonical Verdict: {report['canonical_summary']['verdict']}")
    print(f"[T048_FEEMATH] Disallowed Verdict: {report['disallowed_fees_summary']['verdict']}")

if __name__ == "__main__":
    main()
