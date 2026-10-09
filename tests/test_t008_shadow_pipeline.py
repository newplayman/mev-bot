#!/usr/bin/env python3
"""Comprehensive meaningful test suite for T008 sequential shadow pipeline supervisor,
fill-sim dedup engine, safe own stop, and stage bundle packaging."""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import tarfile
import time
import pytest

from tools.chain_census.t008_shadow_fillsim import (
    BoundedFillSimulator,
    GuardedRpc,
    validate_rpc_url_not_bare_8547,
    validate_ws_url,
    check_disk_usage_pct,
)
from tools.chain_census.t008_shadow_pipeline_supervisor import (
    PipelineSupervisor,
    sanitize_env,
    build_engine_argv,
    audit_engine_argv,
    validate_nodeonly_health_payload,
)
from tools.chain_census.t007_own_stop import (
    MockTestProcessIdentityReader,
)
from tools.chain_census.t008_stage_bundle import (
    build_pipeline_bundle,
    sha256_file,
)


@pytest.fixture
def test_dir(tmp_path: pathlib.Path) -> pathlib.Path:
    d = tmp_path / "t008_test_env"
    d.mkdir(parents=True, exist_ok=True)
    return d


def test_sanitize_env() -> None:
    dirty = {
        "PATH": "/usr/bin",
        "PRIVATE_KEY": "0xdeadbeef",
        "ETH_KEY_STORE": "/path/to/key",
        "SIGNER_SECRET": "secret123",
        "RH_LIVE_ARMED": "1",
        "LIVE_STOP": "0",
        "SAFE_VAR": "keep_me",
    }
    clean = sanitize_env(dirty)
    assert "SAFE_VAR" in clean
    assert "PATH" in clean
    assert "PRIVATE_KEY" not in clean
    assert "ETH_KEY_STORE" not in clean
    assert "SIGNER_SECRET" not in clean
    assert "RH_LIVE_ARMED" not in clean
    assert "LIVE_STOP" not in clean


def test_banned_endpoints_and_bare_8547_rejection() -> None:
    # Bare port 8547 rejection
    with pytest.raises(ValueError, match="BARE_PORT_8547_REFUSED"):
        validate_rpc_url_not_bare_8547("http://127.0.0.1:8547")

    # Banned official feed domains in RPC URL
    with pytest.raises(ValueError, match="BANNED_ENDPOINT_REJECTED"):
        validate_rpc_url_not_bare_8547("http://feed.mainnet.chain.robinhood.com:18600")

    # Banned official feed domains in WS URL
    with pytest.raises(ValueError, match="BANNED_ENDPOINT_REJECTED"):
        validate_ws_url("ws://robinhood.com:8548")


def test_expired_deadline_rejection(test_dir: pathlib.Path) -> None:
    # Attempting to reuse expired legacy deadline 1791453368.8508523 must raise ValueError
    targets_dir = test_dir / "targets"
    targets_dir.mkdir()
    (targets_dir / "targets_manifest.json").write_text("{}", encoding="utf-8")

    with pytest.raises(ValueError, match="EXPIRED_HARD_CEILING_REJECTED"):
        PipelineSupervisor(
            work_dir=test_dir / "work",
            targets_base_dir=targets_dir,
            hard_ceiling_epoch=1791453368.8508523,
        )


def test_dynamic_deadline_calculation(test_dir: pathlib.Path) -> None:
    targets_dir = test_dir / "targets"
    targets_dir.mkdir()
    (targets_dir / "targets_manifest.json").write_text("{}", encoding="utf-8")

    sup = PipelineSupervisor(
        work_dir=test_dir / "work",
        targets_base_dir=targets_dir,
        duration_per_target_s=3600.0,
        startup_margin_per_target_s=600.0,
        hard_ceiling_epoch=None,
    )
    # 5 targets * 4200s + 3600s buffer = 24600s minimum
    remaining = sup.hard_ceiling_epoch - sup.start_wall
    assert remaining >= 24000.0


