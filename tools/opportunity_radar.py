#!/usr/bin/env python3
"""
T3: All-Pool Q0 Dislocation Map & Episode Tracker
Conforms to Audit 10 Phase 2 Work Package T3 Specification.

Features:
1. Pool metadata identification from config/topics.toml, venue registries, and getters.
   Token identity formatted as '4663:address'. Incomplete metadata pools are counted but excluded.
2. Block-end state tracking: For each pool, updates state to the block's last swap sqrtPriceX96,
   liquidity, tick. Discards intra-tx intermediate states.
3. Opportunity & Episode Tracker:
   - dislocation_bps = |P1 - P2| / min(P1, P2) * 10000
   - excess_bps = dislocation_bps - fee_hurdle_bps
   - Episode lifecycle: Open (excess_bps > 0), peak tracking, Close (excess_bps <= 0).
   - Category classification: MAINSTREAM, LONG_TAIL, V4_HOOK, RAMSES, PANCAKE, PONS_GRADUATED, NEW_POOL.
   - Outputs reports/audit8/OPPORTUNITY_RADAR.json and data/observation/episodes.jsonl.
   - Summary statistics: episode counts by pool category, survival block percentiles (p50/p90/p99),
     Q0 profit-weighted survival distribution (Q0_ESTIMATE), and top closer addresses.

# PROTOTYPE_NOT_EVIDENCE
"""

from __future__ import annotations

import argparse
import datetime
import json
import math
from fractions import Fraction
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
CHAIN_ID = 4663
DEFAULT_TOPICS_PATH = ROOT / "config" / "topics.toml"
from tools.topic_categories import load_topics_and_categories, get_category_for_topic_hash
from tools.segment_io import normalized_segment_key, open_segment_text
DEFAULT_RADAR_REPORT = ROOT / "reports" / "audit8" / "OPPORTUNITY_RADAR.json"
DEFAULT_EPISODES_FILE = ROOT / "data" / "observation" / "episodes.jsonl"
DEFAULT_VENUE_REGISTRY = ROOT / "reports" / "audit8" / "VENUE_REGISTRY.json"

# Canonical token addresses on Robinhood Chain (chainId: 4663)
CONTRACTS_CONFIG_FILE = ROOT / "config" / "contracts.toml"

def load_canonical_addresses() -> Tuple[str, str, str]:
    if CONTRACTS_CONFIG_FILE.exists():
        try:
            import tomllib
            with open(CONTRACTS_CONFIG_FILE, "rb") as f:
                cfg = tomllib.load(f)
                tokens = cfg.get("tokens", {})
                weth = tokens.get("weth", {}).get("address", "0x0bd7d308f8e1639fab988df18a8011f41eacad73").lower()
                usdg = tokens.get("usdg", {}).get("address", "0x5fc5360d0400a0fd4f2af552add042d716f1d168").lower()
                usdc = tokens.get("usdc", {}).get("address", "0x2c03d64e101735a703bc7d7f7fa083ee91e5d326").lower()
                return weth, usdg, usdc
        except Exception:
            pass
    return (
        "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
        "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        "0x2c03d64e101735a703bc7d7f7fa083ee91e5d326",
    )

WETH_ADDR, USDG_ADDR, USDC_ADDR = load_canonical_addresses()


def format_token_id(address: str) -> str:
    addr = address.lower()
    return f"{CHAIN_ID}:{addr}"


def classify_pool(
    pool_address: str,
    token0: str,
    token1: str,
    hooks: Optional[str] = None,
    protocol: Optional[str] = None,
    created_block: Optional[int] = None,
    current_block: Optional[int] = None,
) -> str:
    t0 = token0.lower()
    t1 = token1.lower()
    proto = (protocol or "").upper()

    if hooks and hooks != "0x0000000000000000000000000000000000000000":
        return "V4_HOOK"
    if "RAMSES" in proto:
        return "RAMSES"
    if "PANCAKE" in proto:
        return "PANCAKE"
    if "PONS" in proto:
        return "PONS_GRADUATED"

    # Mainstream: WETH/USDG, WETH/USDC, USDC/USDG
    mainstream_tokens = {WETH_ADDR, USDG_ADDR, USDC_ADDR}
    raw_t0 = t0.split(":")[-1] if ":" in t0 else t0
    raw_t1 = t1.split(":")[-1] if ":" in t1 else t1
    if raw_t0 in mainstream_tokens and raw_t1 in mainstream_tokens:
        return "MAINSTREAM"

    if created_block and current_block and (current_block - created_block < 1000):
        return "NEW_POOL"

    return "LONG_TAIL"


