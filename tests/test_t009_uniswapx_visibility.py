#!/usr/bin/env python3
"""
Unit tests for T009 UniswapX Visibility Census and Timing Tool.

Covers all required offline edge cases and failure modes:
1. subsecond quantization overlap (arithmetic with [-1.0s, +1.0s] uncertainty, exact_second_ambiguous vs before/after)
2. initial left censor and deadline before seen (poll_index == 0 or initial response flagged left-censored; deadline < first_seen)
3. HTTP errors and poll gap (http_status != 200 counted, gap spikes tracked)
4. equal hash encoded mutation poison (same orderHash with conflicting encodedOrder flagged as poisoned and excluded from valid c2f)
5. full newline freeze (truncates trailing incomplete newline bytes; verifies frozen sha256)
6. partial active capture (some orders have candidate pools, some lack direct v3 metadata)
7. API 50 cap not all network (when poll order count reaches 50, flags no full network denominator)
8. already Fill head before capture (fill_block <= head_number proves already used; absence in 64 range is NOT proof of unused)
9. pure offline real inputs pipeline check (end-to-end execution without network/RPC)
"""

import os
import sys
import json
import hashlib
import tempfile
import pytest
from pathlib import Path

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.chain_census.t009_uniswapx_visibility import (
    freeze_poll_bytes,
    parse_initial_orders,
    analyze_api_poll_visibility,
    join_10_receipts_with_fills_and_visibility,
    analyze_v3_forward_captures,
    assemble_dynamic_verdicts,
    run_pipeline,
    normalize_hex_str,
    ROBINHOOD_CHAIN_ID,
    LIMIT_50_CAP,
    SUBSECOND_UNCERTAINTY_TOLERANCE_S,
    FILL_EVENT_TOPIC0
)


def test_full_newline_freeze(tmp_path):
    """Test freezing poll bytes strictly at full newline prefix."""
    poll_file = tmp_path / "test_poll.jsonl"
    
    line1 = json.dumps({"poll_index": 0, "started_epoch": 100.0, "raw_response": {"orders": []}}).encode("utf-8") + b"\n"
    line2 = json.dumps({"poll_index": 1, "started_epoch": 101.0, "raw_response": {"orders": []}}).encode("utf-8") + b"\n"
    incomplete_line = b'{"poll_index": 2, "started_epoch": 102.0, "raw_resp'
    
    poll_file.write_bytes(line1 + line2 + incomplete_line)
    
    frozen_bytes, sha256_hex, records, truncated_bytes = freeze_poll_bytes(poll_file)
    
    expected_frozen = line1 + line2
    assert frozen_bytes == expected_frozen
    assert sha256_hex == hashlib.sha256(expected_frozen).hexdigest()
    assert len(records) == 2
    assert truncated_bytes == len(incomplete_line)


def test_subsecond_quantization_overlap(tmp_path):
    """Test beforeFill, afterFill, and exact-second ambiguous bins arithmetic."""
    receipts_file = tmp_path / "test_receipts.json"
    
    # 3 Fills with blockTimestamp = 1000
    records = [
        {
            "tx_hash": "0x1111",
            "receipt_response": {
                "result": {
                    "blockNumber": "0x100",
                    "gasUsed": "0x50000",
                    "effectiveGasPrice": "0x1000",
                    "logs": [
                        {
                            "topics": [FILL_EVENT_TOPIC0, "0xorder_before", "0xfiller", "0xswapper"],
                            "blockTimestamp": hex(1000),
                            "logIndex": "0x1"
                        }
                    ]
                }
            }
        },
        {
            "tx_hash": "0x2222",
            "receipt_response": {
                "result": {
                    "blockNumber": "0x100",
                    "gasUsed": "0x50000",
                    "effectiveGasPrice": "0x1000",
                    "logs": [
                        {
                            "topics": [FILL_EVENT_TOPIC0, "0xorder_ambiguous_plus", "0xfiller", "0xswapper"],
                            "blockTimestamp": hex(1000),
                            "logIndex": "0x1"
                        }
                    ]
                }
            }
        },
        {
            "tx_hash": "0x3333",
            "receipt_response": {
                "result": {
                    "blockNumber": "0x100",
                    "gasUsed": "0x50000",
                    "effectiveGasPrice": "0x1000",
                    "logs": [
                        {
                            "topics": [FILL_EVENT_TOPIC0, "0xorder_after", "0xfiller", "0xswapper"],
                            "blockTimestamp": hex(1000),
                            "logIndex": "0x1"
                        }
                    ]
                }
            }
        }
    ]
    receipts_file.write_text(json.dumps({"records": records}))
    
    # Mock API analysis
    # order_before: first_seen = 998.0 -> diff = -2.0s (< -1.0s) -> BEFORE_FILL
    # order_ambiguous_plus: first_seen = 1000.4 -> diff = +0.4s (|diff| <= 1.0s) -> EXACT_SECOND_AMBIGUOUS
    # order_after: first_seen = 1002.5 -> diff = +2.5s (> +1.0s) -> AFTER_FILL
    api_analysis = {
        "orders_tracked": {
            "0xorder_before": {"first_seen_epoch": 998.0, "created_at_api": 997},
            "0xorder_ambiguous_plus": {"first_seen_epoch": 1000.4, "created_at_api": 1000},
            "0xorder_after": {"first_seen_epoch": 1002.5, "created_at_api": 1002}
        }
    }
    
    res = join_10_receipts_with_fills_and_visibility(receipts_file, api_analysis)
    assert res["total_receipt_fills"] == 3
    assert res["before_fill_count"] == 1
    assert res["exact_second_ambiguous_count"] == 1
    assert res["after_fill_count"] == 1
    assert res["is_degenerate"] is False


