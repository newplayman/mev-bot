#!/usr/bin/env python3
"""
tools/test_shadow_watchlist.py -- zero-network unit tests for
tools/shadow/pool_watchlist.py, using small synthetic registry/liquidity-
state JSON fixtures written to tmp_path (never the real, multi-hundred-MB
production data files, which are not tracked in git anyway).
"""
from __future__ import annotations

import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.radar_full_scanner import USDC_ADDR, USDG_ADDR, WETH_ADDR
from tools.shadow.pool_watchlist import (
    V4_POOL_MANAGER_ADDRESS,
    WATCHLIST_MODE_ALL,
    WATCHLIST_MODE_ARB_PAIRS,
    build_runtime_watchlist,
    build_watchlist,
    count_pricing_reference_pools,
    is_pricing_reference_pool,
    prune_watchlist_exclude_hooked_v4,
    prune_watchlist_to_arb_pairs,
    watchlist_addresses_for_subscription,
    watchlist_v4_pool_ids,
)


def _write_fixtures(tmp_path: Path):
    registry = {
        "pools": {
            "0xv2pool": {"pool": "0xv2pool", "token0": "0x01", "token1": "0x02", "fee": 0,
                         "is_v3": False, "is_v4": False, "status": "RESOLVED"},
            "0xv3pool": {"pool": "0xv3pool", "token0": "0x01", "token1": "0x02", "fee": 3000,
                         "is_v3": True, "is_v4": False, "status": "RESOLVED"},
            "0x" + "ab" * 32: {"pool": "0x" + "ab" * 32, "token0": "0x01", "token1": "0x02", "fee": 3000,
                                "tickSpacing": 60, "hooks": "0x" + "00" * 20,
                                "is_v3": False, "is_v4": True, "status": "RESOLVED"},
            "0xunresolved": {"pool": "0xunresolved", "token0": "0x03", "token1": "0x04", "fee": 0,
                              "is_v3": False, "is_v4": False, "status": "UNRESOLVED"},
            "0xlowliq": {"pool": "0xlowliq", "token0": "0x05", "token1": "0x06", "fee": 0,
                          "is_v3": False, "is_v4": False, "status": "RESOLVED"},
        }
    }
    liquidity_state = {
        "pool_usd_volume": {
            "0xv2pool": 5000.0,
            "0xv3pool": 2000.0,
            "0x" + "ab" * 32: 1500.0,
            "0xlowliq": 10.0,  # below the 1000 floor
            # 0xunresolved deliberately has no volume entry either
        }
    }
    reg_path = tmp_path / "pool_registry.json"
    liq_path = tmp_path / "rh_radar_liquidity_state.json"
    reg_path.write_text(json.dumps(registry), encoding="utf-8")
    liq_path.write_text(json.dumps(liquidity_state), encoding="utf-8")
    return reg_path, liq_path


def test_build_watchlist_filters_resolved_and_liquidity(tmp_path: Path):
    reg_path, liq_path = _write_fixtures(tmp_path)
    watchlist, report = build_watchlist(reg_path, liq_path, min_pool_usd_volume=1000.0)

    assert "0xv2pool" in watchlist
    assert "0xv3pool" in watchlist
    assert "0x" + "ab" * 32 in watchlist
    assert "0xunresolved" not in watchlist  # not RESOLVED
    assert "0xlowliq" not in watchlist      # below min_pool_usd_volume

    assert report["watchlist_size"] == 3
    assert report["watchlist_v2_count"] == 1
    assert report["watchlist_v3_count"] == 1
    assert report["watchlist_v4_count"] == 1
    assert report["min_pool_usd_volume"] == 1000.0


def test_build_watchlist_threshold_is_configurable(tmp_path: Path):
    reg_path, liq_path = _write_fixtures(tmp_path)
    watchlist, report = build_watchlist(reg_path, liq_path, min_pool_usd_volume=1.0)
    assert "0xlowliq" in watchlist  # now clears the (much lower) floor
    assert report["watchlist_size"] == 4


