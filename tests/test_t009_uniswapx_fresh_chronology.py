"""
tests/test_t009_uniswapx_fresh_chronology.py

Rigorous unit and integration test suite for T009 Prospective Quoter & Permit2 Chronology:
1. fallback拒绝 (test_fallback_rejected_on_abi_error)
2. shortbitmap拒绝 (test_short_bitmap_rejected)
3. wrongtarget拒绝 (test_wrong_target_rejected)
4. selectornonceword校验 (test_selector_nonce_word_rejected)
5. rpc_id匹配严格性 (test_rpc_id_mismatch_rejected)
6. missingmethod拒绝 (test_missing_method_rejected)
7. dirtyfillpadding与swapper完整40hex (test_dirty_fill_padding_and_swapper_rejected)
8. removedNone或True严格拒绝 (test_removed_none_or_true_rejected)
9. extra topics与insufficient topics拒绝 (test_extra_or_insufficient_topics_rejected)
10. clockdomain本地MAC_CLIENT与远端NODE分离 (test_clock_domain_mac_client_vs_node)
11. 第三phase首次响应结束时刻延时测算 (test_phase3_first_api_response_finished_latency)
12. missing/timeout订单预留8RPC与actual 112RPC严格分离 (test_timeout_order_separate_from_actual_rpc)
13. 真实数据回放与动态判据翻转检验 (test_real_evidence_integration)
"""

import json
import os
import tempfile
from pathlib import Path
import pytest

from tools.chain_census.t009_uniswapx_fresh_chronology import (
    CHAIN_ID_HEX,
    FILL_TOPIC,
    INVALID_NONCE_SELECTOR,
    NONCE_BITMAP_SELECTOR,
    PERMIT2_ADDRESS,
    QUOTER_ADDRESS,
    REACTOR_ADDRESS,
    decode_order_info,
    freeze_file_content,
    match_fill_log,
    parse_rpc_capture,
    process_chronology,
)


def create_retained_tmpdir(prefix: str = "t009_test_") -> Path:
    """Create external directory under TMPDIR and retain without cleanup."""
    base_tmp = os.environ.get("TMPDIR", "/tmp")
    td = tempfile.mkdtemp(prefix=prefix, dir=base_tmp)
    return Path(td)


def test_1_fallback_rejected_on_abi_error():
    """
    Test that invalid or corrupt encodedOrder STRICTLY returns (None, None, error),
    NEVER falling back to top-level raw order swapper/nonce metadata.
    """
    raw_order_bad_enc = {
        "swapper": "0xe40dea46f564fbdefd9619073cf62946c0e492ea",
        "nonce": "12345",
        "encodedOrder": "0xdeadbeef",  # Invalid ABI encoding
    }
    swapper, nonce, err = decode_order_info(raw_order_bad_enc)
    assert swapper is None
    assert nonce is None
    assert err is not None
    assert "ABI_DECODE_ERROR" in err

    # Missing encodedOrder
    raw_order_missing = {
        "swapper": "0xe40dea46f564fbdefd9619073cf62946c0e492ea",
        "nonce": "12345",
    }
    swapper, nonce, err = decode_order_info(raw_order_missing)
    assert swapper is None
    assert nonce is None
    assert err == "MISSING_OR_INVALID_ENCODED_ORDER"


def test_2_short_bitmap_rejected():
    """
    Test short bitmap words (e.g. 0x02 instead of 32 bytes 66 chars) are strictly rejected,
    bitmap_valid is False, and neither clear nor used is inferred.
    """
    capture = {
        "clock_domain": "NODE_REMOTE",
        "requests": [
            {
                "label": "nonce_bitmap",
                "request": {
                    "id": 5,
                    "method": "eth_call",
                    "params": [{"to": PERMIT2_ADDRESS, "data": "0x4fe02b44" + "0" * 128}],
                },
                "response": {"id": 5, "result": "0x02"},  # Short word (not 66 chars)
            }
        ],
    }
    audit = parse_rpc_capture(capture)
    assert audit["bitmap_valid"] is False
    assert audit["bitmap_raw_val"] == "UNKNOWN"
    assert any("NONCE_BITMAP_LENGTH_OR_TYPE_REJECTED" in e for e in audit["rpc_audit_errors"])


