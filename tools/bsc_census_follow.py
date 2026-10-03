#!/usr/bin/env python3
"""
BSC Block Census Follow: Continuous streaming census following chain head.
Pulls full blocks and receipts concurrently from public RPC endpoints,
performs inline arbitrage identification using existing census logic,
persists compact hourly results, and selectively preserves raw tail events.
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import os
import queue
import signal
import sys
import threading
import time
from collections import Counter, deque
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.bsc_block_census import (
    ADDR_USDT,
    ADDR_WBNB,
    DEFAULT_USD_STABLES,
    PANCAKE_V2_WBNB_USDT,
    ArbTransactionRecord,
    BlockCensusAnalysis,
    BscRpcClient,
    BscRpcError,
    RpcRateLimiter,
    _clean_address,
    _to_int,
    analyze_block,
    calculate_quantiles,
    extract_pancake_v2_price_from_logs,
    fetch_block_and_receipts,
    fetch_token_meta_online,
    inspect_transaction_arbitrage,
    is_system_transaction,
    load_token_meta_offline,
    query_pancake_v2_reserves_rpc,
    resolve_triggers_for_window,
    write_raw_blocks_gz,
)
from tools.bsc_event_topics import parse_v2_sync_log


@dataclass
class EndpointStats:
    url: str
    client: BscRpcClient
    semaphore: threading.Semaphore
    consecutive_failures: int = 0
    cooldown_until: float = 0.0
    backoff_seconds: float = 2.0
    success_count: int = 0
    failure_count: int = 0
    total_latency_ms: float = 0.0
    last_status: str = "HEALTHY"
    last_error: Optional[str] = None


class EndpointManager:
    """Manages multiple public RPC endpoints with health tracking, rate limiting, and backoff."""

    def __init__(
        self,
        urls: List[str],
        per_endpoint_rps: float = 2.0,
        per_endpoint_concurrency: int = 3,
    ):
        self.urls = urls
        self.lock = threading.RLock()
        self.endpoints: Dict[str, EndpointStats] = {}
        for u in urls:
            client = BscRpcClient(
                rpc_url=u,
                max_requests=100_000_000,
                max_rps=per_endpoint_rps,
                max_retries=2,
                timeout=12.0,
            )
            self.endpoints[u] = EndpointStats(
                url=u,
                client=client,
                semaphore=threading.Semaphore(per_endpoint_concurrency),
            )
        self._round_robin_idx = 0

    def get_healthy_endpoint(self) -> Optional[EndpointStats]:
        """Selects a healthy endpoint using weighted round-robin."""
        now = time.time()
        with self.lock:
            available = [
                ep for ep in self.endpoints.values()
                if now >= ep.cooldown_until
            ]
            if not available:
                # If all are in cooldown, pick the one with earliest cooldown expiry
                earliest = min(self.endpoints.values(), key=lambda ep: ep.cooldown_until)
                return earliest

            # Round robin among available endpoints
            idx = self._round_robin_idx % len(available)
            self._round_robin_idx += 1
            return available[idx]

    def record_success(self, ep: EndpointStats, latency_ms: float) -> None:
        with self.lock:
            ep.consecutive_failures = 0
            ep.success_count += 1
            ep.total_latency_ms += latency_ms
            ep.backoff_seconds = 2.0
            ep.last_status = "HEALTHY"
            ep.last_error = None

    def record_failure(self, ep: EndpointStats, error_msg: str) -> None:
        now = time.time()
        with self.lock:
            ep.consecutive_failures += 1
            ep.failure_count += 1
            ep.last_error = error_msg

            # Exponential backoff on 403 or 429 or Archive rate limit
            is_rate_limited = "429" in error_msg or "403" in error_msg or "Archive" in error_msg
            if is_rate_limited:
                ep.cooldown_until = max(ep.cooldown_until, now + ep.backoff_seconds)
                ep.backoff_seconds = min(60.0, ep.backoff_seconds * 2.0)
                ep.last_status = "BACKOFF"
            elif ep.consecutive_failures >= 5:
                ep.cooldown_until = max(ep.cooldown_until, now + 60.0)
                ep.last_status = "COOLDOWN"
            else:
                ep.last_status = "DEGRADED"

    def get_status_summary(self) -> Dict[str, Dict[str, Any]]:
        with self.lock:
            summary = {}
            for u, ep in self.endpoints.items():
                avg_lat = (
                    round(ep.total_latency_ms / ep.success_count, 1)
                    if ep.success_count > 0
                    else 0.0
                )
                summary[u] = {
                    "success_count": ep.success_count,
                    "failure_count": ep.failure_count,
                    "avg_latency_ms": avg_lat,
                    "consecutive_failures": ep.consecutive_failures,
                    "status": ep.last_status,
                    "last_error": ep.last_error,
                }
            return summary


class BnbPriceTracker:
    """Maintains a rolling median BNB/USD price from recent PancakeV2 WBNB/USDT Sync events."""

    def __init__(self, window_size: int = 2000):
        self.window_size = window_size
        self.lock = threading.RLock()
        self.price_window: deque[float] = deque(maxlen=window_size)
        self.current_price: Optional[float] = None
        self.price_source: str = "INITIALIZING"

    def update_from_receipts(self, receipts: List[Dict[str, Any]]) -> None:
        """Extracts WBNB/USDT Sync prices from block receipts."""
        new_prices: List[float] = []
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
                        new_prices.append(r0 / r1)
                except Exception:
                    pass

        if new_prices:
            with self.lock:
                for p in new_prices:
                    self.price_window.append(p)
                if self.price_window:
                    med = float(calculate_quantiles(list(self.price_window))["p50"])
                    self.current_price = round(med, 4)
                    self.price_source = f"rolling_{len(self.price_window)}_sync_median"

    def set_fallback_price(self, price: float, source: str) -> None:
        with self.lock:
            if self.current_price is None:
                self.current_price = round(price, 4)
                self.price_source = source

    def get_price(self) -> Optional[float]:
        with self.lock:
            return self.current_price


@dataclass
class CachedBlockPools:
    block_number: int
    block_timestamp: int
    non_arbs: List[Tuple[int, str, Set[str]]]  # (tx_index, tx_hash, set_of_pools)


class LookbackRingBuffer:
    """
    Maintains touched pools for non-ARB transactions across recent lookback_blocks.
    Guarantees trigger identification is 100% equivalent to resolve_triggers_for_window.
    """

    def __init__(self, lookback_blocks: int = 40):
        self.lookback_blocks = lookback_blocks
        self.buffer: deque[CachedBlockPools] = deque(maxlen=lookback_blocks)
        self.continuous_blocks_count = 0

    def reset(self) -> None:
        """Resets lookback history (e.g. after a gap/skip)."""
        self.buffer.clear()
        self.continuous_blocks_count = 0

    def resolve_triggers(
        self,
        block_analysis: BlockCensusAnalysis,
        current_raw_block: Dict[str, Any],
    ) -> None:
        """Resolves triggers for all ARBs in block_analysis using same-block and cross-block lookback."""
        cur_bn = block_analysis.block_number
        cur_ts = block_analysis.block_timestamp
        txs = current_raw_block.get("block", {}).get("transactions", [])
        receipts = current_raw_block.get("receipts", [])

        rc_by_idx: Dict[int, Dict[str, Any]] = {}
        for r in receipts:
            idx = _to_int(r.get("transactionIndex"))
            rc_by_idx[idx] = r

        arb_indices = {a.tx_index for a in block_analysis.arbs}
        current_non_arbs: List[Tuple[int, str, Set[str]]] = []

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
            current_non_arbs.append((idx, tx_h, pools))

        # Resolve for each ARB in the current block
        for arb in block_analysis.arbs:
            arb_pools = set(arb.pools)
            found_same_block = False

            # 1. Same-block lookback (reversed)
            for idx, tx_h, pools in reversed(current_non_arbs):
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

            # 2. Cross-block lookback across buffer (reversed from most recent to oldest)
            found_cross_block = False
            for prev_b in reversed(self.buffer):
                for idx, tx_h, pools in reversed(prev_b.non_arbs):
                    if arb_pools.intersection(pools):
                        arb.trigger_type = "CROSS_BLOCK"
                        arb.trigger_tx_hash = tx_h
                        arb.trigger_gap = None
                        arb.prev_trigger_block_gap = cur_bn - prev_b.block_number
                        arb.prev_trigger_time_gap_ms = (cur_ts - prev_b.block_timestamp) * 1000
                        found_cross_block = True
                        break
                if found_cross_block:
                    break

            if not found_cross_block:
                arb.trigger_tx_hash = None
                arb.trigger_gap = None
                arb.prev_trigger_block_gap = None
                arb.prev_trigger_time_gap_ms = None
                if self.continuous_blocks_count < self.lookback_blocks:
                    arb.trigger_type = "LOOKBACK_TRUNCATED"
                else:
                    arb.trigger_type = "NOT_FOUND"

        # Push current block non_arbs into ring buffer
        self.buffer.append(
            CachedBlockPools(
                block_number=cur_bn,
                block_timestamp=cur_ts,
                non_arbs=current_non_arbs,
            )
        )
        self.continuous_blocks_count += 1


class OutputManager:
    """Manages hourly rolling jsonl files, fsync, atomic sealing, gaps, and tail events."""

    def __init__(
        self,
        out_dir: Path,
        disk_quota_gb: float = 5.0,
        tail_net_usd: float = 1.0,
        tail_context_blocks: int = 3,
    ):
        self.out_dir = out_dir
        self.disk_quota_gb = disk_quota_gb
        self.tail_net_usd = tail_net_usd
        self.tail_context_blocks = tail_context_blocks

        self.arbs_dir = out_dir / "arbs"
        self.blocks_dir = out_dir / "blocks"
        self.tail_raw_dir = out_dir / "tail_raw"
        self.gaps_file = out_dir / "gaps.jsonl"
        self.status_file = out_dir / "status.json"

        self.arbs_dir.mkdir(parents=True, exist_ok=True)
        self.blocks_dir.mkdir(parents=True, exist_ok=True)
        self.tail_raw_dir.mkdir(parents=True, exist_ok=True)

        self.current_hour_str: Optional[str] = None
        self.arbs_f: Optional[Any] = None
        self.blocks_f: Optional[Any] = None

        self.tail_raw_stopped_by_quota = False
        self.recent_raw_blocks: deque[Dict[str, Any]] = deque(maxlen=tail_context_blocks)
        self.lock = threading.RLock()

        # Track recent 1h for status.json
        self.recent_1h_arbs: deque[Tuple[float, float]] = deque()  # (ts, net_profit_usd)

    def _get_utc_hour_str(self, block_ts: int) -> str:
        dt = datetime.fromtimestamp(block_ts, tz=timezone.utc)
        return dt.strftime("%Y%m%dT%H")

    def _rotate_hourly_files_if_needed(self, block_ts: int) -> None:
        hour_str = self._get_utc_hour_str(block_ts)
        if hour_str == self.current_hour_str:
            return

        # Close and seal existing hourly files
        self._seal_current_hourly_files_unlocked()

        self.current_hour_str = hour_str
        arbs_path = self.arbs_dir / f"arbs_{hour_str}.jsonl"
        blocks_path = self.blocks_dir / f"blocks_{hour_str}.jsonl"

        self.arbs_f = open(arbs_path, "a", encoding="utf-8")
        self.blocks_f = open(blocks_path, "a", encoding="utf-8")

    def seal_current_hourly_files(self) -> None:
        """Closes open hourly files and atomically renames them to .sealed (thread-safe)."""
        with self.lock:
            self._seal_current_hourly_files_unlocked()

    def _seal_current_hourly_files_unlocked(self) -> None:
        """Internal file seal implementation invoked while lock is held."""
        if self.arbs_f:
            try:
                self.arbs_f.flush()
                os.fsync(self.arbs_f.fileno())
                self.arbs_f.close()
            except Exception:
                pass
            self.arbs_f = None
            if self.current_hour_str:
                old_arbs = self.arbs_dir / f"arbs_{self.current_hour_str}.jsonl"
                if old_arbs.exists():
                    sealed_arbs = self.arbs_dir / f"arbs_{self.current_hour_str}.jsonl.sealed"
                    try:
                        os.replace(old_arbs, sealed_arbs)
                    except Exception:
                        pass

        if self.blocks_f:
            try:
                self.blocks_f.flush()
                os.fsync(self.blocks_f.fileno())
                self.blocks_f.close()
            except Exception:
                pass
            self.blocks_f = None
            if self.current_hour_str:
                old_blocks = self.blocks_dir / f"blocks_{self.current_hour_str}.jsonl"
                if old_blocks.exists():
                    sealed_blocks = self.blocks_dir / f"blocks_{self.current_hour_str}.jsonl.sealed"
                    try:
                        os.replace(old_blocks, sealed_blocks)
                    except Exception:
                        pass

    def record_gap(
        self,
        start_block: int,
        end_block: int,
        reason: str,
        head_block: int,
    ) -> None:
        """Appends a skipped block interval to gaps.jsonl with fsync."""
        count = end_block - start_block + 1
        record = {
            "start_block": start_block,
            "end_block": end_block,
            "count": count,
            "reason": reason,
            "head_block": head_block,
            "timestamp": int(time.time()),
        }
        with self.lock:
            with open(self.gaps_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, separators=(",", ":")) + "\n")
                f.flush()
                os.fsync(f.fileno())

    def get_disk_usage_mb(self) -> float:
        """Calculates total bytes occupied under out_dir."""
        total_bytes = 0
        for p in self.out_dir.rglob("*"):
            if p.is_file():
                try:
                    total_bytes += p.stat().st_size
                except Exception:
                    pass
        return round(total_bytes / (1024 * 1024), 2)

    def write_block_and_arbs(
        self,
        analysis: BlockCensusAnalysis,
        raw_block_item: Dict[str, Any],
        fetch_endpoint: str,
        fetch_duration_ms: float,
        head_lag_blocks: int,
    ) -> None:
        """Persists block summary, qualified ARBs, and checks tail event raw storage."""
        with self.lock:
            block_ts = analysis.block_timestamp
            self._rotate_hourly_files_if_needed(block_ts)

            # Builder key: from of the last non-system tx in block
            builder_key = ""
            if analysis.last_non_system_tx:
                builder_key = analysis.last_non_system_tx.get("from", "")

            # 1. Write ARBs
            has_tail_event = False
            for arb in analysis.arbs:
                arb_dict = asdict(arb)
                arb_dict["builder_key"] = builder_key
                arb_dict["block_timestamp"] = block_ts
                self.arbs_f.write(json.dumps(arb_dict, separators=(",", ":")) + "\n")

                net_usd = arb.net_profit_usd or 0.0
                now_epoch = time.time()
                self.recent_1h_arbs.append((now_epoch, net_usd))

                if arb.arb_subclass == "PRICED_ARB" and (arb.net_profit_usd or 0.0) >= self.tail_net_usd:
                    has_tail_event = True

            self.arbs_f.flush()
            os.fsync(self.arbs_f.fileno())

            # 2. Write Block Summary
            priced_net_sum = sum(
                a.net_profit_usd for a in analysis.arbs
                if a.arb_subclass == "PRICED_ARB" and a.net_profit_usd is not None
            )
            block_summary = {
                "block_number": analysis.block_number,
                "block_timestamp": analysis.block_timestamp,
                "miner": analysis.miner,
                "builder_key": builder_key,
                "tx_count": analysis.tx_count,
                "non_system_gas_price_median": analysis.non_system_gas_price_median,
                "arb_count": len(analysis.arbs),
                "priced_net_profit_sum_usd": round(priced_net_sum, 6),
                "exclusion_counts": analysis.exclusion_counts,
                "fetch_endpoint": fetch_endpoint,
                "fetch_duration_ms": round(fetch_duration_ms, 1),
                "head_lag_blocks": head_lag_blocks,
            }
            self.blocks_f.write(json.dumps(block_summary, separators=(",", ":")) + "\n")
            self.blocks_f.flush()
            os.fsync(self.blocks_f.fileno())

            # 3. Check Tail Event Raw Persistence
            if has_tail_event:
                disk_mb = self.get_disk_usage_mb()
                if disk_mb >= (self.disk_quota_gb * 1024):
                    self.tail_raw_stopped_by_quota = True
                else:
                    tail_items = list(self.recent_raw_blocks) + [raw_block_item]
                    tail_file = self.tail_raw_dir / f"tail_block_{analysis.block_number}.jsonl.gz"
                    try:
                        write_raw_blocks_gz(tail_file, tail_items)
                    except Exception as e:
                        sys.stderr.write(f"Failed to write tail raw for block {analysis.block_number}: {e}\n")

            # Push into recent raw blocks deque
            self.recent_raw_blocks.append(raw_block_item)

    def write_status(
        self,
        processed_blocks: int,
        current_lag: int,
        head_block: int,
        last_processed_block: int,
        endpoint_summary: Dict[str, Any],
    ) -> None:
        """Atomically updates status.json."""
        with self.lock:
            # Purge entries older than 3600s
            now_epoch = time.time()
            cutoff = now_epoch - 3600.0
            while self.recent_1h_arbs and self.recent_1h_arbs[0][0] < cutoff:
                self.recent_1h_arbs.popleft()

            recent_count = len(self.recent_1h_arbs)
            recent_net_sum = round(sum(item[1] for item in self.recent_1h_arbs), 4)
            disk_mb = self.get_disk_usage_mb()

            status_data = {
                "processed_blocks": processed_blocks,
                "current_lag": current_lag,
                "head_block": head_block,
                "last_processed_block": last_processed_block,
                "endpoints": endpoint_summary,
                "disk_usage_mb": disk_mb,
                "disk_quota_gb": self.disk_quota_gb,
                "tail_raw_stopped_by_quota": self.tail_raw_stopped_by_quota,
                "recent_1h_arbs": recent_count,
                "recent_1h_priced_net_usd": recent_net_sum,
                "updated_at_utc": datetime.now(timezone.utc).isoformat(),
            }

            temp_file = self.status_file.parent / f"status.json.tmp_{int(now_epoch * 1000)}"
            with open(temp_file, "w", encoding="utf-8") as f:
                json.dump(status_data, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp_file, self.status_file)


class FollowOrchestrator:
    """Coordinates chain head polling, concurrent fetching, strictly ordered analysis, and graceful shutdown."""

    def __init__(
        self,
        endpoints: List[str],
        out_dir: Path,
        per_endpoint_rps: float = 2.0,
        per_endpoint_concurrency: int = 3,
        lookback_blocks: int = 40,
        max_lag_blocks: int = 3000,
        tail_net_usd: float = 1.0,
        tail_context_blocks: int = 3,
        disk_quota_gb: float = 5.0,
        max_runtime_hours: float = 0.0,
        max_runtime_seconds: float = 0.0,
        max_blocks: int = 0,
        stop_event: Optional[threading.Event] = None,
        start_block_arg: str = "latest",
        usd_stables_arg: Optional[str] = None,
    ):
        self.out_dir = out_dir
        self.endpoints = endpoints
        self.per_endpoint_rps = per_endpoint_rps
        self.per_endpoint_concurrency = per_endpoint_concurrency
        self.lookback_blocks = lookback_blocks
        self.max_lag_blocks = max_lag_blocks
        self.tail_net_usd = tail_net_usd
        self.tail_context_blocks = tail_context_blocks
        self.disk_quota_gb = disk_quota_gb
        self.max_runtime_hours = max_runtime_hours
        self.max_runtime_seconds = max_runtime_seconds
        self.max_blocks = max_blocks
        self.start_block_arg = start_block_arg

        if max_runtime_seconds > 0:
            self.effective_max_runtime_seconds = max_runtime_seconds
        elif max_runtime_hours > 0:
            self.effective_max_runtime_seconds = max_runtime_hours * 3600.0
        else:
            self.effective_max_runtime_seconds = 0.0

        self.endpoint_mgr = EndpointManager(
            urls=endpoints,
            per_endpoint_rps=per_endpoint_rps,
            per_endpoint_concurrency=per_endpoint_concurrency,
        )
        self.price_tracker = BnbPriceTracker(window_size=2000)
        self.ring_buffer = LookbackRingBuffer(lookback_blocks=lookback_blocks)
        self.output_mgr = OutputManager(
            out_dir=out_dir,
            disk_quota_gb=disk_quota_gb,
            tail_net_usd=tail_net_usd,
            tail_context_blocks=tail_context_blocks,
        )

        if usd_stables_arg:
            self.stables_list = [
                _clean_address(s) for s in usd_stables_arg.split(",") if _clean_address(s)
            ]
        else:
            self.stables_list = list(DEFAULT_USD_STABLES)

        self.token_meta: Dict[str, Dict[str, Any]] = {}
        self.known_arb_entities: Set[str] = set()

        # Concurrency & Queues
        self.stop_event = stop_event if stop_event is not None else threading.Event()
        self.head_block = 0
        self.current_expected_block = 0
        self.processed_blocks_count = 0
        self.last_status_write_time = 0.0

        # Buffer of fetched blocks ready for sequential processing: bn -> (raw_item, endpoint, duration_ms)
        self.fetched_buffer: Dict[int, Tuple[Dict[str, Any], str, float]] = {}
        self.fetched_lock = threading.RLock()

        # In-flight block numbers
        self.in_flight_blocks: Set[int] = set()
        self.in_flight_lock = threading.RLock()

        # Fetch work queue
        total_concurrency = len(self.endpoints) * self.per_endpoint_concurrency
        self.max_in_flight_target = max(10, total_concurrency * 2)
        self.fetch_queue: queue.Queue[int] = queue.Queue(maxsize=self.max_in_flight_target * 2)

    def _find_highest_saved_block(self) -> int:
        """Scans out_dir/blocks/*.jsonl* to find highest processed block number."""
        max_bn = 0
        for p in self.output_mgr.blocks_dir.glob("blocks_*.jsonl*"):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if line:
                            data = json.loads(line)
                            bn = _to_int(data.get("block_number", 0))
                            if bn > max_bn:
                                max_bn = bn
            except Exception:
                pass
        return max_bn

    def init_environment(self) -> None:
        """Initializes stablecoin metadata and initial PancakeV2 price."""
        # 1. Token meta online check
        ep = self.endpoint_mgr.get_healthy_endpoint()
        if ep:
            try:
                self.token_meta = fetch_token_meta_online(ep.client, self.stables_list)
                meta_file = self.out_dir / "token_meta.json"
                with open(meta_file, "w", encoding="utf-8") as f:
                    json.dump(self.token_meta, f, indent=2)
            except Exception as e:
                sys.stderr.write(f"Warning: online token_meta query failed: {e}. Trying local/fallback.\n")
                self.token_meta, _ = load_token_meta_offline(
                    offline_from=None,
                    out_dir=self.out_dir,
                    stable_addresses=self.stables_list,
                )
        else:
            self.token_meta, _ = load_token_meta_offline(
                offline_from=None,
                out_dir=self.out_dir,
                stable_addresses=self.stables_list,
            )

        # 2. Query initial chain head
        head = self.poll_chain_head()
        if head > self.head_block:
            self.head_block = head

        # 3. Determine start block
        highest_saved = self._find_highest_saved_block()
        if highest_saved > 0 and self.start_block_arg == "latest":
            # Resume mode
            next_b = highest_saved + 1
            if self.head_block > 0 and (self.head_block - next_b) > self.max_lag_blocks:
                # Exceeded max lag, skip to head
                self.output_mgr.record_gap(
                    start_block=next_b,
                    end_block=self.head_block - 1,
                    reason="RESUME_MAX_LAG_EXCEEDED",
                    head_block=self.head_block,
                )
                self.current_expected_block = self.head_block
            else:
                self.current_expected_block = next_b
        elif self.start_block_arg == "latest":
            self.current_expected_block = self.head_block
        else:
            try:
                self.current_expected_block = int(self.start_block_arg)
            except ValueError:
                self.current_expected_block = self.head_block

        # 4. Single eth_call getReserves for initial BNB price
        if ep and self.current_expected_block > 0:
            try:
                init_price, src = query_pancake_v2_reserves_rpc(ep.client, self.current_expected_block)
                if init_price is not None:
                    self.price_tracker.set_fallback_price(init_price, src)
            except Exception as e:
                sys.stderr.write(f"Warning: initial PancakeV2 price check failed: {e}\n")

    def poll_chain_head(self) -> int:
        """Polls eth_blockNumber from next healthy endpoint."""
        ep = self.endpoint_mgr.get_healthy_endpoint()
        if not ep:
            return self.head_block

        try:
            res = ep.client.call("eth_blockNumber", [])
            bn = _to_int(res)
            if bn > self.head_block:
                self.head_block = bn
            return self.head_block
        except Exception as e:
            self.endpoint_mgr.record_failure(ep, str(e))
            return self.head_block

    def _fetch_block_worker(self, bn: int) -> None:
        """Worker task to fetch a single block + receipts with health tracking."""
        ep = self.endpoint_mgr.get_healthy_endpoint()
        if not ep:
            with self.in_flight_lock:
                self.in_flight_blocks.discard(bn)
            return

        t0 = time.time()
        # Acquire endpoint concurrency slot with timeout
        acquired = ep.semaphore.acquire(timeout=2.0)
        if not acquired:
            with self.in_flight_lock:
                self.in_flight_blocks.discard(bn)
            return

        try:
            res = fetch_block_and_receipts(ep.client, bn)
            latency_ms = (time.time() - t0) * 1000.0
            if res and res.get("block"):
                self.endpoint_mgr.record_success(ep, latency_ms)
                with self.fetched_lock:
                    self.fetched_buffer[bn] = (res, ep.url, latency_ms)
            else:
                self.endpoint_mgr.record_failure(ep, "Empty block or receipts returned")
        except Exception as e:
            self.endpoint_mgr.record_failure(ep, str(e))
        finally:
            ep.semaphore.release()
            with self.in_flight_lock:
                self.in_flight_blocks.discard(bn)

    def run(self) -> None:
        """Main follow loop with safe worker threads and timeouts."""
        self.init_environment()
        start_time = time.time()

        # Spawn daemon worker threads
        total_concurrency = len(self.endpoints) * self.per_endpoint_concurrency
        num_workers = max(4, total_concurrency)

        worker_threads: List[threading.Thread] = []

        def _worker_loop():
            while not self.stop_event.is_set():
                try:
                    bn = self.fetch_queue.get(timeout=0.2)
                except queue.Empty:
                    continue
                try:
                    self._fetch_block_worker(bn)
                except Exception as ex:
                    sys.stderr.write(f"Fetch block {bn} failed: {ex}\n")
                finally:
                    self.fetch_queue.task_done()

        for i in range(num_workers):
            wt = threading.Thread(target=_worker_loop, name=f"census-worker-{i}", daemon=True)
            wt.start()
            worker_threads.append(wt)

        # Spawn chain head poller daemon thread
        def _head_poll_loop():
            while not self.stop_event.wait(timeout=1.0):
                try:
                    head = self.poll_chain_head()
                    if head > self.head_block:
                        self.head_block = head
                except Exception:
                    pass

        head_thread = threading.Thread(target=_head_poll_loop, name="census-head-poll", daemon=True)
        head_thread.start()

        try:
            while not self.stop_event.is_set():
                now = time.time()

                # Check max runtime
                if self.effective_max_runtime_seconds > 0 and (now - start_time) >= self.effective_max_runtime_seconds:
                    break

                # Check max blocks
                if self.max_blocks > 0 and self.processed_blocks_count >= self.max_blocks:
                    break

                # 1. Check lag and handle gap skip if lag > max_lag_blocks
                if self.head_block > 0:
                    current_lag = max(0, self.head_block - self.current_expected_block)
                    if current_lag > self.max_lag_blocks:
                        skip_to = self.head_block
                        self.output_mgr.record_gap(
                            start_block=self.current_expected_block,
                            end_block=skip_to - 1,
                            reason="MAX_LAG_EXCEEDED",
                            head_block=self.head_block,
                        )
                        # Clear buffers below skip_to
                        with self.fetched_lock:
                            self.fetched_buffer = {
                                k: v for k, v in self.fetched_buffer.items() if k >= skip_to
                            }
                        with self.in_flight_lock:
                            self.in_flight_blocks = {
                                b for b in self.in_flight_blocks if b >= skip_to
                            }
                        self.ring_buffer.reset()
                        self.current_expected_block = skip_to

                # 2. Dispatch fetch tasks for pending blocks up to head_block
                with self.in_flight_lock, self.fetched_lock:
                    in_flight_count = len(self.in_flight_blocks)
                    buffer_count = len(self.fetched_buffer)
                    needed = self.max_in_flight_target - (in_flight_count + buffer_count)

                    if needed > 0 and self.head_block >= self.current_expected_block:
                        candidate_bn = self.current_expected_block
                        dispatched = 0
                        while (
                            candidate_bn <= self.head_block
                            and dispatched < needed
                        ):
                            if (
                                candidate_bn not in self.in_flight_blocks
                                and candidate_bn not in self.fetched_buffer
                            ):
                                try:
                                    self.fetch_queue.put_nowait(candidate_bn)
                                    self.in_flight_blocks.add(candidate_bn)
                                    dispatched += 1
                                except queue.Full:
                                    break
                            candidate_bn += 1

                # 3. Sequentially analyze ready blocks
                while not self.stop_event.is_set():
                    if self.max_blocks > 0 and self.processed_blocks_count >= self.max_blocks:
                        break

                    ready_item = None
                    with self.fetched_lock:
                        if self.current_expected_block in self.fetched_buffer:
                            ready_item = self.fetched_buffer.pop(self.current_expected_block)

                    if not ready_item:
                        break

                    raw_item, ep_url, duration_ms = ready_item
                    self._process_single_block(raw_item, ep_url, duration_ms)
                    self.current_expected_block += 1
                    self.processed_blocks_count += 1

                # 4. Periodic status write every 60s
                if now - self.last_status_write_time >= 60.0:
                    current_lag = max(0, self.head_block - self.current_expected_block)
                    self.output_mgr.write_status(
                        processed_blocks=self.processed_blocks_count,
                        current_lag=current_lag,
                        head_block=self.head_block,
                        last_processed_block=max(0, self.current_expected_block - 1),
                        endpoint_summary=self.endpoint_mgr.get_status_summary(),
                    )
                    self.last_status_write_time = now

                # Yield CPU
                time.sleep(0.05)

        finally:
            # Signal termination
            self.stop_event.set()

            # Join all threads with strict timeout
            head_thread.join(timeout=1.0)
            for wt in worker_threads:
                wt.join(timeout=1.0)

            # Finalize: write final status and seal hourly files
            current_lag = max(0, self.head_block - self.current_expected_block)
            self.output_mgr.write_status(
                processed_blocks=self.processed_blocks_count,
                current_lag=current_lag,
                head_block=self.head_block,
                last_processed_block=max(0, self.current_expected_block - 1),
                endpoint_summary=self.endpoint_mgr.get_status_summary(),
            )
            self.output_mgr.seal_current_hourly_files()

    def _process_single_block(
        self,
        raw_item: Dict[str, Any],
        ep_url: str,
        duration_ms: float,
    ) -> None:
        """Executes inline analysis, rolling price update, trigger resolution, and persistence."""
        block = raw_item.get("block", {})
        receipts = raw_item.get("receipts", [])

        # 1. Update rolling BNB/USD price from block Sync logs
        self.price_tracker.update_from_receipts(receipts)
        bnb_price = self.price_tracker.get_price()

        # 2. Perform block analysis (Pass 1)
        b_analysis = analyze_block(
            block=block,
            receipts=receipts,
            bnb_usd_price=bnb_price,
            priced_tokens={},
            token_meta=self.token_meta,
            known_arb_entities=self.known_arb_entities,
        )

        # Update known arb entities
        new_entity_found = False
        for a in b_analysis.arbs:
            if a.arb_entity not in self.known_arb_entities:
                self.known_arb_entities.add(a.arb_entity)
                new_entity_found = True
            if a.tx_to and a.tx_to not in self.known_arb_entities:
                self.known_arb_entities.add(a.tx_to)
                new_entity_found = True

        # Pass 2: If new entities discovered, re-check failed txs in this block
        if new_entity_found:
            b_analysis = analyze_block(
                block=block,
                receipts=receipts,
                bnb_usd_price=bnb_price,
                priced_tokens={},
                token_meta=self.token_meta,
                known_arb_entities=self.known_arb_entities,
            )

        # 3. Resolve triggers using LookbackRingBuffer
        self.ring_buffer.resolve_triggers(b_analysis, raw_item)

        # 4. Output persistence
        head_lag = max(0, self.head_block - b_analysis.block_number)
        self.output_mgr.write_block_and_arbs(
            analysis=b_analysis,
            raw_block_item=raw_item,
            fetch_endpoint=ep_url,
            fetch_duration_ms=duration_ms,
            head_lag_blocks=head_lag,
        )


def main():
    parser = argparse.ArgumentParser(
        description="BSC Block Census Follow: Continuous Streaming Census"
    )
    parser.add_argument(
        "--endpoints",
        type=str,
        required=True,
        help="Comma-separated public RPC endpoints",
    )
    parser.add_argument(
        "--out-dir",
        type=str,
        required=True,
        help="Directory to store streaming results",
    )
    parser.add_argument(
        "--per-endpoint-rps",
        type=float,
        default=2.0,
        help="Rate limit per endpoint in requests per second (default: 2.0)",
    )
    parser.add_argument(
        "--per-endpoint-concurrency",
        type=int,
        default=3,
        help="Max concurrent connections per endpoint (default: 3)",
    )
    parser.add_argument(
        "--lookback-blocks",
        type=int,
        default=40,
        help="Lookback blocks for cross-block triggers (default: 40)",
    )
    parser.add_argument(
        "--max-lag-blocks",
        type=int,
        default=3000,
        help="Max tolerable lag behind chain head before skipping (default: 3000)",
    )
    parser.add_argument(
        "--tail-net-usd",
        type=float,
        default=1.0,
        help="Threshold net USD profit for tail event raw dump (default: 1.0)",
    )
    parser.add_argument(
        "--tail-context-blocks",
        type=int,
        default=3,
        help="Number of context blocks prior to tail event to save (default: 3)",
    )
    parser.add_argument(
        "--disk-quota-gb",
        type=float,
        default=5.0,
        help="Disk quota in GB before stopping tail raw writes (default: 5.0)",
    )
    parser.add_argument(
        "--max-runtime-hours",
        type=float,
        default=0.0,
        help="Max runtime in hours, 0 for infinite (default: 0.0)",
    )
    parser.add_argument(
        "--max-runtime-seconds",
        type=float,
        default=0.0,
        help="Max runtime in seconds, 0 for infinite (default: 0.0)",
    )
    parser.add_argument(
        "--max-blocks",
        type=int,
        default=0,
        help="Max blocks to process before exiting, 0 for infinite (default: 0)",
    )
    parser.add_argument(
        "--start-block",
        type=str,
        default="latest",
        help="Start block: 'latest' or integer block height (default: latest)",
    )

    args = parser.parse_args()

    endpoint_list = [u.strip() for u in args.endpoints.split(",") if u.strip()]
    if not endpoint_list:
        parser.error("At least one endpoint must be provided via --endpoints")

    out_path = Path(args.out_dir).resolve()
    out_path.mkdir(parents=True, exist_ok=True)

    orchestrator = FollowOrchestrator(
        endpoints=endpoint_list,
        out_dir=out_path,
        per_endpoint_rps=args.per_endpoint_rps,
        per_endpoint_concurrency=args.per_endpoint_concurrency,
        lookback_blocks=args.lookback_blocks,
        max_lag_blocks=args.max_lag_blocks,
        tail_net_usd=args.tail_net_usd,
        tail_context_blocks=args.tail_context_blocks,
        disk_quota_gb=args.disk_quota_gb,
        max_runtime_hours=args.max_runtime_hours,
        max_runtime_seconds=args.max_runtime_seconds,
        max_blocks=args.max_blocks,
        start_block_arg=args.start_block,
    )

    # Setup signal handlers for graceful shutdown
    def _sig_handler(signum, frame):
        orchestrator.stop_event.set()

    signal.signal(signal.SIGINT, _sig_handler)
    signal.signal(signal.SIGTERM, _sig_handler)

    orchestrator.run()

    import resource
    max_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    peak_mb = round(max_rss / (1024 * 1024), 2) if sys.platform == "darwin" else round(max_rss / 1024, 2)
    print(f"\n[SUMMARY] Finished streaming census. Processed {orchestrator.processed_blocks_count} blocks.")
    print(f"[SUMMARY] Peak Memory: {peak_mb} MB (ru_maxrss: {max_rss})")


if __name__ == "__main__":
    main()
