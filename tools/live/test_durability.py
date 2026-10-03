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
import hashlib
import inspect
import json
import os
from pathlib import Path
import threading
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
    x = EE(tmp_path, monkeypatch)
    yield x
    x.shutdown_all()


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

    # Post-send strict sequence must fsync the journal (runner_orders.jsonl)
    all_fsyncs = [e["path"] for e in events if e["op"] == "fsync"]
    journal_fsyncs = [p for p in all_fsyncs if p == "runner_orders.jsonl"]
    assert len(journal_fsyncs) >= 2, f"strict must fsync journal at sent and settled, got: {journal_fsyncs}"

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

    # Ensure critical core files never entered durability pending set
    assert "receipt_ledger.jsonl" not in [p.name for p in r.durability._pending_paths]
    assert "submitter_state.json" not in [p.name for p in r.durability._pending_paths]
    assert "governor_state.json" not in [p.name for p in r.durability._pending_paths]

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


class _DurableTracker:
    """Tracks byte-for-byte durable views across os.fsync and os.replace calls.
    Critical invariant: os.replace carries ONLY what the tmp file had made durable via os.fsync.
    Un-fsynced tmp files yield empty b'' upon replace.
    """

    def __init__(self, monkeypatch, state_root: Path):
        self.state_root = Path(os.path.realpath(str(state_root)))
        self.durable: Dict[str, bytes] = {}
        self.points: Dict[str, Dict[str, bytes]] = {}
        self.snaps: List[Tuple[str, Dict[str, bytes]]] = []
        self._real_fsync = os.fsync
        self._real_replace = os.replace
        self._real_open = builtins.open
        self._real_os_open = os.open
        self.fd_to_path: Dict[int, str] = {}

        for dp, _, fn in os.walk(str(self.state_root)):
            for f in fn:
                if not f.endswith(".lock"):
                    p = os.path.realpath(os.path.join(dp, f))
                    self.durable[p] = Path(p).read_bytes()
        self.snaps.append(("initial", dict(self.durable)))

        tracker = self

        def my_open(file, *args, **kwargs):
            f = tracker._real_open(file, *args, **kwargs)
            try:
                tracker.fd_to_path[f.fileno()] = os.path.realpath(str(file))
            except Exception:
                pass
            return f

        def my_os_open(path, *args, **kwargs):
            fd = tracker._real_os_open(path, *args, **kwargs)
            try:
                tracker.fd_to_path[fd] = os.path.realpath(str(path))
            except Exception:
                pass
            return fd

        def my_fsync(fd):
            res = tracker._real_fsync(fd)
            p = tracker.fd_to_path.get(fd)
            if p and (p == str(tracker.state_root) or p.startswith(str(tracker.state_root) + os.sep)):
                if not os.path.isdir(p):
                    try:
                        tracker.durable[p] = Path(p).read_bytes()
                    except OSError:
                        pass
                tracker.snaps.append((f"fsync:{os.path.basename(p)}", dict(tracker.durable)))
            return res

        def my_replace(src, dst):
            rsrc = os.path.realpath(str(src))
            rdst = os.path.realpath(str(dst))
            if rdst == str(tracker.state_root) or rdst.startswith(str(tracker.state_root) + os.sep):
                # An un-fsynced tmp file carries b''
                tracker.durable[rdst] = tracker.durable.pop(rsrc, b"")
                tracker.snaps.append((f"replace:{os.path.basename(rdst)}", dict(tracker.durable)))
            return tracker._real_replace(src, dst)

        monkeypatch.setattr(builtins, "open", my_open)
        monkeypatch.setattr(os, "open", my_os_open)
        monkeypatch.setattr(os, "fsync", my_fsync)
        monkeypatch.setattr(os, "replace", my_replace)

    def mark(self, name: str):
        self.points[name] = dict(self.durable)

    def restore(self, snap: Dict[str, bytes]):
        for dp, _, fn in os.walk(str(self.state_root)):
            for f in fn:
                if not f.endswith(".lock"):
                    p = os.path.realpath(os.path.join(dp, f))
                    if p not in snap:
                        try:
                            os.unlink(p)
                        except OSError:
                            pass
        for p, b in snap.items():
            os.makedirs(os.path.dirname(p), exist_ok=True)
            Path(p).write_bytes(b)


def _fingerprint_engine(eng: Any) -> Dict[str, Any]:
    r = eng.runner
    sub = r.submitter
    inf = getattr(sub, "in_flight", None)
    if isinstance(inf, dict):
        inf_keys = sorted(inf.keys())
    elif isinstance(inf, (list, set)):
        inf_keys = sorted(inf)
    else:
        inf_keys = []
    return {
        "in_flight": inf_keys,
        "n_sent": getattr(sub, "n_sent", 0),
        "orders_total": r.governor.state.orders_total if hasattr(r, "governor") else 0,
        "daily_gas_wei": r.governor.state.daily_gas_wei_used if hasattr(r, "governor") else 0,
        "ledger_in_flight": [x["order_id"] for x in (r.ledger.in_flight() if getattr(r, "ledger", None) else [])],
        "nonce": getattr(r, "_nonce", 0),
    }


