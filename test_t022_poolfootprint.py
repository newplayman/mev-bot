#!/usr/bin/env python3
"""
test_t022_poolfootprint.py: Comprehensive test suite for T022 pool footprint analysis.

Coverage requirements:
1. missingmeta: Graceful handling of pools absent from metadata, tagging fields as UNKNOWN.
2. directionalpair reversal: Order invariance of normalized unordered token pairs regardless of token0/token1 direction.
3. overlappingpaths: Strict grouping of whole cycles once, isolating associated pool exposure from totalPnL.
4. mixedassets: Strict token denomination separation without cross-asset summation or fake USD pricing.
5. deduphash: Deduplication of records with identical tx_hash while preserving first occurrence.
6. boolrawcash: Strict type validation rejecting bool (True/False), float, str, negative, and zero values.
7. degenerate_detection: Tagging small sample cohorts (n < 5) as DEGENERATE and isolating them.
8. dynamic_verdict_flipping: Dynamic verdict text assembly capable of flipping based on criteria variables.
9. live_evidence_reconciliation: End-to-end reconciliation against supplied ground-truth artifacts.
"""

from decimal import Decimal
from pathlib import Path
import pytest

from tools.chain_census.t022_poolfootprint import (
    CONDITIONAL_DECIMALS,
    DEGENERATE_MIN_N,
    analyze_pool_footprint,
    classify_pool_protocol,
    deduplicate_records,
    load_metadata_pools,
    normalize_token_pair,
    validate_cash_record,
)

TOKEN_USDG = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
TOKEN_WETH = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
POOL_A = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
POOL_B = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
POOL_C = "0xcccccccccccccccccccccccccccccccccccccccc"
FACTORY_1 = "0x1111111111111111111111111111111111111111"
FACTORY_2 = "0x2222222222222222222222222222222222222222"


def test_missingmeta():
    """Verify that pools absent from metadata dictionary are gracefully handled with UNKNOWN fields."""
    cycles = [
        {
            "tx_hash": "0x101",
            "actor_id": "0xact->0xcon",
            "cycle_token": TOKEN_USDG,
            "raw_cash": 500,
            "pools": [POOL_A, POOL_B],
        }
    ]
    # Provide metadata for POOL_A only; POOL_B is completely missing
    metadata_pools = {
        POOL_A: {
            "factory": FACTORY_1,
            "venue": "uniswap_v3",
            "token0": TOKEN_USDG,
            "token1": TOKEN_WETH,
            "fee": 500,
            "fee_bps": 5.0,
        }
    }
    
    result = analyze_pool_footprint(cycles, metadata_pools, total_chain_metadata_pools=1)
    
    pools_map = {p["pool_address"]: p for p in result["unique_pools"]}
    assert POOL_A in pools_map
    assert POOL_B in pools_map
    
    # Pool B should be gracefully tagged with UNKNOWN
    entry_b = pools_map[POOL_B]
    assert entry_b["metadata_status"] == "UNKNOWN"
    assert result["cycle_categories"]["UNKNOWN_METADATA"]["count"] == 1
    assert entry_b["venue"] == "UNKNOWN"
    assert entry_b["factory"] == "UNKNOWN"
    assert entry_b["token0"] == "UNKNOWN"
    assert entry_b["token1"] == "UNKNOWN"
    assert entry_b["normalized_token_pair"] == ("UNKNOWN", "UNKNOWN")
    assert entry_b["liquidity"] == "UNKNOWN"
    assert entry_b["historic_policy"] == "UNKNOWN"
    
    # Verdict should reflect incomplete metadata
    verdicts_str = " ".join(result["dynamic_verdicts"])
    assert "VERDICT_METADATA_JOIN: INCOMPLETE" in verdicts_str
    assert "缺失元数据池数=1" in verdicts_str


