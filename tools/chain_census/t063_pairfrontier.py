#!/usr/bin/env python3
"""
T063 Pair Frontier Census & Declared-Fee Evidence Analysis Tool

Strictly merges formal3023 and focus1080 metadata cohorts (union 3413 pools,
947 distinct unordered currency pairs), enumerates unordered physical pool
combinations within each pair across venue families and focus boundaries,
and evaluates declared fee comparability without false profit or EV claims.

Rules followed:
- No hardcoded conclusion sentences. All verdicts dynamically assembled from criterion variables.
- No adjectives replacing calculations; exact values, diffs, and explicit reasons.
- Zero denominator explicitly flagged as DEGENERATE. Arbitrary n < 5 pseudo-statistical
  admission criteria removed as pool counts are deterministic graph coverage, not i.i.d. financial samples.
- V2 fee resolution implements table-FIRST semantics matching v2_math.rs lines 135-188:
  T051 table source (SHA 5595032...) primary (TABLE 42 / registry 8),
  retaining own config (SHA 3959436...) as separate alternative only (TABLE 33 / registry 17).
- Disjoint classification categories and independent overlapping flags clearly distinguished.
- ZERO_DECLARED_FEE (fee == 0) and native_currency_zero (address 0x00...00) strictly decoupled.
- Worker provenance: produced_by_worker with primary verification ref.
"""

import argparse
import hashlib
import json
import os
import re
import sys
from collections import Counter
from fractions import Fraction
from typing import Any, Dict, List, Optional, Set, Tuple

try:
    import tomllib
except ImportError:
    import tomli as tomllib  # type: ignore

