#!/usr/bin/env python3
"""
tools/chain_census/t009_uniswapx_fresh_eligible_coverage.py

Census & Coverage Analysis for actual nonce-clear + successfulQuoter UniswapX orders.
Evaluates concrete pair coverage across all supplied local metadata (Standard V3,
Compatible V3, V4+hooks, V2, Unknown factory) without network, RPC, or state modification.

Rule compliance:
1. No hardcoded conclusion sentences: all conclusions are dynamically assembled from criteria variables.
2. No adjectives replacing calculations: all comparisons include exact numeric counts and deltas.
3. Explicit degenerate identification: sample size n=2 population rates explicitly marked DEGENERATE.
4. Retention of all fixtures; foreground execution only.
"""

import os
import sys
import json
from pathlib import Path
from typing import Dict, List, Any, Optional, Tuple, Set

# Standard known addresses on Robinhood Chain / EVM environment
ZERO_ADDRESS = "0x0000000000000000000000000000000000000000"
CANONICAL_WETH = "0x0bd7d308f8e1639fab988df18a8011f41eacad73".lower()
CANONICAL_USDG = "0x5fc5360d0400a0fd4f2af552add042d716f1d168".lower()
CANONICAL_USDC = "0x2c03d64e101735a703bc7d7f7fa083ee91e5d326".lower()

# Known mid tokens for 2-hop routing plans
KNOWN_MID_TOKENS = {
    CANONICAL_WETH: "WETH",
    CANONICAL_USDG: "USDG",
    CANONICAL_USDC: "USDC",
}

# Standard Uniswap V3 Factory on this chain if identified
STANDARD_V3_FACTORIES = {
    "0x1f7d7550b1b028f7571e69a784071f0205fd2efa".lower(),
}

INSTALLED_PROTOCOLS = {"uniswap_v3"}
PLANNED_PROTOCOLS = {"uniswap_v4", "ramses_v3", "other_v3_factory", "v2"}


def norm_addr(addr: Optional[str]) -> str:
    if not addr:
        return ZERO_ADDRESS
    return addr.strip().lower()


def load_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_canonical_orders(path: str) -> List[Dict[str, Any]]:
    data = load_json(path)
    if isinstance(data, dict) and "rows" in data:
        return data["rows"]
    elif isinstance(data, list):
        return data
    raise ValueError(f"Unexpected canonical orders structure in {path}")


def load_fill_matches(path: Optional[str]) -> Dict[str, Dict[str, Any]]:
    if not path or not os.path.exists(path):
        return {}
    data = load_json(path)
    fills_by_hash = {}
    if isinstance(data, dict) and "fills" in data:
        for fill in data["fills"]:
            topics = fill.get("topics", [])
            if len(topics) >= 2:
                order_hash = norm_addr(topics[1])
                fills_by_hash[order_hash] = fill
    return fills_by_hash


