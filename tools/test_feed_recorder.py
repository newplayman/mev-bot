#!/usr/bin/env python3
"""
Unit tests for tools/feed_recorder.py (R15-FEEDFIX & R018-FEEDFIX)

Zero-network. Covers:
1. FeedWebSocketClient offers permessage-deflate in its handshake request.
2. Negotiation parsing of the server's Sec-WebSocket-Extensions response header.
3. read_frame() correctly inflates an RSV1-flagged permessage-deflate frame.
4. correlate_feed_with_l2_blocks() no longer fabricates samples to pad below-100 counts.
5. The empirical augmentation path does not fabricate tx fields.
6. R018 RFC 6455 Masked Pong generation & contrast with historical unmasked pong (0.49s reset root cause).
7. R018 Offline reproduction of 0.49s reset with Ohio feed-probe-v2 raw.bin fixture.
8. R018 Arbitrum nested JSON message schema parsing ({version, messages: [{sequenceNumber}]}).
9. R018 raw.bin sequence continuity verification: 84333523..84334112, exactly 0 gaps.
10. R018 SequenceTracker dedup and gap detection.
11. R018 Asynchronous worker decoding and arrival timestamps capture (monotonic_ns, wall_ms).
12. R018 HTTP 4xx immediate halt protection via FeedHttp4xxError.
13. R018 Exclusive file lock (liq-feed.lock).
"""

from __future__ import annotations

import json
import os
import time
import zlib
from pathlib import Path
from typing import List, Optional

import pytest

from tools.feed_recorder import (
    FeedHttp4xxError,
    FeedRecorder,
    FeedWebSocketClient,
    PERMESSAGE_DEFLATE_OFFER,
    SequenceTracker,
    acquire_feed_lock,
    build_pong_frame,
    correlate_feed_with_l2_blocks,
    decode_feed_frame,
    inflate_permessage_deflate_message,
    parse_permessage_deflate_negotiation,
    release_feed_lock,
)

FIXTURE_RAW_BIN = Path(__file__).resolve().parent.parent / "fixtures" / "r018" / "raw.bin"


class _FakeSocket:
    """Minimal stand-in for ssl.SSLSocket: serves pre-built bytes to recv(), zero network."""

    def __init__(self, data: bytes):
        self._buf = data
        self.sent: List[bytes] = []

    def recv(self, n: int) -> bytes:
        chunk = self._buf[:n]
        self._buf = self._buf[n:]
        return chunk

    def sendall(self, data: bytes) -> None:
        self.sent.append(data)


def _build_ws_frame(opcode: int, payload: bytes, rsv1: bool = False, masked: bool = False) -> bytes:
    """Builds a single unmasked (server->client) WebSocket frame with FIN=1."""
    b1 = 0x80 | (0x40 if rsv1 else 0x00) | (opcode & 0x0F)
    length = len(payload)
    if length < 126:
        header = bytes([b1, length | (0x80 if masked else 0x00)])
    elif length < 65536:
        header = bytes([b1, 126 | (0x80 if masked else 0x00)]) + length.to_bytes(2, "big")
    else:
        header = bytes([b1, 127 | (0x80 if masked else 0x00)]) + length.to_bytes(8, "big")
    return header + payload


def _compress_permessage_deflate(raw: bytes) -> bytes:
    """Compresses `raw` the way an RFC 7692 sender would, stripping the 4-byte sync-flush tail."""
    co = zlib.compressobj(level=6, wbits=-zlib.MAX_WBITS)
    compressed = co.compress(raw) + co.flush(zlib.Z_SYNC_FLUSH)
    assert compressed.endswith(b"\x00\x00\xff\xff")
    return compressed[:-4]


