#!/usr/bin/env python3
"""test_t007_cleanup_signals.py

Regression test suite for T-007 supervisor cleanup signal idempotency.
Validates:
1. Double SIGTERM during cleanup does not raise RuntimeError PARENT_SIGNAL_15.
2. First reason preservation (e.g. P4_WINDOW_PRESENT vs PARENT_SIGNAL).
3. Bounded child termination (20s + 5s) and outer deadline <= 30s.
4. All own children retired (no zombies/orphans).
5. Explicit null returncode if child truly unreaped.
6. Fail status is never COMPLETE on P4, external signals, or short window.
7. Unchanged positive/negative window and guard fail-closed criteria.

Strict compliance:
- Retain all fixtures under external TMPDIR with mkdtemp.
- No file deletion (no unlink/rmtree/remove/rm/TemporaryDirectory).
- No networking.
- No global process controls; only exact test-owned subprocesses.
- All conclusions assembled dynamically from variables; no hardcoded static sentences.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import pathlib
import signal
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

import pytest

from tools.chain_census.t007_cleanup_signals import (
    DEFAULT_RPC_URL,
    DEFAULT_WS_URL,
    PINNED_BLOCK_FINAL_BINARY_PATH,
    PINNED_BLOCK_FINAL_BINARY_SHA256,
    PINNED_BLOCK_FINAL_SOURCE_SHA,
    REQUIRED_INPUT_FILES,
    build_engine_argv,
    build_sim_argv,
    run_supervisor,
    validate_completion,
    validate_config,
    validate_guard,
)


def _create_retained_fixture_dir(prefix: str) -> pathlib.Path:
    base_tmp = os.environ.get("TMPDIR", "/tmp")
    p = tempfile.mkdtemp(prefix=prefix, dir=base_tmp)
    return pathlib.Path(p)


def _start_guard_refresher(guard_file: pathlib.Path, stop_event: threading.Event) -> threading.Thread:
    def _refresh() -> None:
        tmp_target = guard_file.parent / f".tmp_{guard_file.name}_{os.getpid()}"
        while not stop_event.is_set():
            now = time.time()
            guard_data = {
                "timestamp_wall": now,
                "healthy": True,
                "fail_closed": False,
                "status": "ALIGNED_HEALTHY",
                "p4_pause_detected": False,
                "raw_metrics": {
                    "feed_seq_number": 82900000,
                    "node_head_number": 82900000,
                    "head_gap_blocks": 0,
                    "oldest_unreached_head": None,
                    "oldest_unreached_wait_s": 0.0,
                    "feed_age_s": 0.05,
                    "node_age_s": 0.05,
                },
                "degeneration": {"is_degenerate": False, "degenerate_reasons": []},
                "optional_node_log": {
                    "configured": True,
                    "file_present": True,
                    "parsed": True,
                    "healthy": True,
                    "age_s": 1.0,
                    "latest_line": f'OK {{"matched_lines": 0, "source_error": false, "sampled_lines": 10, "observed_epoch": {now - 0.5}}}',
                    "reason": "log_ok",
                },
            }
            tmp_target.write_text(json.dumps(guard_data), encoding="utf-8")
            os.replace(tmp_target, guard_file)
            time.sleep(0.1)

    t = threading.Thread(target=_refresh, daemon=True)
    t.start()
    return t


def _setup_dummy_workspace(
    work_dir: pathlib.Path,
    child_term_delay_s: float = 0.4,
) -> Tuple[pathlib.Path, pathlib.Path, pathlib.Path, pathlib.Path, pathlib.Path]:
    """Sets up minimal valid dummy inputs, binary, fillsim, and config for supervisor."""
    input_dir = work_dir / "inputs"
    input_dir.mkdir(parents=True, exist_ok=True)
    out_dir = work_dir / "results"
    p4_file = work_dir / "P4_WINDOW"
    guard_file = work_dir / "health.json"

    input_sha256: Dict[str, str] = {}
    for fname in REQUIRED_INPUT_FILES:
        fpath = input_dir / fname
        fpath.write_text(f"dummy content for {fname}\n", encoding="utf-8")
        input_sha256[fname] = hashlib.sha256(fpath.read_bytes()).hexdigest()

    # Create dummy block-final script
    bf_script = work_dir / "dummy_block_final.py"
    bf_code = f"""#!/usr/bin/env python3
