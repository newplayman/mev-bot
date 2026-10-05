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
from typing import Any, Dict, Optional, Tuple

from tools.shadow.hook_policy import EMPTY, HookPolicy

# Robinhood-chain V4 PoolManager singleton -- verified identical to
# tools.flash_simulation.V4_POOL_MANAGER_ADDRESS.
V4_POOL_MANAGER_ADDRESS = "0x8366a39cc670b4001a1121b8f6a443a643e40951"

DEFAULT_MIN_POOL_USD_VOLUME = 1000.0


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

    R19-RU: this function is kept EXACTLY as-is (still used by
    watchlist_v4_pool_ids/build_runtime_watchlist below, and by any caller
    that still wants the pre-R19-RU "wholesale PoolManager subscription,
    filter client-side" address list) -- the RU saving described in
    tools/shadow/ws_feed.py's build_v4_poolid_filters comes from ALSO
    passing topics[1]=[pool_id, ...] at subscribe/getLogs time (done by
    tools/shadow/runner.py), not from changing this function's return shape.
    """
    addrs = []
    needs_v4 = False
    for key, meta in watchlist.items():
        if meta.get("is_v4"):
            needs_v4 = True
        else:
            addrs.append(key)
    return addrs, needs_v4


def watchlist_v4_pool_ids(watchlist: Dict[str, Dict[str, Any]]) -> list:
    """
    R19-RU: the V4 pool_id list this watchlist needs server-side filtered on
    (topics[1] of the V4 PoolManager's Swap/ModifyLiquidity events -- see
    tools/shadow/ws_feed.py's build_v4_poolid_filters, which chunks this
    list into one-or-more subscribe/getLogs filters). Order is the
    watchlist's own dict iteration order (Python 3.7+ dicts preserve
    insertion order) -- callers that need a STABLE order across runs should
    sort the watchlist (or this return value) themselves; this function
    makes no ordering guarantee beyond "reflects the watchlist as given".
    """
    return [key for key, meta in watchlist.items() if meta.get("is_v4")]


def is_pricing_reference_pool(meta: Dict[str, Any]) -> bool:
    """
    R19-RU (Q1 review of PR #65): True for a WETH<->USDG or WETH<->USDC
    pool -- tools.shadow.pipeline.SignalPipeline reads eth_price_usd for
    FREE from exactly these pools' own live PoolState (see pipeline.py's
    `self._weth_stable_pools`, built from the SAME watchlist this pipeline
    is constructed with). WITHOUT at least one such pool surviving pruning,
    eth_price_usd can never be set except via --eth-price-usd, and every
    downstream net-profit/tax-USD calculation silently fails
    (MISSING_ETH_PRICE) for the pipeline's entire run -- this is exactly the
    Q1-review-caught bug: prune_watchlist_to_arb_pairs could previously drop
    the ONLY such pool as a "single_pool_pair" (a pricing-reference pool is
    often intentionally the sole WETH/USDG or WETH/USDC pool in a registry).

    Uses tools.radar_full_scanner.normalize_token_addr, which maps the V4
    native-ETH sentinel address to WETH_ADDR too, so a V4 native-ETH/USDG or
    native-ETH/USDC pool counts as a pricing-reference pool as well.
    """
    from tools.radar_full_scanner import USDC_ADDR, USDG_ADDR, WETH_ADDR, normalize_token_addr

    t0 = normalize_token_addr(meta.get("token0", ""))
    t1 = normalize_token_addr(meta.get("token1", ""))
    return WETH_ADDR in (t0, t1) and (USDG_ADDR in (t0, t1) or USDC_ADDR in (t0, t1))


def count_pricing_reference_pools(watchlist: Dict[str, Dict[str, Any]]) -> int:
    """Count of is_pricing_reference_pool(meta) across the watchlist -- used
    both in prune_watchlist_to_arb_pairs's own report and by
    tools/shadow/runner.py's startup fail-loud check (see main())."""
    return sum(1 for meta in watchlist.values() if is_pricing_reference_pool(meta))


# R19-RU: --watchlist-mode values (tools/shadow/runner.py). "all" is the
# pre-R19-RU behavior (every RESOLVED, liquid-enough pool from
# build_watchlist, unpruned). "arb-pairs" (the runner's new default) additionally
# drops any pool that CANNOT ever produce a 2-pool arb signal -- see
# prune_watchlist_to_arb_pairs's own docstring.
WATCHLIST_MODE_ALL = "all"
WATCHLIST_MODE_ARB_PAIRS = "arb-pairs"
WATCHLIST_MODES = (WATCHLIST_MODE_ALL, WATCHLIST_MODE_ARB_PAIRS)


