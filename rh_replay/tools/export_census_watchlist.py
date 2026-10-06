#!/usr/bin/env python3
"""
export_census_watchlist.py - CENSUS-ONLY watchlist exporter for rh_replay / rh-engine shadow --record-all.

Takes the pool registry + liquidity state (same inputs as export_watchlist.py) and a JSON list of
pools that were actually ACTIVE (had Swap/Sync logs) in a window:

    {"v2sync": [addr...], "v4swap": [poolId...], "v3like": [addr...]}

and writes a watchlist with the SAME format as the production export. The production exporter is
reused (imported and called), not copied: this script only narrows the registry/liquidity inputs to the
active pools, runs `export_watchlist.export_watchlist` (arb-pairs pruning, hooked handling, fee
resolution, serialization), drops pools whose fee cannot be resolved and re-runs once so orphaned pairs
are pruned consistently. Every dropped category is counted in `_meta.census`.

Defaults differ from production on purpose: hooked V4 pools are INCLUDED, min pool USD volume is 0.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Set

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
for _p in (str(HERE), str(ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import export_watchlist as ew  # noqa: E402  (reuse, do not copy)
from tools.shadow.pool_watchlist import (  # noqa: E402
    build_runtime_watchlist,
    is_pricing_reference_pool,
)

ACTIVE_KEYS = ("v2sync", "v4swap", "v3like")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Export the CENSUS watchlist (active pools only).")
    p.add_argument("--registry-file", type=Path, required=True)
    p.add_argument("--liquidity-state-file", type=Path, required=True)
    p.add_argument("--active-pools", type=Path, required=True,
                   help='JSON {"v2sync":[...],"v4swap":[...],"v3like":[...]}')
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--include-hooked", action=argparse.BooleanOptionalAction, default=True,
                   help="keep hooked V4 pools (default on; census ranks them as hook_unmodeled)")
    p.add_argument("--min-pool-usd-volume", type=float, default=0.0)
    p.add_argument("--max-siblings-per-pair", type=int, default=8,
                   help="max silent same-pair sibling pools (registry RESOLVED) added per pair, by usd_volume desc")
    p.add_argument("--max-pools", type=int, default=20000,
                   help="global cap on active+sibling pools; lowest-volume siblings dropped first, never active pools")
    p.add_argument("--no-pricing-refs", action="store_true", default=False,
                   help="do not add WETH/USDG|USDC pricing-reference pools that are not in the active list")
    p.add_argument("--v3-onchain-fee-venues", type=str, default="ramses_v3,other_v3_factory_0x1ac9db4a")
    return p


def load_active(path: Path) -> Dict[str, Set[str]]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    out: Dict[str, Set[str]] = {}
    for k in ACTIVE_KEYS:
        out[k] = {str(a).strip().lower() for a in (raw.get(k) or []) if str(a).strip()}
    return out


def _export(registry: Dict[str, Any], liquidity: Dict[str, Any], keys: Set[str], vol_floor: float,
            include_hooked: bool, v3_venues: str, workdir: Path, tag: str) -> Dict[str, Any]:
    """Write the narrowed registry/liquidity, call the production exporter, return its payload."""
    reg = dict(registry)
    reg["pools"] = {k: v for k, v in registry.get("pools", {}).items() if k.lower() in keys}
    liq = dict(liquidity)
    pv = dict(liquidity.get("pool_usd_volume", {}))
    for k in keys:
        if pv.get(k) is None:
            pv[k] = 0.0  # active pool without a volume entry: keep it (volume floor is census-0)
    liq["pool_usd_volume"] = {k: v for k, v in pv.items() if k in keys}
    reg_p = workdir / f"registry_{tag}.json"
    liq_p = workdir / f"liquidity_{tag}.json"
    out_p = workdir / f"watchlist_{tag}.json"
    reg_p.write_text(json.dumps(reg), encoding="utf-8")
    liq_p.write_text(json.dumps(liq), encoding="utf-8")
    argv = ["--registry-file", str(reg_p), "--liquidity-state-file", str(liq_p), "--out", str(out_p),
            "--watchlist-mode", "arb-pairs", "--min-pool-usd-volume", str(vol_floor),
            "--v3-onchain-fee-venues", v3_venues]
    if not include_hooked:
        argv.append("--exclude-hooked-v4")
    ew.export_watchlist(ew.build_parser().parse_args(argv))
    return json.loads(out_p.read_text(encoding="utf-8"))


def export_census_watchlist(args: argparse.Namespace) -> Dict[str, Any]:
    registry = json.loads(Path(args.registry_file).read_text(encoding="utf-8"))
    liquidity = json.loads(Path(args.liquidity_state_file).read_text(encoding="utf-8"))
    active = load_active(args.active_pools)
    active_all: Set[str] = set().union(*active.values())

    reg_pools = {k.lower(): v for k, v in registry.get("pools", {}).items()}
    not_in_registry = sorted(a for a in active_all if a not in reg_pools)
    not_resolved = sorted(a for a in active_all if a in reg_pools and reg_pools[a].get("status") != "RESOLVED")
    candidates: Set[str] = {a for a in active_all if a in reg_pools and reg_pools[a].get("status") == "RESOLVED"}
    pv = liquidity.get("pool_usd_volume", {})
    no_volume_filled_zero = sum(1 for a in candidates if pv.get(a) is None)
    below_volume = sum(1 for a in candidates if pv.get(a) is not None and pv[a] < args.min_pool_usd_volume)

    # ---- F4: add same-pair sibling pools that were silent in the sampling window
    from tools.radar_full_scanner import normalize_token_addr  # noqa: E402

    def _pair(meta: Dict[str, Any]):
        t0 = normalize_token_addr(meta.get("token0", ""))
        t1 = normalize_token_addr(meta.get("token1", ""))
        return (min(t0, t1), max(t0, t1))

    active_pairs = {_pair(reg_pools[a]) for a in candidates}
    by_pair: Dict[Any, List[str]] = {}
    for k, meta in reg_pools.items():
        if meta.get("status") != "RESOLVED" or k in candidates:
            continue
        pr = _pair(meta)
        if pr in active_pairs:
            by_pair.setdefault(pr, []).append(k)

    def _vol(k: str) -> float:
        v = pv.get(k)
        return float(v) if v is not None else 0.0

    siblings: List[str] = []
    siblings_capped_per_pair = 0
    for pr, ks in by_pair.items():
        ks.sort(key=lambda k: (-_vol(k), k))
        keep = ks[: max(0, args.max_siblings_per_pair)]
        siblings_capped_per_pair += len(ks) - len(keep)
        siblings.extend(keep)
    siblings_capped_global = 0
    room = max(0, args.max_pools - len(candidates))
    if len(siblings) > room:
        siblings.sort(key=lambda k: (-_vol(k), k))  # highest volume first; the tail is dropped
        siblings_capped_global = len(siblings) - room
        siblings = siblings[:room]
    sibling_set = set(siblings)
    active_in_registry = len(candidates)
    candidates = candidates | sibling_set

    pricing_refs_added = 0
    if not args.no_pricing_refs:
        for k, meta in reg_pools.items():
            if k in candidates or meta.get("status") != "RESOLVED" or pv.get(k) is None:
                continue
            if is_pricing_reference_pool(meta):
                candidates.add(k)
                pricing_refs_added += 1

    with tempfile.TemporaryDirectory(prefix="census_wl_") as td:
        workdir = Path(td)
        # Dropped-by-pruning breakdown comes straight from the production watchlist builder's report.
        reg_n = dict(registry)
        reg_n["pools"] = {k: v for k, v in registry.get("pools", {}).items() if k.lower() in candidates}
        liq_n = dict(liquidity)
        liq_n["pool_usd_volume"] = {k: (pv.get(k) if pv.get(k) is not None else 0.0) for k in candidates}
        (workdir / "r.json").write_text(json.dumps(reg_n), encoding="utf-8")
        (workdir / "l.json").write_text(json.dumps(liq_n), encoding="utf-8")
        _wl, report = build_runtime_watchlist(
            workdir / "r.json", workdir / "l.json", args.min_pool_usd_volume,
            watchlist_mode="arb-pairs", exclude_hooked_v4=not args.include_hooked)
        prune = report.get("prune") or {}

        payload1 = _export(registry, liquidity, candidates, args.min_pool_usd_volume,
                           args.include_hooked, args.v3_onchain_fee_venues, workdir, "p1")
        fee_bad = sorted(k for k, m in payload1["pools"].items() if not m.get("fee_ok"))
        payload = payload1
        if fee_bad:
            payload = _export(registry, liquidity, candidates - set(fee_bad), args.min_pool_usd_volume,
                              args.include_hooked, args.v3_onchain_fee_venues, workdir, "p2")

    final_keys = set(payload["pools"])
    census: Dict[str, Any] = {
        "active_in": len(active_all),
        "active_in_registry": active_in_registry,
        "siblings_added": len(sibling_set),
        "siblings_capped_per_pair": siblings_capped_per_pair,
        "siblings_capped_global": siblings_capped_global,
        "max_siblings_per_pair": args.max_siblings_per_pair,
        "max_pools": args.max_pools,
        "active_pools_total": len(active_all),
        "active_by_kind": {k: len(v) for k, v in active.items()},
        "dropped_not_in_registry": len(not_in_registry),
        "dropped_registry_not_resolved": len(not_resolved),
        "dropped_below_min_volume": below_volume,
        "volume_missing_filled_zero": no_volume_filled_zero,
        "pricing_ref_pools_added": pricing_refs_added,
        "dropped_hooked_v4": int(report.get("hooked_v4_removed_count", 0)),
        "dropped_single_pool_pair": int(prune.get("pools_dropped_single_pool_pair", 0)),
        "dropped_unpriceable_pair": int(prune.get("pools_dropped_unpriceable_pair", 0)),
        "dropped_fee_unresolved": len(fee_bad),
        "dropped_after_fee_prune_orphans": 0,
        "kept_pools": len(final_keys),
        "final_pools": len(final_keys),
        "final_pairs": len(payload["pair_index"]),
        "include_hooked": bool(args.include_hooked),
        "min_pool_usd_volume": args.min_pool_usd_volume,
    }
    if fee_bad:
        # pools removed in the second pass only because their pair lost a member to the fee drop
        p1_keys = set(payload1["pools"])
        census["dropped_after_fee_prune_orphans"] = len(p1_keys - set(fee_bad) - final_keys)
    census["not_in_registry_sample"] = not_in_registry[:20]
    payload.setdefault("_meta", {})["census"] = census
    payload["_meta"]["total_pools"] = len(payload["pools"])
    payload["_meta"]["total_pairs"] = len(payload["pair_index"])
    payload["_meta"]["watchlist_mode"] = "arb-pairs"
    payload["_meta"]["exclude_hooked_v4"] = not args.include_hooked
    payload["_meta"]["min_pool_usd_volume"] = args.min_pool_usd_volume

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, sort_keys=True)
    print(f"Census watchlist: {len(payload['pools'])} pools, {len(payload['pair_index'])} pairs -> {args.out}")
    return payload


def main(argv: List[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        export_census_watchlist(args)
        return 0
    except Exception as e:  # noqa: BLE001
        print(f"[!] ERROR: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
