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


def test_offline_raw_data_reuse_and_unknown_mechanism_verification(tmp_path):
    """Check 1: Self-contained synthetic fixture offline test to verify precision, dedup, partial scope, lack of false rankings, and UNKNOWN mechanisms."""
    import gzip
    import json
    from pathlib import Path
    from tools.onchain_research.gen_g009_multichain import analyze_chain_run, TRANSFER_TOPIC

    # Build frozen synthetic fixture in tmp_path (independent of live/ongoing production collection)
    fixture_dir = tmp_path / "synthetic_hyperevm"
    raw_dir = fixture_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)

    # Window of 1000 blocks (1000 to 1999)
    window = {
        "chain": "hyperevm",
        "start_block": 1000,
        "head_block": 1999,
    }
    (fixture_dir / "window.json").write_text(json.dumps(window), encoding="utf-8")

    # Define synthetic tokens and entities
    token = "0x" + "a" * 40
    src = "0x" + "1" * 40
    dst_large = "0x" + "2" * 40
    dst_small = "0x" + "3" * 40

    huge_amount = 10**28  # 29-digit integer, far exceeding float 2^53 precision
    small_amount = 10**18

    log_large = {
        "address": token,
        "topics": [
            TRANSFER_TOPIC,
            "0x000000000000000000000000" + src[2:],
            "0x000000000000000000000000" + dst_large[2:],
        ],
        "data": "0x" + format(huge_amount, "064x"),
        "blockNumber": hex(1010),
        "blockHash": "0x" + format(1010, "064x"),
        "transactionHash": "0x" + "8" * 64,
        "logIndex": "0x0",
        "removed": False,
    }

    log_small = {
        "address": token,
        "topics": [
            TRANSFER_TOPIC,
            "0x000000000000000000000000" + src[2:],
            "0x000000000000000000000000" + dst_small[2:],
        ],
        "data": "0x" + format(small_amount, "064x"),
        "blockNumber": hex(1110),
        "blockHash": "0x" + format(1110, "064x"),
        "transactionHash": "0x" + "9" * 64,
        "logIndex": "0x1",
        "removed": False,
    }

    raw_0_path = raw_dir / "raw-0.json.gz"
    payload_0 = {
        "endpoint_alias": "synthetic_fixture",
        "response": {"jsonrpc": "2.0", "id": 1, "result": [log_large]},
    }
    with gzip.open(raw_0_path, "wt", encoding="utf-8") as f:
        json.dump(payload_0, f)

    raw_1_path = raw_dir / "raw-1.json.gz"
    payload_1 = {
        "endpoint_alias": "synthetic_fixture",
        "response": {"jsonrpc": "2.0", "id": 1, "result": [log_small]},
    }
    with gzip.open(raw_1_path, "wt", encoding="utf-8") as f:
        json.dump(payload_1, f)

    # Manifest contains 2 overlapping slices: [1000, 1099] and [1050, 1149]
    # owned_pieces deduplicates overlap to [1000, 1099] and [1100, 1149] -> exactly 150 covered blocks
    manifest_rows = [
        {"from_block": 1000, "to_block": 1099, "leaf_success": True, "raw_path": str(raw_0_path)},
        {"from_block": 1050, "to_block": 1149, "leaf_success": True, "raw_path": str(raw_1_path)},
    ]
    (fixture_dir / "manifest.jsonl").write_text(
        "\n".join(json.dumps(r) for r in manifest_rows) + "\n",
        encoding="utf-8",
    )

    out_dir = tmp_path / "hyperevm_test_analysis"
    res = analyze_chain_run("hyperevm", fixture_dir, out_dir)

    # 1. Full window complete must remain False for partial samples, covered_blocks exactly matches deduplicated union
    assert res["coverage"]["full_window_complete"] is False
    assert res["coverage"]["covered_blocks"] == 150
    assert res["coverage"]["total_blocks"] == 1000
    assert res["coverage"]["coverage_fraction"] == 0.15

    # 2. Key outputs must strictly avoid false Top 20 claims
    assert "top20_inbound_entities" not in res
    assert "sample_observed_inbound_slices" in res
    assert "PARTIAL_SAMPLE_ONLY" in res["ranking_status"]

    # 3. All mechanism classifications must be UNKNOWN
    assert len(res["sample_observed_inbound_slices"]) >= 2
    for item in res["sample_observed_inbound_slices"]:
        mech = item["mechanism_classification"]
        assert mech["category"] == "UNKNOWN"
        assert mech["sub_type"] == "UNKNOWN"
        assert mech["previously_researched"] is False
        assert "cross_token_comparability" in item
        assert "UNKNOWN" in item["cross_token_comparability"]

    # 4. Net inbound raw uint must not lose precision and sort correctly
    slices = res["sample_observed_inbound_slices"]
    val0 = int(slices[0]["net_inbound_raw"])
    val1 = int(slices[1]["net_inbound_raw"])
    assert val0 >= val1
    assert slices[0]["address"] == dst_large
    assert len(slices[0]["net_inbound_raw"]) > 16


