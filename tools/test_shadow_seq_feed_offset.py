# TEST_FIXTURE_ONLY
"""
tools/test_shadow_seq_feed_offset.py -- R18-C6 (audit M4): zero-network unit
tests for the l2Msg decode + OffsetChecker + reconnect/parse-error-
classification additions to tools/shadow/seq_feed.py.

Real-data tests (section 1) replay tools/fixtures/seqfeed/
rh_seq_feed_raw_2026-09-26T0714Z.jsonl -- the SAME 6 raw, unmodified WS text
frames tools/test_shadow_seq_feed.py already uses (see that file's and
tools/fixtures/seqfeed/capture_meta.json's docstrings for the full capture
record). These frames have NO independently-known-correct tx hash or block
number recorded anywhere (capture_meta.json only records sequence numbers,
header.blockNumber, and the live eth_blockNumber sanity check -- no
per-transaction ground truth), so section 1 can only assert decode
STRUCTURE and DETERMINISM against real bytes, not "this hash is correct" --
live cross-verification against Chainstack `logs` (the actual purpose of
OffsetChecker) is still pending an Ohio run and is NOT claimed here. See the
R18-C6 PR description for what remains to verify live.

Sections 2-5 use small hand-built dicts/values to exercise OffsetChecker's
matching logic, malformed-l2Msg decode-error paths, the confirm-only frame
type, and the parse-error-reason/connect-reset control flow -- all clearly
synthetic control-flow probes (following the same convention as
tools/test_shadow_seq_feed.py's own section 4+), never asserted to be real
chain data.
"""
from __future__ import annotations

import asyncio
import base64
import json
import struct
import sys
import types
from pathlib import Path
from typing import List

import pytest

from tools.shadow.seq_feed import (
    SEQUENCE_TO_BLOCK_OFFSET,
    L2_MSG_KIND_BATCH,
    L2_MSG_KIND_SIGNED_TX,
    OffsetChecker,
    SeqFeedClient,
    decode_l2_msg_tx_hashes,
)

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "seqfeed"
FIXTURE_RAW_PATH = FIXTURE_DIR / "rh_seq_feed_raw_2026-09-26T0714Z.jsonl"

# Real, per-frame segment counts inside each frame's real l2Msg batch,
# independently confirmed by manually walking the real base64-decoded bytes
# with the same 8-byte-length-prefixed framing this module implements (see
# PR description). Not invented: this is what the real captured bytes
# contain.
EXPECTED_SEGMENT_COUNTS = [5, 2, 8, 4, 5, 6]


def _load_real_captured_lines() -> List[str]:
    lines = FIXTURE_RAW_PATH.read_text(encoding="utf-8").splitlines()
    assert lines, f"fixture is empty: {FIXTURE_RAW_PATH}"
    return lines


# ---- 1. l2Msg decode against the real captured fixture ----


def test_real_capture_l2msg_decodes_cleanly_with_expected_segment_counts():
    lines = _load_real_captured_lines()
    assert len(lines) == 6
    for line, expected_count in zip(lines, EXPECTED_SEGMENT_COUNTS):
        env = json.loads(line)
        assert len(env["messages"]) == 1
        l2msg_b64 = env["messages"][0]["message"]["message"]["l2Msg"]
        result = decode_l2_msg_tx_hashes(l2msg_b64)
        assert result.ok, f"unexpected decode_error: {result.decode_error}"
        assert result.unsupported_kinds == {}, "real capture is expected to be pure batch-of-signed-tx"
        assert result.kind_counts.get(L2_MSG_KIND_BATCH) == 1
        assert result.kind_counts.get(L2_MSG_KIND_SIGNED_TX) == expected_count
        assert len(result.tx_hashes) == expected_count


def test_real_capture_tx_hashes_are_well_formed_and_unique_within_each_frame():
    lines = _load_real_captured_lines()
    for line in lines:
        env = json.loads(line)
        l2msg_b64 = env["messages"][0]["message"]["message"]["l2Msg"]
        result = decode_l2_msg_tx_hashes(l2msg_b64)
        for h in result.tx_hashes:
            assert h.startswith("0x")
            assert len(h) == 66  # "0x" + 64 hex chars (32-byte keccak256 digest)
            int(h, 16)  # must be valid hex
        assert len(set(result.tx_hashes)) == len(result.tx_hashes), "no duplicate tx hashes within one frame"


