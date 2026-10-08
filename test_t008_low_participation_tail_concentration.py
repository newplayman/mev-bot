#!/usr/bin/env python3
"""
test_t008_low_participation_tail_concentration.py

Comprehensive test suite for T008 Offline Low Participation Tail Concentration Census.
Verifies:
1. Exact projection grouping (pools + tokens, direction UNKNOWN).
2. Admissibility filters (CONFIRMED and CONFIRMED_SINK admitted, duplicates rejected).
3. Leave-one-out largest single known-net per route calculation.
4. Edge cases & degenerations:
   - missing net (None)
   - duplicate tx_hash conflict rejection
   - NaN / Inf rejection
   - Boolean type confusion rejection
   - Even-count median calculation (arithmetic mean)
   - All-negative max net detection (non-zero sentinel)
   - Near-zero / zero denominator handling (DEGENERATE_NEAR_ZERO_DENOM)
   - Low sample size (n < 5 or known_n < 5 -> DEGENERATE_LOW_N)
5. Non-additivity of nested diagnostic cohorts.
6. Verification on real read-only basis dataset (12,403 txs, 5,463 groups).
"""

import os
import json
import pytest
from decimal import Decimal

from tools.chain_census.t008_low_participation_tail_concentration import (
    compute_sha256,
    compute_median,
    parse_metadata,
    load_basis_data,
    analyze_route_tail_concentration,
    evaluate_nested_cohorts,
    extract_top_routes_after_max,
    generate_counterexamples_suite,
    DEFAULT_BASIS_PATH,
    DEFAULT_OUT_DIR,
    NEAR_ZERO_DENOM_THRESHOLD
)


class TestT008TailConcentrationUnits:
    """Unit tests for math, edge cases, and degeneracy handling."""

    def test_compute_median_odd_and_even(self):
        # Odd count: single middle value
        odd_list = [Decimal("10"), Decimal("30"), Decimal("20")]
        assert compute_median(odd_list) == Decimal("20")

        # Even count: arithmetic mean of middle two
        even_list = [Decimal("10"), Decimal("20"), Decimal("30"), Decimal("40")]
        assert compute_median(even_list) == Decimal("25")

        # Empty
        assert compute_median([]) is None

    def test_all_negative_max_detection_no_zero_sentinel(self):
        # When all nets are negative, max must be the least negative, NOT 0!
        all_neg_txs = [
            {"tx_hash": f"0xneg{i}", "pools": ["0xpoolA"], "tokens": ["0xtokA"], "validation_status": "CONFIRMED", "net_usd": -float(val), "_parsed_net_usd": Decimal(str(-val)), "_is_valid_net": True, "invoker_from": "0xuserA"}
            for i, val in enumerate([50, 10, 40, 20, 30])
        ]
        _, routes = analyze_route_tail_concentration(all_neg_txs)
        r = list(routes.values())[0]

        # max among [-50, -10, -40, -20, -30] is -10
        assert r["max_known_pertx_usd"] == Decimal("-10")
        assert r["removed_max_tx_usd"] == Decimal("-10")
        # Subtotal before: -150
        assert r["known_subtotal_before_usd"] == Decimal("-150")
        # Subtotal after max removed: -150 - (-10) = -140
        assert r["known_subtotal_after_max_usd"] == Decimal("-140")
        assert r["is_after_max_non_positive"] is True

    def test_near_zero_denominator_degeneracy(self):
        # Sum of nets equals 0 or is very close to 0 (|subtotal| < 1e-9)
        near_zero_txs = [
            {"tx_hash": "0xz1", "pools": ["0xPz"], "tokens": ["0xTz"], "validation_status": "CONFIRMED", "net_usd": 10.0, "_parsed_net_usd": Decimal("10.0"), "_is_valid_net": True, "invoker_from": "0xA"},
            {"tx_hash": "0xz2", "pools": ["0xPz"], "tokens": ["0xTz"], "validation_status": "CONFIRMED", "net_usd": -10.0, "_parsed_net_usd": Decimal("-10.0"), "_is_valid_net": True, "invoker_from": "0xA"},
            {"tx_hash": "0xz3", "pools": ["0xPz"], "tokens": ["0xTz"], "validation_status": "CONFIRMED", "net_usd": 5.0, "_parsed_net_usd": Decimal("5.0"), "_is_valid_net": True, "invoker_from": "0xA"},
            {"tx_hash": "0xz4", "pools": ["0xPz"], "tokens": ["0xTz"], "validation_status": "CONFIRMED", "net_usd": -5.0, "_parsed_net_usd": Decimal("-5.0"), "_is_valid_net": True, "invoker_from": "0xA"},
            {"tx_hash": "0xz5", "pools": ["0xPz"], "tokens": ["0xTz"], "validation_status": "CONFIRMED", "net_usd": 0.0, "_parsed_net_usd": Decimal("0.0"), "_is_valid_net": True, "invoker_from": "0xA"},
        ]
        _, routes = analyze_route_tail_concentration(near_zero_txs)
        r = list(routes.values())[0]

        assert r["is_denom_degenerate"] is True
        assert r["retention_status"] == "DEGENERATE_NEAR_ZERO_DENOM"
        assert r["retention_ratio"] is None

    def test_low_sample_size_degeneracy(self):
        # n < 5 or known_n < 5 must be flagged as sample degenerate
        low_txs = [
            {"tx_hash": f"0xlow{i}", "pools": ["0xPlow"], "tokens": ["0xTlow"], "validation_status": "CONFIRMED", "net_usd": 1.0, "_parsed_net_usd": Decimal("1.0"), "_is_valid_net": True, "invoker_from": "0xA"}
            for i in range(4)
        ]
        _, routes = analyze_route_tail_concentration(low_txs)
        r = list(routes.values())[0]

        assert r["is_sample_degenerate"] is True
        assert r["retention_status"] == "DEGENERATE_LOW_N"

    def test_missing_net_and_unknown_cash_handling(self):
        # When net is None, it increments unknown_net_count and cannot be treated as 0
        mixed_txs = [
            {"tx_hash": f"0xmix{i}", "pools": ["0xPmix"], "tokens": ["0xTmix"], "validation_status": "CONFIRMED", "net_usd": 10.0 if i < 3 else None, "_parsed_net_usd": Decimal("10.0") if i < 3 else None, "_is_valid_net": (i < 3), "invoker_from": "0xA"}
            for i in range(5)
        ]
        _, routes = analyze_route_tail_concentration(mixed_txs)
        r = list(routes.values())[0]

        assert r["tx_count"] == 5
        assert r["known_n"] == 3
        assert r["unknown_net_count"] == 2
        assert r["has_unknown_presence"] is True
        # Since known_n is 3 (< 5), it is marked degenerate
        assert r["is_sample_degenerate"] is True

    def test_counterexamples_suite_execution(self):
        # Run generated suite and verify all synthetic tests pass
        suite = generate_counterexamples_suite()
        assert suite["all_tests_passed"] is True
        assert suite["test_count"] >= 8


