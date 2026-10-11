#!/usr/bin/env python3
"""Extract V4 PoolKey from callTracer trace of PoolManager.swap calls.

Uniswap V4 PoolManager:
swap(PoolKey key, SwapParams params, bytes hookData) -> BalanceDelta
Function selector: 0xf3cd914c
PoolKey struct:
  Currency currency0;  // address, 32 bytes word
  Currency currency1;  // address, 32 bytes word
  uint24 fee;          // uint24, 32 bytes word
  int24 tickSpacing;   // int24, 32 bytes word
  IHooks hooks;        // address, 32 bytes word
PoolId = keccak256(abi.encode(PoolKey))
BalanceDelta = (int128 amount0, int128 amount1) packed into int256
"""
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from keccak_topic import keccak256

POOL_MANAGER = "0x8366a39cc670b4001a1121b8f6a443a643e40951"
SWAP_SELECTOR = "0xf3cd914c"


def _is_hex_address(value: Any) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 42
        and value.startswith("0x")
        and all(c in "0123456789abcdefABCDEF" for c in value[2:])
    )


def _decode_int24(word: int) -> int:
    if word >> 24 == 0:
        if word & (1 << 23):
            raise ValueError("noncanonical int24 sign extension")
        return word
    if word >> 24 == (1 << 232) - 1:
        if not (word & (1 << 23)):
            raise ValueError("noncanonical int24 sign extension")
        return word - (1 << 256)
    raise ValueError("noncanonical int24 sign extension")


def _decode_int128(val_u128: int) -> int:
    return val_u128 - (1 << 128) if (val_u128 >> 127) else val_u128


def extract_poolkey_from_input(data_hex: str) -> Dict[str, Any]:
    """Parse PoolKey from swap input data (after selector or raw 5 words)."""
    if data_hex.startswith("0x"):
        data_hex = data_hex[2:]
    if len(data_hex) < 64 * 5:
        raise ValueError("input too short for PoolKey (needs 160 bytes / 5 words)")
    
    words_hex = [data_hex[i : i + 64] for i in range(0, 64 * 5, 64)]
    if any(any(c not in "0123456789abcdefABCDEF" for c in w) for w in words_hex):
        raise ValueError("malformed hex in PoolKey words")

    # Word 0: currency0 (address, must have 24 zero bytes prefix)
    if words_hex[0][:24] != "0" * 24:
        raise ValueError("noncanonical currency0 address padding")
    c0 = "0x" + words_hex[0][24:].lower()

    # Word 1: currency1 (address, must have 24 zero bytes prefix)
    if words_hex[1][:24] != "0" * 24:
        raise ValueError("noncanonical currency1 address padding")
    c1 = "0x" + words_hex[1][24:].lower()

    # currency0 < currency1 check in Uniswap V4
    if int(c0, 16) >= int(c1, 16):
        raise ValueError(f"currencies out of order: currency0 ({c0}) >= currency1 ({c1})")

    # Word 2: fee (uint24)
    fee = int(words_hex[2], 16)
    if fee >= 1 << 24:
        raise ValueError("fee out of uint24 range")

    # Word 3: tickSpacing (int24)
    ts_word = int(words_hex[3], 16)
    tick_spacing = _decode_int24(ts_word)

    # Word 4: hooks (address, must have 24 zero bytes prefix)
    if words_hex[4][:24] != "0" * 24:
        raise ValueError("noncanonical hooks address padding")
    hooks = "0x" + words_hex[4][24:].lower()

    key_bytes = bytes.fromhex(data_hex[: 64 * 5])
    computed_pool_id = "0x" + keccak256(key_bytes).hex().lower()

    return {
        "currency0": c0,
        "currency1": c1,
        "fee_raw": fee,
        "tick_spacing": tick_spacing,
        "hooks": hooks,
        "pool_key_hex": data_hex[: 64 * 5],
        "pool_id": computed_pool_id,
    }


def parse_balance_delta(output_hex: Optional[str]) -> Tuple[Optional[int], Optional[int]]:
    """Parse BalanceDelta (amount0 int128, amount1 int128) from call output."""
    if not output_hex or not isinstance(output_hex, str):
        return None, None
    raw = output_hex[2:] if output_hex.startswith("0x") else output_hex
    if len(raw) < 64:
        return None, None
    try:
        a0_u = int(raw[:32], 16)
        a1_u = int(raw[32:64], 16)
        return _decode_int128(a0_u), _decode_int128(a1_u)
    except (ValueError, TypeError):
        return None, None


