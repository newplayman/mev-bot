#!/usr/bin/env python3
"""tests/test_t009_newwindow_contract.py

Offline adversarial test suite for T009 new window contract preparer.
Tests:
- Detection and rejection of envclock backdating patterns in source.
- Durability window budget verification (>= 10800s + 180s prep + 120s cleanup).
- Degeneracy detection for invalid or empty parameters.
- Rejection of stale PID reuse and unverified preflight claims.
- Detection and rejection of pre/post delayed feed mixing and historical 86min data.
- Strict node isolation requirements (P4 absent, root/data < 85%, port 18600 exclusive).
- Candidate contract generation discipline (accepted=false, candidate=true, node_runs=0).
"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import pytest

from tools.chain_census.t009_newwindow_contract_preparer import (
    MIN_WINDOW_DURATION_SECONDS,
    MIN_TOTAL_RUN_BUDGET_SECONDS,
    audit_source_for_envclock,
    evaluate_window_budget,
    evaluate_preflight_evidence,
    evaluate_period_isolation,
    generate_candidate_contract,
    compute_sha256,
)


def test_envclock_backdating_in_source_rejected(tmp_path: Path):
    """Ensure any source with CENSUS_CONTROLLED_CLOCK_EPOCH or env-clock manipulation is caught and rejected."""
    bad_source = tmp_path / "bad_owner.py"
    bad_source.write_text(
        "import os\n"
        "def current_time():\n"
        "    epoch = os.environ.get('CENSUS_CONTROLLED_CLOCK_EPOCH')\n"
        "    if epoch: return float(epoch)\n"
        "    return 1000.0\n",
        encoding="utf-8",
    )
    has_viol, viols = audit_source_for_envclock(bad_source)
    assert has_viol is True
    assert any("CENSUS_CONTROLLED_CLOCK_EPOCH" in v for v in viols)


def test_envclock_clean_source_accepted(tmp_path: Path):
    """Ensure clean source with unmanipulated time.time is accepted."""
    clean_source = tmp_path / "clean_owner.py"
    clean_source.write_text(
        "import time\n"
        "def current_time() -> float:\n"
        "    return time.time()\n",
        encoding="utf-8",
    )
    has_viol, viols = audit_source_for_envclock(clean_source)
    assert has_viol is False
    assert len(viols) == 0


def test_insufficient_duration_rejected():
    """Ensure requested duration < 10800s is rejected with explicit shortfall calculation."""
    res = evaluate_window_budget(
        requested_duration=10700.0,
        prep_margin=180.0,
        cleanup_margin=120.0,
        claimed_continuous_durable=True,
        allows_walltime_borrowing=False,
    )
    assert res["pass"] is False
    assert "DURATION_BELOW_3H" in res["status"]
    assert "diff=100.0s" in res["status"]
    assert res["shortfall_seconds"] == 100.0


def test_walltime_borrowing_rejected():
    """Ensure walltime borrowing or non-durable cutoff borrowing is rejected."""
    res = evaluate_window_budget(
        requested_duration=10800.0,
        prep_margin=180.0,
        cleanup_margin=120.0,
        claimed_continuous_durable=True,
        allows_walltime_borrowing=True,  # Disallowed borrowing
    )
    assert res["pass"] is False
    assert "WALLTIME_BORROWING_OR_NON_DURABLE_BORROW_DISALLOWED" in res["status"]


def test_insufficient_total_budget_rejected():
    """Ensure prep or cleanup margin shortfall is detected with exact diff."""
    res = evaluate_window_budget(
        requested_duration=10800.0,
        prep_margin=50.0,  # Shortfall: 180 - 50 = 130
        cleanup_margin=50.0,  # Shortfall: 120 - 50 = 70; total deficit = 200s
        claimed_continuous_durable=True,
        allows_walltime_borrowing=False,
    )
    assert res["pass"] is False
    assert "TOTAL_BUDGET_DEFICIT" in res["status"]
    assert res["shortfall_seconds"] == 200.0


def test_degenerate_duration_inputs():
    """Ensure invalid zero or negative inputs are reported as DEGENERATE."""
    res_zero = evaluate_window_budget(
        requested_duration=0.0,
        prep_margin=180.0,
        cleanup_margin=120.0,
        claimed_continuous_durable=True,
        allows_walltime_borrowing=False,
    )
    assert res_zero["status"] == "DEGENERATE"
    assert res_zero["pass"] is False


def test_preflight_missing_yields_not_run_and_unknown():
    """Ensure missing preflight evidence returns NOT_RUN and UNKNOWN, never free or healthy."""
    eval_res = evaluate_preflight_evidence(None)
    assert eval_res["preflight_status"] == "NOT_RUN"
    assert eval_res["node_health"] == "UNKNOWN"
    assert eval_res["passed"] is False


def test_stale_pid_reuse_rejected():
    """Ensure stale PID reuse from historical runs is detected and rejected."""
    historical_pids = [1001, 1002, 1003, 1004]
    fresh_candidate = {
        "owner_pid": 1001,  # Stale reused PID!
        "launcher_pid": 2002,
        "gate_pid": 2003,
        "health_pid": 2004,
        "startticks": 500000,
        "boot_time": 1791500000.0,
        "source_sha256": "abcdef123456",
        "p4_marker_present": False,
        "fresh_marker": 1,
        "consumer_count": 1,
        "root_disk_usage_pct": 50.0,
        "data_disk_usage_pct": 60.0,
        "port_18600_exclusive": True,
    }
    eval_res = evaluate_preflight_evidence(fresh_candidate, historical_pids=historical_pids)
    assert eval_res["preflight_status"] == "REJECTED_STALE_PID"
    assert eval_res["reused_stale_pid"] is True
    assert eval_res["passed"] is False


def test_node_isolation_failures():
    """Ensure P4 presence, disk usage >= 85%, consumer > 2, or port conflict fail isolation."""
    bad_isolation = {
        "owner_pid": 2001,
        "launcher_pid": 2002,
        "gate_pid": 2003,
        "health_pid": 2004,
        "startticks": 500000,
        "boot_time": 1791500000.0,
        "source_sha256": "abcdef123456",
        "p4_marker_present": True,  # Disallowed
        "fresh_marker": 1,
        "consumer_count": 3,  # > 2
        "root_disk_usage_pct": 86.5,  # >= 85%
        "data_disk_usage_pct": 88.0,  # >= 85%
        "port_18600_exclusive": False,  # Not exclusive
    }
    eval_res = evaluate_preflight_evidence(bad_isolation)
    assert eval_res["preflight_status"] == "ISOLATION_CHECK_FAILED"
    assert eval_res["node_health"] == "UNHEALTHY"
    assert "P4_MARKER_ACTIVE" in eval_res["reason"]
    assert "CONSUMER_COUNT_EXCEEDED" in eval_res["reason"]
    assert "ROOT_DISK_USAGE_HIGH" in eval_res["reason"]
    assert "PORT_18600_NOT_EXCLUSIVE" in eval_res["reason"]
    assert eval_res["passed"] is False


def test_period_isolation_and_no_86min_stitching():
    """Ensure pre-delayed-feed or legacy 86min window data is strictly rejected."""
    mixed_data = {
        "record_count": 150,
        "includes_pre_delayed_feed": True,
        "includes_legacy_86min_window": True,
        "feed_mode": "DELAYED_FEED_ONLY",
    }
    res = evaluate_period_isolation(mixed_data)
    assert res["pass"] is False
    assert "PRE_DELAYED_FEED_DATA_DETECTED" in res["violations"]
    assert "HISTORICAL_86MIN_DATA_DETECTED" in res["violations"]

    # Degenerate case: 0 records
    res_zero = evaluate_period_isolation({"record_count": 0})
    assert res_zero["status"] == "DEGENERATE"
    assert res_zero["pass"] is False


def test_candidate_contract_generation_discipline(tmp_path: Path):
    """Ensure candidate contract correctly asserts candidate=true, accepted=false, node_action_permitted=false."""
    fake_repo = tmp_path / "repo"
    tools_dir = fake_repo / "tools" / "chain_census"
    tools_dir.mkdir(parents=True, exist_ok=True)

    # Populate clean fake files
    test_files = [
        "t009_shadowfiller.py",
        "t009_nodeactivate_owner.py",
        "nodeonly_supervisor.py",
        "nodeonly_rpc_gate.py",
        "nodeonly_health_watch.py",
        "nodeonly_log_summary.py",
        "nodeonly_stop.py",
    ]
    for fn in test_files:
        (tools_dir / fn).write_text("import time\n# clean source\n", encoding="utf-8")

    out_dir = tmp_path / "output_contract"
    contract = generate_candidate_contract(
        repo_root=fake_repo,
        output_dir=out_dir,
        requested_duration=10800.0,
        prep_margin=180.0,
        cleanup_margin=120.0,
        preflight_evidence=None,
    )

    assert contract["candidate"] is True
    assert contract["accepted"] is False
    assert contract["live_admissible"] is False
    assert contract["node_action_permitted"] is False
    assert contract["node_runs_count"] == 0
    assert contract["global_stop_asserted"] is True
    assert contract["unfreeze_round_status"] == "ROUND_3_NO_GO"
    assert contract["feed_metadata"]["official_feed_restore_status"] == "UNKNOWN"
    assert contract["preflight_binding_specification"]["current_preflight_evaluation"]["preflight_status"] == "NOT_RUN"
    assert (out_dir / "candidate_newwindow_contract.json").is_file()
    assert (out_dir / "candidate_source_manifest.json").is_file()
