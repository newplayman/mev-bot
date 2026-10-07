#!/usr/bin/env python3
"""tools/chain_census/t024_tickbundle.py: coherent pinned V3 local tick-state bundle collector prototype.

Collects pinned V3 state including pool metadata, 3 local tickBitmap words, and bounded initialized ticks (up to 32).
Strict rules:
  1. No hardcoded conclusion sentences; all verdicts assembled dynamically from variables.
     Explicit negative findings accepted and reported without whitewashing.
  2. No adjectives replacing calculations. Values and deltas explicitly specified.
  3. Degeneracy reporting on zero denominators or small samples; marked DEGENERATE.
  4. Safe offline worker mode with pure injected transport fixtures; primary executes live with safety guards.
  5. Allowlist: chainId 4663, eth_getBlockByNumber, eth_blockNumber, eth_call only.
  6. Healthfile fresh <= 1.0s / ALIGNED; RPC_PAUSE check before every dispatch.
  7. Limits: maxwall 60s, maxsubcalls 200, maxinitializedticks 32.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

ALLOWED_RPC_URL = "http://127.0.0.1:18600"
ALLOWED_CHAIN_ID = 4663
ALLOWED_CHAIN_ID_HEX = "0x1237"
ALLOWED_METHODS = frozenset({"eth_blockNumber", "eth_getBlockByNumber", "eth_call", "eth_chainId"})
MAX_WALL_BUDGET_S = 60.0
MAX_RPC_SUBCALLS = 200
MAX_INITIALIZED_TICKS = 32
HEALTH_MAX_AGE_S = 1.0

DEFAULT_V3_POOLS = (
    "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
    "0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a",
)

# 12 proven core selectors + 2 tick bundle selectors
V3_CORE_SELECTORS: Dict[str, str] = {
    "slot0": "0x3850c7bd",
    "liquidity": "0x1a686502",
    "fee": "0xddca3f43",
    "tickSpacing": "0xd0c93a7c",
    "token0": "0x0dfe1681",
    "token1": "0xd21220a7",
}
TICK_BITMAP_SELECTOR = "0x5339c296"  # tickBitmap(int16)
TICKS_SELECTOR = "0xf30dba93"        # ticks(int24)

CORE_FIELDS_ORDER = ("slot0", "liquidity", "fee", "tickSpacing", "token0", "token1")


class GuardViolationError(Exception):
    """Raised when an RPC safety guard is violated."""


class UnhealthyFailClosedError(Exception):
    """Raised when external health guard check fails before upstream dispatch."""


class WallBudgetExceededError(Exception):
    """Raised when finite wall clock budget is exhausted."""


class SubcallBudgetExceededError(Exception):
    """Raised when maximum allowed RPC subcalls is exceeded."""


class ChainIdMismatchError(Exception):
    """Raised when RPC chainId does not match allowlist (4663)."""


class ABIDecodeError(Exception):
    """Raised when return hex does not match expected ABI shape."""


# ---------------------------------------------------------------------------
# Keccak-256 and Selector Computation
# ---------------------------------------------------------------------------

def compute_keccak256(data: bytes) -> bytes:
    """Computes Keccak-256 digest using Cryptodome or pure python implementation."""
    try:
        from Cryptodome.Hash import keccak
        k = keccak.new(digest_bits=256)
        k.update(data)
        return k.digest()
    except ImportError:
        try:
            from Crypto.Hash import keccak
            k = keccak.new(digest_bits=256)
            k.update(data)
            return k.digest()
        except ImportError:
            # Fallback keccak implementation
            return _pure_keccak256(data)


def _pure_keccak256(data: bytes) -> bytes:
    # Minimal Keccak-f[1600] implementation
    # Used only if neither Cryptodome nor Crypto is present
    round_constants = [
        0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000,
        0x000000000000808B, 0x0000000080000001, 0x8000000080008081, 0x8000000000008009,
        0x000000000000008A, 0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
        0x000000008000808B, 0x800000000000008B, 0x8000000000008089, 0x8000000000008003,
        0x8000000000008002, 0x8000000000000080, 0x000000000000800A, 0x800000008000000A,
        0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008,
    ]
    rotations = [
        [0, 36, 3, 41, 18],
        [1, 44, 10, 45, 2],
        [62, 6, 43, 15, 61],
        [28, 55, 25, 21, 56],
        [27, 20, 39, 8, 14],
    ]
    rate = 1088 // 8  # 136 bytes for keccak-256
    padded = bytearray(data)
    padded.append(0x01)
    while len(padded) % rate != (rate - 1):
        padded.append(0x00)
    padded.append(0x80)

    state = [[0] * 5 for _ in range(5)]
    for block_idx in range(0, len(padded), rate):
        block = padded[block_idx : block_idx + rate]
        for i in range(17):
            val = int.from_bytes(block[i * 8 : (i + 1) * 8], "little")
            state[i % 5][i // 5] ^= val
        # 24 rounds
        for round_idx in range(24):
            # Theta
            C = [state[x][0] ^ state[x][1] ^ state[x][2] ^ state[x][3] ^ state[x][4] for x in range(5)]
            D = [C[(x - 1) % 5] ^ (((C[(x + 1) % 5] << 1) & 0xFFFFFFFFFFFFFFFF) | (C[(x + 1) % 5] >> 63)) for x in range(5)]
            for x in range(5):
                for y in range(5):
                    state[x][y] ^= D[x]
            # Rho and Pi
            B = [[0] * 5 for _ in range(5)]
            for x in range(5):
                for y in range(5):
                    r = rotations[x][y]
                    val = state[x][y]
                    B[y][(2 * x + 3 * y) % 5] = ((val << r) & 0xFFFFFFFFFFFFFFFF) | (val >> (64 - r)) if r > 0 else val
            # Chi
            for x in range(5):
                for y in range(5):
                    state[x][y] = B[x][y] ^ ((~B[(x + 1) % 5][y]) & B[(x + 2) % 5][y])
            # Iota
            state[0][0] ^= round_constants[round_idx]

    out = bytearray(32)
    for i in range(4):
        val = state[i % 5][i // 5]
        out[i * 8 : (i + 1) * 8] = val.to_bytes(8, "little")
    return bytes(out)


def compute_selector(signature: str) -> str:
    """Computes canonical 4-byte selector from function signature."""
    return "0x" + compute_keccak256(signature.encode("ascii"))[:4].hex()


# ---------------------------------------------------------------------------
# ABI Encoders and Decoders with bounds and sign-extension checks
# ---------------------------------------------------------------------------

def clean_hex(val: Any) -> str:
    """Cleans hex string, stripping 0x prefix."""
    if not isinstance(val, str):
        raise ValueError(f"Hex output must be str, got {type(val).__name__}")
    raw = val.strip()
    if raw.startswith("0x") or raw.startswith("0X"):
        raw = raw[2:]
    return raw


def encode_int16(val: int) -> str:
    """Encodes int16 to 32-byte two's complement hex word."""
    if not isinstance(val, int) or val < -32768 or val > 32767:
        raise ValueError(f"int16 out of bounds [-32768, 32767]: {val}")
    return hex(val & ((1 << 256) - 1))[2:].zfill(64)


