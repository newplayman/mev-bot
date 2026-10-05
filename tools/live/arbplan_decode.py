"""R20-LIVE-SIGN: minimal, dependency-free executeArb calldata decoder for the restricted signer.

This is a verbatim copy of tools.live.verify_arbplan_calldata.decode_execute_arb_calldata, moved here so that
importing the signer does NOT drag in tools.shadow.pipeline (verify_arbplan_calldata imports shadow runners).
tools/live/test_executor_signer.py cross-checks this decoder against the original on a corpus, and asserts that
importing tools.live.executor_signer leaves tools.shadow.pipeline out of sys.modules.
"""
from __future__ import annotations

from typing import Any, Dict, Tuple

PLAN_FIELD_ORDER: Tuple[str, ...] = (
    "legA", "legB", "tokenQuote", "tokenBase", "direction", "amountIn", "minProfit", "deadline", "maxBlockNumber",
)
NUM_ARBPLAN_MEMBERS = len(PLAN_FIELD_ORDER)


def decode_execute_arb_calldata(calldata_hex: str) -> Dict[str, Any]:
    """From-scratch ABI decoder for executeArb((bytes,bytes,address,address,uint8,uint256,uint256,uint256,uint256))
    calldata. Raises ValueError on any structurally invalid input."""
    if not isinstance(calldata_hex, str) or not calldata_hex.startswith("0x"):
        raise ValueError(f"calldata must be a 0x-prefixed hex string, got {calldata_hex!r}")
    try:
        data = bytes.fromhex(calldata_hex[2:])
    except ValueError as exc:
        raise ValueError(f"calldata is not valid hex: {exc}") from exc

    if len(data) < 4:
        raise ValueError(f"calldata too short ({len(data)} bytes) for a 4-byte selector")
    selector = "0x" + data[:4].hex()
    body = data[4:]

    if len(body) < 32:
        raise ValueError("calldata missing the top-level tuple offset word")
    tuple_start = int.from_bytes(body[0:32], "big")
    head_size = NUM_ARBPLAN_MEMBERS * 32
    if len(body) < tuple_start + head_size:
        raise ValueError(
            f"calldata truncated: ArbPlan tuple head (needs {head_size} bytes at body offset "
            f"{tuple_start}) extends past calldata length {len(body)}"
        )
    head = body[tuple_start : tuple_start + head_size]

    def word(i: int) -> bytes:
        return head[i * 32 : (i + 1) * 32]

    def addr_from_word(w: bytes) -> str:
        return "0x" + w[12:].hex()

    offset_leg_a = int.from_bytes(word(0), "big")
    offset_leg_b = int.from_bytes(word(1), "big")
    token_quote = addr_from_word(word(2))
    token_base = addr_from_word(word(3))
    direction = int.from_bytes(word(4), "big")
    amount_in = int.from_bytes(word(5), "big")
    min_profit = int.from_bytes(word(6), "big")
    deadline = int.from_bytes(word(7), "big")
    max_block_number = int.from_bytes(word(8), "big")

    def decode_dynamic_bytes(rel_offset: int) -> bytes:
        abs_off = tuple_start + rel_offset
        if abs_off < 0 or len(body) < abs_off + 32:
            raise ValueError(f"dynamic bytes length word out of range at body offset {abs_off}")
        length = int.from_bytes(body[abs_off : abs_off + 32], "big")
        start = abs_off + 32
        if len(body) < start + length:
            raise ValueError(
                f"dynamic bytes payload (length {length} at body offset {start}) exceeds "
                f"calldata length {len(body)}"
            )
        return body[start : start + length]

    leg_a_bytes = decode_dynamic_bytes(offset_leg_a)
    leg_b_bytes = decode_dynamic_bytes(offset_leg_b)

    return {
        "selector": selector,
        "legA": "0x" + leg_a_bytes.hex(),
        "legB": "0x" + leg_b_bytes.hex(),
        "tokenQuote": token_quote,
        "tokenBase": token_base,
        "direction": direction,
        "amountIn": amount_in,
        "minProfit": min_profit,
        "deadline": deadline,
        "maxBlockNumber": max_block_number,
    }


EXECUTE_ARB_GUARDED_SELECTOR_LITERAL = "0x38c73b70"
POOL_GUARD_SIZE = 6 * 32  # 192 bytes