def prune_watchlist_to_arb_pairs(
    watchlist: Dict[str, Dict[str, Any]],
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Any]]:
    """
    R19-RU: drops any pool whose canonical token pair either (a) has only
    ONE pool in the whole watchlist -- tools.shadow.detect.judge_pair needs
    TWO same-pair pools to compare, so a lone pool can never itself produce
    a mispricing signal -- or (b) is not "priceable" at all, per the EXACT
    SAME rule tools.shadow.pipeline.pair_is_priceable already applies at
    signal-judging time (a pool whose pair never clears that check is
    filtered out THERE regardless, so watching it here buys nothing but RU:
    every log it produces still costs one ws_log_push).

    EXCEPTION (Q1 review of PR #65): a pricing-reference pool
    (is_pricing_reference_pool -- WETH<->USDG or WETH<->USDC, incl. V4
    native-ETH variants) is ALWAYS retained regardless of its pair's
    pool-count -- pruning rule (a) would otherwise routinely drop the ONLY
    WETH/USDG or WETH/USDC pool in a registry as a "single_pool_pair" (that
    IS often the whole point of a dedicated pricing-reference pool: exactly
    one per stable leg), silently costing tools.shadow.pipeline.SignalPipeline
    its ONLY zero-RPC source of eth_price_usd (see
    is_pricing_reference_pool's own docstring) -- every downstream net-
    profit/tax-USD calculation would then silently fail (MISSING_ETH_PRICE)
    for the pipeline's entire run. (Rule (b), the priceability check, can
    never fire against a pricing-reference pool anyway -- its pair always
    contains WETH, which is itself one of the three priceable legs.)

    Import of pair_is_priceable is LAZY (inside this function, not at
    module scope) to avoid pool_watchlist.py importing the much heavier
    tools.shadow.pipeline module (and everything IT imports -- governor,
    arbplan, quote, ...) just to build a watchlist; tools/shadow/runner.py
    and tools/shadow/estimate_subscription.py both already import pipeline.py
    (directly or transitively) by the time this runs in practice, but a
    standalone caller of pool_watchlist.py alone should not have to pay that
    import cost unless it actually asks for arb-pairs pruning.

    Returns (pruned_watchlist, report) where report is:
        {"pairs_total": int,  # distinct canonical (token0,token1) pairs seen
         "pairs_kept": int,   # pairs with >=1 pool retained after pruning
         "pools_dropped_single_pool_pair": int,
         "pools_dropped_unpriceable_pair": int,
         "pricing_ref_pools_kept": int}  # see is_pricing_reference_pool
    """
    from tools.radar_full_scanner import normalize_token_addr
    from tools.shadow.pipeline import pair_is_priceable

    pair_of: Dict[str, Tuple[str, str]] = {}
    pair_to_pools: Dict[Tuple[str, str], list] = {}
    for key, meta in watchlist.items():
        t0 = normalize_token_addr(meta["token0"])
        t1 = normalize_token_addr(meta["token1"])
        pair = (min(t0, t1), max(t0, t1))
        pair_of[key] = pair
        pair_to_pools.setdefault(pair, []).append(key)

    pruned: Dict[str, Dict[str, Any]] = {}
    dropped_single_pool_pair = 0
    dropped_unpriceable_pair = 0
    pricing_ref_pools_kept = 0
    kept_pairs = set()
    for key, meta in watchlist.items():
        pair = pair_of[key]
        if is_pricing_reference_pool(meta):
            pruned[key] = meta
            kept_pairs.add(pair)
            pricing_ref_pools_kept += 1
            continue
        if len(pair_to_pools[pair]) < 2:
            dropped_single_pool_pair += 1
            continue
        if not pair_is_priceable(pair):
            dropped_unpriceable_pair += 1
            continue
        pruned[key] = meta
        kept_pairs.add(pair)

    report = {
        "pairs_total": len(pair_to_pools),
        "pairs_kept": len(kept_pairs),
        "pools_dropped_single_pool_pair": dropped_single_pool_pair,
        "pools_dropped_unpriceable_pair": dropped_unpriceable_pair,
        "pricing_ref_pools_kept": pricing_ref_pools_kept,
    }
    return pruned, report


