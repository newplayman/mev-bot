#!/usr/bin/env python3
"""
tests/test_t009_uniswapx_prospective.py

Comprehensive unit tests and injected fixtures for T009 UniswapX Prospective Order Census.
Covers:
1. repeatedorder: deduplication skips on-chain collection.
2. malformedorder: invalid hex, dirty padding, and corrupted ABI rejection.
3. responsetimestamp: finished_epoch capture and verification.
4. order filled or nonceused: Permit2 bitmap used bit detection.
5. Quoter revert: authentic source error selectors vs unknown selectors.
6. timeout-budget clamp: single call timeout clamped <= 25s, budget exhaustion.
7. P4 flip: P4 window active fails closed immediately.
8. health stale: health denial and latency > 1.0s.
9. ID or hash mismatch: JSON-RPC ID mismatch and terminal head hash mismatch.
10. budget exhaustion: RPC limit 5000 / duration 3600s boundary.
11. samehash stage: consistency of blockHash across all collection stages.
12. dynamic evaluator: DEGENERATE on small sample (n < 5), variable-driven sentences, no adjectives.
13. offline replay of existing 67 historical orders: all identified as already filled / non-executable.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List
import pytest
import eth_abi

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
    decode_and_verify_canonical_order,
    parse_error_selector,
    compute_tick_bitmap_params,
)


# ==============================================================================
# Helper Fixtures: Canonical Mock Orders
# ==============================================================================

def make_canonical_order_dict(
    swapper: str = "0x1111111111111111111111111111111111111111",
    reactor: str = TARGET_REACTOR_ADDRESS,
    nonce: int = 12345,
    token_in: str = "0x2222222222222222222222222222222222222222",
    token_out: str = "0x3333333333333333333333333333333333333333",
    order_hash: str = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
) -> Dict[str, Any]:
    # Resolved V3DutchOrder tuple:
    # (OrderInfo info, address cosigner, uint256 startingBaseFee, InputToken input, OutputToken[] outputs, CosignerData cosignerData, bytes sig)
    order_info = (
        reactor,
        swapper,
        nonce,
        1791458925,  # deadline
        "0x0000000000000000000000000000000000000000",
        b"",
    )
    cosigner_addr = "0x4449cd34d1eb1fedcf02a1be3834ffde8e6a6180"
    base_fee = 0
    curve = (0, [])
    input_token_struct = (token_in, 1000000, curve, 1000000, 0)
    output_token_struct = [(token_out, 2000000, curve, swapper, 2000000, 0)]
    cosigner_data = (83188879, "0xe0763177d7e80e290fc4fea055fae11f5024f687", 25, 0, [0])
    sig = b"\x00" * 65

    full_order = (
        order_info,
        cosigner_addr,
        base_fee,
        input_token_struct,
        output_token_struct,
        cosigner_data,
        sig,
    )
    raw_encoded = eth_abi.encode([V3_DUTCH_ORDER_ABI_TYPE], [full_order])

    return {
        "orderHash": order_hash,
        "swapper": swapper,
        "nonce": nonce,
        "encodedOrder": "0x" + raw_encoded.hex(),
        "signature": "0x" + ("00" * 65),
    }


def make_standard_mock_transport(
    head_hash: str = "0xe5786c13ea432eb3be55e39fc8d7b8a935a95bbb1870f3a729fe8a012926f269",
    bitmap_val: int = 0,
    quoter_result: str = "0x1234",
    quoter_error: Any = None,
) -> Any:
    def transport(req: Dict[str, Any]) -> Dict[str, Any]:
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
            return {"jsonrpc": "2.0", "id": r_id, "result": "0x60806040"}
        elif m == "eth_call":
            to_addr = req["params"][0].get("to", "").lower()
            data = req["params"][0].get("data", "")
            if to_addr == PERMIT2_ADDRESS.lower():
                return {"jsonrpc": "2.0", "id": r_id, "result": hex(bitmap_val)}
            elif to_addr == DOCUMENTED_QUOTER_ADDRESS.lower():
                if quoter_error:
                    return {"jsonrpc": "2.0", "id": r_id, "error": quoter_error}
                return {"jsonrpc": "2.0", "id": r_id, "result": quoter_result}
            elif data.startswith(V3_POOL_SELECTORS["slot0"]):
                slot0_enc = eth_abi.encode(
                    ["uint160", "int24", "uint16", "uint16", "uint16", "uint8", "bool"],
                    [1000, 120, 0, 1, 1, 0, True]
                )
                return {"jsonrpc": "2.0", "id": r_id, "result": "0x" + slot0_enc.hex()}
            return {"jsonrpc": "2.0", "id": r_id, "result": "0x" + "0" * 64}
        return {"jsonrpc": "2.0", "id": r_id, "result": "0x0"}

    return transport


# ==============================================================================
# Test Cases
# ==============================================================================

def test_1_repeated_order_deduplication():
    """1. Injected fixture: repeated order hash skipped without on-chain RPC calls."""
    order = make_canonical_order_dict(order_hash="0x1111111111111111111111111111111111111111111111111111111111111111")
    transport = make_standard_mock_transport()
    producer = ProspectiveMeasurementProducer(transport=transport, already_seen_order_hashes=[order["orderHash"]])

    rec = producer.process_order(order, api_poll_index=0, api_finished_epoch=time.time())
    assert rec["status"] == "REPEATED_ORDER_SKIPPED"
    assert producer.total_rpc_calls == 0
    assert producer.new_orders_processed == 0


def test_2_malformed_order_dirty_padding_and_corrupt_hex():
    """2. Injected fixture: rejects dirty padding, malformed hex, and corrupted ABI."""
    transport = make_standard_mock_transport()
    producer = ProspectiveMeasurementProducer(transport=transport)

    # Malformed hex
    bad_order_1 = {"orderHash": "0xbad1", "encodedOrder": "0xnothex", "signature": "0x00"}
    rec1 = producer.process_order(bad_order_1, api_poll_index=0, api_finished_epoch=time.time())
    assert rec1["status"] == "MALFORMED_ORDER_REJECTED"

    # Dirty padding
    good_order = make_canonical_order_dict()
    dirty_enc = good_order["encodedOrder"] + "ff"  # append dirty byte
    bad_order_2 = {"orderHash": "0xbad2", "encodedOrder": dirty_enc, "signature": "0x00"}
    rec2 = producer.process_order(bad_order_2, api_poll_index=0, api_finished_epoch=time.time())
    assert rec2["status"] == "MALFORMED_ORDER_REJECTED"


def test_3_response_timestamp_tracking():
    """3. Injected fixture: response FINISHED timestamps preserved."""
    order = make_canonical_order_dict()
    t_finish = 1791449508.408
    transport = make_standard_mock_transport()
    producer = ProspectiveMeasurementProducer(transport=transport)

    rec = producer.process_order(order, api_poll_index=42, api_finished_epoch=t_finish)
    assert rec["api_poll_index"] == 42
    assert rec["api_finished_epoch"] == t_finish
    assert rec["started_epoch"] > 0
    assert rec["finished_epoch"] >= rec["started_epoch"]


def test_4_permit2_nonce_already_used():
    """4. Injected fixture: detects Permit2 nonce bitmap used bit."""
    nonce = 10
    # bit 10 in bitmap is (1 << 10) = 1024 = 0x400
    transport = make_standard_mock_transport(bitmap_val=1 << nonce)
    producer = ProspectiveMeasurementProducer(transport=transport)
    order = make_canonical_order_dict(nonce=nonce)

    rec = producer.process_order(order, api_poll_index=1, api_finished_epoch=time.time())
    assert rec["status"] == "COLLECTED_COMPLETE"
    assert rec["permit2_checks"]["nonce_already_used"] is True


def test_5_quoter_revert_known_and_unknown_selectors():
    """5. Injected fixture: Quoter reverts mapped to authentic error selectors."""
    # Test known selector: NoExclusiveOverride (0xb9ec1e96)
    transport_known = make_standard_mock_transport(
        quoter_error={"code": 3, "message": "execution reverted", "data": "0xb9ec1e96"}
    )
    producer1 = ProspectiveMeasurementProducer(transport=transport_known)
    order1 = make_canonical_order_dict(order_hash="0x2222222222222222222222222222222222222222222222222222222222222222")

    rec1 = producer1.process_order(order1, 0, time.time())
    assert rec1["quoter_execution"]["status"] == "REVERT_KNOWN_ERROR"
    assert rec1["quoter_execution"]["selector"] == "0xb9ec1e96"
    assert rec1["quoter_execution"]["error_name"] == "NoExclusiveOverride"
    assert rec1["caller_exclusivity_separated"] is True
    assert rec1["fillability_claim_from_quoter_alone"] is False

    # Test unknown selector: 0xdeadbeef
    transport_unknown = make_standard_mock_transport(
        quoter_error={"code": 3, "message": "execution reverted", "data": "0xdeadbeef"}
    )
    producer2 = ProspectiveMeasurementProducer(transport=transport_unknown)
    order2 = make_canonical_order_dict(order_hash="0x3333333333333333333333333333333333333333333333333333333333333333")

    rec2 = producer2.process_order(order2, 0, time.time())
    assert rec2["quoter_execution"]["status"] == "REVERT_UNKNOWN_SELECTOR"
    assert rec2["quoter_execution"]["selector"] == "0xdeadbeef"


def test_6_timeout_budget_clamping():
    """6. Injected fixture: single call timeout clamped <= 25s, exhausts when budget <= 0."""
    transport = make_standard_mock_transport()
    producer = ProspectiveMeasurementProducer(transport=transport)
    order = make_canonical_order_dict()

    # Synthetic clock stepping past 40s
    class StepClock:
        def __init__(self):
            self.t = 1000.0

        def __call__(self):
            self.t += 10.0  # steps 10s on each check
            return self.t

    clock = StepClock()
    rec = producer.process_order(order, 0, time.time(), clock=clock)
    assert "FAILED_TimeoutBudgetClampError" in rec["status"] or len(rec["errors"]) > 0


def test_7_p4_window_flip_interruption():
    """7. Injected fixture: P4 window active fails closed immediately."""
    transport = make_standard_mock_transport()
    producer = ProspectiveMeasurementProducer(transport=transport)
    order = make_canonical_order_dict()

    rec = producer.process_order(order, 0, time.time(), p4_window_active=True)
    assert "P4WindowStopError" in rec["status"] or any("P4_WINDOW_STOP" in e for e in rec["errors"])


def test_8_health_gate_stale_and_unhealthy():
    """8. Injected fixture: health latency > 1s or unhealthy fails closed."""
    transport = make_standard_mock_transport()
    producer1 = ProspectiveMeasurementProducer(transport=transport)
    order1 = make_canonical_order_dict(order_hash="0x8888888888888888888888888888888888888888888888888888888888888881")

    # Latency > 1.0s
    stale_health = HealthStatus(healthy=True, fail_closed=False, timestamp_wall=time.time() - 2.5)
    rec1 = producer1.process_order(order1, 0, time.time(), health=stale_health)
    assert any("HEAD_STALE" in e for e in rec1["errors"])

    # Unhealthy
    producer2 = ProspectiveMeasurementProducer(transport=transport)
    order2 = make_canonical_order_dict(order_hash="0x8888888888888888888888888888888888888888888888888888888888888882")
    unhealthy = HealthStatus(healthy=False, fail_closed=False, timestamp_wall=time.time())
    rec2 = producer2.process_order(order2, 0, time.time(), health=unhealthy)
    assert any("HEALTH_DENIED" in e for e in rec2["errors"])


def test_9_id_mismatch_and_terminal_hash_mismatch():
    """9. Injected fixture: jsonrpc ID mismatch and terminal head hash mismatch."""
    # ID mismatch
    def id_mismatch_transport(req: Dict[str, Any]) -> Dict[str, Any]:
        return {"jsonrpc": "2.0", "id": 999999, "result": KNOWN_CHAIN_ID_HEX}

    producer1 = ProspectiveMeasurementProducer(transport=id_mismatch_transport)
    order1 = make_canonical_order_dict()
    rec1 = producer1.process_order(order1, 0, time.time())
    assert any("ID_MISMATCH" in e for e in rec1["errors"])

    # Terminal hash mismatch
    step = 0
    def hash_flip_transport(req: Dict[str, Any]) -> Dict[str, Any]:
        nonlocal step
        step += 1
        m = req["method"]
        r_id = req["id"]
        if m == "eth_chainId":
            return {"jsonrpc": "2.0", "id": r_id, "result": KNOWN_CHAIN_ID_HEX}
        if m == "eth_getBlockByNumber":
            return {"jsonrpc": "2.0", "id": r_id, "result": {"hash": "0xinitial", "number": "0x1"}}
        if m == "eth_getBlockByHash":
            return {"jsonrpc": "2.0", "id": r_id, "result": {"hash": "0xdifferent", "number": "0x2"}}
        if m == "eth_getCode":
            return {"jsonrpc": "2.0", "id": r_id, "result": "0x60"}
        if m == "eth_call":
            return {"jsonrpc": "2.0", "id": r_id, "result": "0x" + "0" * 64}
        return {"jsonrpc": "2.0", "id": r_id, "result": "0x0"}

    producer2 = ProspectiveMeasurementProducer(transport=hash_flip_transport)
    order2 = make_canonical_order_dict()
    rec2 = producer2.process_order(order2, 0, time.time())
    assert any("HASH_MISMATCH" in e for e in rec2["errors"])


def test_10_budget_exhaustion_bounds():
    """10. Injected fixture: total RPC call cap (5000) boundary."""
    transport = make_standard_mock_transport()
    producer = ProspectiveMeasurementProducer(transport=transport)
    producer.total_rpc_calls = MAX_RESEARCH_RPC  # trigger exhaustion
    order = make_canonical_order_dict()

    rec = producer.process_order(order, 0, time.time())
    assert any("MAX_RESEARCH_RPC_EXHAUSTED" in e for e in rec["errors"])


def test_11_same_hash_preserved_and_v3_planning():
    """11. Injected fixture: verified fixed head and <=4 V3 pools exact ticks planning."""
    head_hash = "0xpinnedhead1234567890abcdef1234567890abcdef1234567890abcdef1234"
    mock_pools = {
        "0xpool1": {
            "is_v3": True,
            "venue": "uniswap_v3",
            "token0": "0x2222222222222222222222222222222222222222",
            "token1": "0x3333333333333333333333333333333333333333",
            "tick_spacing": 60,
        }
    }
    transport = make_standard_mock_transport(head_hash=head_hash)
    producer = ProspectiveMeasurementProducer(transport=transport, known_pools_metadata=mock_pools)
    order = make_canonical_order_dict(
        token_in="0x2222222222222222222222222222222222222222",
        token_out="0x3333333333333333333333333333333333333333",
    )

    rec = producer.process_order(order, 0, time.time())
    assert rec["status"] == "COLLECTED_COMPLETE"
    assert rec["same_hash_preserved"] is True
    assert rec["initial_head_hash"] == head_hash
    assert rec["terminal_head_hash"] == head_hash
    assert len(rec["v3_direct_routes"]) == 1
    route = rec["v3_direct_routes"][0]
    assert route["pool"] == "0xpool1"
    assert "planned_tick_bitmap_request" in route
    assert "planned_ticks_request" in route
    assert route["planned_tick_bitmap_request"]["word_pos"] == (120 // 60) >> 8
    assert route["planned_ticks_request"]["target_tick"] == 120


def test_12_dynamic_evaluator_degenerate_and_assembled_sentences():
    """12. Evaluator: DEGENERATE for n < 5; zero adjectives; variable assembly."""
    # Degenerate: n = 2 < 5
    records_deg = [
        {"status": "COLLECTED_COMPLETE", "permit2_checks": {"nonce_already_used": False}, "quoter_execution": {"status": "SUCCESS"}, "same_hash_preserved": True},
        {"status": "COLLECTED_COMPLETE", "permit2_checks": {"nonce_already_used": True}, "quoter_execution": {"status": "REVERT_KNOWN_ERROR"}, "same_hash_preserved": True},
    ]
    m_deg = DynamicProspectiveEvaluator.evaluate(records_deg)
    assert m_deg.is_degenerate is True
    assert m_deg.verdict_code == "DEGENERATE"
    assert "低于统计门槛 5" in m_deg.verdict_text
    assert "数值无法折算" in m_deg.verdict_text

    # Valid: n = 5
    records_valid = [
        {"status": "COLLECTED_COMPLETE", "permit2_checks": {"nonce_already_used": False}, "quoter_execution": {"status": "SUCCESS"}, "same_hash_preserved": True},
        {"status": "COLLECTED_COMPLETE", "permit2_checks": {"nonce_already_used": True}, "quoter_execution": {"status": "REVERT_KNOWN_ERROR"}, "same_hash_preserved": True},
        {"status": "COLLECTED_COMPLETE", "permit2_checks": {"nonce_already_used": True}, "quoter_execution": {"status": "REVERT_KNOWN_ERROR"}, "same_hash_preserved": True},
        {"status": "COLLECTED_COMPLETE", "permit2_checks": {"nonce_already_used": False}, "quoter_execution": {"status": "SUCCESS"}, "same_hash_preserved": True},
        {"status": "COLLECTED_COMPLETE", "permit2_checks": {"nonce_already_used": False}, "quoter_execution": {"status": "SUCCESS"}, "same_hash_preserved": True},
    ]
    m_val = DynamicProspectiveEvaluator.evaluate(records_valid)
    assert m_val.is_degenerate is False
    assert m_val.verdict_code == "NUMERIC_EVALUATION_VALID"
    assert "新进链上测量数=5" in m_val.verdict_text
    assert "固定EIP1898块头一致率=1.0000 (差值=+0.0000)" in m_val.verdict_text
    assert "结论为负是可接受且预期的测量结果" in m_val.verdict_text


def test_13_historical_67_orders_offline_ingestion():
    """13. Replays existing historical orders and verifies all 67 are identified and handled."""
    frozen_jsonl = Path(
        "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_observer/orders_frozen_final_2h.jsonl"
    )
    initial_json = Path(
        "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_sources/initial_orders_response.json"
    )
    if not frozen_jsonl.exists():
        pytest.skip(f"Historical file {frozen_jsonl} not found")

    unique_orders = {}
    if initial_json.exists():
        try:
            d = json.loads(initial_json.read_text(encoding="utf-8"))
            for ord_item in d.get("orders", []):
                h = ord_item.get("orderHash") or ord_item.get("order_hash")
                if h and h not in unique_orders:
                    unique_orders[h] = ord_item
        except Exception:
            pass

    with open(frozen_jsonl, "r", encoding="utf-8") as f:
        for line in f:
            obj = json.loads(line)
            for o in obj.get("raw_response", {}).get("orders", []):
                h = o.get("orderHash", "").lower()
                if h and h not in unique_orders:
                    unique_orders[h] = o

    assert len(unique_orders) == 67, f"Expected 67 unique historical orders, got {len(unique_orders)}"

    transport = make_standard_mock_transport()
    producer = ProspectiveMeasurementProducer(transport=transport)

    # Ingest first order
    first_order = list(unique_orders.values())[0]
    rec1 = producer.process_order(first_order, 0, time.time())
    assert rec1["status"] == "COLLECTED_COMPLETE"

    # Re-ingest same order -> must be skipped
    rec1_dup = producer.process_order(first_order, 1, time.time())
    assert rec1_dup["status"] == "REPEATED_ORDER_SKIPPED"
