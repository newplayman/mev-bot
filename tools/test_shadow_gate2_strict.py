#!/usr/bin/env python3
"""
tools/test_shadow_gate2_strict.py -- Unit and integration tests for Gate 2
strict trigger cluster evaluation (R20-G2STRICT, approved 2026-10-01).

Covers all 7 target scenarios:
  1. Few big events inflate legacy ratio (legacy PASS, G2-STRICT FAIL).
  2. Many pennies WIN orders fail median check (criteria d FAIL).
  3. Robust multi-cluster scenario (G2-STRICT PASS).
  4. Ex-top5 boundary check (overall >= 3.0 but ex-top5 < 3.0 FAIL).
  5. Cost multiplier (--g2-cost-multiplier & cost_sensitivity 1x/2x/5x).
  6. Mixed quote_scheduler modes yield UNKNOWN.
  7. Insufficient data yields INSUFFICIENT.
"""
from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.shadow.gate_check import (
    build_gate_report,
    build_session_report,
    compute_gate2_inputs,
    compute_gate2_strict_inputs,
    evaluate_gate2,
    render_markdown,
)
from tools.shadow.sensitivity import load_block_time_table


def _make_order(
    target_block: int = 100,
    pool_cheap: str = "0xc1",
    pool_expensive: str = "0xe1",
    venue_cheap: str = "v2",
    venue_expensive: str = "v2",
    detected_at_utc: float = 100.0,
    quote_completed_at_utc: float = 100.0,
    est_net_profit_usd: float = 10.0,
    gas_cost_usd: float = 1.0,
    l1_fee_usd: Optional[float] = 0.0,
    tax_cost_usd: Optional[float] = 0.0,
    gas_source: str = "evidence.json:test",
    degraded: bool = False,
    warmup: bool = False,
    quote_scheduler: str = "fifo",
) -> Dict[str, Any]:
    return {
        "schema_version": "r16-shadow0/1.0",
        "target_block": target_block,
        "pool_cheap": pool_cheap,
        "pool_expensive": pool_expensive,
        "venue_cheap": venue_cheap,
        "venue_expensive": venue_expensive,
        "detected_at_utc": detected_at_utc,
        "quote_completed_at_utc": quote_completed_at_utc,
        "lag_blocks_at_quote": 0,
        "tax_status": "KNOWN",
        "fee_status": "VERIFIED",
        "ru_degrade_level_at_detection": 1 if degraded else 0,
        "warmup": warmup,
        "est_net_profit_usd": est_net_profit_usd,
        "gas_cost_usd": gas_cost_usd,
        "l1_fee_usd": l1_fee_usd,
        "tax_cost_usd": tax_cost_usd,
        "gas_source": gas_source,
        "quote_scheduler": quote_scheduler,
    }


def _make_closing(
    target_block: int = 100,
    pool_cheap: str = "0xc1",
    pool_expensive: str = "0xe1",
    closing_block_number: int = 101,
    verdict: str = "WIN",
) -> Dict[str, Any]:
    return {
        "target_block": target_block,
        "pool_cheap": pool_cheap,
        "pool_expensive": pool_expensive,
        "closing_block_number": closing_block_number,
        "verdict": verdict,
    }


def _make_run_data(joined: List[tuple], block_records: List[tuple]) -> Dict[str, Any]:
    table = load_block_time_table(None)
    for b, t in block_records:
        table.record(b, t, source="block_clock")
    return {"joined": joined, "block_time_table": table}


def _write_session(
    session_dir: Path,
    orders: List[Dict[str, Any]],
    closings: List[Dict[str, Any]],
    block_arrivals: List[Dict[str, Any]],
    scheduler_mode: str = "fifo",
) -> None:
    session_dir.mkdir(parents=True, exist_ok=True)
    (session_dir / "shadow_orders.jsonl").write_text(
        "\n".join(json.dumps(o) for o in orders) + ("\n" if orders else ""), encoding="utf-8"
    )
    (session_dir / "shadow_orders.live_reconcile.jsonl").write_text(
        "\n".join(json.dumps(c) for c in closings) + ("\n" if closings else ""), encoding="utf-8"
    )
    (session_dir / "block_arrivals.jsonl").write_text(
        "\n".join(json.dumps(a) for a in block_arrivals) + ("\n" if block_arrivals else ""), encoding="utf-8"
    )
    (session_dir / "run_summary.json").write_text(
        json.dumps({"stats": {}, "quote_scheduler": scheduler_mode}), encoding="utf-8"
    )


