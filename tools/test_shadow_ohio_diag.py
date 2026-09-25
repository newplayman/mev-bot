#!/usr/bin/env python3
"""
tools/test_shadow_ohio_diag.py -- R16-OHIO-DIAG (coordinator follow-up,
2026-09-26): zero-network unit tests for the quote-failure-reason
classifier, the pre-quote UNPRICED_TOKEN_PAIR filter, and the
per-independent-event closing-verdict aggregation added to
tools/shadow/pipeline.py after the Ohio 2h live window showed
quotes_failed=60,273/65,808 (91.6%) with no reason breakdown at all.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.radar_full_scanner import USDG_ADDR, WETH_ADDR
from tools.shadow.pipeline import aggregate_closing_verdicts_by_event, classify_quote_fail_reason, pair_is_priceable


# ---------------------------------------------------------------------------
# classify_quote_fail_reason
# ---------------------------------------------------------------------------

def test_classify_http_429():
    assert classify_quote_fail_reason("ETH_CALL_FAILED: HTTP 429") == "ETH_CALL_FAILED:HTTP_429"


def test_classify_http_other_status():
    assert classify_quote_fail_reason("ETH_CALL_FAILED: HTTP 503") == "ETH_CALL_FAILED:HTTP_503"


def test_classify_connection_error():
    assert classify_quote_fail_reason("ETH_CALL_FAILED: connection error (TimeoutError)") == "ETH_CALL_FAILED:CONNECTION_ERROR"


def test_classify_jsonrpc_error_code_no_data():
    reason = "ETH_CALL_FAILED: {'code': -32000, 'message': 'historical state is not available'}"
    assert classify_quote_fail_reason(reason) == "ETH_CALL_FAILED:JSONRPC_-32000"


def test_classify_revert_with_selector_data():
    reason = ("ETH_CALL_FAILED: {'code': 3, 'message': 'execution reverted', "
              "'data': '0x08c379a00000000000000000000000000000000000000000000000000000000000000020'}")
    bucket = classify_quote_fail_reason(reason)
    assert bucket == "ETH_CALL_REVERT_SELECTOR:0x08c379a0"  # standard Error(string) selector


def test_classify_unclassified_eth_call_failure():
    assert classify_quote_fail_reason("ETH_CALL_FAILED: something unexpected") == "ETH_CALL_FAILED:UNCLASSIFIED"


def test_classify_non_eth_call_reasons_bucket_by_prefix():
    assert classify_quote_fail_reason("QUOTER_REVERT_OR_ZERO_SIZE") == "QUOTER_REVERT_OR_ZERO_SIZE"
    assert classify_quote_fail_reason("MISSING_ETH_PRICE: cannot price gas cost in USD") == "MISSING_ETH_PRICE"
    assert classify_quote_fail_reason("FLASHLOAN_CAP_TOO_LOW: no tier fits") == "FLASHLOAN_CAP_TOO_LOW"


# ---------------------------------------------------------------------------
# pair_is_priceable
# ---------------------------------------------------------------------------

def test_pair_is_priceable_with_usdg():
    assert pair_is_priceable((USDG_ADDR, "0xdeadbeef00000000000000000000000000dead")) is True


def test_pair_is_priceable_with_weth():
    assert pair_is_priceable(("0xdeadbeef00000000000000000000000000dead", WETH_ADDR)) is True


def test_pair_is_priceable_neither_is_unpriceable():
    assert pair_is_priceable(("0xaaaa000000000000000000000000000000aaaa", "0xbbbb000000000000000000000000000000bbbb")) is False


# ---------------------------------------------------------------------------
# aggregate_closing_verdicts_by_event
# ---------------------------------------------------------------------------

def _rec(target_block, pool_cheap, pool_expensive, verdict):
    return {"target_block": target_block, "pool_cheap": pool_cheap, "pool_expensive": pool_expensive, "verdict": verdict}


def test_aggregate_groups_same_block_same_pair_as_one_event():
    records = [
        _rec(100, "0xA", "0xB", "TIE"),
        _rec(100, "0xA", "0xB", "TIE"),
        _rec(100, "0xA", "0xB", "TIE"),
    ]
    agg = aggregate_closing_verdicts_by_event(records)
    assert agg["per_order_counts"] == {"TIE": 3}
    assert agg["per_event_counts"] == {"TIE": 1}
    assert agg["total_orders"] == 3
    assert agg["total_independent_events"] == 1
    assert agg["mixed_verdict_events"] == 0


def test_aggregate_same_block_different_pair_stays_two_events():
    records = [
        _rec(72555005, "0xA", "0xB", "TIE"),
        _rec(72555005, "0xA", "0xB", "TIE"),
        _rec(72555005, "0xA", "0xB", "TIE"),
        _rec(72555005, "0xC", "0xD", "WIN"),
        _rec(72555005, "0xC", "0xD", "WIN"),
        _rec(72555005, "0xC", "0xD", "WIN"),
    ]
    agg = aggregate_closing_verdicts_by_event(records)
    assert agg["per_order_counts"] == {"TIE": 3, "WIN": 3}
    assert agg["per_event_counts"] == {"TIE": 1, "WIN": 1}
    assert agg["total_orders"] == 6
    assert agg["total_independent_events"] == 2


def test_aggregate_pool_order_does_not_create_spurious_events():
    # Same pair, but pool_cheap/pool_expensive swapped between two orders --
    # still the SAME underlying pool pair and must collapse to one event.
    records = [
        _rec(100, "0xA", "0xB", "WIN"),
        _rec(100, "0xB", "0xA", "WIN"),
    ]
    agg = aggregate_closing_verdicts_by_event(records)
    assert agg["total_independent_events"] == 1


def test_aggregate_mixed_verdicts_within_one_event_uses_priority_and_is_flagged():
    records = [
        _rec(100, "0xA", "0xB", "LOSE"),
        _rec(100, "0xA", "0xB", "WIN"),
    ]
    agg = aggregate_closing_verdicts_by_event(records)
    assert agg["mixed_verdict_events"] == 1
    assert agg["per_event_counts"] == {"WIN": 1}  # WIN wins the priority tie-break


def test_aggregate_matches_the_real_ohio_window_shape():
    # Reproduces the real R16-SHADOW-OHIO 2h window's 8 written orders /
    # 8 per-order verdicts (1 WIN, 3 TIE, 3 WIN, 1 STILL_OPEN) collapsing to
    # 4 independent events (target_block=72524408 WIN; three orders at
    # target_block=72555005 split into a 3x TIE pool-pair, a 3x WIN
    # pool-pair, and 1 STILL_OPEN with no pool pair recorded distinctly).
    records = [
        _rec(72524408, "0xP1", "0xP2", "WIN"),
        _rec(72555005, "0xP3", "0xP4", "TIE"),
        _rec(72555005, "0xP3", "0xP4", "TIE"),
        _rec(72555005, "0xP3", "0xP4", "TIE"),
        _rec(72555005, "0xP5", "0xP6", "WIN"),
        _rec(72555005, "0xP5", "0xP6", "WIN"),
        _rec(72555005, "0xP5", "0xP6", "WIN"),
        _rec(72555005, "0xP7", "0xP8", "STILL_OPEN"),
    ]
    agg = aggregate_closing_verdicts_by_event(records)
    assert agg["total_orders"] == 8
    assert agg["total_independent_events"] == 4
    assert agg["per_event_counts"] == {"WIN": 2, "TIE": 1, "STILL_OPEN": 1}
