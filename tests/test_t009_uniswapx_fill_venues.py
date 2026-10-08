"""
Tests for T009 UniswapX Fill Venues Analysis Tool.
Covers all required edge cases:
- wrongparent
- duplicatepoison
- dirtyint
- addresspadding
- missingmetadata
- unknownclone
- noSwapnotzeroCash
- 2FillmultipleSwapnoattribution
- nativeERC20separate
- real10_output_typed_numbers
- source_sha_manifest_freezing
"""

import os
import sys
import json
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tools.chain_census.t009_uniswapx_fill_venues import (
    decode_address,
    decode_signed_int,
    parse_v2_swap,
    parse_v3_swap,
    parse_v4_swap,
    verify_source_manifest,
    analyze_fill_receipts,
    VenueAnalysisError,
    NATIVE_ETH_ADDRESS,
    V3_SWAP_TOPIC0,
    V4_SWAP_TOPIC0,
    FILL_TOPIC0,
    TRANSFER_TOPIC0
)

BASE_DIR = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004"
CENSUS_DIR = os.path.join(BASE_DIR, "mev-bot-artifacts/ops/t2/census")
RECEIPT_INPUTS = os.path.join(CENSUS_DIR, "T009_uniswapx_receipt_inputs.json")
ORDERS_ABI = os.path.join(CENSUS_DIR, "T009_uniswapx_primary_abi_hash_check_0937Z.json")
WATCHLIST = os.path.join(CENSUS_DIR, "T007b_shadowinputs/extended_watchlist.json")
SOURCES_DIR = os.path.join(CENSUS_DIR, "T009_uniswapx_swap_sources")
SOURCE_MANIFEST = os.path.join(SOURCES_DIR, "source_manifest.json")


def test_addresspadding():
    """Test standard 32-byte topic conversion and invalid address length handling."""
    # Valid padded address
    topic_addr = "0x000000000000000000000000aa07a0e9209e16ac99708c3ec70159c6ef3128a3"
    norm = decode_address(topic_addr)
    assert norm == "0xaa07a0e9209e16ac99708c3ec70159c6ef3128a3"

    # Already 20-byte address
    raw_addr = "0xaa07a0e9209e16ac99708c3ec70159c6ef3128a3"
    assert decode_address(raw_addr) == raw_addr

    # Invalid length
    with pytest.raises(VenueAnalysisError, match="addresspadding error"):
        decode_address("0x123456")


def test_dirtyint():
    """Test two's complement and sign-extension dirty bit detection."""
    # Normal positive int128
    pos_word = "0" * 63 + "5"
    assert decode_signed_int(pos_word, expected_bits=128) == 5

    # Valid negative int128 (sign-extended with leading f's)
    neg_word = "f" * 60 + "fffb"  # -5
    assert decode_signed_int(neg_word, expected_bits=128) == -5

    # Dirty int: higher bits non-sign-extended (exceeds int128 bound)
    dirty_word = "00000001" + "0" * 56  # 2^224, out of int128 range
    with pytest.raises(VenueAnalysisError, match="dirtyint error"):
        decode_signed_int(dirty_word, expected_bits=128)

    # Invalid word length
    with pytest.raises(VenueAnalysisError, match="dirtyint error"):
        decode_signed_int("1234", expected_bits=256)


def test_wrongparent():
    """Test rejection when receipt or log transactionHash mismatches parent tx_hash."""
    fake_record = {
        "records": [{
            "tx_hash": "0x1111111111111111111111111111111111111111111111111111111111111111",
            "receipt_response": {
                "result": {
                    "transactionHash": "0x2222222222222222222222222222222222222222222222222222222222222222",
                    "logs": []
                }
            }
        }]
    }
    # Test using temporary in-memory write or mkdtemp
    import tempfile
    tmp_dir = tempfile.mkdtemp(prefix="t009_test_wrongparent_")
    fake_path = os.path.join(tmp_dir, "fake_receipts.json")
    with open(fake_path, "w") as fp:
        json.dump(fake_record, fp)

    with pytest.raises(VenueAnalysisError, match="wrongparent error"):
        analyze_fill_receipts(fake_path, ORDERS_ABI, WATCHLIST, SOURCE_MANIFEST, SOURCES_DIR)


def test_duplicatepoison():
    """Test rejection of duplicate logIndex or duplicate tx_hash."""
    fake_record = {
        "records": [{
            "tx_hash": "0x1111111111111111111111111111111111111111111111111111111111111111",
            "receipt_response": {
                "result": {
                    "transactionHash": "0x1111111111111111111111111111111111111111111111111111111111111111",
                    "logs": [
                        {"logIndex": "0x1", "transactionHash": "0x1111111111111111111111111111111111111111111111111111111111111111", "topics": []},
                        {"logIndex": "0x1", "transactionHash": "0x1111111111111111111111111111111111111111111111111111111111111111", "topics": []}
                    ]
                }
            }
        }]
    }
    import tempfile
    tmp_dir = tempfile.mkdtemp(prefix="t009_test_duplicatepoison_")
    fake_path = os.path.join(tmp_dir, "fake_receipts.json")
    with open(fake_path, "w") as fp:
        json.dump(fake_record, fp)

    with pytest.raises(VenueAnalysisError, match="duplicatepoison"):
        analyze_fill_receipts(fake_path, ORDERS_ABI, WATCHLIST, SOURCE_MANIFEST, SOURCES_DIR)


