#!/usr/bin/env python3
"""tests/test_t009_newwindow_contract.py

Offline adversarial test suite for T009 new window contract preparer (Attempt 2).
Covers all real adversarial test cases mandated by T2 discipline:
1. Source file mutation / hash mismatch and missing closure files.
2. Parent approval absence yielding NOT_APPROVED.
3. Envclock backdating detection (CENSUS_CONTROLLED_CLOCK_EPOCH).
4. Path escaping (../../) and collision with historical run directories.
5. Window duration and deadline margin shortfall against unmanipulated time.
6. Degenerate timing inputs (NaN, Infinity, negative).
7. Missing preflight evidence yielding NOT_RUN and UNKNOWN.
8. Stale PID reuse across 5 processes (owner/launcher/gate/health/log).
9. Missing process roles or malformed tuple bindings.
10. Boot ID drift / mutation across processes.
11. Health age expired (> 1.0s) despite fresh marker == 1.
12. Consumer lag exceeded (> 2.0s) despite consumer count == 1.
13. Non-finite (Infinity/NaN) or high (>= 85%) disk usage.
14. Empty / null data sample yielding UNKNOWN without synthetic dummy injection.
15. Period isolation rejecting pre-delayed-feed timestamps and 86min legacy stitching.
16. Strict candidate contract discipline (candidate=true, accepted=false, node0).
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import sys
import tempfile
import pytest

repo_root = Path(__file__).resolve().parent.parent
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))

from tools.chain_census.t009_newwindow_contract_preparer import (
    MIN_WINDOW_DURATION_SECONDS,
    MIN_TOTAL_RUN_BUDGET_SECONDS,
    EVENT_DELAYED_FEED_EPOCH,
    audit_source_for_envclock,
    verify_source_closure,
    evaluate_isolated_paths,
    evaluate_window_deadline_and_budget,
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


def test_closure_file_mutation_and_missing_rejected(tmp_path: Path):
    """Ensure missing closure files or mutated file SHA256 are detected and rejected."""
    repo = tmp_path / "repo"
    repo.mkdir()
    f1 = repo / "f1.py"
    f1.write_text("print('clean')\n", encoding="utf-8")
    sha1 = compute_sha256(f1)

    # Expected manifest expects f1 with different sha, and missing f2
    manifest = {
        "commit": "testcommit123",
        "files": {
            "f1.py": "0000000000000000000000000000000000000000000000000000000000000000",
            "f2.py": "1111111111111111111111111111111111111111111111111111111111111111",
        },
    }

    res = verify_source_closure(
        repo_root=repo,
        expected_manifest=manifest,
        expected_commit="testcommit123",
        parent_approval={"approved": True, "approval_token": "token_ok"},
        files_to_check=["f1.py", "f2.py"],
    )
    assert res["ready"] is False
    assert res["missing_files_count"] == 1
    assert res["hash_mutations_count"] == 1
    assert "FILE_HASH_MUTATIONS" in res["status"]
    assert "MISSING_CLOSURE_FILES" in res["status"]


def test_parent_approval_missing_yields_not_approved(tmp_path: Path):
    """Ensure lack of authentic parent admission material keeps status as NOT_APPROVED."""
    repo = tmp_path / "repo"
    repo.mkdir()
    f1 = repo / "f1.py"
    f1.write_text("print('clean')\n", encoding="utf-8")
    sha1 = compute_sha256(f1)

    manifest = {"commit": "commit_ok", "files": {"f1.py": sha1}}

    # No parent approval
    res = verify_source_closure(
        repo_root=repo,
        expected_manifest=manifest,
        expected_commit="commit_ok",
        parent_approval=None,
        files_to_check=["f1.py"],
    )
    assert res["ready"] is False
    assert res["parent_approved"] is False
    assert "NOT_APPROVED" in res["status"]
    assert "NO_PARENT_APPROVAL_MATERIAL_PRESENT" in res["parent_status_reason"]


def test_path_escaping_and_collision_rejected():
    """Ensure ../../ path escaping and historical run collision are strictly rejected."""
    # 1. Escaping via ..
    res_escape = evaluate_isolated_paths(
        target_run_dir="/data/census_work/../escaped_dir",
    )
    assert res_escape["pass"] is False
    assert any("RUN_DIR_CONTAINS_PARENT_DIR_ESCAPING" in v for v in res_escape["violations"])

    # 2. Collision with historical run directory
    res_collide = evaluate_isolated_paths(
        target_run_dir="/data/census_work/t009_nodeactivate_owner",
    )
    assert res_collide["pass"] is False
    assert any("RUN_DIR_COLLIDES_WITH_HISTORICAL_DIR" in v for v in res_collide["violations"])

    # 3. Clean isolated directory passes
    res_ok = evaluate_isolated_paths(
        target_run_dir="/data/census_work/t009_shadowfill_run_unique_fresh",
    )
    assert res_ok["pass"] is True


def test_timing_deadline_insufficient_or_expired_rejected():
    """Ensure expired window or deadline margin shortfall against unmanipulated time is rejected."""
    fixed_now = 1791510000.0

    # Case 1: Deadline shortfall (< 11100s margin)
    timing_shortfall = {
        "not_before": fixed_now,
        "start": fixed_now + 10.0,
        "hard_deadline": fixed_now + 5000.0,  # Only 4990s available! Required 11100s
        "start_authorization_expires": fixed_now + 600.0,
        "requested_duration": 10800.0,
        "prep_margin": 180.0,
        "cleanup_margin": 120.0,
        "claimed_continuous_durable": True,
        "allows_walltime_borrowing": False,
    }
    res_short = evaluate_window_deadline_and_budget(timing_shortfall, now=fixed_now)
    assert res_short["pass"] is False
    assert any("INSUFFICIENT_WINDOW_TO_HARD_DEADLINE" in v for v in res_short["violations"])
    assert "diff=6110.0s" in res_short["status"]

    # Case 2: Authorization expired
    timing_expired = {
        "not_before": fixed_now - 1000.0,
        "start": fixed_now - 500.0,
        "hard_deadline": fixed_now + 20000.0,
        "start_authorization_expires": fixed_now - 50.0,  # Expired!
        "requested_duration": 10800.0,
        "prep_margin": 180.0,
        "cleanup_margin": 120.0,
        "claimed_continuous_durable": True,
        "allows_walltime_borrowing": False,
    }
    res_exp = evaluate_window_deadline_and_budget(timing_expired, now=fixed_now)
    assert res_exp["pass"] is False
    assert any("START_AUTHORIZATION_EXPIRED" in v for v in res_exp["violations"])


def test_timing_degenerate_nan_inf_negative():
    """Ensure NaN, Infinity, negative or invalid timestamps report DEGENERATE."""
    res_nan = evaluate_window_deadline_and_budget(
        {
            "not_before": float("nan"),
            "start": 100.0,
            "hard_deadline": 20000.0,
            "start_authorization_expires": 200.0,
            "requested_duration": 10800.0,
            "prep_margin": 180.0,
            "cleanup_margin": 120.0,
        },
        now=10.0,
    )
    assert res_nan["status"] == "DEGENERATE"
    assert res_nan["pass"] is False

    res_inf = evaluate_window_deadline_and_budget(
        {
            "not_before": 0.0,
            "start": 100.0,
            "hard_deadline": float("inf"),
            "start_authorization_expires": 200.0,
            "requested_duration": 10800.0,
            "prep_margin": 180.0,
            "cleanup_margin": 120.0,
        },
        now=10.0,
    )
    assert res_inf["status"] == "DEGENERATE"
    assert res_inf["pass"] is False


def test_preflight_missing_yields_not_run_and_unknown():
    """Ensure missing preflight evidence returns NOT_RUN and UNKNOWN, never free or healthy."""
    eval_res = evaluate_preflight_evidence(None)
    assert eval_res["preflight_status"] == "NOT_RUN"
    assert eval_res["node_health"] == "UNKNOWN"
    assert eval_res["passed"] is False


def test_stale_pid_reuse_rejected():
    """Ensure stale PID reuse from historical runs across 5 processes is detected and rejected."""
    historical_pids = [1001, 1002, 1003, 1004, 1005]

    sample_evidence = {
        "processes": {
            "owner": {"pid": 1001, "startticks": 100, "boot_id": "b1", "exe": "/usr/bin/python3", "cwd": "/data/census_work/run", "argv": ["a"], "source_sha256": "s1"},
            "launcher": {"pid": 2002, "startticks": 101, "boot_id": "b1", "exe": "/usr/bin/python3", "cwd": "/data/census_work/run", "argv": ["a"], "source_sha256": "s2"},
            "gate": {"pid": 2003, "startticks": 102, "boot_id": "b1", "exe": "/usr/bin/python3", "cwd": "/data/census_work/run", "argv": ["a"], "source_sha256": "s3"},
            "health": {"pid": 2004, "startticks": 103, "boot_id": "b1", "exe": "/usr/bin/python3", "cwd": "/data/census_work/run", "argv": ["a"], "source_sha256": "s4"},
            "log": {"pid": 2005, "startticks": 104, "boot_id": "b1", "exe": "/usr/bin/python3", "cwd": "/data/census_work/run", "argv": ["a"], "source_sha256": "s5"},
        },
        "health_age_seconds": 0.5,
        "consumer_lag_seconds": 0.5,
        "observed_clock": 1000.0,
        "root_disk_usage_pct": 50.0,
        "data_disk_usage_pct": 60.0,
        "port_18600_exclusive": True,
        "p4_marker_present": False,
    }
    eval_res = evaluate_preflight_evidence(sample_evidence, historical_pids=historical_pids, now=1000.0)
    assert eval_res["preflight_status"] == "REJECTED_STALE_PID"
    assert eval_res["reused_stale_pid"] is True
    assert eval_res["passed"] is False


def test_5_process_binding_missing_role_or_tuple():
    """Ensure missing process roles (e.g. missing log) or malformed tuple fields are rejected."""
    # Missing 'log' role
    incomplete_roles = {
        "processes": {
            "owner": {"pid": 2001, "startticks": 100, "boot_id": "b1", "exe": "/usr/bin/python3", "cwd": "/data/census_work/run", "argv": ["a"], "source_sha256": "s1"},
            "launcher": {"pid": 2002, "startticks": 101, "boot_id": "b1", "exe": "/usr/bin/python3", "cwd": "/data/census_work/run", "argv": ["a"], "source_sha256": "s2"},
            "gate": {"pid": 2003, "startticks": 102, "boot_id": "b1", "exe": "/usr/bin/python3", "cwd": "/data/census_work/run", "argv": ["a"], "source_sha256": "s3"},
            "health": {"pid": 2004, "startticks": 103, "boot_id": "b1", "exe": "/usr/bin/python3", "cwd": "/data/census_work/run", "argv": ["a"], "source_sha256": "s4"},
            # missing log
        },
        "health_age_seconds": 0.5,
        "consumer_lag_seconds": 0.5,
        "observed_clock": 1000.0,
        "root_disk_usage_pct": 50.0,
        "data_disk_usage_pct": 60.0,
        "port_18600_exclusive": True,
    }
    res = evaluate_preflight_evidence(incomplete_roles, now=1000.0)
    assert res["passed"] is False
    assert any("MISSING_PROCESS_ROLES" in v for v in res["violations"])


def test_boot_id_mutation_or_drift_rejected():
    """Ensure differing boot_ids among processes or mismatch with expected boot_id is rejected."""
    differing_boots = {
        "processes": {
            "owner": {"pid": 2001, "startticks": 100, "boot_id": "boot_alpha", "exe": "/usr/bin/python3", "cwd": "/data/census_work/run", "argv": ["a"], "source_sha256": "s1"},
            "launcher": {"pid": 2002, "startticks": 101, "boot_id": "boot_alpha", "exe": "/usr/bin/python3", "cwd": "/data/census_work/run", "argv": ["a"], "source_sha256": "s2"},
            "gate": {"pid": 2003, "startticks": 102, "boot_id": "boot_alpha", "exe": "/usr/bin/python3", "cwd": "/data/census_work/run", "argv": ["a"], "source_sha256": "s3"},
            "health": {"pid": 2004, "startticks": 103, "boot_id": "boot_beta", "exe": "/usr/bin/python3", "cwd": "/data/census_work/run", "argv": ["a"], "source_sha256": "s4"}, # Mismatch!
            "log": {"pid": 2005, "startticks": 104, "boot_id": "boot_alpha", "exe": "/usr/bin/python3", "cwd": "/data/census_work/run", "argv": ["a"], "source_sha256": "s5"},
        },
        "health_age_seconds": 0.5,
        "consumer_lag_seconds": 0.5,
        "observed_clock": 1000.0,
        "root_disk_usage_pct": 50.0,
        "data_disk_usage_pct": 60.0,
        "port_18600_exclusive": True,
    }
    res = evaluate_preflight_evidence(differing_boots, now=1000.0)
    assert res["passed"] is False
    assert any("INCONSISTENT_BOOT_IDS_ACROSS_PROCESSES" in v for v in res["violations"])


def test_health_age_expired_despite_marker_one():
    """Ensure health age > 1.0s fails even if health fresh marker was claimed 1."""
    stale_health = {
        "processes": {
            "owner": {"pid": 2001, "startticks": 100, "boot_id": "boot_ok", "exe": "/usr/bin/python3", "cwd": "/data/census_work/run", "argv": ["a"], "source_sha256": "s1"},
            "launcher": {"pid": 2002, "startticks": 101, "boot_id": "boot_ok", "exe": "/usr/bin/python3", "cwd": "/data/census_work/run", "argv": ["a"], "source_sha256": "s2"},
            "gate": {"pid": 2003, "startticks": 102, "boot_id": "boot_ok", "exe": "/usr/bin/python3", "cwd": "/data/census_work/run", "argv": ["a"], "source_sha256": "s3"},
            "health": {"pid": 2004, "startticks": 103, "boot_id": "boot_ok", "exe": "/usr/bin/python3", "cwd": "/data/census_work/run", "argv": ["a"], "source_sha256": "s4"},
            "log": {"pid": 2005, "startticks": 104, "boot_id": "boot_ok", "exe": "/usr/bin/python3", "cwd": "/data/census_work/run", "argv": ["a"], "source_sha256": "s5"},
        },
        "fresh_marker": 1,  # Claimed 1!
        "health_age_seconds": 1.4,  # > 1.0s expired!
        "consumer_lag_seconds": 0.5,
        "observed_clock": 1000.0,
        "root_disk_usage_pct": 50.0,
        "data_disk_usage_pct": 60.0,
        "port_18600_exclusive": True,
    }
    res = evaluate_preflight_evidence(stale_health, now=1000.0)
    assert res["passed"] is False
    assert any("HEALTH_AGE_EXCEEDED" in v for v in res["violations"])


def test_consumer_lag_exceeded_despite_count_valid():
    """Ensure consumer lag > 2.0s fails even if consumer count is valid (1 <= 2)."""
    laggy_consumer = {
        "processes": {
            "owner": {"pid": 2001, "startticks": 100, "boot_id": "boot_ok", "exe": "/usr/bin/python3", "cwd": "/data/census_work/run", "argv": ["a"], "source_sha256": "s1"},
            "launcher": {"pid": 2002, "startticks": 101, "boot_id": "boot_ok", "exe": "/usr/bin/python3", "cwd": "/data/census_work/run", "argv": ["a"], "source_sha256": "s2"},
            "gate": {"pid": 2003, "startticks": 102, "boot_id": "boot_ok", "exe": "/usr/bin/python3", "cwd": "/data/census_work/run", "argv": ["a"], "source_sha256": "s3"},
            "health": {"pid": 2004, "startticks": 103, "boot_id": "boot_ok", "exe": "/usr/bin/python3", "cwd": "/data/census_work/run", "argv": ["a"], "source_sha256": "s4"},
            "log": {"pid": 2005, "startticks": 104, "boot_id": "boot_ok", "exe": "/usr/bin/python3", "cwd": "/data/census_work/run", "argv": ["a"], "source_sha256": "s5"},
        },
        "consumer_count": 1,  # <= 2 valid!
        "consumer_lag_seconds": 3.0,  # > 2.0s exceeded!
        "health_age_seconds": 0.5,
        "observed_clock": 1000.0,
        "root_disk_usage_pct": 50.0,
        "data_disk_usage_pct": 60.0,
        "port_18600_exclusive": True,
    }
    res = evaluate_preflight_evidence(laggy_consumer, now=1000.0)
    assert res["passed"] is False
    assert any("CONSUMER_LAG_EXCEEDED" in v for v in res["violations"])


def test_non_finite_or_high_disk_usage_rejected():
    """Ensure non-finite (Infinity/NaN) or high (>= 85%) disk usage is rejected."""
    # Case 1: Infinity disk
    inf_disk = {
        "processes": {
            "owner": {"pid": 2001, "startticks": 100, "boot_id": "boot_ok", "exe": "/usr/bin/python3", "cwd": "/data/census_work/run", "argv": ["a"], "source_sha256": "s1"},
            "launcher": {"pid": 2002, "startticks": 101, "boot_id": "boot_ok", "exe": "/usr/bin/python3", "cwd": "/data/census_work/run", "argv": ["a"], "source_sha256": "s2"},
            "gate": {"pid": 2003, "startticks": 102, "boot_id": "boot_ok", "exe": "/usr/bin/python3", "cwd": "/data/census_work/run", "argv": ["a"], "source_sha256": "s3"},
            "health": {"pid": 2004, "startticks": 103, "boot_id": "boot_ok", "exe": "/usr/bin/python3", "cwd": "/data/census_work/run", "argv": ["a"], "source_sha256": "s4"},
            "log": {"pid": 2005, "startticks": 104, "boot_id": "boot_ok", "exe": "/usr/bin/python3", "cwd": "/data/census_work/run", "argv": ["a"], "source_sha256": "s5"},
        },
        "health_age_seconds": 0.5,
        "consumer_lag_seconds": 0.5,
        "observed_clock": 1000.0,
        "root_disk_usage_pct": float("inf"),
        "data_disk_usage_pct": 60.0,
        "port_18600_exclusive": True,
    }
    res_inf = evaluate_preflight_evidence(inf_disk, now=1000.0)
    assert res_inf["passed"] is False
    assert any("root_disk_NOT_FINITE" in v for v in res_inf["violations"])

    # Case 2: High disk usage >= 85%
    high_disk = {
        "processes": inf_disk["processes"],
        "health_age_seconds": 0.5,
        "consumer_lag_seconds": 0.5,
        "observed_clock": 1000.0,
        "root_disk_usage_pct": 85.5,
        "data_disk_usage_pct": 40.0,
        "port_18600_exclusive": True,
    }
    res_high = evaluate_preflight_evidence(high_disk, now=1000.0)
    assert res_high["passed"] is False
    assert any("root_disk_USAGE_HIGH" in v for v in res_high["violations"])


def test_empty_sample_yields_unknown_null_no_dummy_dn1():
    """Ensure missing / null data sample returns UNKNOWN without synthetic dummy dn1 injection."""
    res_none = evaluate_period_isolation(None)
    assert res_none["status"] == "UNKNOWN"
    assert res_none["pass"] is False
    assert res_none["records_evaluated"] == 0

    res_empty_records = evaluate_period_isolation({"records": []})
    assert res_empty_records["status"] == "DEGENERATE"
    assert res_empty_records["pass"] is False


def test_period_isolation_rejects_pre_event_and_86min_stitching():
    """Ensure records earlier than event timestamp or containing historical 86min are rejected."""
    # Record 1 is pre-event timestamp (before 1791504960.0)
    # Record 2 stitches legacy 86min window
    bad_sample = {
        "records": [
            {
                "timestamp": EVENT_DELAYED_FEED_EPOCH - 100.0,  # Pre-event!
                "regime": "DELAYED_FEED_ONLY",
                "run_id": "run_new",
            },
            {
                "timestamp": EVENT_DELAYED_FEED_EPOCH + 100.0,
                "regime": "DELAYED_FEED_ONLY",
                "run_id": "legacy_86min_window_run",  # Historical stitching!
            },
            {
                "timestamp": EVENT_DELAYED_FEED_EPOCH + 200.0,
                "regime": "NORMAL_FEED",  # Invalid regime!
                "run_id": "run_new",
            },
            {
                "timestamp": EVENT_DELAYED_FEED_EPOCH + 300.0,
                "regime": "DELAYED_FEED_ONLY",
                "run_id": "run_new",
                "is_chain_block_timestamp": True,  # Impersonating observed clock!
            },
        ]
    }
    res = evaluate_period_isolation(bad_sample)
    assert res["pass"] is False
    assert any("PRE_EVENT_TIMESTAMP" in v for v in res["violations"])
    assert any("HISTORICAL_86MIN_STITCHING_DETECTED" in v for v in res["violations"])
    assert any("INVALID_REGIME" in v for v in res["violations"])
    assert any("CHAIN_TIMESTAMP_IMPERSONATING_OBSERVED_CLOCK" in v for v in res["violations"])


def test_candidate_contract_generation_discipline(tmp_path: Path):
    """Ensure candidate contract correctly asserts candidate=true, accepted=false, node_action_permitted=false."""
    fake_repo = tmp_path / "repo"
    tools_dir = fake_repo / "tools" / "chain_census"
    tools_dir.mkdir(parents=True, exist_ok=True)

    out_dir = tmp_path / "output_contract"
    contract = generate_candidate_contract(
        repo_root=fake_repo,
        output_dir=out_dir,
        timing_contract=None,
        preflight_evidence=None,
        data_sample=None,
        now=1791510000.0,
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
    assert contract["period_isolation_evaluation"]["status"] == "UNKNOWN"
    assert (out_dir / "candidate_newwindow_contract.json").is_file()
    assert (out_dir / "candidate_source_manifest.json").is_file()
