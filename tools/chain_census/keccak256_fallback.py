"""Dependency-free Ethereum Keccak-256 fallback.

This implements Keccak-f[1600] with the 136-byte Keccak-256 rate and the
Ethereum domain-separation/padding byte 0x01. It is not FIPS SHA3-256.
"""

from __future__ import annotations

_MASK64 = (1 << 64) - 1
_RATE_BYTES = 136

# R[x][y] rotation offsets from the Keccak-f[1600] permutation.
_ROT = (
    (0, 36, 3, 41, 18),
    (1, 44, 10, 45, 2),
    (62, 6, 43, 15, 61),
    (28, 55, 25, 21, 56),
    (27, 20, 39, 8, 14),
)

_ROUND_CONSTANTS = (
    0x0000000000000001, 0x0000000000008082, 0x800000000000808A,
    0x8000000080008000, 0x000000000000808B, 0x0000000080000001,
    0x8000000080008081, 0x8000000000008009, 0x000000000000008A,
    0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
    0x000000008000808B, 0x800000000000008B, 0x8000000000008089,
    0x8000000000008003, 0x8000000000008002, 0x8000000000000080,
    0x000000000000800A, 0x800000008000000A, 0x8000000080008081,
    0x8000000000008080, 0x0000000080000001, 0x8000000080008008,
)


def _rotl64(value: int, offset: int) -> int:
    if offset == 0:
        return value & _MASK64
    return ((value << offset) | (value >> (64 - offset))) & _MASK64


def _keccak_f1600(state: list[int]) -> None:
    """Apply the 24 Keccak-f[1600] rounds to 25 little-endian lanes."""
    for round_constant in _ROUND_CONSTANTS:
        column = [state[x] ^ state[x + 5] ^ state[x + 10] ^ state[x + 15] ^ state[x + 20]
                  for x in range(5)]
        delta = [column[(x - 1) % 5] ^ _rotl64(column[(x + 1) % 5], 1)
                 for x in range(5)]
        for y in range(5):
            for x in range(5):
                state[x + 5 * y] ^= delta[x]

        moved = [0] * 25
        for y in range(5):
            for x in range(5):
                moved[y + 5 * ((2 * x + 3 * y) % 5)] = _rotl64(state[x + 5 * y], _ROT[x][y])

        for y in range(5):
            row = 5 * y
            for x in range(5):
                state[row + x] = (moved[row + x] ^ ((~moved[row + (x + 1) % 5]) & moved[row + (x + 2) % 5])) & _MASK64
        state[0] ^= round_constant


def keccak256(data: bytes) -> bytes:
    """Return Ethereum Keccak-256 digest bytes for ``data``.

    The function accepts bytes only and does not call a native extension or any
    other digest implementation.
    """
    if not isinstance(data, bytes):
        raise TypeError("keccak256 expects bytes")

    padded = bytearray(data)
    padded.append(0x01)  # Ethereum Keccak domain suffix (not SHA3's 0x06).
    padded.extend(b"\x00" * ((_RATE_BYTES - (len(padded) % _RATE_BYTES)) % _RATE_BYTES))
    padded[-1] |= 0x80

    state = [0] * 25
    for offset in range(0, len(padded), _RATE_BYTES):
        block = padded[offset:offset + _RATE_BYTES]
        for lane in range(_RATE_BYTES // 8):
            start = lane * 8
            state[lane] ^= int.from_bytes(block[start:start + 8], "little")
        _keccak_f1600(state)

    output = bytearray()
    for lane in state[:_RATE_BYTES // 8]:
        output.extend(lane.to_bytes(8, "little"))
    return bytes(output[:32])


def keccak256_hex(data: bytes) -> str:
    return "0x" + keccak256(data).hex()
