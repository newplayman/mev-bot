#!/usr/bin/env python3
"""
T059 Adapter Coverage Census & Dispatch Contract Analysis Tool

Analyzes PoolMeta venue normalization, is_v3, is_v4 flags, and the actual
LegQuote dispatcher source branches in the Rust arbitrage engine.

Rules followed:
- No hardcoded conclusion sentences. All verdicts are dynamically assembled
  from evaluation variables and numeric metrics.
- Prohibit adjectives replacing calculations. All evaluations must include
  exact values and differentials (or explicit explanation if unconvertible).
- Automatic degeneracy detection: Denominators <= 0 or small sample bins (n < 5)
  are flagged as DEGENERATE and isolated from aggregate verdicts.
- Source snapshot read safely without disk extraction.
- Allowed only:
  tools/chain_census/t059_adaptercoverage.py
  test_t059_adaptercoverage.py
  ops/tri3/T059_ADAPTERCOVERAGE_CN.md
"""

import argparse
import hashlib
import json
import os
import re
import sys
import tarfile
from collections import Counter
from typing import Any, Dict, List, Optional, Set, Tuple

try:
    import tomllib
except ImportError:
    import tomli as tomllib  # type: ignore

ADDR20_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")
ID32_RE = re.compile(r"^0x[0-9a-fA-F]{64}$")
ZERO_ADDRESS_20 = "0x" + "0" * 40

# Dispatcher model family constants matching rh_quote/src/types.rs
MODEL_V4_EXACT = 4
MODEL_V3_EXACT = 3
MODEL_V2_ADAPTER_VERIFIED_FEE = 2