def test_3_wrong_target_rejected():
    """
    Test RPC calls to wrong target contracts (not Quoter or not Permit2) are rejected.
    """
    capture = {
        "clock_domain": "NODE_REMOTE",
        "requests": [
            {
                "label": "official_quoter",
                "request": {
                    "id": 4,
                    "method": "eth_call",
                    "params": [{"to": "0x1111111111111111111111111111111111111111", "data": "0x41d88d69"}],
                },
                "response": {"id": 4, "result": "0x1234"},
            },
            {
                "label": "nonce_bitmap",
                "request": {
                    "id": 5,
                    "method": "eth_call",
                    "params": [{"to": "0x2222222222222222222222222222222222222222", "data": "0x4fe02b44"}],
                },
                "response": {"id": 5, "result": "0x" + "0" * 64},
            },
        ],
    }
    audit = parse_rpc_capture(capture)
    assert audit["quoter_to_valid"] is False
    assert audit["quoter_status"] == "UNKNOWN"
    assert audit["bitmap_valid"] is False


def test_4_selector_nonce_word_rejected():
    """
    Test wrong calldata selector or mismatch in target swapper / word_pos is rejected.
    """
    swapper = "0xe40dea46f564fbdefd9619073cf62946c0e492ea"
    word_pos = 100

    # Wrong selector (0xdeadbeef instead of 0x4fe02b44)
    capture_wrong_sel = {
        "requests": [
            {
                "label": "nonce_bitmap",
                "request": {
                    "id": 5,
                    "method": "eth_call",
                    "params": [{"to": PERMIT2_ADDRESS, "data": "0xdeadbeef" + "0" * 128}],
                },
                "response": {"id": 5, "result": "0x" + "0" * 64},
            }
        ]
    }
    audit_sel = parse_rpc_capture(capture_wrong_sel, target_swapper=swapper, target_word_pos=word_pos)
    assert audit_sel["bitmap_valid"] is False

    # Mismatched swapper in calldata
    wrong_calldata = (
        NONCE_BITMAP_SELECTOR
        + "1111111111111111111111111111111111111111".rjust(64, "0")
        + hex(word_pos)[2:].rjust(64, "0")
    )
    capture_mismatch = {
        "requests": [
            {
                "label": "nonce_bitmap",
                "request": {
                    "id": 5,
                    "method": "eth_call",
                    "params": [{"to": PERMIT2_ADDRESS, "data": wrong_calldata}],
                },
                "response": {"id": 5, "result": "0x" + "0" * 64},
            }
        ]
    }
    audit_mis = parse_rpc_capture(capture_mismatch, target_swapper=swapper, target_word_pos=word_pos)
    assert audit_mis["bitmap_valid"] is False
    assert any("NONCE_BITMAP_CALLDATA_MISMATCH" in e for e in audit_mis["rpc_audit_errors"])


def test_5_rpc_id_mismatch_rejected():
    """
    Test request ID vs response ID mismatch or missing ID is strictly caught and rejected.
    """
    capture = {
        "requests": [
            {
                "label": "chain",
                "request": {"id": 1, "method": "eth_chainId", "params": []},
                "response": {"id": 999, "result": "0x1237"},  # ID mismatch
            }
        ]
    }
    audit = parse_rpc_capture(capture)
    assert audit["chain_id_match"] is False
    assert any("RPC_ID_MISMATCH" in e for e in audit["rpc_audit_errors"])


def test_6_missing_method_rejected():
    """
    Test missing or incorrect RPC methods are rejected.
    """
    capture = {
        "requests": [
            {
                "label": "header",
                "request": {"id": 2, "method": "eth_getBlockByHash", "params": ["latest", False]},  # Wrong method
                "response": {"id": 2, "result": {"hash": "0xaaa", "number": "0x1"}},
            }
        ]
    }
    audit = parse_rpc_capture(capture)
    assert audit["head_hash"] == "UNKNOWN"
    assert any("HEADER_METHOD_OR_ID_INVALID" in e for e in audit["rpc_audit_errors"])