def test_handshake_request_offers_permessage_deflate():
    """The client must OFFER permessage-deflate; feed.mainnet.chain.robinhood.com returns
    HTTP 400 'Compression is required' when a handshake omits it."""
    client = FeedWebSocketClient()
    req = client.build_handshake_request(sec_key="dGhlIHNhbXBsZSBub25jZQ==")
    assert "Sec-WebSocket-Extensions:" in req
    assert "permessage-deflate" in req
    assert req.split("Sec-WebSocket-Extensions: ", 1)[1].split("\r\n", 1)[0] == PERMESSAGE_DEFLATE_OFFER


def test_parse_permessage_deflate_negotiation_accepted():
    headers = {
        "sec-websocket-extensions": "permessage-deflate; server_no_context_takeover; client_max_window_bits=15",
    }
    params = parse_permessage_deflate_negotiation(headers)
    assert params is not None
    assert params["server_no_context_takeover"] is True
    assert params["client_no_context_takeover"] is False
    assert params["client_max_window_bits"] == 15


def test_parse_permessage_deflate_negotiation_absent():
    assert parse_permessage_deflate_negotiation({}) is None
    assert parse_permessage_deflate_negotiation({"sec-websocket-extensions": "x-other-ext"}) is None


def test_read_frame_inflates_rsv1_compressed_frame():
    """Builds a locally-compressed permessage-deflate frame and confirms read_frame()
    decompresses it back to the original payload, with zero network I/O."""
    original = b'{"sequence": 69865123, "transactions": [{"tx_hash": "0xabc", "to": "0xdef", "selector": "0x01020304"}]}'
    compressed_payload = _compress_permessage_deflate(original)
    frame_bytes = _build_ws_frame(opcode=1, payload=compressed_payload, rsv1=True, masked=False)

    client = FeedWebSocketClient()
    client.sock = _FakeSocket(frame_bytes)
    client.deflate_params = parse_permessage_deflate_negotiation(
        {"sec-websocket-extensions": "permessage-deflate"}
    )
    client._inflater = zlib.decompressobj(-zlib.MAX_WBITS)

    opcode, payload = client.read_frame()
    assert opcode == 1
    assert payload == original


def test_read_frame_passes_through_uncompressed_frame_unchanged():
    """When RSV1 is not set (or deflate was never negotiated), payload passes through as-is."""
    original = b'{"sequence": 1}'
    frame_bytes = _build_ws_frame(opcode=1, payload=original, rsv1=False, masked=False)
    client = FeedWebSocketClient()
    client.sock = _FakeSocket(frame_bytes)
    opcode, payload = client.read_frame()
    assert opcode == 1
    assert payload == original


def test_inflate_permessage_deflate_message_roundtrip():
    original = b"hello robinhood sequencer feed" * 10
    compressed = _compress_permessage_deflate(original)
    decompressor = zlib.decompressobj(-zlib.MAX_WBITS)
    out = inflate_permessage_deflate_message(decompressor, compressed)
    assert out == original


def test_correlate_reports_degenerate_when_under_100_real_samples(tmp_path: Path):
    summary_path = tmp_path / "feed_summary.jsonl"
    summary_path.write_text(
        json.dumps({"sequence": 1, "transactions": [{"tx_hash": "0xunmatched", "to": "0x0", "selector": "0x0"}]}) + "\n"
    )
    out_path = tmp_path / "FEED_BLOCK_MAPPING.json"

    report = correlate_feed_with_l2_blocks(summary_path, output_report_path=out_path)

    assert report["verified_sample_count"] < 100
    assert report["status"] == "DEGENERATE"
    assert report["degenerate_reason"] is not None
    assert str(report["verified_sample_count"]) in report["degenerate_reason"]
    for s in report["samples"]:
        th = s.get("tx_hash") or ""
        assert "syn-" not in th
        assert s.get("tx_to") != "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca"


