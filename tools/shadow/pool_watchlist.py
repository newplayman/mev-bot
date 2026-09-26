#!/usr/bin/env python3
"""
tools/shadow/pool_watchlist.py -- R16-SHADOW0: builds the shadow-runner's
"pools worth watching" set from the SAME two files the resident radar reads:

  - data/pool_registry.json          (pool -> {token0, token1, fee, is_v3,
                                        is_v4, tickSpacing, hooks, status})
  - data/rh_radar_liquidity_state.json (pool -> pool_usd_volume, the radar's
                                        USD-volume-proxy liquidity estimate)

Neither file is read implicitly from a hardcoded path: both must be passed in
explicitly (registry_file / liquidity_state_file), because these are
production data files that are NOT tracked in git (see data/.gitignore) and
therefore do not exist inside a fresh worktree checkout -- callers pass the
production checkout's data/ paths (e.g. via --registry-file / --liquidity-
state-file CLI flags or an env var), never a path this module invents.

For V2/V3 pools, the watchlist key is the pool's own contract address. For V4
pools, pool_registry.json's key IS already the pool_id (verified against
data/pool_registry.json: V4 rows are keyed by a 32-byte pool_id, not an
address -- V4 has no per-pool contract, only the PoolManager singleton), so no
separate pool_id index is needed; tools/shadow/amm_state.py's
PoolStateStore._resolve_v4_pool() looks pool_meta up directly by pool_id.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, FrozenSet, Optional, Tuple

# Robinhood-chain V4 PoolManager singleton -- verified identical to
# tools.flash_simulation.V4_POOL_MANAGER_ADDRESS.
V4_POOL_MANAGER_ADDRESS = "0x8366a39cc670b4001a1121b8f6a443a643e40951"

DEFAULT_MIN_POOL_USD_VOLUME = 1000.0

# R17-FLOWCONTROL (2026-09-26): risky-pool policy. R17_ORDERS_FORENSICS_CN.md
# found 330/333 (99.1%) of one shadow run's "shadow orders" were a single
# artefact -- a persistent, never-closing ~65bps gap between a V4 pool with a
# non-zero, low-activity (17 historical swaps) hook and 16 otherwise-normal
# counterparty pools. These three classes are default-EXCLUDED from
# shadow_orders.jsonl / WIN-LOSE-TIE stats (routed to suspect_orders.jsonl
# instead, see pipeline.py) until a human has explicitly vetted the pool
# (hook allowlist) or its activity/fee looks legitimate.
ZERO_HOOK_ADDR = "0x0000000000000000000000000000000000000000"
DEFAULT_MAX_POOL_FEE_BPS = 100.0
DEFAULT_LOW_ACTIVITY_MIN_SWAPS = 50

RISK_UNVERIFIED_HOOK = "UNVERIFIED_HOOK"
RISK_HIGH_FEE = "HIGH_FEE"
RISK_LOW_ACTIVITY = "LOW_ACTIVITY"


def load_json(path: Path) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def build_watchlist(
    registry_file: Path,
    liquidity_state_file: Path,
    min_pool_usd_volume: float = DEFAULT_MIN_POOL_USD_VOLUME,
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Any]]:
    """
    Returns (pool_meta, report).

    pool_meta: {pool_key_lower: {..registry fields.., "usd_volume": float}}
        for every RESOLVED pool whose liquidity-state usd_volume >=
        min_pool_usd_volume. pool_key is the pool address for V2/V3, the
        pool_id for V4 (see module docstring).

    report: {
        "registry_file": str, "liquidity_state_file": str,
        "min_pool_usd_volume": float,
        "total_resolved_pools": int,
        "total_with_priced_volume": int,
        "watchlist_size": int,
        "watchlist_v2_count": int, "watchlist_v3_count": int, "watchlist_v4_count": int,
    }
    """
    registry = load_json(registry_file)
    liquidity_state = load_json(liquidity_state_file)

    pools = registry.get("pools", {})
    pool_usd_volume = liquidity_state.get("pool_usd_volume", {})

    resolved = {k.lower(): v for k, v in pools.items() if v.get("status") == "RESOLVED"}

    watchlist: Dict[str, Dict[str, Any]] = {}
    for key, meta in resolved.items():
        usd_vol = pool_usd_volume.get(key)
        if usd_vol is None:
            continue
        if usd_vol < min_pool_usd_volume:
            continue
        entry = dict(meta)
        entry["usd_volume"] = float(usd_vol)
        watchlist[key] = entry

    v2 = sum(1 for m in watchlist.values() if not m.get("is_v3") and not m.get("is_v4"))
    v3 = sum(1 for m in watchlist.values() if m.get("is_v3"))
    v4 = sum(1 for m in watchlist.values() if m.get("is_v4"))

    report = {
        "registry_file": str(registry_file),
        "liquidity_state_file": str(liquidity_state_file),
        "min_pool_usd_volume": min_pool_usd_volume,
        "total_resolved_pools": len(resolved),
        "total_with_priced_volume": len(pool_usd_volume),
        "watchlist_size": len(watchlist),
        "watchlist_v2_count": v2,
        "watchlist_v3_count": v3,
        "watchlist_v4_count": v4,
    }
    return watchlist, report


def watchlist_addresses_for_subscription(watchlist: Dict[str, Dict[str, Any]]) -> Tuple[list, bool]:
    """
    Returns (address_list_for_eth_subscribe_or_getLogs, needs_v4_poolmanager).

    V2/V3 pools subscribe/filter by their own contract address. V4 pools have
    no per-pool address to filter on -- the caller must ALSO include
    V4_POOL_MANAGER_ADDRESS in the filter and then discriminate individual V4
    pools by topics[1] (pool_id) client-side, which is exactly what
    amm_state.PoolStateStore.update_from_log does.
    """
    addrs = []
    needs_v4 = False
    for key, meta in watchlist.items():
        if meta.get("is_v4"):
            needs_v4 = True
        else:
            addrs.append(key)
    return addrs, needs_v4


def load_hook_allowlist(path: Optional[Path]) -> FrozenSet[str]:
    """
    R17-FLOWCONTROL: --hook-allowlist file format is one lowercase hook
    address per line (blank lines / '#' comments ignored). Default (path is
    None, or the file is empty) is an EMPTY allowlist -- i.e. every non-zero
    V4 hook is UNVERIFIED_HOOK until explicitly added here by a human who
    has actually vetted that hook contract's behavior.
    """
    if path is None:
        return frozenset()
    p = Path(path)
    if not p.exists():
        return frozenset()
    out = set()
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip().lower()
        if not line or line.startswith("#"):
            continue
        out.add(line)
    return frozenset(out)


def classify_pool_risk(
    meta: Dict[str, Any],
    hook_allowlist: FrozenSet[str] = frozenset(),
    max_pool_fee_bps: float = DEFAULT_MAX_POOL_FEE_BPS,
    low_activity_min_swaps: Optional[int] = DEFAULT_LOW_ACTIVITY_MIN_SWAPS,
) -> Optional[str]:
    """
    Classifies ONE pool (a watchlist meta dict, as produced by
    build_watchlist / read straight from pool_registry_v4keys.json) into one
    of RISK_UNVERIFIED_HOOK / RISK_HIGH_FEE / RISK_LOW_ACTIVITY, or None if
    the pool clears all three checks. Checked in this fixed priority order
    (a pool can only ever carry ONE class here -- pipeline.py's suspect
    routing only needs "is this pool risky at all", not a full multi-label
    set; the first-matched reason is the one recorded):

      1. RISK_UNVERIFIED_HOOK: is_v4 and hooks is a non-zero address NOT
         present (lowercased) in hook_allowlist. A V4 pool with hooks==zero
         address is exactly as trusted as a plain V3/V2 pool (no hook
         logic can alter swap behavior) and never gets this label.
      2. RISK_HIGH_FEE: this pool's own fee, in the SAME bps convention
         tools.shadow.pipeline.fee_bps_for() uses (fee/100 for v3/v4,
         V2 has no per-pool fee field here so it is never flagged),
         exceeds max_pool_fee_bps.
      3. RISK_LOW_ACTIVITY: registry's own "swap_events_count" field (see
         data/pool_registry_v4keys.json) is present and below
         low_activity_min_swaps. Absent field (older registry snapshot
         without this column) => never flagged -- "if available" per spec,
         not treated as zero.

    low_activity_min_swaps=None disables check 3 entirely.
    """
    if meta.get("is_v4"):
        hooks = str(meta.get("hooks") or "").lower()
        if hooks and hooks != ZERO_HOOK_ADDR and hooks not in hook_allowlist:
            return RISK_UNVERIFIED_HOOK

    if meta.get("is_v4") or meta.get("is_v3"):
        fee = meta.get("fee")
        if fee is not None:
            fee_bps = float(fee) / 100.0
            if fee_bps > max_pool_fee_bps:
                return RISK_HIGH_FEE

    if low_activity_min_swaps is not None:
        swap_count = meta.get("swap_events_count")
        if swap_count is not None and int(swap_count) < low_activity_min_swaps:
            return RISK_LOW_ACTIVITY

    return None
