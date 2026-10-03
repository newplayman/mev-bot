#!/usr/bin/env python3
"""
Unit tests for BSC Block Census Deepdive Analysis (tools/bsc_census_deepdive.py).
Fully offline mock tests covering:
1. Explicit bribe identification: hit vs miss (index i+1/i+2, address match, value check).
2. Venue classification and path assembly (V2, UniswapV3, PancakeV3, V4, Infinity_CL).
3. V4 / Infinity CL poolId coverage calculation.
4. Non-closed-loop positive gain identification & third-party payer detection.
5. DEGENERATE status flagging on small samples (n < 30).
6. End-to-end run_deepdive on synthetic mock census directory.
"""

import gzip
import json
from pathlib import Path
from typing import Any, Dict, List

import pytest

from tools.bsc_block_census import (
    ADDR_USDC,
    ADDR_USDT,
    ADDR_WBNB,
    TOPIC_DEPOSIT,
    TOPIC_TRANSFER,
    TOPIC_WITHDRAWAL,
    write_raw_blocks_gz,
)
from tools.bsc_census_deepdive import (
    analyze_q1_explicit_bribes,
    analyze_q2_venues_and_paths,
    analyze_q3_non_closed_loop_profiles,
    compute_quantiles_with_degenerate,
    extract_swap_venue,
    get_block_candidate_builder_set,
    inspect_explicit_bribes_for_arb,
    run_deepdive,
)
from tools.bsc_event_topics import get_event_topic


def _pad_addr(addr: str) -> str:
    raw = addr.lower().replace("0x", "")
    return "0x" + raw.rjust(64, "0")


def _encode_uint256(val: int) -> str:
    return hex(val)[2:].rjust(64, "0")


def _make_transfer_log(
    token: str, from_addr: str, to_addr: str, amount: int
) -> Dict[str, Any]:
    return {
        "address": token.lower(),
        "topics": [
            TOPIC_TRANSFER,
            _pad_addr(from_addr),
            _pad_addr(to_addr),
        ],
        "data": "0x" + _encode_uint256(amount),
        "logIndex": "0x1",
        "transactionIndex": "0x0",
    }


def _make_v2_swap_log(pool: str, sender: str, to: str) -> Dict[str, Any]:
    t0 = get_event_topic("PancakeV2_Swap")
    return {
        "address": pool.lower(),
        "topics": [
            t0,
            _pad_addr(sender),
            _pad_addr(to),
        ],
        "data": "0x" + ("0" * 64 * 4),
        "logIndex": "0x0",
        "transactionIndex": "0x0",
    }


def _make_v4_swap_log(pool_manager: str, pool_id: str, sender: str) -> Dict[str, Any]:
    t0 = get_event_topic("PancakeV4_Swap")
    clean_id = pool_id.lower() if pool_id.startswith("0x") else "0x" + pool_id.lower()
    return {
        "address": pool_manager.lower(),
        "topics": [
            t0,
            clean_id,
            _pad_addr(sender),
        ],
        "data": "0x" + ("0" * 64 * 6),
        "logIndex": "0x0",
        "transactionIndex": "0x0",
    }


def _make_infinity_cl_swap_log(pool_manager: str, pool_id: str, sender: str) -> Dict[str, Any]:
    t0 = get_event_topic("PancakeInfinity_CL_Swap")
    clean_id = pool_id.lower() if pool_id.startswith("0x") else "0x" + pool_id.lower()
    return {
        "address": pool_manager.lower(),
        "topics": [
            t0,
            clean_id,
            _pad_addr(sender),
        ],
        "data": "0x" + ("0" * 64 * 7),
        "logIndex": "0x0",
        "transactionIndex": "0x0",
    }


