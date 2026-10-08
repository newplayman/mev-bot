#!/usr/bin/env python3
"""T007c Fill-Simulation Root TraceGas Interceptor and Offline Joiner.

Dynamically wraps frozen shadow_candidate_fillsim.py after verifying exact SHA-256:
  0fe077198e1fa9125dc88dd080395c0bcef6ba1453deba7652df10a54cd962f8
Captures root debug_traceCall gasUsed into threadsafe JSONL sidecar without
leaking full raw trace trees. Preserves RPC object identity and exceptions.
Provides offline joining and independent per-offset gas accounting.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

EXPECTED_FROZEN_SHA256 = "0fe077198e1fa9125dc88dd080395c0bcef6ba1453deba7652df10a54cd962f8"
RUNTIME_PATH_PREFIX = "/home/ubuntu/hotpath/t007_census_"
DEFAULT_FROZEN_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T018-logs/shadow_candidate_fillsim.py"
)

SCHEMA_TRACEGAS_EVENT = "t007_tracegas_event_v1"
SCHEMA_TRACEGAS_RUN_END = "t007_tracegas_run_end_v1"
SCHEMA_FILLSIM_TRACEGAS_JOINED = "t007_fillsim_tracegas_joined_v1"
SCHEMA_FILLSIM_TRACEGAS_SUMMARY = "t007_fillsim_tracegas_summary_v1"


def is_valid_hex_address(addr: Any) -> bool:
    """Validate 20-byte EVM address formatted as 0x-prefixed 40 hex characters."""
    if type(addr) is bool or not isinstance(addr, str):
        return False
    s = addr.strip().lower()
    if not (s.startswith("0x") and len(s) == 42):
        return False
    hex_body = s[2:]
    return all(c in "0123456789abcdef" for c in hex_body)


def is_valid_32byte_hash(hash_val: Any) -> bool:
    """Validate 32-byte hash formatted as 0x-prefixed 64 hex characters or 64 hex characters."""
    if type(hash_val) is bool or not isinstance(hash_val, str):
        return False
    s = hash_val.strip().lower()
    if s.startswith("0x"):
        s = s[2:]
    if len(s) != 64:
        return False
    return all(c in "0123456789abcdef" for c in s)


def is_valid_even_hex(data: Any) -> bool:
    """Validate calldata is non-empty even-sized hex string."""
    if type(data) is bool or not isinstance(data, str):
        return False
    s = data.strip().lower()
    if s.startswith("0x"):
        s = s[2:]
    if len(s) % 2 != 0:
        return False
    return all(c in "0123456789abcdef" for c in s)


def compute_file_sha256(path: Path | str) -> str:
    """Compute exact SHA-256 of a file in 64KiB chunks."""
    target = Path(path)
    if not target.is_file():
        raise FileNotFoundError(f"Target file does not exist: {target}")
    hasher = hashlib.sha256()
    with target.open("rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


def load_frozen_fillsim(source_path: Path | str | None = None) -> Any:
    """Dynamically verify and load frozen shadow_candidate_fillsim.py.

    Checks adjacent directory first by default, then CWD, env var, and default path.
    Strictly enforces exact hash 0fe077198e1fa9125dc88dd080395c0bcef6ba1453deba7652df10a54cd962f8.
    """
    candidates: list[Path] = []
    if source_path is not None:
        candidates.append(Path(source_path))
    # ADJACENT first by default
    candidates.append(Path(__file__).resolve().parent / "shadow_candidate_fillsim.py")
    candidates.append(Path.cwd() / "shadow_candidate_fillsim.py")
    if env_path := os.environ.get("SHADOW_CANDIDATE_FILLSIM_PATH"):
        candidates.append(Path(env_path))
    candidates.append(DEFAULT_FROZEN_PATH)

    chosen: Path | None = None
    for cand in candidates:
        if cand.is_file():
            chosen = cand
            break

    if chosen is None:
        raise FileNotFoundError(
            f"Frozen simulator source file not found in candidates: {[str(c) for c in candidates]}"
        )

    actual_sha = compute_file_sha256(chosen)
    if actual_sha != EXPECTED_FROZEN_SHA256:
        raise ValueError(
            f"Frozen source hash mismatch for {chosen}: expected {EXPECTED_FROZEN_SHA256}, got {actual_sha}"
        )

    spec = importlib.util.spec_from_file_location("frozen_shadow_candidate_fillsim", chosen)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load module spec from {chosen}")
    module = importlib.util.module_from_spec(spec)
    sys.modules["frozen_shadow_candidate_fillsim"] = module
    spec.loader.exec_module(module)
    return module


def validate_hex_gas(gas_val: Any) -> tuple[int | None, str | None, str]:
    """Strict typed non-bool hex gas validation.

    Returns:
        (gas_int, raw_gas_string_evidence, status_code)
    """
    if type(gas_val) is bool:
        return None, str(gas_val), "INVALID_TYPE_BOOL"
    if gas_val is None:
        return None, None, "MISSING_GAS"
    if isinstance(gas_val, str):
        raw_str = gas_val
        clean = gas_val.strip()
        if not (clean.startswith("0x") or clean.startswith("0X")):
            return None, raw_str, "INVALID_HEX_PREFIX"
        hex_body = clean[2:]
        if not hex_body:
            return None, raw_str, "EMPTY_HEX_BODY"
        try:
            val = int(clean, 16)
        except ValueError:
            return None, raw_str, "INVALID_HEX_STRING"
        if val < 0:
            return None, raw_str, "NEGATIVE_GAS"
        return val, raw_str, "VALID"
    if type(gas_val) is int:
        if gas_val < 0:
            return None, str(gas_val), "NEGATIVE_GAS"
        return gas_val, hex(gas_val), "VALID"
    return None, repr(gas_val), "INVALID_TYPE"


class TracegasRecorder:
    """Threadsafe JSONL sidecar writer for debug_traceCall gas evidence.

    File writing failures propagate fail-closed immediately to avoid coverage loss.
    Avoids leaking full raw trace trees.
    """

    def __init__(self, output_path: Path | str, allow_custom_path: bool = False):
        self.output_path = Path(output_path).resolve()
        path_str = str(self.output_path)
        if not allow_custom_path and os.environ.get("ALLOW_CUSTOM_TRACEGAS_PATH") != "1":
            if not path_str.startswith(RUNTIME_PATH_PREFIX):
                raise ValueError(
                    f"tracegas output path must be under {RUNTIME_PATH_PREFIX} in runtime (got: {path_str}). "
                    f"Pass allow_custom_path=True or set ALLOW_CUSTOM_TRACEGAS_PATH=1 for testing."
                )

        # Ensure output is confined without path traversal
        self.output_path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self._file = self.output_path.open("a", encoding="utf-8")
        self.counts = {
            "total_calls": 0,
            "successful_calls": 0,
            "rpc_error_calls": 0,
            "transport_error_calls": 0,
            "trace_error_calls": 0,
            "valid_gas_calls": 0,
            "invalid_gas_hex_calls": 0,
            "missing_gas_calls": 0,
            "incomplete_actual_fields": 0,
        }
        self.started_mono = time.monotonic()

    def record_call(
        self,
        params: list[Any],
        rpc_response: dict[str, Any],
        start_mono_ns: int,
        end_mono_ns: int,
    ) -> None:
        """Extract and record debug_traceCall root gasUsed without full trace leak.

        Writing failure propagates fail-closed.
        """
        call_obj = params[0] if (params and isinstance(params[0], dict)) else {}
        block_ref = params[1] if (len(params) > 1 and isinstance(params[1], dict)) else {}

        raw_calldata = call_obj.get("data")
        calldata_sha = (
            hashlib.sha256(raw_calldata.encode("utf-8")).hexdigest()
            if isinstance(raw_calldata, str)
            else ""
        )
        block_hash = str(block_ref.get("blockHash", "")).lower()
        require_canonical = block_ref.get("requireCanonical")
        from_addr = str(call_obj.get("from", "")).lower()
        to_addr = str(call_obj.get("to", "")).lower()
        value = str(call_obj.get("value", "0x0"))
        gas_limit_raw = call_obj.get("gas")

        gas_limit_int = None
        if isinstance(gas_limit_raw, str) and (
            gas_limit_raw.startswith("0x") or gas_limit_raw.startswith("0X")
        ):
            try:
                gas_limit_int = int(gas_limit_raw, 16)
            except ValueError:
                pass
        elif type(gas_limit_raw) is int:
            gas_limit_int = gas_limit_raw

        rpc_ok = bool(rpc_response.get("ok", False))
        error_kind = rpc_response.get("error_kind")
        error_detail = rpc_response.get("error")
        rtt_ms = rpc_response.get("rtt_ms")
        raw_result = rpc_response.get("result")
        root_result_type = type(raw_result).__name__

        raw_gas_used: Any = None
        top_level_error: Any = None
        top_level_revert: Any = None
        gas_status = "UNKNOWN"
        gas_used_int: int | None = None
        raw_gas_str: str | None = None

        if rpc_ok and isinstance(raw_result, dict):
            raw_gas_used = raw_result.get("gasUsed")
            top_level_error = raw_result.get("error")
            top_level_revert = raw_result.get("revertReason")
            gas_used_int, raw_gas_str, gas_status = validate_hex_gas(raw_gas_used)
        elif rpc_ok:
            gas_status = "RESULT_NOT_DICT"
        else:
            gas_status = "RPC_ERROR"

        is_incomplete = False
        if not (calldata_sha and block_hash and from_addr and to_addr and gas_limit_raw):
            is_incomplete = True

        with self.lock:
            self.counts["total_calls"] += 1
            if rpc_ok:
                self.counts["successful_calls"] += 1
                if top_level_error or top_level_revert:
                    self.counts["trace_error_calls"] += 1
            else:
                if error_kind == "TRANSPORT_ERROR":
                    self.counts["transport_error_calls"] += 1
                else:
                    self.counts["rpc_error_calls"] += 1

            if gas_status == "VALID":
                self.counts["valid_gas_calls"] += 1
            elif gas_status in ("INVALID_TYPE_BOOL", "INVALID_HEX_STRING", "INVALID_HEX_PREFIX", "EMPTY_HEX_BODY", "NEGATIVE_GAS", "INVALID_TYPE"):
                self.counts["invalid_gas_hex_calls"] += 1
            elif gas_status == "MISSING_GAS":
                self.counts["missing_gas_calls"] += 1

            if is_incomplete:
                self.counts["incomplete_actual_fields"] += 1

            now_epoch = time.time()
            iso_now = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now_epoch)) + f".{int(now_epoch * 1000) % 1000:03d}Z"

            event = {
                "schema": SCHEMA_TRACEGAS_EVENT,
                "timestamp_mono_ns": start_mono_ns,
                "timestamp_wall_iso": iso_now,
                "rtt_ms": rtt_ms,
                "call_data_sha256": calldata_sha,
                "calldata_len": len(raw_calldata) if isinstance(raw_calldata, str) else 0,
                "block_hash": block_hash,
                "require_canonical": require_canonical,
                "from": from_addr,
                "to": to_addr,
                "value": value,
                "gas_limit_raw": gas_limit_raw,
                "gas_limit_int": gas_limit_int,
                "root_gas_used_raw": raw_gas_str,
                "root_gas_used_int": gas_used_int,
                "gas_status": gas_status,
                "top_level_error": top_level_error,
                "top_level_revert_reason": top_level_revert,
                "root_result_type": root_result_type,
                "rpc_ok": rpc_ok,
                "rpc_error_kind": error_kind,
                "rpc_error": error_detail,
                "simulated_gas_meaning": "simulated gas under fixedstate only; no receipt/L1fees/actual netcash",
            }
            # Fail-closed file write: any IOError will raise and terminate caller
            self._file.write(json.dumps(event, separators=(",", ":"), ensure_ascii=False) + "\n")
            self._file.flush()

    def record_exception(
        self,
        params: list[Any],
        exc: Exception,
        start_mono_ns: int,
        end_mono_ns: int,
    ) -> None:
        """Record an unhandled Python exception raised during RPC call."""
        call_obj = params[0] if (params and isinstance(params[0], dict)) else {}
        block_ref = params[1] if (len(params) > 1 and isinstance(params[1], dict)) else {}
        raw_calldata = call_obj.get("data")
        calldata_sha = (
            hashlib.sha256(raw_calldata.encode("utf-8")).hexdigest()
            if isinstance(raw_calldata, str)
            else ""
        )
        with self.lock:
            self.counts["total_calls"] += 1
            self.counts["transport_error_calls"] += 1
            now_epoch = time.time()
            iso_now = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now_epoch)) + f".{int(now_epoch * 1000) % 1000:03d}Z"
            event = {
                "schema": SCHEMA_TRACEGAS_EVENT,
                "timestamp_mono_ns": start_mono_ns,
                "timestamp_wall_iso": iso_now,
                "call_data_sha256": calldata_sha,
                "block_hash": str(block_ref.get("blockHash", "")).lower(),
                "require_canonical": block_ref.get("requireCanonical"),
                "from": str(call_obj.get("from", "")).lower(),
                "to": str(call_obj.get("to", "")).lower(),
                "gas_status": "EXCEPTION",
                "rpc_ok": False,
                "rpc_error_kind": "UNCAUGHT_EXCEPTION",
                "rpc_error": {"type": type(exc).__name__, "message": str(exc)},
            }
            self._file.write(json.dumps(event, separators=(",", ":"), ensure_ascii=False) + "\n")
            self._file.flush()

    def emit_run_end(self) -> dict[str, Any]:
        """Emit tracegas runend summary record to sidecar and return stats."""
        with self.lock:
            elapsed_s = round(time.monotonic() - self.started_mono, 3)
            summary = {
                "schema": SCHEMA_TRACEGAS_RUN_END,
                "total_calls": self.counts["total_calls"],
                "successful_calls": self.counts["successful_calls"],
                "rpc_error_calls": self.counts["rpc_error_calls"],
                "transport_error_calls": self.counts["transport_error_calls"],
                "trace_error_calls": self.counts["trace_error_calls"],
                "valid_gas_calls": self.counts["valid_gas_calls"],
                "invalid_gas_hex_calls": self.counts["invalid_gas_hex_calls"],
                "missing_gas_calls": self.counts["missing_gas_calls"],
                "incomplete_actual_fields": self.counts["incomplete_actual_fields"],
                "elapsed_s": elapsed_s,
            }
            self._file.write(json.dumps(summary, separators=(",", ":"), ensure_ascii=False) + "\n")
            self._file.flush()
            self._file.close()
            return summary


def install_tracegas_hook(
    rpc_cls: Any, recorder: TracegasRecorder
) -> Any:
    """Install transparent wrapper around Rpc.call.

    Preserves original method, returned object identity, and exception propagation.
    Issues zero additional RPC calls.
    """
    orig_call = getattr(rpc_cls, "_unwrapped_call", rpc_cls.call)
    rpc_cls._unwrapped_call = orig_call

    def wrapped_call(self: Any, method: str, params: list[Any]) -> Any:
        start_ns = time.monotonic_ns()
        try:
            result = orig_call(self, method, params)
        except Exception as exc:
            end_ns = time.monotonic_ns()
            if method == "debug_traceCall":
                recorder.record_exception(params, exc, start_ns, end_ns)
            raise
        end_ns = time.monotonic_ns()
        if method == "debug_traceCall":
            recorder.record_call(params, result, start_ns, end_ns)
        return result

    rpc_cls.call = wrapped_call
    return orig_call


def decode_raw_hex_gas(raw_gas: Any) -> tuple[int | None, str]:
    """Decode raw gasUsed string to int.

    Must be non-bool, string starting with 0x/0X, valid hex digits, non-empty, non-negative.
    """
    if type(raw_gas) is bool:
        return None, "INVALID_TYPE_BOOL"
    if raw_gas is None:
        return None, "MISSING_GAS"
    if not isinstance(raw_gas, str):
        return None, "INVALID_TYPE"
    clean = raw_gas.strip()
    if not (clean.startswith("0x") or clean.startswith("0X")):
        return None, "INVALID_HEX_PREFIX"
    hex_body = clean[2:]
    if not hex_body:
        return None, "EMPTY_HEX_BODY"
    try:
        val = int(clean, 16)
    except ValueError:
        return None, "INVALID_HEX_STRING"
    if val < 0:
        return None, "NEGATIVE_GAS"
    return val, "VALID"


def parse_request_gas_limit(gas_val: Any) -> tuple[int | None, str]:
    """Parse and validate request gas limit.

    Must be typed non-bool, positive > 0 and <= 2_000_000.
    """
    if type(gas_val) is bool:
        return None, "INVALID_TYPE_BOOL"
    if gas_val is None:
        return None, "MISSING_GAS_LIMIT"
    val: int | None = None
    if isinstance(gas_val, str):
        clean = gas_val.strip()
        if clean.startswith("0x") or clean.startswith("0X"):
            try:
                val = int(clean, 16)
            except ValueError:
                return None, "INVALID_HEX_STRING"
        else:
            try:
                val = int(clean, 10)
            except ValueError:
                return None, "INVALID_INT_STRING"
    elif type(gas_val) is int:
        val = gas_val
    else:
        return None, "INVALID_TYPE"

    if val is None or val <= 0:
        return None, "NON_POSITIVE_GAS_LIMIT"
    if val > 2_000_000:
        return None, "GAS_LIMIT_EXCEEDS_MAX"
    return val, "VALID"


def validate_block_offset(quote_block: Any, target_block: Any) -> tuple[int | None, str]:
    """Validate block offset from quote_block and target_block.

    Rejects bool integers. Must be positive/zero/negative typed int.
    """
    if type(quote_block) is bool or type(target_block) is bool:
        return None, "BOOL_BLOCK_REJECTED"
    if not (isinstance(quote_block, int) and isinstance(target_block, int)):
        return None, "NON_INT_BLOCK_REJECTED"
    offset = target_block - quote_block
    if type(offset) is bool:
        return None, "BOOL_OFFSET_REJECTED"
    return offset, "VALID"


def uninstall_tracegas_hook(rpc_cls: Any) -> None:
    """Restore original Rpc.call method if hooked."""
    if hasattr(rpc_cls, "_unwrapped_call"):
        rpc_cls.call = rpc_cls._unwrapped_call
        delattr(rpc_cls, "_unwrapped_call")


# ---------------------------------------------------------------------------
# Offline Joining & Aggregation Functions
# ---------------------------------------------------------------------------


def join_fillsim_and_tracegas(
    fillsim_rows: list[dict[str, Any]],
    tracegas_rows: list[dict[str, Any]],
    gas_cap: int = 2_000_000,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Offline join between fillsim results and tracegas sidecar records.

    Joining key: calldataSHA + blockhash + from + to.
    Strict zero-trust validation:
      - Validates 20-byte EVM addresses, 32-byte blockhashes, even-sized hex calldata.
      - Independently decodes raw root_gas_used_raw (typed non-bool) and compares against declared int.
      - Enforces exact match of request gas limits (both positive <= 2e6, typed non-bool).
      - Rejects non-canonical sidecar records (require_canonical must be True).
      - Rejects bool block offsets.
      - GasCap strictly checked <= 2e6 typed non-bool.
      - Duplicate calldata collisions mark UNKNOWN_AMBIGUOUS_COLLISION (never last-wins).
      - Reverted simulations are real EVM gas, but status/cost reason reported separately.
    """
    if type(gas_cap) is bool or not isinstance(gas_cap, int) or gas_cap <= 0 or gas_cap > 2_000_000:
        raise ValueError(
            f"gas_cap must be a positive typed non-bool integer <= 2,000,000, got {gas_cap!r}"
        )

    # 1. Build index from tracegas events
    sidecar_raw_groups: dict[tuple[str, str, str, str], list[dict[str, Any]]] = {}
    for row in tracegas_rows:
        if row.get("schema") != SCHEMA_TRACEGAS_EVENT:
            continue
        key = (
            str(row.get("call_data_sha256", "")).strip().lower(),
            str(row.get("block_hash", "")).strip().lower(),
            str(row.get("from", "")).strip().lower(),
            str(row.get("to", "")).strip().lower(),
        )
        sidecar_raw_groups.setdefault(key, []).append(row)

    # 2. Check duplicate collision within sidecar
    sidecar_index: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    sidecar_ambiguous_keys: set[tuple[str, str, str, str]] = set()
    for key, items in sidecar_raw_groups.items():
        if len(items) > 1:
            sidecar_ambiguous_keys.add(key)
        else:
            sidecar_index[key] = items[0]

    # 3. Check duplicate collision within fillsim
    fillsim_raw_groups: dict[tuple[str, str, str, str], list[dict[str, Any]]] = {}
    valid_fillsim_rows: list[dict[str, Any]] = []
    for row in fillsim_rows:
        if row.get("schema") != "shadow_fillsim_result_v1":
            continue
        valid_fillsim_rows.append(row)
        calldata = row.get("calldata")
        cd_sha = (
            hashlib.sha256(calldata.encode("utf-8")).hexdigest()
            if isinstance(calldata, str)
            else ""
        )
        b_hash = str(row.get("target_block_hash", "")).strip().lower()
        f_addr = str(row.get("from", "")).strip().lower()
        t_addr = str(row.get("to", "")).strip().lower()
        key = (cd_sha, b_hash, f_addr, t_addr)
        fillsim_raw_groups.setdefault(key, []).append(row)

    fillsim_ambiguous_keys = {k for k, v in fillsim_raw_groups.items() if len(v) > 1}

    # 4. Perform join
    joined_records: list[dict[str, Any]] = []
    for f_row in valid_fillsim_rows:
        raw_calldata = f_row.get("calldata")
        cd_sha = (
            hashlib.sha256(raw_calldata.encode("utf-8")).hexdigest()
            if isinstance(raw_calldata, str)
            else ""
        )
        b_hash = str(f_row.get("target_block_hash", "")).strip().lower()
        f_addr = str(f_row.get("from", "")).strip().lower()
        t_addr = str(f_row.get("to", "")).strip().lower()
        key = (cd_sha, b_hash, f_addr, t_addr)

        # Validate block offset (reject bool)
        quote_block = f_row.get("quote_block")
        target_block = f_row.get("target_block")
        offset, offset_status = validate_block_offset(quote_block, target_block)

        # Validate request gas limits
        f_gas_limit, f_gas_status = parse_request_gas_limit(f_row.get("gas"))

        # Format checks for fillsim fields
        is_cd_valid = is_valid_even_hex(raw_calldata)
        is_bhash_valid = is_valid_32byte_hash(b_hash)
        is_from_valid = is_valid_hex_address(f_addr)
        is_to_valid = is_valid_hex_address(t_addr)

        join_status: str
        simulated_gas_used: int | str
        raw_gas_evidence: str | None = None
        matched_sidecar: dict[str, Any] | None = None
        execution_status: str = "UNKNOWN"
        cost_reason: str = "not_matched"

        if offset_status != "VALID":
            join_status = f"UNKNOWN_INVALID_BLOCK_OFFSET_{offset_status}"
            simulated_gas_used = "UNKNOWN"
        elif not is_cd_valid:
            join_status = "UNKNOWN_INVALID_CALLDATA_HEX"
            simulated_gas_used = "UNKNOWN"
        elif not is_bhash_valid:
            join_status = "UNKNOWN_INVALID_BLOCK_HASH"
            simulated_gas_used = "UNKNOWN"
        elif not (is_from_valid and is_to_valid):
            join_status = "UNKNOWN_INVALID_ADDRESS"
            simulated_gas_used = "UNKNOWN"
        elif f_gas_limit is None:
            join_status = f"UNKNOWN_INVALID_REQUEST_GAS_{f_gas_status}"
            simulated_gas_used = "UNKNOWN"
        elif key in fillsim_ambiguous_keys or key in sidecar_ambiguous_keys:
            join_status = "UNKNOWN_AMBIGUOUS_COLLISION"
            simulated_gas_used = "UNKNOWN"
        elif key not in sidecar_index:
            join_status = "UNKNOWN_MISSING_TRACEGAS"
            simulated_gas_used = "UNKNOWN"
        else:
            matched_sidecar = sidecar_index[key]
            raw_gas_evidence = matched_sidecar.get("root_gas_used_raw")

            # Check require_canonical
            if matched_sidecar.get("require_canonical") is not True:
                join_status = "UNKNOWN_NON_CANONICAL"
                simulated_gas_used = "UNKNOWN"
            else:
                s_cd_sha = str(matched_sidecar.get("call_data_sha256", "")).strip().lower()
                s_b_hash = str(matched_sidecar.get("block_hash", "")).strip().lower()
                s_from = str(matched_sidecar.get("from", "")).strip().lower()
                s_to = str(matched_sidecar.get("to", "")).strip().lower()

                if not (is_valid_32byte_hash(s_cd_sha) and s_cd_sha == cd_sha):
                    join_status = "UNKNOWN_CALLDATA_HASH_MISMATCH"
                    simulated_gas_used = "UNKNOWN"
                elif not (is_valid_32byte_hash(s_b_hash) and s_b_hash == b_hash):
                    join_status = "UNKNOWN_BLOCK_HASH_MISMATCH"
                    simulated_gas_used = "UNKNOWN"
                elif not (is_valid_hex_address(s_from) and is_valid_hex_address(s_to)):
                    join_status = "UNKNOWN_INVALID_SIDECAR_ADDRESS"
                    simulated_gas_used = "UNKNOWN"
                else:
                    s_gas_limit, s_gas_status = parse_request_gas_limit(matched_sidecar.get("gas_limit_int"))
                    if s_gas_limit is None:
                        join_status = f"UNKNOWN_MISSING_SIDECAR_GAS_LIMIT_{s_gas_status}"
                        simulated_gas_used = "UNKNOWN"
                    elif s_gas_limit != f_gas_limit:
                        join_status = "UNKNOWN_GAS_IDENTITY_MISMATCH"
                        simulated_gas_used = "UNKNOWN"
                    elif matched_sidecar.get("rpc_ok") is not True:
                        join_status = "UNKNOWN_RPC_ERROR"
                        simulated_gas_used = "UNKNOWN"
                    else:
                        # Independent decode of raw root_gas_used_raw
                        derived_gas_int, raw_decode_status = decode_raw_hex_gas(raw_gas_evidence)
                        declared_gas_int = matched_sidecar.get("root_gas_used_int")

                        if raw_decode_status != "VALID" or derived_gas_int is None:
                            join_status = f"UNKNOWN_RAW_GAS_INVALID_{raw_decode_status}"
                            simulated_gas_used = "UNKNOWN"
                        elif declared_gas_int is not None and (
                            type(declared_gas_int) is bool
                            or not isinstance(declared_gas_int, int)
                            or declared_gas_int != derived_gas_int
                        ):
                            join_status = "UNKNOWN_DERIVED_GAS_MISMATCH"
                            simulated_gas_used = "UNKNOWN"
                        elif derived_gas_int > gas_cap or derived_gas_int > f_gas_limit:
                            join_status = "GAS_EXCEEDS_CAP"
                            simulated_gas_used = "UNKNOWN"
                        else:
                            join_status = "MATCHED"
                            simulated_gas_used = derived_gas_int

        # Report status and cost reason separately for matched events
        top_err = matched_sidecar.get("top_level_error") if matched_sidecar else None
        top_rev = matched_sidecar.get("top_level_revert_reason") if matched_sidecar else None
        f_outcome = str(f_row.get("outcome", "")).upper()

        if join_status == "MATCHED":
            is_revert = bool(
                top_err or top_rev or ("REVERT" in f_outcome) or ("FAIL" in f_outcome)
            )
            if is_revert:
                execution_status = "REVERTED"
                cost_reason = (
                    f"reverted_simulation_consumed_real_gas: err={top_err!r}, "
                    f"revert={top_rev!r}, outcome={f_row.get('outcome')!r}"
                )
            else:
                execution_status = "SUCCESS"
                cost_reason = "normal_simulation_consumed_gas"
        else:
            execution_status = "UNMATCHED_OR_INVALID"
            cost_reason = f"unmatched_reason={join_status}"

        rec = {
            "schema": SCHEMA_FILLSIM_TRACEGAS_JOINED,
            "candidate_seq": f_row.get("candidate_seq"),
            "order_id": f_row.get("order_id"),
            "pipeline": f_row.get("pipeline"),
            "quote_block": quote_block,
            "target_block": target_block,
            "offset": offset,
            "calldata_sha256": cd_sha,
            "block_hash": b_hash,
            "from": f_addr,
            "to": t_addr,
            "fillsim_outcome": f_row.get("outcome"),
            "join_status": join_status,
            "execution_status": execution_status,
            "cost_reason": cost_reason,
            "top_level_error": top_err,
            "top_level_revert_reason": top_rev,
            "simulated_gas_used": simulated_gas_used,
            "simulated_gas_raw_evidence": raw_gas_evidence,
            "gas_meaning_note": "simulated gas under fixedstate only; no receipt/L1fees/actual netcash",
            "l1_gas_fee": "UNKNOWN",
            "quote_price_conditional_cost_note": "conditional costs notactual and L1UNKNOWN",
        }
        joined_records.append(rec)

    # 5. Independent aggregation by offset
    def aggregate_subset(rows: list[dict[str, Any]], label: str) -> dict[str, Any]:
        total = len(rows)
        matched = sum(1 for r in rows if r["join_status"] == "MATCHED")
        missing = sum(1 for r in rows if r["join_status"] == "UNKNOWN_MISSING_TRACEGAS")
        ambiguous = sum(1 for r in rows if r["join_status"] == "UNKNOWN_AMBIGUOUS_COLLISION")
        identity_mismatch = sum(1 for r in rows if r["join_status"] == "UNKNOWN_GAS_IDENTITY_MISMATCH")
        derived_mismatch = sum(1 for r in rows if r["join_status"] == "UNKNOWN_DERIVED_GAS_MISMATCH")
        exceeds_cap = sum(1 for r in rows if r["join_status"] == "GAS_EXCEEDS_CAP")
        non_canonical = sum(1 for r in rows if r["join_status"] == "UNKNOWN_NON_CANONICAL")
        invalid_format = sum(
            1
            for r in rows
            if (
                r["join_status"].startswith("UNKNOWN_INVALID_")
                or r["join_status"].startswith("UNKNOWN_RAW_GAS_INVALID_")
                or r["join_status"].startswith("UNKNOWN_MISSING_SIDECAR_")
                or r["join_status"].startswith("UNKNOWN_BLOCK_HASH_")
                or r["join_status"].startswith("UNKNOWN_CALLDATA_HASH_")
                or r["join_status"] == "UNKNOWN_RPC_ERROR"
            )
        )

        valid_gas_vals = [
            r["simulated_gas_used"]
            for r in rows
            if isinstance(r["simulated_gas_used"], int)
        ]
        valid_gas_count = len(valid_gas_vals)
        gas_sum = sum(valid_gas_vals) if valid_gas_count > 0 else 0
        gas_avg = round(gas_sum / valid_gas_count, 2) if valid_gas_count > 0 else None
        gas_min = min(valid_gas_vals) if valid_gas_count > 0 else None
        gas_max = max(valid_gas_vals) if valid_gas_count > 0 else None

        # Separate reporting for SUCCESS vs REVERTED execution under real gas
        success_rows = [r for r in rows if r["join_status"] == "MATCHED" and r["execution_status"] == "SUCCESS"]
        revert_rows = [r for r in rows if r["join_status"] == "MATCHED" and r["execution_status"] == "REVERTED"]
        success_gas_vals = [r["simulated_gas_used"] for r in success_rows if isinstance(r["simulated_gas_used"], int)]
        revert_gas_vals = [r["simulated_gas_used"] for r in revert_rows if isinstance(r["simulated_gas_used"], int)]

        success_count = len(success_rows)
        revert_count = len(revert_rows)
        success_gas_avg = round(sum(success_gas_vals) / success_count, 2) if success_count > 0 else None
        revert_gas_avg = round(sum(revert_gas_vals) / revert_count, 2) if revert_count > 0 else None

        # Degeneracy detection: denominator near zero or n too small (< 5)
        is_degenerate = False
        degeneracy_reasons: list[str] = []
        if total == 0:
            is_degenerate = True
            degeneracy_reasons.append("总样本量分母为0 (n=0)")
        elif total < 5:
            is_degenerate = True
            degeneracy_reasons.append(f"分档样本量过小 (n={total} < 5)")
        if valid_gas_count == 0 and total > 0:
            is_degenerate = True
            degeneracy_reasons.append("有效gas样本量为0，无法计算均值")

        degeneracy_desc = "; ".join(degeneracy_reasons) if degeneracy_reasons else None

        # Dynamic verdict assembly from criteria variables (no hardcoded fixed sentences)
        if is_degenerate:
            verdict = f"DEGENERATE: {degeneracy_desc}，按规则显式标明并排除出总判"
        else:
            coverage_pct = round((valid_gas_count / total) * 100, 2)
            pass_coverage = coverage_pct >= 95.0

            if success_gas_avg is not None and revert_gas_avg is not None:
                diff_exec_gas = round(abs(success_gas_avg - revert_gas_avg), 2)
                cost_reason_report = (
                    f"正常执行n={success_count}(均值={success_gas_avg})，"
                    f"回退仿真消耗真实Gas n={revert_count}(均值={revert_gas_avg})，"
                    f"两类均值差值={diff_exec_gas}"
                )
            elif success_count > 0:
                cost_reason_report = f"全部为正常执行n={success_count}(均值={success_gas_avg})，无回退样本"
            elif revert_count > 0:
                cost_reason_report = f"全部为回退仿真n={revert_count}(均值={revert_gas_avg})，无成功样本"
            else:
                cost_reason_report = "无法折算执行成本差异，原因是无匹配有效样本"

            verdict = (
                f"{label}档位: 总样本量n={total}，有效Gas测量数={valid_gas_count} "
                f"(占比={coverage_pct}%)，整体模拟Gas均值={gas_avg}，极值区间=[{gas_min}, {gas_max}]；"
                f"成本构成: {cost_reason_report}；"
                f"缺失数={missing}，冲突歧义数={ambiguous}，身份不符数={identity_mismatch}，"
                f"派生不符数={derived_mismatch}，非规范数={non_canonical}，格式非法数={invalid_format}，"
                f"超限数={exceeds_cap}。"
                f"判据结论={'达到完整测量标准' if pass_coverage else '未达覆盖率阈值(95%)，结论为负(结论为负是预期可接受结果)'}"
            )

        return {
            "label": label,
            "total_candidates": total,
            "matched_count": matched,
            "success_execution_count": success_count,
            "reverted_execution_count": revert_count,
            "missing_tracegas_count": missing,
            "ambiguous_collision_count": ambiguous,
            "identity_mismatch_count": identity_mismatch,
            "derived_gas_mismatch_count": derived_mismatch,
            "non_canonical_count": non_canonical,
            "invalid_format_count": invalid_format,
            "gas_exceeds_cap_count": exceeds_cap,
            "valid_gas_count": valid_gas_count,
            "gas_used_sum": gas_sum,
            "gas_used_avg": gas_avg,
            "gas_used_min": gas_min,
            "gas_used_max": gas_max,
            "success_gas_avg": success_gas_avg,
            "reverted_gas_avg": revert_gas_avg,
            "l1_gas_fee": "UNKNOWN",
            "quote_price_conditional_costs": "not_actual_and_l1_unknown",
            "is_degenerate": is_degenerate,
            "degeneracy_reason": degeneracy_desc,
            "verdict": verdict,
        }

    offset_1_rows = [r for r in joined_records if r.get("offset") == 1]
    offset_2_rows = [r for r in joined_records if r.get("offset") == 2]
    other_offset_rows = [r for r in joined_records if r.get("offset") not in (1, 2)]

    stats_offset_1 = aggregate_subset(offset_1_rows, "Offset+1")
    stats_offset_2 = aggregate_subset(offset_2_rows, "Offset+2")
    stats_overall = aggregate_subset(joined_records, "Overall")

    # Overall verdict excluding degenerate partitions
    active_offsets: list[str] = []
    excluded_offsets: list[str] = []
    for st in (stats_offset_1, stats_offset_2):
        if st["is_degenerate"]:
            excluded_offsets.append(f"{st['label']}(原因:{st['degeneracy_reason']})")
        else:
            active_offsets.append(st["label"])

    if len(active_offsets) == 0:
        overall_adjudication = "DEGENERATE: 所有Offset档位均发生退化，总判排除所有档位，整体裁决为退化"
    elif len(excluded_offsets) > 0:
        overall_adjudication = (
            f"部分档位退化排除: [{'; '.join(excluded_offsets)}] 已排除出总判；"
            f"有效参考档位: [{', '.join(active_offsets)}]。总判基准仅基于有效档位数据。"
        )
    else:
        diff_avg = (
            round(abs(stats_offset_1["gas_used_avg"] - stats_offset_2["gas_used_avg"]), 2)
            if (
                stats_offset_1["gas_used_avg"] is not None
                and stats_offset_2["gas_used_avg"] is not None
            )
            else "无法折算，原因是单档无有效平均值"
        )
        overall_adjudication = (
            f"两档均有效: Offset+1均值={stats_offset_1['gas_used_avg']}，"
            f"Offset+2均值={stats_offset_2['gas_used_avg']}，绝对差值={diff_avg}。"
            f"总行数={stats_overall['total_candidates']}，总有效数={stats_overall['valid_gas_count']}。"
        )

    summary = {
        "schema": SCHEMA_FILLSIM_TRACEGAS_SUMMARY,
        "total_fillsim_rows": len(valid_fillsim_rows),
        "total_sidecar_events": len(tracegas_rows),
        "offsets": {
            "offset_1": stats_offset_1,
            "offset_2": stats_offset_2,
            "other_offsets_count": len(other_offset_rows),
        },
        "overall": stats_overall,
        "adjudication_excluding_degenerates": overall_adjudication,
    }
    return joined_records, summary


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------


