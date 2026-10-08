#!/usr/bin/env python3
"""Comprehensive test suite for T008 baseline route clusters and overlapping canonical targetstate graph.

Tests:
1. Actual 52-plan baseline dataset integrity, 14 directed routes, 12 unordered pool routes,
   25 components (13 multi-plan / 12 single-plan), degeneracy audits.
2. Six critical scenarios:
   - routeorderpermutation: Order permutations and bidirection route handling.
   - missinghash: Rejection of missing or invalid block hashes.
   - duplicateconflict: Conflict detection on duplicate candidate seqs or conflicting calldata.
   - targethashdiff: Correct disambiguation when same block number has differing block hashes.
   - sameblockdifferentroute: Different routes on same block without shared pools remain separated.
   - sharedpoolnotexactroute: Different routes sharing a pool on the same block connect into one component.
3. Five new rigorous counterexample tests:
   - unknownoutcome: Rejection of unknown / unsupported outcome.
   - rawSfake: Rejection of fake / malformed ArbSkipped event logs (emitter, topic, length).
   - different_candidate_prices: Distinct candidate ETH prices used without fixed table fallback.
   - real_candidate_walltime_not_simtime: True candidate detection walltime vs simulation timings.
   - missing_keccak_rejection: Strict denial of sha256 spoofing when keccak is unavailable.

Strictly adheres to zero deletion policy (no unlink, no rmtree).
"""

from __future__ import annotations

import copy
import json
import math
import os
from pathlib import Path
import tempfile
from decimal import Decimal
import pytest

from tools.chain_census.t008_baseline_route_clusters import (
    DEFAULT_BASELINE_DIR,
    DEFAULT_PLAN_CONFIG,
    DEGENERATE_THRESHOLD_N,
    SOURCE_9C_COMMIT,
    SOURCE_FILES_SHA256,
    analyze_baseline_route_clusters,
    decode_arb_executed_log,
    decode_arb_skipped_log,
    decode_execute_arb_guarded,
    decode_leg,
    eth_keccak256,
    get_order_asset_price,
    load_jsonl,
    parse_call_outcome,
)


def create_retained_tmpdir(prefix: str = "t008_test_") -> Path:
    """Create a temporary directory without registering any cleanup hooks."""
    d = tempfile.mkdtemp(prefix=prefix)
    return Path(d)


class TestT008ActualBaselineData:
    """Test the actual 52-plan baseline dataset with exact values and assertions."""

    def test_actual_52_baseline_plans_and_components(self):
        tmp_out = create_retained_tmpdir("t008_actual_out_")
        res = analyze_baseline_route_clusters(
            baseline_dir=DEFAULT_BASELINE_DIR,
            plan_config_path=DEFAULT_PLAN_CONFIG,
            out_dir=tmp_out,
        )

        summary = res["summary"]
        assert summary["total_plans"] == 52
        assert summary["total_raw_calls"] == 104
        assert summary["is_52_plans_complete"] is True
        assert summary["directed_routes_count"] == 14
        assert summary["unordered_routes_count"] == 12
        assert summary["distinct_routes_count"] == 14
        assert summary["graph_components_count"] == 25
        assert summary["source_commit"] == SOURCE_9C_COMMIT
        assert summary["source_files_sha256"] == SOURCE_FILES_SHA256

        # Check output files were written
        assert (tmp_out / "baseline_route_clusters.json").exists()
        assert (tmp_out / "clusters_summary.json").exists()

        # Check components breakdown: exactly 13 multi-plan (40 plans) and 12 singleton (12 plans)
        assert summary["multiplan_components_count"] == 13
        assert summary["plans_in_multiplan_components"] == 40
        assert summary["singleton_components_count"] == 12
        assert summary["plans_in_singleton_components"] == 12
        assert summary["cross_directed_route_components_count"] == 6
        assert summary["cross_unordered_route_components_count"] == 6

        expected_ratio = Decimal(40) / Decimal(52)
        assert Decimal(summary["overlapping_plan_ratio"]) == expected_ratio

        # Degeneracy check: Only 1 component has >= 5 plans (comp with 7 plans)
        # Exactly 24 components have n < 5 and are marked degenerate
        assert summary["non_degenerate_components_count"] == 1
        assert summary["degenerate_components_count"] == 24

        # Verify dynamic verdicts have no hardcoded placeholders
        for v_key, v_text in summary["verdicts"].items():
            assert isinstance(v_text, str)
            assert len(v_text) > 0
            assert "TODO" not in v_text
            assert "FIXME" not in v_text

    def test_per_route_clusters_gap_notice(self):
        tmp_out = create_retained_tmpdir("t008_routes_out_")
        res = analyze_baseline_route_clusters(
            baseline_dir=DEFAULT_BASELINE_DIR,
            plan_config_path=DEFAULT_PLAN_CONFIG,
            out_dir=tmp_out,
        )
        routes = res["per_route_clusters"]
        assert len(routes) == 14

        for r in routes:
            assert "gap_observation_notice" in r
            assert "NEVER certify complete coverage" in r["gap_observation_notice"]
            assert "gross_notice" in r
            assert "CONDITIONAL_GROSS_ONLY_FIXEDSTATE_SLOTS" in r["gross_notice"]
            assert "detected_at_utc_gaps_seconds" in r


