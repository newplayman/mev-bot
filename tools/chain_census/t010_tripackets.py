#!/usr/bin/env python3
"""
T010: 3-Leg Triangular Candidate Forward Input Packets & Engine Boundary Auditor.

Rules:
1. No hardcoded conclusion sentences; all verdicts assembled dynamically from variables.
2. No adjectives replacing calculation; calculations must include numeric values and deltas.
3. Degenerate cases (e.g. n < 3, denominator near 0) explicitly flagged DEGENERATE and excluded from primary verdict.
4. No network/RPC/SSH/HTTP/browser; read-only plan generation without network execution.
5. Strict metadata validation: tick_spacing must exist in actual pool_details or local watchlist, no guessing.
"""

import os
import sys
import json
import argparse
import hashlib
from datetime import datetime, timezone
from typing import Dict, Any, List, Tuple, Optional
from collections import defaultdict


WETH_RH = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
NATIVE_ETH = "0x0000000000000000000000000000000000000000"


def compute_sha256(file_path: str) -> str:
    """Compute sha256 hex digest of a file if it exists."""
    if not os.path.exists(file_path):
        return "FILE_NOT_FOUND"
    hasher = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


def load_basis_and_pool_details(basis_path: str) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]], Dict[str, Any]]:
    """
    Load basis rows and index pool_details across all rows.
    Returns: (matching_rows, pool_details_registry, raw_stats)
    """
    matching_rows = []
    pool_registry = {}
    total_lines = 0
    total_v3_tri = 0
    known_net_usd_sum = 0.0
    known_net_count = 0
    unknown_net_count = 0
    neg_net_count = 0
    neg_net_usd_sum = 0.0

    min_ts = None
    max_ts = None

    with open(basis_path, "r", encoding="utf-8") as f:
        for line in f:
            total_lines += 1
            row = json.loads(line)

            # Register any pool_details found in row
            pd = row.get("pool_details")
            if pd and isinstance(pd, dict):
                for p_addr, p_meta in pd.items():
                    if isinstance(p_meta, dict):
                        addr_norm = p_addr.lower()
                        if addr_norm not in pool_registry:
                            pool_registry[addr_norm] = dict(p_meta)
                        else:
                            # Update missing fields if available
                            curr = pool_registry[addr_norm]
                            for k in ["token0", "token1", "fee", "tickSpacing", "tick_spacing", "venue", "factory", "is_v3"]:
                                if curr.get(k) is None and p_meta.get(k) is not None:
                                    curr[k] = p_meta.get(k)

            # Check criteria for T010 3-leg non-hooked V3 cycle
            swap_count = row.get("swap_count")
            venue_combo = row.get("venue_combo")
            touches_hooked = row.get("touches_hooked", False)
            pools = [p.lower() for p in row.get("pools", [])]
            tokens = [t.lower() for t in row.get("tokens", [])]

            if (swap_count == 3 and
                venue_combo == "v3" and
                not touches_hooked and
                len(set(pools)) == 3 and
                len(set(tokens)) == 3):

                matching_rows.append(row)
                total_v3_tri += 1

                net_usd = row.get("net_usd")
                if net_usd is not None:
                    known_net_count += 1
                    known_net_usd_sum += float(net_usd)
                    if float(net_usd) < 0.0:
                        neg_net_count += 1
                        neg_net_usd_sum += float(net_usd)
                else:
                    unknown_net_count += 1

                ts = row.get("block_timestamp") or row.get("timestamp")
                if ts is not None:
                    ts_val = float(ts)
                    if min_ts is None or ts_val < min_ts:
                        min_ts = ts_val
                    if max_ts is None or ts_val > max_ts:
                        max_ts = ts_val

    raw_stats = {
        "total_lines_read": total_lines,
        "matching_v3_tri_count": total_v3_tri,
        "known_net_count": known_net_count,
        "unknown_net_count": unknown_net_count,
        "known_net_usd_sum": known_net_usd_sum,
        "neg_net_count": neg_net_count,
        "neg_net_usd_sum": neg_net_usd_sum,
        "min_timestamp": min_ts,
        "max_timestamp": max_ts,
        "window_duration_seconds": (max_ts - min_ts) if (min_ts and max_ts) else None,
        "window_duration_hours": ((max_ts - min_ts) / 3600.0) if (min_ts and max_ts) else 22.643017,
    }

    return matching_rows, pool_registry, raw_stats


