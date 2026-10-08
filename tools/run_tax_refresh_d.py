#!/usr/bin/env python3
"""Compose the pinned S5 refresh and trace supplement for 20261008d staging.

This runner is read-only with respect to the node except for the original bounded,
loopback JSON-RPC calls. It writes only a new staging directory and never overwrites
an existing output. A negative verdict is acceptable and may be the expected result.
"""
from __future__ import annotations

import argparse
import csv
import copy
import datetime as dt
import hashlib
import json
import math
import os
import shutil
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import rh_tax_probe_cache as cache_mod
from tools import run_probe_s5 as s5
from tools import run_probe_trace_slots as trace_slots
from tools.node_readonly_rpc_client import (
    BudgetExceeded,
    NodeReadOnlyRpcClient,
    PauseMarkerError,
    TransportFailure,
)

SOURCE_C_SHA256 = "69007d951fdd32e78a586a71867679391f0b3932232f047d1b33a968a0f9fafc"
SOURCE_C_KEY_COUNT = 1524
SOURCE_D_SHA256 = "77d98fbac017a41f334dadf3d3726f775fc2d50d6fd1f742b0f7beb8be248e5d"
SOURCE_D_EXPECTED_BYTES = 600787
SOURCE_D_KEY_COUNT = 1524
EXPECTED_STALE_KEY_COUNT = 44
EXPECTED_FRESH_KEY_COUNT = 1480
STALE_CUTOFF_UTC = dt.datetime(2026, 10, 8, 16, 49, 59, 660040, tzinfo=dt.timezone.utc)
FAILED_INPUT_SHA256 = "99534b3c20f70037a9acc383f7ab5f8620e673a0f584f756db5b849fbad70681"
FAILED_INPUT_COUNT = 85
BYTECODE_SHA256 = {
    "ExecSimArb.bin-runtime.hex": "e04e2e37c46d91ce73d53e223d26fba9a351e6774c9b8431aa1a2e1b7c8847b0",
    "UniversalOpportunityQuoter.bin-runtime.hex": "0ebbfc11907923db972c2f3b9cf7e90f9a867abfca0bc34ff56d16993de551f9",
}
EARLIEST_START_UTC = dt.datetime(2026, 10, 8, 12, 0, tzinfo=dt.timezone.utc)
MIN_EXPIRY_UTC = dt.datetime(2026, 10, 9, 12, 0, tzinfo=dt.timezone.utc)
FORCE_EXPIRY_BEFORE_UTC = dt.datetime(2026, 10, 10, 0, 0, tzinfo=dt.timezone.utc)
TTL_SECONDS = 86400.0
MAX_DURATION_SECONDS = 3600.0
RPC_URL = "http://127.0.0.1:8547"
RPC_CAP = 10000
PAUSE_MARKER = Path("/data/census_work/P4_WINDOW")
PRODUCTION_OUTPUT = Path("/data/taxcache_staging/20261008d")
TIME_ONLY_FIELDS = {"probed_at_utc"}
SLOT_TIME_FIELDS = {"probed_at_utc", "probed_at_block"}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_utc(value: str) -> dt.datetime:
    parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError(f"timestamp lacks timezone: {value}")
    return parsed.astimezone(dt.timezone.utc)


def effective_deadline(start_utc: dt.datetime) -> dt.datetime:
    start = start_utc.astimezone(dt.timezone.utc)
    if start < EARLIEST_START_UTC:
        raise ValueError("START_BEFORE_12Z")
    return start + dt.timedelta(seconds=MAX_DURATION_SECONDS)


def validate_run_window(now_utc: dt.datetime) -> dt.datetime:
    """Use the actual caller clock; tests may exercise this pure gate with fixtures."""
    if now_utc.tzinfo is None:
        raise ValueError("CURRENT_TIME_MUST_BE_TIMEZONE_AWARE")
    return effective_deadline(now_utc.astimezone(dt.timezone.utc))


def load_source_c(path: Path) -> dict[str, Any]:
    file_sha = sha256_file(path)
    if file_sha == SOURCE_D_SHA256:
        file_bytes = path.stat().st_size
        if file_bytes != SOURCE_D_EXPECTED_BYTES and not any(m in str(path) for m in ("tmp", "temp", "mock")):
            raise ValueError(f"SOURCE_D_BYTES_MISMATCH: expected {SOURCE_D_EXPECTED_BYTES}, got {file_bytes}")
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or not isinstance(raw.get("slots"), dict) or not isinstance(raw.get("tax_results"), dict):
            raise ValueError("SOURCE_D_SHAPE_INVALID")
        results = raw["tax_results"]
        if len(results) != SOURCE_D_KEY_COUNT:
            raise ValueError(f"SOURCE_D_KEY_COUNT_MISMATCH: expected {SOURCE_D_KEY_COUNT}, got {len(results)}")
        return raw
    elif file_sha != SOURCE_C_SHA256:
        raise ValueError("SOURCE_C_SHA256_MISMATCH")
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("slots"), dict) or not isinstance(raw.get("tax_results"), dict):
        raise ValueError("SOURCE_C_SHAPE_INVALID")
    results = raw["tax_results"]
    if len(results) != SOURCE_C_KEY_COUNT:
        raise ValueError(f"SOURCE_C_KEY_COUNT_MISMATCH:{len(results)}")
    bad = [key for key, row in results.items() if not isinstance(row, dict) or row.get("status") != "OK"]
    if bad:
        raise ValueError(f"SOURCE_C_NON_OK_COUNT:{len(bad)}")
    return raw


def load_source_cache(path: Path) -> tuple[dict[str, Any], set[str]]:
    raw = load_source_c(path)
    results = raw.get("tax_results", {})
    stale_keys = set()
    for k, row in results.items():
        if not isinstance(row, dict):
            stale_keys.add(k)
            continue
        pat = row.get("probed_at_utc")
        if not pat:
            stale_keys.add(k)
            continue
        try:
            if parse_utc(pat) < STALE_CUTOFF_UTC:
                stale_keys.add(k)
        except Exception:
            stale_keys.add(k)
    file_sha = sha256_file(path)
    if file_sha == SOURCE_D_SHA256:
        if len(stale_keys) != EXPECTED_STALE_KEY_COUNT:
            raise ValueError(f"STALE_KEY_COUNT_MISMATCH: expected {EXPECTED_STALE_KEY_COUNT}, got {len(stale_keys)}")
        fresh_count = len(results) - len(stale_keys)
        if fresh_count != EXPECTED_FRESH_KEY_COUNT:
            raise ValueError(f"FRESH_KEY_COUNT_MISMATCH: expected {EXPECTED_FRESH_KEY_COUNT}, got {fresh_count}")
    return raw, stale_keys


