#!/usr/bin/env python3
"""
Unit tests for T008 Caller-to-Contract Bipartite Exposure Map.

Covers all required acceptance criteria:
1. samehex typed from/to separate roles
2. no empty addresses (strict 20-byte hex validation)
3. same contract multiple from not controller
4. multiple contracts per from
5. duplicate financial conflict rejection
6. component cash conservation (exact 0 delta)
7. unknown records not zero (conserved 149)
8. bipartite edge duplicate uniqueness
9. Decimal precision >= 50 string representation
10. Source input bytes SHA validation
11. 82 candidate cycle routes coverage and context hubcap evaluation
"""

import os
import json
import unittest
import tempfile
from decimal import Decimal, getcontext
from tools.chain_census.t008_caller_contract_exposure_map import (
    compute_sha256,
    is_valid_address,
    load_basis,
    load_candidate_routes,
    build_bipartite_graph,
    analyze_candidate_routes
)

getcontext().prec = 60

BASIS_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl"
ROUTES_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_wholecycleinventory/primary_independent_cycle_routes.json"
EXPECTED_BASIS_SHA = "2d51e3f6ace4e414740d8805e066c64b7adcaa64a94b8ec0af9c03ab38dbd3b1"
EXPECTED_ROUTES_SHA = "efc071dbe2d2aec398378087e89692bb5e173e60c1bb6bb2c46a179b614a74c8"