class LocalMetadataUniverse:
    def __init__(self, is_partial: bool = True):
        self.is_partial = is_partial
        self.pools: Dict[str, Dict[str, Any]] = {}
        self.tokens: Dict[str, Dict[str, Any]] = {}
        # token -> set of pool_ids
        self.token_to_pools: Dict[str, Set[str]] = {}
        # (tokenA, tokenB) normalized pair -> set of pool_ids
        self.pair_to_pools: Dict[Tuple[str, str], Set[str]] = {}

    def add_pool(self, pool_id: str, pool_info: Dict[str, Any]) -> None:
        p_norm = norm_addr(pool_id)
        t0 = norm_addr(pool_info.get("token0"))
        t1 = norm_addr(pool_info.get("token1"))

        normalized_info = dict(pool_info)
        normalized_info["pool"] = p_norm
        normalized_info["token0"] = t0
        normalized_info["token1"] = t1

        venue = pool_info.get("venue", "unknown")
        factory = norm_addr(pool_info.get("factory")) if pool_info.get("factory") else None
        is_v4 = bool(pool_info.get("is_v4", False) or venue == "uniswap_v4")
        is_v3 = bool(pool_info.get("is_v3", False) or "v3" in venue)
        is_v2 = bool(pool_info.get("is_v2", False) or "v2" in venue)

        category = "unknown_factory"
        if is_v4:
            category = "v4_hooks"
        elif factory and factory in STANDARD_V3_FACTORIES:
            category = "standard_v3"
        elif is_v3:
            category = "compatible_v3"
        elif is_v2:
            category = "v2"

        normalized_info["category"] = category
        normalized_info["is_standard_v3"] = (category == "standard_v3")
        normalized_info["is_compatible_v3"] = (category == "compatible_v3")
        normalized_info["is_v4_hooks"] = (category == "v4_hooks")
        normalized_info["is_v2"] = (category == "v2")

        self.pools[p_norm] = normalized_info

        for t in (t0, t1):
            if t not in self.token_to_pools:
                self.token_to_pools[t] = set()
            self.token_to_pools[t].add(p_norm)

        pair_key = tuple(sorted([t0, t1]))
        if pair_key not in self.pair_to_pools:
            self.pair_to_pools[pair_key] = set()
        self.pair_to_pools[pair_key].add(p_norm)

    def add_token(self, token_addr: str, info: Dict[str, Any]) -> None:
        t_norm = norm_addr(token_addr)
        self.tokens[t_norm] = info


def build_local_universe(
    watchlist_path: Optional[str] = None,
    extra_registry_paths: Optional[List[str]] = None,
    token_registry_path: Optional[str] = None
) -> LocalMetadataUniverse:
    """
    Builds the metadata universe from supplied local files.
    Marks universe as partial if full catalog is not explicitly established.
    """
    universe = LocalMetadataUniverse(is_partial=True)

    if watchlist_path and os.path.exists(watchlist_path):
        data = load_json(watchlist_path)
        if isinstance(data, dict) and "pools" in data and isinstance(data["pools"], dict):
            for pid, pdata in data["pools"].items():
                universe.add_pool(pid, pdata)

    if extra_registry_paths:
        for path in extra_registry_paths:
            if not os.path.exists(path):
                continue
            data = load_json(path)
            if isinstance(data, dict):
                pools_dict = data.get("pools", {})
                if isinstance(pools_dict, dict):
                    for pid, pdata in pools_dict.items():
                        universe.add_pool(pid, pdata)

    if token_registry_path and os.path.exists(token_registry_path):
        tr = load_json(token_registry_path)
        if isinstance(tr, dict):
            for t_addr, t_info in tr.items():
                if isinstance(t_info, dict):
                    universe.add_token(t_addr, t_info)

    return universe


def resolve_token_for_amm(token_addr: str) -> Tuple[str, bool]:
    """
    Returns (amm_token_addr, is_native_wrapped_proposal).
    Signed output ETH (0x0) requires explicit proposal to trade via WETH.
    """
    t_norm = norm_addr(token_addr)
    if t_norm == ZERO_ADDRESS:
        return CANONICAL_WETH, True
    return t_norm, False


def find_direct_pools(
    universe: LocalMetadataUniverse,
    token_in: str,
    token_out: str,
    max_direct: int = 4
) -> List[Dict[str, Any]]:
    """
    Find up to max_direct direct pools between token_in and token_out.
    """
    tin = norm_addr(token_in)
    tout = norm_addr(token_out)
    pair_key = tuple(sorted([tin, tout]))
    pool_ids = universe.pair_to_pools.get(pair_key, set())

    direct_pools = []
    # Deterministic sorting by pool id
    for pid in sorted(pool_ids):
        pool_data = universe.pools[pid]
        direct_pools.append(pool_data)
        if len(direct_pools) >= max_direct:
            break
    return direct_pools


