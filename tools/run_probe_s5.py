#!/usr/bin/env python3
"""Run the original S5 tax-cache refresh with bounded node-local read-only RPC."""
from __future__ import annotations

import argparse
import collections
import copy
import hashlib
import json
import math
import os
import re
import signal
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import rh_tax_probe_cache as tax_cache_mod
from tools import radar_full_scanner as rfs
from tools.node_readonly_rpc_client import (
    BudgetExceeded,
    NodeReadOnlyRpcClient,
    PauseMarkerError,
    ProbeInterrupted,
    TransportFailure,
)

WETH = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
V4_PM = "0x8366a39cc670b4001a1121b8f6a443a643e40951"
ALLOWED_KINDS = {"V4_POOLMANAGER", "V3_POOL", "V2_PAIR"}
TASK_DEADLINE_UTC = "2026-10-08T03:45:00+00:00"
BYTECODE_SHA256 = {
    "ExecSimArb.bin-runtime.hex": "e04e2e37c46d91ce73d53e223d26fba9a351e6774c9b8431aa1a2e1b7c8847b0",
    "UniversalOpportunityQuoter.bin-runtime.hex": "0ebbfc11907923db972c2f3b9cf7e90f9a867abfca0bc34ff56d16993de551f9",
}


def probe_fn_for_kind(kind: str) -> Tuple[Callable[..., Dict[str, Any]], int]:
    if kind == "V4_POOLMANAGER":
        return rfs._v4_probe_fn_adapter, rfs.TAXV34_PROBE_RULE_VERSION
    if kind == "V3_POOL":
        return rfs.probe_v3_token_transfer_to_pool, rfs.TAXV34_PROBE_RULE_VERSION
    if kind == "V2_PAIR":
        return rfs.probe_v2_token_transfer_to_pool, rfs.V2_TAX_PROBE_RULE_VERSION
    raise ValueError(f"unsupported recipient kind: {kind}")


def kind_recipient(pool: str, venue: Optional[str]) -> Tuple[str, str]:
    venue_norm = (venue or "").lower()
    if len(pool) > 42 or "v4" in venue_norm:
        return "V4_POOLMANAGER", V4_PM
    if "v3" in venue_norm:
        return "V3_POOL", pool.lower()
    return "V2_PAIR", pool.lower()


def normalize_key(raw: str) -> str:
    fields = [part.strip() for part in raw.split("|")]
    if len(fields) != 3:
        raise ValueError(f"invalid key (expected token|KIND|recipient): {raw!r}")
    token, kind, recipient = fields[0].lower(), fields[1].upper(), fields[2].lower()
    addr = re.compile(r"^0x[0-9a-f]{40}$")
    if not addr.fullmatch(token) or not addr.fullmatch(recipient) or kind not in ALLOWED_KINDS:
        raise ValueError(f"invalid normalized key: {raw!r}")
    return f"{token}|{kind}|{recipient}"


def read_extra_keys(paths: Sequence[Path], inline: Sequence[str]) -> List[str]:
    keys: Dict[str, None] = {}
    for path in paths:
        with path.open("r", encoding="utf-8") as source:
            for lineno, line in enumerate(source, 1):
                value = line.split("#", 1)[0].strip()
                if value:
                    try:
                        keys[normalize_key(value)] = None
                    except ValueError as exc:
                        raise ValueError(f"{path}:{lineno}: {exc}") from exc
    for value in inline:
        keys[normalize_key(value)] = None
    return list(keys)


def _parse_utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamps must include a timezone")
    return parsed.astimezone(timezone.utc)


def load_source_cache(path: Path, expected_old_keys: Optional[int] = None) -> Dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"base cache not found: {path}")
    # load_cache intentionally degrades corrupt input to empty. This runner must not
    # turn an unreadable old cache into a fresh, nearly-empty replacement.
    with path.open("r", encoding="utf-8") as source:
        raw = json.load(source)
    if not isinstance(raw, dict) or not isinstance(raw.get("slots"), dict) or not isinstance(raw.get("tax_results"), dict):
        raise ValueError("base cache must contain object-valued slots and tax_results")
    cache = tax_cache_mod.load_cache(path)
    if expected_old_keys is not None and len(cache["tax_results"]) != expected_old_keys:
        raise ValueError(f"base cache key count mismatch: got {len(cache['tax_results'])}, expected {expected_old_keys}")
    return cache


