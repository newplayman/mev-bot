#!/usr/bin/env python3
"""
tools/chain_census/t009_shadowfiller.py

T009 UniswapX Node-Paired Shadow-Filler Runtime & Supervisor Engine.
FOREGROUND ONLY, READ-ONLY RPC/WS, API 1 RPS, NO REMOTE MUTATION.

Strict Rules:
1. Zero hardcoded conclusion sentences: all verdicts assembled dynamically from criterion variables.
   Negative findings are completely acceptable and expected; never sugarcoat.
2. Zero adjectives replacing calculations: all spreads, deltas, and differences explicitly calculated;
   unconvertible values explicitly report "无法折算，原因是 X".
3. Metric degeneracy explicitly reported: low sample counts (n < 5) or zero denominators tagged DEGENERATE.
4. Official feed ban strictly enforced: non-nitro processes are strictly forbidden from connecting
   to feed.mainnet.chain.robinhood.com. Local node only (127.0.0.1:8548 WS / 127.0.0.1:18600 RPC).
5. Exact gas only: proven_gas=150000 default is strictly eradicated. Callback prototype 38c200b5
   is undeployed on-chain; unmeasured gas is marked GAS_UNMEASURED and cannot claim net-positive.
"""

from __future__ import annotations

import argparse
import collections
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import queue
import signal
import sys
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Set, Tuple, Union
import urllib.error
import urllib.parse
import urllib.request

# The production API's encodedOrder is the source of truth.  Keep the canonical
# ABI/EIP-712 verifier optional at import time so the offline math tests remain
# usable, but fail each order closed if these audited packages are unavailable.
try:
    from eth_abi import decode as _abi_decode, encode as _abi_encode
    from eth_account import Account as _EthAccount
    from eth_utils import keccak as _eth_keccak
except ImportError:  # pragma: no cover - exercised by runtime dependency failure
    _abi_decode = _abi_encode = _EthAccount = _eth_keccak = None

ORDER_INFO_ABI = "(address,address,uint256,uint256,address,bytes)"
CURVE_ABI = "(uint256,int256[])"
INPUT_ABI = f"(address,uint256,{CURVE_ABI},uint256,uint256)"
OUTPUT_ABI = f"(address,uint256,{CURVE_ABI},address,uint256,uint256)"
COSIGNER_ABI = "(uint256,address,uint256,uint256,uint256[])"
ORDER_ABI = f"({ORDER_INFO_ABI},address,uint256,{INPUT_ABI},{OUTPUT_ABI}[],{COSIGNER_ABI},bytes)"
RESOLVED_ABI = f"({ORDER_INFO_ABI},(address,uint256,uint256),(address,uint256,address)[],bytes,bytes32)"
EIP712_ORDER_TYPE = b"V3DutchOrder(OrderInfo info,address cosigner,uint256 startingBaseFee,V3DutchInput baseInput,V3DutchOutput[] baseOutputs)"
EIP712_INFO_TYPE = b"OrderInfo(address reactor,address swapper,uint256 nonce,uint256 deadline,address additionalValidationContract,bytes additionalValidationData)"
EIP712_CURVE_TYPE = b"NonlinearDutchDecay(uint256 relativeBlocks,int256[] relativeAmounts)"
EIP712_INPUT_TYPE = b"V3DutchInput(address token,uint256 startAmount,NonlinearDutchDecay curve,uint256 maxAmount,uint256 adjustmentPerGweiBaseFee)"
EIP712_OUTPUT_TYPE = b"V3DutchOutput(address token,uint256 startAmount,NonlinearDutchDecay curve,address recipient,uint256 minAmount,uint256 adjustmentPerGweiBaseFee)"

# ==============================================================================
# 0. Global Constants & Known Addresses
# ==============================================================================

CHAIN_ID_ROBINHOOD = 4663
CHAIN_ID_HEX = "0x1237"

REACTOR_ADDR = "0x000000007a1c8e570011eedf86a2a35593013cba".lower()
PERMIT2_ADDR = "0x000000000022d473030f116ddee9f6b43ac78ba3".lower()
QUOTER_ADDR = "0x00000000a3db63df9078cbf3df88b4cadd5a7f58".lower()
WETH_ADDR = "0x0bd7d308f8e1639fab988df18a8011f41eacad73".lower()
NATIVE_TOKEN_ZERO = "0x0000000000000000000000000000000000000000".lower()

FILL_EVENT_TOPIC = "0x78ad7ec0e9f89e74012afa58738b6b661c024cb0fd185ee2f616c0a28924bd66"


def _flush_fsync(stream: Any, label: str) -> None:
    """Make a file's current bytes durable or fail the evidence window closed."""
    try:
        stream.flush()
        os.fsync(stream.fileno())
    except OSError as exc:
        raise RuntimeError(f"EVIDENCE_FSYNC_FAILED:{label}:{type(exc).__name__}:{exc}") from exc


def _redact_api_order_for_evidence(raw_order: Any) -> Dict[str, Any]:
    """Keep reconstructable identity/status fields without persisting signed payloads."""
    if not isinstance(raw_order, dict):
        return {"record_type": type(raw_order).__name__}
    sensitive = {"signature", "cosignature", "encodedOrder", "encoded_order", "sig"}
    return {
        "fields": {k: v for k, v in raw_order.items() if k not in sensitive},
        "signature_present": any(k in raw_order for k in ("signature", "sig")),
        "cosignature_present": "cosignature" in raw_order,
        "encoded_order_present": isinstance(raw_order.get("encodedOrder"), str),
    }

Q96 = 2**96
MIN_TICK = -887272
MAX_TICK = 887272
MIN_SQRT_RATIO = 4295128739
MAX_SQRT_RATIO = 1461446703485210103287273052203988822378723970342
MAX_HEAD_CONSUMER_LAG_SECONDS = 2.0

WINDOW_MIN_DURATION_SECONDS = 10800  # >= 3 hours
WINDOW_TARGET_DURATION_SECONDS = 11100  # 3h plus 5m preparation/measurement margin
HARD_DEADLINE_ISO = "2026-10-09T00:30:00Z"
HARD_DEADLINE_EPOCH = 1791505800.0  # Equivalent UTC epoch
ROOT_FREE_MIN_RATIO = 0.15
HEALTH_MAX_AGE_SECONDS = 1.0
FEED_LAG_MAX_SECONDS = 1.0

FORBIDDEN_FEED_HOST = "feed.mainnet.chain.robinhood.com"
DEFAULT_PUBLIC_API_URL = "https://api.uniswap.org/v2/orders?orderStatus=open&chainId=4663&orderType=Dutch_V3&limit=50"
DEFAULT_NODE_RPC_URL = "http://127.0.0.1:18600"
DEFAULT_NODE_WS_URL = "ws://127.0.0.1:8548"
START_AUTHORIZATION_SENTINEL = "T009_SHADOWFILL_START_AUTHORIZED"

# Feed regime and mismatch constants
FEED_REGIME_DELAYED_ONLY = "DELAYED_FEED_ONLY"
FEED_REGIME_UNKNOWN = "UNKNOWN"
DEFAULT_FEED_REGIME_EVENT_UTC = "2026-10-09T00:16:00Z"
DEFAULT_FEED_LAG_MS_USER_REPORTED = 500
DEFAULT_FEED_REGIME_EVIDENCE = "USER_REPORTED_NOT_INDEPENDENTLY_MEASURED"

TYPED_PERIOD_MISMATCH = "TYPED_PERIOD_MISMATCH"


class TypedPeriodMismatchError(RuntimeError):
    """Raised when comparing, aggregating, or blending records across distinct feed regimes or events."""
    pass


