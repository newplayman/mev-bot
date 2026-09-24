#!/usr/bin/env python3
"""
BSC Event Topics and Log Parsers Unified Catalog (R14-BSCANA).
Defines standard DEX and lending event definitions for BSC MEV analysis.
Topics are dynamically computed at runtime via keccak-256 (no hardcoded topic strings).
Every entry specifies:
  - name
  - solidity signature
  - topic0 (dynamically calculated)
  - parser function
  - signature_source (file:line in repo or 'UNVERIFIED_NEEDS_LIVE_PROBE')
"""

import sys
from pathlib import Path
from typing import Dict, Any, List, Optional, Callable
from dataclasses import dataclass
from Crypto.Hash import keccak

ROOT = Path(__file__).resolve().parent.parent


def compute_keccak_topic(signature: str) -> str:
    """Computes keccak256 hash of event signature dynamically per Rule 17."""
    k = keccak.new(digest_bits=256)
    k.update(signature.strip().encode("utf-8"))
    return "0x" + k.hexdigest().lower()


def decode_int256(hex_chunk: str) -> int:
    """Decodes standard EVM 32-byte 2's complement signed integer."""
    if not hex_chunk:
        return 0
    val = int(hex_chunk, 16)
    if val >= (1 << 255):
        val -= (1 << 256)
    return val


def decode_uint(hex_chunk: str) -> int:
    """Decodes standard EVM unsigned integer."""
    if not hex_chunk:
        return 0
    return int(hex_chunk, 16)


def _clean_data_hex(data: Any) -> str:
    if not data or not isinstance(data, str):
        return ""
    return data[2:] if data.startswith("0x") else data


def _extract_address_from_topic(topic: Optional[str]) -> Optional[str]:
    if not topic or not isinstance(topic, str):
        return None
    raw = topic[2:] if topic.startswith("0x") else topic
    if len(raw) >= 40:
        return ("0x" + raw[-40:]).lower()
    return None


def _extract_common_meta(log: Dict[str, Any]) -> Dict[str, Any]:
    bn_raw = log.get("blockNumber")
    if isinstance(bn_raw, int):
        block_number = bn_raw
    elif isinstance(bn_raw, str):
        block_number = int(bn_raw, 16) if bn_raw.startswith("0x") else int(bn_raw)
    else:
        block_number = 0

    log_idx_raw = log.get("logIndex")
    if isinstance(log_idx_raw, int):
        log_index = log_idx_raw
    elif isinstance(log_idx_raw, str):
        log_index = int(log_idx_raw, 16) if log_idx_raw.startswith("0x") else int(log_idx_raw)
    else:
        log_index = 0

    tx_idx_raw = log.get("transactionIndex")
    if isinstance(tx_idx_raw, int):
        tx_index = tx_idx_raw
    elif isinstance(tx_idx_raw, str):
        tx_index = int(tx_idx_raw, 16) if tx_idx_raw.startswith("0x") else int(tx_idx_raw)
    else:
        tx_index = 0

    return {
        "pool": (log.get("address") or "").lower(),
        "tx_hash": (log.get("transactionHash") or "").lower(),
        "block_number": block_number,
        "block_hash": (log.get("blockHash") or "").lower(),
        "log_index": log_index,
        "tx_index": tx_index,
        "removed": bool(log.get("removed", False)),
    }


def parse_v2_swap_log(log: Dict[str, Any]) -> Dict[str, Any]:
    """
    Parses PancakeSwap / Uniswap V2 Swap event:
    Swap(address sender, uint256 amount0In, uint256 amount1In, uint256 amount0Out, uint256 amount1Out, address to)
    topics[0]: topic0
    topics[1]: sender (indexed address)
    topics[2]: to (indexed address)
    data: amount0In (32B), amount1In (32B), amount0Out (32B), amount1Out (32B)
    """
    meta = _extract_common_meta(log)
    topics = log.get("topics", [])
    sender = _extract_address_from_topic(topics[1]) if len(topics) > 1 else None
    to = _extract_address_from_topic(topics[2]) if len(topics) > 2 else None

    data = _clean_data_hex(log.get("data", ""))
    amount0_in = decode_uint(data[0:64]) if len(data) >= 64 else 0
    amount1_in = decode_uint(data[64:128]) if len(data) >= 128 else 0
    amount0_out = decode_uint(data[128:192]) if len(data) >= 192 else 0
    amount1_out = decode_uint(data[192:256]) if len(data) >= 256 else 0

    return {
        "version": "V2",
        "event_name": "PancakeV2_Swap",
        "pool": meta["pool"],
        "sender": sender,
        "to": to,
        "recipient": to,
        "amount0_in": amount0_in,
        "amount1_in": amount1_in,
        "amount0_out": amount0_out,
        "amount1_out": amount1_out,
        "log_index": meta["log_index"],
        "tx_index": meta["tx_index"],
        "tx_hash": meta["tx_hash"],
        "block_number": meta["block_number"],
        "block_hash": meta["block_hash"],
        "removed": meta["removed"],
    }


