#!/usr/bin/env python3
"""Offline unit tests for G-008 UniswapX research collector.

Tests cover:
1. Multi-output parsing & accounting (single vs multi-leg preservation, token isolation).
2. Order exclusive / open window transitions and missing exclusivity.
3. False fill attribution rejection (API-only unproven vs onchain proof, dirty padding, nonce mismatch).
4. API token bucket rate pacing and HTTP 429 cooldown/backoff.
5. Typed route quote evidence interface boundary (quote unimplemented, no fabricated amounts).
6. Collector bounded run and external event logging.
"""
import hashlib
import json
import time
import urllib.error
from types import SimpleNamespace
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock, patch
import pytest
from tools.onchain_research.gen_g008_uniswapx_collect import (
    CANONICAL_REACTOR,
    DEFAULT_DISCOVERY_API_URL,
    DEFAULT_KNOWN_POLL_RPS,
    DEFAULT_ORDERS_API_URL,
    FILL_EVENT_TOPIC0,
    MAX_API_RPS,
    MAX_DISCOVERY_RPS,
    SAFE_RESPONSE_HEADERS,
    ZERO_ADDRESS,
    LunaIntegrationHook,
    OutputLeg,
    ParsedOrder,
    RouteQuoteEvidence,
    TokenBucketLimiter,
    UniswapXResearchCollector,
    ValidCoverageAccounting,
    classify_order_window,
    extract_safe_response_headers,
    parse_api_order_record,
    parse_order_outputs,
    parse_query_filter,
    reconcile_fill_evidence,
    utc_iso_now,
)

# Test Fixtures
DUMMY_ORDER_HASH = "0x" + "a" * 64
SWAPPER_ADDR = "0x" + "1" * 40
FILLER_ADDR = "0x" + "2" * 40
TOKEN_IN = "0x" + "3" * 40
TOKEN_OUT_1 = "0x" + "4" * 40
TOKEN_OUT_2 = "0x" + "5" * 40
RECIPIENT_1 = "0x" + "6" * 40
RECIPIENT_2 = "0x" + "7" * 40


# ==============================================================================
# 1. Multi-Output Parsing and Accounting Tests
# ==============================================================================

def test_single_output_order_parsing():
    order_dict = {
        "orderHash": DUMMY_ORDER_HASH,
        "chainId": 4663,
        "type": "Dutch_V3",
        "orderStatus": "open",
        "swapper": SWAPPER_ADDR,
        "nonce": 12,
        "input": {"token": TOKEN_IN, "amount": "1000000000000000000"},
        "outputs": [
            {
                "token": TOKEN_OUT_1,
                "amount": "2500000000",
                "recipient": RECIPIENT_1,
                "startAmount": "2500000000",
                "endAmount": "2400000000",
            }
        ],
    }
    inp_tok, inp_amt, legs = parse_order_outputs(order_dict)
    assert inp_tok.lower() == TOKEN_IN.lower()
    assert inp_amt == 10**18
    assert len(legs) == 1
    assert legs[0].token.lower() == TOKEN_OUT_1.lower()
    assert legs[0].amount == 2500000000
    assert legs[0].recipient.lower() == RECIPIENT_1.lower()
    assert legs[0].start_amount == 2500000000
    assert legs[0].end_amount == 2400000000


def test_multi_output_order_preservation_and_token_isolation():
    """Multi-output orders must preserve all legs and never sum unlike tokens."""
    order_dict = {
        "orderHash": DUMMY_ORDER_HASH,
        "chainId": 4663,
        "type": "Dutch_V3",
        "orderStatus": "open",
        "swapper": SWAPPER_ADDR,
        "nonce": 42,
        "input": {"token": TOKEN_IN, "amount": "5000000000000000000"},
        "outputs": [
            {
                "token": TOKEN_OUT_1,
                "amount": "10000000",
                "recipient": RECIPIENT_1,
                "startAmount": "10000000",
                "endAmount": "9900000",
            },
            {
                "token": TOKEN_OUT_2,
                "amount": "200000",
                "recipient": RECIPIENT_2,
                "startAmount": "200000",
                "endAmount": "200000",
            },
            {
                "token": TOKEN_OUT_1,
                "amount": "50000",
                "recipient": RECIPIENT_2,
                "startAmount": "50000",
                "endAmount": "50000",
            },
        ],
    }
    inp_tok, inp_amt, legs = parse_order_outputs(order_dict)
    assert len(legs) == 3
    # Check that each leg is distinctly preserved
    assert legs[0].token.lower() == TOKEN_OUT_1.lower()
    assert legs[0].amount == 10000000
    assert legs[1].token.lower() == TOKEN_OUT_2.lower()
    assert legs[1].amount == 200000
    assert legs[2].token.lower() == TOKEN_OUT_1.lower()
    assert legs[2].amount == 50000

    # Ensure unlike tokens are segregated in accounting
    amounts_by_token = {}
    for leg in legs:
        amounts_by_token.setdefault(leg.token.lower(), []).append(leg.amount)
    assert len(amounts_by_token[TOKEN_OUT_1.lower()]) == 2
    assert len(amounts_by_token[TOKEN_OUT_2.lower()]) == 1
    assert amounts_by_token[TOKEN_OUT_2.lower()] == [200000]


# ==============================================================================
# 2. Exclusive / Open Window Transition Tests
# ==============================================================================

def test_exclusive_window_active():
    """Order within decayStartBlock is in EXCLUSIVE_WINDOW."""
    order = ParsedOrder(
        order_hash=DUMMY_ORDER_HASH,
        chain_id=4663,
        order_type="Dutch_V3",
        order_status="open",
        swapper=SWAPPER_ADDR,
        nonce=1,
        created_at=1000,
        deadline=2000,
        reactor=CANONICAL_REACTOR,
        input_token=TOKEN_IN,
        input_amount=100,
        output_legs=[],
        cosigner_exclusive_filler=FILLER_ADDR,
        cosigner_decay_start_block=85000000,
        cosigner_input_override=None,
        cosigner_output_overrides=[],
        encoded_order="",
        signature="",
        first_seen_epoch=1.0,
        last_seen_epoch=1.0,
    )
    # Head at 84999990 <= 85000000 -> Exclusive
    win = classify_order_window(order, current_block=84999990)
    assert win["window_category"] == "EXCLUSIVE_WINDOW"
    assert win["is_exclusive"] is True
    assert win["blocks_to_decay"] == 10

    # Head at exact decayStartBlock -> Still Exclusive
    win_exact = classify_order_window(order, current_block=85000000)
    assert win_exact["window_category"] == "EXCLUSIVE_WINDOW"
    assert win_exact["is_exclusive"] is True
    assert win_exact["blocks_to_decay"] == 0


def test_open_window_transition():
    """Order past decayStartBlock transitions to OPEN_WINDOW."""
    order = ParsedOrder(
        order_hash=DUMMY_ORDER_HASH,
        chain_id=4663,
        order_type="Dutch_V3",
        order_status="open",
        swapper=SWAPPER_ADDR,
        nonce=1,
        created_at=1000,
        deadline=2000,
        reactor=CANONICAL_REACTOR,
        input_token=TOKEN_IN,
        input_amount=100,
        output_legs=[],
        cosigner_exclusive_filler=FILLER_ADDR,
        cosigner_decay_start_block=85000000,
        cosigner_input_override=None,
        cosigner_output_overrides=[],
        encoded_order="",
        signature="",
        first_seen_epoch=1.0,
        last_seen_epoch=1.0,
    )
    # Head at 85000005 > 85000000 -> Open window
    win = classify_order_window(order, current_block=85000005)
    assert win["window_category"] == "OPEN_WINDOW"
    assert win["is_exclusive"] is False
    assert win["blocks_to_decay"] == -5


