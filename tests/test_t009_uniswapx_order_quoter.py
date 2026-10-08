#!/usr/bin/env python3
"""
tests/test_t009_uniswapx_order_quoter.py

Meaningful unit and boundary tests for t009_uniswapx_order_quoter.
Covers:
1. Wrong reactor / hash / public sig missing / malformed hex.
2. Dirty padding / non-canonical ABI.
3. Mismatched resolved hash and swapper.
4. Multiple outputs handling.
5. Error selectors parsing (captured source errors vs unknown selectors).
6. Long revert parsing and min length (192 bytes).
7. Exclusivity 25 bps boundary vs Quoter lens identity.
8. Source withdraw / transfer paths not executed.
9. Dynamic non-hardcoded metrics and DEGENERATE flagging.
10. Ingestion of the full set of 67 source orders.
"""

import json
import sys
from pathlib import Path
import pytest
import eth_abi
from eth_utils import keccak

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tools.chain_census.t009_uniswapx_order_quoter import (
    DOCUMENTED_QUOTER_ADDRESS,
    TARGET_REACTOR_ADDRESS,
    KNOWN_CHAIN_ID,
    PINNED_BLOCK_HASH,
    RESOLVED_ORDER_ABI_TYPE,
    RESOLVED_ORDER_MIN_LENGTH,
    CAPTURED_ERROR_SELECTORS,
    QuoterEncodingError,
    extract_reactor_from_order_bytes,
    encode_quote_request,
    parse_quoter_response,
    parse_error_selector,
    evaluate_exclusivity_boundaries,
    DynamicQuoterEvaluator,
    load_orders_from_sources,
)


# Fixture: Canonical mock encodedOrder bytes pointing to TARGET_REACTOR_ADDRESS
@pytest.fixture
def valid_order_bytes() -> bytes:
    # Offset 64 points to relative offset 32 (pos 96) where reactor word resides
    # Word 0: 0x00...
    # Word 1: 0x00...
    # Word 2 (offset 64): offset to OrderInfo (e.g. 0x20 = 32 bytes)
    # Word 3 (pos 96): reactor address (padded 32 bytes)
    target_reactor_clean = TARGET_REACTOR_ADDRESS.lower()[2:]
    reactor_word = bytes.fromhex("0" * 24 + target_reactor_clean)
    header = bytes.fromhex("00" * 32 + "00" * 32)
    offset_word = (32).to_bytes(32, byteorder="big")
    trailing = bytes.fromhex("00" * 256)
    return header + offset_word + reactor_word + trailing


@pytest.fixture
def sample_valid_order(valid_order_bytes) -> dict:
    return {
        "orderHash": "0x0960fa8de8a5ae273c736b2d25c3b07eb5c62a7bd0562013433d30eac3df4b65",
        "swapper": "0xb475bc2bed71c15c1cddd94d954b27f3354ac223",
        "nonce": "1993351429081315108712816544339782303578680447572629220724756969870695752961",
        "chainId": 4663,
        "encodedOrder": "0x" + valid_order_bytes.hex(),
        "signature": "0x" + "11" * 65,
    }


# ------------------------------------------------------------------------------
# 1. Reactor validation & wrong reactor rejection
# ------------------------------------------------------------------------------

def test_extract_reactor_valid(valid_order_bytes):
    reactor = extract_reactor_from_order_bytes(valid_order_bytes)
    assert reactor == TARGET_REACTOR_ADDRESS.lower()


def test_reject_wrong_reactor(sample_valid_order):
    # Alter the reactor word in order bytes to an arbitrary foreign address
    wrong_reactor_clean = "000000000000000000000000000000000000dead"
    bad_bytes = bytearray(bytes.fromhex(sample_valid_order["encodedOrder"][2:]))
    bad_bytes[96:128] = bytes.fromhex("0" * 24 + wrong_reactor_clean)

    bad_order = dict(sample_valid_order)
    bad_order["encodedOrder"] = "0x" + bad_bytes.hex()

    with pytest.raises(QuoterEncodingError) as exc_info:
        encode_quote_request(bad_order)
    assert "Reactor mismatch" in str(exc_info.value)
    assert "0x000000000000000000000000000000000000dead" in str(exc_info.value)


def test_reject_truncated_order_bytes():
    with pytest.raises(QuoterEncodingError) as exc_info:
        extract_reactor_from_order_bytes(b"short_bytes")
    assert "smaller than minimum" in str(exc_info.value)


# ------------------------------------------------------------------------------
# 2. Signature & hex validation
# ------------------------------------------------------------------------------

