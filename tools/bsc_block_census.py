#!/usr/bin/env python3
"""
BSC Block-Level Arbitrage Census Offline Tool.
Pulls full blocks and receipts from public BSC RPC or replays from local raw dumps,
identifies atomic arbitrage transactions, computes bot bidding intensity, block positions,
trigger relationships, concentration, builder/validator distribution, and pricing subsets.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import gzip
import json
import math
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

# Import unified event catalog from repo
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.bsc_event_topics import (
    EVENT_TABLE,
    decode_uint,
    parse_v2_sync_log,
)

# Standard tokens (all lowercase)
ADDR_WBNB = "0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c"
ADDR_USDT = "0x55d398326f99059ff775485246999027b3197955"  # 18 decimals on BSC
ADDR_USDC = "0x8ac76a51cc950d9822d68b83fe1ad97b32cd580d"  # 18 decimals
ADDR_BUSD = "0xe9e7cea3dedca5984780bafc599bd69add087d56"  # 18 decimals
ADDR_FDUSD = "0xc5f0f7b66764f6ec8c8dff7ba683102295e16409" # 18 decimals
ADDR_USD1 = "0x8d0d000ee44948fc98c9b98a4fa4921476f08b0d"  # 18 decimals
ADDR_BTCB = "0x7130d2a12b9bcbfae4f2634d864a1ee1ce3ead9c"  # 18 decimals
ADDR_ETH = "0x2170ed0880ac9a755fd29b2688956bd959f933f8"   # 18 decimals
PANCAKE_V2_WBNB_USDT = "0x16b9a82891338f9ba80e2d6970fdda79d1eb0dae"

DEFAULT_USD_STABLES = [
    ADDR_USDT,
    ADDR_USDC,
    ADDR_BUSD,
    ADDR_FDUSD,
    ADDR_USD1,
]

# Standard topics
TOPIC_TRANSFER = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
TOPIC_DEPOSIT = "0xe1fffcc4923d04b559f4d29a8bfc6cda04eb5b0d3c460751c2402c5c5cc9109c"
TOPIC_WITHDRAWAL = "0x7fcf532c15f0a6db0bd6d0e038bea71d30d808c7d98cb3bf7268a95bf5081b65"

# System contract range: 0x0000000000000000000000000000000000001000 to 0x000000000000000000000000000000000000200f
SYSTEM_ADDR_MIN = 0x1000
SYSTEM_ADDR_MAX = 0x200F

# Build set of Swap topic0s dynamically from bsc_event_topics
SWAP_TOPIC_SET = {e.topic0.lower() for e in EVENT_TABLE if "swap" in e.name.lower()}


def _clean_address(val: Any) -> Optional[str]:
    if not val or not isinstance(val, str):
        return None
    val = val.strip().lower()
    if val.startswith("0x") and len(val) == 42:
        return val
    if len(val) == 40:
        return "0x" + val
    if len(val) >= 40:
        return ("0x" + val[-40:]).lower()
    return None


def _to_int(val: Any, default: int = 0) -> int:
    if val is None:
        return default
    if isinstance(val, int):
        return val
    if isinstance(val, str):
        val = val.strip()
        if not val:
            return default
        if val.startswith("0x") or val.startswith("0X"):
            return int(val, 16)
        try:
            return int(val)
        except ValueError:
            return default
    return default


def is_system_transaction(tx: Dict[str, Any]) -> bool:
    """
    Identifies system transactions:
    gasPrice == 0 or to in 0x0000000000000000000000000000000000001000..0x000000000000000000000000000000000000200f
    """
    gas_price = _to_int(tx.get("gasPrice", 0))
    if gas_price == 0:
        return True
    to_addr = _clean_address(tx.get("to"))
    if to_addr:
        try:
            int_val = int(to_addr, 16)
            if SYSTEM_ADDR_MIN <= int_val <= SYSTEM_ADDR_MAX:
                return True
        except ValueError:
            pass
    return False


def calculate_quantiles(data: List[float]) -> Dict[str, Optional[Any]]:
    """
    Computes p10, p50, p90, max, sum without external dependencies.
    Returns DEGENERATE indicator if list is empty.
    """
    if not data:
        return {
            "p10": None,
            "p50": None,
            "p90": None,
            "max": None,
            "sum": 0.0,
            "count": 0,
            "status": "DEGENERATE",
        }

    sorted_data = sorted(data)
    n = len(sorted_data)

    def _percentile(p: float) -> float:
        if n == 1:
            return sorted_data[0]
        k = (n - 1) * p
        f = math.floor(k)
        c = math.ceil(k)
        if f == c:
            return sorted_data[int(k)]
        d0 = sorted_data[int(f)] * (c - k)
        d1 = sorted_data[int(c)] * (k - f)
        return d0 + d1

    return {
        "p10": round(_percentile(0.10), 6),
        "p50": round(_percentile(0.50), 6),
        "p90": round(_percentile(0.90), 6),
        "max": round(sorted_data[-1], 6),
        "sum": round(sum(sorted_data), 6),
        "count": n,
        "status": "OK",
    }


def decode_abi_string(data_hex: str) -> Optional[str]:
    """Decodes standard ERC20 symbol() string response (dynamic string or bytes32 fallback)."""
    if not data_hex or not isinstance(data_hex, str):
        return None
    raw = data_hex[2:] if data_hex.startswith("0x") or data_hex.startswith("0X") else data_hex
    if len(raw) < 64:
        return None
    try:
        if len(raw) >= 128:
            offset = int(raw[:64], 16)
            if offset == 32:
                length = int(raw[64:128], 16)
                if 0 <= length <= 64:
                    hex_str = raw[128 : 128 + length * 2]
                    return bytes.fromhex(hex_str).decode("utf-8", errors="replace").strip()
        # Fallback to bytes32 or ascii
        b = bytes.fromhex(raw[:64])
        return b.decode("utf-8", errors="replace").strip("\x00").strip()
    except Exception:
        return None


def decode_abi_uint(data_hex: str) -> Optional[int]:
    """Decodes standard uint8/uint256 response."""
    if not data_hex or not isinstance(data_hex, str):
        return None
    raw = data_hex[2:] if data_hex.startswith("0x") or data_hex.startswith("0X") else data_hex
    if not raw:
        return None
    try:
        return int(raw[:64], 16)
    except Exception:
        return None


class RpcRateLimiter:
    """Thread-safe rate limiter ensuring <= max_rps."""
    def __init__(self, max_rps: float):
        self.interval = 1.0 / max_rps if max_rps > 0 else 0.0
        self.lock = threading.Lock()
        self.last_call_time = 0.0

    def wait(self):
        if self.interval <= 0:
            return
        with self.lock:
            now = time.time()
            elapsed = now - self.last_call_time
            if elapsed < self.interval:
                time.sleep(self.interval - elapsed)
            self.last_call_time = time.time()


class BscRpcError(Exception):
    pass


class BscRpcClient:
    """
    Single-call JSON-RPC client adhering to:
    - No batch requests (avoid 403)
    - Concurrency + Rate Limiting
    - Global max requests quota
    - Exponential backoff on 403, 429, timeout
    - Consecutive failure rate tracking (>20% abort)
    """
    def __init__(
        self,
        rpc_url: str,
        max_requests: int = 5000,
        max_rps: float = 6.0,
        max_retries: int = 4,
        timeout: float = 12.0,
    ):
        self.rpc_url = rpc_url
        self.max_requests = max_requests
        self.max_retries = max_retries
        self.timeout = timeout
        self.limiter = RpcRateLimiter(max_rps)

        self._req_id = 0
        self.lock = threading.Lock()
        self.total_requests = 0
        self.failed_requests = 0
        self.truncated = False
        self.aborted = False

        self._recent_results: List[int] = []  # 1 for success, 0 for failure

    def _check_abort_or_quota(self) -> None:
        with self.lock:
            if self.total_requests >= self.max_requests:
                self.truncated = True
                raise BscRpcError(f"Global request limit reached: {self.max_requests}")
            if self.aborted:
                raise BscRpcError("Client aborted due to high consecutive failure rate (>20%)")

    def _record_result(self, success: bool):
        with self.lock:
            self._recent_results.append(1 if success else 0)
            if len(self._recent_results) > 30:
                self._recent_results.pop(0)

            if len(self._recent_results) >= 10:
                failure_rate = (
                    self._recent_results.count(0) / len(self._recent_results)
                )
                if failure_rate > 0.20:
                    self.aborted = True

    def call(self, method: str, params: list) -> Any:
        self._check_abort_or_quota()

        with self.lock:
            self._req_id += 1
            cur_id = self._req_id
            self.total_requests += 1

        payload = json.dumps({
            "jsonrpc": "2.0",
            "id": cur_id,
            "method": method,
            "params": params,
        }).encode("utf-8")

        for attempt in range(self.max_retries + 1):
            self.limiter.wait()
            req = urllib.request.Request(
                self.rpc_url,
                data=payload,
                headers={
                    "Content-Type": "application/json",
                    "User-Agent": "bsc-block-census/1.0",
                },
            )

            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    raw_body = resp.read()
                    data = json.loads(raw_body.decode("utf-8"))
                    if "error" in data:
                        raise BscRpcError(f"RPC error from server: {data['error']}")
                    self._record_result(True)
                    return data.get("result")
            except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, BscRpcError, Exception) as e:
                is_last_attempt = (attempt == self.max_retries)
                if is_last_attempt:
                    with self.lock:
                        self.failed_requests += 1
                    self._record_result(False)
                    raise BscRpcError(f"Request {method} failed after {self.max_retries} retries: {e}")

                sleep_time = min(8.0, 1.0 * (2 ** attempt))
                time.sleep(sleep_time)


def fetch_token_meta_online(
    rpc_client: BscRpcClient, token_addresses: List[str]
) -> Dict[str, Dict[str, Any]]:
    """
    Queries symbol() (0x95d89b41) and decimals() (0x313ce567) for each token address via eth_call.
    Verifies that symbol contains 'USD'.
    """
    token_meta: Dict[str, Dict[str, Any]] = {}
    for addr in token_addresses:
        clean_addr = _clean_address(addr)
        if not clean_addr:
            continue
        symbol_val = None
        decimals_val = None
        error_msg = None
        valid_usd = False

        # eth_call symbol()
        try:
            res_sym = rpc_client.call(
                "eth_call",
                [{"to": clean_addr, "data": "0x95d89b41"}, "latest"],
            )
            symbol_val = decode_abi_string(res_sym)
        except Exception as e:
            error_msg = f"symbol call failed: {e}"

        # eth_call decimals()
        if not error_msg:
            try:
                res_dec = rpc_client.call(
                    "eth_call",
                    [{"to": clean_addr, "data": "0x313ce567"}, "latest"],
                )
                decimals_val = decode_abi_uint(res_dec)
            except Exception as e:
                error_msg = f"decimals call failed: {e}"

        if symbol_val and decimals_val is not None:
            if "USD" in symbol_val.upper() and 0 <= decimals_val <= 36:
                valid_usd = True
            else:
                error_msg = f"Symbol '{symbol_val}' does not contain 'USD' or invalid decimals ({decimals_val})"
        elif not error_msg:
            error_msg = "Failed to decode symbol or decimals"

        token_meta[clean_addr] = {
            "symbol": symbol_val,
            "decimals": decimals_val,
            "valid_usd": valid_usd,
            "error": error_msg,
        }
    return token_meta


def load_token_meta_offline(
    offline_from: Optional[Path],
    out_dir: Path,
    stable_addresses: List[str],
) -> Tuple[Dict[str, Dict[str, Any]], bool]:
    """
    Loads token_meta.json from offline_from or out_dir.
    If not found, falls back to USDT/USDC 18 decimals and returns is_fallback=True.
    """
    candidate_paths = []
    if offline_from:
        candidate_paths.append(offline_from / "token_meta.json")
        candidate_paths.append(offline_from.parent / "token_meta.json")
    candidate_paths.append(out_dir / "token_meta.json")

    for p in candidate_paths:
        if p.exists():
            try:
                with open(p, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    return data, False
            except Exception:
                pass

    # Fallback mode (USDT and USDC only with 18 decimals)
    fallback_meta: Dict[str, Dict[str, Any]] = {}
    for addr in stable_addresses:
        clean = _clean_address(addr)
        if not clean:
            continue
        if clean == ADDR_USDT:
            fallback_meta[clean] = {"symbol": "USDT", "decimals": 18, "valid_usd": True, "error": None}
        elif clean == ADDR_USDC:
            fallback_meta[clean] = {"symbol": "USDC", "decimals": 18, "valid_usd": True, "error": None}
        else:
            fallback_meta[clean] = {
                "symbol": None,
                "decimals": None,
                "valid_usd": False,
                "error": "token_meta.json not found in offline directory; fallback only prices USDT/USDC (18 dec)",
            }
    return fallback_meta, True


@dataclass
class ArbTransactionRecord:
    block_number: int
    tx_hash: str
    tx_index: int
    block_tx_count: int
    relative_position: float
    tx_from: str
    tx_to: str
    gas_used: int
    effective_gas_price: int
    block_non_system_gas_price_median: Optional[float]
    gas_cost_bnb: float
    gas_cost_usd: Optional[float]
    gross_profit_usd: float
    net_profit_usd: Optional[float]
    bribe_ratio: Optional[float]
    pools: List[str]
    trigger_type: str  # BACKRUN_ADJACENT, BACKRUN_NON_ADJACENT, CROSS_BLOCK, LOOKBACK_TRUNCATED, NOT_FOUND
    trigger_tx_hash: Optional[str]
    trigger_gap: Optional[int]
    prev_trigger_block_gap: Optional[int]
    prev_trigger_time_gap_ms: Optional[int]
    unpriced_tokens_count: int
    unpriced_tokens: List[str]
    has_wbnb_withdrawal: bool
    arb_entity: str
    arb_subclass: str  # PRICED_ARB, UNPRICED_ARB


@dataclass
class BlockCensusAnalysis:
    block_number: int
    block_timestamp: int
    miner: str
    tx_count: int
    non_system_gas_price_median: Optional[float]
    last_three_txs: List[Dict[str, Any]]
    last_non_system_tx: Optional[Dict[str, Any]]
    arbs: List[ArbTransactionRecord]
    failed_tx_count_by_arb_entities: int
    failed_tx_burned_gas_usd: float
    exclusion_counts: Dict[str, int] = field(default_factory=dict)


def inspect_transaction_arbitrage(
    tx: Dict[str, Any],
    receipt: Dict[str, Any],
    block_tx_count: int,
    block_gas_price_median: Optional[float],
    bnb_usd_price: Optional[float],
    priced_tokens: Dict[str, float],
    token_meta: Dict[str, Dict[str, Any]],
) -> Tuple[Optional[ArbTransactionRecord], Optional[str]]:
    """
    Inspects transaction logs to identify atomic arbitrage:
    a. status == 1, swap logs >= 2 from >= 2 distinct pools.
    b. tx.value == 0, else EXCLUDED_VALUE_BEARING.
    c. entity (tx.to then tx.from): net delta >= 0 for all tokens, > 0 for >= 1 token,
       and has closed-loop token (inflow, outflow, net delta > 0).
       If not satisfied, EXCLUDED_NOT_CLOSED_LOOP.
    d. if entity != tx.from, tx.from must have no negative token deltas, else EXCLUDED_USER_OUTFLOW.
       If tx.to fails with negative delta, continue to try tx.from.
    """
    status = _to_int(receipt.get("status", 0))
    if status != 1:
        return None, None

    logs = receipt.get("logs", [])
    if not logs:
        return None, None

    # Step 1: Detect swap logs and distinct pools (Condition 1a)
    swap_pools: Set[str] = set()
    swap_count = 0
    for log in logs:
        topics = log.get("topics", [])
        if not topics:
            continue
        t0 = str(topics[0]).lower()
        if t0 in SWAP_TOPIC_SET:
            swap_count += 1
            pool_addr = _clean_address(log.get("address"))
            if pool_addr:
                swap_pools.add(pool_addr)

    if swap_count < 2 or len(swap_pools) < 2:
        return None, None

    # Step 2: tx.value == 0 check (Condition 1b)
    tx_val = _to_int(tx.get("value", 0))
    if tx_val > 0:
        return None, "EXCLUDED_VALUE_BEARING"

    tx_to = _clean_address(tx.get("to"))
    tx_from = _clean_address(tx.get("from"))
    candidates: List[str] = []
    if tx_to:
        candidates.append(tx_to)
    if tx_from and tx_from not in candidates:
        candidates.append(tx_from)

    if not candidates:
        return None, "EXCLUDED_NOT_CLOSED_LOOP"

    # Step 3: Track token flows and net deltas per entity
    entity_deltas: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    entity_inflows: Dict[str, Set[str]] = defaultdict(set)
    entity_outflows: Dict[str, Set[str]] = defaultdict(set)
    entity_withdrawal: Dict[str, bool] = defaultdict(bool)

    for log in logs:
        topics = log.get("topics", [])
        if not topics:
            continue
        t0 = str(topics[0]).lower()
        token_addr = _clean_address(log.get("address"))
        data_hex = log.get("data", "")
        if isinstance(data_hex, str) and (data_hex.startswith("0x") or data_hex.startswith("0X")):
            data_hex = data_hex[2:]

        if t0 == TOPIC_TRANSFER and len(topics) >= 3 and token_addr:
            from_a = _clean_address(topics[1])
            to_a = _clean_address(topics[2])
            val = decode_uint(data_hex[:64]) if len(data_hex) >= 64 else decode_uint(data_hex)
            if from_a:
                entity_deltas[from_a][token_addr] -= val
                if val > 0:
                    entity_outflows[from_a].add(token_addr)
            if to_a:
                entity_deltas[to_a][token_addr] += val
                if val > 0:
                    entity_inflows[to_a].add(token_addr)
        elif t0 == TOPIC_DEPOSIT and len(topics) >= 2 and token_addr == ADDR_WBNB:
            dst = _clean_address(topics[1])
            wad = decode_uint(data_hex[:64]) if len(data_hex) >= 64 else decode_uint(data_hex)
            if dst:
                entity_deltas[dst][ADDR_WBNB] += wad
                if wad > 0:
                    entity_inflows[dst].add(ADDR_WBNB)
        elif t0 == TOPIC_WITHDRAWAL and len(topics) >= 2 and token_addr == ADDR_WBNB:
            src = _clean_address(topics[1])
            wad = decode_uint(data_hex[:64]) if len(data_hex) >= 64 else decode_uint(data_hex)
            if src:
                entity_deltas[src][ADDR_WBNB] -= wad
                if wad > 0:
                    entity_outflows[src].add(ADDR_WBNB)
                    entity_withdrawal[src] = True

    # Pre-check tx_from outflow
    from_deltas = entity_deltas.get(tx_from, {}) if tx_from else {}
    has_from_outflow = any(v < 0 for v in from_deltas.values())

    selected_candidate: Optional[str] = None
    selected_deltas: Optional[Dict[str, int]] = None
    has_wbnb_withdrawal = False
    user_outflow_excluded = False

    for cand in candidates:
        deltas = entity_deltas.get(cand, {})
        if not deltas:
            continue

        cand_has_negative = any(v < 0 for v in deltas.values())
        cand_has_positive = any(v > 0 for v in deltas.values())

        if cand_has_negative or not cand_has_positive:
            # Cand has negative delta or no gain, continue to try next candidate (e.g. tx.from)
            continue

        # Check closed-loop condition: must have token with inflow, outflow, and net delta > 0
        in_tokens = entity_inflows.get(cand, set())
        out_tokens = entity_outflows.get(cand, set())
        closed_loop_tokens = [
            t for t, amt in deltas.items()
            if amt > 0 and (t in in_tokens) and (t in out_tokens)
        ]
        if not closed_loop_tokens:
            # Not closed loop, continue to try next candidate
            continue

        # Condition 1d: If cand is not tx.from, tx.from must have NO token outflow (< 0)
        if cand != tx_from:
            if has_from_outflow:
                user_outflow_excluded = True
                # tx.from also has outflow, so tx.from cannot be arb entity either
                break

        # Selected valid arb entity!
        selected_candidate = cand
        selected_deltas = deltas
        has_wbnb_withdrawal = entity_withdrawal.get(cand, False)
        break

    if not selected_candidate or not selected_deltas:
        if user_outflow_excluded:
            return None, "EXCLUDED_USER_OUTFLOW"
        if tx_to != tx_from and has_from_outflow:
            return None, "EXCLUDED_USER_OUTFLOW"
        return None, "EXCLUDED_NOT_CLOSED_LOOP"

    # Step 4: Compute Gross Profit & Unpriced Tokens (Requirement 2 & 3)
    gross_profit_usd = 0.0
    unpriced_tokens: List[str] = []

    for token, amt in selected_deltas.items():
        if amt <= 0:
            continue
        if token == ADDR_WBNB:
            if bnb_usd_price is not None:
                gross_profit_usd += (amt / 1e18) * bnb_usd_price
            else:
                unpriced_tokens.append(token)
        elif token in token_meta and token_meta[token].get("valid_usd"):
            dec = token_meta[token].get("decimals", 18)
            gross_profit_usd += (amt / (10 ** dec)) * 1.0
        elif token in priced_tokens:
            gross_profit_usd += (amt / 1e18) * priced_tokens[token]
        else:
            unpriced_tokens.append(token)

    unpriced_tokens_count = len(unpriced_tokens)
    arb_subclass = (
        "PRICED_ARB"
        if (gross_profit_usd > 0 and unpriced_tokens_count == 0)
        else "UNPRICED_ARB"
    )

    # Step 5: Compute Gas Costs & Bribe Ratio
    gas_used = _to_int(receipt.get("gasUsed", 0))
    eff_gas_price = _to_int(receipt.get("effectiveGasPrice"))
    if eff_gas_price == 0:
        eff_gas_price = _to_int(tx.get("gasPrice", 0))

    gas_cost_bnb = (gas_used * eff_gas_price) / 1e18
    gas_cost_usd = (gas_cost_bnb * bnb_usd_price) if bnb_usd_price is not None else None

    if arb_subclass == "PRICED_ARB" and gas_cost_usd is not None:
        net_profit_usd = round(gross_profit_usd - gas_cost_usd, 6)
        bribe_ratio = (
            round(gas_cost_usd / gross_profit_usd, 6)
            if gross_profit_usd > 0
            else None
        )
    else:
        net_profit_usd = None
        bribe_ratio = None

    tx_idx = _to_int(receipt.get("transactionIndex", tx.get("transactionIndex", 0)))
    rel_pos = round(tx_idx / block_tx_count, 6) if block_tx_count > 0 else 0.0

    return (
        ArbTransactionRecord(
            block_number=_to_int(receipt.get("blockNumber", tx.get("blockNumber", 0))),
            tx_hash=str(receipt.get("transactionHash", tx.get("hash", ""))).lower(),
            tx_index=tx_idx,
            block_tx_count=block_tx_count,
            relative_position=rel_pos,
            tx_from=tx_from or "",
            tx_to=tx_to or "",
            gas_used=gas_used,
            effective_gas_price=eff_gas_price,
            block_non_system_gas_price_median=block_gas_price_median,
            gas_cost_bnb=round(gas_cost_bnb, 8),
            gas_cost_usd=round(gas_cost_usd, 6) if gas_cost_usd is not None else None,
            gross_profit_usd=round(gross_profit_usd, 6),
            net_profit_usd=net_profit_usd,
            bribe_ratio=bribe_ratio,
            pools=sorted(list(swap_pools)),
            trigger_type="NO_TRIGGER_IN_BLOCK",
            trigger_tx_hash=None,
            trigger_gap=None,
            prev_trigger_block_gap=None,
            prev_trigger_time_gap_ms=None,
            unpriced_tokens_count=unpriced_tokens_count,
            unpriced_tokens=unpriced_tokens,
            has_wbnb_withdrawal=has_wbnb_withdrawal,
            arb_entity=selected_candidate,
            arb_subclass=arb_subclass,
        ),
        None,
    )


def resolve_triggers_for_window(
    window_blocks_data: List[Dict[str, Any]],
    window_analyses: List[BlockCensusAnalysis],
    lookback_blocks: int = 40,
) -> None:
    """
    Resolves trigger relationships for all ARBs across the entire window:
    1. Check same block for closest preceding non-ARB transaction touching same pool(s).
       If found: gap=1 -> BACKRUN_ADJACENT; gap>1 -> BACKRUN_NON_ADJACENT.
    2. If not found in same block: look back up to lookback_blocks preceding blocks in window.
       If found: CROSS_BLOCK, record prev_trigger_block_gap and prev_trigger_time_gap_ms.
       If not found:
         - If fewer than lookback_blocks preceded in window: LOOKBACK_TRUNCATED
         - If >= lookback_blocks preceded: NOT_FOUND
    """
    # Precompute touched pools for all non-ARB transactions in all blocks
    # block_non_arb_pools[b_idx] = List of (tx_idx, tx_hash, set_of_pools)
    block_non_arb_pools: List[List[Tuple[int, str, Set[str]]]] = []

    for b_idx, item in enumerate(window_blocks_data):
        txs = item["block"].get("transactions", [])
        receipts = item.get("receipts", [])
        rc_by_idx: Dict[int, Dict[str, Any]] = {}
        for r in receipts:
            idx = _to_int(r.get("transactionIndex"))
            rc_by_idx[idx] = r

        arb_indices = {a.tx_index for a in window_analyses[b_idx].arbs}
        non_arbs: List[Tuple[int, str, Set[str]]] = []

        for idx, tx in enumerate(txs):
            if idx in arb_indices:
                continue
            rc = rc_by_idx.get(idx, {})
            pools: Set[str] = set()
            for log in rc.get("logs", []):
                addr = _clean_address(log.get("address"))
                if addr:
                    pools.add(addr)
            tx_h = str(tx.get("hash", "")).lower()
            non_arbs.append((idx, tx_h, pools))

        block_non_arb_pools.append(non_arbs)

    # Resolve triggers for each block's ARBs
    for b_idx, b_analysis in enumerate(window_analyses):
        cur_bn = b_analysis.block_number
        cur_ts = b_analysis.block_timestamp
        same_block_non_arbs = block_non_arb_pools[b_idx]

        for arb in b_analysis.arbs:
            arb_pools = set(arb.pools)
            found_same_block = False

            # 1. Search backwards in same block
            for idx, tx_h, pools in reversed(same_block_non_arbs):
                if idx < arb.tx_index and arb_pools.intersection(pools):
                    gap = arb.tx_index - idx
                    arb.trigger_gap = gap
                    arb.trigger_tx_hash = tx_h
                    arb.trigger_type = (
                        "BACKRUN_ADJACENT" if gap == 1 else "BACKRUN_NON_ADJACENT"
                    )
                    arb.prev_trigger_block_gap = 0
                    arb.prev_trigger_time_gap_ms = 0
                    found_same_block = True
                    break

            if found_same_block:
                continue

            # 2. Cross-block lookback
            found_cross_block = False
            earliest_idx = max(0, b_idx - lookback_blocks)
            for prev_b_idx in range(b_idx - 1, earliest_idx - 1, -1):
                prev_non_arbs = block_non_arb_pools[prev_b_idx]
                for idx, tx_h, pools in reversed(prev_non_arbs):
                    if arb_pools.intersection(pools):
                        prev_b = window_analyses[prev_b_idx]
                        gap_blocks = cur_bn - prev_b.block_number
                        gap_ms = (cur_ts - prev_b.block_timestamp) * 1000
                        arb.trigger_type = "CROSS_BLOCK"
                        arb.trigger_tx_hash = tx_h
                        arb.trigger_gap = None
                        arb.prev_trigger_block_gap = gap_blocks
                        arb.prev_trigger_time_gap_ms = gap_ms
                        found_cross_block = True
                        break
                if found_cross_block:
                    break

            if not found_cross_block:
                arb.trigger_tx_hash = None
                arb.trigger_gap = None
                arb.prev_trigger_block_gap = None
                arb.prev_trigger_time_gap_ms = None
                if b_idx < lookback_blocks:
                    arb.trigger_type = "LOOKBACK_TRUNCATED"
                else:
                    arb.trigger_type = "NOT_FOUND"


def extract_pancake_v2_price_from_logs(
    raw_blocks: List[Dict[str, Any]],
) -> Tuple[Optional[float], str]:
    """
    Derives WBNB/USDT median price from PancakeV2 pair Sync/Swap events.
    Returns (price, source_name).
    """
    prices: List[float] = []
    for item in raw_blocks:
        receipts = item.get("receipts", [])
        for rc in receipts:
            for log in rc.get("logs", []):
                pool = _clean_address(log.get("address"))
                if pool != PANCAKE_V2_WBNB_USDT:
                    continue
                topics = log.get("topics", [])
                if not topics:
                    continue
                try:
                    sync_data = parse_v2_sync_log(log)
                    r0 = sync_data.get("reserve0", 0)  # USDT
                    r1 = sync_data.get("reserve1", 0)  # WBNB
                    if r0 > 0 and r1 > 0:
                        prices.append(r0 / r1)
                except Exception:
                    pass

    if prices:
        med = float(calculate_quantiles(prices)["p50"])
        return med, "pancake_v2_sync_median"
    return None, "NO_SYNC_LOGS"


def query_pancake_v2_reserves_rpc(
    rpc_client: BscRpcClient, block_number: int
) -> Tuple[Optional[float], str]:
    """
    Queries PancakeV2 getReserves() at the target block via eth_call (selector 0x0902f1ac).
    """
    call_params = [
        {"to": PANCAKE_V2_WBNB_USDT, "data": "0x0902f1ac"},
        hex(block_number),
    ]
    try:
        res = rpc_client.call("eth_call", call_params)
        if not res or not isinstance(res, str) or len(res) < 130:
            return None, "INVALID_ETH_CALL_RESPONSE"
        data_clean = res[2:] if res.startswith("0x") else res
        r0 = decode_uint(data_clean[0:64])   # USDT (18)
        r1 = decode_uint(data_clean[64:128]) # WBNB (18)
        if r0 > 0 and r1 > 0:
            price = r0 / r1
            return price, "eth_call_getReserves"
    except Exception as e:
        return None, f"ETH_CALL_ERROR: {e}"
    return None, "ZERO_RESERVES"


def analyze_block(
    block: Dict[str, Any],
    receipts: List[Dict[str, Any]],
    bnb_usd_price: Optional[float],
    priced_tokens: Dict[str, float],
    token_meta: Dict[str, Dict[str, Any]],
    known_arb_entities: Optional[Set[str]] = None,
) -> BlockCensusAnalysis:
    """Performs full block-level and transaction-level census analysis."""
    block_num = _to_int(block.get("number", 0))
    block_ts = _to_int(block.get("timestamp", 0))
    miner = _clean_address(block.get("miner")) or ""
    txs = block.get("transactions", [])
    tx_count = len(txs)

    receipts_by_idx: Dict[int, Dict[str, Any]] = {}
    receipts_by_hash: Dict[str, Dict[str, Any]] = {}
    for rc in receipts:
        idx = _to_int(rc.get("transactionIndex"))
        h = str(rc.get("transactionHash", "")).lower()
        receipts_by_idx[idx] = rc
        if h:
            receipts_by_hash[h] = rc

    # Identify system txs and calculate median gasPrice of non-system txs
    non_system_gas_prices: List[float] = []
    last_non_sys_tx: Optional[Dict[str, Any]] = None

    for idx, tx in enumerate(txs):
        is_sys = is_system_transaction(tx)
        rc = receipts_by_idx.get(idx) or receipts_by_hash.get(str(tx.get("hash", "")).lower(), {})
        eff_price = _to_int(rc.get("effectiveGasPrice"))
        if eff_price == 0:
            eff_price = _to_int(tx.get("gasPrice", 0))

        if not is_sys:
            non_system_gas_prices.append(eff_price)
            last_non_sys_tx = {
                "from": _clean_address(tx.get("from")) or "",
                "to": _clean_address(tx.get("to")) or "",
                "value_bnb": _to_int(tx.get("value", 0)) / 1e18,
                "gas_price": eff_price,
                "tx_index": idx,
            }

    non_sys_median = calculate_quantiles(non_system_gas_prices)["p50"] if non_system_gas_prices else None

    # Inspect each tx for ARB and track exclusions
    arbs: List[ArbTransactionRecord] = []
    exclusion_counts: Dict[str, int] = defaultdict(int)

    for idx, tx in enumerate(txs):
        rc = receipts_by_idx.get(idx) or receipts_by_hash.get(str(tx.get("hash", "")).lower())
        if not rc:
            continue
        arb_rec, excl_reason = inspect_transaction_arbitrage(
            tx=tx,
            receipt=rc,
            block_tx_count=tx_count,
            block_gas_price_median=non_sys_median,
            bnb_usd_price=bnb_usd_price,
            priced_tokens=priced_tokens,
            token_meta=token_meta,
        )
        if arb_rec:
            arbs.append(arb_rec)
        elif excl_reason:
            exclusion_counts[excl_reason] += 1

    # Last 3 txs metadata
    last_three: List[Dict[str, Any]] = []
    for tx in txs[-3:]:
        last_three.append({
            "from": _clean_address(tx.get("from")) or "",
            "to": _clean_address(tx.get("to")) or "",
            "value_bnb": _to_int(tx.get("value", 0)) / 1e18,
            "gas_price": _to_int(tx.get("gasPrice", 0)),
        })

    # Failed txs check (status == 0 and tx.to in arb_entities)
    failed_count = 0
    failed_burned_usd = 0.0
    if known_arb_entities:
        for idx, tx in enumerate(txs):
            rc = receipts_by_idx.get(idx) or receipts_by_hash.get(str(tx.get("hash", "")).lower(), {})
            st = _to_int(rc.get("status", 1))
            if st == 0:
                to_addr = _clean_address(tx.get("to"))
                if to_addr and to_addr in known_arb_entities:
                    failed_count += 1
                    g_used = _to_int(rc.get("gasUsed", 0))
                    g_price = _to_int(rc.get("effectiveGasPrice")) or _to_int(tx.get("gasPrice", 0))
                    cost_bnb = (g_used * g_price) / 1e18
                    if bnb_usd_price is not None:
                        failed_burned_usd += cost_bnb * bnb_usd_price

    return BlockCensusAnalysis(
        block_number=block_num,
        block_timestamp=block_ts,
        miner=miner,
        tx_count=tx_count,
        non_system_gas_price_median=non_sys_median,
        last_three_txs=last_three,
        last_non_system_tx=last_non_sys_tx,
        arbs=arbs,
        failed_tx_count_by_arb_entities=failed_count,
        failed_tx_burned_gas_usd=round(failed_burned_usd, 6),
        exclusion_counts=dict(exclusion_counts),
    )


def compute_hhi(values: List[float]) -> float:
    """Computes Herfindahl-Hirschman Index (0 - 10000)."""
    total = sum(values)
    if total <= 0:
        return 0.0
    shares = [(v / total) * 100.0 for v in values]
    return round(sum(s * s for s in shares), 2)


def generate_aggregated_report(
    window_results: List[Dict[str, Any]],
    metadata: Dict[str, Any],
    token_meta: Dict[str, Dict[str, Any]],
    token_meta_fallback: bool = False,
) -> Tuple[Dict[str, Any], str]:
    """
    Builds comprehensive JSON report and Markdown report adhering strictly to:
    - KISS principle
    - Anti-Hallucination rules: pure metrics, no speculative narrative, explicit DEGENERATE markers
    - Pricing subset split: PRICED_ARB vs UNPRICED_ARB
    - Cross-block trigger breakdown and Builder grouping
    """
    all_arbs: List[ArbTransactionRecord] = []
    for w in window_results:
        all_arbs.extend(w["arbs"])

    def _summarize_dataset(
        blocks: List[BlockCensusAnalysis], arbs: List[ArbTransactionRecord]
    ) -> Dict[str, Any]:
        block_count = len(blocks)
        if block_count == 0:
            return {"status": "DEGENERATE", "reason": "block_count_zero"}

        timestamps = [b.block_timestamp for b in blocks if b.block_timestamp > 0]
        if timestamps:
            duration_sec = max(timestamps) - min(timestamps)
            avg_block_time = (
                round(duration_sec / (len(timestamps) - 1), 3)
                if len(timestamps) > 1
                else 0.0
            )
        else:
            duration_sec = 0
            avg_block_time = 0.0

        total_txs = sum(b.tx_count for b in blocks)
        avg_txs_per_block = round(total_txs / block_count, 2)

        arb_count = len(arbs)
        arbs_per_hour = (
            round(arb_count / (duration_sec / 3600.0), 2)
            if duration_sec > 0
            else None
        )

        # Candidate exclusion breakdown (Requirement 1)
        tot_exclusions: Dict[str, int] = defaultdict(int)
        for b in blocks:
            for reason, cnt in b.exclusion_counts.items():
                tot_exclusions[reason] += cnt

        total_swap_candidates = arb_count + sum(tot_exclusions.values())

        # Pricing subset split (Requirement 2)
        priced_arbs = [a for a in arbs if a.arb_subclass == "PRICED_ARB"]
        unpriced_arbs = [a for a in arbs if a.arb_subclass == "UNPRICED_ARB"]
        priced_count = len(priced_arbs)
        unpriced_count = len(unpriced_arbs)

        priced_gross = [a.gross_profit_usd for a in priced_arbs]
        priced_gas = [a.gas_cost_usd for a in priced_arbs if a.gas_cost_usd is not None]
        priced_net = [a.net_profit_usd for a in priced_arbs if a.net_profit_usd is not None]
        priced_bribes = [a.bribe_ratio for a in priced_arbs if a.bribe_ratio is not None]

        negative_net_count = sum(1 for np in priced_net if np < 0)
        negative_net_pct = (
            round((negative_net_count / len(priced_net)) * 100.0, 2)
            if priced_net
            else None
        )

        # Distributions for PRICED_ARB
        gross_dist = calculate_quantiles(priced_gross)
        gas_dist = calculate_quantiles(priced_gas)
        net_dist = calculate_quantiles(priced_net)
        bribe_dist = calculate_quantiles(priced_bribes)

        # Mark DEGENERATE if priced_count < 30
        is_priced_degenerate = priced_count < 30
        if is_priced_degenerate:
            gross_dist["status"] = "DEGENERATE"
            gross_dist["reason"] = f"priced_arb_sample_{priced_count}_under_30"
            gas_dist["status"] = "DEGENERATE"
            gas_dist["reason"] = f"priced_arb_sample_{priced_count}_under_30"
            net_dist["status"] = "DEGENERATE"
            net_dist["reason"] = f"priced_arb_sample_{priced_count}_under_30"
            bribe_dist["status"] = "DEGENERATE"
            bribe_dist["reason"] = f"priced_arb_sample_{priced_count}_under_30"

        # UNPRICED_ARB gas distribution and top20 tokens
        unpriced_gas_dist = calculate_quantiles(
            [a.gas_cost_usd for a in unpriced_arbs if a.gas_cost_usd is not None]
        )
        unpriced_token_counter = Counter()
        for a in unpriced_arbs:
            for t in set(a.unpriced_tokens):
                unpriced_token_counter[t] += 1

        top20_unpriced_tokens = [
            {
                "address": addr,
                "frequency": cnt,
                "pct_of_unpriced_arbs": (
                    round((cnt / unpriced_count) * 100.0, 2)
                    if unpriced_count > 0
                    else 0.0
                ),
            }
            for addr, cnt in unpriced_token_counter.most_common(20)
        ]

        # Trigger relationships & Cross-Block Breakdown (Requirement 4)
        trigger_tiers = [
            ("BACKRUN_ADJACENT", "Same-Block Adjacent"),
            ("BACKRUN_NON_ADJACENT", "Same-Block Non-Adjacent"),
            ("CROSS_BLOCK_GAP_1", "Cross-Block (Gap = 1)"),
            ("CROSS_BLOCK_GAP_2_5", "Cross-Block (Gap = 2–5)"),
            ("CROSS_BLOCK_GAP_6_20", "Cross-Block (Gap = 6–20)"),
            ("CROSS_BLOCK_GAP_21_40", "Cross-Block (Gap = 21–40)"),
            ("NOT_FOUND", "Cross-Block Not Found (> 40 blocks)"),
            ("LOOKBACK_TRUNCATED", "Lookback Truncated (Near Window Edge)"),
        ]

        def _classify_arb_tier(a: ArbTransactionRecord) -> str:
            if a.trigger_type == "BACKRUN_ADJACENT":
                return "BACKRUN_ADJACENT"
            if a.trigger_type == "BACKRUN_NON_ADJACENT":
                return "BACKRUN_NON_ADJACENT"
            if a.trigger_type == "CROSS_BLOCK":
                gap = a.prev_trigger_block_gap or 0
                if gap == 1:
                    return "CROSS_BLOCK_GAP_1"
                elif 2 <= gap <= 5:
                    return "CROSS_BLOCK_GAP_2_5"
                elif 6 <= gap <= 20:
                    return "CROSS_BLOCK_GAP_6_20"
                elif 21 <= gap <= 40:
                    return "CROSS_BLOCK_GAP_21_40"
                else:
                    return "NOT_FOUND"
            if a.trigger_type == "LOOKBACK_TRUNCATED":
                return "LOOKBACK_TRUNCATED"
            return "NOT_FOUND"

        trigger_breakdown = {}
        for tier_key, tier_label in trigger_tiers:
            t_arbs = [a for a in arbs if _classify_arb_tier(a) == tier_key]
            p_net_sum = sum(
                a.net_profit_usd for a in t_arbs
                if a.arb_subclass == "PRICED_ARB" and a.net_profit_usd is not None
            )
            trigger_breakdown[tier_key] = {
                "label": tier_label,
                "count": len(t_arbs),
                "share_pct": round((len(t_arbs) / arb_count) * 100.0, 2) if arb_count > 0 else 0.0,
                "priced_arb_net_profit_sum_usd": round(p_net_sum, 6),
            }

        # Gas price multipliers across all ARBs
        gas_price_multipliers: List[float] = []
        for a in arbs:
            if (
                a.block_non_system_gas_price_median
                and a.block_non_system_gas_price_median > 0
            ):
                gas_price_multipliers.append(
                    round(a.effective_gas_price / a.block_non_system_gas_price_median, 3)
                )

        # tx.to concentration
        to_counter = Counter(a.tx_to for a in arbs if a.tx_to)
        to_net_profit = defaultdict(float)
        for a in arbs:
            if a.tx_to and a.net_profit_usd is not None:
                to_net_profit[a.tx_to] += a.net_profit_usd

        top10_by_count = [
            {"address": addr, "count": c, "pct": round((c / arb_count) * 100.0, 2)}
            for addr, c in to_counter.most_common(10)
        ]
        hhi_count = compute_hhi(list(to_counter.values()))

        sorted_by_profit = sorted(
            to_net_profit.items(), key=lambda x: x[1], reverse=True
        )[:10]
        sum_pos_profit = sum(v for v in to_net_profit.values() if v > 0)
        top10_by_net_profit = [
            {
                "address": addr,
                "net_profit_usd": round(prof, 2),
                "pct_of_positive": (
                    round((prof / sum_pos_profit) * 100.0, 2)
                    if sum_pos_profit > 0
                    else 0.0
                ),
            }
            for addr, prof in sorted_by_profit
        ]

        distinct_tx_from_count = len(set(a.tx_from for a in arbs if a.tx_from))

        # Relative position
        pos_head = sum(1 for a in arbs if a.relative_position <= 0.10)
        pos_mid = sum(1 for a in arbs if 0.10 < a.relative_position <= 0.90)
        pos_tail = sum(1 for a in arbs if a.relative_position > 0.90)
        pos_distribution = {
            "head_10pct_share": round((pos_head / arb_count) * 100.0, 2) if arb_count > 0 else 0.0,
            "mid_80pct_share": round((pos_mid / arb_count) * 100.0, 2) if arb_count > 0 else 0.0,
            "tail_10pct_share": round((pos_tail / arb_count) * 100.0, 2) if arb_count > 0 else 0.0,
        }

        # Failed txs
        failed_count_total = sum(b.failed_tx_count_by_arb_entities for b in blocks)
        failed_gas_usd_total = round(
            sum(b.failed_tx_burned_gas_usd for b in blocks), 4
        )

        # Miner distribution
        miner_counts = Counter(b.miner for b in blocks if b.miner)
        top_miners = [
            {"miner": m, "block_count": c, "pct": round((c / block_count) * 100.0, 2)}
            for m, c in miner_counts.most_common(10)
        ]

        # Builder candidate grouping (Requirement 5)
        builder_blocks_map = defaultdict(list)
        for b in blocks:
            b_cand = b.last_non_system_tx["from"] if b.last_non_system_tx else "NONE"
            builder_blocks_map[b_cand].append(b)

        builder_grouping = []
        for b_cand, b_blks in builder_blocks_map.items():
            b_arbs = [a for blk in b_blks for a in blk.arbs]
            b_priced = [a for a in b_arbs if a.arb_subclass == "PRICED_ARB"]
            b_priced_net = sum(
                a.net_profit_usd for a in b_priced if a.net_profit_usd is not None
            )
            multipliers = []
            for blk in b_blks:
                med = blk.non_system_gas_price_median
                if med and med > 0:
                    for a in blk.arbs:
                        multipliers.append(a.effective_gas_price / med)
            mult_p50 = calculate_quantiles(multipliers)["p50"] if multipliers else None

            builder_grouping.append({
                "builder_candidate": b_cand,
                "block_count": len(b_blks),
                "block_share_pct": round((len(b_blks) / block_count) * 100.0, 2),
                "priced_arb_count": len(b_priced),
                "priced_net_profit_sum_usd": round(b_priced_net, 6),
                "gas_price_multiplier_p50": mult_p50,
            })

        builder_grouping.sort(key=lambda x: (x["block_count"], x["priced_arb_count"]), reverse=True)

        wbnb_withdrawal_count = sum(1 for a in arbs if a.has_wbnb_withdrawal)

        return {
            "block_count": block_count,
            "duration_sec": duration_sec,
            "avg_block_time_sec": avg_block_time,
            "total_transactions": total_txs,
            "avg_txs_per_block": avg_txs_per_block,
            "total_swap_candidates": total_swap_candidates,
            "exclusion_breakdown": {
                "EXCLUDED_VALUE_BEARING": tot_exclusions["EXCLUDED_VALUE_BEARING"],
                "EXCLUDED_USER_OUTFLOW": tot_exclusions["EXCLUDED_USER_OUTFLOW"],
                "EXCLUDED_NOT_CLOSED_LOOP": tot_exclusions["EXCLUDED_NOT_CLOSED_LOOP"],
            },
            "arbitrage_count": arb_count,
            "priced_arb_count": priced_count,
            "unpriced_arb_count": unpriced_count,
            "arbs_per_hour": arbs_per_hour,
            "is_priced_degenerate": is_priced_degenerate,
            "gross_profit_usd_distribution": gross_dist,
            "gas_cost_usd_distribution": gas_dist,
            "net_profit_usd_distribution": net_dist,
            "negative_net_profit_percentage": negative_net_pct,
            "bribe_ratio_distribution": bribe_dist,
            "unpriced_gas_cost_usd_distribution": unpriced_gas_dist,
            "unpriced_profit_tokens_top20": top20_unpriced_tokens,
            "trigger_breakdown": trigger_breakdown,
            "gas_price_multiplier_distribution": calculate_quantiles(gas_price_multipliers),
            "distinct_tx_from_count": distinct_tx_from_count,
            "tx_to_concentration": {
                "hhi": hhi_count,
                "top10_by_count": top10_by_count,
                "top10_by_net_profit": top10_by_net_profit,
            },
            "relative_position_distribution": pos_distribution,
            "failed_transactions_by_arb_entities": {
                "count": failed_count_total,
                "burned_gas_usd": failed_gas_usd_total,
            },
            "miner_distribution": top_miners,
            "builder_grouping": builder_grouping[:15],
            "wbnb_withdrawal_candidate_count": wbnb_withdrawal_count,
        }

    # Summarize per window
    window_summaries = []
    all_blocks: List[BlockCensusAnalysis] = []
    for w in window_results:
        w_blocks = w["blocks"]
        all_blocks.extend(w_blocks)
        w_summary = _summarize_dataset(w_blocks, w["arbs"])
        w_summary["window_spec"] = w["spec"]
        w_summary["start_block"] = w["start_block"]
        w_summary["end_block"] = w["end_block"]
        w_summary["bnb_usd_price"] = w["bnb_usd_price"]
        w_summary["bnb_price_source"] = w["bnb_price_source"]
        window_summaries.append(w_summary)

    overall_summary = _summarize_dataset(all_blocks, all_arbs)

    report_json = {
        "metadata": metadata,
        "token_meta": token_meta,
        "token_meta_fallback": token_meta_fallback,
        "overall_summary": overall_summary,
        "window_summaries": window_summaries,
        "limitations": [
            "Internal native BNB transfers are not observable via standard RPC logs (no trace).",
            f"Candidate entities with WBNB Withdrawal occurred in {overall_summary.get('wbnb_withdrawal_candidate_count', 0)} arbitrage txs.",
            "PRICED_ARB distributions exclude transactions bearing unpriced profit tokens to prevent skewing net profit and bribe ratio metrics.",
            "Builder candidate grouping uses the sender of the final non-system transaction per block as grouping key without asserting identity.",
        ],
    }

    # Build Markdown Report
    lines: List[str] = [
        "# BSC Block-Level Arbitrage Census Report",
        "",
        f"- Generated At (UTC): {metadata.get('generated_at_utc')}",
        f"- RPC Endpoint: `{metadata.get('rpc_url')}`",
        f"- Total Requests: {metadata.get('total_requests')}",
        f"- Failed Requests: {metadata.get('failed_requests')}",
        f"- Truncated Quota: {metadata.get('truncated')}",
        f"- Total Blocks Analyzed: {overall_summary.get('block_count', 0)}",
        f"- Total Transactions: {overall_summary.get('total_transactions', 0)}",
        f"- Total Qualified Arbitrage Detected: {overall_summary.get('arbitrage_count', 0)} (PRICED: {overall_summary.get('priced_arb_count', 0)}, UNPRICED: {overall_summary.get('unpriced_arb_count', 0)})",
        "",
        "## 1. Arbitrage Filtering & Candidate Exclusion Breakdown",
        "",
        "| Category | Tx Count | Share of Evaluated (%) | Description |",
        "| :--- | :--- | :--- | :--- |",
    ]

    tot_cand = overall_summary.get("total_swap_candidates", 0)
    arb_cnt = overall_summary.get("arbitrage_count", 0)
    p_cnt = overall_summary.get("priced_arb_count", 0)
    up_cnt = overall_summary.get("unpriced_arb_count", 0)
    excl = overall_summary.get("exclusion_breakdown", {})
    vb_cnt = excl.get("EXCLUDED_VALUE_BEARING", 0)
    uo_cnt = excl.get("EXCLUDED_USER_OUTFLOW", 0)
    ncl_cnt = excl.get("EXCLUDED_NOT_CLOSED_LOOP", 0)

    def _pct(val: int) -> float:
        return round((val / tot_cand) * 100.0, 2) if tot_cand > 0 else 0.0

    lines.extend([
        f"| **Qualified ARB** | {arb_cnt} | {_pct(arb_cnt)}% | All conditions met (closed-loop gain, no user outflow, value=0) |",
        f"| ├─ PRICED_ARB | {p_cnt} | {_pct(p_cnt)}% | Gross profit > 0 and 0 unpriced profit tokens |",
        f"| └─ UNPRICED_ARB | {up_cnt} | {_pct(up_cnt)}% | Profit tokens contain unpriced tokens (excluded from profit stats) |",
        f"| **EXCLUDED_VALUE_BEARING** | {vb_cnt} | {_pct(vb_cnt)}% | Native BNB transferred (`tx.value > 0`) |",
        f"| **EXCLUDED_USER_OUTFLOW** | {uo_cnt} | {_pct(uo_cnt)}% | `tx.from` experienced net token outflow (user trade) |",
        f"| **EXCLUDED_NOT_CLOSED_LOOP** | {ncl_cnt} | {_pct(ncl_cnt)}% | Candidate entity lacks closed-loop token (both in & out with gain) |",
        f"| **Total Evaluated** | {tot_cand} | 100.0% | Status=1 and Swap logs ≥ 2 across ≥ 2 distinct pools |",
        "",
        "## 2. PRICED_ARB Distributions (USD)",
        "",
    ])

    is_deg = overall_summary.get("is_priced_degenerate", True)
    if is_deg:
        lines.append(f"> [!NOTE]\n> PRICED_ARB count ({p_cnt}) < 30. Distributions are marked **DEGENERATE** in accordance with Anti-Hallucination rules.\n")

    lines.extend([
        "| Metric | p10 | p50 | p90 | max | sum | Status |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ])

    for label, key in [
        ("Gross Profit", "gross_profit_usd_distribution"),
        ("Gas Cost", "gas_cost_usd_distribution"),
        ("Net Profit", "net_profit_usd_distribution"),
        ("Bribe Ratio", "bribe_ratio_distribution"),
    ]:
        dist = overall_summary.get(key, {})
        st = dist.get("status", "OK")
        if st == "DEGENERATE":
            lines.append(f"| {label} | DEGENERATE | DEGENERATE | DEGENERATE | DEGENERATE | {dist.get('sum', 0.0)} | DEGENERATE (n={p_cnt}) |")
        else:
            lines.append(f"| {label} | {dist.get('p10')} | {dist.get('p50')} | {dist.get('p90')} | {dist.get('max')} | {dist.get('sum')} | OK (n={p_cnt}) |")

    lines.extend([
        "",
        f"- **Negative Net Profit Percentage (PRICED_ARB)**: {overall_summary.get('negative_net_profit_percentage')}%",
        f"- **Distinct Tx.From Count**: {overall_summary.get('distinct_tx_from_count', 0)}",
        f"- **Contract (tx.to) HHI Concentration**: {overall_summary.get('tx_to_concentration', {}).get('hhi', 0)}",
        "",
        "## 3. UNPRICED_ARB Overview & Top 20 Profit Tokens",
        "",
        f"- Count: {up_cnt}",
    ])

    up_gas = overall_summary.get("unpriced_gas_cost_usd_distribution", {})
    lines.extend([
        f"- Gas Cost USD: p10={up_gas.get('p10')}, p50={up_gas.get('p50')}, p90={up_gas.get('p90')}, max={up_gas.get('max')}, sum=${up_gas.get('sum')}",
        "",
        "| Unpriced Token Address | Frequency in UNPRICED_ARBs | Share of UNPRICED (%) |",
        "| :--- | :--- | :--- |",
    ])

    top_unpriced = overall_summary.get("unpriced_profit_tokens_top20", [])
    if not top_unpriced:
        lines.append("| None | 0 | 0.0% |")
    else:
        for it in top_unpriced:
            lines.append(f"| `{it['address']}` | {it['frequency']} | {it['pct_of_unpriced_arbs']}% |")

    lines.extend([
        "",
        "## 4. Trigger Relationships & Cross-Block Lookback",
        "",
        "| Trigger Category | Tx Count | Share (%) | PRICED_ARB Net Profit Sum (USD) |",
        "| :--- | :--- | :--- | :--- |",
    ])

    t_breakdown = overall_summary.get("trigger_breakdown", {})
    for tier_key, tier_info in t_breakdown.items():
        lines.append(
            f"| {tier_info['label']} | {tier_info['count']} | {tier_info['share_pct']}% | ${tier_info['priced_arb_net_profit_sum_usd']:.2f} |"
        )

    lines.extend([
        "",
        "## 5. Builder Candidate Grouping (Last Non-System Tx from)",
        "",
        "| Builder Candidate (tx.from) | Blocks | Block Share (%) | PRICED Arbs | PRICED Net Profit (USD) | Arb GasPrice / Med (p50) |",
        "| :--- | :--- | :--- | :--- | :--- | :--- |",
    ])

    builders = overall_summary.get("builder_grouping", [])
    if not builders:
        lines.append("| None | 0 | 0.0% | 0 | $0.00 | N/A |")
    else:
        for b in builders:
            mult_str = f"{b['gas_price_multiplier_p50']:.2f}" if b["gas_price_multiplier_p50"] is not None else "N/A"
            lines.append(
                f"| `{b['builder_candidate']}` | {b['block_count']} | {b['block_share_pct']}% | {b['priced_arb_count']} | ${b['priced_net_profit_sum_usd']:.2f} | {mult_str} |"
            )

    lines.extend([
        "",
        "## 6. Verified Stablecoin Metadata",
        "",
    ])

    if token_meta_fallback:
        lines.append("> [!WARNING]\n> Offline replay did not find `token_meta.json`. Reverted to fallback mode (pricing only USDT/USDC with 18 decimals).\n")

    lines.extend([
        "| Address | Symbol | Decimals | Valid USD | Status / Error |",
        "| :--- | :--- | :--- | :--- | :--- |",
    ])

    for addr, meta in token_meta.items():
        sym = meta.get("symbol") or "N/A"
        dec = meta.get("decimals") if meta.get("decimals") is not None else "N/A"
        val_usd = meta.get("valid_usd", False)
        err = meta.get("error") or "OK"
        lines.append(f"| `{addr}` | {sym} | {dec} | {val_usd} | {err} |")

    lines.extend([
        "",
        "## 7. Per-Window Breakdown",
        "",
        "| Window Spec | Block Range | Blocks | Total Arbs | PRICED | UNPRICED | BNB Price ($) | Price Source |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ])

    for w in window_summaries:
        p_str = f"{w['bnb_usd_price']:.2f}" if w["bnb_usd_price"] else "N/A"
        lines.append(
            f"| `{w['window_spec']}` | {w['start_block']} - {w['end_block']} | {w['block_count']} | {w['arbitrage_count']} | {w['priced_arb_count']} | {w['unpriced_arb_count']} | {p_str} | `{w['bnb_price_source']}` |"
        )

    lines.append("")
    report_md = "\n".join(lines)
    return report_json, report_md


def write_raw_blocks_gz(target_file: Path, items: List[Dict[str, Any]]) -> None:
    """Writes raw blocks + receipts to .jsonl.gz atomically using temp file."""
    target_file.parent.mkdir(parents=True, exist_ok=True)
    temp_file = target_file.parent / f"{target_file.name}.tmp_{int(time.time() * 1000)}"
    with gzip.open(temp_file, "wt", encoding="utf-8") as f:
        for item in items:
            f.write(json.dumps(item, separators=(",", ":")) + "\n")
    os.replace(temp_file, target_file)


def read_raw_blocks_gz(target_file: Path) -> List[Dict[str, Any]]:
    """Reads raw blocks + receipts from .jsonl.gz."""
    items = []
    with gzip.open(target_file, "rt", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                items.append(json.loads(line))
    return items


def fetch_block_and_receipts(
    rpc_client: BscRpcClient, block_num: int
) -> Optional[Dict[str, Any]]:
    """Fetches full block and receipts for a single block height."""
    hex_bn = hex(block_num)
    try:
        block_data = rpc_client.call("eth_getBlockByNumber", [hex_bn, True])
        if not block_data:
            return None
        receipts_data = rpc_client.call("eth_getBlockReceipts", [hex_bn])
        if receipts_data is None:
            receipts_data = []
        return {"block": block_data, "receipts": receipts_data}
    except Exception as e:
        sys.stderr.write(f"Failed to fetch block {block_num}: {e}\n")
        return None


def parse_window_spec(
    spec: str, latest_block: int
) -> Tuple[int, int]:
    """
    Parses 'latest:60' or 'latest-80000:600' into (start_block, end_block).
    start_block is inclusive, end_block is inclusive.
    """
    parts = spec.strip().split(":")
    if len(parts) != 2:
        raise ValueError(f"Invalid window spec format: {spec}")

    ref_str, count_str = parts[0].strip(), parts[1].strip()
    count = int(count_str)
    if count <= 0:
        raise ValueError(f"Block count must be > 0: {count}")

    if ref_str.startswith("latest-"):
        offset = int(ref_str.split("-")[1])
        end_b = latest_block - offset
    elif ref_str == "latest":
        end_b = latest_block
    else:
        end_b = int(ref_str)

    start_b = end_b - count + 1
    return start_b, end_b


def run_census(
    rpc_url: str,
    windows_arg: str,
    out_dir: Path,
    offline_from: Optional[Path] = None,
    max_requests: int = 5000,
    concurrency: int = 4,
    max_rps: float = 6.0,
    usd_stables_arg: Optional[str] = None,
    lookback_blocks: int = 40,
) -> Tuple[Dict[str, Any], str, List[ArbTransactionRecord]]:
    """Main execution orchestrator for both online and offline replay."""
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_dir = out_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)

    metadata: Dict[str, Any] = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "rpc_url": rpc_url if not offline_from else "OFFLINE",
        "offline_from": str(offline_from) if offline_from else None,
        "max_requests": max_requests,
        "concurrency": concurrency,
        "max_rps": max_rps,
        "lookback_blocks": lookback_blocks,
        "total_requests": 0,
        "failed_requests": 0,
        "missing_blocks": 0,
        "truncated": False,
        "aborted": False,
    }

    # Resolve USD stables list
    if usd_stables_arg:
        stables_list = [
            _clean_address(s) for s in usd_stables_arg.split(",") if _clean_address(s)
        ]
    else:
        stables_list = list(DEFAULT_USD_STABLES)

    window_results: List[Dict[str, Any]] = []
    all_detected_arbs: List[ArbTransactionRecord] = []
    token_meta_fallback = False

    # OFFLINE MODE
    if offline_from:
        offline_raw_dir = offline_from / "raw" if (offline_from / "raw").exists() else offline_from
        raw_files = sorted(list(offline_raw_dir.glob("blocks_*.jsonl.gz")))
        if not raw_files:
            raise FileNotFoundError(f"No raw files found in {offline_raw_dir}")

        all_raw_items: List[Dict[str, Any]] = []
        for rf in raw_files:
            items = read_raw_blocks_gz(rf)
            all_raw_items.extend(items)

        # Deduplicate blocks
        unique_blocks: Dict[int, Dict[str, Any]] = {}
        for item in all_raw_items:
            blk = item.get("block", {})
            bn = _to_int(blk.get("number"))
            if bn > 0:
                unique_blocks[bn] = item

        sorted_block_nums = sorted(unique_blocks.keys())
        raw_items_sorted = [unique_blocks[bn] for bn in sorted_block_nums]

        # Token metadata in offline mode
        token_meta, token_meta_fallback = load_token_meta_offline(
            offline_from=offline_from,
            out_dir=out_dir,
            stable_addresses=stables_list,
        )

        # Extract BNB Price
        bnb_price, price_source = extract_pancake_v2_price_from_logs(raw_items_sorted)
        if bnb_price is None:
            for it in raw_items_sorted:
                if it.get("bnb_usd_price"):
                    bnb_price = float(it["bnb_usd_price"])
                    price_source = "raw_metadata_cached"
                    break

        # Pass 1: Initial analysis
        initial_analyses: List[BlockCensusAnalysis] = []
        known_entities: Set[str] = set()
        for it in raw_items_sorted:
            b_ana = analyze_block(
                block=it["block"],
                receipts=it.get("receipts", []),
                bnb_usd_price=bnb_price,
                priced_tokens={},
                token_meta=token_meta,
                known_arb_entities=None,
            )
            for a in b_ana.arbs:
                known_entities.add(a.arb_entity)
                if a.tx_to:
                    known_entities.add(a.tx_to)
            initial_analyses.append(b_ana)

        # Pass 2: Re-run with known entities for reverted txs
        final_block_analyses: List[BlockCensusAnalysis] = []
        for it in raw_items_sorted:
            b_ana = analyze_block(
                block=it["block"],
                receipts=it.get("receipts", []),
                bnb_usd_price=bnb_price,
                priced_tokens={},
                token_meta=token_meta,
                known_arb_entities=known_entities,
            )
            final_block_analyses.append(b_ana)

        # Pass 3: Window-wide cross-block lookback trigger resolution
        resolve_triggers_for_window(
            window_blocks_data=raw_items_sorted,
            window_analyses=final_block_analyses,
            lookback_blocks=lookback_blocks,
        )

        for b_ana in final_block_analyses:
            all_detected_arbs.extend(b_ana.arbs)

        start_bn = sorted_block_nums[0] if sorted_block_nums else 0
        end_bn = sorted_block_nums[-1] if sorted_block_nums else 0
        window_results.append({
            "spec": f"offline:{len(sorted_block_nums)}",
            "start_block": start_bn,
            "end_block": end_bn,
            "blocks": final_block_analyses,
            "arbs": [a for b in final_block_analyses for a in b.arbs],
            "bnb_usd_price": bnb_price,
            "bnb_price_source": price_source,
        })

    # ONLINE MODE
    else:
        rpc = BscRpcClient(
            rpc_url=rpc_url,
            max_requests=max_requests,
            max_rps=max_rps,
        )

        # 1. Fetch token metadata online
        token_meta = fetch_token_meta_online(rpc, stables_list)
        meta_file = out_dir / "token_meta.json"
        with open(meta_file, "w", encoding="utf-8") as f:
            json.dump(token_meta, f, indent=2)

        # 2. Get latest block number
        latest_hex = rpc.call("eth_blockNumber", [])
        latest_block = _to_int(latest_hex)

        window_specs = [w.strip() for w in windows_arg.split(",") if w.strip()]

        for spec in window_specs:
            start_b, end_b = parse_window_spec(spec, latest_block)
            block_nums = list(range(start_b, end_b + 1))

            # Fetch blocks and receipts concurrently
            raw_blocks_map: Dict[int, Dict[str, Any]] = {}
            with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as executor:
                future_to_bn = {
                    executor.submit(fetch_block_and_receipts, rpc, bn): bn
                    for bn in block_nums
                }
                for fut in concurrent.futures.as_completed(future_to_bn):
                    bn = future_to_bn[fut]
                    try:
                        res = fut.result()
                        if res:
                            raw_blocks_map[bn] = res
                        else:
                            metadata["missing_blocks"] += 1
                    except Exception:
                        metadata["missing_blocks"] += 1

            ordered_raw = [
                raw_blocks_map[bn]
                for bn in sorted(raw_blocks_map.keys())
            ]

            # Price derivation: 1. logs, 2. single eth_call if needed
            bnb_price, price_source = extract_pancake_v2_price_from_logs(ordered_raw)
            if bnb_price is None and ordered_raw:
                last_bn = sorted(raw_blocks_map.keys())[-1]
                bnb_price, price_source = query_pancake_v2_reserves_rpc(rpc, last_bn)

            for it in ordered_raw:
                if bnb_price is not None:
                    it["bnb_usd_price"] = bnb_price

            # Dump raw data
            raw_file = raw_dir / f"blocks_{start_b}_{end_b}.jsonl.gz"
            write_raw_blocks_gz(raw_file, ordered_raw)

            # Pass 1: Identify known arb entities
            known_entities = set()
            for it in ordered_raw:
                b_ana = analyze_block(
                    block=it["block"],
                    receipts=it.get("receipts", []),
                    bnb_usd_price=bnb_price,
                    priced_tokens={},
                    token_meta=token_meta,
                    known_arb_entities=None,
                )
                for a in b_ana.arbs:
                    known_entities.add(a.arb_entity)
                    if a.tx_to:
                        known_entities.add(a.tx_to)

            # Pass 2: Re-run with failed txs tracking
            final_block_analyses = []
            for it in ordered_raw:
                b_ana = analyze_block(
                    block=it["block"],
                    receipts=it.get("receipts", []),
                    bnb_usd_price=bnb_price,
                    priced_tokens={},
                    token_meta=token_meta,
                    known_arb_entities=known_entities,
                )
                final_block_analyses.append(b_ana)

            # Pass 3: Window-wide cross-block lookback trigger resolution
            resolve_triggers_for_window(
                window_blocks_data=ordered_raw,
                window_analyses=final_block_analyses,
                lookback_blocks=lookback_blocks,
            )

            for b_ana in final_block_analyses:
                all_detected_arbs.extend(b_ana.arbs)

            window_results.append({
                "spec": spec,
                "start_block": start_b,
                "end_block": end_b,
                "blocks": final_block_analyses,
                "arbs": [a for b in final_block_analyses for a in b.arbs],
                "bnb_usd_price": bnb_price,
                "bnb_price_source": price_source,
            })

            if rpc.truncated or rpc.aborted:
                break

        metadata["total_requests"] = rpc.total_requests
        metadata["failed_requests"] = rpc.failed_requests
        metadata["truncated"] = rpc.truncated
        metadata["aborted"] = rpc.aborted

    # Generate reports
    report_json, report_md = generate_aggregated_report(
        window_results=window_results,
        metadata=metadata,
        token_meta=token_meta,
        token_meta_fallback=token_meta_fallback,
    )

    # Output arbs.jsonl
    arbs_file = out_dir / "arbs.jsonl"
    with open(arbs_file, "w", encoding="utf-8") as f:
        for arb in all_detected_arbs:
            f.write(json.dumps(asdict(arb), separators=(",", ":")) + "\n")

    # Output census_report.json
    json_file = out_dir / "census_report.json"
    with open(json_file, "w", encoding="utf-8") as f:
        json.dump(report_json, f, indent=2)

    # Output census_report.md
    md_file = out_dir / "census_report.md"
    with open(md_file, "w", encoding="utf-8") as f:
        f.write(report_md)

    return report_json, report_md, all_detected_arbs


def main():
    parser = argparse.ArgumentParser(
        description="BSC Block-Level Arbitrage Census Offline Tool"
    )
    parser.add_argument(
        "--rpc",
        type=str,
        default="https://bsc-rpc.publicnode.com",
        help="Public BSC JSON-RPC endpoint",
    )
    parser.add_argument(
        "--windows",
        type=str,
        default="latest:600,latest-80000:600,latest-160000:600",
        help="Comma-separated block windows, e.g. latest:600,latest-80000:600",
    )
    parser.add_argument(
        "--out-dir",
        type=str,
        default=None,
        help="Directory to save raw dumps and reports (defaults to --offline-from if provided)",
    )
    parser.add_argument(
        "--offline-from",
        type=str,
        default=None,
        help="Directory containing raw/ blocks_*.jsonl.gz to replay offline",
    )
    parser.add_argument(
        "--usd-stables",
        type=str,
        default=",".join(DEFAULT_USD_STABLES),
        help="Comma-separated list of USD stablecoin addresses",
    )
    parser.add_argument(
        "--lookback-blocks",
        type=int,
        default=40,
        help="Max blocks to look back for cross-block trigger resolution (default: 40)",
    )
    parser.add_argument(
        "--max-requests",
        type=int,
        default=5000,
        help="Global RPC request limit (default: 5000)",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=4,
        help="Max concurrent worker threads (default: 4)",
    )
    parser.add_argument(
        "--max-rps",
        type=float,
        default=6.0,
        help="Max requests per second (default: 6.0)",
    )

    args = parser.parse_args()

    offline_path = Path(args.offline_from).resolve() if args.offline_from else None
    if args.out_dir:
        out_path = Path(args.out_dir).resolve()
    elif offline_path:
        out_path = offline_path
    else:
        parser.error("--out-dir is required when --offline-from is not specified.")

    print(f"[CENSUS] Starting BSC block census. Mode: {'OFFLINE' if offline_path else 'ONLINE'}")
    if offline_path:
        print(f"[CENSUS] Offline source: {offline_path}")
    else:
        print(f"[CENSUS] RPC URL: {args.rpc}")
        print(f"[CENSUS] Windows: {args.windows}")

    t0 = time.time()
    report_json, _, arbs = run_census(
        rpc_url=args.rpc,
        windows_arg=args.windows,
        out_dir=out_path,
        offline_from=offline_path,
        max_requests=args.max_requests,
        concurrency=args.concurrency,
        max_rps=args.max_rps,
        usd_stables_arg=args.usd_stables,
        lookback_blocks=args.lookback_blocks,
    )
    elapsed = time.time() - t0

    print(f"[CENSUS] Completed in {elapsed:.2f}s.")
    print(f"[CENSUS] Total Arbs Detected: {len(arbs)}")
    print(f"[CENSUS] Output Directory: {out_path}")
    print(f"[CENSUS] JSON Report: {out_path / 'census_report.json'}")
    print(f"[CENSUS] Markdown Report: {out_path / 'census_report.md'}")
    print(f"[CENSUS] ARBs JSONL: {out_path / 'arbs.jsonl'}")


if __name__ == "__main__":
    main()