def test_watchlist_addresses_for_subscription_splits_v4(tmp_path: Path):
    reg_path, liq_path = _write_fixtures(tmp_path)
    watchlist, _ = build_watchlist(reg_path, liq_path, min_pool_usd_volume=1000.0)
    addrs, needs_v4 = watchlist_addresses_for_subscription(watchlist)
    assert needs_v4 is True
    assert "0xv2pool" in addrs
    assert "0xv3pool" in addrs
    assert ("0x" + "ab" * 32) not in addrs  # V4 pools are never individually addressable
    assert V4_POOL_MANAGER_ADDRESS.startswith("0x8366a39cc670b4001a1121b8f6a443a643e40951")


def test_watchlist_v4_pool_ids_returns_only_v4_keys(tmp_path: Path):
    reg_path, liq_path = _write_fixtures(tmp_path)
    watchlist, _ = build_watchlist(reg_path, liq_path, min_pool_usd_volume=1000.0)
    v4_ids = watchlist_v4_pool_ids(watchlist)
    assert v4_ids == ["0x" + "ab" * 32]


# ---------------------------------------------------------------------------
# R19-RU: prune_watchlist_to_arb_pairs / build_runtime_watchlist
# ---------------------------------------------------------------------------

OTHER_TOKEN_1 = "0x" + "11" * 20
OTHER_TOKEN_2 = "0x" + "22" * 20
UNPRICEABLE_A = "0x" + "33" * 20
UNPRICEABLE_B = "0x" + "44" * 20


def _write_prune_fixtures(tmp_path: Path):
    """
    Builds a watchlist exercising BOTH prune_watchlist_to_arb_pairs drop
    reasons independently:
      - kept_v2a/kept_v2b: WETH/OTHER_TOKEN_1 pair, 2 pools -- priceable AND
        has >=2 pools -> KEPT.
      - lone_v2: WETH/OTHER_TOKEN_2 pair, only 1 pool -- priceable but
        CANNOT form a 2-pool arb -> DROPPED (pools_dropped_single_pool_pair).
      - unpriceable_a/unpriceable_b: UNPRICEABLE_A/UNPRICEABLE_B pair, 2
        pools -- has >=2 pools but NEITHER leg is USDG/USDC/WETH ->
        DROPPED (pools_dropped_unpriceable_pair).
      - v4_kept_a/v4_kept_b: two V4 pool_ids on the SAME WETH/OTHER_TOKEN_1
        pair as kept_v2a/kept_v2b -- also KEPT (pair already has >=2 pools
        counting the V2 legs too).
    """
    registry = {
        "pools": {
            "0xkeptv2a": {"pool": "0xkeptv2a", "token0": WETH_ADDR, "token1": OTHER_TOKEN_1, "fee": 0,
                          "is_v3": False, "is_v4": False, "status": "RESOLVED"},
            "0xkeptv2b": {"pool": "0xkeptv2b", "token0": WETH_ADDR, "token1": OTHER_TOKEN_1, "fee": 3000,
                          "is_v3": True, "is_v4": False, "status": "RESOLVED"},
            "0xlonev2": {"pool": "0xlonev2", "token0": WETH_ADDR, "token1": OTHER_TOKEN_2, "fee": 0,
                         "is_v3": False, "is_v4": False, "status": "RESOLVED"},
            "0xunpricea": {"pool": "0xunpricea", "token0": UNPRICEABLE_A, "token1": UNPRICEABLE_B, "fee": 0,
                           "is_v3": False, "is_v4": False, "status": "RESOLVED"},
            "0xunpriceb": {"pool": "0xunpriceb", "token0": UNPRICEABLE_A, "token1": UNPRICEABLE_B, "fee": 3000,
                           "is_v3": True, "is_v4": False, "status": "RESOLVED"},
            "0x" + "aa" * 32: {"pool": "0x" + "aa" * 32, "token0": WETH_ADDR, "token1": OTHER_TOKEN_1,
                                "fee": 3000, "tickSpacing": 60, "hooks": "0x" + "00" * 20,
                                "is_v3": False, "is_v4": True, "status": "RESOLVED"},
            "0x" + "bb" * 32: {"pool": "0x" + "bb" * 32, "token0": WETH_ADDR, "token1": OTHER_TOKEN_1,
                                "fee": 3000, "tickSpacing": 60, "hooks": "0x" + "00" * 20,
                                "is_v3": False, "is_v4": True, "status": "RESOLVED"},
        }
    }
    liquidity_state = {
        "pool_usd_volume": {k: 5000.0 for k in registry["pools"]},
    }
    reg_path = tmp_path / "pool_registry.json"
    liq_path = tmp_path / "rh_radar_liquidity_state.json"
    reg_path.write_text(json.dumps(registry), encoding="utf-8")
    liq_path.write_text(json.dumps(liquidity_state), encoding="utf-8")
    return reg_path, liq_path