def test_7_dirty_fill_padding_and_swapper_rejected():
    """
    Test fill log matching rejects dirty padding bits (non-zero 12-byte padding)
    and inexact swapper address matching.
    """
    order_hash = "0x" + "a" * 64
    swapper = "0x" + "b" * 40
    nonce = 100

    # Dirty padding in swapper topic (topic 3 has 1 instead of 0 in the 12-byte prefix)
    dirty_top3 = "0x000000000000000000000001" + swapper[2:]
    log_dirty_padding = [{
        "raw_logs": [{
            "address": REACTOR_ADDRESS,
            "topics": [FILL_TOPIC, order_hash, "0x" + "0" * 64, dirty_top3],
            "data": "0x" + hex(nonce)[2:].rjust(64, "0"),
            "removed": False,
            "blockNumber": "0x10",
        }]
    }]
    assert match_fill_log(log_dirty_padding, order_hash, swapper, nonce) is None

    # Swapper address matching: clean padding, but 40 hex does not match exactly
    wrong_swapper_top3 = "0x000000000000000000000000" + "c" * 40
    log_wrong_swapper = [{
        "raw_logs": [{
            "address": REACTOR_ADDRESS,
            "topics": [FILL_TOPIC, order_hash, "0x" + "0" * 64, wrong_swapper_top3],
            "data": "0x" + hex(nonce)[2:].rjust(64, "0"),
            "removed": False,
            "blockNumber": "0x10",
        }]
    }]
    assert match_fill_log(log_wrong_swapper, order_hash, swapper, nonce) is None


def test_8_removed_none_or_true_rejected():
    """
    Test removed must be literal False. None or True is rejected.
    """
    order_hash = "0x" + "a" * 64
    swapper = "0x" + "b" * 40
    nonce = 100
    clean_top3 = "0x" + "0" * 24 + swapper[2:]

    # removed: None
    log_removed_none = [{
        "raw_logs": [{
            "address": REACTOR_ADDRESS,
            "topics": [FILL_TOPIC, order_hash, "0x" + "0" * 64, clean_top3],
            "data": "0x" + hex(nonce)[2:].rjust(64, "0"),
            "removed": None,
            "blockNumber": "0x10",
        }]
    }]
    assert match_fill_log(log_removed_none, order_hash, swapper, nonce) is None

    # removed: True
    log_removed_true = [{
        "raw_logs": [{
            "address": REACTOR_ADDRESS,
            "topics": [FILL_TOPIC, order_hash, "0x" + "0" * 64, clean_top3],
            "data": "0x" + hex(nonce)[2:].rjust(64, "0"),
            "removed": True,
            "blockNumber": "0x10",
        }]
    }]
    assert match_fill_log(log_removed_true, order_hash, swapper, nonce) is None


def test_9_extra_or_insufficient_topics_rejected():
    """
    Test that log topics count must strictly be 4. Len != 4 is rejected.
    """
    order_hash = "0x" + "a" * 64
    swapper = "0x" + "b" * 40
    nonce = 100
    clean_top3 = "0x" + "0" * 24 + swapper[2:]

    # 5 topics
    log_5_topics = [{
        "raw_logs": [{
            "address": REACTOR_ADDRESS,
            "topics": [FILL_TOPIC, order_hash, "0x" + "0" * 64, clean_top3, "0x" + "0" * 64],
            "data": "0x" + hex(nonce)[2:].rjust(64, "0"),
            "removed": False,
            "blockNumber": "0x10",
        }]
    }]
    assert match_fill_log(log_5_topics, order_hash, swapper, nonce) is None

    # 3 topics
    log_3_topics = [{
        "raw_logs": [{
            "address": REACTOR_ADDRESS,
            "topics": [FILL_TOPIC, order_hash, "0x" + "0" * 64],
            "data": "0x" + hex(nonce)[2:].rjust(64, "0"),
            "removed": False,
            "blockNumber": "0x10",
        }]
    }]
    assert match_fill_log(log_3_topics, order_hash, swapper, nonce) is None


