#!/usr/bin/env python3
"""Offline-only T009 callback calldata and fee-evidence preparation.

This module performs no RPC, HTTP, subprocess, wallet, signing, or deployment action.
It preserves a supplied public DutchV3 order signature byte-for-byte, verifies the
order using the exact accepted collector source, and emits calldata only. Without
verified helper runtime code, the target remains DeploymentUnknown.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import re
import sys
from typing import Any, Dict, List, Optional, Tuple

CHAIN_ID = 4663
EXPECTED_COLLECTOR_SHA256 = "094c058f4b1d6049e84c486bbd38c8693fa10e19abf19db8ee58f841423802ca"
NATIVE_SENTINEL = "0x0000000000000000000000000000000000000000"
MAX_CALLBACK_DATA_BYTES = 2048
ORDER_INFO_ABI = "(address,address,uint256,uint256,address,bytes)"
SIGNED_ORDER_ABI = "(bytes,bytes)"
RESOLVED_ORDER_ABI = f"({ORDER_INFO_ABI},(address,uint256,uint256),(address,uint256,address)[],bytes,bytes32)"
OUTPUT_CAP_ABI = "(address,address,uint256,bool)"
EXECUTE_FILL_SIGNATURE = (
    f"executeFill({SIGNED_ORDER_ABI},{RESOLVED_ORDER_ABI},{OUTPUT_CAP_ABI}[],address,uint256,bytes)"
)


class EvidenceError(ValueError):
    pass


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_address(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"0x[0-9a-fA-F]{40}", value) is not None


def _integer(value: Any, label: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool):
        raise EvidenceError(f"{label}:BOOL_REJECTED")
    if isinstance(value, int):
        result = value
    elif isinstance(value, str) and re.fullmatch(r"(?:0|[1-9][0-9]*)", value):
        result = int(value)
    else:
        raise EvidenceError(f"{label}:INTEGER_REQUIRED")
    if result < minimum:
        raise EvidenceError(f"{label}:BELOW_MINIMUM")
    return result


def _epoch(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise EvidenceError(f"{label}:FINITE_EPOCH_REQUIRED")
    result = float(value)
    if not math.isfinite(result) or result <= 0:
        raise EvidenceError(f"{label}:FINITE_EPOCH_REQUIRED")
    return result


def _hex_bytes(value: Any, label: str, *, allow_empty: bool = False) -> bytes:
    if not isinstance(value, str) or not value.startswith("0x") or len(value) % 2:
        raise EvidenceError(f"{label}:HEX_REQUIRED")
    try:
        decoded = bytes.fromhex(value[2:])
    except ValueError as exc:
        raise EvidenceError(f"{label}:INVALID_HEX") from exc
    if not allow_empty and not decoded:
        raise EvidenceError(f"{label}:EMPTY")
    return decoded


def _load_exact_collector_verifier(source_path: Path, expected_sha256: str):
    actual = sha256_file(source_path)
    if actual != expected_sha256 or actual != EXPECTED_COLLECTOR_SHA256:
        raise EvidenceError("ORDER_VERIFIER_SOURCE_SHA_MISMATCH")
    spec = importlib.util.spec_from_file_location("_t009_pinned_public_order_verifier", source_path)
    if spec is None or spec.loader is None:
        raise EvidenceError("ORDER_VERIFIER_IMPORT_UNAVAILABLE")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    verifier = getattr(module, "decode_and_verify_api_order", None)
    if not callable(verifier):
        raise EvidenceError("ORDER_VERIFIER_FUNCTION_MISSING")
    return module, verifier, actual


def build_execute_fill_calldata(
    *,
    raw_order: Dict[str, Any],
    resolved_order: Dict[str, Any],
    callback_data_hex: str,
    token_to_check: str,
    minimum_expected_balance: Any,
    msg_value_wei: Any,
    collector_source_path: Path,
    source_manifest_sha256: Optional[str] = None,
    resolved_proof: Optional[Dict[str, Any]] = None,
    callback_data_proof: Optional[Dict[str, Any]] = None,
    expected_collector_sha256: str = EXPECTED_COLLECTOR_SHA256,
    deployment_evidence: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Encode the abstract prototype's executeFill call, never submit it."""
    try:
        from eth_abi import decode as abi_decode, encode as abi_encode
        from eth_utils import keccak
    except ImportError as exc:
        raise EvidenceError("ABI_ENCODER_DEPENDENCY_UNAVAILABLE") from exc

    if not isinstance(raw_order, dict) or not isinstance(resolved_order, dict):
        raise EvidenceError("ORDER_OR_RESOLVED_OBJECT_REQUIRED")
    verifier_module, verify_order, verifier_sha = _load_exact_collector_verifier(
        collector_source_path, expected_collector_sha256)
    metadata = verify_order(raw_order)
    if int(raw_order.get("chainId", -1)) != CHAIN_ID:
        raise EvidenceError("ORDER_CHAIN_ID_MISMATCH")

    encoded_order = _hex_bytes(raw_order.get("encodedOrder"), "encodedOrder")
    signature = _hex_bytes(raw_order.get("signature"), "signature")
    if len(signature) not in (64, 65):
        raise EvidenceError("PUBLIC_ORDER_SIGNATURE_WIDTH_INVALID")
    order_abi = getattr(verifier_module, "ORDER_ABI", None)
    if not isinstance(order_abi, str):
        raise EvidenceError("PINNED_ORDER_ABI_MISSING")
    decoded_order = abi_decode([order_abi], encoded_order, strict=True)[0]
    info, _signer, _starting_fee, base_input, base_outputs, _cosigner, _cosig = decoded_order

    order_hash = str(raw_order.get("orderHash", "")).lower()
    if order_hash != str(resolved_order.get("order_hash", "")).lower():
        raise EvidenceError("RESOLVED_ORDER_HASH_MISMATCH")
    if order_hash != str(metadata.order_hash).lower():
        raise EvidenceError("VERIFIED_ORDER_HASH_MISMATCH")

    # Match the saved collector/quoter result to the signed DutchV3 order.
    _eq_address(resolved_order.get("reactor"), info[0], "resolved.reactor")
    _eq_address(resolved_order.get("swapper"), info[1], "resolved.swapper")
    if _integer(resolved_order.get("nonce"), "resolved.nonce") != int(info[2]):
        raise EvidenceError("RESOLVED_NONCE_MISMATCH")
    if _integer(resolved_order.get("deadline"), "resolved.deadline") != int(info[3]):
        raise EvidenceError("RESOLVED_DEADLINE_MISMATCH")
    _eq_address(resolved_order.get("additional_validation_contract"), info[4], "resolved.validation_contract")
    validation_value = resolved_order.get("additional_validation_data", "0x")
    if validation_value == "":
        validation_value = "0x"
    resolved_validation_data = _hex_bytes(validation_value, "resolved.validation_data", allow_empty=True)
    if resolved_validation_data != bytes(info[5]):
        raise EvidenceError("RESOLVED_VALIDATION_DATA_MISMATCH")

    input_token = _checked_address(resolved_order.get("input_token"), "resolved.input_token")
    if input_token.lower() != str(base_input[0]).lower():
        raise EvidenceError("RESOLVED_INPUT_TOKEN_MISMATCH")
    input_amount = _integer(resolved_order.get("input_amount"), "resolved.input_amount", minimum=1)
    input_max = _integer(resolved_order.get("input_max_amount"), "resolved.input_max_amount", minimum=1)
    if input_amount > input_max or input_amount > int(base_input[3]):
        raise EvidenceError("RESOLVED_INPUT_AMOUNT_CAP_MISMATCH")

    outputs_raw = resolved_order.get("outputs")
    if not isinstance(outputs_raw, list) or len(outputs_raw) != len(base_outputs) or not outputs_raw:
        raise EvidenceError("RESOLVED_OUTPUT_COUNT_MISMATCH")
    outputs: List[Tuple[str, int, str]] = []
    caps: List[Tuple[str, str, int, bool]] = []
    for idx, (resolved, signed) in enumerate(zip(outputs_raw, base_outputs)):
        if not isinstance(resolved, dict):
            raise EvidenceError(f"resolved.outputs[{idx}]:OBJECT_REQUIRED")
        token = _checked_address(resolved.get("token"), f"resolved.outputs[{idx}].token")
        recipient = _checked_address(resolved.get("recipient"), f"resolved.outputs[{idx}].recipient")
        amount = _integer(resolved.get("amount"), f"resolved.outputs[{idx}].amount", minimum=1)
        if token.lower() != str(signed[0]).lower() or recipient.lower() != str(signed[3]).lower():
            raise EvidenceError(f"RESOLVED_OUTPUT_{idx}_TOKEN_OR_RECIPIENT_MISMATCH")
        if amount < int(signed[4]):
            raise EvidenceError(f"RESOLVED_OUTPUT_{idx}_BELOW_SIGNED_MINIMUM")
        outputs.append((token, amount, recipient))
        caps.append((token, recipient, amount, token.lower() == NATIVE_SENTINEL))

    callback_data = _hex_bytes(callback_data_hex, "callback_data")
    if len(callback_data) > MAX_CALLBACK_DATA_BYTES:
        raise EvidenceError("CALLBACK_DATA_EXCEEDS_PROTOTYPE_BOUND")
    token_check = _checked_address(token_to_check, "token_to_check")
    minimum_balance = _integer(minimum_expected_balance, "minimum_expected_balance")
    msg_value = _integer(msg_value_wei, "msg_value_wei")

    resolved_order_status = "UNBOUND"
    proof_block_hash = None
    if resolved_proof is not None:
        proof_block_hash = _validate_resolution_proof(
            resolved_proof, resolved_order=resolved_order, order_hash=order_hash,
            collector_sha256=verifier_sha, source_manifest_sha256=source_manifest_sha256)
        resolved_order_status = "VERIFIED_SOURCE_BLOCK_QUOTER_BOUND"
    elif str(resolved_order.get("fixture_class", "")).startswith("TEST_ONLY"):
        resolved_order_status = "TEST_ONLY_SYNTHETIC_RESOLUTION"

    callback_data_status = "UNBOUND"
    if callback_data_proof is not None:
        if (not isinstance(callback_data_proof, dict)
                or callback_data_proof.get("status") != "VERIFIED"
                or callback_data_proof.get("mode") != "CALLBACK_ROUTE_INPUT"
                or callback_data_proof.get("order_hash", "").lower() != order_hash
                or callback_data_proof.get("source_sha256") != verifier_sha
                or callback_data_proof.get("source_manifest_sha256") != source_manifest_sha256
                or callback_data_proof.get("block_hash") != proof_block_hash
                or callback_data_proof.get("callback_data_sha256") != hashlib.sha256(callback_data).hexdigest()):
            raise EvidenceError("CALLBACK_DATA_PROOF_MISMATCH")
        callback_data_status = "VERIFIED_ORDER_BLOCK_ROUTE_BOUND"

    resolved_abi_value = (
        info,
        (input_token, input_amount, input_max),
        outputs,
        signature,
        bytes.fromhex(order_hash[2:]),
    )
    args = (
        (encoded_order, signature),
        resolved_abi_value,
        caps,
        token_check,
        minimum_balance,
        callback_data,
    )
    selector = keccak(text=EXECUTE_FILL_SIGNATURE)[:4]
    calldata = "0x" + (selector + abi_encode(
        [SIGNED_ORDER_ABI, RESOLVED_ORDER_ABI, OUTPUT_CAP_ABI + "[]", "address", "uint256", "bytes"],
        list(args),
    )).hex()

    deployment_status = "DeploymentUnknown"
    target = None
    runtime_sha = None
    if deployment_evidence is not None:
        target, runtime_sha = _validate_deployment_evidence(deployment_evidence)
        deployment_status = "CODE_HASH_BOUND_AT_RECORDED_BLOCK"
    return {
        "mode": "OFFLINE_CALLDATA_PREPARATION",
        "chain_id": CHAIN_ID,
        "order_hash": order_hash,
        "order_signature_preserved": True,
        "signature_authenticity": "PUBLIC_INPUT_BYTES_PRESERVED_COLLECTOR_DOES_NOT_RECOVER_OUTER_ORDER_SIGNATURE",
        "encoded_order_sha256": hashlib.sha256(encoded_order).hexdigest(),
        "signature_sha256": hashlib.sha256(signature).hexdigest(),
        "order_verifier_source_sha256": verifier_sha,
        "execute_fill_signature": EXECUTE_FILL_SIGNATURE,
        "execute_fill_selector": "0x" + selector.hex(),
        "calldata": calldata,
        "calldata_sha256": hashlib.sha256(bytes.fromhex(calldata[2:])).hexdigest(),
        "resolved_order_status": resolved_order_status,
        "resolved_block_hash": proof_block_hash,
        "callback_data_sha256": hashlib.sha256(callback_data).hexdigest(),
        "callback_data_status": callback_data_status,
        "call_execution_ready": (resolved_order_status == "VERIFIED_SOURCE_BLOCK_QUOTER_BOUND"
                                  and callback_data_status == "VERIFIED_ORDER_BLOCK_ROUTE_BOUND"
                                  and deployment_status == "CODE_HASH_BOUND_AT_RECORDED_BLOCK"),
        "msg_value_wei": msg_value,
        "target_address": target,
        "helper_runtime_code_sha256": runtime_sha,
        "deployment_status": deployment_status,
        "submission_performed": False,
        "test_data_class": raw_order.get("fixture_class", "PUBLIC_SIGNED_ORDER_INPUT"),
    }


