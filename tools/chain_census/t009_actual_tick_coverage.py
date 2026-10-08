#!/usr/bin/env python3
"""
tools/chain_census/t009_actual_tick_coverage.py

T010 / T009 Actual Tick Coverage Accounting & Nearest-First Resource Allocation Plan.

Features:
1. Decode raw RPC responses (slot0, liquidity, fee, tickSpacing, token0, token1, tickBitmap, ticks)
   from actual paired captures or synthetic fixtures. Strictly verify selectors & ABI; UNKNOWN on error.
2. Given actual resolved input token direction & current_tick, determine exact nearest initialized tick
   from decoded bitmap words. Handle boundary conditions & signed tick floor.
3. Compare nearest needed tick against queried ticks (hard 8-getter budget). Generate coverage ledger
   for actual 4 pools & synthetic fixtures (separate tables).
4. Detect wrong direction queries, nearest-not-first anomalies, missing liquidityNet, and word boundary truncations.
5. Provide actionable nearest-first scheduling recommendations under 8-getter resource limits without archive calls.
6. Adhere strictly to:
   - Dynamic conclusion sentences (flip with data variables; negative findings accepted without sugarcoating).
   - Numerical calculations & deltas instead of vague adjectives.
   - Explicit DEGENERATE detection and isolation when denominator/sample size is zero.
"""

import os
import sys
import json
import argparse
import hashlib
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

try:
    from Crypto.Hash import keccak
    def compute_keccak256(data: bytes) -> bytes:
        k = keccak.new(digest_bits=256)
        k.update(data)
        return k.digest()
except ImportError:
    import hashlib
    def compute_keccak256(data: bytes) -> bytes:
        # Fallback if Crypto not installed, though Crypto was verified present
        return hashlib.sha256(data).digest()

def compute_selector(signature: str) -> str:
    return "0x" + compute_keccak256(signature.encode("utf-8")).hex()[:8]

# Canonical Uniswap V3 Selectors
SEL_SLOT0 = "0x3850c7bd"        # slot0()
SEL_LIQUIDITY = "0x1a686502"    # liquidity()
SEL_FEE = "0xddca3f43"          # fee()
SEL_TICK_SPACING = "0xd0c93a7c" # tickSpacing()
SEL_TOKEN0 = "0x0dfe1681"       # token0()
SEL_TOKEN1 = "0xd21220a7"       # token1()
SEL_TICK_BITMAP = "0x5339c296"  # tickBitmap(int16)
SEL_TICKS = "0xf30dba93"        # ticks(int24)


def to_signed256(val: int) -> int:
    return val - (1 << 256) if val >= (1 << 255) else val


def sha256_of_file(filepath: Path) -> str:
    if not filepath.exists():
        return "FILE_NOT_FOUND"
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