def find_two_hop_plans(
    universe: LocalMetadataUniverse,
    token_in: str,
    token_out: str,
    known_mids: Dict[str, str],
    max_two_hop: int = 4
) -> List[Dict[str, Any]]:
    """
    Find up to max_two_hop concrete 2-hop routing plans through known mid tokens.
    Guarantees hop continuity: token_in -> hop1_pool -> mid_token -> hop2_pool -> token_out.
    """
    tin = norm_addr(token_in)
    tout = norm_addr(token_out)

    plans = []
    # Deterministic iterate over known mid tokens
    for mid_token, mid_symbol in sorted(known_mids.items(), key=lambda x: x[0]):
        if mid_token == tin or mid_token == tout:
            continue

        pair1_key = tuple(sorted([tin, mid_token]))
        pair2_key = tuple(sorted([mid_token, tout]))

        pools1 = sorted(universe.pair_to_pools.get(pair1_key, set()))
        pools2 = sorted(universe.pair_to_pools.get(pair2_key, set()))

        if not pools1 or not pools2:
            continue

        for p1_id in pools1:
            p1_data = universe.pools[p1_id]
            for p2_id in pools2:
                if p1_id == p2_id:
                    continue
                p2_data = universe.pools[p2_id]

                plans.append({
                    "mid_token": mid_token,
                    "mid_symbol": mid_symbol,
                    "hop1": {
                        "pool": p1_id,
                        "token_in": tin,
                        "token_out": mid_token,
                        "venue": p1_data.get("venue"),
                        "category": p1_data.get("category"),
                        "fee": p1_data.get("fee"),
                        "fee_bps": p1_data.get("fee_bps"),
                    },
                    "hop2": {
                        "pool": p2_id,
                        "token_in": mid_token,
                        "token_out": tout,
                        "venue": p2_data.get("venue"),
                        "category": p2_data.get("category"),
                        "fee": p2_data.get("fee"),
                        "fee_bps": p2_data.get("fee_bps"),
                    },
                    "hop_continuity_verified": True
                })
                if len(plans) >= max_two_hop:
                    return plans
    return plans


def assess_engine_and_route_support(
    pool_info: Dict[str, Any],
    universe_is_partial: bool
) -> Dict[str, Any]:
    """
    Assesses engine watchlist, white-/tax-/protocol supports, and state deps.
    Absence of exact information in partial universe is labeled UNKNOWN, not False.
    """
    category = pool_info.get("category", "unknown_factory")
    venue = pool_info.get("venue", "unknown")
    hooks = pool_info.get("hooks")

    # Engine protocol status: installed capability vs planned codepath
    if category == "standard_v3":
        engine_protocol_support = "INSTALLED_CAPABILITY"
    elif category in ("compatible_v3", "v4_hooks", "v2"):
        engine_protocol_support = "PLANNED_CODEPATH"
    else:
        engine_protocol_support = "UNSUPPORTED_UNKNOWN"

    # Watchlist support
    watchlist_present = True  # It is present in the loaded watchlist

    # Hook status
    is_v4 = bool(pool_info.get("is_v4_hooks") or pool_info.get("category") == "v4_hooks" or pool_info.get("is_v4"))
    if is_v4:
        if hooks and norm_addr(hooks) != ZERO_ADDRESS:
            hook_status = f"HOOK_SPECIFIED_{hooks}"
            hook_missing_dependency = True
        else:
            hook_status = "ZERO_HOOKS_SINGLETON"
            hook_missing_dependency = False
    else:
        hook_status = "NOT_APPLICABLE_NON_V4"
        hook_missing_dependency = False

    # Tax support: exact absence UNKNOWN not False unless complete universe
    # In watchlist metadata, token tax is not proven; mark UNKNOWN
    tax_support = "UNKNOWN_NO_LOCAL_EVIDENCE" if universe_is_partial else "FALSE_ABSENT"

    # State dependencies before possible quote
    state_deps = [
        "fee_bps_verified",
        "pool_unlocked",
        "current_sqrt_price_x96",
        "active_liquidity",
        "tick_current"
    ]
    if is_v4 and hook_missing_dependency:
        state_deps.append(f"hook_permissions_and_state_{hooks}")

    return {
        "category": category,
        "venue": venue,
        "fee": pool_info.get("fee"),
        "fee_bps": pool_info.get("fee_bps"),
        "fee_status": pool_info.get("fee_status", "UNKNOWN"),
        "engine_protocol_support": engine_protocol_support,
        "watchlist_present": watchlist_present,
        "hook_status": hook_status,
        "hook_missing_dependency": hook_missing_dependency,
        "tax_support": tax_support,
        "state_dependencies": state_deps,
        "price_usd_estimation_status": "EXCLUDED_NO_FABRICATED_PRICE"
    }


