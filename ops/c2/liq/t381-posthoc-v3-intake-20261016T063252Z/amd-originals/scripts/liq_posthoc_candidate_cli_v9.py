#!/usr/bin/env python3
"""T378 candidate-path CLI. Offline is the default; --rpc is read-only and loopback-only."""
from __future__ import annotations
import argparse
import datetime as dt
import hashlib
import http.client
import json
import os
import time
import uuid
from pathlib import Path, PurePosixPath
from typing import Any

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
import liq_posthoc_binding_v3_t378_final3 as binding

PINNED_T373_SUMMARY = "eadf5f6cc851ca1666c09cf0d31557a3b5df20487e0128fdf8c1699e8ea4a8c2"
PINNED_T373_SAMPLES = "59d42727cae068a28d842a08243d5ea7d5de1ffd2b30329a8ac489f467867b4a"
PINNED_T373_CASES = {
    "CASE_1_V3_V3": {
        "request": "e0508d22700163a5ed6bb3b12fc9eddd85c8ede23f660b35a8ee61376be60fc1",
        "response": "171fc974bad4b186ea8bf3ef906b537e8e26656a4930a4c5357ecedae49dd96d",
        "request_id": 12,
    },
    "CASE_2_V2_V3": {
        "request": "5a1d0fc9168b36056e8ed6143f4d3a74b6e6a6ff2c68c4b346251f376eda5641",
        "response": "246584a601af99aa69155f21202097e8c3bc6632e15f8c59f6aa06849eb75388",
        "request_id": 19,
    },
}
RPC_ENDPOINT = ("127.0.0.1", 8547)
RPC_METHODS = frozenset({
    "eth_chainId", "eth_syncing", "eth_blockNumber", "eth_getBlockByNumber",
    "eth_getBlockByHash", "eth_getBlockReceipts", "eth_getTransactionReceipt",
    "eth_getTransactionByHash", "eth_getCode", "eth_getStorageAt", "eth_getBalance",
    "eth_getTransactionCount", "eth_call", "eth_simulateV1", "debug_traceCall",
    "debug_traceTransaction",
})
MAX_LOGICAL = 128
MAX_RESPONSE = 16 * 1024 * 1024
MAX_TOTAL_BYTES = 64 * 1024 * 1024
PACER_PATH = Path("/data2/liq-m3-four-gates-20261016T003232Z/rpc_pacer.py")

class CliError(Exception):
    """Raised when a candidate or read-only RPC proof is incomplete."""

def sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()

def json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()

