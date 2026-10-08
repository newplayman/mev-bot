import base64
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tools.chain_census.t009_stopped_freeze import (
    MANIFEST_PATH, MANIFEST_SHA256, NODE_STOPPED_FREEZE_CODE,
    T009StoppedFreeze, helper_sha256, source_sha256,
)


def test_acceptance_missing_or_mismatched_means_zero_ssh(tmp_path):
    calls = []
    freeze = T009StoppedFreeze(tmp_path / "missing.json", tmp_path / "out", tmp_path / "key", runner=lambda *a, **k: calls.append((a, k)))
    with pytest.raises(RuntimeError, match="SOURCE_ACCEPTANCE_UNREADABLE"):
        freeze.run_remote_freeze_summary()
    marker = {
        "accepted": False,
        "source_sha256": source_sha256(),
        "helper_sha256": helper_sha256(),
        "manifest_sha256": MANIFEST_SHA256,
        "run_dir": "/data/census_work/T009_restartwindow_20261008T201530Z/run",
        "owner_pid": 633219,
        "target_pids": [633219, 633222, 633238, 633239, 633253, 633257],
        "collector_sha256": "094c058f4b1d6049e84c486bbd38c8693fa10e19abf19db8ee58f841423802ca",
        "owner_sha256": "5daa744335a17a6381e77b9fc44873cb5c6ea02820e6344ce2778992fd3ccbe0",
        "run_package_bundle_sha256": "00c32d625d8355f1e2301654656927f459f358b75f96e86489c8161836e55b8d",
        "gate_supervisor_sha256": "ec1e79a1f7200c0e08a30dc6507fc135a4ab0e6f497d8c79a6cf1a0e532d96ac",
        "witness_bundle_sha256": "92e6861ecb1655beefd823e58be8b46262aad1912862f3676a2a1fbc8dcd2a25",
        "witness_source_sha256": "15c140e92b1d54b09868829b0059983821eacf640de2825b050a53beeb128664",
        "witness_pid": 651346,
    }
    accepted = tmp_path / "wrong.json"
    accepted.write_text(json.dumps(marker), encoding="utf-8")
    with pytest.raises(RuntimeError, match="SOURCE_ACCEPTANCE_NOT_ACCEPTED"):
        T009StoppedFreeze(accepted, tmp_path / "out", tmp_path / "key", runner=lambda *a, **k: calls.append((a, k))).run_remote_freeze_summary()
    marker["accepted"] = True
    marker["source_sha256"] = "wrong"
    accepted.write_text(json.dumps(marker), encoding="utf-8")
    with pytest.raises(RuntimeError, match="SOURCE_ACCEPTANCE_MISMATCH:source_sha256"):
        T009StoppedFreeze(accepted, tmp_path / "out", tmp_path / "key", runner=lambda *a, **k: calls.append((a, k))).run_remote_freeze_summary()
    assert calls == []


