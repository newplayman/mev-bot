#!/usr/bin/env python3
"""Uniswap V4 PoolKey extraction and validation from callTracer trace.

Extracts PoolKey from internal calls to PoolManager with selector 0xf3cd914c:
  swap(PoolKey,SwapParams,bytes)
Where PoolKey = (currency0, currency1, fee, tickSpacing, hooks) [160 bytes].
Accepts only if keccak256(160 bytes) == poolId, tagged with:
  binding_source = 'TRACE_POOLKEY_KECCAK'
"""

import sys
from typing import Any, Dict, List, Optional, Tuple

V4_POOL_MANAGER = "0x8366a39cc670b4001a1121b8f6a443a643e40951".lower()
V4_SWAP_SELECTOR = "0xf3cd914c".lower()


def compute_keccak256(data: bytes) -> str:
    """Compute Ethereum keccak256 hex string with 0x prefix."""
    # Priority 1: pycryptodome Crypto.Hash.keccak
    try:
        from Crypto.Hash import keccak
        k = keccak.new(digest_bits=256)
        k.update(data)
        return "0x" + k.hexdigest().lower()
    except ImportError:
        pass

    # Priority 2: eth_utils / eth_hash
    try:
        import eth_utils
        return "0x" + eth_utils.keccak(data).hex().lower()
    except (ImportError, AttributeError):
        pass

    # Priority 3: sha3 module
    try:
        import sha3
        k = sha3.keccak_256()
        k.update(data)
        return "0x" + k.hexdigest().lower()
    except ImportError:
        pass

    # Priority 4: Pure Python implementation of Keccak-256
    return "0x" + _pure_keccak256(data).lower()


def _pure_keccak256(data: bytes) -> str:
    """Pure-python fallback implementation of Keccak-256."""
    RC = [
        0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000,
        0x000000000000808B, 0x0000000080000001, 0x8000000080008081, 0x8000000000008009,
        0x000000000000008A, 0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
        0x000000008000808B, 0x800000000000008B, 0x8000000000008089, 0x8000000000008003,
        0x8000000000008002, 0x8000000000000080, 0x000000000000800A, 0x800000008000000A,
        0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008,
    ]
    ROTC = [
        [0, 36, 3, 41, 18],
        [1, 44, 10, 45, 2],
        [62, 6, 43, 15, 61],
        [28, 55, 25, 21, 56],
        [27, 20, 39, 8, 14],
    ]
    rate = 1088 // 8  # 136 bytes for keccak-256
    state = [[0] * 5 for _ in range(5)]
    padded = bytearray(data)
    padded.append(0x01)
    while len(padded) % rate != (rate - 1):
        padded.append(0x00)
    padded.append(0x80)

    for block_start in range(0, len(padded), rate):
        block = padded[block_start:block_start + rate]
        for idx in range(0, rate, 8):
            w = int.from_bytes(block[idx:idx + 8], "little")
            pos = idx // 8
            state[pos % 5][pos // 5] ^= w

        # Keccak-f[1600]
        for round_idx in range(24):
            # Theta
            C = [state[x][0] ^ state[x][1] ^ state[x][2] ^ state[x][3] ^ state[x][4] for x in range(5)]
            D = [C[(x - 1) % 5] ^ (((C[(x + 1) % 5] << 1) | (C[(x + 1) % 5] >> 63)) & 0xFFFFFFFFFFFFFFFF) for x in range(5)]
            for x in range(5):
                for y in range(5):
                    state[x][y] ^= D[x]

            # Rho and Pi
            B = [[0] * 5 for _ in range(5)]
            for x in range(5):
                for y in range(5):
                    r = ROTC[x][y]
                    B[y][(2 * x + 3 * y) % 5] = ((state[x][y] << r) | (state[x][y] >> (64 - r))) & 0xFFFFFFFFFFFFFFFF if r else state[x][y]

            # Chi
            for x in range(5):
                for y in range(5):
                    state[x][y] = B[x][y] ^ ((~B[(x + 1) % 5][y]) & B[(x + 2) % 5][y])

            # Iota
            state[0][0] ^= RC[round_idx]

    out = bytearray()
    for y in range(5):
        for x in range(5):
            out += state[x][y].to_bytes(8, "little")
    return out[:32].hex()


def extract_v4_pool_keys_from_trace(
    trace_obj: Dict[str, Any],
    pool_manager: str = V4_POOL_MANAGER
) -> List[Dict[str, Any]]:
    """Recursively search callTracer trace for calls to PoolManager.swap(PoolKey, ...).

    Returns a list of decoded PoolKey dicts with verified poolId.
    """
    pm_lower = pool_manager.lower()
    results = []

    def walk(call_node: Any):
        if not isinstance(call_node, dict):
            return

        to_addr = str(call_node.get("to", "")).lower()
        input_data = str(call_node.get("input", "")).lower()

        if to_addr == pm_lower and input_data.startswith(V4_SWAP_SELECTOR):
            # Input format: selector (10 hex chars) + 5 words (5 * 64 = 320 hex chars)
            if len(input_data) >= 10 + 320:
                raw_hex = input_data[10:10 + 320]
                try:
                    raw_bytes = bytes.fromhex(raw_hex)
                    computed_pool_id = compute_keccak256(raw_bytes)
                    words = [raw_hex[i:i + 64] for i in range(0, 320, 64)]

                    c0 = "0x" + words[0][24:]
                    c1 = "0x" + words[1][24:]
                    fee = int(words[2], 16)
                    # tickSpacing is signed int24 (32-byte two's complement in ABI)
                    val_ts = int(words[3], 16)
                    tick_spacing = val_ts - (1 << 256 if (val_ts >> 255) else 0)
                    hooks = "0x" + words[4][24:]

                    results.append({
                        "poolId": computed_pool_id,
                        "currency0": c0.lower(),
                        "currency1": c1.lower(),
                        "fee": fee,
                        "tickSpacing": tick_spacing,
                        "hooks": hooks.lower(),
                        "keyhex": raw_hex,
                        "manager": pm_lower,
                        "binding_source": "TRACE_POOLKEY_KECCAK",
                        "status": "VALID"
                    })
                except Exception:
                    pass

        # Recurse through child calls
        for child in call_node.get("calls", []) or []:
            walk(child)

    # trace_obj might be wrapped under {"result": ...}
    root = trace_obj.get("result", trace_obj)
    walk(root)
    return results


def match_v4_pool_with_trace(
    log_pool_id: str,
    trace_obj: Optional[Dict[str, Any]],
    pool_manager: str = V4_POOL_MANAGER
) -> Optional[Dict[str, Any]]:
    """Find a verified PoolKey in trace that matches the requested poolId.

    Returns the matching binding dict if found and verified, else None.
    """
    if not trace_obj or not log_pool_id:
        return None

    target_pid = log_pool_id.lower()
    keys = extract_v4_pool_keys_from_trace(trace_obj, pool_manager)
    for k in keys:
        if k["poolId"].lower() == target_pid:
            return k
    return None