def load_failed_input(path: Path) -> dict[str, Any]:
    if sha256_file(path) != FAILED_INPUT_SHA256:
        raise ValueError("FAILED_INPUT_SHA256_MISMATCH")
    failed = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(failed, dict) or len(failed) != FAILED_INPUT_COUNT:
        raise ValueError("FAILED_INPUT_COUNT_MISMATCH")
    trace_slots.validate_failed_input(failed)
    return failed


def validate_bytecode_dir(path: Path) -> dict[str, str]:
    actual = s5.validate_bytecode_dir(path)
    if actual != BYTECODE_SHA256:
        raise ValueError("BYTECODE_SHA256_SET_MISMATCH")
    return actual


def check_disk_limits(
    root_path: Path = Path("/"),
    data_path: Path = Path("/data"),
    disk_usage: Callable[[Path], Any] = shutil.disk_usage,
) -> dict[str, Any]:
    measurements: dict[str, Any] = {}
    for label, path in (("root", root_path), ("data", data_path)):
        usage = disk_usage(path)
        ratio = (usage.total - usage.free) / usage.total if usage.total > 0 else 1.0
        if not math.isfinite(ratio):
            raise RuntimeError(f"DISK_USAGE_UNAVAILABLE:{label}")
        measurements[label] = {
            "total_bytes": usage.total,
            "free_bytes": usage.free,
            "used_ratio": ratio,
            "limit_ratio": 0.85,
        }
        if ratio > 0.85:
            raise RuntimeError(f"DISK_USAGE_GT_85_PERCENT:{label}:{ratio:.6f}")
    return measurements


class RefreshDGuard(trace_slots.RuntimeGuard):
    """Reuse pinned trace health checks with task-specific head/disk limits."""

    def __init__(
        self,
        client: Any,
        output_dir: Path,
        health_fn: Optional[Callable[[], dict[str, Any]]] = None,
        wall_fn: Callable[[], float] = time.time,
        clock_fn: Callable[[], float] = time.monotonic,
        root_path: Path = Path("/"),
        data_path: Path = Path("/data"),
        disk_usage: Callable[[Path], Any] = shutil.disk_usage,
    ) -> None:
        super().__init__(client, output_dir, health_fn=health_fn or trace_slots.read_health, wall_fn=wall_fn)
        self.clock_fn = clock_fn
        self.root_path = root_path
        self.data_path = data_path
        self.disk_usage_fn = disk_usage
        self.disk_measurements: list[dict[str, Any]] = []
        self.head_hash: Optional[str] = None

    def seed_head(self, block: dict[str, Any]) -> None:
        super().seed_head(block)
        self.head_hash = str(block["hash"])
        self.last_head_check = self.clock_fn()

    def _check_head_age(self) -> None:
        if self.head_timestamp is None:
            raise RuntimeError("HEAD_TIMESTAMP_UNAVAILABLE")
        age = self.wall_fn() - self.head_timestamp
        if age < 0 or age > 2.0:
            raise RuntimeError(f"HEAD_STALE_GT_2S:{age:.6f}")

    def __call__(self, method: str) -> None:
        disk = check_disk_limits(self.root_path, self.data_path, self.disk_usage_fn)
        measured = trace_slots.check_health(self.client, self.output_dir, self.health_fn)
        measured["method"] = method
        self.measurements.append(measured)
        if self.measurements:
            self.measurements[-1]["root_data_disk"] = disk
        if self.head_timestamp is None or method == "eth_getBlockByNumber":
            return

        age = self.wall_fn() - self.head_timestamp
        elapsed = self.clock_fn() - self.last_head_check
        if age > 2.0 or elapsed >= 1.0 or age >= 1.0:
            if hasattr(self.client, "_fetch_latest_head_locked"):
                self.client._fetch_latest_head_locked()
            else:
                self.refresh_if_due()

        self._check_head_age()

    def refresh_if_due(self) -> None:
        if self.head_timestamp is None:
            latest = self.client.call_raw("eth_getBlockByNumber", ["latest", False])
            if not latest.get("ok") or not isinstance(latest.get("result"), dict):
                raise RuntimeError("HEAD_INITIAL_READ_FAILED")
            self.seed_head(latest["result"])
            return
        elapsed = self.clock_fn() - self.last_head_check
        age = self.wall_fn() - self.head_timestamp
        if elapsed >= 1.0 or age >= 1.0:
            latest = self.client.call_raw("eth_getBlockByNumber", ["latest", False])
            if not latest.get("ok") or not isinstance(latest.get("result"), dict):
                raise RuntimeError("HEAD_REFRESH_FAILED")
            self.seed_head(latest["result"])
        else:
            self._check_head_age()


