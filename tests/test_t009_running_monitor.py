import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from tools.chain_census.t009_running_monitor import (
    DEFAULT_PIDS, EXPECTED_RUN, NODE_STREAMING_SUMMARIZER_CODE,
    T009RunningMonitor, helper_sha,
)


def make_monitor(tmp_path, runner=None, **kwargs):
    tmp_path.mkdir(parents=True, exist_ok=True)
    accepted = tmp_path / "SOURCE_ACCEPTANCE.json"
    monitor = T009RunningMonitor(
        worktree_root=tmp_path, artifacts_dir=tmp_path / "artifacts",
        remote_run_dir=kwargs.pop("remote_run_dir", EXPECTED_RUN),
        target_pids=kwargs.pop("target_pids", DEFAULT_PIDS),
        owner_pid=kwargs.pop("owner_pid", DEFAULT_PIDS[0]),
        acceptance_file=accepted, runner=runner or subprocess.run,
        **kwargs,
    )
    marker = {
        "accepted": True,
        "source_sha256": None,
        "helper_sha256": helper_sha(), "run_dir": monitor.remote_run_dir,
        "owner_pid": monitor.owner_pid, "target_pids": list(monitor.target_pids),
    }
    import tools.chain_census.t009_running_monitor as source
    marker["source_sha256"] = hashlib.sha256(Path(source.__file__).read_bytes()).hexdigest()
    accepted.write_text(json.dumps(marker), encoding="utf-8")
    return monitor, accepted


def test_acceptance_gate_refuses_before_any_ssh(tmp_path):
    calls = []
    monitor, accepted = make_monitor(tmp_path, runner=lambda *a, **k: calls.append((a, k)))
    accepted.unlink()
    with pytest.raises(RuntimeError, match="SOURCE_ACCEPTANCE_UNREADABLE"):
        monitor.run_node_streaming_summary()
    assert calls == []
    accepted.write_text(json.dumps({"accepted": True}), encoding="utf-8")
    with pytest.raises(RuntimeError, match="SOURCE_ACCEPTANCE_MISMATCH"):
        monitor.run_monitor_loop()
    assert calls == []


def test_helper_real_loopback_streams_and_reports_partial_missing_and_gaps(tmp_path):
    run = tmp_path / "run"
    collector = run / "collector"
    collector.mkdir(parents=True)
    (collector / "runtime_evidence.jsonl").write_text("\n".join([
        json.dumps({"type": "head", "number": 1}),
        json.dumps({"type": "block_footer", "block_number": 10, "block_hash": "a", "epoch": 100.0, "block_timestamp": 99.0, "consumer_lag_s": .1, "complete": True, "status": "COMPLETE"}),
        json.dumps({"type": "block_footer", "block_number": 12, "block_hash": "c", "epoch": 102.0, "block_timestamp": 100.0, "consumer_lag_s": 2.1, "complete": True, "status": "COMPLETE"}),
        '{"type":"head"',
    ]), encoding="utf-8")
    (collector / "sampling_gaps.jsonl").write_text(json.dumps({"type": "sampling_gap", "reason": "rpc_missing"}) + "\n", encoding="utf-8")
    (collector / "api_poll_evidence.jsonl").write_text("\n".join([
        json.dumps({"received_epoch": 1.0, "metadata": {"http_status": 200, "order_count": 1, "order_summaries": [{"order_hash": "0x1"}]}}),
        json.dumps({"received_epoch": 2.0, "metadata": {"http_status": 200, "order_count": 1, "order_summaries": [{"order_hash": "0x1"}]}}),
    ]) + "\n", encoding="utf-8")
    (collector / "evaluations.jsonl").write_text(json.dumps({"order_hash": "0x1", "evaluation_node_epoch": 10.5,
        "quote_completed_timestamp": 10.75, "quote_calc_duration_ms": 250.0}) + "\n", encoding="utf-8")
    proc = subprocess.run([sys.executable, "-", str(run)], input=NODE_STREAMING_SUMMARIZER_CODE,
                          text=True, capture_output=True, check=False)
    assert proc.returncode == 0, proc.stderr
    assert len(proc.stdout.encode()) <= 32768
    result = json.loads(proc.stdout)
    assert result["scan_complete"] is False
    assert result["files"]["runtime_evidence"]["status"] == "PARTIAL_LINE"
    assert result["files"]["runtime_evidence"]["partial_lines"] == 1
    assert result["files"]["evaluations"]["status"] == "OK"
    assert result["runtime"]["gap_count"] == 1
    assert result["runtime"]["consecutive_blocks_count"] == 1
    assert result["runtime"]["sampling_gaps_count"] == 1
    assert result["api"]["unique_orders_count"] == 1
    assert result["api"]["poll_recv_epoch_first"] == 1.0
    assert result["evaluations"]["evaluation_epoch_first"] == 10.5
    assert result["evaluations"]["quote_completed_epoch_first"] == 10.75
    assert result["evaluations"]["gross_unknown_count"] == 1
    assert result["evaluations"]["gross_negative_count"] == 0
    assert result["evaluations"]["gas_status_unknown_count"] == 1
    monitor, _ = make_monitor(tmp_path / "m")
    analyzed = monitor.analyze_block_continuity(result["runtime"], result["scan_complete"])
    assert analyzed["actual_valid_seconds"] is None
    assert analyzed["window_verdict_code"] == "UNKNOWN_INCOMPLETE_SCAN"


