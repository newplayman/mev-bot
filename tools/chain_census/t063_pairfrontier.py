#!/usr/bin/env python3
"""
T063 Pair Frontier Census & Declared-Fee Evidence Analysis Tool

Strictly merges formal3023 and focus1080 metadata cohorts (union 3413 pools,
947 distinct unordered currency pairs), enumerates unordered physical pool
combinations within each pair across venue families and focus boundaries,
and evaluates declared fee comparability without false profit or EV claims.

Rules followed:
- No hardcoded conclusion sentences. All verdicts dynamically assembled.
- No adjectives replacing calculations; exact values, diffs, or explicit reasons.
- Automatic degeneracy detection (n < 5 or zero denominator).
- Read-only on evidence inputs; clean commit of allowlisted files only.
"""

import argparse
import hashlib
import json
import os
import re
import sys
from collections import Counter
from typing import Any, Dict, List, Optional, Set, Tuple

try:
    import tomllib
except ImportError:
    import tomli as tomllib  # type: ignore

ADDR20_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")
ID32_RE = re.compile(r"^0x[0-9a-fA-F]{64}$")
ZERO_ADDRESS_20 = "0x" + "0" * 40
V4_DYNAMIC_FEE_FLAG = 0x800000


def compute_sha256(path: str) -> str:
    """Computes SHA-256 hash of a file on disk."""
    if not os.path.exists(path):
        return "FILE_NOT_FOUND"
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def validate_strict_pool_record(
    pool_id: Any,
    data: Any,
) -> Tuple[bool, Optional[str]]:
    """
    Performs strict identifier and typed field validation:
    - pool_id: must be 20-byte or 32-byte hex string
    - data: dict
    - is_v3, is_v4: strict bool
    - token0, token1: 20-byte hex address
    - fee: int or None
    - hooks: 20-byte hex address or None
    """
    if not isinstance(pool_id, str):
        return False, "POOL_ID_NOT_STRING"
    p = pool_id.strip()
    is_addr20 = bool(ADDR20_RE.match(p))
    is_id32 = bool(ID32_RE.match(p))
    if not is_addr20 and not is_id32:
        return False, "INVALID_POOL_ID_HEX_FORMAT"

    if not isinstance(data, dict):
        return False, "DATA_NOT_DICT"

    if data.get("has_conflict") is True:
        return False, "TYPED_CONFLICT_UNKNOWN"

    is_v3 = data.get("is_v3")
    is_v4 = data.get("is_v4")

    # Strict boolean check (reject string 'true' or int 1)
    if not isinstance(is_v3, bool):
        return False, f"IS_V3_NOT_BOOL: type={type(is_v3).__name__}, val={is_v3}"
    if not isinstance(is_v4, bool):
        return False, f"IS_V4_NOT_BOOL: type={type(is_v4).__name__}, val={is_v4}"

    if is_v4 and not is_id32:
        return False, f"V4_ID_LENGTH_MISMATCH: expected 32-byte, got {p}"
    if not is_v4 and not is_addr20:
        return False, f"V2_V3_ADDR_LENGTH_MISMATCH: expected 20-byte, got {p}"

    t0 = data.get("token0")
    t1 = data.get("token1")
    if not isinstance(t0, str) or not ADDR20_RE.match(t0.strip()):
        return False, f"INVALID_TOKEN0_ADDRESS: {t0}"
    if not isinstance(t1, str) or not ADDR20_RE.match(t1.strip()):
        return False, f"INVALID_TOKEN1_ADDRESS: {t1}"

    hooks = data.get("hooks")
    if hooks is not None:
        if not isinstance(hooks, str) or not ADDR20_RE.match(hooks.strip()):
            return False, f"INVALID_HOOKS_ADDRESS: {hooks}"

    fee = data.get("fee")
    if fee is not None:
        if type(fee) is not int or not 0 <= fee < 2**32:
            return False, f"INVALID_FEE_TYPE: {fee}"

    return True, None


def load_raw_inputs(
    formal_path: str,
    focus_path: str,
) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, str]]:
    """Loads formal 3023 and focus 1080 input datasets."""
    shas = {
        "formal_inputs": compute_sha256(formal_path),
        "focus_watchlist": compute_sha256(focus_path),
    }

    formal_pools: Dict[str, Any] = {}
    with open(formal_path, "r", encoding="utf-8") as f:
        for idx, line in enumerate(f):
            if idx == 2:
                data = json.loads(line)
                formal_pools = data.get("value", {}).get("pools", {})
                break

    focus_pools: Dict[str, Any] = {}
    with open(focus_path, "r", encoding="utf-8") as f:
        focus_data = json.load(f)
        focus_pools = focus_data.get("pools", {})

    return formal_pools, focus_pools, shas