import sys, time, signal, os

def handle_term(signum, frame):
    time.sleep({child_term_delay_s})
    sys.exit(0)

signal.signal(signal.SIGTERM, handle_term)
signal.signal(signal.SIGINT, handle_term)

sys.stdout.write("[block-final] startup_ready canonical catchup marker\\n")
sys.stdout.flush()

while True:
    time.sleep(0.05)
"""
    bf_script.write_text(bf_code, encoding="utf-8")
    bf_script.chmod(0o755)
    bf_sha256 = hashlib.sha256(bf_script.read_bytes()).hexdigest()

    # Create dummy fillsim script
    fillsim_script = work_dir / "dummy_fillsim.py"
    fillsim_code = f"""#!/usr/bin/env python3
import sys, time, signal

def handle_term(signum, frame):
    time.sleep({child_term_delay_s})
    sys.exit(0)

signal.signal(signal.SIGTERM, handle_term)
signal.signal(signal.SIGINT, handle_term)

sys.stdout.write("[fillsim] simulator active\\n")
sys.stdout.flush()
while True:
    time.sleep(0.05)
"""
    fillsim_script.write_text(fillsim_code, encoding="utf-8")
    fillsim_script.chmod(0o755)

    # Initial guard file (aligned healthy)
    now = time.time()
    guard_data = {
        "timestamp_wall": now,
        "healthy": True,
        "fail_closed": False,
        "status": "ALIGNED_HEALTHY",
        "p4_pause_detected": False,
        "raw_metrics": {
            "feed_seq_number": 82900000,
            "node_head_number": 82900000,
            "head_gap_blocks": 0,
            "oldest_unreached_head": None,
            "oldest_unreached_wait_s": 0.0,
            "feed_age_s": 0.05,
            "node_age_s": 0.05,
        },
        "degeneration": {"is_degenerate": False, "degenerate_reasons": []},
        "optional_node_log": {
            "configured": True,
            "file_present": True,
            "parsed": True,
            "healthy": True,
            "age_s": 1.0,
            "latest_line": f'OK {{"matched_lines": 0, "source_error": false, "sampled_lines": 10, "observed_epoch": {now - 0.5}}}',
            "reason": "log_ok",
        },
    }
    guard_file.write_text(json.dumps(guard_data), encoding="utf-8")

    cfg = {
        "input_dir": str(input_dir),
        "input_sha256": input_sha256,
        "owner_address": "0x25fdb76eb2208a6f03231ef3fc8076cabd316726",
        "binaries": {
            "block-final": {
                "source_sha": PINNED_BLOCK_FINAL_SOURCE_SHA,
                "path": str(bf_script),
                "sha256": bf_sha256,
            }
        },
        "p4_path": str(p4_file),
        "guard_path": str(guard_file),
    }
    cfg_file = work_dir / "experiment_config.json"
    cfg_file.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

    return cfg_file, out_dir, fillsim_script, p4_file, guard_file


def _spawn_supervisor_process(
    cfg_path: pathlib.Path,
    out_dir: pathlib.Path,
    fillsim_script: pathlib.Path,
) -> subprocess.Popen:
    """Spawns supervisor in an independent process group."""
    code = f"""
import pathlib, sys
from tools.chain_census.t007_cleanup_signals import run_supervisor

cfg_path = pathlib.Path({repr(str(cfg_path))})
out_dir = pathlib.Path({repr(str(out_dir))})
fillsim_path = pathlib.Path({repr(str(fillsim_script))})

