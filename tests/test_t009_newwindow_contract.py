#!/usr/bin/env python3
"""tests/test_t009_newwindow_contract.py

Offline adversarial test suite for the T009 new window contract preparer.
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
import hashlib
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
    discover_runtime_python_closure,
    verify_source_closure,
    evaluate_isolated_paths,
    evaluate_window_deadline_and_budget,
    evaluate_preflight_evidence,
    evaluate_period_isolation,
    generate_candidate_contract,
    compute_sha256,
    STANDARD_CLOSURE_FILES,
)


def make_preflight(now=1000.0):
    roles = ["owner", "launcher", "gate", "health", "log"]
    sha_map = {role: (str(i + 1) * 64) for i, role in enumerate(roles)}
    bindings = {}
    expected = {}
    for i, role in enumerate(roles):
        expected[role] = {
            "pid": 2001 + i,
            "startticks": 100 + i,
            "boot_id": "boot_ok",
            "exe": "/usr/bin/python3",
            "cwd": "/data/census_work/run",
            "argv": [role, "--run", "run"],
            "source_sha256": sha_map[role],
        }
        bindings[role] = {**expected[role], "observed_at": now}
    evidence = {
        "processes": bindings,
        "health_age_seconds": 0.5,
        "consumer_lag_seconds": 0.5,
        "observed_clock": now,
        "root_disk_usage_pct": 50.0,
        "data_disk_usage_pct": 60.0,
        "port_18600_exclusive": True,
        "p4_marker_present": False,
    }
    return evidence, expected, sha_map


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


def _runtime_fixture(root: Path):
    owner = root / "tools/chain_census/t009_nodeactivate_owner.py"
    owner.parent.mkdir(parents=True, exist_ok=True)
    owner.write_text(
        "from pathlib import Path\n"
        "import subprocess, sys\n"
        "ROOT = Path(__file__).resolve().parents[2]\n"
        "subprocess.Popen([sys.executable, str(ROOT / 'tools/chain_census/nodeonly_supervisor.py')])\n",
        encoding="utf-8",
    )
    (owner.parent / "nodeonly_supervisor.py").write_text(
        "import subprocess, sys\n"
        "subprocess.Popen([sys.executable, 'tools/chain_census/t009_shadowfiller.py'])\n",
        encoding="utf-8",
    )
    (owner.parent / "t009_shadowfiller.py").write_text("import time\nnow = time.time()\n", encoding="utf-8")
    return owner


def test_runtime_closure_ignores_test_only_envclock_string(tmp_path: Path):
    root = tmp_path / "repo"
    owner = _runtime_fixture(root)
    tests = root / "tests"
    tests.mkdir()
    (tests / "test_fixture.py").write_text(
        "# CENSUS_CONTROLLED_CLOCK_EPOCH is a forbidden production input\n"
        "fixture = \"os.environ.get('CENSUS_CONTROLLED_CLOCK_EPOCH')\"\n",
        encoding="utf-8",
    )

    closure = discover_runtime_python_closure(root)
    assert closure["pass"]
    assert "tests/test_fixture.py" not in closure["files"]
    assert not audit_source_for_envclock(owner)[0]


def test_runtime_closure_scans_test_path_when_production_argv_references_it(tmp_path: Path):
    root = tmp_path / "repo"
    owner = _runtime_fixture(root)
    source = owner.read_text(encoding="utf-8").replace(
        "subprocess.Popen([sys.executable, str(ROOT / 'tools/chain_census/nodeonly_supervisor.py')])",
        "subprocess.Popen([sys.executable, str(ROOT / 'tests/evil_clock.py')])",
    )
    owner.write_text(source, encoding="utf-8")
    evil = root / "tests/evil_clock.py"
    evil.parent.mkdir(parents=True)
    evil.write_text(
        "import os\n"
        "clock = os.environ.get('CENSUS_CONTROLLED_CLOCK_EPOCH')\n",
        encoding="utf-8",
    )

    closure = discover_runtime_python_closure(root)
    assert closure["pass"]
    assert "tests/evil_clock.py" in closure["files"]
    assert audit_source_for_envclock(evil)[0]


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
    assert res["hash_mutations_count"] >= 1
    assert "FILE_HASH_MUTATIONS" in res["status"]
    assert "MISSING_CLOSURE_FILES" in res["status"]
    assert res["parent_approved"] is False
    assert "FULL_17_FILEMAP_MISSING_OR_MISMATCH" in res["rejection_reasons"]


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


def test_missing_source_expectations_and_fake_approval_token_fail_closed(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "f1.py").write_text("pass\n", encoding="utf-8")
    fake = {"approved": True, "approval_token": "arbitrary-nonempty-string"}
    res = verify_source_closure(
        repo_root=repo,
        expected_manifest={"files": {"f1.py": compute_sha256(repo / "f1.py")}},
        expected_commit=None,
        parent_approval=fake,
        files_to_check=["f1.py"],
    )
    assert not res["ready"]
    assert not res["commit_match"]
    assert not res["manifest_sha256_match"]
    assert not res["parent_approved"]
    assert any("PACKAGE_SHA_MISSING" in reason for reason in res["rejection_reasons"])

    manifest_commit_mismatch = verify_source_closure(
        repo_root=repo,
        expected_manifest={"commit": "a" * 40, "files": {"f1.py": compute_sha256(repo / "f1.py")}},
        expected_commit="b" * 40,
        files_to_check=["f1.py"],
    )
    assert not manifest_commit_mismatch["commit_match"]
    assert any("MANIFEST_COMMIT_MISMATCH" in reason for reason in manifest_commit_mismatch["rejection_reasons"])


def test_source_closure_requires_complete_17_file_package_map():
    res = verify_source_closure(repo_root=Path("/nonexistent"), parent_approval={"approved": True, "approval_token": "x"})
    assert not res["ready"]
    assert res["total_files_checked"] == 17
    assert not res["full_filemap_match"]


def test_complete_package_archive_validates_without_self_hash_fixed_point(tmp_path: Path):
    # TEST_ONLY_SIMULATION: the internal source manifest intentionally carries
    # a prior self-entry; the external manifest binds its actual file SHA.
    package = tmp_path / "package"
    package.mkdir()
    commit = "c" * 40
    for rel in STANDARD_CLOSURE_FILES:
        if rel == "source_manifest.json":
            continue
        target = package / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("clean\n", encoding="utf-8")
    internal_files = {rel: compute_sha256(package / rel) for rel in STANDARD_CLOSURE_FILES if rel != "source_manifest.json"}
    internal_files["source_manifest.json"] = "a" * 64
    internal_manifest = {"commit": commit, "files_count": 17, "files": internal_files}
    (package / "source_manifest.json").write_text(json.dumps(internal_manifest, sort_keys=True) + "\n", encoding="utf-8")
    outer_files = {rel: compute_sha256(package / rel) for rel in STANDARD_CLOSURE_FILES}
    outer_manifest = {"commit": commit, "files_count": 17, "files": outer_files}
    archive = tmp_path / "source.tar.gz"
    import tarfile
    with tarfile.open(archive, "w:gz") as tar:
        for rel in STANDARD_CLOSURE_FILES:
            tar.add(package / rel, arcname=f"package/{rel}")
    canonical_sha = hashlib.sha256(json.dumps(outer_manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
    result = verify_source_closure(
        repo_root=package,
        expected_manifest=outer_manifest,
        expected_manifest_sha256=canonical_sha,
        expected_commit=commit,
        package_file_sha_map=outer_files,
        package_sha256=compute_sha256(archive),
        actual_package_path=archive,
        run_id="TEST_ONLY_SIMULATION",
    )
    assert result["commit_match"]
    assert result["manifest_sha256_match"]
    assert result["full_filemap_match"]
    assert result["actual_package_file_map_match"]
    assert result["package_internal_nonrecursive_filemap_match"]
    assert not result["parent_approved"]
    assert not result["ready"]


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
        target_source_dir="/data/census_work/source_unique_fresh",
        run_id="t009_shadowfill_run_unique_fresh",
    )
    assert res_ok["pass"] is True
    evil_root = evaluate_isolated_paths(
        target_run_dir="/data/census_work_evil/run",
        target_source_dir="/data/census_work/source_run",
        run_id="run",
    )
    assert not evil_root["pass"]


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


def test_timing_missing_fields_and_expired_authorization_fail_closed():
    assert evaluate_window_deadline_and_budget({}, now=1000.0)["status"] == "DEGENERATE"
    assert evaluate_window_deadline_and_budget({}, now=True)["status"] == "DEGENERATE"
    expired = {
        "not_before": 900.0, "start": 950.0, "hard_deadline": 13000.0,
        "start_authorization_expires": 999.0, "requested_duration": 10800.0,
        "prep_margin": 180.0, "cleanup_margin": 120.0,
        "claimed_continuous_durable": True, "allows_walltime_borrowing": False,
    }
    result = evaluate_window_deadline_and_budget(expired, now=1000.0)
    assert not result["pass"]
    assert any("START_AUTHORIZATION_EXPIRED" in item for item in result["violations"])


def test_preflight_missing_yields_not_run_and_unknown():
    """Ensure missing preflight evidence returns NOT_RUN and UNKNOWN, never free or healthy."""
    eval_res = evaluate_preflight_evidence(None)
    assert eval_res["preflight_status"] == "NOT_RUN"
    assert eval_res["node_health"] == "UNKNOWN"
    assert eval_res["passed"] is False
    evidence, _, _ = make_preflight()
    missing_expected = evaluate_preflight_evidence(evidence, now=1000.0)
    assert missing_expected["preflight_status"] == "NOT_RUN"
    assert missing_expected["node_health"] == "UNKNOWN"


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
    _, expected, sha_map = make_preflight()
    sample_evidence, _, _ = make_preflight()
    sample_evidence["processes"]["owner"]["pid"] = 1001
    eval_res = evaluate_preflight_evidence(sample_evidence, expected_source_sha_map=sha_map, expected_process_bindings=expected, historical_pids=historical_pids, now=1000.0)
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
    _, expected, sha_map = make_preflight()
    res = evaluate_preflight_evidence(incomplete_roles, expected_source_sha_map=sha_map, expected_process_bindings=expected, now=1000.0)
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
    _, expected, sha_map = make_preflight()
    res = evaluate_preflight_evidence(differing_boots, expected_source_sha_map=sha_map, expected_process_bindings=expected, now=1000.0)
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
    _, expected, sha_map = make_preflight()
    res = evaluate_preflight_evidence(stale_health, expected_source_sha_map=sha_map, expected_process_bindings=expected, now=1000.0)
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
    _, expected, sha_map = make_preflight()
    res = evaluate_preflight_evidence(laggy_consumer, expected_source_sha_map=sha_map, expected_process_bindings=expected, now=1000.0)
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
    _, expected, sha_map = make_preflight()
    res_inf = evaluate_preflight_evidence(inf_disk, expected_source_sha_map=sha_map, expected_process_bindings=expected, now=1000.0)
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
    res_high = evaluate_preflight_evidence(high_disk, expected_source_sha_map=sha_map, expected_process_bindings=expected, now=1000.0)
    assert res_high["passed"] is False
    assert any("root_disk_USAGE_HIGH" in v for v in res_high["violations"])


def test_preflight_rejects_missing_expected_role_stale_ticks_source_and_negative_disk():
    evidence, expected, sha_map = make_preflight()
    expected.pop("log")
    result = evaluate_preflight_evidence(evidence, expected_source_sha_map=sha_map, expected_process_bindings=expected, now=1000.0)
    assert not result["passed"]
    assert "EXPECTED_ROLE_SET_INCOMPLETE" in result["violations"]

    evidence, expected, sha_map = make_preflight()
    evidence["processes"]["owner"]["startticks"] += 1
    evidence["processes"]["gate"]["source_sha256"] = "bad"
    evidence["processes"]["health"]["observed_at"] = 900.0
    evidence["data_disk_usage_pct"] = -1.0
    result = evaluate_preflight_evidence(evidence, expected_source_sha_map=sha_map, expected_process_bindings=expected, now=1000.0)
    assert not result["passed"]
    assert any("PROCESS_BINDING_MISMATCH(owner.startticks)" in item for item in result["violations"])
    assert any("SOURCE_SHA_MISSING_OR_MISMATCH(gate)" in item for item in result["violations"])
    assert any("PROCESS_OBSERVATION_STALE_OR_FUTURE(health" in item for item in result["violations"])
    assert any("data_disk_NEGATIVE" in item for item in result["violations"])

    evidence, expected, sha_map = make_preflight()
    evidence["root_disk_usage_pct"] = True
    result = evaluate_preflight_evidence(evidence, expected_source_sha_map=sha_map, expected_process_bindings=expected, now=1000.0)
    assert not result["passed"]
    assert any("root_disk_INVALID_FLOAT" in item for item in result["violations"])


def test_preflight_rejects_boolean_id_time_and_future_clock():
    evidence, expected, sha_map = make_preflight()
    assert evaluate_preflight_evidence(evidence, expected_source_sha_map=sha_map, expected_process_bindings=expected, now=True)["passed"] is False
    evidence["processes"]["owner"]["pid"] = True
    evidence["processes"]["launcher"]["startticks"] = True
    evidence["health_age_seconds"] = -0.1
    evidence["consumer_lag_seconds"] = -0.1
    evidence["observed_clock"] = 1000.1
    result = evaluate_preflight_evidence(evidence, expected_source_sha_map=sha_map, expected_process_bindings=expected, now=1000.0)
    assert not result["passed"]
    assert any("INVALID_PID(owner=True)" in item for item in result["violations"])
    assert any("INVALID_STARTTICKS(launcher=True)" in item for item in result["violations"])
    assert any("HEALTH_AGE_EXCEEDED" in item for item in result["violations"])
    assert any("CONSUMER_LAG_EXCEEDED" in item for item in result["violations"])
    assert any("OBSERVED_CLOCK_IN_FUTURE" in item for item in result["violations"])


def test_empty_sample_yields_unknown_null_no_dummy_dn1():
    """Ensure missing / null data sample returns UNKNOWN without synthetic dummy dn1 injection."""
    res_none = evaluate_period_isolation(None)
    assert res_none["status"] == "UNKNOWN"
    assert res_none["pass"] is False
    assert res_none["records_evaluated"] == 0

    res_empty_records = evaluate_period_isolation({"records": []})
    assert res_empty_records["status"] == "UNKNOWN"
    assert res_empty_records["pass"] is False
    assert res_empty_records["records_evaluated"] is None
    no_records_count = evaluate_period_isolation({"record_count": 1, "includes_pre_delayed_feed": False, "feed_mode": "DELAYED_FEED_ONLY"})
    assert no_records_count["status"] == "UNKNOWN"
    assert no_records_count["records_evaluated"] is None


def test_period_sample_cannot_combine_delayed_records_from_different_runs():
    sample = {"records": []}
    for run_id, offset in [("new_run_a", 10), ("new_run_b", 20)]:
        sample["records"].append({
            "timestamp": EVENT_DELAYED_FEED_EPOCH + offset,
            "observed_at": EVENT_DELAYED_FEED_EPOCH + offset + 1,
            "regime": "DELAYED_FEED_ONLY",
            "run_id": run_id,
            "event": "DELAYED_FEED_ONLY",
            "event_epoch_seconds": EVENT_DELAYED_FEED_EPOCH,
            "source": "observed-test-source",
            "timestamp_basis": "independent_observed_wall_clock",
        })
    result = evaluate_period_isolation(sample)
    assert not result["pass"]
    assert any("MULTIPLE_RUN_IDS_CANNOT_BE_COMBINED" in item for item in result["violations"])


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
                "event": "DELAYED_FEED_ONLY", "event_epoch_seconds": EVENT_DELAYED_FEED_EPOCH,
                "source": "sample-source", "observed_at": EVENT_DELAYED_FEED_EPOCH + 1,
                "timestamp_basis": "independent_observed_wall_clock",
            },
            {
                "timestamp": EVENT_DELAYED_FEED_EPOCH + 100.0,
                "regime": "DELAYED_FEED_ONLY",
                "run_id": "legacy_86min_window_run",  # Historical stitching!
                "event": "DELAYED_FEED_ONLY", "event_epoch_seconds": EVENT_DELAYED_FEED_EPOCH,
                "source": "sample-source", "observed_at": EVENT_DELAYED_FEED_EPOCH + 101,
                "timestamp_basis": "independent_observed_wall_clock",
            },
            {
                "timestamp": EVENT_DELAYED_FEED_EPOCH + 200.0,
                "regime": "NORMAL_FEED",  # Invalid regime!
                "run_id": "run_new",
                "event": "NORMAL_FEED", "event_epoch_seconds": EVENT_DELAYED_FEED_EPOCH,
                "source": "sample-source", "observed_at": EVENT_DELAYED_FEED_EPOCH + 201,
                "timestamp_basis": "independent_observed_wall_clock",
            },
            {
                "timestamp": EVENT_DELAYED_FEED_EPOCH + 300.0,
                "regime": "DELAYED_FEED_ONLY",
                "run_id": "run_new",
                "is_chain_block_timestamp": True,  # Impersonating observed clock!
                "event": "DELAYED_FEED_ONLY", "event_epoch_seconds": EVENT_DELAYED_FEED_EPOCH,
                "source": "sample-source", "observed_at": EVENT_DELAYED_FEED_EPOCH + 301,
                "timestamp_basis": "independent_observed_wall_clock",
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