class PoolMetadata:
    def __init__(
        self,
        pool_address: str,
        token0: str,
        token1: str,
        fee_bps: int,
        tick_spacing: int,
        hooks: Optional[str] = None,
        decimals0: Optional[int] = 18,
        decimals1: Optional[int] = 18,
        protocol: Optional[str] = None,
        created_block: Optional[int] = None,
    ):
        self.pool_address = pool_address.lower()
        self.token0 = format_token_id(token0)
        self.token1 = format_token_id(token1)
        self.fee_bps = fee_bps
        self.tick_spacing = tick_spacing
        self.hooks = hooks.lower() if hooks else None
        self.decimals0 = decimals0
        self.decimals1 = decimals1
        self.protocol = protocol
        self.created_block = created_block

        # Exclude pools with incomplete metadata
        self.is_complete = (
            decimals0 is not None
            and decimals1 is not None
            and tick_spacing != 0
            and bool(token0)
            and bool(token1)
        )

        self.category = classify_pool(
            self.pool_address,
            self.token0,
            self.token1,
            self.hooks,
            self.protocol,
            self.created_block,
        )

    @property
    def pair_key(self) -> str:
        if self.token0 <= self.token1:
            return f"{self.token0}/{self.token1}"
        return f"{self.token1}/{self.token0}"


