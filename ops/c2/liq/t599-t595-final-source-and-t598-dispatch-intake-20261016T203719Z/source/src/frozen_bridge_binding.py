"""Fail-closed adapter around the byte-frozen T449 bridge.

No ABI encoder is implemented here. Sender admission and POSTHOC validation call
the same frozen ``build(record)`` and ``decode_plan`` functions.
"""
from __future__ import annotations
import hashlib
import re
from pathlib import Path
from typing import Any
from frozen_bridge import build as frozen_build, decode_plan as frozen_decode_plan

FROZEN_BRIDGE_SHA256 = "d8566d32d31a94cc54f4fda220f65e74266f526b8daf190f24b0a924cc3959b9"
BRIDGE_PATH = Path(__file__).with_name("frozen_bridge.py")

class BridgeBindingError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code

def _fail(code: str) -> None:
    raise BridgeBindingError(code)

def _int(value: Any, code: str) -> int:
    if type(value) is int:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]+", value):
        return int(value)
    _fail(code)

def _check_frozen_bridge() -> None:
    try:
        digest = hashlib.sha256(BRIDGE_PATH.read_bytes()).hexdigest()
    except OSError:
        _fail("FROZEN_BRIDGE_MISSING")
    if digest != FROZEN_BRIDGE_SHA256:
        _fail("FROZEN_BRIDGE_SHA_MISMATCH")

def _event_body(event_record: Any) -> dict[str, Any]:
    if not isinstance(event_record, dict):
        _fail("BRIDGE_EVENT_RECORD_INVALID")
    event = event_record.get("event", event_record)
    if not isinstance(event, dict):
        _fail("BRIDGE_EVENT_RECORD_INVALID")
    return event

def _same_address(left: Any, right: Any) -> bool:
    return isinstance(left, str) and isinstance(right, str) and left.lower() == right.lower()