def test_crash_recovery_identical_point1(tmp_path, monkeypatch):
    """Point 1 crash: after last pre-send state fsync (submitter_state.json), before send_raw.
    Restores the exact durable view on disk and verifies strict == deferred_aux.
    Kills M01, M02, M03 if core fsync is skipped or deferred."""
    base_tmp = tmp_path / "point1"
    base_tmp.mkdir(parents=True)

    # 1. Run strict to Point 1
    ee_s = EE(base_tmp / "s", monkeypatch)
    eng_s = ee_s.live("canary", durability_mode="strict")
    eng_s._pipeline = FakePipe(L2_HEAD)
    tr_s = _DurableTracker(monkeypatch, base_tmp / "s" / "state")
    ee_s.send.on_send = lambda raw: tr_s.mark("point1")
    run_one(eng_s, mk_order(1, at=eng_s.runner.clock.utc_epoch()))
    snap_s = tr_s.points["point1"]
    ee_s.shutdown_all()

    # 2. Run deferred_aux to Point 1
    ee_d = EE(base_tmp / "d", monkeypatch)
    eng_d = ee_d.live("canary", durability_mode="deferred_aux")
    eng_d._pipeline = FakePipe(L2_HEAD)
    tr_d = _DurableTracker(monkeypatch, base_tmp / "d" / "state")
    ee_d.send.on_send = lambda raw: tr_d.mark("point1")
    run_one(eng_d, mk_order(1, at=eng_d.runner.clock.utc_epoch()))
    snap_d = tr_d.points["point1"]
    ee_d.shutdown_all()

    # Core files must have been made durable (non-empty) in both modes (kills M01, M02, M03)
    for snap in (snap_s, snap_d):
        core_files = {os.path.basename(p): b for p, b in snap.items()}
        assert len(core_files.get("submitter_state.json", b"")) > 10, "submitter_state.json missing or not durable"
        assert len(core_files.get("governor_state.json", b"")) > 10, "governor_state.json missing or not durable"
        assert len(core_files.get("receipt_ledger.jsonl", b"")) > 10, "receipt_ledger.jsonl missing or not durable"
        # Validate that JSON states are valid JSON (an un-fsync'd tmp replace produces empty bytes)
        json.loads(core_files["submitter_state.json"])
        json.loads(core_files["governor_state.json"])

    # 3. Restore durable state on disk and restart engines
    tr_s.restore(snap_s)
    eng_s2 = ee_s.engine("live", stage="canary", first_run=None)
    eng_s2._pipeline = FakePipe(L2_HEAD)
    eng_s2.runner.startup()
    fp_s = _fingerprint_engine(eng_s2)
    ee_s.shutdown_all()

    tr_d.restore(snap_d)
    eng_d2 = ee_d.engine("live", stage="canary", first_run=None)
    eng_d2._pipeline = FakePipe(L2_HEAD)
    eng_d2.runner.startup()
    fp_d = _fingerprint_engine(eng_d2)
    ee_d.shutdown_all()

    assert fp_s == fp_d, f"Point 1 recovery differs:\nstrict: {fp_s}\ndeferred: {fp_d}"


def test_crash_recovery_identical_point2(tmp_path, monkeypatch):
    """Point 2 crash: post-send and post-settlement.
    Restores durable state and verifies restart recovery fingerprint matches strict.
    Kills M09 if ledger snapshot is not durable."""
    base_tmp = tmp_path / "point2"
    base_tmp.mkdir(parents=True)

    # 1. Run strict through completion
    ee_s = EE(base_tmp / "s", monkeypatch)
    eng_s = ee_s.live("canary", durability_mode="strict")
    eng_s._pipeline = FakePipe(L2_HEAD)
    tr_s = _DurableTracker(monkeypatch, base_tmp / "s" / "state")
    run_one(eng_s, mk_order(1, at=eng_s.runner.clock.utc_epoch()))
    snap_s = dict(tr_s.durable)
    ee_s.shutdown_all()

    # 2. Run deferred_aux through completion
    ee_d = EE(base_tmp / "d", monkeypatch)
    eng_d = ee_d.live("canary", durability_mode="deferred_aux")
    eng_d._pipeline = FakePipe(L2_HEAD)
    tr_d = _DurableTracker(monkeypatch, base_tmp / "d" / "state")
    run_one(eng_d, mk_order(1, at=eng_d.runner.clock.utc_epoch()))
    snap_d = dict(tr_d.durable)
    ee_d.shutdown_all()

    # Verify snapshot was durable (kills M09)
    for snap in (snap_s, snap_d):
        core_files = {os.path.basename(p): b for p, b in snap.items()}
        assert len(core_files.get("receipt_ledger_snapshot.json", b"")) > 10, "snapshot missing or empty"
        json.loads(core_files["receipt_ledger_snapshot.json"])

    # 3. Restore and restart both, replaying the same order
    tr_s.restore(snap_s)
    eng_s2 = ee_s.engine("live", stage="canary", first_run=None)
    eng_s2._pipeline = FakePipe(L2_HEAD)
    eng_s2.runner.startup()
    run_one(eng_s2, mk_order(1, at=eng_s2.runner.clock.utc_epoch()))
    fp_s = _fingerprint_engine(eng_s2)
    ee_s.shutdown_all()

    tr_d.restore(snap_d)
    eng_d2 = ee_d.engine("live", stage="canary", first_run=None)
    eng_d2._pipeline = FakePipe(L2_HEAD)
    eng_d2.runner.startup()
    run_one(eng_d2, mk_order(1, at=eng_d2.runner.clock.utc_epoch()))
    fp_d = _fingerprint_engine(eng_d2)
    ee_d.shutdown_all()

    assert fp_s == fp_d, f"Point 2 recovery differs:\nstrict: {fp_s}\ndeferred: {fp_d}"


