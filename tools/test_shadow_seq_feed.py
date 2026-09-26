# TEST_FIXTURE_ONLY
"""
tools/test_shadow_seq_feed.py -- R17-SHADOW-FEEDCLOCK: zero-network unit
tests for tools/shadow/seq_feed.py.

Real-data tests (sections 1-3 below) replay tools/fixtures/seqfeed/
rh_seq_feed_raw_2026-09-26T0714Z.jsonl -- 6 RAW, UNMODIFIED WS text frames
captured live from wss://feed.mainnet.chain.robinhood.com/ on the Ohio VPS,
2026-09-26T07:14:20Z (see tools/fixtures/seqfeed/capture_meta.json for the
full capture record). No frame content, sequence number, or timestamp in
that fixture is synthesized -- this file only ever selects SUBSETS of the
real captured lines (e.g. the gap test below drops one already-captured
real frame rather than inventing a new one).

Sections 4+ use small hand-built dicts to exercise error/edge paths
(malformed JSON, missing sequenceNumber, unexpected version, a real
websockets-shaped disconnect/reconnect) that the 4-second real capture
above never happened to contain -- these are clearly synthetic control-flow
probes, not claims about real chain data, and are never asserted to be
"real" anywhere in this file.
"""
from __future__ import annotations

import asyncio
import json
import sys
import types
from pathlib import Path
from typing import List, Tuple

import pytest

import tools.shadow.seq_feed as seq_feed_mod
from tools.shadow.seq_feed import SeqFeedClient, SEQUENCE_TO_BLOCK_OFFSET

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "seqfeed"
FIXTURE_RAW_PATH = FIXTURE_DIR / "rh_seq_feed_raw_2026-09-26T0714Z.jsonl"


def _load_real_captured_lines() -> List[str]:
    lines = FIXTURE_RAW_PATH.read_text(encoding="utf-8").splitlines()
    assert lines, f"fixture is empty: {FIXTURE_RAW_PATH}"
    return lines


# ---- 1. offset constant, on real captured data ----

def test_sequence_to_block_offset_is_zero():
    # See seq_feed.py's SEQUENCE_TO_BLOCK_OFFSET docstring for the evidence
    # trail (content-based calibration in RH_FEED_LATENCY_R15_CORRECTION.json
    # + this task's own live eth_blockNumber sanity check, both real).
    assert SEQUENCE_TO_BLOCK_OFFSET == 0


def test_real_capture_replays_to_expected_block_numbers():
    """Every message in the real 6-frame capture is delivered, in order,
    with block_number == its own real sequenceNumber (offset 0) -- the
    capture happened to be gap-free (consecutive sequence numbers), so this
    also exercises the zero-gap path."""
    delivered: List[Tuple[int, int]] = []
    client = SeqFeedClient(on_block=lambda b, ns: delivered.append((b, ns)))

    for raw in _load_real_captured_lines():
        client._handle_frame(raw)

    expected_sequence_numbers = [72896474, 72896475, 72896476, 72896477, 72896478, 72896479]
    assert [b for b, _ in delivered] == expected_sequence_numbers
    assert client.stats.messages_received == 6
    assert client.stats.blocks_delivered == 6
    assert client.stats.parse_errors == 0
    assert client.stats.gaps_detected == 0
    assert client.stats.missing_sequence_count == 0
    assert client.stats.last_sequence_number == 72896479


def test_real_capture_gap_detection_using_a_dropped_real_frame():
    """Same real fixture, but line index 3 (real sequenceNumber 72896477) is
    OMITTED before replay -- simulates one missed WS frame using only
    already-captured real messages (no invented sequence number)."""
    lines = _load_real_captured_lines()
    assert len(lines) == 6
    lines_with_one_dropped = [lines[0], lines[1], lines[2], lines[4], lines[5]]

    delivered: List[Tuple[int, int]] = []
    client = SeqFeedClient(on_block=lambda b, ns: delivered.append((b, ns)))
    for raw in lines_with_one_dropped:
        client._handle_frame(raw)

    assert [b for b, _ in delivered] == [72896474, 72896475, 72896476, 72896478, 72896479]
    assert client.stats.messages_received == 5
    assert client.stats.gaps_detected == 1
    assert client.stats.missing_sequence_count == 1  # exactly 72896477 missing


# ---- 2. header.blockNumber is NOT used (regression guard) ----

def test_header_block_number_field_is_never_used_as_the_block_number():
    """tools/fixtures/seqfeed/capture_meta.json records header.blockNumber as
    a constant 26060062 across all 6 real messages, unrelated in magnitude to
    the real chain height at capture time (~72.9M) -- this asserts seq_feed
    never accidentally reads it."""
    delivered: List[Tuple[int, int]] = []
    client = SeqFeedClient(on_block=lambda b, ns: delivered.append((b, ns)))
    for raw in _load_real_captured_lines():
        client._handle_frame(raw)
    assert 26060062 not in [b for b, _ in delivered]


# ---- 3. capture_meta.json stays consistent with the fixture it describes ----

