#!/usr/bin/env python3
"""
BSC Block Census Deepdive Analysis (Fully Offline).
Analyzes census outputs (raw/*.jsonl.gz, arbs.jsonl, token_meta.json) to evaluate:
Q1: Explicit bribe transactions (builder payment patterns and capture intensity).
Q2: ARB venue composition, path distributions, V4/Infinity CL adoption & poolId coverage.
Q3: Non-closed-loop positive gain transactions (external solver / router token profiling).

Strict Anti-Fabrication Guarantees:
- Zero network requests (no RPC, no HTTP calls).
- All conclusions synthesized dynamically from variable evaluations.
- Explicit DEGENERATE flagging on sample starvation (n < 30) or zero denominators.
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import os
import sys
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

# Import unified event catalog and census helpers
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.bsc_block_census import (
    ADDR_WBNB,
    SWAP_TOPIC_SET,
    TOPIC_DEPOSIT,
    TOPIC_TRANSFER,
    TOPIC_WITHDRAWAL,
    _clean_address,
    _to_int,
    calculate_quantiles,
    is_system_transaction,
    read_raw_blocks_gz,
)
from tools.bsc_event_topics import EVENT_BY_TOPIC, parse_event_log


def compute_quantiles_with_degenerate(
    data: List[float], min_samples: int = 30
) -> Dict[str, Any]:
    """
    Computes distribution quantiles and flags DEGENERATE if sample count < min_samples.
    """
    if not data:
        return {
            "p10": None,
            "p50": None,
            "p90": None,
            "max": None,
            "sum": 0.0,
            "count": 0,
            "status": "DEGENERATE",
            "degenerate_reason": "样本为空 (n=0)",
        }

    res = calculate_quantiles(data)
    if res["count"] < min_samples:
        res["status"] = "DEGENERATE"
        res["degenerate_reason"] = f"样本量 n={res['count']} < {min_samples}"
    return res


def extract_swap_venue(log: Dict[str, Any]) -> Optional[str]:
    """Maps a Swap log to its canonical venue name based on topic0."""
    topics = log.get("topics", [])
    if not topics:
        return None
    t0 = str(topics[0]).lower()
    entry = EVENT_BY_TOPIC.get(t0)
    if not entry or "swap" not in entry.name.lower():
        return None

    # Canonical venue names per catalog
    if entry.name == "PancakeV2_Swap":
        return "V2"
    elif entry.name == "UniswapV3_Swap":
        return "UniswapV3"
    elif entry.name == "PancakeV3_Swap":
        return "PancakeV3"
    elif entry.name == "PancakeV4_Swap":
        return "V4"
    elif entry.name == "PancakeInfinity_CL_Swap":
        return "Infinity_CL"
    return None


def get_block_candidate_builder_set(transactions: List[Dict[str, Any]]) -> Set[str]:
    """
    Extracts the from/to addresses of the last non-system transaction in the block.
    """
    last_non_sys: Optional[Dict[str, Any]] = None
    for tx in reversed(transactions):
        if not is_system_transaction(tx):
            last_non_sys = tx
            break

    b_set: Set[str] = set()
    if last_non_sys:
        f = _clean_address(last_non_sys.get("from"))
        t = _clean_address(last_non_sys.get("to"))
        if f:
            b_set.add(f)
        if t:
            b_set.add(t)
    return b_set


def inspect_explicit_bribes_for_arb(
    arb: Dict[str, Any],
    block: Dict[str, Any],
    receipts: List[Dict[str, Any]],
    block_builder_set: Set[str],
    bnb_usd_price: Optional[float],
) -> List[Dict[str, Any]]:
    """
    Checks transactions at index i+1 and i+2 in the same block for explicit bribe criteria:
    - from == arb.tx_from OR to/from in block_builder_set
    - AND (value > 0 OR transfer to block_builder_set)
    """
    idx = arb["tx_index"]
    arb_from = _clean_address(arb.get("tx_from"))
    txs = block.get("transactions", [])
    bribes: List[Dict[str, Any]] = []

    for next_i in [idx + 1, idx + 2]:
        if next_i >= len(txs):
            continue
        cand_tx = txs[next_i]
        cand_receipt = receipts[next_i] if next_i < len(receipts) else {}

        cand_from = _clean_address(cand_tx.get("from"))
        cand_to = _clean_address(cand_tx.get("to"))
        cand_val_wei = _to_int(cand_tx.get("value", 0))

        # Check address association
        addr_match = (
            (cand_from == arb_from)
            or (cand_from in block_builder_set)
            or (cand_to in block_builder_set)
        )
        if not addr_match:
            continue

        # Check transfer of value or transfer to builder set
        has_erc20_transfer_to_builder = False
        if cand_receipt:
            for l in cand_receipt.get("logs", []):
                tops = l.get("topics", [])
                if tops and str(tops[0]).lower() == TOPIC_TRANSFER.lower() and len(tops) >= 3:
                    recip = _clean_address(tops[2])
                    if recip and recip in block_builder_set:
                        has_erc20_transfer_to_builder = True
                        break

        transfer_match = (cand_val_wei > 0) or (cand_to in block_builder_set) or has_erc20_transfer_to_builder
        if not transfer_match:
            continue

        # Record candidate bribe
        val_bnb = cand_val_wei / 1e18
        val_usd = round(val_bnb * bnb_usd_price, 6) if bnb_usd_price is not None else None

        bribes.append({
            "tx_hash": cand_tx.get("hash"),
            "tx_index": next_i,
            "tx_from": cand_from,
            "tx_to": cand_to,
            "value_wei": cand_val_wei,
            "value_bnb": val_bnb,
            "value_usd": val_usd,
            "has_erc20_transfer_to_builder": has_erc20_transfer_to_builder,
            "is_to_builder_set": bool(cand_to in block_builder_set),
            "is_from_arb_sender": bool(cand_from == arb_from),
        })

    return bribes


def analyze_q1_explicit_bribes(
    arbs: List[Dict[str, Any]],
    blocks_data: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Executes Question 1 deepdive analysis.
    """
    # Index blocks and prices
    blocks_by_num: Dict[int, Dict[str, Any]] = {}
    price_by_num: Dict[int, Optional[float]] = {}
    block_builders: Dict[int, Set[str]] = {}
    window_candidate_builders: Set[str] = set()

    for item in blocks_data:
        blk = item.get("block", {})
        num_raw = blk.get("number")
        b_num = int(num_raw, 16) if isinstance(num_raw, str) else int(num_raw or 0)
        blocks_by_num[b_num] = item
        price_by_num[b_num] = item.get("bnb_usd_price")

        b_set = get_block_candidate_builder_set(blk.get("transactions", []))
        block_builders[b_num] = b_set
        window_candidate_builders.update(b_set)

    # Analyze ARBs
    arbs_with_bribe: List[Dict[str, Any]] = []
    bribe_usd_list: List[float] = []
    priced_arb_ratios: List[float] = []

    for arb in arbs:
        b_num = arb.get("block_number")
        b_item = blocks_by_num.get(b_num)
        if not b_item:
            continue
        blk = b_item.get("block", {})
        receipts = b_item.get("receipts", [])
        b_set = block_builders.get(b_num, set())
        bnb_price = price_by_num.get(b_num)

        bribes = inspect_explicit_bribes_for_arb(arb, blk, receipts, b_set, bnb_price)
        arb_copy = dict(arb)
        arb_copy["explicit_bribes"] = bribes

        total_bribe_usd = sum(b["value_usd"] for b in bribes if b["value_usd"] is not None)
        total_bribe_bnb = sum(b["value_bnb"] for b in bribes)

        if bribes:
            arbs_with_bribe.append(arb_copy)
            bribe_usd_list.append(total_bribe_usd)

        # For PRICED_ARB, evaluate (gas_cost_usd + explicit_bribe_usd) / gross_profit_usd
        if arb.get("arb_subclass") == "PRICED_ARB":
            gp = arb.get("gross_profit_usd")
            gc = arb.get("gas_cost_usd")
            if gp is not None and gp > 0 and gc is not None:
                ratio = (gc + total_bribe_usd) / gp
                priced_arb_ratios.append(round(ratio, 6))

    total_arbs_count = len(arbs)
    bribe_arbs_count = len(arbs_with_bribe)
    bribe_arb_share_pct = (
        round((bribe_arbs_count / total_arbs_count) * 100.0, 4)
        if total_arbs_count > 0
        else 0.0
    )

    bribe_usd_quantiles = compute_quantiles_with_degenerate(bribe_usd_list, min_samples=30)
    priced_ratio_quantiles = compute_quantiles_with_degenerate(priced_arb_ratios, min_samples=30)

    # Window-wide transactions to candidate builder set with value > 0
    builder_incoming_txs: List[Dict[str, Any]] = []
    builder_val_bnb_list: List[float] = []
    builder_val_usd_list: List[float] = []
    builder_from_set: Set[str] = set()

    for item in blocks_data:
        blk = item.get("block", {})
        num_raw = blk.get("number")
        b_num = int(num_raw, 16) if isinstance(num_raw, str) else int(num_raw or 0)
        bnb_price = price_by_num.get(b_num)

        for tx in blk.get("transactions", []):
            to_a = _clean_address(tx.get("to"))
            val_wei = _to_int(tx.get("value", 0))
            if to_a and to_a in window_candidate_builders and val_wei > 0:
                from_a = _clean_address(tx.get("from"))
                if from_a:
                    builder_from_set.add(from_a)
                val_bnb = val_wei / 1e18
                val_usd = round(val_bnb * bnb_price, 6) if bnb_price is not None else None

                builder_incoming_txs.append({
                    "tx_hash": tx.get("hash"),
                    "block_number": b_num,
                    "tx_from": from_a,
                    "tx_to": to_a,
                    "value_wei": val_wei,
                    "value_bnb": val_bnb,
                    "value_usd": val_usd,
                })
                builder_val_bnb_list.append(val_bnb)
                if val_usd is not None:
                    builder_val_usd_list.append(val_usd)

    builder_val_bnb_quantiles = compute_quantiles_with_degenerate(builder_val_bnb_list, min_samples=30)
    builder_val_usd_quantiles = compute_quantiles_with_degenerate(builder_val_usd_list, min_samples=30)

    return {
        "candidate_builders_count": len(window_candidate_builders),
        "candidate_builders": sorted(list(window_candidate_builders)),
        "total_arbs_count": total_arbs_count,
        "arbs_with_explicit_bribe_count": bribe_arbs_count,
        "arbs_with_explicit_bribe_pct": bribe_arb_share_pct,
        "bribe_usd_distribution": bribe_usd_quantiles,
        "priced_arb_bribe_ratio_distribution": priced_ratio_quantiles,
        "window_builder_incoming_value_txs": {
            "tx_count": len(builder_incoming_txs),
            "distinct_from_count": len(builder_from_set),
            "value_bnb_distribution": builder_val_bnb_quantiles,
            "value_usd_distribution": builder_val_usd_quantiles,
        },
        "sample_arbs_with_bribes": [
            {
                "tx_hash": a.get("tx_hash"),
                "block_number": a.get("block_number"),
                "tx_index": a.get("tx_index"),
                "arb_subclass": a.get("arb_subclass"),
                "bribes": a.get("explicit_bribes"),
            }
            for a in arbs_with_bribe[:10]
        ],
    }


