#!/usr/bin/env python3
"""
tools/test_shadow_sensitivity.py -- unit tests for tools/shadow/sensitivity.py's
pure helpers and file-discovery logic (the full pipeline-to-report path is
covered by tools/test_shadow_c5_e2e.py). No real network access; every
fixture is a small hand-built dict/file.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.shadow.sensitivity import (
    compute_sensitivity, discover_run_files, lag_bucket, load_block_time_table, pool_type_bucket, rejudge_verdict,
)


def test_lag_bucket_boundaries():
    assert lag_bucket(None) == "UNKNOWN"
    assert lag_bucket(0) == "0"
    assert lag_bucket(1) == "1-2"
    assert lag_bucket(2) == "1-2"
    assert lag_bucket(3) == ">2"
    assert lag_bucket(700) == ">2"


def test_pool_type_bucket_is_sorted_venue_pair():
    order = {"venue_cheap": "v3", "venue_expensive": "v2"}
    assert pool_type_bucket(order) == "v2-v3"
    order2 = {"venue_cheap": "v2", "venue_expensive": "v2"}
    assert pool_type_bucket(order2) == "v2-v2"
    order3 = {}
    assert pool_type_bucket(order3) == "unknown-unknown"


def test_discover_run_files_finds_orders_closing_and_arrivals(tmp_path: Path):
    (tmp_path / "shadow_orders.jsonl").write_text('{"a":1}\n', encoding="utf-8")
    (tmp_path / "shadow_orders.jsonl.1700000000.jsonl").write_text('{"a":2}\n', encoding="utf-8")
    (tmp_path / "shadow_orders.live_reconcile.jsonl").write_text('{"v":"WIN"}\n', encoding="utf-8")
    (tmp_path / "block_arrivals.jsonl").write_text('{"block_number":1}\n', encoding="utf-8")
    (tmp_path / "dropped_signals.jsonl").write_text('{"status":"DROPPED_STALE"}\n', encoding="utf-8")
    (tmp_path / "feed_offset_check.jsonl").write_text('{"matched":true}\n', encoding="utf-8")
    (tmp_path / "ru_meter.jsonl").write_text('{"ts_utc":1}\n', encoding="utf-8")

    files = discover_run_files(tmp_path)
    assert len(files["order_bases"]) == 1
    assert files["order_bases"][0].name == "shadow_orders.jsonl"
    assert files["closing_file"].name == "shadow_orders.live_reconcile.jsonl"
    assert files["block_arrivals_file"].name == "block_arrivals.jsonl"


def test_load_block_time_table_replays_jsonl_in_order(tmp_path: Path):
    p = tmp_path / "block_arrivals.jsonl"
    p.write_text(
        "\n".join([
            json.dumps({"block_number": 100, "source": "logs", "arrival_utc": 1000.0}),
            json.dumps({"block_number": 101, "source": "block_clock", "arrival_utc": 1000.05}),
        ]) + "\n",
        encoding="utf-8",
    )
    table = load_block_time_table(p)
    assert table.estimate_submit_block(1000.02) == 101
    assert table.source_arrival(100, "logs") == 1000.0
    assert table.source_arrival(101, "block_clock") == 1000.05


def test_load_block_time_table_none_path_is_empty():
    table = load_block_time_table(None)
    assert table.estimate_submit_block(0.0) is None


def test_rejudge_verdict_win_lose_tie():
    table = load_block_time_table(None)
    table.record(100, 1000.0, source="block_clock")
    order = {"quote_completed_at_utc": 999.99}
    assert rejudge_verdict(order, {"closing_block_number": 101}, table, submit_latency_ms=10.0) == "WIN"
    assert rejudge_verdict(order, {"closing_block_number": 99}, table, submit_latency_ms=10.0) == "LOSE"
    assert rejudge_verdict(order, {"closing_block_number": 100}, table, submit_latency_ms=10.0) == "TIE"


def test_rejudge_verdict_still_open_and_unmatched_and_indeterminate():
    table = load_block_time_table(None)
    order = {"quote_completed_at_utc": 1000.0}
    assert rejudge_verdict(order, None, table, submit_latency_ms=10.0) == "UNMATCHED"
    assert rejudge_verdict(order, {"closing_block_number": None}, table, submit_latency_ms=10.0) == "STILL_OPEN"
    # closing_block IS known, but the block-time table has no arrival that
    # far into the future -- must not guess.
    assert rejudge_verdict(order, {"closing_block_number": 105}, table, submit_latency_ms=10.0) == "INDETERMINATE"


def test_rejudge_verdict_missing_quote_completed_at_is_indeterminate():
    table = load_block_time_table(None)
    order = {}
    assert rejudge_verdict(order, {"closing_block_number": 105}, table, submit_latency_ms=10.0) == "INDETERMINATE"


def test_compute_sensitivity_excludes_warmup_orders_from_level0_headline():
    # Coordinator review 2026-09-28: a warmup order (market refs unknown at
    # detection, R19-RU) must be split OUT of the level-0 headline the same
    # way daily_report.py's is_valid_sample population already does --
    # dispatch §4's valid-sample population is (non-degraded, non-warmup)
    # only, and gate_check.py's gate 3 reads this module's "per_event"
    # headline directly (tools/shadow/gate_check.py:evaluate_gate3). Before
    # this fix, a warmup order's WIN/LOSE/TIE verdict was silently pooled
    # into "per_event"/"per_order" alongside genuine level-0 orders.
    table = load_block_time_table(None)
    table.record(100, 100.5, source="block_clock")
    table.record(200, 200.5, source="block_clock")

    level0_order = {
        "target_block": 100, "pool_cheap": "0xc0", "pool_expensive": "0xe0",
        "quote_completed_at_utc": 100.0, "lag_blocks_at_quote": 0,
        "tax_status": "KNOWN", "fee_status": "VERIFIED", "warmup": False, "ru_degrade_level_at_detection": 0,
    }
    level0_closing = {"target_block": 100, "pool_cheap": "0xc0", "pool_expensive": "0xe0", "closing_block_number": 101}
    warmup_order = {
        "target_block": 200, "pool_cheap": "0xc1", "pool_expensive": "0xe1",
        "quote_completed_at_utc": 200.0, "lag_blocks_at_quote": 0,
        "tax_status": "KNOWN", "fee_status": "VERIFIED", "warmup": True, "ru_degrade_level_at_detection": 0,
    }
    warmup_closing = {"target_block": 200, "pool_cheap": "0xc1", "pool_expensive": "0xe1", "closing_block_number": 201}

    run_data = {"joined": [(level0_order, level0_closing), (warmup_order, warmup_closing)], "block_time_table": table}
    results = compute_sensitivity(run_data, (30.0,))
    r = results["30.0"]

    assert r["per_order"] == {"WIN": 1, "LOSE": 0, "TIE": 0, "STILL_OPEN": 0, "INDETERMINATE": 0, "UNMATCHED": 0}
    assert r["per_event"].get("WIN", 0) == 1
    # The warmup order's own WIN must show up in its OWN bucket, not the
    # level-0 headline, and must not be silently dropped either.
    assert r["per_order_warmup"] == {"WIN": 1, "LOSE": 0, "TIE": 0, "STILL_OPEN": 0, "INDETERMINATE": 0, "UNMATCHED": 0}
    assert r["per_event_warmup"].get("WIN", 0) == 1
    # The fully-pooled "_all" view is unchanged -- still includes both.
    assert r["per_order_all"] == {"WIN": 2, "LOSE": 0, "TIE": 0, "STILL_OPEN": 0, "INDETERMINATE": 0, "UNMATCHED": 0}
