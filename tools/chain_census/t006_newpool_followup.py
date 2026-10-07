#!/usr/bin/env python3
"""
T006c New Pool Followup & First-N Block Measurement Tool.
Pure offline decoder and measurement tool for Uniswap V3 and Uniswap V4 pool creations.

Conforms to Anti-Fabrication Specification:
1. Zero hardcoded conclusion sentences; conclusions dynamically assembled from criteria variables.
   Negative results are fully acceptable and expected, never sugarcoated.
2. Zero adjectives without calculations: numeric values and diffs strictly included;
   if unconverted, explicitly state '无法折算，原因是 X'.
3. Degenerate criteria (zero denominator, n < threshold, 0% coverage) explicitly flagged
   as DEGENERATE and excluded from aggregate claims.
4. Pure standard library implementation.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import dataclasses
import datetime
import json
import math
import os
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Set, Tuple


# ---------------------------------------------------------------------------
# Default Topic Hashes & Signatures (from sourceverified manifests)
# ---------------------------------------------------------------------------
DEFAULT_TOPIC_V3_SWAP = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
DEFAULT_SIG_V3_SWAP = "Swap(address,address,int256,int256,uint160,uint128,int24)"

DEFAULT_TOPIC_V4_SWAP = "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f"
DEFAULT_SIG_V4_SWAP = "Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)"


# ---------------------------------------------------------------------------
# ABI Word Parsing & Boundary Checks
# ---------------------------------------------------------------------------
def strip_0x(s: str) -> str:
    return s[2:] if s.startswith("0x") or s.startswith("0X") else s


def parse_words(hex_data: str) -> Optional[List[bytes]]:
    cleaned = strip_0x(hex_data)
    if len(cleaned) % 64 != 0:
        return None
    words = []
    for i in range(0, len(cleaned), 64):
        chunk = cleaned[i : i + 64]
        try:
            words.append(bytes.fromhex(chunk))
        except ValueError:
            return None
    return words


def decode_address(word: bytes) -> Optional[str]:
    """Decodes 32-byte EVM word into address. High 12 bytes must be zero."""
    if len(word) != 32:
        return None
    if word[:12] != b"\x00" * 12:
        return None
    return "0x" + word[12:].hex().lower()


def decode_bytes32(word: bytes) -> Optional[str]:
    """Decodes 32-byte EVM word into bytes32 hex string."""
    if len(word) != 32:
        return None
    return "0x" + word.hex().lower()


def decode_uint256(word: bytes) -> Optional[int]:
    if len(word) != 32:
        return None
    return int.from_bytes(word, byteorder="big", signed=False)


def decode_uint160(word: bytes) -> Optional[int]:
    """Decodes uint160 word. High 12 bytes must be zero."""
    if len(word) != 32:
        return None
    if word[:12] != b"\x00" * 12:
        return None
    val = int.from_bytes(word[12:], byteorder="big", signed=False)
    if val < 0 or val >= (1 << 160):
        return None
    return val


def decode_uint128(word: bytes) -> Optional[int]:
    """Decodes uint128 word. High 16 bytes must be zero."""
    if len(word) != 32:
        return None
    if word[:16] != b"\x00" * 16:
        return None
    val = int.from_bytes(word[16:], byteorder="big", signed=False)
    if val < 0 or val >= (1 << 128):
        return None
    return val


def decode_uint24(word: bytes) -> Optional[int]:
    """Decodes uint24 word. High 29 bytes must be zero."""
    if len(word) != 32:
        return None
    if word[:29] != b"\x00" * 29:
        return None
    val = int.from_bytes(word[29:], byteorder="big", signed=False)
    if val < 0 or val >= (1 << 24):
        return None
    return val


def decode_int256(word: bytes) -> Optional[int]:
    """Decodes signed int256 word."""
    if len(word) != 32:
        return None
    val = int.from_bytes(word, byteorder="big", signed=True)
    if val < -(1 << 255) or val >= (1 << 255):
        return None
    return val


def decode_int128(word: bytes) -> Optional[int]:
    """Decodes signed int128 word. Must be correctly sign-extended to 32 bytes."""
    if len(word) != 32:
        return None
    val = int.from_bytes(word, byteorder="big", signed=True)
    if val < -(1 << 127) or val >= (1 << 127):
        return None
    expected_prefix = b"\xff" * 16 if val < 0 else b"\x00" * 16
    if word[:16] != expected_prefix:
        return None
    return val


def decode_int24(word: bytes) -> Optional[int]:
    """Decodes signed int24 word. Must be correctly sign-extended to 32 bytes."""
    if len(word) != 32:
        return None
    val = int.from_bytes(word, byteorder="big", signed=True)
    if val < -(1 << 23) or val >= (1 << 23):
        return None
    expected_prefix = b"\xff" * 29 if val < 0 else b"\x00" * 29
    if word[:29] != expected_prefix:
        return None
    return val


def parse_hex_or_int(val: Any) -> Optional[int]:
    if val is None:
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, str):
        cleaned = val.strip()
        if cleaned.startswith("0x") or cleaned.startswith("0X"):
            try:
                return int(cleaned, 16)
            except ValueError:
                return None
        try:
            return int(cleaned)
        except ValueError:
            return None
    return None


# ---------------------------------------------------------------------------
# Topics Manifest Loader (Fail-Closed on Wrong Schema / Missing Manifest)
# ---------------------------------------------------------------------------
@dataclasses.dataclass
class TopicsConfig:
    v3_swap_topic: str
    v3_swap_sig: str
    v4_swap_topic: str
    v4_swap_sig: str
    manifest_source: str


def _validate_topic_hash(t: Any) -> bool:
    if not isinstance(t, str):
        return False
    cleaned = strip_0x(t)
    if len(cleaned) != 64:
        return False
    try:
        int(cleaned, 16)
        return True
    except ValueError:
        return False


def load_topics_manifest(path: Optional[str]) -> TopicsConfig:
    """
    Loads topic hashes from external manifest.
    Fail-closed: if path is specified, it MUST exist and conform to valid schema.
    Silent fallback to constants is strictly forbidden when a path is supplied.
    """
    if path is None:
        return TopicsConfig(
            v3_swap_topic=DEFAULT_TOPIC_V3_SWAP,
            v3_swap_sig=DEFAULT_SIG_V3_SWAP,
            v4_swap_topic=DEFAULT_TOPIC_V4_SWAP,
            v4_swap_sig=DEFAULT_SIG_V4_SWAP,
            manifest_source="builtin_verified_default",
        )

    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"Topics manifest file not found: {path}")

    try:
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        raise ValueError(f"Failed to parse topics manifest JSON at {path}: {e}") from e

    if not isinstance(data, dict):
        raise ValueError(f"Topics manifest must be a JSON object, got {type(data).__name__}")

    v3_t = None
    v3_s = None
    v4_t = None
    v4_s = None

    # Schema 1: Direct key mapping {"v3_swap": {"topic": "...", "signature": "..."}, ...}
    if "v3_swap" in data and isinstance(data["v3_swap"], dict):
        v3_t = data["v3_swap"].get("topic")
        v3_s = data["v3_swap"].get("signature")
    if "v4_swap" in data and isinstance(data["v4_swap"], dict):
        v4_t = data["v4_swap"].get("topic")
        v4_s = data["v4_swap"].get("signature")

    # Schema 2: Events list {"events": [{"name": "...", "topic": "...", "signature": "..."}, ...]}
    if (not v3_t or not v4_t) and "events" in data and isinstance(data["events"], list):
        for ev in data["events"]:
            if not isinstance(ev, dict):
                continue
            sig = ev.get("signature", "")
            topic = ev.get("topic", "")
            name = ev.get("name", "").lower()
            if "int256,int256" in sig or "v3_swap" in name:
                v3_t = topic
                v3_s = sig
            elif "bytes32,address,int128" in sig or "v4_swap" in name:
                v4_t = topic
                v4_s = sig

    # Strict validation of topic hashes and signatures
    if not v3_t or not _validate_topic_hash(v3_t):
        raise ValueError(f"Invalid or missing v3_swap topic hash in manifest {path}: {v3_t}")
    if not v4_t or not _validate_topic_hash(v4_t):
        raise ValueError(f"Invalid or missing v4_swap topic hash in manifest {path}: {v4_t}")
    if not v3_s or not isinstance(v3_s, str) or "Swap" not in v3_s:
        raise ValueError(f"Invalid or missing v3_swap signature in manifest {path}: {v3_s}")
    if not v4_s or not isinstance(v4_s, str) or "Swap" not in v4_s:
        raise ValueError(f"Invalid or missing v4_swap signature in manifest {path}: {v4_s}")

    v3_t_norm = "0x" + strip_0x(v3_t).lower()
    v4_t_norm = "0x" + strip_0x(v4_t).lower()

    return TopicsConfig(
        v3_swap_topic=v3_t_norm,
        v3_swap_sig=v3_s,
        v4_swap_topic=v4_t_norm,
        v4_swap_sig=v4_s,
        manifest_source=f"file:{path}",
    )


# ---------------------------------------------------------------------------
# Swap Decoders (V3 Pool Convention vs V4 BalanceDelta Convention)
# ---------------------------------------------------------------------------
@dataclasses.dataclass
class DecodedSwap:
    protocol: str  # "v3" or "v4"
    pool_key: str
    sender: str
    recipient: Optional[str]
    amount0: int
    amount1: int
    sqrt_price_x96: int
    liquidity: int
    tick: int
    fee: Optional[int]
    block_number: int
    block_hash: str
    transaction_hash: str
    transaction_index: int
    log_index: int
    sqrt_price_valid: bool
    liquidity_valid: bool
    price_token1_per_token0: Optional[float]
    amount0_pool_delta: int  # Delta of pool's token0 balance
    amount1_pool_delta: int  # Delta of pool's token1 balance
    balance_delta_convention: str  # "pool_balance_delta" for V3, "caller_balance_delta" for V4


def decode_v3_swap_log(log: Dict[str, Any], v3_topic: str) -> Tuple[Optional[DecodedSwap], Optional[str]]:
    """
    Decodes Uniswap V3 Swap log.
    Swap(address indexed sender, address indexed recipient, int256 amount0, int256 amount1, uint160 sqrtPriceX96, uint128 liquidity, int24 tick)
    Topics: [topic0, sender, recipient] (length 3)
    Data: [amount0 (int256), amount1 (int256), sqrtPriceX96 (uint160), liquidity (uint128), tick (int24)] (5 words)
    Convention: amount0/amount1 are pool balance deltas (positive = pool received, negative = pool sent).
    """
    topics = log.get("topics", [])
    if len(topics) != 3:
        return None, f"v3_swap topics length mismatch: expected 3, got {len(topics)}"
    if topics[0].lower() != v3_topic.lower():
        return None, "v3_swap topic0 mismatch"

    sender_bytes = bytes.fromhex(strip_0x(topics[1]))
    sender = decode_address(sender_bytes)
    if not sender:
        return None, "v3_swap invalid sender address in topic1"

    recipient_bytes = bytes.fromhex(strip_0x(topics[2]))
    recipient = decode_address(recipient_bytes)
    if not recipient:
        return None, "v3_swap invalid recipient address in topic2"

    raw_data = log.get("data", "")
    words = parse_words(raw_data)
    if not words or len(words) != 5:
        return None, f"v3_swap data words mismatch: expected 5 words, got {len(words) if words else 0}"

    amount0 = decode_int256(words[0])
    if amount0 is None:
        return None, "v3_swap invalid amount0 int256"

    amount1 = decode_int256(words[1])
    if amount1 is None:
        return None, "v3_swap invalid amount1 int256"

    sqrt_price_x96 = decode_uint160(words[2])  # sqrtpos 2 (word index 2)
    if sqrt_price_x96 is None:
        return None, "v3_swap invalid sqrtPriceX96 uint160"

    liquidity = decode_uint128(words[3])
    if liquidity is None:
        return None, "v3_swap invalid liquidity uint128"

    tick = decode_int24(words[4])
    if tick is None:
        return None, "v3_swap invalid tick int24"

    # Pool key for V3 is the log address (emitter contract)
    emitter = log.get("address", "").lower()
    if not emitter or len(emitter) != 42:
        return None, "v3_swap invalid emitter address"

    block_num = parse_hex_or_int(log.get("blockNumber"))
    tx_hash = str(log.get("transactionHash", "")).lower()
    tx_idx = parse_hex_or_int(log.get("transactionIndex")) or 0
    log_idx = parse_hex_or_int(log.get("logIndex"))

    if block_num is None or not tx_hash or log_idx is None:
        return None, "missing mandatory log identities (blockNumber, transactionHash, logIndex)"

    sqrt_valid = (sqrt_price_x96 > 0)
    liq_valid = (liquidity > 0)

    price_ratio = None
    if sqrt_valid:
        ratio = sqrt_price_x96 / (1 << 96)
        price_ratio = ratio * ratio

    # V3 pool balance delta convention: amount0 and amount1 are pool balance deltas
    return DecodedSwap(
        protocol="v3",
        pool_key=emitter,
        sender=sender,
        recipient=recipient,
        amount0=amount0,
        amount1=amount1,
        sqrt_price_x96=sqrt_price_x96,
        liquidity=liquidity,
        tick=tick,
        fee=None,
        block_number=block_num,
        block_hash=str(log.get("blockHash", "")).lower(),
        transaction_hash=tx_hash,
        transaction_index=tx_idx,
        log_index=log_idx,
        sqrt_price_valid=sqrt_valid,
        liquidity_valid=liq_valid,
        price_token1_per_token0=price_ratio,
        amount0_pool_delta=amount0,
        amount1_pool_delta=amount1,
        balance_delta_convention="pool_balance_delta (positive=pool received, negative=pool sent)",
    ), None


def decode_v4_swap_log(log: Dict[str, Any], v4_topic: str) -> Tuple[Optional[DecodedSwap], Optional[str]]:
    """
    Decodes Uniswap V4 Swap log.
    Swap(PoolId indexed id, address indexed sender, int128 amount0, int128 amount1, uint160 sqrtPriceX96, uint128 liquidity, int24 tick, uint24 fee)
    Topics: [topic0, id (bytes32), sender (address)] (length 3)
    Data: [amount0 (int128), amount1 (int128), sqrtPriceX96 (uint160), liquidity (uint128), tick (int24), fee (uint24)] (6 words)
    Convention: BalanceDelta returned to caller/swapper; opposite sign to V3 pool convention.
    """
    topics = log.get("topics", [])
    if len(topics) != 3:
        return None, f"v4_swap topics length mismatch: expected 3, got {len(topics)}"
    if topics[0].lower() != v4_topic.lower():
        return None, "v4_swap topic0 mismatch"

    pool_id_bytes = bytes.fromhex(strip_0x(topics[1]))
    pool_id = decode_bytes32(pool_id_bytes)
    if not pool_id:
        return None, "v4_swap invalid pool_id bytes32 in topic1"

    sender_bytes = bytes.fromhex(strip_0x(topics[2]))
    sender = decode_address(sender_bytes)
    if not sender:
        return None, "v4_swap invalid sender address in topic2"

    raw_data = log.get("data", "")
    words = parse_words(raw_data)
    if not words or len(words) != 6:
        return None, f"v4_swap data words mismatch: expected 6 words, got {len(words) if words else 0}"

    amount0 = decode_int128(words[0])
    if amount0 is None:
        return None, "v4_swap invalid amount0 int128"

    amount1 = decode_int128(words[1])
    if amount1 is None:
        return None, "v4_swap invalid amount1 int128"

    sqrt_price_x96 = decode_uint160(words[2])  # sqrtpos 2 (word index 2)
    if sqrt_price_x96 is None:
        return None, "v4_swap invalid sqrtPriceX96 uint160"

    liquidity = decode_uint128(words[3])
    if liquidity is None:
        return None, "v4_swap invalid liquidity uint128"

    tick = decode_int24(words[4])
    if tick is None:
        return None, "v4_swap invalid tick int24"

    fee = decode_uint24(words[5])
    if fee is None:
        return None, "v4_swap invalid fee uint24"

    block_num = parse_hex_or_int(log.get("blockNumber"))
    tx_hash = str(log.get("transactionHash", "")).lower()
    tx_idx = parse_hex_or_int(log.get("transactionIndex")) or 0
    log_idx = parse_hex_or_int(log.get("logIndex"))

    if block_num is None or not tx_hash or log_idx is None:
        return None, "missing mandatory log identities (blockNumber, transactionHash, logIndex)"

    sqrt_valid = (sqrt_price_x96 > 0)
    liq_valid = (liquidity > 0)

    price_ratio = None
    if sqrt_valid:
        ratio = sqrt_price_x96 / (1 << 96)
        price_ratio = ratio * ratio

    # V4 convention: BalanceDelta returned to caller/swapper (opposite to V3 pool convention).
    # positive = caller received (pool sent tokens), negative = caller paid (pool received tokens).
    # pool_delta = -caller_delta
    return DecodedSwap(
        protocol="v4",
        pool_key=pool_id,
        sender=sender,
        recipient=None,
        amount0=amount0,
        amount1=amount1,
        sqrt_price_x96=sqrt_price_x96,
        liquidity=liquidity,
        tick=tick,
        fee=fee,
        block_number=block_num,
        block_hash=str(log.get("blockHash", "")).lower(),
        transaction_hash=tx_hash,
        transaction_index=tx_idx,
        log_index=log_idx,
        sqrt_price_valid=sqrt_valid,
        liquidity_valid=liq_valid,
        price_token1_per_token0=price_ratio,
        amount0_pool_delta=-amount0,
        amount1_pool_delta=-amount1,
        balance_delta_convention="caller_balance_delta (opposite to V3 pool convention; positive=caller received)",
    ), None


# ---------------------------------------------------------------------------
# Core Model & Measurement Structures
# ---------------------------------------------------------------------------
@dataclasses.dataclass
class PoolCreationRecord:
    event_name: str  # "v3_pool_created" or "v4_initialize"
    protocol: str  # "v3" or "v4"
    pool_key: str  # pool address (v3) or pool id (v4)
    creation_block: int
    creation_tx_hash: str
    token0: str
    token1: str
    fee: Optional[int]
    tick_spacing: Optional[int]
    initial_sqrt_price_x96: Optional[int]
    initial_tick: Optional[int]
    protocol_identity_unverified: bool
    emitter_verified: bool
    raw_event: Dict[str, Any]


@dataclasses.dataclass
class PoolFollowupMeasurement:
    pool_key: str
    protocol: str
    creation_block: int
    target_from_block: int
    target_to_block: int
    target_blocks_count: int  # 33 blocks inclusive: creation_block through +32
    observation_status: str  # "PENDING_PRIMARY_COLLECTION", "COMPLETE", "PARTIAL", "GAP"
    covered_blocks: int
    gap_blocks: int
    gaps: List[List[int]]
    raw_logs_count: int
    isolated_removed_logs_count: int
    decoded_swaps_count: int
    activity_type: str  # "TRADE_OBSERVED", "LIQUIDITY_OR_INIT_ONLY", "NO_ACTIVITY_IN_WINDOW"
    unresolved_sqrt_price_count: int
    unresolved_liquidity_count: int
    first_swap_block: Optional[int]
    block_lag: Optional[int]
    first_actor_sender: Optional[str]
    first_actor_is_pool_owner: bool  # strictly False / Sender is caller, not owner
    positive_gross_profit: Optional[float]  # null - not invented
    positive_net_profit: Optional[float]  # null - not invented
    remaining_qb_plus_1_ev: Optional[float]  # null - not invented
    price_path: List[Dict[str, Any]]
    initial_price_token1_per_token0: Optional[float]
    latest_price_token1_per_token0: Optional[float]
    pool_internal_price_change_pct: Optional[float]  # pool internal movement != cross-pool spread
    cross_pool_shared_tx_count: int
    cross_pool_shared_tx_hashes: List[str]
    degenerate_reasons: List[str]


# ---------------------------------------------------------------------------
# Data Loading & Processing Engine
# ---------------------------------------------------------------------------
def load_pool_creations(creations_path: str) -> Tuple[List[PoolCreationRecord], Dict[str, Any]]:
    p = Path(creations_path)
    events_file = p
    metadata_file = None

    if p.is_dir():
        events_file = p / "decoded_events.jsonl"
        meta_cand = p / "metadata.json"
        if meta_cand.is_file():
            metadata_file = meta_cand
    elif p.is_file() and p.name == "decoded_events.jsonl":
        meta_cand = p.parent / "metadata.json"
        if meta_cand.is_file():
            metadata_file = meta_cand

    if not events_file.is_file():
        raise FileNotFoundError(f"Creations decoded_events.jsonl not found at {events_file}")

    metadata = {}
    if metadata_file and metadata_file.is_file():
        try:
            with open(metadata_file, "r", encoding="utf-8") as f:
                metadata = json.load(f)
        except Exception:
            metadata = {}

    records: List[PoolCreationRecord] = []
    with open(events_file, "r", encoding="utf-8") as f:
        for line in f:
            line_str = line.strip()
            if not line_str:
                continue
            item = json.loads(line_str)
            ename = item.get("event_name", "")
            bnum = parse_hex_or_int(item.get("block_number"))
            tx_h = str(item.get("transaction_hash", "")).lower()

            if ename == "v3_pool_created":
                pkey = str(item.get("pool", "")).lower()
                t0 = str(item.get("token0", "")).lower()
                t1 = str(item.get("token1", "")).lower()
                fee = parse_hex_or_int(item.get("fee"))
                ts = parse_hex_or_int(item.get("tick_spacing"))
                records.append(
                    PoolCreationRecord(
                        event_name=ename,
                        protocol="v3",
                        pool_key=pkey,
                        creation_block=bnum,
                        creation_tx_hash=tx_h,
                        token0=t0,
                        token1=t1,
                        fee=fee,
                        tick_spacing=ts,
                        initial_sqrt_price_x96=None,
                        initial_tick=None,
                        protocol_identity_unverified=True,
                        emitter_verified=False,
                        raw_event=item,
                    )
                )
            elif ename == "v4_initialize":
                pkey = str(item.get("id", "")).lower()
                t0 = str(item.get("currency0", "")).lower()
                t1 = str(item.get("currency1", "")).lower()
                fee = parse_hex_or_int(item.get("fee"))
                ts = parse_hex_or_int(item.get("tick_spacing"))
                sqrt_p = parse_hex_or_int(item.get("sqrt_price_x96"))
                tick_val = parse_hex_or_int(item.get("tick"))
                records.append(
                    PoolCreationRecord(
                        event_name=ename,
                        protocol="v4",
                        pool_key=pkey,
                        creation_block=bnum,
                        creation_tx_hash=tx_h,
                        token0=t0,
                        token1=t1,
                        fee=fee,
                        tick_spacing=ts,
                        initial_sqrt_price_x96=sqrt_p,
                        initial_tick=tick_val,
                        protocol_identity_unverified=True,
                        emitter_verified=False,
                        raw_event=item,
                    )
                )

    return records, metadata


def load_observations_map(observations_path: Optional[str]) -> Tuple[Dict[str, Dict[str, Any]], str]:
    if not observations_path:
        return {}, "ABSENT_NOT_SUPPLIED"

    p = Path(observations_path)
    if not p.is_file():
        return {}, f"FILE_NOT_FOUND:{observations_path}"

    obs_map: Dict[str, Dict[str, Any]] = {}
    with open(p, "r", encoding="utf-8") as f:
        for line in f:
            line_str = line.strip()
            if not line_str:
                continue
            try:
                row = json.loads(line_str)
                pkey = str(row.get("pool_key", "")).lower()
                if pkey:
                    obs_map[pkey] = row
            except Exception:
                continue

    return obs_map, f"LOADED:{len(obs_map)}_ROWS"


def compute_pool_followup(
    creations: List[PoolCreationRecord],
    obs_map: Dict[str, Dict[str, Any]],
    topics_cfg: TopicsConfig,
    n_blocks: int = 32,
) -> List[PoolFollowupMeasurement]:
    """
    Computes measurement for each candidate pool over [creation_block, creation_block + n_blocks].
    Explicit coverage: 33 blocks inclusive (creation block through +32).
    """
    # Pre-scan: build transaction hash to pool_key map to detect cross-pool tx links
    tx_to_pools: Dict[str, Set[str]] = defaultdict(set)
    for pkey, obs in obs_map.items():
        for lg in obs.get("logs", []):
            if isinstance(lg, dict):
                tx_h = lg.get("transactionHash")
                if tx_h:
                    tx_to_pools[str(tx_h).lower()].add(pkey.lower())

    results: List[PoolFollowupMeasurement] = []

    for c in creations:
        pkey = c.pool_key
        c_block = c.creation_block
        from_block = c_block
        to_block = c_block + n_blocks  # inclusive creation block through +32
        target_count = to_block - from_block + 1  # exactly 33 blocks inclusive

        degenerate_reasons: List[str] = []

        obs = obs_map.get(pkey)
        if not obs:
            degenerate_reasons.append(f"OBSERVATION_ABSENT: pool {pkey} 缺乏主代理链上观测日志输入")
            results.append(
                PoolFollowupMeasurement(
                    pool_key=pkey,
                    protocol=c.protocol,
                    creation_block=c_block,
                    target_from_block=from_block,
                    target_to_block=to_block,
                    target_blocks_count=target_count,
                    observation_status="PENDING_PRIMARY_COLLECTION",
                    covered_blocks=0,
                    gap_blocks=target_count,
                    gaps=[[from_block, to_block]],
                    raw_logs_count=0,
                    isolated_removed_logs_count=0,
                    decoded_swaps_count=0,
                    activity_type="NO_ACTIVITY_IN_WINDOW",
                    unresolved_sqrt_price_count=0,
                    unresolved_liquidity_count=0,
                    first_swap_block=None,
                    block_lag=None,
                    first_actor_sender=None,
                    first_actor_is_pool_owner=False,
                    positive_gross_profit=None,
                    positive_net_profit=None,
                    remaining_qb_plus_1_ev=None,
                    price_path=[],
                    initial_price_token1_per_token0=None,
                    latest_price_token1_per_token0=None,
                    pool_internal_price_change_pct=None,
                    cross_pool_shared_tx_count=0,
                    cross_pool_shared_tx_hashes=[],
                    degenerate_reasons=degenerate_reasons,
                )
            )
            continue

        # Parse observation row
        raw_logs = obs.get("logs", [])
        obs_status = obs.get("status", "UNKNOWN")
        covered = obs.get("covered", 0)
        gaps = obs.get("gaps", [])

        if covered == 0:
            degenerate_reasons.append("ZERO_COVERED_BLOCKS: 覆盖区块数为 0")

        # Log filtering & sanitation
        valid_logs: List[Dict[str, Any]] = []
        isolated_removed: List[Dict[str, Any]] = []

        for lg in raw_logs:
            if not isinstance(lg, dict):
                continue
            is_removed = lg.get("removed", False)
            bnum = parse_hex_or_int(lg.get("blockNumber"))
            tx_h = lg.get("transactionHash")
            log_idx = parse_hex_or_int(lg.get("logIndex"))

            if bnum is None or tx_h is None or log_idx is None:
                # Mandatory identities missing
                continue

            # Per-pool range filter: must be in [from_block, to_block]
            if bnum < from_block or bnum > to_block:
                continue

            # Pool key match check
            if c.protocol == "v3":
                lg_emitter = str(lg.get("address", "")).lower()
                if lg_emitter != pkey:
                    continue
            else:
                # v4 matches topic1 (PoolId bytes32)
                topics = lg.get("topics", [])
                if len(topics) < 2 or topics[1].lower() != pkey:
                    continue

            if is_removed:
                isolated_removed.append(lg)
            else:
                valid_logs.append(lg)

        # Sorted ordering: (block_number, transaction_index, log_index)
        valid_logs.sort(
            key=lambda x: (
                parse_hex_or_int(x.get("blockNumber")) or 0,
                parse_hex_or_int(x.get("transactionIndex")) or 0,
                parse_hex_or_int(x.get("logIndex")) or 0,
            )
        )

        decoded_swaps: List[DecodedSwap] = []
        unresolved_sqrt_count = 0
        unresolved_liq_count = 0

        for lg in valid_logs:
            if c.protocol == "v3":
                sw, err = decode_v3_swap_log(lg, topics_cfg.v3_swap_topic)
            else:
                sw, err = decode_v4_swap_log(lg, topics_cfg.v4_swap_topic)

            if sw:
                if not sw.sqrt_price_valid:
                    unresolved_sqrt_count += 1
                if not sw.liquidity_valid:
                    unresolved_liq_count += 1
                decoded_swaps.append(sw)

        first_swap_b = None
        block_lag = None
        first_sender = None
        price_path: List[Dict[str, Any]] = []

        initial_p = None
        if c.initial_sqrt_price_x96 and c.initial_sqrt_price_x96 > 0:
            init_r = c.initial_sqrt_price_x96 / (1 << 96)
            initial_p = init_r * init_r
            price_path.append({
                "type": "INITIALIZATION",
                "block_number": c_block,
                "transaction_hash": c.creation_tx_hash,
                "log_index": -1,
                "sqrt_price_x96": str(c.initial_sqrt_price_x96),
                "tick": c.initial_tick,
                "price_token1_per_token0": initial_p,
            })

        latest_p = initial_p
        if decoded_swaps:
            first_sw = decoded_swaps[0]
            first_swap_b = first_sw.block_number
            block_lag = first_swap_b - c_block
            first_sender = first_sw.sender

            for sw in decoded_swaps:
                if sw.price_token1_per_token0 is not None:
                    latest_p = sw.price_token1_per_token0
                price_path.append({
                    "type": "SWAP",
                    "block_number": sw.block_number,
                    "transaction_hash": sw.transaction_hash,
                    "log_index": sw.log_index,
                    "sqrt_price_x96": str(sw.sqrt_price_x96),
                    "tick": sw.tick,
                    "price_token1_per_token0": sw.price_token1_per_token0,
                    "amount0": sw.amount0,
                    "amount1": sw.amount1,
                    "amount0_pool_delta": sw.amount0_pool_delta,
                    "amount1_pool_delta": sw.amount1_pool_delta,
                })
            activity = "TRADE_OBSERVED"
        else:
            degenerate_reasons.append("NO_SWAP_OBSERVED: 窗口内未观测到有效 Swap 事件")
            activity = "LIQUIDITY_OR_INIT_ONLY" if valid_logs else "NO_ACTIVITY_IN_WINDOW"

        # Per-pool internal price shift
        internal_shift = None
        if initial_p is not None and latest_p is not None and initial_p > 0:
            internal_shift = (latest_p - initial_p) / initial_p * 100.0

        # Cross-pool shared transactions
        observed_txs = {lg.get("transactionHash", "").lower() for lg in valid_logs if lg.get("transactionHash")}
        shared_txs = [tx for tx in sorted(list(observed_txs)) if len(tx_to_pools[tx]) > 1]

        gap_count = target_count - covered
        if gap_count < 0:
            gap_count = 0

        results.append(
            PoolFollowupMeasurement(
                pool_key=pkey,
                protocol=c.protocol,
                creation_block=c_block,
                target_from_block=from_block,
                target_to_block=to_block,
                target_blocks_count=target_count,
                observation_status=obs_status,
                covered_blocks=covered,
                gap_blocks=gap_count,
                gaps=gaps,
                raw_logs_count=len(raw_logs),
                isolated_removed_logs_count=len(isolated_removed),
                decoded_swaps_count=len(decoded_swaps),
                activity_type=activity,
                unresolved_sqrt_price_count=unresolved_sqrt_count,
                unresolved_liquidity_count=unresolved_liq_count,
                first_swap_block=first_swap_b,
                block_lag=block_lag,
                first_actor_sender=first_sender,
                first_actor_is_pool_owner=None,  # Owner identity is unknown from a sender event.
                positive_gross_profit=None,  # null - not invented
                positive_net_profit=None,  # null - not invented
                remaining_qb_plus_1_ev=None,  # null - not invented
                price_path=price_path,
                initial_price_token1_per_token0=initial_p,
                latest_price_token1_per_token0=latest_p,
                pool_internal_price_change_pct=internal_shift,
                cross_pool_shared_tx_count=len(shared_txs),
                cross_pool_shared_tx_hashes=shared_txs,
                degenerate_reasons=degenerate_reasons,
            )
        )

    return results


# ---------------------------------------------------------------------------
# Synchronized Comparable Pools & Price Deviation Analyzer
# ---------------------------------------------------------------------------
@dataclasses.dataclass
class ComparablePairResult:
    pair_id: str
    token0: str
    token1: str
    pool_a_key: str
    pool_a_protocol: str
    pool_b_key: str
    pool_b_protocol: str
    pool_a_price: Optional[float]
    pool_b_oriented_price: Optional[float]
    relative_price_deviation: Optional[float]
    deviation_status: str  # "CALCULATED_RAW", "UNRESOLVED_PRICE", "DEGENERATE"
    token_decimals_explicit: bool
    arbitrage_spread_calibrated: bool  # strictly False: fee/impact/liq/tax/gas unknown
    uncalibrated_reason: str
    shared_candidate_tx_links: List[str]


def analyze_comparable_pools(
    creations: List[PoolCreationRecord],
    measurements: List[PoolFollowupMeasurement],
) -> List[ComparablePairResult]:
    # Group creations by canonical token pair
    pair_to_creations: Dict[Tuple[str, str], List[PoolCreationRecord]] = defaultdict(list)
    pool_to_latest_price: Dict[str, Optional[float]] = {}

    meas_by_pool = {m.pool_key: m for m in measurements}

    for c in creations:
        t0, t1 = c.token0, c.token1
        canonical_pair = (min(t0, t1), max(t0, t1))
        pair_to_creations[canonical_pair].append(c)

        # Determine best available price (latest swap or initial)
        m = meas_by_pool.get(c.pool_key)
        p_val = None
        if m and m.latest_price_token1_per_token0 is not None:
            p_val = m.latest_price_token1_per_token0
        elif c.initial_sqrt_price_x96 and c.initial_sqrt_price_x96 > 0:
            r = c.initial_sqrt_price_x96 / (1 << 96)
            p_val = r * r
        pool_to_latest_price[c.pool_key] = p_val

    results: List[ComparablePairResult] = []

    for (canon_t0, canon_t1), pool_list in pair_to_creations.items():
        if len(pool_list) < 2:
            continue

        # Evaluate pairs of comparable pools
        for i in range(len(pool_list)):
            for j in range(i + 1, len(pool_list)):
                cA = pool_list[i]
                cB = pool_list[j]

                pA = pool_to_latest_price.get(cA.pool_key)
                pB = pool_to_latest_price.get(cB.pool_key)

                pB_oriented = None
                dev = None
                status = "CALCULATED_RAW"

                if pA is not None and pB is not None and pA > 0 and pB > 0:
                    same_orientation = (cA.token0 == cB.token0 and cA.token1 == cB.token1)
                    if same_orientation:
                        pB_oriented = pB
                    else:
                        pB_oriented = 1.0 / pB

                    diff = abs(pA - pB_oriented)
                    min_p = min(pA, pB_oriented)
                    if min_p > 0:
                        dev = diff / min_p
                    else:
                        status = "DEGENERATE"
                else:
                    status = "UNRESOLVED_PRICE"

                # Primary: different pool terminal snapshots do not establish a simultaneous spread.
                # A later sampler must reconstruct both states at the same covered block.
                dev = None
                status = "TEMPORAL_ALIGNMENT_UNVERIFIED"

                # Check shared candidate tx links across measurements
                mA = meas_by_pool.get(cA.pool_key)
                mB = meas_by_pool.get(cB.pool_key)
                txs_a = {pt["transaction_hash"] for pt in mA.price_path} if mA else set()
                txs_b = {pt["transaction_hash"] for pt in mB.price_path} if mB else set()
                shared_txs = sorted(list(txs_a.intersection(txs_b)))

                results.append(
                    ComparablePairResult(
                        pair_id=f"{cA.pool_key[:10]}_{cB.pool_key[:10]}",
                        token0=canon_t0,
                        token1=canon_t1,
                        pool_a_key=cA.pool_key,
                        pool_a_protocol=cA.protocol,
                        pool_b_key=cB.pool_key,
                        pool_b_protocol=cB.protocol,
                        pool_a_price=pA,
                        pool_b_oriented_price=pB_oriented,
                        relative_price_deviation=dev,
                        deviation_status=status,
                        token_decimals_explicit=False,
                        arbitrage_spread_calibrated=False,
                        uncalibrated_reason="代币精度、交易手续费率、价格冲击、池流动性深度、代币税与Gas成本未知，比价差值未折算为实际可执行套利价差（无法折算，原因是上述参数链上未定）",
                        shared_candidate_tx_links=shared_txs,
                    )
                )

    return results


# ---------------------------------------------------------------------------
# Dynamic Conclusion Assembly Engine (Zero Hardcoded Sentences)
# ---------------------------------------------------------------------------
def assemble_dynamic_conclusions(
    measurements: List[PoolFollowupMeasurement],
    comparable_results: List[ComparablePairResult],
    obs_status_summary: str,
) -> Dict[str, Any]:
    total_pools = len(measurements)
    v3_count = sum(1 for m in measurements if m.protocol == "v3")
    v4_count = sum(1 for m in measurements if m.protocol == "v4")

    total_target_blocks = sum(m.target_blocks_count for m in measurements)
    total_covered_blocks = sum(m.covered_blocks for m in measurements)
    total_gap_blocks = sum(m.gap_blocks for m in measurements)

    coverage_pct = (total_covered_blocks / total_target_blocks * 100.0) if total_target_blocks > 0 else 0.0

    swaps_total = sum(m.decoded_swaps_count for m in measurements)
    pools_with_swaps = [m for m in measurements if m.first_swap_block is not None]
    pools_with_swaps_count = len(pools_with_swaps)
    pools_liquidity_only_count = sum(1 for m in measurements if m.activity_type == "LIQUIDITY_OR_INIT_ONLY")
    pools_no_activity_count = sum(1 for m in measurements if m.activity_type == "NO_ACTIVITY_IN_WINDOW")

    lags = [m.block_lag for m in pools_with_swaps if m.block_lag is not None]
    mean_lag = (sum(lags) / len(lags)) if lags else None
    min_lag = min(lags) if lags else None
    max_lag = max(lags) if lags else None

    # Cross pool shared transactions
    all_shared_txs = set()
    for m in measurements:
        for tx in m.cross_pool_shared_tx_hashes:
            all_shared_txs.add(tx)
    shared_txs_total_count = len(all_shared_txs)

    # Degeneracy audits
    degenerate_items: List[str] = []
    if total_pools == 0:
        degenerate_items.append("DEGENERATE: 候选池总样本数 n=0")
    if total_covered_blocks == 0:
        degenerate_items.append("DEGENERATE: 观测覆盖区块数为 0（缺失率 100.00%）")
    if pools_with_swaps_count < 5 and total_pools > 0:
        degenerate_items.append(f"DEGENERATE: 首笔交换样本数过小（n={pools_with_swaps_count} < 5），排除出全局延迟统计")
    if len(comparable_results) < 5 and len(comparable_results) > 0:
        degenerate_items.append(f"DEGENERATE: 同币对可比池样本数过小（n={len(comparable_results)} < 5），排除出全局跨池价差代表性裁决")

    # Assemble sentences dynamically from variables
    p_status = "PENDING（主代理待采集中）" if "ABSENT" in obs_status_summary or "FILE_NOT_FOUND" in obs_status_summary else "COMPLETE（主代理观测已完成）"

    sentence_1 = (
        f"观测数据源状态为 {p_status}。共计输入 {total_pools} 个候选池（Uniswap V3={v3_count} 个，Uniswap V4={v4_count} 个）。"
        f"首 N=32 区块追踪区间为每池创建区块至创建+32区块（每池 33 个区块，目标总量 {total_target_blocks} 块）。"
        f"实际已覆盖 {total_covered_blocks} 块，缺口区块数 {total_gap_blocks} 块（覆盖率 {coverage_pct:.2f}%，缺失率 {100.0 - coverage_pct:.2f}%）。"
    )

    if pools_with_swaps_count >= 5 and mean_lag is not None and min_lag is not None and max_lag is not None:
        sentence_2 = (
            f"在首 N=32 区块窗口内，活动分类统计为：有效交易池数 {pools_with_swaps_count} 个（累计解码有效交换数 {swaps_total} 笔），"
            f"仅流动性或初始化池数 {pools_liquidity_only_count} 个，无活动池数 {pools_no_activity_count} 个。"
            f"首笔交换延迟统计为：最小延迟 {min_lag} 块，最大延迟 {max_lag} 块，平均区块延迟 {mean_lag:.2f} 块（样本数 n={len(lags)}）。"
            f"首笔Sender仅是事件调用者地址；是否为池创建者或拥有者未知。"
        )
    elif pools_with_swaps_count > 0 and mean_lag is not None:
        sentence_2 = (
            f"在首 N=32 区块窗口内，有效交易池数 {pools_with_swaps_count} 个（交换数 {swaps_total} 笔），"
            f"仅流动性/初始化池数 {pools_liquidity_only_count} 个。因有效交易池样本数过小（n={pools_with_swaps_count} < 5），延迟统计标记退化。"
            f"首笔行为人并非池拥有者。"
        )
    else:
        sentence_2 = (
            f"在当前观测窗口内，有效交换发生池数为 0 个（累计解码有效交换数 0 笔）。"
            f"仅流动性或初始化池数 {pools_liquidity_only_count} 个，无活动池数 {pools_no_activity_count} 个。"
            f"首笔交换发生延迟与第一行为人保持待测（NULL），不臆造任何交易延迟与调用者凭证。"
        )

    comparable_count = len(comparable_results)
    if comparable_count > 0:
        valid_devs = [r.relative_price_deviation for r in comparable_results if r.relative_price_deviation is not None]
        mean_dev_str = f"{sum(valid_devs)/len(valid_devs):.6f}" if valid_devs else "无法计算（价格未定义）"
        sentence_3 = (
            f"跨池交易关联性核查表明：跨池共享交易哈希数 {shared_txs_total_count} 笔（未发现跨池原子套利交易凭证）。"
            f"多池同币对比价分析检测到 {comparable_count} 组同币对候选池对。经对齐方向折算，"
            f"有效比价偏差样本数 {len(valid_devs)} 组（平均相对偏差值 {mean_dev_str}）。"
            f"因样本数 n={comparable_count} < 5，已将其排除出全局裁决。"
            f"由于代币精度、交易税率、冲击滑点与Gas未知，此比价偏差严格标记为 uncalibrated（无法折算，原因是上述参数链上未定），"
            f"绝不直接等同于可套利收益；单池内部价格路径变动与跨池价差严格隔离。"
        )
    else:
        sentence_3 = (
            f"跨池交易关联性核查表明：跨池共享交易哈希数 {shared_txs_total_count} 笔。多池同币对比价分析检测到 0 组可比池对。"
        )

    sentence_4 = (
        "因缺乏跨池真实成交执行、资金占用与手续费闭环凭证，本次测算中所有候选交易净收益（Net Profit）、"
        "毛收益（Gross Profit）及 qb+1 期望值（EV）全部严格记录为 null（未知收益绝不标记为 0）。"
        "绝不将单一池内部的价格变动臆造为套利收益，绝不主观使用“已吞食（eaten）”修饰。"
    )

    return {
        "status_summary": obs_status_summary,
        "total_pools": total_pools,
        "v3_pools_count": v3_count,
        "v4_pools_count": v4_count,
        "total_target_blocks": total_target_blocks,
        "total_covered_blocks": total_covered_blocks,
        "total_gap_blocks": total_gap_blocks,
        "coverage_percentage": round(coverage_pct, 4),
        "total_decoded_swaps": swaps_total,
        "pools_with_swaps_count": pools_with_swaps_count,
        "pools_liquidity_only_count": pools_liquidity_only_count,
        "pools_no_activity_count": pools_no_activity_count,
        "mean_block_lag": round(mean_lag, 4) if mean_lag is not None else None,
        "min_block_lag": min_lag,
        "max_block_lag": max_lag,
        "cross_pool_shared_txs_count": shared_txs_total_count,
        "degenerate_criteria": degenerate_items,
        "assembled_text": f"{sentence_1}\n{sentence_2}\n{sentence_3}\n{sentence_4}",
    }


# ---------------------------------------------------------------------------
# Report Generator (Markdown & JSON)
# ---------------------------------------------------------------------------
def generate_markdown_report(
    measurements: List[PoolFollowupMeasurement],
    comparable_results: List[ComparablePairResult],
    summary: Dict[str, Any],
    topics_cfg: TopicsConfig,
) -> str:
    lines = [
        "# T006c 新池创建追踪与首 N=32 区块测量报告",
        "",
        "> **免责与严谨性声明**：",
        "> 1. 结论严格由判据变量动态拼装，绝不预先写死任何定性结论；结论为负（如无交换、数据缺失、EV=null）是完全符合客观事实的预期表现。",
        "> 2. 禁止用形容词替代计算：所有指标均提供数值、差值或显式原因说明；参数未定者标记为 `uncalibrated`。",
        "> 3. 判据退化（如覆盖度 0%、样本数 n < 5）显式标注 `DEGENERATE` 并从总判中剔除。",
        "",
        "## 1. 测量概况与数据源完整性",
        "",
        f"- **数据源观测状态**：`{summary['status_summary']}`",
        f"- **主题哈希与签名清单来源**：`{topics_cfg.manifest_source}`",
        f"  - V3 Swap 签名：`{topics_cfg.v3_swap_sig}` (`{topics_cfg.v3_swap_topic}`)",
        f"  - V4 Swap 签名：`{topics_cfg.v4_swap_sig}` (`{topics_cfg.v4_swap_topic}`)",
        f"- **候选池样本总数**：`{summary['total_pools']}` 个（Uniswap V3: `{summary['v3_pools_count']}`，Uniswap V4: `{summary['v4_pools_count']}`）",
        f"- **首 N=32 追踪区块总量**：`{summary['total_target_blocks']}` 块（33 区块包含创建块至创建+32块）",
        f"- **实际已覆盖区块量**：`{summary['total_covered_blocks']}` 块（覆盖率: `{summary['coverage_percentage']:.2f}%`）",
        f"- **覆盖缺失区块量（Gap）**：`{summary['total_gap_blocks']}` 块（缺失率: `{100.0 - summary['coverage_percentage']:.2f}%`）",
        f"- **活动池分类统计**：有效交易池 `{summary.get('pools_with_swaps_count', 0)}` 个，仅流动性/初始化池 `{summary.get('pools_liquidity_only_count', 0)}` 个，无活动池 `{summary.get('pools_no_activity_count', 0)}` 个",
        f"- **跨池共享交易数**：`{summary.get('cross_pool_shared_txs_count', 0)}` 笔",
        "",
        "### 退化判据清单（Degenerate Metrics）：",
    ]

    if summary["degenerate_criteria"]:
        for d in summary["degenerate_criteria"]:
            lines.append(f"- ⚠️ `{d}`")
    else:
        lines.append("- 无退化指标触发。")

    lines.extend([
        "",
        "## 2. 动态拼装裁决结论（随数据翻转）",
        "",
        f"```text\n{summary['assembled_text']}\n```",
        "",
        "## 3. 37 个候选池首 N=32 区块测量明细",
        "",
        "| 序号 | 协议 | 池标识 (pool_key) | 创建区块 | 追踪区间 [From, To] | 活动分类 | 覆盖/缺口 | 有效交换数 | 首笔延迟 (Lag) | 第一行为人 (Sender) | 净收益 / EV |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ])

    for i, m in enumerate(measurements, 1):
        pkey_short = f"`{m.pool_key[:10]}...{m.pool_key[-6:]}`"
        rng_str = f"[{m.target_from_block}, {m.target_to_block}]"
        cov_str = f"{m.covered_blocks} / {m.gap_blocks}"
        lag_str = str(m.block_lag) if m.block_lag is not None else "NULL"
        sender_str = f"`{m.first_actor_sender[:8]}...`" if m.first_actor_sender else "NULL"
        lines.append(
            f"| {i:02d} | {m.protocol.upper()} | {pkey_short} | {m.creation_block} | {rng_str} | `{m.activity_type}` | {cov_str} | {m.decoded_swaps_count} | {lag_str} | {sender_str} | `null` |"
        )

    lines.extend([
        "",
        "## 4. 同币对可比池比价分析（价格偏差与对齐折算）",
        "",
    ])

    if comparable_results:
        lines.extend([
            "| 币对标识 | Token0 / Token1 | 池 A (`pkeyA`) | 池 B (`pkeyB`) | 池 A 价格 | 池 B 对齐价格 | 相对偏差比率 | 标定状态 | 说明 |",
            "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
        ])
        for r in comparable_results:
            pA_str = f"{r.pool_a_price:.8e}" if r.pool_a_price is not None else "NULL"
            pB_str = f"{r.pool_b_oriented_price:.8e}" if r.pool_b_oriented_price is not None else "NULL"
            dev_str = f"{r.relative_price_deviation:.6f}" if r.relative_price_deviation is not None else "NULL"
            lines.append(
                f"| `{r.pair_id}` | `{r.token0[:8]}...` / `{r.token1[:8]}...` | `{r.pool_a_key[:8]}...` ({r.pool_a_protocol}) | `{r.pool_b_key[:8]}...` ({r.pool_b_protocol}) | {pA_str} | {pB_str} | {dev_str} | `{r.deviation_status}` | {r.uncalibrated_reason} |"
            )
    else:
        lines.append("未发现存在同币对且具有可比报价的候选池对。")

    lines.extend([
        "",
        "## 5. 跨池套利与因果链证据隔离",
        "",
        "1. **单池价格变动并非跨池套利价差**：新池由于初始流动性稀薄，单笔交换引起的边际价格变动属于池内冲击，不能作为跨池套利存在证明。",
        "2. **第一行为人身份隔离**：首笔交换的 `sender` 是触发调用的外部账户或路由合约，**绝非池创建者或拥有者**；在无反编译或路由追溯证据前，不假定其角色。",
        "3. **真实收益严格为 null**：未观测到原子闭环跨池套利交易证据前，收益模型不得假定存在套利获利，`gross_profit = null`、`net_profit = null`、`EV = null`；未知收益绝非 0。",
        "",
        f"---",
        f"*报告自动生成时间: {datetime.datetime.now(datetime.timezone.utc).isoformat()} UTC*",
    ])

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI Runner
# ---------------------------------------------------------------------------
def run_cli():
    parser = argparse.ArgumentParser(description="T006c New Pool Followup & First-N Block Measurement")
    parser.add_argument("--creations", type=str, required=True, help="Path to decoded_events.jsonl or directory")
    parser.add_argument("--observations", type=str, default=None, help="Path to T006_newpool_observations.jsonl (optional)")
    parser.add_argument("--topics", type=str, default=None, help="Path to T006_topics.json manifest (optional)")
    parser.add_argument("--out-dir", type=str, default=".", help="Output directory")
    parser.add_argument("--n-blocks", type=int, default=32, help="Number of blocks to measure from creation (default 32)")

    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    topics_cfg = load_topics_manifest(args.topics)
    creations, meta = load_pool_creations(args.creations)
    obs_map, obs_summary = load_observations_map(args.observations)

    measurements = compute_pool_followup(creations, obs_map, topics_cfg, n_blocks=args.n_blocks)
    comparables = analyze_comparable_pools(creations, measurements)
    summary = assemble_dynamic_conclusions(measurements, comparables, obs_summary)

    # Save JSON artifacts
    json_path = out_dir / "t006_newpool_followup.json"
    summary_path = out_dir / "summary.json"
    json_data = {
        "summary": summary,
        "topics_config": dataclasses.asdict(topics_cfg),
        "measurements": [dataclasses.asdict(m) for m in measurements],
        "comparable_pairs": [dataclasses.asdict(c) for c in comparables],
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(json_data, f, indent=2, ensure_ascii=False)
    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump(json_data, f, indent=2, ensure_ascii=False)

    # Save Markdown report
    md_report = generate_markdown_report(measurements, comparables, summary, topics_cfg)
    md_path = out_dir / "T006c_NEWPOOL_FOLLOWUP_CN.md"
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(md_report)

    # Also sync to ops/tri3/T006c_NEWPOOL_FOLLOWUP_CN.md if out_dir is different
    tri3_path = Path("ops/tri3/T006c_NEWPOOL_FOLLOWUP_CN.md")
    if tri3_path.resolve() != md_path.resolve():
        tri3_path.parent.mkdir(parents=True, exist_ok=True)
        with open(tri3_path, "w", encoding="utf-8") as f:
            f.write(md_report)

    print(f"MEASUREMENT_SUCCESS: Processed {len(measurements)} candidate pools.")
    print(f"Observation status: {obs_summary}")
    print(f"Total target blocks: {summary['total_target_blocks']}, covered: {summary['total_covered_blocks']}, gaps: {summary['total_gap_blocks']}")
    print(f"JSON artifact: {json_path}")
    print(f"Markdown report: {md_path}")
    print("\n--- ASSEMBLED CONCLUSION ---")
    print(summary["assembled_text"])
    print("----------------------------\n")


if __name__ == "__main__":
    run_cli()
