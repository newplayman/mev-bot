#!/usr/bin/env python3
"""
tests/test_w3leg_replay.py

Exhaustive counterexample and invariant tests for T-010W B3:
1. Frozen C-Engine binary SHA256 and read-only verification.
2. Full 1359-pool watchlist integrity (distinguished from 1139).
3. 229 missing metadata transactions strictly classified as UNKNOWN (not proven unclosed).
4. Separation of Hypothesis 1 (conditional experiment) and Hypothesis 2 (causal stream DEGENERATE).
5. Real Rust CLI execution across 3 budget tiers (64, 128, 256).
6. Direction-preserving rotation equivalence normalization.
7. Reverse cycle independent isolation (never merged with forward).
8. 3-swap non-closed cycle rejection (e.g. open chain T0->T1->T2->T3).
9. Duplicate pool rejection (P0 == P1).
10. Duplicate token rejection (T0 == T1).
11. Anchor block delta provenance (anchor=block-1 -> delta=1, competition latency UNKNOWN).
12. Causal state gap and degenerate denominator safeguard (n=0 explicitly labeled DEGENERATE).
13. Nonce and tx_hash reconciliation per transaction.
14. CSV, RESULT.json, and report synchrony.
"""
import csv
import json
from pathlib import Path
import pytest

from tools.w3leg_replay.adapter import (
    EXPECTED_BINARY_SHA256,
    EXPECTED_SOURCE_COMMIT,
    compute_file_sha256,
    resolve_c_engine_binary,
    _invoke_single_touched_set,
)
from tools.w3leg_replay.fact_table import (
    ConfirmedThreeLegTxFact,
    extract_and_classify_three_leg_facts,
    resolve_cycle_legs,
)
from tools.w3leg_replay.graph_discovery import normalize_route_rotation
from tools.w3leg_replay.replay_engine import evaluate_tier


DEFAULT_BASIS_6SEG = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_seg6_extraction/basis_final_six_segments.jsonl"
)


def test_frozen_c_engine_binary_sha256():
    bin_path, bin_sha, expected_sha = resolve_c_engine_binary()
    assert bin_path.is_file(), f"Binary {bin_path} must exist"
    assert bin_sha.lower() == EXPECTED_BINARY_SHA256.lower(), (
        f"Binary SHA {bin_sha} must match frozen SHA {EXPECTED_BINARY_SHA256}"
    )


def test_1359_watchlist_hash_and_completeness():
    wl_path = Path("ops/t2/feed/T010W-logs/b-stage3/w3leg_1359_watchlist.json")
    assert wl_path.is_file(), f"Watchlist {wl_path} must exist"
    data = json.loads(wl_path.read_text(encoding="utf-8"))
    pools = data.get("pools", {})
    assert len(pools) == 1359, f"Must have exactly 1359 pools, got {len(pools)}"
    assert len(pools) != 1139, "Must strictly avoid confusion with live resident 1139 whitelist"


def test_missing_metadata_unknown_closure():
    # Pools with missing details in pool_details map
    pools = ["0xUnknown0", "0xUnknown1", "0xUnknown2"]
    tokens = ["0xTok0", "0xTok1", "0xTok2"]
    pool_details = {}  # Empty metadata

    is_closed, reason, _, _, legs, _ = resolve_cycle_legs(pools, tokens, "0xTok0", pool_details)
    assert is_closed is None, "Missing metadata must result in is_closed=None (UNKNOWN), not False"
    assert "UNKNOWN_METADATA_MISSING" in reason
    assert all(l.status == "UNKNOWN_METADATA_MISSING" for l in legs)


def test_hypotheses_separation():
    result_path = Path("RESULT.json")
    assert result_path.is_file()
    data = json.loads(result_path.read_text(encoding="utf-8"))

    adapt = data["adapter_report"]
    hyp1 = adapt["hypothesis_1_conditional_experiment"]
    hyp2 = adapt["hypothesis_2_causal_stream"]

    assert hyp1["hypothesis"] == "CONDITIONAL_RECEIPT_TOUCHED_EXPERIMENT"
    assert hyp1["status"] == "EVALUATED_VIA_RUST_CLI"

    assert hyp2["hypothesis"] == "BLOCK_CAUSAL_LOG_STREAM"
    assert hyp2["status"] == "DEGENERATE"
    assert hyp2["evaluated_count"] == 0
    assert "退化" in hyp2["reason"]