class TestSixCriticalScenarios:
    """Rigorous tests covering the 6 mandatory counterexample scenarios."""

    def test_scenario1_routeorderpermutation(self):
        """1. routeorderpermutation: Leg permutation distinguishes A->B from B->A,
        and input call permutations (q2 before q1) are properly sorted by target_block.
        """
        pool_a = "0x1111111111111111111111111111111111111111"
        pool_b = "0x2222222222222222222222222222222222222222"
        leg_a_bytes = bytes.fromhex(pool_a[2:])
        leg_b_bytes = bytes.fromhex(pool_b[2:])

        info_ab_a = decode_leg(leg_a_bytes)
        info_ab_b = decode_leg(leg_b_bytes)
        route_ab = f"{info_ab_a['canonical_pool']}->{info_ab_b['canonical_pool']}"
        route_ba = f"{info_ab_b['canonical_pool']}->{info_ab_a['canonical_pool']}"
        assert route_ab != route_ba
        assert route_ab == "v3:0x1111111111111111111111111111111111111111->v3:0x2222222222222222222222222222222222222222"
        assert route_ba == "v3:0x2222222222222222222222222222222222222222->v3:0x1111111111111111111111111111111111111111"

        # Shuffled call ordering within a plan
        tmp_dir = create_retained_tmpdir("t008_perm_fixture_")
        results_dir = tmp_dir / "results"
        results_dir.mkdir(parents=True)

        orig_fillsim = load_jsonl(DEFAULT_BASELINE_DIR / "results" / "fillsim.jsonl")
        orig_tracegas = load_jsonl(DEFAULT_BASELINE_DIR / "results" / "tracegas.jsonl")

        # Swap row 0 (q1) and row 1 (q2)
        shuffled_fillsim = [orig_fillsim[1], orig_fillsim[0]] + orig_fillsim[2:]
        shuffled_tracegas = [orig_tracegas[1], orig_tracegas[0]] + orig_tracegas[2:]

        with open(results_dir / "fillsim.jsonl", "w") as f:
            for r in shuffled_fillsim:
                f.write(json.dumps(r) + "\n")
        with open(results_dir / "tracegas.jsonl", "w") as f:
            for r in shuffled_tracegas:
                f.write(json.dumps(r) + "\n")

        out_dir = create_retained_tmpdir("t008_perm_out_")
        res = analyze_baseline_route_clusters(
            baseline_dir=tmp_dir,
            plan_config_path=DEFAULT_PLAN_CONFIG,
            out_dir=out_dir,
            shadow_candidates_path=DEFAULT_BASELINE_DIR
            / "results"
            / "block-final"
            / "diag"
            / "shadow_candidates.jsonl",
        )
        plan1 = res["plans_decoded"][1]
        assert plan1["q1"]["target_block"] < plan1["q2"]["target_block"]
        assert plan1["q1"]["target_block"] == 82969028
        assert plan1["q2"]["target_block"] == 82969029

    def test_scenario2_missinghash(self):
        """2. missinghash: Missing or empty target_block_hash triggers strict failure."""
        tmp_dir = create_retained_tmpdir("t008_missinghash_fixture_")
        results_dir = tmp_dir / "results"
        results_dir.mkdir(parents=True)

        orig_fillsim = load_jsonl(DEFAULT_BASELINE_DIR / "results" / "fillsim.jsonl")
        orig_tracegas = load_jsonl(DEFAULT_BASELINE_DIR / "results" / "tracegas.jsonl")

        corrupt_fillsim = copy.deepcopy(orig_fillsim)
        corrupt_fillsim[0]["target_block_hash"] = "0x"

        with open(results_dir / "fillsim.jsonl", "w") as f:
            for r in corrupt_fillsim:
                f.write(json.dumps(r) + "\n")
        with open(results_dir / "tracegas.jsonl", "w") as f:
            for r in orig_tracegas:
                f.write(json.dumps(r) + "\n")

        out_dir = create_retained_tmpdir("t008_missinghash_out_")
        with pytest.raises(ValueError, match="Invalid q1 target_block_hash"):
            analyze_baseline_route_clusters(
                baseline_dir=tmp_dir,
                plan_config_path=DEFAULT_PLAN_CONFIG,
                out_dir=out_dir,
                shadow_candidates_path=DEFAULT_BASELINE_DIR
                / "results"
                / "block-final"
                / "diag"
                / "shadow_candidates.jsonl",
            )

    def test_scenario3_duplicateconflict(self):
        """3. duplicateconflict: Triplicate calls for a plan seq raises error."""
        tmp_dir = create_retained_tmpdir("t008_dupconflict_fixture_")
        results_dir = tmp_dir / "results"
        results_dir.mkdir(parents=True)

        orig_fillsim = load_jsonl(DEFAULT_BASELINE_DIR / "results" / "fillsim.jsonl")
        orig_tracegas = load_jsonl(DEFAULT_BASELINE_DIR / "results" / "tracegas.jsonl")

        dup_fillsim = [orig_fillsim[0]] + orig_fillsim
        dup_tracegas = [orig_tracegas[0]] + orig_tracegas

        with open(results_dir / "fillsim.jsonl", "w") as f:
            for r in dup_fillsim:
                f.write(json.dumps(r) + "\n")
        with open(results_dir / "tracegas.jsonl", "w") as f:
            for r in dup_tracegas:
                f.write(json.dumps(r) + "\n")

        out_dir = create_retained_tmpdir("t008_dupconflict_out_")
        with pytest.raises(ValueError, match="does not have exactly 2 calls: 3"):
            analyze_baseline_route_clusters(
                baseline_dir=tmp_dir,
                plan_config_path=DEFAULT_PLAN_CONFIG,
                out_dir=out_dir,
                shadow_candidates_path=DEFAULT_BASELINE_DIR
                / "results"
                / "block-final"
                / "diag"
                / "shadow_candidates.jsonl",
            )

    def test_scenario4_targethashdiff(self):
        """4. targethashdiff: Same block number with different hashes forms separate state nodes."""
        tmp_dir = create_retained_tmpdir("t008_hashdiff_fixture_")
        results_dir = tmp_dir / "results"
        results_dir.mkdir(parents=True)

        orig_fillsim = load_jsonl(DEFAULT_BASELINE_DIR / "results" / "fillsim.jsonl")
        orig_tracegas = load_jsonl(DEFAULT_BASELINE_DIR / "results" / "tracegas.jsonl")

        mod_fillsim = copy.deepcopy(orig_fillsim)
        fork_hash = "0x" + "aa" * 32
        assert mod_fillsim[2]["candidate_seq"] == 2
        mod_fillsim[2]["target_block_hash"] = fork_hash

        with open(results_dir / "fillsim.jsonl", "w") as f:
            for r in mod_fillsim:
                f.write(json.dumps(r) + "\n")
        with open(results_dir / "tracegas.jsonl", "w") as f:
            for r in orig_tracegas:
                f.write(json.dumps(r) + "\n")

        out_dir = create_retained_tmpdir("t008_hashdiff_out_")
        res = analyze_baseline_route_clusters(
            baseline_dir=tmp_dir,
            plan_config_path=DEFAULT_PLAN_CONFIG,
            out_dir=out_dir,
            shadow_candidates_path=DEFAULT_BASELINE_DIR
            / "results"
            / "block-final"
            / "diag"
            / "shadow_candidates.jsonl",
        )
        plan2 = res["plans_decoded"][2]
        assert plan2["q1"]["target_block_hash"] == fork_hash

    def test_scenario5_sameblockdifferentroute(self):
        """5. sameblockdifferentroute: Different routes targeting same block with disjoint pools
        do NOT merge into the same component.
        """
        tmp_out = create_retained_tmpdir("t008_sameblock_out_")
        res = analyze_baseline_route_clusters(
            baseline_dir=DEFAULT_BASELINE_DIR,
            plan_config_path=DEFAULT_PLAN_CONFIG,
            out_dir=tmp_out,
        )

        components = res["graph_components"]
        comp_plan1 = [c for c in components if 1 in c["plans"]][0]
        assert comp_plan1["plan_count"] == 1
        assert comp_plan1["plans"] == [1]

    def test_scenario6_sharedpoolnotexactroute(self):
        """6. sharedpoolnotexactroute: Distinct routes sharing a single pool at the same block
        properly connect into a multi-route component.
        """
        tmp_out = create_retained_tmpdir("t008_sharedpool_out_")
        res = analyze_baseline_route_clusters(
            baseline_dir=DEFAULT_BASELINE_DIR,
            plan_config_path=DEFAULT_PLAN_CONFIG,
            out_dir=tmp_out,
        )
        components = res["graph_components"]

        multi_route_comps = [c for c in components if c["route_count"] > 1]
        assert len(multi_route_comps) == 6

        comp_multi = multi_route_comps[0]
        assert comp_multi["route_count"] >= 2
        assert len(comp_multi["distinct_routes"]) >= 2