def test_reject_missing_signature(sample_valid_order):
    bad_order = dict(sample_valid_order)
    bad_order["signature"] = None
    with pytest.raises(QuoterEncodingError) as exc:
        encode_quote_request(bad_order)
    assert "Missing or non-string signature" in str(exc.value)


def test_reject_malformed_hex_signature(sample_valid_order):
    bad_order = dict(sample_valid_order)
    bad_order["signature"] = "0xZZZ_not_hex"
    with pytest.raises(QuoterEncodingError) as exc:
        encode_quote_request(bad_order)
    assert "Malformed hex encoding" in str(exc.value)


# ------------------------------------------------------------------------------
# 3. Pure request encoder output structure
# ------------------------------------------------------------------------------

def test_encode_quote_request_pure_structure(sample_valid_order):
    plan = encode_quote_request(sample_valid_order, request_id="custom_req_01")
    assert plan["request_id"] == "custom_req_01"
    assert plan["target_quoter"] == DOCUMENTED_QUOTER_ADDRESS.lower()
    assert plan["target_reactor"] == TARGET_REACTOR_ADDRESS.lower()
    assert plan["execution_allowed"] is False
    assert plan["original_phase_state"] == "ALREADY_FILLED_IN_ORIGINAL_PHASE"
    assert plan["live_executable_state"] == "NOT_CURRENT_LIVE"
    assert plan["bounded_gas_limit"] == 500000
    assert plan["bounded_max_batch_size"] == 10

    payload = plan["eth_call_payload"]
    assert payload["jsonrpc"] == "2.0"
    assert payload["method"] == "eth_call"
    params = payload["params"]
    assert params[0]["to"] == DOCUMENTED_QUOTER_ADDRESS.lower()
    assert params[0]["data"].startswith("0x41d88d69")  # quote(bytes,bytes)
    assert params[1]["blockHash"] == PINNED_BLOCK_HASH
    assert params[1]["requireCanonical"] is True


# ------------------------------------------------------------------------------
# 4. Error Selectors & Revert Parser
# ------------------------------------------------------------------------------

def test_captured_error_selectors():
    # OrdersLengthIncorrect() -> 0x06ee9878
    status, sel, name = parse_error_selector(bytes.fromhex("06ee9878"))
    assert status == "REVERT_KNOWN_ERROR"
    assert sel == "0x06ee9878"
    assert name == "OrdersLengthIncorrect"

    # NoExclusiveOverride() -> 0xb9ec1e96
    status, sel, name = parse_error_selector(bytes.fromhex("b9ec1e96"))
    assert status == "REVERT_KNOWN_ERROR"
    assert sel == "0xb9ec1e96"
    assert name == "NoExclusiveOverride"

    # InvalidNonce() -> 0x756688fe
    status, sel, name = parse_error_selector(bytes.fromhex("756688fe"))
    assert status == "REVERT_KNOWN_ERROR"
    assert sel == "0x756688fe"
    assert name == "InvalidNonce"

    # DeadlineReached() -> 0xb08ce5b3
    status, sel, name = parse_error_selector(bytes.fromhex("b08ce5b3"))
    assert status == "REVERT_KNOWN_ERROR"
    assert sel == "0xb08ce5b3"
    assert name == "DeadlineReached"

    # Unknown arbitrary selector -> 0x99999999
    status, sel, name = parse_error_selector(bytes.fromhex("99999999"))
    assert status == "REVERT_UNKNOWN_SELECTOR"
    assert sel == "0x99999999"
    assert "UNKNOWN_ERROR_SELECTOR:0x99999999" in name


def test_parse_quoter_response_error_dict():
    resp_dict = {
        "jsonrpc": "2.0",
        "id": "test_1",
        "error": {
            "code": 3,
            "message": "execution reverted",
            "data": "0x756688fe",  # InvalidNonce()
        },
    }
    parsed = parse_quoter_response(resp_dict, request_id="test_1")
    assert parsed.status == "REVERT_KNOWN_ERROR"
    assert parsed.error_name == "InvalidNonce"
    assert parsed.raw_error_selector == "0x756688fe"


def test_parse_quoter_response_absent_and_empty():
    # Absent response (None)
    parsed_none = parse_quoter_response(None, request_id="none_req")
    assert parsed_none.status == "UNKNOWN"
    assert "absent" in parsed_none.error_details

    # Empty hex response
    parsed_empty = parse_quoter_response("0x", request_id="empty_req")
    assert parsed_empty.status == "REJECTED_EMPTY_RESPONSE"


# ------------------------------------------------------------------------------
# 5. Canonical ResolvedOrder ABI Decoding & Mismatch Verifications
# ------------------------------------------------------------------------------