def test_crash_recovery_matrix_deferred_equals_strict(tmp_path, monkeypatch):
    """Crash matrix across fsync/replace boundaries: restores durable state at each core boundary,
    restarts engines WITHOUT auto_receipt=True, and asserts recovered engine state in deferred_aux
    strictly equals strict."""
    base_tmp = tmp_path / "matrix"
    base_tmp.mkdir(parents=True)

    def _extract_distinct_core_snaps(snaps):
        seen = set()
        distinct = []
        for lbl, snap in snaps:
            core = {os.path.basename(p): b for p, b in snap.items() if not p.endswith(".jsonl") or "ledger" in p}
            key = tuple(sorted((k, hashlib.sha1(v).hexdigest()) for k, v in core.items()))
            if key not in seen:
                seen.add(key)
                distinct.append((lbl, snap))
        return distinct

    # 1. Collect snaps for strict
    ee_s = EE(base_tmp / "s", monkeypatch)
    eng_s = ee_s.live("canary", durability_mode="strict")
    eng_s._pipeline = FakePipe(L2_HEAD)
    tr_s = _DurableTracker(monkeypatch, base_tmp / "s" / "state")
    run_one(eng_s, mk_order(1, at=eng_s.runner.clock.utc_epoch()))
    core_snaps_s = _extract_distinct_core_snaps(tr_s.snaps)
    ee_s.shutdown_all()

    # 2. Collect snaps for deferred_aux
    ee_d = EE(base_tmp / "d", monkeypatch)
    eng_d = ee_d.live("canary", durability_mode="deferred_aux")
    eng_d._pipeline = FakePipe(L2_HEAD)
    tr_d = _DurableTracker(monkeypatch, base_tmp / "d" / "state")
    run_one(eng_d, mk_order(1, at=eng_d.runner.clock.utc_epoch()))
    core_snaps_d = _extract_distinct_core_snaps(tr_d.snaps)
    ee_d.shutdown_all()

    assert len(core_snaps_s) >= 8 and len(core_snaps_d) >= 8
    assert len(core_snaps_s) == len(core_snaps_d)

    def _restart_and_fp(ee, tr, snap):
        tr.restore(snap)
        ee.node.auto_receipt = False  # restart without auto_receipt=True
        eng_rec = ee.engine("live", stage="canary", first_run=None)
        eng_rec._pipeline = FakePipe(L2_HEAD)
        startup_res = "ok"
        try:
            eng_rec.runner.startup()
        except Exception as exc:
            startup_res = f"{type(exc).__name__}: {str(exc)[:100]}"
        fp = _fingerprint_engine(eng_rec)
        fp["startup"] = startup_res
        ee.shutdown_all()
        return fp

    # 3. For each distinct core snap boundary, restore disk and restart WITHOUT auto_receipt
    for (lbl_s, snap_s), (lbl_d, snap_d) in zip(core_snaps_s, core_snaps_d):
        fp_s = _restart_and_fp(ee_s, tr_s, snap_s)
        fp_d = _restart_and_fp(ee_d, tr_d, snap_d)
        assert fp_s == fp_d, f"Recovery differs at {lbl_s}:\nstrict: {fp_s}\ndeferred: {fp_d}"


def test_crash_recovery_sensitive_to_core_fsync_loss(tmp_path, monkeypatch):
    """Anti-vacuity witness: verifies that simulating a lost core fsync changes recovered state or crashes."""
    base_tmp = tmp_path / "sens"
    base_tmp.mkdir(parents=True)

    ee = EE(base_tmp, monkeypatch)
    eng = ee.live("canary", durability_mode="deferred_aux")
    eng._pipeline = FakePipe(L2_HEAD)
    tr = _DurableTracker(monkeypatch, base_tmp / "state")
    ee.send.on_send = lambda raw: tr.mark("pre_send")
    run_one(eng, mk_order(1, at=eng.runner.clock.utc_epoch()))
    good_snap = tr.points["pre_send"]
    ee.shutdown_all()

    # Simulate M02 (governor_state tmp lost fsync -> replaced as empty file)
    bad_gov = {p: (b"" if os.path.basename(p) == "governor_state.json" else b) for p, b in good_snap.items()}
    tr.restore(bad_gov)
    eng_bad = ee.engine("live", stage="canary", first_run=None)
    with pytest.raises(Exception):
        eng_bad.runner.startup()
    ee.shutdown_all()

    # Simulate M03 (submitter_state tmp lost fsync -> replaced as empty file)
    bad_sub = {p: (b"" if os.path.basename(p) == "submitter_state.json" else b) for p, b in good_snap.items()}
    tr.restore(bad_sub)
    eng_bad2 = ee.engine("live", stage="canary", first_run=None)
    with pytest.raises(Exception):
        eng_bad2.runner.startup()
    ee.shutdown_all()


