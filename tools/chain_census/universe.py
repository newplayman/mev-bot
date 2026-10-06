#!/usr/bin/env python3
"""
tools/chain_census/universe.py: Construct full-chain pool universe from on-chain factory & initialization events.
Conforms strictly to:
- Uniswap V4 Initialize authentic ABI parsing:
  - currency0 / currency1 are indexed (topics[2] / topics[3]).
  - data consists of 5 words (fee, tickSpacing, hooks, sqrtPriceX96, tick).
  - strictly verifies keccak256(abi.encode(PoolKey)) == poolId.
- V2 factory fee resolution:
  - reads factory fee rate from config/v2_fee_table.toml; unlisted factory fees set to None
    and flagged as excluded_fee_unknown.
  - filters out events from unknown factories (from config/contracts.toml/registry).
- Registry comparison:
  - V4_UNRESOLVED pools are NOT counted as covered.
  - missing or malformed registry/whitelist files raise errors (never silently 0%).
  - compares against production whitelist if provided.
- Shard traversal:
  - files sorted strictly by numeric start block, not lexicographical string order.
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

try:
    import tomllib
except ImportError:
    import tomli as tomllib  # type: ignore

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from Crypto.Hash import keccak


def compute_keccak_topic(signature: str) -> str:
    k = keccak.new(digest_bits=256)
    k.update(signature.encode("utf-8"))
    return "0x" + k.hexdigest()


TOPIC_V2_PAIR_CREATED = compute_keccak_topic("PairCreated(address,address,address,uint256)")
TOPIC_V3_POOL_CREATED = compute_keccak_topic("PoolCreated(address,address,uint24,int24,address)")
TOPIC_V4_INITIALIZE = compute_keccak_topic("Initialize(bytes32,address,address,uint24,int24,address,uint160,int24)")


def encode_pool_key(currency0: str, currency1: str, fee: int, tick_spacing: int, hooks: str) -> bytes:
    """Encodes Uniswap V4 PoolKey: abi.encode(address,address,uint24,int24,address)."""
    c0_bytes = bytes.fromhex(currency0.lower().replace("0x", "").zfill(64))
    c1_bytes = bytes.fromhex(currency1.lower().replace("0x", "").zfill(64))
    fee_bytes = fee.to_bytes(32, "big", signed=False)
    tick_bytes = tick_spacing.to_bytes(32, "big", signed=True)
    hooks_bytes = bytes.fromhex(hooks.lower().replace("0x", "").zfill(64))
    return c0_bytes + c1_bytes + fee_bytes + tick_bytes + hooks_bytes


def compute_pool_id(currency0: str, currency1: str, fee: int, tick_spacing: int, hooks: str) -> str:
    """Computes bytes32 poolId = keccak256(abi.encode(PoolKey))."""
    k = keccak.new(digest_bits=256)
    k.update(encode_pool_key(currency0, currency1, fee, tick_spacing, hooks))
    return "0x" + k.hexdigest()


def load_v2_fee_table(v2_fee_path: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    """Loads V2 factory fee table from config/v2_fee_table.toml."""
    path = v2_fee_path or (ROOT / "config" / "v2_fee_table.toml")
    if not path.exists():
        return {}
    with open(path, "rb") as f:
        data = tomllib.load(f)
    factories = data.get("factories", {})
    return {str(k).lower(): v for k, v in factories.items()}


def load_known_factories(contracts_toml_path: Optional[Path] = None) -> Set[str]:
    """Loads known V2/V3/V4 factories from config/contracts.toml."""
    path = contracts_toml_path or (ROOT / "config" / "contracts.toml")
    known: Set[str] = set()
    if not path.exists():
        return known
    with open(path, "rb") as f:
        data = tomllib.load(f)
    protocols = data.get("protocols", {})
    for p_name, p_data in protocols.items():
        if isinstance(p_data, dict):
            for k, v in p_data.items():
                if ("factory" in k or "manager" in k) and isinstance(v, str) and v.startswith("0x"):
                    known.add(v.lower())
    # Also load factories from v2_fee_table.toml
    v2_fees = load_v2_fee_table()
    known.update(v2_fees.keys())
    return known


def parse_v2_pair_created(
    log: Dict[str, Any],
    v2_fee_table: Optional[Dict[str, Any]] = None,
    known_factories: Optional[Set[str]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Parses V2 PairCreated event.
    Looks up fee rate from v2_fee_table; fee is None if factory fee is unknown.
    Flags events from unknown factories.
    """
    topics = log.get("topics") or []
    if len(topics) < 3:
        return None
    data_hex = (log.get("data") or "").replace("0x", "")
    if len(data_hex) < 64:
        return None

    factory = (log.get("address") or "").lower()
    is_known_factory = True
    if known_factories is not None and factory not in known_factories:
        is_known_factory = False

    token0 = ("0x" + topics[1][-40:]).lower()
    token1 = ("0x" + topics[2][-40:]).lower()
    pool_addr = ("0x" + data_hex[24:64]).lower()

    fee_pips: Optional[int] = None
    if v2_fee_table is not None:
        factory_entry = v2_fee_table.get(factory)
        if factory_entry and "fee_numerator" in factory_entry and "fee_denominator" in factory_entry:
            fn = factory_entry["fee_numerator"]
            fd = factory_entry["fee_denominator"]
            fee_pips = int(round(fn / fd * 1_000_000))
    else:
        fee_pips = None

    bn = int(log.get("blockNumber", "0x0"), 16) if isinstance(log.get("blockNumber"), str) else log.get("blockNumber", 0)

    return {
        "pool": pool_addr,
        "token0": token0,
        "token1": token1,
        "fee": fee_pips,
        "factory": factory,
        "venue": "v2",
        "is_v2": True,
        "is_v3": False,
        "is_v4": False,
        "is_known_factory": is_known_factory,
        "excluded_fee_unknown": (fee_pips is None),
        "block_number": bn,
        "source_event": "PairCreated",
    }