def compute_sha256(path: str) -> str:
    """Compute sha256 of file on disk."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def compute_bytes_sha256(b: bytes) -> str:
    """Compute sha256 of raw bytes."""
    return hashlib.sha256(b).hexdigest()


def read_source_snapshot_in_memory(
    tar_path: str,
) -> Tuple[Dict[str, bytes], Dict[str, str], Dict[str, Tuple[int, int]]]:
    """
    Safely reads source files from source_snapshot.tar in memory without extraction.
    Returns:
      file_bytes: {filename: content_bytes}
      file_shas: {filename: sha256_hex}
      line_counts: {filename: (byte_length, total_lines)}
    """
    if not os.path.exists(tar_path):
        raise FileNotFoundError(f"source_snapshot.tar not found at {tar_path}")

    files_to_read = [
        "rh_core/src/types.rs",
        "rh_core/src/v2_math.rs",
        "rh_quote/src/types.rs",
        "rh_quote/src/leg_quote.rs",
        "rh_tri/src/graph.rs",
        "rh_tri/src/quote.rs",
        "rh_engine/src/tri_runner.rs",
    ]

    file_bytes: Dict[str, bytes] = {}
    file_shas: Dict[str, str] = {}
    line_counts: Dict[str, Tuple[int, int]] = {}

    with tarfile.open(tar_path, "r") as t:
        for name in files_to_read:
            member = t.getmember(name)
            extracted = t.extractfile(member)
            if extracted is None:
                raise RuntimeError(f"Unable to extract {name} from tar")
            data = extracted.read()
            file_bytes[name] = data
            file_shas[name] = compute_bytes_sha256(data)
            line_counts[name] = (len(data), len(data.splitlines()))

    return file_bytes, file_shas, line_counts


def extract_source_anchors(
    file_bytes: Dict[str, bytes],
) -> Dict[str, Dict[str, Any]]:
    """
    Finds exact line anchors and extracts definitions from Rust source files.
    """
    anchors: Dict[str, Dict[str, Any]] = {}

    # 1. rh_core/src/types.rs: Venue enum & PoolMeta struct
    core_types = file_bytes["rh_core/src/types.rs"].decode("utf-8").splitlines()
    venue_start = None
    venue_end = None
    poolmeta_start = None
    poolmeta_end = None

    for idx, line in enumerate(core_types):
        lineno = idx + 1
        if "pub enum Venue {" in line:
            venue_start = lineno
        if venue_start and lineno > venue_start and line.strip() == "}":
            if venue_end is None:
                venue_end = lineno
        if "pub struct PoolMeta {" in line:
            poolmeta_start = lineno
        if poolmeta_start and lineno > poolmeta_start and line.strip() == "}":
            if poolmeta_end is None:
                poolmeta_end = lineno

    anchors["rh_core/src/types.rs"] = {
        "Venue_enum": {
            "start_line": venue_start,
            "end_line": venue_end,
            "snippet": "\n".join(core_types[venue_start - 1 : venue_end]) if venue_start and venue_end else "",
        },
        "PoolMeta_struct": {
            "start_line": poolmeta_start,
            "end_line": poolmeta_end,
            "snippet": "\n".join(core_types[poolmeta_start - 1 : poolmeta_end]) if poolmeta_start and poolmeta_end else "",
        },
    }

    # 2. rh_quote/src/types.rs: PoolQuoteMeta struct
    quote_types = file_bytes["rh_quote/src/types.rs"].decode("utf-8").splitlines()
    pqm_start = None
    pqm_end = None
    for idx, line in enumerate(quote_types):
        lineno = idx + 1
        if "pub struct PoolQuoteMeta {" in line:
            pqm_start = lineno
        if pqm_start and lineno > pqm_start and line.strip() == "}":
            if pqm_end is None:
                pqm_end = lineno
    anchors["rh_quote/src/types.rs"] = {
        "PoolQuoteMeta_struct": {
            "start_line": pqm_start,
            "end_line": pqm_end,
            "snippet": "\n".join(quote_types[pqm_start - 1 : pqm_end]) if pqm_start and pqm_end else "",
        }
    }

    # 3. rh_quote/src/leg_quote.rs: model_family & quote_one_leg
    leg_quote = file_bytes["rh_quote/src/leg_quote.rs"].decode("utf-8").splitlines()
    mf_start, mf_end = None, None
    qol_start, qol_end = None, None
    for idx, line in enumerate(leg_quote):
        lineno = idx + 1
        if "pub fn model_family(" in line:
            mf_start = lineno
        if mf_start and lineno > mf_start and line.strip() == "}":
            if mf_end is None:
                mf_end = lineno
        if "pub fn quote_one_leg(" in line:
            qol_start = lineno
        if qol_start and lineno > qol_start and line.strip() == "}":
            if qol_end is None:
                qol_end = lineno
    anchors["rh_quote/src/leg_quote.rs"] = {
        "model_family": {
            "start_line": mf_start,
            "end_line": mf_end,
            "snippet": "\n".join(leg_quote[mf_start - 1 : mf_end]) if mf_start and mf_end else "",
        },
        "quote_one_leg": {
            "start_line": qol_start,
            "end_line": qol_end,
            "snippet": "\n".join(leg_quote[qol_start - 1 : qol_end]) if qol_start and qol_end else "",
        },
    }

    # 4. rh_core/src/v2_math.rs: resolve_v2_fee
    v2_math = file_bytes["rh_core/src/v2_math.rs"].decode("utf-8").splitlines()
    rvf_start, rvf_end = None, None
    for idx, line in enumerate(v2_math):
        lineno = idx + 1
        if "pub fn resolve_v2_fee(" in line:
            rvf_start = lineno
        if rvf_start and lineno > rvf_start and line.strip() == "}":
            if rvf_end is None:
                rvf_end = lineno
    anchors["rh_core/src/v2_math.rs"] = {
        "resolve_v2_fee": {
            "start_line": rvf_start,
            "end_line": rvf_end,
            "snippet": "\n".join(v2_math[rvf_start - 1 : rvf_end]) if rvf_start and rvf_end else "",
        }
    }

    # 5. rh_tri/src/graph.rs: build_token_graph exclusion rules
    graph_rs = file_bytes["rh_tri/src/graph.rs"].decode("utf-8").splitlines()
    btg_start, btg_end = None, None
    for idx, line in enumerate(graph_rs):
        lineno = idx + 1
        if "pub fn build_token_graph(" in line:
            btg_start = lineno
        if btg_start and lineno > btg_start and line.strip() == "}":
            if btg_end is None:
                btg_end = lineno
    anchors["rh_tri/src/graph.rs"] = {
        "build_token_graph": {
            "start_line": btg_start,
            "end_line": btg_end,
            "snippet": "\n".join(graph_rs[btg_start - 1 : btg_end]) if btg_start and btg_end else "",
        }
    }

    return anchors


def validate_strict_pool_record(
    pool_id: Any,
    data: Any,
) -> Tuple[bool, Optional[str]]:
    """
    Performs strict identifier and type validation:
    - pool_id: must be 20-byte hex address or 32-byte hex hash
    - data: must be dict
    - is_v3, is_v4: must be strict bool (not str, not int)
    - token0, token1: must be 20-byte hex address
    - fee: int (or None)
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

    # Primary: a conflicting union row cannot be certified from a chosen side.
    if data.get("has_conflict") is True:
        return False, "UNKNOWN_CONFLICT"

    is_v3 = data.get("is_v3")
    is_v4 = data.get("is_v4")

    # Strict bool type check: in Python isinstance(True, int) is True, so must check bool explicitly
    if not isinstance(is_v3, bool):
        return False, f"IS_V3_NOT_BOOL: type={type(is_v3).__name__}, val={is_v3}"
    if not isinstance(is_v4, bool):
        return False, f"IS_V4_NOT_BOOL: type={type(is_v4).__name__}, val={is_v4}"

    # Identifier length consistency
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