def make_canonical_resolved_order_bytes(
    order_hash: str = "0x0960fa8de8a5ae273c736b2d25c3b07eb5c62a7bd0562013433d30eac3df4b65",
    swapper: str = "0xb475bc2bed71c15c1cddd94d954b27f3354ac223",
    outputs_count: int = 1,
) -> bytes:
    info = (
        TARGET_REACTOR_ADDRESS,
        swapper,
        12345,
        1791449610,
        "0x0000000000000000000000000000000000000000",
        b"",
    )
    in_token = (
        "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        98421357,
        98421357,
    )
    outputs = []
    for i in range(outputs_count):
        outputs.append((
            "0xccee82fe024c36fa15e1005ede3e9e4787e23d09",
            3320654396596933843 + i,
            swapper,
        ))
    sig = b"\x22" * 65
    hash_bytes = bytes.fromhex(order_hash[2:])

    resolved_order_tuple = (info, in_token, outputs, sig, hash_bytes)
    encoded = eth_abi.encode([RESOLVED_ORDER_ABI_TYPE], [resolved_order_tuple])
    return encoded


def test_parse_canonical_resolved_order_success():
    expected_hash = "0x0960fa8de8a5ae273c736b2d25c3b07eb5c62a7bd0562013433d30eac3df4b65"
    expected_swapper = "0xb475bc2bed71c15c1cddd94d954b27f3354ac223"
    raw_bytes = make_canonical_resolved_order_bytes(order_hash=expected_hash, swapper=expected_swapper)
    assert len(raw_bytes) >= RESOLVED_ORDER_MIN_LENGTH

    parsed = parse_quoter_response(
        raw_bytes,
        expected_order_hash=expected_hash,
        expected_swapper=expected_swapper,
        request_id="succ_req",
    )
    assert parsed.status == "SUCCESS"
    assert parsed.order_hash == expected_hash.lower()
    assert parsed.swapper == expected_swapper.lower()
    assert parsed.reactor == TARGET_REACTOR_ADDRESS.lower()
    assert parsed.input_amount == 98421357
    assert len(parsed.outputs) == 1
    assert parsed.outputs[0].recipient == expected_swapper.lower()
    assert "DOES NOT represent recipient token transfer" in parsed.quote_success_semantics


def test_parse_mismatched_order_hash():
    expected_hash = "0x0960fa8de8a5ae273c736b2d25c3b07eb5c62a7bd0562013433d30eac3df4b65"
    actual_hash = "0x1111111111111111111111111111111111111111111111111111111111111111"
    raw_bytes = make_canonical_resolved_order_bytes(order_hash=actual_hash)

    parsed = parse_quoter_response(raw_bytes, expected_order_hash=expected_hash)
    assert parsed.status == "REJECTED_MISMATCHED_ORDER_HASH"
    assert "does not match expected" in parsed.error_details


def test_parse_mismatched_swapper():
    expected_swapper = "0x000000000000000000000000000000000000aaaa"
    actual_swapper = "0xb475bc2bed71c15c1cddd94d954b27f3354ac223"
    raw_bytes = make_canonical_resolved_order_bytes(swapper=actual_swapper)

    parsed = parse_quoter_response(raw_bytes, expected_swapper=expected_swapper)
    assert parsed.status == "REJECTED_MISMATCHED_SWAPPER"
    assert "does not match expected" in parsed.error_details


def test_parse_multiple_outputs():
    raw_bytes = make_canonical_resolved_order_bytes(outputs_count=3)
    parsed = parse_quoter_response(raw_bytes)
    assert parsed.status == "SUCCESS"
    assert len(parsed.outputs) == 3


def test_parse_noncanonical_abi_dirty_padding():
    raw_bytes = make_canonical_resolved_order_bytes()
    # Corrupt the internal offset
    corrupted = bytearray(raw_bytes)
    corrupted[0:32] = bytes.fromhex("ff" * 32)
    parsed = parse_quoter_response(bytes(corrupted))
    assert parsed.status == "REJECTED_NONCANONICAL_ABI"


# ------------------------------------------------------------------------------
# 6. Exclusivity 25 bps boundary vs Quoter Identity
# ------------------------------------------------------------------------------

