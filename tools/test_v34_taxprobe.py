#!/usr/bin/env python3
# TEST_FIXTURE_ONLY
"""
tools/test_v34_taxprobe.py: Zero-network coverage for R15-TAXV34.

Background: tools/test_v2_taxprobe.py (R14-TAXPROBE) added a real on-chain transfer-tax
probe for V2 legs, because the pre-existing UNSUPPORTED_V2_TRANSFER_TAX check
(tools/v2_quote_adapter.py V2QuoteAdapter.has_transfer_tax) is a pure registry-metadata
lookup with zero on-chain verification. The same blind spot exists for V3 and V4 legs:
- A Uniswap-V3-style pool has no separate router/vault -- the payer transfers the input
  token directly to the real V3 pool CONTRACT address inside the swap callback, exactly
  analogous to V2's own recipient (the real pool address).
- A Uniswap V4 pool has no contract address of its own at all -- every V4 pool is
  accounted inside the single PoolManager singleton (V4_POOL_MANAGER_ADDRESS), and the
  payer settles an ERC-20 input token by transferring it TO that one PoolManager address
  regardless of which specific V4 pool is being swapped against.

This suite covers the new probe_v3_token_transfer_to_pool /
probe_v4_token_transfer_to_poolmanager probes (radar_full_scanner.execute_precision_quotes
now runs these for any V3/V4 leg, mirroring the existing V2 tax-probe loop) and the two new
status field-sets (v3_transfer_tax_*/v4_transfer_tax_*) that share the V2 tax-probe loop's
UNSUPPORTED_TRANSFER_TAX status but are tracked in their own separate counters/breakdowns.

Covers:
1. A measured transfer tax on a V3 leg excludes the candidate as UNSUPPORTED_TRANSFER_TAX
   with v3_transfer_tax_token/recipient/deficit_bps recorded against the REAL V3 pool
   address, gross/net profit None, and the expensive roundtrip-quoter eth_call never made.
2. A measured transfer tax on a V4 leg excludes the candidate as UNSUPPORTED_TRANSFER_TAX
   with v4_transfer_tax_recipient == V4_POOL_MANAGER_ADDRESS (never a pool_a/pool_b value
   -- a V4 "pool" has no address of its own).
3. Zero tax on both a V3 leg and a V4 leg (in the same candidate) does not block it.
4. A failed/untrustworthy probe (sent==0) on a V3 leg, and separately on a V4 leg, is
   classified TAX_PROBE_FAILED and excludes the candidate -- never treated as "0% tax,
   safe to pass" (mirrors test_v2_taxprobe.py's sent==0 coverage).
5. The (token, recipient) probe cache is genuinely hit: (a) a second candidate sharing the
   same V3 pool does not double the V3 probe-related call count; (b) two candidates whose
   V4 legs are DIFFERENT V4 pools but the SAME token do not double the V4 probe call count
   either, because V4's cache key recipient component is always the one PoolManager
   address regardless of which real V4 pool is involved.
6. TAXV34_PROBE_RULE_VERSION changing between runs is caught by the existing quote_params
   fingerprint equality check and refuses --resume-partial via ResumeMismatchError
   (mirrors test_v2_taxprobe.py's V2_TAX_PROBE_RULE_VERSION coverage).

Uses the same DepthGateMockClient/selectors as tools/test_v2_depth_gate.py (imported from
there, not duplicated) -- its probeTransfer simulation is recipient-agnostic (it only
decodes the token address and amount out of the calldata, never the recipient), so it
works unmodified for a V3-pool-address or V4-PoolManager-address recipient exactly as it
does for a V2 pool address. _v4_meta and the V3/V4 candidate builder are new, local to
this file (V4 "pools" have no contract address of their own -- pool_a/pool_b for a V4 leg
in this suite are placeholder 32-byte PoolId-shaped hex strings, never dereferenced as an
address anywhere in the V4 tax-probe path).
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any, Dict

import pytest

from tools.radar_full_scanner import (
    ResumeMismatchError,
    STATE_OVERRIDE_ADDR,
    TAXV34_PROBE_RULE_VERSION,
    V2_DEPTH_RULE_VERSION,
    V2_TAX_PROBE_AMOUNT_DEFAULT,
    V2_TAX_PROBE_RULE_VERSION,
    V2_TRANSFER_TAX_TOLERANCE_BPS_DEFAULT,
    V4_POOL_MANAGER_ADDRESS,
    WETH_ADDR,
    USDG_ADDR,
    compute_sampling_fingerprint,
    execute_precision_quotes,
    validate_resume_consistency,
    write_sampling_meta,
)
from tools.test_v2_depth_gate import (
    BALANCE_OF_SELECTOR,
    PROBE_TRANSFER_SELECTOR,
    DepthGateMockClient,
    _v3_meta,
)
from tools.conftest import requires_solc


# _v3_meta (imported from tools.test_v2_depth_gate) hardcodes token0=WETH_ADDR,
# token1=USDG_ADDR for EVERY V3 pool it builds. A V3-vs-V4 candidate's V4 leg must use
# tokens that do NOT overlap with those, or a test aimed at the V4 leg's tax/probe-failure
# behavior would actually get caught by the V3 leg's own (also real) probe of WETH/USDG
# into the V3 pool first -- these two addresses exist so V4-leg-specific test scenarios
# are unambiguous.
V4_LEG_TOKEN_A = "0x" + "4a" * 20
V4_LEG_TOKEN_B = "0x" + "4b" * 20


def _v4_meta(pool_id: str, token0: str = V4_LEG_TOKEN_A, token1: str = V4_LEG_TOKEN_B) -> Dict[str, Any]:
    """A resolved V4 pool's metadata. Real V4 meta carries the same token0/token1 field
    names as V2/V3 (confirmed against encode_v4_pool_key_bytes, which reads
    meta["token0"]/meta["token1"] with no venue-specific branching) plus V4-only PoolKey
    fields (fee/tickSpacing/hooks) that this suite's tax-probe path never reads. Defaults
    to V4_LEG_TOKEN_A/B (not WETH/USDG) to keep V4-leg test scenarios independent of the
    V3 leg's own (also real) WETH/USDG probe -- see the module-level comment above."""
    return {
        "pool": pool_id,
        "token0": token0,
        "token1": token1,
        "fee": 3000,
        "tickSpacing": 60,
        "hooks": "0x0000000000000000000000000000000000000000",
        "is_v3": False,
        "is_v4": True,
        "venue": "uniswap_v4",
        "status": "RESOLVED",
    }


