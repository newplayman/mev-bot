#!/usr/bin/env python3
"""
feed_stage1_native_crypto.py - Native Libcrypto Secp256k1 Ecrecover & Keccak Acceleration

SELF005: Feasibility verification of native library acceleration for public signature recovery.
Provides drop-in replacement for pure_ecrecover in feed_stage1_shadow.py using standard
library ctypes to call installed OpenSSL libcrypto EC/BN arithmetic.

Strict Constraints:
- Pure Python standard library (ctypes) only.
- No private key or signing APIs; inputs strictly limited to (msg_hash, v, r, s).
- Static library search without child processes (find_library prohibited).
- Strict bounds, curve membership, and point-at-infinity checks.
- Failclosed when library is unavailable.
- Keccak-256 probing with strict distinction from NIST SHA3-256.
"""

import os
import sys
import ctypes
from typing import Optional, Tuple, List

# ---------------------------------------------------------------------------
# secp256k1 Curve Constants
# ---------------------------------------------------------------------------
SECP_P = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F
SECP_N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
NID_SECP256K1 = 714
POINT_CONVERSION_UNCOMPRESSED = 4

KECCAK256_EMPTY_HEX = "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"
SHA3_256_EMPTY_HEX = "a7ffc6f8bf1ed76651c14756a061d662f580ff4de43b49fa82d80a4b80f8434a"

# ---------------------------------------------------------------------------
# Pure Python Fallbacks (for stand-alone execution and self-contained SSH stdin)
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


def pure_ecrecover_fallback(msg_hash: bytes, v: int, r: int, s: int) -> str:
    """Pure Python secp256k1 recovery matching feed_stage1_shadow.pure_ecrecover."""
    if len(msg_hash) != 32:
        raise ValueError("msg_hash must be exactly 32 bytes")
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
    e_g = _point_mul(e, (0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798,
                         0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8))
    neg_e_g = (e_g[0], (SECP_P - e_g[1]) % SECP_P) if e_g else None
    diff = _point_add(s_r, neg_e_g)
    pt_q = _point_mul(r_inv, diff)
    if pt_q is None:
        raise ValueError("Failed to recover public key point Q")
    pub_bytes = pt_q[0].to_bytes(32, "big") + pt_q[1].to_bytes(32, "big")
    addr_bytes = pure_keccak256(pub_bytes)[-20:]
    return "0x" + addr_bytes.hex().lower()


# ---------------------------------------------------------------------------
# Native Libcrypto Discovery & ctypes Binding
# ---------------------------------------------------------------------------
CANDIDATE_LIB_PATHS = [
    # macOS
    "/opt/homebrew/opt/openssl@3/lib/libcrypto.dylib",
    "/usr/local/opt/openssl@3/lib/libcrypto.dylib",
    "/opt/homebrew/lib/libcrypto.dylib",
    "/usr/local/lib/libcrypto.dylib",
    "/usr/lib/libcrypto.dylib",
    # Linux (x86_64, aarch64)
    "/usr/lib/x86_64-linux-gnu/libcrypto.so.3",
    "/usr/lib/x86_64-linux-gnu/libcrypto.so.1.1",
    "/usr/lib64/libcrypto.so.3",
    "/usr/lib64/libcrypto.so.1.1",
    "/lib/x86_64-linux-gnu/libcrypto.so.3",
    "/lib/x86_64-linux-gnu/libcrypto.so.1.1",
    "/usr/lib/aarch64-linux-gnu/libcrypto.so.3",
    "/usr/lib/aarch64-linux-gnu/libcrypto.so.1.1",
    "/lib/aarch64-linux-gnu/libcrypto.so.3",
    "/lib/aarch64-linux-gnu/libcrypto.so.1.1",
    "libcrypto.so.3",
    "libcrypto.so.1.1",
]