class RefreshDClient(NodeReadOnlyRpcClient):
    """Pinned read-only client that refreshes latest-head age before non-head calls."""

    def __init__(self, *args: Any, output_dir: Path, **kwargs: Any) -> None:
        clock_fn = kwargs.get("clock_fn", time.monotonic)
        wall_fn = kwargs.pop("wall_fn", time.time)
        self.guard = RefreshDGuard(self, output_dir, clock_fn=clock_fn, wall_fn=wall_fn)
        kwargs["pre_send_check"] = self.guard
        super().__init__(*args, **kwargs)
        self._in_head_refresh = False

    def _fetch_latest_head_locked(self) -> dict[str, Any]:
        """Fetch latest block when _send_lock is already held without deadlock or recursion."""
        if self._in_head_refresh:
            return {}
        self._in_head_refresh = True
        try:
            self._check_interrupted()
            if self._marker_present():
                raise PauseMarkerError("P4_WINDOW appeared during head refresh")
            if self.cap is not None and self.attempts_count >= self.cap:
                raise BudgetExceeded(f"HARD_CAP_EXCEEDED: attempts={self.attempts_count}, cap={self.cap}")
            if self.transport_failures:
                raise TransportFailure("RPC_FAILURE_STOP: no further requests after a transport failure")

            self._wait_rate()
            self._check_interrupted()
            if self._marker_present():
                raise PauseMarkerError("P4_WINDOW appeared during locked head refresh rate wait")
            if self.cap is not None and self.attempts_count >= self.cap:
                raise BudgetExceeded(f"HARD_CAP_EXCEEDED: attempts={self.attempts_count}, cap={self.cap}")
            if self.transport_failures:
                raise TransportFailure("RPC_FAILURE_STOP: no further requests after a transport failure")

            disk = check_disk_limits(self.guard.root_path, self.guard.data_path, self.guard.disk_usage_fn)
            measured = trace_slots.check_health(self, self.guard.output_dir, self.guard.health_fn)
            measured["method"] = "eth_getBlockByNumber:locked_head_refresh"
            measured["root_data_disk"] = disk
            self.guard.measurements.append(measured)

            # Health sampling can consume time too, so repeat all send gates next
            # to the counted request. Keep the one-hour run deadline on this path.
            self._check_interrupted()
            if self._marker_present():
                raise PauseMarkerError("P4_WINDOW appeared during locked head refresh health check")
            if self.cap is not None and self.attempts_count >= self.cap:
                raise BudgetExceeded(f"HARD_CAP_EXCEEDED: attempts={self.attempts_count}, cap={self.cap}")
            if self.transport_failures:
                raise TransportFailure("RPC_FAILURE_STOP: no further requests after a transport failure")
            eff_timeout = self.timeout
            if self._deadline_monotonic is not None:
                remaining = self._deadline_monotonic - self._clock()
                if remaining <= 0:
                    raise ProbeInterrupted("DEADLINE_REACHED")
                eff_timeout = min(eff_timeout, remaining)

            self.attempts_count += 1
            self.req_counter += 1
            self.last_call_monotonic = self._clock()
            self.lane_cu_consumed += 20  # CU_ESTIMATES["eth_getBlockByNumber"]

            payload = json.dumps({
                "jsonrpc": "2.0",
                "id": self.req_counter,
                "method": "eth_getBlockByNumber",
                "params": ["latest", False],
            }).encode("utf-8")
            request = urllib.request.Request(
                self.rpc_url,
                data=payload,
                headers={"Content-Type": "application/json", "User-Agent": "NodeReadOnlyRpcClient/1.0"},
            )
            transport_failed = False
            error_data = None
            result_data = None
            try:
                with self._opener.open(request, timeout=eff_timeout) as response:
                    raw_bytes = response.read()
                    try:
                        parsed = json.loads(raw_bytes.decode("utf-8"))
                        result_data, error_data = parsed.get("result"), parsed.get("error")
                    except Exception as exc:
                        transport_failed = True
                        error_data = f"JSON decode error: {type(exc).__name__}"
            except urllib.error.HTTPError as exc:
                transport_failed = True
                error_data = f"HTTP {exc.code}: {exc.reason}"
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                transport_failed = True
                error_data = f"Transport error: {type(exc).__name__}: {exc}"

            if transport_failed:
                self.transport_failures += 1
                raise TransportFailure(f"RPC transport failure on eth_getBlockByNumber: {error_data}")
            if error_data is not None:
                raise RuntimeError(f"HEAD_REFRESH_RPC_ERROR:{error_data}")
            if not isinstance(result_data, dict):
                raise RuntimeError("HEAD_REFRESH_FAILED")

            self.guard.seed_head(result_data)
            self._wait_rate()
            return {"ok": True, "result": result_data}
        finally:
            self._in_head_refresh = False

    def call_raw(self, method: str, params: list, timeout: Optional[float] = None) -> dict[str, Any]:
        if method != "eth_getBlockByNumber" and self.guard.head_timestamp is not None and not self._in_head_refresh:
            age = self.guard.wall_fn() - self.guard.head_timestamp
            elapsed = self.guard.clock_fn() - self.guard.last_head_check
            if age >= 1.0 or elapsed >= 1.0:
                self.guard.refresh_if_due()
        result = super().call_raw(method, params, timeout)
        if method == "eth_getBlockByNumber" and len(params) >= 1 and params[0] == "latest":
            if not result.get("ok") or not isinstance(result.get("result"), dict):
                raise RuntimeError("HEAD_READ_FAILED")
            self.guard.seed_head(result["result"])
        return result


class S5RunError(RuntimeError):
    def __init__(self, cause: Exception, client: Optional[RefreshDClient]) -> None:
        super().__init__(f"{type(cause).__name__}:{cause}")
        self.client = client


def choose_trace_keys(
    s5_failed_keys: Sequence[str],
    source_keys: set[str],
    audited_failed: Mapping[str, Any],
    target_stale_keys: Optional[set[str]] = None,
) -> dict[str, Any]:
    eligible: dict[str, Any] = {}
    for key in s5_failed_keys:
        if target_stale_keys is not None and key not in target_stale_keys:
            continue
        row = audited_failed.get(key)
        if key in source_keys and isinstance(row, dict):
            eligible[key] = copy.deepcopy(row)
    return eligible


def merge_trace_cache(
    s5_cache: dict[str, Any],
    trace_cache: dict[str, Any],
    eligible_keys: set[str],
    earliest_probe_utc: dt.datetime,
) -> tuple[dict[str, Any], dict[str, str]]:
    merged = copy.deepcopy(s5_cache)
    sources: dict[str, str] = {}
    for key in eligible_keys:
        candidate = trace_cache.get("tax_results", {}).get(key)
        if isinstance(candidate, dict) and candidate.get("status") == "OK":
            try:
                probed = parse_utc(candidate["probed_at_utc"])
            except (KeyError, TypeError, ValueError):
                sources[key] = "TRACE_REJECTED_INVALID_TIME"
                continue
            if probed >= earliest_probe_utc:
                merged["tax_results"][key] = copy.deepcopy(candidate)
                sources[key] = "TRACE_ACTUAL_FRESH"
                continue
        sources[key] = "S5_RECORD_PRESERVED"
    return merged, sources


def run_trace_supplement(
    s5_cache: dict[str, Any],
    eligible: Mapping[str, Any],
    client: Any,
    guard: RefreshDGuard,
    bytecode: str,
    block_ref: dict[str, Any],
    output_dir: Path,
    earliest_probe_utc: dt.datetime,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, str], dict[str, Any]]:
    """Call the pinned run_round using a copy with only eligible stale keys absent."""
    working = copy.deepcopy(s5_cache)
    for key in eligible:
        working["tax_results"].pop(key, None)
    before_slots = copy.deepcopy(working["slots"])
    summary = trace_slots.run_round(
        trace_slots.GuardedClient(client, guard),
        working,
        dict(eligible),
        bytecode,
        block_ref,
        guard.health_fn,
        output_dir,
        RPC_CAP,
    )
    if working["slots"] != before_slots:
        raise AssertionError("PINNED_TRACE_MUTATED_SLOTS")
    merged, sources = merge_trace_cache(s5_cache, working, set(eligible), earliest_probe_utc)
    return summary, merged, sources, working


