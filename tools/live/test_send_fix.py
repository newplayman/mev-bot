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

import ast
import json
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

import requests

from tools.live import live_runner as lr, live_submit_adapter as adapter, live_submitter as ls
from tools.live.live_submitter import TransportResult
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
    if node is None:
        node = FakeNode(estimate=600_000)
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

    # Summary verification: new keys MUST NOT be present when feature is default off
    s = r.summary()
    for k in (
        "send_keepalive_pings",
        "send_keepalive_failures",
        "send_reconnects_idle",
        "send_uncertain_recovered",
        "send_uncertain_unrecovered",
    ):
        assert k not in s
    assert r.submitter._sub._keepalive_thread is None


def test_default_off_transport_error_halts_without_receipt_check(env):
    """When send_uncertain_receipt_check_s=0 (default), transport_error immediately halts (Kills M22)."""
    node = FakeNode(estimate=600_000)
    node.receipt_from = env.signer_address
    node.auto_receipt = True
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
    assert "send_uncertain_recovered" not in s
    assert "send_uncertain_unrecovered" not in s
    receipt_polls = [m for m in node.methods() if m == "eth_getTransactionReceipt"]
    assert len(receipt_polls) == 0, f"Receipt was checked when feature was off: {receipt_polls}"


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
    assert any(oid in k for k in r.governor.state.pending_orders)
    assert r.governor.state.daily_gas_wei_reserved > 0
    assert len(send.payloads) == 1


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


# ---------------------------------------------------------------------------
# Transplanted & comprehensive tests killing review mutants
# ---------------------------------------------------------------------------
def test_uncertain_receipt_hash_alone_mismatch_halts(env):
    """receipt.from == signer but receipt.transactionHash != signed hash -> NOT recovered (Kills M01)."""
    node = FakeNode(estimate=600_000)
    node.receipt_from = env.signer_address
    node.auto_receipt = True
    orig_post = node.post

    def tampered_post(payload):
        res = orig_post(payload)
        if payload.get("method") == "eth_getTransactionReceipt":
            if res.body and isinstance(res.body.get("result"), dict):
                res.body["result"]["transactionHash"] = "0x" + "ab" * 32
        return res

    node.post = tampered_post

    send = FakeSend(node)
    send.transport_error = "ConnectTimeout"

    r, node, send = _live_runner(env, node, send, send_uncertain_receipt_check_s=2.0)
    r.startup()
    sub = r.submitter._sub

    order = make_order(run_id="test-hash-mismatch-alone")
    r.process_order(order)

    assert r.m.sent == 0
    assert sub.halted == "transport_error"
    assert sub.in_flight is not None
    assert sub.send_uncertain_unrecovered == 1
    assert sub.send_uncertain_recovered == 0
    assert len(send.payloads) == 1


def test_uncertain_receipt_from_none_is_not_recovered(env):
    """receipt with from=None is not recovered and halts (Kills M03)."""
    node = FakeNode(estimate=600_000)
    node.receipt_from = env.signer_address
    node.auto_receipt = True
    orig_post = node.post

    def tampered_post(payload):
        res = orig_post(payload)
        if payload.get("method") == "eth_getTransactionReceipt":
            if res.body and isinstance(res.body.get("result"), dict):
                res.body["result"]["from"] = None
        return res

    node.post = tampered_post

    send = FakeSend(node)
    send.transport_error = "ConnectTimeout"

    r, node, send = _live_runner(env, node, send, send_uncertain_receipt_check_s=2.0)
    r.startup()
    sub = r.submitter._sub

    order = make_order(run_id="test-from-none")
    r.process_order(order)

    assert r.m.sent == 0
    assert sub.halted == "transport_error"
    assert sub.send_uncertain_unrecovered == 1
    assert sub.send_uncertain_recovered == 0