def test_missing_exclusivity_goes_straight_to_open_window():
    """Order with no exclusive filler (None or ZERO_ADDRESS) skips exclusivity."""
    order_none = ParsedOrder(
        order_hash=DUMMY_ORDER_HASH,
        chain_id=4663,
        order_type="Dutch_V3",
        order_status="open",
        swapper=SWAPPER_ADDR,
        nonce=1,
        created_at=1000,
        deadline=2000,
        reactor=CANONICAL_REACTOR,
        input_token=TOKEN_IN,
        input_amount=100,
        output_legs=[],
        cosigner_exclusive_filler=None,
        cosigner_decay_start_block=85000000,
        cosigner_input_override=None,
        cosigner_output_overrides=[],
        encoded_order="",
        signature="",
        first_seen_epoch=1.0,
        last_seen_epoch=1.0,
    )
    win = classify_order_window(order_none, current_block=84999990)
    assert win["window_category"] == "OPEN_WINDOW"
    assert win["reason"] == "NO_EXCLUSIVE_FILLER"
    assert win["is_exclusive"] is False


def test_missing_block_provenance_is_unknown():
    order = ParsedOrder(
        order_hash=DUMMY_ORDER_HASH,
        chain_id=4663,
        order_type="Dutch_V3",
        order_status="open",
        swapper=SWAPPER_ADDR,
        nonce=1,
        created_at=1000,
        deadline=2000,
        reactor=CANONICAL_REACTOR,
        input_token=TOKEN_IN,
        input_amount=100,
        output_legs=[],
        cosigner_exclusive_filler=FILLER_ADDR,
        cosigner_decay_start_block=85000000,
        cosigner_input_override=None,
        cosigner_output_overrides=[],
        encoded_order="",
        signature="",
        first_seen_epoch=1.0,
        last_seen_epoch=1.0,
    )
    win = classify_order_window(order, current_block=None)
    assert win["window_category"] == "UNKNOWN"
    assert win["is_exclusive"] == "UNKNOWN"


# ==============================================================================
# 3. False Fill Attribution Rejection Tests
# ==============================================================================

def make_sample_order(status="filled", nonce=10):
    return ParsedOrder(
        order_hash=DUMMY_ORDER_HASH,
        chain_id=4663,
        order_type="Dutch_V3",
        order_status=status,
        swapper=SWAPPER_ADDR,
        nonce=nonce,
        created_at=1000,
        deadline=2000,
        reactor=CANONICAL_REACTOR,
        input_token=TOKEN_IN,
        input_amount=100,
        output_legs=[],
        cosigner_exclusive_filler=FILLER_ADDR,
        cosigner_decay_start_block=85000000,
        cosigner_input_override=None,
        cosigner_output_overrides=[],
        encoded_order="",
        signature="",
        first_seen_epoch=1.0,
        last_seen_epoch=1.0,
    )


def test_api_status_filled_without_onchain_receipt_is_unproven():
    """API-only 'filled' status without on-chain event receipt is marked UNPROVEN."""
    order = make_sample_order(status="filled")
    res = reconcile_fill_evidence(order, reactor_fill_log=None)
    assert res.is_proven is False
    assert res.fill_status == "UNPROVEN_API_OBSERVED"
    assert res.proven_filler is None
    assert res.proven_tx_hash is None


def test_reject_wrong_reactor_emitter():
    order = make_sample_order()
    fake_log = {
        "address": "0x" + "9" * 40,  # Wrong contract emitter
        "topics": [
            FILL_EVENT_TOPIC0,
            DUMMY_ORDER_HASH,
            "0x" + "0" * 24 + FILLER_ADDR[2:],
            "0x" + "0" * 24 + SWAPPER_ADDR[2:],
        ],
        "data": "0x" + format(10, "064x"),
        "transactionHash": "0x" + "b" * 64,
        "blockNumber": 85000001,
    }
    res = reconcile_fill_evidence(order, fake_log)
    assert res.is_proven is False
    assert "WRONG_REACTOR_EMITTER" in res.rejection_reason


def test_reject_dirty_padding_in_filler_topic():
    order = make_sample_order()
    dirty_filler_topic = "0x" + "000000000000000000000001" + FILLER_ADDR[2:]  # High bit dirty
    fake_log = {
        "address": CANONICAL_REACTOR,
        "topics": [
            FILL_EVENT_TOPIC0,
            DUMMY_ORDER_HASH,
            dirty_filler_topic,
            "0x" + "0" * 24 + SWAPPER_ADDR[2:],
        ],
        "data": "0x" + format(10, "064x"),
        "transactionHash": "0x" + "b" * 64,
        "blockNumber": 85000001,
    }
    res = reconcile_fill_evidence(order, fake_log)
    assert res.is_proven is False
    assert "DIRTY_PADDING" in res.rejection_reason


def test_reject_nonce_or_swapper_mismatch():
    order = make_sample_order(nonce=10)
    fake_log_wrong_nonce = {
        "address": CANONICAL_REACTOR,
        "topics": [
            FILL_EVENT_TOPIC0,
            DUMMY_ORDER_HASH,
            "0x" + "0" * 24 + FILLER_ADDR[2:],
            "0x" + "0" * 24 + SWAPPER_ADDR[2:],
        ],
        "data": "0x" + format(999, "064x"),  # Nonce 999 != 10
        "transactionHash": "0x" + "b" * 64,
        "blockNumber": 85000001,
    }
    res = reconcile_fill_evidence(order, fake_log_wrong_nonce)
    assert res.is_proven is False
    assert "NONCE_MISMATCH" in res.rejection_reason


def test_valid_onchain_fill_proven():
    order = make_sample_order(nonce=10)
    tx_hash = "0x" + "f" * 64
    valid_log = {
        "address": CANONICAL_REACTOR,
        "topics": [
            FILL_EVENT_TOPIC0,
            DUMMY_ORDER_HASH,
            "0x" + "0" * 24 + FILLER_ADDR[2:],
            "0x" + "0" * 24 + SWAPPER_ADDR[2:],
        ],
        "data": "0x" + format(10, "064x"),
        "transactionHash": tx_hash,
        "blockNumber": 85000010,
    }
    block_header = {"timestamp": 1791500000}
    res = reconcile_fill_evidence(order, valid_log, block_header=block_header)
    assert res.is_proven is True
    assert res.fill_status == "PROVEN_ONCHAIN"
    assert res.proven_filler.lower() == FILLER_ADDR.lower()
    assert res.proven_tx_hash.lower() == tx_hash.lower()
    assert res.proven_block_number == 85000010
    assert res.proven_timestamp == 1791500000


# ==============================================================================
# 4. API Pacing & 429 Backoff Tests
# ==============================================================================

def test_token_bucket_limiter_rate_adherence():
    limiter = TokenBucketLimiter(max_rps=4.0, burst=1.0)
    assert limiter.rate <= MAX_API_RPS

    # First acquisition should consume available burst immediately
    wait1 = limiter.acquire()
    assert wait1 == 0.0

    # Next immediate acquire should wait approximately 1/4 = 0.25s
    t0 = time.monotonic()
    wait2 = limiter.acquire()
    t1 = time.monotonic()
    assert wait2 > 0.0
    assert (t1 - t0) >= 0.20  # Monotonic elapsed within tolerance