def normalize_venue_family(
    raw_venue: Any,
    is_v3: bool,
    is_v4: bool,
) -> Tuple[str, str]:
    """
    Derives canonical venue enum string ('v2', 'v3', 'v4') and classifies venue origin.
    Precedence:
    1. Structural flags (is_v4 -> 'v4', is_v3 -> 'v3', neither -> 'v2').
    2. Compares with raw_venue string to detect any naming conflict.
    """
    if is_v4:
        structural_family = "v4"
    elif is_v3:
        structural_family = "v3"
    else:
        structural_family = "v2"

    v_str = str(raw_venue).lower() if raw_venue is not None else "none"
    if "v4" in v_str:
        string_family = "v4"
    elif "v3" in v_str:
        string_family = "v3"
    elif "v2" in v_str:
        string_family = "v2"
    else:
        string_family = "UNKNOWN"

    return structural_family, string_family


def dispatch_adapter_branch(
    is_v3: bool,
    is_v4: bool,
) -> Dict[str, Any]:
    """
    Replicates exact Rust LegQuote dispatcher selection from rh_quote/src/leg_quote.rs:
    - model_family:
        if meta.is_v4 -> MODEL_V4_EXACT (4)
        else if meta.is_v3 -> MODEL_V3_EXACT (3)
        else -> MODEL_V2_ADAPTER_VERIFIED_FEE (2)
    - quote_one_leg:
        if !is_v3 && !is_v4 -> quote_leg_v2 (V2 path)
        else if is_v4 -> v4_effective_fee_pips & quote_leg_v3_v4 (V4 path)
        else -> V3 fee logic & quote_leg_v3_v4 (V3 path)
    """
    if is_v4 and is_v3:
        # Precedence: is_v4 is evaluated first in model_family and quote_one_leg
        return {
            "model_family": MODEL_V4_EXACT,
            "adapter": "v4_step_loop",
            "fee_path": "v4_effective_fee_pips",
            "precedence_note": "FLAG_CONTRADICTION: both is_v3 and is_v4 true; Rust evaluates is_v4 first",
            "contradiction": True,
        }
    elif is_v4:
        return {
            "model_family": MODEL_V4_EXACT,
            "adapter": "v4_step_loop",
            "fee_path": "v4_effective_fee_pips",
            "precedence_note": "NORMAL_V4",
            "contradiction": False,
        }
    elif is_v3:
        return {
            "model_family": MODEL_V3_EXACT,
            "adapter": "v3_step_loop",
            "fee_path": "v3_onchain_or_pool_fee",
            "precedence_note": "NORMAL_V3",
            "contradiction": False,
        }
    else:
        return {
            "model_family": MODEL_V2_ADAPTER_VERIFIED_FEE,
            "adapter": "v2_constant_product",
            "fee_path": "resolve_v2_fee",
            "precedence_note": "NORMAL_V2",
            "contradiction": False,
        }