def test_missingmetadata_and_unknownclone():
    """Test that pools not present in extended_watchlist retain UNKNOWN metadata."""
    # V4 unknown pool ID
    fake_v4_pid = "0x9999999999999999999999999999999999999999999999999999999999999999"
    # Construct a single receipt with this V4 swap
    dummy_v4_data = "0x" + "0"*64 + "0"*64 + "0"*64 + "0"*64 + "0"*64 + "0"*64
    fake_record = {
        "records": [{
            "tx_hash": "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            "receipt_response": {
                "result": {
                    "transactionHash": "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                    "logs": [{
                        "logIndex": "0x1",
                        "address": "0x8366a39cc670b4001a1121b8f6a443a643e40951",
                        "transactionHash": "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                        "topics": [V4_SWAP_TOPIC0, fake_v4_pid, "0x0000000000000000000000001111111111111111111111111111111111111111"],
                        "data": dummy_v4_data
                    }]
                }
            }
        }]
    }
    import tempfile
    tmp_dir = tempfile.mkdtemp(prefix="t009_test_missingmeta_")
    fake_path = os.path.join(tmp_dir, "fake_receipts.json")
    with open(fake_path, "w") as fp:
        json.dump(fake_record, fp)

    res = analyze_fill_receipts(fake_path, ORDERS_ABI, WATCHLIST, SOURCE_MANIFEST, SOURCES_DIR)
    tx = res["transactions"][0]
    swap = tx["swaps"][0]
    assert swap["venue"] == "UNKNOWN"
    assert swap["token0"] == "UNKNOWN"
    assert swap["token1"] == "UNKNOWN"
    assert swap["flow_in"] == "UNKNOWN"
    assert swap["flow_out"] == "UNKNOWN"


def test_noSwapnotzeroCash():
    """Test that transactions without known Swap events do not imply zero cash/hedge."""
    res = analyze_fill_receipts(RECEIPT_INPUTS, ORDERS_ABI, WATCHLIST, SOURCE_MANIFEST, SOURCES_DIR)
    txs = res["transactions"]

    # Filter transactions with no swaps
    no_swap_txs = [t for t in txs if t["amm_swaps_count"] == 0]
    assert len(no_swap_txs) == 6

    for t in no_swap_txs:
        assert t["topology"] == "no_known_swap"
        assert t["hedge_status"] == "UNKNOWN_OR_OFFCHAIN_INVENTORY"
        # Must have transfers or fills
        assert t["fills_count"] > 0
        assert t["transfers_count"] >= 0


def test_2FillmultipleSwapnoattribution():
    """Test that multi-swap or multi-fill complex transactions remain at TRANSACTION_LEVEL."""
    res = analyze_fill_receipts(RECEIPT_INPUTS, ORDERS_ABI, WATCHLIST, SOURCE_MANIFEST, SOURCES_DIR)
    tx1 = res["transactions"][1]  # Tx 1 has 16 swaps
    assert tx1["amm_swaps_count"] == 16
    assert tx1["attribution_ambiguous"] is True
    assert tx1["attribution_level"] == "TRANSACTION_LEVEL"


def test_nativeERC20separate():
    """Test that native ETH (0x0) and WETH remain strictly distinct without auto-normalization."""
    res = analyze_fill_receipts(RECEIPT_INPUTS, ORDERS_ABI, WATCHLIST, SOURCE_MANIFEST, SOURCES_DIR)
    tx0 = res["transactions"][0]
    assert tx0["order_output_token"] == NATIVE_ETH_ADDRESS
    assert tx0["order_output_is_native"] is True

    # Check that swaps in tx0 traded WETH (0x0bd7d...) but order output is native ETH
    weth_addr = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
    swaps_tokens = [s["token0"] for s in tx0["swaps"]] + [s["token1"] for s in tx0["swaps"]]
    assert weth_addr in swaps_tokens
    # The order output remains 0x0, not WETH
    assert tx0["order_output_token"] != weth_addr


def test_real10_output_typed_numbers():
    """Verify exact typed numbers and metrics on the real 10 receipts."""
    res = analyze_fill_receipts(RECEIPT_INPUTS, ORDERS_ABI, WATCHLIST, SOURCE_MANIFEST, SOURCES_DIR)
    m = res["metrics"]
    assert m["total_receipts"] == 10
    assert m["tx_with_amm_swaps"] == 4
    assert m["tx_no_known_swaps"] == 6
    assert m["total_amm_swap_legs"] == 28
    assert m["swaps_matched_watchlist"] == 22
    assert m["swaps_unknown_pools"] == 6
    assert round(m["watchlist_match_rate"], 4) == round(22 / 28, 4)

    # Topology checks
    dist = m["topology_distribution"]
    assert dist["direct"] == 0
    assert dist["2hop"] == 0
    assert dist["multileg"] == 4
    assert dist["no_known_swap"] == 6

    # Degenerate flags check (direct and 2hop n < 5)
    flags = m["degenerate_flags"]
    assert any("DIRECT" in f for f in flags)
    assert any("2HOP" in f for f in flags)


def test_source_sha_manifest_freezing():
    """Verify source file integrity and exact SHA256 match against source_manifest.json."""
    verif = verify_source_manifest(SOURCE_MANIFEST, SOURCES_DIR)
    assert verif["status"] == "VERIFIED"
    assert verif["total_files"] == 3
    assert verif["files_verified"] == 3
    assert verif["verified"] is True