def bind_posthoc_record(item: Any) -> dict[str, Any]:
    """Rebuild one historical record and cross-check journal/event roots.

    The caller-provided ``bound_status`` is data only. Admission uses the frozen
    builder's BOUND result and the authoritative journal hash/selected length.
    """
    _check_frozen_bridge()
    if not isinstance(item, dict):
        _fail("BRIDGE_BINDING_RECORD_INVALID")
    output = item.get("bridge_output")
    journal = item.get("journal_record")
    event = _event_body(item.get("event_record"))
    if not isinstance(output, dict) or not isinstance(journal, dict):
        _fail("BRIDGE_BINDING_INPUT_MISSING")
    discovery = event.get("discovery")
    exec_sim = event.get("exec_sim")
    would_send = event.get("would_send")
    if not all(isinstance(x, dict) for x in (discovery, exec_sim, would_send)):
        _fail("BRIDGE_EVENT_FIELDS_MISSING")
    event_id = output.get("event_id")
    if not isinstance(event_id, str) or event_id != journal.get("event_id"):
        _fail("BRIDGE_EVENT_ID_MISMATCH")
    block = _int(event.get("block"), "BRIDGE_EVENT_BLOCK_MISSING")
    if _int(output.get("block"), "BRIDGE_OUTPUT_BLOCK_INVALID") != block:
        _fail("BRIDGE_OUTPUT_BLOCK_MISMATCH")
    journal_sha = journal.get("calldata_sha256")
    event_sha = would_send.get("calldata_sha256")
    output_sha = output.get("final_calldata_sha256")
    if not all(isinstance(x, str) and re.fullmatch(r"[0-9a-f]{64}", x) for x in (journal_sha, event_sha, output_sha)):
        _fail("BRIDGE_EXPECTED_HASH_MISSING")
    if journal_sha != event_sha or journal_sha != output_sha or output.get("hash") != journal_sha:
        _fail("BRIDGE_JOURNAL_EVENT_HASH_MISMATCH")
    expected_len = _int(would_send.get("calldata_bytes"), "BRIDGE_EVENT_LENGTH_MISSING")
    if expected_len <= 0 or _int(output.get("bytes"), "BRIDGE_OUTPUT_LENGTH_INVALID") != expected_len:
        _fail("BRIDGE_JOURNAL_EVENT_LENGTH_MISMATCH")

    amount = _int(discovery.get("amount_in_wei"), "BRIDGE_AMOUNT_MISSING")
    min_profit = _int(exec_sim.get("gas_cost_wei"), "BRIDGE_GAS_COST_MISSING") + _int(
        exec_sim.get("safety_margin_wei"), "BRIDGE_SAFETY_MARGIN_MISSING")
    deadline = _int(event.get("head_ts_s"), "BRIDGE_HEAD_TIME_MISSING") + 60
    max_block = _int(exec_sim.get("max_block_number"), "BRIDGE_MAX_BLOCK_MISSING")
    if _int(output.get("amount"), "BRIDGE_OUTPUT_AMOUNT_INVALID") != amount:
        _fail("BRIDGE_AMOUNT_MISMATCH")
    if _int(output.get("minProfit"), "BRIDGE_OUTPUT_PROFIT_INVALID") != min_profit:
        _fail("BRIDGE_PROTECTED_MIN_PROFIT_MISMATCH")
    if _int(output.get("deadline"), "BRIDGE_OUTPUT_DEADLINE_INVALID") != deadline:
        _fail("BRIDGE_DEADLINE_MISMATCH")
    if _int(output.get("maxBlock"), "BRIDGE_OUTPUT_MAX_BLOCK_INVALID") != max_block:
        _fail("BRIDGE_MAX_BLOCK_SOURCE_MISMATCH")

    route = output.get("route")
    source_legs = discovery.get("legs")
    if not isinstance(route, list) or not isinstance(source_legs, list) or len(route) != len(source_legs) or not route:
        _fail("BRIDGE_ROUTE_MISSING_OR_LENGTH_MISMATCH")
    for leg, source_leg in zip(route, source_legs):
        if not isinstance(leg, dict) or not isinstance(source_leg, dict):
            _fail("BRIDGE_ROUTE_LEG_INVALID")
        required = ("venue", "venue_str", "pool", "pool_key", "token_in", "token_out",
                    "zero_for_one", "sqrt_price_limit_x96", "min_out_wei", "fee_pips")
        if any(key not in leg or leg[key] is None for key in required):
            _fail("BRIDGE_ROUTE_FIELDS_MISSING")
        if not isinstance(leg.get("pool_key"), (str, bytes)):
            _fail("BRIDGE_POOL_KEY_INVALID")
        if (str(leg.get("venue_str")).upper() != str(source_leg.get("venue")).upper()
                or not _same_address(leg.get("pool"), source_leg.get("pool"))
                or not _same_address(leg.get("token_in"), source_leg.get("token_in"))
                or not _same_address(leg.get("token_out"), source_leg.get("token_out"))
                or _int(leg.get("fee_pips"), "BRIDGE_ROUTE_FEE_INVALID") != _int(source_leg.get("fee_pips"), "BRIDGE_SOURCE_FEE_INVALID")
                or type(leg.get("zero_for_one")) is not bool
                or leg.get("zero_for_one") != source_leg.get("zero_for_one")):
            _fail("BRIDGE_ROUTE_SOURCE_MISMATCH")
        _int(leg.get("min_out_wei"), "BRIDGE_ROUTE_MIN_OUT_INVALID")
        _int(leg.get("sqrt_price_limit_x96"), "BRIDGE_ROUTE_SQRT_LIMIT_INVALID")

    # The sole frozen ABI implementation receives the complete direct route.
    # Its expected SHA comes from the original journal; byte length comes from
    # the selected event. No cd0 and no caller-supplied BOUND flag is trusted.
    build_record = {
        "event_id": event_id, "block": block, "route": route,
        "amount": str(amount), "minProfit": str(min_profit), "deadline": deadline,
        "maxBlock": max_block, "hash": journal_sha, "bytes": expected_len,
    }
    rebuilt = frozen_build(build_record)
    if rebuilt.get("bound_status") != "BOUND" or rebuilt.get("missing_fields") != []:
        _fail("BRIDGE_BUILD_NOT_BOUND")
    calldata = rebuilt.get("final_calldata_hex")
    if not isinstance(calldata, str) or not re.fullmatch(r"0x(?:[0-9a-fA-F]{2})+", calldata):
        _fail("BRIDGE_FINAL_CALLDATA_INVALID")
    raw = bytes.fromhex(calldata[2:])
    actual_sha = hashlib.sha256(raw).hexdigest()
    if (actual_sha != journal_sha or len(raw) != expected_len
            or actual_sha != output_sha or len(raw) != _int(output.get("bytes"), "BRIDGE_OUTPUT_LENGTH_INVALID")):
        _fail("BRIDGE_FINAL_HASH_OR_LENGTH_MISMATCH")
    authoritative_hex = output.get("final_calldata_hex")
    if not isinstance(authoritative_hex, str) or calldata.lower() != authoritative_hex.lower():
        _fail("BRIDGE_AUTHORITATIVE_BYTES_MISMATCH")
    if output.get("bound_status") != "BOUND" or output.get("missing_fields") != [] or output.get("reason") is not None:
        _fail("BRIDGE_SOURCE_OUTPUT_NOT_BOUND")

    plan = frozen_decode_plan(calldata)
    if (int(plan["amount_in_wei"]) != amount or int(plan["min_profit_wei"]) != min_profit
            or int(plan["deadline"]) != deadline or int(plan["max_block_number"]) != max_block):
        _fail("BRIDGE_DECODED_FIELDS_MISMATCH")
    if (not _same_address(output.get("owner"), rebuilt.get("owner"))
            or not _same_address(output.get("target"), rebuilt.get("target"))
            or _int(output.get("value0"), "BRIDGE_VALUE_INVALID") != 0):
        _fail("BRIDGE_OWNER_TARGET_OR_VALUE_MISMATCH")

    return {
        "event_id": event_id, "block": block, "sha256": actual_sha, "bytes": len(raw),
        "calldata": calldata, "owner": rebuilt["owner"], "target": rebuilt["target"], "value0": 0,
        "amount_wei": amount, "min_profit_wei": int(plan["min_profit_wei"]),
        "deadline": int(plan["deadline"]), "max_block": int(plan["max_block_number"]),
        "bound_status": "BOUND", "bridge_sha256": FROZEN_BRIDGE_SHA256,
    }

