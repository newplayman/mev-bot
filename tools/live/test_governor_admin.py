#!/usr/bin/env python3
"""
tools/live/test_governor_admin.py -- Tests for governor_admin.py and engine limits template.
"""
from __future__ import annotations

import fcntl
import json
import os
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.live import governor_admin
from tools.live.governor import GovernorState, _atomic_write_json
from tools.live.limits import LimitsNotApproved, load_live_limits, read_stage_cap

ENGINE_LIMITS_PATH = ROOT / "config" / "live_limits.engine.toml"


def _setup_state_dir(
    state_dir: Path,
    *,
    consecutive_failures: int = 3,
    daily_loss_usd: float = 4.25,
    cumulative_loss_from_baseline_usd: float = 12.5,
    orders_total: int = 8,
    daily_gas_wei_used: int = 500000,
    pending_orders: dict | None = None,
    in_flight: dict | None = None,
    halted: str | None = None,
    audit_entries: list[dict] | None = None,
) -> None:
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
    _atomic_write_json(state_file, st.to_dict())

    if audit_entries is not None:
        with open(audit_file, "w", encoding="utf-8") as f:
            for entry in audit_entries:
                f.write(json.dumps(entry) + "\n")

    sub_payload = {
        "version": 1,
        "spent_upper_wei": 100000,
        "n_sent": orders_total,
        "halted": halted,
        "in_flight": in_flight,
    }
    _atomic_write_json(submitter_file, sub_payload)


