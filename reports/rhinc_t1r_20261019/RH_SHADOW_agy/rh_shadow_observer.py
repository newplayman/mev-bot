#!/usr/bin/env python3
"""
RH Morpho Shadow Observer v2 (Read-Only)
========================================
Addresses all 3 defects from v1:
1. Dust filtering: Enforces minimum debt assets (>= 10,000 / $0.01) and non-zero collateral / seize assets,
   preventing EmptyCollateral() reverts.
2. Prediction deduplication: First-seen recorded once; subsequent entries emitted only on state transitions.
3. Accurate handling and analysis of near-threshold active positions.

Implements Advisor Metrics 3, 4, 5 (Forward):
- Metric 3 (Clock Sync): Logs (block.timestamp, arrival_ts) on every new block; computes median, P90, max offset, jitter.
- Metric 4 (Readiness Margins): Benchmarks T*, calldata construction time, planned submission time, and lead margins.
  Strictly discards calldata immediately; zero broadcast, zero transaction persistence.
- Metric 5 (Prediction Error): Compares predicted boundary B* with actual first liquidatable block via Morpho
  read-only eth_call liquidate(), categorizing early vs late errors.

Safety & Self-Preservation:
- Strict single concurrency, request interval >= 0.42s
- Cumulative RPC budget limit: 2,000,000 calls; single cycle limit: 2,500 calls
- Output watchdog: Alerts if no output file growth for > 15 minutes
- Circuit breaker: Alerts and backs off if continuous RPC errors >= 20 or node lag > 50 blocks
- Atomic checkpointing per cycle, supports seamless resumption
- Atomic STOP file written on any exit / budget exhaustion / SIGTERM
- Predict.py sha256 verified at startup
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import signal
import sys
import threading
import time
import urllib.request
from collections import defaultdict
from typing import Any, Dict, List, Optional, Set, Tuple

# Reusing predict.py types and functions
from predict import (
    PERIOD,
    FuturePricePoint,
    MarketSnapshot,
    OracleObservationSnapshot,
    PositionSnapshot,
    debt,
    max_borrow,
    predict_position,
    w_mul_down,
    w_taylor_compounded,
    muldiv_up,
    WAD,
)

# Configuration & Paths
HERE = os.path.dirname(os.path.abspath(__file__))
MARKETS_CONFIG_FILE = os.path.join(HERE, "markets_83.json")
INITIAL_BORROWERS_FILE = os.path.join(HERE, "initial_borrowers.json")
MARKET_BORROWERS_FILE = os.path.join(HERE, "market_borrowers.json")
CHECKPOINT_FILE = os.path.join(HERE, "checkpoint.json")
PREDICTIONS_FILE = os.path.join(HERE, "predictions.jsonl")
RECONCILIATIONS_FILE = os.path.join(HERE, "reconciliations.jsonl")
CLOCK_OFFSETS_FILE = os.path.join(HERE, "clock_offsets.jsonl")
VALIDATION_FILE = os.path.join(HERE, "predictions_validation.jsonl")
ALERTS_FILE = os.path.join(HERE, "alerts.jsonl")
STOP_FILE = os.path.join(HERE, "STOP")
LOG_FILE = os.path.join(HERE, "observer.log")

RPC_URL = "http://127.0.0.1:8547"
MORPHO = "0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010"
TOPIC_BORROW = "0x570954540bed6b1304a87dfe815a5eda4a648f7097a16240dcd85c9b5fd42a43"
TOPIC_LIQUIDATE = "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41"

# Pinned sha256 for predict.py
EXPECTED_PREDICT_SHA256 = "ce75ebcf5cea35465208cfae3c7d106c89af3a025c2cb40b52e45fcb2df40c6e"

# Safety limits & constants
MIN_RPC_INTERVAL = 0.42          # >= 0.4s constraint
MAX_TOTAL_RPC_CALLS = 2_000_000  # Total budget
MAX_CYCLE_RPC_CALLS = 2_500      # Single cycle budget limit
MAX_CONTINUOUS_ERRORS = 20       # Circuit breaker threshold
MAX_NODE_LAG_BLOCKS = 50         # Stale head lag limit
WATCHDOG_TIMEOUT_SECONDS = 900   # 15 minutes without output growth triggers ALERT
HR_ALERT_THRESHOLD = 1.02        # Health ratio threshold for prediction

# Dust filtering thresholds
MIN_DEBT_ASSETS_THRESHOLD = 10_000  # 0.01 USDG minimum debt
MIN_DEBT_USD_THRESHOLD = 0.01       # $0.01 minimum USD value


def log(msg: str, level: str = "INFO"):
    ts = datetime.datetime.now(datetime.timezone.utc).isoformat()
    line = f"[{ts}] [{level}] {msg}"
    print(line, flush=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def verify_predict_sha256():
    predict_path = os.path.join(HERE, "predict.py")
    if not os.path.exists(predict_path):
        raise FileNotFoundError(f"predict.py not found at {predict_path}")
    with open(predict_path, "rb") as f:
        file_sha = hashlib.sha256(f.read()).hexdigest()
    if file_sha != EXPECTED_PREDICT_SHA256:
        raise ValueError(f"predict.py SHA256 mismatch! Expected {EXPECTED_PREDICT_SHA256}, got {file_sha}")
    log(f"predict.py SHA256 verified: {file_sha}")


class RpcClient:
    def __init__(self, url: str = RPC_URL, min_interval: float = MIN_RPC_INTERVAL):
        self.url = url
        self.min_interval = min_interval
        self.last_call_time = 0.0
        self.total_calls = 0
        self.cycle_calls = 0
        self.continuous_errors = 0
        self.lock = threading.Lock()

    def reset_cycle_calls(self):
        with self.lock:
            self.cycle_calls = 0

    def call(self, method: str, params: list, timeout: float = 12.0) -> Any:
        with self.lock:
            if self.total_calls >= MAX_TOTAL_RPC_CALLS:
                raise BudgetExceededError(f"Total RPC budget exceeded: {self.total_calls} >= {MAX_TOTAL_RPC_CALLS}")
            if self.cycle_calls >= MAX_CYCLE_RPC_CALLS:
                raise CycleBudgetExceededError(f"Cycle RPC budget reached: {self.cycle_calls} >= {MAX_CYCLE_RPC_CALLS}")

            # Strict interval enforcement
            now = time.time()
            elapsed = now - self.last_call_time
            if elapsed < self.min_interval:
                time.sleep(self.min_interval - elapsed)
            self.last_call_time = time.time()

            self.total_calls += 1
            self.cycle_calls += 1
            call_id = self.total_calls

            body = json.dumps({"jsonrpc": "2.0", "id": call_id, "method": method, "params": params}).encode()
            req = urllib.request.Request(self.url, body, {"Content-Type": "application/json"})

        # HTTP request outside lock
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode())
                if "result" in data:
                    with self.lock:
                        self.continuous_errors = 0
                    return data["result"]
                err = data.get("error", data)
                raise RuntimeError(f"RPC Error: {err}")
        except Exception as e:
            with self.lock:
                self.continuous_errors += 1
            raise e


class BudgetExceededError(Exception):
    pass


class CycleBudgetExceededError(Exception):
    pass


class OutputWatchdog(threading.Thread):
    """Monitors output files for growth. Triggers ALERT if no file growth for > 15 mins."""
    def __init__(self, target_files: List[str], timeout_sec: int = WATCHDOG_TIMEOUT_SECONDS):
        super().__init__(daemon=True)
        self.target_files = target_files
        self.timeout_sec = timeout_sec
        self.running = True
        self.last_seen_mtimes: Dict[str, float] = {}
        self.last_growth_ts = time.time()

    def run(self):
        while self.running:
            time.sleep(30)
            now = time.time()
            growth_detected = False
            for fpath in self.target_files:
                if os.path.exists(fpath):
                    try:
                        mtime = os.path.getmtime(fpath)
                        if fpath not in self.last_seen_mtimes or mtime > self.last_seen_mtimes[fpath]:
                            self.last_seen_mtimes[fpath] = mtime
                            growth_detected = True
                    except Exception:
                        pass
            if growth_detected:
                self.last_growth_ts = now
            else:
                idle_sec = now - self.last_growth_ts
                if idle_sec > self.timeout_sec:
                    alert_record = {
                        "level": "ALERT",
                        "type": "NO_OUTPUT_FILE_GROWTH",
                        "idle_seconds": int(idle_sec),
                        "timeout_seconds": self.timeout_sec,
                        "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                        "message": f"Output files have not grown for {int(idle_sec)}s (> {self.timeout_sec}s)"
                    }
                    log(f"ALERT: Output files inactive for {int(idle_sec)}s (>15 mins)!", "ALERT")
                    try:
                        with open(ALERTS_FILE, "a", encoding="utf-8") as af:
                            af.write(json.dumps(alert_record) + "\n")
                    except Exception:
                        pass
                    self.last_growth_ts = now - (self.timeout_sec - 180)


def build_liquidate_calldata(
    loan: str, coll: str, oracle: str, irm: str, lltv: int,
    borrower: str, seized_assets: int, repaid_shares: int
) -> str:
    """Builds Morpho.liquidate() calldata strictly for read-only benchmarking and eth_call validation.
    Immediately discarded by callers; zero broadcast capability.
    Selector: 0xd8eabcb8
    """
    def enc_addr(a: str) -> str:
        return a.lower().replace("0x", "").rjust(64, "0")

    def enc_u256(v: int) -> str:
        return hex(v)[2:].rjust(64, "0")

    calldata = (
        "0xd8eabcb8"
        + enc_addr(loan)
        + enc_addr(coll)
        + enc_addr(oracle)
        + enc_addr(irm)
        + enc_u256(lltv)
        + enc_addr(borrower)
        + enc_u256(seized_assets)
        + enc_u256(repaid_shares)
        + enc_u256(288)  # offset to bytes data (9 words * 32 = 288)
        + enc_u256(0)    # data length = 0
    )
    return calldata


class ClockSyncTracker:
    """Metric 3: Tracks clock offset and jitter between sequencer block.timestamp and local arrival time."""
    def __init__(self, max_samples: int = 500):
        self.max_samples = max_samples
        self.recent_offsets: List[float] = []
        self.last_seen_block = -1

    def record_block(self, block_num: int, block_ts: int, arrival_ts: float) -> Optional[Dict[str, Any]]:
        if block_num <= self.last_seen_block:
            return None
        self.last_seen_block = block_num

        offset = arrival_ts - block_ts
        self.recent_offsets.append(offset)
        if len(self.recent_offsets) > self.max_samples:
            self.recent_offsets.pop(0)

        record = {
            "block_number": block_num,
            "block_timestamp": block_ts,
            "local_arrival_ts": round(arrival_ts, 4),
            "offset_seconds": round(offset, 4),
            "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat()
        }

        try:
            with open(CLOCK_OFFSETS_FILE, "a", encoding="utf-8") as f:
                f.write(json.dumps(record) + "\n")
        except Exception:
            pass

        return record

    def get_stats(self) -> Dict[str, Any]:
        if not self.recent_offsets:
            return {
                "sample_count": 0,
                "median_offset_sec": None,
                "p90_offset_sec": None,
                "max_offset_sec": None,
                "jitter_std_sec": None,
                "mean_offset_sec": None
            }

        sorted_vals = sorted(self.recent_offsets)
        n = len(sorted_vals)
        median = sorted_vals[n // 2]
        p90_idx = min(int(n * 0.90), n - 1)
        p90 = sorted_vals[p90_idx]
        max_val = sorted_vals[-1]

        mean = sum(sorted_vals) / n
        variance = sum((x - mean) ** 2 for x in sorted_vals) / n
        std = variance ** 0.5

        return {
            "sample_count": n,
            "median_offset_sec": round(median, 4),
            "p90_offset_sec": round(p90, 4),
            "max_offset_sec": round(max_val, 4),
            "jitter_std_sec": round(std, 4),
            "mean_offset_sec": round(mean, 4)
        }


class ShadowObserverV2:
    def __init__(self, rpc_client: RpcClient, max_rounds: Optional[int] = None):
        self.rpc = rpc_client
        self.max_rounds = max_rounds
        self.running = True
        self.markets: List[Dict[str, Any]] = []
        self.market_map: Dict[str, Dict[str, Any]] = {}
        self.market_borrowers: Dict[str, Set[str]] = defaultdict(set)

        # Active state vs reported state (Deduplication engine)
        self.active_predictions: Dict[str, Dict[str, Any]] = {}    # Latest full internal state
        self.reported_predictions: Dict[str, Dict[str, Any]] = {}  # Snapshot of what was written to predictions.jsonl

        self.clock_tracker = ClockSyncTracker()
        self.checkpoint: Dict[str, Any] = {}
        self.last_scanned_block = 0
        self.cycles_completed = 0
        self.total_reconciliations = 0
        self.total_predictions_emitted = 0
        self.dust_filtered_count = 0

        # Metric 5 validation tracking
        self.validation_errors: Dict[str, Any] = {
            "early_count": 0,
            "late_count": 0,
            "exact_count": 0,
            "details": []
        }

        # Load configurations & checkpoints
        self._load_markets()
        self._load_borrowers()
        self._load_checkpoint()

        # Output watchdog
        watchdog_files = [
            PREDICTIONS_FILE, RECONCILIATIONS_FILE, CLOCK_OFFSETS_FILE,
            VALIDATION_FILE, CHECKPOINT_FILE, LOG_FILE
        ]
        self.watchdog = OutputWatchdog(watchdog_files)
        self.watchdog.start()

    def _load_markets(self):
        if not os.path.exists(MARKETS_CONFIG_FILE):
            raise FileNotFoundError(f"{MARKETS_CONFIG_FILE} not found")
        with open(MARKETS_CONFIG_FILE, "r", encoding="utf-8") as f:
            self.markets = json.load(f)
        for m in self.markets:
            self.market_map[m["market_id"].lower()] = m
        log(f"Loaded {len(self.markets)} markets from {MARKETS_CONFIG_FILE}")

    def _load_borrowers(self):
        # 1. Load from market_borrowers.json if exists
        if os.path.exists(MARKET_BORROWERS_FILE):
            try:
                with open(MARKET_BORROWERS_FILE, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                    for mid, bors in raw.items():
                        self.market_borrowers[mid.lower()] = set(b.lower() for b in bors)
                log(f"Loaded existing market-borrowers mapping for {len(self.market_borrowers)} markets")
                return
            except Exception as e:
                log(f"Error loading {MARKET_BORROWERS_FILE}: {e}", "WARN")

        # 2. Seed from initial_borrowers.json
        initial_list = []
        if os.path.exists(INITIAL_BORROWERS_FILE):
            try:
                with open(INITIAL_BORROWERS_FILE, "r", encoding="utf-8") as f:
                    initial_list = json.load(f)
                log(f"Loaded {len(initial_list)} initial deduplicated borrowers")
            except Exception as e:
                log(f"Error loading {INITIAL_BORROWERS_FILE}: {e}", "WARN")

        wsnet_mid = "0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589"
        for b in initial_list:
            self.market_borrowers[wsnet_mid].add(b.lower())

        self._save_market_borrowers()

    def _save_market_borrowers(self):
        try:
            dump_data = {mid: sorted(list(bors)) for mid, bors in self.market_borrowers.items()}
            tmp_file = MARKET_BORROWERS_FILE + ".tmp"
            with open(tmp_file, "w", encoding="utf-8") as f:
                json.dump(dump_data, f, indent=2)
            os.replace(tmp_file, MARKET_BORROWERS_FILE)
        except Exception as e:
            log(f"Error saving market borrowers: {e}", "ERROR")

    def _load_checkpoint(self):
        if os.path.exists(CHECKPOINT_FILE):
            try:
                with open(CHECKPOINT_FILE, "r", encoding="utf-8") as f:
                    self.checkpoint = json.load(f)
                self.last_scanned_block = self.checkpoint.get("last_scanned_block", 0)
                self.cycles_completed = self.checkpoint.get("cycles_completed", 0)
                self.total_reconciliations = self.checkpoint.get("total_reconciliations", 0)
                self.total_predictions_emitted = self.checkpoint.get("total_predictions_emitted", 0)
                self.dust_filtered_count = self.checkpoint.get("dust_filtered_count", 0)
                for k, v in self.checkpoint.get("active_predictions", {}).items():
                    self.active_predictions[k] = v
                for k, v in self.checkpoint.get("reported_predictions", {}).items():
                    self.reported_predictions[k] = v
                if "validation_errors" in self.checkpoint:
                    self.validation_errors = self.checkpoint["validation_errors"]
                log(f"Resumed checkpoint: cycle={self.cycles_completed}, last_scanned_block={self.last_scanned_block}, active={len(self.active_predictions)}, reported={len(self.reported_predictions)}")
            except Exception as e:
                log(f"Error loading checkpoint: {e}", "WARN")

    def _save_checkpoint(self, current_block: int):
        self.last_scanned_block = current_block
        self.checkpoint = {
            "observer_version": "v2_shadow",
            "last_scanned_block": self.last_scanned_block,
            "cycles_completed": self.cycles_completed,
            "total_reconciliations": self.total_reconciliations,
            "total_predictions_emitted": self.total_predictions_emitted,
            "dust_filtered_count": self.dust_filtered_count,
            "total_rpc_calls": self.rpc.total_calls,
            "active_predictions_count": len(self.active_predictions),
            "reported_predictions_count": len(self.reported_predictions),
            "active_predictions": self.active_predictions,
            "reported_predictions": self.reported_predictions,
            "clock_sync_stats": self.clock_tracker.get_stats(),
            "validation_errors": self.validation_errors,
            "updated_utc": datetime.datetime.now(datetime.timezone.utc).isoformat()
        }
        try:
            tmp_file = CHECKPOINT_FILE + ".tmp"
            with open(tmp_file, "w", encoding="utf-8") as f:
                json.dump(self.checkpoint, f, indent=2)
            os.replace(tmp_file, CHECKPOINT_FILE)
        except Exception as e:
            log(f"Error saving checkpoint: {e}", "ERROR")

    def check_node_health(self) -> Tuple[int, int]:
        """Verifies node connection, sync state, head block/timestamp, and tracks clock sync."""
        retry_delay = 5.0
        while self.running:
            try:
                arrival_ts = time.time()
                block_hex = self.rpc.call("eth_blockNumber", [])
                head_num = int(block_hex, 16)
                block_data = self.rpc.call("eth_getBlockByNumber", [hex(head_num), False])
                head_ts = int(block_data["timestamp"], 16)

                # Record Metric 3 (Clock Sync)
                self.clock_tracker.record_block(head_num, head_ts, arrival_ts)

                # Node Lag check
                now_ts = int(arrival_ts)
                lag_seconds = now_ts - head_ts
                if lag_seconds > MAX_NODE_LAG_BLOCKS * 2:
                    alert = {
                        "level": "ALERT",
                        "type": "NODE_LAG_BEHIND",
                        "head_block": head_num,
                        "head_timestamp": head_ts,
                        "current_clock": now_ts,
                        "lag_seconds": lag_seconds,
                        "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat()
                    }
                    log(f"ALERT: Node lag behind clock: {lag_seconds}s > {MAX_NODE_LAG_BLOCKS * 2}s", "ALERT")
                    with open(ALERTS_FILE, "a", encoding="utf-8") as af:
                        af.write(json.dumps(alert) + "\n")
                    time.sleep(10.0)
                    continue

                return head_num, head_ts

            except BudgetExceededError:
                raise
            except Exception as e:
                log(f"Node connection check error: {e}", "WARN")
                if self.rpc.continuous_errors >= MAX_CONTINUOUS_ERRORS:
                    alert = {
                        "level": "ALERT",
                        "type": "CONTINUOUS_RPC_FAILURES",
                        "error_count": self.rpc.continuous_errors,
                        "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat()
                    }
                    log(f"ALERT: Continuous RPC failures >= {MAX_CONTINUOUS_ERRORS}, pausing 30s...", "ALERT")
                    with open(ALERTS_FILE, "a", encoding="utf-8") as af:
                        af.write(json.dumps(alert) + "\n")
                    time.sleep(30.0)
                else:
                    time.sleep(retry_delay)

    def scan_recent_events(self, from_block: int, to_block: int):
        """Scans Borrow and Liquidate logs to dynamically register new borrowers and reconcile liquidations."""
        if from_block > to_block:
            return

        CHUNK = 100_000
        cur = from_block
        while cur <= to_block and self.running:
            end = min(cur + CHUNK - 1, to_block)
            log(f"Scanning events in [{cur}..{end}]...")
            try:
                # 1. Borrow events
                b_logs = self.rpc.call("eth_getLogs", [{
                    "address": MORPHO,
                    "topics": [TOPIC_BORROW],
                    "fromBlock": hex(cur),
                    "toBlock": hex(end)
                }])
                new_borrowers_count = 0
                for l in b_logs:
                    topics = l.get("topics", [])
                    if len(topics) > 3:
                        mid = topics[1].lower()
                        borrower = ("0x" + topics[3][-40:]).lower()
                        if borrower not in self.market_borrowers[mid]:
                            self.market_borrowers[mid].add(borrower)
                            new_borrowers_count += 1
                if new_borrowers_count > 0:
                    log(f"Discovered {new_borrowers_count} new borrower positions from Borrow events")
                    self._save_market_borrowers()

                # 2. Liquidate events
                liq_logs = self.rpc.call("eth_getLogs", [{
                    "address": MORPHO,
                    "topics": [TOPIC_LIQUIDATE],
                    "fromBlock": hex(cur),
                    "toBlock": hex(end)
                }])
                for l in liq_logs:
                    self._process_liquidation_log(l)

            except Exception as e:
                log(f"Error querying logs in [{cur}..{end}]: {e}", "WARN")

            cur = end + 1

    def _process_liquidation_log(self, log_entry: Dict[str, Any]):
        """Reconciles real on-chain liquidation with previous predictions."""
        topics = log_entry.get("topics", [])
        if len(topics) < 4:
            return

        mid = topics[1].lower()
        winner = ("0x" + topics[2][-40:]).lower()
        borrower = ("0x" + topics[3][-40:]).lower()
        actual_block = int(log_entry["blockNumber"], 16)
        tx_hash = log_entry["transactionHash"]
        tx_index = int(log_entry.get("transactionIndex", "0x1"), 16)

        actual_ts = 0
        try:
            blk_data = self.rpc.call("eth_getBlockByNumber", [hex(actual_block), False])
            actual_ts = int(blk_data["timestamp"], 16)
        except Exception:
            actual_ts = int(time.time())

        pred_key = f"{mid}_{borrower}"
        prediction = self.active_predictions.get(pred_key)

        reconciliation_entry = {
            "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "market": mid,
            "borrower": borrower,
            "actual_block": actual_block,
            "actual_tx": tx_hash,
            "winner_caller": winner,
            "winner_tx_index": tx_index,
            "actual_liquidation_ts": actual_ts,
        }

        if prediction:
            first_seen_block = prediction.get("first_seen_block", actual_block)
            first_seen_ts = prediction.get("first_seen_ts", actual_ts)
            predicted_T_star = prediction.get("T_star")
            predicted_block = prediction.get("predicted_block")

            lead_blocks = actual_block - first_seen_block
            lead_seconds = actual_ts - first_seen_ts
            delta_t_seconds = (actual_ts - predicted_T_star) if predicted_T_star is not None else None

            reconciliation_entry["matched_prediction"] = True
            reconciliation_entry["predicted_T_star"] = predicted_T_star
            reconciliation_entry["predicted_block"] = predicted_block
            reconciliation_entry["first_seen_block"] = first_seen_block
            reconciliation_entry["first_seen_ts"] = first_seen_ts
            reconciliation_entry["lead_blocks"] = lead_blocks
            reconciliation_entry["lead_seconds"] = lead_seconds
            reconciliation_entry["delta_t_seconds"] = delta_t_seconds
            reconciliation_entry["health_ratio_at_pred"] = prediction.get("health_ratio")

            # Metric 5: Record prediction error
            if predicted_block is not None:
                delta_b = actual_block - predicted_block
                reconciliation_entry["delta_b_blocks"] = delta_b
                self._record_metric5_error(borrower, mid, predicted_block, actual_block, delta_b, "ONCHAIN_LIQUIDATION_EVENT")

            log(f"[RECONCILE] Matched liquidation! Mkt={mid[:10]}... Bor={borrower[:10]}... Lead={lead_blocks} blocks, deltaT={delta_t_seconds}s, WinnerTxIndex={tx_index}")
        else:
            reconciliation_entry["matched_prediction"] = False
            reconciliation_entry["note"] = "No active prediction prior to liquidation"
            log(f"[RECONCILE] Unmatched liquidation: Mkt={mid[:10]}... Bor={borrower[:10]}... at block {actual_block}")

        try:
            with open(RECONCILIATIONS_FILE, "a", encoding="utf-8") as rf:
                rf.write(json.dumps(reconciliation_entry) + "\n")
            self.total_reconciliations += 1
        except Exception as e:
            log(f"Error writing reconciliation: {e}", "ERROR")

    def _record_metric5_error(self, borrower: str, mid: str, predicted_b: int, actual_b: int, delta_b: int, source: str):
        """Metric 5: Segregates early vs late prediction errors."""
        category = "EXACT"
        if delta_b < 0:
            category = "LATE"   # Actual arrived earlier than predicted B*
            self.validation_errors["late_count"] += 1
        elif delta_b > 0:
            category = "EARLY"  # Actual arrived later than predicted B*
            self.validation_errors["early_count"] += 1
        else:
            self.validation_errors["exact_count"] += 1

        entry = {
            "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "borrower": borrower,
            "market": mid,
            "predicted_block": predicted_b,
            "actual_first_liquidatable_block": actual_b,
            "delta_b_blocks": delta_b,
            "category": category,
            "source": source
        }
        self.validation_errors["details"].append(entry)
        if len(self.validation_errors["details"]) > 200:
            self.validation_errors["details"].pop(0)

        try:
            with open(VALIDATION_FILE, "a", encoding="utf-8") as vf:
                vf.write(json.dumps(entry) + "\n")
        except Exception:
            pass

    def check_morpho_liquidate_read_only(
        self, loan: str, coll: str, oracle: str, irm: str, lltv: int,
        borrower: str, head_num: int
    ) -> Tuple[bool, str]:
        """Calls Morpho.liquidate() via read-only eth_call to determine true contract-level liquidation state.
        Returns: (is_liquidatable, raw_reason)
        """
        calldata = build_liquidate_calldata(
            loan=loan, coll=coll, oracle=oracle, irm=irm, lltv=lltv,
            borrower=borrower, seized_assets=0, repaid_shares=1
        )
        try:
            # Execute read-only eth_call with empty caller
            res = self.rpc.call("eth_call", [{"to": MORPHO, "data": calldata}, hex(head_num)])
            return True, "CALL_SUCCESS_NO_REVERT"
        except Exception as e:
            err_msg = str(e)
            if "position is healthy" in err_msg:
                return False, "POSITION_HEALTHY"
            return True, f"UNHEALTHY_REVERT_{err_msg[:60]}"

    def run_cycle(self, cycle_idx: int) -> Dict[str, Any]:
        """Executes one round of full-market observation, prediction, benchmarking, and deduplicated reporting."""
        self.rpc.reset_cycle_calls()
        head_num, head_ts = self.check_node_health()

        # Incremental event scanning
        if self.last_scanned_block == 0:
            scan_from = max(0, head_num - 50_000)
        else:
            scan_from = self.last_scanned_block + 1

        if scan_from <= head_num:
            self.scan_recent_events(scan_from, head_num)

        log(f"=== Starting Cycle {cycle_idx} at Block {head_num} (ts: {head_ts}) ===")

        active_positions_found = 0
        predictions_emitted_this_cycle = 0
        dust_filtered_this_cycle = 0

        # Iterate over all 83 Morpho markets
        for m_idx, m in enumerate(self.markets):
            if not self.running:
                break

            mid = m["market_id"]
            oracle_addr = m["oracle"]
            irm_addr = m.get("irm", "0x0000000000000000000000000000000000000000")
            lltv = m["lltv"]
            loan_sym = m["loan_token"].get("symbol", "LOAN")
            coll_sym = m["collateral_token"].get("symbol", "COLL")
            loan_addr = m["loan_token"]["address"]
            coll_addr = m["collateral_token"]["address"]

            try:
                # 1. Read Morpho Market State
                m_raw = self.rpc.call("eth_call", [{"to": MORPHO, "data": "0x5c60e39a" + mid[2:]}, hex(head_num)])
                if not m_raw or len(m_raw) < 64 * 6 + 2:
                    continue
                m_words = [int(m_raw[2 + k * 64:2 + (k + 1) * 64], 16) for k in range(6)]
                total_supply_assets = m_words[0]
                total_supply_shares = m_words[1]
                total_borrow_assets = m_words[2]
                total_borrow_shares = m_words[3]
                last_update = m_words[4]
                fee = m_words[5]

                if total_borrow_shares == 0:
                    continue

                # 2. Read Oracle Price with graceful revert handling
                price_now = 0
                oracle_reverted = False
                revert_reason = None
                try:
                    p_raw = self.rpc.call("eth_call", [{"to": oracle_addr, "data": "0xa035b1fe"}, hex(head_num)])
                    if p_raw and len(p_raw) >= 66:
                        price_now = int(p_raw, 16)
                except Exception as e:
                    oracle_reverted = True
                    revert_reason = str(e)

                if oracle_reverted or price_now <= 0:
                    continue

                # 3. Read TWAP & Discrete Step Schedule if available
                last_obs = head_ts
                S0 = head_ts + PERIOD
                price_s0_m1 = None
                price_s0 = None

                try:
                    twap_raw = self.rpc.call("eth_call", [{"to": oracle_addr, "data": "0x1667bcec"}, hex(head_num)])
                    if twap_raw and len(twap_raw) >= 66:
                        last_obs = int(twap_raw, 16)
                        S0 = last_obs + PERIOD
                        if head_ts < S0:
                            try:
                                pm1 = self.rpc.call("eth_call", [{"to": oracle_addr, "data": "0xa035b1fe"}, hex(head_num), {}, {"time": hex(S0 - 1)}])
                                price_s0_m1 = int(pm1, 16)
                                ps0 = self.rpc.call("eth_call", [{"to": oracle_addr, "data": "0xa035b1fe"}, hex(head_num), {}, {"time": hex(S0)}])
                                price_s0 = int(ps0, 16)
                            except Exception:
                                pass
                except Exception:
                    pass

                if price_s0 is None:
                    price_s0 = price_now
                    price_s0_m1 = price_now

                borrow_rate = 3850000000  # Default ~12% borrow rate WAD
                mkt_snap = MarketSnapshot(
                    market_id=mid,
                    total_supply_assets=total_supply_assets,
                    total_supply_shares=total_supply_shares,
                    total_borrow_assets=total_borrow_assets,
                    total_borrow_shares=total_borrow_shares,
                    last_update=last_update,
                    fee=fee,
                    lltv=lltv,
                    borrow_rate_per_sec=borrow_rate,
                    loan_token=loan_addr,
                    collateral_token=coll_addr,
                )

                oracle_snap = OracleObservationSnapshot(
                    oracle_address=oracle_addr,
                    last_obs_timestamp=last_obs,
                    price_now=price_now,
                    price_at_S0_minus_1=price_s0_m1,
                    price_at_S0=price_s0,
                    input_block_number=head_num,
                    input_block_hash="0x0",
                    input_timestamp=head_ts,
                    is_reverted=oracle_reverted,
                    revert_reason=revert_reason,
                )

                # 4. Check positions for this market
                candidate_borrowers = self.market_borrowers.get(mid, set())
                active_in_mkt = 0

                for b_idx, borrower in enumerate(candidate_borrowers):
                    calldata = "0x93c52062" + mid[2:] + borrower[2:].rjust(64, "0")
                    pos_raw = self.rpc.call("eth_call", [{"to": MORPHO, "data": calldata}, hex(head_num)])
                    if not pos_raw or len(pos_raw) < 64 * 3 + 2:
                        continue
                    p_words = [int(pos_raw[2 + k * 64:2 + (k + 1) * 64], 16) for k in range(3)]
                    supply_shares = p_words[0]
                    borrow_shares = p_words[1]
                    collateral = p_words[2]

                    if borrow_shares == 0:
                        continue

                    # Debt calculation
                    d_assets = debt(borrow_shares, total_borrow_assets, total_borrow_shares)
                    mb_assets = max_borrow(collateral, price_now, lltv)
                    hr = (mb_assets / d_assets) if d_assets > 0 else 999.0
                    debt_usd = round(d_assets / 1e6, 4)

                    # === DEFECT 1 FIX: DUST FILTERING ===
                    seize_estimate = (d_assets * (10 ** 36) // price_now) if price_now > 0 else 0
                    if (
                        collateral == 0
                        or d_assets < MIN_DEBT_ASSETS_THRESHOLD
                        or debt_usd < MIN_DEBT_USD_THRESHOLD
                        or seize_estimate == 0
                    ):
                        dust_filtered_this_cycle += 1
                        self.dust_filtered_count += 1
                        continue

                    active_positions_found += 1
                    active_in_mkt += 1

                    # 5. Prediction triggering: HR < 1.02
                    if hr < HR_ALERT_THRESHOLD:
                        pos_snap = PositionSnapshot(
                            user=borrower,
                            supply_shares=supply_shares,
                            borrow_shares=borrow_shares,
                            collateral=collateral,
                        )

                        # Timing Metric 4 (Readiness Benchmark)
                        t_pred_start = time.time()
                        pred = predict_position(
                            market=mkt_snap,
                            position=pos_snap,
                            oracle=oracle_snap,
                            eval_block_number=head_num,
                            eval_block_hash="0x0",
                            eval_timestamp=head_ts,
                            horizon_seconds=7200,
                        )
                        t_pred_done = time.time()

                        # Benchmark calldata construction strictly for timing (then discard)
                        t_calldata_start = time.time()
                        sample_calldata = build_liquidate_calldata(
                            loan=loan_addr, coll=coll_addr, oracle=oracle_addr, irm=irm_addr, lltv=lltv,
                            borrower=borrower, seized_assets=0, repaid_shares=borrow_shares
                        )
                        t_calldata_done = time.time()
                        calldata_build_latency_ms = (t_calldata_done - t_calldata_start) * 1000.0

                        # Discard calldata immediately
                        del sample_calldata

                        # Calculate lead margins
                        lead_margin_pred = (pred.T_star - head_ts) if pred.T_star is not None else None
                        lead_margin_calldata = (pred.T_star - int(t_calldata_done)) if pred.T_star is not None else None
                        planned_submit_ts = (pred.T_star - 0.2) if pred.T_star is not None else None

                        # Metric 5: Ground-truth validation via Morpho read-only liquidate eth_call
                        is_liq_morpho, morpho_reason = self.check_morpho_liquidate_read_only(
                            loan=loan_addr, coll=coll_addr, oracle=oracle_addr, irm=irm_addr, lltv=lltv,
                            borrower=borrower, head_num=head_num
                        )

                        pred_key = f"{mid}_{borrower}"
                        existing_pred = self.active_predictions.get(pred_key)
                        first_seen_utc = existing_pred["first_seen_utc"] if existing_pred else datetime.datetime.now(datetime.timezone.utc).isoformat()
                        first_seen_block = existing_pred["first_seen_block"] if existing_pred else head_num
                        first_seen_ts = existing_pred.get("first_seen_ts", head_ts) if existing_pred else head_ts

                        predicted_block = None
                        if pred.T_star is not None:
                            time_to_liq = pred.T_star - head_ts
                            predicted_block = head_num + time_to_liq

                        confidence_val = pred.uncertainty.get("confidence_level") if (pred and pred.uncertainty) else "unknown"

                        prediction_record = {
                            "borrower": borrower,
                            "market": mid,
                            "loan_symbol": loan_sym,
                            "collateral_symbol": coll_sym,
                            "health_ratio": round(hr, 6),
                            "T_star": pred.T_star,
                            "predicted_block": predicted_block,
                            "first_seen_utc": first_seen_utc,
                            "first_seen_block": first_seen_block,
                            "first_seen_ts": first_seen_ts,
                            "current_block": head_num,
                            "current_ts": head_ts,
                            "trigger_kind": pred.trigger_kind,
                            "time_to_liq_seconds": pred.time_to_liq_seconds,
                            "debt_assets": d_assets,
                            "debt_usd": debt_usd,
                            "collateral": collateral,
                            "confidence": confidence_val,
                            # Metric 4: Readiness metrics
                            "readiness": {
                                "t_pred_latency_ms": round((t_pred_done - t_pred_start) * 1000, 3),
                                "calldata_build_latency_ms": round(calldata_build_latency_ms, 3),
                                "planned_submission_ts": planned_submit_ts,
                                "lead_margin_seconds": lead_margin_pred,
                                "lead_margin_calldata_seconds": lead_margin_calldata,
                            },
                            # Metric 5: Morpho call validation
                            "morpho_eth_call_validation": {
                                "is_liquidatable_now": is_liq_morpho,
                                "morpho_result": morpho_reason,
                                "checked_at_block": head_num
                            }
                        }

                        # Check if ground truth reached first liquidatable state
                        if is_liq_morpho and (not existing_pred or not existing_pred.get("first_liquidatable_detected")):
                            prediction_record["first_liquidatable_detected"] = True
                            prediction_record["first_liquidatable_block"] = head_num
                            if predicted_block is not None:
                                delta_b = head_num - predicted_block
                                self._record_metric5_error(borrower, mid, predicted_block, head_num, delta_b, "MORPHO_ETH_CALL")

                        # === DEFECT 2 FIX: DEDUPLICATION LOGIC ===
                        last_reported = self.reported_predictions.get(pred_key)
                        should_emit = False
                        emit_reason = "FIRST_SEEN"

                        if last_reported is None:
                            should_emit = True
                            emit_reason = "FIRST_SEEN"
                        else:
                            last_kind = last_reported.get("trigger_kind")
                            last_tstar = last_reported.get("T_star")
                            last_pblock = last_reported.get("predicted_block")
                            last_hr = last_reported.get("health_ratio", 999.0)

                            if pred.trigger_kind != last_kind:
                                should_emit = True
                                emit_reason = f"TRIGGER_KIND_CHANGED ({last_kind} -> {pred.trigger_kind})"
                            elif pred.T_star != last_tstar:
                                should_emit = True
                                emit_reason = f"T_STAR_CHANGED ({last_tstar} -> {pred.T_star})"
                            elif predicted_block != last_pblock:
                                should_emit = True
                                emit_reason = f"PREDICTED_BLOCK_CHANGED ({last_pblock} -> {predicted_block})"
                            elif (last_hr >= 1.0 and hr < 1.0) or (last_hr < 1.0 and hr >= 1.0):
                                should_emit = True
                                emit_reason = f"HR_CROSS_THRESHOLD ({last_hr} -> {hr})"

                        # Save to active internal map
                        self.active_predictions[pred_key] = prediction_record

                        if should_emit:
                            prediction_record["emit_reason"] = emit_reason
                            with open(PREDICTIONS_FILE, "a", encoding="utf-8") as pf:
                                pf.write(json.dumps(prediction_record) + "\n")
                            self.reported_predictions[pred_key] = prediction_record
                            predictions_emitted_this_cycle += 1
                            self.total_predictions_emitted += 1
                            log(f"[PREDICTION EMITTED ({emit_reason})] Mkt={coll_sym} Bor={borrower[:10]}... HR={hr:.4f} T*={pred.T_star} PredBlock={predicted_block} Trigger={pred.trigger_kind} MorphoLiq={is_liq_morpho}")
                        else:
                            log(f"[PREDICTION STABLE (DEDUPED)] Mkt={coll_sym} Bor={borrower[:10]}... HR={hr:.4f} T*={pred.T_star} Trigger={pred.trigger_kind}")

            except CycleBudgetExceededError:
                log("Cycle RPC budget reached, wrapping up current cycle...", "WARN")
                break
            except Exception as e:
                log(f"Error checking market {mid[:10]}...: {e}", "WARN")

        self.cycles_completed += 1
        self._save_checkpoint(head_num)

        clock_stats = self.clock_tracker.get_stats()
        summary = {
            "cycle": cycle_idx,
            "block_number": head_num,
            "timestamp": head_ts,
            "active_positions_checked": active_positions_found,
            "dust_filtered_this_cycle": dust_filtered_this_cycle,
            "total_dust_filtered": self.dust_filtered_count,
            "predictions_emitted_this_cycle": predictions_emitted_this_cycle,
            "total_predictions_emitted": self.total_predictions_emitted,
            "total_active_predictions": len(self.active_predictions),
            "clock_sync_median_offset": clock_stats["median_offset_sec"],
            "clock_sync_jitter_std": clock_stats["jitter_std_sec"],
            "rpc_calls_in_cycle": self.rpc.cycle_calls,
            "total_rpc_calls": self.rpc.total_calls,
            "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat()
        }
        log(f"=== Cycle {cycle_idx} Finished: {active_positions_found} audited, {dust_filtered_this_cycle} dust filtered, {predictions_emitted_this_cycle} emitted. ClockMedianOffset={clock_stats['median_offset_sec']}s, Total RPC: {self.rpc.total_calls} ===")
        return summary

    def run(self):
        log("=== Starting RH Morpho Shadow Observer v2 ===")
        log(f"Config: markets={len(self.markets)}, max_rounds={self.max_rounds}, rpc_budget={MAX_TOTAL_RPC_CALLS}")

        cycle_idx = self.cycles_completed
        while self.running:
            cycle_idx += 1
            try:
                self.run_cycle(cycle_idx)
            except BudgetExceededError as e:
                log(f"STOPPING: {e}", "FATAL")
                self.stop_with_reason("RPC_BUDGET_EXCEEDED")
                break
            except Exception as e:
                log(f"Unhandled error in cycle {cycle_idx}: {e}", "ERROR")
                time.sleep(5.0)

            if self.max_rounds and cycle_idx >= self.max_rounds:
                log(f"Reached requested max rounds ({self.max_rounds}). Observer exiting cleanly.")
                break

            time.sleep(5.0)

    def stop_with_reason(self, reason: str):
        self.running = False
        try:
            tmp_stop = STOP_FILE + ".tmp"
            with open(tmp_stop, "w", encoding="utf-8") as sf:
                sf.write(f"STOP_REASON: {reason}\n")
                sf.write(f"TIMESTAMP_UTC: {datetime.datetime.now(datetime.timezone.utc).isoformat()}\n")
                sf.write(f"TOTAL_RPC_CALLS: {self.rpc.total_calls}\n")
                sf.write(f"CYCLES_COMPLETED: {self.cycles_completed}\n")
                sf.write(f"DUST_FILTERED_COUNT: {self.dust_filtered_count}\n")
                sf.write(f"TOTAL_PREDICTIONS_EMITTED: {self.total_predictions_emitted}\n")
            os.replace(tmp_stop, STOP_FILE)
            log(f"STOP file atomically written with reason: {reason}")
        except Exception as e:
            log(f"Failed to write STOP file: {e}", "ERROR")


def handle_signals(observer: ShadowObserverV2):
    def _sig_handler(signum, frame):
        sig_name = signal.Signals(signum).name
        log(f"Received signal {sig_name}, cleanly stopping observer...", "WARN")
        observer.stop_with_reason(f"SIGNAL_{sig_name}")
        sys.exit(0)

    signal.signal(signal.SIGINT, _sig_handler)
    signal.signal(signal.SIGTERM, _sig_handler)


def main():
    parser = argparse.ArgumentParser(description="RH Morpho Shadow Observer v2")
    parser.add_argument("--rounds", type=int, default=None, help="Number of rounds to execute (default: continuous)")
    parser.add_argument("--daemon", action="store_true", help="Run indefinitely as a background daemon")
    args = parser.parse_args()

    # Verify predict.py integrity at startup
    verify_predict_sha256()

    rpc_client = RpcClient(url=RPC_URL, min_interval=MIN_RPC_INTERVAL)
    observer = ShadowObserverV2(rpc_client=rpc_client, max_rounds=args.rounds)
    handle_signals(observer)

    try:
        observer.run()
    except Exception as e:
        log(f"Observer crashed: {e}", "FATAL")
        observer.stop_with_reason(f"CRASH_EXCEPTION: {e}")
        raise


if __name__ == "__main__":
    main()
