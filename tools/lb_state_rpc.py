#!/usr/bin/env python3
"""
tools/lb_state_rpc.py

Isolated, sanitized, budgeted RPC state source client for L-B observer.
Enforces:
- Modes: key2 or auto
- In auto mode, home_rh qualifies only when chainId is 4663, eth_syncing is false,
  and its latest block is within 20 blocks of key2_rh.
- Whitelist methods: eth_chainId, eth_call, eth_blockNumber, eth_syncing
- Whitelist hostnames:
    - home_rh: http://192.168.3.111:8547 (exact IP:8547, no query/fragment/auth)
    - key2_rh: https://*.g.alchemy.com (RH endpoint, path starts with /v2/, no user/pass/query/fragment)
- Cross-process atomic budget tracking via flock on shared budget file:
    - Shared cumulative key2 CU limit <= 150,000 CU (persisted, never reset per run)
    - Per-run total HTTP request limit <= 500 (across all sources, tracked per run_id)
- Complete sanitization: API key and raw URLs never logged, output, or stored in ledgers/errors/tracebacks.
  Only symbolic labels 'key2_rh' and 'home_rh' appear in public output.
"""
from __future__ import annotations

import base64
import contextlib
import datetime as dt
import fcntl
import hashlib
import json
import math
import os
import pathlib
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple, Union

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

if os.environ.get('LB_TEST_HARNESS_PORT'):
    try:
        import tests.fake_localhost_harness as harness
        harness.install(int(os.environ['LB_TEST_HARNESS_PORT']))
    except Exception as e:
        sys.stderr.write(f"Failed to install test harness: {e}\n")

# Official Alchemy CU Table verified from official reference:
# Reference URL: https://www.alchemy.com/docs/reference/compute-unit-costs
# Verification UTC: 2026-10-11T07:18:00Z
# eth_call: 26, eth_blockNumber: 10, eth_chainId: 0, eth_syncing: 0
ALCHEM_CU_TABLE: Dict[str, int] = {
    "eth_call": 26,
    "eth_blockNumber": 10,
    "eth_chainId": 0,
    "eth_syncing": 0,
}

ALLOWED_METHODS = set(ALCHEM_CU_TABLE.keys())
DEFAULT_SHARED_CU_CAP = 150_000
DEFAULT_RUN_HTTP_CAP = 500
AUTO_HOME_MAX_HEAD_GAP = 20
CHAIN_ID_HEX = "0x1237"
CHAIN_ID_INT = 4663
HOME_ENDPOINT = "http://192.168.3.111:8547"


class BudgetExhaustedError(RuntimeError):
    pass


class RateLimit429Stop(RuntimeError):
    pass


class AuthErrorStop(RuntimeError):
    pass


class SanitizationError(RuntimeError):
    pass


class StrictNoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, f"HTTP redirect to {newurl} forbidden", headers, fp)


# Thread-safe opener without redirects
STRICT_OPENER = urllib.request.build_opener(StrictNoRedirectHandler())
if os.environ.get('LB_TEST_HARNESS_PORT'):
    try:
        import tests.fake_localhost_harness as harness
        STRICT_OPENER = harness.build_localhost_opener(int(os.environ['LB_TEST_HARNESS_PORT']))
    except Exception as e:
        sys.stderr.write(f"Failed to install test harness opener in state_rpc: {e}\n")


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")


def validate_key2_url(url: str) -> str:
    """
    Validates key2 URL strictly:
    - Scheme must be https
    - Hostname must be *.g.alchemy.com (specifically robinhood-mainnet.g.alchemy.com or *.g.alchemy.com)
    - Port must be None or 443
    - No username, password, query, or fragment
    - Path must strictly be /v2/<key> with exactly 2 segments, no encoded slashes, no extra trailing segments
    Returns the secret token.
    """
    if not url or not isinstance(url, str):
        raise ValueError("STATE_RPC_URL must be a non-empty string")

    url_stripped = url.strip()
    p = urllib.parse.urlsplit(url_stripped)
    if p.scheme != "https":
        raise ValueError("STATE_RPC_URL scheme must be https")
    if p.port not in (None, 443):
        raise ValueError(f"STATE_RPC_URL invalid port: {p.port}")
    if p.username or p.password:
        raise ValueError("STATE_RPC_URL must not contain user credentials")
    if p.query or p.fragment:
        raise ValueError("STATE_RPC_URL must not contain query parameters or fragments")

    host = (p.hostname or "").lower()
    if not host.endswith(".g.alchemy.com"):
        raise ValueError("STATE_RPC_URL hostname must match *.g.alchemy.com")

    raw_path = p.path
    if "%" in raw_path:
        raise ValueError("STATE_RPC_URL path must not contain encoded characters")

    # Strictly split path
    parts = [x for x in raw_path.split("/") if x]
    if len(parts) != 2 or parts[0] != "v2":
        raise ValueError("STATE_RPC_URL path must strictly be /v2/<key>")

    secret = parts[1]
    if not secret:
        raise ValueError("STATE_RPC_URL missing API key in path")
    return secret


