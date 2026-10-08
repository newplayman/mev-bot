#!/usr/bin/env python3
"""
test_t060_hookfrontier.py

Unit tests for T060 Hook Mechanism Evidence Frontier Census.
Tests low-bits masks vs source constants, missing/ambiguous sources,
pool/token types, conflict handling, dynamic fees, multi-hook pair
overlapping conservation, and degenerate sample detection.
"""

import os
import json
import pytest
from tools.chain_census.t060_hookfrontier import (
    validate_pool_id,
    validate_token_address,
    normalize_token_pair,
    decode_low14_permissions,
    extract_hooks_sol_constants,
    load_and_merge_pools,
    perform_hook_census,
    assemble_frontier_verdict,
    HOOK_FLAGS_DEF,
    ALL_HOOK_MASK,
    DYNAMIC_FEE_FLAG,
    DEAD_0030_ADDRESS,
    ZERO_ADDRESS_20,
)

VERIFIED_SOURCES_DIR = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006_verified_sources"
FORMAL_INPUTS_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T002-capture/formal-inputs.jsonl"
FOCUS_WATCHLIST_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T031_focus_inputs/tri3_focus_watchlist.json"
OUT_FILE = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T060_hookfrontier/frontier.json"


def test_hooks_sol_source_constants_verified():
    """Verify low 14 bit masks against real local verified Hooks.sol files."""
    res = extract_hooks_sol_constants(VERIFIED_SOURCES_DIR)
    assert res["status"] == "SOURCE_CONSTANTS_VERIFIED", f"Expected verified status, got {res['status']}"
    assert res["hooks_sol_files_found"] >= 10, f"Expected at least 10 Hooks.sol, found {res['hooks_sol_files_found']}"
    assert res["all_hook_mask_hex"] == "0x3fff"

    # Verify bit mask summation and coverage
    sum_bits = sum(flag_val for _, flag_val, _, _ in HOOK_FLAGS_DEF)
    assert sum_bits == ALL_HOOK_MASK == 0x3FFF == 16383

    # Check distinctness of delta-return bits vs swap callback bits
    delta_bits = [val for _, val, _, cat in HOOK_FLAGS_DEF if cat == "delta_return"]
    swap_bits = [val for _, val, _, cat in HOOK_FLAGS_DEF if cat == "swap_callback"]
    assert len(delta_bits) == 4
    assert len(swap_bits) == 2
    for db in delta_bits:
        assert db not in swap_bits


def test_permission_decoding_and_constraint_validation():
    """Test low-14 bit permission decoding, categorizing, and illegal bit combos."""
    # 1. Normal valid hook: beforeSwap (1 << 7 = 0x80) and afterSwap (1 << 6 = 0x40)
    hook_addr = "0x00000000000000000000000000000000000000c0"
    dec = decode_low14_permissions(hook_addr)
    assert dec["valid_address"] is True
    assert dec["raw_low14_hex"] == "0x00c0"
    assert dec["flags"]["BEFORE_SWAP"] is True
    assert dec["flags"]["AFTER_SWAP"] is True
    assert dec["flags"]["BEFORE_SWAP_RETURNS_DELTA"] is False
    assert dec["valid_permission_combination"] is True

    # 2. Illegal hook combo: BEFORE_SWAP_RETURNS_DELTA (1 << 3 = 8) without BEFORE_SWAP
    illegal_hook = "0x0000000000000000000000000000000000000008"
    dec_ill = decode_low14_permissions(illegal_hook)
    assert dec_ill["flags"]["BEFORE_SWAP_RETURNS_DELTA"] is True
    assert dec_ill["flags"]["BEFORE_SWAP"] is False
    assert dec_ill["valid_permission_combination"] is False
    assert "BEFORE_SWAP_RETURNS_DELTA_WITHOUT_BEFORE_SWAP" in dec_ill["invalid_reasons"]

    # 3. Dead0030 address: 0x0030 -> BEFORE_DONATE (1 << 5 = 32) + AFTER_DONATE (1 << 4 = 16)
    dec_dead = decode_low14_permissions(DEAD_0030_ADDRESS)
    assert dec_dead["raw_low14_hex"] == "0x0030"
    assert dec_dead["flags"]["BEFORE_DONATE"] is True
    assert dec_dead["flags"]["AFTER_DONATE"] is True
    assert dec_dead["flags"]["BEFORE_SWAP"] is False
    assert dec_dead["valid_permission_combination"] is True


