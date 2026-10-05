# TEST_FIXTURE_ONLY
"""
tools/test_node_lat_compare.py -- Zero-network unit tests for tools/node_lat_compare.py.

Covers:
  1. percentile stats
  2. per-block delta computation
  3. B-cap exclusion
  4. consistency (onlyA / onlyB / sha mismatch)
  5. gap detection (node newHeads and feed sequence)
  6. DEGENERATE flag when n < 30
  7. --analyze-only round trip
  8. CLI --help and argument validation
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

import pytest

from tools.node_lat_compare import (
    DBA_P50_TARGET_MS,
    MIN_BLOCKS_FOR_SIGNIFICANCE,
    analyze_events,
    compute_payload_sha256,
    compute_stats,
    find_block_gaps,
    generate_report_markdown,
    load_addresses_filter,
    main,
    percentile,
    run_analyze_only,
)


# ---- 1. Percentile & compute_stats ----


def test_percentile_and_compute_stats_empty():
    st = compute_stats([])
    assert st["n"] == 0
    assert st["p50"] is None
    assert st["p90"] is None
    assert st["p99"] is None
    assert st["mean"] is None
    assert st["min"] is None
    assert st["max"] is None


def test_percentile_and_compute_stats_single():
    st = compute_stats([42.5])
    assert st["n"] == 1
    assert st["p50"] == 42.5
    assert st["p90"] == 42.5
    assert st["p99"] == 42.5
    assert st["mean"] == 42.5
    assert st["min"] == 42.5
    assert st["max"] == 42.5


def test_percentile_and_compute_stats_distribution():
    # 101 numbers from 0.0 to 100.0 inclusive
    values = [float(i) for i in range(101)]
    st = compute_stats(values)
    assert st["n"] == 101
    assert st["min"] == 0.0
    assert st["max"] == 100.0
    assert st["p50"] == 50.0
    assert st["p90"] == 90.0
    assert st["p99"] == 99.0
    assert st["mean"] == 50.0


# ---- 2. Per-block delta computation ----


def test_per_block_delta_computation():
    events: List[Dict[str, Any]] = [
        # Block 100: Feed, Node (2 logs), Chainstack -> valid comparison block
        # feed: 1.000s = 1_000_000_000 ns
        {"src": "feed", "block": 100, "recv_ns": 1_000_000_000, "recv_wall_ms": 1000},
        # Node log 1 arrives earlier (10ms after feed)
        {"src": "node", "block": 100, "recv_ns": 1_010_000_000, "recv_wall_ms": 1010,
         "tx_hash": "0xaaa", "log_index": 0, "payload_sha256": "sha1"},
        # Node log 2 arrives later (12ms after feed) -> firstA should remain 1_010_000_000
        {"src": "node", "block": 100, "recv_ns": 1_012_000_000, "recv_wall_ms": 1012,
         "tx_hash": "0xbbb", "log_index": 1, "payload_sha256": "sha2"},
        # Chainstack arrives 25ms after feed
        {"src": "chainstack", "block": 100, "recv_ns": 1_025_000_000, "recv_wall_ms": 1025,
         "tx_hash": "0xaaa", "log_index": 0, "payload_sha256": "sha1"},

        # Block 101: Chainstack arrives earlier than Node
        {"src": "feed", "block": 101, "recv_ns": 2_000_000_000, "recv_wall_ms": 2000},
        {"src": "node", "block": 101, "recv_ns": 2_030_000_000, "recv_wall_ms": 2030,
         "tx_hash": "0xccc", "log_index": 0, "payload_sha256": "sha3"},
        {"src": "chainstack", "block": 101, "recv_ns": 2_020_000_000, "recv_wall_ms": 2020,
         "tx_hash": "0xccc", "log_index": 0, "payload_sha256": "sha3"},

        # Block 102: Missing Chainstack -> excluded from per-block comparison
        {"src": "feed", "block": 102, "recv_ns": 3_000_000_000, "recv_wall_ms": 3000},
        {"src": "node", "block": 102, "recv_ns": 3_010_000_000, "recv_wall_ms": 3010,
         "tx_hash": "0xddd", "log_index": 0, "payload_sha256": "sha4"},

        # Block 103: Missing Feed -> excluded from per-block comparison
        {"src": "node", "block": 103, "recv_ns": 4_010_000_000, "recv_wall_ms": 4010,
         "tx_hash": "0xeee", "log_index": 0, "payload_sha256": "sha5"},
        {"src": "chainstack", "block": 103, "recv_ns": 4_020_000_000, "recv_wall_ms": 4020,
         "tx_hash": "0xeee", "log_index": 0, "payload_sha256": "sha5"},
    ]

    summary = analyze_events(events)
    pb = summary["per_block"]
    assert pb["evaluated_blocks_count"] == 2
    # In Block 100: firstA=1010ms, firstB=1025ms -> A strictly earlier
    # In Block 101: firstA=2030ms, firstB=2020ms -> B earlier
    assert pb["fraction_a_strictly_earlier"] == 0.5

    # Check Block 100: dA=10ms, dB=25ms, dBA=15ms
    # Check Block 101: dA=30ms, dB=20ms, dBA=-10ms
    assert pb["dA"]["n"] == 2
    assert pb["dA"]["min"] == 10.0
    assert pb["dA"]["max"] == 30.0
    assert pb["dA"]["mean"] == 20.0

    assert pb["dB"]["n"] == 2
    assert pb["dB"]["min"] == 20.0
    assert pb["dB"]["max"] == 25.0
    assert pb["dB"]["mean"] == 22.5

    assert pb["dBA"]["n"] == 2
    assert pb["dBA"]["min"] == -10.0
    assert pb["dBA"]["max"] == 15.0
    assert pb["dBA"]["mean"] == 2.5

    # Check per-log matched
    pl = summary["per_log_matched"]["delta_chainstack_minus_node"]
    # 0xaaa (idx 0): chainstack=1025ms, node=1010ms -> delta=+15ms
    # 0xccc (idx 0): chainstack=2020ms, node=2030ms -> delta=-10ms
    # 0xeee (idx 0): chainstack=4020ms, node=4010ms -> delta=+10ms
    assert pl["n"] == 3
    assert pl["min"] == -10.0
    assert pl["max"] == 15.0


# ---- 3. B-cap exclusion ----


def test_b_cap_exclusion():
    events: List[Dict[str, Any]] = []
    # Generate 50 blocks (100 to 149)
    for blk in range(100, 150):
        t_base = blk * 1_000_000_000
        events.append({"src": "feed", "block": blk, "recv_ns": t_base, "recv_wall_ms": 1000})
        events.append({"src": "node", "block": blk, "recv_ns": t_base + 10_000_000,
                       "recv_wall_ms": 1010, "tx_hash": f"0x{blk:x}", "log_index": 0, "payload_sha256": "h"})
        events.append({"src": "chainstack", "block": blk, "recv_ns": t_base + 25_000_000,
                       "recv_wall_ms": 1025, "tx_hash": f"0x{blk:x}", "log_index": 0, "payload_sha256": "h"})

    # Suppose B hit cap at block 120
    summary = analyze_events(events, b_cap_hit=True, lastblockB_or_cap=120)

    # Per-block evaluated must ONLY include blocks <= 120 (100..120 = 21 blocks)
    assert summary["per_block"]["evaluated_blocks_count"] == 21
    # Matched logs must only include blocks <= 120 (21 logs)
    assert summary["per_log_matched"]["delta_chainstack_minus_node"]["n"] == 21
    # Common window end must not exceed 120 - 5 = 115
    cw = summary["consistency"]["common_window"]
    assert cw is not None
    assert cw["end"] == 115


# ---- 4. Consistency: onlyA / onlyB / mismatch / removed ----


def test_consistency_window_and_mismatches():
    events: List[Dict[str, Any]] = []
    # Span blocks 100 to 140
    # Common window will be [100 + 5, 140 - 5] = [105, 135]
    for blk in range(100, 141):
        t_base = blk * 1_000_000_000
        events.append({"src": "feed", "block": blk, "recv_ns": t_base, "recv_wall_ms": 1000})

        # Base matched log for all blocks
        events.append({"src": "node", "block": blk, "recv_ns": t_base + 10_000_000,
                       "recv_wall_ms": 1010, "tx_hash": f"0xbase{blk}", "log_index": 0, "payload_sha256": "shabase"})
        events.append({"src": "chainstack", "block": blk, "recv_ns": t_base + 20_000_000,
                       "recv_wall_ms": 1020, "tx_hash": f"0xbase{blk}", "log_index": 0, "payload_sha256": "shabase"})

    # Case 1: Outside window (block 102) -> Only in node, but should NOT be counted in common window
    events.append({"src": "node", "block": 102, "recv_ns": 102 * 1_000_000_000 + 11_000_000,
                   "recv_wall_ms": 1011, "tx_hash": "0xoutside_node", "log_index": 1, "payload_sha256": "sha_out"})

    # Case 2: Inside window (block 110) -> Only in Node
    events.append({"src": "node", "block": 110, "recv_ns": 110 * 1_000_000_000 + 11_000_000,
                   "recv_wall_ms": 1011, "tx_hash": "0xonly_node", "log_index": 1, "payload_sha256": "sha_n",
                   "removed": True})

    # Case 3: Inside window (block 120) -> Only in Chainstack
    events.append({"src": "chainstack", "block": 120, "recv_ns": 120 * 1_000_000_000 + 21_000_000,
                   "recv_wall_ms": 1021, "tx_hash": "0xonly_cs", "log_index": 1, "payload_sha256": "sha_c",
                   "removed": True})

    # Case 4: Inside window (block 130) -> In both, but different payload_sha256
    events.append({"src": "node", "block": 130, "recv_ns": 130 * 1_000_000_000 + 11_000_000,
                   "recv_wall_ms": 1011, "tx_hash": "0xmismatch", "log_index": 1, "payload_sha256": "sha_node_version"})
    events.append({"src": "chainstack", "block": 130, "recv_ns": 130 * 1_000_000_000 + 21_000_000,
                   "recv_wall_ms": 1021, "tx_hash": "0xmismatch", "log_index": 1, "payload_sha256": "sha_cs_version"})

    summary = analyze_events(events)
    cons = summary["consistency"]
    assert cons["common_window"] == {"start": 105, "end": 135}

    assert cons["only_in_node_count"] == 1
    assert "110:0xonly_node:1" in cons["only_in_node_examples"]

    assert cons["only_in_chainstack_count"] == 1
    assert "120:0xonly_cs:1" in cons["only_in_chainstack_examples"]

    assert cons["sha_mismatch_count"] == 1
    assert "130:0xmismatch:1" in cons["sha_mismatch_examples"]

    # Check removed logs count across all events
    assert cons["removed_counts"]["node"] == 1
    assert cons["removed_counts"]["chainstack"] == 1


# ---- 5. Gap detection ----


def test_gap_detection():
    # Direct test of find_block_gaps
    assert find_block_gaps([]) == []
    assert find_block_gaps([10]) == []
    assert find_block_gaps([10, 11, 12, 13]) == []
    gaps = find_block_gaps([10, 12, 15, 16])
    assert gaps == [
        {"from": 11, "to": 11, "missing": 1},
        {"from": 13, "to": 14, "missing": 2},
    ]

    # Test via analyze_events
    events: List[Dict[str, Any]] = [
        {"src": "node_head", "block": 50, "recv_ns": 100, "recv_wall_ms": 100},
        {"src": "node_head", "block": 51, "recv_ns": 101, "recv_wall_ms": 101},
        {"src": "node_head", "block": 54, "recv_ns": 102, "recv_wall_ms": 102},  # gap 52..53

        {"src": "feed", "block": 100, "recv_ns": 200, "recv_wall_ms": 200},
        {"src": "feed", "block": 102, "recv_ns": 201, "recv_wall_ms": 201},  # gap 101
    ]
    summary = analyze_events(events)
    assert summary["consistency"]["node_head_gaps"] == [{"from": 52, "to": 53, "missing": 2}]
    assert summary["consistency"]["feed_sequence_gaps"] == [{"from": 101, "to": 101, "missing": 1}]


# ---- 6. DEGENERATE flag when n < 30 ----


def test_degenerate_flag_when_n_under_30():
    # Exactly 29 blocks (< MIN_BLOCKS_FOR_SIGNIFICANCE=30)
    events_29: List[Dict[str, Any]] = []
    for blk in range(29):
        events_29.append({"src": "feed", "block": blk, "recv_ns": blk * 1_000_000, "recv_wall_ms": 1000})
        # firstB - firstA = 50ms, would be PASS if n was >= 30
        events_29.append({"src": "node", "block": blk, "recv_ns": blk * 1_000_000 + 10_000_000, "recv_wall_ms": 1010})
        events_29.append({"src": "chainstack", "block": blk, "recv_ns": blk * 1_000_000 + 60_000_000, "recv_wall_ms": 1060})

    summary_29 = analyze_events(events_29)
    assert summary_29["verdict"]["result"] == "DEGENERATE"
    assert "n=29 < 30" in summary_29["verdict"]["detail"]

    report_29 = generate_report_markdown(summary_29)
    assert "Result: DEGENERATE" in report_29
    assert "Sample size n=29 < 30" in report_29

    # Now test with 30 blocks and PASS (dBA p50 = 50ms >= 10ms)
    events_30_pass = list(events_29)
    events_30_pass.extend([
        {"src": "feed", "block": 29, "recv_ns": 29 * 1_000_000, "recv_wall_ms": 1000},
        {"src": "node", "block": 29, "recv_ns": 29 * 1_000_000 + 10_000_000, "recv_wall_ms": 1010},
        {"src": "chainstack", "block": 29, "recv_ns": 29 * 1_000_000 + 60_000_000, "recv_wall_ms": 1060},
    ])
    summary_30_pass = analyze_events(events_30_pass)
    assert summary_30_pass["verdict"]["result"] == "PASS"
    assert ">= 10" in summary_30_pass["verdict"]["detail"]

    # Now test with 30 blocks and FAIL (dBA p50 = 5ms < 10ms)
    events_30_fail: List[Dict[str, Any]] = []
    for blk in range(30):
        events_30_fail.append({"src": "feed", "block": blk, "recv_ns": blk * 1_000_000, "recv_wall_ms": 1000})
        events_30_fail.append({"src": "node", "block": blk, "recv_ns": blk * 1_000_000 + 20_000_000, "recv_wall_ms": 1020})
        events_30_fail.append({"src": "chainstack", "block": blk, "recv_ns": blk * 1_000_000 + 25_000_000, "recv_wall_ms": 1025})

    summary_30_fail = analyze_events(events_30_fail)
    assert summary_30_fail["verdict"]["result"] == "FAIL"
    assert "< 10" in summary_30_fail["verdict"]["detail"]


# ---- 7. --analyze-only round trip ----


def test_analyze_only_round_trip(tmp_path: Path):
    events_file = tmp_path / "events.jsonl"
    events: List[Dict[str, Any]] = []
    for blk in range(35):
        t_base = blk * 1_000_000_000
        events.append({"src": "feed", "block": blk, "recv_ns": t_base, "recv_wall_ms": 1000})
        events.append({"src": "node", "block": blk, "recv_ns": t_base + 10_000_000, "recv_wall_ms": 1010,
                       "tx_hash": f"0xtx{blk}", "log_index": 0, "payload_sha256": "abc"})
        events.append({"src": "chainstack", "block": blk, "recv_ns": t_base + 30_000_000, "recv_wall_ms": 1030,
                       "tx_hash": f"0xtx{blk}", "log_index": 0, "payload_sha256": "abc"})
        events.append({"src": "node_head", "block": blk, "recv_ns": t_base + 5_000_000, "recv_wall_ms": 1005})

    with open(events_file, "w", encoding="utf-8") as f:
        for ev in events:
            f.write(json.dumps(ev) + "\n")

    out_dir = tmp_path / "analysis_out"
    run_analyze_only(events_file, out_dir=out_dir)

    summary_path = out_dir / "summary.json"
    report_path = out_dir / "REPORT.md"
    assert summary_path.is_file()
    assert report_path.is_file()

    with open(summary_path, "r", encoding="utf-8") as f:
        summary_loaded = json.load(f)

    assert summary_loaded["per_block"]["evaluated_blocks_count"] == 35
    assert summary_loaded["verdict"]["result"] == "PASS"

    report_text = report_path.read_text(encoding="utf-8")
    assert "Result: PASS" in report_text
    assert "| dA (firstA - feed) |" in report_text
    assert "| B_recv - A_recv |" in report_text


# ---- 8. CLI --help and argument validation ----


def test_cli_help():
    with pytest.raises(SystemExit) as exc_info:
        main(["--help"])
    assert exc_info.value.code == 0


def test_addresses_file_validation(tmp_path: Path):
    # Valid file with 2 addresses
    valid_file = tmp_path / "valid_addrs.json"
    valid_file.write_text(json.dumps(["0x1111111111111111111111111111111111111111", "0x2222222222222222222222222222222222222222"]), encoding="utf-8")
    res = load_addresses_filter(valid_file)
    assert len(res) == 2
    assert res[0] == "0x1111111111111111111111111111111111111111"

    # Exceeding 1000 addresses
    oversized_file = tmp_path / "oversized.json"
    oversized_file.write_text(json.dumps([f"0x{i:040x}" for i in range(1001)]), encoding="utf-8")
    with pytest.raises(ValueError, match="exceeds limit of 1000"):
        load_addresses_filter(oversized_file)

    # Invalid address format
    invalid_file = tmp_path / "invalid.json"
    invalid_file.write_text(json.dumps(["not_a_hex_address"]), encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid address format"):
        load_addresses_filter(invalid_file)


def test_compute_payload_sha256():
    log1 = {
        "address": "0xABCDEF",
        "topics": ["0x1111", "0x2222"],
        "data": "0x3333",
    }
    log2 = {
        "address": "0xabcdef",
        "topics": ["0x1111", "0x2222"],
        "data": "0x3333",
    }
    # Lowercase should make sha256 equal
    assert compute_payload_sha256(log1) == compute_payload_sha256(log2)

    log3 = {
        "address": "0xabcdef",
        "topics": ["0x1111", "0x2222"],
        "data": "0x4444",
    }
    assert compute_payload_sha256(log1) != compute_payload_sha256(log3)


def test_load_chainstack_ws_url(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from tools.node_lat_compare import load_chainstack_ws_url

    # Case 1: Missing env and file
    monkeypatch.delenv("RH_SHADOW_RPC_WS_URL", raising=False)
    monkeypatch.delenv("RH_SHADOW_RPC_HTTP_URL", raising=False)
    with pytest.raises(RuntimeError, match="Missing Endpoint B WebSocket URL"):
        load_chainstack_ws_url(None)

    # Case 2: From secrets file
    sec_file = tmp_path / "secrets.env"
    sec_file.write_text("RH_SHADOW_RPC_WS_URL=wss://fake-chainstack.example.com\n", encoding="utf-8")
    loaded = load_chainstack_ws_url(sec_file)
    assert loaded == "wss://fake-chainstack.example.com"

    # Case 3: From environment variable
    monkeypatch.setenv("RH_SHADOW_RPC_WS_URL", "wss://env-chainstack.example.com")
    assert load_chainstack_ws_url(None) == "wss://env-chainstack.example.com"


def test_main_cli_validation(tmp_path: Path):
    # Non-empty output dir
    out_dir = tmp_path / "non_empty_out"
    out_dir.mkdir()
    (out_dir / "existing.txt").write_text("already here", encoding="utf-8")

    addr_file = tmp_path / "addrs.json"
    addr_file.write_text(json.dumps(["0x1234567890123456789012345678901234567890"]), encoding="utf-8")

    with pytest.raises(SystemExit, match="is not empty"):
        main([
            "--node-ws-url", "ws://127.0.0.1:8548",
            "--addresses-file", str(addr_file),
            "--out", str(out_dir),
        ])

    # Missing required live arguments
    with pytest.raises(SystemExit):
        main(["--node-ws-url", "ws://127.0.0.1:8548"])  # missing addresses-file and out

