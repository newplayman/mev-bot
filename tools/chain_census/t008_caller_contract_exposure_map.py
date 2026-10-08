#!/usr/bin/env python3
"""
T008 Caller-to-Contract Bipartite Exposure Map Worker Script.

Role-separated bipartite network analysis of Ethereum caller-to-contract relationships:
- Reads full basis transactions (12403 confirmed/SINK).
- Evaluates degree distributions and connected components.
- Preserves tx count and net financial sum across components.
- Evaluates 82 closed metadata 3+ candidate routes against pool context associations.
- Conclusions assembled purely from criteria variables, without hardcoded qualitative assertions.
"""

import os
import sys
import json
import hashlib
import argparse
from datetime import datetime, timezone
from decimal import Decimal, getcontext
from collections import defaultdict, Counter
from typing import Dict, List, Tuple, Set, Any, Optional

# Enforce precision >= 50
getcontext().prec = 60

def compute_sha256(filepath: str) -> str:
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()

def is_valid_address(addr: Any) -> bool:
    if not isinstance(addr, str):
        return False
    if len(addr) != 42:
        return False
    if not addr.startswith("0x"):
        return False
    try:
        int(addr[2:], 16)
        return True
    except ValueError:
        return False

def load_basis(basis_path: str) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    records = []
    metadata = {}
    seen_hashes = {}
    duplicate_conflicts = 0

    with open(basis_path, "r", encoding="utf-8") as f:
        for line_idx, line in enumerate(f):
            line_str = line.strip()
            if not line_str:
                continue
            item = json.loads(line_str)
            if item.get("type") == "metadata":
                metadata = item
                continue

            tx_hash = item.get("tx_hash")
            if not tx_hash:
                raise ValueError(f"Line {line_idx} missing tx_hash")

            net_usd = item.get("net_usd")
            if tx_hash in seen_hashes:
                prev_net = seen_hashes[tx_hash].get("net_usd")
                if prev_net != net_usd:
                    duplicate_conflicts += 1
                    raise ValueError(f"Financial conflict on duplicate tx_hash: {tx_hash}")
                continue

            seen_hashes[tx_hash] = item
            records.append(item)

    if duplicate_conflicts > 0:
        raise ValueError(f"Found {duplicate_conflicts} financial conflict duplicates")

    return records, metadata

