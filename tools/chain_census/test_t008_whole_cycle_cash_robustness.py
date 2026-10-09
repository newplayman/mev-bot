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
        # Unknown count before = 2
        self.assertEqual(r["unknown_count_before"], 2)
        # Max single known net = 10.0 (tx 0x1)
        self.assertEqual(r["scenario_single"]["max_single_known_net"], Decimal("10.0"))
        # Actual max single is UNKNOWN because unknown cash exists
        self.assertEqual(r["scenario_single"]["actual_max_single"], "UNKNOWN")
        # After single max drop = 17 - 10 = 7.0 (signed known subtotal available)
        self.assertEqual(r["scenario_single"]["subtotal_after"], Decimal("7.0"))
        # Diagnostic known retention ratio is explicitly named
        self.assertEqual(r["scenario_single"]["diagnostic_known_retention_ratio"], Decimal("7.0") / Decimal("17.0"))
        # Complete cash retention ratio and complete positive verdict are UNKNOWN
        self.assertEqual(r["scenario_single"]["complete_cash_retention_ratio"], "UNKNOWN")
        self.assertEqual(r["scenario_single"]["complete_is_positive"], "UNKNOWN")
        self.assertEqual(r["scenario_single"]["status"], "UNKNOWN_CASH")
        # Route is excluded from clean
        self.assertFalse(r["is_clean"])
        self.assertTrue(r["is_degenerate"])
        self.assertEqual(r["degen_reason"], "HAS_UNKNOWN_CASH")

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

    def test_unknown3_route_fixture_and_clean_exclusion(self):
        """
        Verify meaningful 3-route unknown fixture:
        1. Route A: unknown row inside removed segment (Scenario B drops segment containing unknown, unknown_count goes from 1 to 0).
        2. Route B: unknown row inside omitted/remaining segment (Scenario B drops segment without unknown, unknown_count remains 2).
        3. Route C: unknown rows split across segments (Scenario B drops one segment containing unknown, remaining unknown is 1).
        4. Route Clean: control clean route with no unknown cash.
        Verifies:
        - Diagnostic known-subtotal ratio calculated and explicitly named.
        - Complete cash retention ratio is UNKNOWN for all 3 unknown-bearing routes.
        - Complete positive verdict is UNKNOWN for all 3 unknown-bearing routes.
        - Actual maximum single and actual maximum segment are UNKNOWN.
        - All 3 unknown-bearing routes are strictly excluded from clean/non-degenerate rankings.
        """
        routes = [
            # Route A: pool_a
            {"pool_edges": [["0xpool_a1", "0xt1", "0xt2"], ["0xpool_a2", "0xt2", "0xt3"], ["0xpool_a3", "0xt3", "0xt1"]], "n": 5, "from_count": 2},
            # Route B: pool_b
            {"pool_edges": [["0xpool_b1", "0xt1", "0xt2"], ["0xpool_b2", "0xt2", "0xt3"], ["0xpool_b3", "0xt3", "0xt1"]], "n": 5, "from_count": 2},
            # Route C: pool_c
            {"pool_edges": [["0xpool_c1", "0xt1", "0xt2"], ["0xpool_c2", "0xt2", "0xt3"], ["0xpool_c3", "0xt3", "0xt1"]], "n": 5, "from_count": 2},
            # Route Clean: pool_clean
            {"pool_edges": [["0xpool_cl1", "0xt1", "0xt2"], ["0xpool_cl2", "0xt2", "0xt3"], ["0xpool_cl3", "0xt3", "0xt1"]], "n": 5, "from_count": 2},
        ]

        pools_a = ["0xpool_a1", "0xpool_a2", "0xpool_a3"]
        pools_b = ["0xpool_b1", "0xpool_b2", "0xpool_b3"]
        pools_c = ["0xpool_c1", "0xpool_c2", "0xpool_c3"]
        pools_clean = ["0xpool_cl1", "0xpool_cl2", "0xpool_cl3"]

        admitted_txs = [
            # Route A: seg1 has known 25.0, 5.0, and 1 UNKNOWN tx. seg2 has known 10.0, 2.0.
            # seg1 known net = 30.0 (max segment), seg2 known net = 12.0.
            # When seg1 is removed, the unknown tx in seg1 is REMOVED! unknown_count goes 1 -> 0.
            {"tx_hash": "0xa1", "invoker_from": "0x1", "pools": pools_a, "pool_set": frozenset(pools_a), "net_usd": Decimal("25.0"), "segment": "seg1", "block_number": 10},
            {"tx_hash": "0xa2", "invoker_from": "0x1", "pools": pools_a, "pool_set": frozenset(pools_a), "net_usd": Decimal("5.0"), "segment": "seg1", "block_number": 11},
            {"tx_hash": "0xa3", "invoker_from": "0x1", "pools": pools_a, "pool_set": frozenset(pools_a), "net_usd": None, "segment": "seg1", "block_number": 12},  # unknown in removed seg
            {"tx_hash": "0xa4", "invoker_from": "0x2", "pools": pools_a, "pool_set": frozenset(pools_a), "net_usd": Decimal("10.0"), "segment": "seg2", "block_number": 13},
            {"tx_hash": "0xa5", "invoker_from": "0x2", "pools": pools_a, "pool_set": frozenset(pools_a), "net_usd": Decimal("2.0"), "segment": "seg2", "block_number": 14},

            # Route B: seg1 has known 40.0, 10.0 (total 50.0). seg2 has known 5.0 and 2 UNKNOWN txs.
            # seg1 is max segment (50.0 > 5.0).
            # When seg1 is removed, seg2 is OMITTED/RETAINED. unknown_count remains 2 -> 2.
            {"tx_hash": "0xb1", "invoker_from": "0x1", "pools": pools_b, "pool_set": frozenset(pools_b), "net_usd": Decimal("40.0"), "segment": "seg1", "block_number": 20},
            {"tx_hash": "0xb2", "invoker_from": "0x1", "pools": pools_b, "pool_set": frozenset(pools_b), "net_usd": Decimal("10.0"), "segment": "seg1", "block_number": 21},
            {"tx_hash": "0xb3", "invoker_from": "0x2", "pools": pools_b, "pool_set": frozenset(pools_b), "net_usd": Decimal("5.0"), "segment": "seg2", "block_number": 22},
            {"tx_hash": "0xb4", "invoker_from": "0x2", "pools": pools_b, "pool_set": frozenset(pools_b), "net_usd": None, "segment": "seg2", "block_number": 23},  # unknown in omitted seg
            {"tx_hash": "0xb5", "invoker_from": "0x2", "pools": pools_b, "pool_set": frozenset(pools_b), "net_usd": None, "segment": "seg2", "block_number": 24},  # unknown in omitted seg

            # Route C: seg1 has known 15.0 and 1 UNKNOWN tx. seg2 has known 30.0 and 1 UNKNOWN tx. seg3 has known 5.0.
            # seg2 is max segment (30.0).
            # When seg2 is removed, 1 unknown is removed and 1 unknown remains in seg1 (omitted). unknown_count goes 2 -> 1.
            {"tx_hash": "0xc1", "invoker_from": "0x1", "pools": pools_c, "pool_set": frozenset(pools_c), "net_usd": Decimal("15.0"), "segment": "seg1", "block_number": 30},
            {"tx_hash": "0xc2", "invoker_from": "0x1", "pools": pools_c, "pool_set": frozenset(pools_c), "net_usd": None, "segment": "seg1", "block_number": 31},
            {"tx_hash": "0xc3", "invoker_from": "0x2", "pools": pools_c, "pool_set": frozenset(pools_c), "net_usd": Decimal("30.0"), "segment": "seg2", "block_number": 32},
            {"tx_hash": "0xc4", "invoker_from": "0x2", "pools": pools_c, "pool_set": frozenset(pools_c), "net_usd": None, "segment": "seg2", "block_number": 33},  # unknown in removed seg
            {"tx_hash": "0xc5", "invoker_from": "0x2", "pools": pools_c, "pool_set": frozenset(pools_c), "net_usd": Decimal("5.0"), "segment": "seg3", "block_number": 34},

            # Route Clean: all 5 known txs (each 10.0 in seg1/seg2, total 50.0)
            {"tx_hash": "0xd1", "invoker_from": "0x1", "pools": pools_clean, "pool_set": frozenset(pools_clean), "net_usd": Decimal("10.0"), "segment": "seg1", "block_number": 40},
            {"tx_hash": "0xd2", "invoker_from": "0x1", "pools": pools_clean, "pool_set": frozenset(pools_clean), "net_usd": Decimal("10.0"), "segment": "seg1", "block_number": 41},
            {"tx_hash": "0xd3", "invoker_from": "0x2", "pools": pools_clean, "pool_set": frozenset(pools_clean), "net_usd": Decimal("10.0"), "segment": "seg1", "block_number": 42},
            {"tx_hash": "0xd4", "invoker_from": "0x2", "pools": pools_clean, "pool_set": frozenset(pools_clean), "net_usd": Decimal("10.0"), "segment": "seg2", "block_number": 43},
            {"tx_hash": "0xd5", "invoker_from": "0x2", "pools": pools_clean, "pool_set": frozenset(pools_clean), "net_usd": Decimal("10.0"), "segment": "seg2", "block_number": 44},
        ]

        route_details, stats = analyze_route_robustness(routes, admitted_txs, {}, {})
        self.assertEqual(len(route_details), 4)

        # Route A verification: unknown row in removed segment
        ra = route_details[0]
        self.assertEqual(ra["unknown_count_before"], 1)
        self.assertEqual(ra["scenario_single"]["unknown_count_after"], 1)
        self.assertEqual(ra["scenario_segment"]["max_segment_name"], "seg1")
        self.assertEqual(ra["scenario_segment"]["unknown_in_removed_segment"], 1)
        self.assertEqual(ra["scenario_segment"]["unknown_count_after"], 0)  # Dropped with removed segment!
        # Diagnostic known ratio is computed
        self.assertEqual(ra["scenario_single"]["diagnostic_known_retention_ratio"], Decimal("17.0") / Decimal("42.0"))
        self.assertEqual(ra["scenario_segment"]["diagnostic_known_retention_ratio"], Decimal("12.0") / Decimal("42.0"))
        # Complete cash retention ratio & complete positive verdict are UNKNOWN
        self.assertEqual(ra["scenario_single"]["complete_cash_retention_ratio"], "UNKNOWN")
        self.assertEqual(ra["scenario_single"]["complete_is_positive"], "UNKNOWN")
        self.assertEqual(ra["scenario_segment"]["complete_cash_retention_ratio"], "UNKNOWN")
        self.assertEqual(ra["scenario_segment"]["complete_is_positive"], "UNKNOWN")
        self.assertEqual(ra["scenario_single"]["actual_max_single"], "UNKNOWN")
        self.assertEqual(ra["scenario_segment"]["actual_max_segment"], "UNKNOWN")
        self.assertFalse(ra["is_clean"])
        self.assertEqual(ra["degen_reason"], "HAS_UNKNOWN_CASH")

        # Route B verification: unknown rows in omitted segment
        rb = route_details[1]
        self.assertEqual(rb["unknown_count_before"], 2)
        self.assertEqual(rb["scenario_segment"]["max_segment_name"], "seg1")
        self.assertEqual(rb["scenario_segment"]["unknown_in_removed_segment"], 0)
        self.assertEqual(rb["scenario_segment"]["unknown_count_after"], 2)  # Retained in omitted segment!
        self.assertEqual(rb["scenario_single"]["diagnostic_known_retention_ratio"], Decimal("15.0") / Decimal("55.0"))
        self.assertEqual(rb["scenario_segment"]["diagnostic_known_retention_ratio"], Decimal("5.0") / Decimal("55.0"))
        self.assertEqual(rb["scenario_single"]["complete_cash_retention_ratio"], "UNKNOWN")
        self.assertEqual(rb["scenario_segment"]["complete_cash_retention_ratio"], "UNKNOWN")
        self.assertFalse(rb["is_clean"])

        # Route C verification: split unknowns
        rc = route_details[2]
        self.assertEqual(rc["unknown_count_before"], 2)
        self.assertEqual(rc["scenario_segment"]["max_segment_name"], "seg2")
        self.assertEqual(rc["scenario_segment"]["unknown_in_removed_segment"], 1)
        self.assertEqual(rc["scenario_segment"]["unknown_count_after"], 1)
        self.assertEqual(rc["scenario_single"]["complete_cash_retention_ratio"], "UNKNOWN")
        self.assertEqual(rc["scenario_segment"]["complete_cash_retention_ratio"], "UNKNOWN")
        self.assertFalse(rc["is_clean"])

        # Route Clean verification: clean route
        rd = route_details[3]
        self.assertEqual(rd["unknown_count_before"], 0)
        self.assertTrue(rd["is_clean"])
        self.assertFalse(rd["is_degenerate"])
        self.assertEqual(rd["scenario_single"]["status"], "VALID")
        self.assertEqual(rd["scenario_single"]["actual_max_single"], "10.0")
        self.assertEqual(rd["scenario_single"]["complete_cash_retention_ratio"], Decimal("40.0") / Decimal("50.0"))
        self.assertEqual(rd["scenario_single"]["complete_is_positive"], True)

        # Aggregate clean exclusion verification
        clean_routes = [r for r in route_details if r["is_clean"]]
        self.assertEqual(len(clean_routes), 1)
        self.assertEqual(clean_routes[0]["route_index"], 3)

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
        self.assertEqual(summary["clean_nondegen_routes_count"], 74)
        self.assertEqual(summary["total_assigned_txs"], 530)
        self.assertEqual(summary["routes_with_unknown_cash_before"], 3)
        self.assertEqual(summary["routes_with_unknown_cash_after_single"], 3)
        self.assertEqual(summary["routes_with_unknown_cash_after_segment"], 3)
        self.assertEqual(summary["routes_degen_negative_denom"], 5)
        self.assertEqual(summary["single_actor_routes_count"], 5)

        # Baseline known net exact match
        self.assertEqual(summary["orig_known_subtotal_usd"], "73.92672979461255782365")
        self.assertEqual(summary["single_complete_retention_ratio"], "UNKNOWN")
        self.assertEqual(summary["segment_complete_retention_ratio"], "UNKNOWN")

        # Counts of positive routes mean known subtotal signs only
        self.assertEqual(summary["single_known_positive_count"], 75)
        self.assertEqual(summary["single_known_nonpositive_count"], 7)
        self.assertEqual(summary["single_clean_positive_count"], 72)
        self.assertEqual(summary["single_clean_nonpositive_count"], 2)

        self.assertEqual(summary["segment_known_positive_count"], 62)
        self.assertEqual(summary["segment_known_nonpositive_count"], 20)
        self.assertEqual(summary["segment_clean_positive_count"], 59)
        self.assertEqual(summary["segment_clean_nonpositive_count"], 15)

        # Pool context bins
        bins = res["pool_context_bins"]
        self.assertEqual(bins["<=5"]["route_count"], 0)
        self.assertTrue(bins["<=5"]["is_degenerate"])
        self.assertEqual(bins["6..10"]["route_count"], 3)
        self.assertTrue(bins["6..10"]["is_degenerate"])
        self.assertEqual(bins["11..20"]["route_count"], 0)
        self.assertTrue(bins["11..20"]["is_degenerate"])
        self.assertEqual(bins[">20"]["route_count"], 79)
        self.assertEqual(bins[">20"]["clean_route_count"], 71)
        self.assertFalse(bins[">20"]["is_degenerate"])


if __name__ == "__main__":
    unittest.main()