def test_p4_window_and_disk_guard(test_dir: pathlib.Path) -> None:
    p4 = test_dir / "P4_WINDOW"
    p4.write_text("ACTIVE", encoding="utf-8")

    targets_dir = test_dir / "targets"
    targets_dir.mkdir()
    (targets_dir / "targets_manifest.json").write_text("{}", encoding="utf-8")

    sup = PipelineSupervisor(
        work_dir=test_dir / "work",
        targets_base_dir=targets_dir,
        p4_path=p4,
        mock_mode=True,
    )
    passed, reason = sup.check_guardrails()
    assert passed is False
    assert "P4_WINDOW_EXISTS" in reason

    # Test disk guard
    os.environ["MOCK_DISK_USAGE_PCT"] = "89.5"
    try:
        sup_no_p4 = PipelineSupervisor(
            work_dir=test_dir / "work_disk",
            targets_base_dir=targets_dir,
            p4_path=test_dir / "NO_P4",
            mock_mode=True,
        )
        passed_disk, reason_disk = sup_no_p4.check_guardrails()
        assert passed_disk is False
        assert "ROOT_DISK_GT_85" in reason_disk
    finally:
        os.environ.pop("MOCK_DISK_USAGE_PCT", None)


def test_safe_own_stop_tuple_mismatch_blocks_signal(test_dir: pathlib.Path) -> None:
    """Verify that process identity reader blocks signals when OS starttime has drifted."""
    os.environ["MOCK_DISK_USAGE_PCT"] = "50.0"
    try:
        mock_reader = MockTestProcessIdentityReader(boot_id="boot-test-1")
        # Simulate a target process registered with PID 12345 and starttime 1000
        mock_reader.processes[12345] = {
            "pid": 12345,
            "role": "engine",
            "starttime_ticks": 1000,
            "os_starttime_raw": 1000,
            "boot_id": "boot-test-1",
            "cmdline": ["fake_engine"],
            "cwd": str(test_dir),
            "exe": sys.executable,
            "alive": True,
        }

        sup = PipelineSupervisor(
            work_dir=test_dir / "work_tuple",
            targets_base_dir=test_dir,
            identity_reader=mock_reader,
            mock_mode=True,
        )

        # Register active child with original frozen tuple
        fake_popen = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(1)"])
        sup.active_children["engine_test"] = {
            "pid": 12345,
            "popen": fake_popen,
            "label": "engine_test",
            "tuple": {"pid": 12345, "os_starttime_raw": 1000, "boot_id": "boot-test-1"},
            "log_f": open(os.devnull, "wb"),
        }

        # Now simulate that PID 12345 was killed and reused by another process with starttime 2000!
        mock_reader.processes[12345]["os_starttime_raw"] = 2000

        # Stop child must REFUSE to send signal!
        sup.stop_child_safe("engine_test")
        fake_popen.kill()
        fake_popen.wait()

        # Verify zero signals sent to PID 12345
        signals_sent = [s for s in mock_reader.signals_dispatched if s["pid"] == 12345]
        assert len(signals_sent) == 0, f"Expected 0 signals, but sent: {signals_sent}"
    finally:
        os.environ.pop("MOCK_DISK_USAGE_PCT", None)


def test_fillsim_q1_q2_dedup_and_unknown_net(test_dir: pathlib.Path) -> None:
    events_file = test_dir / "fillsim_events.jsonl"
    heartbeat_file = test_dir / "heartbeat.json"

    sim = BoundedFillSimulator(
        target_id="T018_ROUTE_1",
        candidates_source=test_dir / "cand.jsonl",
        output_file=events_file,
        heartbeat_file=heartbeat_file,
        duration_s=60.0,
        is_synthetic=True,
    )

    # First candidate: quote_block 100, offset q1
    row = {
        "candidate_seq": 1,
        "quote_block": 100,
        "calldata": "0x12345678",
        "executor_address": "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d",
        "owner_address": "0x25fdb76eb2208a6f03231ef3fc8076cabd316726",
        "gross_usd": 2.50,
    }
    res1 = sim.simulate_candidate(row, "q1")
    assert res1["is_duplicate"] is False
    assert res1["gross_usd"] == 2.50
    assert res1["net_profit_usd"] is None
    assert res1["net_status"] == "UNKNOWN"

    # Second candidate: SAME quote_block 100, candidate_seq 1, offset q2 (mutually exclusive)
    res2 = sim.simulate_candidate(row, "q2")
    assert res2["is_duplicate"] is True
    assert res2["receipt_status"] == "DEDUPLICATED_MUTUALLY_EXCLUSIVE"
    # Gross profit must be forced to 0.0 for duplicate!
    assert res2["gross_usd"] == 0.0
    assert res2["net_profit_usd"] is None
    assert res2["net_status"] == "DEDUPLICATED_EXCLUDED"

    summary = sim.finalize_summary()
    assert summary["total_candidates_seen"] == 2
    assert summary["unique_events_count"] == 1
    assert summary["dedup_excluded_count"] == 1
    # Degenerate: n=2 < 5
    assert summary["is_degenerate"] is True
    assert "DEGENERATE" in summary["degenerate_reason"]
    assert "DEGENERATE" in summary["dynamic_verdict"]