@pytest.mark.parametrize("error_kind", ["raise", "error_result", "non_dict"])
def test_uncertain_receipt_read_errors_during_poll_halts(env, error_kind):
    """Read errors during uncertain receipt poll count as not found and halt (Kills M05)."""
    node = FakeNode(estimate=600_000)
    node.receipt_from = env.signer_address
    node._orig_post = node.post

    def err_post(payload):
        if payload.get("method") == "eth_getTransactionReceipt":
            if error_kind == "raise":
                raise RuntimeError("reader network failed")
            elif error_kind == "error_result":
                return {"jsonrpc": "2.0", "id": payload["id"], "error": {"code": -32000, "message": "server error"}}
            else:
                return {"jsonrpc": "2.0", "id": payload["id"], "result": "0x123"}
        return node._orig_post(payload)

    node.post = err_post

    send = FakeSend(node)
    send.transport_error = "ConnectTimeout"

    r, node, send = _live_runner(env, node, send, send_uncertain_receipt_check_s=1.0)
    r.startup()
    sub = r.submitter._sub

    order = make_order(run_id=f"test-err-{error_kind}")
    r.process_order(order)

    assert r.m.sent == 0
    assert sub.halted == "transport_error"
    assert sub.in_flight is not None
    assert sub.send_uncertain_unrecovered == 1
    assert sub.send_uncertain_recovered == 0


def test_recovered_send_persists_state_and_records_sent(env):
    """Recovered path writes state to disk and appends to sent[] (Kills M07, M08)."""
    node = FakeNode(estimate=600_000)
    node.receipt_from = env.signer_address
    node.auto_receipt = True

    send = FakeSend(node)
    send.transport_error = "ReadTimeout"

    r, node, send = _live_runner(env, node, send, send_uncertain_receipt_check_s=3.0)
    r.startup()
    sub = r.submitter._sub

    oid = "test-persist-sent"
    r.process_order(make_order(run_id=oid))

    assert r.m.sent == 1
    assert sub.send_uncertain_recovered == 1
    assert any(oid in s.get("order_id", "") for s in sub.sent)
    st_path = Path(sub._state_path)
    assert st_path.exists()
    st = json.loads(st_path.read_text())
    assert any(oid in s.get("order_id", "") for s in st.get("sent", []))
    assert st.get("halted") is None


@pytest.mark.parametrize("reason,error_resp", [
    ("nonce_conflict", {"code": -32000, "message": "nonce too low"}),
    ("compliance_reject", {"code": -32000, "message": "address denied"}),
    ("hash_mismatch", "bad_hash"),
    ("unexpected_response", {}),
])
def test_non_transport_failures_never_enter_receipt_check(env, reason, error_resp):
    """Non-transport_error outcomes never check receipt (Kills M09, M10)."""
    node = FakeNode(estimate=600_000)
    node.receipt_from = env.signer_address
    node.auto_receipt = True

    send = FakeSend(node)
    if reason == "hash_mismatch":
        send.reply_hash = "0x" + "ab" * 32
    elif reason == "unexpected_response":
        def bad_reply(payload):
            return TransportResult(200, {"jsonrpc": "2.0", "id": payload["id"]}, None)
        send.post = bad_reply
    else:
        send.error = error_resp

    r, node, send = _live_runner(env, node, send, send_uncertain_receipt_check_s=5.0)
    r.startup()
    sub = r.submitter._sub

    order = make_order(run_id=f"test-non-trans-{reason}")
    r.process_order(order)

    assert r.m.sent == 0
    assert sub.halted == reason
    assert sub.send_uncertain_recovered == 0
    assert sub.send_uncertain_unrecovered == 0
    rc_calls = [m for m in node.methods() if m == "eth_getTransactionReceipt"]
    assert len(rc_calls) == 0


def test_conditional_rejection_never_enters_receipt_check(tmp_path, monkeypatch, sim_time):
    """Conditional rejection never enters receipt check."""
    from tools.live.test_live_submitter import Rig
    from tools.live._live_test_support import FakeSend as SubFakeSend
    send = SubFakeSend(reply={"error": {"code": -32000, "message": "TimestampMax condition not met"}})
    r = Rig(tmp_path, monkeypatch, send=send, send_uncertain_receipt_check_s=5.0)
    res = r.submit(options={"timestampMax": int(r.sub.clock.utc_epoch()) + 20})
    assert res.sent is False
    assert res.note == "conditional_rejected"
    assert r.sub.send_uncertain_recovered == 0
    assert r.sub.send_uncertain_unrecovered == 0
    rc_calls = [m for m in r.read.methods if m == "eth_getTransactionReceipt"]
    assert len(rc_calls) == 0
    r.sub.close()