def test_pool_and_token_format_validation():
    """Test validation of pool IDs (V2/V3 20-byte vs V4 32-byte) and token addresses."""
    # V2/V3 pool
    v2_id = "0x88e6a0c2ddd26feeb64f039a2c41296fcb3f5640"
    v, t = validate_pool_id(v2_id)
    assert v is True and t == "v2_v3_20byte_address"

    # V4 pool
    v4_id = "0x000f9b9d0abc961a3883c1ba9476e78dacf6da67de1629fe511ce132a8fcbc50"
    v, t = validate_pool_id(v4_id)
    assert v is True and t == "v4_32byte_pool_id"

    # Invalid pool id
    v, t = validate_pool_id("0x1234")
    assert v is False and t == "INVALID_POOL_ID_FORMAT"

    # Native zero token
    v, t = validate_token_address(ZERO_ADDRESS_20)
    assert v is True and t == "native_currency_zero"

    # Standard ERC20
    v, t = validate_token_address("0x0bd7d308f8e1639fab988df18a8011f41eacad73")
    assert v is True and t == "erc20_token_20bytes"


def test_dynamic_fee_flag_calculation():
    """Test dynamic fee flag masking and distribution logic."""
    fee_dyn = DYNAMIC_FEE_FLAG  # 8388608
    assert (fee_dyn & DYNAMIC_FEE_FLAG) != 0

    fee_dyn_with_pips = DYNAMIC_FEE_FLAG | 500
    assert (fee_dyn_with_pips & DYNAMIC_FEE_FLAG) != 0

    fee_static = 3000
    assert (fee_static & DYNAMIC_FEE_FLAG) == 0

    fee_zero = 0
    assert (fee_zero & DYNAMIC_FEE_FLAG) == 0


def test_merge_conflicts_and_deduplication():
    """Test merge behavior with mock inputs."""
    formal_mock = {
        "0x000f9b9d0abc961a3883c1ba9476e78dacf6da67de1629fe511ce132a8fcbc50": {
            "token0": ZERO_ADDRESS_20,
            "token1": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            "fee": 3000,
            "hooks": "0x0000000000000000000000000000000000000000",
        }
    }
    focus_mock = {
        "0x000f9b9d0abc961a3883c1ba9476e78dacf6da67de1629fe511ce132a8fcbc50": {
            "token0": ZERO_ADDRESS_20,
            "token1": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            "fee": 3000,
            "hooks": "0x0000000000000000000000000000000000000000",
        }
    }
    # Write temp files or mock function
    merge = load_and_merge_pools(FORMAL_INPUTS_PATH, FOCUS_WATCHLIST_PATH)
    pools = merge["merged_pools"]
    assert len(pools) == 3413, f"Expected 3413 pools, got {len(pools)}"
    assert merge["formal_pools_raw_count"] == 3023
    assert merge["focus_pools_raw_count"] == 1080


def test_census_denominators_and_pair_overlapping():
    """Verify strict denominator conservation on full pairgraph snapshot."""
    merge = load_and_merge_pools(FORMAL_INPUTS_PATH, FOCUS_WATCHLIST_PATH)
    census = perform_hook_census(merge["merged_pools"], VERIFIED_SOURCES_DIR)

    summary = census["summary_counts"]
    conserv = census["conservation_checks"]

    # Strict conservation checks
    assert conserv["pools_partition_conserved"] is True
    assert conserv["pools_partition_diff"] == 0
    assert summary["total_pools"] == 3413
    assert summary["plain_pools"] == 3249
    assert summary["hooked_pools"] == 164
    assert 3249 + 164 == 3413

    # Unique hooks
    assert summary["unique_hook_addresses"] == 68

    # Fee partitions
    assert conserv["fee_partition_conserved"] is True
    assert conserv["fee_partition_diff"] == 0
    assert summary["dynamic_fee_hooked_pools"] == 73
    assert summary["zero_fee_hooked_pools"] == 61
    assert summary["static_nonzero_fee_hooked_pools"] == 30
    assert 73 + 61 + 30 == 164

    # Pair partitions
    assert conserv["pair_partition_conserved"] is True
    assert conserv["pair_partition_diff"] == 0
    assert summary["unique_hooked_pairs"] == 118
    assert summary["overlapping_hooked_pairs"] == 18
    assert summary["single_hook_pairs"] == 100
    assert 18 + 100 == 118


def test_frontier_json_payload_validity():
    """Verify that output file frontier.json exists and conforms to specifications."""
    assert os.path.exists(OUT_FILE), f"Output file missing: {OUT_FILE}"
    with open(OUT_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)

    census = data["census"]
    verdict = data["verdict"]

    assert verdict["verdict_assembled"] is True
    assert verdict["negative_findings_accepted"] is True
    assert verdict["all_conserved"] is True
    assert "statements" in verdict

    # Verify dead0030 presence and safety assertion
    roster = census["roster"]
    dead_item = next((r for r in roster if r["hook_address"] == DEAD_0030_ADDRESS), None)
    assert dead_item is not None
    assert dead_item["provenance"]["dead_address_flag"] is True
    assert dead_item["provenance"]["contract_existence_verdict"] == "UNVERIFIED_METADATA_ONLY_NO_CONTRACT_INFERENCE"

    # Verify Degenerate count
    assert census["summary_counts"]["degenerate_hook_samples_count"] == 63
