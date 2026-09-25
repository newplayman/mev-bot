#!/usr/bin/env python3
"""
tools/test_shadow_reconcile.py -- R16-SHADOW0 requirement 7: zero-network
unit tests for tools/shadow/reconcile.py's WIN/LOSE/TIE/UNRESOLVED rules and
its capture-rate/capturable-profit summary, including the DEGENERATE-marking
requirement (small-n judged sets, non-positive actual_run_hours).
"""
from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.shadow.reconcile import (
    ClosingEvent,
    Verdict,
    find_closing_event,
    judge_order,
    summarize,
)

POOL_CHEAP = "0xcheap"
POOL_EXP = "0xexp"


def _order(hurdle_bps=60.0, price_cheap=100.0, price_expensive=101.0, planned_submit_at_utc=1000.0,
           est_net_profit_usd=5.0):
    return {
        "pool_cheap": POOL_CHEAP, "pool_expensive": POOL_EXP, "hurdle_bps": hurdle_bps,
        "price_cheap": price_cheap, "price_expensive": price_expensive,
        "planned_submit_at_utc": planned_submit_at_utc, "est_net_profit_usd": est_net_profit_usd,
    }


def test_find_closing_event_when_gap_closes():
    order = _order()
    events = [
        (101, 0, "0xtx1", POOL_CHEAP, 100.5),   # gap now (101-100.5)/100.5*10000 ~ 50bps < hurdle(60) -> closes here
    ]
    ev = find_closing_event(order, events)
    assert ev is not None
    assert ev.block_number == 101
    assert ev.tx_hash == "0xtx1"


def test_find_closing_event_none_when_never_closes():
    order = _order()
    events = [
        (101, 0, "0xtx1", POOL_CHEAP, 100.0),  # gap stays at 100 bps > hurdle(60)
        (102, 0, "0xtx2", POOL_EXP, 101.0),
    ]
    assert find_closing_event(order, events) is None


def test_judge_order_win_when_our_block_earlier():
    order = _order()
    closing = ClosingEvent(block_number=105, log_index=0, tx_hash="0xtx", gap_bps_after=10.0)
    result = judge_order(order, closing, block_time_estimator=lambda ts: 103)
    assert result.verdict == Verdict.WIN


def test_judge_order_lose_when_our_block_later():
    order = _order()
    closing = ClosingEvent(block_number=100, log_index=0, tx_hash="0xtx", gap_bps_after=10.0)
    result = judge_order(order, closing, block_time_estimator=lambda ts: 103)
    assert result.verdict == Verdict.LOSE


def test_judge_order_tie_when_same_block():
    order = _order()
    closing = ClosingEvent(block_number=103, log_index=0, tx_hash="0xtx", gap_bps_after=10.0)
    result = judge_order(order, closing, block_time_estimator=lambda ts: 103)
    assert result.verdict == Verdict.TIE


def test_judge_order_unresolved_without_closing_event():
    order = _order()
    result = judge_order(order, None, block_time_estimator=lambda ts: 103)
    assert result.verdict == Verdict.UNRESOLVED


def test_judge_order_unresolved_without_block_time_estimator():
    order = _order()
    closing = ClosingEvent(block_number=105, log_index=0, tx_hash="0xtx", gap_bps_after=10.0)
    result = judge_order(order, closing, block_time_estimator=None)
    assert result.verdict == Verdict.UNRESOLVED


def test_judge_order_unresolved_when_estimator_returns_none():
    order = _order()
    closing = ClosingEvent(block_number=105, log_index=0, tx_hash="0xtx", gap_bps_after=10.0)
    result = judge_order(order, closing, block_time_estimator=lambda ts: None)
    assert result.verdict == Verdict.UNRESOLVED


def test_summarize_capture_rate_and_degenerate_small_n():
    results = [
        judge_order(_order(est_net_profit_usd=5.0), ClosingEvent(105, 0, "t", 10.0), lambda ts: 103),  # WIN
        judge_order(_order(est_net_profit_usd=3.0), ClosingEvent(100, 0, "t", 10.0), lambda ts: 103),  # LOSE
    ]
    summary = summarize(results, actual_run_hours=2.0)
    assert summary.win_count == 1
    assert summary.lose_count == 1
    assert summary.judged_count == 2
    assert abs(summary.capture_rate - 0.5) < 1e-9
    assert abs(summary.capturable_net_profit_usd - 5.0) < 1e-9
    assert abs(summary.capturable_net_profit_usd_per_day - (5.0 / 2.0 * 24.0)) < 1e-9
    assert summary.degenerate  # judged_count=2 < MIN_JUDGED_N_FOR_NONDEGENERATE(5)
    assert any("judged_count" in r for r in summary.degenerate_reasons)


def test_summarize_degenerate_when_zero_actual_run_hours():
    results = [judge_order(_order(), ClosingEvent(105, 0, "t", 10.0), lambda ts: 103)]
    summary = summarize(results, actual_run_hours=0.0)
    assert summary.capturable_net_profit_usd_per_day is None
    assert summary.degenerate
    assert any("actual_run_hours" in r for r in summary.degenerate_reasons)


def test_summarize_capture_rate_none_when_no_judged_orders():
    results = [judge_order(_order(), None, lambda ts: 103)]  # UNRESOLVED only
    summary = summarize(results, actual_run_hours=1.0)
    assert summary.judged_count == 0
    assert summary.capture_rate is None
    assert summary.degenerate