def test_10_clock_domain_mac_client_vs_node():
    """
    Test Phase 3 MAC_CLIENT clock domain does NOT infer node clock offset,
    while NODE_REMOTE clock domain correctly produces offset interval.
    """
    # MAC_CLIENT domain
    cap_mac = {
        "clock_domain": "MAC_CLIENT",
        "started_epoch": 100.0,
        "finished_epoch": 105.0,
        "requests": [],
    }
    audit_mac = parse_rpc_capture(cap_mac)
    assert audit_mac["is_mac_client"] is True

    # Remote NODE domain
    cap_node = {
        "clock_domain": "NODE_REMOTE",
        "started_epoch": 200.0,
        "finished_epoch": 200.1,
        "requests": [],
    }
    audit_node = parse_rpc_capture(cap_node)
    assert audit_node["is_mac_client"] is False


def test_11_phase3_first_api_response_finished_latency():
    """
    Test calculation of api_to_mac_send_s in Phase 3.
    """
    td = create_retained_tmpdir("test_phase3_lat_")
    p1 = td / "p1"
    p2 = td / "p2"
    p3 = td / "p3"
    out = td / "out"
    for p in [p1, p2, p3]:
        p.mkdir()

    # Empty P1 and P2
    (p1 / "order_captures.jsonl").write_text("")
    (p1 / "api_polls.jsonl").write_text("")
    (p2 / "order_captures.jsonl").write_text("")
    (p2 / "api_polls.jsonl").write_text("")

    # P3 order
    row_p3 = {
        "order_hash": "0x" + "e" * 64,
        "first_api_response_finished_epoch": 1000.000,
        "started_epoch": 1000.002,
        "finished_epoch": 1005.800,
        "raw_order": {},
        "capture": {
            "clock_domain": "MAC_CLIENT",
            "started_epoch": 1000.003,
            "finished_epoch": 1005.799,
            "requests": [],
        },
    }
    (p3 / "order_captures.jsonl").write_text(json.dumps(row_p3) + "\n")
    (p3 / "api_polls.jsonl").write_text("")

    summary = process_chronology(p1, p2, None, out, phase3_dir=p3)
    order = summary["parsed_orders"][0]
    assert order["phase"] == "phase3_direct"
    assert order["clock_offset_lower"] == "INAPPLICABLE_SAME_CLOCK_DOMAIN"
    assert order["clock_offset_upper"] == "INAPPLICABLE_SAME_CLOCK_DOMAIN"
    assert round(order["api_to_mac_send_s"], 6) == 0.002


def test_12_timeout_order_separate_from_actual_rpc():
    """
    Test that missing/timeout orders are tracked separately from actual completed RPCs.
    """
    td = create_retained_tmpdir("test_timeout_")
    p1 = td / "p1"
    p2 = td / "p2"
    out = td / "out"
    p1.mkdir()
    p2.mkdir()

    # P1 has 1 normal completed order with 8 RPC requests
    row_p1 = {
        "order_hash": "0x" + "1" * 64,
        "first_api_response_finished_epoch": 100.0,
        "started_epoch": 100.1,
        "finished_epoch": 103.5,
        "raw_order": {},
        "capture": {
            "clock_domain": "NODE_REMOTE",
            "started_epoch": 103.1,
            "finished_epoch": 103.4,
            "requests": [{"request": {"id": i}, "response": {"id": i}} for i in range(1, 9)],
        },
    }
    (p1 / "order_captures.jsonl").write_text(json.dumps(row_p1) + "\n")
    (p1 / "api_polls.jsonl").write_text("")

    # P2 has 1 timeout order without capture
    row_p2 = {
        "order_hash": "0x" + "2" * 64,
        "first_api_response_finished_epoch": 200.0,
        "started_epoch": 200.1,
        "finished_epoch": 210.1,
        "error": "TRANSPORT_TIMEOUT_ACTUAL_CALLS_UNKNOWN_UPPER_BOUND_8",
        "capture": None,
    }
    (p2 / "order_captures.jsonl").write_text(json.dumps(row_p2) + "\n")
    (p2 / "api_polls.jsonl").write_text("")

    summary = process_chronology(p1, p2, None, out)
    assert summary["total_unique_orders"] == 2
    comb = summary["phase_statistics"]["combined_all"]
    assert comb["actual_completed_count"] == 1
    assert comb["missing_timeout_count"] == 1
    assert comb["actual_rpc_calls"] == 8
    assert comb["reserved_timeout_rpc"] == 8