# ============================================================================
# Scenario 1: Few big events inflate legacy ratio (legacy PASS, G2-STRICT FAIL)
# ============================================================================
def test_scenario_1_few_big_events_inflate_legacy_ratio_g2_strict_fails():
    # 2 target blocks, each with 20 pool pairs fanout -> 40 orders / 40 events
    # Each order has est_net = $10, gas = $1.
    # Legacy: 40 events * $10 = $400 WIN profit vs $40 gas -> 10.0x (PASS)
    # G2-STRICT: 2 clusters, each representative est_net = $10. Total WIN profit = $20, cost = $2.
    # Criteria c fails (only 2 clusters < 30) and criteria b fails (ex-top5 profit = 0 < 3.0x).
    joined = []
    block_records = []
    for blk_idx, target_blk in enumerate([100, 200]):
        block_records.append((target_blk, float(target_blk) + 0.5))
        block_records.append((target_blk + 1, float(target_blk) + 1.5))
        for p in range(20):
            ord_ = _make_order(
                target_block=target_blk,
                pool_cheap="0xtrigger",  # Same trigger pool
                pool_expensive=f"0xopp_{p:02d}",
                detected_at_utc=float(target_blk),
                quote_completed_at_utc=float(target_blk),
                est_net_profit_usd=10.0,
                gas_cost_usd=1.0,
            )
            # Attach trigger pool snapshot so trigger_pool_of identifies 0xtrigger
            ord_["signal_log_index"] = 42
            ord_["pool_state_cheap_pre_quote"] = {
                "pool": "0xtrigger",
                "log_index": 42,
                "block_number": target_blk,
            }
            cls_ = _make_closing(
                target_block=target_blk,
                pool_cheap="0xtrigger",
                pool_expensive=f"0xopp_{p:02d}",
                closing_block_number=target_blk + 1,
            )
            joined.append((ord_, cls_))

    run_data = _make_run_data(joined, block_records)
    gi_legacy = compute_gate2_inputs(run_data, submit_latency_ms=30.0)
    gi_strict = compute_gate2_strict_inputs(run_data, submit_latency_ms=30.0)

    # Legacy sees 40 events, $400 profit, $40 gas -> 10.0x
    assert gi_legacy["win_event_count"] == 40
    assert gi_legacy["win_profit_total_usd"] == 400.0
    assert gi_legacy["gas_cost_total_usd"] == 40.0
    legacy_multiple = gi_legacy["win_profit_total_usd"] / gi_legacy["gas_cost_total_usd"]
    assert legacy_multiple == 10.0 >= 3.0

    # G2-STRICT sees only 2 clusters
    assert gi_strict["total_clusters"] == 2
    assert gi_strict["win_cluster_count"] == 2
    assert gi_strict["win_profit_total_usd"] == 20.0  # Only max per cluster counted
    assert gi_strict["total_cost_usd"] == 2.0

    session_dict = {
        "session_dir": "s1",
        "complete": True,
        "gate2_inputs": gi_legacy,
        "gate2_strict_inputs": gi_strict,
    }
    g2 = evaluate_gate2([session_dict])
    assert g2["verdict"] == "FAIL"
    assert g2["criteria_results"]["c_win_clusters_gte_30"] is False
    assert g2["criteria_results"]["b_ex_top5_multiple_gte_3"] is False
    assert g2["reference_legacy_event_not_for_decision"]["profit_to_gas_multiple"] == 10.0


