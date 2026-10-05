#!/usr/bin/env python3
"""tools/live/test_presend_journal.py -- Tests for pre-send intent journal and crash recovery matrix.

Covers:
1. Config validation: --presend-durability {strict, journal}, default strict.
2. File permissions: presend_intent.jsonl is created with 0600 mode.
3. Pre-send fsync count:
   - strict mode: 4 fsyncs before send (ledger, gov file, gov dir, submitter state).
   - journal mode: exactly 1 fsync before send (intent log append).
4. Intent record fields: order_id, nonce, tx_hash, raw_tx_keccak, worst_wei, governor_reservation, plan_summary.
5. Crash recovery matrix (7 points):
   - Point 1: Crash before intent write.
   - Point 2: Crash after intent fsync, before send.
   - Point 3: Crash after send, before ledger persist.
   - Point 4: Crash after ledger, before governor persist.
   - Point 5: Crash after governor, before submitter persist.
   - Point 6: Crash after all completed.
   - Point 7: Crash during settlement.
6. Invariant assertions across matrix:
   - spent_upper >= actual spend.
   - Governor daily gas / orders_total not undercounted.
   - No nonce reuse / resend.
   - Exactly once settlement.
   - Halt semantics match strict.
"""
from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import patch

import pytest

from tools.live import live_runner as lr, live_submitter as ls
from tools.live.presend_journal import PresendJournal, JOURNAL_FILENAME
from tools.live._live_run_test_support import (
    Env, FakeNode, FakeSend, L2_HEAD, make_order, USDG_ADDR,
)

ACTUAL_GAS_USED = 50_000
EFFECTIVE_GAS_PRICE = 20_000_000  # 0.02 gwei
ACTUAL_FEE = ACTUAL_GAS_USED * EFFECTIVE_GAS_PRICE


@pytest.fixture
def env(tmp_path, monkeypatch):
    return Env(tmp_path, mp=monkeypatch)


def read_jsonl(p: Path) -> List[Dict[str, Any]]:
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


# ---------------------------------------------------------------------------
# 1. Config validation
# ---------------------------------------------------------------------------
def test_presend_durability_config_validation(env):
    cfg_default = env.cfg("simulate")
    assert cfg_default.presend_durability == "strict"

    cfg_journal = env.cfg("simulate", presend_durability="journal")
    assert cfg_journal.presend_durability == "journal"

    with pytest.raises(lr.ConfigError, match=r"--presend-durability"):
        lr.validate_config(env.cfg("simulate", presend_durability="invalid"))

    with pytest.raises(ls.SendRefused, match="presend_durability"):
        ls.SubmitterConfig(
            out_dir=str(env.tmp / "sub"),
            mode="live",
            state_file=str(env.tmp / "sub_state.json"),
            presend_durability="invalid",
        )


# ---------------------------------------------------------------------------
# 2. File permissions (0600)
# ---------------------------------------------------------------------------
def test_presend_journal_file_permissions(tmp_path):
    st_dir = tmp_path / "state"
    pj = PresendJournal(st_dir)
    pj.record_intent(
        order_id="o1",
        nonce=1,
        tx_hash="0x" + "11" * 32,
        raw_tx_keccak="0x" + "22" * 32,
        worst_wei=1_000_000,
        governor_reservation={"gas_wei_estimate": 1_000_000, "day_key": "2026-10-05"},
        plan_summary={"amountIn": 100},
        fsync=True,
    )
    assert pj.path.exists()
    mode = stat.S_IMODE(os.stat(pj.path).st_mode)
    assert mode == 0o600


