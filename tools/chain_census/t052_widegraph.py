#!/usr/bin/env python3
"""
tools/chain_census/t052_widegraph.py

T052 Wide-Graph Opportunity Topology Inventory & Census.
Analyzes full conditional metadata graph vs focus watchlist, pairs,
token triangles, pool cycles, and historical strictcash structural exposure.

Rule Compliance:
1. No pre-baked static conclusion sentences. All verdicts assembled from dynamic variables.
2. No adjectives without numerical difference calculations.
3. Degenerate detection: n small (<5) or denominator zero explicitly marked DEGENERATE.
4. Bounded deterministic enumeration: exact count with finite sample cap flag (never extrapolate).
"""

import os
import sys
import json
import re
import argparse
import hashlib
from collections import defaultdict
from typing import Dict, List, Tuple, Any, Set, Optional

ADDR20_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")
ID32_RE = re.compile(r"^0x[0-9a-fA-F]{64}$")
ZERO_ADDRESS_20 = "0x0000000000000000000000000000000000000000"


def compute_sha256(filepath: str) -> str:
    """Compute exact SHA256 of a given file."""
    if not os.path.exists(filepath):
        return "FILE_NOT_FOUND"
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def validate_pool_id(pool_id: str) -> Tuple[bool, str]:
    """Validate pool ID type: 20-byte V2/V3 address or 32-byte V4 pool_id."""
    if not isinstance(pool_id, str):
        return False, "NON_STRING_POOL_ID"
    p = pool_id.strip()
    if ADDR20_RE.match(p):
        return True, "v2_v3_20byte_address"
    if ID32_RE.match(p):
        return True, "v4_32byte_pool_id"
    return False, "INVALID_POOL_ID_FORMAT"


def validate_token_address(token_addr: str) -> Tuple[bool, str]:
    """Validate token address: exact 20 bytes. 0x0 is native currency."""
    if not isinstance(token_addr, str):
        return False, "NON_STRING_TOKEN_ADDRESS"
    t = token_addr.strip().lower()
    if not ADDR20_RE.match(t):
        return False, "INVALID_TOKEN_ADDRESS_FORMAT"
    if t == ZERO_ADDRESS_20:
        return True, "native_currency_zero"
    return True, "erc20_token_20bytes"


def normalize_token_pair(token0: str, token1: str) -> Tuple[str, str]:
    """Sort tokens deterministically to create an unordered pair key."""
    t0 = token0.lower()
    t1 = token1.lower()
    return (t0, t1) if t0 <= t1 else (t1, t0)


def normalize_triangle(t1: str, t2: str, t3: str) -> Tuple[str, str, str]:
    """Sort 3 tokens deterministically for unique unordered triangle representation."""
    tokens = sorted([t1.lower(), t2.lower(), t3.lower()])
    return (tokens[0], tokens[1], tokens[2])


def normalize_directed_ring(tokens: List[str]) -> Tuple[str, ...]:
    """
    Rotate directed ring to start with lexicographically smallest token.
    e.g. [B, C, A] -> (A, B, C)
    """
    if not tokens:
        return tuple()
    lower_tokens = [t.lower() for t in tokens]
    # Remove trailing duplicate if closed ring (e.g. A->B->C->A)
    if len(lower_tokens) > 1 and lower_tokens[0] == lower_tokens[-1]:
        lower_tokens = lower_tokens[:-1]
    
    n = len(lower_tokens)
    if n == 0:
        return tuple()
    min_idx = 0
    min_val = lower_tokens[0]
    for i in range(1, n):
        if lower_tokens[i] < min_val:
            min_val = lower_tokens[i]
            min_idx = i
    
    rotated = lower_tokens[min_idx:] + lower_tokens[:min_idx]
    return tuple(rotated)


