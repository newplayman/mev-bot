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

from tools.shadow.pipeline import BlockLocalTimeTable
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
    (tmp_path / "shadow_orders.jsonl").write_text('{"schema_version":"r16-shadow0/1.0","a":1}\n', encoding="utf-8")
    (tmp_path / "shadow_orders.jsonl.1700000000.jsonl").write_text('{"schema_version":"r16-shadow0/1.0","a":2}\n', encoding="utf-8")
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
    assert files["skipped_non_order_files"] == []


def test_discover_run_files_regression_r20_excludes_non_orders(tmp_path: Path):
    """R20-DISCOVER: regression test ensuring stats_snapshots.jsonl and
    arbplan_verify.jsonl are excluded from order_bases and captured in
    skipped_non_order_files; rotated siblings are read as part of base;
    and custom --out names with orders are still recognized."""
    from tools.shadow.shadow_order import read_shadow_orders

    # 1) Main scenario: shadow_orders.jsonl (2 orders) + 1 rotated sibling (1 order)
    #    + stats_snapshots.jsonl + arbplan_verify.jsonl + ru_meter.jsonl
    order_line1 = json.dumps({"schema_version": "r16-shadow0/1.0", "target_block": 100, "quote_completed_at_utc": 1000.0})
    order_line2 = json.dumps({"schema_version": "r16-shadow0/1.0", "target_block": 101, "quote_completed_at_utc": 1001.0})
    order_line3 = json.dumps({"schema_version": "r16-shadow0/1.0", "target_block": 102, "quote_completed_at_utc": 1002.0})

    (tmp_path / "shadow_orders.jsonl").write_text(f"{order_line1}\n{order_line2}\n", encoding="utf-8")
    (tmp_path / "shadow_orders.jsonl.1790000000.jsonl").write_text(f"{order_line3}\n", encoding="utf-8")
    (tmp_path / "stats_snapshots.jsonl").write_text(
        json.dumps({"schema_version": "r18-run-summary/1.0", "elapsed_s": 300.0, "stats": {}}) + "\n",
        encoding="utf-8",
    )
    (tmp_path / "arbplan_verify.jsonl").write_text(
        json.dumps({"decode_ok": True, "rpc_class": "OK_PROFIT", "decoded_selector": "0x12345678"}) + "\n",
        encoding="utf-8",
    )
    (tmp_path / "ru_meter.jsonl").write_text(
        json.dumps({"ts_utc": 1000.0, "cumulative_ru": 5000}) + "\n",
        encoding="utf-8",
    )

    discovered = discover_run_files(tmp_path)

    # Only shadow_orders.jsonl should be in order_bases
    assert [p.name for p in discovered["order_bases"]] == ["shadow_orders.jsonl"]

    # Read shadow orders using the discovered base -> total 3 orders across base and sibling
    total_orders = []
    for b in discovered["order_bases"]:
        total_orders.extend(read_shadow_orders(b))
    assert len(total_orders) == 3

    # skipped_non_order_files contains the 2 non-order files (ru_meter.jsonl is infrastructure, excluded from this list)
    assert discovered["skipped_non_order_files"] == ["arbplan_verify.jsonl", "stats_snapshots.jsonl"]

    # 2) Custom --out name (e.g. my_run.jsonl) with orders is still recognized
    custom_dir = tmp_path / "custom"
    custom_dir.mkdir()
    (custom_dir / "my_run.jsonl").write_text(f"{order_line1}\n", encoding="utf-8")
    (custom_dir / "unrelated_dump.jsonl").write_text('{"event": "something_else"}\n', encoding="utf-8")
    (custom_dir / "empty.jsonl").write_text("", encoding="utf-8")

    custom_discovered = discover_run_files(custom_dir)
    assert [p.name for p in custom_discovered["order_bases"]] == ["my_run.jsonl"]
    assert custom_discovered["skipped_non_order_files"] == ["empty.jsonl", "unrelated_dump.jsonl"]


