#!/usr/bin/env python3
"""Shared verified public HTTP RH RPC pool client.

Features:
- Pure Python standard library (urllib, sqlite3, json, time).
- Method allowlist for safe read-only operations.
- Cross-process endpoint rate pacing via SQLite (or in-process fallback).
  NOTE: Concurrency safety across processes requires SQLite pacing enabled.
  In-process pacing is NOT concurrency-safe across multiple processes.
- Capability-aware routing (archive state vs head state vs getLogs block span).
- Research priority: prefers Pocket and dRPC over official production RPC.
- Safe provider fallback with exponential backoff and 429 cooldown.
- Alchemy last-resort credential check with strict secret redaction.
- Hard cap <= 5.0 rps per endpoint.
"""

import json
import os
import re
import sqlite3
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

ALLOWED_METHODS = frozenset({
    "eth_chainId",
    "eth_blockNumber",
    "eth_call",
    "eth_getCode",
    "eth_getLogs",
    "eth_getBalance",
    "eth_getTransactionReceipt",
    "eth_getTransactionByHash",
    "eth_estimateGas",
})

DEFAULT_CONFIG_PATH = os.path.join(os.path.dirname(__file__), "rh_rpc_pool.json")
DEFAULT_PACING_DB = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/rpc_pool/pacing.db"


def redact_secret_url(url: Optional[str]) -> str:
    """Redact sensitive API keys or tokens from URL strings."""
    if not url:
        return ""
    # Redact path segments like /v2/<key> or /v3/<key>
    redacted = re.sub(r"(/(?:v2|v3)/)[a-zA-Z0-9_\-]+", r"\1<REDACTED>", url)
    # Redact query params like ?key=... or ?apiKey=... or ?token=...
    redacted = re.sub(r"([?&](?:key|apiKey|token|secret)=)[^&]+", r"\1<REDACTED>", redacted)
    return redacted


class EndpointPacer:
    """Pacer that coordinates request timing per endpoint.
    
    If db_path is provided, coordinates across processes using SQLite transactions.
    If db_path is None, falls back to in-process memory only.
    NOTE: In-process pacing is NOT concurrency-safe across multiple processes!
    """

    def __init__(self, db_path: Optional[str] = DEFAULT_PACING_DB, hard_cap_rps: float = 5.0):
        self.db_path = db_path
        self.hard_cap_rps = min(float(hard_cap_rps), 5.0)
        self._in_process_timestamps: Dict[str, float] = {}
        self.is_cross_process_safe = False

        if self.db_path:
            try:
                os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
                with sqlite3.connect(self.db_path, timeout=10.0) as conn:
                    conn.execute("PRAGMA journal_mode=WAL;")
                    conn.execute("""
                        CREATE TABLE IF NOT EXISTS endpoint_pacing (
                            alias TEXT PRIMARY KEY,
                            last_request_time REAL
                        );
                    """)
                    conn.commit()
                self.is_cross_process_safe = True
            except Exception:
                # Fall back to in-process if database initialization fails
                self.is_cross_process_safe = False

    def wait_and_mark(self, alias: str, target_rps: float) -> float:
        """Enforces rate limit by sleeping if needed, then records request timestamp."""
        effective_rps = min(float(target_rps), self.hard_cap_rps)
        if effective_rps <= 0:
            effective_rps = 1.0
        gap_s = 1.0 / effective_rps

        if self.is_cross_process_safe and self.db_path:
            return self._wait_sqlite(alias, gap_s)
        else:
            return self._wait_in_process(alias, gap_s)

    def _wait_sqlite(self, alias: str, gap_s: float) -> float:
        max_attempts = 10
        for _ in range(max_attempts):
            try:
                now = time.time()
                with sqlite3.connect(self.db_path, timeout=10.0) as conn:
                    conn.isolation_level = "EXCLUSIVE"
                    cursor = conn.cursor()
                    cursor.execute("BEGIN EXCLUSIVE")
                    cursor.execute("SELECT last_request_time FROM endpoint_pacing WHERE alias = ?", (alias,))
                    row = cursor.fetchone()
                    last_time = row[0] if row else 0.0
                    wait_time = gap_s - (now - last_time)
                    if wait_time > 0:
                        time.sleep(wait_time)
                        now = time.time()
                    cursor.execute("""
                        INSERT INTO endpoint_pacing (alias, last_request_time)
                        VALUES (?, ?)
                        ON CONFLICT(alias) DO UPDATE SET last_request_time = excluded.last_request_time
                    """, (alias, now))
                    conn.commit()
                    return now
            except sqlite3.OperationalError:
                time.sleep(0.05)
        # Fallback to in-process if SQLite lock times out repeatedly
        return self._wait_in_process(alias, gap_s)

    def _wait_in_process(self, alias: str, gap_s: float) -> float:
        now = time.time()
        last_time = self._in_process_timestamps.get(alias, 0.0)
        wait_time = gap_s - (now - last_time)
        if wait_time > 0:
            time.sleep(wait_time)
            now = time.time()
        self._in_process_timestamps[alias] = now
        return now