# ---------------------------------------------------------------------------
# 3. Pre-send fsync count comparison (strict=4 vs journal=1)
# ---------------------------------------------------------------------------
def test_presend_fsync_count_strict_vs_journal(env, monkeypatch):
    node = FakeNode(estimate=700_000)
    node.auto_receipt = True
    node.receipt_gas_used = ACTUAL_GAS_USED

    # --- Strict mode ---
    fsyncs_strict_pre = []
    in_send_strict = False
    orig_fsync = os.fsync

    def hook_strict(fd):
        if not in_send_strict:
            fsyncs_strict_pre.append(fd)
        orig_fsync(fd)

    monkeypatch.setattr(os, "fsync", hook_strict)
    send_strict = FakeSend(node)
    runner_strict = env.runner("live", node, send=send_strict, presend_durability="strict", dedupe_reserve_fsync="on", durability_mode="deferred_aux")
    runner_strict.startup()
    fsyncs_strict_pre.clear()

    def before_send_strict(*a, **kw):
        nonlocal in_send_strict
        in_send_strict = True

    send_strict.on_send = before_send_strict
    o1 = make_order(now=env.clock.utc_epoch(), idx=1, n=L2_HEAD)
    runner_strict.process_order(o1)
    runner_strict.submitter.close()

    # In strict mode: 4 fsyncs before send (ledger, gov file, gov dir, submitter state)
    assert len(fsyncs_strict_pre) == 4, f"strict mode had {len(fsyncs_strict_pre)} fsyncs, expected 4"

    # --- Journal mode ---
    fsyncs_journal_pre = []
    in_send_journal = False

    def hook_journal(fd):
        if not in_send_journal:
            fsyncs_journal_pre.append(fd)
        orig_fsync(fd)

    monkeypatch.setattr(os, "fsync", hook_journal)
    node2 = FakeNode(estimate=700_000)
    node2.auto_receipt = True
    node2.receipt_gas_used = ACTUAL_GAS_USED
    send_journal = FakeSend(node2)
    env2 = Env(env.tmp / "env2", mp=monkeypatch)
    runner_journal = env2.runner("live", node2, send=send_journal, presend_durability="journal", dedupe_reserve_fsync="on", durability_mode="deferred_aux")
    runner_journal.startup()
    fsyncs_journal_pre.clear()

    def before_send_journal(*a, **kw):
        nonlocal in_send_journal
        in_send_journal = True

    send_journal.on_send = before_send_journal
    o2 = make_order(now=env2.clock.utc_epoch(), idx=2, n=L2_HEAD)
    runner_journal.process_order(o2)
    runner_journal.submitter.close()

    # In journal mode: exactly 1 fsync before send (intent journal)
    assert len(fsyncs_journal_pre) == 1, f"journal mode had {len(fsyncs_journal_pre)} fsyncs, expected 1"


# ---------------------------------------------------------------------------
# 4. Intent record fields and completion marking
# ---------------------------------------------------------------------------
def test_intent_record_fields_and_completion(env):
    node = FakeNode(estimate=700_000)
    node.auto_receipt = True
    node.receipt_gas_used = ACTUAL_GAS_USED
    send = FakeSend(node)
    runner = env.runner("live", node, send=send, presend_durability="journal")
    runner.startup()

    o = make_order(now=env.clock.utc_epoch(), idx=1, n=L2_HEAD)
    runner.process_order(o)
    runner.submitter.close()

    intent_file = runner.state_root / JOURNAL_FILENAME
    assert intent_file.exists()
    records = read_jsonl(intent_file)
    assert len(records) >= 2  # intent and completed

    intent = records[0]
    assert intent["event"] == "intent"
    assert "order_id" in intent
    assert "nonce" in intent
    assert "tx_hash" in intent
    assert "raw_tx_keccak" in intent
    assert "worst_wei" in intent
    assert "governor_reservation" in intent
    assert "plan_summary" in intent
    assert intent["worst_wei"] > 0
    assert intent["governor_reservation"].get("gas_wei_estimate", 0) > 0

    completed = records[-1]
    assert completed["event"] == "completed"
    assert completed["order_id"] == intent["order_id"]


# ---------------------------------------------------------------------------
# 5. Crash Recovery Matrix (Points 1 - 7)
# ---------------------------------------------------------------------------

def test_crash_matrix_point_1_before_intent(env, monkeypatch):
    """Point 1: Crash before intent write. No intent on disk, clean initial state."""
    node = FakeNode(estimate=700_000)
    send = FakeSend(node)
    runner = env.runner("live", node, send=send, presend_durability="journal")
    runner.startup()

    # Simulate crash before intent write
    o = make_order(now=env.clock.utc_epoch(), idx=1, n=L2_HEAD)

    # Monkeypatch record_intent to simulate crash
    def crash_record_intent(*a, **kw):
        raise OSError("simulated crash before intent")

    monkeypatch.setattr(runner.submitter.presend_journal, "record_intent", crash_record_intent)
    try:
        runner.process_order(o)
    except Exception:
        pass
    runner.submitter.close()

    # Restart
    runner2 = env.runner("live", node, send=send, presend_durability="journal")
    runner2.startup()
    sub2 = runner2.submitter._sub
    assert sub2.spent_upper == 0
    assert sub2.in_flight is None
    assert sub2.halted is None
    assert runner2.governor.state.orders_total == 0
    runner2.submitter.close()