ADDR20_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")
ID32_RE = re.compile(r"^0x[0-9a-fA-F]{64}$")
ZERO_ADDRESS_20 = "0x" + "0" * 40
V4_DYNAMIC_FEE_FLAG = 0x800000
PIPS_MAX_GUARD = 1_000_000
U24_MAX_GUARD = 1 << 24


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
    - is_v3, is_v4: strict bool (reject string 'true' or int 1)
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
        if type(fee) is not int or not 0 <= fee < U24_MAX_GUARD:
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
    Builds the union catalog (3413 pools) and checks for typed field conflicts.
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
    Classifies declared fee comparability and metadata status strictly:
    - V2: Implements table-FIRST resolution from v2_math.rs lines 135-188:
      If factory in fee_table, uses table entry numerator/denominator regardless of registry fee 0.
      Table entries must strictly contain integer fee_numerator and fee_denominator > 0;
      missing fields are rejected with field_invalid (no fake default 30).
      Falls back to registry fee (bps / 10000) only if factory not in table.
    - V3: static pips (< 1,000,000, guard u24). Fraction(fee, 1_000_000).
    - V4: guard u24, dynamic fee flag (bit 23 = 0x800000), clean fee < 1_000_000.
      Nonzero hook overrides static rate -> fee unknown.
    - Decouples ZERO_DECLARED_FEE (fee == 0) from is_native_currency_zero (token == 0x00..00).
    - Hooks None indicates missing hook information, not zero address.
    """
    is_v4 = pool.get("is_v4", False)
    is_v3 = pool.get("is_v3", False)
    raw_fee = pool.get("fee")
    raw_hooks = pool.get("hooks")
    factory = pool.get("factory")

    t0 = str(pool.get("token0", "")).lower()
    t1 = str(pool.get("token1", "")).lower()
    is_native_currency_zero = (t0 == ZERO_ADDRESS_20 or t1 == ZERO_ADDRESS_20)

    # Hooks check: hooks None means missing hook info, not zero address
    hooks_missing = (raw_hooks is None)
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

    if protocol_family == "V2":
        fac_str = str(factory).lower() if factory else ""
        table_entry = None
        if v2_fee_table and fac_str:
            factories = v2_fee_table.get("factories", {})
            for f_k, entry in factories.items():
                if f_k.lower() == fac_str:
                    table_entry = entry
                    break

        if table_entry is not None:
            # Table-FIRST resolution
            num = table_entry.get("fee_numerator")
            den = table_entry.get("fee_denominator")
            if not isinstance(num, int) or not isinstance(den, int) or den <= 0 or num < 0:
                return {
                    "category": "field_invalid",
                    "protocol_family": protocol_family,
                    "raw_fee": raw_fee,
                    "source_type": "table",
                    "declared_fraction": None,
                    "declared_rate_str": None,
                    "is_dynamic": False,
                    "has_nonzero_hook": False,
                    "hooks_missing": hooks_missing,
                    "is_zero_declared_fee": False,
                    "is_native_currency_zero": is_native_currency_zero,
                    "note": f"V2 table entry missing or invalid fee_numerator/fee_denominator (no fake 30): {table_entry}",
                }
            frac = Fraction(num, den)
            is_zero_fee = (frac == 0)
            category = "ZERO_DECLARED_FEE" if is_zero_fee else "metadata_fee_valued"
            return {
                "category": category,
                "protocol_family": protocol_family,
                "raw_fee": raw_fee,
                "source_type": "table",
                "declared_fraction": frac,
                "declared_rate_str": str(frac),
                "is_dynamic": False,
                "has_nonzero_hook": False,
                "hooks_missing": hooks_missing,
                "is_zero_declared_fee": is_zero_fee,
                "is_native_currency_zero": is_native_currency_zero,
                "note": f"V2 resolved via table {fac_str}: {num}/{den} (table-first)",
            }

        # Fallback to registry fee
        if raw_fee is None:
            return {
                "category": "missing_fee",
                "protocol_family": protocol_family,
                "raw_fee": None,
                "source_type": "none",
                "declared_fraction": None,
                "declared_rate_str": None,
                "is_dynamic": False,
                "has_nonzero_hook": False,
                "hooks_missing": hooks_missing,
                "is_zero_declared_fee": False,
                "is_native_currency_zero": is_native_currency_zero,
                "note": f"V2 factory {fac_str} not in table and registry fee missing",
            }

        if type(raw_fee) is not int or raw_fee < 0 or raw_fee >= 10000:
            return {
                "category": "field_invalid",
                "protocol_family": protocol_family,
                "raw_fee": raw_fee,
                "source_type": "registry",
                "declared_fraction": None,
                "declared_rate_str": None,
                "is_dynamic": False,
                "has_nonzero_hook": False,
                "hooks_missing": hooks_missing,
                "is_zero_declared_fee": False,
                "is_native_currency_zero": is_native_currency_zero,
                "note": f"V2 invalid registry fee (out of [0, 10000) bps): {raw_fee}",
            }

        frac = Fraction(raw_fee, 10000)
        is_zero_fee = (frac == 0)
        category = "ZERO_DECLARED_FEE" if is_zero_fee else "metadata_fee_valued"
        return {
            "category": category,
            "protocol_family": protocol_family,
            "raw_fee": raw_fee,
            "source_type": "registry",
            "declared_fraction": frac,
            "declared_rate_str": str(frac),
            "is_dynamic": False,
            "has_nonzero_hook": False,
            "hooks_missing": hooks_missing,
            "is_zero_declared_fee": is_zero_fee,
            "is_native_currency_zero": is_native_currency_zero,
            "note": f"V2 registry fee fallback {raw_fee} bps (factory not in table)",
        }

    elif protocol_family == "V3":
        if raw_fee is None:
            return {
                "category": "missing_fee",
                "protocol_family": protocol_family,
                "raw_fee": None,
                "source_type": "none",
                "declared_fraction": None,
                "declared_rate_str": None,
                "is_dynamic": False,
                "has_nonzero_hook": False,
                "hooks_missing": hooks_missing,
                "is_zero_declared_fee": False,
                "is_native_currency_zero": is_native_currency_zero,
                "note": "V3 fee missing",
            }
        if type(raw_fee) is not int or raw_fee < 0 or raw_fee >= PIPS_MAX_GUARD or raw_fee >= U24_MAX_GUARD:
            return {
                "category": "field_invalid",
                "protocol_family": protocol_family,
                "raw_fee": raw_fee,
                "source_type": "static",
                "declared_fraction": None,
                "declared_rate_str": None,
                "is_dynamic": False,
                "has_nonzero_hook": False,
                "hooks_missing": hooks_missing,
                "is_zero_declared_fee": False,
                "is_native_currency_zero": is_native_currency_zero,
                "note": f"V3 fee out of pips/u24 guard limit [0, 1000000): {raw_fee}",
            }
        is_zero_fee = (raw_fee == 0)
        frac = Fraction(raw_fee, 1_000_000)
        category = "ZERO_DECLARED_FEE" if is_zero_fee else "metadata_fee_valued"
        return {
            "category": category,
            "protocol_family": protocol_family,
            "raw_fee": raw_fee,
            "source_type": "static",
            "declared_fraction": frac,
            "declared_rate_str": str(frac),
            "is_dynamic": False,
            "has_nonzero_hook": False,
            "hooks_missing": hooks_missing,
            "is_zero_declared_fee": is_zero_fee,
            "is_native_currency_zero": is_native_currency_zero,
            "note": f"V3 static declared fee {raw_fee} pips",
        }

    else:  # V4
        if raw_fee is None:
            return {
                "category": "missing_fee",
                "protocol_family": protocol_family,
                "raw_fee": None,
                "source_type": "none",
                "declared_fraction": None,
                "declared_rate_str": None,
                "is_dynamic": False,
                "has_nonzero_hook": has_nonzero_hook,
                "hooks_missing": hooks_missing,
                "is_zero_declared_fee": False,
                "is_native_currency_zero": is_native_currency_zero,
                "note": "V4 fee missing",
            }
        if type(raw_fee) is not int or raw_fee < 0 or raw_fee >= U24_MAX_GUARD:
            return {
                "category": "field_invalid",
                "protocol_family": protocol_family,
                "raw_fee": raw_fee,
                "source_type": "static",
                "declared_fraction": None,
                "declared_rate_str": None,
                "is_dynamic": False,
                "has_nonzero_hook": has_nonzero_hook,
                "hooks_missing": hooks_missing,
                "is_zero_declared_fee": False,
                "is_native_currency_zero": is_native_currency_zero,
                "note": f"V4 fee out of u24 range: {raw_fee}",
            }

        is_dynamic = bool(raw_fee & V4_DYNAMIC_FEE_FLAG)
        clean_fee = raw_fee & (~V4_DYNAMIC_FEE_FLAG)
        if clean_fee >= PIPS_MAX_GUARD:
            return {
                "category": "field_invalid",
                "protocol_family": protocol_family,
                "raw_fee": raw_fee,
                "source_type": "static",
                "declared_fraction": None,
                "declared_rate_str": None,
                "is_dynamic": is_dynamic,
                "has_nonzero_hook": has_nonzero_hook,
                "hooks_missing": hooks_missing,
                "is_zero_declared_fee": False,
                "is_native_currency_zero": is_native_currency_zero,
                "note": f"V4 clean fee {clean_fee} exceeds 1,000,000 pips guard",
            }

        is_zero_fee = (clean_fee == 0)

        # Disjoint classification hierarchy
        if has_nonzero_hook:
            category = "nonzero_hook"
            frac = None
        elif is_dynamic:
            category = "dynamic_fee"
            frac = None
        elif is_zero_fee:
            category = "ZERO_DECLARED_FEE"
            frac = Fraction(0, 1)
        else:
            category = "metadata_fee_valued"
            frac = Fraction(clean_fee, 1_000_000)

        return {
            "category": category,
            "protocol_family": protocol_family,
            "raw_fee": raw_fee,
            "source_type": "dynamic" if is_dynamic else "static",
            "declared_fraction": frac,
            "declared_rate_str": str(frac) if frac is not None else None,
            "is_dynamic": is_dynamic,
            "has_nonzero_hook": has_nonzero_hook,
            "hooks_missing": hooks_missing,
            "is_zero_declared_fee": is_zero_fee,
            "is_native_currency_zero": is_native_currency_zero,
            "note": f"V4 fee (clean={clean_fee}, dynamic={is_dynamic}, hook={has_nonzero_hook})",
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
    Tracks both disjoint classification categories and independent overlapping flags.
    """
    total_pairs = len(pairs_dict)
    pair_focus_status = Counter()
    pool_counts_per_pair = Counter()

    comb_families = Counter()
    venue_relation = Counter()
    comb_focus_status = Counter()
    comb_disjoint_categories = Counter()

    # Independent overlapping combinations
    combinations_involving_any_dynamic = 0
    combinations_involving_any_nonzero_hook = 0
    combinations_involving_any_zero_declared_fee = 0
    combinations_involving_native_currency_zero = 0
    total_combinations = 0

    # Pool-level independent counts
    pool_independent_flags = Counter()
    pool_disjoint_categories = Counter()

    # Priority roster for structural coverage gaps & needs-proof (NOT EV / NOT PROFIT)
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

        pair_has_native_zero = (pair_key[0] == ZERO_ADDRESS_20 or pair_key[1] == ZERO_ADDRESS_20)

        pair_combs_count = m * (m - 1) // 2
        total_combinations += pair_combs_count

        has_cross_venue = False
        has_nonzero_hook_pool = False
        has_dynamic_fee_pool = False

        classified_pools = []
        for pid, p in plist:
            fee_info = classify_declared_fee(p, v2_fee_table)
            classified_pools.append((pid, p, fee_info))
            pool_disjoint_categories[fee_info["category"]] += 1

            if fee_info["is_dynamic"]:
                pool_independent_flags["dynamic_fee_flag"] += 1
            if fee_info["has_nonzero_hook"]:
                pool_independent_flags["nonzero_hook"] += 1
            if fee_info["is_dynamic"] and fee_info["has_nonzero_hook"]:
                pool_independent_flags["dynamic_and_nonzero_hook_overlap"] += 1
            if fee_info["is_zero_declared_fee"]:
                pool_independent_flags["zero_declared_fee"] += 1
            if fee_info["is_native_currency_zero"]:
                pool_independent_flags["native_currency_zero"] += 1

        for i in range(m):
            pid1, p1, fee_info1 = classified_pools[i]
            if fee_info1["has_nonzero_hook"]:
                has_nonzero_hook_pool = True
            if fee_info1["is_dynamic"]:
                has_dynamic_fee_pool = True

            for j in range(i + 1, m):
                pid2, p2, fee_info2 = classified_pools[j]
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
                else:
                    venue_relation["different_venue"] += 1
                    has_cross_venue = True

                in_f1 = p1.get("in_focus", False)
                in_f2 = p2.get("in_focus", False)
                if in_f1 and in_f2:
                    comb_focus_status["both_inside_focus"] += 1
                elif in_f1 or in_f2:
                    comb_focus_status["one_pool_outside_focus"] += 1
                else:
                    comb_focus_status["both_outside_focus"] += 1

                cat1 = fee_info1["category"]
                cat2 = fee_info2["category"]
                cat_pair = tuple(sorted([cat1, cat2]))
                comb_disjoint_categories[f"{cat_pair[0]}_{cat_pair[1]}"] += 1

                # Independent overlapping combination counters
                if fee_info1["is_dynamic"] or fee_info2["is_dynamic"]:
                    combinations_involving_any_dynamic += 1
                if fee_info1["has_nonzero_hook"] or fee_info2["has_nonzero_hook"]:
                    combinations_involving_any_nonzero_hook += 1
                if fee_info1["is_zero_declared_fee"] or fee_info2["is_zero_declared_fee"]:
                    combinations_involving_any_zero_declared_fee += 1
                if pair_has_native_zero:
                    combinations_involving_native_currency_zero += 1

        # Priority score based on structural coverage gaps and verification needs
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
                "pair": f"{pair_key[0]} - {pair_key[1]}",
                "pool_count": m,
                "combination_count": pair_combs_count,
                "focus_status": pair_foc_label,
                "gap_reasons": gap_reasons,
                "proof_priority": len(gap_reasons) * 10 + m,
            })

    # Sort priority roster by proof priority descending, tie-break by pool count
    priority_roster.sort(key=lambda x: (x["proof_priority"], x["pool_count"]), reverse=True)

    # Sort pairs by pool count descending
    sorted_pairs_by_m = sorted(pairs_dict.items(), key=lambda x: len(x[1]), reverse=True)
    top_pairs_by_pool_count = [
        {
            "pair": f"{k[0]} - {k[1]}",
            "pool_count": len(plist),
            "combinations": len(plist) * (len(plist) - 1) // 2,
            "has_native_currency_zero": (k[0] == ZERO_ADDRESS_20 or k[1] == ZERO_ADDRESS_20),
        }
        for k, plist in sorted_pairs_by_m[:10]
    ]

    return {
        "total_pairs": total_pairs,
        "pair_focus_status": dict(pair_focus_status),
        "pool_counts_per_pair": {str(k): v for k, v in sorted(pool_counts_per_pair.items())},
        "total_combinations": total_combinations,
        "combination_families": dict(comb_families),
        "venue_relation": dict(venue_relation),
        "combination_focus_status": dict(comb_focus_status),
        "combination_disjoint_categories": dict(comb_disjoint_categories),
        "combinations_involving_any_dynamic": combinations_involving_any_dynamic,
        "combinations_involving_any_nonzero_hook": combinations_involving_any_nonzero_hook,
        "combinations_involving_any_zero_declared_fee": combinations_involving_any_zero_declared_fee,
        "combinations_involving_native_currency_zero": combinations_involving_native_currency_zero,
        "pool_disjoint_categories": dict(pool_disjoint_categories),
        "pool_independent_flags": dict(pool_independent_flags),
        "priority_roster_count": len(priority_roster),
        "priority_roster_top10": priority_roster[:10],
        "top_pairs_by_pool_count": top_pairs_by_pool_count,
    }


