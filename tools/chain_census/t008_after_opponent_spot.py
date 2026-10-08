#!/usr/bin/env python3
"""
T008e: After-Opponent Blockend Residue vs Observed Historical Route Participation.
Offline diagnostic tool for evaluating pure AMM spot fee margin at END_ARB_BLOCK
following competitor arbitrage, contrasted with END_PREV blockend states.

Core axioms & constraints:
1. INFINTESIMAL_SPOT_DIAGNOSTIC is a necessary, non-sufficient condition.
2. Residual USD/h is UNKNOWN absent executor simulation, sizing, full depth, tax, and gas.
3. Observed historical net USD is already-captured competitor revenue, NEVER leftover opportunity.
4. No hardcoded conclusion strings: all verdict text is assembled dynamically from criteria variables.
5. All comparisons include exact numeric differences; single routes with n < 5 are individually flagged DEGENERATE.
6. Rejects float/bool/non-numeric/overflow uint160/invalid fee inputs strictly.
7. Inverted token orientation is rejected as UNKNOWN (no direct squared ratio across opposite quote directions).
8. Deduplication detects conflicting repeated tx_hash without silent lastwin overwrite.
9. Metadata window absence results in UNKNOWN rate calculation without hardcoded fallback.
"""

from __future__ import annotations

import argparse
from decimal import Decimal
import hashlib
import json
import os
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

UINT160_MAX = (1 << 160) - 1


def compute_sha256(file_path: str | Path) -> str:
    """Compute sha256 checksum of a file."""
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def parse_strict_uint160(val: Any) -> Optional[int]:
    """
    Strictly parses uint160 sqrtPriceX96.
    Rejects: bool (bool subclasses int), float (prevents truncation),
    non-digits in string, val <= 0, and val > UINT160_MAX.
    """
    if isinstance(val, (bool, float)):
        return None
    if isinstance(val, int):
        parsed = val
    elif isinstance(val, str):
        val_str = val.strip()
        if not val_str.isdigit():
            return None
        parsed = int(val_str)
    else:
        return None

    if parsed <= 0 or parsed > UINT160_MAX:
        return None
    return parsed


def parse_strict_fee(val: Any) -> Optional[int]:
    """
    Strictly parses fee in ppm [0, 999999].
    Rejects bool, float, non-digit strings, and values out of range.
    """
    if isinstance(val, (bool, float)):
        return None
    if isinstance(val, int):
        parsed = val
    elif isinstance(val, str):
        val_str = val.strip()
        if not val_str.isdigit():
            return None
        parsed = int(val_str)
    else:
        return None

    if parsed < 0 or parsed >= 1_000_000:
        return None
    return parsed


def compute_pure_amm_spot_margin(
    sqrt_price_a: Any,
    fee_a_ppm: Any,
    sqrt_price_b: Any,
    fee_b_ppm: Any,
) -> Optional[Fraction]:
    """
    Computes exact pure AMM spot fee margin using fractions.Fraction.
    
    Price P = (sqrtPriceX96)^2 / 2^192 for token1 / token0.
    Fee factor = (1 - fee_a / 1e6) * (1 - fee_b / 1e6)
               = ((1e6 - fee_a) * (1e6 - fee_b)) / 1e12
    Ratio A->B = (P_b / P_a) * Fee factor = (sq_b^2 / sq_a^2) * Fee factor
    Ratio B->A = (P_a / P_b) * Fee factor = (sq_a^2 / sq_b^2) * Fee factor
    Max roundtrip ratio = max(Ratio A->B, Ratio B->A)
    Margin = Max roundtrip ratio - 1
    
    Strict validation:
    - Rejects bool/float types explicitly.
    - Requires positive integer sqrtPriceX96 in [1, 2^160 - 1].
    - Requires integer fee in [0, 999999].
    """
    sq_a = parse_strict_uint160(sqrt_price_a)
    sq_b = parse_strict_uint160(sqrt_price_b)
    f_a = parse_strict_fee(fee_a_ppm)
    f_b = parse_strict_fee(fee_b_ppm)

    if sq_a is None or sq_b is None or f_a is None or f_b is None:
        return None

    fee_numerator = (1_000_000 - f_a) * (1_000_000 - f_b)
    fee_denominator = 1_000_000_000_000
    fee_factor = Fraction(fee_numerator, fee_denominator)

    sq_a_sq = sq_a * sq_a
    sq_b_sq = sq_b * sq_b

    ratio_a_to_b = Fraction(sq_b_sq, sq_a_sq) * fee_factor
    ratio_b_to_a = Fraction(sq_a_sq, sq_b_sq) * fee_factor

    max_ratio = max(ratio_a_to_b, ratio_b_to_a)
    return max_ratio - 1