def test_failed_heartbeat_does_not_refresh_last_success(env):
    """Failed heartbeat ping must not refresh _send_last_success_mono (Kills M12)."""
    node = FakeNode(estimate=600_000)
    send = FakeSend(node)
    r, node, send = _live_runner(env, node, send, send_keepalive="on")
    r.startup()
    sub = r.submitter._sub

    sub._send_last_success_mono = 100.0

    send.transport_error = "ConnectTimeout"
    sub._send_keepalive_ping()

    assert sub.send_keepalive_failures >= 1
    assert sub._send_needs_reconnect is True
    assert sub._send_last_success_mono == 100.0


def test_heartbeat_mutex_prevents_overlap_with_send(tmp_path, monkeypatch, sim_time):
    """_send_raw holds mutex and prevents concurrent heartbeat post() (Kills S05, M13)."""
    from tools.live.test_live_submitter import Rig
    from tools.live._live_test_support import FakeSend as SubFakeSend, FakeRead as SubFakeRead

    entered_hb = threading.Event()
    release_hb = threading.Event()
    overlap_detected = False
    active = 0
    lk = threading.Lock()

    class ConcurrencyTrackingSend(SubFakeSend):
        def post(self, payload, timeout=None):
            nonlocal overlap_detected, active
            with lk:
                active += 1
                if active > 1:
                    overlap_detected = True
            try:
                if payload.get("method") == "eth_chainId":
                    entered_hb.set()
                    release_hb.wait(0.3)
                    return TransportResult(200, {"jsonrpc": "2.0", "id": payload["id"], "result": "0x1237"}, None)
                else:
                    release_hb.set()
                    return super().post(payload)
            finally:
                with lk:
                    active -= 1

    send = ConcurrencyTrackingSend()
    r = Rig(tmp_path, monkeypatch, send=send, read=SubFakeRead(), send_keepalive="on",
            send_keepalive_interval_s=0.001, send_keepalive_max_per_hour=1_000_000)

    assert entered_hb.wait(2.0), "heartbeat failed to enter post"

    t_send = threading.Thread(target=r.submit)
    t_send.start()
    t_send.join(3.0)
    r.sub.close()

    assert not overlap_detected, "Concurrency detected: heartbeat and send ran post() concurrently!"


def test_http_transport_reset_session_replaces_session(monkeypatch):
    """HttpTransport.reset_session() closes old session and causes new session creation (Kills M14, C18)."""
    created = []

    class StubSession:
        def __init__(self):
            self.headers = {}
            self.closed = False
            self.trust_env = True
            created.append(self)

        def post(self, url, data=None, timeout=None, allow_redirects=None):
            class R:
                status_code = 200
                def json(self):
                    return {"jsonrpc": "2.0", "id": 0, "result": "0x1237"}
            return R()

        def close(self):
            self.closed = True

    monkeypatch.setattr(requests, "Session", StubSession)
    t = ls.HttpTransport(ls.SEQUENCER_URL, ls.LIVE_ALLOWED_SEQUENCER_HOSTS)
    res = t.post({"id": 0, "method": "eth_chainId"})
    assert res.error is None
    assert len(created) == 1
    first_session = created[0]
    assert first_session.closed is False

    t.reset_session()
    assert first_session.closed is True
    assert t._session is None

    res2 = t.post({"id": 0, "method": "eth_chainId"})
    assert res2.error is None
    assert len(created) == 2
    assert created[1] is not first_session
    assert created[1].closed is False


def test_poll_window_duration_upper_bound(env):
    """Poll window obeys configured duration and clamps per-read timeout (Kills M18, covers R01)."""
    node = FakeNode(estimate=600_000)
    node.auto_receipt = False

    t_calls = []
    orig_post = node.post
    def slow_post(payload):
        if payload.get("method") == "eth_getTransactionReceipt":
            t_calls.append(time.monotonic())
        return orig_post(payload)
    node.post = slow_post

    send = FakeSend(node)
    send.transport_error = "ConnectTimeout"

    r, node, send = _live_runner(env, node, send, send_uncertain_receipt_check_s=0.5)
    r.startup()
    sub = r.submitter._sub

    t0 = time.monotonic()
    order = make_order(run_id="test-duration-bound")
    r.process_order(order)
    elapsed = time.monotonic() - t0

    assert sub.halted == "transport_error"
    assert elapsed <= 0.5 + 0.5, f"Poll duration {elapsed} exceeded limit + 0.5s"