def test_fillsim_bad_input_and_missing_raw_quote(test_dir: pathlib.Path) -> None:
    events_file = test_dir / "bad_events.jsonl"
    heartbeat_file = test_dir / "bad_hb.json"

    sim = BoundedFillSimulator(
        target_id="T018_ROUTE_2",
        candidates_source=test_dir / "cand.jsonl",
        output_file=events_file,
        heartbeat_file=heartbeat_file,
        duration_s=60.0,
        is_synthetic=True,
    )

    # Missing raw quote / empty calldata
    bad_row_no_calldata = {"candidate_seq": 10, "quote_block": 200, "calldata": ""}
    res_bad1 = sim.simulate_candidate(bad_row_no_calldata, "q1")
    assert res_bad1["outcome"] == "MISSING_RAW_QUOTE_OR_INVALID_CALLDATA"

    # Unknown executor
    bad_row_wrong_exec = {
        "candidate_seq": 11,
        "quote_block": 200,
        "calldata": "0x12345678",
        "executor_address": "0x0000000000000000000000000000000000000001",
    }
    res_bad2 = sim.simulate_candidate(bad_row_wrong_exec, "q1")
    assert res_bad2["outcome"] == "UNKNOWN_EXECUTOR_IDENTITY"


def test_supervisor_e2e_sequential_observation(test_dir: pathlib.Path) -> None:
    """E2E test: fake engine streams candidates, supervisor continuously observes without immediate exit."""
    os.environ["MOCK_DISK_USAGE_PCT"] = "50.0"
    try:
        targets_base = test_dir / "targets"
        targets_base.mkdir()
        (targets_base / "targets_manifest.json").write_text("{}", encoding="utf-8")

        # Set up input directories for all 5 targets
        for tname in ["t018_route_1", "t018_route_2", "t018_route_3", "t018_route_4", "t008_proposal_3"]:
            tdir = targets_base / f"inputs_{tname}"
            tdir.mkdir()
            (tdir / "watchlist.json").write_text("[]", encoding="utf-8")
            (tdir / "pool_whitelist.json").write_text("[]", encoding="utf-8")
            (tdir / "plan_config.json").write_text("{}", encoding="utf-8")
            (tdir / "tax_cache.json").write_text("{}", encoding="utf-8")
            (tdir / "pair_persistence.json").write_text("{}", encoding="utf-8")
            (tdir / "route_filter.json").write_text("{}", encoding="utf-8")

        sup = PipelineSupervisor(
            work_dir=test_dir / "work_e2e",
            targets_base_dir=targets_base,
            duration_per_target_s=1.5,  # valid test duration allowing child engine spawn
            mock_mode=True,
        )

        # Run single target phase
        res = sup.run_target_phase("T018_ROUTE_1")
        assert res["target_id"] == "T018_ROUTE_1"
        assert res["stopped_reason"] == "TARGET_DURATION_REACHED"
        assert res["accumulated_valid_s"] >= 1.5
        assert (test_dir / "work_e2e" / "T018_ROUTE_1" / f"T018_ROUTE_1_fillsim_summary.json").is_file()

        # Finalize pipeline
        summary = sup.finalize_pipeline("TEST_ALL_DONE")
        assert summary["overall_reason"] == "TEST_ALL_DONE"
        assert summary["targets_count"] == 1
        assert "supervisor_verdict" in summary["dynamic_verdict"]
    finally:
        os.environ.pop("MOCK_DISK_USAGE_PCT", None)


