#!/usr/bin/env python3
"""Tests for T008 sequential shadow pipeline supervisor, fill-sim dedup, and stage bundle."""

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
    FillSimulator,
    sanitize_env,
    validate_endpoints,
    check_p4,
)
from tools.chain_census.t008_shadow_pipeline_supervisor import (
    PipelineSupervisor,
    get_process_tuple,
    check_existing_engine_processes,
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


def test_banned_endpoints_rejection() -> None:
    with pytest.raises(ValueError, match="BANNED_ENDPOINT_REJECTED"):
        validate_endpoints("http://feed.mainnet.chain.robinhood.com:8547", "ws://127.0.0.1:8548")
    with pytest.raises(ValueError, match="BANNED_ENDPOINT_REJECTED"):
        validate_endpoints("http://127.0.0.1:18600", "ws://robinhood.com:8548")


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


def test_p4_window_guard(test_dir: pathlib.Path) -> None:
    p4 = test_dir / "P4_WINDOW"
    p4.write_text("PAUSE", encoding="utf-8")
    assert check_p4(p4) is True

    targets_dir = test_dir / "targets"
    targets_dir.mkdir()
    (targets_dir / "targets_manifest.json").write_text("{}", encoding="utf-8")

    sup = PipelineSupervisor(
        work_dir=test_dir / "work",
        targets_base_dir=targets_dir,
        p4_path=p4,
        mock_mode=True,
    )
    passed, reason = sup.preflight_check()
    assert passed is False
    assert "P4_WINDOW_EXISTS" in reason


def test_fillsim_q1_q2_dedup_and_unknown_net(test_dir: pathlib.Path) -> None:
    route_filter = test_dir / "route_filter.json"
    route_filter.write_text(json.dumps({
        "route_id": "T018_ROUTE_1",
        "allowed_pools": ["0xpool1", "0xpool2"],
        "allowed_tokens": ["0xtokenA", "0xtokenB"],
    }), encoding="utf-8")

    out_dir = test_dir / "sim_out"
    sim = FillSimulator(
        target_id="T018_ROUTE_1",
        route_filter_path=route_filter,
        out_dir=out_dir,
        duration_s=60.0,
        mock_mode=True,
    )

    # First candidate at qb=1000, target offset q1
    res1 = sim.process_candidate(
        candidate_seq=1,
        quote_block=1000,
        target_offset="q1",
        calldata="0x123456",
        to_address="0xpool1",
        gross_usd=1.50,
    )
    assert res1["is_duplicate"] is False
    assert res1["receipt_status"] == "SIMULATED_SUCCESS_MOCK"
    assert res1["gross_usd"] == 1.50
    assert res1["net_profit_usd"] is None
    assert res1["net_status"] == "UNKNOWN"

    # Second candidate at SAME quote_block=1000, target offset q2 (mutually exclusive)
    res2 = sim.process_candidate(
        candidate_seq=1,
        quote_block=1000,
        target_offset="q2",
        calldata="0x123456",
        to_address="0xpool1",
        gross_usd=1.50,
    )
    assert res2["is_duplicate"] is True
    assert res2["receipt_status"] == "DEDUPLICATED_MUTUALLY_EXCLUSIVE"
    # Gross profit must be 0.0 for duplicate to prevent double-counting!
    assert res2["gross_usd"] == 0.0
    assert res2["net_profit_usd"] is None

    # Finalize summary
    summary = sim.finalize_summary("TEST_FINISH")
    assert summary["total_candidates_seen"] == 2
    assert summary["unique_events_count"] == 1
    assert summary["net_revenue_usd"] is None
    assert summary["capture_fee_usd"] is None
    # n=2 < 5 must be marked DEGENERATE
    assert summary["is_degenerate"] is True
    assert "DEGENERATE" in summary["degenerate_reason"]
    assert "DEGENERATE" in summary["dynamic_verdict"]


def test_process_tuple_capture() -> None:
    my_tuple = get_process_tuple(os.getpid())
    assert my_tuple["pid"] == os.getpid()
    assert my_tuple["exe"] is not None
    assert my_tuple["cmdline"] is not None


def test_stage_bundle_packaging(test_dir: pathlib.Path) -> None:
    repo_root = pathlib.Path(__file__).resolve().parent.parent
    targets_src = pathlib.Path(
        "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_resume_20261009/targets"
    )
    vendor_src = pathlib.Path(
        "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_forward_runtime_ready"
    )

    out_bundle_dir = test_dir / "bundle_test_output"

    res = build_pipeline_bundle(
        repo_root=repo_root,
        targets_dir=targets_src,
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

    # Check archive extracts and has all targets
    unpack_dir = test_dir / "unpacked_bundle"
    unpack_dir.mkdir()
    with tarfile.open(archive_path, "r:gz") as tar:
        tar.extractall(unpack_dir)

    root_extracted = unpack_dir / "t008_shadow_pipeline"
    assert (root_extracted / "tools" / "chain_census" / "t008_shadow_pipeline_supervisor.py").is_file()
    assert (root_extracted / "tools" / "chain_census" / "t008_shadow_fillsim.py").is_file()
    assert (root_extracted / "scripts" / "START_T008_SHADOW_PIPELINE.sh").is_file()
    assert (root_extracted / "scripts" / "STOP_T008_SHADOW_PIPELINE.sh").is_file()
    for tid in ["inputs_t018_route_1", "inputs_t018_route_2", "inputs_t018_route_3", "inputs_t018_route_4", "inputs_t008_proposal_3"]:
        assert (root_extracted / "targets" / tid / "watchlist.json").is_file()
        assert (root_extracted / "targets" / tid / "route_filter.json").is_file()

    # Test CLI --help works in extracted package
    probe = subprocess.run(
        [sys.executable, str(root_extracted / "tools" / "chain_census" / "t008_shadow_pipeline_supervisor.py"), "--help"],
        capture_output=True,
        text=True,
    )
    assert probe.returncode == 0
    assert "T008 Shadow Pipeline Sequential Supervisor" in probe.stdout
