#!/usr/bin/env python3
"""Strict, offline binding and event decoding for cached liquidation traces.

This module never opens a socket. A quote is usable only when its freeze
manifest hash is pinned in this source and every quote context field binds to
the decoded call and cached block context.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import statistics
import sys
from pathlib import Path, PurePosixPath
from typing import Any, Callable


EXECUTOR_ADDRESS = "0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe"
EXPECTED_OWNER = "0xb9848821eeffeec00f0ca06ec3155f6f2b9fa91a"
EXPECTED_RUNTIME_SHA256 = "adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4"
ARB_EXECUTED_TOPIC = "0x29ecd370c31bea9e45d7c195e68872be4fbd1af1cffa443f665ef0c3c1ea4fbb"
FREEZE_MANIFEST_SHA256_ALLOWLIST: frozenset[str] = frozenset()
SYSTEM_SEMANTICS_MANIFEST_SHA256_ALLOWLIST: frozenset[str] = frozenset()
MIN_ACCURACY_N = 5
NEAR_ZERO_WEI = 1000
RELATIVE_TOLERANCE = 0.01
NATURAL_CANDIDATE_FIELDS = (
    "block_number", "block_hash", "parent_hash", "state_semantics", "prefix_index",
    "calldata", "call", "request_sha256", "response_sha256", "block_request_sha256",
    "block_response_sha256", "source_sha256", "local_quote_ref",
)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_hex_int(value: Any) -> int | None:
    if not isinstance(value, str) or not re.fullmatch(r"0x[0-9a-fA-F]+", value):
        return None
    return int(value, 16)


def strict_int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _word(data: bytes, position: int) -> int:
    if position < 0 or position + 32 > len(data):
        raise ValueError("ABI_WORD_OUT_OF_RANGE")
    return int.from_bytes(data[position:position + 32], "big")


def _address_word(data: bytes, position: int) -> str:
    value = _word(data, position)
    if value >> 160:
        raise ValueError("ABI_ADDRESS_HIGH_BITS_SET")
    return "0x" + value.to_bytes(32, "big")[-20:].hex()


def decode_execute_arb_n(calldata: str) -> dict[str, Any]:
    if not isinstance(calldata, str) or not calldata.startswith("0x"):
        raise ValueError("CALLDATA_NOT_HEX")
    raw = bytes.fromhex(calldata[2:])
    if len(raw) < 4 + 32 or raw[:4].hex() != "ac832dd5":
        raise ValueError("CALLDATA_SELECTOR_MISMATCH")
    body = raw[4:]
    tuple_offset = _word(body, 0)
    if tuple_offset % 32:
        raise ValueError("ABI_TUPLE_OFFSET_UNALIGNED")
    tuple_base = tuple_offset
    legs_offset = _word(body, tuple_base)
    token_quote = _address_word(body, tuple_base + 32)
    amount_in = _word(body, tuple_base + 64)
    min_profit = _word(body, tuple_base + 96)
    deadline = _word(body, tuple_base + 128)
    max_block_number = _word(body, tuple_base + 160)
    legs_base = tuple_base + legs_offset
    count = _word(body, legs_base)
    if count > 64:
        raise ValueError("ABI_LEG_COUNT_OUT_OF_RANGE")
    offsets_base = legs_base + 32
    legs: list[dict[str, Any]] = []
    for index in range(count):
        relative = _word(body, offsets_base + index * 32)
        leg_base = offsets_base + relative
        venue = _word(body, leg_base)
        pool = _address_word(body, leg_base + 32)
        pool_key_offset = _word(body, leg_base + 64)
        token_in = _address_word(body, leg_base + 96)
        token_out = _address_word(body, leg_base + 128)
        zero_for_one = _word(body, leg_base + 160)
        sqrt_price_limit = _word(body, leg_base + 192)
        min_out = _word(body, leg_base + 224)
        if venue > 255 or zero_for_one not in (0, 1) or sqrt_price_limit >= 1 << 160:
            raise ValueError("ABI_LEG_FIELD_OUT_OF_RANGE")
        key_base = leg_base + pool_key_offset
        key_length = _word(body, key_base)
        if key_length > len(body) or key_base + 32 + key_length > len(body):
            raise ValueError("ABI_POOL_KEY_OUT_OF_RANGE")
        pool_key = body[key_base + 32:key_base + 32 + key_length]
        legs.append({
            "venue": venue, "pool": pool, "pool_key": "0x" + pool_key.hex(),
            "token_in": token_in, "token_out": token_out,
            "zero_for_one": bool(zero_for_one), "sqrt_price_limit_x96": sqrt_price_limit,
            "min_out": min_out,
        })
    if not legs or any(legs[i]["token_out"] != legs[i + 1]["token_in"] for i in range(len(legs) - 1)):
        raise ValueError("ABI_ROUTE_DISCONNECTED")
    return {
        "selector": "0xac832dd5", "amount_in": amount_in, "token_quote": token_quote,
        "min_profit": min_profit, "deadline": deadline, "max_block_number": max_block_number,
        "legs": legs,
        "route_tokens": [legs[0]["token_in"], *[leg["token_out"] for leg in legs]],
    }


def decode_arb_executed_n(logs: list[dict[str, Any]], emitter: str = EXECUTOR_ADDRESS) -> dict[str, Any]:
    matches: list[dict[str, Any]] = []
    wrong_emitters = 0
    for log in logs:
        topics = log.get("topics") if isinstance(log, dict) else None
        if isinstance(topics, list) and topics and str(topics[0]).lower() == ARB_EXECUTED_TOPIC:
            if str(log.get("address", "")).lower() == emitter.lower():
                matches.append(log)
            else:
                wrong_emitters += 1
    if not matches:
        return {"decode_status": "NO_EVENT", "wrong_emitter_matches": wrong_emitters}
    if len(matches) != 1:
        return {"decode_status": "AMBIGUOUS_EVENT", "matching_events": len(matches)}
    event = matches[0]
    topics = event.get("topics")
    data = event.get("data")
    if topics != [ARB_EXECUTED_TOPIC]:
        return {"decode_status": "INVALID_EVENT_TOPICS", "topic_count": len(topics) if isinstance(topics, list) else None}
    if not isinstance(data, str) or not re.fullmatch(r"0x[0-9a-fA-F]{192}", data):
        return {"decode_status": "INVALID_EVENT_DATA", "data_hex_chars": len(data) - 2 if isinstance(data, str) and data.startswith("0x") else None}
    blob = bytes.fromhex(data[2:])
    return {
        "decode_status": "DECODED",
        "leg_count": int.from_bytes(blob[:32], "big"),
        "amount_in": int.from_bytes(blob[32:64], "big"),
        "exact_profit": int.from_bytes(blob[64:96], "big"),
        "emitter": str(event.get("address", "")).lower(),
        "topic0": ARB_EXECUTED_TOPIC,
        "data_sha256": sha256(bytes.fromhex(data[2:])),
    }


class ArtifactReader:
    def __init__(self, root: Path, manifest: dict[str, Any], overrides: dict[str, bytes] | None = None):
        self.root = root
        self.overrides = overrides or {}
        entries = manifest.get("artifacts")
        if not isinstance(entries, list):
            raise ValueError("MANIFEST_ARTIFACTS_INVALID")
        self.entries: dict[str, dict[str, Any]] = {}
        for item in entries:
            if not isinstance(item, dict) or not isinstance(item.get("path"), str) or item["path"] in self.entries:
                raise ValueError("MANIFEST_ARTIFACT_ENTRY_INVALID")
            self.entries[item["path"]] = item

    def read(self, relative: str) -> bytes:
        path = PurePosixPath(relative)
        if path.is_absolute() or ".." in path.parts or relative not in self.entries:
            raise ValueError("ARTIFACT_NOT_IN_MANIFEST")
        if relative in self.overrides:
            data = self.overrides[relative]
        else:
            candidate = self.root.joinpath(*path.parts)
            if candidate.is_symlink() or not candidate.is_file() or self.root.resolve() not in candidate.resolve().parents:
                raise ValueError("ARTIFACT_PATH_INVALID")
            data = candidate.read_bytes()
        record = self.entries[relative]
        if len(data) != record.get("bytes") or sha256(data) != record.get("sha256"):
            raise ValueError("ARTIFACT_SHA256_OR_SIZE_MISMATCH")
        return data


def _json(reader: ArtifactReader, path: str) -> dict[str, Any]:
    value = json.loads(reader.read(path))
    if not isinstance(value, dict):
        raise ValueError("JSON_OBJECT_REQUIRED")
    return value


def _normalize_hex(value: Any) -> str | None:
    if not isinstance(value, str) or not re.fullmatch(r"0x[0-9a-fA-F]*", value):
        return None
    return "0x" + value[2:].lower()


def _validate_freeze_quote(candidate: dict[str, Any], reader: ArtifactReader, decoded: dict[str, Any] | None) -> tuple[dict[str, Any], int | None]:
    ref = candidate.get("local_quote_ref")
    if not isinstance(ref, dict) or not isinstance(ref.get("manifest_path"), str):
        return {"status": "UNBOUND_LOCAL_QUOTE", "reason": "MISSING_FREEZE_MANIFEST_REFERENCE"}, None
    try:
        raw = reader.read(ref["manifest_path"])
    except (ValueError, OSError) as exc:
        return {"status": "UNBOUND_LOCAL_QUOTE", "reason": str(exc)}, None
    manifest_sha = sha256(raw)
    if manifest_sha not in FREEZE_MANIFEST_SHA256_ALLOWLIST:
        return {"status": "UNBOUND_LOCAL_QUOTE", "reason": "FREEZE_MANIFEST_SHA_NOT_PINNED", "manifest_sha256": manifest_sha}, None
    try:
        freeze = json.loads(raw)
        records = freeze.get("records", [])
        matches = [r for r in records if isinstance(r, dict) and r.get("record_id") == ref.get("record_id")]
    except Exception:
        matches = []
    if len(matches) != 1:
        return {"status": "UNBOUND_LOCAL_QUOTE", "reason": "FREEZE_RECORD_NOT_UNIQUE"}, None
    quote = matches[0]
    required_context = ("block_number", "block_hash", "parent_hash", "state_semantics", "prefix_index", "calldata_sha256", "amount_in", "route_tokens", "local_gross")
    if any(k not in quote for k in required_context) or decoded is None:
        return {"status": "UNBOUND_LOCAL_QUOTE", "reason": "FREEZE_RECORD_CONTEXT_INCOMPLETE"}, None
    if strict_int(quote.get("block_number")) is None or strict_int(quote.get("prefix_index")) is None or strict_int(quote.get("amount_in")) is None or strict_int(quote.get("local_gross")) is None:
        return {"status": "UNBOUND_LOCAL_QUOTE", "reason": "FREEZE_RECORD_INTEGER_FIELD_INVALID"}, None
    match = (
        quote["block_number"] == candidate.get("block_number")
        and str(quote["block_hash"]).lower() == str(candidate.get("block_hash")).lower()
        and str(quote["parent_hash"]).lower() == str(candidate.get("parent_hash")).lower()
        and quote["state_semantics"] == candidate.get("state_semantics")
        and quote["prefix_index"] == candidate.get("prefix_index")
        and quote["calldata_sha256"] == sha256(bytes.fromhex(candidate["calldata"][2:]))
        and quote["amount_in"] == decoded["amount_in"]
        and [str(x).lower() for x in quote["route_tokens"]] == decoded["route_tokens"]
    )
    declared_profit = candidate.get("local_profit")
    if declared_profit is not None and (strict_int(declared_profit) is None or declared_profit != quote["local_gross"]):
        match = False
    if not match or strict_int(quote.get("local_gross")) is None:
        return {"status": "UNBOUND_LOCAL_QUOTE", "reason": "FREEZE_CONTEXT_OR_PROFIT_MISMATCH"}, None
    return {"status": "BOUND", "manifest_sha256": manifest_sha, "record_id": ref["record_id"], "local_gross": quote["local_gross"]}, quote["local_gross"]


def validate_cached_entry(entry: dict[str, Any], candidate: dict[str, Any], reader: ArtifactReader) -> dict[str, Any]:
    result: dict[str, Any] = {
        "source": {"source_path": candidate.get("source_path"), "source_sha256": candidate.get("source_sha256")},
        "raw": {}, "binding_checks": {}, "reasons": [], "exact_profit": None,
        "profit_status": "UNKNOWN", "accuracy_eligible": False,
    }
    reasons: list[str] = result["reasons"]

    def fail(code: str) -> None:
        if code not in reasons:
            reasons.append(code)

    paths = {k: entry.get(k) for k in ("block_request_path", "block_response_path", "request_path", "response_path", "source_path")}
    blobs: dict[str, bytes] = {}
    for key, relative in paths.items():
        try:
            if not isinstance(relative, str):
                raise ValueError("ARTIFACT_REFERENCE_MISSING")
            blobs[key] = reader.read(relative)
            result["raw"][key] = {"path": relative, "sha256": sha256(blobs[key]), "bytes": len(blobs[key])}
        except (ValueError, OSError) as exc:
            result["binding_checks"][key] = str(exc)
            fail(str(exc))
    if len(blobs) != len(paths):
        result["status"] = "RAW_BINDING_FAILED"
        return result

    for hash_key, raw_key in (("block_request_sha256", "block_request_path"), ("block_response_sha256", "block_response_path"), ("request_sha256", "request_path"), ("response_sha256", "response_path"), ("source_sha256", "source_path")):
        supplied = candidate.get(hash_key)
        actual = result["raw"][raw_key]["sha256"]
        result["binding_checks"][hash_key] = supplied == actual
        if supplied is None:
            fail("RAW_SHA_UNKNOWN:" + hash_key)
        elif not isinstance(supplied, str) or supplied != actual:
            fail("SOURCE_SHA_MISMATCH" if hash_key == "source_sha256" else "RAW_SHA_MISMATCH")
    if "evidence_source_sha" in candidate and candidate["evidence_source_sha"] != result["raw"]["source_path"]["sha256"]:
        fail("SOURCE_SHA_MISMATCH")

    try:
        block_request = json.loads(blobs["block_request_path"])
        block_response = json.loads(blobs["block_response_path"])
        request = json.loads(blobs["request_path"])
        response = json.loads(blobs["response_path"])
        source = json.loads(blobs["source_path"])
    except Exception:
        fail("RAW_JSON_INVALID")
        result["status"] = "RAW_BINDING_FAILED"
        return result

    header = block_response.get("result")
    if block_request.get("method") != "eth_getBlockByNumber" or not isinstance(header, dict):
        fail("BLOCK_HEADER_UNAVAILABLE")
        header = {}
    number = parse_hex_int(header.get("number"))
    candidate_n = strict_int(candidate.get("block_number"))
    state_block_anchor = strict_int(candidate.get("state_block_number"))
    header_expected_n = state_block_anchor if state_block_anchor is not None else candidate_n
    result["binding_checks"]["header_block_number"] = {"expected": header_expected_n, "actual": number}
    if header_expected_n is None:
        fail("BLOCK_NUMBER_UNKNOWN")
    elif number != header_expected_n:
        fail("BLOCK_NUMBER_MISMATCH")
    for field, header_field in (("block_hash", "hash"), ("parent_hash", "parentHash")):
        expected_value = candidate.get("source_block_hash") if field == "block_hash" and candidate.get("source_block_hash") is not None else candidate.get(field)
        expected = _normalize_hex(expected_value)
        actual = _normalize_hex(header.get(header_field))
        result["binding_checks"][field] = {"expected": expected, "actual": actual, "match": expected is not None and expected == actual}
        if expected is None or actual is None:
            fail("BLOCK_HEADER_FIELD_UNKNOWN" if field == "block_hash" else "PARENT_HASH_UNKNOWN")
        elif expected != actual:
            fail("BLOCK_HASH_MISMATCH" if field == "block_hash" else "PARENT_HASH_MISMATCH")
    try:
        block_params = block_request.get("params", [])
        requested_n = parse_hex_int(block_params[0]) if len(block_params) >= 2 else None
        if (block_request.get("id") != block_response.get("id") or requested_n != number
                or len(block_params) < 2 or not isinstance(block_params[1], bool)):
            fail("BLOCK_REQUEST_RESPONSE_MISMATCH")
    except (IndexError, TypeError):
        fail("BLOCK_REQUEST_SHAPE_INVALID")

    if request.get("method") != "eth_simulateV1":
        fail("REQUEST_METHOD_MISMATCH")
    request_id, response_id = request.get("id"), response.get("id")
    if strict_int(request_id) is None or request_id != response_id or response.get("jsonrpc") != "2.0" or "error" in response:
        fail("RESPONSE_ID_OR_STATUS_MISMATCH")
    params = request.get("params")
    param0 = params[0] if isinstance(params, list) and params and isinstance(params[0], dict) else {}
    base_tag = params[1] if isinstance(params, list) and len(params) > 1 else None
    semantics_hint = candidate.get("state_semantics")
    state_block_n = strict_int(candidate.get("state_block_number"))
    expected_base = state_block_n if state_block_n is not None else (candidate_n - 1 if semantics_hint == "PREFIX" and candidate_n is not None else candidate_n)
    if expected_base is None or parse_hex_int(base_tag) != expected_base:
        fail("STATE_CONTEXT_BASE_TAG_MISMATCH_OR_UNKNOWN")
    overrides = param0.get("blockOverrides")
    if not isinstance(overrides, dict):
        fail("STATE_CONTEXT_UNPROVEN_BLOCK_OVERRIDES_MISSING")
    else:
        for field in ("number", "timestamp", "baseFeePerGas"):
            expected = parse_hex_int(header.get(field))
            actual = parse_hex_int(overrides.get(field))
            if expected is None or actual is None:
                fail("STATE_CONTEXT_UNPROVEN_HEADER_OVERRIDE_" + field.upper())
            elif expected != actual:
                fail("BLOCK_OVERRIDE_MISMATCH_" + field.upper())

    bsc = param0.get("blockStateCalls")
    calls = bsc[0].get("calls") if isinstance(bsc, list) and len(bsc) == 1 and isinstance(bsc[0], dict) else None
    if not isinstance(calls, list) or not calls:
        fail("SIMULATE_CALLS_INVALID")
        calls = []
    call_index = strict_int(candidate.get("call_index"))
    if call_index is None or call_index < 0 or call_index >= len(calls):
        fail("CANDIDATE_CALL_INDEX_INVALID")
        call_index = -1
    selected_call = calls[call_index] if call_index >= 0 else {}
    candidate_call = candidate.get("call")
    decoded: dict[str, Any] | None = None
    try:
        decoded = decode_execute_arb_n(candidate.get("calldata"))
        result["decoded_input"] = decoded
    except (ValueError, TypeError) as exc:
        fail(str(exc))
    if not isinstance(candidate_call, dict):
        fail("CANDIDATE_CALL_MISSING")
        candidate_call = {}
    data = _normalize_hex(selected_call.get("data", selected_call.get("input")))
    candidate_data = _normalize_hex(candidate.get("calldata"))
    record_data = _normalize_hex(candidate_call.get("data", candidate_call.get("input")))
    if data is None or data != candidate_data or candidate_data != record_data:
        fail("CALLDATA_NOT_BOUND")
    for field in ("from", "to"):
        if str(selected_call.get(field, "")).lower() != str(candidate_call.get(field, "")).lower():
            fail("CALL_" + field.upper() + "_NOT_BOUND")
    if str(selected_call.get("to", "")).lower() != EXECUTOR_ADDRESS:
        fail("EXECUTOR_ADDRESS_MISMATCH")
    for field in ("value", "gas", "type", "nonce", "accessList"):
        if field not in selected_call or field not in candidate_call:
            if field in ("type", "nonce", "accessList"):
                fail("CANDIDATE_CALL_SEMANTICS_INCOMPLETE_" + field.upper())
        elif selected_call[field] != candidate_call[field]:
            fail("CALL_" + field.upper() + "_NOT_BOUND")
    if decoded is not None:
        amount = strict_int(candidate.get("amount_in"))
        if amount is not None and amount != decoded["amount_in"]:
            fail("CALL_AMOUNT_NOT_BOUND")
        route = candidate.get("route_tokens")
        if route is not None and [str(x).lower() for x in route] != decoded["route_tokens"]:
            fail("CALL_ROUTE_NOT_BOUND")
        if source.get("calldata") is not None and _normalize_hex(source.get("calldata")) != candidate_data:
            fail("SOURCE_CALLDATA_NOT_BOUND")
        if isinstance(source.get("plan"), dict):
            plan = source["plan"]
            if strict_int(plan.get("amountIn")) is not None and plan["amountIn"] != decoded["amount_in"]:
                fail("SOURCE_AMOUNT_NOT_BOUND")
            source_legs = plan.get("legs")
            if isinstance(source_legs, list):
                source_route = [str(source_legs[0].get("tokenIn", "")).lower(), *[str(x.get("tokenOut", "")).lower() for x in source_legs]] if source_legs else []
                if source_route != decoded["route_tokens"]:
                    fail("SOURCE_ROUTE_NOT_BOUND")

    state_override = bsc[0].get("stateOverrides", {}) if bsc and isinstance(bsc[0], dict) else {}
    executor_override = next((v for k, v in state_override.items() if str(k).lower() == EXECUTOR_ADDRESS), None)
    if not isinstance(executor_override, dict):
        fail("EXECUTOR_STATE_OVERRIDE_MISSING")
    else:
        code = executor_override.get("code")
        try:
            runtime_sha = sha256(bytes.fromhex(code[2:])) if isinstance(code, str) and code.startswith("0x") else None
        except ValueError:
            runtime_sha = None
        if runtime_sha != EXPECTED_RUNTIME_SHA256:
            fail("RUNTIME_SHA_MISMATCH")
        diff = executor_override.get("stateDiff", {})
        owner_word = str(diff.get("0x" + "0" * 64, "")).lower()
        if owner_word != "0x" + "0" * 24 + EXPECTED_OWNER[2:]:
            fail("OWNER_STATE_MISMATCH")
        if parse_hex_int(diff.get("0x" + "0" * 63 + "1")) != 0 or parse_hex_int(diff.get("0x" + "0" * 63 + "2")) != 1:
            fail("LOCK_PAUSE_STATE_MISMATCH")

    semantics = candidate.get("state_semantics")
    prefix_index = strict_int(candidate.get("prefix_index"))
    block_txs = header.get("transactions") if isinstance(header.get("transactions"), list) else []
    prefix_count = call_index if call_index >= 0 else -1
    result["binding_checks"]["prefix"] = {"state_semantics": semantics, "index": prefix_index, "call_index": call_index, "request_prefix_count": prefix_count, "block_transaction_count": len(block_txs)}
    if semantics not in ("N_POST_BLOCK", "PREFIX"):
        fail("STATE_CONTEXT_UNPROVEN_STATE_SEMANTICS")
    if semantics == "N_POST_BLOCK":
        trigger_index = strict_int(candidate.get("trigger_index"))
        if candidate.get("diagnostic") is True:
            fail("DIAGNOSTIC_NOT_NATURAL_CANDIDATE")
            if prefix_index is not None or trigger_index is not None:
                fail("DIAGNOSTIC_PREFIX_FIELDS_FORBIDDEN")
            for sibling_index, sibling in enumerate(calls):
                if sibling_index == call_index:
                    continue
                sibling_data = _normalize_hex(sibling.get("data", sibling.get("input"))) if isinstance(sibling, dict) else None
                if sibling_data is None or not sibling_data.startswith("0x70a08231"):
                    fail("DIAGNOSTIC_SIBLING_CALL_NOT_READONLY")
        else:
            if call_index != 0 or len(calls) != 1:
                fail("N_POST_BLOCK_MUST_SIMULATE_DIRECT_CALL")
            if state_block_n is None or state_block_n != candidate_n:
                fail("N_POST_BLOCK_STATE_MUST_MATCH_CANDIDATE_BLOCK")
            if prefix_index is None or prefix_index < 0 or prefix_index > len(block_txs):
                fail("POST_BLOCK_INDEX_INVALID")
            elif trigger_index is None or trigger_index != prefix_index or prefix_index != len(block_txs):
                fail("POST_BLOCK_TRIGGER_INDEX_MISSING_OR_INCOMPLETE")
    elif semantics == "PREFIX":
        if prefix_index is None or prefix_index < 0 or prefix_index > len(block_txs):
            fail("PREFIX_INDEX_INVALID")
        elif prefix_index != prefix_count or strict_int(candidate.get("trigger_index")) != prefix_index:
            fail("PREFIX_TRIGGER_INDEX_MISMATCH_OR_UNKNOWN")
        if state_block_n is None or candidate_n is None or state_block_n != candidate_n - 1:
            fail("PREFIX_N_MINUS_1_STATE_BLOCK_UNKNOWN_OR_MISMATCH")
    required_tx_fields = ("from", "to", "value", "gas", "type", "nonce", "accessList")
    prefix_calls = (calls[:call_index] if call_index > 0 else []) if semantics == "PREFIX" else []
    for i, call in enumerate(prefix_calls):
        if i >= len(block_txs):
            fail("PREFIX_EXCEEDS_BLOCK_TRANSACTIONS")
            break
        tx = block_txs[i]
        missing = [f for f in required_tx_fields if f not in call or f not in tx]
        if missing:
            fail("PREFIX_TRANSACTION_SEMANTICS_MISSING")
            break
        for f in required_tx_fields:
            cv, tv = call[f], tx[f]
            if f in ("from", "to"):
                same = str(cv).lower() == str(tv).lower()
            elif f == "accessList":
                same = json.dumps(cv, sort_keys=True) == json.dumps(tv, sort_keys=True)
            else:
                same = parse_hex_int(cv) == parse_hex_int(tv) if isinstance(cv, str) and isinstance(tv, str) else cv == tv
            if not same:
                fail("PREFIX_TRANSACTION_MISMATCH")
                break
        call_data = _normalize_hex(call.get("data", call.get("input")))
        tx_data = _normalize_hex(tx.get("input", tx.get("data")))
        if call_data is None or tx_data is None:
            fail("PREFIX_TRANSACTION_DATA_UNKNOWN")
        elif call_data != tx_data:
            fail("PREFIX_TRANSACTION_MISMATCH")
        fee_fields = tuple(f for f in ("gasPrice", "maxFeePerGas", "maxPriorityFeePerGas") if f in tx)
        if not fee_fields or any(f not in call or parse_hex_int(call.get(f)) != parse_hex_int(tx.get(f)) for f in fee_fields):
            fail("PREFIX_FEE_SEMANTICS_UNKNOWN_OR_MISMATCH")

    for endpoint in ("block_before_path", "block_after_path"):
        endpoint_path = candidate.get(endpoint)
        if not isinstance(endpoint_path, str):
            fail("CANONICAL_PROTECTION_UNKNOWN_" + endpoint.upper())
            continue
        try:
            raw = reader.read(endpoint_path)
            obj = json.loads(raw)
            block_obj = obj.get("result", obj)
            if _normalize_hex(block_obj.get("hash")) != _normalize_hex(candidate.get("block_hash")) or parse_hex_int(block_obj.get("number")) != candidate_n:
                fail("CANONICAL_PROTECTION_MISMATCH_" + endpoint.upper())
        except Exception:
            fail("CANONICAL_PROTECTION_UNKNOWN_" + endpoint.upper())
    system_ref = candidate.get("system_semantics_manifest_path")
    if not isinstance(system_ref, str):
        fail("UNSUPPORTED_SYSTEM_SEMANTICS")
    else:
        try:
            system_sha = sha256(reader.read(system_ref))
            if system_sha not in SYSTEM_SEMANTICS_MANIFEST_SHA256_ALLOWLIST:
                fail("UNSUPPORTED_SYSTEM_SEMANTICS")
        except Exception:
            fail("UNSUPPORTED_SYSTEM_SEMANTICS")

    response_result = response.get("result")
    simulated_calls = response_result[0].get("calls") if isinstance(response_result, list) and len(response_result) == 1 and isinstance(response_result[0], dict) else None
    if not isinstance(simulated_calls, list) or len(simulated_calls) != len(calls):
        fail("SIMULATION_RESPONSE_CALL_COUNT_MISMATCH")
    elif simulated_calls:
        last_result = simulated_calls[call_index] if 0 <= call_index < len(simulated_calls) else {}
        status = parse_hex_int(last_result.get("status"))
        if status == 0:
            result["profit_status"] = "REVERT"
            result["revert_reason"] = last_result.get("error") or last_result.get("returnData")
        elif status != 1:
            fail("SIMULATION_RESULT_STATUS_UNKNOWN")
        else:
            decoded_event = decode_arb_executed_n(last_result.get("logs", []))
            result["event_decode"] = decoded_event
            if decoded_event.get("decode_status") == "DECODED":
                result["exact_profit"] = decoded_event["exact_profit"]
                result["profit_status"] = "EXACT_EVENT_PROFIT"
            else:
                result["profit_status"] = "UNKNOWN"
            result["gas_used"] = parse_hex_int(last_result.get("gasUsed"))
            result["gas_used_for_l1_subset"] = parse_hex_int(last_result.get("gasUsedForL1"))
            result["effective_gas_price"] = parse_hex_int(last_result.get("effectiveGasPrice"))
            if result["gas_used"] is not None and result["effective_gas_price"] is not None:
                result["gas_fee_wei"] = result["gas_used"] * result["effective_gas_price"]
                result["net_profit_wei"] = result["exact_profit"] - result["gas_fee_wei"] if result.get("exact_profit") is not None else None
                result["gas_fee_status"] = "MEASURED_GAS_USED_X_EFFECTIVE_GAS_PRICE"
            else:
                result["gas_fee_wei"] = None
                result["net_profit_wei"] = None
                result["gas_fee_status"] = "UNKNOWN_EFFECTIVE_GAS_PRICE"
    receipts_path = candidate.get("prefix_receipts_path")
    if semantics == "N_POST_BLOCK" and candidate.get("diagnostic") is not True:
        if not isinstance(candidate.get("source_block_receipts_response_path"), str) or not isinstance(candidate.get("source_block_receipts_request_path"), str):
            fail("POST_BLOCK_SOURCE_RECEIPTS_UNKNOWN")
    elif candidate.get("diagnostic") is True:
        fail("DIAGNOSTIC_HAS_NO_NATURAL_PREFIX_RECEIPTS")
    elif not isinstance(receipts_path, str):
        fail("PREFIX_RECEIPTS_UNKNOWN")
    else:
        try:
            receipts = json.loads(reader.read(receipts_path))
            if isinstance(receipts, dict) and isinstance(receipts.get("result"), list):
                receipts = receipts["result"]
            if not isinstance(receipts, list) or len(receipts) != prefix_count:
                fail("PREFIX_RECEIPTS_MISMATCH")
            elif isinstance(simulated_calls, list):
                for i, receipt in enumerate(receipts):
                    if i >= len(simulated_calls) or not isinstance(receipt, dict):
                        fail("PREFIX_RECEIPTS_MISMATCH")
                        break
                    sim_status = parse_hex_int(simulated_calls[i].get("status"))
                    receipt_status = parse_hex_int(receipt.get("status"))
                    tx_hash = str(block_txs[i].get("hash", "")).lower() if i < len(block_txs) and isinstance(block_txs[i], dict) else ""
                    receipt_hash = str(receipt.get("transactionHash", "")).lower()
                    if sim_status != receipt_status or not tx_hash or receipt_hash != tx_hash:
                        fail("PREFIX_RECEIPTS_MISMATCH")
                        break
        except Exception:
            fail("PREFIX_RECEIPTS_UNKNOWN")

    quote_check, local_gross = _validate_freeze_quote(candidate, reader, decoded)
    result["local_quote"] = quote_check
    result["local_gross"] = local_gross
    if quote_check.get("status") != "BOUND":
        fail(quote_check.get("status", "UNBOUND_LOCAL_QUOTE"))
    exact = result.get("exact_profit")
    if local_gross is not None and exact is not None:
        metric = accuracy_metric(exact, local_gross)
        result.update(metric)
        if metric["accuracy_status"] == "DEGENERATE":
            fail("DEGENERATE_DENOMINATOR")
        result["accuracy_eligible"] = metric["accuracy_status"] == "MEASURED" and not reasons and result["profit_status"] == "EXACT_EVENT_PROFIT"
    result["status"] = "SIMULATION_REVERT" if result["profit_status"] == "REVERT" else ("DEGENERATE" if result.get("accuracy_status") == "DEGENERATE" else (reasons[0] if reasons else ("UNBOUND_LOCAL_QUOTE" if local_gross is None else "ACCURACY_ELIGIBLE")))
    return result


def accuracy_metric(exact_profit: int, local_gross: int) -> dict[str, Any]:
    denom = abs(local_gross)
    if denom <= NEAR_ZERO_WEI:
        return {"accuracy_status": "DEGENERATE", "denominator_wei": denom, "absolute_error_wei": None, "relative_error": None}
    error = abs(exact_profit - local_gross)
    return {"accuracy_status": "MEASURED", "denominator_wei": denom, "absolute_error_wei": error, "relative_error": error / denom}


def aggregate_accuracy(results: list[dict[str, Any]]) -> dict[str, Any]:
    eligible = [r for r in results if r.get("accuracy_eligible") and isinstance(r.get("relative_error"), (int, float))]
    raw_n = len(eligible)
    if raw_n < MIN_ACCURACY_N:
        return {
            "scope": "same-state simulate versus independent frozen local quote",
            "status": "DEGENERATE",
            "eligible_n": raw_n,
            "used_n": 0,
            "minimum_n": MIN_ACCURACY_N,
            "reason": "ELIGIBLE_N_BELOW_MINIMUM",
            "relative_error_median": None,
            "relative_error_max": None,
        }
    errors = [float(r["relative_error"]) for r in eligible]
    verdict = "PASS" if max(errors) <= RELATIVE_TOLERANCE else "FAIL"
    return {
        "scope": "same-state simulate versus independent frozen local quote",
        "status": verdict,
        "eligible_n": raw_n,
        "used_n": raw_n,
        "minimum_n": MIN_ACCURACY_N,
        "relative_tolerance": RELATIVE_TOLERANCE,
        "relative_error_median": statistics.median(errors),
        "relative_error_max": max(errors),
    }


def _candidate_from_historical(entry: dict[str, Any], reader: ArtifactReader) -> dict[str, Any]:
    source = _json(reader, entry["source_path"])
    block = _json(reader, entry["block_response_path"])["result"]
    request = _json(reader, entry["request_path"])
    breq = _json(reader, entry["block_request_path"])
    call = request["params"][0]["blockStateCalls"][0]["calls"][-1]
    raw_paths = ("block_request_path", "block_response_path", "request_path", "response_path", "source_path")
    hashes = {f.replace("_path", "_sha256"): sha256(reader.read(entry[f])) for f in raw_paths}
    decoded = decode_execute_arb_n(call.get("data", call.get("input", "")))
    return {
        **hashes,
        "block_number": parse_hex_int(block.get("number")),
        "block_hash": block.get("hash"), "parent_hash": block.get("parentHash"),
        "calldata": call.get("data", call.get("input")), "call": call,
        "amount_in": decoded["amount_in"], "route_tokens": decoded["route_tokens"],
        "state_semantics": None, "prefix_index": None,
        "local_quote_ref": None, "source_path": entry["source_path"],
        "source_sha256": hashes["source_sha256"],
        "block_before_path": None, "block_after_path": None,
        "system_semantics_manifest_path": None, "prefix_receipts_path": None,
        "block_request_id": breq.get("id"),
    }


def _ingest_jsonl(reader: ArtifactReader, path: str, input_kind: str) -> dict[str, Any]:
    raw = reader.read(path)
    rows: list[dict[str, Any]] = []
    missing: dict[str, int] = {}
    for line_number, line in enumerate(raw.splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except Exception:
            missing["invalid_json"] = missing.get("invalid_json", 0) + 1
            continue
        payload = row.get("candidate_payload") if isinstance(row, dict) else None
        if not isinstance(payload, dict):
            missing["candidate_payload"] = missing.get("candidate_payload", 0) + 1
            continue
        payload = copy.deepcopy(payload)
        payload["source_path"] = path
        payload["source_sha256"] = sha256(raw)
        payload["source_line"] = line_number
        rows.append({"input_kind": input_kind, "line": line_number, "candidate": payload})
    return {
        "path": path, "sha256": sha256(raw), "bytes": len(raw),
        "candidate_count": len(rows), "missing_field_counts": missing,
        "required_candidate_fields": list(NATURAL_CANDIDATE_FIELDS), "candidates": rows,
    }


def _trace_index_summary(manifest: dict[str, Any], reader: ArtifactReader) -> dict[str, Any]:
    path = manifest.get("t313_trace_index_path")
    if not isinstance(path, str):
        return {"status": "UNKNOWN", "reason": "T313_TRACE_INDEX_PATH_MISSING", "accuracy_eligible_n": 0}
    try:
        raw = reader.read(path)
        rows = json.loads(raw)
        if not isinstance(rows, list):
            raise ValueError("TRACE_INDEX_NOT_ARRAY")
    except Exception as exc:
        return {"status": "UNKNOWN", "reason": type(exc).__name__ + ":" + str(exc), "accuracy_eligible_n": 0}
    artifact_hashes = {x.get("sha256") for x in manifest.get("artifacts", []) if isinstance(x, dict)}
    hash_refs = [value for row in rows if isinstance(row, dict) for value in (row.get("rawSHA"), row.get("traceSHA")) if isinstance(value, str)]
    refs_in_artifact_manifest = sum(1 for value in hash_refs if value in artifact_hashes)
    methods: dict[str, int] = {}
    ledger_path = manifest.get("r2_ledger_path")
    ledger_present = False
    if isinstance(ledger_path, str):
        try:
            ledger = reader.read(ledger_path)
            ledger_present = True
            for line in ledger.splitlines():
                record = json.loads(line)
                method = str(record.get("method", "UNKNOWN"))
                methods[method] = methods.get(method, 0) + 1
        except Exception:
            ledger_present = False
    trace_artifacts = [
        x.get("path", "") for x in manifest.get("artifacts", [])
        if isinstance(x, dict) and "trace" in str(x.get("path", "")).lower()
        and x.get("path") != path
    ]
    trace_method_n = sum(n for method, n in methods.items() if "trace" in method.lower())
    return {
        "status": "INDEX_ONLY",
        "source_path": path,
        "source_sha256": sha256(raw),
        "row_n": len(rows),
        "summary_hash_reference_n": len(hash_refs),
        "hash_references_resolve_to_artifact_n": refs_in_artifact_manifest,
        "trace_artifact_path_n": len(trace_artifacts),
        "trace_rpc_method_record_n": trace_method_n,
        "ledger_present": ledger_present,
        "ledger_method_counts": methods,
        "accuracy_eligible_n": 0,
        "accuracy_use": "EXCLUDED",
        "scope_reason_codes": ["SUMMARY_ROW_IS_NOT_REQUEST_RESPONSE_BYTES", "NO_PINNED_FREEZE_QUOTE_MANIFEST"],
    }


def _route_quote_audit(manifest: dict[str, Any], reader: ArtifactReader) -> list[dict[str, Any]]:
    audit: list[dict[str, Any]] = []
    quote_keys = {"localgross", "local_gross", "localprofit", "local_profit", "grossprofit", "gross_profit"}
    for item in manifest.get("artifacts", []):
        path = item.get("path") if isinstance(item, dict) else None
        if not isinstance(path, str) or not re.fullmatch(r"source/route(?:01|02|04)-golden\.json", path):
            continue
        try:
            source = _json(reader, path)
            found: list[str] = []

            def walk(value: Any, prefix: str = "") -> None:
                if isinstance(value, dict):
                    for key, child in value.items():
                        name = prefix + "." + key if prefix else key
                        if key.lower() in quote_keys:
                            found.append(name)
                        walk(child, name)
                elif isinstance(value, list):
                    for index, child in enumerate(value):
                        walk(child, prefix + "[" + str(index) + "]")

            walk(source)
            audit.append({
                "path": path, "sha256": sha256(reader.read(path)),
                "route": source.get("route"), "height": source.get("height"),
                "plan_fields": list(source.get("plan", {})) if isinstance(source.get("plan"), dict) else [],
                "local_gross_quote_field_paths": found,
                "local_gross_quote_field_n": len(found),
            })
        except Exception as exc:
            audit.append({"path": path, "status": "UNKNOWN", "reason": type(exc).__name__ + ":" + str(exc)})
    return audit


def build_report(root: Path, manifest: dict[str, Any], reader: ArtifactReader) -> dict[str, Any]:
    decoded: list[dict[str, Any]] = []
    bound: list[dict[str, Any]] = []
    for entry in manifest.get("offline_replay", []):
        try:
            candidate = _candidate_from_historical(entry, reader)
            row = validate_cached_entry(entry, candidate, reader)
            row["replay_kind"] = "historical_raw_decode_and_binding_probe"
            decoded.append(row)
        except Exception as exc:
            decoded.append({"replay_kind": "historical_raw_decode_and_binding_probe", "status": "UNKNOWN", "reasons": [type(exc).__name__ + ":" + str(exc)]})
    inputs = manifest.get("shadow_inputs", {})
    ingestion = {}
    for key in ("events_path", "would_send_path"):
        path = inputs.get(key)
        if isinstance(path, str):
            ingestion[key] = _ingest_jsonl(reader, path, key)
    for source in ingestion.values():
        for item in source["candidates"]:
            candidate = item["candidate"]
            entry = candidate.get("raw_refs") if isinstance(candidate.get("raw_refs"), dict) else {}
            bound.append({"input_kind": item["input_kind"], "line": item["line"], "validation": validate_cached_entry(entry, candidate, reader)})
    return {
        "schema": "liq-posthoc-binding-v3-report",
        "decoder_scope": "ArbExecutedN event-only decode; not a validator pass",
        "binding_scope": "cached request-response-block-call and pinned local-quote context",
        "network_connections": 0,
        "historical_replay": decoded,
        "t313_trace_index": _trace_index_summary(manifest, reader),
        "route_golden_quote_audit": _route_quote_audit(manifest, reader),
        "shadow_ingestion": ingestion,
        "natural_candidate_validations": bound,
        "accuracy": aggregate_accuracy(bound),
    }


def write_new(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as out:
        out.write(data)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        manifest = json.loads(args.manifest.read_bytes())
        if not isinstance(manifest, dict):
            raise ValueError("MANIFEST_OBJECT_REQUIRED")
        reader = ArtifactReader(args.root, manifest)
        report = build_report(args.root, manifest, reader)
        write_new(args.out, (json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode())
        print(json.dumps({"out": str(args.out), "replay_n": len(report["historical_replay"]), "accuracy": report["accuracy"], "network_connections": 0}, ensure_ascii=False, sort_keys=True))
        return 0
    except Exception as exc:
        print(json.dumps({"status": "ERROR", "reason": type(exc).__name__ + ":" + str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