def test_degenerate_flagging():
    """Verifies that sample sizes n < 30 are flagged as DEGENERATE."""
    # Empty
    empty_res = compute_quantiles_with_degenerate([], min_samples=30)
    assert empty_res["status"] == "DEGENERATE"
    assert empty_res["count"] == 0

    # Small sample n=5
    small_data = [1.0, 2.0, 3.0, 4.0, 5.0]
    small_res = compute_quantiles_with_degenerate(small_data, min_samples=30)
    assert small_res["status"] == "DEGENERATE"
    assert small_res["count"] == 5
    assert "样本量 n=5 < 30" in small_res["degenerate_reason"]
    # Quantiles should still be computed accurately
    assert small_res["p50"] == 3.0
    assert small_res["max"] == 5.0

    # Sufficient sample n=35 >= 30
    suff_data = [float(i) for i in range(1, 36)]
    suff_res = compute_quantiles_with_degenerate(suff_data, min_samples=30)
    assert suff_res["status"] == "OK"
    assert suff_res["count"] == 35


def test_venue_extraction_and_paths():
    """Verifies venue classification across all supported Swap topics."""
    # V2
    log_v2 = {"topics": [get_event_topic("PancakeV2_Swap")]}
    assert extract_swap_venue(log_v2) == "V2"

    # UniswapV3
    log_univ3 = {"topics": [get_event_topic("UniswapV3_Swap")]}
    assert extract_swap_venue(log_univ3) == "UniswapV3"

    # PancakeV3
    log_pv3 = {"topics": [get_event_topic("PancakeV3_Swap")]}
    assert extract_swap_venue(log_pv3) == "PancakeV3"

    # V4
    log_v4 = {"topics": [get_event_topic("PancakeV4_Swap")]}
    assert extract_swap_venue(log_v4) == "V4"

    # Infinity_CL
    log_cl = {"topics": [get_event_topic("PancakeInfinity_CL_Swap")]}
    assert extract_swap_venue(log_cl) == "Infinity_CL"

    # Non-swap topic (Transfer)
    log_transfer = {"topics": [TOPIC_TRANSFER]}
    assert extract_swap_venue(log_transfer) is None


def test_explicit_bribe_identification_hit_and_miss():
    """
    Verifies explicit bribe candidate identification:
    Hit: index i+1 has to in builder_set and value > 0
    Hit: index i+2 has from == arb.tx_from and value > 0
    Miss: index i+1 has unrelated from/to and value == 0
    Miss: index i+3 (out of i+1, i+2 window)
    """
    builder_addr = "0x" + "bb" * 20
    arb_from = "0x" + "aa" * 20
    other_addr = "0x" + "cc" * 20

    block_builder_set = {builder_addr}

    arb = {
        "block_number": 100,
        "tx_index": 1,
        "tx_from": arb_from,
        "tx_to": "0x" + "11" * 20,
    }

    # Construct block with txs at index 0, 1(ARB), 2(hit), 3(hit), 4(miss)
    txs = [
        {"hash": "0x00", "from": other_addr, "to": other_addr, "value": "0x0"},
        {"hash": "0x01", "from": arb_from, "to": "0x" + "11" * 20, "value": "0x0"}, # ARB
        {"hash": "0x02", "from": other_addr, "to": builder_addr, "value": hex(10**16)}, # Hit: to in builder_set, value > 0
        {"hash": "0x03", "from": arb_from, "to": other_addr, "value": hex(5 * 10**15)}, # Hit: from == arb_from, value > 0
        {"hash": "0x04", "from": other_addr, "to": builder_addr, "value": hex(10**18)}, # Miss: index i+3 (outside i+1, i+2)
    ]
    receipts = [{} for _ in txs]
    block = {"transactions": txs}

    bnb_usd_price = 600.0

    bribes = inspect_explicit_bribes_for_arb(arb, block, receipts, block_builder_set, bnb_usd_price)

    assert len(bribes) == 2
    # Verify first bribe (index 2)
    b0 = bribes[0]
    assert b0["tx_index"] == 2
    assert b0["tx_to"] == builder_addr
    assert b0["value_bnb"] == 0.01
    assert b0["value_usd"] == 6.0
    assert b0["is_to_builder_set"] is True

    # Verify second bribe (index 3)
    b1 = bribes[1]
    assert b1["tx_index"] == 3
    assert b1["tx_from"] == arb_from
    assert b1["value_bnb"] == 0.005
    assert b1["value_usd"] == 3.0
    assert b1["is_from_arb_sender"] is True


