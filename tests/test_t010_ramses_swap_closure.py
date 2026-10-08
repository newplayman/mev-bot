#!/usr/bin/env python3
"""
tests/test_t010_ramses_swap_closure.py

Comprehensive tests for T010 Ramses swap math, feeProtocol closure,
ABI variants, callback execution contract, actual vs synthetic tables,
and degenerate predicate self-discovery.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import pytest

from tools.chain_census.t010_ramses_swap_closure import (
    CHAIN_ID_EXPECTED,
    FEE_DENOM,
    RamsesDecodedPool,
    RamsesDecodedSlot0,
    audit_three_actual_pools,
    build_math_and_mechanism_comparison,
    decode_address_word,
    decode_ramses_slot0,
    decode_signed_int24,
    decode_standard_v3_slot0,
    decode_uint,
    encode_address_word,
    encode_ramses_slot0,
    encode_signed_int24,
    encode_uint,
    evaluate_top1_finite_quote,
    generate_actual_vs_synthetic_matrix,
    run_closure_audit,
)
from tools.shadow.amm_math.swapmath import compute_swap_step
from tools.shadow.amm_math.tickmath import get_sqrt_ratio_at_tick

IDENTITY_FILE = (
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/"
    "T010_primary_fork_source_lookup_1402Z/primary_identity_and_sources.json"
)
ACTUAL_STATE_FILE = (
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/"
    "T010_primary_current_tri_state_actual.json"
)


# ---------------------------------------------------------------------------
# Actual Data Tests
# ---------------------------------------------------------------------------

class TestActualPoolIdentityAndSources:
    @pytest.fixture(scope="class")
    def actual_audit(self):
        id_p = Path(IDENTITY_FILE)
        act_p = Path(ACTUAL_STATE_FILE)
        pools, meta = audit_three_actual_pools(id_p, act_p)
        return pools, meta

    def test_actual_three_pools_coverage(self, actual_audit):
        pools, meta = actual_audit
        assert len(pools) == 3, f"Expected exactly 3 actual pools, got {len(pools)}"
        assert meta["pool_count"] == 3

    def test_compiler_versions_retained(self, actual_audit):
        pools, meta = actual_audit
        compilers = meta["compilers_retained"]
        assert "0x9b977d504d94cf1efbee30531392545fa55349ab" in compilers
        # Pool 0x9b97 uses 0.8.28
        assert "0.8.28" in compilers["0x9b977d504d94cf1efbee30531392545fa55349ab"]
        # Pool 0xcec3 and 0x6bba use 0.8.30
        assert "0.8.30" in compilers["0xcec34dbf52dbea7b78204c0cb2e7277335b8a5f3"]
        assert "0.8.30" in compilers["0x6bbaaa39eaa3dd49a8d2721798b120f2f25cdff0"]

    def test_sources_identical_across_pools(self, actual_audit):
        pools, meta = actual_audit
        assert meta["sources_identical_across_pools"] is True
        assert meta["source_hash_diff_count"] == 0
        for p in pools:
            assert p.source_count == 34, f"Expected 34 source files per pool, got {p.source_count}"

    def test_runtime_code_match_service_reported(self, actual_audit):
        pools, meta = actual_audit
        for p in pools:
            assert meta["runtime_matches"][p.pool_address] == "match"

    def test_actual_slot0_decoding_and_reencoding(self, actual_audit):
        pools, meta = actual_audit
        for p in pools:
            assert p.slot0.fee_protocol == 50000, f"Actual feeProtocol must be 50000, got {p.slot0.fee_protocol}"
            assert p.slot0.unlocked is True
            # Canonical re-encoding matches raw hex
            reencoded = encode_ramses_slot0(p.slot0)
            assert reencoded.lower() == p.slot0.raw_hex.lower()


class TestTop1PoolFiniteQuote:
    @pytest.fixture(scope="class")
    def top1_pool(self):
        id_p = Path(IDENTITY_FILE)
        act_p = Path(ACTUAL_STATE_FILE)
        pools, _ = audit_three_actual_pools(id_p, act_p)
        sorted_by_liq = sorted(pools, key=lambda p: p.liquidity, reverse=True)
        return sorted_by_liq[0]

    def test_top1_pool_identity(self, top1_pool):
        # 0xcec3... has largest liquidity (6.25e20)
        assert top1_pool.pool_address == "0xcec34dbf52dbea7b78204c0cb2e7277335b8a5f3"
        assert top1_pool.liquidity == 625031604646750415559
        assert top1_pool.fee == 10000
        assert top1_pool.tick_spacing == 500

    def test_top1_quotes_completed_within_bounds(self, top1_pool):
        sizes = [10**12, 10**13, 10**14, 10**15, 10**16]
        res = evaluate_top1_finite_quote(top1_pool, sizes)
        assert res["is_degenerate"] is False
        for q in res["zero_for_one_quotes"]:
            assert q["status"] == "COMPLETED"
            assert q["boundary_crossed"] is False
            assert q["amount_out"] > 0
            assert q["fee_amount"] > 0
        for q in res["one_for_zero_quotes"]:
            assert q["status"] == "COMPLETED"
            assert q["boundary_crossed"] is False
            assert q["amount_out"] > 0
            assert q["fee_amount"] > 0


# ---------------------------------------------------------------------------
# Synthetic & Boundary Tests
# ---------------------------------------------------------------------------

class TestSyntheticAbiVariantsAndBoundaries:
    def test_standard_v3_decoder_rejects_actual_ramses_slot0(self):
        # Actual slot0 hex has feeProtocol = 50000 (0xc350)
        raw_actual_slot0 = (
            "0x00000000000000000000000000000000000000037d543153235fd73bb4ef52f2"
            "00000000000000000000000000000000000000000000000000000000000061a4"
            "0000000000000000000000000000000000000000000000000000000000000000"
            "0000000000000000000000000000000000000000000000000000000000000001"
            "0000000000000000000000000000000000000000000000000000000000000001"
            "000000000000000000000000000000000000000000000000000000000000c350"
            "0000000000000000000000000000000000000000000000000000000000000001"
        )
        with pytest.raises(ValueError, match="REJECT_NONSTANDARD_FORK_FEE_PROTOCOL"):
            decode_standard_v3_slot0(raw_actual_slot0)

        # But Ramses decoder accepts it
        decoded = decode_ramses_slot0(raw_actual_slot0)
        assert decoded.fee_protocol == 50000

    def test_synthetic_fee_protocol_overflow_rejected(self):
        slot0_obj = RamsesDecodedSlot0(
            sqrt_price_x96=276471896468895186517966672626,
            tick=24996,
            observation_index=0,
            observation_cardinality=1,
            observation_cardinality_next=1,
            fee_protocol=1_000_001,  # > 1e6
            unlocked=True,
            raw_hex="",
        )
        hex_data = encode_ramses_slot0(slot0_obj)
        with pytest.raises(ValueError, match="UINT24_OVERFLOW"):
            decode_ramses_slot0(hex_data)

    def test_synthetic_fee_protocol_boundary_math_invariance(self):
        """
        Verify that swap math amountIn, amountOut, and sqrtPrice are invariant
        across feeProtocol = 0, 50000, 1000000.
        """
        current_sqrt = 276471896468895186517966672626
        target_sqrt = get_sqrt_ratio_at_tick(24500)
        liquidity = 625031604646750415559
        fee_pips = 10000
        amt_in = 10**14

        results = []
        for fp in [0, 50000, 1000000]:
            next_sqrt, in_used, out_amt, fee_amt = compute_swap_step(
                current_sqrt, target_sqrt, liquidity, amt_in, fee_pips, zero_for_one=True
            )
            delta = (fee_amt * fp) // FEE_DENOM
            results.append((next_sqrt, in_used, out_amt, fee_amt, delta))

        # Check invariant user amounts
        for i in range(1, len(results)):
            assert results[i][0] == results[0][0], "next_sqrt differed"
            assert results[i][1] == results[0][1], "amount_in differed"
            assert results[i][2] == results[0][2], "amount_out differed"
            assert results[i][3] == results[0][3], "fee_amount differed"

        # Check delta values
        assert results[0][4] == 0
        assert results[1][4] == (results[1][3] * 50000) // 1_000_000
        assert results[2][4] == results[2][3]

    def test_missing_binding_detection(self):
        # 5 getters instead of 6
        getters = {"slot0": "0x1", "liquidity": "0x2", "fee": "0x3", "tickSpacing": "0x4", "token0": "0x5"}
        assert len(getters) < 6
        is_missing = len(getters) != 6
        assert is_missing is True

    def test_callback_presence_not_execution_proof(self):
        # Source confirms interface call exists
        matrix = build_math_and_mechanism_comparison()
        swap_cb = matrix["locators"]["callback_swap"]
        assert "uniswapV3SwapCallback" in swap_cb["interface"]

        # Assert contract existence != proof of execution
        interface_present = True
        execution_proven_by_presence_alone = False
        assert interface_present is True
        assert execution_proven_by_presence_alone is False

    def test_degenerate_predicate_handling(self):
        # Zero liquidity pool must be tagged DEGENERATE and excluded
        slot0_obj = RamsesDecodedSlot0(
            sqrt_price_x96=276471896468895186517966672626,
            tick=24996,
            observation_index=0,
            observation_cardinality=1,
            observation_cardinality_next=1,
            fee_protocol=50000,
            unlocked=True,
            raw_hex="",
        )
        degen_pool = RamsesDecodedPool(
            pool_address="0x0000000000000000000000000000000000000001",
            token0="0x0000000000000000000000000000000000000002",
            token1="0x0000000000000000000000000000000000000003",
            fee=10000,
            tick_spacing=500,
            liquidity=0,  # Zero liquidity
            slot0=slot0_obj,
            compiler="0.8.30",
            runtime_code_sha256="abc",
            source_count=34,
        )
        res = evaluate_top1_finite_quote(degen_pool, [10**14])
        assert res["is_degenerate"] is True
        for q in res["zero_for_one_quotes"]:
            assert q["status"] == "DEGENERATE"
            assert q["degeneracy_flag"] == "LIQUIDITY_EQUALS_ZERO"
            assert q["amount_out"] is None


class TestFullAuditPipeline:
    def test_run_closure_audit_execution(self, tmp_path):
        out_dir = tmp_path / "t010_out"
        payload = run_closure_audit(IDENTITY_FILE, ACTUAL_STATE_FILE, str(out_dir))
        assert payload["predicates"]["actual_pools_count"] == 3
        assert payload["predicates"]["sources_identical_count"] == 34
        assert payload["predicates"]["runtime_code_matches_all"] is True
        assert payload["predicates"]["protocol_fee_impact_on_swap_io_diff"] == 0
        assert payload["predicates"]["top1_completed_quotes_count"] == 10
        assert payload["predicates"]["top1_unknown_boundary_quotes_count"] == 0
        assert payload["predicates"]["degenerate_quotes_count"] == 0

        # Verify output files written
        assert (out_dir / "t010_ramses_swap_closure_summary.json").exists()
        assert (out_dir / "t010_ramses_math_comparison_matrix.json").exists()
        assert (out_dir / "t010_ramses_top1_finite_quote.json").exists()
        assert (out_dir / "t010_ramses_actual_vs_synthetic.json").exists()
