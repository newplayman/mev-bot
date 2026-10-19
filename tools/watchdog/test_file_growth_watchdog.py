#!/usr/bin/env python3
"""Tests for standalone file growth and liveness watchdog."""

import json
import os
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from unittest.mock import MagicMock, patch

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

try:
    from tools.watchdog.file_growth_watchdog import (
        build_parser,
        check_process,
        load_state,
        save_state,
        step,
    )
except ImportError:
    from file_growth_watchdog import (
        build_parser,
        check_process,
        load_state,
        save_state,
        step,
    )


def create_test_dir(prefix="watchdog_test_"):
    # Create temporary directory without deleting it per safety constraint
    return Path(tempfile.mkdtemp(prefix=prefix))


def read_alerts(alert_file_path):
    p = Path(alert_file_path)
    if not p.exists():
        return []
    alerts = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            alerts.append(json.loads(line))
    return alerts


def test_1_file_continuous_growth_no_alert():
    """1. File continuous growth -> no alerts generated."""
    d = create_test_dir("test1_")
    fpath = d / "data.jsonl"
    fpath.write_text("initial\n", encoding="utf-8")
    alert_path = d / "alerts.log"

    parser = build_parser()
    args = parser.parse_args([
        "--name", "test_flow",
        "--watch-file", f"{fpath}:5",
        "--alert-file", str(alert_path),
    ])
    state = {}

    step(args, state, now=1000.0)
    assert len(read_alerts(alert_path)) == 0

    fpath.write_text("initial\nmore data 1\n", encoding="utf-8")
    step(args, state, now=1002.0)
    assert len(read_alerts(alert_path)) == 0

    fpath.write_text("initial\nmore data 1\nmore data 2\n", encoding="utf-8")
    step(args, state, now=1004.0)
    assert len(read_alerts(alert_path)) == 0


def test_2_stall_alert_marker_remind_and_recovery():
    """2. Stall -> ALERT + stop-marker; prolonged stall -> REMIND; recovery -> RECOVERED & marker preserved."""
    d = create_test_dir("test2_")
    fpath = d / "data.jsonl"
    fpath.write_text("seed data\n", encoding="utf-8")
    alert_path = d / "alerts.log"
    marker_path = d / "STOP_MARKER"

    parser = build_parser()
    args = parser.parse_args([
        "--name", "test_stall",
        "--watch-file", f"{fpath}:5",
        "--alert-file", str(alert_path),
        "--stop-marker", str(marker_path),
        "--remind-sec", "10",
    ])
    state = {}

    # Initial check at now=1000.0 (OK)
    step(args, state, now=1000.0)
    assert len(read_alerts(alert_path)) == 0
    assert not marker_path.exists()

    # Stall check at now=1006.0 (stalled for 6s > 5s -> ALERT)
    step(args, state, now=1006.0)
    alerts = read_alerts(alert_path)
    assert len(alerts) == 1
    assert alerts[0]["level"] == "ALERT"
    assert alerts[0]["check"] == "watch_file"
    assert alerts[0]["target"] == str(fpath)
    assert marker_path.exists()
    first_marker_content = marker_path.read_text(encoding="utf-8")
    assert json.loads(first_marker_content)["level"] == "ALERT"

    # Within remind window at now=1010.0 (elapsed 4s < 10s -> no new alert)
    step(args, state, now=1010.0)
    assert len(read_alerts(alert_path)) == 1

    # Beyond remind window at now=1017.0 (elapsed 11s >= 10s -> REMIND)
    step(args, state, now=1017.0)
    alerts = read_alerts(alert_path)
    assert len(alerts) == 2
    assert alerts[1]["level"] == "REMIND"

    # Growth resumes at now=1020.0
    with open(fpath, "a", encoding="utf-8") as f:
        f.write("resumed data\n")
    step(args, state, now=1020.0)

    alerts = read_alerts(alert_path)
    assert len(alerts) == 3
    assert alerts[2]["level"] == "RECOVERED"
    # Stop-marker must NOT be removed on recovery
    assert marker_path.exists()
    assert marker_path.read_text(encoding="utf-8") == first_marker_content


def test_3_file_missing_alert():
    """3. Missing file -> MISSING alert."""
    d = create_test_dir("test3_")
    missing_file = d / "nonexistent.jsonl"
    alert_path = d / "alerts.log"

    parser = build_parser()
    args = parser.parse_args([
        "--name", "test_missing",
        "--watch-file", f"{missing_file}:5",
        "--alert-file", str(alert_path),
    ])
    state = {}

    step(args, state, now=1000.0)
    alerts = read_alerts(alert_path)
    assert len(alerts) == 1
    assert alerts[0]["level"] == "ALERT"
    assert alerts[0]["check"] == "watch_file"
    assert "file does not exist" in alerts[0]["detail"]