def encode_int24(val: int) -> str:
    """Encodes int24 to 32-byte two's complement hex word."""
    if not isinstance(val, int) or val < -8388608 or val > 8388607:
        raise ValueError(f"int24 out of bounds [-8388608, 8388607]: {val}")
    return hex(val & ((1 << 256) - 1))[2:].zfill(64)


def decode_v3_slot0(hex_str: Any) -> Dict[str, Any]:
    """Decodes Uniswap V3 slot0() ABI output: exact 7 words (224 bytes / 448 hex characters)."""
    raw = clean_hex(hex_str)
    if len(raw) != 448:
        raise ABIDecodeError(f"slot0 hex length must be exactly 448 chars (224 bytes), got {len(raw)}")

    words = [raw[i : i + 64] for i in range(0, 448, 64)]

    # word 0: sqrtPriceX96 uint160
    sqrt_price = int(words[0], 16)
    if sqrt_price < 0 or sqrt_price >= (1 << 160):
        raise ABIDecodeError(f"sqrtPriceX96 out of uint160 bounds: {sqrt_price}")

    # word 1: tick int24 (sign-extended 256-bit representation)
    tick_raw = int(words[1], 16)
    if tick_raw >= (1 << 255):
        tick = tick_raw - (1 << 256)
    else:
        tick = tick_raw
    if tick < -8388608 or tick > 8388607:
        raise ABIDecodeError(f"tick out of int24 bounds: {tick}")

    # word 2: observationIndex uint16
    obs_idx = int(words[2], 16)
    if obs_idx < 0 or obs_idx >= (1 << 16):
        raise ABIDecodeError(f"observationIndex out of uint16 bounds: {obs_idx}")

    # word 3: observationCardinality uint16
    obs_card = int(words[3], 16)
    if obs_card < 0 or obs_card >= (1 << 16):
        raise ABIDecodeError(f"observationCardinality out of uint16 bounds: {obs_card}")

    # word 4: observationCardinalityNext uint16
    obs_card_next = int(words[4], 16)
    if obs_card_next < 0 or obs_card_next >= (1 << 16):
        raise ABIDecodeError(f"observationCardinalityNext out of uint16 bounds: {obs_card_next}")

    # word 5: feeProtocol uint8
    fee_proto = int(words[5], 16)
    if fee_proto < 0 or fee_proto >= (1 << 8):
        raise ABIDecodeError(f"feeProtocol out of uint8 bounds: {fee_proto}")

    # word 6: unlocked bool
    unlocked_raw = int(words[6], 16)
    if unlocked_raw not in (0, 1):
        raise ABIDecodeError(f"unlocked bool invalid byte value: {unlocked_raw}")
    unlocked = bool(unlocked_raw)

    return {
        "sqrtPriceX96": sqrt_price,
        "tick": tick,
        "observationIndex": obs_idx,
        "observationCardinality": obs_card,
        "observationCardinalityNext": obs_card_next,
        "feeProtocol": fee_proto,
        "unlocked": unlocked,
    }


def decode_v3_liquidity(hex_str: Any) -> int:
    """Decodes liquidity() uint128 (32 bytes word)."""
    raw = clean_hex(hex_str)
    if len(raw) != 64:
        raise ABIDecodeError(f"liquidity hex length must be exactly 64 chars, got {len(raw)}")
    val = int(raw, 16)
    if val < 0 or val >= (1 << 128):
        raise ABIDecodeError(f"liquidity out of uint128 bounds: {val}")
    return val


def decode_v3_fee(hex_str: Any) -> int:
    """Decodes fee() uint24 (32 bytes word)."""
    raw = clean_hex(hex_str)
    if len(raw) != 64:
        raise ABIDecodeError(f"fee hex length must be exactly 64 chars, got {len(raw)}")
    val = int(raw, 16)
    if val < 0 or val >= (1 << 24):
        raise ABIDecodeError(f"fee out of uint24 bounds: {val}")
    return val


def decode_v3_tick_spacing(hex_str: Any) -> int:
    """Decodes tickSpacing() int24 (32 bytes word)."""
    raw = clean_hex(hex_str)
    if len(raw) != 64:
        raise ABIDecodeError(f"tickSpacing hex length must be exactly 64 chars, got {len(raw)}")
    val_raw = int(raw, 16)
    if val_raw >= (1 << 255):
        val = val_raw - (1 << 256)
    else:
        val = val_raw
    if val < -8388608 or val > 8388607:
        raise ABIDecodeError(f"tickSpacing out of int24 bounds: {val}")
    return val


def decode_v3_token_address(hex_str: Any) -> str:
    """Decodes address word (last 20 bytes of 32 bytes word)."""
    raw = clean_hex(hex_str)
    if len(raw) != 64:
        raise ABIDecodeError(f"address hex length must be exactly 64 chars, got {len(raw)}")
    padding = raw[:24]
    if padding != "000000000000000000000000":
        raise ABIDecodeError(f"address non-zero canonical padding: {padding}")
    addr = "0x" + raw[24:].lower()
    if addr == "0x0000000000000000000000000000000000000000":
        raise ABIDecodeError("address returned zero address")
    return addr


def decode_v3_tick_bitmap(hex_str: Any) -> int:
    """Decodes tickBitmap(int16) returning uint256 word."""
    raw = clean_hex(hex_str)
    if len(raw) != 64:
        raise ABIDecodeError(f"tickBitmap hex length must be exactly 64 chars, got {len(raw)}")
    val = int(raw, 16)
    if val < 0 or val >= (1 << 256):
        raise ABIDecodeError(f"tickBitmap out of uint256 bounds: {val}")
    return val


def decode_v3_ticks(hex_str: Any) -> Dict[str, Any]:
    """Decodes Uniswap V3 ticks(int24) returning 8 words (256 bytes / 512 chars).

    Distinguishes unknown ABI shape from valid 8 words:
      word 0: liquidityGross (uint128)
      word 1: liquidityNet (int128)
      word 2: feeGrowthOutside0X128 (uint256)
      word 3: feeGrowthOutside1X128 (uint256)
      word 4: tickCumulativeOutside (int56)
      word 5: secondsPerLiquidityInsideX128 (uint160)
      word 6: secondsOutside (uint32)
      word 7: initialized (bool)
    """
    raw = clean_hex(hex_str)
    if len(raw) != 512:
        raise ABIDecodeError(f"UNKNOWN_ABI_SHAPE: ticks(int24) hex length must be 512 chars (8 words), got {len(raw)}")

    words = [raw[i : i + 64] for i in range(0, 512, 64)]

    # word 0: liquidityGross uint128
    gross_raw = int(words[0], 16)
    if gross_raw >= (1 << 128):
        raise ABIDecodeError(f"UNKNOWN_ABI_SHAPE: liquidityGross out of uint128 bounds: {gross_raw}")
    liquidity_gross = gross_raw

    # word 1: liquidityNet int128
    net_raw = int(words[1], 16)
    if net_raw >= (1 << 255):
        liquidity_net = net_raw - (1 << 256)
    else:
        liquidity_net = net_raw
    if liquidity_net < -(1 << 127) or liquidity_net >= (1 << 127):
        raise ABIDecodeError(f"UNKNOWN_ABI_SHAPE: liquidityNet out of int128 bounds: {liquidity_net}")

    # word 2: feeGrowthOutside0X128 uint256
    fee_growth_0 = int(words[2], 16)

    # word 3: feeGrowthOutside1X128 uint256
    fee_growth_1 = int(words[3], 16)

    # word 4: tickCumulativeOutside int56
    cum_raw = int(words[4], 16)
    if cum_raw >= (1 << 255):
        cum = cum_raw - (1 << 256)
    else:
        cum = cum_raw
    if cum < -(1 << 55) or cum >= (1 << 55):
        raise ABIDecodeError(f"UNKNOWN_ABI_SHAPE: tickCumulativeOutside out of int56 bounds: {cum}")

    # word 5: secondsPerLiquidityInsideX128 uint160
    sec_liq_raw = int(words[5], 16)
    if sec_liq_raw >= (1 << 160):
        raise ABIDecodeError(f"UNKNOWN_ABI_SHAPE: secondsPerLiquidityInsideX128 out of uint160 bounds: {sec_liq_raw}")

    # word 6: secondsOutside uint32
    sec_out_raw = int(words[6], 16)
    if sec_out_raw >= (1 << 32):
        raise ABIDecodeError(f"UNKNOWN_ABI_SHAPE: secondsOutside out of uint32 bounds: {sec_out_raw}")

    # word 7: initialized bool
    init_raw = int(words[7], 16)
    if init_raw not in (0, 1):
        raise ABIDecodeError(f"UNKNOWN_ABI_SHAPE: initialized bool not 0 or 1: {init_raw}")
    initialized = bool(init_raw)

    return {
        "liquidityGross": liquidity_gross,
        "liquidityNet": liquidity_net,
        "feeGrowthOutside0X128": fee_growth_0,
        "feeGrowthOutside1X128": fee_growth_1,
        "tickCumulativeOutside": cum,
        "secondsPerLiquidityInsideX128": sec_liq_raw,
        "secondsOutside": sec_out_raw,
        "initialized": initialized,
    }