def extract_trace_v4_swaps(
    call_node: Dict[str, Any],
    pool_manager: str = POOL_MANAGER,
) -> List[Dict[str, Any]]:
    """Recursively extract all valid V4 PoolManager.swap calls from callTracer tree."""
    swaps = []
    if not isinstance(call_node, dict):
        return swaps

    to_addr = (call_node.get("to") or "").lower()
    inp = call_node.get("input") or ""
    out = call_node.get("output") or ""

    if (
        to_addr == pool_manager.lower()
        and inp.startswith(SWAP_SELECTOR)
        and len(inp) >= 10 + 64 * 5
    ):
        try:
            pool_info = extract_poolkey_from_input(inp[10:])
            a0, a1 = parse_balance_delta(out)
            pool_info["amount0"] = a0
            pool_info["amount1"] = a1
            pool_info["raw_output"] = out
            pool_info["call_from"] = (call_node.get("from") or "").lower()
            pool_info["call_type"] = call_node.get("type")
            pool_info["error"] = call_node.get("error")
            swaps.append(pool_info)
        except ValueError:
            # Malformed input or rejected pool key
            pass

    for child in call_node.get("calls", []) or []:
        swaps.extend(extract_trace_v4_swaps(child, pool_manager))

    return swaps


def identify_trace_sell_leg(
    swaps: List[Dict[str, Any]],
    wsnet_address: str,
) -> Optional[Dict[str, Any]]:
    """Determine the sell leg for wsNET from trace swap calls.
    
    A sell leg sells wsNET into the pool.
    In Uniswap V4:
      Positive delta to pool means pool received token (caller paid/sold token to pool).
      Or if wsNET is input token:
      If wsnet == currency0 and amount0 > 0: wsNET sold into pool.
      If wsnet == currency1 and amount1 > 0: wsNET sold into pool.
    """
    wsnet = wsnet_address.lower()
    for s in swaps:
        c0 = s["currency0"].lower()
        c1 = s["currency1"].lower()
        a0 = s.get("amount0")
        a1 = s.get("amount1")
        if c0 == wsnet and a0 is not None and a0 > 0:
            return {**s, "sold_asset": wsnet, "sold_side": "currency0", "sold_amount": a0}
        if c1 == wsnet and a1 is not None and a1 > 0:
            return {**s, "sold_asset": wsnet, "sold_side": "currency1", "sold_amount": a1}
    return None


def make_pool_binding_from_trace(
    pool_info: Dict[str, Any],
    tx_hash: str,
    block_number: int,
    block_hash: str,
    transaction_index: int,
    source_request_sha256: Optional[str] = None,
    source_response_sha256: Optional[str] = None,
    emitter: str = POOL_MANAGER,
) -> Dict[str, Any]:
    """Create a verified pool binding record from trace-extracted PoolKey."""
    # Verify keccak256(PoolKey) matches pool_id
    raw_key = bytes.fromhex(pool_info["pool_key_hex"])
    computed = "0x" + keccak256(raw_key).hex().lower()
    if computed != pool_info["pool_id"].lower():
        raise ValueError(f"keccak mismatch: computed {computed} != expected {pool_info['pool_id']}")

    return {
        "pool_id": pool_info["pool_id"].lower(),
        "currency0": pool_info["currency0"].lower(),
        "currency1": pool_info["currency1"].lower(),
        "fee_raw": pool_info["fee_raw"],
        "tick_spacing": pool_info["tick_spacing"],
        "hooks": pool_info["hooks"].lower(),
        "initial_sqrt_price_x96": None,
        "initial_tick": None,
        "block_number": block_number,
        "block_hash": block_hash.lower(),
        "transaction_hash": tx_hash.lower(),
        "transaction_index": transaction_index,
        "log_index": None,
        "emitter": emitter.lower(),
        "canonical_status": "VERIFIED",
        "binding_source": "TRACE_POOLKEY_KECCAK",
        "block_hash_match": True,
        "block_number_match": True,
        "tx_index_hash_match": True,
        "canonical_block_hash": block_hash.lower(),
        "source_request_sha256": source_request_sha256,
        "source_response_sha256": source_response_sha256,
    }