def test_collector_bounded_gap_and_no_http_infinite_split(tmp_path):
    """Check 2: Verifies gap resume logic and strict prevention of infinite recursive splitting on HTTP errors."""
    from pathlib import Path
    import json
    from unittest.mock import MagicMock
    from tools.onchain_research.gen_g009_multichain import (
        collect_slices,
        get_uncovered_gaps,
        collect_gap_batches,
    )

    # Setup dummy run_dir with a window of 1000 blocks and one covered slice of 100 blocks
    run_dir = tmp_path / "mock_chain"
    run_dir.mkdir(parents=True, exist_ok=True)
    window = {
        "chain": "mock_chain",
        "start_block": 1000,
        "head_block": 2000,
    }
    (run_dir / "window.json").write_text(json.dumps(window))
    manifest_rows = [
        {"from_block": 1000, "to_block": 1099, "leaf_success": True, "raw_path": ""}
    ]
    (run_dir / "manifest.jsonl").write_text("\n".join(json.dumps(r) for r in manifest_rows) + "\n")

    # 1. Verify gap detection
    gaps = get_uncovered_gaps(run_dir)
    assert gaps == [[1100, 2000]]

    # 2. Mock client that raises HTTP 429
    mock_client = MagicMock()
    mock_client.alias = "mock_client"
    mock_client.cfg = {"default_span": 50}
    mock_client.call.side_effect = RuntimeError("HTTP Error 429: Too Many Requests")

    # Collect on a span of 100 blocks with HTTP 429 error
    # Must NOT split into smaller spans; must record exactly 1 failure entry
    records = collect_slices("mock_chain", mock_client, run_dir, [(1100, 1199)])
    assert len(records) == 1
    assert records[0]["ok"] is False
    assert records[0]["leaf_success"] is False
    assert records[0]["span_blocks"] == 100
    assert "429" in records[0]["error"]

    # 3. Mock client that returns size limit exceeded error: must trigger bounded split
    mock_client_split = MagicMock()
    mock_client_split.alias = "mock_client"
    mock_client_split.cfg = {"default_span": 50}
    # First call fails with limit exceeded, subsequent sub-calls succeed
    call_counts = {"count": 0}
    def mock_call(method, params):
        call_counts["count"] += 1
        curr_span = int(params[0]["toBlock"], 16) - int(params[0]["fromBlock"], 16) + 1
        if curr_span > 50:
            return {"request_utc": "2026-10-09T00:00:00Z", "response_utc": "2026-10-09T00:00:00Z", "payload": {"error": "query returned more than 10000 results"}}
        return {"request_utc": "2026-10-09T00:00:00Z", "response_utc": "2026-10-09T00:00:00Z", "payload": {"result": []}}

    mock_client_split.call.side_effect = mock_call
    split_records = collect_slices("mock_chain", mock_client_split, run_dir, [(1200, 1299)])
    # 100 blocks split into two 50 block slices (1200-1249 and 1250-1299)
    assert len(split_records) == 2
    assert all(r["ok"] is True for r in split_records)
    assert split_records[0]["span_blocks"] == 50
    assert split_records[1]["span_blocks"] == 50