def test_429_backoff_cooldown_and_skip():
    collector = UniswapXResearchCollector(
        throttle_cooldown_s=10.0,
        dry_run=True,
    )
    # Initially not throttled
    throttled, rem = collector.is_throttled()
    assert not throttled
    assert rem == 0.0

    # Record 429 backoff with default cooldown
    cd = collector.record_429_backoff(retry_after_s=None)
    assert cd == 10.0
    assert collector.http_429_count == 1

    throttled, rem = collector.is_throttled()
    assert throttled
    assert rem > 0.0

    # Record 429 with Retry-After header higher than default
    cd_header = collector.record_429_backoff(retry_after_s=60.0)
    assert cd_header == 60.0
    assert collector.http_429_count == 2


# ==============================================================================
# 5. Route Quote Evidence Boundary Tests
# ==============================================================================

def test_route_quote_evidence_absent_and_unimplemented():
    """RouteQuoteEvidence must strictly state quoting is absent and not implemented."""
    ev = RouteQuoteEvidence(order_hash=DUMMY_ORDER_HASH)
    assert ev.order_hash == DUMMY_ORDER_HASH
    assert ev.quote_implemented is False
    assert ev.quote_evidence_present is False
    assert ev.detail == "AMM_ROUTE_QUOTING_NOT_IMPLEMENTED"
    # Ensure no fabricated gross or net attributes exist on the record
    assert not hasattr(ev, "gross_profit")
    assert not hasattr(ev, "net_profit")


def test_parse_api_order_record_strict_fields():
    """Orders API records must strictly extract fields without inventing default reactor."""
    raw_api_order = {
        "orderHash": DUMMY_ORDER_HASH,
        "chainId": 4663,
        "type": "Dutch_V3",
        "orderStatus": "open",
        "swapper": SWAPPER_ADDR,
        "nonce": 42,
        "createdAt": 1700000000,
        "deadline": 1700000500,
        "reactor": CANONICAL_REACTOR,
        "input": {"token": TOKEN_IN, "amount": "1000"},
        "outputs": [{"token": TOKEN_OUT_1, "amount": "2000", "recipient": RECIPIENT_1}],
        "cosignerData": {
            "exclusiveFiller": FILLER_ADDR,
            "decayStartBlock": 85000000,
            "inputOverride": None,
            "outputOverrides": [],
        },
    }
    parsed = parse_api_order_record(raw_api_order, seen_epoch=1700000001.0)
    assert parsed is not None
    assert parsed.order_hash == DUMMY_ORDER_HASH
    assert parsed.chain_id == 4663
    assert parsed.order_status == "open"
    assert parsed.order_type == "Dutch_V3"
    assert parsed.swapper.lower() == SWAPPER_ADDR.lower()
    assert parsed.nonce == 42
    assert parsed.cosigner_exclusive_filler.lower() == FILLER_ADDR.lower()
    assert parsed.cosigner_decay_start_block == 85000000
    assert parsed.reactor.lower() == CANONICAL_REACTOR.lower()


def test_collector_bounded_run_and_event_logging(tmp_path):
    """Test collector writes append-only events and checkpoint externally."""
    collector = UniswapXResearchCollector(
        data_dir=str(tmp_path),
        dry_run=True,
    )
    # Feed mock orders into process_api_response
    mock_payload = {
        "orders": [
            {
                "orderHash": DUMMY_ORDER_HASH,
                "chainId": 4663,
                "type": "Dutch_V3",
                "orderStatus": "open",
                "swapper": SWAPPER_ADDR,
                "nonce": 1,
                "input": {"token": TOKEN_IN, "amount": "1000"},
                "outputs": [{"token": TOKEN_OUT_1, "amount": "2000", "recipient": RECIPIENT_1}],
                "cosignerData": {"exclusiveFiller": FILLER_ADDR, "decayStartBlock": 85000000},
            }
        ]
    }
    meta = {"finished_epoch": 1791500000.0}
    events = collector.process_api_response(mock_payload, meta)
    assert len(events) == 1
    assert events[0]["order_hash"] == DUMMY_ORDER_HASH
    assert events[0]["output_count"] == 1

    collector.append_events(events)
    collector.save_checkpoint()

    events_file = tmp_path / "events.jsonl"
    ckpt_file = tmp_path / "checkpoint.json"

    assert events_file.exists()
    assert ckpt_file.exists()

    with open(events_file, "r") as f:
        lines = f.readlines()
        assert len(lines) == 1
        line_data = json.loads(lines[0])
        assert line_data["order_hash"] == DUMMY_ORDER_HASH

    with open(ckpt_file, "r") as f:
        ckpt_data = json.load(f)
        assert ckpt_data["unique_orders_discovered"] == 1
        assert ckpt_data["dry_run"] is True


# ==============================================================================
# 7. Phase 2 Collector & Raw Persistence Tests
# ==============================================================================

def test_raw_response_persistence_and_linkage(tmp_path):
    """Raw HTTP responses must be persisted verbatim and linked to observation events."""
    raw_dir = tmp_path / "raw"
    collector = UniswapXResearchCollector(
        data_dir=str(tmp_path),
        raw_dir=str(raw_dir),
        dry_run=True,
    )

    test_payload_bytes = json.dumps({
        "orders": [
            {
                "orderHash": DUMMY_ORDER_HASH,
                "chainId": 4663,
                "type": "Dutch_V3",
                "orderStatus": "open",
                "swapper": SWAPPER_ADDR,
                "nonce": 10,
                "input": {"token": TOKEN_IN, "amount": "1000"},
                "outputs": [{"token": TOKEN_OUT_1, "amount": "2000", "recipient": RECIPIENT_1}],
            }
        ]
    }).encode("utf-8")

    meta = collector._save_raw_response(
        url="https://api.uniswap.org/v2/orders?chainId=4663&limit=50&orderType=Dutch_V3",
        status=200,
        body_bytes=test_payload_bytes,
        started_iso="2026-10-09T13:00:00.000Z",
        finished_iso="2026-10-09T13:00:00.100Z",
    )

    assert Path(meta["raw_path"]).exists()
    assert meta["content_length"] == len(test_payload_bytes)
    assert meta["sha256"] == hashlib.sha256(test_payload_bytes).hexdigest()

    # Verify verbatim content read from disk
    with open(meta["raw_path"], "rb") as f:
        disk_bytes = f.read()
    assert disk_bytes == test_payload_bytes

    # Process into observation event and verify linkage
    payload_dict = json.loads(test_payload_bytes.decode("utf-8"))
    events = collector.process_api_response(payload_dict, meta)
    assert len(events) == 1
    ev = events[0]
    assert ev["raw_response_path"] == meta["raw_path"]
    assert ev["raw_http_status"] == 200
    assert ev["raw_sha256"] == meta["sha256"]
    assert ev["raw_content_length"] == len(test_payload_bytes)

    collector.append_events(events)
    events_file = tmp_path / "events.jsonl"
    with open(events_file, "r") as f:
        ev_disk = json.loads(f.readline())
    assert ev_disk["raw_response_path"] == meta["raw_path"]
    assert ev_disk["raw_sha256"] == meta["sha256"]