def test_exception_inside_process_order_still_flushes(ee, monkeypatch):
    """M05: process_order flushes inside finally; exceptions do not skip auxiliary flush."""
    eng = ee.live("canary", durability_mode="deferred_aux")
    eng._pipeline = FakePipe(L2_HEAD)
    r = eng.runner

    def boom(*a, **kw):
        raise RuntimeError("boom during submit")

    monkeypatch.setattr(r, "_submit", boom)
    with pytest.raises(RuntimeError):
        r.process_order(order_dict(mk_order(1, at=r.clock.utc_epoch())))

    assert r.durability.pending_count == 0


def test_coordinator_lock_protects_concurrent_defer(tmp_path, monkeypatch):
    """M06: coordinator lock prevents race conditions during flush."""
    c = d_mod.DurabilityCoordinator("deferred_aux")
    fa, fb = tmp_path / "a.jsonl", tmp_path / "b.jsonl"
    fda = os.open(str(fa), os.O_WRONLY | os.O_CREAT)
    fdb = os.open(str(fb), os.O_WRONLY | os.O_CREAT)
    try:
        c.defer_or_fsync(fda, fa)
        synced = []
        monkeypatch.setattr(os, "fsync", lambda f: synced.append(f))

        import threading

        late_thread: List[threading.Thread] = []

        class HookedSet(set):
            def clear(self_):
                t = threading.Thread(target=lambda: c.defer_or_fsync(fdb, fb))
                late_thread.append(t)
                t.start()
                t.join(0.3)
                super().clear()

        c._pending_paths = HookedSet(c._pending_paths)
        c.flush()
        if late_thread:
            late_thread[0].join(2.0)
        c.flush()
        assert len(synced) >= 2, f"concurrent defer lost under lock: {synced}"
    finally:
        os.close(fda)
        os.close(fdb)


def test_deferred_syncs_each_path_once_per_batch(tmp_path, monkeypatch):
    """M17: coordinator deduplicates pending paths in set rather than list."""
    c = d_mod.DurabilityCoordinator("deferred_aux")
    p = tmp_path / "test.jsonl"
    fd = os.open(str(p), os.O_WRONLY | os.O_CREAT)
    try:
        synced = []
        monkeypatch.setattr(os, "fsync", lambda f: synced.append(f))
        for _ in range(3):
            c.defer_or_fsync(fd, p)
        assert c.pending_count == 1
        n = c.flush()
        assert n == 1
        assert len(synced) == 1
    finally:
        os.close(fd)


def test_flush_errors_trigger_runner_stop_and_refusal(ee, monkeypatch):
    """F1: When aux fsync fails with OSError, durability counts flush_errors,
    triggers request_stop, and stops runner from sending subsequent orders."""
    import errno
    eng = ee.live("canary", durability_mode="deferred_aux")
    eng._pipeline = FakePipe(L2_HEAD)
    r = eng.runner

    real_fsync = os.fsync

    def failing_fsync(fd):
        raise OSError(errno.EIO, "disk I/O error on aux log")

    # Order 1 triggers aux fsync error during post-send flush
    monkeypatch.setattr(os, "fsync", failing_fsync)
    run_one(eng, mk_order(1, at=r.clock.utc_epoch()))

    assert r.durability.flush_errors >= 1
    assert r.stopped is True
    assert r.stop_reason == "durability_flush_error"
    assert r.durability.pending_count >= 1

    # Order 2 is refused because runner has stopped
    prev_sent = r.m.sent
    run_one(eng, mk_order(2, at=r.clock.utc_epoch()))
    assert r.m.sent == prev_sent


def test_flush_barrier_between_threads(tmp_path, monkeypatch):
    """F3: flush() acts as a barrier across threads."""
    import threading
    c = d_mod.DurabilityCoordinator("deferred_aux")
    f = tmp_path / "a.jsonl"
    fd = os.open(str(f), os.O_WRONLY | os.O_CREAT)
    try:
        c.defer_or_fsync(fd, f)
        gate, entered, done = threading.Event(), threading.Event(), []

        def slow(_fd):
            entered.set()
            gate.wait(0.5)
            done.append(True)

        monkeypatch.setattr(os, "fsync", slow)
        t = threading.Thread(target=c.flush)
        t.start()
        assert entered.wait(2.0)
        c.flush()
        assert bool(done) is True
        gate.set()
        t.join()
    finally:
        os.close(fd)


