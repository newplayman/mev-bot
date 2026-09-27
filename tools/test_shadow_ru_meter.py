#!/usr/bin/env python3
"""
tools/test_shadow_ru_meter.py -- R18-C3: zero-network unit tests for
tools/shadow/ru_meter.py's RuMeter (per-method counting + periodic JSONL
flush) and RuBudget (hourly token bucket).
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from tools.shadow.ru_meter import CHAINSTACK_RU_WEIGHTS, DEFAULT_RU_WEIGHT, RuBudget, RuMeter, ru_weight_for


def test_ru_weight_for_known_and_unknown_methods():
    # R19-RU: weights (and the fallback default) now come from
    # config/chainstack_ru_weights.toml -- the operator's own "1 RU per WS
    # push / 1 RU per standard RPC request" accounting convention -- not the
    # old in-code placeholder (eth_call=20 etc). See that file's docstring.
    assert ru_weight_for("ws_log_push") == CHAINSTACK_RU_WEIGHTS["ws_log_push"]
    assert ru_weight_for("eth_call") == CHAINSTACK_RU_WEIGHTS["eth_call"]
    assert ru_weight_for("some_unknown_method") == DEFAULT_RU_WEIGHT


def test_record_accumulates_window_and_cumulative_counts():
    meter = RuMeter(out_path=None)
    meter.record("eth_call")
    meter.record("eth_call")
    meter.record("eth_getLogs", n=3)
    assert meter.window_counts["eth_call"] == 2
    assert meter.window_counts["eth_getLogs"] == 3
    assert meter.cumulative_counts == meter.window_counts  # nothing flushed yet


def test_record_returns_ru_cost_of_just_that_call():
    meter = RuMeter(out_path=None)
    cost = meter.record("eth_call", n=2)
    assert cost == 2 * CHAINSTACK_RU_WEIGHTS["eth_call"]


def test_flush_resets_window_but_keeps_cumulative_and_writes_jsonl(tmp_path: Path):
    out_path = tmp_path / "ru_meter.jsonl"
    meter = RuMeter(out_path=out_path, flush_interval_seconds=60.0)
    meter.record("eth_call")
    meter.record("ws_log_push", n=5)
    record = meter.flush()

    assert record["window_counts"] == {"eth_call": 1, "ws_log_push": 5}
    assert record["cumulative_counts"] == {"eth_call": 1, "ws_log_push": 5}
    assert record["window_ru_estimate"] == CHAINSTACK_RU_WEIGHTS["eth_call"] + 5 * CHAINSTACK_RU_WEIGHTS["ws_log_push"]
    assert meter.window_counts == {}  # window resets
    assert meter.cumulative_counts == {"eth_call": 1, "ws_log_push": 5}  # cumulative persists

    lines = out_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    on_disk = json.loads(lines[0])
    assert on_disk["schema_version"] == "r18-ru-meter/1.0"
    assert on_disk["cumulative_ru_estimate"] == record["cumulative_ru_estimate"]

    # A second window accumulates independently but cumulative keeps growing.
    meter.record("eth_call", n=4)
    record2 = meter.flush()
    assert record2["window_counts"] == {"eth_call": 4}
    assert record2["cumulative_counts"] == {"eth_call": 5, "ws_log_push": 5}
    meter.close()  # window is already empty (just flushed) -- close() writes no extra line
    assert len(out_path.read_text(encoding="utf-8").splitlines()) == 2


def test_maybe_flush_respects_interval():
    meter = RuMeter(out_path=None, flush_interval_seconds=60.0)
    meter.record("eth_call")
    assert meter.maybe_flush(now_monotonic=meter._last_flush_monotonic + 1.0) is False
    assert meter.window_counts["eth_call"] == 1  # not reset
    assert meter.maybe_flush(now_monotonic=meter._last_flush_monotonic + 61.0) is True
    assert meter.window_counts == {}  # reset after the due flush


def test_ru_budget_starts_full_and_never_spuriously_exhausted():
    budget = RuBudget(budget_per_hour=80_000)
    assert not budget.exhausted()
    budget.consume(1000)
    assert not budget.exhausted()


def test_ru_budget_exhausts_when_spend_exceeds_budget():
    budget = RuBudget(budget_per_hour=100)
    budget.consume(150)
    assert budget.exhausted()


def test_ru_budget_refills_over_time():
    budget = RuBudget(budget_per_hour=3600)  # 1 token/second
    t0 = budget._last_refill_monotonic
    budget.consume(3700, now_monotonic=t0)  # drain past zero at a FIXED instant (no real-clock drift)
    assert budget.exhausted()
    budget._refill(now_monotonic=t0 + 10.0)  # simulate 10s elapsed
    assert budget.tokens == -100.0 + 10.0
    assert budget.exhausted()  # still negative -- refilled, but not enough yet
    budget._refill(now_monotonic=t0 + 200.0)  # simulate 200s elapsed -- fully recovered
    assert not budget.exhausted()