def test_two_probes_not_conflated():
    """Actual probe 1 (open-filter empty) and probe 2 (3 filled orders) are isolated."""
    collector = UniswapXResearchCollector(dry_run=True)

    probe1_payload = {"orders": []}
    probe1_meta = {"status": 200, "finished_epoch": 1700000000.0, "raw_path": "/path/probe1.json"}
    events1 = collector.process_api_response(probe1_payload, probe1_meta)
    assert len(events1) == 0
    assert len(collector.discovered_orders) == 0

    order_hash_1 = "0x4f2cfa1777acc8a36fe13b13974a9887893290aca5ce963672ceab400414a14e"
    order_hash_2 = "0x191ffd7937487e2389afcf1abe8679505fb1d8ebaaca123b5884729130d84147"
    order_hash_3 = "0xdbf22d68af2fdf3e455dc35a548d4b9915237e7b43d33659639560ae9a9f591f"

    probe2_payload = {
        "orders": [
            {
                "orderHash": order_hash_1,
                "chainId": 4663,
                "type": "Dutch_V3",
                "orderStatus": "filled",
                "swapper": SWAPPER_ADDR,
                "nonce": 1,
                "fillBlock": 84184928,
                "fillTimestamp": 1791551803,
                "cosignerData": {"decayStartBlock": 84184975, "exclusiveFiller": FILLER_ADDR},
            },
            {
                "orderHash": order_hash_2,
                "chainId": 4663,
                "type": "Dutch_V3",
                "orderStatus": "filled",
                "swapper": SWAPPER_ADDR,
                "nonce": 2,
                "fillBlock": 84183610,
                "fillTimestamp": 1791551668,
                "cosignerData": {"decayStartBlock": 84183656, "exclusiveFiller": FILLER_ADDR},
            },
            {
                "orderHash": order_hash_3,
                "chainId": 4663,
                "type": "Dutch_V3",
                "orderStatus": "filled",
                "swapper": SWAPPER_ADDR,
                "nonce": 3,
                "fillBlock": 84182068,
                "fillTimestamp": 1791551509,
                "cosignerData": {"decayStartBlock": 84182109, "exclusiveFiller": FILLER_ADDR},
            },
        ]
    }
    probe2_meta = {"status": 200, "finished_epoch": 1700000010.0, "raw_path": "/path/probe2.json"}
    events2 = collector.process_api_response(probe2_payload, probe2_meta)
    assert len(events2) == 3
    assert len(collector.discovered_orders) == 3

    # Re-running empty probe1 must NOT erase or overwrite discovered orders
    events1_again = collector.process_api_response(probe1_payload, probe1_meta)
    assert len(events1_again) == 0
    assert len(collector.discovered_orders) == 3
    assert order_hash_1 in collector.discovered_orders


def test_probe2_three_fills_exclusive_by_block_comparison():
    """All 3 probe 2 records have fillBlock < decayStartBlock -> excluded from open competition."""
    probe_records = [
        {"fillBlock": 84184928, "decayStartBlock": 84184975},
        {"fillBlock": 84183610, "decayStartBlock": 84183656},
        {"fillBlock": 84182068, "decayStartBlock": 84182109},
    ]

    for i, rec in enumerate(probe_records):
        ohash = "0x" + format(i + 1, "064x")
        raw_order = {
            "orderHash": ohash,
            "chainId": 4663,
            "type": "Dutch_V3",
            "orderStatus": "filled",
            "swapper": SWAPPER_ADDR,
            "nonce": i + 1,
            "fillBlock": rec["fillBlock"],
            "fillTimestamp": 1791550000 + i,
            "txHash": "0x" + "c" * 64,
            "cosignerData": {
                "decayStartBlock": rec["decayStartBlock"],
                "exclusiveFiller": FILLER_ADDR,
            },
        }
        parsed = parse_api_order_record(raw_order, seen_epoch=1700000000.0)
        assert parsed is not None
        assert parsed.fill_block < parsed.cosigner_decay_start_block
        assert parsed.is_exclusive_fill() is True
        # Excluded from open competition denominator
        assert parsed.is_open_competition_eligible() is False


def test_filled_order_dynamic_field_updates_preserving_identity():
    """Updating an existing order must update all dynamic API fields while preserving first-seen epoch and identity."""
    first_seen_epoch = 1700000000.0
    initial_order_dict = {
        "orderHash": DUMMY_ORDER_HASH,
        "chainId": 4663,
        "type": "Dutch_V3",
        "orderStatus": "open",
        "swapper": SWAPPER_ADDR,
        "nonce": 5,
        "input": {"token": TOKEN_IN, "amount": "1000"},
        "outputs": [{"token": TOKEN_OUT_1, "amount": "2000", "recipient": RECIPIENT_1}],
        "cosignerData": {"decayStartBlock": 84200000, "exclusiveFiller": FILLER_ADDR},
    }
    order = parse_api_order_record(initial_order_dict, seen_epoch=first_seen_epoch)
    assert order is not None
    assert order.order_status == "open"
    assert order.seen_count == 1
    assert order.first_seen_epoch == first_seen_epoch
    assert order.last_seen_epoch == first_seen_epoch
    assert order.tx_hash is None
    assert order.fill_block is None

    # Later observation: order transitioned to filled with txHash and settlement details
    second_seen_epoch = 1700000050.0
    tx_hash = "0x" + "d" * 64
    settled = [{"tokenOut": TOKEN_OUT_1, "amountIn": "1000", "amountOut": "2050", "tokenIn": TOKEN_IN}]
    updated_order_dict = {
        "orderHash": DUMMY_ORDER_HASH,
        "chainId": 4663,
        "type": "Dutch_V3",
        "orderStatus": "filled",
        "swapper": SWAPPER_ADDR,
        "nonce": 5,
        "input": {"token": TOKEN_IN, "amount": "1000"},
        "outputs": [{"token": TOKEN_OUT_1, "amount": "2050", "recipient": RECIPIENT_1}],
        "cosignerData": {"decayStartBlock": 84200000, "exclusiveFiller": FILLER_ADDR},
        "txHash": tx_hash,
        "fillBlock": 84199990,
        "fillTimestamp": 1791560000,
        "settledAmounts": settled,
    }
    new_order = parse_api_order_record(updated_order_dict, seen_epoch=second_seen_epoch)
    assert new_order is not None

    order.update_dynamic_fields(new_order)
    # First-seen epoch and order identity are preserved
    assert order.first_seen_epoch == first_seen_epoch
    assert order.seen_count == 2
    assert order.last_seen_epoch == second_seen_epoch

    # Dynamic fields are updated
    assert order.order_status == "filled"
    assert order.tx_hash == tx_hash.lower()
    assert order.fill_block == 84199990
    assert order.fill_timestamp == 1791560000
    assert order.settled_amounts == settled
    assert order.output_legs[0].amount == 2050
    assert order.is_exclusive_fill() is True


def test_known_hash_polling_and_dual_limiter():
    """Known hash query must use orderHash query parameter and honor <= 2.0 rps pacing."""
    collector = UniswapXResearchCollector(dry_run=True)
    assert collector.discovery_limiter.rate <= 1.0
    assert collector.known_poll_limiter.rate <= 2.0
    assert collector.total_limiter.rate <= 4.0

    mock_resp = MagicMock()
    mock_resp.status = 200
    mock_resp.read.return_value = json.dumps({"orders": []}).encode("utf-8")
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = False

    with patch("urllib.request.urlopen", return_value=mock_resp) as mock_urlopen:
        status, payload, meta = collector.poll_order_by_hash(DUMMY_ORDER_HASH)
        assert status == 200
        assert mock_urlopen.called
        req_arg = mock_urlopen.call_args[0][0]
        assert f"orderHash={DUMMY_ORDER_HASH}" in req_arg.full_url
        assert "chainId=4663" in req_arg.full_url


