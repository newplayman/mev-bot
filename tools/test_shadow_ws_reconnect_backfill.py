#!/usr/bin/env python3
"""
tools/test_shadow_ws_reconnect_backfill.py -- R18-C3 (H3): zero-network unit
tests for tools/shadow/ws_feed.py's reconnect-path getLogs backfill fixes:

  1. A FAILED getLogs backfill call must NOT advance the tracked
     "last confirmed block" -- the previous code called
     FeedController.on_block_confirmed(latest) unconditionally regardless of
     whether the backfill actually succeeded, silently losing that range.
  2. The previously-swallowed `except Exception:` around the WS receive loop
     is now logged and counted BY TYPE (WsFeedRunner.exceptions_by_type).

Fakes the `websockets` module entirely (same pattern as
tools/test_shadow_ws_newheads.py) so no socket is ever touched.
"""
from __future__ import annotations

import asyncio
import json
import sys
import types
from typing import Any, List

import tools.shadow.ws_feed as ws_feed_mod


class _StopFeed(Exception):
    """Raised by FakeWs.recv() once its scripted frames are exhausted."""


class FakeWs:
    def __init__(self, scripted_recvs: List[str]):
        self.sent: List[str] = []
        self._recvs = list(scripted_recvs)

    async def send(self, msg: str) -> None:
        self.sent.append(msg)

    async def recv(self) -> str:
        if not self._recvs:
            raise _StopFeed("scripted frames exhausted")
        return self._recvs.pop(0)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def _install_fake_websockets(monkeypatch, fake_ws: FakeWs):
    # **kwargs absorbs ping_interval/ping_timeout (see ws_feed.py's
    # PING_INTERVAL_SECONDS/PING_TIMEOUT_SECONDS -- now passed explicitly to
    # the real websockets.connect()).
    fake_module = types.SimpleNamespace(connect=lambda url, **kwargs: fake_ws)
    monkeypatch.setitem(sys.modules, "websockets", fake_module)


def _log_frame(sub_id: str, block_number_hex: str) -> str:
    return json.dumps({
        "jsonrpc": "2.0", "method": "eth_subscription",
        "params": {"subscription": sub_id, "result": {
            "address": "0xaaa", "topics": ["0xtopic"], "data": "0x", "blockNumber": block_number_hex,
            "transactionHash": "0xtx", "logIndex": "0x0",
        }},
    })


class _FailingGetLogsClient:
    """eth_blockNumber succeeds (reports a real gap ahead of last_confirmed_block)
    but eth_getLogs always fails -- the exact scenario H3 point 2 covers."""

    def __init__(self):
        self.get_logs_calls = 0
        self.block_number_calls = 0

    def call_raw(self, method, params):
        if method == "eth_blockNumber":
            self.block_number_calls += 1
            return {"ok": True, "result": hex(999)}
        if method == "eth_getLogs":
            self.get_logs_calls += 1
            return {"ok": False, "error": "simulated getLogs failure"}
        return {"ok": False, "error": f"unexpected method {method}"}


def test_failed_reconnect_backfill_does_not_advance_last_confirmed_block(monkeypatch):
    ack_logs = json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0xLOGSUB"})
    frames = [ack_logs, _log_frame("0xLOGSUB", "0x64")]  # one log at block 100, then _StopFeed
    fake_ws = FakeWs(frames)
    _install_fake_websockets(monkeypatch, fake_ws)

    client = _FailingGetLogsClient()
    runner = ws_feed_mod.WsFeedRunner(
        ws_url="wss://fake", http_client=client, watch_addresses=["0xaaa"],
        v4_pool_manager_address=None, topics=["0xtopic"],
        on_log=lambda log, ns: None, on_new_head=None,
    )
    asyncio.run(runner.run_forever(max_runtime_seconds=0.05))

    # The log at block 100 was processed via note_live_block (H3 point 1 --
    # no synchronous gap-fill from live traffic), so last_confirmed_block
    # starts at 100. eth_blockNumber then reports 999 (a real gap), but
    # eth_getLogs FAILS -- last_confirmed_block must stay at 100, NOT jump
    # to 999, so the same range is retried on the next reconnect attempt.
    assert client.get_logs_calls >= 1
    assert runner.reconnect_backfills_failed >= 1
    assert runner.reconnect_backfills_ok == 0
    assert runner.controller.gaps.last_confirmed_block == 100


def test_swallowed_exceptions_are_logged_and_counted_by_type(monkeypatch, caplog):
    ack_logs = json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0xLOGSUB"})
    fake_ws = FakeWs([ack_logs])  # recv() raises _StopFeed on the very next call
    _install_fake_websockets(monkeypatch, fake_ws)

    class _NullClient:
        def call_raw(self, method, params):
            return {"ok": False, "error": "no network in this test"}

    runner = ws_feed_mod.WsFeedRunner(
        ws_url="wss://fake", http_client=_NullClient(), watch_addresses=["0xaaa"],
        v4_pool_manager_address=None, topics=["0xtopic"],
        on_log=lambda log, ns: None, on_new_head=None,
    )
    with caplog.at_level("WARNING", logger="tools.shadow.ws_feed"):
        asyncio.run(runner.run_forever(max_runtime_seconds=0.05))

    assert runner.exceptions_by_type.get("_StopFeed", 0) >= 1
    assert any("_StopFeed" in rec.message or "_StopFeed" in rec.getMessage() for rec in caplog.records)


def test_ru_meter_records_ws_pushes_and_getlogs(monkeypatch):
    from tools.shadow.ru_meter import RuMeter

    ack_logs = json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0xLOGSUB"})
    ack_heads = json.dumps({"jsonrpc": "2.0", "id": 2, "result": "0xHEADSUB"})
    new_head_frame = json.dumps({
        "jsonrpc": "2.0", "method": "eth_subscription",
        "params": {"subscription": "0xHEADSUB", "result": {"number": "0x64"}},
    })
    frames = [ack_logs, ack_heads, new_head_frame, _log_frame("0xLOGSUB", "0x65")]
    fake_ws = FakeWs(frames)
    _install_fake_websockets(monkeypatch, fake_ws)

    meter = RuMeter(out_path=None)

    class _NullClient:
        def call_raw(self, method, params):
            return {"ok": False, "error": "no network in this test"}

    runner = ws_feed_mod.WsFeedRunner(
        ws_url="wss://fake", http_client=_NullClient(), watch_addresses=["0xaaa"],
        v4_pool_manager_address=None, topics=["0xtopic"],
        on_log=lambda log, ns: None, on_new_head=lambda bn, ns: None, ru_meter=meter,
    )
    asyncio.run(runner.run_forever(max_runtime_seconds=0.05))

    assert meter.cumulative_counts.get("ws_new_head_push", 0) >= 1
    assert meter.cumulative_counts.get("ws_log_push", 0) >= 1