def _v4_hooks_field_status(meta: Dict[str, Any]) -> str:
    """
    R20 (--exclude-hooked-v4): classifies a V4 pool meta's registry 'hooks'
    field into one of three states:
      - "zero": a well-formed hex value that parses to 0 (the zero address,
        "0x0", "0", ...).
      - "unknown": the field is missing/None, not a string, an empty/blank
        string, or not parseable as hex -- callers MUST treat this
        conservatively (keep the pool), it is NOT the same as "zero".
      - "nonzero": a well-formed hex value that parses to a non-zero int.

    This is a DELIBERATE, field-for-field mirror of
    tools.rh_radar_rollup.classify_v4_hook's own hooks-field parsing (the
    "reg_entry['hooks']" branch of that function, which is what
    tools/shadow/gate_check.py's and tools/shadow/daily_report.py's offline
    HOOK_RISK/HOOK_UNKNOWN tagging ultimately runs on the SAME pool_registry
    rows) -- consistency with THAT function, not with
    tools.shadow.local_state.v4_hooks_nonzero (a different existing
    zero/nonzero classifier used for quoting-trust, not gate stats, and
    which is NOT hooks-field-equivalent to classify_v4_hook: e.g. an empty
    string "" is "zero" to v4_hooks_nonzero but UNKNOWN_HOOKS to
    classify_v4_hook), is what matters here: whatever pool this function
    calls "nonzero" (and therefore removes from the live watchlist) must be
    the SAME pool classify_v4_hook calls "HOOK_RISK" (and therefore excludes
    from S2 gate stats offline) -- otherwise a pool could be excluded live
    but not offline-tagged, or vice versa, and the two tools' pool-level
    hook-risk counts would silently drift apart. Kept as a separate
    function (rather than importing classify_v4_hook) so pool_watchlist.py
    does not depend on tools.rh_radar_rollup for this narrow parsing step;
    it takes a raw hooks value instead of (pool_id, venue, registry) because
    the caller already knows meta["is_v4"] is truthy.
    """
    hooks = meta.get("hooks")
    if not isinstance(hooks, str) or not hooks.strip():
        return "unknown"
    hooks_str = hooks.strip().lower()
    try:
        val = int(hooks_str, 16)
    except ValueError:
        return "unknown"
    return "zero" if val == 0 else "nonzero"


