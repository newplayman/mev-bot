#!/usr/bin/env python3
"""Tests for T009 Window Operations Controller and Invariants."""
from __future__ import annotations

import json
from pathlib import Path
import pytest

from tools.chain_census.t009_window_ops import (
    OLD_V6_RUN_DIR,
    OLD_V6_OWNER_PID,
    OLD_V6_COLLECTOR_PID,
    OLD_V6_DEADLINE_EPOCH,
    NEW_RUN_HARD_DEADLINE_MAX_EPOCH,
    MIN_TARGET_WINDOW_SECONDS,
    DEFAULT_TARGET_WINDOW_SECONDS,
    validate_new_run_dir,
    validate_run_binding_spec,
    evaluate_window_duration,
    evaluate_witness_and_monitor_data,
    T009WindowOpsController,
    assert_no_forbidden_feed,
    file_sha256,
    helper_sha,
)


def _get_valid_marker_dict(controller: T009WindowOpsController) -> dict:
    return {
        "accepted": True,
        "run_dir": "/data/census_work/T009_new_validated_window_run/run",
        "owner_pid": 888111,
        "collector_pid": 888112,
        "target_pids": [888111, 888112],
        "deadline_epoch": 1791505000.0,
        "target_valid_seconds": 11100.0,
        "monitor_sha256": file_sha256(controller.monitor_file),
        "helper_sha256": helper_sha(),
        "input_capture_sha256": file_sha256(controller.input_capture_file),
        "window_ops_sha256": file_sha256(controller.window_ops_file),
    }


def test_wait_binding_without_marker_performs_zero_ssh_and_zero_api(tmp_path: Path):
    artifacts_dir = tmp_path / "artifacts"
    controller = T009WindowOpsController(
        worktree_root=Path(__file__).resolve().parents[1],
        artifacts_dir=artifacts_dir,
        acceptance_file=None,
    )

    valid, reason, binding = controller.read_and_validate_binding()
    assert not valid
    assert "WAIT_BINDING" in reason

    contract = controller.generate_startup_contract()
    assert contract["status"] == "WAIT_BINDING"
    assert contract["node_execution_performed"] is False
    assert contract["ssh_calls_performed"] == 0
    assert contract["api_calls_performed"] == 0
    assert contract["bound_execution_spec"]["state"] == "WAITING_FOR_PARENT_NEW_RUN_IDENTITY"

    # Orchestration also performs 0 SSH / 0 API
    res = controller.run_orchestration()
    assert res["status"] == "WAIT_BINDING"
    assert res["gate_passed"] is False
    assert res["ssh_calls"] == 0
    assert res["api_calls"] == 0


def test_reject_boolean_pid_and_missing_collector_pid(tmp_path: Path):
    controller = T009WindowOpsController(
        worktree_root=Path(__file__).resolve().parents[1],
        artifacts_dir=tmp_path / "art",
    )
    marker_data = _get_valid_marker_dict(controller)

    # Boolean owner_pid
    marker_data["owner_pid"] = True
    marker_file = tmp_path / "bool_owner.json"
    marker_file.write_text(json.dumps(marker_data), encoding="utf-8")
    controller.acceptance_file = marker_file
    valid, reason, _ = controller.read_and_validate_binding()
    assert not valid
    assert "invalid_owner_pid" in reason

    # Boolean collector_pid
    marker_data["owner_pid"] = 888111
    marker_data["collector_pid"] = True
    marker_file = tmp_path / "bool_collector.json"
    marker_file.write_text(json.dumps(marker_data), encoding="utf-8")
    controller.acceptance_file = marker_file
    valid, reason, _ = controller.read_and_validate_binding()
    assert not valid
    assert "invalid_or_missing_collector_pid" in reason

    # Missing collector_pid
    del marker_data["collector_pid"]
    marker_file = tmp_path / "missing_collector.json"
    marker_file.write_text(json.dumps(marker_data), encoding="utf-8")
    controller.acceptance_file = marker_file
    valid, reason, _ = controller.read_and_validate_binding()
    assert not valid
    assert "invalid_or_missing_collector_pid" in reason


def test_reject_missing_or_mismatched_source_shas(tmp_path: Path):
    controller = T009WindowOpsController(
        worktree_root=Path(__file__).resolve().parents[1],
        artifacts_dir=tmp_path / "art",
    )
    base_marker = _get_valid_marker_dict(controller)

    # Missing monitor SHA
    m1 = dict(base_marker)
    del m1["monitor_sha256"]
    f1 = tmp_path / "m1.json"
    f1.write_text(json.dumps(m1), encoding="utf-8")
    controller.acceptance_file = f1
    valid, reason, _ = controller.read_and_validate_binding()
    assert not valid
    assert "missing_monitor_sha256" in reason

    # Mismatched helper SHA
    m2 = dict(base_marker)
    m2["helper_sha256"] = "deadbeef" * 8
    f2 = tmp_path / "m2.json"
    f2.write_text(json.dumps(m2), encoding="utf-8")
    controller.acceptance_file = f2
    valid, reason, _ = controller.read_and_validate_binding()
    assert not valid
    assert "helper_sha_mismatch" in reason


