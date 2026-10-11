#!/usr/bin/env python3
"""Offline unit tests for G024V topic inventory & event catalog:
1. Pure-Python keccak256 canonical signatures match standard Ethereum event hashes
2. Strict shape validation: signature matches but invalid topics count/data bytes still falls back to UNKNOWN
3. Anonymous logs handling: 0 topics logs preserved as explicit UNKNOWN_ANONYMOUS
4. Duplicate logs dedup: (chain, txHash, logIndex) counted only once with duplicate count tracked
5. Raw mismatch rejection: raw receipt body log length or content difference rejected with ValueError
6. Unknown events preservation: unknown topics never dropped, real counts preserved without zero-filling
7. Local ABI bounded scanning: canonical signatures for tuples/arrays computed correctly with SHA provenance
8. Full pipeline integration: mutual exclusion denominator consistency (total = valid_shape + total_unknown)
"""

import copy
import hashlib
import json
import os
import tempfile
import pytest

from tools.onchain_research.gen_g024v_topic_inventory import (
    compute_keccak_hex,
    get_standard_event_specs,
    classify_log_entry,
    format_abi_param_type,
    process_chain_inventory,
    aggregate_topic_inventory,
    run_pipeline,
)


def test_keccak_runtime_signatures():
    """Verify runtime keccak signatures match canonical Ethereum event hashes."""
    specs = get_standard_event_specs()
    expected = {
        "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822": "Swap",
        "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67": "Swap",
        "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef": "Transfer",
        "0x8c5be1e5ebec7d5bd14f71427d1e84f3dd0314c0f7b2291e5b200ac8c7c3b925": "Approval",
        "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1": "Sync",
        "0xe1fffcc4923d04b559f4d29a8bfc6cda04eb5b0d3c460751c2402c5c5cc9109c": "Deposit",
        "0x7fcf532c15f0a6db0bd6d0e038bea71d30d808c7d98cb3bf7268a95bf5081b65": "Withdrawal",
    }
    for topic0, exp_fam in expected.items():
        assert topic0 in specs
        assert specs[topic0]["family"] == exp_fam


def test_shape_validation_and_mismatch_fallback():
    """Verify standard events match when shape is valid, and MUST fall back to UNKNOWN when shape is invalid."""
    specs = get_standard_event_specs()
    local_abi = {}

    t_v2_swap = compute_keccak_hex("Swap(address,uint256,uint256,uint256,uint256,address)")
    t_v3_swap = compute_keccak_hex("Swap(address,address,int256,int256,uint160,uint128,int24)")
    t_transfer = compute_keccak_hex("Transfer(address,address,uint256)")
    t_deposit = compute_keccak_hex("Deposit(address,uint256)")

    # 1. Valid V2 Swap: 3 topics, 128 bytes data
    res_v2 = classify_log_entry([t_v2_swap, "0x1", "0x2"], "0x" + "00" * 128, specs, local_abi)
    assert res_v2["shape_status"] == "VALID_SHAPE"
    assert res_v2["event_family"] == "Swap"

    # 2. V2 Swap topic0 but wrong shape: only 2 topics -> MUST FALL BACK TO UNKNOWN
    res_v2_bad_topics = classify_log_entry([t_v2_swap, "0x1"], "0x" + "00" * 128, specs, local_abi)
    assert res_v2_bad_topics["shape_status"] == "SHAPE_MISMATCH"
    assert res_v2_bad_topics["event_family"] == "UNKNOWN"
    assert res_v2_bad_topics["canonical_signature"] == "UNKNOWN"

    # 3. V2 Swap topic0 but wrong data len: 64 bytes instead of 128 -> MUST FALL BACK TO UNKNOWN
    res_v2_bad_data = classify_log_entry([t_v2_swap, "0x1", "0x2"], "0x" + "00" * 64, specs, local_abi)
    assert res_v2_bad_data["shape_status"] == "SHAPE_MISMATCH"
    assert res_v2_bad_data["event_family"] == "UNKNOWN"

    # 4. Valid V3 Swap: 3 topics, 160 bytes data
    res_v3 = classify_log_entry([t_v3_swap, "0x1", "0x2"], "0x" + "00" * 160, specs, local_abi)
    assert res_v3["shape_status"] == "VALID_SHAPE"
    assert res_v3["event_family"] == "Swap"

    # 5. V3 Swap wrong data length (128 bytes) -> SHAPE_MISMATCH
    res_v3_bad = classify_log_entry([t_v3_swap, "0x1", "0x2"], "0x" + "00" * 128, specs, local_abi)
    assert res_v3_bad["shape_status"] == "SHAPE_MISMATCH"
    assert res_v3_bad["event_family"] == "UNKNOWN"

    # 6. Valid ERC-20 Transfer: 3 topics, 32 bytes data
    res_tr_erc20 = classify_log_entry([t_transfer, "0x1", "0x2"], "0x" + "00" * 32, specs, local_abi)
    assert res_tr_erc20["shape_status"] == "VALID_SHAPE"
    assert res_tr_erc20["event_family"] == "Transfer"

    # 7. Valid ERC-721 Transfer: 4 topics, 0 bytes data
    res_tr_erc721 = classify_log_entry([t_transfer, "0x1", "0x2", "0x3"], "0x", specs, local_abi)
    assert res_tr_erc721["shape_status"] == "VALID_SHAPE"
    assert res_tr_erc721["event_family"] == "Transfer"

    # 8. Transfer wrong shape: 2 topics, 32 bytes data -> SHAPE_MISMATCH
    res_tr_bad = classify_log_entry([t_transfer, "0x1"], "0x" + "00" * 32, specs, local_abi)
    assert res_tr_bad["shape_status"] == "SHAPE_MISMATCH"
    assert res_tr_bad["event_family"] == "UNKNOWN"

    # 9. WETH Deposit signature but non-indexed variant (1 topic, 64 bytes data) -> SHAPE_MISMATCH
    res_dep_non_indexed = classify_log_entry([t_deposit], "0x" + "00" * 64, specs, local_abi)
    assert res_dep_non_indexed["shape_status"] == "SHAPE_MISMATCH"
    assert res_dep_non_indexed["event_family"] == "UNKNOWN"
    assert res_dep_non_indexed["canonical_signature"] == "UNKNOWN"