def test_directionalpair_reversal():
    """Verify normalized token pair identity is order-invariant when token0/token1 are swapped."""
    # Direct function testing
    pair1 = normalize_token_pair(TOKEN_USDG, TOKEN_WETH)
    pair2 = normalize_token_pair(TOKEN_WETH, TOKEN_USDG)
    assert pair1 == pair2
    assert pair1[0] <= pair1[1]

    # Mixed case testing
    pair_lower = normalize_token_pair("0xaaa", "0xbbb")
    pair_upper = normalize_token_pair("0xBBB", "0xAAA")
    assert pair_lower == pair_upper
    assert pair_lower == ("0xaaa", "0xbbb")

    # Cycle-level verification: Pool A has (T0, T1), Pool B has (T1, T0)
    meta = {
        POOL_A: {"factory": FACTORY_1, "venue": "v3", "token0": TOKEN_USDG, "token1": TOKEN_WETH},
        POOL_B: {"factory": FACTORY_2, "venue": "v2", "token0": TOKEN_WETH, "token1": TOKEN_USDG},
    }
    cycles = [
        {
            "tx_hash": "0x201",
            "actor_id": "0xact->0xcon",
            "cycle_token": TOKEN_USDG,
            "raw_cash": 1000,
            "pools": [POOL_A, POOL_B],
        }
    ]
    res = analyze_pool_footprint(cycles, meta, total_chain_metadata_pools=2)
    # Both legs have the exact same normalized pair, crossing factories -> 2leg_samepair_crossfactory
    assert res["cycle_categories"]["2leg_samepair_crossfactory"]["count"] == 1
    assert res["meta"]["unique_unordered_pairs_count"] == 1


def test_overlappingpaths():
    """Verify multi-leg cycles group whole cycle once and label pool exposure as associated_not_causal."""
    # 3-leg cycle with raw_cash = 1000
    cycles = [
        {
            "tx_hash": "0x301",
            "actor_id": "0xact->0xcon",
            "cycle_token": TOKEN_USDG,
            "raw_cash": 1000,
            "pools": [POOL_A, POOL_B, POOL_C],
        }
    ]
    meta = {
        POOL_A: {"factory": FACTORY_1, "venue": "v3", "token0": TOKEN_USDG, "token1": TOKEN_WETH},
        POOL_B: {"factory": FACTORY_2, "venue": "v2", "token0": TOKEN_WETH, "token1": "0xtokenC"},
        POOL_C: {"factory": FACTORY_1, "venue": "v3", "token0": "0xtokenC", "token1": TOKEN_USDG},
    }
    res = analyze_pool_footprint(cycles, meta, total_chain_metadata_pools=3)
    
    # 1. Whole cycle is grouped once: total raw cash is exactly 1000, NOT 3000
    ledger = res["token_ledgers"][TOKEN_USDG]
    assert ledger["total_raw_cash"] == 1000
    
    # 2. Pool-level associated exposure: each of the 3 pools is associated with 1000
    pools_map = {p["pool_address"]: p for p in res["unique_pools"]}
    assert pools_map[POOL_A]["associated_cash_exposure_not_causal"][TOKEN_USDG] == 1000
    assert pools_map[POOL_B]["associated_cash_exposure_not_causal"][TOKEN_USDG] == 1000
    assert pools_map[POOL_C]["associated_cash_exposure_not_causal"][TOKEN_USDG] == 1000
    
    # 3. Sum of pool associated exposure is 3000 (3.0x multiplier due to 3 legs)
    ov = res["overlapping_exposure_accounting"][TOKEN_USDG]
    assert ov["cycle_total_raw_cash"] == 1000
    assert ov["sum_pool_associated_exposure"] == 3000
    assert ov["exposure_multiplier"] == "3.0000x"
    assert ov["delta_raw"] == 2000
    assert "associated_not_causal" in ov["note"]


def test_mixedassets():
    """Verify that different token denominations are kept in separate ledgers and never summed."""
    cycles = [
        {
            "tx_hash": "0x401",
            "actor_id": "0xact->0xcon",
            "cycle_token": TOKEN_USDG,
            "raw_cash": 123456,
            "pools": [POOL_A, POOL_B],
        },
        {
            "tx_hash": "0x402",
            "actor_id": "0xact->0xcon",
            "cycle_token": TOKEN_WETH,
            "raw_cash": 987654321012345,
            "pools": [POOL_A, POOL_B],
        },
    ]
    meta = {
        POOL_A: {"factory": FACTORY_1, "venue": "v3", "token0": TOKEN_USDG, "token1": TOKEN_WETH},
        POOL_B: {"factory": FACTORY_2, "venue": "v2", "token0": TOKEN_USDG, "token1": TOKEN_WETH},
    }
    res = analyze_pool_footprint(cycles, meta, total_chain_metadata_pools=2)
    
    # Distinct token ledgers
    ledgers = res["token_ledgers"]
    assert set(ledgers.keys()) == {TOKEN_USDG, TOKEN_WETH}
    
    # Independent integer accounting
    assert ledgers[TOKEN_USDG]["total_raw_cash"] == 123456
    assert ledgers[TOKEN_WETH]["total_raw_cash"] == 987654321012345
    
    # Conditional decimal conversion
    assert ledgers[TOKEN_USDG]["conditional_units"] == "0.123456"
    assert ledgers[TOKEN_WETH]["conditional_units"] == "0.000987654321012345"