def test_append_whitelist_core_file_fsyncs_immediately(ee):
    """F7: _append immediately fsyncs non-auxiliary filenames."""
    eng = ee.live("canary", durability_mode="deferred_aux")
    r = eng.runner
    r.durability.flush()
    r._append(r.out_dir / "pretend_core_state.jsonl", {"core": "data"})
    assert r.durability.pending_count == 0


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


def test_aux_fsync_error_settles_in_flight_and_halts_with_fault(ee, monkeypatch):
    """N1 + N2 + N12 + N13 + N14 + N15: When aux log fsync fails during post-send flush, the already-sent order
    awaits receipt and settles fully (ledger settled, Governor settled, nonce validated),
    then halts with EXIT_FAULT, carrying flush_errors in summary and refusing new orders.
    N12: verifies order 2 is not evaluated, not reserved, and not sent when max_orders >= 2.
    N15: path-based EIO injection without depending on open() hook fd tracking."""
    import errno

    real_fsync = os.fsync

    def _fd_path(fd: int) -> str:
        try:
            return os.readlink(f"/proc/self/fd/{fd}")
        except OSError:
            pass
        try:
            import fcntl
            buf = fcntl.fcntl(fd, fcntl.F_GETPATH, b"\0" * 1024)
            return buf.split(b"\0", 1)[0].decode()
        except Exception:
            return ""

    inject = {"on": False}

    def failing_aux_fsync(fd):
        if inject["on"] and "governor_audit.jsonl" in _fd_path(fd):
            raise OSError(errno.EIO, "disk I/O error on aux log")
        return real_fsync(fd)

    monkeypatch.setattr(os, "fsync", failing_aux_fsync)

    eng = ee.live("window", max_orders=2, durability_mode="deferred_aux")
    eng._pipeline = FakePipe(L2_HEAD)
    r = eng.runner

    inject["on"] = True
    run_one(eng, mk_order(1, at=r.clock.utc_epoch()))

    assert r.m.sent == 1
    assert sum(r.m.settled.values()) == 1
    assert r.ledger.in_flight() == []
    assert r.submitter.in_flight is None
    assert r.unresolved == []
    assert len(r.governor.state.pending_orders) == 0
    assert r.stopped is True
    assert r.stop_reason == "durability_flush_error"
    assert r.exit_code == lr.EXIT_FAULT
    assert r.durability.flush_errors >= 1
    summ = r.summary()
    assert summ.get("durability", {}).get("flush_errors") == r.durability.flush_errors >= 1

    # N12: Order 2 must not be evaluated, reserved, or sent
    prev_processed = r.m.orders_processed
    prev_sent = r.m.sent
    prev_sends = len(ee.send.payloads)
    run_one(eng, mk_order(2, at=r.clock.utc_epoch()))
    assert r.m.orders_processed == prev_processed == 1, "Order 2 was evaluated / processed"
    assert len(r.governor.state.pending_orders) == 0, "Order 2 was reserved in governor"
    assert r.m.sent == prev_sent == 1 and len(ee.send.payloads) == prev_sends, "Order 2 was sent"


def test_aux_fsync_error_post_receipt_apply_takes_precedence_over_max_orders_reached(tmp_path, monkeypatch):
    """F01: When post-send flush fails and max_orders is reached on the same order,
    _apply_durability_error in _submit must run and take precedence over max_orders_reached."""
    import errno
    ee = EE(tmp_path / "ee_f01", monkeypatch)
    real_fsync = os.fsync

    def _fd_path(fd: int) -> str:
        try:
            return os.readlink(f"/proc/self/fd/{fd}")
        except OSError:
            pass
        try:
            import fcntl
            buf = fcntl.fcntl(fd, fcntl.F_GETPATH, b"\0" * 1024)
            return buf.split(b"\0", 1)[0].decode()
        except Exception:
            return ""

    inject = {"on": False}

    def failing_aux_fsync(fd):
        if inject["on"] and "governor_audit.jsonl" in _fd_path(fd):
            raise OSError(errno.EIO, "disk I/O error on aux log")
        return real_fsync(fd)

    monkeypatch.setattr(os, "fsync", failing_aux_fsync)
    eng = ee.live("canary", durability_mode="deferred_aux")
    eng._pipeline = FakePipe(L2_HEAD)
    r = eng.runner
    inject["on"] = True
    run_one(eng, mk_order(1, at=r.clock.utc_epoch()))
    assert r.m.sent == 1
    assert r.stopped is True
    assert r.stop_reason == "durability_flush_error", f"F01: stop_reason was masked by max_orders: {r.stop_reason}"
    assert r.exit_code == lr.EXIT_FAULT
    ee.shutdown_all()


def test_apply_durability_error_faults_when_error_is_set(tmp_path, monkeypatch):
    """F03: _apply_durability_error must fault with EXIT_FAULT even when not previously stopped."""
    ee = EE(tmp_path / "ee_f03", monkeypatch)
    eng = ee.live("canary", durability_mode="deferred_aux")
    r = eng.runner
    r._durability_error = True
    assert not r.stopped
    r._apply_durability_error()
    assert r.stopped is True
    assert r.stop_reason == "durability_flush_error"
    assert r.exit_code == lr.EXIT_FAULT
    ee.shutdown_all()


