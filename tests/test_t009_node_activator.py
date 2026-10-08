"""
tests/test_t009_node_activator.py

Matching test suite for tools/chain_census/t009_node_activator.py
Verifies:
1. Dynamic verdict assembly without hardcoded conclusion strings.
2. Exact numeric differences and non-adjective reporting.
3. Degenerate detection and exclusion when samples or inputs are missing.
4. Truthful primary acceptance marker checking (no forgery, rejects mismatches).
5. Safe packaging, SHA256 verification, and strict feed ban enforcement.
"""

from __future__ import annotations
import json
import os
from pathlib import Path
import shutil
import tempfile
import pytest
from unittest.mock import MagicMock, patch

from tools.chain_census.t009_node_activator import (
    T009NodeActivator,
    compute_sha256,
    PreflightMetrics,
    MarkerVerification,
)


@pytest.fixture
def mock_env(tmp_path: Path):
    wt_root = tmp_path / "worktree"
    art_dir = tmp_path / "artifacts"
    wt_root.mkdir()
    art_dir.mkdir()

    # Create dummy tools in worktree
    tools_dir = wt_root / "tools/chain_census"
    config_dir = wt_root / "config"
    tools_dir.mkdir(parents=True)
    config_dir.mkdir(parents=True)

    (tools_dir / "t009_shadowfiller.py").write_text("# shadowfiller code\n", encoding="utf-8")
    (tools_dir / "nodeonly_supervisor.py").write_text("# supervisor code\n", encoding="utf-8")
    (tools_dir / "nodeonly_rpc_gate.py").write_text("# rpc gate code\n", encoding="utf-8")
    (tools_dir / "nodeonly_health_watch.py").write_text("# health watch code\n", encoding="utf-8")
    (tools_dir / "nodeonly_log_summary.py").write_text("# log summary code\n", encoding="utf-8")
    (tools_dir / "nodeonly_stop.py").write_text("# stop code\n", encoding="utf-8")
    (config_dir / "primary_explicit_standard_v3_catalog.json").write_text('{"catalog": []}\n', encoding="utf-8")

    activator = T009NodeActivator(
        worktree_root=wt_root,
        artifacts_dir=art_dir,
        ssh_host="127.0.0.1",
        ssh_user="testuser",
        ssh_key=tmp_path / "test.pem",
    )
    return activator, wt_root, art_dir


def test_marker_verification_not_present(mock_env):
    activator, _, _ = mock_env
    res = activator.verify_marker()
    assert res.exists is False
    assert res.accepted is False
    assert res.verdict == "NOT_PRESENT"
    assert res.is_degenerate is True
    assert "不存在" in res.reasons[0]


def test_marker_verification_mismatches(mock_env):
    activator, wt_root, art_dir = mock_env
    marker_file = art_dir / "PRIMARY_ACCEPTANCE.json"

    # 1. Accepted is false
    marker_file.write_text(json.dumps({"accepted": False, "commit": "e913f776d6886c63218c14ff78a04fee5498f273"}))
    res = activator.verify_marker()
    assert res.exists is True
    assert res.accepted is False
    assert res.verdict == "REJECTED_MISMATCH"
    assert any("accepted字段不为true" in r for r in res.reasons)

    # 2. Commit mismatch
    marker_file.write_text(json.dumps({"accepted": True, "commit": "badcommit123"}))
    res = activator.verify_marker()
    assert res.commit_match is False
    assert any("commit不匹配" in r for r in res.reasons)

    # 3. Collector SHA mismatch
    coll_sha = compute_sha256(wt_root / "tools/chain_census/t009_shadowfiller.py")
    sup_sha = compute_sha256(wt_root / "tools/chain_census/nodeonly_supervisor.py")
    marker_file.write_text(
        json.dumps({
            "accepted": True,
            "commit": "e913f776d6886c63218c14ff78a04fee5498f273",
            "collector_sha256": "wrong_sha",
            "supervisor_sha256": sup_sha,
        })
    )
    res = activator.verify_marker()
    assert res.collector_sha_match is False
    assert any("collector源码SHA不匹配" in r for r in res.reasons)

    # 4. Perfect match
    marker_file.write_text(
        json.dumps({
            "accepted": True,
            "commit": "e913f776d6886c63218c14ff78a04fee5498f273",
            "collector_sha256": coll_sha,
            "supervisor_sha256": sup_sha,
        })
    )
    res = activator.verify_marker()
    assert res.collector_sha_match is True
    assert res.gate_sha_match is True
    assert res.commit_match is True
    assert res.accepted is True
    assert res.verdict == "ACCEPTED_MATCH"


