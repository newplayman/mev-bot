#!/usr/bin/env python3
"""G3c Watchlist Precompute Daemon: offline background pricer for Morpho Blue positions.

Periodically pulls approved Morpho Blue borrowing positions with HF < 1.05 from
Morpho Blue API (GraphQL), sizes liquidations using position_pricer_b at the latest head
block, and persists sized quotes to ~/base/c112/s0/watchlist_cache.jsonl.
Triggered candidate loop (s0_candidate_loop.py) looks up this cache for zero-RPC repricing.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import inspect
import os
import re
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

def sanitize_key_materials(text: str) -> str:
    """Redact API keys, tokens, hex private keys, and sensitive auth data from text."""
    if not text:
        return ""
    # Redact hex private keys (64 hex characters preceded by 0x)
    text = re.sub(r"0x[0-9a-fA-F]{64}", "0x[REDACTED_KEY]", text)
    # Redact URL query params: key, apiKey, token, secret, etc.
    text = re.sub(r"(?i)(api[-_]?key|key|token|secret|password|auth|bearer)=([^&\s\"\'\\]+)", r"\1=[REDACTED]", text)
    # Redact URL path keys: /v2/<key>, /rpc/<key> (keys with >=20 alphanumeric/dash characters)
    text = re.sub(r"(/(?:v[1-9]|rpc|api)/)([a-zA-Z0-9_-]{20,})", r"\1[REDACTED_PATH_KEY]", text)
    # Redact Authorization header
    text = re.sub(r"(?i)bearer\s+[a-zA-Z0-9_\-\.]+", "Bearer [REDACTED]", text)
    return text

def _read_last_known_heartbeat(heartbeat_file: Path) -> dict[str, Any]:
    if not heartbeat_file.is_file():
        return {}
    try:
        old_hb = json.loads(heartbeat_file.read_text(encoding="utf-8"))
        return {
            "loop_index": old_hb.get("loop_index"),
            "status": old_hb.get("status"),
            "watchlist_size": old_hb.get("watchlist_size"),
            "coverage": old_hb.get("coverage"),
            "groups": old_hb.get("groups"),
            "rpc_requests_count": old_hb.get("rpc_requests_count"),
            "timestamp_utc": old_hb.get("timestamp_utc"),
        }
    except Exception:
        return {}


_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

try:
    from research import multicall_batch as mb
    from research import position_pricer_a as pa
    from research import position_pricer_b as pb
    from research.route_quote_producer import GateTrip, QuoteProducer, RpcFailure, RpcTimeout, SerializedRpc
    from research.schema_validation import read_registry
    from research import schema_validation as sv
    from research import host_rpc_guard
except ModuleNotFoundError:
    import multicall_batch as mb
    import position_pricer_a as pa
    import position_pricer_b as pb
    from route_quote_producer import GateTrip, QuoteProducer, RpcFailure, RpcTimeout, SerializedRpc
    from schema_validation import read_registry
    import schema_validation as sv
    import host_rpc_guard

MORPHO_GRAPHQL_URL = "https://blue-api.morpho.org/graphql"
DEFAULT_USER_AGENT = "C112-Watchlist-Precompute/1.0"
DEFAULT_INTERVAL_S = 300.0
DEFAULT_POLL_INTERVAL_S = 2.0
DEFAULT_MAX_RPS = 1.0
DEFAULT_REQUESTS_PER_ROUND = 450
RATE_LIMIT_429_SLEEP_S = 600.0  # 10 minutes sleep on 429
GRAPHQL_MIN_INTERVAL_S = 10.0
HF_WATCH_THRESHOLD = 1.05
MAX_GRAPHQL_PAGE_SIZE = 100
POOL_TTL_24H_S = 86400
DEFAULT_MAX_PAGES = 20
DEFAULT_PAGINATION_DEADLINE_S = 180.0


class WatchlistStopped(Exception):
    """Raised when daemon stop is signaled via stop_event or stop_file."""


class WatchlistHeartbeatFault(Exception):
    """Raised when heartbeat persistence fails (wb_fault)."""


def check_stop_requested(stop_event: Any = None, stop_file: Path | None = None) -> bool:
    """Check whether daemon termination has been signaled via event or file."""
    if stop_event is not None and getattr(stop_event, "is_set", lambda: False)():
        return True
    if stop_file is not None and isinstance(stop_file, Path) and stop_file.is_file():
        return True
    return False


def validate_pagination_bounds(max_pages: Any, pagination_deadline_s: Any) -> tuple[int, float]:
    """Validate pagination bounding limits, strictly rejecting bool, non-numeric, NaN, inf, None, and non-positive values."""
    if isinstance(max_pages, bool) or not isinstance(max_pages, int):
        raise ValueError(f"max_pages must be an integer, got {type(max_pages).__name__}: {max_pages}")
    if max_pages <= 0:
        raise ValueError(f"max_pages must be positive integer > 0, got {max_pages}")

    if isinstance(pagination_deadline_s, bool) or not isinstance(pagination_deadline_s, (int, float)):
        raise ValueError(
            f"pagination_deadline_s must be numeric, got {type(pagination_deadline_s).__name__}: {pagination_deadline_s}"
        )
    if math.isnan(pagination_deadline_s) or math.isinf(pagination_deadline_s) or pagination_deadline_s <= 0.0:
        raise ValueError(f"pagination_deadline_s must be positive finite number > 0, got {pagination_deadline_s}")
    return int(max_pages), float(pagination_deadline_s)


def _dispatch_error_cb(
    progress_cb: Any,
    current_page: int,
    skip: int,
    exc: Exception,
    stop_event: Any = None,
    stop_file: Path | None = None,
) -> None:
    """Safely invoke progress callback on error without swallowing faults or leaking sensitive materials."""
    if progress_cb:
        try:
            progress_cb(stage="error", current_page=current_page, skip=skip, exc=exc)
        except (WatchlistStopped, WatchlistHeartbeatFault):
            raise
        except Exception as cb_exc:
            safe_msg = sanitize_key_materials(str(cb_exc))
            raise WatchlistHeartbeatFault(f"Heartbeat write fault during error callback: {safe_msg}") from cb_exc
    if check_stop_requested(stop_event, stop_file):
        raise WatchlistStopped(f"STOP requested during error handling on page {current_page}")



APPROVED_ENDPOINTS = (
    "https://base-rpc.publicnode.com",
    "https://base.drpc.org",
)


class SharedRpcGate(SerializedRpc):
    """Shared rate gate: <=1 rps, 1 concurrency, halts 10 min on 429 across consumers, rotates on 525/403."""

    def __init__(
        self,
        url: str | list[str] | tuple[str, ...] | None = None,
        max_rps: float = DEFAULT_MAX_RPS,
        timeout_s: float = 12.0,
        endpoints: list[str] | tuple[str, ...] | None = None,
    ):
        target_eps = endpoints if endpoints is not None else url
        if target_eps is None:
            self.endpoints = list(APPROVED_ENDPOINTS)
        elif isinstance(target_eps, (list, tuple)):
            self.endpoints = list(target_eps)
        else:
            # Single url string
            if target_eps in APPROVED_ENDPOINTS:
                self.endpoints = [target_eps] + [ep for ep in APPROVED_ENDPOINTS if ep != target_eps]
            else:
                self.endpoints = [target_eps]
        self.current_idx = 0
        super().__init__(self.endpoints[0], max_rps=max_rps, timeout_s=timeout_s)
        self.rate_limit_until: float = 0.0
        self.hour_cap = host_rpc_guard.get_effective_hourly_cap()  # c2: host-level hard cap <= 2400 per rolling hour
        self.hour_sends: list[float] = []
        self.log: list[dict[str, Any]] = []
        self._active_budget_tracker: Any = None
        self._budget_lock = threading.RLock()

    def _rotate_endpoint(self, reason: str = "") -> str:
        self.current_idx = (self.current_idx + 1) % len(self.endpoints)
        self.url = self.endpoints[self.current_idx]
        return self.url

    def trip_429(self, duration_s: float = RATE_LIMIT_429_SLEEP_S) -> None:
        self.rate_limit_until = time.monotonic() + duration_s

    def is_rate_limited(self) -> bool:
        return time.monotonic() < self.rate_limit_until

    def request(self, method: str, params: list[Any]) -> Any:
        now = time.monotonic()
        if now < self.rate_limit_until:
            wait_s = self.rate_limit_until - now
            raise GateTrip(f"HTTP 429 rate limit active; cooldown remaining {wait_s:.1f}s")

        attempts = 0
        max_attempts = len(self.endpoints)
        last_exc: Exception | None = None

        while attempts < max_attempts:
            attempts += 1
            current_url = self.url
            host = host_rpc_guard.extract_host(current_url)

            # 1. Local ban check (no socket connection, does NOT consume attempt budget)
            if host_rpc_guard.is_banned(host):
                if len(self.endpoints) > 1:
                    self._rotate_endpoint(reason=f"Host {host} is locally banned")
                    continue
                raise GateTrip(f"Host banned: {host}")

            # 2. Check row budget before dispatch (if tracked)
            tracker = getattr(self, "_active_budget_tracker", None)
            if tracker is not None:
                if tracker.round_requests >= tracker.max_requests:
                    raise pb.BudgetExhausted(f"request cap {tracker.max_requests} reached for this round; no further requests")

            # 3. Atomically check and reserve hourly budget in durable state (failclosed on corrupt/overlimit)
            now_real = time.time()
            host_rpc_guard.reserve_hourly_request(now_real, max_cap=self.hour_cap)
            self.hour_sends.append(time.monotonic())

            # 4. Increment row budget upon actual physical attempt
            if tracker is not None:
                tracker.round_requests += 1
                if getattr(tracker, "persistence_cb", None):
                    try:
                        tracker.persistence_cb(tracker.round_requests)
                    except Exception as exc:
                        raise GateTrip(f"failed to persist row budget before dispatch: {exc}") from exc

            entry: dict[str, Any] = {"method": method, "params": params}
            self.log.append(entry)
            del self.log[:-2000]

            try:
                result = super().request(method, params)
                entry["result"] = result
                return result
            except host_rpc_guard.HostBanned as exc:
                last_exc = exc
                if len(self.endpoints) > 1:
                    self._rotate_endpoint(reason=str(exc))
                    continue
                raise GateTrip(f"Host banned: {exc}") from exc
            except GateTrip as exc:
                exc_str = str(exc)
                if "429" in exc_str.lower() or "rate limit" in exc_str.lower():
                    self.trip_429()
                raise
            except RpcFailure as exc:
                last_exc = exc
                entry["error"] = str(exc)[:300]
                exc_str = str(exc)
                if "525" in exc_str or "handshake" in exc_str.lower() or "403" in exc_str:
                    if len(self.endpoints) > 1:
                        self._rotate_endpoint(reason=f"failure on {current_url}: {exc}")
                        continue
                raise

        if last_exc:
            raise RpcFailure(f"all approved endpoints exhausted: {last_exc}")
        raise RpcFailure("all approved endpoints exhausted")


class RoundBudgetedRpc:
    """Wraps a shared SerializedRpc gate, resetting request budget per round while gate state is shared."""

    def __init__(
        self,
        gate: Any,
        max_requests: int = pb.MAX_REQUESTS,
        initial_requests: int = 0,
        persistence_cb: Any = None,
    ):
        self.gate = gate
        self.max_requests = max_requests
        self.round_requests = initial_requests
        self.persistence_cb = persistence_cb
        self._budget_lock = getattr(gate, "_budget_lock", threading.RLock())
        self.log: list[dict[str, Any]] = []

    def reset_round_budget(
        self,
        max_requests: int | None = None,
        initial_requests: int = 0,
        persistence_cb: Any = None,
    ) -> None:
        self.round_requests = initial_requests
        if max_requests is not None:
            self.max_requests = max_requests
        if persistence_cb is not None:
            self.persistence_cb = persistence_cb

    @property
    def remaining_budget(self) -> int:
        return max(0, self.max_requests - self.round_requests)

    @property
    def seq(self) -> int:
        return getattr(self.gate, "seq", 0)

    @property
    def max_active(self) -> int:
        return getattr(self.gate, "max_active", 0)

    @property
    def active(self) -> int:
        return getattr(self.gate, "active", 0)

    @property
    def lock(self) -> Any:
        return getattr(self.gate, "lock", None)

    def request(self, method: str, params: list[Any]) -> Any:
        with self._budget_lock:
            return self._request_with_budget(method, params)

    def _request_with_budget(self, method: str, params: list[Any]) -> Any:
        if self.round_requests >= self.max_requests:
            raise pb.BudgetExhausted(f"request cap {self.max_requests} reached for this round; no further requests")
        old_tracker = getattr(self.gate, "_active_budget_tracker", None)
        self.gate._active_budget_tracker = self
        prev_requests = self.round_requests
        try:
            return self.gate.request(method, params)
        finally:
            self.gate._active_budget_tracker = old_tracker
            if not isinstance(self.gate, SharedRpcGate) and self.round_requests == prev_requests:
                self.round_requests += 1
                if self.persistence_cb:
                    try:
                        self.persistence_cb(self.round_requests)
                    except Exception as exc:
                        raise GateTrip(f"failed to persist row budget: {exc}") from exc


class MorphoApiError(Exception):
    """Fatal error from Morpho GraphQL API (4xx, 5xx, or GraphQL validation failure)."""


class MorphoApiPaginationLimit(MorphoApiError):
    """Fatal error when pagination reaches max_pages or pagination_deadline before full completion."""


class MorphoApiClient:
    """Morpho Blue GraphQL client adhering to C112 gate: >=10s gap, 1 concurrency, 4xx halt."""

    def __init__(
        self,
        endpoint: str = MORPHO_GRAPHQL_URL,
        user_agent: str = DEFAULT_USER_AGENT,
        min_interval_s: float = GRAPHQL_MIN_INTERVAL_S,
        max_pages: int = DEFAULT_MAX_PAGES,
        pagination_deadline_s: float = DEFAULT_PAGINATION_DEADLINE_S,
    ):
        self.endpoint = endpoint
        self.user_agent = user_agent
        self.min_interval_s = min_interval_s
        max_p, deadline_s = validate_pagination_bounds(max_pages, pagination_deadline_s)
        self.max_pages = max_p
        self.pagination_deadline_s = deadline_s
        self.last_request_time: float = 0.0
        self.diagnostics: dict[str, Any] = {
            "pages_attempted": 0,
            "socket_attempts": 0,
            "local_wait_s": 0.0,
            "guard_acquire_s": 0.0,
            "total_duration_s": 0.0,
            "last_error_stage": None,
        }

    def reset_round_diagnostics(self) -> None:
        self.diagnostics = {
            "pages_attempted": 0,
            "socket_attempts": 0,
            "local_wait_s": 0.0,
            "guard_acquire_s": 0.0,
            "total_duration_s": 0.0,
            "last_error_stage": None,
        }

    def query(
        self,
        query_str: str,
        variables: dict[str, Any] | None = None,
        progress_cb: Any = None,
        stop_event: Any = None,
        stop_file: Path | None = None,
        deadline_mono: float | None = None,
        current_page: int = 1,
        skip: int = 0,
    ) -> dict[str, Any]:
        t0 = time.monotonic()
        if check_stop_requested(stop_event, stop_file):
            raise WatchlistStopped(f"STOP requested before page {current_page} query")
        if deadline_mono is not None and time.monotonic() >= deadline_mono:
            raise MorphoApiPaginationLimit(f"Pagination deadline exceeded before page {current_page} query")

        self.diagnostics["pages_attempted"] += 1
        self.diagnostics["last_error_stage"] = "local_wait"
        if progress_cb:
            try:
                progress_cb(stage="local_wait", current_page=current_page, skip=skip)
            except (WatchlistStopped, WatchlistHeartbeatFault):
                raise
            except Exception as exc:
                safe_msg = sanitize_key_materials(str(exc))
                raise WatchlistHeartbeatFault(f"Heartbeat write fault during local_wait: {safe_msg}") from exc

        now = time.time()
        elapsed = now - self.last_request_time
        if elapsed < self.min_interval_s and self.last_request_time > 0:
            wait_s = self.min_interval_s - elapsed
            t_sleep_start = time.monotonic()
            remaining_wait = wait_s
            while remaining_wait > 0:
                if check_stop_requested(stop_event, stop_file):
                    self.diagnostics["local_wait_s"] += (time.monotonic() - t_sleep_start)
                    raise WatchlistStopped(f"STOP requested during local_wait on page {current_page}")
                if deadline_mono is not None and time.monotonic() >= deadline_mono:
                    self.diagnostics["local_wait_s"] += (time.monotonic() - t_sleep_start)
                    raise MorphoApiPaginationLimit(f"Pagination deadline exceeded during local_wait on page {current_page}")
                step = min(remaining_wait, 0.1)
                if stop_event is not None and hasattr(stop_event, "wait"):
                    if stop_event.wait(step):
                        self.diagnostics["local_wait_s"] += (time.monotonic() - t_sleep_start)
                        raise WatchlistStopped(f"STOP requested during local_wait on page {current_page}")
                else:
                    time.sleep(step)
                remaining_wait = wait_s - (time.monotonic() - t_sleep_start)
            self.diagnostics["local_wait_s"] += (time.monotonic() - t_sleep_start)

        if check_stop_requested(stop_event, stop_file):
            raise WatchlistStopped(f"STOP requested after local_wait on page {current_page}")
        if deadline_mono is not None and time.monotonic() >= deadline_mono:
            raise MorphoApiPaginationLimit(f"Pagination deadline exceeded after local_wait on page {current_page}")

        payload = {"query": query_str, "variables": variables or {}}
        data_bytes = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            self.endpoint,
            data=data_bytes,
            headers={"Content-Type": "application/json", "User-Agent": self.user_agent},
        )

        body: dict[str, Any] = {}
        t_acq_start = time.monotonic()
        try:
            self.diagnostics["last_error_stage"] = "guard_acquire"
            if progress_cb:
                try:
                    progress_cb(stage="guard_acquire", current_page=current_page, skip=skip)
                except (WatchlistStopped, WatchlistHeartbeatFault):
                    raise
                except Exception as exc:
                    safe_msg = sanitize_key_materials(str(exc))
                    raise WatchlistHeartbeatFault(f"Heartbeat write fault during guard_acquire: {safe_msg}") from exc

            try:
                with host_rpc_guard.acquire(self.endpoint, min_interval=self.min_interval_s, timeout_s=15.0):
                    self.diagnostics["guard_acquire_s"] += (time.monotonic() - t_acq_start)
                    if check_stop_requested(stop_event, stop_file):
                        raise WatchlistStopped(f"STOP requested after guard acquire before socket on page {current_page}")
                    if deadline_mono is not None and time.monotonic() >= deadline_mono:
                        raise MorphoApiPaginationLimit(f"Pagination deadline exceeded after guard acquire on page {current_page}")

                    self.diagnostics["last_error_stage"] = "socket_urlopen"
                    if progress_cb:
                        try:
                            progress_cb(stage="socket_urlopen", current_page=current_page, skip=skip)
                        except (WatchlistStopped, WatchlistHeartbeatFault):
                            raise
                        except Exception as exc:
                            safe_msg = sanitize_key_materials(str(exc))
                            raise WatchlistHeartbeatFault(f"Heartbeat write fault during socket_urlopen: {safe_msg}") from exc

                    # Strictly re-check STOP and deadline after progress_cb before opening socket
                    if check_stop_requested(stop_event, stop_file):
                        raise WatchlistStopped(f"STOP requested after socket progress_cb on page {current_page}")
                    if deadline_mono is not None and time.monotonic() >= deadline_mono:
                        raise MorphoApiPaginationLimit(f"Pagination deadline exceeded after socket progress_cb on page {current_page}")

                    self.last_request_time = time.time()
                    self.diagnostics["socket_attempts"] += 1
                    with urllib.request.urlopen(req, timeout=30) as resp:
                        self.diagnostics["last_error_stage"] = "read_parse_body"
                        body = json.loads(resp.read().decode("utf-8"))
            except (WatchlistStopped, MorphoApiPaginationLimit, WatchlistHeartbeatFault):
                raise
            except Exception:
                if self.diagnostics["last_error_stage"] == "guard_acquire":
                    self.diagnostics["guard_acquire_s"] += (time.monotonic() - t_acq_start)
                raise
        except (WatchlistStopped, MorphoApiPaginationLimit, WatchlistHeartbeatFault):
            raise
        except host_rpc_guard.HostBanned as exc:
            _dispatch_error_cb(progress_cb, current_page, skip, exc, stop_event, stop_file)
            raise MorphoApiError(f"Host banned: {exc}") from exc
        except host_rpc_guard.GateTrip as exc:
            _dispatch_error_cb(progress_cb, current_page, skip, exc, stop_event, stop_file)
            raise
        except urllib.error.HTTPError as exc:
            if host_rpc_guard.is_rate_limit_error(exc):
                host_rpc_guard.report_rate_limit(self.endpoint, reason=f"HTTP {exc.code} rate limit")
            _dispatch_error_cb(progress_cb, current_page, skip, exc, stop_event, stop_file)
            # 4xx or 5xx must stop immediately without retry
            raise MorphoApiError(f"HTTP Error {exc.code}: {exc.reason}") from exc
        except urllib.error.URLError as exc:
            _dispatch_error_cb(progress_cb, current_page, skip, exc, stop_event, stop_file)
            raise MorphoApiError(f"Network error: {exc.reason}") from exc
        finally:
            self.diagnostics["total_duration_s"] += (time.monotonic() - t0)

        if body.get("errors"):
            self.diagnostics["last_error_stage"] = "graphql_errors"
            if host_rpc_guard.is_rate_limit_error(body.get("errors")):
                host_rpc_guard.report_rate_limit(self.endpoint, reason=f"GraphQL rate limit error: {str(body.get('errors'))[:100]}")
            err_exc = MorphoApiError(f"GraphQL errors: {body['errors']}")
            _dispatch_error_cb(progress_cb, current_page, skip, err_exc, stop_event, stop_file)
            raise err_exc

        self.diagnostics["last_error_stage"] = "page_received"
        if progress_cb:
            try:
                progress_cb(stage="page_received", current_page=current_page, skip=skip, body=body)
            except (WatchlistStopped, WatchlistHeartbeatFault):
                raise
            except Exception as exc:
                safe_msg = sanitize_key_materials(str(exc))
                raise WatchlistHeartbeatFault(f"Heartbeat write fault after page_received: {safe_msg}") from exc

        self.diagnostics["last_error_stage"] = "success"
        return body.get("data", {})

    def fetch_watchlist_positions(
        self,
        market_ids: list[str],
        progress_cb: Any = None,
        stop_event: Any = None,
        stop_file: Path | None = None,
        max_pages: int | None = None,
        pagination_deadline_s: float | None = None,
    ) -> list[dict[str, Any]]:
        """Fetch borrow positions with HF < 1.05 for given approved market unique keys."""
        self.reset_round_diagnostics()
        if not market_ids:
            return []

        effective_max_pages = max_pages if max_pages is not None else self.max_pages
        effective_deadline_s = pagination_deadline_s if pagination_deadline_s is not None else self.pagination_deadline_s
        effective_max_pages, effective_deadline_s = validate_pagination_bounds(effective_max_pages, effective_deadline_s)
        round_start_mono = time.monotonic()
        deadline_mono = round_start_mono + effective_deadline_s

        if check_stop_requested(stop_event, stop_file):
            raise WatchlistStopped("STOP requested before fetch_watchlist_positions")

        if progress_cb:
            try:
                progress_cb(stage="starting", current_page=0, skip=0)
            except (WatchlistStopped, WatchlistHeartbeatFault):
                raise
            except Exception as exc:
                safe_msg = sanitize_key_materials(str(exc))
                raise WatchlistHeartbeatFault(f"Heartbeat write fault during starting: {safe_msg}") from exc

        query_str = """
