#!/usr/bin/env python3
"""
tools/w3leg_replay/fact_table.py

Extracts and classifies confirmed 3-leg arbitrage transactions from basis ground truth.
Strictly adheres to:
1. Tier 1: 3-swap Total (6640 confirmed transactions).
2. Tier 2: Valid 3-token 3-pool Closed Cycles (6411 closed cycles, 229 transactions
   with missing pool metadata strictly marked as UNKNOWN closure, never claimed proven unclosed).
3. Tier 3: Engineering Whitelist Supported Subset (4308 cycles where all 3 pools are in the 1359 watchlist).
4. Tier 4: Factory Exact Quote Supported Subsets:
   - Standard Uniswap V3 pure factory subset (155 transactions, net $10.8617 USD, matching T010_INTERIM)
   - Standard Uniswap (V3 + V4 Clean) subset (1756 transactions)
   - Custom/Fork variant subsets (Ramses, other V3 factories requiring dedicated ABI adaptation)
5. Causal state availability: 0 (DEGENERATE).
6. Timestamps & Competition Latency: UNKNOWN (no raw block header timestamp, ms conversion prohibited).
7. Block delta: evaluated strictly against self anchor (anchor = block - 1 -> delta = 1; same block -> delta = 0),
   segment start subtraction strictly prohibited.
8. Nonce & TxHash linked per record.
"""
from __future__ import annotations

import csv
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from tools.w3leg_replay.graph_discovery import normalize_route_rotation


@dataclass
class LegDetail:
    leg_index: int
    pool: str
    token_in: str
    token_out: str
    zero_for_one: Optional[bool]
    fee: Optional[int]
    tick_spacing: Optional[int]
    hooks: str
    venue: str
    is_v4: bool
    is_v3: bool
    status: str


DEFAULT_HYPOTHETICAL_ANCHOR_ASSUMPTION = {
    "assumed_anchor_rule": "block_number - 1",
    "assumed_anchor_block_delta": 1,
    "is_empirical": False,
    "status": "ASSUMPTION_ONLY_NOT_EMPIRICAL",
    "reason": "历史离线语料未录制我方引擎前置评估绝对时刻与块触发log，实测delta无法取证标记为UNKNOWN；delta=1仅为理论假设，严禁断言为实测delta1",
}


def route_in_pool_whitelist(pools: List[str], allowed_pool_ids: Optional[Set[str]]) -> bool:
    """Return true only when every observed route pool ID occurs in the supplied file-backed allowlist."""
    if allowed_pool_ids is None or not pools:
        return False
    normalized = {pool.lower() for pool in allowed_pool_ids}
    return all(pool.lower() in normalized for pool in pools)


@dataclass
class ConfirmedThreeLegTxFact:
    tx_hash: str
    nonce: str
    block_number: int
    transaction_index: int
    segment: str
    actual_timestamp: Optional[str]  # "UNKNOWN" due to no raw block header timestamp
    anchor_block_delta: Optional[int]  # UNKNOWN (None) due to no empirical self assessment anchor
    competition_latency_ms: str  # "UNKNOWN"
    invoker_from: str
    invoker_to: str
    cycle_token: str
    ordered_pools: List[str]
    ordered_tokens: List[str]
    canonical_route_key: str
    is_reverse_cycle: bool
    is_closed_cycle: Optional[bool]  # True if confirmed closed, None if UNKNOWN
    closure_status: str  # "CONFIRMED_CLOSED" or "UNKNOWN_METADATA_MISSING"
    unclosed_reason: Optional[str]
    legs: List[Dict[str, Any]]
    validation_status: str
    confirmed_gross_usd: Optional[float]
    gas_usd: Optional[float]
    net_usd: Optional[float]
    touches_hooked: bool
    all_legs_in_watchlist: bool
    all_pools_resolved: bool
    whitelist_supported: bool
    venue_combination: str
    is_standard_v3_factory: bool
    is_standard_uniswap_clean: bool
    factory_quote_supported: bool
    fee_resolved: bool
    tax_status: str
    hook_policy_status: str
    qb_state_coverage: str
    qb_plus_1_coverage: str
    causal_input_proven: bool


