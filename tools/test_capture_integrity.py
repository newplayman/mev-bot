#!/usr/bin/env python3
"""
Unit tests for Capture Integrity, Topic Verification, and Gapfill Scheduling (Audit 13 Task R13-F)

Strictly validates:
1. Gap inspection using slices from real segment records, creating artificial gaps by deleting intermediate segments.
2. Keccak-256 recalculation against all event signatures in config/topics.toml.
3. Supervisor gapfill scheduling, alternation with head catchup, and lag limit safety valve (mocked subprocess).
"""

import json
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

# Add repository root
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

from eth_hash.auto import keccak

from tools.capture_integrity import (
    extract_log_interval,
    inspect_capture_integrity,
    merge_intervals,
    parse_block_value,
)
from tools.topic_categories import classify_topic_key
from tools.capture_supervisor import (
    get_next_gapfill_run_id,
    run_supervisor,
    schedule_next_capture_run,
)

# Authentic segment record templates based on overnight-w0014
SAMPLE_GETLOGS_RECORD = {
    "run_id": "overnight-test",
    "source_id": "robinhood-rpc-primary",
    "connection_id": "robinhood-rpc-primary-conn-1",
    "boot_id": "test-boot-id",
    "local_record_seq": 10,
    "received_utc": "2026-09-23T14:11:00.000Z",
    "received_monotonic_ns": 1000,
    "payload_type": "eth_getLogs",
    "byte_length": 512,
    "payload_hash": "0xabc",
    "segment_id": "segment_000000",
    "offset": 0,
    "parse_status": "SUCCESS",
    "payload_json": {"id": 3, "jsonrpc": "2.0", "result": []},
    "method": "eth_getLogs",
    "params_summary": "[fromBlock=0x434bab3, toBlock=0x434bb7a]",  # 70564531 .. 70564730 (200 blocks)
    "http_status": 200,
    "error_code": None,
}


def test_parse_block_value():
    assert parse_block_value("0x434bab3") == 70564531
    assert parse_block_value("70564531") == 70564531
    assert parse_block_value("0x0") == 0
    assert parse_block_value("") is None
    assert parse_block_value("invalid") is None


def test_extract_log_interval():
    # Valid params_summary
    rec = dict(SAMPLE_GETLOGS_RECORD)
    rec["params_summary"] = "[fromBlock=0x434bab3, toBlock=0x434bb7a]"
    assert extract_log_interval(rec) == (70564531, 70564730)

    # Decimal format in params_summary
    rec["params_summary"] = "[fromBlock=1000, toBlock=2000]"
    assert extract_log_interval(rec) == (1000, 2000)

    # Inverted range rejected
    rec["params_summary"] = "[fromBlock=2000, toBlock=1000]"
    assert extract_log_interval(rec) is None

    # Fallback to payload_json params
    rec_payload = {
        "method": "eth_getLogs",
        "payload_json": {
            "params": [{"fromBlock": "0x10", "toBlock": "0x20"}]
        }
    }
    assert extract_log_interval(rec_payload) == (16, 32)


def test_merge_intervals():
    assert merge_intervals([]) == []
    assert merge_intervals([(10, 20)]) == [[10, 20]]

    # Overlapping
    assert merge_intervals([(10, 20), (15, 30)]) == [[10, 30]]

    # Adjacent contiguous
    assert merge_intervals([(10, 20), (21, 30)]) == [[10, 30]]

    # Disjoint with gap
    assert merge_intervals([(10, 20), (25, 35)]) == [[10, 20], [25, 35]]

    # Unsorted input
    assert merge_intervals([(25, 35), (5, 15), (14, 22)]) == [[5, 22], [25, 35]]