def parse_v3_pool_created(log: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Parses V3 PoolCreated event."""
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
    bn = int(log.get("blockNumber", "0x0"), 16) if isinstance(log.get("blockNumber"), str) else log.get("blockNumber", 0)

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
        "is_known_factory": True,
        "excluded_fee_unknown": False,
        "block_number": bn,
        "source_event": "PoolCreated",
    }


def parse_v4_initialize(log: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Parses Uniswap V4 Initialize event log conforming to authentic ABI:
    Initialize(bytes32 indexed id, address indexed currency0, address indexed currency1,
               uint24 fee, int24 tickSpacing, address hooks, uint160 sqrtPriceX96, int24 tick)
    Strictly verifies keccak256(abi.encode(PoolKey)) == poolId.
    """
    topics = log.get("topics") or []
    if len(topics) < 4:
        return None

    pool_id = topics[1].lower()
    currency0 = ("0x" + topics[2][-40:]).lower()
    currency1 = ("0x" + topics[3][-40:]).lower()

    data_hex = (log.get("data") or "").replace("0x", "")
    if len(data_hex) < 320:  # 5 words * 64 chars = 320 hex chars
        return None

    raw_data = bytes.fromhex(data_hex[:320])
    fee = int.from_bytes(raw_data[0:32], "big", signed=False)
    tick_spacing = int.from_bytes(raw_data[32:64], "big", signed=True)
    hooks = ("0x" + raw_data[64:96][-20:].hex()).lower()
    sqrt_price_x96 = int.from_bytes(raw_data[96:128], "big", signed=False)
    tick = int.from_bytes(raw_data[128:160], "big", signed=True)

    # Verify keccak256(abi.encode(PoolKey)) == poolId
    expected_id = compute_pool_id(currency0, currency1, fee, tick_spacing, hooks)
    if expected_id.lower() != pool_id.lower():
        raise ValueError(
            f"V4 Initialize PoolKey mismatch: computed {expected_id} != logged {pool_id}"
        )

    factory = (log.get("address") or "").lower()
    bn = int(log.get("blockNumber", "0x0"), 16) if isinstance(log.get("blockNumber"), str) else log.get("blockNumber", 0)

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
        "factory": factory,
        "venue": "v4",
        "is_v2": False,
        "is_v3": False,
        "is_v4": True,
        "is_known_factory": True,
        "excluded_fee_unknown": False,
        "block_number": bn,
        "source_event": "Initialize",
    }


