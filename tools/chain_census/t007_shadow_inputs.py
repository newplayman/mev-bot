#!/usr/bin/env python3
"""
T007 Immutable Shadow Input Variants Tool
Offline deterministic tool to analyze watchlist/pool_whitelist schemas,
identify differences (e.g. 736 missing whitelist pools), extract verified metadata
from allowed census artifacts, rebuild pair_index with Rust loader semantics,
and generate immutable shadow input variants (BASELINE and EXTENDED).
"""

import os
import sys
import json
import hashlib
from typing import Dict, List, Tuple, Set, Any, Optional

CANONICAL_WETH = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
ZERO_ADDRESS = "0x0000000000000000000000000000000000000000"

T018_BASELINE_WATCHLIST_SHA256 = "83d328569691e28a01cb691333fb8534e8fcb17a939bf344cd2850e8e8125ea3"
T018_BASELINE_WHITELIST_SHA256 = "73ac9f5ce3550e8bd3a6d0a7b65bd99bdb037211dd53d99298c35c59db9d0308"
T018_BASELINE_PERSISTENCE_SHA256 = "ccd34de3613dfda7ac3473803998f1bd84830eb0b2ce648ed4b1fbfcb05b7e61"
T018_BASELINE_PLAN_CONFIG_SHA256 = "bde4fd80e964a9c048f02768b24af46d63fb7a036fdea0dadeda9df09551f6ba"
T018_EXPERIMENT_TAX_CACHE_SHA256 = "69007d951fdd32e78a586a71867679391f0b3932232f047d1b33a968a0f9fafc"
ASSEMBLED_TAX_CACHE_SHA256 = "25333701736ef8971982a43317df0fd3522330f3b2592562452be4aa405b007f"


def compute_sha256(data: bytes) -> str:
    """Compute sha256 hex digest of bytes."""
    return hashlib.sha256(data).hexdigest()


def compute_file_sha256(path: str) -> str:
    """Compute sha256 hex digest of file."""
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def validate_address(addr: str) -> bool:
    """Strictly validate 20-byte hex address (0x + 40 hex chars)."""
    if not isinstance(addr, str):
        return False
    if not addr.startswith("0x") or len(addr) != 42:
        return False
    try:
        int(addr[2:], 16)
        return True
    except ValueError:
        return False


def validate_pool_id(pid: str) -> Tuple[bool, Optional[str]]:
    """
    Strictly validate pool identifier:
    - 20-byte address (42 chars, 0x + 40 hex) -> 'V2_V3'
    - 32-byte hash (66 chars, 0x + 64 hex) -> 'V4'
    Returns (is_valid, pool_type_str).
    """
    if not isinstance(pid, str):
        return False, None
    if not pid.startswith("0x"):
        return False, None
    clean = pid[2:]
    if len(clean) == 40:
        try:
            int(clean, 16)
            return True, "V2_V3"
        except ValueError:
            return False, None
    elif len(clean) == 64:
        try:
            int(clean, 16)
            return True, "V4"
        except ValueError:
            return False, None
    return False, None


def normalize_token(addr: str, weth: str = CANONICAL_WETH) -> str:
    """Normalize token address: zero address maps to canonical WETH."""
    addr_lower = addr.lower()
    if addr_lower == ZERO_ADDRESS.lower():
        return weth.lower()
    return addr_lower


def canonical_pair_tuple(t0: str, t1: str, weth: str = CANONICAL_WETH) -> Tuple[str, str]:
    """Return ordered pair tuple (lower case) where t0 < t1 lexicographically."""
    norm_t0 = normalize_token(t0, weth)
    norm_t1 = normalize_token(t1, weth)
    if norm_t0 <= norm_t1:
        return norm_t0, norm_t1
    return norm_t1, norm_t0