def write_new(path: Path, raw: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as out:
        out.write(raw)
        out.flush()

def assert_amd_limits() -> None:
    if os.getpriority(os.PRIO_PROCESS, 0) < 10:
        raise CliError("RPC_REQUIRES_NICE_10")
    status_path = Path("/proc") / str(os.getpid()) / "status"
    rss_kib = None
    for line in status_path.read_text(encoding="ascii").splitlines():
        if line.startswith("VmRSS:"):
            rss_kib = int(line.split()[1])
            break
    if rss_kib is None or rss_kib > 4 * 1024 * 1024:
        raise CliError("RPC_RSS_UNKNOWN_OR_OVER_4GIB")

def root_path(root: Path, relative: str) -> Path:
    rel = PurePosixPath(relative)
    if rel.is_absolute() or ".." in rel.parts or not relative:
        raise CliError("ARTIFACT_PATH_INVALID")
    path = root.joinpath(*rel.parts)
    if path.is_symlink() or root.resolve() not in path.resolve().parents:
        raise CliError("ARTIFACT_PATH_INVALID")
    return path

def add_artifact(manifest: dict[str, Any], root: Path, relative: str) -> None:
    path = root_path(root, relative)
    raw = path.read_bytes()
    entries = manifest.setdefault("artifacts", [])
    for entry in entries:
        if entry.get("path") == relative:
            if entry.get("bytes") != len(raw) or entry.get("sha256") != sha256(raw):
                raise CliError("ARTIFACT_MANIFEST_CONFLICT")
            return
    entries.append({"path": relative, "bytes": len(raw), "sha256": sha256(raw)})

def read_json(reader: binding.ArtifactReader, path: str) -> Any:
    return json.loads(reader.read(path))

def source_binding(candidate: dict[str, Any], reader: binding.ArtifactReader) -> dict[str, Any]:
    result: dict[str, Any] = {"status": "UNKNOWN", "reasons": []}
    case_id = candidate.get("case_id")
    pinned = PINNED_T373_CASES.get(case_id)
    if pinned is None:
        result["reasons"].append("SOURCE_CASE_NOT_PINNED")
        return result
    try:
        source_raw = reader.read(candidate["source_path"])
        sample_raw = reader.read(candidate["sample_manifest_path"])
        request_raw = reader.read(candidate["request_path"])
        response_raw = reader.read(candidate["response_path"])
        summary = json.loads(source_raw)
        samples = json.loads(sample_raw)
        request = json.loads(request_raw)
        response = json.loads(response_raw)
    except (KeyError, ValueError, OSError, json.JSONDecodeError) as exc:
        result["reasons"].append("SOURCE_ARTIFACT_UNAVAILABLE:" + type(exc).__name__)
        return result
    checks = {
        "summary_sha256": sha256(source_raw) == PINNED_T373_SUMMARY,
        "sample_manifest_sha256": sha256(sample_raw) == PINNED_T373_SAMPLES,
        "request_sha256": sha256(request_raw) == pinned["request"],
        "response_sha256": sha256(response_raw) == pinned["response"],
        "request_method": request.get("method") == "eth_simulateV1",
        "request_id": request.get("id") == pinned["request_id"],
        "response_id": response.get("id") == pinned["request_id"],
        "response_jsonrpc": response.get("jsonrpc") == "2.0",
        "response_no_error": "error" not in response,
    }
    rows = [x for x in summary.get("detailed_results", []) if x.get("case_id") == case_id]
    if len(rows) != 1:
        checks["source_case_unique"] = False
        source_row = {}
    else:
        checks["source_case_unique"] = True
        source_row = rows[0]
    decoded = None
    try:
        decoded = binding.decode_execute_arb_n(candidate.get("calldata"))
    except (ValueError, TypeError):
        decoded = None
    if decoded is None:
        checks["calldata_decode"] = False
    else:
        checks["source_amount"] = source_row.get("amount_in") == decoded.get("amount_in") == candidate.get("amount_in")
        checks["source_calldata_sha256"] = source_row.get("calldata_sha256") == sha256(bytes.fromhex(candidate["calldata"][2:]))
        route = [str(source_row.get("token_in", "")).lower(),
                 str(source_row.get("token_intermediate", "")).lower(),
                 str(source_row.get("token_in", "")).lower()]
        checks["source_route"] = [str(x).lower() for x in candidate.get("route_tokens", [])] == route == decoded.get("route_tokens")
        checks["source_block"] = source_row.get("state_block") == candidate.get("state_block_number")
        checks["target_block"] = source_row.get("target_block") == candidate.get("block_number")
        checks["source_block_hash"] = str(source_row.get("state_block_hash", "")).lower() == str(candidate.get("source_block_hash", "")).lower()
    check_calls = request.get("params", [])
    sim_body = check_calls[0] if check_calls and isinstance(check_calls[0], dict) else {}
    state_groups = sim_body.get("blockStateCalls", [])
    call_list = state_groups[0].get("calls", []) if state_groups and isinstance(state_groups[0], dict) else []
    matches = [i for i, call in enumerate(call_list) if isinstance(call, dict)
               and str(call.get("to", "")).lower() == binding.EXECUTOR_ADDRESS
               and str(call.get("data", "")).lower() == str(candidate.get("calldata", "")).lower()]
    checks["candidate_call_unique"] = len(matches) == 1
    checks["candidate_call_index"] = len(matches) == 1 and matches[0] == candidate.get("call_index")
    checks["candidate_call_object"] = len(matches) == 1 and call_list[matches[0]] == candidate.get("call")
    overrides = state_groups[0].get("stateOverrides", {}) if state_groups and isinstance(state_groups[0], dict) else {}
    exec_overrides = [v for k, v in overrides.items() if str(k).lower() == binding.EXECUTOR_ADDRESS]
    checks["executor_override_unique"] = len(exec_overrides) == 1
    if exec_overrides:
        code = exec_overrides[0].get("code")
        try:
            checks["runtime_sha256"] = sha256(bytes.fromhex(code[2:])) == binding.EXPECTED_RUNTIME_SHA256
        except (TypeError, ValueError):
            checks["runtime_sha256"] = False
        checks["override_only_executor"] = len(overrides) == 1
    else:
        checks["runtime_sha256"] = False
        checks["override_only_executor"] = False
    expected = {
        "request_sha256": pinned["request"],
        "response_sha256": pinned["response"],
    }
    result.update({"checks": checks, "expected_raw_sha256": expected, "actual_raw_sha256": {
        "request": sha256(request_raw), "response": sha256(response_raw),
        "source": sha256(source_raw), "sample_manifest": sha256(sample_raw),
    }})
    result["reasons"] = [key.upper() + "_MISMATCH" for key, value in checks.items() if value is not True]
    result["status"] = "BOUND_DIAGNOSTIC_SOURCE" if not result["reasons"] else "UNKNOWN"
    return result

class RpcClient:
    def __init__(self, root: Path, run_dir: Path):
        if not PACER_PATH.is_file():
            raise CliError("SHARED_PACER_MISSING")
        import importlib.util
        spec = importlib.util.spec_from_file_location("t378_rpc_pacer", PACER_PATH)
        if spec is None or spec.loader is None:
            raise CliError("SHARED_PACER_IMPORT_FAILED")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        if not callable(getattr(module, "claim", None)):
            raise CliError("SHARED_PACER_CLAIM_MISSING")
        self.claim = module.claim
        if root.resolve() != Path("/data2/liq-t378-luna-20261016T055950Z").resolve():
            raise CliError("RPC_ROOT_MUST_BE_TASK_AMDROOT")
        self.root = root
        self.run_dir = run_dir
        self.request_dir = run_dir / "rpc"
        self.request_dir.mkdir(parents=True, exist_ok=False)
        self.ledger_path = root / "rpc" / "task-usage.jsonl"
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.ledger_path.exists():
            with self.ledger_path.open("xb") as empty_ledger:
                empty_ledger.flush()
        self.logical = 0
        self.total_bytes = 0
        for line in self.ledger_path.read_bytes().splitlines():
            if not line:
                continue
            row = json.loads(line)
            self.logical += int(row.get("logical_counted", 0))
            self.total_bytes += int(row.get("req_bytes", 0)) + int(row.get("resp_bytes", 0))
        self.sequence = self.logical

    def _append_ledger(self, row: dict[str, Any]) -> None:
        with self.ledger_path.open("ab") as out:
            out.write(json_bytes(row))
            out.flush()

    def call(self, method: str, params: list[Any]) -> dict[str, Any]:
        if method not in RPC_METHODS:
            raise CliError("RPC_METHOD_NOT_ALLOWLISTED")
        self.logical += 1
        rpc_id = self.logical
        request = {"jsonrpc": "2.0", "id": rpc_id, "method": method, "params": params}
        request_raw = json_bytes(request)
        req_sha = sha256(request_raw)
        created = dt.datetime.now(dt.timezone.utc).isoformat()
        mono = time.monotonic()
        base_name = f"{self.run_dir.name}-{rpc_id:04d}-{req_sha[:12]}"
        request_rel = (self.request_dir / (base_name + "-req.json")).relative_to(self.root).as_posix()
        response_rel = (self.request_dir / (base_name + "-resp.json")).relative_to(self.root).as_posix()
        record = {"logical_counted": 1, "id": rpc_id, "method": method, "params": params,
                  "utc": created, "mono": mono, "request_sha256": req_sha,
                  "request_path": request_rel, "response_path": response_rel,
                  "req_bytes": len(request_raw), "resp_bytes": 0, "status": "PENDING"}
        if self.logical > MAX_LOGICAL:
            record["status"] = "UNKNOWN_BUDGET_LOGICAL_LIMIT"
            self._append_ledger(record)
            raise CliError("RPC_LOGICAL_BUDGET_EXCEEDED")
        if self.total_bytes + len(request_raw) > MAX_TOTAL_BYTES:
            record["status"] = "UNKNOWN_BUDGET_BYTE_LIMIT"
            self._append_ledger(record)
            raise CliError("RPC_TOTAL_BYTE_BUDGET_EXCEEDED")
        write_new(self.root / request_rel, request_raw)
        self.total_bytes += len(request_raw)
        try:
            assert_amd_limits()
            self.claim("T378")
            conn = http.client.HTTPConnection(RPC_ENDPOINT[0], RPC_ENDPOINT[1], timeout=20)
            conn.request("POST", "/", body=request_raw, headers={"Content-Type": "application/json"})
            response = conn.getresponse()
            content_length = response.getheader("Content-Length")
            if content_length is not None and int(content_length) > MAX_RESPONSE:
                response_raw = response.read(MAX_RESPONSE + 1)
                conn.close()
                write_new(self.root / response_rel, response_raw)
                self.total_bytes += len(response_raw)
                record.update({"resp_bytes": len(response_raw), "response_sha256": sha256(response_raw),
                               "status": "UNKNOWN_RESPONSE_TOO_LARGE", "http_status": response.status})
                self._append_ledger(record)
                raise CliError("RPC_RESPONSE_TOO_LARGE")
            response_raw = response.read(MAX_RESPONSE + 1)
            conn.close()
            write_new(self.root / response_rel, response_raw)
            self.total_bytes += len(response_raw)
            record.update({"resp_bytes": len(response_raw), "response_sha256": sha256(response_raw),
                           "http_status": response.status})
            if len(response_raw) > MAX_RESPONSE:
                record["status"] = "UNKNOWN_RESPONSE_TOO_LARGE"
                self._append_ledger(record)
                raise CliError("RPC_RESPONSE_TOO_LARGE")
            if self.total_bytes > MAX_TOTAL_BYTES:
                record["status"] = "UNKNOWN_BUDGET_BYTE_LIMIT"
                self._append_ledger(record)
                raise CliError("RPC_TOTAL_BYTE_BUDGET_EXCEEDED")
            if 300 <= response.status < 400 or response.getheader("Location") is not None:
                record["status"] = "UNKNOWN_REDIRECT_REJECTED"
                self._append_ledger(record)
                raise CliError("RPC_REDIRECT_REJECTED")
            if response.status != 200:
                record["status"] = "UNKNOWN_HTTP_STATUS"
                self._append_ledger(record)
                raise CliError("RPC_HTTP_STATUS_UNKNOWN")
            try:
                payload = json.loads(response_raw)
            except json.JSONDecodeError as exc:
                record["status"] = "UNKNOWN_RESPONSE_JSON"
                self._append_ledger(record)
                raise CliError("RPC_RESPONSE_JSON_UNKNOWN") from exc
            if not isinstance(payload, dict) or payload.get("id") != rpc_id or payload.get("jsonrpc") != "2.0":
                record["status"] = "UNKNOWN_RPC_ID_OR_ENVELOPE"
                self._append_ledger(record)
                raise CliError("RPC_ID_OR_ENVELOPE_UNKNOWN")
            if "error" in payload:
                record["status"] = "UNKNOWN_RPC_ERROR"
                self._append_ledger(record)
                raise CliError("RPC_ERROR_UNKNOWN")
            if ("result" not in payload or payload["result"] is None or payload["result"] == ""
                    or payload["result"] == [] or payload["result"] == {}):
                record["status"] = "UNKNOWN_EMPTY_RESULT"
                self._append_ledger(record)
                raise CliError("RPC_EMPTY_RESULT_UNKNOWN")
            record["status"] = "RESULT"
            self._append_ledger(record)
            return {"result": payload["result"], "request_path": request_rel, "response_path": response_rel,
                    "request_sha256": req_sha, "response_sha256": sha256(response_raw), "id": rpc_id,
                    "params": params, "raw_request": request_raw, "raw_response": response_raw}
        except CliError:
            raise
        except Exception as exc:
            record["status"] = "UNKNOWN_TRANSPORT:" + type(exc).__name__
            self._append_ledger(record)
            raise CliError("RPC_TRANSPORT_UNKNOWN:" + type(exc).__name__) from exc

def health_cycle(client: RpcClient) -> dict[str, Any]:
    checks: dict[str, Any] = {}
    try:
        checks["chain_id"] = client.call("eth_chainId", [])["result"]
    except CliError as exc:
        checks["chain_id_error"] = str(exc)
    try:
        checks["syncing"] = client.call("eth_syncing", [])["result"]
    except CliError as exc:
        checks["syncing_error"] = str(exc)
    try:
        checks["head"] = client.call("eth_blockNumber", [])["result"]
    except CliError as exc:
        checks["head_error"] = str(exc)
    try:
        item = client.call("eth_getBlockByNumber", ["latest", False])["result"]
        checks["header"] = item
    except CliError as exc:
        checks["header_error"] = str(exc)
    try:
        head = int(checks["head"], 16)
        header = checks["header"]
        timestamp = int(header["timestamp"], 16)
        age = (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromtimestamp(timestamp, dt.timezone.utc)).total_seconds()
        checks["head_number_matches"] = int(header["number"], 16) == head
        checks["head_age_seconds"] = age
    except (KeyError, TypeError, ValueError, OverflowError):
        checks["head_age_seconds"] = None
    checks["healthy"] = (
        checks.get("chain_id") == "0x1237" and checks.get("syncing") is False
        and checks.get("head_number_matches") is True
        and isinstance(checks.get("head_age_seconds"), (int, float))
        and 0 <= checks["head_age_seconds"] <= 30
    )
    return checks

def wait_for_health(client: RpcClient) -> list[dict[str, Any]]:
    started = time.monotonic()
    consecutive = 0
    cycles: list[dict[str, Any]] = []
    while time.monotonic() - started <= 900:
        cycle = health_cycle(client)
        cycles.append(cycle)
        consecutive = consecutive + 1 if cycle["healthy"] else 0
        if consecutive >= 2:
            return cycles
        time.sleep(60)
    raise CliError("RPC_HEALTH_UNAVAILABLE_OVER_15_MINUTES")

def rpc_candidate(candidate: dict[str, Any], reader: binding.ArtifactReader, manifest: dict[str, Any],
                  root: Path, client: RpcClient) -> tuple[dict[str, Any], dict[str, Any]]:
    if candidate.get("diagnostic") is not True:
        raise CliError("RPC_REQUIRES_EXPLICIT_DIAGNOSTIC_OR_NATURAL_CANDIDATE")
    source_request = read_json(reader, candidate["request_path"])
    body = source_request.get("params", [])[0]
    groups = body.get("blockStateCalls", []) if isinstance(body, dict) else []
    if len(groups) != 1 or not isinstance(groups[0], dict):
        raise CliError("RPC_SOURCE_STATE_OVERRIDE_UNKNOWN")
    source_overrides = groups[0].get("stateOverrides", {})
    if set(str(k).lower() for k in source_overrides) != {binding.EXECUTOR_ADDRESS}:
        raise CliError("RPC_OVERRIDE_SCOPE_REJECTED")
    override = next((v for k, v in source_overrides.items() if str(k).lower() == binding.EXECUTOR_ADDRESS), None)
    if not isinstance(override, dict):
        raise CliError("RPC_EXECUTOR_OVERRIDE_UNKNOWN")
    code = override.get("code")
    if not isinstance(code, str) or sha256(bytes.fromhex(code[2:])) != binding.EXPECTED_RUNTIME_SHA256:
        raise CliError("RPC_RUNTIME_SHA_UNKNOWN")
    state_n = int(candidate["state_block_number"])
    target_n = int(candidate["block_number"])
    before = client.call("eth_getBlockByNumber", [hex(target_n), False])
    header = before["result"]
    if int(header.get("number", "0x0"), 16) != target_n:
        raise CliError("RPC_FIXED_HEADER_NUMBER_UNKNOWN")
    if str(header.get("parentHash", "")).lower() != str(candidate.get("source_block_hash", "")).lower():
        raise CliError("RPC_SOURCE_PARENT_HASH_MISMATCH")
    call = candidate["call"]
    sim_body = {
        "blockStateCalls": [{"stateOverrides": source_overrides, "calls": [call]}],
        "blockOverrides": {
            "number": header["number"], "timestamp": header["timestamp"],
            "baseFeePerGas": header["baseFeePerGas"],
        },
    }
    simulation = client.call("eth_simulateV1", [sim_body, hex(state_n)])
    after = client.call("eth_getBlockByNumber", [hex(target_n), False])
    after_header = after["result"]
    result_candidate = dict(candidate)
    result_candidate.update({
        "call_index": 0,
        "block_hash": header.get("hash"),
        "parent_hash": header.get("parentHash"),
        "prefix_index": len(header.get("transactions", [])),
        "block_request_path": before["request_path"],
        "block_response_path": before["response_path"],
        "block_before_path": before["response_path"],
        "block_after_path": after["response_path"],
        "request_path": simulation["request_path"],
        "response_path": simulation["response_path"],
        "request_sha256": simulation["request_sha256"],
        "response_sha256": simulation["response_sha256"],
        "expected_request_id": simulation["id"],
    })
    canonical = {
        "before": {"number": header.get("number"), "hash": header.get("hash"), "parent_hash": header.get("parentHash")},
        "after": {"number": after_header.get("number"), "hash": after_header.get("hash"), "parent_hash": after_header.get("parentHash")},
        "same_hash": str(header.get("hash", "")).lower() == str(after_header.get("hash", "")).lower(),
        "state_block": state_n, "target_block": target_n,
    }
    if not canonical["same_hash"]:
        raise CliError("RPC_FIXED_BLOCK_REORG_OR_CANONICAL_CHANGE")
    for relative in (before["request_path"], before["response_path"], simulation["request_path"],
                     simulation["response_path"], after["request_path"], after["response_path"]):
        add_artifact(manifest, root, relative)
    return result_candidate, canonical

def validate_rows(root: Path, manifest: dict[str, Any], candidate_path: str,
                  out_dir: Path, rpc_mode: bool) -> dict[str, Any]:
    if rpc_mode and root.resolve() != Path("/data2/liq-t378-luna-20261016T055950Z").resolve():
        raise CliError("RPC_ROOT_MUST_BE_TASK_AMDROOT")
    reader = binding.ArtifactReader(root, manifest)
    candidates_raw = reader.read(candidate_path)
    raw_sha = sha256(candidates_raw)
    rows = []
    rpc_summary: dict[str, Any] = {"enabled": rpc_mode, "health_cycles": [], "http_requests": 0}
    client = None
    if rpc_mode:
        client = RpcClient(root, out_dir)
        rpc_summary["health_cycles"] = wait_for_health(client)
    for line_number, line in enumerate(candidates_raw.splitlines(), 1):
        if not line.strip():
            continue
        row = json.loads(line)
        candidate = row.get("candidate_payload") if isinstance(row, dict) else None
        refs = row.get("raw_refs") if isinstance(row, dict) else None
        if not isinstance(candidate, dict) or not isinstance(refs, dict):
            rows.append({"line": line_number, "status": "UNKNOWN", "reasons": ["CANDIDATE_ROW_SCHEMA_UNKNOWN"]})
            continue
        candidate = dict(candidate)
        candidate["request_path"] = refs.get("request_path", candidate.get("request_path"))
        candidate["response_path"] = refs.get("response_path", candidate.get("response_path"))
        candidate["source_path"] = refs.get("source_path", candidate.get("source_path"))
        candidate["sample_manifest_path"] = refs.get("sample_manifest_path", candidate.get("sample_manifest_path"))
        source_check = source_binding(candidate, reader)
        canonical = None
        if rpc_mode and client is not None:
            candidate, canonical = rpc_candidate(candidate, reader, manifest, root, client)
            reader = binding.ArtifactReader(root, manifest)
        entry = dict(refs)
        entry["request_path"] = candidate["request_path"]
        entry["response_path"] = candidate["response_path"]
        entry["source_path"] = candidate["source_path"]
        result = binding.validate_cached_entry(entry, candidate, reader)
        blockers = list(result.get("reasons", []))
        missing = [name for name in binding.NATURAL_CANDIDATE_FIELDS if candidate.get(name) is None]
        for name in ("trigger_id", "trigger_index", "caller", "runtime_sha256", "route_tokens",
                     "amount_in", "local_quote_ref", "system_semantics_manifest_path"):
            if candidate.get(name) is None and name not in missing:
                missing.append(name)
        if missing:
            blockers.append("NATURAL_CANDIDATE_REQUIRED_FIELDS_UNKNOWN:" + ",".join(sorted(missing)))
        if source_check["status"] != "BOUND_DIAGNOSTIC_SOURCE":
            blockers.extend(source_check["reasons"])
        expected_id = candidate.get("expected_request_id")
        if expected_id is not None:
            try:
                request = read_json(reader, candidate["request_path"])
                response = read_json(reader, candidate["response_path"])
                if request.get("id") != expected_id or response.get("id") != expected_id:
                    blockers.append("CANDIDATE_EXPECTED_RPC_ID_MISMATCH")
            except (KeyError, ValueError, OSError, json.JSONDecodeError):
                blockers.append("CANDIDATE_EXPECTED_RPC_ID_UNKNOWN")
        unique = list(dict.fromkeys(blockers))
        rows.append({
            "line": line_number,
            "case_id": candidate.get("case_id"),
            "state_semantics": candidate.get("state_semantics"),
            "diagnostic": candidate.get("diagnostic") is True,
            "raw_candidate_file_sha256": raw_sha,
            "source_binding": source_check,
            "strict_binding": result,
            "canonical_fixed_block": canonical,
            "status": "UNKNOWN" if unique else result.get("status", "UNKNOWN"),
            "reasons": unique,
            "event": result.get("event_decode"),
            "gross_profit_wei": result.get("exact_profit"),
            "gas_used": result.get("gas_used"),
            "gas_fee_status": result.get("gas_fee_status", "UNKNOWN"),
            "gas_fee_wei": result.get("gas_fee_wei"),
            "net_profit_wei": result.get("net_profit_wei"),
            "production_admission": "NOT_REQUESTED",
        })
    if client is not None:
        rpc_summary["http_requests"] = client.logical
        rpc_summary["logical_limit"] = MAX_LOGICAL
        rpc_summary["total_bytes"] = client.total_bytes
        rpc_summary["total_bytes_limit"] = MAX_TOTAL_BYTES
    return {"schema": "t378.posthoc.candidate.cli.v1", "candidate_file": candidate_path,
            "candidate_file_sha256": raw_sha, "rpc": rpc_summary, "results": rows}

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--candidates", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--rpc", action="store_true")
    args = parser.parse_args()
    root = args.root.resolve()
    manifest_raw = args.manifest.read_bytes()
    if root not in args.manifest.resolve().parents:
        raise SystemExit("MANIFEST_OUTSIDE_TASK_ROOT")
    if sha256(manifest_raw) != args.manifest_sha256:
        raise SystemExit("MANIFEST_SHA256_ANCHOR_MISMATCH")
    manifest = json.loads(manifest_raw)
    if manifest.get("candidates_path") != args.candidates:
        raise SystemExit("CANDIDATE_PATH_NOT_PINNED_BY_MANIFEST")
    out_rel = PurePosixPath(args.out_dir)
    if out_rel.is_absolute() or ".." in out_rel.parts:
        raise SystemExit("OUTPUT_PATH_INVALID")
    out_dir = root.joinpath(*out_rel.parts)
    out_dir.mkdir(parents=True, exist_ok=False)
    try:
        report = validate_rows(root, manifest, args.candidates, out_dir, args.rpc)
        cli_rc = 0
    except CliError as exc:
        report = {"schema": "t378.posthoc.candidate.cli.v1", "status": "UNKNOWN",
                  "reasons": [str(exc)], "rpc": {"enabled": args.rpc, "http_requests": "UNKNOWN"},
                  "results": []}
        cli_rc = 2
    report_raw = json_bytes(report)
    write_new(out_dir / "report.json", report_raw)
    output = {"out": out_rel.as_posix() + "/report.json", "report_sha256": sha256(report_raw),
              "candidate_n": len(report.get("results", [])), "statuses": [x.get("status") for x in report.get("results", [])],
              "http_requests": report.get("rpc", {}).get("http_requests", "UNKNOWN"), "status": report.get("status", "RESULT")}
    print(json.dumps(output, sort_keys=True))
    return cli_rc

if __name__ == "__main__":
    raise SystemExit(main())
