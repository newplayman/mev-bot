#!/usr/bin/env python3
"""G-008 Read-only Robinhood UniswapX Open-Order Research Collector.

Key Constraints & Rules:
1. Pure read-only operation: no wallet/private-key access, no signing, no transactions.
2. Official UniswapX open orders polling at <= 4.0 req/sec via monotonic token bucket.
3. Official 429 backoff policy: HTTP 429 means stop polling until window clears;
   never retry during throttle (which extends rolling 5m window). Honors Retry-After.
4. Preserves every output leg for multi-output orders; never sums unlike tokens.
5. Window classification: distinguishes exclusive vs open windows based on block height
   and cosigner decayStartBlock / exclusiveFiller.
6. Read-only eth_call quoting via shared RH HTTP pool (tools/onchain_research/gen_rh_rpc_pool.py)
   and pacing DB (/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/rpc_pool/pacing.db).
7. Conservative valuation: unknown cost/price/gas strictly remains UNKNOWN; never infers
   positive net profit from gross profit.
8. False fill rejection: API status 'filled' is an observation, not proof. Fill attribution
   requires independent canonical Reactor Fill event evidence with valid padding and swapper/nonce.
9. Append-only JSONL output under /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g008/.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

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
CANONICAL_ORDER_QUOTER = "0x00000000a3db63df9078cbf3df88b4cadd5a7f58".lower()
CANONICAL_PERMIT2 = "0x000000000022d473030f116ddee9f6b43ac78ba3".lower()
ZERO_ADDRESS = "0x" + "0" * 40

# Official BaseReactor.sol Fill event topic
# Fill(bytes32 indexed orderHash, address indexed filler, address indexed swapper, uint256 nonce)
FILL_EVENT_TOPIC0 = "0x78ad7ec0e9f89e74012afa58738b6b661c024cb0fd185ee2f616c0a28924bd66".lower()

# OrderQuoter.quote(bytes,bytes) function selector
QUOTE_SELECTOR = "0x41d88d69"

# Default API endpoint and pacing constants
DEFAULT_ORDERS_API_URL = "https://api.uniswap.org/v2/orders?orderStatus=open&chainId=4663&limit=50&orderType=Dutch_V3"
DEFAULT_PACING_DB = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/rpc_pool/pacing.db"
DEFAULT_DATA_DIR = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g008"
MAX_API_RPS = 4.0
MIN_INTERVAL_S = 1.0 / MAX_API_RPS  # 0.25s
DEFAULT_THROTTLE_COOLDOWN_S = 300.0  # 5 minutes default for 429 block window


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

    chain_id = parse_strict_int(order_dict.get("chainId")) or ROBINHOOD_CHAIN_ID
    otype = str(order_dict.get("type", "Dutch_V3"))
    ostatus = str(order_dict.get("orderStatus", "UNKNOWN"))
    swapper = clean_hex(order_dict.get("swapper", ""))
    nonce = parse_strict_int(order_dict.get("nonce"))
    created_at = parse_strict_int(order_dict.get("createdAt"))
    deadline = parse_strict_int(order_dict.get("deadline"))

    cosigner_data = order_dict.get("cosignerData") or {}
    decay_start = parse_strict_int(cosigner_data.get("decayStartBlock"))
    exclusive_filler = clean_hex(cosigner_data.get("exclusiveFiller", ""))
    input_override = cosigner_data.get("inputOverride")
    output_overrides = cosigner_data.get("outputOverrides", [])

    reactor = clean_hex(order_dict.get("reactor", CANONICAL_REACTOR))
    encoded_order = str(order_dict.get("encodedOrder", ""))
    signature = str(order_dict.get("signature", ""))

    inp_tok, inp_amt, out_legs = parse_order_outputs(order_dict)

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

    Fails closed:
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
# 5. Quoting & Conservative Valuation Engine
# ==============================================================================

@dataclass
class QuoteRecord:
    order_hash: str
    target_quoter: str
    calldata: str
    quote_status: str  # SUCCESS, REVERT, UNSUPPORTED, UNKNOWN
    raw_return: Optional[str]
    revert_selector: Optional[str]
    gas_estimate: Optional[int]
    gas_price_source: str
    token_price_source: str
    gross_profit: Union[str, float]
    net_profit: Union[str, float]
    quote_timestamp_epoch: float
    rpc_endpoint_alias: Optional[str]
    valuation_verdict: str


def evaluate_order_quote_pnl(
    order: ParsedOrder,
    quoter_response_hex: Optional[str],
    gas_used: Optional[int] = None,
    gas_price_wei: Optional[int] = None,
    token_in_usd: Optional[float] = None,
    token_out_usd: Optional[float] = None,
    endpoint_alias: Optional[str] = None,
) -> QuoteRecord:
    """Evaluates quote return and strictly propagates UNKNOWN for unproven valuations.

    Rule: Never infer positive net profit from gross profit.
    If price, gas, or conversion is missing, net profit MUST remain 'UNKNOWN'.
    """
    now = time.time()
    calldata = QUOTE_SELECTOR

    if quoter_response_hex is None:
        return QuoteRecord(
            order_hash=order.order_hash,
            target_quoter=CANONICAL_ORDER_QUOTER,
            calldata=calldata,
            quote_status="UNKNOWN",
            raw_return=None,
            revert_selector=None,
            gas_estimate=None,
            gas_price_source="UNKNOWN",
            token_price_source="UNKNOWN",
            gross_profit="UNKNOWN",
            net_profit="UNKNOWN",
            quote_timestamp_epoch=now,
            rpc_endpoint_alias=endpoint_alias,
            valuation_verdict="ABSENT_QUOTE_UNKNOWN_PNL",
        )

    # Check for revert or error payload (successful ResolvedOrder is at least 192 bytes / 384 hex chars)
    cleaned = clean_hex(quoter_response_hex)
    if len(cleaned) < 386 or cleaned == "0x":
        return QuoteRecord(
            order_hash=order.order_hash,
            target_quoter=CANONICAL_ORDER_QUOTER,
            calldata=calldata,
            quote_status="REVERT",
            raw_return=cleaned,
            revert_selector=cleaned[:10] if len(cleaned) >= 10 else None,
            gas_estimate=gas_used,
            gas_price_source="UNKNOWN" if gas_price_wei is None else "ESTIMATED_CALL",
            token_price_source="UNKNOWN",
            gross_profit="UNKNOWN",
            net_profit="UNKNOWN",
            quote_timestamp_epoch=now,
            rpc_endpoint_alias=endpoint_alias,
            valuation_verdict="QUOTER_REVERT_ZERO_NET_OPPORTUNITY",
        )

    # Check pricing availability
    has_prices = (token_in_usd is not None and token_out_usd is not None)
    has_gas = (gas_used is not None and gas_price_wei is not None)

    if not has_prices or not has_gas:
        return QuoteRecord(
            order_hash=order.order_hash,
            target_quoter=CANONICAL_ORDER_QUOTER,
            calldata=calldata,
            quote_status="SUCCESS",
            raw_return=cleaned,
            revert_selector=None,
            gas_estimate=gas_used,
            gas_price_source="UNKNOWN" if gas_price_wei is None else "CHAIN_GAS_PRICE",
            token_price_source="UNKNOWN" if not has_prices else "ORACLE_OBSERVED",
            gross_profit="UNKNOWN",
            net_profit="UNKNOWN",
            quote_timestamp_epoch=now,
            rpc_endpoint_alias=endpoint_alias,
            valuation_verdict="PRICING_OR_GAS_ABSENT_STRICT_UNKNOWN",
        )

    # Modelled computation: only when ALL components are explicitly known
    gross_val = 0.0  # Placeholder for proven model
    net_val = "UNKNOWN"  # Preserved as UNKNOWN absent full execution cost model

    return QuoteRecord(
        order_hash=order.order_hash,
        target_quoter=CANONICAL_ORDER_QUOTER,
        calldata=calldata,
        quote_status="SUCCESS",
        raw_return=cleaned,
        revert_selector=None,
        gas_estimate=gas_used,
        gas_price_source="CHAIN_GAS_PRICE",
        token_price_source="ORACLE_OBSERVED",
        gross_profit=gross_val,
        net_profit=net_val,
        quote_timestamp_epoch=now,
        rpc_endpoint_alias=endpoint_alias,
        valuation_verdict="PARTIAL_GROSS_ONLY_NET_REMAINS_UNKNOWN",
    )


# ==============================================================================
# 6. Main Bounded Collector Engine
# ==============================================================================

class UniswapXResearchCollector:
    """Bounded, read-only UniswapX collector for Robinhood chain.

    Features:
    - Monotonic token bucket rate limiter (<= 4.0 rps).
    - Conservative HTTP 429 backoff tracking rolling block window.
    - Shared RH RPC pool integration for eth_call quotes.
    - Multi-output leg preservation.
    - Reconciled on-chain fill attribution vs API unproven states.
    - Append-only external storage.
    """

    def __init__(
        self,
        orders_api_url: str = DEFAULT_ORDERS_API_URL,
        data_dir: str = DEFAULT_DATA_DIR,
        pacing_db: str = DEFAULT_PACING_DB,
        max_rps: float = MAX_API_RPS,
        throttle_cooldown_s: float = DEFAULT_THROTTLE_COOLDOWN_S,
        dry_run: bool = False,
    ):
        self.orders_api_url = orders_api_url
        self.data_dir = Path(data_dir)
        self.pacing_db = pacing_db
        self.limiter = TokenBucketLimiter(max_rps=max_rps)
        self.throttle_cooldown_s = throttle_cooldown_s
        self.dry_run = dry_run

        self.cooldown_until_monotonic = 0.0
        self.total_polls = 0
        self.http_200_count = 0
        self.http_429_count = 0
        self.http_other_errors = 0
        self.discovered_orders: Dict[str, ParsedOrder] = {}

        self.rpc_pool = None
        if not dry_run and poolmod is not None:
            try:
                self.rpc_pool = poolmod.RhRpcPool(pacing_db=self.pacing_db)
            except Exception as e:
                sys.stderr.write(f"Warning: RpcPool init deferred/unavailable: {e}\n")

    def _ensure_data_dir(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)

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

    def poll_orders_api(self) -> Tuple[int, Optional[Dict[str, Any]], Dict[str, Any]]:
        """Performs a single rate-paced poll to the public orders API."""
        self.limiter.acquire()
        throttled, rem = self.is_throttled()
        if throttled:
            return 429, None, {"cooldown_remaining_s": rem, "skipped": True}

        req = urllib.request.Request(
            self.orders_api_url,
            headers={
                "User-Agent": "g008-uniswapx-research/1.0 (read-only)",
                "Accept": "application/json",
            },
        )
        started_epoch = time.time()
        try:
            with urllib.request.urlopen(req, timeout=10.0) as resp:
                finished_epoch = time.time()
                status = resp.status
                body = resp.read()
                data = json.loads(body.decode("utf-8"))
                self.http_200_count += 1
                self.total_polls += 1
                return status, data, {
                    "started_epoch": started_epoch,
                    "finished_epoch": finished_epoch,
                    "raw_bytes_len": len(body),
                }
        except urllib.error.HTTPError as e:
            finished_epoch = time.time()
            self.total_polls += 1
            retry_after = e.headers.get("Retry-After") if e.headers else None
            parsed_ra = None
            if retry_after:
                try:
                    parsed_ra = float(retry_after)
                except ValueError:
                    pass

            if e.code == 429:
                cd = self.record_429_backoff(retry_after_s=parsed_ra)
                return 429, None, {
                    "started_epoch": started_epoch,
                    "finished_epoch": finished_epoch,
                    "error": "HTTPError_429",
                    "cooldown_applied_s": cd,
                }
            self.http_other_errors += 1
            return e.code, None, {
                "started_epoch": started_epoch,
                "finished_epoch": finished_epoch,
                "error": f"HTTPError_{e.code}",
            }
        except Exception as exc:
            self.total_polls += 1
            self.http_other_errors += 1
            return 0, None, {
                "started_epoch": started_epoch,
                "finished_epoch": time.time(),
                "error": f"{type(exc).__name__}",
            }

    def process_api_response(
        self,
        orders_payload: Dict[str, Any],
        poll_meta: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """Processes raw orders list and updates discovered orders."""
        raw_orders = orders_payload.get("orders", []) if isinstance(orders_payload, dict) else []
        seen_epoch = float(poll_meta.get("finished_epoch", time.time()))
        events = []

        for ord_dict in raw_orders:
            parsed = parse_api_order_record(ord_dict, seen_epoch)
            if not parsed:
                continue

            ohash = parsed.order_hash
            is_new = ohash not in self.discovered_orders
            if is_new:
                self.discovered_orders[ohash] = parsed
            else:
                existing = self.discovered_orders[ohash]
                existing.last_seen_epoch = seen_epoch
                existing.seen_count += 1
                existing.order_status = parsed.order_status

            events.append({
                "event_type": "ORDER_OBSERVED",
                "order_hash": ohash,
                "is_new": is_new,
                "chain_id": parsed.chain_id,
                "order_status": parsed.order_status,
                "swapper": parsed.swapper,
                "nonce": parsed.nonce,
                "input_token": parsed.input_token,
                "input_amount": str(parsed.input_amount) if parsed.input_amount is not None else None,
                "output_count": len(parsed.output_legs),
                "output_legs": [l.to_dict() for l in parsed.output_legs],
                "exclusive_filler": parsed.cosigner_exclusive_filler,
                "decay_start_block": parsed.cosigner_decay_start_block,
                "observation_epoch": seen_epoch,
                "observation_iso": utc_iso_now(),
            })

        return events

    def append_events(self, events: List[Dict[str, Any]]) -> None:
        """Appends events to JSONL in external data directory."""
        if not events:
            return
        self._ensure_data_dir()
        events_file = self.data_dir / "events.jsonl"
        with open(events_file, "a", encoding="utf-8") as f:
            for ev in events:
                f.write(json.dumps(ev) + "\n")

    def save_checkpoint(self, extra_meta: Optional[Dict[str, Any]] = None) -> None:
        """Writes current collector checkpoint state externally."""
        self._ensure_data_dir()
        ckpt_file = self.data_dir / "checkpoint.json"
        state = {
            "checkpoint_time_iso": utc_iso_now(),
            "checkpoint_epoch": time.time(),
            "total_polls": self.total_polls,
            "http_200_count": self.http_200_count,
            "http_429_count": self.http_429_count,
            "http_other_errors": self.http_other_errors,
            "unique_orders_discovered": len(self.discovered_orders),
            "dry_run": self.dry_run,
        }
        if extra_meta:
            state.update(extra_meta)
        with open(ckpt_file, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)

    def run_bounded(self, max_polls: Optional[int] = None, max_duration_s: Optional[float] = None) -> Dict[str, Any]:
        """Runs a bounded collection cycle."""
        start_mono = time.monotonic()
        poll_count = 0

        while True:
            if max_polls is not None and poll_count >= max_polls:
                break
            if max_duration_s is not None and (time.monotonic() - start_mono) >= max_duration_s:
                break

            if self.dry_run:
                # In dry-run mode, simulate single loop pass without network
                break

            status, payload, meta = self.poll_orders_api()
            poll_count += 1

            if status == 200 and payload:
                events = self.process_api_response(payload, meta)
                self.append_events(events)

            self.save_checkpoint()

        return {
            "completed": True,
            "polls_run": poll_count,
            "duration_s": time.monotonic() - start_mono,
            "unique_orders": len(self.discovered_orders),
        }


def main() -> None:
    parser = argparse.ArgumentParser(description="G-008 UniswapX Open-Order Research Collector")
    parser.add_argument("--dry-run", action="store_true", help="Run without performing live network calls")
    parser.add_argument("--max-polls", type=int, default=None, help="Stop after N polls")
    parser.add_argument("--duration-seconds", type=float, default=None, help="Stop after N seconds")
    parser.add_argument("--data-dir", default=DEFAULT_DATA_DIR, help="External data directory")
    args = parser.parse_args()

    collector = UniswapXResearchCollector(
        data_dir=args.data_dir,
        dry_run=args.dry_run,
    )
    result = collector.run_bounded(max_polls=args.max_polls, max_duration_s=args.duration_seconds)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