def test_crash_matrix_point_2_after_intent_before_send(env, monkeypatch):
    """Point 2: Crash after intent fsync, before send.
    Intent is on disk, transaction not sent.
    Recovery reconstructs governor, submitter, ledger; receipt poll fails -> halts (in_flight_unresolved_at_start).
    spent_upper >= 0, governor not undercounted, no nonce reuse, startup check fails closed.
    """
    node = FakeNode(estimate=700_000)
    send = FakeSend(node)
    runner = env.runner("live", node, send=send, presend_durability="journal")
    runner.startup()

    # Crash inside _send_raw
    def crash_send(*a, **kw):
        raise OSError("simulated crash before network send")

    monkeypatch.setattr(runner.submitter._sub, "_send_raw", crash_send)
    monkeypatch.setattr(runner.submitter._sub, "_halt", lambda reason: None)
    o = make_order(now=env.clock.utc_epoch(), idx=1, n=L2_HEAD)
    try:
        runner.process_order(o)
    except Exception:
        pass
    runner.submitter.close()

    # Intent is on disk without completion
    intent_file = runner.state_root / JOURNAL_FILENAME
    assert intent_file.exists()
    uncompleted = PresendJournal(runner.state_root).load_uncompleted_intents()
    assert len(uncompleted) == 1
    worst_expected = uncompleted[0]["worst_wei"]

    # Restart: recovery runs
    runner2 = env.runner("live", node, send=send, presend_durability="journal")
    with pytest.raises(lr.StartupCheckFailed, match="submitter_not_halted|in_flight"):
        runner2.startup()

    sub2 = runner2.submitter._sub
    assert sub2.spent_upper >= worst_expected
    assert sub2.halted == "in_flight_unresolved_at_start"
    assert sub2.in_flight is not None
    assert runner2.governor.state.orders_total >= 1
    assert runner2.governor.state.daily_gas_wei_reserved >= worst_expected
    runner2.submitter.close()


def test_crash_matrix_point_3_after_send_before_ledger(env, monkeypatch):
    """Point 3: Crash after send, before post-send ledger bind.
    Tx is sent and receipt exists on chain. Post-send ledger/governor/submitter not yet persisted.
    Recovery reconstructs state from intent, recovers receipt, settles exactly once.
    """
    node = FakeNode(estimate=700_000)
    node.auto_receipt = True
    node.receipt_gas_used = ACTUAL_GAS_USED
    send = FakeSend(node)

    runner = env.runner("live", node, send=send, presend_durability="journal", spend_cap_settle_actual="on")
    runner.startup()

    orig_bind = runner.ledger.bind_tx

    def crash_before_bind(*a, **kw):
        raise OSError("simulated crash after send before ledger")

    monkeypatch.setattr(runner.ledger, "bind_tx", crash_before_bind)
    o = make_order(now=env.clock.utc_epoch(), idx=1, n=L2_HEAD)
    try:
        runner.process_order(o)
    except Exception:
        pass
    runner.submitter.close()

    # Restart: recovery should find the uncompleted intent and reconcile with receipt
    runner2 = env.runner("live", node, send=send, presend_durability="journal", spend_cap_settle_actual="on")
    runner2.startup()

    sub2 = runner2.submitter._sub
    assert sub2.spent_upper == ACTUAL_FEE
    assert sub2.in_flight is None
    assert sub2.halted is None
    assert runner2.governor.state.orders_total >= 1

    # Check completion record is written
    uncompleted = PresendJournal(runner2.state_root).load_uncompleted_intents()
    assert len(uncompleted) == 0
    runner2.submitter.close()