def test_real_capture_decode_is_deterministic():
    """Same real l2Msg bytes must decode to the exact same tx hashes every
    time -- decode_l2_msg_tx_hashes is pure (no randomness, no I/O)."""
    lines = _load_real_captured_lines()
    l2msg_b64 = json.loads(lines[0])["messages"][0]["message"]["message"]["l2Msg"]
    first = decode_l2_msg_tx_hashes(l2msg_b64)
    second = decode_l2_msg_tx_hashes(l2msg_b64)
    assert first.tx_hashes == second.tx_hashes
    assert first.tx_hashes  # non-empty, i.e. this is actually exercising the hash path


def test_real_capture_all_frames_have_no_trailing_garbage_bytes():
    """A batch that failed to cleanly consume every byte would surface as a
    decode_error (see _decode_l2_message_bytes' offset != len(body) check
    via the truncation ValueError paths) -- assert that never happens on the
    real capture, i.e. the 8-byte-length-prefixed framing hypothesis fits
    the real bytes exactly, not approximately."""
    lines = _load_real_captured_lines()
    for line in lines:
        env = json.loads(line)
        l2msg_b64 = env["messages"][0]["message"]["message"]["l2Msg"]
        result = decode_l2_msg_tx_hashes(l2msg_b64)
        assert result.decode_error is None


# ---- 2. OffsetChecker: matching, mismatch, alert threshold, eviction ----


def test_offset_checker_matches_feed_then_log():
    checker = OffsetChecker()
    emitted = checker.record_feed(sequence_number=1000, tx_hashes=["0xAAAA"])
    assert emitted == []  # nothing to match yet
    record = checker.record_log(block_number=1000 + SEQUENCE_TO_BLOCK_OFFSET, tx_hash="0xaaaa")
    assert record is not None
    assert record["matched"] is True
    assert record["sequence_number"] == 1000
    assert record["observed_offset"] == SEQUENCE_TO_BLOCK_OFFSET
    assert checker.matched == 1
    assert checker.mismatched == 0
    assert checker.alert is False


def test_offset_checker_matches_log_then_feed():
    """Order-independence: a log can arrive before its feed record."""
    checker = OffsetChecker()
    assert checker.record_log(block_number=2000 + SEQUENCE_TO_BLOCK_OFFSET, tx_hash="0xbbbb") is None
    emitted = checker.record_feed(sequence_number=2000, tx_hashes=["0xBBBB"])
    assert len(emitted) == 1
    assert emitted[0]["matched"] is True
    assert checker.matched == 1


def test_offset_checker_detects_mismatch_and_raises_alert():
    checker = OffsetChecker(mismatch_alert_threshold=0.01)
    checker.record_feed(sequence_number=3000, tx_hashes=["0xcccc"])
    record = checker.record_log(block_number=3000 + SEQUENCE_TO_BLOCK_OFFSET + 1, tx_hash="0xcccc")
    assert record["matched"] is False
    assert record["observed_offset"] == SEQUENCE_TO_BLOCK_OFFSET + 1
    assert checker.mismatched == 1
    assert checker.matched == 0
    assert checker.mismatch_rate == 1.0
    assert checker.alert is True  # 100% mismatch rate > 1% threshold


def test_offset_checker_alert_false_below_one_percent_true_above():
    checker = OffsetChecker(mismatch_alert_threshold=0.01)
    # 149 matches + 1 mismatch = 150 total, ~0.67% mismatch rate -> below threshold.
    for i in range(149):
        tx = f"0x{i:064x}"
        checker.record_feed(sequence_number=i, tx_hashes=[tx])
        checker.record_log(block_number=i + SEQUENCE_TO_BLOCK_OFFSET, tx_hash=tx)
    bad_tx = f"0x{9999:064x}"
    checker.record_feed(sequence_number=9999, tx_hashes=[bad_tx])
    checker.record_log(block_number=9999 + SEQUENCE_TO_BLOCK_OFFSET + 5, tx_hash=bad_tx)
    assert checker.total_checked == 150
    assert checker.mismatched == 1
    assert checker.mismatch_rate == pytest.approx(1 / 150)
    assert checker.mismatch_rate < 0.01
    assert checker.alert is False

    # Two more mismatches: 3/152 ~= 1.97% -> clearly over the 1% threshold.
    for j, seq in enumerate((8888, 7777)):
        bad_tx_n = f"0x{seq:064x}"
        checker.record_feed(sequence_number=seq, tx_hashes=[bad_tx_n])
        checker.record_log(block_number=seq + SEQUENCE_TO_BLOCK_OFFSET + 5, tx_hash=bad_tx_n)
    assert checker.mismatched == 3
    assert checker.total_checked == 152
    assert checker.mismatch_rate == pytest.approx(3 / 152)
    assert checker.mismatch_rate > 0.01
    assert checker.alert is True


