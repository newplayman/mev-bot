#!/usr/bin/env python3
"""Offline Arbitrum Nitro sequencer feed frame and transaction decoder for R029.

Strictly adheres to:
1. Pure, zero-I/O decoding per frame.
2. Streaming length-prefixed (4-byte big-endian uint32 + raw_frame) gzip/binary reading (<= 1GB memory).
3. Binds recv timestamps strictly to frame SHA256 and feed summary records, never decoding time.
4. Correctly extracts raw signed transactions from Nitro L2Message (kind 3 batch, kind 4 signed tx).
5. Computes standard Ethereum tx hash via keccak256(raw_tx_bytes).
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO, Dict, Iterator, List, Optional, Tuple

try:
    from Crypto.Hash import keccak

    def _keccak256(data: bytes) -> bytes:
        k = keccak.new(digest_bits=256)
        k.update(data)
        return k.digest()
except ImportError:
    # Fallback to local pure-Python keccak if pycryptodome is missing
    from tools.onchain_research.keccak_topic import keccak256 as _keccak256

# Nitro L2 message kinds
L2_MSG_KIND_BATCH = 3
L2_MSG_KIND_SIGNED_TX = 4
_MAX_BATCH_NESTING_DEPTH = 4


@dataclass
class DecodedTx:
    tx_hash: str
    tx_index_in_msg: int
    raw_bytes_len: int
    raw_bytes: bytes = b""


@dataclass
class DecodedMessage:
    sequence_number: Optional[int]
    txs: List[DecodedTx] = field(default_factory=list)
    kind_counts: Dict[int, int] = field(default_factory=dict)
    unsupported_kinds: Dict[int, int] = field(default_factory=dict)
    decode_error: Optional[str] = None


@dataclass
class FrameDecodeResult:
    frame_index: int
    frame_sha256: str
    raw_len: int
    frame_type: str
    decode_status: str  # "SUCCESS" | "DECODE_FAILED" | "HEARTBEAT"
    failure_reason: Optional[str] = None
    failure_byte_offset: Optional[int] = None
    messages: List[DecodedMessage] = field(default_factory=list)

    @property
    def total_txs(self) -> int:
        return sum(len(m.txs) for m in self.messages)

    @property
    def tx_hashes(self) -> List[str]:
        out = []
        for m in self.messages:
            out.extend(tx.tx_hash for tx in m.txs)
        return out


def _decode_l2_message_bytes(
    raw: bytes,
    kind_counts: Dict[int, int],
    unsupported_kinds: Dict[int, int],
    depth: int = 0,
) -> List[bytes]:
    """Recursively decodes raw Nitro L2Message bytes into signed-tx byte segments."""
    if not raw:
        raise ValueError("empty L2 message (no kind byte)")
    if depth > _MAX_BATCH_NESTING_DEPTH:
        raise ValueError(f"batch nesting exceeded max depth {_MAX_BATCH_NESTING_DEPTH}")

    kind = raw[0]
    kind_counts[kind] = kind_counts.get(kind, 0) + 1

    if kind == L2_MSG_KIND_BATCH:
        body = raw[1:]
        tx_list: List[bytes] = []
        offset = 0
        while offset < len(body):
            if offset + 8 > len(body):
                raise ValueError(f"truncated batch at offset {offset}: less than 8 bytes for length prefix")
            length = int.from_bytes(body[offset : offset + 8], "big")
            offset += 8
            if offset + length > len(body):
                raise ValueError(
                    f"truncated batch at offset {offset}: segment length {length} exceeds remaining {len(body) - offset}"
                )
            segment = body[offset : offset + length]
            offset += length
            tx_list.extend(_decode_l2_message_bytes(segment, kind_counts, unsupported_kinds, depth + 1))
        return tx_list

    if kind == L2_MSG_KIND_SIGNED_TX:
        raw_tx = raw[1:]
        if not raw_tx:
            raise ValueError("signed tx message has empty payload")
        return [raw_tx]

    unsupported_kinds[kind] = unsupported_kinds.get(kind, 0) + 1
    return []


def decode_l2msg_base64(l2msg_b64: str) -> DecodedMessage:
    """Decodes a single base64-encoded Nitro l2Msg into DecodedMessage."""
    kind_counts: Dict[int, int] = {}
    unsupported_kinds: Dict[int, int] = {}
    try:
        raw = base64.b64decode(l2msg_b64, validate=False)
        tx_bytes_list = _decode_l2_message_bytes(raw, kind_counts, unsupported_kinds)
        decoded_txs = [
            DecodedTx(
                tx_hash="0x" + _keccak256(b).hex(),
                tx_index_in_msg=idx,
                raw_bytes_len=len(b),
                raw_bytes=b,
            )
            for idx, b in enumerate(tx_bytes_list)
        ]
        return DecodedMessage(
            sequence_number=None,
            txs=decoded_txs,
            kind_counts=kind_counts,
            unsupported_kinds=unsupported_kinds,
            decode_error=None,
        )
    except Exception as ex:
        return DecodedMessage(
            sequence_number=None,
            txs=[],
            kind_counts=kind_counts,
            unsupported_kinds=unsupported_kinds,
            decode_error=repr(ex),
        )


def decode_single_frame(raw_frame: bytes, frame_index: int = 0) -> FrameDecodeResult:
    """Decodes one raw frame payload, capturing frame sha256 and extracted txs."""
    raw_len = len(raw_frame)
    frame_sha256 = hashlib.sha256(raw_frame).hexdigest()

    if not raw_frame:
        return FrameDecodeResult(
            frame_index=frame_index,
            frame_sha256=frame_sha256,
            raw_len=0,
            frame_type="EMPTY",
            decode_status="DECODE_FAILED",
            failure_reason="ZERO_LENGTH_FRAME",
            failure_byte_offset=0,
        )

    # 1. Check for JSON structure
    stripped = raw_frame.strip()
    if stripped.startswith(b"{") and stripped.endswith(b"}"):
        try:
            text = raw_frame.decode("utf-8")
            doc = json.loads(text)
        except Exception as ex:
            return FrameDecodeResult(
                frame_index=frame_index,
                frame_sha256=frame_sha256,
                raw_len=raw_len,
                frame_type="MALFORMED_JSON",
                decode_status="DECODE_FAILED",
                failure_reason=f"JSON_PARSE_ERROR: {ex}",
                failure_byte_offset=0,
            )

        if "confirmedSequenceNumberMessage" in doc:
            conf_seq = doc["confirmedSequenceNumberMessage"].get("sequenceNumber")
            msg = DecodedMessage(sequence_number=conf_seq)
            return FrameDecodeResult(
                frame_index=frame_index,
                frame_sha256=frame_sha256,
                raw_len=raw_len,
                frame_type="CONFIRMED_HEARTBEAT",
                decode_status="HEARTBEAT",
                messages=[msg],
            )

        msgs = doc.get("messages", [])
        if isinstance(msgs, list):
            decoded_msgs: List[DecodedMessage] = []
            for m in msgs:
                if not isinstance(m, dict):
                    continue
                seq = m.get("sequenceNumber")
                imsg = m.get("message", {})
                if isinstance(imsg, dict):
                    sub_imsg = imsg.get("message", {})
                    if isinstance(sub_imsg, dict):
                        l2msg = sub_imsg.get("l2Msg")
                        if isinstance(l2msg, str):
                            dm = decode_l2msg_base64(l2msg)
                            dm.sequence_number = seq
                            decoded_msgs.append(dm)
                            continue
                # If no l2Msg found, record message without txs
                dm_missing = DecodedMessage(sequence_number=seq, decode_error="MISSING_L2MSG")
                decoded_msgs.append(dm_missing)

            # Check if any message failed decoding
            err_msg = next((dm.decode_error for dm in decoded_msgs if dm.decode_error and dm.decode_error != "MISSING_L2MSG"), None)
            if err_msg:
                return FrameDecodeResult(
                    frame_index=frame_index,
                    frame_sha256=frame_sha256,
                    raw_len=raw_len,
                    frame_type="NITRO_JSON",
                    decode_status="DECODE_FAILED",
                    failure_reason=f"L2MSG_DECODE_ERROR: {err_msg}",
                    failure_byte_offset=0,
                    messages=decoded_msgs,
                )

            return FrameDecodeResult(
                frame_index=frame_index,
                frame_sha256=frame_sha256,
                raw_len=raw_len,
                frame_type="NITRO_JSON",
                decode_status="SUCCESS",
                messages=decoded_msgs,
            )

    # 2. Binary Nitro fallback (unsupported raw binary, not zero-error success)
    if len(raw_frame) >= 8:
        try:
            seq = int.from_bytes(raw_frame[0:8], "big")
            return FrameDecodeResult(
                frame_index=frame_index,
                frame_sha256=frame_sha256,
                raw_len=raw_len,
                frame_type="BINARY_NITRO",
                decode_status="UNSUPPORTED_BINARY",
                failure_reason="RAW_BINARY_NOT_DECODED",
                messages=[DecodedMessage(sequence_number=seq)],
            )
        except Exception as ex:
            return FrameDecodeResult(
                frame_index=frame_index,
                frame_sha256=frame_sha256,
                raw_len=raw_len,
                frame_type="BINARY_NITRO",
                decode_status="DECODE_FAILED",
                failure_reason=f"BINARY_NITRO_PARSE_ERROR: {ex}",
                failure_byte_offset=0,
            )

    return FrameDecodeResult(
        frame_index=frame_index,
        frame_sha256=frame_sha256,
        raw_len=raw_len,
        frame_type="UNKNOWN",
        decode_status="DECODE_FAILED",
        failure_reason="FRAME_TOO_SHORT_OR_UNRECOGNIZED",
        failure_byte_offset=0,
    )


def stream_length_prefixed_frames(stream: BinaryIO) -> Iterator[Tuple[int, bytes]]:
    """Yields (frame_index, raw_bytes) reading 4-byte big-endian lengths from stream."""
    frame_index = 0
    while True:
        len_bytes = stream.read(4)
        if not len_bytes:
            break
        if len(len_bytes) < 4:
            raise ValueError(f"Truncated length prefix at frame {frame_index}: got {len(len_bytes)} bytes")
        flen = int.from_bytes(len_bytes, "big")
        data = stream.read(flen)
        if len(data) < flen:
            raise ValueError(f"Truncated frame payload at frame {frame_index}: expected {flen} got {len(data)}")
        yield frame_index, data
        frame_index += 1


def stream_raw_gz_frames(gz_path: Path) -> Iterator[FrameDecodeResult]:
    """Streams and decodes frames from a 4-byte length-prefixed raw.gz file."""
    with gzip.open(gz_path, "rb") as f:
        for idx, raw_frame in stream_length_prefixed_frames(f):
            yield decode_single_frame(raw_frame, frame_index=idx)