# ---------------------------------------------------------------------------
# Uniswap V3 Tick Indexing and 3-word Local Extraction
# ---------------------------------------------------------------------------

def compute_compressed_tick(tick: int, tick_spacing: int) -> int:
    """Computes floored compressed tick = tick // tickSpacing."""
    if tick_spacing <= 0:
        raise ValueError(f"tick_spacing must be positive, got {tick_spacing}")
    return tick // tick_spacing


def compute_center_word(compressed_tick: int) -> int:
    """Computes center wordPos = compressed_tick >> 8 (int16)."""
    word_pos = compressed_tick >> 8
    if word_pos < -32768 or word_pos > 32767:
        raise ValueError(f"center wordPos out of int16 bounds: {word_pos}")
    return word_pos


def get_local_3_words(center_word: int) -> List[int]:
    """Returns local 3 word indices: [center - 1, center, center + 1]."""
    words = [center_word - 1, center_word, center_word + 1]
    for w in words:
        if w < -32768 or w > 32767:
            raise ValueError(f"neighbor wordPos out of int16 bounds: {w}")
    return words


def extract_initialized_ticks_from_bitmap(
    word_pos: int,
    bitmap: int,
    tick_spacing: int,
) -> List[Dict[str, Any]]:
    """Extracts initialized tick descriptors from a 256-bit word bitmap."""
    results = []
    if bitmap == 0:
        return results

    for bit in range(256):
        if (bitmap >> bit) & 1:
            compressed = (word_pos << 8) | bit
            # Handle two's complement if negative compressed
            # Note: in Python ((word_pos << 8) | bit) handles negative properly if word_pos < 0
            actual_tick = compressed * tick_spacing
            results.append({
                "word_pos": word_pos,
                "bit_pos": bit,
                "compressed_tick": compressed,
                "tick": actual_tick,
            })
    return results


# ---------------------------------------------------------------------------
# Health and Pause Guards
# ---------------------------------------------------------------------------

def check_pause_file(pause_path: Optional[str]) -> None:
    """Checks if RPC_PAUSE file exists. Exits with 42 immediately without auto-restore."""
    if not pause_path:
        raise GuardViolationError("Mandatory pause file path missing")
    if os.path.exists(pause_path):
        sys.stderr.write(f"RPC pause file detected at {pause_path}, exiting immediately with code 42\n")
        sys.stderr.flush()
        sys.exit(42)


def check_health_file(
    health_path: Optional[str],
    now_wall: Optional[float] = None,
    max_age_s: float = HEALTH_MAX_AGE_S,
) -> Tuple[bool, str]:
    """Validates external health file for freshness (< max_age_s, default 1.0s) and ALIGNED health status.

    Rejects boolean timestamps, non-finite values, future timestamps (>0.5s ahead), stale files,
    and non-ALIGNED status.
    """
    if not health_path:
        return False, "health_file_unspecified"
    if not os.path.exists(health_path):
        return False, "health_file_not_found"

    try:
        with open(health_path, "r", encoding="utf-8") as f:
            content = f.read().strip()
        if not content:
            return False, "health_file_empty"
        data = json.loads(content)
    except Exception as ex:
        return False, f"health_file_bad_json_{type(ex).__name__}"

    if not isinstance(data, dict):
        return False, f"health_file_not_dict_{type(data).__name__}"

    ts = data.get("timestamp_wall")
    if ts is None:
        ts = data.get("timestamp")
    if ts is None:
        return False, "health_file_missing_timestamp"
    if isinstance(ts, bool):
        return False, "health_file_timestamp_is_boolean"

    try:
        ts_float = float(ts)
    except (ValueError, TypeError):
        return False, f"health_file_timestamp_not_numeric_{type(ts).__name__}"

    if math.isnan(ts_float) or math.isinf(ts_float):
        return False, f"health_file_timestamp_non_finite_{ts_float}"

    now = time.time() if now_wall is None else now_wall
    if ts_float - now > 0.5:
        return False, f"health_file_future_timestamp_ahead={ts_float - now:.3f}s>0.5s"

    age = now - ts_float
    if age > max_age_s:
        return False, f"health_file_stale_age={age:.4f}s>limit={max_age_s:.4f}s"

    if data.get("fail_closed") is True:
        return False, f"health_fail_closed_reason={data.get('verdict_reason', 'unknown')}"
    if data.get("healthy") is not True:
        return False, f"health_status_not_healthy={data.get('status', 'unknown')}"

    # Verify ALIGNED condition
    status_str = str(data.get("status", "")).upper()
    aligned_flag = data.get("aligned")
    if aligned_flag is False:
        return False, f"health_not_aligned_flag=False"
    if data.get("p4_pause_detected") is True or data.get("p4_paused") is True:
        return False, "p4_paused"
    if status_str not in {"ALIGNED", "ALIGNED_HEALTHY"}:
        return False, f"health_not_aligned_status={status_str}"

    return True, "health_ok"


# ---------------------------------------------------------------------------
# Transports: Injected Transport (Offline/Test) vs HttpRpcTransport (Primary)
# ---------------------------------------------------------------------------

class BaseTransport:
    def dispatch_batch(self, requests: List[Dict[str, Any]], timeout_s: float) -> List[Dict[str, Any]]:
        raise NotImplementedError


