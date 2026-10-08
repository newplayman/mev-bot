"""Loopback HTTP tests only; no real node or RPC endpoint is contacted."""
import contextlib
import io
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import threading

import pytest

from tools.chain_census.t009_native_proof_capture import (
    CaptureError,
    CaptureGateError,
    NodeReadOnlyGate,
    RpcCaptureClient,
    _acquire_period_slot,
    _validate_health_snapshot,
    capture_proof,
    _cli,
)
from tools.chain_census import t009_native_proof_capture as capture_module
from tools.chain_census.t009_native_proof_validator import (
    EIP1967_IMPL_SLOT,
    EXPECTED_IMPL_ADDRESS,
    EXPECTED_PROXY_ADDRESS,
    SELECTORS,
)


BLOCK = "0x" + "ab" * 32
OTHER = "0x" + "cd" * 32


def abi_string(value):
    body = value.encode().hex()
    return "0x" + f"{32:064x}" + f"{len(body) // 2:064x}" + body.ljust(((len(body) + 63) // 64) * 64, "0")


class RpcServer:
    def __init__(self, *, mismatch_method=None, error_method=None, head_hash=BLOCK, redirect_url=None):
        self.calls = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.calls.append(request)
                if outer.redirect_url is not None:
                    self.send_response(302)
                    self.send_header("Location", outer.redirect_url)
                    self.end_headers()
                    return
                method = request["method"]
                params = request["params"]
                if method == "eth_chainId":
                    result = "0x1237"
                elif method == "eth_getBlockByHash":
                    result = {"hash": params[0], "number": "0x1234"}
                elif method == "eth_getBlockByNumber":
                    result = {"hash": outer.head_hash, "number": "0x1234"}
                elif method == "eth_getCode":
                    result = "0x" + "00" * (2202 if params[0].lower() == EXPECTED_PROXY_ADDRESS else 6961)
                elif method == "eth_getStorageAt":
                    result = "0x" + "00" * 12 + EXPECTED_IMPL_ADDRESS[2:]
                elif method == "eth_getBalance":
                    result = "0x20"
                elif method == "eth_call":
                    selector = params[0]["data"].lower()
                    result = {
                        SELECTORS["name"]: abi_string("Wrapped Ether"),
                        SELECTORS["symbol"]: abi_string("WETH"),
                        SELECTORS["decimals"]: "0x" + f"{18:064x}",
                        SELECTORS["totalSupply"]: "0x" + f"{16:064x}",
                    }[selector]
                else:
                    result = None
                response = {"jsonrpc": "2.0", "id": request["id"], "result": result}
                if method == outer.mismatch_method:
                    response["id"] += 1
                if method == outer.error_method:
                    response.pop("result", None)
                    response["error"] = {"code": -32000, "message": "mock failure"}
                body = json.dumps(response).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                return

        self.mismatch_method = mismatch_method
        self.error_method = error_method
        self.head_hash = head_hash
        self.redirect_url = redirect_url
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


@contextlib.contextmanager
def rpc_server(**kwargs):
    server = RpcServer(**kwargs)
    try:
        yield server
    finally:
        server.close()


def allow_gate():
    return None


def test_loopback_capture_saves_every_raw_pair_and_eip1898_hash(tmp_path):
    with rpc_server() as server:
        output = tmp_path / "capture.jsonl"
        state = tmp_path / "period.jsonl"
        checks = []

        def gate():
            checks.append(len(checks) + 1)

        result = capture_proof(server.url, output, state, gate, test_only=True,
                               allow_ephemeral_loopback_test_port=True)
        records = [json.loads(line) for line in output.read_text().splitlines()]
        assert result["request_count"] == 10
        assert result["selected_block_hash"] == BLOCK
        assert result["proof_verdict"] == "PROOF_REJECTED_FATAL"
        assert len(server.calls) == 10
        assert len(checks) == 11  # initial gate plus one fresh check per request
        assert all(record["request"]["id"] == record["response"]["id"] for record in records)
        assert all("request_started_utc" in record and "response_received_utc" in record for record in records)
        getter_records = [record for record in records if record["method"] in {"eth_getCode", "eth_getStorageAt", "eth_getBalance", "eth_call"}]
        assert len(getter_records) == 8
        assert all(record["params"][-1] == {"blockHash": BLOCK, "requireCanonical": True} for record in getter_records)
        assert all(record["response"].get("result") == record["result"] for record in records)


def test_guard_is_rechecked_before_every_rpc_and_failure_stops_capture(tmp_path):
    with rpc_server() as server:
        output = tmp_path / "partial.jsonl"
        state = tmp_path / "period.jsonl"
        checks = 0

        def gate():
            nonlocal checks
            checks += 1
            if checks == 5:
                raise CaptureGateError("MOCK_GATE_CHANGED")

        result = capture_proof(server.url, output, state, gate,
                               allow_ephemeral_loopback_test_port=True)
        records = [json.loads(line) for line in output.read_text().splitlines()]
        assert "MOCK_GATE_CHANGED" in result["capture_error"]
        assert len(server.calls) == 3
        assert len(records) == 3
        assert checks == 5


@pytest.mark.parametrize("mode,expected_reason", [
    ("id", "RPC_RESPONSE_ID_MISMATCH"),
    ("error", "RPC_ERROR_RESPONSE"),
])
def test_rpc_id_and_error_failures_are_saved_before_stop(tmp_path, mode, expected_reason):
    kwargs = {"mismatch_method": "eth_getCode"} if mode == "id" else {"error_method": "eth_getCode"}
    with rpc_server(**kwargs) as server:
        output = tmp_path / f"{mode}.jsonl"
        result = capture_proof(server.url, output, tmp_path / f"{mode}.rate", allow_gate,
                               allow_ephemeral_loopback_test_port=True)
        records = [json.loads(line) for line in output.read_text().splitlines()]
        assert expected_reason in result["capture_error"]
        # chainId + latest head + the failing getter; no later getter runs.
        assert len(server.calls) == 3
        assert len(records) == 3
        assert records[-1]["method"] == "eth_getCode"
        if mode == "id":
            assert records[-1]["request"]["id"] != records[-1]["response"]["id"]
        else:
            assert records[-1]["response"]["error"]["code"] == -32000


def test_stale_specified_head_stops_before_any_getter(tmp_path):
    with rpc_server(head_hash=OTHER) as server:
        output = tmp_path / "stale.jsonl"
        result = capture_proof(server.url, output, tmp_path / "stale.rate", allow_gate,
                               block_hash=BLOCK, allow_ephemeral_loopback_test_port=True)
        records = [json.loads(line) for line in output.read_text().splitlines()]
        assert result["capture_error"] == "CaptureError:SPECIFIED_HASH_NOT_CURRENT_CANONICAL_HEAD"
        assert [call["method"] for call in server.calls] == ["eth_chainId", "eth_getBlockByHash", "eth_getBlockByNumber"]
        assert len(records) == 3


def test_missing_parent_acceptance_or_gate_means_zero_http_requests(tmp_path):
    with rpc_server() as server:
        gate = NodeReadOnlyGate(tmp_path / "missing-acceptance.json", "0" * 64)
        output = tmp_path / "no-call.jsonl"
        with pytest.raises(CaptureGateError, match="PARENT_ACCEPTANCE_MISSING"):
            capture_proof(server.url, output, tmp_path / "no-call.rate", gate.check,
                          allow_ephemeral_loopback_test_port=True)
        assert server.calls == []
        assert not output.exists()


def test_archived_actual_health_schema_passes_without_identity_fields():
    health = json.loads((Path(__file__).parent / "fixtures/t009_health_schema_runtimefollow_attempt1.json").read_text())
    assert "run_id" not in health and "owner_pid" not in health and "boot_id" not in health
    _validate_health_snapshot(health, health["timestamp_wall"] + 0.5)


@pytest.mark.parametrize("age", [0.0, 1.0])
def test_health_timestamp_age_boundary_is_inclusive(age):
    health = json.loads((Path(__file__).parent / "fixtures/t009_health_schema_runtimefollow_attempt1.json").read_text())
    health["timestamp_wall"] = 100.0
    _validate_health_snapshot(health, 100.0 + age)


@pytest.mark.parametrize("mutation,reason", [
    (lambda h: h.update(timestamp_wall=float("nan")), "HEALTH_TIMESTAMP_WALL_INVALID"),
    (lambda h: h.update(timestamp_wall=float("inf")), "HEALTH_TIMESTAMP_WALL_INVALID"),
    (lambda h: h.update(timestamp_wall=101.0), "HEALTH_TIMESTAMP_WALL_STALE_OR_FUTURE"),
    (lambda h: h.update(timestamp_wall=99.0), "HEALTH_TIMESTAMP_WALL_STALE_OR_FUTURE"),
    (lambda h: h.update(fail_closed=True), "HEALTH_FAIL_CLOSED_NOT_FALSE"),
    (lambda h: h.update(healthy=False), "HEALTH_NOT_HEALTHY"),
    (lambda h: h.update(status="STOPPED"), "HEALTH_STATUS_NOT_HEALTHY_NODE_ONLY"),
    (lambda h: h.update(p4_pause_detected=True), "HEALTH_P4_PAUSE_DETECTED"),
])
def test_health_timestamp_and_closed_flag_fail_closed(mutation, reason):
    health = json.loads((Path(__file__).parent / "fixtures/t009_health_schema_runtimefollow_attempt1.json").read_text())
    health["timestamp_wall"] = 100.0
    mutation(health)
    with pytest.raises(CaptureGateError, match=reason):
        _validate_health_snapshot(health, 100.5)


def _write_dynamic_acceptance(tmp_path, *, monkeypatch, bad_identity=None, include_health=True):
    run_id = "test-run-approved-dynamically"
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    health = json.loads((Path(__file__).parent / "fixtures/t009_health_schema_runtimefollow_attempt1.json").read_text())
    now = health["timestamp_wall"] + 0.5
    if include_health:
        (run_dir / "health.json").write_text(json.dumps(health))
        import os
        os.utime(run_dir / "health.json", (now, now))
    boot = tmp_path / "boot_id"
    boot.write_text("test-boot\n")
    monkeypatch.setattr(capture_module, "BOOT_ID_PATH", boot)
    monkeypatch.setattr(capture_module, "P4_PATH", tmp_path / "P4_WINDOW")
    monkeypatch.setattr(capture_module.time, "time", lambda: now)
    monkeypatch.setattr(capture_module.os, "getpriority", lambda *_: 19)
    monkeypatch.setattr(capture_module.shutil, "disk_usage", lambda *_: type("Usage", (), {"total": 100, "used": 60})())
    pids = {"owner": 91001, "gate": 91002, "collector": 91003}
    identities = {
        name: {"pid": pid, "start_ticks": 700 + i, "argv_sha256": f"{i+1:064x}", "exe": "/usr/bin/python3", "cwd": str(run_dir)}
        for i, (name, pid) in enumerate(pids.items())
    }
    actual = {
        name: (identity["start_ticks"], identity["argv_sha256"], identity["exe"], identity["cwd"], 19)
        for name, identity in identities.items()
    }
    if bad_identity:
        actual[bad_identity[0]] = bad_identity[1](actual[bad_identity[0]])
    monkeypatch.setattr(capture_module, "_pid_identity", lambda pid: actual[next(k for k, v in pids.items() if v == pid)])
    approval = {
        "parent_accepted": True,
        "accepted_source_sha256": capture_module.sha256_file(Path(capture_module.__file__).resolve()),
        "exact_run_id": run_id,
        "exact_run_dir": str(run_dir),
        "health_path": str(run_dir / "health.json"),
        "p4_path": str(capture_module.P4_PATH),
        "pids": pids,
        "boot_id": "test-boot",
        "processes": identities,
        "helper_nice": 19,
        "max_health_age_seconds": 1.0,
        "max_capture_duration_seconds": 30.0,
        "min_capture_interval_seconds": 60.0,
    }
    manifest = tmp_path / "parent-acceptance.json"
    manifest.write_text(json.dumps(approval))
    return manifest, capture_module.sha256_file(manifest)


def test_parent_sidecar_binds_dynamic_run_and_full_proc_identity(tmp_path, monkeypatch):
    manifest, sha = _write_dynamic_acceptance(tmp_path, monkeypatch=monkeypatch)
    approval = json.loads(manifest.read_text())
    assert Path(approval["exact_run_dir"]).name == "run"
    assert Path(approval["exact_run_dir"]).name != approval["exact_run_id"]
    NodeReadOnlyGate(manifest, sha).check()


@pytest.mark.parametrize("identity_change,reason", [
    (lambda row: (row[0] + 1, *row[1:]), "PID_START_TICKS_CHANGED:owner"),
    (lambda row: (row[0], "0" * 64, *row[2:]), "PID_ARGV_CHANGED:owner"),
    (lambda row: (row[0], row[1], "/usr/bin/other", *row[3:]), "PID_EXE_CHANGED:owner"),
    (lambda row: (row[0], row[1], row[2], "/tmp/other", row[4]), "PID_CWD_CHANGED:owner"),
])
def test_pid_reuse_argv_exe_and_cwd_changes_fail_closed(tmp_path, monkeypatch, identity_change, reason):
    manifest, sha = _write_dynamic_acceptance(tmp_path, monkeypatch=monkeypatch, bad_identity=("owner", identity_change))
    with pytest.raises(CaptureGateError, match=reason):
        NodeReadOnlyGate(manifest, sha).check()


def test_stopped_owner_pid_fails_closed(tmp_path, monkeypatch):
    manifest, sha = _write_dynamic_acceptance(tmp_path, monkeypatch=monkeypatch)
    approval = json.loads(manifest.read_text())
    owner_pid = approval["pids"]["owner"]

    def missing_pid(pid):
        if pid == owner_pid:
            raise ProcessLookupError("owner no longer exists")
        return (700, "1" * 64, "/usr/bin/python3", approval["exact_run_dir"], 19)

    monkeypatch.setattr(capture_module, "_pid_identity", missing_pid)
    with pytest.raises(CaptureGateError, match="PID_IDENTITY_UNAVAILABLE:owner:ProcessLookupError"):
        NodeReadOnlyGate(manifest, sha).check()


def test_wrong_parent_sidecar_hash_fails_before_any_rpc(tmp_path, monkeypatch):
    manifest, _sha = _write_dynamic_acceptance(tmp_path, monkeypatch=monkeypatch)
    gate = NodeReadOnlyGate(manifest, "0" * 64)
    with pytest.raises(CaptureGateError, match="PARENT_ACCEPTANCE_SHA256_MISMATCH"):
        gate.check()


def test_missing_health_file_blocks_before_loopback_rpc(tmp_path, monkeypatch):
    manifest, sha = _write_dynamic_acceptance(tmp_path, monkeypatch=monkeypatch, include_health=False)
    gate = NodeReadOnlyGate(manifest, sha)
    run_dir = Path(json.loads(manifest.read_text())["exact_run_dir"])
    with rpc_server() as server:
        with pytest.raises(CaptureGateError, match="HEALTH_UNAVAILABLE"):
            capture_proof(server.url, run_dir / "capture.jsonl", run_dir / "rate.jsonl", gate.check,
                          allow_ephemeral_loopback_test_port=True)
        assert server.calls == []
        assert not (run_dir / "capture.jsonl").exists()


def test_approval_sidecar_wrong_source_sha_is_rejected(tmp_path, monkeypatch):
    manifest, _sha = _write_dynamic_acceptance(tmp_path, monkeypatch=monkeypatch)
    approval = json.loads(manifest.read_text())
    approval["accepted_source_sha256"] = "0" * 64
    manifest.write_text(json.dumps(approval))
    sha = capture_module.sha256_file(manifest)
    with pytest.raises(CaptureGateError, match="PARENT_ACCEPTANCE_SOURCE_SHA256_MISMATCH"):
        NodeReadOnlyGate(manifest, sha).check()


def test_cli_without_acceptance_fields_reports_zero_requests(capsys):
    result = _cli([])
    payload = json.loads(capsys.readouterr().out)
    assert result == 2
    assert payload["request_count"] == 0
    assert payload["status"] == "BLOCKED_ZERO_REQUESTS"


def test_forbidden_endpoint_is_rejected_before_any_http(tmp_path):
    with pytest.raises(CaptureGateError, match="RPC_ENDPOINT_MUST_BE_LOOPBACK"):
        RpcCaptureClient("http://127.0.0.1:8547", allow_gate)


def test_loopback_redirect_is_not_followed(tmp_path):
    with rpc_server() as destination:
        with rpc_server(redirect_url=destination.url) as origin:
            client = RpcCaptureClient(origin.url, allow_gate,
                                      allow_ephemeral_loopback_test_port=True)
            with pytest.raises(CaptureError, match="RPC_TRANSPORT_ERROR"):
                client._call("eth_chainId", [])
            assert len(origin.calls) == 1
            assert destination.calls == []


def test_capture_period_limit_is_one_attempt_per_60_seconds(tmp_path):
    state = tmp_path / "rate.jsonl"
    _acquire_period_slot(state, now_epoch=1000)
    with pytest.raises(CaptureGateError, match="CAPTURE_RATE_LIMIT"):
        _acquire_period_slot(state, now_epoch=1059.999)
    _acquire_period_slot(state, now_epoch=1060)


def test_rate_state_symlink_is_rejected_without_touching_target(tmp_path):
    target = tmp_path / "target.txt"
    target.write_text("preserve\n")
    rate_state = tmp_path / "rate.jsonl"
    rate_state.symlink_to(target)
    with rpc_server() as server:
        with pytest.raises(CaptureGateError, match="RATE_STATE_SYMLINK_FORBIDDEN"):
            capture_proof(server.url, tmp_path / "out.jsonl", rate_state, allow_gate,
                          allow_ephemeral_loopback_test_port=True)
        assert server.calls == []
        assert target.read_text() == "preserve\n"


def test_output_is_never_overwritten_and_rate_guard_runs_before_http(tmp_path):
    output = tmp_path / "existing.jsonl"
    output.write_text("preserve\n")
    with rpc_server() as server:
        with pytest.raises(CaptureGateError, match="OUTPUT_ALREADY_EXISTS_NO_OVERWRITE"):
            capture_proof(server.url, output, tmp_path / "existing.rate", allow_gate,
                          allow_ephemeral_loopback_test_port=True)
        assert server.calls == []
        assert output.read_text() == "preserve\n"
