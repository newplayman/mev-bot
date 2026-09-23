#!/usr/bin/env python3
"""
BSC RPC Client with Audit Logging & Rate Limiting.
Enforces R13-C rules:
1. Rate limit <= 1 req/sec per endpoint.
2. Global request limit <= 20,000.
3. Cooldown of 10 minutes on 3 consecutive 429s.
4. Every request logged to reports/RPC_REQUEST_AUDIT.jsonl.
5. Full raw response saved to data/raw/<sha256>.json.
6. Zero key leaks in aliases, logs, or reports.
"""

import os
import sys
import json
import time
import hashlib
import urllib.request
import urllib.error
from pathlib import Path
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional, Tuple, Union

ROOT = Path(__file__).resolve().parent.parent
REPORTS_DIR = ROOT / "reports"
DATA_RAW_DIR = ROOT / "data" / "raw"
AUDIT_LOG_FILE = REPORTS_DIR / "RPC_REQUEST_AUDIT.jsonl"

REPORTS_DIR.mkdir(parents=True, exist_ok=True)
DATA_RAW_DIR.mkdir(parents=True, exist_ok=True)

GLOBAL_REQUEST_LIMIT = 20000
MIN_ENDPOINT_INTERVAL_SEC = 1.05
CONSECUTIVE_429_LIMIT = 3
COOLDOWN_SEC = 600.0