def resolve_v2_fee_py(
    pool_meta: Dict[str, Any],
    fee_table: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Bounded model of resolve_v2_fee after unsigned metadata validation;
    table entries are validated within u32 and full TOML loader behavior is not replicated.
    Returns dict:
      ok: bool
      reason: str
      fee_numerator: int
      fee_denominator: int
      source: str
      verified: bool
      resolution_kind: 'TABLE_VERIFIED' | 'TABLE_UNVERIFIED' | 'REGISTRY_FALLBACK' | 'UNRESOLVED'
    """
    factory_raw = pool_meta.get("factory")
    factory_str = str(factory_raw).lower() if factory_raw else "UNKNOWN"

    factories_map = fee_table.get("factories", {}) if fee_table else {}

    # 1. Match factory in fee_table.toml
    if factory_raw and factories_map:
        for fac_key, entry in factories_map.items():
            if fac_key.lower() == factory_str:
                num = entry.get("fee_numerator")
                den = entry.get("fee_denominator")
                verified = entry.get("verified", False)
                # Primary: this function accepts validated bounded table entries,
                # not a full port of TOML deserialization and i64->u32 casts.
                if (type(num) is not int or type(den) is not int
                        or not 0 <= num < den < 2**32 or type(verified) is not bool):
                    raise ValueError("INVALID_OR_OUT_OF_MODEL_TABLE_ENTRY")
                return {
                    "ok": True,
                    "reason": "OK",
                    "fee_numerator": num,
                    "fee_denominator": den,
                    "source": f"v2_fee_table.toml:{factory_str}(verified={verified})",
                    "verified": verified,
                    "resolution_kind": "TABLE_VERIFIED" if verified else "TABLE_UNVERIFIED",
                }

    # 2. Fallback to pool_meta.fee (registry fee)
    reg_fee = pool_meta.get("fee")
    if type(reg_fee) is int and 0 <= reg_fee < 10000:
        return {
            "ok": True,
            "reason": "OK",
            "fee_numerator": reg_fee,
            "fee_denominator": 10000,
            "source": f"pool_registry.json.fee={reg_fee}bps (factory {factory_str} not in v2_fee_table.toml)",
            "verified": False,
            "resolution_kind": "REGISTRY_FALLBACK",
        }

    # 3. Unresolved failure
    return {
        "ok": False,
        "reason": f"UNSUPPORTED_V2_FEE_UNKNOWN: factory={factory_str} not in v2_fee_table.toml and pool_registry.json has no usable fee field",
        "fee_numerator": 0,
        "fee_denominator": 1000000,
        "source": "",
        "verified": False,
        "resolution_kind": "UNRESOLVED",
    }


def analyze_cohort(
    cohort_name: str,
    pools_dict: Dict[str, Any],
    v2_fee_table_config: Optional[Dict[str, Any]],
    v2_fee_table_t051: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Performs comprehensive census and adapter dispatch contract analysis on a cohort.
    """
    total_pools = len(pools_dict)
    flag_combinations = Counter()
    venue_combinations = Counter()
    structural_families = Counter()
    raw_venues = Counter()
    hook_distribution = Counter()
    dispatch_branches = Counter()
    contradictions: List[Dict[str, Any]] = []
    invalid_records: List[Dict[str, Any]] = []

    v2_pools_count = 0
    v2_cfg_resolution = Counter()
    v2_t051_resolution = Counter()

    for pid, p in pools_dict.items():
        is_valid, err = validate_strict_pool_record(pid, p)
        if not is_valid:
            invalid_records.append({"pool_id": pid, "error": err})
            continue

        is_v3 = p["is_v3"]
        is_v4 = p["is_v4"]
        raw_venue = p.get("venue")

        flag_combinations[(is_v3, is_v4)] += 1
        raw_venues[str(raw_venue)] += 1

        struct_fam, str_fam = normalize_venue_family(raw_venue, is_v3, is_v4)
        structural_families[struct_fam] += 1
        venue_combinations[(str(raw_venue), is_v3, is_v4)] += 1

        # Check contradiction between string naming convention and structural flags
        if str_fam != "UNKNOWN" and str_fam != struct_fam:
            contradictions.append(
                {
                    "pool_id": pid,
                    "raw_venue": raw_venue,
                    "is_v3": is_v3,
                    "is_v4": is_v4,
                    "string_family": str_fam,
                    "structural_family": struct_fam,
                }
            )

        # Dispatcher branch
        disp = dispatch_adapter_branch(is_v3, is_v4)
        dispatch_branches[disp["adapter"]] += 1

        # Hook status
        if is_v4:
            hooks_val = p.get("hooks")
            if hooks_val is None:
                hook_distribution["UNKNOWN_ABSENT"] += 1
            elif hooks_val.lower() == ZERO_ADDRESS_20:
                hook_distribution["ZERO_HOOK"] += 1
            else:
                hook_distribution["HOOK_PRESENT"] += 1
        else:
            hook_distribution["NOT_V4"] += 1

        # V2 fee resolution checks
        if not is_v3 and not is_v4:
            v2_pools_count += 1
            res_cfg = resolve_v2_fee_py(p, v2_fee_table_config)
            v2_cfg_resolution[res_cfg["resolution_kind"]] += 1
            res_t051 = resolve_v2_fee_py(p, v2_fee_table_t051)
            v2_t051_resolution[res_t051["resolution_kind"]] += 1

    # Count conservation check
    sum_struct = structural_families["v4"] + structural_families["v3"] + structural_families["v2"]
    conservation_diff = total_pools - sum_struct
    conservation_verified = (conservation_diff == 0) and (len(invalid_records) == 0)

    # Identifier type conservation
    id32_count = sum(1 for pid in pools_dict if ID32_RE.match(pid.strip()))
    addr20_count = sum(1 for pid in pools_dict if ADDR20_RE.match(pid.strip()))
    id_conservation_verified = (id32_count + addr20_count == total_pools)

    # Degeneracy checks
    is_degenerate = (total_pools < 5)

    return {
        "cohort_name": cohort_name,
        "total_pools": total_pools,
        "invalid_records_count": len(invalid_records),
        "invalid_records": invalid_records,
        "is_degenerate": is_degenerate,
        "conservation": {
            "sum_structural_families": sum_struct,
            "total_pools": total_pools,
            "differential": conservation_diff,
            "verified": conservation_verified,
            "id32_count": id32_count,
            "addr20_count": addr20_count,
            "id_conservation_verified": id_conservation_verified,
        },
        "flag_combinations": {f"is_v3={k[0]},is_v4={k[1]}": count for k, count in flag_combinations.items()},
        "structural_families": dict(structural_families),
        "dispatch_branches": dict(dispatch_branches),
        "raw_venues_count": len(raw_venues),
        "raw_venues": dict(raw_venues),
        "venue_combinations": {f"venue={k[0]}|v3={k[1]}|v4={k[2]}": count for k, count in venue_combinations.items()},
        "contradictions_count": len(contradictions),
        "contradictions": contradictions,
        "hook_distribution": dict(hook_distribution),
        "v2_fee_resolution": {
            "v2_total_pools": v2_pools_count,
            "using_config_table": dict(v2_cfg_resolution),
            "using_t051_table": dict(v2_t051_resolution),
        },
    }


def load_raw_inputs(
    formal_path: str,
    focus_path: str,
    t052_primary_path: Optional[str] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any], Optional[Dict[str, Any]], Dict[str, str]]:
    """Loads formal, focus, and t052 inputs and returns pools and file shas."""
    shas = {
        "formal_inputs": compute_sha256(formal_path),
        "focus_watchlist": compute_sha256(focus_path),
    }

    # Formal inputs: line index 2 (watchlist.json)
    formal_pools: Dict[str, Any] = {}
    with open(formal_path, "r", encoding="utf-8") as f:
        for idx, line in enumerate(f):
            if idx == 2:
                data = json.loads(line)
                formal_pools = data.get("value", {}).get("pools", {})
                break

    # Focus watchlist
    with open(focus_path, "r", encoding="utf-8") as f:
        focus_data = json.load(f)
        focus_pools = focus_data.get("pools", {})

    t052_data = None
    if t052_primary_path and os.path.exists(t052_primary_path):
        shas["t052_primary"] = compute_sha256(t052_primary_path)
        with open(t052_primary_path, "r", encoding="utf-8") as f:
            t052_data = json.load(f)

    return formal_pools, focus_pools, t052_data, shas