def decode_execute_arb_guarded_calldata(calldata_hex: str) -> Dict[str, Any]:
    """From-scratch ABI decoder for executeArbGuarded((bytes,bytes,address,address,uint8,uint256,uint256,uint256,uint256),(uint8,address,bytes32,uint256,uint256,uint8)[])
    calldata. Raises ValueError on any structurally invalid input."""
    if not isinstance(calldata_hex, str) or not calldata_hex.startswith("0x"):
        raise ValueError(f"calldata must be a 0x-prefixed hex string, got {calldata_hex!r}")
    try:
        data = bytes.fromhex(calldata_hex[2:])
    except ValueError as exc:
        raise ValueError(f"calldata is not valid hex: {exc}") from exc

    if len(data) < 4:
        raise ValueError(f"calldata too short ({len(data)} bytes) for a 4-byte selector")
    selector = "0x" + data[:4].hex().lower()
    if selector != EXECUTE_ARB_GUARDED_SELECTOR_LITERAL.lower():
        raise ValueError(f"expected selector {EXECUTE_ARB_GUARDED_SELECTOR_LITERAL}, got {selector}")
    body = data[4:]

    # Top-level: 2 tuple head words (offset to ArbPlan, offset to PoolGuard[])
    if len(body) < 64:
        raise ValueError("calldata too short for executeArbGuarded top-level tuple offsets")

    plan_offset = int.from_bytes(body[0:32], "big")
    guards_offset = int.from_bytes(body[32:64], "big")

    head_size = NUM_ARBPLAN_MEMBERS * 32  # 288
    if len(body) < plan_offset + head_size:
        raise ValueError(
            f"calldata truncated: ArbPlan tuple head (needs {head_size} bytes at body offset {plan_offset}) extends past calldata length {len(body)}"
        )

    def addr_from_word(w: bytes) -> str:
        return "0x" + w[12:].hex().lower()

    plan_head = body[plan_offset : plan_offset + head_size]

    def plan_word(i: int) -> bytes:
        return plan_head[i * 32 : (i + 1) * 32]

    offset_leg_a = int.from_bytes(plan_word(0), "big")
    offset_leg_b = int.from_bytes(plan_word(1), "big")
    token_quote = addr_from_word(plan_word(2))
    token_base = addr_from_word(plan_word(3))
    direction = int.from_bytes(plan_word(4), "big")
    amount_in = int.from_bytes(plan_word(5), "big")
    min_profit = int.from_bytes(plan_word(6), "big")
    deadline = int.from_bytes(plan_word(7), "big")
    max_block_number = int.from_bytes(plan_word(8), "big")

    def decode_dynamic_bytes(rel_offset: int) -> bytes:
        abs_off = plan_offset + rel_offset
        if abs_off < 0 or len(body) < abs_off + 32:
            raise ValueError(f"dynamic bytes length word out of range at body offset {abs_off}")
        length = int.from_bytes(body[abs_off : abs_off + 32], "big")
        start = abs_off + 32
        if len(body) < start + length:
            raise ValueError(
                f"dynamic bytes payload (length {length} at body offset {start}) exceeds calldata length {len(body)}"
            )
        return body[start : start + length]

    leg_a_bytes = decode_dynamic_bytes(offset_leg_a)
    leg_b_bytes = decode_dynamic_bytes(offset_leg_b)

    # Decode guards array at guards_offset
    if len(body) < guards_offset + 32:
        raise ValueError(f"calldata truncated: guards array length word at offset {guards_offset} exceeds calldata length {len(body)}")
    guard_count = int.from_bytes(body[guards_offset : guards_offset + 32], "big")
    guards_payload_start = guards_offset + 32
    expected_end = guards_payload_start + guard_count * POOL_GUARD_SIZE
    if len(body) != expected_end:
        raise ValueError(
            f"calldata has trailing bytes: length {len(body)} != expected {expected_end}"
        )

    guards: List[Dict[str, Any]] = []
    for i in range(guard_count):
        g_off = guards_payload_start + i * POOL_GUARD_SIZE
        g_data = body[g_off : g_off + POOL_GUARD_SIZE]
        kind = int.from_bytes(g_data[0:32], "big")
        target = addr_from_word(g_data[32:64])
        pool_id = "0x" + g_data[64:96].hex().lower()
        lo = int.from_bytes(g_data[96:128], "big")
        hi = int.from_bytes(g_data[128:160], "big")
        which = int.from_bytes(g_data[160:192], "big")
        guards.append({
            "kind": kind,
            "target": target,
            "poolId": pool_id,
            "lo": lo,
            "hi": hi,
            "which": which,
        })

    return {
        "selector": selector,
        "legA": "0x" + leg_a_bytes.hex(),
        "legB": "0x" + leg_b_bytes.hex(),
        "tokenQuote": token_quote,
        "tokenBase": token_base,
        "direction": direction,
        "amountIn": amount_in,
        "minProfit": min_profit,
        "deadline": deadline,
        "maxBlockNumber": max_block_number,
        "guards": guards,
    }

