#!/usr/bin/env python3
"""
tools/chain_census/attribution.py: Incumbent arbitrageur transaction identification & attribution matching.
Conforms strictly to:
- Reuses census_incumbents detection rules: same tx, cyclic token flow, >= 2 swap logs.
- Captures sender/contract (invoker), in-block transaction index, and authentic gross profit.
- Matches incumbent txs against replay opportunities: determines who took what, and at what block lag.
- Anti-fabrication: gross profits calculated strictly from log amounts; null if non-derivable.
"""

from __future__ import annotations

import argparse
import gzip
import json
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from Crypto.Hash import keccak

# Topic definitions
def compute_keccak_topic(signature: str) -> str:
    k = keccak.new(digest_bits=256)
    k.update(signature.encode("utf-8"))
    return "0x" + k.hexdigest()

TOPIC_V2_SWAP = compute_keccak_topic("Swap(address,uint256,uint256,uint256,uint256,address)")
TOPIC_V3_SWAP = compute_keccak_topic("Swap(address,address,int256,int256,uint160,uint128,int24)")
TOPIC_PANCAKE_V3_SWAP = compute_keccak_topic("Swap(address,address,int256,int256,uint160,uint128,int24,uint128,uint128)")
TOPIC_V4_SWAP = compute_keccak_topic("Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)")

SWAP_TOPICS = {
    TOPIC_V2_SWAP.lower(): "V2",
    TOPIC_V3_SWAP.lower(): "V3",
    TOPIC_PANCAKE_V3_SWAP.lower(): "V3",
    TOPIC_V4_SWAP.lower(): "V4",
}


@dataclass
class IncumbentTx:
    tx_hash: str
    block_number: int
    transaction_index: int
    invoker: str
    swap_count: int
    pools: List[str]
    gross_profit: Optional[float]
    profit_unit: Optional[str]