# ============================================================================
# Scenario 2: Many pennies WIN orders fail median check (criteria d FAIL)
# ============================================================================
def test_scenario_2_many_penny_wins_fail_median_check():
    # 40 distinct clusters.
    # Top 5 clusters have est_net = $20.0 each.
    # Remaining 35 clusters have est_net = $0.01 (penny orders).
    # All clusters have total cost = $0.05.
    # Total profit = 5 * 20.0 + 35 * 0.01 = 100.35.
    # Total cost = 40 * 0.05 = 2.0.
    # Total ratio = 100.35 / 2.0 = 50.175x (>= 3.0, PASS check a).
    # Ex-top5 profit = 35 * 0.01 = 0.35.
    # Ex-top5 cost = 35 * 0.05 = 1.75.
    # Ex-top5 ratio = 0.35 / 1.75 = 0.20x (< 3.0, check b fails too).
    # Let's adjust top 5 and remainder so check a, b, c pass, but ONLY check d fails:
    # We need 35 clusters.
    # Median cluster cost = $0.05 -> hurdle is 2 * $0.05 = $0.10.
    # We want median win est_net < $0.10, e.g., $0.02.
    # For ex-top5 ratio >= 3.0:
    # Say 35 clusters.
    # Clusters 1-15: profit = $1.0 each, cost = $0.05.
    # Clusters 16-35 (20 clusters): profit = $0.02 each, cost = $0.05.
    # Median of 35 wins is sorted item #18 (which is $0.02) < $0.10 -> FAIL check d!
    # Let's check ex-top5 ratio:
    # Ex-top5 has 30 clusters: 10 with $1.0 ($10.0) + 20 with $0.02 ($0.40) = $10.40.
    # Ex-top5 cost = 30 * $0.05 = $1.50.
    # Ex-top5 ratio = 10.40 / 1.50 = 6.93x (>= 3.0, check b PASS!).
    # Total profit = 15 * 1.0 + 20 * 0.02 = 15.40.
    # Total cost = 35 * 0.05 = 1.75.
    # Total ratio = 15.40 / 1.75 = 8.8x (>= 3.0, check a PASS!).
    # Total WIN clusters = 35 (>= 30, check c PASS!).
    # Only check d fails ($0.02 < $0.10)!
    joined = []
    block_records = []
    for i in range(35):
        target_blk = 1000 + i
        block_records.append((target_blk, float(target_blk) + 0.5))
        block_records.append((target_blk + 1, float(target_blk) + 1.5))
        profit = 1.0 if i < 15 else 0.02
        ord_ = _make_order(
            target_block=target_blk,
            pool_cheap=f"0xpool_{i:03d}",
            pool_expensive=f"0xopp_{i:03d}",
            detected_at_utc=float(target_blk),
            quote_completed_at_utc=float(target_blk),
            est_net_profit_usd=profit,
            gas_cost_usd=0.05,
        )
        cls_ = _make_closing(
            target_block=target_blk,
            pool_cheap=f"0xpool_{i:03d}",
            pool_expensive=f"0xopp_{i:03d}",
            closing_block_number=target_blk + 1,
        )
        joined.append((ord_, cls_))

    run_data = _make_run_data(joined, block_records)
    gi_strict = compute_gate2_strict_inputs(run_data, submit_latency_ms=30.0)

    session_dict = {
        "session_dir": "s1",
        "complete": True,
        "gate2_strict_inputs": gi_strict,
    }
    g2 = evaluate_gate2([session_dict])
    cr = g2["criteria_results"]
    assert cr["a_all_clusters_multiple_gte_3"] is True
    assert cr["b_ex_top5_multiple_gte_3"] is True
    assert cr["c_win_clusters_gte_30"] is True
    assert cr["d_median_win_gte_2x_median_cost"] is False
    assert g2["verdict"] == "FAIL"
    assert g2["median_check"]["passes"] is False
    assert g2["median_check"]["median_win_est_net_usd"] == 0.02
    assert g2["median_check"]["required_hurdle_usd"] == 0.10


# ============================================================================
# Scenario 3: Robust multi-cluster scenario (G2-STRICT PASS)
# ============================================================================
def test_scenario_3_robust_multi_cluster_passes_all_criteria():
    # 35 independent clusters, all WIN, est_net = $2.0, cost = $0.10.
    # Total profit = $70.0, cost = $3.50 -> 20.0x (PASS a)
    # Ex-top5 profit = 30 * 2.0 = $60.0, cost = 30 * 0.10 = $3.0 -> 20.0x (PASS b)
    # WIN clusters = 35 >= 30 (PASS c)
    # Median profit = $2.0 >= 2 * $0.10 = $0.20 (PASS d)
    joined = []
    block_records = []
    for i in range(35):
        target_blk = 2000 + i
        block_records.append((target_blk, float(target_blk) + 0.5))
        block_records.append((target_blk + 1, float(target_blk) + 1.5))
        ord_ = _make_order(
            target_block=target_blk,
            pool_cheap=f"0xpool_{i:03d}",
            pool_expensive=f"0xopp_{i:03d}",
            detected_at_utc=float(target_blk),
            quote_completed_at_utc=float(target_blk),
            est_net_profit_usd=2.0,
            gas_cost_usd=0.10,
        )
        cls_ = _make_closing(
            target_block=target_blk,
            pool_cheap=f"0xpool_{i:03d}",
            pool_expensive=f"0xopp_{i:03d}",
            closing_block_number=target_blk + 1,
        )
        joined.append((ord_, cls_))

    run_data = _make_run_data(joined, block_records)
    gi_strict = compute_gate2_strict_inputs(run_data, submit_latency_ms=30.0)

    session_dict = {
        "session_dir": "s1",
        "complete": True,
        "gate2_strict_inputs": gi_strict,
    }
    g2 = evaluate_gate2([session_dict])
    cr = g2["criteria_results"]
    assert cr["a_all_clusters_multiple_gte_3"] is True
    assert cr["b_ex_top5_multiple_gte_3"] is True
    assert cr["c_win_clusters_gte_30"] is True
    assert cr["d_median_win_gte_2x_median_cost"] is True
    assert g2["verdict"] == "PASS"