def validate_pool_pair_consistency(
    meta_a: Dict[str, Any],
    meta_b: Dict[str, Any],
) -> Tuple[bool, str, Optional[Tuple[str, str]]]:
    """
    Validates that two pools trade the exact same token pair and orientation.
    Returns (is_valid, reason, canonical_pair).
    
    Axiom: Inverted token orientation cannot be compared by direct squared sqrt price ratio
    and must be rejected as UNKNOWN.
    """
    t0_a = str(meta_a.get("token0", "")).lower()
    t1_a = str(meta_a.get("token1", "")).lower()
    t0_b = str(meta_b.get("token0", "")).lower()
    t1_b = str(meta_b.get("token1", "")).lower()

    if not t0_a or not t1_a or not t0_b or not t1_b:
        return False, "MISSING_TOKEN_METADATA", None

    pair_a = tuple(sorted([t0_a, t1_a]))
    pair_b = tuple(sorted([t0_b, t1_b]))

    if pair_a != pair_b:
        return False, "MISMATCHED_TOKEN_PAIR", None

    # Strict orientation check
    if t0_a == t0_b and t1_a == t1_b:
        return True, "IDENTICAL_ORIENTATION", pair_a
    elif t0_a == t1_b and t1_a == t0_b:
        return False, "INVERTED_ORIENTATION_REJECTED", None
    else:
        return False, "CORRUPT_PAIR_ORIENTATION", None


def extract_pool_stage_sqrt(
    pool_state_dict: Optional[Dict[str, Any]],
    stage_key: str,
) -> Optional[int]:
    """Extracts strictly validated uint160 sqrtPriceX96 integer from pool state stage."""
    if not pool_state_dict or not isinstance(pool_state_dict, dict):
        return None
    stage_data = pool_state_dict.get(stage_key)
    if not stage_data or not isinstance(stage_data, dict):
        return None
    sqrt_raw = stage_data.get("sqrtPriceX96")
    return parse_strict_uint160(sqrt_raw)


def classify_geometry_transition(
    margin_prev: Optional[Fraction],
    margin_arb: Optional[Fraction],
) -> str:
    """
    Classifies transition between END_PREV and END_ARB_BLOCK with neutral terminology:
    - STATE_UNKNOWN: either or both state stages missing/unresolvable
    - BOTH_POSITIVE: margin > 0 at both END_PREV and END_ARB_BLOCK
    - PREV_POS_END_NONPOS: margin > 0 at END_PREV, but margin <= 0 at END_ARB_BLOCK
    - PREV_NONPOS_END_POS: margin <= 0 at END_PREV, but margin > 0 at END_ARB_BLOCK
    - NEITHER_POSITIVE: margin <= 0 at both stages
    """
    if margin_prev is None or margin_arb is None:
        return "STATE_UNKNOWN"
    if margin_prev > 0 and margin_arb > 0:
        return "BOTH_POSITIVE"
    if margin_prev > 0 and margin_arb <= 0:
        return "PREV_POS_END_NONPOS"
    if margin_prev <= 0 and margin_arb > 0:
        return "PREV_NONPOS_END_POS"
    return "NEITHER_POSITIVE"