def _expiry_before(record: Dict[str, Any], cutoff: datetime, ttl: float) -> bool:
    try:
        expiry = _parse_utc(record["probed_at_utc"]).timestamp() + ttl
        return expiry < cutoff.timestamp()
    except (KeyError, TypeError, ValueError, OverflowError):
        # An unparseable timestamp is not trusted as fresh; refresh it.
        return True


def load_order_usage(order_paths: Sequence[Path]) -> collections.Counter[str]:
    usage: collections.Counter[str] = collections.Counter()
    for path in order_paths:
        with path.open("r", encoding="utf-8") as source:
            for lineno, line in enumerate(source, 1):
                if not line.strip():
                    continue
                order = json.loads(line)
                for pool_field, venue_field in (("pool_cheap", "venue_cheap"), ("pool_expensive", "venue_expensive")):
                    kind, recipient = kind_recipient(order[pool_field], order.get(venue_field))
                    for token in (order.get("pair_token0"), order.get("pair_token1")):
                        if token:
                            usage[normalize_key(f"{token}|{kind}|{recipient}")] += 1
    return usage


def build_candidates(
    cache: Dict[str, Any],
    usage: collections.Counter[str],
    extra_keys: Iterable[str],
    cutoff: datetime,
    ttl: float,
) -> List[Dict[str, Any]]:
    results = cache["tax_results"]
    candidates: Dict[str, Dict[str, Any]] = {}
    for raw_key, record in results.items():
        key = normalize_key(raw_key)
        if _expiry_before(record, cutoff, ttl):
            token, kind, recipient = key.split("|")
            candidates[key] = {"tok_base": token, "recipient_kind": kind, "recipient": recipient,
                               "order_count": usage.get(key, 0), "state": "REFRESH", "slot_known": token in cache["slots"], "key": key}
    for key in extra_keys:
        normalized = normalize_key(key)
        if normalized in results or normalized in candidates:
            continue
        token, kind, recipient = normalized.split("|")
        candidates[normalized] = {"tok_base": token, "recipient_kind": kind, "recipient": recipient,
                                 "order_count": usage.get(normalized, 0), "state": "MISSING_EXTRA",
                                 "slot_known": token in cache["slots"], "key": normalized}
    return sorted(candidates.values(), key=lambda row: (-row["order_count"], row["tok_base"] != WETH))


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_bytecode_dir(path: Path) -> Dict[str, str]:
    found: Dict[str, str] = {}
    for filename, expected in BYTECODE_SHA256.items():
        bytecode_path = path / filename
        if not bytecode_path.is_file():
            raise FileNotFoundError(f"required precompiled bytecode missing: {bytecode_path}")
        actual = _sha256_file(bytecode_path)
        if actual != expected:
            raise ValueError(f"bytecode provenance mismatch for {filename}: {actual}")
        found[filename] = actual
    return found


def _inside_root(path: Path, root: Path) -> Path:
    resolved_root = root.resolve()
    resolved = path.resolve()
    if resolved != resolved_root and resolved_root not in resolved.parents:
        raise ValueError(f"output path must remain inside output root: {path}")
    return resolved


def atomic_json_write(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            json.dump(value, output, indent=2, sort_keys=True, default=str)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temp_name, path)
        dir_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except Exception:
        # Keep crash remnants as evidence; never delete a partially-created temp file.
        raise