def _checked_address(value: Any, label: str) -> str:
    if not _is_address(value):
        raise EvidenceError(f"{label}:ADDRESS_INVALID")
    return value.lower()


def _eq_address(value: Any, expected: Any, label: str) -> None:
    if _checked_address(value, label).lower() != str(expected).lower():
        raise EvidenceError(f"{label}:MISMATCH")


def _validate_deployment_evidence(evidence: Dict[str, Any]) -> Tuple[str, str]:
    """Bind a supplied runtime-code observation; no address is inferred or defaulted."""
    if not isinstance(evidence, dict) or evidence.get("chain_id") != CHAIN_ID:
        raise EvidenceError("DEPLOYMENT_EVIDENCE_CHAIN_ID_MISMATCH")
    address = _checked_address(evidence.get("address"), "deployment.address")
    block_hash = evidence.get("block_hash")
    if not isinstance(block_hash, str) or not re.fullmatch(r"0x[0-9a-fA-F]{64}", block_hash):
        raise EvidenceError("DEPLOYMENT_BLOCK_HASH_REQUIRED")
    code = _hex_bytes(evidence.get("runtime_code"), "deployment.runtime_code")
    if hashlib.sha256(code).hexdigest() != evidence.get("runtime_code_sha256"):
        raise EvidenceError("DEPLOYMENT_RUNTIME_CODE_HASH_MISMATCH")
    if evidence.get("deployment_status") != "OBSERVED_NONEMPTY_RUNTIME_CODE":
        raise EvidenceError("DEPLOYMENT_STATUS_NOT_VERIFIED")
    observations = evidence.get("observations")
    if not isinstance(observations, list):
        raise EvidenceError("DEPLOYMENT_RPC_OBSERVATIONS_MISSING")
    seen = set()
    for observation in observations:
        if not isinstance(observation, dict):
            raise EvidenceError("DEPLOYMENT_RPC_OBSERVATION_INVALID")
        method = observation.get("method")
        request = observation.get("request")
        if method in seen or not isinstance(request, dict):
            raise EvidenceError("DEPLOYMENT_RPC_OBSERVATION_DUPLICATE_OR_INVALID")
        seen.add(method)
        if method == "eth_chainId":
            if observation.get("result") != "0x1237":
                raise EvidenceError("DEPLOYMENT_CHAIN_ID_OBSERVATION_MISMATCH")
        elif method == "eth_getBlockByHash":
            block = observation.get("result")
            if (not isinstance(block, dict) or block.get("hash") != block_hash
                    or request.get("blockHash") != block_hash or request.get("requireCanonical") is not True):
                raise EvidenceError("DEPLOYMENT_BLOCK_OBSERVATION_MISMATCH")
        elif method == "eth_getCode":
            if (not isinstance(request.get("address"), str)
                    or request.get("address", "").lower() != address.lower()
                    or request.get("blockHash") != block_hash or request.get("requireCanonical") is not True
                    or observation.get("result", "").lower() != evidence.get("runtime_code", "").lower()):
                raise EvidenceError("DEPLOYMENT_CODE_OBSERVATION_MISMATCH")
        else:
            raise EvidenceError("DEPLOYMENT_RPC_METHOD_NOT_ALLOWED")
    if seen != {"eth_chainId", "eth_getBlockByHash", "eth_getCode"}:
        raise EvidenceError("DEPLOYMENT_CHAIN_BLOCK_CODE_PROOF_INCOMPLETE")
    return address, evidence["runtime_code_sha256"]