def test_keepalive_ping_stops_after_close(env):
    """_keepalive_ping returns immediately without pinging if stopped (Kills M21)."""
    node = FakeNode(estimate=600_000)
    send = FakeSend(node)
    r, node, send = _live_runner(env, node, send, send_keepalive="on")
    r.startup()
    sub = r.submitter._sub

    pings_before = sub.send_keepalive_pings
    sub.close()

    sub._keepalive_ping()
    assert sub.send_keepalive_pings == pings_before


def test_recovered_status_0_revert_settles_identically_to_sent_revert(env):
    """transport_error + receipt found with status=0 settles as revert identically to normal SENT (C01)."""
    node = FakeNode(estimate=600_000)
    node.auto_receipt = True
    node.receipt_status = 0
    node.receipt_from = env.signer_address

    send = FakeSend(node)
    send.transport_error = "ReadTimeout"

    r, node, send = _live_runner(env, node, send, send_uncertain_receipt_check_s=5.0)
    r.startup()

    oid = "test-recovered-revert"
    r.process_order(make_order(run_id=oid))

    assert r.submitter.halted is None
    assert r.m.sent == 1
    assert r.m.settled.get("revert") == 1
    journal = read_jsonl(r._journal_path)
    sent_entries = [j for j in journal if j.get("outcome") == "sent"]
    assert len(sent_entries) == 1
    assert sent_entries[0].get("send_outcome_recovered_from_receipt") is True


def test_crash_recovery_points_for_uncertain_receipt(tmp_path, monkeypatch, sim_time):
    """Crash between receipt found and state write, or after state write, is recoverable without resend (C09, C09b)."""
    from tools.live.test_live_submitter import Rig
    from tools.live._live_test_support import FakeSend as SubFakeSend, FakeRead as SubFakeRead

    class RcRead(SubFakeRead):
        def __init__(self, get_rc, **kw):
            super().__init__(**kw)
            self.get_rc = get_rc

        def post(self, payload):
            if payload.get("method") == "eth_getTransactionReceipt":
                self.methods.append("eth_getTransactionReceipt")
                res = self.get_rc(payload["params"][0])
                return TransportResult(200, {"jsonrpc": "2.0", "id": payload["id"], "result": res}, None)
            return super().post(payload)

    send = SubFakeSend(error="ReadTimeout")
    holder = {}
    read = RcRead(lambda h: {
        "transactionHash": h,
        "from": holder.get("from"),
        "status": "0x1",
        "gasUsed": hex(100_000),
        "blockNumber": hex(72_000_001),
        "cumulativeGasUsed": hex(100_000),
        "effectiveGasPrice": hex(10**8),
        "logs": [],
    })
    r = Rig(tmp_path, monkeypatch, send=send, read=read, send_uncertain_receipt_check_s=3.0)
    holder["from"] = r.signer.address

    class CrashSim(BaseException):
        pass

    orig_write = r.sub._write_state
    orig_check = r.sub._check_uncertain_receipt
    flag = {"crash": False}

    def check_hook(signed):
        res = orig_check(signed)
        flag["crash"] = bool(res)
        return res

    def write_hook():
        if flag["crash"]:
            raise CrashSim("simulated crash before state persist")
        return orig_write()

    r.sub._check_uncertain_receipt = check_hook
    r.sub._write_state = write_hook

    with pytest.raises(CrashSim):
        r.submit()

    r.sub.close()
    st = r.state()
    assert st["in_flight"] is not None
    assert st["halted"] is None

    read2 = RcRead(lambda h: {
        "transactionHash": h,
        "from": holder.get("from"),
        "status": "0x1",
        "gasUsed": hex(100_000),
        "blockNumber": hex(72_000_001),
        "cumulativeGasUsed": hex(100_000),
        "effectiveGasPrice": hex(10**8),
        "logs": [],
    })
    sub2 = r.another(read=read2, send=send)
    assert sub2.halted == "in_flight_unresolved_at_start"
    send_payloads = [p for p in send.payloads if p.get("method", "").startswith("eth_sendRaw")]
    assert len(send_payloads) == 1
    rc = sub2.poll_receipt(1.0)
    assert rc is not None
    assert sub2.in_flight is None
    assert sub2.release_start_halt() is True
    sub2.close()


