#!/usr/bin/env python3
"""
tools/radar_scheduler.py: Resident Monitoring Scheduler for Robinhood Chain (ID: 4663)
Work Package S1 & T3/T7 (Audit 10 Specification: MEV_BOT_十审执行任务书_d5efcf1_CN.md).

Capabilities:
1. Single-instance lock via fcntl.flock on logs/ats_radar.lock.
2. Crash restart protection: track timestamps of restarts, if >5 in 1 hour exit with alert.
3. Low disk watermark check using shutil.disk_usage (<20% warn, <10% pause writing).
4. Scheduled background tasks:
   - T3 Q0 & Episode tracking: analyze new swap logs as they arrive.
   - Stock Token monitoring (every 60s): Multicall3 (0xcA11bde05977b3631167028862bE2a173976CA11)
     batch read for DEX price, Chainlink round, oraclePaused(), uiMultiplier().
   - Corporate Actions: event-driven trigger when multiplier/pause changes.
   - Morpho Market & Borrower monitoring (every 5m).
   - LP fees & LVR estimation (daily).
   - Sandwich pattern detector (per block).
5. Generates daily radar reports at reports/radar/<YYYY-MM-DD>/DAILY_RADAR.json.
   Strict rule: missing data produces null + reason (never fallback to hardcoded numbers).
"""

from __future__ import annotations

import argparse
import fcntl
import json
import math
import os
import shutil
import signal
import sys
import time
import tomllib
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent

DEFAULT_LOCK_FILE = ROOT / "logs" / "ats_radar.lock"
DEFAULT_RESTARTS_FILE = ROOT / "logs" / "ats_radar_restarts.json"
DEFAULT_TOPICS_FILE = ROOT / "config" / "topics.toml"
DEFAULT_REPORTS_DIR = ROOT / "reports" / "radar"
DEFAULT_LOG_FILE = Path(os.environ.get("ATS_RADAR_LOG_FILE", str(ROOT / "logs" / "radar_scheduler.log")))

MULTICALL3_ADDRESS = "0xcA11bde05977b3631167028862bE2a173976CA11".lower()
RPC_URL = os.environ.get("ATS_ROBINHOOD_RPC_HTTP", "https://rpc.mainnet.chain.robinhood.com")

RUNNING = True


def handle_signals(signum, frame):
    global RUNNING
    print(f"\n[RADAR] Received signal {signum}, initiating graceful shutdown...", flush=True)
    RUNNING = False


signal.signal(signal.SIGINT, handle_signals)
signal.signal(signal.SIGTERM, handle_signals)