def test_deduphash():
    """Verify deduplication by transaction hash preserving input order and reporting duplicate count."""
    cycles = [
        {"tx_hash": "0xdup1", "actor_id": "a", "cycle_token": TOKEN_USDG, "raw_cash": 100, "pools": [POOL_A, POOL_B]},
        {"tx_hash": "0xdup2", "actor_id": "b", "cycle_token": TOKEN_USDG, "raw_cash": 200, "pools": [POOL_A, POOL_B]},
        {"tx_hash": "0xdup1", "actor_id": "a", "cycle_token": TOKEN_USDG, "raw_cash": 100, "pools": [POOL_A, POOL_B]},
        {"tx_hash": "0xDUP1", "actor_id": "a", "cycle_token": TOKEN_USDG, "raw_cash": 100, "pools": [POOL_A, POOL_B]},
    ]
    deduped, dup_count = deduplicate_records(cycles)
    assert len(deduped) == 2
    assert dup_count == 2
    assert deduped[0]["tx_hash"] == "0xdup1"
    assert deduped[1]["tx_hash"] == "0xdup2"


def test_boolrawcash():
    """Verify strict type validation rejecting booleans, floats, strings, negative, and zero values."""
    base_valid = {
        "tx_hash": "0x501",
        "actor_id": "0xact->0xcon",
        "cycle_token": TOKEN_USDG,
        "raw_cash": 1000,
        "pools": [POOL_A, POOL_B],
    }
    assert validate_cash_record(base_valid).is_valid is True

    # Python bool is a subclass of int: isinstance(True, int) == True
    # validate_cash_record must reject booleans!
    rec_bool_true = {**base_valid, "raw_cash": True}
    res_bool_true = validate_cash_record(rec_bool_true)
    assert res_bool_true.is_valid is False
    assert res_bool_true.rejection_reason == "INVALID_OR_NON_INTEGER_RAW_CASH"

    rec_bool_false = {**base_valid, "raw_cash": False}
    res_bool_false = validate_cash_record(rec_bool_false)
    assert res_bool_false.is_valid is False
    assert res_bool_false.rejection_reason == "INVALID_OR_NON_INTEGER_RAW_CASH"

    # Float
    rec_float = {**base_valid, "raw_cash": 1000.5}
    assert validate_cash_record(rec_float).is_valid is False

    # String
    rec_str = {**base_valid, "raw_cash": "1000"}
    assert validate_cash_record(rec_str).is_valid is False

    # Zero
    rec_zero = {**base_valid, "raw_cash": 0}
    assert validate_cash_record(rec_zero).is_valid is False

    # Negative
    rec_neg = {**base_valid, "raw_cash": -500}
    assert validate_cash_record(rec_neg).is_valid is False


def test_degenerate_detection():
    """Verify cohorts with sample size n < DEGENERATE_MIN_N are tagged DEGENERATE and isolated."""
    # 3 cycles for TOKEN_USDG (n=3 < 5)
    cycles = [
        {"tx_hash": f"0x60{i}", "actor_id": "a", "cycle_token": TOKEN_USDG, "raw_cash": 100, "pools": [POOL_A, POOL_B]}
        for i in range(3)
    ]
    meta = {
        POOL_A: {"factory": FACTORY_1, "venue": "v3", "token0": TOKEN_USDG, "token1": TOKEN_WETH},
        POOL_B: {"factory": FACTORY_2, "venue": "v2", "token0": TOKEN_USDG, "token1": TOKEN_WETH},
    }
    res = analyze_pool_footprint(cycles, meta, total_chain_metadata_pools=2)
    
    ledger = res["token_ledgers"][TOKEN_USDG]
    assert ledger["sample_n"] == 3
    assert ledger["is_degenerate"] is True
    
    tok_deg = [d for d in res["degenerate_cohorts"] if d.get("cohort_type") == "token_ledger"]
    assert len(tok_deg) == 1
    assert tok_deg[0]["cohort_name"] == TOKEN_USDG
    assert "Sample size n=3 < 5" in tok_deg[0]["reason"]
    
    verdicts_str = " ".join(result for result in res["dynamic_verdicts"])
    assert "VERDICT_DEGENERATE_DETECTION: TAGGED" in verdicts_str