def validate_home_url(url: str) -> None:
    """
    Validates home node URL strictly:
    - Must be http://192.168.3.111:8547 exactly (optional trailing slash)
    - No query, fragment, credentials, or other ports/paths
    """
    p = urllib.parse.urlsplit(url.strip())
    if p.scheme != "http":
        raise ValueError("home node scheme must be http")
    if p.username or p.password or p.query or p.fragment:
        raise ValueError("home node URL must not contain credentials, query, or fragment")
    if p.hostname != "192.168.3.111" or p.port != 8547:
        raise ValueError("home node must be 192.168.3.111:8547")
    if p.path.strip("/") != "":
        raise ValueError("home node path must be empty")


_URL_REGEX = re.compile(r"https?://[a-zA-Z0-9.-]*alchemy\.com[^\s\'\"<>]*")


def sanitize_str(text: str, secret: Optional[str] = None) -> str:
    if not text or not isinstance(text, str):
        return text
    res = text
    if secret:
        res = res.replace(secret, "***REDACTED***")
        # Also redact urlencoded variant if different
        quoted = urllib.parse.quote(secret)
        if quoted != secret:
            res = res.replace(quoted, "***REDACTED***")
    # Replace complete Alchemy URLs with sanitized label key2_rh
    res = _URL_REGEX.sub("key2_rh", res)
    return res