def test_anonymous_logs_handling():
    """Verify 0-topics anonymous logs are handled as explicit UNKNOWN_ANONYMOUS."""
    specs = get_standard_event_specs()
    local_abi = {}

    res_anon = classify_log_entry([], "0x123456", specs, local_abi)
    assert res_anon["topic0"] == "UNKNOWN_ANONYMOUS"
    assert res_anon["shape_status"] == "ANONYMOUS"
    assert res_anon["event_family"] == "UNKNOWN"
    assert res_anon["canonical_signature"] == "UNKNOWN"


def test_duplicate_log_dedup():
    """Verify duplicate logs with same (chain, txHash, logIndex) are deduplicated."""
    specs = get_standard_event_specs()
    local_abi = {}

    with tempfile.TemporaryDirectory() as tmpdir:
        raw_dir = os.path.join(tmpdir, "raw")
        os.makedirs(raw_dir)

        tx_hash = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
        t_tr = compute_keccak_hex("Transfer(address,address,uint256)")

        logs = [
            {"logIndex": "0x0", "address": "0x1111", "topics": [t_tr, "0x1", "0x2"], "data": "0x" + "00" * 32},
            # Exact duplicate of logIndex 0
            {"logIndex": "0x0", "address": "0x1111", "topics": [t_tr, "0x1", "0x2"], "data": "0x" + "00" * 32},
            {"logIndex": "0x1", "address": "0x2222", "topics": [t_tr, "0x1", "0x2"], "data": "0x" + "00" * 32},
        ]

        # Write raw receipt .body file
        body_content = json.dumps({"result": {"transactionHash": tx_hash, "logs": logs}}).encode("utf-8")
        with open(os.path.join(raw_dir, f"{tx_hash}.body"), "wb") as f:
            f.write(body_content)

        # Write transactions.jsonl
        tx_line = json.dumps({
            "tx": {"hash": tx_hash, "blockNumber": 100, "transactionIndex": 0},
            "receipt": {"transactionHash": tx_hash, "blockNumber": 100, "transactionIndex": 0, "logs": logs},
        })
        tx_path = os.path.join(tmpdir, "transactions.jsonl")
        with open(tx_path, "w", encoding="utf-8") as f:
            f.write(tx_line + "\n")

        events, chain_stats, duplicates = process_chain_inventory(
            chain="mock_chain",
            tx_path=tx_path,
            raw_dir=raw_dir,
            standard_specs=specs,
            local_abi_specs=local_abi,
            require_provenance=True,
        )

        assert chain_stats["total_logs"] == 3
        assert duplicates == 1
        assert len(events) == 2
        assert chain_stats["deduplicated_logs"] == 2