def test_initial_left_censor_and_deadline_before_seen():
    """Test initial already existed orders are marked left-censored and excluded from c2f denominator."""
    initial_orders = [
        {"orderHash": "0xinitial_001", "createdAt": 500, "encodedOrder": "0xaaa"}
    ]
    
    # Poll records starting at epoch 600
    records = [
        {
            "poll_index": 0,
            "started_epoch": 600.0,
            "finished_epoch": 601.0,
            "raw_response": {
                "orders": [
                    # Visible at poll 0 -> also left censored
                    {"orderHash": "0xpoll0_order", "createdAt": 590, "encodedOrder": "0xbbb"}
                ]
            }
        },
        {
            "poll_index": 1,
            "started_epoch": 602.0,
            "finished_epoch": 603.0,
            "raw_response": {
                "orders": [
                    # Visible at poll 1 -> legitimate new order
                    {"orderHash": "0xpoll1_order", "createdAt": 601, "encodedOrder": "0xccc"}
                ]
            }
        }
    ]
    
    summary = analyze_api_poll_visibility(records, "dummy_sha", 100, initial_orders)
    orders = summary["orders_tracked"]
    
    assert orders["0xinitial_001"]["is_left_censored"] is True
    assert orders["0xpoll0_order"]["is_left_censored"] is True
    assert orders["0xpoll1_order"]["is_left_censored"] is False
    
    # Valid c2f samples should only count 0xpoll1_order (created 601, first_seen 602.0 -> c2f = 1.0s)
    assert summary["valid_created_to_firstseen_n"] == 1
    assert summary["avg_created_to_firstseen_s"] == pytest.approx(1.0, 0.001)


def test_http_errors_and_poll_gap():
    """Test HTTP error counts and poll gap spike tracking."""
    records = [
        {"poll_index": 0, "http_status": 200, "poll_gap_s": None, "raw_response": {"orders": []}},
        {"poll_index": 1, "http_status": 500, "poll_gap_s": 2.5, "raw_response": {}},
        {"poll_index": 2, "http_status": 429, "poll_gap_s": 4.0, "raw_response": {}},
        {"poll_index": 3, "http_status": 200, "poll_gap_s": 1.0, "raw_response": {"orders": []}}
    ]
    
    summary = analyze_api_poll_visibility(records, "dummy_sha", 100)
    assert summary["total_polls"] == 4
    assert summary["http_error_polls"] == 2
    assert summary["max_poll_gap_s"] == 4.0
    assert summary["avg_poll_gap_s"] == pytest.approx((2.5 + 4.0 + 1.0) / 3, 0.01)


def test_equal_hash_encoded_mutation_poison():
    """Test same orderHash with mutating encodedOrder payload is flagged as poison."""
    records = [
        {
            "poll_index": 1,
            "started_epoch": 100.0,
            "finished_epoch": 100.5,
            "raw_response": {
                "orders": [{"orderHash": "0xmutating_hash", "createdAt": 99, "encodedOrder": "0xoriginal_data"}]
            }
        },
        {
            "poll_index": 2,
            "started_epoch": 101.0,
            "finished_epoch": 101.5,
            "raw_response": {
                "orders": [{"orderHash": "0xmutating_hash", "createdAt": 99, "encodedOrder": "0xMUTATED_CONFLICTING_DATA"}]
            }
        }
    ]
    
    summary = analyze_api_poll_visibility(records, "dummy_sha", 100)
    assert summary["poisoned_order_count"] == 1
    assert "0xmutating_hash" in summary["poisoned_order_hashes"]
    # Poisoned order is excluded from valid c2f metrics
    assert summary["valid_created_to_firstseen_n"] == 0


def test_api_50_cap_not_all_network():
    """Test hitting 50 orders cap marks api_50_cap_not_all_network."""
    # 50 mock orders
    orders_50 = [{"orderHash": f"0xhash_{i}", "createdAt": 100, "encodedOrder": f"0x{i}"} for i in range(50)]
    records = [
        {"poll_index": 0, "http_status": 200, "raw_response": {"orders": orders_50}}
    ]
    
    summary = analyze_api_poll_visibility(records, "dummy_sha", 100)
    assert summary["polls_at_50_cap"] == 1
    assert summary["api_50_cap_not_all_network"] is True