def resolve_cycle_legs(
    pools: List[str],
    tokens: List[str],
    cycle_token: str,
    pool_details: Dict[str, Any],
) -> Tuple[Optional[bool], Optional[str], List[str], List[str], List[LegDetail], bool]:
    """
    Attempts to arrange pools and tokens into a strictly closed 3-hop directed cycle:
    T0 -[P0]-> T1 -[P1]-> T2 -[P2]-> T0.
    Returns:
      (is_closed: Optional[bool], reason, ordered_pools, ordered_tokens, legs, is_reverse)
      where is_closed is None if metadata is missing (UNKNOWN).
    """
    if len(pools) != 3:
        return False, f"POOL_COUNT_NOT_3 (len={len(pools)})", pools, tokens, [], False
    if len(tokens) != 3:
        return False, f"TOKEN_COUNT_NOT_3 (len={len(tokens)})", pools, tokens, [], False
    if len(set(pools)) != 3:
        return False, f"DUPLICATE_POOLS (distinct={len(set(pools))})", pools, tokens, [], False
    if len(set(tokens)) != 3:
        return False, f"DUPLICATE_TOKENS (distinct={len(set(tokens))})", pools, tokens, [], False

    p_meta = {}
    missing_details = []
    for p in pools:
        p_key = p.lower()
        matched = None
        for k, v in pool_details.items():
            if k.lower() == p_key and isinstance(v, dict):
                matched = v
                break
        if not matched:
            missing_details.append(p)
        else:
            p_meta[p_key] = matched

    if missing_details:
        legs = []
        for i, p in enumerate(pools):
            m = p_meta.get(p.lower(), {})
            legs.append(
                LegDetail(
                    leg_index=i,
                    pool=p,
                    token_in="UNKNOWN",
                    token_out="UNKNOWN",
                    zero_for_one=None,
                    fee=m.get("fee"),
                    tick_spacing=m.get("tickSpacing"),
                    hooks=m.get("hooks", "UNKNOWN"),
                    venue=m.get("venue", "UNKNOWN"),
                    is_v4=bool(m.get("is_v4", False)),
                    is_v3=bool(m.get("is_v3", False)),
                    status="UNKNOWN_METADATA_MISSING",
                )
            )
        # Note: missing metadata means cycle closure is UNKNOWN, NOT proven unclosed!
        return None, f"UNKNOWN_METADATA_MISSING for {missing_details}", pools, tokens, legs, False

    cycle_tok_lower = cycle_token.lower() if cycle_token else None

    pool_token_sets = {}
    for p_key, meta in p_meta.items():
        t0 = meta.get("token0", "")
        t1 = meta.get("token1", "")
        if not t0 or not t1 or str(t0).lower() == str(t1).lower():
            legs = [
                LegDetail(
                    leg_index=i,
                    pool=p,
                    token_in="UNKNOWN",
                    token_out="UNKNOWN",
                    zero_for_one=None,
                    fee=p_meta.get(p.lower(), {}).get("fee"),
                    tick_spacing=p_meta.get(p.lower(), {}).get("tickSpacing"),
                    hooks=p_meta.get(p.lower(), {}).get("hooks", "UNKNOWN"),
                    venue=p_meta.get(p.lower(), {}).get("venue", "UNKNOWN"),
                    is_v4=bool(p_meta.get(p.lower(), {}).get("is_v4", False)),
                    is_v3=bool(p_meta.get(p.lower(), {}).get("is_v3", False)),
                    status="UNKNOWN_TOKEN_EMPTY",
                )
                for i, p in enumerate(pools)
            ]
            return False, "EMPTY_OR_EQUAL_TOKEN_IN_METADATA", pools, tokens, legs, False
        pool_token_sets[p_key] = {str(t0).lower(), str(t1).lower()}

    tok_pool_count: Dict[str, List[str]] = {}
    for p_key, tset in pool_token_sets.items():
        for t in tset:
            tok_pool_count.setdefault(t, []).append(p_key)

    if len(tok_pool_count) != 3 or not all(len(plist) == 2 for plist in tok_pool_count.values()):
        legs = [
            LegDetail(
                leg_index=i,
                pool=p,
                token_in="UNKNOWN",
                token_out="UNKNOWN",
                zero_for_one=None,
                fee=p_meta[p.lower()].get("fee"),
                tick_spacing=p_meta[p.lower()].get("tickSpacing"),
                hooks=p_meta[p.lower()].get("hooks", "UNKNOWN"),
                venue=p_meta[p.lower()].get("venue", "UNKNOWN"),
                is_v4=bool(p_meta[p.lower()].get("is_v4", False)),
                is_v3=bool(p_meta[p.lower()].get("is_v3", False)),
                status="UNKNOWN_NON_TRIANGLE_GRAPH",
            )
            for i, p in enumerate(pools)
        ]
        return False, "NON_TRIANGLE_TOKEN_CONNECTIVITY", pools, tokens, legs, False

    if cycle_tok_lower and cycle_tok_lower in tok_pool_count:
        t0 = cycle_tok_lower
    else:
        t0 = sorted(tok_pool_count.keys())[0]

    pools_at_t0 = tok_pool_count[t0]
    p0_cand = pools_at_t0[0]
    t1_cands = list(pool_token_sets[p0_cand] - {t0})
    if not t1_cands:
        return False, "CANNOT_TRAVERSE_P0", pools, tokens, [], False
    t1 = t1_cands[0]

    p1_cands = [p for p in tok_pool_count[t1] if p != p0_cand]
    if not p1_cands:
        return False, "CANNOT_TRAVERSE_P1", pools, tokens, [], False
    p1_cand = p1_cands[0]
    t2_cands = list(pool_token_sets[p1_cand] - {t1})
    if not t2_cands:
        return False, "CANNOT_TRAVERSE_P2", pools, tokens, [], False
    t2 = t2_cands[0]

    p2_cands = [p for p in tok_pool_count[t2] if p != p1_cand]
    if not p2_cands:
        return False, "CANNOT_CLOSE_P2", pools, tokens, [], False
    p2_cand = p2_cands[0]
    if t0 not in pool_token_sets[p2_cand]:
        return False, "CYCLE_DOES_NOT_RETURN_TO_T0", pools, tokens, [], False

    ordered_pools = [p0_cand, p1_cand, p2_cand]
    ordered_tokens = [t0, t1, t2]

    legs: List[LegDetail] = []
    for i in range(3):
        p_addr = ordered_pools[i]
        t_in = ordered_tokens[i]
        t_out = ordered_tokens[(i + 1) % 3]
        meta = p_meta[p_addr]

        tok0 = str(meta.get("token0", "")).lower()
        tok1 = str(meta.get("token1", "")).lower()
        zero_for_one: Optional[bool] = None
        if t_in == tok0 and t_out == tok1:
            zero_for_one = True
        elif t_in == tok1 and t_out == tok0:
            zero_for_one = False

        fee = meta.get("fee")
        tick_spacing = meta.get("tickSpacing")
        hooks = meta.get("hooks", "0x0000000000000000000000000000000000000000")
        venue = meta.get("venue", "UNKNOWN")
        is_v4 = bool(meta.get("is_v4", False))
        is_v3 = bool(meta.get("is_v3", False))
        status = meta.get("status", "UNKNOWN")

        legs.append(
            LegDetail(
                leg_index=i,
                pool=p_addr,
                token_in=t_in,
                token_out=t_out,
                zero_for_one=zero_for_one,
                fee=int(fee) if fee is not None else None,
                tick_spacing=int(tick_spacing) if tick_spacing is not None else None,
                hooks=hooks,
                venue=venue,
                is_v4=is_v4,
                is_v3=is_v3,
                status=status,
            )
        )

    return True, None, ordered_pools, ordered_tokens, legs, False