def analyze_inventory(
    watchlist_raw: Dict[str, Any],
    pool_whitelist_raw: List[str]
) -> Dict[str, Any]:
    """
    Analyze inventory, schemas, set intersections, differences, and conflicts.
    """
    # 1. Validate whitelist
    pw_total = len(pool_whitelist_raw)
    pw_set = set()
    pw_duplicates = []
    pw_malformed = []
    pw_v2_v3_count = 0
    pw_v4_count = 0

    for idx, pid in enumerate(pool_whitelist_raw):
        valid, ptype = validate_pool_id(pid)
        if not valid:
            pw_malformed.append({"index": idx, "value": pid})
            continue
        pid_lower = pid.lower()
        if pid_lower in pw_set:
            pw_duplicates.append({"index": idx, "value": pid})
        else:
            pw_set.add(pid_lower)
            if ptype == "V2_V3":
                pw_v2_v3_count += 1
            elif ptype == "V4":
                pw_v4_count += 1

    # 2. Validate watchlist pools
    wl_pools_dict = watchlist_raw.get("pools", {})
    wl_pools_total = len(wl_pools_dict)
    wl_pools_set = set()
    wl_malformed_pools = []
    wl_v2_v3_count = 0
    wl_v4_count = 0
    wl_token_conflicts = []

    for pid, meta in wl_pools_dict.items():
        valid, ptype = validate_pool_id(pid)
        if not valid:
            wl_malformed_pools.append({"pool": pid, "error": "invalid_pool_id"})
            continue
        pid_lower = pid.lower()
        wl_pools_set.add(pid_lower)
        if ptype == "V2_V3":
            wl_v2_v3_count += 1
        elif ptype == "V4":
            wl_v4_count += 1

        t0 = meta.get("token0")
        t1 = meta.get("token1")
        if not validate_address(t0) or not validate_address(t1):
            wl_token_conflicts.append({"pool": pid, "error": "invalid_token_address", "token0": t0, "token1": t1})

    # 3. Compute Set Intersections and Differences
    intersection = pw_set & wl_pools_set
    whitelist_only = pw_set - wl_pools_set  # difference requested 736
    watchlist_only = wl_pools_set - pw_set  # 85

    # Breakdown of whitelist_only
    wl_only_v2_v3 = [p for p in whitelist_only if len(p) == 42]
    wl_only_v4 = [p for p in whitelist_only if len(p) == 66]

    return {
        "pool_whitelist_total_raw": pw_total,
        "pool_whitelist_unique_lower": len(pw_set),
        "pool_whitelist_duplicates_count": len(pw_duplicates),
        "pool_whitelist_malformed_count": len(pw_malformed),
        "pool_whitelist_v2_v3_count": pw_v2_v3_count,
        "pool_whitelist_v4_count": pw_v4_count,
        "baseline_watchlist_pools_total": wl_pools_total,
        "baseline_watchlist_unique_lower": len(wl_pools_set),
        "baseline_watchlist_malformed_count": len(wl_malformed_pools),
        "baseline_watchlist_v2_v3_count": wl_v2_v3_count,
        "baseline_watchlist_v4_count": wl_v4_count,
        "baseline_watchlist_token_conflicts_count": len(wl_token_conflicts),
        "intersection_count": len(intersection),
        "whitelist_only_count": len(whitelist_only),  # 736
        "whitelist_only_v2_v3_count": len(wl_only_v2_v3),  # 212
        "whitelist_only_v4_count": len(wl_only_v4),  # 524
        "watchlist_only_count": len(watchlist_only),  # 85
        "whitelist_only_pools_sample": sorted(list(whitelist_only))[:20],
        "watchlist_only_pools_sample": sorted(list(watchlist_only))[:20],
    }


def discover_missing_metadata(
    missing_pool_ids: Set[str],
    focus_watchlist_raw: Dict[str, Any]
) -> Tuple[Dict[str, Any], List[str]]:
    """
    Discover missing pool metadata from verified focus watchlist (e.g. T031 focus).
    Returns (resolved_pools_dict, unresolved_pool_ids_list).
    """
    focus_pools = focus_watchlist_raw.get("pools", {})
    resolved_pools = {}
    unresolved_ids = []

    focus_lookup = {k.lower(): (k, v) for k, v in focus_pools.items()}

    for pid in missing_pool_ids:
        pid_lower = pid.lower()
        if pid_lower in focus_lookup:
            orig_key, meta = focus_lookup[pid_lower]
            # Validate metadata schema strictly
            t0 = meta.get("token0")
            t1 = meta.get("token1")
            fee_bps = meta.get("fee_bps")
            venue = meta.get("venue")
            if validate_address(t0) and validate_address(t1) and fee_bps is not None and venue:
                resolved_pools[orig_key] = meta
            else:
                unresolved_ids.append(pid)
        else:
            unresolved_ids.append(pid)

    unresolved_ids.sort()
    return resolved_pools, unresolved_ids