def test_rotated_and_recreated_file_is_detected_by_the_inode_check(tmp_path):
    """N04: file rotated and re-created mid-batch is caught by inode verification."""
    c = d_mod.DurabilityCoordinator("deferred_aux")
    f = tmp_path / "runner_orders.jsonl"
    fd = os.open(str(f), os.O_WRONLY | os.O_CREAT)
    c.defer_or_fsync(fd, f)
    os.rename(f, tmp_path / "runner_orders.jsonl.1")
    fd2 = os.open(str(f), os.O_WRONLY | os.O_CREAT)
    n = c.flush()
    os.close(fd)
    os.close(fd2)
    assert n == 0 and c.stats().get("flush_errors") == 1


def test_strict_mode_does_not_hold_lock_across_fsync(tmp_path, monkeypatch):
    """N06: In strict mode, fsync is performed outside any coordinator lock."""
    import threading
    c = d_mod.DurabilityCoordinator("strict")
    fa, fb = tmp_path / "a.jsonl", tmp_path / "b.jsonl"
    fda = os.open(str(fa), os.O_WRONLY | os.O_CREAT)
    fdb = os.open(str(fb), os.O_WRONLY | os.O_CREAT)
    try:
        gate, entered = threading.Event(), threading.Event()

        def slow_only_a(fd):
            if fd == fda:
                entered.set()
                gate.wait(3.0)

        monkeypatch.setattr(os, "fsync", slow_only_a)
        ta = threading.Thread(target=c.defer_or_fsync, args=(fda, fa))
        ta.start()
        assert entered.wait(2.0)
        tb = threading.Thread(target=c.defer_or_fsync, args=(fdb, fb))
        tb.start()
        tb.join(0.3)
        blocked_b = tb.is_alive()

        tf = threading.Thread(target=c.flush)
        tf.start()
        tf.join(0.3)
        blocked_flush = tf.is_alive()

        gate.set()
        ta.join()
        tb.join()
        tf.join()
        assert not blocked_b, "strict defer_or_fsync locked behind another fsync"
        assert not blocked_flush, "strict flush locked behind another fsync"
    finally:
        os.close(fda)
        os.close(fdb)


def test_no_flush_between_send_and_bind_tx(ee):
    """N07: No durability flush runs between send and ledger.bind_tx."""
    eng = ee.live("canary", durability_mode="deferred_aux")
    eng._pipeline = FakePipe(L2_HEAD)
    r = eng.runner
    batches_at_bind = None

    orig_bind = r.ledger.bind_tx

    def spy_bind(*a, **kw):
        nonlocal batches_at_bind
        batches_at_bind = r.durability.deferred_flush_batches
        return orig_bind(*a, **kw)

    r.ledger.bind_tx = spy_bind
    run_one(eng, mk_order(1, at=r.clock.utc_epoch()))
    assert batches_at_bind == 0, f"flush ran before ledger.bind_tx: {batches_at_bind}"


def test_engine_dispatch_internal_error_event_is_flushed(ee, monkeypatch):
    """N10: Engine._dispatch internal_error event is flushed."""
    eng = ee.live("canary", durability_mode="deferred_aux")
    eng._pipeline = FakePipe(L2_HEAD)
    r = eng.runner

    def boom_process(*a, **kw):
        raise RuntimeError("boom_dispatch")

    monkeypatch.setattr(r, "process_order", boom_process)
    eng._dispatch(order_dict(mk_order(1, at=r.clock.utc_epoch())))
    assert r.durability.pending_count == 0


def test_engine_periodic_summary_failure_event_is_flushed(tmp_path, monkeypatch):
    """N11: Engine._periodic_summary failure event is flushed."""
    ee = EE(tmp_path / "periodic", monkeypatch)
    eng = ee.live("canary", durability_mode="deferred_aux")
    r = eng.runner
    monkeypatch.setattr(r, "write_summary", lambda: (_ for _ in ()).throw(RuntimeError("summary_err")))
    eng._summary_mark = (-1e9, -1)
    eng._periodic_summary()
    assert r.durability.pending_count == 0
    ee.shutdown_all()


def test_engine_on_shutdown_begin_event_is_flushed(tmp_path, monkeypatch):
    """N09: Engine.on_shutdown_begin failure event is flushed."""
    ee = EE(tmp_path / "shutdown", monkeypatch)
    eng = ee.live("canary", durability_mode="deferred_aux")
    r = eng.runner
    monkeypatch.setattr(eng, "summary", lambda: (_ for _ in ()).throw(RuntimeError("summary_err2")))
    eng.on_shutdown_begin()
    assert r.durability.pending_count == 0
    ee.shutdown_all()


