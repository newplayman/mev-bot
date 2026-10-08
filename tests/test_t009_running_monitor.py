import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tools.chain_census.t009_running_monitor import (
    DEFAULT_PIDS, EXPECTED_RUN, NODE_ATOMIC_PREFLIGHT_CODE, NODE_STREAMING_SUMMARIZER_CODE,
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
    with pytest.raises(RuntimeError, match="SOURCE_ACCEPTANCE_MISMATCH"):
        monitor.fetch_small_state_file("owner_state.json")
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


def test_atomic_helper_binds_health_and_nodeclock_in_one_loopback_read(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    proc_root = tmp_path / "proc"
    proc_pid = proc_root / str(os.getpid())
    proc_pid.mkdir(parents=True)
    (proc_pid / "stat").write_text("%d (fixture) S %s\n" % (os.getpid(), " ".join(["0"] * 19 + ["987"])), encoding="utf-8")
    (proc_pid / "cmdline").write_bytes(b"python3\0fixture\0")
    (proc_pid / "exe").symlink_to("/usr/bin/python3")
    (proc_pid / "cwd").symlink_to(run)
    (proc_root / "sys/kernel/random").mkdir(parents=True)
    (proc_root / "sys/kernel/random/boot_id").write_text("fixture-boot-id\n", encoding="utf-8")
    (proc_root / "stat").write_text("btime 1791194974\n", encoding="utf-8")
    observed = time.time()
    (run / "health.json").write_text(json.dumps({"timestamp_wall": observed, "healthy": True}), encoding="utf-8")
    proc = subprocess.run([sys.executable, "-", str(run), json.dumps([os.getpid()]), str(proc_root)],
        input=NODE_ATOMIC_PREFLIGHT_CODE, text=True, capture_output=True, check=False)
    assert proc.returncode == 0, proc.stderr
    assert len(proc.stdout.encode()) <= 32768
    result = json.loads(proc.stdout)
    assert result["nodeclock"]["read_start_epoch"] <= result["nodeclock"]["read_end_epoch"]
    assert observed <= result["nodeclock"]["read_end_epoch"]
    assert result["processes"][str(os.getpid())]["running"] is True
    assert result["states"]["health.json"]["value"]["timestamp_wall"] == observed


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


def test_expired_wall_deadline_prevents_remote_call(tmp_path):
    calls = []
    monitor, _ = make_monitor(tmp_path, runner=lambda *a, **k: calls.append((a, k)))
    import tools.chain_census.t009_running_monitor as module
    monitor.deadline_monotonic = module.time.monotonic() - 0.001
    rc, out, err = monitor.run_ssh("fixed helper command")
    assert (rc, out) == (-1, b"")
    assert b"budget exhausted" in err
    assert calls == []


def test_preflight_keeps_each_probe_exit_and_unknown_fails_closed(tmp_path):
    calls = []
    def fake(argv, **kwargs):
        calls.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, 255, b"", b"loopback helper unavailable")
    monitor, _ = make_monitor(tmp_path, runner=fake)
    pf = monitor.run_preflight()
    assert pf["p4_status"] == "Unknown"
    assert pf["unknown"] is True
    assert pf["healthy_node_gate_pass"] is False
    assert pf["steps"]["atomic_snapshot"]["exit_code"] == 255
    assert len(calls) == 1
    assert calls[0][1]["input"] == NODE_ATOMIC_PREFLIGHT_CODE.encode()


def _atomic_snapshot(monitor, end_epoch, health_timestamp=None, *, p4=False,
                     root_pct=64.0, identity_mutation=None, health_present=True):
    baseline_path = Path(__file__).resolve().parents[1] / "tools/chain_census/t009_running_monitor_approved_identity.json"
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    processes = {}
    for item in baseline["processes"].values():
        process = {key: item[key] for key in ("pid", "exe", "cwd", "full_argv", "start_ticks")}
        process["running"] = True
        processes[str(item["pid"])] = process
    if identity_mutation:
        processes[str(baseline["processes"]["owner"]["pid"])][identity_mutation] = "mismatch"
    health = {"timestamp_wall": end_epoch if health_timestamp is None else health_timestamp,
              "healthy": True, "status": "HEALTHY_NODE_ONLY", "p4_pause_detected": False}
    states = {name: {"status": "MISSING"} for name in ("owner_state.json", "gate_readiness.json", "gate_pids.json", "gate_final.json", "health.json")}
    if health_present:
        states["health.json"] = {"status": "OK", "value": health}
    states["owner_state.json"] = {"status": "OK", "value": {"status": "COLLECTOR_RUNNING"}}
    return {"nodeclock": {"read_start_epoch": end_epoch - 0.2, "read_end_epoch": end_epoch,
                          "read_start_monotonic": 10.0, "read_end_monotonic": 10.2},
            "boot_time_epoch": baseline["node_environment"]["linux_boot_time_epoch"],
            "p4": p4, "root_usage_percent": root_pct, "processes": processes,
            "states": states, "log_tail": "OK"}


def test_atomic_clock_observation_accepts_later_health_timestamp(tmp_path):
    end = 1791491144.200
    snapshot = _atomic_snapshot(None, end, health_timestamp=1791491144.031)
    def fake(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 0, json.dumps(snapshot).encode(), b"")
    monitor, _ = make_monitor(tmp_path, runner=fake)
    pf = monitor.run_preflight()
    assert pf["healthy_node_gate_pass"] is True
    assert pf["health"]["age_seconds"] == pytest.approx(0.169)
    assert pf["health"]["fresh_within_1s"] is True
    assert pf["nodeclock"]["read_start_epoch"] < snapshot["states"]["health.json"]["value"]["timestamp_wall"]
    assert pf["nodeclock"]["read_end_epoch"] >= snapshot["states"]["health.json"]["value"]["timestamp_wall"]


@pytest.mark.parametrize("changes,reason", [
    ({"health_timestamp_delta": 0.01}, "future"),
    ({"health_timestamp_delta": -1.01}, "stale"),
    ({"health_present": False}, "missing"),
    ({"p4": True}, "p4"),
    ({"root_pct": 86.0}, "root"),
    ({"identity_mutation": "start_ticks"}, "identity"),
    ({"identity_mutation": "full_argv"}, "identity"),
    ({"identity_mutation": "running"}, "identity"),
])
def test_atomic_preflight_rejects_guard_failures(tmp_path, changes, reason):
    end = 1791491144.2
    health_time = end
    if changes.get("health_timestamp_delta") is not None:
        health_time += changes["health_timestamp_delta"]
    snapshot = _atomic_snapshot(None, end, health_timestamp=health_time,
        p4=changes.get("p4", False), root_pct=changes.get("root_pct", 64.0),
        identity_mutation=changes.get("identity_mutation"), health_present=changes.get("health_present", True))
    def fake(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 0, json.dumps(snapshot).encode(), b"")
    monitor, _ = make_monitor(tmp_path, runner=fake)
    pf = monitor.run_preflight()
    assert pf["healthy_node_gate_pass"] is False, reason


def test_summary_guard_is_rechecked_before_summary(tmp_path):
    snapshots = [_atomic_snapshot(None, 1791491144.2), _atomic_snapshot(None, 1791491144.2, p4=True)]
    calls = []
    def fake(argv, **kwargs):
        calls.append(argv)
        if len(calls) <= 2:
            return subprocess.CompletedProcess(argv, 0, json.dumps(snapshots[len(calls)-1]).encode(), b"")
        raise AssertionError("summary must not execute after a failed guard")
    monitor, _ = make_monitor(tmp_path, runner=fake)
    result = monitor.run_monitor_cycle()
    assert result["stop_reason"] == "SUMMARY_PRECHECK_GUARD"
    assert len(calls) == 2


def test_owner_stop_stops_monitor_without_signalling_or_summary(tmp_path):
    snapshot = _atomic_snapshot(None, 1791491144.2)
    snapshot["states"]["owner_state.json"]["value"]["status"] = "STOPPED"
    calls = []
    def fake(argv, **kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, json.dumps(snapshot).encode(), b"")
    monitor, _ = make_monitor(tmp_path, runner=fake)
    result = monitor.run_monitor_cycle()
    assert result["stop_reason"] == "OWNER_STOPPED"
    assert len(calls) == 1
    assert all("kill" not in str(call) for call in calls)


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
