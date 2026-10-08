#!/usr/bin/env python3
"""Offline comparison of the pinned WETH runtime reference and a sanitized read.

This audit reads only the two explicitly named local JSON artifacts. It has no
network client and never prints bytecode or ABI-encoded result bodies. Ethereum
Keccak is required; it will not substitute NIST SHA3-256.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    from Crypto.Hash import keccak as _keccak
except ImportError:
    _keccak = None

try:
    from tools.chain_census import t009_native_proof_validator as validator
except ImportError:  # direct script invocation from repository checkout
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from tools.chain_census import t009_native_proof_validator as validator


REFERENCE_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/"
    "ops/t2/census/T009_uniswapx_weth_sources/primary_proxy_implementation_capture.json"
)
EXPECTED_REFERENCE_SHA256 = "2b140ed3cd150652fa186b1c6a0a1703d6081374c4a828354880b515c668e9ef"
SELECTOR_NAME = validator.SELECTORS["name"]
SELECTOR_SYMBOL = validator.SELECTORS["symbol"]
SELECTOR_DECIMALS = validator.SELECTORS["decimals"]
IDENTITY_SELECTORS = {SELECTOR_NAME, SELECTOR_SYMBOL, SELECTOR_DECIMALS}


class ReferenceAuditError(ValueError):
    pass


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _code_bytes(value: Any) -> Optional[bytes]:
    if not isinstance(value, str) or not re.fullmatch(r"0x(?:[0-9a-fA-F]{2})*", value):
        return None
    return bytes.fromhex(value[2:])


def _bound_result(call: Dict[str, Any], expected_method: str) -> Any:
    request = call.get("request")
    response = call.get("response")
    if not isinstance(request, dict) or not isinstance(response, dict):
        raise ReferenceAuditError(f"RAW_PAIR_MISSING:{expected_method}")
    if request.get("jsonrpc") != "2.0" or response.get("jsonrpc") != "2.0":
        raise ReferenceAuditError(f"JSONRPC_VERSION_INVALID:{expected_method}")
    if request.get("method") != expected_method:
        raise ReferenceAuditError(f"METHOD_MISMATCH:{expected_method}")
    if request.get("id") is None or request.get("id") != response.get("id"):
        raise ReferenceAuditError(f"REQUEST_RESPONSE_ID_MISMATCH:{expected_method}")
    if "error" in response or "result" not in response:
        raise ReferenceAuditError(f"RPC_ERROR_OR_RESULT_MISSING:{expected_method}")
    return response["result"]


def _find_call(calls: List[Dict[str, Any]], method: str, predicate) -> Dict[str, Any]:
    found = []
    for call in calls:
        req = call.get("request") if isinstance(call, dict) else None
        if isinstance(req, dict) and req.get("method") == method and predicate(req.get("params")):
            found.append(call)
    if len(found) != 1:
        raise ReferenceAuditError(f"REFERENCE_CALL_COUNT:{method}:{len(found)}")
    return found[0]


def _code_identity(calls: List[Dict[str, Any]], address: str, expected_hash: str) -> Dict[str, Any]:
    call = _find_call(calls, "eth_getCode", lambda p: isinstance(p, list) and len(p) == 2 and str(p[0]).lower() == address)
    result = _bound_result(call, "eth_getCode")
    params = call["request"]["params"]
    tag = params[1]
    if not isinstance(tag, dict) or set(tag) != {"blockHash", "requireCanonical"} or tag.get("requireCanonical") is not True:
        raise ReferenceAuditError(f"REFERENCE_EIP1898_TAG_INVALID:eth_getCode:{address}")
    code = _code_bytes(result)
    if code is None:
        raise ReferenceAuditError(f"REFERENCE_CODE_HEX_INVALID:{address}")
    digest = hashlib.sha256(code).hexdigest()
    eth_hash = validator._keccak_hex(result)
    return {
        "address": address,
        "block_tag": tag,
        "request_id": call["request"]["id"],
        "response_id": call["response"]["id"],
        "result_type": type(result).__name__,
        "raw_hex_chars": len(result),
        "code_bytes": len(code),
        "code_sha256": digest,
        "ethereum_keccak256": eth_hash,
        "expected_codehash": expected_hash,
        "reference_keccak_matches_expected": eth_hash == expected_hash if eth_hash else None,
    }


def _equivalence(reference_code: Dict[str, Any], current_records: List[Dict[str, Any]], address: str) -> str:
    candidates = [r for r in current_records if isinstance(r, dict) and r.get("method") == "eth_getCode"
                  and str(r.get("address", "")).lower() == address]
    if len(candidates) != 1:
        return "UNKNOWN"
    code = candidates[0].get("code_identity")
    if not isinstance(code, dict) or not isinstance(code.get("code_bytes_sha256"), str) or not isinstance(code.get("code_bytes_length"), int):
        return "UNKNOWN"
    if code["code_bytes_length"] == reference_code["code_bytes"] and code["code_bytes_sha256"] == reference_code["code_sha256"]:
        return "EQUAL_BY_BYTE_LENGTH_AND_SHA256"
    return "DIFFERENT_BY_BYTE_LENGTH_OR_SHA256"


def audit_data(reference: Any, current: Any, *, reference_sha256: str, current_sha256: str) -> Dict[str, Any]:
    if _keccak is None:
        raise ReferenceAuditError("ETHEREUM_KECCAK_BACKEND_UNAVAILABLE")
    if not isinstance(reference, dict) or not isinstance(current, dict):
        raise ReferenceAuditError("REFERENCE_OR_CURRENT_SUMMARY_NOT_OBJECT")
    if reference.get("author") != "primary":
        raise ReferenceAuditError("REFERENCE_AUTHOR_NOT_PRIMARY")
    calls = reference.get("calls")
    if not isinstance(calls, list):
        raise ReferenceAuditError("REFERENCE_CALLS_MISSING")

    chain_call = _find_call(calls, "eth_chainId", lambda p: p == [])
    chain_result = _bound_result(chain_call, "eth_chainId")
    try:
        chain_id = int(chain_result, 16)
    except (TypeError, ValueError):
        raise ReferenceAuditError("REFERENCE_CHAIN_ID_INVALID")
    head_call = _find_call(calls, "eth_getBlockByNumber", lambda p: p == ["latest", False])
    head = _bound_result(head_call, "eth_getBlockByNumber")
    if not isinstance(head, dict) or not isinstance(head.get("hash"), str):
        raise ReferenceAuditError("REFERENCE_HEAD_INVALID")
    block_hash = head["hash"].lower()
    hash_call = _find_call(calls, "eth_getBlockByHash", lambda p: isinstance(p, list) and len(p) == 2 and str(p[0]).lower() == block_hash and p[1] is False)
    hash_header = _bound_result(hash_call, "eth_getBlockByHash")
    if not isinstance(hash_header, dict) or str(hash_header.get("hash", "")).lower() != block_hash:
        raise ReferenceAuditError("REFERENCE_HASH_LOOKUP_HEAD_MISMATCH")

    proxy = _code_identity(calls, validator.EXPECTED_PROXY_ADDRESS, validator.EXPECTED_PROXY_CODEHASH)
    implementation = _code_identity(calls, validator.EXPECTED_IMPL_ADDRESS, validator.EXPECTED_IMPL_CODEHASH)

    slot_call = _find_call(calls, "eth_getStorageAt", lambda p: isinstance(p, list) and len(p) == 3
                           and str(p[0]).lower() == validator.EXPECTED_PROXY_ADDRESS
                           and str(p[1]).lower() == validator.EIP1967_IMPL_SLOT)
    slot_result = _bound_result(slot_call, "eth_getStorageAt")
    slot_tag = slot_call["request"]["params"][2]
    if not isinstance(slot_tag, dict) or slot_tag != {"blockHash": block_hash, "requireCanonical": True}:
        raise ReferenceAuditError("REFERENCE_EIP1898_TAG_INVALID:eth_getStorageAt")
    slot_address = None
    if isinstance(slot_result, str) and re.fullmatch(r"0x[0-9a-fA-F]{64}", slot_result):
        slot_address = "0x" + slot_result[-40:].lower()

    identity_getters = []
    for call in calls:
        request = call.get("request") if isinstance(call, dict) else None
        if not isinstance(request, dict) or request.get("method") != "eth_call":
            continue
        params = request.get("params")
        data = params[0].get("data") if isinstance(params, list) and params and isinstance(params[0], dict) else None
        if isinstance(data, str) and data[:10].lower() in IDENTITY_SELECTORS:
            identity_getters.append(data[:10].lower())

    current_records = current.get("records") if isinstance(current.get("records"), list) else []
    current_codes = [r for r in current_records if isinstance(r, dict) and r.get("method") == "eth_getCode"]
    current_ids_ok = all(r.get("id_match") is True for r in current_records)
    current_hash = str(current.get("selected_block_hash", "")).lower()
    current_getters = [r for r in current_records if isinstance(r, dict) and r.get("method") in {
        "eth_getCode", "eth_getStorageAt", "eth_getBalance", "eth_call"
    }]
    current_tags_ok = all(
        r.get("params", {}).get("block_tag") == {"blockHash": current_hash, "requireCanonical": True}
        and str(r.get("block_hash", "")).lower() == current_hash
        for r in current_getters
    )

    return {
        "audit_status": "AUDIT_COMPLETE",
        "network_requests": 0,
        "keccak_backend": "Crypto.Hash.keccak",
        "reference": {
            "sha256": reference_sha256,
            "author": reference.get("author"),
            "calls": len(calls),
            "chain_id": chain_id,
            "chain_id_expected": validator.EXPECTED_CHAIN_ID,
            "chain_id_matches_expected": chain_id == validator.EXPECTED_CHAIN_ID,
            "head_hash": block_hash,
            "head_number_hex": head.get("number"),
            "all_request_response_ids_match": all(c.get("request", {}).get("id") == c.get("response", {}).get("id") for c in calls),
            "eip1898_code_and_slot_tags_match_reference_head": all(
                item["block_tag"] == {"blockHash": block_hash, "requireCanonical": True}
                for item in [proxy, implementation]
            ) and slot_tag == {"blockHash": block_hash, "requireCanonical": True},
            "proxy": proxy,
            "implementation": implementation,
            "slot_decoded_address": slot_address,
            "slot_matches_pre_registered_implementation": slot_address == validator.EXPECTED_IMPL_ADDRESS,
            "name_symbol_decimals_getter_calls": identity_getters,
            "identity_getter_evidence": "PRESENT" if identity_getters else "ABSENT_FROM_THIS_REFERENCE",
            "expected_name_provenance": "SUPPORTED_BY_THIS_REFERENCE" if SELECTOR_NAME in identity_getters else "EXPECTATION_PROVENANCE_UNKNOWN",
            "started_epoch": reference.get("started_epoch"),
            "finished_epoch": reference.get("finished_epoch"),
        },
        "current_sanitized_reader": {
            "sha256": current_sha256,
            "raw_sha256_before": current.get("raw_sha256_before"),
            "raw_sha256_after": current.get("raw_sha256_after"),
            "raw_size_bytes": current.get("raw_size_bytes"),
            "raw_stable": current.get("raw_sha256_before") == current.get("raw_sha256_after") and current.get("raw_changed_during_read") is False,
            "selected_block_hash": current_hash,
            "selected_block_number": current.get("selected_block_number"),
            "record_count": current.get("record_count"),
            "all_request_response_ids_match": current_ids_ok,
            "eip1898_getter_count": len(current_getters),
            "all_eip1898_getters_match_current_head": current_tags_ok,
            "keccak_backend_available_on_reader_runtime": current.get("keccak_backend_available"),
            "typed_verdict": current.get("validator_typed_verdict"),
        },
        "reference_vs_current_code": {
            validator.EXPECTED_PROXY_ADDRESS: _equivalence(proxy, current_records, validator.EXPECTED_PROXY_ADDRESS),
            validator.EXPECTED_IMPL_ADDRESS: _equivalence(implementation, current_records, validator.EXPECTED_IMPL_ADDRESS),
            "comparison_basis": "byte length and SHA256 from reference and sanitized current result; current raw code remains on node",
        },
        "scope": {
            "does_not_claim_node_keccak_was_computed": True,
            "does_not_claim_runtime_redeemability": True,
            "does_not_change_pre_registered_expectations": True,
            "does_not_infer_source_equivalence_callback_gas_cash_or_ev": True,
        },
    }


def audit_files(reference_path: Path, reference_sha256: str, current_path: Path, current_sha256: str) -> Dict[str, Any]:
    reference_path = Path(reference_path)
    current_path = Path(current_path)
    if reference_path.resolve() != REFERENCE_PATH:
        raise ReferenceAuditError("REFERENCE_PATH_NOT_THE_PINNED_PRIMARY_ARTIFACT")
    if reference_sha256.lower() != EXPECTED_REFERENCE_SHA256:
        raise ReferenceAuditError("REFERENCE_EXPECTED_SHA256_NOT_PRE_REGISTERED")
    if _sha256(reference_path) != reference_sha256.lower():
        raise ReferenceAuditError("REFERENCE_SHA256_MISMATCH")
    if _sha256(current_path) != current_sha256.lower():
        raise ReferenceAuditError("CURRENT_SANITIZED_SUMMARY_SHA256_MISMATCH")
    reference = json.loads(reference_path.read_text(encoding="utf-8"))
    current = json.loads(current_path.read_text(encoding="utf-8"))
    return audit_data(reference, current, reference_sha256=reference_sha256.lower(), current_sha256=current_sha256.lower())


def _cli(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--reference-sha256", required=True)
    parser.add_argument("--current-summary", type=Path, required=True)
    parser.add_argument("--current-summary-sha256", required=True)
    args = parser.parse_args(argv)
    try:
        result = audit_files(args.reference, args.reference_sha256, args.current_summary, args.current_summary_sha256)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        print(json.dumps({"audit_status": "AUDIT_BLOCKED", "network_requests": 0,
                          "reason": f"{type(exc).__name__}:{exc}"}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(_cli())