def _candidate(pool_a: str, pool_b: str, open_block: int, token0: str, token1: str, episode_id: str) -> Dict[str, Any]:
    return {
        "episode_id": episode_id,
        "open_block": open_block,
        "pool_a": pool_a,
        "pool_b": pool_b,
        "tokens": [token0, token1],
        "pair": "WETH/USDG",
        "type": "CROSS_POOL",
    }


def _v3_v4_candidate(pool_v3: str, pool_v4: str, open_block: int, episode_id: str):
    """A V3-vs-V4 CROSS_POOL candidate: pool_a is a real V3 pool address, pool_b is a V4
    PoolId-shaped placeholder (never dereferenced as an address by the V4 tax-probe path
    -- the real recipient for a V4 leg is always V4_POOL_MANAGER_ADDRESS, not pool_b)."""
    resolved_pools = {
        pool_v3: _v3_meta(pool_v3),
        pool_v4: _v4_meta(pool_v4),
    }
    cand = _candidate(pool_v3, pool_v4, open_block, WETH_ADDR, USDG_ADDR, episode_id)
    return resolved_pools, cand


# ---------------------------------------------------------------------------
# 1. A measured transfer tax on a V3 leg excludes the candidate, recorded against the
#    real V3 pool address.
# ---------------------------------------------------------------------------