def test_already_fill_head_before_capture(tmp_path):
    """Test fill_block <= head marks already used on-chain, while absence in 64 range is NOT proof of unused."""
    forward_dir = tmp_path / "forward"
    forward_dir.mkdir()
    
    captures_file = forward_dir / "captures.jsonl"
    
    # 1st capture: head=83210000, Fill at 83209990 <= head -> ALREADY_USED_ONCHAIN
    cap1 = {
        "order_hash": "0xorder_used",
        "candidate_pool_count": 5,
        "missing": None,
        "capture": {
            "header_capture": {"response": {"result": {"number": hex(83210000)}}},
            "fill_context_capture": {
                "response": {
                    "result": [
                        {
                            "blockNumber": hex(83209990),
                            "blockTimestamp": hex(1791450000),
                            "transactionHash": "0xfill_tx"
                        }
                    ]
                }
            }
        }
    }
    
    # 2nd capture: head=83210000, 0 fills in range -> ABSENCE_IN_64_BLOCK_RANGE_NOT_PROOF_UNUSED
    cap2 = {
        "order_hash": "0xorder_absent",
        "candidate_pool_count": 5,
        "missing": None,
        "capture": {
            "header_capture": {"response": {"result": {"number": hex(83210000)}}},
            "fill_context_capture": {"response": {"result": []}}
        }
    }
    
    # 3rd capture: missing metadata
    cap3 = {
        "order_hash": "0xorder_nometa",
        "candidate_pool_count": 0,
        "missing": "NO_DIRECT_V3_METADATA",
        "capture": {
            "header_capture": {"response": {"result": None}},
            "fill_context_capture": {"response": {"result": []}}
        }
    }
    
    captures_file.write_text(
        json.dumps(cap1) + "\n" + json.dumps(cap2) + "\n" + json.dumps(cap3) + "\n"
    )
    
    res = analyze_v3_forward_captures(forward_dir)
    assert res["total_forward_captures"] == 3
    assert res["already_used_onchain_count"] == 1
    assert res["absence_in_64_range_count"] == 1
    assert res["missing_metadata_count"] == 1
    assert res["ev_per_hour_status"] == "DEGENERATE"


def test_dynamic_verdicts_assembly():
    """Verify verdicts are assembled dynamically with numbers and no hardcoded conclusions."""
    api_summary = {
        "total_unique_orders": 39,
        "poisoned_order_count": 0,
        "left_censored_order_count": 1,
        "valid_created_to_firstseen_n": 38,
        "avg_created_to_firstseen_s": 0.337,
        "max_orders_in_single_poll": 2,
        "api_50_cap_not_all_network": False
    }
    receipt_summary = {
        "total_receipt_fills": 10,
        "matched_api_count": 10,
        "before_fill_count": 6,
        "after_fill_count": 0,
        "exact_second_ambiguous_count": 4
    }
    forward_summary = {
        "total_forward_captures": 12,
        "already_used_onchain_count": 8,
        "absence_in_64_range_count": 1,
        "missing_metadata_count": 5
    }
    
    verdicts = assemble_dynamic_verdicts(api_summary, receipt_summary, forward_summary)
    
    # Ensure numeric values and diffs are in verdicts
    assert "39" in verdicts["api_visibility_verdict"]
    assert "0.337s" in verdicts["api_visibility_verdict"]
    assert "6" in verdicts["receipt_matching_verdict"]
    assert "4" in verdicts["receipt_matching_verdict"]
    assert "8" in verdicts["forward_capture_verdict"]
    assert "DEGENERATE" in verdicts["ev_extrapolation_verdict"]


def test_pipeline_on_real_readonly_inputs(tmp_path):
    """End-to-end run on the supplied readonly artifacts."""
    observer_dir = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_observer")
    sources_dir = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_sources")
    receipts_json = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_receipt_inputs.json")
    v3_forward_dir = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_v3_forward")
    v3_state_capture = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_v3_state_capture.json")
    abi_check = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_primary_abi_hash_check_0937Z.json")
    
    out_dir = tmp_path / "census_out"
    
    res = run_pipeline(
        observer_dir=observer_dir,
        sources_dir=sources_dir,
        receipts_json=receipts_json,
        v3_forward_dir=v3_forward_dir,
        v3_state_capture_json=v3_state_capture,
        abi_check_json=abi_check,
        out_dir=out_dir
    )
    
    assert res["chainId"] == ROBINHOOD_CHAIN_ID
    assert res["receipt_matching_metrics"]["total_fills"] == 10
    assert res["receipt_matching_metrics"]["matched_orders"] == 10
    assert (out_dir / "api_poll_freeze.json").exists()
    assert (out_dir / "order_visibility_timing.json").exists()
    assert (out_dir / "receipt_join_timing.json").exists()
    assert (out_dir / "v3_forward_capture_audit.json").exists()
    assert (out_dir / "run_verdict.json").exists()
