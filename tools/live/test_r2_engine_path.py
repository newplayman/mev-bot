"""R2 witness & regression: late-log invalidation through the REAL Engine._dispatch path (production wiring).

Validates:
- No crash out of _dispatch or in _executor_loop
- Outcome dropped_late_log recorded in journal
- Ledger and Governor reservations cleanly released
- Submitter in_flight cleared and nonce not consumed
- Engine is the sole owner of the pre_send_hook
"""
import threading
import pytest
from tools.live.test_engine import EE, mk_order, order_dict, timing, journal, oid_of
import tools.live.live_runner as lr
from tools.live.late_log_hook import LateLogInvalidation

V3 = "0x" + "33" * 20


def _setup_live(tmp_path, monkeypatch):
    ee = EE(tmp_path, monkeypatch)
    eng = ee.live(stage="window", late_log_invalidation="on")
    return ee, eng


def _setup_refuse(tmp_path, monkeypatch):
    ee = EE(tmp_path, monkeypatch)
    eng = ee.engine("refuse", late_log_invalidation="on")
    eng.runner.startup()
    return ee, eng


def test_engine_send_raw_time_invalidation_is_journaled_not_crash(tmp_path, monkeypatch):
    ee, eng = _setup_live(tmp_path, monkeypatch)
    try:
        r = eng.runner
        sub = r.submitter._sub
        assert sub.pre_send_hook is not None, "pre_send_hook must be installed by Engine"

        initial_nonce = ee.node.nonce
        o = mk_order(1)
        oid = oid_of(o)
        qb = o.quote_block_number_used or o.detected_at_block
        eng.late_log_tracker.register_order(oid, qb, o.signal_log_index or 68, {V3})

        orig = sub.on_before_send_raw
        def inject(order_id, signed):
            eng.late_log_tracker.on_log(V3, qb, 0)
            if orig:
                orig(order_id, signed)
        sub.on_before_send_raw = inject

        d = order_dict(o)
        d["_engine_timing"] = timing()

        try:
            eng._dispatch(d)
            raised = None
        except BaseException as e:  # noqa: BLE001
            raised = type(e)

        rows = journal(eng)
        assert raised is None, f"LateLogInvalidation escaped Engine._dispatch as {raised}"
        assert any(row.get("outcome") == "dropped_late_log" for row in rows)
        assert not r.stopped, f"runner unexpectedly stopped: {r.stop_reason}"

        # Assert ledger & Governor reservations released, and nonce not consumed
        assert r.governor.state.pending_orders == {}, f"Governor reservation leaked: {r.governor.state.pending_orders}"
        assert r.ledger.in_flight() == [], f"Ledger in_flight leaked: {r.ledger.in_flight()}"
        assert sub.in_flight is None, f"Submitter in_flight leaked: {sub.in_flight}"
        assert r.m.sent == 0, f"sent count incremented: {r.m.sent}"
        assert len(ee.send.payloads) == 0, f"payload was broadcast: {ee.send.payloads}"
        assert ee.node.nonce == initial_nonce, f"nonce was consumed: {ee.node.nonce} vs {initial_nonce}"

        # Next valid order succeeds and uses the exact same nonce
        sub.on_before_send_raw = None
        o2 = mk_order(2)
        d2 = order_dict(o2)
        d2["_engine_timing"] = timing()
        eng._dispatch(d2)
        assert r.m.sent == 1
        assert len(ee.send.payloads) == 1
        assert ee.node.nonce == initial_nonce + 1
    finally:
        ee.shutdown_all()


def test_engine_executor_thread_survives(tmp_path, monkeypatch):
    ee, eng = _setup_live(tmp_path, monkeypatch)
    try:
        r = eng.runner
        sub = r.submitter._sub
        initial_nonce = ee.node.nonce
        o = mk_order(1)
        oid = oid_of(o)
        qb = o.quote_block_number_used or o.detected_at_block
        eng.late_log_tracker.register_order(oid, qb, o.signal_log_index or 68, {V3})

        orig = sub.on_before_send_raw
        def inject(order_id, signed):
            eng.late_log_tracker.on_log(V3, qb, 0)
            if orig:
                orig(order_id, signed)
        sub.on_before_send_raw = inject

        d = order_dict(o)
        d["_engine_timing"] = timing()
        eng._accepting = True
        threading.Timer(1.0, eng._stop.set).start()
        eng.mailbox.put(d)
        eng._executor_loop()

        assert eng.executor_crash is None, f"executor crashed: {eng.executor_crash}"
        assert not r.stopped, f"runner unexpectedly stopped: {r.stop_reason}"
        assert r.governor.state.pending_orders == {}
        assert r.ledger.in_flight() == []
        assert sub.in_flight is None
        assert ee.node.nonce == initial_nonce
    finally:
        ee.shutdown_all()