def extract_universe_from_logs(
    logs: Iterable[Dict[str, Any]],
    v2_fee_table: Optional[Dict[str, Any]] = None,
    known_factories: Optional[Set[str]] = None,
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Any]]:
    """
    Scans logs and aggregates discovered pools.
    Separates out unknown factory events and pools with unknown fees.
    Returns (universe, meta_stats).
    """
    if v2_fee_table is None:
        v2_fee_table = load_v2_fee_table()
    if known_factories is None:
        known_factories = load_known_factories()

    universe: Dict[str, Dict[str, Any]] = {}
    unknown_factory_events: List[Dict[str, Any]] = []
    excluded_fee_unknown_pools: List[Dict[str, Any]] = []

    for log in logs:
        topics = log.get("topics") or []
        if not topics:
            continue
        t0 = topics[0].lower()

        if t0 == TOPIC_V2_PAIR_CREATED.lower():
            info = parse_v2_pair_created(log, v2_fee_table=v2_fee_table, known_factories=known_factories)
            if info:
                if not info["is_known_factory"]:
                    unknown_factory_events.append(info)
                    continue
                if info["excluded_fee_unknown"]:
                    excluded_fee_unknown_pools.append(info)
                universe[info["pool"]] = info
        elif t0 == TOPIC_V3_POOL_CREATED.lower():
            info = parse_v3_pool_created(log)
            if info:
                universe[info["pool"]] = info
        elif t0 == TOPIC_V4_INITIALIZE.lower():
            info = parse_v4_initialize(log)
            if info:
                universe[info["pool"]] = info

    stats = {
        "total_discovered": len(universe),
        "unknown_factory_events_count": len(unknown_factory_events),
        "excluded_fee_unknown_count": len(excluded_fee_unknown_pools),
        "excluded_fee_unknown_pools": [p["pool"] for p in excluded_fee_unknown_pools],
    }

    return universe, stats


def _log_key(log: Dict[str, Any]) -> Optional[Tuple[int, int]]:
    def h(v):
        if isinstance(v, int) and not isinstance(v, bool):
            return v
        try:
            return int(v, 16)
        except (TypeError, ValueError):
            return None
    b, i = h(log.get("blockNumber")), h(log.get("logIndex"))
    return (b, i) if b is not None and i is not None else None