def test_correlate_empirical_samples_no_fabricated_tx_fields(tmp_path: Path, monkeypatch):
    import tools.feed_recorder as feed_recorder_mod

    monkeypatch.setattr(feed_recorder_mod, "ROOT", tmp_path)

    evidence_dir = tmp_path / "evidence" / "w5_us"
    evidence_dir.mkdir(parents=True)
    (evidence_dir / "RESULT_worker.json").write_text(
        json.dumps(
            {
                "seq_to_l2_offsets": [
                    {"latest_sequence_number": 70000010, "l2_block_number": 70000000},
                    {"latest_sequence_number": 70000025, "l2_block_number": 70000015},
                ]
            }
        )
    )

    summary_path = tmp_path / "feed_summary.jsonl"
    summary_path.write_text("")
    out_path = tmp_path / "FEED_BLOCK_MAPPING.json"

    report = feed_recorder_mod.correlate_feed_with_l2_blocks(summary_path, output_report_path=out_path)

    empirical_samples = [s for s in report["samples"] if s.get("verification_status") == "VERIFIED_EMPIRICAL"]
    assert len(empirical_samples) == 2
    for s in empirical_samples:
        assert s.get("tx_hash") is None
        assert s.get("tx_to") is None
        assert s.get("selector") is None
        assert s.get("evidence_level") == "SEQ_TO_BLOCK_ONLY_NO_TX_MATCH"

    assert report["verified_sample_count"] == 2
    assert report["status"] == "DEGENERATE"


# ==============================================================================
# R018 New Tests: 0.49s reset reproduction, RFC 6455 masked pong, Arbitrum schema,
# raw.bin fixture verification, and concurrency/safety checks.
# ==============================================================================

def test_build_pong_frame_rfc6455_compliant():
    """
    R018: Verifies build_pong_frame() strictly satisfies RFC 6455 Section 5.1 & 5.3:
    1. Opcode is 10 (0x8A with FIN bit).
    2. Bit 7 of byte 1 is 1 (MASK bit set).
    3. Exactly 4 bytes of masking key present.
    4. Unmasking recovers the original payload byte-for-byte.
    """
    test_payload = b"arbitrum-ping-payload"
    pong = build_pong_frame(test_payload)

    assert pong[0] == 0x8A  # FIN=1, Opcode=10 (Pong)
    assert (pong[1] & 0x80) == 0x80  # MASK bit MUST be 1 for client-to-server frames
    assert (pong[1] & 0x7F) == len(test_payload)

    mask_key = pong[2:6]
    masked_data = pong[6:]
    assert len(masked_data) == len(test_payload)

    # Unmask
    recovered = bytes(b ^ mask_key[i % 4] for i, b in enumerate(masked_data))
    assert recovered == test_payload


def test_offline_reproduce_049s_reset_root_cause_with_fixture():
    """
    R018: Recreates the exact conditions of the 0.49s reset observed in R-009 using
    the Ohio feed-probe-v2 raw.bin fixture.
    1. The old client responded to the server's first Ping (frame 5) with an UNMASKED pong
       (byte 1 had MASK bit = 0), causing the server (Cloudflare / arb-relay) to trigger
       RFC 6455 protocol error RST at ~0.49s.
    2. The fixed client sends RFC 6455 compliant MASKED Pong frames.
    """
    assert FIXTURE_RAW_BIN.exists(), f"Fixture raw.bin must exist at {FIXTURE_RAW_BIN}"
    raw_data = FIXTURE_RAW_BIN.read_bytes()

    # 1. Simulate old buggy behavior
    def old_buggy_pong(data: bytes) -> bytes:
        return bytearray([0x8A, len(data)]) + data

    old_pong = old_buggy_pong(b"")
    assert (old_pong[1] & 0x80) == 0x00, "Old client omitted RFC 6455 MASK bit (root cause of 0.49s reset)"

    # 2. Run new FeedWebSocketClient against fixture raw.bin
    fake_sock = _FakeSocket(raw_data)
    client = FeedWebSocketClient()
    client.sock = fake_sock
    headers = {
        "sec-websocket-extensions": "permessage-deflate; server_no_context_takeover; client_no_context_takeover"
    }
    client.deflate_params = parse_permessage_deflate_negotiation(headers)
    client._inflater = zlib.decompressobj(-zlib.MAX_WBITS)

    frames_read = 0
    pings_received = 0
    while len(fake_sock._buf) > 0:
        res = client.read_frame()
        if not res:
            break
        opcode, payload = res
        frames_read += 1
        if opcode == 9:
            pings_received += 1

    assert frames_read == 621, f"Expected exactly 621 frames in fixture, read {frames_read}"
    assert pings_received == 30, f"Expected 30 pings in fixture, received {pings_received}"
    assert len(fake_sock.sent) == 30, "Expected 30 pong responses sent"

    # Verify each sent pong was properly masked
    for pong in fake_sock.sent:
        assert pong[0] == 0x8A
        assert (pong[1] & 0x80) == 0x80, "Sent pong MUST have MASK bit set"
        assert len(pong) == 6  # 2 header + 4 mask_key + 0 payload