def normalize_feed_regime_metadata(meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    Standardize feed regime metadata across owner, CLI, runtime, footer, API, Fill, and summary.
    Maintains full backwards compatibility with legacy fields without replacing raw records.
    """
    res = dict(meta or {})
    # Normalization is a shape adapter, not an evidence generator. In particular,
    # legacy rows without an event/lag/source remain incomplete instead of being
    # retroactively attributed to the current user report.
    regime = res.get("feed_regime") or res.get("regime") or FEED_REGIME_UNKNOWN
    event_utc = res.get("feed_regime_event_utc") or res.get("event_utc")

    if "feed_lag_ms_user_reported" in res and res["feed_lag_ms_user_reported"] is not None:
        lag_ms = res["feed_lag_ms_user_reported"]
    elif "reported_lag_ms" in res and res["reported_lag_ms"] is not None:
        lag_ms = res["reported_lag_ms"]
    else:
        lag_ms = None

    evidence = res.get("feed_regime_evidence")
    if not evidence and res.get("user_reported_event") and res.get("evidence_source") == "USER_REPORT":
        evidence = DEFAULT_FEED_REGIME_EVIDENCE
    conflicts = []
    if res.get("feed_regime") and res.get("regime") and res["feed_regime"] != res["regime"]:
        conflicts.append("regime")
    if res.get("feed_regime_event_utc") and res.get("event_utc") and res["feed_regime_event_utc"] != res["event_utc"]:
        conflicts.append("event_utc")
    if res.get("feed_lag_ms_user_reported") is not None and res.get("reported_lag_ms") is not None and res["feed_lag_ms_user_reported"] != res["reported_lag_ms"]:
        conflicts.append("reported_lag_ms")

    unified = {
        "schema_version": "t009-feed-regime-v1",
        "feed_regime": regime,
        "feed_regime_event_utc": event_utc,
        "feed_lag_ms_user_reported": lag_ms,
        "feed_regime_evidence": evidence,
        "official_main_feed_restored": None,
        "regime": regime,
        "event_utc": event_utc,
        "reported_lag_ms": lag_ms,
        "evidence_source": res.get("evidence_source") or ("USER_REPORT" if regime == FEED_REGIME_DELAYED_ONLY and evidence else "UNKNOWN"),
        "user_reported_event": res.get("user_reported_event") or evidence,
        "collector_measured": False,
        "status": res.get("status", "UNKNOWN"),
        "reason": res.get("reason") or ("USER_REPORTED_REGIME; OFFICIAL_MAIN_FEED_RESTORE_NOT_MEASURED"
            if evidence else "SOURCE_NOT_PRESENT; OFFICIAL_MAIN_FEED_RESTORE_NOT_MEASURED"),
        "healthy_ws_alone_proves_restore": False,
        "clock_alignment": res.get("clock_alignment", "UNALIGNED_LOCAL_OBSERVATION"),
        "feed_delay_assumption": res.get("feed_delay_assumption", "USER_REPORTED_500MS_NOT_INDEPENDENTLY_MEASURED"),
        "metadata_conflicts": conflicts,
        "evidence_complete": bool(
            regime != FEED_REGIME_UNKNOWN
            and _strict_utc_event_epoch(event_utc) is not None
            and isinstance(evidence, str) and bool(evidence.strip())
            and _finite_nonnegative_number(lag_ms)
        ),
    }
    if "reported_at_utc" in res:
        unified["reported_at_utc"] = res["reported_at_utc"]
    return unified


def _strict_utc_event_epoch(value: Any) -> Optional[float]:
    """Parse a complete, explicitly UTC ISO-8601 timestamp; reject date-less labels."""
    if not isinstance(value, str) or len(value) < 20:
        return None
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
        timestamp = parsed.timestamp()
    except (OverflowError, OSError, ValueError):
        return None
    if parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(parsed):
        return None
    return timestamp


def _finite_epoch(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        epoch = float(value)
    except (OverflowError, TypeError, ValueError):
        return None
    return epoch if math.isfinite(epoch) and epoch > 0 else None


def _finite_nonnegative_number(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        number = float(value)
    except (OverflowError, TypeError, ValueError):
        return False
    return math.isfinite(number) and number >= 0


def validate_records_feed_regime_consistency(
    records: List[Any],
    expected_regime: Optional[str] = None,
    expected_event_utc: Optional[str] = None,
) -> Tuple[bool, Optional[str]]:
    """
    Validate that records cannot bridge across different events or regimes.
    Unknown regime cannot be treated as pre-event normal feed.
    Data spanning across different events or regimes must split or STOP as TYPED_PERIOD_MISMATCH.
    """
    observed_regimes = set()
    observed_events = set()
    period_labels = set()
    missing: List[str] = []
    identities = set()

    if not records:
        return False, "UNKNOWN_PERIOD_EVIDENCE:EMPTY_RECORDS"

    for index, r in enumerate(records):
        if isinstance(r, dict):
            reg = r.get("feed_regime") or r.get("regime")
            ev = r.get("feed_regime_event_utc") or r.get("event_utc")
            clocks = {
                "evaluation_node_epoch": r.get("evaluation_node_epoch"),
                "receipt_node_epoch": r.get("receipt_node_epoch", r.get("received_epoch")),
                "query_start_clock": r.get("query_start_clock", r.get("fill_query_start_clock")),
                "query_end_clock": r.get("query_end_clock", r.get("fill_query_end_clock")),
                "durability_epoch": r.get("durability_epoch"),
                "valid_start_epoch": r.get("valid_start_epoch"),
            }
            conflicts = r.get("metadata_conflicts", [])
            run_id, source_identity = r.get("run_id"), r.get("source_identity")
        else:
            reg = getattr(r, "feed_regime", None) or getattr(r, "regime", None)
            ev = getattr(r, "feed_regime_event_utc", None) or getattr(r, "event_utc", None)
            clocks = {
                "evaluation_node_epoch": getattr(r, "evaluation_node_epoch", None),
                "receipt_node_epoch": getattr(r, "receipt_node_epoch", None),
                "query_start_clock": getattr(r, "fill_query_start_clock", None),
                "query_end_clock": getattr(r, "fill_query_end_clock", None),
                "durability_epoch": getattr(r, "durability_epoch", None),
                "valid_start_epoch": getattr(r, "valid_start_epoch", None),
            }
            conflicts = getattr(r, "metadata_conflicts", [])
            run_id, source_identity = getattr(r, "run_id", None), getattr(r, "source_identity", None)

        if conflicts:
            return False, f"UNKNOWN_PERIOD_EVIDENCE:METADATA_CONFLICT:{index}:{','.join(map(str, conflicts))}"
        if not reg or not ev:
            missing.append(f"record={index}:regime_or_event")
            continue
        if reg == FEED_REGIME_UNKNOWN:
            missing.append(f"record={index}:regime_unknown")
            continue
        if not run_id or not source_identity:
            missing.append(f"record={index}:run_or_source_identity")
        else:
            identities.add((run_id, source_identity))
        event_epoch = _strict_utc_event_epoch(ev)
        if event_epoch is None:
            missing.append(f"record={index}:event_not_full_utc_iso8601")
            continue
        observed_regimes.add(str(reg))
        observed_events.add(str(ev))

        # Evaluation rows use their evaluation start; footer/window evidence uses
        # its own post-fsync durability/valid-start clock.
        primary_clock = clocks["evaluation_node_epoch"]
        if primary_clock is None:
            primary_clock = clocks["durability_epoch"]
            if primary_clock is None:
                primary_clock = clocks["valid_start_epoch"]
            if primary_clock is None:
                primary_clock = clocks["query_start_clock"]
        evaluation_epoch = _finite_epoch(primary_clock)
        if evaluation_epoch is None:
            missing.append(f"record={index}:evaluation_node_epoch")
        else:
            actual_period = "POST_EVENT" if evaluation_epoch >= event_epoch else "PRE_EVENT"
            period_labels.add(actual_period)
            if reg == FEED_REGIME_DELAYED_ONLY and actual_period != "POST_EVENT":
                return False, f"{TYPED_PERIOD_MISMATCH}:record={index}:delayed_label_before_event"
            if reg == "NORMAL_FEED" and actual_period != "PRE_EVENT":
                return False, f"{TYPED_PERIOD_MISMATCH}:record={index}:normal_label_after_event"

        q_start, q_end = clocks["query_start_clock"], clocks["query_end_clock"]
        if (q_start is None) != (q_end is None):
            missing.append(f"record={index}:incomplete_query_interval")
        elif q_start is not None:
            q0, q1 = _finite_epoch(q_start), _finite_epoch(q_end)
            if q0 is None or q1 is None:
                missing.append(f"record={index}:invalid_query_clock")
            elif q1 < q0:
                return False, f"UNKNOWN_PERIOD_EVIDENCE:INVERTED_QUERY_INTERVAL:{index}"
            elif (q0 < event_epoch) != (q1 < event_epoch):
                return False, f"{TYPED_PERIOD_MISMATCH}:record={index}:query_interval_crosses_event"

        for clock_name in ("receipt_node_epoch", "durability_epoch"):
            clock_value = clocks[clock_name]
            if clock_value is None:
                continue
            clock_epoch = _finite_epoch(clock_value)
            if clock_epoch is None:
                missing.append(f"record={index}:invalid_{clock_name}")
            elif (clock_epoch >= event_epoch) != (evaluation_epoch is not None and evaluation_epoch >= event_epoch):
                return False, f"{TYPED_PERIOD_MISMATCH}:record={index}:{clock_name}_crosses_event"

    # Caller expectations constrain evidence; they never fill absent row fields.
    if expected_regime is not None and observed_regimes and observed_regimes != {expected_regime}:
        return False, f"{TYPED_PERIOD_MISMATCH}:expected_regime:{expected_regime}:observed={sorted(observed_regimes)}"
    if expected_event_utc is not None and observed_events and observed_events != {expected_event_utc}:
        return False, f"{TYPED_PERIOD_MISMATCH}:expected_event_utc:{expected_event_utc}:observed={sorted(observed_events)}"

    if len(observed_regimes) > 1:
        return False, f"{TYPED_PERIOD_MISMATCH}:mixed_regimes:{sorted(observed_regimes)}"
    if len(observed_events) > 1:
        return False, f"{TYPED_PERIOD_MISMATCH}:mixed_event_utc:{sorted(observed_events)}"
    if len(period_labels) > 1:
        return False, f"{TYPED_PERIOD_MISMATCH}:observed_epochs_cross_event:{sorted(period_labels)}"
    if len(identities) > 1:
        return False, f"{TYPED_PERIOD_MISMATCH}:mixed_run_or_source_identity"
    if missing:
        return False, "UNKNOWN_PERIOD_EVIDENCE:" + ";".join(missing)

    return True, None


class OrderDomainUnsupported(Exception):
    def __init__(self, reason: str, *, api_metadata_status: str = "API_METADATA_UNKNOWN"):
        super().__init__(reason)
        self.api_metadata_status = api_metadata_status


class OrderApiMetadataUnknown(ValueError):
    """API metadata was insufficient to finish the order-level cross-check."""
    pass


class OrderBadAbi(ValueError):
    """API payload or ABI decode failed."""
    pass


# Allowed RPC methods (read-only research subset)
ALLOWED_RPC_METHODS = {
    "eth_chainId",
    "eth_getBlockByNumber",
    "eth_getBlockByHash",
    "eth_getCode",
    "eth_call",
    "eth_getLogs",
    "eth_getTransactionReceipt",
    "debug_traceCall",
}

# Selectors
QUOTE_SELECTOR = "0x41d88d69"          # quote(bytes,bytes)
NONCE_BITMAP_SELECTOR = "0x4fe02b44"   # nonceBitmap(address,uint256)
BALANCE_OF_SELECTOR = "0x70a08231"     # balanceOf(address)
ALLOWANCE_SELECTOR = "0xdd62ed3e"      # allowance(address,address)

V3_SELECTORS = {
    "slot0": "0x3850c7bd",        # slot0()
    "liquidity": "0x1a686502",    # liquidity()
    "fee": "0xddca3f43",          # fee()
    "tickSpacing": "0xd0c93a7c",  # tickSpacing()
    "token0": "0x0dfe1681",       # token0()
    "token1": "0xd21220a7",       # token1()
}
FACTORY_SELECTOR = "0xc45a0155"       # factory()
TICK_BITMAP_SELECTOR = "0x5339c296"    # tickBitmap(int16)
TICKS_SELECTOR = "0xf30dba93"          # ticks(int24)


# ==============================================================================
# 1. Official Feed Guard & Network Safety
# ==============================================================================

def assert_no_forbidden_feed(url_or_endpoint: str) -> None:
    """Enforces strict official feed direct-connection ban."""
    if not url_or_endpoint:
        return
    lowered = url_or_endpoint.lower()
    if FORBIDDEN_FEED_HOST in lowered:
        raise PermissionError(
            f"OFFICIAL_FEED_DIRECT_CONNECT_FORBIDDEN: Connecting directly to {FORBIDDEN_FEED_HOST} "
            f"violates emergency feed ban. All feed data must come from local nitro (8548 WS / node logs)."
        )


def require_explicit_start_authorization(path: Path) -> None:
    """Require a separately provisioned authorization; P4 removal is not consent."""
    try:
        content = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise PermissionError(f"EXPLICIT_START_AUTHORIZATION_MISSING:{path}:{exc}") from exc
    if content != START_AUTHORIZATION_SENTINEL:
        raise PermissionError(f"EXPLICIT_START_AUTHORIZATION_INVALID:{path}")


# ==============================================================================
# 2. Pure Python Keccak-256 & ABI Encoders/Decoders
# ==============================================================================

RC_KECCAK = [
    0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000,
    0x000000000000808B, 0x0000000080000001, 0x8000000080008081, 0x8000000000008009,
    0x000000000000008A, 0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
    0x000000008000808B, 0x800000000000008B, 0x8000000000008089, 0x8000000000008003,
    0x8000000000008002, 0x8000000000000080, 0x000000000000800A, 0x800000008000000A,
    0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008,
]
ROTC_KECCAK = [
    [0, 36, 3, 41, 18],
    [1, 44, 10, 45, 2],
    [62, 6, 43, 15, 61],
    [28, 55, 25, 21, 56],
    [27, 20, 39, 8, 14],
]


def _rotl64(x: int, n: int) -> int:
    return ((x << (n % 64)) | (x >> (64 - (n % 64)))) & 0xFFFFFFFFFFFFFFFF


def _keccak_f1600(state: List[int]) -> None:
    lanes = [[state[x + 5 * y] for y in range(5)] for x in range(5)]
    for r in range(24):
        c = [lanes[x][0] ^ lanes[x][1] ^ lanes[x][2] ^ lanes[x][3] ^ lanes[x][4] for x in range(5)]
        d = [c[(x - 1) % 5] ^ _rotl64(c[(x + 1) % 5], 1) for x in range(5)]
        for x in range(5):
            for y in range(5):
                lanes[x][y] ^= d[x]
        b = [[0] * 5 for _ in range(5)]
        for x in range(5):
            for y in range(5):
                b[y][(2 * x + 3 * y) % 5] = _rotl64(lanes[x][y], ROTC_KECCAK[x][y])
        for x in range(5):
            for y in range(5):
                lanes[x][y] = b[x][y] ^ ((~b[(x + 1) % 5][y]) & b[(x + 2) % 5][y])
        lanes[0][0] ^= RC_KECCAK[r]
    for x in range(5):
        for y in range(5):
            state[x + 5 * y] = lanes[x][y]


def keccak256(data: bytes) -> bytes:
    """Standard Keccak-256 (EVM keccak)."""
    rate = 136
    padded = bytearray(data)
    padded.append(0x01)
    while len(padded) % rate != (rate - 1):
        padded.append(0x00)
    padded.append(0x80)

    state = [0] * 25
    for offset in range(0, len(padded), rate):
        block = padded[offset : offset + rate]
        for i in range(rate // 8):
            lane = int.from_bytes(block[i * 8 : (i + 1) * 8], "little")
            state[i] ^= lane
        _keccak_f1600(state)

    out = bytearray()
    for i in range(4):
        out.extend(state[i].to_bytes(8, "little"))
    return bytes(out)


def _typed_order_hash(info: tuple, signer: str, starting_base_fee: int, base_input: tuple,
                      base_outputs: list, cosigner_data: tuple) -> bytes:
    """Reproduce the UniswapX Dutch V3 struct hash used by the verified capture."""
    if _abi_encode is None or _eth_keccak is None:
        raise ValueError("ABI_VERIFIER_DEPENDENCY_MISSING: eth_abi/eth_utils unavailable")
    hash_curve = lambda curve: _eth_keccak(_abi_encode(
        ["bytes32", "uint256", "bytes32"],
        [_eth_keccak(EIP712_CURVE_TYPE), curve[0], _eth_keccak(b"".join(
            _abi_encode(["int256"], [amount]) for amount in curve[1]))]))
    info_hash = _eth_keccak(_abi_encode(
        ["bytes32", "address", "address", "uint256", "uint256", "address", "bytes32"],
        [_eth_keccak(EIP712_INFO_TYPE), *info[:5], _eth_keccak(info[5])]))
    input_hash = _eth_keccak(_abi_encode(
        ["bytes32", "address", "uint256", "bytes32", "uint256", "uint256"],
        [_eth_keccak(EIP712_INPUT_TYPE + EIP712_CURVE_TYPE), base_input[0], base_input[1],
         hash_curve(base_input[2]), base_input[3], base_input[4]]))
    output_hashes = []
    for output in base_outputs:
        output_hashes.append(_eth_keccak(_abi_encode(
            ["bytes32", "address", "uint256", "bytes32", "address", "uint256", "uint256"],
            [_eth_keccak(EIP712_OUTPUT_TYPE + EIP712_CURVE_TYPE), output[0], output[1],
             hash_curve(output[2]), output[3], output[4], output[5]])))
    outputs_hash = _eth_keccak(b"".join(output_hashes))
    type_hash = _eth_keccak(EIP712_ORDER_TYPE + EIP712_CURVE_TYPE + EIP712_INFO_TYPE +
                            EIP712_INPUT_TYPE + EIP712_OUTPUT_TYPE)
    return _eth_keccak(_abi_encode(
        ["bytes32", "bytes32", "address", "uint256", "bytes32", "bytes32"],
        [type_hash, info_hash, signer, starting_base_fee, input_hash, outputs_hash]))


def decode_and_verify_api_order(raw_order: Dict[str, Any]) -> OrderMetadata:
    """Decode only canonical, correctly hashed, correctly cosigned encodedOrder payloads."""
    if _abi_decode is None or _abi_encode is None or _EthAccount is None:
        raise RuntimeError("ABI_VERIFIER_DEPENDENCY_MISSING: strict order verification unavailable")
    try:
        api_chain_id = int(raw_order.get("chainId", -1))
    except (TypeError, ValueError) as exc:
        raise OrderBadAbi("ORDER_CHAIN_ID_MISSING_OR_MALFORMED") from exc
    if api_chain_id != CHAIN_ID_ROBINHOOD:
        raise OrderBadAbi("ORDER_CHAIN_ID_MISMATCH")
    encoded = raw_order.get("encodedOrder")
    api_hash = raw_order.get("orderHash")
    signature = raw_order.get("signature")
    if not isinstance(encoded, str) or not encoded.startswith("0x") or len(encoded) <= 2:
        raise OrderBadAbi("ENCODED_ORDER_MISSING_OR_MALFORMED")
    if not isinstance(api_hash, str) or len(api_hash) != 66 or not api_hash.startswith("0x"):
        raise OrderBadAbi("ORDER_HASH_MISSING_OR_MALFORMED")
    if not isinstance(signature, str) or not signature.startswith("0x"):
        raise OrderBadAbi("COSIGNATURE_MISSING_OR_MALFORMED")
    request_id = raw_order.get("requestId")
    try:
        if not isinstance(request_id, str):
            raise ValueError("missing")
        uuid.UUID(request_id)
    except (ValueError, AttributeError) as exc:
        raise OrderBadAbi("API_REQUEST_ID_MISSING_OR_INVALID") from exc
    try:
        raw = bytes.fromhex(encoded[2:])
        sig = bytes.fromhex(signature[2:])
    except ValueError as exc:
        raise OrderBadAbi("ORDER_HEX_ENCODING_INVALID") from exc
    if len(sig) not in (64, 65):
        raise OrderBadAbi(f"COSIGNATURE_WIDTH:{len(sig)}")
    try:
        decoded = _abi_decode([ORDER_ABI], raw, strict=True)[0]
    except Exception as exc:
        raise OrderBadAbi(f"ORDER_ABI_DECODE_FAILED:{type(exc).__name__}:{exc}") from exc
    try:
        canonical_raw = _abi_encode([ORDER_ABI], [decoded])
    except Exception as exc:
        raise OrderBadAbi(f"ORDER_ABI_CANONICAL_ENCODE_FAILED:{type(exc).__name__}:{exc}") from exc
    if canonical_raw != raw:
        raise OrderBadAbi("NONCANONICAL_ORDER_ABI")
    info, signer, starting_fee, base_input, base_outputs, cosigner_data, cosig = decoded
    try:
        reactor = normalize_address(info[0])
    except (TypeError, ValueError) as exc:
        raise OrderBadAbi("ORDER_REACTOR_ADDRESS_INVALID") from exc
    if reactor != REACTOR_ADDR:
        raise OrderBadAbi("REACTOR_MISMATCH")
    api_cosig = raw_order.get("cosignature")
    try:
        if api_cosig is not None and (not isinstance(api_cosig, str) or
                bytes.fromhex(api_cosig.removeprefix("0x")) != cosig):
            raise OrderBadAbi("API_COSIGNATURE_ENCODED_ORDER_MISMATCH")
    except ValueError as exc:
        if isinstance(exc, OrderBadAbi):
            raise
        raise OrderBadAbi("API_COSIGNATURE_HEX_INVALID") from exc
    try:
        computed = _typed_order_hash(info, signer, starting_fee, base_input, base_outputs, cosigner_data)
    except Exception as exc:
        raise OrderBadAbi(f"ORDER_HASH_COMPUTATION_FAILED:{type(exc).__name__}:{exc}") from exc
    if "0x" + computed.hex() != api_hash.lower():
        raise OrderBadAbi("EIP712_ORDER_HASH_MISMATCH")
    try:
        digest = _eth_keccak(computed + _abi_encode(["uint256"], [CHAIN_ID_ROBINHOOD]) +
                             _abi_encode([COSIGNER_ABI], [cosigner_data]))
    except Exception as exc:
        raise OrderBadAbi(f"COSIGNER_DIGEST_COMPUTATION_FAILED:{type(exc).__name__}:{exc}") from exc
    if len(cosig) not in (64, 65):
        raise OrderBadAbi(f"ENCODED_COSIGNATURE_WIDTH:{len(cosig)}")
    try:
        recovered = _EthAccount._recover_hash(digest, signature=cosig)
    except Exception as exc:
        raise OrderBadAbi(f"COSIGNER_RECOVERY_FAILED:{type(exc).__name__}:{exc}") from exc
    try:
        signer_recovered = normalize_address(recovered)
        signer_expected = normalize_address(signer)
    except (TypeError, ValueError) as exc:
        raise OrderBadAbi("COSIGNER_RECOVERY_ADDRESS_INVALID") from exc
    if signer_recovered != signer_expected:
        raise OrderBadAbi("COSIGNER_RECOVERY_MISMATCH")
    if len(base_outputs) != 1:
        raise OrderDomainUnsupported(f"MULTI_OUTPUT_UNSUPPORTED:{len(base_outputs)}")
    output = base_outputs[0]
    api_swapper = raw_order.get("swapper")
    try:
        if not isinstance(api_swapper, str) or normalize_address(api_swapper) != normalize_address(info[1]):
            raise OrderBadAbi("API_SWAPPER_ENCODED_ORDER_MISMATCH")
    except (TypeError, ValueError) as exc:
        if isinstance(exc, OrderBadAbi):
            raise
        raise OrderBadAbi("API_SWAPPER_MALFORMED") from exc
    try:
        if int(raw_order.get("nonce", -1)) != int(info[2]):
            raise OrderBadAbi("API_NONCE_ENCODED_ORDER_MISMATCH")
        api_input = raw_order["input"]
        api_outputs = raw_order["outputs"]
        if normalize_address(api_input["token"]) != normalize_address(base_input[0]) or int(api_input["startAmount"]) != int(base_input[1]):
            raise OrderBadAbi("API_INPUT_ENCODED_ORDER_MISMATCH")
        if len(api_outputs) != 1 or normalize_address(api_outputs[0]["token"]) != normalize_address(output[0]) or int(api_outputs[0]["startAmount"]) != int(output[1]):
            raise OrderBadAbi("API_OUTPUT_ENCODED_ORDER_MISMATCH")
        api_cosigner = raw_order["cosignerData"]
        if int(api_cosigner["decayStartBlock"]) != int(cosigner_data[0]) or normalize_address(api_cosigner["exclusiveFiller"]) != normalize_address(cosigner_data[1]) or int(api_cosigner["inputOverride"]) != int(cosigner_data[3]):
            raise OrderBadAbi("API_COSIGNER_DATA_ENCODED_ORDER_MISMATCH")
        if [int(v) for v in api_cosigner["outputOverrides"]] != [int(v) for v in cosigner_data[4]]:
            raise OrderBadAbi("API_COSIGNER_OUTPUTS_ENCODED_ORDER_MISMATCH")
    except (KeyError, TypeError, ValueError) as exc:
        if isinstance(exc, (OrderBadAbi, OrderApiMetadataUnknown)):
            raise
        raise OrderBadAbi(f"API_ORDER_FIELDS_INVALID:{type(exc).__name__}:{exc}") from exc
    return OrderMetadata(
        order_hash=api_hash.lower(), swapper=normalize_address(info[1]), nonce=int(info[2]),
        input_token=normalize_address(base_input[0]), input_amount=int(base_input[1]),
        output_token=normalize_address(output[0]), starting_base_fee=int(starting_fee),
        decay_start_block=int(cosigner_data[0]), deadline=int(info[3]),
        exclusive_filler=normalize_address(cosigner_data[1]), override_bps=int(cosigner_data[2]),
        cosigner_data=cosigner_data, base_input=base_input, base_output=output,
        first_seen_block=0, first_seen_epoch=time.time(),
    )


def normalize_address(addr: Optional[str]) -> str:
    if not addr:
        return NATIVE_TOKEN_ZERO
    clean = str(addr).lower().strip()
    if clean.startswith("0x"):
        clean = clean[2:]
    return f"0x{clean.rjust(40, '0')[-40:]}"


def decode_address_word(raw_hex: str) -> str:
    clean = raw_hex.lower()
    if clean.startswith("0x"):
        clean = clean[2:]
    if len(clean) != 64:
        raise ValueError(f"MALFORMED_ADDRESS_WORD_LENGTH: expected 64 hex chars, got {len(clean)}")
    high12 = clean[:24]
    if high12 != "0" * 24:
        raise ValueError(f"INVALID_ADDRESS_PADDING: high 12 bytes not zero ({high12})")
    return "0x" + clean[24:]


def decode_signed_int24(raw_hex: str) -> int:
    clean = raw_hex.lower()
    if clean.startswith("0x"):
        clean = clean[2:]
    if len(clean) != 64:
        raise ValueError(f"MALFORMED_INT24_WORD_LENGTH: expected 64 hex chars, got {len(clean)}")
    val_256 = int(clean, 16)
    sign_bit = (val_256 >> 23) & 1
    if sign_bit == 0:
        if (val_256 >> 23) != 0:
            raise ValueError(f"INVALID_INT24_PADDING: positive int24 has non-zero high bits (val={hex(val_256)})")
        signed_val = val_256
    else:
        expected_high = (1 << 233) - 1
        actual_high = val_256 >> 23
        if actual_high != expected_high:
            raise ValueError(f"INVALID_INT24_PADDING: negative int24 high bits not all 1 (val={hex(val_256)})")
        signed_val = val_256 - (1 << 256)
    if not (MIN_TICK <= signed_val <= MAX_TICK):
        raise ValueError(f"INT24_OUT_OF_BOUNDS: {signed_val}")
    return signed_val


def decode_uint(raw_hex: str, bit_width: int, min_val: int = 0, max_val: Optional[int] = None) -> int:
    clean = raw_hex.lower()
    if clean.startswith("0x"):
        clean = clean[2:]
    if len(clean) != 64:
        raise ValueError(f"MALFORMED_UINT_WORD_LENGTH: expected 64 hex chars, got {len(clean)}")
    val_256 = int(clean, 16)
    if (val_256 >> bit_width) != 0:
        raise ValueError(f"INVALID_UINT{bit_width}_PADDING: high bits non-zero (val={hex(val_256)})")
    if val_256 < min_val:
        raise ValueError(f"UINT{bit_width}_UNDERFLOW: {val_256} < {min_val}")
    if max_val is not None and val_256 > max_val:
        raise ValueError(f"UINT{bit_width}_OVERFLOW: {val_256} > {max_val}")
    return val_256


def decode_slot0_response(raw_hex: str) -> Tuple[int, int, int, int, int, int, bool]:
    clean = raw_hex.lower()
    if clean.startswith("0x"):
        clean = clean[2:]
    if len(clean) != 448:
        raise ValueError(f"MALFORMED_SLOT0_LENGTH: expected 448 hex chars (224 bytes), got {len(clean)}")

    sqrt_price_x96 = decode_uint(clean[0:64], 160, min_val=1)
    tick = decode_signed_int24(clean[64:128])
    obs_idx = decode_uint(clean[128:192], 16)
    obs_card = decode_uint(clean[192:256], 16, min_val=1)
    obs_card_next = decode_uint(clean[256:320], 16, min_val=1)
    fee_proto_word = int(clean[320:384], 16)
    if (fee_proto_word >> 8) != 0 or fee_proto_word > 255:
        raise ValueError(f"REJECT_NONSTANDARD_FORK_FEE_PROTOCOL: feeProtocol={fee_proto_word}")
    fee_protocol = fee_proto_word

    unlocked_word = int(clean[384:448], 16)
    if unlocked_word not in (0, 1):
        raise ValueError(f"INVALID_BOOL_VALUE: slot0 unlocked word must be 0 or 1, got {hex(unlocked_word)}")
    unlocked = (unlocked_word == 1)

    return sqrt_price_x96, tick, obs_idx, obs_card, obs_card_next, fee_protocol, unlocked


# ==============================================================================
# 3. Pure Integer UniswapV3 Math (TickMath, SqrtPriceMath, SwapMath)
# ==============================================================================

def _mul_shift_128(a: int, b: int) -> int:
    return (a * b) >> 128


def get_sqrt_ratio_at_tick(tick: int) -> int:
    if not (MIN_TICK <= tick <= MAX_TICK):
        raise ValueError(f"TICK_OUT_OF_BOUNDS: {tick}")
    abs_tick = abs(tick)
    ratio = int("fffcb933bd6fad37aa2d162d1a594001", 16) if (abs_tick & 0x1) != 0 else (1 << 128)
    if (abs_tick & 0x2) != 0: ratio = _mul_shift_128(ratio, int("fff97272373d413259a46990580e213a", 16))
    if (abs_tick & 0x4) != 0: ratio = _mul_shift_128(ratio, int("fff2e50f5f656932ef12357cf3c7fdcc", 16))
    if (abs_tick & 0x8) != 0: ratio = _mul_shift_128(ratio, int("ffe5caca7e10e4e61c3624eaa0941cd0", 16))
    if (abs_tick & 0x10) != 0: ratio = _mul_shift_128(ratio, int("ffcb9843d60f6159c9db58835c926644", 16))
    if (abs_tick & 0x20) != 0: ratio = _mul_shift_128(ratio, int("ff973b41fa98c081472e6896dfb254c0", 16))
    if (abs_tick & 0x40) != 0: ratio = _mul_shift_128(ratio, int("ff2ea16466c96a3843ec78b326b52861", 16))
    if (abs_tick & 0x80) != 0: ratio = _mul_shift_128(ratio, int("fe5dee046a99a2a811c461f1969c3053", 16))
    if (abs_tick & 0x100) != 0: ratio = _mul_shift_128(ratio, int("fcbe86c7900a88aedcffc83b479aa3a4", 16))
    if (abs_tick & 0x200) != 0: ratio = _mul_shift_128(ratio, int("f987a7253ac413176f2b074cf7815e54", 16))
    if (abs_tick & 0x400) != 0: ratio = _mul_shift_128(ratio, int("f3392b0822b70005940c7a398e4b70f3", 16))
    if (abs_tick & 0x800) != 0: ratio = _mul_shift_128(ratio, int("e7159475a2c29b7443b29c7fa6e889d9", 16))
    if (abs_tick & 0x1000) != 0: ratio = _mul_shift_128(ratio, int("d097f3bdfd2022b8845ad8f792aa5825", 16))
    if (abs_tick & 0x2000) != 0: ratio = _mul_shift_128(ratio, int("a9f746462d870fdf8a65dc1f90e061e5", 16))
    if (abs_tick & 0x4000) != 0: ratio = _mul_shift_128(ratio, int("70d869a156d2a1b890bb3df62baf32f7", 16))
    if (abs_tick & 0x8000) != 0: ratio = _mul_shift_128(ratio, int("31be135f97d08fd981231505542fcfa6", 16))
    if (abs_tick & 0x10000) != 0: ratio = _mul_shift_128(ratio, int("9aa508b5b7a84e1c677de54f3e99bc9", 16))
    if (abs_tick & 0x20000) != 0: ratio = _mul_shift_128(ratio, int("5d6af8dedb81196699c329225ee604", 16))
    if (abs_tick & 0x40000) != 0: ratio = _mul_shift_128(ratio, int("2216e584f5fa1ea926041bedfe98", 16))
    if (abs_tick & 0x80000) != 0: ratio = _mul_shift_128(ratio, int("48a170391f7dc42444e8fa2", 16))

    if tick > 0:
        ratio = ((1 << 256) - 1) // ratio
    round_up = 1 if (ratio & ((1 << 32) - 1)) > 0 else 0
    return (ratio >> 32) + round_up


def get_amount0_delta(sqrt_ratio_a: int, sqrt_ratio_b: int, liquidity: int, round_up: bool) -> int:
    if sqrt_ratio_a > sqrt_ratio_b:
        sqrt_ratio_a, sqrt_ratio_b = sqrt_ratio_b, sqrt_ratio_a
    numerator1 = liquidity << 96
    numerator2 = sqrt_ratio_b - sqrt_ratio_a
    if sqrt_ratio_a <= 0:
        raise ValueError("SQRT_RATIO_MUST_BE_POSITIVE")
    if round_up:
        numerator = numerator1 * numerator2
        denom = sqrt_ratio_b * sqrt_ratio_a
        return (numerator + denom - 1) // denom
    else:
        return (numerator1 * numerator2 // sqrt_ratio_b) // sqrt_ratio_a


def get_amount1_delta(sqrt_ratio_a: int, sqrt_ratio_b: int, liquidity: int, round_up: bool) -> int:
    if sqrt_ratio_a > sqrt_ratio_b:
        sqrt_ratio_a, sqrt_ratio_b = sqrt_ratio_b, sqrt_ratio_a
    numerator = liquidity * (sqrt_ratio_b - sqrt_ratio_a)
    if round_up:
        return (numerator + Q96 - 1) // Q96
    else:
        return numerator // Q96


def get_next_sqrt_price_from_input(
    sqrt_price: int,
    liquidity: int,
    amount_in: int,
    zero_for_one: bool,
) -> int:
    if amount_in == 0:
        return sqrt_price
    if liquidity <= 0:
        raise ValueError("LIQUIDITY_MUST_BE_POSITIVE")
    if zero_for_one:
        numerator1 = liquidity << 96
        product = amount_in * sqrt_price
        denominator = numerator1 + product
        return (numerator1 * sqrt_price + denominator - 1) // denominator
    else:
        quotient = (amount_in << 96) // liquidity
        return sqrt_price + quotient


def compute_swap_step(
    sqrt_ratio_current: int,
    sqrt_ratio_target: int,
    liquidity: int,
    amount_remaining: int,
    fee_pips: int,
) -> Tuple[int, int, int, int]:
    """
    Computes a single swap step.
    Returns: (sqrt_ratio_next, amount_in, amount_out, fee_amount)
    """
    zero_for_one = sqrt_ratio_current >= sqrt_ratio_target
    exact_in = amount_remaining >= 0

    if exact_in:
        amount_remaining_less_fee = (amount_remaining * (1_000_000 - fee_pips)) // 1_000_000
        amount_in = (
            get_amount0_delta(sqrt_ratio_target, sqrt_ratio_current, liquidity, True)
            if zero_for_one
            else get_amount1_delta(sqrt_ratio_current, sqrt_ratio_target, liquidity, True)
        )
        if amount_remaining_less_fee >= amount_in:
            sqrt_ratio_next = sqrt_ratio_target
        else:
            sqrt_ratio_next = get_next_sqrt_price_from_input(
                sqrt_ratio_current, liquidity, amount_remaining_less_fee, zero_for_one
            )
    else:
        raise NotImplementedError("ExactOutput not required for forward evaluation")

    max_target = sqrt_ratio_target == sqrt_ratio_next

    if zero_for_one:
        amount_in = (
            amount_in if (max_target and exact_in)
            else get_amount0_delta(sqrt_ratio_next, sqrt_ratio_current, liquidity, True)
        )
        amount_out = get_amount1_delta(sqrt_ratio_next, sqrt_ratio_current, liquidity, False)
    else:
        amount_in = (
            amount_in if (max_target and exact_in)
            else get_amount1_delta(sqrt_ratio_current, sqrt_ratio_next, liquidity, True)
        )
        amount_out = get_amount0_delta(sqrt_ratio_next, sqrt_ratio_current, liquidity, False)

    if exact_in and sqrt_ratio_next != sqrt_ratio_target:
        fee_amount = amount_remaining - amount_in
    else:
        fee_amount = (amount_in * fee_pips + (1_000_000 - fee_pips) - 1) // (1_000_000 - fee_pips)

    return sqrt_ratio_next, amount_in, amount_out, fee_amount


def _sol_div(a: int, b: int) -> int:
    q = abs(a) // abs(b)
    return q if (a >= 0) == (b >= 0) else -q


def _sol_mod(a: int, b: int) -> int:
    return a - _sol_div(a, b) * b


def compress_tick(tick: int, spacing: int) -> int:
    c = _sol_div(tick, spacing)
    if tick < 0 and _sol_mod(tick, spacing) != 0:
        c -= 1
    return c


def tick_position(compressed: int) -> Tuple[int, int]:
    word_pos = compressed >> 8
    bit_pos = compressed & 0xFF
    return word_pos, bit_pos


def next_initialized_tick_within_one_word(
    bitmap: int, tick: int, spacing: int, lte: bool
) -> Tuple[int, bool]:
    compressed = compress_tick(tick, spacing)
    if lte:
        word_pos, bit_pos = tick_position(compressed)
        mask = ((1 << bit_pos) - 1) | (1 << bit_pos)
        masked = bitmap & mask
        initialized = (masked != 0)
        if initialized:
            msb = masked.bit_length() - 1
            nxt = (compressed - (bit_pos - msb)) * spacing
        else:
            nxt = (compressed - bit_pos) * spacing
    else:
        c_next = compressed + 1
        word_pos, bit_pos = tick_position(c_next)
        mask = (~((1 << bit_pos) - 1)) & ((1 << 256) - 1)
        masked = bitmap & mask
        initialized = (masked != 0)
        if initialized:
            lsb = (masked & -masked).bit_length() - 1
            nxt = (c_next + (lsb - bit_pos)) * spacing
        else:
            nxt = (c_next + (255 - bit_pos)) * spacing
    return nxt, initialized


def encode_int16(val: int) -> str:
    if _abi_encode is not None:
        return _abi_encode(["int16"], [val]).hex()
    return f"{(val & ((1 << 256) - 1)):064x}"


def encode_int24(val: int) -> str:
    if _abi_encode is not None:
        return _abi_encode(["int24"], [val]).hex()
    return f"{(val & ((1 << 256) - 1)):064x}"


def decode_ticks_liquidity_net(tick_raw: str) -> int:
    if not isinstance(tick_raw, str) or not tick_raw.startswith("0x"):
        raise ValueError(f"INVALID_TICK_RAW_HEX:{tick_raw!r}")
    raw = bytes.fromhex(tick_raw[2:])
    if len(raw) != 8 * 32:
        raise ValueError(f"TICK_GETTER_WORD_COUNT:{len(raw) // 32}")
    word = int.from_bytes(raw[32:64], "big")
    sign = (word >> 127) & 1
    if sign and (word >> 128) != (1 << 128) - 1:
        raise ValueError("TICK_LIQUIDITY_NET_SIGN_EXTENSION_INVALID")
    if not sign and (word >> 128) != 0:
        raise ValueError("TICK_LIQUIDITY_NET_SIGN_EXTENSION_INVALID")
    low_128 = word & ((1 << 128) - 1)
    return low_128 - (1 << 128) if sign else low_128


# ==============================================================================
# 4. Pool Catalog & Bounded Quotes (Single-Hop & Two-Hop)
# ==============================================================================

@dataclass
class PoolState:
    pool_address: str
    token0: str
    token1: str
    fee_pips: int
    tick_spacing: int
    sqrt_price: int
    current_tick: int
    liquidity: int
    unlocked: bool
    ticks_net: Dict[int, int] = field(default_factory=dict)
    tick_bitmap: Dict[int, int] = field(default_factory=dict)
    block_hash: Optional[str] = None
    preload_failure_reason: Optional[str] = None


@dataclass
class QuoteResult:
    route_type: str  # "SINGLE_HOP" or "TWO_HOP"
    path_tokens: List[str]
    pools: List[str]
    amount_in: int
    _amount_out: int
    total_fee_estimate: int
    crossed_tick: bool = False
    typed_failure_reason: Optional[str] = None
    hops: int = 1

    @property
    def amount_out(self) -> Optional[int]:
        if self.typed_failure_reason is not None:
            return None
        return self._amount_out

    @property
    def status(self) -> str:
        return "SUCCESS" if self.typed_failure_reason is None else "REJECTED"

    @property
    def missing_reason(self) -> Optional[str]:
        return self.typed_failure_reason

    @property
    def failure_reason(self) -> Optional[str]:
        return self.typed_failure_reason


class CatalogProvider:
    """Provides pool lookup across injected or loaded explicit standard V3 pools."""
    def __init__(self, catalog_path: Optional[Path] = None):
        self.catalog_path = catalog_path
        self.pools_by_address: Dict[str, Dict[str, Any]] = {}
        self.pools_by_pair: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
        if catalog_path and catalog_path.exists():
            self._load()

    def _load(self) -> None:
        raw = json.loads(self.catalog_path.read_text(encoding="utf-8"))
        pools = raw if isinstance(raw, list) else raw.get("pools", [])
        if isinstance(pools, dict):
            pools = list(pools.values())

        for p in pools:
            if not isinstance(p, dict):
                continue
            addr_raw = p.get("address") or p.get("pool")
            t0_raw = p.get("token0")
            t1_raw = p.get("token1")
            if not all(isinstance(v, str) and len(v) == 42 and v.startswith("0x") for v in (addr_raw, t0_raw, t1_raw, p.get("factory"))):
                continue
            addr = normalize_address(addr_raw)
            t0 = normalize_address(t0_raw)
            t1 = normalize_address(t1_raw)
            fee = p.get("fee")
            spacing = p.get("tickSpacing") or p.get("tick_spacing")
            factory = p.get("factory")
            if not (fee is not None and factory and p.get("is_v3") is True and p.get("venue") == "uniswap_v3"):
                continue
            item = {
                "address": addr,
                "token0": t0,
                "token1": t1,
                "fee": int(fee),
                "tick_spacing": int(spacing) if spacing is not None else None,
                "factory": normalize_address(factory),
                "raw": p,
            }
            self.pools_by_address[addr] = item
            pair_key = tuple(sorted([t0, t1]))
            if pair_key not in self.pools_by_pair:
                self.pools_by_pair[pair_key] = []
            self.pools_by_pair[pair_key].append(item)

    def find_direct_pools(self, token_a: str, token_b: str) -> List[Dict[str, Any]]:
        pair_key = tuple(sorted([normalize_address(token_a), normalize_address(token_b)]))
        return self.pools_by_pair.get(pair_key, [])

    def find_two_hop_candidates(self, token_in: str, token_out: str) -> List[Tuple[Dict[str, Any], Dict[str, Any], str]]:
        t_in = normalize_address(token_in)
        t_out = normalize_address(token_out)
        results = []
        intermediates = [
            WETH_ADDR,
            normalize_address("0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48"),  # USDC
            normalize_address("0xdac17f958d2ee523a2206206994597c13d831ec7"),  # USDT
        ]
        for mid in intermediates:
            if mid == t_in or mid == t_out:
                continue
            pools_leg1 = self.find_direct_pools(t_in, mid)
            pools_leg2 = self.find_direct_pools(mid, t_out)
            for p1 in pools_leg1:
                for p2 in pools_leg2:
                    if p1["address"] != p2["address"]:
                        results.append((p1, p2, mid))
        return results


def quote_single_hop_bounded(
    pool: PoolState,
    token_in: str,
    token_out: str,
    amount_in: int,
    max_steps: int = 64,
) -> QuoteResult:
    t_in = normalize_address(token_in)
    t_out = normalize_address(token_out)
    t0 = normalize_address(pool.token0)
    t1 = normalize_address(pool.token1)

    if (t_in, t_out) != (t0, t1) and (t_in, t_out) != (t1, t0):
        return QuoteResult("SINGLE_HOP", [t_in, t_out], [pool.pool_address], amount_in, 0, 0,
                           typed_failure_reason="TOKEN_PAIR_MISMATCH", hops=1)

    preload_failure = getattr(pool, "preload_failure_reason", None)
    if preload_failure:
        return QuoteResult("SINGLE_HOP", [t_in, t_out], [pool.pool_address], amount_in, 0, 0,
                           typed_failure_reason=preload_failure, hops=1)

    if amount_in <= 0:
        return QuoteResult("SINGLE_HOP", [t_in, t_out], [pool.pool_address], amount_in, 0, 0,
                           typed_failure_reason="INVALID_INPUT_AMOUNT", hops=1)

    zero_for_one = (t_in == t0)

    if not pool.unlocked:
        return QuoteResult("SINGLE_HOP", [t_in, t_out], [pool.pool_address], amount_in, 0, 0,
                           typed_failure_reason="SLOT0_LOCKED_OR_INVALID", hops=1)
    if pool.liquidity <= 0:
        return QuoteResult("SINGLE_HOP", [t_in, t_out], [pool.pool_address], amount_in, 0, 0,
                           typed_failure_reason="ZERO_LIQUIDITY", hops=1)
    if pool.sqrt_price <= 0:
        return QuoteResult("SINGLE_HOP", [t_in, t_out], [pool.pool_address], amount_in, 0, 0,
                           typed_failure_reason="ZERO_LIQUIDITY_OR_PRICE", hops=1)

    spacing = pool.tick_spacing
    if spacing <= 0:
        return QuoteResult("SINGLE_HOP", [t_in, t_out], [pool.pool_address], amount_in, 0, 0,
                           typed_failure_reason="INVALID_TICK_SPACING", hops=1)

    # Initialize exact multi-tick swap state
    sqrt_price_current = pool.sqrt_price
    current_tick = pool.current_tick
    current_liquidity = pool.liquidity
    amount_remaining = amount_in
    amount_out_total = 0
    total_fee_estimate = 0
    ticks_crossed = False
    steps = 0

    price_limit = MIN_SQRT_RATIO + 1 if zero_for_one else MAX_SQRT_RATIO - 1

    while amount_remaining > 0 and sqrt_price_current != price_limit:
        steps += 1
        if steps > max_steps:
            return QuoteResult(
                route_type="SINGLE_HOP",
                path_tokens=[t_in, t_out],
                pools=[pool.pool_address],
                amount_in=amount_in - amount_remaining,
                _amount_out=0,
                total_fee_estimate=total_fee_estimate,
                crossed_tick=ticks_crossed,
                typed_failure_reason="BUDGET_EXHAUSTED",
                hops=1,
            )

        compressed = compress_tick(current_tick, spacing)
        cur_target_c = compressed if zero_for_one else (compressed + 1)
        word_pos = cur_target_c >> 8
        has_bitmap = (word_pos in pool.tick_bitmap)
        if has_bitmap:
            bm = pool.tick_bitmap[word_pos]
            next_tick, step_initialized = next_initialized_tick_within_one_word(
                bm, current_tick, spacing, zero_for_one
            )
        else:
            lower = (current_tick // spacing) * spacing
            upper = lower + spacing
            if zero_for_one:
                next_tick = lower if sqrt_price_current > get_sqrt_ratio_at_tick(lower) else (lower - spacing)
            else:
                next_tick = upper if sqrt_price_current < get_sqrt_ratio_at_tick(upper) else (upper + spacing)
            step_initialized = False

        if next_tick < MIN_TICK:
            next_tick = MIN_TICK
            step_initialized = False
        elif next_tick > MAX_TICK:
            next_tick = MAX_TICK
            step_initialized = False

        target_sqrt = get_sqrt_ratio_at_tick(next_tick)
        step_target = max(target_sqrt, price_limit) if zero_for_one else min(target_sqrt, price_limit)

        if current_liquidity <= 0:
            if step_target == target_sqrt and step_initialized:
                if next_tick not in pool.ticks_net:
                    return QuoteResult(
                        route_type="SINGLE_HOP",
                        path_tokens=[t_in, t_out],
                        pools=[pool.pool_address],
                        amount_in=amount_in - amount_remaining,
                        _amount_out=0,
                        total_fee_estimate=total_fee_estimate,
                        crossed_tick=True,
                        typed_failure_reason="INSUFFICIENT_TICK_NET_DATA",
                        hops=1,
                    )
                net = pool.ticks_net[next_tick]
                current_liquidity = (current_liquidity - net) if zero_for_one else (current_liquidity + net)
                current_tick = (next_tick - 1) if zero_for_one else next_tick
                sqrt_price_current = target_sqrt
                ticks_crossed = True
                continue
            else:
                return QuoteResult(
                    route_type="SINGLE_HOP",
                    path_tokens=[t_in, t_out],
                    pools=[pool.pool_address],
                    amount_in=amount_in - amount_remaining,
                    _amount_out=0,
                    total_fee_estimate=total_fee_estimate,
                    crossed_tick=ticks_crossed,
                    typed_failure_reason="ZERO_LIQUIDITY",
                    hops=1,
                )

        try:
            sqrt_price_next, in_used, out_amt, fee_amt = compute_swap_step(
                sqrt_price_current, step_target, current_liquidity, amount_remaining, pool.fee_pips
            )
        except Exception as e:
            return QuoteResult(
                route_type="SINGLE_HOP",
                path_tokens=[t_in, t_out],
                pools=[pool.pool_address],
                amount_in=amount_in - amount_remaining,
                _amount_out=0,
                total_fee_estimate=total_fee_estimate,
                crossed_tick=ticks_crossed,
                typed_failure_reason=f"SWAP_STEP_ERROR: {str(e)}",
                hops=1,
            )

        amount_remaining -= (in_used + fee_amt)
        amount_out_total += out_amt
        total_fee_estimate += fee_amt
        sqrt_price_current = sqrt_price_next

        if sqrt_price_next == target_sqrt:
            if not has_bitmap:
                return QuoteResult(
                    route_type="SINGLE_HOP",
                    path_tokens=[t_in, t_out],
                    pools=[pool.pool_address],
                    amount_in=amount_in - amount_remaining,
                    _amount_out=0,
                    total_fee_estimate=total_fee_estimate,
                    crossed_tick=True,
                    typed_failure_reason="INSUFFICIENT_TICK_NET_DATA",
                    hops=1,
                )
            if step_initialized:
                if next_tick not in pool.ticks_net:
                    return QuoteResult(
                        route_type="SINGLE_HOP",
                        path_tokens=[t_in, t_out],
                        pools=[pool.pool_address],
                        amount_in=amount_in - amount_remaining,
                        _amount_out=0,
                        total_fee_estimate=total_fee_estimate,
                        crossed_tick=True,
                        typed_failure_reason="INSUFFICIENT_TICK_NET_DATA",
                        hops=1,
                    )
                net = pool.ticks_net[next_tick]
                current_liquidity = (current_liquidity - net) if zero_for_one else (current_liquidity + net)
                current_tick = (next_tick - 1) if zero_for_one else next_tick
                ticks_crossed = True
                if current_liquidity < 0:
                    return QuoteResult(
                        route_type="SINGLE_HOP",
                        path_tokens=[t_in, t_out],
                        pools=[pool.pool_address],
                        amount_in=amount_in - amount_remaining,
                        _amount_out=0,
                        total_fee_estimate=total_fee_estimate,
                        crossed_tick=True,
                        typed_failure_reason="NEGATIVE_LIQUIDITY_AFTER_CROSS",
                        hops=1,
                    )
            else:
                current_tick = (next_tick - 1) if zero_for_one else next_tick
        elif sqrt_price_current != step_target:
            pass

    if amount_remaining > 0:
        return QuoteResult(
            route_type="SINGLE_HOP",
            path_tokens=[t_in, t_out],
            pools=[pool.pool_address],
            amount_in=amount_in - amount_remaining,
            _amount_out=0,
            total_fee_estimate=total_fee_estimate,
            crossed_tick=ticks_crossed,
            typed_failure_reason="PARTIAL_INPUT_QUOTE",
            hops=1,
        )

    return QuoteResult(
        route_type="SINGLE_HOP",
        path_tokens=[t_in, t_out],
        pools=[pool.pool_address],
        amount_in=amount_in,
        _amount_out=amount_out_total,
        total_fee_estimate=total_fee_estimate,
        crossed_tick=ticks_crossed,
        typed_failure_reason=None,
        hops=1,
    )



def quote_two_hop_bounded(
    pool1: PoolState,
    pool2: PoolState,
    mid_token: str,
    token_in: str,
    token_out: str,
    amount_in: int,
) -> QuoteResult:
    leg1 = quote_single_hop_bounded(pool1, token_in, mid_token, amount_in)
    if leg1.typed_failure_reason or leg1.amount_out is None or leg1.amount_out <= 0:
        return QuoteResult(
            route_type="TWO_HOP",
            path_tokens=[normalize_address(token_in), normalize_address(mid_token), normalize_address(token_out)],
            pools=[pool1.pool_address, pool2.pool_address],
            amount_in=amount_in,
            _amount_out=0,
            total_fee_estimate=leg1.total_fee_estimate,
            typed_failure_reason=f"LEG1_FAILED: {leg1.typed_failure_reason}",
            hops=2,
        )

    leg2 = quote_single_hop_bounded(pool2, mid_token, token_out, leg1.amount_out)
    if leg2.typed_failure_reason or leg2.amount_out is None or leg2.amount_out <= 0:
        return QuoteResult(
            route_type="TWO_HOP",
            path_tokens=[normalize_address(token_in), normalize_address(mid_token), normalize_address(token_out)],
            pools=[pool1.pool_address, pool2.pool_address],
            amount_in=amount_in,
            _amount_out=0,
            total_fee_estimate=leg1.total_fee_estimate + leg2.total_fee_estimate,
            typed_failure_reason=f"LEG2_FAILED: {leg2.typed_failure_reason}",
            hops=2,
        )

    return QuoteResult(
        route_type="TWO_HOP",
        path_tokens=[normalize_address(token_in), normalize_address(mid_token), normalize_address(token_out)],
        pools=[pool1.pool_address, pool2.pool_address],
        amount_in=amount_in,
        _amount_out=leg2.amount_out,
        total_fee_estimate=leg1.total_fee_estimate + leg2.total_fee_estimate,
        crossed_tick=(leg1.crossed_tick or leg2.crossed_tick),
        typed_failure_reason=None,
        hops=2,
    )



# ==============================================================================
# 5. Dutch V3 Decay Math & Exclusivity (No Mocking)
# ==============================================================================

def locate_curve_position(rel_blocks: List[int], rel_amounts: List[int], block_delta: int) -> Tuple[int, int, int, int]:
    if not rel_blocks:
        return (0, 0, 0, 0)
    if block_delta <= rel_blocks[0]:
        return (0, rel_blocks[0], 0, rel_amounts[0])
    for i in range(1, len(rel_blocks)):
        if block_delta <= rel_blocks[i]:
            return (rel_blocks[i - 1], rel_blocks[i], rel_amounts[i - 1], rel_amounts[i])
    return (rel_blocks[-1], rel_blocks[-1], rel_amounts[-1], rel_amounts[-1])


def unpack_curve_blocks(curve: Tuple[int, List[int]]) -> List[int]:
    packed, amounts = curve
    if len(amounts) > 16:
        raise ValueError("INVALID_DECAY_CURVE_LENGTH")
    blocks = [(int(packed) >> (16 * i)) & 0xFFFF for i in range(len(amounts))]
    if any(blocks[i] >= blocks[i + 1] for i in range(len(blocks) - 1)):
        raise ValueError("INVALID_DECAY_CURVE_BLOCK_ORDER")
    return blocks


def _curve_delta(start_point: int, end_point: int, current: int,
                 start_amount: int, end_amount: int, favor_input: bool) -> int:
    if current >= end_point:
        return end_amount
    elapsed = current - start_point
    duration = end_point - start_point
    diff = abs(end_amount - start_amount)
    numerator = diff * elapsed
    floor_value, remainder = divmod(numerator, duration)
    # Solidity rounds against the swapper on opposite signs for input/output.
    if favor_input:
        step = (floor_value + (1 if remainder else 0)) if end_amount >= start_amount else floor_value
    else:
        step = floor_value if end_amount >= start_amount else floor_value + (1 if remainder else 0)
    return start_amount + (step if end_amount >= start_amount else -step)


def _decayed_amount(start_amount: int, min_amount: int, max_amount: int,
                    curve: Tuple[int, List[int]], decay_start: int, block: int,
                    favor_input: bool) -> int:
    packed_blocks, relative_amounts = curve
    if decay_start >= block or not relative_amounts:
        return min(max(int(start_amount), int(min_amount)), int(max_amount))
    blocks = unpack_curve_blocks(curve)
    delta = min(int(block) - int(decay_start), 65535)
    left, right, rel_left, rel_right = locate_curve_position(blocks, [int(v) for v in relative_amounts], delta)
    curve_delta = _curve_delta(left, right, delta, rel_left, rel_right, favor_input)
    return min(max(int(start_amount) - curve_delta, int(min_amount)), int(max_amount))


def _gas_adjustment(adjustment: int, gas_delta_wei: int) -> int:
    numerator = int(adjustment) * abs(int(gas_delta_wei))
    quotient, remainder = divmod(numerator, 1_000_000_000)
    # Reactor rounds the adjustment down for basefee increases and up for decreases.
    amount = quotient + (1 if gas_delta_wei < 0 and remainder else 0)
    return amount if gas_delta_wei >= 0 else -amount


def v3_linear_output_decay(start_point: int, end_point: int, current_point: int, start_amount: int, end_amount: int) -> int:
    if current_point >= end_point or end_point == start_point:
        return end_amount
    if current_point <= start_point:
        return start_amount
    delta = current_point - start_point
    span = end_point - start_point
    return start_amount + ((delta * (end_amount - start_amount)) // span)


def compute_exact_required_output(
    cosigner_data: Tuple[int, str, int, int, List[int]],
    base_input: Tuple[str, int, Tuple[int, List[int]], int, int],
    base_output: Tuple[str, int, Tuple[int, List[int]], str, int, int],
    starting_base_fee: int,
    head_number: int,
    head_base_fee: int,
    filler_address: str,
) -> Dict[str, Any]:
    decay_start_block, exclusive_filler, override_bps, cosigner_inp, cosigner_outs = cosigner_data
    token_in, start_amount_in, curve_in, max_amount_in, input_adj = base_input
    token_out, start_amount_out, curve_out, recipient, min_amount_out, output_adj = base_output

    if cosigner_inp:
        if int(cosigner_inp) > int(start_amount_in):
            raise ValueError("COSIGNER_INPUT_OVERRIDE_EXCEEDS_START_AMOUNT")
        start_amount_in = int(cosigner_inp)
    if cosigner_outs:
        if len(cosigner_outs) != 1:
            raise ValueError("COSIGNER_OUTPUT_OVERRIDE_COUNT_MISMATCH")
        if int(cosigner_outs[0]) and int(cosigner_outs[0]) < int(start_amount_out):
            raise ValueError("COSIGNER_OUTPUT_OVERRIDE_BELOW_START_AMOUNT")
        if int(cosigner_outs[0]):
            start_amount_out = int(cosigner_outs[0])

    filler_norm = normalize_address(filler_address)
    exclusive_norm = normalize_address(exclusive_filler)

    is_exclusive_period = head_number <= decay_start_block
    has_override = override_bps > 0
    is_exclusive_filler = (filler_norm == exclusive_norm and exclusive_norm != NATIVE_TOKEN_ZERO)

    is_exclusive_blocked = False
    exclusivity_status = "HAS_FILLING_RIGHTS_NO_OVERRIDE"

    if is_exclusive_period:
        if is_exclusive_filler:
            exclusivity_status = "EXCLUSIVE_ACTIVE_EXCLUSIVE_FILLER"
        elif has_override:
            exclusivity_status = "EXCLUSIVE_ACTIVE_OVERRIDDEN"
        else:
            is_exclusive_blocked = True
            exclusivity_status = "EXCLUSIVE_BLOCKED_STRICT_0_OVERRIDE"
    else:
        exclusivity_status = "HAS_FILLING_RIGHTS_NO_OVERRIDE"

    if is_exclusive_blocked:
        return {
            "required_output_raw": 0,
            "is_exclusive_blocked": True,
            "exclusivity_status": exclusivity_status,
            "gas_adjustment_status": "SKIPPED_BLOCKED",
        }

    # Apply source-verified basefee adjustment to the output's start amount,
    # then evaluate the packed uint16-block decay curve.
    gas_delta = int(head_base_fee) - int(starting_base_fee)
    if output_adj:
        start_amount_out = max(int(min_amount_out), int(start_amount_out) - _gas_adjustment(output_adj, gas_delta))
    decayed_output = _decayed_amount(start_amount_out, int(min_amount_out), (1 << 256) - 1,
                                     curve_out, decay_start_block, head_number, False)

    # Exclusivity override surcharge
    if is_exclusive_period and has_override and exclusive_norm != NATIVE_TOKEN_ZERO and not is_exclusive_filler:
        decayed_output = (decayed_output * (10000 + override_bps) + 9999) // 10000

    has_nonzero_gas_adj = (input_adj != 0 or output_adj != 0)
    gas_adj_status = "APPLIED" if has_nonzero_gas_adj else "ZERO_ADJUSTMENT"

    return {
        "required_output_raw": max(0, decayed_output),
        "is_exclusive_blocked": False,
        "exclusivity_status": exclusivity_status,
        "gas_adjustment_status": gas_adj_status,
    }


def compute_exact_input_amount(base_input: Tuple[str, int, Tuple[int, List[int]], int, int],
                               decay_start_block: int, starting_base_fee: int, head_number: int,
                               head_base_fee: int, cosigner_input_override: int = 0) -> Tuple[Optional[int], str]:
    """Evaluate the Dutch input curve; unimplemented fee adjustments stay UNKNOWN."""
    _token, start_amount, curve, max_amount, adjustment = base_input
    if cosigner_input_override:
        if int(cosigner_input_override) > int(start_amount):
            return None, "COSIGNER_INPUT_OVERRIDE_EXCEEDS_START_AMOUNT"
        start_amount = int(cosigner_input_override)
    gas_delta = int(head_base_fee) - int(starting_base_fee)
    if adjustment:
        start_amount = min(int(max_amount), max(0, int(start_amount) + _gas_adjustment(adjustment, gas_delta)))
    try:
        amount = _decayed_amount(start_amount, 0, int(max_amount) if max_amount else (1 << 256) - 1,
                                 curve, decay_start_block, head_number, True)
    except (ValueError, TypeError) as exc:
        return None, f"INPUT_CURVE_INVALID:{exc}"
    return int(amount), "INPUT_CURVE_EVALUATED"


# ==============================================================================
# 6. Orders Queue, Lifecycle & Multi-Block Evaluator
# ==============================================================================

@dataclass
class OrderMetadata:
    order_hash: str
    swapper: str
    nonce: int
    input_token: str
    output_token: str
    starting_base_fee: int = 1000000000
    input_amount: int = 1000000
    decay_start_block: int = 0
    deadline: int = 9999999999
    exclusive_filler: str = NATIVE_TOKEN_ZERO
    override_bps: int = 0
    cosigner_data: Tuple[int, str, int, int, List[int]] = (0, NATIVE_TOKEN_ZERO, 0, 0, [])
    base_input: Tuple[str, int, Tuple[int, List[int]], int, int] = ("", 0, (0, []), 0, 0)
    base_output: Tuple[str, int, Tuple[int, List[int]], str, int, int] = ("", 0, (0, []), "", 0, 0)
    order_status: str = "PENDING"
    fill_block: Optional[int] = None
    fill_tx_hash: Optional[str] = None
    first_seen_block: int = 0
    first_seen_epoch: float = field(default_factory=time.time)
    has_native_wrapper_proof: bool = False
    wrapped_output_token: Optional[str] = None

    def __post_init__(self):
        if hasattr(self, "base_input") and isinstance(self.base_input, tuple) and len(self.base_input) > 1:
            if self.base_input[1] > 0 and (self.input_amount == 1000000 or self.input_amount == 0):
                self.input_amount = self.base_input[1]


@dataclass
class TimingEvidenceAlignmentProof:
    """
    Explicit independent timing evidence proposal specification for physical walltime alignment.
    NOTE: In the current production environment, there is no independent authoritative verifier.
    Any TimingEvidenceAlignmentProof is strictly an unverified proposal marked as
    alignment_verification_status="PROPOSED_NOT_VERIFIED".
    Without independent authoritative evidence verification, actual physical ordering relative
    to real fillers CANNOT be certified as earlier (CERTIFIED_EARLIER is disabled in production).
    Caller-provided booleans (e.g. inclusion_ordering_proven=True) or unverified strings
    CANNOT trigger CERTIFIED_EARLIER.
    User-reported delays (e.g. 500ms) CANNOT be used as measurement calibration.
    """
    authoritative_time_source: str  # e.g., "EXTERNAL_INDEPENDENT_RECORDER"
    local_clock_uncertainty_ms: float
    propagation_delay_bound_ms: float
    interval_start_epoch: float
    interval_end_epoch: float
    inclusion_ordering_proven: bool = False
    alignment_verification_status: str = "PROPOSED_NOT_VERIFIED"
    notes: Optional[str] = None


@dataclass
class BlockEvaluationRecord:
    order_hash: str
    block_number: int = 0
    block_hash: str = "0x0"
    block_timestamp: int = 0
    evaluation_node_epoch: float = 0.0
    parent_hash: str = "Unknown"
    exclusivity_status: str = "HAS_FILLING_RIGHTS_NO_OVERRIDE"
    required_output_raw: Optional[int] = None
    best_quote_out_raw: Optional[int] = None
    gross_spread_raw: Optional[int] = None
    is_gross_positive: bool = False
    proven_gas_cost_wei: Optional[int] = None
    gas_status: str = "GAS_UNMEASURED"  # "EXACTCALL_MEASURED", "GAS_UNMEASURED", "SIMULATION_FAILED"
    break_even_gas_units: Optional[int] = None
    net_profit_raw: Optional[int] = None
    can_claim_net_positive: bool = False
    quote_calc_duration_ms: float = 0.0
    quote_completed_timestamp: float = 0.0
    on_chain_fill_detected: bool = False
    fill_timestamp: Optional[float] = None
    first_profitable_claimable: bool = False
    route_used: Optional[str] = None
    typed_failure_reason: Optional[str] = None
    decay_stage: str = "DURING_DECAY"
    is_exclusive_blocked: bool = False
    amm_quote_output_raw: Optional[int] = None
    gross_amm_remaining_raw: Optional[int] = None
    missing_quote_reason: Optional[str] = None
    # DEPRECATED COMPATIBILITY FIELD: based on unaligned local observation clocks and coarse block delta,
    # does NOT certify that the quote actually preceded real fillers.
    would_discover_first: bool = False
    is_late_evaluation: bool = False
    fill_detection_status: str = "FILL_UNDETECTED"
    ordering_status: str = "NO_FILL_DETECTED"
    fill_block_number: Optional[int] = None
    fill_block_hash: Optional[str] = None
    fill_tx_hash: Optional[str] = None
    fill_tx_index: Optional[int] = None
    fill_log_index: Optional[int] = None
    fill_query_start_clock: Optional[float] = None
    fill_query_end_clock: Optional[float] = None
    receipt_node_epoch: Optional[float] = None
    feed_regime: Optional[str] = None
    feed_regime_event_utc: Optional[str] = None
    feed_regime_evidence: Optional[str] = None
    run_id: Optional[str] = None
    source_identity: Optional[str] = None
    fill_source: Optional[str] = None
    status: str = "EVALUATED"
    api_metadata_status: str = "API_METADATA_VERIFIED"
    quote_status: str = "Unknown"
    quote_budget_status: str = "Unknown"
    # Timing & alignment adjudication fields:
    observation_clock_type: str = "LOCAL_NODE_RECEIPT_CLOCK"
    logical_block_relation: str = "NO_FILL_DETECTED"  # "EVAL_BLOCK_BEFORE_FILL", "SAME_BLOCK", "EVAL_BLOCK_AFTER_FILL", "NO_FILL_DETECTED"
    earlier_than_actual_fill_status: str = "UNKNOWN_UNALIGNED_TIMING"  # "UNKNOWN_UNALIGNED_TIMING", "NO_FILL_DETECTED", "LATE_OBSERVATION", "CERTIFIED_EARLIER"
    timing_observation_clock_gap_seconds: Optional[float] = None  # f_epoch - completed_ts (observation-only clock delta)
    can_certify_actual_earlier_than_fill: bool = False
    actual_before_fill_net_ev_raw: Optional[int] = None
    timing_evidence_alignment_proof: Optional[Dict[str, Any]] = None



class ActivePendingOrdersQueue:
    """Manages active pending orders lifecycle across block progression."""
    def __init__(self, my_filler_address: str = NATIVE_TOKEN_ZERO):
        self.orders: Dict[str, OrderMetadata] = {}
        self.my_filler_address = normalize_address(my_filler_address)
        self.exit_reasons: Dict[str, str] = {}

    @property
    def active_orders(self) -> Dict[str, OrderMetadata]:
        return self.orders

    def add_order(self, order: OrderMetadata) -> None:
        self.orders[order.order_hash] = order

    def mark_fill(self, order_hash: str, block_number: int, tx_hash: str) -> None:
        if order_hash in self.orders:
            self.orders[order_hash].order_status = "FILLED"
            self.orders[order_hash].fill_block = block_number
            self.orders[order_hash].fill_tx_hash = tx_hash
            self.exit_reasons[order_hash] = "FILLED_IN_PRIOR_BLOCK_EXIT"

    def evaluate_block(
        self,
        block_number: int,
        block_hash: str,
        block_timestamp: int,
        base_fee: int,
        evaluation_node_epoch: float,
        pools_catalog: Dict[str, PoolState],
        catalog_provider: Optional[CatalogProvider] = None,
        exact_gas_map: Optional[Dict[str, int]] = None,
        effective_gas_price: Optional[int] = None,
        used_nonces: Optional[Set[Any]] = None,
        fill_events: Optional[Dict[str, Any]] = None,
        invalidated_nonces: Optional[Set[int]] = None,
        is_offline_replay: bool = True,
        runtime_clock: Optional[Any] = None,
        parent_hash: str = "Unknown",
        timing_evidence: Optional[TimingEvidenceAlignmentProof] = None,
    ) -> List[BlockEvaluationRecord]:
        records: List[BlockEvaluationRecord] = []
        orders_to_remove: List[str] = []

        def get_completed_timestamp(duration_s: float) -> float:
            if is_offline_replay:
                return evaluation_node_epoch + duration_s
            clock_fn = runtime_clock or time.time
            return float(clock_fn())


        for o_hash, order in list(self.orders.items()):
            # 1. Nonce check
            if used_nonces:
                swapper_norm = normalize_address(order.swapper)
                if (swapper_norm, order.nonce) in used_nonces or order.nonce in used_nonces:
                    order.order_status = "NONCE_INVALIDATED"
                    self.exit_reasons[o_hash] = "NONCE_USED_EXIT"
                    orders_to_remove.append(o_hash)
                    continue

            if invalidated_nonces and order.nonce in invalidated_nonces:
                order.order_status = "NONCE_INVALIDATED"
                self.exit_reasons[o_hash] = "NONCE_USED_EXIT"
                orders_to_remove.append(o_hash)
                continue

            # 2. Expiry check
            if block_timestamp > order.deadline:
                order.order_status = "EXPIRED"
                self.exit_reasons[o_hash] = "DEADLINE_EXPIRED_EXIT"
                orders_to_remove.append(o_hash)
                continue

            # 3. Already Filled check in prior block
            if fill_events and o_hash in fill_events:
                f_blk = fill_events[o_hash].get("block_number", 0)
                if f_blk < block_number:
                    order.order_status = "FILLED"
                    self.exit_reasons[o_hash] = "FILLED_IN_PRIOR_BLOCK_EXIT"
                    orders_to_remove.append(o_hash)
                    continue

            if order.order_status == "FILLED":
                self.exit_reasons[o_hash] = "FILLED_IN_PRIOR_BLOCK_EXIT"
                orders_to_remove.append(o_hash)
                continue

            # 4. Decay and Exclusivity Evaluation
            calc_t0 = time.perf_counter()
            decay_res = compute_exact_required_output(
                order.cosigner_data,
                order.base_input,
                order.base_output,
                order.starting_base_fee,
                block_number,
                base_fee,
                self.my_filler_address,
            )

            is_blocked = decay_res["is_exclusive_blocked"]
            if is_blocked:
                calc_duration_s = time.perf_counter() - calc_t0
                calc_duration_ms = calc_duration_s * 1000.0
                records.append(
                    BlockEvaluationRecord(
                        block_number=block_number,
                        block_hash=block_hash,
                        block_timestamp=block_timestamp,
                        evaluation_node_epoch=evaluation_node_epoch,
                        parent_hash=parent_hash,
                        order_hash=o_hash,
                        exclusivity_status=decay_res["exclusivity_status"],
                        required_output_raw=None,
                        best_quote_out_raw=None,
                        gross_spread_raw=None,
                        is_gross_positive=False,
                        proven_gas_cost_wei=None,
                        gas_status="GAS_UNMEASURED",
                        break_even_gas_units=None,
                        net_profit_raw=None,
                        can_claim_net_positive=False,
                        quote_calc_duration_ms=calc_duration_ms,
                        quote_completed_timestamp=get_completed_timestamp(calc_duration_s),
                        on_chain_fill_detected=False,
                        fill_timestamp=None,
                        first_profitable_claimable=False,
                        typed_failure_reason="EXCLUSIVE_BLOCKED",
                        is_exclusive_blocked=True,
                        amm_quote_output_raw=None,
                        missing_quote_reason="EXCLUSIVE_BLOCKED",
                        fill_detection_status="FILL_UNDETECTED",
                        ordering_status="NO_FILL_DETECTED",
                    )
                )
                continue

            req_out = decay_res["required_output_raw"]

            # Native wrapper proof check
            if order.output_token == NATIVE_TOKEN_ZERO and not getattr(order, "has_native_wrapper_proof", False):
                calc_duration_s = time.perf_counter() - calc_t0
                calc_duration_ms = calc_duration_s * 1000.0
                records.append(
                    BlockEvaluationRecord(
                        block_number=block_number,
                        block_hash=block_hash,
                        block_timestamp=block_timestamp,
                        evaluation_node_epoch=evaluation_node_epoch,
                        parent_hash=parent_hash,
                        order_hash=o_hash,
                        exclusivity_status=decay_res["exclusivity_status"],
                        required_output_raw=req_out,
                        best_quote_out_raw=0,
                        gross_spread_raw=None,
                        is_gross_positive=False,
                        proven_gas_cost_wei=None,
                        gas_status="GAS_UNMEASURED",
                        break_even_gas_units=None,
                        net_profit_raw=None,
                        can_claim_net_positive=False,
                        quote_calc_duration_ms=calc_duration_ms,
                        quote_completed_timestamp=get_completed_timestamp(calc_duration_s),
                        on_chain_fill_detected=False,
                        fill_timestamp=None,
                        first_profitable_claimable=False,
                        typed_failure_reason="NATIVE_WRAPPER_MISSING_PROOF",
                        is_exclusive_blocked=False,
                        amm_quote_output_raw=None,
                        missing_quote_reason="NATIVE_WRAPPER_MISSING_PROOF",
                        fill_detection_status="FILL_UNDETECTED",
                        ordering_status="NO_FILL_DETECTED",
                    )
                )
                continue

            input_amount, input_status = compute_exact_input_amount(
                order.base_input, order.decay_start_block, order.starting_base_fee,
                block_number, base_fee, int(order.cosigner_data[3]))
            if input_amount is None or input_amount <= 0:
                calc_duration_s = time.perf_counter() - calc_t0
                calc_duration_ms = calc_duration_s * 1000.0
                reason = input_status if input_amount is None else "INPUT_AMOUNT_NONPOSITIVE"
                records.append(BlockEvaluationRecord(
                    order_hash=o_hash, block_number=block_number, block_hash=block_hash,
                    block_timestamp=block_timestamp, evaluation_node_epoch=evaluation_node_epoch,
                    parent_hash=parent_hash,
                    exclusivity_status=decay_res["exclusivity_status"], required_output_raw=req_out,
                    gas_status="GAS_UNMEASURED", typed_failure_reason=reason,
                    missing_quote_reason=reason, quote_calc_duration_ms=calc_duration_ms,
                    quote_completed_timestamp=get_completed_timestamp(calc_duration_s),
                    fill_detection_status="FILL_UNDETECTED",
                    ordering_status="NO_FILL_DETECTED",
                ))
                continue

            order.input_amount = input_amount

            # 5. Routing & Quote Evaluation
            best_quote: Optional[QuoteResult] = None
            quote_failures: List[str] = []
            t_in = normalize_address(order.input_token)
            t_out = normalize_address(order.output_token)
            if t_out == NATIVE_TOKEN_ZERO and getattr(order, "has_native_wrapper_proof", False):
                t_out = normalize_address(getattr(order, "wrapped_output_token", None) or WETH_ADDR)

            for p in pools_catalog.values():
                p0 = normalize_address(p.token0)
                p1 = normalize_address(p.token1)
                if (t_in, t_out) in [(p0, p1), (p1, p0)]:
                    q = quote_single_hop_bounded(p, t_in, t_out, order.input_amount)
                    if not q.typed_failure_reason and q.amount_out is not None and (best_quote is None or (best_quote.amount_out or 0) < q.amount_out):
                        best_quote = q
                    elif q.typed_failure_reason:
                        quote_failures.append(q.typed_failure_reason)

            if catalog_provider:
                candidates = catalog_provider.find_two_hop_candidates(t_in, t_out)
                for p1_meta, p2_meta, mid in candidates:
                    p1_addr = p1_meta["address"]
                    p2_addr = p2_meta["address"]
                    if p1_addr in pools_catalog and p2_addr in pools_catalog:
                        q2 = quote_two_hop_bounded(
                            pools_catalog[p1_addr], pools_catalog[p2_addr],
                            mid, t_in, t_out, order.input_amount
                        )
                        if not q2.typed_failure_reason and q2.amount_out is not None and (best_quote is None or (best_quote.amount_out or 0) < q2.amount_out):
                            best_quote = q2
                        elif q2.typed_failure_reason:
                            quote_failures.append(q2.typed_failure_reason)

            quote_out = best_quote.amount_out if best_quote else None
            gross_spread = (quote_out - req_out) if quote_out is not None else None
            is_gross_positive = (gross_spread is not None and gross_spread > 0)

            # 6. Gas & Net Profit Resolution
            proven_gas: Optional[int] = None
            gas_status = "GAS_UNMEASURED"
            net_profit: Optional[int] = None
            can_claim_net = False
            output_currency_is_wei = (t_out == WETH_ADDR) or (
                t_out == NATIVE_TOKEN_ZERO and getattr(order, "has_native_wrapper_proof", False))
            break_even_gas = (gross_spread // effective_gas_price) if (
                is_gross_positive and output_currency_is_wei and effective_gas_price is not None and effective_gas_price > 0
            ) else None

            if exact_gas_map and o_hash in exact_gas_map:
                actual_gas_units = exact_gas_map[o_hash]
                if effective_gas_price is not None and effective_gas_price > 0:
                    proven_gas = actual_gas_units * effective_gas_price
                    if output_currency_is_wei and gross_spread is not None:
                        gas_status = "EXACTCALL_MEASURED_SAME_WEI_UNIT"
                        net_profit = gross_spread - proven_gas
                        can_claim_net = net_profit > 0
                    else:
                        gas_status = "EXACTCALL_GAS_COST_WEI_CURRENCY_CONVERSION_MISSING"
                else:
                    gas_status = "EXACTCALL_GAS_UNITS_PRICE_MISSING"

            calc_duration_s = time.perf_counter() - calc_t0
            calc_duration_ms = calc_duration_s * 1000.0
            completed_ts = get_completed_timestamp(calc_duration_s)

            # 7. Fill Timing & Clock Alignment
            fill_detected = False
            fill_ts = None
            is_late_eval = False
            would_discover = False
            fill_detection_status = "FILL_UNDETECTED"
            ordering_status = "NO_FILL_DETECTED"
            logical_block_relation = "NO_FILL_DETECTED"
            earlier_than_actual_fill_status = "NO_FILL_DETECTED"
            obs_gap_seconds: Optional[float] = None
            can_certify_actual_earlier = False
            actual_before_fill_net_ev: Optional[int] = None
            proof_dict: Optional[Dict[str, Any]] = None

            fill_blk = None
            fill_bhash = None
            fill_tx = None
            fill_tx_idx = None
            fill_log_idx = None
            fill_q_start = None
            fill_q_end = None
            fill_src = None

            if fill_events and o_hash in fill_events:
                fill_detected = True
                fill_detection_status = "FILL_DETECTED"
                f_meta = fill_events[o_hash]
                f_blk = f_meta.get("block_number", 0)
                f_epoch = f_meta.get("receipt_node_epoch", 0.0)
                fill_ts = f_epoch
                fill_blk = f_blk
                fill_bhash = f_meta.get("block_hash")
                fill_tx = f_meta.get("transaction_hash")
                fill_tx_idx = f_meta.get("transaction_index")
                fill_log_idx = f_meta.get("log_index")
                fill_q_start = f_meta.get("query_start_clock")
                fill_q_end = f_meta.get("query_end_clock")
                fill_src = f_meta.get("source", "CANONICAL_RECEIPT_LOGS")

                # Logical block relation: purely on-chain block height index ordering, separate from physical walltime
                if block_number < f_blk:
                    logical_block_relation = "EVAL_BLOCK_BEFORE_FILL"
                elif block_number == f_blk:
                    logical_block_relation = "SAME_BLOCK"
                else:
                    logical_block_relation = "EVAL_BLOCK_AFTER_FILL"

                ordering_status = f_meta.get(
                    "current_evaluation_ordering_status", f_meta.get("ordering_status",
                    "ORDERING_UNKNOWN" if f_blk == block_number else "CROSS_BLOCK_FILL"
                    )
                )

                # Observation clock delta (local receipt node epoch - completed_ts)
                obs_gap_seconds = f_epoch - completed_ts

                if evaluation_node_epoch > f_epoch or completed_ts > f_epoch:
                    is_late_eval = True
                    earlier_than_actual_fill_status = "LATE_OBSERVATION"
                else:
                    # Deprecated compatibility check:
                    # NOTE: This does NOT prove actual priority over real fillers due to local capture delay
                    # and unaligned observation clocks.
                    if block_number < f_blk and is_gross_positive:
                        would_discover = True

                    # Actual physical priority determination:
                    # In current production, independent trusted verifier is absent.
                    # ANY timing evidence is strictly an unverified proposal (PROPOSED_NOT_VERIFIED).
                    # Under no circumstances can evaluate_block certify earlier execution (CERTIFIED_EARLIER is disabled in production).
                    # Any caller boolean or unverified proposal yields earlier_than_actual_fill_status = UNKNOWN_UNALIGNED_TIMING.
                    if timing_evidence is not None:
                        proof_dict = asdict(timing_evidence) if hasattr(timing_evidence, "__dataclass_fields__") else dict(timing_evidence)
                        proof_dict["alignment_verification_status"] = "PROPOSED_NOT_VERIFIED"
                        proof_dict["certified"] = False

                        # Validate proposal parameters against anomalies (inverted interval, NaN, Inf, negative)
                        reasons = []
                        u_ms = getattr(timing_evidence, "local_clock_uncertainty_ms", 0.0)
                        p_ms = getattr(timing_evidence, "propagation_delay_bound_ms", 0.0)
                        s_ep = getattr(timing_evidence, "interval_start_epoch", 0.0)
                        e_ep = getattr(timing_evidence, "interval_end_epoch", 0.0)

                        try:
                            if math.isnan(u_ms) or math.isinf(u_ms) or u_ms < 0:
                                reasons.append("INVALID_UNCERTAINTY")
                        except (TypeError, ValueError):
                            reasons.append("INVALID_UNCERTAINTY_TYPE")

                        try:
                            if math.isnan(p_ms) or math.isinf(p_ms) or p_ms < 0:
                                reasons.append("INVALID_PROPAGATION_BOUND")
                        except (TypeError, ValueError):
                            reasons.append("INVALID_PROPAGATION_TYPE")

                        try:
                            if math.isnan(s_ep) or math.isnan(e_ep) or s_ep > e_ep:
                                reasons.append("INVERTED_OR_NAN_INTERVAL")
                        except (TypeError, ValueError):
                            reasons.append("INVALID_INTERVAL_TYPE")

                        if logical_block_relation == "EVAL_BLOCK_AFTER_FILL":
                            reasons.append("LOGICAL_BLOCK_AFTER_FILL")
                        elif logical_block_relation == "SAME_BLOCK":
                            reasons.append("SAME_BLOCK_NO_INTRA_TX_ORDER")

                        reasons.append("PRODUCTION_CERTIFICATION_DISABLED_NO_INDEPENDENT_VERIFIER")
                        proof_dict["rejection_reason"] = "|".join(reasons)

                    # Production disabled branch: without independent trusted verifier, strictly UNKNOWN_UNALIGNED_TIMING
                    can_certify_actual_earlier = False
                    earlier_than_actual_fill_status = "UNKNOWN_UNALIGNED_TIMING"
                    actual_before_fill_net_ev = None
            else:
                fill_detection_status = "FILL_UNDETECTED"  # fill未检测不能当未成交
                ordering_status = "NO_FILL_DETECTED"
                logical_block_relation = "NO_FILL_DETECTED"
                earlier_than_actual_fill_status = "NO_FILL_DETECTED"
                can_certify_actual_earlier = False
                actual_before_fill_net_ev = None

            # First profitable claimable:
            # Requires proven gas and net positive (can_claim_net).
            # If fill was detected, cannot claim first profitable without explicit certification of earlier execution.
            first_claimable = False
            if can_claim_net:
                if not fill_detected:
                    first_claimable = True
                elif can_certify_actual_earlier:
                    first_claimable = True
                else:
                    first_claimable = False

            records.append(
                BlockEvaluationRecord(
                    block_number=block_number,
                    block_hash=block_hash,
                    block_timestamp=block_timestamp,
                    evaluation_node_epoch=evaluation_node_epoch,
                    parent_hash=parent_hash,
                    order_hash=o_hash,
                    exclusivity_status=decay_res["exclusivity_status"],
                    required_output_raw=req_out,
                    best_quote_out_raw=quote_out,
                    gross_spread_raw=gross_spread,
                    is_gross_positive=is_gross_positive,
                    proven_gas_cost_wei=proven_gas,
                    gas_status=gas_status,
                    break_even_gas_units=break_even_gas,
                    net_profit_raw=net_profit,
                    can_claim_net_positive=can_claim_net,
                    quote_calc_duration_ms=calc_duration_ms,
                    quote_completed_timestamp=completed_ts,
                    on_chain_fill_detected=fill_detected,
                    fill_timestamp=fill_ts,
                    first_profitable_claimable=first_claimable,
                    route_used=best_quote.route_type if best_quote else None,
                    typed_failure_reason=best_quote.typed_failure_reason if best_quote else ("|".join(sorted(set(quote_failures))) if quote_failures else "NO_ROUTE_FOUND"),
                    is_exclusive_blocked=False,
                    amm_quote_output_raw=quote_out,
                    gross_amm_remaining_raw=gross_spread,
                    missing_quote_reason=best_quote.typed_failure_reason if best_quote else ("|".join(sorted(set(quote_failures))) if quote_failures else "NO_ROUTE_FOUND"),
                    would_discover_first=would_discover,
                    is_late_evaluation=is_late_eval,
                    fill_detection_status=fill_detection_status,
                    ordering_status=ordering_status,
                    fill_block_number=fill_blk,
                    fill_block_hash=fill_bhash,
                    fill_tx_hash=fill_tx,
                    fill_tx_index=fill_tx_idx,
                    fill_log_index=fill_log_idx,
                    fill_query_start_clock=fill_q_start,
                    fill_query_end_clock=fill_q_end,
                    fill_source=fill_src,
                    observation_clock_type="LOCAL_NODE_RECEIPT_CLOCK",
                    logical_block_relation=logical_block_relation,
                    earlier_than_actual_fill_status=earlier_than_actual_fill_status,
                    timing_observation_clock_gap_seconds=obs_gap_seconds,
                    can_certify_actual_earlier_than_fill=can_certify_actual_earlier,
                    actual_before_fill_net_ev_raw=actual_before_fill_net_ev,
                    timing_evidence_alignment_proof=proof_dict,
                )
            )

        for rm_h in orders_to_remove:
            self.orders.pop(rm_h, None)

        return records



# ==============================================================================
# 7. Machine Supervisor & Health Watchdog
# ==============================================================================

@dataclass
class HealthStatus:
    is_healthy: bool
    health_age_seconds: float
    feed_lag_seconds: float
    backlog_count: int
    root_free_ratio: float
    p4_process_active: bool
    error_message: Optional[str] = None


class NodeSupervisor:
    """Rigorous gate supervisor for continuous node capture execution."""
    def __init__(
        self,
        target_duration_seconds: int = WINDOW_MIN_DURATION_SECONDS,
        hard_deadline_epoch: float = HARD_DEADLINE_EPOCH,
        root_path: str = "/",
    ):
        if target_duration_seconds < WINDOW_MIN_DURATION_SECONDS:
            raise ValueError(
                f"WINDOW_TOO_SHORT_REJECTED: target duration {target_duration_seconds}s "
                f"< minimum {WINDOW_MIN_DURATION_SECONDS}s (3 hours)"
            )
        self.target_duration_seconds = target_duration_seconds
        self.target_duration = target_duration_seconds
        self.hard_deadline_epoch = hard_deadline_epoch
        self.root_path = root_path
        self.start_epoch: Optional[float] = None

    def validate_deadline_precondition(self, current_epoch: float) -> Tuple[bool, str]:
        if current_epoch >= self.hard_deadline_epoch:
            return False, f"HARD_DEADLINE_EXCEEDED: current {current_epoch} >= deadline {self.hard_deadline_epoch}"
        remaining = self.hard_deadline_epoch - current_epoch
        if self.target_duration_seconds > remaining:
            return False, f"TARGET_EXCEEDS_DEADLINE: target {self.target_duration_seconds}s > remaining {remaining:.1f}s"
        return True, "DEADLINE_PRECONDITION_OK"

    def check_health(self, health: HealthStatus) -> Tuple[bool, Optional[str]]:
        if not health.is_healthy:
            return False, f"HEALTH_GUARD_NODE_UNHEALTHY: {health.error_message or 'unhealthy status'}"
        if health.p4_process_active:
            return False, "HEALTH_GUARD_P4_ACTIVE"
        if health.health_age_seconds > HEALTH_MAX_AGE_SECONDS:
            return False, f"HEALTH_GUARD_STALE_AGE: age {health.health_age_seconds:.3f}s > {HEALTH_MAX_AGE_SECONDS}s"
        if health.feed_lag_seconds > HEALTH_MAX_AGE_SECONDS:
            return False, f"HEALTH_GUARD_NODE_HEAD_STALE: age {health.feed_lag_seconds:.3f}s > {HEALTH_MAX_AGE_SECONDS}s"
        if health.backlog_count > 0:
            return False, f"HEALTH_GUARD_BACKLOG: count {health.backlog_count} > 0"
        if health.root_free_ratio < ROOT_FREE_MIN_RATIO:
            return False, f"HEALTH_GUARD_ROOT_DISK_EXHAUSTED: free ratio {health.root_free_ratio:.4f} < {ROOT_FREE_MIN_RATIO}"
        return True, None


def read_health_status(health_file: Path, p4_marker: Path, root_path: str = "/") -> HealthStatus:
    if p4_marker.exists():
        return HealthStatus(False, 0.0, 0.0, 0, 1.0, True, "P4_MARKER_EXISTS")

    try:
        st = os.statvfs(root_path)
        free_ratio = st.f_bavail / st.f_blocks if st.f_blocks > 0 else 0.0
    except Exception as e:
        return HealthStatus(False, 999.0, 999.0, 1, 0.0, False, f"ROOT_DISK_STATUS_UNAVAILABLE:{type(e).__name__}:{e}")

    if not health_file.exists():
        return HealthStatus(False, 999.0, 0.0, 0, free_ratio, False, "HEALTH_FILE_MISSING")

    try:
        data = json.loads(health_file.read_text(encoding="utf-8"))
        now = time.time()
        ts_wall = float(data.get("timestamp_wall", 0.0))
        age = now - ts_wall
        if data.get("mode") != "NODE_ONLY_WITH_LOG_GUARD":
            raise ValueError("NODE_ONLY_WITH_LOG_GUARD_MODE_REQUIRED")
        if data.get("feed_relative_lag", "missing") is not None:
            raise ValueError("FEED_RELATIVE_LAG_MUST_BE_NULL")
        raw_metrics = data.get("raw_metrics")
        if not isinstance(raw_metrics, dict):
            raise ValueError("RAW_NODE_METRICS_MISSING")
        head_age_raw = raw_metrics.get("node_arrival_age_s")
        if head_age_raw is None:
            raise ValueError("NODE_ARRIVAL_AGE_MISSING; external feed comparison is prohibited")
        feedlag = float(head_age_raw)
        if not math.isfinite(age) or not math.isfinite(feedlag) or age < 0 or feedlag < 0:
            raise ValueError("NONFINITE_OR_NEGATIVE_HEALTH_AGE")
        is_healthy = (data.get("healthy") is True) and (data.get("fail_closed") is False)
        log_guard = data.get("log_guard")
        if not isinstance(log_guard, dict) or log_guard.get("healthy") is not True:
            raise ValueError("NODE_LOG_GUARD_UNHEALTHY_OR_MISSING")
        if data.get("p4_pause_detected") is not False:
            raise ValueError("P4_PAUSE_DETECTED_OR_MISSING")
        disk_ratio = raw_metrics.get("disk_usage_ratio")
        if not isinstance(disk_ratio, (int, float)) or not math.isfinite(float(disk_ratio)) or float(disk_ratio) > 0.85:
            raise ValueError("NODE_ROOT_DISK_USAGE_OVER_85_PERCENT_OR_MISSING")
        backlog = 0
        err_msg = None
        if not is_healthy:
            status = data.get("status", "UNKNOWN_STATUS")
            verdict = data.get("verdict_reason", "")
            err_msg = f"{status}: {verdict}" if verdict else str(status)
        return HealthStatus(
            is_healthy=is_healthy,
            health_age_seconds=age,
            feed_lag_seconds=feedlag,
            backlog_count=backlog,
            root_free_ratio=free_ratio,
            p4_process_active=False,
            error_message=err_msg,
        )
    except Exception as e:
        return HealthStatus(False, 999.0, 999.0, 1, free_ratio, False, f"HEALTH_PARSE_ERROR: {type(e).__name__}:{e}")


# ==============================================================================
# 8. Dynamic Verdict Assembler (Zero Hardcoded Sentences)
# ==============================================================================

def _durable_complete_span(footers: List[Dict[str, Any]], valid_start_epoch: Optional[float]) -> Tuple[float, bool]:
    """Return the fsynced complete-footer window and whether its chain is continuous."""
    if not footers or valid_start_epoch is None:
        return 0.0, False
    previous: Optional[Dict[str, Any]] = None
    previous_durability_epoch: Optional[float] = None
    identity: Optional[Tuple[Any, ...]] = None
    for footer in footers:
        if footer.get("status") != "COMPLETE" or footer.get("fsync_completed") is not True:
            return 0.0, False
        try:
            number = int(footer["block_number"])
            block_hash = str(footer["block_hash"]).lower()
            parent_hash = str(footer["parent_hash"]).lower()
            durability_epoch = _finite_epoch(footer["durability_epoch"])
        except (KeyError, TypeError, ValueError):
            return 0.0, False
        if (not block_hash or not parent_hash or durability_epoch is None
                or not footer.get("run_id") or not footer.get("source_identity")
                or not footer.get("feed_regime") or not footer.get("feed_regime_event_utc")):
            return 0.0, False
        this_identity = (footer["run_id"], footer["source_identity"], footer["feed_regime"], footer["feed_regime_event_utc"])
        if identity is None:
            identity = this_identity
        elif this_identity != identity:
            return 0.0, False
        event_epoch = _strict_utc_event_epoch(footer["feed_regime_event_utc"])
        if event_epoch is None or (footer["feed_regime"] == FEED_REGIME_DELAYED_ONLY and durability_epoch < event_epoch):
            return 0.0, False
        if previous_durability_epoch is not None and durability_epoch < previous_durability_epoch:
            return 0.0, False
        if previous is not None:
            try:
                prev_number = int(previous["block_number"])
                prev_hash = str(previous["block_hash"]).lower()
            except (KeyError, TypeError, ValueError):
                return 0.0, False
            if number != prev_number + 1 or parent_hash != prev_hash:
                return 0.0, False
        previous = footer
        previous_durability_epoch = durability_epoch
    try:
        start_epoch = _finite_epoch(valid_start_epoch)
        first_epoch = _finite_epoch(footers[0]["durability_epoch"])
        end_epoch = _finite_epoch(footers[-1]["durability_epoch"])
        if start_epoch is None or first_epoch is None or end_epoch is None:
            return 0.0, False
        if start_epoch != first_epoch:
            return 0.0, False
        seconds = max(0.0, end_epoch - start_epoch)
    except (KeyError, TypeError, ValueError):
        return 0.0, False
    return seconds, True


def _supervisor_window_passes(
    failure_reason: Optional[str], api_poller_stopped: bool,
    valid_window_seconds: float, continuous_complete_span: bool,
    target_duration_seconds: float,
) -> bool:
    return (failure_reason is None and api_poller_stopped and continuous_complete_span
            and valid_window_seconds >= target_duration_seconds)


def _window_evidence_is_bound(period_rows: List[Dict[str, Any]], span: Optional[Dict[str, Any]]) -> bool:
    """Require raw valid-start/footer records bound to one run, source, and period."""
    if span is None:
        return False
    try:
        expected_count = int(span.get("complete_footer_count", 0))
    except (TypeError, ValueError):
        return False
    if expected_count <= 0:
        return False
    footers = [r for r in period_rows if r.get("type") == "block_footer"]
    starts = [r for r in period_rows if r.get("type") == "valid_window_start"]
    if len(footers) != expected_count or len(starts) != 1:
        return False
    if starts[0].get("fsync_completed") is not True:
        return False
    if any(r.get("status") != "COMPLETE" or r.get("fsync_completed") is not True for r in footers):
        return False
    identities = {
        (r.get("run_id"), r.get("source_identity"), r.get("feed_regime"), r.get("feed_regime_event_utc"))
        for r in [*footers, *starts]
    }
    if len(identities) != 1 or any(not all(identity) for identity in identities):
        return False
    first_epoch = _finite_epoch(footers[0].get("durability_epoch"))
    start_epoch = _finite_epoch(starts[0].get("valid_start_epoch"))
    measured_span, continuous = _durable_complete_span(footers, start_epoch)
    if isinstance(span.get("complete_span_seconds"), bool):
        return False
    try:
        stated_span = float(span.get("complete_span_seconds"))
        first_block = int(span.get("first_complete_block_number"))
        last_block = int(span.get("last_complete_block_number"))
    except (TypeError, ValueError):
        return False
    return bool(
        first_epoch is not None and start_epoch == first_epoch and continuous
        and span.get("continuous_parent_hash_chain") is True
        and math.isfinite(stated_span) and stated_span == measured_span
        and first_block == int(footers[0]["block_number"])
        and last_block == int(footers[-1]["block_number"])
    )

def assemble_shadowfill_verdicts(
    total_orders_seen: int,
    records: List[BlockEvaluationRecord],
    exit_reasons: Dict[str, Any],
    supervisor_passed: bool = False,
    supervisor_reason: Optional[str] = None,
    complete_footer_span: Optional[Dict[str, Any]] = None,
    api_universe_meta: Optional[Dict[str, Any]] = None,
    feed_regime_metadata: Optional[Dict[str, Any]] = None,
    period_evidence_records: Optional[List[Dict[str, Any]]] = None,
    required_window_seconds: float = WINDOW_MIN_DURATION_SECONDS,
    *,
    api_identity_syntax_valid_count: Optional[int] = None,
    eligible_orders: Optional[int] = None,
    open_eligibility_denominator: Optional[int] = None,
    domain_unsupported_count: int = 0,
    quote_unsupported_count: int = 0,
    api_metadata_unknown_count: int = 0,
    bad_order_count: int = 0,
) -> Dict[str, Any]:
    supervisor_reason = supervisor_reason or ("SUPERVISOR_OK" if supervisor_passed else "SUPERVISOR_STOPPED")

    n_records = len(records)
    if api_universe_meta is not None:
        if api_identity_syntax_valid_count is None and eligible_orders is None:
            identity_valid_count = api_universe_meta.get("api_eligible_orders_count")
        else:
            identity_valid_count = (api_identity_syntax_valid_count if api_identity_syntax_valid_count is not None
                                    else eligible_orders)
        if domain_unsupported_count == 0:
            domain_unsupported_count = api_universe_meta.get("api_unsupported_orders_count", 0)
        if bad_order_count == 0:
            bad_order_count = api_universe_meta.get("api_bad_orders_count", 0)
    else:
        identity_valid_count = (api_identity_syntax_valid_count if api_identity_syntax_valid_count is not None
                                else eligible_orders)

    open_eligibility_status = "KNOWN" if open_eligibility_denominator is not None else "Unknown"
    is_degenerate = (n_records < 5 or (identity_valid_count == 0 if identity_valid_count is not None else total_orders_seen == 0))

    if feed_regime_metadata is None:
        feed_regime_metadata = {
            "schema_version": "t009-feed-regime-v1",
            "regime": "DELAYED_FEED_ONLY",
            "feed_regime": "DELAYED_FEED_ONLY",
            "status": "UNKNOWN",
            "event_utc": "00:16Z",
            "feed_regime_event_utc": "00:16Z",
            "reported_lag_ms": 500,
            "feed_lag_ms_user_reported": 500,
            "feed_delay_assumption": "USER_REPORTED_500MS_NOT_INDEPENDENTLY_MEASURED",
            "reason": "NO_AUTHORIZED_FEED_PROBE",
            "official_main_feed_restored": None,
            "healthy_ws_alone_proves_restore": False,
            "clock_alignment": "UNALIGNED_LOCAL_OBSERVATION",
        }
    norm_feed = normalize_feed_regime_metadata(feed_regime_metadata)
    period_records: List[Any] = list(records)
    period_records.extend(period_evidence_records or [])
    valid_homogeneity, mismatch_reason = validate_records_feed_regime_consistency(
        period_records,
        expected_regime=norm_feed["feed_regime"],
        expected_event_utc=norm_feed["feed_regime_event_utc"],
    )
    if norm_feed.get("metadata_conflicts"):
        valid_homogeneity = False
        mismatch_reason = f"UNKNOWN_PERIOD_EVIDENCE:CONFIG_METADATA_CONFLICT:{','.join(norm_feed['metadata_conflicts'])}"
    elif not norm_feed.get("evidence_complete"):
        valid_homogeneity = False
        mismatch_reason = "UNKNOWN_PERIOD_EVIDENCE:INCOMPLETE_FEED_REGIME_SOURCE_METADATA"
    elif not records:
        valid_homogeneity = False
        mismatch_reason = "UNKNOWN_PERIOD_EVIDENCE:EMPTY_EVALUATION_RECORDS"

    window_evidence_bound = _window_evidence_is_bound(period_evidence_records or [], complete_footer_span)
    span_seconds = (complete_footer_span or {}).get("complete_span_seconds", 0.0)
    if isinstance(span_seconds, bool) or not isinstance(span_seconds, (int, float)) or not math.isfinite(float(span_seconds)):
        span_duration_passes = False
    else:
        span_duration_passes = float(span_seconds) >= required_window_seconds
    window_claim_evidence_passes = window_evidence_bound and span_duration_passes
    if (supervisor_passed or (complete_footer_span or {}).get("complete_footer_count", 0)) and not window_claim_evidence_passes:
        prior_supervisor_passed = supervisor_passed
        supervisor_passed = False
        if prior_supervisor_passed or supervisor_reason in (
            "SUPERVISOR_OK", "SUPERVISOR_STOPPED", "WINDOW_INSUFFICIENT_OR_TERMINATED",
            "COMPLETED_VALID_CONTINUOUS_WINDOW",
        ):
            supervisor_reason = ("UNKNOWN_PERIOD_EVIDENCE:UNBOUND_VALID_WINDOW_FOOTERS" if not window_evidence_bound
                                else "VALID_WINDOW_DURATION_BELOW_REQUIRED_THRESHOLD")

    gross_positive_count = sum(1 for r in records if r.is_gross_positive)
    net_positive_count = sum(1 for r in records if r.can_claim_net_positive)
    unmeasured_gas_count = sum(1 for r in records if r.gas_status != "EXACTCALL_MEASURED_SAME_WEI_UNIT")
    first_profitable_count = sum(1 for r in records if r.first_profitable_claimable)
    profitable_steps = sum(1 for r in records if (getattr(r, "net_profit_raw", None) or 0) > 0)
    would_discover_first_count = sum(1 for r in records if getattr(r, "would_discover_first", False))

    # Actual fill timing aggregations:
    # HARD GATE: In current production environment, there is NO independent authoritative verifier.
    # Therefore, we NEVER recertify from legacy records or external parameters asserting can_certify=True
    # or earlier_than_actual_fill_status="CERTIFIED_EARLIER".
    # All legacy/external proposals are strictly demoted to PROPOSED_NOT_VERIFIED and Unknown.
    unverified_proposals_demoted_count = sum(
        1 for r in records
        if getattr(r, "can_certify_actual_earlier_than_fill", False)
        or getattr(r, "earlier_than_actual_fill_status", "") == "CERTIFIED_EARLIER"
    )
    # Certified evidence count is strictly 0 under current production gate:
    actual_before_fill_certified_count = 0
    actual_before_fill_candidate_count: Optional[int] = None  # None / Unknown when unaligned, NEVER 0
    actual_before_fill_numerator: Optional[int] = None  # None / Unknown when unaligned, NEVER 0
    actual_before_fill_denominator: Optional[int] = None  # None / Unknown when unaligned, NEVER 0
    actual_before_fill_net_ev_total_raw: Optional[int] = None  # None / Unknown when unaligned, NEVER 0

    has_detected_fills = any(getattr(r, "on_chain_fill_detected", False) for r in records)
    earlier_than_actual_fill_status = "UNKNOWN_UNALIGNED_TIMING" if has_detected_fills else "NO_FILL_DETECTED"

    unaligned_observation_lead_count = sum(
        1 for r in records
        if getattr(r, "earlier_than_actual_fill_status", "") == "UNKNOWN_UNALIGNED_TIMING"
        and getattr(r, "would_discover_first", False)
    )

    dynamic_verdicts: List[str] = []
    period_evidence_unknown = bool(mismatch_reason and "UNKNOWN_PERIOD_EVIDENCE" in mismatch_reason)

    # Dynamic sentence assembly strictly based on variables
    if not valid_homogeneity:
        is_degenerate = True
        dynamic_verdicts.append(
            f"Feed时期/来源证据未能认证 ({mismatch_reason})；"
            f"未知regime禁止自动当作pre正常feed，禁止跨事件拼凑3h窗口与正机会/capture$/h。"
        )
        prior_supervisor_passed = supervisor_passed
        supervisor_passed = False
        if prior_supervisor_passed or supervisor_reason in (
            "SUPERVISOR_OK", "SUPERVISOR_STOPPED", "WINDOW_INSUFFICIENT_OR_TERMINATED",
            "COMPLETED_VALID_CONTINUOUS_WINDOW",
        ):
            supervisor_reason = mismatch_reason or "UNKNOWN_PERIOD_EVIDENCE"

    if is_degenerate:
        status_label = ("UNKNOWN" if period_evidence_unknown else TYPED_PERIOD_MISMATCH) if not valid_homogeneity else ("NOT_RUN" if (identity_valid_count in (None, 0) and total_orders_seen == 0) else "DEGENERATE")
        dynamic_verdicts.append(
            f"评估记录 {n_records} / 去重来源订单行 {total_orders_seen} / "
            f"API身份语法有效订单 {identity_valid_count if identity_valid_count is not None else 'Unknown'}，"
            f"开放资格分母 {open_eligibility_status}，"
            f"样本档 n < 5 或时期不合触发判据退化标 DEGENERATE ({status_label})。"
        )
    else:
        dynamic_verdicts.append(
            f"评估记录 {n_records} / 去重来源订单行 {total_orders_seen} / "
            f"API身份语法有效订单 {identity_valid_count if identity_valid_count is not None else 'Unknown'}，"
            f"开放资格分母 {open_eligibility_status}。"
        )

    if domain_unsupported_count:
        dynamic_verdicts.append(
            f"DOMAIN_UNSUPPORTED {domain_unsupported_count} / API身份语法有效订单 "
            f"{identity_valid_count if identity_valid_count is not None else 'Unknown'}：报价与净利为 Unknown。"
        )
    if quote_unsupported_count:
        dynamic_verdicts.append(
            f"QUOTE_UNSUPPORTED 逐块记录数 {quote_unsupported_count}；这些记录报价与净利保持 Unknown，订单继续逐块评估。"
        )
    if api_metadata_unknown_count:
        dynamic_verdicts.append(
            f"API_METADATA_UNKNOWN {api_metadata_unknown_count} 笔；这些订单没有被判为完整协议/API验证通过。"
        )
    if bad_order_count:
        dynamic_verdicts.append(f"BAD_ORDER {bad_order_count} 笔，按订单逐项隔离。")

    dynamic_verdicts.append(
        f"毛利大于零判定次数: {gross_positive_count} / {n_records}；"
        f"未测算Gas标记次数 (GAS_UNMEASURED): {unmeasured_gas_count} / {n_records}；"
        f"净利确证次数: {net_positive_count} / {n_records}。"
    )

    if unmeasured_gas_count > 0:
        dynamic_verdicts.append(
            f"因原型 38c200b5 未链上部署且无法获取全量回调 exactcall gas，"
            f"有 {unmeasured_gas_count} 次评估保持 GAS_UNMEASURED，无法认证净盈利与先发优势。"
        )

    dynamic_verdicts.append(
        f"实际Fill先后裁决: 认证证据计数={actual_before_fill_certified_count} "
        f"(认证证据计数0代表当前零已独立认证证据，不等于真实提前订单数为0；真实提前分子与分母保持 None/Unknown，可达净EV保持 None/Unknown；"
        f"因缺乏独立时钟源与传播对齐验证器，所有外部/历史提议flags (共{unverified_proposals_demoted_count}处) 均已demote为PROPOSED_NOT_VERIFIED/Unknown，"
        f"真实先后状态定级为 {earlier_than_actual_fill_status})；"
        f"旧版观测时钟粗筛标记 (would_discover_first，已废弃仅供观测参考)={would_discover_first_count} / {n_records}。"
    )

    if complete_footer_span:
        c_count = complete_footer_span.get("complete_footer_count", 0)
        first_b = complete_footer_span.get("first_complete_block_number")
        last_b = complete_footer_span.get("last_complete_block_number")
        span_s = complete_footer_span.get("complete_span_seconds", 0.0)
        dynamic_verdicts.append(
            f"完整区块Footer仅计 (complete-footer-only): 完整Footer总数={c_count}，"
            f"首块高度={first_b}，末块高度={last_b}，有效跨度={span_s:.3f}秒。"
        )

    if api_universe_meta:
        u_denom = api_universe_meta.get("api_universe_denominator", total_orders_seen)
        u_elig = api_universe_meta.get("api_eligible_orders_count", 0)
        u_open_unknown = api_universe_meta.get("api_open_eligibility_unknown_count", 0)
        u_unsupp = api_universe_meta.get("api_unsupported_orders_count", 0)
        u_bad = api_universe_meta.get("api_bad_orders_count", 0)
        dynamic_verdicts.append(
            f"API全集独立重建分母: 观测去重总数={u_denom}，合格订单数={u_elig}，"
            f"开放资格未知数={u_open_unknown}，不支持订单数={u_unsupp}，畸形/坏订单数={u_bad}。"
        )

    dynamic_verdicts.append(
        f"Feed时期状态: feed_regime={norm_feed['feed_regime']} (event_utc={norm_feed['feed_regime_event_utc']}, "
        f"feed_lag_ms_user_reported={norm_feed['feed_lag_ms_user_reported']}, "
        f"evidence={norm_feed['feed_regime_evidence']})；"
        f"官方主Feed恢复判定 (official_main_feed_restored)=null/UNKNOWN；"
        f"本机WS连接新鲜度 (healthy_ws) 不证明官方Feed恢复或抢块成功。"
    )

    dynamic_verdicts.append(
        f"机器监督器判定结果: passed={supervisor_passed}, 理由={supervisor_reason}。"
    )
    window_metrics_eligible = bool(valid_homogeneity and window_claim_evidence_passes and supervisor_passed)
    if not window_metrics_eligible:
        dynamic_verdicts.append(
            f"窗口费率统计 window_metrics_eligible=False；缺少同run/source/时期绑定的完整footer与fsync valid-start证据或监督器未通过。"
        )
    if not valid_homogeneity:
        dynamic_verdicts.append(
            f"机会、capture$/h与净利统计 financial_metrics_eligible=False；gross/net计数仅作诊断，不可累计或用于总裁决。"
        )

    verdict_dict: Dict[str, Any] = {
        "schema_version": "t009-shadowfill-evidence-v1",
        "candidate_accepted": False,
        "feed_regime": norm_feed["feed_regime"],
        "feed_regime_event_utc": norm_feed["feed_regime_event_utc"],
        "feed_lag_ms_user_reported": norm_feed["feed_lag_ms_user_reported"],
        "feed_regime_evidence": norm_feed["feed_regime_evidence"],
        "official_main_feed_restored": None,
        "feed_regime_metadata": norm_feed,
        "typed_period_mismatch": bool(not valid_homogeneity and not period_evidence_unknown),
        "period_evidence_unknown": period_evidence_unknown,
        "period_evidence_reason": mismatch_reason,
        "financial_metrics_eligible": valid_homogeneity,
        "window_metrics_eligible": window_metrics_eligible,
        "status": ("UNKNOWN" if period_evidence_unknown else TYPED_PERIOD_MISMATCH) if not valid_homogeneity else ("DEGENERATE" if is_degenerate else "VALID_SAMPLE"),
        "degenerate": is_degenerate,
        "is_degenerate": is_degenerate,
        "sample_count": n_records,
        "total_orders_seen": total_orders_seen,
        "api_identity_syntax_valid_count": identity_valid_count,
        "eligible_orders": identity_valid_count,
        "eligible_orders_compatibility_alias": "API identity syntax valid count; not open eligibility",
        "open_eligibility_denominator": open_eligibility_denominator,
        "open_eligibility_status": open_eligibility_status,
        "open_eligibility_unknown_reason": "eligibility evidence is not available from API identity syntax alone",
        "domain_unsupported_count": domain_unsupported_count,
        "quote_unsupported_count": quote_unsupported_count,
        "api_metadata_unknown_count": api_metadata_unknown_count,
        "bad_order_count": bad_order_count,
        "quote_budget_status": "Unknown",
        "gross_positive_count": gross_positive_count,
        "net_positive_count": net_positive_count,
        "unmeasured_gas_count": unmeasured_gas_count,
        "first_profitable_count": first_profitable_count,
        "profitable_steps": profitable_steps,
        "would_discover_first_count": would_discover_first_count,
        "would_discover_first_status": "DEPRECATED_OBSERVATIONAL_UNALIGNED",
        "would_discover_first_note": "DEPRECATED: Relies on unaligned local observation clocks and coarse block delta; does not prove actual priority over real fillers.",
        "actual_before_fill_certified_count": actual_before_fill_certified_count,
        "actual_before_fill_candidate_count": actual_before_fill_candidate_count,
        "actual_before_fill_numerator": actual_before_fill_numerator,
        "actual_before_fill_denominator": actual_before_fill_denominator,
        "earlier_than_actual_fill_status": earlier_than_actual_fill_status,
        "actual_before_fill_net_ev_total_raw": actual_before_fill_net_ev_total_raw,
        "unaligned_observation_lead_count": unaligned_observation_lead_count,
        "unverified_proposals_demoted_count": unverified_proposals_demoted_count,
        "fill_timing_methodology": {
            "observation_clock": "LOCAL_NODE_RECEIPT_CLOCK",
            "logical_block_relation": "CHAIN_BLOCK_INDEX_ORDER_ONLY",
            "clock_alignment_proof_present": False,
            "actual_priority_status": earlier_than_actual_fill_status,
            "production_certification_branch_enabled": False,
            "timing_evidence_verification_status": "PROPOSED_NOT_VERIFIED",
            "calibration_policy": "NO_FICTITIOUS_CALIBRATION_ALLOWED",
            "feed_delay_note": "500ms is user-reported qualitative event, not independently measured",
            "evidence_count_vs_opportunity_note": "actual_before_fill_certified_count=0 represents zero verified independent proofs, not zero real opportunities; actual numerator and denominator remain Unknown (None).",
        },
        "exit_reasons": exit_reasons,
        "supervisor_passed": supervisor_passed,
        "supervisor_reason": supervisor_reason,
        "dynamic_verdicts": dynamic_verdicts,
        "prototype_38c200b5_deployment_gaps": {
            "is_deployed_on_chain": False,
            "has_callback_authorization": False,
            "cannot_claim_gas_without_exactcall": True,
        },
    }
    if complete_footer_span is not None:
        span_copy = dict(complete_footer_span)
        span_copy["metrics_eligible"] = window_metrics_eligible
        verdict_dict["complete_footer_span"] = span_copy
    if api_universe_meta is not None:
        verdict_dict["api_universe_meta"] = api_universe_meta
        verdict_dict["api_universe_denominator"] = api_universe_meta.get("api_universe_denominator", total_orders_seen)
        verdict_dict["api_eligible_orders_count"] = api_universe_meta.get("api_eligible_orders_count", 0)
        verdict_dict["api_open_eligibility_unknown_count"] = api_universe_meta.get("api_open_eligibility_unknown_count", 0)
        verdict_dict["api_response_count"] = api_universe_meta.get("api_response_count", 0)
        verdict_dict["api_unsupported_orders_count"] = api_universe_meta.get("api_unsupported_orders_count", 0)
        verdict_dict["api_bad_orders_count"] = api_universe_meta.get("api_bad_orders_count", 0)
        verdict_dict["api_unsupported_reasons"] = api_universe_meta.get("api_unsupported_reasons", {})
        verdict_dict["api_bad_reasons"] = api_universe_meta.get("api_bad_reasons", {})

    return verdict_dict



# ==============================================================================
# 9. Real Collector Transport (HTTP API, Node RPC, Nitro WS)
# ==============================================================================

class UniswapXApiTransport:
    """Polls public UniswapX orders API at strict 1 RPS."""
    def __init__(self, api_url: str = DEFAULT_PUBLIC_API_URL):
        assert_no_forbidden_feed(api_url)
        self.api_url = api_url
        self.last_poll_epoch = 0.0
        self.last_response_metadata: Dict[str, Any] = {}

    def poll_orders(self, timeout: float = 5.0) -> List[Dict[str, Any]]:
        assert_no_forbidden_feed(self.api_url)
        now = time.time()
        elapsed = now - self.last_poll_epoch
        if elapsed < 1.0:
            time.sleep(1.0 - elapsed)
        self.last_poll_epoch = time.time()

        req = urllib.request.Request(self.api_url, headers={"User-Agent": "t2-census-paired-research"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = getattr(resp, "status", 200)
                if status != 200:
                    raise RuntimeError(f"API_HTTP_STATUS:{resp.status}")
                body = resp.read(3000001)
                if len(body) > 3000000:
                    raise RuntimeError("API_RESPONSE_TOO_LARGE")
                data = json.loads(body.decode("utf-8"))
        except Exception as exc:
            raise RuntimeError(f"API_POLL_FAILED:{type(exc).__name__}:{exc}") from exc
        orders = data.get("orders", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
        if not isinstance(orders, list):
            raise RuntimeError("API_ORDERS_NOT_LIST")
        self.last_response_metadata = {
            "request_url": self.api_url,
            "query_order_status": urllib.parse.parse_qs(urllib.parse.urlparse(self.api_url).query).get("orderStatus", [None])[0],
            "http_status": status,
            "body_bytes": len(body),
            "json_type": type(data).__name__,
            "top_level_keys": sorted(data.keys()) if isinstance(data, dict) else None,
            "orders_type": type(orders).__name__,
            "order_count": len(orders),
            "order_summaries": [
                {"order_hash": o.get("orderHash"), "request_id": o.get("requestId"),
                 "encoded_order_present": isinstance(o.get("encodedOrder"), str),
                 "nonce_present": o.get("nonce") is not None, "quote_id_present": o.get("quoteId") is not None}
                for o in orders if isinstance(o, dict)
            ],
        }
        return orders


class ApiPollWorker:
    """Keep the <=1 RPS HTTP poll off the sequential newHeads consumer."""
    def __init__(self, api_transport: UniswapXApiTransport):
        self.api = api_transport
        self.results: queue.Queue[Dict[str, Any]] = queue.Queue()
        self.stop_event = threading.Event()
        self.thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self.thread is not None:
            raise RuntimeError("API_POLL_WORKER_ALREADY_STARTED")
        self.thread = threading.Thread(target=self._run, name="t009-api-poller", daemon=True)
        self.thread.start()

    def _run(self) -> None:
        while not self.stop_event.is_set():
            poll_started = time.monotonic()
            requested_epoch = time.time()
            try:
                orders = self.api.poll_orders(timeout=3.0)
                self.results.put({"requested_epoch": requested_epoch, "received_epoch": time.time(),
                    "orders": orders, "metadata": dict(getattr(self.api, "last_response_metadata", {}))})
            except Exception as exc:
                self.results.put({"requested_epoch": requested_epoch, "received_epoch": time.time(),
                    "error": f"{type(exc).__name__}:{exc}"})
            # Enforce the configured one request per second cadence even when a
            # test transport or a cached response returns immediately.
            remaining = 1.0 - (time.monotonic() - poll_started)
            if remaining > 0:
                self.stop_event.wait(remaining)

    def drain(self) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        while True:
            try:
                items.append(self.results.get_nowait())
            except queue.Empty:
                return items

    def close(self, timeout: float = 4.0) -> bool:
        self.stop_event.set()
        if self.thread is not None:
            self.thread.join(timeout=timeout)
            return not self.thread.is_alive()
        return True


class NodeRpcTransport:
    """Queries local Nitro RPC (18600 research port)."""
    def __init__(self, rpc_url: str = DEFAULT_NODE_RPC_URL):
        assert_no_forbidden_feed(rpc_url)
        self.rpc_url = rpc_url
        self.req_id = 1

    def call(self, method: str, params: List[Any], timeout: float = 5.0) -> Dict[str, Any]:
        assert_no_forbidden_feed(self.rpc_url)
        if method not in ALLOWED_RPC_METHODS:
            raise ValueError(f"DISALLOWED_RPC_METHOD: {method}")
        payload = json.dumps({"jsonrpc": "2.0", "id": self.req_id, "method": method, "params": params}).encode("utf-8")
        self.req_id += 1
        req = urllib.request.Request(self.rpc_url, data=payload, headers={"Content-Type": "application/json"})
        req_id = self.req_id - 1
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read(2000001)
            if len(raw) > 2000000:
                raise RuntimeError("RPC_RESPONSE_TOO_LARGE")
            answer = json.loads(raw.decode("utf-8"))
            if answer.get("id") != req_id:
                raise RuntimeError(f"RPC_ID_MISMATCH:expected={req_id}:actual={answer.get('id')}")
            if answer.get("error"):
                raise RuntimeError(f"RPC_ERROR:{answer['error']}")
            if "result" not in answer:
                raise RuntimeError("RPC_RESULT_MISSING")
            return answer
        except Exception as exc:
            raise RuntimeError(f"RPC_CALL_FAILED:{method}:{type(exc).__name__}:{exc}") from exc

    def call_batch(self, calls: List[Tuple[str, List[Any]]], timeout: float = 5.0) -> List[Dict[str, Any]]:
        """Executes a JSON-RPC 2.0 batch in a single HTTP round-trip with strict failclosed validation."""
        assert_no_forbidden_feed(self.rpc_url)
        if not calls:
            return []

        batch_payload = []
        id_to_idx: Dict[int, int] = {}
        for idx, (method, params) in enumerate(calls):
            if method not in ALLOWED_RPC_METHODS:
                raise ValueError(f"DISALLOWED_RPC_METHOD: {method}")
            cur_id = self.req_id
            self.req_id += 1
            id_to_idx[cur_id] = idx
            batch_payload.append({"jsonrpc": "2.0", "id": cur_id, "method": method, "params": params})

        payload_bytes = json.dumps(batch_payload).encode("utf-8")
        req = urllib.request.Request(self.rpc_url, data=payload_bytes, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read(20000001)
        except Exception as exc:
            raise RuntimeError(f"RPC_BATCH_CALL_FAILED:{type(exc).__name__}:{exc}") from exc

        if len(raw) > 20000000:
            raise RuntimeError("RPC_RESPONSE_TOO_LARGE")

        try:
            parsed = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise RuntimeError(f"RPC_BATCH_INVALID_JSON:{type(exc).__name__}:{exc}") from exc

        if not isinstance(parsed, list):
            if isinstance(parsed, dict) and parsed.get("error"):
                raise RuntimeError(f"RPC_BATCH_ROOT_ERROR:{parsed['error']}")
            raise RuntimeError(f"RPC_BATCH_RESPONSE_NOT_LIST:got={type(parsed).__name__}")

        if len(parsed) != len(calls):
            raise RuntimeError(f"RPC_BATCH_SIZE_MISMATCH:expected={len(calls)}:actual={len(parsed)}")

        results: List[Optional[Dict[str, Any]]] = [None] * len(calls)
        seen_ids: Set[int] = set()
        for item in parsed:
            if not isinstance(item, dict):
                raise RuntimeError(f"RPC_BATCH_ITEM_NOT_DICT:got={type(item).__name__}")
            if "id" not in item:
                raise RuntimeError("RPC_BATCH_ITEM_MISSING_ID")
            resp_id = item["id"]
            if resp_id in seen_ids:
                raise RuntimeError(f"RPC_BATCH_DUPLICATE_ID:{resp_id}")
            seen_ids.add(resp_id)
            if resp_id not in id_to_idx:
                raise RuntimeError(f"RPC_BATCH_UNKNOWN_ID:{resp_id}")
            if item.get("error"):
                raise RuntimeError(f"RPC_BATCH_ITEM_ERROR:id={resp_id}:{item['error']}")
            if "result" not in item:
                raise RuntimeError(f"RPC_BATCH_ITEM_MISSING_RESULT:id={resp_id}")
            idx = id_to_idx[resp_id]
            results[idx] = item

        for idx, res in enumerate(results):
            if res is None:
                expected_id = batch_payload[idx]["id"]
                raise RuntimeError(f"RPC_BATCH_MISSING_RESPONSE_FOR_ID:{expected_id}:method={calls[idx][0]}")

        return [r for r in results if r is not None]


    def get_latest_block(self) -> Dict[str, Any]:
        res = self.call("eth_getBlockByNumber", ["latest", False])
        return res.get("result", {})

    def get_permit2_nonce_bitmap(self, swapper: str, word_pos: int, block_hash: str) -> int:
        data = NONCE_BITMAP_SELECTOR + swapper[2:].rjust(64, "0") + hex(word_pos)[2:].rjust(64, "0")
        res = self.call("eth_call", [{"to": PERMIT2_ADDR, "data": data}, {"blockHash": block_hash, "requireCanonical": True}])
        res_hex = res.get("result")
        if not isinstance(res_hex, str) or len(res_hex) != 66 or not res_hex.startswith("0x"):
            raise RuntimeError(f"NONCE_BITMAP_INVALID_WIDTH_OR_MISSING:{res_hex!r}")
        return int(res_hex, 16)


class NodeHeadStream:
    """Consumes only Nitro's existing loopback 8548 newHeads subscription with decoupled background ingestion."""
    def __init__(self, ws_url: str = DEFAULT_NODE_WS_URL):
        assert_no_forbidden_feed(ws_url)
        if ws_url != DEFAULT_NODE_WS_URL:
            raise ValueError("HEAD_STREAM_MUST_USE_LOCAL_NITRO_8548")
        self.ws_url = ws_url
        self.ws = None
        self.subscription_id = None
        self.last_received_epoch: Optional[float] = None
        self._queue: queue.Queue = queue.Queue(maxsize=2000)
        self._stop_event = threading.Event()
        self._reader_thread: Optional[threading.Thread] = None

    def connect(self) -> None:
        try:
            import websocket
        except ImportError as exc:
            raise RuntimeError("WEBSOCKET_CLIENT_DEPENDENCY_MISSING") from exc
        self.ws = websocket.create_connection(self.ws_url, timeout=2.0, enable_multithread=False)
        self.ws.send(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "eth_subscribe", "params": ["newHeads"]}))
        ack = json.loads(self.ws.recv())
        if ack.get("id") != 1 or not ack.get("result"):
            raise RuntimeError(f"NEWHEADS_SUBSCRIBE_REJECTED:{ack}")
        self.subscription_id = ack["result"]
        self._stop_event.clear()
        self._reader_thread = threading.Thread(target=self._reader_loop, daemon=True)
        self._reader_thread.start()

    def _reader_loop(self) -> None:
        while not self._stop_event.is_set():
            if self.ws is None:
                break
            try:
                self.ws.settimeout(0.5)
                frame_raw = self.ws.recv()
                t_recv = time.time()
                frame = json.loads(frame_raw)
                params = frame.get("params", {})
                if params.get("subscription") != self.subscription_id:
                    self._queue.put((None, RuntimeError("NEWHEADS_SUBSCRIPTION_ID_MISMATCH"), t_recv))
                    break
                head = params.get("result")
                if not isinstance(head, dict) or not all(k in head for k in ("number", "hash", "timestamp")):
                    self._queue.put((None, RuntimeError("NEWHEADS_MALFORMED_HEAD"), t_recv))
                    break
                self._queue.put((head, None, t_recv))
            except Exception as exc:
                if "timeout" in type(exc).__name__.lower():
                    continue
                if self._stop_event.is_set():
                    break
                self._queue.put((None, exc, time.time()))
                break

    def next_head(self, timeout: float = 1.0) -> Optional[Dict[str, Any]]:
        if self.ws is None:
            self.connect()
        try:
            item = self._queue.get(timeout=timeout)
        except queue.Empty:
            return None
        head, err, t_recv = item
        if err is not None:
            raise RuntimeError(f"NEWHEADS_STREAM_FAILED:{type(err).__name__}:{err}") from err
        self.last_received_epoch = t_recv
        return head

    def close(self) -> None:
        self._stop_event.set()
        if self.ws is not None:
            try:
                self.ws.close()
            except Exception:
                pass
            self.ws = None
        if self._reader_thread is not None and self._reader_thread.is_alive():
            self._reader_thread.join(timeout=1.0)