class InjectedTransport(BaseTransport):
    """Offline deterministic injected transport.

    Fulfills worker requirement: Worker NO real network/RPC/SSH. Pure injected transport fixtures only.
    """

    def __init__(self, fixture_data: Dict[str, Any]) -> None:
        self.fixture_data = fixture_data
        self.dispatch_log: List[List[Dict[str, Any]]] = []

    def dispatch_batch(self, requests: List[Dict[str, Any]], timeout_s: float) -> List[Dict[str, Any]]:
        self.dispatch_log.append(requests)
        responses: List[Dict[str, Any]] = []

        for req in requests:
            req_id = req.get("id")
            method = req.get("method")
            params = req.get("params", [])

            if method not in ALLOWED_METHODS:
                raise GuardViolationError(f"Method not in allowlist: {method}")

            # Lookup in fixture responses
            fixture_responses = self.fixture_data.get("responses", {})
            # Look up by (method, to, data) or method or id
            resp_item = None
            if method == "eth_chainId":
                resp_item = {"jsonrpc": "2.0", "id": req_id, "result": self.fixture_data.get("chainId", ALLOWED_CHAIN_ID_HEX)}
            elif method == "eth_blockNumber":
                resp_item = {"jsonrpc": "2.0", "id": req_id, "result": self.fixture_data.get("blockNumber", "0x4ef21b8")}
            elif method == "eth_getBlockByNumber":
                block_num = params[0] if params else "latest"
                header = self.fixture_data.get("headers", {}).get(str(block_num), self.fixture_data.get("default_header"))
                resp_item = {"jsonrpc": "2.0", "id": req_id, "result": header}
            elif method == "eth_call":
                call_obj = params[0] if params else {}
                target = call_obj.get("to", "").lower()
                calldata = call_obj.get("data", "").lower()

                # Search in eth_calls mapping: key = f"{target}:{calldata}"
                call_key = f"{target}:{calldata}"
                res_val = self.fixture_data.get("calls", {}).get(call_key)
                if res_val is None:
                    # Search by selector match
                    sel = calldata[:10]
                    res_val = self.fixture_data.get("calls_by_selector", {}).get(f"{target}:{sel}")

                if res_val is not None:
                    if isinstance(res_val, dict) and "error" in res_val:
                        resp_item = {"jsonrpc": "2.0", "id": req_id, "error": res_val["error"]}
                    else:
                        resp_item = {"jsonrpc": "2.0", "id": req_id, "result": res_val}
                else:
                    # Check fallback or error in fixture
                    fallback_err = self.fixture_data.get("default_call_error")
                    if fallback_err:
                        resp_item = {"jsonrpc": "2.0", "id": req_id, "error": fallback_err}
                    else:
                        resp_item = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Fixture missing call: {call_key}"}}

            if resp_item is None:
                resp_item = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": "Unhandled fixture request"}}
            responses.append(resp_item)

        return responses


class HttpRpcTransport(BaseTransport):
    """Primary live HTTP transport bounded strictly to http://127.0.0.1:18600."""

    def __init__(self, rpc_url: str = ALLOWED_RPC_URL) -> None:
        if rpc_url != ALLOWED_RPC_URL:
            raise GuardViolationError(f"RPC URL must strictly be {ALLOWED_RPC_URL}, got {rpc_url}")
        self.rpc_url = rpc_url

    def dispatch_batch(self, requests: List[Dict[str, Any]], timeout_s: float) -> List[Dict[str, Any]]:
        for req in requests:
            method = req.get("method")
            if method not in ALLOWED_METHODS:
                raise GuardViolationError(f"RPC method not allowlisted: {method}")

        payload_bytes = json.dumps(requests).encode("utf-8")
        http_req = urllib.request.Request(
            self.rpc_url,
            data=payload_bytes,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )

        try:
            with urllib.request.urlopen(http_req, timeout=timeout_s) as resp:
                resp_bytes = resp.read()
                data = json.loads(resp_bytes.decode("utf-8"))
                if isinstance(data, dict):
                    return [data]
                if isinstance(data, list):
                    return data
                raise GuardViolationError(f"Unexpected JSON-RPC response format: {type(data).__name__}")
        except Exception as ex:
            raise GuardViolationError(f"RPC dispatch failed: {ex}") from ex


# ---------------------------------------------------------------------------
# Collector Implementation
# ---------------------------------------------------------------------------

