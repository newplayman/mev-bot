#!/usr/bin/env python3
"""Sanitize and type-check one already-saved T009 raw JSONL capture offline.

This reader never opens a network connection and never prints raw RPC results.
It requires a parent-accepted binding manifest, then verifies the exact path,
size, and SHA256 before and after reading. Code bytes are represented only by byte length,
SHA256, and (when available) Ethereum Keccak-256.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    from tools.chain_census import t009_native_proof_validator as validator
except ImportError:  # direct script invocation from repository checkout
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from tools.chain_census import t009_native_proof_validator as validator


MAX_OUTPUT_BYTES = 16_384
MAX_RAW_BYTES = 1_000_000
ALLOWED_METHODS = {
    "eth_chainId", "eth_getBlockByNumber", "eth_getBlockByHash", "eth_getCode",
    "eth_getStorageAt", "eth_getBalance", "eth_call",
}


class RawReaderError(ValueError):
    pass


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _hex_bytes(value: Any) -> Optional[bytes]:
    if not isinstance(value, str) or not re.fullmatch(r"0x(?:[0-9a-fA-F]{2})*", value):
        return None
    try:
        return bytes.fromhex(value[2:])
    except ValueError:
        return None


def _error_summary(response: Any, transport_error: Any) -> Optional[Dict[str, Any]]:
    if transport_error:
        return {"kind": "transport", "type": str(transport_error).split(":", 1)[0][:80]}
    if isinstance(response, dict) and isinstance(response.get("error"), dict):
        error = response["error"]
        message = error.get("message")
        return {
            "kind": "rpc",
            "code": error.get("code") if isinstance(error.get("code"), (int, str)) else None,
            "message_length": len(message) if isinstance(message, str) else None,
            "message_sha256": hashlib.sha256(message.encode("utf-8")).hexdigest() if isinstance(message, str) else None,
        }
    if not isinstance(response, dict):
        return {"kind": "response_not_object"}
    if "result" not in response:
        return {"kind": "result_missing"}
    return None


def _safe_params(method: Any, params: Any) -> Dict[str, Any]:
    if not isinstance(params, list):
        return {"shape": "invalid"}
    out: Dict[str, Any] = {"count": len(params)}
    if method == "eth_chainId":
        out["values"] = params if len(params) <= 2 else "omitted"
    elif method in {"eth_getBlockByNumber", "eth_getBlockByHash"}:
        out["values"] = params[:2]
    elif method == "eth_getCode":
        out["address"] = params[0] if params else None
        out["block_tag"] = params[1] if len(params) > 1 else None
    elif method == "eth_getStorageAt":
        out["address"] = params[0] if params else None
        out["slot"] = params[1] if len(params) > 1 else None
        out["block_tag"] = params[2] if len(params) > 2 else None
    elif method == "eth_getBalance":
        out["address"] = params[0] if params else None
        out["block_tag"] = params[1] if len(params) > 1 else None
    elif method == "eth_call":
        call = params[0] if params and isinstance(params[0], dict) else {}
        data = call.get("data")
        out["to"] = call.get("to")
        out["selector"] = data[:10] if isinstance(data, str) and re.fullmatch(r"0x[0-9a-fA-F]*", data) else None
        out["data_hex_chars"] = len(data) if isinstance(data, str) else None
        out["block_tag"] = params[1] if len(params) > 1 else None
    return out


def _result_shape(method: Any, result: Any) -> Dict[str, Any]:
    shape: Dict[str, Any] = {"type": type(result).__name__}
    if isinstance(result, str):
        shape["hex"] = bool(re.fullmatch(r"0x[0-9a-fA-F]*", result))
        shape["hex_chars"] = len(result) if shape["hex"] else None
    elif isinstance(result, dict) and method in {"eth_getBlockByNumber", "eth_getBlockByHash"}:
        shape["keys"] = sorted(str(k) for k in result.keys())[:32]
    elif result is not None and not isinstance(result, (int, float, bool, list, dict)):
        shape["repr_type_only"] = True
    return shape


def _decode_abi_string(value: Any) -> Optional[str]:
    if not isinstance(value, str) or not re.fullmatch(r"0x[0-9a-fA-F]{128,}", value):
        return None
    try:
        raw = bytes.fromhex(value[2:])
        offset = int.from_bytes(raw[:32], "big")
        if offset + 32 > len(raw):
            return None
        size = int.from_bytes(raw[offset:offset + 32], "big")
        if offset + 32 + size > len(raw):
            return None
        return raw[offset + 32:offset + 32 + size].decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return None


def _address_for_record(record: Dict[str, Any]) -> Optional[str]:
    address = record.get("address")
    if isinstance(address, str):
        return address.lower()
    params = record.get("params")
    method = record.get("method")
    if not isinstance(params, list):
        return None
    if method in {"eth_getCode", "eth_getStorageAt", "eth_getBalance"} and params and isinstance(params[0], str):
        return params[0].lower()
    if method == "eth_call" and params and isinstance(params[0], dict):
        value = params[0].get("to")
        return value.lower() if isinstance(value, str) else None
    return None


def summarize_capture(raw_path: Path, expected_sha256: str, expected_size: int) -> Dict[str, Any]:
    """Read one exact raw file, returning no raw result bodies or bytecode."""
    raw_path = Path(raw_path)
    if raw_path.is_symlink() or not raw_path.is_file():
        raise RawReaderError("RAW_PATH_MISSING_OR_SYMLINK")
    before = raw_path.stat()
    if before.st_size != expected_size or before.st_size > MAX_RAW_BYTES:
        raise RawReaderError(f"RAW_SIZE_MISMATCH_OR_LIMIT:size={before.st_size}")
    digest_before = _sha256(raw_path)
    if digest_before.lower() != expected_sha256.lower():
        raise RawReaderError("RAW_SHA256_MISMATCH_BEFORE_READ")

    records: List[Dict[str, Any]] = []
    with raw_path.open("rb") as handle:
        for index, line in enumerate(handle, 1):
            if len(line) > MAX_RAW_BYTES:
                raise RawReaderError(f"RAW_LINE_TOO_LARGE:index={index}")
            try:
                item = json.loads(line)
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                raise RawReaderError(f"RAW_JSONL_INVALID:index={index}:{type(exc).__name__}") from exc
            if not isinstance(item, dict):
                raise RawReaderError(f"RAW_RECORD_NOT_OBJECT:index={index}")
            records.append(item)

    after = raw_path.stat()
    digest_after = _sha256(raw_path)
    if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
        raise RawReaderError("RAW_FILE_CHANGED_DURING_READ")
    if digest_after != digest_before or digest_after.lower() != expected_sha256.lower():
        raise RawReaderError("RAW_SHA256_CHANGED_DURING_READ")

    selected_hash: Optional[str] = None
    selected_number: Optional[int] = None
    head = next((r for r in records if r.get("method") == "eth_getBlockByNumber"), None)
    if isinstance(head, dict) and isinstance(head.get("result"), dict):
        selected_hash = str(head["result"].get("hash", "")).lower() or None
        number = head["result"].get("number")
        try:
            selected_number = int(number, 16) if isinstance(number, str) else (int(number) if number is not None else None)
        except (ValueError, TypeError):
            selected_number = None

    summaries: List[Dict[str, Any]] = []
    allowlist_bad = []
    for index, record in enumerate(records, 1):
        method = record.get("method")
        if method not in ALLOWED_METHODS:
            allowlist_bad.append(index)
        request = record.get("request") if isinstance(record.get("request"), dict) else {}
        response = record.get("response") if isinstance(record.get("response"), dict) else None
        request_id = record.get("request_id", request.get("id"))
        response_id = record.get("response_id", response.get("id") if response else None)
        result = record.get("result")
        item: Dict[str, Any] = {
            "record": index,
            "method": method,
            "address": _address_for_record(record),
            "request_id": request_id,
            "response_id": response_id,
            "id_match": request_id == response_id and request.get("id") == response_id,
            "params": _safe_params(method, record.get("params")),
            "block_hash": record.get("block_hash") or None,
            "request_utc": record.get("request_started_utc"),
            "response_utc": record.get("response_received_utc"),
            "test_only": record.get("test_only") is True,
            "result": _result_shape(method, result),
            "error": _error_summary(response, record.get("transport_error")),
        }
        if method == "eth_getCode":
            code_bytes = _hex_bytes(result)
            queried_address = _address_for_record(record)
            if queried_address == validator.EXPECTED_PROXY_ADDRESS:
                expected_address, expected_hash = validator.EXPECTED_PROXY_ADDRESS, validator.EXPECTED_PROXY_CODEHASH
            elif queried_address == validator.EXPECTED_IMPL_ADDRESS:
                expected_address, expected_hash = validator.EXPECTED_IMPL_ADDRESS, validator.EXPECTED_IMPL_CODEHASH
            else:
                expected_address, expected_hash = None, None
            actual_keccak = validator._keccak_hex(result)
            backend_name = validator.keccak_backend_name()
            if expected_address is None:
                binding_error = "RPC_GETCODE_ADDRESS_NOT_PRE_REGISTERED"
            else:
                _bound_record, binding_error = validator._record_index(
                    records, "eth_getCode", expected_address, None, selected_hash or ""
                )
            if binding_error:
                cause = "RPC_BINDING_INVALID:" + binding_error
            elif not isinstance(result, str):
                cause = "CODE_RESULT_MISSING_OR_NON_STRING"
            elif code_bytes is None:
                cause = "CODE_RESULT_NON_HEX_OR_ODD_LENGTH"
            elif backend_name == "unavailable":
                cause = "KECCAK_BACKEND_UNAVAILABLE"
            else:
                cause = "CODEHASH_COMPUTED_MATCH" if actual_keccak == expected_hash else "CODEHASH_COMPUTED_MISMATCH"
            item["code_identity"] = {
                "queried_address": queried_address,
                "expected_address_source": "pre-registered validator constant",
                "expected_codehash": expected_hash,
                "code_hex_valid": code_bytes is not None,
                "code_bytes_length": len(code_bytes) if code_bytes is not None else None,
                "code_bytes_sha256": hashlib.sha256(code_bytes).hexdigest() if code_bytes is not None else None,
                "keccak_backend": backend_name,
                "keccak_backend_available": backend_name != "unavailable",
                "actual_keccak256": actual_keccak,
                "expected_address_match": queried_address == expected_address,
                "cause": cause,
            }
        summaries.append(item)

    chain = next((r.get("result") for r in records if r.get("method") == "eth_chainId"), None)
    try:
        chain_id = int(chain, 16) if isinstance(chain, str) else 0
    except ValueError:
        chain_id = 0
    evidence = validator.CanonicalProofEvidenceInput(
        chain_id=chain_id,
        canonical_block_hash=selected_hash or "",
        canonical_block_number=selected_number,
        raw_rpc_records=records,
        is_test_monkeypatch=any(r.get("test_only") is True for r in records),
    )
    report = validator.T009NativeProofValidator.validate_proof(evidence)

    slot_record = next((r for r in records if r.get("method") == "eth_getStorageAt"), None)
    slot_value = slot_record.get("result") if slot_record else None
    slot_address = None
    if isinstance(slot_value, str) and re.fullmatch(r"0x[0-9a-fA-F]{64}", slot_value):
        slot_address = "0x" + slot_value[-40:].lower()
    name_record = next((r for r in records if r.get("method") == "eth_call"
                        and isinstance(r.get("params"), list) and len(r["params"]) > 0
                        and isinstance(r["params"][0], dict)
                        and isinstance(r["params"][0].get("data"), str)
                        and r["params"][0]["data"].lower() == validator.SELECTORS["name"]), None)
    name_value = _decode_abi_string(name_record.get("result")) if name_record else None

    summary: Dict[str, Any] = {
        "reader_status": "READ_COMPLETE",
        "network_requests": 0,
        "raw_path": str(raw_path),
        "raw_size_bytes": after.st_size,
        "raw_sha256_before": digest_before,
        "raw_sha256_after": digest_after,
        "raw_changed_during_read": False,
        "record_count": len(records),
        "unexpected_method_record_indices": allowlist_bad,
        "selected_block_hash": selected_hash,
        "selected_block_number": selected_number,
        "validator_typed_verdict": report.typed_verdict,
        "validator_reasons": report.verdict_metrics.get("rejection_reasons", []),
        "keccak_backend": validator.keccak_backend_name(),
        "keccak_backend_available": validator.keccak_backend_name() != "unavailable",
        "eip1967_slot_address": slot_address,
        "pre_registered_implementation_address": validator.EXPECTED_IMPL_ADDRESS,
        "slot_matches_pre_registered_address": slot_address == validator.EXPECTED_IMPL_ADDRESS,
        "implementation_code_query_address": validator.EXPECTED_IMPL_ADDRESS,
        "implementation_code_query_derived_from_slot": False,
        "name_actual_decoded": name_value,
        "name_expected_pre_registered": validator.EXPECTED_NAME,
        "name_matches_expected": name_value == validator.EXPECTED_NAME,
        "solvency_status": report.solvency_status,
        "balance_minus_supply_wei": report.balance_minus_supply_wei,
        "solvency_scope": "BALANCE_MINUS_SUPPLY_ONLY",
        "records": summaries,
    }
    encoded = json.dumps(summary, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(encoded) > MAX_OUTPUT_BYTES:
        raise RawReaderError(f"SANITIZED_SUMMARY_EXCEEDS_LIMIT:bytes={len(encoded)}")
    summary["sanitized_summary_bytes"] = len(encoded)
    return summary


def _cli(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binding-manifest", required=True, type=Path)
    parser.add_argument("--manifest-sha256", required=True)
    args = parser.parse_args(argv)
    try:
        manifest_sha = _sha256(args.binding_manifest)
        if not re.fullmatch(r"[0-9a-fA-F]{64}", args.manifest_sha256) or manifest_sha != args.manifest_sha256.lower():
            raise RawReaderError("BINDING_MANIFEST_SHA256_MISMATCH")
        manifest = json.loads(args.binding_manifest.read_text(encoding="utf-8"))
        if manifest.get("parent_accepted") is not True:
            raise RawReaderError("PARENT_ACCEPTANCE_NOT_TRUE")
        source_sha = _sha256(Path(__file__).resolve())
        if manifest.get("reader_source_sha256") != source_sha:
            raise RawReaderError("READER_SOURCE_SHA256_MISMATCH")
        if manifest.get("accepted_source_sha256") != source_sha:
            raise RawReaderError("PARENT_ACCEPTANCE_SOURCE_SHA256_MISMATCH")
        path = Path(manifest.get("raw_path", ""))
        if not path.is_absolute():
            raise RawReaderError("RAW_PATH_NOT_ABSOLUTE")
        result = summarize_capture(path, str(manifest.get("raw_sha256", "")), int(manifest.get("raw_size_bytes", -1)))
        result["binding_manifest_sha256"] = manifest_sha
        output = json.dumps(result, ensure_ascii=False, indent=2)
        if len(output.encode("utf-8")) > MAX_OUTPUT_BYTES:
            raise RawReaderError("FORMATTED_SUMMARY_EXCEEDS_LIMIT")
        print(output)
        return 0
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"reader_status": "READ_BLOCKED", "network_requests": 0,
                          "reason": f"{type(exc).__name__}:{exc}"}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(_cli())