def test_missing_file_counted_in_flush_errors(tmp_path):
    """N12: Missing or renamed file during flush increments flush_errors and calls on_error."""
    c = d_mod.DurabilityCoordinator("deferred_aux")
    errors = []
    c.on_error = lambda reason, exc=None: errors.append(reason)
    f = tmp_path / "runner_events.jsonl"
    fd = os.open(str(f), os.O_WRONLY | os.O_CREAT)
    c.defer_or_fsync(fd, f)
    os.close(fd)
    os.unlink(f)
    n = c.flush()
    assert n == 0
    assert c.stats().get("flush_errors") == 1
    assert c.stats().get("flush_errors_by_category") == {"runner_events.jsonl": 1}
    assert errors == ["durability_flush_error"]


def test_defer_path_resolution_caching(tmp_path, monkeypatch):
    """N6: DurabilityCoordinator caches resolved paths to avoid repeated Path.resolve() overhead."""
    c = d_mod.DurabilityCoordinator("deferred_aux")
    f = tmp_path / "runner_orders.jsonl"
    fd = os.open(str(f), os.O_WRONLY | os.O_CREAT)
    try:
        c.defer_or_fsync(fd, f)
        assert f in c._resolved_cache
        resolves = 0
        orig_resolve = Path.resolve

        def spy_resolve(self_, *a, **kw):
            nonlocal resolves
            resolves += 1
            return orig_resolve(self_, *a, **kw)

        monkeypatch.setattr(Path, "resolve", spy_resolve)
        c.defer_or_fsync(fd, f)
        assert resolves == 0, f"Expected 0 calls to Path.resolve() on cached path, got {resolves}"
    finally:
        os.close(fd)


def test_aux_whitelist_constant_is_source_of_truth():
    """N5: AUX_FILENAMES constant is used across live_runner and governor."""
    assert "AUX_FILENAMES" in Path(lr.__file__).read_text()
    from tools.live import governor as gov_mod
    assert "AUX_FILENAMES" in Path(gov_mod.__file__).read_text()
    assert d_mod.AUX_FILENAMES == frozenset({
        "governor_audit.jsonl",
        "simulate.jsonl",
        "runner_orders.jsonl",
        "runner_events.jsonl",
    })


def test_nested_flush_on_the_same_thread_returns_at_once_and_does_not_deadlock(tmp_path, monkeypatch):
    """N3 (F05): nested flush on same thread returns 0 immediately without deadlocking."""
    c = d_mod.DurabilityCoordinator("deferred_aux")
    f = tmp_path / "runner_orders.jsonl"
    f.write_bytes(b"x\n")
    fd = os.open(str(f), os.O_WRONLY | os.O_APPEND)
    c.defer_or_fsync(fd, f)
    res: Dict[str, Any] = {}

    def fs(_fd):
        res["nested"] = c.flush()

    monkeypatch.setattr(os, "fsync", fs)
    t = threading.Thread(target=lambda: res.__setitem__("outer", c.flush()), daemon=True)
    t.start()
    t.join(2.0)
    os.close(fd)
    assert not t.is_alive(), "nested flush() self-deadlocked"
    assert res == {"nested": 0, "outer": 1}, res


def test_barrier_still_blocks_a_second_thread_and_a_failure_inside_flush_releases_everything(tmp_path, monkeypatch):
    """N3 (F14): barrier blocks concurrent flush thread, and exception releases lock/owner."""
    c = d_mod.DurabilityCoordinator("deferred_aux")
    f = tmp_path / "runner_orders.jsonl"
    f.write_bytes(b"x\n")
    fd = os.open(str(f), os.O_WRONLY | os.O_APPEND)
    c.defer_or_fsync(fd, f)
    gate, entered = threading.Event(), threading.Event()
    real = os.fsync

    def slow(x):
        entered.set()
        gate.wait(3.0)
        return real(x)

    monkeypatch.setattr(os, "fsync", slow)
    ta = threading.Thread(target=c.flush, daemon=True)
    ta.start()
    assert entered.wait(2.0)
    tb = threading.Thread(target=c.flush, daemon=True)
    tb.start()
    tb.join(0.3)
    blocked = tb.is_alive()
    gate.set()
    ta.join(3)
    tb.join(3)
    assert blocked, "second thread's flush() returned while the first was still fsyncing (barrier lost)"
    assert not ta.is_alive() and not tb.is_alive()

    # an exception that is NOT an OSError escapes flush(): the barrier must not stay locked / owned
    c.defer_or_fsync(fd, f)

    def boom(_x):
        raise RuntimeError("not an OSError")

    monkeypatch.setattr(os, "fsync", boom)
    with pytest.raises(RuntimeError):
        c.flush()
    monkeypatch.setattr(os, "fsync", real)
    assert c._flush_owner is None
    tc = threading.Thread(target=c.flush, daemon=True)
    tc.start()
    tc.join(2.0)
    os.close(fd)
    assert not tc.is_alive(), "flush barrier left locked after an exception"