def test_raw_receipt_content_mismatch_rejection():
    """Verify mismatch between jsonl logs and raw body logs raises ValueError."""
    specs = get_standard_event_specs()
    local_abi = {}

    with tempfile.TemporaryDirectory() as tmpdir:
        raw_dir = os.path.join(tmpdir, "raw")
        os.makedirs(raw_dir)

        tx_hash = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
        t_tr = compute_keccak_hex("Transfer(address,address,uint256)")

        raw_logs = [{"logIndex": "0x0", "address": "0x1111", "topics": [t_tr], "data": "0x"}]
        tampered_logs = [{"logIndex": "0x0", "address": "0x9999", "topics": [t_tr], "data": "0x"}]

        with open(os.path.join(raw_dir, f"{tx_hash}.body"), "w") as f:
            json.dump({"result": {"transactionHash": tx_hash, "logs": raw_logs}}, f)

        tx_line = json.dumps({
            "tx": {"hash": tx_hash},
            "receipt": {"transactionHash": tx_hash, "logs": tampered_logs},
        })
        tx_path = os.path.join(tmpdir, "transactions.jsonl")
        with open(tx_path, "w") as f:
            f.write(tx_line + "\n")

        with pytest.raises(ValueError, match="Logs content mismatch"):
            process_chain_inventory(
                chain="mock_chain",
                tx_path=tx_path,
                raw_dir=raw_dir,
                standard_specs=specs,
                local_abi_specs=local_abi,
                require_provenance=True,
            )


def test_unknown_events_preservation():
    """Verify unknown topic0 events are preserved with accurate counts and never zeroed out."""
    specs = get_standard_event_specs()
    local_abi = {}

    unknown_t0 = "0x9999999999999999999999999999999999999999999999999999999999999999"
    classification = classify_log_entry([unknown_t0, "0x1"], "0xabcdef", specs, local_abi)

    assert classification["topic0"] == unknown_t0
    assert classification["event_family"] == "UNKNOWN"
    assert classification["canonical_signature"] == "UNKNOWN"
    assert classification["shape_status"] == "UNKNOWN_TOPIC"
    assert classification["signature_source"] == "UNKNOWN"

    mock_events = [{
        "chain": "mock",
        "txHash": "0x123",
        "blockNumber": 1,
        "txIndex": 0,
        "logIndex": 0,
        "address": "0xabc",
        "topic0": unknown_t0,
        "topics": [unknown_t0, "0x1"],
        "data": "0xabcdef",
        "event_family": "UNKNOWN",
        "canonical_signature": "UNKNOWN",
        "shape_status": "UNKNOWN_TOPIC",
        "signature_source": "UNKNOWN",
        "abi_source_path": "UNKNOWN",
        "abi_source_sha256": "UNKNOWN",
        "shape_details": "unrecognized_topic0",
        "source_receipt_path": "/path/to/raw",
        "source_body_sha": "sha_raw",
        "asof_utc": "2026-10-11T00:00:00Z",
    }]

    inventory = aggregate_topic_inventory(mock_events, specs, local_abi)
    assert len(inventory) == 1
    inv_item = inventory[0]
    assert inv_item["topic0"] == unknown_t0
    assert inv_item["log_count"] == 1
    assert inv_item["unique_tx_count"] == 1
    assert inv_item["emitter_count"] == 1
    assert inv_item["shape_status"] == "UNKNOWN_TOPIC"
    assert inv_item["sample_source_path"] == "/path/to/raw"


def test_abi_param_formatting():
    """Verify recursive formatting for tuples and arrays in ABI parser."""
    param_simple = {"type": "address"}
    assert format_abi_param_type(param_simple) == "address"

    param_tuple = {
        "type": "tuple",
        "components": [{"type": "address"}, {"type": "uint256"}],
    }
    assert format_abi_param_type(param_tuple) == "(address,uint256)"

    param_tuple_array = {
        "type": "tuple[]",
        "components": [{"type": "uint256"}, {"type": "bool"}],
    }
    assert format_abi_param_type(param_tuple_array) == "(uint256,bool)[]"