def test_dynamic_verdict_flipping():
    """Verify verdict strings flip between PASS and FAIL based on actual data without static templates."""
    meta = {
        POOL_A: {"factory": FACTORY_1, "venue": "v3", "token0": TOKEN_USDG, "token1": TOKEN_WETH},
        POOL_B: {"factory": FACTORY_2, "venue": "v2", "token0": TOKEN_USDG, "token1": TOKEN_WETH},
    }
    # Case 1: Sample size is 2 != 146 -> should flip to FAIL with delta = -144
    cycles_fail = [
        {"tx_hash": f"0x70{i}", "actor_id": "a", "cycle_token": TOKEN_USDG, "raw_cash": 100, "pools": [POOL_A, POOL_B]}
        for i in range(2)
    ]
    res_fail = analyze_pool_footprint(cycles_fail, meta, total_chain_metadata_pools=2)
    v_fail = [v for v in res_fail["dynamic_verdicts"] if "VERDICT_SAMPLE_RECONCILE" in v][0]
    assert "FAIL" in v_fail
    assert "实测有效闭环记录数=2" in v_fail
    assert "差值=-144" in v_fail

    # Case 2: Injected 146 valid cycles -> should flip to PASS with delta = 0
    cycles_pass = [
        {"tx_hash": f"0xpass_{i}", "actor_id": "a", "cycle_token": TOKEN_USDG, "raw_cash": 100, "pools": [POOL_A, POOL_B]}
        for i in range(146)
    ]
    res_pass = analyze_pool_footprint(cycles_pass, meta, total_chain_metadata_pools=2)
    v_pass = [v for v in res_pass["dynamic_verdicts"] if "VERDICT_SAMPLE_RECONCILE" in v][0]
    assert "PASS" in v_pass
    assert "实测有效闭环记录数=146" in v_pass
    assert "差值=0" in v_pass


def test_live_evidence_reconciliation():
    """Verify end-to-end reconciliation against live evidence artifacts."""
    sprays_path = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006e_primary/actual_spray_accounting.json")
    assetpaths_path = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T019_assetpaths_primary.json")
    metadata_path = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T002-capture/formal-inputs.jsonl")
    
    if not (sprays_path.exists() and assetpaths_path.exists() and metadata_path.exists()):
        pytest.skip("Live evidence artifacts not accessible in this environment")

    # Load live files
    import json
    with open(sprays_path, "r", encoding="utf-8") as f:
        sprays_data = json.load(f)
    cycles = sprays_data.get("strict_plain_cash_subset", [])
    
    metadata_pools, total_meta_pools = load_metadata_pools(metadata_path, 3)
    
    res = analyze_pool_footprint(cycles, metadata_pools, total_meta_pools)
    
    # 1. Total cycles
    assert res["meta"]["sample_n"] == 146
    assert res["meta"]["duplicate_tx_count"] == 0
    assert res["meta"]["invalid_cycles_count"] == 0
    
    # 2. Pool count and pair count
    assert res["meta"]["unique_pools_count"] == 55
    assert res["meta"]["unique_unordered_pairs_count"] == 23
    assert res["meta"]["total_chain_metadata_pools"] == 3023
    
    # 3. Categorization partition
    assert res["cycle_categories"]["2leg_samepair_crossfactory"]["count"] == 107
    assert res["cycle_categories"]["2leg_samepair_samefactory"]["count"] == 1
    assert res["cycle_categories"]["multileg_differingtokens"]["count"] == 38
    assert (107 + 1 + 38) == 146
    
    # 4. Token raw cash reconciliation against T019
    with open(assetpaths_path, "r", encoding="utf-8") as f:
        t019_data = json.load(f)
    
    t019_raw = t019_data["raw_cash_by_token"]
    assert res["token_ledgers"][TOKEN_USDG]["total_raw_cash"] == t019_raw[TOKEN_USDG]
    assert res["token_ledgers"][TOKEN_WETH]["total_raw_cash"] == t019_raw[TOKEN_WETH]
    assert res["token_ledgers"][TOKEN_USDG]["total_raw_cash"] == 4014533
    assert res["token_ledgers"][TOKEN_WETH]["total_raw_cash"] == 116310412169117
    
    # 5. Overlapping exposure check
    usdg_ov = res["overlapping_exposure_accounting"][TOKEN_USDG]
    assert usdg_ov["sum_pool_associated_exposure"] > usdg_ov["cycle_total_raw_cash"]
    weth_ov = res["overlapping_exposure_accounting"][TOKEN_WETH]
    assert weth_ov["sum_pool_associated_exposure"] > weth_ov["cycle_total_raw_cash"]
