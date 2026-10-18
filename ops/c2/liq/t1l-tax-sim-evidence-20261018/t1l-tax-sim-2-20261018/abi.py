#!/usr/bin/env python3
"""ABI encoding/decoding and Keccak-256 implementation for T1L tax simulation.

Pure Python 3 standard library only.
"""
from __future__ import annotations

import sys

# Pure Python keccak256 implementation (standard EVM SHA3)
_RC = [
    0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000,
    0x000000000000808B, 0x0000000080000001, 0x8000000080008081, 0x8000000000008009,
    0x000000000000008A, 0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
    0x000000008000808B, 0x800000000000008B, 0x8000000000008089, 0x8000000000008003,
    0x8000000000008002, 0x8000000000000080, 0x000000000000800A, 0x800000008000000A,
    0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008,
]
_ROT = [
    [0, 36, 3, 41, 18],
    [1, 44, 10, 45, 2],
    [62, 6, 43, 15, 61],
    [28, 55, 25, 21, 56],
    [27, 20, 39, 8, 14],
]
_M = (1 << 64) - 1


def _f(s):
    for rc in _RC:
        c = [s[x][0] ^ s[x][1] ^ s[x][2] ^ s[x][3] ^ s[x][4] for x in range(5)]
        d = [c[(x - 1) % 5] ^ (((c[(x + 1) % 5] << 1) | (c[(x + 1) % 5] >> 63)) & _M) for x in range(5)]
        s = [[s[x][y] ^ d[x] for y in range(5)] for x in range(5)]
        b = [[0] * 5 for _ in range(5)]
        for x in range(5):
            for y in range(5):
                v, r = s[x][y], _ROT[x][y]
                b[y][(2 * x + 3 * y) % 5] = ((v << r) | (v >> (64 - r))) & _M if r else v
        s = [[b[x][y] ^ ((~b[(x + 1) % 5][y]) & b[(x + 2) % 5][y]) for y in range(5)] for x in range(5)]
        s[0][0] ^= rc
    return s


def keccak256(data: bytes) -> bytes:
    rate = 136
    p = bytearray(data) + b"\x01"
    while len(p) % rate:
        p += b"\x00"
    p[-1] |= 0x80
    s = [[0] * 5 for _ in range(5)]
    for off in range(0, len(p), rate):
        for i in range(rate // 8):
            s[i % 5][i // 5] ^= int.from_bytes(p[off + 8 * i: off + 8 * i + 8], "little")
        s = _f(s)
    out = b"".join(s[i % 5][i // 5].to_bytes(8, "little") for i in range(4))
    return out[:32]


def pad_address(addr: str) -> str:
    cleaned = addr.lower().strip()
    if cleaned.startswith("0x"):
        cleaned = cleaned[2:]
    return cleaned.rjust(64, "0")


def pad_uint256(val: int) -> str:
    h = hex(val)[2:]
    return h.rjust(64, "0")


def encode_balance_of(addr: str) -> str:
    """balanceOf(address) -> 0x70a08231 + address left-padded to 32 bytes."""
    return "0x70a08231" + pad_address(addr)


def encode_transfer(to_addr: str, amount: int) -> str:
    """transfer(address,uint256) -> 0xa9059cbb + address(32B) + amount(32B)."""
    return "0xa9059cbb" + pad_address(to_addr) + pad_uint256(amount)


def encode_allowance(owner: str, spender: str) -> str:
    """allowance(address,address) -> 0xdd62ed3e + owner(32B) + spender(32B)."""
    return "0xdd62ed3e" + pad_address(owner) + pad_address(spender)


def encode_transfer_from(sender: str, recipient: str, amount: int) -> str:
    """transferFrom(address,address,uint256) -> 0x23b872dd + sender(32B) + recipient(32B) + amount(32B)."""
    return "0x23b872dd" + pad_address(sender) + pad_address(recipient) + pad_uint256(amount)


def decode_uint256(hex_str: str) -> int:
    """Decode uint256 from return data or log data."""
    cleaned = hex_str.strip()
    if cleaned.startswith("0x"):
        cleaned = cleaned[2:]
    if not cleaned:
        return 0
    return int(cleaned, 16)


# Self-test when run directly or imported
def verify_keccak() -> str:
    expected = "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"
    actual = keccak256(b"").hex()
    assert actual == expected, f"Keccak self-test failed: expected {expected}, got {actual}"
    return actual


if __name__ == "__main__":
    res = verify_keccak()
    print(f"Keccak-256 self-test passed: keccak256('') = {res}")