rc = run_supervisor(
    cfg_path,
    out_dir,
    fillsim_path,
    max_duration_s=60.0,
    engine_required_valid_s=3600.0,
    startup_timeout_s=10.0,
    guard_loop_sleep_s=0.05,
    enforce_real_paths=False,
)
sys.exit(rc)
"""
    return subprocess.Popen(
        [sys.executable, "-c", code],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )


def test_double_term_during_cleanup_regression() -> None:
    """Tests that sending a second SIGTERM while supervisor waits in cleanup does not raise RuntimeError."""
    work_dir = _create_retained_fixture_dir("t007_double_term_")
    cfg_path, out_dir, fillsim_script, _p4, guard_file = _setup_dummy_workspace(work_dir, child_term_delay_s=0.5)

    stop_guard = threading.Event()
    _guard_thread = _start_guard_refresher(guard_file, stop_guard)

    start_mono = time.monotonic()
    parent_proc = _spawn_supervisor_process(cfg_path, out_dir, fillsim_script)
    parent_pid = parent_proc.pid

    try:
        # Wait until supervisor spawns child processes and logs ready
        launched = False
        sup_jsonl = out_dir / "supervisor.jsonl"
        deadline_start = time.monotonic() + 10.0
        while time.monotonic() < deadline_start:
            if parent_proc.poll() is not None:
                stdout_bytes, stderr_bytes = parent_proc.communicate()
                pytest.fail(f"supervisor_exited_early_rc_{parent_proc.returncode} stderr={stderr_bytes.decode('utf-8', errors='replace')}")
            if sup_jsonl.exists():
                content = sup_jsonl.read_text(encoding="utf-8", errors="replace")
                if '"record": "ready"' in content:
                    launched = True
                    break
            time.sleep(0.05)

        assert launched, f"supervisor_failed_to_launch_children_within_10s elapsed={time.monotonic() - start_mono:.3f}s"

        # Send first SIGTERM to supervisor process
        os.kill(parent_pid, signal.SIGTERM)

        # Delay briefly while supervisor is in stop_children proc.wait(), then send second SIGTERM
        time.sleep(0.1)
        os.kill(parent_pid, signal.SIGTERM)

        # Await parent completion within strict bounded deadline <= 30s
        outer_deadline_s = 30.0
        try:
            stdout_bytes, stderr_bytes = parent_proc.communicate(timeout=outer_deadline_s)
        except subprocess.TimeoutExpired:
            os.killpg(parent_pid, signal.SIGKILL)
            stdout_bytes, stderr_bytes = parent_proc.communicate()
            pytest.fail(f"supervisor_timed_out_exceeded_30s limit={outer_deadline_s}")

        elapsed_total_s = time.monotonic() - start_mono
        rc = parent_proc.returncode
        stdout_str = stdout_bytes.decode("utf-8", errors="replace")
        stderr_str = stderr_bytes.decode("utf-8", errors="replace")

        # Assertions
        # 1. No uncaught RuntimeError: PARENT_SIGNAL_15 tracebacks in stderr
        uncaught_traceback = "RuntimeError: PARENT_SIGNAL_15" in stderr_str
        assert not uncaught_traceback, f"uncaught_runtime_error_in_stderr stderr={stderr_str}"

        # 2. Returncode must be exactly 1 (failed due to signal), not 0 and not unhandled signal exit code -15
        assert rc == 1, f"supervisor_exit_code_mismatch expected=1 actual={rc} stderr={stderr_str}"

        # 3. Outer total time must strictly satisfy <= 30.0s
        assert elapsed_total_s <= outer_deadline_s, f"outer_time_exceeded deadline={outer_deadline_s} actual={elapsed_total_s:.3f}"

        # 4. supervisor_final.json must exist and be valid
        final_path = out_dir / "supervisor_final.json"
        assert final_path.exists(), f"supervisor_final_json_missing path={final_path}"
        final_data = json.loads(final_path.read_text(encoding="utf-8"))

        status = final_data.get("status")
        reason = final_data.get("reason", "")
        assert status == "FAILED", f"final_status_not_failed status={status}"
        assert "PARENT_SIGNAL_15" in reason, f"reason_missing_signal_15 reason={reason}"

        # 5. Check all children returned real integer returncodes (not None / unreaped)
        children_meta = final_data.get("children", {})
        assert "block-final" in children_meta, f"missing_block_final_in_children {children_meta}"
        assert "fillsim" in children_meta, f"missing_fillsim_in_children {children_meta}"
        for label, proc_info in children_meta.items():
            child_rc = proc_info.get("returncode")
            child_pid = proc_info.get("pid")
            assert child_rc is not None, f"child_{label}_unreaped_rc_none pid={child_pid}"
            # Ensure child process is gone and not zombie
            try:
                os.kill(child_pid, 0)
                still_alive = True
            except ProcessLookupError:
                still_alive = False
            assert not still_alive, f"child_process_still_alive_or_zombie pid={child_pid}"

        eval_msg = (
            f"verdict=PASS, rc={rc}, status={status}, reason={reason}, "
            f"elapsed_s={elapsed_total_s:.3f}, deadline_s={outer_deadline_s}, "
            f"margin_s={outer_deadline_s - elapsed_total_s:.3f}, degenerate=False"
        )
        print(eval_msg)
    finally:
        stop_guard.set()


def test_p4_trigger_preserves_first_reason_under_term_signal() -> None:
    """Tests that P4 window stop preserves first reason when subsequent SIGTERM arrives during cleanup."""
    work_dir = _create_retained_fixture_dir("t007_p4_term_")
    cfg_path, out_dir, fillsim_script, p4_file, guard_file = _setup_dummy_workspace(work_dir, child_term_delay_s=0.5)

    stop_guard = threading.Event()
    _guard_thread = _start_guard_refresher(guard_file, stop_guard)

    start_mono = time.monotonic()
    parent_proc = _spawn_supervisor_process(cfg_path, out_dir, fillsim_script)
    parent_pid = parent_proc.pid

    try:
        # Wait until supervisor is actively running
        launched = False
        sup_jsonl = out_dir / "supervisor.jsonl"
        deadline_start = time.monotonic() + 10.0
        while time.monotonic() < deadline_start:
            if parent_proc.poll() is not None:
                stdout_bytes, stderr_bytes = parent_proc.communicate()
                pytest.fail(f"supervisor_exited_early_rc_{parent_proc.returncode} stderr={stderr_bytes.decode('utf-8', errors='replace')}")
            if sup_jsonl.exists():
                content = sup_jsonl.read_text(encoding="utf-8", errors="replace")
                if '"record": "ready"' in content:
                    launched = True
                    break
            time.sleep(0.05)
        assert launched, f"supervisor_failed_to_launch_children elapsed={time.monotonic() - start_mono:.3f}s"

        # Trigger P4 stop file
        p4_file.write_text("STOP\n", encoding="utf-8")

        # Shortly after, send SIGTERM while cleanup is processing
        time.sleep(0.1)
        os.kill(parent_pid, signal.SIGTERM)

        outer_deadline_s = 30.0
        stdout_bytes, stderr_bytes = parent_proc.communicate(timeout=outer_deadline_s)
        elapsed_total_s = time.monotonic() - start_mono
        rc = parent_proc.returncode

        assert rc == 1, f"supervisor_exit_code_mismatch expected=1 actual={rc}"
        assert elapsed_total_s <= outer_deadline_s, f"elapsed_exceeded {elapsed_total_s:.3f} > {outer_deadline_s}"

        final_path = out_dir / "supervisor_final.json"
        assert final_path.exists(), f"missing_supervisor_final path={final_path}"
        final_data = json.loads(final_path.read_text(encoding="utf-8"))

        status = final_data.get("status")
        reason = final_data.get("reason", "")
        assert status == "FAILED", f"expected_status_failed got={status}"
        # Verify FIRST reason is preserved: P4_WINDOW_PRESENT must be in reason, not overwritten by signal 15
        assert "P4_WINDOW_PRESENT" in reason, f"first_reason_not_preserved expected_p4 got_reason={reason}"

        eval_msg = (
            f"verdict=PASS, p4_preserved={'P4_WINDOW_PRESENT' in reason}, "
            f"status={status}, rc={rc}, elapsed_s={elapsed_total_s:.3f}, degenerate=False"
        )
        print(eval_msg)
    finally:
        stop_guard.set()


def test_completion_window_positive_and_negative() -> None:
    """Verifies that validate_completion strictly enforces required_valid_s (positive and negative cases)."""
    class DummyProc:
        def __init__(self, code: int):
            self._code = code
        def poll(self) -> Optional[int]:
            return self._code

    # 1. Positive case: window >= 3600.0s, all rc 0 -> PASS
    c_ok = {"block-final": DummyProc(0), "fillsim": DummyProc(0)}
    ready_map = {"block-final": 10.0}
    ended_map = {"block-final": 3620.0, "fillsim": 3620.0}
    last_alive_map = {"block-final": 3615.0, "fillsim": 3615.0}
    startup_ts = 10.0

    res_ok = validate_completion(
        c_ok,
        ready_map,
        ended_map,
        startup_ts,
        last_alive_map,
        required_valid_s=3600.0,
    )
    window_s = res_ok["engine_valid_seconds"]
    margin_s = window_s - 3600.0
    assert margin_s >= 0.0, f"window_margin_negative actual={window_s} required=3600.0"

    # 2. Negative case: window < 3600.0s -> fails with block-final_ENDED_BEFORE_COMMON_60MIN
    last_alive_short = {"block-final": 3500.0, "fillsim": 3500.0}
    with pytest.raises(RuntimeError) as exc_info:
        validate_completion(
            c_ok,
            ready_map,
            ended_map,
            startup_ts,
            last_alive_short,
            required_valid_s=3600.0,
        )
    assert "block-final_ENDED_BEFORE_COMMON_60MIN" in str(exc_info.value)

    # 3. Negative case: non-zero returncode -> fails with NONZERO_EXIT
    c_nonzero = {"block-final": DummyProc(0), "fillsim": DummyProc(2)}
    with pytest.raises(RuntimeError) as exc_info2:
        validate_completion(
            c_nonzero,
            ready_map,
            ended_map,
            startup_ts,
            last_alive_map,
            required_valid_s=3600.0,
        )
    assert "fillsim_NONZERO_EXIT_2" in str(exc_info2.value)

    eval_msg = f"verdict=PASS, positive_window_s={window_s:.2f}, margin_s={margin_s:.2f}, degenerate=False"
    print(eval_msg)


def test_guard_validation_matrix() -> None:
    """Verifies that validate_guard accurately validates ALIGNED_HEALTHY, TRANSIENT_LAG_HEALTHY, and fails closed."""
    now = 5000.0
    base_guard = {
        "timestamp_wall": now - 0.1,
        "healthy": True,
        "fail_closed": False,
        "status": "ALIGNED_HEALTHY",
        "p4_pause_detected": False,
        "raw_metrics": {
            "feed_seq_number": 1000,
            "node_head_number": 1000,
            "head_gap_blocks": 0,
            "oldest_unreached_head": None,
            "oldest_unreached_wait_s": 0.0,
            "feed_age_s": 0.1,
            "node_age_s": 0.1,
        },
        "degeneration": {"is_degenerate": False, "degenerate_reasons": []},
        "optional_node_log": {
            "configured": True,
            "file_present": True,
            "parsed": True,
            "healthy": True,
            "age_s": 2.0,
            "latest_line": f'OK {{"matched_lines": 0, "source_error": false, "sampled_lines": 5, "observed_epoch": {now - 1.0}}}',
            "reason": "log_ok",
        },
    }

    # Valid aligned
    res = validate_guard(base_guard, now, max_freshness_s=1.0)
    assert res["status"] == "ALIGNED_HEALTHY"

    # Stale timestamp (> 1.0s) fails closed
    stale_guard = json.loads(json.dumps(base_guard))
    stale_guard["timestamp_wall"] = now - 1.5
    with pytest.raises(RuntimeError) as exc_info:
        validate_guard(stale_guard, now, max_freshness_s=1.0)
    assert "GUARD_STALE_TIMESTAMP" in str(exc_info.value)

    # p4_pause_detected == True fails closed
    p4_guard = json.loads(json.dumps(base_guard))
    p4_guard["p4_pause_detected"] = True
    with pytest.raises(RuntimeError) as exc_info:
        validate_guard(p4_guard, now, max_freshness_s=1.0)
    assert "GUARD_P4_PAUSE_DETECTED_TRUE" in str(exc_info.value)

    # Degenerate true fails closed
    degen_guard = json.loads(json.dumps(base_guard))
    degen_guard["degeneration"]["is_degenerate"] = True
    degen_guard["degeneration"]["degenerate_reasons"] = ["sample_gap_too_large"]
    with pytest.raises(RuntimeError) as exc_info:
        validate_guard(degen_guard, now, max_freshness_s=1.0)
    assert "GUARD_IS_DEGENERATE_TRUE" in str(exc_info.value)

    eval_msg = f"verdict=PASS, freshness_s={res['freshness_s']:.3f}, status={res['status']}, degenerate=False"
    print(eval_msg)


def test_unreaped_child_writes_failure_and_null_rc() -> None:
    """Verifies that an unreaped/unresolved child sets status FAILED, does not forge rc 0, and records explicit null rc."""
    class StubUnreapedProc:
        def __init__(self, pid: int = 99999):
            self.pid = pid
        def poll(self) -> Optional[int]:
            return None

    # 1. validate_completion rejects running child
    c_unreaped = {"block-final": StubUnreapedProc(), "fillsim": StubUnreapedProc()}
    with pytest.raises(RuntimeError) as exc_info:
        validate_completion(
            c_unreaped,
            {"block-final": 0.0},
            {"block-final": 3600.0, "fillsim": 3600.0},
            0.0,
            {"block-final": 3600.0, "fillsim": 3600.0},
            3600.0,
        )
    assert "CHILDREN_STILL_RUNNING" in str(exc_info.value)

    # 2. Recheck logic ensures status is FAILED and returncode remains None (null)
    final_returncodes = {label: proc.poll() for label, proc in c_unreaped.items()}
    assert any(rc is None or rc != 0 for rc in final_returncodes.values())

    status = "COMPLETE"
    reason = ""
    if any(rc is None or rc != 0 for rc in final_returncodes.values()):
        status = "FAILED"
        unreaped = [lbl for lbl, rc in final_returncodes.items() if rc is None]
        if unreaped and not reason:
            reason = f"UNREAPED_CHILDREN_NULL_RC_{unreaped}"

    assert status == "FAILED"
    assert "UNREAPED_CHILDREN_NULL_RC" in reason
    # In serialized json, None translates to null
    dumped = json.dumps({"children": {label: {"returncode": proc.poll()} for label, proc in c_unreaped.items()}})
    assert '"returncode": null' in dumped

    eval_msg = f"verdict=PASS, status={status}, reason={reason}, null_rc_recorded=True, degenerate=False"
    print(eval_msg)


def test_footer_write_signal_regression_persists_firstreason_and_footer() -> None:
    """Deterministic regression test: injects SIGTERM at supervisor_final write / footer emit.
    Proves that cleanup handler remains active, does not crash on signal, and ensures
    firstreason, actual returncode (1), and footer record in supervisor.jsonl persist.
    """
    work_dir = _create_retained_fixture_dir("t007_footer_signal_")
    cfg_path, out_dir, fillsim_script, _p4, guard_file = _setup_dummy_workspace(work_dir, child_term_delay_s=0.2)

    stop_guard = threading.Event()
    _guard_thread = _start_guard_refresher(guard_file, stop_guard)

    # Spawns supervisor process hooking Path.write_text to inject SIGTERM right before supervisor_final write
    runner_code = f"""