def parse_v2_sync_log(log: Dict[str, Any]) -> Dict[str, Any]:
    """
    Parses PancakeSwap / Uniswap V2 Sync event:
    Sync(uint112 reserve0, uint112 reserve1)
    topics[0]: topic0
    data: reserve0 (uint112, 32B), reserve1 (uint112, 32B)
    """
    meta = _extract_common_meta(log)
    data = _clean_data_hex(log.get("data", ""))
    reserve0 = decode_uint(data[0:64]) if len(data) >= 64 else 0
    reserve1 = decode_uint(data[64:128]) if len(data) >= 128 else 0

    return {
        "version": "V2",
        "event_name": "PancakeV2_Sync",
        "pool": meta["pool"],
        "reserve0": reserve0,
        "reserve1": reserve1,
        "log_index": meta["log_index"],
        "tx_index": meta["tx_index"],
        "tx_hash": meta["tx_hash"],
        "block_number": meta["block_number"],
        "block_hash": meta["block_hash"],
        "removed": meta["removed"],
    }


def parse_uniswap_v3_swap_log(log: Dict[str, Any]) -> Dict[str, Any]:
    """
    Parses Uniswap V3 Swap event:
    Swap(address sender, address recipient, int256 amount0, int256 amount1, uint160 sqrtPriceX96, uint128 liquidity, int24 tick)
    topics[0]: topic0
    topics[1]: sender (indexed address)
    topics[2]: recipient (indexed address)
    data: amount0 (int256, 32B), amount1 (int256, 32B), sqrtPriceX96 (uint160, 32B), liquidity (uint128, 32B), tick (int24, 32B)
    """
    meta = _extract_common_meta(log)
    topics = log.get("topics", [])
    sender = _extract_address_from_topic(topics[1]) if len(topics) > 1 else None
    recipient = _extract_address_from_topic(topics[2]) if len(topics) > 2 else None

    data = _clean_data_hex(log.get("data", ""))
    amount0 = decode_int256(data[0:64]) if len(data) >= 64 else 0
    amount1 = decode_int256(data[64:128]) if len(data) >= 128 else 0
    sqrt_price_x96 = decode_uint(data[128:192]) if len(data) >= 192 else 0
    liquidity = decode_uint(data[192:256]) if len(data) >= 256 else 0
    tick = decode_int256(data[256:320]) if len(data) >= 320 else 0

    return {
        "version": "UniswapV3",
        "event_name": "UniswapV3_Swap",
        "pool": meta["pool"],
        "sender": sender,
        "recipient": recipient,
        "to": recipient,
        "amount0": amount0,
        "amount1": amount1,
        "sqrtPriceX96": sqrt_price_x96,
        "liquidity": liquidity,
        "tick": tick,
        "log_index": meta["log_index"],
        "tx_index": meta["tx_index"],
        "tx_hash": meta["tx_hash"],
        "block_number": meta["block_number"],
        "block_hash": meta["block_hash"],
        "removed": meta["removed"],
    }


def parse_pancake_v3_swap_log(log: Dict[str, Any]) -> Dict[str, Any]:
    """
    Parses PancakeSwap V3 Swap event:
    Swap(address sender, address recipient, int256 amount0, int256 amount1, uint160 sqrtPriceX96, uint128 liquidity, int24 tick, uint128 protocolFeesToken0, uint128 protocolFeesToken1)
    topics[0]: topic0
    topics[1]: sender (indexed address)
    topics[2]: recipient (indexed address)
    data: amount0, amount1, sqrtPriceX96, liquidity, tick, protocolFeesToken0, protocolFeesToken1 (each 32B)
    """
    meta = _extract_common_meta(log)
    topics = log.get("topics", [])
    sender = _extract_address_from_topic(topics[1]) if len(topics) > 1 else None
    recipient = _extract_address_from_topic(topics[2]) if len(topics) > 2 else None

    data = _clean_data_hex(log.get("data", ""))
    amount0 = decode_int256(data[0:64]) if len(data) >= 64 else 0
    amount1 = decode_int256(data[64:128]) if len(data) >= 128 else 0
    sqrt_price_x96 = decode_uint(data[128:192]) if len(data) >= 192 else 0
    liquidity = decode_uint(data[192:256]) if len(data) >= 256 else 0
    tick = decode_int256(data[256:320]) if len(data) >= 320 else 0
    protocol_fee0 = decode_uint(data[320:384]) if len(data) >= 384 else 0
    protocol_fee1 = decode_uint(data[384:448]) if len(data) >= 448 else 0

    return {
        "version": "PancakeV3",
        "event_name": "PancakeV3_Swap",
        "pool": meta["pool"],
        "sender": sender,
        "recipient": recipient,
        "to": recipient,
        "amount0": amount0,
        "amount1": amount1,
        "sqrtPriceX96": sqrt_price_x96,
        "liquidity": liquidity,
        "tick": tick,
        "protocol_fees_token0": protocol_fee0,
        "protocol_fees_token1": protocol_fee1,
        "log_index": meta["log_index"],
        "tx_index": meta["tx_index"],
        "tx_hash": meta["tx_hash"],
        "block_number": meta["block_number"],
        "block_hash": meta["block_hash"],
        "removed": meta["removed"],
    }