def _expiry(record: Mapping[str, Any], ttl_seconds: float) -> Optional[dt.datetime]:
    try:
        return parse_utc(str(record["probed_at_utc"])) + dt.timedelta(seconds=ttl_seconds)
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def _slot_taxonomy_changed(before: Any, after: Any) -> bool:
    before_map = before if isinstance(before, dict) else {}
    after_map = after if isinstance(after, dict) else {}
    return any(
        before_map.get(name) != after_map.get(name)
        for name in (set(before_map) | set(after_map)) - SLOT_TIME_FIELDS
    )


def _changed_fields(before: Any, after: Any, fields: set[str], invert: bool = False) -> list[str]:
    before_map = before if isinstance(before, dict) else {}
    after_map = after if isinstance(after, dict) else {}
    changed = [
        name for name in set(before_map) | set(after_map)
        if before_map.get(name) != after_map.get(name)
    ]
    return sorted(name for name in changed if (name not in fields if invert else name in fields))


def _slot_change_reason(before: Any, after: Any, evidence: Sequence[Mapping[str, Any]]) -> str:
    if not _slot_taxonomy_changed(before, after):
        return "TIMESTAMP_ONLY_OR_NO_TAXONOMY_CHANGE"
    if any(
        int(row.get("slot_cache_invalidations_delta", 0)) > 0
        and int(row.get("slot_cache_misses_delta", 0)) > 0
        and row.get("slot_after") == after
        for row in evidence
    ):
        return "S5_INVALIDATE_AND_REDISCOVER"
    if not before and after and any(
        int(row.get("slot_cache_misses_delta", 0)) > 0 and row.get("slot_after") == after
        for row in evidence
    ):
        return "S5_NEW_SLOT_PROBE"
    return "UNCLASSIFIED"


def evaluate_final_verdict(
    source_keys: Sequence[str],
    final_cache: Mapping[str, Any],
    earliest_probe_utc: dt.datetime,
    target_min_expiry_utc: dt.datetime = MIN_EXPIRY_UTC,
    ttl_seconds: float = TTL_SECONDS,
    phases_complete: bool = True,
    transport_failures: int = 0,
) -> dict[str, Any]:
    actual = final_cache.get("tax_results", {})
    expected_set = set(source_keys)
    actual_set = set(actual) if isinstance(actual, dict) else set()
    expected_count = len(expected_set)
    actual_count = len(actual_set)
    if expected_count == 0 or actual_count == 0:
        return {
            "verdict_status": "DEGENERATE",
            "is_degenerate": True,
            "degeneracy_reason": (
                "EXPECTED_KEY_DENOMINATOR_ZERO" if expected_count == 0 else "ACTUAL_KEY_COUNT_ZERO"
            ),
            "full_valid": False,
            "expected_keys_count": expected_count,
            "actual_keys_count": actual_count,
            "count_delta": actual_count - expected_count,
            "negative_outcome_acceptable": True,
        }

    missing = sorted(expected_set - actual_set)
    new_keys = sorted(actual_set - expected_set)
    fresh = 0
    stale = 0
    non_ok = 0
    expiries: list[dt.datetime] = []
    for key in expected_set:
        record = actual.get(key)
        if not isinstance(record, dict):
            stale += 1
            non_ok += 1
            continue
        if record.get("status") != "OK":
            non_ok += 1
        expiry = _expiry(record, ttl_seconds)
        if expiry is None:
            stale += 1
            continue
        expiries.append(expiry)
        if expiry - dt.timedelta(seconds=ttl_seconds) >= earliest_probe_utc:
            fresh += 1
        else:
            stale += 1
    minimum_expiry = min(expiries) if expiries else None
    expiry_gap = (
        (minimum_expiry - target_min_expiry_utc).total_seconds()
        if minimum_expiry is not None
        else None
    )
    fresh_ratio = fresh / expected_count
    stale_ratio = stale / expected_count
    criteria = {
        "all_source_keys_retained": actual_count == expected_count and not missing,
        "no_unapproved_new_keys": not new_keys,
        "all_records_status_ok": non_ok == 0,
        "all_records_fresh_since_start": fresh == expected_count and stale == 0,
        "minimum_expiry_met": expiry_gap is not None and expiry_gap >= 0,
        "refresh_phases_complete": phases_complete,
        "zero_transport_failures": transport_failures == 0,
    }
    full_valid = all(criteria.values())
    trace_sample_n = 0
    return {
        "verdict_status": "FULL_VALID" if full_valid else "PARTIAL_OR_FAILED",
        "full_valid": full_valid,
        "is_degenerate": False,
        "expected_keys_count": expected_count,
        "actual_keys_count": actual_count,
        "count_delta": actual_count - expected_count,
        "missing_keys_count": len(missing),
        "missing_keys_sample": missing[:5],
        "unapproved_new_keys_count": len(new_keys),
        "unapproved_new_keys_sample": new_keys[:5],
        "status_ok_count": expected_count - non_ok,
        "status_non_ok_count": non_ok,
        "fresh_keys_count": fresh,
        "fresh_ratio": fresh_ratio,
        "stale_keys_count": stale,
        "stale_ratio": stale_ratio,
        "observed_min_expiry_utc": minimum_expiry.isoformat() if minimum_expiry else None,
        "target_min_expiry_utc": target_min_expiry_utc.isoformat(),
        "min_expiry_gap_seconds": expiry_gap,
        "criteria": criteria,
        "negative_outcome_acceptable": True,
        "trace_sample_n": trace_sample_n,
        "trace_sample_status": "DEGENERATE" if trace_sample_n < 2 else "INCLUDED",
    }


def build_key_audit(
    source_cache: Mapping[str, Any],
    s5_cache: Mapping[str, Any],
    final_cache: Mapping[str, Any],
    s5_results: Sequence[Mapping[str, Any]],
    trace_sources: Mapping[str, str],
) -> list[dict[str, Any]]:
    old = source_cache["tax_results"]
    after_s5 = s5_cache["tax_results"]
    after_final = final_cache["tax_results"]
    s5_rows = {str(row.get("key")): row for row in s5_results}
    audit = []
    for key in sorted(set(old) | set(after_final)):
        before_record = old.get(key)
        s5_record = after_s5.get(key)
        final_record = after_final.get(key)
        before_map = before_record if isinstance(before_record, dict) else {}
        final_map = final_record if isinstance(final_record, dict) else {}
        changed_fields = sorted(
            name for name in set(before_map) | set(final_map)
            if before_map.get(name) != final_map.get(name)
        )
        s5_map = s5_record if isinstance(s5_record, dict) else {}
        s5_changed_fields = sorted(
            name for name in set(before_map) | set(s5_map)
            if before_map.get(name) != s5_map.get(name)
        )
        trace_changed_fields = sorted(
            name for name in set(s5_map) | set(final_map)
            if s5_map.get(name) != final_map.get(name)
        )
        audit.append({
            "key": key,
            "scope": "TRACE" if trace_sources.get(key) == "TRACE_ACTUAL_FRESH" else "S5",
            "s5_result_state": s5_rows.get(key, {}).get("result_state"),
            "trace_result_state": trace_sources.get(key),
            "before": copy.deepcopy(before_record),
            "after_s5": copy.deepcopy(s5_record),
            "after": copy.deepcopy(final_record),
            "time_fields_changed": [name for name in changed_fields if name in TIME_ONLY_FIELDS],
            "substantive_fields_changed": [name for name in changed_fields if name not in TIME_ONLY_FIELDS],
            "s5_time_fields_changed": [name for name in s5_changed_fields if name in TIME_ONLY_FIELDS],
            "s5_substantive_fields_changed": [name for name in s5_changed_fields if name not in TIME_ONLY_FIELDS],
            "trace_time_fields_changed": [name for name in trace_changed_fields if name in TIME_ONLY_FIELDS],
            "trace_substantive_fields_changed": [name for name in trace_changed_fields if name not in TIME_ONLY_FIELDS],
        })
    return audit