def test_discover_run_files_edge_cases(tmp_path: Path):
    """R20-DISCOVER: tests base being empty while sibling contains valid orders,
    rejection of non-schema files with order_id into skipped list, and snapshot/verify field exclusion."""
    # Subtest 1: base file is empty, rotated sibling has valid orders
    d1 = tmp_path / "d1"
    d1.mkdir()
    (d1 / "shadow_orders.jsonl").write_text("", encoding="utf-8")
    (d1 / "shadow_orders.jsonl.1790000000.jsonl").write_text(
        json.dumps({"schema_version": "r16-shadow0/1.0", "target_block": 100}) + "\n",
        encoding="utf-8",
    )
    disc1 = discover_run_files(d1)
    assert [p.name for p in disc1["order_bases"]] == ["shadow_orders.jsonl"]
    assert disc1["skipped_non_order_files"] == []

    # Subtest 2: file with order_id but without schema_version is rejected and skipped
    d2 = tmp_path / "d2"
    d2.mkdir()
    (d2 / "legacy_orders.jsonl").write_text(
        json.dumps({"order_id": "ord_12345", "target_block": 200}) + "\n",
        encoding="utf-8",
    )
    disc2 = discover_run_files(d2)
    assert disc2["order_bases"] == []
    assert disc2["skipped_non_order_files"] == ["legacy_orders.jsonl"]

    # Subtest 3: non-order file with fake order_id but has stats snapshot or arbplan verify field
    d3 = tmp_path / "d3"
    d3.mkdir()
    (d3 / "fake_snapshot.jsonl").write_text(
        json.dumps({"order_id": "fake", "stats": {}, "elapsed_s": 100}) + "\n",
        encoding="utf-8",
    )
    (d3 / "fake_verify.jsonl").write_text(
        json.dumps({"order_id": "fake", "rpc_class": "RPC_ERROR"}) + "\n",
        encoding="utf-8",
    )
    disc3 = discover_run_files(d3)
    assert disc3["order_bases"] == []
    assert sorted(disc3["skipped_non_order_files"]) == ["fake_snapshot.jsonl", "fake_verify.jsonl"]


def test_discover_run_files_governor_audit_regression(tmp_path: Path):
    """R20-DISCOVER: regression test ensuring governor_audit.jsonl (with order_id, allowed,
    checks, target_block) is excluded from order_bases and captured in skipped_non_order_files;
    order_bases contains only shadow_orders.jsonl; and custom files with order_id but without
    schema_version entering skipped_non_order_files."""
    run_dir = tmp_path / "sess_with_governor"
    run_dir.mkdir()

    (run_dir / "shadow_orders.jsonl").write_text(
        json.dumps({"schema_version": "r16-shadow0/1.0", "target_block": 100, "quote_completed_at_utc": 1000.0}) + "\n",
        encoding="utf-8",
    )
    (run_dir / "governor_audit.jsonl").write_text(
        json.dumps({"order_id": "x", "allowed": True, "checks": {}, "target_block": 1}) + "\n",
        encoding="utf-8",
    )
    (run_dir / "custom_audit.jsonl").write_text(
        json.dumps({"order_id": "custom_audit_1", "target_block": 100}) + "\n",
        encoding="utf-8",
    )

    discovered = discover_run_files(run_dir)

    # 1. order_bases contains ONLY shadow_orders.jsonl
    assert [p.name for p in discovered["order_bases"]] == ["shadow_orders.jsonl"]
    # 2. governor_audit.jsonl is NOT in order_bases
    assert "governor_audit.jsonl" not in [p.name for p in discovered["order_bases"]]
    # 3. governor_audit.jsonl is captured in skipped_non_order_files (via excluded_suffixes)
    assert "governor_audit.jsonl" in discovered["skipped_non_order_files"]
    # 4. custom file with order_id but no schema_version is captured in skipped_non_order_files
    assert "custom_audit.jsonl" not in [p.name for p in discovered["order_bases"]]
    assert "custom_audit.jsonl" in discovered["skipped_non_order_files"]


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


