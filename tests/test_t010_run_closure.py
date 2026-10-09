from __future__ import annotations

import importlib.util
import hashlib
import json
import signal
import shutil
from types import SimpleNamespace
from pathlib import Path

import pytest


MODULE_PATH = Path(__file__).parents[1] / "tools/chain_census/t010_run_closure.py"
SPEC = importlib.util.spec_from_file_location("t010_run_closure", MODULE_PATH)
closure = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(closure)

PACKAGE_FILES = [
    "tests/test_t010_tri_observer.py", "tests/test_t010_run_closure.py",
    "tests/test_t010_live_marker_bridge.py",
    "tools/__init__.py", "tools/chain_census/__init__.py",
    "tools/chain_census/t010_tri_observer.py", "tools/chain_census/t010_run_closure.py",
    "tools/chain_census/t010_live_marker_bridge.py",
    "tools/chain_census/requirements-t010-newheads.txt", "tools/shadow/__init__.py",
    "tools/shadow/amm_math/__init__.py", "tools/shadow/amm_math/swapmath.py",
    "tools/shadow/amm_math/tickmath.py", "tools/shadow/amm_math/v2_math.py",
    "tools/shadow/fastpath.py", "tools/v2_quote_adapter.py",
    "tools/chain_census/nodeonly_components/nodeonly_health_watch.py",
    "tools/chain_census/nodeonly_components/nodeonly_rpc_gate.py",
    "tools/chain_census/nodeonly_components/nodeonly_log_summary.py",
    "tools/chain_census/nodeonly_components/nodeonly_supervisor.py",
    "tools/chain_census/nodeonly_components/nodeonly_stop.py",
]


def make_manifest(tmp_path):
    root = tmp_path / "package"
    entries = []
    for rel in PACKAGE_FILES:
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(MODULE_PATH.parents[2] / rel, target)
        entries.append({"path": rel, "sha256": hashlib.sha256(target.read_bytes()).hexdigest()})
    component_hashes = {Path(e["path"]).name: e["sha256"] for e in entries
                        if "/nodeonly_components/" in e["path"]}
    manifest = {"format": "T010_OWNER_GATE_EXECUTABLE_PACKAGE_V1", "file_count": len(entries),
                "source_commit": "test-parent-reviewed", "source_sha256": closure.SOURCE_SHA,
                "helper_bundle_sha256": closure.HELPER_SHA,
                "launcher_sha256": closure.sha256_file(MODULE_PATH),
                "component_hashes": component_hashes, "files": entries}
    path = root / "manifest.json"
    path.write_text(json.dumps(manifest))
    return root, path, hashlib.sha256(path.read_bytes()).hexdigest()


def acceptance_marker(tmp_path, *, log_source=None, max_blocks=6, max_seconds=25, arm_wait_seconds=300):
    _, manifest_path, manifest_sha = make_manifest(tmp_path)
    marker_path = tmp_path / "source.json"
    marker = {
        "accepted": True, "sourceSHA": closure.SOURCE_SHA, "helperSHA": closure.HELPER_SHA,
        "launcherSHA": closure.sha256_file(MODULE_PATH), "componentSHAs": closure.component_hashes(),
        "bridgeSHA": closure.sha256_file(closure.BRIDGE_SOURCE),
        "manifestSHA": manifest_sha, "source_commit": "test-parent-reviewed",
        "run": "run-test", "run_dir": "/data/census_work/T010_runtimebinding_actual_run-test",
        "max_blocks": max_blocks, "max_seconds": max_seconds,
        "arm_wait_seconds": arm_wait_seconds,
        "feed_regime": closure.FEED_REGIME,
        "feed_regime_event_utc": closure.FEED_REGIME_EVENT_UTC,
        "feed_lag_ms_user_reported": closure.FEED_LAG_MS_USER_REPORTED,
        "feed_regime_evidence": closure.FEED_REGIME_EVIDENCE,
        "log_source": log_source or {"type": "docker-container", "value": "nitro"},
        "accepted_at_utc": "2099-01-01T00:00:00Z", "hard_deadline_utc": "2099-01-01T00:25:00Z",
    }
    marker_path.write_text(json.dumps(marker))
    return marker_path, manifest_path