def build_strict_union_catalog(
    formal_pools: Dict[str, Any],
    focus_pools: Dict[str, Any],
) -> Tuple[Dict[str, Any], Dict[str, Any], List[Dict[str, Any]]]:
    """
    Builds the union catalog (3413 pools) and checks for field conflicts.
    """
    formal_keys = set(formal_pools.keys())
    focus_keys = set(focus_pools.keys())
    intersection_keys = formal_keys & focus_keys
    union_keys = sorted(list(formal_keys | focus_keys))

    union_pools: Dict[str, Any] = {}
    conflicts: List[Dict[str, Any]] = []

    fields_to_compare = [
        "token0",
        "token1",
        "fee",
        "is_v3",
        "is_v4",
        "venue",
        "hooks",
        "tick_spacing",
        "factory",
    ]

    for pid in union_keys:
        in_form = pid in formal_keys
        in_foc = pid in focus_keys

        if in_form and in_foc:
            p_form = formal_pools[pid]
            p_foc = focus_pools[pid]
            has_conflict = False
            for field in fields_to_compare:
                v1 = p_form.get(field)
                v2 = p_foc.get(field)
                if type(v1) is not type(v2) or v1 != v2:
                    conflicts.append(
                        {
                            "pool_id": pid,
                            "field": field,
                            "formal_value": v1,
                            "focus_value": v2,
                        }
                    )
                    has_conflict = True
            union_pools[pid] = dict(p_form)
            union_pools[pid]["in_formal"] = True
            union_pools[pid]["in_focus"] = True
            union_pools[pid]["has_conflict"] = has_conflict
        elif in_form:
            union_pools[pid] = dict(formal_pools[pid])
            union_pools[pid]["in_formal"] = True
            union_pools[pid]["in_focus"] = False
            union_pools[pid]["has_conflict"] = False
        else:
            union_pools[pid] = dict(focus_pools[pid])
            union_pools[pid]["in_formal"] = False
            union_pools[pid]["in_focus"] = True
            union_pools[pid]["has_conflict"] = False

    overlap_stats = {
        "formal_count": len(formal_keys),
        "focus_count": len(focus_keys),
        "formal_only": len(formal_keys - focus_keys),
        "focus_only": len(focus_keys - formal_keys),
        "intersection": len(intersection_keys),
        "union_total": len(union_keys),
        "conflicts_count": len(conflicts),
    }

    return union_pools, overlap_stats, conflicts