def test_supervisor_health_failure_stop(test_dir: pathlib.Path) -> None:
    os.environ["MOCK_DISK_USAGE_PCT"] = "50.0"
    try:
        targets_base = test_dir / "targets_h"
        targets_base.mkdir()
        tdir = targets_base / "inputs_t018_route_1"
        tdir.mkdir()
        for fn in ["watchlist.json", "pool_whitelist.json", "plan_config.json", "tax_cache.json", "pair_persistence.json", "route_filter.json"]:
            (tdir / fn).write_text("{}", encoding="utf-8")

        health_file = test_dir / "health.json"
        health_file.write_text(json.dumps({
            "mode": "NODE_ONLY_WITH_LOG_GUARD",
            "healthy": True,
            "fail_closed": False,
            "timestamp_wall": time.time(),
            "p4_pause_detected": False,
        }), encoding="utf-8")

        sup = PipelineSupervisor(
            work_dir=test_dir / "work_h",
            targets_base_dir=targets_base,
            duration_per_target_s=5.0,
            health_path=health_file,
            mock_mode=True,
        )

        # Preflight guard pass
        passed, _ = sup.check_guardrails()
        assert passed is True

        # Now make health stale (> 1.0s)
        health_file.write_text(json.dumps({
            "mode": "NODE_ONLY_WITH_LOG_GUARD",
            "healthy": True,
            "fail_closed": False,
            "timestamp_wall": time.time() - 2.5,
            "p4_pause_detected": False,
        }), encoding="utf-8")

        passed_stale, reason_stale = sup.check_guardrails()
        assert passed_stale is False
        assert "HEALTH_RECORD_STALE" in reason_stale
    finally:
        os.environ.pop("MOCK_DISK_USAGE_PCT", None)


def test_stage_bundle_packaging_and_targets_retry_binding(test_dir: pathlib.Path) -> None:
    repo_root = pathlib.Path(__file__).resolve().parent.parent
    targets_retry_src = pathlib.Path(
        "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_resume_20261009/targets_retry"
    )
    vendor_src = pathlib.Path(
        "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_forward_runtime_ready"
    )

    out_bundle_dir = test_dir / "pipeline_retry_bundle_test"

    res = build_pipeline_bundle(
        repo_root=repo_root,
        targets_dir=targets_retry_src,
        output_dir=out_bundle_dir,
        vendor_dir=vendor_src,
    )

    archive_path = pathlib.Path(res["archive_path"])
    manifest_path = pathlib.Path(res["manifest_path"])
    candidate_path = pathlib.Path(res["candidate_path"])
    spec_path = pathlib.Path(res["spec_path"])

    assert archive_path.is_file()
    assert manifest_path.is_file()
    assert candidate_path.is_file()
    assert spec_path.is_file()

    # Check candidate contents
    cand = json.loads(candidate_path.read_text(encoding="utf-8"))
    assert cand["accepted"] is False
    assert cand["node_start"] is False
    assert cand["target_count"] == 5
    assert cand["pair_persistence_contract"] == "4fileprepared/EXTERNAL_INPUT_NOT_BOUND"

    # Check manifest binding
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["pair_persistence_binding_contract"]["status"] == "EXTERNAL_INPUT_NOT_BOUND"
    assert manifest["expected_node_binary"]["sha256"] == "8c5c52dc39d2d2132041c4fd41bf0a6256f118a1d2792acac9c3bf8107b941ab"

    # Check archive extracts and contains all tools and targets
    unpack_dir = test_dir / "unpacked_bundle_retry"
    unpack_dir.mkdir()
    with tarfile.open(archive_path, "r:gz") as tar:
        tar.extractall(unpack_dir)

    root_extracted = unpack_dir / "t008_shadow_pipeline"
    assert (root_extracted / "tools" / "chain_census" / "t008_shadow_pipeline_supervisor.py").is_file()
    assert (root_extracted / "tools" / "chain_census" / "t008_shadow_fillsim.py").is_file()
    assert (root_extracted / "tools" / "chain_census" / "t007_netmetrics_collector_adapter.py").is_file()
    assert (root_extracted / "tools" / "chain_census" / "t007_own_stop.py").is_file()
    assert (root_extracted / "scripts" / "START_T008_SHADOW_PIPELINE.sh").is_file()
    assert (root_extracted / "scripts" / "STOP_T008_SHADOW_PIPELINE.sh").is_file()

    # Test CLI --help works in extracted package
    probe = subprocess.run(
        [sys.executable, str(root_extracted / "tools" / "chain_census" / "t008_shadow_pipeline_supervisor.py"), "--help"],
        capture_output=True,
        text=True,
    )
    assert probe.returncode == 0
    assert "T008 Shadow Pipeline Sequential Supervisor" in probe.stdout
