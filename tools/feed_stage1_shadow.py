#!/usr/bin/env python3
"""
tools/feed_stage1_shadow.py -- Stage 1 Unattended Forward Live Shadow Script.

Runs on node via SSH stdin using standard library Python 3 only.
NO filesystem writes on node, NO node subprocesses, NO transactions/signing/secrets.
Outputs pure JSONL stream to stdout.

Key Capabilities:
1. Pure Python Keccak256, RLP, and secp256k1 public key recovery (Legacy, Type 1, Type 2).
   Explicitly rejects Type 4 (EIP-7702) blocks and internal system transactions (0x64..0xbf).
   Quotas (8 txs / 25M gas) checked before ECDSA recovery to prevent unnecessary compute.
2. Live subscriptions to Sequencer WebSocket and local node (8548) newHeads/logs.
   Chunked V4 poolId subscription (20 per chunk) and strict ACK tracking.
   Emits full raw feed frame with mono/wall timestamps.
3. Dual-tracer simulation on exact same before-state overrides (callTracer + prestateTracer).
   Accumulates diffMode post overrides only after both traces succeed.
   Excludes reverted subcall logs; failclosed on unsupported account/storage deletions.
4. Active socket tracking with immediate shutdown/close upon P4 window or guard halts.
5. Inflight-bounded writer queue (32 MiB / 32,768 items) with non-blocking/select stdout polling.
   Queue overflow halts execution immediately without silent dropping.
6. Diagnostic-only status (no synthetic qualified labels) and anti-cheating rule compliance.
"""

from __future__ import annotations

import argparse
import base64
import copy
import hashlib
import http.client
import json
import os
import queue
import select
import socket
import ssl
import struct
import sys
import threading
import time
import urllib.error
import urllib.request
import zlib
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

# ---------------------------------------------------------------------------
# Constants & Topics
# ---------------------------------------------------------------------------

V4_POOL_MANAGER_ADDRESS = "0x8366a39cc670b4001a1121b8f6a443a643e40951".lower()

TOPIC_V2_SYNC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1".lower()
TOPIC_V2_SWAP = "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822".lower()
TOPIC_V3_SWAP = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67".lower()
TOPIC_V3_SWAP_ALGEBRA = "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83".lower()
TOPIC_V4_SWAP = "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f".lower()

V2V3_SWAP_SYNC_TOPICS = [TOPIC_V2_SYNC, TOPIC_V2_SWAP, TOPIC_V3_SWAP, TOPIC_V3_SWAP_ALGEBRA]
ALL_SWAP_SYNC_TOPICS = set(V2V3_SWAP_SYNC_TOPICS + [TOPIC_V4_SWAP])

# Nitro Header & L2 Kinds
L1_MSG_KIND_L2_MESSAGE = 3
L2_MSG_KIND_BATCH = 3
L2_MSG_KIND_SIGNED_TX = 4

MAX_BATCH_NESTING_DEPTH = 16
MAX_V4_POOLIDS_PER_FILTER = 500

# Writer Inflight Queue Limits (32 MiB, 32768 items)
MAX_WRITER_QUEUE_ITEMS = 32768
MAX_WRITER_QUEUE_BYTES = 32 * 1024 * 1024

# ---------------------------------------------------------------------------
# Pure Python Cryptography & Encoding (Keccak-256, secp256k1, RLP)
# ---------------------------------------------------------------------------

KECCAK_RC = [
    0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000,
    0x000000000000808B, 0x0000000080000001, 0x8000000080008081, 0x8000000000008009,
    0x000000000000008A, 0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
    0x000000008000808B, 0x800000000000008B, 0x8000000000008089, 0x8000000000008003,
    0x8000000000008002, 0x8000000000000080, 0x000000000000800A, 0x800000008000000A,
    0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008,
]

KECCAK_RHO = [
    [0, 36, 3, 41, 18],
    [1, 44, 10, 45, 2],
    [62, 6, 43, 15, 61],
    [28, 55, 25, 21, 56],
    [27, 20, 39, 8, 14],
]


def _rol64(x: int, n: int) -> int:
    return ((x << (n % 64)) & 0xFFFFFFFFFFFFFFFF) | (x >> ((64 - (n % 64)) % 64))


def _keccak_f1600(state: List[int]) -> None:
    lanes = [[state[x + 5 * y] for y in range(5)] for x in range(5)]
    for r in range(24):
        c = [lanes[x][0] ^ lanes[x][1] ^ lanes[x][2] ^ lanes[x][3] ^ lanes[x][4] for x in range(5)]
        d = [c[(x - 1) % 5] ^ _rol64(c[(x + 1) % 5], 1) for x in range(5)]
        for x in range(5):
            for y in range(5):
                lanes[x][y] ^= d[x]
        b = [[0] * 5 for _ in range(5)]
        for x in range(5):
            for y in range(5):
                b[y][(2 * x + 3 * y) % 5] = _rol64(lanes[x][y], KECCAK_RHO[x][y])
        for x in range(5):
            for y in range(5):
                lanes[x][y] = b[x][y] ^ ((~b[(x + 1) % 5][y]) & b[(x + 2) % 5][y]) & 0xFFFFFFFFFFFFFFFF
        lanes[0][0] ^= KECCAK_RC[r]
    for x in range(5):
        for y in range(5):
            state[x + 5 * y] = lanes[x][y]


def pure_keccak256(data: bytes) -> bytes:
    """Pure Python Keccak-256 implementation."""
    state = [0] * 25
    rate = 136
    padlen = rate - (len(data) % rate)
    if padlen == 1:
        padded = data + b"\x81"
    else:
        padded = data + b"\x01" + b"\x00" * (padlen - 2) + b"\x80"
    for i in range(0, len(padded), rate):
        block = padded[i : i + rate]
        for j in range(17):
            w = int.from_bytes(block[j * 8 : (j + 1) * 8], "little")
            state[j] ^= w
        _keccak_f1600(state)
    return b"".join(state[j].to_bytes(8, "little") for j in range(4))


# secp256k1 Curve Constants
SECP_P = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F
SECP_N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
SECP_GX = 0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798
SECP_GY = 0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8
SECP_G = (SECP_GX, SECP_GY)


def _point_add(p1: Optional[Tuple[int, int]], p2: Optional[Tuple[int, int]]) -> Optional[Tuple[int, int]]:
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    x1, y1 = p1
    x2, y2 = p2
    if x1 == x2:
        if (y1 + y2) % SECP_P == 0:
            return None
        lam = (3 * x1 * x1) * pow(2 * y1, SECP_P - 2, SECP_P) % SECP_P
    else:
        lam = (y2 - y1) * pow(x2 - x1, SECP_P - 2, SECP_P) % SECP_P
    x3 = (lam * lam - x1 - x2) % SECP_P
    y3 = (lam * (x1 - x3) - y1) % SECP_P
    return (x3, y3)


def _point_mul(k: int, p: Optional[Tuple[int, int]]) -> Optional[Tuple[int, int]]:
    res = None
    cur = p
    while k > 0:
        if k & 1:
            res = _point_add(res, cur)
        cur = _point_add(cur, cur)
        k >>= 1
    return res