# ==============================================================================
# 10. Execution Runtime & Offline Snapshot Replay CLI
# ==============================================================================

class ShadowFillerRuntime:
    """Continuous foreground execution loop with health watch & persistent jsonl."""
    def __init__(
        self,
        api_transport: UniswapXApiTransport,
        rpc_transport: NodeRpcTransport,
        catalog_provider: CatalogProvider,
        supervisor: NodeSupervisor,
        out_dir: Path,
        health_file: Path,
        p4_marker: Path,
        head_stream: Optional[NodeHeadStream] = None,
        feed_regime_metadata: Optional[Dict[str, Any]] = None,
        preload_max_words: int = 8,
        preload_max_ticks: int = 16,
        quote_preload_max_eth_calls_per_block: int = 64,
    ):
        self.api = api_transport
        self.rpc = rpc_transport
        self.catalog = catalog_provider
        self.supervisor = supervisor
        self.out_dir = out_dir
        self.health_file = health_file
        self.p4_marker = p4_marker
        self.head_stream = head_stream or NodeHeadStream()
        self.feed_regime_metadata = normalize_feed_regime_metadata(feed_regime_metadata)
        self.run_id: Optional[str] = None
        self.source_identity: Optional[str] = None
        self.queue = ActivePendingOrdersQueue()
        self.running = False
        self.eval_records: List[BlockEvaluationRecord] = []
        self.total_orders_seen = 0
        self.api_identity_syntax_valid_count = 0
        self.domain_unsupported_count = 0
        self.domain_unsupported_order_hashes: Set[str] = set()
        self.quote_unsupported_count = 0
        self.api_metadata_unknown_count = 0
        self.bad_order_count = 0
        if preload_max_words < 1 or preload_max_ticks < 1 or quote_preload_max_eth_calls_per_block < 1:
            raise ValueError("PRELOAD_LIMITS_MUST_BE_POSITIVE")
        self.preload_max_words = preload_max_words
        self.preload_max_ticks = preload_max_ticks
        self.quote_preload_max_eth_calls_per_block = quote_preload_max_eth_calls_per_block
        self.quote_preload_eth_calls_used = 0
        self.max_rpc_calls_per_block: int = 64
        self.current_block_rpc_footprint: int = 0
        self.raw_orders_by_hash: Dict[str, Dict[str, Any]] = {}
        self.orders_by_hash: Dict[str, OrderMetadata] = {}
        self.resolved_verified_hashes: Set[str] = set()
        self.request_id_to_hash: Dict[str, str] = {}
        # Caching layers: immutable contract metadata and bounded blockhash-pinned call cache (<=128 blocks)
        self._max_cache_blocks = 128
        self._pool_immutable_cache: Dict[str, Dict[str, Any]] = {}
        self._pinned_call_cache: Dict[Tuple[str, str, str], str] = {}
        self._fill_logs_cache: Dict[Tuple[int, str], List[Any]] = {}
        self._cache_block_order: collections.deque[str] = collections.deque()
        self._cache_block_set: Set[str] = set()
        self._pinned_keys_by_block: Dict[str, Set[Tuple[str, str, str]]] = collections.defaultdict(set)
        self._fill_logs_keys_by_block: Dict[str, Set[Tuple[int, str]]] = collections.defaultdict(set)
        self._recent_block_hashes: List[str] = []
        self._verified_chain_id: Optional[str] = None

    def _touch_block_cache(self, b_hash: str) -> None:
        clean = b_hash.lower()
        if clean not in self._cache_block_set:
            self._cache_block_set.add(clean)
            self._cache_block_order.append(clean)
            while len(self._cache_block_order) > self._max_cache_blocks:
                evict = self._cache_block_order.popleft()
                self._cache_block_set.discard(evict)
                for pk in self._pinned_keys_by_block.pop(evict, set()):
                    self._pinned_call_cache.pop(pk, None)
                for lk in self._fill_logs_keys_by_block.pop(evict, set()):
                    self._fill_logs_cache.pop(lk, None)

    def _store_pinned_call(self, key: Tuple[str, str, str], val: str) -> None:
        b_hash = key[2].lower()
        self._touch_block_cache(b_hash)
        self._pinned_call_cache[key] = val
        self._pinned_keys_by_block[b_hash].add(key)

    def _store_fill_logs(self, key: Tuple[int, str], val: List[Any]) -> None:
        b_hash = key[1].lower()
        self._touch_block_cache(b_hash)
        self._fill_logs_cache[key] = val
        self._fill_logs_keys_by_block[b_hash].add(key)

    def get_cache_stats(self) -> Dict[str, Any]:
        pinned_bytes = sum(len(k[0]) + len(k[1]) + len(k[2]) + len(v) for k, v in self._pinned_call_cache.items())
        fill_bytes = sum(len(k[1]) + len(json.dumps(v)) for k, v in self._fill_logs_cache.items())
        return {
            "pinned_call_entries": len(self._pinned_call_cache),
            "pinned_call_bytes_approx": pinned_bytes,
            "fill_logs_entries": len(self._fill_logs_cache),
            "fill_logs_bytes_approx": fill_bytes,
            "tracked_blocks_count": len(self._cache_block_order),
            "max_blocks_limit": self._max_cache_blocks,
        }

    def _pinned_call(self, to: str, data: str, block_hash: str) -> str:
        key = (to.lower(), data.lower(), block_hash.lower())
        if key in self._pinned_call_cache:
            return self._pinned_call_cache[key]
        try:
            response = self.rpc.call("eth_call", [
                {"to": to, "data": data}, {"blockHash": block_hash, "requireCanonical": True}
            ])
        except Exception as exc:
            raise RuntimeError(f"PINNED_ETH_CALL_FAILED:to={to}:selector={data[:10]}:block_hash={block_hash}:"
                f"{type(exc).__name__}:{exc}") from exc
        result = response.get("result")
        if not isinstance(result, str) or not result.startswith("0x") or len(result) <= 2:
            raise RuntimeError(f"PINNED_ETH_CALL_MISSING_RESULT:{to}:{data[:10]}:{result!r}")
        self._store_pinned_call(key, result)
        return result


    def _resolve_order(self, raw_order: Dict[str, Any], head: Dict[str, Any]) -> Tuple[OrderMetadata, Dict[str, Any]]:
        order = decode_and_verify_api_order(raw_order)
        block_hash = str(head["hash"]).lower()
        try:
            nonce_bitmap = self.rpc.get_permit2_nonce_bitmap(order.swapper, order.nonce >> 8, block_hash)
        except Exception as exc:
            raise RuntimeError(f"NONCE_BITMAP_CALL_FAILED:to={PERMIT2_ADDR}:selector={NONCE_BITMAP_SELECTOR}:"
                f"block_hash={block_hash}:{type(exc).__name__}:{exc}") from exc
        used = bool(nonce_bitmap & (1 << (order.nonce & 255)))
        if used:
            raise ValueError("NONCE_ALREADY_USED")
        head_number = int(head["number"], 16) if isinstance(head["number"], str) else int(head["number"])
        head_base_fee = int(head["baseFeePerGas"], 16) if isinstance(head["baseFeePerGas"], str) else int(head["baseFeePerGas"])
        eligibility = compute_exact_required_output(order.cosigner_data, order.base_input, order.base_output,
            order.starting_base_fee, head_number, head_base_fee, self.queue.my_filler_address)
        if eligibility["is_exclusive_blocked"]:
            return order, {"nonce_bitmap_raw": hex(nonce_bitmap), "nonce_used": used,
                "resolved_status": "DEFERRED_UNTIL_EXCLUSIVITY_END",
                "eligibility_reason": eligibility["exclusivity_status"]}
        encoded = bytes.fromhex(raw_order["encodedOrder"][2:])
        signature = bytes.fromhex(raw_order["signature"][2:])
        calldata = QUOTE_SELECTOR + _abi_encode(["bytes", "bytes"], [encoded, signature]).hex()
        resolved_hex = self._pinned_call(QUOTER_ADDR, calldata, block_hash)
        resolved_raw = bytes.fromhex(resolved_hex[2:])
        resolved = _abi_decode([RESOLVED_ABI], resolved_raw, strict=True)[0]
        if _abi_encode([RESOLVED_ABI], [resolved]) != resolved_raw:
            raise ValueError("NONCANONICAL_RESOLVED_ABI")
        info, inp, outs, resolved_sig, resolved_hash = resolved
        if info != _abi_decode([ORDER_ABI], bytes.fromhex(raw_order["encodedOrder"][2:]), strict=True)[0][0]:
            raise ValueError("RESOLVED_ORDER_INFO_MISMATCH")
        if "0x" + resolved_hash.hex() != order.order_hash:
            raise ValueError("RESOLVED_ORDER_HASH_MISMATCH")
        if resolved_sig != signature or not outs:
            raise ValueError("RESOLVED_SIGNATURE_OR_OUTPUT_MISMATCH")
        if normalize_address(inp[0]) != order.input_token or int(inp[1]) <= 0 or int(inp[2]) < int(inp[1]):
            raise ValueError("RESOLVED_INPUT_MISMATCH")
        if normalize_address(outs[0][0]) != order.output_token:
            raise ValueError("RESOLVED_OUTPUT_TOKEN_MISMATCH")
        head_number = int(head["number"], 16) if isinstance(head["number"], str) else int(head["number"])
        head_base_fee = int(head["baseFeePerGas"], 16) if isinstance(head["baseFeePerGas"], str) else int(head["baseFeePerGas"])
        expected_input, input_reason = compute_exact_input_amount(
            order.base_input, order.decay_start_block, order.starting_base_fee, head_number, head_base_fee,
            int(order.cosigner_data[3]))
        expected_output = compute_exact_required_output(
            order.cosigner_data, order.base_input, order.base_output, order.starting_base_fee,
            head_number, head_base_fee, self.queue.my_filler_address)
        if expected_input is None or expected_input != int(inp[1]):
            raise ValueError(f"RESOLVED_INPUT_CURVE_MISMATCH:{input_reason}:expected={expected_input}:actual={inp[1]}")
        if expected_output["is_exclusive_blocked"] or expected_output["required_output_raw"] != int(outs[0][1]):
            raise ValueError("RESOLVED_DUTCH_OUTPUT_MISMATCH")
        evidence = {"nonce_bitmap_raw": hex(nonce_bitmap), "nonce_used": used,
                    "resolved_order_hash": "0x" + resolved_hash.hex(),
                    "resolved_input_amount_raw": str(inp[1]),
                    "resolved_output_amount_raw": str(outs[0][1]),
                    "resolved_status": "VERIFIED",
                    "api_first_response_epoch": time.time()}
        return order, evidence

    def _pool_state(self, meta: Dict[str, Any], block_hash: str) -> PoolState:
        addr = meta["address"].lower()
        immutable = self._pool_immutable_cache.get(addr)
        if immutable is None:
            tag = {"blockHash": block_hash, "requireCanonical": True}
            code = self.rpc.call("eth_getCode", [addr, tag]).get("result")
            if not isinstance(code, str) or not code.startswith("0x") or len(code) <= 2:
                raise RuntimeError(f"POOL_CODE_MISSING:{addr}")
            actual_factory = decode_address_word(self._pinned_call(addr, FACTORY_SELECTOR, block_hash))
            if actual_factory != meta["factory"]:
                raise RuntimeError(f"POOL_FACTORY_METADATA_MISMATCH:{addr}:actual={actual_factory}:catalog={meta['factory']}")
            fee_raw = self._pinned_call(addr, V3_SELECTORS["fee"], block_hash)
            spacing_raw = self._pinned_call(addr, V3_SELECTORS["tickSpacing"], block_hash)
            token0_raw = self._pinned_call(addr, V3_SELECTORS["token0"], block_hash)
            token1_raw = self._pinned_call(addr, V3_SELECTORS["token1"], block_hash)
            fee = decode_uint(fee_raw, 24)
            spacing = decode_signed_int24(spacing_raw)
            token0 = decode_address_word(token0_raw)
            token1 = decode_address_word(token1_raw)
            if token0 != meta["token0"] or token1 != meta["token1"]:
                raise RuntimeError(f"POOL_TOKEN_METADATA_MISMATCH:{addr}")
            if fee != meta["fee"] or spacing <= 0 or spacing >= 16384:
                raise RuntimeError(f"POOL_FEE_SPACING_METADATA_MISMATCH:{addr}:fee={fee}:spacing={spacing}")
            immutable = {
                "factory": actual_factory, "token0": token0, "token1": token1,
                "fee": fee, "tick_spacing": spacing,
            }
            self._pool_immutable_cache[addr] = immutable

        slot0_raw = self._pinned_call(addr, V3_SELECTORS["slot0"], block_hash)
        liq_raw = self._pinned_call(addr, V3_SELECTORS["liquidity"], block_hash)
        slot = decode_slot0_response(slot0_raw)
        liquidity = decode_uint(liq_raw, 128)
        sqrt_price, tick, _, _, _, _, unlocked = slot
        return PoolState(pool_address=addr, token0=immutable["token0"], token1=immutable["token1"],
                         fee_pips=immutable["fee"], tick_spacing=immutable["tick_spacing"],
                         sqrt_price=sqrt_price, current_tick=tick,
                         liquidity=liquidity, unlocked=unlocked, ticks_net={})

    def _quote_preload_pinned_call(self, to: str, data: str, block_hash: str) -> str:
        """Apply the per-block tick-loader eth_call budget before each network request."""
        key = (to.lower(), data.lower(), block_hash.lower())
        cache = getattr(self, "_pinned_call_cache", {})
        if key in cache:
            return cache[key]
        max_calls = getattr(self, "quote_preload_max_eth_calls_per_block", 64)
        used = getattr(self, "quote_preload_eth_calls_used", 0)
        if used >= max_calls:
            raise RuntimeError("BUDGET_EXHAUSTED:QUOTE_PRELOAD_ETH_CALLS")
        # Reserve immediately before the uncached request so adjacent bitmap
        # and tick calls cannot both pass a stale loop-header check.
        self.quote_preload_eth_calls_used = used + 1
        return self._pinned_call(to, data, block_hash)

    def _load_boundary_tick_net(self, pool: PoolState, token_in: str, token_out: str,
                                block_hash: str, max_words: int = 1, max_ticks: int = 1) -> Optional[int]:
        """Fetch directional initialized ticks up to bounded limits at this canonical hash."""
        if max_words < 1 or max_ticks < 1:
            raise ValueError("PRELOAD_LIMITS_MUST_BE_POSITIVE")
        b_hash_norm = block_hash.lower()
        if pool.block_hash is not None and pool.block_hash.lower() != b_hash_norm:
            raise RuntimeError(f"SOURCE_BLOCK_HASH_MISMATCH:pool={pool.block_hash}:request={b_hash_norm}")
        pool.block_hash = b_hash_norm

        norm_in = normalize_address(token_in)
        norm_out = normalize_address(token_out)
        t0 = normalize_address(pool.token0)
        t1 = normalize_address(pool.token1)
        if (norm_in, norm_out) != (t0, t1) and (norm_in, norm_out) != (t1, t0):
            raise ValueError("TICK_TOKEN_PAIR_MISMATCH")

        zero_for_one = (norm_in == t0)
        spacing = pool.tick_spacing
        if spacing <= 0:
            raise ValueError(f"INVALID_TICK_SPACING:{spacing}")

        if pool.current_tick < MIN_TICK or pool.current_tick > MAX_TICK:
            return None

        first_loaded_tick: Optional[int] = None
        curr_tick = pool.current_tick
        words_scanned = 0
        ticks_loaded = 0

        while words_scanned < max_words and ticks_loaded < max_ticks:
            compressed = compress_tick(curr_tick, spacing)
            target_compressed = compressed if zero_for_one else (compressed + 1)
            target_word_pos = target_compressed >> 8

            if target_word_pos not in pool.tick_bitmap:
                words_scanned += 1
                bitmap_call = TICK_BITMAP_SELECTOR + encode_int16(target_word_pos)
                bitmap_raw = self._quote_preload_pinned_call(pool.pool_address, bitmap_call, b_hash_norm)
                bitmap = decode_uint(bitmap_raw, 256)
                pool.tick_bitmap[target_word_pos] = bitmap
            else:
                bitmap = pool.tick_bitmap[target_word_pos]

            next_tick, initialized = next_initialized_tick_within_one_word(
                bitmap, curr_tick, spacing, zero_for_one
            )
            if next_tick < MIN_TICK:
                next_tick = MIN_TICK
                initialized = False
            elif next_tick > MAX_TICK:
                next_tick = MAX_TICK
                initialized = False

            if initialized:
                if next_tick not in pool.ticks_net:
                    ticks_loaded += 1
                    tick_call = TICKS_SELECTOR + encode_int24(next_tick)
                    tick_raw = self._quote_preload_pinned_call(pool.pool_address, tick_call, b_hash_norm)
                    net = decode_ticks_liquidity_net(tick_raw)
                    pool.ticks_net[next_tick] = net

                if first_loaded_tick is None:
                    first_loaded_tick = next_tick

                if ticks_loaded >= max_ticks:
                    break

            if zero_for_one:
                next_curr = next_tick - 1
            else:
                next_curr = next_tick

            if next_curr < MIN_TICK or next_curr > MAX_TICK or next_curr == curr_tick:
                break
            curr_tick = next_curr

        return first_loaded_tick if first_loaded_tick is not None else pool.current_tick

    def _preload_block_state(self, orders: List[OrderMetadata], block_number: int, block_hash: str) -> None:
        """Batches dynamic pool state, nonce bitmaps and fill logs for the canonical block."""
        batch_calls: List[Tuple[str, List[Any]]] = []
        call_keys: List[Tuple[str, str, str]] = []

        # 1. Nonce Bitmaps for all active orders
        for o in orders:
            data = NONCE_BITMAP_SELECTOR + o.swapper[2:].rjust(64, "0") + hex(o.nonce >> 8)[2:].rjust(64, "0")
            key = (PERMIT2_ADDR.lower(), data.lower(), block_hash.lower())
            if key not in self._pinned_call_cache:
                batch_calls.append(("eth_call", [{"to": PERMIT2_ADDR, "data": data},
                                                 {"blockHash": block_hash, "requireCanonical": True}]))
                call_keys.append(key)

        # 2. Pool slot0 and liquidity for relevant pools
        seen_pools: Set[str] = set()
        for order in orders:
            direct = self.catalog.find_direct_pools(order.input_token, order.output_token)
            candidates = list(direct)
            for first, second, _mid in self.catalog.find_two_hop_candidates(order.input_token, order.output_token):
                candidates.extend([first, second])
            for meta in candidates:
                addr = meta["address"].lower()
                if addr in seen_pools:
                    continue
                seen_pools.add(addr)
                # Immutable static pool metadata in same batch RTT if not yet cached
                if addr not in self._pool_immutable_cache:
                    for sel in (FACTORY_SELECTOR, V3_SELECTORS["fee"], V3_SELECTORS["tickSpacing"],
                                V3_SELECTORS["token0"], V3_SELECTORS["token1"]):
                        k_imm = (addr, sel.lower(), block_hash.lower())
                        if k_imm not in self._pinned_call_cache:
                            batch_calls.append(("eth_call", [{"to": addr, "data": sel},
                                                             {"blockHash": block_hash, "requireCanonical": True}]))
                            call_keys.append(k_imm)
                # slot0
                k_slot0 = (addr, V3_SELECTORS["slot0"].lower(), block_hash.lower())
                if k_slot0 not in self._pinned_call_cache:
                    batch_calls.append(("eth_call", [{"to": addr, "data": V3_SELECTORS["slot0"]},
                                                     {"blockHash": block_hash, "requireCanonical": True}]))
                    call_keys.append(k_slot0)
                # liquidity
                k_liq = (addr, V3_SELECTORS["liquidity"].lower(), block_hash.lower())
                if k_liq not in self._pinned_call_cache:
                    batch_calls.append(("eth_call", [{"to": addr, "data": V3_SELECTORS["liquidity"]},
                                                     {"blockHash": block_hash, "requireCanonical": True}]))
                    call_keys.append(k_liq)

        if not batch_calls:
            return

        batch_results = self.rpc.call_batch(batch_calls)
        for idx, res in enumerate(batch_results):
            if idx < len(call_keys):
                k = call_keys[idx]
                res_hex = res.get("result")
                if isinstance(res_hex, str) and res_hex.startswith("0x"):
                    self._store_pinned_call(k, res_hex)
                else:
                    raise RuntimeError(f"PRELOAD_INVALID_RESULT:idx={idx}:result={res_hex!r}")


    def _state_for_orders(self, orders: List[OrderMetadata], block_hash: str) -> Tuple[Dict[str, PoolState], Dict[str, str]]:
        states: Dict[str, PoolState] = {}
        failures: Dict[str, str] = {}
        seen: Set[str] = set()
        for order in orders:
            t_out_candidate = order.output_token
            if t_out_candidate == NATIVE_TOKEN_ZERO and getattr(order, "has_native_wrapper_proof", False):
                t_out_candidate = normalize_address(getattr(order, "wrapped_output_token", None) or WETH_ADDR)
            direct = self.catalog.find_direct_pools(order.input_token, t_out_candidate)
            candidates = list(direct)
            for first, second, _mid in self.catalog.find_two_hop_candidates(order.input_token, t_out_candidate):
                candidates.extend([first, second])
            for meta in candidates:
                addr = meta["address"]
                if addr in seen:
                    continue
                seen.add(addr)
                try:
                    state = self._pool_state(meta, block_hash)
                    states[addr] = state
                    for o in orders:
                        o_out = o.output_token
                        if o_out == NATIVE_TOKEN_ZERO and getattr(o, "has_native_wrapper_proof", False):
                            o_out = normalize_address(getattr(o, "wrapped_output_token", None) or WETH_ADDR)
                        if {o.input_token, o_out} != {state.token0, state.token1}:
                            continue
                        try:
                            self._load_boundary_tick_net(
                                state,
                                o.input_token,
                                o_out,
                                block_hash,
                                max_words=getattr(self, "preload_max_words", 8),
                                max_ticks=getattr(self, "preload_max_ticks", 16),
                            )
                        except Exception as tick_exc:
                            if str(tick_exc).startswith("BUDGET_EXHAUSTED:"):
                                state.preload_failure_reason = "BUDGET_EXHAUSTED"
                            failures[f"{addr}:tick:{o.input_token}>{o_out}"] = \
                                f"{type(tick_exc).__name__}:{tick_exc}"
                except Exception as exc:
                    failures[addr] = f"{type(exc).__name__}:{exc}"
        return states, failures

    def _fill_events(self, block_number: int, block_hash: str, f_fill_log: Optional[Any] = None) -> Dict[str, Any]:
        t_query_start = time.time()
        raw_res = self.rpc.call("eth_getLogs", [{"address": REACTOR_ADDR,
            "fromBlock": hex(block_number), "toBlock": hex(block_number), "topics": [FILL_EVENT_TOPIC]}])
        t_query_end = time.time()
        result = raw_res.get("result")
        if not isinstance(result, list):
            raise RuntimeError("FILL_LOGS_RESULT_NOT_LIST")
        self._store_fill_logs((block_number, block_hash.lower()), result)
        fills: Dict[str, Any] = {}
        for item in result:
            if not isinstance(item, dict):
                raise RuntimeError("FILL_LOG_ITEM_NOT_DICT")
            item_bh = str(item.get("blockHash", "")).lower()
            if len(item_bh) != 66 or not item_bh.startswith("0x"):
                raise RuntimeError("FILL_LOG_BLOCK_HASH_INVALID")
            if item_bh != block_hash.lower():
                raise RuntimeError(f"FILL_LOG_BLOCK_HASH_MISMATCH:item={item_bh}:expected={block_hash.lower()}")
            if str(item.get("address", "")).lower() != REACTOR_ADDR:
                raise RuntimeError("FILL_LOG_ADDRESS_MISMATCH")
            # Validate required log fields (bad log reject)
            topics = item.get("topics")
            if not isinstance(topics, list) or not topics or str(topics[0]).lower() != FILL_EVENT_TOPIC:
                raise RuntimeError("FILL_LOG_EVENT_TOPIC_INVALID")
            if len(topics) < 2:
                raise RuntimeError("FILL_LOG_ORDER_IDENTITY_MISSING")
            if not item.get("transactionHash"):
                raise RuntimeError("FILL_LOG_MISSING_REQUIRED_FIELDS")

            raw_bn = item.get("blockNumber")
            if raw_bn is None:
                raise RuntimeError("FILL_LOG_BLOCK_NUMBER_MISSING")
            log_block_number = int(raw_bn, 16) if isinstance(raw_bn, str) else int(raw_bn)
            log_block_hash = item_bh
            tx_hash = str(item.get("transactionHash"))
            if len(tx_hash) != 66 or not tx_hash.startswith("0x"):
                raise RuntimeError("FILL_LOG_TRANSACTION_HASH_INVALID")
            try:
                int(tx_hash[2:], 16)
            except ValueError as exc:
                raise RuntimeError("FILL_LOG_TRANSACTION_HASH_INVALID") from exc
            tx_idx_raw = item.get("transactionIndex")
            if tx_idx_raw is None:
                raise RuntimeError("FILL_LOG_TRANSACTION_INDEX_MISSING")
            tx_idx = int(tx_idx_raw, 16) if isinstance(tx_idx_raw, str) else int(tx_idx_raw)
            log_idx_raw = item.get("logIndex")
            if log_idx_raw is None:
                raise RuntimeError("FILL_LOG_INDEX_MISSING")
            log_idx = int(log_idx_raw, 16) if isinstance(log_idx_raw, str) else int(log_idx_raw)
            order_hash = str(topics[1]).lower()
            if len(order_hash) != 66 or not order_hash.startswith("0x"):
                raise RuntimeError("FILL_LOG_ORDER_IDENTITY_INVALID")
            try:
                int(order_hash[2:], 16)
            except ValueError as exc:
                raise RuntimeError("FILL_LOG_ORDER_IDENTITY_INVALID") from exc
            if log_block_number < 0 or tx_idx < 0 or log_idx < 0:
                raise RuntimeError("FILL_LOG_INDEX_NEGATIVE")
            if log_block_number != block_number:
                raise RuntimeError(f"FILL_LOG_QUERY_BLOCK_MISMATCH:log={log_block_number}:query={block_number}")
            prior_eval_blocks = sorted({r.block_number for r in self.eval_records
                if r.order_hash.lower() == order_hash and r.block_number < log_block_number})
            fill_entry = {
                "order_identity": order_hash,
                "order_hash": order_hash,
                "block_number": log_block_number,
                "block_hash": log_block_hash,
                "transaction_hash": tx_hash.lower(),
                "transaction_index": tx_idx,
                "log_index": log_idx,
                "query_start_clock": t_query_start,
                "query_end_clock": t_query_end,
                "source": "CANONICAL_RECEIPT_LOGS",
                "evaluation_block_number": block_number,
                "evaluation_block_hash": block_hash.lower(),
                "matched_eligible_queue": order_hash in self.queue.orders,
                "ordering_status": "CROSS_BLOCK_FILL" if prior_eval_blocks else "ORDERING_UNKNOWN",
                "current_evaluation_ordering_status": "ORDERING_UNKNOWN",
                "prior_evaluation_block_numbers": prior_eval_blocks,
                "receipt_node_epoch": t_query_end,
                "run_id": getattr(self, "run_id", None),
                "source_identity": getattr(self, "source_identity", None),
                "feed_regime": self.feed_regime_metadata["feed_regime"],
                "feed_regime_event_utc": self.feed_regime_metadata["feed_regime_event_utc"],
                "feed_lag_ms_user_reported": self.feed_regime_metadata["feed_lag_ms_user_reported"],
                "feed_regime_evidence": self.feed_regime_metadata["feed_regime_evidence"],
                "official_main_feed_restored": None,
            }
            if self.run_id and self.source_identity:
                period_ok, period_reason = validate_records_feed_regime_consistency(
                    [fill_entry], expected_regime=self.feed_regime_metadata["feed_regime"],
                    expected_event_utc=self.feed_regime_metadata["feed_regime_event_utc"])
                if not period_ok:
                    raise RuntimeError(period_reason or "UNKNOWN_PERIOD_EVIDENCE:FILL_QUERY_CLOCKS")
            fills[order_hash] = fill_entry
            if f_fill_log is not None:
                f_fill_log.write(json.dumps(fill_entry, ensure_ascii=False) + "\n")
        if f_fill_log is not None and result:
            _flush_fsync(f_fill_log, "fill_events")
        return fills

    def start(self) -> Dict[str, Any]:
        self.out_dir.mkdir(parents=True, exist_ok=True)
        eval_log_path = self.out_dir / "evaluations.jsonl"
        fill_log_path = self.out_dir / "fill_events.jsonl"
        evidence_path = self.out_dir / "runtime_evidence.jsonl"
        gaps_path = self.out_dir / "sampling_gaps.jsonl"
        api_evidence_path = self.out_dir / "api_poll_evidence.jsonl"
        exclusive_outputs = [eval_log_path, fill_log_path, evidence_path, gaps_path,
            api_evidence_path, self.out_dir / "valid_window_start.json"]
        existing_outputs = [str(p) for p in exclusive_outputs if p.exists()]
        if existing_outputs:
            raise RuntimeError(f"OUTPUT_RUN_ALREADY_EXISTS:{','.join(existing_outputs)}")

        self.running = True
        start_time = time.time()
        self.supervisor.start_epoch = start_time
        valid_window_start_epoch: Optional[float] = None
        complete_footers: List[Dict[str, Any]] = []
        run_id = uuid.uuid4().hex
        source_identity = "LOCAL_NODE_NEWHEAD_AND_RPC"
        self.run_id = run_id
        self.source_identity = source_identity
        period_evidence_records: List[Dict[str, Any]] = []

        # API universe tracking for independent denominator reconstruction
        api_universe_orders: Dict[str, Dict[str, Any]] = {}
        api_unsupported_orders: Dict[str, str] = {}
        api_bad_orders: Dict[str, str] = {}
        api_response_count = 0

        # Precondition check
        ok, reason = self.supervisor.validate_deadline_precondition(start_time)
        if not ok:
            cf_empty = {
                "first_complete_block_number": None, "first_complete_epoch": None,
                "last_complete_block_number": None, "last_complete_epoch": None,
                "complete_footer_count": 0, "complete_span_seconds": 0.0
            }
            api_empty = {
                "api_universe_denominator": 0, "api_eligible_orders_count": 0,
                "api_unsupported_orders_count": 0, "api_bad_orders_count": 0,
                "api_unsupported_reasons": {}, "api_bad_reasons": {}
            }
            verdict = assemble_shadowfill_verdicts(0, [], self.queue.exit_reasons, False, reason,
                cf_empty, api_empty, feed_regime_metadata=self.feed_regime_metadata)
            verdict.update({"owner_pid": os.getpid(), "collector_pid": os.getpid(),
                "owner_terminal_status": "COLLECTOR_STOPPED", "collector_terminal_status": "COLLECTOR_STOPPED",
                "collector_terminal_reason": reason, "collector_terminal_epoch": time.time(),
                "api_poller_stopped": True})
            return verdict

        last_block_number: Optional[int] = None
        last_block_hash: Optional[str] = None
        pending_api_orders: Dict[str, Dict[str, Any]] = {}
        failure_reason = None
        current_block_context: Optional[Dict[str, Any]] = None
        api_worker = ApiPollWorker(self.api)
        api_worker.start()
        with open(eval_log_path, "x", encoding="utf-8") as f_out, \
             open(fill_log_path, "x", encoding="utf-8") as f_fill, \
             open(evidence_path, "x", encoding="utf-8") as f_evidence, \
             open(gaps_path, "x", encoding="utf-8") as f_gaps, \
             open(api_evidence_path, "x", encoding="utf-8") as f_api:
            while self.running:
                now = time.time()
                if self.feed_regime_metadata.get("metadata_conflicts") or not self.feed_regime_metadata.get("evidence_complete"):
                    failure_reason = "UNKNOWN_PERIOD_EVIDENCE:INCOMPLETE_FEED_REGIME_SOURCE_METADATA"
                    break
                if (valid_window_start_epoch is not None and
                        now - valid_window_start_epoch >= self.supervisor.target_duration_seconds):
                    break
                if now >= self.supervisor.hard_deadline_epoch:
                    failure_reason = "HARD_DEADLINE_REACHED"
                    break
                health = read_health_status(self.health_file, self.p4_marker, self.supervisor.root_path)
                h_ok, h_reason = self.supervisor.check_health(health)
                if not h_ok:
                    failure_reason = h_reason or "HEALTH_GUARD_STOP"
                    f_gaps.write(json.dumps({"epoch": now, "reason": failure_reason}) + "\n")
                    f_gaps.flush()
                    break
                try:
                    head = self.head_stream.next_head(timeout=1.0)
                    if head is None:
                        continue
                    received_epoch = getattr(self.head_stream, "last_received_epoch", None) or time.time()
                    eval_start_epoch = time.time()
                    now = eval_start_epoch
                    b_num = int(head["number"], 16)
                    b_hash = str(head["hash"]).lower()
                    b_ts = int(head["timestamp"], 16)
                    consumer_lag_s = eval_start_epoch - b_ts
                    current_block_context = {"block_number": b_num, "block_hash": b_hash,
                        "parent_hash": "Unknown",
                        "block_timestamp": b_ts, "received_epoch": received_epoch,
                        "evaluation_node_epoch": eval_start_epoch, "consumer_lag_s": consumer_lag_s,
                        "feed_regime": self.feed_regime_metadata["feed_regime"],
                        "feed_regime_event_utc": self.feed_regime_metadata["feed_regime_event_utc"],
                        "feed_regime_evidence": self.feed_regime_metadata["feed_regime_evidence"],
                        "run_id": run_id, "source_identity": source_identity,
                        "complete": False}
                    period_evidence_records.append(dict(current_block_context))
                    point_ok, point_reason = validate_records_feed_regime_consistency(
                        [current_block_context], expected_regime=self.feed_regime_metadata["feed_regime"],
                        expected_event_utc=self.feed_regime_metadata["feed_regime_event_utc"])
                    if not point_ok:
                        failure_reason = point_reason or "UNKNOWN_PERIOD_EVIDENCE"
                        break

                    # Extract and verify raw parentHash
                    raw_parent = head.get("parentHash") or head.get("parent_hash")
                    if raw_parent is None:
                        raise RuntimeError("NEWHEAD_PARENT_HASH_MISSING")
                    if not (isinstance(raw_parent, str) and len(raw_parent) == 66 and raw_parent.startswith("0x")):
                        raise RuntimeError(f"INVALID_PARENT_HASH:{raw_parent}")
                    try:
                        int(raw_parent, 16)
                    except ValueError as p_hex_err:
                        raise RuntimeError(f"INVALID_PARENT_HASH_HEX:{raw_parent}:{p_hex_err}")
                    parent_hash = raw_parent.lower()
                    if last_block_number is not None:
                        if b_num != last_block_number + 1:
                            raise RuntimeError(f"NEWHEAD_NUMBER_GAP:previous={last_block_number}:current={b_num}")
                        if parent_hash != last_block_hash:
                            raise RuntimeError(f"CHAIN_PARENT_HASH_MISMATCH:block={b_num}:parent={parent_hash}:expected={last_block_hash}")
                    current_block_context["parent_hash"] = parent_hash

                    if consumer_lag_s < 0 or consumer_lag_s > MAX_HEAD_CONSUMER_LAG_SECONDS:
                        failure_reason = (f"NEWHEAD_CONSUMER_LAG_OUT_OF_RANGE:{consumer_lag_s:.3f}s:"
                            f"limit={MAX_HEAD_CONSUMER_LAG_SECONDS:.3f}s")
                        f_gaps.write(json.dumps({"epoch": eval_start_epoch, **current_block_context,
                            "reason": failure_reason}, ensure_ascii=False) + "\n")
                        f_gaps.flush()
                        f_evidence.write(json.dumps({"type": "block_footer", **current_block_context,
                            "status": "SAMPLING_GAP", "reason": failure_reason, "epoch": time.time()},
                            ensure_ascii=False) + "\n")
                        f_evidence.flush()
                        break
                    # Drain API queue and process full universe of orders (independent denominator)
                    for api_result in api_worker.drain():
                        if "error" in api_result:
                            failure_reason = f"API_POLL_FAILED:{api_result['error']}"
                            f_api.write(json.dumps({"type": "api_poll_error", **api_result}, ensure_ascii=False) + "\n")
                            f_api.flush()
                            break
                        api_response_count += 1
                        response_id = api_response_count
                        api_period_row = {
                            "feed_regime": self.feed_regime_metadata["feed_regime"],
                            "feed_regime_event_utc": self.feed_regime_metadata["feed_regime_event_utc"],
                            "query_start_clock": api_result.get("requested_epoch"),
                            "query_end_clock": api_result.get("received_epoch"),
                            "receipt_node_epoch": api_result.get("received_epoch"),
                            "run_id": run_id, "source_identity": source_identity,
                        }
                        period_evidence_records.append(api_period_row)
                        api_period_ok, api_period_reason = validate_records_feed_regime_consistency(
                            [api_period_row], expected_regime=self.feed_regime_metadata["feed_regime"],
                            expected_event_utc=self.feed_regime_metadata["feed_regime_event_utc"])
                        if not api_period_ok:
                            failure_reason = api_period_reason or "UNKNOWN_PERIOD_EVIDENCE"
                            break
                        response_metadata = api_result.get("metadata", {})
                        query_order_status = response_metadata.get("query_order_status")
                        f_api.write(json.dumps({
                            "type": "api_response", "response_id": response_id,
                            "requested_epoch": api_result["requested_epoch"],
                            "received_epoch": api_result["received_epoch"],
                            "metadata": response_metadata,
                            "feed_regime": self.feed_regime_metadata["feed_regime"],
                            "feed_regime_event_utc": self.feed_regime_metadata["feed_regime_event_utc"],
                            "feed_lag_ms_user_reported": self.feed_regime_metadata["feed_lag_ms_user_reported"],
                            "feed_regime_evidence": self.feed_regime_metadata["feed_regime_evidence"],
                            "run_id": run_id, "source_identity": source_identity,
                            "official_main_feed_restored": None,
                        }, ensure_ascii=False) + "\n")
                        for idx, raw_o in enumerate(api_result.get("orders", [])):
                            order_hash = None
                            req_id = None
                            if isinstance(raw_o, dict):
                                order_hash = raw_o.get("orderHash")
                                req_id = raw_o.get("requestId")
                                order_id = order_hash.lower() if isinstance(order_hash, str) and len(order_hash) == 66 and order_hash.startswith("0x") else (req_id if isinstance(req_id, str) and req_id else f"response_{response_id}_index_{idx}")
                            else:
                                order_id = f"response_{response_id}_index_{idx}"

                            is_supported = True
                            support_source = "SUPPORTED_ORDER_SCHEMA"
                            support_reason = "SUPPORTED_DUTCH_V3"
                            order_status = str(raw_o.get("orderStatus", "")).strip().lower() if isinstance(raw_o, dict) else ""
                            is_open_eligible: Optional[bool] = None
                            if order_status in ("open", "filled", "expired", "cancelled", "canceled", "closed"):
                                if order_status != "open":
                                    is_open_eligible = False
                                    eligibility_source = f"API_RESPONSE_ORDER_STATUS_{order_status.upper()}"
                                elif str(query_order_status).lower() == "open":
                                    is_open_eligible = True
                                    eligibility_source = "API_RESPONSE_ORDER_STATUS_OPEN_AND_QUERY_FILTER_OPEN"
                                else:
                                    eligibility_source = "API_STATUS_OPEN_QUERY_SCOPE_UNKNOWN"
                            else:
                                eligibility_source = "API_STATUS_OR_OPEN_PERIOD_UNKNOWN"

                            if not isinstance(raw_o, dict):
                                self.bad_order_count += 1
                                is_supported = False
                                support_source = "BAD_ORDER_NOT_A_DICT"
                                support_reason = "RECORD_NOT_A_JSON_OBJECT"
                                api_bad_orders[order_id] = support_reason
                            else:
                                if not isinstance(order_hash, str) or len(order_hash) != 66 or not order_hash.startswith("0x"):
                                    self.bad_order_count += 1
                                    is_supported = False
                                    support_source = "BAD_ORDER_MISSING_OR_INVALID_ORDER_HASH"
                                    support_reason = "MISSING_ORDER_HASH" if not order_hash else "ORDER_HASH_MALFORMED"
                                    api_bad_orders[order_id] = support_reason
                                else:
                                    try:
                                        int(order_hash[2:], 16)
                                        self.api_identity_syntax_valid_count += 1
                                    except ValueError:
                                        self.bad_order_count += 1
                                        is_supported = False
                                        support_source = "BAD_ORDER_MISSING_OR_INVALID_ORDER_HASH"
                                        support_reason = "ORDER_HASH_MALFORMED"
                                        api_bad_orders[order_id] = support_reason
                                cid = raw_o.get("chainId")
                                if cid is not None and str(cid) not in ("4663", "0x1237", hex(4663)):
                                    is_supported = False
                                    support_source = "UNSUPPORTED_CHAIN_ID"
                                    support_reason = f"CHAIN_ID_MISMATCH_{cid}"
                                    api_unsupported_orders[order_id] = support_reason
                                otype = str(raw_o.get("orderType", "")).upper()
                                if otype and otype not in ("DUTCH_V3", "DUTCH"):
                                    is_supported = False
                                    support_source = "UNSUPPORTED_ORDER_TYPE"
                                    support_reason = f"ORDER_TYPE_{raw_o.get('orderType')}"
                                    api_unsupported_orders[order_id] = support_reason
                                enc = raw_o.get("encodedOrder")
                                if not isinstance(enc, str) or not enc.startswith("0x"):
                                    is_supported = False
                                    support_source = "BAD_ORDER_MISSING_ENCODED_ORDER"
                                    if order_id not in api_bad_orders:
                                        support_reason = "ENCODED_ORDER_MISSING_OR_NOT_HEX"
                                        api_bad_orders[order_id] = support_reason

                            if order_id not in api_universe_orders:
                                api_universe_orders[order_id] = {
                                    "order_identity": order_id,
                                    "order_hash": order_hash.lower() if order_hash else None,
                                    "first_seen_epoch": api_result["received_epoch"],
                                    "eligibility_source": eligibility_source,
                                    "support_source": support_source,
                                    "first_seen_response_id": response_id,
                                    "is_supported": is_supported,
                                    "is_open_eligible": is_open_eligible,
                                    "first_seen_api_status": order_status or "UNKNOWN",
                                    "support_reason": support_reason,
                                }

                            sanitized_order = _redact_api_order_for_evidence(raw_o)

                            order_entry = {
                                "type": "api_order_observed",
                                "response_received_epoch": api_result["received_epoch"],
                                "order_identity": order_id,
                                "order_hash": order_hash.lower() if order_hash else None,
                                "request_id": req_id,
                                "response_id": response_id,
                                "response_index": idx,
                                "first_seen_epoch": api_universe_orders[order_id]["first_seen_epoch"],
                                "order_status": order_status or "UNKNOWN",
                                "eligibility_source": eligibility_source,
                                "is_open_eligible": is_open_eligible,
                                "support_source": support_source,
                                "is_supported": is_supported,
                                "support_reason": support_reason,
                                "raw_order_redacted": sanitized_order,
                                "feed_regime": self.feed_regime_metadata["feed_regime"],
                                "feed_regime_event_utc": self.feed_regime_metadata["feed_regime_event_utc"],
                                "feed_lag_ms_user_reported": self.feed_regime_metadata["feed_lag_ms_user_reported"],
                                "feed_regime_evidence": self.feed_regime_metadata["feed_regime_evidence"],
                                "run_id": run_id, "source_identity": source_identity,
                                "official_main_feed_restored": None,
                            }
                            f_api.write(json.dumps(order_entry, ensure_ascii=False) + "\n")

                            if is_supported and isinstance(order_hash, str) and order_hash.lower() not in self.queue.orders:
                                if isinstance(req_id, str):
                                    prior_hash = self.request_id_to_hash.get(req_id)
                                    if prior_hash is not None and prior_hash != order_hash.lower():
                                        raise RuntimeError(f"API_REQUEST_ID_REUSED:{req_id}")
                                    self.request_id_to_hash[req_id] = order_hash.lower()
                                pending_api_orders.setdefault(order_hash.lower(), {"raw_order": raw_o,
                                    "api_response_epoch": api_result["received_epoch"]})
                        f_api.flush()
                    if failure_reason is not None:
                        raise RuntimeError(failure_reason)
                    if last_block_number is not None and b_num <= last_block_number:
                        raise RuntimeError(f"NEWHEAD_NOT_MONOTONIC:{b_num}<={last_block_number}")
                    if len(b_hash) != 66:
                        raise RuntimeError("NEWHEAD_HASH_INVALID")
                    try:
                        int(b_hash, 16)
                    except ValueError as hash_err:
                        raise RuntimeError(f"NEWHEAD_HASH_INVALID_HEX:{hash_err}") from hash_err
                    # Chain identity rechecked once through research RPC then cached
                    if self._verified_chain_id != CHAIN_ID_HEX:
                        chain = self.rpc.call("eth_chainId", []).get("result")
                        if chain != CHAIN_ID_HEX:
                            raise RuntimeError(f"CHAIN_MISMATCH:{chain}")
                        self._verified_chain_id = chain
                    verified_head = self.rpc.call("eth_getBlockByHash", [b_hash, False]).get("result")
                    if not isinstance(verified_head, dict) or str(verified_head.get("hash", "")).lower() != b_hash:
                        raise RuntimeError("NEWHEAD_RPC_HASH_MISMATCH")
                    # Preserve and cross-check the raw newHeads parentHash. A
                    # value supplied only by a later RPC lookup cannot replace it.
                    rpc_parent = verified_head.get("parentHash")
                    if rpc_parent is None:
                        raise RuntimeError("RPC_VERIFIED_PARENT_HASH_MISSING")
                    rpc_parent_str = str(rpc_parent).lower()
                    if parent_hash != rpc_parent_str:
                        raise RuntimeError(f"PARENT_HASH_RPC_MISMATCH:head={parent_hash}:rpc={rpc_parent_str}")

                    base_fee_raw = verified_head.get("baseFeePerGas")
                    if not isinstance(base_fee_raw, str):
                        raise RuntimeError("BASE_FEE_MISSING")
                    base_fee = int(base_fee_raw, 16)
                    f_evidence.write(json.dumps({
                        "type": "head", "number": b_num, "hash": b_hash,
                        "parent_hash": parent_hash,
                        "timestamp": b_ts, "received_epoch": now,
                        "feed_regime": self.feed_regime_metadata["feed_regime"],
                        "feed_regime_event_utc": self.feed_regime_metadata["feed_regime_event_utc"],
                        "feed_lag_ms_user_reported": self.feed_regime_metadata["feed_lag_ms_user_reported"],
                        "feed_regime_evidence": self.feed_regime_metadata["feed_regime_evidence"],
                        "run_id": run_id, "source_identity": source_identity,
                        "official_main_feed_restored": None,
                    }, ensure_ascii=False) + "\n")
                    # Reset per-block quote preload budget
                    self.quote_preload_eth_calls_used = 0
                    self.current_block_rpc_footprint = 0

                    # Resolve strict API orders at this exact canonical hash.
                    for order_hash, pending_item in list(pending_api_orders.items()):
                        if pending_item["api_response_epoch"] > now:
                            continue
                        raw_order = pending_item["raw_order"]
                        self.total_orders_seen += 1
                        try:
                            metadata, ev = self._resolve_order(raw_order, verified_head)
                            metadata.first_seen_block = b_num
                            metadata.first_seen_epoch = now
                            self.queue.add_order(metadata)
                            self.raw_orders_by_hash[order_hash] = raw_order
                            self.orders_by_hash[order_hash] = metadata
                            if ev.get("resolved_status") == "VERIFIED":
                                self.resolved_verified_hashes.add(order_hash)
                            # Never log raw signature
                            ev_sanitized = dict(ev)
                            ev_sanitized.pop("signature", None)
                            f_evidence.write(json.dumps({"type": "order_verified", "order_hash": order_hash,
                                "api_response_epoch": pending_item["api_response_epoch"],
                                "block_number": b_num, "block_hash": b_hash,
                                "parent_hash": parent_hash, **ev_sanitized}, ensure_ascii=False) + "\n")
                        except OrderBadAbi as exc:
                            self.bad_order_count += 1
                            classification = {
                                "order_hash": order_hash,
                                "block_number": b_num,
                                "block_hash": b_hash,
                                "parent_hash": parent_hash,
                                "status": "BAD_ORDER",
                                "reason": str(exc),
                                "api_metadata_status": getattr(exc, "api_metadata_status", "API_METADATA_UNKNOWN"),
                                "quote_status": "Unknown",
                                "net_profit_status": "Unknown",
                                "feed_regime": self.feed_regime_metadata["feed_regime"],
                                "feed_regime_event_utc": self.feed_regime_metadata["feed_regime_event_utc"],
                                "feed_lag_ms_user_reported": self.feed_regime_metadata["feed_lag_ms_user_reported"],
                                "feed_regime_evidence": self.feed_regime_metadata["feed_regime_evidence"],
                                "run_id": run_id, "source_identity": source_identity,
                                "official_main_feed_restored": None,
                            }
                            f_evidence.write(json.dumps({
                                "type": "order_classification", **classification,
                                "api_response_epoch": pending_item["api_response_epoch"],
                            }, ensure_ascii=False) + "\n")
                            f_out.write(json.dumps(classification, ensure_ascii=False) + "\n")
                            pending_api_orders.pop(order_hash, None)
                            continue
                        except OrderDomainUnsupported as exc:
                            self.domain_unsupported_count += 1
                            self.api_metadata_unknown_count += 1
                            classification = {
                                "order_hash": order_hash,
                                "block_number": b_num,
                                "block_hash": b_hash,
                                "parent_hash": parent_hash,
                                "status": "DOMAIN_UNSUPPORTED",
                                "reason": str(exc),
                                "api_metadata_status": getattr(exc, "api_metadata_status", "API_METADATA_UNKNOWN"),
                                "quote_status": "Unknown",
                                "net_profit_status": "Unknown",
                                "feed_regime": self.feed_regime_metadata["feed_regime"],
                                "feed_regime_event_utc": self.feed_regime_metadata["feed_regime_event_utc"],
                                "feed_lag_ms_user_reported": self.feed_regime_metadata["feed_lag_ms_user_reported"],
                                "feed_regime_evidence": self.feed_regime_metadata["feed_regime_evidence"],
                                "run_id": run_id, "source_identity": source_identity,
                                "official_main_feed_restored": None,
                            }
                            f_evidence.write(json.dumps({
                                "type": "order_classification", **classification,
                                "api_response_epoch": pending_item["api_response_epoch"],
                            }, ensure_ascii=False) + "\n")
                            f_out.write(json.dumps(classification, ensure_ascii=False) + "\n")
                            pending_api_orders.pop(order_hash, None)
                            continue
                        except OrderApiMetadataUnknown as exc:
                            self.api_metadata_unknown_count += 1
                            classification = {
                                "order_hash": order_hash,
                                "block_number": b_num,
                                "block_hash": b_hash,
                                "parent_hash": parent_hash,
                                "status": "API_METADATA_UNKNOWN",
                                "reason": str(exc),
                                "quote_status": "Unknown",
                                "net_profit_status": "Unknown",
                                "feed_regime": self.feed_regime_metadata["feed_regime"],
                                "feed_regime_event_utc": self.feed_regime_metadata["feed_regime_event_utc"],
                                "feed_lag_ms_user_reported": self.feed_regime_metadata["feed_lag_ms_user_reported"],
                                "feed_regime_evidence": self.feed_regime_metadata["feed_regime_evidence"],
                                "run_id": run_id, "source_identity": source_identity,
                                "official_main_feed_restored": None,
                            }
                            f_evidence.write(json.dumps({
                                "type": "order_classification", **classification,
                                "api_response_epoch": pending_item["api_response_epoch"],
                            }, ensure_ascii=False) + "\n")
                            f_out.write(json.dumps(classification, ensure_ascii=False) + "\n")
                            pending_api_orders.pop(order_hash, None)
                            continue
                        except ValueError as exc:
                            if str(exc) == "NONCE_ALREADY_USED":
                                f_evidence.write(json.dumps({"type": "order_rejected", "order_hash": order_hash,
                                    "api_response_epoch": pending_item["api_response_epoch"],
                                    "block_number": b_num, "block_hash": b_hash,
                                    "parent_hash": parent_hash,
                                    "nonce": raw_order.get("nonce"), "reason": "NONCE_ALREADY_USED",
                                    "proof": "canonical Permit2 nonceBitmap at this blockHash returned the nonce bit set"},
                                    ensure_ascii=False) + "\n")
                                pending_api_orders.pop(order_hash, None)
                                continue
                            failure_reason = f"ORDER_RESOLUTION_VALIDATION_GAP:{type(exc).__name__}:{exc}"
                            sanitized_o = _redact_api_order_for_evidence(raw_order)
                            f_gaps.write(json.dumps({"epoch": now, "order_hash": order_hash,
                                "api_response_epoch": pending_item["api_response_epoch"],
                                "block_number": b_num, "block_hash": b_hash,
                                "parent_hash": parent_hash,
                                "reason": failure_reason, "raw_order": sanitized_o}, ensure_ascii=False) + "\n")
                            break
                        except Exception as exc:
                            failure_reason = f"ORDER_RESOLUTION_SYSTEM_GAP:{type(exc).__name__}:{exc}"
                            sanitized_o = _redact_api_order_for_evidence(raw_order)
                            f_gaps.write(json.dumps({"epoch": now, "order_hash": order_hash,
                                "api_response_epoch": pending_item["api_response_epoch"],
                                "block_number": b_num, "block_hash": b_hash,
                                "parent_hash": parent_hash,
                                "reason": failure_reason, "raw_order": sanitized_o}, ensure_ascii=False) + "\n")
                            break
                        pending_api_orders.pop(order_hash, None)
                    if failure_reason is not None:
                        f_evidence.write(json.dumps({"type": "block_footer", **current_block_context,
                            "status": "SAMPLING_GAP", "reason": failure_reason,
                            "epoch": time.time()}, ensure_ascii=False) + "\n")
                        f_evidence.flush()
                        f_gaps.flush()
                        break
                    # Preload all batch dynamic queries in 1 HTTP round-trip
                    active_candidates = list(self.queue.orders.values())
                    if active_candidates:
                        try:
                            self._preload_block_state(active_candidates, b_num, b_hash)
                        except Exception as preload_exc:
                            failure_reason = f"SAMPLING_GAP:PRELOAD_RPC_FAILURE:{type(preload_exc).__name__}:{preload_exc}"
                            f_gaps.write(json.dumps({"epoch": eval_start_epoch, "block_number": b_num,
                                "block_hash": b_hash, "reason": failure_reason}, ensure_ascii=False) + "\n")
                            f_gaps.flush()
                            f_evidence.write(json.dumps({"type": "block_footer", **current_block_context,
                                "status": "SAMPLING_GAP", "reason": failure_reason,
                                "epoch": time.time()}, ensure_ascii=False) + "\n")
                            f_evidence.flush()
                            break
                    # Query nonce bitmap each block; used orders exit before quote evaluation.
                    used_nonces: Set[Any] = set()
                    for o in list(self.queue.orders.values()):
                        bm = self.rpc.get_permit2_nonce_bitmap(o.swapper, o.nonce >> 8, b_hash)
                        if bm & (1 << (o.nonce & 255)):
                            used_nonces.add((normalize_address(o.swapper), o.nonce))
                    for o in list(self.queue.orders.values()):
                        if o.order_hash in self.resolved_verified_hashes or (normalize_address(o.swapper), o.nonce) in used_nonces:
                            continue
                        raw_order = self.raw_orders_by_hash[o.order_hash]
                        metadata, ev = self._resolve_order(raw_order, verified_head)
                        if ev.get("resolved_status") == "VERIFIED":
                            self.resolved_verified_hashes.add(o.order_hash)
                            ev_sanitized = dict(ev)
                            ev_sanitized.pop("signature", None)
                            f_evidence.write(json.dumps({"type": "resolved_verified", "order_hash": o.order_hash,
                                "block_number": b_num, "block_hash": b_hash,
                                "parent_hash": parent_hash, **ev_sanitized}, ensure_ascii=False) + "\n")
                    active = [o for o in self.queue.orders.values() if (normalize_address(o.swapper), o.nonce) not in used_nonces]
                    pool_states, pool_failures = self._state_for_orders(active, b_hash)
                    hard_rpc_failures = {key: value for key, value in pool_failures.items()
                        if any(marker in value for marker in (
                            "RPC_CALL_FAILED", "RPC_ERROR", "RPC_RESULT_MISSING", "RPC_ID_MISMATCH",
                            "PINNED_ETH_CALL_MISSING_RESULT", "TICK_GETTER_WORD_COUNT"))}
                    if hard_rpc_failures:
                        failure_reason = "SAMPLING_GAP:POOL_STATE_RPC_FAILURE"
                        f_gaps.write(json.dumps({"epoch": now, "block_number": b_num,
                            "block_hash": b_hash, "reason": failure_reason,
                            "raw_pool_errors": hard_rpc_failures}, ensure_ascii=False) + "\n")
                        f_gaps.flush()
                        f_evidence.write(json.dumps({"type": "block_footer", **current_block_context,
                            "status": "SAMPLING_GAP", "reason": failure_reason,
                            "raw_pool_errors": hard_rpc_failures, "epoch": time.time()}, ensure_ascii=False) + "\n")
                        f_evidence.flush()
                        break
                    f_events = self._fill_events(b_num, b_hash, f_fill)
                    records = self.queue.evaluate_block(block_number=b_num, block_hash=b_hash,
                        block_timestamp=b_ts, base_fee=base_fee, evaluation_node_epoch=now,
                        pools_catalog=pool_states, catalog_provider=self.catalog,
                        used_nonces=used_nonces, fill_events=f_events,
                        is_offline_replay=False, parent_hash=parent_hash)

                    quote_records = []
                    for record in records:
                        record.feed_regime = self.feed_regime_metadata["feed_regime"]
                        record.feed_regime_event_utc = self.feed_regime_metadata["feed_regime_event_utc"]
                        record.feed_regime_evidence = self.feed_regime_metadata["feed_regime_evidence"]
                        record.run_id = run_id
                        record.source_identity = source_identity
                        if record.on_chain_fill_detected:
                            record.receipt_node_epoch = record.fill_timestamp
                        if record.status == "EVALUATED" and record.best_quote_out_raw is not None:
                            record.quote_status = "QUOTED"
                        if record.typed_failure_reason in ("MULTI_TICK_QUOTE_UNSUPPORTED", "BUDGET_EXHAUSTED", "INSUFFICIENT_TICK_NET_DATA"):
                            self.quote_unsupported_count += 1
                            record.status = "QUOTE_UNSUPPORTED"
                            record.api_metadata_status = "API_METADATA_VERIFIED"
                            record.best_quote_out_raw = None
                            record.gross_spread_raw = None
                            record.amm_quote_output_raw = None
                            record.net_profit_raw = None
                            record.is_gross_positive = False
                            record.can_claim_net_positive = False
                            record.quote_status = "Unknown"
                            record.net_profit_status = "Unknown"
                            record.typed_failure_reason = f"QUOTE_UNSUPPORTED:{record.typed_failure_reason}"
                            record.missing_quote_reason = record.typed_failure_reason
                            f_evidence.write(json.dumps({
                                "type": "order_classification",
                                "order_hash": record.order_hash,
                                "block_number": b_num,
                                "block_hash": b_hash,
                                "parent_hash": parent_hash,
                                "status": "QUOTE_UNSUPPORTED",
                                "reason": record.typed_failure_reason,
                                "api_metadata_status": "API_METADATA_VERIFIED",
                                "best_quote_out_raw": None,
                                "net_profit_raw": None,
                                "quote_status": "Unknown",
                                "net_profit_status": "Unknown",
                                "feed_regime": self.feed_regime_metadata["feed_regime"],
                                "feed_regime_event_utc": self.feed_regime_metadata["feed_regime_event_utc"],
                                "feed_lag_ms_user_reported": self.feed_regime_metadata["feed_lag_ms_user_reported"],
                                "feed_regime_evidence": self.feed_regime_metadata["feed_regime_evidence"],
                                "official_main_feed_restored": None,
                            }, ensure_ascii=False) + "\n")
                        quote_records.append(record)
                        record.run_id = self.run_id
                        record.source_identity = self.source_identity
                        record.feed_regime = self.feed_regime_metadata["feed_regime"]
                        record.feed_regime_event_utc = self.feed_regime_metadata["feed_regime_event_utc"]
                        record.feed_regime_evidence = self.feed_regime_metadata["feed_regime_evidence"]
                        obj = asdict(record)
                        order_metadata = self.orders_by_hash.get(record.order_hash)
                        obj["input_token"] = order_metadata.input_token if order_metadata else None
                        obj["output_token"] = order_metadata.output_token if order_metadata else None
                        obj["required_output_unit"] = "smallest_output_token_units"
                        obj["quote_output_unit"] = "smallest_output_token_units"
                        obj["gross_spread_unit"] = "smallest_output_token_units"
                        obj["output_token_decimals"] = None
                        obj["currency_conversion_status"] = "NO_PRICE_OR_DECIMALS_PROOF"
                        obj["pool_state_failures"] = pool_failures
                        obj["net_profit_status"] = ("Unknown" if record.status == "QUOTE_UNSUPPORTED"
                                                     else "UNMEASURED_NO_CALLBACK_EXACTCALL")
                        obj["run_id"] = self.run_id
                        obj["source_identity"] = self.source_identity
                        obj["feed_regime"] = self.feed_regime_metadata["feed_regime"]
                        obj["feed_regime_event_utc"] = self.feed_regime_metadata["feed_regime_event_utc"]
                        obj["feed_lag_ms_user_reported"] = self.feed_regime_metadata["feed_lag_ms_user_reported"]
                        obj["feed_regime_evidence"] = self.feed_regime_metadata["feed_regime_evidence"]
                        obj["official_main_feed_restored"] = None
                        f_out.write(json.dumps(obj, ensure_ascii=False) + "\n")

                    self.eval_records.extend(quote_records)
                    current_block_context["complete"] = True
                    footer_epoch = time.time()
                    footer_record = {
                        "type": "block_footer_fsync_pending",
                        **current_block_context,
                        "status": "COMPLETE_PENDING_FSYNC",
                        "evaluation_count": len(records),
                        "active_order_count": len(active),
                        "pool_failure_count": len(pool_failures),
                        "epoch": footer_epoch,
                        "feed_regime": self.feed_regime_metadata["feed_regime"],
                        "feed_regime_event_utc": self.feed_regime_metadata["feed_regime_event_utc"],
                        "feed_lag_ms_user_reported": self.feed_regime_metadata["feed_lag_ms_user_reported"],
                        "feed_regime_evidence": self.feed_regime_metadata["feed_regime_evidence"],
                        "official_main_feed_restored": None,
                    }
                    f_evidence.write(json.dumps(footer_record, ensure_ascii=False) + "\n")

                    # Strictly flush and fsync BEFORE recording actual valid_start
                    _flush_fsync(f_out, "evaluations")
                    _flush_fsync(f_evidence, "runtime_evidence")
                    _flush_fsync(f_fill, "fill_events")
                    footer_record = {
                        **footer_record,
                        "type": "block_footer",
                        "status": "COMPLETE",
                        "fsync_completed": True,
                        "feed_regime": self.feed_regime_metadata["feed_regime"],
                        "feed_regime_event_utc": self.feed_regime_metadata["feed_regime_event_utc"],
                        "feed_lag_ms_user_reported": self.feed_regime_metadata["feed_lag_ms_user_reported"],
                        "feed_regime_evidence": self.feed_regime_metadata["feed_regime_evidence"],
                        "official_main_feed_restored": None,
                    }
                    f_evidence.write(json.dumps(footer_record, ensure_ascii=False) + "\n")
                    _flush_fsync(f_evidence, "complete_footer")
                    # Sample the durability boundary only after the COMPLETE footer fsync returned.
                    footer_record["durability_epoch"] = time.time()
                    footer_period_ok, footer_period_reason = validate_records_feed_regime_consistency(
                        [footer_record], expected_regime=self.feed_regime_metadata["feed_regime"],
                        expected_event_utc=self.feed_regime_metadata["feed_regime_event_utc"])
                    if not footer_period_ok:
                        failure_reason = footer_period_reason or "UNKNOWN_PERIOD_EVIDENCE:FOOTER_DURABILITY_CLOCK"
                    period_evidence_records.append(dict(footer_record))
                    durable_marker = {
                        "type": "complete_footer_durability",
                        "block_number": b_num,
                        "block_hash": b_hash,
                        "parent_hash": parent_hash,
                        "durability_epoch": footer_record["durability_epoch"],
                        "fsync_completed": True,
                        "feed_regime": self.feed_regime_metadata["feed_regime"],
                        "feed_regime_event_utc": self.feed_regime_metadata["feed_regime_event_utc"],
                        "feed_lag_ms_user_reported": self.feed_regime_metadata["feed_lag_ms_user_reported"],
                        "feed_regime_evidence": self.feed_regime_metadata["feed_regime_evidence"],
                        "run_id": run_id, "source_identity": source_identity,
                        "official_main_feed_restored": None,
                    }
                    f_evidence.write(json.dumps(durable_marker, ensure_ascii=False) + "\n")
                    _flush_fsync(f_evidence, "complete_footer_durability_marker")
                    complete_footers.append(footer_record)
                    last_block_number = b_num
                    last_block_hash = b_hash

                    # Persist valid_start AFTER first complete canonical block flush/fsync
                    if valid_window_start_epoch is None:
                        actual_valid_start = footer_record["durability_epoch"]
                        valid_start_record = {
                            "type": "valid_window_start",
                            "valid_start_epoch": actual_valid_start,
                            "first_footer_epoch": footer_epoch,
                            "first_complete_block_number": b_num,
                            "first_complete_block_hash": b_hash,
                            "parent_hash": parent_hash,
                            "fsync_completed": True,
                            "time_delta_after_firstfooter_s": actual_valid_start - footer_epoch,
                            "epoch": actual_valid_start,
                            "feed_regime": self.feed_regime_metadata["feed_regime"],
                            "feed_regime_event_utc": self.feed_regime_metadata["feed_regime_event_utc"],
                            "feed_lag_ms_user_reported": self.feed_regime_metadata["feed_lag_ms_user_reported"],
                            "feed_regime_evidence": self.feed_regime_metadata["feed_regime_evidence"],
                            "run_id": run_id, "source_identity": source_identity,
                            "official_main_feed_restored": None,
                        }
                        period_evidence_records.append(dict(valid_start_record))
                        f_evidence.write(json.dumps(valid_start_record, ensure_ascii=False) + "\n")
                        _flush_fsync(f_evidence, "valid_window_start_record")

                        valid_start_file = self.out_dir / "valid_window_start.json"
                        with valid_start_file.open("x", encoding="utf-8") as f_start:
                            f_start.write(json.dumps(valid_start_record, indent=2, ensure_ascii=False))
                            f_start.write("\n")
                            _flush_fsync(f_start, "valid_window_start_file")
                        valid_window_start_epoch = actual_valid_start

                    if failure_reason is not None:
                        f_gaps.write(json.dumps({"epoch": time.time(), "block_number": b_num,
                            "block_hash": b_hash, "reason": failure_reason}, ensure_ascii=False) + "\n")
                        f_gaps.flush()
                        break

                except Exception as exc:
                    failure_reason = f"SAMPLING_GAP:{type(exc).__name__}:{exc}"
                    f_gaps.write(json.dumps({"epoch": time.time(), "reason": failure_reason}, ensure_ascii=False) + "\n")
                    f_gaps.flush()
                    if current_block_context is not None and not current_block_context.get("complete"):
                        f_evidence.write(json.dumps({"type": "block_footer", **current_block_context,
                            "status": "SAMPLING_GAP", "reason": failure_reason,
                            "epoch": time.time()}, ensure_ascii=False) + "\n")
                        f_evidence.flush()
                    break
        api_poller_stopped = api_worker.close()
        try:
            self.head_stream.close()
        except Exception:
            pass
        valid_window_seconds, continuous_complete_span = _durable_complete_span(
            complete_footers, valid_window_start_epoch)
        sup_passed = _supervisor_window_passes(
            failure_reason, api_poller_stopped, valid_window_seconds,
            continuous_complete_span, self.supervisor.target_duration_seconds)
        if not api_poller_stopped and failure_reason is None:
            failure_reason = "API_POLLER_TERMINAL_STATE_UNKNOWN"
        sup_reason = "COMPLETED_VALID_CONTINUOUS_WINDOW" if sup_passed else (failure_reason or "WINDOW_INSUFFICIENT_OR_TERMINATED")

        # Calculate complete-footer-only span (incomplete tail footers strictly excluded)
        if complete_footers:
            c_first = complete_footers[0]
            c_last = complete_footers[-1]
            cf_span = {
                "first_complete_block_number": c_first["block_number"],
                "first_complete_epoch": c_first["durability_epoch"],
                "first_complete_durability_epoch": c_first["durability_epoch"],
                "last_complete_block_number": c_last["block_number"],
                "last_complete_epoch": c_last["durability_epoch"],
                "last_complete_durability_epoch": c_last["durability_epoch"],
                "complete_footer_count": len(complete_footers),
                "complete_span_seconds": (c_last["durability_epoch"] - c_first["durability_epoch"]) if len(complete_footers) > 1 else 0.0,
                "continuous_parent_hash_chain": continuous_complete_span,
            }
        else:
            cf_span = {
                "first_complete_block_number": None, "first_complete_epoch": None,
                "last_complete_block_number": None, "last_complete_epoch": None,
                "complete_footer_count": 0, "complete_span_seconds": 0.0,
            }

        api_meta = {
            "api_universe_denominator": len(api_universe_orders),
            "api_eligible_orders_count": sum(1 for o in api_universe_orders.values() if o["is_open_eligible"] is True),
            "api_open_eligibility_unknown_count": sum(1 for o in api_universe_orders.values() if o["is_open_eligible"] is None),
            "api_response_count": api_response_count,
            "api_unsupported_orders_count": len(api_unsupported_orders),
            "api_bad_orders_count": len(api_bad_orders),
            "api_unsupported_reasons": dict(api_unsupported_orders),
            "api_bad_reasons": dict(api_bad_orders),
        }
        total_orders_seen = len(api_universe_orders) if api_universe_orders else self.total_orders_seen

        verdict = assemble_shadowfill_verdicts(
            total_orders_seen=total_orders_seen,
            records=self.eval_records,
            exit_reasons=self.queue.exit_reasons,
            supervisor_passed=sup_passed,
            supervisor_reason=sup_reason,
            complete_footer_span=cf_span,
            api_universe_meta=api_meta,
            feed_regime_metadata=self.feed_regime_metadata,
            period_evidence_records=period_evidence_records,
            required_window_seconds=self.supervisor.target_duration_seconds,
            api_identity_syntax_valid_count=self.api_identity_syntax_valid_count,
            domain_unsupported_count=self.domain_unsupported_count,
            quote_unsupported_count=self.quote_unsupported_count,
            api_metadata_unknown_count=self.api_metadata_unknown_count,
            bad_order_count=self.bad_order_count,
        )
        if not verdict["financial_metrics_eligible"]:
            valid_window_seconds = 0.0
            continuous_complete_span = False
        verdict["process_started_epoch"] = start_time
        verdict["run_id"] = run_id
        verdict["source_identity"] = source_identity
        verdict["valid_window_started_epoch"] = valid_window_start_epoch
        verdict["valid_window_seconds"] = valid_window_seconds
        verdict["continuous_complete_footer_chain"] = continuous_complete_span
        verdict["valid_window_target_seconds"] = self.supervisor.target_duration_seconds
        verdict["owner_pid"] = os.getpid()
        verdict["collector_pid"] = os.getpid()
        verdict["owner_terminal_status"] = "COLLECTOR_STOPPED" if api_poller_stopped else "COLLECTOR_TERMINAL_UNKNOWN"
        verdict["collector_terminal_status"] = verdict["owner_terminal_status"]
        verdict["collector_terminal_reason"] = sup_reason
        verdict["collector_terminal_epoch"] = time.time()
        verdict["api_poller_stopped"] = api_poller_stopped
        return verdict