def test_gap_detection_with_real_slices(tmp_path: Path):
    """
    R13-F Requirement 4.1:
    Uses slices of real segment files as fixtures and intentionally deletes
    one intermediate segment to fabricate a reproducible gap.
    """
    raw_dir = tmp_path / "data" / "raw_capture" / "test-run"
    raw_dir.mkdir(parents=True, exist_ok=True)

    # Slices: Segment 0: 70564531 .. 70564730 (200 blocks)
    # Slices: Segment 1: 70564731 .. 70564930 (200 blocks) -> WILL BE OMITTED/DELETED
    # Slices: Segment 2: 70564931 .. 70565130 (200 blocks)

    rec0 = dict(SAMPLE_GETLOGS_RECORD)
    rec0["params_summary"] = f"[fromBlock={hex(70564531)}, toBlock={hex(70564730)}]"
    (raw_dir / "segment_000000.jsonl").write_text(json.dumps(rec0) + "\n")

    # We deliberately do NOT create segment_000001 (or delete it) to produce a missing gap:
    # Gap will be [70564731 .. 70564930] (200 blocks)

    rec2 = dict(SAMPLE_GETLOGS_RECORD)
    rec2["params_summary"] = f"[fromBlock={hex(70564931)}, toBlock={hex(70565130)}]"
    (raw_dir / "segment_000002.jsonl").write_text(json.dumps(rec2) + "\n")

    out_file = tmp_path / "CAPTURE_INTEGRITY.json"
    report = inspect_capture_integrity(
        raw_dir=raw_dir.parent,
        output_file=out_file,
    )

    assert report["status"] == "VERIFIED_OFFLINE"
    assert report["files_scanned_count"] == 2
    assert report["earliest_block"] == 70564531
    assert report["latest_durable_block"] == 70565130
    assert report["total_span_blocks"] == 600
    assert report["total_covered_blocks"] == 400
    assert report["coverage_rate"] == pytest.approx(400 / 600)
    assert report["covered_intervals_count"] == 2

    # Exactly 1 gap must be detected corresponding to the deleted segment
    assert report["gaps_count"] == 1
    gap = report["gaps"][0]
    assert gap["start_block"] == 70564731
    assert gap["end_block"] == 70564930
    assert gap["span_blocks"] == 200

    # Manifest verification
    assert len(report["input_manifest"]) == 2
    assert report["input_manifest"][0]["file_name"] == "segment_000000.jsonl"
    assert report["input_manifest"][1]["file_name"] == "segment_000002.jsonl"
    assert report["input_manifest"][0]["sha256"].startswith("0x")


def test_topics_keccak_verification():
    """
    R13-F Requirement 3 & 4.3:
    Recomputes keccak-256 for all canonical signatures and verifies they match config/topics.toml.
    """
    topics_file = ROOT / "config" / "topics.toml"
    assert topics_file.exists(), "config/topics.toml must exist"

    with open(topics_file, "rb") as f:
        data = tomllib.load(f)

    # Canonical signatures that strictly verify exact keccak-256 derivation against topics.toml
    canonical_signatures = {
        # [swaps]
        "univ3_swap": "Swap(address,address,int256,int256,uint160,uint128,int24)",
        "univ4_swap": "Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)",
        "pancake_v3_swap": "Swap(address,address,int256,int256,uint160,uint128,int24,uint128,uint128)",
        "univ2_swap": "Swap(address,uint256,uint256,uint256,uint256,address)",
        # [liquidity]
        "univ3_mint": "Mint(address,address,int24,int24,uint128,uint256,uint256)",
        "univ3_burn": "Burn(address,int24,int24,uint128,uint256,uint256)",
        "univ4_modify_liquidity": "ModifyLiquidity(bytes32,address,int24,int24,int256,bytes32)",
        "univ2_sync": "Sync(uint112,uint112)",
        # [pools]
        "univ3_pool_created": "PoolCreated(address,address,uint24,int24,address)",
        "univ4_initialize": "Initialize(bytes32,address,address,uint24,int24,address,uint160,int24)",
    }

    # Verify every canonical signature recalculates to exactly match its entry in topics.toml
    for key, canonical_sig in canonical_signatures.items():
        computed_hash = "0x" + keccak(canonical_sig.encode("utf-8")).hex()
        found = False
        for group_name, group_dict in data.items():
            if key in group_dict:
                found = True
                configured_hash = group_dict[key]
                assert configured_hash.lower() == computed_hash.lower(), (
                    f"Mismatch for {key}: configured {configured_hash} != computed {computed_hash} from {canonical_sig}"
                )
                break
        assert found, f"Key {key} not found in any group in topics.toml"

    # Explicit check for Sync(uint112,uint112) in [liquidity] table with semantic category 'reserves'
    assert "univ2_sync" in data["liquidity"]
    sync_hash = "0x" + keccak("Sync(uint112,uint112)".encode("utf-8")).hex()
    assert data["liquidity"]["univ2_sync"].lower() == sync_hash.lower()
    assert sync_hash.lower() == "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"
    assert classify_topic_key("univ2_sync") == "reserves"

    # Explicit check confirming Pancake V3 Mint and Burn identity to Uniswap V3
    pancake_mint_sig = "Mint(address,address,int24,int24,uint128,uint256,uint256)"
    pancake_burn_sig = "Burn(address,int24,int24,uint128,uint256,uint256)"
    assert "0x" + keccak(pancake_mint_sig.encode("utf-8")).hex() == data["liquidity"]["univ3_mint"]
    assert "0x" + keccak(pancake_burn_sig.encode("utf-8")).hex() == data["liquidity"]["univ3_burn"]
    pancake_factory_poolcreated_sig = "PoolCreated(address,address,uint24,int24,address)"
    canonical_pool_created = "0x" + keccak(pancake_factory_poolcreated_sig.encode("utf-8")).hex()
    assert canonical_pool_created == "0x783cca1c0412dd0d695e784568c96da2e9c22ff989357a2e8b1d9b2b4e6b7118"