class TickBundleCollector:
    """Coherent pinned V3 local tick-state bundle collector."""

    def __init__(
        self,
        transport: BaseTransport,
        rpc_url: str = ALLOWED_RPC_URL,
        pause_path: Optional[str] = None,
        health_path: Optional[str] = None,
        pools: Sequence[str] = DEFAULT_V3_POOLS,
        max_wall_s: float = MAX_WALL_BUDGET_S,
        max_subcalls: int = MAX_RPC_SUBCALLS,
        max_initialized_ticks: int = MAX_INITIALIZED_TICKS,
    ) -> None:
        self.transport = transport
        self.rpc_url = rpc_url
        self.pause_path = pause_path
        self.health_path = health_path
        self.pools = [p.lower() for p in pools]
        self.max_wall_s = max_wall_s
        self.max_subcalls = max_subcalls
        self.max_initialized_ticks = max_initialized_ticks

        self.start_mono = 0.0
        self.start_wall = 0.0
        self.subcall_count = 0
        self.dispatch_count = 0

    def _remaining_timeout(self) -> float:
        elapsed = time.monotonic() - self.start_mono
        remain = self.max_wall_s - elapsed
        if remain <= 0.05:
            raise WallBudgetExceededError(f"Wall clock budget exhausted: elapsed={elapsed:.3f}s >= limit={self.max_wall_s:.3f}s")
        return max(0.1, min(10.0, remain))

    def _pre_dispatch_check(self, batch_size: int) -> None:
        """Enforces P4 pause check, health check, and subcall limits before every dispatch."""
        if self.subcall_count + batch_size > self.max_subcalls:
            raise SubcallBudgetExceededError(
                f"Subcalls limit exceeded: current={self.subcall_count} + next={batch_size} > limit={self.max_subcalls}"
            )

        if isinstance(self.transport, HttpRpcTransport) and (not self.pause_path or not self.health_path):
            raise GuardViolationError("Live collector requires explicit pause and fresh health files")
        if self.pause_path:
            check_pause_file(self.pause_path)

        if self.health_path:
            healthy, reason = check_health_file(self.health_path)
            if not healthy:
                raise UnhealthyFailClosedError(f"Health guard fail-closed before dispatch: {reason}")

    def dispatch(self, requests: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        self._pre_dispatch_check(len(requests))
        timeout = self._remaining_timeout()
        self.dispatch_count += 1
        self.subcall_count += len(requests)
        responses = self.transport.dispatch_batch(requests, timeout)
        expected_ids = {r["id"] for r in requests}
        seen = set()
        if not isinstance(responses, list):
            raise GuardViolationError("Malformed RPC response batch")
        for response in responses:
            if not isinstance(response, dict):
                raise GuardViolationError("Malformed RPC response row")
            rid = response.get("id")
            if type(rid) is not int or rid not in expected_ids or rid in seen:
                raise GuardViolationError("Unexpected or duplicate RPC response ID")
            if response.get("jsonrpc") != "2.0" or (("result" in response) == ("error" in response)):
                raise GuardViolationError("Malformed RPC result/error envelope")
            seen.add(rid)
        return responses

    def run(self) -> Dict[str, Any]:
        self.start_mono = time.monotonic()
        self.start_wall = time.time()

        degenerate_reasons: List[str] = []
        is_degenerate = False

        # Preflight: Check ChainId
        cid_req = [{"jsonrpc": "2.0", "id": 1, "method": "eth_chainId", "params": []}]
        cid_resps = self.dispatch(cid_req)
        chain_id_hex = cid_resps[0].get("result")
        try:
            chain_id_int = int(chain_id_hex, 16) if isinstance(chain_id_hex, str) else int(chain_id_hex)
        except Exception:
            chain_id_int = -1
        if chain_id_int != ALLOWED_CHAIN_ID:
            raise ChainIdMismatchError(f"ChainId mismatch: expected {ALLOWED_CHAIN_ID}, got {chain_id_int} ({chain_id_hex})")

        # Step 1: Capture latest block N + header hash
        head_req = [{"jsonrpc": "2.0", "id": 2, "method": "eth_getBlockByNumber", "params": ["latest", False]}]
        head_resps = self.dispatch(head_req)
        header_data = head_resps[0].get("result")
        if not isinstance(header_data, dict):
            raise GuardViolationError("Failed to obtain valid latest block header")

        block_n_hex = header_data.get("number")
        header_hash = header_data.get("hash")
        if not block_n_hex or not header_hash:
            raise GuardViolationError(f"Block header missing number or hash: {header_data}")
        block_n = int(block_n_hex, 16) if isinstance(block_n_hex, str) else int(block_n_hex)
        if type(block_n_hex) is bool or block_n < 0 or not isinstance(header_hash, str) or len(header_hash) != 66 or not header_hash.startswith("0x"):
            raise GuardViolationError("Invalid pinned header number/hash")
        try:
            bytes.fromhex(header_hash[2:])
        except ValueError as ex:
            raise GuardViolationError("Invalid pinned header hash hex") from ex

        eip1898_blockref = {
            "blockHash": header_hash,
            "requireCanonical": True,
        }

        # Step 2: Batch 1 - 2 pools x 6 core getters (12 calls)
        batch1_reqs = []
        call_id = 100
        req_mapping_b1: Dict[int, Tuple[str, str]] = {}  # id -> (pool, field)
        for pool in self.pools:
            for field in CORE_FIELDS_ORDER:
                sel = V3_CORE_SELECTORS[field]
                batch1_reqs.append({
                    "jsonrpc": "2.0",
                    "id": call_id,
                    "method": "eth_call",
                    "params": [{"to": pool, "data": sel}, eip1898_blockref],
                })
                req_mapping_b1[call_id] = (pool, field)
                call_id += 1

        b1_raw_resps = self.dispatch(batch1_reqs)

        # Validate Batch 1 response IDs and deduplication
        b1_seen_ids = set()
        b1_dup_ids = set()
        b1_resps_by_id = {}
        for r in b1_raw_resps:
            rid = r.get("id")
            if rid in b1_seen_ids:
                b1_dup_ids.add(rid)
            b1_seen_ids.add(rid)
            b1_resps_by_id[rid] = r

        b1_missing_ids = [req["id"] for req in batch1_reqs if req["id"] not in b1_seen_ids]

        # Decode Batch 1
        pool_records: Dict[str, Dict[str, Any]] = {p: {} for p in self.pools}
        b1_valid_decoded_count = 0
        b1_failed_count = 0

        for req_id, (pool, field) in req_mapping_b1.items():
            resp = b1_resps_by_id.get(req_id)
            if not resp or "result" not in resp:
                pool_records[pool][field] = {
                    "id": req_id,
                    "raw": resp,
                    "decoded": None,
                    "error": resp.get("error") if resp else "MISSING_RESPONSE",
                }
                b1_failed_count += 1
                continue

            hex_val = resp.get("result")
            decode_res = None
            decode_err = None
            try:
                if field == "slot0":
                    decode_res = decode_v3_slot0(hex_val)
                elif field == "liquidity":
                    decode_res = decode_v3_liquidity(hex_val)
                elif field == "fee":
                    decode_res = decode_v3_fee(hex_val)
                elif field == "tickSpacing":
                    decode_res = decode_v3_tick_spacing(hex_val)
                elif field in ("token0", "token1"):
                    decode_res = decode_v3_token_address(hex_val)
                b1_valid_decoded_count += 1
            except Exception as ex:
                decode_err = str(ex)
                b1_failed_count += 1

            pool_records[pool][field] = {
                "id": req_id,
                "raw_result": hex_val,
                "decoded": decode_res,
                "decode_error": decode_err,
            }

        # Step 3: Compute tickBitmap positions and build Batch 2 (tickBitmap for 3 words per pool)
        # 2 pools x 3 words = 6 eth_call
        batch2_reqs = []
        req_mapping_b2: Dict[int, Tuple[str, int]] = {}  # id -> (pool, word_pos)
        pool_word_positions: Dict[str, List[int]] = {}

        for pool in self.pools:
            rec = pool_records[pool]
            slot0_data = rec.get("slot0", {}).get("decoded")
            ts_data = rec.get("tickSpacing", {}).get("decoded")

            if slot0_data and ts_data and isinstance(slot0_data, dict) and isinstance(ts_data, int):
                current_tick = slot0_data.get("tick")
                spacing = ts_data
                try:
                    compressed = compute_compressed_tick(current_tick, spacing)
                    center_word = compute_center_word(compressed)
                    words = get_local_3_words(center_word)
                except Exception as ex:
                    words = []
                    degenerate_reasons.append(f"POOL_{pool}_WORD_CALC_FAILED: {ex}")
            else:
                words = []
                degenerate_reasons.append(f"POOL_{pool}_SLOT0_OR_TS_MISSING")

            pool_word_positions[pool] = words
            for w in words:
                data_payload = TICK_BITMAP_SELECTOR + encode_int16(w)
                batch2_reqs.append({
                    "jsonrpc": "2.0",
                    "id": call_id,
                    "method": "eth_call",
                    "params": [{"to": pool, "data": data_payload}, eip1898_blockref],
                })
                req_mapping_b2[call_id] = (pool, w)
                call_id += 1

        b2_raw_resps = self.dispatch(batch2_reqs) if batch2_reqs else []

        # Validate Batch 2 response IDs
        b2_seen_ids = set()
        b2_dup_ids = set()
        b2_resps_by_id = {}
        for r in b2_raw_resps:
            rid = r.get("id")
            if rid in b2_seen_ids:
                b2_dup_ids.add(rid)
            b2_seen_ids.add(rid)
            b2_resps_by_id[rid] = r

        # Decode Batch 2 bitmaps and extract initialized ticks
        pool_bitmaps: Dict[str, Dict[int, int]] = {p: {} for p in self.pools}
        pool_initialized_ticks: Dict[str, List[Dict[str, Any]]] = {p: [] for p in self.pools}
        b2_valid_decoded_count = 0
        b2_failed_count = 0

        for req_id, (pool, w) in req_mapping_b2.items():
            resp = b2_resps_by_id.get(req_id)
            if not resp or "result" not in resp:
                b2_failed_count += 1
                continue

            hex_val = resp.get("result")
            try:
                bm_val = decode_v3_tick_bitmap(hex_val)
                pool_bitmaps[pool][w] = bm_val
                b2_valid_decoded_count += 1

                # Extract initialized ticks
                spacing = pool_records[pool].get("tickSpacing", {}).get("decoded", 1)
                ticks_in_word = extract_initialized_ticks_from_bitmap(w, bm_val, spacing)
                pool_initialized_ticks[pool].extend(ticks_in_word)
            except Exception as ex:
                b2_failed_count += 1
                degenerate_reasons.append(f"POOL_{pool}_WORD_{w}_BITMAP_DECODE_FAILED: {ex}")

        # Step 4: Batch 3 - Query initialized ticks(int24) bounded up to 32 ticks total
        total_initialized_ticks_found = sum(len(ticks) for ticks in pool_initialized_ticks.values())
        all_candidate_ticks: List[Tuple[str, Dict[str, Any]]] = []
        for pool in self.pools:
            for t in pool_initialized_ticks[pool]:
                all_candidate_ticks.append((pool, t))

        is_truncated = total_initialized_ticks_found > self.max_initialized_ticks
        truncated_candidates = all_candidate_ticks[: self.max_initialized_ticks]
        bounded_ticks_queried_count = len(truncated_candidates)

        batch3_reqs = []
        req_mapping_b3: Dict[int, Tuple[str, Dict[str, Any]]] = {}  # id -> (pool, tick_info)
        for pool, t_info in truncated_candidates:
            tick_val = t_info["tick"]
            # Validate int24 bound
            if -8388608 <= tick_val <= 8388607:
                data_payload = TICKS_SELECTOR + encode_int24(tick_val)
                batch3_reqs.append({
                    "jsonrpc": "2.0",
                    "id": call_id,
                    "method": "eth_call",
                    "params": [{"to": pool, "data": data_payload}, eip1898_blockref],
                })
                req_mapping_b3[call_id] = (pool, t_info)
                call_id += 1
            else:
                degenerate_reasons.append(f"POOL_{pool}_TICK_{tick_val}_OUT_OF_INT24")

        b3_raw_resps = self.dispatch(batch3_reqs) if batch3_reqs else []

        # Validate Batch 3 responses
        b3_seen_ids = set()
        b3_dup_ids = set()
        b3_resps_by_id = {}
        for r in b3_raw_resps:
            rid = r.get("id")
            if rid in b3_seen_ids:
                b3_dup_ids.add(rid)
            b3_seen_ids.add(rid)
            b3_resps_by_id[rid] = r

        # Decode Batch 3 ticks(int24)
        pool_ticks_decoded: Dict[str, List[Dict[str, Any]]] = {p: [] for p in self.pools}
        b3_valid_decoded_count = 0
        b3_failed_count = 0
        b3_unknown_shape_count = 0

        for req_id, (pool, t_info) in req_mapping_b3.items():
            resp = b3_resps_by_id.get(req_id)
            if not resp or "result" not in resp:
                b3_failed_count += 1
                continue

            hex_val = resp.get("result")
            try:
                decoded_tick = decode_v3_ticks(hex_val)
                b3_valid_decoded_count += 1
                pool_ticks_decoded[pool].append({
                    "tick": t_info["tick"],
                    "compressed_tick": t_info["compressed_tick"],
                    "word_pos": t_info["word_pos"],
                    "bit_pos": t_info["bit_pos"],
                    "decoded": decoded_tick,
                    "raw_result": hex_val,
                })
            except ABIDecodeError as ex:
                b3_unknown_shape_count += 1
                b3_failed_count += 1
                degenerate_reasons.append(f"POOL_{pool}_TICK_{t_info['tick']}_UNKNOWN_SHAPE: {ex}")
            except Exception as ex:
                b3_failed_count += 1
                degenerate_reasons.append(f"POOL_{pool}_TICK_{t_info['tick']}_ERROR: {ex}")

        # Step 5: Recheck block header hash if within budget
        recheck_hash = None
        hash_matched = False
        final_head_observed = block_n
        head_delta = 0

        try:
            recheck_req = [
                {"jsonrpc": "2.0", "id": 900, "method": "eth_getBlockByNumber", "params": [hex(block_n), False]},
                {"jsonrpc": "2.0", "id": 901, "method": "eth_blockNumber", "params": []},
            ]
            recheck_resps = self.dispatch(recheck_req)
            recheck_map = {r.get("id"): r for r in recheck_resps}
            r900 = recheck_map.get(900, {}).get("result")
            r901 = recheck_map.get(901, {}).get("result")

            if isinstance(r900, dict):
                recheck_hash = r900.get("hash")
                hash_matched = (recheck_hash == header_hash)

            if isinstance(r901, str):
                final_head_observed = int(r901, 16)
                head_delta = final_head_observed - block_n
        except Exception as ex:
            degenerate_reasons.append(f"HEADER_RECHECK_FAILED: {ex}")

        mono_end = time.monotonic()
        total_mono_s = mono_end - self.start_mono
        total_wall_s = time.time() - self.start_wall

        # Coherence analysis across pools
        pools_evaluated_count = len(self.pools)
        pools_l_positive = 0
        pools_fee_positive = 0
        pools_spacing_positive = 0
        pools_token_order_valid = 0

        for pool in self.pools:
            rec = pool_records[pool]
            liq = rec.get("liquidity", {}).get("decoded")
            fee = rec.get("fee", {}).get("decoded")
            spacing = rec.get("tickSpacing", {}).get("decoded")
            t0 = rec.get("token0", {}).get("decoded")
            t1 = rec.get("token1", {}).get("decoded")

            if isinstance(liq, int) and liq > 0:
                pools_l_positive += 1
            if isinstance(fee, int) and fee > 0:
                pools_fee_positive += 1
            if isinstance(spacing, int) and spacing > 0:
                pools_spacing_positive += 1
            if isinstance(t0, str) and isinstance(t1, str) and int(t0, 16) < int(t1, 16):
                pools_token_order_valid += 1

        # Check Degeneracy conditions
        if pools_evaluated_count == 0:
            is_degenerate = True
            degenerate_reasons.append("ZERO_POOLS_EVALUATED")
        if total_initialized_ticks_found == 0:
            is_degenerate = True
            degenerate_reasons.append("ZERO_INITIALIZED_TICKS_IN_LOCAL_3_WORDS")
        if b1_failed_count > 0 or b2_failed_count > 0 or b3_failed_count > 0:
            degenerate_reasons.append(f"FAILED_CALLS: b1={b1_failed_count}, b2={b2_failed_count}, b3={b3_failed_count}")
        if not hash_matched:
            degenerate_reasons.append(f"HEADER_HASH_NOT_VERIFIED: expected={header_hash}, recheck={recheck_hash}")

        # Compute dynamic conclusion sentence
        total_planned_calls = len(batch1_reqs) + len(batch2_reqs) + len(batch3_reqs)
        total_valid_decoded = b1_valid_decoded_count + b2_valid_decoded_count + b3_valid_decoded_count
        decoded_delta = total_planned_calls - total_valid_decoded

        if pools_evaluated_count == 0:
            final_verdict = "UNKNOWN_ZERO_POOLS"
        elif not hash_matched:
            final_verdict = "UNKNOWN_HASH_UNVERIFIED"
        elif total_valid_decoded < total_planned_calls:
            final_verdict = "PARTIAL_UNKNOWN_DECODE_DEFICIT"
        elif pools_l_positive < pools_evaluated_count or pools_token_order_valid < pools_evaluated_count:
            final_verdict = "INCOHERENT_METADATA_DETECTED"
        else:
            final_verdict = "TICK_BUNDLE_COHERENT_VERIFIED"

        assembled_conclusion = (
            f"测量固定基准块 N={block_n}，区块哈希={header_hash}，链ID={chain_id_int}。 "
            f"评估池数量={pools_evaluated_count}。 "
            f"核心状态批次计划调用数={len(batch1_reqs)}，成功解码={b1_valid_decoded_count}/{len(batch1_reqs)}（差值={len(batch1_reqs) - b1_valid_decoded_count}），"
            f"L>0池数={pools_l_positive}/{pools_evaluated_count}，fee>0池数={pools_fee_positive}/{pools_evaluated_count}，"
            f"tickSpacing>0池数={pools_spacing_positive}/{pools_evaluated_count}，token0<token1池数={pools_token_order_valid}/{pools_evaluated_count}。 "
            f"局部3-Word位图批次计划调用数={len(batch2_reqs)}，成功解码={b2_valid_decoded_count}/{len(batch2_reqs)}。 "
            f"在局部3个Word中累计检索到初始化Tick数={total_initialized_ticks_found}，受限截断查询数={bounded_ticks_queried_count}/{self.max_initialized_ticks}（截断标志={is_truncated}）。 "
            f"Tick(int24)状态批次计划调用数={len(batch3_reqs)}，成功解码={b3_valid_decoded_count}/{len(batch3_reqs)}（异常/未知ABI结构数={b3_unknown_shape_count}）。 "
            f"区块头复测哈希匹配={hash_matched}（复测哈希={recheck_hash}），头块推进跨度=[{block_n}, {final_head_observed}]（跨度差值={head_delta}）。 "
            f"耗时：单调时钟={total_mono_s:.4f}s，墙上时钟={total_wall_s:.4f}s，RPC子调用数={self.subcall_count}/{self.max_subcalls}。 "
            f"裁决结果={final_verdict}。 "
            f"认证边界说明：本测量仅认证局部3个Word位图与受限<=32个初始化Tick的同块静态自洽性，非全池完整Tick证明，亦不包含动态套利或可执行EV净利润保证。"
        )

        return {
            "schema_version": "t024_tickbundle/1.0",
            "provenance": {
                "rpc_url": self.rpc_url,
                "chain_id": chain_id_int,
                "wall_start_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.start_wall)),
                "wall_duration_s": round(total_wall_s, 4),
                "mono_duration_s": round(total_mono_s, 4),
                "wall_budget_limit_s": self.max_wall_s,
                "max_rpc_subcalls_limit": self.max_subcalls,
                "actual_subcalls_count": self.subcall_count,
                "actual_dispatches_count": self.dispatch_count,
                "health_max_age_s": HEALTH_MAX_AGE_S,
            },
            "parameters": {
                "fixed_head_n": block_n,
                "header_hash": header_hash,
                "recheck_hash": recheck_hash,
                "hash_matched": hash_matched,
                "final_head_observed": final_head_observed,
                "head_delta": head_delta,
                "eip1898_blockref": eip1898_blockref,
                "pools": self.pools,
                "max_initialized_ticks": self.max_initialized_ticks,
                "selectors": {
                    **V3_CORE_SELECTORS,
                    "tickBitmap": TICK_BITMAP_SELECTOR,
                    "ticks": TICKS_SELECTOR,
                },
            },
            "metrics": {
                "batch1_core_planned": len(batch1_reqs),
                "batch1_core_decoded": b1_valid_decoded_count,
                "batch2_bitmaps_planned": len(batch2_reqs),
                "batch2_bitmaps_decoded": b2_valid_decoded_count,
                "total_initialized_ticks_found": total_initialized_ticks_found,
                "bounded_ticks_queried_count": bounded_ticks_queried_count,
                "is_truncated": is_truncated,
                "batch3_ticks_planned": len(batch3_reqs),
                "batch3_ticks_decoded": b3_valid_decoded_count,
                "batch3_unknown_shape_count": b3_unknown_shape_count,
                "total_l_positive": pools_l_positive,
                "total_fee_positive": pools_fee_positive,
                "total_tick_spacing_positive": pools_spacing_positive,
                "total_token_order_valid": pools_token_order_valid,
                "final_verdict": final_verdict,
            },
            "is_degenerate": is_degenerate,
            "degenerate_reasons": degenerate_reasons,
            "assembled_conclusion": assembled_conclusion,
            "pool_records": pool_records,
            "pool_bitmaps": {p: {str(k): hex(v) for k, v in bms.items()} for p, bms in pool_bitmaps.items()},
            "pool_ticks_decoded": pool_ticks_decoded,
        }


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------

def parse_args(args: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="T024 pinned V3 local tick-state bundle collector prototype.")
    parser.add_argument("--rpc-url", default=ALLOWED_RPC_URL, help=f"Driver target RPC URL (default: {ALLOWED_RPC_URL})")
    parser.add_argument("--health-file", help="Path to external health sentinel JSON file (required fresh <= 1.0s, ALIGNED)")
    parser.add_argument("--pause-file", help="Path to RPC pause sentinel file (fail-stop immediately with 42)")
    parser.add_argument("--out", help="Path to write JSON collector output artifact")
    parser.add_argument("--fixture", help="Path to offline injected JSON transport fixture (safe worker mode)")
    parser.add_argument("--execute-primary-rpc", action="store_true", help="Explicit primary authorization to execute against live RPC")
    return parser.parse_args(args)


def main(args: Optional[Sequence[str]] = None) -> int:
    parsed = parse_args(args)

    # Safety Guard: Worker NO real network/RPC/SSH.
    if parsed.execute_primary_rpc:
        transport = HttpRpcTransport(parsed.rpc_url)
    else:
        # Load fixture or fallback to built-in injected fixture based on T010 reference
        fixture_data = {}
        if parsed.fixture and os.path.exists(parsed.fixture):
            with open(parsed.fixture, "r", encoding="utf-8") as f:
                fixture_data = json.load(f)
        else:
            # Fallback mock fixture based on T010 verified data
            fixture_data = _build_default_injected_fixture()
        transport = InjectedTransport(fixture_data)

    collector = TickBundleCollector(
        transport=transport,
        rpc_url=parsed.rpc_url,
        pause_path=parsed.pause_file,
        health_path=parsed.health_file,
        pools=DEFAULT_V3_POOLS,
        max_wall_s=MAX_WALL_BUDGET_S,
        max_subcalls=MAX_RPC_SUBCALLS,
        max_initialized_ticks=MAX_INITIALIZED_TICKS,
    )

    try:
        results = collector.run()
    except Exception as ex:
        sys.stderr.write(f"Collector execution halted: {type(ex).__name__}: {ex}\n")
        return 1

    out_json = json.dumps(results, indent=2, ensure_ascii=False)
    if parsed.out:
        out_path = os.path.abspath(parsed.out)
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(out_json)
        print(f"Artifact written to {out_path}")

    # Output dynamic conclusion and summary to stdout
    print(f"VERDICT: {results['metrics']['final_verdict']}")
    print(f"CONCLUSION: {results['assembled_conclusion']}")
    return 0


def _build_default_injected_fixture() -> Dict[str, Any]:
    """Builds realistic injected fixture using T010 verified data and local tick bitmaps."""
    pool1 = DEFAULT_V3_POOLS[0]
    pool2 = DEFAULT_V3_POOLS[1]
    block_n = 82764120
    header_hash = "0xcaa9e42c0649f70c655bce11e53e256d88689036638cc2cc67237cdf81a49b38"

    # Search candidates for T010_coherent_actual.json
    candidate_paths = [
        "ops/t2/census/T010_coherent_actual.json",
        "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_coherent_actual.json",
    ]
    t010_data = None
    for cp in candidate_paths:
        if os.path.exists(cp):
            try:
                with open(cp, "r", encoding="utf-8") as f:
                    t010_data = json.load(f)
                break
            except Exception:
                pass

    calls: Dict[str, Any] = {}

    if t010_data and "field_records_by_pool" in t010_data:
        recs = t010_data["field_records_by_pool"]
        for p in (pool1, pool2):
            if p in recs:
                for f_name, f_info in recs[p].items():
                    sel = f_info.get("selector")
                    raw = f_info.get("raw_result")
                    if sel and raw:
                        calls[f"{p.lower()}:{sel.lower()}"] = raw
    else:
        # Fallback to exact raw results
        calls[f"{pool1}:0x3850c7bd"] = "0x00000000000000000000000000000000000000000003525d9807252dbf6ce78ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffcfb50000000000000000000000000000000000000000000000000000000000000095f0000000000000000000000000000000000000000000000000000000000002a390000000000000000000000000000000000000000000000000000000000002a3900000000000000000000000000000000000000000000000000000000000000440000000000000000000000000000000000000000000000000000000000000001"
        calls[f"{pool1}:0x1a686502"] = "0x00000000000000000000000000000000000000000000000034f19bcaeeaa902b"
        calls[f"{pool1}:0xddca3f43"] = "0x0000000000000000000000000000000000000000000000000000000000000064"
        calls[f"{pool1}:0xd0c93a7c"] = "0x0000000000000000000000000000000000000000000000000000000000000001"
        calls[f"{pool1}:0x0dfe1681"] = "0x0000000000000000000000000bd7d308f8e1639fab988df18a8011f41eacad73"
        calls[f"{pool1}:0xd21220a7"] = "0x0000000000000000000000005fc5360d0400a0fd4f2af552add042d716f1d168"

        calls[f"{pool2}:0x3850c7bd"] = "0x00000000000000000000000000000000000000000003524b78e9e20acb5ea884fffffffffffffffffffffffffffffffffffffffffffffffffffffffffffcfb4f000000000000000000000000000000000000000000000000000000000000050a0000000000000000000000000000000000000000000000000000000000000bb80000000000000000000000000000000000000000000000000000000000000bb800000000000000000000000000000000000000000000000000000000000000440000000000000000000000000000000000000000000000000000000000000001"
        calls[f"{pool2}:0x1a686502"] = "0x0000000000000000000000000000000000000000000000000cf6369c02d18472"
        calls[f"{pool2}:0xddca3f43"] = "0x00000000000000000000000000000000000000000000000000000000000001f4"
        calls[f"{pool2}:0xd0c93a7c"] = "0x000000000000000000000000000000000000000000000000000000000000000a"
        calls[f"{pool2}:0x0dfe1681"] = "0x0000000000000000000000000bd7d308f8e1639fab988df18a8011f41eacad73"
        calls[f"{pool2}:0xd21220a7"] = "0x0000000000000000000000005fc5360d0400a0fd4f2af552add042d716f1d168"

    # Bitmaps for local 3 words:
    # Pool 1: tickSpacing = 1, tick = -197808 -> compressed = -197808 -> word -773.
    # Words: -774, -773, -772.
    # Set bit 144 in -773 (comp = -197808, tick = -197808) and bit 150 (comp = -197802, tick = -197802).
    # Set bit 200 in -774 (comp = -198072, tick = -198072).
    bm_p1_774 = (1 << 200)
    bm_p1_773 = (1 << 144) | (1 << 150)
    bm_p1_772 = 0
    calls[f"{pool1}:{TICK_BITMAP_SELECTOR}{encode_int16(-774)}"] = "0x" + hex(bm_p1_774)[2:].zfill(64)
    calls[f"{pool1}:{TICK_BITMAP_SELECTOR}{encode_int16(-773)}"] = "0x" + hex(bm_p1_773)[2:].zfill(64)
    calls[f"{pool1}:{TICK_BITMAP_SELECTOR}{encode_int16(-772)}"] = "0x" + hex(bm_p1_772)[2:].zfill(64)

    # Pool 2: tickSpacing = 10, tick = -197809 -> compressed = -19781 -> word -78.
    # Words: -79, -78, -77.
    # Set bit 19 in -78 (comp = -19781, tick = -197810).
    # Set bit 5 in -77 (comp = -19707, tick = -197070).
    bm_p2_79 = 0
    bm_p2_78 = (1 << 19)
    bm_p2_77 = (1 << 5)
    calls[f"{pool2}:{TICK_BITMAP_SELECTOR}{encode_int16(-79)}"] = "0x" + hex(bm_p2_79)[2:].zfill(64)
    calls[f"{pool2}:{TICK_BITMAP_SELECTOR}{encode_int16(-78)}"] = "0x" + hex(bm_p2_78)[2:].zfill(64)
    calls[f"{pool2}:{TICK_BITMAP_SELECTOR}{encode_int16(-77)}"] = "0x" + hex(bm_p2_77)[2:].zfill(64)

    # Valid 8-word return for ticks(int24)
    w_gross = "00000000000000000000000000000000000000000000000000000000000f4240"
    w_net = "000000000000000000000000000000000000000000000000000000000007a120"
    w_zeros = "0000000000000000000000000000000000000000000000000000000000000000"
    w_sec_out = "000000000000000000000000000000000000000000000000000000000000000a"
    w_init = "0000000000000000000000000000000000000000000000000000000000000001"
    valid_ticks_hex = "0x" + w_gross + w_net + w_zeros + w_zeros + w_zeros + w_zeros + w_sec_out + w_init

    # Calls for ticks:
    # Pool 1 ticks: -197944, -197744, -197738
    calls[f"{pool1}:{TICKS_SELECTOR}{encode_int24(-197944)}"] = valid_ticks_hex
    calls[f"{pool1}:{TICKS_SELECTOR}{encode_int24(-197744)}"] = valid_ticks_hex
    calls[f"{pool1}:{TICKS_SELECTOR}{encode_int24(-197738)}"] = valid_ticks_hex

    # Pool 2 ticks: -199490, -197070
    calls[f"{pool2}:{TICKS_SELECTOR}{encode_int24(-199490)}"] = valid_ticks_hex
    calls[f"{pool2}:{TICKS_SELECTOR}{encode_int24(-197070)}"] = valid_ticks_hex

    return {
        "chainId": ALLOWED_CHAIN_ID_HEX,
        "blockNumber": hex(block_n),
        "default_header": {
            "number": hex(block_n),
            "hash": header_hash,
        },
        "headers": {
            "latest": {"number": hex(block_n), "hash": header_hash},
            hex(block_n): {"number": hex(block_n), "hash": header_hash},
        },
        "calls": calls,
        "calls_by_selector": {
            f"{pool1}:{TICKS_SELECTOR}": valid_ticks_hex,
            f"{pool2}:{TICKS_SELECTOR}": valid_ticks_hex,
        },
    }


if __name__ == "__main__":
    sys.exit(main())
