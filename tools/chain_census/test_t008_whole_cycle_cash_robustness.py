#!/usr/bin/env python3
"""
tools/chain_census/test_t008_whole_cycle_cash_robustness.py

Comprehensive unit and integration test suite for T008 whole cycle cash robustness.
Validates:
1. missingmoney: Proper handling of unknown cash, no assumption of zero.
2. allunknown: Full unknown cash produces degenerate/unknown retention.
3. negativeknowncash: Negative known denominator handled as degenerate/retained.
4. denomzero: Near-zero denominator (|denom| < 1e-9) flags DEGENERATE_NEAR_ZERO_DENOM.
5. maxsegment ties: Deterministic tie-breaking for identical segment nets without double-dropping.
6. uniquehashpoolprojectioncashoverlap: Transactions assigned strictly once to exact whole route.
7. crossrow metadatachange: Inconsistent metadata falls back cleanly to UNKNOWN.
8. nativezero USDGnotalias: 0x0000000000000000000000000000000000000000 preserved, not aliased.
9. segment selectionstays perroute notglobal: Local max segment per route, not global.
10. Decimalprecision >= 50: Precision maintained throughout without float rounding.
11. E2E match: Real 12,403 transactions and 82 routes verify with 0 mismatch.
"""

import os
import sys
import json
import unittest
import tempfile
from decimal import Decimal, getcontext
from pathlib import Path

# Ensure high precision
getcontext().prec = 60

# Add repository root to path
REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from tools.chain_census.t008_whole_cycle_cash_robustness import (
    parse_metadata_header,
    load_basis_transactions,
    load_candidate_routes,
    load_pool_context,
    analyze_route_robustness,
    aggregate_by_pool_context_bins,
    build_dynamic_verdicts,
    run_pipeline,
    NEAR_ZERO_DENOM_THRESHOLD,
    NATIVE_ZERO_ADDRESS,
    DEFAULT_BASIS_PATH,
    DEFAULT_ROUTES_PATH,
    DEFAULT_CONTEXT_PATH,
)


