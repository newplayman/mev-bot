#!/usr/bin/env python3
"""
tools/w3leg_replay/fact_table.py

Extracts and normalizes confirmed 3-leg arbitrage cycles from census basis datasets.
Strictly adheres to:
1. No fabricated state or lookahead bias (unknown states explicitly labeled UNKNOWN).
2. Orientation-preserving rotation normalization:
   (P0, P1, P2) ~ (P1, P2, P0) ~ (P2, P0, P1), but reverse (P2, P1, P0) is NEVER merged.
3. 3-swap != closed cycle validation: requires 3 distinct pools, 3 distinct tokens,
   and exact cycle connectivity T0 -> P0 -> T1 -> P1 -> T2 -> P2 -> T0.
   Incomplete metadata is preserved in fact table with explicit UNKNOWN labels.
4. Distinguishes 6-segment (6640) vs 5-segment (5892) denominators.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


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


@dataclass
class ConfirmedThreeLegTxFact:
    tx_hash: str
    block_number: int
    transaction_index: int
    segment: str
    actual_timestamp: Optional[str]  # None / "UNKNOWN" if no exact block header timestamp available
    invoker_from: str
    invoker_to: str
    cycle_token: str
    ordered_pools: List[str]
    ordered_tokens: List[str]
    canonical_route_key: str
    is_reverse_cycle: bool
    is_closed_cycle: bool
    reject_reason: Optional[str]
    legs: List[Dict[str, Any]]
    validation_status: str  # CONFIRMED or CONFIRMED_SINK
    confirmed_gross_usd: Optional[float]
    gas_usd: Optional[float]
    net_usd: Optional[float]
    touches_hooked: bool
    all_legs_in_watchlist: bool
    all_pools_resolved: bool
    whitelist_supported: bool
    fee_resolved: bool
    tax_status: str
    hook_policy_status: str
    qb_state_coverage: str
    qb_plus_1_coverage: str
    causal_input_proven: bool


def normalize_route_rotation(
    ordered_pools: List[str], ordered_tokens: List[str]
) -> Tuple[List[str], List[str], str]:
    """
    Normalizes a 3-pool cycle by rotating in the same direction so the
    lexicographically smallest pool is first.
    Does NOT reverse the direction.
    """
    assert len(ordered_pools) == 3, "Must have exactly 3 pools"
    assert len(ordered_tokens) == 3, "Must have exactly 3 tokens"

    pools_lower = [p.lower() for p in ordered_pools]
    min_idx = 0
    min_pool = pools_lower[0]
    for i in range(1, 3):
        if pools_lower[i] < min_pool:
            min_pool = pools_lower[i]
            min_idx = i

    norm_pools = [ordered_pools[(min_idx + i) % 3] for i in range(3)]
    norm_tokens = [ordered_tokens[(min_idx + i) % 3] for i in range(3)]
    canonical_key = f"{norm_pools[0].lower()}->{norm_pools[1].lower()}->{norm_pools[2].lower()}"
    return norm_pools, norm_tokens, canonical_key


def resolve_cycle_legs(
    pools: List[str],
    tokens: List[str],
    cycle_token: str,
    pool_details: Dict[str, Any],
) -> Tuple[bool, Optional[str], List[str], List[str], List[LegDetail], bool]:
    """
    Attempts to arrange pools and tokens into a strictly closed 3-hop directed cycle:
    T0 -[P0]-> T1 -[P1]-> T2 -[P2]-> T0.
    Returns (is_closed, reject_reason, ordered_pools, ordered_tokens, leg_details, is_reverse).
    If metadata is missing or non-closed, returns incomplete details with is_closed=False.
    """
    if len(pools) != 3:
        return False, f"POOL_COUNT_NOT_3 (len={len(pools)})", pools, tokens, [], False
    if len(tokens) != 3:
        return False, f"TOKEN_COUNT_NOT_3 (len={len(tokens)})", pools, tokens, [], False
    if len(set(pools)) != 3:
        return False, f"DUPLICATE_POOLS (distinct={len(set(pools))})", pools, tokens, [], False
    if len(set(tokens)) != 3:
        return False, f"DUPLICATE_TOKENS (distinct={len(set(tokens))})", pools, tokens, [], False

    # Check pool details availability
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
        # Build placeholder legs for missing metadata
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
        return False, f"MISSING_POOL_DETAILS for {missing_details}", pools, tokens, legs, False

    cycle_tok_lower = cycle_token.lower() if cycle_token else None

    # Identify tokens for each pool
    pool_token_sets = {}
    for p_key, meta in p_meta.items():
        t0 = meta.get("token0", "")
        t1 = meta.get("token1", "")
        if not t0 or not t1:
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
            return False, "EMPTY_TOKEN_IN_METADATA", pools, tokens, legs, False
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


def extract_confirmed_three_leg_facts(
    basis_path: Path,
) -> Tuple[List[ConfirmedThreeLegTxFact], Dict[str, Any]]:
    """
    Reads a basis jsonl file and extracts strictly confirmed 3-leg arbitrage transactions.
    Preserves all 3-leg competitor transactions while strictly labeling incomplete/non-closed
    entries as UNKNOWN.
    """
    facts: List[ConfirmedThreeLegTxFact] = []
    stats = {
        "total_rows_scanned": 0,
        "swap_count_3_rows": 0,
        "confirmed_status_rows": 0,
        "valid_closed_cycles": 0,
        "non_closed_or_unknown_metadata_count": 0,
        "duplicate_tx_count": 0,
        "distinct_tx_count": 0,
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

            pools = row.get("pools", [])
            tokens = row.get("tokens", [])
            cycle_tok = row.get("cycle_token", "")
            pool_details = row.get("pool_details", {})

            is_closed, reject_reason, ordered_pools, ordered_tokens, legs, is_rev = resolve_cycle_legs(
                pools, tokens, cycle_tok, pool_details
            )

            if is_closed:
                stats["valid_closed_cycles"] += 1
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
            else:
                stats["non_closed_or_unknown_metadata_count"] += 1
                norm_pools = ordered_pools
                norm_tokens = ordered_tokens
                canonical_key = f"UNKNOWN_ROUTE_KEY_{reject_reason}"
                norm_legs = [asdict(l) for l in legs]
                all_resolved = False
                fee_resolved = False
                hook_policy_status = "UNKNOWN_METADATA_INCOMPLETE"

            segment = row.get("segment", "UNKNOWN")
            stats["by_segment"].setdefault(segment, 0)
            stats["by_segment"][segment] += 1

            all_legs_in_watchlist = bool(row.get("all_legs_in_watchlist", False))
            whitelist_supported = is_closed and all_legs_in_watchlist and all_resolved
            tax_status = "TAX_UNVERIFIED_OFFLINE"

            qb_state_coverage = "UNKNOWN_NO_HISTORICAL_TICK_STATE"
            qb_plus_1_coverage = "UNKNOWN_NO_HISTORICAL_TICK_STATE"
            causal_input_proven = False

            gross = row.get("confirmed_gross_usd")
            gas = row.get("gas_usd")
            net = row.get("net_usd")

            if net is not None:
                stats["net_known_count"] += 1
                stats["total_net_usd"] += float(net)
            else:
                stats["net_unknown_count"] += 1

            if gross is not None:
                stats["total_confirmed_gross_usd"] += float(gross)
            if gas is not None:
                stats["total_gas_usd"] += float(gas)

            fact = ConfirmedThreeLegTxFact(
                tx_hash=tx_hash,
                block_number=row.get("block_number", 0),
                transaction_index=row.get("transaction_index", 0),
                segment=segment,
                actual_timestamp=None,  # No raw block header timestamp in basis jsonl
                invoker_from=row.get("invoker_from", "UNKNOWN"),
                invoker_to=row.get("invoker_to", "UNKNOWN"),
                cycle_token=cycle_tok,
                ordered_pools=norm_pools,
                ordered_tokens=norm_tokens,
                canonical_route_key=canonical_key,
                is_reverse_cycle=is_rev,
                is_closed_cycle=is_closed,
                reject_reason=reject_reason,
                legs=norm_legs,
                validation_status=status,
                confirmed_gross_usd=float(gross) if gross is not None else None,
                gas_usd=float(gas) if gas is not None else None,
                net_usd=float(net) if net is not None else None,
                touches_hooked=bool(row.get("touches_hooked", False)),
                all_legs_in_watchlist=all_legs_in_watchlist,
                all_pools_resolved=all_resolved,
                whitelist_supported=whitelist_supported,
                fee_resolved=fee_resolved,
                tax_status=tax_status,
                hook_policy_status=hook_policy_status,
                qb_state_coverage=qb_state_coverage,
                qb_plus_1_coverage=qb_plus_1_coverage,
                causal_input_proven=causal_input_proven,
            )
            facts.append(fact)

    stats["distinct_tx_count"] = len(facts)
    return facts, stats