def test_accepted_marker_binds_exact_terminal_source_and_mock_runner_only(tmp_path):
    marker = {
        "accepted": True,
        "source_sha256": source_sha256(),
        "helper_sha256": helper_sha256(),
        "manifest_sha256": MANIFEST_SHA256,
        "run_dir": "/data/census_work/T009_restartwindow_20261008T201530Z/run",
        "owner_pid": 633219,
        "target_pids": [633219, 633222, 633238, 633239, 633253, 633257],
        "collector_sha256": "094c058f4b1d6049e84c486bbd38c8693fa10e19abf19db8ee58f841423802ca",
        "owner_sha256": "5daa744335a17a6381e77b9fc44873cb5c6ea02820e6344ce2778992fd3ccbe0",
        "run_package_bundle_sha256": "00c32d625d8355f1e2301654656927f459f358b75f96e86489c8161836e55b8d",
        "gate_supervisor_sha256": "ec1e79a1f7200c0e08a30dc6507fc135a4ab0e6f497d8c79a6cf1a0e532d96ac",
        "witness_bundle_sha256": "92e6861ecb1655beefd823e58be8b46262aad1912862f3676a2a1fbc8dcd2a25",
        "witness_source_sha256": "15c140e92b1d54b09868829b0059983821eacf640de2825b050a53beeb128664",
        "witness_pid": 651346,
    }
    accepted = tmp_path / "accepted.json"
    accepted.write_text(json.dumps(marker), encoding="utf-8")
    calls = []
    def mock_ssh(argv, **kwargs):
        calls.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, 0, b'{"freeze_status":"UNKNOWN","freeze_reasons":["MOCK"]}', b"")
    result = T009StoppedFreeze(accepted, tmp_path / "out", tmp_path / "key", runner=mock_ssh).run_remote_freeze_summary()
    assert len(calls) == 1
    argv, kwargs = calls[0]
    assert "ubuntu@18.191.158.48" in argv
    assert kwargs["input"] == NODE_STOPPED_FREEZE_CODE.encode()
    assert result["parent_source_acceptance"]["marker_sha256"] == hashlib.sha256(accepted.read_bytes()).hexdigest()
    assert result["source_compile_evidence"] == "MISSING_NOT_RUN_READONLY_FREEZE"
    assert result["execution_record_created"] is False


def _write_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, separators=(",", ":")) + "\n", encoding="utf-8")


