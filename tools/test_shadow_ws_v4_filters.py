#!/usr/bin/env python3
"""
tools/test_shadow_ws_v4_filters.py -- R19-RU: zero-network unit tests for
tools/shadow/ws_feed.py's new V4 poolId-scoped filter construction
(build_v4_poolid_filters/build_v2v3_log_filter, including chunking) and
WsFeedRunner's multi-filter subscribe/route/backfill wiring (extra_filters).

Fakes the `websockets` module entirely (same pattern as
tools/test_shadow_ws_reconnect_backfill.py) so no socket is ever touched.
"""
from __future__ import annotations

import asyncio
import json
import sys
import types
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tools.shadow.ws_feed as ws_feed_mod
from tools.shadow.ws_feed import build_v2v3_log_filter, build_v4_poolid_filters

V4_POOL_MANAGER = "0x8366a39cc670b4001a1121b8f6a443a643e40951"
V4_SWAP_TOPIC = "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f"


# ---------------------------------------------------------------------------
# build_v4_poolid_filters / build_v2v3_log_filter -- pure, zero-network
# ---------------------------------------------------------------------------

def test_build_v4_poolid_filters_empty_pool_ids_returns_no_filter():
    """No V4 pools in the watchlist -> zero filters, NOT a filter with an
    empty topics[1] (whose cross-provider match semantics this task does
    not verify) -- callers must skip subscribing/backfilling this filter
    entirely in that case."""
    assert build_v4_poolid_filters([], V4_POOL_MANAGER, [V4_SWAP_TOPIC]) == []


def test_build_v4_poolid_filters_single_chunk_shape():
    pool_ids = ["0x" + "ab" * 32, "0x" + "cd" * 32]
    filters = build_v4_poolid_filters(pool_ids, V4_POOL_MANAGER, [V4_SWAP_TOPIC])
    assert len(filters) == 1
    f = filters[0]
    assert f["address"] == [V4_POOL_MANAGER]
    assert f["topics"][0] == [V4_SWAP_TOPIC]
    assert f["topics"][1] == [p.lower() for p in pool_ids]


def test_build_v4_poolid_filters_lowercases_pool_ids():
    pool_ids = ["0x" + "AB" * 32]
    filters = build_v4_poolid_filters(pool_ids, V4_POOL_MANAGER, [V4_SWAP_TOPIC])
    assert filters[0]["topics"][1] == ["0x" + "ab" * 32]


def test_build_v4_poolid_filters_chunks_at_max_topics_per_filter():
    pool_ids = [f"0x{i:064x}" for i in range(1200)]
    filters = build_v4_poolid_filters(pool_ids, V4_POOL_MANAGER, [V4_SWAP_TOPIC], max_topics_per_filter=500)
    assert len(filters) == 3
    sizes = [len(f["topics"][1]) for f in filters]
    assert sizes == [500, 500, 200]
    # every filter is scoped to the SAME PoolManager address and topics[0].
    for f in filters:
        assert f["address"] == [V4_POOL_MANAGER]
        assert f["topics"][0] == [V4_SWAP_TOPIC]
    # the union of all chunks' pool_ids is EXACTLY the input set, no overlap,
    # nothing dropped.
    seen: List[str] = []
    for f in filters:
        seen.extend(f["topics"][1])
    assert seen == [p.lower() for p in pool_ids]
    assert len(set(seen)) == len(pool_ids)


def test_build_v4_poolid_filters_default_max_is_500():
    pool_ids = [f"0x{i:064x}" for i in range(501)]
    filters = build_v4_poolid_filters(pool_ids, V4_POOL_MANAGER, [V4_SWAP_TOPIC])
    assert len(filters) == 2
    assert len(filters[0]["topics"][1]) == 500
    assert len(filters[1]["topics"][1]) == 1


def test_build_v2v3_log_filter_shape():
    f = build_v2v3_log_filter(["0xaaa", "0xbbb"], ["0xtopic1", "0xtopic2"])
    assert f["address"] == ["0xaaa", "0xbbb"]
    assert f["topics"] == [["0xtopic1", "0xtopic2"]]
    assert len(f["topics"]) == 1  # topics[1] must be ABSENT -- no poolId scoping for V2/V3