def test_show_readonly_mtime(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """show is strictly read-only: file mtimes and contents must not change."""
    _setup_state_dir(tmp_path, consecutive_failures=3, audit_entries=[{"event": "E1"}, {"event": "E2"}])
    gov_file = tmp_path / "governor" / "governor_state.json"
    audit_file = tmp_path / "governor" / "governor_audit.jsonl"

    # Set specific mtimes in the past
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


def test_reset_normal_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """Normal reset: only consecutive_failures -> 0, all other fields preserved, audit appended, fsync invoked."""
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

    audit_fsync_called = []
    real_fsync = os.fsync

    def tracked_fsync(fd: int) -> None:
        audit_fsync_called.append(fd)
        real_fsync(fd)

    monkeypatch.setattr(os, "fsync", tracked_fsync)

    reason_text = "manual inspection verified no leak"
    rc = governor_admin.main([
        "reset-breaker",
        "--state-dir", str(tmp_path),
        "--reason", reason_text,
        "--i-am-the-user-and-approve-reset",
    ])
    assert rc == 0

    # Verify governor state fields (kills MUT04)
    gov_file = tmp_path / "governor" / "governor_state.json"
    with open(gov_file, "r", encoding="utf-8") as f:
        after_state = json.load(f)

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

    # Verify fsync occurred on both state write and audit append (kills MUT06)
    assert len(audit_fsync_called) >= 3

    # Check output
    captured = capsys.readouterr()
    assert "3 -> 0" in captured.out
    assert "Breaker Reset Successful" in captured.out


def test_reset_refused_when_lock_held(tmp_path: Path) -> None:
    """Reset refused when submitter_state.json.lock is held by another process."""
    _setup_state_dir(tmp_path, consecutive_failures=3)
    lock_file = tmp_path / "submitter_state.json.lock"

    fd = os.open(str(lock_file), os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    try:
        rc = governor_admin.main([
            "reset-breaker",
            "--state-dir", str(tmp_path),
            "--reason", "manual inspection pass",
            "--i-am-the-user-and-approve-reset",
        ])
        assert rc == 1  # (kills MUT01)
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)

    # State untouched
    gov_file = tmp_path / "governor" / "governor_state.json"
    with open(gov_file, "r", encoding="utf-8") as f:
        st = json.load(f)
    assert st["consecutive_failures"] == 3


def test_reset_refused_in_flight(tmp_path: Path) -> None:
    """Reset refused if submitter has unresolved in_flight order."""
    _setup_state_dir(tmp_path, consecutive_failures=3, in_flight={"order_id": "0x123", "tx_hash": "0xabc"})

    rc = governor_admin.main([
        "reset-breaker",
        "--state-dir", str(tmp_path),
        "--reason", "manual inspection pass",
        "--i-am-the-user-and-approve-reset",
    ])
    assert rc == 1  # (kills MUT02)

    gov_file = tmp_path / "governor" / "governor_state.json"
    with open(gov_file, "r", encoding="utf-8") as f:
        st = json.load(f)
    assert st["consecutive_failures"] == 3


def test_reset_refused_halted(tmp_path: Path) -> None:
    """Reset refused if submitter is in halted state."""
    _setup_state_dir(tmp_path, consecutive_failures=3, halted="state_binding_mismatch")

    rc = governor_admin.main([
        "reset-breaker",
        "--state-dir", str(tmp_path),
        "--reason", "manual inspection pass",
        "--i-am-the-user-and-approve-reset",
    ])
    assert rc == 1

    gov_file = tmp_path / "governor" / "governor_state.json"
    with open(gov_file, "r", encoding="utf-8") as f:
        st = json.load(f)
    assert st["consecutive_failures"] == 3


def test_reset_refused_pending_orders(tmp_path: Path) -> None:
    """Reset refused if governor has pending orders."""
    _setup_state_dir(tmp_path, consecutive_failures=3, pending_orders={"0x999": {"gas_wei_estimate": 100000}})

    rc = governor_admin.main([
        "reset-breaker",
        "--state-dir", str(tmp_path),
        "--reason", "manual inspection pass",
        "--i-am-the-user-and-approve-reset",
    ])
    assert rc == 1  # (kills MUT03)

    gov_file = tmp_path / "governor" / "governor_state.json"
    with open(gov_file, "r", encoding="utf-8") as f:
        st = json.load(f)
    assert st["consecutive_failures"] == 3


def test_reset_refused_reason_too_short(tmp_path: Path) -> None:
    """Reset refused if reason is empty or less than 8 characters."""
    _setup_state_dir(tmp_path, consecutive_failures=3)

    # short reason
    rc = governor_admin.main([
        "reset-breaker",
        "--state-dir", str(tmp_path),
        "--reason", "short",
        "--i-am-the-user-and-approve-reset",
    ])
    assert rc == 1  # (kills MUT08)

    # whitespace only
    rc = governor_admin.main([
        "reset-breaker",
        "--state-dir", str(tmp_path),
        "--reason", "       ",
        "--i-am-the-user-and-approve-reset",
    ])
    assert rc == 1


def test_reset_refused_missing_flag(tmp_path: Path) -> None:
    """Reset refused if confirmation flag --i-am-the-user-and-approve-reset is omitted."""
    _setup_state_dir(tmp_path, consecutive_failures=3)

    rc = governor_admin.main([
        "reset-breaker",
        "--state-dir", str(tmp_path),
        "--reason", "manual inspection pass",
    ])
    assert rc == 1  # (kills MUT07)


def test_state_file_missing_or_corrupt_rejected(tmp_path: Path) -> None:
    """Show and reset are refused when state files are missing or corrupt, and never create files."""
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir(parents=True)

    # Show on missing
    rc = governor_admin.main(["show", "--state-dir", str(empty_dir)])
    assert rc != 0
    assert not (empty_dir / "governor" / "governor_state.json").exists()

    # Reset on missing
    rc = governor_admin.main([
        "reset-breaker",
        "--state-dir", str(empty_dir),
        "--reason", "manual inspection pass",
        "--i-am-the-user-and-approve-reset",
    ])
    assert rc != 0
    assert not (empty_dir / "governor" / "governor_state.json").exists()
    assert not (empty_dir / "submitter_state.json").exists()

    # Corrupt governor state file
    corrupt_dir = tmp_path / "corrupt"
    gov_dir = corrupt_dir / "governor"
    gov_dir.mkdir(parents=True)
    corrupt_file = gov_dir / "governor_state.json"
    corrupt_file.write_text("{broken json", encoding="utf-8")
    (corrupt_dir / "submitter_state.json").write_text("{}", encoding="utf-8")

    rc = governor_admin.main(["show", "--state-dir", str(corrupt_dir)])
    assert rc != 0
    assert corrupt_file.read_text(encoding="utf-8") == "{broken json"

    rc = governor_admin.main([
        "reset-breaker",
        "--state-dir", str(corrupt_dir),
        "--reason", "manual inspection pass",
        "--i-am-the-user-and-approve-reset",
    ])
    assert rc != 0
    assert corrupt_file.read_text(encoding="utf-8") == "{broken json"


def test_reset_with_kill_file_notifies_but_does_not_block(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """When kill file is present, a warning is printed to stderr, but reset succeeds."""
    _setup_state_dir(tmp_path, consecutive_failures=3)
    kill_path = tmp_path / "LIVE_STOP"
    kill_path.write_text("stop", encoding="utf-8")

    rc = governor_admin.main([
        "reset-breaker",
        "--state-dir", str(tmp_path),
        "--reason", "manual inspection verified safe",
        "--i-am-the-user-and-approve-reset",
        "--kill-file", str(kill_path),
    ])
    assert rc == 0

    captured = capsys.readouterr()
    assert "NOTICE: kill file is present" in captured.err

    # Reset still succeeded
    with open(tmp_path / "governor" / "governor_state.json", "r", encoding="utf-8") as f:
        st = json.load(f)
    assert st["consecutive_failures"] == 0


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
    assert limits.governor.total_stop_loss_usd == 20.0
    assert limits.governor.max_gas_wei_per_trade == 2000000000000000
    assert limits.governor.max_gas_wei_per_day == 10000000000000000
    assert limits.governor.min_eoa_balance_wei == 500000000000000

    # 3. Canary stage cap is 1
    assert read_stage_cap(ENGINE_LIMITS_PATH, "canary") == 1
    assert read_stage_cap(ENGINE_LIMITS_PATH, "window") == 60
