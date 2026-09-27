# TEST_FIXTURE_ONLY
"""
tools/test_shadow_feed_offset_smoke.py -- R18-C6 (audit M4, Q1 review):
zero-network unit tests for tools/shadow/feed_offset_smoke.py's
orchestration -- the standalone smoke tool that runs SeqFeedClient (l2Msg
decode -> tx hashes) and WsFeedRunner (`logs` subscription, REUSED
unmodified) side by side, feeding both into OffsetChecker.

No real websockets connection or Chainstack/RH endpoint is ever touched:
- run_smoke()'s own tests use tiny fake `run_forever()` coroutines.
- The one end-to-end test drives a REAL WsFeedRunner and REAL SeqFeedClient
  against a fake `websockets` module injected into sys.modules (identical
  technique to tools/test_shadow_ws_newheads.py and
  tools/test_shadow_seq_feed.py's own section 5), using the SAME 6 real
  captured frames tools/test_shadow_seq_feed.py already replays.
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
import types
from pathlib import Path
from typing import Any, Dict, List

import pytest

from tools.shadow.feed_offset_smoke import (
    LogExtractStats,
    LogsPushCounter,
    build_summary,
    make_on_log,
    run_smoke,
)
from tools.shadow.seq_feed import SEQUENCE_TO_BLOCK_OFFSET, OffsetChecker, SeqFeedClient
from tools.shadow.ws_feed import WsFeedRunner

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "seqfeed"
FIXTURE_RAW_PATH = FIXTURE_DIR / "rh_seq_feed_raw_2026-09-26T0714Z.jsonl"


def _load_real_captured_lines() -> List[str]:
    return FIXTURE_RAW_PATH.read_text(encoding="utf-8").splitlines()


# ---- 1. LogsPushCounter ----


def test_logs_push_counter_cap_reached():
    counter = LogsPushCounter(max_pushes=3)
    assert counter.cap_reached is False
    counter.bump()
    counter.bump()
    assert counter.cap_reached is False
    counter.bump()
    assert counter.cap_reached is True
    counter.bump()  # bumping past the cap stays "reached", never errors
    assert counter.cap_reached is True


# ---- 2. make_on_log ----


def test_on_log_extracts_and_records_a_well_formed_log():
    checker = OffsetChecker()
    push_counter = LogsPushCounter(max_pushes=1000)
    extract_stats = LogExtractStats()
    on_log = make_on_log(checker, push_counter, extract_stats)

    checker.record_feed(sequence_number=100, tx_hashes=["0xabc"])
    on_log({"blockNumber": "0x64", "transactionHash": "0xabc"}, time.monotonic_ns())

    assert push_counter.count == 1
    assert extract_stats.accepted == 1
    assert extract_stats.unusable == 0
    assert checker.matched == 1  # 0x64 == 100 + SEQUENCE_TO_BLOCK_OFFSET


def test_on_log_counts_malformed_log_as_unusable_not_a_crash():
    checker = OffsetChecker()
    push_counter = LogsPushCounter(max_pushes=1000)
    extract_stats = LogExtractStats()
    on_log = make_on_log(checker, push_counter, extract_stats)

    on_log({"transactionHash": "0xabc"}, time.monotonic_ns())  # missing blockNumber
    on_log({"blockNumber": "0x64"}, time.monotonic_ns())  # missing transactionHash
    on_log({}, time.monotonic_ns())  # missing both

    assert push_counter.count == 3  # every push still counted for the RU cap...
    assert extract_stats.unusable == 3  # ...but none usable for offset checking
    assert extract_stats.accepted == 0
    assert checker.total_checked == 0


# ---- 3. run_smoke orchestration (fully fake run_forever coroutines) ----


class _FakeRunForever:
    """Ticks roughly every `tick_seconds` until either max_runtime_seconds
    elapses (records `completed_normally`) or it's cancelled (records
    `cancelled`) -- enough to exercise run_smoke's timing/cancellation logic
    without a real socket or a slow test."""

    def __init__(self, tick_seconds: float = 0.01) -> None:
        self.tick_seconds = tick_seconds
        self.ticks = 0
        self.cancelled = False
        self.completed_normally = False

    async def run_forever(self, max_runtime_seconds: float) -> None:
        start = time.monotonic()
        try:
            while (time.monotonic() - start) < max_runtime_seconds:
                self.ticks += 1
                await asyncio.sleep(self.tick_seconds)
            self.completed_normally = True
        except asyncio.CancelledError:
            self.cancelled = True
            raise


def test_run_smoke_runs_both_sides_to_completion_when_cap_not_reached():
    seq_fake = _FakeRunForever()
    logs_fake = _FakeRunForever()
    push_counter = LogsPushCounter(max_pushes=1_000_000)  # effectively never reached

    asyncio.run(
        run_smoke(
            seq_client=seq_fake,  # type: ignore[arg-type]
            logs_runner=logs_fake,  # type: ignore[arg-type]
            push_counter=push_counter,
            max_runtime_seconds=0.15,
            poll_interval_seconds=0.01,
        )
    )

    assert seq_fake.completed_normally is True
    assert seq_fake.cancelled is False
    assert logs_fake.completed_normally is True
    assert logs_fake.cancelled is False


def test_run_smoke_cancels_only_the_logs_side_once_push_cap_is_reached():
    seq_fake = _FakeRunForever()
    logs_fake = _FakeRunForever()
    push_counter = LogsPushCounter(max_pushes=1)
    push_counter.bump()  # cap already reached before run_smoke even starts

    asyncio.run(
        run_smoke(
            seq_client=seq_fake,  # type: ignore[arg-type]
            logs_runner=logs_fake,  # type: ignore[arg-type]
            push_counter=push_counter,
            max_runtime_seconds=0.15,
            poll_interval_seconds=0.01,
        )
    )

    # The logs side must have been cancelled EARLY (well before the full
    # 0.15s deadline), while the free feed side runs to completion.
    assert logs_fake.cancelled is True
    assert logs_fake.completed_normally is False
    assert logs_fake.ticks < 10  # cancelled within a couple of poll intervals
    assert seq_fake.completed_normally is True
    assert seq_fake.cancelled is False
    assert seq_fake.ticks >= 10  # ran for (close to) the full 0.15s at 0.01s/tick


# ---- 4. build_summary shape + alignment_ok threshold ----


class _StatsStub:
    def __init__(self, d: Dict[str, Any]) -> None:
        self._d = d

    def as_dict(self) -> Dict[str, Any]:
        return dict(self._d)


class _SeqClientStub:
    def __init__(self, stats: Dict[str, Any]) -> None:
        self.stats = _StatsStub(stats)


class _LogsRunnerStub:
    def __init__(self, message_counts: Dict[str, int]) -> None:
        self._message_counts = message_counts

    @property
    def message_counts(self) -> Dict[str, int]:
        return dict(self._message_counts)


def _build_summary_with_n_matches(n_matched: int, n_mismatched: int) -> Dict[str, Any]:
    checker = OffsetChecker()
    for i in range(n_matched):
        tx = f"0x{i:064x}"
        checker.record_feed(sequence_number=i, tx_hashes=[tx])
        checker.record_log(block_number=i + SEQUENCE_TO_BLOCK_OFFSET, tx_hash=tx)
    for j in range(n_mismatched):
        tx = f"0xbad{j:061x}"
        seq = 10_000 + j
        checker.record_feed(sequence_number=seq, tx_hashes=[tx])
        checker.record_log(block_number=seq + SEQUENCE_TO_BLOCK_OFFSET + 7, tx_hash=tx)

    return build_summary(
        offset_checker=checker,
        seq_client=_SeqClientStub({"messages_received": 42}),  # type: ignore[arg-type]
        logs_runner=_LogsRunnerStub({"logs": 42, "newHeads": 0}),  # type: ignore[arg-type]
        extract_stats=LogExtractStats(),
        push_counter=LogsPushCounter(max_pushes=6000),
        minutes=10.0,
        max_log_pushes=6000,
    )


def test_build_summary_shape():
    summary = _build_summary_with_n_matches(5, 0)
    for key in (
        "minutes_requested", "max_log_pushes", "offset_check", "alignment_rate_pct",
        "alignment_ok", "seq_feed_stats", "logs_message_counts", "logs_push_cap_reached",
        "log_extract_stats",
    ):
        assert key in summary
    assert summary["seq_feed_stats"] == {"messages_received": 42}
    assert summary["logs_message_counts"] == {"logs": 42, "newHeads": 0}


def test_build_summary_alignment_ok_true_when_above_99_percent():
    # 199 matched, 1 mismatched -> 99.5% alignment, above the 99% bar.
    summary = _build_summary_with_n_matches(199, 1)
    assert summary["offset_check"]["total_checked"] == 200
    assert summary["alignment_rate_pct"] == pytest.approx(99.5)
    assert summary["alignment_ok"] is True


def test_build_summary_alignment_ok_false_when_below_99_percent_or_alert():
    # 90 matched, 10 mismatched -> 90% alignment, below the bar AND alert.
    summary = _build_summary_with_n_matches(90, 10)
    assert summary["alignment_rate_pct"] == pytest.approx(90.0)
    assert summary["alignment_ok"] is False
    assert summary["offset_check"]["alert"] is True


def test_build_summary_alignment_ok_false_with_zero_samples():
    summary = _build_summary_with_n_matches(0, 0)
    assert summary["offset_check"]["total_checked"] == 0
    assert summary["alignment_ok"] is False  # 0.0 alignment_rate never clears the 99% bar


# ---- 5. end-to-end (real SeqFeedClient + real WsFeedRunner, fake websockets only) ----


class _StopFeed(Exception):
    pass


class _FakeWs:
    def __init__(self, scripted_recvs: List[str]) -> None:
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


class _NullHttpClient:
    def call_raw(self, method, params):
        return {"ok": False, "error": "no network in this test"}


def _install_fake_websockets(monkeypatch, fake_ws: _FakeWs) -> None:
    # **kwargs absorbs ping_interval/ping_timeout (tools/shadow/ws_feed.py's
    # PING_INTERVAL_SECONDS/PING_TIMEOUT_SECONDS, passed explicitly to
    # websockets.connect() by WsFeedRunner) and additional_headers
    # (tools/shadow/seq_feed.py's own websockets.connect() call) alike, so
    # this one fake stub works for whichever real caller uses it in a given
    # test without needing to track every real connect()'s current kwargs.
    fake_module = types.SimpleNamespace(connect=lambda url, **kwargs: fake_ws)
    monkeypatch.setitem(sys.modules, "websockets", fake_module)


def _log_frame(sub_id: str, block_number_hex: str, tx_hash: str) -> str:
    return json.dumps({
        "jsonrpc": "2.0", "method": "eth_subscription",
        "params": {"subscription": sub_id, "result": {
            "address": "0xaaa", "topics": ["0xtopic"], "data": "0x",
            "blockNumber": block_number_hex, "transactionHash": tx_hash, "logIndex": "0x0",
        }},
    })


def test_end_to_end_real_capture_tx_hashes_matched_against_fake_logs(monkeypatch):
    """Decodes the real 6-frame capture through a REAL SeqFeedClient (via
    on_tx_hashes), and separately drives a REAL WsFeedRunner over a fake WS
    socket whose scripted `logs` pushes report each of those SAME real tx
    hashes at block_number = sequence_number + SEQUENCE_TO_BLOCK_OFFSET --
    proving feed_offset_smoke's own wiring (make_on_log + OffsetChecker)
    correctly threads real decoded data through the exact classes/callbacks
    the smoke tool assembles, with zero network in the test."""
    checker = OffsetChecker()
    seq_client = SeqFeedClient(on_block=lambda b, ns: None, on_tx_hashes=checker.record_feed)
    for raw in _load_real_captured_lines():
        seq_client._handle_frame(raw)

    pending = dict(checker._feed_pending)  # tx_hash -> sequence_number, all still unmatched
    assert len(pending) > 0

    ack_logs = json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0xLOGSUB"})
    log_frames = [
        _log_frame("0xLOGSUB", hex(seq + SEQUENCE_TO_BLOCK_OFFSET), tx_hash)
        for tx_hash, seq in pending.items()
    ]
    fake_ws = _FakeWs([ack_logs, *log_frames])
    _install_fake_websockets(monkeypatch, fake_ws)

    push_counter = LogsPushCounter(max_pushes=1_000_000)
    extract_stats = LogExtractStats()
    on_log = make_on_log(checker, push_counter, extract_stats)

    logs_runner = WsFeedRunner(
        ws_url="wss://fake", http_client=_NullHttpClient(), watch_addresses=["0xaaa"],
        v4_pool_manager_address=None, topics=["0xtopic"], on_log=on_log,
    )
    asyncio.run(logs_runner.run_forever(max_runtime_seconds=0.1))

    assert extract_stats.accepted == len(pending)
    assert extract_stats.unusable == 0
    assert checker.matched == len(pending)
    assert checker.mismatched == 0
    assert checker.summary()["alignment_rate"] == 1.0
    assert checker.alert is False