# ============================================================================
# Scenario 4: Ex-top5 boundary check
# ============================================================================
def test_scenario_4_ex_top5_boundary_check():
    # 35 clusters:
    # Top 5 clusters: profit = $100.0, cost = $1.0
    # Remaining 30 clusters: profit = $0.20, cost = $0.10
    # Overall ratio: (500 + 6.0) / (5 + 3.0) = 506.0 / 8.0 = 63.25x (PASS a)
    # Ex-top5 ratio: 6.0 / 3.0 = 2.0x (< 3.0, FAIL b)
    # WIN clusters = 35 >= 30 (PASS c)
    # Median profit = $0.20, median cost = $0.10 -> hurdle = $0.20 (PASS d)
    # Entire gate 2 must FAIL on criterion b alone!
    joined = []
    block_records = []
    for i in range(35):
        target_blk = 3000 + i
        block_records.append((target_blk, float(target_blk) + 0.5))
        block_records.append((target_blk + 1, float(target_blk) + 1.5))
        profit = 100.0 if i < 5 else 0.20
        cost = 1.0 if i < 5 else 0.10
        ord_ = _make_order(
            target_block=target_blk,
            pool_cheap=f"0xpool_{i:03d}",
            pool_expensive=f"0xopp_{i:03d}",
            detected_at_utc=float(target_blk),
            quote_completed_at_utc=float(target_blk),
            est_net_profit_usd=profit,
            gas_cost_usd=cost,
        )
        cls_ = _make_closing(
            target_block=target_blk,
            pool_cheap=f"0xpool_{i:03d}",
            pool_expensive=f"0xopp_{i:03d}",
            closing_block_number=target_blk + 1,
        )
        joined.append((ord_, cls_))

    run_data = _make_run_data(joined, block_records)
    gi_strict = compute_gate2_strict_inputs(run_data, submit_latency_ms=30.0)

    session_dict = {
        "session_dir": "s1",
        "complete": True,
        "gate2_strict_inputs": gi_strict,
    }
    g2 = evaluate_gate2([session_dict])
    cr = g2["criteria_results"]
    assert cr["a_all_clusters_multiple_gte_3"] is True
    assert cr["b_ex_top5_multiple_gte_3"] is False
    assert cr["c_win_clusters_gte_30"] is True
    assert cr["d_median_win_gte_2x_median_cost"] is True
    assert g2["verdict"] == "FAIL"
    assert g2["ex_top5"]["profit_to_cost_multiple_ex_top5"] == 2.0


# ============================================================================
# Scenario 5: Cost multiplier (--g2-cost-multiplier) & sensitivity 1x/2x/5x
# ============================================================================
def test_scenario_5_cost_multiplier_and_sensitivity_brackets():
    # 35 clusters, profit = $3.5 each, base cost = $1.0 each.
    # Total profit = 35 * 3.5 = $122.5.
    # At cost_multiplier = 1.0: total cost = $35.0 -> multiple = 122.5 / 35.0 = 3.5x (PASS)
    # At cost_multiplier = 2.0: total cost = $70.0 -> multiple = 122.5 / 70.0 = 1.75x (FAIL)
    joined = []
    block_records = []
    for i in range(35):
        target_blk = 4000 + i
        block_records.append((target_blk, float(target_blk) + 0.5))
        block_records.append((target_blk + 1, float(target_blk) + 1.5))
        ord_ = _make_order(
            target_block=target_blk,
            pool_cheap=f"0xpool_{i:03d}",
            pool_expensive=f"0xopp_{i:03d}",
            detected_at_utc=float(target_blk),
            quote_completed_at_utc=float(target_blk),
            est_net_profit_usd=3.5,
            gas_cost_usd=1.0,
        )
        cls_ = _make_closing(
            target_block=target_blk,
            pool_cheap=f"0xpool_{i:03d}",
            pool_expensive=f"0xopp_{i:03d}",
            closing_block_number=target_blk + 1,
        )
        joined.append((ord_, cls_))

    run_data = _make_run_data(joined, block_records)

    # 1. Base multiplier 1.0
    gi_strict_1x = compute_gate2_strict_inputs(run_data, submit_latency_ms=30.0, cost_multiplier=1.0)
    sess_1x = {"session_dir": "s1", "complete": True, "gate2_strict_inputs": gi_strict_1x}
    g2_1x = evaluate_gate2([sess_1x], cost_multiplier=1.0)
    assert g2_1x["verdict"] == "PASS"
    assert g2_1x["profit_to_cost_multiple"] == 3.5

    # Check 1x, 2x, 5x sensitivity
    cs = g2_1x["cost_sensitivity"]
    assert cs["1x"]["profit_to_cost_multiple"] == 3.5
    assert cs["2x"]["profit_to_cost_multiple"] == 1.75
    assert cs["5x"]["profit_to_cost_multiple"] == 0.70

    # 2. Multiplier 2.0 passed into compute_gate2_strict_inputs
    gi_strict_2x = compute_gate2_strict_inputs(run_data, submit_latency_ms=30.0, cost_multiplier=2.0)
    sess_2x = {"session_dir": "s1", "complete": True, "gate2_strict_inputs": gi_strict_2x}
    g2_2x = evaluate_gate2([sess_2x], cost_multiplier=2.0)
    assert g2_2x["verdict"] == "FAIL"
    assert g2_2x["profit_to_cost_multiple"] == 1.75
    assert g2_2x["criteria_results"]["a_all_clusters_multiple_gte_3"] is False