def test_reject_attach_to_old_v6_run_dir(tmp_path: Path):
    controller = T009WindowOpsController(
        worktree_root=Path(__file__).resolve().parents[1],
        artifacts_dir=tmp_path / "art",
    )
    marker_data = _get_valid_marker_dict(controller)
    marker_data["run_dir"] = OLD_V6_RUN_DIR
    marker_file = tmp_path / "old_run_marker.json"
    marker_file.write_text(json.dumps(marker_data), encoding="utf-8")

    controller.acceptance_file = marker_file
    valid, reason, _ = controller.read_and_validate_binding()
    assert not valid
    assert "FORBIDDEN_ATTACH_TO_OLD_STOPPED_RUN_DIR" in reason


def test_reject_attach_to_old_v6_owner_pid_or_collector_pid(tmp_path: Path):
    controller = T009WindowOpsController(
        worktree_root=Path(__file__).resolve().parents[1],
        artifacts_dir=tmp_path / "art",
    )
    marker_data = _get_valid_marker_dict(controller)

    # Old owner PID test
    marker_data["owner_pid"] = OLD_V6_OWNER_PID
    marker_file = tmp_path / "old_owner_marker.json"
    marker_file.write_text(json.dumps(marker_data), encoding="utf-8")
    controller.acceptance_file = marker_file
    valid, reason, _ = controller.read_and_validate_binding()
    assert not valid
    assert "FORBIDDEN_ATTACH_TO_OLD_STOPPED_OWNER_PID_554354" in reason

    # Old collector PID test
    marker_data["owner_pid"] = 888111
    marker_data["collector_pid"] = OLD_V6_COLLECTOR_PID
    marker_file = tmp_path / "old_collector_marker.json"
    marker_file.write_text(json.dumps(marker_data), encoding="utf-8")
    controller.acceptance_file = marker_file
    valid, reason, _ = controller.read_and_validate_binding()
    assert not valid
    assert "FORBIDDEN_ATTACH_TO_OLD_STOPPED_COLLECTOR_PID_554389" in reason


def test_reject_invalid_run_dir_format_and_traversal():
    assert not validate_new_run_dir("/data/census_work/../escape")[0]
    assert not validate_new_run_dir("/data/census_work/T009_test/other")[0]
    assert not validate_new_run_dir("/home/user/data/census_work/T009_test/run")[0]
    assert not validate_new_run_dir("/data/census_work/invalid_prefix/run")[0]
    assert validate_new_run_dir("/data/census_work/T009_live_v7_1234/run")[0]


def test_reject_old_deadline_and_exceeding_deadline(tmp_path: Path):
    controller = T009WindowOpsController(
        worktree_root=Path(__file__).resolve().parents[1],
        artifacts_dir=tmp_path / "art",
    )
    marker_data = _get_valid_marker_dict(controller)

    # Inheriting old 20:10 deadline
    marker_data["deadline_epoch"] = OLD_V6_DEADLINE_EPOCH
    marker_file = tmp_path / "old_dl_marker.json"
    marker_file.write_text(json.dumps(marker_data), encoding="utf-8")
    controller.acceptance_file = marker_file
    valid, reason, _ = controller.read_and_validate_binding()
    assert not valid
    assert "deadline_inherits_old_20_10Z" in reason

    # Exceeding 2026-10-09T00:30Z deadline
    marker_data["deadline_epoch"] = NEW_RUN_HARD_DEADLINE_MAX_EPOCH + 10.0
    marker_file = tmp_path / "exceed_dl_marker.json"
    marker_file.write_text(json.dumps(marker_data), encoding="utf-8")
    controller.acceptance_file = marker_file
    valid, reason, _ = controller.read_and_validate_binding()
    assert not valid
    assert "deadline_exceeds_00_30Z" in reason


def test_reject_target_window_below_3h(tmp_path: Path):
    controller = T009WindowOpsController(
        worktree_root=Path(__file__).resolve().parents[1],
        artifacts_dir=tmp_path / "art",
    )
    marker_data = _get_valid_marker_dict(controller)
    marker_data["target_valid_seconds"] = 7200.0  # Only 2 hours, below 3h (10800s)
    marker_file = tmp_path / "short_window_marker.json"
    marker_file.write_text(json.dumps(marker_data), encoding="utf-8")

    controller.acceptance_file = marker_file
    valid, reason, _ = controller.read_and_validate_binding()
    assert not valid
    assert "target_window_below_3h" in reason


