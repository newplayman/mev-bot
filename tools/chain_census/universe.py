#!/usr/bin/env python3
"""
tools/chain_census/universe.py: Construct full-chain pool universe from on-chain factory & initialization events.
Compares discovered pools against existing production pool registry and watchlist:
- Identifies uncovered pools and protocols.
- Quantifies coverage rate by protocol family (V2, V3, V4).
- Adheres to anti-fabrication rules: zero hardcoded pool lists; strictly parsed from logs.
"""

from __future__ import annotations

import argparse
import gzip
import json
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from Crypto.Hash import keccak


def compute_keccak_topic(signature: str) -> str:
    k = keccak.new(digest_bits=256)
    k.update(signature.encode("utf-8"))
    return "0x" + k.hexdigest()


TOPIC_V2_PAIR_CREATED = compute_keccak_topic("PairCreated(address,address,address,uint256)")
TOPIC_V3_POOL_CREATED = compute_keccak_topic("PoolCreated(address,address,uint24,int24,address)")
TOPIC_V4_INITIALIZE = compute_keccak_topic("Initialize(bytes32,address,address,uint24,int24,address,uint160,int24)")
TOPIC_V4_SWAP = compute_keccak_topic("Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)")


def parse_v2_pair_created(log: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    topics = log.get("topics") or []
    if len(topics) < 3:
        return None
    data_hex = (log.get("data") or "").replace("0x", "")
    if len(data_hex) < 64:
        return None

    token0 = ("0x" + topics[1][-40:]).lower()
    token1 = ("0x" + topics[2][-40:]).lower()
    pool_addr = ("0x" + data_hex[24:64]).lower()
    factory = (log.get("address") or "").lower()

    return {
        "pool": pool_addr,
        "token0": token0,
        "token1": token1,
        "fee": 3000,  # 30 bps default for standard V2
        "factory": factory,
        "venue": "v2",
        "is_v2": True,
        "is_v3": False,
        "is_v4": False,
        "block_number": int(log.get("blockNumber", "0x0"), 16) if isinstance(log.get("blockNumber"), str) else log.get("blockNumber", 0),
        "source_event": "PairCreated",
    }


def parse_v3_pool_created(log: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    topics = log.get("topics") or []
    if len(topics) < 4:
        return None
    data_hex = (log.get("data") or "").replace("0x", "")
    if len(data_hex) < 128:
        return None

    token0 = ("0x" + topics[1][-40:]).lower()
    token1 = ("0x" + topics[2][-40:]).lower()
    fee = int(topics[3], 16)
    raw_tick_spacing = bytes.fromhex(data_hex[0:64])
    tick_spacing = int.from_bytes(raw_tick_spacing, "big", signed=True)
    pool_addr = ("0x" + data_hex[88:128]).lower()
    factory = (log.get("address") or "").lower()

    return {
        "pool": pool_addr,
        "token0": token0,
        "token1": token1,
        "fee": fee,
        "tickSpacing": tick_spacing,
        "factory": factory,
        "venue": "v3",
        "is_v2": False,
        "is_v3": True,
        "is_v4": False,
        "block_number": int(log.get("blockNumber", "0x0"), 16) if isinstance(log.get("blockNumber"), str) else log.get("blockNumber", 0),
        "source_event": "PoolCreated",
    }


def parse_v4_initialize(log: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    topics = log.get("topics") or []
    if len(topics) < 2:
        return None
    data_hex = (log.get("data") or "").replace("0x", "")
    if len(data_hex) < 448:
        return None

    pool_id = topics[1].lower()
    currency0 = ("0x" + data_hex[24:64]).lower()
    currency1 = ("0x" + data_hex[88:128]).lower()
    fee = int(data_hex[128:192], 16)
    raw_tick_spacing = bytes.fromhex(data_hex[192:256])
    tick_spacing = int.from_bytes(raw_tick_spacing, "big", signed=True)
    hooks = ("0x" + data_hex[280:320]).lower()
    sqrt_price_x96 = int(data_hex[320:384], 16)
    raw_tick = bytes.fromhex(data_hex[384:448])
    tick = int.from_bytes(raw_tick, "big", signed=True)

    return {
        "pool": pool_id,
        "pool_id": pool_id,
        "token0": currency0,
        "token1": currency1,
        "fee": fee,
        "tickSpacing": tick_spacing,
        "hooks": hooks,
        "initial_sqrt_price_x96": sqrt_price_x96,
        "initial_tick": tick,
        "factory": (log.get("address") or "").lower(),
        "venue": "v4",
        "is_v2": False,
        "is_v3": False,
        "is_v4": True,
        "block_number": int(log.get("blockNumber", "0x0"), 16) if isinstance(log.get("blockNumber"), str) else log.get("blockNumber", 0),
        "source_event": "Initialize",
    }


def extract_universe_from_logs(logs: Iterable[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """
    Scans logs and aggregates discovered pools.
    Keyed by pool address (V2, V3) or pool_id (V4).
    """
    universe: Dict[str, Dict[str, Any]] = {}

    for log in logs:
        topics = log.get("topics") or []
        if not topics:
            continue
        t0 = topics[0].lower()

        if t0 == TOPIC_V2_PAIR_CREATED.lower():
            info = parse_v2_pair_created(log)
            if info:
                universe[info["pool"]] = info
        elif t0 == TOPIC_V3_POOL_CREATED.lower():
            info = parse_v3_pool_created(log)
            if info:
                universe[info["pool"]] = info
        elif t0 == TOPIC_V4_INITIALIZE.lower():
            info = parse_v4_initialize(log)
            if info:
                universe[info["pool"]] = info

    return universe


def iter_logs_from_shards(shards_dir: Path) -> Iterable[Dict[str, Any]]:
    """Iterates through all gzip or uncompressed jsonl files in shards_dir."""
    shards_dir = Path(shards_dir)
    files = sorted(shards_dir.glob("logs_*.jsonl.gz"))
    if not files:
        files = sorted(shards_dir.glob("logs_*.jsonl"))

    for fpath in files:
        opener = gzip.open if fpath.suffix == ".gz" else open
        with opener(fpath, "rt", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    yield json.loads(line)


def compare_universe_with_registry(
    universe: Dict[str, Dict[str, Any]],
    registry_file: Optional[Path] = None,
    registry_data: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Compares the discovered universe against a registry file / dict.
    Returns comparison stats and list of uncovered pools.
    """
    if registry_data is None and registry_file and registry_file.exists():
        with open(registry_file, "r", encoding="utf-8") as f:
            registry_data = json.load(f)

    reg_pools = {}
    if isinstance(registry_data, dict):
        reg_pools = registry_data.get("pools", registry_data)
        if not isinstance(reg_pools, dict):
            reg_pools = {}

    reg_keys = {str(k).lower() for k in reg_pools.keys()}

    total_pools = len(universe)
    covered_pools: List[str] = []
    uncovered_pools: List[Dict[str, Any]] = []

    by_venue_universe = {"v2": 0, "v3": 0, "v4": 0}
    by_venue_covered = {"v2": 0, "v3": 0, "v4": 0}

    for pool_key, meta in universe.items():
        venue = meta.get("venue", "unknown")
        if venue in by_venue_universe:
            by_venue_universe[venue] += 1

        if pool_key.lower() in reg_keys:
            covered_pools.append(pool_key)
            if venue in by_venue_covered:
                by_venue_covered[venue] += 1
        else:
            uncovered_pools.append(meta)

    coverage_rate = (len(covered_pools) / total_pools) if total_pools > 0 else 0.0

    return {
        "universe_total_pools": total_pools,
        "universe_by_venue": by_venue_universe,
        "registry_covered_count": len(covered_pools),
        "registry_covered_by_venue": by_venue_covered,
        "uncovered_count": len(uncovered_pools),
        "coverage_rate": round(coverage_rate, 4),
        "coverage_percentage": f"{coverage_rate * 100:.2f}%",
        "uncovered_pools": uncovered_pools,
    }


def parse_args():
    parser = argparse.ArgumentParser(description="Build and compare full-chain pool universe")
    parser.add_argument("--shards-dir", type=Path, required=True, help="Directory containing shard jsonl files")
    parser.add_argument("--registry", type=Path, default=Path("data/pool_registry.json"), help="Production registry JSON path")
    parser.add_argument("--out", type=Path, default=Path("reports/universe_comparison.json"), help="Output report JSON path")
    return parser.parse_args()


def main():
    args = parse_args()
    print(f"[*] Scanning shards in {args.shards_dir}...")
    universe = extract_universe_from_logs(iter_logs_from_shards(args.shards_dir))
    print(f"[*] Discovered {len(universe)} pools from factory events.")

    report = compare_universe_with_registry(
        universe=universe,
        registry_file=args.registry,
    )
    print(f"[*] Registry Coverage: {report['coverage_percentage']} ({report['registry_covered_count']}/{report['universe_total_pools']})")
    print(f"    - V2: {report['registry_covered_by_venue']['v2']}/{report['universe_by_venue']['v2']}")
    print(f"    - V3: {report['registry_covered_by_venue']['v3']}/{report['universe_by_venue']['v3']}")
    print(f"    - V4: {report['registry_covered_by_venue']['v4']}/{report['universe_by_venue']['v4']}")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    print(f"[✓] Saved comparison report to {args.out}")


if __name__ == "__main__":
    main()
