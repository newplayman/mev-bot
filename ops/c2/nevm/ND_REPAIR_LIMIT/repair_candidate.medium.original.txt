#!/usr/bin/env python3
"""
ND-F Repair Candidate: Fresh Quote Architecture (Offline candidate copy)

Fixes the 80s latency cascade in nd_hl_passive_f.py:
1. Direction alternation per poll: alternates between buy_base and sell_base, single 200 quote-unit tier
   (reduces serial QuoterV2 RPC calls from 4 to 1 per poll).
2. Elimination of redundant in-loop slot0 calls: slot0 is not required for QuoterV2 exact input quote.
   Pool slot0 is cached with explicit TTL and marked UNKNOWN when expired, not polled synchronously per quote.
3. Coordinated Core & EVM fresh window check:
   - Evaluates:
     * core_to_block_ms: Core response_time_ms vs block_timestamp_utc
     * capture_age_ms: Core response_time_ms to capture_utc
     * publish_age_ms: Core response_time_ms to row publish_utc
     * block_to_row_ms: block_timestamp_utc to row publish_utc
   - Checks both Core book freshness and EVM block age at publication time.
   - If EVM block or Core book is older than threshold (2000ms), or future timestamp (< -100ms clock skew),
     or missing, status is STALE or UNKNOWN.
   - Forbids pairing old EVM block quote with new Core book (or vice versa) to claim fresh.
   - If not mutually fresh, forbidden from outputting MEASURED_VALID_FRESH.
4. Strict Public Endpoint Budget & 4xx Immediate Abort:
   - rpc_per_minute: 40 (<= 1 rps, strictly obeys existing CONFIG_F2)
   - hl_weight_per_minute: 600
   - On 429, 403, or any 4xx error: immediately raises FatalHTTPError and aborts without infinite retry.
5. Preserves original fee denominators, nominal quote units, and never invents fillable profits.
"""

import math
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

class FatalHTTPError(Exception):
    """Raised when 429, 403, or unrecoverable 4xx error occurs; immediate abort."""
    pass

class BudgetExceededError(Exception):
    """Raised when call budget or deadline is exceeded."""
    pass

class RateLimiter:
    """Enforces strict public endpoint limits (<= 1 rps, or config-specified rate)."""
    def __init__(self, rpc_per_min: int = 40, hl_weight_per_min: int = 600):
        self.rpc_cap = rpc_per_min
        self.hl_cap = hl_weight_per_min
        self.rpc_history: List[float] = []
        self.hl_history: List[Tuple[float, int]] = []

    def check_and_record(self, kind: str, cost: int = 1, now: Optional[float] = None) -> bool:
        if now is None:
            now = time.monotonic()
        if kind == "rpc":
            self.rpc_history = [t for t in self.rpc_history if now - t < 60.0]
            if len(self.rpc_history) + cost > self.rpc_cap:
                return False
            for _ in range(cost):
                self.rpc_history.append(now)
            return True
        else:
            self.hl_history = [item for item in self.hl_history if now - item[0] < 60.0]
            current_weight = sum(item[1] for item in self.hl_history)
            if current_weight + cost > self.hl_cap:
                return False
            self.hl_history.append((now, cost))
            return True

def handle_http_status(status_code: int, url: str) -> None:
    """Immediate abort on 429, 403, or any 4xx status. No retry burn."""
    if status_code in (403, 429) or (400 <= status_code < 500):
        raise FatalHTTPError(f"HTTP {status_code} received from {url} - immediate abort to prevent IP ban/budget burn.")

def compute_net_bps(gross_edge_bps: Any, core_fee_bps: Any, gas_cost_quote_units: Any, notional_quote_units: Any) -> Any:
    """
    Exact preservation of fee calculation and denominator logic.
    If notional <= 0 or any component is UNKNOWN, returns UNKNOWN.
    """
    if not (isinstance(gross_edge_bps, (int, float)) and math.isfinite(gross_edge_bps)):
        return "UNKNOWN"
    if not (isinstance(core_fee_bps, (int, float)) and math.isfinite(core_fee_bps)):
        return "UNKNOWN"
    if not (isinstance(gas_cost_quote_units, (int, float)) and math.isfinite(gas_cost_quote_units)):
        return "UNKNOWN"
    if not (isinstance(notional_quote_units, (int, float)) and math.isfinite(notional_quote_units) and notional_quote_units > 0):
        return "UNKNOWN"
    gas_bps = (gas_cost_quote_units / notional_quote_units) * 10000.0
    return gross_edge_bps - core_fee_bps - gas_bps

def parse_iso(ts_str: Optional[str]) -> Optional[datetime]:
    if not ts_str or not isinstance(ts_str, str):
        return None
    s = ts_str.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(s)
    except Exception:
        return None