@requires_solc
def test_v3_measured_transfer_tax_excludes_candidate():
    pool_v3 = "0x" + "aa" * 20
    pool_v4 = "0x" + "bb" * 32  # PoolId-shaped placeholder, never used as an address
    resolved_pools, cand = _v3_v4_candidate(pool_v3, pool_v4, 70000200, "ep-v3tax-5pct")

    client = DepthGateMockClient(
        roundtrip_result_hex=None,  # must never be consulted: excluded before the quote
        token_tax_bps={WETH_ADDR: 500.0},  # 5.00%
    )

    results, stats = execute_precision_quotes(
        client=client, sampled_candidates=[cand], resolved_pools=resolved_pools,
    )

    r = results[0]
    assert r["status"] == "UNSUPPORTED_TRANSFER_TAX"
    assert r["v3_transfer_tax_token"] == WETH_ADDR
    assert r["v3_transfer_tax_recipient"] == pool_v3
    # amount=10**18 (V2_TAX_PROBE_AMOUNT_DEFAULT), tax_bps=500 -> deficit_bps = 500.0
    # exactly (bit-exact, not "approximately 5%").
    assert r["v3_transfer_tax_deficit_bps"] == 500.0
    assert r["gross_profit_usdg"] is None
    assert r["net_profit_usdg"] is None
    assert stats["v3_transfer_tax_probe_excluded_count"] == 1
    assert stats["v3_tax_probe_failed_count"] == 0
    by_token = stats["v3_transfer_tax_exclusions_by_token"][WETH_ADDR]
    assert by_token["excluded_count"] == 1
    assert by_token["samples"] == [{"recipient": pool_v3, "deficit_bps": 500.0}]
    # Not miscounted as a V2 or V4 exclusion.
    assert stats["v2_transfer_tax_probe_excluded_count"] == 0
    assert stats["v4_transfer_tax_probe_excluded_count"] == 0

    quoter_calls = [
        c for c in client.call_history
        if c[0] == STATE_OVERRIDE_ADDR and not c[1].startswith(PROBE_TRANSFER_SELECTOR)
    ]
    assert quoter_calls == []


# ---------------------------------------------------------------------------
# 2. A measured transfer tax on a V4 leg excludes the candidate, recorded against the
#    V4 PoolManager singleton -- never a pool_a/pool_b value.
# ---------------------------------------------------------------------------

@requires_solc
def test_v4_measured_transfer_tax_excludes_candidate():
    pool_v3 = "0x" + "cc" * 20
    pool_v4 = "0x" + "dd" * 32
    resolved_pools, cand = _v3_v4_candidate(pool_v3, pool_v4, 70000201, "ep-v4tax-3pct")

    client = DepthGateMockClient(
        roundtrip_result_hex=None,
        # V3 leg (WETH/USDG, hardcoded by _v3_meta) clean; V4 leg (V4_LEG_TOKEN_A/B)
        # taxed on V4_LEG_TOKEN_B -- see the V4_LEG_TOKEN_A/B module comment for why the
        # V4 leg must use tokens distinct from the V3 leg's WETH/USDG.
        token_tax_bps={WETH_ADDR: 0.0, USDG_ADDR: 0.0, V4_LEG_TOKEN_B: 300.0},
    )

    results, stats = execute_precision_quotes(
        client=client, sampled_candidates=[cand], resolved_pools=resolved_pools,
    )

    r = results[0]
    assert r["status"] == "UNSUPPORTED_TRANSFER_TAX"
    assert r["v4_transfer_tax_token"] == V4_LEG_TOKEN_B
    assert r["v4_transfer_tax_recipient"] == V4_POOL_MANAGER_ADDRESS
    assert r["v4_transfer_tax_recipient"] not in (pool_v3, pool_v4)
    assert r["v4_transfer_tax_deficit_bps"] == 300.0
    assert r["gross_profit_usdg"] is None
    assert r["net_profit_usdg"] is None
    assert stats["v4_transfer_tax_probe_excluded_count"] == 1
    assert stats["v4_tax_probe_failed_count"] == 0
    by_token = stats["v4_transfer_tax_exclusions_by_token"][V4_LEG_TOKEN_B]
    assert by_token["samples"] == [{"recipient": V4_POOL_MANAGER_ADDRESS, "deficit_bps": 300.0}]
    # The V3 leg was clean and did not itself exclude the candidate.
    assert stats["v3_transfer_tax_probe_excluded_count"] == 0


# ---------------------------------------------------------------------------
# 3. Zero tax on both a V3 leg and a V4 leg does not block the candidate.
# ---------------------------------------------------------------------------

@requires_solc
def test_v3_and_v4_zero_tax_does_not_block_candidate():
    pool_v3 = "0x" + "ee" * 20
    pool_v4 = "0x" + "ff" * 32
    resolved_pools, cand = _v3_v4_candidate(pool_v3, pool_v4, 70000202, "ep-v34tax-0pct")

    client = DepthGateMockClient(
        roundtrip_result_hex=None,
        token_tax_bps={},  # every token 0% tax
    )

    results, stats = execute_precision_quotes(
        client=client, sampled_candidates=[cand], resolved_pools=resolved_pools,
    )

    r = results[0]
    # Not excluded by either tax probe -- it proceeds to the (unmocked) roundtrip quoter,
    # which fails because roundtrip_result_hex=None here; the point under test is that it
    # got PAST both tax probes, not the final quoting outcome.
    assert r["status"] != "UNSUPPORTED_TRANSFER_TAX"
    assert stats["v3_transfer_tax_probe_excluded_count"] == 0
    assert stats["v3_tax_probe_failed_count"] == 0
    assert stats["v4_transfer_tax_probe_excluded_count"] == 0
    assert stats["v4_tax_probe_failed_count"] == 0