def prune_watchlist_exclude_hooked_v4(
    watchlist: Dict[str, Dict[str, Any]],
    policy: HookPolicy = EMPTY,
    hook_models: FrozenSet[str] = frozenset(),
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Any]]:
    """
    R20 (--exclude-hooked-v4): drops any V4 pool whose registry 'hooks'
    field is a non-zero address (_v4_hooks_field_status == "nonzero"),
    EXCEPT:
      1. A pricing-reference pool (is_pricing_reference_pool -- WETH<->
         USDG or WETH<->USDC, incl. V4 native-ETH variants), which is ALWAYS
         retained regardless of its hooks status -- same rationale as
         prune_watchlist_to_arb_pairs's own pricing-reference exception: dropping
         the pipeline's only zero-RPC eth_price_usd source would silently fail
         every net-profit/tax-USD calculation for the whole run
         (MISSING_ETH_PRICE).
      2. Pools trusted by policy (policy.trusts(meta) is True), which are
         retained and tagged with meta["hook_tier"] = policy.tier_for(meta).
      3. Pools whose hook address is in hook_models, which are retained
         and tagged with meta["hook_model"] = hooks.

    V4 pools with an "unknown" hooks status (missing/invalid field) are
    KEPT -- conservative for coverage, since a missing field is not evidence
    the pool is safe, but dropping every pool we cannot positively classify
    would also throw away pools that in fact have hooks==0. These are still
    separately tagged HOOK_UNKNOWN by the offline gate tools
    (tools.rh_radar_rollup.classify_v4_hook / tools/shadow/gate_check.py) --
    this function only decides what the LIVE runner watches, not how the
    offline gate later classifies orders that did occur.

    Non-V4 pools (is_v4 falsy) are never touched by this function.

    Returns (pruned_watchlist, report) where report is:
        {"hooked_v4_removed_count": int,   # nonzero-hooks, non-pricing-ref V4 pools dropped
         "hooks_unknown_kept_count": int,  # unknown-hooks V4 pools kept
         "pricing_ref_hooked_kept_count": int}  # nonzero-hooks pricing-ref V4 pools kept
         and when policy is not EMPTY and has hooks:
         "hook_allowlist_kept_count": int  # allowlisted hooked V4 pools kept
         and when hook_models is not empty:
         "hook_models_kept_count": int  # modeled hooked V4 pools kept
    """
    pruned: Dict[str, Dict[str, Any]] = {}
    hooked_v4_removed_count = 0
    hooks_unknown_kept_count = 0
    pricing_ref_hooked_kept_count = 0
    hook_allowlist_kept_count = 0
    hook_models_kept_count = 0
    norm_models = {str(h).lower() for h in hook_models} if hook_models else set()
    for key, meta in watchlist.items():
        if not meta.get("is_v4"):
            pruned[key] = meta
            continue
        status = _v4_hooks_field_status(meta)
        if status == "unknown":
            pruned[key] = meta
            hooks_unknown_kept_count += 1
            continue
        if status == "zero":
            pruned[key] = meta
            continue
        # status == "nonzero"
        key_obj = meta.get("key") if isinstance(meta.get("key"), dict) else {}
        hooks_addr = str(meta.get("hooks") or key_obj.get("hooks") or "").strip().lower()
        if norm_models and hooks_addr in norm_models:
            pool_entry = dict(meta)
            pool_entry["hook_model"] = hooks_addr
            pruned[key] = pool_entry
            hook_models_kept_count += 1
            continue
        if policy is not None and policy.trusts(meta):
            pool_entry = dict(meta)
            pool_entry["hook_tier"] = policy.tier_for(meta)
            pruned[key] = pool_entry
            hook_allowlist_kept_count += 1
            continue
        if is_pricing_reference_pool(meta):
            pruned[key] = meta
            pricing_ref_hooked_kept_count += 1
            continue
        hooked_v4_removed_count += 1

    report: Dict[str, Any] = {
        "hooked_v4_removed_count": hooked_v4_removed_count,
        "hooks_unknown_kept_count": hooks_unknown_kept_count,
        "pricing_ref_hooked_kept_count": pricing_ref_hooked_kept_count,
    }
    if policy is not None and policy is not EMPTY and policy.hooks:
        report["hook_allowlist_kept_count"] = hook_allowlist_kept_count
    if norm_models:
        report["hook_models_kept_count"] = hook_models_kept_count
    return pruned, report


def _subscription_counts(watchlist: Dict[str, Dict[str, Any]]) -> Dict[str, int]:
    addrs, _ = watchlist_addresses_for_subscription(watchlist)
    v4_ids = watchlist_v4_pool_ids(watchlist)
    return {
        "watchlist_size": len(watchlist), "v2v3_addresses": len(addrs), "v4_pool_ids": len(v4_ids),
        # R19-RU (Q1 review of PR #65): visible in BOTH before_prune and
        # after_prune (not just prune_watchlist_to_arb_pairs's own report),
        # so a reader in --watchlist-mode all (which never prunes at all,
        # and therefore never even calls prune_watchlist_to_arb_pairs) can
        # still see whether a pricing-reference pool exists at all.
        "pricing_ref_pools": count_pricing_reference_pools(watchlist),
    }