def test_terminal_and_first_seen_orders_are_not_repolled():
    collector = UniswapXResearchCollector(dry_run=True)
    collector.discovered_orders = {
        "0x" + "1" * 64: SimpleNamespace(order_status="filled", seen_count=3),
        "0x" + "2" * 64: SimpleNamespace(order_status="open", seen_count=1),
        "0x" + "3" * 64: SimpleNamespace(order_status="open", seen_count=2),
    }
    assert collector.pollable_known_hashes(10) == ["0x" + "3" * 64]


def test_rate_limiter_invariants_and_token_bucket():
    """Token limiter invariants: discovery <= 1.0 rps, known poll <= 2.0 rps, total <= 4.0 rps, burst=1."""
    collector = UniswapXResearchCollector()
    assert collector.discovery_limiter.rate == 1.0
    assert collector.known_poll_limiter.rate == 2.0
    assert collector.total_limiter.rate == 4.0
    assert collector.discovery_limiter.burst == 1.0
    assert collector.known_poll_limiter.burst == 1.0
    assert collector.total_limiter.burst == 1.0


def test_429_cooldown_excludes_valid_coverage():
    """HTTP 429 cooldown intervals must be strictly excluded from valid observation coverage."""
    tracker = ValidCoverageAccounting(
        start_iso="2026-10-09T12:00:00.000Z",
        start_epoch=1000.0,
    )
    # 5 seconds of valid polling
    tracker.record_interval(5.0, "VALID")
    # 10 seconds of 429 cooldown wait / skip
    tracker.record_interval(10.0, "COOLDOWN_429")
    # 2 seconds of network error
    tracker.record_interval(2.0, "ERROR")

    summary = tracker.finalize(end_epoch=1017.0)
    assert summary["valid_observation_seconds"] == 5.0
    assert summary["cooldown_seconds"] == 10.0
    assert summary["error_seconds"] == 2.0
    assert summary["total_wall_clock_seconds"] == 17.0
    # Valid coverage ratio: 5 / 17 = ~0.2941, not 1.0
    assert 0.29 <= summary["coverage_ratio"] <= 0.30


def test_utc_deadline_graceful_stop_and_effective_coverage(tmp_path):
    """run_bounded stops gracefully when requested UTC deadline is reached and calculates valid walltime only to last observation."""
    collector = UniswapXResearchCollector(
        data_dir=str(tmp_path),
        dry_run=False,
    )

    cur_time = [1000.0]
    deadline_t = 1010.0
    deadline_iso = "2026-10-09T10:16:50.000Z"

    mock_resp = MagicMock()
    mock_resp.status = 200
    mock_resp.read.return_value = json.dumps({"orders": []}).encode("utf-8")
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = False

    def mock_time():
        return cur_time[0]

    def fake_urlopen(req, timeout=10.0):
        # Advance time by 2 seconds per poll
        cur_time[0] += 2.0
        return mock_resp

    orig_save_ckpt = collector.save_checkpoint
    save_count = [0]
    def hook_save_ckpt(extra_meta=None):
        orig_save_ckpt(extra_meta=extra_meta)
        save_count[0] += 1
        if save_count[0] == 2:
            # Poll 2 completely finished; advance time past deadline before next iteration
            cur_time[0] = deadline_t + 5.0

    collector.save_checkpoint = hook_save_ckpt

    with patch("tools.onchain_research.gen_g008_uniswapx_collect.parse_and_validate_utc_deadline", return_value=deadline_t), \
         patch("time.time", side_effect=mock_time), \
         patch("urllib.request.urlopen", side_effect=fake_urlopen):
        res = collector.run_bounded(
            deadline_utc_iso=deadline_iso,
            poll_known_hashes=False,
        )

    assert res["completed"] is True
    assert res["polls_run"] == 2
    assert "coverage_accounting" in res
    cov = res["coverage_accounting"]
    assert cov["deadline_iso"] == deadline_iso
    # 2 observations with 2s elapsed between them => valid interval is 2.0s
    assert cov["valid_observation_seconds"] == 2.0
    # Stop is at deadline_t + 5.0, so wall clock is > 2.0s and only valid up to last observation
    assert cov["valid_observation_seconds"] < cov["total_wall_clock_seconds"]


def test_luna_hook_and_rpc_pool_boundary():
    """Optional Luna hook receives order notifications; RPC pool is None by default without network calls."""
    observed_calls = []
    updated_calls = []

    class DummyLunaHook:
        def on_order_observed(self, order, meta):
            observed_calls.append(order.order_hash)

        def on_order_updated(self, order, meta):
            updated_calls.append(order.order_hash)

    hook = DummyLunaHook()
    collector = UniswapXResearchCollector(
        luna_hook=hook,
        dry_run=True,
    )
    # Safe boundary: no RPC pool open by default
    assert collector.rpc_pool is None
    assert collector.get_chain_head_block() is None

    # Test hook invocation on observation
    payload = {
        "orders": [
            {
                "orderHash": DUMMY_ORDER_HASH,
                "chainId": 4663,
                "type": "Dutch_V3",
                "orderStatus": "open",
                "swapper": SWAPPER_ADDR,
                "nonce": 1,
            }
        ]
    }
    collector.process_api_response(payload, {"finished_epoch": 1000.0})
    assert len(observed_calls) == 1
    assert observed_calls[0] == DUMMY_ORDER_HASH

    # Second pass: trigger on_order_updated
    collector.process_api_response(payload, {"finished_epoch": 1001.0})
    assert len(updated_calls) == 1
    assert updated_calls[0] == DUMMY_ORDER_HASH

    # Mock RPC pool test via standard request API (no call method)
    mock_pool = MagicMock(spec=["request"])
    mock_pool.request.return_value = {"jsonrpc": "2.0", "id": 1, "result": "0x5048f8f"}  # 84184975
    collector.rpc_pool = mock_pool
    assert collector.get_chain_head_block() == 84184975
    mock_pool.request.assert_called_once_with("eth_blockNumber")
    assert not hasattr(mock_pool, "call")


# ==============================================================================
# 8. Mandatory Regression Tests for Hard Correctness Fixes
# ==============================================================================

def test_fake_rpc_pool_parses_hex_head_and_has_no_call_attribute():
    """Hard Fix 1: get_chain_head_block uses RhRpcPool.request('eth_blockNumber') and parses result dict; no call attribute."""
    class FakeRhRpcPool:
        def __init__(self, hex_val: str):
            self.hex_val = hex_val
            self.calls_received = []

        def request(self, method: str, params: Optional[List[Any]] = None) -> Dict[str, Any]:
            self.calls_received.append((method, params))
            return {"jsonrpc": "2.0", "id": 1, "result": self.hex_val}

    fake_pool = FakeRhRpcPool("0x1237")
    assert not hasattr(fake_pool, "call")

    collector = UniswapXResearchCollector(rpc_pool=fake_pool)
    head_block = collector.get_chain_head_block()

    assert head_block == 4663  # 0x1237
    assert len(fake_pool.calls_received) == 1
    assert fake_pool.calls_received[0] == ("eth_blockNumber", None)

    # Test high block number: 85000000 is 0x510ffc0
    fake_pool.hex_val = hex(85000000)
    assert collector.get_chain_head_block() == 85000000