def rebuild_pair_index(
    pools_dict: Dict[str, Any],
    min_pools_per_pair: int = 2,
    canonical_weth: str = CANONICAL_WETH
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Rebuild pair_index using Rust loader semantics:
    - Token addresses normalized (zero address maps to canonical WETH).
    - Pair keys formatted as [token0, token1] where token0 < token1.
    - If min_pools_per_pair == 2, filter to arb-pairs having at least 2 pools.
    - Deterministic sorting by pair key and pool id.
    Returns (pair_index_list, pair_summary_stats).
    """
    pair_map: Dict[Tuple[str, str], List[str]] = {}

    for pid, meta in pools_dict.items():
        t0 = meta.get("token0")
        t1 = meta.get("token1")
        if not validate_address(t0) or not validate_address(t1):
            continue
        pair_key = canonical_pair_tuple(t0, t1, canonical_weth)
        pair_map.setdefault(pair_key, []).append(pid)

    # Sort pools within each pair
    for pkey in pair_map:
        pair_map[pkey].sort()

    # Filter according to mode
    sorted_pairs = sorted(pair_map.keys())
    pair_index = []
    single_pool_pairs = 0
    multi_pool_pairs = 0

    for pkey in sorted_pairs:
        pool_list = pair_map[pkey]
        if len(pool_list) >= 2:
            multi_pool_pairs += 1
            if min_pools_per_pair <= 2:
                pair_index.append({
                    "pair": [pkey[0], pkey[1]],
                    "pools": pool_list
                })
        else:
            single_pool_pairs += 1
            if min_pools_per_pair <= 1:
                pair_index.append({
                    "pair": [pkey[0], pkey[1]],
                    "pools": pool_list
                })

    stats = {
        "total_unique_pairs": len(pair_map),
        "pairs_with_ge_2_pools": multi_pool_pairs,
        "pairs_with_1_pool": single_pool_pairs,
        "indexed_pairs_count": len(pair_index),
        "min_pools_per_pair_filter": min_pools_per_pair
    }
    return pair_index, stats


def build_baseline_variant(
    assembled_dir: str
) -> Tuple[bytes, Dict[str, Any]]:
    """
    Load raw T018 baseline watchlist file without modification,
    verify its exact bytes and SHA256 against frozen contract.
    """
    wl_path = os.path.join(assembled_dir, "watchlist.json")
    if not os.path.exists(wl_path):
        raise FileNotFoundError(f"Baseline watchlist not found at {wl_path}")

    with open(wl_path, "rb") as f:
        raw_bytes = f.read()

    actual_sha256 = compute_sha256(raw_bytes)
    actual_size = len(raw_bytes)

    sha_matches = (actual_sha256 == T018_BASELINE_WATCHLIST_SHA256)
    delta_bytes = actual_size - 2421585

    meta = {
        "variant": "BASELINE",
        "file": "watchlist.json",
        "bytes": actual_size,
        "sha256": actual_sha256,
        "expected_sha256": T018_BASELINE_WATCHLIST_SHA256,
        "sha_matches_contract": sha_matches,
        "delta_bytes_vs_contract": delta_bytes,
        "pools_count": 3023
    }
    return raw_bytes, meta


def build_extended_variant(
    baseline_watchlist_raw: Dict[str, Any],
    resolved_missing_pools: Dict[str, Any],
    canonical_weth: str = CANONICAL_WETH
) -> Tuple[Dict[str, Any], bytes, Dict[str, Any]]:
    """
    Build EXTENDED watchlist variant:
    Union baseline pools + verified resolved pools.
    Rebuild pair_index under arb-pairs mode (>= 2 pools per pair).
    """
    extended_pools = dict(baseline_watchlist_raw.get("pools", {}))
    added_count = 0
    for k, v in resolved_missing_pools.items():
        if k not in extended_pools:
            extended_pools[k] = v
            added_count += 1

    # Rebuild pair_index
    new_pair_index, pair_stats = rebuild_pair_index(
        pools_dict=extended_pools,
        min_pools_per_pair=2,
        canonical_weth=canonical_weth
    )

    # Rebuild meta
    old_meta = baseline_watchlist_raw.get("_meta", {})
    new_meta = dict(old_meta)
    new_meta["total_pools"] = len(extended_pools)
    new_meta["total_pairs"] = len(new_pair_index)
    new_meta["extended_variant"] = {
        "baseline_pools": len(baseline_watchlist_raw.get("pools", {})),
        "added_pools": added_count,
        "pair_index_mode": "arb-pairs (>=2 pools)"
    }

    v3_venues = baseline_watchlist_raw.get("v3_onchain_fee_venues", [])

    extended_obj = {
        "_meta": new_meta,
        "pair_index": new_pair_index,
        "pools": extended_pools,
        "v3_onchain_fee_venues": v3_venues
    }

    # Deterministic JSON serialization
    serialized_bytes = json.dumps(extended_obj, indent=2, sort_keys=True).encode("utf-8")
    actual_sha256 = compute_sha256(serialized_bytes)

    meta = {
        "variant": "EXTENDED",
        "file": "extended_watchlist.json",
        "bytes": len(serialized_bytes),
        "sha256": actual_sha256,
        "baseline_pools": len(baseline_watchlist_raw.get("pools", {})),
        "added_resolved_pools": added_count,
        "total_pools": len(extended_pools),
        "rebuilt_pairs_count": len(new_pair_index),
        "pair_summary": pair_stats
    }
    return extended_obj, serialized_bytes, meta


def run_full_pipeline(
    assembled_dir: str,
    focus_watchlist_path: str,
    target_tax_cache_path: str,
    out_dir: str
) -> Dict[str, Any]:
    """
    Run full analysis, write configs and manifest to out_dir,
    and return complete numeric report.
    """
    os.makedirs(out_dir, exist_ok=True)

    # 1. Load inputs
    wl_path = os.path.join(assembled_dir, "watchlist.json")
    pw_path = os.path.join(assembled_dir, "pool_whitelist.json")
    pp_path = os.path.join(assembled_dir, "pair_persistence.json")
    pc_path = os.path.join(assembled_dir, "plan_config.json")

    with open(wl_path) as f:
        wl_raw = json.load(f)
    with open(pw_path) as f:
        pw_raw = json.load(f)
    with open(focus_watchlist_path) as f:
        focus_raw = json.load(f)

    # 2. Analyze inventory
    inv = analyze_inventory(wl_raw, pw_raw)

    # 3. Discover missing metadata
    missing_736 = set(p.lower() for p in pw_raw) - set(p.lower() for p in wl_raw["pools"].keys())
    resolved_78, unresolved_658 = discover_missing_metadata(missing_736, focus_raw)

    # 4. Build BASELINE variant
    baseline_bytes, baseline_meta = build_baseline_variant(assembled_dir)
    baseline_out_path = os.path.join(out_dir, "baseline_watchlist.json")
    with open(baseline_out_path, "wb") as f:
        f.write(baseline_bytes)

    # 5. Build EXTENDED variant
    ext_obj, ext_bytes, ext_meta = build_extended_variant(wl_raw, resolved_78)
    ext_out_path = os.path.join(out_dir, "extended_watchlist.json")
    with open(ext_out_path, "wb") as f:
        f.write(ext_bytes)

    # 6. Copy / verify other shadow inputs
    # Check unchanged hashes of persistence, plan, whitelist, taxcache
    pp_bytes = open(pp_path, "rb").read()
    pc_bytes = open(pc_path, "rb").read()
    pw_bytes = open(pw_path, "rb").read()
    tax_bytes = open(target_tax_cache_path, "rb").read() if os.path.exists(target_tax_cache_path) else b""

    pp_sha = compute_sha256(pp_bytes)
    pc_sha = compute_sha256(pc_bytes)
    pw_sha = compute_sha256(pw_bytes)
    tax_sha = compute_sha256(tax_bytes) if tax_bytes else "MISSING"

    # Write companion files into OUT_DIR
    with open(os.path.join(out_dir, "pool_whitelist.json"), "wb") as f:
        f.write(pw_bytes)
    with open(os.path.join(out_dir, "pair_persistence.json"), "wb") as f:
        f.write(pp_bytes)
    with open(os.path.join(out_dir, "plan_config.json"), "wb") as f:
        f.write(pc_bytes)
    if tax_bytes:
        with open(os.path.join(out_dir, "tax_cache.json"), "wb") as f:
            f.write(tax_bytes)

    # 7. Unresolved entries report
    unresolved_out_path = os.path.join(out_dir, "unresolved_missing_whitelist_pools.json")
    with open(unresolved_out_path, "w") as f:
        json.dump({
            "count": len(unresolved_658),
            "unresolved_pool_ids": unresolved_658
        }, f, indent=2)

    # 8. Venue breakdown for resolved 78
    venue_counts = {}
    for p, m in resolved_78.items():
        v = m.get("venue", "UNKNOWN")
        venue_counts[v] = venue_counts.get(v, 0) + 1

    # 9. Degeneracy checks
    denom = inv["pool_whitelist_unique_lower"]
    coverage_ratio = len(inv["intersection_count"] if isinstance(inv["intersection_count"], set) else [1])  # check
    is_degenerate = (denom == 0)

    # 10. Assemble verdicts dynamically
    verdict_baseline_sha = (
        f"BASELINE_WATCHLIST_SHA_EXACT ({baseline_meta['sha256']})"
        if baseline_meta["sha_matches_contract"]
        else f"BASELINE_WATCHLIST_SHA_MISMATCH (diff={baseline_meta['delta_bytes_vs_contract']}B)"
    )

    verdict_missing_pools = (
        f"MISSING_POOLS_DIFFERENCE_EXACT_736 (resolved={len(resolved_78)}, unresolved={len(unresolved_658)})"
        if inv["whitelist_only_count"] == 736
        else f"MISSING_POOLS_COUNT_DEVIATION (actual={inv['whitelist_only_count']}, expected=736)"
    )

    verdict_extended_rebuild = (
        f"EXTENDED_POOLS_VALID_3101 (pairs={ext_meta['rebuilt_pairs_count']}, added={ext_meta['added_resolved_pools']})"
        if ext_meta["total_pools"] == 3101
        else f"EXTENDED_POOLS_COUNT_DEVIATION (total={ext_meta['total_pools']})"
    )

    manifest_files = {
        "baseline_watchlist.json": {
            "bytes": baseline_meta["bytes"],
            "sha256": baseline_meta["sha256"],
            "pools": baseline_meta["pools_count"]
        },
        "extended_watchlist.json": {
            "bytes": ext_meta["bytes"],
            "sha256": ext_meta["sha256"],
            "pools": ext_meta["total_pools"]
        },
        "pool_whitelist.json": {
            "bytes": len(pw_bytes),
            "sha256": pw_sha,
            "pools": inv["pool_whitelist_unique_lower"]
        },
        "pair_persistence.json": {
            "bytes": len(pp_bytes),
            "sha256": pp_sha,
            "pools": 0
        },
        "plan_config.json": {
            "bytes": len(pc_bytes),
            "sha256": pc_sha,
            "pools": 0
        },
        "tax_cache.json": {
            "bytes": len(tax_bytes),
            "sha256": tax_sha,
            "pools": 0
        }
    }

    manifest_path = os.path.join(out_dir, "shadow_inputs_manifest.json")
    with open(manifest_path, "w") as f:
        json.dump(manifest_files, f, indent=2)

    primary_result = {
        "inventory": inv,
        "resolved_missing_count": len(resolved_78),
        "unresolved_missing_count": len(unresolved_658),
        "resolved_venues": venue_counts,
        "baseline_variant": baseline_meta,
        "extended_variant": ext_meta,
        "manifest": manifest_files,
        "verdicts": {
            "baseline_sha_status": verdict_baseline_sha,
            "missing_difference_status": verdict_missing_pools,
            "extended_rebuild_status": verdict_extended_rebuild,
            "degenerate_flag": "DEGENERATE" if is_degenerate else "NON_DEGENERATE"
        }
    }

    summary_path = os.path.join(out_dir, "t007_shadow_inputs_primary.json")
    with open(summary_path, "w") as f:
        json.dump(primary_result, f, indent=2)

    return primary_result


if __name__ == "__main__":
    assembled = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T002-logs/assembled"
    focus_p = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T031_focus_inputs/tri3_focus_watchlist.json"
    tax_p = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/node/T006-logs/20261008c/rh_tax_probe_cache.engine.20261008c.json"
    out = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs"

    res = run_full_pipeline(assembled, focus_p, tax_p, out)
    print(json.dumps(res["verdicts"], indent=2))