def test_capture_meta_matches_fixture_file():
    meta = json.loads((FIXTURE_DIR / "capture_meta.json").read_text(encoding="utf-8"))
    lines = _load_real_captured_lines()
    assert meta["n_frames_captured"] == len(lines)
    seqs = []
    for raw in lines:
        env = json.loads(raw)
        for m in env["messages"]:
            seqs.append(m["sequenceNumber"])
    assert seqs == meta["sequence_numbers_observed"]
    assert meta["sequence_numbers_are_consecutive"] is True
    assert seqs == sorted(seqs)
    assert len(set(seqs)) == len(seqs)


# ---- 4. synthetic control-flow probes (explicitly NOT real data) ----

def test_malformed_json_frame_counts_as_parse_error_not_a_crash():
    delivered = []
    client = SeqFeedClient(on_block=lambda b, ns: delivered.append((b, ns)))
    client._handle_frame("{not valid json")
    assert client.stats.parse_errors == 1
    assert delivered == []


def test_missing_sequence_number_counts_as_parse_error():
    delivered = []
    client = SeqFeedClient(on_block=lambda b, ns: delivered.append((b, ns)))
    # Hand-built minimal envelope shape for this one edge case -- not a real
    # capture, never asserted to be one.
    client._handle_frame(json.dumps({"version": 1, "messages": [{"message": {}}]}))
    assert client.stats.parse_errors == 1
    assert delivered == []


def test_unexpected_version_is_counted_but_does_not_block_delivery():
    delivered = []
    client = SeqFeedClient(on_block=lambda b, ns: delivered.append((b, ns)))
    client._handle_frame(json.dumps({"version": 99, "messages": [{"sequenceNumber": 111}]}))
    assert client.stats.unexpected_version_count == 1
    assert delivered == [(111, delivered[0][1])]  # still delivered as block_number=111 (offset 0)
    assert client.stats.parse_errors == 0


def test_non_list_messages_field_counts_as_parse_error():
    delivered = []
    client = SeqFeedClient(on_block=lambda b, ns: delivered.append((b, ns)))
    client._handle_frame(json.dumps({"version": 1, "messages": "not-a-list"}))
    assert client.stats.parse_errors == 1
    assert delivered == []


# ---- 5. asyncio driver: reconnect / backoff / >5s disconnect logging ----
# Fakes the `websockets` module (same technique as
# tools/test_shadow_ws_newheads.py) so no socket is ever touched.

class _StopFeed(Exception):
    pass


class FakeWs:
    def __init__(self, scripted_recvs, raise_on_connect: bool = False):
        self._recvs = list(scripted_recvs)
        self.raise_on_connect = raise_on_connect

    async def recv(self) -> str:
        if not self._recvs:
            raise _StopFeed()
        return self._recvs.pop(0)

    async def __aenter__(self):
        if self.raise_on_connect:
            raise ConnectionRefusedError("synthetic connect failure for backoff-path test")
        return self

    async def __aexit__(self, *exc):
        return False


def _install_fake_websockets(monkeypatch, connect_fn):
    fake_module = types.SimpleNamespace(connect=connect_fn)
    monkeypatch.setitem(sys.modules, "websockets", fake_module)


def test_run_forever_delivers_real_captured_frames_over_fake_socket(monkeypatch):
    lines = _load_real_captured_lines()
    delivered = []
    client = SeqFeedClient(on_block=lambda b, ns: delivered.append(b))

    fake_ws = FakeWs(lines)
    _install_fake_websockets(monkeypatch, lambda url, **kw: fake_ws)

    async def _run():
        await client.run_forever(max_runtime_seconds=0.3)

    asyncio.run(_run())
    assert delivered == [72896474, 72896475, 72896476, 72896477, 72896478, 72896479]


def test_run_forever_counts_reconnects_and_logs_long_disconnect(monkeypatch, capsys):
    import time as time_mod

    client = SeqFeedClient(on_block=lambda b, ns: None, long_disconnect_seconds=5.0)
    # Pretend the last successful message was 10s ago (real elapsed-time
    # arithmetic, just seeded in the past) so the very first connect
    # failure already exceeds long_disconnect_seconds -- deterministic,
    # without needing the test itself to sleep past the 5s threshold.
    client._last_message_monotonic = time_mod.monotonic() - 10.0

    call_count = {"n": 0}

    def _connect(url, **kw):
        call_count["n"] += 1
        return FakeWs([], raise_on_connect=True)

    _install_fake_websockets(monkeypatch, _connect)

    async def _run():
        # One failed attempt logs immediately, then sleeps a 1.0s backoff
        # (real time) before the outer deadline (0.2s) is re-checked and the
        # loop exits -- bounded to ~1s wall time, not the 30s backoff cap.
        await client.run_forever(max_runtime_seconds=0.2)

    asyncio.run(_run())
    assert call_count["n"] >= 1
    assert client.stats.long_disconnects_gt_5s >= 1
    err = capsys.readouterr().err
    assert "seq_feed" in err and "disconnected" in err