def test_preflight_parsing_healthy(mock_env):
    activator, _, _ = mock_env
    simulated_stdout = (
        "=== P4 ===\nP4:ABSENT\n"
        "=== ROOT_DF ===\n63\n"
        "=== UPTIME ===\n0.45 0.50 0.55\n"
        "=== PORT18600 ===\nPORT18600:NONE\n"
        "=== DOCKER ===\nnitro|Up 4 hours\n"
        "=== DOCKER_LOGS ===\nINFO created block l2Block=83440865\n"
        "=== PYTHON ===\nPython 3.12.3\nWEBSOCKETS:OK\n"
    )

    with patch.object(activator, "run_ssh", return_value=(0, simulated_stdout, "")):
        metrics = activator.run_preflight()
        assert metrics.ssh_success is True
        assert metrics.p4_present is False
        assert metrics.root_disk_used_percent == 63.0
        assert metrics.root_disk_margin_percent == 22.0
        assert metrics.port_18600_occupied is False
        assert metrics.nitro_container_name == "nitro"
        assert metrics.docker_logs_ok is True
        assert metrics.websockets_installed_globally is True
        assert metrics.passed is True
        # Check dynamic summary contains exact numbers
        assert "63.0%" in metrics.dynamic_summary
        assert "22.0%" in metrics.dynamic_summary


def test_preflight_disk_exceeded_fails_closed(mock_env):
    activator, _, _ = mock_env
    simulated_stdout = (
        "=== P4 ===\nP4:ABSENT\n"
        "=== ROOT_DF ===\n88\n"
        "=== UPTIME ===\n0.45 0.50 0.55\n"
        "=== PORT18600 ===\nPORT18600:NONE\n"
        "=== DOCKER ===\nnitro|Up 4 hours\n"
        "=== DOCKER_LOGS ===\nINFO created block\n"
        "=== PYTHON ===\nPython 3.12.3\nWEBSOCKETS:OK\n"
    )

    with patch.object(activator, "run_ssh", return_value=(0, simulated_stdout, "")):
        metrics = activator.run_preflight()
        assert metrics.passed is False
        assert metrics.root_disk_used_percent == 88.0
        assert metrics.root_disk_margin_percent == -3.0


def test_preflight_p4_present_fails_closed(mock_env):
    activator, _, _ = mock_env
    simulated_stdout = (
        "=== P4 ===\nP4:PRESENT\n"
        "=== ROOT_DF ===\n60\n"
        "=== UPTIME ===\n0.10 0.10 0.10\n"
        "=== PORT18600 ===\nPORT18600:NONE\n"
        "=== DOCKER ===\nnitro|Up 4 hours\n"
        "=== DOCKER_LOGS ===\nINFO created block\n"
        "=== PYTHON ===\nPython 3.12.3\nWEBSOCKETS:OK\n"
    )

    with patch.object(activator, "run_ssh", return_value=(0, simulated_stdout, "")):
        metrics = activator.run_preflight()
        assert metrics.passed is False
        assert metrics.p4_present is True


def test_prepare_package_and_sums(mock_env):
    activator, _, art_dir = mock_env
    tar_path = art_dir / "test_bundle.tar.gz"
    res = activator.prepare_package(tar_path)

    assert tar_path.exists()
    assert res["bytes"] > 0
    assert len(res["sha256"]) == 64
    assert res["file_count"] >= 7


def test_deliveries_written_truthfully_not_run(mock_env):
    activator, _, art_dir = mock_env

    preflight = PreflightMetrics(
        timestamp_utc="2026-10-09T00:00:00Z",
        ssh_success=True,
        ssh_error=None,
        p4_present=False,
        root_disk_used_percent=63.0,
        root_disk_threshold_percent=85.0,
        root_disk_margin_percent=22.0,
        cpu_load_1m=0.45,
        port_18600_occupied=False,
        port_18600_detail="FREE",
        docker_logs_ok=True,
        nitro_container_name="nitro",
        nitro_status="Up",
        python_version="3.12.3",
        websockets_installed_globally=False,
        websockets_vendor_available=True,
        is_degenerate=False,
        degenerate_reasons=[],
        passed=True,
        dynamic_summary="P4=ABSENT, 根磁盘使用率=63.0% (距阈值85%裕度=22.0%)",
    )
    marker = MarkerVerification(
        marker_path=str(art_dir / "PRIMARY_ACCEPTANCE.json"),
        exists=False,
        accepted=False,
        commit_match=False,
        expected_commit="e913f776",
        actual_commit=None,
        collector_sha_match=False,
        expected_collector_sha="sha1",
        actual_collector_sha=None,
        gate_sha_match=False,
        expected_supervisor_sha="sha2",
        actual_supervisor_sha=None,
        is_degenerate=True,
        verdict="NOT_PRESENT",
        reasons=["二级marker文件不存在"],
    )
    pkg_info = {"archive_path": "fake.tar.gz", "sha256": "fake", "bytes": 100, "file_count": 5}

    activator.write_deliveries(preflight, marker, pkg_info)

    # Check files exist
    assert (art_dir / "delivery.json").exists()
    assert (art_dir / "runtime_state.json").exists()
    assert (art_dir / "SAFETY_REVIEW.md").exists()

    # Check truthful status
    with open(art_dir / "runtime_state.json") as f:
        r_state = json.load(f)
    assert r_state["status"] == "STOP_NOT_RUN"
    assert r_state["stage_status"] == "NOT_RUN"
    assert r_state["start_status"] == "NOT_RUN"
    assert any("PRIMARY_ACCEPTANCE.json 缺失" in r for r in r_state["not_run_reasons"])