def test_v4_infinity_cl_pool_id_coverage():
    """
    Verifies pool ID counting and ARB coverage rate for V4 and Infinity CL.
    """
    manager = "0x" + "99" * 20
    pool_id_1 = "0x" + "11" * 32
    pool_id_2 = "0x" + "22" * 32
    pool_id_3 = "0x" + "33" * 32

    # Block 1 has 3 status=1 transactions:
    # tx 0: V4 with pool_id_1
    # tx 1: Infinity CL with pool_id_2
    # tx 2: V4 with pool_id_3
    # tx 3: ARB touching pool_id_1 and pool_id_2
    blocks_data = [
        {
            "block": {
                "number": "0x64", # 100
                "transactions": [
                    {"hash": "0x10", "from": "0x01", "to": manager, "gasPrice": "0x10"},
                    {"hash": "0x11", "from": "0x02", "to": manager, "gasPrice": "0x10"},
                    {"hash": "0x12", "from": "0x03", "to": manager, "gasPrice": "0x10"},
                    {"hash": "0x13", "from": "0x04", "to": manager, "gasPrice": "0x10"}, # ARB
                ],
            },
            "receipts": [
                {
                    "status": 1,
                    "logs": [_make_v4_swap_log(manager, pool_id_1, "0x01")],
                },
                {
                    "status": 1,
                    "logs": [_make_infinity_cl_swap_log(manager, pool_id_2, "0x02")],
                },
                {
                    "status": 1,
                    "logs": [_make_v4_swap_log(manager, pool_id_3, "0x03")],
                },
                {
                    "status": 1,
                    "logs": [
                        _make_v4_swap_log(manager, pool_id_1, "0x04"),
                        _make_infinity_cl_swap_log(manager, pool_id_2, "0x04"),
                    ],
                },
            ],
            "bnb_usd_price": 500.0,
        }
    ]

    arbs = [
        {
            "block_number": 100,
            "tx_hash": "0x13",
            "tx_index": 3,
            "tx_from": "0x04",
            "arb_subclass": "PRICED_ARB",
            "net_profit_usd": 12.5,
        }
    ]

    res = analyze_q2_venues_and_paths(arbs, blocks_data)
    cov = res["v4_infinity_cl_pool_id_coverage"]

    # 3 distinct pool IDs in window, 2 touched by ARB -> 66.67%
    assert cov["window_distinct_pool_ids_count"] == 3
    assert cov["arb_touched_pool_ids_count"] == 2
    assert cov["coverage_pct"] == pytest.approx(66.6667, 0.001)

    v4_summary = res["v4_or_infinity_cl_summary"]
    assert v4_summary["arb_count"] == 1
    assert v4_summary["arb_pct"] == 100.0
    assert v4_summary["priced_arb_net_profit_sum_usd"] == 12.5


def test_non_closed_loop_positive_gain_and_third_party_payers():
    """
    Verifies Q3 identification:
    - tx.value == 0
    - Swap >= 2 from >= 2 pools
    - tx.from has 0 delta (no outflow)
    - tx.to receives token without outflow (non-closed loop positive gain)
    - third-party address C transfers token to pool -> identified as payer
    """
    tx_to = "0x" + "55" * 20
    tx_from = "0x" + "66" * 20
    payer_addr = "0x" + "77" * 20
    pool_a = "0x" + "88" * 20
    pool_b = "0x" + "99" * 20

    token_in = ADDR_USDT
    token_out = ADDR_USDC

    # Construct tx logs:
    # 1. Payer transfers token_in to pool_a (amount 100)
    # 2. Swap on pool_a (V2)
    # 3. Swap on pool_b (V2)
    # 4. pool_b transfers token_out to tx_to (amount 105)
    logs = [
        _make_transfer_log(token_in, payer_addr, pool_a, 100 * 10**18),
        _make_v2_swap_log(pool_a, payer_addr, pool_b),
        _make_v2_swap_log(pool_b, pool_a, tx_to),
        _make_transfer_log(token_out, pool_b, tx_to, 105 * 10**18),
    ]

    blocks_data = [
        {
            "block": {
                "number": "0x64",
                "transactions": [
                    {
                        "hash": "0xabc",
                        "from": tx_from,
                        "to": tx_to,
                        "value": "0x0",
                        "gasPrice": "0x10",
                    }
                ],
            },
            "receipts": [
                {
                    "status": 1,
                    "logs": logs,
                }
            ],
            "bnb_usd_price": 500.0,
        }
    ]

    res = analyze_q3_non_closed_loop_profiles(blocks_data)

    assert res["total_non_closed_loop_positive_gain_txs"] == 1
    assert res["distinct_tx_to_count"] == 1
    assert res["distinct_third_party_payers_count"] == 1
    assert payer_addr in res["third_party_payers"]

    top_entity = res["top20_entities"][0]
    assert top_entity["tx_to"] == tx_to
    assert top_entity["tx_count"] == 1
    assert top_entity["distinct_tx_from_count"] == 1
    assert token_out in top_entity["top3_tokens_received"]


