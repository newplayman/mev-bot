"""
tools/test_shadow_ws_newheads.py -- R16-SHADOW-OHIO: zero-network unit tests
for tools/shadow/ws_feed.py's new optional newHeads subscription
(WsFeedRunner(..., on_new_head=...)). Fakes the `websockets` module entirely
(injected into sys.modules) so no socket is ever touched -- same "no real
network" contract as every other tools/shadow/ test.

Covers: both eth_subscribe calls are sent when on_new_head is given; frames
are routed to on_log vs on_new_head by matching each frame's
params.subscription against the right ack's own subscription id; a log's own
blockNumber still also fires on_new_head (density guarantee, see
ws_feed.py's WsFeedRunner.run_forever docstring); and the original
single-subscription behavior (on_new_head=None) is unchanged.
"""
from __future__ import annotations

import asyncio
import json
import sys
import types
from typing import Any, List

import pytest

import tools.shadow.ws_feed as ws_feed_mod


class _NullHttpClient:
    """Minimal stand-in so ws_feed.WsFeedRunner's exception-path fallback
    (eth_getLogs/eth_blockNumber polling on disconnect) has something to call
    instead of crashing on None -- these tests deliberately end the feed by
    raising from FakeWs.recv(), which run_forever's except Exception: catches
    and, as part of its normal reconnect bookkeeping, may call this."""

    def call_raw(self, method, params):
        return {"ok": False, "error": "no network in this test"}


class _StopFeed(Exception):
    """Raised by FakeWs.recv() once its scripted frames are exhausted --
    caught by WsFeedRunner's own `except Exception`, which reconnects/backs
    off; by then max_runtime_seconds has elapsed so the outer loop exits."""


class FakeWs:
    def __init__(self, scripted_recvs: List[str]):
        self.sent: List[str] = []
        self._recvs = list(scripted_recvs)

    async def send(self, msg: str) -> None:
        self.sent.append(msg)

    async def recv(self) -> str:
        if not self._recvs:
            raise _StopFeed()
        return self._recvs.pop(0)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def _install_fake_websockets(monkeypatch, fake_ws: FakeWs):
    fake_module = types.SimpleNamespace()

    def _connect(url, **kwargs):
        # **kwargs absorbs ping_interval/ping_timeout (see ws_feed.py's
        # PING_INTERVAL_SECONDS/PING_TIMEOUT_SECONDS -- now passed
        # explicitly to the real websockets.connect()).
        return fake_ws  # already an async context manager

    fake_module.connect = _connect
    monkeypatch.setitem(sys.modules, "websockets", fake_module)


def _log_frame(sub_id: str, block_number_hex: str) -> str:
    return json.dumps({
        "jsonrpc": "2.0", "method": "eth_subscription",
        "params": {"subscription": sub_id, "result": {
            "address": "0xaaa", "topics": ["0xtopic"], "data": "0x", "blockNumber": block_number_hex,
            "transactionHash": "0xtx", "logIndex": "0x0",
        }},
    })


def _new_head_frame(sub_id: str, block_number_hex: str) -> str:
    return json.dumps({
        "jsonrpc": "2.0", "method": "eth_subscription",
        "params": {"subscription": sub_id, "result": {"number": block_number_hex}},
    })


def test_on_new_head_none_sends_only_one_subscribe(monkeypatch):
    ack_logs = json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0xLOGSUB"})
    frames = [ack_logs, _log_frame("0xLOGSUB", "0x64")]
    fake_ws = FakeWs(frames)
    _install_fake_websockets(monkeypatch, fake_ws)

    seen_logs = []
    runner = ws_feed_mod.WsFeedRunner(
        ws_url="wss://fake", http_client=_NullHttpClient(), watch_addresses=["0xaaa"],
        v4_pool_manager_address=None, topics=["0xtopic"],
        on_log=lambda log, ns: seen_logs.append(log), on_new_head=None,
    )
    asyncio.run(runner.run_forever(max_runtime_seconds=0.05))

    assert len(fake_ws.sent) == 1  # only the logs eth_subscribe
    assert len(seen_logs) == 1
    assert seen_logs[0]["blockNumber"] == "0x64"


def test_on_new_head_routes_frames_by_subscription_id(monkeypatch):
    ack_logs = json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0xLOGSUB"})
    ack_heads = json.dumps({"jsonrpc": "2.0", "id": 2, "result": "0xHEADSUB"})
    frames = [
        ack_logs, ack_heads,
        _new_head_frame("0xHEADSUB", "0x64"),   # block 100, no log
        _log_frame("0xLOGSUB", "0x65"),         # block 101, has a log
    ]
    fake_ws = FakeWs(frames)
    _install_fake_websockets(monkeypatch, fake_ws)

    seen_logs = []
    seen_heads = []
    runner = ws_feed_mod.WsFeedRunner(
        ws_url="wss://fake", http_client=_NullHttpClient(), watch_addresses=["0xaaa"],
        v4_pool_manager_address=None, topics=["0xtopic"],
        on_log=lambda log, ns: seen_logs.append(log),
        on_new_head=lambda bn, ns: seen_heads.append(bn),
    )
    asyncio.run(runner.run_forever(max_runtime_seconds=0.05))

    assert len(fake_ws.sent) == 2  # both eth_subscribe calls sent
    assert len(seen_logs) == 1
    # density guarantee: the log's own blockNumber (101) ALSO fires
    # on_new_head, in addition to the genuine newHeads frame (100)
    assert seen_heads == [100, 101]


def test_new_head_frame_never_reaches_on_log(monkeypatch):
    ack_logs = json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0xLOGSUB"})
    ack_heads = json.dumps({"jsonrpc": "2.0", "id": 2, "result": "0xHEADSUB"})
    frames = [ack_logs, ack_heads, _new_head_frame("0xHEADSUB", "0x64")]
    fake_ws = FakeWs(frames)
    _install_fake_websockets(monkeypatch, fake_ws)

    seen_logs = []
    runner = ws_feed_mod.WsFeedRunner(
        ws_url="wss://fake", http_client=_NullHttpClient(), watch_addresses=["0xaaa"],
        v4_pool_manager_address=None, topics=["0xtopic"],
        on_log=lambda log, ns: seen_logs.append(log),
        on_new_head=lambda bn, ns: None,
    )
    asyncio.run(runner.run_forever(max_runtime_seconds=0.05))

    assert seen_logs == []  # a newHeads-only frame must never be treated as a log
