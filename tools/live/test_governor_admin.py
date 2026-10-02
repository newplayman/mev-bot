#!/usr/bin/env python3
"""
tools/live/test_governor_admin.py -- Tests for governor_admin.py and engine limits template.
"""
from __future__ import annotations

import fcntl
import json
import os
import stat
import sys
import time
import tomllib
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.live import governor_admin
from tools.live.governor import GovernorState, atomic_write_json
from tools.live.limits import LimitsNotApproved, load_live_limits, read_stage_cap

ENGINE_LIMITS_PATH = ROOT / "config" / "live_limits.engine.toml"
CONSERVATIVE_LIMITS_PATH = ROOT / "config" / "live_limits.conservative.toml"

_DEFAULT_BINDING = {
    "address": "0x1111111111111111111111111111111111111111",
    "chainId": 4663,
    "executor": "0x2222222222222222222222222222222222222222",
}


def _gov(d: Path | str) -> Dict[str, Any]:
    return json.loads((Path(d) / "governor" / "governor_state.json").read_text(encoding="utf-8"))


def _setup_state_dir(
    state_dir: Path,
    *,
    consecutive_failures: int = 3,
    daily_loss_usd: float = 4.25,
    cumulative_loss_from_baseline_usd: float = 12.5,
    orders_total: int = 8,
    daily_gas_wei_used: int = 500000,
    pending_orders: Optional[dict] = None,
    in_flight: Optional[dict] = None,
    halted: Optional[str] = None,
    binding: Optional[dict] = None,
    spent_upper_wei: int = 100000,
    audit_entries: Optional[List[dict]] = None,
) -> None:
    os.chmod(state_dir, 0o700)
    gov_dir = state_dir / "governor"
    gov_dir.mkdir(parents=True, exist_ok=True)
    state_file = gov_dir / "governor_state.json"
    audit_file = gov_dir / "governor_audit.jsonl"
    submitter_file = state_dir / "submitter_state.json"

    st = GovernorState(
        daily_gas_wei_used=daily_gas_wei_used,
        daily_loss_usd=daily_loss_usd,
        consecutive_failures=consecutive_failures,
        cumulative_loss_from_baseline_usd=cumulative_loss_from_baseline_usd,
        pending_orders=pending_orders or {},
        orders_total=orders_total,
    )
    atomic_write_json(state_file, st.to_dict())

    if audit_entries is not None:
        with open(audit_file, "w", encoding="utf-8") as f:
            for entry in audit_entries:
                f.write(json.dumps(entry) + "\n")

    sub_payload = {
        "version": 1,
        "binding": binding if binding is not None else _DEFAULT_BINDING,
        "spent_upper_wei": spent_upper_wei,
        "n_sent": orders_total,
        "halted": halted,
        "in_flight": in_flight,
    }
    atomic_write_json(submitter_file, sub_payload)


def _reset_args(
    d: Path,
    reason: str = "manual inspection pass",
    *,
    approved: bool = True,
    kill_file: Optional[Path | str] = None,
) -> List[str]:
    k_file = str(kill_file) if kill_file is not None else str(d / "NO_KILL")
    args = [
        "reset-breaker",
        "--state-dir",
        str(d),
        "--reason",
        reason,
        "--kill-file",
        k_file,
    ]
    if approved:
        args.append("--i-am-the-user-and-approve-reset")
    return args


