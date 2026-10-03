"""R20-SEND-FIX: Comprehensive tests for send channel keepalive and uncertain receipt check.

Covers:
- Default off behavior identical to baseline (3160bf9)
- (a) Send keepalive: idle reconnect, heartbeat ping, mutex, send prioritization,
      failure handling, max-per-hour cap, close shutdown, last_success time check.
- (b) Uncertain receipt check on transport_error: recovery to SENT, journal marking,
      ledger bind & settlement, Governor settlement, nonce bump, not found halt,
      mismatch halt, non-transport_error exclusion, zero disabled, no rebroadcast.
- Engine CLI parameter passthrough and summary.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

from tools.live import live_runner as lr, live_submit_adapter as adapter, live_submitter as ls
from tools.live._live_run_test_support import (  # noqa: F401
    Env, FakeNode, FakeSend, L2_HEAD, NOW, make_order,
)
from tools.live._live_test_support import (  # noqa: F401
    calldata, make_signer, sim_time,
)


def read_jsonl(p: Path) -> List[Dict[str, Any]]:
    return [json.loads(line) for line in Path(p).read_text(encoding="utf-8").splitlines() if line.strip()]


@pytest.fixture
def env(tmp_path, monkeypatch):
    return Env(tmp_path, mp=monkeypatch)


def _live_runner(env_obj, node=None, send=None, **over):
    node = node or FakeNode(estimate=600_000)
    node.auto_receipt = True
    send = send or FakeSend(node)
    kw = {"max_rpc_calls": 500}
    kw.update(over)
    r = env_obj.runner("live", node, send=send, **kw)
    return r, node, send


# ---------------------------------------------------------------------------
# Baseline compatibility: default off
# ---------------------------------------------------------------------------
def test_default_off_behavior_identical_to_baseline(env):
    """When keepalive and uncertain receipt check are default off, behavior is identical to 3160bf9."""
    node = FakeNode(estimate=600_000)
    node.auto_receipt = True
    send = FakeSend(node)
    r, node, send = _live_runner(env, node, send)
    r.startup()

    oid = "test-order-baseline"
    order = make_order(run_id=oid)
    r.process_order(order)

    assert r.m.sent == 1
    assert r.m.settled["success"] == 1

    # Journal verification
    journal = read_jsonl(r._journal_path)
    sent_entries = [j for j in journal if j.get("outcome") == "sent"]
    assert len(sent_entries) == 1
    assert "send_outcome_recovered_from_receipt" not in sent_entries[0]

    # Summary verification
    s = r.summary()
    assert s["send_keepalive_pings"] == 0
    assert s["send_keepalive_failures"] == 0
    assert s["send_reconnects_idle"] == 0
    assert s["send_uncertain_recovered"] == 0
    assert s["send_uncertain_unrecovered"] == 0
    assert r.submitter._sub._keepalive_thread is None


def test_default_off_transport_error_halts_without_receipt_check(env):
    """When send_uncertain_receipt_check_s=0 (default), transport_error immediately halts."""
    node = FakeNode(estimate=600_000)
    node.receipt_from = env.signer_address
    # Pre-populate receipt so if it were checked, it would find it
    send = FakeSend(node)
    send.transport_error = "ConnectTimeout"

    r, node, send = _live_runner(env, node, send)
    r.startup()

    order = make_order(run_id="test-halt-baseline")
    r.process_order(order)

    assert r.m.sent == 0
    assert r.submitter.halted == "transport_error"
    assert r.submitter.in_flight is not None
    s = r.summary()
    assert s["send_uncertain_recovered"] == 0
    assert s["send_uncertain_unrecovered"] == 0  # not entered check at all


# ---------------------------------------------------------------------------
# (a) Send keepalive
# ---------------------------------------------------------------------------
def test_send_keepalive_off_does_not_start_thread_or_reconnect(env):
    """Off mode never starts keepalive thread and never reconnects on idle (Kills S07)."""
    node = FakeNode(estimate=600_000)
    node.auto_receipt = True
    send = FakeSend(node)

    r, node, send = _live_runner(env, node, send, stage="window", max_orders=5, send_keepalive="off", send_idle_reconnect_s=20.0)
    r.startup()

    sub = r.submitter._sub
    assert sub._keepalive_thread is None

    # First send
    r.process_order(make_order(now=env.clock.utc_epoch(), run_id="k-off-1"))
    assert send.session_count == 1

    # Advance time well past 20s
    env.clock.advance(100.0)
    r.process_order(make_order(now=env.clock.utc_epoch(), run_id="k-off-2"))
    # In off mode, session is not reconnected
    assert send.session_count == 1
    assert sub.send_reconnects_idle == 0


def test_send_keepalive_idle_reconnect_on_threshold(env):
    """On mode triggers reconnect before send if idle time > threshold."""
    node = FakeNode(estimate=600_000)
    node.auto_receipt = True
    send = FakeSend(node)

    r, node, send = _live_runner(env, node, send, stage="window", max_orders=5, send_keepalive="on", send_idle_reconnect_s=20.0)
    r.startup()
    sub = r.submitter._sub

    # First send (session 1)
    r.process_order(make_order(now=env.clock.utc_epoch(), run_id="k-on-1"))
    assert send.session_count == 1
    assert sub.send_reconnects_idle == 0

    # Advance 10s (under 20s threshold) -> no reconnect
    env.clock.advance(10.0)
    r.process_order(make_order(now=env.clock.utc_epoch(), run_id="k-on-2"))
    assert send.session_count == 1
    assert sub.send_reconnects_idle == 0

    # Advance 25s (over 20s threshold) -> reconnects before send
    env.clock.advance(25.0)
    r.process_order(make_order(now=env.clock.utc_epoch(), run_id="k-on-3"))
    assert send.session_count == 2
    assert sub.send_reconnects_idle == 1


def test_send_keepalive_heartbeat_ping_updates_last_success(env):
    """Heartbeat ping sends eth_chainId and updates _send_last_success_mono."""
    node = FakeNode(estimate=600_000)
    node.auto_receipt = True
    send = FakeSend(node)

    r, node, send = _live_runner(env, node, send, send_keepalive="on", send_keepalive_interval_s=15.0)
    r.startup()
    sub = r.submitter._sub

    # Trigger ping directly
    env.clock.advance(10.0)
    sub._keepalive_ping()

    assert sub.send_keepalive_pings == 1
    assert sub.send_keepalive_failures == 0
    assert sub._send_last_success_mono == env.clock.monotonic()

    # Verify eth_chainId payload was sent
    chain_id_calls = [p for p in send.payloads if p.get("method") == "eth_chainId"]
    assert len(chain_id_calls) == 1


def test_send_keepalive_mutex_send_priority_and_no_concurrency(env):
    """Send holds mutex; keepalive non-blocking acquire skips during send (Kills S05)."""
    node = FakeNode(estimate=600_000)
    node.auto_receipt = True

    concurrency_detected = []
    active_calls = 0
    lock = threading.Lock()

    class ConcurrencyCheckSend(FakeSend):
        def post(self, payload):
            nonlocal active_calls
            with lock:
                active_calls += 1
                if active_calls > 1:
                    concurrency_detected.append(True)
            try:
                time.sleep(0.01)
                return super().post(payload)
            finally:
                with lock:
                    active_calls -= 1

    send = ConcurrencyCheckSend(node)
    r, node, send = _live_runner(env, node, send, send_keepalive="on")
    r.startup()
    sub = r.submitter._sub

    # When send is running (lock held), keepalive must skip
    with sub._send_transport_mutex:
        pings_before = sub.send_keepalive_pings
        sub._keepalive_ping()
        # Skipped because mutex was held by send
        assert sub.send_keepalive_pings == pings_before

    assert len(concurrency_detected) == 0


def test_send_keepalive_failure_forces_reconnect_and_no_halt(env):
    """Keepalive transport failure increments failure count, forces next send reconnect, but never halts (Kills S06)."""
    node = FakeNode(estimate=600_000)
    node.auto_receipt = True
    send = FakeSend(node)

    r, node, send = _live_runner(env, node, send, stage="window", max_orders=5, send_keepalive="on", send_idle_reconnect_s=50.0)
    r.startup()
    sub = r.submitter._sub

    # Normal first send
    r.process_order(make_order(now=env.clock.utc_epoch(), run_id="k-fail-1"))
    assert send.session_count == 1

    # Simulate transport failure during keepalive ping
    send.transport_error = "BrokenPipe"
    sub._keepalive_ping()
    send.transport_error = None  # restore

    assert sub.send_keepalive_failures == 1
    assert sub.halted is None  # NEVER halts
    assert sub._send_needs_reconnect is True

    # Advance only 2s (< 50s idle threshold)
    env.clock.advance(2.0)
    r.process_order(make_order(now=env.clock.utc_epoch(), run_id="k-fail-2"))

    # Reconnected because keepalive failed
    assert send.session_count == 2
    assert sub._send_needs_reconnect is False
    assert sub.halted is None


def test_send_keepalive_max_per_hour_cap(env):
    """Keepalive pings are capped at send_keepalive_max_per_hour per rolling hour."""
    node = FakeNode(estimate=600_000)
    node.auto_receipt = True
    send = FakeSend(node)

    max_pings = 5
    r, node, send = _live_runner(env, node, send, send_keepalive="on", send_keepalive_max_per_hour=max_pings)
    r.startup()
    sub = r.submitter._sub

    for _ in range(max_pings + 3):
        sub._keepalive_ping()

    assert sub.send_keepalive_pings == max_pings


def test_send_keepalive_thread_exits_on_close(env):
    """Keepalive thread stops when submitter is closed."""
    node = FakeNode(estimate=600_000)
    node.auto_receipt = True
    send = FakeSend(node)

    r, node, send = _live_runner(env, node, send, send_keepalive="on", send_keepalive_interval_s=0.01)
    r.startup()
    sub = r.submitter._sub

    th = sub._keepalive_thread
    assert th is not None and th.is_alive()

    r.finish()
    assert not th.is_alive()


def test_send_keepalive_idle_check_uses_last_success_not_last_send(env):
    """Idle check must use last successful response time, not last send time (Kills S08)."""
    node = FakeNode(estimate=600_000)
    node.auto_receipt = True
    send = FakeSend(node)

    r, node, send = _live_runner(env, node, send, stage="window", max_orders=5, send_keepalive="on", send_idle_reconnect_s=20.0)
    r.startup()
    sub = r.submitter._sub

    # t=0: success (sets _send_last_success_mono and _send_last_send_mono to 1000.0)
    r.process_order(make_order(now=env.clock.utc_epoch(), run_id="s08-1"))
    assert send.session_count == 1
    assert sub._send_last_success_mono == 1000.0

    # Advance 10s: simulate a send attempt at t=1010.0 that did not update last_success
    env.clock.advance(10.0)
    sub._send_last_send_mono = env.clock.monotonic()  # 1010.0
    sub._send_needs_reconnect = False

    # Advance 15s to t=1025.0:
    # (now - _send_last_success_mono) = 25.0 > 20.0 (idle threshold exceeded -> reconnects)
    # BUT (now - _send_last_send_mono) = 15.0 < 20.0 (not exceeded)
    # If S08 uses _send_last_send_mono, it will NOT reconnect!
    env.clock.advance(15.0)
    reconnects_before = sub.send_reconnects_idle

    r.process_order(make_order(now=env.clock.utc_epoch(), run_id="s08-2"))
    assert sub.send_reconnects_idle == reconnects_before + 1
    assert send.session_count == 2


# ---------------------------------------------------------------------------
# (b) Uncertain receipt check on transport_error
# ---------------------------------------------------------------------------
def test_uncertain_receipt_found_recovers_to_sent_and_settles(env):
    """Receipt found on transport_error recovers to SENT, settles, updates journal and Governor (Kills S01)."""
    node = FakeNode(estimate=600_000)
    node.receipt_from = env.signer_address
    node.auto_receipt = True

    # Send raises transport_error on the 1st send
    send = FakeSend(node)
    send.transport_error = "ConnectTimeout"

    r, node, send = _live_runner(env, node, send, send_uncertain_receipt_check_s=10.0)
    r.startup()
    sub = r.submitter._sub

    oid = "test-order-recover"
    order = make_order(run_id=oid)
    r.process_order(order)

    # Must NOT halt!
    assert sub.halted is None
    assert r.m.sent == 1
    assert sub.send_uncertain_recovered == 1
    assert sub.send_uncertain_unrecovered == 0

    # Receipt was polled and settled
    assert r.m.settled["success"] == 1

    # Journal marked with send_outcome_recovered_from_receipt
    journal = read_jsonl(r._journal_path)
    sent_entry = [j for j in journal if j.get("outcome") == "sent"][0]
    assert sent_entry.get("send_outcome_recovered_from_receipt") is True

    # Ledger bound and settled
    entry = r.ledger.get(sent_entry["order_id"])
    assert entry is not None and entry["state"] == "settled"

    # Nonce incremented
    assert r._nonce == 6


def test_uncertain_receipt_not_found_halts_and_keeps_in_flight(env):
    """Receipt not found on transport_error halts as transport_error and keeps in_flight (Kills S02, S10)."""
    node = FakeNode(estimate=600_000)
    node.auto_receipt = False  # receipts will return None

    send = FakeSend(node)
    send.transport_error = "ConnectTimeout"

    r, node, send = _live_runner(env, node, send, send_uncertain_receipt_check_s=1.0)
    r.startup()
    sub = r.submitter._sub

    oid = "test-order-not-found"
    order = make_order(run_id=oid)
    r.process_order(order)

    assert r.m.sent == 0
    assert sub.halted == "transport_error"
    assert sub.in_flight is not None
    assert oid in sub.in_flight["order_id"]
    assert sub.send_uncertain_recovered == 0
    assert sub.send_uncertain_unrecovered == 1


def test_uncertain_receipt_hash_or_from_mismatch_halts(env):
    """Receipt with mismatched from or hash is treated as not found and halts (Kills S03)."""
    node = FakeNode(estimate=600_000)
    # Set receipt_from to an attacker address
    node.receipt_from = "0x0000000000000000000000000000000000009999"
    node.auto_receipt = True

    send = FakeSend(node)
    send.transport_error = "ConnectTimeout"

    r, node, send = _live_runner(env, node, send, send_uncertain_receipt_check_s=2.0)
    r.startup()
    sub = r.submitter._sub

    order = make_order(run_id="test-mismatch")
    r.process_order(order)

    assert r.m.sent == 0
    assert sub.halted == "transport_error"
    assert sub.in_flight is not None
    assert sub.send_uncertain_unrecovered == 1
    assert sub.send_uncertain_recovered == 0


def test_send_rejected_does_not_check_receipt(env):
    """Non-transport_error like send_rejected does not check receipt (Kills S04)."""
    node = FakeNode(estimate=600_000)
    node.receipt_from = env.signer_address
    node.auto_receipt = True

    send = FakeSend(node)
    # JSON-RPC rejection from sequencer
    send.error = {"code": -32000, "message": "gas price too low"}

    r, node, send = _live_runner(env, node, send, send_uncertain_receipt_check_s=10.0)
    r.startup()
    sub = r.submitter._sub

    order = make_order(run_id="test-rejected")
    r.process_order(order)

    assert r.m.sent == 0
    assert sub.halted == "send_rejected"
    assert sub.send_uncertain_recovered == 0
    assert sub.send_uncertain_unrecovered == 0


def test_uncertain_check_never_rebroadcasts(env):
    """Receipt check during transport error must never rebroadcast / send again (Kills S09)."""
    node = FakeNode(estimate=600_000)
    node.receipt_from = env.signer_address
    node.auto_receipt = True

    send = FakeSend(node)
    send.transport_error = "ConnectTimeout"

    r, node, send = _live_runner(env, node, send, send_uncertain_receipt_check_s=5.0)
    r.startup()

    r.process_order(make_order(run_id="test-no-rebroadcast"))
    # Send payload count must be exactly 1 (the initial send attempt)
    assert len(send.payloads) == 1


# ---------------------------------------------------------------------------
# Engine CLI and summary passthrough
# ---------------------------------------------------------------------------
def test_engine_summary_records_keepalive_and_uncertain_settings(tmp_path, monkeypatch):
    """Engine summary includes send_keepalive and send_uncertain_receipt_check_s settings."""
    from tools.live.test_engine import EE

    ee = EE(tmp_path, monkeypatch)
    eng = ee.engine(
        "refuse",
        send_keepalive="on",
        send_idle_reconnect_s=30.0,
        send_keepalive_interval_s=10.0,
        send_keepalive_max_per_hour=200,
        send_uncertain_receipt_check_s=12.0,
    )
    rc = eng.runner.cfg
    assert rc.send_keepalive == "on"
    assert rc.send_idle_reconnect_s == 30.0
    assert rc.send_keepalive_interval_s == 10.0
    assert rc.send_keepalive_max_per_hour == 200
    assert rc.send_uncertain_receipt_check_s == 12.0

    s = eng.summary()
    assert s["engine"]["send_keepalive"] == "on"
    assert s["engine"]["send_uncertain_receipt_check_s"] == 12.0
    eng.runner.finish()


def test_engine_cli_args_parsing(tmp_path, monkeypatch):
    """Engine CLI parser accepts and correctly configures send-fix options."""
    from tools.live.test_engine import EE
    ee = EE(tmp_path, monkeypatch)
    args = ee.parse(
        "refuse",
        send_keepalive="on",
        send_idle_reconnect_s=25.0,
        send_keepalive_interval_s=12.0,
        send_keepalive_max_per_hour=150,
        send_uncertain_receipt_check_s=8.0,
    )
    cfg = lr.config_from_args(args)
    assert cfg.send_keepalive == "on"
    assert cfg.send_idle_reconnect_s == 25.0
    assert cfg.send_keepalive_interval_s == 12.0
    assert cfg.send_keepalive_max_per_hour == 150
    assert cfg.send_uncertain_receipt_check_s == 8.0


def test_live_runner_standalone_cli_args_parsing():
    """Standalone live_runner CLI parser accepts and correctly configures send-fix options."""
    parser = lr.build_arg_parser()
    args = parser.parse_args([
        "--session-dir", "/tmp/session",
        "--out-dir", "/tmp",
        "--tax-cache", "/tmp/tax.json",
        "--send-keepalive", "on",
        "--send-idle-reconnect-s", "35.0",
        "--send-keepalive-interval-s", "18.0",
        "--send-keepalive-max-per-hour", "250",
        "--send-uncertain-receipt-check-s", "14.0",
    ])
    cfg = lr.config_from_args(args)
    assert cfg.send_keepalive == "on"
    assert cfg.send_idle_reconnect_s == 35.0
    assert cfg.send_keepalive_interval_s == 18.0
    assert cfg.send_keepalive_max_per_hour == 250
    assert cfg.send_uncertain_receipt_check_s == 14.0