class TestT008RealBasisDataset:
    """Integration tests on real read-only basis dataset."""

    @pytest.fixture(scope="class")
    def basis_dataset(self):
        if not os.path.isfile(DEFAULT_BASIS_PATH):
            pytest.skip(f"Basis file not found at {DEFAULT_BASIS_PATH}")
        meta, txs, integrity = load_basis_data(DEFAULT_BASIS_PATH)
        overall_stats, routes = analyze_route_tail_concentration(txs)
        _, window_hours, _ = parse_metadata(meta)
        cohorts = evaluate_nested_cohorts(routes, overall_stats, window_hours)
        top10 = extract_top_routes_after_max(routes, top_n=10, cohort_filter=5)
        return {
            "meta": meta,
            "txs": txs,
            "integrity": integrity,
            "overall_stats": overall_stats,
            "routes": routes,
            "cohorts": cohorts,
            "top10": top10
        }

    def test_basis_admissibility_and_total_counts(self, basis_dataset):
        integrity = basis_dataset["integrity"]
        # Exactly 12403 total transactions
        assert integrity["admitted_txs_count"] == 12403
        assert integrity["duplicate_hash_conflicts_count"] == 0
        assert integrity["status_distribution"]["CONFIRMED"] == 6610
        assert integrity["status_distribution"]["CONFIRMED_SINK"] == 5793

    def test_exact_5463_projection_groups(self, basis_dataset):
        overall = basis_dataset["overall_stats"]
        # Exactly 5463 projection groups
        assert overall["total_distinct_projection_groups"] == 5463

    def test_direction_is_strictly_unknown(self, basis_dataset):
        routes = basis_dataset["routes"]
        for r in routes.values():
            assert r["direction"] == "UNKNOWN"

    def test_txfee_structure_is_unknown(self, basis_dataset):
        integrity = basis_dataset["integrity"]
        assert integrity["txfee_structure_status"] == "UNKNOWN"

    def test_nested_cohort_route_counts(self, basis_dataset):
        cohorts = basis_dataset["cohorts"]
        c1 = cohorts["cohort_from_le_1"]
        c2 = cohorts["cohort_from_le_2"]
        c5 = cohorts["cohort_from_le_5"]

        assert c1["route_count"] == 13
        assert c2["route_count"] == 24
        assert c5["route_count"] == 178

        # Verify nesting relation: c1 is subset of c2 is subset of c5
        c1_routes = {r["route_id"] for r in c1["routes"]}
        c2_routes = {r["route_id"] for r in c2["routes"]}
        c5_routes = {r["route_id"] for r in c5["routes"]}

        assert c1_routes.issubset(c2_routes)
        assert c2_routes.issubset(c5_routes)

    def test_top10_routes_structure(self, basis_dataset):
        top10 = basis_dataset["top10"]
        assert len(top10) == 10
        # Ensure rankings are sorted descending by known_subtotal_after_max_usd
        for i in range(len(top10) - 1):
            assert top10[i]["known_subtotal_after_max_usd"] >= top10[i + 1]["known_subtotal_after_max_usd"]
            assert top10[i]["removed_max_tx_hash"] is not None
            assert top10[i]["removed_max_tx_usd"] is not None

    def test_worker_delivery_manifest_exists_and_valid(self):
        delivery_path = os.path.join(DEFAULT_OUT_DIR, "worker_delivery.json")
        assert os.path.isfile(delivery_path)
        with open(delivery_path, "r", encoding="utf-8") as f:
            manifest = json.load(f)
        assert manifest["author"] == "worker"
        assert manifest["task"] == "T008_low_participation_tail_concentration_census"
        assert manifest["summary"]["total_basis_txs"] == 12403
        assert manifest["summary"]["total_distinct_projection_groups"] == 5463
        assert manifest["nested_cohort_policy"] == "NON_ADDITIVE_NESTED_SETS_NO_SUMMATION"