def test_show_readonly_mtime(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """show is strictly read-only: file mtimes and contents must not change."""
    _setup_state_dir(tmp_path, consecutive_failures=3, audit_entries=[{"event": "E1"}, {"event": "E2"}])
    gov_file = tmp_path / "governor" / "governor_state.json"
    audit_file = tmp_path / "governor" / "governor_audit.jsonl"

    past_ts = time.time() - 3600
    os.utime(gov_file, (past_ts, past_ts))
    os.utime(audit_file, (past_ts, past_ts))

    mtime_before_gov = gov_file.stat().st_mtime
    mtime_before_audit = audit_file.stat().st_mtime
    bytes_before_gov = gov_file.read_bytes()
    bytes_before_audit = audit_file.read_bytes()

    rc = governor_admin.main(["show", "--state-dir", str(tmp_path)])
    assert rc == 0

    captured = capsys.readouterr()
    assert "consecutive_failures" in captured.out
    assert "E1" in captured.out and "E2" in captured.out

    assert gov_file.stat().st_mtime == mtime_before_gov
    assert audit_file.stat().st_mtime == mtime_before_audit
    assert gov_file.read_bytes() == bytes_before_gov
    assert audit_file.read_bytes() == bytes_before_audit


def test_show_creates_no_files(tmp_path: Path) -> None:
    """show must not create any files, including submitter lock file."""
    _setup_state_dir(tmp_path, audit_entries=[{"event": "E1"}])
    snap = lambda: sorted(str(p.relative_to(tmp_path)) for p in tmp_path.rglob("*"))
    before = snap()
    assert governor_admin.main(["show", "--state-dir", str(tmp_path)]) == 0
    assert snap() == before


def test_reset_normal_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Normal reset: only consecutive_failures -> 0, all other fields preserved, audit appended, atomic write invoked."""
    initial_daily_loss = 4.25
    initial_cum_loss = 12.5
    initial_orders_total = 8
    initial_gas_wei = 500000

    _setup_state_dir(
        tmp_path,
        consecutive_failures=3,
        daily_loss_usd=initial_daily_loss,
        cumulative_loss_from_baseline_usd=initial_cum_loss,
        orders_total=initial_orders_total,
        daily_gas_wei_used=initial_gas_wei,
    )

    fsync_callers = []
    real_fsync = os.fsync

    def tracked_fsync(fd: int) -> None:
        import inspect
        caller = inspect.currentframe().f_back.f_code.co_name
        fsync_callers.append(caller)
        real_fsync(fd)

    monkeypatch.setattr(os, "fsync", tracked_fsync)

    atomic_writes: List[tuple] = []
    real_atomic = governor_admin.atomic_write_json

    def tracked_atomic(*args: Any, **kwargs: Any) -> Any:
        atomic_writes.append((args, kwargs))
        return real_atomic(*args, **kwargs)

    monkeypatch.setattr(governor_admin, "atomic_write_json", tracked_atomic)

    reason_text = "manual inspection verified no leak"
    rc = governor_admin.main(_reset_args(tmp_path, reason_text))
    assert rc == 0

    # Assert that atomic_write_json was invoked exactly once
    assert len(atomic_writes) == 1

    # Verify governor state fields (kills MUT04)
    after_state = _gov(tmp_path)
    assert after_state["consecutive_failures"] == 0
    assert after_state["daily_loss_usd"] == initial_daily_loss
    assert after_state["cumulative_loss_from_baseline_usd"] == initial_cum_loss
    assert after_state["orders_total"] == initial_orders_total
    assert after_state["daily_gas_wei_used"] == initial_gas_wei

    # Verify audit log appended (kills MUT05)
    audit_file = tmp_path / "governor" / "governor_audit.jsonl"
    assert audit_file.is_file()
    lines = [ln.strip() for ln in audit_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert record["event"] == "operator_reset_breaker"
    assert record["before"] == 3
    assert record["after"] == 0
    assert record["reason"] == reason_text
    assert record["operator"] == "user-cli"
    assert "ts" in record

    # Verify fsync occurred in audit append (kills MUT06)
    assert "_append_audit_record" in fsync_callers

    # Check output
    captured = capsys.readouterr()
    assert "3 -> 0" in captured.out
    assert "Breaker Reset Successful" in captured.out


def test_reset_refused_when_lock_held(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Reset refused when submitter_state.json.lock is held by another process."""
    _setup_state_dir(tmp_path, consecutive_failures=3)
    lock_file = tmp_path / "submitter_state.json.lock"

    fd = os.open(str(lock_file), os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    try:
        rc = governor_admin.main(_reset_args(tmp_path))
        assert rc == 1  # (kills MUT01)
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)

    captured = capsys.readouterr()
    assert "state lock is held" in captured.err

    # State untouched
    assert _gov(tmp_path)["consecutive_failures"] == 3


def test_reset_refused_in_flight(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Reset refused if submitter has unresolved in_flight order (fail-closed is not None)."""
    _setup_state_dir(tmp_path, consecutive_failures=3, in_flight={"order_id": "0x123", "tx_hash": "0xabc"})

    rc = governor_admin.main(_reset_args(tmp_path))
    assert rc == 1  # (kills MUT02)

    captured = capsys.readouterr()
    assert "active in_flight order" in captured.err
    assert _gov(tmp_path)["consecutive_failures"] == 3


def test_reset_refused_halted(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Reset refused if submitter is in halted state."""
    _setup_state_dir(tmp_path, consecutive_failures=3, halted="state_binding_mismatch")

    rc = governor_admin.main(_reset_args(tmp_path))
    assert rc == 1

    captured = capsys.readouterr()
    assert "halted state" in captured.err
    assert _gov(tmp_path)["consecutive_failures"] == 3


def test_reset_refused_pending_orders(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Reset refused if governor has pending orders."""
    _setup_state_dir(tmp_path, consecutive_failures=3, pending_orders={"0x999": {"gas_wei_estimate": 100000}})

    rc = governor_admin.main(_reset_args(tmp_path))
    assert rc == 1  # (kills MUT03)

    captured = capsys.readouterr()
    assert "pending_orders" in captured.err
    assert _gov(tmp_path)["consecutive_failures"] == 3


def test_reset_refused_reason_too_short(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Reset refused if reason is empty or less than 8 characters."""
    _setup_state_dir(tmp_path, consecutive_failures=3)

    # short reason
    rc = governor_admin.main(_reset_args(tmp_path, "short"))
    assert rc == 1  # (kills MUT08)
    captured = capsys.readouterr()
    assert "must be at least 8 characters" in captured.err

    # whitespace only
    rc = governor_admin.main(_reset_args(tmp_path, "       "))
    assert rc == 1
    captured = capsys.readouterr()
    assert "must be at least 8 characters" in captured.err


def test_reset_refused_missing_flag(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Reset refused if confirmation flag --i-am-the-user-and-approve-reset is omitted."""
    _setup_state_dir(tmp_path, consecutive_failures=3)

    rc = governor_admin.main(_reset_args(tmp_path, approved=False))
    assert rc == 1  # (kills MUT07)

    captured = capsys.readouterr()
    assert "missing confirmation flag" in captured.err


def test_state_file_missing_or_corrupt_rejected(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Show and reset are refused when state files are missing or corrupt, and never create files."""
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir(parents=True)
    os.chmod(empty_dir, 0o700)

    # Show on missing
    rc = governor_admin.main(["show", "--state-dir", str(empty_dir)])
    assert rc != 0
    captured = capsys.readouterr()
    assert "not found" in captured.err
    assert not (empty_dir / "governor" / "governor_state.json").exists()

    # Reset on missing
    rc = governor_admin.main(_reset_args(empty_dir))
    assert rc != 0
    captured = capsys.readouterr()
    assert "not found" in captured.err
    assert not (empty_dir / "governor" / "governor_state.json").exists()
    assert not (empty_dir / "submitter_state.json").exists()

    # Corrupt governor state file
    corrupt_dir = tmp_path / "corrupt"
    gov_dir = corrupt_dir / "governor"
    gov_dir.mkdir(parents=True)
    os.chmod(corrupt_dir, 0o700)
    corrupt_file = gov_dir / "governor_state.json"
    corrupt_file.write_text("{broken json", encoding="utf-8")
    (corrupt_dir / "submitter_state.json").write_text("{}", encoding="utf-8")

    rc = governor_admin.main(["show", "--state-dir", str(corrupt_dir)])
    assert rc != 0
    captured = capsys.readouterr()
    assert "corrupt" in captured.err
    assert corrupt_file.read_text(encoding="utf-8") == "{broken json"

    rc = governor_admin.main(_reset_args(corrupt_dir))
    assert rc != 0
    captured = capsys.readouterr()
    assert "corrupt" in captured.err
    assert corrupt_file.read_text(encoding="utf-8") == "{broken json"


def test_reset_with_kill_file_notifies_but_does_not_block(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """When kill file is present, a warning is printed to stderr, but reset succeeds."""
    _setup_state_dir(tmp_path, consecutive_failures=3)
    kill_path = tmp_path / "LIVE_STOP"
    kill_path.write_text("stop", encoding="utf-8")

    rc = governor_admin.main(_reset_args(tmp_path, "manual inspection verified safe", kill_file=kill_path))
    assert rc == 0

    captured = capsys.readouterr()
    assert "NOTICE: kill file is present" in captured.err
    assert _gov(tmp_path)["consecutive_failures"] == 0


# --- Reviewer Extra Tests Merged (MAJOR-2) ---


def test_toctou_in_flight_appears_between_precheck_and_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _setup_state_dir(tmp_path, consecutive_failures=3)
    real = fcntl.flock

    def flock_then_race(fd: int, op: int) -> Any:
        if op & fcntl.LOCK_EX:
            atomic_write_json(
                tmp_path / "submitter_state.json",
                {
                    "version": 1,
                    "binding": _DEFAULT_BINDING,
                    "spent_upper_wei": 100000,
                    "n_sent": 0,
                    "halted": None,
                    "in_flight": {"tx_hash": "0xabc"},
                },
            )
        return real(fd, op)

    monkeypatch.setattr(governor_admin.fcntl, "flock", flock_then_race)
    assert governor_admin.main(_reset_args(tmp_path)) == 1
    captured = capsys.readouterr()
    assert "active in_flight order" in captured.err
    assert _gov(tmp_path)["consecutive_failures"] == 3


def test_state_is_reread_under_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _setup_state_dir(tmp_path, consecutive_failures=3, orders_total=8)
    real = fcntl.flock

    def flock_then_race(fd: int, op: int) -> Any:
        if op & fcntl.LOCK_EX:
            atomic_write_json(
                tmp_path / "governor" / "governor_state.json",
                GovernorState(consecutive_failures=5, orders_total=9, daily_loss_usd=1.5).to_dict(),
            )
        return real(fd, op)

    monkeypatch.setattr(governor_admin.fcntl, "flock", flock_then_race)
    assert governor_admin.main(_reset_args(tmp_path)) == 0
    st = _gov(tmp_path)
    assert (st["consecutive_failures"], st["orders_total"], st["daily_loss_usd"]) == (0, 9, 1.5)
    rec = json.loads((tmp_path / "governor" / "governor_audit.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert rec["before"] == 5


def test_lock_held_during_state_write_and_audit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _setup_state_dir(tmp_path, consecutive_failures=3)
    seen: List[tuple[str, str]] = []

    def probe(label: str) -> None:
        fd = os.open(str(tmp_path / "submitter_state.json.lock"), os.O_RDWR)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            seen.append((label, "NOT_HELD"))
            fcntl.flock(fd, fcntl.LOCK_UN)
        except BlockingIOError:
            seen.append((label, "held"))
        finally:
            os.close(fd)

    rw = governor_admin.atomic_write_json
    ra = governor_admin._append_audit_record
    monkeypatch.setattr(governor_admin, "atomic_write_json", lambda *a, **k: (probe("state_write"), rw(*a, **k))[1])
    monkeypatch.setattr(governor_admin, "_append_audit_record", lambda *a, **k: (probe("audit"), ra(*a, **k))[1])
    assert governor_admin.main(_reset_args(tmp_path)) == 0
    # Audit happens first (m1), then state write; both hold the lock
    assert seen == [("audit", "held"), ("state_write", "held")]


def test_only_consecutive_failures_changes_full_dict(tmp_path: Path) -> None:
    _setup_state_dir(tmp_path, consecutive_failures=3)
    p = tmp_path / "governor" / "governor_state.json"
    st = GovernorState.from_dict(json.loads(p.read_text(encoding="utf-8")))
    st.daily_gas_wei_reserved = 7
    st.expired_unknown_count = 2
    st.current_day = st.current_day.replace(year=2020)
    atomic_write_json(p, st.to_dict())
    before = json.loads(p.read_text(encoding="utf-8"))
    assert governor_admin.main(_reset_args(tmp_path)) == 0
    after = json.loads(p.read_text(encoding="utf-8"))
    assert after == {**before, "consecutive_failures": 0}


@pytest.mark.parametrize(
    "reason,rc",
    [("1234567", 1), ("12345678", 0), ("人工排查完成确认", 0), ("  1234567  ", 1)],
)
def test_reason_boundary(tmp_path: Path, reason: str, rc: int) -> None:
    _setup_state_dir(tmp_path, consecutive_failures=3)
    assert governor_admin.main(_reset_args(tmp_path, reason)) == rc


def test_symlinked_lock_refused(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _setup_state_dir(tmp_path, consecutive_failures=3)
    tgt = tmp_path / "elsewhere.lock"
    tgt.write_text("", encoding="utf-8")
    (tmp_path / "submitter_state.json.lock").symlink_to(tgt)
    assert governor_admin.main(_reset_args(tmp_path)) == 1
    captured = capsys.readouterr()
    assert "cannot open submitter lock file" in captured.err
    assert _gov(tmp_path)["consecutive_failures"] == 3


def test_submitter_state_not_a_dict_refused(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _setup_state_dir(tmp_path, consecutive_failures=3)
    (tmp_path / "submitter_state.json").write_text("[]", encoding="utf-8")
    assert governor_admin.main(_reset_args(tmp_path)) != 0
    captured = capsys.readouterr()
    assert "submitter state is not a dict" in captured.err
    assert _gov(tmp_path)["consecutive_failures"] == 3


# --- Minor Requirements Tests (m1, m3, m4, m8, m10) ---


def test_reset_audit_failure_leaves_state_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """m1: If audit log append fails, state must remain untouched and rc!=0 without raw traceback."""
    _setup_state_dir(tmp_path, consecutive_failures=3)

    def failing_append(*args: Any, **kwargs: Any) -> None:
        raise OSError("disk full simulated")

    monkeypatch.setattr(governor_admin, "_append_audit_record", failing_append)

    atomic_called = []
    real_atomic = governor_admin.atomic_write_json
    monkeypatch.setattr(governor_admin, "atomic_write_json", lambda *a, **k: (atomic_called.append(1), real_atomic(*a, **k))[1])

    rc = governor_admin.main(_reset_args(tmp_path))
    assert rc == 1
    assert len(atomic_called) == 0
    assert _gov(tmp_path)["consecutive_failures"] == 3
    captured = capsys.readouterr()
    assert "could not write audit log" in captured.err


def test_reset_refused_missing_submitter_keys(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """m3: Submitter state missing binding, n_sent, or spent_upper_wei is refused."""
    _setup_state_dir(tmp_path, consecutive_failures=3)
    submitter_file = tmp_path / "submitter_state.json"

    for missing_key in ("binding", "n_sent", "spent_upper_wei"):
        sub_data = {
            "version": 1,
            "binding": _DEFAULT_BINDING,
            "spent_upper_wei": 100000,
            "n_sent": 1,
            "halted": None,
            "in_flight": None,
        }
        del sub_data[missing_key]
        submitter_file.write_text(json.dumps(sub_data), encoding="utf-8")

        rc = governor_admin.main(_reset_args(tmp_path))
        assert rc == 1
        captured = capsys.readouterr()
        assert "missing required keys" in captured.err
        assert _gov(tmp_path)["consecutive_failures"] == 3


def test_state_dir_validation_guards(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """m4: state-dir must be absolute, non-symlink, mode 0700, and non-root."""
    _setup_state_dir(tmp_path, consecutive_failures=3)

    # 1. Relative path rejected
    rel_path = Path(os.path.relpath(tmp_path, ROOT))
    rc = governor_admin.main(_reset_args(rel_path))
    assert rc == 1
    captured = capsys.readouterr()
    assert "must be an absolute path" in captured.err

    # 2. Symlink rejected
    symlink_dir = tmp_path.parent / (tmp_path.name + "_link")
    try:
        symlink_dir.symlink_to(tmp_path)
        rc = governor_admin.main(_reset_args(symlink_dir))
        assert rc == 1
        captured = capsys.readouterr()
        assert "is a symlink" in captured.err
    finally:
        if symlink_dir.is_symlink():
            symlink_dir.unlink()

    # 3. Permissions not 0700 rejected
    os.chmod(tmp_path, 0o755)
    try:
        rc = governor_admin.main(_reset_args(tmp_path))
        assert rc == 1
        captured = capsys.readouterr()
        assert "mode must be 0700" in captured.err
    finally:
        os.chmod(tmp_path, 0o700)

    # 4. Root euid rejected
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    rc = governor_admin.main(_reset_args(tmp_path))
    assert rc == 1
    captured = capsys.readouterr()
    assert "running as root is forbidden" in captured.err


def test_reset_consecutive_failures_already_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """m8: When consecutive_failures is already 0, return 0 with 'not needed', no state write, no audit."""
    _setup_state_dir(tmp_path, consecutive_failures=0)

    atomic_called = []
    real_atomic = governor_admin.atomic_write_json
    monkeypatch.setattr(governor_admin, "atomic_write_json", lambda *a, **k: (atomic_called.append(1), real_atomic(*a, **k))[1])

    audit_called = []
    real_append = governor_admin._append_audit_record
    monkeypatch.setattr(governor_admin, "_append_audit_record", lambda *a, **k: (audit_called.append(1), real_append(*a, **k))[1])

    rc = governor_admin.main(_reset_args(tmp_path))
    assert rc == 0
    assert len(atomic_called) == 0
    assert len(audit_called) == 0

    captured = capsys.readouterr()
    assert "reset not needed" in captured.out


def test_atomic_write_json_export() -> None:
    """m10: atomic_write_json is exported as a public alias in tools.live.governor."""
    from tools.live.governor import _atomic_write_json, atomic_write_json
    assert callable(atomic_write_json)
    assert atomic_write_json is _atomic_write_json


# --- MAJOR-1: Engine Limits Template Tests ---


def test_engine_limits_template(tmp_path: Path) -> None:
    """Engine template has approved_by_user=false, refused in live mode, readable with allow_unapproved."""
    assert ENGINE_LIMITS_PATH.is_file()

    # 1. Refused when allow_unapproved is False (default)
    with pytest.raises(LimitsNotApproved):
        load_live_limits(ENGINE_LIMITS_PATH, state_dir=tmp_path, stage="window", eth_usd=2700.0)

    # 2. Readable when allow_unapproved=True
    limits = load_live_limits(
        ENGINE_LIMITS_PATH,
        state_dir=tmp_path,
        allow_unapproved=True,
        stage="window",
        eth_usd=2700.0,
    )
    assert limits.approved is False
    assert limits.governor.max_orders_total == 60
    assert limits.governor.max_consecutive_failures == 3
    assert limits.governor.max_loss_usd_per_day == 5.0
    assert limits.governor.total_stop_loss_usd == 6.0
    assert limits.governor.max_gas_wei_per_trade == 200000000000000
    assert limits.governor.max_gas_wei_per_day == 2000000000000000
    assert limits.governor.min_eoa_balance_wei == 500000000000000

    # 3. Canary stage cap is 1
    assert read_stage_cap(ENGINE_LIMITS_PATH, "canary") == 1
    assert read_stage_cap(ENGINE_LIMITS_PATH, "window") == 60


def _extract_all_keys(data: dict, prefix: str = "") -> set[str]:
    keys = set()
    for k, v in data.items():
        full_key = f"{prefix}.{k}" if prefix else k
        keys.add(full_key)
        if isinstance(v, dict):
            keys.update(_extract_all_keys(v, full_key))
    return keys


def test_engine_limits_keys_match_conservative() -> None:
    """MAJOR-1: engine and conservative templates have identical set of keys."""
    with open(ENGINE_LIMITS_PATH, "rb") as f:
        engine_dict = tomllib.load(f)
    with open(CONSERVATIVE_LIMITS_PATH, "rb") as f:
        cons_dict = tomllib.load(f)

    engine_keys = _extract_all_keys(engine_dict)
    cons_keys = _extract_all_keys(cons_dict)
    assert engine_keys == cons_keys


def test_engine_limits_approved_values_exact() -> None:
    """MAJOR-1: engine approved values match HANDOFF_20261002 §2 items exactly."""
    with open(ENGINE_LIMITS_PATH, "rb") as f:
        cfg = tomllib.load(f)

    gov = cfg["governor"]
    assert gov["total_stop_loss_usd"] == 6.0
    assert gov["max_gas_wei_per_trade"] == 200000000000000
    assert gov["max_gas_wei_per_day"] == 2000000000000000
    assert gov["max_loss_usd_per_day"] == 5.0
    assert gov["max_consecutive_failures"] == 3
    assert gov["min_eoa_balance_wei"] == 500000000000000
    assert cfg["stages"]["canary"]["max_orders_total"] == 1
    assert cfg["stages"]["window"]["max_orders_total"] == 60


def test_engine_limits_loader_with_approved_copy(tmp_path: Path) -> None:
    """MAJOR-1: Copy with baseline set to 7.92 and approved=true loads successfully via loader."""
    content = ENGINE_LIMITS_PATH.read_text(encoding="utf-8")
    content = content.replace("approved_by_user = false", "approved_by_user = true")
    content = content.replace("stop_loss_baseline_usd = 0.0", "stop_loss_baseline_usd = 7.92")
    copy_path = tmp_path / "live_limits.engine.approved.toml"
    copy_path.write_text(content, encoding="utf-8")

    limits = load_live_limits(
        copy_path,
        state_dir=tmp_path,
        allow_unapproved=False,
        stage="window",
        eth_usd=2700.0,
    )
    assert limits.approved is True
    assert limits.governor.stop_loss_baseline_usd == 7.92
    assert limits.governor.total_stop_loss_usd == 6.0
    assert limits.governor.max_gas_wei_per_trade == 200000000000000
    assert limits.governor.max_gas_wei_per_day == 2000000000000000
    assert limits.governor.max_loss_usd_per_day == 5.0
    assert limits.governor.max_consecutive_failures == 3
    assert limits.governor.min_eoa_balance_wei == 500000000000000
    assert limits.governor.max_orders_total == 60