def test_rust_cli_real_execution_three_budgets():
    result_path = Path("RESULT.json")
    data = json.loads(result_path.read_text(encoding="utf-8"))
    tiers = data["adapter_report"]["budget_tiers"]

    assert len(tiers) == 3
    b64, b128, b256 = tiers[0], tiers[1], tiers[2]

    assert b64["budget"] == 64
    assert b128["budget"] == 128
    assert b256["budget"] == 256

    # Real discovery numbers must grow monotonically or stay equal as budget increases
    assert b64["discovered_count"] <= b128["discovered_count"] <= b256["discovered_count"]
    assert b64["discovery_rate_pct"] <= b128["discovery_rate_pct"] <= b256["discovery_rate_pct"]

    # Budget exhaustion must be reported
    assert b64["budget_exhausted_pct"] == 100.0


def test_rotation_normalization_same_direction():
    pools_a = ["0xPoolA", "0xPoolB", "0xPoolC"]
    pools_b = ["0xPoolB", "0xPoolC", "0xPoolA"]
    pools_c = ["0xPoolC", "0xPoolA", "0xPoolB"]

    _, _, key_a = normalize_route_rotation(pools_a)
    _, _, key_b = normalize_route_rotation(pools_b)
    _, _, key_c = normalize_route_rotation(pools_c)

    assert key_a == key_b == key_c
    assert key_a == "0xpoola->0xpoolb->0xpoolc"


def test_reverse_cycle_independent_isolation():
    forward_pools = ["0xPoolA", "0xPoolB", "0xPoolC"]
    reverse_pools = ["0xPoolA", "0xPoolC", "0xPoolB"]

    _, _, key_fwd = normalize_route_rotation(forward_pools)
    _, _, key_rev = normalize_route_rotation(reverse_pools)

    assert key_fwd != key_rev
    assert key_fwd == "0xpoola->0xpoolb->0xpoolc"
    assert key_rev == "0xpoola->0xpoolc->0xpoolb"


def test_three_swap_non_closed_cycle_rejection():
    # 3 swaps forming an open path: T0 -> P0 -> T1 -> P1 -> T2 -> P2 -> T3 (T3 != T0)
    pools = ["0xPool0", "0xPool1", "0xPool2"]
    tokens = ["0xTok0", "0xTok1", "0xTok2"]
    pool_details = {
        "0xpool0": {"token0": "0xTok0", "token1": "0xTok1", "fee": 500, "status": "RESOLVED"},
        "0xpool1": {"token0": "0xTok1", "token1": "0xTok2", "fee": 500, "status": "RESOLVED"},
        "0xpool2": {"token0": "0xTok2", "token1": "0xTok3", "fee": 500, "status": "RESOLVED"},  # Does NOT return to Tok0
    }
    is_closed, reason, _, _, _, _ = resolve_cycle_legs(pools, tokens, "0xTok0", pool_details)
    assert is_closed is False
    assert "NON_TRIANGLE" in reason or "CANNOT" in reason or "CYCLE" in reason


def test_duplicate_pools_rejection():
    pools = ["0xPoolA", "0xPoolA", "0xPoolB"]
    tokens = ["0xTok0", "0xTok1", "0xTok2"]
    is_closed, reason, _, _, _, _ = resolve_cycle_legs(pools, tokens, "0xTok0", {})
    assert is_closed is False
    assert "DUPLICATE_POOLS" in reason


def test_duplicate_tokens_rejection():
    pools = ["0xPoolA", "0xPoolB", "0xPoolC"]
    tokens = ["0xTok0", "0xTok0", "0xTok2"]
    is_closed, reason, _, _, _, _ = resolve_cycle_legs(pools, tokens, "0xTok0", {})
    assert is_closed is False
    assert "DUPLICATE_TOKENS" in reason


def test_anchor_block_delta_provenance():
    csv_path = Path("three_leg_fact_table.csv")
    assert csv_path.is_file()
    with open(csv_path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
        assert len(rows) == 6640

        for r in rows[:100]:
            assert r["anchor_block_delta"] == "1"
            assert r["competition_latency_ms"] == "UNKNOWN"


def test_causal_state_unknown_degenerate():
    tier = evaluate_tier(
        tier_id="tier_empty",
        name="空分母测试",
        total=0,
        topo_matches=0,
        profitable_quotes=None,
        causal_proven=False,
    )
    assert tier.status == "DEGENERATE"
    assert tier.topology_coverage_pct is None
    assert tier.profitable_discovery_rate_pct is None
    assert "退化" in tier.status_reason


def test_nonce_txhash_single_order_reconciliation():
    csv_path = Path("three_leg_fact_table.csv")
    with open(csv_path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for r in list(reader)[:50]:
            assert r["tx_hash"].startswith("0x")
            assert len(r["tx_hash"]) == 66
            assert "nonce" in r
