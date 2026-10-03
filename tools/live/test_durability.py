"""R20-DURABILITY tests: verification of strict vs deferred_aux disk durability.

Pins:
1. strict mode: fsync call sequence matches baseline 30fed25.
2. deferred_aux mode: before send_raw only critical state files (read by recovery) are fsync'd;
   auxiliary files (audit log, simulate record, journal) are deferred until after send_raw.
3. Deferred fsyncs are flushed after send_raw, upon rejection/skip, and upon finish/stop without leakage.
4. Immediate writes: write+flush happens immediately; data is readable in page cache before fsync.
5. Crash recovery equivalence: crashes at Point 1 (pre-send after last state fsync) and
   Point 2 (post-send before aux flush) recover to the EXACT same state as strict mode.
"""
from __future__ import annotations

import builtins
import inspect
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

import tools.live.durability as d_mod
import tools.live.engine as E
import tools.live.live_runner as lr
import tools.live.live_submitter as ls
from tools.live.receipt_ledger import ReceiptLedger
from tools.live.test_engine import EE, FakePipe, L2_HEAD, mk_order, order_dict, run_one


@pytest.fixture
def ee(tmp_path, monkeypatch):
    return EE(tmp_path, monkeypatch)


def _track_io(monkeypatch):
    """Tracks every os.fsync and os.replace call with file identity."""
    events = []
    fd_to_path = {}
    real_fsync = os.fsync
    real_replace = os.replace
    real_open = builtins.open
    real_os_open = os.open

    def my_open(file, *args, **kwargs):
        f = real_open(file, *args, **kwargs)
        try:
            fd_to_path[f.fileno()] = str(file)
        except Exception:
            pass
        return f

    def my_os_open(path, *args, **kwargs):
        fd = real_os_open(path, *args, **kwargs)
        try:
            fd_to_path[fd] = str(path)
        except Exception:
            pass
        return fd

    def my_fsync(fd):
        full_path = fd_to_path.get(fd, "unknown")
        name = os.path.basename(full_path)
        events.append({"op": "fsync", "path": name, "full_path": full_path})
        return real_fsync(fd)

    def my_replace(src, dst):
        events.append({"op": "replace", "path": os.path.basename(str(dst)), "full_path": str(dst)})
        return real_replace(src, dst)

    monkeypatch.setattr(builtins, "open", my_open)
    monkeypatch.setattr(os, "open", my_os_open)
    monkeypatch.setattr(os, "fsync", my_fsync)
    monkeypatch.setattr(os, "replace", my_replace)
    return events


def test_strict_fsync_sequence_matches_baseline(ee, monkeypatch):
    """In strict mode (default), the fsync sequence on the hot path before send_raw
    contains all 9 fsyncs including governor_audit.jsonl and simulate.jsonl."""
    eng = ee.live("canary", durability_mode="strict")
    pipe = FakePipe(L2_HEAD)
    eng._pipeline = pipe
    r = eng.runner

    # Start tracking after runner startup is done, strictly for order 1
    events = _track_io(monkeypatch)
    pre_send_events = []

    def on_send(raw):
        nonlocal pre_send_events
        pre_send_events = list(events)

    ee.send.on_send = on_send

    run_one(eng, mk_order(1, at=r.clock.utc_epoch()))

    pre_send_fsyncs = [e["path"] for e in pre_send_events if e["op"] == "fsync"]
    assert len(pre_send_fsyncs) == 9, f"expected 9 pre-send fsyncs in strict, got {len(pre_send_fsyncs)}: {pre_send_fsyncs}"

    # Verify order of files
    assert pre_send_fsyncs[0] == "governor_audit.jsonl"
    assert pre_send_fsyncs[1] == "simulate.jsonl"
    assert pre_send_fsyncs[2] == "receipt_ledger.jsonl"
    assert "governor_state" in pre_send_fsyncs[3]
    assert pre_send_fsyncs[4] == "governor"
    assert pre_send_fsyncs[5] == "governor_audit.jsonl"
    assert "governor_state" in pre_send_fsyncs[6]
    assert pre_send_fsyncs[7] == "governor"
    assert pre_send_fsyncs[8] == "submitter_state.json.tmp"

    # Summary checks
    summ = eng.summary()
    assert summ["durability"]["mode"] == "strict"
    assert summ["durability"]["deferred_fsyncs"] == 0
    assert summ["durability"]["deferred_flush_batches"] == 0


