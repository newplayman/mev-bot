#!/usr/bin/env python3
"""Capture a block-pinned native-wrapper proof from the local node only.

The CLI is fail-closed: a parent acceptance manifest, its exact SHA256, exact
run/process identity, a fresh health file, P4 absence, and root-disk headroom are
required. The gate is re-read before every request. This module never retries,
restarts, batches, or connects anywhere except 127.0.0.1:18600.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import sys
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

try:
    from tools.chain_census.t009_native_proof_validator import (
        CanonicalProofEvidenceInput,
        EXPECTED_CHAIN_ID,
        EXPECTED_IMPL_ADDRESS,
        EXPECTED_PROXY_ADDRESS,
        EIP1967_IMPL_SLOT,
        SELECTORS,
        T009NativeProofValidator,
    )
except ImportError:  # direct script invocation
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from tools.chain_census.t009_native_proof_validator import (
        CanonicalProofEvidenceInput,
        EXPECTED_CHAIN_ID,
        EXPECTED_IMPL_ADDRESS,
        EXPECTED_PROXY_ADDRESS,
        EIP1967_IMPL_SLOT,
        SELECTORS,
        T009NativeProofValidator,
    )

RPC_URL = "http://127.0.0.1:18600"
P4_PATH = Path("/data/census_work/P4_WINDOW")
BOOT_ID_PATH = Path("/proc/sys/kernel/random/boot_id")
MAX_HEALTH_AGE_S = 1.0
MAX_CAPTURE_DURATION_S = 30.0
MIN_CAPTURE_INTERVAL_S = 60.0
MAX_RPC_CALLS = 11  # chain id + optional hash lookup + current head + eight getters


class CaptureGateError(RuntimeError):
    pass


class CaptureError(RuntimeError):
    pass


class _RejectRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _pid_identity(pid: int) -> Tuple[int, str, str, str, int]:
    """Return Linux start ticks, argv SHA256, exe, cwd, and nice value."""
    proc = Path("/proc") / str(pid)
    stat = (proc / "stat").read_text()
    close = stat.rfind(")")
    if close < 0:
        raise CaptureGateError(f"PROC_STAT_MALFORMED:pid={pid}")
    fields_after_comm = stat[close + 1:].split()  # starts at field 3
    start_ticks = int(fields_after_comm[19])  # field 22
    argv_bytes = (proc / "cmdline").read_bytes()
    argv_hash = hashlib.sha256(argv_bytes).hexdigest()
    exe = os.readlink(proc / "exe")
    cwd = os.readlink(proc / "cwd")
    nice_value = os.getpriority(os.PRIO_PROCESS, pid)
    return start_ticks, argv_hash, exe, cwd, nice_value


def _validate_health_snapshot(health: Any, now_epoch: float, *, max_age_s: float = MAX_HEALTH_AGE_S) -> None:
    if not isinstance(health, dict):
        raise CaptureGateError("HEALTH_UNAVAILABLE:NOT_OBJECT")
    timestamp = health.get("timestamp_wall")
    if isinstance(timestamp, bool) or not isinstance(timestamp, (int, float)) or not math.isfinite(float(timestamp)):
        raise CaptureGateError("HEALTH_TIMESTAMP_WALL_INVALID")
    age = float(now_epoch) - float(timestamp)
    if not math.isfinite(age) or age < 0 or age > max_age_s:
        raise CaptureGateError(f"HEALTH_TIMESTAMP_WALL_STALE_OR_FUTURE:age_seconds={age}")
    if health.get("healthy") is not True:
        raise CaptureGateError("HEALTH_NOT_HEALTHY")
    if health.get("fail_closed") is not False:
        raise CaptureGateError("HEALTH_FAIL_CLOSED_NOT_FALSE")
    if health.get("status") != "HEALTHY_NODE_ONLY":
        raise CaptureGateError("HEALTH_STATUS_NOT_HEALTHY_NODE_ONLY")
    if health.get("p4_pause_detected") is not False:
        raise CaptureGateError("HEALTH_P4_PAUSE_DETECTED")


class NodeReadOnlyGate:
    """Revalidate parent authorization and node health before every RPC."""

    def __init__(self, approval_manifest_path: Path, approval_sha256: str):
        self.approval_manifest_path = approval_manifest_path
        self.approval_sha256 = approval_sha256.lower()

    def check(self) -> None:
        if not self.approval_manifest_path.is_file():
            raise CaptureGateError("PARENT_ACCEPTANCE_MISSING")
        actual_approval_sha = sha256_file(self.approval_manifest_path)
        if not re.fullmatch(r"[0-9a-f]{64}", self.approval_sha256) or actual_approval_sha != self.approval_sha256:
            raise CaptureGateError("PARENT_ACCEPTANCE_SHA256_MISMATCH")
        try:
            approval = json.loads(self.approval_manifest_path.read_text())
        except (OSError, json.JSONDecodeError) as exc:
            raise CaptureGateError(f"PARENT_ACCEPTANCE_INVALID:{type(exc).__name__}") from exc

        helper_sha = sha256_file(Path(__file__).resolve())
        if approval.get("parent_accepted") is not True:
            raise CaptureGateError("PARENT_ACCEPTANCE_NOT_TRUE")
        if approval.get("accepted_source_sha256") != helper_sha:
            raise CaptureGateError("PARENT_ACCEPTANCE_SOURCE_SHA256_MISMATCH")
        run_id = approval.get("exact_run_id")
        run_dir_value = approval.get("exact_run_dir")
        pids = approval.get("pids")
        boot_id_expected = approval.get("boot_id")
        proc_expected = approval.get("processes")
        if not isinstance(run_id, str) or not run_id or not isinstance(run_dir_value, str):
            raise CaptureGateError("PARENT_ACCEPTANCE_EXACT_RUN_MISSING")
        run_dir = Path(run_dir_value)
        if not run_dir.is_absolute() or run_dir.name != run_id:
            raise CaptureGateError("PARENT_ACCEPTANCE_RUN_ID_DIR_MISMATCH")
        if approval.get("health_path") != str(run_dir / "health.json"):
            raise CaptureGateError("PARENT_ACCEPTANCE_HEALTH_PATH_MISMATCH")
        if approval.get("p4_path") != str(P4_PATH):
            raise CaptureGateError("PARENT_ACCEPTANCE_P4_PATH_MISMATCH")
        if approval.get("helper_nice") != 19:
            raise CaptureGateError("PARENT_ACCEPTANCE_HELPER_NICE_MISMATCH")
        if approval.get("max_health_age_seconds") != MAX_HEALTH_AGE_S:
            raise CaptureGateError("PARENT_ACCEPTANCE_HEALTH_AGE_MISMATCH")
        if approval.get("max_capture_duration_seconds") != MAX_CAPTURE_DURATION_S:
            raise CaptureGateError("PARENT_ACCEPTANCE_DURATION_MISMATCH")
        if approval.get("min_capture_interval_seconds") != MIN_CAPTURE_INTERVAL_S:
            raise CaptureGateError("PARENT_ACCEPTANCE_INTERVAL_MISMATCH")
        if not isinstance(pids, dict) or set(pids) != {"owner", "gate", "collector"}:
            raise CaptureGateError("PARENT_ACCEPTANCE_PIDS_MISSING")
        if any(isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0 for pid in pids.values()):
            raise CaptureGateError("PARENT_ACCEPTANCE_PIDS_INVALID")
        if not isinstance(boot_id_expected, str) or not boot_id_expected:
            raise CaptureGateError("EXPECTED_BOOT_ID_MISSING")
        if not isinstance(proc_expected, dict) or set(proc_expected) != set(pids):
            raise CaptureGateError("EXPECTED_PID_IDENTITY_MISSING")
        actual_boot_id = BOOT_ID_PATH.read_text().strip()
        if actual_boot_id != boot_id_expected:
            raise CaptureGateError("BOOT_ID_CHANGED")
        for name, pid in pids.items():
            expected = proc_expected.get(name)
            if (not isinstance(expected, dict) or expected.get("pid") != pid
                    or isinstance(expected.get("start_ticks"), bool)
                    or not isinstance(expected.get("start_ticks"), int)):
                raise CaptureGateError(f"EXPECTED_PID_IDENTITY_INVALID:{name}")
            argv_hash_expected = expected.get("argv_sha256")
            if not isinstance(argv_hash_expected, str) or not re.fullmatch(r"[0-9a-f]{64}", argv_hash_expected):
                raise CaptureGateError(f"EXPECTED_ARGV_SHA256_MISSING:{name}")
            exe_expected = expected.get("exe")
            cwd_expected = expected.get("cwd")
            if not isinstance(exe_expected, str) or not exe_expected.startswith("/"):
                raise CaptureGateError(f"EXPECTED_EXE_MISSING:{name}")
            if not isinstance(cwd_expected, str) or not cwd_expected.startswith("/"):
                raise CaptureGateError(f"EXPECTED_CWD_MISSING:{name}")
            try:
                actual_ticks, actual_argv_sha, actual_exe, actual_cwd, _actual_nice = _pid_identity(pid)
            except (OSError, ValueError, ProcessLookupError) as exc:
                raise CaptureGateError(f"PID_IDENTITY_UNAVAILABLE:{name}:{type(exc).__name__}") from exc
            if actual_ticks != expected["start_ticks"]:
                raise CaptureGateError(f"PID_START_TICKS_CHANGED:{name}")
            if actual_argv_sha != argv_hash_expected:
                raise CaptureGateError(f"PID_ARGV_CHANGED:{name}")
            if actual_exe != exe_expected:
                raise CaptureGateError(f"PID_EXE_CHANGED:{name}")
            if actual_cwd != cwd_expected:
                raise CaptureGateError(f"PID_CWD_CHANGED:{name}")

        if os.getpriority(os.PRIO_PROCESS, 0) != 19:
            raise CaptureGateError("CAPTURE_HELPER_NICE_NOT_19")
        if P4_PATH.exists():
            raise CaptureGateError("P4_WINDOW_PRESENT")
        usage = shutil.disk_usage("/")
        root_used_percent = (usage.used / usage.total) * 100.0 if usage.total else 100.0
        if root_used_percent >= 85.0:
            raise CaptureGateError(f"ROOT_USAGE_AT_OR_ABOVE_85_PERCENT:{root_used_percent:.3f}")

        health_path = run_dir / "health.json"
        try:
            health_stat = health_path.stat()
            health_mtime_age = time.time() - health_stat.st_mtime
            health = json.loads(health_path.read_text())
        except (OSError, json.JSONDecodeError) as exc:
            raise CaptureGateError(f"HEALTH_UNAVAILABLE:{type(exc).__name__}") from exc
        if not math.isfinite(health_mtime_age) or health_mtime_age < 0 or health_mtime_age > MAX_HEALTH_AGE_S:
            raise CaptureGateError(f"HEALTH_FILE_MTIME_STALE_OR_FUTURE:age_seconds={health_mtime_age}")
        _validate_health_snapshot(health, time.time())


class RpcCaptureClient:
    def __init__(self, endpoint: str, gate_check: Callable[[], None], *,
                 timeout_s: float = 2.0, max_duration_s: float = MAX_CAPTURE_DURATION_S,
                 allow_ephemeral_loopback_test_port: bool = False,
                 test_only: bool = False,
                 record_sink: Optional[Callable[[Dict[str, Any]], None]] = None):
        parsed = urlparse(endpoint)
        port_ok = parsed.port == 18600 or (allow_ephemeral_loopback_test_port and parsed.port is not None and 1 <= parsed.port <= 65535)
        if (parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or not port_ok
                or parsed.path not in ("", "/") or parsed.username or parsed.password
                or parsed.query or parsed.fragment):
            raise CaptureGateError("RPC_ENDPOINT_MUST_BE_LOOPBACK_127_0_0_1_18600")
        self.endpoint = endpoint.rstrip("/")
        self.gate_check = gate_check
        self.timeout_s = timeout_s
        self.max_duration_s = min(float(max_duration_s), MAX_CAPTURE_DURATION_S)
        self.test_only = test_only
        self.record_sink = record_sink
        self.records: List[Dict[str, Any]] = []
        self.started_monotonic: Optional[float] = None
        self.next_id = 1

    def _call(self, method: str, params: List[Any], *, block_hash: Optional[str] = None,
              address: Optional[str] = None) -> Any:
        if method not in {
            "eth_chainId", "eth_getBlockByNumber", "eth_getBlockByHash", "eth_getCode",
            "eth_getStorageAt", "eth_getBalance", "eth_call",
        }:
            raise CaptureError(f"RPC_METHOD_NOT_ALLOWED:{method}")
        if self.started_monotonic is None:
            self.started_monotonic = time.monotonic()
        if time.monotonic() - self.started_monotonic > self.max_duration_s:
            raise CaptureError("CAPTURE_DURATION_OVER_30_SECONDS")
        if len(self.records) >= MAX_RPC_CALLS:
            raise CaptureError("RPC_CALL_LIMIT_EXCEEDED")

        # The live gate is deliberately re-read immediately before every request.
        self.gate_check()
        request_id = self.next_id
        self.next_id += 1
        request_obj = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
        began = datetime.now(timezone.utc).isoformat()
        started = time.monotonic()
        raw_response: Optional[Dict[str, Any]] = None
        transport_error: Optional[str] = None
        try:
            req = Request(self.endpoint, data=json.dumps(request_obj).encode(),
                          headers={"Content-Type": "application/json"}, method="POST")
            # Do not allow a loopback endpoint to redirect this client elsewhere.
            with build_opener(_RejectRedirect()).open(req, timeout=self.timeout_s) as response:
                raw_response = json.loads(response.read().decode("utf-8"))
        except Exception as exc:  # preserve a transport failure as non-proof evidence
            transport_error = f"{type(exc).__name__}:{exc}"
        finished = datetime.now(timezone.utc).isoformat()
        result = raw_response.get("result") if isinstance(raw_response, dict) else None
        response_id = raw_response.get("id") if isinstance(raw_response, dict) else None
        record = {
            "method": method,
            "address": address,
            "params": params,
            "block_hash": block_hash or "",
            "result": result,
            "request_id": request_id,
            "response_id": response_id,
            "request": request_obj,
            "response": raw_response,
            "request_started_utc": began,
            "response_received_utc": finished,
            "elapsed_ms": round((time.monotonic() - started) * 1000.0, 3),
            "transport_error": transport_error,
            "test_only": self.test_only,
        }
        self.records.append(record)
        if self.record_sink is not None:
            self.record_sink(record)
        if transport_error:
            raise CaptureError(f"RPC_TRANSPORT_ERROR:{method}:{transport_error}")
        if not isinstance(raw_response, dict):
            raise CaptureError(f"RPC_RESPONSE_NOT_OBJECT:{method}")
        if response_id != request_id:
            raise CaptureError(f"RPC_RESPONSE_ID_MISMATCH:{method}:request={request_id}:response={response_id}")
        if "error" in raw_response:
            raise CaptureError(f"RPC_ERROR_RESPONSE:{method}:{raw_response.get('error')}")
        if "result" not in raw_response:
            raise CaptureError(f"RPC_RESULT_MISSING:{method}")
        if time.monotonic() - self.started_monotonic > self.max_duration_s:
            raise CaptureError("CAPTURE_DURATION_OVER_30_SECONDS")
        return result


def _abi_word(number: int) -> str:
    return "0x" + f"{number:x}".rjust(64, "0")


def _getter_plan(block_hash: str) -> List[Tuple[str, List[Any], Optional[str], Optional[str]]]:
    tag = {"blockHash": block_hash, "requireCanonical": True}
    return [
        ("eth_getCode", [EXPECTED_PROXY_ADDRESS, tag], EXPECTED_PROXY_ADDRESS, block_hash),
        ("eth_getCode", [EXPECTED_IMPL_ADDRESS, tag], EXPECTED_IMPL_ADDRESS, block_hash),
        ("eth_getStorageAt", [EXPECTED_PROXY_ADDRESS, EIP1967_IMPL_SLOT, tag], EXPECTED_PROXY_ADDRESS, block_hash),
        ("eth_call", [{"to": EXPECTED_PROXY_ADDRESS, "data": SELECTORS["name"]}, tag], EXPECTED_PROXY_ADDRESS, block_hash),
        ("eth_call", [{"to": EXPECTED_PROXY_ADDRESS, "data": SELECTORS["symbol"]}, tag], EXPECTED_PROXY_ADDRESS, block_hash),
        ("eth_call", [{"to": EXPECTED_PROXY_ADDRESS, "data": SELECTORS["decimals"]}, tag], EXPECTED_PROXY_ADDRESS, block_hash),
        ("eth_getBalance", [EXPECTED_PROXY_ADDRESS, tag], EXPECTED_PROXY_ADDRESS, block_hash),
        ("eth_call", [{"to": EXPECTED_PROXY_ADDRESS, "data": SELECTORS["totalSupply"]}, tag], EXPECTED_PROXY_ADDRESS, block_hash),
    ]


def _persist_record(output_path: Path, record: Dict[str, Any]) -> None:
    with output_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, sort_keys=True, ensure_ascii=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def _acquire_period_slot(state_path: Path, now_epoch: Optional[float] = None) -> None:
    now = time.time() if now_epoch is None else float(now_epoch)
    if not state_path.parent.is_dir():
        raise CaptureGateError("RATE_STATE_PARENT_MISSING")
    with state_path.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        handle.seek(0)
        lines = [line for line in handle if line.strip()]
        if lines:
            try:
                previous = float(json.loads(lines[-1])["started_epoch"])
            except (ValueError, KeyError, json.JSONDecodeError, TypeError) as exc:
                raise CaptureGateError("RATE_STATE_INVALID") from exc
            elapsed = now - previous
            if elapsed < MIN_CAPTURE_INTERVAL_S:
                raise CaptureGateError(f"CAPTURE_RATE_LIMIT:elapsed_seconds={elapsed:.3f}")
        handle.seek(0, os.SEEK_END)
        handle.write(json.dumps({"started_epoch": now}) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def capture_proof(endpoint: str, output_path: Path, rate_state_path: Path,
                  gate_check: Callable[[], None], *, block_hash: Optional[str] = None,
                  timeout_s: float = 2.0, test_only: bool = False,
                  allow_ephemeral_loopback_test_port: bool = False) -> Dict[str, Any]:
    """Capture one proof attempt, fsync each raw pair, then call the validator."""
    output_path = Path(output_path)
    rate_state_path = Path(rate_state_path)
    if output_path.exists():
        raise CaptureGateError("OUTPUT_ALREADY_EXISTS_NO_OVERWRITE")
    if rate_state_path.is_symlink():
        raise CaptureGateError("RATE_STATE_SYMLINK_FORBIDDEN")
    if block_hash is not None and not re.fullmatch(r"0x[0-9a-fA-F]{64}", block_hash):
        raise CaptureGateError("SPECIFIED_BLOCK_HASH_INVALID")
    if not output_path.parent.is_dir():
        raise CaptureGateError("OUTPUT_PARENT_MISSING_NO_DIRECTORY_CREATION")
    client = RpcCaptureClient(endpoint, gate_check, timeout_s=timeout_s,
                              allow_ephemeral_loopback_test_port=allow_ephemeral_loopback_test_port,
                              test_only=test_only,
                              record_sink=lambda rec: _persist_record(output_path, rec))
    # First gate and the 60 s slot check happen before any network request.
    gate_check()
    _acquire_period_slot(rate_state_path)
    output_path.open("x", encoding="utf-8").close()
    capture_error: Optional[str] = None
    selected_hash: Optional[str] = None
    selected_number: Optional[int] = None
    try:
        chain_id_hex = client._call("eth_chainId", [])
        if not isinstance(chain_id_hex, str) or int(chain_id_hex, 16) != EXPECTED_CHAIN_ID:
            raise CaptureError(f"CHAIN_ID_MISMATCH:{chain_id_hex}")
        if block_hash is not None:
            header_by_hash = client._call("eth_getBlockByHash", [block_hash, False])
            if not isinstance(header_by_hash, dict) or str(header_by_hash.get("hash", "")).lower() != block_hash.lower():
                raise CaptureError("SPECIFIED_BLOCK_HEADER_HASH_MISMATCH")
        head = client._call("eth_getBlockByNumber", ["latest", False])
        if not isinstance(head, dict) or not isinstance(head.get("hash"), str) or not re.fullmatch(r"0x[0-9a-fA-F]{64}", head["hash"]):
            raise CaptureError("CURRENT_HEAD_HEADER_INVALID")
        selected_hash = str(head["hash"]).lower()
        selected_number = int(head["number"], 16) if isinstance(head.get("number"), str) else int(head["number"])
        if block_hash is not None and selected_hash != block_hash.lower():
            raise CaptureError("SPECIFIED_HASH_NOT_CURRENT_CANONICAL_HEAD")

        for method, params, address, pinned_hash in _getter_plan(selected_hash):
            client._call(method, params, address=address, block_hash=pinned_hash)
        proof = T009NativeProofValidator.validate_proof(CanonicalProofEvidenceInput(
            chain_id=EXPECTED_CHAIN_ID,
            canonical_block_hash=selected_hash,
            canonical_block_number=selected_number,
            raw_rpc_records=client.records,
            is_test_monkeypatch=test_only,
        ))
    except Exception as exc:
        capture_error = f"{type(exc).__name__}:{exc}"
        proof = T009NativeProofValidator.validate_proof(CanonicalProofEvidenceInput(
            chain_id=EXPECTED_CHAIN_ID if selected_hash else 0,
            canonical_block_hash=selected_hash or "",
            canonical_block_number=selected_number,
            raw_rpc_records=client.records,
            is_test_monkeypatch=test_only,
        ))
    return {
        "selected_block_hash": selected_hash,
        "selected_block_number": selected_number,
        "request_count": len(client.records),
        "capture_error": capture_error,
        "proof_verdict": proof.typed_verdict,
        "wrapper_identity_valid": proof.wrapper_identity_valid,
        "source_compilation_runtime_equivalence": proof.source_compilation_status,
        "raw_jsonl_path": str(output_path),
        "raw_jsonl_sha256": sha256_file(output_path),
        "proof_report": proof.assembled_verdict_narrative,
    }


def _cli(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--approval-manifest", type=Path)
    parser.add_argument("--approval-sha256")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--rate-state", type=Path)
    parser.add_argument("--rpc-url", default=RPC_URL)
    parser.add_argument("--block-hash")
    args = parser.parse_args(argv)
    if not args.approval_manifest or not args.approval_sha256 or not args.output or not args.rate_state:
        print(json.dumps({"status": "BLOCKED_ZERO_REQUESTS", "reason": "PARENT_ACCEPTANCE_OUTPUT_OR_RATE_STATE_MISSING", "request_count": 0}))
        return 2
    try:
        gate = NodeReadOnlyGate(args.approval_manifest, args.approval_sha256)
        gate.check()
        approval = json.loads(args.approval_manifest.read_text())
        run_dir = Path(approval["exact_run_dir"])
        for candidate in (args.output, args.rate_state):
            if candidate.resolve().parent != run_dir.resolve():
                raise CaptureGateError("OUTPUT_AND_RATE_STATE_MUST_STAY_IN_EXACT_RUN_DIR")
        result = capture_proof(args.rpc_url, args.output, args.rate_state, gate.check,
                               block_hash=args.block_hash)
        print(json.dumps({"status": "CAPTURE_COMPLETE", **result}, ensure_ascii=False))
        return 0 if result["capture_error"] is None else 1
    except Exception as exc:
        print(json.dumps({"status": "BLOCKED_ZERO_REQUESTS", "reason": f"{type(exc).__name__}:{exc}", "request_count": 0}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(_cli())