class RhRpcPool:
    """Verified RPC Pool for Robinhood Chain (chainId 4663)."""

    def __init__(
        self,
        config_path: Optional[str] = None,
        config_dict: Optional[Dict[str, Any]] = None,
        pacing_db: Optional[str] = DEFAULT_PACING_DB,
    ):
        if config_dict:
            self.config = config_dict
        else:
            path = config_path or DEFAULT_CONFIG_PATH
            with open(path, "r", encoding="utf-8") as f:
                self.config = json.load(f)

        self.chain_id = int(self.config.get("chain_id", 4663))
        self.chain_id_hex = self.config.get("chain_id_hex", "0x1237")
        self.defaults = self.config.get("defaults", {})
        self.hard_cap_rps = min(float(self.defaults.get("hard_cap_rps", 5.0)), 5.0)
        self.default_rps = float(self.defaults.get("default_rps", 2.0))
        self.timeout_s = float(self.defaults.get("timeout_s", 10.0))
        self.max_retries = int(self.defaults.get("max_retries", 3))
        self.cooldown_base_s = float(self.defaults.get("cooldown_base_s", 5.0))
        self.cooldown_multiplier = float(self.defaults.get("cooldown_multiplier", 2.0))
        self.user_agent = self.config.get("user_agent", "mev-research-rg02/1.0 (read-only)")

        self.pacer = EndpointPacer(db_path=pacing_db, hard_cap_rps=self.hard_cap_rps)

        # Internal state tracking
        self.endpoints = list(self.config.get("endpoints", []))
        self.cooldown_until: Dict[str, float] = {}
        self.consecutive_errors: Dict[str, int] = {}
        
        # Telemetry / metrics tracking
        self.stats = {
            "total_requests": 0,
            "successful_requests": 0,
            "fallback_events": 0,
            "fallback_reasons": {},  # reason -> count
            "endpoint_attempts": {},  # alias -> count
            "endpoint_successes": {},  # alias -> count
        }

        # Check Alchemy configuration
        self._init_alchemy_endpoint()

    def _init_alchemy_endpoint(self) -> None:
        """Inspect environment and key-file reference for Alchemy credentials.
        
        Secrets are NEVER stored or printed in logs/dumps.
        """
        for ep in self.endpoints:
            if ep.get("tier") == 2 and "alchemy" in ep.get("alias", "").lower():
                env_var = ep.get("env", "RPC_RH_ALCHEMY_HTTP")
                key_url = os.environ.get(env_var)
                
                # Check ~/.config/mev-research/base_rpc.env if not in os.environ
                if not key_url and ep.get("key_file_ref"):
                    conf_path = os.path.expanduser(ep["key_file_ref"])
                    if os.path.exists(conf_path):
                        try:
                            with open(conf_path, "r", encoding="utf-8") as f:
                                for line in f:
                                    line = line.strip()
                                    if line.startswith(f"{env_var}="):
                                        key_url = line.split("=", 1)[1].strip()
                                        break
                        except Exception:
                            pass

                if key_url and key_url.strip():
                    ep["_resolved_url"] = key_url.strip()
                    ep["enabled"] = True
                    ep["status"] = "CONFIGURED"
                else:
                    ep["_resolved_url"] = None
                    ep["enabled"] = False
                    ep["status"] = "UNCONFIGURED"

    def is_method_allowed(self, method: str) -> bool:
        return method in ALLOWED_METHODS

    def get_candidate_endpoints(
        self,
        method: str,
        params: Optional[List[Any]] = None,
        block_param: Optional[Any] = None,
        span_blocks: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """Filter and rank eligible endpoints by capability and research priority."""
        candidates = []
        now = time.time()

        # Determine required capabilities
        is_historical = False
        if method in ("eth_call", "eth_getBalance", "eth_getCode", "eth_getStorageAt"):
            target_block = block_param
            if target_block is None and params and len(params) > 1:
                target_block = params[1]
            if target_block and isinstance(target_block, str) and target_block not in ("latest", "pending"):
                # Treat numeric block as historical if not latest
                is_historical = True
            elif isinstance(target_block, int):
                is_historical = True

        is_getlogs = (method == "eth_getLogs")
        req_span = span_blocks or 0
        if is_getlogs and not span_blocks and params and len(params) > 0 and isinstance(params[0], dict):
            filter_obj = params[0]
            fb = filter_obj.get("fromBlock")
            tb = filter_obj.get("toBlock")
            if isinstance(fb, str) and fb.startswith("0x") and isinstance(tb, str) and tb.startswith("0x"):
                try:
                    req_span = int(tb, 16) - int(fb, 16)
                except ValueError:
                    pass

        for ep in self.endpoints:
            if not ep.get("enabled", True):
                continue
            
            # Check 429 / error cooldown
            alias = ep["alias"]
            if now < self.cooldown_until.get(alias, 0.0):
                continue

            caps = ep.get("capabilities", {})

            # If historical state is required, must support archive_state
            if is_historical and not caps.get("archive_state", False):
                continue

            # If getLogs is required, must support eth_getLogs and max span
            if is_getlogs:
                if not caps.get("eth_getLogs", False):
                    continue
                max_span = caps.get("max_getlogs_span", 0)
                if req_span > max_span and max_span > 0:
                    continue

            candidates.append(ep)

        # Sort by priority ascending (1 = highest priority, e.g. Pocket > dRPC > official > blxr > tier 2)
        candidates.sort(key=lambda x: (x.get("tier", 0), x.get("priority", 999)))
        return candidates

    def record_cooldown(self, alias: str, error_reason: str, is_429: bool = False) -> None:
        """Apply exponential cooldown on error or rate-limiting."""
        err_count = self.consecutive_errors.get(alias, 0) + 1
        self.consecutive_errors[alias] = err_count

        backoff = self.cooldown_base_s * (self.cooldown_multiplier ** min(err_count - 1, 4))
        if is_429:
            backoff = max(backoff, 10.0)

        self.cooldown_until[alias] = time.time() + backoff
        self.stats["fallback_events"] += 1
        self.stats["fallback_reasons"][error_reason] = self.stats["fallback_reasons"].get(error_reason, 0) + 1

    def record_success(self, alias: str) -> None:
        """Reset consecutive error count on successful query."""
        self.consecutive_errors[alias] = 0
        self.stats["endpoint_successes"][alias] = self.stats["endpoint_successes"].get(alias, 0) + 1

    def request(
        self,
        method: str,
        params: Optional[List[Any]] = None,
        block_param: Optional[Any] = None,
        span_blocks: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Perform a safe read-only RPC call with allowlisting, pacing, and fallback."""
        if not self.is_method_allowed(method):
            raise ValueError(f"Method '{method}' is not in allowed read-only RPC methods.")

        params = params or []
        self.stats["total_requests"] += 1

        candidates = self.get_candidate_endpoints(method, params, block_param, span_blocks)
        if not candidates:
            # If all are in cooldown, pick the candidate whose cooldown expires earliest
            all_active = [ep for ep in self.endpoints if ep.get("enabled", True)]
            if not all_active:
                raise RuntimeError("No enabled RPC endpoints available for Robinhood Chain.")
            candidates = sorted(all_active, key=lambda x: self.cooldown_until.get(x["alias"], 0.0))[:2]

        last_error = None
        for ep in candidates:
            alias = ep["alias"]
            url = ep.get("_resolved_url") or ep.get("url")
            if not url:
                continue

            self.stats["endpoint_attempts"][alias] = self.stats["endpoint_attempts"].get(alias, 0) + 1
            rps = ep.get("rps", self.default_rps)

            # Pacing
            self.pacer.wait_and_mark(alias, rps)

            body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=body,
                headers={"Content-Type": "application/json", "User-Agent": self.user_agent},
            )

            try:
                with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                    raw_data = resp.read().decode("utf-8")
                    data = json.loads(raw_data)

                if "error" in data:
                    err_msg = json.dumps(data["error"])
                    # If it's a historical state error, mark as pruned error
                    if "historical state" in err_msg:
                        self.record_cooldown(alias, f"historical_state_missing:{alias}")
                    else:
                        self.record_cooldown(alias, f"rpc_error:{alias}")
                    last_error = f"RPC error on {alias}: {err_msg[:200]}"
                    continue

                self.record_success(alias)
                self.stats["successful_requests"] += 1
                return data

            except urllib.error.HTTPError as e:
                is_429 = (e.code == 429)
                reason = f"http_{e.code}:{alias}"
                self.record_cooldown(alias, reason, is_429=is_429)
                last_error = f"HTTP {e.code} on {alias}"
                continue
            except Exception as e:
                self.record_cooldown(alias, f"{type(e).__name__}:{alias}")
                last_error = f"{type(e).__name__} on {alias}: {str(e)[:150]}"
                continue

        raise RuntimeError(f"All candidate endpoints failed for {method}. Last error: {last_error}")

    def get_fallback_share(self) -> float:
        """Calculate fallback share ratio. Returns 0.0 if total requests is 0."""
        total = self.stats["total_requests"]
        if total == 0:
            return 0.0
        return self.stats["fallback_events"] / float(total)


def main():
    """CLI smoke test and capability inspection."""
    pool = RhRpcPool()
    print(f"RhRpcPool initialized. Chain ID: {pool.chain_id} ({pool.chain_id_hex})")
    print(f"Cross-process SQLite safe: {pool.pacer.is_cross_process_safe}")
    print(f"Active endpoints: {[ep['alias'] for ep in pool.endpoints if ep.get('enabled')]}")
    
    # Simple blockNumber call
    try:
        res = pool.request("eth_blockNumber")
        bn = int(res["result"], 16)
        print(f"Latest RH blockNumber: {bn} (hex {res['result']})")
    except Exception as e:
        print(f"Query error: {e}")


if __name__ == "__main__":
    main()