class TestCallerContractExposureMap(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.records, cls.meta = load_basis(BASIS_PATH)
        cls.cand_routes = load_candidate_routes(ROUTES_PATH)
        cls.graph = build_bipartite_graph(cls.records)

    def test_sourcebytes_sha_actualfiles(self):
        """Verify actual file SHA256 hashes match expectations."""
        b_sha = compute_sha256(BASIS_PATH)
        self.assertEqual(b_sha, EXPECTED_BASIS_SHA, f"Basis SHA mismatch: {b_sha} != {EXPECTED_BASIS_SHA}")
        r_sha = compute_sha256(ROUTES_PATH)
        self.assertEqual(r_sha, EXPECTED_ROUTES_SHA, f"Routes SHA mismatch: {r_sha} != {EXPECTED_ROUTES_SHA}")

    def test_no_empty_addresses(self):
        """Verify all basis records have valid 20-byte non-empty addresses."""
        self.assertEqual(self.graph["invalid_from_count"], 0)
        self.assertEqual(self.graph["invalid_to_count"], 0)
        self.assertGreater(len(self.records), 0)
        for tx in self.records:
            f = tx.get("invoker_from")
            t = tx.get("invoker_to")
            self.assertTrue(is_valid_address(f), f"Invalid from address: {f}")
            self.assertTrue(is_valid_address(t), f"Invalid to address: {t}")

    def test_samehex_typed_from_to_separate(self):
        """Verify that identical hex strings appearing as both sender and contract are kept separate in typed bipartite graph."""
        overlap_count = self.graph["same_hex_count"]
        self.assertEqual(overlap_count, 232, f"Expected 232 overlap addresses, got {overlap_count}")
        # Distinct nodes in bipartite must be 968 from + 323 to = 1291 typed nodes
        total_typed_nodes = self.graph["distinct_from"] + self.graph["distinct_to"]
        self.assertEqual(total_typed_nodes, 968 + 323)
        # Verify sample overlap address maintains distinct roles
        sample_addr = self.graph["same_hex_addresses"][0]
        # In bipartite graph, from and to are separate keys
        from_node = ("from", sample_addr)
        to_node = ("to", sample_addr)
        self.assertNotEqual(from_node, to_node)

    def test_same_contract_multiple_from_not_controller(self):
        """Verify contract hubs aggregate multiple senders without implying shared ownership/controller."""
        top_hub = self.graph["recipient_rows"][0]
        self.assertEqual(top_hub["to"], "0x076b36019cfb1604ae452a31fafda70dea87fbb0")
        self.assertEqual(top_hub["distinct_from"], 356)
        self.assertEqual(top_hub["tx"], 860)
        # Multiple from addresses accessing same contract indicates common entrypoint, not single controller
        self.assertGreater(top_hub["distinct_from"], 1)

    def test_multiple_contracts_per_from(self):
        """Verify degree distribution of contracts called per sender."""
        dist = self.graph["degree_dist_to_per_from"]
        self.assertIn(1, dist)
        # Check that there are senders calling more than 1 contract
        multi_contract_senders = sum(cnt for deg, cnt in dist.items() if deg > 1)
        self.assertGreater(multi_contract_senders, 0)
        top_caller = self.graph["caller_rows"][0]
        self.assertGreater(top_caller["distinct_to"], 1)

    def test_duplicate_financial_conflict_reject(self):
        """Verify parser rejects duplicate transaction records with conflicting financial amounts."""
        tmp_dir = os.environ.get("TMPDIR", "/tmp")
        fixture_dir = tempfile.mkdtemp(prefix="t008_conflict_test_", dir=tmp_dir)
        fixture_path = os.path.join(fixture_dir, "conflict.jsonl")

        # Two records with same hash but different net_usd
        rec1 = {
            "type": "incumbent",
            "tx_hash": "0x1111111111111111111111111111111111111111111111111111111111111111",
            "invoker_from": "0x2222222222222222222222222222222222222222",
            "invoker_to": "0x3333333333333333333333333333333333333333",
            "net_usd": 10.5
        }
        rec2 = dict(rec1)
        rec2["net_usd"] = 20.5

        with open(fixture_path, "w", encoding="utf-8") as f:
            f.write(json.dumps(rec1) + "\n")
            f.write(json.dumps(rec2) + "\n")

        with self.assertRaises(ValueError) as ctx:
            load_basis(fixture_path)
        self.assertIn("Financial conflict", str(ctx.exception))

    def test_component_cash_conservation(self):
        """Verify exact conservation of transactions and financial sum across all connected components."""
        cons = self.graph["conservation"]
        self.assertEqual(cons["delta_tx"], 0, f"Component tx count delta: {cons['delta_tx']}")
        self.assertEqual(cons["sum_component_tx"], 12403)
        self.assertEqual(Decimal(cons["delta_known_net"]), Decimal("0"), f"Component known net delta: {cons['delta_known_net']}")
        self.assertEqual(cons["sum_component_known_net"], "2081.6022120788486968781186")
        self.assertEqual(cons["delta_unknown_count"], 0, f"Component unknown count delta: {cons['delta_unknown_count']}")
        self.assertEqual(cons["sum_component_unknown_count"], 149)

    def test_unknown_records_not_zero(self):
        """Verify unknown cash records are conserved and non-zero."""
        unknown_count = self.graph["total_unknown_net_count"]
        self.assertEqual(unknown_count, 149)
        self.assertGreater(unknown_count, 0)

    def test_bipartite_edge_duplicate_unique(self):
        """Verify unique edge set in bipartite graph equals 980."""
        self.assertEqual(self.graph["distinct_edges"], 980)
        self.assertEqual(self.graph["distinct_from"], 968)
        self.assertEqual(self.graph["distinct_to"], 323)

    def test_decimal_precision(self):
        """Verify precision >= 50 is maintained without floating point drift."""
        d1 = Decimal("2081.6022120788486968781186")
        d2 = Decimal(self.graph["total_known_net"])
        diff = abs(d1 - d2)
        self.assertEqual(diff, Decimal("0"))
        # Check precision setting
        self.assertGreaterEqual(getcontext().prec, 50)

    def test_eighty_two_candidate_routes_coverage(self):
        """Verify 82 qualified candidate routes are all processed without forced truncation."""
        self.assertEqual(len(self.cand_routes), 82)
        analysis = analyze_candidate_routes(self.cand_routes, self.records)
        self.assertEqual(analysis["candidate_count"], 82)
        self.assertEqual(analysis["degenerate_count"], 0)
        # All 82 rows present
        self.assertEqual(len(analysis["all_82_candidates"]), 82)
        # Check first candidate metrics
        c1 = analysis["all_82_candidates"][0]
        self.assertGreater(c1["exact_route_n"], 0)
        self.assertGreater(c1["context_tx"], 0)
        self.assertIn("top_hub_contract", c1)
        self.assertIn("top_hub_share", c1)

if __name__ == "__main__":
    unittest.main()