# ---------- R20-FIX: 2026-09-28 S1 live-vs-rejudge verdict divergence ----------
#
# Root cause: BlockLocalTimeTable.record() (tools/shadow/pipeline.py) prunes
# down to its `prune_keep_recent` most-recent (by block number) entries once
# the table exceeds 2x that count -- correct for pipeline.SignalPipeline's
# own long-running, memory-bounded LIVE process, but load_block_time_table()
# used to build a table with the class's fixed default (prune_keep_recent=
# 20000) and replay an ENTIRE run's block_arrivals.jsonl into it in one
# shot. Any run whose block_arrivals.jsonl covers more than ~40000 distinct
# blocks (the 2026-09-28 S1 session covered ~48994, a ~2h run at RH chain's
# ~10 blocks/s) blows through that fixed threshold mid-replay and silently
# discards every block before the last ~20000 -- so estimate_submit_block()
# for an order from earlier in the run returns the smallest SURVIVING (and
# wildly later) block number instead of None or the true nearby block,
# fabricating a false LOSE/TIE for what pipeline.py's own live,
# incrementally-built table (never pruned that early, since it had not yet
# seen 40000 blocks at judgment time) correctly judged WIN. Confirmed via
# byte-for-byte replay of the real S1 run: 250/453 closing verdicts flipped
# offline, 100% in the live-was-better direction, and 0/453 flipped once
# load_block_time_table sizes the table to the run's own distinct block
# count instead of the class's live-process default.
#
# The fixture below uses ONE real disagreeing order from that run verbatim
# (order/closing values below are copied from
# 20260928_S1/shadow_orders.jsonl + shadow_orders.live_reconcile.jsonl):
#   target_block=74831381, quote_completed_at_utc=1790601934.1604426,
#   submit_latency_ms=12.0 -> planned_submit_at_utc=1790601934.1724427,
#   live estimated_submit_block=74831387, closing_block_number=74831444,
#   live verdict="WIN" (74831444 > 74831387).

_S1_REAL_ORDER = {"quote_completed_at_utc": 1790601934.1604426}
_S1_REAL_CLOSING = {
    "closing_block_number": 74831444,
    "quote_completed_at_utc": 1790601934.1604426,
    "planned_submit_at_utc": 1790601934.1724427,
    "estimated_submit_block": 74831387,  # what LIVE judged, from the same table, un-pruned at that time
    "verdict": "WIN",  # LIVE's own recorded verdict -- the ground truth this test defends
}
_S1_SUBMIT_LATENCY_MS = 12.0
_S1_FIRST_QUALIFYING_BLOCK = 74831387  # first block whose arrival_utc >= planned_submit_at_utc, matching LIVE


def _s1_synthetic_block_arrivals_path(tmp_path: Path, n_blocks: int) -> Path:
    """Builds a synthetic block_arrivals.jsonl anchored on the real S1
    order/closing pair above: block 74831386 arrives just BEFORE
    planned_submit_at_utc, block 74831387 (LIVE's own estimated_submit_block)
    arrives just after -- then `n_blocks` total distinct blocks are laid
    down at a realistic ~100ms cadence (matching the real run's block_clock
    spacing) so a caller can push the file past the 40000-block prune
    trigger while keeping the anchor blocks' arrival times exactly
    consistent with the real recorded planned_submit_at_utc."""
    planned_submit_at = _S1_REAL_CLOSING["planned_submit_at_utc"]
    start_block = _S1_FIRST_QUALIFYING_BLOCK - 1  # 74831386, arrives just before threshold
    lines = []
    for i in range(n_blocks):
        block_number = start_block + i
        arrival_utc = (planned_submit_at - 0.001) + i * 0.1
        lines.append(json.dumps({"block_number": block_number, "source": "block_clock", "arrival_utc": arrival_utc}))
    p = tmp_path / "block_arrivals.jsonl"
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


def test_load_block_time_table_survives_a_run_longer_than_the_live_prune_budget(tmp_path: Path):
    """The fix: replaying a run with MORE than ~40000 distinct blocks (S1
    had ~48994) must not lose the early blocks a real early-run order needs
    to be rejudged correctly -- load_block_time_table must size its table to
    the run's own history, not pipeline.py's fixed live-process budget."""
    n_blocks = 45000  # > 40000 -- would have triggered BlockLocalTimeTable's default prune mid-replay
    path = _s1_synthetic_block_arrivals_path(tmp_path, n_blocks)

    table = load_block_time_table(path)

    assert len(table) == n_blocks  # nothing pruned
    est_block = table.estimate_submit_block(_S1_REAL_CLOSING["planned_submit_at_utc"])
    assert est_block == _S1_FIRST_QUALIFYING_BLOCK == _S1_REAL_CLOSING["estimated_submit_block"]

    verdict = rejudge_verdict(_S1_REAL_ORDER, _S1_REAL_CLOSING, table, _S1_SUBMIT_LATENCY_MS)
    assert verdict == _S1_REAL_CLOSING["verdict"] == "WIN"  # matches LIVE, not the pre-fix false LOSE