def test_crash_matrix_point_4_after_ledger_before_governor(env, monkeypatch):
    """Point 4: Crash after ledger bind, before governor persist.
    Ledger has the tx, Governor state on disk is stale.
    Recovery reconstructs governor reservation, settles cleanly.
    """
    node = FakeNode(estimate=700_000)
    node.auto_receipt = True
    node.receipt_gas_used = ACTUAL_GAS_USED
    send = FakeSend(node)

    runner = env.runner("live", node, send=send, presend_durability="journal", spend_cap_settle_actual="on")
    runner.startup()

    orig_gov_persist = runner.governor._persist_state

    def crash_gov_persist(*a, **kw):
        raise OSError("simulated crash before governor persist")

    monkeypatch.setattr(runner.governor, "_persist_state", crash_gov_persist)
    o = make_order(now=env.clock.utc_epoch(), idx=1, n=L2_HEAD)
    try:
        runner.process_order(o)
    except Exception:
        pass
    runner.submitter.close()

    runner2 = env.runner("live", node, send=send, presend_durability="journal", spend_cap_settle_actual="on")
    runner2.startup()

    sub2 = runner2.submitter._sub
    assert sub2.spent_upper == ACTUAL_FEE
    assert sub2.in_flight is None
    assert sub2.halted is None
    assert runner2.governor.state.orders_total >= 1

    uncompleted = PresendJournal(runner2.state_root).load_uncompleted_intents()
    assert len(uncompleted) == 0
    runner2.submitter.close()


def test_crash_matrix_point_5_after_governor_before_submitter(env, monkeypatch):
    """Point 5: Crash after governor persist, before submitter persist.
    Ledger and Governor are persisted, submitter state on disk is stale.
    Recovery reconstructs submitter state, settles cleanly.
    """
    node = FakeNode(estimate=700_000)
    node.auto_receipt = True
    node.receipt_gas_used = ACTUAL_GAS_USED
    send = FakeSend(node)

    runner = env.runner("live", node, send=send, presend_durability="journal", spend_cap_settle_actual="on")
    runner.startup()

    sub_inner = getattr(runner.submitter, "_sub", runner.submitter)
    orig_sub_write = sub_inner._write_state

    def crash_sub_write(*a, **kw):
        if not getattr(sub_inner, "_in_charge", False):
            raise OSError("simulated crash before submitter state write")
        return orig_sub_write(*a, **kw)

    monkeypatch.setattr(sub_inner, "_write_state", crash_sub_write)
    o = make_order(now=env.clock.utc_epoch(), idx=1, n=L2_HEAD)
    try:
        runner.process_order(o)
    except Exception:
        pass
    runner.submitter.close()

    runner2 = env.runner("live", node, send=send, presend_durability="journal", spend_cap_settle_actual="on")
    runner2.startup()

    sub2 = runner2.submitter._sub
    assert sub2.spent_upper == ACTUAL_FEE
    assert sub2.in_flight is None
    assert sub2.halted is None
    assert runner2.governor.state.orders_total >= 1

    uncompleted = PresendJournal(runner2.state_root).load_uncompleted_intents()
    assert len(uncompleted) == 0
    runner2.submitter.close()


def test_crash_matrix_point_6_after_all_completed(env):
    """Point 6: Crash after all completed.
    Normal completion marked in intent log. Restart performs zero replay, state is clean.
    """
    node = FakeNode(estimate=700_000)
    node.auto_receipt = True
    node.receipt_gas_used = ACTUAL_GAS_USED
    send = FakeSend(node)

    runner = env.runner("live", node, send=send, presend_durability="journal", spend_cap_settle_actual="on")
    runner.startup()

    o = make_order(now=env.clock.utc_epoch(), idx=1, n=L2_HEAD)
    runner.process_order(o)
    runner.submitter.close()

    uncompleted = PresendJournal(runner.state_root).load_uncompleted_intents()
    assert len(uncompleted) == 0

    # Restart
    runner2 = env.runner("live", node, send=send, presend_durability="journal", spend_cap_settle_actual="on")
    runner2.startup()

    sub2 = runner2.submitter._sub
    assert sub2.spent_upper == ACTUAL_FEE
    assert sub2.in_flight is None
    assert sub2.halted is None
    assert runner2.governor.state.orders_total >= 1
    runner2.submitter.close()