def test_4_heartbeat_stale_alert():
    """4. Heartbeat stale -> STALE alert, then fresh -> RECOVERED."""
    d = create_test_dir("test4_")
    hb_path = d / "heartbeat.json"
    hb_path.write_text('{"status": "ok"}', encoding="utf-8")
    os.utime(hb_path, (980.0, 980.0))  # age 20s relative to 1000.0
    alert_path = d / "alerts.log"

    parser = build_parser()
    args = parser.parse_args([
        "--name", "test_heartbeat",
        "--heartbeat", f"{hb_path}:10",
        "--alert-file", str(alert_path),
    ])
    state = {}

    step(args, state, now=1000.0)
    alerts = read_alerts(alert_path)
    assert len(alerts) == 1
    assert alerts[0]["level"] == "ALERT"
    assert alerts[0]["check"] == "heartbeat"
    assert "heartbeat stale" in alerts[0]["detail"]

    # Touch heartbeat to make it fresh
    os.utime(hb_path, (1005.0, 1005.0))
    step(args, state, now=1005.5)
    alerts = read_alerts(alert_path)
    assert len(alerts) == 2
    assert alerts[1]["level"] == "RECOVERED"


def test_5_process_dead_and_signal_safety():
    """5. Process dead -> DEAD alert, asserting NO signals other than 0 were sent."""
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(0.3)"])
    target_pid = proc.pid
    d = create_test_dir("test5_")
    alert_path = d / "alerts.log"

    signals_sent = []
    real_kill = os.kill

    def tracking_kill(pid, sig):
        if pid == target_pid:
            signals_sent.append(sig)
        return real_kill(pid, sig)

    parser = build_parser()
    args = parser.parse_args([
        "--name", "test_proc",
        "--pid", str(target_pid),
        "--alert-file", str(alert_path),
    ])
    state = {}

    with patch("os.kill", side_effect=tracking_kill):
        # Step 1: Process is alive
        step(args, state, now=1000.0)
        assert len(read_alerts(alert_path)) == 0

        # Wait for natural exit
        proc.wait(timeout=2.0)

        # Step 2: Process is now dead
        step(args, state, now=1001.0)
        alerts = read_alerts(alert_path)
        assert len(alerts) == 1
        assert alerts[0]["level"] == "ALERT"
        assert alerts[0]["check"] == "process"
        assert alerts[0]["target"] == f"pid:{target_pid}"
        assert "dead" in alerts[0]["detail"]

        # Assert signals: ONLY signal 0 was ever sent
        assert len(signals_sent) >= 2
        assert all(sig == 0 for sig in signals_sent), f"Non-zero signal detected: {signals_sent}"


def test_6_notify_cmd_failure_handling():
    """6. Failing notify-cmd -> main loop continues, error recorded in alert-file."""
    d = create_test_dir("test6_")
    missing_file = d / "nonexistent.jsonl"
    alert_path = d / "alerts.log"
    fail_cmd = f"{sys.executable} -c 'import sys; sys.exit(42)'"

    parser = build_parser()
    args = parser.parse_args([
        "--name", "test_notify_fail",
        "--watch-file", f"{missing_file}:5",
        "--alert-file", str(alert_path),
        "--notify-cmd", fail_cmd,
    ])
    state = {}

    # Must not raise exception
    step(args, state, now=1000.0)

    alerts = read_alerts(alert_path)
    assert len(alerts) >= 2
    # First alert is the target failure
    assert alerts[0]["check"] == "watch_file"
    # Second alert is the notify failure record
    notify_alerts = [a for a in alerts if a.get("check") == "notify"]
    assert len(notify_alerts) == 1
    assert "rc=42" in notify_alerts[0]["detail"]


def test_7_state_file_resumption_no_duplicate_alert():
    """7. Resuming with state-file -> does not resend previously sent ALERT."""
    d = create_test_dir("test7_")
    fpath = d / "data.jsonl"
    fpath.write_text("static data\n", encoding="utf-8")
    os.utime(fpath, (980.0, 980.0))
    alert_path = d / "alerts.log"
    state_path = d / "watchdog_state.json"

    parser = build_parser()
    args = parser.parse_args([
        "--name", "test_resume",
        "--watch-file", f"{fpath}:5",
        "--alert-file", str(alert_path),
        "--state-file", str(state_path),
        "--remind-sec", "1800",
    ])

    # Run 1: Detects stall and writes state
    state1 = load_state(str(state_path))
    step(args, state1, now=1000.0)
    save_state(str(state_path), state1)
    alerts1 = read_alerts(alert_path)
    assert len(alerts1) == 1
    assert alerts1[0]["level"] == "ALERT"

    # Run 2 (Restarted watchdog): Loads state, checks again at now=1010.0 (no remind yet)
    state2 = load_state(str(state_path))
    step(args, state2, now=1010.0)
    save_state(str(state_path), state2)
    alerts2 = read_alerts(alert_path)
    # Must NOT produce a second ALERT
    assert len(alerts2) == 1