query($marketIds: [String!], $first: Int!, $skip: Int!) {
  marketPositions(
    first: $first
    skip: $skip
    where: {
      chainId_in: [8453]
      marketUniqueKey_in: $marketIds
      borrowShares_gte: 1
      healthFactor_lte: 1.05
    }
  ) {
    pageInfo { countTotal count skip limit }
    items {
      healthFactor
      user { address }
      market { marketId }
      state {
        borrowShares
        borrowAssets
        collateral
      }
    }
  }
}
"""
        positions: list[dict[str, Any]] = []
        skip = 0
        page = 0
        while True:
            page += 1
            if check_stop_requested(stop_event, stop_file):
                raise WatchlistStopped(f"STOP requested before page {page}")
            if page > effective_max_pages:
                raise MorphoApiPaginationLimit(
                    f"Pagination max_pages={effective_max_pages} reached before completion (skip={skip})"
                )
            if time.monotonic() >= deadline_mono:
                raise MorphoApiPaginationLimit(
                    f"Pagination deadline={effective_deadline_s}s reached before page {page} (skip={skip})"
                )

            vars_dict = {
                "marketIds": market_ids,
                "first": MAX_GRAPHQL_PAGE_SIZE,
                "skip": skip,
            }
            data = self.query(
                query_str,
                vars_dict,
                progress_cb=progress_cb,
                stop_event=stop_event,
                stop_file=stop_file,
                deadline_mono=deadline_mono,
                current_page=page,
                skip=skip,
            )
            mp = data.get("marketPositions") or {}
            items = mp.get("items") or []
            if not items:
                break

            for item in items:
                hf = item.get("healthFactor")
                if hf is None:
                    continue
                try:
                    hf_float = float(hf)
                except (ValueError, TypeError):
                    continue

                if hf_float < HF_WATCH_THRESHOLD:
                    user_addr = (item.get("user") or {}).get("address", "")
                    m_id = (item.get("market") or {}).get("marketId", "")
                    state = item.get("state") or {}
                    borrow_shares = int(state.get("borrowShares") or 0)
                    if user_addr and m_id and borrow_shares > 0:
                        positions.append({
                            "market_id": m_id.lower(),
                            "borrower": user_addr.lower(),
                            "health_factor": hf_float,
                            "borrow_shares": borrow_shares,
                            "borrow_assets": int(state.get("borrowAssets") or 0),
                            "collateral": int(state.get("collateral") or 0),
                        })

            page_info = mp.get("pageInfo") or {}
            count_total = page_info.get("countTotal")
            skip += len(items)
            if count_total is not None and skip >= count_total:
                break
            if len(items) < MAX_GRAPHQL_PAGE_SIZE:
                break

        return positions


DEFAULT_TOKEN_DECIMALS: dict[str, int] = {
    "usdc": 6,
    "eurc": 6,
    "weth": 18,
    "cbbtc": 8,
}

DEFAULT_TOKEN_PRICES: dict[str, float] = {
    "usdc": 1.0,
    "eurc": 1.0,
    "weth": 2500.0,
    "cbbtc": 80000.0,
}


def load_approved_market_ids(registry_path: Path) -> list[str]:
    """Extract approved market IDs from collateral registry."""
    if not registry_path.is_file():
        return []

    try:
        content = registry_path.read_text(encoding="utf-8").strip()
        if not content:
            return []

        market_ids: list[str] = []
        if content.startswith("{"):
            reg_dict = json.loads(content)
            markets = reg_dict.get("markets", [])
            for m in markets:
                if m.get("review_status") == "approved":
                    mid = m.get("market_id")
                    if mid:
                        market_ids.append(mid.lower())
        else:
            for line in content.splitlines():
                if not line.strip():
                    continue
                row = json.loads(line)
                if row.get("review_status") == "approved":
                    mid = row.get("market_id")
                    if mid:
                        market_ids.append(mid.lower())

        return sorted(set(market_ids))
    except Exception:
        return []


def load_approved_markets_info(registry_path: Path) -> dict[str, dict[str, Any]]:
    """Extract approved markets info (loan token symbol, decimals, reference price) from collateral registry."""
    if not registry_path.is_file():
        return {}

    try:
        content = registry_path.read_text(encoding="utf-8").strip()
        if not content:
            return {}

        markets_info: dict[str, dict[str, Any]] = {}
        if content.startswith("{"):
            reg_dict = json.loads(content)
            markets = reg_dict.get("markets", [])
            for m in markets:
                if m.get("review_status") == "approved":
                    mid = m.get("market_id")
                    if mid:
                        p = m.get("market_params") or {}
                        markets_info[mid.lower()] = {
                            "market_id": mid.lower(),
                            "loan_token": str(p.get("loan_token", "")).lower(),
                            "loan_token_symbol": p.get("loan_token_symbol", "USDC"),
                            "loan_token_decimals": int(p.get("loan_token_decimals", 6)),
                            "loan_token_usd": p.get("loan_token_usd"),
                        }
        else:
            for line in content.splitlines():
                if not line.strip():
                    continue
                row = json.loads(line)
                if row.get("review_status") == "approved":
                    mid = row.get("market_id")
                    if mid:
                        p = row.get("market_params") or {}
                        markets_info[mid.lower()] = {
                            "market_id": mid.lower(),
                            "loan_token": str(p.get("loan_token", "")).lower(),
                            "loan_token_symbol": p.get("loan_token_symbol", "USDC"),
                            "loan_token_decimals": int(p.get("loan_token_decimals", 6)),
                            "loan_token_usd": p.get("loan_token_usd"),
                        }

        return markets_info
    except Exception:
        return {}


def estimate_position_borrow_usd(
    borrow_assets: int,
    market_id: str,
    markets_info: dict[str, dict[str, Any]] | None = None,
    known_prices: dict[str, float] | None = None,
) -> float:
    """Estimate borrow USD using USDC/EURC~1, WETH/cbBTC from known/registry/default price."""
    info = (markets_info or {}).get(market_id.lower(), {})
    symbol = str(info.get("loan_token_symbol", "USDC")).lower()
    decimals = int(info.get("loan_token_decimals", DEFAULT_TOKEN_DECIMALS.get(symbol, 6)))

    price_usd = 1.0
    if known_prices and symbol in known_prices:
        price_usd = float(known_prices[symbol])
    elif "loan_token_usd" in info and info["loan_token_usd"] is not None:
        price_usd = float(info["loan_token_usd"])
    elif symbol in DEFAULT_TOKEN_PRICES:
        price_usd = DEFAULT_TOKEN_PRICES[symbol]

    return (borrow_assets / (10 ** decimals)) * price_usd


def filter_dust_positions(
    positions: list[dict[str, Any]],
    markets_info: dict[str, dict[str, Any]] | None = None,
    known_prices: dict[str, float] | None = None,
    min_borrow_usd: float = 5.0,
) -> tuple[list[dict[str, Any]], int]:
    """Filter out dust: collateral == 0 or estimated borrow USD < min_borrow_usd ($5)."""
    valid_positions: list[dict[str, Any]] = []
    skipped_dust = 0

    for pos in positions:
        has_collateral = "collateral" in pos
        has_borrow = "borrow_assets" in pos or "borrow_shares" in pos

        if has_collateral:
            collateral = int(pos.get("collateral") or 0)
            if collateral == 0:
                skipped_dust += 1
                continue

        if has_borrow:
            borrow_assets = int(pos.get("borrow_assets") or 0)
            mid = str(pos.get("market_id", "")).lower()
            borrow_usd = estimate_position_borrow_usd(
                borrow_assets, mid, markets_info=markets_info, known_prices=known_prices
            )
            if borrow_usd < min_borrow_usd:
                skipped_dust += 1
                continue

        valid_positions.append(pos)

    return valid_positions, skipped_dust


def write_watchlist_heartbeat(
    heartbeat_file: Path,
    loop_index: int,
    status: str,
    watchlist_size: Any,
    hf_distribution: dict[str, int] | Any,
    rpc_requests_count: Any,
    duration_ms: Any,
    extra: dict[str, Any] | None = None,
    skipped_dust: Any = 0,
    batch_calls: Any = 0,
    groups: Any = 0,
    fallback_count: Any = 0,
    coverage: Any = 0.0,
    round_seconds: Any = 0.0,
) -> None:
    heartbeat_file.parent.mkdir(parents=True, exist_ok=True)
    if extra and "skipped_dust" in extra:
        skipped_dust = extra["skipped_dust"]
    if round_seconds == 0.0 and isinstance(duration_ms, (int, float)) and duration_ms > 0:
        round_seconds = duration_ms / 1000.0

    def _round_if_num(v: Any, ndigits: int) -> Any:
        return round(v, ndigits) if isinstance(v, (int, float)) and not isinstance(v, bool) else v

    payload = {
        "loop_index": loop_index,
        "status": status,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "watchlist_size": watchlist_size,
        "skipped_dust": skipped_dust,
        "hf_distribution": hf_distribution,
        "rpc_requests_count": rpc_requests_count,
        "duration_ms": _round_if_num(duration_ms, 2),
        "batch_calls": batch_calls,
        "groups": groups,
        "fallback_count": fallback_count,
        "coverage": _round_if_num(coverage, 4),
        "round_seconds": _round_if_num(round_seconds, 2),
    }
    if extra:
        payload.update(extra)
    try:
        temp_file = heartbeat_file.with_name(f"{heartbeat_file.name}.tmp.{uuid.uuid4().hex[:8]}")
        temp_file.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        temp_file.replace(heartbeat_file)
    except Exception as exc:
        sys.stderr.write(f"[write_watchlist_heartbeat] ERROR: WBfault - failed to persist heartbeat to {heartbeat_file}: {exc}\n")
        sys.stderr.flush()
        raise



def compute_hf_distribution(positions: list[dict[str, Any]]) -> dict[str, int]:
    dist = {"hf_lt_1_0": 0, "hf_1_0_to_1_02": 0, "hf_1_02_to_1_05": 0}
    for p in positions:
        hf = float(p.get("health_factor", p.get("hf_at_b0", 0.0)))
        if hf < 1.0:
            dist["hf_lt_1_0"] += 1
        elif hf < 1.02:
            dist["hf_1_0_to_1_02"] += 1
        else:
            dist["hf_1_02_to_1_05"] += 1
    return dist


def validate_successful_quote_row(
    row: Any,
    expected_head_block: int | None = None,
) -> bool:
    """Validate that a quote row represents an authentic, valid, complete quote.

    1. Schema & Market/Borrower: Valid dict with 32-byte hex market_id and 20-byte address borrower.
    2. Status: quote_status must be 'quoted' (strictly reject 'no_route_quote', 'unknown', or error).
    3. Amounts: amount_in_raw, amount_out_raw (or quote_out_1x_raw) must be positive decimal integer strings (> 0).
    4. Route: Non-empty valid hop list with positive min_out.
    5. Block Verifiability: If expected_head_block is provided, quote_block/head_block must match.
       Stale old block rows or unverified claimed blocks are rejected.
    """
    if not isinstance(row, dict):
        return False

    mid = row.get("market_id")
    borrower = row.get("borrower")
    if not isinstance(mid, str) or not sv.MARKET_ID_RE.fullmatch(mid):
        return False
    if not isinstance(borrower, str) or not sv.ADDRESS_RE.fullmatch(borrower):
        return False

    if row.get("quote_status") != "quoted":
        return False

    amount_in = row.get("amount_in_raw")
    if not isinstance(amount_in, str) or not sv.RAW_UINT_RE.fullmatch(amount_in) or int(amount_in) <= 0:
        return False

    amount_out = row.get("amount_out_raw") or row.get("quote_out_1x_raw")
    if amount_out is None or not isinstance(amount_out, str) or not sv.RAW_UINT_RE.fullmatch(amount_out) or int(amount_out) <= 0:
        return False

    route = row.get("route")
    if not isinstance(route, list) or len(route) == 0:
        return False
    for hop in route:
        if not isinstance(hop, dict):
            return False
        if not hop.get("kind") or not hop.get("pool") or not isinstance(hop.get("min_out"), int) or hop["min_out"] <= 0:
            return False

    if expected_head_block is not None:
        qb = row.get("quote_block")
        hb = row.get("head_block")
        # Must match verified current head or state block, rejecting stale old blocks (e.g. quote_block=1)
        try:
            if qb is None or isinstance(qb, bool) or int(qb) != expected_head_block:
                return False
            if hb is not None and (isinstance(hb, bool) or int(hb) != expected_head_block):
                return False
        except (ValueError, TypeError, OverflowError):
            return False

    return True


def load_existing_watchlist_cache(cache_file: Path) -> dict[tuple[str, str], dict[str, Any]]:
    cache: dict[tuple[str, str], dict[str, Any]] = {}
    if not cache_file.is_file():
        return cache
    try:
        for line in cache_file.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            try:
                row = json.loads(stripped)
            except Exception:
                continue
            if not isinstance(row, dict):
                continue
            mid = str(row.get("market_id", "")).lower()
            borrower = str(row.get("borrower", "")).lower()
            if mid and borrower and sv.MARKET_ID_RE.fullmatch(mid) and sv.ADDRESS_RE.fullmatch(borrower):
                prev = cache.get((mid, borrower))
                if prev is None or int(row.get("quote_block", -1)) >= int(prev.get("quote_block", -1)):
                    cache[(mid, borrower)] = row
    except Exception:
        pass
    return cache


def save_watchlist_cache(cache_file: Path, rows: list[dict[str, Any]]) -> None:
    temp_file: Path | None = None
    try:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        temp_file = cache_file.with_name(f"{cache_file.name}.tmp.{os.getpid()}")
        with temp_file.open("w", encoding="utf-8") as stream:
            for row in rows:
                stream.write(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        temp_file.replace(cache_file)
    except Exception as exc:
        if temp_file is not None and temp_file.exists():
            try:
                unique_suffix = f"{time.time_ns()}.{uuid.uuid4().hex[:8]}"
                failed_file = temp_file.with_name(f"{temp_file.name}.failed.{unique_suffix}")
                temp_file.rename(failed_file)
            except Exception as ren_err:
                sys.stderr.write(f"[save_watchlist_cache] WARN: failed to rename temp file: {ren_err}\n")
                sys.stderr.flush()
        raise IOError(f"Failed to persist watchlist cache to {cache_file}: {exc}") from exc


def merge_and_save_cache(
    cache_file: Path,
    candidate_rows: list[dict[str, Any]],
    expected_head_block: int | None = None,
) -> set[tuple[str, str]]:
    """Validate candidate rows, discard bad/stale/no_route rows from corrupting cache,
    merge valid successful rows into formal cache, and return set of successfully quoted (mid, borrower).
    """
    existing_cache = load_existing_watchlist_cache(cache_file)
    valid_succ_keys: set[tuple[str, str]] = set()

    for r in candidate_rows:
        if validate_successful_quote_row(r, expected_head_block=expected_head_block):
            mid = str(r["market_id"]).lower()
            borrower = str(r["borrower"]).lower()
            existing_cache[(mid, borrower)] = r
            valid_succ_keys.add((mid, borrower))

    # Persist the merged valid cache
    save_watchlist_cache(cache_file, list(existing_cache.values()))
    return valid_succ_keys


def precompute_positions(
    watchlist_positions: list[dict[str, Any]],
    rpc_client: Any,
    registry_file: Path | None,
    pool_cache_file: Path,
    rpc_log_file: Path,
    checkpoint_dir: Path,
    stats: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Size and quote positions at the latest head block using Multicall3 batching."""
    if not watchlist_positions:
        return []

    # Get latest block number and timestamp
    raw_head = rpc_client.request("eth_blockNumber", [])
    head_block = int(raw_head, 16) if isinstance(raw_head, str) else int(raw_head)
    tag = hex(head_block)
    blk_info = rpc_client.request("eth_getBlockByNumber", [tag, False])
    block_timestamp = int(blk_info["timestamp"], 16) if isinstance(blk_info.get("timestamp"), str) else int(blk_info.get("timestamp", 0))

    # Load hints and symbols from registry
    hints: dict[str, pa.MarketParams] = {}
    symbols: dict[str, dict[str, Any]] = {}
    if registry_file and registry_file.is_file():
        try:
            reg_text = registry_file.read_text(encoding="utf-8").strip()
            if reg_text.startswith("{"):
                parsed = json.loads(reg_text)
                for row in parsed.get("markets", []):
                    if "market_params" in row and "market_id" in row:
                        p = row["market_params"]
                        params = pa.MarketParams(
                            p["loan_token"].lower(),
                            p["collateral_token"].lower(),
                            p["oracle"].lower(),
                            p["irm"].lower(),
                            int(p["lltv"]),
                        )
                        mid = row["market_id"].lower()
                        if pa.market_id(params).lower() == mid:
                            hints[mid] = params
                        symbols[mid] = p
            else:
                hints = pb._load_hints(registry_file)
                symbols = pb._load_registry_symbols(registry_file)
        except Exception:
            hints, symbols = {}, {}

    # Format watch entries for collect_state
    watch = [
        {
            "market_id": p["market_id"].lower(),
            "borrower": p["borrower"].lower(),
            "hf_at_b0": p.get("health_factor", 0.0),
            "first_liq_block_B0": head_block,
            "block_timestamp": block_timestamp,
        }
        for p in watchlist_positions
    ]

    checkpoint_dir.mkdir(parents=True, exist_ok=True)
    checkpoint_file = checkpoint_dir / f"checkpoint_{head_block}.json"
    state_batch_calls = 0
    if checkpoint_file.is_file():
        try:
            state = json.loads(checkpoint_file.read_text(encoding="utf-8"))
        except Exception:
            state = None
        if pb.state_has_read_errors(state):
            state = None
    else:
        state = None

    if state is None:
        try:
            state, state_batch_calls = mb.batch_collect_state(
                rpc_client=rpc_client,
                watch=watch,
                hints=hints,
                state_block=head_block,
                block_timestamp=block_timestamp,
                head_block=head_block,
            )
        except (GateTrip, RpcTimeout):
            raise
        except Exception:
            # Fallback to single pb.collect_state if multicall fails (e.g. legacy fixture without multicall)
            state = pb.collect_state(rpc_client, watch, hints, head_block)
            state_batch_calls = 0

        try:
            if not pb.state_has_read_errors(state):
                checkpoint_file.write_text(json.dumps(state, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        except Exception:
            pass

    # A checkpoint's acquisition head is metadata, not this round's verified head.
    if not isinstance(state, dict) or int(state.get("state_block", -1)) != head_block:
        raise RpcFailure("checkpoint state block does not match the verified quote block")
    if str(state.get("state_tag", "")).lower() != tag.lower():
        raise RpcFailure("checkpoint state tag does not match the verified quote block")
    state["head_block"] = head_block

    # For positions with HF < 1.05 that are healthy at this exact block,
    # compute full liquidation sizing proactively so quotes can be generated
    for pos_entry in state.get("positions", []):
        if pos_entry.get("status") == "healthy" and pos_entry.get("borrow_shares", 0) > 0:
            market = pos_entry.get("market")
            if not market or "error" in market:
                continue
            p_dict = market.get("params")
            if not p_dict:
                continue
            params = pa.MarketParams(
                p_dict["loan_token"],
                p_dict["collateral_token"],
                p_dict["oracle"],
                p_dict["irm"],
                int(p_dict["lltv"]),
            )
            rate = pa.parse_uint(market.get("rate_raw")) if market.get("rate_raw") is not None else 0
            market_struct = pa.accrue_interest(pa.parse_market(market["market_raw"]), params, rate, state["state_timestamp"])
            pos_struct = pa.parse_position(pos_entry["position_raw"])
            price = pa.parse_uint(market["price_raw"])
            try:
                liq = pa.full_liquidation(market_struct, pos_struct, params, price)
                pos_entry.update({
                    "status": "liquidatable",
                    "repaid_shares": liq.repaid_shares,
                    "repaid_assets": liq.repaid_assets,
                    "seized_assets": liq.seized_assets,
                    "lif": liq.liquidation_incentive_factor,
                    "bad_debt_assets": liq.bad_debt_assets,
                    "sizing_mode": "full_repay" if liq.repaid_shares == pos_struct.borrow_shares else "seize_all_collateral",
                })
            except Exception:
                pass

    checkpoint_dir.mkdir(parents=True, exist_ok=True)
    producer = pb.QuoteProducer(
        rpc_client,
        runtime_dir=checkpoint_dir,
        registry_out=checkpoint_dir / "unused",
        quotes_out=checkpoint_dir / "unused_quotes",
        pool_cache_path=pool_cache_file,
        pool_ttl_s=POOL_TTL_24H_S,
    )
    producer.current_block_number = head_block
    producer.current_block_tag = state["state_tag"]

    tmp_out = checkpoint_dir / f"watchlist_quote_partial_{head_block}_{int(time.time()*1000)}.jsonl"

    only_markets = {p["market_id"].lower() for p in watchlist_positions}
    batch_exc: Exception | None = None
    try:
        result = mb.batch_quote_positions(
            producer=producer,
            rpc_client=rpc_client,
            state=state,
            symbols=symbols,
            only=only_markets,
            out_cache=tmp_out,
            pool_cache=pool_cache_file,
            rpc_log=rpc_log_file,
            pool_ttl_s=POOL_TTL_24H_S,
        )
    except Exception as exc:
        batch_exc = exc
        result = {}

    rows: list[dict[str, Any]] = []
    if tmp_out.is_file():
        for line in tmp_out.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
    elif result.get("rows"):
        rows = result["rows"]

    if stats is not None:
        stats["batch_calls"] = state_batch_calls + result.get("batch_calls", 0)
        stats["groups"] = result.get("groups", 0)
        stats["fallback_count"] = result.get("fallback_count", 0)
        stats["skipped_groups"] = result.get("skipped_groups", 0)
        stats["partial_timeout"] = result.get("partial_timeout", False)
        stats["stop_reason"] = result.get("stop_reason")
        stats["head_block"] = head_block

    if batch_exc is not None:
        setattr(batch_exc, "partial_rows", rows)
        setattr(batch_exc, "head_block", head_block)
        raise batch_exc

    reason = result.get("stop_reason") or ""
    # c2 fix: a per-round budget stop keeps the rows already quoted; 429 still raises.
    if "429" in reason or ("GateTrip" in reason and "BudgetExhausted" not in reason and "request cap" not in reason):
        exc = GateTrip(reason)
        setattr(exc, "partial_rows", rows)
        setattr(exc, "head_block", head_block)
        raise exc
    if "RpcTimeout" in reason or "408" in reason:
        exc = RpcTimeout(reason)
        setattr(exc, "partial_rows", rows)
        setattr(exc, "head_block", head_block)
        raise exc
    if "RpcFailure" in reason:
        exc = RpcFailure(reason)
        setattr(exc, "partial_rows", rows)
        setattr(exc, "head_block", head_block)
        raise exc
    return rows


def watchlist_precompute_loop(
    registry_file: Path,
    watchlist_cache_file: Path,
    pool_cache_file: Path,
    rpc_log_file: Path,
    heartbeat_file: Path,
    stop_file: Path,
    checkpoint_dir: Path,
    interval_s: float = DEFAULT_INTERVAL_S,
    rpc_client: Any = None,
    api_client: MorphoApiClient | None = None,
    max_iterations: int | None = None,
    requests_per_round: int = DEFAULT_REQUESTS_PER_ROUND,
    stop_event: Any = None,
    known_prices: dict[str, float] | None = None,
    max_pages: int = DEFAULT_MAX_PAGES,
    pagination_deadline_s: float = DEFAULT_PAGINATION_DEADLINE_S,
) -> int:
    """Main daemon loop for precomputing watchlist quotes with per-round budget and shared rate gate."""
    max_pages, pagination_deadline_s = validate_pagination_bounds(max_pages, pagination_deadline_s)

    if rpc_client is None:
        shared_gate = SharedRpcGate(pb.ENDPOINT, max_rps=DEFAULT_MAX_RPS)
        rpc_client = RoundBudgetedRpc(shared_gate, max_requests=requests_per_round)
    elif not hasattr(rpc_client, "reset_round_budget"):
        rpc_client = RoundBudgetedRpc(rpc_client, max_requests=requests_per_round)

    if api_client is None:
        api_client = MorphoApiClient(max_pages=max_pages, pagination_deadline_s=pagination_deadline_s)

    loop_index = 0

    while True:
        loop_index += 1

        if check_stop_requested(stop_event, stop_file):
            write_watchlist_heartbeat(
                heartbeat_file=heartbeat_file,
                loop_index=loop_index,
                status="stopped_by_s0_stop",
                watchlist_size=0,
                hf_distribution={},
                rpc_requests_count=0,
                duration_ms=0.0,
                skipped_dust=0,
                batch_calls=0,
                groups=0,
                fallback_count=0,
                coverage=0.0,
                round_seconds=0.0,
            )
            return 0

        # Reset per-round request budget! Underlying gate remains shared.
        if hasattr(rpc_client, "reset_round_budget"):
            rpc_client.reset_round_budget(requests_per_round)

        start_time = time.time()
        start_time_mono = time.monotonic()
        initial_seq = getattr(rpc_client, "seq", 0)
        last_known = _read_last_known_heartbeat(heartbeat_file)

        # 1. Load approved market IDs and market metadata
        approved_markets = load_approved_market_ids(registry_file)
        markets_info = load_approved_markets_info(registry_file)

        # 2. Query Morpho Blue API for positions
        def on_page_progress(
            stage: str,
            current_page: int,
            skip: int,
            body: dict[str, Any] | None = None,
            exc: Exception | None = None,
        ) -> None:
            elapsed_s = time.monotonic() - start_time_mono
            status_msg = "api_incomplete" if exc is not None else "api_progress"
            extra_info = {
                "stage": stage,
                "current_page": current_page,
                "skip": skip,
                "pages_attempted": getattr(api_client, "diagnostics", {}).get("pages_attempted", 0),
                "socket_attempts": getattr(api_client, "diagnostics", {}).get("socket_attempts", 0),
                "elapsed": round(elapsed_s, 2),
                "last_error_stage": getattr(api_client, "diagnostics", {}).get("last_error_stage"),
                "last_known": last_known,
            }
            if exc is not None:
                extra_info["error"] = sanitize_key_materials(str(exc))[:200]
            write_watchlist_heartbeat(
                heartbeat_file=heartbeat_file,
                loop_index=loop_index,
                status=status_msg,
                watchlist_size="UNKNOWN",
                hf_distribution={},
                rpc_requests_count=0,
                duration_ms=elapsed_s * 1000.0,
                skipped_dust="UNKNOWN",
                batch_calls=0,
                groups=0,
                fallback_count=0,
                coverage="UNKNOWN",
                round_seconds=elapsed_s,
                extra=extra_info,
            )

        try:
            fetch = api_client.fetch_watchlist_positions
            fetch_kwargs = dict(progress_cb=on_page_progress, stop_event=stop_event, stop_file=stop_file,
                                max_pages=max_pages, pagination_deadline_s=pagination_deadline_s)
            try:
                inspect.signature(fetch).bind(approved_markets, **fetch_kwargs)
            except TypeError:
                # Legacy signature only; runtime TypeError must never trigger a second fetch.
                raw_positions = fetch(approved_markets)
            else:
                raw_positions = fetch(approved_markets, **fetch_kwargs)
        except WatchlistStopped as exc:
            duration_ms = (time.monotonic() - start_time_mono) * 1000.0
            diag_extra = getattr(api_client, "diagnostics", {})
            write_watchlist_heartbeat(
                heartbeat_file=heartbeat_file,
                loop_index=loop_index,
                status="stopped_by_s0_stop",
                watchlist_size=0,
                hf_distribution={},
                rpc_requests_count=0,
                duration_ms=duration_ms,
                skipped_dust=0,
                batch_calls=0,
                groups=0,
                fallback_count=0,
                coverage=0.0,
                round_seconds=duration_ms / 1000.0,
                extra={"last_known": last_known, "stop_reason": str(exc), **diag_extra},
            )
            return 0
        except WatchlistHeartbeatFault as exc:
            sys.stderr.write(f"[WatchlistPrecompute] FATAL heartbeat write fault (wb_fault): {exc}\n")
            sys.stderr.flush()
            return 2
        except MorphoApiPaginationLimit as exc:
            duration_ms = (time.monotonic() - start_time_mono) * 1000.0
            safe_err = sanitize_key_materials(str(exc))
            diag_extra = getattr(api_client, "diagnostics", {})
            status_str = f"api_incomplete: {safe_err[:100]}"
            write_watchlist_heartbeat(
                heartbeat_file=heartbeat_file,
                loop_index=loop_index,
                status=status_str,
                watchlist_size="UNKNOWN",
                hf_distribution={},
                rpc_requests_count=0,
                duration_ms=duration_ms,
                skipped_dust="UNKNOWN",
                batch_calls=0,
                groups=0,
                fallback_count=0,
                coverage="UNKNOWN",
                round_seconds=duration_ms / 1000.0,
                extra={"last_known": last_known, "stop_reason": safe_err[:200], **diag_extra},
            )
            if max_iterations is not None:
                return 5
            pause_s = min(interval_s, 60.0)
            if stop_event is not None:
                if stop_event.wait(pause_s):
                    return 0
            else:
                time.sleep(pause_s)
            continue
        except Exception as exc:
            duration_ms = (time.monotonic() - start_time_mono) * 1000.0
            safe_err = sanitize_key_materials(str(exc))
            tb_str = sanitize_key_materials(traceback.format_exc())

            diag_extra = getattr(api_client, "diagnostics", {})

            is_429 = (
                "429" in str(exc).lower()
                or "rate limit" in str(exc).lower()
                or isinstance(exc, host_rpc_guard.HostBanned)
            )
            is_transient = (
                isinstance(exc, (urllib.error.URLError, TimeoutError, ConnectionError, host_rpc_guard.GateTimeout))
                or (isinstance(exc, MorphoApiError) and any(kw in str(exc).lower() for kw in ["network", "timeout", "timed out", "503", "502", "504"]))
            )

            if is_429:
                status_str = f"api_rate_limited_429: {safe_err[:100]}"
                write_watchlist_heartbeat(
                    heartbeat_file=heartbeat_file,
                    loop_index=loop_index,
                    status=status_str,
                    watchlist_size="UNKNOWN",
                    hf_distribution={},
                    rpc_requests_count=0,
                    duration_ms=duration_ms,
                    skipped_dust="UNKNOWN",
                    batch_calls=0,
                    groups=0,
                    fallback_count=0,
                    coverage="UNKNOWN",
                    round_seconds=duration_ms / 1000.0,
                    extra={"last_known": last_known, "stop_reason": safe_err[:200], **diag_extra},
                )
                if max_iterations is not None:
                    return 5
                pause_s = max(interval_s, RATE_LIMIT_429_SLEEP_S)
                if stop_event is not None:
                    if stop_event.wait(pause_s):
                        return 0
                else:
                    time.sleep(pause_s)
                continue
            elif is_transient:
                status_str = f"api_transient_error: {type(exc).__name__}: {safe_err[:100]}"
                write_watchlist_heartbeat(
                    heartbeat_file=heartbeat_file,
                    loop_index=loop_index,
                    status=status_str,
                    watchlist_size="UNKNOWN",
                    hf_distribution={},
                    rpc_requests_count=0,
                    duration_ms=duration_ms,
                    skipped_dust="UNKNOWN",
                    batch_calls=0,
                    groups=0,
                    fallback_count=0,
                    coverage="UNKNOWN",
                    round_seconds=duration_ms / 1000.0,
                    extra={"last_known": last_known, "stop_reason": safe_err[:200], **diag_extra},
                )
                if max_iterations is not None:
                    return 5
                pause_s = min(interval_s, 60.0)
                if stop_event is not None:
                    if stop_event.wait(pause_s):
                        return 0
                else:
                    time.sleep(pause_s)
                continue
            else:
                # Fatal schema error, bad debt, or unknown response schema: fail closed, do NOT retry, no HTTP dispatch
                status_str = f"api_error_unknown_schema: {type(exc).__name__}: {safe_err[:100]}"
                sys.stderr.write(f"[WatchlistPrecompute] FATAL API schema error: {type(exc).__name__}: {safe_err}\n{tb_str}\n")
                sys.stderr.flush()
                write_watchlist_heartbeat(
                    heartbeat_file=heartbeat_file,
                    loop_index=loop_index,
                    status=status_str,
                    watchlist_size="UNKNOWN",
                    hf_distribution={},
                    rpc_requests_count=0,
                    duration_ms=duration_ms,
                    skipped_dust="UNKNOWN",
                    batch_calls=0,
                    groups=0,
                    fallback_count=0,
                    coverage="UNKNOWN",
                    round_seconds=duration_ms / 1000.0,
                    extra={"last_known": last_known, "traceback": tb_str[:1000], "error": safe_err[:200], **diag_extra},
                )
                return 5

        # 3. Dust filtering: skip collateral == 0 or estimated borrow USD < $5
        positions, skipped_dust = filter_dust_positions(
            raw_positions, markets_info=markets_info, known_prices=known_prices
        )
        hf_dist = compute_hf_distribution(positions)
        # Sort positions lowest-HF first
        positions = sorted(positions, key=lambda p: float(p.get("health_factor", p.get("hf_at_b0", 9.0)) or 9.0))

        # Check STOP before batch quoting entry
        if check_stop_requested(stop_event, stop_file):
            duration_ms = (time.monotonic() - start_time_mono) * 1000.0
            write_watchlist_heartbeat(
                heartbeat_file=heartbeat_file,
                loop_index=loop_index,
                status="stopped_by_s0_stop",
                watchlist_size=0,
                hf_distribution={},
                rpc_requests_count=0,
                duration_ms=duration_ms,
                skipped_dust=0,
                batch_calls=0,
                groups=0,
                fallback_count=0,
                coverage=0.0,
                round_seconds=duration_ms / 1000.0,
                extra={"last_known": last_known, "stop_reason": "stopped_before_quote_batch"},
            )
            return 0

        # 4. Size and quote on-chain positions at head block via Multicall3 batching
        stats: dict[str, Any] = {}
        target_keys = {(p["market_id"].lower(), p["borrower"].lower()) for p in positions}
        try:
            quote_rows = precompute_positions(
                watchlist_positions=positions,
                rpc_client=rpc_client,
                registry_file=registry_file,
                pool_cache_file=pool_cache_file,
                rpc_log_file=rpc_log_file,
                checkpoint_dir=checkpoint_dir,
                stats=stats,
            )
        except GateTrip as exc:
            partial_rows = getattr(exc, "partial_rows", []) or []
            head_block = getattr(exc, "head_block", stats.get("head_block"))
            valid_partial_keys = merge_and_save_cache(
                watchlist_cache_file, partial_rows, expected_head_block=head_block
            )
            duration_ms = (time.time() - start_time) * 1000
            requests_sent = getattr(rpc_client, "seq", 0) - initial_seq
            is_429 = "429" in str(exc).lower() or "rate limit" in str(exc).lower()
            is_timeout = "timeout" in str(exc).lower() or isinstance(exc, host_rpc_guard.GateTimeout)
            if is_429:
                status_str = "gate_tripped_429"
            elif is_timeout:
                status_str = f"gate_timeout: {str(exc)[:100]}"
            else:
                status_str = f"gate_tripped: {str(exc)[:100]}"
            succ_in_watch = len(valid_partial_keys.intersection(target_keys))
            coverage = min(1.0, max(0.0, succ_in_watch / len(target_keys))) if target_keys else 0.0
            write_watchlist_heartbeat(
                heartbeat_file=heartbeat_file,
                loop_index=loop_index,
                status=status_str,
                watchlist_size=len(positions),
                hf_distribution=hf_dist,
                rpc_requests_count=requests_sent,
                duration_ms=duration_ms,
                skipped_dust=skipped_dust,
                batch_calls=stats.get("batch_calls", 0),
                groups=stats.get("groups", 0),
                fallback_count=stats.get("fallback_count", 0),
                coverage=coverage,
                round_seconds=duration_ms / 1000.0,
                extra={
                    "stop_reason": str(exc)[:200],
                    "cached_rows_count": len(load_existing_watchlist_cache(watchlist_cache_file)),
                },
            )
            if max_iterations is not None:
                return 3
            pause_s = RATE_LIMIT_429_SLEEP_S if is_429 else interval_s
            if stop_event is not None:
                if stop_event.wait(pause_s):
                    return 0
            else:
                time.sleep(pause_s)
            continue
        except RpcFailure as exc:
            partial_rows = getattr(exc, "partial_rows", []) or []
            head_block = getattr(exc, "head_block", stats.get("head_block"))
            valid_partial_keys = merge_and_save_cache(
                watchlist_cache_file, partial_rows, expected_head_block=head_block
            )
            duration_ms = (time.time() - start_time) * 1000
            requests_sent = getattr(rpc_client, "seq", 0) - initial_seq
            is_408 = isinstance(exc, RpcTimeout) or "408" in str(exc)
            status_str = "rpc_timeout_408" if is_408 else f"rpc_failure: {str(exc)[:100]}"
            succ_in_watch = len(valid_partial_keys.intersection(target_keys))
            coverage = min(1.0, max(0.0, succ_in_watch / len(target_keys))) if target_keys else 0.0
            write_watchlist_heartbeat(
                heartbeat_file=heartbeat_file,
                loop_index=loop_index,
                status=status_str,
                watchlist_size=len(positions),
                hf_distribution=hf_dist,
                rpc_requests_count=requests_sent,
                duration_ms=duration_ms,
                skipped_dust=skipped_dust,
                batch_calls=stats.get("batch_calls", 0),
                groups=stats.get("groups", 0),
                fallback_count=stats.get("fallback_count", 0),
                coverage=coverage,
                round_seconds=duration_ms / 1000.0,
                extra={
                    "stop_reason": str(exc)[:200],
                    "skipped_groups": stats.get("skipped_groups", 0),
                    "cached_rows_count": len(load_existing_watchlist_cache(watchlist_cache_file)),
                },
            )
            if max_iterations is not None:
                return 4
            pause_s = interval_s
            if stop_event is not None:
                if stop_event.wait(pause_s):
                    return 0
            else:
                time.sleep(pause_s)
            continue
        except Exception as exc:
            duration_ms = (time.time() - start_time) * 1000
            tb_str = sanitize_key_materials(traceback.format_exc())
            safe_err = sanitize_key_materials(str(exc))
            last_known = _read_last_known_heartbeat(heartbeat_file)
            requests_sent = getattr(rpc_client, "seq", 0) - initial_seq
            if requests_sent == 0 and hasattr(rpc_client, "seq") and getattr(rpc_client, "seq", 0) > 0:
                requests_sent = getattr(rpc_client, "seq")
            write_watchlist_heartbeat(
                heartbeat_file=heartbeat_file,
                loop_index=loop_index,
                status=f"error_unknown: {type(exc).__name__}: {safe_err[:100]}",
                watchlist_size="UNKNOWN",
                hf_distribution=hf_dist if 'hf_dist' in locals() else {},
                rpc_requests_count=requests_sent,
                duration_ms=duration_ms,
                skipped_dust=skipped_dust if 'skipped_dust' in locals() else "UNKNOWN",
                batch_calls="UNKNOWN",
                groups="UNKNOWN",
                fallback_count="UNKNOWN",
                coverage="UNKNOWN",
                round_seconds=duration_ms / 1000.0,
                extra={"traceback": tb_str[:1000], "error": safe_err[:200], "last_known": last_known},
            )
            raise

        # 5. Merge into persistent cache
        head_block = stats.get("head_block")
        valid_succ_keys = merge_and_save_cache(
            watchlist_cache_file, quote_rows, expected_head_block=head_block
        )

        # 6. Heartbeat & timing
        round_seconds = time.time() - start_time
        duration_ms = round_seconds * 1000
        requests_sent = getattr(rpc_client, "seq", 0) - initial_seq
        succ_in_watch = len(valid_succ_keys.intersection(target_keys))
        coverage = min(1.0, max(0.0, succ_in_watch / len(target_keys))) if target_keys else 0.0

        skipped_groups = stats.get("skipped_groups", 0)
        has_partial_timeout = stats.get("partial_timeout", False) or skipped_groups > 0
        status_str = "partial_timeout" if has_partial_timeout else "ok"

        extra_hb = {
            "cached_rows_count": len(load_existing_watchlist_cache(watchlist_cache_file)),
            "total_raw_positions": len(raw_positions),
            "skipped_groups": skipped_groups,
        }
        if has_partial_timeout:
            extra_hb["partial_timeout"] = True
            extra_hb["stop_reason"] = stats.get("stop_reason") or f"skipped_{skipped_groups}_groups_on_408"

        write_watchlist_heartbeat(
            heartbeat_file=heartbeat_file,
            loop_index=loop_index,
            status=status_str,
            watchlist_size=len(positions),
            hf_distribution=hf_dist,
            rpc_requests_count=requests_sent,
            duration_ms=duration_ms,
            extra=extra_hb,
            skipped_dust=skipped_dust,
            batch_calls=stats.get("batch_calls", 0),
            groups=stats.get("groups", 0),
            fallback_count=stats.get("fallback_count", 0),
            coverage=coverage,
            round_seconds=round_seconds,
        )

        if max_iterations is not None and loop_index >= max_iterations:
            break

        if stop_event is not None:
            if stop_event.wait(interval_s):
                break
        else:
            time.sleep(interval_s)

    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    base_dir = Path.home() / "base/c112"
    parser.add_argument(
        "--registry",
        type=Path,
        default=base_dir / "opportunities/collateral_registry.json",
        help="Collateral registry JSON",
    )
    parser.add_argument(
        "--watchlist-cache",
        type=Path,
        default=base_dir / "s0/watchlist_cache.jsonl",
        help="Watchlist sized quote cache JSONL",
    )
    parser.add_argument(
        "--pool-cache",
        type=Path,
        default=base_dir / "s0/pool_cache.json",
        help="Pool cache JSON",
    )
    parser.add_argument(
        "--rpc-log",
        type=Path,
        default=base_dir / "s0/rpc_log.json",
        help="RPC log JSON",
    )
    parser.add_argument(
        "--heartbeat",
        type=Path,
        default=base_dir / "s0/watchlist_heartbeat.json",
        help="Heartbeat JSON",
    )
    parser.add_argument(
        "--stop-file",
        type=Path,
        default=Path.home() / "base/secrets/S0_STOP",
        help="Emergency stop file",
    )
    parser.add_argument(
        "--checkpoint-dir",
        type=Path,
        default=base_dir / "s0/checkpoints",
        help="Directory for state checkpoints",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=DEFAULT_INTERVAL_S,
        help="Poll interval in seconds (default 300s)",
    )
    parser.add_argument(
        "--requests-per-round",
        type=int,
        default=DEFAULT_REQUESTS_PER_ROUND,
        help="Request budget per round (default 300)",
    )
    parser.add_argument(
        "--max-iterations",
        type=int,
        default=None,
        help="Exit after N iterations (for testing)",
    )
    parser.add_argument(
        "--max-pages",
        type=int,
        default=DEFAULT_MAX_PAGES,
        help=f"Maximum pages per round (default {DEFAULT_MAX_PAGES})",
    )
    parser.add_argument(
        "--pagination-deadline",
        type=float,
        default=DEFAULT_PAGINATION_DEADLINE_S,
        help=f"Pagination deadline seconds per round (default {DEFAULT_PAGINATION_DEADLINE_S})",
    )
    args = parser.parse_args(argv)

    return watchlist_precompute_loop(
        registry_file=args.registry,
        watchlist_cache_file=args.watchlist_cache,
        pool_cache_file=args.pool_cache,
        rpc_log_file=args.rpc_log,
        heartbeat_file=args.heartbeat,
        stop_file=args.stop_file,
        checkpoint_dir=args.checkpoint_dir,
        interval_s=args.interval,
        requests_per_round=args.requests_per_round,
        max_iterations=args.max_iterations,
        max_pages=args.max_pages,
        pagination_deadline_s=args.pagination_deadline,
    )


if __name__ == "__main__":
    raise SystemExit(main())