# ============================================================================
# Scenario 6: Mixed quote_scheduler modes yield UNKNOWN
# ============================================================================
def test_scenario_6_mixed_scheduler_modes_yields_unknown(tmp_path):
    arrivals = [
        {"block_number": b, "source": "block_clock", "arrival_utc": float(b)}
        for b in range(500, 505)
    ]
    # Session 1: fifo
    ord1 = _make_order(target_block=500, est_net_profit_usd=10.0, gas_cost_usd=1.0)
    cls1 = _make_closing(target_block=500, closing_block_number=501)
    _write_session(tmp_path / "s1", [ord1], [cls1], arrivals, scheduler_mode="fifo")

    # Session 2: balanced
    ord2 = _make_order(target_block=502, est_net_profit_usd=10.0, gas_cost_usd=1.0, quote_scheduler="balanced")
    cls2 = _make_closing(target_block=502, closing_block_number=503)
    _write_session(tmp_path / "s2", [ord2], [cls2], arrivals, scheduler_mode="balanced")

    report = build_gate_report([tmp_path / "s1", tmp_path / "s2"])
    assert report["gates"]["1"]["verdict"] == "UNKNOWN"
    assert report["gates"]["2"]["verdict"] == "UNKNOWN"
    assert report["gates"]["3"]["verdict"] == "UNKNOWN"
    assert report["decision"] == "NO-GO"
    assert "mixed" in report["quote_scheduler_gate_block"].lower() or "different quote_scheduler" in report["quote_scheduler_gate_block"]
    assert report["quote_scheduler_modes"] == ["balanced", "fifo"]


# ============================================================================
# Scenario 7: Insufficient data yields INSUFFICIENT
# ============================================================================
def test_scenario_7_insufficient_data_yields_insufficient():
    # Only warmup or degraded orders -> 0 valid clusters in scope
    warmup_ord = _make_order(target_block=100, warmup=True)
    degraded_ord = _make_order(target_block=200, degraded=True)
    cls1 = _make_closing(target_block=100, closing_block_number=101)
    cls2 = _make_closing(target_block=200, closing_block_number=201)

    run_data = _make_run_data(
        [(warmup_ord, cls1), (degraded_ord, cls2)],
        [(100, 100.5), (200, 200.5)],
    )
    gi_strict = compute_gate2_strict_inputs(run_data, submit_latency_ms=30.0)
    assert gi_strict["total_clusters"] == 0
    assert gi_strict["orders_in_scope"] == 0

    sess = {"session_dir": "s1", "complete": True, "gate2_strict_inputs": gi_strict}
    g2 = evaluate_gate2([sess])
    assert g2["verdict"] == "INSUFFICIENT"
    assert "INSUFFICIENT data" in g2["note"]


# ============================================================================
# Mutation Tests: Kill 7 Specific Potential Mutations (R20-G2STRICT)
# ============================================================================

