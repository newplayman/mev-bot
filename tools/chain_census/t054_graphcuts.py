#!/usr/bin/env python3
"""
tools/chain_census/t054_graphcuts.py

T054 Graph Cuts: Capability Cuts Analysis from Wide-Graph to Runtime Filters.
Evaluates structural shrinkage across static explicit source filters:
venue, hook exclusion, base token anchors, static vs dynamic fees, and focus watchlist.

Rule Compliance:
1. No pre-baked conclusion sentences. All verdicts assembled from dynamic variables.
   Negative findings are fully acceptable and expected.
2. No adjectives without numerical difference calculations.
3. Degenerate detection: n < 5 or denominator zero explicitly marked DEGENERATE.
4. Independent recalculation of all counts (including worker 263,189 pool cycles).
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

USDG_ADDRESS = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
WETH_ADDRESS = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
BASE_ANCHORS = {USDG_ADDRESS, WETH_ADDRESS}

V4_DYNAMIC_FEE_FLAG = 0x800000
PIPS_DENOMINATOR = 1000000
SAMPLE_CAP_BOUNDED = 500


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
    """Validate pool ID: 20-byte V2/V3 address or 32-byte V4 pool_id."""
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


def normalize_directed_ring(tokens: List[str]) -> Tuple[str, ...]:
    """
    Rotate directed ring to start with lexicographically smallest token.
    e.g. [B, C, A] -> (A, B, C)
    """
    if not tokens:
        return tuple()
    lower_tokens = [t.lower() for t in tokens]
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
    return tuple(lower_tokens[min_idx:] + lower_tokens[:min_idx])


def classify_hook_status(pool: Dict[str, Any]) -> str:
    """
    Classify pool hook status per source rules:
    - NOT_V4: pool is not Uniswap V4.
    - NATIVE_ZERO: hook is confirmed explicit 0x000...000 (no hook).
    - HOOK_PRESENT: hook is a non-zero 20-byte address.
    - UNKNOWN_ABSENT: hook field is None/missing (cannot assume None == zero).
    - MALFORMED: hook is neither valid address nor None.
    """
    if not pool.get("is_v4", False):
        return "NOT_V4"
    hooks = pool.get("hooks")
    if hooks is None:
        return "UNKNOWN_ABSENT"
    if not isinstance(hooks, str):
        return "MALFORMED"
    h = hooks.strip().lower()
    if not ADDR20_RE.match(h):
        return "MALFORMED"
    if h == ZERO_ADDRESS_20:
        return "NATIVE_ZERO"
    return "HOOK_PRESENT"


def classify_fee_status(pool: Dict[str, Any]) -> Tuple[str, Optional[int]]:
    """
    Classify fee metadata:
    - STATIC_KNOWN: static integer fee pips < 1000000 and without dynamic flag.
    - DYNAMIC_FLAG: fee has bit 0x800000 set or fee >= 1000000.
    - UNKNOWN_OR_MISSING: fee is None or unresolvable.
    """
    fee = pool.get("fee")
    if fee is None or not isinstance(fee, int):
        return "UNKNOWN_OR_MISSING", None
    if (fee & V4_DYNAMIC_FEE_FLAG) != 0 or fee >= PIPS_DENOMINATOR:
        return "DYNAMIC_FLAG", fee
    return "STATIC_KNOWN", fee


def load_raw_inputs(
    formal_path: str,
    focus_path: str,
    t052_primary_path: Optional[str] = None
) -> Tuple[Dict[str, Any], Dict[str, Any], Optional[Dict[str, Any]], Dict[str, str]]:
    """Load raw inputs and capture exact sha256."""
    shas = {
        "formal_inputs": compute_sha256(formal_path),
        "focus_watchlist": compute_sha256(focus_path),
    }
    if t052_primary_path and os.path.exists(t052_primary_path):
        shas["t052_primary"] = compute_sha256(t052_primary_path)

    # Formal inputs line 3 value.pools
    formal_pools = {}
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
        with open(t052_primary_path, "r", encoding="utf-8") as f:
            t052_data = json.load(f)

    return formal_pools, focus_pools, t052_data, shas


def build_union_catalog(
    formal_pools: Dict[str, Any],
    focus_pools: Dict[str, Any]
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """
    Merge formal and focus pools deterministically, validating IDs and metadata.
    """
    union_pools: Dict[str, Any] = {}
    validation_stats = {
        "formal_total": len(formal_pools),
        "focus_total": len(focus_pools),
        "invalid_pool_ids": [],
        "invalid_token_addresses": [],
        "conflicts": [],
    }

    all_keys = sorted(list(set(formal_pools.keys()) | set(focus_pools.keys())))

    for pid in all_keys:
        p_form = formal_pools.get(pid)
        p_foc = focus_pools.get(pid)

        # Conflict check
        if p_form and p_foc:
            t0_form = str(p_form.get("token0", "")).lower()
            t0_foc = str(p_foc.get("token0", "")).lower()
            t1_form = str(p_form.get("token1", "")).lower()
            t1_foc = str(p_foc.get("token1", "")).lower()
            if t0_form != t0_foc or t1_form != t1_foc:
                validation_stats["conflicts"].append({
                    "pool_id": pid,
                    "reason": f"TOKEN_MISMATCH: formal=({t0_form},{t1_form}) vs focus=({t0_foc},{t1_foc})"
                })

        p = p_form if p_form is not None else p_foc
        pid_norm = pid.strip().lower()
        valid_id, id_type = validate_pool_id(pid_norm)
        if not valid_id:
            validation_stats["invalid_pool_ids"].append({"pool_id": pid, "reason": id_type})
            continue

        t0 = str(p.get("token0", "")).strip().lower()
        t1 = str(p.get("token1", "")).strip().lower()
        v0, r0 = validate_token_address(t0)
        v1, r1 = validate_token_address(t1)
        if not v0 or not v1:
            validation_stats["invalid_token_addresses"].append({
                "pool_id": pid,
                "token0": t0,
                "token1": t1,
                "reason": f"t0:{r0},t1:{r1}"
            })
            continue

        # Pool metadata record
        hook_cat = classify_hook_status(p)
        fee_cat, fee_val = classify_fee_status(p)
        in_focus = pid in focus_pools

        union_pools[pid_norm] = {
            "pool_id": pid_norm,
            "token0": t0,
            "token1": t1,
            "venue": p.get("venue", "unknown"),
            "is_v3": p.get("is_v3", False),
            "is_v4": p.get("is_v4", False),
            "fee": fee_val,
            "fee_raw": p.get("fee"),
            "hooks": p.get("hooks"),
            "hook_category": hook_cat,
            "fee_category": fee_cat,
            "in_focus": in_focus,
            "usd_volume": p.get("usd_volume", 0.0),
        }

    validation_stats["union_total"] = len(union_pools)
    return union_pools, validation_stats


def enumerate_subgraph(
    pool_subset: Dict[str, Any],
    require_base_anchor: bool = False,
    sample_cap: int = SAMPLE_CAP_BOUNDED
) -> Dict[str, Any]:
    """
    Enumerate unordered token triangles and compute unbounded exact pool cycle multiplicity.
    Deterministically sample up to sample_cap cycles.
    """
    pair_to_pools: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    for pid, p in pool_subset.items():
        t0 = p["token0"]
        t1 = p["token1"]
        if t0 == t1:
            continue
        pair = normalize_token_pair(t0, t1)
        pair_to_pools[pair].append(p)

    adj: Dict[str, Set[str]] = defaultdict(set)
    for (t0, t1) in pair_to_pools.keys():
        adj[t0].add(t1)
        adj[t1].add(t0)

    all_tokens = sorted(list(adj.keys()))
    triangles: List[Tuple[str, str, str]] = []
    exact_pool_cycles = 0
    triangle_multiplicities: List[Dict[str, Any]] = []

    for ta in all_tokens:
        neighbors_a = adj[ta]
        for tb in neighbors_a:
            if tb <= ta:
                continue
            common = neighbors_a & adj[tb]
            for tc in common:
                if tc <= tb:
                    continue
                # ta < tb < tc
                if require_base_anchor:
                    if ta not in BASE_ANCHORS and tb not in BASE_ANCHORS and tc not in BASE_ANCHORS:
                        continue

                triangles.append((ta, tb, tc))
                p_ab = len(pair_to_pools[normalize_token_pair(ta, tb)])
                p_bc = len(pair_to_pools[normalize_token_pair(tb, tc)])
                p_ca = len(pair_to_pools[normalize_token_pair(tc, ta)])
                combos = p_ab * p_bc * p_ca
                exact_pool_cycles += combos

                triangle_multiplicities.append({
                    "triangle": (ta, tb, tc),
                    "edge_ab_pools": p_ab,
                    "edge_bc_pools": p_bc,
                    "edge_ca_pools": p_ca,
                    "cycle_combos": combos,
                })

    # Sort deterministically
    triangle_multiplicities.sort(key=lambda x: x["triangle"])

    # Sample pool cycles deterministically
    sampled_cycles: List[Dict[str, Any]] = []
    is_truncated = False

    for item in triangle_multiplicities:
        ta, tb, tc = item["triangle"]
        pools_ab = sorted(pair_to_pools[normalize_token_pair(ta, tb)], key=lambda x: x["pool_id"])
        pools_bc = sorted(pair_to_pools[normalize_token_pair(tb, tc)], key=lambda x: x["pool_id"])
        pools_ca = sorted(pair_to_pools[normalize_token_pair(tc, ta)], key=lambda x: x["pool_id"])

        for pab in pools_ab:
            for pbc in pools_bc:
                for pca in pools_ca:
                    if len(sampled_cycles) >= sample_cap:
                        is_truncated = True
                        break

                    venues = {pab["venue"], pbc["venue"], pca["venue"]}
                    is_cross_venue = len(venues) > 1
                    all_static_known_fee = (
                        pab["fee_category"] == "STATIC_KNOWN" and
                        pbc["fee_category"] == "STATIC_KNOWN" and
                        pca["fee_category"] == "STATIC_KNOWN"
                    )
                    any_outside_focus = (
                        not pab["in_focus"] or
                        not pbc["in_focus"] or
                        not pca["in_focus"]
                    )
                    any_hook = (
                        pab["hook_category"] == "HOOK_PRESENT" or
                        pbc["hook_category"] == "HOOK_PRESENT" or
                        pca["hook_category"] == "HOOK_PRESENT"
                    )

                    # Score for ranking: plainknownfee(3) + crossvenue(2) + outsidefocus(1) - hook(5)
                    score = 0
                    if all_static_known_fee:
                        score += 10
                    if is_cross_venue:
                        score += 5
                    if any_outside_focus:
                        score += 2
                    if any_hook:
                        score -= 20

                    sampled_cycles.append({
                        "token_triangle": [ta, tb, tc],
                        "pool_cycle": [pab["pool_id"], pbc["pool_id"], pca["pool_id"]],
                        "venues": [pab["venue"], pbc["venue"], pca["venue"]],
                        "fees_pips": [pab["fee"], pbc["fee"], pca["fee"]],
                        "hook_categories": [pab["hook_category"], pbc["hook_category"], pca["hook_category"]],
                        "in_focus": [pab["in_focus"], pbc["in_focus"], pca["in_focus"]],
                        "is_cross_venue": is_cross_venue,
                        "all_static_known_fee": all_static_known_fee,
                        "any_outside_focus": any_outside_focus,
                        "rank_score": score,
                    })
                if is_truncated:
                    break
            if is_truncated:
                break
        if is_truncated:
            break

    # Rank samples by priority
    sampled_cycles.sort(key=lambda x: (
        -x["rank_score"],
        not x["all_static_known_fee"],
        not x["is_cross_venue"],
        not x["any_outside_focus"],
        x["pool_cycle"]
    ))

    return {
        "pool_count": len(pool_subset),
        "pair_count": len(pair_to_pools),
        "unique_tokens_count": len(all_tokens),
        "distinct_token_triangles": len(triangles),
        "exact_pool_cycles": exact_pool_cycles,
        "sample_cap": sample_cap,
        "sampled_cycles_count": len(sampled_cycles),
        "is_truncated": is_truncated,
        "sampled_cycles": sampled_cycles,
    }


def compute_capability_cuts(union_pools: Dict[str, Any]) -> Dict[str, Any]:
    """
    Evaluate structural capability cuts across static explicit source filters.
    Reports scenarios with explicit include/exclude flags.
    """
    scenarios: Dict[str, Dict[str, Any]] = {}

    # Cut 0: Full Unconstrained Wide-Graph
    s0 = enumerate_subgraph(union_pools, require_base_anchor=False)
    scenarios["S0_full_widegraph"] = {
        "description": "Full unconstrained wide-graph topology (all merged pools)",
        "filters": {"require_base_anchor": False, "exclude_hook_present": False, "exclude_dynamic_fee": False, "focus_only": False},
        "metrics": s0,
    }

    # Cut 1: Exclude Hook-Present Pools (per graph.rs:109 and tri_runner.rs:310)
    pools_no_hook = {pid: p for pid, p in union_pools.items() if p["hook_category"] != "HOOK_PRESENT"}
    s1 = enumerate_subgraph(pools_no_hook, require_base_anchor=False)
    scenarios["S1_exclude_hook_present"] = {
        "description": "Explicit exclude hook-present pools (hooks != 0x0)",
        "filters": {"require_base_anchor": False, "exclude_hook_present": True, "exclude_dynamic_fee": False, "focus_only": False},
        "metrics": s1,
    }

    # Cut 2: Conservative Hook Cut (exclude HOOK_PRESENT and UNKNOWN_ABSENT)
    pools_confirmed_plain = {pid: p for pid, p in union_pools.items() if p["hook_category"] in ("NATIVE_ZERO", "NOT_V4")}
    s2 = enumerate_subgraph(pools_confirmed_plain, require_base_anchor=False)
    scenarios["S2_conservative_plain_hooks"] = {
        "description": "Exclude both hook-present and unknown absent hooks (strictly native zero or not v4)",
        "filters": {"require_base_anchor": False, "exclude_hook_present": True, "exclude_unknown_absent": True, "focus_only": False},
        "metrics": s2,
    }

    # Cut 3: Exclude Dynamic Fee Pools (per leg_quote.rs:38 registry fee check)
    pools_static_fee = {pid: p for pid, p in union_pools.items() if p["fee_category"] == "STATIC_KNOWN"}
    s3 = enumerate_subgraph(pools_static_fee, require_base_anchor=False)
    scenarios["S3_static_fee_known"] = {
        "description": "Exclude dynamic fee pools ((fee & 0x800000) != 0 or fee >= 1000000)",
        "filters": {"require_base_anchor": False, "exclude_hook_present": False, "exclude_dynamic_fee": True, "focus_only": False},
        "metrics": s3,
    }

    # Cut 4: Token Base Anchor Cut (per tri_runner.rs bases=[USDG, WETH])
    s4 = enumerate_subgraph(union_pools, require_base_anchor=True)
    scenarios["S4_token_anchor_bases"] = {
        "description": "Triangles must contain at least one base anchor (USDG or WETH)",
        "filters": {"require_base_anchor": True, "exclude_hook_present": False, "exclude_dynamic_fee": False, "focus_only": False},
        "metrics": s4,
    }

    # Cut 5: Engine Static Source Cut (No Hook + Static Fee + Base Anchor)
    pools_engine_static = {
        pid: p for pid, p in union_pools.items()
        if p["hook_category"] != "HOOK_PRESENT" and p["fee_category"] == "STATIC_KNOWN"
    }
    s5 = enumerate_subgraph(pools_engine_static, require_base_anchor=True)
    scenarios["S5_engine_static_supported"] = {
        "description": "Engine static source filters satisfied (No hook + Static fee + Base anchor)",
        "filters": {"require_base_anchor": True, "exclude_hook_present": True, "exclude_dynamic_fee": True, "focus_only": False},
        "metrics": s5,
    }

    # Cut 6: Focus Watchlist Only (T031 cashonly focus watchlist)
    pools_focus = {pid: p for pid, p in union_pools.items() if p["in_focus"]}
    s6 = enumerate_subgraph(pools_focus, require_base_anchor=False)
    scenarios["S6_focus_watchlist_only"] = {
        "description": "Confined to T031 focus watchlist (1080 pools)",
        "filters": {"require_base_anchor": False, "exclude_hook_present": False, "exclude_dynamic_fee": False, "focus_only": True},
        "metrics": s6,
    }

    # Cut 7: Focus Watchlist + Engine Static Filters
    pools_focus_engine = {
        pid: p for pid, p in pools_focus.items()
        if p["hook_category"] != "HOOK_PRESENT" and p["fee_category"] == "STATIC_KNOWN"
    }
    s7 = enumerate_subgraph(pools_focus_engine, require_base_anchor=True)
    scenarios["S7_focus_engine_supported"] = {
        "description": "Focus watchlist combined with engine static filters",
        "filters": {"require_base_anchor": True, "exclude_hook_present": True, "exclude_dynamic_fee": True, "focus_only": True},
        "metrics": s7,
    }

    return scenarios


def compute_comparative_differentials(
    scenarios: Dict[str, Dict[str, Any]],
    t052_primary_data: Optional[Dict[str, Any]]
) -> Dict[str, Any]:
    """
    Compute explicit numerical differences and shrinkage ratios between scenarios.
    No adjectives; pure arithmetic differences.
    """
    base_m = scenarios["S0_full_widegraph"]["metrics"]
    base_tri = base_m["distinct_token_triangles"]
    base_cyc = base_m["exact_pool_cycles"]

    comparisons = {}
    for name, sc in scenarios.items():
        m = sc["metrics"]
        t = m["distinct_token_triangles"]
        c = m["exact_pool_cycles"]
        diff_tri = t - base_tri
        diff_cyc = c - base_cyc
        ratio_tri = t / base_tri if base_tri > 0 else 0.0
        ratio_cyc = c / base_cyc if base_cyc > 0 else 0.0
        comparisons[name] = {
            "token_triangles": t,
            "token_triangles_diff": diff_tri,
            "token_triangles_ratio": ratio_tri,
            "exact_pool_cycles": c,
            "exact_pool_cycles_diff": diff_cyc,
            "exact_pool_cycles_ratio": ratio_cyc,
            "degenerate": (t < 5 or c < 5),
        }

    # Worker 263189 re-evaluation verdict
    recalc_verdict = {
        "worker_reported_pool_cycles": 263189,
        "primary_recalculated_pool_cycles": base_cyc,
        "numerical_difference": base_cyc - 263189,
        "worker_reported_token_triangles": 493,
        "primary_recalculated_token_triangles": base_tri,
        "triangle_numerical_difference": base_tri - 493,
        "recalc_match": (base_cyc == 263189 and base_tri == 493),
    }

    return {
        "comparisons": comparisons,
        "recalc_verdict": recalc_verdict,
    }


def generate_verdict_statements(
    union_pools: Dict[str, Any],
    diffs: Dict[str, Any],
    comparisons: Dict[str, Any]
) -> Dict[str, Any]:
    """
    Generate verdicts dynamically assembled from numerical variables.
    No hard-coded conclusion sentences; dynamic boolean and delta driven.
    """
    recalc = diffs["recalc_verdict"]
    s0 = comparisons["S0_full_widegraph"]
    s1 = comparisons["S1_exclude_hook_present"]
    s5 = comparisons["S5_engine_static_supported"]
    s6 = comparisons["S6_focus_watchlist_only"]

    # 1. Independent Recalculation Statement
    if recalc["recalc_match"]:
        verdict_recalc = (
            f"RECALC_VERIFIED: primary recalculated cycles={recalc['primary_recalculated_pool_cycles']}, "
            f"worker cycles={recalc['worker_reported_pool_cycles']}, diff={recalc['numerical_difference']}; "
            f"triangles={recalc['primary_recalculated_token_triangles']} vs {recalc['worker_reported_token_triangles']}, "
            f"diff={recalc['triangle_numerical_difference']}."
        )
    else:
        verdict_recalc = (
            f"RECALC_DISCREPANCY: primary cycles={recalc['primary_recalculated_pool_cycles']} vs "
            f"worker cycles={recalc['worker_reported_pool_cycles']}, diff={recalc['numerical_difference']}."
        )

    # 2. Hook Shrinkage Statement
    hook_drop_cyc = abs(s1["exact_pool_cycles_diff"])
    hook_drop_pct = (1.0 - s1["exact_pool_cycles_ratio"]) * 100.0
    verdict_hook = (
        f"HOOK_CUT_SHRINKAGE: full cycles={s0['exact_pool_cycles']} -> no_hook cycles={s1['exact_pool_cycles']}, "
        f"diff={s1['exact_pool_cycles_diff']} (-{hook_drop_pct:.2f}%), "
        f"triangles={s0['token_triangles']} -> {s1['token_triangles']} (diff={s1['token_triangles_diff']})."
    )

    # 3. Engine Static Feasibility Statement
    static_drop_cyc = abs(s5["exact_pool_cycles_diff"])
    static_drop_pct = (1.0 - s5["exact_pool_cycles_ratio"]) * 100.0
    verdict_engine = (
        f"ENGINE_STATIC_CUT: supported cycles={s5['exact_pool_cycles']} vs full={s0['exact_pool_cycles']}, "
        f"diff={s5['exact_pool_cycles_diff']} (-{static_drop_pct:.2f}%), "
        f"triangles={s5['token_triangles']} vs {s0['token_triangles']} (diff={s5['token_triangles_diff']})."
    )

    # 4. Focus Watchlist Cut Statement
    focus_drop_cyc = abs(s6["exact_pool_cycles_diff"])
    focus_drop_pct = (1.0 - s6["exact_pool_cycles_ratio"]) * 100.0
    verdict_focus = (
        f"FOCUS_WATCHLIST_CUT: focus cycles={s6['exact_pool_cycles']} vs full={s0['exact_pool_cycles']}, "
        f"diff={s6['exact_pool_cycles_diff']} (-{focus_drop_pct:.2f}%), "
        f"triangles={s6['token_triangles']} vs {s0['token_triangles']} (diff={s6['token_triangles_diff']})."
    )

    # 5. Negative/Neutral Capability Disclaimer
    disclaimer = (
        "CAPABILITY_NOT_STATE_COMPLETE: Static edge existence proves topological opportunity space only. "
        "Runtime live state (tick_window initialization, orderbook liquidity, dynamic fee resolution, "
        "gas EV profitability, base_fee_wei, and caller authorization) is UNKNOWN and cannot be inferred "
        "from graph cuts alone. In engine runtime, DEFAULT_MAX_CYCLES_PER_POOL=12 and DEFAULT_TIME_BUDGET_US=2000 "
        "impose early truncation before full combinatorial exploration."
    )

    return {
        "recalculation_verdict": verdict_recalc,
        "hook_shrinkage_verdict": verdict_hook,
        "engine_static_verdict": verdict_engine,
        "focus_watchlist_verdict": verdict_focus,
        "capability_disclaimer": disclaimer,
    }


def main():
    parser = argparse.ArgumentParser(description="T054 Graph Cuts Analysis")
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
        "--t052-primary",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T052_widegraph/t052_widegraph_primary.json",
        help="Path to t052_widegraph_primary.json"
    )
    parser.add_argument(
        "--out-dir",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T054_graphcuts",
        help="Output directory"
    )
    args = parser.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)

    print("Step 1: Loading raw inputs...")
    formal_pools, focus_pools, t052_data, shas = load_raw_inputs(
        args.formal_inputs, args.focus_watchlist, args.t052_primary
    )
    print(f"Loaded formal pools: {len(formal_pools)}, focus pools: {len(focus_pools)}")

    print("Step 2: Building and validating unified catalog...")
    union_pools, val_stats = build_union_catalog(formal_pools, focus_pools)
    print(f"Unified pool catalog: {val_stats['union_total']} pools")

    # Conservation checks
    hook_counts = defaultdict(int)
    fee_counts = defaultdict(int)
    for p in union_pools.values():
        hook_counts[p["hook_category"]] += 1
        fee_counts[p["fee_category"]] += 1

    print(f"Hook categories: {dict(hook_counts)}")
    print(f"Fee categories: {dict(fee_counts)}")

    print("Step 3: Computing capability cuts and scenarios...")
    scenarios = compute_capability_cuts(union_pools)

    print("Step 4: Computing differentials and verdicts...")
    diff_data = compute_comparative_differentials(scenarios, t052_data)
    verdicts = generate_verdict_statements(union_pools, diff_data, diff_data["comparisons"])

    for k, v in verdicts.items():
        print(f"  [{k}]: {v}")

    # Prepare final output payload
    output_payload = {
        "metadata": {
            "task": "T054_graphcuts",
            "formal_path": args.formal_inputs,
            "formal_sha256": shas.get("formal_inputs"),
            "focus_path": args.focus_watchlist,
            "focus_sha256": shas.get("focus_watchlist"),
            "t052_primary_path": args.t052_primary,
            "t052_primary_sha256": shas.get("t052_primary"),
            "union_pools_total": val_stats["union_total"],
        },
        "conservation_census": {
            "hook_counts": dict(hook_counts),
            "fee_counts": dict(fee_counts),
            "validation_stats": val_stats,
        },
        "scenarios": {
            k: {
                "description": v["description"],
                "filters": v["filters"],
                "pool_count": v["metrics"]["pool_count"],
                "pair_count": v["metrics"]["pair_count"],
                "unique_tokens_count": v["metrics"]["unique_tokens_count"],
                "distinct_token_triangles": v["metrics"]["distinct_token_triangles"],
                "exact_pool_cycles": v["metrics"]["exact_pool_cycles"],
                "sample_cap": v["metrics"]["sample_cap"],
                "sampled_cycles_count": v["metrics"]["sampled_cycles_count"],
                "is_truncated": v["metrics"]["is_truncated"],
            }
            for k, v in scenarios.items()
        },
        "comparisons": diff_data["comparisons"],
        "recalc_verdict": diff_data["recalc_verdict"],
        "verdicts": verdicts,
        "sampled_cycles_ranked_s5": scenarios["S5_engine_static_supported"]["metrics"]["sampled_cycles"][:SAMPLE_CAP_BOUNDED],
        "sampled_cycles_ranked_s0": scenarios["S0_full_widegraph"]["metrics"]["sampled_cycles"][:SAMPLE_CAP_BOUNDED],
    }

    out_file = os.path.join(args.out_dir, "t054_graphcuts_primary.json")
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(output_payload, f, indent=2, ensure_ascii=False)
    print(f"Output saved to {out_file}")


if __name__ == "__main__":
    main()