def test_pre_fix_fixed_prune_budget_reproduces_the_s1_false_lose(tmp_path: Path):
    """Documents the actual bug being fixed: replaying the SAME real S1
    fixture into a table built with BlockLocalTimeTable's bare default (what
    load_block_time_table used to do, unconditionally) discards block
    74831387 -- the block LIVE actually used -- well before the replay
    finishes, and estimate_submit_block silently returns the smallest
    SURVIVING block number instead (far later than the true one), flipping
    this real order's verdict from LIVE's true WIN to a false LOSE. This
    must keep failing (i.e. keep proving the bug existed) even after the
    load_block_time_table fix, since it exercises the raw class default
    directly rather than the now-fixed loader."""
    n_blocks = 45000
    path = _s1_synthetic_block_arrivals_path(tmp_path, n_blocks)

    table = BlockLocalTimeTable()  # the old load_block_time_table's unconditional default
    for line in path.read_text(encoding="utf-8").splitlines():
        rec = json.loads(line)
        table.record(rec["block_number"], rec["arrival_utc"], source=rec["source"])

    assert len(table) < n_blocks  # premature pruning actually occurred
    est_block = table.estimate_submit_block(_S1_REAL_CLOSING["planned_submit_at_utc"])
    assert est_block is not None
    assert est_block > _S1_REAL_CLOSING["estimated_submit_block"]  # the false, far-later estimate

    verdict = rejudge_verdict(_S1_REAL_ORDER, _S1_REAL_CLOSING, table, _S1_SUBMIT_LATENCY_MS)
    assert verdict == "LOSE"  # the false verdict the S1 offline rejudge actually produced
    assert verdict != _S1_REAL_CLOSING["verdict"]  # diverges from LIVE's true WIN -- this was the bug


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


def test_sensitivity_includes_gate2_strict_metrics(tmp_path: Path):
    """R20-G2STRICT: sensitivity report must include G2-STRICT key metrics and markdown."""
    from tools.shadow.sensitivity import run_sensitivity, render_markdown_for_report
    session_dir = tmp_path / "sens_g2_strict"
    session_dir.mkdir()
    order = {
        "schema_version": "r16-shadow0/1.0",
        "target_block": 100, "pool_cheap": "0xpool1", "pool_expensive": "0xpool2",
        "venue_cheap": "v2", "venue_expensive": "v2",
        "detected_at_utc": 10.0, "quote_completed_at_utc": 10.0,
        "lag_blocks_at_quote": 0, "tax_status": "KNOWN", "fee_status": "VERIFIED",
        "ru_degrade_level_at_detection": 0, "warmup": False,
        "est_net_profit_usd": 20.0, "gas_cost_usd": 2.0, "gas_source": "test",
    }
    closing = {"target_block": 100, "pool_cheap": "0xpool1", "pool_expensive": "0xpool2", "detected_at_utc": 10.0, "verdict": "WIN", "closing_block_number": 102}
    (session_dir / "shadow_orders.jsonl").write_text(json.dumps(order) + "\n", encoding="utf-8")
    (session_dir / "shadow_orders.live_reconcile.jsonl").write_text(json.dumps(closing) + "\n", encoding="utf-8")
    (session_dir / "block_arrivals.jsonl").write_text(
        json.dumps({"block_number": 100, "source": "block_clock", "arrival_utc": 10.0}) + "\n"
        + json.dumps({"block_number": 101, "source": "block_clock", "arrival_utc": 10.1}) + "\n"
        + json.dumps({"block_number": 102, "source": "block_clock", "arrival_utc": 10.2}) + "\n",
        encoding="utf-8",
    )
    (session_dir / "run_summary.json").write_text(json.dumps({"stats": {}, "quote_scheduler": "fifo"}), encoding="utf-8")

    report, run_data = run_sensitivity(session_dir, (30.0,))
    assert "gate2_strict" in report
    g2 = report["gate2_strict"]
    assert g2["standard"] == "G2-STRICT"
    assert "profit_to_cost_multiple" in g2
    assert "ex_top5_multiple" in g2
    assert "win_cluster_count" in g2
    assert "median_check" in g2
    assert "verdict" in g2
    assert g2["win_cluster_count"] == 1
    assert g2["profit_to_cost_multiple"] == 10.0

    md = render_markdown_for_report(session_dir, run_data, report)
    assert "Gate 2 严格门槛关键指标 (G2-STRICT @ 30ms" in md
    assert "全部簇利润/成本比" in md
    assert "去Top5后利润/成本比" in md
    assert "WIN 触发簇数量" in md
    assert "中位数检查" in md