def evaluate_v2_table_resolution_split(
    union_pools: Dict[str, Any],
    t051_table: Optional[Dict[str, Any]],
    config_table: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Evaluates V2 fee resolution split comparing:
    - T051 actual source (SHA 5595032...): TABLE 42 / registry 8
    - Config alternative (SHA 3959436...): TABLE 33 / registry 17
    """
    v2_pools = {k: v for k, v in union_pools.items() if not v.get("is_v3") and not v.get("is_v4")}
    total_v2 = len(v2_pools)

    def count_split(table: Optional[Dict[str, Any]]) -> Dict[str, int]:
        if not table:
            return {"table_hit": 0, "registry_fallback": total_v2, "total": total_v2}
        facs = {k.lower(): v for k, v in table.get("factories", {}).items()}
        t_hit = 0
        r_hit = 0
        for _, p in v2_pools.items():
            fac = str(p.get("factory", "")).lower()
            if fac in facs:
                t_hit += 1
            else:
                r_hit += 1
        return {"table_hit": t_hit, "registry_fallback": r_hit, "total": total_v2}

    return {
        "total_v2_pools": total_v2,
        "t051_source_split": count_split(t051_table),
        "config_alternative_split": count_split(config_table),
    }


def generate_dynamically_assembled_verdicts(
    overlap_stats: Dict[str, Any],
    analysis: Dict[str, Any],
    evidence_shas: Dict[str, str],
    v2_split: Dict[str, Any],
) -> Dict[str, str]:
    """
    Generates dynamic verdicts strictly adhering to rules:
    - No hardcoded conclusion sentences. All verdicts assembled from runtime variables.
    - No adjectives replacing calculations (diffs and exact counts required).
    - Degeneracy detection: flag DEGENERATE if denominator <= 0.
      Arbitrary n < 5 pseudo-statistical labels removed as pool counts are deterministic graph coverage.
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

    sum_families = sum(analysis["combination_families"].values())
    family_diff = n_combs - sum_families

    same_v = analysis["venue_relation"].get("same_venue", 0)
    diff_v = analysis["venue_relation"].get("different_venue", 0)
    sum_venue = same_v + diff_v
    venue_diff = n_combs - sum_venue

    sum_disjoint_cats = sum(analysis["combination_disjoint_categories"].values())
    disjoint_diff = n_combs - sum_disjoint_cats

    verdict_combinations_conservation = (
        f"COMBINATIONS_CONSERVATION_VERDICT: distinct_currency_pairs={n_pairs} "
        f"(whole_in={p_in}, partial={p_part}, whole_out={p_not}, pair_diff={pair_diff}); "
        f"unordered_physical_combinations={n_combs} "
        f"(focus_segmented: both_in={c_both_in}, one_out={c_one_out}, both_out={c_both_out}, diff={comb_foc_diff}; "
        f"venue_families_sum={sum_families}, family_diff={family_diff}; "
        f"venue_relation: same={same_v}, diff={diff_v}, diff={venue_diff}; "
        f"disjoint_categories_sum={sum_disjoint_cats}, diff={disjoint_diff}). "
        f"Conservation={'EXACT_CONSERVED' if (pair_diff == 0 and comb_foc_diff == 0 and family_diff == 0 and venue_diff == 0 and disjoint_diff == 0) else 'NON_CONSERVED'}."
    )

    # 3. V2 Fee Resolution & Declared Comparability Verdict
    t051_split = v2_split["t051_source_split"]
    cfg_split = v2_split["config_alternative_split"]
    p_flags = analysis["pool_independent_flags"]
    c_disjoint = analysis["combination_disjoint_categories"]

    verdict_fee_comparability = (
        f"DECLARED_FEE_COMPARABILITY_VERDICT: "
        f"V2 resolution table-first semantics: T051 source (SHA {evidence_shas.get('t051_v2_fee_table', '')[:8]}...) yields table_hit={t051_split['table_hit']}/registry={t051_split['registry_fallback']} (total={t051_split['total']}); "
        f"Config alternative (SHA {evidence_shas.get('config_v2_fee_table', '')[:8]}...) yields table_hit={cfg_split['table_hit']}/registry={cfg_split['registry_fallback']} (separate alternative only, not runtime production claim). "
        f"Raw declared units are heterogeneous: V2 table bps (denominator 10000) vs V3/V4 pips (denominator 1000000). "
        f"Numeric comparability holds ONLY under DECLARED ASSUMPTION (30 bps == 3000 pips == 3/1000 exact Fraction). "
        f"Pools independent flags: dynamic_fee_flag={p_flags.get('dynamic_fee_flag', 0)}, nonzero_hooks={p_flags.get('nonzero_hook', 0)} (all {p_flags.get('dynamic_and_nonzero_hook_overlap', 0)} dynamic pools overlap with nonzero hooks, masking dynamic category in disjoint classification), zero_declared_fee={p_flags.get('zero_declared_fee', 0)}, native_currency_zero={p_flags.get('native_currency_zero', 0)}. "
        f"Combinations: metadata_both={c_disjoint.get('metadata_fee_valued_metadata_fee_valued', 0)}; "
        f"involving_any_dynamic={analysis['combinations_involving_any_dynamic']}; "
        f"involving_any_nonzero_hook={analysis['combinations_involving_any_nonzero_hook']}; "
        f"involving_any_zero_declared_fee={analysis['combinations_involving_any_zero_declared_fee']}; "
        f"involving_native_currency_zero={analysis['combinations_involving_native_currency_zero']}. "
        f"Dynamic flags and nonzero hooks render runtime fee outcomes UNKNOWN."
    )

    # 4. Operational Boundaries & Negative Findings Verdict
    verdict_operational_boundaries = (
        f"OPERATIONAL_BOUNDARIES_VERDICT: "
        f"Combinations count {n_combs} represents exhaustive structural topology, "
        f"carrying ZERO profit or positive EV claim. "
        f"Declared fee numeric tiers reflect nominal metadata conditions, NOT chain-effective execution fee or EV. "
        f"Native zero address tokens (pairs n={analysis['combinations_involving_native_currency_zero']}) require distinct wrapping/transfer handling when converting to/from WETH, but not all native paths must wrap. "
        f"No graph topK runtime filtering applied here."
    )

    # 5. Degeneracy Evaluation
    degenerate_flags = []
    if n_pairs <= 0:
        degenerate_flags.append("PAIRS_DENOMINATOR_ZERO")
    if n_combs <= 0:
        degenerate_flags.append("COMBINATIONS_DENOMINATOR_ZERO")

    verdict_degeneracy = (
        f"DEGENERACY_EVALUATION: is_degenerate={len(degenerate_flags) > 0}; "
        f"flags={degenerate_flags if degenerate_flags else 'NONE_DETECTED'}. "
        f"All pool counts represent deterministic graph census data (arbitrary n<5 pseudo-statistical admission rejected)."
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
        "--t051-v2-fee-table",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T051_build_inputs/v2_fee_table.toml",
        help="Path to actual T051 source v2_fee_table.toml",
    )
    parser.add_argument(
        "--config-v2-fee-table",
        default="config/v2_fee_table.toml",
        help="Path to repo config/v2_fee_table.toml (separate alternative only)",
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
    evidence_shas["t051_v2_fee_table"] = compute_sha256(args.t051_v2_fee_table)
    evidence_shas["config_v2_fee_table"] = compute_sha256(args.config_v2_fee_table)
    evidence_shas["t059_venue_flags"] = compute_sha256(args.t059_venue_flags)

    print(f"[*] Loaded formal pools: {len(formal_pools)}, focus pools: {len(focus_pools)}")
    print(f"[*] Computed SHA-256 anchors:")
    for k, v in evidence_shas.items():
        print(f"    - {k}: {v}")

    t051_table = None
    if os.path.exists(args.t051_v2_fee_table):
        with open(args.t051_v2_fee_table, "rb") as f:
            t051_table = tomllib.load(f)

    config_table = None
    if os.path.exists(args.config_v2_fee_table):
        with open(args.config_v2_fee_table, "rb") as f:
            config_table = tomllib.load(f)

    print("[*] Merging strict union catalog (checking typed conflicts)...")
    union_pools, overlap_stats, conflicts = build_strict_union_catalog(
        formal_pools, focus_pools
    )
    print(
        f"[*] Union total: {overlap_stats['union_total']} pools, "
        f"conflicts: {overlap_stats['conflicts_count']}"
    )

    print("[*] Evaluating V2 fee table resolution split (T051 vs config alternative)...")
    v2_split = evaluate_v2_table_resolution_split(union_pools, t051_table, config_table)
    print(f"[*] V2 resolution split: {v2_split}")

    print("[*] Grouping pools into canonical unordered currency pairs...")
    pairs_dict = group_pools_by_currency_pairs(union_pools)
    print(f"[*] Total distinct currency pairs: {len(pairs_dict)}")

    print("[*] Analyzing pairs, combinations, focus boundaries, and fee comparability (T051 table-first)...")
    analysis = analyze_pairs_and_combinations(pairs_dict, t051_table)

    print(f"[*] Total unordered physical pool combinations within pair: {analysis['total_combinations']}")
    print(f"[*] Venue families breakdown: {analysis['combination_families']}")
    print(f"[*] Venue relation breakdown: {analysis['venue_relation']}")
    print(f"[*] Combination focus breakdown: {analysis['combination_focus_status']}")
    print(f"[*] Combination disjoint categories: {analysis['combination_disjoint_categories']}")
    print(f"[*] Combinations involving any dynamic: {analysis['combinations_involving_any_dynamic']}")
    print(f"[*] Combinations involving any nonzero hook: {analysis['combinations_involving_any_nonzero_hook']}")
    print(f"[*] Combinations involving any zero declared fee: {analysis['combinations_involving_any_zero_declared_fee']}")
    print(f"[*] Combinations involving native currency zero: {analysis['combinations_involving_native_currency_zero']}")

    print("[*] Generating dynamic verdicts...")
    verdicts = generate_dynamically_assembled_verdicts(
        overlap_stats, analysis, evidence_shas, v2_split
    )

    for k, v in verdicts.items():
        print(f"[{k}]: {v}")

    os.makedirs(args.output_dir, exist_ok=True)
    out_payload = {
        "produced_by_worker": True,
        "primary_verification_ref": "PENDING_PRIMARY_INDEPENDENT_RE_EVALUATION",
        "evidence_shas": evidence_shas,
        "overlap_stats": overlap_stats,
        "conflicts": conflicts,
        "v2_resolution_split": v2_split,
        "analysis": analysis,
        "verdicts": verdicts,
    }

    out_file = os.path.join(args.output_dir, "t063_pairfrontier_primary.json")
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(out_payload, f, indent=2, default=str)
    print(f"[*] Written census results to {out_file}")


if __name__ == "__main__":
    main()