def test_missing_or_malformed_input_never_authenticates_zero(tmp_path):
    run = tmp_path / "run"
    collector = run / "collector"
    collector.mkdir(parents=True)
    (collector / "runtime_evidence.jsonl").write_text("not-json\n", encoding="utf-8")
    proc = subprocess.run([sys.executable, "-", str(run)], input=NODE_STREAMING_SUMMARIZER_CODE,
                          text=True, capture_output=True, check=False)
    data = json.loads(proc.stdout)
    assert data["scan_complete"] is False
    assert data["files"]["runtime_evidence"]["status"] == "PARSE_ERROR"
    assert data["files"]["evaluations"]["status"] == "MISSING"
    assert data["runtime"]["continuity_intact"] is False


def test_ssh_stdin_uses_fixed_posix_command_and_caps_response(tmp_path):
    seen = []
    def fake(argv, **kwargs):
        seen.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, 0, b'{"scan_complete":true}', b"")
    monitor, _ = make_monitor(tmp_path, runner=fake)
    result = monitor.run_node_streaming_summary()
    assert result["status"] == "OK"
    argv, kwargs = seen[0]
    assert "nice -n 19 python3 - " in argv[-1]
    assert "-c" not in argv[-1]
    assert kwargs["input"] == NODE_STREAMING_SUMMARIZER_CODE.encode()
    assert EXPECTED_RUN in argv[-1]


@pytest.mark.parametrize("payload,expected", [
    (b"x" * 32769, "OVER_RETURN_LIMIT"),
    (b"not-json", "PARSE_ERROR"),
])
def test_remote_helper_rejects_overreturn_and_bad_json(tmp_path, payload, expected):
    def fake(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 0, payload, b"")
    monitor, _ = make_monitor(tmp_path, runner=fake)
    result = monitor.run_node_streaming_summary()
    assert result["status"] == expected


def test_state_and_log_reads_are_bounded_and_missing_is_typed(tmp_path):
    seen = []
    def fake(argv, **kwargs):
        seen.append(argv[-1])
        if "tail -n 100" in argv[-1]:
            return subprocess.CompletedProcess(argv, 44, b"", b"")
        if "head -c 32768" in argv[-1]:
            return subprocess.CompletedProcess(argv, 0, b'{"status":"RUNNING"}', b"")
        return subprocess.CompletedProcess(argv, 44, b"", b"")
    monitor, _ = make_monitor(tmp_path, runner=fake)
    state = monitor.fetch_small_state_file("owner_state.json")
    log = monitor.fetch_log_tail()
    assert state["status"] == "OK" and state["bytes"] <= 32768
    assert log["status"] == "MISSING"
    assert "tail -n 100" in seen[1] and "head -c 32768" in seen[1]
    with pytest.raises(ValueError):
        monitor.fetch_small_state_file("../runtime_evidence.jsonl")


def test_ssh_command_log_never_stores_full_raw_output(tmp_path):
    def fake(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 0, b"X" * 100000, b"Y" * 50000)
    monitor, _ = make_monitor(tmp_path, runner=fake)
    result = monitor.fetch_small_state_file("owner_state.json")
    log = monitor.commands_stdout_log.read_bytes()
    assert result["status"] == "OVER_RETURN_LIMIT"
    assert len(log) < 5000
    assert b"X" * 2048 not in log