def sanitize_obj(obj: Any, secret: Optional[str] = None) -> Any:
    if isinstance(obj, str):
        return sanitize_str(obj, secret)
    elif isinstance(obj, dict):
        return {sanitize_obj(k, secret): sanitize_obj(v, secret) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [sanitize_obj(x, secret) for x in obj]
    elif isinstance(obj, tuple):
        return tuple(sanitize_obj(x, secret) for x in obj)
    return obj


def is_rpc_response_ok(raw: Any) -> bool:
    """
    Validates JSON-RPC 2.0 response:
    - Must be a dict
    - jsonrpc == '2.0'
    - id == 1
    - 'result' in dict
    - 'error' not in dict
    """
    return (
        isinstance(raw, dict)
        and raw.get("jsonrpc") == "2.0"
        and raw.get("id") == 1
        and "result" in raw
        and "error" not in raw
    )


class SharedBudgetManager:
    """
    Manages atomic cross-process and cross-thread CU pre-deductions and per-run HTTP request counts.
    Journal file is protected by threading.Lock() AND flock(LOCK_EX).
    """
    def __init__(
        self,
        budget_file: pathlib.Path,
        max_shared_cu: int = DEFAULT_SHARED_CU_CAP,
        max_run_http: int = DEFAULT_RUN_HTTP_CAP,
        run_id: Optional[str] = None,
    ):
        if not (1 <= max_shared_cu <= 150_000):
            raise ValueError(f"max_shared_cu must be within 1..150000, got {max_shared_cu}")
        if max_run_http <= 0:
            raise ValueError(f"max_run_http must be positive, got {max_run_http}")

        self.budget_file = pathlib.Path(budget_file).resolve()
        self.budget_file.parent.mkdir(parents=True, exist_ok=True)
        self.max_shared_cu = max_shared_cu
        self.max_run_http = max_run_http
        self.run_id = run_id or f"run_{os.getpid()}_{int(time.time() * 1000)}"
        self._thread_lock = threading.Lock()
        self.halted_429 = False

    def pre_deduct(self, source_label: str, method: str) -> Dict[str, Any]:
        """
        Pre-deducts budget atomically before dispatching network call.
        Enforces:
        - Thread safety via threading.Lock()
        - Cross-process concurrency via flock(LOCK_EX)
        - CU check on key2_rh
        - Per-run HTTP count check across runs with the same run_id (persistent across restarts)
        - Global 429 halt state check
        - Fail-closed on unknown method for key2_rh (no guessing)
        """
        if source_label == "key2_rh":
            if method not in ALCHEM_CU_TABLE:
                raise ValueError(f"UNKNOWN_CU_COST_FOR_METHOD: {method}")
            cu_cost = ALCHEM_CU_TABLE[method]
        else:
            cu_cost = 0

        with self._thread_lock:
            if self.halted_429:
                raise RateLimit429Stop("BUDGET_STOPPED_ON_429")

            with open(self.budget_file, "a+") as f:
                fcntl.flock(f.fileno(), fcntl.LOCK_EX)
                try:
                    f.seek(0)
                    total_cu = 0
                    run_http = 0
                    effective_max_http = self.max_run_http
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            entry = json.loads(line)
                        except json.JSONDecodeError:
                            raise RuntimeError("CORRUPTED_BUDGET_JOURNAL")

                        if entry.get("halt_429"):
                            self.halted_429 = True
                            raise RateLimit429Stop("SHARED_BUDGET_HALTED_ON_PREVIOUS_429")

                        total_cu += int(entry.get("cu_cost", 0))
                        if entry.get("run_id") == self.run_id:
                            run_http += 1
                            if "max_run_http" in entry:
                                hist_cap = int(entry["max_run_http"])
                                if hist_cap < effective_max_http:
                                    effective_max_http = hist_cap

                    if run_http >= effective_max_http:
                        raise BudgetExhaustedError(
                            f"RUN_HTTP_BUDGET_EXHAUSTED: run {self.run_id} reached {run_http} >= {effective_max_http}"
                        )

                    if source_label == "key2_rh":
                        if total_cu + cu_cost > self.max_shared_cu:
                            raise BudgetExhaustedError(
                                f"SHARED_CU_BUDGET_EXHAUSTED: total {total_cu} + cost {cu_cost} > {self.max_shared_cu}"
                            )

                    new_run_http = run_http + 1
                    new_total_cu = total_cu + cu_cost
                    rec = {
                        "utc": utc_now(),
                        "source": source_label,
                        "method": method,
                        "cu_cost": cu_cost,
                        "total_cu_after": new_total_cu,
                        "run_id": self.run_id,
                        "run_http_count": new_run_http,
                        "max_run_http": effective_max_http,
                        "pid": os.getpid(),
                    }
                    f.seek(0, os.SEEK_END)
                    f.write(json.dumps(rec) + "\n")
                    f.flush()
                    os.fsync(f.fileno())

                    return {
                        "cumulative_cu": new_total_cu,
                        "cu_cost": cu_cost,
                        "run_http_count": new_run_http,
                        "run_id": self.run_id,
                    }
                finally:
                    fcntl.flock(f.fileno(), fcntl.LOCK_UN)

    def record_429_halt(self, source_label: str) -> None:
        with self._thread_lock:
            self.halted_429 = True
            with open(self.budget_file, "a+") as f:
                fcntl.flock(f.fileno(), fcntl.LOCK_EX)
                try:
                    rec = {
                        "utc": utc_now(),
                        "source": source_label,
                        "halt_429": True,
                        "run_id": self.run_id,
                        "pid": os.getpid(),
                    }
                    f.seek(0, os.SEEK_END)
                    f.write(json.dumps(rec) + "\n")
                    f.flush()
                    os.fsync(f.fileno())
                finally:
                    fcntl.flock(f.fileno(), fcntl.LOCK_UN)

    def get_total_cu(self) -> int:
        if not self.budget_file.exists():
            return 0
        with self._thread_lock:
            with open(self.budget_file, "r") as f:
                fcntl.flock(f.fileno(), fcntl.LOCK_SH)
                try:
                    total_cu = 0
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        entry = json.loads(line)
                        total_cu += int(entry.get("cu_cost", 0))
                    return total_cu
                finally:
                    fcntl.flock(f.fileno(), fcntl.LOCK_UN)

    def get_run_http_count(self, run_id: Optional[str] = None) -> int:
        target_run_id = run_id or self.run_id
        if not self.budget_file.exists():
            return 0
        with self._thread_lock:
            with open(self.budget_file, "r") as f:
                fcntl.flock(f.fileno(), fcntl.LOCK_SH)
                try:
                    count = 0
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        entry = json.loads(line)
                        if entry.get("run_id") == target_run_id and not entry.get("halt_429"):
                            count += 1
                    return count
                finally:
                    fcntl.flock(f.fileno(), fcntl.LOCK_UN)


class StateRpcClient:
    """
    Client for dispatching RPC requests to either key2_rh or home_rh.
    Strictly sanitizes endpoints, checks budget, enforces whitelist.
    """
    def __init__(
        self,
        mode: str,  # "key2" or "auto"
        budget_manager: SharedBudgetManager,
        key2_url: Optional[str] = None,
        home_url: str = HOME_ENDPOINT,
        pacing_interval_sec: float = 1.0,
        stop_event: Optional[threading.Event] = None,
    ):
        if mode not in ("key2", "auto"):
            raise ValueError(f"Invalid mode: {mode}")
        self.mode = mode
        self.budget_manager = budget_manager
        self.home_url = home_url
        validate_home_url(self.home_url)

        self.key2_url = key2_url
        self.key2_secret: Optional[str] = None
        if self.key2_url:
            self.key2_secret = validate_key2_url(self.key2_url)
        elif self.mode == "key2":
            raise ValueError("key2 mode requires STATE_RPC_URL")

        self.pacing_interval_sec = pacing_interval_sec
        self.stop_event = stop_event or threading.Event()
        self.last_call_time: Dict[str, float] = {"key2_rh": 0.0, "home_rh": 0.0}
        self.selection_count = 0

    def dispatch_raw(
        self,
        source_label: str,
        method: str,
        params: list,
        timeout: float = 8.0,
        selection_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Executes a single RPC call to source_label ('key2_rh' or 'home_rh').
        Returns sanitized response dictionary with no secret or real URL.
        """
        if self.stop_event.is_set():
            t = utc_now()
            return {
                "url": source_label,
                "source": source_label,
                "method": method,
                "params": params,
                "request_utc": t,
                "recv_utc": t,
                "roundtrip_ns": 0,
                "http_status": None,
                "raw": {"cancelled_after_stop": True},
                "cu_cost": 0,
                "cumulative_cu": 0,
                "run_http_count": 0,
                "event": "CANCELLED_STOP",
                "selection_id": selection_id,
            }

        if method not in ALLOWED_METHODS:
            raise ValueError(f"Method {method} not in allowlist; fail-closed")

        target_url = self.key2_url if source_label == "key2_rh" else self.home_url
        if not target_url:
            raise ValueError(f"No URL configured for {source_label}")

        # Enforce rate pacing <= 1 rps per source
        elapsed = time.monotonic() - self.last_call_time.get(source_label, 0.0)
        if elapsed < self.pacing_interval_sec:
            wait_time = self.pacing_interval_sec - elapsed
            if self.stop_event.wait(wait_time):
                t = utc_now()
                return {
                    "url": source_label,
                    "source": source_label,
                    "method": method,
                    "params": params,
                    "request_utc": t,
                    "recv_utc": t,
                    "roundtrip_ns": 0,
                    "http_status": None,
                    "raw": {"cancelled_after_stop": True},
                    "cu_cost": 0,
                    "cumulative_cu": 0,
                    "run_http_count": 0,
                    "event": "CANCELLED_STOP",
                    "selection_id": selection_id,
                }

        # Pre-deduct budget atomically
        deduct_info = self.budget_manager.pre_deduct(source_label, method)

        req_payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode("utf-8")
        req = urllib.request.Request(
            target_url,
            data=req_payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        m_start = time.monotonic_ns()
        t_req = utc_now()
        http_status = None
        raw_bytes = b""
        transport_err = None

        try:
            with STRICT_OPENER.open(req, timeout=timeout) as resp:
                http_status = resp.status
                raw_bytes = resp.read()
        except urllib.error.HTTPError as e:
            http_status = e.code
            if 300 <= e.code < 400:
                transport_err = f"HTTP redirect forbidden: code {e.code}"
            else:
                try:
                    raw_bytes = e.read()
                except Exception:
                    raw_bytes = b""
        except Exception as e:
            transport_err = sanitize_str(str(e), self.key2_secret)
        finally:
            self.last_call_time[source_label] = time.monotonic()

        m_end = time.monotonic_ns()
        roundtrip_ns = m_end - m_start
        t_recv = utc_now()

        # Check for 429
        if http_status == 429:
            self.budget_manager.record_429_halt(source_label)
            self.stop_event.set()

        # Parse JSON
        parsed = None
        if raw_bytes:
            try:
                parsed = json.loads(raw_bytes.decode("utf-8"))
            except Exception:
                parsed = {"_raw_text": sanitize_str(raw_bytes.decode("utf-8", "replace"), self.key2_secret)}
        elif transport_err:
            parsed = {"transport_error": transport_err}

        parsed_sanitized = sanitize_obj(parsed, self.key2_secret)

        # Check if 429 in parsed body error
        if isinstance(parsed_sanitized, dict) and "error" in parsed_sanitized:
            err_msg = str(parsed_sanitized.get("error", "")).lower()
            if "rate limit" in err_msg or "too many requests" in err_msg:
                self.budget_manager.record_429_halt(source_label)
                self.stop_event.set()

        res = {
            "url": source_label,
            "source": source_label,
            "method": method,
            "params": params,
            "request_utc": t_req,
            "recv_utc": t_recv,
            "start_monotonic_ns": m_start,
            "monotonic_ns": m_end,
            "roundtrip_ns": roundtrip_ns,
            "http_status": http_status,
            "raw": parsed_sanitized,
            "cu_cost": deduct_info["cu_cost"],
            "cumulative_cu": deduct_info["cumulative_cu"],
            "run_http_count": deduct_info["run_http_count"],
            "selection_id": selection_id,
        }
        return res

    def select_source(self) -> Dict[str, Any]:
        """
        Source selection algorithm:
        In key2 mode:
            Always uses key2_rh. No network calls to home_rh.
            Verifies key2_rh eth_chainId == 4663 ('0x1237') and no error.
        In auto mode:
            Probe key2 head + home syncing + home head.
            Home 401/403 triggers immediate stop, NEVER fallback.
            Home is selected ONLY IF:
                home chainId == 4663 ('0x1237') and no error
                AND home eth_syncing is False and no error
                AND abs(key2_head - home_head) <= AUTO_HOME_MAX_HEAD_GAP
            Otherwise fall back to key2_rh (larger lag, syncing=True, or home unreachable).
            If key2_rh chainId != 4663 or error present, fail-closed.
        Returns:
            Selection record containing 'probes' list for ledger recording.
        """
        self.selection_count += 1
        selection_id = f"sel_{int(time.time() * 1000)}_{self.selection_count}"
        checked_at = utc_now()
        probes: List[Dict[str, Any]] = []

        if self.mode == "key2":
            resp_chain = self.dispatch_raw("key2_rh", "eth_chainId", [], selection_id=selection_id)
            probes.append(resp_chain)
            raw = resp_chain.get("raw")
            chain_ok = (
                resp_chain.get("http_status") == 200
                and is_rpc_response_ok(raw)
                and raw.get("result") == CHAIN_ID_HEX
            )
            return {
                "selection_id": selection_id,
                "mode": "key2",
                "selected_source": "key2_rh",
                "key2_chain_ok": chain_ok,
                "chain_id_result": raw.get("result") if isinstance(raw, dict) else None,
                "checked_at": checked_at,
                "home_checked": False,
                "home_head": None,
                "key2_head": None,
                "head_diff": None,
                "decision_reason": "FORCED_KEY2_MODE",
                "probes": probes,
                "auth_error": False,
            }

        # AUTO MODE
        # 1. key2 chainId & blockNumber
        resp_k2_chain = self.dispatch_raw("key2_rh", "eth_chainId", [], selection_id=selection_id)
        probes.append(resp_k2_chain)
        raw_k2_chain = resp_k2_chain.get("raw")
        k2_chain_ok = (
            resp_k2_chain.get("http_status") == 200
            and is_rpc_response_ok(raw_k2_chain)
            and raw_k2_chain.get("result") == CHAIN_ID_HEX
        )
        if not k2_chain_ok:
            return {
                "selection_id": selection_id,
                "mode": "auto",
                "selected_source": None,
                "key2_chain_ok": False,
                "checked_at": checked_at,
                "decision_reason": "KEY2_CHAIN_ID_INVALID_FAIL_CLOSED",
                "probes": probes,
                "auth_error": False,
            }

        resp_k2_block = self.dispatch_raw("key2_rh", "eth_blockNumber", [], selection_id=selection_id)
        probes.append(resp_k2_block)
        k2_head_raw = resp_k2_block.get("raw", {}).get("result") if is_rpc_response_ok(resp_k2_block.get("raw")) else None
        k2_head = int(k2_head_raw, 16) if isinstance(k2_head_raw, str) and k2_head_raw.startswith("0x") else None

        # 2. home chainId, syncing & blockNumber
        home_selected = False
        decision_reason = "HOME_QUALIFICATION_FAILED_FALLBACK_KEY2"
        home_head = None
        head_diff = None
        home_chain_ok = False
        home_syncing_false = False
        auth_error = False

        # Probe home chain
        resp_home_chain = self.dispatch_raw("home_rh", "eth_chainId", [], selection_id=selection_id)
        probes.append(resp_home_chain)
        if resp_home_chain.get("http_status") in (401, 403):
            auth_error = True
            decision_reason = f"HOME_AUTH_ERROR_FAIL_STOP: http {resp_home_chain.get('http_status')}"
        elif resp_home_chain.get("http_status") == 429:
            decision_reason = "STOP_429"
        else:
            raw_h_chain = resp_home_chain.get("raw")
            home_chain_ok = (
                resp_home_chain.get("http_status") == 200
                and is_rpc_response_ok(raw_h_chain)
                and raw_h_chain.get("result") == CHAIN_ID_HEX
            )

            # Probe home syncing
            resp_home_sync = self.dispatch_raw("home_rh", "eth_syncing", [], selection_id=selection_id)
            probes.append(resp_home_sync)
            if resp_home_sync.get("http_status") in (401, 403):
                auth_error = True
                decision_reason = f"HOME_AUTH_ERROR_FAIL_STOP: http {resp_home_sync.get('http_status')}"
            elif resp_home_sync.get("http_status") == 429:
                decision_reason = "STOP_429"
            else:
                raw_h_sync = resp_home_sync.get("raw")
                home_syncing_false = (
                    resp_home_sync.get("http_status") == 200
                    and is_rpc_response_ok(raw_h_sync)
                    and raw_h_sync.get("result") is False
                )

                # Probe home blockNumber
                resp_home_block = self.dispatch_raw("home_rh", "eth_blockNumber", [], selection_id=selection_id)
                probes.append(resp_home_block)
                if resp_home_block.get("http_status") in (401, 403):
                    auth_error = True
                    decision_reason = f"HOME_AUTH_ERROR_FAIL_STOP: http {resp_home_block.get('http_status')}"
                elif resp_home_block.get("http_status") == 429:
                    decision_reason = "STOP_429"
                else:
                    raw_h_block = resp_home_block.get("raw")
                    home_head_raw = raw_h_block.get("result") if is_rpc_response_ok(raw_h_block) else None
                    home_head = int(home_head_raw, 16) if isinstance(home_head_raw, str) and home_head_raw.startswith("0x") else None

                    if k2_head is not None and home_head is not None:
                        head_diff = abs(k2_head - home_head)

                    if home_chain_ok and home_syncing_false and head_diff is not None and head_diff <= AUTO_HOME_MAX_HEAD_GAP:
                        home_selected = True
                        decision_reason = (
                            f"HOME_QUALIFIED: diff={head_diff} <= {AUTO_HOME_MAX_HEAD_GAP}, "
                            "syncing=false, chain=4663"
                        )
                    else:
                        decision_reason = (
                            f"HOME_UNQUALIFIED: chain_ok={home_chain_ok}, syncing_false={home_syncing_false}, "
                            f"diff={head_diff}; fallback to key2_rh"
                        )

        return {
            "selection_id": selection_id,
            "mode": "auto",
            "selected_source": None if auth_error else ("home_rh" if home_selected else "key2_rh"),
            "key2_chain_ok": True,
            "home_chain_ok": home_chain_ok,
            "home_syncing_false": home_syncing_false,
            "key2_head": k2_head,
            "home_head": home_head,
            "head_diff": head_diff,
            "checked_at": checked_at,
            "decision_reason": decision_reason,
            "auth_error": auth_error,
            "probes": probes,
        }
