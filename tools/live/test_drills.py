"""R20-LIVE (A9 + A7 rehearsal) tests: every drill in tools.live.drills, run for real (fake submitter/receipts)."""
from __future__ import annotations

import json
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from tools.live import drills
from tools.live.drills import (
    DRILLS,
    DrillOrder,
    DrillRunner,
    FakeSubmitter,
    drill_consecutive_failures,
    drill_crash_restart,
    drill_kill_file,
    drill_probe_receipts,
    drill_state_corrupt,
    make_governor_config,
)
from tools.live.governor import Governor
from tools.live.receipt_ledger import LOG_NAME, ReceiptLedger

ROOT = Path(drills.__file__).resolve().parent.parent.parent


def _assert_all(result):
    failed = [k for k, v in result.checks.items() if not v]
    assert result.passed and not failed, (result.name, failed, result.details)


def test_kill_file_refuses_and_never_submits(tmp_path: Path):
    _assert_all(drill_kill_file(tmp_path))


def test_kill_file_checked_fresh_each_evaluation(tmp_path: Path):
    cfg = make_governor_config(tmp_path)
    gov = Governor(cfg)
    runner = DrillRunner(gov, ReceiptLedger(tmp_path / "ledger", gov), FakeSubmitter())
    assert runner.try_order(DrillOrder(), "a")["submitted"]
    cfg.kill_switch_file.write_text("x")
    assert runner.try_order(DrillOrder(), "b")["decision"].stop
    cfg.kill_switch_file.unlink()
    assert runner.try_order(DrillOrder(), "c")["submitted"]
    assert len(runner.submitter.submitted) == 2


def test_three_consecutive_failures_trip_the_breaker(tmp_path: Path):
    res = drill_consecutive_failures(tmp_path)
    _assert_all(res)
    assert res.details["consecutive_failures"] == 3 == res.details["limit"]


def test_two_failures_then_a_success_does_not_trip(tmp_path: Path):
    cfg = make_governor_config(tmp_path)
    gov = Governor(cfg)
    runner = DrillRunner(gov, ReceiptLedger(tmp_path / "ledger", gov), FakeSubmitter())
    for i, status in enumerate((0, 0, 1)):
        r = runner.try_order(DrillOrder(), f"o{i}")
        assert r["submitted"]
        runner.deliver(r["tx_hash"], status=status)
    assert gov.state.consecutive_failures == 0
    assert runner.try_order(DrillOrder(), "next")["submitted"]


def test_kill_minus_9_then_restart_recovers_state_and_mapping(tmp_path: Path):
    res = drill_crash_restart(tmp_path)
    _assert_all(res)
    assert res.details["child_returncode"] == -signal.SIGKILL


def test_kill_minus_9_restart_with_torn_ledger_tail(tmp_path: Path):
    proc = subprocess.run(
        [sys.executable, "-m", "tools.live.drills", "--child-crash", "--workdir", str(tmp_path)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == -signal.SIGKILL
    facts = json.loads(proc.stdout.strip().splitlines()[-1])
    log_path = tmp_path / "ledger" / LOG_NAME
    log_path.write_bytes(log_path.read_bytes() + b'{"seq": 77, "event": "settle", "order_id": "cr-2", "sett')
    cfg = make_governor_config(tmp_path)
    gov = Governor(cfg)
    ledger = ReceiptLedger(tmp_path / "ledger", gov)
    assert ledger.order_for_tx(facts["tx2"]) == "cr-2"
    assert set(gov.state.pending_orders) == {"cr-2", "cr-3"}


def test_corrupt_state_file_is_a_permanent_refusal(tmp_path: Path):
    _assert_all(drill_state_corrupt(tmp_path))


def test_probe_receipts_drive_the_governor_to_the_exact_measured_spend(tmp_path: Path):
    res = drill_probe_receipts(tmp_path)
    _assert_all(res)
    assert res.details["daily_gas_wei_used"] == 43_086_792_000_000
    assert res.details["receipt_total_wei"] == 43_086_792_000_000
    assert res.details["summary_spend_actual_wei"] == 43_086_792_000_000
    assert res.details["balance_diff_wei"] == 43_086_792_000_000


def test_probe_fixture_matches_the_published_probe_summary():
    finals = [json.loads(line) for line in open(drills.PROBE_RECORDS) if line.strip()]
    assert len(finals) == 100 and {r["kind"] for r in finals} == {"final"}
    assert {r["receipt_status"] for r in finals} == {"0x1"}  # self-transfers: all status 1, no executeArb
    assert sorted(r["nonce"] for r in finals) == list(range(101, 201))
    assert len({r["tx_hash"] for r in finals}) == 100


def test_cli_runs_every_drill_and_exits_zero(tmp_path: Path):
    proc = subprocess.run(
        [sys.executable, "-m", "tools.live.drills", "--workdir", str(tmp_path)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=300,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    report = json.loads(proc.stdout)
    assert {r["name"] for r in report} == set(DRILLS) and all(r["passed"] for r in report)


def test_fake_submitter_is_a_submitter_and_never_signs():
    from tools.live.submitter import Submitter

    sub = FakeSubmitter()
    assert isinstance(sub, Submitter)
    h = sub.submit(b"opaque")
    assert sub.get_transaction_status(h) == "pending" and sub.get_transaction_status("0x00") == "unknown"