# ---------------------------------------------------------------------------
# WsFeedRunner multi-filter subscribe / frame routing / reconnect backfill
# ---------------------------------------------------------------------------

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


class _StopFeed(Exception):
    pass


def _install_fake_websockets(monkeypatch, fake_ws: FakeWs):
    fake_module = types.SimpleNamespace(connect=lambda url, **kwargs: fake_ws)
    monkeypatch.setitem(sys.modules, "websockets", fake_module)


def _log_frame(sub_id: str, address: str, block_number_hex: str) -> str:
    return json.dumps({
        "jsonrpc": "2.0", "method": "eth_subscription",
        "params": {"subscription": sub_id, "result": {
            "address": address, "topics": ["0xtopic"], "data": "0x", "blockNumber": block_number_hex,
            "transactionHash": "0xtx", "logIndex": "0x0",
        }},
    })


def test_multiple_filters_each_get_own_eth_subscribe_call(monkeypatch):
    """Base filter (V2/V3) + one extra V4 filter -- two eth_subscribe(logs,
    ...) calls over the SAME connection, each with its OWN params, before
    anything else is sent."""
    ack1 = json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0xLOGSUB1"})
    ack2 = json.dumps({"jsonrpc": "2.0", "id": 2, "result": "0xLOGSUB2"})
    fake_ws = FakeWs([ack1, ack2])
    _install_fake_websockets(monkeypatch, fake_ws)

    v4_filter = {"address": [V4_POOL_MANAGER], "topics": [[V4_SWAP_TOPIC], ["0x" + "ab" * 32]]}
    runner = ws_feed_mod.WsFeedRunner(
        ws_url="wss://fake", http_client=object(), watch_addresses=["0xaaa"],
        v4_pool_manager_address=None, topics=["0xv2v3topic"],
        on_log=lambda log, ns: None, on_new_head=None, extra_filters=[v4_filter],
    )
    asyncio.run(runner.run_forever(max_runtime_seconds=0.05))

    subscribe_sends = [json.loads(m) for m in fake_ws.sent if json.loads(m).get("method") == "eth_subscribe"]
    assert len(subscribe_sends) == 2
    assert subscribe_sends[0]["params"][1]["address"] == ["0xaaa"]
    assert subscribe_sends[1]["params"][1] == v4_filter


def test_logs_from_either_filter_reach_on_log(monkeypatch):
    """A log frame whose subscription id matches EITHER the base filter's or
    an extra filter's own ack'd sub_id is routed to on_log identically."""
    ack1 = json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0xBASESUB"})
    ack2 = json.dumps({"jsonrpc": "2.0", "id": 2, "result": "0xV4SUB"})
    frames = [
        ack1, ack2,
        _log_frame("0xBASESUB", "0xaaa", "0x64"),
        _log_frame("0xV4SUB", V4_POOL_MANAGER, "0x65"),
    ]
    fake_ws = FakeWs(frames)
    _install_fake_websockets(monkeypatch, fake_ws)

    class _NullClient:
        def call_raw(self, method, params):
            return {"ok": False, "error": "no network in this test"}

    seen_logs: List[Dict[str, Any]] = []
    v4_filter = {"address": [V4_POOL_MANAGER], "topics": [[V4_SWAP_TOPIC], ["0x" + "ab" * 32]]}
    runner = ws_feed_mod.WsFeedRunner(
        ws_url="wss://fake", http_client=_NullClient(), watch_addresses=["0xaaa"],
        v4_pool_manager_address=None, topics=["0xv2v3topic"],
        on_log=lambda log, ns: seen_logs.append(log), on_new_head=None, extra_filters=[v4_filter],
    )
    asyncio.run(runner.run_forever(max_runtime_seconds=0.05))

    assert runner.logs_message_count == 2
    assert {log["address"] for log in seen_logs} == {"0xaaa", V4_POOL_MANAGER}


