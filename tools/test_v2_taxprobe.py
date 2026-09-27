#!/usr/bin/env python3
# TEST_FIXTURE_ONLY
"""
tools/test_v2_taxprobe.py: Zero-network coverage for R14-TAXPROBE.

Background: execution-level verification (~/r14_artifacts/v2exec/V2_EXEC_VERIFY.json,
read-only) found 36/60 executed V2-requoted candidates reverting "UniswapV2: K", 100% of
them with a real fee-on-transfer base token (NET 0xca9c78dd... 5%,
0x20024e48...7777 3%) being pushed into the real V2 pool as the leg receiving that
token -- a tax the pre-existing UNSUPPORTED_V2_TRANSFER_TAX check never caught, because
that check (tools/v2_quote_adapter.py V2QuoteAdapter.has_transfer_tax) is a pure
registry-metadata flag lookup with zero on-chain verification. This suite covers the new
REAL on-chain probe (tools.r13h4_exec_sim.probe_storage_slot + test_transfer_tax, the
same ExecSimArb.probeTransfer mechanism already reviewed/shipped for R14-EXECV) that
radar_full_scanner.execute_precision_quotes now runs for any V2 leg that clears the
depth gate.

Covers:
1. A measured 5% transfer tax (matching the real NET token's rate) excludes the
   candidate as UNSUPPORTED_TRANSFER_TAX with the exact deficit_bps recorded.
2. A measured 0% tax does not block the candidate (it proceeds to a real quote).
3. sent=0 (an invalid/untrustworthy measurement) is classified TAX_PROBE_FAILED and
   excludes the candidate -- it is NEVER treated as "0% tax, safe to pass".
4. The (token, recipient) probe cache is genuinely hit on a second candidate sharing the
   same V2 pool: the number of balanceOf/probeTransfer calls does not double.
5. v2_tax_probe_amount / v2_tax_tolerance_bps / v2_tax_probe_rule_version changing
   between runs is caught by the existing quote_params fingerprint equality check and
   refuses --resume-partial.

Uses the same DepthGateMockClient/helpers as tools/test_v2_depth_gate.py (imported from
there, not duplicated), which simulates tools.r13h4_exec_sim's probe_storage_slot/
test_transfer_tax state-override protocol.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from tools.radar_full_scanner import (
    ResumeMismatchError,
    STATE_OVERRIDE_ADDR,
    V2_TAX_PROBE_AMOUNT_DEFAULT,
    V2_TAX_PROBE_RULE_VERSION,
    V2_TRANSFER_TAX_TOLERANCE_BPS_DEFAULT,
    V2_DEPTH_RULE_VERSION,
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
    _v2_meta,
    _v2_v3_candidate,
    _v3_meta,
)
from tools.conftest import requires_solc


def _make_pool_and_candidate(pool_v2: str, pool_v3: str, open_block: int, episode_id: str):
    resolved_pools = {
        pool_v2: _v2_meta(pool_v2, WETH_ADDR, USDG_ADDR),
        pool_v3: _v3_meta(pool_v3),
    }
    cand = _v2_v3_candidate(pool_v2, pool_v3, open_block=open_block, token0=WETH_ADDR, token1=USDG_ADDR)
    cand["episode_id"] = episode_id
    return resolved_pools, cand


# ---------------------------------------------------------------------------
# 1. A measured 5% transfer tax excludes the candidate with the exact deficit recorded.
# ---------------------------------------------------------------------------

@requires_solc
def test_v2_measured_5pct_transfer_tax_excludes_candidate():
    pool_v2 = "0x" + "aa" * 20
    pool_v3 = "0x" + "bb" * 20
    resolved_pools, cand = _make_pool_and_candidate(pool_v2, pool_v3, 70000100, "ep-tax-5pct")

    # Plenty of reserves to clear the depth gate; only the tax probe is under test here.
    client = DepthGateMockClient(
        reserves_by_pool={pool_v2: _reserves(100 * 10**18, 200_000 * 10**6)},
        roundtrip_result_hex=None,  # must never be consulted: excluded before the quote
        token_tax_bps={WETH_ADDR: 500.0},  # 5.00% -- matches the real NET token's rate
    )

    results, stats = execute_precision_quotes(
        client=client, sampled_candidates=[cand], resolved_pools=resolved_pools, v2_min_depth_usd=1000.0,
    )

    r = results[0]
    assert r["status"] == "UNSUPPORTED_TRANSFER_TAX"
    assert r["v2_transfer_tax_token"] == WETH_ADDR
    assert r["v2_transfer_tax_recipient"] == pool_v2
    # amount=10**18 (V2_TAX_PROBE_AMOUNT_DEFAULT), tax_bps=500 -> received =
    # amount - amount*500//10000 = amount*0.95 exactly (10**18 is divisible by 20), so
    # deficit_bps = 500.0 exactly -- bit-exact, not "approximately 5%".
    assert r["v2_transfer_tax_deficit_bps"] == 500.0
    assert r["gross_profit_usdg"] is None
    assert stats["v2_transfer_tax_probe_excluded_count"] == 1
    assert stats["v2_tax_probe_failed_count"] == 0
    by_token = stats["v2_transfer_tax_exclusions_by_token"][WETH_ADDR]
    assert by_token["excluded_count"] == 1
    assert by_token["samples"] == [{"recipient": pool_v2, "deficit_bps": 500.0}]

    # The expensive roundtrip-quoter eth_call must never have been made.
    quoter_calls = [
        c for c in client.call_history
        if c[0] == STATE_OVERRIDE_ADDR and not c[1].startswith(PROBE_TRANSFER_SELECTOR)
    ]
    assert quoter_calls == []


def _reserves(reserve0: int, reserve1: int) -> str:
    def w(v):
        return hex(v)[2:].zfill(64)
    return "0x" + w(reserve0) + w(reserve1) + w(0)


# ---------------------------------------------------------------------------
# 2. A measured 0% tax does not block the candidate.
# ---------------------------------------------------------------------------

@requires_solc
def test_v2_zero_tax_does_not_block_candidate():
    pool_v2 = "0x" + "cc" * 20
    pool_v3 = "0x" + "dd" * 20
    resolved_pools, cand = _make_pool_and_candidate(pool_v2, pool_v3, 70000101, "ep-tax-0pct")

    client = DepthGateMockClient(
        reserves_by_pool={pool_v2: _reserves(100 * 10**18, 200_000 * 10**6)},
        roundtrip_result_hex=None,
        token_tax_bps={},  # default: every token 0% tax
    )

    results, stats = execute_precision_quotes(
        client=client, sampled_candidates=[cand], resolved_pools=resolved_pools, v2_min_depth_usd=1000.0,
    )

    r = results[0]
    # Not excluded by the tax probe -- it proceeds to the (unmocked) roundtrip quoter,
    # which reverts because roundtrip_result_hex=None here; the point under test is that
    # it got PAST the tax probe, not the final quoting outcome.
    assert r["status"] != "UNSUPPORTED_TRANSFER_TAX"
    assert stats["v2_transfer_tax_probe_excluded_count"] == 0
    assert stats["v2_tax_probe_failed_count"] == 0


# ---------------------------------------------------------------------------
# 3. sent=0 is TAX_PROBE_FAILED, never treated as "0% tax, safe to pass".
# ---------------------------------------------------------------------------

@requires_solc
def test_v2_sent_zero_is_probe_failed_not_passed():
    pool_v2 = "0x" + "ee" * 20
    pool_v3 = "0x" + "ff11" + "22" * 18
    resolved_pools, cand = _make_pool_and_candidate(pool_v2, pool_v3, 70000102, "ep-tax-sentzero")

    client = DepthGateMockClient(
        reserves_by_pool={pool_v2: _reserves(100 * 10**18, 200_000 * 10**6)},
        roundtrip_result_hex=None,
        sent_zero_tokens={WETH_ADDR},
    )

    results, stats = execute_precision_quotes(
        client=client, sampled_candidates=[cand], resolved_pools=resolved_pools, v2_min_depth_usd=1000.0,
    )

    r = results[0]
    assert r["status"] == "UNSUPPORTED_TRANSFER_TAX"
    assert r["v2_transfer_tax_probe_status"] == "TAX_PROBE_FAILED"
    assert r["gross_profit_usdg"] is None
    assert stats["v2_tax_probe_failed_count"] == 1
    assert stats["v2_transfer_tax_probe_excluded_count"] == 0  # not counted as a measured tax
    by_token = stats["v2_transfer_tax_exclusions_by_token"][WETH_ADDR]
    assert by_token["probe_failed_count"] == 1
    assert by_token["excluded_count"] == 0
    assert by_token["samples"] == []  # no trustworthy deficit_bps sample to report


# ---------------------------------------------------------------------------
# 4. (token, recipient) probe cache is genuinely hit: a second candidate sharing the
#    same pool does not double the probe-related call count.
# ---------------------------------------------------------------------------

@requires_solc
def test_v2_tax_probe_cache_hit_avoids_repeated_calls():
    pool_v2 = "0x" + "12" * 20
    pool_v3 = "0x" + "34" * 20
    resolved_pools, cand1 = _make_pool_and_candidate(pool_v2, pool_v3, 70000103, "ep-cache-1")
    _, cand2 = _make_pool_and_candidate(pool_v2, pool_v3, 70000104, "ep-cache-2")

    client = DepthGateMockClient(
        reserves_by_pool={pool_v2: _reserves(100 * 10**18, 200_000 * 10**6)},
        roundtrip_result_hex=None,
        token_tax_bps={},  # 0% tax: both candidates fully probe both of the pool's tokens
    )

    execute_precision_quotes(
        client=client, sampled_candidates=[cand1, cand2], resolved_pools=resolved_pools, v2_min_depth_usd=1000.0,
    )

    balance_calls = [c for c in client.call_history if c[1].startswith(BALANCE_OF_SELECTOR)]
    probe_calls = [c for c in client.call_history if c[1].startswith(PROBE_TRANSFER_SELECTOR)]
    # Exactly one slot-discovery call per unique token (WETH, USDG) -- the slot cache is
    # shared across V2/V3/V4 probes (R15-TAXV34), so this count is unaffected by pool_v3
    # (this fixture's own leg B, a real is_v3=True pool per _v3_meta) ALSO now getting a
    # real V3 tax probe of its own.
    assert len(balance_calls) == 2, f"expected 2 slot-discovery calls (WETH, USDG) cached across candidates, got {len(balance_calls)}"
    # R15-TAXV34: pool_b in this fixture is a real V3 pool (_v3_meta sets is_v3=True), so
    # since that change it ALSO gets a real V3 transfer-tax probe of its own two tokens
    # (WETH->pool_v3, USDG->pool_v3) -- previously an uncovered gap, now correctly probed
    # -- on top of the V2 probe's own 2 calls (WETH->pool_v2, USDG->pool_v2), for 4 total.
    # The count under test here (cache genuinely hit, not doubled by the 2nd candidate)
    # still holds: 4 calls for 2 candidates x 2 leg-types x 2 tokens each, not 8.
    assert len(probe_calls) == 4, f"expected 4 probeTransfer calls (WETH/USDG -> V2 pool, WETH/USDG -> V3 pool) cached across candidates, got {len(probe_calls)}"


# ---------------------------------------------------------------------------
# 5. Tax-probe parameters are folded into quote_params, caught by the EXISTING
#    quote_params equality check in validate_resume_consistency.
# ---------------------------------------------------------------------------

def _fp(tax_probe_amount, tax_tolerance_bps, tax_probe_rule_version):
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
            "v2_tax_probe_amount": tax_probe_amount,
            "v2_tax_tolerance_bps": tax_tolerance_bps,
            "v2_tax_probe_rule_version": tax_probe_rule_version,
        },
    )


def test_identical_tax_probe_params_resume_fine():
    with tempfile.TemporaryDirectory() as d:
        ck = Path(d) / "out.json.partial.jsonl"
        write_sampling_meta(ck, _fp(V2_TAX_PROBE_AMOUNT_DEFAULT, V2_TRANSFER_TAX_TOLERANCE_BPS_DEFAULT, V2_TAX_PROBE_RULE_VERSION))
        validate_resume_consistency(ck, _fp(V2_TAX_PROBE_AMOUNT_DEFAULT, V2_TRANSFER_TAX_TOLERANCE_BPS_DEFAULT, V2_TAX_PROBE_RULE_VERSION))  # must not raise


def test_differing_tax_probe_amount_refuses_resume():
    with tempfile.TemporaryDirectory() as d:
        ck = Path(d) / "out.json.partial.jsonl"
        write_sampling_meta(ck, _fp(V2_TAX_PROBE_AMOUNT_DEFAULT, V2_TRANSFER_TAX_TOLERANCE_BPS_DEFAULT, V2_TAX_PROBE_RULE_VERSION))
        with pytest.raises(ResumeMismatchError, match="quote_params"):
            validate_resume_consistency(ck, _fp(V2_TAX_PROBE_AMOUNT_DEFAULT * 2, V2_TRANSFER_TAX_TOLERANCE_BPS_DEFAULT, V2_TAX_PROBE_RULE_VERSION))


def test_differing_tax_tolerance_bps_refuses_resume():
    with tempfile.TemporaryDirectory() as d:
        ck = Path(d) / "out.json.partial.jsonl"
        write_sampling_meta(ck, _fp(V2_TAX_PROBE_AMOUNT_DEFAULT, V2_TRANSFER_TAX_TOLERANCE_BPS_DEFAULT, V2_TAX_PROBE_RULE_VERSION))
        with pytest.raises(ResumeMismatchError, match="quote_params"):
            validate_resume_consistency(ck, _fp(V2_TAX_PROBE_AMOUNT_DEFAULT, V2_TRANSFER_TAX_TOLERANCE_BPS_DEFAULT + 5.0, V2_TAX_PROBE_RULE_VERSION))


def test_differing_tax_probe_rule_version_refuses_resume():
    with tempfile.TemporaryDirectory() as d:
        ck = Path(d) / "out.json.partial.jsonl"
        write_sampling_meta(ck, _fp(V2_TAX_PROBE_AMOUNT_DEFAULT, V2_TRANSFER_TAX_TOLERANCE_BPS_DEFAULT, 1))
        with pytest.raises(ResumeMismatchError, match="quote_params"):
            validate_resume_consistency(ck, _fp(V2_TAX_PROBE_AMOUNT_DEFAULT, V2_TRANSFER_TAX_TOLERANCE_BPS_DEFAULT, 2))