def test_deterministic_wall_clock_coverage_and_interval_accounting():
    """Hard Fix 2: 200 at t=0 then 200 at t=3 => 3 valid seconds; 429 at t=3 to t=303 => cooldown excluded;

    First successful response after cooldown starts new interval; gap > max gap becomes explicit unavailable gap.
    """
    tracker = ValidCoverageAccounting(
        start_iso="2026-10-09T00:00:00.000Z",
        start_epoch=0.0,
        max_observation_gap_s=10.0,
    )

    # 1. First observation at t=0: observation instant (0 valid seconds coverage)
    tracker.record_poll_completion(status=200, finish_epoch=0.0, request_type="DISCOVERY")
    assert tracker.valid_observation_seconds == 0.0
    assert tracker.last_successful_observation_epoch == 0.0

    # 2. Second observation at t=3: gap is 3.0s <= 10.0s max_gap => 3 valid seconds
    tracker.record_poll_completion(status=200, finish_epoch=3.0, request_type="DISCOVERY")
    assert tracker.valid_observation_seconds == 3.0
    assert tracker.last_successful_observation_epoch == 3.0

    # 3. HTTP 429 at t=3 with 300s cooldown (from t=3 to t=303)
    tracker.record_poll_completion(status=429, finish_epoch=3.0, request_type="DISCOVERY")
    tracker.record_cooldown_interval(start_epoch=3.0, end_epoch=303.0, reason="COOLDOWN_429")
    # Cooldown interval is counted in cooldown_seconds, NOT in valid_observation_seconds
    assert tracker.valid_observation_seconds == 3.0
    assert tracker.cooldown_seconds == 300.0
    assert tracker.last_successful_observation_epoch is None

    # 4. First successful response after cooldown at t=303: starts a new interval (0s incremental coverage)
    tracker.record_poll_completion(status=200, finish_epoch=303.0, request_type="DISCOVERY")
    assert tracker.valid_observation_seconds == 3.0
    assert tracker.last_successful_observation_epoch == 303.0

    # 5. Gap > max observation gap (t=303 to t=320 is 17s > 10.0s):
    # Becomes explicit unavailable gap, NOT valid
    tracker.record_poll_completion(status=200, finish_epoch=320.0, request_type="DISCOVERY")
    assert tracker.valid_observation_seconds == 3.0  # Not increased
    assert tracker.last_successful_observation_epoch == 320.0  # Reset to t=320 as new interval start

    # Check that the 17s gap is recorded in unavailable_intervals
    gap_intervals = [i for i in tracker.unavailable_intervals if i.get("reason") == "MAX_GAP_EXCEEDED"]
    assert len(gap_intervals) == 1
    assert gap_intervals[0]["start_epoch"] == 303.0
    assert gap_intervals[0]["end_epoch"] == 320.0
    assert gap_intervals[0]["duration_s"] == 17.0

    # 6. Subsequent timely observation at t=324 (gap = 4.0s <= 10.0s):
    tracker.record_poll_completion(status=200, finish_epoch=324.0, request_type="DISCOVERY")
    assert tracker.valid_observation_seconds == 7.0  # 3.0 + 4.0

    # Finalize at t=330
    summary = tracker.finalize(end_epoch=330.0)
    assert summary["max_observation_gap_s"] == 10.0
    assert summary["valid_observation_seconds"] == 7.0
    assert summary["cooldown_seconds"] == 300.0
    assert summary["total_wall_clock_seconds"] == 330.0


def test_deadline_validation_fail_closed_before_network(tmp_path):
    """Hard Fix 3: Invalid, naive, or past deadline raises ValueError before starting network; never silently set deadline=None."""
    collector = UniswapXResearchCollector(data_dir=str(tmp_path))

    with patch("urllib.request.urlopen") as mock_urlopen:
        # 1. Invalid string format
        with pytest.raises(ValueError, match="Invalid deadline_utc_iso format"):
            collector.run_bounded(deadline_utc_iso="not-a-date")

        # 2. Timezone-naive string
        with pytest.raises(ValueError, match="must be timezone-aware"):
            collector.run_bounded(deadline_utc_iso="2026-10-09T12:00:00")

        # 3. Past deadline
        past_iso = "2020-01-01T00:00:00.000Z"
        with pytest.raises(ValueError, match="is in the past or equal to current time"):
            collector.run_bounded(deadline_utc_iso=past_iso)

        # 4. Equal deadline
        now_iso = utc_iso_now()
        with pytest.raises(ValueError, match="is in the past or equal to current time"):
            collector.run_bounded(deadline_utc_iso=now_iso)

        # Network MUST NOT have been invoked on any failed validation
        assert not mock_urlopen.called


def test_malformed_http200_body_persisted_verbatim_with_status_200(tmp_path):
    """Hard Fix 4: Malformed HTTP 200 body lands byte-identically in raw dir with status 200 and parse_error;

    Does not replace body with exception text; preserves error bodies on HTTP errors.
    """
    raw_dir = tmp_path / "raw"
    collector = UniswapXResearchCollector(
        data_dir=str(tmp_path),
        raw_dir=str(raw_dir),
    )

    malformed_bytes = b"<html><head><title>502 Bad Gateway HTML Body</title></head><body>Bad JSON</body></html>"

    mock_resp = MagicMock()
    mock_resp.status = 200
    mock_resp.read.return_value = malformed_bytes
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = False

    with patch("urllib.request.urlopen", return_value=mock_resp):
        status, data, meta = collector.poll_api_url("https://api.uniswap.org/v2/orders")

    # Status must remain 200
    assert status == 200
    # Data is None because JSON parse failed
    assert data is None
    # Parse error recorded in metadata
    assert "parse_error" in meta
    assert "JSONDecodeError" in meta["parse_error"]

    # Verify byte-identical verbatim persistence in raw dir
    raw_file = Path(meta["raw_path"])
    assert raw_file.exists()
    assert raw_file.read_bytes() == malformed_bytes
    assert "status_200" in raw_file.name or "_200_" in raw_file.name
    # Must NOT contain exception text
    assert b"JSONDecodeError" not in raw_file.read_bytes()

    # Test HTTP Error keeps provided error body
    error_body = b'{"error": "Too Many Requests Rate Limited"}'
    http_err = urllib.error.HTTPError(
        url="https://api.uniswap.org/v2/orders",
        code=429,
        msg="Too Many Requests",
        hdrs={"Retry-After": "60"},
        fp=None,
    )
    http_err.read = MagicMock(return_value=error_body)

    with patch("urllib.request.urlopen", side_effect=http_err):
        err_status, err_data, err_meta = collector.poll_api_url("https://api.uniswap.org/v2/orders")

    assert err_status == 429
    assert err_data is None
    err_file = Path(err_meta["raw_path"])
    assert err_file.exists()
    assert err_file.read_bytes() == error_body


def test_quote_fill_hook_explicitly_uses_injected_read_only_rpc_pool(tmp_path):
    """Quote/fill integration is opt-in and is wired only to the supplied pool."""
    pool = object()
    collector = UniswapXResearchCollector(
        data_dir=str(tmp_path),
        rpc_pool=pool,
        enable_quote_fill_hook=True,
    )
    assert type(collector.luna_hook).__name__ == "LunaQuoteFillHook"
    assert collector.luna_hook.rpc_pool is pool
    assert collector.luna_hook.data_dir == tmp_path.resolve()
    assert collector.luna_hook.close(timeout_s=1.0)