class NativeCryptoLoader:
    """Manages ctypes binding to libcrypto without subprocess discovery."""

    def __init__(self) -> None:
        self.lib: Optional[ctypes.CDLL] = None
        self.lib_path: Optional[str] = None
        self.openssl_version: str = "unavailable"
        self.has_native_keccak: bool = False
        self.keccak_backend_desc: str = "uninitialized"
        self._group: Optional[ctypes.c_void_p] = None
        self._order: Optional[ctypes.c_void_p] = None
        self._keccak_md: Optional[ctypes.c_void_p] = None

        self._load_library()
        if self.lib is not None:
            self._bind_symbols()
            self._init_secp256k1_group()
            self._probe_keccak()

    def _load_library(self) -> None:
        for path in CANDIDATE_LIB_PATHS:
            try:
                # If path contains separator, verify file exists before attempting CDLL
                if "/" in path and not os.path.exists(path):
                    continue
                cdll = ctypes.CDLL(path)
                self.lib = cdll
                self.lib_path = path
                break
            except Exception:
                continue

        if self.lib is not None:
            version_fn = getattr(self.lib, "OpenSSL_version", None)
            if version_fn:
                version_fn.argtypes = [ctypes.c_int]
                version_fn.restype = ctypes.c_char_p
                try:
                    self.openssl_version = version_fn(0).decode("utf-8", errors="replace")
                except Exception:
                    self.openssl_version = "unknown"

    def _bind_symbols(self) -> None:
        lib = self.lib
        assert lib is not None

        # BIGNUM methods
        lib.BN_new.argtypes = []
        lib.BN_new.restype = ctypes.c_void_p

        lib.BN_free.argtypes = [ctypes.c_void_p]
        lib.BN_free.restype = None

        lib.BN_bin2bn.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p]
        lib.BN_bin2bn.restype = ctypes.c_void_p

        lib.BN_set_word.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        lib.BN_set_word.restype = ctypes.c_int

        lib.BN_CTX_new.argtypes = []
        lib.BN_CTX_new.restype = ctypes.c_void_p

        lib.BN_CTX_free.argtypes = [ctypes.c_void_p]
        lib.BN_CTX_free.restype = None

        lib.BN_CTX_start.argtypes = [ctypes.c_void_p]
        lib.BN_CTX_start.restype = None

        lib.BN_CTX_end.argtypes = [ctypes.c_void_p]
        lib.BN_CTX_end.restype = None

        lib.BN_CTX_get.argtypes = [ctypes.c_void_p]
        lib.BN_CTX_get.restype = ctypes.c_void_p

        lib.BN_mod_inverse.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        lib.BN_mod_inverse.restype = ctypes.c_void_p

        lib.BN_mod_mul.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        lib.BN_mod_mul.restype = ctypes.c_int

        lib.BN_mod_sub.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        lib.BN_mod_sub.restype = ctypes.c_int

        # EC methods
        lib.EC_GROUP_new_by_curve_name.argtypes = [ctypes.c_int]
        lib.EC_GROUP_new_by_curve_name.restype = ctypes.c_void_p

        lib.EC_GROUP_free.argtypes = [ctypes.c_void_p]
        lib.EC_GROUP_free.restype = None

        lib.EC_GROUP_get_order.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        lib.EC_GROUP_get_order.restype = ctypes.c_int

        lib.EC_POINT_new.argtypes = [ctypes.c_void_p]
        lib.EC_POINT_new.restype = ctypes.c_void_p

        lib.EC_POINT_free.argtypes = [ctypes.c_void_p]
        lib.EC_POINT_free.restype = None

        lib.EC_POINT_oct2point.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_void_p]
        lib.EC_POINT_oct2point.restype = ctypes.c_int

        lib.EC_POINT_point2oct.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_void_p]
        lib.EC_POINT_point2oct.restype = ctypes.c_size_t

        lib.EC_POINT_mul.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        lib.EC_POINT_mul.restype = ctypes.c_int

        lib.EC_POINT_is_at_infinity.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        lib.EC_POINT_is_at_infinity.restype = ctypes.c_int

        lib.EC_POINT_is_on_curve.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        lib.EC_POINT_is_on_curve.restype = ctypes.c_int

        # EVP Digest methods (for optional Keccak probing)
        if hasattr(lib, "EVP_MD_fetch"):
            lib.EVP_MD_fetch.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]
            lib.EVP_MD_fetch.restype = ctypes.c_void_p
        if hasattr(lib, "EVP_MD_free"):
            lib.EVP_MD_free.argtypes = [ctypes.c_void_p]
            lib.EVP_MD_free.restype = None
        if hasattr(lib, "EVP_get_digestbyname"):
            lib.EVP_get_digestbyname.argtypes = [ctypes.c_char_p]
            lib.EVP_get_digestbyname.restype = ctypes.c_void_p

        lib.EVP_MD_CTX_new.argtypes = []
        lib.EVP_MD_CTX_new.restype = ctypes.c_void_p

        lib.EVP_MD_CTX_free.argtypes = [ctypes.c_void_p]
        lib.EVP_MD_CTX_free.restype = None

        lib.EVP_DigestInit_ex.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        lib.EVP_DigestInit_ex.restype = ctypes.c_int

        lib.EVP_DigestUpdate.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t]
        lib.EVP_DigestUpdate.restype = ctypes.c_int

        lib.EVP_DigestFinal_ex.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.POINTER(ctypes.c_uint)]
        lib.EVP_DigestFinal_ex.restype = ctypes.c_int

    def _init_secp256k1_group(self) -> None:
        lib = self.lib
        assert lib is not None
        self._group = lib.EC_GROUP_new_by_curve_name(NID_SECP256K1)
        if not self._group:
            raise RuntimeError("Failed to initialize secp256k1 EC_GROUP from libcrypto")
        ctx = lib.BN_CTX_new()
        try:
            self._order = lib.BN_new()
            if lib.EC_GROUP_get_order(self._group, self._order, ctx) != 1:
                raise RuntimeError("Failed to retrieve secp256k1 group order")
        finally:
            lib.BN_CTX_free(ctx)

    def _probe_keccak(self) -> None:
        """
        Probes OpenSSL for native KECCAK-256 digest support.
        Strictly distinguishes Keccak-256 from NIST SHA3-256 using known test vectors.
        """
        lib = self.lib
        assert lib is not None

        md = None
        fetch_fn = getattr(lib, "EVP_MD_fetch", None)
        if fetch_fn:
            md = fetch_fn(None, b"KECCAK-256", None)
        if not md:
            get_fn = getattr(lib, "EVP_get_digestbyname", None)
            if get_fn:
                md = get_fn(b"KECCAK-256")

        if not md:
            self.has_native_keccak = False
            self.keccak_backend_desc = "libcrypto lacks KECCAK-256; pure Python Keccak retained"
            return

        # Verification with empty test vector
        ctx = lib.EVP_MD_CTX_new()
        if not ctx:
            self.has_native_keccak = False
            self.keccak_backend_desc = "EVP_MD_CTX_new failed; pure Python Keccak retained"
            return

        try:
            init_res = lib.EVP_DigestInit_ex(ctx, md, None)
            upd_res = lib.EVP_DigestUpdate(ctx, b"", 0)
            out_buf = ctypes.create_string_buffer(64)
            out_len = ctypes.c_uint()
            fin_res = lib.EVP_DigestFinal_ex(ctx, out_buf, ctypes.byref(out_len))

            if init_res != 1 or upd_res != 1 or fin_res != 1 or out_len.value != 32:
                self.has_native_keccak = False
                self.keccak_backend_desc = "EVP execution error; pure Python Keccak retained"
                return

            digest_hex = out_buf.raw[: out_len.value].hex()
            if digest_hex == SHA3_256_EMPTY_HEX:
                # Collision with NIST SHA3-256 detected - MUST REJECT
                self.has_native_keccak = False
                self.keccak_backend_desc = "Digest produced NIST SHA3-256, NOT Keccak-256; strictly rejected"
                return

            if digest_hex == KECCAK256_EMPTY_HEX:
                self.has_native_keccak = True
                self._keccak_md = md
                self.keccak_backend_desc = f"Verified native OpenSSL KECCAK-256 ({self.openssl_version})"
            else:
                self.has_native_keccak = False
                self.keccak_backend_desc = f"Digest mismatch (got {digest_hex[:8]}...); pure Python Keccak retained"
        finally:
            lib.EVP_MD_CTX_free(ctx)