def test_prune_keeps_priceable_multi_pool_pairs_only(tmp_path: Path):
    reg_path, liq_path = _write_prune_fixtures(tmp_path)
    watchlist, _ = build_watchlist(reg_path, liq_path, min_pool_usd_volume=1000.0)
    assert len(watchlist) == 7

    pruned, report = prune_watchlist_to_arb_pairs(watchlist)

    assert "0xkeptv2a" in pruned
    assert "0xkeptv2b" in pruned
    assert ("0x" + "aa" * 32) in pruned
    assert ("0x" + "bb" * 32) in pruned
    assert "0xlonev2" not in pruned       # single-pool pair
    assert "0xunpricea" not in pruned     # unpriceable pair
    assert "0xunpriceb" not in pruned     # unpriceable pair

    assert report["pools_dropped_single_pool_pair"] == 1
    assert report["pools_dropped_unpriceable_pair"] == 2
    assert report["pairs_total"] == 3
    assert report["pairs_kept"] == 1


def test_build_runtime_watchlist_arb_pairs_mode_reports_before_after(tmp_path: Path):
    reg_path, liq_path = _write_prune_fixtures(tmp_path)
    watchlist, report = build_runtime_watchlist(
        reg_path, liq_path, min_pool_usd_volume=1000.0, watchlist_mode=WATCHLIST_MODE_ARB_PAIRS,
    )
    assert len(watchlist) == 4  # kept_v2a, kept_v2b, and the 2 V4 pools
    assert report["watchlist_mode"] == WATCHLIST_MODE_ARB_PAIRS
    assert report["before_prune"] == {"watchlist_size": 7, "v2v3_addresses": 5, "v4_pool_ids": 2, "pricing_ref_pools": 0}
    assert report["after_prune"] == {"watchlist_size": 4, "v2v3_addresses": 2, "v4_pool_ids": 2, "pricing_ref_pools": 0}
    assert report["prune"]["pools_dropped_single_pool_pair"] == 1
    assert report["prune"]["pools_dropped_unpriceable_pair"] == 2
    assert report["prune"]["pricing_ref_pools_kept"] == 0
    # top-level summary fields reflect the FINAL (pruned) watchlist.
    assert report["watchlist_size"] == 4
    assert report["watchlist_v2_count"] == 1
    assert report["watchlist_v3_count"] == 1
    assert report["watchlist_v4_count"] == 2


def test_build_runtime_watchlist_all_mode_skips_pruning(tmp_path: Path):
    reg_path, liq_path = _write_prune_fixtures(tmp_path)
    watchlist, report = build_runtime_watchlist(
        reg_path, liq_path, min_pool_usd_volume=1000.0, watchlist_mode=WATCHLIST_MODE_ALL,
    )
    assert len(watchlist) == 7  # nothing pruned
    assert report["prune"] is None
    assert report["before_prune"] == report["after_prune"]


def test_build_runtime_watchlist_rejects_unknown_mode(tmp_path: Path):
    reg_path, liq_path = _write_prune_fixtures(tmp_path)
    try:
        build_runtime_watchlist(reg_path, liq_path, watchlist_mode="not-a-real-mode")
        assert False, "expected ValueError"
    except ValueError:
        pass


# ---------------------------------------------------------------------------
# Q1 review of PR #65: a lone WETH/USDG or WETH/USDC pricing-reference pool
# must survive pruning (single_pool_pair would otherwise drop it, silently
# costing SignalPipeline its only zero-RPC eth_price_usd source).
# ---------------------------------------------------------------------------