def _signature(base_sha: str, rows: Sequence[Dict[str, Any]], cutoff: datetime, input_hashes: Dict[str, str]) -> str:
    canonical = json.dumps({"base_sha256": base_sha, "rows": rows, "cutoff": cutoff.isoformat(), "inputs": input_hashes},
                           sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _checkpoint_payload(
    signature: str, cache: Dict[str, Any], results: List[Dict[str, Any]], completed: set[str],
    attempted: set[str], unprocessed: List[str], stats: Dict[str, Any],
    client: NodeReadOnlyRpcClient, status: str,
    stop_reason: Optional[str], out_path: Path,
) -> Dict[str, Any]:
    return {"schema": "s5-probe-checkpoint/1", "signature": signature, "status": status,
            "cache": cache, "results": results, "completed_keys": sorted(completed),
            "attempted_keys": sorted(attempted), "unprocessed_keys": unprocessed,
            "stop_reason": stop_reason,
            "stats": stats,
            "attempts_count": client.attempts_count, "req_counter": client.req_counter,
            "lane_cu_consumed_estimate": client.lane_cu_consumed,
            "pause_events": client.pause_events, "pause_duration_sec": client.pause_duration_sec,
            "output_cache_path": str(out_path)}


def run_candidates(
    rows: Sequence[Dict[str, Any]],
    cache: Dict[str, Any],
    client: NodeReadOnlyRpcClient,
    bytecode: str,
    signature: str,
    out_path: Path,
    checkpoint_path: Path,
    probelog_path: Path,
    initial_results: Optional[List[Dict[str, Any]]] = None,
    initial_completed: Optional[Iterable[str]] = None,
    initial_attempted: Optional[Iterable[str]] = None,
    initial_stats: Optional[Dict[str, Any]] = None,
    probe_runner: Optional[Callable[..., Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    results = list(initial_results or [])
    completed = set(initial_completed or ())
    attempted = set(initial_attempted or ()) | {item["key"] for item in results if item.get("rpc_attempts", 0) > 0}
    processed_now: set[str] = set()
    probe = probe_runner or rfs.probe_transfer_tax_cached
    stats = copy.deepcopy(initial_stats) if initial_stats is not None else {
        "tax_result_cache_hits": 0, "tax_result_cache_misses": 0, "slot_cache_hits": 0,
        "slot_cache_misses": 0, "slot_cache_invalidations": 0, "observed_slot_probe_cu_deltas": []}
    stop_reason: Optional[str] = None
    all_keys = [row["key"] for row in rows]
    for index, row in enumerate(rows):
        if row["key"] in completed:
            continue
        prior = copy.deepcopy(cache["tax_results"].get(row["key"]))
        cache["tax_results"].pop(row["key"], None)
        before = client.attempts_count
        outcome_record: Dict[str, Any]
        try:
            probe_fn, rule_version = probe_fn_for_kind(row["recipient_kind"])
            outcome = probe(probe_fn=probe_fn, recipient_kind=row["recipient_kind"], client=client,
                            exec_sim_bytecode=bytecode, token_addr=row["tok_base"], recipient_addr=row["recipient"],
                            local_slot_cache={}, local_result_cache={}, persistent_cache=cache, rule_version=rule_version,
                            probe_amount=rfs.V2_TAX_PROBE_AMOUNT_DEFAULT,
                            tax_result_ttl_seconds=tax_cache_mod.DEFAULT_TAX_RESULT_TTL_SECONDS,
                            cache_stats=stats, probed_at_block=None)
            if client.attempts_count > before or isinstance(outcome, dict):
                attempted.add(row["key"])
                processed_now.add(row["key"])
            valid = isinstance(outcome, dict) and outcome.get("status") == "OK"
            if not valid:
                if prior is not None:
                    cache["tax_results"][row["key"]] = prior
                outcome_record = {**row, "outcome": outcome, "result_state": "FAILED_STALE_PRESERVED" if prior else "FAILED_NEW_NOT_CACHED",
                                  "rpc_attempts": client.attempts_count - before}
            else:
                completed.add(row["key"])
                outcome_record = {**row, "outcome": outcome, "result_state": "OK", "rpc_attempts": client.attempts_count - before}
            results.append(outcome_record)
            if client.transport_failures:
                stop_reason = "RPC_TRANSPORT_FAILURE"
        except BudgetExceeded as exc:
            if prior is not None:
                cache["tax_results"][row["key"]] = prior
            outcome_record = {**row, "outcome": "BUDGET_EXCEEDED", "detail": str(exc), "result_state": "OLD_KEY_PRESERVED" if prior else "NEW_KEY_UNPROBED",
                              "rpc_attempts": client.attempts_count - before}
            results.append(outcome_record)
            if client.attempts_count > before:
                attempted.add(row["key"])
                processed_now.add(row["key"])
            stop_reason = "HARD_CAP"
        except (ProbeInterrupted, PauseMarkerError, TransportFailure) as exc:
            if prior is not None:
                cache["tax_results"][row["key"]] = prior
            outcome_record = {**row, "outcome": type(exc).__name__, "detail": str(exc),
                              "result_state": "OLD_KEY_PRESERVED" if prior else "NEW_KEY_UNPROBED",
                              "rpc_attempts": client.attempts_count - before}
            results.append(outcome_record)
            if client.attempts_count > before:
                attempted.add(row["key"])
                processed_now.add(row["key"])
            if isinstance(exc, ProbeInterrupted):
                stop_reason = str(exc)
            elif isinstance(exc, PauseMarkerError):
                stop_reason = "PAUSE_MARKER_UNREADABLE"
            else:
                stop_reason = "RPC_TRANSPORT_FAILURE"
        except Exception as exc:
            if prior is not None:
                cache["tax_results"][row["key"]] = prior
            outcome_record = {**row, "outcome": "EXCEPTION", "detail": f"{type(exc).__name__}: {exc}",
                              "result_state": "OLD_KEY_PRESERVED" if prior else "NEW_KEY_NOT_CACHED",
                              "rpc_attempts": client.attempts_count - before}
            results.append(outcome_record)
            if client.attempts_count > before:
                attempted.add(row["key"])
                processed_now.add(row["key"])
            stop_reason = "PROBE_EXCEPTION"

        unprocessed = [key for key in all_keys if key not in completed and key not in processed_now]
        status = "PARTIAL" if unprocessed or stop_reason else "COMPLETE"
        checkpoint = _checkpoint_payload(signature, cache, results, completed, attempted, unprocessed,
                                         stats, client, status, stop_reason, out_path)
        atomic_json_write(checkpoint_path, checkpoint)
        if stop_reason:
            break

    unprocessed = [key for key in all_keys if key not in completed and key not in processed_now]
    if not rows:
        atomic_json_write(checkpoint_path, _checkpoint_payload(signature, cache, results, completed, attempted,
                                                               unprocessed, stats, client, "COMPLETE", None, out_path))
    latest: Dict[str, Dict[str, Any]] = {}
    for item in results:
        latest[item["key"]] = item
    failure_outcomes = {"BUDGET_EXCEEDED", "ProbeInterrupted", "PauseMarkerError", "TransportFailure", "EXCEPTION"}
    failures = [item for item in latest.values()
                if item.get("result_state", "").startswith("FAILED")
                or (isinstance(item.get("outcome"), str) and item["outcome"] in failure_outcomes)]
    final_status = "PARTIAL" if unprocessed or stop_reason else ("COMPLETE_WITH_FAILURES" if failures else "COMPLETE")
    summary = {"schema": "s5-probe-log/1", "signature": signature, "status": final_status,
               "cap": client.cap, "total_rpc_attempts": client.attempts_count, "req_counter": client.req_counter,
               "estimated_cu_consumed": client.lane_cu_consumed, "cu_cost_is_estimate": True,
               "transport_failures": client.transport_failures,
               "pause_events": client.pause_events, "pause_duration_sec": client.pause_duration_sec,
               "results": results, "attempted_keys": sorted(attempted),
               "failed_keys": [item["key"] for item in failures], "unprocessed_keys": unprocessed,
               "stop_reason": stop_reason, "stats": {k: v for k, v in stats.items() if k != "observed_slot_probe_cu_deltas"},
               "observed_slot_probe_cu_deltas_estimate": stats["observed_slot_probe_cu_deltas"]}
    atomic_json_write(out_path, cache)
    atomic_json_write(probelog_path, summary)
    # Refresh final checkpoint with exact final status and written paths.
    atomic_json_write(checkpoint_path, _checkpoint_payload(signature, cache, results, completed, attempted,
                                                           unprocessed, stats, client, final_status, stop_reason, out_path))
    return summary


def _validate_output_root(root: Path, out_path: Path, resume: bool) -> Tuple[Path, Path, Path]:
    root.mkdir(parents=True, exist_ok=True)
    out = _inside_root(out_path, root)
    checkpoint = out.with_suffix(".checkpoint.json")
    probelog = out.with_suffix(".probelog.json")
    if resume:
        if not checkpoint.is_file():
            raise FileNotFoundError(f"resume checkpoint not found: {checkpoint}")
    elif any(path.exists() for path in (out, checkpoint, probelog)):
        raise FileExistsError("output, checkpoint, or probelog already exists; choose a fresh staging basename")
    return out, checkpoint, probelog


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-cache", required=True, type=Path)
    parser.add_argument("--orders", nargs="+", required=True, type=Path, help="order files used only to retain original usage ranking")
    parser.add_argument("--force-expiring-before-utc", required=True)
    parser.add_argument("--extra-keys", nargs="*", default=[])
    parser.add_argument("--extra-keys-file", action="append", default=[], type=Path)
    parser.add_argument("--expect-base-keys", type=int)
    parser.add_argument("--cap", required=True, type=int)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--output-root", type=Path, default=Path("/data/taxcache_staging/20261008a"))
    parser.add_argument("--resume-from", type=Path)
    parser.add_argument("--rpc-url", default=None, help="local loopback HTTP only; defaults to RH_NODE_RPC_URL or 127.0.0.1:8547")
    parser.add_argument("--rate-limit", type=float, default=10.0)
    parser.add_argument("--timeout", type=float, default=15.0)
    parser.add_argument("--pause-marker", type=Path, default=None)
    parser.add_argument("--deadline-utc", default=TASK_DEADLINE_UTC)
    parser.add_argument("--bytecode-dir", type=Path, default=ROOT / "bytecode")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if args.cap <= 0:
        parser.error("--cap must be a positive integer")
    if not math.isfinite(args.rate_limit) or args.rate_limit <= 0:
        parser.error("--rate-limit must be a positive finite number")
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout must be a positive finite number")
    deadline_utc = _parse_utc(args.deadline_utc)
    max_deadline = _parse_utc(TASK_DEADLINE_UTC)
    if deadline_utc > max_deadline:
        parser.error(f"deadline cannot exceed task deadline {TASK_DEADLINE_UTC}")
    if args.cap < 1:
        parser.error("--cap must be >=1")

    cache = load_source_cache(args.base_cache, args.expect_base_keys)
    ttl = tax_cache_mod.DEFAULT_TAX_RESULT_TTL_SECONDS
    cutoff = _parse_utc(args.force_expiring_before_utc)
    extra_keys = read_extra_keys(args.extra_keys_file, args.extra_keys)
    usage = load_order_usage(args.orders)
    rows = build_candidates(cache, usage, extra_keys, cutoff, ttl)
    estimate_first_pass_calls = sum(1 if row["slot_known"] else 26 for row in rows)
    print(f"[plan] old_cache_keys={len(cache['tax_results'])} extra_keys={len(extra_keys)} candidates={len(rows)} "
          f"refresh={sum(row['state']=='REFRESH' for row in rows)} missing_extra={sum(row['state']=='MISSING_EXTRA' for row in rows)} "
          f"first_pass_call_estimate={estimate_first_pass_calls} hard_cap_attempts={args.cap} (cap is enforced on actual attempts)")
    print(f"[plan] all candidates retained; no usage-based or estimate-based dropping")
    if args.dry_run:
        print("[dry-run] zero RPC; no output files written")
        return 0

    bytecode_hashes = validate_bytecode_dir(args.bytecode_dir)
    os.environ["RH_BYTECODE_DIR"] = str(args.bytecode_dir.resolve())
    out_path, checkpoint_path, probelog_path = _validate_output_root(args.output_root, args.out, bool(args.resume_from))
    input_paths = [args.base_cache, *args.orders, *args.extra_keys_file]
    input_hashes = {str(path.resolve()): _sha256_file(path) for path in input_paths}
    signature = _signature(_sha256_file(args.base_cache), rows, cutoff, input_hashes)
    initial_results: List[Dict[str, Any]] = []
    completed: set[str] = set()
    attempted: set[str] = set()
    initial_stats: Optional[Dict[str, Any]] = None
    initial_attempts = initial_req = initial_cu = 0
    initial_pause_events = 0
    initial_pause_duration = 0.0
    if args.resume_from:
        checkpoint_source = args.resume_from.resolve()
        if checkpoint_source != checkpoint_path.resolve():
            parser.error("--resume-from must be the checkpoint derived from this --out path")
        checkpoint_data = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        if checkpoint_data.get("signature") != signature:
            parser.error("resume checkpoint input signature does not match current files/plan")
        cache = checkpoint_data["cache"]
        initial_results = checkpoint_data.get("results", [])
        completed = set(checkpoint_data.get("completed_keys", []))
        attempted = set(checkpoint_data.get("attempted_keys", []))
        initial_stats = checkpoint_data.get("stats")
        initial_attempts = int(checkpoint_data.get("attempts_count", 0))
        initial_req = int(checkpoint_data.get("req_counter", initial_attempts))
        initial_cu = int(checkpoint_data.get("lane_cu_consumed_estimate", 0))
        initial_pause_events = int(checkpoint_data.get("pause_events", 0))
        initial_pause_duration = float(checkpoint_data.get("pause_duration_sec", 0.0))
        if args.cap < initial_attempts:
            parser.error(f"--cap {args.cap} is below resumed cumulative attempts {initial_attempts}")
        print(f"[resume] completed={len(completed)} attempts={initial_attempts} pending={len(rows)-len(completed)}")

    cancel_event = threading.Event()
    old_handlers: Dict[int, Any] = {}
    def request_cancel(signum: int, _frame: Any) -> None:
        print(f"[signal] cancellation requested signal={signum}; checkpointing after current bounded request")
        cancel_event.set()
    for sig in (signal.SIGINT, signal.SIGTERM):
        old_handlers[sig] = signal.signal(sig, request_cancel)
    deadline_monotonic = time.monotonic() + max(0.0, (deadline_utc - datetime.now(timezone.utc)).total_seconds())
    rpc_url = args.rpc_url or os.environ.get("RH_NODE_RPC_URL")
    try:
        client = NodeReadOnlyRpcClient(rpc_url=rpc_url, rate_limit=args.rate_limit, pause_marker_path=args.pause_marker,
                                       cap=args.cap, timeout=args.timeout, cancel_event=cancel_event,
                                       deadline_monotonic=deadline_monotonic)
        client.attempts_count = initial_attempts
        client.req_counter = initial_req
        client.lane_cu_consumed = initial_cu
        client.pause_events = initial_pause_events
        client.pause_duration_sec = initial_pause_duration
        bytecode = rfs.get_cached_exec_sim_runtime_bytecode()
        if not bytecode.startswith("0x") or len(bytecode) < 4:
            raise ValueError("precompiled ExecSim bytecode is invalid")
        print(f"[runtime] endpoint=loopback rate={args.rate_limit:g}/s timeout={args.timeout:g}s attempts_used={initial_attempts} "
              f"bytecode_sha256={json.dumps(bytecode_hashes, sort_keys=True)}")
        summary = run_candidates(rows, cache, client, bytecode, signature, out_path, checkpoint_path, probelog_path,
                                 initial_results, completed, attempted, initial_stats)
    finally:
        for sig, handler in old_handlers.items():
            signal.signal(sig, handler)
    print(f"[summary] status={summary['status']} attempts={summary['total_rpc_attempts']} cap={args.cap} "
          f"failures={len(summary['failed_keys'])} unprocessed={len(summary['unprocessed_keys'])} "
          f"pause_events={summary['pause_events']} pause_sec={summary['pause_duration_sec']:.3f} cu_estimate={summary['estimated_cu_consumed']}")
    print(f"[write] cache={out_path} probelog={probelog_path} checkpoint={checkpoint_path}")
    return 0 if summary["status"] == "COMPLETE" else 2


if __name__ == "__main__":
    raise SystemExit(main())
