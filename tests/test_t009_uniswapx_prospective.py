#!/usr/bin/env python3
"""
tests/test_t009_uniswapx_prospective.py

Comprehensive unit tests and injected fixtures for T009 UniswapX Prospective Order Census.
Covers all strict acceptance criteria:
1. repeatedorder: deduplication skips on-chain collection.
2. malformedorder: invalid hex, dirty padding, and corrupted ABI rejection.
3. responsetimestamp: finished_epoch capture and verification.
4. order filled or nonceused: Permit2 bitmap used bit detection.
5. Quoter revert: authentic source error selectors (0x756688fe InvalidNonce) vs unknown selectors.
6. timeout-budget clamp: single call timeout clamped <= 25s, budget exhaustion.
7. P4 flip: dynamic P4 supplier flip between requests interrupts immediately.
8. health stale: health denial, latency > 1.0s, and future clock skew.
9. ID or hash mismatch: JSON-RPC ID mismatch and terminal head hash/number mismatch.
10. budget exhaustion: RPC limit 5000 / duration 3600s boundary.
11. samehash stage: consistency of blockHash and number across all collection stages.
12. dynamic evaluator: DEGENERATE on zero denominator or small sample (n < 5), assembled sentences.
13. None health: missing health status (None) fails closed immediately.
14. timeouts actually passed: transport explicitly receives clamped timeout_s parameter.
15. transport raises budgets: exceptions in transport consume RPC budget and record raw attempts.
16. nonce error and short word: bitmap error or short word yields UNKNOWN, never false-clean.
17. permit2 code empty: missing contract code fails closed, never verified.
18. chain wrong & identity/hash/cosigner flips: rejects mismatched chainId, reactor, swapper, nonce, EIP-712 hash, and cosigner.
19. offline ingestion of authentic 4 raw nonce-used records from primary reconciliation.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
import pytest
import eth_abi
from eth_account import Account
from eth_utils import keccak

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tools.chain_census.t009_uniswapx_prospective import (
    DOCUMENTED_QUOTER_ADDRESS,
    TARGET_REACTOR_ADDRESS,
    PERMIT2_ADDRESS,
    KNOWN_CHAIN_ID,
    KNOWN_CHAIN_ID_HEX,
    SINGLE_CALL_MAX_TIMEOUT,
    MAX_RESEARCH_RPC,
    V3_DUTCH_ORDER_ABI_TYPE,
    V3_POOL_SELECTORS,
    CAPTURED_ERROR_SELECTORS,
    _COSIGNER_DATA_ABI,
    HealthStatus,
    ProspectiveMeasurementProducer,
    DynamicProspectiveEvaluator,
    ProspectiveMetrics,
    HealthDeniedError,
    HeadStaleError,
    P4WindowStopError,
    MalformedOrderError,
    IdMismatchError,
    HashMismatchError,
    BudgetExhaustedError,
    TimeoutBudgetClampError,
    Permit2CodeEmptyError,
    ProspectiveError,
    verify_health_gate,
    compute_v3_dutch_order_hash,
    recover_cosigner_address,
    decode_and_verify_canonical_order,
    parse_error_selector,
    compute_tick_bitmap_params,
)


# ==============================================================================
# Helper Fixtures: Canonical Mock Orders with Mathematical EIP-712 Signatures
# ==============================================================================

MOCK_COSIGNER_PRIVKEY = "0x" + "22" * 32
mock_cosigner_acc = Account.from_key(MOCK_COSIGNER_PRIVKEY)
MOCK_COSIGNER_ADDR = mock_cosigner_acc.address.lower()


def make_canonical_order_dict(
    swapper: str = "0x1111111111111111111111111111111111111111",
    reactor: str = TARGET_REACTOR_ADDRESS,
    nonce: int = 12345,
    token_in: str = "0x2222222222222222222222222222222222222222",
    token_out: str = "0x3333333333333333333333333333333333333333",
    chain_id: int = KNOWN_CHAIN_ID,
    cosigner_acc: Account = mock_cosigner_acc,
) -> Dict[str, Any]:
    """Generates an authentic mathematical V3 Dutch order with valid EIP-712 and cosigner signature."""
    order_info = (
        reactor,
        swapper,
        nonce,
        1791458925,  # deadline
        "0x0000000000000000000000000000000000000000",
        b"",
    )
    cosigner_addr = cosigner_acc.address
    base_fee = 0
    curve = (0, [])
    input_token_struct = (token_in, 1000000, curve, 1000000, 0)
    output_token_struct = [(token_out, 2000000, curve, swapper, 2000000, 0)]
    cosigner_data = (83188879, "0xe0763177d7e80e290fc4fea055fae11f5024f687", 25, 0, [0])

    tuple_for_hash = (
        order_info,
        cosigner_addr,
        base_fee,
        input_token_struct,
        output_token_struct,
        cosigner_data,
        b"",
    )
    order_hash_bytes = compute_v3_dutch_order_hash(tuple_for_hash)

    digest = keccak(
        order_hash_bytes
        + eth_abi.encode(["uint256"], [chain_id])
        + eth_abi.encode([_COSIGNER_DATA_ABI], [cosigner_data])
    )
    cosig_raw = cosigner_acc.unsafe_sign_hash(digest).signature

    full_order = (
        order_info,
        cosigner_addr,
        base_fee,
        input_token_struct,
        output_token_struct,
        cosigner_data,
        cosig_raw,
    )
    raw_encoded = eth_abi.encode([V3_DUTCH_ORDER_ABI_TYPE], [full_order])

    return {
        "chainId": chain_id,
        "orderHash": "0x" + order_hash_bytes.hex().lower(),
        "swapper": swapper,
        "nonce": nonce,
        "encodedOrder": "0x" + raw_encoded.hex(),
        "signature": "0x" + ("11" * 65),
    }


def make_standard_mock_transport(
    head_hash: str = "0xe5786c13ea432eb3be55e39fc8d7b8a935a95bbb1870f3a729fe8a012926f269",
    bitmap_val: int = 0,
    quoter_result: str = "0x1234",
    quoter_error: Any = None,
    permit2_code: str = "0x60806040",
    record_timeouts: Optional[List[float]] = None,
) -> Any:
    def transport(req: Dict[str, Any], timeout_s: float = 25.0) -> Dict[str, Any]:
        if record_timeouts is not None:
            record_timeouts.append(timeout_s)

        m = req["method"]
        r_id = req["id"]
        if m == "eth_chainId":
            return {"jsonrpc": "2.0", "id": r_id, "result": KNOWN_CHAIN_ID_HEX}
        elif m == "eth_getBlockByNumber":
            return {
                "jsonrpc": "2.0",
                "id": r_id,
                "result": {"hash": head_hash, "number": "0x1000", "timestamp": "0x60000000"},
            }
        elif m == "eth_getBlockByHash":
            return {
                "jsonrpc": "2.0",
                "id": r_id,
                "result": {"hash": head_hash, "number": "0x1000"},
            }
        elif m == "eth_getCode":
            return {"jsonrpc": "2.0", "id": r_id, "result": permit2_code}
        elif m == "eth_call":
            to_addr = req["params"][0].get("to", "").lower()
            data = req["params"][0].get("data", "")
            if to_addr == PERMIT2_ADDRESS.lower():
                word_hex = hex(bitmap_val)[2:].rjust(64, "0")
                return {"jsonrpc": "2.0", "id": r_id, "result": "0x" + word_hex}
            elif to_addr == DOCUMENTED_QUOTER_ADDRESS.lower():
                if quoter_error:
                    return {"jsonrpc": "2.0", "id": r_id, "error": quoter_error}
                return {"jsonrpc": "2.0", "id": r_id, "result": quoter_result}
            elif data.startswith(V3_POOL_SELECTORS["slot0"]):
                res = eth_abi.encode(
                    ["uint160", "int24", "uint16", "uint16", "uint16", "uint8", "bool"],
                    [1000, 120, 0, 1, 1, 0, True]
                )
                return {"jsonrpc": "2.0", "id": r_id, "result": "0x" + res.hex()}
            return {"jsonrpc": "2.0", "id": r_id, "result": "0x" + "0" * 64}
        return {"jsonrpc": "2.0", "id": r_id, "result": "0x0"}

    return transport


# ==============================================================================
# Unit Test Cases
# ==============================================================================

def test_1_repeated_order_deduplication():
    order = make_canonical_order_dict()
    producer = ProspectiveMeasurementProducer(transport=make_standard_mock_transport())

    t0 = 1000.0
    h = HealthStatus(healthy=True, fail_closed=False, timestamp_wall=t0)
    rec1 = producer.process_order(order, 0, t0, health=h, clock=lambda: t0)
    assert rec1["status"] == "COLLECTED_COMPLETE"
    assert producer.new_orders_processed == 1

    rec2 = producer.process_order(order, 1, t0, health=h, clock=lambda: t0)
    assert rec2["status"] == "REPEATED_ORDER_SKIPPED"
    assert producer.new_orders_processed == 1


def test_2_malformed_order_dirty_padding_and_corrupt_hex():
    order = make_canonical_order_dict()
    # Append dirty non-canonical bytes
    order["encodedOrder"] = order["encodedOrder"] + "beef"
    with pytest.raises(MalformedOrderError) as excinfo:
        decode_and_verify_canonical_order(order)
    assert "dirty padding" in str(excinfo.value) or "Non-canonical" in str(excinfo.value)

    bad_hex_order = make_canonical_order_dict()
    bad_hex_order["encodedOrder"] = "0xnot_a_hex"
    with pytest.raises(MalformedOrderError):
        decode_and_verify_canonical_order(bad_hex_order)


def test_3_response_timestamp_tracking():
    order = make_canonical_order_dict()
    producer = ProspectiveMeasurementProducer(transport=make_standard_mock_transport())

    cur_time = 1000.0
    def clock():
        nonlocal cur_time
        cur_time += 0.05
        return cur_time

    h = HealthStatus(healthy=True, fail_closed=False, timestamp_wall=1000.0)
    rec = producer.process_order(order, api_poll_index=3, api_finished_epoch=999.5, health=h, clock=clock)

    assert rec["api_poll_index"] == 3
    assert rec["api_finished_epoch"] == 999.5
    assert rec["started_epoch"] > 999.5
    assert rec["finished_epoch"] >= rec["started_epoch"]


def test_4_permit2_nonce_already_used():
    order = make_canonical_order_dict(nonce=12345)
    # 12345: word_pos = 12345 >> 8 = 48, bit_pos = 12345 & 0xFF = 57
    bit_pos = 12345 & 0xFF
    bitmap_val = 1 << bit_pos

    producer = ProspectiveMeasurementProducer(
        transport=make_standard_mock_transport(bitmap_val=bitmap_val)
    )
    t = 1000.0
    rec = producer.process_order(
        order, 0, t, health=HealthStatus(healthy=True, fail_closed=False, timestamp_wall=t), clock=lambda: t
    )
    assert rec["permit2_checks"]["nonce_already_used"] is True
    assert rec["permit2_checks"]["nonce_status"] == "EXACT_WORD_PARSED"


def test_5_quoter_revert_known_and_unknown_selectors():
    # Test authentic 0x756688fe InvalidNonce selector
    order1 = make_canonical_order_dict()
    trans1 = make_standard_mock_transport(
        quoter_error={"code": 3, "message": "execution reverted", "data": "0x756688fe"}
    )
    producer1 = ProspectiveMeasurementProducer(transport=trans1)
    t = 1000.0
    rec1 = producer1.process_order(
        order1, 0, t, health=HealthStatus(healthy=True, fail_closed=False, timestamp_wall=t), clock=lambda: t
    )
    assert rec1["quoter_execution"]["status"] == "REVERT_KNOWN_ERROR"
    assert rec1["quoter_execution"]["selector"] == "0x756688fe"
    assert rec1["quoter_execution"]["error_name"] == "InvalidNonce"

    # Test unknown revert selector
    order2 = make_canonical_order_dict(nonce=999)
    trans2 = make_standard_mock_transport(
        quoter_error={"code": 3, "message": "execution reverted", "data": "0xdeadbeef"}
    )
    producer2 = ProspectiveMeasurementProducer(transport=trans2)
    rec2 = producer2.process_order(
        order2, 0, t, health=HealthStatus(healthy=True, fail_closed=False, timestamp_wall=t), clock=lambda: t
    )
    assert rec2["quoter_execution"]["status"] == "REVERT_UNKNOWN_SELECTOR"
    assert rec2["quoter_execution"]["selector"] == "0xdeadbeef"
    assert "UNKNOWN_ERROR_SELECTOR:0xdeadbeef" in rec2["quoter_execution"]["error_name"]


def test_6_timeout_budget_clamping():
    order = make_canonical_order_dict()
    producer = ProspectiveMeasurementProducer(transport=make_standard_mock_transport())

    t = 1000.0
    h = HealthStatus(healthy=True, fail_closed=False, timestamp_wall=t)

    # When order_remaining_budget <= 0, clamp error raised
    with pytest.raises(TimeoutBudgetClampError):
        producer._execute_rpc(
            "eth_chainId", [],
            health_supplier=lambda: h,
            order_remaining_budget=0.0,
            clock=lambda: t,
        )


def test_7_p4_window_flip_interruption():
    order = make_canonical_order_dict()
    producer = ProspectiveMeasurementProducer(transport=make_standard_mock_transport())

    t = 1000.0
    h = HealthStatus(healthy=True, fail_closed=False, timestamp_wall=t)
    rec = producer.process_order(order, 0, t, health=h, p4_window_active=True, clock=lambda: t)
    assert "FAILED_P4WindowStopError" in rec["status"]


def test_8_health_gate_stale_and_unhealthy():
    now = 1000.0

    # Stale > 1.0s
    stale_health = HealthStatus(healthy=True, fail_closed=False, timestamp_wall=998.5)
    with pytest.raises(HeadStaleError):
        verify_health_gate(stale_health, False, now)

    # Future clock skew
    future_health = HealthStatus(healthy=True, fail_closed=False, timestamp_wall=1002.0)
    with pytest.raises(HeadStaleError):
        verify_health_gate(future_health, False, now)

    # Unhealthy
    unhealthy = HealthStatus(healthy=False, fail_closed=False, timestamp_wall=now)
    with pytest.raises(HealthDeniedError):
        verify_health_gate(unhealthy, False, now)

    # Fail closed True
    fail_closed_h = HealthStatus(healthy=True, fail_closed=True, timestamp_wall=now)
    with pytest.raises(HealthDeniedError):
        verify_health_gate(fail_closed_h, False, now)


def test_9_id_mismatch_and_terminal_hash_mismatch():
    order = make_canonical_order_dict()

    # ID mismatch
    def id_mismatch_trans(req: Dict[str, Any], timeout_s: float = 25.0) -> Dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req["id"] + 999, "result": "0x1237"}

    producer1 = ProspectiveMeasurementProducer(transport=id_mismatch_trans)
    t = 1000.0
    rec1 = producer1.process_order(
        order, 0, t, health=HealthStatus(healthy=True, fail_closed=False, timestamp_wall=t), clock=lambda: t
    )
    assert "FAILED_IdMismatchError" in rec1["status"]

    # Terminal block hash mismatch
    def hash_mismatch_trans(req: Dict[str, Any], timeout_s: float = 25.0) -> Dict[str, Any]:
        m = req["method"]
        r_id = req["id"]
        if m == "eth_chainId":
            return {"jsonrpc": "2.0", "id": r_id, "result": KNOWN_CHAIN_ID_HEX}
        elif m == "eth_getBlockByNumber":
            return {"jsonrpc": "2.0", "id": r_id, "result": {"hash": "0xhead1", "number": "0x10"}}
        elif m == "eth_getBlockByHash":
            return {"jsonrpc": "2.0", "id": r_id, "result": {"hash": "0xhead2", "number": "0x10"}}
        elif m == "eth_getCode":
            return {"jsonrpc": "2.0", "id": r_id, "result": "0x6080"}
        return {"jsonrpc": "2.0", "id": r_id, "result": "0x0"}

    producer2 = ProspectiveMeasurementProducer(transport=hash_mismatch_trans)
    rec2 = producer2.process_order(
        order, 0, t, health=HealthStatus(healthy=True, fail_closed=False, timestamp_wall=t), clock=lambda: t
    )
    assert "FAILED_HashMismatchError" in rec2["status"]


def test_10_budget_exhaustion_bounds():
    producer = ProspectiveMeasurementProducer(transport=make_standard_mock_transport(), start_epoch=0.0)
    t = 1000.0
    h = HealthStatus(healthy=True, fail_closed=False, timestamp_wall=t)

    # RPC count limit reached
    producer.total_rpc_calls = MAX_RESEARCH_RPC
    with pytest.raises(BudgetExhaustedError):
        producer._execute_rpc("eth_chainId", [], health_supplier=lambda: h, clock=lambda: t)

    # Duration limit reached
    producer.total_rpc_calls = 0
    with pytest.raises(BudgetExhaustedError):
        producer._execute_rpc("eth_chainId", [], health_supplier=lambda: h, clock=lambda: 3601.0)


def test_11_same_hash_preserved_and_v3_planning():
    order = make_canonical_order_dict(
        token_in="0x2222222222222222222222222222222222222222",
        token_out="0x3333333333333333333333333333333333333333",
    )
    mock_pools = {
        "0xpool1": {
            "venue": "uniswap_v3",
            "is_v3": True,
            "token0": "0x2222222222222222222222222222222222222222",
            "token1": "0x3333333333333333333333333333333333333333",
            "tick_spacing": 60,
        }
    }

    producer = ProspectiveMeasurementProducer(
        transport=make_standard_mock_transport(),
        known_pools_metadata=mock_pools,
    )
    t = 1000.0
    rec = producer.process_order(
        order, 0, t, health=HealthStatus(healthy=True, fail_closed=False, timestamp_wall=t), clock=lambda: t
    )

    assert rec["status"] == "COLLECTED_COMPLETE"
    assert rec["same_hash_preserved"] is True
    assert rec["initial_head_hash"] == rec["terminal_head_hash"]
    assert rec["pinned_block_number"] == rec["terminal_head_number"]
    assert len(rec["v3_direct_routes"]) == 1

    route = rec["v3_direct_routes"][0]
    assert route["pool"] == "0xpool1"
    assert "planned_tick_bitmap_request" in route
    assert "planned_ticks_request" in route


def test_12_dynamic_evaluator_degenerate_and_assembled_sentences():
    # Empty set -> denominator == 0
    metrics_0 = DynamicProspectiveEvaluator.evaluate([])
    assert metrics_0.is_degenerate is True
    assert metrics_0.verdict_code == "DEGENERATE_ZERO_DENOMINATOR"
    assert "分母为0" in metrics_0.verdict_text

    # Small sample (n = 2 < 5) -> DEGENERATE
    sample_recs = [
        {"status": "COLLECTED_COMPLETE", "same_hash_preserved": True, "permit2_checks": {"nonce_already_used": True}},
        {"status": "COLLECTED_COMPLETE", "same_hash_preserved": True, "permit2_checks": {"nonce_already_used": True}},
    ]
    metrics_small = DynamicProspectiveEvaluator.evaluate(sample_recs)
    assert metrics_small.is_degenerate is True
    assert metrics_small.verdict_code == "DEGENERATE_SMALL_SAMPLE"
    assert "低于统计门槛" in metrics_small.verdict_text

    # Valid sample (n = 5)
    valid_recs = [
        {"status": "COLLECTED_COMPLETE", "same_hash_preserved": True, "permit2_checks": {"nonce_already_used": True}, "quoter_execution": {"status": "REVERT_KNOWN_ERROR"}},
        {"status": "COLLECTED_COMPLETE", "same_hash_preserved": True, "permit2_checks": {"nonce_already_used": True}, "quoter_execution": {"status": "REVERT_KNOWN_ERROR"}},
        {"status": "COLLECTED_COMPLETE", "same_hash_preserved": True, "permit2_checks": {"nonce_already_used": True}, "quoter_execution": {"status": "REVERT_KNOWN_ERROR"}},
        {"status": "COLLECTED_COMPLETE", "same_hash_preserved": True, "permit2_checks": {"nonce_already_used": True}, "quoter_execution": {"status": "REVERT_KNOWN_ERROR"}},
        {"status": "COLLECTED_COMPLETE", "same_hash_preserved": True, "permit2_checks": {"nonce_already_used": True}, "quoter_execution": {"status": "REVERT_KNOWN_ERROR"}},
    ]
    metrics_valid = DynamicProspectiveEvaluator.evaluate(valid_recs)
    assert metrics_valid.is_degenerate is False
    assert metrics_valid.verdict_code == "NUMERIC_EVALUATION_VALID"
    assert "Permit2已被消耗数=5" in metrics_valid.verdict_text
    assert "结论为负是可接受且预期的测量结果" in metrics_valid.verdict_text


# ==============================================================================
# Additional Strict Requirement Tests
# ==============================================================================

def test_13_none_health_gate_fail_closed():
    """Verify that passing None as health strictly raises HealthDeniedError."""
    now = 1000.0
    with pytest.raises(HealthDeniedError) as excinfo:
        verify_health_gate(None, False, now)
    assert "missing health status" in str(excinfo.value)

    # Also test via producer
    order = make_canonical_order_dict()
    producer = ProspectiveMeasurementProducer(transport=make_standard_mock_transport())
    rec = producer.process_order(order, 0, now, health=None, clock=lambda: now)
    assert "FAILED_HealthDeniedError" in rec["status"]


def test_14_dynamic_p4_supplier_flip_between_requests():
    """Verify that dynamic P4 supplier flipping between requests triggers immediate fail closed."""
    call_count = 0
    def dynamic_p4_supplier() -> bool:
        nonlocal call_count
        call_count += 1
        # Flip P4 to True after the first RPC call (eth_chainId)
        return call_count > 1

    t = 1000.0
    h = HealthStatus(healthy=True, fail_closed=False, timestamp_wall=t)
    order = make_canonical_order_dict()
    producer = ProspectiveMeasurementProducer(transport=make_standard_mock_transport())

    rec = producer.process_order(
        order, 0, t, health=lambda: h, p4_window_active=dynamic_p4_supplier, clock=lambda: t
    )
    assert "FAILED_P4WindowStopError" in rec["status"]
    assert call_count > 1


def test_15_timeouts_actually_passed_to_transport():
    """Verify that transport(request, timeout_s=...) contract is strictly honored with clamped values."""
    recorded_timeouts = []
    transport = make_standard_mock_transport(record_timeouts=recorded_timeouts)
    producer = ProspectiveMeasurementProducer(transport=transport)

    t = 1000.0
    h = HealthStatus(healthy=True, fail_closed=False, timestamp_wall=t)
    order = make_canonical_order_dict()

    rec = producer.process_order(order, 0, t, health=lambda: h, clock=lambda: t)
    assert rec["status"] == "COLLECTED_COMPLETE"
    assert len(recorded_timeouts) > 0
    # Every call timeout must be clamped <= 25.0s
    for tm in recorded_timeouts:
        assert 0.0 < tm <= SINGLE_CALL_MAX_TIMEOUT


def test_16_transport_raises_consumes_rpc_budget_and_records_attempt():
    """Verify that transport exceptions consume RPC budget and record raw attempt."""
    def failing_transport(req: Dict[str, Any], timeout_s: float = 25.0) -> Dict[str, Any]:
        raise ConnectionResetError("Simulated network drop")

    producer = ProspectiveMeasurementProducer(transport=failing_transport)
    assert producer.total_rpc_calls == 0

    t = 1000.0
    h = HealthStatus(healthy=True, fail_closed=False, timestamp_wall=t)
    order = make_canonical_order_dict()

    rec = producer.process_order(order, 0, t, health=lambda: h, clock=lambda: t)
    assert "FAILED_ConnectionResetError" in rec["status"]
    # Even though it failed, 1 call was attempted and consumed
    assert producer.total_rpc_calls == 1
    assert len(rec["raw_attempts"]) == 1
    assert "ConnectionResetError" in rec["raw_attempts"][0]["error"]


def test_17_permit2_nonce_bitmap_error_and_short_word_yields_unknown():
    """Verify that Permit2 bitmap RPC error or short word yields UNKNOWN, never false clear."""
    # 1. Short word (less than 64 hex chars)
    def short_word_transport(req: Dict[str, Any], timeout_s: float = 25.0) -> Dict[str, Any]:
        m = req["method"]
        r_id = req["id"]
        if m == "eth_chainId":
            return {"jsonrpc": "2.0", "id": r_id, "result": KNOWN_CHAIN_ID_HEX}
        elif m == "eth_getBlockByNumber":
            return {"jsonrpc": "2.0", "id": r_id, "result": {"hash": "0xhead", "number": "0x1000"}}
        elif m == "eth_getCode":
            return {"jsonrpc": "2.0", "id": r_id, "result": "0x60806040"}
        elif m == "eth_call":
            to = req["params"][0].get("to", "").lower()
            if to == PERMIT2_ADDRESS.lower():
                return {"jsonrpc": "2.0", "id": r_id, "result": "0x12"}  # Short word!
            return {"jsonrpc": "2.0", "id": r_id, "result": "0x" + "0" * 64}
        elif m == "eth_getBlockByHash":
            return {"jsonrpc": "2.0", "id": r_id, "result": {"hash": "0xhead", "number": "0x1000"}}
        return {"jsonrpc": "2.0", "id": r_id, "result": "0x0"}

    producer1 = ProspectiveMeasurementProducer(transport=short_word_transport)
    t = 1000.0
    h = HealthStatus(healthy=True, fail_closed=False, timestamp_wall=t)
    rec1 = producer1.process_order(make_canonical_order_dict(), 0, t, health=lambda: h, clock=lambda: t)
    assert rec1["permit2_checks"]["nonce_status"] == "UNKNOWN_SHORT_WORD"
    assert rec1["permit2_checks"]["nonce_already_used"] is None

    # 2. RPC Error
    def err_word_transport(req: Dict[str, Any], timeout_s: float = 25.0) -> Dict[str, Any]:
        m = req["method"]
        r_id = req["id"]
        if m == "eth_chainId":
            return {"jsonrpc": "2.0", "id": r_id, "result": KNOWN_CHAIN_ID_HEX}
        elif m == "eth_getBlockByNumber":
            return {"jsonrpc": "2.0", "id": r_id, "result": {"hash": "0xhead", "number": "0x1000"}}
        elif m == "eth_getCode":
            return {"jsonrpc": "2.0", "id": r_id, "result": "0x60806040"}
        elif m == "eth_call":
            to = req["params"][0].get("to", "").lower()
            if to == PERMIT2_ADDRESS.lower():
                return {"jsonrpc": "2.0", "id": r_id, "error": {"code": 3, "message": "revert", "data": "0x756688fe"}}
            return {"jsonrpc": "2.0", "id": r_id, "result": "0x" + "0" * 64}
        elif m == "eth_getBlockByHash":
            return {"jsonrpc": "2.0", "id": r_id, "result": {"hash": "0xhead", "number": "0x1000"}}
        return {"jsonrpc": "2.0", "id": r_id, "result": "0x0"}

    producer2 = ProspectiveMeasurementProducer(transport=err_word_transport)
    rec2 = producer2.process_order(make_canonical_order_dict(), 0, t, health=lambda: h, clock=lambda: t)
    assert rec2["permit2_checks"]["nonce_status"] == "RPC_ERROR"
    assert rec2["permit2_checks"]["nonce_already_used"] is None
    assert rec2["permit2_checks"]["error_name"] == "InvalidNonce"


def test_18_permit2_contract_code_empty_fails_closed():
    """Verify that empty contract code for Permit2 fails closed."""
    producer = ProspectiveMeasurementProducer(
        transport=make_standard_mock_transport(permit2_code="0x")
    )
    t = 1000.0
    h = HealthStatus(healthy=True, fail_closed=False, timestamp_wall=t)
    rec = producer.process_order(make_canonical_order_dict(), 0, t, health=lambda: h, clock=lambda: t)
    assert rec["status"] == "FAILED_PERMIT2_CODE_EMPTY"
    assert rec["permit2_checks"]["permit2_code_status"] == "CODE_EMPTY"
    assert rec["permit2_checks"]["nonce_already_used"] is None


def test_19_chain_wrong_and_eip712_cosigner_identity_flips():
    """Verify strict validation against wrong chainId, reactor, swapper, nonce, orderHash, and cosigner."""
    # 1. Wrong chainId
    bad_chain = make_canonical_order_dict(chain_id=1)
    with pytest.raises(MalformedOrderError) as exc:
        decode_and_verify_canonical_order(bad_chain)
    assert "Chain ID mismatch" in str(exc.value)

    # 2. Wrong reactor
    bad_reactor = make_canonical_order_dict(reactor="0x000000000000000000000000000000000000dead")
    with pytest.raises(MalformedOrderError) as exc:
        decode_and_verify_canonical_order(bad_reactor)
    assert "Reactor mismatch" in str(exc.value)

    # 3. Swapper flip
    bad_swapper = make_canonical_order_dict()
    bad_swapper["swapper"] = "0x9999999999999999999999999999999999999999"
    with pytest.raises(MalformedOrderError) as exc:
        decode_and_verify_canonical_order(bad_swapper)
    assert "Swapper mismatch" in str(exc.value)

    # 4. Nonce flip
    bad_nonce = make_canonical_order_dict()
    bad_nonce["nonce"] = 88888
    with pytest.raises(MalformedOrderError) as exc:
        decode_and_verify_canonical_order(bad_nonce)
    assert "Nonce mismatch" in str(exc.value)

    # 5. Order hash flip (tampered orderHash string)
    bad_hash = make_canonical_order_dict()
    bad_hash["orderHash"] = "0x" + "00" * 32
    with pytest.raises(MalformedOrderError) as exc:
        decode_and_verify_canonical_order(bad_hash)
    assert "Order hash mismatch" in str(exc.value)

    # 6. Cosigner signature flip (signed with wrong private key)
    wrong_acc = Account.from_key("0x" + "33" * 32)
    bad_cosig = make_canonical_order_dict(cosigner_acc=wrong_acc)
    # Tamper decoded cosigner field while keeping signature from wrong_acc
    # make_canonical_order_dict signs with cosigner_acc and sets decoded cosigner to cosigner_acc.address
    # If we alter the provided cosigner address in decoded struct without re-signing:
    raw_dec = eth_abi.decode([V3_DUTCH_ORDER_ABI_TYPE], bytes.fromhex(bad_cosig["encodedOrder"][2:]), strict=True)[0]
    tampered_tuple = (
        raw_dec[0],
        MOCK_COSIGNER_ADDR,  # mismatch with wrong_acc
        raw_dec[2],
        raw_dec[3],
        raw_dec[4],
        raw_dec[5],
        raw_dec[6],
    )
    tampered_encoded = eth_abi.encode([V3_DUTCH_ORDER_ABI_TYPE], [tampered_tuple])
    bad_cosig["encodedOrder"] = "0x" + tampered_encoded.hex()
    with pytest.raises(MalformedOrderError) as exc:
        decode_and_verify_canonical_order(bad_cosig)
    assert "Cosigner mismatch" in str(exc.value) or "Order hash mismatch" in str(exc.value)


def test_20_authentic_4_raw_nonce_used_reconciliation_ingestion():
    """
    Ingests and audits the authentic primary reconciliation records from
    T009_fresh_quoter_capture/primary_initial_nonce_reconciliation.json.
    Verifies that all 4 raw captured orders returned InvalidNonce (0x756688fe) and had nonce_bit_used == True.
    """
    recon_path = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_fresh_quoter_capture/primary_initial_nonce_reconciliation.json")
    if not recon_path.exists():
        pytest.skip("primary_initial_nonce_reconciliation.json not available in workspace")

    raw_recon = json.loads(recon_path.read_text(encoding="utf-8"))
    rows = raw_recon.get("rows", [])
    assert len(rows) == 4, f"Expected 4 authentic rows, got {len(rows)}"

    for row in rows:
        assert row["nonce_bit_used"] is True
        err = row.get("actual_quoter_error", {})
        assert err.get("data") == "0x756688fe"
        status, sel, name = parse_error_selector(err.get("data"))
        assert status == "REVERT_KNOWN_ERROR"
        assert sel == "0x756688fe"
        assert name == "InvalidNonce"
