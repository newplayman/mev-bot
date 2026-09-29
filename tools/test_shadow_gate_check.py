#!/usr/bin/env python3
"""
tools/test_shadow_gate_check.py -- unit + integration tests for
tools/shadow/gate_check.py (docs/r18/DISPATCH_R18_CN.md §6 gates 1-3,
offline multi-session checker).

Two layers, matching the existing test-file conventions in this package
(tools/test_shadow_daily_report.py, tools/test_shadow_sensitivity.py):

  - Pure-function tests on compute_gate2_inputs/evaluate_gate1/2/3 using
    hand-built dicts (no file I/O) -- these are the fast, precise checks
    of the aggregation logic itself.
  - A handful of real-file-based integration tests (a whole session
    directory written to tmp_path, read back exactly as the CLI would)
    covering: a full GO scenario, an INCOMPLETE session, and a real
    12ms-vs-60ms verdict flip driven through the actual block-time-table
    re-judgment path (tools/shadow/sensitivity.rejudge_verdict), not faked.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.shadow.gate_check import (
    build_gate_report, build_session_report, compute_gate2_inputs, evaluate_gate1, evaluate_gate2, evaluate_gate3,
    render_markdown,
)
from tools.shadow.sensitivity import load_block_time_table


# ============================================================================
# Layer 1: pure-function tests on compute_gate2_inputs (hand-built run_data,
# no files -- same style as test_shadow_sensitivity.py's test_rejudge_verdict).
# ============================================================================

def _order(
    target_block=100, pool_cheap="0xc1", pool_expensive="0xe1", detected_at_utc=100.0, quote_completed_at_utc=100.0,
    est_net_profit_usd=10.0, gas_cost_usd=1.0, gas_source="evidence.json:test", degraded=False, warmup=False,
):
    # NOTE: quote_completed_at_utc must never be exactly 0.0 in a fixture --
    # sensitivity.rejudge_verdict computes `order.get("quote_completed_at_utc")
    # or closing.get(...)`, and 0.0 is falsy in Python, so a genuine t=0.0
    # quote time would silently fall through to the closing record's own
    # (here: absent) field and misjudge as INDETERMINATE. This is pre-
    # existing behavior in sensitivity.py (out of scope to change here) --
    # fixtures just avoid the zero timestamp.
    return {
        "schema_version": "r16-shadow0/1.0",
        "target_block": target_block, "pool_cheap": pool_cheap, "pool_expensive": pool_expensive,
        "detected_at_utc": detected_at_utc, "quote_completed_at_utc": quote_completed_at_utc,
        "est_net_profit_usd": est_net_profit_usd, "gas_cost_usd": gas_cost_usd, "gas_source": gas_source,
        "ru_degrade_level_at_detection": 1 if degraded else 0, "warmup": warmup,
    }


def _closing(closing_block_number=101):
    return {"closing_block_number": closing_block_number}


def _run_data_from(joined, block_records) -> Dict[str, Any]:
    table = load_block_time_table(None)
    for b, t in block_records:
        table.record(b, t, source="block_clock")
    return {"joined": joined, "block_time_table": table}


def test_compute_gate2_inputs_single_win_event_profit_and_gas():
    order = _order(target_block=100, quote_completed_at_utc=100.0, est_net_profit_usd=30.0, gas_cost_usd=1.0)
    run_data = _run_data_from([(order, _closing(101))], [(100, 100.5)])
    gi = compute_gate2_inputs(run_data, submit_latency_ms=30.0)
    assert gi["win_event_count"] == 1
    assert gi["win_profit_total_usd"] == 30.0
    assert gi["gas_cost_total_usd"] == 1.0
    assert gi["gas_data_available"] is True
    assert gi["degenerate_profit_events"] == []
    assert gi["degenerate_gas_events"] == []


def test_compute_gate2_inputs_lose_event_contributes_no_profit_but_gas_still_counted():
    order = _order(target_block=100, quote_completed_at_utc=100.0, est_net_profit_usd=30.0, gas_cost_usd=2.0)
    run_data = _run_data_from([(order, _closing(99))], [(99, 100.4), (100, 100.5)])
    gi = compute_gate2_inputs(run_data, submit_latency_ms=30.0)
    assert gi["win_event_count"] == 0
    assert gi["win_profit_total_usd"] == 0.0
    assert gi["gas_cost_total_usd"] == 2.0  # gas is spent whether the event WINs or not


def test_compute_gate2_inputs_degraded_and_warmup_orders_excluded():
    win_order = _order(target_block=100, quote_completed_at_utc=100.0, est_net_profit_usd=30.0, gas_cost_usd=1.0)
    degraded_order = _order(target_block=200, quote_completed_at_utc=200.0, est_net_profit_usd=999.0, gas_cost_usd=999.0, degraded=True)
    warmup_order = _order(target_block=300, quote_completed_at_utc=300.0, est_net_profit_usd=999.0, gas_cost_usd=999.0, warmup=True)
    joined = [(win_order, _closing(101)), (degraded_order, _closing(201)), (warmup_order, _closing(301))]
    run_data = _run_data_from(joined, [(100, 100.5), (200, 200.5), (300, 300.5)])
    gi = compute_gate2_inputs(run_data, submit_latency_ms=30.0)
    assert gi["win_event_count"] == 1
    assert gi["win_profit_total_usd"] == 30.0
    assert gi["gas_cost_total_usd"] == 1.0
    assert gi["orders_in_scope"] == 1


def test_compute_gate2_inputs_missing_gas_source_flagged_unavailable():
    order = _order(target_block=100, quote_completed_at_utc=100.0, gas_cost_usd=0.0, gas_source="")
    run_data = _run_data_from([(order, _closing(101))], [(100, 100.5)])
    gi = compute_gate2_inputs(run_data, submit_latency_ms=30.0)
    assert gi["gas_data_available"] is False


def test_compute_gate2_inputs_one_provenanced_order_never_masks_the_rest():
    # Coordinator review 2026-09-28 (optimism-bias fix): gas_data_available
    # must reflect the population actually summed into gas_cost_total_usd,
    # not "does ANY order anywhere in the session have a gas_source". Four
    # independent WIN events, profit $10 each (total $40). Three of the four
    # have NO gas provenance (gas_source="", gas_cost_usd defaults to 0.0);
    # only one genuinely-measured order (gas $5) is present. The TRUE
    # profit/gas multiple, had all four events' gas actually been measured
    # at $5 each ($20 total), would be 40/20 = 2.0x -- a gate-2 FAIL. Before
    # the fix, the single provenanced order alone flipped gas_data_available
    # to True for the whole session, understating gas to $5 total and
    # reporting a spurious 40/5 = 8.0x PASS.
    orders_closings = []
    for i, (src, gas) in enumerate([
        ("reports/audit8/INCUMBENT_REALIZED.json:test", 5.0), ("", 0.0), ("", 0.0), ("", 0.0),
    ]):
        block = 100 + i * 10
        o = _order(target_block=block, quote_completed_at_utc=float(block), est_net_profit_usd=10.0, gas_cost_usd=gas, gas_source=src)
        orders_closings.append((o, _closing(block + 1)))
    run_data = _run_data_from(orders_closings, [(b, float(b) + 0.5) for b in (100, 110, 120, 130)])
    gi = compute_gate2_inputs(run_data, submit_latency_ms=30.0)
    assert gi["win_event_count"] == 4
    assert gi["win_profit_total_usd"] == 40.0
    assert gi["gas_cost_total_usd"] == 5.0  # only the one measured event's gas -- never silently backfilled
    assert gi["gas_data_available"] is False  # must NOT be masked True by the one provenanced order
    assert len(gi["missing_gas_provenance_events"]) == 3


def test_evaluate_gate2_unknown_when_only_some_events_lack_gas_provenance(tmp_path: Path):
    # End-to-end version of the above through evaluate_gate2/build_gate_report:
    # a session that is honestly a gate-2 FAIL (2.0x < 3x) must not surface
    # as a spurious PASS just because one of its four WIN events happens to
    # carry gas provenance.
    session_dir = tmp_path / "s1"
    orders = []
    closings = []
    block_arrivals = []
    for i, (src, gas) in enumerate([
        ("reports/audit8/INCUMBENT_REALIZED.json:test", 5.0), ("", 0.0), ("", 0.0), ("", 0.0),
    ]):
        o = _go_case_order(i)
        o["gas_cost_usd"] = gas
        o["gas_source"] = src
        orders.append(o)
        closings.append(_go_case_closing(i))
        block_arrivals.append({"block_number": 2000 + i, "source": "block_clock", "arrival_utc": i + 1.5})
    _write_session_dir(session_dir, orders, closings, block_arrivals)

    result = build_session_report(session_dir)
    g2 = evaluate_gate2([result])
    assert g2["verdict"] == "UNKNOWN", g2
    assert len(g2["missing_gas_provenance_events"]) == 3
    assert "gas-cost provenance" in g2["note"]


def test_compute_gate2_inputs_duplicate_orders_same_event_deduplicated_not_summed():
    # Two orders sharing (target_block, pool pair) are the SAME real-world
    # opportunity (pipeline.aggregate_closing_verdicts_by_event's own
    # rationale) -- profit/gas must be counted ONCE, not once per duplicate.
    o1 = _order(target_block=100, quote_completed_at_utc=100.0, est_net_profit_usd=30.0, gas_cost_usd=1.0)
    o2 = _order(target_block=100, quote_completed_at_utc=100.1, est_net_profit_usd=30.0, gas_cost_usd=1.0)
    run_data = _run_data_from([(o1, _closing(101)), (o2, _closing(101))], [(100, 100.5)])
    gi = compute_gate2_inputs(run_data, submit_latency_ms=30.0)
    assert gi["win_event_count"] == 1  # one event, not two
    assert gi["win_profit_total_usd"] == 30.0  # not 60.0
    assert gi["gas_cost_total_usd"] == 1.0  # not 2.0


def test_compute_gate2_inputs_disagreeing_duplicate_flagged_degenerate_and_uses_min():
    o1 = _order(target_block=100, quote_completed_at_utc=100.0, est_net_profit_usd=100.0, gas_cost_usd=1.0)
    o2 = _order(target_block=100, quote_completed_at_utc=100.1, est_net_profit_usd=10.0, gas_cost_usd=1.0)
    run_data = _run_data_from([(o1, _closing(101)), (o2, _closing(101))], [(100, 100.5)])
    gi = compute_gate2_inputs(run_data, submit_latency_ms=30.0)
    assert gi["win_profit_total_usd"] == 10.0  # conservative: never overstate
    assert len(gi["degenerate_profit_events"]) == 1


# ============================================================================
# Layer 2: pure-function tests on evaluate_gate1/2/3 (hand-built "sessions"
# lists, matching build_session_report's own output shape but skipping I/O).
# ============================================================================

def _complete_session(session_dir: str, valid_ratio_level0: float, valid_samples_level0: int, sensitivity: Optional[Dict] = None, gate2_inputs: Optional[Dict] = None) -> Dict[str, Any]:
    return {
        "session_dir": session_dir, "complete": True,
        "daily_report": {
            "orders": {"valid_ratio_level0": valid_ratio_level0, "valid_samples_level0": valid_samples_level0, "total_orders_level0": valid_samples_level0},
            "sensitivity": sensitivity or {},
            "ru": {"cumulative_ru_estimate": None},
        },
        "gate2_inputs": gate2_inputs or {
            "win_event_count": 0, "win_profit_total_usd": 0.0, "gas_cost_total_usd": 0.0,
            "orders_in_scope": 0, "gas_data_available": True, "degenerate_profit_events": [], "degenerate_gas_events": [],
        },
    }


def _incomplete_session(session_dir: str, reason: str) -> Dict[str, Any]:
    return {"session_dir": session_dir, "complete": False, "incomplete_reason": reason}


def test_evaluate_gate1_go_two_qualifying_sessions():
    sessions = [_complete_session("s1", 0.80, 32), _complete_session("s2", 0.75, 40)]
    g1 = evaluate_gate1(sessions)
    assert g1["verdict"] == "PASS"
    assert g1["qualifying_session_count"] == 2


def test_evaluate_gate1_fail_ratio_below_70_percent():
    sessions = [_complete_session("s1", 0.80, 32), _complete_session("s2", 0.50, 40)]
    g1 = evaluate_gate1(sessions)
    assert g1["verdict"] == "FAIL"
    assert g1["qualifying_session_count"] == 1


def test_evaluate_gate1_fail_valid_samples_below_30():
    sessions = [_complete_session("s1", 0.80, 32), _complete_session("s2", 0.90, 20)]
    g1 = evaluate_gate1(sessions)
    assert g1["verdict"] == "FAIL"
    assert g1["qualifying_session_count"] == 1


def test_evaluate_gate1_incomplete_sessions_never_count_and_are_reported():
    sessions = [_complete_session("s1", 0.80, 32), _incomplete_session("s2", "run_summary.json missing")]
    g1 = evaluate_gate1(sessions)
    assert g1["verdict"] == "FAIL"
    assert g1["qualifying_session_count"] == 1
    incomplete_rows = [r for r in g1["per_session"] if r["status"] == "INCOMPLETE"]
    assert len(incomplete_rows) == 1
    assert incomplete_rows[0]["reason"] == "run_summary.json missing"


def test_evaluate_gate1_uses_level0_ratio_not_a_pooled_one():
    # Regression guard: even if a caller mistakenly built a session dict
    # from a POOLED (level0+degraded) ratio that clears the bar, this test
    # pins that evaluate_gate1 reads valid_ratio_level0/valid_samples_level0
    # specifically -- the field names daily_report.py documents as the only
    # GO/NO-GO-relevant ones.
    sessions = [_complete_session("s1", 0.20, 5), _complete_session("s2", 0.20, 5)]
    g1 = evaluate_gate1(sessions)
    assert g1["verdict"] == "FAIL"
    assert g1["qualifying_session_count"] == 0


def test_evaluate_gate2_pass_when_profit_exceeds_3x_gas():
    sessions = [_complete_session("s1", 0.9, 40, gate2_inputs={
        "win_event_count": 5, "win_profit_total_usd": 100.0, "gas_cost_total_usd": 10.0,
        "orders_in_scope": 5, "gas_data_available": True, "degenerate_profit_events": [], "degenerate_gas_events": [],
    })]
    g2 = evaluate_gate2(sessions)
    assert g2["verdict"] == "PASS"
    assert g2["profit_to_gas_multiple"] == 10.0


def test_evaluate_gate2_fail_when_profit_below_3x_gas():
    sessions = [_complete_session("s1", 0.9, 40, gate2_inputs={
        "win_event_count": 5, "win_profit_total_usd": 20.0, "gas_cost_total_usd": 10.0,
        "orders_in_scope": 5, "gas_data_available": True, "degenerate_profit_events": [], "degenerate_gas_events": [],
    })]
    g2 = evaluate_gate2(sessions)
    assert g2["verdict"] == "FAIL"
    assert g2["profit_to_gas_multiple"] == 2.0


def test_evaluate_gate2_fail_when_no_win_events_even_if_ratio_would_pass():
    sessions = [_complete_session("s1", 0.9, 40, gate2_inputs={
        "win_event_count": 0, "win_profit_total_usd": 0.0, "gas_cost_total_usd": 1.0,
        "orders_in_scope": 5, "gas_data_available": True, "degenerate_profit_events": [], "degenerate_gas_events": [],
    })]
    g2 = evaluate_gate2(sessions)
    assert g2["verdict"] == "FAIL"


def test_evaluate_gate2_unknown_when_gas_data_missing_never_pass():
    sessions = [_complete_session("s1", 0.9, 40, gate2_inputs={
        "win_event_count": 5, "win_profit_total_usd": 100.0, "gas_cost_total_usd": 0.0,
        "orders_in_scope": 5, "gas_data_available": False, "degenerate_profit_events": [], "degenerate_gas_events": [],
    })]
    g2 = evaluate_gate2(sessions)
    assert g2["verdict"] == "UNKNOWN"


def test_evaluate_gate2_unknown_when_no_complete_sessions():
    g2 = evaluate_gate2([_incomplete_session("s1", "missing")])
    assert g2["verdict"] == "UNKNOWN"


def test_evaluate_gate2_unknown_when_gas_cost_zero_but_data_marked_available():
    # Degenerate denominator: gas cost totals to exactly zero even though
    # provenance exists -- must never silently divide/PASS.
    sessions = [_complete_session("s1", 0.9, 40, gate2_inputs={
        "win_event_count": 5, "win_profit_total_usd": 100.0, "gas_cost_total_usd": 0.0,
        "orders_in_scope": 5, "gas_data_available": True, "degenerate_profit_events": [], "degenerate_gas_events": [],
    })]
    g2 = evaluate_gate2(sessions)
    assert g2["verdict"] == "UNKNOWN"


def _sens_entry(win: int, ref_win=None) -> Dict[str, Any]:
    """R20-S3FIX: gate 3 decides on per_event_valid; per_event (all level0) is reference."""
    return {"per_event_valid": {"WIN": win}, "per_event": {"WIN": win if ref_win is None else ref_win}}


def test_evaluate_gate3_pass_when_direction_stable():
    sens = {"12.0": _sens_entry(3), "60.0": _sens_entry(2)}
    sessions = [_complete_session("s1", 0.9, 40, sensitivity=sens)]
    g3 = evaluate_gate3(sessions)
    assert g3["verdict"] == "PASS"
    assert g3["pooled_direction_stable"] is True


def test_evaluate_gate3_fail_when_direction_flips():
    sens = {"12.0": _sens_entry(3), "60.0": _sens_entry(0)}
    sessions = [_complete_session("s1", 0.9, 40, sensitivity=sens)]
    g3 = evaluate_gate3(sessions)
    assert g3["verdict"] == "FAIL"
    assert g3["pooled_direction_stable"] is False


def test_evaluate_gate3_pools_across_sessions_before_checking_direction():
    # Session A alone has 0 WIN at 12ms (would look "unstable" in isolation
    # if paired badly); pooled with session B it should read the POOLED
    # totals, not per-session-then-vote.
    sens_a = {"12.0": _sens_entry(0), "60.0": _sens_entry(0)}
    sens_b = {"12.0": _sens_entry(4), "60.0": _sens_entry(4)}
    sessions = [_complete_session("a", 0.9, 40, sensitivity=sens_a), _complete_session("b", 0.9, 40, sensitivity=sens_b)]
    g3 = evaluate_gate3(sessions)
    assert g3["pooled_win_event_count_low"] == 4
    assert g3["pooled_win_event_count_high"] == 4
    assert g3["verdict"] == "PASS"


def test_evaluate_gate3_unknown_when_no_complete_sessions():
    g3 = evaluate_gate3([_incomplete_session("s1", "missing")])
    assert g3["verdict"] == "UNKNOWN"


# ============================================================================
# Layer 3: real files on disk -- a whole session directory read back through
# build_session_report/build_gate_report exactly as the CLI does.
# ============================================================================

def _write_jsonl(path: Path, records: List[Dict[str, Any]]) -> None:
    path.write_text("\n".join(json.dumps(r) for r in records) + ("\n" if records else ""), encoding="utf-8")


def _write_session_dir(
    session_dir: Path, orders: List[Dict[str, Any]], closings: List[Dict[str, Any]],
    block_arrivals: List[Dict[str, Any]], write_run_summary: bool = True,
) -> None:
    session_dir.mkdir(parents=True, exist_ok=True)
    normalized_orders = []
    for o in orders:
        rec = dict(o)
        rec.setdefault("schema_version", "r16-shadow0/1.0")
        normalized_orders.append(rec)
    _write_jsonl(session_dir / "shadow_orders.jsonl", normalized_orders)
    _write_jsonl(session_dir / "shadow_orders.live_reconcile.jsonl", closings)
    _write_jsonl(session_dir / "block_arrivals.jsonl", block_arrivals)
    if write_run_summary:
        (session_dir / "run_summary.json").write_text(json.dumps({"stats": {}}), encoding="utf-8")


def _go_case_order(i: int) -> Dict[str, Any]:
    """One independent, always-WIN (12/30/60/100/250ms alike) valid sample:
    quoted at t=i seconds, its own block (2000+i) arrives 0.5s later (well
    past every default submit-latency assumption, so estimate_submit_block
    always resolves to block 2000+i regardless of latency), and the
    recorded closing_block_number is one block later -- a stable WIN."""
    return {
        "target_block": 2000 + i, "pool_cheap": f"0xc{i:03d}", "pool_expensive": f"0xe{i:03d}",
        "venue_cheap": "v2", "venue_expensive": "v2",
        "detected_at_utc": float(i) + 1.0, "quote_completed_at_utc": float(i) + 1.0,
        "lag_blocks_at_quote": 0, "tax_status": "KNOWN", "fee_status": "VERIFIED",
        "ru_degrade_level_at_detection": 0, "warmup": False,
        "est_net_profit_usd": 10.0, "gas_cost_usd": 1.0, "gas_source": "reports/audit8/INCUMBENT_REALIZED.json:test",
    }


def _go_case_closing(i: int) -> Dict[str, Any]:
    return {
        "target_block": 2000 + i, "pool_cheap": f"0xc{i:03d}", "pool_expensive": f"0xe{i:03d}",
        "detected_at_utc": float(i) + 1.0, "verdict": "WIN", "closing_block_number": 2000 + i + 1,
    }


def test_integration_go_case_two_full_sessions(tmp_path: Path):
    n = 32
    for label in ("s1", "s2"):
        session_dir = tmp_path / label
        orders = [_go_case_order(i) for i in range(n)]
        closings = [_go_case_closing(i) for i in range(n)]
        block_arrivals = [{"block_number": 2000 + i, "source": "block_clock", "arrival_utc": i + 1.5} for i in range(n)]
        _write_session_dir(session_dir, orders, closings, block_arrivals)

    report = build_gate_report([tmp_path / "s1", tmp_path / "s2"])
    assert report["gates"]["1"]["verdict"] == "PASS", report["gates"]["1"]
    assert report["gates"]["2"]["verdict"] == "PASS", report["gates"]["2"]
    assert report["gates"]["3"]["verdict"] == "PASS", report["gates"]["3"]
    assert report["gates"]["4"]["verdict"] == "MANUAL"
    assert report["gates"]["5"]["verdict"] == "MANUAL"
    assert report["decision"] == "GO"

    md = render_markdown(report)
    assert "GO" in md
    assert "COMPLETE" in md


def test_integration_incomplete_session_missing_run_summary(tmp_path: Path):
    session_dir = tmp_path / "s1"
    _write_session_dir(session_dir, [_go_case_order(0)], [_go_case_closing(0)], [{"block_number": 2000, "source": "block_clock", "arrival_utc": 1.5}], write_run_summary=False)
    result = build_session_report(session_dir)
    assert result["complete"] is False
    assert "run_summary.json" in result["incomplete_reason"]


def test_integration_missing_session_directory_is_incomplete(tmp_path: Path):
    result = build_session_report(tmp_path / "does-not-exist")
    assert result["complete"] is False
    assert "does not exist" in result["incomplete_reason"]


def test_integration_incomplete_session_excluded_from_go_decision(tmp_path: Path):
    n = 32
    session_dir = tmp_path / "s1"
    orders = [_go_case_order(i) for i in range(n)]
    closings = [_go_case_closing(i) for i in range(n)]
    block_arrivals = [{"block_number": 2000 + i, "source": "block_clock", "arrival_utc": i + 1.5} for i in range(n)]
    _write_session_dir(session_dir, orders, closings, block_arrivals)

    report = build_gate_report([session_dir, tmp_path / "missing-session"])
    # Only ONE complete, qualifying session -- gate 1 needs >= 2.
    assert report["gates"]["1"]["verdict"] == "FAIL"
    assert report["decision"] == "NO-GO"
    incomplete_rows = [s for s in report["sessions"] if not s["complete"]]
    assert len(incomplete_rows) == 1


def test_integration_degraded_orders_excluded_from_gate1_and_gate2(tmp_path: Path):
    # A degraded-RU-budget population that alone would clear both bars must
    # NOT be pooled into the level-0 numbers gate 1/2 read.
    session_dir = tmp_path / "s1"
    n_level0 = 10  # below the 30-sample bar on its own
    orders = [_go_case_order(i) for i in range(n_level0)]
    closings = [_go_case_closing(i) for i in range(n_level0)]
    for i in range(50):
        degraded = _go_case_order(1000 + i)
        degraded["target_block"] = 5000 + i
        degraded["ru_degrade_level_at_detection"] = 1
        orders.append(degraded)
        closings.append({
            "target_block": 5000 + i, "pool_cheap": degraded["pool_cheap"], "pool_expensive": degraded["pool_expensive"],
            "detected_at_utc": degraded["detected_at_utc"], "verdict": "WIN", "closing_block_number": 5000 + i + 1,
        })
    block_arrivals = [{"block_number": 2000 + i, "source": "block_clock", "arrival_utc": i + 1.5} for i in range(n_level0)]
    block_arrivals += [{"block_number": 5000 + i, "source": "block_clock", "arrival_utc": 1000 + i + 0.5} for i in range(50)]
    _write_session_dir(session_dir, orders, closings, block_arrivals)

    result = build_session_report(session_dir)
    assert result["complete"] is True
    o = result["daily_report"]["orders"]
    assert o["valid_samples_level0"] == n_level0  # NOT 60
    assert o["total_orders_degraded"] == 50
    g1 = evaluate_gate1([result])
    assert g1["qualifying_session_count"] == 0  # 10 < 30, even though pooled would be 60


def test_integration_missing_gas_data_makes_gate2_unknown_not_pass(tmp_path: Path):
    n = 32
    session_dir = tmp_path / "s1"
    orders = []
    for i in range(n):
        o = _go_case_order(i)
        o["gas_cost_usd"] = 0.0
        o["gas_source"] = ""
        orders.append(o)
    closings = [_go_case_closing(i) for i in range(n)]
    block_arrivals = [{"block_number": 2000 + i, "source": "block_clock", "arrival_utc": i + 1.5} for i in range(n)]
    _write_session_dir(session_dir, orders, closings, block_arrivals)

    result = build_session_report(session_dir)
    g2 = evaluate_gate2([result])
    assert g2["verdict"] == "UNKNOWN"
    assert "gas-cost provenance" in g2["note"]


def test_integration_12ms_vs_60ms_flip_makes_gate3_fail(tmp_path: Path):
    # One event, deliberately timed so the estimated submit block moves
    # across the real closing block between 12ms and 60ms of assumed
    # latency -- a genuine WIN->LOSE flip through the real re-judgment path
    # (tools/shadow/sensitivity.rejudge_verdict), not a faked verdict.
    session_dir = tmp_path / "s1"
    t0 = 100.0  # deliberately nonzero -- see the _order() note on why 0.0 quote times misjudge
    order = {
        "target_block": 10, "pool_cheap": "0xc0", "pool_expensive": "0xe0",
        "venue_cheap": "v2", "venue_expensive": "v2",
        "detected_at_utc": t0, "quote_completed_at_utc": t0,
        "lag_blocks_at_quote": 0, "tax_status": "KNOWN", "fee_status": "VERIFIED",
        "ru_degrade_level_at_detection": 0, "warmup": False,
        "est_net_profit_usd": 10.0, "gas_cost_usd": 1.0, "gas_source": "test",
    }
    closing = {
        "target_block": 10, "pool_cheap": "0xc0", "pool_expensive": "0xe0",
        "detected_at_utc": t0, "verdict": "WIN", "closing_block_number": 11,
    }
    # 12ms (t0+0.012): first block with arrival>=t0+0.012 is block 10 (t0+0.015) ->
    #   closing(11) > est(10) -> WIN.
    # 60ms (t0+0.060): block 10 (t0+0.015) and block 11 (t0+0.055) both < t0+0.060;
    #   first qualifying is block 12 (t0+0.065) -> closing(11) < est(12) -> LOSE.
    block_arrivals = [
        {"block_number": 10, "source": "block_clock", "arrival_utc": t0 + 0.015},
        {"block_number": 11, "source": "block_clock", "arrival_utc": t0 + 0.055},
        {"block_number": 12, "source": "block_clock", "arrival_utc": t0 + 0.065},
    ]
    _write_session_dir(session_dir, [order], [closing], block_arrivals)

    result = build_session_report(session_dir, submit_latencies_ms=(12.0, 60.0))
    assert result["complete"] is True
    sens = result["daily_report"]["sensitivity"]
    assert sens["12.0"]["per_event"].get("WIN", 0) == 1
    assert sens["60.0"]["per_event"].get("WIN", 0) == 0

    g3 = evaluate_gate3([result])
    assert g3["pooled_direction_stable"] is False
    assert g3["verdict"] == "FAIL"


def test_cli_end_to_end_smoke(tmp_path: Path):
    n = 32
    session_dirs = []
    for label in ("s1", "s2"):
        session_dir = tmp_path / label
        orders = [_go_case_order(i) for i in range(n)]
        closings = [_go_case_closing(i) for i in range(n)]
        block_arrivals = [{"block_number": 2000 + i, "source": "block_clock", "arrival_utc": i + 1.5} for i in range(n)]
        _write_session_dir(session_dir, orders, closings, block_arrivals)
        session_dirs.append(session_dir)

    out_json = tmp_path / "gate_check.json"
    out_md = tmp_path / "gate_check.md"
    cmd = [sys.executable, str(ROOT / "tools" / "shadow" / "gate_check.py")]
    for d in session_dirs:
        cmd += ["--session-dir", str(d)]
    cmd += ["--out-json", str(out_json), "--out-md", str(out_md)]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    assert "decision: GO" in proc.stdout
    data = json.loads(out_json.read_text(encoding="utf-8"))
    assert data["decision"] == "GO"
    assert out_md.exists()


def test_gate_check_unchanged_without_flag(tmp_path: Path):
    """Without --pool-registry, output dict and markdown are 100% unchanged."""
    n = 32
    for label in ("s1", "s2"):
        session_dir = tmp_path / label
        orders = [_go_case_order(i) for i in range(n)]
        closings = [_go_case_closing(i) for i in range(n)]
        block_arrivals = [{"block_number": 2000 + i, "source": "block_clock", "arrival_utc": i + 1.5} for i in range(n)]
        _write_session_dir(session_dir, orders, closings, block_arrivals)

    report = build_gate_report([tmp_path / "s1", tmp_path / "s2"])
    assert "pool_registry" not in report
    assert "qualifying_ex_hook_session_count" not in report["gates"]["1"]
    assert "all_orders" not in report["gates"]["2"]
    for s in report["sessions"]:
        assert "gate2_inputs_all" not in s
        assert "gate2_inputs_ex_hook" not in s
        assert "hook_risk_orders" not in s["daily_report"]["orders"]

    md = render_markdown(report)
    assert "有效(排除Hook)" not in md
    assert "[EX-HOOK-RISK]" not in md


def test_gate2_excludes_hook_orders_when_flag_given(tmp_path: Path):
    """When --pool-registry is given, Gate 2 PASS is evaluated on the population
    EXCLUDING HOOK_RISK and HOOK_UNKNOWN orders, while retaining all-orders numbers."""
    n = 32
    reg_path = tmp_path / "pool_registry.json"
    reg_path.write_text(json.dumps({
        "pools": {
            "0xhook_pool": {"venue": "uniswap_v4", "hooks": "0x" + "1" * 39 + "0"},
            "0xclean_v4": {"venue": "uniswap_v4", "hooks": "0x" + "0" * 40},
        }
    }), encoding="utf-8")

    for label in ("s1", "s2"):
        session_dir = tmp_path / label
        orders = []
        closings = []
        for i in range(n):
            o = _go_case_order(i)
            c = _go_case_closing(i)
            if i < 2:
                # Only 2 clean orders with very small profit (0.2 USD vs 1.0 USD gas -> 0.2x < 3x)
                o["pool_cheap"] = "0xclean_v4"
                o["venue_cheap"] = "uniswap_v4"
                o["est_net_profit_usd"] = 0.2
                o["gas_cost_usd"] = 1.0
            elif i < 30:
                # 28 hooked orders with massive pseudo-profit (100 USD vs 1.0 USD gas -> 100x)
                o["pool_cheap"] = "0xhook_pool"
                o["venue_cheap"] = "uniswap_v4"
                o["est_net_profit_usd"] = 100.0
                o["gas_cost_usd"] = 1.0
            else:
                # 2 unknown V4 pools (missing from registry) with massive pseudo-profit
                o["pool_cheap"] = "0xunregistered_v4"
                o["venue_cheap"] = "uniswap_v4"
                o["est_net_profit_usd"] = 100.0
                o["gas_cost_usd"] = 1.0
            c["pool_cheap"] = o["pool_cheap"]
            orders.append(o)
            closings.append(c)
        block_arrivals = [{"block_number": 2000 + i, "source": "block_clock", "arrival_utc": i + 1.5} for i in range(n)]

        _write_session_dir(session_dir, orders, closings, block_arrivals)

    # 1) Without --pool-registry: Gate 2 sees all 32 orders per session -> massive profit -> PASS
    rep_no_flag = build_gate_report([tmp_path / "s1", tmp_path / "s2"])
    assert rep_no_flag["gates"]["2"]["verdict"] == "PASS"
    assert rep_no_flag["decision"] == "GO"

    # 2) With --pool-registry: Gate 2 excludes 28 HOOK_RISK + 2 HOOK_UNKNOWN per session.
    # Remaining clean orders have profit 0.4 USD vs 2.0 USD gas per session (0.2x <= 3.0x) -> FAIL!
    rep_with_flag = build_gate_report([tmp_path / "s1", tmp_path / "s2"], pool_registry=reg_path)
    g2 = rep_with_flag["gates"]["2"]
    assert g2["verdict"] == "FAIL"
    assert rep_with_flag["decision"] == "NO-GO"

    # Ex-hook numbers (2 clean orders per session x 2 sessions = 4 WIN events, 0.8 USD profit, 4.0 USD gas)
    assert g2["total_win_event_count"] == 4
    assert abs(g2["total_win_profit_total_usd"] - 0.8) < 1e-6
    assert abs(g2["total_gas_cost_total_usd"] - 4.0) < 1e-6

    # All-orders numbers still preserved (32 orders per session x 2 sessions = 64 WIN events)
    assert "all_orders" in g2
    assert g2["all_orders"]["total_win_event_count"] == 64
    assert abs(g2["all_orders"]["total_win_profit_total_usd"] - 6000.8) < 1e-6
    assert "[EX-HOOK-RISK]" in g2["note"]
    assert "[VALID ONLY]" in g2["note"]

    md = render_markdown(rep_with_flag)
    assert "有效(排除Hook)" in md
    assert "[EX-HOOK-RISK]" in md