def _validate_resolution_proof(
    proof: Dict[str, Any], *, resolved_order: Dict[str, Any], order_hash: str,
    collector_sha256: str, source_manifest_sha256: Optional[str],
) -> str:
    if not isinstance(proof, dict) or proof.get("mode") != "T009_COLLECTOR_QUOTER_RESOLUTION":
        raise EvidenceError("RESOLVED_ORDER_PROOF_MODE_INVALID")
    block_hash = proof.get("block_hash")
    if (proof.get("status") != "VERIFIED" or proof.get("order_hash", "").lower() != order_hash
            or proof.get("source_sha256") != collector_sha256
            or proof.get("source_manifest_sha256") != source_manifest_sha256
            or not isinstance(source_manifest_sha256, str)
            or not re.fullmatch(r"[0-9a-f]{64}", source_manifest_sha256)
            or not isinstance(block_hash, str) or not re.fullmatch(r"0x[0-9a-fA-F]{64}", block_hash)):
        raise EvidenceError("RESOLVED_ORDER_SOURCE_OR_BLOCK_BINDING_MISSING")
    _integer(proof.get("block_number"), "resolved_proof.block_number")
    quote_epoch = proof.get("quote_completed_epoch")
    if (isinstance(quote_epoch, bool) or not isinstance(quote_epoch, (int, float))
            or not math.isfinite(float(quote_epoch)) or quote_epoch <= 0):
        raise EvidenceError("RESOLVED_ORDER_QUOTE_COMPLETION_EPOCH_INVALID")
    for key in ("quoter_code_sha256", "request_sha256", "response_sha256"):
        value = proof.get(key)
        if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
            raise EvidenceError(f"RESOLVED_ORDER_{key.upper()}_MISSING")
    resolved_blob = json.dumps(resolved_order, sort_keys=True, separators=(",", ":")).encode()
    if proof.get("resolved_order_sha256") != hashlib.sha256(resolved_blob).hexdigest():
        raise EvidenceError("RESOLVED_ORDER_CONTENT_HASH_MISMATCH")
    return block_hash