def replay_dataset_snapshot(
    snapshot_path: Path,
    out_dir: Path,
    target_duration: int = WINDOW_MIN_DURATION_SECONDS,
) -> Dict[str, Any]:
    """Replays orders from disk snapshot strictly preserving real block numbers."""
    out_dir.mkdir(parents=True, exist_ok=True)
    queue = ActivePendingOrdersQueue()

    orders_file = snapshot_path / "order_captures.jsonl"
    loaded_orders = []
    real_blocks: List[Dict[str, Any]] = []

    if orders_file.exists():
        with open(orders_file, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                obj = json.loads(line)
                loaded_orders.append(obj)
                cap = obj.get("capture", {})
                for r in cap.get("requests", []):
                    if r.get("method") != "eth_getBlockByNumber":
                        continue
                    res = r.get("response", {}).get("result")
                    if isinstance(res, dict) and all(k in res for k in ("number", "hash", "timestamp", "baseFeePerGas")):
                        real_blocks.append({"number": int(res["number"], 16), "hash": res["hash"],
                            "timestamp": int(res["timestamp"], 16), "base_fee": int(res["baseFeePerGas"], 16)})
                        break

    real_blocks.sort(key=lambda b: (b["number"], b["hash"]))
    dedup_blocks = {b["hash"].lower(): b for b in real_blocks}
    real_blocks = sorted(dedup_blocks.values(), key=lambda b: b["number"])
    pools_catalog: Dict[str, PoolState] = {}

    all_records: List[BlockEvaluationRecord] = []
    for b in real_blocks:
        recs = queue.evaluate_block(
            block_number=b["number"],
            block_hash=b["hash"],
            block_timestamp=b["timestamp"],
            base_fee=b["base_fee"],
            evaluation_node_epoch=float(b["timestamp"]),
            pools_catalog=pools_catalog,
        )
        all_records.extend(recs)

    # In replay mode with 0 evaluated orders, supervisor CANNOT pass as runtime
    supervisor_passed = False
    supervisor_reason = "REPLAY_ONLY_NOT_LIVE_RUNTIME_ZERO_EVALUATIONS" if len(all_records) == 0 else "REPLAY_PROCESSED"

    verdicts = assemble_shadowfill_verdicts(
        total_orders_seen=len(loaded_orders),
        records=all_records,
        exit_reasons=queue.exit_reasons,
        supervisor_passed=supervisor_passed,
        supervisor_reason=supervisor_reason,
    )

    delivery_payload = {
        "author": "worker",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "snapshot_path": str(snapshot_path),
        "target_duration_seconds": target_duration,
        "replay_status": "AUTHENTIC_CAPTURE_BLOCKS_ONLY" if real_blocks else "NO_AUTHENTIC_BLOCK_CAPTURE",
        "synthetic_inputs_used": False,
        "block_count": len(real_blocks),
        "results": verdicts,
    }

    delivery_file = out_dir / "delivery.json"
    with open(delivery_file, "w", encoding="utf-8") as f:
        json.dump(delivery_payload, f, indent=2, ensure_ascii=False)

    return delivery_payload


# ==============================================================================
# 11. CLI Entrypoint
# ==============================================================================

def main():
    parser = argparse.ArgumentParser(description="T009 Shadowfiller Engine & Supervisor CLI")
    subparsers = parser.add_subparsers(dest="subcommand", help="Subcommand to execute")

    # Replay subcommand
    p_replay = subparsers.add_parser("replay", help="Replay snapshot orders")
    p_replay.add_argument("--snapshot-dir", type=str, default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_nodepaired_snapshot_20261008T140603Z")
    p_replay.add_argument("--out-dir", type=str, default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_shadowfill/runtime_attempt2")
    p_replay.add_argument("--duration", type=int, default=WINDOW_MIN_DURATION_SECONDS)

    # Run subcommand
    p_run = subparsers.add_parser("run", help="Start live collector & shadowfiller runtime")
    p_run.add_argument("--api-url", type=str, default=DEFAULT_PUBLIC_API_URL)
    p_run.add_argument("--rpc-url", type=str, default=DEFAULT_NODE_RPC_URL)
    p_run.add_argument("--catalog-file", type=str, default="config/primary_explicit_standard_v3_catalog.json")
    p_run.add_argument("--out-dir", type=str, default="/data/census_work/T009_shadowfill")
    p_run.add_argument("--health-file", type=str, default="/data/census_work/health.json")
    p_run.add_argument("--p4-marker", type=str, default="/data/census_work/P4_WINDOW")
    p_run.add_argument("--duration", type=int, default=WINDOW_TARGET_DURATION_SECONDS)
    p_run.add_argument("--preload-max-words", type=int, default=8,
        help="Max tick bitmap words to preload around current tick")
    p_run.add_argument("--preload-max-ticks", type=int, default=16,
        help="Max initialized ticks to preload")
    p_run.add_argument("--quote-preload-max-eth-calls-per-block", type=int, default=64,
        help="Max pinned tick eth_call requests per block")
    p_run.add_argument("--feed-regime", choices=("UNKNOWN", "DELAYED_FEED_ONLY"), default="UNKNOWN",
        help="Explicit user-supplied feed regime for this new run; does not establish official-feed restoration")
    p_run.add_argument("--feed-evidence-event-utc", type=str,
        help="User-reported event time, required for DELAYED_FEED_ONLY")
    p_run.add_argument("--feed-evidence-lag-ms", type=int,
        help="User-reported delayed-feed lag in milliseconds, required for DELAYED_FEED_ONLY")
    p_run.add_argument("--feed-evidence-reported-at-utc", type=str,
        help="UTC time when the user reported the feed regime")
    p_run.add_argument("--feed-evidence-note", type=str,
        help="User-reported event context; stored as attribution, not collector measurement")
    p_run.add_argument("--start-authorization-file", type=str, required=True,
        help="Must contain the explicit authorization sentinel provisioned after separate user approval")

    args = parser.parse_args()

    if args.subcommand == "run":
        if args.feed_regime == "DELAYED_FEED_ONLY" and (
                not args.feed_evidence_event_utc or args.feed_evidence_lag_ms is None):
            parser.error("DELAYED_FEED_ONLY requires user-reported event UTC and lag milliseconds")
        require_explicit_start_authorization(Path(args.start_authorization_file))
        assert_no_forbidden_feed(args.api_url)
        assert_no_forbidden_feed(args.rpc_url)
        try:
            os.nice(19)
        except (AttributeError, OSError):
            print("RUNTIME_REFUSED: NICE_19_UNAVAILABLE", file=sys.stderr)
            raise SystemExit(2)
        api = UniswapXApiTransport(args.api_url)
        rpc = NodeRpcTransport(args.rpc_url)
        cat = CatalogProvider(Path(args.catalog_file))
        sup = NodeSupervisor(target_duration_seconds=args.duration)
        feed_metadata = {
            "feed_regime": args.feed_regime,
            "feed_regime_event_utc": args.feed_evidence_event_utc,
            "feed_lag_ms_user_reported": args.feed_evidence_lag_ms,
            "feed_regime_evidence": args.feed_evidence_note or DEFAULT_FEED_REGIME_EVIDENCE,
            "official_main_feed_restored": None,
            "regime": args.feed_regime,
            "status": "UNKNOWN",
            "reason": "USER_REPORTED_REGIME; OFFICIAL_MAIN_FEED_RESTORE_NOT_MEASURED",
            "healthy_ws_alone_proves_restore": False,
        }
        if args.feed_regime == "DELAYED_FEED_ONLY":
            feed_metadata.update({
                "evidence_source": "USER_REPORT",
                "event_utc": args.feed_evidence_event_utc,
                "reported_lag_ms": args.feed_evidence_lag_ms,
                "collector_measured": False,
            })
            if args.feed_evidence_reported_at_utc:
                feed_metadata["reported_at_utc"] = args.feed_evidence_reported_at_utc
            if args.feed_evidence_note:
                feed_metadata["user_reported_event"] = args.feed_evidence_note
        feed_metadata = normalize_feed_regime_metadata(feed_metadata)
        runtime = ShadowFillerRuntime(
            api_transport=api,
            rpc_transport=rpc,
            catalog_provider=cat,
            supervisor=sup,
            out_dir=Path(args.out_dir),
            health_file=Path(args.health_file),
            p4_marker=Path(args.p4_marker),
            head_stream=NodeHeadStream(DEFAULT_NODE_WS_URL),
            feed_regime_metadata=feed_metadata,
            preload_max_words=args.preload_max_words,
            preload_max_ticks=args.preload_max_ticks,
            quote_preload_max_eth_calls_per_block=args.quote_preload_max_eth_calls_per_block,
        )
        res = runtime.start()
        print("RUNTIME_EXIT:", json.dumps(res["dynamic_verdicts"], ensure_ascii=False, indent=2))

    elif args.subcommand == "replay":
        s_dir = Path(getattr(args, "snapshot_dir", "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_nodepaired_snapshot_20261008T140603Z"))
        out_dir = Path(getattr(args, "out_dir", "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_shadowfill/runtime_attempt2"))
        dur = int(getattr(args, "duration", WINDOW_MIN_DURATION_SECONDS))
        res = replay_dataset_snapshot(s_dir, out_dir, dur)
        print("REPLAY_COMPLETE:", json.dumps(res["results"]["dynamic_verdicts"], ensure_ascii=False, indent=2))
    else:
        parser.error("an explicit subcommand is required")


if __name__ == "__main__":
    main()