def _fixture_root(tmp_path, *, root_pct=64, live_pid=False, p4=False):
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    root = tmp_path / "remote"
    for key in ("runtime_evidence", "evaluations", "api_poll_evidence", "sampling_gaps", "owner_state", "gate_final", "gate_readiness", "health", "node_log_flags", "witness_state", "capture_index"):
        path = Path(manifest["frozen_paths"][key])
        local = root / path.relative_to("/")
        local.parent.mkdir(parents=True, exist_ok=True)
    for path_key in ("collector_path", "owner_path", "gate_supervisor_path", "witness_source_path"):
        path = Path(manifest["source_evidence"][path_key])
        local = root / path.relative_to("/")
        local.parent.mkdir(parents=True, exist_ok=True)
        local.write_text("fixture source hash differs from pinned source\n", encoding="utf-8")
    owner = {"owner_pid": 633219, "collector_pid": 633257, "gate_pid": 633222,
             "status": "STOPPED", "exit_reason": "COLLECTOR_EXIT_0", "owner_finished_epoch": 1791491198.082249,
             "collector_argv": [manifest["source_evidence"]["collector_path"], "--out-dir", manifest["run_dir"]+"/collector", "--health-file", manifest["run_dir"]+"/health.json"],
             "gate_argv": [manifest["source_evidence"]["gate_supervisor_path"], "--work-dir", manifest["run_dir"]]}
    gate = {"supervisor_pid": 633222, "reason": "INTERRUPT_SIGNAL_15", "finished_epoch": 1791491198.0489964}
    witness_state = {"status": "STOPPED", "last_reason": manifest["source_evidence"]["witness_stop_reason"], "capture_count": 2, "unique_orders_observed": 2}
    for key, value in (("owner_state", owner), ("gate_final", gate), ("gate_readiness", {"gate_bound": True}), ("health", {"healthy": True}), ("witness_state", witness_state)):
        _write_json(root / Path(manifest["frozen_paths"][key]).relative_to("/"), value)
    (root / Path(manifest["frozen_paths"]["node_log_flags"]).relative_to("/")).write_text("OK\n", encoding="utf-8")
    raw = root / Path(manifest["frozen_paths"]["runtime_evidence"]).relative_to("/")
    rows = [
        {"type": "block_footer", "block_number": 10, "block_hash": "a", "epoch": 100.0, "block_timestamp": 99, "consumer_lag_s": 0.1, "complete": True, "status": "COMPLETE"},
        {"type": "block_footer", "block_number": 11, "block_hash": "b", "epoch": 101.0, "block_timestamp": 100, "consumer_lag_s": 0.2, "complete": True, "status": "COMPLETE"},
        {"type": "sampling_gap", "reason": "rpc_timeout", "block_number": 12},
        {"type": "block_footer", "block_number": 13, "block_hash": "d", "epoch": 103.0, "block_timestamp": 101, "consumer_lag_s": 0.3, "complete": True, "status": "COMPLETE"},
    ]
    raw.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    _write_json(root / Path(manifest["frozen_paths"]["evaluations"]).relative_to("/"), {"order_hash": "0x" + "1" * 64, "quote_calc_duration_ms": None})
    api_rows = [
        {"metadata": {"http_status": 200, "order_summaries": [{"order_hash": "0x" + "1" * 64}, {"order_hash": "0x" + "2" * 64}]}},
    ]
    (root / Path(manifest["frozen_paths"]["api_poll_evidence"]).relative_to("/")).write_text("".join(json.dumps(x) + "\n" for x in api_rows), encoding="utf-8")
    (root / Path(manifest["frozen_paths"]["sampling_gaps"]).relative_to("/")).write_text(json.dumps({"reason": "upstream_gap"}) + "\n", encoding="utf-8")
    bodies_dir = root / Path(manifest["frozen_paths"]["witness_bodies_dir"]).relative_to("/")
    bodies_dir.mkdir(parents=True, exist_ok=True)
    body = b'{"orders":[]}'
    body_hash = hashlib.sha256(body).hexdigest()
    (bodies_dir / (body_hash + ".json")).write_bytes(body)
    index = [
        {"body_sha256": body_hash, "orders": [{"order_hash": "0x" + "1" * 64}]},
        {"body_sha256": body_hash, "orders": [{"order_hash": "0x" + "3" * 64}]},
    ]
    (root / Path(manifest["frozen_paths"]["capture_index"]).relative_to("/")).write_text("".join(json.dumps(x) + "\n" for x in index), encoding="utf-8")
    proc_root = root / "proc"
    if live_pid:
        pid_stat = proc_root / "633219/stat"
        pid_stat.parent.mkdir(parents=True)
        pid_stat.write_text("633219 (reused) S\n", encoding="utf-8")
    p4_path = root / "data/census_work/P4_WINDOW"
    if p4:
        p4_path.parent.mkdir(parents=True, exist_ok=True)
        p4_path.write_text("present", encoding="utf-8")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    df = bin_dir / "df"
    df.write_text("#!/bin/sh\nprintf 'Filesystem 1024-blocks Used Available Capacity Mounted on\\n/dev/root 100 60 40 %s%% /\\n' '" + str(root_pct) + "'\n", encoding="utf-8")
    df.chmod(0o755)
    return manifest, root, proc_root, bin_dir


def test_loopback_terminal_snapshot_hashes_and_summarizes_without_freezing_unknown_sources(tmp_path):
    manifest, root, proc_root, bin_dir = _fixture_root(tmp_path)
    payload = base64.b64encode(MANIFEST_PATH.read_bytes()).decode("ascii")
    env = dict(os.environ, PATH=str(bin_dir) + os.pathsep + os.environ.get("PATH", ""))
    proc = subprocess.run([sys.executable, "-", payload, str(root)], input=NODE_STOPPED_FREEZE_CODE,
                          text=True, capture_output=True, env=env, check=False)
    assert proc.returncode == 0, proc.stderr
    assert len(proc.stdout.encode()) <= 32768
    result = json.loads(proc.stdout)
    assert result["freeze_status"] == "UNKNOWN"
    assert "SOURCE_HASH_OR_STABILITY:collector" in result["freeze_reasons"]
    assert "WITNESS_CAPTURE_COUNT_MISMATCH" in result["freeze_reasons"]
    assert result["runtime"]["complete_prefix_count"] == 2
    assert result["runtime"]["gap_count"] == 1
    assert result["runtime"]["canonical_gap_reasons"] == {"canonical_block_number_gap": 1}
    assert result["runtime"]["runtime_sampling_gap_reasons"] == {"rpc_timeout": 1}
    assert result["runtime"]["sampling_gap_file_reasons"] == {"upstream_gap": 1}
    assert result["api"]["unique_order_count"] == 2
    assert result["witness"]["unique_order_count"] == 2
    assert result["witness"]["common_order_hash_count"] == 1
    assert result["api"]["collector_only_order_count"] == 1
    assert result["witness"]["body_files_verified"] == 1
    assert result["evaluations"]["quote_status_counts"]["missing"] == 1
    assert result["evaluations"]["duration_status_counts"]["null"] == 1
    for rec in [*result["source_files"].values(), *result["state_files"].values(), *result["raw_files"].values()]:
        assert rec["status"] == "STABLE"
        assert rec["sha256_before"] == rec["sha256_after"]
    assert ("0x" + "1" * 64) not in proc.stdout
    assert b'{"orders":[]}' not in proc.stdout.encode()
    assert result["execution_record_created"] is False


