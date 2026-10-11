#!/usr/bin/env python3
"""Offline unit tests for G024T pool & event indexer:
1. Duplicate log dedup within receipt (same chain/txHash/logIndex counted only once)
2. Topic0 + shape validation for V2 / V3 / UNKNOWN
3. Raw hash / provenance mismatch rejection
4. Unknown metadata preservation (token0, token1, decimals, fee, reserves, etc. are UNKNOWN)
5. Full pipeline integration across mock/sample data
"""

import hashlib
import json
import os
import tempfile
import pytest

from tools.onchain_research.gen_g024t_pool_index import (
    TOPIC_V2_SWAP,
    TOPIC_V3_SWAP,
    TOPIC_TRANSFER,
    classify_log_shape,
    compute_keccak_hex,
    parse_v2_amounts,
    parse_v3_amounts,
    process_chain,
    build_receipt_raw_map,
)


def test_keccak_signatures():
    """Verify runtime keccak signatures match standard Ethereum signatures."""
    sig_v2 = compute_keccak_hex("Swap(address,uint256,uint256,uint256,uint256,address)")
    sig_v3 = compute_keccak_hex("Swap(address,address,int256,int256,uint160,uint128,int24)")
    sig_tr = compute_keccak_hex("Transfer(address,address,uint256)")

    assert sig_v2 == TOPIC_V2_SWAP == "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"
    assert sig_v3 == TOPIC_V3_SWAP == "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
    assert sig_tr == TOPIC_TRANSFER == "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"


def test_classify_log_shape():
    """Test shape validation: topic0 + number of topics + payload byte length."""
    v2_topics = [TOPIC_V2_SWAP, "0x" + "0" * 63 + "1", "0x" + "0" * 63 + "2"]
    v2_data = "0x" + "00" * 128  # 128 bytes
    assert classify_log_shape(v2_topics, v2_data) == "V2"

    # Invalid data length for V2
    assert classify_log_shape(v2_topics, "0x" + "00" * 64) == "UNKNOWN"
    # Invalid topic count for V2
    assert classify_log_shape([TOPIC_V2_SWAP], v2_data) == "UNKNOWN"

    v3_topics = [TOPIC_V3_SWAP, "0x" + "0" * 63 + "1", "0x" + "0" * 63 + "2"]
    v3_data = "0x" + "00" * 160  # 160 bytes
    assert classify_log_shape(v3_topics, v3_data) == "V3"

    # Invalid data length for V3
    assert classify_log_shape(v3_topics, "0x" + "00" * 128) == "UNKNOWN"
    # Invalid topic count for V3
    assert classify_log_shape([TOPIC_V3_SWAP, "0x" + "0" * 63 + "1"], v3_data) == "UNKNOWN"

    # Other topic
    assert classify_log_shape([TOPIC_TRANSFER], "0x" + "00" * 32) == "UNKNOWN"
    assert classify_log_shape([], "0x") == "UNKNOWN"


def test_amount_parsing():
    """Test standard log integer parsing for V2 and V3 without float conversion."""
    # V2: amount0In=100, amount1In=0, amount0Out=0, amount1Out=200
    d2 = (
        "0x"
        + f"{100:064x}"
        + f"{0:064x}"
        + f"{0:064x}"
        + f"{200:064x}"
    )
    p2 = parse_v2_amounts(d2)
    assert p2["amount0_in"] == "100"
    assert p2["amount1_in"] == "0"
    assert p2["amount0_out"] == "0"
    assert p2["amount1_out"] == "200"

    # V3: amount0=-500, amount1=1000, sqrtPriceX96=2^96, liquidity=50000, tick=-100
    # Two's complement for negative numbers
    a0_neg = (1 << 256) - 500
    tick_neg = (1 << 24) - 100
    d3 = (
        "0x"
        + f"{a0_neg:064x}"
        + f"{1000:064x}"
        + f"{(1 << 96):064x}"
        + f"{50000:064x}"
        + f"{tick_neg:064x}"
    )
    p3 = parse_v3_amounts(d3)
    assert p3["amount0"] == "-500"
    assert p3["amount1"] == "1000"
    assert p3["liquidity"] == "50000"
    assert p3["tick"] == -100