def evaluate_quote_freshness(
    core_response_time_ms: Optional[float],
    block_timestamp_utc: Optional[str],
    capture_utc: Optional[str],
    publish_utc: Optional[str],
    threshold_ms: float = 2000.0
) -> Dict[str, Any]:
    """
    Strict timing and freshness evaluator.
    Measures Core-to-block, Core-to-capture, Core-to-publish, and block-to-publish.
    Handles future clock anomalies and missing timestamps with explicit UNKNOWN.
    Forbids MEASURED_VALID_FRESH if Core or EVM is stale/unknown.
    """
    cap_dt = parse_iso(capture_utc)
    pub_dt = parse_iso(publish_utc)
    blk_dt = parse_iso(block_timestamp_utc)

    timing: Dict[str, Any] = {
        "core_response_time_ms": core_response_time_ms,
        "block_timestamp_utc": block_timestamp_utc,
        "capture_utc": capture_utc,
        "publish_utc": publish_utc,
        "core_to_block_diff_ms": "UNKNOWN",
        "capture_age_ms": "UNKNOWN",
        "publish_age_ms": "UNKNOWN",
        "block_to_publish_delay_ms": "UNKNOWN",
        "core_freshness": "UNKNOWN",
        "evm_freshness": "UNKNOWN",
        "mutual_freshness": "UNKNOWN",
        "classification": "UNKNOWN",
    }

    # Evaluate block to publish delay
    if blk_dt is not None and pub_dt is not None:
        b2p_ms = (pub_dt.timestamp() - blk_dt.timestamp()) * 1000.0
        if b2p_ms < -100.0:
            timing["block_to_publish_delay_ms"] = "UNKNOWN"
            timing["evm_freshness"] = "UNKNOWN_FUTURE"
        else:
            timing["block_to_publish_delay_ms"] = b2p_ms
            # EVM block timestamp freshness: block time relative to publish
            # HyperEVM block times are ~1-2s. If block is older than 2000ms from publish, it is stale.
            if 0.0 <= b2p_ms <= threshold_ms:
                timing["evm_freshness"] = "FRESH"
            elif b2p_ms < 0.0: # within -100ms tolerance
                timing["evm_freshness"] = "FRESH_JITTER"
            else:
                timing["evm_freshness"] = "STALE"
    else:
        timing["evm_freshness"] = "UNKNOWN"

    # Evaluate Core timing
    if core_response_time_ms is not None and isinstance(core_response_time_ms, (int, float)) and math.isfinite(core_response_time_ms):
        core_sec = float(core_response_time_ms) / 1000.0

        if blk_dt is not None:
            timing["core_to_block_diff_ms"] = (core_sec - blk_dt.timestamp()) * 1000.0

        if cap_dt is not None:
            c_age = (cap_dt.timestamp() - core_sec) * 1000.0
            if c_age < -100.0:
                timing["capture_age_ms"] = "UNKNOWN"
                timing["core_freshness"] = "UNKNOWN_FUTURE"
            else:
                timing["capture_age_ms"] = c_age

        if pub_dt is not None:
            p_age = (pub_dt.timestamp() - core_sec) * 1000.0
            if p_age < -100.0:
                timing["publish_age_ms"] = "UNKNOWN"
                timing["core_freshness"] = "UNKNOWN_FUTURE"
            else:
                timing["publish_age_ms"] = p_age
                if 0.0 <= p_age <= threshold_ms:
                    timing["core_freshness"] = "FRESH"
                elif p_age < 0.0:
                    timing["core_freshness"] = "FRESH_JITTER"
                else:
                    timing["core_freshness"] = "STALE"
    else:
        timing["core_freshness"] = "UNKNOWN"

    # Mutual freshness rule: BOTH Core and EVM must be fresh at publish time.
    # Pairing old EVM with new Core (or vice versa) is strictly prohibited.
    if timing["core_freshness"] in ("FRESH", "FRESH_JITTER") and timing["evm_freshness"] in ("FRESH", "FRESH_JITTER"):
        timing["mutual_freshness"] = True
        timing["classification"] = "MEASURED_VALID_FRESH"
    elif timing["core_freshness"] == "STALE" or timing["evm_freshness"] == "STALE":
        timing["mutual_freshness"] = False
        timing["classification"] = "STALE"
    else:
        timing["mutual_freshness"] = False
        timing["classification"] = "UNKNOWN"

    return timing

class PollDirectionScheduler:
    """Alternates quote direction per poll to reduce latency while preserving equal coverage."""
    def __init__(self, directions: Tuple[str, ...] = ("buy_base", "sell_base")):
        self.directions = directions
        self.current_idx = 0

    def next_direction(self) -> str:
        d = self.directions[self.current_idx]
        self.current_idx = (self.current_idx + 1) % len(self.directions)
        return d

class WarmSlot0Cache:
    """Maintains slot0 cache with explicit TTL; returns UNKNOWN when expired. Avoids in-loop serial calls."""
    def __init__(self, ttl_seconds: float = 10.0):
        self.ttl = ttl_seconds
        self.cache: Dict[str, Dict[str, Any]] = {}

    def get(self, pool_address: str, now: Optional[float] = None) -> Any:
        if now is None:
            now = time.monotonic()
        entry = self.cache.get(pool_address.lower())
        if not entry:
            return "UNKNOWN"
        if now - entry["cached_at"] > self.ttl:
            return "UNKNOWN_EXPIRED"
        return entry["data"]

    def put(self, pool_address: str, data: Dict[str, Any], now: Optional[float] = None) -> None:
        if now is None:
            now = time.monotonic()
        self.cache[pool_address.lower()] = {
            "cached_at": now,
            "data": data,
            "ttl": self.ttl
        }
