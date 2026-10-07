#!/usr/bin/env python3
"""
T005i Event Probe & Offline Decoder.
Bounded eth_getLogs probe & offline JSONL event decoder for:
- Morpho Blue Liquidate
- Uniswap V3 PoolCreated
- Uniswap V4 Initialize

Conforms to Anti-Fabrication Specification:
1. Zero hardcoded conclusions; conclusions dynamically assembled from criteria variables.
   Negative results are fully acceptable and never sugarcoated.
2. Zero adjectives without calculations: numeric values and diffs strictly included.
3. Degenerate criteria (zero denominator, missing blocks, gaps, zero duration) explicitly
   flagged as DEGENERATE and excluded from summary claims.
4. Pure standard library implementation.
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime
import json
import math
import os
from pathlib import Path
import sys
import time
from typing import Any, Dict, List, Optional, Set, Tuple
import urllib.error
import urllib.parse
import urllib.request


# ---------------------------------------------------------------------------
# Constant Topic Hashes & Signatures (from sourceverified manifest)
# ---------------------------------------------------------------------------
TOPIC_MORPHO_LIQUIDATE = "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41"
SIG_MORPHO_LIQUIDATE = "Liquidate(bytes32,address,address,uint256,uint256,uint256,uint256,uint256)"
SOURCE_MORPHO_LIQUIDATE = "https://raw.githubusercontent.com/morpho-org/morpho-blue/main/src/libraries/EventsLib.sol"

TOPIC_V3_POOL_CREATED = "0x783cca1c0412dd0d695e784568c96da2e9c22ff989357a2e8b1d9b2b4e6b7118"
SIG_V3_POOL_CREATED = "PoolCreated(address,address,uint24,int24,address)"
SOURCE_V3_POOL_CREATED = "https://raw.githubusercontent.com/Uniswap/v3-core/main/contracts/interfaces/IUniswapV3Factory.sol"

TOPIC_V4_INITIALIZE = "0xdd466e674ea557f56295e2d0218a125ea4b4f0f6f3307b95f85e6110838d6438"
SIG_V4_INITIALIZE = "Initialize(bytes32,address,address,uint24,int24,address,uint160,int24)"
SOURCE_V4_INITIALIZE = "https://raw.githubusercontent.com/Uniswap/v4-core/main/src/interfaces/IPoolManager.sol"

# Morpho FlashLoan signature candidate (NEVER liquidate)
TOPIC_MORPHO_FLASH_LOAN = "0x60889053805eb5b0181512ec1653303c004a43ba541176b92a433230ab926e83"

ALLOWED_RPC_METHODS = {"eth_getLogs", "eth_getBlockByNumber", "eth_blockNumber"}
DEFAULT_CHUNK_BLOCKS = 250
DEFAULT_MAX_WINDOW_BLOCKS = 5000


# ---------------------------------------------------------------------------
# ABI Bounds & Word Parsing Utilities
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
        return None  # Malformed: address word out of bounds
    return "0x" + word[12:].hex().lower()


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
    if val > (1 << 160) - 1:
        return None
    return val


def decode_uint24(word: bytes) -> Optional[int]:
    """Decodes uint24 word. High 29 bytes must be zero."""
    if len(word) != 32:
        return None
    if word[:29] != b"\x00" * 29:
        return None  # Malformed: non-zero in upper bits
    val = int.from_bytes(word[29:], byteorder="big", signed=False)
    if val > 0xFFFFFF:
        return None
    return val


def decode_int24(word: bytes) -> Optional[int]:
    """
    Decodes int24 word. Must adhere to signed 24-bit range [-8388608, 8388607]
    with correct 32-byte two's complement sign extension.
    """
    if len(word) != 32:
        return None
    high_29 = word[:29]
    low_3 = word[29:]
    is_neg = (low_3[0] & 0x80) != 0

    if not is_neg:
        if high_29 != b"\x00" * 29:
            return None  # Malformed positive: upper bits not 0
        val = int.from_bytes(low_3, byteorder="big", signed=False)
        if val > 8388607:
            return None
        return val
    else:
        if high_29 != b"\xFF" * 29:
            return None  # Malformed negative: upper bits not 0xff
        val = int.from_bytes(low_3, byteorder="big", signed=True)
        if val < -8388608 or val >= 0:
            return None
        return val


def decode_bytes32(word: bytes) -> Optional[str]:
    if len(word) != 32:
        return None
    return "0x" + word.hex().lower()


# ---------------------------------------------------------------------------
# Specific Event Decoders
# ---------------------------------------------------------------------------
def decode_morpho_liquidate(
    log: Dict[str, Any], verified_emitters: Set[str]
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """
    Decodes Morpho Blue Liquidate event.
    Returns (event_dict, error_message).
    """
    topics = log.get("topics") or []
    if len(topics) != 4:
        return None, f"liquidate_topics_count_mismatch: got {len(topics)}, expected 4"

    t0 = str(topics[0]).lower()
    if t0 != TOPIC_MORPHO_LIQUIDATE.lower():
        if t0 == TOPIC_MORPHO_FLASH_LOAN.lower():
            return None, "rejected_flashloan_is_not_liquidation"
        return None, f"topic0_mismatch: {t0}"

    try:
        raw_t1 = bytes.fromhex(strip_0x(str(topics[1])))
        raw_t2 = bytes.fromhex(strip_0x(str(topics[2])))
        raw_t3 = bytes.fromhex(strip_0x(str(topics[3])))
    except ValueError:
        return None, "malformed_hex_in_topics"

    market_id = decode_bytes32(raw_t1)
    caller = decode_address(raw_t2)
    borrower = decode_address(raw_t3)

    if not market_id or not caller or not borrower:
        return None, "malformed_indexed_address_or_bytes32"

    raw_data = str(log.get("data", ""))
    words = parse_words(raw_data)
    if words is None or len(words) != 5:
        return None, f"liquidate_data_words_mismatch: got {len(words) if words else 'none'}, expected 5"

    repaid_assets = decode_uint256(words[0])
    repaid_shares = decode_uint256(words[1])
    seized_assets = decode_uint256(words[2])
    bad_debt_assets = decode_uint256(words[3])
    bad_debt_shares = decode_uint256(words[4])

    emitter = (log.get("address") or "").lower()
    is_verified_emitter = emitter in verified_emitters

    event = {
        "event_name": "morpho_liquidate",
        "signature": SIG_MORPHO_LIQUIDATE,
        "source": SOURCE_MORPHO_LIQUIDATE,
        "emitter": emitter,
        "protocol_identity_unverified": not is_verified_emitter,
        "emitter_verified": is_verified_emitter,
        "block_number": int(log.get("blockNumber", 0), 16) if isinstance(log.get("blockNumber"), str) else int(log.get("blockNumber", 0)),
        "block_hash": log.get("blockHash"),
        "transaction_hash": log.get("transactionHash"),
        "log_index": int(log.get("logIndex", 0), 16) if isinstance(log.get("logIndex"), str) else int(log.get("logIndex", 0)),
        "id": market_id,
        "caller": caller,
        "borrower": borrower,
        "repaid_assets": str(repaid_assets),
        "repaid_shares": str(repaid_shares),
        "seized_assets": str(seized_assets),
        "bad_debt_assets": str(bad_debt_assets),
        "bad_debt_shares": str(bad_debt_shares),
        # Financial strict rules: No USD/PnL without price + same-block evidence
        "usd_value": None,
        "pnl_calculable": False,
        "price_evidence": None,
    }
    return event, None


def decode_v3_pool_created(
    log: Dict[str, Any], verified_emitters: Set[str]
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """
    Decodes Uniswap V3 PoolCreated event.
    """
    topics = log.get("topics") or []
    if len(topics) != 4:
        return None, f"v3_pool_created_topics_count_mismatch: got {len(topics)}, expected 4"

    t0 = str(topics[0]).lower()
    if t0 != TOPIC_V3_POOL_CREATED.lower():
        return None, f"topic0_mismatch: {t0}"

    try:
        raw_t1 = bytes.fromhex(strip_0x(str(topics[1])))
        raw_t2 = bytes.fromhex(strip_0x(str(topics[2])))
        raw_t3 = bytes.fromhex(strip_0x(str(topics[3])))
    except ValueError:
        return None, "malformed_hex_in_topics"

    token0 = decode_address(raw_t1)
    token1 = decode_address(raw_t2)
    fee = decode_uint24(raw_t3)

    if not token0 or not token1 or fee is None:
        return None, "malformed_v3_indexed_fields"

    raw_data = str(log.get("data", ""))
    words = parse_words(raw_data)
    if words is None or len(words) != 2:
        return None, f"v3_data_words_mismatch: got {len(words) if words else 'none'}, expected 2"

    tick_spacing = decode_int24(words[0])
    pool = decode_address(words[1])

    if tick_spacing is None or not pool:
        return None, "malformed_v3_data_fields"

    emitter = (log.get("address") or "").lower()
    is_verified_emitter = emitter in verified_emitters

    event = {
        "event_name": "v3_pool_created",
        "signature": SIG_V3_POOL_CREATED,
        "source": SOURCE_V3_POOL_CREATED,
        "emitter": emitter,
        "protocol_identity_unverified": not is_verified_emitter,
        "emitter_verified": is_verified_emitter,
        "block_number": int(log.get("blockNumber", 0), 16) if isinstance(log.get("blockNumber"), str) else int(log.get("blockNumber", 0)),
        "block_hash": log.get("blockHash"),
        "transaction_hash": log.get("transactionHash"),
        "log_index": int(log.get("logIndex", 0), 16) if isinstance(log.get("logIndex"), str) else int(log.get("logIndex", 0)),
        "token0": token0,
        "token1": token1,
        "fee": fee,
        "tick_spacing": tick_spacing,
        "pool": pool,
        # Opportunity note: New pool initialization is not automatically profitable
        "is_opportunity_candidate": True,
        "profitable_without_evidence": False,
        "usd_value": None,
    }
    return event, None


def decode_v4_initialize(
    log: Dict[str, Any], verified_emitters: Set[str]
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """
    Decodes Uniswap V4 Initialize event.
    """
    topics = log.get("topics") or []
    if len(topics) != 4:
        return None, f"v4_initialize_topics_count_mismatch: got {len(topics)}, expected 4"

    t0 = str(topics[0]).lower()
    if t0 != TOPIC_V4_INITIALIZE.lower():
        return None, f"topic0_mismatch: {t0}"

    try:
        raw_t1 = bytes.fromhex(strip_0x(str(topics[1])))
        raw_t2 = bytes.fromhex(strip_0x(str(topics[2])))
        raw_t3 = bytes.fromhex(strip_0x(str(topics[3])))
    except ValueError:
        return None, "malformed_hex_in_topics"

    pool_id = decode_bytes32(raw_t1)
    currency0 = decode_address(raw_t2)
    currency1 = decode_address(raw_t3)

    if not pool_id or not currency0 or not currency1:
        return None, "malformed_v4_indexed_fields"

    raw_data = str(log.get("data", ""))
    words = parse_words(raw_data)
    if words is None or len(words) != 5:
        return None, f"v4_data_words_mismatch: got {len(words) if words else 'none'}, expected 5"

    fee = decode_uint24(words[0])
    tick_spacing = decode_int24(words[1])
    hooks = decode_address(words[2])
    sqrt_price_x96 = decode_uint160(words[3])
    tick = decode_int24(words[4])

    if fee is None or tick_spacing is None or not hooks or sqrt_price_x96 is None or tick is None:
        return None, "malformed_v4_data_fields"

    emitter = (log.get("address") or "").lower()
    is_verified_emitter = emitter in verified_emitters

    event = {
        "event_name": "v4_initialize",
        "signature": SIG_V4_INITIALIZE,
        "source": SOURCE_V4_INITIALIZE,
        "emitter": emitter,
        "protocol_identity_unverified": not is_verified_emitter,
        "emitter_verified": is_verified_emitter,
        "block_number": int(log.get("blockNumber", 0), 16) if isinstance(log.get("blockNumber"), str) else int(log.get("blockNumber", 0)),
        "block_hash": log.get("blockHash"),
        "transaction_hash": log.get("transactionHash"),
        "log_index": int(log.get("logIndex", 0), 16) if isinstance(log.get("logIndex"), str) else int(log.get("logIndex", 0)),
        "id": pool_id,
        "currency0": currency0,
        "currency1": currency1,
        "fee": fee,
        "tick_spacing": tick_spacing,
        "hooks": hooks,
        "sqrt_price_x96": str(sqrt_price_x96),
        "tick": tick,
        "is_opportunity_candidate": True,
        "profitable_without_evidence": False,
        "usd_value": None,
    }
    return event, None


def decode_log(
    log: Dict[str, Any], verified_emitters: Set[str]
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """
    Dispatch decoder based on topic0.
    Explicitly rejects FlashLoan from being parsed as Liquidate.
    """
    topics = log.get("topics") or []
    if not topics:
        return None, "empty_topics"

    t0 = str(topics[0]).lower()
    if t0 == TOPIC_MORPHO_LIQUIDATE.lower():
        return decode_morpho_liquidate(log, verified_emitters)
    elif t0 == TOPIC_V3_POOL_CREATED.lower():
        return decode_v3_pool_created(log, verified_emitters)
    elif t0 == TOPIC_V4_INITIALIZE.lower():
        return decode_v4_initialize(log, verified_emitters)
    elif t0 == TOPIC_MORPHO_FLASH_LOAN.lower():
        return None, "flashloan_event_ignored_never_liquidate"
    else:
        return None, f"unsupported_topic0: {t0}"


# ---------------------------------------------------------------------------
# Guard & Safety Verifications
# ---------------------------------------------------------------------------
class SecurityViolationError(Exception):
    """Raised when safety or guard boundaries are breached."""
    pass


class UpstreamHealthError(Exception):
    """Raised when upstream health check fails or becomes stale."""
    pass


def validate_rpc_url(rpc_url: str) -> None:
    """
    Enforces that all RPC connections must go through localhost:18600 guard.
    Explicitly rejects direct node port 8547.
    """
    if ":8547" in rpc_url:
        raise SecurityViolationError(
            f"Security violation: Direct connection to node port 8547 is forbidden: '{rpc_url}'. "
            "All RPC must go through localhost:18600 guard."
        )

    parsed = urllib.parse.urlparse(rpc_url)
    hostname = (parsed.hostname or "").lower()
    port = parsed.port

    is_valid_guard = (
        hostname in {"localhost", "127.0.0.1"} and port == 18600
    )
    if not is_valid_guard:
        raise SecurityViolationError(
            f"Security violation: RPC URL '{rpc_url}' does not target localhost:18600 guard."
        )


def check_p4_pause_file(pause_file: Optional[Path]) -> None:
    """
    If P4 pause file exists, immediately exit code 42 with no retry/autorestore.
    """
    if pause_file and pause_file.exists():
        sys.stderr.write(f"[PAUSE] P4 pause file detected at {pause_file}. Exiting immediately with code 42.\n")
        sys.exit(42)


def check_health_file(
    health_file: Optional[Path],
    max_age_seconds: float = 1.0,
    now_ts: Optional[float] = None,
) -> Tuple[bool, str]:
    """
    Checks health file.
    Must be a dict where:
    - healthy is True (strict, boolean True, not lax status or truthy string)
    - fail_closed is NOT True
    - timestamp_wall (or timestamp) is a finite, non-bool numeric timestamp
    - timestamp age <= max_age_seconds (1.0s)
    - future timestamp <= 0.5s in future (age >= -0.5s)
    - missing or None health_file triggers fail-closed (returns False)
    """
    if health_file is None:
        return False, "missing_health_file_fail_closed"

    if not health_file.exists():
        return False, f"health_file_not_found_fail_closed: {health_file}"

    try:
        content = health_file.read_text(encoding="utf-8").strip()
        if not content:
            return False, "health_file_empty"

        data = json.loads(content)
        if not isinstance(data, dict):
            return False, f"health_file_not_dict: got {type(data).__name__}"

        if data.get("fail_closed") is True:
            return False, "health_file_reports_fail_closed"

        if data.get("healthy") is not True:
            return False, f"health_file_healthy_not_true: {data.get('healthy')}"

        # Extract timestamp
        ts = data.get("timestamp_wall")
        if ts is None:
            ts = data.get("timestamp")

        if ts is None:
            return False, "health_file_missing_timestamp_wall"

        # Explicit non-bool check
        if isinstance(ts, bool):
            return False, "health_file_timestamp_is_boolean"

        if not isinstance(ts, (int, float)):
            try:
                ts = float(ts)
            except (ValueError, TypeError):
                return False, f"health_file_timestamp_not_numeric: {ts}"

        if math.isnan(ts) or math.isinf(ts):
            return False, f"health_file_timestamp_not_finite: {ts}"

        current = time.time() if now_ts is None else now_ts
        age = current - ts

        # Future timestamp check: reject if more than 0.5s in the future
        if age < -0.5:
            return False, f"health_file_timestamp_in_future: age={age:.4f}s (< -0.5s)"

        # Stale check
        if age > max_age_seconds:
            return False, f"health_file_timestamp_stale: age={age:.4f}s (> {max_age_seconds}s)"

        return True, "healthy"
    except Exception as exc:
        return False, f"health_file_read_error: {exc}"


def load_topics_manifest(topics_file: Optional[Path]) -> List[str]:
    """
    Loads topics from manifest JSON.
    Strictly fails on any manifest error or invalid schema; NEVER silently falls back.
    """
    if topics_file is None:
        return [TOPIC_MORPHO_LIQUIDATE, TOPIC_V3_POOL_CREATED, TOPIC_V4_INITIALIZE]

    if not topics_file.exists():
        raise FileNotFoundError(f"Topics manifest not found: {topics_file}")

    try:
        t_data = json.loads(topics_file.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ValueError(f"Failed to parse topics manifest JSON: {exc}") from exc

    if not isinstance(t_data, dict):
        raise ValueError(f"Topics manifest must be a JSON object, got {type(t_data).__name__}")

    events = t_data.get("events")
    if not isinstance(events, list) or len(events) == 0:
        raise ValueError("Topics manifest schema invalid: 'events' must be a non-empty list")

    custom_topics = []
    for idx, ev in enumerate(events):
        if not isinstance(ev, dict) or "topic" not in ev:
            raise ValueError(f"Topics manifest schema invalid: event #{idx} missing 'topic'")
        topic_str = str(ev["topic"]).strip()
        if not (topic_str.startswith("0x") and len(topic_str) == 66):
            raise ValueError(f"Topics manifest schema invalid: topic #{idx} is not valid 32-byte hex: {topic_str}")
        custom_topics.append(topic_str.lower())

    if not custom_topics:
        raise ValueError("Topics manifest contains zero valid topics")

    return custom_topics


def load_verified_emitters(manifest_path: Optional[Path]) -> Set[str]:
    """
    Loads verified emitter addresses.
    Strictly fails if manifest path is provided but invalid/unreadable.
    """
    if manifest_path is None:
        return set()

    if not manifest_path.exists():
        raise FileNotFoundError(f"Verified emitter manifest not found: {manifest_path}")

    try:
        m_data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ValueError(f"Failed to parse verified emitter manifest JSON: {exc}") from exc

    if not isinstance(m_data, dict):
        raise ValueError(f"Verified emitter manifest must be a JSON object, got {type(m_data).__name__}")

    emitters = set()
    for em in m_data.get("verified_emitters", []):
        if isinstance(em, str) and em.startswith("0x") and len(em) == 42:
            emitters.add(em.lower())
    return emitters


# ---------------------------------------------------------------------------
# RPC Client (Restricted to eth_getLogs, eth_getBlockByNumber, eth_blockNumber)
# ---------------------------------------------------------------------------
class GuardedRPCClient:
    def __init__(
        self,
        rpc_url: str,
        health_file: Optional[Path] = None,
        pause_file: Optional[Path] = None,
        max_retries: int = 3,
        backoff_sec: float = 0.2,
        timeout_sec: float = 5.0,
    ):
        validate_rpc_url(rpc_url)
        self.rpc_url = rpc_url
        self.health_file = health_file
        self.pause_file = pause_file
        self.max_retries = max_retries
        self.backoff_sec = backoff_sec
        self.timeout_sec = timeout_sec

    def call(self, method: str, params: List[Any]) -> Any:
        if method not in ALLOWED_RPC_METHODS:
            raise SecurityViolationError(f"RPC method '{method}' is not permitted. Allowed: {ALLOWED_RPC_METHODS}")

        retries = 0
        while retries <= self.max_retries:
            # Pre-flight check 1: P4 pause (must exit immediately, no retry)
            check_p4_pause_file(self.pause_file)

            # Pre-flight check 2: Fresh health (strict fail-closed)
            healthy, reason = check_health_file(self.health_file, max_age_seconds=1.0)
            if not healthy:
                retries += 1
                if retries > self.max_retries:
                    raise UpstreamHealthError(
                        f"Health check failed after {self.max_retries} attempts: {reason}. Bounded budget ended with UNKNOWN."
                    )
                time.sleep(self.backoff_sec * retries)
                continue

            # RPC Dispatch
            return self._dispatch_rpc(method, params)

    def _dispatch_rpc(self, method: str, params: List[Any]) -> Any:
        payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode("utf-8")
        req = urllib.request.Request(
            self.rpc_url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                resp_data = json.loads(resp.read().decode("utf-8"))
                if "error" in resp_data:
                    raise RuntimeError(f"RPC error from upstream: {resp_data['error']}")
                return resp_data.get("result")
        except Exception as exc:
            raise UpstreamHealthError(
                f"RPC request failed: {exc}. Status ends UNKNOWN (never error->0)."
            ) from exc


# ---------------------------------------------------------------------------
# Core Probe Processor & Coverage Tracker
# ---------------------------------------------------------------------------
@dataclasses.dataclass
class ProbeRunResult:
    status: str  # "COMPLETE" | "PARTIAL" | "UNKNOWN" | "OBSERVED_RECORDS"
    requested_range: Dict[str, Any]
    succeeded_ranges: List[List[int]]
    gaps: List[List[int]]
    covered_blocks: int
    gap_blocks: int
    observed_span: Optional[Dict[str, Any]]
    head_hashes: Dict[str, Optional[str]]
    actual_window_duration_seconds: Optional[int]
    counts_by_event: Dict[str, int]
    reorg_removed_count: int
    duplicate_count: int
    malformed_count: int
    quarantined_count: int
    total_raw_logs_recorded: int
    total_decoded_events: int
    protocol_identity_unverified: bool
    degenerate_metrics: List[str]
    assembled_conclusion: str


def assemble_conclusion(
    status: str,
    covered_blocks: int,
    requested_blocks: int,
    gap_blocks: int,
    duration_sec: Optional[int],
    counts: Dict[str, int],
    degenerate_metrics: List[str],
    observed_span: Optional[Dict[str, Any]] = None,
) -> str:
    """
    Strict Anti-Fabrication Rule 1 & Rule 2:
    - Assembles conclusion purely from numeric variables; no hardcoded static sentences.
    - Negative results (counts=0, gaps present, unknown status) are stated truthfully.
    - No adjectives without exact calculation diffs.
    """
    parts = []
    diff_blocks = requested_blocks - covered_blocks
    total_events = sum(counts.values())

    if status == "OBSERVED_RECORDS":
        min_b = observed_span.get("min_block") if observed_span else None
        max_b = observed_span.get("max_block") if observed_span else None
        span = observed_span.get("span_blocks") if observed_span else 0
        dist = observed_span.get("distinct_blocks_count") if observed_span else 0
        parts.append(
            f"离线数据集解码完成，状态为 OBSERVED_RECORDS：离线数据无法证明连续区块覆盖，覆盖区块数记为 0（观测跨度 {min_b} 至 {max_b}，共 {span} 跨度块，实际含事件的不同区块数 {dist}）。"
            f"共解码出 {total_events} 笔有效候选事件 "
            f"（Liquidate={counts.get('morpho_liquidate', 0)}, "
            f"V3PoolCreated={counts.get('v3_pool_created', 0)}, "
            f"V4Initialize={counts.get('v4_initialize', 0)}）。"
            "无法折算每小时事件发生频率，严禁宣称完整窗口覆盖或以此断言全链无机会。"
        )
    elif status == "UNKNOWN":
        parts.append(
            f"测量状态为 UNKNOWN（请求 {requested_blocks} 块，完成 {covered_blocks} 块，缺失 {gap_blocks if gap_blocks else requested_blocks} 块）。"
            "因上游健康或 P4 保护断开或数据损坏，预算耗尽，严禁将故障转化为 0 机会结论。"
        )
    else:
        rate_str = f"{(diff_blocks / requested_blocks * 100):.2f}%" if requested_blocks > 0 else "0.00%"
        parts.append(
            f"测量覆盖状态为 {status}：请求区块区间总数 {requested_blocks} 块，"
            f"实际成功覆盖 {covered_blocks} 块，覆盖差距为 {diff_blocks} 块（缺失率 {rate_str}）。"
        )
        parts.append(
            f"在已覆盖的 {covered_blocks} 块区间内，共解码出 {total_events} 笔有效候选事件 "
            f"（Liquidate={counts.get('morpho_liquidate', 0)}, "
            f"V3PoolCreated={counts.get('v3_pool_created', 0)}, "
            f"V4Initialize={counts.get('v4_initialize', 0)}）。"
        )
        if total_events == 0:
            parts.append(
                f"在此覆盖区间内事件频次为 0。此结果仅对所覆盖的 {covered_blocks} 区间有效，"
                "绝不代表全链无机会；结论为负是预期且真实的客观数据。"
            )
        if duration_sec is not None and duration_sec > 0 and status == "COMPLETE":
            hours = duration_sec / 3600.0
            ev_per_hour = total_events / hours if hours > 0 else 0.0
            parts.append(f"测得时间跨度为 {duration_sec} 秒（折合 {hours:.4f} 小时），观测事件发生频率为 {ev_per_hour:.2f} 次/小时。")
        else:
            parts.append("时间跨度未测得或测量不完整（持续时间 <= 0 或存在缺口），无法折算事件频率，该指标标为 DEGENERATE。")

    if degenerate_metrics:
        parts.append(f"退化判据列表（已从总裁决中剔除）: [{', '.join(degenerate_metrics)}].")

    return " ".join(parts)


def process_logs_batch(
    raw_logs: List[Any],
    verified_emitters: Set[str],
    seen_log_keys: Set[Tuple[Any, Any, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], int, int, int, int]:
    """
    Deduplicates and decodes a batch of logs.
    Quarantines malformed logs (e.g. missing blockHash/transactionHash/logIndex)
    without collapsing all missing tuples into (None, None, 0).
    Returns (retained_raw, decoded_events, reorg_removed_cnt, dup_cnt, malformed_cnt, quarantined_cnt).
    """
    retained_raw: List[Dict[str, Any]] = []
    decoded_events: List[Dict[str, Any]] = []
    reorg_removed_cnt = 0
    dup_cnt = 0
    malformed_cnt = 0
    quarantined_cnt = 0

    for log in raw_logs:
        if not isinstance(log, dict):
            quarantined_cnt += 1
            malformed_cnt += 1
            continue

        # Check reorg / removed flag
        if log.get("removed") is True:
            reorg_removed_cnt += 1
            continue

        bhash = log.get("blockHash")
        txhash = log.get("transactionHash")
        log_idx_raw = log.get("logIndex")

        # Strict identity requirement: must have valid blockHash, transactionHash, logIndex
        if bhash is None or txhash is None or log_idx_raw is None:
            quarantined_cnt += 1
            malformed_cnt += 1
            # QUARANTINE: Do not collapse into seen_log_keys with (None, None, 0)
            continue

        try:
            log_idx = int(log_idx_raw, 16) if isinstance(log_idx_raw, str) else int(log_idx_raw)
        except Exception:
            quarantined_cnt += 1
            malformed_cnt += 1
            continue

        log_key = (bhash, txhash, log_idx)
        if log_key in seen_log_keys:
            dup_cnt += 1
            continue
        seen_log_keys.add(log_key)
        retained_raw.append(log)

        # Attempt decode
        event, err = decode_log(log, verified_emitters)
        if event is not None:
            decoded_events.append(event)
        elif err and ("malformed" in err or "mismatch" in err):
            malformed_cnt += 1

    return retained_raw, decoded_events, reorg_removed_cnt, dup_cnt, malformed_cnt, quarantined_cnt


# ---------------------------------------------------------------------------
# Offline & Online Execution Modes
# ---------------------------------------------------------------------------
def run_offline_decoder(
    input_logs_path: Path,
    out_dir: Path,
    verified_emitter_manifest: Optional[Path] = None,
) -> ProbeRunResult:
    """
    Processes offline logs from a JSONL file.
    Does NOT certify range coverage from min/max.
    Status is OBSERVED_RECORDS or UNKNOWN, covered_blocks is 0,
    observed_span is recorded separately, no events/hour or full window claimed.
    """
    if not input_logs_path.exists():
        raise FileNotFoundError(f"Input logs file not found: {input_logs_path}")

    verified_emitters = load_verified_emitters(verified_emitter_manifest)
    seen_log_keys: Set[Tuple[Any, Any, Any]] = set()
    raw_logs_to_process: List[Dict[str, Any]] = []

    with open(input_logs_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                raw_logs_to_process.append(json.loads(line))
            except Exception:
                continue

    retained_raw, decoded_events, reorg_cnt, dup_cnt, malformed_cnt, quarantined_cnt = process_logs_batch(
        raw_logs_to_process, verified_emitters, seen_log_keys
    )

    out_dir.mkdir(parents=True, exist_ok=True)
    raw_out = out_dir / "raw_logs.jsonl"
    with open(raw_out, "w", encoding="utf-8") as f:
        for r in retained_raw:
            f.write(json.dumps(r) + "\n")

    decoded_out = out_dir / "decoded_events.jsonl"
    counts = {"morpho_liquidate": 0, "v3_pool_created": 0, "v4_initialize": 0}
    for d in decoded_events:
        ev_name = d.get("event_name", "")
        if ev_name in counts:
            counts[ev_name] += 1

    with open(decoded_out, "w", encoding="utf-8") as f:
        for d in decoded_events:
            f.write(json.dumps(d) + "\n")

    blocks = [d.get("block_number") for d in decoded_events if d.get("block_number") is not None]
    if blocks:
        from_b = min(blocks)
        to_b = max(blocks)
        span_blocks = to_b - from_b + 1
        distinct_blocks = len(set(blocks))
        observed_span = {
            "min_block": from_b,
            "max_block": to_b,
            "span_blocks": span_blocks,
            "distinct_blocks_count": distinct_blocks,
        }
    else:
        observed_span = None

    status = "OBSERVED_RECORDS" if len(decoded_events) > 0 else "UNKNOWN"

    degenerate_metrics = [
        "DEGENERATE: offline_logs_cannot_certify_block_range_coverage",
        "DEGENERATE: offline_duration_not_measured",
    ]
    if quarantined_cnt > 0:
        degenerate_metrics.append(f"DEGENERATE: quarantined_corrupt_logs_{quarantined_cnt}")

    conclusion = assemble_conclusion(
        status=status,
        covered_blocks=0,
        requested_blocks=0,
        gap_blocks=0,
        duration_sec=None,
        counts=counts,
        degenerate_metrics=degenerate_metrics,
        observed_span=observed_span,
    )

    result = ProbeRunResult(
        status=status,
        requested_range={"from_block": None, "to_block": None, "total_blocks": 0},
        succeeded_ranges=[],
        gaps=[],
        covered_blocks=0,
        gap_blocks=0,
        observed_span=observed_span,
        head_hashes={"from_block": None, "to_block": None},
        actual_window_duration_seconds=None,
        counts_by_event=counts,
        reorg_removed_count=reorg_cnt,
        duplicate_count=dup_cnt,
        malformed_count=malformed_cnt,
        quarantined_count=quarantined_cnt,
        total_raw_logs_recorded=len(retained_raw),
        total_decoded_events=len(decoded_events),
        protocol_identity_unverified=len(verified_emitters) == 0,
        degenerate_metrics=degenerate_metrics,
        assembled_conclusion=conclusion,
    )

    metadata_path = out_dir / "metadata.json"
    metadata_path.write_text(json.dumps(dataclasses.asdict(result), indent=2, ensure_ascii=False), encoding="utf-8")
    return result


def run_online_probe(
    rpc_url: str,
    from_block: int,
    to_block: int,
    out_dir: Path,
    chunk_blocks: int = DEFAULT_CHUNK_BLOCKS,
    max_window_blocks: int = DEFAULT_MAX_WINDOW_BLOCKS,
    health_file: Optional[Path] = None,
    pause_file: Optional[Path] = None,
    topics_file: Optional[Path] = None,
    verified_emitter_manifest: Optional[Path] = None,
) -> ProbeRunResult:
    """Executes online probe querying localhost:18600 guard."""
    # Pre-validation: reject non-positive chunk_blocks, max_window_blocks, or negative block range
    if chunk_blocks <= 0:
        raise ValueError(f"chunk_blocks must be positive (> 0), got {chunk_blocks}")
    if max_window_blocks <= 0:
        raise ValueError(f"max_window_blocks must be positive (> 0), got {max_window_blocks}")
    if from_block > to_block:
        raise ValueError(f"Negative block range: from_block ({from_block}) > to_block ({to_block})")

    total_requested = to_block - from_block + 1
    if total_requested <= 0:
        raise ValueError(f"Invalid block range total_blocks={total_requested}: [{from_block}, {to_block}]")
    if total_requested > max_window_blocks:
        raise ValueError(
            f"Requested window {total_requested} exceeds finite max window limit of {max_window_blocks} blocks."
        )

    # Health file is mandatory for online probe (fail-closed)
    if health_file is None:
        raise SecurityViolationError("Online probe requires an explicit --health-file for fail-closed protection.")

    # Pause check immediately before initializing client
    check_p4_pause_file(pause_file)

    # Load manifests (strict, no silent fallback)
    topic_list = load_topics_manifest(topics_file)
    verified_emitters = load_verified_emitters(verified_emitter_manifest)

    client = GuardedRPCClient(
        rpc_url=rpc_url,
        health_file=health_file,
        pause_file=pause_file,
    )

    # Fetch header timestamps
    head_hashes: Dict[str, Optional[str]] = {"from_block": None, "to_block": None}
    duration_seconds: Optional[int] = None
    try:
        from_header = client.call("eth_getBlockByNumber", [hex(from_block), False])
        to_header = client.call("eth_getBlockByNumber", [hex(to_block), False])
        if isinstance(from_header, dict) and isinstance(to_header, dict):
            head_hashes["from_block"] = from_header.get("hash")
            head_hashes["to_block"] = to_header.get("hash")
            ts_from = int(from_header.get("timestamp", "0"), 16)
            ts_to = int(to_header.get("timestamp", "0"), 16)
            if ts_to >= ts_from:
                duration_seconds = ts_to - ts_from
    except Exception as exc:
        sys.stderr.write(f"[WARN] Failed to fetch boundary block headers: {exc}\n")

    # Chunk iteration
    succeeded_ranges: List[List[int]] = []
    gaps: List[List[int]] = []
    seen_log_keys: Set[Tuple[Any, Any, Any]] = set()
    all_retained_raw: List[Dict[str, Any]] = []
    all_decoded_events: List[Dict[str, Any]] = []
    total_reorg_cnt = 0
    total_dup_cnt = 0
    total_malformed_cnt = 0
    total_quarantined_cnt = 0

    curr = from_block
    while curr <= to_block:
        chunk_end = min(curr + chunk_blocks - 1, to_block)
        query_filter = {
            "fromBlock": hex(curr),
            "toBlock": hex(chunk_end),
            "topics": [topic_list],
        }
        try:
            chunk_logs = client.call("eth_getLogs", [query_filter])
            # Strict validation: result MUST be a list. None/null/False/dict is malformed!
            if chunk_logs is None or not isinstance(chunk_logs, list):
                raise ValueError(
                    f"malformed_rpc_result: expected list from eth_getLogs, got {type(chunk_logs).__name__}: {chunk_logs!r}"
                )

            # Process batch before marking range as succeeded
            raw, decoded, reorg_c, dup_c, malformed_c, quar_c = process_logs_batch(
                chunk_logs, verified_emitters, seen_log_keys
            )

            # Append succeeded_ranges ONLY AFTER successful processing
            succeeded_ranges.append([curr, chunk_end])
            all_retained_raw.extend(raw)
            all_decoded_events.extend(decoded)
            total_reorg_cnt += reorg_c
            total_dup_cnt += dup_c
            total_malformed_cnt += malformed_c
            total_quarantined_cnt += quar_c
        except Exception as exc:
            sys.stderr.write(f"[ERROR] Chunk [{curr}, {chunk_end}] failed: {exc}\n")
            gaps.append([curr, chunk_end])

        curr = chunk_end + 1

    covered_blocks = sum(end - start + 1 for start, end in succeeded_ranges)
    gap_blocks = sum(end - start + 1 for start, end in gaps)

    # Invariant assertion: no overlap and sum of covered + gap equals total requested
    assert covered_blocks + gap_blocks == total_requested, (
        f"Coverage invariant violated: covered ({covered_blocks}) + gap ({gap_blocks}) != requested ({total_requested})"
    )

    if len(succeeded_ranges) == 0:
        run_status = "UNKNOWN"
    elif len(gaps) > 0:
        run_status = "PARTIAL"
    else:
        run_status = "COMPLETE"

    counts = {"morpho_liquidate": 0, "v3_pool_created": 0, "v4_initialize": 0}
    for ev in all_decoded_events:
        name = ev.get("event_name", "")
        if name in counts:
            counts[name] += 1

    degenerate_metrics = []
    if covered_blocks == 0:
        degenerate_metrics.append("DEGENERATE: zero_covered_blocks")
    if gap_blocks > 0:
        degenerate_metrics.append(f"DEGENERATE: incomplete_window_{gap_blocks}_gap_blocks")
    if duration_seconds is None or duration_seconds <= 0:
        degenerate_metrics.append("DEGENERATE: window_duration_invalid_or_zero")
    if total_quarantined_cnt > 0:
        degenerate_metrics.append(f"DEGENERATE: quarantined_malformed_logs_{total_quarantined_cnt}")

    conclusion = assemble_conclusion(
        status=run_status,
        covered_blocks=covered_blocks,
        requested_blocks=total_requested,
        gap_blocks=gap_blocks,
        duration_sec=duration_seconds,
        counts=counts,
        degenerate_metrics=degenerate_metrics,
        observed_span=None,
    )

    out_dir.mkdir(parents=True, exist_ok=True)
    raw_out = out_dir / "raw_logs.jsonl"
    with open(raw_out, "w", encoding="utf-8") as f:
        for r in all_retained_raw:
            f.write(json.dumps(r) + "\n")

    decoded_out = out_dir / "decoded_events.jsonl"
    with open(decoded_out, "w", encoding="utf-8") as f:
        for d in all_decoded_events:
            f.write(json.dumps(d) + "\n")

    result = ProbeRunResult(
        status=run_status,
        requested_range={"from_block": from_block, "to_block": to_block, "total_blocks": total_requested},
        succeeded_ranges=succeeded_ranges,
        gaps=gaps,
        covered_blocks=covered_blocks,
        gap_blocks=gap_blocks,
        observed_span=None,
        head_hashes=head_hashes,
        actual_window_duration_seconds=duration_seconds,
        counts_by_event=counts,
        reorg_removed_count=total_reorg_cnt,
        duplicate_count=total_dup_cnt,
        malformed_count=total_malformed_cnt,
        quarantined_count=total_quarantined_cnt,
        total_raw_logs_recorded=len(all_retained_raw),
        total_decoded_events=len(all_decoded_events),
        protocol_identity_unverified=len(verified_emitters) == 0,
        degenerate_metrics=degenerate_metrics,
        assembled_conclusion=conclusion,
    )

    metadata_path = out_dir / "metadata.json"
    metadata_path.write_text(json.dumps(dataclasses.asdict(result), indent=2, ensure_ascii=False), encoding="utf-8")
    return result


# ---------------------------------------------------------------------------
# CLI Argument Parser
# ---------------------------------------------------------------------------
def build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="T005i Event Probe & Offline Decoder for Morpho and Uniswap events."
    )
    parser.add_argument("--rpc-url", type=str, default="http://localhost:18600", help="RPC guard URL (must be localhost:18600)")
    parser.add_argument("--health-file", type=Path, default=None, help="Path to upstream health check file")
    parser.add_argument("--pause-file", type=Path, default=None, help="Path to P4 pause signal file")
    parser.add_argument("--topics-file", type=Path, default=None, help="Path to manifest JSON with topics")
    parser.add_argument("--out-dir", type=Path, required=True, help="Directory to write output files")
    parser.add_argument("--from-block", type=int, default=None, help="Starting block number (inclusive)")
    parser.add_argument("--to-block", type=int, default=None, help="Ending block number (inclusive)")
    parser.add_argument("--chunk-blocks", type=int, default=DEFAULT_CHUNK_BLOCKS, help="Chunk block size (default: 250)")
    parser.add_argument("--max-window-blocks", type=int, default=DEFAULT_MAX_WINDOW_BLOCKS, help="Finite max block window (default: 5000)")
    parser.add_argument("--input-logs", type=Path, default=None, help="Offline JSONL logs input path")
    parser.add_argument("--verified-emitter-manifest", type=Path, default=None, help="Optional manifest containing verified emitter addresses")
    return parser


def main() -> int:
    parser = build_cli_parser()
    args = parser.parse_args()

    # Pre-flight pause check
    if args.pause_file:
        check_p4_pause_file(args.pause_file)

    if args.input_logs:
        # Offline mode
        res = run_offline_decoder(
            input_logs_path=args.input_logs,
            out_dir=args.out_dir,
            verified_emitter_manifest=args.verified_emitter_manifest,
        )
        sys.stdout.write(f"[SUCCESS] Offline decode finished with status {res.status}. Recorded {res.total_decoded_events} events.\n")
        return 0

    # Online mode requires from-block and to-block
    if args.from_block is None or args.to_block is None:
        parser.error("Online probe mode requires both --from-block and --to-block.")

    try:
        res = run_online_probe(
            rpc_url=args.rpc_url,
            from_block=args.from_block,
            to_block=args.to_block,
            out_dir=args.out_dir,
            chunk_blocks=args.chunk_blocks,
            max_window_blocks=args.max_window_blocks,
            health_file=args.health_file,
            pause_file=args.pause_file,
            topics_file=args.topics_file,
            verified_emitter_manifest=args.verified_emitter_manifest,
        )
        sys.stdout.write(f"[SUCCESS] Online probe finished with status {res.status}. Output written to {args.out_dir}\n")
        return 0
    except UpstreamHealthError as exc:
        sys.stderr.write(f"[ERROR] Upstream health failure: {exc}\n")
        return 1
    except SecurityViolationError as exc:
        sys.stderr.write(f"[ERROR] Security guard violation: {exc}\n")
        return 2
    except Exception as exc:
        sys.stderr.write(f"[ERROR] Probe failure: {exc}\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())
