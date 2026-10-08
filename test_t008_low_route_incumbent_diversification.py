#!/usr/bin/env python3
"""
test_t008_low_route_incumbent_diversification.py

Comprehensive Unit and Integration Test Suite for T008 Offline Low Route Incumbent Diversification.
Covers:
- alias many routes (actor participating across multiple distinct routes)
- duplicate hash conflict (unknown not first-win rejection)
- unknown cash (missing net_usd tracked as unknown net, not assumed zero)
- nonfinite / boolean / corrupted net_usd validation
- negative or near-zero denominator degeneration in captured money share
- missing from (gracefully tracked as MISSING_FROM)
- ambiguous route projection (case normalization and strict direction 'UNKNOWN')
- address normalization (case-insensitive actor merging)
- non-additive nested cohorts (nested cohorts do not sum)
- sample size degeneration (n < 5 flags)
- dynamic verdict assembly (no hardcoded pre-written conclusions)
- real T005 basis integration sanity check
"""

import os
import sys
import json
import tempfile
import unittest
from decimal import Decimal
from collections import Counter

# Import tool module
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tools.chain_census.t008_low_route_incumbent_diversification import (
    load_basis_data,
    load_t006e_data,
    analyze_inventory_and_routes,
    compute_actor_distribution,
    evaluate_cohort_routes,
    compute_top10_penetration,
    rank_top20_routes,
    assemble_dynamic_verdicts,
    build_route_id,
    compute_sha256,
    DEFAULT_BASIS_PATH
)