def test_reconnect_backfill_calls_eth_getlogs_once_per_filter(monkeypatch):
    """R19-RU: the reconnect-path getLogs backfill must apply EVERY filter
    (base + extra_filters), not just the base one -- a real disconnect could
    have missed events on EITHER the V2/V3 or the V4 filter."""
    ack1 = json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0xBASESUB"})
    ack2 = json.dumps({"jsonrpc": "2.0", "id": 2, "result": "0xV4SUB"})
    frames = [ack1, ack2, _log_frame("0xBASESUB", "0xaaa", "0x64")]  # then _StopFeed
    fake_ws = FakeWs(frames)
    _install_fake_websockets(monkeypatch, fake_ws)

    class _RecordingClient:
        def __init__(self):
            self.get_logs_calls: List[Dict[str, Any]] = []

        def call_raw(self, method, params):
            if method == "eth_blockNumber":
                return {"ok": True, "result": hex(999)}
            if method == "eth_getLogs":
                self.get_logs_calls.append(params[0])
                return {"ok": True, "result": []}
            return {"ok": False, "error": f"unexpected method {method}"}

    client = _RecordingClient()
    v4_filter = {"address": [V4_POOL_MANAGER], "topics": [[V4_SWAP_TOPIC], ["0x" + "ab" * 32]]}
    runner = ws_feed_mod.WsFeedRunner(
        ws_url="wss://fake", http_client=client, watch_addresses=["0xaaa"],
        v4_pool_manager_address=None, topics=["0xv2v3topic"],
        on_log=lambda log, ns: None, on_new_head=None, extra_filters=[v4_filter],
    )
    asyncio.run(runner.run_forever(max_runtime_seconds=0.05))

    assert len(client.get_logs_calls) == 2
    addresses_used = [c["address"] for c in client.get_logs_calls]
    assert ["0xaaa"] in addresses_used
    assert [V4_POOL_MANAGER] in addresses_used
    assert runner.reconnect_backfills_ok >= 1


def test_reconnect_backfill_fails_whole_attempt_if_any_filter_fails(monkeypatch):
    """A failure on ANY filter's eth_getLogs call marks the whole backfill
    attempt as failed (ok=False) -- the entire range is retried next time,
    never just the failed filter's share of it (see
    WsFeedRunner._fallback_get_logs_step's own docstring)."""
    ack1 = json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0xBASESUB"})
    ack2 = json.dumps({"jsonrpc": "2.0", "id": 2, "result": "0xV4SUB"})
    frames = [ack1, ack2, _log_frame("0xBASESUB", "0xaaa", "0x64")]
    fake_ws = FakeWs(frames)
    _install_fake_websockets(monkeypatch, fake_ws)

    class _SecondFilterFailsClient:
        def __init__(self):
            self.get_logs_calls = 0

        def call_raw(self, method, params):
            if method == "eth_blockNumber":
                return {"ok": True, "result": hex(999)}
            if method == "eth_getLogs":
                self.get_logs_calls += 1
                if params[0]["address"] == [V4_POOL_MANAGER]:
                    return {"ok": False, "error": "simulated V4 filter failure"}
                return {"ok": True, "result": []}
            return {"ok": False, "error": f"unexpected method {method}"}

    client = _SecondFilterFailsClient()
    v4_filter = {"address": [V4_POOL_MANAGER], "topics": [[V4_SWAP_TOPIC], ["0x" + "ab" * 32]]}
    runner = ws_feed_mod.WsFeedRunner(
        ws_url="wss://fake", http_client=client, watch_addresses=["0xaaa"],
        v4_pool_manager_address=None, topics=["0xv2v3topic"],
        on_log=lambda log, ns: None, on_new_head=None, extra_filters=[v4_filter],
    )
    asyncio.run(runner.run_forever(max_runtime_seconds=0.05))

    assert client.get_logs_calls == 2  # both filters were attempted
    assert runner.reconnect_backfills_failed >= 1
    assert runner.reconnect_backfills_ok == 0
    assert runner.controller.has_unresolved_data_gap is True