def test_recovered_with_nonce_local(env):
    """--nonce-local: recovered send advances nonce and passes local verification (C13)."""
    node = FakeNode(estimate=600_000)
    node.receipt_from = env.signer_address
    node.auto_receipt = True

    send = FakeSend(node)
    send.transport_error = "ReadTimeout"

    r, node, send = _live_runner(env, node, send, send_uncertain_receipt_check_s=5.0, nonce_local=True)
    r.startup()
    node.nonce += 1

    r.process_order(make_order(run_id="test-nonce-local-rec"))
    assert r.submitter.halted is None
    assert r.m.sent == 1
    assert r.m.nonce_checks_ok == 1
    assert r.exit_code == 0


def test_config_validation_nan_inf_clamping_and_ordering(tmp_path):
    """Config validation rejects NaN/inf, clamps >120s, and rejects misordered keepalive (R04, R04b)."""
    base = dict(out_dir=str(tmp_path / "o"), mode="dry_sign", state_file=None)
    for bad_v in (float("nan"), float("inf")):
        with pytest.raises(ls.SendRefused):
            ls.SubmitterConfig(send_uncertain_receipt_check_s=bad_v, **base)
        with pytest.raises(ls.SendRefused):
            ls.SubmitterConfig(send_idle_reconnect_s=bad_v, **base)
        with pytest.raises(ls.SendRefused):
            ls.SubmitterConfig(send_keepalive_interval_s=bad_v, **base)

    cfg = ls.SubmitterConfig(send_uncertain_receipt_check_s=999.0, **base)
    assert cfg.send_uncertain_receipt_check_s == 120.0

    with pytest.raises(ls.SendRefused, match="cannot be less than"):
        ls.SubmitterConfig(send_keepalive="on", send_idle_reconnect_s=5.0, send_keepalive_interval_s=15.0, **base)


def test_heartbeat_http_status_not_none_counts_as_alive(env):
    """Heartbeat response with http_status (even if body is not JSON) counts as connection alive (R07)."""
    node = FakeNode(estimate=600_000)
    send = FakeSend(node)
    send.hb_result = TransportResult(405, None, "invalid_json")

    r, node, send = _live_runner(env, node, send, send_keepalive="on")
    r.startup()
    sub = r.submitter._sub

    orig_post = send.post
    def hb_post(payload, timeout=None):
        if payload.get("method") == "eth_chainId":
            return TransportResult(405, None, "invalid_json")
        return orig_post(payload)
    send.post = hb_post

    sub._send_keepalive_ping()
    assert sub.send_keepalive_failures == 0
    assert sub._send_needs_reconnect is False
    assert sub._send_last_success_mono is not None


def test_heartbeat_hang_blocks_send_at_most_1s(tmp_path, monkeypatch, sim_time):
    """Heartbeat request timeout is <= 1.0s, so send is blocked at most <= 1.0s + slack (R03)."""
    from tools.live.test_live_submitter import Rig
    from tools.live._live_test_support import FakeSend as SubFakeSend

    entered_hb = threading.Event()
    release_hb = threading.Event()

    class HangSend(SubFakeSend):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self.send_entered_at = None
            self.reset_calls = 0
            self.active = 0
            self.overlap = False
            self._lk = threading.Lock()

        def reset_session(self):
            self.reset_calls += 1

        def post(self, payload, timeout=None):
            with self._lk:
                self.active += 1
                if self.active > 1:
                    self.overlap = True
            try:
                if payload.get("method") == "eth_chainId":
                    assert timeout is not None and timeout <= 1.0, f"Heartbeat timeout was {timeout}, expected <= 1.0"
                    entered_hb.set()
                    if not release_hb.wait(timeout if timeout is not None else 1.0):
                        return TransportResult(None, None, "ReadTimeout")
                    return TransportResult(200, {"jsonrpc": "2.0", "id": 0, "result": "0x1"}, None)
                if self.send_entered_at is None:
                    self.send_entered_at = time.perf_counter()
                return super().post(payload)
            finally:
                with self._lk:
                    self.active -= 1

    send = HangSend()
    r = Rig(tmp_path, monkeypatch, send=send, send_keepalive="on", send_idle_reconnect_s=7200.0, send_keepalive_interval_s=3600.0)

    t_hb = threading.Thread(target=r.sub._keepalive_ping)
    t_hb.start()
    assert entered_hb.wait(2.0)

    t_start = time.perf_counter()
    out = {}
    def do_send():
        out["res"] = r.submit()
    t_send = threading.Thread(target=do_send)
    t_send.start()

    t_send.join(5.0)
    t_hb.join(5.0)
    assert send.send_entered_at is not None
    waited = send.send_entered_at - t_start

    assert 0.8 <= waited <= 2.0, f"Send was blocked for {waited:.2f}s, expected ~1.0s (0.8..2.0s)"
    assert out.get("res") is not None and out["res"].sent is True
    assert send.overlap is False
    assert send.reset_calls == 1
    assert r.sub.send_keepalive_failures == 1
    r.sub.close()


