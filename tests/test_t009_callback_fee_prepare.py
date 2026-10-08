"""Offline callback calldata/fee proof tests; no RPC and no signature creation."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import pytest
from eth_abi import decode as abi_decode

from tools.chain_census.t009_callback_fee_prepare import (
    CHAIN_ID,
    EXPECTED_COLLECTOR_SHA256,
    EXECUTE_FILL_SIGNATURE,
    NATIVE_SENTINEL,
    OUTPUT_CAP_ABI,
    RESOLVED_ORDER_ABI,
    SIGNED_ORDER_ABI,
    _canonical_call_hash,
    _load_exact_collector_verifier,
    build_execute_fill_calldata,
    parse_readonly_fee_evidence,
)

B = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts")
PACKAGE = B / "ops/t2/census/T009_shadowfill/packetresume_attempt1/package"
PUBLIC_ORDER = PACKAGE / "tests/test_t009_order2_public_fixture.json"
COLLECTOR = PACKAGE / "tools/chain_census/t009_shadowfiller.py"


def _calldata_fixture():
    public_fixture = json.loads(PUBLIC_ORDER.read_text(encoding="utf-8"))
    assert public_fixture["provenance"]["source_kind"] == "one_read_only_supplemental_api_call_not_collector_poll"
    raw_order = copy.deepcopy(public_fixture["raw_order"])
    verifier, verify_order, _ = _load_exact_collector_verifier(COLLECTOR, EXPECTED_COLLECTOR_SHA256)
    verify_order(raw_order)
    info, _signer, _fee, base_input, base_outputs, _cosigner, _cosig = abi_decode(
        [verifier.ORDER_ABI], bytes.fromhex(raw_order["encodedOrder"][2:]), strict=True)[0]
    raw_order["fixture_class"] = "TEST_ONLY_SYNTHETIC_RESOLUTION_PUBLIC_SIGNATURE_PRESERVED"
    resolved = {
        "reactor": info[0], "swapper": info[1], "nonce": str(info[2]), "deadline": str(info[3]),
        "additional_validation_contract": info[4],
        "additional_validation_data": "0x" + bytes(info[5]).hex(),
        "input_token": base_input[0], "input_amount": str(base_input[1]),
        "input_max_amount": str(base_input[3]),
        "outputs": [{"token": base_outputs[0][0], "amount": str(base_outputs[0][1]),
                     "recipient": base_outputs[0][3]}],
        "order_hash": raw_order["orderHash"],
        "fixture_class": "TEST_ONLY_SYNTHETIC_RESOLVED_AMOUNTS_NOT_QUOTE_RESULT",
    }
    result = build_execute_fill_calldata(
        raw_order=raw_order,
        resolved_order=resolved,
        callback_data_hex="0x12345678",  # TEST_ONLY route bytes; not an AMM simulation result.
        token_to_check=base_outputs[0][0],
        minimum_expected_balance="0",
        msg_value_wei="0",
        collector_source_path=COLLECTOR,
    )
    return raw_order, resolved, result


def _fee_record(*, profit_token=NATIVE_SENTINEL):
    code = bytes.fromhex("60006000")  # TEST_ONLY placeholder code bytes, not deployed bytecode.
    code_hash = hashlib.sha256(code).hexdigest()
    block_hash = "0x" + "ab" * 32
    address = "0x" + "22" * 20  # TEST_ONLY address, never emitted as a usable target.
    caller = "0x" + "33" * 20
    call = {"from": caller, "to": address, "data": "0x12345678", "value": 0,
            "helper_runtime_code_sha256": code_hash}
    req = {"from": caller, "to": address, "data": "0x12345678", "value": "0x0",
           "blockHash": block_hash, "requireCanonical": True}
    dep = {
        "chain_id": CHAIN_ID, "address": address, "block_hash": block_hash,
        "runtime_code": "0x" + code.hex(), "runtime_code_sha256": code_hash,
        "deployment_status": "OBSERVED_NONEMPTY_RUNTIME_CODE",
        "observations": [
            {"method": "eth_chainId", "request": {}, "result": "0x1237"},
            {"method": "eth_getBlockByHash", "request": {"blockHash": block_hash, "requireCanonical": True},
             "result": {"hash": block_hash}},
            {"method": "eth_getCode", "request": {"address": address, "blockHash": block_hash,
             "requireCanonical": True}, "result": "0x" + code.hex()},
        ],
    }
    order_hash = "0x" + "44" * 32
    source_sha = EXPECTED_COLLECTOR_SHA256
    manifest_sha = "55" * 32
    callback_sha = hashlib.sha256(bytes.fromhex("5678")).hexdigest()
    record = {
        "fixture_class": "TEST_ONLY_SYNTHETIC_RPC_RESPONSES",
        "mode": "READONLY_CALLBACK_SIMULATION", "deployment_status": "CODE_HASH_BOUND_AT_RECORDED_BLOCK",
        "deployment_evidence": dep, "helper_runtime_code_sha256": code_hash,
        "chain_id": CHAIN_ID, "order_hash": order_hash,
        "source_sha256": source_sha, "source_manifest_sha256": manifest_sha,
        "block_hash": block_hash, "call_sha256": _canonical_call_hash(call),
        "route_used": "route-test", "callback_data_sha256": callback_sha,
        "simulation_started_epoch": 100.0, "simulation_completed_epoch": 102.0,
        "gross_evidence": {"order_hash": order_hash, "source_sha256": source_sha,
            "source_manifest_sha256": manifest_sha, "block_hash": block_hash,
            "quote_output_raw": "200000", "required_output_raw": "100000",
            "profit_token": profit_token, "quote_completed_epoch": 99.0,
            "quote_request_sha256": "77" * 32, "quote_response_sha256": "88" * 32,
            "route_used": "route-test", "callback_data_sha256": callback_sha,
            "execution_call_sha256": _canonical_call_hash(call)},
        "observations": [
            {"method": "eth_call", "request": req, "result": "0x" + "0" * 63 + "1",
             "block_hash": block_hash, "completed_epoch": 100.5},
            {"method": "eth_estimateGas", "request": req, "result": "0x64",
             "block_hash": block_hash, "completed_epoch": 101.0},
            {"method": "debug_traceCall", "request": req,
             "result": {"failed": False, "gasUsed": "0x64"}, "block_hash": block_hash,
             "completed_epoch": 101.5},
        ],
        "fee_components": {"base_fee_per_gas_wei": 10, "priority_fee_per_gas_wei": 2,
            "max_fee_per_gas_wei": 20, "effective_gas_price_wei": 12,
            "l1_data_fee_wei": 0, "total_fee_wei": 1200},
    }
    call["callback_data_sha256"] = callback_sha
    return record, call, order_hash, source_sha, manifest_sha


def test_existing_public_dutchv3_signature_roundtrips_without_generation():
    raw, _resolved_input, result = _calldata_fixture()
    signed_order, resolved, caps, token, minimum, callback = abi_decode(
        [SIGNED_ORDER_ABI, RESOLVED_ORDER_ABI, OUTPUT_CAP_ABI + "[]", "address", "uint256", "bytes"],
        bytes.fromhex(result["calldata"][10:]),
    )
    assert signed_order[0] == bytes.fromhex(raw["encodedOrder"][2:])
    assert signed_order[1] == bytes.fromhex(raw["signature"][2:])
    assert resolved[4] == bytes.fromhex(raw["orderHash"][2:])
    assert caps[0][0].lower() == resolved[2][0][0].lower()
    assert caps[0][1].lower() == resolved[2][0][2].lower()
    assert caps[0][2] == resolved[2][0][1]
    assert token.lower() == resolved[2][0][0].lower()
    assert minimum == 0 and callback == bytes.fromhex("12345678")
    assert result["execute_fill_signature"] == EXECUTE_FILL_SIGNATURE
    assert result["execute_fill_selector"] == "0xcf04b50d"
    assert result["target_address"] is None
    assert result["deployment_status"] == "DeploymentUnknown"
    assert result["resolved_order_status"] == "TEST_ONLY_SYNTHETIC_RESOLUTION"
    assert result["callback_data_status"] == "UNBOUND"
    assert result["call_execution_ready"] is False
    assert result["submission_performed"] is False
    assert result["test_data_class"] == "TEST_ONLY_SYNTHETIC_RESOLUTION_PUBLIC_SIGNATURE_PRESERVED"


def test_outer_signature_bytes_are_preserved_and_resolved_hash_mismatch_refused():
    raw, resolved, _initial = _calldata_fixture()
    raw["signature"] = "0x" + ("00" if raw["signature"][2:4] != "00" else "01") + raw["signature"][4:]
    result = build_execute_fill_calldata(raw_order=raw, resolved_order=resolved,
        callback_data_hex="0x1234", token_to_check=resolved["outputs"][0]["token"], minimum_expected_balance="0",
        msg_value_wei="0", collector_source_path=COLLECTOR)
    signed_order = abi_decode([SIGNED_ORDER_ABI, RESOLVED_ORDER_ABI, OUTPUT_CAP_ABI + "[]", "address", "uint256", "bytes"],
                              bytes.fromhex(result["calldata"][10:]))[0]
    assert signed_order[1] == bytes.fromhex(raw["signature"][2:])
    assert result["signature_authenticity"] == "PUBLIC_INPUT_BYTES_PRESERVED_COLLECTOR_DOES_NOT_RECOVER_OUTER_ORDER_SIGNATURE"

    bad_resolved = copy.deepcopy(resolved)
    bad_resolved["order_hash"] = "0x" + "00" * 32
    with pytest.raises(ValueError, match="RESOLVED_ORDER_HASH_MISMATCH"):
        build_execute_fill_calldata(raw_order=raw, resolved_order=bad_resolved,
            callback_data_hex="0x1234", token_to_check=resolved["outputs"][0]["token"], minimum_expected_balance="0",
            msg_value_wei="0", collector_source_path=COLLECTOR)


def test_fee_evidence_calculates_simulated_native_net_and_never_actual_cash():
    record, call, order_hash, source_sha, manifest_sha = _fee_record()
    result = parse_readonly_fee_evidence(record, expected_call=call,
        expected_order_hash=order_hash, expected_source_sha256=source_sha,
        expected_source_manifest_sha256=manifest_sha)
    assert result.status == "SIMULATED_NET_POSITIVE"
    assert result.gross_output_raw == 100000
    assert result.gas_used == 100 and result.total_fee_wei == 1200
    assert result.simulated_net_native_wei == 98800
    assert result.actual_cash_net is None


def test_missing_deployment_call_hash_or_fee_stays_unknown_not_zero():
    record, call, order_hash, source_sha, manifest_sha = _fee_record()
    no_deployment = copy.deepcopy(record); no_deployment.pop("deployment_evidence")
    assert parse_readonly_fee_evidence(no_deployment, expected_call=call, expected_order_hash=order_hash,
        expected_source_sha256=source_sha, expected_source_manifest_sha256=manifest_sha).reason == "DEPLOYMENT_CODE_OBSERVATION_INVALID"

    bad_call = copy.deepcopy(record); bad_call.pop("call_sha256")
    assert parse_readonly_fee_evidence(bad_call, expected_call=call, expected_order_hash=order_hash,
        expected_source_sha256=source_sha, expected_source_manifest_sha256=manifest_sha).status == "SIMULATED_NET_UNKNOWN"

    route_mismatch = copy.deepcopy(record)
    route_mismatch["gross_evidence"]["callback_data_sha256"] = "99" * 32
    assert parse_readonly_fee_evidence(route_mismatch, expected_call=call, expected_order_hash=order_hash,
        expected_source_sha256=source_sha, expected_source_manifest_sha256=manifest_sha).gross_output_raw is None

    no_fee = copy.deepcopy(record); no_fee["fee_components"].pop("l1_data_fee_wei")
    result = parse_readonly_fee_evidence(no_fee, expected_call=call, expected_order_hash=order_hash,
        expected_source_sha256=source_sha, expected_source_manifest_sha256=manifest_sha)
    assert result.status == "SIMULATED_NET_UNKNOWN"
    assert result.total_fee_wei is None and result.simulated_net_native_wei is None
    assert result.actual_cash_net is None


def test_gross_token_residual_does_not_become_native_net_without_fx_proof():
    record, call, order_hash, source_sha, manifest_sha = _fee_record(profit_token="0x" + "66" * 20)
    result = parse_readonly_fee_evidence(record, expected_call=call, expected_order_hash=order_hash,
        expected_source_sha256=source_sha, expected_source_manifest_sha256=manifest_sha)
    assert result.gross_output_raw == 100000
    assert result.status == "SIMULATED_NET_UNKNOWN"
    assert result.simulated_net_native_wei is None
    assert result.actual_cash_net is None

    late_quote = copy.deepcopy(record)
    late_quote["gross_evidence"]["quote_completed_epoch"] = 101.0
    late_result = parse_readonly_fee_evidence(late_quote, expected_call=call,
        expected_order_hash=order_hash, expected_source_sha256=source_sha,
        expected_source_manifest_sha256=manifest_sha)
    assert late_result.status == "SIMULATED_NET_UNKNOWN"
    assert late_result.gross_output_raw is None
    assert late_result.actual_cash_net is None