# ==============================================================================
# 8. Open-Order Discovery & Safe Headers & Scope UNKNOWN Tests
# ==============================================================================

def test_default_discovery_url_strictly_includes_open_and_rejects_cursor():
    """Default discovery query must specify orderStatus=open, Dutch_V3, chainId=4663, limit=50 without cursor."""
    collector = UniswapXResearchCollector(dry_run=True)
    assert "orderStatus=open" in DEFAULT_ORDERS_API_URL
    assert "orderStatus=open" in DEFAULT_DISCOVERY_API_URL
    assert "orderStatus=open" in collector.orders_api_url

    parsed_url = urllib.parse.urlparse(collector.orders_api_url)
    qs = urllib.parse.parse_qs(parsed_url.query)

    assert qs["chainId"] == ["4663"]
    assert qs["limit"] == ["50"]
    assert qs["orderType"] == ["Dutch_V3"]
    assert qs["orderStatus"] == ["open"]

    # Official swagger specifies no cursor pagination; forbid cursor and fake sort
    assert "cursor" not in qs
    assert "sort" not in qs
    assert "sortKey" not in qs

    # Query filter property matches parsed values
    q_filter = collector.discovery_query_filter
    assert q_filter.get("chainId") == 4663
    assert q_filter.get("limit") == 50
    assert q_filter.get("orderType") == "Dutch_V3"
    assert q_filter.get("orderStatus") == "open"


def test_safe_response_headers_allowlist_and_sensitive_drop():
    """Safe response headers allowlist preserves Date, Age, ETag, Cache-Control and drops all others."""
    raw_headers = {
        "Date": "Wed, 09 Oct 2026 14:00:00 GMT",
        "Age": "12",
        "ETag": '"abc123xyz"',
        "Cache-Control": "public, max-age=5",
        "Set-Cookie": "session_token=secret_value; Secure; HttpOnly",
        "Authorization": "Bearer sensitive_api_key",
        "X-API-Key": "my_secret_token",
        "Server": "cloudflare",
        "CF-RAY": "123456789",
    }
    safe = extract_safe_response_headers(raw_headers)
    assert len(safe) == 4
    assert safe["Date"] == "Wed, 09 Oct 2026 14:00:00 GMT"
    assert safe["Age"] == "12"
    assert safe["ETag"] == '"abc123xyz"'
    assert safe["Cache-Control"] == "public, max-age=5"

    # All sensitive/token/cookie headers must be stripped
    assert "Set-Cookie" not in safe
    assert "Authorization" not in safe
    assert "X-API-Key" not in safe
    assert "Server" not in safe
    assert "CF-RAY" not in safe


def test_poll_api_url_records_safe_headers_and_latency(tmp_path):
    """poll_api_url persists allowlisted safe headers and explicit response latency."""
    collector = UniswapXResearchCollector(data_dir=str(tmp_path), dry_run=False)

    payload_bytes = json.dumps({"orders": []}).encode("utf-8")
    mock_resp = MagicMock()
    mock_resp.status = 200
    mock_resp.read.return_value = payload_bytes
    mock_resp.headers = {
        "Date": "Wed, 09 Oct 2026 14:30:00 GMT",
        "ETag": '"deadbeef"',
        "Set-Cookie": "secret_cookie=val",
    }
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = False

    with patch("urllib.request.urlopen", return_value=mock_resp):
        status, data, meta = collector.poll_orders_api()

    assert status == 200
    assert "response_headers" in meta
    assert meta["response_headers"].get("Date") == "Wed, 09 Oct 2026 14:30:00 GMT"
    assert meta["response_headers"].get("ETag") == '"deadbeef"'
    assert "Set-Cookie" not in meta["response_headers"]
    assert "response_time_ms" in meta
    assert isinstance(meta["response_time_ms"], float)
    assert meta["response_time_ms"] >= 0.0


def test_checkpoint_and_events_query_filter_status_counts_and_scope_unknown(tmp_path):
    """Checkpoint and events write actual query filter, status counts, and explicit UNKNOWN scope."""
    collector = UniswapXResearchCollector(data_dir=str(tmp_path), dry_run=True)

    # Populate 3 discovered orders across different statuses
    open_order_1 = parse_api_order_record({
        "orderHash": "0x" + "1" * 64, "chainId": 4663, "type": "Dutch_V3", "orderStatus": "open",
        "swapper": SWAPPER_ADDR, "nonce": 1, "input": {"token": TOKEN_IN, "amount": "100"},
        "outputs": [{"token": TOKEN_OUT_1, "amount": "200", "recipient": RECIPIENT_1}],
    }, seen_epoch=1000.0)
    open_order_2 = parse_api_order_record({
        "orderHash": "0x" + "2" * 64, "chainId": 4663, "type": "Dutch_V3", "orderStatus": "open",
        "swapper": SWAPPER_ADDR, "nonce": 2, "input": {"token": TOKEN_IN, "amount": "300"},
        "outputs": [{"token": TOKEN_OUT_1, "amount": "400", "recipient": RECIPIENT_1}],
    }, seen_epoch=1000.0)
    filled_order_3 = parse_api_order_record({
        "orderHash": "0x" + "3" * 64, "chainId": 4663, "type": "Dutch_V3", "orderStatus": "filled",
        "swapper": SWAPPER_ADDR, "nonce": 3, "input": {"token": TOKEN_IN, "amount": "500"},
        "outputs": [{"token": TOKEN_OUT_1, "amount": "600", "recipient": RECIPIENT_1}],
    }, seen_epoch=1000.0)

    collector.discovered_orders = {
        open_order_1.order_hash: open_order_1,
        open_order_2.order_hash: open_order_2,
        filled_order_3.order_hash: filled_order_3,
    }
    collector.latest_discovery_order_count = 2

    collector.save_checkpoint()

    ckpt_file = tmp_path / "checkpoint.json"
    assert ckpt_file.exists()
    ckpt = json.loads(ckpt_file.read_text(encoding="utf-8"))

    # Verify query filter
    assert ckpt["query_filter"] == {
        "chainId": 4663,
        "limit": 50,
        "orderType": "Dutch_V3",
        "orderStatus": "open",
    }
    # Verify status breakdown counts
    assert ckpt["status_counts"] == {"open": 2, "filled": 1}
    assert ckpt["unique_orders_discovered"] == 3

    # Verify order scope boundary: single-page open scope, full universe UNKNOWN
    order_scope = ckpt["order_scope"]
    assert order_scope["scope_type"] == "LATEST_OPEN_PAGE_ONLY"
    assert order_scope["page_limit"] == 50
    assert order_scope["latest_page_order_count"] == 2
    assert order_scope["is_page_full_50"] is False
    assert order_scope["earlier_open_orders"] == "UNKNOWN"
    assert order_scope["full_order_universe"] == "UNKNOWN"
    assert order_scope["network_coverage_separated"] is True

    # Verify network observation coverage is distinct from order scope
    assert "network_coverage_accounting" in ckpt
    assert "coverage_ratio" in ckpt["network_coverage_accounting"]

    # Verify events format
    meta = {
        "status": 200, "finished_epoch": 1000.0, "raw_path": str(tmp_path / "raw_1.json"),
        "sha256": "abcdef", "content_length": 100,
        "response_headers": {"Date": "Wed, 09 Oct 2026 14:00:00 GMT", "ETag": '"etag1"'},
        "response_time_ms": 125.4,
        "url": DEFAULT_DISCOVERY_API_URL,
    }
    events = collector.process_api_response({
        "orders": [{
            "orderHash": "0x" + "4" * 64, "chainId": 4663, "type": "Dutch_V3", "orderStatus": "open",
            "swapper": SWAPPER_ADDR, "nonce": 4, "input": {"token": TOKEN_IN, "amount": "100"},
            "outputs": [{"token": TOKEN_OUT_1, "amount": "200", "recipient": RECIPIENT_1}],
        }]
    }, meta)
    assert len(events) == 1
    ev = events[0]
    assert ev["response_headers"] == {"Date": "Wed, 09 Oct 2026 14:00:00 GMT", "ETag": '"etag1"'}
    assert ev["response_time_ms"] == 125.4
    assert ev["query_filter"]["orderStatus"] == "open"
    assert ev["order_scope_type"] == "LATEST_OPEN_PAGE_ONLY"