def test_check_uncertain_receipt_internal_exception_halts_fail_closed(env):
    """Unexpected exception in _check_uncertain_receipt fails closed and halts (R09)."""
    node = FakeNode(estimate=600_000)
    node.auto_receipt = False
    send = FakeSend(node)
    send.transport_error = "ConnectTimeout"

    r, node, send = _live_runner(env, node, send, send_uncertain_receipt_check_s=2.0)
    r.startup()
    sub = r.submitter._sub

    orig_sleep = sub.clock.sleep
    def bad_sleep(s):
        raise RuntimeError("simulated clock crash")
    sub.clock.sleep = bad_sleep

    order = make_order(run_id="test-internal-exc-halt")
    r.process_order(order)

    assert sub.halted == "transport_error"
    assert sub.in_flight is not None
    assert sub.send_uncertain_unrecovered == 1
    assert sub.send_uncertain_recovered == 0


def test_runner_summary_keys_only_when_feature_enabled(tmp_path, monkeypatch):
    """runner_summary contains the 5 new keys if and only if feature is enabled (R05)."""
    keys = ("send_keepalive_pings", "send_keepalive_failures", "send_reconnects_idle", "send_uncertain_recovered", "send_uncertain_unrecovered")

    # 1. Feature disabled (default)
    e1 = Env(tmp_path / "env1", mp=monkeypatch)
    n1 = FakeNode(estimate=600_000)
    r1, _, _ = _live_runner(e1, n1, FakeSend(n1))
    r1.startup()
    s1 = r1.summary()
    for k in keys:
        assert k not in s1
    r1.finish()

    # 2. Feature enabled (send_keepalive="on")
    e2 = Env(tmp_path / "env2", mp=monkeypatch)
    n2 = FakeNode(estimate=600_000)
    r2, _, _ = _live_runner(e2, n2, FakeSend(n2), send_keepalive="on")
    r2.startup()
    s2 = r2.summary()
    for k in keys:
        assert k in s2
    r2.finish()

    # 3. Feature enabled (send_uncertain_receipt_check_s > 0)
    e3 = Env(tmp_path / "env3", mp=monkeypatch)
    n3 = FakeNode(estimate=600_000)
    r3, _, _ = _live_runner(e3, n3, FakeSend(n3), send_uncertain_receipt_check_s=5.0)
    r3.startup()
    s3 = r3.summary()
    for k in keys:
        assert k in s3
    r3.finish()


def test_second_instance_refused_starts_no_keepalive_thread(tmp_path, monkeypatch, sim_time):
    """N05: Submitter refused by state lock must not leak or start keepalive thread."""
    from tools.live.test_live_submitter import Rig
    from tools.live._live_test_support import FakeSend as SubFakeSend

    def alive():
        return [t for t in threading.enumerate() if t.name == "submitter-keepalive" and t.is_alive()]

    n0 = len(alive())
    r = Rig(tmp_path, monkeypatch, send=SubFakeSend(), send_keepalive="on", send_keepalive_interval_s=0.01)
    assert len(alive()) == n0 + 1
    with pytest.raises(ls.SendRefused, match="state lock"):
        r.another(send=SubFakeSend())
    assert len(alive()) == n0 + 1  # 第二实例绝对不能泄漏心跳线程
    r.sub.close()
    assert len(alive()) == n0


def test_runner_validate_config_rejects_nan_inf_and_idle_less_than_interval(tmp_path, monkeypatch):
    """N09c, N09d: live_runner.validate_config must reject NaN/inf and idle < interval."""
    from tools.live.live_runner import ConfigError, validate_config

    d = tmp_path / "cfg_test"
    d.mkdir()
    env = Env(d, mp=monkeypatch)

    cfg = env.cfg("simulate")
    validate_config(cfg)

    # N09c: NaN / inf 拒绝
    for k, bad_val in [
        ("send_uncertain_receipt_check_s", float("nan")),
        ("send_uncertain_receipt_check_s", float("inf")),
        ("send_idle_reconnect_s", float("nan")),
        ("send_idle_reconnect_s", float("inf")),
        ("send_keepalive_interval_s", float("nan")),
        ("send_keepalive_interval_s", float("inf")),
    ]:
        bad_cfg = env.cfg("simulate", **{k: bad_val})
        with pytest.raises(ConfigError):
            validate_config(bad_cfg)

    # N09d: send_keepalive=="on" 且 idle < interval 拒绝
    bad_idle_cfg = env.cfg("simulate", send_keepalive="on", send_idle_reconnect_s=5.0, send_keepalive_interval_s=15.0)
    with pytest.raises(ConfigError):
        validate_config(bad_idle_cfg)