def run_residual_spot_pipeline(
    basis_path: str | Path,
    endstates_path: str | Path,
    provenance_path: str | Path,
    associations_path: str | Path,
    inventory_path: str | Path,
) -> Dict[str, Any]:
    """Runs full T008e diagnostic pipeline."""
    # 1. Audit input files and checksums
    input_files = {
        "basis": Path(basis_path),
        "endstates": Path(endstates_path),
        "provenance": Path(provenance_path),
        "associations": Path(associations_path),
        "inventory": Path(inventory_path),
    }

    input_manifest = {}
    for name, p in input_files.items():
        if not p.exists():
            raise FileNotFoundError(f"Required input file missing: {p}")
        input_manifest[name] = {
            "path": str(p),
            "sha256": compute_sha256(p),
            "size_bytes": p.stat().st_size,
        }

    # 2. Check provenance structure
    with open(provenance_path, "r", encoding="utf-8") as f:
        prov_data = json.load(f)
    provenance_verified = (
        isinstance(prov_data, dict)
        and "segments" in prov_data
        and isinstance(prov_data.get("segments"), list)
        and len(prov_data["segments"]) > 0
    )

    # 3. Load inventory & associations
    with open(inventory_path, "r", encoding="utf-8") as f:
        inv_data = json.load(f)
    seed_pool_set: Set[str] = {
        r["pool"].lower() for r in inv_data.get("rows", []) if "pool" in r
    }

    with open(associations_path, "r", encoding="utf-8") as f:
        assoc_data = json.load(f)

    # 4. Load basis transactions with conflict detection (no silent lastwin)
    basis_txs: Dict[str, Optional[Dict[str, Any]]] = {}
    basis_conflicts: Set[str] = set()
    basis_metadata_row: Optional[Dict[str, Any]] = None
    historical_route_txs: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    historical_route_froms: Dict[Tuple[str, str], Set[str]] = defaultdict(set)

    with open(basis_path, "r", encoding="utf-8") as f:
        for line in f:
            line_str = line.strip()
            if not line_str:
                continue
            row = json.loads(line_str)
            if row.get("type") == "metadata":
                basis_metadata_row = row
                continue
            tx_h = row.get("tx_hash")
            if not tx_h:
                continue

            if tx_h in basis_txs:
                # Compare to detect conflict vs identical duplicate
                existing = basis_txs[tx_h]
                if existing is not None and existing != row:
                    basis_conflicts.add(tx_h)
                    basis_txs[tx_h] = None  # Invalidate conflicting entry
                continue

            basis_txs[tx_h] = row
            pools = row.get("pools", [])
            if len(pools) == 2:
                p_tuple = tuple(sorted([p.lower() for p in pools]))
                historical_route_txs[p_tuple].append(row)
                inv_from = row.get("invoker_from")
                if inv_from:
                    historical_route_froms[p_tuple].add(inv_from.lower())

    # Metadata window calculation: no hardcoded fallback allowed
    window_seconds: Optional[float] = None
    window_hours: Optional[float] = None
    if basis_metadata_row and "segments" in basis_metadata_row:
        seg_windows = [
            float(s.get("window_seconds", 0.0))
            for s in basis_metadata_row["segments"]
            if isinstance(s, dict) and s.get("window_seconds") is not None
        ]
        if seg_windows:
            window_seconds = sum(seg_windows)
            window_hours = window_seconds / 3600.0

    # 5. Load endstates and analyze candidates with conflict detection
    total_candidates = 0
    transition_class_counts: Counter[str] = Counter()
    dedup_cohort_class_counts: Counter[str] = Counter()
    seen_cohorts: Set[Tuple[int, Tuple[str, str]]] = set()

    end_prev_status_counts: Counter[str] = Counter()
    end_arb_status_counts: Counter[str] = Counter()

    grid_3x3: Dict[str, Dict[str, int]] = {
        "PREV_POSITIVE": {"ARB_POSITIVE": 0, "ARB_NON_POSITIVE": 0, "ARB_UNKNOWN": 0},
        "PREV_NON_POSITIVE": {"ARB_POSITIVE": 0, "ARB_NON_POSITIVE": 0, "ARB_UNKNOWN": 0},
        "PREV_UNKNOWN": {"ARB_POSITIVE": 0, "ARB_NON_POSITIVE": 0, "ARB_UNKNOWN": 0},
    }

    evaluated_candidates: List[Dict[str, Any]] = []
    residual_positive_records: List[Dict[str, Any]] = []
    endstate_seen_txs: Dict[str, Dict[str, Any]] = {}
    endstate_conflicts: Set[str] = set()

    with open(endstates_path, "r", encoding="utf-8") as f:
        for line in f:
            line_str = line.strip()
            if not line_str:
                continue
            row = json.loads(line_str)
            total_candidates += 1
            tx_h = row.get("tx_hash")

            if tx_h in endstate_seen_txs:
                if endstate_seen_txs[tx_h] != row:
                    endstate_conflicts.add(tx_h)
            else:
                endstate_seen_txs[tx_h] = row

            # Conflict rejection
            if tx_h in endstate_conflicts or tx_h in basis_conflicts:
                transition_class_counts["STATE_UNKNOWN"] += 1
                end_prev_status_counts["UNKNOWN"] += 1
                end_arb_status_counts["UNKNOWN"] += 1
                grid_3x3["PREV_UNKNOWN"]["ARB_UNKNOWN"] += 1
                continue

            # Coverage verification: check actual declared fields
            cov = row.get("coverage")
            if (
                not provenance_verified
                or not isinstance(cov, dict)
                or cov.get("manifest_complete") is not True
                or cov.get("boundary_complete") is not True
                or cov.get("from_block") is None
                or cov.get("to_block") is None
            ):
                transition_class_counts["STATE_UNKNOWN"] += 1
                end_prev_status_counts["UNKNOWN"] += 1
                end_arb_status_counts["UNKNOWN"] += 1
                grid_3x3["PREV_UNKNOWN"]["ARB_UNKNOWN"] += 1
                continue

            basis_row = basis_txs.get(tx_h)
            if not basis_row:
                transition_class_counts["STATE_UNKNOWN"] += 1
                end_prev_status_counts["UNKNOWN"] += 1
                end_arb_status_counts["UNKNOWN"] += 1
                grid_3x3["PREV_UNKNOWN"]["ARB_UNKNOWN"] += 1
                continue

            pool_details = basis_row.get("pool_details", {})
            pool_keys = row.get("pools") or list(row.get("pool_states", {}).keys())
            if len(pool_keys) != 2:
                transition_class_counts["STATE_UNKNOWN"] += 1
                end_prev_status_counts["UNKNOWN"] += 1
                end_arb_status_counts["UNKNOWN"] += 1
                grid_3x3["PREV_UNKNOWN"]["ARB_UNKNOWN"] += 1
                continue

            p0 = pool_keys[0].lower()
            p1 = pool_keys[1].lower()
            meta0 = pool_details.get(p0) or {}
            meta1 = pool_details.get(p1) or {}

            # Strict pair check & orientation validation
            is_valid_pair, pair_reason, canonical_pair = validate_pool_pair_consistency(meta0, meta1)
            if not is_valid_pair or canonical_pair is None:
                transition_class_counts["STATE_UNKNOWN"] += 1
                end_prev_status_counts["UNKNOWN"] += 1
                end_arb_status_counts["UNKNOWN"] += 1
                grid_3x3["PREV_UNKNOWN"]["ARB_UNKNOWN"] += 1
                continue

            fee0 = meta0.get("fee")
            fee1 = meta1.get("fee")
            if fee0 is None or fee1 is None:
                transition_class_counts["STATE_UNKNOWN"] += 1
                end_prev_status_counts["UNKNOWN"] += 1
                end_arb_status_counts["UNKNOWN"] += 1
                grid_3x3["PREV_UNKNOWN"]["ARB_UNKNOWN"] += 1
                continue

            pool_states = row.get("pool_states", {})
            ps0 = pool_states.get(p0)
            ps1 = pool_states.get(p1)

            sq0_prev = extract_pool_stage_sqrt(ps0, "end_prev_block")
            sq1_prev = extract_pool_stage_sqrt(ps1, "end_prev_block")
            sq0_arb = extract_pool_stage_sqrt(ps0, "end_arb_block")
            sq1_arb = extract_pool_stage_sqrt(ps1, "end_arb_block")

            m_prev = compute_pure_amm_spot_margin(sq0_prev, fee0, sq1_prev, fee1)
            m_arb = compute_pure_amm_spot_margin(sq0_arb, fee0, sq1_arb, fee1)

            # Single stage status classification
            if m_prev is None:
                prev_status_key = "PREV_UNKNOWN"
                end_prev_status_counts["UNKNOWN"] += 1
            elif m_prev > 0:
                prev_status_key = "PREV_POSITIVE"
                end_prev_status_counts["SPOT_POSITIVE"] += 1
            else:
                prev_status_key = "PREV_NON_POSITIVE"
                end_prev_status_counts["SPOT_NON_POSITIVE"] += 1

            if m_arb is None:
                arb_status_key = "ARB_UNKNOWN"
                end_arb_status_counts["UNKNOWN"] += 1
            elif m_arb > 0:
                arb_status_key = "ARB_POSITIVE"
                end_arb_status_counts["SPOT_POSITIVE"] += 1
            else:
                arb_status_key = "ARB_NON_POSITIVE"
                end_arb_status_counts["SPOT_NON_POSITIVE"] += 1

            grid_3x3[prev_status_key][arb_status_key] += 1

            trans_class = classify_geometry_transition(m_prev, m_arb)
            transition_class_counts[trans_class] += 1

            # Deduplication cohort: (arbitrage_block, canonical_pair)
            arb_block = row.get("arbitrage_block", 0)
            cohort_key = (arb_block, canonical_pair)
            if cohort_key not in seen_cohorts:
                seen_cohorts.add(cohort_key)
                dedup_cohort_class_counts[trans_class] += 1

            # Route participation lookups
            route_key = tuple(sorted([p0, p1]))
            hist_tx_list = historical_route_txs[route_key]
            hist_from_set = historical_route_froms[route_key]
            hist_tx_count = len(hist_tx_list)
            hist_from_count = len(hist_from_set)
            touches_seed = (p0 in seed_pool_set) or (p1 in seed_pool_set)
            is_route_deg = (hist_tx_count < 5)

            # Slot age calculation (source_event_block is carryforward, not invalidation)
            stage_arb_p0 = ps0.get("end_arb_block") if isinstance(ps0, dict) else None
            stage_arb_p1 = ps1.get("end_arb_block") if isinstance(ps1, dict) else None
            src_block_p0 = stage_arb_p0.get("source_event_block") if isinstance(stage_arb_p0, dict) else None
            src_block_p1 = stage_arb_p1.get("source_event_block") if isinstance(stage_arb_p1, dict) else None
            slot_age_p0 = (arb_block - src_block_p0) if (src_block_p0 is not None and isinstance(src_block_p0, int)) else None
            slot_age_p1 = (arb_block - src_block_p1) if (src_block_p1 is not None and isinstance(src_block_p1, int)) else None

            # Exact Decimal for historical net USD
            raw_net_usd = basis_row.get("net_usd")
            dec_net_usd: Optional[Decimal] = None
            if raw_net_usd is not None:
                try:
                    dec_net_usd = Decimal(str(raw_net_usd))
                except Exception:
                    dec_net_usd = None

            cand_rec = {
                "tx_hash": tx_h,
                "arbitrage_block": arb_block,
                "pair": list(canonical_pair),
                "route_pools": list(route_key),
                "margin_prev_frac": str(m_prev) if m_prev is not None else None,
                "margin_prev_float": float(m_prev) if m_prev is not None else None,
                "margin_arb_frac": str(m_arb) if m_arb is not None else None,
                "margin_arb_float": float(m_arb) if m_arb is not None else None,
                "transition_class": trans_class,
                "hist_route_tx_count": hist_tx_count,
                "is_route_degenerate": is_route_deg,
                "route_degenerate_reason": f"route_hist_tx_count={hist_tx_count} < 5" if is_route_deg else None,
                "observed_invoker_addresses_count": hist_from_count,
                "observed_invoker_note": "Observed invoker addresses, NOT independent controllers",
                "touches_seed_inventory": touches_seed,
                "slot_age_blocks": {p0: slot_age_p0, p1: slot_age_p1},
                "slot_age_note": "source_event_block is carryforward, not state invalidation",
                "known_net_usd": float(dec_net_usd) if dec_net_usd is not None else None,
            }
            evaluated_candidates.append(cand_rec)

            if m_arb is not None and m_arb > 0:
                residual_positive_records.append({
                    "tx_hash": tx_h,
                    "arbitrage_block": arb_block,
                    "pair": list(canonical_pair),
                    "route_pools": list(route_key),
                    "margin_arb_frac": str(m_arb),
                    "margin_arb_float": float(m_arb),
                    "margin_prev_float": float(m_prev) if m_prev is not None else None,
                    "transition_class": trans_class,
                    "hist_route_tx_count": hist_tx_count,
                    "is_route_degenerate": is_route_deg,
                    "route_degenerate_reason": f"route_hist_tx_count={hist_tx_count} < 5" if is_route_deg else None,
                    "observed_invoker_addresses_count": hist_from_count,
                    "touches_seed_inventory": touches_seed,
                    "known_net_usd": float(dec_net_usd) if dec_net_usd is not None else None,
                })

    # 6. Route participation binning & route-level degeneracy audit
    candidate_route_keys = {tuple(sorted(c["route_pools"])) for c in evaluated_candidates}
    route_participation_bins = {
        "<=2": {"route_count": 0, "routes": [], "tx_count": 0, "degenerate_routes_count": 0},
        "3..5": {"route_count": 0, "routes": [], "tx_count": 0, "degenerate_routes_count": 0},
        "6..20": {"route_count": 0, "routes": [], "tx_count": 0, "degenerate_routes_count": 0},
        ">20": {"route_count": 0, "routes": [], "tx_count": 0, "degenerate_routes_count": 0},
    }

    for r_k in candidate_route_keys:
        n_hist = len(historical_route_txs[r_k])
        n_cand_txs = sum(1 for c in evaluated_candidates if tuple(sorted(c["route_pools"])) == r_k)
        if n_hist <= 2:
            bin_name = "<=2"
        elif n_hist <= 5:
            bin_name = "3..5"
        elif n_hist <= 20:
            bin_name = "6..20"
        else:
            bin_name = ">20"

        route_participation_bins[bin_name]["route_count"] += 1
        route_participation_bins[bin_name]["tx_count"] += n_cand_txs
        if n_hist < 5:
            route_participation_bins[bin_name]["degenerate_routes_count"] += 1

    # 7. Separate clause rankings for residual spot positive candidates
    # Ranking 1: Highest residual spot margin
    ranking_top_margins = sorted(
        residual_positive_records,
        key=lambda x: Fraction(x["margin_arb_frac"]),
        reverse=True,
    )[:10]

    # Ranking 2: Low observed invoker addresses
    ranking_low_observed_from = sorted(
        residual_positive_records,
        key=lambda x: (
            x["observed_invoker_addresses_count"],
            x["hist_route_tx_count"],
            -Fraction(x["margin_arb_frac"]),
        ),
    )[:10]

    # 8. Check conservation and assemble dynamic verdicts
    sum_transition = sum(transition_class_counts.values())
    conservation_diff = total_candidates - sum_transition
    is_conserved = (conservation_diff == 0 and total_candidates == 3117)

    # Compute rate USD/h for historical captured revenue (disclaimer: NEVER leftover opportunity)
    res_pos_known_net_usd_dec = Decimal("0")
    res_pos_net_missing = 0
    res_pos_net_count = 0
    for r in residual_positive_records:
        k_net = r.get("known_net_usd")
        if k_net is not None:
            res_pos_known_net_usd_dec += Decimal(str(k_net))
            res_pos_net_count += 1
        else:
            res_pos_net_missing += 1

    if window_hours is not None and window_hours > 0:
        res_pos_known_net_rate_per_hour: Optional[float] = (
            float(res_pos_known_net_usd_dec) / window_hours
        )
        rate_display_str = f"{res_pos_known_net_rate_per_hour:.4f} USD/h"
    else:
        res_pos_known_net_rate_per_hour = None
        rate_display_str = "UNKNOWN (metadata window not available)"

    # Stage comparison differences
    prev_pos_n = end_prev_status_counts["SPOT_POSITIVE"]
    arb_pos_n = end_arb_status_counts["SPOT_POSITIVE"]
    delta_pos = arb_pos_n - prev_pos_n
    pct_pos_drop = (
        float(prev_pos_n - arb_pos_n) / prev_pos_n * 100.0 if prev_pos_n > 0 else 0.0
    )

    # Transition class breakdown
    class_breakdown = {}
    for c_name, c_cnt in transition_class_counts.items():
        is_deg = (c_cnt < 5)
        class_breakdown[c_name] = {
            "count": c_cnt,
            "pct": (c_cnt / total_candidates * 100.0) if total_candidates > 0 else 0.0,
            "is_degenerate": is_deg,
            "degenerate_reason": f"n={c_cnt} < 5 insufficient sample size" if is_deg else None,
        }

    # Dynamic verdict string assembly (NO pre-hardcoded conclusion statements)
    verdict_lines = []
    verdict_lines.append(
        f"样本守恒性审计: 总样本数={total_candidates}, 类别求和={sum_transition}, "
        f"差值={conservation_diff}, 守恒状态={is_conserved}。"
    )
    verdict_lines.append(
        f"时序切片纯AMM即期正边际对比: END_PREV阶段正边际数={prev_pos_n}笔, "
        f"END_ARB_BLOCK阶段正边际数={arb_pos_n}笔, 差值={delta_pos}笔 "
        f"(正边际数量变动比例={pct_pos_drop:.4f}%)。"
    )
    verdict_lines.append(
        f"几何时序联合状态转移分布: PREV_POS_END_NONPOS={transition_class_counts['PREV_POS_END_NONPOS']}笔, "
        f"BOTH_POSITIVE={transition_class_counts['BOTH_POSITIVE']}笔, "
        f"NEITHER_POSITIVE={transition_class_counts['NEITHER_POSITIVE']}笔, "
        f"PREV_NONPOS_END_POS={transition_class_counts['PREV_NONPOS_END_POS']}笔, "
        f"STATE_UNKNOWN={transition_class_counts['STATE_UNKNOWN']}笔。"
    )
    verdict_lines.append(
        f"去重机会数 (Unique Block-Pair Cohorts): 总计={len(seen_cohorts)}个, "
        f"PREV_POS_END_NONPOS={dedup_cohort_class_counts['PREV_POS_END_NONPOS']}个, "
        f"BOTH_POSITIVE={dedup_cohort_class_counts['BOTH_POSITIVE']}个, "
        f"NEITHER_POSITIVE={dedup_cohort_class_counts['NEITHER_POSITIVE']}个, "
        f"PREV_NONPOS_END_POS={dedup_cohort_class_counts['PREV_NONPOS_END_POS']}个, "
        f"STATE_UNKNOWN={dedup_cohort_class_counts['STATE_UNKNOWN']}个。"
    )
    verdict_lines.append(
        f"路由单体小样本退化检测: <=2档(route_n={route_participation_bins['<=2']['route_count']}, degenerate_routes={route_participation_bins['<=2']['degenerate_routes_count']}), "
        f"3..5档(route_n={route_participation_bins['3..5']['route_count']}, degenerate_routes={route_participation_bins['3..5']['degenerate_routes_count']}), "
        f"6..20档(route_n={route_participation_bins['6..20']['route_count']}, degenerate_routes={route_participation_bins['6..20']['degenerate_routes_count']}), "
        f">20档(route_n={route_participation_bins['>20']['route_count']}, degenerate_routes={route_participation_bins['>20']['degenerate_routes_count']})。"
    )
    top_margin_val = ranking_top_margins[0]["margin_arb_float"] if ranking_top_margins else 0.0
    verdict_lines.append(
        f"端态即期边际最高案例: tx={ranking_top_margins[0]['tx_hash'] if ranking_top_margins else 'NONE'}, "
        f"residual_margin={top_margin_val:.6f}。"
    )
    verdict_lines.append(
        f"因果公理约束: 对手历史净收益已捕获总和={float(res_pos_known_net_usd_dec):.4f} USD (折算率={rate_display_str}), "
        f"此数值属于历史被捕获收益，残余可执行收益判定为 UNKNOWN (缺失执行器深度、尺寸、税率与gas建模)。"
    )
    assembled_verdict_text = "\n".join(verdict_lines)

    result_payload = {
        "meta": {
            "author": "worker",
            "scope": "T008e after-opponent blockend residue vs historical route participation",
            "model": "gemini-3.8-flash-medium",
            "window_seconds": window_seconds,
            "window_hours": window_hours,
            "inputs": input_manifest,
            "conflicts_detected": {
                "basis_conflicts_count": len(basis_conflicts),
                "endstate_conflicts_count": len(endstate_conflicts),
            },
            "limitations_retained": [
                "Endstates source ignores Mint/Burn/bitmap liquidity adjustments",
                "Source slot age denotes carryforward from last swap event, not actual state block identity",
                "Infinitesimal pure AMM spot margin is non-sufficient for EV or execution feasibility",
                "Observed historical net USD is competitor-captured revenue, NOT leftover opportunity",
                "Leftover USD/h is UNKNOWN absent executor sim, sizing, full depth, tax, and gas costs",
                "Distinct invoker addresses are observed transaction originators, NOT verified independent controllers",
            ],
        },
        "audit_conservation": {
            "total_candidates": total_candidates,
            "sum_transition_classes": sum_transition,
            "conservation_diff": conservation_diff,
            "is_conserved": is_conserved,
            "unique_block_pair_cohorts": len(seen_cohorts),
        },
        "stage_comparison": {
            "end_prev_stage": dict(end_prev_status_counts),
            "end_arb_stage": dict(end_arb_status_counts),
            "net_drop_in_positive_margin_count": prev_pos_n - arb_pos_n,
            "pct_drop_in_positive_margin": pct_pos_drop,
        },
        "transition_matrix_3x3": grid_3x3,
        "transition_class_breakdown": class_breakdown,
        "dedup_cohort_breakdown": dict(dedup_cohort_class_counts),
        "route_participation_bins": route_participation_bins,
        "rankings": {
            "top_10_residual_spot_margin": ranking_top_margins,
            "top_10_low_observed_from": ranking_low_observed_from,
        },
        "assembled_verdict": assembled_verdict_text,
    }

    return result_payload