def test_mutation_a_rep_order_takes_max_est_net():
    """a. 代表单取的是 est_net 最大的那单（构造一个簇：最大单 WIN、最小单 LOSE，取错代表单时判定会翻转）"""
    block_records = [(100, 100.0), (101, 100.05), (102, 100.1)]
    ord1 = _make_order(
        target_block=100,
        pool_cheap="0xtrig", pool_expensive="0xopp1",
        detected_at_utc=100.0, quote_completed_at_utc=100.0,
        est_net_profit_usd=50.0, gas_cost_usd=1.0,
    )
    ord1["signal_log_index"] = 1
    ord1["pool_state_cheap_pre_quote"] = {"pool": "0xtrig", "log_index": 1}
    cls1 = _make_closing(target_block=100, pool_cheap="0xtrig", pool_expensive="0xopp1", closing_block_number=102)

    ord2 = _make_order(
        target_block=100,
        pool_cheap="0xtrig", pool_expensive="0xopp2",
        detected_at_utc=100.0, quote_completed_at_utc=100.0,
        est_net_profit_usd=5.0, gas_cost_usd=1.0,
    )
    ord2["signal_log_index"] = 1
    ord2["pool_state_cheap_pre_quote"] = {"pool": "0xtrig", "log_index": 1}
    cls2 = _make_closing(target_block=100, pool_cheap="0xtrig", pool_expensive="0xopp2", closing_block_number=100)

    run_data = _make_run_data([(ord1, cls1), (ord2, cls2)], block_records)
    gi = compute_gate2_strict_inputs(run_data, submit_latency_ms=30.0)

    assert gi["total_clusters"] == 1
    rec = gi["cluster_records"][0]
    assert rec["verdict"] == "WIN"
    assert rec["is_win"] is True
    assert rec["est_net_usd"] == 50.0
    assert gi["win_cluster_count"] == 1
    assert gi["win_profit_total_usd"] == 50.0


def test_mutation_b_denominator_includes_lose_and_tie_cluster_costs():
    """b. 分母包含 LOSE 和 TIE 簇的成本（分母只算 WIN 簇时比值会不同）"""
    block_records = [(100, 100.0), (101, 100.05), (102, 100.1)]
    # Cluster 1: WIN, gas = 2.0, est_net = 30.0 (closing = 102)
    ord1 = _make_order(target_block=100, pool_cheap="0xp1", pool_expensive="0xe1", est_net_profit_usd=30.0, gas_cost_usd=2.0)
    cls1 = _make_closing(target_block=100, pool_cheap="0xp1", pool_expensive="0xe1", closing_block_number=102)
    # Cluster 2: LOSE, gas = 3.0, est_net = 0.0 (closing = 100)
    ord2 = _make_order(target_block=100, pool_cheap="0xp2", pool_expensive="0xe2", est_net_profit_usd=0.0, gas_cost_usd=3.0)
    cls2 = _make_closing(target_block=100, pool_cheap="0xp2", pool_expensive="0xe2", closing_block_number=100)
    # Cluster 3: TIE, gas = 5.0, est_net = 0.0 (closing = 101 == submit_block)
    ord3 = _make_order(target_block=100, pool_cheap="0xp3", pool_expensive="0xe3", est_net_profit_usd=0.0, gas_cost_usd=5.0)
    cls3 = _make_closing(target_block=100, pool_cheap="0xp3", pool_expensive="0xe3", closing_block_number=101)

    run_data = _make_run_data([(ord1, cls1), (ord2, cls2), (ord3, cls3)], block_records)
    gi = compute_gate2_strict_inputs(run_data, submit_latency_ms=30.0)

    assert gi["total_clusters"] == 3
    assert gi["win_cluster_count"] == 1
    assert gi["win_profit_total_usd"] == 30.0
    # Must include LOSE (3.0) and TIE (5.0) in total_cost_usd: 2.0 + 3.0 + 5.0 = 10.0
    assert gi["total_cost_usd"] == 10.0

    eval_res = evaluate_gate2([{"session_dir": "s1", "complete": True, "gate2_strict_inputs": gi}])
    assert eval_res["total_cost_usd"] == 10.0
    assert eval_res["profit_to_cost_multiple"] == 3.0


def test_mutation_c_includes_tax_cost_usd():
    """c. 计入 tax_cost_usd（单独构造，去掉 tax 后比值变化）"""
    block_records = [(100, 100.0), (101, 100.05), (102, 100.1)]
    ord1 = _make_order(
        target_block=100,
        est_net_profit_usd=30.0,
        gas_cost_usd=5.0,
        l1_fee_usd=0.0,
        tax_cost_usd=5.0,
    )
    cls1 = _make_closing(target_block=100, closing_block_number=102)

    run_data = _make_run_data([(ord1, cls1)], block_records)
    gi = compute_gate2_strict_inputs(run_data, submit_latency_ms=30.0)

    rec = gi["cluster_records"][0]
    assert rec["tax_cost_usd"] == 5.0
    assert rec["total_cost_usd"] == 10.0
    assert gi["total_cost_usd"] == 10.0

    eval_res = evaluate_gate2([{"session_dir": "s1", "complete": True, "gate2_strict_inputs": gi}])
    assert eval_res["total_cost_usd"] == 10.0
    assert eval_res["profit_to_cost_multiple"] == 3.0