def test_offset_checker_case_insensitive_tx_hash_matching():
    checker = OffsetChecker()
    checker.record_feed(sequence_number=42, tx_hashes=["0xDEADBEEF"])
    record = checker.record_log(block_number=42 + SEQUENCE_TO_BLOCK_OFFSET, tx_hash="0xdeadbeef")
    assert record is not None and record["matched"] is True


def test_offset_checker_evicts_stale_unmatched_entries():
    checker = OffsetChecker(max_pending=2)
    # 3 feed-only entries with a max_pending of 2 -> the oldest is evicted as unmatched_feed.
    checker.record_feed(sequence_number=1, tx_hashes=["0x1"])
    checker.record_feed(sequence_number=2, tx_hashes=["0x2"])
    checker.record_feed(sequence_number=3, tx_hashes=["0x3"])
    assert checker.unmatched_feed == 1
    assert checker.summary()["pending_feed"] == 2


def test_offset_checker_writes_jsonl(tmp_path):
    out_path = tmp_path / "feed_offset_check.jsonl"
    checker = OffsetChecker(jsonl_path=out_path)
    checker.record_feed(sequence_number=55, tx_hashes=["0xfeed"])
    checker.record_log(block_number=55 + SEQUENCE_TO_BLOCK_OFFSET, tx_hash="0xfeed")
    assert out_path.exists()
    lines = out_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    row = json.loads(lines[0])
    assert row["tx_hash"] == "0xfeed"
    assert row["matched"] is True


def test_offset_checker_records_are_bounded_not_unbounded_growth():
    """Q1 review fix: OffsetChecker.records must not grow without bound over
    a long-running process -- only the last `max_in_memory_records` (default
    1000) are kept in memory; the JSONL file (test_offset_checker_writes_jsonl
    above) is the durable, complete record. Counters and the offset
    histogram must still reflect EVERY emitted record, not just the ones
    still held in memory."""
    checker = OffsetChecker(max_in_memory_records=10)
    for i in range(50):
        tx = f"0x{i:064x}"
        checker.record_feed(sequence_number=i, tx_hashes=[tx])
        checker.record_log(block_number=i + SEQUENCE_TO_BLOCK_OFFSET, tx_hash=tx)

    assert len(checker.records) == 10  # bounded, not 50
    assert checker.matched == 50  # counters unaffected by the bound
    assert checker.total_checked == 50
    assert checker.summary()["in_memory_records_kept"] == 10
    # The most recent record kept must be the last one emitted (a deque with
    # maxlen drops from the LEFT, i.e. oldest first).
    assert checker.records[-1]["tx_hash"] == f"0x{49:064x}"


def test_offset_checker_default_bound_is_1000():
    checker = OffsetChecker()
    for i in range(1200):
        tx = f"0x{i:064x}"
        checker.record_feed(sequence_number=i, tx_hashes=[tx])
        checker.record_log(block_number=i + SEQUENCE_TO_BLOCK_OFFSET, tx_hash=tx)
    assert len(checker.records) == 1000
    assert checker.matched == 1200


def test_offset_checker_observed_offset_histogram_survives_record_eviction():
    """The histogram is independent of the bounded `records` deque, so it
    stays complete even once old records have been dropped from memory."""
    checker = OffsetChecker(max_in_memory_records=5)
    for i in range(20):
        tx = f"0x{i:064x}"
        checker.record_feed(sequence_number=i, tx_hashes=[tx])
        checker.record_log(block_number=i + SEQUENCE_TO_BLOCK_OFFSET, tx_hash=tx)
    assert len(checker.records) == 5
    assert checker.observed_offset_histogram == {SEQUENCE_TO_BLOCK_OFFSET: 20}
    assert checker.summary()["observed_offset_histogram"] == {str(SEQUENCE_TO_BLOCK_OFFSET): 20}