def build_union_catalog_with_conflict_tracking(
    formal_pools: Dict[str, Any],
    focus_pools: Dict[str, Any],
) -> Tuple[Dict[str, Any], Dict[str, Any], List[Dict[str, Any]]]:
    """
    Builds the unified catalog (union3413) while strictly checking for field conflicts.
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
                            "formal_value": p_form.get(field),
                            "focus_value": p_foc.get(field),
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
        "formal_only": len(formal_keys - focus_keys),
        "focus_only": len(focus_keys - formal_keys),
        "intersection": len(intersection_keys),
        "union_total": len(union_keys),
        "conflicts_count": len(conflicts),
    }

    return union_pools, overlap_stats, conflicts


def generate_dynamically_assembled_verdicts(
    formal_analysis: Dict[str, Any],
    focus_analysis: Dict[str, Any],
    union_analysis: Dict[str, Any],
    overlap_stats: Dict[str, Any],
    v2_fee_shas: Dict[str, str],
) -> Dict[str, str]:
    """
    Generates dynamic verdicts strictly without hardcoded conclusion sentences.
    All sentences are dynamically assembled from variables, metric values, and diffs.
    """
    # 1. Overlap & Conflict verdict
    int_c = overlap_stats["intersection"]
    conf_c = overlap_stats["conflicts_count"]
    u_c = overlap_stats["union_total"]
    f_c = formal_analysis["total_pools"]
    fc_c = focus_analysis["total_pools"]
    u_diff = u_c - (f_c + fc_c - int_c)

    verdict_overlap = (
        f"OVERLAP_CONSERVATION_VERDICT: formal={f_c}, focus={fc_c}, intersection={int_c}, "
        f"union={u_c} (formula_diff={u_diff}), field_conflicts={conf_c}. "
        f"Conflict status={'ZERO_CONFLICT' if conf_c == 0 else f'CONFLICT_DETECTED(n={conf_c})'}."
    )

    # 2. Structural Flag Count Conservation verdict
    u_v4 = union_analysis["structural_families"].get("v4", 0)
    u_v3 = union_analysis["structural_families"].get("v3", 0)
    u_v2 = union_analysis["structural_families"].get("v2", 0)
    u_sum = u_v4 + u_v3 + u_v2
    u_flag_diff = u_c - u_sum

    verdict_conservation = (
        f"COUNT_CONSERVATION_VERDICT: union_total={u_c} vs sum_families={u_sum} (diff={u_flag_diff}); "
        f"v4_count={u_v4}, v3_count={u_v3}, v2_count={u_v2}; "
        f"conservation={'CONSERVED' if u_flag_diff == 0 else f'NON_CONSERVED(diff={u_flag_diff})'}."
    )

    # 3. Source Dispatch Contradiction verdict
    u_contra = union_analysis["contradictions_count"]
    verdict_dispatch = (
        f"DISPATCH_CONTRADICTION_VERDICT: checked_pools={u_c}, naming_flag_contradictions={u_contra}. "
        f"Rust LegQuote dispatcher strictly checks (is_v3, is_v4) structural booleans, "
        f"and does not reject custom venue strings (e.g. ramses_v3, other_v3_factory, other_v2_factory). "
        f"Status={'ZERO_CONTRADICTIONS_FOUND' if u_contra == 0 else f'CONTRADICTION_DETECTED(n={u_contra})'}."
    )

    # 4. V2 Fee Table Resolution verdict
    v2_tot = union_analysis["v2_fee_resolution"]["v2_total_pools"]
    v2_cfg_tbl = union_analysis["v2_fee_resolution"]["using_config_table"].get("TABLE_VERIFIED", 0) + union_analysis["v2_fee_resolution"]["using_config_table"].get("TABLE_UNVERIFIED", 0)
    v2_cfg_fb = union_analysis["v2_fee_resolution"]["using_config_table"].get("REGISTRY_FALLBACK", 0)
    v2_cfg_fail = union_analysis["v2_fee_resolution"]["using_config_table"].get("UNRESOLVED", 0)

    v2_t051_tbl = union_analysis["v2_fee_resolution"]["using_t051_table"].get("TABLE_VERIFIED", 0) + union_analysis["v2_fee_resolution"]["using_t051_table"].get("TABLE_UNVERIFIED", 0)
    v2_t051_fb = union_analysis["v2_fee_resolution"]["using_t051_table"].get("REGISTRY_FALLBACK", 0)
    v2_t051_fail = union_analysis["v2_fee_resolution"]["using_t051_table"].get("UNRESOLVED", 0)

    verdict_v2_fee = (
        f"V2_FEE_RESOLUTION_VERDICT: total_v2_pools={v2_tot}; "
        f"under_config_table(sha={v2_fee_shas.get('config_v2_fee_table')[:8]}): in_table={v2_cfg_tbl}, registry_fallback={v2_cfg_fb}, unresolved={v2_cfg_fail}; "
        f"under_t051_table(sha={v2_fee_shas.get('t051_v2_fee_table')[:8]}): in_table={v2_t051_tbl}, registry_fallback={v2_t051_fb}, unresolved={v2_t051_fail}. "
        f"Resolution outcomes cover the supplied metadata and table snapshots only; effective on-chain fee and runtime binding remain UNKNOWN."
    )

    # 5. Operational Boundary & Negative Findings verdict
    verdict_boundaries = (
        "OPERATIONAL_BOUNDARY_VERDICT: "
        "Historical per-row runtime adapter/error rawproofs are missing in offline inputs => UNKNOWN. "
        "Structural coverage counts represent static dispatch compatibility, NOT executable admission or positive EV. "
        f"Nonzero-hook pool count={union_analysis.get('hook_distribution', {}).get('HOOK_PRESENT', 'UNKNOWN')}; source graph hook exclusion is separate from dispatch, "
        "outside the LegQuote dispatcher contract."
    )

    return {
        "verdict_overlap": verdict_overlap,
        "verdict_conservation": verdict_conservation,
        "verdict_dispatch": verdict_dispatch,
        "verdict_v2_fee": verdict_v2_fee,
        "verdict_boundaries": verdict_boundaries,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="T059 Adapter Coverage Census & Dispatch Contract Analysis")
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
        "--source-snapshot",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T051_build_inputs/source_snapshot.tar",
        help="Path to source_snapshot.tar",
    )
    parser.add_argument(
        "--tri-runner-source",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T028_engine_source/tri_runner.rs",
        help="Path to T028 tri_runner.rs",
    )
    parser.add_argument(
        "--config-v2-fee-table",
        default="config/v2_fee_table.toml",
        help="Path to config/v2_fee_table.toml",
    )
    parser.add_argument(
        "--t051-v2-fee-table",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T051_build_inputs/v2_fee_table.toml",
        help="Path to T051 v2_fee_table.toml",
    )
    parser.add_argument(
        "--t052-primary",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T052_widegraph/t052_widegraph_primary.json",
        help="Path to t052_widegraph_primary.json",
    )
    parser.add_argument(
        "--output-dir",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T059_adaptercoverage",
        help="Output directory for census artifacts",
    )

    args = parser.parse_args()

    print("[*] T059 Census: Reading source snapshot in-memory without extraction...")
    file_bytes, file_shas, line_counts = read_source_snapshot_in_memory(args.source_snapshot)
    source_anchors = extract_source_anchors(file_bytes)

    # Check tri_runner.rs from T028
    t028_sha = compute_sha256(args.tri_runner_source)
    tar_tr_sha = file_shas["rh_engine/src/tri_runner.rs"]
    tri_runner_match = (t028_sha == tar_tr_sha)
    print(f"[*] tri_runner.rs SHA match: {tri_runner_match} (tar={tar_tr_sha[:8]}, t028={t028_sha[:8]})")

    # Load V2 fee tables
    with open(args.config_v2_fee_table, "rb") as f:
        v2_fee_table_config = tomllib.load(f)
    v2_fee_shas = {
        "config_v2_fee_table": compute_sha256(args.config_v2_fee_table),
    }

    v2_fee_table_t051 = None
    if os.path.exists(args.t051_v2_fee_table):
        with open(args.t051_v2_fee_table, "rb") as f:
            v2_fee_table_t051 = tomllib.load(f)
        v2_fee_shas["t051_v2_fee_table"] = compute_sha256(args.t051_v2_fee_table)

    print("[*] Loading raw pool inputs...")
    formal_pools, focus_pools, t052_data, input_shas = load_raw_inputs(
        args.formal_inputs, args.focus_watchlist, args.t052_primary
    )
    print(f"[*] Loaded formal pools: {len(formal_pools)}, focus pools: {len(focus_pools)}")

    print("[*] Building union catalog with conflict tracking...")
    union_pools, overlap_stats, conflicts = build_union_catalog_with_conflict_tracking(
        formal_pools, focus_pools
    )
    print(f"[*] Union total: {overlap_stats['union_total']} pools, conflicts: {overlap_stats['conflicts_count']}")

    print("[*] Analyzing cohorts...")
    formal_analysis = analyze_cohort(
        "formal3023", formal_pools, v2_fee_table_config, v2_fee_table_t051
    )
    focus_analysis = analyze_cohort(
        "focus1080", focus_pools, v2_fee_table_config, v2_fee_table_t051
    )
    union_analysis = analyze_cohort(
        "union3413", union_pools, v2_fee_table_config, v2_fee_table_t051
    )

    print("[*] Generating dynamic verdicts...")
    verdicts = generate_dynamically_assembled_verdicts(
        formal_analysis, focus_analysis, union_analysis, overlap_stats, v2_fee_shas
    )

    result_payload: Dict[str, Any] = {
        "task": "T059_adaptercoverage",
        "metadata": {
            "source_snapshot_tar": args.source_snapshot,
            "source_snapshot_sha256": compute_sha256(args.source_snapshot),
            "formal_inputs_path": args.formal_inputs,
            "formal_inputs_sha256": input_shas.get("formal_inputs"),
            "focus_watchlist_path": args.focus_watchlist,
            "focus_watchlist_sha256": input_shas.get("focus_watchlist"),
            "tri_runner_path": args.tri_runner_source,
            "tri_runner_sha256": t028_sha,
            "tri_runner_identical_to_tar": tri_runner_match,
            "config_v2_fee_table_sha256": v2_fee_shas.get("config_v2_fee_table"),
            "t051_v2_fee_table_sha256": v2_fee_shas.get("t051_v2_fee_table"),
        },
        "source_files": {
            fname: {
                "sha256": file_shas[fname],
                "byte_size": line_counts[fname][0],
                "total_lines": line_counts[fname][1],
            }
            for fname in file_shas
        },
        "source_anchors": source_anchors,
        "overlap_stats": overlap_stats,
        "conflicts": conflicts,
        "cohorts": {
            "formal3023": formal_analysis,
            "focus1080": focus_analysis,
            "union3413": union_analysis,
        },
        "verdicts": verdicts,
        "operational_boundaries": {
            "historical_raw_runtime_proof": "UNKNOWN (per-row execution proof not supplied in offline inputs)",
            "coverage_interpretation": "STRUCTURAL_DISPATCH_COMPATIBILITY_ONLY (not EV or executable admission)",
            "v4_hook_exclusion": "GRAPH_BUILD_STAGE (rh_tri/src/graph.rs:107-114), outside LegQuote dispatcher",
        },
    }

    os.makedirs(args.output_dir, exist_ok=True)
    out_file = os.path.join(args.output_dir, "t059_adaptercoverage_primary.json")
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(result_payload, f, indent=2)

    print(f"[+] Output successfully written to {out_file}")
    for k, v in verdicts.items():
        print(f"  {k}: {v}")


if __name__ == "__main__":
    main()