def build_runtime_watchlist(
    registry_file: Path,
    liquidity_state_file: Path,
    min_pool_usd_volume: float = DEFAULT_MIN_POOL_USD_VOLUME,
    watchlist_mode: str = WATCHLIST_MODE_ARB_PAIRS,
    exclude_hooked_v4: bool = False,
    policy: HookPolicy = EMPTY,
    hook_models: FrozenSet[str] = frozenset(),
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Any]]:
    """
    R19-RU: build_watchlist() + (mode-dependent) prune_watchlist_to_arb_pairs(),
    in one call -- the single entry point tools/shadow/runner.py and
    tools/shadow/estimate_subscription.py both use, so the counts a startup
    log line prints, the counts written into run_summary.json, and the
    counts the offline estimator prints can never drift apart from what the
    live runner actually subscribes to.

    R20 (--exclude-hooked-v4): exclude_hooked_v4 (default False -- OFF, and
    when off this function's behavior/output is BYTE-IDENTICAL to before
    this parameter existed) additionally runs
    prune_watchlist_exclude_hooked_v4 AFTER the arb-pairs pruning above,
    dropping V4 pools with a non-zero registry hooks address (except
    pricing-reference pools and allowlisted pools matching policy). Because
    removing a hooked pool can leave its arb pair with fewer than 2 pools,
    prune_watchlist_to_arb_pairs is RE-APPLIED after the hooked-pool prune
    (only when watchlist_mode == WATCHLIST_MODE_ARB_PAIRS -- "all" mode never
    applies pair-pruning at all, on either pass) so orphaned pairs are
    dropped consistently, exactly as they would be if the hooked pools had
    never existed in the first place.

    Returns (watchlist, report) -- report is build_watchlist's own report
    dict (watchlist_size/watchlist_v2_count/... kept in sync with the FINAL,
    possibly-pruned watchlist), PLUS:
        "watchlist_mode": str,
        "before_prune": {"watchlist_size", "v2v3_addresses", "v4_pool_ids", "pricing_ref_pools"},
        "after_prune": {"watchlist_size", "v2v3_addresses", "v4_pool_ids", "pricing_ref_pools"},
        "prune": prune_watchlist_to_arb_pairs's own report from the FIRST
            (pre-hooked-prune) pass (includes "pricing_ref_pools_kept"), or
            None in "all" mode.
        "exclude_hooked_v4": bool -- the value this call was given.
        "hooked_v4_removed_count": int, "hooks_unknown_kept_count": int,
            "pricing_ref_hooked_kept_count": int -- from
            prune_watchlist_exclude_hooked_v4's report, or 0/0/0 when
            exclude_hooked_v4 is False.
        "hooked_v4_reprune": the SECOND prune_watchlist_to_arb_pairs report
            (re-applied after the hooked-pool prune, watchlist_mode ==
            "arb-pairs" only), or None when exclude_hooked_v4 is False or
            watchlist_mode == "all".
        "hook_allowlist_kept_count": int (only present when policy is not EMPTY)
    """
    if watchlist_mode not in WATCHLIST_MODES:
        raise ValueError(f"unknown watchlist_mode: {watchlist_mode!r} (expected one of {WATCHLIST_MODES})")

    watchlist, report = build_watchlist(registry_file, liquidity_state_file, min_pool_usd_volume)
    report["before_prune"] = _subscription_counts(watchlist)

    if watchlist_mode == WATCHLIST_MODE_ARB_PAIRS:
        watchlist, prune_report = prune_watchlist_to_arb_pairs(watchlist)
        report["prune"] = prune_report
    else:
        report["prune"] = None

    report["exclude_hooked_v4"] = exclude_hooked_v4
    if exclude_hooked_v4:
        watchlist, hooked_report = prune_watchlist_exclude_hooked_v4(watchlist, policy=policy, hook_models=hook_models)
        if watchlist_mode == WATCHLIST_MODE_ARB_PAIRS:
            watchlist, reprune_report = prune_watchlist_to_arb_pairs(watchlist)
            report["hooked_v4_reprune"] = reprune_report
        else:
            report["hooked_v4_reprune"] = None
        report["hooked_v4_removed_count"] = hooked_report["hooked_v4_removed_count"]
        report["hooks_unknown_kept_count"] = hooked_report["hooks_unknown_kept_count"]
        report["pricing_ref_hooked_kept_count"] = hooked_report["pricing_ref_hooked_kept_count"]
        if "hook_allowlist_kept_count" in hooked_report:
            report["hook_allowlist_kept_count"] = hooked_report["hook_allowlist_kept_count"]
        if "hook_models_kept_count" in hooked_report:
            report["hook_models_kept_count"] = hooked_report["hook_models_kept_count"]
    else:
        report["hooked_v4_reprune"] = None
        report["hooked_v4_removed_count"] = 0
        report["hooks_unknown_kept_count"] = 0
        report["pricing_ref_hooked_kept_count"] = 0

    report["watchlist_mode"] = watchlist_mode
    report["after_prune"] = _subscription_counts(watchlist)

    # Keep the top-level summary fields in sync with the FINAL (possibly
    # pruned) watchlist -- a caller reading report["watchlist_size"] etc.
    # (the pre-R19-RU keys) must see the watchlist it actually got, not the
    # pre-prune one (that is what before_prune/after_prune are for).
    report["watchlist_size"] = len(watchlist)
    report["watchlist_v2_count"] = sum(1 for m in watchlist.values() if not m.get("is_v3") and not m.get("is_v4"))
    report["watchlist_v3_count"] = sum(1 for m in watchlist.values() if m.get("is_v3"))
    report["watchlist_v4_count"] = sum(1 for m in watchlist.values() if m.get("is_v4"))

    return watchlist, report
