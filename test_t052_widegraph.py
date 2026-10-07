#!/usr/bin/env python3
"""
test_t052_widegraph.py

Unit and regression test suite for T052 wide-graph opportunity topology census.
Covers:
- invalid metadata & invalid token formats
- conflicting tokens across sources
- duplicate metadata & union dedup
- pool ID v4 (32 bytes) vs v2/v3 (20 bytes)
- native 0 currency (valid currency, not wallet, no ERC20 assumption)
- fee unit pips not bps & null fee handling
- triangle rotation normalization
- finite sample cap flag & exact counting
- degenerate cohort detection (n < 5 or zero denominator)
- real source inputs sha256 and full vs focus counts verification
"""

import os
import sys
import json
import tempfile
import unittest

# Ensure tools directory is in path
sys.path.insert(0, os.path.abspath("tools/chain_census"))
from t052_widegraph import (
    validate_pool_id,
    validate_token_address,
    normalize_token_pair,
    normalize_triangle,
    normalize_directed_ring,
    merge_and_validate_pools,
    analyze_pairs_and_groups,
    enumerate_triangles_and_cycles,
    evaluate_strictcash_overlap,
    assemble_dynamic_verdicts,
    run_widegraph_pipeline,
    compute_sha256,
    ZERO_ADDRESS_20
)