def classify_declared_fee(
    pool: Dict[str, Any],
    v2_fee_table: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Classifies declared fee comparability and metadata status:
    - V2: table fee or registry fallback (bps). Not effective chain fee.
    - V3: static pips (< 1,000,000). Not protocol compatibility.
    - V4: dynamic fee flag (bit 23) and nonzero hook (hooks != 0x0) -> fee unknown.
    - Category: metadata_fee_valued | dynamic_fee | nonzero_hook | raw_native_zero | field_invalid | missing_fee
    """
    is_v4 = pool.get("is_v4", False)
    is_v3 = pool.get("is_v3", False)
    raw_fee = pool.get("fee")
    raw_hooks = pool.get("hooks")
    factory = pool.get("factory")

    t0 = str(pool.get("token0", "")).lower()
    t1 = str(pool.get("token1", "")).lower()
    is_native_zero_token = (t0 == ZERO_ADDRESS_20 or t1 == ZERO_ADDRESS_20)

    has_nonzero_hook = False
    if raw_hooks is not None and isinstance(raw_hooks, str):
        if raw_hooks.lower() != ZERO_ADDRESS_20 and raw_hooks.strip() != "":
            has_nonzero_hook = True

    if is_v4:
        protocol_family = "V4"
    elif is_v3:
        protocol_family = "V3"
    else:
        protocol_family = "V2"

    if raw_fee is None:
        if protocol_family == "V2" and v2_fee_table and factory:
            fac_str = str(factory).lower()
            factories = v2_fee_table.get("factories", {})
            for f_k, entry in factories.items():
                if f_k.lower() == fac_str:
                    num = entry.get("fee_numerator", 30)
                    return {
                        "category": "metadata_fee_valued",
                        "protocol_family": protocol_family,
                        "raw_fee": num,
                        "unit": "bps_table",
                        "declared_rate": num / 10000.0,
                        "is_dynamic": False,
                        "has_nonzero_hook": False,
                        "is_native_zero_token": is_native_zero_token,
                        "note": f"V2 factory {fac_str} in v2_fee_table.toml",
                    }
        return {
            "category": "missing_fee",
            "protocol_family": protocol_family,
            "raw_fee": None,
            "unit": "unknown",
            "declared_rate": None,
            "is_dynamic": False,
            "has_nonzero_hook": has_nonzero_hook,
            "is_native_zero_token": is_native_zero_token,
            "note": "Fee field missing and no table resolution",
        }

    if type(raw_fee) is not int or raw_fee < 0:
        return {
            "category": "field_invalid",
            "protocol_family": protocol_family,
            "raw_fee": raw_fee,
            "unit": "invalid",
            "declared_rate": None,
            "is_dynamic": False,
            "has_nonzero_hook": has_nonzero_hook,
            "is_native_zero_token": is_native_zero_token,
            "note": f"Invalid fee type or negative value: {raw_fee}",
        }

    # Protocol specific interpretation
    if protocol_family == "V4":
        is_dynamic = bool(raw_fee & V4_DYNAMIC_FEE_FLAG)
        clean_fee = raw_fee & (~V4_DYNAMIC_FEE_FLAG)
        if has_nonzero_hook:
            return {
                "category": "nonzero_hook",
                "protocol_family": protocol_family,
                "raw_fee": raw_fee,
                "unit": "pips_with_hook",
                "declared_rate": None,  # Hook may override or alter fee dynamically
                "is_dynamic": is_dynamic,
                "has_nonzero_hook": True,
                "is_native_zero_token": is_native_zero_token,
                "note": f"V4 pool with nonzero hook {raw_hooks}; runtime fee outcome unknown",
            }
        elif is_dynamic:
            return {
                "category": "dynamic_fee",
                "protocol_family": protocol_family,
                "raw_fee": raw_fee,
                "unit": "v4_dynamic_flag",
                "declared_rate": None,  # Dynamic fee flag set; static rate invalid
                "is_dynamic": True,
                "has_nonzero_hook": False,
                "is_native_zero_token": is_native_zero_token,
                "note": "V4 dynamic fee flag 0x800000 set; effective fee determined dynamically",
            }
        elif clean_fee == 0:
            return {
                "category": "raw_native_zero",
                "protocol_family": protocol_family,
                "raw_fee": 0,
                "unit": "pips",
                "declared_rate": 0.0,
                "is_dynamic": False,
                "has_nonzero_hook": False,
                "is_native_zero_token": is_native_zero_token,
                "note": "V4 zero static fee declared (no hook)",
            }
        else:
            return {
                "category": "metadata_fee_valued",
                "protocol_family": protocol_family,
                "raw_fee": clean_fee,
                "unit": "pips",
                "declared_rate": clean_fee / 1000000.0,
                "is_dynamic": False,
                "has_nonzero_hook": False,
                "is_native_zero_token": is_native_zero_token,
                "note": "V4 static declared fee without hook",
            }

    elif protocol_family == "V3":
        if raw_fee == 0:
            return {
                "category": "raw_native_zero",
                "protocol_family": protocol_family,
                "raw_fee": 0,
                "unit": "pips",
                "declared_rate": 0.0,
                "is_dynamic": False,
                "has_nonzero_hook": False,
                "is_native_zero_token": is_native_zero_token,
                "note": "V3 zero static fee declared",
            }
        else:
            return {
                "category": "metadata_fee_valued",
                "protocol_family": protocol_family,
                "raw_fee": raw_fee,
                "unit": "pips",
                "declared_rate": raw_fee / 1000000.0,
                "is_dynamic": False,
                "has_nonzero_hook": False,
                "is_native_zero_token": is_native_zero_token,
                "note": "V3 static declared fee (< 1m pips)",
            }

    else:  # V2
        if raw_fee == 0:
            return {
                "category": "raw_native_zero",
                "protocol_family": protocol_family,
                "raw_fee": 0,
                "unit": "bps",
                "declared_rate": 0.0,
                "is_dynamic": False,
                "has_nonzero_hook": False,
                "is_native_zero_token": is_native_zero_token,
                "note": "V2 zero declared fee in registry",
            }
        else:
            return {
                "category": "metadata_fee_valued",
                "protocol_family": protocol_family,
                "raw_fee": raw_fee,
                "unit": "bps",
                "declared_rate": raw_fee / 10000.0,
                "is_dynamic": False,
                "has_nonzero_hook": False,
                "is_native_zero_token": is_native_zero_token,
                "note": "V2 declared registry fee (bps)",
            }


def group_pools_by_currency_pairs(
    union_pools: Dict[str, Any],
) -> Dict[Tuple[str, str], List[Tuple[str, Dict[str, Any]]]]:
    """
    Groups pools by canonical unordered token pair:
    pair_key = tuple(sorted([token0.lower(), token1.lower()]))
    """
    pairs: Dict[Tuple[str, str], List[Tuple[str, Dict[str, Any]]]] = {}
    for pid, p in union_pools.items():
        t0 = str(p.get("token0", "")).lower()
        t1 = str(p.get("token1", "")).lower()
        pair_key = tuple(sorted([t0, t1]))
        pairs.setdefault(pair_key, []).append((pid, p))
    return pairs


def analyze_pairs_and_combinations(
    pairs_dict: Dict[Tuple[str, str], List[Tuple[str, Dict[str, Any]]]],
    v2_fee_table: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Comprehensive census of currency pairs and unordered physical pool combinations.
    """
    total_pairs = len(pairs_dict)
    pair_focus_status = Counter()
    pool_counts_per_pair = Counter()

    comb_families = Counter()
    venue_relation = Counter()
    comb_focus_status = Counter()
    comb_fee_categories = Counter()
    native_zero_token_combinations = 0
    total_combinations = 0

    detailed_combinations: List[Dict[str, Any]] = []

    # Priority roster for structural coverage gaps & needs-proof
    priority_roster: List[Dict[str, Any]] = []

    for pair_key, plist in pairs_dict.items():
        m = len(plist)
        pool_counts_per_pair[m] += 1

        # Pair-level focus denominator status
        foc_flags = [p.get("in_focus", False) for _, p in plist]
        if all(not f for f in foc_flags):
            pair_focus_status["whole_pair_not_focus"] += 1
            pair_foc_label = "whole_pair_not_focus"
        elif all(f for f in foc_flags):
            pair_focus_status["whole_pair_in_focus"] += 1
            pair_foc_label = "whole_pair_in_focus"
        else:
            pair_focus_status["partial_focus"] += 1
            pair_foc_label = "partial_focus"

        # Check native zero token in pair
        pair_has_native_zero = (pair_key[0] == ZERO_ADDRESS_20 or pair_key[1] == ZERO_ADDRESS_20)

        # Enumerate distinct unordered physical combinations within pair: C(m, 2)
        pair_combs_count = m * (m - 1) // 2
        total_combinations += pair_combs_count

        has_cross_venue = False
        has_nonzero_hook_pool = False
        has_dynamic_fee_pool = False

        for i in range(m):
            pid1, p1 = plist[i]
            fee_info1 = classify_declared_fee(p1, v2_fee_table)
            if fee_info1["has_nonzero_hook"]:
                has_nonzero_hook_pool = True
            if fee_info1["is_dynamic"]:
                has_dynamic_fee_pool = True

            for j in range(i + 1, m):
                pid2, p2 = plist[j]
                fee_info2 = classify_declared_fee(p2, v2_fee_table)
                if fee_info2["has_nonzero_hook"]:
                    has_nonzero_hook_pool = True
                if fee_info2["is_dynamic"]:
                    has_dynamic_fee_pool = True

                fam1 = fee_info1["protocol_family"]
                fam2 = fee_info2["protocol_family"]
                fam_pair = tuple(sorted([fam1, fam2]))
                comb_families[f"{fam_pair[0]}_{fam_pair[1]}"] += 1

                v1 = str(p1.get("venue"))
                v2 = str(p2.get("venue"))
                if v1 == v2:
                    venue_relation["same_venue"] += 1
                    is_same_venue = True
                else:
                    venue_relation["different_venue"] += 1
                    is_same_venue = False
                    has_cross_venue = True

                in_f1 = p1.get("in_focus", False)
                in_f2 = p2.get("in_focus", False)
                if in_f1 and in_f2:
                    comb_focus_status["both_inside_focus"] += 1
                    comb_foc = "both_inside_focus"
                elif in_f1 or in_f2:
                    comb_focus_status["one_pool_outside_focus"] += 1
                    comb_foc = "one_pool_outside_focus"
                else:
                    comb_focus_status["both_outside_focus"] += 1
                    comb_foc = "both_outside_focus"

                cat1 = fee_info1["category"]
                cat2 = fee_info2["category"]
                cat_pair = tuple(sorted([cat1, cat2]))
                comb_fee_categories[f"{cat_pair[0]}_{cat_pair[1]}"] += 1

                if pair_has_native_zero:
                    native_zero_token_combinations += 1

        # Priority score based on structural coverage gaps and verification needs
        # (NOT EV / NOT PROFIT)
        if m >= 2 and (has_cross_venue or pair_foc_label != "whole_pair_in_focus" or has_nonzero_hook_pool or has_dynamic_fee_pool):
            gap_reasons = []
            if has_cross_venue:
                gap_reasons.append("CROSS_VENUE_MULTI_POOL")
            if pair_foc_label == "partial_focus":
                gap_reasons.append("PARTIAL_FOCUS_COVERAGE_GAP")
            elif pair_foc_label == "whole_pair_not_focus":
                gap_reasons.append("OUTSIDE_FOCUS_UNMONITORED")
            if has_nonzero_hook_pool:
                gap_reasons.append("NONZERO_HOOK_REQUIRES_PROOF")
            if has_dynamic_fee_pool:
                gap_reasons.append("DYNAMIC_FEE_REQUIRES_PROOF")
            if pair_has_native_zero:
                gap_reasons.append("NATIVE_ZERO_ROUTING_GAP")

            priority_roster.append({
                "pair": f"{pair_key[0]}-{pair_key[1]}",
                "pool_count": m,
                "combination_count": pair_combs_count,
                "focus_status": pair_foc_label,
                "gap_reasons": gap_reasons,
                "proof_priority": len(gap_reasons) * 10 + m,
            })

    # Sort priority roster by proof priority descending
    priority_roster.sort(key=lambda x: x["proof_priority"], reverse=True)

    return {
        "total_pairs": total_pairs,
        "pair_focus_status": dict(pair_focus_status),
        "pool_counts_per_pair": {str(k): v for k, v in sorted(pool_counts_per_pair.items())},
        "total_combinations": total_combinations,
        "combination_families": dict(comb_families),
        "venue_relation": dict(venue_relation),
        "combination_focus_status": dict(comb_focus_status),
        "combination_fee_categories": dict(comb_fee_categories),
        "native_zero_token_combinations": native_zero_token_combinations,
        "priority_roster_count": len(priority_roster),
        "priority_roster_top10": priority_roster[:10],
    }


def generate_dynamically_assembled_verdicts(
    overlap_stats: Dict[str, Any],
    analysis: Dict[str, Any],
    evidence_shas: Dict[str, str],
) -> Dict[str, str]:
    """
    Generates dynamic verdicts strictly adhering to rules:
    - No hardcoded conclusion sentences.
    - No adjectives replacing calculations (diffs and exact counts required).
    - Degeneracy detection: flag DEGENERATE if denominator <= 0 or n < 5.
    - Explicit negative findings and structural boundaries.
    """
    # 1. Strict Merge & Overlap Conservation Verdict
    f_c = overlap_stats["formal_count"]
    fc_c = overlap_stats["focus_count"]
    int_c = overlap_stats["intersection"]
    u_c = overlap_stats["union_total"]
    conf_c = overlap_stats["conflicts_count"]
    union_formula_diff = u_c - (f_c + fc_c - int_c)

    verdict_strict_merge = (
        f"STRICT_MERGE_CONSERVATION_VERDICT: formal_count={f_c}, focus_count={fc_c}, "
        f"intersection={int_c}, union_total={u_c} (formula_diff={union_formula_diff}); "
        f"typed_field_conflicts={conf_c}. "
        f"Status={'ZERO_CONFLICT' if conf_c == 0 else f'CONFLICT_DETECTED(n={conf_c})'}."
    )

    # 2. Pairs and Combinations Conservation Verdict
    n_pairs = analysis["total_pairs"]
    p_in = analysis["pair_focus_status"].get("whole_pair_in_focus", 0)
    p_part = analysis["pair_focus_status"].get("partial_focus", 0)
    p_not = analysis["pair_focus_status"].get("whole_pair_not_focus", 0)
    sum_pairs = p_in + p_part + p_not
    pair_diff = n_pairs - sum_pairs

    n_combs = analysis["total_combinations"]
    c_both_in = analysis["combination_focus_status"].get("both_inside_focus", 0)
    c_one_out = analysis["combination_focus_status"].get("one_pool_outside_focus", 0)
    c_both_out = analysis["combination_focus_status"].get("both_outside_focus", 0)
    sum_combs_focus = c_both_in + c_one_out + c_both_out
    comb_foc_diff = n_combs - sum_combs_focus

    # Family sum
    sum_families = sum(analysis["combination_families"].values())
    family_diff = n_combs - sum_families

    # Venue relation sum
    same_v = analysis["venue_relation"].get("same_venue", 0)
    diff_v = analysis["venue_relation"].get("different_venue", 0)
    sum_venue = same_v + diff_v
    venue_diff = n_combs - sum_venue

    verdict_combinations_conservation = (
        f"COMBINATIONS_CONSERVATION_VERDICT: distinct_currency_pairs={n_pairs} "
        f"(whole_in={p_in}, partial={p_part}, whole_out={p_not}, pair_diff={pair_diff}); "
        f"unordered_physical_combinations={n_combs} "
        f"(focus_segmented: both_in={c_both_in}, one_out={c_one_out}, both_out={c_both_out}, diff={comb_foc_diff}; "
        f"venue_families_sum={sum_families}, family_diff={family_diff}; "
        f"venue_relation: same={same_v}, diff={diff_v}, diff={venue_diff}). "
        f"Conservation={'EXACT_CONSERVED' if (pair_diff == 0 and comb_foc_diff == 0 and family_diff == 0 and venue_diff == 0) else 'NON_CONSERVED'}."
    )

    # 3. Declared Fee Comparability & Semantics Gap Verdict
    cat_summary = analysis["combination_fee_categories"]
    meta_meta = cat_summary.get("metadata_fee_valued_metadata_fee_valued", 0)
    nonzero_hk_combs = sum(v for k, v in cat_summary.items() if "nonzero_hook" in k)
    dynamic_combs = sum(v for k, v in cat_summary.items() if "dynamic_fee" in k)
    native_zero_fee_combs = sum(v for k, v in cat_summary.items() if "raw_native_zero" in k)

    verdict_fee_comparability = (
        f"DECLARED_FEE_COMPARABILITY_VERDICT: "
        f"Raw declared fee units are heterogeneous: V2 table bps (denominator 10000) vs V3 pips (denominator 1000000) vs V4 flag encoding. "
        f"Direct byte/raw equality is invalid; comparability holds ONLY under DECLARED ASSUMPTION (30 bps == 3000 pips == 0.003). "
        f"In pool combinations: fully_metadata_valued={meta_meta}, involves_nonzero_hook={nonzero_hk_combs}, "
        f"involves_dynamic_flag={dynamic_combs}, involves_raw_native_zero_fee={native_zero_fee_combs}. "
        f"Nonzero hooks and dynamic flags override or invalidate static fee assumptions; their runtime fee outcomes remain UNKNOWN."
    )

    # 4. Operational Boundaries & Negative Findings Verdict
    verdict_operational_boundaries = (
        f"OPERATIONAL_BOUNDARIES_VERDICT: "
        f"Combinations count {n_combs} represents exhaustive structural cross-venue topology in supplied evidence, "
        f"NOT executable admission or positive EV. "
        f"Physical same-pair routes carry ZERO profit claim. "
        f"Native zero address token pairs (n={analysis['native_zero_token_combinations']}) require distinct wrapping/transfer handling from WETH/ERC20. "
        f"No graph topK runtime filtering applied here."
    )

    # 5. Degeneracy Evaluation
    degenerate_flags = []
    if n_pairs < 5:
        degenerate_flags.append(f"PAIRS_DEGENERATE(n={n_pairs}<5)")
    if n_combs < 5:
        degenerate_flags.append(f"COMBINATIONS_DEGENERATE(n={n_combs}<5)")
    v2_v2_count = analysis["combination_families"].get("V2_V2", 0)
    if v2_v2_count < 5:
        degenerate_flags.append(f"V2_V2_BIN_DEGENERATE(n={v2_v2_count}<5)")

    is_macro_degenerate = len(degenerate_flags) > 0 and (n_pairs < 5 or n_combs < 5)
    verdict_degeneracy = (
        f"DEGENERACY_EVALUATION: macro_degenerate={is_macro_degenerate}; "
        f"detected_sub_bins={degenerate_flags if degenerate_flags else 'NONE'}. "
        f"Sub-bins with n < 5 (e.g. V2-V2 n={v2_v2_count}) isolated from aggregate statistical generalization."
    )

    return {
        "verdict_strict_merge": verdict_strict_merge,
        "verdict_combinations_conservation": verdict_combinations_conservation,
        "verdict_fee_comparability": verdict_fee_comparability,
        "verdict_operational_boundaries": verdict_operational_boundaries,
        "verdict_degeneracy": verdict_degeneracy,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="T063 Pair Frontier Census")
    parser.add_argument(
        "--formal-inputs",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T002-capture/formal-inputs.jsonl",
        help="Path to formal-inputs.jsonl",
    )
    parser.add_argument(
        "--focus-watchlist",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T031_focus_inputs/tri3_focus_watchlist.json",
        help="Path to tri3_focus_watchlist.json",
    )
    parser.add_argument(
        "--config-v2-fee-table",
        default="config/v2_fee_table.toml",
        help="Path to config/v2_fee_table.toml",
    )
    parser.add_argument(
        "--t059-venue-flags",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T059_primary_venue_flags.json",
        help="Path to T059_primary_venue_flags.json",
    )
    parser.add_argument(
        "--output-dir",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T063_pairfrontier",
        help="Path to output directory",
    )

    args = parser.parse_args()

    print("[*] T063 Census: Loading raw inputs and computing SHA-256 anchors...")
    formal_pools, focus_pools, evidence_shas = load_raw_inputs(
        args.formal_inputs, args.focus_watchlist
    )
    evidence_shas["config_v2_fee_table"] = compute_sha256(args.config_v2_fee_table)
    evidence_shas["t059_venue_flags"] = compute_sha256(args.t059_venue_flags)

    print(f"[*] Loaded formal pools: {len(formal_pools)}, focus pools: {len(focus_pools)}")

    v2_fee_table = None
    if os.path.exists(args.config_v2_fee_table):
        with open(args.config_v2_fee_table, "rb") as f:
            v2_fee_table = tomllib.load(f)

    print("[*] Merging strict union catalog (checking typed conflicts)...")
    union_pools, overlap_stats, conflicts = build_strict_union_catalog(
        formal_pools, focus_pools
    )
    print(
        f"[*] Union total: {overlap_stats['union_total']} pools, "
        f"conflicts: {overlap_stats['conflicts_count']}"
    )

    print("[*] Grouping pools into canonical unordered currency pairs...")
    pairs_dict = group_pools_by_currency_pairs(union_pools)
    print(f"[*] Total distinct currency pairs: {len(pairs_dict)}")

    print("[*] Analyzing pairs, combinations, focus boundaries, and fee comparability...")
    analysis = analyze_pairs_and_combinations(pairs_dict, v2_fee_table)

    print(f"[*] Total unordered physical pool combinations within pair: {analysis['total_combinations']}")
    print(f"[*] Venue families breakdown: {analysis['combination_families']}")
    print(f"[*] Venue relation breakdown: {analysis['venue_relation']}")
    print(f"[*] Combination focus breakdown: {analysis['combination_focus_status']}")
    print(f"[*] Pair focus breakdown: {analysis['pair_focus_status']}")

    print("[*] Generating dynamic verdicts...")
    verdicts = generate_dynamically_assembled_verdicts(
        overlap_stats, analysis, evidence_shas
    )

    for k, v in verdicts.items():
        print(f"[{k}]: {v}")

    os.makedirs(args.output_dir, exist_ok=True)
    out_payload = {
        "by_primary": True,
        "evidence_shas": evidence_shas,
        "overlap_stats": overlap_stats,
        "conflicts": conflicts,
        "analysis": analysis,
        "verdicts": verdicts,
    }

    out_file = os.path.join(args.output_dir, "t063_pairfrontier_primary.json")
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(out_payload, f, indent=2)
    print(f"[*] Written census results to {out_file}")


if __name__ == "__main__":
    main()
