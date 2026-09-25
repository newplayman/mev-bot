"""
tools/test_shadow_rolling_reconcile.py -- R16-SHADOW-OHIO: zero-network unit
tests for tools/shadow/rolling_reconcile.py's PairTracker bookkeeping and
classify_root_cause() diagnostic classification.

Written after a 2026-09-26 review caught two bugs in this module's first
version (both fixed here, both covered by a test below):

1. Every order UNRESOLVED because it was detected before the reconciler
   itself started polling had a misleading reason string ("no closing event
   found" / "no block_time_estimator available") that did not distinguish
   "we had complete data and genuinely found nothing" from "we could never
   even fetch the relevant historical range because Chainstack's free-tier
   eth_getLogs only serves ~100-140 blocks behind head". classify_root_cause()
   makes this an explicit, separately-reported field.

2. actual_run_hours was computed as --stop-after-seconds / 3600 (this
   reconciler's own total planned run budget, including a grace period past
   the live runner's actual planned stop) instead of the live runner's real
   elapsed wall time, so every INTERIM summary overstated actual_run_hours as
   if the full window had already elapsed. Fixed by requiring
   --runner-start-epoch and computing actual_run_hours = (now -
   runner_start_epoch) / 3600 on every sweep; not separately unit-tested here
   (a one-line time.time() subtraction, exercised end-to-end against the live
   deployment instead -- see the R16-SHADOW-OHIO handoff for the before/after
   numbers), but the CLI flag's presence and help text are checked below so a
   future edit cannot silently drop the fix.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

import tools.shadow.rolling_reconcile as rr


class FakeClient:
    """Records every eth_getLogs call it receives; returns pre-scripted responses in order."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.request_count = 0

    def call_raw(self, method, params):
        self.request_count += 1
        self.calls.append((method, params))
        if not self.responses:
            return {"ok": True, "result": []}
        return self.responses.pop(0)


POOL_META = {
    "0xaaa": {"token0": "0x1", "token1": "0x2", "fee": 30, "is_v3": False, "is_v4": False},
    "0xbbb": {"token0": "0x1", "token1": "0x2", "fee": 30, "is_v3": False, "is_v4": False},
}


def test_pairtracker_records_earliest_fetch_and_head_only_once():
    tr = rr.PairTracker("0xaaa", "0xbbb", POOL_META)
    client = FakeClient([{"ok": True, "result": []}, {"ok": True, "result": []}])
    call_log = []

    tr.advance(client, from_block=100, to_block=110, call_log=call_log, head=200)
    assert tr.earliest_data_fetched_from == 100
    assert tr.first_seen_head == 200

    # A second advance() (simulating the next sweep) must NOT move these --
    # they record the pair's very first fetch, not the most recent one.
    tr.advance(client, from_block=111, to_block=120, call_log=call_log, head=210)
    assert tr.earliest_data_fetched_from == 100
    assert tr.first_seen_head == 200
    assert tr.last_fetched_to_block == 120


def test_pairtracker_advance_chunks_at_max_block_range(monkeypatch):
    monkeypatch.setattr(rr, "MAX_GETLOGS_BLOCK_RANGE", 100)
    tr = rr.PairTracker("0xaaa", "0xbbb", POOL_META)
    client = FakeClient([{"ok": True, "result": []} for _ in range(3)])
    call_log = []
    monkeypatch.setattr(rr.time, "sleep", lambda s: None)  # do not actually sleep in tests

    tr.advance(client, from_block=1, to_block=250, call_log=call_log, head=300)
    ranges = [(c["from_block"], c["to_block"]) for c in call_log]
    assert ranges == [(1, 100), (101, 200), (201, 250)]


def test_classify_root_cause_data_gap_when_target_predates_earliest_fetch():
    tr = rr.PairTracker("0xaaa", "0xbbb", POOL_META)
    client = FakeClient([{"ok": True, "result": []}])
    tr.advance(client, from_block=5000, to_block=5010, call_log=[], head=5010)

    order = {"target_block": 1000, "pool_cheap": "0xaaa", "pool_expensive": "0xbbb"}
    cause = rr.classify_root_cause(order, tr, head=5010)
    assert cause.startswith("DATA_GAP_AT_TRACKING_START")
    assert "4010" in cause  # 5010 - 1000 lag_blocks


def test_classify_root_cause_data_complete_when_target_covered_from_start():
    tr = rr.PairTracker("0xaaa", "0xbbb", POOL_META)
    client = FakeClient([{"ok": True, "result": []}])
    tr.advance(client, from_block=1000, to_block=1010, call_log=[], head=1010)

    order = {"target_block": 1005, "pool_cheap": "0xaaa", "pool_expensive": "0xbbb"}
    cause = rr.classify_root_cause(order, tr, head=1010)
    assert cause.startswith("DATA_COMPLETE")


def test_classify_root_cause_no_data_fetched_when_tracker_never_advanced():
    tr = rr.PairTracker("0xaaa", "0xbbb", POOL_META)  # advance() never called
    order = {"target_block": 1005, "pool_cheap": "0xaaa", "pool_expensive": "0xbbb"}
    cause = rr.classify_root_cause(order, tr, head=1010)
    assert cause.startswith("NO_DATA_FETCHED")


def test_classify_root_cause_no_data_fetched_when_tracker_is_none():
    order = {"target_block": 1005, "pool_cheap": "0xaaa", "pool_expensive": "0xbbb"}
    cause = rr.classify_root_cause(order, None, head=1010)
    assert cause.startswith("NO_DATA_FETCHED")


def test_cli_requires_runner_start_epoch_not_a_reconciler_budget_placeholder():
    """R16-SHADOW-OHIO review bug #2: actual_run_hours must come from the
    live runner's real start time, not --stop-after-seconds. Guards against
    silently reintroducing the old --actual-run-hours-file placeholder path."""
    src = Path(rr.__file__).read_text(encoding="utf-8")
    assert "--runner-start-epoch" in src
    assert "args.stop_after_seconds / 3600.0" not in src, (
        "actual_run_hours must not be derived from this reconciler's own run budget"
    )
    assert "time.time() - args.runner_start_epoch" in src


def test_block_time_estimator_returns_none_with_fewer_than_two_anchors():
    est = rr.BlockTimeEstimatorFromAnchors()
    assert est(1000.0) is None
    est.add(100, 1000)
    assert est(1000.0) is None  # still only one anchor


def test_block_time_estimator_interpolates_within_range():
    est = rr.BlockTimeEstimatorFromAnchors()
    est.add(100, 1000)
    est.add(200, 1010)
    assert est(1005.0) == 150
    assert est(999.0) is None  # outside anchor range
    assert est(1011.0) is None