def test_self_heartbeat_and_cli_once():
    """End-to-end CLI execution with --once and --self-heartbeat."""
    d = create_test_dir("test_e2e_")
    fpath = d / "live.jsonl"
    fpath.write_text("hello\n", encoding="utf-8")
    shb_path = d / "self_heartbeat.txt"
    alert_path = d / "alerts.log"

    cmd = [
        sys.executable,
        "tools/watchdog/file_growth_watchdog.py",
        "--name", "e2e_test",
        "--watch-file", f"{fpath}:60",
        "--alert-file", str(alert_path),
        "--self-heartbeat", str(shb_path),
        "--once",
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
    assert res.returncode == 0
    assert shb_path.exists()
    assert len(shb_path.read_text(encoding="utf-8").strip()) > 0
    assert len(read_alerts(alert_path)) == 0


def test_8_pgrep_does_not_match_self():
    """8. --pgrep does not match watchdog's own process argv."""
    d = create_test_dir("test8_")
    token = f"probe_token_{uuid.uuid4().hex[:12]}"
    alert_path1 = d / "alerts_dead.log"
    state_path1 = d / "state_dead.json"

    # Step 1: Run watchdog with token that only appears in its own argv -> DEAD alert
    cmd1 = [
        sys.executable,
        str(REPO_ROOT / "tools" / "watchdog" / "file_growth_watchdog.py"),
        "--name", "test_pgrep_self",
        "--pgrep", token,
        "--alert-file", str(alert_path1),
        "--state-file", str(state_path1),
        "--once",
    ]
    res1 = subprocess.run(cmd1, capture_output=True, text=True, timeout=10)
    assert res1.returncode == 0
    alerts1 = read_alerts(alert_path1)
    assert len(alerts1) == 1
    assert alerts1[0]["level"] == "ALERT"
    assert alerts1[0]["check"] == "process"
    assert "DEAD" in alerts1[0]["detail"].upper()

    # Step 2: Start a sleep child process whose cmdline contains token -> alive
    alert_path2 = d / "alerts_alive.log"
    state_path2 = d / "state_alive.json"
    sleep_cmd = [sys.executable, "-c", "import time; time.sleep(30)", token]
    sleep_proc = subprocess.Popen(sleep_cmd)
    try:
        # Brief pause to ensure the sleep process is in the process table
        time.sleep(0.3)
        cmd2 = [
            sys.executable,
            str(REPO_ROOT / "tools" / "watchdog" / "file_growth_watchdog.py"),
            "--name", "test_pgrep_alive",
            "--pgrep", token,
            "--alert-file", str(alert_path2),
            "--state-file", str(state_path2),
            "--once",
        ]
        res2 = subprocess.run(cmd2, capture_output=True, text=True, timeout=10)
        assert res2.returncode == 0
        alerts2 = read_alerts(alert_path2)
        assert len(alerts2) == 0
        state2 = load_state(str(state_path2))
        assert state2.get(f"process:pgrep:{token}", {}).get("status") == "OK"
    finally:
        sleep_proc.terminate()
        sleep_proc.wait(timeout=5)

    # Unit-level assertion: check_process strictly filters os.getpid() and os.getppid()
    with patch("subprocess.run") as mock_run:
        mock_res = MagicMock()
        mock_res.stdout = f"{os.getpid()}\n{os.getppid()}\n"
        mock_run.return_value = mock_res
        ok, subcode, detail = check_process(None, "dummy_pattern")
        assert ok is False
        assert subcode == "DEAD"

        mock_res.stdout = f"{os.getpid()}\n99999\n{os.getppid()}\n"
        ok, subcode, detail = check_process(None, "dummy_pattern")
        assert ok is True
        assert subcode == "OK"
        assert "99999" in detail


if __name__ == "__main__":
    try:
        import pytest
        sys.exit(pytest.main(["-v", __file__]))
    except ImportError:
        print("pytest not installed; running test functions directly...")
        test_funcs = [
            test_1_file_continuous_growth_no_alert,
            test_2_stall_alert_marker_remind_and_recovery,
            test_3_file_missing_alert,
            test_4_heartbeat_stale_alert,
            test_5_process_dead_and_signal_safety,
            test_6_notify_cmd_failure_handling,
            test_7_state_file_resumption_no_duplicate_alert,
            test_self_heartbeat_and_cli_once,
            test_8_pgrep_does_not_match_self,
        ]
        passed = 0
        for fn in test_funcs:
            print(f"Running {fn.__name__}...", end=" ", flush=True)
            fn()
            print("PASSED")
            passed += 1
        print(f"\nAll {passed} tests passed successfully without pytest.")
        sys.exit(0)
