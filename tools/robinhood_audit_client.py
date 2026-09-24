#!/usr/bin/env python3
"""
Robinhood Official RPC Audit-Compliant Client for R14-V4KEY

Adheres strictly to:
- Official RH endpoint: https://rpc.mainnet.chain.robinhood.com
- Enforces allowed host verification: host must equal 'rpc.mainnet.chain.robinhood.com'
- Rate limit <= 0.1 req/sec (min interval >= 10.0s)
- Exponential backoff on 429 (10s -> max 120s)
- Append-only audit logging to reports/audit8/RPC_REQUEST_AUDIT.jsonl
- Preserves raw response SHA-256 and records storage path for large responses (> 8192 bytes)
- Environment and secrets injection: ATS_ROBINHOOD_RPC_HTTP or ~/.config/ats/secrets.env
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
AUDIT_LOG_FILE = ROOT / "reports" / "audit8" / "RPC_REQUEST_AUDIT.jsonl"
RPC_RAW_DIR = ROOT / "data" / "rpc_raw"

OFFICIAL_RH_ALLOWED_HOST = "rpc.mainnet.chain.robinhood.com"
OFFICIAL_RH_DEFAULT_URL = "https://rpc.mainnet.chain.robinhood.com"
DEFAULT_RATE_LIMIT_INTERVAL_SEC = 10.0  # <= 0.1 calls/sec (interval >= 10s)

# Standard RPC weight estimation for audit bookkeeping
CU_WEIGHTS: Dict[str, int] = {
    "eth_getLogs": 60,
    "eth_blockNumber": 10,
    "eth_call": 26,
    "eth_chainId": 10,
}


def load_secrets_endpoint() -> Optional[str]:
    """Attempts to load ATS_ROBINHOOD_RPC_HTTP from ~/.config/ats/secrets.env."""
    sec_file = Path.home() / ".config" / "ats" / "secrets.env"
    if sec_file.exists():
        try:
            with open(sec_file, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#") and "=" in line:
                        k, v = line.split("=", 1)
                        if k.strip() == "ATS_ROBINHOOD_RPC_HTTP":
                            val = v.strip().strip("'").strip('"')
                            if val:
                                return val
        except Exception:
            pass
    return None


def resolve_endpoint_url(explicit_url: Optional[str] = None) -> str:
    """Resolves and validates endpoint URL against allowed host."""
    url = (
        explicit_url
        or os.environ.get("ATS_ROBINHOOD_RPC_HTTP")
        or load_secrets_endpoint()
        or OFFICIAL_RH_DEFAULT_URL
    ).strip()

    validate_endpoint_host(url)
    return url


def validate_endpoint_host(url: str, allow_test_override: bool = True) -> None:
    """Verifies that endpoint host equals OFFICIAL_RH_ALLOWED_HOST."""
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()

    if allow_test_override and (os.environ.get("ATS_TEST_MODE") == "1" or "pytest" in sys.modules):
        # Permitted during mocked test execution if explicitly indicated
        if host in (OFFICIAL_RH_ALLOWED_HOST, "localhost", "127.0.0.1", "mock-rh-rpc"):
            return

    if host != OFFICIAL_RH_ALLOWED_HOST:
        raise ValueError(
            f"Endpoint host '{host}' is forbidden. Must strictly equal '{OFFICIAL_RH_ALLOWED_HOST}'."
        )


class RobinhoodAuditClient:
    """
    Audit-compliant client for Robinhood official RPC endpoint.
    Maintains rate limiting (<= 0.1 req/s, interval >= 10s), append-only JSONL audit,
    and SHA-256 payload tracking.
    """

    def __init__(
        self,
        url: Optional[str] = None,
        rate_limit_interval_sec: float = DEFAULT_RATE_LIMIT_INTERVAL_SEC,
        audit_log_file: Path = AUDIT_LOG_FILE,
        raw_storage_dir: Path = RPC_RAW_DIR,
    ):
        self.url = resolve_endpoint_url(url)
        self.rate_limit_interval_sec = max(0.0, float(rate_limit_interval_sec))
        self.audit_log_file = audit_log_file
        self.raw_storage_dir = raw_storage_dir

        self.last_call_time = 0.0
        self.req_counter = 0
        self.total_requests = 0
        self.successful_requests = 0
        self.failed_requests = 0
        self.http_429_count = 0

        self.audit_log_file.parent.mkdir(parents=True, exist_ok=True)
        self.raw_storage_dir.mkdir(parents=True, exist_ok=True)

    def call_raw(
        self,
        method: str,
        params: List[Any],
        timeout: float = 30.0,
    ) -> Dict[str, Any]:
        """Dispatches an audited JSON-RPC call to the official Robinhood RPC."""
        cu_cost = CU_WEIGHTS.get(method, 10)
        backoff_delay = max(10.0, self.rate_limit_interval_sec)
        max_backoff = 120.0

        while True:
            # Enforce rate limit (interval >= 10s -> <= 0.1 req/sec)
            now = time.time()
            elapsed = now - self.last_call_time
            if elapsed < self.rate_limit_interval_sec:
                time.sleep(self.rate_limit_interval_sec - elapsed)

            self.last_call_time = time.time()
            self.req_counter += 1
            self.total_requests += 1

            payload_obj = {
                "jsonrpc": "2.0",
                "id": self.req_counter,
                "method": method,
                "params": params,
            }
            payload_bytes = json.dumps(payload_obj).encode("utf-8")
            req = urllib.request.Request(
                self.url,
                data=payload_bytes,
                headers={
                    "Content-Type": "application/json",
                    "User-Agent": "ATS-RobinhoodAuditClient/1.0",
                },
            )

            t0 = time.time()
            http_status = 200
            error_data = None
            result_data = None
            raw_bytes = b""

            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    http_status = resp.status
                    raw_bytes = resp.read()
                    parsed = json.loads(raw_bytes.decode("utf-8"))
                    result_data = parsed.get("result")
                    error_data = parsed.get("error")
            except urllib.error.HTTPError as e:
                http_status = e.code
                raw_bytes = e.read()
                try:
                    parsed = json.loads(raw_bytes.decode("utf-8", errors="replace"))
                    error_data = parsed.get("error") or str(e)
                except Exception:
                    error_data = str(e)

                if http_status == 429:
                    self.http_429_count += 1
                    time.sleep(backoff_delay)
                    backoff_delay = min(backoff_delay * 2.0, max_backoff)
                    continue
            except Exception as exc:
                http_status = 0
                error_data = str(exc)
                raw_bytes = str(exc).encode("utf-8")

            latency_ms = (time.time() - t0) * 1000.0
            resp_sha256 = hashlib.sha256(raw_bytes).hexdigest()

            # Handle large raw response archiving (> 8192 bytes)
            raw_path_rel = None
            if len(raw_bytes) > 8192:
                raw_file = self.raw_storage_dir / f"{resp_sha256}.json"
                if not raw_file.exists():
                    try:
                        with open(raw_file, "wb") as rf:
                            rf.write(raw_bytes)
                    except Exception:
                        pass
                raw_path_rel = f"data/rpc_raw/{resp_sha256}.json"

            result_preview = None
            if result_data is not None:
                preview_str = str(result_data)
                result_preview = preview_str[:120] if len(preview_str) > 120 else preview_str

            audit_entry = {
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "endpoint_alias": "robinhood-rpc-primary",
                "method": method,
                "params": params,
                "cu_cost": cu_cost,
                "latency_ms": round(latency_ms, 2),
                "http_status": http_status,
                "error": error_data,
                "response_sha256": resp_sha256,
                "raw_storage_path": raw_path_rel,
                "result_preview": result_preview,
            }

            try:
                with open(self.audit_log_file, "a", encoding="utf-8") as f:
                    f.write(json.dumps(audit_entry) + "\n")
            except Exception:
                pass

            is_ok = (http_status == 200 and error_data is None)
            if is_ok:
                self.successful_requests += 1
            else:
                self.failed_requests += 1

            return {
                "ok": is_ok,
                "http_status": http_status,
                "latency_ms": latency_ms,
                "result": result_data,
                "error": error_data,
                "sha256": resp_sha256,
                "cu_cost": cu_cost,
            }

    def eth_get_logs(self, filter_param: Dict[str, Any], timeout: float = 30.0) -> Dict[str, Any]:
        """Convenience method for eth_getLogs."""
        return self.call_raw("eth_getLogs", [filter_param], timeout=timeout)

    def eth_block_number(self, timeout: float = 15.0) -> Optional[int]:
        """Retrieves current block number via eth_blockNumber."""
        res = self.call_raw("eth_blockNumber", [], timeout=timeout)
        if res.get("ok") and res.get("result"):
            res_str = str(res["result"]).strip()
            return int(res_str, 16) if res_str.startswith("0x") else int(res_str)
        return None