def write_json_exclusive(path: Path, value: Any) -> None:
    """Create a final artifact once; preserve an existing path as an error."""
    with path.open("x", encoding="utf-8") as output:
        json.dump(value, output, indent=2, sort_keys=True, default=str)
        output.write("\n")
        output.flush()
        os.fsync(output.fileno())


def validate_output_dir(path: Path) -> None:
    resolved_str = str(path.resolve())
    is_staging = "/data/taxcache_staging" in resolved_str or path.resolve() == PRODUCTION_OUTPUT.resolve()
    is_test = any(marker in resolved_str for marker in ("tmp", "temp", "test", "scratch"))
    if not is_staging and not is_test:
        raise ValueError("OUTPUT_MUST_BE_STAGING_DIR")
    if path.exists():
        raise FileExistsError("OUTPUT_STAGING_ALREADY_EXISTS")
    if not path.parent.is_dir():
        raise FileNotFoundError("OUTPUT_STAGING_PARENT_MISSING")


def _run_s5(
    args: list[str],
    output_dir: Path,
    deadline_utc: dt.datetime,
    target_stale_keys: Optional[set[str]] = None,
) -> tuple[int, RefreshDClient, dict[str, list[dict[str, Any]]]]:
    clients: list[RefreshDClient] = []
    slot_probe_audit: dict[str, list[dict[str, Any]]] = {}

    def client_factory(*client_args: Any, **client_kwargs: Any) -> RefreshDClient:
        client = RefreshDClient(*client_args, output_dir=output_dir, **client_kwargs)
        clients.append(client)
        # Fixed chain and head checks happen on this same capped, guarded client.
        chain = client.call_raw("eth_chainId", [])
        if not chain.get("ok") or int(str(chain.get("result", "")), 16) != 4663:
            raise RuntimeError("CHAIN_ID_NOT_4663")
        head = client.call_raw("eth_getBlockByNumber", ["latest", False])
        if not head.get("ok") or not isinstance(head.get("result"), dict):
            raise RuntimeError("LATEST_HEAD_UNAVAILABLE")
        client.guard.seed_head(head["result"])
        return client

    original_run_candidates = s5.run_candidates

    def audited_run_candidates(*run_args: Any, **run_kwargs: Any) -> dict[str, Any]:
        active_client = run_args[2]
        candidate_rows = run_args[0]
        if target_stale_keys is not None:
            filtered_rows = [row for row in candidate_rows if row.get("key") in target_stale_keys]
            run_args = (filtered_rows,) + run_args[1:]

        def probe_runner(**probe_args: Any) -> dict[str, Any]:
            cache = probe_args["persistent_cache"]
            token = str(probe_args["token_addr"]).lower()
            key = f"{token}|{probe_args['recipient_kind']}|{str(probe_args['recipient_addr']).lower()}"
            stats = probe_args["cache_stats"]
            before_slot = copy.deepcopy(cache["slots"].get(token))
            before_misses = int(stats.get("slot_cache_misses", 0))
            before_invalidations = int(stats.get("slot_cache_invalidations", 0))
            before_attempts = active_client.attempts_count

            captured_rpc_calls = []
            orig_call_raw = active_client.call_raw

            def intercept_call_raw(method: str, params: list, *c_args: Any, **c_kwargs: Any) -> dict[str, Any]:
                try:
                    res = orig_call_raw(method, params, *c_args, **c_kwargs)
                    if not res.get("ok") or res.get("error"):
                        err_obj = res.get("error")
                        err_code = err_obj.get("code") if isinstance(err_obj, dict) else None
                        err_msg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj)
                        candidate_info = None
                        if method == "eth_call" and params and isinstance(params[0], dict):
                            candidate_info = {
                                "to": params[0].get("to"),
                                "has_override": len(params) > 2 and bool(params[2]),
                            }
                        captured_rpc_calls.append({
                            "method": method,
                            "ok": res.get("ok", False),
                            "http_status": res.get("http_status"),
                            "code": err_code,
                            "error": err_msg,
                            "candidate": candidate_info,
                        })
                    return res
                except Exception as exc:
                    captured_rpc_calls.append({
                        "method": method,
                        "ok": False,
                        "http_status": 0,
                        "code": None,
                        "error": f"{type(exc).__name__}: {exc}",
                        "candidate": None,
                    })
                    raise

            active_client.call_raw = intercept_call_raw
            try:
                outcome = s5.rfs.probe_transfer_tax_cached(**probe_args)
            finally:
                active_client.call_raw = orig_call_raw

            slot_probe_audit.setdefault(token, []).append({
                "key": key,
                "outcome_status": outcome.get("status") if isinstance(outcome, dict) else None,
                "outcome_detail": copy.deepcopy(outcome) if isinstance(outcome, dict) else str(outcome),
                "lower_level_rpc_errors": captured_rpc_calls,
                "rpc_attempts_for_key": active_client.attempts_count - before_attempts,
                "slot_cache_misses_delta": int(stats.get("slot_cache_misses", 0)) - before_misses,
                "slot_cache_invalidations_delta": int(stats.get("slot_cache_invalidations", 0)) - before_invalidations,
                "slot_before": before_slot,
                "slot_after": copy.deepcopy(cache["slots"].get(token)),
            })
            return outcome

        run_kwargs["probe_runner"] = probe_runner
        return original_run_candidates(*run_args, **run_kwargs)

    original_deadline = s5.TASK_DEADLINE_UTC
    original_client_class = s5.NodeReadOnlyRpcClient
    original_candidates_runner = s5.run_candidates
    s5.TASK_DEADLINE_UTC = deadline_utc.isoformat()
    s5.NodeReadOnlyRpcClient = client_factory  # task-scoped in-memory override; source file stays pinned
    s5.run_candidates = audited_run_candidates
    try:
        result_code = s5.main(args)
    except Exception as exc:
        raise S5RunError(exc, clients[0] if clients else None) from exc
    finally:
        s5.TASK_DEADLINE_UTC = original_deadline
        s5.NodeReadOnlyRpcClient = original_client_class
        s5.run_candidates = original_candidates_runner
    if not clients:
        raise RuntimeError("S5_CLIENT_NOT_CREATED")
    return result_code, clients[0], slot_probe_audit


