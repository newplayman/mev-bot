#!/usr/bin/env python3
"""
Alchemy Audit-Compliant RPC Client for R13-D
Strictly adheres to:
- Alchemy RH key1 only (loaded from secrets.env or env)
- Rate limit <= 2 req/sec (min interval 500ms)
- Exponential backoff on 429 (1s -> max 60s)
- Cumulative CU tracking and hard cap <= 1,000,000 CU
- Append-only audit logging to reports/audit8/RPC_REQUEST_AUDIT.jsonl
- Preserves raw response SHA-256 and records storage path for large responses
"""

import os
import sys
import time
import json
import hashlib
import urllib.request
import urllib.error
from pathlib import Path
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
AUDIT_LOG_FILE = ROOT / "reports" / "audit8" / "RPC_REQUEST_AUDIT.jsonl"
RPC_RAW_DIR = ROOT / "data" / "rpc_raw"

# Alchemy Compute Unit weights per method
CU_WEIGHTS: Dict[str, int] = {
    "eth_call": 26,
    "eth_getBalance": 19,
    "eth_getTransactionReceipt": 20,
    "eth_getTransactionByHash": 20,
    "eth_getBlockByNumber": 20,
    "eth_blockNumber": 10,
    "eth_getLogs": 60,
    "eth_chainId": 10,
    "debug_traceTransaction": 300,
}

# Limits
MONTHLY_CU_TOTAL = 30_000_000
MONTHLY_MAX_ALLOWANCE = 18_000_000  # 60% of monthly quota
LANE_CU_HARD_CAP = 200_000          # R13-I2 hard cap (200,000 CU)
RATE_LIMIT_INTERVAL_SEC = 0.52      # <= 2 req/sec with safety margin