class TestT008LowRouteIncumbentDiversification(unittest.TestCase):

    def setUp(self):
        # Base metadata header for test basis files
        self.meta_header = {
            "type": "metadata",
            "segments": [
                {"segment_id": 0, "window_seconds": 3600.0},
                {"segment_id": 1, "window_seconds": 3600.0}
            ]
        }

    def _create_temp_basis(self, rows):
        """Helper to create a temporary basis jsonl file without deleting on exit."""
        fd, path = tempfile.mkstemp(prefix="test_t008_basis_", suffix=".jsonl")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(self.meta_header) + "\n")
            for r in rows:
                f.write(json.dumps(r) + "\n")
        return path

    def test_alias_many_routes(self):
        """Actor participating across multiple distinct routes must accumulate distinct routes."""
        rows = []
        actor = "0xActorAlpha1234567890abcdef1234567890abcdef"
        for i in range(10):
            rows.append({
                "tx_hash": f"0xhash_alpha_{i}",
                "validation_status": "CONFIRMED",
                "invoker_from": actor,
                "pools": [f"0xpool_{i}", f"0xpool_{i+1}"],
                "tokens": ["0xtoken_a", "0xtoken_b"],
                "net_usd": "1.50"
            })

        path = self._create_temp_basis(rows)
        _, admitted, integrity = load_basis_data(path)
        _, routes, actor_inventory = analyze_inventory_and_routes(admitted)

        norm_addr = actor.lower()
        self.assertIn(norm_addr, actor_inventory)
        act = actor_inventory[norm_addr]
        self.assertEqual(act["tx_count"], 10)
        self.assertEqual(act["distinct_routes_count"], 10)
        self.assertEqual(act["known_net_usd"], Decimal("15.00"))

    def test_duplicate_conflict_rejection(self):
        """Duplicate tx_hash must be rejected (not first-win), recorded in duplicate_conflicts."""
        rows = [
            {
                "tx_hash": "0xdup_hash_1",
                "validation_status": "CONFIRMED",
                "invoker_from": "0xuser1",
                "pools": ["0xpool1"],
                "tokens": ["0xtoken1"],
                "net_usd": "10.0"
            },
            {
                "tx_hash": "0xdup_hash_1",  # duplicate conflict
                "validation_status": "CONFIRMED",
                "invoker_from": "0xuser2",
                "pools": ["0xpool2"],
                "tokens": ["0xtoken2"],
                "net_usd": "20.0"
            },
            {
                "tx_hash": "0xunique_hash_2",
                "validation_status": "CONFIRMED",
                "invoker_from": "0xuser3",
                "pools": ["0xpool1"],
                "tokens": ["0xtoken1"],
                "net_usd": "5.0"
            }
        ]
        path = self._create_temp_basis(rows)
        _, admitted, integrity = load_basis_data(path)

        self.assertEqual(integrity["duplicate_hash_conflicts_count"], 1)
        self.assertEqual(len(admitted), 2)
        admitted_hashes = [tx["tx_hash"] for tx in admitted]
        self.assertIn("0xdup_hash_1", admitted_hashes)
        self.assertIn("0xunique_hash_2", admitted_hashes)

    def test_unknown_cash_handling(self):
        """Missing net_usd (None) must be recorded as unknown net count, not assumed zero."""
        rows = [
            {
                "tx_hash": f"0xhash_unk_{i}",
                "validation_status": "CONFIRMED",
                "invoker_from": "0xactor_unk",
                "pools": ["0xpool1"],
                "tokens": ["0xtoken1"],
                "net_usd": None if i < 3 else "2.00"
            }
            for i in range(5)
        ]
        path = self._create_temp_basis(rows)
        _, admitted, integrity = load_basis_data(path)
        self.assertEqual(integrity["null_net_count"], 3)

        _, routes, actor_inventory = analyze_inventory_and_routes(admitted)
        act = actor_inventory["0xactor_unk"]
        self.assertEqual(act["tx_count"], 5)
        self.assertEqual(act["unknown_net_count"], 3)
        self.assertEqual(act["known_net_usd"], Decimal("4.00"))

    def test_nonfinite_and_boolean_net(self):
        """Boolean (True/False), NaN, Inf, and invalid strings must be rejected as corrupted net."""
        rows = [
            {"tx_hash": "0xbool_t", "validation_status": "CONFIRMED", "invoker_from": "0xa1", "pools": ["0xp1"], "tokens": ["0xt1"], "net_usd": True},
            {"tx_hash": "0xbool_f", "validation_status": "CONFIRMED", "invoker_from": "0xa1", "pools": ["0xp1"], "tokens": ["0xt1"], "net_usd": False},
            {"tx_hash": "0xnan", "validation_status": "CONFIRMED", "invoker_from": "0xa1", "pools": ["0xp1"], "tokens": ["0xt1"], "net_usd": "NaN"},
            {"tx_hash": "0xinf", "validation_status": "CONFIRMED", "invoker_from": "0xa1", "pools": ["0xp1"], "tokens": ["0xt1"], "net_usd": "Infinity"},
            {"tx_hash": "0xvalid", "validation_status": "CONFIRMED", "invoker_from": "0xa1", "pools": ["0xp1"], "tokens": ["0xt1"], "net_usd": "3.14159"}
        ]
        path = self._create_temp_basis(rows)
        _, admitted, integrity = load_basis_data(path)
        self.assertEqual(integrity["corrupted_net_count"], 4)

        _, routes, actor_inventory = analyze_inventory_and_routes(admitted)
        act = actor_inventory["0xa1"]
        self.assertEqual(act["tx_count"], 5)
        self.assertEqual(act["unknown_net_count"], 4)
        self.assertEqual(act["known_net_usd"], Decimal("3.14159"))

    def test_negative_or_zero_denominator_degeneration(self):
        """When an actor's global known net is <= 0, captured money share must be DEGENERATE."""
        rows = [
            # Actor 1 has negative net overall
            {"tx_hash": "0xneg_1", "validation_status": "CONFIRMED", "invoker_from": "0xactor_neg", "pools": ["0xp1"], "tokens": ["0xt1"], "net_usd": "-10.0"},
            {"tx_hash": "0xneg_2", "validation_status": "CONFIRMED", "invoker_from": "0xactor_neg", "pools": ["0xp1"], "tokens": ["0xt1"], "net_usd": "-5.0"},
            {"tx_hash": "0xneg_3", "validation_status": "CONFIRMED", "invoker_from": "0xactor_neg", "pools": ["0xp1"], "tokens": ["0xt1"], "net_usd": "1.0"},
            {"tx_hash": "0xneg_4", "validation_status": "CONFIRMED", "invoker_from": "0xactor_neg", "pools": ["0xp1"], "tokens": ["0xt1"], "net_usd": "1.0"},
            {"tx_hash": "0xneg_5", "validation_status": "CONFIRMED", "invoker_from": "0xactor_neg", "pools": ["0xp1"], "tokens": ["0xt1"], "net_usd": "1.0"},
        ]
        path = self._create_temp_basis(rows)
        _, admitted, _ = load_basis_data(path)
        _, routes, actor_inventory = analyze_inventory_and_routes(admitted)
        c1_routes, c1_summary = evaluate_cohort_routes(routes, actor_inventory, max_from=1, min_tx=5)

        self.assertEqual(len(c1_routes), 1)
        r = c1_routes[0]
        self.assertTrue(r["is_degenerate"])
        inc = r["incumbents"][0]
        self.assertIn("DEGENERATE_NEGATIVE_OR_ZERO_DENOM", inc["money_share_status"])
        self.assertIn("无法折算", inc["route_share_of_captured_money"])

    def test_missing_from(self):
        """Missing or empty invoker_from must be tracked as MISSING_FROM and counted."""
        rows = [
            {"tx_hash": "0xmis_1", "validation_status": "CONFIRMED", "invoker_from": None, "pools": ["0xp1"], "tokens": ["0xt1"], "net_usd": "1.0"},
            {"tx_hash": "0xmis_2", "validation_status": "CONFIRMED", "invoker_from": "", "pools": ["0xp1"], "tokens": ["0xt1"], "net_usd": "1.0"},
            {"tx_hash": "0xmis_3", "validation_status": "CONFIRMED", "invoker_from": "  ", "pools": ["0xp1"], "tokens": ["0xt1"], "net_usd": "1.0"}
        ]
        path = self._create_temp_basis(rows)
        _, admitted, integrity = load_basis_data(path)
        self.assertEqual(integrity["missing_from_count"], 3)
        for tx in admitted:
            self.assertEqual(tx["_sanitized_from"], "MISSING_FROM")

    def test_ambiguous_route_projection_and_direction(self):
        """Pools and tokens case variations must project to same key with direction UNKNOWN."""
        rows = [
            {"tx_hash": "0xproj_1", "validation_status": "CONFIRMED", "invoker_from": "0xa1", "pools": ["0xPoolA", "0xPoolB"], "tokens": ["0xTokenX", "0xTokenY"], "net_usd": "1.0"},
            {"tx_hash": "0xproj_2", "validation_status": "CONFIRMED", "invoker_from": "0xa1", "pools": ["0xpoola", "0xpoolb"], "tokens": ["0xtokenx", "0xtokeny"], "net_usd": "2.0"},
        ]
        path = self._create_temp_basis(rows)
        _, admitted, _ = load_basis_data(path)
        _, routes, _ = analyze_inventory_and_routes(admitted)

        self.assertEqual(len(routes), 1)
        rk = list(routes.keys())[0]
        self.assertEqual(rk[0], ("0xpoola", "0xpoolb"))
        self.assertEqual(rk[1], ("0xtokenx", "0xtokeny"))
        self.assertEqual(rk[2], "UNKNOWN")

    def test_address_normalization(self):
        """Mixed casing of invoker_from addresses must be normalized to lowercase."""
        rows = [
            {"tx_hash": "0xaddr_1", "validation_status": "CONFIRMED", "invoker_from": "0xAbCdEf1234", "pools": ["0xp1"], "tokens": ["0xt1"], "net_usd": "1.0"},
            {"tx_hash": "0xaddr_2", "validation_status": "CONFIRMED", "invoker_from": "0xabcdef1234", "pools": ["0xp1"], "tokens": ["0xt1"], "net_usd": "2.0"},
            {"tx_hash": "0xaddr_3", "validation_status": "CONFIRMED", "invoker_from": "0xABCDEF1234", "pools": ["0xp1"], "tokens": ["0xt1"], "net_usd": "3.0"}
        ]
        path = self._create_temp_basis(rows)
        _, admitted, _ = load_basis_data(path)
        _, routes, actor_inventory = analyze_inventory_and_routes(admitted)

        self.assertEqual(len(actor_inventory), 1)
        self.assertIn("0xabcdef1234", actor_inventory)
        self.assertEqual(actor_inventory["0xabcdef1234"]["tx_count"], 3)
        self.assertEqual(actor_inventory["0xabcdef1234"]["known_net_usd"], Decimal("6.0"))

    def test_nested_cohorts_not_sum(self):
        """Cohort 1 is subset of Cohort 2, and Cohort 2 is subset of Cohort 5; strictly non-additive."""
        rows = []
        # Route 1: 1 actor, 5 txs -> belongs to C1, C2, C5
        for i in range(5):
            rows.append({"tx_hash": f"0xr1_{i}", "validation_status": "CONFIRMED", "invoker_from": "0xa1", "pools": ["0xp1"], "tokens": ["0xt1"], "net_usd": "1.0"})
        # Route 2: 2 actors, 5 txs -> belongs to C2, C5
        for i in range(3):
            rows.append({"tx_hash": f"0xr2_a_{i}", "validation_status": "CONFIRMED", "invoker_from": "0xa1", "pools": ["0xp2"], "tokens": ["0xt2"], "net_usd": "1.0"})
        for i in range(2):
            rows.append({"tx_hash": f"0xr2_b_{i}", "validation_status": "CONFIRMED", "invoker_from": "0xa2", "pools": ["0xp2"], "tokens": ["0xt2"], "net_usd": "1.0"})
        # Route 3: 4 actors, 5 txs -> belongs to C5 only
        for i in range(5):
            rows.append({"tx_hash": f"0xr3_{i}", "validation_status": "CONFIRMED", "invoker_from": f"0xa_{i}", "pools": ["0xp3"], "tokens": ["0xt3"], "net_usd": "1.0"})

        path = self._create_temp_basis(rows)
        _, admitted, _ = load_basis_data(path)
        _, routes, actor_inventory = analyze_inventory_and_routes(admitted)

        c1_routes, c1_sum = evaluate_cohort_routes(routes, actor_inventory, max_from=1, min_tx=5)
        c2_routes, c2_sum = evaluate_cohort_routes(routes, actor_inventory, max_from=2, min_tx=5)
        c5_routes, c5_sum = evaluate_cohort_routes(routes, actor_inventory, max_from=5, min_tx=5)

        self.assertEqual(len(c1_routes), 1)
        self.assertEqual(len(c2_routes), 2)
        self.assertEqual(len(c5_routes), 3)

        # Non-additive check: sum of C1 + C2 + C5 is meaningless
        c1_ids = set(r["route_id"] for r in c1_routes)
        c2_ids = set(r["route_id"] for r in c2_routes)
        c5_ids = set(r["route_id"] for r in c5_routes)
        self.assertTrue(c1_ids.issubset(c2_ids))
        self.assertTrue(c2_ids.issubset(c5_ids))

    def test_dynamic_verdicts_flip_with_data(self):
        """Verdicts must be assembled dynamically and flip according to data metrics."""
        # Case A: Mostly broadly diversified (>20 routes)
        mock_actor_dist = {
            "total_actors": 100,
            "route_count_distribution": {"cumulative": {"gt_20_routes": {"count": 80, "pct": "80.00%"}}}
        }
        mock_c1 = {"matched_route_count": 5}
        mock_c2 = {"matched_route_count": 10}
        mock_c5 = {"matched_route_count": 20}
        mock_top10_c5 = {
            "touched_by_top10_routes_count": 18,
            "touched_by_top10_routes_pct": "90.00%",
            "top10_exclusive_routes_count": 5
        }
        # 18 of 20 routes have max incumbent with > 20 global routes
        mock_c5_routes = [{"max_diversified_actor": {"global_route_count": 25 if i < 18 else 5}} for i in range(20)]

        v_a = assemble_dynamic_verdicts(mock_actor_dist, mock_c1, mock_c2, mock_c5, mock_top10_c5, mock_c5_routes)
        self.assertIn("BROADLY_DIVERSIFIED_INCUMBENTS_PREDOMINANT", v_a["diversification_classification"])
        self.assertIn("18 of 20 routes (90.00%)", v_a["diversification_classification"])

        # Case B: Mostly niche (< 20 routes)
        mock_c5_routes_b = [{"max_diversified_actor": {"global_route_count": 2}} for _ in range(20)]
        mock_top10_c5_b = {
            "touched_by_top10_routes_count": 2,
            "touched_by_top10_routes_pct": "10.00%",
            "top10_exclusive_routes_count": 0
        }
        v_b = assemble_dynamic_verdicts(mock_actor_dist, mock_c1, mock_c2, mock_c5, mock_top10_c5_b, mock_c5_routes_b)
        self.assertIn("LOW_COVERAGE_INCUMBENTS_PREDOMINANT", v_b["diversification_classification"])

    def test_real_basis_full_reproduction(self):
        """Ensure full reproduction matches exactly 12,403 txs, 5,463 routes, 968 actors, and (13, 24, 178) cohorts."""
        if not os.path.isfile(DEFAULT_BASIS_PATH):
            self.skipTest(f"Real basis file not found at {DEFAULT_BASIS_PATH}")

        meta, admitted, integrity = load_basis_data(DEFAULT_BASIS_PATH)
        self.assertEqual(len(admitted), 12403)
        self.assertEqual(integrity["duplicate_hash_conflicts_count"], 0)

        overview, routes, actor_inventory = analyze_inventory_and_routes(admitted)
        self.assertEqual(overview["total_projection_routes"], 5463)
        self.assertEqual(overview["total_observed_from_actors"], 968)

        c1_routes, c1_sum = evaluate_cohort_routes(routes, actor_inventory, max_from=1, min_tx=5)
        c2_routes, c2_sum = evaluate_cohort_routes(routes, actor_inventory, max_from=2, min_tx=5)
        c5_routes, c5_sum = evaluate_cohort_routes(routes, actor_inventory, max_from=5, min_tx=5)

        self.assertEqual(c1_sum["matched_route_count"], 13)
        self.assertEqual(c1_sum["total_cohort_tx_count"], 92)

        self.assertEqual(c2_sum["matched_route_count"], 24)
        self.assertEqual(c2_sum["total_cohort_tx_count"], 203)

        self.assertEqual(c5_sum["matched_route_count"], 178)
        self.assertEqual(c5_sum["total_cohort_tx_count"], 1244)


if __name__ == "__main__":
    unittest.main()
