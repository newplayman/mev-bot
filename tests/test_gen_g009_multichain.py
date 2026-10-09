"""Unit tests for G-009 multichain collector and analyzer."""
import pytest
from tools.onchain_research.gen_g009_multichain import (
    is_standard_erc20_transfer,
    compute_union_coverage,
    owned_pieces,
    ZERO_ADDRESS,
    DEAD_ADDRESS,
    TRANSFER_TOPIC,
)


def test_erc20_standard_transfer_validation():
    # Valid standard ERC-20 transfer: 3 topics, 32-byte data, valid addresses
    valid_log = {
        "address": "0x1111111111111111111111111111111111111111",
        "topics": [
            TRANSFER_TOPIC,
            "0x000000000000000000000000aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            "0x000000000000000000000000bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
        ],
        "data": "0x0000000000000000000000000000000000000000000000000de0b6b3a7640000",
        "removed": False,
    }
    assert is_standard_erc20_transfer(valid_log) is True

    # ERC-721 log has 4 topics (Transfer(from, to, tokenId)): must be rejected!
    erc721_log = {
        "address": "0x1111111111111111111111111111111111111111",
        "topics": [
            TRANSFER_TOPIC,
            "0x000000000000000000000000aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            "0x000000000000000000000000bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
            "0x0000000000000000000000000000000000000000000000000000000000000001",
        ],
        "data": "0x",
        "removed": False,
    }
    assert is_standard_erc20_transfer(erc721_log) is False

    # Non-zero high-byte padding in topic 1: must be rejected!
    corrupted_padding_log = {
        "address": "0x1111111111111111111111111111111111111111",
        "topics": [
            TRANSFER_TOPIC,
            "0x000000000000000000000001aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            "0x000000000000000000000000bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
        ],
        "data": "0x0000000000000000000000000000000000000000000000000de0b6b3a7640000",
        "removed": False,
    }
    assert is_standard_erc20_transfer(corrupted_padding_log) is False

    # Removed log (reorg): must be rejected!
    removed_log = dict(valid_log, removed=True)
    assert is_standard_erc20_transfer(removed_log) is False


def test_union_coverage_and_gap_detection():
    # Test complete window coverage
    spans = [(100, 199), (200, 299)]
    cov = compute_union_coverage(spans, 100, 299)
    assert cov["covered_blocks"] == 200
    assert cov["total_blocks"] == 200
    assert cov["coverage_fraction"] == 1.0
    assert cov["full_window_complete"] is True
    assert cov["gap_ranges"] == []

    # Test window with gaps: [100, 149] and [200, 299] within [100, 300]
    spans_with_gaps = [(100, 149), (200, 299)]
    cov_gaps = compute_union_coverage(spans_with_gaps, 100, 300)
    assert cov_gaps["covered_blocks"] == 150
    assert cov_gaps["total_blocks"] == 201
    assert cov_gaps["full_window_complete"] is False
    # Expected gaps: [150, 199] and [300, 300]
    assert cov_gaps["gap_ranges"] == [[150, 199], [300, 300]]


def test_owned_pieces_deduplication():
    records = [
        {"from_block": 100, "to_block": 200, "leaf_success": True},
        {"from_block": 150, "to_block": 250, "leaf_success": True},  # overlapping
        {"from_block": 300, "to_block": 350, "leaf_success": True},
    ]
    owned = owned_pieces(records)
    assert len(owned) == 3
    # First record owns [100, 200]
    assert owned[0][1] == [(100, 200)]
    # Second record only owns non-overlapping [201, 250]
    assert owned[1][1] == [(201, 250)]
    # Third record owns [300, 350]
    assert owned[2][1] == [(300, 350)]