def test_mid_batch_rotation_is_counted_once_calls_on_error_once_and_the_retry_syncs_the_new_inode_without_a_second_error(tmp_path, monkeypatch):
    """N4 (F06, F11, F13, F18): mid-batch rotation flagged once, stays pending, and retries clean."""
    c = d_mod.DurabilityCoordinator("deferred_aux")
    errs: List[str] = []
    c.on_error = lambda reason, exc=None: errs.append(reason)
    f = tmp_path / "runner_orders.jsonl"
    f.write_bytes(b"x\n")
    fd1 = os.open(str(f), os.O_WRONLY | os.O_APPEND)
    c.defer_or_fsync(fd1, f)
    os.rename(f, tmp_path / "runner_orders.jsonl.1")
    f.write_bytes(b"y\n")
    fd2 = os.open(str(f), os.O_WRONLY | os.O_APPEND)
    c.defer_or_fsync(fd2, f)
    synced: List[int] = []
    real = os.fsync
    monkeypatch.setattr(os, "fsync", lambda x: (synced.append(os.fstat(x).st_ino), real(x))[1])
    n1 = c.flush()
    assert c.stats().get("flush_errors") == 1 and errs == ["durability_flush_error"], (c.stats(), errs)
    assert c.pending_count == 1, "the path must stay pending after a rotation error"
    n2 = c.flush()
    os.close(fd1)
    os.close(fd2)
    assert c.stats().get("flush_errors") == 1 and errs == ["durability_flush_error"], "the retry must not raise the error a second time"
    assert n2 == 1 and synced and synced[-1] == os.stat(f).st_ino and c.pending_count == 0, (n1, n2, synced)


def test_rotation_between_two_batches_is_not_an_error(tmp_path):
    """N4 (F12): benign rotation between two distinct batches is not an error."""
    c = d_mod.DurabilityCoordinator("deferred_aux")
    f = tmp_path / "runner_orders.jsonl"
    f.write_bytes(b"x\n")
    fd1 = os.open(str(f), os.O_WRONLY | os.O_APPEND)
    c.defer_or_fsync(fd1, f)
    assert c.flush() == 1
    os.rename(f, tmp_path / "runner_orders.jsonl.1")
    f.write_bytes(b"y\n")
    fd2 = os.open(str(f), os.O_WRONLY | os.O_APPEND)
    c.defer_or_fsync(fd2, f)
    assert c.flush() == 1
    os.close(fd1)
    os.close(fd2)
    assert c.stats().get("flush_errors", 0) == 0


def test_two_rotations_in_one_batch_are_detected(tmp_path):
    """N4: two consecutive rotations within the same batch are detected."""
    c = d_mod.DurabilityCoordinator("deferred_aux")
    f = tmp_path / "runner_orders.jsonl"
    fds = []
    for i in range(3):
        f.write_bytes(b"x\n")
        fds.append(os.open(str(f), os.O_WRONLY | os.O_APPEND))
        c.defer_or_fsync(fds[-1], f)
        if i < 2:
            os.rename(f, tmp_path / f"runner_orders.jsonl.{i}")
    c.flush()
    for x in fds:
        os.close(x)
    assert c.stats().get("flush_errors", 0) >= 1


def test_same_inode_many_deferred_appends_in_one_batch_is_not_a_rotation(tmp_path):
    """N4: multiple appends to the same file in one batch without rotation."""
    c = d_mod.DurabilityCoordinator("deferred_aux")
    f = tmp_path / "runner_orders.jsonl"
    f.write_bytes(b"")
    for _ in range(5):
        fd = os.open(str(f), os.O_WRONLY | os.O_APPEND)
        os.write(fd, b"x\n")
        c.defer_or_fsync(fd, f)
        os.close(fd)
    assert c.flush() == 1 and c.stats().get("flush_errors", 0) == 0


def test_governor_audit_non_whitelisted_name_is_fsynced_immediately_and_whitelisted_is_deferred(tmp_path, monkeypatch):
    """N5 (F08): governor audit log with non-whitelisted name fsyncs immediately, whitelisted name defers."""
    from tools.live.governor import Governor, GovernorConfig
    calls: List[int] = []
    real = os.fsync
    monkeypatch.setattr(os, "fsync", lambda x: (calls.append(x), real(x))[1])
    for name, deferred in (("custom_audit.jsonl", False), ("governor_audit.jsonl", True)):
        gov = Governor(GovernorConfig(audit_log_path=tmp_path / name))
        dur = d_mod.DurabilityCoordinator("deferred_aux")
        gov.durability = dur
        calls.clear()
        gov._append_audit_log({"event": "probe"})
        assert (dur.pending_count == 1 and not calls) if deferred else (dur.pending_count == 0 and len(calls) == 1), (name, dur.pending_count, calls)


def test_durability_error_flag_starts_false_and_clean_run_does_not_fault(ee):
    """N1 (F17): verifies _durability_error initial state is False and clean run does not fault."""
    eng = ee.live("canary", durability_mode="deferred_aux")
    eng._pipeline = FakePipe(L2_HEAD)
    r = eng.runner
    assert getattr(r, "_durability_error", None) is False
    run_one(eng, mk_order(1, at=r.clock.utc_epoch()))
    assert r.exit_code == 0
    assert getattr(r, "_durability_error", None) is False