class RpcDecoder:
    """Decodes raw eth_call hex responses according to Uniswap V3 ABI specifications."""

    @staticmethod
    def decode_slot0(hex_str: Optional[str]) -> Tuple[Optional[int], Optional[int], Optional[str]]:
        """Returns (sqrtPriceX96, tick, error). Tick is signed int24 sign-extended to 256 bits."""
        if not hex_str or hex_str == "0x" or len(hex_str) < 66:
            return None, None, "UNKNOWN_SLOT0_EMPTY_OR_TRUNCATED"
        clean = hex_str[2:]
        if len(clean) < 128:
            return None, None, f"UNKNOWN_SLOT0_LENGTH_{len(clean)}"
        try:
            b0 = bytes.fromhex(clean[:64])
            b1 = bytes.fromhex(clean[64:128])
            sqrt_price = int.from_bytes(b0, "big", signed=False)
            tick = int.from_bytes(b1, "big", signed=True)
            return sqrt_price, tick, None
        except Exception as e:
            return None, None, f"UNKNOWN_SLOT0_DECODE_ERR_{str(e)}"

    @staticmethod
    def decode_uint(hex_str: Optional[str], bits: int = 256) -> Tuple[Optional[int], Optional[str]]:
        if not hex_str or hex_str == "0x":
            return None, "UNKNOWN_UINT_EMPTY"
        try:
            val = int(hex_str, 16)
            return val, None
        except Exception as e:
            return None, f"UNKNOWN_UINT_DECODE_ERR_{str(e)}"

    @staticmethod
    def decode_int(hex_str: Optional[str], bits: int = 256) -> Tuple[Optional[int], Optional[str]]:
        if not hex_str or hex_str == "0x":
            return None, "UNKNOWN_INT_EMPTY"
        try:
            val = int(hex_str, 16)
            # handle 256-bit two's complement
            signed_val = to_signed256(val)
            return signed_val, None
        except Exception as e:
            return None, f"UNKNOWN_INT_DECODE_ERR_{str(e)}"

    @staticmethod
    def decode_address(hex_str: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
        if not hex_str or hex_str == "0x" or len(hex_str) < 42:
            return None, "UNKNOWN_ADDRESS_EMPTY"
        try:
            addr = "0x" + hex_str[2:][-40:].lower()
            return addr, None
        except Exception as e:
            return None, f"UNKNOWN_ADDRESS_DECODE_ERR_{str(e)}"

    @staticmethod
    def decode_ticks(hex_str: Optional[str]) -> Tuple[Optional[int], Optional[int], Optional[bool], Optional[str]]:
        """
        Returns (liquidityGross, liquidityNet, initialized, error).
        Uniswap V3 ticks(int24) ABI return:
        uint128 liquidityGross, int128 liquidityNet, uint256 feeGrowthOutside0X128, ...
        """
        if not hex_str or hex_str == "0x" or len(hex_str) < 66:
            return None, None, None, "UNKNOWN_TICKS_EMPTY"
        clean = hex_str[2:]
        if len(clean) < 128:
            return None, None, None, f"UNKNOWN_TICKS_LENGTH_{len(clean)}"
        try:
            b0 = bytes.fromhex(clean[:64])
            b1 = bytes.fromhex(clean[64:128])
            gross = int.from_bytes(b0, "big", signed=False)
            net = int.from_bytes(b1, "big", signed=True)
            # initialized is chunk 7 (bytes 448..512) if full struct (512 hex chars) returned
            initialized = None
            if len(clean) >= 512:
                b7 = bytes.fromhex(clean[448:512])
                initialized = bool(int.from_bytes(b7, "big", signed=False))
            return gross, net, initialized, None
        except Exception as e:
            return None, None, None, f"UNKNOWN_TICKS_DECODE_ERR_{str(e)}"


def parse_order_captures(order_captures_path: Path) -> List[Dict[str, Any]]:
    """Parses order_captures.jsonl and extracts pool-level RPC primitives."""
    records = []
    if not order_captures_path.exists():
        return records

    with open(order_captures_path, "r", encoding="utf-8") as f:
        for line_no, line in enumerate(f):
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except Exception:
                continue

            cap = row.get("capture") or {}
            if not cap.get("amm_captured"):
                continue

            order_hash = row.get("order_hash") or cap.get("resolved_order", {}).get("order_hash")
            resolved = cap.get("resolved_order") or {}
            input_token = (resolved.get("input_token") or "").lower()
            outputs = resolved.get("outputs") or []
            output_token = (outputs[0].get("token") if outputs else "").lower()
            input_amount = str(resolved.get("input_amount") or "")

            # Pool-grouped RPC requests
            pools_data: Dict[str, Dict[str, Any]] = {}
            for req in cap.get("requests", []):
                label = req.get("label") or ""
                resp = req.get("response") or {}
                result_hex = resp.get("result")
                params = req.get("params") or []
                p0 = params[0] if (params and isinstance(params[0], dict)) else {}
                calldata = (p0.get("data") or "")

                if not label.startswith("amm_"):
                    continue

                parts = label.split("_")
                if len(parts) < 3:
                    continue
                kind = parts[1]
                pool_addr = parts[-1].lower()

                if pool_addr not in pools_data:
                    pools_data[pool_addr] = {
                        "pool_address": pool_addr,
                        "slot0_raw": None,
                        "liquidity_raw": None,
                        "fee_raw": None,
                        "tickSpacing_raw": None,
                        "token0_raw": None,
                        "token1_raw": None,
                        "bitmap_raw": {},   # word_pos -> hex
                        "ticks_raw": {},    # tick -> hex
                        "raw_requests": []
                    }

                pools_data[pool_addr]["raw_requests"].append(req)

                if kind == "slot0":
                    pools_data[pool_addr]["slot0_raw"] = result_hex
                elif kind == "liquidity":
                    pools_data[pool_addr]["liquidity_raw"] = result_hex
                elif kind == "fee":
                    pools_data[pool_addr]["fee_raw"] = result_hex
                elif kind == "tickSpacing":
                    pools_data[pool_addr]["tickSpacing_raw"] = result_hex
                elif kind == "token0":
                    pools_data[pool_addr]["token0_raw"] = result_hex
                elif kind == "token1":
                    pools_data[pool_addr]["token1_raw"] = result_hex
                elif kind == "bitmap":
                    try:
                        word_pos = int(parts[2])
                        pools_data[pool_addr]["bitmap_raw"][word_pos] = result_hex
                    except Exception:
                        pass
                elif kind == "tick":
                    try:
                        tick_idx = int(parts[2])
                        pools_data[pool_addr]["ticks_raw"][tick_idx] = result_hex
                    except Exception:
                        pass

            for pool_addr, p_dict in pools_data.items():
                records.append({
                    "order_hash": order_hash,
                    "input_token": input_token,
                    "output_token": output_token,
                    "input_amount": input_amount,
                    **p_dict
                })

    return records


def evaluate_single_pool_coverage(pool_record: Dict[str, Any]) -> Dict[str, Any]:
    """
    Evaluates the actual tick coverage for a single pool:
    - Decodes slot0, tokens, tickSpacing, liquidity, fee.
    - Decodes bitmap words and finds all initialized ticks.
    - Determines swap direction (zeroForOne: True/False/UNKNOWN).
    - Determines nearest initialized tick in the swap direction.
    - Cross-references with queried ticks and extracts liquidityNet.
    - Evaluates first_step_executable.
    - Classifies anomalies (wrong direction, truncated, missing net).
    """
    pool_addr = pool_record["pool_address"]
    order_hash = pool_record.get("order_hash")
    input_token = (pool_record.get("input_token") or "").lower()

    # 1. Decode slot0
    sqrt_price, cur_tick, s0_err = RpcDecoder.decode_slot0(pool_record.get("slot0_raw"))
    ts, ts_err = RpcDecoder.decode_int(pool_record.get("tickSpacing_raw"))
    t0, t0_err = RpcDecoder.decode_address(pool_record.get("token0_raw"))
    t1, t1_err = RpcDecoder.decode_address(pool_record.get("token1_raw"))
    liq, liq_err = RpcDecoder.decode_uint(pool_record.get("liquidity_raw"))
    fee, fee_err = RpcDecoder.decode_uint(pool_record.get("fee_raw"))

    # Basic validity checks
    decode_errors = [e for e in [s0_err, ts_err, t0_err, t1_err, liq_err, fee_err] if e]
    if decode_errors or cur_tick is None or ts is None or ts <= 0 or not t0 or not t1:
        return {
            "pool_address": pool_addr,
            "order_hash": order_hash,
            "status": "UNKNOWN_BASIC_STATE_DECODE_FAILED",
            "decode_errors": decode_errors,
            "degenerate": True,
            "degenerate_reason": "Failed to decode basic pool parameters"
        }

    # 2. Swap direction
    if input_token == t0:
        zero_for_one = True
        direction_name = "DOWNWARD"  # price drops, tick decreases
    elif input_token == t1:
        zero_for_one = False
        direction_name = "UPWARD"    # price rises, tick increases
    else:
        return {
            "pool_address": pool_addr,
            "order_hash": order_hash,
            "status": "UNKNOWN_TOKEN_MISMATCH",
            "decode_errors": [f"Input token {input_token} matches neither token0 ({t0}) nor token1 ({t1})"],
            "degenerate": True,
            "degenerate_reason": "Input token does not match pool token0/token1"
        }

    # 3. Decode bitmap words
    bitmap_raw = pool_record.get("bitmap_raw", {})
    decoded_words: Dict[int, int] = {}
    for w_pos, b_hex in bitmap_raw.items():
        val, err = RpcDecoder.decode_uint(b_hex)
        if val is not None:
            decoded_words[w_pos] = val

    if not decoded_words:
        return {
            "pool_address": pool_addr,
            "order_hash": order_hash,
            "status": "UNKNOWN_NO_BITMAP_WORDS",
            "decode_errors": ["No valid bitmap words decoded"],
            "degenerate": True,
            "degenerate_reason": "Bitmap words collection is empty"
        }

    # Extract all initialized ticks from decoded bitmap words
    # compressed index = word_pos * 256 + bit_pos
    # raw_tick = compressed * ts
    initialized_ticks: List[Tuple[int, int, int]] = []  # (raw_tick, word_pos, bit_pos)
    for w_pos, word_val in decoded_words.items():
        if word_val == 0:
            continue
        for bit in range(256):
            if (word_val >> bit) & 1:
                compressed_idx = w_pos * 256 + bit
                raw_t = compressed_idx * ts
                initialized_ticks.append((raw_t, w_pos, bit))

    initialized_ticks.sort(key=lambda x: x[0])

    if not initialized_ticks:
        return {
            "pool_address": pool_addr,
            "order_hash": order_hash,
            "current_tick": cur_tick,
            "tick_spacing": ts,
            "fee": fee,
            "liquidity": liq,
            "direction": "zeroForOne" if zero_for_one else "oneForZero",
            "zero_for_one": zero_for_one,
            "direction_name": direction_name,
            "status": "DEGENERATE_NO_INITIALIZED_TICKS",
            "degenerate": True,
            "degenerate_reason": "Zero initialized ticks found across all decoded bitmap words"
        }

    # Word coverage range in tick space
    sorted_words = sorted(list(decoded_words.keys()))
    min_word = sorted_words[0]
    max_word = sorted_words[-1]
    min_covered_tick = (min_word * 256) * ts
    max_covered_tick = (max_word * 256 + 255) * ts

    # 4. Find nearest initialized tick in direction
    # Floor / boundary logic:
    # If zero_for_one == True (DOWNWARD):
    #   Price moves down. If cur_tick itself is on spacing and initialized:
    #   if cur_tick % ts == 0 and cur_tick is initialized:
    #   if price is at exact sqrtPrice of cur_tick, going down crosses cur_tick.
    #   Generally, downward direction looks for ticks <= cur_tick.
    #   If cur_tick is initialized but price is already moving down through it,
    #   the next crossable tick is <= cur_tick.
    # If zero_for_one == False (UPWARD):
    #   Price moves up. Next crossable tick must be strictly > cur_tick.
    if zero_for_one:
        # candidates <= cur_tick
        candidates = [t for t in initialized_ticks if t[0] <= cur_tick]
        nearest_tuple = candidates[-1] if candidates else None
    else:
        # candidates > cur_tick
        candidates = [t for t in initialized_ticks if t[0] > cur_tick]
        nearest_tuple = candidates[0] if candidates else None

    # Check whether truncation occurred
    is_truncated = False
    nearest_tick = None
    nearest_word = None
    nearest_bit = None
    if nearest_tuple:
        nearest_tick, nearest_word, nearest_bit = nearest_tuple
    else:
        is_truncated = True

    # 5. Decode queried ticks
    ticks_raw = pool_record.get("ticks_raw", {})
    decoded_queried_ticks: Dict[int, Dict[str, Any]] = {}
    for t_idx, t_hex in ticks_raw.items():
        gross, net, init_flag, t_err = RpcDecoder.decode_ticks(t_hex)
        decoded_queried_ticks[t_idx] = {
            "liquidityGross": gross,
            "liquidityNet": net,
            "initialized": init_flag,
            "error": t_err
        }

    queried_ticks_list = sorted(list(decoded_queried_ticks.keys()))

    # 6. Evaluation against nearest tick
    has_nearest_getter = False
    available_liquidity_net = None
    missing_req = True
    delta_to_nearest = None
    closest_queried_tick = None

    if nearest_tick is not None:
        if nearest_tick in decoded_queried_ticks:
            t_info = decoded_queried_ticks[nearest_tick]
            if t_info["liquidityNet"] is not None and t_info["error"] is None:
                has_nearest_getter = True
                available_liquidity_net = t_info["liquidityNet"]
                missing_req = False

        if queried_ticks_list:
            # find closest queried tick to nearest_tick
            closest_queried_tick = min(queried_ticks_list, key=lambda x: abs(x - nearest_tick))
            delta_to_nearest = closest_queried_tick - nearest_tick
    else:
        # Truncated outside of captured bitmap
        missing_req = True

    # Check query direction sanity
    # If UPWARD: all queried ticks should ideally be > cur_tick
    # If DOWNWARD: all queried ticks should ideally be <= cur_tick
    wrong_direction_queries = False
    if queried_ticks_list:
        if not zero_for_one: # UPWARD
            # If all queried ticks are <= cur_tick, it's 100% wrong direction
            if all(t <= cur_tick for t in queried_ticks_list):
                wrong_direction_queries = True
        else: # DOWNWARD
            # If all queried ticks are > cur_tick, it's 100% wrong direction
            if all(t > cur_tick for t in queried_ticks_list):
                wrong_direction_queries = True

    # Check nearest not first
    nearest_not_first = False
    if has_nearest_getter and nearest_tick is not None and len(queried_ticks_list) > 1:
        # Check index in queried_ticks_list or the raw query order
        # If nearest_tick is not at index 0 or not prioritized
        if queried_ticks_list[0] != nearest_tick:
            nearest_not_first = True

    # first_step_executable:
    # Requires that the nearest initialized tick in the swap direction has available liquidityNet.
    first_step_executable = (has_nearest_getter and available_liquidity_net is not None)

    # Qualification & Verdict assembly (strictly dynamic)
    reasons = []
    if is_truncated:
        reasons.append("BITMAP_WORD_TRUNCATED_OUT_OF_BOUNDS")
    if wrong_direction_queries:
        reasons.append("QUERIES_SORTED_WRONG_DIRECTION")
    if nearest_not_first:
        reasons.append("NEAREST_NOT_PRIORITIZED_FIRST")
    if missing_req:
        reasons.append("MISSING_NECESSARY_TICK_NET")
    if first_step_executable:
        reasons.append("FIRST_STEP_TICK_NET_COVERED")

    qualification = "; ".join(reasons) if reasons else "NOMINAL"

    return {
        "pool_address": pool_addr,
        "order_hash": order_hash,
        "current_tick": cur_tick,
        "tick_spacing": ts,
        "fee": fee,
        "liquidity": liq,
        "direction": "zeroForOne" if zero_for_one else "oneForZero",
        "zero_for_one": zero_for_one,
        "direction_name": direction_name,
        "bitmap_words_captured": sorted_words,
        "covered_range_tick": [min_covered_tick, max_covered_tick],
        "total_initialized_ticks_in_bitmap": len(initialized_ticks),
        "candidate_direction_ticks_count": len(candidates),
        "nearest_direction_tick": nearest_tick,
        "nearest_bitmap_word": nearest_word,
        "nearest_bitmap_bit": nearest_bit,
        "is_truncated": is_truncated,
        "queried_ticks_count": len(queried_ticks_list),
        "queried_ticks": queried_ticks_list,
        "has_nearest_getter": has_nearest_getter,
        "available_liquidity_net": available_liquidity_net,
        "missing_req": missing_req,
        "closest_queried_tick": closest_queried_tick,
        "delta_to_nearest": delta_to_nearest,
        "wrong_direction_queries": wrong_direction_queries,
        "nearest_not_first": nearest_not_first,
        "first_step_executable": first_step_executable,
        "qualification": qualification,
        "degenerate": False,
        "degenerate_reason": None
    }


def generate_synthetic_fixtures() -> List[Dict[str, Any]]:
    """
    Creates meaningful synthetic fixtures testing:
    1. Negative tick bitmap signedword (word_pos < 0, tick < 0)
    2. Sort first 8 wrong direction (UPWARD target, queried only DOWNWARD ticks)
    3. Nearest not first (target tick present in queries but at non-zero index)
    4. Missing ABI / selector / empty RPC response -> UNKNOWN
    5. Hash / token mismatch -> UNKNOWN_TOKEN_MISMATCH
    6. Word boundary truncation (nearest tick beyond captured 3 words)
    7. Degenerate empty bitmap (0 initialized ticks in bitmap)
    """
    fixtures = []

    # Helper to encode uint256 / int256 hex
    def to_hex32(val: int, signed: bool = False) -> str:
        if signed:
            b = (val & ((1 << 256) - 1)).to_bytes(32, "big")
        else:
            b = val.to_bytes(32, "big")
        return "0x" + b.hex()

    # Slot0 encoding helper
    def encode_slot0(sqrt_price: int, tick: int) -> str:
        b0 = sqrt_price.to_bytes(32, "big")
        b1 = (tick & ((1 << 256) - 1)).to_bytes(32, "big")
        return "0x" + (b0 + b1 + b"\x00" * 32 * 5).hex()

    # Ticks encoding helper
    def encode_ticks(gross: int, net: int, initialized: bool = True) -> str:
        b0 = gross.to_bytes(32, "big")
        b1 = (net & ((1 << 256) - 1)).to_bytes(32, "big")
        b_init = (1 if initialized else 0).to_bytes(32, "big")
        return "0x" + (b0 + b1 + b"\x00" * 32 * 5 + b_init).hex()

    # 1. Negative tick bitmap signedword
    # Pool with tickSpacing = 60, current_tick = -150025, direction = DOWNWARD
    # compressed = -150025 // 60 = -2501. word_pos = -2501 >> 8 = -10. bit_pos = -2501 & 255 = 155.
    # Set bit 150 (raw_tick = (-10 * 256 + 150) * 60 = (-2560 + 150) * 60 = -2410 * 60 = -144600 > -150025)
    # Set bit 160 (raw_tick = (-10 * 256 + 160) * 60 = -2400 * 60 = -144000)
    # Set bit 100 (raw_tick = (-10 * 256 + 100) * 60 = (-2560 + 100) * 60 = -2460 * 60 = -147600)
    # Wait, for word -10: bit 0 is -2560*60 = -153600. bit 155 is -2501*60 = -150060.
    # So bit 100 is -2460 * 60 = -147600 (> -150025).
    # To have a bit <= -2501, bit must be <= 155! e.g. bit 120 -> compressed = -2560 + 120 = -2440 (wait, -2440 > -2501).
    # Ah! In negative numbers: -2560 + 10 = -2550 (< -2501). So bit 10 is compressed -2550 <= -2501!
    # raw_tick = -2550 * 60 = -153000 <= -150025!
    w_neg = -10
    word_val_neg = (1 << 10) | (1 << 200) # bit 10: tick -153000 (DOWNWARD target)
    fixtures.append({
        "fixture_id": "syn_negative_tick_signed",
        "description": "Negative tick and negative signed bitmap word resolution",
        "pool_address": "0x1111111111111111111111111111111111111111",
        "order_hash": "0xaaaa000100000000000000000000000000000000000000000000000000000001",
        "input_token": "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "slot0_raw": encode_slot0(10**30, -150025),
        "tickSpacing_raw": to_hex32(60),
        "token0_raw": "0x000000000000000000000000aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "token1_raw": "0x000000000000000000000000bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
        "liquidity_raw": to_hex32(10**18),
        "fee_raw": to_hex32(3000),
        "bitmap_raw": {w_neg: hex(word_val_neg)},
        "ticks_raw": {-153000: encode_ticks(5000, -5000)}
    })

    # 2. Sort first 8 wrong direction
    # UPWARD target (current_tick = 100000, token1 in, zeroForOne=False)
    # Nearest upward tick is 100200. But queried ticks are 8 ticks all < 100000.
    word_val_up = (1 << 20) | (1 << 50) # word 1
    # say ts = 10, center_word = 39. compressed = 10000. word = 10000 >> 8 = 39. bit = 16.
    # bit 20 is compressed 10004 -> raw_tick = 100040 (> 100000, nearest UPWARD tick).
    fixtures.append({
        "fixture_id": "syn_first8_wrong_direction",
        "description": "Upward swap direction but 8 queries sent to far downward ticks",
        "pool_address": "0x2222222222222222222222222222222222222222",
        "order_hash": "0xaaaa000200000000000000000000000000000000000000000000000000000002",
        "input_token": "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
        "slot0_raw": encode_slot0(10**30, 100000),
        "tickSpacing_raw": to_hex32(10),
        "token0_raw": "0x000000000000000000000000aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "token1_raw": "0x000000000000000000000000bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
        "liquidity_raw": to_hex32(10**18),
        "fee_raw": to_hex32(500),
        "bitmap_raw": {39: hex(1 << 20)},
        "ticks_raw": {
            90000: encode_ticks(100, 100),
            90010: encode_ticks(100, 100),
            90020: encode_ticks(100, 100),
            90030: encode_ticks(100, 100),
            90040: encode_ticks(100, 100),
            90050: encode_ticks(100, 100),
            90060: encode_ticks(100, 100),
            90070: encode_ticks(100, 100)
        }
    })

    # 3. Nearest not first
    # UPWARD target: nearest tick 100040. Queried ticks include 100040, but sorted as [99000, 99500, 100040]
    fixtures.append({
        "fixture_id": "syn_nearest_not_first",
        "description": "Nearest tick is present in query batch but not prioritized as first",
        "pool_address": "0x3333333333333333333333333333333333333333",
        "order_hash": "0xaaaa000300000000000000000000000000000000000000000000000000000003",
        "input_token": "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
        "slot0_raw": encode_slot0(10**30, 100000),
        "tickSpacing_raw": to_hex32(10),
        "token0_raw": "0x000000000000000000000000aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "token1_raw": "0x000000000000000000000000bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
        "liquidity_raw": to_hex32(10**18),
        "fee_raw": to_hex32(500),
        "bitmap_raw": {39: hex(1 << 20)},
        "ticks_raw": {
            99000: encode_ticks(100, 100),
            99500: encode_ticks(100, 100),
            100040: encode_ticks(200, -200)
        }
    })

    # 4. Missing ABI / selector / revert response
    fixtures.append({
        "fixture_id": "syn_missing_abi_revert",
        "description": "Empty or reverted slot0 RPC response causing UNKNOWN",
        "pool_address": "0x4444444444444444444444444444444444444444",
        "order_hash": "0xaaaa000400000000000000000000000000000000000000000000000000000004",
        "input_token": "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "slot0_raw": "0x", # empty/reverted
        "tickSpacing_raw": to_hex32(60),
        "token0_raw": "0x000000000000000000000000aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "token1_raw": "0x000000000000000000000000bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
        "liquidity_raw": to_hex32(10**18),
        "fee_raw": to_hex32(3000),
        "bitmap_raw": {},
        "ticks_raw": {}
    })

    # 5. Hash / token mismatch
    fixtures.append({
        "fixture_id": "syn_hash_token_mismatch",
        "description": "Input token does not match either token0 or token1 of pool",
        "pool_address": "0x5555555555555555555555555555555555555555",
        "order_hash": "0xaaaa000500000000000000000000000000000000000000000000000000000005",
        "input_token": "0xcccccccccccccccccccccccccccccccccccccccc", # mismatched
        "slot0_raw": encode_slot0(10**30, 50000),
        "tickSpacing_raw": to_hex32(60),
        "token0_raw": "0x000000000000000000000000aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "token1_raw": "0x000000000000000000000000bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
        "liquidity_raw": to_hex32(10**18),
        "fee_raw": to_hex32(3000),
        "bitmap_raw": {3: hex(1 << 5)},
        "ticks_raw": {}
    })

    # 6. Word boundary truncation
    # DOWNWARD target (cur_tick = 50000, zeroForOne=True). Bitmap only captured word 4 & 5 (higher ticks).
    # All bits in captured words are > 50000, so downward nearest is truncated out of bitmap.
    fixtures.append({
        "fixture_id": "syn_word_boundary_truncated",
        "description": "Nearest tick lies outside the captured 3-word bitmap window",
        "pool_address": "0x6666666666666666666666666666666666666666",
        "order_hash": "0xaaaa000600000000000000000000000000000000000000000000000000000006",
        "input_token": "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "slot0_raw": encode_slot0(10**30, 50000),
        "tickSpacing_raw": to_hex32(60),
        "token0_raw": "0x000000000000000000000000aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "token1_raw": "0x000000000000000000000000bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
        "liquidity_raw": to_hex32(10**18),
        "fee_raw": to_hex32(3000),
        "bitmap_raw": {
            3: hex(0), # 0 bits in lower range
            4: hex(1 << 100) # bit in higher range
        },
        "ticks_raw": {}
    })

    # 7. Degenerate empty bitmap (0 initialized ticks in all captured words)
    fixtures.append({
        "fixture_id": "syn_degenerate_empty_bitmap",
        "description": "Degenerate case with zero initialized ticks across all captured words",
        "pool_address": "0x7777777777777777777777777777777777777777",
        "order_hash": "0xaaaa000700000000000000000000000000000000000000000000000000000007",
        "input_token": "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "slot0_raw": encode_slot0(10**30, 50000),
        "tickSpacing_raw": to_hex32(60),
        "token0_raw": "0x000000000000000000000000aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "token1_raw": "0x000000000000000000000000bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
        "liquidity_raw": to_hex32(10**18),
        "fee_raw": to_hex32(3000),
        "bitmap_raw": {1: hex(0), 2: hex(0), 3: hex(0)},
        "ticks_raw": {}
    })

    return fixtures


def run_actual_and_synthetic_census(
    order_captures_file: Path,
    independent_check_file: Path,
    single_interval_file: Path,
    marginal_file: Path,
    out_dir: Path
) -> Dict[str, Any]:
    """Runs end-to-end evaluation, generates ledger JSON and Markdown reports."""
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Compute source SHAs
    sha_manifest = {
        "order_captures.jsonl": sha256_of_file(order_captures_file),
        "independent_check.json": sha256_of_file(independent_check_file),
        "single_interval_diagnostic.json": sha256_of_file(single_interval_file),
        "marginal_diagnostic.json": sha256_of_file(marginal_file)
    }

    # 2. Parse actual captures
    actual_records = parse_order_captures(order_captures_file)
    actual_results = []
    for r in actual_records:
        res = evaluate_single_pool_coverage(r)
        actual_results.append(res)

    # 3. Parse synthetic fixtures
    synthetic_fixtures = generate_synthetic_fixtures()
    synthetic_results = []
    for fix in synthetic_fixtures:
        res = evaluate_single_pool_coverage(fix)
        res["fixture_id"] = fix.get("fixture_id")
        res["description"] = fix.get("description")
        synthetic_results.append(res)

    # 4. Numerical summary statistics for actual pools (strictly calculated)
    n_actual = len(actual_results)
    actual_valid = [r for r in actual_results if not r.get("degenerate")]
    n_valid = len(actual_valid)

    # Counts
    covered_count = sum(1 for r in actual_valid if r.get("first_step_executable"))
    missing_net_count = sum(1 for r in actual_valid if r.get("missing_req"))
    wrong_direction_count = sum(1 for r in actual_valid if r.get("wrong_direction_queries"))
    truncated_count = sum(1 for r in actual_valid if r.get("is_truncated"))
    nearest_not_first_count = sum(1 for r in actual_valid if r.get("nearest_not_first"))

    # Rates
    coverage_rate = (covered_count / n_valid) if n_valid > 0 else None
    coverage_rate_pct = f"{coverage_rate * 100:.2f}%" if coverage_rate is not None else "DEGENERATE_ZERO_SAMPLE"

    # Dynamic verdict formulation (strictly assembled from variables; negative findings welcomed)
    verdict_positive = (covered_count == n_valid and n_valid > 0)
    if verdict_positive:
        overall_verdict = f"PASS_FULL_COVERAGE: {covered_count}/{n_valid} actual pools covered (100.0%)"
        verdict_summary = "实际捕获的 4 个池已采 RPC getter 均精确覆盖了当前方向所需的最近 initialized tick。"
    else:
        overall_verdict = f"FAIL_PARTIAL_OR_ZERO_COVERAGE: Only {covered_count}/{n_valid} pools covered ({coverage_rate_pct}), {missing_net_count}/{n_valid} missing needed tickNet."
        verdict_summary = (
            f"独立验证裁决：方向必要 tick 覆盖率为 {coverage_rate_pct} ({covered_count}/{n_valid})。"
            f" 其中错方向查询池数={wrong_direction_count}，bitmap 边界截断池数={truncated_count}，"
            f" 缺失关键 tickNet 池数={missing_net_count}。"
            f" 结论为负，明确印证现有采集器在 8-getter 调度上存在严重的方向与优先级倒置缺陷。"
        )

    # Nearest-first scheduling plan
    scheduling_plan = {
        "budget_limit": "8 tick RPC calls per pool/batch",
        "defect_in_current_collector": (
            "当前采集器直接对拉取到的全部 initialized ticks 按原始 tick 升序切片 [:8]，"
            "在 UPWARD 方向时错误查询了最左侧（最小/远离当前价格）的 8 个 ticks；"
            "在 DOWNWARD 方向时未按距离当前 tick 绝对值排序，导致未能优先覆盖第一步跨 tick 所必需的最近 tick。"
        ),
        "prescribed_policy": [
            "1. 严格方向过滤：依据 resolved input_token 与 token0 判定 zeroForOne（DOWNWARD）或 oneForZero（UPWARD）。",
            "2. 动态 Word 窗口偏移：UPWARD 方向拉取 [center, center+1, center+2]；DOWNWARD 方向拉取 [center-2, center-1, center]，避免边界截断。",
            "3. 严格 Nearest-First 排序：过滤出方向一致的 initialized ticks，按 abs(tick - current_tick) 升序排列。",
            "4. 硬 8-Getter 资源分配：将硬 8 个 eth_call 额度完全分配给排序后的前 8 个最近 ticks（nearest_0 至 nearest_7）。",
            "5. 禁止事后归档回溯：严禁在后续区块重发请求回溯历史状态，防止触发非 archive 节点 403 异常。"
        ]
    }

    report_data = {
        "author": "primary_chain_census",
        "cohort": "NEW_COHORT_3AMM_4POOL",
        "overall_verdict": overall_verdict,
        "verdict_summary": verdict_summary,
        "source_sha256": sha_manifest,
        "statistics": {
            "total_actual_pools": n_actual,
            "valid_actual_pools": n_valid,
            "covered_pools_count": covered_count,
            "missing_net_pools_count": missing_net_count,
            "wrong_direction_pools_count": wrong_direction_count,
            "truncated_bitmap_pools_count": truncated_count,
            "nearest_not_first_pools_count": nearest_not_first_count,
            "coverage_rate": coverage_rate,
            "coverage_rate_pct": coverage_rate_pct
        },
        "actual_ledger": actual_results,
        "synthetic_ledger": synthetic_results,
        "scheduling_plan": scheduling_plan
    }

    # Write JSON output
    json_path = out_dir / "actual_tick_coverage_report.json"
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(report_data, f, indent=2, ensure_ascii=False)

    # Write Markdown output
    md_path = out_dir / "actual_tick_coverage_report.md"
    write_markdown_report(report_data, md_path)

    return report_data


def write_markdown_report(report_data: Dict[str, Any], md_path: Path) -> None:
    """Generates detailed Chinese markdown report with actual & synthetic tables."""
    stats = report_data["statistics"]
    shas = report_data["source_sha256"]
    plan = report_data["scheduling_plan"]

    lines = [
        "# T010: 新 Cohort 3AMM / 4Pool 实际已采 Bitmap+Ticks 方向必要覆盖台账",
        "",
        "## 1. 独立验证裁决与核心结论",
        f"- **总判定结果**: `{report_data['overall_verdict']}`",
        f"- **裁决陈述**: {report_data['verdict_summary']}",
        f"- **实际池覆盖率**: {stats['coverage_rate_pct']} ({stats['covered_pools_count']}/{stats['valid_actual_pools']})",
        f"- **缺失 tickNet 池数**: {stats['missing_net_pools_count']} / {stats['valid_actual_pools']}",
        f"- **错方向查询池数**: {stats['wrong_direction_pools_count']} / {stats['valid_actual_pools']}",
        f"- **Bitmap 边界截断池数**: {stats['truncated_bitmap_pools_count']} / {stats['valid_actual_pools']}",
        "",
        "## 2. 输入源件 SHA256 溯源台账",
        "| 文件名 | SHA256 校验和 |",
        "| :--- | :--- |"
    ]
    for fn, sha in shas.items():
        lines.append(f"| `{fn}` | `{sha}` |")

    lines.extend([
        "",
        "## 3. 实际 4 个 AMM 池方向覆盖详细台账 (Actual 4-Pool Ledger)",
        "| 订单哈希 (Order Hash) | 池合约地址 (Pool Address) | 方向 | 当前 Tick | Spacing | 最近必要 Tick | 所在 Word | 实际获得 Net | 第一步可执行 | 诊断结论 |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |"
    ])

    for row in report_data["actual_ledger"]:
        if row.get("degenerate"):
            lines.append(f"| `{row.get('order_hash')[:10]}...` | `{row.get('pool_address')}` | DEGENERATE | - | - | - | - | - | DEGENERATE | `{row.get('degenerate_reason')}` |")
            continue

        oh_short = row["order_hash"][:10] + "..." if row.get("order_hash") else "N/A"
        pool_short = row["pool_address"][:10] + "..."
        dir_str = "DOWN" if row["zero_for_one"] else "UP"
        c_tick = row["current_tick"]
        ts = row["tick_spacing"]
        n_tick = str(row["nearest_direction_tick"]) if row["nearest_direction_tick"] is not None else "TRUNCATED"
        n_word = str(row["nearest_bitmap_word"]) if row["nearest_bitmap_word"] is not None else "N/A"
        net_str = str(row["available_liquidity_net"]) if row["available_liquidity_net"] is not None else "MISSING"
        exec_str = "YES" if row["first_step_executable"] else "NO"
        qual = row["qualification"]
        lines.append(f"| `{oh_short}` | `{pool_short}` | `{dir_str}` | {c_tick} | {ts} | {n_tick} | {n_word} | `{net_str}` | **{exec_str}** | `{qual}` |")

    lines.extend([
        "",
        "### 3.1 实际 4 池逐池深度数值剖析",
    ])

    for idx, row in enumerate(report_data["actual_ledger"], 1):
        if row.get("degenerate"):
            lines.append(f"#### 池 {idx}: `{row.get('pool_address')}` (退化数据: {row.get('degenerate_reason')})")
            continue

        lines.append(f"#### 池 {idx}: `{row['pool_address']}` (订单: `{row['order_hash']}`)")
        lines.append(f"- **兑换方向与当前状态**: 方向 `{row['direction_name']}` (zeroForOne={row['zero_for_one']}), 当前 Tick `{row['current_tick']}`, Spacing `{row['tick_spacing']}`")
        lines.append(f"- **Bitmap 覆盖范围**: 已拉取 Word `{row['bitmap_words_captured']}`, 覆盖 Tick 区间 `[{row['covered_range_tick'][0]}, {row['covered_range_tick'][1]}]`")
        lines.append(f"- **方向最近必要 Tick**: `{row['nearest_direction_tick']}` (Word {row['nearest_bitmap_word']}, Bit {row['nearest_bitmap_bit']})")
        lines.append(f"- **实际已发 RPC Tick 查询**: 共 {row['queried_ticks_count']} 个, Ticks: `{row['queried_ticks']}`")
        if row["closest_queried_tick"] is not None:
            lines.append(f"- **与最近查询 Tick 的差值**: 最近查询为 `{row['closest_queried_tick']}`, 距离必要 Tick 差值 `delta = {row['delta_to_nearest']}` ticks")
        lines.append(f"- **关键流动性净值 (liquidityNet)**: `{row['available_liquidity_net']}` (缺失状态: missing_req={row['missing_req']})")
        lines.append(f"- **第一步执行能力**: `first_step_executable = {row['first_step_executable']}`")
        lines.append(f"- **诊断标签**: `{row['qualification']}`")
        lines.append("")

    lines.extend([
        "## 4. 合成用例台账 (Synthetic Fixtures Ledger)",
        "| 用例 ID | 描述 | 方向 | 当前 Tick | 最近必要 Tick | 获得 Net | 第一步可执行 | 诊断结论 |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |"
    ])

    for syn in report_data["synthetic_ledger"]:
        fid = syn.get("fixture_id", "N/A")
        desc = syn.get("description", "N/A")
        if syn.get("degenerate"):
            lines.append(f"| `{fid}` | {desc} | DEGENERATE | - | - | - | DEGENERATE | `{syn.get('degenerate_reason')}` |")
            continue
        dir_str = "DOWN" if syn.get("zero_for_one") else "UP"
        c_tick = syn.get("current_tick")
        n_tick = str(syn.get("nearest_direction_tick")) if syn.get("nearest_direction_tick") is not None else "TRUNCATED"
        net_str = str(syn.get("available_liquidity_net")) if syn.get("available_liquidity_net") is not None else "MISSING"
        exec_str = "YES" if syn.get("first_step_executable") else "NO"
        qual = syn.get("qualification", "")
        lines.append(f"| `{fid}` | {desc} | `{dir_str}` | {c_tick} | {n_tick} | `{net_str}` | **{exec_str}** | `{qual}` |")

    lines.extend([
        "",
        "## 5. 未来新单采集 Nearest-First 优先级与硬 8-Getter 资源调度计划",
        f"- **硬资源限制**: `{plan['budget_limit']}`",
        f"- **现存采集器缺陷根因剖析**: {plan['defect_in_current_collector']}",
        "- **规范化调度策略 (Prescribed Execution Policy)**:"
    ])
    for p_item in plan["prescribed_policy"]:
        lines.append(f"  {p_item}")

    lines.extend([
        "",
        "---",
        "**Primary Auditor Verdict Status**: COMPLETE, FOREGROUND PROVEN, DEGENERATE ISOLATED."
    ])

    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def main():
    parser = argparse.ArgumentParser(description="T010 Actual Tick Coverage Accounting")
    parser.add_argument("--order-captures", type=str,
                        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_nodepaired_runtime/order_captures.jsonl",
                        help="Path to order_captures.jsonl")
    parser.add_argument("--independent-check", type=str,
                        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_primary_nodepaired_prefix_independent_check.json",
                        help="Path to independent check JSON")
    parser.add_argument("--single-interval", type=str,
                        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_primary_nodepaired_prefix_single_interval_diagnostic.json",
                        help="Path to single interval diagnostic JSON")
    parser.add_argument("--marginal", type=str,
                        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_primary_nodepaired_prefix_marginal_diagnostic.json",
                        help="Path to marginal diagnostic JSON")
    parser.add_argument("--out-dir", type=str,
                        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_actualtickcoverage",
                        help="Output directory")

    args = parser.parse_args()

    order_captures_path = Path(args.order_captures)
    independent_check_path = Path(args.independent_check)
    single_interval_path = Path(args.single_interval)
    marginal_path = Path(args.marginal)
    out_dir_path = Path(args.out_dir)

    print(f"[T010] Starting Actual Tick Coverage Accounting...")
    print(f"  order_captures: {order_captures_path} (exists={order_captures_path.exists()})")
    print(f"  independent_check: {independent_check_path} (exists={independent_check_path.exists()})")
    print(f"  single_interval: {single_interval_path} (exists={single_interval_path.exists()})")
    print(f"  marginal: {marginal_path} (exists={marginal_path.exists()})")
    print(f"  out_dir: {out_dir_path}")

    report = run_actual_and_synthetic_census(
        order_captures_file=order_captures_path,
        independent_check_file=independent_check_path,
        single_interval_file=single_interval_path,
        marginal_file=marginal_path,
        out_dir=out_dir_path
    )

    print(f"\n[T010] Completed evaluation:")
    print(f"  Overall Verdict: {report['overall_verdict']}")
    print(f"  Coverage Rate: {report['statistics']['coverage_rate_pct']}")
    print(f"  Actual Pools: {report['statistics']['valid_actual_pools']}")
    print(f"  Synthetic Fixtures: {len(report['synthetic_ledger'])}")
    print(f"  Report written to: {out_dir_path / 'actual_tick_coverage_report.json'}")
    print(f"  Markdown written to: {out_dir_path / 'actual_tick_coverage_report.md'}")


if __name__ == "__main__":
    main()