def test_is_pricing_reference_pool_weth_usdg_and_usdc():
    assert is_pricing_reference_pool({"token0": WETH_ADDR, "token1": USDG_ADDR}) is True
    assert is_pricing_reference_pool({"token0": USDC_ADDR, "token1": WETH_ADDR}) is True
    assert is_pricing_reference_pool({"token0": WETH_ADDR, "token1": "0x" + "99" * 20}) is False
    assert is_pricing_reference_pool({"token0": USDG_ADDR, "token1": USDC_ADDR}) is False


def test_is_pricing_reference_pool_v4_native_eth_maps_to_weth():
    # normalize_token_addr maps the zero address (V4's native-ETH sentinel)
    # to WETH_ADDR -- see tools.radar_full_scanner.normalize_token_addr.
    zero_addr = "0x" + "00" * 20
    assert is_pricing_reference_pool({"token0": zero_addr, "token1": USDG_ADDR}) is True


def _write_lone_pricing_pool_fixture(tmp_path: Path):
    """A watchlist where the ONLY WETH/USDG pool has no counterparty pool at
    all (single_pool_pair) -- the exact Q1-review scenario: pruning must
    NEVER drop this pool, or eth_price_usd can never be set."""
    registry = {
        "pools": {
            "0xweth_usdg_lone": {"pool": "0xweth_usdg_lone", "token0": WETH_ADDR, "token1": USDG_ADDR, "fee": 0,
                                  "is_v3": False, "is_v4": False, "status": "RESOLVED"},
            "0xkeptv2a": {"pool": "0xkeptv2a", "token0": WETH_ADDR, "token1": OTHER_TOKEN_1, "fee": 0,
                          "is_v3": False, "is_v4": False, "status": "RESOLVED"},
            "0xkeptv2b": {"pool": "0xkeptv2b", "token0": WETH_ADDR, "token1": OTHER_TOKEN_1, "fee": 3000,
                          "is_v3": True, "is_v4": False, "status": "RESOLVED"},
        }
    }
    liquidity_state = {"pool_usd_volume": {k: 5000.0 for k in registry["pools"]}}
    reg_path = tmp_path / "pool_registry.json"
    liq_path = tmp_path / "rh_radar_liquidity_state.json"
    reg_path.write_text(json.dumps(registry), encoding="utf-8")
    liq_path.write_text(json.dumps(liquidity_state), encoding="utf-8")
    return reg_path, liq_path


def test_prune_never_drops_a_lone_pricing_reference_pool(tmp_path: Path):
    reg_path, liq_path = _write_lone_pricing_pool_fixture(tmp_path)
    watchlist, _ = build_watchlist(reg_path, liq_path, min_pool_usd_volume=1000.0)
    assert count_pricing_reference_pools(watchlist) == 1

    pruned, report = prune_watchlist_to_arb_pairs(watchlist)

    assert "0xweth_usdg_lone" in pruned  # NEVER dropped, despite being a single_pool_pair
    assert "0xkeptv2a" in pruned
    assert "0xkeptv2b" in pruned
    assert report["pricing_ref_pools_kept"] == 1
    assert report["pools_dropped_single_pool_pair"] == 0


def test_build_runtime_watchlist_reports_pricing_ref_pools(tmp_path: Path):
    reg_path, liq_path = _write_lone_pricing_pool_fixture(tmp_path)
    watchlist, report = build_runtime_watchlist(
        reg_path, liq_path, min_pool_usd_volume=1000.0, watchlist_mode=WATCHLIST_MODE_ARB_PAIRS,
    )
    assert "0xweth_usdg_lone" in watchlist
    assert report["before_prune"]["pricing_ref_pools"] == 1
    assert report["after_prune"]["pricing_ref_pools"] == 1
    assert report["prune"]["pricing_ref_pools_kept"] == 1


# ---------------------------------------------------------------------------
# R20: --exclude-hooked-v4 / prune_watchlist_exclude_hooked_v4
# ---------------------------------------------------------------------------