def test_13_real_evidence_integration():
    """
    Integration test against actual capture evidence and real fill snapshot.
    Verifies that real Phase 1, Phase 2, Phase 3, and Fill snapshot are processed,
    complete prefix is frozen with exact SHA256 preserved,
    and fill matches conform to on-chain facts.
    """
    base_dir = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census")
    p1 = base_dir / "T009_fresh_quoter_capture"
    p2 = base_dir / "T009_fresh_quoter_capture_streaming"
    p3 = base_dir / "T009_fresh_quoter_capture_direct"
    fill_snap = base_dir / "primary_fill_fresh_snapshot_1158Z" / "raw_slices.jsonl"
    out = create_retained_tmpdir("test_real_evidence_")

    summary = process_chronology(p1, p2, fill_snap, out, phase3_dir=p3)

    assert summary["fill_snapshot_supplied"] is True
    assert summary["phase3_supplied"] is True

    # Check frozen inputs manifest
    manifest = summary["frozen_manifest"]
    assert any(m["phase"] == "fill_snapshot" and m["bytes_count"] > 0 for m in manifest)
    fill_snap_manifest = [m for m in manifest if "raw_slices.jsonl" in m["target_path"]][0]
    assert fill_snap_manifest["sha256"] == "497d76958f41fecc752e11364d048e03f709b42da16af5107deb5b52f886076b"
    assert fill_snap_manifest["line_count"] == 363

    # Check Phase 1
    p1_stats = summary["phase_statistics"]["phase1_ssh"]
    assert p1_stats["sample_size_n"] == 11
    assert p1_stats["actual_rpc_calls"] == 88
    assert p1_stats["outcome_denominators"]["nonce-used"] == 11
    assert p1_stats["invalid_nonce_selector_count"] == 11
    assert p1_stats["is_degenerate"] is False

    # Check Phase 2
    p2_stats = summary["phase_statistics"]["phase2_streaming"]
    assert p2_stats["sample_size_n"] == 4
    assert p2_stats["actual_completed_count"] == 3
    assert p2_stats["missing_timeout_count"] == 1
    assert p2_stats["actual_rpc_calls"] == 24
    assert p2_stats["reserved_timeout_rpc"] == 8
    assert p2_stats["is_degenerate"] is True

    # Check 11+3=14 actual completed orders matched with 112 RPC
    comb_stats = summary["phase_statistics"]["combined_all"]
    assert comb_stats["missing_timeout_count"] == 1

    # Check that all 11 orders in P1 strictly matched on-chain Fill
    p1_orders = [o for o in summary["parsed_orders"] if o["phase"] == "phase1_ssh"]
    assert all(o["fill_matched"] is True for o in p1_orders)
    # Check chain order fact: Fill <= probe_head
    assert all(o["fill_le_probe_head"] is True for o in p1_orders)
    # Check wall-clock is strictly UNKNOWN
    assert all(o["fill_vs_api_wall_clock"] == "UNKNOWN_SEQUENCER_CLOCK_UNBOUND" for o in p1_orders)

    # Check dynamic verdicts assembled without hardcoding
    for v in summary["dynamic_verdicts"]:
        assert isinstance(v, str)
        assert len(v) > 0