def parse_v4_swap_log(log: Dict[str, Any]) -> Dict[str, Any]:
    """
    Parses Uniswap V4 / PancakeSwap V4 PoolManager Swap event:
    Swap(bytes32 id, address sender, int128 amount0, int128 amount1, uint160 sqrtPriceX96, uint128 liquidity, int24 tick, uint24 fee)
    topics[0]: topic0
    topics[1]: pool_id (indexed bytes32)
    topics[2]: sender (indexed address)
    data: amount0 (32B), amount1 (32B), sqrtPriceX96 (32B), liquidity (32B), tick (32B), fee (32B)
    """
    meta = _extract_common_meta(log)
    topics = log.get("topics", [])
    pool_id = topics[1].lower() if len(topics) > 1 else None
    sender = _extract_address_from_topic(topics[2]) if len(topics) > 2 else None

    data = _clean_data_hex(log.get("data", ""))
    amount0 = decode_int256(data[0:64]) if len(data) >= 64 else 0
    amount1 = decode_int256(data[64:128]) if len(data) >= 128 else 0
    sqrt_price_x96 = decode_uint(data[128:192]) if len(data) >= 192 else 0
    liquidity = decode_uint(data[192:256]) if len(data) >= 256 else 0
    tick = decode_int256(data[256:320]) if len(data) >= 320 else 0
    fee = decode_uint(data[320:384]) if len(data) >= 384 else 0

    return {
        "version": "V4",
        "event_name": "PancakeV4_Swap",
        "pool": meta["pool"],
        "pool_id": pool_id,
        "sender": sender,
        "to": sender,
        "amount0": amount0,
        "amount1": amount1,
        "sqrtPriceX96": sqrt_price_x96,
        "liquidity": liquidity,
        "tick": tick,
        "fee": fee,
        "log_index": meta["log_index"],
        "tx_index": meta["tx_index"],
        "tx_hash": meta["tx_hash"],
        "block_number": meta["block_number"],
        "block_hash": meta["block_hash"],
        "removed": meta["removed"],
    }


def parse_infinity_cl_swap_log(log: Dict[str, Any]) -> Dict[str, Any]:
    """
    Parses PancakeSwap Infinity CL Pool Swap event (candidate signature):
    Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24,uint16)
    topics[0]: topic0
    topics[1]: pool_id (indexed bytes32)
    topics[2]: sender (indexed address)
    data: amount0, amount1, sqrtPriceX96, liquidity, tick, fee, protocolFee
    """
    meta = _extract_common_meta(log)
    topics = log.get("topics", [])
    pool_id = topics[1].lower() if len(topics) > 1 else None
    sender = _extract_address_from_topic(topics[2]) if len(topics) > 2 else None

    data = _clean_data_hex(log.get("data", ""))
    amount0 = decode_int256(data[0:64]) if len(data) >= 64 else 0
    amount1 = decode_int256(data[64:128]) if len(data) >= 128 else 0
    sqrt_price_x96 = decode_uint(data[128:192]) if len(data) >= 192 else 0
    liquidity = decode_uint(data[192:256]) if len(data) >= 256 else 0
    tick = decode_int256(data[256:320]) if len(data) >= 320 else 0
    fee = decode_uint(data[320:384]) if len(data) >= 384 else 0
    protocol_fee = decode_uint(data[384:448]) if len(data) >= 448 else 0

    return {
        "version": "Infinity_CL",
        "event_name": "PancakeInfinity_CL_Swap",
        "pool": meta["pool"],
        "pool_id": pool_id,
        "sender": sender,
        "to": sender,
        "amount0": amount0,
        "amount1": amount1,
        "sqrtPriceX96": sqrt_price_x96,
        "liquidity": liquidity,
        "tick": tick,
        "fee": fee,
        "protocol_fee": protocol_fee,
        "log_index": meta["log_index"],
        "tx_index": meta["tx_index"],
        "tx_hash": meta["tx_hash"],
        "block_number": meta["block_number"],
        "block_hash": meta["block_hash"],
        "removed": meta["removed"],
    }