def test_offset_checker_summary_shape():
    checker = OffsetChecker()
    checker.record_feed(sequence_number=1, tx_hashes=["0xa"])
    checker.record_log(block_number=1 + SEQUENCE_TO_BLOCK_OFFSET, tx_hash="0xa")
    summary = checker.summary()
    for key in (
        "matched", "mismatched", "unmatched_feed", "unmatched_log", "unmatched",
        "total_checked", "mismatch_rate", "alignment_rate", "alert", "pending_feed", "pending_log",
        "observed_offset_histogram", "in_memory_records_kept",
    ):
        assert key in summary


# ---- 3. SeqFeedClient wired to on_tx_hashes, end-to-end on real capture ----


def test_seq_feed_client_on_tx_hashes_wiring_on_real_capture_feeds_offset_checker():
    """End-to-end (still zero network): SeqFeedClient decodes each real
    frame's l2Msg and forwards tx hashes to OffsetChecker.record_feed, which
    is then matched against a hand-built (synthetic control-flow only)
    'logs' feed asserting SEQUENCE_TO_BLOCK_OFFSET holds for every real
    decoded tx hash -- exercising the full wiring without inventing chain
    data (the tx hashes themselves are the real decoded ones; only the
    'blockNumber' they're checked against is derived FROM the real
    sequence number, i.e. this proves internal consistency/wiring, not a
    live cross-check against actual Chainstack logs, which remains
    pending)."""
    checker = OffsetChecker()
    client = SeqFeedClient(on_block=lambda b, ns: None, on_tx_hashes=checker.record_feed)

    for raw in _load_real_captured_lines():
        client._handle_frame(raw)

    assert client.stats.l2msg_decode_errors == 0
    total_real_tx_hashes = sum(EXPECTED_SEGMENT_COUNTS)
    assert len(checker._feed_pending) == total_real_tx_hashes

    # Now feed matching "logs" (block_number derived from each pending
    # entry's own sequence_number + offset) -- proves OffsetChecker
    # correctly threads the real per-tx hashes through end to end.
    for tx_hash, seq in list(checker._feed_pending.items()):
        checker.record_log(block_number=seq + SEQUENCE_TO_BLOCK_OFFSET, tx_hash=tx_hash)

    assert checker.matched == total_real_tx_hashes
    assert checker.mismatched == 0
    assert checker.alert is False


# ---- 4. malformed l2Msg decode-error paths (synthetic control-flow only) ----


def test_decode_l2_msg_invalid_base64_reports_decode_error():
    result = decode_l2_msg_tx_hashes("not-valid-base64!!!")
    assert result.decode_error is not None
    assert result.tx_hashes == []


def test_decode_l2_msg_empty_payload_reports_decode_error():
    result = decode_l2_msg_tx_hashes(base64.b64encode(b"").decode("ascii"))
    assert result.decode_error is not None


def test_decode_l2_msg_truncated_batch_segment_reports_decode_error():
    # kind byte 3 (batch) + an 8-byte length prefix claiming 100 bytes, but
    # only 2 bytes actually follow -- a synthetic truncation probe.
    payload = bytes([3]) + struct.pack(">Q", 100) + b"\x04\x02"
    result = decode_l2_msg_tx_hashes(base64.b64encode(payload).decode("ascii"))
    assert result.decode_error is not None
    assert "truncated" in result.decode_error.lower() or "Truncated" in result.decode_error


def test_decode_l2_msg_unsupported_kind_is_counted_not_hashed():
    # kind byte 5 = heartbeat: a real, documented, non-tx-bearing kind --
    # must be reported via unsupported_kinds, not silently dropped nor
    # (worse) hashed as if it were a real signed tx.
    payload = bytes([5])
    result = decode_l2_msg_tx_hashes(base64.b64encode(payload).decode("ascii"))
    assert result.ok
    assert result.tx_hashes == []
    assert result.unsupported_kinds == {5: 1}


def test_decode_l2_msg_signed_tx_hash_matches_manual_keccak(monkeypatch):
    """Sanity-checks the hashing rule itself (tx_hash = keccak256(raw tx
    bytes) after stripping the 1-byte L2 message kind) against a
    hand-built, clearly-synthetic byte string -- not a claim about any real
    transaction."""
    from Crypto.Hash import keccak

    fake_raw_tx_bytes = b"\x02" + b"\xab" * 40  # synthetic "typed-tx-shaped" bytes
    payload = bytes([L2_MSG_KIND_SIGNED_TX]) + fake_raw_tx_bytes
    result = decode_l2_msg_tx_hashes(base64.b64encode(payload).decode("ascii"))
    assert result.ok
    k = keccak.new(digest_bits=256)
    k.update(fake_raw_tx_bytes)
    expected = "0x" + k.digest().hex()
    assert result.tx_hashes == [expected]