# ---------------------------------------------------------------------------
# 4. sent=0 is TAX_PROBE_FAILED, never treated as "0% tax, safe to pass" -- on a V3 leg
#    and, separately, on a V4 leg.
# ---------------------------------------------------------------------------

@requires_solc
def test_v3_sent_zero_is_probe_failed_not_passed():
    pool_v3 = "0x" + "11" * 20
    pool_v4 = "0x" + "22" * 32
    resolved_pools, cand = _v3_v4_candidate(pool_v3, pool_v4, 70000203, "ep-v3-sentzero")

    client = DepthGateMockClient(
        roundtrip_result_hex=None,
        sent_zero_tokens={WETH_ADDR},
    )

    results, stats = execute_precision_quotes(
        client=client, sampled_candidates=[cand], resolved_pools=resolved_pools,
    )

    r = results[0]
    assert r["status"] == "UNSUPPORTED_TRANSFER_TAX"
    assert r["v3_transfer_tax_probe_status"] == "TAX_PROBE_FAILED"
    assert r["gross_profit_usdg"] is None
    assert stats["v3_tax_probe_failed_count"] == 1
    assert stats["v3_transfer_tax_probe_excluded_count"] == 0
    by_token = stats["v3_transfer_tax_exclusions_by_token"][WETH_ADDR]
    assert by_token["probe_failed_count"] == 1
    assert by_token["excluded_count"] == 0
    assert by_token["samples"] == []


@requires_solc
def test_v4_sent_zero_is_probe_failed_not_passed():
    pool_v3 = "0x" + "33" * 20
    pool_v4 = "0x" + "44" * 32
    resolved_pools, cand = _v3_v4_candidate(pool_v3, pool_v4, 70000204, "ep-v4-sentzero")

    client = DepthGateMockClient(
        roundtrip_result_hex=None,
        token_tax_bps={WETH_ADDR: 0.0, USDG_ADDR: 0.0},  # V3 leg clean
        sent_zero_tokens={V4_LEG_TOKEN_A},  # V4 leg probe never moved anything
    )

    results, stats = execute_precision_quotes(
        client=client, sampled_candidates=[cand], resolved_pools=resolved_pools,
    )

    r = results[0]
    assert r["status"] == "UNSUPPORTED_TRANSFER_TAX"
    assert r["v4_transfer_tax_probe_status"] == "TAX_PROBE_FAILED"
    assert r["v4_transfer_tax_recipient"] == V4_POOL_MANAGER_ADDRESS
    assert r["gross_profit_usdg"] is None
    assert stats["v4_tax_probe_failed_count"] == 1
    assert stats["v4_transfer_tax_probe_excluded_count"] == 0
    by_token = stats["v4_transfer_tax_exclusions_by_token"][V4_LEG_TOKEN_A]
    assert by_token["probe_failed_count"] == 1
    assert by_token["samples"] == []


# ---------------------------------------------------------------------------
# 5a. (token, recipient) probe cache hit: a second candidate sharing the same V3 pool
#     does not double the V3 probe-related call count.
# ---------------------------------------------------------------------------

@requires_solc
def test_v3_tax_probe_cache_hit_avoids_repeated_calls():
    pool_v3 = "0x" + "55" * 20
    pool_v4 = "0x" + "66" * 32
    resolved_pools, cand1 = _v3_v4_candidate(pool_v3, pool_v4, 70000205, "ep-v3cache-1")
    _, cand2 = _v3_v4_candidate(pool_v3, pool_v4, 70000206, "ep-v3cache-2")

    client = DepthGateMockClient(
        roundtrip_result_hex=None,
        token_tax_bps={},  # 0% tax: both candidates fully probe both legs
    )

    execute_precision_quotes(
        client=client, sampled_candidates=[cand1, cand2], resolved_pools=resolved_pools,
    )

    # Decode each probeTransfer call's 2nd argument (recipient) to isolate the calls that
    # actually targeted the V3 pool (calldata layout: selector(4B) + token(32B) +
    # recipient(32B) + amount(32B), matching DepthGateMockClient's own decoding). The V3
    # pool has two tokens (WETH, USDG per _v3_meta) each probed once and cached, so the
    # expected total across BOTH candidates is 2 (one per token), not 1.
    probe_calls_to_v3_pool = [
        c for c in client.call_history
        if c[1].startswith(PROBE_TRANSFER_SELECTOR) and int(c[1][10:][64:128], 16) == int(pool_v3, 16)
    ]
    assert len(probe_calls_to_v3_pool) == 2, (
        f"expected exactly 2 probeTransfer calls (WETH, USDG) -> {pool_v3} cached across "
        f"both candidates, got {len(probe_calls_to_v3_pool)}"
    )