def test_loop_runs_60_second_cycles_until_own_deadline(tmp_path):
    monitor, _ = make_monitor(tmp_path, cycle_seconds=60, max_runtime_seconds=120)
    clock = {"t": 0.0}
    monitor.run_monitor_cycle = lambda: {"preflight": {"healthy_node_gate_pass": True}, "stop_reason": None}
    monitor.sleeper = lambda seconds: clock.__setitem__("t", clock["t"] + seconds)
    import tools.chain_census.t009_running_monitor as module
    original = module.time.monotonic
    module.time.monotonic = lambda: clock["t"]
    try:
        result = monitor.run_monitor_loop()
    finally:
        module.time.monotonic = original
    assert result["cycles"] == 2
    assert result["stop_reason"] == "TIME_BUDGET"


def test_preflight_keeps_each_probe_exit_and_unknown_fails_closed(tmp_path):
    commands = []
    def fake(argv, **kwargs):
        cmd = argv[-1]
        commands.append(cmd)
        if cmd == "date +%s.%N": return subprocess.CompletedProcess(argv, 0, b"1791479000.000000000\n", b"")
        if cmd == "df -P /": return subprocess.CompletedProcess(argv, 0, b"Filesystem 1024-blocks Used Available Capacity Mounted on\n/dev/root 100 60 40 60% /\n", b"")
        if cmd.startswith("test -f"): return subprocess.CompletedProcess(argv, 255, b"", b"ssh unavailable")
        pid = int(cmd.split("-p ")[1].split()[0])
        return subprocess.CompletedProcess(argv, 0, f"{pid} S python3\n".encode(), b"")
    monitor, _ = make_monitor(tmp_path, runner=fake)
    pf = monitor.run_preflight()
    assert pf["p4_status"] == "Unknown"
    assert pf["unknown"] is True
    assert pf["healthy_node_gate_pass"] is False
    assert pf["steps"]["p4"]["exit_code"] == 255
    assert len(pf["pids"]) == len(DEFAULT_PIDS)
    assert commands[-1] == "date +%s.%N"
    assert sum(cmd.startswith("ps -p ") for cmd in commands) == len(DEFAULT_PIDS)


def test_loop_owner_stop_and_clock_limit_without_signals(tmp_path):
    monitor, _ = make_monitor(tmp_path, cycle_seconds=60, max_runtime_seconds=120)
    cycles = []
    monitor.run_monitor_cycle = lambda: cycles.append({"stop_reason": "OWNER_STOPPED"}) or cycles[-1]
    result = monitor.run_monitor_loop()
    assert result["cycles"] == 1
    assert result["stop_reason"] == "OWNER_STOPPED"
    assert not any("kill" in call.get("display", "") for call in cycles)


def test_unsafe_run_and_pid_set_do_not_match_acceptance(tmp_path):
    monitor, accepted = make_monitor(tmp_path, remote_run_dir="/data/census_work/other/run")
    with pytest.raises(RuntimeError, match="RUN_PATH_NOT_ACCEPTED"):
        monitor.run_monitor_loop()
    assert json.loads(accepted.read_text())["run_dir"] != EXPECTED_RUN


def test_new_exact_t009_run_and_pids_are_bound_to_acceptance(tmp_path):
    pids = (71001, 71002, 71003)
    monitor, accepted = make_monitor(tmp_path, remote_run_dir="/data/census_work/T009_lagrepair_20261009/run",
                                     target_pids=pids, owner_pid=pids[0], max_runtime_seconds=60)
    monitor.run_monitor_cycle = lambda: {"stop_reason": "OWNER_STOPPED"}
    result = monitor.run_monitor_loop()
    marker = json.loads(accepted.read_text())
    assert marker["run_dir"] == "/data/census_work/T009_lagrepair_20261009/run"
    assert marker["owner_pid"] == 71001
    assert marker["target_pids"] == [71001, 71002, 71003]
    assert result["stop_reason"] == "OWNER_STOPPED"


def test_analyze_api_marks_request_start_unknown_and_degenerate(tmp_path):
    monitor, _ = make_monitor(tmp_path)
    result = monitor.analyze_api_and_orders(
        {"total_api_polls": 50, "unique_orders_count": 2, "poll_interval_stats": {"n": 49, "mean": 1.05}},
        {"total_evaluations": 2, "gas_unmeasured_count": 2, "net_measured_count": 0},
    )
    assert result["actualrequeststart_status"] == "Unknown"
    assert result["observed_mean_rps"] == pytest.approx(1 / 1.05)
    assert result["degeneracy_status"] == "DEGENERATE"
    assert result["net_profit_status"] == "Unknown"