def test_decode_l2_msg_recurses_nested_batches():
    """A batch containing a nested batch containing a signed tx -- the
    dispatch's spec says batches CAN nest even though the real 4-second
    capture never happened to contain one; synthetic construction only."""
    fake_raw_tx_bytes = b"\x02\xff\xee"
    inner_signed_tx_segment = bytes([L2_MSG_KIND_SIGNED_TX]) + fake_raw_tx_bytes
    inner_batch_payload = bytes([L2_MSG_KIND_BATCH]) + struct.pack(">Q", len(inner_signed_tx_segment)) + inner_signed_tx_segment
    outer_batch_payload = bytes([L2_MSG_KIND_BATCH]) + struct.pack(">Q", len(inner_batch_payload)) + inner_batch_payload

    result = decode_l2_msg_tx_hashes(base64.b64encode(outer_batch_payload).decode("ascii"))
    assert result.ok
    assert len(result.tx_hashes) == 1
    assert result.kind_counts[L2_MSG_KIND_BATCH] == 2
    assert result.kind_counts[L2_MSG_KIND_SIGNED_TX] == 1


# ---- 5. confirm-only frame classification (hypothesis check, synthetic shape) ----


def test_confirm_only_frame_is_not_counted_as_a_parse_error():
    """A frame carrying ONLY confirmedSequenceNumber (no 'messages' field)
    is a documented, normal Nitro feed frame type -- NOT a parse failure.
    The real 4-second/6-frame capture never happened to include one (every
    captured frame had a 'messages' list -- see capture_meta.json), so this
    is a synthetic, hand-built frame shape exercising the hypothesis stated
    in the R18 dispatch, not a claim that this exact JSON was received."""
    client = SeqFeedClient(on_block=lambda b, ns: None)
    client._handle_frame(json.dumps({"version": 1, "confirmedSequenceNumber": 72896480}))
    assert client.stats.confirm_only_frames == 1
    assert client.stats.parse_errors == 0


def test_confirm_only_frame_alongside_real_frames_leaves_parse_errors_at_zero():
    client = SeqFeedClient(on_block=lambda b, ns: None)
    lines = _load_real_captured_lines()
    for raw in lines:
        client._handle_frame(raw)
    client._handle_frame(json.dumps({"version": 1, "confirmedSequenceNumber": 1}))
    client._handle_frame(json.dumps({"version": 1, "confirmedSequenceNumber": 2}))
    assert client.stats.confirm_only_frames == 2
    assert client.stats.parse_errors == 0
    assert client.stats.messages_received == 6  # unaffected by the confirm-only frames


def test_frame_with_neither_messages_nor_confirmed_sequence_number_is_a_parse_error():
    client = SeqFeedClient(on_block=lambda b, ns: None)
    client._handle_frame(json.dumps({"version": 1, "somethingElse": True}))
    assert client.stats.parse_errors == 1
    assert client.stats.confirm_only_frames == 0


# ---- 6. parse_errors classified by reason ----


def test_parse_errors_are_classified_by_reason():
    client = SeqFeedClient(on_block=lambda b, ns: None)
    client._handle_frame("{not valid json")
    client._handle_frame(json.dumps({"version": 1, "messages": "not-a-list"}))
    client._handle_frame(json.dumps({"version": 1, "messages": [{"message": {}}]}))
    client._handle_frame(json.dumps({"version": 1, "messages": ["not-a-dict"]}))
    client._handle_frame(json.dumps({"version": 1, "messages": [{"sequenceNumber": "not-an-int"}]}))

    reasons = client.stats.parse_error_reasons
    assert reasons["invalid_json"] == 1
    assert reasons["messages_not_list"] == 1
    assert reasons["missing_sequence_number"] == 1
    assert reasons["message_not_dict"] == 1
    assert reasons["invalid_sequence_number"] == 1
    assert client.stats.parse_errors == sum(reasons.values()) == 5


# ---- 7. connect_attempt reset after a successful connection (asyncio driver) ----
# Fakes `websockets` the same way tools/test_shadow_seq_feed.py's section 5 does.


class _StopFeed(Exception):
    pass