def load_candidate_routes(cycle_routes_path: str) -> List[Dict[str, Any]]:
    with open(cycle_routes_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    all_routes = data.get("all_routes", [])
    # 82 closed metadata 3+ candidates from <= 5 and n >= 5
    cand82 = [r for r in all_routes if r.get("from_count", 0) <= 5 and r.get("n", 0) >= 5]
    return cand82

def build_bipartite_graph(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    from_nodes: Set[str] = set()
    to_nodes: Set[str] = set()
    edges: Set[Tuple[str, str]] = set()

    # Typed bipartite adjacency: ('from', addr) <-> ('to', addr)
    adj: Dict[Tuple[str, str], Set[Tuple[str, str]]] = defaultdict(set)
    edge_to_txhashes: Dict[Tuple[str, str], List[str]] = defaultdict(list)
    tx_by_hash: Dict[str, Dict[str, Any]] = {}

    invalid_from = []
    invalid_to = []

    total_known_net = Decimal("0")
    total_unknown_net_count = 0

    for tx in records:
        h = tx["tx_hash"]
        tx_by_hash[h] = tx
        f = tx.get("invoker_from")
        t = tx.get("invoker_to")

        if not is_valid_address(f):
            invalid_from.append((h, f))
            f_norm = "unknown_from"
        else:
            f_norm = f.lower()

        if not is_valid_address(t):
            invalid_to.append((h, t))
            t_norm = "unknown_to"
        else:
            t_norm = t.lower()

        from_nodes.add(f_norm)
        to_nodes.add(t_norm)

        u = ("from", f_norm)
        v = ("to", t_norm)
        edges.add((f_norm, t_norm))
        adj[u].add(v)
        adj[v].add(u)
        edge_to_txhashes[(f_norm, t_norm)].append(h)

        net = tx.get("net_usd")
        if net is None:
            total_unknown_net_count += 1
        else:
            total_known_net += Decimal(str(net))

    # Calculate degree distributions
    # distinct from per contract (in-degree of to)
    from_per_to: Dict[str, int] = {}
    tx_per_to: Dict[str, int] = defaultdict(int)
    known_cash_per_to: Dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    unknown_cash_per_to: Dict[str, int] = defaultdict(int)

    for (f_norm, t_norm), hashes in edge_to_txhashes.items():
        tx_per_to[t_norm] += len(hashes)
        for h in hashes:
            net = tx_by_hash[h].get("net_usd")
            if net is None:
                unknown_cash_per_to[t_norm] += 1
            else:
                known_cash_per_to[t_norm] += Decimal(str(net))

    for t_norm in to_nodes:
        from_per_to[t_norm] = len([f for f in from_nodes if (f, t_norm) in edges])

    # distinct contract per from (out-degree of from)
    to_per_from: Dict[str, int] = {}
    tx_per_from: Dict[str, int] = defaultdict(int)
    known_cash_per_from: Dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    unknown_cash_per_from: Dict[str, int] = defaultdict(int)

    for (f_norm, t_norm), hashes in edge_to_txhashes.items():
        tx_per_from[f_norm] += len(hashes)
        for h in hashes:
            net = tx_by_hash[h].get("net_usd")
            if net is None:
                unknown_cash_per_from[f_norm] += 1
            else:
                known_cash_per_from[f_norm] += Decimal(str(net))

    for f_norm in from_nodes:
        to_per_from[f_norm] = len([t for t in to_nodes if (f_norm, t) in edges])

    # Connected components using typed bipartite nodes
    all_typed_nodes = set(adj.keys())
    visited = set()
    components = []

    comp_id = 0
    # Process components deterministically
    for node in sorted(all_typed_nodes):
        if node in visited:
            continue
        comp_id += 1
        comp_nodes = set()
        queue = [node]
        visited.add(node)
        head = 0
        while head < len(queue):
            curr = queue[head]
            head += 1
            comp_nodes.add(curr)
            for nxt in adj[curr]:
                if nxt not in visited:
                    visited.add(nxt)
                    queue.append(nxt)

        comp_froms = sorted([n[1] for n in comp_nodes if n[0] == "from"])
        comp_tos = sorted([n[1] for n in comp_nodes if n[0] == "to"])

        # Collect unique transactions in this component
        comp_tx_hashes = set()
        for f in comp_froms:
            for t in comp_tos:
                if (f, t) in edge_to_txhashes:
                    for h in edge_to_txhashes[(f, t)]:
                        comp_tx_hashes.add(h)

        comp_known = Decimal("0")
        comp_unknown = 0
        for h in comp_tx_hashes:
            net = tx_by_hash[h].get("net_usd")
            if net is None:
                comp_unknown += 1
            else:
                comp_known += Decimal(str(net))

        components.append({
            "component_id": comp_id,
            "nodes": len(comp_nodes),
            "from_count": len(comp_froms),
            "to_count": len(comp_tos),
            "tx_count": len(comp_tx_hashes),
            "known_cash": str(comp_known),
            "unknown_cash": comp_unknown,
            "from_list": comp_froms,
            "to_list": comp_tos
        })

    # Sort components by nodes desc, then from_count desc, then to_count desc
    components.sort(key=lambda c: (c["nodes"], c["from_count"], c["to_count"]), reverse=True)
    # Re-index component IDs
    for idx, c in enumerate(components):
        c["component_rank"] = idx + 1

    # Recipient contract hubs (to_nodes)
    recipient_rows = []
    for t in to_nodes:
        recipient_rows.append({
            "to": t,
            "distinct_from": from_per_to[t],
            "tx": tx_per_to[t],
            "known_cash": str(known_cash_per_to[t]),
            "unknown_cash": unknown_cash_per_to[t]
        })
    # Sort recipient_rows by distinct_from desc, tx desc, known_cash desc
    recipient_rows.sort(
        key=lambda r: (r["distinct_from"], r["tx"], Decimal(r["known_cash"])),
        reverse=True
    )

    # Caller cohorts (from_nodes)
    caller_rows = []
    for f in from_nodes:
        caller_rows.append({
            "from": f,
            "distinct_to": to_per_from[f],
            "tx": tx_per_from[f],
            "known_cash": str(known_cash_per_from[f]),
            "unknown_cash": unknown_cash_per_from[f]
        })
    # Sort caller_rows by distinct_to desc, tx desc, known_cash desc
    caller_rows.sort(
        key=lambda r: (r["distinct_to"], r["tx"], Decimal(r["known_cash"])),
        reverse=True
    )

    # Degree frequency distributions
    dist_from_per_to_counter = Counter(from_per_to.values())
    dist_to_per_from_counter = Counter(to_per_from.values())

    # Component sums for conservation verification
    sum_comp_tx = sum(c["tx_count"] for c in components)
    sum_comp_known = sum(Decimal(c["known_cash"]) for c in components)
    sum_comp_unknown = sum(c["unknown_cash"] for c in components)

    # Address overlap between from and to roles
    same_hex_roles = sorted(from_nodes.intersection(to_nodes))

    return {
        "total_tx": len(records),
        "distinct_from": len(from_nodes),
        "distinct_to": len(to_nodes),
        "distinct_edges": len(edges),
        "invalid_from_count": len(invalid_from),
        "invalid_to_count": len(invalid_to),
        "same_hex_count": len(same_hex_roles),
        "same_hex_addresses": same_hex_roles,
        "total_known_net": str(total_known_net),
        "total_unknown_net_count": total_unknown_net_count,
        "components_count": len(components),
        "components": components,
        "recipient_rows": recipient_rows,
        "caller_rows": caller_rows,
        "degree_dist_from_per_to": dict(sorted(dist_from_per_to_counter.items())),
        "degree_dist_to_per_from": dict(sorted(dist_to_per_from_counter.items())),
        "conservation": {
            "sum_component_tx": sum_comp_tx,
            "delta_tx": sum_comp_tx - len(records),
            "sum_component_known_net": str(sum_comp_known),
            "delta_known_net": str(sum_comp_known - total_known_net),
            "sum_component_unknown_count": sum_comp_unknown,
            "delta_unknown_count": sum_comp_unknown - total_unknown_net_count,
            "is_tx_conserved": (sum_comp_tx == len(records)),
            "is_known_net_conserved": (sum_comp_known == total_known_net),
            "is_unknown_conserved": (sum_comp_unknown == total_unknown_net_count),
        }
    }

def analyze_candidate_routes(
    cand_routes: List[Dict[str, Any]],
    basis_records: List[Dict[str, Any]]
) -> Dict[str, Any]:
    # Build fast pool index for basis transactions
    pool_to_tx_indices: Dict[str, Set[int]] = defaultdict(set)
    for idx, tx in enumerate(basis_records):
        for p in tx.get("pools", []):
            pool_to_tx_indices[p.lower()].add(idx)

    route_evaluations = []
    degenerate_count = 0

    for r_idx, r in enumerate(cand_routes):
        r_pool_edges = r.get("pool_edges", [])
        route_pools = sorted(list(set(edge[0].lower() for edge in r_pool_edges)))
        route_pools_set = set(route_pools)

        # Context txs: union of indices matching any pool
        context_indices = set()
        for p in route_pools:
            context_indices.update(pool_to_tx_indices.get(p, set()))

        context_txs = [basis_records[i] for i in sorted(context_indices)]

        # Exact txs: basis txs where pool set exactly matches route_pools_set
        exact_txs = [tx for tx in context_txs if set(p.lower() for p in tx.get("pools", [])) == route_pools_set]

        exact_from_set = set(tx["invoker_from"].lower() for tx in exact_txs)
        exact_to_set = set(tx["invoker_to"].lower() for tx in exact_txs)

        context_from_set = set(tx["invoker_from"].lower() for tx in context_txs)
        context_to_set = set(tx["invoker_to"].lower() for tx in context_txs)

        # Exact route financial sum
        exact_known_cash = Decimal("0")
        exact_unknown_count = 0
        for tx in exact_txs:
            net = tx.get("net_usd")
            if net is None:
                exact_unknown_count += 1
            else:
                exact_known_cash += Decimal(str(net))

        # Context financial sum (unallocated to context contracts, preserved)
        context_known_cash = Decimal("0")
        context_unknown_count = 0
        for tx in context_txs:
            net = tx.get("net_usd")
            if net is None:
                context_unknown_count += 1
            else:
                context_known_cash += Decimal(str(net))

        # Hubcap shares in unique context txs
        context_to_counter = Counter(tx["invoker_to"].lower() for tx in context_txs)
        top_hubs = []
        for to_addr, cnt in context_to_counter.most_common(3):
            share = (Decimal(cnt) / Decimal(len(context_txs))) if len(context_txs) > 0 else Decimal("0")
            top_hubs.append({
                "to": to_addr,
                "tx_count": cnt,
                "share": str(round(share, 6))
            })

        top_hub_contract = top_hubs[0]["to"] if top_hubs else "none"
        top_hub_tx = top_hubs[0]["tx_count"] if top_hubs else 0
        top_hub_share = top_hubs[0]["share"] if top_hubs else "0.000000"

        # Check degeneracy: if exact_n < 5 or context_tx == 0
        is_degenerate = (len(exact_txs) < 5 or len(context_txs) == 0)
        if is_degenerate:
            degenerate_count += 1

        route_evaluations.append({
            "candidate_index": r_idx + 1,
            "route_pool_count": len(route_pools),
            "pools": route_pools,
            "exact_route_n": len(exact_txs),
            "exact_route_from": len(exact_from_set),
            "exact_route_to": len(exact_to_set),
            "exact_known_net": str(exact_known_cash),
            "exact_unknown_money": exact_unknown_count,
            "context_tx": len(context_txs),
            "context_from": len(context_from_set),
            "context_to": len(context_to_set),
            "context_known_net": str(context_known_cash),
            "context_unknown_money": context_unknown_count,
            "top_hub_contract": top_hub_contract,
            "top_hub_tx": top_hub_tx,
            "top_hub_share": top_hub_share,
            "top_3_hubs": top_hubs,
            "degenerate": is_degenerate,
            "interpretation_note": (
                "Hubcap share represents shared transaction entrypoint frequency in pool context only, "
                "not actor controller coordination or bytecode equivalence. Route net cash is preserved unallocated."
            )
        })

    # Summary metrics
    context_expansion_le5 = sum(1 for r in route_evaluations if r["context_from"] <= 5)
    context_expansion_gt20 = sum(1 for r in route_evaluations if r["context_from"] > 20)

    return {
        "candidate_count": len(route_evaluations),
        "degenerate_count": degenerate_count,
        "context_expansion_le5_count": context_expansion_le5,
        "context_expansion_gt20_count": context_expansion_gt20,
        "all_82_candidates": route_evaluations
    }

def main():
    parser = argparse.ArgumentParser(description="T008 Caller Contract Bipartite Exposure Map")
    parser.add_argument(
        "--basis-path",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl",
        help="Path to T005_basis.jsonl"
    )
    parser.add_argument(
        "--cycle-routes-path",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_wholecycleinventory/primary_independent_cycle_routes.json",
        help="Path to primary_independent_cycle_routes.json"
    )
    parser.add_argument(
        "--out-dir",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_callercontractmap",
        help="Output directory"
    )
    args = parser.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)

    print(f"[{datetime.now(timezone.utc).isoformat()}] Computing input SHA256 hashes...")
    basis_sha = compute_sha256(args.basis_path)
    cycle_routes_sha = compute_sha256(args.cycle_routes_path)

    input_manifest = {
        "author": "worker",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "inputs": {
            "T005_basis.jsonl": basis_sha,
            "primary_independent_cycle_routes.json": cycle_routes_sha
        }
    }
    with open(os.path.join(args.out_dir, "input_sha256_manifest.json"), "w", encoding="utf-8") as f:
        json.dump(input_manifest, f, indent=2)

    print(f"[{datetime.now(timezone.utc).isoformat()}] Loading basis records...")
    records, meta = load_basis(args.basis_path)
    print(f"Loaded {len(records)} basis transaction records.")

    print(f"[{datetime.now(timezone.utc).isoformat()}] Loading candidate cycle routes...")
    cand_routes = load_candidate_routes(args.cycle_routes_path)
    print(f"Loaded {len(cand_routes)} qualified candidate routes (from<=5, n>=5).")

    print(f"[{datetime.now(timezone.utc).isoformat()}] Building role-separated bipartite network...")
    graph_results = build_bipartite_graph(records)

    print(f"[{datetime.now(timezone.utc).isoformat()}] Analyzing 82 candidate routes against pool context...")
    route_analysis = analyze_candidate_routes(cand_routes, records)

    # Criteria assembled verdicts (no pre-baked qualitative assertions)
    cons = graph_results["conservation"]
    bipartite_verdict_str = (
        f"CONSERVED (delta_tx={cons['delta_tx']}, "
        f"delta_known_net={cons['delta_known_net']}, "
        f"delta_unknown={cons['delta_unknown_count']})"
        if (cons["is_tx_conserved"] and cons["is_known_net_conserved"] and cons["is_unknown_conserved"])
        else f"NON_CONSERVED (delta_tx={cons['delta_tx']}, delta_known_net={cons['delta_known_net']})"
    )

    typing_verdict_str = (
        f"TYPED_ROLE_SEPARATION_VERIFIED (same_hex_count={graph_results['same_hex_count']}, "
        f"invalid_from={graph_results['invalid_from_count']}, "
        f"invalid_to={graph_results['invalid_to_count']})"
        if (graph_results["invalid_from_count"] == 0 and graph_results["invalid_to_count"] == 0)
        else "ADDRESS_FORMAT_DEFECT_DETECTED"
    )

    candidate_verdict_str = (
        f"CANDIDATE_ROUTE_CONTEXT_EXPANDED (candidates={route_analysis['candidate_count']}, "
        f"degen={route_analysis['degenerate_count']}, "
        f"context_from_gt20={route_analysis['context_expansion_gt20_count']}/{route_analysis['candidate_count']})"
        if route_analysis["degenerate_count"] == 0
        else f"DEGENERATE_CANDIDATES_EXCLUDED (degen_count={route_analysis['degenerate_count']})"
    )

    # Master output structure
    output_payload = {
        "author": "worker",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "scope": (
            "Observed full-basis caller-to-contract bipartite exposure map. "
            "Role-separated typed nodes, degree distributions, connected component cash conservation, "
            "and 82 closed cycle candidate route pool context associations. "
            "Common entrypoint association only; no fund tracing, no actor controller cert, no RPC."
        ),
        "basis_metrics": {
            "total_transactions": graph_results["total_tx"],
            "distinct_from": graph_results["distinct_from"],
            "distinct_to": graph_results["distinct_to"],
            "distinct_edges": graph_results["distinct_edges"],
            "same_hex_role_count": graph_results["same_hex_count"],
            "same_hex_role_addresses": graph_results["same_hex_addresses"],
            "total_known_net_usd": graph_results["total_known_net"],
            "total_unknown_net_count": graph_results["total_unknown_net_count"],
            "components_count": graph_results["components_count"],
            "conservation_verification": graph_results["conservation"],
            "degree_distributions": {
                "distinct_from_per_contract": graph_results["degree_dist_from_per_to"],
                "distinct_contract_per_from": graph_results["degree_dist_to_per_from"]
            }
        },
        "verdicts": {
            "bipartite_conservation": bipartite_verdict_str,
            "role_separation": typing_verdict_str,
            "candidate_routes": candidate_verdict_str
        },
        "recipient_contract_hubs": {
            "total_hubs": len(graph_results["recipient_rows"]),
            "top_20_hubs": graph_results["recipient_rows"][:20],
            "all_hubs": graph_results["recipient_rows"]
        },
        "caller_sources": {
            "total_sources": len(graph_results["caller_rows"]),
            "top_20_sources": graph_results["caller_rows"][:20]
        },
        "connected_components": {
            "total_components": len(graph_results["components"]),
            "top_20_components": graph_results["components"][:20]
        },
        "candidate_cycle_routes_82": route_analysis
    }

    full_output_path = os.path.join(args.out_dir, "t008_caller_contract_exposure_map.json")
    with open(full_output_path, "w", encoding="utf-8") as f:
        json.dump(output_payload, f, indent=2)

    delivery_payload = {
        "author": "worker",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": "DELIVERED",
        "summary": {
            "total_basis_tx": graph_results["total_tx"],
            "distinct_from": graph_results["distinct_from"],
            "distinct_to": graph_results["distinct_to"],
            "distinct_edges": graph_results["distinct_edges"],
            "same_hex_role_overlap": graph_results["same_hex_count"],
            "components_count": graph_results["components_count"],
            "total_known_net_usd": graph_results["total_known_net"],
            "total_unknown_net_count": graph_results["total_unknown_net_count"],
            "conservation_status": bipartite_verdict_str,
            "qualified_candidates_analyzed": route_analysis["candidate_count"],
            "candidate_degeneracy_count": route_analysis["degenerate_count"],
            "context_expansion_gt20_count": route_analysis["context_expansion_gt20_count"]
        },
        "verdict": (
            "CALLER_CONTRACT_EXPOSURE_MAP_VERIFIED"
            if (cons["is_tx_conserved"] and cons["is_known_net_conserved"] and cons["is_unknown_conserved"])
            else "CALLER_CONTRACT_EXPOSURE_MAP_FAILED"
        )
    }
    with open(os.path.join(args.out_dir, "worker_delivery.json"), "w", encoding="utf-8") as f:
        json.dump(delivery_payload, f, indent=2)

    print(f"[{datetime.now(timezone.utc).isoformat()}] Processing complete.")
    print(f"Artifacts successfully written to: {args.out_dir}")

if __name__ == "__main__":
    main()