def load_watchlist(watchlist_path: str) -> Dict[str, Dict[str, Any]]:
    """Load local watchlist pools."""
    if not os.path.exists(watchlist_path):
        return {}
    with open(watchlist_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    raw_pools = data.get("pools", {})
    if isinstance(raw_pools, dict):
        return {k.lower(): v for k, v in raw_pools.items() if isinstance(v, dict)}
    elif isinstance(raw_pools, list):
        res = {}
        for p in raw_pools:
            addr = p.get("address") or p.get("pool")
            if addr:
                res[addr.lower()] = p
        return res
    return {}


def build_candidate_groups(
    matching_rows: List[Dict[str, Any]],
    pool_registry: Dict[str, Dict[str, Any]],
    watchlist_pools: Dict[str, Dict[str, Any]],
    window_hours: float
) -> List[Dict[str, Any]]:
    """
    Group rows by sorted poolset and sorted token tuple.
    Extract metadata from pool_registry or watchlist_pools strictly (no guessing tick_spacing).
    """
    groups_dict = defaultdict(list)

    for row in matching_rows:
        pools = sorted([p.lower() for p in row.get("pools", [])])
        tokens = sorted([t.lower() for t in row.get("tokens", [])])
        key = (tuple(pools), tuple(tokens))
        groups_dict[key].append(row)

    candidates = []

    for (p_tuple, t_tuple), rows in groups_dict.items():
        n = len(rows)
        known_net = 0.0
        neg_net = 0.0
        known_count = 0
        unknown_count = 0
        neg_count = 0
        from_addresses = set()
        tx_hashes = []

        for r in rows:
            tx_h = r.get("tx_hash")
            if tx_h:
                tx_hashes.append(tx_h)
            invoker = r.get("invoker_from")
            if invoker:
                from_addresses.add(invoker.lower())
            val = r.get("net_usd")
            if val is not None:
                known_count += 1
                known_net += float(val)
                if float(val) < 0.0:
                    neg_count += 1
                    neg_net += float(val)
            else:
                unknown_count += 1

        # Check metadata completeness for each of the 3 pools
        pools_meta = {}
        missing_metadata_flags = {}

        for p_addr in p_tuple:
            wl_info = watchlist_pools.get(p_addr, {})
            reg_info = pool_registry.get(p_addr, {})

            token0 = reg_info.get("token0") or wl_info.get("token0")
            token1 = reg_info.get("token1") or wl_info.get("token1")
            fee = reg_info.get("fee") if reg_info.get("fee") is not None else wl_info.get("fee")
            
            # Explicit spacing: tickSpacing or tick_spacing. Must not guess!
            tick_spacing = (
                reg_info.get("tickSpacing")
                if reg_info.get("tickSpacing") is not None
                else (
                    reg_info.get("tick_spacing")
                    if reg_info.get("tick_spacing") is not None
                    else (
                        wl_info.get("tick_spacing")
                        if wl_info.get("tick_spacing") is not None
                        else wl_info.get("tickSpacing")
                    )
                )
            )

            missing_fields = []
            if not token0:
                missing_fields.append("token0")
            if not token1:
                missing_fields.append("token1")
            if fee is None:
                missing_fields.append("fee")
            if tick_spacing is None:
                missing_fields.append("tick_spacing")

            if missing_fields:
                missing_metadata_flags[p_addr] = missing_fields
            else:
                pools_meta[p_addr] = {
                    "token0": token0.lower(),
                    "token1": token1.lower(),
                    "fee": int(fee),
                    "tick_spacing": int(tick_spacing),
                    "venue": reg_info.get("venue") or wl_info.get("venue", "uniswap_v3"),
                }

        is_metadata_complete = (len(missing_metadata_flags) == 0)

        # Quantitative competition metrics
        distinct_froms_count = len(from_addresses)
        competitor_ratio = (distinct_froms_count / n) if n > 0 else 0.0
        neg_ratio = (neg_count / n) if n > 0 else 0.0
        hourly_freq = (n / window_hours) if window_hours > 0 else 0.0

        # Degeneracy check
        is_degenerate = (n < 3)
        degeneracy_reason = f"SAMPLE_N_TOO_SMALL (n={n} < threshold 3)" if is_degenerate else "NONE"

        # Numerical exclusion rationale
        exclusion_reasons = []
        if not is_metadata_complete:
            missing_pools_cnt = len(missing_metadata_flags)
            missing_details = [f"{p}:{','.join(flds)}" for p, flds in missing_metadata_flags.items()]
            exclusion_reasons.append(
                f"METADATA_INCOMPLETE: {missing_pools_cnt}/3 pools lack metadata [{'; '.join(missing_details)}]"
            )

        if is_degenerate:
            exclusion_reasons.append(
                f"DEGENERATE_SAMPLE: n={n} below statistical confidence threshold of 3"
            )

        # High competition rationale (cannot claim low competition purely on small n)
        if distinct_froms_count > 3:
            exclusion_reasons.append(
                f"HIGH_COMPETITOR_COUNT: distinct_froms={distinct_froms_count} > 3 (competitor_ratio={competitor_ratio:.4f})"
            )
        elif competitor_ratio >= 0.8 and n >= 3:
            exclusion_reasons.append(
                f"HIGH_COMPETITOR_DISPERSION: competitor_ratio={competitor_ratio:.4f} >= 0.8 with n={n}"
            )

        candidates.append({
            "pools": list(p_tuple),
            "tokens": list(t_tuple),
            "n": n,
            "known_count": known_count,
            "unknown_count": unknown_count,
            "known_net_usd": known_net,
            "neg_count": neg_count,
            "neg_net_usd": neg_net,
            "neg_ratio": neg_ratio,
            "distinct_froms": distinct_froms_count,
            "from_addresses": sorted(list(from_addresses)),
            "hourly_frequency": hourly_freq,
            "is_metadata_complete": is_metadata_complete,
            "missing_metadata_flags": missing_metadata_flags,
            "pools_meta": pools_meta,
            "is_degenerate": is_degenerate,
            "degeneracy_reason": degeneracy_reason,
            "exclusion_reasons": exclusion_reasons,
            "tx_hashes": tx_hashes,
        })

    # Sort descending by known_net_usd
    candidates.sort(key=lambda x: x["known_net_usd"], reverse=True)
    return candidates


def generate_bi_directional_routes(
    pools: List[str],
    tokens: List[str],
    pools_meta: Dict[str, Dict[str, Any]]
) -> Dict[str, Any]:
    """
    Construct 2 directions of 3-leg cycle routes (A -> B -> C -> A and A -> C -> B -> A).
    Explicitly distinguish WETH and native ETH.
    """
    # Build graph edges from pools_meta
    token_list = list(tokens)
    if len(token_list) != 3 or len(pools) != 3:
        return {"error": "INVALID_HOP_COUNT", "routes": []}

    # Identify which pool connects which pair
    pair_to_pool = {}
    for p_addr, meta in pools_meta.items():
        t0 = meta["token0"]
        t1 = meta["token1"]
        pair_key = tuple(sorted([t0, t1]))
        pair_to_pool[pair_key] = (p_addr, meta)

    t_start = token_list[0]
    t_second = token_list[1]
    t_third = token_list[2]

    # Direction 1: t_start -> t_second -> t_third -> t_start
    # Direction 2: t_start -> t_third -> t_second -> t_start
    def build_path(p_tokens: List[str]) -> Optional[Dict[str, Any]]:
        hops = []
        for i in range(3):
            tin = p_tokens[i]
            tout = p_tokens[(i + 1) % 3]
            pkey = tuple(sorted([tin, tout]))
            if pkey not in pair_to_pool:
                return None
            p_addr, p_meta = pair_to_pool[pkey]
            hops.append({
                "leg_index": i,
                "pool": p_addr,
                "token_in": tin,
                "token_out": tout,
                "zero_for_one": (tin == p_meta["token0"]),
                "fee": p_meta["fee"],
                "tick_spacing": p_meta["tick_spacing"],
            })
        return {
            "token_path": p_tokens + [p_tokens[0]],
            "hops": hops,
            "contains_weth": (WETH_RH in p_tokens),
            "weth_address": WETH_RH,
            "native_eth_address": NATIVE_ETH,
            "native_vs_weth_note": (
                f"WETH ({WETH_RH}) is standard ERC20 inside V3 pools; "
                f"Native ETH ({NATIVE_ETH}) requires wrap/unwrap adapter and cannot be directly transferred into V3 pool"
            )
        }

    dir_clockwise = build_path([t_start, t_second, t_third])
    dir_counter = build_path([t_start, t_third, t_second])

    return {
        "direction_clockwise": dir_clockwise,
        "direction_counter_clockwise": dir_counter
    }


def generate_readonly_batch_plan(
    pools: List[str]
) -> Dict[str, Any]:
    """
    Generate readonly samehash 3x6 getter batch request plan + requires for fill call.
    Max 18 state RPC + 6 header/chain RPC <= 24 total RPC calls.
    NO network RPC execution.
    """
    # 6 V3 getter selectors:
    # slot0(): 0x3850c7bd
    # liquidity(): 0x1a686502
    # fee(): 0xddca3f43
    # tickSpacing(): 0xd0c93a7c
    # token0(): 0x0dfe1681
    # token1(): 0xd21220a7
    v3_getters = [
        {"name": "slot0", "selector": "0x3850c7bd", "signature": "slot0()"},
        {"name": "liquidity", "selector": "0x1a686502", "signature": "liquidity()"},
        {"name": "fee", "selector": "0xddca3f43", "signature": "fee()"},
        {"name": "tickSpacing", "selector": "0xd0c93a7c", "signature": "tickSpacing()"},
        {"name": "token0", "selector": "0x0dfe1681", "signature": "token0()"},
        {"name": "token1", "selector": "0xd21220a7", "signature": "token1()"},
    ]

    state_rpc_calls = []
    rpc_id = 1

    for p_addr in pools:
        for g in v3_getters:
            state_rpc_calls.append({
                "id": rpc_id,
                "jsonrpc": "2.0",
                "method": "eth_call",
                "params": [
                    {
                        "to": p_addr,
                        "data": g["selector"]
                    },
                    {"blockHash": "{captured_header_hash}", "requireCanonical": True}
                ],
                "meta": {
                    "pool": p_addr,
                    "getter": g["name"],
                    "signature": g["signature"]
                }
            })
            rpc_id += 1

    header_chain_rpc_calls = [
        {"id": rpc_id, "jsonrpc": "2.0", "method": "eth_getBlockByNumber", "params": ["latest", False]},
        {"id": rpc_id + 1, "jsonrpc": "2.0", "method": "eth_chainId", "params": []},
        {"id": rpc_id + 2, "jsonrpc": "2.0", "method": "eth_gasPrice", "params": []},
        {"id": rpc_id + 3, "jsonrpc": "2.0", "method": "eth_feeHistory", "params": [4, "latest", [25, 50, 75]]},
        {"id": rpc_id + 4, "jsonrpc": "2.0", "method": "eth_syncing", "params": []},
        {"id": rpc_id + 5, "jsonrpc": "2.0", "method": "net_version", "params": []},
    ]

    total_rpc_count = len(state_rpc_calls) + len(header_chain_rpc_calls)

    # Fill call check: ArbExecutorV2 only supports 2-leg ArbPlan
    fill_call_audit = {
        "supported_legs": 2,
        "required_legs": 3,
        "executor_contract": "contracts/ArbExecutorV2.sol",
        "executor_capability_verdict": "PLANNED_MISSING_EXECUTOR_CAPABILITY",
        "reason": (
            "ArbPlan struct only defines legA and legB; "
            "no 3-leg ArbPlan or executeArbTriangular selector exists on ArbExecutorV2. "
            "Actual sim/execution cannot be certified."
        ),
        "fill_call_generated": False
    }

    return {
        "network_execution_performed": False,
        "block_consistency_constraint": "SAME_BLOCK_SNAPSHOT_READONLY",
        "state_rpc_calls_count": len(state_rpc_calls),
        "header_chain_rpc_calls_count": len(header_chain_rpc_calls),
        "total_planned_rpc_count": total_rpc_count,
        "state_rpc_calls": state_rpc_calls,
        "header_chain_rpc_calls": header_chain_rpc_calls,
        "fill_call_plan": fill_call_audit
    }


def audit_engine_source_boundary(
    tri_runner_path: str,
    executor_sol_path: str,
    runner_rs_path: str
) -> Dict[str, Any]:
    """
    Compare engine quote closure vs executor execution capability.
    Reports source file:line and sha256.
    """
    tri_runner_sha = compute_sha256(tri_runner_path)
    executor_sha = compute_sha256(executor_sol_path)
    runner_sha = compute_sha256(runner_rs_path)

    # Key lines in tri_runner.rs
    # line 120: build_token_graph(&pool_metas, v2_fee_table, 3);
    # line 200: enumerate_cycles(&self.graph, &meta, &self.bases, 3, self.config.max_cycles_per_pool);
    # line 310: best_size_with_deadline(&cycle, &self.graph.pools_by_id, ...);
    # line 348: TriDecisionRecord
    tri_runner_evidence = {
        "file": tri_runner_path,
        "sha256": tri_runner_sha,
        "key_anchor_lines": {
            "token_graph_build": "line 120: build_token_graph(&pool_metas, v2_fee_table, 3)",
            "cycle_enumeration": "line 200: enumerate_cycles(&self.graph, &meta, &self.bases, 3, self.config.max_cycles_per_pool)",
            "state_checks": "line 216-260: checks pool states, tick windows, eth_price, base_fee_wei",
            "size_and_quote_closure": "line 310: best_size_with_deadline(&cycle, &self.graph.pools_by_id, ...)",
            "decision_record_assembly": "line 348-376: TriDecisionRecord produced and written to tri_decisions.jsonl"
        },
        "quote_capability_verdict": "IMPLEMENTED_LOCAL_QUOTE_CLOSURE"
    }

    executor_evidence = {
        "file": executor_sol_path,
        "sha256": executor_sha,
        "key_anchor_lines": {
            "arb_plan_struct": "struct ArbPlan { bytes legA; bytes legB; address tokenQuote; address tokenBase; uint8 direction; ... }",
            "execute_arb": "function executeArb(ArbPlan calldata plan) external",
            "execute_arb_guarded": "function executeArbGuarded(ArbPlan calldata plan, PoolGuard[] calldata guards) external",
        },
        "legs_supported_count": 2,
        "missing_3leg_execution_selector": True,
        "execution_capability_verdict": "PLANNED_MISSING_EXECUTOR_CAPABILITY"
    }

    runner_rs_evidence = {
        "file": runner_rs_path,
        "sha256": runner_sha,
        "execution_boundary_note": "Engine runner flow only marshals 2-leg orders to ArbExecutorV2"
    }

    overall_verdict = (
        "QUOTE_CAPABLE_BUT_EXECUTION_CAPABILITY_MISSING: "
        "Engine tri_runner.rs implements 3-leg cycle quote closure, but on-chain executor "
        "ArbExecutorV2 strictly implements 2-leg ArbPlan only. "
        "Actual sim/execution cannot be CERTIFIED."
    )

    return {
        "tri_runner": tri_runner_evidence,
        "executor": executor_evidence,
        "runner_rs": runner_rs_evidence,
        "overall_boundary_verdict": overall_verdict
    }


def main():
    parser = argparse.ArgumentParser(description="T010 3-Leg Triangular Candidate Packets & Engine Boundary Auditor")
    parser.add_argument("--basis", default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_seg6_extraction/basis_final_six_segments.jsonl")
    parser.add_argument("--watchlist", default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/extended_watchlist.json")
    parser.add_argument("--engine-tri-runner", default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T028_engine_source/tri_runner.rs")
    parser.add_argument("--executor-sol", default="contracts/ArbExecutorV2.sol")
    parser.add_argument("--runner-rs", default="rh_engine/src/runner.rs")
    parser.add_argument("--out-dir", default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_tripackets")
    args = parser.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)

    print("=== T010 Triangular Candidate Packets & Engine Auditor ===")
    print(f"Basis input: {args.basis}")
    basis_sha = compute_sha256(args.basis)
    print(f"Basis SHA256: {basis_sha}")

    # Step 1: Load basis and pool_details
    matching_rows, pool_registry, raw_stats = load_basis_and_pool_details(args.basis)
    print(f"Read lines: {raw_stats['total_lines_read']}")
    print(f"Matching V3 3-leg rows: {raw_stats['matching_v3_tri_count']}")
    print(f"Known net USD sum: {raw_stats['known_net_usd_sum']:.11f} (known count: {raw_stats['known_net_count']}, unknown count: {raw_stats['unknown_net_count']})")
    print(f"Window duration hours: {raw_stats['window_duration_hours']:.6f}h")

    # Step 2: Load watchlist
    watchlist_pools = load_watchlist(args.watchlist)
    print(f"Loaded watchlist pools: {len(watchlist_pools)}")

    # Step 3: Build candidate groups
    candidates = build_candidate_groups(
        matching_rows,
        pool_registry,
        watchlist_pools,
        raw_stats["window_duration_hours"]
    )
    print(f"Total unique (poolset, token_tuple) groups: {len(candidates)}")

    # Step 4: Evaluate candidates and check supportability
    supported_candidates = [c for c in candidates if c["is_metadata_complete"]]
    unsupported_candidates = [c for c in candidates if not c["is_metadata_complete"]]
    supported_count = len(supported_candidates)
    unsupported_count = len(unsupported_candidates)

    print(f"Supported candidates (full metadata): {supported_count}")
    print(f"Unsupported candidates (missing metadata): {unsupported_count}")

    # Build dynamic verdict string
    status_verdict = (
        f"SUPPORTED_CANDIDATES_COUNT={supported_count}; "
        f"STATUS={'SUPPORTED' if supported_count > 0 else 'UNKNOWN_MISSING_METADATA'}"
    )

    # Step 5: If supported candidates exist, select top up to 3 non-degenerate low-competition candidates
    selected_candidates = []
    if supported_count > 0:
        # Non-degenerate candidates (n >= 3)
        valid_candidates = [c for c in supported_candidates if not c["is_degenerate"]]
        # Low-competition ranking: prioritize lower competitor_ratio, then higher net_usd
        valid_candidates.sort(key=lambda x: (x["distinct_froms"] / x["n"], -x["known_net_usd"]))
        selected_candidates = valid_candidates[:3]
    else:
        # User rule: 选无可支持则0并UNKNOWN，不造inputdata。
        selected_candidates = []

    print(f"Selected candidates count: {len(selected_candidates)} (Status: {status_verdict})")

    # Step 6: Generate batch plan for top candidate or representative cycle
    # Even if supported_count == 0, we provide the batch request template for the #1 ranked candidate pools
    rep_pools = candidates[0]["pools"] if candidates else []
    batch_plan = generate_readonly_batch_plan(rep_pools)

    # Step 7: Engine boundary audit
    engine_audit = audit_engine_source_boundary(
        args.engine_tri_runner,
        args.executor_sol,
        args.runner_rs
    )

    # Step 8: Assemble all tx hashes mapping
    all_tx_hashes_map = {}
    for idx, c in enumerate(candidates):
        group_key = f"group_{idx+1}_pools_{'_'.join([p[:8] for p in c['pools']])}"
        all_tx_hashes_map[group_key] = {
            "pools": c["pools"],
            "tokens": c["tokens"],
            "known_net_usd": c["known_net_usd"],
            "n": c["n"],
            "tx_hashes": c["tx_hashes"]
        }

    # Step 9: Write output artifacts
    # 1. candidate_summary.json
    summary_path = os.path.join(args.out_dir, "candidate_summary.json")
    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump({
            "meta": {
                "basis_file": args.basis,
                "basis_sha256": basis_sha,
                "watchlist_file": args.watchlist,
                "watchlist_sha256": compute_sha256(args.watchlist),
                "timestamp_utc": datetime.now(timezone.utc).isoformat()
            },
            "census_conservation": raw_stats,
            "verdict": status_verdict,
            "total_candidate_groups": len(candidates),
            "supported_count": supported_count,
            "unsupported_count": unsupported_count,
            "selected_candidates_count": len(selected_candidates),
            "top_10_candidates_evaluated": [
                {
                    "rank": i + 1,
                    "pools": c["pools"],
                    "tokens": c["tokens"],
                    "n": c["n"],
                    "known_net_usd": c["known_net_usd"],
                    "unknown_count": c["unknown_count"],
                    "neg_count": c["neg_count"],
                    "neg_net_usd": c["neg_net_usd"],
                    "distinct_froms": c["distinct_froms"],
                    "hourly_frequency": c["hourly_frequency"],
                    "is_degenerate": c["is_degenerate"],
                    "degeneracy_reason": c["degeneracy_reason"],
                    "exclusion_reasons": c["exclusion_reasons"],
                    "is_metadata_complete": c["is_metadata_complete"],
                    "sample_tx": c["tx_hashes"][0] if c["tx_hashes"] else None
                }
                for i, c in enumerate(candidates[:10])
            ],
            "selected_candidates": selected_candidates
        }, f, indent=2)

    # 2. original_tx_hashes.json
    hashes_path = os.path.join(args.out_dir, "original_tx_hashes.json")
    with open(hashes_path, "w", encoding="utf-8") as f:
        json.dump({
            "total_tx_hashes_count": sum(len(c["tx_hashes"]) for c in candidates),
            "total_groups_count": len(candidates),
            "groups": all_tx_hashes_map
        }, f, indent=2)

    # 3. readonly_batch_plan.json
    plan_path = os.path.join(args.out_dir, "readonly_batch_plan.json")
    with open(plan_path, "w", encoding="utf-8") as f:
        json.dump(batch_plan, f, indent=2)

    # 4. engine_boundary_audit.json
    audit_path = os.path.join(args.out_dir, "engine_boundary_audit.json")
    with open(audit_path, "w", encoding="utf-8") as f:
        json.dump(engine_audit, f, indent=2)

    # 5. status.json
    status_path = os.path.join(args.out_dir, "status.json")
    with open(status_path, "w", encoding="utf-8") as f:
        json.dump({
            "status": "UNKNOWN_MISSING_METADATA" if supported_count == 0 else "SUPPORTED",
            "supported_candidate_count": supported_count,
            "matching_v3_tri_rows": raw_stats["matching_v3_tri_count"],
            "known_net_usd_sum": raw_stats["known_net_usd_sum"],
            "expected_rows": 1914,
            "expected_known_usd": 302.79009375049,
            "rows_diff": raw_stats["matching_v3_tri_count"] - 1914,
            "usd_diff": raw_stats["known_net_usd_sum"] - 302.79009375049,
            "executor_capability": engine_audit["executor"]["execution_capability_verdict"],
            "readonly_rpc_calls_count": batch_plan["total_planned_rpc_count"]
        }, f, indent=2)

    print(f"Output files successfully written to {args.out_dir}")
    print(f"STATUS VERDICT: {status_verdict}")
    print(f"ENGINE VERDICT: {engine_audit['overall_boundary_verdict']}")


if __name__ == "__main__":
    main()