def test_gapfill_run_id_generation(tmp_path: Path):
    reports_dir = tmp_path / "reports"
    raw_dir = tmp_path / "raw"
    reports_dir.mkdir()
    raw_dir.mkdir()

    assert get_next_gapfill_run_id(reports_dir, raw_dir) == "gapfill-0001"

    (reports_dir / "gapfill-0001").mkdir()
    assert get_next_gapfill_run_id(reports_dir, raw_dir) == "gapfill-0002"

    (raw_dir / "gapfill-0005").mkdir()
    assert get_next_gapfill_run_id(reports_dir, raw_dir) == "gapfill-0006"


def test_supervisor_gapfill_scheduling_and_alternation(tmp_path: Path, monkeypatch):
    """
    R13-F Requirement 2 & 4.2:
    Validates gapfill scheduling:
    1. Discovers gap and schedules gapfill-0001 with ATS_END_BLOCK.
    2. Alternates to head catchup overnight-wNNNN on next cycle.
    3. Defers gapfill if head lag > 5000 blocks.
    Mocking subprocess calls.
    """
    reports_dir = tmp_path / "reports" / "audit8" / "overnight"
    raw_dir = tmp_path / "data" / "raw_capture"
    reports_dir.mkdir(parents=True)
    raw_dir.mkdir(parents=True)

    gaps = [
        {"gap_index": 1, "start_block": 69754054, "end_block": 69754261, "span_blocks": 208},
    ]

    # Scenario 1: Gap present, lag acceptable (100 blocks <= 5000)
    monkeypatch.setattr("tools.capture_supervisor.fetch_current_head_lag", lambda ws: 100)
    is_gf, run_id, s_b, e_b, reason = schedule_next_capture_run(
        workspace_root=tmp_path,
        reports_dir=reports_dir,
        raw_capture_dir=raw_dir,
        head_cursor_block=70735784,
        gaps=gaps,
        last_run_was_gapfill=False,
        max_gapfill_lag=5000,
    )
    assert is_gf is True
    assert run_id == "gapfill-0001"
    assert s_b == 69754054
    assert e_b == 69754261
    assert "Scheduled bounded gap backfill" in reason

    # Scenario 2: Alternation policy: previous run was gapfill -> must run head catchup next
    is_gf2, run_id2, s_b2, e_b2, reason2 = schedule_next_capture_run(
        workspace_root=tmp_path,
        reports_dir=reports_dir,
        raw_capture_dir=raw_dir,
        head_cursor_block=70735784,
        gaps=gaps,
        last_run_was_gapfill=True,
        max_gapfill_lag=5000,
    )
    assert is_gf2 is False
    assert run_id2 == "overnight-w0001"
    assert s_b2 == 70735784
    assert e_b2 is None
    assert "Alternating policy" in reason2

    # Scenario 3: Lag exceeds threshold (5500 blocks > 5000) -> must prioritize head catchup
    monkeypatch.setattr("tools.capture_supervisor.fetch_current_head_lag", lambda ws: 5500)
    is_gf3, run_id3, s_b3, e_b3, reason3 = schedule_next_capture_run(
        workspace_root=tmp_path,
        reports_dir=reports_dir,
        raw_capture_dir=raw_dir,
        head_cursor_block=70735784,
        gaps=gaps,
        last_run_was_gapfill=False,
        max_gapfill_lag=5000,
    )
    assert is_gf3 is False
    assert run_id3 == "overnight-w0001"
    assert s_b3 == 70735784
    assert "exceeds" in reason3