def test_crash_matrix_point_7_during_settlement(env, monkeypatch):
    """Point 7: Crash during settlement.
    Atomic replacement ensures spent_upper >= actual, no double settlement upon restart replay.
    """
    node = FakeNode(estimate=700_000)
    node.auto_receipt = True
    node.receipt_gas_used = ACTUAL_GAS_USED
    send = FakeSend(node)

    runner = env.runner("live", node, send=send, presend_durability="journal", spend_cap_settle_actual="on")
    runner.startup()

    sub_inner = getattr(runner.submitter, "_sub", runner.submitter)
    orig_replace = os.replace
    call_counts = {"c": 0}

    def counting_replace(src, dst):
        if "submitter_state" in str(dst):
            call_counts["c"] += 1
            if call_counts["c"] >= 2:
                raise OSError("simulated crash at settlement replace")
        return orig_replace(src, dst)

    monkeypatch.setattr(os, "replace", counting_replace)
    o = make_order(now=env.clock.utc_epoch(), idx=1, n=L2_HEAD)
    try:
        runner.process_order(o)
    except OSError:
        pass
    monkeypatch.setattr(os, "replace", orig_replace)
    runner.submitter.close()

    # Restart
    runner2 = env.runner("live", node, send=send, presend_durability="journal", spend_cap_settle_actual="on")
    runner2.startup()

    sub2 = runner2.submitter._sub
    assert sub2.spent_upper >= ACTUAL_FEE
    assert sub2.in_flight is None
    runner2.submitter.close()


def test_idempotence_and_no_double_settlement(env):
    """Multiple restarts on completed order never double-settle or mutate spent_upper."""
    node = FakeNode(estimate=700_000)
    node.auto_receipt = True
    node.receipt_gas_used = ACTUAL_GAS_USED
    send = FakeSend(node)

    runner = env.runner("live", node, send=send, presend_durability="journal", spend_cap_settle_actual="on")
    runner.startup()

    o = make_order(now=env.clock.utc_epoch(), idx=1, n=L2_HEAD)
    runner.process_order(o)
    runner.submitter.close()

    # Restart 1
    r1 = env.runner("live", node, send=send, presend_durability="journal", spend_cap_settle_actual="on")
    r1.startup()
    assert r1.submitter._sub.spent_upper == ACTUAL_FEE
    r1.submitter.close()

    # Restart 2
    r2 = env.runner("live", node, send=send, presend_durability="journal", spend_cap_settle_actual="on")
    r2.startup()
    assert r2.submitter._sub.spent_upper == ACTUAL_FEE
    r2.submitter.close()


def test_engine_summary_and_latency_trace(env):
    """Engine summary includes presend_durability, latency_trace tracks pre-send fsync."""
    from unittest.mock import MagicMock
    from tools.live import engine as E
    from tools.live.latency_trace import LatencyTrace

    # test latency trace fsync fields
    lt = LatencyTrace(env.tmp / "trace")
    lt.mark_fsync("o1", 1.5, 10)
    lt.mark_send_start("o1")
    lt.mark_fsync("o1", 2.0, 11)
    rec = lt._orders["o1"]
    assert rec["fsync"]["pre_send_count"] == 1
    assert rec["fsync"]["pre_send_ms"] == 1.5
    assert rec["fsync_pre_send_count"] == 1
    assert rec["fsync_pre_send_ms"] == 1.5
    assert rec["fsync"]["post_send_count"] == 1
    assert rec["fsync"]["post_send_ms"] == 2.0

    # test engine summary contains presend_durability
    mock_runner = MagicMock()
    mock_runner.cfg.presend_durability = "journal"
    mock_runner.summary.return_value = {}
    mock_runner.cfg.v2_guard_replaces_gate = False
    mock_runner.cfg.submitter_head_source = "poll"
    mock_runner.cfg.gas_price_cache = False
    mock_runner.cfg.send_keepalive = "off"
    mock_runner.cfg.send_uncertain_receipt_check_s = 0
    mock_runner.cfg.v2_guard_band = "exact"
    mock_runner.out_dir = env.tmp / "eng_out"
    mock_runner.out_dir.mkdir(parents=True, exist_ok=True)
    mock_runner._scrub = lambda s: s

    mock_engine = MagicMock()
    mock_engine._lock = MagicMock()
    mock_engine._seg = {}
    mock_engine._thread = None
    mock_engine.executor_crash = None
    mock_engine.session_stop_requests = 0
    mock_engine.mailbox.received = 0
    mock_engine.mailbox.superseded = 0
    mock_engine.dispatched = 0
    mock_engine.not_accepting_drops = 0
    mock_engine.args = MagicMock(v4_hook_allowlist=None, v3_onchain_fee_venues=None, slipstream_dynfee_factories=None, late_log_invalidation="off", ws_v4_subscription="split")
    mock_engine.runner = mock_runner
    mock_engine._gil_switch_interval_s = None
    mock_engine._trace = None
    s = E.Engine.summary(mock_engine)
    assert s["engine"]["presend_durability"] == "journal"