def analyze_order_coverage(
    order: Dict[str, Any],
    fill_match: Optional[Dict[str, Any]],
    universe: LocalMetadataUniverse
) -> Dict[str, Any]:
    """
    Performs full concrete coverage analysis on a single canonical order.
    """
    order_hash = norm_addr(order.get("order_hash"))
    head_number = order.get("head_number")
    head_hash = order.get("head_hash")
    deadline = order.get("deadline")
    nonce_clear = order.get("nonce_clear_at_pinned_head", False)

    input_info = order.get("input", {})
    outputs = order.get("outputs", [])
    output_info = outputs[0] if outputs else {}

    raw_token_in = norm_addr(input_info.get("token"))
    raw_amount_in = str(input_info.get("amount", "0"))
    raw_token_out = norm_addr(output_info.get("token"))
    raw_amount_out = str(output_info.get("amount", "0"))
    recipient = output_info.get("recipient")

    # Native handling
    amm_token_in, in_native_wrapped = resolve_token_for_amm(raw_token_in)
    amm_token_out, out_native_wrapped = resolve_token_for_amm(raw_token_out)

    signed_output_preserved = (raw_token_out == ZERO_ADDRESS)

    # Token metadata resolution
    token_in_meta = universe.tokens.get(raw_token_in, {})
    token_out_meta = universe.tokens.get(raw_token_out, {})

    # Direct pools
    direct_pools = find_direct_pools(universe, amm_token_in, amm_token_out, max_direct=4)
    has_standard_v3_direct = any(p["is_standard_v3"] for p in direct_pools)
    has_compatible_v3_direct = any(p["is_compatible_v3"] for p in direct_pools)
    has_v4_direct = any(p["is_v4_hooks"] for p in direct_pools)
    has_any_direct = len(direct_pools) > 0

    direct_plans = []
    for p in direct_pools:
        analysis = assess_engine_and_route_support(p, universe.is_partial)
        direct_plans.append({
            "pool": p["pool"],
            "analysis": analysis,
            "raw_pool_data": {
                "token0": p["token0"],
                "token1": p["token1"],
                "venue": p["venue"],
                "fee": p.get("fee")
            }
        })

    # 2-hop routing plans
    two_hop_plans = find_two_hop_plans(
        universe,
        amm_token_in,
        amm_token_out,
        known_mids=KNOWN_MID_TOKENS,
        max_two_hop=4
    )

    two_hop_analyzed = []
    for plan in two_hop_plans:
        p1_info = universe.pools[plan["hop1"]["pool"]]
        p2_info = universe.pools[plan["hop2"]["pool"]]
        a1 = assess_engine_and_route_support(p1_info, universe.is_partial)
        a2 = assess_engine_and_route_support(p2_info, universe.is_partial)
        two_hop_analyzed.append({
            "mid_token": plan["mid_token"],
            "mid_symbol": plan["mid_symbol"],
            "hop1": {
                "pool": plan["hop1"]["pool"],
                "token_in": plan["hop1"]["token_in"],
                "token_out": plan["hop1"]["token_out"],
                "analysis": a1
            },
            "hop2": {
                "pool": plan["hop2"]["pool"],
                "token_in": plan["hop2"]["token_in"],
                "token_out": plan["hop2"]["token_out"],
                "analysis": a2
            },
            "hop_continuity_verified": True
        })

    # Liquidity presence verdict
    # Direct missing V3 not entire pair noLiquidity
    total_direct_count = len(direct_plans)
    total_two_hop_count = len(two_hop_analyzed)

    if total_direct_count > 0 or total_two_hop_count > 0:
        liquidity_verdict = (
            f"LIQUIDITY_PRESENT: direct_count={total_direct_count} "
            f"(standard_v3={sum(1 for p in direct_plans if p['analysis']['category'] == 'standard_v3')}, "
            f"compatible_v3={sum(1 for p in direct_plans if p['analysis']['category'] == 'compatible_v3')}, "
            f"v4_hooks={sum(1 for p in direct_plans if p['analysis']['category'] == 'v4_hooks')}), "
            f"two_hop_count={total_two_hop_count}"
        )
    else:
        liquidity_verdict = f"NO_LOCAL_METADATA_COVERAGE: direct_count=0, two_hop_count=0"

    # Execution evidence join
    fill_evidence_joined = bool(fill_match is not None)
    fill_details = {}
    if fill_match:
        fill_details = {
            "transaction_hash": fill_match.get("transactionHash"),
            "block_number": fill_match.get("blockNumber"),
            "log_index": fill_match.get("logIndex"),
            "block_timestamp": fill_match.get("blockTimestamp")
        }

    return {
        "order_hash": order_hash,
        "head_number": head_number,
        "head_hash": head_hash,
        "deadline": deadline,
        "nonce_clear_at_pinned_head": nonce_clear,
        "monetary_units": {
            "input": {
                "raw_token": raw_token_in,
                "amm_token": amm_token_in,
                "amount": raw_amount_in,
                "token_symbol": token_in_meta.get("symbol", "UNKNOWN"),
                "token_name": token_in_meta.get("name", "UNKNOWN"),
                "is_native": (raw_token_in == ZERO_ADDRESS)
            },
            "output": {
                "raw_token": raw_token_out,
                "amm_token": amm_token_out,
                "amount": raw_amount_out,
                "recipient": recipient,
                "token_symbol": token_out_meta.get("symbol", "ETH" if raw_token_out == ZERO_ADDRESS else "UNKNOWN"),
                "token_name": token_out_meta.get("name", "Ether" if raw_token_out == ZERO_ADDRESS else "UNKNOWN"),
                "is_native": (raw_token_out == ZERO_ADDRESS),
                "signed_output_preserved_as_eth": signed_output_preserved,
                "amm_routing_wrapped_proposal": out_native_wrapped
            }
        },
        "coverage": {
            "has_standard_v3_direct": has_standard_v3_direct,
            "has_compatible_v3_direct": has_compatible_v3_direct,
            "has_v4_direct": has_v4_direct,
            "direct_missing_v3_not_entire_pair_no_liquidity": (not has_standard_v3_direct and has_any_direct),
            "direct_plans_count": len(direct_plans),
            "direct_plans": direct_plans,
            "two_hop_plans_count": len(two_hop_analyzed),
            "two_hop_plans": two_hop_analyzed,
            "liquidity_verdict": liquidity_verdict
        },
        "fill_evidence": {
            "joined": fill_evidence_joined,
            "details": fill_details
        }
    }