def main() -> None:
    parser = argparse.ArgumentParser(description="T008e After-Opponent Offline Residual Spot Census")
    parser.add_argument(
        "--basis",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl",
        help="Path to T005_basis.jsonl",
    )
    parser.add_argument(
        "--endstates",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_endstates.jsonl",
        help="Path to T007_endstates.jsonl",
    )
    parser.add_argument(
        "--provenance",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_endstates_provenance.json",
        help="Path to T007_endstates_provenance.json",
    )
    parser.add_argument(
        "--associations",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_primary_seed_basis_associations.json",
        help="Path to T008_primary_seed_basis_associations.json",
    )
    parser.add_argument(
        "--inventory",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_primary_seed_static_inventory.json",
        help="Path to T008_primary_seed_static_inventory.json",
    )
    parser.add_argument(
        "--out-dir",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_residualspot",
        help="Path to output directory",
    )
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    result = run_residual_spot_pipeline(
        basis_path=args.basis,
        endstates_path=args.endstates,
        provenance_path=args.provenance,
        associations_path=args.associations,
        inventory_path=args.inventory,
    )

    out_json = out_dir / "t008_residual_spot_summary.json"
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)

    print(f"T008e pipeline executed successfully. Output written to {out_json}")
    print("\n--- ASSEMBLED VERDICT ---")
    print(result["assembled_verdict"])


if __name__ == "__main__":
    main()