# Global singleton instance
_LOADER = NativeCryptoLoader()


def get_crypto_loader() -> NativeCryptoLoader:
    return _LOADER


def native_keccak256(data: bytes) -> bytes:
    """Computes Keccak-256 using OpenSSL EVP if verified, otherwise pure Python."""
    loader = _LOADER
    if loader.has_native_keccak and loader._keccak_md is not None and loader.lib is not None:
        lib = loader.lib
        ctx = lib.EVP_MD_CTX_new()
        if not ctx:
            return pure_keccak256(data)
        try:
            if lib.EVP_DigestInit_ex(ctx, loader._keccak_md, None) != 1:
                return pure_keccak256(data)
            if data:
                if lib.EVP_DigestUpdate(ctx, data, len(data)) != 1:
                    return pure_keccak256(data)
            else:
                lib.EVP_DigestUpdate(ctx, b"", 0)
            out_buf = ctypes.create_string_buffer(64)
            out_len = ctypes.c_uint()
            if lib.EVP_DigestFinal_ex(ctx, out_buf, ctypes.byref(out_len)) != 1:
                return pure_keccak256(data)
            return out_buf.raw[: out_len.value]
        finally:
            lib.EVP_MD_CTX_free(ctx)
    return pure_keccak256(data)


def native_ecrecover(msg_hash: bytes, v: int, r: int, s: int) -> str:
    """
    Recovers Ethereum address (0x...) from 32-byte message hash and signature (v, r, s).
    Interface perfectly matches tools/feed_stage1_shadow.pure_ecrecover.

    Failclosed Guarantee:
    If libcrypto is not available, raises RuntimeError immediately.
    If r, s, v are out of valid bounds or curve checks fail, raises ValueError.
    """
    loader = _LOADER
    if loader.lib is None or loader._group is None or loader._order is None:
        raise RuntimeError("libcrypto secp256k1 backend is not available (failclosed)")

    if len(msg_hash) != 32:
        raise ValueError(f"msg_hash must be exactly 32 bytes, got {len(msg_hash)}")

    if not (0 < r < SECP_N and 0 < s < SECP_N):
        raise ValueError("Signature parameters r or s outside valid curve order")

    # Strict normalization and range checking for recovery id v
    if v in (0, 1):
        recid = v
    elif v in (27, 28):
        recid = v - 27
    else:
        raise ValueError(f"Invalid signature recovery parameter v: {v}")

    lib = loader.lib
    group = loader._group
    order = loader._order

    ctx = lib.BN_CTX_new()
    if not ctx:
        raise RuntimeError("BN_CTX_new failed to allocate memory")

    pt_r = lib.EC_POINT_new(group)
    pt_q = lib.EC_POINT_new(group)
    if not pt_r or not pt_q:
        if pt_r:
            lib.EC_POINT_free(pt_r)
        if pt_q:
            lib.EC_POINT_free(pt_q)
        lib.BN_CTX_free(ctx)
        raise RuntimeError("EC_POINT_new failed to allocate point")

    try:
        # Construct compressed point R = (recid_prefix || r)
        prefix_byte = b"\x02" if (recid & 1) == 0 else b"\x03"
        r_bytes = r.to_bytes(32, "big")
        comp_point_buf = prefix_byte + r_bytes

        # oct2point verifies quadratic residuosity and computes y coordinate
        if lib.EC_POINT_oct2point(group, pt_r, comp_point_buf, 33, ctx) != 1:
            raise ValueError("Curve coordinate x does not yield valid y point")

        # Explicit curve membership and infinity checks
        if lib.EC_POINT_is_on_curve(group, pt_r, ctx) != 1:
            raise ValueError("Point R is not on secp256k1 curve")
        if lib.EC_POINT_is_at_infinity(group, pt_r) != 0:
            raise ValueError("Point R is at infinity")

        lib.BN_CTX_start(ctx)
        try:
            bn_r = lib.BN_bin2bn(r_bytes, 32, lib.BN_CTX_get(ctx))
            bn_s = lib.BN_bin2bn(s.to_bytes(32, "big"), 32, lib.BN_CTX_get(ctx))
            bn_e = lib.BN_bin2bn(msg_hash, 32, lib.BN_CTX_get(ctx))
            bn_zero = lib.BN_CTX_get(ctx)
            lib.BN_set_word(bn_zero, 0)

            bn_r_inv = lib.BN_CTX_get(ctx)
            if not lib.BN_mod_inverse(bn_r_inv, bn_r, order, ctx):
                raise ValueError("Modular inverse of r mod N failed")

            # u2 = (s * r^-1) mod N
            bn_u2 = lib.BN_CTX_get(ctx)
            lib.BN_mod_mul(bn_u2, bn_s, bn_r_inv, order, ctx)

            # neg_e = (0 - e) mod N
            bn_neg_e = lib.BN_CTX_get(ctx)
            lib.BN_mod_sub(bn_neg_e, bn_zero, bn_e, order, ctx)

            # u1 = (-e * r^-1) mod N
            bn_u1 = lib.BN_CTX_get(ctx)
            lib.BN_mod_mul(bn_u1, bn_neg_e, bn_r_inv, order, ctx)

            # Dual scalar multiplication: Q = u1 * G + u2 * R
            if lib.EC_POINT_mul(group, pt_q, bn_u1, pt_r, bn_u2, ctx) != 1:
                raise ValueError("EC_POINT_mul failed to recover public key point Q")

            if lib.EC_POINT_is_at_infinity(group, pt_q) != 0:
                raise ValueError("Failed to recover public key point Q (point at infinity)")

            if lib.EC_POINT_is_on_curve(group, pt_q, ctx) != 1:
                raise ValueError("Recovered public key point Q is not on secp256k1 curve")

            out_buf = ctypes.create_string_buffer(65)
            written = lib.EC_POINT_point2oct(group, pt_q, POINT_CONVERSION_UNCOMPRESSED, out_buf, 65, ctx)
            if written != 65:
                raise ValueError("Failed to serialize recovered public key point Q")

            # Extract (x, y) coordinates excluding 0x04 uncompressed prefix
            pub_bytes = out_buf.raw[1:65]
        finally:
            lib.BN_CTX_end(ctx)

        addr_bytes = native_keccak256(pub_bytes)[-20:]
        return "0x" + addr_bytes.hex().lower()
    finally:
        lib.EC_POINT_free(pt_r)
        lib.EC_POINT_free(pt_q)
        lib.BN_CTX_free(ctx)


if __name__ == "__main__":
    loader = get_crypto_loader()
    print("=== Feed Stage 1 Native Crypto Status ===")
    print(f"libcrypto path: {loader.lib_path}")
    print(f"OpenSSL version: {loader.openssl_version}")
    print(f"Native Keccak available: {loader.has_native_keccak}")
    print(f"Keccak backend info: {loader.keccak_backend_desc}")