def analyze_q2_venues_and_paths(
    arbs: List[Dict[str, Any]],
    blocks_data: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Executes Question 2 deepdive analysis.
    """
    blocks_by_num: Dict[int, Dict[str, Any]] = {}
    for item in blocks_data:
        blk = item.get("block", {})
        num_raw = blk.get("number")
        b_num = int(num_raw, 16) if isinstance(num_raw, str) else int(num_raw or 0)
        blocks_by_num[b_num] = item

    # 1. Parse ARB paths and legs
    arb_paths: List[str] = []
    arb_venues_per_tx: List[Set[str]] = []
    arbs_with_v4_or_cl: List[Dict[str, Any]] = []
    arb_v4_cl_pool_ids: Set[str] = set()
    arb_venue_swap_counts: Counter[str] = Counter()

    for arb in arbs:
        b_num = arb.get("block_number")
        b_item = blocks_by_num.get(b_num)
        if not b_item:
            continue
        receipts = b_item.get("receipts", [])
        idx = arb.get("tx_index", 0)
        r = receipts[idx] if idx < len(receipts) else {}

        venues_in_order: List[str] = []
        for l in r.get("logs", []):
            v = extract_swap_venue(l)
            if v:
                venues_in_order.append(v)
                arb_venue_swap_counts[v] += 1
                if v in ("V4", "Infinity_CL"):
                    parsed = parse_event_log(l)
                    if parsed and parsed.get("pool_id"):
                        arb_v4_cl_pool_ids.add(parsed["pool_id"].lower())

        path_str = "->".join(venues_in_order) if venues_in_order else "NO_SWAPS"
        arb_paths.append(path_str)
        distinct_venues = set(venues_in_order)
        arb_venues_per_tx.append(distinct_venues)

        has_v4_or_cl = bool(distinct_venues.intersection({"V4", "Infinity_CL"}))
        if has_v4_or_cl:
            arbs_with_v4_or_cl.append(arb)

    total_arbs = len(arbs)
    top20_paths_tuples = Counter(arb_paths).most_common(20)
    top20_paths = [
        {
            "path": p,
            "count": c,
            "pct": round((c / total_arbs) * 100.0, 4) if total_arbs > 0 else 0.0,
        }
        for p, c in top20_paths_tuples
    ]

    # Venue incidence across ARB transactions
    all_known_venues = ["V2", "UniswapV3", "PancakeV3", "V4", "Infinity_CL"]
    venue_arb_incidence: Dict[str, Dict[str, Any]] = {}
    for v in all_known_venues:
        inc_count = sum(1 for v_set in arb_venues_per_tx if v in v_set)
        inc_pct = round((inc_count / total_arbs) * 100.0, 4) if total_arbs > 0 else 0.0
        venue_arb_incidence[v] = {
            "arb_count": inc_count,
            "arb_pct": inc_pct,
        }

    # V4 or Infinity_CL summary
    v4_or_cl_count = len(arbs_with_v4_or_cl)
    v4_or_cl_pct = round((v4_or_cl_count / total_arbs) * 100.0, 4) if total_arbs > 0 else 0.0
    v4_or_cl_priced_net_profit_sum = round(
        sum(
            a.get("net_profit_usd", 0.0) or 0.0
            for a in arbs_with_v4_or_cl
            if a.get("arb_subclass") == "PRICED_ARB" and a.get("net_profit_usd") is not None
        ),
        6,
    )

    # 2. Window-wide stats for all status == 1 txs
    all_status1_venue_counts: Counter[str] = Counter()
    window_v4_cl_pool_ids: Set[str] = set()

    for item in blocks_data:
        receipts = item.get("receipts", [])
        for r in receipts:
            status = _to_int(r.get("status", 0))
            if status != 1:
                continue
            for l in r.get("logs", []):
                v = extract_swap_venue(l)
                if v:
                    all_status1_venue_counts[v] += 1
                    if v in ("V4", "Infinity_CL"):
                        parsed = parse_event_log(l)
                        if parsed and parsed.get("pool_id"):
                            window_v4_cl_pool_ids.add(parsed["pool_id"].lower())

    total_window_swaps = sum(all_status1_venue_counts.values())
    total_arb_swaps = sum(arb_venue_swap_counts.values())

    venue_representation_comparison: Dict[str, Dict[str, Any]] = {}
    for v in all_known_venues:
        all_cnt = all_status1_venue_counts.get(v, 0)
        arb_cnt = arb_venue_swap_counts.get(v, 0)

        all_share_pct = (
            round((all_cnt / total_window_swaps) * 100.0, 4)
            if total_window_swaps > 0
            else 0.0
        )
        arb_share_pct = (
            round((arb_cnt / total_arb_swaps) * 100.0, 4)
            if total_arb_swaps > 0
            else 0.0
        )

        lift_factor = (
            round(arb_share_pct / all_share_pct, 4)
            if all_share_pct > 0
            else None
        )

        venue_representation_comparison[v] = {
            "window_swaps_count": all_cnt,
            "window_swaps_share_pct": all_share_pct,
            "arb_swaps_count": arb_cnt,
            "arb_swaps_share_pct": arb_share_pct,
            "arb_tx_incidence_pct": venue_arb_incidence[v]["arb_pct"],
            "representation_lift_factor": lift_factor,
        }

    # Pool ID coverage for V4 & Infinity CL
    total_window_pool_ids = len(window_v4_cl_pool_ids)
    touched_pool_ids = len(arb_v4_cl_pool_ids)
    pool_id_coverage_pct = (
        round((touched_pool_ids / total_window_pool_ids) * 100.0, 4)
        if total_window_pool_ids > 0
        else 0.0
    )

    return {
        "total_arbs_count": total_arbs,
        "top20_paths": top20_paths,
        "venue_arb_incidence": venue_arb_incidence,
        "v4_or_infinity_cl_summary": {
            "arb_count": v4_or_cl_count,
            "arb_pct": v4_or_cl_pct,
            "priced_arb_net_profit_sum_usd": v4_or_cl_priced_net_profit_sum,
        },
        "venue_swap_comparison": {
            "total_window_swaps": total_window_swaps,
            "total_arb_swaps": total_arb_swaps,
            "venues": venue_representation_comparison,
        },
        "v4_infinity_cl_pool_id_coverage": {
            "window_distinct_pool_ids_count": total_window_pool_ids,
            "arb_touched_pool_ids_count": touched_pool_ids,
            "coverage_pct": pool_id_coverage_pct,
            "touched_pool_ids": sorted(list(arb_v4_cl_pool_ids)),
        },
    }


def analyze_q3_non_closed_loop_profiles(
    blocks_data: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Executes Question 3 deepdive analysis:
    Identifies transactions satisfying:
    - receipt.status == 1
    - swap_count >= 2 from >= 2 distinct pools
    - tx.value == 0
    - tx.from has no negative token delta (no net outflow)
    - tx.to has all token deltas >= 0 and at least one > 0
    - tx.to fails closed-loop requirement (EXCLUDED_NOT_CLOSED_LOOP)
    Aggregates:
    - Top 20 tx.to entities (tx_count, distinct tx.from count, top 3 tokens received)
    - Distinct third-party paying addresses.
    """
    non_closed_txs: List[Dict[str, Any]] = []
    third_party_payers_set: Set[str] = set()

    for item in blocks_data:
        blk = item.get("block", {})
        txs = blk.get("transactions", [])
        receipts = item.get("receipts", [])

        for tx, r in zip(txs, receipts):
            status = _to_int(r.get("status", 0))
            if status != 1:
                continue

            logs = r.get("logs", [])
            swap_pools: Set[str] = set()
            swap_count = 0
            for l in logs:
                tops = l.get("topics", [])
                if tops and str(tops[0]).lower() in SWAP_TOPIC_SET:
                    swap_count += 1
                    pa = _clean_address(l.get("address"))
                    if pa:
                        swap_pools.add(pa)

            if swap_count < 2 or len(swap_pools) < 2:
                continue

            if _to_int(tx.get("value", 0)) > 0:
                continue

            tx_to = _clean_address(tx.get("to"))
            tx_from = _clean_address(tx.get("from"))
            if not tx_to or not tx_from:
                continue

            # Track deltas per entity
            entity_deltas: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
            entity_inflows: Dict[str, Set[str]] = defaultdict(set)
            entity_outflows: Dict[str, Set[str]] = defaultdict(set)

            for l in logs:
                tops = l.get("topics", [])
                if not tops:
                    continue
                t0 = str(tops[0]).lower()
                token = _clean_address(l.get("address"))
                data_hex = l.get("data", "")
                if isinstance(data_hex, str) and data_hex.startswith(("0x", "0X")):
                    data_hex = data_hex[2:]
                val = (
                    int(data_hex[:64], 16)
                    if len(data_hex) >= 64
                    else (int(data_hex, 16) if data_hex else 0)
                )

                if t0 == TOPIC_TRANSFER.lower() and len(tops) >= 3 and token:
                    fa = _clean_address(tops[1])
                    ta = _clean_address(tops[2])
                    if fa:
                        entity_deltas[fa][token] -= val
                        if val > 0:
                            entity_outflows[fa].add(token)
                    if ta:
                        entity_deltas[ta][token] += val
                        if val > 0:
                            entity_inflows[ta].add(token)
                elif t0 == TOPIC_DEPOSIT.lower() and len(tops) >= 2 and token == ADDR_WBNB:
                    dst = _clean_address(tops[1])
                    if dst:
                        entity_deltas[dst][ADDR_WBNB] += val
                        if val > 0:
                            entity_inflows[dst].add(ADDR_WBNB)
                elif t0 == TOPIC_WITHDRAWAL.lower() and len(tops) >= 2 and token == ADDR_WBNB:
                    src = _clean_address(tops[1])
                    if src:
                        entity_deltas[src][ADDR_WBNB] -= val
                        if val > 0:
                            entity_outflows[src].add(ADDR_WBNB)

            # Check tx_from has no net outflow
            from_deltas = entity_deltas.get(tx_from, {})
            from_has_outflow = any(v < 0 for v in from_deltas.values())
            if from_has_outflow:
                continue

            # Check tx_to has all deltas >= 0 and at least one > 0
            to_deltas = entity_deltas.get(tx_to, {})
            to_has_negative = any(v < 0 for v in to_deltas.values())
            to_has_positive = any(v > 0 for v in to_deltas.values())
            if to_has_negative or not to_has_positive:
                continue

            # Check closed loop for tx_to
            in_tokens = entity_inflows.get(tx_to, set())
            out_tokens = entity_outflows.get(tx_to, set())
            is_closed = any(
                amt > 0 and (t in in_tokens) and (t in out_tokens)
                for t, amt in to_deltas.items()
            )
            if is_closed:
                continue

            # Find third-party payers in this transaction
            tx_third_party_payers: Set[str] = set()
            for l in logs:
                tops = l.get("topics", [])
                if tops and str(tops[0]).lower() == TOPIC_TRANSFER.lower() and len(tops) >= 3:
                    fa = _clean_address(tops[1])
                    ta = _clean_address(tops[2])
                    data_hex = l.get("data", "")
                    if isinstance(data_hex, str) and data_hex.startswith(("0x", "0X")):
                        data_hex = data_hex[2:]
                    val = (
                        int(data_hex[:64], 16)
                        if len(data_hex) >= 64
                        else (int(data_hex, 16) if data_hex else 0)
                    )
                    if fa and ta and val > 0:
                        if fa != tx_from and fa != tx_to and ta in swap_pools:
                            tx_third_party_payers.add(fa)
                            third_party_payers_set.add(fa)

            positive_tokens = [t for t, amt in to_deltas.items() if amt > 0]

            non_closed_txs.append({
                "tx_hash": tx.get("hash"),
                "block_number": int(blk.get("number", 0), 16) if isinstance(blk.get("number"), str) else blk.get("number"),
                "tx_to": tx_to,
                "tx_from": tx_from,
                "positive_tokens": positive_tokens,
                "to_deltas": dict(to_deltas),
                "third_party_payers": sorted(list(tx_third_party_payers)),
            })

    # Group by tx_to
    to_groups: Dict[str, Dict[str, Any]] = defaultdict(lambda: {
        "tx_count": 0,
        "tx_froms": set(),
        "positive_token_counts": Counter(),
    })

    for item in non_closed_txs:
        t_to = item["tx_to"]
        to_groups[t_to]["tx_count"] += 1
        to_groups[t_to]["tx_froms"].add(item["tx_from"])
        for tok in item["positive_tokens"]:
            to_groups[t_to]["positive_token_counts"][tok] += 1

    sorted_entities = sorted(
        to_groups.items(),
        key=lambda kv: kv[1]["tx_count"],
        reverse=True,
    )

    top20_entities = []
    for t_to, info in sorted_entities[:20]:
        top3_tokens = [tok for tok, _ in info["positive_token_counts"].most_common(3)]
        top20_entities.append({
            "tx_to": t_to,
            "tx_count": info["tx_count"],
            "distinct_tx_from_count": len(info["tx_froms"]),
            "top3_tokens_received": top3_tokens,
        })

    return {
        "total_non_closed_loop_positive_gain_txs": len(non_closed_txs),
        "distinct_tx_to_count": len(to_groups),
        "distinct_third_party_payers_count": len(third_party_payers_set),
        "third_party_payers": sorted(list(third_party_payers_set)),
        "top20_entities": top20_entities,
        "sample_transactions": [
            {
                "tx_hash": t["tx_hash"],
                "block_number": t["block_number"],
                "tx_to": t["tx_to"],
                "tx_from": t["tx_from"],
                "positive_tokens": t["positive_tokens"],
                "third_party_payers": t["third_party_payers"],
            }
            for t in non_closed_txs[:10]
        ],
    }


def render_markdown_report(report_data: Dict[str, Any]) -> str:
    """
    Renders deepdive report in GitHub Flavored Markdown adhering to:
    - Pure numeric statements.
    - Conclusions dynamically assembled from variables.
    - Explicit DEGENERATE flagging.
    - Zero hand-waved adjectives.
    """
    q1 = report_data["q1_explicit_bribes"]
    q2 = report_data["q2_venues_and_paths"]
    q3 = report_data["q3_non_closed_loop"]

    # Assemble dynamic conclusion sentences for Q1
    q1_bribe_pct = q1["arbs_with_explicit_bribe_pct"]
    q1_bribe_count = q1["arbs_with_explicit_bribe_count"]
    q1_total_arbs = q1["total_arbs_count"]
    q1_priced_status = q1["priced_arb_bribe_ratio_distribution"]["status"]

    if q1_total_arbs == 0:
        q1_summary = "无法统计 ARB 显式贿赂占比，原因是 ARB 样本总数为 0。"
    elif q1_bribe_count == 0:
        q1_summary = f"在观测窗口的 {q1_total_arbs} 笔合格 ARB 中，未检测到满足显式贿赂特征的后续交易（占比为 0.00%）。"
    else:
        q1_summary = (
            f"在观测窗口的 {q1_total_arbs} 笔合格 ARB 中，共检测到 {q1_bribe_count} 笔 ARB 后紧随显式贿赂候选交易，"
            f"占比为 {q1_bribe_pct:.2f}%。"
        )

    if q1_priced_status == "DEGENERATE":
        q1_priced_summary = (
            f"PRICED_ARB 的总贿赂比率统计状态为 DEGENERATE（{q1['priced_arb_bribe_ratio_distribution'].get('degenerate_reason', '样本不足')}），"
            f"样本量 n={q1['priced_arb_bribe_ratio_distribution']['count']} 未达到有效检验门槛（n=30），该指标不可作为普遍分布推断。"
        )
    else:
        q1_priced_summary = (
            f"PRICED_ARB 的总贿赂比率中位数 p50 为 {q1['priced_arb_bribe_ratio_distribution']['p50']}，"
            f"p10 为 {q1['priced_arb_bribe_ratio_distribution']['p10']}，p90 为 {q1['priced_arb_bribe_ratio_distribution']['p90']}。"
        )

    # Q2 dynamic summary
    q2_v4_cl_pct = q2["v4_or_infinity_cl_summary"]["arb_pct"]
    q2_v4_cl_count = q2["v4_or_infinity_cl_summary"]["arb_count"]
    q2_v4_cl_profit = q2["v4_or_infinity_cl_summary"]["priced_arb_net_profit_sum_usd"]
    q2_pool_cov_pct = q2["v4_infinity_cl_pool_id_coverage"]["coverage_pct"]
    q2_touched_pools = q2["v4_infinity_cl_pool_id_coverage"]["arb_touched_pool_ids_count"]
    q2_total_pools = q2["v4_infinity_cl_pool_id_coverage"]["window_distinct_pool_ids_count"]

    q2_summary = (
        f"在 {q2['total_arbs_count']} 笔合格 ARB 中，包含 V4 或 Infinity CL 腿的 ARB 共 {q2_v4_cl_count} 笔（占比 {q2_v4_cl_pct:.2f}%），"
        f"对应 PRICED 净利合计为 {q2_v4_cl_profit:.6f} USD。"
        f"全窗口 V4/Infinity CL 涉及不同 poolId 共有 {q2_total_pools} 个，其中被 ARB 触及的为 {q2_touched_pools} 个（覆盖率 {q2_pool_cov_pct:.2f}%）。"
    )

    # Q3 dynamic summary
    q3_tx_count = q3["total_non_closed_loop_positive_gain_txs"]
    q3_entity_count = q3["distinct_tx_to_count"]
    q3_payer_count = q3["distinct_third_party_payers_count"]

    q3_summary = (
        f"共筛选出 {q3_tx_count} 笔非闭环正收益交易，涵盖 {q3_entity_count} 个独立 tx.to 主体，"
        f"涉及 {q3_payer_count} 个独立的第三方付款地址（向池子提供代币输入但非 tx.from/tx.to）。"
    )

    lines: List[str] = [
        "# BSC Block Census Deepdive Analysis Report",
        "",
        f"- 生成时间: `{datetime.now(timezone.utc).isoformat()}`",
        f"- 分析模式: `完全离线分析 (Zero Network Requests)`",
        "",
        "---",
        "",
        "## Q1: 显式贿赂交易分析 (Explicit Bribe & Builder Payment)",
        "",
        f"> {q1_summary}",
        f"> {q1_priced_summary}",
        "",
        "### 1.1 ARB 显式贿赂指标",
        "",
        "| 指标项 | 数值 | 状态 / 说明 |",
        "| :--- | :--- | :--- |",
        f"| 合格 ARB 总数 | `{q1['total_arbs_count']}` | 基础分析样本 |",
        f"| 有显式贿赂候选的 ARB 数 | `{q1['arbs_with_explicit_bribe_count']}` | i+1/i+2 紧随满足支付特征 |",
        f"| 显式贿赂 ARB 占比 | `{q1['arbs_with_explicit_bribe_pct']:.4f}%` | 频次占比 |",
        f"| 贿赂 USD 分布 (p10/p50/p90) | `{q1['bribe_usd_distribution']['p10']} / {q1['bribe_usd_distribution']['p50']} / {q1['bribe_usd_distribution']['p90']}` | USD 统计状态: `{q1['bribe_usd_distribution']['status']}` |",
        f"| 贿赂 USD 合计 | `{q1['bribe_usd_distribution']['sum']}` | USD |",
        f"| PRICED_ARB (Gas+贿赂)/毛利 (p10/p50/p90) | `{q1['priced_arb_bribe_ratio_distribution']['p10']} / {q1['priced_arb_bribe_ratio_distribution']['p50']} / {q1['priced_arb_bribe_ratio_distribution']['p90']}` | 状态: `{q1['priced_arb_bribe_ratio_distribution']['status']}` |",
        "",
        "### 1.2 窗口候选 Builder 集合收款交易统计",
        "",
        f"- 候选 Builder 地址去重数: `{q1['candidate_builders_count']}`",
        f"- 向候选 Builder 发起 value>0 转账的交易总笔数: `{q1['window_builder_incoming_value_txs']['tx_count']}`",
        f"- 发送方 from 去重数: `{q1['window_builder_incoming_value_txs']['distinct_from_count']}`",
        f"- value (BNB) 分布: p10=`{q1['window_builder_incoming_value_txs']['value_bnb_distribution']['p10']}`, p50=`{q1['window_builder_incoming_value_txs']['value_bnb_distribution']['p50']}`, p90=`{q1['window_builder_incoming_value_txs']['value_bnb_distribution']['p90']}`, max=`{q1['window_builder_incoming_value_txs']['value_bnb_distribution']['max']}`, sum=`{q1['window_builder_incoming_value_txs']['value_bnb_distribution']['sum']}` (状态: `{q1['window_builder_incoming_value_txs']['value_bnb_distribution']['status']}`)",
        f"- value (USD) 分布: p10=`{q1['window_builder_incoming_value_txs']['value_usd_distribution']['p10']}`, p50=`{q1['window_builder_incoming_value_txs']['value_usd_distribution']['p50']}`, p90=`{q1['window_builder_incoming_value_txs']['value_usd_distribution']['p90']}`, max=`{q1['window_builder_incoming_value_txs']['value_usd_distribution']['max']}`, sum=`{q1['window_builder_incoming_value_txs']['value_usd_distribution']['sum']}` (状态: `{q1['window_builder_incoming_value_txs']['value_usd_distribution']['status']}`)",
        "",
        "---",
        "",
        "## Q2: ARB 的 Venue 构成与路径分析",
        "",
        f"> {q2_summary}",
        "",
        "### 2.1 Venue 路径频次 Top 20",
        "",
        "| 排名 | Venue 路径 | 频次 | 占比 (%) |",
        "| :--- | :--- | :--- | :--- |",
    ]

    for idx, p_info in enumerate(q2["top20_paths"], start=1):
        lines.append(f"| {idx} | `{p_info['path']}` | `{p_info['count']}` | `{p_info['pct']:.2f}%` |")

    lines.extend([
        "",
        "### 2.2 Venue 在全部 Swap vs ARB Swap 中的占比与倾斜度 (Lift Factor)",
        "",
        "| Venue | 全窗口 Swap 日志数 | 全窗口占比 (%) | ARB Swap 日志数 | ARB 内占比 (%) | ARB 交易触及率 (%) | 倾斜倍数 (ARB/全网) |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ])

    v_comp = q2["venue_swap_comparison"]["venues"]
    for v_name in ["V2", "UniswapV3", "PancakeV3", "V4", "Infinity_CL"]:
        info = v_comp[v_name]
        lift_str = f"`{info['representation_lift_factor']:.2f}x`" if info["representation_lift_factor"] is not None else "N/A"
        lines.append(
            f"| `{v_name}` | `{info['window_swaps_count']}` | `{info['window_swaps_share_pct']:.2f}%` | "
            f"`{info['arb_swaps_count']}` | `{info['arb_swaps_share_pct']:.2f}%` | "
            f"`{info['arb_tx_incidence_pct']:.2f}%` | {lift_str} |"
        )

    lines.extend([
        "",
        "### 2.3 V4 与 Infinity CL Pool ID 覆盖画像",
        "",
        f"- 窗口内 status==1 涉及独立 poolId 总数: `{q2['v4_infinity_cl_pool_id_coverage']['window_distinct_pool_ids_count']}`",
        f"- 至少被 1 笔 ARB 触及的 poolId 数量: `{q2['v4_infinity_cl_pool_id_coverage']['arb_touched_pool_ids_count']}`",
        f"- ARB poolId 覆盖率: `{q2['v4_infinity_cl_pool_id_coverage']['coverage_pct']:.2f}%`",
        f"- 含 V4 或 Infinity CL 腿的 ARB 占比: `{q2['v4_or_infinity_cl_summary']['arb_pct']:.2f}%` (共 `{q2['v4_or_infinity_cl_summary']['arb_count']}` 笔)",
        f"- 含 V4 或 Infinity CL 腿的 PRICED ARB 净利润合计: `{q2['v4_or_infinity_cl_summary']['priced_arb_net_profit_sum_usd']:.6f} USD`",
        "",
        "---",
        "",
        "## Q3: 非闭环正收益桶画像 (Non-Closed-Loop Positive Gain Profiling)",
        "",
        f"> {q3_summary}",
        "",
        "### 3.1 Top 20 tx.to 执行主体画像",
        "",
        "| 排名 | 主体地址 (`tx.to`) | 笔数 | 独立 `tx.from` 数 | 正变化代币 Top 3 地址 |",
        "| :--- | :--- | :--- | :--- | :--- |",
    ])

    for idx, e_info in enumerate(q3["top20_entities"], start=1):
        tok_str = ", ".join(f"`{t[:10]}...`" for t in e_info["top3_tokens_received"]) if e_info["top3_tokens_received"] else "无"
        lines.append(
            f"| {idx} | `{e_info['tx_to']}` | `{e_info['tx_count']}` | `{e_info['distinct_tx_from_count']}` | {tok_str} |"
        )

    lines.extend([
        "",
        "### 3.2 第三方付款地址统计",
        "",
        f"- 第三方付款地址去重总数: `{q3['distinct_third_party_payers_count']}`",
        "- 定义与口径: 在满足 status==1、Swap>=2 且 >=2 池、tx.value==0、tx.from 无代币净流出、tx.to 所有代币净变化>=0 且非闭环的交易中，出现 ERC20 Transfer 且发送方既非 tx.from 也非 tx.to、接收方为本笔交易 Swap 池的独立发送方地址数。",
        "",
    ])

    return "\n".join(lines)


def run_deepdive(census_dir: Path, out_dir: Optional[Path] = None) -> Tuple[Path, Path]:
    """
    Executes full offline deepdive analysis and writes report.json and report.md.
    """
    if out_dir is None:
        out_dir = census_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    # Load arbs.jsonl
    arbs_file = census_dir / "arbs.jsonl"
    if not arbs_file.exists():
        raise FileNotFoundError(f"Missing arbs.jsonl in census dir: {arbs_file}")

    arbs: List[Dict[str, Any]] = []
    with open(arbs_file, "r", encoding="utf-8") as f:
        for line in f:
            line_str = line.strip()
            if line_str:
                arbs.append(json.loads(line_str))

    # Load token_meta.json
    token_meta_file = census_dir / "token_meta.json"
    token_meta: Dict[str, Any] = {}
    if token_meta_file.exists():
        with open(token_meta_file, "r", encoding="utf-8") as f:
            token_meta = json.load(f)

    # Load raw blocks
    raw_dir = census_dir / "raw"
    if not raw_dir.exists():
        raise FileNotFoundError(f"Missing raw/ directory in census dir: {raw_dir}")

    blocks_data: List[Dict[str, Any]] = []
    for gz_file in sorted(raw_dir.glob("*.jsonl.gz")):
        blocks_data.extend(read_raw_blocks_gz(gz_file))

    # Run analysis questions
    q1_res = analyze_q1_explicit_bribes(arbs, blocks_data)
    q2_res = analyze_q2_venues_and_paths(arbs, blocks_data)
    q3_res = analyze_q3_non_closed_loop_profiles(blocks_data)

    full_report: Dict[str, Any] = {
        "metadata": {
            "analysis_time_utc": datetime.now(timezone.utc).isoformat(),
            "census_dir": str(census_dir),
            "total_blocks_loaded": len(blocks_data),
            "total_arbs_loaded": len(arbs),
        },
        "q1_explicit_bribes": q1_res,
        "q2_venues_and_paths": q2_res,
        "q3_non_closed_loop": q3_res,
    }

    json_path = out_dir / "deepdive_report.json"
    md_path = out_dir / "deepdive_report.md"

    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(full_report, f, indent=2, ensure_ascii=False)

    md_content = render_markdown_report(full_report)
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(md_content)

    return json_path, md_path


def main():
    parser = argparse.ArgumentParser(
        description="BSC Block Census Deepdive Analysis (Fully Offline)"
    )
    parser.add_argument(
        "--census-dir",
        required=True,
        type=Path,
        help="Directory containing census outputs (raw/, arbs.jsonl, token_meta.json)",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help="Directory to save deepdive reports (defaults to census-dir)",
    )

    args = parser.parse_args()
    json_out, md_out = run_deepdive(args.census_dir, args.out_dir)
    print(f"[✓] Deepdive report generated:\n    JSON: {json_out}\n    MD:   {md_out}")


if __name__ == "__main__":
    main()
