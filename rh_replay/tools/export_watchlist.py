#!/usr/bin/env python3
"""
export_watchlist.py - Watchlist, fee, and pair index exporter for rh_replay (P1-C).

Calls the EXACT same functions that tools/hotpath_oracle/oracle_dump.py calls,
building the watchlist, fee resolutions, usd volumes, and pair index, and serializes
them to a JSON file consumed by the Rust rh_replay binary.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.shadow.pool_watchlist import build_runtime_watchlist  # noqa: E402
from tools.shadow.hook_policy import EMPTY, load_hook_policy  # noqa: E402
from tools.shadow.v4_hook_models import V4HookModelRegistry, parse_v4_hook_models  # noqa: E402
from tools.v2_quote_adapter import load_v2_fee_table  # noqa: E402
from tools.shadow.pipeline import build_pair_index, fee_bps_for  # noqa: E402
import tools.rh_tax_probe_cache as tax_cache_mod  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Export watchlist, fee table, and pair index for rh_replay.")
    p.add_argument("--registry-file", type=Path, required=True, help="Path to pool registry JSON file.")
    p.add_argument("--liquidity-state-file", type=Path, required=True, help="Path to liquidity state JSON file.")
    p.add_argument("--out", type=Path, required=True, help="Output JSON path for exported watchlist.")
    p.add_argument("--watchlist-mode", choices=["arb-pairs", "all"], default="arb-pairs")
    p.add_argument("--exclude-hooked-v4", action="store_true", default=False)
    p.add_argument("--require-tax-cache", action="store_true", default=False)
    p.add_argument("--tax-cache-file", type=Path, default=None)
    p.add_argument("--pair-persistence-file", type=Path, default=None)
    p.add_argument("--min-pool-usd-volume", type=float, default=1000.0)
    p.add_argument(
        "--v3-onchain-fee-venues",
        type=str,
        default="ramses_v3,other_v3_factory_0x1ac9db4a",
    )
    p.add_argument("--v4-hook-allowlist", type=Path, default=None)
    p.add_argument("--v4-hook-models", type=str, default="")
    return p


def export_watchlist(args: argparse.Namespace) -> None:
    tax_cache_file = args.tax_cache_file if args.tax_cache_file is not None else tax_cache_mod.DEFAULT_CACHE_FILE
    tax_probe_cache = tax_cache_mod.load_cache(tax_cache_file)
    tax_cache_info = tax_cache_mod.inspect_cache(tax_cache_file, cache=tax_probe_cache)
    tax_cache_missing_or_empty = bool(tax_cache_info["missing_or_empty"])
    if tax_cache_missing_or_empty and args.require_tax_cache:
        raise SystemExit(f"FATAL: --require-tax-cache is set but cache is missing/empty: {tax_cache_info['resolved_path']}")

    v4_hook_models_raw = getattr(args, "v4_hook_models", "") or ""
    enabled_hook_models = parse_v4_hook_models(v4_hook_models_raw) if v4_hook_models_raw else None
    _hook_model_registry = V4HookModelRegistry(enabled_hook_models) if enabled_hook_models else None
    hook_policy = load_hook_policy(args.v4_hook_allowlist) if getattr(args, "v4_hook_allowlist", None) is not None else EMPTY

    watchlist, _watchlist_report = build_runtime_watchlist(
        args.registry_file,
        args.liquidity_state_file,
        args.min_pool_usd_volume,
        watchlist_mode=args.watchlist_mode,
        exclude_hooked_v4=args.exclude_hooked_v4,
        policy=hook_policy,
        hook_models=enabled_hook_models,
    )

    v2_fee_table = load_v2_fee_table()
    pair_index = build_pair_index(watchlist)

    v3_venues_raw = getattr(args, "v3_onchain_fee_venues", "") or ""
    v3_venues = [v.strip().lower() for v in str(v3_venues_raw).split(",") if v.strip()]

    # Serialize pools map with fields required by rh_core::types::PoolMeta and detect::judge_pair
    pools_data: Dict[str, Dict[str, Any]] = {}
    for pool_key, meta in watchlist.items():
        fee_res = fee_bps_for(meta, v2_fee_table)
        pools_data[pool_key] = {
            "pool": pool_key,
            "token0": meta.get("token0"),
            "token1": meta.get("token1"),
            "fee": meta.get("fee"),
            "is_v3": bool(meta.get("is_v3", False)),
            "is_v4": bool(meta.get("is_v4", False)),
            "tick_spacing": meta.get("tickSpacing") or meta.get("tick_spacing"),
            "hooks": meta.get("hooks"),
            "usd_volume": float(meta.get("usd_volume", 0.0) or 0.0),
            "usd_volume_hex": float(meta.get("usd_volume", 0.0) or 0.0).hex(),
            "factory": meta.get("factory"),
            "fee_bps": float(fee_res.fee_bps) if fee_res.ok else 0.0,
            "fee_bps_hex": float(fee_res.fee_bps).hex() if fee_res.ok else "0x0.0p+0",
            "fee_ok": fee_res.ok,
            "fee_status": fee_res.fee_status,
            "venue": meta.get("venue"),
        }

    # Order-preserving pair index
    pair_index_list: List[Dict[str, Any]] = []
    for pair, pool_keys in pair_index.items():
        pair_index_list.append({
            "pair": [pair[0], pair[1]],
            "pools": pool_keys,
        })

    payload = {
        "_meta": {
            "total_pools": len(pools_data),
            "total_pairs": len(pair_index_list),
            "watchlist_mode": args.watchlist_mode,
            "exclude_hooked_v4": args.exclude_hooked_v4,
            "min_pool_usd_volume": args.min_pool_usd_volume,
        },
        "v3_onchain_fee_venues": v3_venues,
        "pools": pools_data,
        "pair_index": pair_index_list,
    }

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, sort_keys=True)
    print(f"Exported {len(pools_data)} pools and {len(pair_index_list)} pairs to {args.out}")


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        export_watchlist(args)
        return 0
    except Exception as e:
        print(f"[!] ERROR: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
