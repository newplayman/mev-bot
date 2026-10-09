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
import json
import time
import pytest
from tools.onchain_research.gen_g008_uniswapx_collect import (
    CANONICAL_REACTOR,
    FILL_EVENT_TOPIC0,
    MAX_API_RPS,
    ZERO_ADDRESS,
    OutputLeg,
    ParsedOrder,
    RouteQuoteEvidence,
    TokenBucketLimiter,
    UniswapXResearchCollector,
    classify_order_window,
    parse_api_order_record,
    parse_order_outputs,
    reconcile_fill_evidence,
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