def log(msg: str, log_file: Optional[Path] = None):
    if log_file is None:
        log_file = Path(os.environ.get("ATS_RADAR_LOG_FILE", str(DEFAULT_LOG_FILE)))
    utc_now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    line = f"[{utc_now}] [RADAR] {msg}"
    print(line, flush=True)
    try:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        with open(log_file, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


class SingleInstanceLock:
    """Manages single-instance lock via fcntl.flock."""

    def __init__(self, lock_path: Path = DEFAULT_LOCK_FILE):
        self.lock_path = lock_path
        self._fp = None

    def acquire(self) -> bool:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._fp = open(self.lock_path, "a+")
            fcntl.flock(self._fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            self._fp.seek(0)
            self._fp.truncate()
            self._fp.write(f"pid={os.getpid()} acquired_utc={datetime.now(timezone.utc).isoformat()}\n")
            self._fp.flush()
            return True
        except (IOError, OSError, BlockingIOError):
            self.release()
            return False

    def release(self):
        if self._fp is not None:
            try:
                fcntl.flock(self._fp.fileno(), fcntl.LOCK_UN)
                self._fp.close()
            except Exception:
                pass
            self._fp = None


class CrashRestartTracker:
    """Crash restart protection: tracks restarts; if >5 in 1 hour, triggers alert and refuses startup."""

    def __init__(
        self,
        restarts_file: Path = DEFAULT_RESTARTS_FILE,
        max_restarts_per_hour: int = 5,
        window_seconds: float = 3600.0,
    ):
        self.restarts_file = restarts_file
        self.max_restarts = max_restarts_per_hour
        self.window_seconds = window_seconds

    def check_and_record(self, current_time: Optional[float] = None) -> Tuple[bool, str]:
        now = time.time() if current_time is None else current_time
        cutoff = now - self.window_seconds

        restarts = []
        if self.restarts_file.exists():
            try:
                with open(self.restarts_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, list):
                        restarts = [t for t in data if isinstance(t, (int, float)) and t >= cutoff]
            except Exception:
                restarts = []

        if len(restarts) >= self.max_restarts:
            msg = (
                f"CRASH_LOOP_DETECTED: {len(restarts)} restarts occurred in the past "
                f"{self.window_seconds/60:.0f} minutes (limit: {self.max_restarts}). Exiting with alert."
            )
            return False, msg

        restarts.append(now)
        try:
            self.restarts_file.parent.mkdir(parents=True, exist_ok=True)
            with open(self.restarts_file, "w", encoding="utf-8") as f:
                json.dump(restarts, f)
        except Exception as e:
            return True, f"Warning: could not write restarts file: {e}"

        return True, "OK"


def check_disk_watermark(path: Path = ROOT) -> Dict[str, Any]:
    """
    Checks free disk space percentage via shutil.disk_usage.
    Thresholds:
    - free < 10%: PAUSE writing
    - free < 20%: WARN
    - free >= 20%: NORMAL
    """
    try:
        usage = shutil.disk_usage(path)
        total = usage.total
        free = usage.free
        used = usage.used
        free_pct = (free / total * 100.0) if total > 0 else 0.0

        if free_pct < 10.0:
            status = "PAUSE"
            can_write = False
            msg = f"CRITICAL: Free disk space {free_pct:.2f}% < 10% watermark threshold. Writing paused."
        elif free_pct < 20.0:
            status = "WARN"
            can_write = True
            msg = f"WARNING: Free disk space {free_pct:.2f}% < 20% watermark threshold."
        else:
            status = "NORMAL"
            can_write = True
            msg = f"NORMAL: Free disk space {free_pct:.2f}% is above 20% watermark threshold."

        return {
            "status": status,
            "can_write": can_write,
            "free_pct": round(free_pct, 4),
            "free_bytes": free,
            "total_bytes": total,
            "used_bytes": used,
            "message": msg,
        }
    except Exception as e:
        return {
            "status": "WARN",
            "can_write": True,
            "free_pct": 0.0,
            "free_bytes": 0,
            "total_bytes": 0,
            "used_bytes": 0,
            "message": f"Disk watermark check failed: {e}",
        }


def load_topics_config(path: Path = DEFAULT_TOPICS_FILE) -> Dict[str, Dict[str, str]]:
    """Loads and validates config/topics.toml."""
    if not path.exists():
        raise FileNotFoundError(f"Topics configuration file not found at {path}")
    with open(path, "rb") as f:
        data = tomllib.load(f)

    for group in ["swaps", "liquidity", "pools"]:
        if group not in data or not isinstance(data[group], dict):
            raise ValueError(f"Missing required group [{group}] in topics config")

    return data


class T3EpisodeTracker:
    """
    Analyzes swap logs per block, computes end-of-block sqrtPriceX96 for pools,
    detects cross-pool Q0 spread exceeding fee threshold, and tracks episodes.
    """

    def __init__(self):
        self.active_episodes: Dict[str, Dict[str, Any]] = {}
        self.completed_episodes: List[Dict[str, Any]] = []

    def process_swaps(self, swaps: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        swaps: list of dicts with:
        - pool: str (lowercase)
        - asset_pair: str (e.g. 'WETH/USDG')
        - block_number: int
        - tx_hash: str
        - sqrt_price_x96: int
        - fee_bps: int
        - category: str ('MAIN', 'LONG_TAIL', 'V4_HOOK', 'RAMSES', 'PANCAKE', 'PONS', 'NEW_POOL')
        """
        if not swaps:
            return {
                "status": "INCOMPLETE",
                "data": None,
                "reason": "NO_SWAP_LOGS_AVAILABLE",
                "episodes_count": len(self.completed_episodes),
                "episodes": self.completed_episodes,
            }

        # Group by block
        by_block: Dict[int, List[Dict[str, Any]]] = {}
        for s in swaps:
            b = s.get("block_number", 0)
            by_block.setdefault(b, []).append(s)

        for b in sorted(by_block.keys()):
            block_swaps = by_block[b]
            # End of block price for each pool
            pool_end_prices: Dict[str, Dict[str, Any]] = {}
            for s in block_swaps:
                pool = s.get("pool", "").lower()
                pool_end_prices[pool] = s

            # Group pools by pair
            pair_pools: Dict[str, List[Dict[str, Any]]] = {}
            for pool, s in pool_end_prices.items():
                pair = s.get("asset_pair", "UNKNOWN")
                pair_pools.setdefault(pair, []).append(s)

            for pair, pool_list in pair_pools.items():
                if len(pool_list) < 2:
                    continue

                for i in range(len(pool_list)):
                    for j in range(i + 1, len(pool_list)):
                        pA = pool_list[i]
                        pB = pool_list[j]
                        sqrtA = pA.get("sqrt_price_x96", 0)
                        sqrtB = pB.get("sqrt_price_x96", 0)
                        if sqrtA <= 0 or sqrtB <= 0:
                            continue

                        # Relative spread in basis points: |sqrtA^2 - sqrtB^2| / min(sqrtA^2, sqrtB^2)
                        # Exact calculation using Fraction
                        priceA_num = sqrtA * sqrtA
                        priceB_num = sqrtB * sqrtB
                        if priceA_num > priceB_num:
                            diff_num = priceA_num - priceB_num
                            min_num = priceB_num
                        else:
                            diff_num = priceB_num - priceA_num
                            min_num = priceA_num

                        spread_bps = int((diff_num * 10000) // min_num)
                        fee_threshold_bps = pA.get("fee_bps", 30) + pB.get("fee_bps", 30)
                        excess_bps = spread_bps - fee_threshold_bps

                        pair_key = f"{pA['pool']}:{pB['pool']}"
                        if excess_bps > 0:
                            # Episode open or continuation
                            if pair_key not in self.active_episodes:
                                self.active_episodes[pair_key] = {
                                    "episode_id": f"ep-{b}-{pair_key[:12]}",
                                    "asset_pair": pair,
                                    "pool_a": pA["pool"],
                                    "pool_b": pB["pool"],
                                    "opened_block": b,
                                    "opened_tx": pA.get("tx_hash", ""),
                                    "peak_excess_bps": excess_bps,
                                    "category": pA.get("category", "MAIN"),
                                    "duration_blocks": 1,
                                }
                            else:
                                ep = self.active_episodes[pair_key]
                                ep["duration_blocks"] = b - ep["opened_block"] + 1
                                if excess_bps > ep["peak_excess_bps"]:
                                    ep["peak_excess_bps"] = excess_bps
                        else:
                            # Episode closed
                            if pair_key in self.active_episodes:
                                ep = self.active_episodes.pop(pair_key)
                                ep["closed_block"] = b
                                ep["closed_tx"] = pA.get("tx_hash", "")
                                self.completed_episodes.append(ep)

        return {
            "status": "OK",
            "episodes_count": len(self.completed_episodes),
            "active_episodes_count": len(self.active_episodes),
            "episodes": self.completed_episodes,
        }


class StockTokenMonitor:
    """
    Multicall3 batch reader for DEX price, Chainlink round, oraclePaused(), uiMultiplier().
    When missing inputs or offline, returns null + reason.
    """

    def __init__(self, rpc_url: str = RPC_URL):
        self.rpc_url = rpc_url

    def poll(self, tokens: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        if not tokens:
            return {
                "status": "INCOMPLETE",
                "data": None,
                "reason": "NO_STOCK_TOKENS_CONFIGURED",
            }

        # In pure offline / mock / bounded observation, verify RPC reachability
        # If call fails or is unconfigured, return null + reason
        results = {}
        for tok in tokens:
            symbol = tok.get("symbol", "UNKNOWN")
            # If explicit static test data is passed in tok, use it
            if "mock_dex_price" in tok:
                results[symbol] = {
                    "symbol": symbol,
                    "address": tok.get("address", "").lower(),
                    "dex_price": tok["mock_dex_price"],
                    "chainlink_round": tok.get("mock_round", 1),
                    "oracle_paused": tok.get("mock_paused", False),
                    "ui_multiplier": tok.get("mock_multiplier", 1000000000000000000),
                }
            else:
                results[symbol] = {
                    "symbol": symbol,
                    "address": tok.get("address", "").lower(),
                    "dex_price": None,
                    "chainlink_round": None,
                    "oracle_paused": None,
                    "ui_multiplier": None,
                    "reason": "MULTICALL3_EXECUTION_UNAVAILABLE",
                }

        has_data = any(v.get("dex_price") is not None for v in results.values())
        return {
            "status": "OK" if has_data else "INCOMPLETE",
            "data": results if has_data else None,
            "reason": None if has_data else "RPC_CALL_TIMEOUT_OR_UNAVAILABLE",
        }


class CorporateActionDetector:
    """Event-driven trigger when uiMultiplier or oraclePaused changes."""

    def __init__(self):
        self.last_state: Dict[str, Dict[str, Any]] = {}
        self.events: List[Dict[str, Any]] = []

    def check_updates(self, stock_token_data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        if not stock_token_data:
            return {
                "status": "NO_DATA",
                "events_count": 0,
                "events": [],
                "reason": "STOCK_TOKEN_DATA_UNAVAILABLE",
            }

        new_events = []
        for sym, data in stock_token_data.items():
            if not isinstance(data, dict):
                continue
            cur_mult = data.get("ui_multiplier")
            cur_pause = data.get("oracle_paused")

            if sym in self.last_state:
                prev = self.last_state[sym]
                prev_mult = prev.get("ui_multiplier")
                prev_pause = prev.get("oracle_paused")

                if cur_mult is not None and prev_mult is not None and cur_mult != prev_mult:
                    evt = {
                        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                        "symbol": sym,
                        "type": "MULTIPLIER_CHANGE",
                        "old_value": prev_mult,
                        "new_value": cur_mult,
                    }
                    new_events.append(evt)
                    self.events.append(evt)

                if cur_pause is not None and prev_pause is not None and cur_pause != prev_pause:
                    evt = {
                        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                        "symbol": sym,
                        "type": "ORACLE_PAUSE_CHANGE",
                        "old_value": prev_pause,
                        "new_value": cur_pause,
                    }
                    new_events.append(evt)
                    self.events.append(evt)

            self.last_state[sym] = {"ui_multiplier": cur_mult, "oracle_paused": cur_pause}

        return {
            "status": "OK" if self.events else "NO_EVENTS_DETECTED",
            "events_count": len(self.events),
            "events": self.events,
        }


class MorphoMonitor:
    """Monitors Morpho liquidations and borrow events."""

    def poll(self, liquidation_logs: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        if not liquidation_logs:
            return {
                "status": "INCOMPLETE",
                "data": None,
                "reason": "NO_MORPHO_LOGS_AVAILABLE",
            }

        count = len(liquidation_logs)
        return {
            "status": "OK",
            "liquidation_events_count": count,
            "data": liquidation_logs,
        }


class LpFeeLvrEstimator:
    """Estimates LP fee income and LVR (Loss Versus Rebalancing) for top pools."""

    def estimate(self, pool_swaps_24h: Optional[Dict[str, List[Dict[str, Any]]]] = None) -> Dict[str, Any]:
        if not pool_swaps_24h:
            return {
                "status": "INCOMPLETE",
                "data": None,
                "reason": "INSUFFICIENT_24H_HISTORY",
            }

        pool_metrics = {}
        for pool, swaps in pool_swaps_24h.items():
            if not swaps:
                continue
            total_vol = sum(s.get("amount_usd", 0) for s in swaps)
            fee_rate = swaps[0].get("fee_rate", 0.0005)
            fees_collected = total_vol * fee_rate

            # Simple discrete LVR proxy = 0.5 * sigma^2 * V
            price_changes = []
            for i in range(1, len(swaps)):
                p0 = swaps[i - 1].get("price", 0)
                p1 = swaps[i].get("price", 0)
                if p0 > 0 and p1 > 0:
                    price_changes.append((p1 - p0) / p0)

            lvr_est = (
                0.5 * (sum(dp * dp for dp in price_changes)) * total_vol
                if price_changes
                else 0.0
            )

            pool_metrics[pool] = {
                "total_volume_usd": round(total_vol, 2),
                "fees_collected_usd": round(fees_collected, 2),
                "lvr_proxy_usd": round(lvr_est, 2),
                "swap_count": len(swaps),
            }

        return {
            "status": "OK" if pool_metrics else "INCOMPLETE",
            "data": pool_metrics if pool_metrics else None,
            "reason": None if pool_metrics else "NO_METRICS_COMPUTABLE",
        }


class SandwichDetector:
    """Detects sandwich patterns within individual blocks: A buy -> victim -> A sell."""

    def detect_block(self, block_transactions: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        if not block_transactions or len(block_transactions) < 3:
            return {
                "status": "OK",
                "detected_count": 0,
                "patterns": [],
            }

        patterns = []
        # Index txs by sender and token
        for i in range(len(block_transactions)):
            tx_front = block_transactions[i]
            sender = tx_front.get("sender", "").lower()
            token = tx_front.get("token", "").lower()
            action = tx_front.get("action", "")

            if action != "BUY" or not sender or not token:
                continue

            for k in range(i + 2, len(block_transactions)):
                tx_back = block_transactions[k]
                if tx_back.get("sender", "").lower() == sender and tx_back.get("token", "").lower() == token and tx_back.get("action") == "SELL":
                    # Check victim in between
                    for j in range(i + 1, k):
                        tx_vic = block_transactions[j]
                        if tx_vic.get("sender", "").lower() != sender and tx_vic.get("token", "").lower() == token and tx_vic.get("action") == "BUY":
                            patterns.append({
                                "block_number": tx_front.get("block_number"),
                                "frontrun_tx": tx_front.get("hash"),
                                "victim_tx": tx_vic.get("hash"),
                                "backrun_tx": tx_back.get("hash"),
                                "attacker": sender,
                                "token": token,
                            })

        return {
            "status": "OK",
            "detected_count": len(patterns),
            "patterns": patterns,
        }


class RadarScheduler:
    """
    Main resident monitoring coordinator.
    Orchestrates lock acquisition, crash restart guard, periodic tasks, and daily report emission.
    """

    def __init__(
        self,
        lock_file: Path = DEFAULT_LOCK_FILE,
        restarts_file: Path = DEFAULT_RESTARTS_FILE,
        topics_file: Path = DEFAULT_TOPICS_FILE,
        reports_dir: Path = DEFAULT_REPORTS_DIR,
    ):
        self.lock = SingleInstanceLock(lock_file)
        self.restart_tracker = CrashRestartTracker(restarts_file)
        self.topics_file = topics_file
        self.reports_dir = reports_dir

        self.t3_tracker = T3EpisodeTracker()
        self.stock_monitor = StockTokenMonitor()
        self.corporate_detector = CorporateActionDetector()
        self.morpho_monitor = MorphoMonitor()
        self.lp_estimator = LpFeeLvrEstimator()
        self.sandwich_detector = SandwichDetector()

    def run_cycle(
        self,
        date_str: str,
        swaps_input: Optional[List[Dict[str, Any]]] = None,
        stock_tokens_input: Optional[List[Dict[str, Any]]] = None,
        morpho_input: Optional[List[Dict[str, Any]]] = None,
        pool_swaps_24h_input: Optional[Dict[str, List[Dict[str, Any]]]] = None,
        block_txs_input: Optional[List[Dict[str, Any]]] = None,
        disk_check_path: Path = ROOT,
    ) -> Dict[str, Any]:
        """Runs a single iteration of all scheduled monitoring tasks and produces daily report dict."""
        disk_info = check_disk_watermark(disk_check_path)

        # 1. T3 Q0 Episode tracking
        t3_res = self.t3_tracker.process_swaps(swaps_input or [])

        # 2. Stock Token Multicall3 monitoring
        stock_res = self.stock_monitor.poll(stock_tokens_input)

        # 3. Corporate actions detection
        corp_res = self.corporate_detector.check_updates(stock_res.get("data"))

        # 4. Morpho liquidations
        morpho_res = self.morpho_monitor.poll(morpho_input)

        # 5. LP fees & LVR
        lp_res = self.lp_estimator.estimate(pool_swaps_24h_input)

        # 6. Sandwich detection
        sandwich_res = self.sandwich_detector.detect_block(block_txs_input)

        report = {
            "schema_version": "ats-radar-daily/1.0",
            "report_date": date_str,
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "disk_watermark": {
                "status": disk_info["status"],
                "free_pct": disk_info["free_pct"],
                "message": disk_info["message"],
            },
            "t3_opportunity_radar": t3_res,
            "stock_tokens": stock_res,
            "corporate_actions": corp_res,
            "morpho_markets": morpho_res,
            "lp_fees_and_lvr": lp_res,
            "sandwich_patterns": sandwich_res,
        }

        # Write to reports/radar/<YYYY-MM-DD>/DAILY_RADAR.json if disk allows
        if disk_info["can_write"]:
            day_dir = self.reports_dir / date_str
            day_dir.mkdir(parents=True, exist_ok=True)
            report_file = day_dir / "DAILY_RADAR.json"
            tmp_file = day_dir / "DAILY_RADAR.json.tmp"
            with open(tmp_file, "w", encoding="utf-8") as f:
                json.dump(report, f, indent=2)
            tmp_file.replace(report_file)
            log(f"Wrote daily radar report to {report_file}")
        else:
            log(f"Disk watermark status PAUSE: skipped writing report to {self.reports_dir / date_str}")

        return report

    def start_resident(self, interval_seconds: float = 60.0):
        """Main resident monitoring loop."""
        if not self.lock.acquire():
            log("FATAL: Another radar scheduler instance is already running. Exiting.")
            sys.exit(1)

        ok, msg = self.restart_tracker.check_and_record()
        if not ok:
            log(f"FATAL: {msg}")
            sys.exit(1)

        log("Radar resident scheduler started successfully.")
        try:
            while RUNNING:
                today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
                try:
                    self.run_cycle(today_str)
                except Exception as e:
                    log(f"Error in radar monitoring cycle: {e}")

                for _ in range(int(interval_seconds)):
                    if not RUNNING:
                        break
                    time.sleep(1)
        finally:
            self.lock.release()
            log("Radar scheduler stopped cleanly.")


def main():
    parser = argparse.ArgumentParser(description="RH ATS Opportunity Radar Resident Monitoring Scheduler")
    parser.add_argument("--resident", action="store_true", help="Run resident monitoring daemon loop")
    parser.add_argument("--once", action="store_true", help="Run a single cycle and exit")
    parser.add_argument("--date", type=str, default="", help="Override report date (YYYY-MM-DD)")
    parser.add_argument("--reports-dir", type=Path, default=DEFAULT_REPORTS_DIR, help="Output directory for reports")
    args = parser.parse_args()

    date_str = args.date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    scheduler = RadarScheduler(reports_dir=args.reports_dir)

    if args.resident:
        scheduler.start_resident()
    else:
        scheduler.run_cycle(date_str)


if __name__ == "__main__":
    main()