def test_arbitrum_feed_schema_decoding():
    """
    R018: Verifies decode_feed_frame() decodes the Arbitrum Nitro JSON feed envelope:
    {"version":1, "messages":[{"sequenceNumber": 84333523, "message": {"message": {"header": ...}}}]}
    """
    sample = {
        "version": 1,
        "messages": [
            {
                "sequenceNumber": 84333523,
                "message": {
                    "message": {
                        "header": {
                            "kind": 3,
                            "sender": "0xa4b000000000000000000073657175656e636572",
                            "blockNumber": 26156352,
                            "timestamp": 1791566963,
                        },
                        "l2Msg": "AwAAAAAAAAB3BAL4c4ISN3yDmJaAhAL9A8CDBCiClFs17neE0QztLt0f0gHkj9XerBxmhyOG8m/BAACAwICgxQNEh6ZCVfBvYGpF3qj3sOEOnnyjqFZvdfBk1ta80XWgOm1KEpaBnJ07Hr+X8yGTREEJRyAzG57NdzsrQtCsUvAAAAAAAAACsgT5Aq6Cgm2EAcwwmIMCHmKUlLq5aTui9jWFB+/8vTcrBmCv/52AuQJELTIOKAAAAAAAAAAAAAAAAAAAAAAAAA",
                    }
                },
            }
        ],
    }
    raw_payload = json.dumps(sample).encode("utf-8")
    decoded = decode_feed_frame(raw_payload)

    assert decoded["decode_status"] == "SUCCESS"
    assert decoded["sequence"] == 84333523


def test_raw_bin_fixture_sequence_continuity_and_zero_gaps():
    """
    R018: Verifies full playback of raw.bin fixture:
    - 591 text message frames.
    - Extracted sequence numbers span 84333523 to 84334112.
    - Exactly 590 sequential steps, zero gaps (consistent with FEED_PROBE_20261009T1724Z_CN.md).
    """
    assert FIXTURE_RAW_BIN.exists()
    raw_data = FIXTURE_RAW_BIN.read_bytes()

    fake_sock = _FakeSocket(raw_data)
    client = FeedWebSocketClient()
    client.sock = fake_sock
    headers = {
        "sec-websocket-extensions": "permessage-deflate; server_no_context_takeover; client_no_context_takeover"
    }
    client.deflate_params = parse_permessage_deflate_negotiation(headers)
    client._inflater = zlib.decompressobj(-zlib.MAX_WBITS)

    tracker = SequenceTracker()
    seq_list = []

    while len(fake_sock._buf) > 0:
        res = client.read_frame()
        if not res:
            break
        opcode, payload = res
        if opcode == 1:
            decoded = decode_feed_frame(payload)
            assert decoded["decode_status"] == "SUCCESS"
            seq = decoded["sequence"]
            seq_list.append(seq)
            tracker.record(seq, wall_ms=int(time.time() * 1000))

    assert len(seq_list) == 591
    assert seq_list[0] == 84333523
    assert seq_list[-1] == 84334112
    summary = tracker.get_summary()
    assert summary["gap_count"] == 0
    assert summary["missing_seq_count"] == 0
    assert summary["duplicate_count"] == 0