def test_deferred_aux_fsync_sequence(ee, monkeypatch):
    """In deferred_aux mode:
    1. Before send_raw, ONLY state files needed by recovery are fsync'd (6 fsyncs, 0 aux fsyncs).
    2. governor_audit.jsonl and simulate.jsonl are NEVER fsync'd before send_raw.
    3. Deferred fsyncs are flushed after send_raw.
    """
    eng = ee.live("canary", durability_mode="deferred_aux")
    pipe = FakePipe(L2_HEAD)
    eng._pipeline = pipe
    r = eng.runner

    # Start tracking after runner startup is done, strictly for order 1
    events = _track_io(monkeypatch)
    pre_send_events = []

    def on_send(raw):
        nonlocal pre_send_events
        pre_send_events = list(events)

    ee.send.on_send = on_send

    run_one(eng, mk_order(1, at=r.clock.utc_epoch()))

    pre_send_fsyncs = [e["path"] for e in pre_send_events if e["op"] == "fsync"]
    assert len(pre_send_fsyncs) == 6, f"expected 6 pre-send fsyncs in deferred_aux, got {len(pre_send_fsyncs)}: {pre_send_fsyncs}"

    # Verify only recovery-critical state files were fsync'd before send
    assert "receipt_ledger.jsonl" in pre_send_fsyncs[0]
    assert "governor" in pre_send_fsyncs[1] or "governor_state" in pre_send_fsyncs[1]
    assert "submitter_state.json.tmp" in pre_send_fsyncs[-1]

    # Verify audit log and simulate.jsonl were NOT fsync'd before send
    assert "governor_audit.jsonl" not in pre_send_fsyncs
    assert "simulate.jsonl" not in pre_send_fsyncs

    # But they ARE fsync'd after send
    all_fsyncs = [e["path"] for e in events if e["op"] == "fsync"]
    assert "governor_audit.jsonl" in all_fsyncs
    assert "simulate.jsonl" in all_fsyncs
    assert "runner_orders.jsonl" in all_fsyncs

    # Durability metrics
    summ = eng.summary()
    assert summ["durability"]["mode"] == "deferred_aux"
    assert summ["durability"]["deferred_fsyncs"] >= 3
    assert summ["durability"]["deferred_flush_batches"] >= 2
    assert r.durability.pending_count == 0


def test_deferred_aux_rejected_order_flushes(ee, monkeypatch):
    """When an order is rejected before sending (e.g. governor rejection or stale),
    the deferred fsyncs are flushed before process_order returns."""
    eng = ee.live("canary", durability_mode="deferred_aux")
    pipe = FakePipe(L2_HEAD)
    eng._pipeline = pipe
    r = eng.runner

    events = _track_io(monkeypatch)

    # Force a governor rejection by tripping max loss
    r.governor.config.max_loss_usd_per_day = 0.0001
    r.governor.state.daily_loss_usd = 100.0

    run_one(eng, mk_order(1, at=r.clock.utc_epoch()))

    # Order must not have been sent
    assert r.m.sent == 0
    # But audit log and journal must have been flushed to disk
    assert r.durability.pending_count == 0
    assert r.durability.deferred_flush_batches >= 1

    all_fsyncs = [e["path"] for e in events if e["op"] == "fsync"]
    assert "governor_audit.jsonl" in all_fsyncs
    assert "runner_orders.jsonl" in all_fsyncs


