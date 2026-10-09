#!/usr/bin/env python3
"""
测试 T-007 观察性分析报告器 (Observability Reporter)。
覆盖：
1. 增量数值翻转：当基线净额高于扩展集合时，诚实报告 NEGATIVE_INCREMENT，绝不粉饰；
2. 路由集合划分：共用路由、基线独有路由、扩展补集独有路由；
3. 缺 preplan 终态时整体状态保留 UNKNOWN，且提供 built 条件量；
4. 3599s 有效时长不足时判 INSUFFICIENT_DURATION，拒绝判 DONE。
"""

from __future__ import annotations

import sys
from decimal import Decimal
from pathlib import Path
import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tools.chain_census.t007_netmetrics_observability import (
    build_observability_comparison,
    compute_route_sets,
    generate_markdown_observability_report,
)
from tools.chain_census.t007_netmetrics_reducer import NetmetricsReducer


def test_incremental_value_reversal_negative_increment():
    """验证当基线收益大于扩展收益时，判据动态翻转为 NEGATIVE_INCREMENT，不粉饰。"""
    decimals = {"0xusdc": 6}

    # 构造基线：较高收益
    cands_base = [
        {
            "candidate_seq": i,
            "record": "plan_built",
            "quote_block": 100,
            "plan": {"tokenQuote": "0xusdc", "tokenBase": "0xweth"},
            "quote_token_usd": "1.0",
            "max_fee_per_gas": 1000000000,
        }
        for i in range(1, 10)
    ]
    sims_base = [
        {
            "candidate_seq": 1,
            "quote_block": 100,
            "target_block": 101,
            "outcome": "ArbExecuted",
            "trace_root_gas_used": 100000,
            "events": [{"kind": "ArbExecuted", "token_quote": "0xusdc", "realized_profit_quote_raw": "50000000"}],  # 50 USD
        }
    ]
    for i in range(2, 10):
        sims_base.append({
            "candidate_seq": i,
            "quote_block": 100,
            "target_block": 101,
            "outcome": "ArbSkipped",
            "trace_root_gas_used": 20000,
            "events": [{"kind": "ArbSkipped", "guard_index": 0}],
        })

    # 构造扩展集合：较低收益（由于竞争或价格下滑）
    cands_exp = list(cands_base)
    sims_exp = [
        {
            "candidate_seq": 1,
            "quote_block": 100,
            "target_block": 101,
            "outcome": "ArbExecuted",
            "trace_root_gas_used": 100000,
            "events": [{"kind": "ArbExecuted", "token_quote": "0xusdc", "realized_profit_quote_raw": "10000000"}],  # 10 USD
        }
    ]
    for i in range(2, 10):
        sims_exp.append({
            "candidate_seq": i,
            "quote_block": 100,
            "target_block": 101,
            "outcome": "ArbSkipped",
            "trace_root_gas_used": 20000,
            "events": [{"kind": "ArbSkipped", "guard_index": 0}],
        })

    b_reducer = NetmetricsReducer("baseline", Decimal("3600.0"), decimals, Decimal("2500.0"))
    e_reducer = NetmetricsReducer("expanded", Decimal("3600.0"), decimals, Decimal("2500.0"))

    b_red = b_reducer.reduce(cands_base, sims_base)
    e_red = e_reducer.reduce(cands_exp, sims_exp)

    routes = compute_route_sets(cands_base, cands_exp)
    comparison = build_observability_comparison(b_red, e_red, routes)

    diff_q1 = comparison["scenarios_diff"]["qb+1"]
    assert diff_q1["incremental_trend"] == "NEGATIVE_INCREMENT"
    assert Decimal(diff_q1["execution_only_net_dedup_lower_usd"]["diff"]) < Decimal(0)

    # 验证生成的报告包含该负值并明确指示
    md = generate_markdown_observability_report(comparison)
    assert "NEGATIVE_INCREMENT" in md


def test_route_partition_shared_and_complement():
    """验证补集路由贡献与共用路由集合划分正确。"""
    cands_a = [
        {"record": "plan_built", "plan": {"hops": ["0xpool1", "0xpool2"]}},
        {"record": "plan_built", "plan": {"hops": ["0xpool2", "0xpool3"]}},
    ]
    cands_b = [
        {"record": "plan_built", "plan": {"hops": ["0xpool2", "0xpool3"]}},  # 共用
        {"record": "plan_built", "plan": {"hops": ["0xpool3", "0xpool4"]}},  # 扩展补集独有
    ]

    routes = compute_route_sets(cands_a, cands_b)
    assert routes["shared_route_count"] == 1
    assert routes["baseline_only_count"] == 1
    assert routes["expanded_complement_count"] == 1
    assert "0xpool3->0xpool4" in routes["expanded_complement_routes"]


def test_missing_preplan_outcome_retains_unknown():
    """缺 preplan 终态候选时，整体状态必须保留 UNKNOWN，但提供 built 条件量。"""
    cands = [
        {"candidate_seq": 1, "record": "candidate_seen"},
        # 没有 plan_built 也没有 plan_rejected，属于 preplan_unknown
    ]
    reducer = NetmetricsReducer("test", Decimal("3600.0"))
    red = reducer.reduce(cands, [])

    comparison = build_observability_comparison(
        red, red, {"shared_route_count": 0, "baseline_only_count": 0, "expanded_complement_count": 0}
    )
    assert comparison["status"] == "UNKNOWN"
    assert comparison["preplan_unknown_total"] == 2


def test_short_duration_fails_done_verdict():
    """时长不足 3600s 时，不判 DONE，判 INSUFFICIENT_DURATION。"""
    reducer = NetmetricsReducer("test", Decimal("3599.0"))
    red = reducer.reduce([], [])

    comparison = build_observability_comparison(
        red, red, {"shared_route_count": 0, "baseline_only_count": 0, "expanded_complement_count": 0}
    )
    assert comparison["status"] == "INSUFFICIENT_DURATION"
    assert comparison["duration_sufficient"] is False