TOK_A = "0x" + "aa" * 20
TOK_B = "0x" + "bb" * 20
TOK_C = "0x" + "cc" * 20
NONZERO_HOOKS_1 = "0x" + "cc" * 20
NONZERO_HOOKS_2 = "0x" + "dd" * 20
ZERO_HOOKS = "0x" + "00" * 20


def _write_hooked_v4_fixtures(tmp_path: Path):
    """
    Four pairs, each exercising one _v4_hooks_field_status outcome:
      - P1 (WETH/TOK_A): hookedv4_a (V4, hooks=NONZERO_HOOKS_1, NOT a
        pricing-ref pool) + v2_a (V2). Before hook-exclusion this pair has
        2 pools and both survive arb-pairs pruning. After hook-exclusion,
        hookedv4_a is dropped (hooked_v4_removed_count), which orphans v2_a
        (now the pair's only pool) -- v2_a must ALSO be dropped by the
        re-applied arb-pairs prune.
      - P2 (WETH/USDG): pricing_hooked (V4, hooks=NONZERO_HOOKS_2, IS a
        pricing-ref pool, no partner pool at all) -- must be kept
        (pricing_ref_hooked_kept_count) despite being both hooked AND a
        single_pool_pair.
      - P3 (WETH/TOK_B): unknown_hooks_v4 (V4, 'hooks' field entirely
        missing) + v2_b (V2). unknown_hooks_v4 is kept
        (hooks_unknown_kept_count); the pair still has 2 pools so v2_b is
        untouched.
      - P4 (WETH/TOK_C): zero_hooks_v4 (V4, hooks=ZERO_HOOKS) + v2_c (V2).
        zero_hooks_v4 is kept and counted in NONE of the three new counters.
    """
    registry = {
        "pools": {
            "0xhookedv4a": {"pool": "0xhookedv4a", "token0": WETH_ADDR, "token1": TOK_A, "fee": 3000,
                             "tickSpacing": 60, "hooks": NONZERO_HOOKS_1,
                             "is_v3": False, "is_v4": True, "status": "RESOLVED"},
            "0xv2a": {"pool": "0xv2a", "token0": WETH_ADDR, "token1": TOK_A, "fee": 0,
                      "is_v3": False, "is_v4": False, "status": "RESOLVED"},
            "0xpricinghooked": {"pool": "0xpricinghooked", "token0": WETH_ADDR, "token1": USDG_ADDR, "fee": 3000,
                                 "tickSpacing": 60, "hooks": NONZERO_HOOKS_2,
                                 "is_v3": False, "is_v4": True, "status": "RESOLVED"},
            "0xunknownhooksv4": {"pool": "0xunknownhooksv4", "token0": WETH_ADDR, "token1": TOK_B, "fee": 3000,
                                  "tickSpacing": 60,
                                  # no "hooks" key at all -- missing field.
                                  "is_v3": False, "is_v4": True, "status": "RESOLVED"},
            "0xv2b": {"pool": "0xv2b", "token0": WETH_ADDR, "token1": TOK_B, "fee": 0,
                      "is_v3": False, "is_v4": False, "status": "RESOLVED"},
            "0xzerohooksv4": {"pool": "0xzerohooksv4", "token0": WETH_ADDR, "token1": TOK_C, "fee": 3000,
                               "tickSpacing": 60, "hooks": ZERO_HOOKS,
                               "is_v3": False, "is_v4": True, "status": "RESOLVED"},
            "0xv2c": {"pool": "0xv2c", "token0": WETH_ADDR, "token1": TOK_C, "fee": 0,
                      "is_v3": False, "is_v4": False, "status": "RESOLVED"},
        }
    }
    liquidity_state = {"pool_usd_volume": {k: 5000.0 for k in registry["pools"]}}
    reg_path = tmp_path / "pool_registry.json"
    liq_path = tmp_path / "rh_radar_liquidity_state.json"
    reg_path.write_text(json.dumps(registry), encoding="utf-8")
    liq_path.write_text(json.dumps(liquidity_state), encoding="utf-8")
    return reg_path, liq_path