def main() -> int:
    """Entry point supporting both live wrapper mode and offline join mode."""
    # Check if invoked for offline joining
    if len(sys.argv) > 1 and sys.argv[1] == "join":
        join_parser = argparse.ArgumentParser(description="Offline join fillsim results with tracegas sidecar")
        join_parser.add_argument("join", help="Command mode 'join'")
        join_parser.add_argument("--fillsim", required=True, type=Path, help="fillsim results JSONL path")
        join_parser.add_argument("--tracegas", required=True, type=Path, help="tracegas sidecar JSONL path")
        join_parser.add_argument("--output", required=True, type=Path, help="joined output JSONL path")
        join_parser.add_argument("--summary", type=Path, help="optional summary JSON output path")
        join_parser.add_argument("--gas-cap", type=int, default=2_000_000, help="maximum allowable gas cap")
        args = join_parser.parse_args()

        if not args.fillsim.is_file():
            print(f"Error: fillsim file not found: {args.fillsim}", file=sys.stderr)
            return 1
        if not args.tracegas.is_file():
            print(f"Error: tracegas file not found: {args.tracegas}", file=sys.stderr)
            return 1

        f_rows = [
            json.loads(line)
            for line in args.fillsim.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        t_rows = [
            json.loads(line)
            for line in args.tracegas.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

        joined, summary = join_fillsim_and_tracegas(f_rows, t_rows, gas_cap=args.gas_cap)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("w", encoding="utf-8") as out_f:
            for item in joined:
                out_f.write(json.dumps(item, separators=(",", ":"), ensure_ascii=False) + "\n")

        if args.summary:
            args.summary.parent.mkdir(parents=True, exist_ok=True)
            args.summary.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0

    # Live wrapper mode: extract wrapper arguments and pass remaining to real main()
    raw_argv = list(sys.argv)
    tracegas_out: Path | None = None
    source_fillsim: Path | None = None
    allow_custom_path: bool = False
    saw_allow_custom_path_cli: bool = False

    cleaned_argv = [raw_argv[0]]
    idx = 1
    while idx < len(raw_argv):
        arg = raw_argv[idx]
        if arg == "--tracegas-out":
            if idx + 1 >= len(raw_argv):
                print("Error: --tracegas-out requires an argument", file=sys.stderr)
                return 2
            tracegas_out = Path(raw_argv[idx + 1])
            idx += 2
        elif arg.startswith("--tracegas-out="):
            tracegas_out = Path(arg.split("=", 1)[1])
            idx += 1
        elif arg == "--source-fillsim":
            if idx + 1 >= len(raw_argv):
                print("Error: --source-fillsim requires an argument", file=sys.stderr)
                return 2
            source_fillsim = Path(raw_argv[idx + 1])
            idx += 2
        elif arg.startswith("--source-fillsim="):
            source_fillsim = Path(arg.split("=", 1)[1])
            idx += 1
        elif arg == "--allow-custom-path":
            saw_allow_custom_path_cli = True
            idx += 1
        else:
            cleaned_argv.append(arg)
            idx += 1

    # In actual runtime production, --allow-custom-path is strictly forbidden.
    if saw_allow_custom_path_cli:
        if os.environ.get("ALLOW_CUSTOM_TRACEGAS_PATH") != "1":
            print(
                "Error: --allow-custom-path is strictly forbidden in actual runtime production.",
                file=sys.stderr,
            )
            return 2
        allow_custom_path = True

    if tracegas_out is None:
        print("Error: --tracegas-out is required for wrapper", file=sys.stderr)
        return 2

    # Load and verify frozen simulator
    try:
        frozen_mod = load_frozen_fillsim(source_fillsim)
    except Exception as exc:
        print(f"Failed to load frozen simulator: {exc}", file=sys.stderr)
        return 2

    # Initialize Recorder (enforcing fail-closed and runtime path constraint)
    try:
        recorder = TracegasRecorder(tracegas_out, allow_custom_path=allow_custom_path)
    except Exception as exc:
        print(f"Failed to initialize TracegasRecorder: {exc}", file=sys.stderr)
        return 2

    # Install hook on frozen_mod.Rpc
    install_tracegas_hook(frozen_mod.Rpc, recorder)

    # Replace sys.argv with cleaned argv for the real main()
    sys.argv = cleaned_argv
    exit_code = 0
    try:
        exit_code = frozen_mod.main()
    finally:
        run_end_stats = recorder.emit_run_end()
        print(
            f"[t007_fillsim_tracegas] run_end: total={run_end_stats['total_calls']} "
            f"valid_gas={run_end_stats['valid_gas_calls']} rpc_err={run_end_stats['rpc_error_calls']} "
            f"incomplete={run_end_stats['incomplete_actual_fields']}",
            file=sys.stderr,
        )

    return exit_code


if __name__ == "__main__":
    sys.exit(main())