def parse_venus_liquidate_log(log: Dict[str, Any]) -> Dict[str, Any]:
    """
    Parses Venus Protocol LiquidateBorrow event:
    LiquidateBorrow(address liquidator, address borrower, uint256 repayAmount, address cTokenCollateral, uint256 seizeTokens)
    topics[0]: topic0
    topics[1]: liquidator (indexed address)
    topics[2]: borrower (indexed address)
    data: repayAmount (uint256, 32B), cTokenCollateral (address, 32B), seizeTokens (uint256, 32B)
    """
    meta = _extract_common_meta(log)
    topics = log.get("topics", [])
    liquidator = _extract_address_from_topic(topics[1]) if len(topics) > 1 else None
    borrower = _extract_address_from_topic(topics[2]) if len(topics) > 2 else None

    data = _clean_data_hex(log.get("data", ""))
    repay_amount = decode_uint(data[0:64]) if len(data) >= 64 else 0
    ctoken_collateral = ("0x" + data[64:128][-40:]).lower() if len(data) >= 128 else None
    seize_tokens = decode_uint(data[128:192]) if len(data) >= 192 else 0

    return {
        "version": "Venus",
        "event_name": "Venus_LiquidateBorrow",
        "contract": meta["pool"],
        "pool": meta["pool"],
        "liquidator": liquidator,
        "borrower": borrower,
        "repay_amount": repay_amount,
        "ctoken_collateral": ctoken_collateral,
        "seize_tokens": seize_tokens,
        "log_index": meta["log_index"],
        "tx_index": meta["tx_index"],
        "tx_hash": meta["tx_hash"],
        "block_number": meta["block_number"],
        "block_hash": meta["block_hash"],
        "removed": meta["removed"],
    }


@dataclass(frozen=True)
class EventTopicEntry:
    name: str
    signature: str
    topic0: str
    parser: Callable[[Dict[str, Any]], Dict[str, Any]]
    signature_source: str


def build_event_table() -> List[EventTopicEntry]:
    """Dynamically builds event catalog with keccak-256 topic0 calculation."""
    specs = [
        (
            "PancakeV2_Swap",
            "Swap(address,uint256,uint256,uint256,uint256,address)",
            parse_v2_swap_log,
            "tools/census_incumbents.py:44",
        ),
        (
            "PancakeV2_Sync",
            "Sync(uint112,uint112)",
            parse_v2_sync_log,
            "live_probe_2026-09-24: ws/http counts: ws 1377 logs in 40s",
        ),
        (
            "UniswapV3_Swap",
            "Swap(address,address,int256,int256,uint160,uint128,int24)",
            parse_uniswap_v3_swap_log,
            "tools/census_incumbents.py:45",
        ),
        (
            "PancakeV3_Swap",
            "Swap(address,address,int256,int256,uint160,uint128,int24,uint128,uint128)",
            parse_pancake_v3_swap_log,
            "live_probe_2026-09-24: ws/http counts: http getLogs block 0x75fdcaf, 19 logs",
        ),
        (
            "PancakeV4_Swap",
            "Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)",
            parse_v4_swap_log,
            "tools/census_incumbents.py:46",
        ),
        (
            "PancakeInfinity_CL_Swap",
            "Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24,uint16)",
            parse_infinity_cl_swap_log,
            "live_probe_2026-09-24: http getLogs block 0x75fdcaf, 4 logs",
        ),
        (
            "Venus_LiquidateBorrow",
            "LiquidateBorrow(address,address,uint256,address,uint256)",
            parse_venus_liquidate_log,
            "tools/census_incumbents.py:47",
        ),
    ]

    table: List[EventTopicEntry] = []
    for name, sig, parser_fn, source in specs:
        t0 = compute_keccak_topic(sig)
        table.append(
            EventTopicEntry(
                name=name,
                signature=sig,
                topic0=t0,
                parser=parser_fn,
                signature_source=source,
            )
        )
    return table


EVENT_TABLE: List[EventTopicEntry] = build_event_table()
EVENT_BY_TOPIC: Dict[str, EventTopicEntry] = {e.topic0.lower(): e for e in EVENT_TABLE}
EVENT_BY_NAME: Dict[str, EventTopicEntry] = {e.name: e for e in EVENT_TABLE}


def get_event_topic(name: str) -> str:
    """Returns dynamic topic0 hex string for event name."""
    if name not in EVENT_BY_NAME:
        raise KeyError(f"Unknown event name: {name}")
    return EVENT_BY_NAME[name].topic0


def parse_event_log(log: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Dispatches log to matching event parser based on topic0."""
    topics = log.get("topics", [])
    if not topics or not isinstance(topics, list):
        return None
    t0 = str(topics[0]).lower()
    entry = EVENT_BY_TOPIC.get(t0)
    if entry:
        return entry.parser(log)
    return None