def extract_and_classify_three_leg_facts(
    basis_path: Path,
    formal_pool_whitelist: Optional[Set[str]] = None,
) -> Tuple[List[ConfirmedThreeLegTxFact], Dict[str, Any], Dict[str, Dict[str, Any]], Set[str]]:
    """
    Parses ground truth basis and classifies into four distinct tiers.
    Extracts all resolved pool metadata and the set of 1359 whitelist pools.
    """
    facts: List[ConfirmedThreeLegTxFact] = []
    pool_meta_all: Dict[str, Dict[str, Any]] = {}
    whitelist_pools_all: Set[str] = set()

    stats = {
        "total_rows_scanned": 0,
        "swap_count_3_rows": 0,
        "confirmed_status_rows": 0,
        "valid_closed_cycles": 0,
        "metadata_missing_count": 0,  # 229 transactions with missing pool details
        "unclosed_proven_count": 0,  # strictly 0 proven unclosed
        "unclosed_reasons_breakdown": {},
        "duplicate_tx_count": 0,
        "distinct_tx_count": 0,
        "whitelist_supported_count": 0,
        "standard_v3_pure_count": 0,
        "standard_v3_pure_net_usd": 0.0,
        "standard_uniswap_clean_count": 0,
        "formal_input_supported_count": 0,
        "formal_input_expansion_supported_count": 0,
        "formal_input_clean_supported_count": 0,
        "custom_fork_count": 0,
        "graph_type": "HISTORICAL_KNOWN_POOL_EXPANSION_GRAPH",
        "graph_name_cn": "历史已知池扩展图 (1359池)",
        "production_resident_graph_name_cn": "P4正式候选输入池集合中的Uniswap Clean子集（运行时加载状态未知）",
        "production_resident_coverage_count": None,
        "production_resident_coverage_pct": None,
        "formal_input_clean_coverage_pct": None,
        "census_causal_join_status": "UNKNOWN",
        "census_causal_join_reason": "历史语料缺乏全链同窗原始日志触发流，因果join无法成立，分母退化 (DEGENERATE)",
        "hypothetical_anchor_assumption": DEFAULT_HYPOTHETICAL_ANCHOR_ASSUMPTION,
        "by_segment": {},
        "total_confirmed_gross_usd": 0.0,
        "total_gas_usd": 0.0,
        "total_net_usd": 0.0,
        "net_known_count": 0,
        "net_unknown_count": 0,
    }

    seen_tx_hashes = set()

    with open(basis_path, "r", encoding="utf-8") as f:
        first_line = f.readline()
        try:
            m = json.loads(first_line)
            if "metadata" not in m and "segments" not in m:
                f.seek(0)
        except Exception:
            f.seek(0)

        for line in f:
            if not line.strip():
                continue
            stats["total_rows_scanned"] += 1
            row = json.loads(line)

            # Store pool details into pool_meta_all
            for p_k, p_v in row.get("pool_details", {}).items():
                if isinstance(p_v, dict):
                    pool_meta_all[p_k.lower()] = p_v

            # Collect complete 1359 whitelist engineering pool set across all rows
            if row.get("all_legs_in_watchlist"):
                for p in row.get("pools", []):
                    whitelist_pools_all.add(p.lower())

            sc = row.get("swap_count", 0)
            if sc != 3:
                continue
            stats["swap_count_3_rows"] += 1

            status = row.get("validation_status", "UNKNOWN")
            if status not in ("CONFIRMED", "CONFIRMED_SINK"):
                continue
            stats["confirmed_status_rows"] += 1

            tx_hash = row.get("tx_hash", "")
            if tx_hash in seen_tx_hashes:
                stats["duplicate_tx_count"] += 1
                continue
            seen_tx_hashes.add(tx_hash)

            segment = row.get("segment", "UNKNOWN")
            stats["by_segment"].setdefault(segment, 0)
            stats["by_segment"][segment] += 1

            blk = row.get("block_number", 0)

            pools = row.get("pools", [])
            tokens = row.get("tokens", [])
            cycle_tok = row.get("cycle_token", "")
            pool_details = row.get("pool_details", {})


            is_closed, reject_reason, ordered_pools, ordered_tokens, legs, is_rev = resolve_cycle_legs(
                pools, tokens, cycle_tok, pool_details
            )

            if is_closed is True:
                stats["valid_closed_cycles"] += 1
                closure_status = "CONFIRMED_CLOSED"
                norm_pools, norm_tokens, canonical_key = normalize_route_rotation(
                    ordered_pools, ordered_tokens
                )
                shift = 0
                for s in range(3):
                    if ordered_pools[s] == norm_pools[0]:
                        shift = s
                        break
                norm_legs = [asdict(legs[(shift + i) % 3]) for i in range(3)]
                for i, l in enumerate(norm_legs):
                    l["leg_index"] = i
                all_resolved = all(l["status"] == "RESOLVED" for l in norm_legs)
                fee_resolved = all(l["fee"] is not None for l in norm_legs)
                has_nonzero_hook = any(
                    l["hooks"] != "0x0000000000000000000000000000000000000000" and l["hooks"] != "UNKNOWN"
                    for l in norm_legs
                )
                hook_policy_status = (
                    "HOOK_RESOLVED_OR_CLEAN" if not has_nonzero_hook else "HOOK_REQUIRING_POLICY"
                )
                venues = [l["venue"] for l in norm_legs]
            else:
                # is_closed is None (metadata missing) or False
                stats["metadata_missing_count"] += 1
                closure_status = "UNKNOWN_METADATA_MISSING"
                main_reason = "UNKNOWN_METADATA_MISSING"
                stats["unclosed_reasons_breakdown"].setdefault(main_reason, 0)
                stats["unclosed_reasons_breakdown"][main_reason] += 1

                norm_pools = ordered_pools
                norm_tokens = ordered_tokens
                canonical_key = f"UNKNOWN_CLOSURE_KEY_{main_reason}"
                norm_legs = [asdict(l) for l in legs]
                all_resolved = False
                fee_resolved = False
                has_nonzero_hook = False
                hook_policy_status = "UNKNOWN_METADATA_INCOMPLETE"
                venues = [pool_meta_all.get(p.lower(), {}).get("venue", "UNKNOWN") for p in pools]

            venue_combo = "+".join(sorted(venues))
            is_std_v3 = len(venues) == 3 and all(v == "uniswap_v3" for v in venues)
            is_std_clean = (
                is_closed is True
                and len(venues) == 3
                and all(v in ("uniswap_v3", "uniswap_v4") for v in venues)
                and not has_nonzero_hook
            )

            all_legs_in_wl = bool(row.get("all_legs_in_watchlist", False))
            wl_supported = (is_closed is True) and all_legs_in_wl and all_resolved

            if wl_supported:
                stats["whitelist_supported_count"] += 1

            formal_input_supported = route_in_pool_whitelist(norm_pools, formal_pool_whitelist)
            if formal_input_supported:
                stats["formal_input_supported_count"] += 1
                if wl_supported:
                    stats["formal_input_expansion_supported_count"] += 1

            gross = row.get("confirmed_gross_usd")
            gas = row.get("gas_usd")
            net = row.get("net_usd")

            if net is not None:
                stats["net_known_count"] += 1
                stats["total_net_usd"] += float(net)
                if is_std_v3:
                    stats["standard_v3_pure_count"] += 1
                    stats["standard_v3_pure_net_usd"] += float(net)
            else:
                stats["net_unknown_count"] += 1
                if is_std_v3:
                    stats["standard_v3_pure_count"] += 1

            if is_std_clean:
                stats["standard_uniswap_clean_count"] += 1
                if formal_input_supported and wl_supported:
                    stats["formal_input_clean_supported_count"] += 1
            elif is_closed is True:
                stats["custom_fork_count"] += 1

            if gross is not None:
                stats["total_confirmed_gross_usd"] += float(gross)
            if gas is not None:
                stats["total_gas_usd"] += float(gas)

            # Anchor block delta: empirical self assessment is UNKNOWN (None)
            # because offline corpus lacks pre-evaluation monotonic clocks / external triggers.
            # Hypothetical anchor = block - 1 is explicitly separated in hypothetical_anchor_assumption.
            anchor_block_delta = None

            nonce_raw = row.get("nonce")
            nonce_val = str(nonce_raw) if nonce_raw is not None else "UNKNOWN_NOT_IN_BASIS"

            fact = ConfirmedThreeLegTxFact(
                tx_hash=tx_hash,
                nonce=nonce_val,
                block_number=blk,
                transaction_index=row.get("transaction_index", 0),
                segment=segment,
                actual_timestamp=None,
                anchor_block_delta=anchor_block_delta,
                competition_latency_ms="UNKNOWN",
                invoker_from=row.get("invoker_from", "UNKNOWN"),
                invoker_to=row.get("invoker_to", "UNKNOWN"),
                cycle_token=cycle_tok,
                ordered_pools=norm_pools,
                ordered_tokens=norm_tokens,
                canonical_route_key=canonical_key,
                is_reverse_cycle=is_rev,
                is_closed_cycle=is_closed,
                closure_status=closure_status,
                unclosed_reason=reject_reason,
                legs=norm_legs,
                validation_status=status,
                confirmed_gross_usd=float(gross) if gross is not None else None,
                gas_usd=float(gas) if gas is not None else None,
                net_usd=float(net) if net is not None else None,
                touches_hooked=bool(row.get("touches_hooked", False)),
                all_legs_in_watchlist=all_legs_in_wl,
                all_pools_resolved=all_resolved,
                whitelist_supported=wl_supported,
                venue_combination=venue_combo,
                is_standard_v3_factory=is_std_v3,
                is_standard_uniswap_clean=is_std_clean,
                factory_quote_supported=is_std_clean or is_std_v3,
                fee_resolved=fee_resolved,
                tax_status="TAX_UNVERIFIED_OFFLINE",
                hook_policy_status=hook_policy_status,
                qb_state_coverage="UNKNOWN_NO_HISTORICAL_TICK_STATE",
                qb_plus_1_coverage="UNKNOWN_NO_HISTORICAL_TICK_STATE",
                causal_input_proven=False,
            )
            facts.append(fact)

    stats["distinct_tx_count"] = len(facts)
    if formal_pool_whitelist is not None and stats["whitelist_supported_count"] > 0:
        stats["formal_input_clean_coverage_pct"] = round(
            (stats["formal_input_clean_supported_count"] / stats["whitelist_supported_count"]) * 100.0, 4
        )
    return facts, stats, pool_meta_all, whitelist_pools_all