def test_deferred_aux_finish_flushes_all_pending(ee, monkeypatch):
    """When the runner finishes, any pending deferred fsyncs are flushed."""
    eng = ee.live("canary", durability_mode="deferred_aux")
    r = eng.runner
    r.startup()

    # Append an auxiliary record through runner's normal path
    r._append(r._sim_path, {"test": "record"})
    assert r.durability.pending_count >= 1

    events = _track_io(monkeypatch)
    r.finish()

    assert r.durability.pending_count == 0
    assert any(e["op"] == "fsync" and e["path"] == "simulate.jsonl" for e in events)


def test_deferred_aux_immediate_write_and_order(ee, monkeypatch):
    """In deferred_aux mode, writes and flushes are immediate (data is readable in page cache)
    and append order is preserved."""
    eng = ee.live("canary", durability_mode="deferred_aux")
    pipe = FakePipe(L2_HEAD)
    eng._pipeline = pipe
    r = eng.runner

    written_data = []

    def on_send(raw):
        # Right before send_raw, the auxiliary files must ALREADY contain the lines on disk!
        audit_file = r.governor.config.audit_log_path
        sim_file = r.out_dir / "simulate.jsonl"
        assert audit_file.exists() and len(audit_file.read_bytes()) > 0
        assert sim_file.exists() and len(sim_file.read_bytes()) > 0
        written_data.append("read_ok")

    ee.send.on_send = on_send
    run_one(eng, mk_order(1, at=r.clock.utc_epoch()))
    assert written_data == ["read_ok"]


def _run_crash_scenario(base_tmp: Path, mode: str, point: str) -> None:
    """Helper for crash recovery testing."""
    pass


def test_crash_recovery_identical_point1(tmp_path, monkeypatch):
    """Point 1 crash: after last pre-send state fsync (submitter_state.json), before send_raw.
    Startup recovery on the same state dir produces IDENTICAL recovery outcomes in strict and deferred_aux."""
    base_tmp = tmp_path / "point1"
    base_tmp.mkdir(parents=True)

    class SimulatedCrash(Exception):
        pass

    orig_charge = ls.LiveSubmitter._check_caps_and_charge

    def hook_charge(sub_self, *a, **kw):
        orig_charge(sub_self, *a, **kw)
        raise SimulatedCrash("point1 crash")

    monkeypatch.setattr(ls.LiveSubmitter, "_check_caps_and_charge", hook_charge)

    # 1. Strict crash
    ee_s = EE(base_tmp / "s", monkeypatch)
    eng_s = ee_s.live("canary", durability_mode="strict")
    r_s = eng_s.runner
    try:
        r_s.process_order(order_dict(mk_order(1, at=r_s.clock.utc_epoch())))
    except SimulatedCrash:
        pass
    r_s.submitter.close()

    # 2. Deferred crash
    ee_d = EE(base_tmp / "d", monkeypatch)
    eng_d = ee_d.live("canary", durability_mode="deferred_aux")
    r_d = eng_d.runner
    try:
        r_d.process_order(order_dict(mk_order(1, at=r_d.clock.utc_epoch())))
    except SimulatedCrash:
        pass
    r_d.submitter.close()

    # Discard un-fsync'd auxiliary log buffers by truncating them
    af = r_d.governor.config.audit_log_path
    if af.exists():
        af.write_bytes(b"")
    sf = r_d.out_dir / "simulate.jsonl"
    if sf.exists():
        sf.write_bytes(b"")

    monkeypatch.setattr(ls.LiveSubmitter, "_check_caps_and_charge", orig_charge)

    # Restart both on their existing environments
    eng_s2 = ee_s.engine("live", stage="canary", first_run=None)
    eng_s2.runner.startup()

    eng_d2 = ee_d.engine("live", stage="canary", first_run=None)
    eng_d2.runner.startup()

    rs2, rd2 = eng_s2.runner, eng_d2.runner
    try:
        assert rs2.submitter.in_flight == rd2.submitter.in_flight
        assert rs2.submitter.n_sent == rd2.submitter.n_sent
        assert rs2.governor.state.orders_total == rd2.governor.state.orders_total
        assert rs2.governor.state.daily_gas_wei_used == rd2.governor.state.daily_gas_wei_used
        assert rs2.ledger.in_flight() == rd2.ledger.in_flight()
        assert rs2._nonce == rd2._nonce
    finally:
        rs2.submitter.close()
        rd2.submitter.close()


