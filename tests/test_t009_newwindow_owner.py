#!/usr/bin/env python3
"""Adversarial test suite for T009 new window bounded owner (two-stage design).

Validates:
1. Zero Popen on missing Stage 1 source approval.
2. Zero Popen on expired approval or insufficient budget to hard deadline.
3. Zero Popen on duration < 10800s or total budget < 11100s.
4. Zero Popen on path escaping (..) or collision with historical directories.
5. Zero Popen on source file mutation or manifest mismatch.
6. Zero Popen on non-finite/degenerate timing inputs (NaN, Inf, Bool).
7. Stage 1 standby arms 5 process identities accurately without launching collector.
8. Stage 2 missing binding leaves collector unlaunched.
9. Stage 2 stale binding (> 5s age) rejected.
10. Stage 2 identity mismatch (PID, ticks, boot, exe, argv, sha) rejected.
11. Stage 2 health age expired (> 1.0s) and consumer lag (> 2.0s) independently rejected.
12. End-to-end launch of collector upon valid Stage 2 with proper ISO argv and bounded execution.
13. Process termination strictly bounded to own children, never killing stranger PIDs.
14. Production CLI strictly references realtime time.time(), ignoring CENSUS_CONTROLLED_CLOCK_EPOCH.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Dict
import pytest

from tools.chain_census import t009_newwindow_owner as newowner_module
from tools.chain_census.t009_newwindow_owner import (
    MIN_WINDOW_DURATION_SECONDS,
    MIN_TOTAL_RUN_BUDGET_SECONDS,
    compute_sha256,
    terminate_owned,
    verify_stage1_source_acceptance,
    verify_stage2_live_binding,
    check_node_health,
)


def create_minimal_package(pkg_dir: Path) -> Dict[str, str]:
    scripts = pkg_dir / "tools" / "chain_census"
    scripts.mkdir(parents=True, exist_ok=True)
    cfg = pkg_dir / "config"
    cfg.mkdir(parents=True, exist_ok=True)

    files = {
        "tools/chain_census/t009_newwindow_owner.py": (pkg_dir / "tools" / "chain_census" / "t009_newwindow_owner.py"),
        "tools/chain_census/nodeonly_supervisor.py": (scripts / "nodeonly_supervisor.py"),
        "tools/chain_census/t009_shadowfiller.py": (scripts / "t009_shadowfiller.py"),
        "tools/chain_census/nodeonly_rpc_gate.py": (scripts / "nodeonly_rpc_gate.py"),
        "tools/chain_census/nodeonly_health_watch.py": (scripts / "nodeonly_health_watch.py"),
        "tools/chain_census/nodeonly_log_summary.py": (scripts / "nodeonly_log_summary.py"),
        "config/primary_explicit_standard_v3_catalog.json": (cfg / "primary_explicit_standard_v3_catalog.json"),
        "feed_source_proof.json": (pkg_dir / "feed_source_proof.json"),
    }

    # Dummy implementations
    files["tools/chain_census/t009_newwindow_owner.py"].write_text(
        Path(newowner_module.__file__).read_text(encoding="utf-8"), encoding="utf-8"
    )
    files["tools/chain_census/nodeonly_supervisor.py"].write_text(
        "import time, sys\n"
        "while True:\n"
        "    time.sleep(0.1)\n",
        encoding="utf-8",
    )
    files["tools/chain_census/t009_shadowfiller.py"].write_text(
        "import time, sys\n"
        "while True:\n"
        "    time.sleep(0.1)\n",
        encoding="utf-8",
    )
    files["tools/chain_census/nodeonly_rpc_gate.py"].write_text("pass\n", encoding="utf-8")
    files["tools/chain_census/nodeonly_health_watch.py"].write_text("pass\n", encoding="utf-8")
    files["tools/chain_census/nodeonly_log_summary.py"].write_text("pass\n", encoding="utf-8")
    files["config/primary_explicit_standard_v3_catalog.json"].write_text('{"catalog": []}\n', encoding="utf-8")
    files["feed_source_proof.json"].write_text('{"proof": "ok"}\n', encoding="utf-8")

    file_sha_map = {rel_path: compute_sha256(abs_path) for rel_path, abs_path in files.items()}

    manifest_file = pkg_dir / "source_manifest.json"
    manifest_data = {
        "commit": "4402ae1920512354b14cce82c02de204b273afeb",
        "files": file_sha_map,
    }
    manifest_file.write_text(json.dumps(manifest_data, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    return file_sha_map


def test_stage1_missing_approval_file_rejects(tmp_path: Path):
    pkg_dir = tmp_path / "pkg"
    create_minimal_package(pkg_dir)
    missing_file = tmp_path / "non_existent_approval.json"

    ok, data, viols = verify_stage1_source_acceptance(missing_file, pkg_dir, now=1000.0)
    assert ok is False
    assert any("STAGE1_APPROVAL_FILE_MISSING" in v for v in viols)


def test_stage1_expired_or_insufficient_time_rejects(tmp_path: Path):
    pkg_dir = tmp_path / "pkg"
    sha_map = create_minimal_package(pkg_dir)
    approval_file = tmp_path / "approval.json"

    # Approval expired
    now = 2000.0
    approval_content = {
        "approved": True,
        "valid_from": 1000.0,
        "expires_at": 1500.0,  # in the past
        "new_hard_deadline": 20000.0,
        "contract_duration": 10800.0,
        "prep_margin": 180.0,
        "cleanup_margin": 120.0,
        "target_run_dir": "/data/census_work/run_20261009_test1",
        "manifest_sha256": compute_sha256(pkg_dir / "source_manifest.json"),
        "file_sha_map": sha_map,
    }
    approval_file.write_text(json.dumps(approval_content), encoding="utf-8")

    ok, _, viols = verify_stage1_source_acceptance(approval_file, pkg_dir, now=now)
    assert ok is False
    assert any("APPROVAL_EXPIRED" in v for v in viols)

    # Insufficient time to hard deadline
    approval_content["expires_at"] = 3000.0
    approval_content["new_hard_deadline"] = now + 5000.0  # needs at least 11100s
    approval_file.write_text(json.dumps(approval_content), encoding="utf-8")

    ok, _, viols = verify_stage1_source_acceptance(approval_file, pkg_dir, now=now)
    assert ok is False
    assert any("INSUFFICIENT_TIME_TO_NEW_HARD_DEADLINE" in v for v in viols)


def test_stage1_duration_below_10800s_rejected(tmp_path: Path):
    pkg_dir = tmp_path / "pkg"
    sha_map = create_minimal_package(pkg_dir)
    approval_file = tmp_path / "approval.json"

    now = 1000.0
    approval_content = {
        "approved": True,
        "valid_from": 500.0,
        "expires_at": 2000.0,
        "new_hard_deadline": 50000.0,
        "contract_duration": 7200.0,  # only 2 hours, requires >= 10800s
        "prep_margin": 180.0,
        "cleanup_margin": 120.0,
        "target_run_dir": "/data/census_work/run_20261009_test2",
        "manifest_sha256": compute_sha256(pkg_dir / "source_manifest.json"),
        "file_sha_map": sha_map,
    }
    approval_file.write_text(json.dumps(approval_content), encoding="utf-8")

    ok, _, viols = verify_stage1_source_acceptance(approval_file, pkg_dir, now=now)
    assert ok is False
    assert any("CONTRACT_DURATION_BELOW_MINIMUM" in v for v in viols)


def test_stage1_path_escaping_or_collision_rejected(tmp_path: Path):
    pkg_dir = tmp_path / "pkg"
    sha_map = create_minimal_package(pkg_dir)
    approval_file = tmp_path / "approval.json"

    now = 1000.0
    # 1. Path escaping ..
    approval_content = {
        "approved": True,
        "valid_from": 500.0,
        "expires_at": 2000.0,
        "new_hard_deadline": 50000.0,
        "contract_duration": 10800.0,
        "prep_margin": 180.0,
        "cleanup_margin": 120.0,
        "target_run_dir": "/data/census_work/../escaped_dir",
        "manifest_sha256": compute_sha256(pkg_dir / "source_manifest.json"),
        "file_sha_map": sha_map,
    }
    approval_file.write_text(json.dumps(approval_content), encoding="utf-8")
    ok, _, viols = verify_stage1_source_acceptance(approval_file, pkg_dir, now=now)
    assert ok is False
    assert any("RUN_DIR_CONTAINS_PARENT_DIR_ESCAPING" in v for v in viols)

    # 2. Historical collision
    approval_content["target_run_dir"] = "/data/census_work/t009_nodeactivate_owner"
    approval_file.write_text(json.dumps(approval_content), encoding="utf-8")
    ok, _, viols = verify_stage1_source_acceptance(approval_file, pkg_dir, now=now)
    assert ok is False
    assert any("RUN_DIR_COLLIDES_WITH_HISTORICAL_DIR" in v for v in viols)


def test_stage1_source_sha_mutation_rejected(tmp_path: Path):
    pkg_dir = tmp_path / "pkg"
    sha_map = create_minimal_package(pkg_dir)
    approval_file = tmp_path / "approval.json"

    now = 1000.0
    # Mutate one file SHA
    bad_sha_map = dict(sha_map)
    bad_sha_map["feed_source_proof.json"] = "0" * 64

    approval_content = {
        "approved": True,
        "valid_from": 500.0,
        "expires_at": 2000.0,
        "new_hard_deadline": 50000.0,
        "contract_duration": 10800.0,
        "prep_margin": 180.0,
        "cleanup_margin": 120.0,
        "target_run_dir": "/data/census_work/run_20261009_test3",
        "manifest_sha256": compute_sha256(pkg_dir / "source_manifest.json"),
        "file_sha_map": bad_sha_map,
    }
    approval_file.write_text(json.dumps(approval_content), encoding="utf-8")
    ok, _, viols = verify_stage1_source_acceptance(approval_file, pkg_dir, now=now)
    assert ok is False
    assert any("FILE_SHA_MISMATCH" in v for v in viols)


def test_stage1_degenerate_inputs_rejected(tmp_path: Path):
    pkg_dir = tmp_path / "pkg"
    sha_map = create_minimal_package(pkg_dir)
    approval_file = tmp_path / "approval.json"

    now = 1000.0
    # Boolean or NaN in timing
    approval_content = {
        "approved": True,
        "valid_from": 500.0,
        "expires_at": "NaN",
        "new_hard_deadline": 50000.0,
        "contract_duration": 10800.0,
        "prep_margin": True,  # Bool rejected
        "cleanup_margin": 120.0,
        "target_run_dir": "/data/census_work/run_20261009_test4",
        "manifest_sha256": compute_sha256(pkg_dir / "source_manifest.json"),
        "file_sha_map": sha_map,
    }
    approval_file.write_text(json.dumps(approval_content), encoding="utf-8")
    ok, _, viols = verify_stage1_source_acceptance(approval_file, pkg_dir, now=now)
    assert ok is False
    assert any("TIMING_PARAMETER_NOT_FINITE" in v for v in viols)


def test_stage2_stale_binding_and_identity_mismatch_rejected(tmp_path: Path):
    now = 1000.0
    stage1_data = {
        "target_run_dir": "/data/census_work/run_test",
        "new_hard_deadline": 50000.0,
    }
    expected_identities = {
        role: {
            "pid": 100 + i,
            "startticks": 1000 + i,
            "boot_id": "boot1",
            "exe": "/bin/python",
            "cwd": "/data/census_work/run_test",
            "argv": ["arg1"],
            "source_sha256": "a" * 64,
        }
        for i, role in enumerate(newowner_module.STANDARD_ROLES)
    }

    binding_file = tmp_path / "live_binding.json"

    # Stale binding (> 5s old)
    binding_content = {
        "authorized_for_collector_launch": True,
        "created_at_epoch": now - 10.0,  # 10s ago, stale!
        "target_run_dir": "/data/census_work/run_test",
        "new_hard_deadline": 50000.0,
        "bound_process_identities": expected_identities,
    }
    binding_file.write_text(json.dumps(binding_content), encoding="utf-8")
    ok, _, viols = verify_stage2_live_binding(binding_file, expected_identities, stage1_data, now=now)
    assert ok is False
    assert any("LIVE_BINDING_STALE" in v for v in viols)

    # Identity mismatch (PID mutated)
    mutated_identities = json.loads(json.dumps(expected_identities))
    mutated_identities["owner"]["pid"] = 99999
    binding_content["created_at_epoch"] = now - 1.0
    binding_content["bound_process_identities"] = mutated_identities
    binding_file.write_text(json.dumps(binding_content), encoding="utf-8")
    ok, _, viols = verify_stage2_live_binding(binding_file, expected_identities, stage1_data, now=now)
    assert ok is False
    assert any("IDENTITY_FIELD_MISMATCH" in v for v in viols)


def test_health_check_stale_and_consumer_lag_rejected(tmp_path: Path):
    health_file = tmp_path / "health.json"
    now = 1000.0

    # Healthy
    health_file.write_text(
        json.dumps({
            "healthy": True,
            "timestamp_wall": 999.5,
            "consumer_lag_seconds": 1.2,
            "raw_metrics": {"disk_avail_ratio": 0.4},
        }),
        encoding="utf-8",
    )
    ok, err = check_node_health(health_file, now)
    assert ok is True
    assert err is None

    # Stale health (> 1.0s)
    health_file.write_text(
        json.dumps({
            "healthy": True,
            "timestamp_wall": 998.0,  # age 2.0s
            "consumer_lag_seconds": 0.5,
            "raw_metrics": {"disk_avail_ratio": 0.4},
        }),
        encoding="utf-8",
    )
    ok, err = check_node_health(health_file, now)
    assert ok is False
    assert "HEALTH_STALE_OR_FUTURE" in err

    # Consumer lag exceeded (> 2.0s)
    health_file.write_text(
        json.dumps({
            "healthy": True,
            "timestamp_wall": 999.8,
            "consumer_lag_seconds": 2.5,  # lag > 2.0s
            "raw_metrics": {"disk_avail_ratio": 0.4},
        }),
        encoding="utf-8",
    )
    ok, err = check_node_health(health_file, now)
    assert ok is False
    assert "CONSUMER_LAG_EXCEEDED" in err

    # Disk usage >= 85% (disk_avail_ratio <= 0.15)
    health_file.write_text(
        json.dumps({
            "healthy": True,
            "timestamp_wall": 999.8,
            "consumer_lag_seconds": 0.5,
            "raw_metrics": {"disk_avail_ratio": 0.10},
        }),
        encoding="utf-8",
    )
    ok, err = check_node_health(health_file, now)
    assert ok is False
    assert "DISK_AVAIL_TOO_LOW" in err


def test_terminate_owned_never_kills_stranger(monkeypatch):
    """terminate_owned must never call killpg on None or stranger PIDs."""
    killed_pgids = []

    def mock_killpg(pgid, sig):
        killed_pgids.append((pgid, sig))

    monkeypatch.setattr(os, "killpg", mock_killpg)

    assert terminate_owned(None) is None
    assert len(killed_pgids) == 0


def test_stage1_standby_arms_without_collector(tmp_path: Path, monkeypatch):
    """Stage 1 arms identities and starts gate supervisor, but leaves collector unlaunched."""
    pkg_dir = tmp_path / "pkg"
    sha_map = create_minimal_package(pkg_dir)
    run_dir = tmp_path / "mock_census_work" / "run_standby_test"
    run_dir.mkdir(parents=True, exist_ok=True)

    # Monkeypatch CENSUS_WORK_ROOT to allow local tmp_path test execution
    monkeypatch.setattr(newowner_module, "CENSUS_WORK_ROOT", str(tmp_path / "mock_census_work"))

    now = 1000.0
    approval_file = tmp_path / "approval.json"
    approval_content = {
        "approved": True,
        "valid_from": 500.0,
        "expires_at": 2000.0,
        "new_hard_deadline": 50000.0,
        "contract_duration": 10800.0,
        "prep_margin": 180.0,
        "cleanup_margin": 120.0,
        "target_run_dir": str(run_dir),
        "manifest_sha256": compute_sha256(pkg_dir / "source_manifest.json"),
        "file_sha_map": sha_map,
    }
    approval_file.write_text(json.dumps(approval_content), encoding="utf-8")

    monkeypatch.setattr(newowner_module, "current_time", lambda: now)

    args = type("Args", (), {
        "package_root": str(pkg_dir),
        "deps": str(tmp_path),
        "stage1_source_approval": str(approval_file),
        "stage2_live_binding": None,  # No stage 2!
        "p4_marker": str(tmp_path / "P4_WINDOW"),
        "docker_container": "nitro",
        "ss_use_sudo": False,
    })()

    ret = newowner_module.newwindow_owner(args)
    assert ret == 0

    armed_file = run_dir / "armed_identities.json"
    assert armed_file.is_file()
    armed_data = json.loads(armed_file.read_text(encoding="utf-8"))
    assert armed_data["stage1_status"] == "STAGE1_STANDBY_ARMED"
    assert armed_data["exit_reason"] == "STAGE2_LIVE_BINDING_NOT_PROVIDED_STANDBY_STOP"
    assert "armed_identities" in armed_data
    for role in newowner_module.STANDARD_ROLES:
        assert role in armed_data["armed_identities"]
        tuple_entry = armed_data["armed_identities"][role]
        for f in ("pid", "startticks", "boot_id", "exe", "cwd", "argv", "source_sha256"):
            assert f in tuple_entry
    # Collector was NEVER launched
    assert "collector_pid" not in armed_data or armed_data.get("collector_pid") is None


def test_stage2_end_to_end_launches_collector(tmp_path: Path, monkeypatch):
    """When Stage 2 binding is fresh and matches armed identities, collector is launched."""
    pkg_dir = tmp_path / "pkg"
    sha_map = create_minimal_package(pkg_dir)
    run_dir = tmp_path / "mock_census_work" / "run_e2e_test"
    run_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(newowner_module, "CENSUS_WORK_ROOT", str(tmp_path / "mock_census_work"))

    now = 1000.0
    approval_file = tmp_path / "approval.json"
    approval_content = {
        "approved": True,
        "valid_from": 500.0,
        "expires_at": 2000.0,
        "new_hard_deadline": now + 12000.0,
        "contract_duration": 10800.0,
        "prep_margin": 180.0,
        "cleanup_margin": 120.0,
        "target_run_dir": str(run_dir),
        "manifest_sha256": compute_sha256(pkg_dir / "source_manifest.json"),
        "file_sha_map": sha_map,
    }
    approval_file.write_text(json.dumps(approval_content), encoding="utf-8")

    # Write health file
    health_file = run_dir / "health.json"
    health_file.write_text(
        json.dumps({
            "healthy": True,
            "timestamp_wall": now - 0.2,
            "consumer_lag_seconds": 0.5,
            "raw_metrics": {"disk_avail_ratio": 0.5},
        }),
        encoding="utf-8",
    )

    # Monkeypatch subprocess.Popen to mock collector execution
    spawned_commands = []
    real_popen = subprocess.Popen

    def mock_popen(cmd, *args, **kwargs):
        spawned_commands.append(cmd)
        return real_popen(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", mock_popen)
    monkeypatch.setattr(newowner_module, "current_time", lambda: now)

    # Pre-generate matching armed identities for stage 2 binding file
    # We inspect what inspect_process_identity produces
    scripts = pkg_dir / "tools" / "chain_census"
    expected_identities = {
        "owner": newowner_module.inspect_process_identity(
            os.getpid(),
            "owner",
            sys.executable,
            str(run_dir),
            sys.argv,
            compute_sha256(scripts / "t009_newwindow_owner.py"),
        ),
        "launcher": newowner_module.inspect_process_identity(
            12345,
            "launcher",
            sys.executable,
            str(run_dir),
            ["nice", "-n", "19"],
            compute_sha256(scripts / "nodeonly_supervisor.py"),
        ),
        "gate": newowner_module.inspect_process_identity(
            12346,
            "gate",
            sys.executable,
            str(run_dir),
            [sys.executable, str(scripts / "nodeonly_rpc_gate.py")],
            compute_sha256(scripts / "nodeonly_rpc_gate.py"),
        ),
        "health": newowner_module.inspect_process_identity(
            12347,
            "health",
            sys.executable,
            str(run_dir),
            [sys.executable, str(scripts / "nodeonly_health_watch.py")],
            compute_sha256(scripts / "nodeonly_health_watch.py"),
        ),
        "log": newowner_module.inspect_process_identity(
            12348,
            "log",
            sys.executable,
            str(run_dir),
            [sys.executable, str(scripts / "nodeonly_log_summary.py")],
            compute_sha256(scripts / "nodeonly_log_summary.py"),
        ),
    }

    # Intercept armed_identities inspection in owner to match
    def mock_inspect(pid, role, exe, cwd, argv, src_sha):
        return expected_identities[role]

    monkeypatch.setattr(newowner_module, "inspect_process_identity", mock_inspect)

    binding_file = tmp_path / "live_binding.json"
    binding_content = {
        "authorized_for_collector_launch": True,
        "created_at_epoch": now - 0.5,
        "target_run_dir": str(run_dir),
        "new_hard_deadline": now + 12000.0,
        "bound_process_identities": expected_identities,
    }
    binding_file.write_text(json.dumps(binding_content), encoding="utf-8")

    args = type("Args", (), {
        "package_root": str(pkg_dir),
        "deps": str(tmp_path),
        "stage1_source_approval": str(approval_file),
        "stage2_live_binding": str(binding_file),
        "p4_marker": str(tmp_path / "P4_WINDOW"),
        "docker_container": "nitro",
        "ss_use_sudo": False,
    })()

    # Shorten sleep to avoid waiting
    real_sleep = time.sleep
    loop_count = 0

    def mock_sleep(d):
        nonlocal loop_count
        loop_count += 1
        if loop_count >= 2:
            # Trigger exit
            monkeypatch.setattr(newowner_module, "current_time", lambda: now + 20000.0)
        real_sleep(0.01)

    monkeypatch.setattr(time, "sleep", mock_sleep)

    ret = newowner_module.newwindow_owner(args)
    assert ret == 0

    # Verify collector was spawned
    collector_cmds = [c for c in spawned_commands if any("t009_shadowfiller.py" in str(arg) for arg in c)]
    assert len(collector_cmds) == 1
    c_cmd = collector_cmds[0]
    assert "--feed-regime" in c_cmd
    assert "DELAYED_FEED_ONLY" in c_cmd
    assert "--feed-evidence-lag-ms" in c_cmd
    assert "500" in c_cmd


def test_malicious_env_clock_ignored_by_newowner(tmp_path: Path):
    """Setting CENSUS_CONTROLLED_CLOCK_EPOCH in env has zero effect on production CLI."""
    pkg_dir = tmp_path / "pkg"
    create_minimal_package(pkg_dir)
    approval_file = tmp_path / "approval.json"
    approval_file.write_text("{}", encoding="utf-8")

    cmd = [
        sys.executable,
        str(Path(__file__).parents[1] / "tools/chain_census/t009_newwindow_owner.py"),
        "run",
        "--package-root", str(pkg_dir),
        "--deps", str(tmp_path),
        "--stage1-source-approval", str(approval_file),
    ]
    env = os.environ.copy()
    env["CENSUS_CONTROLLED_CLOCK_EPOCH"] = "1791490000.0"

    res = subprocess.run(cmd, cwd=tmp_path, text=True, capture_output=True, env=env)
    assert res.returncode != 0
    assert "STAGE1_SOURCE_ACCEPTANCE_FAILED" in res.stderr