class AlchemyAuditClient:
    def __init__(self, key: Optional[str] = None, lane_cu_cap: int = LANE_CU_HARD_CAP):
        self.key = key or self._load_key()
        self.lane_cu_cap = lane_cu_cap
        self.url = f"https://robinhood-mainnet.g.alchemy.com/v2/{self.key}"
        self.last_call_time = 0.0
        self.req_counter = 0
        self.lane_cu_consumed = 0
        self._block_cache: Dict[str, Dict[str, Any]] = {}
        self._receipt_cache: Dict[str, Dict[str, Any]] = {}
        self._tx_cache: Dict[str, Dict[str, Any]] = {}
        AUDIT_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        RPC_RAW_DIR.mkdir(parents=True, exist_ok=True)
        self._init_disk_cache()

    def _init_disk_cache(self) -> None:
        """Indexes cached receipts and transactions already stored in data/rpc_raw."""
        if not RPC_RAW_DIR.exists():
            return
        for f in RPC_RAW_DIR.glob("*.json"):
            try:
                with open(f, "r", encoding="utf-8") as fp:
                    d = json.load(fp)
                    r = d.get("result")
                    if isinstance(r, dict):
                        if "hash" in r and "value" in r:
                            self._tx_cache[r["hash"].lower()] = r
                        if "transactionHash" in r and "gasUsed" in r:
                            self._receipt_cache[r["transactionHash"].lower()] = r
            except Exception:
                pass

    def _load_key(self) -> str:
        # Load from secrets.env if present
        sec_file = Path.home() / ".config" / "ats" / "secrets.env"
        if sec_file.exists():
            try:
                with open(sec_file, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if line and not line.startswith("#") and "=" in line:
                            k, v = line.split("=", 1)
                            k = k.strip()
                            v = v.strip().strip("'").strip('"')
                            if k in ("ATS_ALCHEMY_KEY1", "ATS_ALCHEMY_RH_KEY") and v:
                                return v
            except Exception:
                pass

        val = os.environ.get("ATS_ALCHEMY_KEY1") or os.environ.get("ATS_ALCHEMY_RH_KEY")
        if val and val.strip():
            return val.strip()

        if os.environ.get("ATS_TEST_MODE") == "1" or "pytest" in sys.modules:
            return "ATS_TEST_KEY"

        raise RuntimeError("Missing Alchemy Key 1. Configure in ~/.config/ats/secrets.env")

    def get_monthly_cu_used(self) -> int:
        """Sums cu_cost from all entries in RPC_REQUEST_AUDIT.jsonl."""
        total = 0
        if AUDIT_LOG_FILE.exists():
            with open(AUDIT_LOG_FILE, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                        total += int(rec.get("cu_cost", 0))
                    except Exception:
                        pass
        return total

    def call_raw(self, method: str, params: list, timeout: float = 15.0) -> Dict[str, Any]:
        """Dispatches an audited JSON-RPC call."""
        cu_cost = CU_WEIGHTS.get(method, 26)

        # Budget checks
        if self.lane_cu_consumed + cu_cost > self.lane_cu_cap:
            raise RuntimeError(f"LANE_CU_HARD_CAP_EXCEEDED: {self.lane_cu_consumed} + {cu_cost} > {self.lane_cu_cap}")

        monthly_used = self.get_monthly_cu_used()
        if monthly_used + cu_cost > MONTHLY_MAX_ALLOWANCE:
            raise RuntimeError(f"MONTHLY_MAX_ALLOWANCE_EXCEEDED: {monthly_used} + {cu_cost} > {MONTHLY_MAX_ALLOWANCE}")

        backoff_delay = 1.0
        max_backoff = 60.0

        while True:
            # Enforce rate limit interval (<= 2 req/sec)
            now = time.time()
            elapsed = now - self.last_call_time
            if elapsed < RATE_LIMIT_INTERVAL_SEC:
                time.sleep(RATE_LIMIT_INTERVAL_SEC - elapsed)

            self.last_call_time = time.time()
            self.req_counter += 1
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
                headers={"Content-Type": "application/json", "User-Agent": "ATS-R13D-Client/1.0"},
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
                    print(f"[!] HTTP 429 encountered for {method}. Backing off for {backoff_delay:.1f}s...")
                    time.sleep(backoff_delay)
                    backoff_delay = min(backoff_delay * 2.0, max_backoff)
                    continue
            except Exception as exc:
                http_status = 0
                error_data = str(exc)
                raw_bytes = str(exc).encode("utf-8")

            latency_ms = (time.time() - t0) * 1000.0
            resp_sha256 = hashlib.sha256(raw_bytes).hexdigest()
            self.lane_cu_consumed += cu_cost

            # Storage handling for audit entry
            raw_path_rel = None
            if (len(raw_bytes) > 256 and result_data is not None) or len(raw_bytes) > 8192:
                raw_file = RPC_RAW_DIR / f"{resp_sha256}.json"
                if not raw_file.exists():
                    with open(raw_file, "wb") as rf:
                        rf.write(raw_bytes)
                raw_path_rel = f"data/rpc_raw/{resp_sha256}.json"

            result_preview = None
            if result_data is not None:
                preview_str = str(result_data)
                result_preview = preview_str[:120] if len(preview_str) > 120 else preview_str

            audit_entry = {
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "endpoint_alias": "alchemy-rh-key1",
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

            with open(AUDIT_LOG_FILE, "a", encoding="utf-8") as f:
                f.write(json.dumps(audit_entry) + "\n")

            return {
                "ok": (http_status == 200 and error_data is None),
                "http_status": http_status,
                "latency_ms": latency_ms,
                "result": result_data,
                "error": error_data,
                "sha256": resp_sha256,
                "cu_cost": cu_cost,
            }

    def get_block_by_number(self, block_num: int, full_tx: bool = False) -> Optional[Dict[str, Any]]:
        hex_b = hex(block_num)
        cache_key = f"{hex_b}_{full_tx}"
        if cache_key in self._block_cache:
            return self._block_cache[cache_key]
        res = self.call_raw("eth_getBlockByNumber", [hex_b, full_tx])
        if res.get("ok") and res.get("result"):
            self._block_cache[cache_key] = res["result"]
            return res["result"]
        return None

    def get_balance(self, address: str, block_ref: Any) -> Optional[int]:
        b_ref = hex(block_ref) if isinstance(block_ref, int) else str(block_ref)
        cache_key = f"bal_{address.lower()}_{b_ref}"
        if hasattr(self, "_balance_cache") and cache_key in self._balance_cache:
            return self._balance_cache[cache_key]
        if not hasattr(self, "_balance_cache"):
            self._balance_cache = {}
        res = self.call_raw("eth_getBalance", [address.lower(), b_ref])
        if res.get("ok") and res.get("result") is not None:
            val = int(res["result"], 16)
            self._balance_cache[cache_key] = val
            return val
        return None

    def get_token_balance(self, token_addr: str, account_addr: str, block_ref: Any) -> Optional[int]:
        b_ref = hex(block_ref) if isinstance(block_ref, int) else str(block_ref)
        clean_acc = (account_addr[2:] if account_addr.startswith("0x") else account_addr).lower()
        call_data = "0x70a08231" + clean_acc.zfill(64)
        cache_key = f"tokbal_{token_addr.lower()}_{clean_acc}_{b_ref}"
        if hasattr(self, "_balance_cache") and cache_key in self._balance_cache:
            return self._balance_cache[cache_key]
        if not hasattr(self, "_balance_cache"):
            self._balance_cache = {}
        res = self.eth_call(token_addr.lower(), call_data, b_ref)
        if res.get("ok") and res.get("result") is not None:
            val_hex = res["result"]
            val = 0 if (val_hex == "0x" or not val_hex) else int(val_hex, 16)
            self._balance_cache[cache_key] = val
            return val
        return None

    def get_transaction_receipt(self, tx_hash: str) -> Optional[Dict[str, Any]]:
        tx_h = tx_hash.lower()
        if tx_h in self._receipt_cache:
            return self._receipt_cache[tx_h]
        res = self.call_raw("eth_getTransactionReceipt", [tx_h])
        if res.get("ok") and res.get("result"):
            self._receipt_cache[tx_h] = res["result"]
            return res["result"]
        return None

    def get_transaction_by_hash(self, tx_hash: str) -> Optional[Dict[str, Any]]:
        tx_h = tx_hash.lower()
        if tx_h in self._tx_cache:
            return self._tx_cache[tx_h]
        res = self.call_raw("eth_getTransactionByHash", [tx_h])
        if res.get("ok") and res.get("result"):
            self._tx_cache[tx_h] = res["result"]
            return res["result"]
        return None

    def eth_call(self, to_addr: str, data_hex: str, block_ref: Any) -> Dict[str, Any]:
        params = [{"to": to_addr.lower(), "data": data_hex}, block_ref]
        return self.call_raw("eth_call", params)