def test_crash_recovery_identical_point2(tmp_path, monkeypatch):
    """Point 2 crash: after send_raw returns, before deferred aux fsync.
    Startup recovery on the same state dir produces IDENTICAL recovery outcomes in strict and deferred_aux."""
    base_tmp = tmp_path / "point2"
    base_tmp.mkdir(parents=True)

    class SimulatedCrash(Exception):
        pass

    orig_flush = d_mod.DurabilityCoordinator.flush

    def hook_flush(dur_self, *a, **kw):
        raise SimulatedCrash("point2 crash")

    monkeypatch.setattr(d_mod.DurabilityCoordinator, "flush", hook_flush)

    # 1. Strict crash
    ee_s = EE(base_tmp / "s", monkeypatch)
    eng_s = ee_s.live("canary", durability_mode="strict")
    r_s = eng_s.runner
    try:
        r_s.process_order(order_dict(mk_order(1, at=r_s.clock.utc_epoch())))
    except SimulatedCrash:
        pass
    r_s.submitter.close()

    # 2. Deferred crash
    ee_d = EE(base_tmp / "d", monkeypatch)
    eng_d = ee_d.live("canary", durability_mode="deferred_aux")
    r_d = eng_d.runner
    try:
        r_d.process_order(order_dict(mk_order(1, at=r_d.clock.utc_epoch())))
    except SimulatedCrash:
        pass
    r_d.submitter.close()

    # Discard un-fsync'd auxiliary log buffers by truncating them
    af = r_d.governor.config.audit_log_path
    if af.exists():
        af.write_bytes(b"")
    sf = r_d.out_dir / "simulate.jsonl"
    if sf.exists():
        sf.write_bytes(b"")

    monkeypatch.setattr(d_mod.DurabilityCoordinator, "flush", orig_flush)

    # Restart both on their existing environments
    eng_s2 = ee_s.engine("live", stage="canary", first_run=None)
    eng_s2.runner.startup()

    eng_d2 = ee_d.engine("live", stage="canary", first_run=None)
    eng_d2.runner.startup()

    rs2, rd2 = eng_s2.runner, eng_d2.runner
    try:
        assert rs2.submitter.in_flight == rd2.submitter.in_flight
        assert rs2.submitter.n_sent == rd2.submitter.n_sent
        assert rs2.governor.state.orders_total == rd2.governor.state.orders_total
        assert rs2.governor.state.daily_gas_wei_used == rd2.governor.state.daily_gas_wei_used
        assert rs2.ledger.in_flight() == rd2.ledger.in_flight()
        assert rs2._nonce == rd2._nonce
    finally:
        rs2.submitter.close()
        rd2.submitter.close()


def test_ledger_discipline_fsync_before_memory(tmp_path, monkeypatch):
    """ReceiptLedger discipline: every state change is appended to JSONL and fsync'd
    strictly BEFORE in-memory state changes, even under deferred_aux mode."""
    from tools.live.governor import Governor, GovernorConfig
    ledger_dir = tmp_path / "ledger"
    gov = Governor(GovernorConfig())
    dur = d_mod.DurabilityCoordinator("deferred_aux")
    gov.durability = dur
    ledger = ReceiptLedger(ledger_dir, gov, clock=lambda: 1000.0)

    fsync_called_order = []
    real_fsync = os.fsync

    def tracked_fsync(fd):
        # When fsync is called during register_order, memory entries must NOT have the order yet!
        fsync_called_order.append(len(ledger._entries))
        return real_fsync(fd)

    monkeypatch.setattr(os, "fsync", tracked_fsync)
    ledger.register_order("order-123", gas_wei_estimate=1000, worst_loss_usd=0.0)

    # Before append, _entries had 0 items. At first fsync time (_append_line), it must still have 0 items!
    assert fsync_called_order[0] == 0, f"Memory was modified before JSONL append fsync: {fsync_called_order}"
    assert len(ledger._entries) == 1