def verify_posthoc_records(records: Any) -> list[dict[str, Any]]:
    """POSTHOC validates every would-send record with the same frozen builder."""
    if not isinstance(records, list) or not records:
        _fail("POSTHOC_BRIDGE_RECORDS_REQUIRED")
    summaries = []
    seen = set()
    for item in records:
        proof = bind_posthoc_record(item)
        if proof["event_id"] in seen:
            _fail("POSTHOC_BRIDGE_DUPLICATE_EVENT")
        seen.add(proof["event_id"])
        summaries.append({k: proof[k] for k in (
            "event_id", "block", "sha256", "bytes", "amount_wei", "min_profit_wei",
            "deadline", "max_block", "bound_status", "bridge_sha256")})
    return summaries

def bind_sender_record(item: Any, *, prepared_block: Any, now_epoch: Any,
                       provided_calldata: Any = None) -> dict[str, Any]:
    """Return final bridge calldata only if sender N+1 and TTL policy pass."""
    proof = bind_posthoc_record(item)
    block = _int(prepared_block, "BRIDGE_PREPARED_BLOCK_INVALID")
    now = _int(now_epoch, "BRIDGE_NOW_INVALID")
    if block != proof["block"]:
        _fail("BRIDGE_PREPARED_BLOCK_MISMATCH")
    if proof["deadline"] <= now:
        _fail("BRIDGE_DEADLINE_EXPIRED")
    if provided_calldata is not None and (
            not isinstance(provided_calldata, str) or provided_calldata.lower() != proof["calldata"].lower()):
        _fail("BRIDGE_CALLDATA_OVERRIDE_MISMATCH")
    if proof["max_block"] != block + 1:
        _fail("BRIDGE_MAX_BLOCK_NOT_N_PLUS_ONE")
    return proof


