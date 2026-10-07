"""Unit tests for T009c Newpool Liquidity vs FirstSwap Timing Analysis.

Requirements verified:
1. Negative / zero / positive delta decoding:
   - ModifyLiquidity delta < 0 (removal) and V3 Burn not classified as positive add.
   - ModifyLiquidity delta == 0 MUST NOT be classified as add.
   - V3 Mint and ModifyLiquidity delta > 0 correctly classified as positive add.
2. Sign & bounds assertions:
   - int256 / int128 / int24 signed parsing and uint128 assertion.
3. Same block event order:
   - Strict ordering by (blockNumber, transactionIndex, logIndex).
   - Liquidity before swap in same tx, liquidity before swap across txs in same block.
4. Unknown signature:
   - Logs with unsupported/unknown topics ignored safely without crashing.
5. Unavailable logs / missing coverage:
   - Incomplete window or gaps flagged as MISSING_COVERAGE_UNKNOWN.
6. Multiple liquidity events:
   - First positive liquidity accurately identified when multiple additions exist.
7. Retain fixtures:
   - External fixtures created via tempfile.mkdtemp under TMPDIR and retained (NO deletion/cleanup).
8. Dynamic verdict assembly and degeneracy detection:
   - Small sample cohorts flagged DEGENERATE and excluded.
   - Verdict flips dynamically with data variations.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, List

import pytest

from tools.chain_census.t009_newpool_liquidity import (
    MIN_STATISTICAL_SAMPLE_SIZE,
    TOPIC_V3_BURN,
    TOPIC_V3_MINT,
    TOPIC_V3_SWAP,
    TOPIC_V4_MODIFY_LIQUIDITY,
    TOPIC_V4_SWAP,
    DecodedLiquidityEvent,
    DecodedSwapEvent,
    PoolAnalysisRecord,
    aggregate_and_evaluate,
    analyze_single_pool,
    decode_liquidity_log,
    decode_swap_log,
    decode_v3_burn_log,
    decode_v3_mint_log,
    decode_v4_modify_liquidity_log,
    log_sort_key,
    parse_int_safe,
    run_census,
    to_signed_int24,
    to_signed_int128,
    to_signed_int256,
)


# ---------------------------------------------------------------------------
# Fixture Management (Retained under external TMPDIR, NO CLEANUP)
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session")
def retained_fixture_dir() -> Path:
    """Create external directory under TMPDIR and deliberately NEVER delete it."""
    base_tmp = os.environ.get("TMPDIR", "/tmp")
    fixture_dir = tempfile.mkdtemp(prefix="t009c_retained_fixture_", dir=base_tmp)
    p = Path(fixture_dir)
    print(f"\n[RETAINED FIXTURE DIR]: {p} (will not be deleted)")
    return p


# ---------------------------------------------------------------------------
# ABI & Numeric Bound Tests
# ---------------------------------------------------------------------------

def test_signed_int256_conversion():
    # Positive
    assert to_signed_int256(0) == 0
    assert to_signed_int256(100) == 100
    assert to_signed_int256((1 << 255) - 1) == (1 << 255) - 1
    # Negative
    assert to_signed_int256(1 << 255) == -(1 << 255)
    assert to_signed_int256((1 << 256) - 1) == -1
    assert to_signed_int256((1 << 256) - 50) == -50


def test_signed_int24_conversion():
    assert to_signed_int24(0) == 0
    assert to_signed_int24(887272) == 887272
    # 24-bit negative: -887272 in two's complement
    neg_tick_24 = (1 << 24) - 887272
    assert to_signed_int24(neg_tick_24) == -887272
    # 256-bit sign-extended word
    neg_word = (1 << 256) - 887272
    assert to_signed_int24(neg_word) == -887272


def test_signed_int128_conversion():
    assert to_signed_int128(0) == 0
    assert to_signed_int128(123456) == 123456
    assert to_signed_int128((1 << 128) - 1) == -1


# ---------------------------------------------------------------------------
# Task 1: Decoding Negative, Zero, Positive Delta Tests
# ---------------------------------------------------------------------------

def test_v4_modify_liquidity_positive_delta():
    # Liquidity delta = +5000000
    delta_int = 5000000
    delta_hex = f"{delta_int:064x}"
    tick_l_hex = f"{100:064x}"
    tick_u_hex = f"{200:064x}"
    salt_hex = f"{1:064x}"
    data_hex = "0x" + tick_l_hex + tick_u_hex + delta_hex + salt_hex

    log = {
        "topics": [
            TOPIC_V4_MODIFY_LIQUIDITY,
            "0x" + "a" * 64,  # poolId
            "0x0000000000000000000000001111111111111111111111111111111111111111",  # sender
        ],
        "data": data_hex,
        "blockNumber": 100,
        "transactionIndex": 2,
        "logIndex": 5,
        "transactionHash": "0xtx1",
    }
    dec = decode_v4_modify_liquidity_log(log)
    assert dec is not None
    assert dec.event_type == "v4_modify_liquidity"
    assert dec.liquidity_delta == 5000000
    assert dec.amount == 5000000
    assert dec.tick_lower == 100
    assert dec.tick_upper == 200
    assert dec.raw_sender == "0x1111111111111111111111111111111111111111"


def test_v4_modify_liquidity_zero_delta():
    # Liquidity delta = 0
    delta_hex = f"{0:064x}"
    data_hex = "0x" + f"{100:064x}" + f"{200:064x}" + delta_hex + f"{1:064x}"
    log = {
        "topics": [
            TOPIC_V4_MODIFY_LIQUIDITY,
            "0x" + "a" * 64,
        ],
        "data": data_hex,
        "blockNumber": 100,
        "transactionIndex": 2,
        "logIndex": 6,
        "transactionHash": "0xtx1",
    }
    dec = decode_v4_modify_liquidity_log(log)
    assert dec is not None
    assert dec.liquidity_delta == 0
    assert dec.amount == 0

    # Test analyze_single_pool does NOT classify zero delta as positive add
    obs = {
        "pool_key": "0xpool_zero",
        "creation_block": 100,
        "creation_transaction_hash": "0xtx_create",
        "status": "COMPLETE",
        "from_block": 100,
        "to_block": 132,
        "gaps": 0,
        "logs": [log],
    }
    res = analyze_single_pool(obs)
    assert res.has_positive_liquidity is False
    assert res.zero_delta_count == 1
    assert res.positive_delta_count == 0
    assert res.classification_first_liquidity == "NO_OBSERVED_POSITIVE_LIQUIDITY"


def test_v4_modify_liquidity_negative_delta():
    # Liquidity delta = -5000000
    delta_raw = (1 << 256) - 5000000
    delta_hex = f"{delta_raw:064x}"
    data_hex = "0x" + f"{100:064x}" + f"{200:064x}" + delta_hex + f"{1:064x}"
    log = {
        "topics": [
            TOPIC_V4_MODIFY_LIQUIDITY,
            "0x" + "a" * 64,
        ],
        "data": data_hex,
        "blockNumber": 100,
        "transactionIndex": 2,
        "logIndex": 7,
        "transactionHash": "0xtx1",
    }
    dec = decode_v4_modify_liquidity_log(log)
    assert dec is not None
    assert dec.liquidity_delta == -5000000
    assert dec.amount == 5000000

    obs = {
        "pool_key": "0xpool_neg",
        "creation_block": 100,
        "creation_transaction_hash": "0xtx_create",
        "status": "COMPLETE",
        "from_block": 100,
        "to_block": 132,
        "gaps": 0,
        "logs": [log],
    }
    res = analyze_single_pool(obs)
    assert res.has_positive_liquidity is False
    assert res.negative_delta_count == 1
    assert res.positive_delta_count == 0
    assert res.classification_first_liquidity == "NO_OBSERVED_POSITIVE_LIQUIDITY"


def test_v3_mint_and_burn_decoding():
    # V3 Mint: data = sender (32b), amount (32b), amount0 (32b), amount1 (32b)
    mint_data = (
        "0x"
        + "0000000000000000000000002222222222222222222222222222222222222222"
        + f"{999999:064x}"
        + f"{1000:064x}"
        + f"{2000:064x}"
    )
    mint_log = {
        "topics": [
            TOPIC_V3_MINT,
            "0x0000000000000000000000003333333333333333333333333333333333333333",  # owner
            f"{10:064x}",  # tickLower
            f"{50:064x}",  # tickUpper
        ],
        "data": mint_data,
        "blockNumber": 200,
        "transactionIndex": 1,
        "logIndex": 3,
        "transactionHash": "0xtx_mint",
        "address": "0xpoolv3",
    }
    m_dec = decode_v3_mint_log(mint_log)
    assert m_dec is not None
    assert m_dec.event_type == "v3_mint"
    assert m_dec.liquidity_delta == 999999
    assert m_dec.amount == 999999
    assert m_dec.tick_lower == 10
    assert m_dec.tick_upper == 50
    assert m_dec.raw_sender == "0x2222222222222222222222222222222222222222"
    assert m_dec.raw_owner == "0x3333333333333333333333333333333333333333"

    # V3 Burn: data = amount (32b), amount0 (32b), amount1 (32b)
    burn_data = "0x" + f"{500000:064x}" + f"{500:064x}" + f"{1000:064x}"
    burn_log = {
        "topics": [
            TOPIC_V3_BURN,
            "0x0000000000000000000000003333333333333333333333333333333333333333",
            f"{10:064x}",
            f"{50:064x}",
        ],
        "data": burn_data,
        "blockNumber": 201,
        "transactionIndex": 1,
        "logIndex": 2,
        "transactionHash": "0xtx_burn",
        "address": "0xpoolv3",
    }
    b_dec = decode_v3_burn_log(burn_log)
    assert b_dec is not None
    assert b_dec.event_type == "v3_burn"
    assert b_dec.liquidity_delta == -500000  # Burn delta is negative
    assert b_dec.amount == 500000


# ---------------------------------------------------------------------------
# Task 2 & 3: Same Block Event Order & Ages
# ---------------------------------------------------------------------------

def test_same_block_event_ordering_same_tx():
    # Creation block 500, tx 0xcreate
    # In same tx: Mint at logIndex 2, Swap at logIndex 3
    mint_log = {
        "topics": [
            TOPIC_V3_MINT,
            "0x0000000000000000000000003333333333333333333333333333333333333333",
            f"{10:064x}",
            f"{50:064x}",
        ],
        "data": "0x" + "00"*32 + f"{100000:064x}" + f"{1:064x}" + f"{1:064x}",
        "blockNumber": "0x1f4",  # 500
        "transactionIndex": 1,
        "logIndex": 2,
        "transactionHash": "0xcreate",
        "address": "0xpool1",
    }
    swap_log = {
        "topics": [
            TOPIC_V3_SWAP,
            "0x0000000000000000000000004444444444444444444444444444444444444444",
        ],
        "data": "0x" + "00"*32,
        "blockNumber": "0x1f4",  # 500
        "transactionIndex": 1,
        "logIndex": 3,
        "transactionHash": "0xcreate",
        "address": "0xpool1",
    }
    obs = {
        "pool_key": "0xpool1",
        "creation_block": 500,
        "creation_transaction_hash": "0xcreate",
        "status": "COMPLETE",
        "from_block": 500,
        "to_block": 532,
        "gaps": 0,
        "logs": [swap_log, mint_log],  # Intentionally reversed in input
    }
    res = analyze_single_pool(obs)
    assert res.classification_first_liquidity == "SAME_CREATION_TX"
    assert res.liquidity_vs_swap_order == "SAME_TX_LIQUIDITY_BEFORE_SWAP"
    assert res.age_from_creation_to_first_swap == 0
    assert res.age_from_creation_to_first_liquidity == 0
    assert res.age_from_first_liquidity_to_first_swap == 0


def test_same_block_different_tx_order():
    # Creation block 500, tx 0xcreate
    # Liquidity in tx 0xliq (txIndex 1)
    # Swap in tx 0xswap (txIndex 2)
    mint_log = {
        "topics": [
            TOPIC_V3_MINT,
            "0x0000000000000000000000003333333333333333333333333333333333333333",
            f"{10:064x}",
            f"{50:064x}",
        ],
        "data": "0x" + "00"*32 + f"{100000:064x}" + f"{1:064x}" + f"{1:064x}",
        "blockNumber": 500,
        "transactionIndex": 1,
        "logIndex": 1,
        "transactionHash": "0xliq",
        "address": "0xpool2",
    }
    swap_log = {
        "topics": [
            TOPIC_V3_SWAP,
            "0x0000000000000000000000004444444444444444444444444444444444444444",
        ],
        "data": "0x" + "00"*32,
        "blockNumber": 500,
        "transactionIndex": 2,
        "logIndex": 1,
        "transactionHash": "0xswap",
        "address": "0xpool2",
    }
    obs = {
        "pool_key": "0xpool2",
        "creation_block": 500,
        "creation_transaction_hash": "0xcreate",
        "status": "COMPLETE",
        "from_block": 500,
        "to_block": 532,
        "gaps": 0,
        "logs": [swap_log, mint_log],
    }
    res = analyze_single_pool(obs)
    assert res.classification_first_liquidity == "SAME_CREATION_BLOCK_LATER_TX"
    assert res.liquidity_vs_swap_order == "LIQUIDITY_BEFORE_SWAP"
    assert res.age_from_creation_to_first_swap == 0
    assert res.age_from_creation_to_first_liquidity == 0
    assert res.age_from_first_liquidity_to_first_swap == 0


def test_later_block_liquidity_and_swap():
    # Creation block 1000
    # Liquidity at block 1010
    # Swap at block 1015
    mint_log = {
        "topics": [
            TOPIC_V3_MINT,
            "0x0000000000000000000000003333333333333333333333333333333333333333",
            f"{10:064x}",
            f"{50:064x}",
        ],
        "data": "0x" + "00"*32 + f"{100000:064x}" + f"{1:064x}" + f"{1:064x}",
        "blockNumber": 1010,
        "transactionIndex": 1,
        "logIndex": 1,
        "transactionHash": "0xliq",
        "address": "0xpool3",
    }
    swap_log = {
        "topics": [
            TOPIC_V3_SWAP,
            "0x0000000000000000000000004444444444444444444444444444444444444444",
        ],
        "data": "0x" + "00"*32,
        "blockNumber": 1015,
        "transactionIndex": 1,
        "logIndex": 1,
        "transactionHash": "0xswap",
        "address": "0xpool3",
    }
    obs = {
        "pool_key": "0xpool3",
        "creation_block": 1000,
        "creation_transaction_hash": "0xcreate",
        "status": "COMPLETE",
        "from_block": 1000,
        "to_block": 1032,
        "gaps": 0,
        "logs": [mint_log, swap_log],
    }
    res = analyze_single_pool(obs)
    assert res.classification_first_liquidity == "LATER_BLOCK_TX"
    assert res.age_from_creation_to_first_liquidity == 10
    assert res.age_from_creation_to_first_swap == 15
    assert res.age_from_first_liquidity_to_first_swap == 5


# ---------------------------------------------------------------------------
# Task 4: Unknown Signatures, Unavailable Logs, Multiple Liquidity
# ---------------------------------------------------------------------------

def test_unknown_signature_handling():
    # Unknown topic0 should not fail or be counted as liquidity/swap
    unknown_log = {
        "topics": ["0x9999999999999999999999999999999999999999999999999999999999999999"],
        "data": "0x1234",
        "blockNumber": 100,
        "transactionIndex": 0,
        "logIndex": 0,
    }
    assert decode_liquidity_log(unknown_log) is None
    assert decode_swap_log(unknown_log) is None

    obs = {
        "pool_key": "0xpool_unk",
        "creation_block": 100,
        "creation_transaction_hash": "0xcreate",
        "status": "COMPLETE",
        "from_block": 100,
        "to_block": 132,
        "gaps": 0,
        "logs": [unknown_log],
    }
    res = analyze_single_pool(obs)
    assert res.total_liquidity_events == 0
    assert res.total_swap_events == 0
    assert res.has_positive_liquidity is False
    assert res.has_swap is False
    assert res.classification_first_liquidity == "NO_OBSERVED_POSITIVE_LIQUIDITY"


def test_missing_coverage_flagging():
    # Gaps > 0 or status != COMPLETE
    obs_gap = {
        "pool_key": "0xpool_gap",
        "creation_block": 100,
        "creation_transaction_hash": "0xcreate",
        "status": "PARTIAL",
        "from_block": 100,
        "to_block": 132,
        "gaps": 2,
        "logs": [],
    }
    res = analyze_single_pool(obs_gap)
    assert res.coverage_status == "MISSING_COVERAGE_UNKNOWN"
    assert res.classification_first_liquidity == "UNKNOWN"


def test_multiple_liquidity_events_first_identified():
    # Two positive additions at block 100 logIndex 1 and logIndex 5
    log1 = {
        "topics": [
            TOPIC_V3_MINT,
            "0x0000000000000000000000003333333333333333333333333333333333333333",
            f"{10:064x}",
            f"{50:064x}",
        ],
        "data": "0x" + "00"*32 + f"{100:064x}" + f"{1:064x}" + f"{1:064x}",
        "blockNumber": 100,
        "transactionIndex": 0,
        "logIndex": 1,
        "transactionHash": "0xtx1",
        "address": "0xpool_multi",
    }
    log2 = {
        "topics": [
            TOPIC_V3_MINT,
            "0x0000000000000000000000003333333333333333333333333333333333333333",
            f"{10:064x}",
            f"{50:064x}",
        ],
        "data": "0x" + "00"*32 + f"{200:064x}" + f"{1:064x}" + f"{1:064x}",
        "blockNumber": 100,
        "transactionIndex": 0,
        "logIndex": 5,
        "transactionHash": "0xtx1",
        "address": "0xpool_multi",
    }
    obs = {
        "pool_key": "0xpool_multi",
        "creation_block": 100,
        "creation_transaction_hash": "0xtx1",
        "status": "COMPLETE",
        "from_block": 100,
        "to_block": 132,
        "gaps": 0,
        "logs": [log2, log1],  # Reverse order
    }
    res = analyze_single_pool(obs)
    assert res.total_liquidity_events == 2
    assert res.positive_delta_count == 2
    assert res.first_positive_liquidity_event["amount"] == 100
    assert res.first_positive_liquidity_event["log_index"] == 1


# ---------------------------------------------------------------------------
# Task 4 & 5: Aggregation, Degeneracy, Dynamic Verdict & Retained Fixture
# ---------------------------------------------------------------------------

def test_dynamic_verdict_and_degeneracy(retained_fixture_dir: Path):
    # Case A: Synthetic dataset where all swap pools have same_tx liquidity (diff == 0)
    records_same_tx: List[PoolAnalysisRecord] = []
    for i in range(10):
        # 10 pools with swap, all same_tx
        records_same_tx.append(
            PoolAnalysisRecord(
                pool_key=f"0xpool_{i}",
                creation_block=1000 + i * 100,
                creation_tx_hash=f"0xtx_{i}",
                status="COMPLETE",
                coverage_status="COVERAGE_COMPLETE",
                has_positive_liquidity=True,
                first_positive_liquidity_event={"amount": 1000},
                first_liquidity_block=1000 + i * 100,
                first_liquidity_tx_hash=f"0xtx_{i}",
                classification_first_liquidity="SAME_CREATION_TX",
                total_liquidity_events=1,
                positive_delta_count=1,
                zero_delta_count=0,
                negative_delta_count=0,
                has_swap=True,
                first_swap_event={"log_index": 5},
                first_swap_block=1000 + i * 100 + 4,  # swap 4 blocks later
                first_swap_tx_hash=f"0xswap_{i}",
                total_swap_events=1,
                age_from_creation_to_first_swap=4,
                age_from_creation_to_first_liquidity=0,
                age_from_first_liquidity_to_first_swap=4,
                liquidity_vs_swap_order="LIQUIDITY_BEFORE_SWAP",
            )
        )
    # Add 2 later block liquidity pools without swap (n=2 < 5 => DEGENERATE)
    for i in range(2):
        records_same_tx.append(
            PoolAnalysisRecord(
                pool_key=f"0xpool_later_{i}",
                creation_block=2000 + i * 100,
                creation_tx_hash=f"0xtx_l_{i}",
                status="COMPLETE",
                coverage_status="COVERAGE_COMPLETE",
                has_positive_liquidity=True,
                first_positive_liquidity_event={"amount": 1000},
                first_liquidity_block=2020 + i * 100,
                first_liquidity_tx_hash=f"0xtx_liq_{i}",
                classification_first_liquidity="LATER_BLOCK_TX",
                total_liquidity_events=1,
                positive_delta_count=1,
                zero_delta_count=0,
                negative_delta_count=0,
                has_swap=False,
                first_swap_event=None,
                first_swap_block=None,
                first_swap_tx_hash=None,
                total_swap_events=0,
                age_from_creation_to_first_swap=None,
                age_from_creation_to_first_liquidity=20,
                age_from_first_liquidity_to_first_swap=None,
                liquidity_vs_swap_order="NO_SWAP_OBSERVED",
            )
        )

    res_same = aggregate_and_evaluate(records_same_tx)
    assert res_same["verdict"]["status"] == "NEGATIVE_HYPOTHESIS_CONFIRMED"
    assert res_same["timing_statistics"]["difference_zero_count"] == 10
    assert res_same["timing_statistics"]["difference_nonzero_count"] == 0
    assert any(d["code"] == "DEGENERATE_LATER_LIQUIDITY_COHORT_SMALL" for d in res_same["degeneracy_flags"])

    # Case B: Dynamic flip - when data has divergence (swap depends on later liquidity)
    records_diverged: List[PoolAnalysisRecord] = []
    for i in range(10):
        records_diverged.append(
            PoolAnalysisRecord(
                pool_key=f"0xpool_div_{i}",
                creation_block=1000 + i * 100,
                creation_tx_hash=f"0xtx_div_{i}",
                status="COMPLETE",
                coverage_status="COVERAGE_COMPLETE",
                has_positive_liquidity=True,
                first_positive_liquidity_event={"amount": 1000},
                first_liquidity_block=1010 + i * 100,  # 10 blocks later
                first_liquidity_tx_hash=f"0xtx_liq_{i}",
                classification_first_liquidity="LATER_BLOCK_TX",
                total_liquidity_events=1,
                positive_delta_count=1,
                zero_delta_count=0,
                negative_delta_count=0,
                has_swap=True,
                first_swap_event={"log_index": 5},
                first_swap_block=1012 + i * 100,  # swap 2 blocks after liquidity
                first_swap_tx_hash=f"0xswap_{i}",
                total_swap_events=1,
                age_from_creation_to_first_swap=12,
                age_from_creation_to_first_liquidity=10,
                age_from_first_liquidity_to_first_swap=2,
                liquidity_vs_swap_order="LIQUIDITY_BEFORE_SWAP",
            )
        )
    res_div = aggregate_and_evaluate(records_diverged)
    assert res_div["verdict"]["status"] == "DIVERGENCE_OBSERVED"
    assert res_div["timing_statistics"]["difference_nonzero_count"] == 10

    # Write retained fixture file
    fixture_file = retained_fixture_dir / "synthetic_fixture.json"
    fixture_file.write_text(json.dumps(res_same, indent=2))
    assert fixture_file.exists()
    print(f"\n[RETAINED FIXTURE WRITTEN]: {fixture_file}")


def test_full_pipeline_on_real_data(retained_fixture_dir: Path):
    """Run pipeline against actual T006 observations and verify external JSON output."""
    real_obs_path = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006_newpool_observations.jsonl")
    if not real_obs_path.exists():
        pytest.skip(f"Real observations file not present at {real_obs_path}")

    # Output to retained fixture dir
    out_json = retained_fixture_dir / "t009c_test_report.json"
    report = run_census(real_obs_path, out_json)

    assert out_json.exists()
    assert report["sample_counts"]["total_pools"] == 37
    assert report["sample_counts"]["coverage_complete_pools"] == 37
    assert report["sample_counts"]["missing_coverage_pools"] == 0
    assert report["sample_counts"]["pools_with_swap"] == 18
    assert report["sample_counts"]["pools_without_swap"] == 19

    # All 18 swap pools had first positive liquidity in the same creation tx
    assert report["first_liquidity_classification"]["SAME_CREATION_TX"] == 35
    assert report["first_liquidity_classification"]["LATER_BLOCK_TX"] == 2
    assert report["timing_statistics"]["difference_zero_count"] == 18
    assert report["timing_statistics"]["difference_nonzero_count"] == 0

    # Verdict
    assert report["verdict"]["status"] == "NEGATIVE_HYPOTHESIS_CONFIRMED"
    assert report["verdict"]["swap_pools_same_tx_liquidity_fraction"] == 1.0