def iter_logs_from_shards(shards_dir: Path) -> Iterable[Dict[str, Any]]:
    """
    Iterates through shards strictly sorted by start block number (not string order).
    Logs are de-duplicated by (blockNumber, logIndex): after a stop-file run a partial shard
    (logs_1000_1299) may coexist with the later full shard (logs_1000_1999) covering the same blocks.
    Logs without both fields are yielded as is.
    """
    shards_dir = Path(shards_dir)

    def _range(p: Path) -> Tuple[int, int]:
        m = re.search(r"logs_(\d+)_(\d+)", p.name)
        return (int(m.group(1)), int(m.group(2))) if m else (0, 0)

    gz_files = sorted(shards_dir.glob("logs_*.jsonl.gz"), key=lambda p: (_range(p)[0], -_range(p)[1]))
    files = gz_files if gz_files else sorted(shards_dir.glob("logs_*.jsonl"), key=lambda p: (_range(p)[0], -_range(p)[1]))

    seen: set = set()
    for fpath in files:
        start = _range(fpath)[0]
        seen = {k for k in seen if k[0] >= start}   # keys of earlier, non-overlapping blocks can never repeat
        opener = gzip.open if fpath.suffix == ".gz" else open
        with opener(fpath, "rt", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                log = json.loads(line)
                k = _log_key(log)
                if k is not None:
                    if k in seen:
                        continue
                    seen.add(k)
                yield log


def compare_universe_with_registry(
    universe: Dict[str, Dict[str, Any]],
    registry_file: Optional[Path] = None,
    registry_data: Optional[Dict[str, Any]] = None,
    whitelist_file: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Compares discovered universe against registry and production whitelist:
    - Raises error if registry/whitelist file is missing or invalid.
    - Pools with status == 'V4_UNRESOLVED' are not counted as covered.
    """
    if registry_data is None:
        if registry_file is None:
            raise ValueError("Either registry_data or registry_file must be provided.")
        registry_file = Path(registry_file)
        if not registry_file.exists():
            raise FileNotFoundError(f"Registry file not found: {registry_file}")
        try:
            with open(registry_file, "r", encoding="utf-8") as f:
                registry_data = json.load(f)
        except Exception as e:
            raise ValueError(f"Failed to parse registry JSON from {registry_file}: {e}") from e

    reg_pools = {}
    if isinstance(registry_data, dict):
        reg_pools = registry_data.get("pools", registry_data)
        if not isinstance(reg_pools, dict):
            raise ValueError(f"Invalid registry data format: pools must be a dict, got {type(reg_pools)}")

    # Resolved pool keys in registry (exclude V4_UNRESOLVED)
    resolved_reg_keys = set()
    for k, meta in reg_pools.items():
        if isinstance(meta, dict):
            status = str(meta.get("status", "")).upper()
            if status != "V4_UNRESOLVED":
                resolved_reg_keys.add(str(k).lower())
        else:
            resolved_reg_keys.add(str(k).lower())

    # Whitelist pools if provided
    whitelist_keys: Set[str] = set()
    if whitelist_file is not None:
        wl_path = Path(whitelist_file)
        if not wl_path.exists():
            raise FileNotFoundError(f"Whitelist file not found: {wl_path}")
        try:
            if wl_path.suffix == ".toml":
                with open(wl_path, "rb") as f:
                    wl_data = tomllib.load(f)
            else:
                with open(wl_path, "r", encoding="utf-8") as f:
                    wl_data = json.load(f)
            wl_raw = wl_data.get("whitelist", wl_data.get("pools", wl_data))
            if isinstance(wl_raw, list):
                whitelist_keys = {str(x).lower() for x in wl_raw}
            elif isinstance(wl_raw, dict):
                whitelist_keys = {str(k).lower() for k in wl_raw.keys()}
        except Exception as e:
            raise ValueError(f"Failed to parse whitelist file {wl_path}: {e}") from e

    total_pools = len(universe)
    covered_pools: List[str] = []
    uncovered_pools: List[Dict[str, Any]] = []
    whitelisted_pools: List[str] = []

    by_venue_universe = {"v2": 0, "v3": 0, "v4": 0}
    by_venue_covered = {"v2": 0, "v3": 0, "v4": 0}

    for pool_key, meta in universe.items():
        venue = meta.get("venue", "unknown")
        if venue in by_venue_universe:
            by_venue_universe[venue] += 1

        pk_lower = pool_key.lower()
        if pk_lower in resolved_reg_keys:
            covered_pools.append(pool_key)
            if venue in by_venue_covered:
                by_venue_covered[venue] += 1
        else:
            uncovered_pools.append(meta)

        if pk_lower in whitelist_keys:
            whitelisted_pools.append(pool_key)

    coverage_rate = (len(covered_pools) / total_pools) if total_pools > 0 else 0.0
    whitelist_coverage_rate = (len(whitelisted_pools) / total_pools) if total_pools > 0 else 0.0

    return {
        "universe_total_pools": total_pools,
        "universe_by_venue": by_venue_universe,
        "registry_covered_count": len(covered_pools),
        "registry_covered_by_venue": by_venue_covered,
        "uncovered_count": len(uncovered_pools),
        "coverage_rate": round(coverage_rate, 4),
        "coverage_percentage": f"{coverage_rate * 100:.2f}%",
        "whitelist_covered_count": len(whitelisted_pools),
        "whitelist_coverage_rate": round(whitelist_coverage_rate, 4),
        "uncovered_pools": uncovered_pools,
    }


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Build and compare full-chain pool universe")
    parser.add_argument("--shards-dir", type=Path, required=True, help="Directory containing shard jsonl files")
    parser.add_argument("--registry", type=Path, default=None, help="Production registry JSON path")
    parser.add_argument("--whitelist", type=Path, default=None, help="Production pool whitelist path")
    parser.add_argument("--out", type=Path, default=Path("reports/universe_comparison.json"), help="Output report JSON path")
    return parser.parse_args(argv)


def main():
    args = parse_args()
    print(f"[*] Scanning shards in {args.shards_dir}...")
    universe, stats = extract_universe_from_logs(iter_logs_from_shards(args.shards_dir))
    print(f"[*] Discovered {len(universe)} pools from factory events (excluded {stats['excluded_fee_unknown_count']} unknown fee).")

    if args.registry:
        report = compare_universe_with_registry(
            universe=universe,
            registry_file=args.registry,
            whitelist_file=args.whitelist,
        )
        print(f"[*] Registry Coverage: {report['coverage_percentage']} ({report['registry_covered_count']}/{report['universe_total_pools']})")
        print(f"    - V2: {report['registry_covered_by_venue']['v2']}/{report['universe_by_venue']['v2']}")
        print(f"    - V3: {report['registry_covered_by_venue']['v3']}/{report['universe_by_venue']['v3']}")
        print(f"    - V4: {report['registry_covered_by_venue']['v4']}/{report['universe_by_venue']['v4']}")
    else:
        report = {
            "universe_total_pools": len(universe),
            "stats": stats,
            "universe": universe,
        }

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    print(f"[✓] Saved universe report to {args.out}")


if __name__ == "__main__":
    main()
