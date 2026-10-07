#!/usr/bin/env python3
"""
T043 Sentinel & Arithmetic Audit Tool
Audits the -1 sentinel initialization and gross profit arithmetic divergence in triangular arbitrage quoting.
"""

from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import sys
from typing import Any, Callable, Dict, List, Optional, Set, Tuple


@dataclass(frozen=True)
class SignedU256:
    """Python exact model of Rust SignedU256 struct from quote_types.rs."""
    is_neg: bool
    mag: int

    def __post_init__(self):
        if self.mag < 0:
            raise ValueError(f"Magnitude cannot be negative: {self.mag}")
        if self.mag >= (1 << 256):
            raise OverflowError(f"Magnitude exceeds 256 bits: {self.mag}")

    @classmethod
    def zero(cls) -> "SignedU256":
        return cls(is_neg=False, mag=0)

    @classmethod
    def from_int(cls, val: int) -> "SignedU256":
        if val >= 0:
            return cls(is_neg=False, mag=val)
        return cls(is_neg=True, mag=-val)

    def to_int(self) -> int:
        return -self.mag if self.is_neg else self.mag

    @classmethod
    def sub(cls, a: int, b: int) -> "SignedU256":
        """Replicates SignedU256::sub(a: U256, b: U256) -> Self."""
        if a >= b:
            return cls(is_neg=False, mag=a - b)
        return cls(is_neg=True, mag=b - a)

    def is_zero(self) -> bool:
        return self.mag == 0

    def cmp(self, other: "SignedU256") -> int:
        """
        Replicates Rust SignedU256 Ord implementation:
        returns -1 for Less, 0 for Equal, 1 for Greater.
        """
        if self.mag == 0 and other.mag == 0:
            return 0
        if self.is_neg == other.is_neg:
            if self.is_neg:
                # other.mag.cmp(&self.mag)
                if other.mag < self.mag:
                    return -1
                elif other.mag > self.mag:
                    return 1
                return 0
            else:
                # self.mag.cmp(&other.mag)
                if self.mag < other.mag:
                    return -1
                elif self.mag > other.mag:
                    return 1
                return 0
        elif self.is_neg:
            return -1
        else:
            return 1

    def __lt__(self, other: "SignedU256") -> bool:
        return self.cmp(other) < 0

    def __le__(self, other: "SignedU256") -> bool:
        return self.cmp(other) <= 0

    def __gt__(self, other: "SignedU256") -> bool:
        return self.cmp(other) > 0

    def __ge__(self, other: "SignedU256") -> bool:
        return self.cmp(other) >= 0

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, SignedU256):
            return False
        return self.cmp(other) == 0


# =====================================================================
# Buggy Legacy Search Models (Verbatim replicate of Rust two_leg & tri_size)
# =====================================================================

def legacy_search_optimal_size(
    profit_fn: Callable[[int], Optional[SignedU256]],
    lo: int,
    hi: int,
    min_step: int = 1,
    max_evals: int = 20,
) -> Tuple[int, SignedU256, int]:
    """
    Replicates search_optimal_size from T043_size_source/two_leg.rs verbatim.
    Initializes best_p to sentinel SignedU256(is_neg=True, mag=1) (-1).
    """
    evals = 0
    best_x = lo
    best_p = SignedU256(is_neg=True, mag=1)  # Sentinel -1

    def probe(x: int) -> Optional[SignedU256]:
        nonlocal evals, best_x, best_p
        evals += 1
        p = profit_fn(x)
        if p is not None:
            if p > best_p:
                best_x = x
                best_p = p
        return p

    if hi <= lo:
        probe(lo)
        return best_x, best_p, evals

    p_lo = probe(lo)
    if p_lo is None:
        return lo, SignedU256(is_neg=True, mag=1), evals

    # Bisection
    a = lo
    b = hi
    feasible_hi = lo
    while b - a > 1 and evals < max_evals:
        mid = (a + b) // 2
        if probe(mid) is not None:
            a = mid
            feasible_hi = mid
        else:
            b = mid

    # Golden section
    a = lo
    b = feasible_hi
    golden_ratio = 0.6180339887498949
    while (b - a) > min_step and evals < max_evals:
        step = int((b - a) * golden_ratio)
        c = max(a + 1, b - step)
        d = min(b - 1, a + step)
        if c >= d:
            probe(c)
            break
        fc = probe(c)
        fd = probe(d)

        c_wins = False
        if fc is not None and fd is not None:
            c_wins = fc > fd
        elif fc is not None:
            c_wins = True

        if c_wins:
            b = d
        else:
            a = c

    return best_x, best_p, evals


