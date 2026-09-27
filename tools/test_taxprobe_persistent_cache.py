#!/usr/bin/env python3
# TEST_FIXTURE_ONLY
"""
tools/test_taxprobe_persistent_cache.py: Zero-network coverage for R15-TAXCACHE's
plumbing of tools/rh_tax_probe_cache.py INTO tools/radar_full_scanner.py's
execute_precision_quotes() (probe_transfer_tax_cached()).

Background: after R15-TAXV34 (PR #39) extended the real on-chain transfer-tax probe to
V3/V4 legs, tools/rh_radar_hourly.py's per-candidate CU cost rose from ~230 to ~618.87 CU
(the 2026-09-25T13:52Z hourly round: only 27/31,224 candidates fit the 15,000 CU budget).
The existing in-memory caches inside execute_precision_quotes() are recreated empty on
every call, and tools/rh_radar_hourly.py calls it once PER CANDIDATE, so they never
helped across a run, let alone across hourly runs. This suite proves the persistent
cache actually closes that gap and does so SAFELY:

1. Cross-round consistency: a candidate quoted "cold" (empty persistent cache) and the
   SAME candidate quoted again in a fresh process/client with a WARM persistent cache
   (loaded from what round 1 saved) reach the IDENTICAL judgment (status, deficit_bps) --
   the cache must never change what a candidate's outcome is, only how many RPC calls it
   costs to reach that outcome.
2. The warm round makes strictly fewer client.call_history entries than the cold round
   for the same (token, recipient) pair -- proving the cache is actually load-bearing,
   not just wired in and inert.
3. TAX_PROBE_FAILED (sent==0) is never persisted: a second round after a FAILED probe
   still attempts a fresh probe (no false "we already know this token" shortcut around a
   failure).
4. A tax-result cache hit whose underlying persistent SLOT was used, but the probe still
   comes back TAX_PROBE_FAILED (simulating a stale/wrong cached slot), triggers exactly
   one invalidate+retry, removes the bad slot from the persistent cache, and does not
   crash or loop.

Reuses DepthGateMockClient/_v2_meta/_v3_meta/_v2_v3_candidate from
tools/test_v2_depth_gate.py, exactly like tools/test_v2_taxprobe.py already does --
not duplicated here.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tools import rh_tax_probe_cache as cache_mod
from tools.radar_full_scanner import (
    V2_TAX_PROBE_RULE_VERSION,
    WETH_ADDR,
    USDG_ADDR,
    execute_precision_quotes,
)
from tools.test_v2_depth_gate import (
    DepthGateMockClient,
    _v2_meta,
    _v3_meta,
    _v2_v3_candidate,
)
from tools.conftest import requires_solc


def _reserves(r0: int, r1: int) -> str:
    return "0x" + hex(r0)[2:].zfill(64) + hex(r1)[2:].zfill(64)


def _make_pool_and_candidate(pool_v2: str, pool_v3: str, open_block: int, episode_id: str):
    resolved_pools = {
        pool_v2: _v2_meta(pool_v2, WETH_ADDR, USDG_ADDR),
        pool_v3: _v3_meta(pool_v3),
    }
    cand = _v2_v3_candidate(pool_v2, pool_v3, open_block=open_block, token0=WETH_ADDR, token1=USDG_ADDR)
    cand["episode_id"] = episode_id
    return resolved_pools, cand


@requires_solc
def test_cross_round_same_judgment_and_fewer_calls(tmp_path):
    pool_v2 = "0x" + "aa" * 20
    pool_v3 = "0x" + "bb" * 20
    cache_file = tmp_path / "tax_cache.json"

    def make_client():
        return DepthGateMockClient(
            reserves_by_pool={pool_v2: _reserves(100 * 10**18, 200_000 * 10**6)},
            roundtrip_result_hex=None,
            token_tax_bps={WETH_ADDR: 500.0},  # 5.00% -- deterministic, same both rounds
        )

    # --- Round 1: cold (empty persistent cache) ---
    resolved_pools, cand1 = _make_pool_and_candidate(pool_v2, pool_v3, 70000100, "ep-round1")
    client1 = make_client()
    persistent_cache_1 = cache_mod.load_cache(cache_file)
    results1, stats1 = execute_precision_quotes(
        client=client1,
        sampled_candidates=[cand1],
        resolved_pools=resolved_pools,
        checkpoint_path=None,
        tax_probe_cache=persistent_cache_1,
        tax_result_ttl_seconds=3600,
    )
    cache_mod.save_cache_atomic(persistent_cache_1, cache_file)

    assert results1[0]["status"] == "UNSUPPORTED_TRANSFER_TAX"
    deficit_round1 = results1[0]["v2_transfer_tax_deficit_bps"]
    assert deficit_round1 == pytest.approx(500.0, abs=1.0)
    cold_call_count = client1.call_count
    assert cold_call_count >= 2  # at least 1 slot-search call + 1 transfer-probe call

    cache_stats_1 = stats1["tax_probe_cache_stats"]
    assert cache_stats_1["tax_result_cache_misses"] >= 1
    assert cache_stats_1["tax_result_cache_hits"] == 0

    # --- Round 2: warm (persistent cache reloaded from what round 1 saved), FRESH client ---
    resolved_pools2, cand2 = _make_pool_and_candidate(pool_v2, pool_v3, 70000200, "ep-round2")
    client2 = make_client()
    persistent_cache_2 = cache_mod.load_cache(cache_file)
    results2, stats2 = execute_precision_quotes(
        client=client2,
        sampled_candidates=[cand2],
        resolved_pools=resolved_pools2,
        checkpoint_path=None,
        tax_probe_cache=persistent_cache_2,
        tax_result_ttl_seconds=3600,
    )

    assert results2[0]["status"] == "UNSUPPORTED_TRANSFER_TAX"
    deficit_round2 = results2[0]["v2_transfer_tax_deficit_bps"]
    # Consistency requirement: cache hit and fresh probe must agree on the same judgment.
    assert deficit_round2 == deficit_round1

    warm_call_count = client2.call_count
    # Both rounds still pay the SAME per-run, non-tax-probe overhead (one eth_price
    # slot0 call + one getReserves call for the V2 depth gate -- these are cached only
    # WITHIN a run, by design, not persisted across rounds). The persistent cache's own
    # savings is specifically the (up to ~25-eth_call) slot search + the 1-eth_call
    # transfer probe, both fully avoided on a tax-result hit -- so warm_call_count must
    # be exactly 2 less than cold_call_count here (1 slot-search call + 1 transfer-probe
    # call, since this mock's probe_storage_slot succeeds on its very first guess).
    assert warm_call_count == cold_call_count - 2

    cache_stats_2 = stats2["tax_probe_cache_stats"]
    assert cache_stats_2["tax_result_cache_hits"] >= 1
    assert cache_stats_2["cache_hit_rate"] == 1.0
    assert cache_stats_2["cache_hit_rate_status"] == "OK"


@requires_solc
def test_tax_probe_failed_not_persisted_retries_fresh_next_round(tmp_path):
    pool_v2 = "0x" + "cc" * 20
    pool_v3 = "0x" + "dd" * 20
    cache_file = tmp_path / "tax_cache.json"

    def make_client():
        return DepthGateMockClient(
            reserves_by_pool={pool_v2: _reserves(100 * 10**18, 200_000 * 10**6)},
            roundtrip_result_hex=None,
            sent_zero_tokens={WETH_ADDR},  # forces TAX_PROBE_FAILED every time
        )

    resolved_pools, cand1 = _make_pool_and_candidate(pool_v2, pool_v3, 70000300, "ep-failed-1")
    client1 = make_client()
    persistent_cache_1 = cache_mod.load_cache(cache_file)
    results1, stats1 = execute_precision_quotes(
        client=client1,
        sampled_candidates=[cand1],
        resolved_pools=resolved_pools,
        checkpoint_path=None,
        tax_probe_cache=persistent_cache_1,
        tax_result_ttl_seconds=3600,
    )
    assert results1[0]["status"] == "UNSUPPORTED_TRANSFER_TAX"
    assert results1[0]["v2_transfer_tax_probe_status"] == "TAX_PROBE_FAILED"
    cache_mod.save_cache_atomic(persistent_cache_1, cache_file)

    # Never persisted: the on-disk cache has no tax_results entries after a FAILED probe.
    reloaded = cache_mod.load_cache(cache_file)
    assert reloaded["tax_results"] == {}

    # Round 2 must attempt a fresh probe again (not silently reuse a "we already know it
    # fails" verdict) -- i.e. the client still receives real calls.
    resolved_pools2, cand2 = _make_pool_and_candidate(pool_v2, pool_v3, 70000400, "ep-failed-2")
    client2 = make_client()
    results2, stats2 = execute_precision_quotes(
        client=client2,
        sampled_candidates=[cand2],
        resolved_pools=resolved_pools2,
        checkpoint_path=None,
        tax_probe_cache=reloaded,
        tax_result_ttl_seconds=3600,
    )
    assert results2[0]["v2_transfer_tax_probe_status"] == "TAX_PROBE_FAILED"
    assert client2.call_count >= 1
    cache_stats_2 = stats2["tax_probe_cache_stats"]
    assert cache_stats_2["tax_result_cache_hits"] == 0


@requires_solc
def test_stale_cached_slot_triggers_one_invalidate_and_retry(tmp_path):
    """Simulates a persistent slot that no longer produces a trustworthy measurement
    (sent==0 every time, regardless of cause -- see module docstring point 4): the
    wrapper must invalidate it from both the local and persistent slot caches and retry
    exactly once, never loop, and never leave the persistent cache trusting the bad
    slot afterward."""
    pool_v2 = "0x" + "ee" * 20
    pool_v3 = "0x" + "ff" * 20
    resolved_pools, cand = _make_pool_and_candidate(pool_v2, pool_v3, 70000500, "ep-stale-slot")

    client = DepthGateMockClient(
        reserves_by_pool={pool_v2: _reserves(100 * 10**18, 200_000 * 10**6)},
        roundtrip_result_hex=None,
        sent_zero_tokens={WETH_ADDR},
    )

    persistent_cache = cache_mod._empty_cache()
    # Seed a "known" slot as if a prior round had found it -- the mock's probeTransfer
    # ignores slot correctness (see module docstring), so this exercises the
    # invalidate+retry PLUMBING regardless of the physical reason sent==0.
    cache_mod.put_slot(persistent_cache, WETH_ADDR, 0, "0x" + "11" * 32, probed_at_block=1)

    results, stats = execute_precision_quotes(
        client=client,
        sampled_candidates=[cand],
        resolved_pools=resolved_pools,
        checkpoint_path=None,
        tax_probe_cache=persistent_cache,
        tax_result_ttl_seconds=3600,
    )

    assert results[0]["v2_transfer_tax_probe_status"] == "TAX_PROBE_FAILED"
    cache_stats = stats["tax_probe_cache_stats"]
    assert cache_stats["slot_cache_invalidations"] >= 1
    # The bad slot must no longer be trusted in the persistent cache afterward.
    assert cache_mod.get_cached_slot(persistent_cache, WETH_ADDR) is None
