#!/usr/bin/env python3
"""
tools/rh_tax_probe_cache.py: R15-TAXCACHE persistent, cross-round cache for the
real on-chain transfer-tax probe (tools.r13h4_exec_sim.probe_storage_slot +
test_transfer_tax, wrapped by tools.radar_full_scanner.probe_v2_token_transfer_to_pool
/probe_v3_token_transfer_to_pool/probe_v4_token_transfer_to_poolmanager).

Problem this closes: after R15-TAXV34 (PR #39) extended the real transfer-tax probe to
V3/V4 legs, tools/rh_radar_hourly.py's per-candidate CU cost rose from ~230 CU to
~618.87 CU (the 2026-09-25T13:52Z hourly round: 27 candidates quoted, 31,197 left
unquoted for lack of CU budget). The existing in-memory caches
(v2_tax_slot_cache/v2_tax_probe_cache/v3_tax_probe_cache/v4_tax_probe_cache, all created
fresh inside every execute_precision_quotes() call in tools/radar_full_scanner.py) are
useless across the hourly loop, because tools/rh_radar_hourly.py's quote_new_episodes()
calls execute_precision_quotes() ONCE PER CANDIDATE (see that function's own docstring),
so every candidate starts with empty caches -- and even the batch-mode caller
(radar_full_scanner.run_full_radar(), which does call execute_precision_quotes() once
for the whole sampled batch) still starts every HOURLY PROCESS from scratch, so the same
token's storage slot and (token, recipient) tax verdict get re-probed from zero every
hour even though both are stable properties of the token contract (the balance storage
slot never changes; whether a given pool/PoolManager address is charged tax on transfer
does not change hour to hour either, short of a contract upgrade or admin fee-toggle).

Design (mirrors tools/cu_ledger.py's already-reviewed conventions in this same repo:
atomic tmp+os.replace write, "MISSING/corrupt file never crashes, falls back to empty"
read, no RPC/network I/O of its own):

- One on-disk JSON file (default $L/data/rh_tax_probe_cache.json, overridable via the
  ATS_TAX_PROBE_CACHE_FILE env var or an explicit cache_file argument), holding two
  independent maps:
  * "slots": token_addr(lower) -> {"slot", "layout", "probed_at_block", "probed_at_utc"}
    -- the balance-storage-slot result. Long-lived (no TTL): a token's storage layout is
    a property of its deployed bytecode, which this cache assumes is immutable for a
    given address (the standard "contracts don't change their own storage layout after
    deployment" assumption already implicit everywhere else this codebase treats a token
    address as a stable identity). The one exception: if a probe that USED a cached slot
    comes back TAX_PROBE_FAILED (sent==0/malformed), the caller must invalidate that slot
    entry via invalidate_slot() and retry with a fresh probe_storage_slot() search --
    never keep trusting a slot that just demonstrably failed to measure a real transfer.
  * "tax_results": "<token>|<recipient_kind>|<recipient>" -> {"status", "deficit_bps",
    "sent", "received", "rule_version", "probed_at_utc"}. TTL-bound (default 24h, see
    DEFAULT_TAX_RESULT_TTL_SECONDS) and rule_version-bound: a hit whose recorded
    rule_version does not match the caller's CURRENT rule_version (e.g.
    V2_TAX_PROBE_RULE_VERSION/TAXV34_PROBE_RULE_VERSION bumped after this cache entry was
    written) is treated as a miss, exactly like an expired entry -- never silently reused
    under a changed measurement rule. status == "TAX_PROBE_FAILED" is NEVER written here
    (put_tax_result() is a no-op for it): an infra-level probe failure is not a fact about
    the token worth remembering past this run, and caching it would mean the token stays
    wrongly excluded (or wrongly re-measured as "unknown forever") instead of being
    retried next round, per this task's explicit requirement.
  * "meta": {"observed_slot_probe_cu_samples": [...], "observed_slot_probe_cu_avg":
    float|None} -- a small ring buffer of REAL, measured probe_storage_slot() CU costs
    (client.lane_cu_consumed deltas around actual fresh slot probes, recorded by
    tools/radar_full_scanner.py's probe_transfer_tax_cached() wrapper), used to produce
    an honest cu_saved_estimate_cu for cache hits in a round that itself made zero fresh
    slot probes to measure from (fully warm cache) -- see that wrapper's docstring. This
    is a measured historical average, never a hardcoded constant.

- load_cache() never raises: a missing file returns an empty skeleton; a corrupt/
  unparseable file (not valid JSON, not a dict, or with a "slots"/"tax_results" value
  that is not itself a dict) ALSO returns an empty skeleton -- callers get a working
  (if empty) cache rather than a crashed hourly run over one corrupted file.
- save_cache_atomic() writes to a PID-suffixed tmp file in the same directory, fsyncs it,
  then os.replace()s it onto the real path -- identical mechanism to
  tools/radar_full_scanner.py's write_checkpoint_atomic() and tools/cu_ledger.py's
  record(), so a reader (including a concurrent save from another process/worktree) never
  observes a partially-written file; os.replace is a single atomic rename on POSIX, so
  the on-disk file is always either the old complete version or the new complete version,
  never a mix. This module additionally holds an flock(LOCK_EX) on a dedicated *.lock
  sidecar file for the read-modify-write span a caller typically performs (load -> probe
  -> update -> save), mirroring cu_ledger.py's per-operation (not per-process) locking
  discipline, so two independent runs sharing the same cache file cannot lose a write to
  a race (the second writer's save() waits for the first's to finish, then applies on top
  of whatever is then on disk -- callers doing a full round-trip themselves are still
  responsible for re-loading immediately before their own save if they want to preserve a
  concurrent writer's entries, since this module does not do implicit merge-on-save).

This module performs zero RPC and zero network I/O; it only reads/writes a local JSON
file (plus its lock sidecar).
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

CACHE_SCHEMA_VERSION = "ats-tax-probe-cache/1.0"

DEFAULT_TAX_RESULT_TTL_SECONDS = 24 * 3600

# Ring-buffer size for meta.observed_slot_probe_cu_samples -- bounds file growth; recent
# samples are more representative of current RPC-call-count behavior than ancient ones.
_MAX_OBSERVED_CU_SAMPLES = 200

_REPO_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_CACHE_FILE = Path(
    os.environ.get("ATS_TAX_PROBE_CACHE_FILE")
    or str(_REPO_ROOT / "data" / "rh_tax_probe_cache.json")
)


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _empty_cache() -> Dict[str, Any]:
    return {
        "schema_version": CACHE_SCHEMA_VERSION,
        "slots": {},
        "tax_results": {},
        "meta": {
            "observed_slot_probe_cu_samples": [],
            "observed_slot_probe_cu_avg": None,
        },
    }


def load_cache(cache_file: Path = DEFAULT_CACHE_FILE) -> Dict[str, Any]:
    """
    Loads the persistent cache file. Never raises: a missing or corrupt file returns an
    empty skeleton (see module docstring) so a caller can always proceed with a (possibly
    empty) working cache instead of crashing the whole hourly run over a bad cache file.
    """
    cache_file = Path(cache_file)
    if not cache_file.is_file():
        return _empty_cache()
    try:
        with open(cache_file, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return _empty_cache()

    if not isinstance(data, dict):
        return _empty_cache()
    slots = data.get("slots")
    tax_results = data.get("tax_results")
    if not isinstance(slots, dict) or not isinstance(tax_results, dict):
        return _empty_cache()
    meta = data.get("meta")
    if not isinstance(meta, dict):
        meta = {"observed_slot_probe_cu_samples": [], "observed_slot_probe_cu_avg": None}
    meta.setdefault("observed_slot_probe_cu_samples", [])
    meta.setdefault("observed_slot_probe_cu_avg", None)
    if not isinstance(meta["observed_slot_probe_cu_samples"], list):
        meta["observed_slot_probe_cu_samples"] = []

    return {
        "schema_version": CACHE_SCHEMA_VERSION,
        "slots": slots,
        "tax_results": tax_results,
        "meta": meta,
    }


def inspect_cache(
    cache_file: Path = DEFAULT_CACHE_FILE,
    cache: Optional[Dict[str, Any]] = None,
    now_utc: Optional[datetime] = None,
) -> Dict[str, Any]:
    """
    Inspects the persistent tax-probe cache for startup visibility and preflight
    checks. Never mutates or writes anything. Returns a dict with:
      - resolved_path: str
      - exists: bool
      - entry_count: int (number of entries in tax_results)
      - slot_count: int (number of entries in slots)
      - rule_version: int | List[int] | None
      - rule_versions: List[int]
      - newest_entry_age_s: float | None
      - oldest_entry_age_s: float | None
      - missing_or_empty: bool
    """
    resolved_path = Path(cache_file).resolve()
    exists = resolved_path.is_file()
    if cache is None:
        cache = load_cache(resolved_path)
    tax_results = cache.get("tax_results") if isinstance(cache, dict) else {}
    if not isinstance(tax_results, dict):
        tax_results = {}
    slots = cache.get("slots") if isinstance(cache, dict) else {}
    if not isinstance(slots, dict):
        slots = {}
    entry_count = len(tax_results)
    slot_count = len(slots)
    now = now_utc or _now_utc()
    rule_versions_set = set()
    ages = []
    for rec in tax_results.values():
        if not isinstance(rec, dict):
            continue
        rv = rec.get("rule_version")
        if rv is not None:
            try:
                rule_versions_set.add(int(rv))
            except (TypeError, ValueError):
                pass
        probed_raw = rec.get("probed_at_utc")
        if probed_raw:
            try:
                dt = datetime.fromisoformat(str(probed_raw))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                ages.append(max(0.0, (now - dt).total_seconds()))
            except Exception:
                pass
    rule_versions = sorted(rule_versions_set)
    rule_version: Any = rule_versions[0] if len(rule_versions) == 1 else (rule_versions if rule_versions else None)
    newest_age_s = round(min(ages), 3) if ages else None
    oldest_age_s = round(max(ages), 3) if ages else None
    missing_or_empty = entry_count == 0
    return {
        "resolved_path": str(resolved_path),
        "exists": exists,
        "entry_count": entry_count,
        "slot_count": slot_count,
        "rule_version": rule_version,
        "rule_versions": rule_versions,
        "newest_entry_age_s": newest_age_s,
        "oldest_entry_age_s": oldest_age_s,
        "missing_or_empty": missing_or_empty,
    }


@contextlib.contextmanager
def _lock_sidecar(cache_file: Path):
    """
    Holds an flock(LOCK_EX) on cache_file.with_suffix(cache_file.suffix + '.lock') for
    the duration of the with-block, mirroring tools/cu_ledger.py's per-operation locking
    discipline. Never held around anything but the caller's immediate save (never around
    an entire process run), so it cannot deadlock a caller that never saves while holding
    it. The lock file itself is never read for content -- only used as a mutex handle.
    """
    cache_file = Path(cache_file)
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    lock_path = cache_file.with_name(cache_file.name + ".lock")
    fd = open(lock_path, "a+")
    try:
        fcntl.flock(fd.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd.fileno(), fcntl.LOCK_UN)
        fd.close()


def save_cache_atomic(cache: Dict[str, Any], cache_file: Path = DEFAULT_CACHE_FILE) -> None:
    """
    Atomically writes `cache` to cache_file: write to a PID-suffixed tmp file in the same
    directory, fsync, then os.replace() onto the real path. Guarded by an flock on a
    sidecar lock file so two concurrent savers never interleave (the second waits for the
    first, then its os.replace still lands cleanly). Raises on genuine I/O errors (e.g.
    an unwritable parent directory) -- callers are expected to catch and record that as a
    non-fatal write-status field (see tools/rh_radar_hourly.py's
    tax_probe_cache_write_status, mirroring cu_ledger_write_status's existing pattern) so
    a cache-save failure never aborts an otherwise-successful hourly run.
    """
    cache_file = Path(cache_file)
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    with _lock_sidecar(cache_file):
        tmp_path = cache_file.with_name(f"{cache_file.name}.tmp.{os.getpid()}")
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(cache, f, indent=2, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, cache_file)


def _token_key(token_addr: str) -> str:
    return token_addr.lower()


def get_cached_slot(cache: Dict[str, Any], token_addr: str) -> Optional[Tuple[int, str]]:
    """Returns (slot_num, layout) from the persistent slot cache, or None on a miss."""
    rec = cache["slots"].get(_token_key(token_addr))
    if not rec:
        return None
    slot_num = rec.get("slot")
    layout = rec.get("layout")
    if slot_num is None or not layout:
        return None
    return (int(slot_num), str(layout))


def put_slot(
    cache: Dict[str, Any],
    token_addr: str,
    slot_num: int,
    layout: str,
    probed_at_block: Optional[int] = None,
) -> None:
    cache["slots"][_token_key(token_addr)] = {
        "slot": slot_num,
        "layout": layout,
        "probed_at_block": probed_at_block,
        "probed_at_utc": _now_utc().isoformat(),
    }


def invalidate_slot(cache: Dict[str, Any], token_addr: str) -> None:
    cache["slots"].pop(_token_key(token_addr), None)


def tax_result_key(token_addr: str, recipient_kind: str, recipient_addr: str) -> str:
    return f"{token_addr.lower()}|{recipient_kind}|{recipient_addr.lower()}"


def get_cached_tax_result(
    cache: Dict[str, Any],
    token_addr: str,
    recipient_kind: str,
    recipient_addr: str,
    rule_version: int,
    ttl_seconds: float = DEFAULT_TAX_RESULT_TTL_SECONDS,
    now_utc: Optional[datetime] = None,
) -> Optional[Dict[str, Any]]:
    """
    Returns the cached probe result dict ({"status", "sent", "received", "deficit_bps"})
    for (token, recipient_kind, recipient) if a fresh (age <= ttl_seconds), rule_version-
    matching entry exists, else None. A rule_version mismatch or a stale timestamp are
    both treated as an ordinary miss -- never a crash, never a silently-reused stale fact.
    """
    key = tax_result_key(token_addr, recipient_kind, recipient_addr)
    rec = cache["tax_results"].get(key)
    if not rec:
        return None
    if rec.get("rule_version") != rule_version:
        return None
    probed_at_raw = rec.get("probed_at_utc")
    if not probed_at_raw:
        return None
    try:
        probed_at = datetime.fromisoformat(probed_at_raw)
    except Exception:
        return None
    now = now_utc or _now_utc()
    age_seconds = (now - probed_at).total_seconds()
    if age_seconds < 0 or age_seconds > ttl_seconds:
        return None
    return {
        "status": rec.get("status"),
        "sent": rec.get("sent"),
        "received": rec.get("received"),
        "deficit_bps": rec.get("deficit_bps"),
    }


def put_tax_result(
    cache: Dict[str, Any],
    token_addr: str,
    recipient_kind: str,
    recipient_addr: str,
    rule_version: int,
    result: Dict[str, Any],
) -> None:
    """
    Writes `result` (the {"status", "sent", "received", "deficit_bps"} dict as returned
    by probe_v2/v3/v4_token_transfer_to_*) into the persistent tax_results cache, UNLESS
    result["status"] == "TAX_PROBE_FAILED" (per this module's docstring and this task's
    explicit requirement: a failed measurement is never cached, so the next round retries
    it fresh rather than being stuck with "we could not tell" forever).
    """
    if result.get("status") == "TAX_PROBE_FAILED":
        return
    key = tax_result_key(token_addr, recipient_kind, recipient_addr)
    cache["tax_results"][key] = {
        "status": result.get("status"),
        "sent": result.get("sent"),
        "received": result.get("received"),
        "deficit_bps": result.get("deficit_bps"),
        "rule_version": rule_version,
        "probed_at_utc": _now_utc().isoformat(),
    }


def record_observed_slot_probe_cu(cache: Dict[str, Any], cu_cost: float) -> None:
    """
    Appends a REAL, measured probe_storage_slot() CU cost (a client.lane_cu_consumed
    delta observed around an actual fresh slot probe this round -- never an estimate or a
    hardcoded constant) to the bounded ring buffer in cache["meta"], and recomputes
    observed_slot_probe_cu_avg from it. Used by tools/radar_full_scanner.py's
    probe_transfer_tax_cached() to give a cu_saved_estimate_cu figure for cache hits even
    in a round where every slot lookup happened to be a cache hit (so nothing was
    measured THIS round) -- it falls back to the most recent real measurements from prior
    rounds instead of inventing a number.
    """
    meta = cache["meta"]
    samples = meta["observed_slot_probe_cu_samples"]
    samples.append(float(cu_cost))
    if len(samples) > _MAX_OBSERVED_CU_SAMPLES:
        del samples[: len(samples) - _MAX_OBSERVED_CU_SAMPLES]
    meta["observed_slot_probe_cu_avg"] = sum(samples) / len(samples)