def test_mutation_d_includes_l1_fee_usd():
    """d. 计入 l1_fee_usd（单独构造，去掉 l1_fee 后比值变化）"""
    block_records = [(100, 100.0), (101, 100.05), (102, 100.1)]
    ord1 = _make_order(
        target_block=100,
        est_net_profit_usd=30.0,
        gas_cost_usd=6.0,
        l1_fee_usd=4.0,
        tax_cost_usd=0.0,
    )
    cls1 = _make_closing(target_block=100, closing_block_number=102)

    run_data = _make_run_data([(ord1, cls1)], block_records)
    gi = compute_gate2_strict_inputs(run_data, submit_latency_ms=30.0)

    rec = gi["cluster_records"][0]
    assert rec["l1_fee_usd"] == 4.0
    assert rec["total_cost_usd"] == 10.0
    assert gi["total_cost_usd"] == 10.0

    eval_res = evaluate_gate2([{"session_dir": "s1", "complete": True, "gate2_strict_inputs": gi}])
    assert eval_res["total_cost_usd"] == 10.0
    assert eval_res["profit_to_cost_multiple"] == 3.0


def test_mutation_e_median_cost_is_all_clusters_not_win_only():
    """e. 中位成本是全部簇的中位，而不是 WIN 簇的中位"""
    block_records = []
    joined = []
    # 30 WIN clusters: profit = 10.0, cost = 1.0 (win median profit = 10.0, win median cost = 1.0)
    for i in range(30):
        target_blk = 1000 + i * 10
        block_records.append((target_blk, float(target_blk)))
        block_records.append((target_blk + 1, float(target_blk) + 0.1))
        block_records.append((target_blk + 2, float(target_blk) + 0.2))
        ord_ = _make_order(
            target_block=target_blk,
            detected_at_utc=float(target_blk),
            quote_completed_at_utc=float(target_blk),
            pool_cheap=f"0xwin_c_{i}", pool_expensive=f"0xwin_e_{i}",
            est_net_profit_usd=10.0, gas_cost_usd=1.0,
        )
        cls_ = _make_closing(target_block=target_blk, pool_cheap=f"0xwin_c_{i}", pool_expensive=f"0xwin_e_{i}", closing_block_number=target_blk + 2)
        joined.append((ord_, cls_))

    # 31 LOSE clusters: profit = 0.0, cost = 100.0 (pulls all-cluster median cost to 100.0)
    for i in range(31):
        target_blk = 2000 + i * 10
        block_records.append((target_blk, float(target_blk)))
        block_records.append((target_blk + 1, float(target_blk) + 0.1))
        ord_ = _make_order(
            target_block=target_blk,
            detected_at_utc=float(target_blk),
            quote_completed_at_utc=float(target_blk),
            pool_cheap=f"0xlose_c_{i}", pool_expensive=f"0xlose_e_{i}",
            est_net_profit_usd=0.0, gas_cost_usd=100.0,
        )
        cls_ = _make_closing(target_block=target_blk, pool_cheap=f"0xlose_c_{i}", pool_expensive=f"0xlose_e_{i}", closing_block_number=target_blk)
        joined.append((ord_, cls_))

    run_data = _make_run_data(joined, block_records)
    gi = compute_gate2_strict_inputs(run_data, submit_latency_ms=30.0)

    eval_res = evaluate_gate2([{"session_dir": "s1", "complete": True, "gate2_strict_inputs": gi}])
    mc = eval_res["median_check"]
    # All clusters median cost is 100.0, hurdle is 200.0. WIN median net is 10.0 -> FAILS check_d
    assert eval_res["win_cluster_count"] == 30
    assert mc["median_cluster_cost_usd"] == 100.0
    assert mc["required_hurdle_usd"] == 200.0
    assert mc["passes"] is False
    assert eval_res["criteria_results"]["d_median_win_gte_2x_median_cost"] is False


def test_mutation_f_rejudges_at_30ms_not_12ms_or_closing_verdict():
    """f. 用 30ms 重判（构造一个 12ms 下 WIN、30ms 下 LOSE 的订单）"""
    # Block 100: arrival 100.000
    # Block 101: arrival 100.020
    # Block 102: arrival 100.025
    # Block 103: arrival 100.040
    # At 12ms: planned_submit = 100.012 <= 100.020 -> submit block 101. closing 102 > 101 -> WIN
    # At 30ms: planned_submit = 100.030 <= 100.040 -> submit block 103. closing 102 < 103 -> LOSE
    block_records = [
        (100, 100.000),
        (101, 100.020),
        (102, 100.025),
        (103, 100.040),
    ]
    ord1 = _make_order(
        target_block=100,
        detected_at_utc=100.0,
        quote_completed_at_utc=100.0,
        est_net_profit_usd=25.0,
        gas_cost_usd=1.0,
    )
    # Closing verdict recorded in live log as WIN (e.g. under 12ms)
    cls1 = _make_closing(target_block=100, closing_block_number=102, verdict="WIN")

    run_data = _make_run_data([(ord1, cls1)], block_records)

    # Under 30ms rejudgment, MUST be LOSE
    gi = compute_gate2_strict_inputs(run_data, submit_latency_ms=30.0)
    rec = gi["cluster_records"][0]
    assert rec["verdict"] == "LOSE"
    assert rec["is_win"] is False
    assert gi["win_cluster_count"] == 0
    assert gi["win_profit_total_usd"] == 0.0

    eval_res = evaluate_gate2([{"session_dir": "s1", "complete": True, "gate2_strict_inputs": gi}])
    assert eval_res["win_cluster_count"] == 0
    assert eval_res["criteria_results"]["c_win_clusters_gte_30"] is False
    assert eval_res["verdict"] == "FAIL"