def test_partial_jsonl_and_owner_finish_before_last_footer_remain_unknown(tmp_path):
    _, root, _, bin_dir = _fixture_root(tmp_path)
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    runtime_path = root / Path(manifest["frozen_paths"]["runtime_evidence"]).relative_to("/")
    with runtime_path.open("ab") as f:
        f.write(b'{"type":"head"')
    owner_path = root / Path(manifest["frozen_paths"]["owner_state"]).relative_to("/")
    state = json.loads(owner_path.read_text())
    state["owner_finished_epoch"] = 102.0
    _write_json(owner_path, state)
    payload = base64.b64encode(MANIFEST_PATH.read_bytes()).decode("ascii")
    env = dict(os.environ, PATH=str(bin_dir) + os.pathsep + os.environ.get("PATH", ""))
    proc = subprocess.run([sys.executable, "-", payload, str(root)], input=NODE_STOPPED_FREEZE_CODE,
                          text=True, capture_output=True, env=env, check=False)
    result = json.loads(proc.stdout)
    assert result["freeze_status"] == "UNKNOWN"
    assert result["runtime"]["partial_lines"] == 1
    assert "RAW_FILE_PARSE_INCOMPLETE:runtime_evidence" in result["freeze_reasons"]
    assert "OWNER_FINISH_BEFORE_LAST_FOOTER" in result["freeze_reasons"]
    assert "OWNER_FINISHED_EPOCH_MISMATCH" in result["freeze_reasons"]


@pytest.mark.parametrize("root_pct,live_pid,p4,reason", [
    (86, False, False, "ROOT_GUARD_UNKNOWN_OR_OVER_85"),
    (64, True, False, "APPROVED_PID_SET_NOT_CONFIRMED_STOPPED"),
    (64, False, True, "P4_PRESENT_OR_UNKNOWN"),
])
def test_loopback_guards_fail_closed(root_pct, live_pid, p4, reason, tmp_path):
    _, root, _, bin_dir = _fixture_root(tmp_path, root_pct=root_pct, live_pid=live_pid, p4=p4)
    payload = base64.b64encode(MANIFEST_PATH.read_bytes()).decode("ascii")
    env = dict(os.environ, PATH=str(bin_dir) + os.pathsep + os.environ.get("PATH", ""))
    proc = subprocess.run([sys.executable, "-", payload, str(root)], input=NODE_STOPPED_FREEZE_CODE,
                          text=True, capture_output=True, env=env, check=False)
    result = json.loads(proc.stdout)
    assert result["freeze_status"] == "UNKNOWN"
    assert reason in result["freeze_reasons"]


def test_source_hash_helpers_bind_manifest_and_files():
    assert hashlib.sha256(MANIFEST_PATH.read_bytes()).hexdigest() == MANIFEST_SHA256
    assert len(source_sha256()) == 64
    assert len(helper_sha256()) == 64