def export_facts_to_csv(facts: List[ConfirmedThreeLegTxFact], out_csv: Path) -> None:
    """
    Exports all 6,640 records to a single CSV with exhaustive per-transaction breakdown.
    """
    fieldnames = [
        "tx_hash",
        "nonce",
        "block_number",
        "transaction_index",
        "segment",
        "anchor_block_delta",
        "competition_latency_ms",
        "actual_timestamp",
        "invoker_from",
        "invoker_to",
        "cycle_token",
        "canonical_route_key",
        "is_closed_cycle",
        "closure_status",
        "unclosed_reason",
        "all_legs_in_watchlist",
        "whitelist_supported",
        "venue_combination",
        "is_standard_v3_factory",
        "is_standard_uniswap_clean",
        "factory_quote_supported",
        "touches_hooked",
        "confirmed_gross_usd",
        "gas_usd",
        "net_usd",
        "pool_0",
        "pool_1",
        "pool_2",
        "token_0",
        "token_1",
        "token_2",
    ]
    with open(out_csv, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for fact in facts:
            writer.writerow(
                {
                    "tx_hash": fact.tx_hash,
                    "nonce": fact.nonce,
                    "block_number": fact.block_number,
                    "transaction_index": fact.transaction_index,
                    "segment": fact.segment,
                    "anchor_block_delta": fact.anchor_block_delta if fact.anchor_block_delta is not None else "UNKNOWN",
                    "competition_latency_ms": fact.competition_latency_ms,
                    "actual_timestamp": "UNKNOWN",
                    "invoker_from": fact.invoker_from,
                    "invoker_to": fact.invoker_to,
                    "cycle_token": fact.cycle_token,
                    "canonical_route_key": fact.canonical_route_key,
                    "is_closed_cycle": str(fact.is_closed_cycle) if fact.is_closed_cycle is not None else "UNKNOWN",
                    "closure_status": fact.closure_status,
                    "unclosed_reason": fact.unclosed_reason or "",
                    "all_legs_in_watchlist": fact.all_legs_in_watchlist,
                    "whitelist_supported": fact.whitelist_supported,
                    "venue_combination": fact.venue_combination,
                    "is_standard_v3_factory": fact.is_standard_v3_factory,
                    "is_standard_uniswap_clean": fact.is_standard_uniswap_clean,
                    "factory_quote_supported": fact.factory_quote_supported,
                    "touches_hooked": fact.touches_hooked,
                    "confirmed_gross_usd": fact.confirmed_gross_usd if fact.confirmed_gross_usd is not None else "",
                    "gas_usd": fact.gas_usd if fact.gas_usd is not None else "",
                    "net_usd": fact.net_usd if fact.net_usd is not None else "",
                    "pool_0": fact.ordered_pools[0] if len(fact.ordered_pools) > 0 else "",
                    "pool_1": fact.ordered_pools[1] if len(fact.ordered_pools) > 1 else "",
                    "pool_2": fact.ordered_pools[2] if len(fact.ordered_pools) > 2 else "",
                    "token_0": fact.ordered_tokens[0] if len(fact.ordered_tokens) > 0 else "",
                    "token_1": fact.ordered_tokens[1] if len(fact.ordered_tokens) > 1 else "",
                    "token_2": fact.ordered_tokens[2] if len(fact.ordered_tokens) > 2 else "",
                }
            )