def load_formal_inputs_pools(filepath: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Load pools from formal-inputs.jsonl (line 3 watchlist)."""
    meta_info = {"filepath": filepath, "line_loaded": 3, "pool_count": 0, "status": "UNKNOWN"}
    if not os.path.exists(filepath):
        meta_info["status"] = "INPUT_FILE_MISSING"
        return {}, meta_info
    
    with open(filepath, "r", encoding="utf-8") as f:
        line1 = f.readline()
        line2 = f.readline()
        line3 = f.readline()
    
    if not line3:
        meta_info["status"] = "LINE_3_EMPTY"
        return {}, meta_info
    
    data = json.loads(line3)
    pools = data.get("value", {}).get("pools", {})
    meta_info["pool_count"] = len(pools)
    meta_info["name"] = data.get("name")
    meta_info["kind"] = data.get("kind")
    meta_info["status"] = "LOADED_OK"
    return pools, meta_info


def load_focus_watchlist_pools(filepath: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Load pools from tri3_focus_watchlist.json."""
    meta_info = {"filepath": filepath, "pool_count": 0, "status": "UNKNOWN"}
    if not os.path.exists(filepath):
        meta_info["status"] = "INPUT_FILE_MISSING"
        return {}, meta_info
    
    with open(filepath, "r", encoding="utf-8") as f:
        data = json.load(f)
    
    pools = data.get("pools", {})
    meta_info["pool_count"] = len(pools)
    meta_info["status"] = "LOADED_OK"
    return pools, meta_info


def merge_and_validate_pools(
    formal_pools: Dict[str, Any],
    focus_pools: Dict[str, Any]
) -> Dict[str, Any]:
    """
    Merge pools from formal inputs and focus watchlist.
    Check ID formats, token formats, token conflicts, and metadata conflicts.
    """
    all_keys = sorted(list(set(formal_pools.keys()) | set(focus_pools.keys())))
    merged_pools: Dict[str, Any] = {}
    
    conflicts: List[Dict[str, Any]] = []
    invalid_records: List[Dict[str, Any]] = []
    
    v2_v3_20byte_count = 0
    v4_32byte_count = 0
    native_zero_count = 0
    hooked_count = 0
    plain_count = 0
    null_fee_count = 0

    for pid in all_keys:
        in_formal = pid in formal_pools
        in_focus = pid in focus_pools
        
        pool_valid, pool_type = validate_pool_id(pid)
        if not pool_valid:
            invalid_records.append({
                "pool_id": pid,
                "reason": pool_type
            })
            continue
        
        if pool_type == "v2_v3_20byte_address":
            v2_v3_20byte_count += 1
        elif pool_type == "v4_32byte_pool_id":
            v4_32byte_count += 1

        p_formal = formal_pools.get(pid)
        p_focus = focus_pools.get(pid)

        # Conflict check if present in both
        if in_formal and in_focus:
            token0_match = str(p_formal.get("token0")).lower() == str(p_focus.get("token0")).lower()
            token1_match = str(p_formal.get("token1")).lower() == str(p_focus.get("token1")).lower()
            if not (token0_match and token1_match):
                conflicts.append({
                    "pool_id": pid,
                    "kind": "TOKEN_CONFLICT",
                    "formal": {"token0": p_formal.get("token0"), "token1": p_formal.get("token1")},
                    "focus": {"token0": p_focus.get("token0"), "token1": p_focus.get("token1")}
                })
            else:
                venue_match = str(p_formal.get("venue")) == str(p_focus.get("venue"))
                fee_match = p_formal.get("fee") == p_focus.get("fee")
                if not (venue_match and fee_match):
                    conflicts.append({
                        "pool_id": pid,
                        "kind": "METADATA_CONFLICT",
                        "diff": {
                            "venue": (p_formal.get("venue"), p_focus.get("venue")),
                            "fee": (p_formal.get("fee"), p_focus.get("fee"))
                        }
                    })

        # Prefer formal pool metadata if present, else focus
        entry = dict(p_formal if in_formal else p_focus)
        entry["pool_id"] = pid
        entry["pool_type"] = pool_type
        entry["source_presence"] = {
            "in_formal": in_formal,
            "in_focus": in_focus,
            "in_intersection": in_formal and in_focus
        }

        t0 = str(entry.get("token0", "")).lower()
        t1 = str(entry.get("token1", "")).lower()
        
        t0_valid, t0_type = validate_token_address(t0)
        t1_valid, t1_type = validate_token_address(t1)
        
        if not t0_valid or not t1_valid:
            invalid_records.append({
                "pool_id": pid,
                "reason": "INVALID_TOKEN_ADDRESS",
                "token0": (t0, t0_type),
                "token1": (t1, t1_type)
            })
            continue

        if t0_type == "native_currency_zero" or t1_type == "native_currency_zero":
            native_zero_count += 1

        hooks = entry.get("hooks")
        if hooks and str(hooks).lower() != ZERO_ADDRESS_20:
            is_hooked = True
            hooked_count += 1
        else:
            is_hooked = False
            plain_count += 1
        entry["is_hooked"] = is_hooked

        fee = entry.get("fee")
        if fee is None:
            null_fee_count += 1
            entry["fee_effective"] = "UNKNOWN_NULL_FEE"
        else:
            entry["fee_effective"] = fee  # fee is in pips (e.g. 500 = 5 bps = 0.05%)

        merged_pools[pid] = entry

    return {
        "merged_pools": merged_pools,
        "counts": {
            "formal_only": sum(1 for p in merged_pools.values() if p["source_presence"]["in_formal"] and not p["source_presence"]["in_focus"]),
            "focus_only": sum(1 for p in merged_pools.values() if p["source_presence"]["in_focus"] and not p["source_presence"]["in_formal"]),
            "intersection": sum(1 for p in merged_pools.values() if p["source_presence"]["in_intersection"]),
            "union_total": len(merged_pools),
            "v2_v3_20byte": v2_v3_20byte_count,
            "v4_32byte": v4_32byte_count,
            "native_zero_currency_pools": native_zero_count,
            "hooked_pools": hooked_count,
            "plain_pools": plain_count,
            "null_fee_pools": null_fee_count,
            "conflicts_count": len(conflicts),
            "invalid_records_count": len(invalid_records)
        },
        "conflicts": conflicts,
        "invalid_records": invalid_records
    }


def analyze_pairs_and_groups(
    merged_pools: Dict[str, Any],
    focus_pool_ids: Set[str]
) -> Dict[str, Any]:
    """
    Group pools by unordered token pairs and evaluate venue/fee-tier/hook groups.
    Identify ordinary 2-pool samepair outside focus watchlist.
    """
    pair_to_pools = defaultdict(list)
    for pid, info in merged_pools.items():
        pair_key = normalize_token_pair(info["token0"], info["token1"])
        pair_to_pools[pair_key].append(info)

    focus_pairs = set()
    for pid in focus_pool_ids:
        if pid in merged_pools:
            info = merged_pools[pid]
            focus_pairs.add(normalize_token_pair(info["token0"], info["token1"]))

    pair_groups: List[Dict[str, Any]] = []
    
    total_unique_pairs = len(pair_to_pools)
    pairs_exact_2_pools_total = 0
    pairs_ge_2_pools_total = 0
    
    pairs_exact_2_pools_outside_focus = 0
    pairs_ge_2_pools_outside_focus = 0
    
    pairs_cross_venue = 0
    pairs_multi_fee_tier = 0
    pairs_hooked_mixed = 0
    pairs_pure_hooked = 0
    pairs_pure_plain = 0

    for pair_key, p_list in pair_to_pools.items():
        count = len(p_list)
        if count == 2:
            pairs_exact_2_pools_total += 1
        if count >= 2:
            pairs_ge_2_pools_total += 1

        is_outside_focus = pair_key not in focus_pairs
        if is_outside_focus:
            if count == 2:
                pairs_exact_2_pools_outside_focus += 1
            if count >= 2:
                pairs_ge_2_pools_outside_focus += 1

        venues = set(p.get("venue") for p in p_list)
        fees = set(p.get("fee") for p in p_list)
        hooked_statuses = set(p.get("is_hooked") for p in p_list)

        if len(venues) > 1:
            pairs_cross_venue += 1
        if len(fees) > 1:
            pairs_multi_fee_tier += 1
        
        if True in hooked_statuses and False in hooked_statuses:
            pairs_hooked_mixed += 1
        elif True in hooked_statuses:
            pairs_pure_hooked += 1
        else:
            pairs_pure_plain += 1

        pair_groups.append({
            "token0": pair_key[0],
            "token1": pair_key[1],
            "pool_count": count,
            "venues": sorted(list(str(v) for v in venues)),
            "is_cross_venue": len(venues) > 1,
            "fees_pips": sorted([f for f in fees if f is not None]),
            "has_null_fee": None in fees,
            "in_focus_pairs": pair_key in focus_pairs,
            "is_outside_focus": is_outside_focus,
            "pool_ids": [p["pool_id"] for p in p_list]
        })

    return {
        "total_unique_pairs": total_unique_pairs,
        "pairs_exact_2_pools_total": pairs_exact_2_pools_total,
        "pairs_ge_2_pools_total": pairs_ge_2_pools_total,
        "pairs_exact_2_pools_outside_focus": pairs_exact_2_pools_outside_focus,
        "pairs_ge_2_pools_outside_focus": pairs_ge_2_pools_outside_focus,
        "pairs_cross_venue": pairs_cross_venue,
        "pairs_multi_fee_tier": pairs_multi_fee_tier,
        "pairs_hooked_mixed": pairs_hooked_mixed,
        "pairs_pure_hooked": pairs_pure_hooked,
        "pairs_pure_plain": pairs_pure_plain,
        "pair_to_pools": pair_to_pools,
        "pair_groups_sample": pair_groups[:100]  # Sample bounded
    }


def enumerate_triangles_and_cycles(
    pair_to_pools: Dict[Tuple[str, str], List[Dict[str, Any]]],
    sample_cap: int = 500
) -> Dict[str, Any]:
    """
    Enumerate conditional token triangles (currency rings) and pool cycles.
    Deterministic bounded max output samples.
    Counts calculated completely and exactly; samples truncated with TRUNCATED flag.
    Rotation normalized.
    """
    # Build token adjacency graph
    adj: Dict[str, Set[str]] = defaultdict(set)
    for (t0, t1) in pair_to_pools.keys():
        adj[t0].add(t1)
        adj[t1].add(t0)

    all_tokens = sorted(list(adj.keys()))
    
    unordered_triangles: List[Tuple[str, str, str]] = []
    exact_pool_cycles_count = 0
    
    triangle_edge_multiplicities: List[Dict[str, Any]] = []

    for ta in all_tokens:
        neighbors_a = adj[ta]
        for tb in neighbors_a:
            if tb <= ta:
                continue
            common = neighbors_a & adj[tb]
            for tc in common:
                if tc <= tb:
                    continue
                # Unordered triangle ta < tb < tc
                unordered_triangles.append((ta, tb, tc))
                
                p_ab = len(pair_to_pools[normalize_token_pair(ta, tb)])
                p_bc = len(pair_to_pools[normalize_token_pair(tb, tc)])
                p_ca = len(pair_to_pools[normalize_token_pair(tc, ta)])
                combos = p_ab * p_bc * p_ca
                exact_pool_cycles_count += combos
                
                triangle_edge_multiplicities.append({
                    "triangle": (ta, tb, tc),
                    "edge_ab_pools": p_ab,
                    "edge_bc_pools": p_bc,
                    "edge_ca_pools": p_ca,
                    "cycle_combos": combos
                })

    # Sort triangle_edge_multiplicities deterministically by triangle tokens
    triangle_edge_multiplicities.sort(key=lambda x: x["triangle"])

    # Sample pool cycles deterministically up to sample_cap
    sampled_pool_cycles: List[Dict[str, Any]] = []
    is_truncated = False

    for item in triangle_edge_multiplicities:
        ta, tb, tc = item["triangle"]
        pools_ab = sorted([p["pool_id"] for p in pair_to_pools[normalize_token_pair(ta, tb)]])
        pools_bc = sorted([p["pool_id"] for p in pair_to_pools[normalize_token_pair(tb, tc)]])
        pools_ca = sorted([p["pool_id"] for p in pair_to_pools[normalize_token_pair(tc, ta)]])
        
        for pab in pools_ab:
            for pbc in pools_bc:
                for pca in pools_ca:
                    if len(sampled_pool_cycles) < sample_cap:
                        sampled_pool_cycles.append({
                            "currency_ring": [ta, tb, tc],
                            "pool_cycle": [pab, pbc, pca]
                        })
                    else:
                        is_truncated = True
                        break
                if is_truncated:
                    break
            if is_truncated:
                break
        if is_truncated:
            break

    # Directed ring counts
    directed_rings_count = len(unordered_triangles) * 2
    directed_pool_cycles_count = exact_pool_cycles_count * 2

    return {
        "tokens_in_graph": len(all_tokens),
        "unique_currency_rings_unordered": len(unordered_triangles),
        "unique_currency_rings_directed": directed_rings_count,
        "exact_pool_cycles_count_unordered": exact_pool_cycles_count,
        "exact_pool_cycles_count_directed": directed_pool_cycles_count,
        "sample_cap": sample_cap,
        "samples_yielded": len(sampled_pool_cycles),
        "is_truncated": is_truncated or (exact_pool_cycles_count > sample_cap),
        "sampled_pool_cycles": sampled_pool_cycles,
        "triangle_summaries_sample": triangle_edge_multiplicities[:100]
    }


def load_strictcash_fixtures(
    t022_path: str,
    t047_path: str
) -> Dict[str, Any]:
    """Load T022 and T047 strictcash files if present, else report missing."""
    res = {
        "t022": {"loaded": False, "pools": [], "filepath": t022_path},
        "t047": {"loaded": False, "cases": [], "filepath": t047_path}
    }
    if os.path.exists(t022_path):
        try:
            with open(t022_path, "r", encoding="utf-8") as f:
                d = json.load(f)
                pools = [p["pool_address"].lower() for p in d.get("unique_pools", []) if "pool_address" in p]
                res["t022"]["pools"] = pools
                res["t022"]["loaded"] = True
        except Exception as e:
            res["t022"]["error"] = str(e)
            
    if os.path.exists(t047_path):
        try:
            with open(t047_path, "r", encoding="utf-8") as f:
                d = json.load(f)
                res["t047"]["cases"] = d.get("cases", [])
                res["t047"]["loaded"] = True
        except Exception as e:
            res["t047"]["error"] = str(e)
            
    return res


def evaluate_strictcash_overlap(
    merged_pools: Dict[str, Any],
    focus_pool_ids: Set[str],
    pair_to_pools: Dict[Tuple[str, str], List[Dict[str, Any]]],
    strictcash_data: Dict[str, Any]
) -> Dict[str, Any]:
    """
    Annotate overlap of wide graph with T022 (55 cashpools) and T047 (37 cashrings).
    Rank buckets as historical structural exposure (no execution $/h claim).
    """
    union_pool_keys = set(k.lower() for k in merged_pools.keys())
    focus_pool_keys = set(k.lower() for k in focus_pool_ids)

    # T022 Overlap
    t022_info = strictcash_data["t022"]
    t022_pools = t022_info["pools"]
    n_t022 = len(t022_pools)
    
    t022_in_union = sum(1 for p in t022_pools if p in union_pool_keys)
    t022_in_focus = sum(1 for p in t022_pools if p in focus_pool_keys)
    t022_outside_focus = t022_in_union - t022_in_focus

    t022_degenerate = (n_t022 < 5)

    # T047 Overlap
    t047_info = strictcash_data["t047"]
    t047_cases = t047_info["cases"]
    
    bucket_counts: Dict[str, int] = defaultdict(int)
    bucket_edges_in_union: Dict[str, int] = defaultdict(int)
    bucket_edges_in_focus: Dict[str, int] = defaultdict(int)

    # Filter 3-leg cases
    tri_cases = [c for c in t047_cases if c.get("bucket") in ("exact", "rotation", "reverse", "absent_poolset")]
    n_tri_cases = len(tri_cases)
    tri_degenerate = (n_tri_cases < 5)

    for c in tri_cases:
        bucket = c.get("bucket", "UNKNOWN")
        bucket_counts[bucket] += 1
        tokens = [t.lower() for t in c.get("tokens", [])]
        if len(tokens) >= 4:
            edges = [
                normalize_token_pair(tokens[0], tokens[1]),
                normalize_token_pair(tokens[1], tokens[2]),
                normalize_token_pair(tokens[2], tokens[3])
            ]
            all_in_union = all(e in pair_to_pools for e in edges)
            all_in_focus = all(
                any(p["source_presence"]["in_focus"] for p in pair_to_pools.get(e, []))
                for e in edges
            )
            if all_in_union:
                bucket_edges_in_union[bucket] += 1
            if all_in_focus:
                bucket_edges_in_focus[bucket] += 1

    return {
        "t022": {
            "total_pools": n_t022,
            "degenerate": t022_degenerate,
            "in_union_widegraph": t022_in_union,
            "in_focus_watchlist": t022_in_focus,
            "difference_union_minus_focus": t022_outside_focus,
            "ratio_union": (t022_in_union / n_t022) if n_t022 > 0 else "DEGENERATE",
            "ratio_focus": (t022_in_focus / n_t022) if n_t022 > 0 else "DEGENERATE"
        },
        "t047": {
            "total_3leg_cases": n_tri_cases,
            "degenerate": tri_degenerate,
            "bucket_counts": dict(bucket_counts),
            "bucket_edges_in_union": dict(bucket_edges_in_union),
            "bucket_edges_in_focus": dict(bucket_edges_in_focus)
        }
    }


def assemble_dynamic_verdicts(
    merge_counts: Dict[str, Any],
    pair_metrics: Dict[str, Any],
    triangle_metrics: Dict[str, Any],
    overlap_metrics: Dict[str, Any]
) -> Dict[str, Any]:
    """
    Assemble purely numerical dynamic verdicts without pre-baked static sentences.
    Flag DEGENERATE cohorts when sample size is small or denominator is zero.
    Never use empty adjectives; always provide computed values and differences.
    """
    verdicts: Dict[str, Any] = {}

    # Verdict 1: Merge Consistency & Conflicts
    conflicts_n = merge_counts["conflicts_count"]
    invalid_n = merge_counts["invalid_records_count"]
    total_union = merge_counts["union_total"]

    if total_union == 0:
        verdicts["merge_status"] = "DEGENERATE_EMPTY_UNION_GRAPH"
    elif conflicts_n == 0 and invalid_n == 0:
        verdicts["merge_status"] = f"ZERO_CONFLICTS_VERIFIED (conflicts={conflicts_n}, invalid={invalid_n}, total={total_union})"
    else:
        verdicts["merge_status"] = f"CONFLICTS_DETECTED (conflicts={conflicts_n}, invalid={invalid_n}, total={total_union})"

    # Verdict 2: Widegraph vs Focus Expansion Difference
    focus_only = merge_counts["focus_only"]
    formal_only = merge_counts["formal_only"]
    intersection = merge_counts["intersection"]
    focus_total = intersection + focus_only
    diff_union_focus = total_union - focus_total

    verdicts["graph_expansion"] = {
        "union_total": total_union,
        "focus_total": focus_total,
        "numerical_difference": diff_union_focus,
        "expansion_ratio": (total_union / focus_total) if focus_total > 0 else "DEGENERATE",
        "statement": f"union_total={total_union} vs focus_total={focus_total}, diff={diff_union_focus}"
    }

    # Verdict 3: 2-Pool Samepair Outside Focus
    p_exact_2_out = pair_metrics["pairs_exact_2_pools_outside_focus"]
    p_ge_2_out = pair_metrics["pairs_ge_2_pools_outside_focus"]
    p_total = pair_metrics["total_unique_pairs"]

    verdicts["outside_focus_samepair"] = {
        "total_unique_pairs": p_total,
        "exact_2_pools_outside_focus": p_exact_2_out,
        "ge_2_pools_outside_focus": p_ge_2_out,
        "statement": f"exact_2_pools_outside={p_exact_2_out}, ge_2_pools_outside={p_ge_2_out}, total_pairs={p_total}"
    }

    # Verdict 4: Enumeration & Truncation
    rings_n = triangle_metrics["unique_currency_rings_unordered"]
    cycles_n = triangle_metrics["exact_pool_cycles_count_unordered"]
    is_trunc = triangle_metrics["is_truncated"]
    sample_cap = triangle_metrics["sample_cap"]

    verdicts["enumeration"] = {
        "currency_rings_count": rings_n,
        "exact_pool_cycles_count": cycles_n,
        "sample_cap": sample_cap,
        "is_truncated": is_trunc,
        "statement": f"rings={rings_n}, exact_pool_cycles={cycles_n}, sample_cap={sample_cap}, is_truncated={is_trunc}"
    }

    # Verdict 5: Historical Strictcash Structural Overlap
    t022_m = overlap_metrics["t022"]
    t047_m = overlap_metrics["t047"]

    if t022_m["degenerate"]:
        verdicts["t022_verdict"] = "DEGENERATE_SAMPLE_TOO_SMALL"
    else:
        verdicts["t022_verdict"] = (
            f"t022_in_union={t022_m['in_union_widegraph']}/{t022_m['total_pools']}, "
            f"in_focus={t022_m['in_focus_watchlist']}/{t022_m['total_pools']}, "
            f"diff={t022_m['difference_union_minus_focus']}"
        )

    if t047_m["degenerate"]:
        verdicts["t047_verdict"] = "DEGENERATE_SAMPLE_TOO_SMALL"
    else:
        verdicts["t047_verdict"] = (
            f"t047_tri_cases={t047_m['total_3leg_cases']}, "
            f"bucket_counts={t047_m['bucket_counts']}"
        )

    # Disclaimer
    verdicts["negative_and_neutral_disclaimer"] = (
        "TOPOLOGY_ONLY_NOT_PNL: All edges and cycles represent static pool metadata existence. "
        "Spot quote validity, liquidity depth, hook dynamic fee, caller accessibility, "
        "and execution profit are UNKNOWN and cannot be claimed from topology alone."
    )

    return verdicts


def run_widegraph_pipeline(
    formal_path: str,
    focus_path: str,
    t022_path: str,
    t047_path: str,
    out_dir: str,
    sample_cap: int = 500
) -> Dict[str, Any]:
    """Run full pipeline and save output artifacts."""
    formal_sha = compute_sha256(formal_path)
    focus_sha = compute_sha256(focus_path)
    
    formal_pools, formal_meta = load_formal_inputs_pools(formal_path)
    focus_pools, focus_meta = load_focus_watchlist_pools(focus_path)
    
    focus_pool_ids = set(focus_pools.keys())
    
    # 1. Merge & Validate
    merge_res = merge_and_validate_pools(formal_pools, focus_pools)
    merged_pools = merge_res["merged_pools"]
    merge_counts = merge_res["counts"]
    
    # 2. Pair groups & samepair outside focus
    pair_res = analyze_pairs_and_groups(merged_pools, focus_pool_ids)
    
    # 3. Enumerate triangles & cycles
    triangle_res = enumerate_triangles_and_cycles(
        pair_res["pair_to_pools"],
        sample_cap=sample_cap
    )
    
    # 4. Strictcash overlap
    strictcash_fixtures = load_strictcash_fixtures(t022_path, t047_path)
    overlap_res = evaluate_strictcash_overlap(
        merged_pools,
        focus_pool_ids,
        pair_res["pair_to_pools"],
        strictcash_fixtures
    )
    
    # 5. Dynamic verdicts
    verdicts = assemble_dynamic_verdicts(
        merge_counts,
        pair_res,
        triangle_res,
        overlap_res
    )

    result_data = {
        "metadata": {
            "task": "T052_widegraph",
            "formal_path": formal_path,
            "formal_sha256": formal_sha,
            "formal_pool_count": formal_meta.get("pool_count", 0),
            "focus_path": focus_path,
            "focus_sha256": focus_sha,
            "focus_pool_count": focus_meta.get("pool_count", 0),
            "t022_path": t022_path,
            "t047_path": t047_path,
            "sample_cap": sample_cap
        },
        "merge_counts": merge_counts,
        "conflicts": merge_res["conflicts"],
        "invalid_records": merge_res["invalid_records"],
        "pair_summary": {
            "total_unique_pairs": pair_res["total_unique_pairs"],
            "pairs_exact_2_pools_total": pair_res["pairs_exact_2_pools_total"],
            "pairs_ge_2_pools_total": pair_res["pairs_ge_2_pools_total"],
            "pairs_exact_2_pools_outside_focus": pair_res["pairs_exact_2_pools_outside_focus"],
            "pairs_ge_2_pools_outside_focus": pair_res["pairs_ge_2_pools_outside_focus"],
            "pairs_cross_venue": pair_res["pairs_cross_venue"],
            "pairs_multi_fee_tier": pair_res["pairs_multi_fee_tier"],
            "pairs_hooked_mixed": pair_res["pairs_hooked_mixed"],
            "pairs_pure_hooked": pair_res["pairs_pure_hooked"],
            "pairs_pure_plain": pair_res["pairs_pure_plain"]
        },
        "triangle_topology": {
            "tokens_in_graph": triangle_res["tokens_in_graph"],
            "unique_currency_rings_unordered": triangle_res["unique_currency_rings_unordered"],
            "unique_currency_rings_directed": triangle_res["unique_currency_rings_directed"],
            "exact_pool_cycles_count_unordered": triangle_res["exact_pool_cycles_count_unordered"],
            "exact_pool_cycles_count_directed": triangle_res["exact_pool_cycles_count_directed"],
            "sample_cap": triangle_res["sample_cap"],
            "samples_yielded": triangle_res["samples_yielded"],
            "is_truncated": triangle_res["is_truncated"],
            "sampled_pool_cycles": triangle_res["sampled_pool_cycles"],
            "triangle_summaries_sample": triangle_res["triangle_summaries_sample"]
        },
        "strictcash_overlap": overlap_res,
        "verdicts": verdicts
    }

    # Save to OUT_DIR if accessible
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
        primary_output_path = os.path.join(out_dir, "t052_widegraph_primary.json")
        with open(primary_output_path, "w", encoding="utf-8") as f:
            json.dump(result_data, f, indent=2)

    return result_data


def main():
    parser = argparse.ArgumentParser(description="T052 Wide-Graph Opportunity Topology Census")
    parser.add_argument(
        "--formal-inputs",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T002-capture/formal-inputs.jsonl",
        help="Path to formal-inputs.jsonl"
    )
    parser.add_argument(
        "--focus-watchlist",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T031_focus_inputs/tri3_focus_watchlist.json",
        help="Path to tri3_focus_watchlist.json"
    )
    parser.add_argument(
        "--t022-path",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T022_poolfootprint/T022_poolfootprint_primary.json",
        help="Path to T022 primary json"
    )
    parser.add_argument(
        "--t047-path",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T047_primary_independent.json",
        help="Path to T047 primary json"
    )
    parser.add_argument(
        "--out-dir",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T052_widegraph",
        help="Path to output directory"
    )
    parser.add_argument(
        "--sample-cap",
        type=int,
        default=500,
        help="Maximum sample size for pool cycles output"
    )
    
    args = parser.parse_args()
    
    res = run_widegraph_pipeline(
        formal_path=args.formal_inputs,
        focus_path=args.focus_watchlist,
        t022_path=args.t022_path,
        t047_path=args.t047_path,
        out_dir=args.out_dir,
        sample_cap=args.sample_cap
    )
    
    print(json.dumps({
        "status": "COMPLETED",
        "union_total": res["merge_counts"]["union_total"],
        "conflicts": res["merge_counts"]["conflicts_count"],
        "unique_currency_rings": res["triangle_topology"]["unique_currency_rings_unordered"],
        "exact_pool_cycles": res["triangle_topology"]["exact_pool_cycles_count_unordered"],
        "is_truncated": res["triangle_topology"]["is_truncated"],
        "verdicts": res["verdicts"]
    }, indent=2))


if __name__ == "__main__":
    main()