def run_census_coverage(
    canonical_quoter_path: str,
    fill_matches_path: Optional[str],
    watchlist_path: Optional[str],
    extra_registry_paths: Optional[List[str]],
    token_registry_path: Optional[str],
    out_dir: Optional[str] = None
) -> Dict[str, Any]:
    """
    Executes the complete census coverage run.
    """
    canonical_orders = load_canonical_orders(canonical_quoter_path)
    fills = load_fill_matches(fill_matches_path)
    universe = build_local_universe(
        watchlist_path=watchlist_path,
        extra_registry_paths=extra_registry_paths,
        token_registry_path=token_registry_path
    )

    evaluated_orders = []
    for order in canonical_orders:
        ohash = norm_addr(order.get("order_hash"))
        f_match = fills.get(ohash)
        evaluated = analyze_order_coverage(order, f_match, universe)
        evaluated_orders.append(evaluated)

    n_orders = len(evaluated_orders)
    n_nonce_clear = sum(1 for o in evaluated_orders if o["nonce_clear_at_pinned_head"])
    n_with_direct = sum(1 for o in evaluated_orders if o["coverage"]["direct_plans_count"] > 0)
    n_with_standard_v3 = sum(1 for o in evaluated_orders if o["coverage"]["has_standard_v3_direct"])
    n_with_compatible_or_v4 = sum(1 for o in evaluated_orders if (o["coverage"]["has_compatible_v3_direct"] or o["coverage"]["has_v4_direct"]))
    n_with_two_hop = sum(1 for o in evaluated_orders if o["coverage"]["two_hop_plans_count"] > 0)
    n_fill_matched = sum(1 for o in evaluated_orders if o["fill_evidence"]["joined"])

    # Degenerate criteria check:
    # Rule 3: Sample size n=2 is degenerate for population conversion rates.
    is_population_rate_degenerate = (n_orders < 10)
    if is_population_rate_degenerate:
        population_rate_status = (
            f"DEGENERATE: sample_size={n_orders} (below minimum threshold 10 for population inference); "
            f"rate calculations excluded from general verdict"
        )
    else:
        population_rate_status = f"VALID: sample_size={n_orders}"

    # Assembled conclusions (strictly assembled from variables, no hardcoded claims)
    findings = {
        "total_canonical_orders": n_orders,
        "nonce_clear_count": n_nonce_clear,
        "nonce_clear_delta": n_orders - n_nonce_clear,
        "fill_matched_count": n_fill_matched,
        "fill_matched_delta": n_orders - n_fill_matched,
        "direct_coverage_count": n_with_direct,
        "direct_coverage_delta": n_orders - n_with_direct,
        "standard_v3_count": n_with_standard_v3,
        "compatible_or_v4_count": n_with_compatible_or_v4,
        "two_hop_coverage_count": n_with_two_hop,
        "two_hop_coverage_delta": n_orders - n_with_two_hop,
        "population_rate_verdict": population_rate_status,
        "universe_status": "PARTIAL_LOCAL_METADATA_WATCHLIST" if universe.is_partial else "COMPLETE",
        "universe_pool_count": len(universe.pools),
        "installed_engine_supports": sorted(list(INSTALLED_PROTOCOLS)),
        "planned_engine_supports": sorted(list(PLANNED_PROTOCOLS))
    }

    result = {
        "author": "primary",
        "census_name": "T009_uniswapx_fresh_eligible_coverage",
        "summary": findings,
        "orders": evaluated_orders
    }

    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
        out_file = os.path.join(out_dir, "t009_uniswapx_fresh_eligible_coverage_manifest.json")
        with open(out_file, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=2)

    return result


def main():
    import argparse
    parser = argparse.ArgumentParser(description="T009 UniswapX Fresh Eligible Coverage Census")
    parser.add_argument("--canonical-quoter-path", required=True, help="Path to T009 canonical quoter results JSON")
    parser.add_argument("--fill-matches-path", default=None, help="Path to fill matches JSON")
    parser.add_argument("--watchlist-path", default=None, help="Path to extended_watchlist JSON")
    parser.add_argument("--extra-registries", nargs="*", default=[], help="Extra registry JSON paths")
    parser.add_argument("--token-registry-path", default=None, help="Path to token_registry JSON")
    parser.add_argument("--out-dir", default=None, help="Output directory")

    args = parser.parse_args()

    res = run_census_coverage(
        canonical_quoter_path=args.canonical_quoter_path,
        fill_matches_path=args.fill_matches_path,
        watchlist_path=args.watchlist_path,
        extra_registry_paths=args.extra_registries,
        token_registry_path=args.token_registry_path,
        out_dir=args.out_dir
    )

    print(json.dumps(res["summary"], indent=2))


if __name__ == "__main__":
    main()