def test_valid_new_run_binding_accepted_and_orchestrated(tmp_path: Path):
    controller = T009WindowOpsController(
        worktree_root=Path(__file__).resolve().parents[1],
        artifacts_dir=tmp_path / "art",
    )
    marker_data = _get_valid_marker_dict(controller)
    marker_file = tmp_path / "valid_marker.json"
    marker_file.write_text(json.dumps(marker_data), encoding="utf-8")

    controller.acceptance_file = marker_file
    valid, reason, binding = controller.read_and_validate_binding()
    assert valid
    assert reason == "BINDING_VALID"
    assert binding["accepted"] is True
    assert binding["run_dir"] == "/data/census_work/T009_new_validated_window_run/run"
    assert "source_shas" in binding

    # Test orchestration preparation with valid binding
    orch = controller.run_orchestration()
    assert orch["status"] == "BOUND_AND_PREPARED"
    assert orch["gate_passed"] is True
    assert Path(orch["monitor_marker_path"]).exists()

    # Verify generated monitor marker does not relax e663 gate
    m_marker = json.loads(Path(orch["monitor_marker_path"]).read_text(encoding="utf-8"))
    assert m_marker["source_sha256"] == file_sha256(controller.monitor_file)
    assert m_marker["helper_sha256"] == helper_sha()
    assert m_marker["accepted"] is True


def test_window_duration_evaluation_no_splicing_and_dynamic_verdicts():
    # Case 1: Incomplete scan
    eval1 = evaluate_window_duration(scan_complete=False, start_epoch=None, end_epoch=None)
    assert eval1["window_verdict_code"] == "UNKNOWN_INCOMPLETE_SCAN"
    assert "有效采样时长无法折算" in eval1["window_verdict_sentence"]

    # Case 2: Window target reached (e.g. 11150s vs 11100s)
    eval2 = evaluate_window_duration(scan_complete=True, start_epoch=1000.0, end_epoch=12150.0, target_valid_seconds=11100.0)
    assert eval2["window_verdict_code"] == "WINDOW_TARGET_REACHED"
    assert "+50.000s" in eval2["window_verdict_sentence"]
    assert "未拼接旧 294.703s" in eval2["window_verdict_sentence"]

    # Case 3: Window target NOT reached (e.g. 294.703s vs 11100s)
    eval3 = evaluate_window_duration(scan_complete=True, start_epoch=1000.0, end_epoch=1294.703, target_valid_seconds=11100.0)
    assert eval3["window_verdict_code"] == "WINDOW_TARGET_NOT_REACHED"
    assert f"{eval3['valid_seconds_delta']:.3f}s" in eval3["window_verdict_sentence"]
    assert "未拼接旧 294.703s" in eval3["window_verdict_sentence"]


def test_arithmetic_calculations_and_degenerate_exclusions():
    # Small sample -> DEGENERATE
    eval_degen = evaluate_witness_and_monitor_data(
        api_polls=10,
        unique_orders=2,  # < 5
        evaluations=50,   # < 100
        mean_poll_interval_s=1.2,
        gross_positive=0,
        gross_negative=20,
        gross_unknown=30,
        gas_unmeasured=50,
    )
    assert eval_degen["degeneracy_status"] == "DEGENERATE"
    assert "排除出总判裁决" in eval_degen["degeneracy_sentence"]
    assert "0.833 次/s" in eval_degen["rate_limit_verdict_sentence"]

    # Adequate sample -> ADEQUATE
    eval_adeq = evaluate_witness_and_monitor_data(
        api_polls=200,
        unique_orders=15,  # >= 5
        evaluations=150,   # >= 100
        mean_poll_interval_s=1.05,
        gross_positive=10,
        gross_negative=80,
        gross_unknown=60,
        gas_unmeasured=150,
    )
    assert eval_adeq["degeneracy_status"] == "ADEQUATE"
    assert "满足评估门槛" in eval_adeq["degeneracy_sentence"]
    assert "0.952 次/s" in eval_adeq["rate_limit_verdict_sentence"]


def test_forbidden_feed_and_redirects_prohibited():
    with pytest.raises(PermissionError):
        assert_no_forbidden_feed("https://feed.mainnet.chain.robinhood.com/quotes")


def test_cli_execution_wait_binding(tmp_path: Path):
    from tools.chain_census.t009_window_ops import main
    art_dir = tmp_path / "cli_art"
    ret = main(["--artifacts-dir", str(art_dir)])
    assert ret == 0
    assert (art_dir / "STARTUP_CONTRACT.json").exists()
    assert (art_dir / "REPORT.md").exists()
    contract = json.loads((art_dir / "STARTUP_CONTRACT.json").read_text(encoding="utf-8"))
    assert contract["status"] == "WAIT_BINDING"
    assert contract["node_execution_performed"] is False
    assert contract["ssh_calls_performed"] == 0
    assert contract["api_calls_performed"] == 0