MAX_BLOCK_WORD_OFFSET = 4 + 32 * 6

def bind_sender_record_tightened(item: Any, *, observed_head: Any, now_epoch: Any,
                                 provided_original_calldata: Any = None,
                                 provided_transformed_calldata: Any = None) -> dict[str, Any]:
    """Prove original BOUND bytes, then reduce only maxBlock to observed_head + 1."""
    proof = bind_posthoc_record(item)
    head = _int(observed_head, "BRIDGE_OBSERVED_HEAD_INVALID")
    now = _int(now_epoch, "BRIDGE_NOW_INVALID")
    if head < proof["block"]:
        _fail("BRIDGE_OBSERVED_HEAD_BEFORE_SOURCE_BLOCK")
    if proof["deadline"] <= now:
        _fail("BRIDGE_DEADLINE_EXPIRED")
    if provided_original_calldata is not None and (not isinstance(provided_original_calldata, str)
            or provided_original_calldata.lower() != proof["calldata"].lower()):
        _fail("BRIDGE_ORIGINAL_CALLDATA_MISMATCH")
    tightened_max = head + 1
    if tightened_max > proof["max_block"]:
        _fail("BRIDGE_MAX_BLOCK_CANNOT_BE_TIGHTENED_WITHIN_SOURCE_BOUND")
    original_raw = bytes.fromhex(proof["calldata"][2:])
    if len(original_raw) < MAX_BLOCK_WORD_OFFSET + 32:
        _fail("BRIDGE_MAX_BLOCK_WORD_MISSING")
    before = frozen_decode_plan(proof["calldata"])
    if int(before["max_block_number"]) != proof["max_block"]:
        _fail("BRIDGE_ORIGINAL_MAX_BLOCK_DECODE_MISMATCH")
    transformed_raw = bytearray(original_raw)
    transformed_raw[MAX_BLOCK_WORD_OFFSET:MAX_BLOCK_WORD_OFFSET + 32] = tightened_max.to_bytes(32, "big")
    transformed = "0x" + bytes(transformed_raw).hex()
    after = frozen_decode_plan(transformed)
    if after != dict(before, max_block_number=tightened_max) or transformed_raw[:4] != original_raw[:4]:
        _fail("BRIDGE_TRANSFORM_CHANGED_PROTECTED_FIELD")
    transformed_sha = hashlib.sha256(bytes(transformed_raw)).hexdigest()
    if provided_transformed_calldata is not None and (not isinstance(provided_transformed_calldata, str)
            or provided_transformed_calldata.lower() != transformed.lower()):
        _fail("BRIDGE_TRANSFORMED_CALLDATA_MISMATCH")
    return {**proof, "observed_head": head, "original_calldata": proof["calldata"],
        "original_sha256": proof["sha256"], "original_bytes": proof["bytes"],
        "transformed_calldata": transformed, "transformed_sha256": transformed_sha,
        "transformed_bytes": len(transformed_raw), "transformed_max_block": tightened_max,
        "field_diff": {"max_block_number": {"before": proof["max_block"], "after": tightened_max}},
        "deadline_before": proof["deadline"], "deadline_after": int(after["deadline"]),
        "selector_before": original_raw[:4].hex(), "selector_after": bytes(transformed_raw[:4]).hex(),
        "decoded_fields_before": before, "decoded_fields_after": after,
        "bound_status": "ORIGINAL_BOUND_TRANSFORMED_UNSIGNED"}