def test_run_deepdive_end_to_end_mock(tmp_path: Path):
    """
    Runs end-to-end deepdive on a synthesized mock census directory and verifies
    both deepdive_report.json and deepdive_report.md are produced with complete fields.
    """
    census_dir = tmp_path / "census_mock"
    census_dir.mkdir(parents=True)
    raw_dir = census_dir / "raw"
    raw_dir.mkdir(parents=True)

    builder = "0x" + "33" * 20
    user = "0x" + "44" * 20
    pool1 = "0x" + "11" * 20
    pool2 = "0x" + "22" * 20

    # Build raw block: 3 txs:
    # tx0: ARB
    # tx1: Bribe to builder
    # tx2: End-of-block tx from builder (identifies builder)
    txs = [
        {"hash": "0x01", "from": user, "to": pool1, "value": "0x0", "gasPrice": "0x50"},
        {"hash": "0x02", "from": user, "to": builder, "value": hex(10**16), "gasPrice": "0x50"},
        {"hash": "0x03", "from": builder, "to": builder, "value": "0x0", "gasPrice": "0x10"},
    ]
    receipts = [
        {
            "status": 1,
            "logs": [
                _make_v2_swap_log(pool1, user, pool2),
                _make_v2_swap_log(pool2, pool1, user),
            ],
        },
        {"status": 1, "logs": []},
        {"status": 1, "logs": []},
    ]
    block_item = {
        "block": {"number": "0x7b", "transactions": txs},
        "receipts": receipts,
        "bnb_usd_price": 600.0,
    }
    write_raw_blocks_gz(raw_dir / "blocks_123_123.jsonl.gz", [block_item])

    # arbs.jsonl
    arbs_data = [
        {
            "block_number": 123,
            "tx_hash": "0x01",
            "tx_index": 0,
            "tx_from": user,
            "tx_to": pool1,
            "gas_cost_usd": 0.05,
            "gross_profit_usd": 10.0,
            "net_profit_usd": 9.95,
            "arb_subclass": "PRICED_ARB",
        }
    ]
    with open(census_dir / "arbs.jsonl", "w", encoding="utf-8") as f:
        for a in arbs_data:
            f.write(json.dumps(a) + "\n")

    # token_meta.json
    with open(census_dir / "token_meta.json", "w", encoding="utf-8") as f:
        json.dump({ADDR_USDT: {"symbol": "USDT", "decimals": 18, "valid_usd": True}}, f)

    # Execute deepdive
    out_dir = tmp_path / "deepdive_out"
    json_path, md_path = run_deepdive(census_dir, out_dir)

    assert json_path.exists()
    assert md_path.exists()

    with open(json_path, "r", encoding="utf-8") as f:
        report = json.load(f)

    assert report["metadata"]["total_blocks_loaded"] == 1
    assert report["metadata"]["total_arbs_loaded"] == 1
    assert report["q1_explicit_bribes"]["arbs_with_explicit_bribe_count"] == 1
    assert report["q1_explicit_bribes"]["arbs_with_explicit_bribe_pct"] == 100.0
    assert report["q2_venues_and_paths"]["total_arbs_count"] == 1
    assert "DEGENERATE" in report["q1_explicit_bribes"]["priced_arb_bribe_ratio_distribution"]["status"]

    md_text = md_path.read_text(encoding="utf-8")
    assert "# BSC Block Census Deepdive Analysis Report" in md_text
    assert "显式贿赂交易分析" in md_text
    assert "DEGENERATE" in md_text