def test_v4_hooks_field_status_classification():
    from tools.shadow.pool_watchlist import _v4_hooks_field_status

    assert _v4_hooks_field_status({"hooks": ZERO_HOOKS}) == "zero"
    assert _v4_hooks_field_status({"hooks": "0x0"}) == "zero"
    assert _v4_hooks_field_status({"hooks": "0"}) == "zero"
    assert _v4_hooks_field_status({}) == "unknown"
    assert _v4_hooks_field_status({"hooks": None}) == "unknown"
    # R20 fix: an empty/blank string is "unknown", NOT "zero" -- must match
    # tools.rh_radar_rollup.classify_v4_hook, which treats "" (fails
    # `hooks_val.strip()`) as UNKNOWN_HOOKS, not CLEAN. Getting this wrong
    # would let this watchlist filter silently keep-and-treat-as-safe a pool
    # that the offline S2 gate tooling (gate_check.py/daily_report.py, via
    # classify_v4_hook) tags HOOK_UNKNOWN -- exactly the live/offline
    # hook-risk drift this function's docstring says it must avoid.
    assert _v4_hooks_field_status({"hooks": ""}) == "unknown"
    assert _v4_hooks_field_status({"hooks": "   "}) == "unknown"
    assert _v4_hooks_field_status({"hooks": "not-an-address"}) == "unknown"
    # Non-string hooks values (e.g. a registry that encodes hooks as a JSON
    # int) are also "unknown" -- classify_v4_hook explicitly rejects
    # non-str hooks_val the same way.
    assert _v4_hooks_field_status({"hooks": 0}) == "unknown"
    assert _v4_hooks_field_status({"hooks": NONZERO_HOOKS_1}) == "nonzero"


def test_v4_hooks_field_status_matches_classify_v4_hook(tmp_path: Path):
    """
    R20: direct parity check against tools.rh_radar_rollup.classify_v4_hook
    -- the offline gate tool's own hooks-field classifier -- across a battery
    of hooks-field values (including the "" case that previously diverged:
    see the R20 fix note above). For every value, this watchlist filter's
    "nonzero" must line up with classify_v4_hook's "HOOK_RISK", and
    "zero"/"unknown" must line up with its "CLEAN"/"UNKNOWN_HOOKS" -- this is
    exactly the property PR #80's own review flagged as required for S2 gate
    stats not to drift from the live watchlist's exclusions.
    """
    from tools.rh_radar_rollup import classify_v4_hook
    from tools.shadow.pool_watchlist import _v4_hooks_field_status

    cases = [
        ZERO_HOOKS, "0x0", "0", "", "   ", None, "not-an-address",
        0, NONZERO_HOOKS_1, NONZERO_HOOKS_2, "0x", "0X0000000000000000000000000000000000000000",
    ]
    for hooks_val in cases:
        meta = {"hooks": hooks_val} if hooks_val is not None else {}
        watchlist_status = _v4_hooks_field_status(meta)
        registry = {"0xp": {"is_v4": True, **({"hooks": hooks_val} if hooks_val is not None else {})}}
        gate_status = classify_v4_hook("0xp", "uniswap_v4", registry)
        expected = {"zero": "CLEAN", "unknown": "UNKNOWN_HOOKS", "nonzero": "HOOK_RISK"}[watchlist_status]
        assert gate_status == expected, (
            f"hooks={hooks_val!r}: watchlist says {watchlist_status!r} but "
            f"gate_check's classify_v4_hook says {gate_status!r} (expected {expected!r})"
        )


def test_prune_watchlist_exclude_hooked_v4_direct(tmp_path: Path):
    reg_path, liq_path = _write_hooked_v4_fixtures(tmp_path)
    watchlist, _ = build_watchlist(reg_path, liq_path, min_pool_usd_volume=1000.0)
    assert len(watchlist) == 7

    pruned, report = prune_watchlist_exclude_hooked_v4(watchlist)

    assert "0xhookedv4a" not in pruned          # nonzero hooks, not pricing-ref -> dropped
    assert "0xv2a" in pruned                    # this function never touches non-V4 pools directly
    assert "0xpricinghooked" in pruned          # nonzero hooks, but pricing-ref -> kept
    assert "0xunknownhooksv4" in pruned         # missing hooks field -> kept (conservative)
    assert "0xv2b" in pruned
    assert "0xzerohooksv4" in pruned            # zero hooks -> kept, uncounted
    assert "0xv2c" in pruned

    assert report["hooked_v4_removed_count"] == 1
    assert report["hooks_unknown_kept_count"] == 1
    assert report["pricing_ref_hooked_kept_count"] == 1


