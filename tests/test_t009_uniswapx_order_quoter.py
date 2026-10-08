#!/usr/bin/env python3
"""
tests/test_t009_uniswapx_order_quoter.py

Comprehensive test suite for t009_uniswapx_order_quoter.py.
Covers:
1. Canonical V3DutchOrder ABI decoding & reactor extraction (strict=True, no fallback).
2. Strict rejection of wrong reactor, non-canonical bytes, dirty padding, appended bytes, truncated bytes.
3. Strict verification of chainId (no default fallback to 4663; missing or wrong rejected).
4. Strict verification of signature (length 65 bytes, non-zero, hex).
5. Strict verification of nonce (missing or mismatch rejected).
6. Strict verification of swapper mismatch.
7. Strict calculation and verification of EIP-712 Order Hash.
8. Strict recovery and verification of cosigner from cosignature (flipped signature rejected).
9. Pure request encoder output structure with bounded gas (0x7a120 / 500000) inside eth_call params.
10. Dynamic fill classification via actual fill join (no hardcoded states).
11. Response parser verification of RPC envelope id linkage (mismatched id rejected).
12. Elimination of pseudo headhash; actual request fixed blockhash and method context linkage.
13. Response parser canonical re-encode validation (rejecting appended bytes and dirty padding).
14. Error selectors strict matching against captured sources (unknown selectors not guessed).
15. Exclusivity 25 bps boundary calculation vs Quoter caller identity.
16. Dynamic non-hardcoded metrics and DEGENERATE flagging for small samples.
17. Bounded generation of request plans (<= 10 plans).
18. End-to-end verification against authentic captured API orders and reconciliation fills.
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
    V3_DUTCH_ORDER_ABI_TYPE,
    CAPTURED_ERROR_SELECTORS,
    QuoterEncodingError,
    extract_reactor_from_order_bytes,
    encode_quote_request,
    parse_quoter_response,
    parse_error_selector,
    evaluate_exclusivity_boundaries,
    DynamicQuoterEvaluator,
    load_orders_from_sources,
    load_actual_fill_reconciliation,
    compute_v3_dutch_order_hash,
    recover_cosigner_address,
)


# Fixture: Loads genuine captured public API order from sources
@pytest.fixture
def sample_valid_order() -> dict:
    frozen_jsonl = Path(
        "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_observer/orders_frozen_final_2h.jsonl"
    )
    initial_json = Path(
        "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_sources/initial_orders_response.json"
    )
    orders = load_orders_from_sources(frozen_jsonl, initial_json)
    if orders:
        return dict(orders[0])
    raise RuntimeError("No source orders available for test fixture")


@pytest.fixture
def canonical_order_bytes(sample_valid_order) -> bytes:
    clean = sample_valid_order["encodedOrder"][2:]
    return bytes.fromhex(clean)


# ------------------------------------------------------------------------------
# 1. Reactor extraction, strict canonical rules, no fallback
# ------------------------------------------------------------------------------

def test_extract_reactor_valid(canonical_order_bytes):
    reactor = extract_reactor_from_order_bytes(canonical_order_bytes)
    assert reactor == TARGET_REACTOR_ADDRESS.lower()


def test_reject_wrong_reactor(sample_valid_order):
    bad_order = dict(sample_valid_order)
    data = bytes.fromhex(bad_order["encodedOrder"][2:])
    decoded = list(eth_abi.decode([V3_DUTCH_ORDER_ABI_TYPE], data, strict=True)[0])
    info = list(decoded[0])
    info[0] = "0x000000000000000000000000000000000000dead"
    decoded[0] = tuple(info)
    bad_bytes = eth_abi.encode([V3_DUTCH_ORDER_ABI_TYPE], [tuple(decoded)])
    bad_order["encodedOrder"] = "0x" + bad_bytes.hex()

    with pytest.raises(QuoterEncodingError) as exc_info:
        encode_quote_request(bad_order)
    assert "Reactor mismatch" in str(exc_info.value)
    assert "0x000000000000000000000000000000000000dead" in str(exc_info.value)


def test_reject_noncanonical_order_bytes_dirty_padding(canonical_order_bytes):
    raw = bytearray(canonical_order_bytes)
    # Corrupt zero padding inside the byte buffer
    raw[15] = 0x01
    with pytest.raises(QuoterEncodingError) as exc_info:
        extract_reactor_from_order_bytes(bytes(raw))
    assert "Non-canonical" in str(exc_info.value) or "decode failed" in str(exc_info.value)


def test_reject_noncanonical_order_bytes_appended(canonical_order_bytes):
    raw = canonical_order_bytes + b"\xde\xad\xbe\xef" * 4
    with pytest.raises(QuoterEncodingError) as exc_info:
        extract_reactor_from_order_bytes(raw)
    assert "re-encode length" in str(exc_info.value) or "decode failed" in str(exc_info.value)


def test_reject_truncated_order_bytes():
    with pytest.raises(QuoterEncodingError) as exc_info:
        extract_reactor_from_order_bytes(b"short_bytes")
    assert "below minimum required" in str(exc_info.value)


# ------------------------------------------------------------------------------
# 2. Strict Chain ID, Nonce, Swapper, Signature verification
# ------------------------------------------------------------------------------

def test_reject_missing_chain_id(sample_valid_order):
    bad_order = dict(sample_valid_order)
    del bad_order["chainId"]
    with pytest.raises(QuoterEncodingError) as exc:
        encode_quote_request(bad_order)
    assert "Missing chainId in order; default chain fallback strictly forbidden" in str(exc.value)


def test_reject_wrong_chain_id(sample_valid_order):
    bad_order = dict(sample_valid_order)
    bad_order["chainId"] = 1  # Ethereum mainnet, not 4663
    with pytest.raises(QuoterEncodingError) as exc:
        encode_quote_request(bad_order)
    assert "Chain ID mismatch: order specifies 1, strictly required 4663" in str(exc.value)


def test_reject_missing_signature(sample_valid_order):
    bad_order = dict(sample_valid_order)
    bad_order["signature"] = None
    with pytest.raises(QuoterEncodingError) as exc:
        encode_quote_request(bad_order)
    assert "Missing or non-string signature" in str(exc.value)


def test_reject_invalid_signature_length(sample_valid_order):
    bad_order = dict(sample_valid_order)
    bad_order["signature"] = "0x" + "aa" * 64  # 64 bytes instead of 65
    with pytest.raises(QuoterEncodingError) as exc:
        encode_quote_request(bad_order)
    assert "Invalid public signature length" in str(exc.value)


def test_reject_all_zero_signature(sample_valid_order):
    bad_order = dict(sample_valid_order)
    bad_order["signature"] = "0x" + "00" * 65
    with pytest.raises(QuoterEncodingError) as exc:
        encode_quote_request(bad_order)
    assert "all zero bytes" in str(exc.value)


def test_reject_missing_nonce(sample_valid_order):
    bad_order = dict(sample_valid_order)
    del bad_order["nonce"]
    with pytest.raises(QuoterEncodingError) as exc:
        encode_quote_request(bad_order)
    assert "Missing nonce in input order" in str(exc.value)


def test_reject_mismatched_nonce(sample_valid_order):
    bad_order = dict(sample_valid_order)
    bad_order["nonce"] = "999999999"
    with pytest.raises(QuoterEncodingError) as exc:
        encode_quote_request(bad_order)
    assert "Nonce mismatch" in str(exc.value)


def test_reject_mismatched_swapper(sample_valid_order):
    bad_order = dict(sample_valid_order)
    bad_order["swapper"] = "0x0000000000000000000000000000000000001234"
    with pytest.raises(QuoterEncodingError) as exc:
        encode_quote_request(bad_order)
    assert "Swapper mismatch" in str(exc.value)


def test_reject_mismatched_eip712_order_hash(sample_valid_order):
    bad_order = dict(sample_valid_order)
    bad_order["orderHash"] = "0x1111111111111111111111111111111111111111111111111111111111111111"
    with pytest.raises(QuoterEncodingError) as exc:
        encode_quote_request(bad_order)
    assert "Order hash mismatch" in str(exc.value)


def test_reject_flipped_cosignature(sample_valid_order):
    bad_order = dict(sample_valid_order)
    raw = bytes.fromhex(bad_order["encodedOrder"][2:])
    decoded = list(eth_abi.decode([V3_DUTCH_ORDER_ABI_TYPE], raw, strict=True)[0])
    # Flip bytes of cosignature
    orig_cosig = bytearray(decoded[6])
    orig_cosig[0] ^= 0xff
    decoded[6] = bytes(orig_cosig)
    bad_bytes = eth_abi.encode([V3_DUTCH_ORDER_ABI_TYPE], [tuple(decoded)])
    bad_order["encodedOrder"] = "0x" + bad_bytes.hex()

    with pytest.raises(QuoterEncodingError) as exc:
        encode_quote_request(bad_order)
    assert "Cosigner recovery failure" in str(exc.value)


# ------------------------------------------------------------------------------
# 3. Pure request encoder output structure & GasCap in payload
# ------------------------------------------------------------------------------

def test_encode_quote_request_pure_structure(sample_valid_order):
    plan = encode_quote_request(sample_valid_order, request_id="custom_req_01")
    assert plan["request_id"] == "custom_req_01"
    assert plan["request_method"] == "eth_call"
    assert plan["target_quoter"] == DOCUMENTED_QUOTER_ADDRESS.lower()
    assert plan["target_reactor"] == TARGET_REACTOR_ADDRESS.lower()
    assert plan["execution_allowed"] is False
    assert plan["original_phase_state"] == "UNCONFIRMED_FILL_IN_ORIGINAL_PHASE"
    assert plan["live_executable_state"] == "NOT_CURRENT_LIVE"
    assert plan["bounded_gas_limit"] == 500000
    assert plan["request_gas"] == 500000
    assert plan["bounded_max_batch_size"] == 10
    assert plan["request_fixed_block_hash"] == PINNED_BLOCK_HASH

    payload = plan["eth_call_payload"]
    assert payload["jsonrpc"] == "2.0"
    assert payload["id"] == "custom_req_01"
    assert payload["method"] == "eth_call"
    params = payload["params"]
    # Check that bounded gas is explicitly written into eth_call params
    assert params[0]["to"] == DOCUMENTED_QUOTER_ADDRESS.lower()
    assert params[0]["data"].startswith("0x41d88d69")
    assert params[0]["gas"] == "0x7a120"  # hex(500000)
    assert params[1]["blockHash"] == PINNED_BLOCK_HASH
    assert params[1]["requireCanonical"] is True


def test_encode_quote_request_with_actual_fill_join(sample_valid_order):
    oh = sample_valid_order["orderHash"].lower()
    fill_map = {
        oh: {
            "order_hash": oh,
            "tx_hash": "0xfeedbeef",
            "block_number": 83185483,
            "filler": "0xfiller",
            "exclusive_filler": "0xexclusive",
        }
    }
    plan = encode_quote_request(sample_valid_order, fill_reconciliation_map=fill_map)
    assert plan["original_phase_state"] == "ALREADY_FILLED_IN_ORIGINAL_PHASE"
    assert plan["fill_evidence"]["is_matched_fill"] is True
    assert plan["fill_evidence"]["tx_hash"] == "0xfeedbeef"
    assert plan["fill_evidence"]["block_number"] == 83185483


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

    # Unknown arbitrary selector -> 0x99999999 (MUST NOT GUESS NAME)
    status, sel, name = parse_error_selector(bytes.fromhex("99999999"))
    assert status == "REVERT_UNKNOWN_SELECTOR"
    assert sel == "0x99999999"
    assert name is None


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


def test_parse_quoter_response_rpc_envelope_id_mismatch():
    resp_dict = {
        "jsonrpc": "2.0",
        "id": "wrong_id_999",
        "result": "0x",
    }
    parsed = parse_quoter_response(resp_dict, request_id="expected_id_111")
    assert parsed.status == "REJECTED_MISMATCHED_REQUEST_ID"
    assert "RPC envelope id mismatch" in parsed.error_details


def test_parse_quoter_response_absent_and_empty():
    parsed_none = parse_quoter_response(None, request_id="none_req")
    assert parsed_none.status == "UNKNOWN"
    assert "absent" in parsed_none.error_details

    parsed_empty = parse_quoter_response("0x", request_id="empty_req")
    assert parsed_empty.status == "REJECTED_EMPTY_RESPONSE"


# ------------------------------------------------------------------------------
# 5. Canonical ResolvedOrder ABI Decoding & Appended/Dirty Padding Rejection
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


def test_parse_canonical_resolved_order_success_no_fake_headhash():
    expected_hash = "0x0960fa8de8a5ae273c736b2d25c3b07eb5c62a7bd0562013433d30eac3df4b65"
    expected_swapper = "0xb475bc2bed71c15c1cddd94d954b27f3354ac223"
    raw_bytes = make_canonical_resolved_order_bytes(order_hash=expected_hash, swapper=expected_swapper)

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
    assert parsed.request_fixed_block_hash == PINNED_BLOCK_HASH
    assert parsed.request_method == "eth_call"
    assert not hasattr(parsed, "head_hash")  # Removed fake headhash!
    assert parsed.input_amount == 98421357
    assert len(parsed.outputs) == 1
    assert "DOES NOT represent recipient token transfer" in parsed.quote_success_semantics


def test_parse_reject_appended_bytes():
    raw_bytes = make_canonical_resolved_order_bytes()
    bad_bytes = raw_bytes + b"\xde\xad\xbe\xef" * 8
    parsed = parse_quoter_response(bad_bytes, request_id="append_req")
    assert parsed.status == "REJECTED_APPENDED_BYTES"
    assert "trailing appended bytes" in parsed.error_details


def test_parse_reject_dirty_padding():
    raw_bytes = bytearray(make_canonical_resolved_order_bytes())
    # Corrupt internal padding
    raw_bytes[15] = 0x01
    parsed = parse_quoter_response(bytes(raw_bytes), request_id="dirty_req")
    assert parsed.status in {"REJECTED_DIRTY_PADDING", "REJECTED_NONCANONICAL_ABI"}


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

    eval_res = evaluate_exclusivity_boundaries(
        cosigner_data=cosigner_data,
        current_block=current_block,
        candidate_caller=exclusive_filler,
    )
    assert eval_res["is_degenerate"] is False
    assert eval_res["is_exclusive_period"] is True
    assert eval_res["quoter_has_rights"] is False
    assert eval_res["candidate_has_rights"] is True
    assert eval_res["quoter_output_multiplier_bps"] == 10025
    assert eval_res["candidate_output_multiplier_bps"] == 10000
    assert eval_res["multiplier_difference_bps"] == 25
    assert eval_res["caller_specific_distortion"] is True


def test_exclusivity_boundaries_after_decay():
    cosigner_data = {
        "decay_start_block": 83185527,
        "exclusive_filler": "0x09e99d23bf226a6c6b4c2126239a3df3ca1b89b6",
        "override_bps": 25,
    }
    current_block = 83185530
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
# 7. Dynamic Non-Hardcoded Metrics & Degenerate Criteria & Bounded Plans
# ------------------------------------------------------------------------------

def test_dynamic_evaluator_metrics_degenerate():
    evaluator = DynamicQuoterEvaluator(min_sample_size=5)
    # Ingest 2 invalid orders
    evaluator.ingest_order({"invalid": True}, 0)
    evaluator.ingest_order({"invalid": True}, 1)

    metrics = evaluator.compute_metrics()
    assert metrics["is_degenerate"] is True
    assert metrics["verdict_code"] == "DEGENERATE"
    assert "below minimum threshold 5" in metrics["verdict_text"]


def test_dynamic_evaluator_metrics_valid_bounded_plans(sample_valid_order):
    evaluator = DynamicQuoterEvaluator(min_sample_size=3, max_plans=2)
    for i in range(5):
        evaluator.ingest_order(sample_valid_order, i)

    metrics = evaluator.compute_metrics()
    assert metrics["is_degenerate"] is False
    assert metrics["verdict_code"] == "VALID_NUMERIC_EVALUATION"
    assert metrics["successful_encodings"] == 5
    assert metrics["success_rate"] == 1.0
    assert len(evaluator.plans) == 2  # Bounded to max_plans=2!
    assert "cap<=2" in metrics["verdict_text"]


# ------------------------------------------------------------------------------
# 8. Full Census with authentic source inputs & Fill join
# ------------------------------------------------------------------------------

def test_actual_source_hash_verification_with_real_api_orders():
    frozen_jsonl = Path(
        "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_observer/orders_frozen_final_2h.jsonl"
    )
    initial_json = Path(
        "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_sources/initial_orders_response.json"
    )
    reconcil_path = Path(
        "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_primary_final_fill_reconciliation.json"
    )

    orders = load_orders_from_sources(frozen_jsonl, initial_json)
    fill_map = load_actual_fill_reconciliation(reconcil_path)
    assert len(orders) == 67
    assert len(fill_map) == 67

    evaluator = DynamicQuoterEvaluator(max_plans=10, fill_reconciliation_map=fill_map)
    for idx, ord_item in enumerate(orders):
        plan = evaluator.ingest_order(ord_item, idx)
        assert plan is not None
        assert plan["target_reactor"] == TARGET_REACTOR_ADDRESS.lower()
        assert plan["target_quoter"] == DOCUMENTED_QUOTER_ADDRESS.lower()
        assert plan["chain_id"] == KNOWN_CHAIN_ID
        assert plan["request_gas"] == 500000
        assert plan["eth_call_payload"]["params"][0]["gas"] == "0x7a120"
        assert plan["original_phase_state"] == "ALREADY_FILLED_IN_ORIGINAL_PHASE"
        assert plan["fill_evidence"]["is_matched_fill"] is True
        assert plan["live_executable_state"] == "NOT_CURRENT_LIVE"
        assert plan["execution_allowed"] is False

    metrics = evaluator.compute_metrics()
    assert metrics["total_orders"] == 67
    assert metrics["successful_encodings"] == 67
    assert metrics["failed_encodings"] == 0
    assert metrics["success_rate"] == 1.0
    assert metrics["bounded_plans_count"] == 10  # Strictly bounded <= 10!
    assert metrics["matched_fills_count"] == 67
    assert metrics["fill_match_rate"] == 1.0
    assert metrics["is_degenerate"] is False
    assert metrics["verdict_code"] == "VALID_NUMERIC_EVALUATION"