def test_known_poll_query_does_not_filter_open_allowing_terminal_transition():
    """Known hash status polling must not include orderStatus=open so terminal updates are not lost."""
    collector = UniswapXResearchCollector(dry_run=True)
    test_hash = "0x" + "e" * 64
    mock_resp = MagicMock()
    mock_resp.status = 200
    mock_resp.read.return_value = json.dumps({"orders": []}).encode("utf-8")
    mock_resp.headers = {"Date": "Wed, 09 Oct 2026 14:00:00 GMT"}
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = False

    with patch("urllib.request.urlopen", return_value=mock_resp) as mock_urlopen:
        status, payload, meta = collector.poll_order_by_hash(test_hash)
        assert status == 200
        req_arg = mock_urlopen.call_args[0][0]
        # Query must target specific orderHash on chainId without orderStatus=open filter
        assert f"orderHash={test_hash}" in req_arg.full_url
        assert "chainId=4663" in req_arg.full_url
        assert "orderStatus" not in req_arg.full_url


def test_open_sample_qualifies_for_public_competition_and_decay_window():
    """Open orders qualify for public competition depending on decayStartBlock and exclusiveFiller."""
    # 1. Order without exclusive filler is immediately public
    order_no_filler = ParsedOrder(
        order_hash=DUMMY_ORDER_HASH, chain_id=4663, order_type="Dutch_V3", order_status="open",
        swapper=SWAPPER_ADDR, nonce=1, created_at=1000, deadline=2000, reactor=CANONICAL_REACTOR,
        input_token=TOKEN_IN, input_amount=100, output_legs=[],
        cosigner_exclusive_filler=None, cosigner_decay_start_block=85000000,
        cosigner_input_override=None, cosigner_output_overrides=[],
        encoded_order="", signature="", first_seen_epoch=1.0, last_seen_epoch=1.0,
    )
    win1 = classify_order_window(order_no_filler, current_block=84900000)
    assert win1["window_category"] == "OPEN_WINDOW"
    assert win1["is_exclusive"] is False
    assert order_no_filler.is_open_competition_eligible() is True

    # 2. Order with exclusive filler before decayStartBlock is in exclusive window (not public open)
    order_excl = ParsedOrder(
        order_hash=DUMMY_ORDER_HASH, chain_id=4663, order_type="Dutch_V3", order_status="open",
        swapper=SWAPPER_ADDR, nonce=2, created_at=1000, deadline=2000, reactor=CANONICAL_REACTOR,
        input_token=TOKEN_IN, input_amount=100, output_legs=[],
        cosigner_exclusive_filler=FILLER_ADDR, cosigner_decay_start_block=85000000,
        cosigner_input_override=None, cosigner_output_overrides=[],
        encoded_order="", signature="", first_seen_epoch=1.0, last_seen_epoch=1.0,
    )
    win2 = classify_order_window(order_excl, current_block=84999900)
    assert win2["window_category"] == "EXCLUSIVE_WINDOW"
    assert win2["is_exclusive"] is True

    # 3. Order with exclusive filler after decayStartBlock enters open window (public)
    win3 = classify_order_window(order_excl, current_block=85000010)
    assert win3["window_category"] == "OPEN_WINDOW"
    assert win3["is_exclusive"] is False


def test_filled_order_update_enqueues_receipt_without_quote(tmp_path):
    """Filled order update must enqueue fill receipt verification and must never generate a quote."""
    from tools.onchain_research.gen_g008_route_quote_fill import LunaQuoteFillHook

    raw_dir = tmp_path / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    raw_file = raw_dir / "raw_filled_test.json"

    filled_order_hash = "0x" + "b" * 64
    raw_payload = {
        "orders": [{
            "orderHash": filled_order_hash,
            "chainId": 4663,
            "type": "Dutch_V3",
            "orderStatus": "filled",
            "swapper": SWAPPER_ADDR,
            "nonce": 99,
            "txHash": "0x" + "c" * 64,
            "fillBlock": 84184928,
            "fillTimestamp": 1791551803,
            "cosignerData": {
                "decayStartBlock": 84184975,
                "exclusiveFiller": FILLER_ADDR,
                "inputOverride": "1000",
                "outputOverrides": ["2000"],
            },
            "input": {"token": TOKEN_IN, "amount": "1000", "startAmount": "1000", "minAmount": "0", "maxAmount": "1000",
                      "adjustmentPerGweiBaseFee": 0, "curve": {"relativeBlocks": [], "relativeAmounts": []}},
            "outputs": [{"token": TOKEN_OUT_1, "recipient": RECIPIENT_1, "amount": "2000", "startAmount": "2000",
                         "minAmount": "1000", "maxAmount": "2000", "adjustmentPerGweiBaseFee": 0,
                         "curve": {"relativeBlocks": [], "relativeAmounts": []}}],
        }]
    }
    raw_file.write_text(json.dumps(raw_payload), encoding="utf-8")

    # Mock RPC pool that returns unproven receipt (simulated read-only call)
    mock_pool = MagicMock()
    mock_pool.request.return_value = {"result": None}

    hook = LunaQuoteFillHook(rpc_pool=mock_pool, data_dir=tmp_path)
    parsed = parse_api_order_record(raw_payload["orders"][0], seen_epoch=1700000000.0)

    event_meta = {
        "order_hash": filled_order_hash,
        "raw_response_path": str(raw_file),
        "raw_sha256": hashlib.sha256(raw_file.read_bytes()).hexdigest(),
        "observation_iso": utc_iso_now(),
        "observation_epoch": 1700000000.0,
    }

    # Call on_order_updated with filled status
    hook.on_order_updated(parsed, event_meta)

    # Allow worker thread to drain
    drained = hook.close(timeout_s=2.0)
    assert drained is True

    # Verify: fills.jsonl exists and contains the fill receipt record
    fills_file = tmp_path / "fills.jsonl"
    assert fills_file.exists()
    fill_record = json.loads(fills_file.read_text(encoding="utf-8").strip())
    assert fill_record["order_hash"] == filled_order_hash
    assert fill_record["api_order_status"] == "filled"

    # Verify: quotes.jsonl must NOT exist or be empty (filled orders are never quoted)
    quotes_file = tmp_path / "quotes.jsonl"
    assert not quotes_file.exists() or quotes_file.read_text(encoding="utf-8").strip() == ""