def test_build_runtime_watchlist_exclude_hooked_v4_off_is_unchanged(tmp_path: Path):
    reg_path, liq_path = _write_hooked_v4_fixtures(tmp_path)

    watchlist_default, report_default = build_runtime_watchlist(
        reg_path, liq_path, min_pool_usd_volume=1000.0, watchlist_mode=WATCHLIST_MODE_ARB_PAIRS,
    )
    watchlist_explicit_off, report_explicit_off = build_runtime_watchlist(
        reg_path, liq_path, min_pool_usd_volume=1000.0, watchlist_mode=WATCHLIST_MODE_ARB_PAIRS,
        exclude_hooked_v4=False,
    )

    # Byte-identical watchlist contents whether the param is omitted or
    # explicitly False.
    assert watchlist_default == watchlist_explicit_off
    # The hooked V4 pool with no partner survives untouched when the feature
    # is off -- proving nothing is pruned by this feature when off.
    assert "0xhookedv4a" in watchlist_default
    assert "0xv2a" in watchlist_default

    for report in (report_default, report_explicit_off):
        assert report["exclude_hooked_v4"] is False
        assert report["hooked_v4_removed_count"] == 0
        assert report["hooks_unknown_kept_count"] == 0
        assert report["pricing_ref_hooked_kept_count"] == 0
        assert report["hooked_v4_reprune"] is None


def test_build_runtime_watchlist_exclude_hooked_v4_on_reprunes_orphans(tmp_path: Path):
    reg_path, liq_path = _write_hooked_v4_fixtures(tmp_path)

    watchlist, report = build_runtime_watchlist(
        reg_path, liq_path, min_pool_usd_volume=1000.0, watchlist_mode=WATCHLIST_MODE_ARB_PAIRS,
        exclude_hooked_v4=True,
    )

    # P1: hooked pool removed, and its now-orphaned V2 partner is ALSO
    # dropped by the re-applied arb-pairs prune.
    assert "0xhookedv4a" not in watchlist
    assert "0xv2a" not in watchlist
    # P2: pricing-ref pool kept despite being hooked and a single_pool_pair.
    assert "0xpricinghooked" in watchlist
    # P3: unknown-hooks V4 pool kept, its priced partner untouched (pair
    # still has 2 pools).
    assert "0xunknownhooksv4" in watchlist
    assert "0xv2b" in watchlist
    # P4: zero-hooks V4 pool kept, its partner untouched.
    assert "0xzerohooksv4" in watchlist
    assert "0xv2c" in watchlist

    assert report["exclude_hooked_v4"] is True
    assert report["hooked_v4_removed_count"] == 1
    assert report["hooks_unknown_kept_count"] == 1
    assert report["pricing_ref_hooked_kept_count"] == 1
    # The re-applied arb-pairs prune must have dropped the orphaned v2_a.
    assert report["hooked_v4_reprune"] is not None
    assert report["hooked_v4_reprune"]["pools_dropped_single_pool_pair"] == 1
    # Final top-level summary fields reflect the fully-pruned watchlist.
    assert report["watchlist_size"] == len(watchlist)


def test_build_runtime_watchlist_report_has_run_summary_keys(tmp_path: Path):
    reg_path, liq_path = _write_hooked_v4_fixtures(tmp_path)
    _watchlist, report = build_runtime_watchlist(
        reg_path, liq_path, min_pool_usd_volume=1000.0, watchlist_mode=WATCHLIST_MODE_ARB_PAIRS,
        exclude_hooked_v4=True,
    )
    assert isinstance(report["exclude_hooked_v4"], bool)
    assert isinstance(report["hooked_v4_removed_count"], int)
    assert isinstance(report["hooks_unknown_kept_count"], int)
    assert isinstance(report["pricing_ref_hooked_kept_count"], int)