def test_expired_parent_source_marker_is_rejected(tmp_path):
    marker, manifest = acceptance_marker(tmp_path)
    payload = json.loads(marker.read_text())
    payload["accepted_at_utc"] = "2026-10-08T00:00:00Z"
    payload["hard_deadline_utc"] = "2026-10-08T00:00:25Z"
    marker.write_text(json.dumps(payload))
    with pytest.raises(closure.ClosureError, match="SOURCE_ACCEPTANCE_DEADLINE_EXPIRED"):
        closure.validate_source_acceptance(marker, expected_run="run-test",
                                           expected_run_dir=Path(payload["run_dir"]),
                                           log_source={"type": "docker-container", "value": "nitro"},
                                           manifest_path=manifest)


def test_old_listener_preflight_stops_before_any_child_start():
    with pytest.raises(closure.ClosureError, match="OLD_OR_FOREIGN_GATE_LISTENER_OCCUPIES_18600"):
        closure.validate_preflight(p4_present=False, port_free=False,
                                   resources={"root": {"ok": True}, "data": {"ok": True}})


def test_owner_exit_stops_exact_remaining_children_only():
    owner = {"pid": 1001, "start_ticks": 42, "boot_id": "boot-a",
             "argv": ["python", "t010_tri_observer.py", "--mode", "owner-run"],
             "exe": "/usr/bin/python", "cwd": "/data/census_work/T010_runtimebinding_actual_r1"}
    gate = {"pid": 1002, "start_ticks": 43, "boot_id": "boot-a",
            "argv": ["python", "nodeonly_rpc_gate.py"], "exe": "/usr/bin/python",
            "cwd": "/data/census_work/T010_runtimebinding_actual_r1"}
    identities = {"owner": owner, "gate": gate}
    actual = {1002: dict(gate)}
    def read_identity(pid):
        if pid == 1001:
            raise FileNotFoundError(pid)
        return actual[pid]
    sent = []

    result = closure.stop_exact_children(identities, identity_reader=read_identity,
                                         signal_sender=lambda pid, sig: sent.append((pid, sig)))

    assert result == {"owner": "ALREADY_EXITED", "gate": "SIGTERM_SENT_EXACT_IDENTITY"}
    assert sent == [(1002, signal.SIGTERM)]


def test_command_contract_uses_t010_role_and_only_local_services():
    run_dir = Path("/data/census_work/T010_runtimebinding_actual_20261009T010000Z")
    commands = closure.build_commands(run_id="20261009T010000Z", run_dir=run_dir,
                                      deadline_utc="2026-10-09T01:00:00Z",
                                      log_source={"type": "docker-container", "value": "nitro"},
                                      arm_wait_seconds=120)
    joined = " ".join(commands["owner"])
    assert "T009_nodeactivate_owner" not in joined
    assert "--mode owner-run" in joined
    assert "http://127.0.0.1:18600" in joined
    assert "ws://127.0.0.1:8548" in joined
    assert "--max-blocks 6" in joined and "--max-seconds 25" in joined
    assert "collector_pid" not in joined and "COLLECTOR_RUNNING" not in joined
    assert "--docker-container nitro" in " ".join(commands["log"])
    assert "--authorized-reader-file" not in " ".join(commands["log"])


def test_command_contract_binds_parameterized_window_and_keeps_default_six_25():
    run_dir = Path("/data/census_work/T010_runtimebinding_actual_20261009T010001Z")
    defaults = closure.build_commands(run_id="20261009T010001Z", run_dir=run_dir,
                                      deadline_utc="2026-10-09T01:00:00Z",
                                      log_source={"type": "docker-container", "value": "nitro"},
                                      arm_wait_seconds=300)
    assert "--max-blocks 6" in " ".join(defaults["owner"])
    assert "--max-seconds 25.0" in " ".join(defaults["owner"])
    longer = closure.build_commands(run_id="20261009T010001Z", run_dir=run_dir,
                                    deadline_utc="2026-10-09T01:00:00Z",
                                    log_source={"type": "docker-container", "value": "nitro"},
                                    arm_wait_seconds=300, max_blocks=1200, max_seconds=120)
    assert "--max-blocks 1200" in " ".join(longer["owner"])
    assert "--max-seconds 120.0" in " ".join(longer["owner"])
    assert closure.validate_capture_budget(1200, 120) == (1200, 120.0)
    for budget in ((1201, 120), (6, 120.01), (True, 25), (6, float("inf"))):
        with pytest.raises(closure.ClosureError, match="CAPTURE_"):
            closure.validate_capture_budget(*budget)