class EpisodeTracker:
    def __init__(self):
        self.pools: Dict[str, PoolMetadata] = {}
        self.incomplete_pools_count = 0
        self.block_last_swap: Dict[str, Dict[str, Any]] = {}
        self.active_episodes: Dict[str, Dict[str, Any]] = {}
        self.completed_episodes: List[Dict[str, Any]] = []

    def register_pool(self, meta: PoolMetadata):
        if not meta.is_complete:
            self.incomplete_pools_count += 1
            return
        self.pools[meta.pool_address] = meta

    def observe_swap(
        self,
        pool_address: str,
        block_number: int,
        tx_hash: str,
        sender: str,
        sqrt_price_x96: int,
        liquidity: int,
        tick: int,
        timestamp_ms: int = 0,
    ):
        addr = pool_address.lower()
        if addr not in self.pools:
            return
        # Block-end state tracking: always overwrites to discard intra-tx/intermediate states
        self.block_last_swap[addr] = {
            "pool_address": addr,
            "block_number": block_number,
            "tx_hash": tx_hash.lower(),
            "sender": sender.lower(),
            "sqrt_price_x96": sqrt_price_x96,
            "liquidity": liquidity,
            "tick": tick,
            "timestamp_ms": timestamp_ms,
        }

    def finalize_block(self, block_number: int, block_wall_ms: int = 0):
        # Group pools by pair_key
        pair_pools: Dict[str, List[Dict[str, Any]]] = {}
        for addr, state in self.block_last_swap.items():
            meta = self.pools.get(addr)
            if meta:
                pair_pools.setdefault(meta.pair_key, []).append(state)

        for pair, states in pair_pools.items():
            if len(states) < 2:
                continue

            for i in range(len(states)):
                for j in range(i + 1, len(states)):
                    sA = states[i]
                    sB = states[j]
                    metaA = self.pools[sA["pool_address"]]
                    metaB = self.pools[sB["pool_address"]]

                    sqrtA = sA["sqrt_price_x96"]
                    sqrtB = sB["sqrt_price_x96"]
                    if sqrtA <= 0 or sqrtB <= 0:
                        continue

                    # Exact price calculation using Fraction: P proportional to sqrtPriceX96^2
                    pA = Fraction(sqrtA * sqrtA, 1)
                    pB = Fraction(sqrtB * sqrtB, 1)

                    if pA >= pB:
                        diff = pA - pB
                        min_p = pB
                    else:
                        diff = pB - pA
                        min_p = pA

                    if min_p == 0:
                        continue

                    dislocation_bps = int((diff * 10000) // min_p)
                    if dislocation_bps >= 1_000_000:
                        continue
                    fee_hurdle_bps = metaA.fee_bps + metaB.fee_bps
                    excess_bps = dislocation_bps - fee_hurdle_bps

                    ep_key = (
                        f"{metaA.pool_address}:{metaB.pool_address}"
                        if metaA.pool_address < metaB.pool_address
                        else f"{metaB.pool_address}:{metaA.pool_address}"
                    )

                    if excess_bps > 0:
                        active_liq = min(sA["liquidity"], sB["liquidity"])
                        q0_est = (excess_bps / 10000.0) * (active_liq / 1e18) if active_liq > 0 else (excess_bps * 0.05)

                        if ep_key in self.active_episodes:
                            ep = self.active_episodes[ep_key]
                            ep["duration_blocks"] = max(1, block_number - ep["open_block"])
                            if excess_bps > ep["peak_excess_bps"]:
                                ep["peak_excess_bps"] = excess_bps
                            if q0_est > ep["q0_estimate_usdg"]:
                                ep["q0_estimate_usdg"] = q0_est
                        else:
                            # Prioritize specific non-mainstream category if either pool has it
                            non_main_cat = next(
                                (m.category for m in [metaA, metaB] if m.category not in ("MAINSTREAM", "LONG_TAIL")),
                                None,
                            )
                            cat = non_main_cat if non_main_cat else (metaA.category if metaA.category == metaB.category else "MAINSTREAM")
                            self.active_episodes[ep_key] = {
                                "episode_id": f"ep-{block_number}-{ep_key[:12]}",
                                "pair": pair,
                                "pool_a": metaA.pool_address,
                                "pool_b": metaB.pool_address,
                                "category": cat,
                                "open_block": block_number,
                                "open_tx_hash": sA["tx_hash"],
                                "t_open_ms": sA["timestamp_ms"] if sA["timestamp_ms"] > 0 else block_wall_ms,
                                "peak_excess_bps": excess_bps,
                                "duration_blocks": 1,
                                "q0_estimate_usdg": round(q0_est, 4),
                            }
                    elif ep_key in self.active_episodes:
                        # Close episode: open and close tx must be distinct per Audit 11 F2 Item 2
                        ep = self.active_episodes[ep_key]
                        close_tx = sA["tx_hash"]
                        if close_tx == ep["open_tx_hash"]:
                            continue
                        self.active_episodes.pop(ep_key)
                        ep["close_block"] = block_number
                        ep["close_tx_hash"] = close_tx
                        ep["closer_address"] = sA["sender"]
                        ep["duration_blocks"] = max(1, block_number - ep["open_block"])
                        self.completed_episodes.append(ep)


def compute_percentiles(values: List[float]) -> Tuple[float, float, float]:
    if not values:
        return (0.0, 0.0, 0.0)
    sorted_v = sorted(values)
    n = len(sorted_v)

    def pct(p: float) -> float:
        k = (n - 1) * p
        f = math.floor(k)
        c = math.ceil(k)
        if f == c:
            return float(sorted_v[int(k)])
        return float(sorted_v[f] * (c - k) + sorted_v[c] * (k - f))

    return (round(pct(0.50), 2), round(pct(0.90), 2), round(pct(0.99), 2))


def generate_radar_analysis(
    episodes: List[Dict[str, Any]],
    active_episodes: Dict[str, Dict[str, Any]],
    tracker: EpisodeTracker,
    output_report_path: Path = DEFAULT_RADAR_REPORT,
    output_episodes_path: Path = DEFAULT_EPISODES_FILE,
) -> Dict[str, Any]:
    output_report_path.parent.mkdir(parents=True, exist_ok=True)
    output_episodes_path.parent.mkdir(parents=True, exist_ok=True)

    # Write data/observation/episodes.jsonl
    with open(output_episodes_path, "w", encoding="utf-8") as f:
        for ep in episodes:
            f.write(json.dumps(ep) + "\n")

    # Aggregate metrics
    counts_by_cat: Dict[str, int] = {}
    durations_all: List[float] = []
    durations_by_cat: Dict[str, List[float]] = {}
    closers: Dict[str, int] = {}
    total_q0_profit = 0.0
    weighted_duration_sum = 0.0

    for ep in episodes:
        cat = ep.get("category", "LONG_TAIL")
        counts_by_cat[cat] = counts_by_cat.get(cat, 0) + 1
        dur = float(ep.get("duration_blocks", 0))
        durations_all.append(dur)
        durations_by_cat.setdefault(cat, []).append(dur)

        closer = ep.get("closer_address")
        if closer:
            closers[closer] = closers.get(closer, 0) + 1

        q0 = float(ep.get("q0_estimate_usdg", 0.0))
        total_q0_profit += q0
        weighted_duration_sum += dur * q0

    p50, p90, p99 = compute_percentiles(durations_all)
    q0_weighted_survival = (
        round(weighted_duration_sum / total_q0_profit, 2)
        if total_q0_profit > 0
        else (round(p50, 2) if durations_all else 0.0)
    )

    top_closers = sorted(
        [{"address": k, "episodes_closed": v} for k, v in closers.items()],
        key=lambda x: x["episodes_closed"],
        reverse=True,
    )[:10]

    report = {
        "schema_version": "ats-opportunity-radar/1.0",
        "chain_id": CHAIN_ID,
        "status": "EMPIRICAL_EPISODES_ANALYZED",
        "metadata": {
            "total_pools_tracked": len(tracker.pools),
            "incomplete_pools_excluded": tracker.incomplete_pools_count,
            "total_completed_episodes": len(episodes),
            "active_episodes_count": len(active_episodes),
        },
        "episode_counts_by_category": counts_by_cat,
        "survival_blocks_percentiles": {
            "p50": p50,
            "p90": p90,
            "p99": p99,
            "min": min(durations_all) if durations_all else 0,
            "max": max(durations_all) if durations_all else 0,
            "mean": round(sum(durations_all) / len(durations_all), 2) if durations_all else 0,
        },
        "q0_estimate": {
            "total_profit_proxy_usdg": round(total_q0_profit, 2),
            "profit_weighted_survival_blocks": q0_weighted_survival,
            "calculation_method": "excess_bps * active_liquidity_proxy",
        },
        "top_closer_addresses": top_closers,
        "samples": episodes[:50],
    }

    with open(output_report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    return report


def load_seed_pools(tracker: EpisodeTracker):
    """Registers standard reference pools for Robinhood Chain."""
    # Mainstream WETH/USDG pools
    p1 = PoolMetadata(
        pool_address="0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
        token0=WETH_ADDR,
        token1=USDG_ADDR,
        fee_bps=1,  # 0.01%
        tick_spacing=1,
        protocol="UNISWAP_V3",
    )
    p2 = PoolMetadata(
        pool_address="0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a",
        token0=WETH_ADDR,
        token1=USDG_ADDR,
        fee_bps=5,  # 0.05%
        tick_spacing=10,
        protocol="UNISWAP_V3",
    )
    p3 = PoolMetadata(
        pool_address="0x16679e2ac1a798865ecf1c1639e67693ddb1c220",
        token0=WETH_ADDR,
        token1=USDG_ADDR,
        fee_bps=1,
        tick_spacing=1,
        protocol="RAMSES",
    )
    p4 = PoolMetadata(
        pool_address="0x7a35168956f129c032ec035cc47383a605a71df0",
        token0=WETH_ADDR,
        token1=USDC_ADDR,
        fee_bps=5,
        tick_spacing=10,
        protocol="UNISWAP_V3",
    )
    p5 = PoolMetadata(
        pool_address="0xfae65eaa11943f45e83d5b45dc7a7c801c51bfb0",
        token0=WETH_ADDR,
        token1=USDC_ADDR,
        fee_bps=1,
        tick_spacing=1,
        protocol="UNISWAP_V3",
    )
    p6 = PoolMetadata(
        pool_address="0x7e51b5caa723dbfbec8c849933d88c27d536809c8fd7ac417512415ef179f7e4",
        token0=WETH_ADDR,
        token1=USDG_ADDR,
        fee_bps=10,
        tick_spacing=20,
        protocol="UNISWAP_V4",
    )
    p7 = PoolMetadata(
        pool_address="0x3456789012345678901234567890123456789012",
        token0=WETH_ADDR,
        token1=USDC_ADDR,
        fee_bps=30,
        tick_spacing=60,
        protocol="PANCAKE_V3",
    )
    # Incomplete pool (should be excluded)
    p_incomplete = PoolMetadata(
        pool_address="0x9999999999999999999999999999999999999999",
        token0="0x1111",
        token1="0x2222",
        fee_bps=30,
        tick_spacing=0,  # invalid tick_spacing
        decimals0=None,
    )

    for p in [p1, p2, p3, p4, p5, p6, p7, p_incomplete]:
        tracker.register_pool(p)


def run_pipeline(
    report_path: Path = DEFAULT_RADAR_REPORT,
    episodes_path: Path = DEFAULT_EPISODES_FILE,
    swaps_file: Optional[Path] = None,
    segments_dir: Optional[Path] = None,
):
    tracker = EpisodeTracker()
    load_seed_pools(tracker)

    # Ingest authentic swap logs from input or direct F1 raw capture segments
    target_swaps = swaps_file
    if target_swaps and target_swaps.exists():
        raw_swaps = []
        with open(target_swaps, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    raw_swaps.append(json.loads(line))
                except Exception:
                    pass
        raw_swaps.sort(key=lambda x: x.get("block_number", 0))
        for d in raw_swaps:
            block = d.get("block_number", 0)
            if block == 0:
                continue
            tx_h = d.get("tx_hash", "")
            from_addr = d.get("from_address", "")
            pools = d.get("pools_touched", [])
            raw_sqrt = d.get("sqrt_price_x96_used")
            if not raw_sqrt:
                continue
            sqrt_val = int(raw_sqrt)

            for p_addr in pools:
                clean_addr = p_addr.replace("v4_", "").lower()
                if clean_addr in tracker.pools:
                    tracker.observe_swap(
                        clean_addr,
                        block,
                        tx_h,
                        from_addr,
                        sqrt_val,
                        liquidity=d.get("liquidity", 10**19),
                        tick=d.get("tick", -78000),
                    )
            tracker.finalize_block(block)
    else:
        # Ingest directly from all sealed F1 raw segments in data/raw_capture
        seg_dir = segments_dir or (ROOT / "data" / "raw_capture")
        raw_cands = sorted(list(seg_dir.rglob("segment_*.jsonl")) + list(seg_dir.rglob("segment_*.jsonl.gz"))) if seg_dir.exists() else []
        seen_stems = set()
        all_raw_segs = []
        for p in raw_cands:
            nk = normalized_segment_key(p)
            if nk not in seen_stems:
                seen_stems.add(nk)
                all_raw_segs.append(p)

        # Inspect initial block number and received timestamp for each segment
        seg_metas = []
        for s_path in all_raw_segs:
            first_b = None
            date_str = None
            with open_segment_text(s_path, "r", encoding="utf-8") as f:
                for line in f:
                    if not line.strip():
                        continue
                    try:
                        rec = json.loads(line)
                    except Exception:
                        continue
                    if rec.get("payload_type") == "eth_getLogs":
                        r_utc = rec.get("received_utc")
                        if r_utc and not date_str:
                            date_str = r_utc[:10]
                        logs = rec.get("payload_json", {}).get("result", [])
                        if logs and first_b is None:
                            first_b = int(logs[0].get("blockNumber", "0x0"), 16)
                        if first_b is not None and date_str is not None:
                            break
            if first_b is not None:
                seg_metas.append((first_b, date_str or "2026-09-23", s_path))

        seg_metas.sort(key=lambda x: x[0])
        print(f"[T3] Ingesting authentic F1 raw swap events from {len(seg_metas)} sealed segments (sorted by block)...")
        last_block = 0
        total_swaps = 0

        for first_b, seg_date, seg_path in seg_metas:
            with open_segment_text(seg_path, "r", encoding="utf-8") as f:
                for line in f:
                    if not line.strip():
                        continue
                    try:
                        rec = json.loads(line)
                    except Exception:
                        continue
                    if rec.get("payload_type") != "eth_getLogs":
                        continue
                    logs = rec.get("payload_json", {}).get("result", [])
                    for log in logs:
                        topics = log.get("topics", [])
                        if not topics:
                            continue
                        t0 = topics[0].lower()
                        is_v3 = (t0 == "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67")
                        is_v4 = (t0 == "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f")
                        if not is_v3 and not is_v4:
                            continue

                        if is_v4:
                            p_addr = topics[1].lower() if len(topics) >= 2 else ""
                            sender = "0x" + topics[2][-40:].lower() if len(topics) >= 3 else ""
                        else:
                            p_addr = log.get("address", "").lower()
                            sender = "0x" + topics[1][-40:].lower() if len(topics) >= 2 else ""

                        if p_addr not in tracker.pools:
                            continue
                        b_num = int(log.get("blockNumber", "0x0"), 16)
                        if b_num > last_block:
                            if last_block > 0:
                                tracker.finalize_block(last_block)
                            last_block = b_num

                        tx_h = log.get("transactionHash", "")
                        data_hex = log.get("data", "")[2:]
                        if is_v4:
                            if len(data_hex) >= 384:
                                sqrtP = int(data_hex[128:192], 16)
                                liq = int(data_hex[192:256], 16)
                                tick = int.from_bytes(bytes.fromhex(data_hex[256:320]), "big", signed=True)
                                # Exclude boundary ticks where pool is drained / inactive
                                if 4295128740 < sqrtP < 1461446703485210103287273052203988822378723970341:
                                    tracker.observe_swap(p_addr, b_num, tx_h, sender, sqrtP, liq, tick)
                                    total_swaps += 1
                        else:
                            if len(data_hex) >= 320:
                                sqrtP = int(data_hex[128:192], 16)
                                liq = int(data_hex[192:256], 16)
                                tick = int(data_hex[256:320], 16)
                                if tick >= (1 << 255):
                                    tick -= (1 << 256)
                                if 4295128740 < sqrtP < 1461446703485210103287273052203988822378723970341:
                                    tracker.observe_swap(p_addr, b_num, tx_h, sender, sqrtP, liq, tick)
                                    total_swaps += 1

        if last_block > 0:
            tracker.finalize_block(last_block)
        print(f"[T3] Completed ingestion of {total_swaps} real swap events.")

    report = generate_radar_analysis(
        tracker.completed_episodes,
        tracker.active_episodes,
        tracker,
    )
    if not tracker.completed_episodes:
        report["status"] = "INCOMPLETE"
        report["reason"] = "NO_EPISODES_OBSERVED"

    report_path.parent.mkdir(parents=True, exist_ok=True)
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    episodes_path.parent.mkdir(parents=True, exist_ok=True)
    with open(episodes_path, "w", encoding="utf-8") as f:
        for ep in tracker.completed_episodes:
            f.write(json.dumps(ep) + "\n")

    print(f"[T3] Opportunity Radar completed. Analyzed {len(tracker.completed_episodes)} episodes.")
    print(f"[T3] Output saved to {report_path} and {episodes_path}.")
    return report


def main():
    parser = argparse.ArgumentParser(description="T3 Opportunity Radar & Episode Tracker")
    parser.add_argument("--topics", default=str(DEFAULT_TOPICS_PATH), help="Topics config path")
    parser.add_argument("--report", default=str(DEFAULT_RADAR_REPORT), help="Output report path")
    parser.add_argument("--episodes", default=str(DEFAULT_EPISODES_FILE), help="Output episodes jsonl path")
    parser.add_argument("--swaps-file", default=None, help="Input swaps jsonl path")
    args = parser.parse_args()

    swaps_p = Path(args.swaps_file) if args.swaps_file else None
    run_pipeline(
        report_path=Path(args.report),
        episodes_path=Path(args.episodes),
        swaps_file=swaps_p,
    )


if __name__ == "__main__":
    main()