def _canonical_call_hash(call: Dict[str, Any]) -> str:
    normalized = {
        "from": _checked_address(call.get("from"), "call.from"),
        "to": _checked_address(call.get("to"), "call.to"),
        "data": "0x" + _hex_bytes(call.get("data"), "call.data").hex(),
        "value": _integer(call.get("value"), "call.value"),
    }
    return hashlib.sha256(json.dumps(normalized, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _rpc_quantity(value: Any, label: str) -> int:
    if not isinstance(value, str) or not re.fullmatch(r"0x(?:0|[1-9a-fA-F][0-9a-fA-F]*)", value):
        raise EvidenceError(f"{label}:RPC_QUANTITY_REQUIRED")
    return int(value, 16)


@dataclass(frozen=True)
class FeeAudit:
    status: str
    deployment_status: str
    call_bound: bool
    gross_output_raw: Optional[int]
    gas_used: Optional[int]
    total_fee_wei: Optional[int]
    simulated_net_native_wei: Optional[int]
    actual_cash_net: Optional[int]
    reason: str


def parse_readonly_fee_evidence(
    record: Dict[str, Any],
    *,
    expected_call: Dict[str, Any],
    expected_order_hash: str,
    expected_source_sha256: str,
    expected_source_manifest_sha256: str,
) -> FeeAudit:
    """Validate already-captured RPC responses. This function itself makes zero requests."""
    unknown = lambda why, dep="DeploymentUnknown", gross=None: FeeAudit(
        "SIMULATED_NET_UNKNOWN", dep, False, gross, None, None, None, None, why)
    try:
        if not isinstance(record, dict) or record.get("mode") != "READONLY_CALLBACK_SIMULATION":
            return unknown("SIMULATION_MODE_MISSING")
        deployment_status = record.get("deployment_status")
        if deployment_status not in ("CODE_HASH_BOUND_AT_RECORDED_BLOCK", "STATE_OVERRIDE_SIMULATION"):
            return unknown("HELPER_DEPLOYMENT_UNKNOWN")
        if record.get("chain_id") != CHAIN_ID:
            return unknown("CHAIN_ID_MISMATCH", deployment_status)
        if (record.get("order_hash", "").lower() != expected_order_hash.lower()
                or record.get("source_sha256") != expected_source_sha256
                or record.get("source_manifest_sha256") != expected_source_manifest_sha256):
            return unknown("ORDER_OR_SOURCE_BINDING_MISMATCH", deployment_status)
        block_hash = record.get("block_hash")
        if not isinstance(block_hash, str) or not re.fullmatch(r"0x[0-9a-fA-F]{64}", block_hash):
            return unknown("CANONICAL_BLOCK_HASH_MISSING", deployment_status)
        call_hash = _canonical_call_hash(expected_call)
        if record.get("call_sha256") != call_hash:
            return unknown("CALL_HASH_MISMATCH", deployment_status)
        code_hash = record.get("helper_runtime_code_sha256")
        if not isinstance(code_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", code_hash):
            return unknown("HELPER_RUNTIME_CODE_HASH_MISSING", deployment_status)
        if expected_call.get("helper_runtime_code_sha256") != code_hash:
            return unknown("HELPER_RUNTIME_CODE_HASH_MISMATCH", deployment_status)
        if deployment_status == "CODE_HASH_BOUND_AT_RECORDED_BLOCK":
            deployment = record.get("deployment_evidence")
            try:
                deployed_address, deployed_sha = _validate_deployment_evidence(deployment)
            except EvidenceError:
                return unknown("DEPLOYMENT_CODE_OBSERVATION_INVALID", deployment_status)
            if deployed_address.lower() != str(expected_call.get("to", "")).lower() or deployed_sha != code_hash:
                return unknown("DEPLOYMENT_CODE_CALL_TARGET_MISMATCH", deployment_status)
        else:
            override = record.get("state_override")
            if (not isinstance(override, dict) or override.get("mode") != "CODE_OVERRIDE_SIMULATION"
                    or str(override.get("address", "")).lower() != str(expected_call.get("to", "")).lower()
                    or override.get("helper_source_sha256") != expected_call.get("helper_source_sha256")
                    or not isinstance(override.get("helper_source_sha256"), str)
                    or not re.fullmatch(r"[0-9a-f]{64}", override.get("helper_source_sha256", ""))):
                return unknown("STATE_OVERRIDE_SOURCE_OR_TARGET_MISSING", deployment_status)
            try:
                override_code = _hex_bytes(override.get("runtime_code"), "state_override.runtime_code")
            except EvidenceError:
                return unknown("STATE_OVERRIDE_CODE_MISSING", deployment_status)
            if hashlib.sha256(override_code).hexdigest() != code_hash:
                return unknown("STATE_OVERRIDE_CODE_HASH_MISMATCH", deployment_status)

        gross_evidence = record.get("gross_evidence")
        gross_raw: Optional[int] = None
        profit_native = False
        if isinstance(gross_evidence, dict):
            if (gross_evidence.get("order_hash", "").lower() == expected_order_hash.lower()
                    and gross_evidence.get("source_sha256") == expected_source_sha256
                    and gross_evidence.get("source_manifest_sha256") == expected_source_manifest_sha256
                    and gross_evidence.get("block_hash") == block_hash
                    and gross_evidence.get("route_used") == record.get("route_used")
                    and gross_evidence.get("execution_call_sha256") == call_hash
                    and gross_evidence.get("callback_data_sha256") == record.get("callback_data_sha256")
                    and expected_call.get("callback_data_sha256") == record.get("callback_data_sha256")):
                try:
                    quote_out = _integer(gross_evidence.get("quote_output_raw"), "gross.quote_output_raw")
                    required_out = _integer(gross_evidence.get("required_output_raw"), "gross.required_output_raw")
                    quote_epoch = _epoch(gross_evidence.get("quote_completed_epoch"), "gross.quote_completed_epoch")
                    simulation_started = _epoch(record.get("simulation_started_epoch"), "simulation_started_epoch")
                    _epoch(record.get("simulation_completed_epoch"), "simulation_completed_epoch")
                    quote_proofs_valid = all(
                        isinstance(gross_evidence.get(key), str)
                        and re.fullmatch(r"[0-9a-f]{64}", gross_evidence.get(key, ""))
                        for key in ("quote_request_sha256", "quote_response_sha256")
                    )
                    if quote_proofs_valid and quote_epoch <= simulation_started:
                        gross_raw = quote_out - required_out
                        profit_native = gross_evidence.get("profit_token") == NATIVE_SENTINEL
                except EvidenceError:
                    gross_raw = None
                    profit_native = False

        observations = record.get("observations")
        if not isinstance(observations, list):
            return unknown("RPC_OBSERVATIONS_MISSING", deployment_status, gross_raw)
        seen: Dict[str, Dict[str, Any]] = {}
        for observation in observations:
            if not isinstance(observation, dict):
                return unknown("RPC_OBSERVATION_INVALID", deployment_status, gross_raw)
            method = observation.get("method")
            if method not in ("eth_call", "eth_estimateGas", "debug_traceCall") or method in seen:
                return unknown("RPC_METHOD_MISSING_OR_DUPLICATE", deployment_status, gross_raw)
            request = observation.get("request")
            if not isinstance(request, dict):
                return unknown("RPC_REQUEST_MISSING", deployment_status, gross_raw)
            for key in ("from", "to", "data"):
                if str(request.get(key, "")).lower() != str(expected_call.get(key, "")).lower():
                    return unknown("RPC_CALL_INPUT_MISMATCH", deployment_status, gross_raw)
            try:
                if _rpc_quantity(request.get("value"), "request.value") != _integer(expected_call.get("value"), "expected.value"):
                    return unknown("RPC_CALL_VALUE_MISMATCH", deployment_status, gross_raw)
            except EvidenceError:
                return unknown("RPC_CALL_VALUE_INVALID", deployment_status, gross_raw)
            if request.get("blockHash") != block_hash or request.get("requireCanonical") is not True:
                return unknown("RPC_BLOCK_BINDING_MISSING", deployment_status, gross_raw)
            if observation.get("block_hash") != block_hash:
                return unknown("RPC_OBSERVATION_BLOCK_MISMATCH", deployment_status, gross_raw)
            try:
                completed_epoch = _epoch(observation.get("completed_epoch"), "observation.completed_epoch")
                simulation_started = _epoch(record.get("simulation_started_epoch"), "simulation_started_epoch")
                simulation_completed = _epoch(record.get("simulation_completed_epoch"), "simulation_completed_epoch")
            except EvidenceError:
                return unknown("RPC_OBSERVATION_TIME_MISSING", deployment_status, gross_raw)
            if completed_epoch < simulation_started or completed_epoch > simulation_completed:
                return unknown("RPC_OBSERVATION_TIME_OUTSIDE_SIMULATION", deployment_status, gross_raw)
            seen[method] = observation
        if "eth_call" not in seen or not ("eth_estimateGas" in seen or "debug_traceCall" in seen):
            return unknown("ETH_CALL_AND_GAS_OBSERVATION_REQUIRED", deployment_status, gross_raw)
        call_result = seen["eth_call"].get("result")
        call_return = _hex_bytes(call_result, "eth_call.result", allow_empty=True)
        if len(call_return) != 32 or int.from_bytes(call_return, "big") != 1:
            return unknown("ETH_CALL_DID_NOT_RETURN_TRUE", deployment_status, gross_raw)

        gas_values: List[int] = []
        if "eth_estimateGas" in seen:
            try:
                gas_values.append(_rpc_quantity(seen["eth_estimateGas"].get("result"), "eth_estimateGas.result"))
            except EvidenceError:
                return unknown("ESTIMATED_GAS_INVALID", deployment_status, gross_raw)
        if "debug_traceCall" in seen:
            trace = seen["debug_traceCall"].get("result")
            if not isinstance(trace, dict) or trace.get("failed") is not False:
                return unknown("TRACE_FAILED_OR_MISSING", deployment_status, gross_raw)
            try:
                gas_values.append(_rpc_quantity(trace.get("gasUsed"), "trace.gasUsed"))
            except EvidenceError:
                return unknown("TRACE_GAS_INVALID", deployment_status, gross_raw)
        if not gas_values or gas_values[0] <= 0 or any(value != gas_values[0] for value in gas_values[1:]):
            return unknown("GAS_OBSERVATIONS_CONFLICT_OR_ZERO", deployment_status, gross_raw)
        gas_used = gas_values[0]

        fees = record.get("fee_components")
        if not isinstance(fees, dict):
            return unknown("FEE_COMPONENTS_MISSING", deployment_status, gross_raw)
        try:
            base = _integer(fees.get("base_fee_per_gas_wei"), "fee.base")
            tip = _integer(fees.get("priority_fee_per_gas_wei"), "fee.tip")
            max_fee = _integer(fees.get("max_fee_per_gas_wei"), "fee.max")
            effective = _integer(fees.get("effective_gas_price_wei"), "fee.effective")
            l1_fee = _integer(fees.get("l1_data_fee_wei"), "fee.l1_data")
            total = _integer(fees.get("total_fee_wei"), "fee.total")
        except EvidenceError:
            return unknown("FEE_COMPONENT_INVALID_OR_MISSING", deployment_status, gross_raw)
        expected_effective = min(max_fee, base + tip)
        expected_total = gas_used * expected_effective + l1_fee
        if (base <= 0 or max_fee <= 0 or effective != expected_effective
                or total != expected_total or total <= 0):
            return unknown("FEE_ARITHMETIC_MISMATCH", deployment_status, gross_raw)
        if gross_raw is None or not profit_native:
            return FeeAudit("SIMULATED_NET_UNKNOWN", deployment_status, True, gross_raw,
                            gas_used, total, None, None,
                            "GROSS_OR_NATIVE_UNIT_PROOF_MISSING")
        net = gross_raw - total
        status = "SIMULATED_NET_POSITIVE" if net > 0 else (
            "SIMULATED_NET_NEGATIVE" if net < 0 else "SIMULATED_NET_ZERO")
        return FeeAudit(status, deployment_status, True, gross_raw, gas_used, total, net, None,
                        "SIMULATION_ONLY_ACTUAL_CASH_NOT_PROVEN")
    except (EvidenceError, AttributeError, TypeError, ValueError, OverflowError) as exc:
        return unknown(f"INVALID_EVIDENCE:{type(exc).__name__}")


def _cli() -> int:
    parser = argparse.ArgumentParser(description="Offline-only T009 callback calldata and fee evidence preparation")
    parser.add_argument("--mode", choices=("offline-calldata", "validate-simulation-evidence"),
                        default="offline-calldata", help="Offline action only; no RPC mode exists")
    parser.add_argument("--order-file", type=Path, help="Saved raw public DutchV3 API order JSON")
    parser.add_argument("--resolved-order-file", type=Path, help="Saved resolved order JSON; must bind this order and block")
    parser.add_argument("--collector-source-file", type=Path, help="Exact collector source used for order verification")
    parser.add_argument("--source-manifest-file", type=Path, help="Frozen source manifest whose SHA binds resolution proof")
    parser.add_argument("--callback-data-file", type=Path, help="Offline callback-data hex text")
    parser.add_argument("--callback-data-proof-file", type=Path, help="Offline proof binding route bytes to source/order/block")
    parser.add_argument("--token-to-check", help="Explicit prototype balance-check token address")
    parser.add_argument("--minimum-expected-balance", help="Explicit nonnegative integer")
    parser.add_argument("--msg-value-wei", help="Explicit nonnegative integer; no default is inferred")
    parser.add_argument("--deployment-evidence-file", type=Path, help="Optional observed helper runtime code record")
    parser.add_argument("--simulation-evidence-file", type=Path, help="Already captured read-only RPC response bundle")
    parser.add_argument("--expected-call-file", type=Path, help="Expected transaction envelope JSON for evidence validation")
    parser.add_argument("--expected-order-hash", help="Expected public order hash")
    parser.add_argument("--expected-source-sha256", help="Exact collector source SHA-256")
    parser.add_argument("--expected-source-manifest-sha256", help="Exact frozen source manifest SHA-256")
    parser.add_argument("--output-file", type=Path, help="Optional JSON output path")
    args = parser.parse_args()
    if args.mode == "validate-simulation-evidence":
        required_evidence = (args.simulation_evidence_file, args.expected_call_file,
                             args.expected_order_hash, args.expected_source_sha256,
                             args.expected_source_manifest_sha256)
        if any(value is None for value in required_evidence):
            parser.error("simulation evidence mode requires captured record, expected call, order, collector, and manifest identity")
        record = json.loads(args.simulation_evidence_file.read_text(encoding="utf-8"))
        expected_call = json.loads(args.expected_call_file.read_text(encoding="utf-8"))
        audit = parse_readonly_fee_evidence(
            record, expected_call=expected_call, expected_order_hash=args.expected_order_hash,
            expected_source_sha256=args.expected_source_sha256,
            expected_source_manifest_sha256=args.expected_source_manifest_sha256,
        )
        rendered = json.dumps(asdict(audit), ensure_ascii=False, indent=2) + "\n"
        if args.output_file:
            args.output_file.write_text(rendered, encoding="utf-8")
        else:
            print(rendered, end="")
        return 0
    required = (args.order_file, args.resolved_order_file, args.collector_source_file,
                args.callback_data_file, args.token_to_check,
                args.minimum_expected_balance, args.msg_value_wei)
    if any(value is None for value in required):
        parser.error("offline calldata mode requires explicit order, resolution, source, callback data, balance, and msg.value inputs")
    raw_container = json.loads(args.order_file.read_text(encoding="utf-8"))
    raw_order = raw_container.get("raw_order", raw_container)
    resolved_container = json.loads(args.resolved_order_file.read_text(encoding="utf-8"))
    resolved_order = resolved_container.get("resolved_order", resolved_container)
    resolved_proof = resolved_container.get("proof")
    source_manifest_sha = sha256_file(args.source_manifest_file) if args.source_manifest_file else None
    callback_data_proof = (json.loads(args.callback_data_proof_file.read_text(encoding="utf-8"))
                           if args.callback_data_proof_file else None)
    deployment = json.loads(args.deployment_evidence_file.read_text(encoding="utf-8")) if args.deployment_evidence_file else None
    result = build_execute_fill_calldata(
        raw_order=raw_order, resolved_order=resolved_order,
        callback_data_hex=args.callback_data_file.read_text(encoding="utf-8").strip(),
        token_to_check=args.token_to_check,
        minimum_expected_balance=args.minimum_expected_balance,
        msg_value_wei=args.msg_value_wei,
        collector_source_path=args.collector_source_file,
        source_manifest_sha256=source_manifest_sha,
        resolved_proof=resolved_proof,
        callback_data_proof=callback_data_proof,
        deployment_evidence=deployment,
    )
    rendered = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output_file:
        args.output_file.write_text(rendered, encoding="utf-8")
    else:
        print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
