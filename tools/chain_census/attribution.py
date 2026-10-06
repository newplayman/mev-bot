#!/usr/bin/env python3
"""
tools/chain_census/attribution.py: Incumbent arbitrageur transaction identification & attribution matching.
Conforms strictly to r2 specifications:
- Cyclic arbitrage detection:
  - Deduces token_in and token_out for each leg using pool metadata.
  - Enforces strict consecutive token continuity: leg[i].token_out == leg[i+1].token_in.
  - Enforces strict cycle closure: leg[-1].token_out == leg[0].token_in.
  - Drops non-cyclic multi-hop trades and mixed-token endings.
- Authentic gross profit:
  - Formatted as {token, raw_amount, usd|null}.
  - Converts to USD strictly via decimals and USD price; null if non-derivable; NEVER defaults to /1e18.
- Attribution matching rules:
  - Opportunities are end-of-block states: incumbent tx must execute at block >= open_block + 1 (lag >= 1, lag = 0 strictly rejected).
  - Empty pool opportunities are never matched.
  - One-to-one incumbent exclusivity: each incumbent tx is attributed to exactly one opportunity (earliest opened matching opp).
  - Exact match requirements: 2-leg matches pools and token direction; 3-leg strictly matches pools, tokens, and direction.
  - In-block tie breaking: selects incumbent with minimum transaction_index.
"""

from __future__ import annotations

import argparse
import gzip
import json
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
from Crypto.Hash import keccak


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


def _to_signed(val: int, bits: int = 256) -> int:
    if val >= (1 << (bits - 1)):
        return val - (1 << bits)
    return val


@dataclass
class IncumbentTx:
    tx_hash: str
    block_number: int
    transaction_index: int
    invoker_from: str
    invoker_to: str
    swap_count: int
    pools: List[str]
    tokens: List[str]
    cycle_token: str
    raw_profit: int
    gross_profit_usd: Optional[float]
    gross_profit_info: Dict[str, Any]

    @property
    def invoker(self) -> str:
        return self.invoker_from

    @property
    def gross_profit(self) -> Optional[float]:
        return self.gross_profit_usd