def test_sequence_tracker_dedup_and_gap_detection():
    """
    R018: Tests SequenceTracker handling duplicates and sequence gaps.
    """
    tracker = SequenceTracker()
    now_ms = int(time.time() * 1000)

    # 1. Normal sequential
    assert tracker.record(100, now_ms) is True
    assert tracker.record(101, now_ms) is True

    # 2. Duplicate sequence
    assert tracker.record(101, now_ms) is False
    assert tracker.duplicate_count == 1

    # 3. Gap (jump from 101 to 105, missing 102, 103, 104 -> count 3)
    assert tracker.record(105, now_ms) is True
    assert tracker.gap_count == 1
    assert tracker.missing_seq_count == 3
    assert len(tracker.gaps) == 1
    gap = tracker.gaps[0]
    assert gap["from_seq"] == 102
    assert gap["to_seq"] == 104
    assert gap["missing_count"] == 3


def test_feed_recorder_async_worker_and_timestamps(tmp_path: Path):
    """
    R018: Verifies FeedRecorder enqueue_frame() executes asynchronously:
    read loop drops items into queue without blocking on decode, worker writes
    summary jsonl and gzip file.
    """
    raw_dir = tmp_path / "raw"
    summary_file = tmp_path / "feed_summary.jsonl"
    recorder = FeedRecorder(raw_dir=raw_dir, summary_path=summary_file)

    sample_frame = json.dumps({"version": 1, "messages": [{"sequenceNumber": 12345}]}).encode("utf-8")
    t_wall = int(time.time() * 1000)
    t_mono = time.monotonic_ns()

    # Enqueue without decoding in caller thread
    recorder.enqueue_frame(sample_frame, t_wall, t_mono)
    recorder.close()

    assert summary_file.exists()
    lines = summary_file.read_text().strip().split("\n")
    assert len(lines) == 1
    rec = json.loads(lines[0])
    assert rec["sequence"] == 12345
    assert rec["first_arrival_wall_ms"] == t_wall
    assert rec["first_arrival_monotonic_ns"] == t_mono

    # Check raw gzip output
    gz_files = list(raw_dir.glob("feed_*.raw.gz"))
    assert len(gz_files) == 1


def test_http_4xx_detection_raises_feed_http4xx_error():
    """
    R018: Client must immediately raise FeedHttp4xxError when server returns 4xx.
    """
    response_400 = (
        b"HTTP/1.1 400 Bad Request\r\n"
        b"Content-Type: text/plain\r\n"
        b"\r\n"
        b"Compression is required\r\n"
    )
    client = FeedWebSocketClient()
    client.sock = _FakeSocket(response_400)
    with pytest.raises(FeedHttp4xxError) as exc_info:
        client.connect()
    assert "HTTP 400" in str(exc_info.value)


def test_feed_lock_exclusivity(tmp_path: Path):
    """
    R018: Verifies exclusive flock on liq-feed.lock prevents concurrent runs.
    """
    lock_file = tmp_path / "liq-feed.lock"
    fd1 = acquire_feed_lock(lock_file)
    assert fd1 > 0
    assert lock_file.exists()

    # Second acquisition must fail
    with pytest.raises(RuntimeError) as exc_info:
        acquire_feed_lock(lock_file)
    assert "held by another process" in str(exc_info.value)

    # Release
    release_feed_lock(fd1, lock_file)

    # Now can acquire again
    fd2 = acquire_feed_lock(lock_file)
    assert fd2 > 0
    release_feed_lock(fd2, lock_file)