def test_mutation_g_tie_is_not_counted_as_win():
    """g. TIE 不算 WIN"""
    block_records = [(100, 100.000), (101, 100.050)]
    ord1 = _make_order(
        target_block=100,
        detected_at_utc=100.0,
        quote_completed_at_utc=100.0,
        est_net_profit_usd=100.0,
        gas_cost_usd=1.0,
    )
    # closing_block 101 == estimated_submit_block 101 -> TIE
    cls1 = _make_closing(target_block=100, closing_block_number=101, verdict="TIE")

    run_data = _make_run_data([(ord1, cls1)], block_records)
    gi = compute_gate2_strict_inputs(run_data, submit_latency_ms=30.0)

    rec = gi["cluster_records"][0]
    assert rec["verdict"] == "TIE"
    assert rec["is_win"] is False
    assert gi["win_cluster_count"] == 0
    assert gi["win_profit_total_usd"] == 0.0

    eval_res = evaluate_gate2([{"session_dir": "s1", "complete": True, "gate2_strict_inputs": gi}])
    assert eval_res["win_cluster_count"] == 0
    assert eval_res["total_win_profit_usd"] == 0.0
    assert eval_res["criteria_results"]["a_all_clusters_multiple_gte_3"] is False
    assert eval_res["criteria_results"]["c_win_clusters_gte_30"] is False


def test_cost_sensitivity_scales_gas_only():
    """成本敏感性只放大 gas (gas * mult + tax + l1)，不放大 tax 与 l1_fee。"""
    joined = []
    block_records = []
    for i in range(10):
        target_blk = 7000 + i
        block_records.append((target_blk, float(target_blk) + 0.5))
        block_records.append((target_blk + 1, float(target_blk) + 1.5))
        ord_ = _make_order(
            target_block=target_blk,
            pool_cheap=f"0xpool_{i:03d}",
            pool_expensive=f"0xopp_{i:03d}",
            detected_at_utc=float(target_blk),
            quote_completed_at_utc=float(target_blk),
            est_net_profit_usd=31.5,
            gas_cost_usd=0.1,
            tax_cost_usd=0.2,
            l1_fee_usd=0.05,
        )
        cls_ = _make_closing(
            target_block=target_blk,
            pool_cheap=f"0xpool_{i:03d}",
            pool_expensive=f"0xopp_{i:03d}",
            closing_block_number=target_blk + 1,
        )
        joined.append((ord_, cls_))

    run_data = _make_run_data(joined, block_records)
    gi = compute_gate2_strict_inputs(run_data, submit_latency_ms=30.0, cost_multiplier=1.0)
    eval_res = evaluate_gate2([{"session_dir": "s1", "complete": True, "gate2_strict_inputs": gi}], cost_multiplier=1.0)

    assert eval_res["total_clusters"] == 10
    assert eval_res["win_cluster_count"] == 10
    sum_win_profit = eval_res["total_win_profit_usd"]
    assert abs(sum_win_profit - 315.0) < 1e-9

    cs = eval_res["cost_sensitivity"]
    expected_costs = {
        "1x": 3.5,
        "2x": 4.5,
        "5x": 7.5,
    }
    for label, expected_cost in expected_costs.items():
        # 断言 cost_sensitivity 中 1x/2x/5x 三档的总成本分别为 3.5/4.5/7.5（容差 1e-9）
        assert abs(cs[label]["total_cost_usd"] - expected_cost) < 1e-9
        # 断言三档的比值都等于 Σ WIN 净利 ÷ 对应档总成本
        expected_ratio = sum_win_profit / expected_cost
        assert abs(cs[label]["profit_to_cost_multiple"] - expected_ratio) < 1e-9
        assert cs[label]["profit_to_cost_multiple"] == round(expected_ratio, 4)