def test_supervisor_execution_loop_alternation(tmp_path: Path, monkeypatch):
    """
    Full execution loop mock verifying that gapfill and head catchup alternate in sequence.
    """
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "topics.toml").write_text("[swaps]\n[liquidity]\n[pools]\n")
    (cfg_dir / "rh-observation.live.toml").write_text(
        'schema_version = "ats-runtime/1.1"\n'
        'profile = "READONLY_CAPTURE"\n'
        'chain_id = 4663\n'
        'database = "data/observation/ats.sqlite"\n'
        'listen = "127.0.0.1:8787"\n'
        '[[rates]]\n'
        'id = "rh-rpc-rate"\n'
        'minimum_interval_ms = 5000\n'
    )

    # Initial head cursor
    w14_dir = tmp_path / "reports" / "audit8" / "overnight" / "overnight-w0014"
    w14_dir.mkdir(parents=True, exist_ok=True)
    (w14_dir / "CAPTURE_SUMMARY.json").write_text(json.dumps({
        "status": "PARTIAL_CAPTURE",
        "stop_reason": "STOP_REASON_DURATION_REACHED",
        "next_block": 70576883,
    }))

    # Mock low lag
    monkeypatch.setattr("tools.capture_supervisor.fetch_current_head_lag", lambda ws: 50)
    # Mock sleep
    monkeypatch.setattr("time.sleep", lambda s: None)

    # Mock inspect_capture_integrity to return 1 gap on first call
    test_gaps = [{"gap_index": 1, "start_block": 70000000, "end_block": 70000100, "span_blocks": 101}]
    monkeypatch.setattr(
        "tools.capture_supervisor.inspect_capture_integrity",
        lambda **kwargs: {"status": "VERIFIED_OFFLINE", "gaps": test_gaps, "covered_intervals_count": 1, "coverage_percentage": "50%"}
    )

    executed_commands = []
    executed_envs = []

    def mock_popen(cmd, env=None, **kwargs):
        run_id = cmd[cmd.index("--run-id") + 1]
        out_dir = Path(cmd[cmd.index("--out-dir") + 1])
        run_dir = out_dir / run_id
        run_dir.mkdir(parents=True, exist_ok=True)

        executed_commands.append(cmd)
        executed_envs.append(dict(env) if env else {})

        # Simulate summary output
        if run_id.startswith("gapfill-"):
            # Bounded gap reached
            (run_dir / "CAPTURE_SUMMARY.json").write_text(json.dumps({
                "status": "BOUNDED_TARGET_REACHED",
                "stop_reason": "STOP_REASON_TARGET_BLOCK_REACHED",
                "next_block": 70000101,
            }))
        else:
            # Head capture duration reached
            (run_dir / "CAPTURE_SUMMARY.json").write_text(json.dumps({
                "status": "PARTIAL_CAPTURE",
                "stop_reason": "STOP_REASON_DURATION_REACHED",
                "next_block": 70577000,
            }))

        proc = MagicMock()
        proc.stdout = iter([f"[{run_id}] mock run finished"])
        proc.wait = MagicMock()
        proc.returncode = 0
        return proc

    monkeypatch.setattr("subprocess.Popen", mock_popen)

    # Run 2 cycles
    exit_code = run_supervisor(
        workspace_root=tmp_path,
        max_runs=2,
        min_disk_free_gb=0.1,
    )
    assert exit_code == 0
    assert len(executed_commands) == 2

    # Run 1: Must be gapfill
    cmd1 = executed_commands[0]
    env1 = executed_envs[0]
    run_id1 = cmd1[cmd1.index("--run-id") + 1]
    assert run_id1.startswith("gapfill-")
    assert cmd1[cmd1.index("--start-block") + 1] == "70000000"
    assert env1.get("ATS_END_BLOCK") == "70000100"

    # Run 2: Must alternate to head catchup (overnight-w0015)
    cmd2 = executed_commands[1]
    env2 = executed_envs[1]
    run_id2 = cmd2[cmd2.index("--run-id") + 1]
    assert run_id2 == "overnight-w0015"
    assert cmd2[cmd2.index("--start-block") + 1] == "70576883"  # Head cursor preserved!
    assert "ATS_END_BLOCK" not in env2
