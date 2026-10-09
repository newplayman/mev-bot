#!/usr/bin/env python3
"""G-008 Read-only Robinhood UniswapX Open-Order Public API Observation Collector Skeleton.

Key Constraints & Scope:
1. Pure read-only operation: no wallet/private-key access, no signing, no transactions.
2. Official UniswapX open orders polling at <= 4.0 req/sec via monotonic token bucket.
3. Official 429 backoff policy: HTTP 429 means stop polling until window clears;
   never retry during throttle (which extends rolling 5m window). Honors Retry-After.
4. Preserves every output leg for multi-output orders; never sums unlike tokens.
5. Window classification: distinguishes exclusive vs open windows based on block height
   and cosigner decayStartBlock / exclusiveFiller.
6. Scope Boundary on AMM Route Quoting:
   - UniswapX OrderQuoter only resolves/validates orders; it does NOT quote AMM routes.
   - Allowlisted RH QuoterV2 is the only target for AMM execution route quoting (NOT IMPLEMENTED in this skeleton; deferred to parent).
   - No mock gross/net PnL or dummy 0.0 path is fabricated.
7. Scope Boundary on Fill Attribution:
   - API status 'filled' is an observation, not proof.
   - Strict `reconcile_fill_evidence` helper is provided for independent canonical Reactor Fill event receipt verification,
     but in-loop live on-chain reconciliation is NOT IMPLEMENTED in this polling skeleton.
8. Append-only JSONL output under /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g008/.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Protocol, Tuple, Union, runtime_checkable

try:
    import eth_abi
except ImportError:
    eth_abi = None

# Shared RPC pool module path
SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent
sys.path.insert(0, str(SCRIPT_DIR))

try:
    import gen_rh_rpc_pool as poolmod
except ImportError:
    poolmod = None

# Canonical Protocol Constants
ROBINHOOD_CHAIN_ID = 4663
ROBINHOOD_CHAIN_ID_HEX = "0x1237"
CANONICAL_REACTOR = "0x000000007a1c8e570011eedf86a2a35593013cba".lower()
CANONICAL_PERMIT2 = "0x000000000022d473030f116ddee9f6b43ac78ba3".lower()
ZERO_ADDRESS = "0x" + "0" * 40

# Official BaseReactor.sol Fill event topic
# Fill(bytes32 indexed orderHash, address indexed filler, address indexed swapper, uint256 nonce)
FILL_EVENT_TOPIC0 = "0x78ad7ec0e9f89e74012afa58738b6b661c024cb0fd185ee2f616c0a28924bd66".lower()

# Default API endpoint and pacing constants
# Official discovery query: newest open Dutch_V3 on chain 4663 with orderStatus=open
DEFAULT_ORDERS_API_URL = "https://api.uniswap.org/v2/orders?chainId=4663&limit=50&orderType=Dutch_V3&orderStatus=open"
DEFAULT_DISCOVERY_API_URL = DEFAULT_ORDERS_API_URL
DEFAULT_PACING_DB = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/rpc_pool/pacing.db"
DEFAULT_DATA_DIR = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g008"
DEFAULT_RAW_DIR = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g008/raw"
MAX_API_RPS = 4.0
MAX_DISCOVERY_RPS = 1.0
DEFAULT_KNOWN_POLL_RPS = 2.0
MIN_INTERVAL_S = 1.0 / MAX_API_RPS  # 0.25s
DEFAULT_THROTTLE_COOLDOWN_S = 300.0  # 5 minutes default for 429 block window

# Strictly allowlisted safe HTTP response headers (Date, Age, ETag, Cache-Control)
# Sensitive headers (cookies, auth, set-cookie, tokens, etc.) are strictly excluded
SAFE_RESPONSE_HEADERS = ("Date", "Age", "ETag", "Cache-Control")


def extract_safe_response_headers(headers: Any) -> Dict[str, str]:
    """Extracts strictly allowlisted safe HTTP response headers.

    Preserves only Date, Age, ETag, and Cache-Control.
    Drops all sensitive/unneeded headers (cookies, auth, tokens, etc.).
    """
    if not headers:
        return {}
    safe: Dict[str, str] = {}
    items = []
    if hasattr(headers, "items"):
        try:
            items = list(headers.items())
        except Exception:
            items = []
    elif isinstance(headers, dict):
        items = list(headers.items())

    for k, v in items:
        k_str = str(k).strip()
        k_lower = k_str.lower()
        if k_lower == "date":
            safe["Date"] = str(v)
        elif k_lower == "age":
            safe["Age"] = str(v)
        elif k_lower == "etag":
            safe["ETag"] = str(v)
        elif k_lower == "cache-control":
            safe["Cache-Control"] = str(v)
    return safe


def parse_query_filter(url: str) -> Dict[str, Any]:
    """Extracts typed query parameter filter dictionary from an API URL."""
    try:
        parsed = urllib.parse.urlparse(url)
        qs = urllib.parse.parse_qs(parsed.query)
        result: Dict[str, Any] = {}
        for k, vals in qs.items():
            if len(vals) == 1:
                val = vals[0]
                val_int = parse_strict_int(val)
                if val_int is not None and k not in ("orderType", "orderStatus", "orderHash"):
                    result[k] = val_int
                else:
                    result[k] = val
            else:
                result[k] = vals
        return result
    except Exception:
        return {}


def utc_iso_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def clean_hex(val: Any) -> str:
    if not isinstance(val, str):
        return ""
    v = val.strip().lower()
    return v if v.startswith("0x") else "0x" + v


def is_valid_hex_address(val: Any) -> bool:
    if not isinstance(val, str):
        return False
    v = val.strip().lower()
    return len(v) == 42 and v.startswith("0x") and all(c in "0123456789abcdef" for c in v[2:])


def is_valid_hex_hash(val: Any) -> bool:
    if not isinstance(val, str):
        return False
    v = val.strip().lower()
    return len(v) == 66 and v.startswith("0x") and all(c in "0123456789abcdef" for c in v[2:])


def parse_strict_int(val: Any) -> Optional[int]:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, str):
        v = val.strip()
        try:
            return int(v, 16) if v.startswith("0x") or v.startswith("0X") else int(v)
        except ValueError:
            return None
    return None


# ==============================================================================
# 1. API Token Bucket Rate Limiter
# ==============================================================================

class TokenBucketLimiter:
    """Strict in-process token bucket rate limiter using monotonic clock.

    Guarantees API poll rate <= max_rps (default <= 4.0 req/s).
    """

    def __init__(self, max_rps: float = MAX_API_RPS, burst: float = 1.0):
        self.rate = min(float(max_rps), MAX_API_RPS)
        self.burst = max(1.0, float(burst))
        self.tokens = self.burst
        self.last_update = time.monotonic()

    def acquire(self) -> float:
        """Blocks monotonically until a token is available. Returns wait duration in seconds."""
        now = time.monotonic()
        elapsed = now - self.last_update
        self.last_update = now
        self.tokens = min(self.burst, self.tokens + elapsed * self.rate)

        if self.tokens >= 1.0:
            self.tokens -= 1.0
            return 0.0

        needed = 1.0 - self.tokens
        wait_s = needed / self.rate
        time.sleep(wait_s)
        self.last_update = time.monotonic()
        self.tokens = 0.0
        return wait_s


# ==============================================================================
# 2. Multi-Output Order Data Structures & Accounting
# ==============================================================================

@dataclass
class OutputLeg:
    token: str
    amount: Optional[int]
    recipient: str
    start_amount: Optional[int] = None
    end_amount: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "token": self.token,
            "amount": str(self.amount) if self.amount is not None else None,
            "recipient": self.recipient,
            "start_amount": str(self.start_amount) if self.start_amount is not None else None,
            "end_amount": str(self.end_amount) if self.end_amount is not None else None,
        }


@dataclass
class ParsedOrder:
    order_hash: str
    chain_id: int
    order_type: str
    order_status: str
    swapper: str
    nonce: Optional[int]
    created_at: Optional[int]
    deadline: Optional[int]
    reactor: str
    input_token: str
    input_amount: Optional[int]
    output_legs: List[OutputLeg]
    cosigner_exclusive_filler: Optional[str]
    cosigner_decay_start_block: Optional[int]
    cosigner_input_override: Optional[str]
    cosigner_output_overrides: List[str]
    encoded_order: str
    signature: str
    first_seen_epoch: float
    last_seen_epoch: float
    seen_count: int = 1
    # Phase 2 dynamic fields:
    tx_hash: Optional[str] = None
    fill_block: Optional[int] = None
    fill_timestamp: Optional[int] = None
    settled_amounts: List[Dict[str, Any]] = field(default_factory=list)
    raw_input: Optional[Dict[str, Any]] = None
    raw_outputs: List[Dict[str, Any]] = field(default_factory=list)
    raw_cosigner_data: Optional[Dict[str, Any]] = None

    def is_exclusive_fill(self) -> Optional[bool]:
        """Returns True if fill occurred during exclusive window (fillBlock < decayStartBlock)."""
        if self.fill_block is None or self.cosigner_decay_start_block is None:
            return None
        return self.fill_block < self.cosigner_decay_start_block

    def is_open_competition_eligible(self) -> bool:
        """Determines if the order belongs in the open competition denominator.

        Orders filled during the exclusive window (fillBlock < decayStartBlock) are excluded.
        """
        excl = self.is_exclusive_fill()
        if excl is True:
            return False
        return True

    def update_dynamic_fields(self, new_order: ParsedOrder) -> None:
        """Updates dynamic API fields while preserving first-seen identity and epoch."""
        self.seen_count += 1
        self.last_seen_epoch = new_order.last_seen_epoch
        self.order_status = new_order.order_status
        self.input_token = new_order.input_token
        self.input_amount = new_order.input_amount
        self.output_legs = new_order.output_legs
        self.cosigner_exclusive_filler = new_order.cosigner_exclusive_filler
        self.cosigner_decay_start_block = new_order.cosigner_decay_start_block
        self.cosigner_input_override = new_order.cosigner_input_override
        self.cosigner_output_overrides = new_order.cosigner_output_overrides
        self.tx_hash = new_order.tx_hash
        self.fill_block = new_order.fill_block
        self.fill_timestamp = new_order.fill_timestamp
        self.settled_amounts = new_order.settled_amounts
        if new_order.encoded_order:
            self.encoded_order = new_order.encoded_order
        if new_order.signature:
            self.signature = new_order.signature
        if new_order.raw_input:
            self.raw_input = new_order.raw_input
        if new_order.raw_outputs:
            self.raw_outputs = new_order.raw_outputs
        if new_order.raw_cosigner_data:
            self.raw_cosigner_data = new_order.raw_cosigner_data


def parse_order_outputs(order_dict: Dict[str, Any]) -> Tuple[str, Optional[int], List[OutputLeg]]:
    """Extract input leg and ALL output legs without skipping or loss of multi-output legs.

    Supports both top-level JSON fields and encodedOrder ABI unpack where available.
    """
    input_token = "0x" + "0" * 40
    input_amount = None
    legs: List[OutputLeg] = []

    # 1. Inspect top-level API 'input' field if structured
    raw_input = order_dict.get("input")
    if isinstance(raw_input, dict):
        input_token = clean_hex(raw_input.get("token") or raw_input.get("tokenIn") or "")
        input_amount = parse_strict_int(raw_input.get("amount") or raw_input.get("startAmount"))

    # 2. Inspect top-level API 'outputs' field
    raw_outputs = order_dict.get("outputs")
    if isinstance(raw_outputs, list) and len(raw_outputs) > 0:
        for out in raw_outputs:
            if isinstance(out, dict):
                o_tok = clean_hex(out.get("token") or out.get("tokenOut") or "")
                o_amt = parse_strict_int(out.get("amount") or out.get("startAmount") or out.get("endAmount"))
                o_rec = clean_hex(out.get("recipient") or order_dict.get("swapper") or "")
                s_amt = parse_strict_int(out.get("startAmount"))
                e_amt = parse_strict_int(out.get("endAmount"))
                legs.append(OutputLeg(
                    token=o_tok,
                    amount=o_amt,
                    recipient=o_rec,
                    start_amount=s_amt,
                    end_amount=e_amt,
                ))

    # 3. Fallback: try ABI decode of encodedOrder if outputs are empty and eth_abi is present
    if not legs and eth_abi is not None:
        enc = order_dict.get("encodedOrder") or order_dict.get("encoded_order")
        if isinstance(enc, str) and enc.startswith("0x") and len(enc) > 130:
            try:
                # Canonical V3 Dutch Order ABI Type
                order_bytes = bytes.fromhex(enc[2:])
                _ORDER_INFO = "(address,address,uint256,uint256,address,bytes)"
                _CURVE = "(uint256,int256[])"
                _INPUT = f"(address,uint256,{_CURVE},uint256,uint256)"
                _OUTPUT = f"(address,uint256,{_CURVE},address,uint256,uint256)"
                _COSIGNER = "(uint256,address,uint256,uint256,uint256[])"
                v3_type = f"({_ORDER_INFO},address,uint256,{_INPUT},{_OUTPUT}[],{_COSIGNER},bytes)"
                decoded = eth_abi.decode([v3_type], order_bytes, strict=False)[0]
                # decoded: (info, cosigner, overrideBps, input, outputs, cosignerData, sig)
                inp_tuple = decoded[3]
                input_token = clean_hex(inp_tuple[0])
                input_amount = inp_tuple[1]
                outputs_list = decoded[4]
                for o in outputs_list:
                    # o: (token, amount, curve, recipient, startAmount, endAmount)
                    legs.append(OutputLeg(
                        token=clean_hex(o[0]),
                        amount=o[1],
                        recipient=clean_hex(o[3]),
                        start_amount=o[4] if len(o) > 4 else None,
                        end_amount=o[5] if len(o) > 5 else None,
                    ))
            except Exception:
                pass

    return input_token, input_amount, legs


def parse_api_order_record(order_dict: Dict[str, Any], seen_epoch: float) -> Optional[ParsedOrder]:
    """Parses raw JSON order dictionary into ParsedOrder record."""
    ohash = clean_hex(order_dict.get("orderHash", ""))
    if not is_valid_hex_hash(ohash):
        return None

    chain_id = parse_strict_int(order_dict.get("chainId"))
    otype = str(order_dict.get("type") or "")
    ostatus = str(order_dict.get("orderStatus") or "UNKNOWN")
    swapper = clean_hex(order_dict.get("swapper") or "")
    nonce = parse_strict_int(order_dict.get("nonce"))
    created_at = parse_strict_int(order_dict.get("createdAt"))
    deadline = parse_strict_int(order_dict.get("deadline"))

    cosigner_data = order_dict.get("cosignerData") if isinstance(order_dict.get("cosignerData"), dict) else {}
    decay_start = parse_strict_int(cosigner_data.get("decayStartBlock"))
    exclusive_filler = clean_hex(cosigner_data.get("exclusiveFiller") or "")
    input_override = cosigner_data.get("inputOverride")
    output_overrides = cosigner_data.get("outputOverrides", [])

    reactor = clean_hex(order_dict.get("reactor") or "")
    encoded_order = str(order_dict.get("encodedOrder") or "")
    signature = str(order_dict.get("signature") or "")

    inp_tok, inp_amt, out_legs = parse_order_outputs(order_dict)

    tx_hash = clean_hex(order_dict.get("txHash") or "")
    fill_block = parse_strict_int(order_dict.get("fillBlock"))
    fill_timestamp = parse_strict_int(order_dict.get("fillTimestamp"))
    settled_amounts = order_dict.get("settledAmounts") if isinstance(order_dict.get("settledAmounts"), list) else []

    return ParsedOrder(
        order_hash=ohash,
        chain_id=chain_id,
        order_type=otype,
        order_status=ostatus,
        swapper=swapper,
        nonce=nonce,
        created_at=created_at,
        deadline=deadline,
        reactor=reactor,
        input_token=inp_tok,
        input_amount=inp_amt,
        output_legs=out_legs,
        cosigner_exclusive_filler=exclusive_filler if exclusive_filler != ZERO_ADDRESS else None,
        cosigner_decay_start_block=decay_start,
        cosigner_input_override=str(input_override) if input_override is not None else None,
        cosigner_output_overrides=[str(x) for x in output_overrides],
        encoded_order=encoded_order,
        signature=signature,
        first_seen_epoch=seen_epoch,
        last_seen_epoch=seen_epoch,
        seen_count=1,
        tx_hash=tx_hash if is_valid_hex_hash(tx_hash) else None,
        fill_block=fill_block,
        fill_timestamp=fill_timestamp,
        settled_amounts=settled_amounts,
        raw_input=order_dict.get("input") if isinstance(order_dict.get("input"), dict) else None,
        raw_outputs=order_dict.get("outputs") if isinstance(order_dict.get("outputs"), list) else [],
        raw_cosigner_data=cosigner_data if isinstance(cosigner_data, dict) else None,
    )


# ==============================================================================
# 3. Window State & Exclusivity Classification
# ==============================================================================

def classify_order_window(order: ParsedOrder, current_block: Optional[int]) -> Dict[str, Any]:
    """Classifies whether the order is in EXCLUSIVE_WINDOW, OPEN_WINDOW, or UNKNOWN.

    Rules:
    - If cosigner_exclusive_filler is None or ZERO_ADDRESS: order skipped exclusivity -> OPEN_WINDOW.
    - If cosigner_decay_start_block is None or current_block is None: window timing remains UNKNOWN.
    - If current_block <= cosigner_decay_start_block: EXCLUSIVE_WINDOW.
    - If current_block > cosigner_decay_start_block: OPEN_WINDOW.
    """
    excl = order.cosigner_exclusive_filler
    has_excl_filler = bool(excl and is_valid_hex_address(excl) and excl.lower() != ZERO_ADDRESS)

    if not has_excl_filler:
        return {
            "window_category": "OPEN_WINDOW",
            "reason": "NO_EXCLUSIVE_FILLER",
            "exclusive_filler": None,
            "decay_start_block": order.cosigner_decay_start_block,
            "blocks_to_decay": 0,
            "is_exclusive": False,
        }

    dsb = order.cosigner_decay_start_block
    if dsb is None or current_block is None:
        return {
            "window_category": "UNKNOWN",
            "reason": "MISSING_BLOCK_PROVENANCE",
            "exclusive_filler": excl,
            "decay_start_block": dsb,
            "blocks_to_decay": "UNKNOWN",
            "is_exclusive": "UNKNOWN",
        }

    blocks_diff = dsb - current_block
    if current_block <= dsb:
        return {
            "window_category": "EXCLUSIVE_WINDOW",
            "reason": "BEFORE_OR_AT_DECAY_START",
            "exclusive_filler": excl,
            "decay_start_block": dsb,
            "blocks_to_decay": blocks_diff,
            "is_exclusive": True,
        }
    else:
        return {
            "window_category": "OPEN_WINDOW",
            "reason": "PAST_DECAY_START",
            "exclusive_filler": excl,
            "decay_start_block": dsb,
            "blocks_to_decay": blocks_diff,
            "is_exclusive": False,
        }


# ==============================================================================
# 4. Fill Reconciliation & False Attribution Rejection
# ==============================================================================

@dataclass
class VerifiedFillProvenance:
    order_hash: str
    is_proven: bool
    fill_status: str  # PROVEN_ONCHAIN, UNPROVEN_API_OBSERVED, UNFILLED
    proven_filler: Optional[str] = None
    proven_tx_hash: Optional[str] = None
    proven_block_number: Optional[int] = None
    proven_timestamp: Optional[int] = None
    rejection_reason: Optional[str] = None


def reconcile_fill_evidence(
    order: ParsedOrder,
    reactor_fill_log: Optional[Dict[str, Any]] = None,
    block_header: Optional[Dict[str, Any]] = None,
) -> VerifiedFillProvenance:
    """Strictly reconciles API fill state against authentic on-chain Reactor log evidence.

    CRITICAL SCOPE BOUNDARY:
    - This function is a strict verification helper designed to evaluate on-chain BaseReactor Fill receipts
      and reject false API attributions (fails closed).
    - In-loop live on-chain reconciliation is NOT IMPLEMENTED in this skeleton Orders API collector;
      integrating real block/log receipts into the live collection loop is deferred to the parent's attribution stage.

    Fails closed verification rules:
    - API reporting 'filled' without on-chain event receipt is marked UNPROVEN_API_OBSERVED.
    - Reactor log must originate from canonical CANONICAL_REACTOR.
    - Topic0 must strictly match FILL_EVENT_TOPIC0.
    - Topic1 orderHash must strictly match order.order_hash.
    - Dirty padding on filler (topic2) or swapper (topic3) rejects the log.
    - Swapper and nonce must match order fields.
    """
    if reactor_fill_log is None:
        if order.order_status.lower() == "filled":
            return VerifiedFillProvenance(
                order_hash=order.order_hash,
                is_proven=False,
                fill_status="UNPROVEN_API_OBSERVED",
                rejection_reason="API_STATUS_FILLED_LACKS_INDEPENDENT_ONCHAIN_RECEIPT",
            )
        return VerifiedFillProvenance(
            order_hash=order.order_hash,
            is_proven=False,
            fill_status="UNFILLED",
        )

    # 1. Address check
    emitter = clean_hex(reactor_fill_log.get("address", ""))
    if emitter != CANONICAL_REACTOR:
        return VerifiedFillProvenance(
            order_hash=order.order_hash,
            is_proven=False,
            fill_status="UNPROVEN_API_OBSERVED",
            rejection_reason=f"WRONG_REACTOR_EMITTER:{emitter}",
        )

    # 2. Topic length and topic0 check
    topics = reactor_fill_log.get("topics")
    if not isinstance(topics, list) or len(topics) != 4:
        return VerifiedFillProvenance(
            order_hash=order.order_hash,
            is_proven=False,
            fill_status="UNPROVEN_API_OBSERVED",
            rejection_reason="MALFORMED_TOPICS_LENGTH",
        )

    if clean_hex(topics[0]) != FILL_EVENT_TOPIC0:
        return VerifiedFillProvenance(
            order_hash=order.order_hash,
            is_proven=False,
            fill_status="UNPROVEN_API_OBSERVED",
            rejection_reason="TOPIC0_NOT_FILL_EVENT",
        )

    # 3. Topic1 orderHash match
    log_ohash = clean_hex(topics[1])
    if log_ohash != order.order_hash.lower():
        return VerifiedFillProvenance(
            order_hash=order.order_hash,
            is_proven=False,
            fill_status="UNPROVEN_API_OBSERVED",
            rejection_reason=f"ORDER_HASH_MISMATCH:log={log_ohash}:order={order.order_hash}",
        )

    # 4. Dirty padding check
    t2 = clean_hex(topics[2])
    t3 = clean_hex(topics[3])
    if len(t2) != 66 or len(t3) != 66:
        return VerifiedFillProvenance(
            order_hash=order.order_hash,
            is_proven=False,
            fill_status="UNPROVEN_API_OBSERVED",
            rejection_reason="MALFORMED_INDEXED_ADDRESS_TOPIC",
        )

    if t2[2:26] != "0" * 24 or t3[2:26] != "0" * 24:
        return VerifiedFillProvenance(
            order_hash=order.order_hash,
            is_proven=False,
            fill_status="UNPROVEN_API_OBSERVED",
            rejection_reason="DIRTY_PADDING_ON_FILLER_OR_SWAPPER",
        )

    filler_addr = "0x" + t2[26:66]
    swapper_addr = "0x" + t3[26:66]

    # 5. Swapper match
    if swapper_addr.lower() != order.swapper.lower():
        return VerifiedFillProvenance(
            order_hash=order.order_hash,
            is_proven=False,
            fill_status="UNPROVEN_API_OBSERVED",
            rejection_reason=f"SWAPPER_MISMATCH:log={swapper_addr}:order={order.swapper}",
        )

    # 6. Nonce from data check
    data_hex = clean_hex(reactor_fill_log.get("data", ""))
    if len(data_hex) >= 66:
        try:
            log_nonce = int(data_hex[2:66], 16)
            if order.nonce is not None and log_nonce != order.nonce:
                return VerifiedFillProvenance(
                    order_hash=order.order_hash,
                    is_proven=False,
                    fill_status="UNPROVEN_API_OBSERVED",
                    rejection_reason=f"NONCE_MISMATCH:log={log_nonce}:order={order.nonce}",
                )
        except ValueError:
            return VerifiedFillProvenance(
                order_hash=order.order_hash,
                is_proven=False,
                fill_status="UNPROVEN_API_OBSERVED",
                rejection_reason="DATA_NONCE_UNPARSEABLE",
            )

    # 7. Block and tx hash provenance
    tx_hash = clean_hex(reactor_fill_log.get("transactionHash", ""))
    blk_num = parse_strict_int(reactor_fill_log.get("blockNumber"))
    blk_ts = None
    if block_header and "timestamp" in block_header:
        blk_ts = parse_strict_int(block_header.get("timestamp"))

    return VerifiedFillProvenance(
        order_hash=order.order_hash,
        is_proven=True,
        fill_status="PROVEN_ONCHAIN",
        proven_filler=filler_addr,
        proven_tx_hash=tx_hash if is_valid_hex_hash(tx_hash) else None,
        proven_block_number=blk_num,
        proven_timestamp=blk_ts,
    )


# ==============================================================================
# 5. Route Quote Skeleton (AMM Route Quoting Deferred)
# ==============================================================================

@dataclass
class RouteQuoteEvidence:
    """Narrow typed record for downstream AMM route quoting module.

    CRITICAL SCOPE BOUNDARY:
    - UniswapX OrderQuoter only resolves/validates orders; it does NOT quote AMM routes.
    - Real AMM routing quotes must target allowlisted Robinhood QuoterV2 (to be implemented by parent).
    - In this public Orders API observation skeleton, AMM route quoting is NOT IMPLEMENTED.
    - Quote evidence is strictly absent: no gross profit, net profit, or placeholder numbers are fabricated.
    """
    order_hash: str
    quote_implemented: bool = False
    quote_evidence_present: bool = False
    detail: str = "AMM_ROUTE_QUOTING_NOT_IMPLEMENTED"


def parse_and_validate_utc_deadline(deadline_utc_iso: Optional[str], current_epoch: Optional[float] = None) -> Optional[float]:
    """Parses and strictly validates UTC deadline ISO string.

    Fails closed:
    - If deadline_utc_iso is None or empty, returns None.
    - If unparseable ISO format, raises ValueError.
    - If timezone-naive (no tz offset), raises ValueError.
    - If deadline <= current_epoch (past or equal), raises ValueError.
    """
    if not deadline_utc_iso:
        return None

    now_epoch = time.time() if current_epoch is None else float(current_epoch)
    s = deadline_utc_iso.strip()
    iso_str = (s[:-1] + "+00:00") if s.endswith("Z") else s

    try:
        parsed_dt = dt.datetime.fromisoformat(iso_str)
    except Exception as exc:
        raise ValueError(f"Invalid deadline_utc_iso format {deadline_utc_iso!r}: {exc}") from exc

    if parsed_dt.tzinfo is None or parsed_dt.utcoffset() is None:
        raise ValueError(f"deadline_utc_iso {deadline_utc_iso!r} must be timezone-aware (e.g. UTC 'Z' or '+00:00')")

    deadline_epoch = parsed_dt.timestamp()
    if deadline_epoch <= now_epoch:
        raise ValueError(
            f"deadline_utc_iso {deadline_utc_iso!r} (epoch {deadline_epoch}) is in the past or equal to current time ({now_epoch})"
        )

    return deadline_epoch


# ==============================================================================
# 6. Optional Downstream Integration Hook & Coverage Accounting
# ==============================================================================

@runtime_checkable
class LunaIntegrationHook(Protocol):
    """Optional typed callback interface for Luna's downstream quote/fill module.

    CRITICAL SCOPE BOUNDARY:
    - Avoids fake quote values or UNKNOWN-as-success.
    - Pure notification interface: Luna processes quotes/fills separately.
    """

    def on_order_observed(self, order: ParsedOrder, event_meta: Dict[str, Any]) -> None:
        ...

    def on_order_updated(self, order: ParsedOrder, event_meta: Dict[str, Any]) -> None:
        ...


@dataclass
class ValidCoverageAccounting:
    """Per-interval valid observation accounting measuring continuous wall-clock intervals.

    Rules:
    - Measures wall-clock intervals between timely successful HTTP 200 observations,
      NOT only request latency.
    - Configurable maximum observation gap (default 10.0s).
    - A single successful response is an observation instant (0s coverage).
    - Continuous wall time is VALID only between timely successful HTTP 200 observations
      where gap <= max_observation_gap_s and uninterrupted by errors / 429.
    - Rate limiter sleeps inside a valid max-gap are counted as wall time in the surrounding valid interval.
    - Intervals across errors, 429 cooldown, missing polls, or gap > max_gap are split/rejected as unavailable.
    - On deadline stop, valid walltime includes only up to the last successful observation.
    """
    start_iso: str
    start_epoch: float
    max_observation_gap_s: float = 10.0
    deadline_iso: Optional[str] = None
    deadline_epoch: Optional[float] = None
    end_iso: Optional[str] = None
    end_epoch: Optional[float] = None
    valid_observation_seconds: float = 0.0
    cooldown_seconds: float = 0.0
    error_seconds: float = 0.0
    total_wall_clock_seconds: float = 0.0
    intervals_recorded: int = 0
    last_successful_observation_epoch: Optional[float] = None
    last_successful_observation_iso: Optional[str] = None
    first_successful_observation_epoch: Optional[float] = None
    first_successful_observation_iso: Optional[str] = None
    unavailable_intervals: List[Dict[str, Any]] = field(default_factory=list)
    poll_completion_timestamps: List[Dict[str, Any]] = field(default_factory=list)

    def record_poll_completion(
        self,
        status: int,
        finish_epoch: float,
        request_type: str = "DISCOVERY",
        error_detail: Optional[str] = None,
        duration_s: float = 0.0,
    ) -> None:
        """Records discovery/status poll completion timestamp and updates continuous wall time."""
        finish_iso = dt.datetime.fromtimestamp(finish_epoch, tz=dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        self.poll_completion_timestamps.append({
            "epoch": finish_epoch,
            "iso": finish_iso,
            "request_type": request_type,
            "status": status,
            "duration_s": round(duration_s, 4),
        })
        self.intervals_recorded += 1

        if status == 200 and not error_detail:
            if self.last_successful_observation_epoch is None:
                # First observation or restart after interruption:
                # A single successful response is an observation instant (0s coverage)
                self.last_successful_observation_epoch = finish_epoch
                self.last_successful_observation_iso = finish_iso
                if self.first_successful_observation_epoch is None:
                    self.first_successful_observation_epoch = finish_epoch
                    self.first_successful_observation_iso = finish_iso
            else:
                gap = finish_epoch - self.last_successful_observation_epoch
                if gap < 0:
                    gap = 0.0
                if gap <= self.max_observation_gap_s:
                    # Continuous wall time within timely observation gap is VALID
                    self.valid_observation_seconds += gap
                    self.last_successful_observation_epoch = finish_epoch
                    self.last_successful_observation_iso = finish_iso
                else:
                    # Gap exceeds max_observation_gap_s: split/reject interval
                    # Becomes explicit unavailable gap, not VALID
                    self.unavailable_intervals.append({
                        "start_epoch": self.last_successful_observation_epoch,
                        "end_epoch": finish_epoch,
                        "duration_s": round(gap, 3),
                        "reason": "MAX_GAP_EXCEEDED",
                    })
                    # First successful response after gap starts a new interval
                    self.last_successful_observation_epoch = finish_epoch
                    self.last_successful_observation_iso = finish_iso
        elif status == 429:
            # 429 interrupts valid observation sequence
            self.last_successful_observation_epoch = None
        else:
            # Errors also interrupt valid observation sequence
            self.last_successful_observation_epoch = None
            if duration_s > 0:
                self.error_seconds += duration_s
                self.unavailable_intervals.append({
                    "start_epoch": max(self.start_epoch, finish_epoch - duration_s),
                    "end_epoch": finish_epoch,
                    "duration_s": round(duration_s, 3),
                    "reason": f"HTTP_ERROR_{status}" if status > 0 else f"ERROR_{error_detail or 'UNKNOWN'}",
                })

    def record_cooldown_interval(self, start_epoch: float, end_epoch: float, reason: str = "COOLDOWN_429") -> None:
        """Records complete cooldown wait interval as unavailable."""
        dur = max(0.0, end_epoch - start_epoch)
        self.cooldown_seconds += dur
        self.unavailable_intervals.append({
            "start_epoch": start_epoch,
            "end_epoch": end_epoch,
            "duration_s": round(dur, 3),
            "reason": reason,
        })
        self.last_successful_observation_epoch = None

    def record_interval(self, duration_s: float, status_category: str) -> None:
        """Compatibility helper for direct interval accounting."""
        self.intervals_recorded += 1
        d = max(0.0, float(duration_s))
        if status_category == "VALID":
            self.valid_observation_seconds += d
        elif status_category == "COOLDOWN_429":
            self.cooldown_seconds += d
            self.unavailable_intervals.append({
                "duration_s": round(d, 3),
                "reason": "COOLDOWN_429",
            })
            self.last_successful_observation_epoch = None
        else:
            self.error_seconds += d
            self.unavailable_intervals.append({
                "duration_s": round(d, 3),
                "reason": status_category,
            })
            self.last_successful_observation_epoch = None

    def finalize(self, end_epoch: Optional[float] = None) -> Dict[str, Any]:
        now = end_epoch or time.time()
        self.end_epoch = now
        self.end_iso = dt.datetime.fromtimestamp(now, tz=dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        self.total_wall_clock_seconds = max(0.0, self.end_epoch - self.start_epoch)

        # On deadline stop, valid walltime includes only up to the last successful observation.
        # Check trailing gap between last observation and stop
        if self.last_successful_observation_epoch is not None:
            trailing_gap = self.end_epoch - self.last_successful_observation_epoch
            if trailing_gap > self.max_observation_gap_s:
                self.unavailable_intervals.append({
                    "start_epoch": self.last_successful_observation_epoch,
                    "end_epoch": self.end_epoch,
                    "duration_s": round(trailing_gap, 3),
                    "reason": "TRAILING_GAP_EXCEEDED",
                })

        ratio = (self.valid_observation_seconds / self.total_wall_clock_seconds) if self.total_wall_clock_seconds > 0 else 0.0
        return {
            "start_iso": self.start_iso,
            "end_iso": self.end_iso,
            "deadline_iso": self.deadline_iso,
            "max_observation_gap_s": self.max_observation_gap_s,
            "total_wall_clock_seconds": round(self.total_wall_clock_seconds, 3),
            "valid_observation_seconds": round(self.valid_observation_seconds, 3),
            "cooldown_seconds": round(self.cooldown_seconds, 3),
            "error_seconds": round(self.error_seconds, 3),
            "coverage_ratio": round(ratio, 4),
            "intervals_recorded": self.intervals_recorded,
            "last_successful_observation_iso": self.last_successful_observation_iso,
            "unavailable_intervals": self.unavailable_intervals,
            "poll_completions_count": len(self.poll_completion_timestamps),
        }


# ==============================================================================
# 7. Main Bounded Collector Engine
# ==============================================================================

class UniswapXResearchCollector:
    """Bounded, read-only UniswapX public Orders API observation collector for Robinhood chain.

    Features:
    - Monotonic token bucket rate limiter:
      * Discovery requests <= 1.0 rps
      * Known order hash polling <= 2.0 rps
      * Overall cap <= 4.0 rps total with burst 1.0.
    - Conservative HTTP 429 backoff tracking rolling block window (stops polling until cleared).
    - Verbatim raw response body persistence under external data dir raw/ with unique UTC filename,
      hash, and linkage to observation events.
    - Multi-output leg preservation without summing unlike tokens.
    - Valid coverage accounting strictly excluding 429 cooldown and error intervals.
    - Integration hook interface for Luna module without fake quote values.
    - Shared RhRpcPool client integration using pacing DB for chain head provenance without pool edits.
    """

    def __init__(
        self,
        orders_api_url: str = DEFAULT_DISCOVERY_API_URL,
        data_dir: str = DEFAULT_DATA_DIR,
        raw_dir: Optional[str] = None,
        pacing_db: str = DEFAULT_PACING_DB,
        max_rps: float = MAX_API_RPS,
        discovery_rps: float = MAX_DISCOVERY_RPS,
        known_poll_rps: float = DEFAULT_KNOWN_POLL_RPS,
        throttle_cooldown_s: float = DEFAULT_THROTTLE_COOLDOWN_S,
        max_observation_gap_s: float = 10.0,
        dry_run: bool = False,
        luna_hook: Optional[LunaIntegrationHook] = None,
        rpc_pool: Optional[Any] = None,
        enable_rpc_pool: bool = False,
        allow_alchemy_fallback: bool = False,
        enable_quote_fill_hook: bool = False,
    ):
        self.orders_api_url = orders_api_url
        self.data_dir = Path(data_dir)
        self.raw_dir = Path(raw_dir) if raw_dir else (self.data_dir / "raw")
        self.pacing_db = pacing_db
        self.chain_id = ROBINHOOD_CHAIN_ID
        self.max_observation_gap_s = float(max_observation_gap_s)

        # Pacing: total limiter <= 4.0, discovery <= 1.0, known poll <= 2.0
        self.max_total_rps = min(float(max_rps), MAX_API_RPS)
        self.discovery_rps = min(float(discovery_rps), MAX_DISCOVERY_RPS)
        self.known_poll_rps = min(float(known_poll_rps), DEFAULT_KNOWN_POLL_RPS)

        self.total_limiter = TokenBucketLimiter(max_rps=self.max_total_rps, burst=1.0)
        self.discovery_limiter = TokenBucketLimiter(max_rps=self.discovery_rps, burst=1.0)
        self.known_poll_limiter = TokenBucketLimiter(max_rps=self.known_poll_rps, burst=1.0)
        # Compatibility alias
        self.limiter = self.total_limiter

        self.throttle_cooldown_s = throttle_cooldown_s
        self.dry_run = dry_run
        self.luna_hook = luna_hook

        # RhRpcPool setup: only opt_in_alchemy=False with configured pacing DB
        if rpc_pool is not None:
            self.rpc_pool = rpc_pool
        elif enable_rpc_pool and poolmod is not None:
            self.rpc_pool = poolmod.RhRpcPool(
                pacing_db=self.pacing_db,
                opt_in_alchemy=allow_alchemy_fallback,
            )
        else:
            self.rpc_pool = None

        if enable_quote_fill_hook:
            if self.rpc_pool is None:
                raise ValueError("quote/fill hook requires an explicitly enabled read-only RPC pool")
            try:
                from .gen_g008_route_quote_fill import LunaQuoteFillHook
            except ImportError:
                from gen_g008_route_quote_fill import LunaQuoteFillHook
            self.luna_hook = LunaQuoteFillHook(self.rpc_pool, self.data_dir)

        self.cooldown_until_monotonic = 0.0
        self.total_polls = 0
        self.http_200_count = 0
        self.http_429_count = 0
        self.http_other_errors = 0
        self.discovered_orders: Dict[str, ParsedOrder] = {}
        self.latest_discovery_order_count: Optional[int] = None
        self.latest_discovery_meta: Optional[Dict[str, Any]] = None

        self.coverage_tracker = ValidCoverageAccounting(
            start_iso=utc_iso_now(),
            start_epoch=time.time(),
            max_observation_gap_s=self.max_observation_gap_s,
        )

    @property
    def discovery_query_filter(self) -> Dict[str, Any]:
        """Typed query parameter filter dictionary for discovery requests."""
        return parse_query_filter(self.orders_api_url)

    def get_status_counts(self) -> Dict[str, int]:
        """Calculates current count breakdown across observed order statuses."""
        counts: Dict[str, int] = {}
        for order in self.discovered_orders.values():
            st = str(order.order_status or "UNKNOWN").lower()
            counts[st] = counts.get(st, 0) + 1
        return counts

    def get_order_scope(self) -> Dict[str, Any]:
        """Specifies order scope boundary.

        The collector scope is strictly the latest open single page (<= 50 orders).
        Swagger document specifies /orders has no cursor pagination.
        When page has 50 orders, or earlier open orders exist, or uncollected universe exists,
        they are strictly classified as UNKNOWN.
        Network observation coverage is kept separate from full order scope.
        """
        page_cnt = self.latest_discovery_order_count
        is_full = (page_cnt >= 50) if page_cnt is not None else "UNKNOWN"
        return {
            "scope_type": "LATEST_OPEN_PAGE_ONLY",
            "page_limit": 50,
            "latest_page_order_count": page_cnt if page_cnt is not None else "UNKNOWN",
            "is_page_full_50": is_full,
            "earlier_open_orders": "UNKNOWN",
            "full_order_universe": "UNKNOWN",
            "scope_boundary_status": "LATEST_OPEN_PAGE_OBSERVED_UNIVERSE_UNKNOWN",
            "network_coverage_separated": True,
            "note": "Scope limited to newest single-page open Dutch_V3 orders (limit 50). Earlier open orders or uncollected universe remain strictly UNKNOWN.",
        }

    def _ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.raw_dir.mkdir(parents=True, exist_ok=True)

    def _ensure_data_dir(self) -> None:
        self._ensure_dirs()

    def is_throttled(self) -> Tuple[bool, float]:
        now = time.monotonic()
        remaining = self.cooldown_until_monotonic - now
        return (remaining > 0.0), max(0.0, remaining)

    def record_429_backoff(self, retry_after_s: Optional[float] = None) -> float:
        """Applies cooldown on HTTP 429 without polling during block."""
        cd = max(self.throttle_cooldown_s, float(retry_after_s or 0.0))
        self.cooldown_until_monotonic = time.monotonic() + cd
        self.http_429_count += 1
        return cd

    def get_chain_head_block(self) -> Optional[int]:
        """Fetches current block height via shared RPC pool if configured."""
        if self.rpc_pool is None:
            return None
        try:
            res = self.rpc_pool.request("eth_blockNumber")
            if isinstance(res, dict):
                return parse_strict_int(res.get("result"))
            return parse_strict_int(res)
        except Exception:
            return None

    def _save_raw_response(
        self,
        url: str,
        status: int,
        body_bytes: bytes,
        started_iso: str,
        finished_iso: str,
        extra_meta: Optional[Dict[str, Any]] = None,
        response_headers: Optional[Dict[str, str]] = None,
        response_time_ms: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Saves complete verbatim response body to external raw directory."""
        self._ensure_dirs()
        body_sha256 = hashlib.sha256(body_bytes).hexdigest()
        ts_clean = started_iso.replace("-", "").replace(":", "").replace(".", "_")
        fname = f"raw_{ts_clean}_{status}_{body_sha256[:10]}.json"
        raw_path = self.raw_dir / fname
        with open(raw_path, "wb") as f:
            f.write(body_bytes)

        meta: Dict[str, Any] = {
            "url": url,
            "status": status,
            "started_iso": started_iso,
            "finished_iso": finished_iso,
            "content_length": len(body_bytes),
            "sha256": body_sha256,
            "raw_path": str(raw_path),
        }
        if response_headers is not None:
            meta["response_headers"] = response_headers
        if response_time_ms is not None:
            meta["response_time_ms"] = response_time_ms
        if extra_meta:
            meta.update(extra_meta)
        return meta

    def poll_api_url(
        self,
        url: str,
        request_type: str = "DISCOVERY",
        timeout_s: float = 10.0,
    ) -> Tuple[int, Optional[Dict[str, Any]], Dict[str, Any]]:
        """Paces and performs a GET request, persisting verbatim raw response body and safe headers."""
        # Dual-limiter acquire: total <= 4.0 rps and per-stream limit
        self.total_limiter.acquire()
        if request_type == "DISCOVERY":
            self.discovery_limiter.acquire()
        else:
            self.known_poll_limiter.acquire()

        throttled, rem = self.is_throttled()
        if throttled:
            return 429, None, {
                "cooldown_remaining_s": rem,
                "skipped": True,
                "url": url,
                "query_filter": parse_query_filter(url),
                "response_headers": {},
                "response_time_ms": 0.0,
            }

        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "g008-uniswapx-research/1.0 (read-only)",
                "Accept": "application/json",
            },
        )
        started_epoch = time.time()
        started_iso = utc_iso_now()

        status: int = 0
        body_bytes: bytes = b""

        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                finished_epoch = time.time()
                finished_iso = utc_iso_now()
                response_time_ms = round((finished_epoch - started_epoch) * 1000, 2)
                status = getattr(resp, "status", 200)
                body_bytes = resp.read()
                safe_headers = extract_safe_response_headers(getattr(resp, "headers", None))

                parse_error = None
                data = None
                try:
                    data = json.loads(body_bytes.decode("utf-8"))
                except Exception as je:
                    parse_error = f"{type(je).__name__}: {je}"

                if status == 200 and parse_error is None:
                    self.http_200_count += 1
                else:
                    self.http_other_errors += 1
                self.total_polls += 1

                extra_meta = {
                    "started_epoch": started_epoch,
                    "finished_epoch": finished_epoch,
                    "response_time_ms": response_time_ms,
                    "response_headers": safe_headers,
                    "request_type": request_type,
                    "query_filter": parse_query_filter(url),
                }
                if parse_error is not None:
                    extra_meta["parse_error"] = parse_error

                meta = self._save_raw_response(
                    url=url,
                    status=status,
                    body_bytes=body_bytes,
                    started_iso=started_iso,
                    finished_iso=finished_iso,
                    extra_meta=extra_meta,
                    response_headers=safe_headers,
                    response_time_ms=response_time_ms,
                )
                return status, data, meta
        except urllib.error.HTTPError as e:
            finished_epoch = time.time()
            finished_iso = utc_iso_now()
            response_time_ms = round((finished_epoch - started_epoch) * 1000, 2)
            status = e.code
            safe_headers = extract_safe_response_headers(getattr(e, "headers", None))
            try:
                body_bytes = e.read()
            except Exception:
                body_bytes = b""

            self.total_polls += 1
            extra_meta = {
                "started_epoch": started_epoch,
                "finished_epoch": finished_epoch,
                "response_time_ms": response_time_ms,
                "response_headers": safe_headers,
                "request_type": request_type,
                "query_filter": parse_query_filter(url),
            }

            retry_after = e.headers.get("Retry-After") if e.headers else None
            parsed_ra = None
            if retry_after:
                try:
                    parsed_ra = float(retry_after)
                except ValueError:
                    pass

            if e.code == 429:
                cd = self.record_429_backoff(retry_after_s=parsed_ra)
                extra_meta["error"] = "HTTPError_429"
                extra_meta["cooldown_applied_s"] = cd
            else:
                self.http_other_errors += 1
                extra_meta["error"] = f"HTTPError_{e.code}"

            meta = self._save_raw_response(
                url=url,
                status=status,
                body_bytes=body_bytes,
                started_iso=started_iso,
                finished_iso=finished_iso,
                extra_meta=extra_meta,
                response_headers=safe_headers,
                response_time_ms=response_time_ms,
            )
            return status, None, meta
        except Exception as exc:
            finished_epoch = time.time()
            finished_iso = utc_iso_now()
            response_time_ms = round((finished_epoch - started_epoch) * 1000, 2)
            self.total_polls += 1
            self.http_other_errors += 1
            meta = self._save_raw_response(
                url=url,
                status=status,
                body_bytes=body_bytes,
                started_iso=started_iso,
                finished_iso=finished_iso,
                extra_meta={
                    "started_epoch": started_epoch,
                    "finished_epoch": finished_epoch,
                    "response_time_ms": response_time_ms,
                    "response_headers": {},
                    "request_type": request_type,
                    "query_filter": parse_query_filter(url),
                    "error": type(exc).__name__,
                    "error_detail": str(exc),
                },
                response_headers={},
                response_time_ms=response_time_ms,
            )
            return status, None, meta

    def poll_orders_api(self) -> Tuple[int, Optional[Dict[str, Any]], Dict[str, Any]]:
        """Performs a single discovery poll (rate paced <= 1.0 rps)."""
        return self.poll_api_url(self.orders_api_url, request_type="DISCOVERY")

    def poll_order_by_hash(self, order_hash: str) -> Tuple[int, Optional[Dict[str, Any]], Dict[str, Any]]:
        """Polls status transition of a known orderHash (rate paced <= 2.0 rps)."""
        ohash = clean_hex(order_hash)
        url = f"https://api.uniswap.org/v2/orders?orderHash={ohash}&chainId={self.chain_id}"
        return self.poll_api_url(url, request_type="KNOWN_HASH_POLL")

    def process_api_response(
        self,
        orders_payload: Dict[str, Any],
        poll_meta: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """Processes raw orders list, updates discovered orders, links raw body, and triggers hooks."""
        raw_orders = orders_payload.get("orders", []) if isinstance(orders_payload, dict) else []
        seen_epoch = float(poll_meta.get("finished_epoch", time.time()))
        events = []

        q_filter = poll_meta.get("query_filter") or parse_query_filter(poll_meta.get("url", ""))
        resp_headers = poll_meta.get("response_headers", {})
        resp_time_ms = poll_meta.get("response_time_ms")

        for ord_dict in raw_orders:
            parsed = parse_api_order_record(ord_dict, seen_epoch)
            if not parsed:
                continue

            ohash = parsed.order_hash
            is_new = ohash not in self.discovered_orders
            if is_new:
                self.discovered_orders[ohash] = parsed
                order_target = parsed
            else:
                existing = self.discovered_orders[ohash]
                existing.update_dynamic_fields(parsed)
                order_target = existing

            ev = {
                "event_type": "ORDER_OBSERVED" if is_new else "ORDER_UPDATED",
                "order_hash": ohash,
                "is_new": is_new,
                "seen_count": order_target.seen_count,
                "chain_id": order_target.chain_id,
                "order_status": order_target.order_status,
                "swapper": order_target.swapper,
                "nonce": order_target.nonce,
                "input_token": order_target.input_token,
                "input_amount": str(order_target.input_amount) if order_target.input_amount is not None else None,
                "output_count": len(order_target.output_legs),
                "output_legs": [l.to_dict() for l in order_target.output_legs],
                "exclusive_filler": order_target.cosigner_exclusive_filler,
                "decay_start_block": order_target.cosigner_decay_start_block,
                "tx_hash": order_target.tx_hash,
                "fill_block": order_target.fill_block,
                "fill_timestamp": order_target.fill_timestamp,
                "is_exclusive_fill": order_target.is_exclusive_fill(),
                "is_open_competition_eligible": order_target.is_open_competition_eligible(),
                "raw_response_path": poll_meta.get("raw_path"),
                "raw_http_status": poll_meta.get("status"),
                "raw_sha256": poll_meta.get("sha256"),
                "raw_content_length": poll_meta.get("content_length"),
                "response_headers": resp_headers,
                "response_time_ms": resp_time_ms,
                "query_filter": q_filter,
                "order_scope_type": "LATEST_OPEN_PAGE_ONLY",
                "observation_epoch": seen_epoch,
                "observation_iso": utc_iso_now(),
            }
            events.append(ev)

            # Optional typed Luna hook notification
            if self.luna_hook is not None:
                try:
                    if is_new:
                        self.luna_hook.on_order_observed(order_target, ev)
                    else:
                        self.luna_hook.on_order_updated(order_target, ev)
                except Exception:
                    pass

        return events

    def append_events(self, events: List[Dict[str, Any]]) -> None:
        """Appends events to JSONL in external data directory."""
        if not events:
            return
        self._ensure_dirs()
        events_file = self.data_dir / "events.jsonl"
        with open(events_file, "a", encoding="utf-8") as f:
            for ev in events:
                f.write(json.dumps(ev) + "\n")

    def pollable_known_hashes(self, limit: int = 10) -> List[str]:
        """Return only repeat-observed, nonterminal orders for status polling."""
        terminal = {"filled", "cancelled", "canceled", "expired", "rejected"}
        eligible = [ohash for ohash, order in self.discovered_orders.items()
                    if str(order.order_status or "").lower() not in terminal and order.seen_count > 1]
        return eligible[-max(0, limit):] if limit > 0 else []

    def save_checkpoint(self, extra_meta: Optional[Dict[str, Any]] = None) -> None:
        """Writes current collector checkpoint state externally including valid coverage accounting."""
        self._ensure_dirs()
        ckpt_file = self.data_dir / "checkpoint.json"
        cov = self.coverage_tracker.finalize()
        state = {
            "checkpoint_time_iso": utc_iso_now(),
            "checkpoint_epoch": time.time(),
            "total_polls": self.total_polls,
            "http_200_count": self.http_200_count,
            "http_429_count": self.http_429_count,
            "http_other_errors": self.http_other_errors,
            "unique_orders_discovered": len(self.discovered_orders),
            "status_counts": self.get_status_counts(),
            "query_filter": self.discovery_query_filter,
            "discovery_api_url": self.orders_api_url,
            "order_scope": self.get_order_scope(),
            "network_coverage_accounting": cov,
            "coverage_accounting": cov,
            "max_observation_gap_s": self.max_observation_gap_s,
            "dry_run": self.dry_run,
        }
        if extra_meta:
            state.update(extra_meta)
        with open(ckpt_file, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)

    def run_bounded(
        self,
        max_polls: Optional[int] = None,
        max_duration_s: Optional[float] = None,
        deadline_utc_iso: Optional[str] = None,
        poll_known_hashes: bool = True,
        max_known_polls_per_cycle: int = 10,
    ) -> Dict[str, Any]:
        """Runs a bounded collection cycle respecting UTC deadline, rate limits, and valid coverage."""
        start_mono = time.monotonic()
        start_epoch = time.time()
        start_iso = utc_iso_now()

        # Fail closed on invalid/naive/past deadline BEFORE network or collector loops
        deadline_epoch = parse_and_validate_utc_deadline(deadline_utc_iso, current_epoch=start_epoch)

        self.coverage_tracker = ValidCoverageAccounting(
            start_iso=start_iso,
            start_epoch=start_epoch,
            max_observation_gap_s=self.max_observation_gap_s,
            deadline_iso=deadline_utc_iso,
            deadline_epoch=deadline_epoch,
        )

        poll_count = 0

        while True:
            # 1. Stop conditions: max polls, duration, deadline
            if max_polls is not None and poll_count >= max_polls:
                break
            if max_duration_s is not None and (time.monotonic() - start_mono) >= max_duration_s:
                break
            if deadline_epoch is not None and time.time() >= deadline_epoch:
                break

            if self.dry_run:
                # In dry-run mode, simulate single pass without network
                break

            # 2. Check 429 throttling: stop all API calls until cooldown clears
            throttled, rem = self.is_throttled()
            if throttled:
                cd_start_epoch = time.time()
                cd_end_epoch = cd_start_epoch + rem
                self.coverage_tracker.record_cooldown_interval(cd_start_epoch, cd_end_epoch)
                while True:
                    now_mono = time.monotonic()
                    if now_mono >= self.cooldown_until_monotonic:
                        break
                    if deadline_epoch is not None and time.time() >= deadline_epoch:
                        break
                    if max_duration_s is not None and (now_mono - start_mono) >= max_duration_s:
                        break
                    time.sleep(min(1.0, max(0.01, self.cooldown_until_monotonic - now_mono)))
                continue

            # 3. Discovery request (<= 1.0 rps)
            t_disc_start = time.monotonic()
            status, payload, meta = self.poll_orders_api()
            t_disc_elapsed = time.monotonic() - t_disc_start
            poll_count += 1
            finish_epoch = float(meta.get("finished_epoch", time.time()))

            parse_err = meta.get("parse_error")
            self.coverage_tracker.record_poll_completion(
                status=status,
                finish_epoch=finish_epoch,
                request_type="DISCOVERY",
                error_detail=parse_err or meta.get("error"),
                duration_s=t_disc_elapsed,
            )

            if status == 200 and not parse_err:
                if payload:
                    orders_list = payload.get("orders", []) if isinstance(payload, dict) else []
                    self.latest_discovery_order_count = len(orders_list)
                    self.latest_discovery_meta = {
                        "url": self.orders_api_url,
                        "query_filter": parse_query_filter(self.orders_api_url),
                        "page_orders_count": len(orders_list),
                        "is_page_full": len(orders_list) >= 50,
                    }
                    events = self.process_api_response(payload, meta)
                    self.append_events(events)
                else:
                    self.latest_discovery_order_count = 0
            elif status == 429:
                rem = meta.get("cooldown_applied_s") or (self.cooldown_until_monotonic - time.monotonic())
                if rem > 0:
                    cd_start_epoch = time.time()
                    cd_end_epoch = cd_start_epoch + rem
                    self.coverage_tracker.record_cooldown_interval(cd_start_epoch, cd_end_epoch)
                    while True:
                        now_mono = time.monotonic()
                        if now_mono >= self.cooldown_until_monotonic:
                            break
                        if deadline_epoch is not None and time.time() >= deadline_epoch:
                            break
                        if max_duration_s is not None and (now_mono - start_mono) >= max_duration_s:
                            break
                        time.sleep(min(1.0, max(0.01, self.cooldown_until_monotonic - now_mono)))

            # 4. Known order hashes polling (<= 2.0 rps)
            if poll_known_hashes and self.discovered_orders:
                known_hashes = self.pollable_known_hashes(max_known_polls_per_cycle)
                for ohash in known_hashes:
                    if max_polls is not None and poll_count >= max_polls:
                        break
                    if max_duration_s is not None and (time.monotonic() - start_mono) >= max_duration_s:
                        break
                    if deadline_epoch is not None and time.time() >= deadline_epoch:
                        break
                    throttled, rem = self.is_throttled()
                    if throttled:
                        break

                    t_k_start = time.monotonic()
                    k_status, k_payload, k_meta = self.poll_order_by_hash(ohash)
                    t_k_elapsed = time.monotonic() - t_k_start
                    poll_count += 1
                    k_finish_epoch = float(k_meta.get("finished_epoch", time.time()))

                    k_parse_err = k_meta.get("parse_error")
                    self.coverage_tracker.record_poll_completion(
                        status=k_status,
                        finish_epoch=k_finish_epoch,
                        request_type="KNOWN_HASH_POLL",
                        error_detail=k_parse_err or k_meta.get("error"),
                        duration_s=t_k_elapsed,
                    )

                    if k_status == 200 and not k_parse_err:
                        if k_payload:
                            events = self.process_api_response(k_payload, k_meta)
                            self.append_events(events)
                    elif k_status == 429:
                        rem = k_meta.get("cooldown_applied_s") or (self.cooldown_until_monotonic - time.monotonic())
                        if rem > 0:
                            cd_start_epoch = time.time()
                            cd_end_epoch = cd_start_epoch + rem
                            self.coverage_tracker.record_cooldown_interval(cd_start_epoch, cd_end_epoch)
                            while True:
                                now_mono = time.monotonic()
                                if now_mono >= self.cooldown_until_monotonic:
                                    break
                                if deadline_epoch is not None and time.time() >= deadline_epoch:
                                    break
                                if max_duration_s is not None and (now_mono - start_mono) >= max_duration_s:
                                    break
                                time.sleep(min(1.0, max(0.01, self.cooldown_until_monotonic - now_mono)))
                        break

            self.save_checkpoint()

        final_cov = self.coverage_tracker.finalize()
        self.save_checkpoint()

        return {
            "completed": True,
            "polls_run": poll_count,
            "duration_s": time.monotonic() - start_mono,
            "unique_orders": len(self.discovered_orders),
            "max_observation_gap_s": self.max_observation_gap_s,
            "coverage_accounting": final_cov,
        }


def main() -> None:
    parser = argparse.ArgumentParser(description="G-008 UniswapX Open-Order Research Collector")
    parser.add_argument("--dry-run", action="store_true", help="Run without performing live network calls")
    parser.add_argument("--max-polls", type=int, default=None, help="Stop after N polls")
    parser.add_argument("--duration-seconds", type=float, default=None, help="Stop after N seconds")
    parser.add_argument("--deadline-utc", default=None, help="Requested UTC stop deadline ISO string")
    parser.add_argument("--max-gap-seconds", type=float, default=10.0, help="Maximum observation gap seconds")
    parser.add_argument("--data-dir", default=DEFAULT_DATA_DIR, help="External data directory")
    parser.add_argument("--raw-dir", default=None, help="External raw responses directory")
    parser.add_argument("--quote-fill-hook", action="store_true", help="Enable allowlisted read-only QuoterV2/Fill receipt checks")
    parser.add_argument("--alchemy-head-fallback", action="store_true", help="Explicitly allow designated Alchemy head-only fallback from its env-file reference")
    parser.add_argument("--hook-drain-timeout-seconds", type=float, default=5.0, help="Bounded quote/fill worker shutdown wait")
    args = parser.parse_args()

    collector = UniswapXResearchCollector(
        data_dir=args.data_dir,
        raw_dir=args.raw_dir,
        max_observation_gap_s=args.max_gap_seconds,
        dry_run=args.dry_run,
        enable_rpc_pool=args.quote_fill_hook,
        enable_quote_fill_hook=args.quote_fill_hook,
        allow_alchemy_fallback=args.alchemy_head_fallback,
    )
    result = collector.run_bounded(
        max_polls=args.max_polls,
        max_duration_s=args.duration_seconds,
        deadline_utc_iso=args.deadline_utc,
    )
    if collector.luna_hook is not None and hasattr(collector.luna_hook, "close"):
        result["quote_fill_worker_drained"] = collector.luna_hook.close(args.hook_drain_timeout_seconds)
        if hasattr(collector.luna_hook, "metrics"):
            result["quote_fill_worker_metrics"] = collector.luna_hook.metrics()
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
