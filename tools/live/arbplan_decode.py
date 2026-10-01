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