class TestT052WideGraph(unittest.TestCase):

    def test_pool_id_validation_v2_v3_v4(self):
        """Test 20-byte V2/V3 address vs 32-byte V4 pool ID vs invalid."""
        v2_addr = "0x" + "a1" * 20
        v4_id = "0x" + "b2" * 32
        invalid_short = "0x1234"
        invalid_type = 12345

        ok, kind = validate_pool_id(v2_addr)
        self.assertTrue(ok)
        self.assertEqual(kind, "v2_v3_20byte_address")

        ok, kind = validate_pool_id(v4_id)
        self.assertTrue(ok)
        self.assertEqual(kind, "v4_32byte_pool_id")

        ok, kind = validate_pool_id(invalid_short)
        self.assertFalse(ok)
        self.assertEqual(kind, "INVALID_POOL_ID_FORMAT")

        ok, kind = validate_pool_id(invalid_type)  # type: ignore
        self.assertFalse(ok)
        self.assertEqual(kind, "NON_STRING_POOL_ID")

    def test_native_zero_currency_and_tokens(self):
        """Test native currency zero address is valid currency, not wallet, no ERC20 assumptions."""
        zero_addr = ZERO_ADDRESS_20
        regular_token = "0x" + "c3" * 20
        invalid_addr = "0xbadtoken"

        ok, kind = validate_token_address(zero_addr)
        self.assertTrue(ok)
        self.assertEqual(kind, "native_currency_zero")

        ok, kind = validate_token_address(regular_token)
        self.assertTrue(ok)
        self.assertEqual(kind, "erc20_token_20bytes")

        ok, kind = validate_token_address(invalid_addr)
        self.assertFalse(ok)
        self.assertEqual(kind, "INVALID_TOKEN_ADDRESS_FORMAT")

    def test_conflicting_tokens(self):
        """Test explicit detection and reporting of token conflicts across sources."""
        pid = "0x" + "11" * 20
        t0 = "0x" + "22" * 20
        t1 = "0x" + "33" * 20
        t1_conflict = "0x" + "44" * 20

        formal = {
            pid: {"token0": t0, "token1": t1, "fee": 500, "venue": "uniswap_v3"}
        }
        focus = {
            pid: {"token0": t0, "token1": t1_conflict, "fee": 500, "venue": "uniswap_v3"}
        }

        res = merge_and_validate_pools(formal, focus)
        self.assertEqual(len(res["conflicts"]), 1)
        self.assertEqual(res["conflicts"][0]["kind"], "TOKEN_CONFLICT")
        self.assertEqual(res["counts"]["conflicts_count"], 1)

    def test_duplicate_metadata_and_union_dedup(self):
        """Test identical metadata duplicate deduplication across sources."""
        pid1 = "0x" + "11" * 20
        pid2 = "0x" + "22" * 20
        t0 = "0x" + "aa" * 20
        t1 = "0x" + "bb" * 20

        formal = {
            pid1: {"token0": t0, "token1": t1, "fee": 500, "venue": "uniswap_v3"}
        }
        focus = {
            pid1: {"token0": t0, "token1": t1, "fee": 500, "venue": "uniswap_v3"},
            pid2: {"token0": t0, "token1": t1, "fee": 3000, "venue": "uniswap_v3"}
        }

        res = merge_and_validate_pools(formal, focus)
        self.assertEqual(res["counts"]["union_total"], 2)
        self.assertEqual(res["counts"]["intersection"], 1)
        self.assertEqual(res["counts"]["conflicts_count"], 0)

    def test_fee_unit_pips_not_bps_and_null_fee(self):
        """Test fee is stored as pips and null fee is tagged UNKNOWN_NULL_FEE."""
        pid1 = "0x" + "11" * 20
        pid2 = "0x" + "22" * 20
        t0 = "0x" + "aa" * 20
        t1 = "0x" + "bb" * 20

        formal = {
            pid1: {"token0": t0, "token1": t1, "fee": 500, "venue": "uniswap_v3"},  # 500 pips = 5 bps
            pid2: {"token0": t0, "token1": t1, "fee": None, "venue": "uniswap_v2"}  # null fee
        }

        res = merge_and_validate_pools(formal, {})
        pools = res["merged_pools"]
        self.assertEqual(pools[pid1]["fee_effective"], 500)
        self.assertEqual(pools[pid2]["fee_effective"], "UNKNOWN_NULL_FEE")
        self.assertEqual(res["counts"]["null_fee_pools"], 1)

    def test_triangle_rotation_normalization(self):
        """Test directed ring rotation normalization to canonical minimum starting token."""
        t_a = "0x" + "11" * 20
        t_b = "0x" + "22" * 20
        t_c = "0x" + "33" * 20

        ring1 = [t_a, t_b, t_c, t_a]
        ring2 = [t_b, t_c, t_a, t_b]
        ring3 = [t_c, t_a, t_b, t_c]

        norm1 = normalize_directed_ring(ring1)
        norm2 = normalize_directed_ring(ring2)
        norm3 = normalize_directed_ring(ring3)

        self.assertEqual(norm1, (t_a, t_b, t_c))
        self.assertEqual(norm1, norm2)
        self.assertEqual(norm2, norm3)

        # Unordered triangle
        tri = normalize_triangle(t_c, t_a, t_b)
        self.assertEqual(tri, (t_a, t_b, t_c))

    def test_finite_cap_flag_and_exact_enumeration(self):
        """Test deterministic finite sample cap flag: exact count preserved, is_truncated=True."""
        t_a = "0x" + "11" * 20
        t_b = "0x" + "22" * 20
        t_c = "0x" + "33" * 20

        pair_ab = normalize_token_pair(t_a, t_b)
        pair_bc = normalize_token_pair(t_b, t_c)
        pair_ca = normalize_token_pair(t_c, t_a)

        # 3 pools on edge AB, 2 pools on BC, 2 pools on CA => 3*2*2 = 12 pool cycles
        pair_to_pools = {
            pair_ab: [{"pool_id": f"p_ab_{i}"} for i in range(3)],
            pair_bc: [{"pool_id": f"p_bc_{i}"} for i in range(2)],
            pair_ca: [{"pool_id": f"p_ca_{i}"} for i in range(2)]
        }

        # Run with cap = 5
        res = enumerate_triangles_and_cycles(pair_to_pools, sample_cap=5)
        self.assertEqual(res["unique_currency_rings_unordered"], 1)
        self.assertEqual(res["exact_pool_cycles_count_unordered"], 12)
        self.assertEqual(res["samples_yielded"], 5)
        self.assertTrue(res["is_truncated"])

        # Run with cap = 20
        res2 = enumerate_triangles_and_cycles(pair_to_pools, sample_cap=20)
        self.assertEqual(res2["exact_pool_cycles_count_unordered"], 12)
        self.assertEqual(res2["samples_yielded"], 12)
        self.assertFalse(res2["is_truncated"])

    def test_degenerate_detection(self):
        """Test small sample size (<5) flagged as DEGENERATE."""
        # Test strictcash overlap with only 2 pools (<5)
        t022_fixture = {
            "t022": {"loaded": True, "pools": ["0x" + "11" * 20, "0x" + "22" * 20]},
            "t047": {"loaded": True, "cases": []}
        }
        res = evaluate_strictcash_overlap({}, set(), {}, t022_fixture)
        self.assertTrue(res["t022"]["degenerate"])
        self.assertTrue(res["t047"]["degenerate"])

        verdicts = assemble_dynamic_verdicts(
            {"conflicts_count": 0, "invalid_records_count": 0, "union_total": 10, "focus_only": 2, "formal_only": 5, "intersection": 3},
            {"pairs_exact_2_pools_outside_focus": 0, "pairs_ge_2_pools_outside_focus": 0, "total_unique_pairs": 5},
            {"unique_currency_rings_unordered": 0, "exact_pool_cycles_count_unordered": 0, "sample_cap": 50, "is_truncated": False},
            res
        )
        self.assertEqual(verdicts["t022_verdict"], "DEGENERATE_SAMPLE_TOO_SMALL")
        self.assertEqual(verdicts["t047_verdict"], "DEGENERATE_SAMPLE_TOO_SMALL")

    def test_real_inputs_pipeline_and_sha(self):
        """Test actual real sources SHA256 and full vs focus counts."""
        formal_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T002-capture/formal-inputs.jsonl"
        focus_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T031_focus_inputs/tri3_focus_watchlist.json"
        t022_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T022_poolfootprint/T022_poolfootprint_primary.json"
        t047_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T047_primary_independent.json"

        self.assertTrue(os.path.exists(formal_path), "formal-inputs.jsonl must exist")
        self.assertTrue(os.path.exists(focus_path), "tri3_focus_watchlist.json must exist")

        expected_formal_sha = "60a731a11c27353765ef7644ea5181cadbba0b7ae5fd912c2b34c1909ac816bb"
        expected_focus_sha = "cba2118253b05847ef45f3f32a022f307cd54ddf5a9c0dd33a4dee0674ce886f"

        actual_formal_sha = compute_sha256(formal_path)
        actual_focus_sha = compute_sha256(focus_path)

        self.assertEqual(actual_formal_sha, expected_formal_sha)
        self.assertEqual(actual_focus_sha, expected_focus_sha)

        # Temporary out dir retained under system TMPDIR (never deleted)
        tmp_out = tempfile.mkdtemp(prefix="t052_test_out_")

        res = run_widegraph_pipeline(
            formal_path=formal_path,
            focus_path=focus_path,
            t022_path=t022_path,
            t047_path=t047_path,
            out_dir=tmp_out,
            sample_cap=500
        )

        counts = res["merge_counts"]
        self.assertEqual(counts["union_total"], 3413)
        self.assertEqual(counts["conflicts_count"], 0)
        self.assertEqual(counts["invalid_records_count"], 0)
        self.assertEqual(counts["formal_only"], 2333)
        self.assertEqual(counts["focus_only"], 390)
        self.assertEqual(counts["intersection"], 690)

        # Verify currency rings and pool cycles
        tri_top = res["triangle_topology"]
        self.assertEqual(tri_top["unique_currency_rings_unordered"], 493)
        self.assertEqual(tri_top["exact_pool_cycles_count_unordered"], 263189)
        self.assertTrue(tri_top["is_truncated"])
        self.assertEqual(tri_top["samples_yielded"], 500)

        # Verify pairs outside focus
        pair_sum = res["pair_summary"]
        self.assertEqual(pair_sum["total_unique_pairs"], 947)
        self.assertEqual(pair_sum["pairs_exact_2_pools_outside_focus"], 145)
        self.assertEqual(pair_sum["pairs_ge_2_pools_outside_focus"], 317)

        # Verify strictcash overlap
        sc = res["strictcash_overlap"]
        self.assertEqual(sc["t022"]["total_pools"], 55)
        self.assertEqual(sc["t022"]["in_union_widegraph"], 55)
        self.assertEqual(sc["t022"]["in_focus_watchlist"], 48)
        self.assertEqual(sc["t022"]["difference_union_minus_focus"], 7)


if __name__ == "__main__":
    unittest.main()