def test_poll_window_production_chain_clamp_bounds_total_time(tmp_path, monkeypatch, sim_time):
    """N1, N11: per-read timeout clamp must take effect on production chain _PreChargeGuard(BudgetedTransport(HttpTransport)).
    With N=7.0s and 5.0s hangs, total window <= 7.5s, second read clamped to <= 2.0s."""
    from tools.live import live_rpc
    from tools.live.test_live_submitter import Rig
    from tools.live._live_test_support import FakeSend as SubFakeSend

    read_timeouts = []

    class SlowReceiptSession:
        def __init__(self):
            self.headers = {}
            self.trust_env = True

        def post(self, url, data="", timeout=None, allow_redirects=False):
            p = json.loads(data)
            m = p["method"]
            if m == "eth_getTransactionReceipt":
                read_timeouts.append(timeout)
                sim_time.advance(float(timeout))
                raise requests.exceptions.ReadTimeout("hung receipt read")
            res = {"eth_blockNumber": hex(72_000_000), "eth_getTransactionCount": hex(7)}.get(m)

            class R:
                status_code = 200

                def json(self_inner):
                    return {"jsonrpc": "2.0", "id": p["id"], "result": res}

            return R()

        def close(self):
            pass

    monkeypatch.setattr(requests, "Session", SlowReceiptSession)
    http = ls.HttpTransport(ls.READ_RPC_URL, ls.LIVE_ALLOWED_READ_HOSTS, timeout=5.0)
    chain = lr._PreChargeGuard(live_rpc.BudgetedTransport(http, 1000), None)
    r = Rig(tmp_path, monkeypatch, send=SubFakeSend(error="ConnectTimeout"), read=chain, send_uncertain_receipt_check_s=7.0)

    t_first = []
    orig_post = http.post

    def spy(payload, *a, **k):
        if payload.get("method") == "eth_getTransactionReceipt" and not t_first:
            t_first.append(sim_time.monotonic())
        return orig_post(payload, *a, **k)

    http.post = spy

    with pytest.raises(ls.SubmitterHalted):
        r.submit()

    assert t_first, "Receipt check was never reached"
    elapsed = sim_time.monotonic() - t_first[0]
    assert elapsed <= 7.5, f"Poll check took {elapsed}s, expected <= 7.5s"
    assert len(read_timeouts) >= 2
    assert read_timeouts[0] == 5.0
    assert read_timeouts[1] <= 2.01
    assert http.timeout == 5.0


def test_send_transport_only_touched_in_init_and_send_raw():
    """N16: AST guard verifying that _send_transport is only used in permitted functions."""
    root = Path(__file__).resolve().parent.parent.parent
    src = (root / "tools" / "live" / "live_submitter.py").read_text()
    tree = ast.parse(src)
    users = set()

    def walk(node: ast.AST, fn: Optional[str]) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            fn = node.name
        if isinstance(node, ast.Attribute) and node.attr == "_send_transport":
            users.add(fn)
        elif isinstance(node, ast.Constant) and node.value == "_send_transport":
            users.add(fn)
        elif isinstance(node, ast.Name) and node.id == "_send_transport":
            users.add(fn)
        for c in ast.iter_child_nodes(node):
            walk(c, fn)

    walk(tree, None)
    assert users == {"__init__", "_send_raw", "_send_keepalive_ping"}

    ping_fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "_send_keepalive_ping")
    methods_in_ping = set()
    for n in ast.walk(ping_fn):
        if isinstance(n, ast.Constant) and isinstance(n.value, str):
            if n.value.startswith("eth_"):
                methods_in_ping.add(n.value)
    assert methods_in_ping == {"eth_chainId"}, f"Unexpected RPC methods in _send_keepalive_ping: {methods_in_ping}"

