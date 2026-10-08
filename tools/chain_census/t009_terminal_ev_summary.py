#!/usr/bin/env python3
"""Fail-closed, stdlib-only terminal summary for the captured T009 run."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import stat
import sys
from typing import Any, Callable

RUN_ID = "T009_backpressure_20261008T211100Z"
RUN_DIR = Path("/data/census_work/T009_backpressure_20261008T211100Z/run")
SOURCE_DIR = Path("/data/census_work/T009_backpressure_20261008T211100Z/src_ownerbudget_luna1/package")
COLLECTOR_SHA = "1e7140eff51f6becae64e1ef3be2eac9dc086c51463ce8b5c9c535b519b8b405"
OWNER_SHA = "f0593c49522f78a864b46aebe93179cfc3a4f0704d2832d96cb6885436c87ceb"
UPSTREAM_ACCEPTANCE_SHA = "dcb00f2d68b22b61605287af41fa6c13ed005080967fd3f628f5bf444f4bd252"
BOOT_ID = "6a8027b6-1dec-4122-8979-d04166a10979"
# Captured identity tuples are PID + Linux /proc start_ticks. PIDs alone are never used.
CAPTURED = {685625: 29896097, 685627: 29896100, 685642: 29896114,
            685643: 29896114, 685660: 29896134, 685663: 29896161}
INPUTS = ("runtime_evidence.jsonl", "api_poll_evidence.jsonl", "evaluations.jsonl", "sampling_gaps.jsonl")
MAX_BYTES = 32768
TARGET_SPAN = 10800

class Reject(RuntimeError):
    pass


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def terminal_acceptance_path(run_dir: Path) -> Path:
    return run_dir / f"TERMINAL_EV_SOURCE_ACCEPTANCE_{sha256(Path(__file__))[:12]}.json"


def upstream_reference_path(run_dir: Path) -> Path:
    return run_dir / f"TERMINAL_EV_UPSTREAM_SOURCE_ACCEPTANCE_{sha256(Path(__file__))[:12]}.json"


def no_symlink_path(path: Path) -> None:
    """Reject symlinks in every existing path component, including ancestors."""
    absolute = Path(os.path.abspath(path))
    cur = Path(absolute.anchor)
    for part in absolute.parts[1:]:
        cur = cur / part
        try:
            mode = cur.lstat().st_mode
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(mode):
            raise Reject(f"SYMLINK_PATH_COMPONENT:{cur}")


def read_json(path: Path) -> dict[str, Any]:
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise Reject(f"INVALID_JSON:{path.name}:{type(exc).__name__}") from exc
    if not isinstance(obj, dict):
        raise Reject(f"JSON_NOT_OBJECT:{path.name}")
    return obj


def proc_identity(pid: int) -> tuple[str, int | None, str | None]:
    """Return (state, start_ticks, boot_id); no signal or process control."""
    proc = Path(f"/proc/{pid}/stat")
    try:
        raw = proc.read_text(encoding="ascii")
    except FileNotFoundError:
        return "absent", None, None
    except OSError as exc:
        return "unknown", None, f"PROC_READ:{type(exc).__name__}"
    try:
        # comm may contain spaces and ')' so fields start after the last ')'.
        tail = raw[raw.rfind(")") + 2:].split()
        start_ticks = int(tail[19])  # field 22; tail[0] is field 3
        boot = Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip()
        return "present", start_ticks, boot
    except Exception as exc:
        return "unknown", None, f"PROC_IDENTITY:{type(exc).__name__}"


def runtime_guard() -> dict[str, Any]:
    p4 = Path("/data/census_work/P4_WINDOW")
    no_symlink_path(p4)
    if p4.exists():
        raise Reject("P4_WINDOW_PRESENT")
    usage = shutil.disk_usage("/")
    used_pct = (usage.used / usage.total * 100.0) if usage.total else 100.0
    if used_pct > 85.0:
        raise Reject(f"ROOT_USAGE_OVER_85_PERCENT:{used_pct:.2f}")
    return {"p4_window": "ABSENT", "root_used_percent": round(used_pct, 2)}


def verify_processes(probe: Callable[[int], tuple[str, int | None, str | None]] = proc_identity) -> dict[str, Any]:
    active: list[int] = []
    unknown: list[int] = []
    reused: list[int] = []
    for pid, captured_ticks in CAPTURED.items():
        state, ticks, boot = probe(pid)
        if state == "unknown":
            unknown.append(pid)
        elif state == "present":
            if boot != BOOT_ID or ticks is None:
                unknown.append(pid)
            elif ticks == captured_ticks:
                active.append(pid)
            else:
                reused.append(pid)  # the captured process exited; never signal this PID
        elif state != "absent":
            unknown.append(pid)
    if active or unknown:
        raise Reject(f"PROCESS_IDENTITY_NOT_TERMINAL:active={active}:unknown={unknown}:reused={reused}")
    return {"status": "CAPTURED_IDENTITIES_EXITED", "active": [], "unknown": [], "reused_pid_numbers": reused}


def verify_parent_acceptance(path: Path, source_root: Path, run_dir: Path,
                             expected_file_sha256: str) -> tuple[dict[str, Any], dict[str, Any]]:
    no_symlink_path(path); no_symlink_path(source_root); no_symlink_path(run_dir)
    if not re_full_sha256(expected_file_sha256):
        raise Reject("PARENT_ACCEPTANCE_SHA256_INVALID")
    if not path.is_file():
        raise Reject("PARENT_ACCEPTANCE_FILE_MISSING")
    if sha256(path) != expected_file_sha256:
        raise Reject("PARENT_ACCEPTANCE_WHOLEFILE_SHA256_MISMATCH")
    acceptance = read_json(path)
    if acceptance.get("accepted") is not True or acceptance.get("accepted_source_only") is not True:
        raise Reject("PARENT_SOURCE_ACCEPTANCE_REQUIRED")
    if acceptance.get("run_id") != RUN_ID or acceptance.get("run_dir") != str(RUN_DIR):
        raise Reject("ACCEPTANCE_RUN_BINDING_MISMATCH")
    if acceptance.get("source_root") != str(SOURCE_DIR) or str(source_root) != str(SOURCE_DIR):
        raise Reject("ACCEPTANCE_SOURCE_ROOT_MISMATCH")
    if str(run_dir) != str(RUN_DIR):
        raise Reject("RUN_PATH_MISMATCH")
    upstream_binding = acceptance.get("upstream_source_acceptance")
    upstream_path = upstream_reference_path(run_dir)
    if (not isinstance(upstream_binding, dict)
            or upstream_binding.get("referenced_path") != str(upstream_path)
            or upstream_binding.get("sha256") != UPSTREAM_ACCEPTANCE_SHA):
        raise Reject("UPSTREAM_ACCEPTANCE_REFERENCE_BINDING_MISMATCH")
    no_symlink_path(upstream_path)
    if not upstream_path.is_file() or sha256(upstream_path) != UPSTREAM_ACCEPTANCE_SHA:
        raise Reject("UPSTREAM_SOURCE_ACCEPTANCE_FILE_SHA256_MISMATCH")
    upstream = read_json(upstream_path)
    if (upstream.get("accepted") is not True or upstream.get("accepted_source_only") is not True
            or upstream.get("source_manifest_sha256") != acceptance.get("source_manifest_sha256")
            or upstream.get("collector_sha256") != COLLECTOR_SHA
            or upstream.get("owner_sha256") != OWNER_SHA):
        raise Reject("UPSTREAM_SOURCE_ACCEPTANCE_CONTENT_MISMATCH")
    manifest_path = source_root / "source_manifest.json"
    no_symlink_path(manifest_path)
    manifest = read_json(manifest_path)
    actual_manifest_sha = sha256(manifest_path)
    if acceptance.get("source_manifest_sha256") != actual_manifest_sha:
        raise Reject("ACCEPTED_WHOLEMANIFEST_SHA_MISMATCH")
    files = manifest.get("files")
    if not isinstance(files, dict) or not files:
        raise Reject("SOURCE_MANIFEST_FILES_MISSING")
    if manifest.get("bundle_file_count") != len(files):
        raise Reject("SOURCE_MANIFEST_FILE_COUNT_MISMATCH")
    for rel, expected in files.items():
        if not isinstance(rel, str) or Path(rel).is_absolute() or ".." in Path(rel).parts:
            raise Reject("SOURCE_MANIFEST_PATH_INVALID")
        fpath = source_root / rel
        no_symlink_path(fpath)
        if not fpath.is_file() or sha256(fpath) != expected:
            raise Reject(f"SOURCE_FILE_HASH_MISMATCH:{rel}")
    if manifest.get("collector_sha256") != COLLECTOR_SHA or manifest.get("owner_sha256") != OWNER_SHA:
        raise Reject("SOURCE_EXPECTED_HASH_BINDING_MISMATCH")
    if manifest.get("files", {}).get("tools/chain_census/t009_shadowfiller.py") != COLLECTOR_SHA:
        raise Reject("COLLECTOR_MANIFEST_BINDING_MISMATCH")
    if manifest.get("files", {}).get("tools/chain_census/t009_nodeactivate_owner.py") != OWNER_SHA:
        raise Reject("OWNER_MANIFEST_BINDING_MISMATCH")
    if acceptance.get("collector_sha256") != COLLECTOR_SHA or acceptance.get("owner_sha256") != OWNER_SHA:
        raise Reject("ACCEPTANCE_SOURCE_HASH_BINDING_MISMATCH")
    if acceptance.get("terminal_helper_sha256") != sha256(Path(__file__)):
        raise Reject("ACCEPTANCE_HELPER_HASH_MISMATCH")
    if acceptance.get("captured_processes") != [{"pid": p, "start_ticks": t, "boot_id": BOOT_ID} for p, t in CAPTURED.items()]:
        raise Reject("ACCEPTANCE_PROCESS_IDENTITY_SET_MISMATCH")
    return acceptance, manifest


def re_full_sha256(value: str) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def inventory_inputs(collector: Path) -> list[Path]:
    no_symlink_path(collector)
    if not collector.is_dir():
        raise Reject("COLLECTOR_DIRECTORY_MISSING")
    result = []
    for name in INPUTS:
        path = collector / name
        no_symlink_path(path)
        if not path.exists() or not path.is_file():
            raise Reject(f"REQUIRED_INPUT_MISSING:{name}")
        result.append(path)
    # Other regular output files (including an existing summary) are ignored.
    # Symlinks anywhere in collector are rejected, but unrelated regular files are harmless.
    for entry in collector.iterdir():
        if entry.is_symlink():
            raise Reject(f"COLLECTOR_SYMLINK:{entry.name}")
    return result


def snapshot(paths: list[Path]) -> dict[str, tuple[int, int, int, str]]:
    out = {}
    for path in paths:
        st = path.stat()
        out[str(path)] = (st.st_ino, st.st_size, st.st_mtime_ns, sha256(path))
    return out


def assert_stable(paths: list[Path], before: dict[str, tuple[int, int, int, str]]) -> None:
    after = snapshot(paths)
    if before != after:
        raise Reject("INPUT_INODE_SIZE_MTIME_OR_SHA_CHANGED")


def records(path: Path):
    with path.open("r", encoding="utf-8") as f:
        for line_no, line in enumerate(f, 1):
            if not line.strip():
                raise Reject(f"EMPTY_JSONL_RECORD:{path.name}:{line_no}")
            try:
                value = json.loads(line)
            except Exception as exc:
                raise Reject(f"CORRUPT_JSONL:{path.name}:{line_no}:{type(exc).__name__}") from exc
            if not isinstance(value, dict):
                raise Reject(f"JSONL_RECORD_NOT_OBJECT:{path.name}:{line_no}")
            yield value


def as_int(v: Any) -> int | None:
    if isinstance(v, bool): return None
    if isinstance(v, int): return v
    if isinstance(v, str) and v.isdigit(): return int(v)
    return None


def finite_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    result = float(value)
    return result if math.isfinite(result) else None


def valid_hash(value: Any) -> bool:
    if not isinstance(value, str) or len(value) != 66 or not value.startswith("0x"):
        return False
    try:
        int(value[2:], 16)
        return True
    except ValueError:
        return False


def summarize_inputs(collector: Path) -> dict[str, Any]:
    footer: list[dict[str, Any]] = []
    head_count = 0; head_first = None; head_last = None; head_hash_first = None; head_hash_last = None
    head_epochs: list[float] = []; head_heights: list[int] = []
    heads_by_height: dict[int, set[str]] = {}
    footer_without_head = 0
    evidence = collector / "runtime_evidence.jsonl"
    gaps: list[dict[str, Any]] = []
    verified_order_hashes: set[str] = set(); firstseen_by_order: dict[str, float] = {}
    for rec in records(evidence):
        if rec.get("type") == "head":
            number = as_int(rec.get("number")); block_hash = rec.get("hash")
            received = finite_number(rec.get("received_epoch"))
            if number is None or not valid_hash(block_hash) or received is None:
                raise Reject("HEAD_HEIGHT_HASH_OR_EPOCH_INVALID")
            head_count += 1
            if head_first is None:
                head_first = number; head_hash_first = block_hash.lower()
            head_last = number; head_hash_last = block_hash.lower()
            head_heights.append(number); head_epochs.append(received)
            heads_by_height.setdefault(number, set()).add(block_hash.lower())
        elif rec.get("type") == "block_footer":
            number = as_int(rec.get("block_number")); block_hash = rec.get("block_hash")
            epoch = finite_number(rec.get("epoch"))
            if number is None or not valid_hash(block_hash) or epoch is None:
                raise Reject("FOOTER_HEIGHT_HASH_OR_EPOCH_INVALID")
            hashes = heads_by_height.get(number, set())
            if not hashes:
                if rec.get("complete") is True and rec.get("status") == "COMPLETE":
                    raise Reject(f"COMPLETE_FOOTER_WITHOUT_HEAD:{number}")
                footer_without_head += 1
            elif block_hash.lower() not in hashes:
                raise Reject(f"FOOTER_HEADER_HASH_MISMATCH:{number}")
            footer.append(rec)
        elif rec.get("type") == "order_verified" and isinstance(rec.get("order_hash"), str):
            order_hash = rec["order_hash"].lower()
            verified_order_hashes.add(order_hash)
            firstseen = rec.get("api_response_epoch")
            if isinstance(firstseen, (int, float)) and not isinstance(firstseen, bool):
                firstseen_by_order[order_hash] = min(firstseen_by_order.get(order_hash, float(firstseen)), float(firstseen))
    for rec in records(collector / "sampling_gaps.jsonl"):
        gaps.append(rec)
    heights: list[int] = []
    epochs: list[float] = []
    duplicate = 0; gap_count = 0; nonmonotonic = 0; incomplete = 0; epoch_regression = 0
    previous = None
    previous_epoch = None
    for item in footer:
        h = as_int(item.get("block_number")); ep = finite_number(item.get("epoch"))
        if item.get("complete") is not True or item.get("status") != "COMPLETE": incomplete += 1
        if h is None or ep is None: raise Reject("FOOTER_REQUIRED_FIELD_MISSING_OR_INVALID")
        heights.append(h); epochs.append(float(ep))
        if previous_epoch is not None and float(ep) < previous_epoch:
            epoch_regression += 1
        if previous is not None:
            if h == previous: duplicate += 1
            elif h == previous + 1: pass
            elif h > previous + 1: gap_count += 1
            else: nonmonotonic += 1
        previous = h
        previous_epoch = float(ep)
    span = epochs[-1] - epochs[0] if len(epochs) >= 2 else None
    head_epoch_regression = sum(1 for a, b in zip(head_epochs, head_epochs[1:]) if b < a)
    head_height_nonmonotonic = sum(1 for a, b in zip(head_heights, head_heights[1:]) if b <= a)
    continuous = bool(footer) and not (duplicate or gap_count or nonmonotonic or incomplete or epoch_regression
                                       or head_epoch_regression or head_height_nonmonotonic or footer_without_head or gaps)
    parent_hash = "UNKNOWN_NO_PARENT_HASH_FIELD"  # collector does not emit parentHash in footer schema
    footer_summary = {
        "count": len(footer), "complete_count": len(footer) - incomplete,
        "incomplete_count": incomplete, "first_height": heights[0] if heights else None,
        "last_height": heights[-1] if heights else None, "first_epoch": epochs[0] if epochs else None,
        "last_epoch": epochs[-1] if epochs else None, "span_seconds": span,
        "duplicate_count": duplicate, "height_gap_count": gap_count,
        "nonmonotonic_height_count": nonmonotonic, "reorg_status": "UNKNOWN_NO_PARENT_HASH_CHAIN",
        "footer_epoch_regression_count": epoch_regression,
        "head_footer_hash_pairs_verified": len(footer) - footer_without_head,
        "incomplete_footers_without_head_record": footer_without_head,
        "parent_hash_status": parent_hash, "continuous": continuous,
        "three_hour_achieved": bool(continuous and span is not None and span >= TARGET_SPAN),
        "sampling_gap_records": len(gaps),
    }
    # API records include metadata but the collector does not persist response.orders.
    api_count = 0; api_errors = 0; api_times: list[float] = []
    for rec in records(collector / "api_poll_evidence.jsonl"):
        if rec.get("type") == "api_response":
            api_count += 1
            t = rec.get("received_epoch")
            if isinstance(t, (int, float)) and not isinstance(t, bool): api_times.append(float(t))
        elif rec.get("type") == "api_poll_error": api_errors += 1
    # Stream evaluations into modest distinct-order aggregates; no raw payload retained.
    eval_count = 0; unique: set[str] = set(); quote_ok = 0; quote_zero = 0
    route = Counter(); route_quote_ok = Counter(); missing = Counter(); gross_pos = 0
    gross_positive_orders: set[str] = set(); reported_gross_flag_positive_records = 0
    reported_gross_flag_positive_orders: set[str] = set()
    gas_statuses = Counter()
    grouped: dict[str, dict[str, Any]] = {}
    gross_scalar_matches_flag = 0; gross_scalar_mismatches_flag = 0
    receipt_clock_earlier_completion_orders: set[str] = set()
    detected_fill_orders: set[str] = set()
    for rec in records(collector / "evaluations.jsonl"):
        eval_count += 1
        oh = rec.get("order_hash")
        order = str(oh).lower() if isinstance(oh, str) and oh else ""
        if order: unique.add(order)
        q = as_int(rec.get("best_quote_out_raw"))
        if q is not None and q > 0:
            quote_ok += 1
            route_quote_ok[str(rec.get("route_used") or "UNKNOWN_ROUTE")] += 1
        else:
            if q == 0: quote_zero += 1
            missing[str(rec.get("missing_quote_reason") or rec.get("typed_failure_reason") or ("QUOTE_SENTINEL_ZERO" if q == 0 else "QUOTE_MISSING"))] += 1
        rt = rec.get("route_used")
        route[str(rt) if rt else "UNKNOWN_ROUTE"] += 1
        required = as_int(rec.get("required_output_raw"))
        scalar_gross = (q - required) if q is not None and required is not None else None
        if scalar_gross is not None and isinstance(rec.get("is_gross_positive"), bool):
            if rec["is_gross_positive"] is (scalar_gross > 0): gross_scalar_matches_flag += 1
            else: gross_scalar_mismatches_flag += 1
        if scalar_gross is not None and scalar_gross > 0:
            gross_pos += 1
            if order: gross_positive_orders.add(order)
        if rec.get("is_gross_positive") is True:
            reported_gross_flag_positive_records += 1
            if order: reported_gross_flag_positive_orders.add(order)
        b = as_int(rec.get("block_number"))
        done = rec.get("quote_completed_timestamp")
        done = float(done) if isinstance(done, (int, float)) and not isinstance(done, bool) and done > 0 else None
        gas_statuses[str(rec.get("gas_status") or "GAS_STATUS_MISSING")] += 1
        if order:
            state = grouped.setdefault(order, {"has_completion": False, "fill_detected": False,
                                                "fill_receipt_clock_present": False,
                                                "net_raw_positive_unverified": False})
            if b is not None and done is not None:
                state["has_completion"] = True
            net_raw = as_int(rec.get("net_profit_raw"))
            if net_raw is not None and net_raw > 0:
                state["net_raw_positive_unverified"] = True
            if rec.get("on_chain_fill_detected") is True:
                state["fill_detected"] = True
                detected_fill_orders.add(order)
                ft = rec.get("fill_timestamp")
                if isinstance(ft, (int, float)) and not isinstance(ft, bool) and ft > 0:
                    state["fill_receipt_clock_present"] = True
                    if done is not None and done < float(ft):
                        receipt_clock_earlier_completion_orders.add(order)
    # Evaluation.block_number is never promoted to an actual Fill block: raw Fill logs are not persisted.
    firstseen_missing = sum(1 for order in grouped if order not in firstseen_by_order)
    fill_detected_orders = sum(1 for state in grouped.values() if state["fill_detected"])
    no_fill_detected_orders = len(grouped) - fill_detected_orders
    fill_receipt_clock_orders = sum(1 for state in grouped.values() if state["fill_receipt_clock_present"])
    net_gross_seen: set[str] = set()
    for order, state in grouped.items():
        if state["net_raw_positive_unverified"]: net_gross_seen.add(order)
    valid_start = None  # valid_window_start_epoch is internal memory only; absent from owner/raw files
    api_span = max(api_times) - min(api_times) if len(api_times) > 1 else None
    return {
        "footer": footer_summary,
        "header": {"head_records": head_count, "first_height": head_first, "last_height": head_last,
                   "first_hash": head_hash_first, "last_hash": head_hash_last, "valid_start_epoch": valid_start,
                   "epoch_regression_count": head_epoch_regression,
                   "height_nonmonotonic_count": head_height_nonmonotonic,
                   "valid_start_status": "UNKNOWN_NOT_EMITTED_IN_RAW_OR_OWNER_STATE"},
        "api": {"poll_responses": api_count, "poll_errors": api_errors,
                "unique_api_orders": None, "open_eligibility_denominator": None,
                "unique_orders_per_hour": None, "denominator_status": "UNKNOWN_API_ORDERS_NOT_PERSISTED",
                "response_span_seconds": api_span, "verified_order_hashes": len(verified_order_hashes)},
        "evaluations": {"record_count": eval_count, "unique_evaluated_orders": len(unique),
                        "quote_success_count": quote_ok, "quote_success_rate": quote_ok / eval_count if eval_count else None,
                        "quote_zero_sentinel_count": quote_zero, "missing_quote_reasons": dict(missing),
                        "route_counts": dict(route), "route_quote_success_counts": dict(route_quote_ok)},
        "fills_by_unique_order": {
            "actual_fill_block": None,
            "actual_fill_block_known_orders": 0,
            "actual_fill_block_status": "UNKNOWN_NO_INDEPENDENT_RAW_FILL_BLOCK",
            "fill_detected_without_independent_block_orders": fill_detected_orders,
            "quote_block_relation_to_fill_block": {
                "same_current_evaluation_block_orders": len(detected_fill_orders),
                "status": "SAME_CURRENT_HASH_BLOCK_BY_COLLECTOR_CALL_PATH; NOT_INDEPENDENT_RAW_FILL_BLOCK"},
            "completed_before_observed_fill_receipt_orders": len(receipt_clock_earlier_completion_orders),
            "completed_before_observed_fill_receipt_status": "OBSERVATION_CLOCK_ONLY_NOT_TRANSACTION_ORDER",
            "no_fill_detected_orders": no_fill_detected_orders,
            "firstseen_clock_missing_orders": firstseen_missing,
            "fill_receipt_clock_present_orders": fill_receipt_clock_orders,
            "earlier_than_fill": None, "same_block_unknown_timing": None,
            "later_than_fill": None,
            "timing_classification_status": "UNKNOWN_REQUIRES_INDEPENDENT_FILL_BLOCK_RAW",
        },
        "gross": {"positive_records": gross_pos, "positive_unique_orders": len(gross_positive_orders),
                  "status": "RECOMPUTED_QUOTE_MINUS_REQUIRED_OUTPUT_RAW",
                  "reported_positive_flag_records": reported_gross_flag_positive_records,
                  "reported_positive_flag_unique_orders": len(reported_gross_flag_positive_orders)},
        "gross_scalar_diagnostic": {"formula": "best_quote_out_raw - required_output_raw",
            "matches_reported_flag_records": gross_scalar_matches_flag,
            "mismatches_reported_flag_records": gross_scalar_mismatches_flag,
            "status": "SCALAR_RELATION_ONLY_NOT_NET_PROOF"},
        "net": {"positive_records": None, "positive_unique_orders": None,
                "status": "UNKNOWN_MISSING_SAME_CALL_TAX_FEE_CURRENCY_AND_SOURCE_PROOF",
                "first_certifiable_netpositive_orders": None,
                "early_before_fill_count": None,
                "early_status": "UNKNOWN_MISSING_FEE_PROOF_AND_INDEPENDENT_FILL_ORDERING",
                "gas_status_counts": dict(gas_statuses),
                "net_profit_raw_positive_records_unverified": len(net_gross_seen)},
        "sample": {"status": "DEGENERATE" if eval_count < 5 or len(unique) < 5 or len(footer) < 5 else "VALID_SAMPLE",
                   "excluded_from_overall_verdict": eval_count < 5 or len(unique) < 5 or len(footer) < 5,
                   "evaluation_count": eval_count, "unique_evaluated_orders": len(unique), "footer_count": len(footer)},
    }


def generate(run_dir: Path, acceptance_path: Path, parent_acceptance_sha256: str,
             process_probe: Callable | None = None,
             guard_probe: Callable[[], dict[str, Any]] = runtime_guard) -> dict[str, Any]:
    if str(run_dir) != str(RUN_DIR): raise Reject("RUN_PATH_MISMATCH")
    if acceptance_path != terminal_acceptance_path(run_dir):
        raise Reject("TERMINAL_PARENT_ACCEPTANCE_PATH_MISMATCH")
    source_root = SOURCE_DIR
    owner_path = run_dir / "owner_state.json"
    manifest_path = source_root / "source_manifest.json"
    no_symlink_path(manifest_path)
    initial_manifest = read_json(manifest_path)
    initial_files = initial_manifest.get("files")
    if not isinstance(initial_files, dict) or not initial_files:
        raise Reject("SOURCE_MANIFEST_FILES_MISSING")
    source_paths = []
    for rel in initial_files:
        if not isinstance(rel, str) or Path(rel).is_absolute() or ".." in Path(rel).parts:
            raise Reject("SOURCE_MANIFEST_PATH_INVALID")
        source_paths.append(source_root / rel)
    upstream_acceptance_path = upstream_reference_path(run_dir)
    # Verify parent acceptance and source package before even inventorying collector raw inputs.
    acceptance, manifest = verify_parent_acceptance(acceptance_path, source_root, run_dir,
                                                      parent_acceptance_sha256)
    if set(manifest["files"]) != set(initial_files):
        raise Reject("SOURCE_MANIFEST_CHANGED_DURING_PREFLIGHT")
    source_paths_with_markers = [manifest_path, acceptance_path, upstream_acceptance_path] + source_paths
    source_before = snapshot(source_paths_with_markers)
    expected_preflight_sha = {
        str(manifest_path): acceptance["source_manifest_sha256"],
        str(acceptance_path): parent_acceptance_sha256,
        str(upstream_acceptance_path): UPSTREAM_ACCEPTANCE_SHA,
    }
    expected_preflight_sha.update({str(source_root / rel): digest for rel, digest in manifest["files"].items()})
    if any(source_before[path][3] != digest for path, digest in expected_preflight_sha.items()):
        raise Reject("ACCEPTED_SOURCE_CHANGED_AFTER_PREFLIGHT")
    assert_stable(source_paths_with_markers, source_before)

    # Only after the whole-file marker SHA and complete source closure pass, inspect raw inputs.
    collector = run_dir / "collector"
    paths = inventory_inputs(collector)
    no_symlink_path(owner_path)
    if not owner_path.is_file(): raise Reject("OWNER_STATE_MISSING")
    stable_paths = paths + [owner_path] + source_paths_with_markers
    before = snapshot(stable_paths)
    owner = read_json(owner_path)
    captured_pids = list(CAPTURED)
    if owner.get("status") != "STOPPED" or owner.get("owner_pid") != captured_pids[0]:
        raise Reject("OWNER_NOT_TERMINAL_OR_IDENTITY_MISMATCH")
    if owner.get("collector_pid") != captured_pids[-1] or owner.get("gate_pid") != captured_pids[1]:
        raise Reject("OWNER_CHILD_PROCESS_BINDING_MISMATCH")
    guard = guard_probe()
    proc = verify_processes(process_probe or proc_identity)
    summary = summarize_inputs(collector)
    assert_stable(stable_paths, before)
    payload = {
        "report_type": "T009_TERMINAL_EV_SUMMARY", "run_id": RUN_ID, "run_root": str(run_dir),
        "source_root": str(source_root), "collector_sha256": COLLECTOR_SHA, "owner_sha256": OWNER_SHA,
        "parent_acceptance": {"accepted": True, "terminal_marker_path": str(acceptance_path),
                              "terminal_marker_sha256": parent_acceptance_sha256,
                              "source_manifest_sha256": acceptance["source_manifest_sha256"],
                              "upstream_source_acceptance_path": str(upstream_reference_path(run_dir)),
                              "upstream_source_acceptance_sha256": UPSTREAM_ACCEPTANCE_SHA},
        "owner_terminal": {"status": owner["status"], "exit_reason": owner.get("exit_reason"),
                           "owner_finished_epoch": owner.get("owner_finished_epoch")},
        "read_only_runtime_guard": guard,
        "process_identity_check": proc, "input_stability": "INODE_SIZE_MTIME_SHA256_STABLE",
        "summary": summary, "runtime_started": False, "accepted": False,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
    }
    rendered = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if len(rendered.encode("utf-8")) > MAX_BYTES: raise Reject("SUMMARY_EXCEEDS_32768_BYTES")
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="T009 terminal EV summary; requires parent acceptance")
    parser.add_argument("--run-dir", default=str(RUN_DIR))
    parser.add_argument("--parent-acceptance", required=True)
    parser.add_argument("--parent-acceptance-sha256", required=True)
    parser.add_argument("--out-file", required=True)
    args = parser.parse_args(argv)
    try:
        result = generate(Path(args.run_dir), Path(args.parent_acceptance), args.parent_acceptance_sha256)
        out = Path(args.out_file)
        if str(out) != str(RUN_DIR / "terminal_ev_summary.json"):
            raise Reject("OUTPUT_PATH_MISMATCH")
        no_symlink_path(out)
        rendered = json.dumps(result, indent=2, ensure_ascii=False) + "\n"
        if len(rendered.encode("utf-8")) > MAX_BYTES: raise Reject("SUMMARY_EXCEEDS_32768_BYTES")
        out.write_text(rendered, encoding="utf-8")
        print(json.dumps({"status": "SUMMARY_WRITTEN", "bytes": len(rendered.encode("utf-8")),
                          "runtime_started": False, "accepted": False}, sort_keys=True))
        return 0
    except Reject as exc:
        print(json.dumps({"status": "FAIL_CLOSED", "reason": str(exc), "runtime_started": False,
                          "accepted": False}, sort_keys=True), file=sys.stderr)
        return 2

if __name__ == "__main__":
    raise SystemExit(main())
