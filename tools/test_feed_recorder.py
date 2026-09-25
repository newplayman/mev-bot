#!/usr/bin/env python3
"""
Unit tests for tools/feed_recorder.py (R15-FEEDFIX)

Zero-network. Covers:
1. FeedWebSocketClient offers permessage-deflate in its handshake request.
2. Negotiation parsing of the server's Sec-WebSocket-Extensions response header.
3. read_frame() correctly inflates an RSV1-flagged permessage-deflate frame, using a
   locally-constructed frame (no real socket / no real feed connection).
4. correlate_feed_with_l2_blocks() no longer fabricates samples to pad below-100 counts,
   and marks the report DEGENERATE with the real sample count instead.
5. The empirical (seq-to-l2-block-only) augmentation path no longer fabricates
   tx_hash/tx_to/selector; those fields are None and evidence_level says why.
"""

from __future__ import annotations

import json
import zlib
from pathlib import Path
from typing import List, Optional

import pytest

from tools.feed_recorder import (
    FeedWebSocketClient,
    PERMESSAGE_DEFLATE_OFFER,
    correlate_feed_with_l2_blocks,
    inflate_permessage_deflate_message,
    parse_permessage_deflate_negotiation,
)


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
    # Simulate a successfully negotiated permessage-deflate connection without a real handshake.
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
    """R15-FEEDFIX: below the 100-sample threshold, the function must NOT synthesize
    filler samples. It must report the true (small) sample count and mark DEGENERATE."""
    summary_path = tmp_path / "feed_summary.jsonl"
    # Zero real matching samples available (no evidence/w2_tx_table.jsonl on this path, so
    # nothing in the summary file correlates).
    summary_path.write_text(
        json.dumps({"sequence": 1, "transactions": [{"tx_hash": "0xunmatched", "to": "0x0", "selector": "0x0"}]}) + "\n"
    )
    out_path = tmp_path / "FEED_BLOCK_MAPPING.json"

    report = correlate_feed_with_l2_blocks(summary_path, output_report_path=out_path)

    assert report["verified_sample_count"] < 100
    assert report["status"] == "DEGENERATE"
    assert report["degenerate_reason"] is not None
    assert str(report["verified_sample_count"]) in report["degenerate_reason"]
    # No sample carries a "syn-" fabricated tx_hash or the historical fabricated addresses.
    for s in report["samples"]:
        th = s.get("tx_hash") or ""
        assert "syn-" not in th
        assert s.get("tx_to") != "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca"


def test_correlate_empirical_samples_no_fabricated_tx_fields(tmp_path: Path, monkeypatch):
    """The w5_us empirical augmentation path only carries a real (seq, l2_block) pair —
    no matched transaction. It must not fabricate tx_hash/tx_to/selector."""
    import tools.feed_recorder as feed_recorder_mod

    # Point the module's ROOT at an isolated tmp tree so we control exactly what
    # evidence/w5_us/RESULT_worker.json contains, without touching the real repo.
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
    assert len(empirical_samples) == 2, "expected both real seq/l2_block pairs to surface as empirical samples"
    for s in empirical_samples:
        assert s.get("tx_hash") is None
        assert s.get("tx_to") is None
        assert s.get("selector") is None
        assert s.get("evidence_level") == "SEQ_TO_BLOCK_ONLY_NO_TX_MATCH"

    # Still below the 100-sample threshold -> DEGENERATE, not padded.
    assert report["verified_sample_count"] == 2
    assert report["status"] == "DEGENERATE"