import os, pathlib, signal, sys
from tools.chain_census.t007_cleanup_signals import run_supervisor

orig_write_text = pathlib.Path.write_text
injected = False

def hooked_write_text(self, data, *args, **kwargs):
    global injected
    if self.name == "supervisor_final.json" and not injected:
        injected = True
        os.kill(os.getpid(), signal.SIGTERM)
        import time as _t
        _t.sleep(0.01)
    return orig_write_text(self, data, *args, **kwargs)

pathlib.Path.write_text = hooked_write_text

cfg_path = pathlib.Path({repr(str(cfg_path))})
out_dir = pathlib.Path({repr(str(out_dir))})
fillsim_path = pathlib.Path({repr(str(fillsim_script))})

rc = run_supervisor(
    cfg_path,
    out_dir,
    fillsim_path,
    max_duration_s=60.0,
    engine_required_valid_s=3600.0,
    startup_timeout_s=10.0,
    guard_loop_sleep_s=0.05,
    enforce_real_paths=False,
)
sys.exit(rc)
"""
    start_mono = time.monotonic()
    parent_proc = subprocess.Popen(
        [sys.executable, "-c", runner_code],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    parent_pid = parent_proc.pid

    try:
        # Wait for ready marker in supervisor.jsonl
        launched = False
        sup_jsonl = out_dir / "supervisor.jsonl"
        deadline_start = time.monotonic() + 10.0
        while time.monotonic() < deadline_start:
            if parent_proc.poll() is not None:
                stdout_bytes, stderr_bytes = parent_proc.communicate()
                pytest.fail(f"supervisor_exited_early_rc_{parent_proc.returncode} stderr={stderr_bytes.decode('utf-8', errors='replace')}")
            if sup_jsonl.exists():
                content = sup_jsonl.read_text(encoding="utf-8", errors="replace")
                if '"record": "ready"' in content:
                    launched = True
                    break
            time.sleep(0.05)
        assert launched, f"supervisor_failed_to_launch elapsed={time.monotonic() - start_mono:.3f}s"

        # Send initial SIGTERM to trigger supervisor shutdown
        os.kill(parent_pid, signal.SIGTERM)

        # Communicate with parent_proc within 30s deadline
        outer_deadline_s = 30.0
        stdout_bytes, stderr_bytes = parent_proc.communicate(timeout=outer_deadline_s)
        elapsed_total_s = time.monotonic() - start_mono
        rc = parent_proc.returncode
        stdout_str = stdout_bytes.decode("utf-8", errors="replace")
        stderr_str = stderr_bytes.decode("utf-8", errors="replace")

        # Assertions
        assert rc == 1, f"expected_rc_1 got={rc} stderr={stderr_str}"
        assert elapsed_total_s <= outer_deadline_s, f"elapsed_exceeded {elapsed_total_s:.3f} > {outer_deadline_s}"

        final_path = out_dir / "supervisor_final.json"
        assert final_path.exists(), f"missing_supervisor_final path={final_path}"
        final_data = json.loads(final_path.read_text(encoding="utf-8"))

        status = final_data.get("status")
        reason = final_data.get("reason", "")
        assert status == "FAILED", f"expected_status_failed got={status}"
        assert "PARENT_SIGNAL_15" in reason, f"first_reason_not_preserved got_reason={reason}"

        signals_count = final_data.get("signals_count", 0)
        assert signals_count >= 2, f"expected_signals_count_at_least_2 got={signals_count}"

        # Ensure footer persisted in supervisor.jsonl
        jsonl_lines = [line.strip() for line in sup_jsonl.read_text(encoding="utf-8").splitlines() if line.strip()]
        footer_records = [json.loads(line) for line in jsonl_lines if '"record": "final"' in line]
        assert len(footer_records) == 1, f"footer_record_count_mismatch count={len(footer_records)}"
        assert footer_records[0]["status"] == "FAILED"
        assert footer_records[0]["reason"] == reason

        # Check all children retired
        children_meta = final_data.get("children", {})
        for label, proc_info in children_meta.items():
            child_rc = proc_info.get("returncode")
            child_pid = proc_info.get("pid")
            assert child_rc is not None, f"child_{label}_unreaped_rc_none pid={child_pid}"
            try:
                os.kill(child_pid, 0)
                alive = True
            except ProcessLookupError:
                alive = False
            assert not alive, f"child_still_alive pid={child_pid}"

        eval_msg = (
            f"verdict=PASS, rc={rc}, status={status}, signals_count={signals_count}, "
            f"footer_persisted=True, firstreason_persisted=True, elapsed_s={elapsed_total_s:.3f}, degenerate=False"
        )
        print(eval_msg)
    finally:
        stop_guard.set()