class _ScriptedWs:
    """A fake WS connection whose recv() plays back a scripted sequence of
    either a real captured frame string or a raised exception, then raises
    _StopFeed to end the run once exhausted."""

    def __init__(self, script):
        self._script = list(script)

    async def recv(self):
        if not self._script:
            raise _StopFeed()
        item = self._script.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def _install_fake_websockets(monkeypatch, connect_fn):
    fake_module = types.SimpleNamespace(connect=connect_fn)
    monkeypatch.setitem(sys.modules, "websockets", fake_module)


def test_connect_attempt_resets_after_a_successful_connection(monkeypatch):
    """Regression test for R18-C6 item 3: a connection that fails, then
    succeeds for a while, then fails AGAIN must back off starting from 1s
    again on that second failure -- not from wherever the (unreset)
    connect_attempt counter had climbed to across the whole run. We assert
    this indirectly via the real backoff-sleep durations recorded through a
    patched asyncio.sleep, since connect_attempt itself is a local variable
    with no directly inspectable state."""
    real_frame = _load_real_captured_lines()[0]

    connect_calls = {"n": 0}

    def _connect(url, **kw):
        connect_calls["n"] += 1
        n = connect_calls["n"]
        if n == 1:
            # First attempt: connects fine, delivers one real frame, then the
            # connection drops (a raised exception from recv()).
            return _ScriptedWs([real_frame, ConnectionResetError("synthetic drop #1")])
        if n == 2:
            # Second attempt (this is the reconnect): connects fine again,
            # then drops again immediately.
            return _ScriptedWs([ConnectionResetError("synthetic drop #2")])
        # Any further attempt: never connects again, ends the test via deadline.
        raise ConnectionRefusedError("synthetic: no more reconnects scripted")

    _install_fake_websockets(monkeypatch, _connect)

    sleeps: List[float] = []
    real_sleep = asyncio.sleep

    async def _fake_sleep(seconds, *a, **kw):
        sleeps.append(seconds)
        await real_sleep(0)  # yield control without actually waiting

    monkeypatch.setattr(asyncio, "sleep", _fake_sleep)

    client = SeqFeedClient(on_block=lambda b, ns: None)

    # run_forever loops forever on ConnectionRefusedError with real
    # asyncio.sleep patched to a no-op above, so the 3rd (never-connects)
    # attempt raises ConnectionRefusedError endlessly; bound the test by
    # cancelling after we have the two backoff samples we need.
    async def _run_bounded():
        task = asyncio.ensure_future(client.run_forever(max_runtime_seconds=100.0))
        while len(sleeps) < 3:
            await real_sleep(0)  # NOTE: the patched asyncio.sleep is under test -- polling must use the real one
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass

    asyncio.run(_run_bounded())

    # sleeps[0]: backoff after drop #1 -- this is connect_attempt's very
    # first failure (connect_attempt was 1 at that point), so backoff = 1s.
    # sleeps[1]: backoff after drop #2 -- BECAUSE connect_attempt was reset
    # to 0 upon the successful 2nd connect, this must ALSO be 1s (the bug
    # this test guards against: without the reset it would be 2s, since
    # connect_attempt would have reached 2 by then).
    assert sleeps[0] == pytest.approx(1.0)
    assert sleeps[1] == pytest.approx(1.0)
    assert client.stats.reconnects >= 1


def test_reconnects_counter_still_increments_correctly_with_the_reset_in_place(monkeypatch):
    """Guards against a naive fix that resets connect_attempt but breaks the
    reconnects counter as a side effect (see seq_feed.py's `ever_connected`
    flag, tracked separately from connect_attempt for exactly this
    reason)."""
    connect_calls = {"n": 0}

    def _connect(url, **kw):
        connect_calls["n"] += 1
        n = connect_calls["n"]
        if n in (1, 2, 3):
            return _ScriptedWs([ConnectionResetError(f"synthetic drop #{n}")])
        raise ConnectionRefusedError("stop")

    _install_fake_websockets(monkeypatch, _connect)
    real_sleep = asyncio.sleep

    async def _fake_sleep(seconds, *a, **kw):
        await real_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", _fake_sleep)
    client = SeqFeedClient(on_block=lambda b, ns: None)

    async def _run_bounded():
        task = asyncio.ensure_future(client.run_forever(max_runtime_seconds=100.0))
        while connect_calls["n"] < 4:
            await real_sleep(0)
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass

    asyncio.run(_run_bounded())
    # 3 successful connections total; the 1st is the initial connect
    # (not a reconnect), the 2nd and 3rd are reconnects.
    assert client.stats.reconnects == 2