def test_dedup_and_unknown_metadata_retention():
    """Verify that duplicate logs in receipt are deduplicated, and metadata remains UNKNOWN."""
    with tempfile.TemporaryDirectory() as tmpdir:
        raw_dir = os.path.join(tmpdir, "raw")
        os.makedirs(raw_dir)

        tx_hash = "0x" + "a" * 64
        pool_addr = "0x" + "b" * 40
        v2_topics = [TOPIC_V2_SWAP, "0x" + "0" * 63 + "1", "0x" + "0" * 63 + "2"]
        v2_data = "0x" + "00" * 128

        # Create duplicate log with same logIndex
        log_entry = {
            "address": pool_addr,
            "topics": v2_topics,
            "data": v2_data,
            "logIndex": "0x5",
            "transactionHash": tx_hash,
            "blockNumber": "0x10",
            "transactionIndex": "0x1",
        }

        raw_receipt = {
            "jsonrpc": "2.0",
            "id": 1,
            "result": {
                "transactionHash": tx_hash,
                "blockNumber": "0x10",
                "transactionIndex": "0x1",
                "logs": [log_entry, log_entry],  # duplicate log
            },
        }

        raw_path = os.path.join(raw_dir, "test-001.body")
        with open(raw_path, "w") as f:
            json.dump(raw_receipt, f)

        tx_file = os.path.join(tmpdir, "transactions.jsonl")
        with open(tx_file, "w") as f:
            f.write(
                json.dumps({
                    "tx": {"hash": tx_hash, "blockNumber": "0x10", "transactionIndex": "0x1"},
                    "receipt": raw_receipt["result"],
                }) + "\n"
            )

        events, pool_candidates, stats = process_chain("testchain", tx_file, raw_dir, require_provenance=True)

        # Duplicate log should be counted only once
        assert len(events) == 1
        assert stats["swap_events"] == 1
        assert len(pool_candidates) == 1

        cand = list(pool_candidates.values())[0]
        assert cand["log_count"] == 1
        assert cand["tx_count"] == 1
        # Unknown metadata must be preserved as UNKNOWN
        for meta in [
            "token0", "token1", "decimals", "fee", "pool_reserves",
            "state", "balance", "current_liquidity", "first_asof_utc", "last_asof_utc"
        ]:
            assert cand[meta] == "UNKNOWN"


def test_provenance_mismatch_rejection():
    """Verify that transactions lacking raw receipt body provenance or with mismatched logs are rejected."""
    with tempfile.TemporaryDirectory() as tmpdir:
        raw_dir = os.path.join(tmpdir, "raw")
        os.makedirs(raw_dir)

        tx_hash = "0x" + "c" * 64
        tx_file = os.path.join(tmpdir, "transactions.jsonl")
        with open(tx_file, "w") as f:
            f.write(
                json.dumps({
                    "tx": {"hash": tx_hash, "blockNumber": "0x10"},
                    "receipt": {"transactionHash": tx_hash, "logs": []},
                }) + "\n"
            )

        # Raw body is missing
        with pytest.raises(ValueError, match="missing raw receipt body provenance"):
            process_chain("testchain", tx_file, raw_dir, require_provenance=True)

        # Raw body has log mismatch
        raw_receipt = {
            "jsonrpc": "2.0",
            "id": 1,
            "result": {
                "transactionHash": tx_hash,
                "blockNumber": "0x10",
                "logs": [{"logIndex": "0x1"}],  # 1 log in raw vs 0 in transactions.jsonl
            },
        }
        with open(os.path.join(raw_dir, "test-001.body"), "w") as f:
            json.dump(raw_receipt, f)

        with pytest.raises(ValueError, match="Logs length mismatch"):
            process_chain("testchain", tx_file, raw_dir, require_provenance=True)