class BscRpcClient:
    def __init__(self, audit_file: Optional[Path] = None, raw_dir: Optional[Path] = None):
        self.audit_file = audit_file or AUDIT_LOG_FILE
        self.raw_dir = raw_dir or DATA_RAW_DIR
        self.raw_dir.mkdir(parents=True, exist_ok=True)

        self.total_requests = 0
        self.last_request_time: Dict[str, float] = {}
        self.consecutive_429s: Dict[str, int] = {}
        self.cooldown_until: Dict[str, float] = {}

    def get_current_audit_line_count(self) -> int:
        if not self.audit_file.exists():
            return 0
        with open(self.audit_file, "r", encoding="utf-8") as f:
            return sum(1 for _ in f)

    def _wait_for_rate_limit(self, endpoint_alias: str):
        now = time.time()
        cooldown = self.cooldown_until.get(endpoint_alias, 0.0)
        if now < cooldown:
            wait_sec = cooldown - now
            raise RuntimeError(
                f"Endpoint {endpoint_alias} is in 429 cooldown for another {wait_sec:.1f}s"
            )

        last_time = self.last_request_time.get(endpoint_alias, 0.0)
        elapsed = now - last_time
        if elapsed < MIN_ENDPOINT_INTERVAL_SEC:
            sleep_time = MIN_ENDPOINT_INTERVAL_SEC - elapsed
            time.sleep(sleep_time)

    def _record_audit(
        self,
        endpoint_alias: str,
        method: Union[str, List[str]],
        params_summary: Any,
        http_status: int,
        duration_ms: float,
        response_bytes: bytes,
    ) -> Tuple[str, int]:
        sha256 = hashlib.sha256(response_bytes).hexdigest()
        raw_file = self.raw_dir / f"{sha256}.json"
        if not raw_file.exists():
            with open(raw_file, "wb") as f:
                f.write(response_bytes)

        record = {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "endpoint_alias": endpoint_alias,
            "method": method,
            "params_summary": params_summary,
            "http_status": http_status,
            "duration_ms": round(duration_ms, 1),
            "response_bytes": len(response_bytes),
            "response_sha256": sha256,
        }

        with open(self.audit_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, separators=(",", ":")) + "\n")

        line_count = self.get_current_audit_line_count()
        return sha256, line_count

    def call(
        self,
        endpoint_alias: str,
        url: str,
        method: str,
        params: list,
        req_id: int = 1,
        timeout: float = 10.0,
    ) -> Dict[str, Any]:
        if self.total_requests >= GLOBAL_REQUEST_LIMIT:
            raise RuntimeError(
                f"Global RPC request limit reached ({GLOBAL_REQUEST_LIMIT})"
            )

        self._wait_for_rate_limit(endpoint_alias)

        payload_obj = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
            "params": params,
        }
        payload_bytes = json.dumps(payload_obj).encode("utf-8")

        summary = self._summarize_params(params)
        req = urllib.request.Request(
            url,
            data=payload_bytes,
            headers={
                "Content-Type": "application/json",
                "User-Agent": "BSC-MEV-Radar-Auditor/1.0 (curl/7.81.0)",
            },
        )

        t0 = time.time()
        self.total_requests += 1
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                t1 = time.time()
                self.last_request_time[endpoint_alias] = t1
                duration_ms = (t1 - t0) * 1000.0
                body = resp.read()
                http_status = resp.status

                self.consecutive_429s[endpoint_alias] = 0
                sha256, line_no = self._record_audit(
                    endpoint_alias, method, summary, http_status, duration_ms, body
                )

                parsed = json.loads(body.decode("utf-8"))
                return {
                    "ok": True,
                    "http_status": http_status,
                    "duration_ms": duration_ms,
                    "result": parsed.get("result"),
                    "error": parsed.get("error"),
                    "response_sha256": sha256,
                    "audit_line": line_no,
                }
        except urllib.error.HTTPError as e:
            t1 = time.time()
            self.last_request_time[endpoint_alias] = t1
            duration_ms = (t1 - t0) * 1000.0
            body = e.read()
            http_status = e.code

            if http_status == 429:
                c = self.consecutive_429s.get(endpoint_alias, 0) + 1
                self.consecutive_429s[endpoint_alias] = c
                if c >= CONSECUTIVE_429_LIMIT:
                    self.cooldown_until[endpoint_alias] = t1 + COOLDOWN_SEC
            else:
                self.consecutive_429s[endpoint_alias] = 0

            sha256, line_no = self._record_audit(
                endpoint_alias, method, summary, http_status, duration_ms, body
            )
            return {
                "ok": False,
                "http_status": http_status,
                "duration_ms": duration_ms,
                "error": {"code": http_status, "message": str(e)},
                "response_sha256": sha256,
                "audit_line": line_no,
            }
        except Exception as e:
            t1 = time.time()
            self.last_request_time[endpoint_alias] = t1
            duration_ms = (t1 - t0) * 1000.0
            err_body = json.dumps({"client_error": str(e)}).encode("utf-8")
            sha256, line_no = self._record_audit(
                endpoint_alias, method, summary, 0, duration_ms, err_body
            )
            return {
                "ok": False,
                "http_status": 0,
                "duration_ms": duration_ms,
                "error": {"code": 0, "message": str(e)},
                "response_sha256": sha256,
                "audit_line": line_no,
            }

    def call_batch(
        self,
        endpoint_alias: str,
        url: str,
        batch_items: List[Dict[str, Any]],
        timeout: float = 15.0,
    ) -> Dict[str, Any]:
        if self.total_requests >= GLOBAL_REQUEST_LIMIT:
            raise RuntimeError(
                f"Global RPC request limit reached ({GLOBAL_REQUEST_LIMIT})"
            )

        self._wait_for_rate_limit(endpoint_alias)

        payload_bytes = json.dumps(batch_items).encode("utf-8")
        methods = [item.get("method", "unknown") for item in batch_items]
        summary = f"batch_{len(batch_items)}_calls"

        req = urllib.request.Request(
            url,
            data=payload_bytes,
            headers={
                "Content-Type": "application/json",
                "User-Agent": "BSC-MEV-Radar-Auditor/1.0 (curl/7.81.0)",
            },
        )

        t0 = time.time()
        self.total_requests += 1
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                t1 = time.time()
                self.last_request_time[endpoint_alias] = t1
                duration_ms = (t1 - t0) * 1000.0
                body = resp.read()
                http_status = resp.status

                self.consecutive_429s[endpoint_alias] = 0
                sha256, line_no = self._record_audit(
                    endpoint_alias, methods, summary, http_status, duration_ms, body
                )

                parsed = json.loads(body.decode("utf-8"))
                return {
                    "ok": True,
                    "http_status": http_status,
                    "duration_ms": duration_ms,
                    "result": parsed,
                    "response_sha256": sha256,
                    "audit_line": line_no,
                }
        except urllib.error.HTTPError as e:
            t1 = time.time()
            self.last_request_time[endpoint_alias] = t1
            duration_ms = (t1 - t0) * 1000.0
            body = e.read()
            http_status = e.code

            if http_status == 429:
                c = self.consecutive_429s.get(endpoint_alias, 0) + 1
                self.consecutive_429s[endpoint_alias] = c
                if c >= CONSECUTIVE_429_LIMIT:
                    self.cooldown_until[endpoint_alias] = t1 + COOLDOWN_SEC
            else:
                self.consecutive_429s[endpoint_alias] = 0

            sha256, line_no = self._record_audit(
                endpoint_alias, methods, summary, http_status, duration_ms, body
            )
            return {
                "ok": False,
                "http_status": http_status,
                "duration_ms": duration_ms,
                "error": {"code": http_status, "message": str(e)},
                "response_sha256": sha256,
                "audit_line": line_no,
            }
        except Exception as e:
            t1 = time.time()
            self.last_request_time[endpoint_alias] = t1
            duration_ms = (t1 - t0) * 1000.0
            err_body = json.dumps({"client_error": str(e)}).encode("utf-8")
            sha256, line_no = self._record_audit(
                endpoint_alias, methods, summary, 0, duration_ms, err_body
            )
            return {
                "ok": False,
                "http_status": 0,
                "duration_ms": duration_ms,
                "error": {"code": 0, "message": str(e)},
                "response_sha256": sha256,
                "audit_line": line_no,
            }

    def _summarize_params(self, params: Any) -> Any:
        if not params:
            return []
        if isinstance(params, list):
            summary = []
            for p in params:
                if isinstance(p, dict):
                    s_dict = {}
                    for k, v in p.items():
                        if k in ("fromBlock", "toBlock", "address", "topics"):
                            s_dict[k] = v
                        else:
                            s_dict[k] = (
                                str(v)[:20] + "..." if len(str(v)) > 20 else v
                            )
                    summary.append(s_dict)
                else:
                    summary.append(str(p)[:30])
            return summary
        return str(params)[:50]