def test_source_marker_binds_run_dir_log_source_and_full_manifest(tmp_path):
    marker, manifest = acceptance_marker(tmp_path)
    expected = Path("/data/census_work/T010_runtimebinding_actual_run-test")
    closure.validate_source_acceptance(marker, expected_run="run-test", expected_run_dir=expected,
                                       log_source={"type": "docker-container", "value": "nitro"},
                                       manifest_path=manifest)
    with pytest.raises(closure.ClosureError, match="SOURCE_ACCEPTANCE_RUN_BINDING_MISMATCH"):
        closure.validate_source_acceptance(marker, expected_run="other", expected_run_dir=expected,
                                           log_source={"type": "docker-container", "value": "nitro"},
                                           manifest_path=manifest)
    with pytest.raises(closure.ClosureError, match="SOURCE_ACCEPTANCE_LOG_SOURCE_MISMATCH"):
        closure.validate_source_acceptance(marker, expected_run="run-test", expected_run_dir=expected,
                                           log_source={"type": "authorized-reader-file", "value": "/tmp/reader"},
                                           manifest_path=manifest)


def test_source_marker_binds_exact_window_parameters(tmp_path):
    marker, manifest = acceptance_marker(tmp_path, max_blocks=1200, max_seconds=120)
    expected = Path("/data/census_work/T010_runtimebinding_actual_run-test")
    closure.validate_source_acceptance(marker, expected_run="run-test", expected_run_dir=expected,
                                       log_source={"type": "docker-container", "value": "nitro"},
                                       manifest_path=manifest, max_blocks=1200, max_seconds=120,
                                       arm_wait_seconds=300)
    with pytest.raises(closure.ClosureError, match="SOURCE_ACCEPTANCE_CAPTURE_BUDGET_MISMATCH"):
        closure.validate_source_acceptance(marker, expected_run="run-test", expected_run_dir=expected,
                                           log_source={"type": "docker-container", "value": "nitro"},
                                           manifest_path=manifest, max_blocks=6, max_seconds=25,
                                           arm_wait_seconds=300)
    with pytest.raises(closure.ClosureError, match="SOURCE_ACCEPTANCE_ARM_WAIT_MISMATCH"):
        closure.validate_source_acceptance(marker, expected_run="run-test", expected_run_dir=expected,
                                           log_source={"type": "docker-container", "value": "nitro"},
                                           manifest_path=manifest, max_blocks=1200, max_seconds=120,
                                           arm_wait_seconds=240)


def test_docker_inspect_is_read_only_and_checks_name_running_image():
    calls = []
    def good(argv, **kwargs):
        calls.append((argv, kwargs))
        return SimpleNamespace(returncode=0, stdout="/nitro\ttrue\tarb-nitro:tag\n")
    verified = closure.inspect_docker_log_source("nitro", expected_image="arb-nitro:tag", run=good)
    assert verified["image"] == "arb-nitro:tag"
    assert calls[0][0][:2] == ["docker", "inspect"]
    assert "start" not in calls[0][0] and "stop" not in calls[0][0]

    def stopped(argv, **kwargs):
        return SimpleNamespace(returncode=0, stdout="/nitro\tfalse\tarb-nitro:tag\n")
    with pytest.raises(closure.ClosureError, match="DOCKER_CONTAINER_NOT_RUNNING"):
        closure.inspect_docker_log_source("nitro", run=stopped)


def test_cli_requires_exactly_one_explicit_log_source():
    base = ["run", "--source-acceptance", "/tmp/marker.json", "--run-id", "run-test",
            "--run-dir", "/data/census_work/T010_runtimebinding_actual_run-test"]
    with pytest.raises(SystemExit):
        closure.main(base)
    with pytest.raises(SystemExit):
        closure.main(base + ["--docker-container", "nitro", "--authorized-reader-file", "/tmp/reader"])


def test_full_package_manifest_rejects_changed_transitive_file(tmp_path):
    _, manifest, _ = make_manifest(tmp_path)
    changed = manifest.parent / "tools/shadow/amm_math/swapmath.py"
    changed.write_text(changed.read_text() + "\n# tampered\n")
    with pytest.raises(closure.ClosureError, match="PACKAGE_FILE_SHA_MISMATCH"):
        closure.verify_package_manifest(manifest)