def pure_ecrecover(msg_hash: bytes, v: int, r: int, s: int) -> str:
    """Recovers Ethereum address (0x...) from 32-byte message hash and signature (v, r, s)."""
    if not (0 < r < SECP_N and 0 < s < SECP_N):
        raise ValueError("Signature parameters r or s outside valid curve order")
    x = r
    y_sq = (pow(x, 3, SECP_P) + 7) % SECP_P
    y = pow(y_sq, (SECP_P + 1) // 4, SECP_P)
    if pow(y, 2, SECP_P) != y_sq:
        raise ValueError("Curve coordinate x does not yield valid y point")
    if (y % 2) != (v % 2):
        y = SECP_P - y
    pt_r = (x, y)
    e = int.from_bytes(msg_hash, "big")
    r_inv = pow(r, SECP_N - 2, SECP_N)
    s_r = _point_mul(s, pt_r)
    e_g = _point_mul(e, SECP_G)
    neg_e_g = (e_g[0], (SECP_P - e_g[1]) % SECP_P) if e_g else None
    diff = _point_add(s_r, neg_e_g)
    pt_q = _point_mul(r_inv, diff)
    if pt_q is None:
        raise ValueError("Failed to recover public key point Q")
    pub_bytes = pt_q[0].to_bytes(32, "big") + pt_q[1].to_bytes(32, "big")
    addr_bytes = pure_keccak256(pub_bytes)[-20:]
    return "0x" + addr_bytes.hex()


# Pure Python RLP Decoder & Encoder

def rlp_decode_item(data: bytes, offset: int = 0) -> Tuple[Any, int]:
    if offset >= len(data):
        raise ValueError("RLP offset out of bounds")
    prefix = data[offset]
    if prefix < 0x80:
        return data[offset : offset + 1], offset + 1
    elif prefix <= 0xB7:
        length = prefix - 0x80
        start = offset + 1
        end = start + length
        if end > len(data):
            raise ValueError("RLP string payload truncated")
        return data[start:end], end
    elif prefix <= 0xBF:
        len_of_len = prefix - 0xB7
        start = offset + 1
        length = int.from_bytes(data[start : start + len_of_len], "big")
        str_start = start + len_of_len
        str_end = str_start + length
        if str_end > len(data):
            raise ValueError("RLP long string payload truncated")
        return data[str_start:str_end], str_end
    elif prefix <= 0xF7:
        list_len = prefix - 0xC0
        start = offset + 1
        end = start + list_len
        if end > len(data):
            raise ValueError("RLP list payload truncated")
        items = []
        cur = start
        while cur < end:
            item, cur = rlp_decode_item(data, cur)
            items.append(item)
        return items, end
    else:
        len_of_len = prefix - 0xF7
        start = offset + 1
        list_len = int.from_bytes(data[start : start + len_of_len], "big")
        list_start = start + len_of_len
        list_end = list_start + list_len
        if list_end > len(data):
            raise ValueError("RLP long list payload truncated")
        items = []
        cur = list_start
        while cur < list_end:
            item, cur = rlp_decode_item(data, cur)
            items.append(item)
        return items, list_end


def rlp_decode(data: bytes) -> Any:
    item, end = rlp_decode_item(data, 0)
    if end != len(data):
        raise ValueError(f"RLP trailing bytes detected (parsed {end}/{len(data)})")
    return item


def rlp_encode_bytes(b: bytes) -> bytes:
    if len(b) == 1 and b[0] < 0x80:
        return b
    elif len(b) <= 55:
        return bytes([0x80 + len(b)]) + b
    else:
        len_bytes = len(b).to_bytes((len(b).bit_length() + 7) // 8, "big")
        return bytes([0xB7 + len(len_bytes)]) + len_bytes + b


def rlp_encode_int(val: int) -> bytes:
    if val == 0:
        return b"\x80"
    b = val.to_bytes((val.bit_length() + 7) // 8, "big")
    return rlp_encode_bytes(b)


def rlp_encode(item: Any) -> bytes:
    if isinstance(item, bytes):
        return rlp_encode_bytes(item)
    elif isinstance(item, int):
        return rlp_encode_int(item)
    elif isinstance(item, (list, tuple)):
        encoded_items = b"".join(rlp_encode(x) for x in item)
        if len(encoded_items) <= 55:
            return bytes([0xC0 + len(encoded_items)]) + encoded_items
        else:
            len_bytes = len(encoded_items).to_bytes((len(encoded_items).bit_length() + 7) // 8, "big")
            return bytes([0xF7 + len(len_bytes)]) + len_bytes + encoded_items
    else:
        raise TypeError(f"Unsupported RLP item type: {type(item)}")


# ---------------------------------------------------------------------------
# Pure Python Transaction Decoder & Gas Pre-checker
# ---------------------------------------------------------------------------

class UnsupportedTxError(ValueError):
    """Raised when encountering unsupported or rejected transaction structures."""
    pass


class UnsupportedTxType4Error(UnsupportedTxError):
    """Explicitly raised on EIP-7702 (Type 4) transactions to trigger block rejection."""
    pass


@dataclass
class DecodedSignedTx:
    tx_hash: str
    from_address: str
    to_address: Optional[str]
    value: int
    nonce: int
    gas_limit: int
    tx_type: int
    input_data: str
    chain_id: Optional[int]
    gas_price: Optional[int] = None
    max_fee_per_gas: Optional[int] = None
    max_priority_fee_per_gas: Optional[int] = None
    access_list: Optional[list] = None
    raw_bytes: bytes = b""


def inspect_raw_tx_type_and_gas(raw_tx_bytes: bytes) -> Tuple[int, int]:
    """
    Lightweight inspector that extracts (tx_type, gas_limit) via RLP parsing ONLY.
    Does NOT compute Keccak256 or execute expensive secp256k1 recovery.
    Rejects Type 4, 0x64..0xbf system txs, and malformed structures.
    """
    if not raw_tx_bytes:
        raise UnsupportedTxError("Empty raw transaction bytes")

    first_byte = raw_tx_bytes[0]
    if first_byte == 0x03:
        raise UnsupportedTxError("Type 3 (EIP-4844 BlobTx) not supported")
    elif first_byte == 0x04:
        raise UnsupportedTxType4Error("Type 4 (EIP-7702) explicitly unsupported; whole block rejected")
    elif 0x64 <= first_byte < 0xC0:
        raise UnsupportedTxError(f"Internal Arbitrum tx prefix 0x{first_byte:02x} unsupported for forward prediction")
    elif first_byte not in (0x01, 0x02) and first_byte < 0xC0:
        raise UnsupportedTxError(f"Unrecognized transaction type prefix 0x{first_byte:02x}")

    if first_byte >= 0xC0:
        items = rlp_decode(raw_tx_bytes)
        if not isinstance(items, list) or len(items) != 9:
            raise UnsupportedTxError(f"Legacy tx item count mismatch: {len(items)}")
        gas_limit = int.from_bytes(items[2], "big")
        return 0, gas_limit
    elif first_byte == 0x01:
        items = rlp_decode(raw_tx_bytes[1:])
        if not isinstance(items, list) or len(items) != 11:
            raise UnsupportedTxError(f"Type-1 tx item count mismatch: {len(items)}")
        gas_limit = int.from_bytes(items[4], "big")
        return 1, gas_limit
    elif first_byte == 0x02:
        items = rlp_decode(raw_tx_bytes[1:])
        if not isinstance(items, list) or len(items) != 12:
            raise UnsupportedTxError(f"Type-2 tx item count mismatch: {len(items)}")
        gas_limit = int.from_bytes(items[4], "big")
        return 2, gas_limit

    raise UnsupportedTxError(f"Unreachable transaction branch for prefix 0x{first_byte:02x}")


def pure_decode_signed_tx(raw_tx_bytes: bytes) -> DecodedSignedTx:
    """
    Decodes raw signed transaction bytes using pure Python.
    Strictly verifies signature recovery and hashes.
    Rejects Type 4, 0x64..0xbf system txs, and malformed inputs.
    """
    if not raw_tx_bytes:
        raise UnsupportedTxError("Empty raw transaction bytes")

    first_byte = raw_tx_bytes[0]
    tx_hash = "0x" + pure_keccak256(raw_tx_bytes).hex()

    if first_byte == 0x03:
        raise UnsupportedTxError("Type 3 (EIP-4844 BlobTx) not supported")
    elif first_byte == 0x04:
        raise UnsupportedTxType4Error("Type 4 (EIP-7702) explicitly unsupported; whole block rejected")
    elif 0x64 <= first_byte < 0xC0:
        raise UnsupportedTxError(f"Internal Arbitrum tx prefix 0x{first_byte:02x} unsupported for forward prediction")
    elif first_byte not in (0x01, 0x02) and first_byte < 0xC0:
        raise UnsupportedTxError(f"Unrecognized transaction type prefix 0x{first_byte:02x}")

    if first_byte >= 0xC0:
        # Legacy Transaction
        items = rlp_decode(raw_tx_bytes)
        if not isinstance(items, list) or len(items) != 9:
            raise UnsupportedTxError(f"Legacy tx item count mismatch: {len(items)}")
        nonce_b, gp_b, gl_b, to_b, val_b, data_b, v_b, r_b, s_b = items
        nonce = int.from_bytes(nonce_b, "big")
        gas_price = int.from_bytes(gp_b, "big")
        gas_limit = int.from_bytes(gl_b, "big")
        to_address = ("0x" + to_b.hex().lower()) if to_b else None
        value = int.from_bytes(val_b, "big")
        input_data = "0x" + data_b.hex()
        v = int.from_bytes(v_b, "big")
        r = int.from_bytes(r_b, "big")
        s = int.from_bytes(s_b, "big")

        if v >= 35:
            chain_id = (v - 35) // 2
            recid = (v - 35) % 2
            signing_items = [nonce_b, gp_b, gl_b, to_b, val_b, data_b, chain_id, b"", b""]
        else:
            chain_id = None
            recid = v - 27
            signing_items = [nonce_b, gp_b, gl_b, to_b, val_b, data_b]

        sighash = pure_keccak256(rlp_encode(signing_items))
        from_address = pure_ecrecover(sighash, recid, r, s)
        return DecodedSignedTx(
            tx_hash=tx_hash,
            from_address=from_address,
            to_address=to_address,
            value=value,
            nonce=nonce,
            gas_limit=gas_limit,
            tx_type=0,
            input_data=input_data,
            chain_id=chain_id,
            gas_price=gas_price,
            raw_bytes=raw_tx_bytes,
        )

    elif first_byte == 0x01:
        # Type 1 (EIP-2930)
        items = rlp_decode(raw_tx_bytes[1:])
        if not isinstance(items, list) or len(items) != 11:
            raise UnsupportedTxError(f"Type-1 tx item count mismatch: {len(items)}")
        cid_b, nonce_b, gp_b, gl_b, to_b, val_b, data_b, al, y_b, r_b, s_b = items
        chain_id = int.from_bytes(cid_b, "big")
        nonce = int.from_bytes(nonce_b, "big")
        gas_price = int.from_bytes(gp_b, "big")
        gas_limit = int.from_bytes(gl_b, "big")
        to_address = ("0x" + to_b.hex().lower()) if to_b else None
        value = int.from_bytes(val_b, "big")
        input_data = "0x" + data_b.hex()
        v = int.from_bytes(y_b, "big")
        r = int.from_bytes(r_b, "big")
        s = int.from_bytes(s_b, "big")

        signing_items = [cid_b, nonce_b, gp_b, gl_b, to_b, val_b, data_b, al]
        sighash = pure_keccak256(b"\x01" + rlp_encode(signing_items))
        from_address = pure_ecrecover(sighash, v, r, s)
        return DecodedSignedTx(
            tx_hash=tx_hash,
            from_address=from_address,
            to_address=to_address,
            value=value,
            nonce=nonce,
            gas_limit=gas_limit,
            tx_type=1,
            input_data=input_data,
            chain_id=chain_id,
            gas_price=gas_price,
            access_list=al,
            raw_bytes=raw_tx_bytes,
        )

    elif first_byte == 0x02:
        # Type 2 (EIP-1559)
        items = rlp_decode(raw_tx_bytes[1:])
        if not isinstance(items, list) or len(items) != 12:
            raise UnsupportedTxError(f"Type-2 tx item count mismatch: {len(items)}")
        cid_b, nonce_b, mp_b, mf_b, gl_b, to_b, val_b, data_b, al, y_b, r_b, s_b = items
        chain_id = int.from_bytes(cid_b, "big")
        nonce = int.from_bytes(nonce_b, "big")
        max_prio = int.from_bytes(mp_b, "big")
        max_fee = int.from_bytes(mf_b, "big")
        gas_limit = int.from_bytes(gl_b, "big")
        to_address = ("0x" + to_b.hex().lower()) if to_b else None
        value = int.from_bytes(val_b, "big")
        input_data = "0x" + data_b.hex()
        v = int.from_bytes(y_b, "big")
        r = int.from_bytes(r_b, "big")
        s = int.from_bytes(s_b, "big")

        signing_items = [cid_b, nonce_b, mp_b, mf_b, gl_b, to_b, val_b, data_b, al]
        sighash = pure_keccak256(b"\x02" + rlp_encode(signing_items))
        from_address = pure_ecrecover(sighash, v, r, s)
        return DecodedSignedTx(
            tx_hash=tx_hash,
            from_address=from_address,
            to_address=to_address,
            value=value,
            nonce=nonce,
            gas_limit=gas_limit,
            tx_type=2,
            input_data=input_data,
            chain_id=chain_id,
            max_fee_per_gas=max_fee,
            max_priority_fee_per_gas=max_prio,
            access_list=al,
            raw_bytes=raw_tx_bytes,
        )

    raise UnsupportedTxError(f"Unreachable transaction branch for prefix 0x{first_byte:02x}")


def extract_batch_raw_tx_bytes(raw_l2: bytes, depth: int = 0) -> List[bytes]:
    """
    Recursively extracts raw signed transaction byte slices from an L2 message payload.
    Does NOT decode or recover signatures.
    """
    if depth > MAX_BATCH_NESTING_DEPTH:
        raise UnsupportedTxError(f"Exceeded max batch nesting depth ({depth} > {MAX_BATCH_NESTING_DEPTH})")
    if not raw_l2:
        return []

    first_byte = raw_l2[0]
    if first_byte == L2_MSG_KIND_SIGNED_TX:
        return [raw_l2[1:]]
    elif first_byte == L2_MSG_KIND_BATCH:
        raw_txs: List[bytes] = []
        body = raw_l2[1:]
        offset = 0
        while offset < len(body):
            if offset + 8 > len(body):
                raise UnsupportedTxError("Batch segment length prefix truncated")
            seg_len = int.from_bytes(body[offset : offset + 8], "big")
            offset += 8
            if offset + seg_len > len(body):
                raise UnsupportedTxError(f"Batch segment body truncated: needs {seg_len}, available {len(body) - offset}")
            segment = body[offset : offset + seg_len]
            offset += seg_len
            sub_raws = extract_batch_raw_tx_bytes(segment, depth + 1)
            raw_txs.extend(sub_raws)
        return raw_txs
    else:
        raise UnsupportedTxError(f"Unsupported L2 message kind 0x{first_byte:02x} in batch stream")


def extract_batch_signed_txs(raw_l2: bytes, depth: int = 0) -> List[DecodedSignedTx]:
    """Backward-compatible extraction function."""
    raw_list = extract_batch_raw_tx_bytes(raw_l2, depth)
    return [pure_decode_signed_tx(r) for r in raw_list]


# ---------------------------------------------------------------------------
# Rate Limiter & P4 Guard
# ---------------------------------------------------------------------------

class SharedRateLimiter:
    """Thread-safe rate limiter."""

    def __init__(self, max_rps: float = 1.0) -> None:
        self.min_interval = 1.0 / max(0.1, min(10.0, max_rps))
        self._lock = threading.Lock()
        self._last_call = 0.0

    def acquire(self) -> None:
        with self._lock:
            now = time.monotonic()
            elapsed = now - self._last_call
            if elapsed < self.min_interval:
                time.sleep(self.min_interval - elapsed)
            self._last_call = time.monotonic()


def check_p4_window(guard_path: str) -> bool:
    """Returns True if P4_WINDOW marker exists."""
    return bool(guard_path and os.path.exists(guard_path))


# ---------------------------------------------------------------------------
# Formal Inputs Loading & Whitelist
# ---------------------------------------------------------------------------

def compute_sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def load_input_keys(path: str) -> Tuple[Set[str], str]:
    if not os.path.exists(path):
        raise FileNotFoundError(f"Input file not found: {path}")

    with open(path, "rb") as f:
        raw_bytes = f.read()

    file_sha256 = compute_sha256(raw_bytes)
    text = raw_bytes.decode("utf-8").strip()

    keys: Set[str] = set()
    if text.startswith("["):
        data = json.loads(text)
        if isinstance(data, list):
            for item in data:
                if isinstance(item, str):
                    s = item.strip().lower()
                    if s.startswith("0x") and len(s) in (42, 66) and not s[2:].replace("0", "") == "":
                        keys.add(s)
    elif text.startswith("{"):
        data = json.loads(text)
        if isinstance(data, dict):
            target_dict = data.get("pools", data)
            if isinstance(target_dict, dict):
                for k in target_dict.keys():
                    if isinstance(k, str):
                        s = k.strip().lower()
                        if s.startswith("0x") and len(s) in (42, 66) and not s[2:].replace("0", "") == "":
                            keys.add(s)
    else:
        for line in text.splitlines():
            clean = line.split("#")[0].strip().lower()
            if clean.startswith("0x") and len(clean) in (42, 66) and not clean[2:].replace("0", "") == "":
                keys.add(clean)

    if not keys:
        raise ValueError(f"No valid keys loaded from {path}")

    return keys, file_sha256


def derive_whitelist_intersection(pool_whitelist_file: str, watchlist_file: str) -> Dict[str, Any]:
    pw_keys, pw_sha256 = load_input_keys(pool_whitelist_file)
    wl_keys, wl_sha256 = load_input_keys(watchlist_file)

    intersection = pw_keys & wl_keys
    if not intersection:
        raise ValueError("Intersection of pool_whitelist and watchlist is empty (fail-closed)")

    v2v3_addrs = sorted([k for k in pw_keys if len(k) == 42])
    v4_pool_ids = sorted([k for k in pw_keys if len(k) == 66])

    return {
        "pool_whitelist_sha256": pw_sha256,
        "watchlist_sha256": wl_sha256,
        "total_whitelist": len(pw_keys),
        "total_watchlist": len(wl_keys),
        "intersection_total": len(intersection),
        "v2v3_addresses": v2v3_addrs,
        "v4_pool_ids": v4_pool_ids,
        "whitelist_set": pw_keys,
    }


# ---------------------------------------------------------------------------
# WebSocket Client (RFC 6455 + Deflate)
# ---------------------------------------------------------------------------

class _AuditedStage0WSClient:
    """
    Standard library WebSocket client supporting permessage-deflate (PMD).
    Captures mono_ns and wall_ns upon raw frame arrival before decompression.
    """

    def __init__(
        self,
        host: str,
        port: int,
        tls: bool = False,
        path: str = "/",
        enable_pmd: bool = False,
        timeout: float = 10.0,
        socket_registrar: Optional[Any] = None,
    ) -> None:
        self.socket_registrar = socket_registrar
        self.host = host
        self.port = port
        self.tls = tls
        self.path = path
        self.enable_pmd = enable_pmd

        raw_sock = socket.create_connection((host, port), timeout=timeout)
        if tls:
            ctx = ssl.create_default_context()
            self.sock: socket.socket = ctx.wrap_socket(raw_sock, server_hostname=host)
        else:
            self.sock = raw_sock

        if self.socket_registrar:
            self.socket_registrar.register_socket(self.sock)

        key = base64.b64encode(os.urandom(16)).decode()
        headers = [
            f"GET {path} HTTP/1.1",
            f"Host: {host if port in (80, 443) else f'{host}:{port}'}",
            "Upgrade: websocket",
            "Connection: Upgrade",
            f"Sec-WebSocket-Key: {key}",
            "Sec-WebSocket-Version: 13",
            "Arbitrum-Feed-Client-Version: 2",
        ]
        if enable_pmd:
            headers.append(
                "Sec-WebSocket-Extensions: permessage-deflate; client_no_context_takeover; server_no_context_takeover"
            )

        handshake = "\r\n".join(headers) + "\r\n\r\n"
        self.sock.sendall(handshake.encode())

        resp = b""
        while b"\r\n\r\n" not in resp:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("Connection closed during WebSocket handshake")
            resp += chunk

        header_bytes, self.b = resp.split(b"\r\n\r\n", 1)
        status_line = header_bytes.split(b"\r\n")[0]
        if b"101" not in status_line:
            raise ConnectionError(f"WebSocket upgrade rejected: {status_line.decode('latin1', errors='replace')}")

        accept_expected = base64.b64encode(
            hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()
        )
        if accept_expected.lower() not in header_bytes.lower():
            raise ConnectionError("Invalid Sec-WebSocket-Accept header")

        self.parts: List[bytes] = []
        self.z = zlib.decompressobj(-15) if enable_pmd else None
        self.reset_z = b"server_no_context_takeover" in header_bytes if enable_pmd else False
        self.compressed = False
        self.closed = False

    def send(self, payload: Any, op: int = 1) -> None:
        """Sends a WebSocket frame masked from client side."""
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        n = len(data)
        mask = os.urandom(4)
        h = bytes([128 | op, 128 | (n if n < 126 else 126 if n < 65536 else 127)])
        if n >= 126:
            h += struct.pack("!H" if n < 65536 else "!Q", n)
        self.sock.sendall(h + mask + bytes(x ^ mask[i % 4] for i, x in enumerate(data)))

    def pull_frames(self) -> List[Tuple[int, int, bytes]]:
        """
        Parses complete frames from buffered bytes.
        Returns list of tuples: (mono_ns, wall_ns, assembled_bytes).
        """
        messages: List[Tuple[int, int, bytes]] = []
        while len(self.b) >= 2:
            first, second = self.b[:2]
            n = second & 127
            pos = 2
            if n == 126:
                if len(self.b) < 4:
                    break
                n = struct.unpack("!H", self.b[2:4])[0]
                pos = 4
            elif n == 127:
                if len(self.b) < 10:
                    break
                n = struct.unpack("!Q", self.b[2:10])[0]
                pos = 10

            masked = second & 128
            if masked:
                pos += 4
            if n > 32 * 1024 * 1024:
                raise ValueError("oversized WebSocket frame")
            if len(self.b) < pos + n:
                break

            data = self.b[pos : pos + n]
            mask = self.b[pos - 4 : pos] if masked else None
            self.b = self.b[pos + n :]

            # Capture exact arrival timestamp prior to decompression or json parse
            arrival_mono = time.monotonic_ns()
            arrival_wall = time.time_ns()

            if masked and mask:
                data = bytes(v ^ mask[i % 4] for i, v in enumerate(data))

            op = first & 15
            fin = bool(first & 128)

            if op in (1, 2):
                self.compressed = bool(first & 64)

            if op == 9:  # PING
                self.send(data, op=10)  # PONG
                continue
            if op == 8:  # CLOSE
                self.closed = True
                raise EOFError("WebSocket server sent close frame")

            if op in (0, 1, 2):
                self.parts.append(data)
                if fin:
                    whole = b"".join(self.parts)
                    self.parts = []
                    if self.compressed and self.z:
                        whole = self.z.decompress(whole + b"\x00\x00\xff\xff")
                        if self.reset_z:
                            self.z = zlib.decompressobj(-15)
                    messages.append((arrival_mono, arrival_wall, whole))

        return messages

    def close(self) -> None:
        self.closed = True
        try:
            self.sock.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Collector Engine
# ---------------------------------------------------------------------------

# Parent adaptation: retain the T002-tested PMD/fragment parser and caller API.
class RawWSClient(_AuditedStage0WSClient):
    def pull_frames(self):
        return [(m,w,p.decode('utf-8')) for m,w,p in super().pull_frames()]
    def close(self):
        if self.socket_registrar:
            self.socket_registrar.unregister_socket(self.sock)
        super().close()

class JsonRpcClient:
    """Standard library HTTP JSON-RPC client."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 8547,
        timeout: float = 2.0,
        socket_registrar: Optional[Any] = None,
        guard_checker: Optional[Any] = None,
    ) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self.socket_registrar = socket_registrar
        self.guard_checker = guard_checker
        self.req_id = 0

    def call(
        self, method: str, params: list, custom_timeout: Optional[float] = None
    ) -> Tuple[Any, float, Optional[str], Dict[str, Any], Any]:
        """
        Executes RPC call.
        Returns (result, elapsed_ms, error_msg, raw_request_dict, raw_response_obj).
        Checks P4 / guard before calling.
        """
        if self.guard_checker and self.guard_checker():
            return None, 0.0, "aborted_due_to_p4_or_shutdown", {}, None

        self.req_id += 1
        payload = {
            "jsonrpc": "2.0",
            "id": self.req_id,
            "method": method,
            "params": params,
        }
        body = json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        conn = None
        t_start = time.monotonic()
        try:
            conn = http.client.HTTPConnection(
                self.host, self.port, timeout=custom_timeout or self.timeout
            )
            conn.connect()
            if self.socket_registrar and conn.sock:
                self.socket_registrar.register_socket(conn.sock)

            if self.guard_checker and self.guard_checker():
                conn.close()
                return None, 0.0, "aborted_due_to_p4_or_shutdown", payload, None

            conn.request("POST", "/", body=body, headers=headers)
            resp = conn.getresponse()
            resp_data = resp.read()
            elapsed_ms = (time.monotonic() - t_start) * 1000.0

            if resp.status != 200:
                return None, elapsed_ms, f"HTTP_{resp.status}_{resp_data.decode('utf-8', 'replace')}", payload, None

            res_obj = json.loads(resp_data.decode("utf-8"))
            if "error" in res_obj:
                return None, elapsed_ms, str(res_obj["error"]), payload, res_obj
            return res_obj.get("result"), elapsed_ms, None, payload, res_obj

        except Exception as ex:
            elapsed_ms = (time.monotonic() - t_start) * 1000.0
            return None, elapsed_ms, str(ex), payload, None
        finally:
            if conn:
                try:
                    if self.socket_registrar and conn.sock:
                        self.socket_registrar.unregister_socket(conn.sock)
                    conn.close()
                except Exception:
                    pass


# ---------------------------------------------------------------------------
# Inflight-Bounded Output Writer
# ---------------------------------------------------------------------------

class InflightBoundedWriter(threading.Thread):
    """
    Manages bounded inflight stdout writing.
    MAX_WRITER_QUEUE_BYTES (32 MiB) and MAX_WRITER_QUEUE_ITEMS (32768) apply to
    UNWRITTEN INFLIGHT QUEUE DATA.
    Non-blocking / select short polling on sys.stdout.buffer prevents orphan blocking.
    """

    def __init__(self, stop_event: threading.Event, on_overflow: Any) -> None:
        super().__init__(daemon=True, name="WriterThread")
        self.stop_event = stop_event
        self.on_overflow = on_overflow
        self._lock = threading.Lock()
        self._queue: List[bytes] = []
        self.inflight_bytes = 0
        self.inflight_items = 0
        self.total_written_bytes = 0
        self.total_written_items = 0

    def enqueue(self, record_dict: Dict[str, Any]) -> None:
        encoded = (json.dumps(record_dict, separators=(",", ":")) + "\n").encode("utf-8")
        length = len(encoded)

        with self._lock:
            if (
                self.inflight_bytes + length > MAX_WRITER_QUEUE_BYTES
                or self.inflight_items + 1 > MAX_WRITER_QUEUE_ITEMS
            ):
                # Hard overflow guard: never pass silently!
                self.on_overflow("writer_queue_overflow")
                return

            self._queue.append(encoded)
            self.inflight_bytes += length
            self.inflight_items += 1

    def run(self) -> None:
        # Parent fix: select readiness is insufficient for a whole blocking write.
        fd = sys.stdout.fileno()
        os.set_blocking(fd, False)
        drain_deadline = None
        while not self.stop_event.is_set() or self.has_inflight():
            if self.stop_event.is_set() and drain_deadline is None:
                drain_deadline = time.monotonic() + 10
            if drain_deadline and time.monotonic() > drain_deadline:
                return
            with self._lock:
                item = self._queue.pop(0) if self._queue else None
            if item is None:
                time.sleep(.01)
                continue
            offset = 0
            while offset < len(item):
                if self.stop_event.is_set() and drain_deadline is None:
                    drain_deadline = time.monotonic() + 10
                if drain_deadline and time.monotonic() > drain_deadline:
                    return
                try:
                    _, ready, _ = select.select([], [fd], [], .2)
                    if ready:
                        offset += os.write(fd, item[offset:offset+65536])
                except BlockingIOError:
                    continue
                except (BrokenPipeError, OSError):
                    self.on_overflow('stdout_closed')
                    return
            with self._lock:
                self.inflight_bytes -= len(item)
                self.inflight_items -= 1
                self.total_written_bytes += len(item)
                self.total_written_items += 1

    def has_inflight(self) -> bool:
        with self._lock:
            return self.inflight_items > 0


# ---------------------------------------------------------------------------
# Forward Shadow Engine
# ---------------------------------------------------------------------------

class FeedStage1Shadow:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.stop_event = threading.Event()

        # Lifecycle readiness & completion events
        self.feed_ready = threading.Event()
        self.node_ws_ready = threading.Event()
        self.ready_event = threading.Event()
        self.ready_mono = None
        self.exit_code = 1  # 0 ONLY on clean duration completion

        # Socket registry for immediate shutdown upon P4/guard
        self._sockets_lock = threading.Lock()
        self._active_sockets: Set[socket.socket] = set()

        # Inflight-bounded writer
        # Parent: writer closes only AFTER producers/end are queued.
        self.writer_stop_event = threading.Event()
        self.writer = InflightBoundedWriter(self.writer_stop_event, self._on_writer_overflow)

        # Bounded prediction queue (maxsize 1)
        self.prediction_queue: queue.Queue[Tuple[int, int, Dict[str, Any]]] = queue.Queue(maxsize=1)

        self.rate_limiter = SharedRateLimiter(max_rps=1.0)
        self.rpc_client = JsonRpcClient(
            host=args.rpc_host,
            port=args.rpc_port,
            timeout=2.0,
            socket_registrar=self,
            guard_checker=self.is_halted,
        )

        self.last_prediction_block_mono = 0.0
        self.current_head_number = 0
        self.head_lag_exceeded_count = 0

        self.whitelist_info: Dict[str, Any] = {}
        self.whitelist_set: Set[str] = set()

        # Metrics & Anti-Cheating records
        self.stats = {
            "feed_frames_received": 0,
            "prediction_blocks_enqueued": 0,
            "prediction_blocks_skipped": 0,
            "prediction_blocks_executed": 0,
            "prediction_txs_total": 0,
            "prediction_txs_diagnostic": 0,
            "prediction_txs_rejected": 0,
            "actual_logs_received": 0,
            "oracle_blocks_recorded": 0,
            "guard_stopped_reason": None,
        }

    def register_socket(self, sock: socket.socket) -> None:
        with self._sockets_lock:
            self._active_sockets.add(sock)

    def unregister_socket(self, sock: socket.socket) -> None:
        with self._sockets_lock:
            self._active_sockets.discard(sock)

    def shutdown_all_sockets(self) -> None:
        """Immediately shuts down and closes all active sockets."""
        with self._sockets_lock:
            for sock in list(self._active_sockets):
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except Exception:
                    pass
                try:
                    sock.close()
                except Exception:
                    pass
            self._active_sockets.clear()

    def is_halted(self) -> bool:
        return self.stop_event.is_set() or check_p4_window(self.args.guard_path)

    def _on_writer_overflow(self, reason: str) -> None:
        self.stats["guard_stopped_reason"] = reason
        self.stop_event.set()
        self.shutdown_all_sockets()
        # Parent fix: callback is under writer lock; never enqueue recursively.
        sys.stderr.write(json.dumps({"kind":"guard_halt", "reason":reason})+"\n")

    def emit(self, record: Dict[str, Any]) -> None:
        record["wall_ns"] = time.time_ns()
        self.writer.enqueue(record)

    def setup_inputs(self) -> None:
        if self.args.pool_whitelist and self.args.watchlist:
            self.whitelist_info = derive_whitelist_intersection(
                self.args.pool_whitelist,
                self.args.watchlist,
            )
            self.whitelist_set = self.whitelist_info["whitelist_set"]
            self.emit({
                "kind": "whitelist_init",
                "intersection_total": self.whitelist_info["intersection_total"],
                "v2v3_count": len(self.whitelist_info["v2v3_addresses"]),
                "v4_count": len(self.whitelist_info["v4_pool_ids"]),
                "pool_whitelist_sha256": self.whitelist_info["pool_whitelist_sha256"],
                "watchlist_sha256": self.whitelist_info["watchlist_sha256"],
            })
        else:
            self.whitelist_set = set()
            self.emit({
                "kind": "whitelist_init",
                "intersection_total": 0,
                "status": "DEGENERATE",
                "reason": "no_whitelist_inputs_provided",
            })

    def is_target_event(self, log: Dict[str, Any]) -> bool:
        """Determines if log matches whitelist target swap/sync criteria."""
        addr = (log.get("address") or "").lower()
        topics = log.get("topics") or []
        if not topics:
            return False
        topic0 = topics[0].lower()

        if addr == V4_POOL_MANAGER_ADDRESS and topic0 == TOPIC_V4_SWAP and len(topics) >= 2:
            pool_id = topics[1].lower()
            return pool_id in self.whitelist_set

        if addr in self.whitelist_set and topic0 in ALL_SWAP_SYNC_TOPICS:
            return True

        return False

    def run_prediction_worker(self) -> None:
        """Single worker processing bounded prediction queue with forward state simulation."""
        while not self.stop_event.is_set():
            try:
                item = self.prediction_queue.get(timeout=0.2)
            except queue.Empty:
                continue

            feed_recv_mono_ns, feed_recv_wall_ns, msg_obj = item

            # Parent: admission throttles fresh frames; never sleep on a retained frame.

            self._process_feed_block_prediction(feed_recv_mono_ns, feed_recv_wall_ns, msg_obj)

    def _process_feed_block_prediction(
        self, feed_recv_mono_ns: int, feed_recv_wall_ns: int, msg_obj: Dict[str, Any]
    ) -> None:
        decode_started_mono_ns = time.monotonic_ns()
        self.stats["prediction_blocks_executed"] += 1

        message_envelope = msg_obj.get("message", {}).get("message", {})
        header = message_envelope.get("header", {})

        # Issue 1 Fix: sequenceNumber is at msg_obj top level in official feed
        seq_num = msg_obj.get("sequenceNumber")
        if seq_num is None:
            seq_num = header.get("sequenceNumber", 0)

        header_kind = header.get("kind", -1)
        timestamp = header.get("timestamp")

        # Head lag check against node current_head_number
        if self.current_head_number > 0 and (seq_num - self.current_head_number) > 8:
            self.head_lag_exceeded_count += 1
            if self.head_lag_exceeded_count >= 3:
                self.stats["guard_stopped_reason"] = "head_lag_exceeded_over_8"
                self.emit({
                    "kind": "guard_halt",
                    "reason": "HEAD_LAG_EXCEEDED",
                    "feed_seq": seq_num,
                    "head_num": self.current_head_number,
                    "lag": seq_num - self.current_head_number,
                })
                self.stop_event.set()
                self.shutdown_all_sockets()
                return
        else:
            self.head_lag_exceeded_count = 0

        if header_kind != L1_MSG_KIND_L2_MESSAGE:
            self.stats["prediction_blocks_skipped"] += 1
            self.emit({
                "kind": "prediction_skip",
                "seq": seq_num,
                "reason": "unsupported_header_kind",
                "header_kind": header_kind,
            })
            return

        l2_msg_b64 = message_envelope.get("l2Msg", "")
        if not l2_msg_b64:
            self.stats["prediction_blocks_skipped"] += 1
            self.emit({
                "kind": "prediction_skip",
                "seq": seq_num,
                "reason": "missing_l2Msg_payload",
            })
            return

        # Issue 7 Fix: Check tx count and cumulative gas BEFORE ECDSA recovery
        try:
            raw_l2 = base64.b64decode(l2_msg_b64)
            raw_txs_bytes = extract_batch_raw_tx_bytes(raw_l2)
        except UnsupportedTxType4Error as ex:
            self.stats["prediction_blocks_skipped"] += 1
            self.stats["prediction_txs_rejected"] += 1
            self.emit({
                "kind": "prediction_skip",
                "seq": seq_num,
                "reason": "type4_detected_block_rejected",
                "error": str(ex),
            })
            return
        except Exception as ex:
            self.stats["prediction_blocks_skipped"] += 1
            self.emit({
                "kind": "prediction_skip",
                "seq": seq_num,
                "reason": "batch_extraction_failed",
                "error": str(ex),
            })
            return

        if len(raw_txs_bytes) > 8:
            self.stats["prediction_blocks_skipped"] += 1
            self.emit({
                "kind": "prediction_skip",
                "seq": seq_num,
                "reason": "tx_count_exceeded_quota",
                "tx_count": len(raw_txs_bytes),
                "threshold": 8,
            })
            return

        # Pre-check gas via lightweight RLP decode without secp256k1 recovery
        total_gas = 0
        try:
            for r_bytes in raw_txs_bytes:
                _, gas_limit = inspect_raw_tx_type_and_gas(r_bytes)
                total_gas += gas_limit
        except UnsupportedTxType4Error as ex:
            self.stats["prediction_blocks_skipped"] += 1
            self.stats["prediction_txs_rejected"] += 1
            self.emit({
                "kind": "prediction_skip",
                "seq": seq_num,
                "reason": "type4_detected_block_rejected",
                "error": str(ex),
            })
            return
        except Exception as ex:
            self.stats["prediction_blocks_skipped"] += 1
            self.emit({
                "kind": "prediction_skip",
                "seq": seq_num,
                "reason": "tx_rlp_inspection_failed",
                "error": str(ex),
            })
            return

        if total_gas > 25000000:
            self.stats["prediction_blocks_skipped"] += 1
            self.emit({
                "kind": "prediction_skip",
                "seq": seq_num,
                "reason": "gas_quota_exceeded",
                "tx_count": len(raw_txs_bytes),
                "total_gas": total_gas,
                "threshold": 25000000,
            })
            return

        # Now decode with ECDSA recovery only for verified blocks within quota
        try:
            signed_txs = [pure_decode_signed_tx(r) for r in raw_txs_bytes]
        except Exception as ex:
            self.stats["prediction_blocks_skipped"] += 1
            self.emit({
                "kind": "prediction_skip",
                "seq": seq_num,
                "reason": "ecdsa_recovery_failed",
                "error": str(ex),
            })
            return

        decode_done_mono_ns = time.monotonic_ns()
        prediction_started_mono_ns = time.monotonic_ns()
        parent_block_num = seq_num - 1 if seq_num > 0 else 0
        parent_block_hex = hex(parent_block_num)

        # blockOverrides validation
        block_overrides: Dict[str, Any] = {}
        if timestamp is not None:
            block_overrides["time"] = hex(int(timestamp)) if isinstance(timestamp, int) else timestamp
        else:
            block_overrides["context_missing"] = "feed_timestamp_unavailable"

        accumulated_state_overrides: Dict[str, Any] = {}
        prefix_complete = True
        prefix_error_reason: Optional[str] = None

        # Sequential prefix simulation
        for tx_idx, tx in enumerate(signed_txs):
            self.stats["prediction_txs_total"] += 1
            tx_audit: Dict[str, Any] = {"tx_index": tx_idx, "tx_hash": tx.tx_hash}

            if not prefix_complete:
                self.stats["prediction_txs_rejected"] += 1
                self.emit({
                    "kind": "prediction_result",
                    "feed_recv_mono_ns": feed_recv_mono_ns,
                    "decode_started_mono_ns": decode_started_mono_ns,
                    "decode_done_mono_ns": decode_done_mono_ns,
                    "prediction_started_mono_ns": prediction_started_mono_ns,
                    "prediction_done_mono_ns": time.monotonic_ns(),
                    "hash": tx.tx_hash,
                    "seq": seq_num,
                    "parent_block": parent_block_hex,
                    "prefix_length": tx_idx,
                    "prefix_complete": False,
                    "predicted_logs": [],
                    "oracle_diff_collected": False,
                    "oracle_status": "DEGENERATE_UNIMPLEMENTED",
                    "parent_hash_verification": "unverified_by_rpc",
                    "method_limits": {
                        "trace_call_semantics": "prefix_halted_due_to_prior_failure",
                        "gas_nonce_closure": "diagnostic",
                        "status": "diagnostic",
                    },
                    "error": f"Prefix halted due to prior error: {prefix_error_reason}",
                    "audit_traces": [tx_audit],
                })
                continue

            call_obj = {
                "from": tx.from_address,
                "to": tx.to_address,
                "gas": hex(tx.gas_limit),
                "value": hex(tx.value),
                "data": tx.input_data,
            }

            # Parent: preserve decoded signed fee/access-list fields in CallArgs.
            call_obj['nonce'] = hex(tx.nonce)
            if tx.gas_price is not None:
                call_obj['gasPrice'] = hex(tx.gas_price)
            if tx.max_fee_per_gas is not None:
                call_obj['maxFeePerGas'] = hex(tx.max_fee_per_gas)
                call_obj['maxPriorityFeePerGas'] = hex(tx.max_priority_fee_per_gas or 0)
            if tx.access_list:
                call_obj['accessList'] = [{'address':'0x'+item[0].hex(),
                    'storageKeys':['0x'+slot.hex() for slot in item[1]]} for item in tx.access_list]

            # Issue 2 Fix: Both callTracer and prestateTracer MUST execute from the exact same
            # before overrides! Deep-copy before overrides.
            before_overrides = copy.deepcopy(accumulated_state_overrides)

            # 1. prestateTracer diffMode
            prestate_config: Dict[str, Any] = {
                "tracer": "prestateTracer",
                "tracerConfig": {"diffMode": True},
                "timeout": "1s",
            }
            if before_overrides:
                prestate_config["stateOverrides"] = copy.deepcopy(before_overrides)
            if block_overrides and "time" in block_overrides:
                prestate_config["blockOverrides"] = block_overrides

            trace_res, pre_elapsed, pre_err, pre_req, pre_raw_resp = self.rpc_client.call(
                "debug_traceCall",
                [call_obj, parent_block_hex, prestate_config],
                custom_timeout=2.0,
            )
            tx_audit["prestate_elapsed_ms"] = pre_elapsed
            tx_audit["prestate_err"] = pre_err
            tx_audit["prestate_request"] = pre_req
            tx_audit["prestate_raw_response"] = pre_raw_resp

            if pre_err or trace_res is None:
                prefix_complete = False
                prefix_error_reason = f"prestateTracer failed: {pre_err}"
                tx_audit["failure_stage"] = "prestateTracer"
                self.stats["prediction_txs_rejected"] += 1
                self.emit({
                    "kind": "prediction_result",
                    "feed_recv_mono_ns": feed_recv_mono_ns,
                    "decode_started_mono_ns": decode_started_mono_ns,
                    "decode_done_mono_ns": decode_done_mono_ns,
                    "prediction_started_mono_ns": prediction_started_mono_ns,
                    "prediction_done_mono_ns": time.monotonic_ns(),
                    "hash": tx.tx_hash,
                    "seq": seq_num,
                    "parent_block": parent_block_hex,
                    "prefix_length": tx_idx,
                    "prefix_complete": False,
                    "predicted_logs": [],
                    "oracle_diff_collected": False,
                    "oracle_status": "DEGENERATE_UNIMPLEMENTED",
                    "parent_hash_verification": "unverified_by_rpc",
                    "method_limits": {
                        "trace_call_semantics": "prestate_tracer_call_failed",
                        "gas_nonce_closure": "diagnostic",
                        "status": "diagnostic",
                    },
                    "error": prefix_error_reason,
                    "audit_traces": [tx_audit],
                })
                continue

            # 2. callTracer withLog executed from the SAME before_overrides
            call_config: Dict[str, Any] = {
                "tracer": "callTracer",
                "tracerConfig": {"withLog": True},
                "timeout": "1s",
            }
            if before_overrides:
                call_config["stateOverrides"] = copy.deepcopy(before_overrides)
            if block_overrides and "time" in block_overrides:
                call_config["blockOverrides"] = block_overrides

            call_res, call_elapsed, call_err, call_req, call_raw_resp = self.rpc_client.call(
                "debug_traceCall",
                [call_obj, parent_block_hex, call_config],
                custom_timeout=2.0,
            )
            tx_audit["calltracer_elapsed_ms"] = call_elapsed
            tx_audit["calltracer_err"] = call_err
            tx_audit["calltracer_request"] = call_req
            tx_audit["calltracer_raw_response"] = call_raw_resp

            # Issue 10 Fix: Fail-closed on complete trace failure or revert logs
            if call_err or call_res is None or (isinstance(call_res, dict) and "error" in call_res):
                prefix_complete = False
                prefix_error_reason = f"callTracer failed: {call_err or call_res.get('error')}"
                tx_audit["failure_stage"] = "callTracer"
                self.stats["prediction_txs_rejected"] += 1
                self.emit({
                    "kind": "prediction_result",
                    "feed_recv_mono_ns": feed_recv_mono_ns,
                    "decode_started_mono_ns": decode_started_mono_ns,
                    "decode_done_mono_ns": decode_done_mono_ns,
                    "prediction_started_mono_ns": prediction_started_mono_ns,
                    "prediction_done_mono_ns": time.monotonic_ns(),
                    "hash": tx.tx_hash,
                    "seq": seq_num,
                    "parent_block": parent_block_hex,
                    "prefix_length": tx_idx,
                    "prefix_complete": False,
                    "predicted_logs": [],
                    "oracle_diff_collected": False,
                    "oracle_status": "DEGENERATE_UNIMPLEMENTED",
                    "parent_hash_verification": "unverified_by_rpc",
                    "method_limits": {
                        "trace_call_semantics": "call_tracer_call_failed",
                        "gas_nonce_closure": "diagnostic",
                        "status": "diagnostic",
                    },
                    "error": prefix_error_reason,
                    "audit_traces": [tx_audit],
                })
                continue

            # Extract whitelist logs, strictly excluding reverted subcalls
            predicted_whitelist_logs: List[Dict[str, Any]] = []
            if isinstance(call_res, dict):
                raw_logs = self._extract_call_tracer_logs(call_res)
                for rlog in raw_logs:
                    if self.is_target_event(rlog):
                        predicted_whitelist_logs.append(rlog)

            # Issue 10 Fix: Check for unsupported state deletion / modification
            has_unsupported_diff = False
            post_state = trace_res.get("post", {}) if isinstance(trace_res, dict) else {}
            pre_state = trace_res.get("pre", {}) if isinstance(trace_res, dict) else {}

            # Detect account deletions (present in pre but missing in post)
            for pre_addr in pre_state.keys():
                if pre_addr not in post_state:
                    has_unsupported_diff = True
                    break

            for post_addr, post_acct in post_state.items():
                if post_addr not in pre_state or 'code' in post_acct:
                    has_unsupported_diff = True  # Creation/code replacement not supported.
            for pre_addr, pre_acct in pre_state.items():
                if set(pre_acct.get('storage', {})) - set(post_state.get(pre_addr, {}).get('storage', {})):
                    has_unsupported_diff = True  # Unrepresented cleared storage must halt prefix.

            # Now accumulate post state diff to accumulated_state_overrides FOR NEXT TX ONLY
            for acct_addr, acct_mod in post_state.items():
                norm_addr = acct_addr.lower()
                if norm_addr not in accumulated_state_overrides:
                    accumulated_state_overrides[norm_addr] = {}

                storage_diff = acct_mod.get("storage", {})
                if storage_diff:
                    if "stateDiff" not in accumulated_state_overrides[norm_addr]:
                        accumulated_state_overrides[norm_addr]["stateDiff"] = {}
                    accumulated_state_overrides[norm_addr]["stateDiff"].update(storage_diff)

                if "balance" in acct_mod:
                    accumulated_state_overrides[norm_addr]["balance"] = acct_mod["balance"]
                if "nonce" in acct_mod:
                    accumulated_state_overrides[norm_addr]["nonce"] = hex(acct_mod["nonce"]) if isinstance(acct_mod["nonce"], int) else acct_mod["nonce"]

            if has_unsupported_diff:
                prefix_complete = False
                prefix_error_reason = "unsupported_state_diff"

            # Issue 3 Fix: NEVER label synthetic qualified; ALWAYS mark diagnostic
            self.stats["prediction_txs_diagnostic"] += 1

            self.emit({
                "kind": "prediction_result",
                "feed_recv_mono_ns": feed_recv_mono_ns,
                "decode_started_mono_ns": decode_started_mono_ns,
                "decode_done_mono_ns": decode_done_mono_ns,
                "prediction_started_mono_ns": prediction_started_mono_ns,
                "prediction_done_mono_ns": time.monotonic_ns(),
                "hash": tx.tx_hash,
                "seq": seq_num,
                "parent_block": parent_block_hex,
                "prefix_length": tx_idx,
                "prefix_complete": prefix_complete,
                "predicted_logs": predicted_whitelist_logs,
                "oracle_diff_collected": False,
                "oracle_status": "DEGENERATE_UNIMPLEMENTED",
                "parent_hash_verification": "unverified_by_rpc",
                "method_limits": {
                    "trace_call_semantics": (
                        "debug_traceCall does not exhaust signed nonce/gas balance; "
                        "intrinsic gas simplified; state overrides diffMode applied"
                    ),
                    "gas_nonce_closure": "diagnostic",
                    "status": "diagnostic",
                    "unsupported_diff": has_unsupported_diff,
                },
                "error": call_err,
                "audit_traces": [tx_audit],
            })

    def _extract_call_tracer_logs(self, call_node: Dict[str, Any]) -> List[Dict[str, Any]]:
        """
        Recursively extracts logs from callTracer.
        Issue 10 Fix: Subcalls with errors (e.g. reverted) are strictly pruned to avoid
        polluting predictions with reverted logs.
        """
        logs: List[Dict[str, Any]] = []
        if "error" in call_node:
            return logs  # Reverted call branch: omit all logs

        if "logs" in call_node and isinstance(call_node["logs"], list):
            for entry in call_node["logs"]:
                if isinstance(entry, dict):
                    logs.append({
                        "address": entry.get("address", "").lower(),
                        "topics": [t.lower() for t in entry.get("topics", [])],
                        "data": entry.get("data", ""),
                    })

        if "calls" in call_node and isinstance(call_node["calls"], list):
            for sub_call in call_node["calls"]:
                if isinstance(sub_call, dict):
                    logs.extend(self._extract_call_tracer_logs(sub_call))

        return logs

    def run_feed_receiver(self) -> None:
        """Main loop connecting to Sequencer WebSocket and queuing candidate blocks."""
        host = self.args.feed_host
        port = self.args.feed_port
        tls = not self.args.feed_no_tls
        path = self.args.feed_path

        ws = None
        try:
            if self.is_halted():
                return
            ws = RawWSClient(
                host, port, tls=tls, path=path, enable_pmd=True, timeout=10.0, socket_registrar=self
            )
            self.emit({"kind": "feed_connected", "host": host, "port": port, "tls": tls})

            while not self.stop_event.is_set():
                if check_p4_window(self.args.guard_path):
                    self.stop_event.set()
                    self.shutdown_all_sockets()
                    break

                r, _, _ = select.select([ws.sock], [], [], 0.2)
                if not r:
                    continue
                try:
                    chunk = ws.sock.recv(65536)
                except Exception as ex:
                    self.emit({"kind": "feed_error", "reason": f"socket_recv_failed: {ex}"})
                    break

                if not chunk:
                    self.emit({"kind": "feed_eof", "reason": "remote_closed"})
                    break
                ws.b += chunk

                frames = ws.pull_frames()
                for mono_ns, wall_ns, raw_payload in frames:
                    self.stats["feed_frames_received"] += 1
                    try:
                        doc = json.loads(raw_payload)
                    except Exception:
                        continue

                    # Extract first sequenceNumber if present
                    seq = None
                    if isinstance(doc, dict):
                        msgs = doc.get("messages")
                        if isinstance(msgs, list) and msgs and isinstance(msgs[0], dict):
                            seq = msgs[0].get("sequenceNumber")

                    # Issue 6 Fix: Emit full raw feed frame with mono/wall timestamps
                    self.emit({
                        "kind": "feed",
                        "mono_ns": mono_ns,
                        "wall_ns": wall_ns,
                        "seq": seq,
                        "raw": raw_payload,
                    })

                    if not self.feed_ready.is_set():
                        self.feed_ready.set()
                        self._check_ready()

                    # Put into bounded prediction queue
                    messages = doc.get("messages", [])
                    for msg in messages:
                        now_admit = time.monotonic()
                        if now_admit-self.last_prediction_block_mono < 2.0:
                            self.stats['prediction_blocks_skipped'] += 1
                            self.emit({'kind':'prediction_skip','seq':msg.get('sequenceNumber'),
                                       'reason':'arrival_rate_limit_no_retained_frame'})
                            continue
                        self.last_prediction_block_mono = now_admit
                        try:
                            self.prediction_queue.put_nowait((mono_ns, wall_ns, msg))
                            self.stats["prediction_blocks_enqueued"] += 1
                        except queue.Full:
                            self.stats["prediction_blocks_skipped"] += 1
                            m_seq = msg.get("sequenceNumber") or msg.get("message", {}).get("message", {}).get("header", {}).get("sequenceNumber", 0)
                            self.emit({
                                "kind": "prediction_skip",
                                "seq": m_seq,
                                "reason": "queue_full_bounded_max1",
                            })
        except Exception as ex:
            self.emit({"kind": "feed_connection_error", "error": str(ex)})
        finally:
            if not self.stop_event.is_set():
                self.stats["guard_stopped_reason"] = "channel_closed"
                self.stop_event.set()
                self.shutdown_all_sockets()
            if ws:
                ws.close()

    def run_node_ws_subscriber(self) -> None:
        """Independent WS connection to node 8548 for newHeads and whitelist logs."""
        host = self.args.node_ws_host
        port = self.args.node_ws_port
        ws = None
        try:
            if self.is_halted():
                return
            ws = RawWSClient(
                host, port, tls=False, path="/", enable_pmd=False, timeout=5.0, socket_registrar=self
            )
            self.emit({"kind": "node_ws_connected", "host": host, "port": port})

            # Subscriptions tracking: pending ACKs
            pending_acks: Dict[int, str] = {1: "newHeads"}
            ws.send({"jsonrpc": "2.0", "id": 1, "method": "eth_subscribe", "params": ["newHeads"]})

            sub_id = 2
            v2v3_addrs = self.whitelist_info.get("v2v3_addresses", [])
            if v2v3_addrs:
                pending_acks[sub_id] = "v2v3_logs"
                ws.send({
                    "jsonrpc": "2.0",
                    "id": sub_id,
                    "method": "eth_subscribe",
                    "params": [
                        "logs",
                        {
                            "address": v2v3_addrs,
                            "topics": [V2V3_SWAP_SYNC_TOPICS],
                        },
                    ],
                })
                sub_id += 1

            # Issue 8 Fix: Chunked V4 subscriptions (MAX_V4_POOLIDS_PER_FILTER=20)
            v4_pool_ids = self.whitelist_info.get("v4_pool_ids", [])
            for i in range(0, len(v4_pool_ids), MAX_V4_POOLIDS_PER_FILTER):
                chunk = v4_pool_ids[i : i + MAX_V4_POOLIDS_PER_FILTER]
                pending_acks[sub_id] = f"v4_logs_chunk_{i // MAX_V4_POOLIDS_PER_FILTER}"
                ws.send({
                    "jsonrpc": "2.0",
                    "id": sub_id,
                    "method": "eth_subscribe",
                    "params": [
                        "logs",
                        {
                            "address": [V4_POOL_MANAGER_ADDRESS],
                            "topics": [[TOPIC_V4_SWAP], chunk],
                        },
                    ],
                })
                sub_id += 1

            subscription_map: Dict[str, str] = {}

            while not self.stop_event.is_set():
                if check_p4_window(self.args.guard_path):
                    self.stop_event.set()
                    self.shutdown_all_sockets()
                    break

                r, _, _ = select.select([ws.sock], [], [], 0.2)
                if not r:
                    continue
                try:
                    chunk = ws.sock.recv(65536)
                except Exception:
                    break
                if not chunk:
                    break
                ws.b += chunk

                frames = ws.pull_frames()
                for mono_ns, wall_ns, payload in frames:
                    try:
                        doc = json.loads(payload)
                    except Exception:
                        continue

                    # Handle subscription ACKs
                    req_id = doc.get("id")
                    if req_id is not None and req_id in pending_acks:
                        sub_kind = pending_acks.pop(req_id)
                        sub_result = doc.get("result")
                        if not sub_result or doc.get("error"):
                            self.emit({"kind": "subscription_error", "stream": sub_kind, "doc": doc})
                            self.stop_event.set()
                            self.shutdown_all_sockets()
                            return
                        else:
                            subscription_map[sub_result] = sub_kind
                            self.emit({
                                "kind": "subscription_ack",
                                "id": req_id,
                                "stream": sub_kind,
                                "subscription": sub_result,
                            })

                        if not pending_acks and not self.node_ws_ready.is_set():
                            self.node_ws_ready.set()
                            self._check_ready()
                        continue

                    if "params" in doc and "result" in doc["params"]:
                        res = doc["params"]["result"]
                        if "number" in res and "hash" in res:
                            # newHead
                            block_num = int(res["number"], 16) if isinstance(res["number"], str) else res["number"]
                            self.current_head_number = block_num
                            self.emit({
                                "kind": "node_new_head",
                                "recv_mono_ns": mono_ns,
                                "number": block_num,
                                "block_hash": res.get("hash"),
                            })
                        elif "topics" in res:
                            # Issue 6 Fix: Include logIndex, transactionIndex, removed
                            self.stats["actual_logs_received"] += 1
                            self.emit({
                                "kind": "node_log",
                                "recv_mono_ns": mono_ns,
                                "address": res.get("address", "").lower(),
                                "topics": [t.lower() for t in res.get("topics", [])],
                                "data": res.get("data", ""),
                                "blockNumber": res.get("blockNumber"),
                                "blockHash": res.get("blockHash"),
                                "transactionHash": res.get("transactionHash"),
                                "logIndex": res.get("logIndex"),
                                "transactionIndex": res.get("transactionIndex"),
                                "removed": res.get("removed", False),
                            })
        except Exception as ex:
            self.emit({"kind": "node_ws_error", "error": str(ex)})
        finally:
            if not self.stop_event.is_set():
                self.stats["guard_stopped_reason"] = "channel_closed"
                self.stop_event.set()
                self.shutdown_all_sockets()
            if ws:
                ws.close()

    def _check_ready(self) -> None:
        """Emits ready event only when both feed is live and all node WS ACKs received."""
        if self.feed_ready.is_set() and self.node_ws_ready.is_set() and not self.ready_event.is_set():
            self.ready_mono = time.monotonic()
            self.ready_event.set()
            self.emit({
                "kind": "ready",
                "mono_ns": time.monotonic_ns(),
                "ready_time": time.time(),
            })

    def run_health_guard(self) -> None:
        """Polls P4 window and health metrics every 0.2s."""
        guard_path = self.args.guard_path
        start_mono = time.monotonic()
        target_duration = float(self.args.duration)
        last_health = 0.0

        while not self.stop_event.is_set():
            time.sleep(0.2)

            # 1. P4 Window Check
            if check_p4_window(guard_path):
                self.stats["guard_stopped_reason"] = "p4_window_detected"
                self.emit({"kind": "guard_halt", "reason": "P4_WINDOW_DETECTED", "guard_path": guard_path})
                self.stop_event.set()
                self.shutdown_all_sockets()
                break

            # 2. Duration Check
            if self.ready_mono is not None and (time.monotonic() - self.ready_mono) >= target_duration:
                self.stats["guard_stopped_reason"] = "target_duration_completed"
                self.exit_code = 0  # Clean duration completion exit 0
                self.emit({"kind": "run_completed", "duration_sec": target_duration})
                self.stop_event.set()
                self.shutdown_all_sockets()
                break

            if self.ready_mono is None and time.monotonic()-start_mono > 30:
                self.stats["guard_stopped_reason"] = "ready_timeout"
                self.stop_event.set()
                self.shutdown_all_sockets()
                break

            # 3. System Load Guard
            try:
                load1 = os.getloadavg()[0]
                if time.monotonic()-last_health >= 5:
                    last_health = time.monotonic()
                    self.emit({"kind":"health","mono_ns":time.monotonic_ns(),"loadavg":list(os.getloadavg()),"head":self.current_head_number})
                if load1 > 8.0:
                    self.stats["guard_stopped_reason"] = f"loadavg_exceeded_{load1:.2f}"
                    self.emit({"kind": "guard_halt", "reason": "LOADAVG_EXCEEDED", "load1": load1})
                    self.stop_event.set()
                    self.shutdown_all_sockets()
                    break
            except (AttributeError, OSError):
                pass

    def run(self) -> int:
        self.writer.start()
        self.emit({"kind": "shadow_start", "args": vars(self.args)})
        self.setup_inputs()

        pred_thread = threading.Thread(target=self.run_prediction_worker, daemon=True, name="PredictionWorker")
        feed_thread = threading.Thread(target=self.run_feed_receiver, daemon=True, name="FeedReceiver")
        node_thread = threading.Thread(target=self.run_node_ws_subscriber, daemon=True, name="NodeSubscriber")
        guard_thread = threading.Thread(target=self.run_health_guard, daemon=True, name="HealthGuard")

        pred_thread.start()
        feed_thread.start()
        node_thread.start()
        guard_thread.start()

        guard_thread.join()

        self.stop_event.set()
        self.shutdown_all_sockets()

        # Parent: producers must stop before final output is drained.
        pred_thread.join(timeout=3.0)
        feed_thread.join(timeout=2.0)
        node_thread.join(timeout=2.0)

        # Emit end record to stdout before writer exits
        self.emit({
            "kind": "end",
            "exit_code": self.exit_code,
            "mono_ns": time.monotonic_ns(),
            "reason": self.stats.get("guard_stopped_reason"),
        })

        self.writer_stop_event.set()
        self.writer.join(timeout=12.0)
        if self.writer.is_alive() or self.writer.has_inflight():
            self.exit_code = 3

        summary = {
            "kind": "shadow_summary",
            "stats": self.stats,
            "exit_code": self.exit_code,
            "writer_items": self.writer.total_written_items,
            "writer_bytes": self.writer.total_written_bytes,
        }
        sys.stderr.write(json.dumps(summary, indent=2) + "\n")
        return self.exit_code


# ---------------------------------------------------------------------------
# CLI Argument Parsing
# ---------------------------------------------------------------------------

def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Stage 1 Live Forward Shadow Engine")
    parser.add_argument("--feed-host", default="feed.mainnet.chain.robinhood.com")
    parser.add_argument("--feed-port", type=int, default=443)
    parser.add_argument("--feed-no-tls", action="store_true")
    parser.add_argument("--feed-path", default="/")
    parser.add_argument("--node-ws-host", default="127.0.0.1")
    parser.add_argument("--node-ws-port", type=int, default=8548)
    parser.add_argument("--rpc-host", default="127.0.0.1")
    parser.add_argument("--rpc-port", type=int, default=8547)
    parser.add_argument("--guard-path", default="/data/census_work/P4_WINDOW")
    parser.add_argument("--pool-whitelist", default="/home/ubuntu/rhlive/inputs/pool_whitelist.json")
    parser.add_argument("--watchlist", default="/home/ubuntu/rhlive/inputs/watchlist.json")
    parser.add_argument("--duration", type=float, default=1800.0, help="Run duration in seconds (default 30m)")
    parser.add_argument("--pilot", action="store_true", help="Short pilot test mode (sets duration=10s)")
    args = parser.parse_args(argv)
    if args.pilot:
        args.duration = 10.0
    return args


if __name__ == "__main__":
    cli_args = parse_args()
    engine = FeedStage1Shadow(cli_args)
    sys.exit(engine.run())