# ---------------------------------------------------------------------------
# 5b. (token, recipient) probe cache hit for V4: two candidates whose V4 legs are
#     DIFFERENT V4 pools but the SAME token do not double the V4 probe call count --
#     V4's cache key recipient component is always V4_POOL_MANAGER_ADDRESS regardless of
#     which real V4 pool is involved.
# ---------------------------------------------------------------------------

@requires_solc
def test_v4_tax_probe_cache_collapses_across_different_pools_same_token():
    pool_v3 = "0x" + "77" * 20
    pool_v4_first = "0x" + "88" * 32
    pool_v4_second = "0x" + "99" * 32
    resolved_pools_1, cand1 = _v3_v4_candidate(pool_v3, pool_v4_first, 70000207, "ep-v4cache-1")
    resolved_pools_2, cand2 = _v3_v4_candidate(pool_v3, pool_v4_second, 70000208, "ep-v4cache-2")
    resolved_pools = {**resolved_pools_1, **resolved_pools_2}

    client = DepthGateMockClient(
        roundtrip_result_hex=None,
        token_tax_bps={},
    )

    execute_precision_quotes(
        client=client, sampled_candidates=[cand1, cand2], resolved_pools=resolved_pools,
    )

    probe_calls_to_poolmanager = [
        c for c in client.call_history
        if c[1].startswith(PROBE_TRANSFER_SELECTOR)
        and int(c[1][10:][64:128], 16) == int(V4_POOL_MANAGER_ADDRESS, 16)
        and int(c[1][10:][0:64][-40:], 16) == int(V4_LEG_TOKEN_A, 16)
    ]
    assert len(probe_calls_to_poolmanager) == 1, (
        f"expected exactly 1 probeTransfer call for (V4_LEG_TOKEN_A, PoolManager) even "
        f"though {pool_v4_first} and {pool_v4_second} are different V4 pools, got "
        f"{len(probe_calls_to_poolmanager)}"
    )


# ---------------------------------------------------------------------------
# 6. TAXV34_PROBE_RULE_VERSION changing between runs is caught by the existing
#    quote_params fingerprint equality check and refuses --resume-partial.
# ---------------------------------------------------------------------------

def _fp(taxv34_rule_version):
    return compute_sampling_fingerprint(
        [{"episode_id": "a"}],
        tail_count=1,
        body_strata_count=0,
        samples_per_stratum=0,
        random_seed=42,
        max_freshness_blocks=50,
        max_excess_bps=50000.0,
        quote_params={
            "v2_min_depth_usd": 1000.0,
            "v2_depth_rule_version": V2_DEPTH_RULE_VERSION,
            "v2_tax_probe_amount": V2_TAX_PROBE_AMOUNT_DEFAULT,
            "v2_tax_tolerance_bps": V2_TRANSFER_TAX_TOLERANCE_BPS_DEFAULT,
            "v2_tax_probe_rule_version": V2_TAX_PROBE_RULE_VERSION,
            "taxv34_probe_rule_version": taxv34_rule_version,
        },
    )


def test_identical_taxv34_rule_version_resume_fine():
    with tempfile.TemporaryDirectory() as d:
        ck = Path(d) / "out.json.partial.jsonl"
        write_sampling_meta(ck, _fp(TAXV34_PROBE_RULE_VERSION))
        validate_resume_consistency(ck, _fp(TAXV34_PROBE_RULE_VERSION))  # must not raise


def test_differing_taxv34_rule_version_refuses_resume():
    with tempfile.TemporaryDirectory() as d:
        ck = Path(d) / "out.json.partial.jsonl"
        write_sampling_meta(ck, _fp(TAXV34_PROBE_RULE_VERSION))
        with pytest.raises(ResumeMismatchError, match="quote_params"):
            validate_resume_consistency(ck, _fp(TAXV34_PROBE_RULE_VERSION + 1))