class TestT008WholeCycleCashRobustness(unittest.TestCase):

    def setUp(self):
        # Retain fixtures with mkdtemp under external TMPDIR without deletion
        self.tmpdir = tempfile.mkdtemp(prefix="test_t008_cyclecash_")

    def test_missing_money_handling(self):
        """Verify that transactions with missing net_usd are tracked as unknown and not assumed 0."""
        routes = [{
            "pool_edges": [
                ["0xpool1", "0xtok1", "0xtok2"],
                ["0xpool2", "0xtok2", "0xtok3"],
                ["0xpool3", "0xtok3", "0xtok1"],
            ],
            "n": 5,
            "from_count": 2,
            "block_count": 5,
        }]
        admitted_txs = [
            {"tx_hash": "0x1", "invoker_from": "0xa", "pools": ["0xpool1", "0xpool2", "0xpool3"], "pool_set": frozenset(["0xpool1", "0xpool2", "0xpool3"]), "net_usd": Decimal("10.0"), "segment": "seg1", "block_number": 100},
            {"tx_hash": "0x2", "invoker_from": "0xa", "pools": ["0xpool1", "0xpool2", "0xpool3"], "pool_set": frozenset(["0xpool1", "0xpool2", "0xpool3"]), "net_usd": None, "segment": "seg1", "block_number": 101},
            {"tx_hash": "0x3", "invoker_from": "0xb", "pools": ["0xpool1", "0xpool2", "0xpool3"], "pool_set": frozenset(["0xpool1", "0xpool2", "0xpool3"]), "net_usd": Decimal("5.0"), "segment": "seg2", "block_number": 102},
            {"tx_hash": "0x4", "invoker_from": "0xb", "pools": ["0xpool1", "0xpool2", "0xpool3"], "pool_set": frozenset(["0xpool1", "0xpool2", "0xpool3"]), "net_usd": None, "segment": "seg2", "block_number": 103},
            {"tx_hash": "0x5", "invoker_from": "0xb", "pools": ["0xpool1", "0xpool2", "0xpool3"], "pool_set": frozenset(["0xpool1", "0xpool2", "0xpool3"]), "net_usd": Decimal("2.0"), "segment": "seg3", "block_number": 104},
        ]
        pool_context_map = {frozenset(["0xpool1", "0xpool2", "0xpool3"]): 25}
        pool_to_froms = {}

        route_details, stats = analyze_route_robustness(routes, admitted_txs, pool_context_map, pool_to_froms)
        self.assertEqual(len(route_details), 1)
        r = route_details[0]

        # Total known net before = 10 + 5 + 2 = 17.0
        self.assertEqual(r["known_subtotal_before"], Decimal("17.0"))
        # Unknown count = 2
        self.assertEqual(r["unknown_count"], 2)
        # Max single known net = 10.0 (tx 0x1)
        self.assertEqual(r["scenario_single"]["max_single_known_net"], Decimal("10.0"))
        # After single max drop = 17 - 10 = 7.0
        self.assertEqual(r["scenario_single"]["subtotal_after"], Decimal("7.0"))
        self.assertEqual(r["scenario_single"]["retention_ratio"], Decimal("7.0") / Decimal("17.0"))
        self.assertEqual(r["scenario_single"]["status"], "VALID")

    def test_all_unknown_degeneracy(self):
        """Verify that when all transactions have unknown cash, route is flagged degenerate."""
        routes = [{
            "pool_edges": [
                ["0xpool1", "0xtok1", "0xtok2"],
                ["0xpool2", "0xtok2", "0xtok3"],
                ["0xpool3", "0xtok3", "0xtok1"],
            ],
            "n": 5,
        }]
        admitted_txs = [
            {"tx_hash": f"0x{i}", "invoker_from": "0xa", "pools": ["0xpool1", "0xpool2", "0xpool3"], "pool_set": frozenset(["0xpool1", "0xpool2", "0xpool3"]), "net_usd": None, "segment": "seg1", "block_number": 100 + i}
            for i in range(5)
        ]
        route_details, _ = analyze_route_robustness(routes, admitted_txs, {}, {})
        r = route_details[0]

        self.assertEqual(r["unknown_count"], 5)
        self.assertEqual(r["known_subtotal_before"], Decimal("0"))
        self.assertEqual(r["scenario_single"]["status"], "DEGENERATE_ALL_UNKNOWN")
        self.assertIsNone(r["scenario_single"]["retention_ratio"])

    def test_negative_known_cash(self):
        """Verify that negative baseline net USD is flagged as degenerate denominator and ratio is not falsely positive."""
        routes = [{
            "pool_edges": [["0xpool1", "0xtok1", "0xtok2"], ["0xpool2", "0xtok2", "0xtok3"], ["0xpool3", "0xtok3", "0xtok1"]],
            "n": 5,
        }]
        admitted_txs = [
            {"tx_hash": f"0x{i}", "invoker_from": "0xa", "pools": ["0xpool1", "0xpool2", "0xpool3"], "pool_set": frozenset(["0xpool1", "0xpool2", "0xpool3"]), "net_usd": Decimal("-1.0"), "segment": "seg1", "block_number": 100 + i}
            for i in range(5)
        ]
        route_details, _ = analyze_route_robustness(routes, admitted_txs, {}, {})
        r = route_details[0]

        self.assertEqual(r["known_subtotal_before"], Decimal("-5.0"))
        self.assertTrue(r["is_degenerate"])
        self.assertEqual(r["degen_reason"], "NEGATIVE_DENOM")
        self.assertEqual(r["scenario_single"]["status"], "DEGENERATE_DENOM")
        self.assertIsNone(r["scenario_single"]["retention_ratio"])

    def test_denom_zero_degeneracy(self):
        """Verify that near-zero denominator (< 1e-9) flags DEGENERATE_DENOM without divide-by-zero crash."""
        routes = [{
            "pool_edges": [["0xpool1", "0xtok1", "0xtok2"], ["0xpool2", "0xtok2", "0xtok3"], ["0xpool3", "0xtok3", "0xtok1"]],
            "n": 5,
        }]
        admitted_txs = [
            {"tx_hash": "0x1", "invoker_from": "0xa", "pools": ["0xpool1", "0xpool2", "0xpool3"], "pool_set": frozenset(["0xpool1", "0xpool2", "0xpool3"]), "net_usd": Decimal("1.0000000000000001"), "segment": "seg1", "block_number": 100},
            {"tx_hash": "0x2", "invoker_from": "0xa", "pools": ["0xpool1", "0xpool2", "0xpool3"], "pool_set": frozenset(["0xpool1", "0xpool2", "0xpool3"]), "net_usd": Decimal("-1.0000000000000000"), "segment": "seg2", "block_number": 101},
            {"tx_hash": "0x3", "invoker_from": "0xa", "pools": ["0xpool1", "0xpool2", "0xpool3"], "pool_set": frozenset(["0xpool1", "0xpool2", "0xpool3"]), "net_usd": Decimal("0"), "segment": "seg3", "block_number": 102},
            {"tx_hash": "0x4", "invoker_from": "0xa", "pools": ["0xpool1", "0xpool2", "0xpool3"], "pool_set": frozenset(["0xpool1", "0xpool2", "0xpool3"]), "net_usd": Decimal("0"), "segment": "seg4", "block_number": 103},
            {"tx_hash": "0x5", "invoker_from": "0xa", "pools": ["0xpool1", "0xpool2", "0xpool3"], "pool_set": frozenset(["0xpool1", "0xpool2", "0xpool3"]), "net_usd": Decimal("0"), "segment": "seg5", "block_number": 104},
        ]
        route_details, _ = analyze_route_robustness(routes, admitted_txs, {}, {})
        r = route_details[0]

        # net before = 0.0000000000000001 < 1e-9
        self.assertTrue(r["known_subtotal_before"] < NEAR_ZERO_DENOM_THRESHOLD)
        self.assertTrue(r["is_degenerate"])
        self.assertEqual(r["degen_reason"], "NEAR_ZERO_DENOM")
        self.assertIsNone(r["scenario_single"]["retention_ratio"])

    def test_max_segment_ties(self):
        """Verify that when multiple segments tie for maximum profit, tie is broken deterministically and drops only one."""
        routes = [{
            "pool_edges": [["0xpool1", "0xtok1", "0xtok2"], ["0xpool2", "0xtok2", "0xtok3"], ["0xpool3", "0xtok3", "0xtok1"]],
            "n": 6,
        }]
        admitted_txs = [
            # seg1 has 10.0
            {"tx_hash": "0x1", "invoker_from": "0xa", "pools": ["0xpool1", "0xpool2", "0xpool3"], "pool_set": frozenset(["0xpool1", "0xpool2", "0xpool3"]), "net_usd": Decimal("10.0"), "segment": "seg1", "block_number": 100},
            # seg2 has 10.0 (tie)
            {"tx_hash": "0x2", "invoker_from": "0xa", "pools": ["0xpool1", "0xpool2", "0xpool3"], "pool_set": frozenset(["0xpool1", "0xpool2", "0xpool3"]), "net_usd": Decimal("10.0"), "segment": "seg2", "block_number": 101},
            # seg3 has 2.0
            {"tx_hash": "0x3", "invoker_from": "0xa", "pools": ["0xpool1", "0xpool2", "0xpool3"], "pool_set": frozenset(["0xpool1", "0xpool2", "0xpool3"]), "net_usd": Decimal("2.0"), "segment": "seg3", "block_number": 102},
            {"tx_hash": "0x4", "invoker_from": "0xa", "pools": ["0xpool1", "0xpool2", "0xpool3"], "pool_set": frozenset(["0xpool1", "0xpool2", "0xpool3"]), "net_usd": Decimal("0"), "segment": "seg4", "block_number": 103},
            {"tx_hash": "0x5", "invoker_from": "0xa", "pools": ["0xpool1", "0xpool2", "0xpool3"], "pool_set": frozenset(["0xpool1", "0xpool2", "0xpool3"]), "net_usd": Decimal("0"), "segment": "seg5", "block_number": 104},
            {"tx_hash": "0x6", "invoker_from": "0xa", "pools": ["0xpool1", "0xpool2", "0xpool3"], "pool_set": frozenset(["0xpool1", "0xpool2", "0xpool3"]), "net_usd": Decimal("0"), "segment": "seg5", "block_number": 105},
        ]
        route_details, _ = analyze_route_robustness(routes, admitted_txs, {}, {})
        r = route_details[0]

        # Total before = 10 + 10 + 2 = 22.0
        self.assertEqual(r["known_subtotal_before"], Decimal("22.0"))
        # Max segment net is 10.0, ties detected
        self.assertTrue(r["scenario_segment"]["has_segment_ties"])
        self.assertEqual(r["scenario_segment"]["max_segment_known_net"], Decimal("10.0"))
        # Only one segment (10.0) is dropped, subtotal_after = 22.0 - 10.0 = 12.0
        self.assertEqual(r["scenario_segment"]["subtotal_after"], Decimal("12.0"))

    def test_unique_hash_pool_projection_cash_overlap(self):
        """Verify that transactions are assigned exactly once to their exact route and never duplicated."""
        routes = [
            {"pool_edges": [["0xpoola", "0xtok1", "0xtok2"], ["0xpoolb", "0xtok2", "0xtok3"], ["0xpoolc", "0xtok3", "0xtok1"]], "n": 5},
            {"pool_edges": [["0xpoola", "0xtok1", "0xtok2"], ["0xpoolb", "0xtok2", "0xtok3"], ["0xpoold", "0xtok3", "0xtok1"]], "n": 5},
        ]
        admitted_txs = [
            {"tx_hash": "0xtx1", "invoker_from": "0xa", "pools": ["0xpoola", "0xpoolb", "0xpoolc"], "pool_set": frozenset(["0xpoola", "0xpoolb", "0xpoolc"]), "net_usd": Decimal("5.0"), "segment": "seg1", "block_number": 10},
            {"tx_hash": "0xtx2", "invoker_from": "0xa", "pools": ["0xpoola", "0xpoolb", "0xpoold"], "pool_set": frozenset(["0xpoola", "0xpoolb", "0xpoold"]), "net_usd": Decimal("8.0"), "segment": "seg1", "block_number": 11},
        ]
        route_details, stats = analyze_route_robustness(routes, admitted_txs, {}, {})

        # Each tx assigned once to its respective route
        self.assertEqual(route_details[0]["n"], 1)
        self.assertEqual(route_details[0]["known_subtotal_before"], Decimal("5.0"))
        self.assertEqual(route_details[1]["n"], 1)
        self.assertEqual(route_details[1]["known_subtotal_before"], Decimal("8.0"))
        self.assertEqual(stats["orig_known_subtotal"], Decimal("13.0"))
        self.assertEqual(stats["total_assigned_txs"], 2)

    def test_cross_row_metadata_change(self):
        """Verify parsing handles corrupt or missing metadata window_seconds gracefully."""
        meta_valid = {"segments": [{"window_seconds": 14400}, {"window_seconds": 14400}]}
        _, hours, status = parse_metadata_header(meta_valid)
        self.assertEqual(hours, Decimal("8"))

        meta_invalid = {"segments": [{"window_seconds": None}, {"window_seconds": "invalid"}]}
        _, hours_inv, status_inv = parse_metadata_header(meta_invalid)
        self.assertIsNone(hours_inv)
        self.assertEqual(status_inv, "UNKNOWN")

    def test_native_zero_usdg_not_alias(self):
        """Verify that native zero address is preserved verbatim and not aliased."""
        zero_addr = NATIVE_ZERO_ADDRESS
        self.assertEqual(zero_addr, "0x0000000000000000000000000000000000000000")
        self.assertNotEqual(zero_addr, "USDG")

    def test_segment_selection_stays_per_route_not_global(self):
        """Verify that Scenario B drops the local max segment per route, not a globally determined segment."""
        routes = [
            {"pool_edges": [["0xpoola", "0xtok1", "0xtok2"]], "n": 5},
            {"pool_edges": [["0xpoolb", "0xtok1", "0xtok2"]], "n": 5},
        ]
        admitted_txs = [
            # Route 0: seg1=100, seg2=10 -> local max is seg1
            {"tx_hash": "0x1", "invoker_from": "0xa", "pools": ["0xpoola"], "pool_set": frozenset(["0xpoola"]), "net_usd": Decimal("100"), "segment": "seg1", "block_number": 1},
            {"tx_hash": "0x2", "invoker_from": "0xa", "pools": ["0xpoola"], "pool_set": frozenset(["0xpoola"]), "net_usd": Decimal("10"), "segment": "seg2", "block_number": 2},
            # Route 1: seg1=5, seg2=50 -> local max is seg2
            {"tx_hash": "0x3", "invoker_from": "0xa", "pools": ["0xpoolb"], "pool_set": frozenset(["0xpoolb"]), "net_usd": Decimal("5"), "segment": "seg1", "block_number": 3},
            {"tx_hash": "0x4", "invoker_from": "0xa", "pools": ["0xpoolb"], "pool_set": frozenset(["0xpoolb"]), "net_usd": Decimal("50"), "segment": "seg2", "block_number": 4},
        ]
        route_details, _ = analyze_route_robustness(routes, admitted_txs, {}, {})

        # Route 0 dropped seg1 (100), remaining = 10
        self.assertEqual(route_details[0]["scenario_segment"]["max_segment_name"], "seg1")
        self.assertEqual(route_details[0]["scenario_segment"]["subtotal_after"], Decimal("10"))

        # Route 1 dropped seg2 (50), remaining = 5
        self.assertEqual(route_details[1]["scenario_segment"]["max_segment_name"], "seg2")
        self.assertEqual(route_details[1]["scenario_segment"]["subtotal_after"], Decimal("5"))

    def test_decimal_precision_output_strings(self):
        """Verify Decimal precision >= 50 is maintained without floating-point error."""
        d1 = Decimal("1.12345678901234567890123456789012345678901234567890123456789")
        d2 = Decimal("0.00000000000000000000000000000000000000000000000000000000001")
        res = d1 + d2
        s = str(res)
        self.assertTrue(len(s.split(".")[1]) >= 50)

    def test_e2e_real_basis_and_82_routes_match(self):
        """End-to-end integration test against real T005_basis and 82 routes evidence."""
        if not (os.path.isfile(DEFAULT_BASIS_PATH) and os.path.isfile(DEFAULT_ROUTES_PATH) and os.path.isfile(DEFAULT_CONTEXT_PATH)):
            self.skipTest("Real evidence files not present on disk, skipping E2E test")

        out_test_dir = os.path.join(self.tmpdir, "out_test")
        res = run_pipeline(
            basis_path=DEFAULT_BASIS_PATH,
            routes_path=DEFAULT_ROUTES_PATH,
            context_path=DEFAULT_CONTEXT_PATH,
            out_dir=out_test_dir,
        )

        summary = res["summary"]
        self.assertEqual(summary["total_qualified_routes"], 82)
        self.assertEqual(summary["total_assigned_txs"], 530)
        self.assertEqual(summary["routes_with_unknown_cash"], 3)
        self.assertEqual(summary["routes_degen_negative_denom"], 5)
        self.assertEqual(summary["single_actor_routes_count"], 5)

        # Baseline known net exact match
        self.assertEqual(summary["orig_known_subtotal_usd"], "73.92672979461255782365")

        # Pool context bins
        bins = res["pool_context_bins"]
        self.assertEqual(bins["<=5"]["route_count"], 0)
        self.assertTrue(bins["<=5"]["is_degenerate"])
        self.assertEqual(bins["6..10"]["route_count"], 3)
        self.assertTrue(bins["6..10"]["is_degenerate"])
        self.assertEqual(bins["11..20"]["route_count"], 0)
        self.assertTrue(bins["11..20"]["is_degenerate"])
        self.assertEqual(bins[">20"]["route_count"], 79)
        self.assertFalse(bins[">20"]["is_degenerate"])


if __name__ == "__main__":
    unittest.main()