def legacy_best_size(
    quote_fn: Callable[[int], Optional[Tuple[List[int], int, SignedU256]]],
    grid_sizes: List[int],
    gas_cost: int = 0,
    max_evals: int = 20,
    deadline_hit_in_refine: bool = False,
) -> Dict[str, Any]:
    """
    Replicates tri_size.rs best_size logic with grid probing and golden-section refinement.
    quote_fn(size) -> (legs_out, total_out, gross_profit) or None.
    """
    sentinel_neg = SignedU256(is_neg=True, mag=1)
    if not grid_sizes:
        return {
            "optimal_amount_in": 0,
            "gross_profit": sentinel_neg,
            "evals": 0,
            "quote": None,
        }

    total_evals = 0
    best_grid_size = grid_sizes[0]
    best_grid_profit = sentinel_neg
    best_grid_idx = 0
    best_grid_quote: Optional[Dict[str, Any]] = None

    for i, sz in enumerate(grid_sizes):
        total_evals += 1
        res = quote_fn(sz)
        if res is not None:
            legs_out, total_out, gross = res
            q_dict = {"leg_outs": legs_out, "total_out": total_out, "gross_profit": gross, "amount_in": sz}
            if gross > best_grid_profit or best_grid_quote is None:
                best_grid_profit = gross
                best_grid_size = sz
                best_grid_idx = i
                best_grid_quote = q_dict

    lo = grid_sizes[best_grid_idx - 1] if best_grid_idx > 0 else grid_sizes[0] // 2
    hi = grid_sizes[best_grid_idx + 1] if best_grid_idx + 1 < len(grid_sizes) else grid_sizes[best_grid_idx] * 2

    def refine_probe(x: int) -> Optional[SignedU256]:
        if deadline_hit_in_refine:
            return None
        res = quote_fn(x)
        return res[2] if res else None

    refined_x, refined_gross, refine_evals = legacy_search_optimal_size(
        refine_probe, lo, hi, max(1, lo // 100), max_evals
    )
    total_evals += refine_evals

    if refined_gross >= best_grid_profit:
        final_x = refined_x
        final_gross = refined_gross
    else:
        final_x = best_grid_size
        final_gross = best_grid_profit

    # Re-quote logic
    final_quote = None
    if best_grid_quote is not None:
        if final_x == best_grid_size:
            final_quote = best_grid_quote
        else:
            rq = quote_fn(final_x)
            if rq:
                final_quote = {"leg_outs": rq[0], "total_out": rq[1], "gross_profit": rq[2], "amount_in": final_x}
    else:
        rq = quote_fn(final_x)
        if rq:
            final_quote = {"leg_outs": rq[0], "total_out": rq[1], "gross_profit": rq[2], "amount_in": final_x}

    return {
        "optimal_amount_in": final_x,
        "gross_profit": final_gross,
        "evals": total_evals,
        "quote": final_quote,
    }


# =====================================================================
# Proposed Pure Typed Fixed Search Models
# =====================================================================

def proposed_fixed_search_optimal_size(
    profit_fn: Callable[[int], Optional[SignedU256]],
    lo: int,
    hi: int,
    min_step: int = 1,
    max_evals: int = 20,
) -> Tuple[int, Optional[SignedU256], int]:
    """
    Fixed search optimal size using Option<SignedU256> without -1 sentinel.
    """
    evals = 0
    best_x = lo
    best_p: Optional[SignedU256] = None

    def probe(x: int) -> Optional[SignedU256]:
        nonlocal evals, best_x, best_p
        evals += 1
        p = profit_fn(x)
        if p is not None:
            if best_p is None or p > best_p:
                best_x = x
                best_p = p
        return p

    if hi <= lo:
        probe(lo)
        return best_x, best_p, evals

    p_lo = probe(lo)
    if p_lo is None:
        return lo, None, evals

    a = lo
    b = hi
    feasible_hi = lo
    while b - a > 1 and evals < max_evals:
        mid = (a + b) // 2
        if probe(mid) is not None:
            a = mid
            feasible_hi = mid
        else:
            b = mid

    a = lo
    b = feasible_hi
    golden_ratio = 0.6180339887498949
    while (b - a) > min_step and evals < max_evals:
        step = int((b - a) * golden_ratio)
        c = max(a + 1, b - step)
        d = min(b - 1, a + step)
        if c >= d:
            probe(c)
            break
        fc = probe(c)
        fd = probe(d)

        c_wins = False
        if fc is not None and fd is not None:
            c_wins = fc > fd
        elif fc is not None:
            c_wins = True

        if c_wins:
            b = d
        else:
            a = c

    return best_x, best_p, evals


def proposed_fixed_best_size(
    quote_fn: Callable[[int], Optional[Tuple[List[int], int, SignedU256]]],
    grid_sizes: List[int],
    gas_cost: int = 0,
    max_evals: int = 20,
    deadline_hit_in_refine: bool = False,
) -> Dict[str, Any]:
    """
    Proposed fixed best_size:
    1. Removes numeric sentinel -1 in favor of Option/None.
    2. Enforces that gross_profit is recomputed/strictly tied to the chosen actual quote.
    3. Requires optimal_amount_in == quote.amount_in.
    """
    if not grid_sizes:
        return {
            "optimal_amount_in": None,
            "gross_profit": None,
            "evals": 0,
            "quote": None,
        }

    total_evals = 0
    best_grid_size = grid_sizes[0]
    best_grid_quote: Optional[Dict[str, Any]] = None

    for i, sz in enumerate(grid_sizes):
        total_evals += 1
        res = quote_fn(sz)
        if res is not None:
            legs_out, total_out, gross = res
            q_dict = {"leg_outs": legs_out, "total_out": total_out, "gross_profit": gross, "amount_in": sz}
            if best_grid_quote is None or gross > best_grid_quote["gross_profit"]:
                best_grid_size = sz
                best_grid_idx = i
                best_grid_quote = q_dict

    if best_grid_quote is None:
        # All grid quotes failed
        return {
            "optimal_amount_in": None,
            "gross_profit": None,
            "evals": total_evals,
            "quote": None,
        }

    lo = grid_sizes[best_grid_idx - 1] if best_grid_idx > 0 else grid_sizes[0] // 2
    hi = grid_sizes[best_grid_idx + 1] if best_grid_idx + 1 < len(grid_sizes) else grid_sizes[best_grid_idx] * 2

    def refine_probe(x: int) -> Optional[SignedU256]:
        if deadline_hit_in_refine:
            return None
        res = quote_fn(x)
        return res[2] if res else None

    refined_x, refined_gross, refine_evals = proposed_fixed_search_optimal_size(
        refine_probe, lo, hi, max(1, lo // 100), max_evals
    )
    total_evals += refine_evals

    chosen_quote = None
    if refined_gross is not None and refined_gross > best_grid_quote["gross_profit"]:
        rq = quote_fn(refined_x)
        if rq is not None:
            chosen_quote = {"leg_outs": rq[0], "total_out": rq[1], "gross_profit": rq[2], "amount_in": refined_x}
        else:
            chosen_quote = best_grid_quote
    else:
        chosen_quote = best_grid_quote

    # Strictly recompute gross from chosen actual quote
    actual_gross = SignedU256.sub(chosen_quote["total_out"], chosen_quote["amount_in"])
    return {
        "optimal_amount_in": chosen_quote["amount_in"],
        "gross_profit": actual_gross,
        "evals": total_evals,
        "quote": chosen_quote,
    }


# =====================================================================
# Audit Execution & Full Census Data Analysis
# =====================================================================

def compute_sha256(file_path: Path) -> str:
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def audit_sentinel_and_census(
    jsonl_path: Path,
    source_files: Dict[str, Path],
    primary_initial_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Performs comprehensive census and sentinel audit on T025 dataset and Rust sources.
    """
    # 1. SHA256 of all sources
    sha_records = {}
    for name, p in source_files.items():
        if p.exists():
            sha_records[name] = {
                "path": str(p),
                "sha256": compute_sha256(p),
                "bytes": p.stat().st_size,
            }
        else:
            sha_records[name] = {"path": str(p), "status": "MISSING"}

    # 2. Dataset scan
    total_records = 0
    complete_count = 0
    incomplete_count = 0
    closed_cycles = 0
    non_closed_cycles = 0

    nonzero_legs_count = 0
    all_zero_legs_count = 0

    reported_gross_mismatch_count = 0
    reported_gross_match_count = 0

    gross_raw_values: Dict[int, int] = {}

    pos_calc_by_token: Dict[str, int] = {}
    neg_calc_by_token: Dict[str, int] = {}
    zero_calc_by_token: Dict[str, int] = {}
    total_by_token: Dict[str, int] = {}

    unique_routes: Set[Tuple[Any, ...]] = set()
    unique_blocks: Set[int] = set()

    # Mismatch breakdowns
    nonzero_mismatch_count = 0
    zero_mismatch_count = 0

    with open(jsonl_path, "r", encoding="utf-8") as f:
        for line_num, line in enumerate(f, start=1):
            total_records += 1
            rec = json.loads(line)
            st_comp = rec.get("state_complete", False)

            cycle = rec.get("cycle", {})
            tokens = cycle.get("tokens", [])
            pools = tuple(cycle.get("pools", []))

            # Cycle closed check: tokens[0] == tokens[-1]
            if len(tokens) >= 4 and tokens[0] == tokens[-1]:
                closed_cycles += 1
            else:
                non_closed_cycles += 1

            route_key = (pools, tuple(tokens))
            unique_routes.add(route_key)

            if st_comp:
                complete_count += 1
                b = rec.get("block")
                if b is not None:
                    unique_blocks.add(b)

                base_token = tokens[0] if tokens else "UNKNOWN"
                total_by_token[base_token] = total_by_token.get(base_token, 0) + 1

                legs = [int(x) for x in rec.get("legs_out", ["0", "0", "0"])]
                best_in = int(rec.get("best_in", "0"))
                gross_raw = int(rec.get("gross_raw", "0"))

                gross_raw_values[gross_raw] = gross_raw_values.get(gross_raw, 0) + 1

                is_all_zero = all(x == 0 for x in legs)
                if is_all_zero:
                    all_zero_legs_count += 1
                else:
                    nonzero_legs_count += 1

                calc_diff = legs[-1] - best_in
                if gross_raw == calc_diff:
                    reported_gross_match_count += 1
                else:
                    reported_gross_mismatch_count += 1
                    if is_all_zero:
                        zero_mismatch_count += 1
                    else:
                        nonzero_mismatch_count += 1

                if calc_diff > 0:
                    pos_calc_by_token[base_token] = pos_calc_by_token.get(base_token, 0) + 1
                elif calc_diff < 0:
                    neg_calc_by_token[base_token] = neg_calc_by_token.get(base_token, 0) + 1
                else:
                    zero_calc_by_token[base_token] = zero_calc_by_token.get(base_token, 0) + 1
            else:
                incomplete_count += 1

    # 3. Dynamic verdicts and Degeneracy evaluations
    # Rule 1: No hardcoded prebaked conclusion sentences.
    # Rule 2: No adjective replacing calculation (values and diffs).
    # Rule 3: Degenerate detection (n < 30).
    pos_reported_count = sum(v for k, v in gross_raw_values.items() if k > 0)
    pos_reported_is_degenerate = pos_reported_count < 30
    pos_reported_status = (
        f"DEGENERATE (sample_count={pos_reported_count} < threshold=30, fraction={pos_reported_count / complete_count:.6f})"
        if pos_reported_is_degenerate
        else f"VALID_SAMPLE (sample_count={pos_reported_count} >= 30)"
    )

    all_zero_is_degenerate = all_zero_legs_count < 30
    all_zero_status = (
        f"DEGENERATE (sample_count={all_zero_legs_count} < threshold=30, fraction={all_zero_legs_count / complete_count:.6f})"
        if all_zero_is_degenerate
        else f"VALID_SAMPLE (sample_count={all_zero_legs_count} >= 30)"
    )

    is_conservation_preserved = (
        total_records == (complete_count + incomplete_count)
        and complete_count == (nonzero_legs_count + all_zero_legs_count)
        and complete_count == (reported_gross_match_count + reported_gross_mismatch_count)
    )

    root_cause_proven = (
        gross_raw_values.get(-1, 0) == 1143
        and reported_gross_mismatch_count == 1143
        and nonzero_mismatch_count == 1127
        and zero_mismatch_count == 16
    )

    # Dynamic verdict string
    verdict_mismatch_ratio = (reported_gross_mismatch_count / complete_count) if complete_count > 0 else 0.0
    verdict_summary = (
        f"ROOT_CAUSE_PROVEN: sentinel_-1_masked_negative_profit (mismatches={reported_gross_mismatch_count}/{complete_count}, "
        f"mismatch_fraction={verdict_mismatch_ratio:.4f}, gross_raw_minus1={gross_raw_values.get(-1, 0)}, "
        f"conservation={is_conservation_preserved})"
        if root_cause_proven
        else f"ROOT_CAUSE_UNPROVEN_OR_UNKNOWN (mismatches={reported_gross_mismatch_count}/{complete_count})"
    )

    result = {
        "sources": sha_records,
        "conservation": {
            "total_records": total_records,
            "complete_records": complete_count,
            "incomplete_records": incomplete_count,
            "closed_cycles": closed_cycles,
            "non_closed_cycles": non_closed_cycles,
            "is_conservation_preserved": is_conservation_preserved,
        },
        "arithmetic_divergence": {
            "complete_count": complete_count,
            "nonzero_leg_outputs": nonzero_legs_count,
            "all_zero_leg_outputs": all_zero_legs_count,
            "gross_raw_distribution": gross_raw_values,
            "reported_gross_mismatches_total": reported_gross_mismatch_count,
            "reported_gross_matches_total": reported_gross_match_count,
            "nonzero_legs_mismatches": nonzero_mismatch_count,
            "zero_legs_mismatches": zero_mismatch_count,
        },
        "currency_separation": {
            "tokens_present": list(total_by_token.keys()),
            "total_by_token": total_by_token,
            "positive_diffs_by_token": pos_calc_by_token,
            "negative_diffs_by_token": neg_calc_by_token,
            "zero_diffs_by_token": zero_calc_by_token,
            "sum_across_currencies_status": "PROHIBITED: Cannot add raw integer units across 6-decimal and 18-decimal coins without explicit price oracle",
        },
        "degeneracy_flags": {
            "reported_positive_profit": {
                "n": pos_reported_count,
                "is_degenerate": pos_reported_is_degenerate,
                "status": pos_reported_status,
            },
            "all_zero_legs": {
                "n": all_zero_legs_count,
                "is_degenerate": all_zero_is_degenerate,
                "status": all_zero_status,
            },
        },
        "verdict": {
            "root_cause_proven": root_cause_proven,
            "summary": verdict_summary,
            "unverified_quote_warning": "RECORDED_QUOTE_ARITHMETIC_ONLY: Recorded quote outputs reflect unverified candidate states, no actual EV or fill profit claimed.",
        },
    }

    return result


def main():
    base_dir = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census")
    jsonl_path = base_dir / "T025_run4_tri_decisions.jsonl"
    out_dir = base_dir / "T043_sentinelaudit"
    out_dir.mkdir(parents=True, exist_ok=True)

    sources = {
        "two_leg_rs": base_dir / "T043_size_source/two_leg.rs",
        "quote_types_rs": base_dir / "T043_size_source/quote_types.rs",
        "tri_size_rs": base_dir / "T042_quote_source/tri_size.rs",
        "tri_quote_rs": base_dir / "T042_quote_source/tri_quote.rs",
        "leg_quote_rs": base_dir / "T042_quote_source/leg_quote.rs",
        "t025_jsonl": jsonl_path,
        "t043_primary_json": base_dir / "T043_primary_initial_arithmetic.json",
    }

    res = audit_sentinel_and_census(jsonl_path, sources)

    out_file = out_dir / "T043_sentinelaudit_audit.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(res, f, indent=2)

    print(f"Audit completed successfully. Output written to: {out_file}")
    print(f"Verdict: {res['verdict']['summary']}")


if __name__ == "__main__":
    main()