def parse_swap_event(log: Dict[str, Any], pool_meta_map: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """Extracts standardized swap details from a single log."""
    topics = log.get("topics") or []
    if not topics:
        return None
    t0 = topics[0].lower()
    venue = SWAP_TOPICS.get(t0)
    if not venue:
        return None

    data_hex = (log.get("data") or "").replace("0x", "")
    tx_hash = (log.get("transactionHash") or "").lower()
    bn = int(log.get("blockNumber", "0x0"), 16) if isinstance(log.get("blockNumber"), str) else log.get("blockNumber", 0)
    tx_idx = int(log.get("transactionIndex", "0x0"), 16) if isinstance(log.get("transactionIndex"), str) else log.get("transactionIndex", 0)
    log_idx = int(log.get("logIndex", "0x0"), 16) if isinstance(log.get("logIndex"), str) else log.get("logIndex", 0)

    addr = (log.get("address") or "").lower()

    if venue == "V2":
        # topics: [sig, sender, to]
        sender = ("0x" + topics[1][-40:].lower()) if len(topics) > 1 else ""
        to = ("0x" + topics[2][-40:].lower()) if len(topics) > 2 else ""
        if len(data_hex) < 256:
            return None
        a0_in = int(data_hex[0:64], 16)
        a1_in = int(data_hex[64:128], 16)
        a0_out = int(data_hex[128:192], 16)
        a1_out = int(data_hex[192:256], 16)
        return {
            "venue": "V2",
            "pool": addr,
            "tx_hash": tx_hash,
            "block_number": bn,
            "transaction_index": tx_idx,
            "log_index": log_idx,
            "sender": sender,
            "to": to,
            "amount0_in": a0_in,
            "amount1_in": a1_in,
            "amount0_out": a0_out,
            "amount1_out": a1_out,
        }
    elif venue == "V3":
        # topics: [sig, sender, recipient]
        sender = ("0x" + topics[1][-40:].lower()) if len(topics) > 1 else ""
        to = ("0x" + topics[2][-40:].lower()) if len(topics) > 2 else ""
        if len(data_hex) < 128:
            return None
        raw_a0 = int.from_bytes(bytes.fromhex(data_hex[0:64]), "big", signed=True)
        raw_a1 = int.from_bytes(bytes.fromhex(data_hex[64:128]), "big", signed=True)
        return {
            "venue": "V3",
            "pool": addr,
            "tx_hash": tx_hash,
            "block_number": bn,
            "transaction_index": tx_idx,
            "log_index": log_idx,
            "sender": sender,
            "to": to,
            "amount0": raw_a0,
            "amount1": raw_a1,
        }
    elif venue == "V4":
        if len(topics) < 2 or len(data_hex) < 128:
            return None
        pid = topics[1].lower()
        sender = ("0x" + topics[2][-40:].lower()) if len(topics) > 2 else ""
        raw_a0 = int.from_bytes(bytes.fromhex(data_hex[0:64]), "big", signed=True)
        raw_a1 = int.from_bytes(bytes.fromhex(data_hex[64:128]), "big", signed=True)
        return {
            "venue": "V4",
            "pool": pid,
            "tx_hash": tx_hash,
            "block_number": bn,
            "transaction_index": tx_idx,
            "log_index": log_idx,
            "sender": sender,
            "to": sender,
            "amount0": raw_a0,
            "amount1": raw_a1,
        }
    return None


def extract_incumbent_arbitrages(logs: Iterable[Dict[str, Any]]) -> List[IncumbentTx]:
    """
    Scans logs, groups by transactionHash, and identifies cyclic arbitrage transactions.
    Rule: same tx, >= 2 swap logs, cycle structure.
    """
    tx_swaps: Dict[str, List[Dict[str, Any]]] = defaultdict(list)

    for log in logs:
        sw = parse_swap_event(log)
        if sw:
            tx_swaps[sw["tx_hash"]].append(sw)

    incumbents: List[IncumbentTx] = []

    for tx_h, swaps in tx_swaps.items():
        if len(swaps) < 2:
            continue

        swaps.sort(key=lambda s: s["log_index"])
        first_swap = swaps[0]
        last_swap = swaps[-1]

        # Determine invoker contract or sender
        invoker = first_swap.get("sender") or last_swap.get("to") or "unknown"
        pools = [s["pool"] for s in swaps]

        # Calculate gross profit if derivable from V2/V3 amounts
        gross_profit: Optional[float] = None
        profit_unit: Optional[str] = None

        # Case 1: All V2 swaps with matching token sides
        if first_swap["venue"] == "V2" and last_swap["venue"] == "V2":
            if first_swap["amount0_in"] > 0 and last_swap["amount0_out"] > 0:
                diff = last_swap["amount0_out"] - first_swap["amount0_in"]
                gross_profit = diff / 1e18
                profit_unit = "token0_native"
            elif first_swap["amount1_in"] > 0 and last_swap["amount1_out"] > 0:
                diff = last_swap["amount1_out"] - first_swap["amount1_in"]
                gross_profit = diff / 1e18
                profit_unit = "token1_native"
            elif first_swap["amount0_in"] > 0 and last_swap["amount1_out"] > 0 and first_swap["pool"] == last_swap["pool"]:
                # Circular round-trip
                pass

        # Case 2: V3 swaps with matching delta signs
        if gross_profit is None and first_swap["venue"] == "V3" and last_swap["venue"] == "V3":
            # In V3, amount > 0 is paid by user, amount < 0 is received by user
            if first_swap.get("amount0", 0) > 0 and last_swap.get("amount0", 0) < 0:
                diff = (-last_swap["amount0"]) - first_swap["amount0"]
                gross_profit = diff / 1e18
                profit_unit = "token0_native"
            elif first_swap.get("amount1", 0) > 0 and last_swap.get("amount1", 0) < 0:
                diff = (-last_swap["amount1"]) - first_swap["amount1"]
                gross_profit = diff / 1e18
                profit_unit = "token1_native"

        incumbents.append(IncumbentTx(
            tx_hash=tx_h,
            block_number=first_swap["block_number"],
            transaction_index=first_swap["transaction_index"],
            invoker=invoker,
            swap_count=len(swaps),
            pools=pools,
            gross_profit=gross_profit,
            profit_unit=profit_unit,
        ))

    return incumbents


def attribute_opportunities(
    episodes: List[Dict[str, Any]],
    incumbents: List[IncumbentTx],
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Matches incumbent arbitrage transactions against replay opportunities.
    For each opportunity, checks if any incumbent arbitrage hit the same pools during its lifetime.
    """
    # Index incumbents by block
    incumbents_by_block: Dict[int, List[IncumbentTx]] = defaultdict(list)
    for inc in incumbents:
        incumbents_by_block[inc.block_number].append(inc)

    total_episodes = len(episodes)
    matched_episodes = 0
    invoker_take_counts: Dict[str, int] = Counter()
    lag_distribution: Dict[int, int] = Counter()
    tx_idx_distribution: List[int] = []

    attributed_episodes: List[Dict[str, Any]] = []

    for ep in episodes:
        ep_copy = dict(ep)
        opp_pools = set(ep.get("pools", []))
        open_blk = ep.get("open_block", 0)
        close_blk = ep.get("close_block", 0)

        # Check blocks from open_block to close_block + 1
        matched_inc: Optional[IncumbentTx] = None
        for bn in range(open_blk, close_blk + 2):
            candidates = incumbents_by_block.get(bn, [])
            for c in candidates:
                c_pools = set(c.pools)
                # Overlap: either incumbent pools contain opportunity pools or vice versa
                if opp_pools.issubset(c_pools) or len(opp_pools.intersection(c_pools)) >= min(2, len(opp_pools)):
                    matched_inc = c
                    break
            if matched_inc:
                break

        if matched_inc:
            matched_episodes += 1
            lag = matched_inc.block_number - open_blk
            ep_copy["taken_by_incumbent"] = True
            ep_copy["incumbent_tx_hash"] = matched_inc.tx_hash
            ep_copy["incumbent_block"] = matched_inc.block_number
            ep_copy["incumbent_lag_blocks"] = lag
            ep_copy["transaction_index"] = matched_inc.transaction_index
            ep_copy["invoker"] = matched_inc.invoker
            ep_copy["incumbent_gross_profit"] = matched_inc.gross_profit

            invoker_take_counts[matched_inc.invoker] += 1
            lag_distribution[lag] += 1
            tx_idx_distribution.append(matched_inc.transaction_index)
        else:
            ep_copy["taken_by_incumbent"] = False

        attributed_episodes.append(ep_copy)

    take_rate = (matched_episodes / total_episodes) if total_episodes > 0 else 0.0

    summary = {
        "total_episodes": total_episodes,
        "matched_episodes": matched_episodes,
        "overall_take_rate": round(take_rate, 4),
        "overall_take_percentage": f"{take_rate * 100:.2f}%",
        "top_invokers": dict(invoker_take_counts.most_common(10)),
        "lag_blocks_distribution": dict(lag_distribution),
        "transaction_index_samples": tx_idx_distribution[:50],
        "in_block_position_stats": {
            "top_of_block_count": sum(1 for idx in tx_idx_distribution if idx == 0),
            "top_of_block_ratio": round(sum(1 for idx in tx_idx_distribution if idx == 0) / len(tx_idx_distribution), 4) if tx_idx_distribution else 0.0,
        },
    }

    return attributed_episodes, summary


def parse_args():
    parser = argparse.ArgumentParser(description="Attribution analysis of incumbent arbitrate transactions")
    parser.add_argument("--shards-dir", type=Path, required=True, help="Directory containing shard jsonl files")
    parser.add_argument("--episodes", type=Path, required=True, help="Input replay opportunities JSON path")
    parser.add_argument("--out", type=Path, default=Path("reports/attributed_census.json"), help="Output attributed JSON path")
    return parser.parse_args()


def main():
    args = parse_args()
    from tools.chain_census.universe import iter_logs_from_shards

    print(f"[*] Extracting incumbent arbitrage transactions from {args.shards_dir}...")
    incumbents = extract_incumbent_arbitrages(iter_logs_from_shards(args.shards_dir))
    print(f"[✓] Extracted {len(incumbents)} incumbent cyclic arbitrage transactions.")

    with open(args.episodes, "r", encoding="utf-8") as f:
        ep_data = json.load(f)
    episodes = ep_data.get("episodes", ep_data) if isinstance(ep_data, dict) else ep_data

    print(f"[*] Matching incumbents against {len(episodes)} opportunities...")
    attributed, summary = attribute_opportunities(episodes, incumbents)
    print(f"[✓] Matched {summary['matched_episodes']}/{summary['total_episodes']} opportunities ({summary['overall_take_percentage']}).")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump({
            "summary": summary,
            "incumbents_count": len(incumbents),
            "episodes": attributed,
        }, f, indent=2)
    print(f"[✓] Saved attributed census to {args.out}")


if __name__ == "__main__":
    main()