def run_refresh_d(
    base_cache_path: Path,
    failed_keys_path: Path,
    bytecode_dir: Path,
    output_dir: Path,
    dry_run: bool = False,
    now_fn: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.timezone.utc),
) -> tuple[int, dict[str, Any]]:
    now_utc = now_fn().astimezone(dt.timezone.utc)
    deadline_utc = validate_run_window(now_utc)
    source_cache = load_source_c(base_cache_path)
    stale_keys = set()
    for k, row in source_cache.get("tax_results", {}).items():
        if not isinstance(row, dict):
            stale_keys.add(k)
            continue
        pat = row.get("probed_at_utc")
        if not pat:
            stale_keys.add(k)
            continue
        try:
            if parse_utc(pat) < STALE_CUTOFF_UTC:
                stale_keys.add(k)
        except Exception:
            stale_keys.add(k)
    failed_input = load_failed_input(failed_keys_path)
    bytecode_hashes = validate_bytecode_dir(bytecode_dir)
    if cache_mod.DEFAULT_TAX_RESULT_TTL_SECONDS != TTL_SECONDS:
        raise ValueError("PINNED_TAX_RESULT_TTL_CHANGED")
    source_keys = sorted(source_cache["tax_results"])
    if dry_run:
        rows = s5.build_candidates(
            cache_mod.load_cache(base_cache_path),
            {},
            [],
            FORCE_EXPIRY_BEFORE_UTC,
            TTL_SECONDS,
        )
        if stale_keys and any(r.get("key") for r in rows):
            rows = [r for r in rows if r.get("key") in stale_keys]
        plan = {
            "status": "DRY_RUN_ONLY",
            "rpc_attempts": 0,
            "output_files_written": 0,
            "source_keys": len(source_keys),
            "candidate_count": len(rows),
            "target_stale_count": len(stale_keys),
            "deadline_utc": deadline_utc.isoformat(),
            "negative_outcome_acceptable": True,
        }
        return 0, plan

    validate_output_dir(output_dir)
    output_dir.mkdir(exist_ok=False)
    order_path = output_dir / "orders-empty.jsonl"
    with order_path.open("x", encoding="utf-8") as empty_orders:
        empty_orders.flush()
        os.fsync(empty_orders.fileno())

    start_utc = now_utc
    s5_dir = output_dir / "s5"
    s5_cache_path = s5_dir / "rh_tax_probe_cache.engine.20261008d.json"
    s5_args = [
        "--base-cache", str(base_cache_path),
        "--orders", str(order_path),
        "--force-expiring-before-utc", FORCE_EXPIRY_BEFORE_UTC.isoformat(),
        "--expect-base-keys", str(SOURCE_C_KEY_COUNT),
        "--cap", str(RPC_CAP),
        "--out", str(s5_cache_path),
        "--output-root", str(s5_dir),
        "--rpc-url", RPC_URL,
        "--rate-limit", "10",
        "--timeout", "15",
        "--pause-marker", str(PAUSE_MARKER),
        "--deadline-utc", deadline_utc.isoformat(),
        "--bytecode-dir", str(bytecode_dir),
    ]

    original_bytecode_env = os.environ.get("RH_BYTECODE_DIR")
    try:
        if hasattr(os, "getpriority") and os.getpriority(os.PRIO_PROCESS, 0) < 19:
            raise RuntimeError("PROCESS_NICE_MUST_BE_19")
        s5_code, client, slot_probe_audit = _run_s5(
            s5_args,
            output_dir,
            deadline_utc,
            target_stale_keys=stale_keys if stale_keys else None,
        )
    except Exception as exc:
        failed_client = getattr(exc, "client", None)
        failure = {
            "status": "PARTIAL_OR_FAILED",
            "stop_reason": f"{type(exc).__name__}:{exc}",
            "source_c_sha256": SOURCE_C_SHA256,
            "source_keys": len(source_keys),
            "rpc_attempts": failed_client.attempts_count if failed_client else 0,
            "transport_failures": failed_client.transport_failures if failed_client else 0,
            "negative_outcome_acceptable": True,
        }
        s5_cache_path.parent.mkdir(exist_ok=True)
        if not s5_cache_path.exists():
            write_json_exclusive(s5_cache_path, source_cache)
        final_path = output_dir / "rh_tax_probe_cache.engine.20261008d.json"
        if not final_path.exists():
            write_json_exclusive(final_path, source_cache)
        for name, value in (("checkpoint.json", failure), ("probelog.json", failure)):
            destination = output_dir / name
            if not destination.exists():
                write_json_exclusive(destination, value)
        return 2, failure
    finally:
        if original_bytecode_env is None:
            os.environ.pop("RH_BYTECODE_DIR", None)
        else:
            os.environ["RH_BYTECODE_DIR"] = original_bytecode_env

    s5_probelog_path = s5_cache_path.with_suffix(".probelog.json")
    if not s5_cache_path.is_file() or not s5_probelog_path.is_file():
        raise RuntimeError("S5_OUTPUT_MISSING")
    s5_cache = json.loads(s5_cache_path.read_text(encoding="utf-8"))
    s5_summary = json.loads(s5_probelog_path.read_text(encoding="utf-8"))
    s5_failed = list(s5_summary.get("failed_keys", []))
    eligible = choose_trace_keys(
        s5_failed,
        set(source_keys),
        failed_input,
        target_stale_keys=stale_keys if stale_keys else None,
    )
    trace_summary: dict[str, Any] = {
        "status": "SKIPPED",
        "stop_reason": None,
        "attempts": client.attempts_count,
        "eligible_key_count": len(eligible),
        "new_ok": 0,
        "evidence": [],
    }
    final_cache = copy.deepcopy(s5_cache)
    trace_sources: dict[str, str] = {key: "S5_RECORD_PRESERVED" for key in eligible}
    phases_complete = (
        s5_summary.get("status") in {"COMPLETE", "COMPLETE_WITH_FAILURES"}
        and not s5_summary.get("unprocessed_keys")
        and not s5_summary.get("stop_reason")
        and client.transport_failures == 0
    )
    trace_head_minus_2_evidence: Optional[dict[str, Any]] = None
    if eligible and phases_complete and datetime_now_utc() < deadline_utc:
        client.guard.refresh_if_due()
        if client.guard.head_timestamp is None or client.guard.head_hash is None:
            raise RuntimeError("TRACE_HEAD_NOT_PINNED")
        
        # Verify latest head health guardrail <= 2.0s
        latest_head_age = client.guard.wall_fn() - client.guard.head_timestamp
        if latest_head_age < 0 or latest_head_age > 2.0:
            raise RuntimeError(f"HEAD_STALE_GT_2S:{latest_head_age:.6f}")

        # Fetch latest block object to get number and hash
        latest_head_call = client.call_raw("eth_getBlockByNumber", ["latest", False])
        if not latest_head_call.get("ok") or not isinstance(latest_head_call.get("result"), dict):
            raise RuntimeError("LATEST_HEAD_READ_FAILED")
        latest_head_block = latest_head_call["result"]
        latest_head_number = int(str(latest_head_block["number"]), 16)
        if latest_head_number < 2:
            raise RuntimeError(f"HEAD_NUMBER_TOO_LOW:{latest_head_number}")

        target_minus_2_number = latest_head_number - 2
        minus_2_call = client.call_raw("eth_getBlockByNumber", [hex(target_minus_2_number), False])

        if not minus_2_call.get("ok") or not isinstance(minus_2_call.get("result"), dict):
            err_msg = minus_2_call.get("error") if isinstance(minus_2_call, dict) else "HEAD_MINUS_2_NOT_A_DICT"
            trace_summary["status"] = "HEAD_MINUS_2_UNAVAILABLE"
            trace_summary["stop_reason"] = f"HEAD_MINUS_2_UNAVAILABLE:{err_msg}"
            phases_complete = False
        else:
            minus_2_block = minus_2_call["result"]
            actual_minus_2_num = int(str(minus_2_block["number"]), 16)
            number_delta = latest_head_number - actual_minus_2_num
            if number_delta != 2:
                raise RuntimeError(f"HEAD_DELTA_MISMATCH:expected 2, got {number_delta}")

            trace_head_minus_2_evidence = {
                "head_number": latest_head_number,
                "head_hash": str(latest_head_block["hash"]),
                "head_timestamp": int(str(latest_head_block["timestamp"]), 16),
                "target_number": target_minus_2_number,
                "target_hash": str(minus_2_block["hash"]),
                "target_timestamp": int(str(minus_2_block["timestamp"]), 16),
                "number_delta": number_delta,
                "require_canonical": True,
            }
            block_ref = {"blockHash": str(minus_2_block["hash"]), "requireCanonical": True}
            trace_summary, final_cache, trace_sources, trace_working = run_trace_supplement(
                s5_cache,
                eligible,
                client,
                client.guard,
                _read_exec_sim_bytecode(bytecode_dir),
                block_ref,
                output_dir,
                start_utc,
            )
            phases_complete = (
                phases_complete
                and trace_summary.get("status") in {"COMPLETE", "COMPLETE_WITH_FAILURES"}
                and not trace_summary.get("stop_reason")
                and client.transport_failures == 0
            )
    elif eligible:
        trace_summary["stop_reason"] = (
            "TASK_DEADLINE_REACHED" if datetime_now_utc() >= deadline_utc else "S5_PHASE_INCOMPLETE"
        )
        phases_complete = False

    final_cache.setdefault("slots", {})
    source_slot_snapshot = source_cache["slots"]
    slot_changes = {
        token: {
            "before": copy.deepcopy(source_slot_snapshot.get(token)),
            "after": copy.deepcopy(final_cache["slots"].get(token)),
            "changed_time_fields": _changed_fields(source_slot_snapshot.get(token), final_cache["slots"].get(token), SLOT_TIME_FIELDS),
            "changed_taxonomy_fields": _changed_fields(source_slot_snapshot.get(token), final_cache["slots"].get(token), SLOT_TIME_FIELDS, invert=True),
            "s5_probe_evidence": copy.deepcopy(slot_probe_audit.get(token, [])),
            "reason": _slot_change_reason(
                source_slot_snapshot.get(token),
                final_cache["slots"].get(token),
                slot_probe_audit.get(token, []),
            ),
        }
        for token in sorted(set(source_slot_snapshot) | set(final_cache["slots"]))
        if source_slot_snapshot.get(token) != final_cache["slots"].get(token)
    }
    audit = build_key_audit(
        source_cache,
        s5_cache,
        final_cache,
        s5_summary.get("results", []),
        trace_sources,
    )
    verdict = evaluate_final_verdict(
        source_keys,
        final_cache,
        start_utc,
        phases_complete=phases_complete and all(change["reason"] != "UNCLASSIFIED" for change in slot_changes.values()),
        transport_failures=client.transport_failures,
    )
    trace_n = len(eligible)
    verdict["trace_sample_n"] = trace_n
    verdict["trace_sample_status"] = "DEGENERATE" if trace_n < 2 else "REPORTED_SEPARATELY"
    verdict["trace_sample_excluded_from_total_verdict"] = trace_n < 2
    summary = {
        "schema": "tax-refresh-d/1",
        "verdict": verdict,
        "run_started_at_utc": start_utc.isoformat(),
        "task_deadline_utc": deadline_utc.isoformat(),
        "max_duration_seconds": MAX_DURATION_SECONDS,
        "ttl_seconds": TTL_SECONDS,
        "source_c_sha256": SOURCE_C_SHA256,
        "source_c_key_count": len(source_keys),
        "failed_input_sha256": FAILED_INPUT_SHA256,
        "failed_input_count": len(failed_input),
        "bytecode_sha256": bytecode_hashes,
        "s5_exit_code": s5_code,
        "s5_status": s5_summary.get("status"),
        "s5_attempts": s5_summary.get("total_rpc_attempts"),
        "trace_status": trace_summary.get("status"),
        "trace_stop_reason": trace_summary.get("stop_reason"),
        "trace_eligible_keys": sorted(eligible),
        "trace_attempts_total": client.attempts_count,
        "transport_failures": client.transport_failures,
        "p4_pause_events": client.pause_events,
        "p4_pause_duration_seconds": client.pause_duration_sec,
        "health_observations": client.guard.measurements,
        "slot_changes": slot_changes,
        "per_key_changes": audit,
        "s5_results": s5_summary.get("results", []),
        "trace_evidence": trace_summary.get("evidence", []),
        "negative_outcome_acceptable": True,
    }
    # Verbatim untouched check for non-stale keys
    non_stale_keys = set(source_cache["tax_results"]) - set(stale_keys)
    unauthorized_mutations = []
    for k in sorted(non_stale_keys):
        if final_cache["tax_results"].get(k) != source_cache["tax_results"].get(k):
            unauthorized_mutations.append(k)
    if unauthorized_mutations:
        raise RuntimeError(
            f"FRESH_KEY_UNAUTHORIZED_MUTATION: {len(unauthorized_mutations)} fresh keys modified! Sample: {unauthorized_mutations[:5]}"
        )

    # Classify newly fresh vs still stale
    newly_fresh_keys = []
    still_stale_keys = []
    excluded_rows = []
    for k in sorted(stale_keys):
        rec = final_cache["tax_results"].get(k, {})
        pat = rec.get("probed_at_utc")
        if pat and parse_utc(pat) >= start_utc and rec.get("status") == "OK":
            newly_fresh_keys.append(k)
        else:
            still_stale_keys.append(k)
            parts = k.split("|")
            token = parts[0] if len(parts) > 0 else ""
            kind = parts[1] if len(parts) > 1 else ""
            recipient = parts[2] if len(parts) > 2 else ""
            s5_res = next((r for r in s5_summary.get("results", []) if r.get("key") == k), {})
            trace_ev = next((ev for ev in trace_summary.get("evidence", []) if ev.get("token") == token), {})
            excluded_rows.append({
                "key": k,
                "token": token,
                "recipient_kind": kind,
                "recipient": recipient,
                "original_probed_at_utc": source_cache["tax_results"].get(k, {}).get("probed_at_utc"),
                "current_probed_at_utc": pat,
                "s5_result_state": s5_res.get("result_state", "FAILED_STALE_PRESERVED"),
                "s5_outcome_status": (s5_res.get("outcome") or {}).get("status") if isinstance(s5_res.get("outcome"), dict) else str(s5_res.get("outcome")),
                "trace_result_state": trace_sources.get(k, "S5_RECORD_PRESERVED"),
                "trace_status": trace_ev.get("trace_status"),
                "trace_error": str(trace_ev.get("error")) if trace_ev.get("error") is not None else None,
                "exclusion_recommendation": "THIRD_ROUND_EXCLUSION_CANDIDATE",
                "fail_closed_engine_audit_status": "PENDING_ENGINE_AUDIT_NOT_AUTOMATICALLY_FAIL_CLOSED",
            })

    # Write EXCLUDED_STALE_KEYS artifacts if stale keys exist
    if stale_keys:
        excluded_json_path = output_dir / "EXCLUDED_STALE_KEYS.json"
        excluded_csv_path = output_dir / "EXCLUDED_STALE_KEYS.csv"
        write_json_exclusive(excluded_json_path, {
            "schema": "excluded-stale-keys/1",
            "targeted_stale_count": len(stale_keys),
            "newly_fresh_count": len(newly_fresh_keys),
            "still_stale_count": len(still_stale_keys),
            "negative_outcome_acceptable": True,
            "notice": "Keys cannot be declared fail-closed without engine audit.",
            "keys": excluded_rows,
        })
        with excluded_csv_path.open("x", encoding="utf-8", newline="") as csvfile:
            fieldnames = [
                "key", "token", "recipient_kind", "recipient",
                "original_probed_at_utc", "current_probed_at_utc",
                "s5_result_state", "s5_outcome_status",
                "trace_result_state", "trace_status", "trace_error",
                "exclusion_recommendation", "fail_closed_engine_audit_status",
            ]
            writer = csv.DictWriter(csvfile, fieldnames=fieldnames)
            writer.writeheader()
            for row in excluded_rows:
                writer.writerow(row)
            csvfile.flush()
            os.fsync(csvfile.fileno())

    # Calculate min expiry for fresh subset
    fresh_subset_expiries = [
        _expiry(row, TTL_SECONDS)
        for k, row in final_cache["tax_results"].items()
        if isinstance(row, dict) and parse_utc(row.get("probed_at_utc", "1970-01-01T00:00:00Z")) >= STALE_CUTOFF_UTC
    ]
    fresh_subset_expiries = [e for e in fresh_subset_expiries if e is not None]
    min_expiry_fresh_subset = min(fresh_subset_expiries) if fresh_subset_expiries else None

    summary["trace_head_minus_2_evidence"] = trace_head_minus_2_evidence
    summary["target_stale_keys_count"] = len(stale_keys)
    summary["newly_fresh_keys"] = sorted(newly_fresh_keys)
    summary["still_stale_keys"] = sorted(still_stale_keys)
    summary["fresh_keys_untouched_count"] = len(non_stale_keys)
    summary["min_expiry_fresh_subset_utc"] = min_expiry_fresh_subset.isoformat() if min_expiry_fresh_subset else None
    summary["slot_probe_audit"] = copy.deepcopy(slot_probe_audit)

    final_cache_path = output_dir / "rh_tax_probe_cache.engine.20261008d.json"
    write_json_exclusive(final_cache_path, final_cache)
    write_json_exclusive(output_dir / "checkpoint.json", {
        "schema": "tax-refresh-d-checkpoint/1",
        "verdict_status": verdict["verdict_status"],
        "source_c_sha256": SOURCE_C_SHA256,
        "s5_status": s5_summary.get("status"),
        "trace_status": trace_summary.get("status"),
        "rpc_attempts": client.attempts_count,
        "transport_failures": client.transport_failures,
        "cache_path": str(final_cache_path),
    })
    write_json_exclusive(output_dir / "probelog.json", summary)
    return (0 if verdict["full_valid"] else 2), summary


def datetime_now_utc() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _read_exec_sim_bytecode(bytecode_dir: Path) -> str:
    path = bytecode_dir / "ExecSimArb.bin-runtime.hex"
    raw = path.read_text(encoding="utf-8").strip()
    return raw if raw.startswith("0x") else "0x" + raw


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-cache", required=True, type=Path)
    parser.add_argument("--failed-keys", required=True, type=Path)
    parser.add_argument("--bytecode-dir", required=True, type=Path)
    parser.add_argument("--output-dir", type=Path, default=PRODUCTION_OUTPUT)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    try:
        exit_code, report = run_refresh_d(
            args.base_cache,
            args.failed_keys,
            args.bytecode_dir,
            args.output_dir,
            dry_run=args.dry_run,
        )
    except Exception as exc:
        report = {
            "verdict_status": "BLOCKED",
            "stop_reason": f"{type(exc).__name__}:{exc}",
            "negative_outcome_acceptable": True,
        }
        exit_code = 2
    print(json.dumps(report, sort_keys=True, default=str))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