def parse_swap_leg(
    log: Dict[str, Any],
    pool_meta_map: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Extracts standardized leg details from a swap event:
    deduces token_in, token_out, amount_in, amount_out.
    """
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

    # Invoker fields
    tx_from = (log.get("tx_from") or log.get("from") or "").lower()
    tx_to = (log.get("tx_to") or log.get("to") or "").lower()

    if venue == "V4":
        if len(topics) < 2:
            return None
        pool_key = topics[1].lower()
    else:
        pool_key = (log.get("address") or "").lower()

    meta = (pool_meta_map or {}).get(pool_key, {})
    t0_addr = meta.get("token0", "").lower()
    t1_addr = meta.get("token1", "").lower()

    token_in = ""
    token_out = ""
    amount_in = 0
    amount_out = 0

    if venue == "V2":
        if len(data_hex) < 256:
            return None
        a0_in = int(data_hex[0:64], 16)
        a1_in = int(data_hex[64:128], 16)
        a0_out = int(data_hex[128:192], 16)
        a1_out = int(data_hex[192:256], 16)

        sender = ("0x" + topics[1][-40:].lower()) if len(topics) > 1 else ""
        to_addr = ("0x" + topics[2][-40:].lower()) if len(topics) > 2 else ""
        if not tx_from:
            tx_from = sender
        if not tx_to:
            tx_to = to_addr

        if a0_in > 0 and a1_out > 0:
            token_in = t0_addr
            token_out = t1_addr
            amount_in = a0_in
            amount_out = a1_out
        elif a1_in > 0 and a0_out > 0:
            token_in = t1_addr
            token_out = t0_addr
            amount_in = a1_in
            amount_out = a0_out

    elif venue == "V3":
        if len(data_hex) < 128:
            return None
        amt0 = _to_signed(int(data_hex[0:64], 16), 256)
        amt1 = _to_signed(int(data_hex[64:128], 16), 256)

        sender = ("0x" + topics[1][-40:].lower()) if len(topics) > 1 else ""
        recipient = ("0x" + topics[2][-40:].lower()) if len(topics) > 2 else ""
        if not tx_from:
            tx_from = sender
        if not tx_to:
            tx_to = recipient

        # In V3, user pays amt > 0, receives amt < 0
        if amt0 > 0 and amt1 < 0:
            token_in = t0_addr
            token_out = t1_addr
            amount_in = amt0
            amount_out = -amt1
        elif amt1 > 0 and amt0 < 0:
            token_in = t1_addr
            token_out = t0_addr
            amount_in = amt1
            amount_out = -amt0

    elif venue == "V4":
        if len(data_hex) < 192:
            return None
        # V4 data: word0=sender, word1=amount0 (int128), word2=amount1 (int128)
        amt0 = _to_signed(int(data_hex[64:128], 16), 128)
        amt1 = _to_signed(int(data_hex[128:192], 16), 128)
        sender = ("0x" + data_hex[24:64]).lower()
        if not tx_from:
            tx_from = sender

        # In V4, delta > 0 is paid to pool, delta < 0 is taken from pool
        if amt0 > 0 and amt1 < 0:
            token_in = t0_addr
            token_out = t1_addr
            amount_in = amt0
            amount_out = -amt1
        elif amt1 > 0 and amt0 < 0:
            token_in = t1_addr
            token_out = t0_addr
            amount_in = amt1
            amount_out = -amt0

    if not token_in or not token_out or amount_in <= 0 or amount_out <= 0:
        return None

    return {
        "venue": venue,
        "pool": pool_key,
        "tx_hash": tx_hash,
        "block_number": bn,
        "transaction_index": tx_idx,
        "log_index": log_idx,
        "invoker_from": tx_from,
        "invoker_to": tx_to,
        "token_in": token_in,
        "token_out": token_out,
        "amount_in": amount_in,
        "amount_out": amount_out,
    }


def extract_incumbent_arbitrages(
    logs: Iterable[Dict[str, Any]],
    pool_meta_map: Optional[Dict[str, Any]] = None,
    token_decimals: Optional[Dict[str, int]] = None,
    token_prices: Optional[Dict[str, float]] = None,
) -> List[IncumbentTx]:
    """
    Identifies cyclic arbitrage transactions:
    - Same tx, >= 2 swap logs.
    - Requires consecutive token continuity and closure (leg[0].token_in == leg[-1].token_out).
    - Gross profit output formatted strictly as {token, raw_amount, usd|null}.
    """
    tx_swaps: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for log in logs:
        leg = parse_swap_leg(log, pool_meta_map=pool_meta_map)
        if leg:
            tx_swaps[leg["tx_hash"]].append(leg)

    incumbents: List[IncumbentTx] = []
    decimals_map = token_decimals or {}
    prices_map = token_prices or {}

    for tx_h, swaps in tx_swaps.items():
        if len(swaps) < 2:
            continue

        swaps.sort(key=lambda s: s["log_index"])

        # Validate token continuity: leg[i].token_out == leg[i+1].token_in
        is_continuous = True
        for i in range(len(swaps) - 1):
            if swaps[i]["token_out"] != swaps[i + 1]["token_in"]:
                is_continuous = False
                break
        if not is_continuous:
            continue

        # Validate cycle closure: leg[-1].token_out == leg[0].token_in
        first_swap = swaps[0]
        last_swap = swaps[-1]
        cycle_token = first_swap["token_in"]
        if last_swap["token_out"] != cycle_token:
            continue

        # Compute raw profit in units of cycle_token
        amt_start = first_swap["amount_in"]
        amt_end = last_swap["amount_out"]
        raw_profit = amt_end - amt_start
        if raw_profit <= 0:
            continue

        # Authentically derive USD profit without 1e18 fallback
        dec = decimals_map.get(cycle_token)
        price_usd = prices_map.get(cycle_token)
        usd_profit: Optional[float] = None
        if dec is not None and price_usd is not None and price_usd > 0:
            usd_profit = round((raw_profit / (10 ** dec)) * price_usd, 4)

        profit_info = {
            "token": cycle_token,
            "raw_amount": raw_profit,
            "usd": usd_profit,
        }

        pools = [s["pool"] for s in swaps]
        tokens = [s["token_in"] for s in swaps]

        incumbents.append(IncumbentTx(
            tx_hash=tx_h,
            block_number=first_swap["block_number"],
            transaction_index=first_swap["transaction_index"],
            invoker_from=first_swap["invoker_from"] or "unknown",
            invoker_to=first_swap["invoker_to"] or "unknown",
            swap_count=len(swaps),
            pools=pools,
            tokens=tokens,
            cycle_token=cycle_token,
            raw_profit=raw_profit,
            gross_profit_usd=usd_profit,
            gross_profit_info=profit_info,
        ))

    return incumbents


def is_direction_matched(
    opp_type: str,
    opp_pools: List[str],
    opp_tokens: List[str],
    c_pools: List[str],
    c_tokens: List[str],
) -> bool:
    """Strictly validates pool and token direction continuity between opportunity and incumbent."""
    if len(opp_pools) != len(c_pools):
        return False

    if opp_type == "TWO_LEG" and len(opp_pools) == 2:
        p0, p1 = opp_pools[0].lower(), opp_pools[1].lower()
        cp0, cp1 = c_pools[0].lower(), c_pools[1].lower()
        t0 = opp_tokens[0].lower() if len(opp_tokens) > 0 else ""
        t1 = opp_tokens[1].lower() if len(opp_tokens) > 1 else ""
        ct0 = c_tokens[0].lower() if len(c_tokens) > 0 else ""
        ct1 = c_tokens[1].lower() if len(c_tokens) > 1 else ""

        if cp0 == p0 and cp1 == p1:
            if t0 and t1 and ct0 and ct1:
                return ct0 == t0 and ct1 == t1
            return True
        elif cp0 == p1 and cp1 == p0:
            if t0 and t1 and ct0 and ct1:
                return ct0 == t1 and ct1 == t0
            return True
        return False

    elif opp_type == "THREE_LEG" and len(opp_pools) == 3:
        p_opp = [p.lower() for p in opp_pools]
        t_opp = [t.lower() for t in opp_tokens] if len(opp_tokens) == 3 else []
        p_c = [p.lower() for p in c_pools]
        t_c = [t.lower() for t in c_tokens] if len(c_tokens) == 3 else []

        for rot in range(3):
            rot_p = p_c[rot:] + p_c[:rot]
            rot_t = t_c[rot:] + t_c[:rot]
            if rot_p == p_opp:
                if t_opp and t_c:
                    if rot_t == t_opp:
                        return True
                else:
                    return True
        return False

    return False


def attribute_opportunities(
    episodes: List[Dict[str, Any]],
    incumbents: List[IncumbentTx],
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Matches incumbent arbitrage transactions against replay opportunities.
    Strict rules:
    - Lag requirement: inc.block_number >= ep.open_block + 1 (lag >= 1, lag = 0 strictly rejected).
    - Empty pool opportunities are never matched.
    - One-to-one incumbent exclusivity: each incumbent tx is attributed to exactly one opportunity
      (the earliest opened matching opportunity).
    - 2-leg matches pools and token direction; 3-leg strictly matches pools, tokens, and direction.
    - In-block tie breaking: selects incumbent with minimum transaction_index.
    """
    # Filter out incumbents with empty pools
    valid_incumbents = [inc for inc in incumbents if inc.pools]

    # Index incumbents by block
    incumbents_by_block: Dict[int, List[IncumbentTx]] = defaultdict(list)
    for inc in valid_incumbents:
        incumbents_by_block[inc.block_number].append(inc)

    # Sort each block's incumbents by transaction_index ascending (in-block minimum tie-breaker)
    for bn in incumbents_by_block:
        incumbents_by_block[bn].sort(key=lambda x: x.transaction_index)

    attributed_episodes: List[Dict[str, Any]] = []
    used_incumbent_hashes: Set[str] = set()

    invoker_take_counts: Dict[str, int] = Counter()
    lag_distribution: Dict[int, int] = Counter()
    tx_indices: List[int] = []

    # Sort episodes by open_block ascending so earliest opportunity claims the incumbent
    sorted_episodes = sorted(
        episodes,
        key=lambda e: (e.get("open_block", 0), e.get("episode_id", ""))
    )

    matched_count = 0

    for ep in sorted_episodes:
        ep_copy = dict(ep)
        opp_pools = [p.lower() for p in ep.get("pools", [])]
        opp_tokens = [t.lower() for t in ep.get("tokens", [])]
        opp_type = ep.get("opportunity_type", "TWO_LEG")
        open_blk = ep.get("open_block", 0)
        close_blk = ep.get("close_block", 0)

        # Skip matching if opportunity has no pools
        if not opp_pools:
            attributed_episodes.append(ep_copy)
            continue

        matched_inc: Optional[IncumbentTx] = None

        # Incumbent tx must execute strictly at block >= open_block + 1 (lag >= 1)
        for bn in range(open_blk + 1, close_blk + 3):
            candidates = incumbents_by_block.get(bn, [])
            for c in candidates:
                if c.tx_hash in used_incumbent_hashes:
                    continue

                if is_direction_matched(opp_type, opp_pools, opp_tokens, c.pools, c.tokens):
                    matched_inc = c
                    break

            if matched_inc is not None:
                break

        if matched_inc is not None:
            matched_count += 1
            used_incumbent_hashes.add(matched_inc.tx_hash)
            lag = matched_inc.block_number - open_blk

            ep_copy["taken_by_incumbent"] = True
            ep_copy["incumbent_tx_hash"] = matched_inc.tx_hash
            ep_copy["incumbent_block"] = matched_inc.block_number
            ep_copy["incumbent_lag_blocks"] = lag
            ep_copy["transaction_index"] = matched_inc.transaction_index
            ep_copy["invoker"] = matched_inc.invoker_from
            ep_copy["incumbent_gross_profit"] = matched_inc.gross_profit_usd
            ep_copy["incumbent_gross_profit_info"] = matched_inc.gross_profit_info

            invoker_take_counts[matched_inc.invoker_from] += 1
            lag_distribution[lag] += 1
            tx_indices.append(matched_inc.transaction_index)
        else:
            ep_copy["taken_by_incumbent"] = False
            ep_copy["incumbent_tx_hash"] = None
            ep_copy["incumbent_block"] = None
            ep_copy["incumbent_lag_blocks"] = None
            ep_copy["transaction_index"] = None
            ep_copy["invoker"] = None
            ep_copy["incumbent_gross_profit"] = None

        attributed_episodes.append(ep_copy)

    total_ep = len(episodes)
    overall_take_rate = (matched_count / total_ep) if total_ep > 0 else 0.0

    summary = {
        "total_episodes": total_ep,
        "matched_episodes": matched_count,
        "overall_take_rate": round(overall_take_rate, 4),
        "overall_take_percentage": f"{overall_take_rate * 100:.2f}%",
        "unique_incumbents_matched": len(used_incumbent_hashes),
        "top_invokers": dict(invoker_take_counts.most_common(10)),
        "lag_blocks_distribution": dict(sorted(lag_distribution.items())),
        "in_block_position_stats": {
            "top_of_block_ratio": round(sum(1 for idx in tx_indices if idx == 0) / len(tx_indices), 4) if tx_indices else 0.0,
            "min_idx": min(tx_indices) if tx_indices else None,
            "max_idx": max(tx_indices) if tx_indices else None,
        },
    }

    return attributed_episodes, summary


def parse_args():
    parser = argparse.ArgumentParser(description="Attribution matcher for incumbent arbitrage transactions")
    parser.add_argument("--episodes", type=Path, required=True, help="Replay episodes JSON file")
    parser.add_argument("--shards-dir", type=Path, required=True, help="Directory containing shard jsonl files")
    parser.add_argument("--universe", type=Path, required=True, help="Universe JSON file with pool metadata")
    parser.add_argument("--out", type=Path, default=Path("reports/attributed_episodes.json"), help="Output JSON path")
    return parser.parse_args()


def main():
    args = parse_args()
    with open(args.episodes, "r", encoding="utf-8") as f:
        ep_data = json.load(f)
    episodes = ep_data.get("episodes", ep_data) if isinstance(ep_data, dict) else ep_data

    with open(args.universe, "r", encoding="utf-8") as f:
        u_data = json.load(f)
    universe = u_data.get("universe", u_data)

    from tools.chain_census.universe import iter_logs_from_shards
    incumbents = extract_incumbent_arbitrages(iter_logs_from_shards(args.shards_dir), pool_meta_map=universe)
    print(f"[*] Extracted {len(incumbents)} cyclic incumbent arbitrage transactions.")

    attributed, summary = attribute_opportunities(episodes, incumbents)
    print(f"[*] Matched {summary['matched_episodes']}/{summary['total_episodes']} opportunities ({summary['overall_take_percentage']}).")

    out_data = {
        "summary": summary,
        "episodes": attributed,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(out_data, f, indent=2)
    print(f"[✓] Saved attributed episodes to {args.out}")


if __name__ == "__main__":
    main()