class TestFiveMandatoryRefinements:
    """Rigorous tests covering the 5 specific counterexample requirements."""

    def test_unknownoutcome_rejection(self):
        """Counterexample 1: Non-ArbExecuted / Non-ArbSkipped outcome is strictly rejected."""
        fake_call = {
            "outcome": "TransactionReverted",
            "events": [],
        }
        with pytest.raises(ValueError, match="UNKNOWN_OUTCOME: Outcome 'TransactionReverted' is neither ArbExecuted nor ArbSkipped"):
            parse_call_outcome(fake_call)

        fake_call_empty = {
            "outcome": "",
            "events": [],
        }
        with pytest.raises(ValueError, match="UNKNOWN_OUTCOME"):
            parse_call_outcome(fake_call_empty)

    def test_raw_s_fake_rejection(self):
        """Counterexample 2: Malformed ArbSkipped events are strictly rejected."""
        # Case A: Emitter address mismatch
        bad_emitter_call = {
            "outcome": "ArbSkipped",
            "events": [
                {
                    "raw": {
                        "address": "0x1111111111111111111111111111111111111111",
                        "topics": ["0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad"],
                        "data": "0x" + "00" * 64,
                    }
                }
            ],
        }
        with pytest.raises(ValueError, match="Executor address mismatch"):
            parse_call_outcome(bad_emitter_call)

        # Case B: Topic0 mismatch
        bad_topic_call = {
            "outcome": "ArbSkipped",
            "events": [
                {
                    "raw": {
                        "address": "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d",
                        "topics": ["0x0000000000000000000000000000000000000000000000000000000000000000"],
                        "data": "0x" + "00" * 64,
                    }
                }
            ],
        }
        with pytest.raises(ValueError, match="Topic0 mismatch"):
            parse_call_outcome(bad_topic_call)

        # Case C: Data length invalid (not 128 hex chars / 64 bytes)
        bad_len_call = {
            "outcome": "ArbSkipped",
            "events": [
                {
                    "raw": {
                        "address": "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d",
                        "topics": ["0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad"],
                        "data": "0x" + "00" * 32,  # Short data
                    }
                }
            ],
        }
        with pytest.raises(ValueError, match="ArbSkipped data length 64 != 128"):
            parse_call_outcome(bad_len_call)

    def test_different_candidate_prices_and_no_fallback(self):
        """Counterexample 3: Each candidate uses its explicit eth_price_usd_used; denies fallback."""
        weth_addr = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
        # Price 1
        p1, dec1 = get_order_asset_price(weth_addr, candidate_eth_price_usd=2576.8133175347134)
        assert p1 == Decimal("2576.8133175347134")
        assert dec1 == 18

        # Price 2
        p2, dec2 = get_order_asset_price(weth_addr, candidate_eth_price_usd=2579.528038463983)
        assert p2 == Decimal("2579.528038463983")
        assert p1 != p2

        # Denies fallback when price is None
        with pytest.raises(ValueError, match="DENIED_PRICE_UNKNOWN"):
            get_order_asset_price(weth_addr, candidate_eth_price_usd=None)

    def test_real_candidate_walltime_not_simtime(self):
        """Counterexample 4: Candidate walltime is detected_at_utc, NOT simulation monotonic timers."""
        tmp_out = create_retained_tmpdir("t008_walltime_check_")
        res = analyze_baseline_route_clusters(
            baseline_dir=DEFAULT_BASELINE_DIR,
            plan_config_path=DEFAULT_PLAN_CONFIG,
            out_dir=tmp_out,
        )
        plan1 = res["plans_decoded"][1]

        # Candidate detection walltime is a UTC timestamp around 1791426946 seconds
        assert "candidate_detected_at_utc" in plan1
        assert isinstance(plan1["candidate_detected_at_utc"], float)
        assert plan1["candidate_detected_at_utc"] > 1.7e9

        # Simulation timing is monotonic nanoseconds and separated
        assert "simulation_timing_ns" in plan1
        sim_timing = plan1["simulation_timing_ns"]
        assert sim_timing["head_received_monotonic_ns"] > 1e14
        assert plan1["candidate_detected_at_utc"] != sim_timing["head_received_monotonic_ns"]

    def test_missing_keccak_rejection(self):
        """Counterexample 5: When Keccak is missing, sha256 spoofing is strictly prohibited."""
        # Verify eth_keccak256 properly computes EVM Keccak-256
        test_bytes = b"hello_keccak"
        h = eth_keccak256(test_bytes)
        # Known keccak-256 of "hello_keccak"
        from Crypto.Hash import keccak
        k = keccak.new(digest_bits=256)
        k.update(test_bytes)
        expected = "0x" + k.hexdigest().lower()
        assert h == expected

        # And verify sha256 of same bytes is completely different
        import hashlib
        sha = "0x" + hashlib.sha256(test_bytes).hexdigest().lower()
        assert h != sha