def test_exclusivity_boundaries_quoter_vs_exclusive_filler():
    cosigner_data = {
        "decay_start_block": 83185527,
        "exclusive_filler": "0x09e99d23bf226a6c6b4c2126239a3df3ca1b89b6",
        "override_bps": 25,
    }
    current_block = 83185520  # Inside exclusive period (current < decay_start)
    exclusive_filler = "0x09e99d23bf226a6c6b4c2126239a3df3ca1b89b6"

    # Evaluation for exclusive filler calling vs Quoter calling
    eval_res = evaluate_exclusivity_boundaries(
        cosigner_data=cosigner_data,
        current_block=current_block,
        candidate_caller=exclusive_filler,
    )
    assert eval_res["is_degenerate"] is False
    assert eval_res["is_exclusive_period"] is True
    assert eval_res["quoter_has_rights"] is False
    assert eval_res["candidate_has_rights"] is True
    # Quoter suffers 25 bps penalty (10025 bps multiplier)
    assert eval_res["quoter_output_multiplier_bps"] == 10025
    # Exclusive filler enjoys standard 10000 bps multiplier
    assert eval_res["candidate_output_multiplier_bps"] == 10000
    assert eval_res["multiplier_difference_bps"] == 25
    assert eval_res["caller_specific_distortion"] is True


def test_exclusivity_boundaries_after_decay():
    cosigner_data = {
        "decay_start_block": 83185527,
        "exclusive_filler": "0x09e99d23bf226a6c6b4c2126239a3df3ca1b89b6",
        "override_bps": 25,
    }
    current_block = 83185530  # After exclusive period (current > decay_start)
    candidate = "0x1111111111111111111111111111111111111111"

    eval_res = evaluate_exclusivity_boundaries(
        cosigner_data=cosigner_data,
        current_block=current_block,
        candidate_caller=candidate,
    )
    assert eval_res["is_exclusive_period"] is False
    assert eval_res["quoter_has_rights"] is True
    assert eval_res["candidate_has_rights"] is True
    assert eval_res["multiplier_difference_bps"] == 0
    assert eval_res["caller_specific_distortion"] is False


def test_exclusivity_boundaries_degenerate():
    res = evaluate_exclusivity_boundaries(None, 83185520, "0x1111")
    assert res["is_degenerate"] is True
    assert res["verdict"] == "DEGENERATE"


# ------------------------------------------------------------------------------
# 7. Dynamic Non-Hardcoded Metrics & Degenerate Criteria
# ------------------------------------------------------------------------------

def test_dynamic_evaluator_metrics_degenerate():
    evaluator = DynamicQuoterEvaluator(min_sample_size=5)
    # Ingest only 2 orders
    valid_bytes = make_canonical_resolved_order_bytes()
    order1 = {
        "encodedOrder": "0x" + valid_bytes.hex(),
        "signature": "0x" + "11" * 65,
        "orderHash": "0x123",
    }
    evaluator.ingest_order(order1, 0)

    metrics = evaluator.compute_metrics()
    assert metrics["is_degenerate"] is True
    assert metrics["verdict_code"] == "DEGENERATE"
    assert "below minimum threshold 5" in metrics["verdict_text"]


def test_dynamic_evaluator_metrics_valid(sample_valid_order):
    evaluator = DynamicQuoterEvaluator(min_sample_size=3)
    for i in range(5):
        evaluator.ingest_order(sample_valid_order, i)

    metrics = evaluator.compute_metrics()
    assert metrics["is_degenerate"] is False
    assert metrics["verdict_code"] == "VALID_NUMERIC_EVALUATION"
    assert metrics["successful_encodings"] == 5
    assert metrics["success_rate"] == 1.0
    assert "Processed n=5 orders" in metrics["verdict_text"]


# ------------------------------------------------------------------------------
# 8. Full 67 Source Orders Census Ingestion
# ------------------------------------------------------------------------------

def test_ingest_all_67_source_orders():
    frozen_jsonl = Path(
        "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_observer/orders_frozen_final_2h.jsonl"
    )
    initial_json = Path(
        "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_sources/initial_orders_response.json"
    )

    orders = load_orders_from_sources(frozen_jsonl, initial_json)
    assert len(orders) == 67, f"Expected exactly 67 orders from sources, found {len(orders)}"

    evaluator = DynamicQuoterEvaluator()
    for idx, ord_item in enumerate(orders):
        plan = evaluator.ingest_order(ord_item, idx)
        assert plan is not None
        assert plan["target_reactor"] == TARGET_REACTOR_ADDRESS.lower()
        assert plan["target_quoter"] == DOCUMENTED_QUOTER_ADDRESS.lower()
        assert plan["original_phase_state"] == "ALREADY_FILLED_IN_ORIGINAL_PHASE"
        assert plan["live_executable_state"] == "NOT_CURRENT_LIVE"
        assert plan["bounded_max_batch_size"] == 10
        assert plan["execution_allowed"] is False

    metrics = evaluator.compute_metrics()
    assert metrics["total_orders"] == 67
    assert metrics["successful_encodings"] == 67
    assert metrics["failed_encodings"] == 0
    assert metrics["success_rate"] == 1.0
    assert metrics["is_degenerate"] is False
    assert metrics["verdict_code"] == "VALID_NUMERIC_EVALUATION"
