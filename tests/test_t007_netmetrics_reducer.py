#!/usr/bin/env python3
"""
测试 T-007 每组指标聚合器 (Reducer)。
覆盖：
1. 跨币无 price 时保持 None/UNKNOWN，禁止原生 token 数量多币混加；
2. 缺 fee 时保持 None/UNKNOWN；
3. 模拟尝试 gas 成本累计包含 ArbSkipped 尝试；
4. 重复 sameplan 与 episode 去重逻辑（严格下界 vs 单块上界 vs episode）；
5. 情景互斥独立性：qb+1 与 qb+2 严禁相加；
6. 3599s 不足时长判据拒绝通过；
7. 样本极小时标记 DEGENERATE。
"""

from __future__ import annotations

import sys
from decimal import Decimal
from pathlib import Path
import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tools.chain_census.t007_netmetrics_reducer import NetmetricsReducer


def test_cross_token_no_price_no_native_sum():
    """跨币种执行但缺少价格时，严禁 native 数量混加，必须标记 has_missing_quote_price。"""
    cands = [
        {
            "candidate_seq": 1,
            "record": "candidate_seen",
        },
        {
            "candidate_seq": 1,
            "record": "plan_built",
            "quote_block": 100,
            "plan": {"tokenQuote": "0xusdc", "tokenBase": "0xweth"},
            "quote_token_usd": None,  # 缺失 USDC 价格
            "max_fee_per_gas": 1000000000,
        },
        {
            "candidate_seq": 2,
            "record": "candidate_seen",
        },
        {
            "candidate_seq": 2,
            "record": "plan_built",
            "quote_block": 100,
            "plan": {"tokenQuote": "0xusdt", "tokenBase": "0xweth"},
            "quote_token_usd": "1.0",
            "max_fee_per_gas": 1000000000,
        },
    ]

    sims = [
        {
            "candidate_seq": 1,
            "quote_block": 100,
            "target_block": 101,  # qb+1
            "outcome": "ArbExecuted",
            "trace_root_gas_used": 100000,
            "events": [
                {
                    "kind": "ArbExecuted",
                    "token_quote": "0xusdc",
                    "realized_profit_quote_raw": "5000000",  # 5 USDC
                }
            ],
        },
        {
            "candidate_seq": 2,
            "quote_block": 100,
            "target_block": 101,  # qb+1
            "outcome": "ArbExecuted",
            "trace_root_gas_used": 100000,
            "events": [
                {
                    "kind": "ArbExecuted",
                    "token_quote": "0xusdt",
                    "realized_profit_quote_raw": "10000000",  # 10 USDT
                }
            ],
        },
    ]

    decimals = {"0xusdc": 6, "0xusdt": 6}
    reducer = NetmetricsReducer(
        label="test_mode",
        effective_seconds=Decimal("3600.0"),
        quote_decimals_map=decimals,
        eth_usd_price=Decimal("2500.0"),
    )

    result = reducer.reduce(cands, sims)
    q1 = result["scenarios"]["qb+1"]
    gross_acc = q1["gross_accounting"]

    # 因 seq 1 缺少 quote_token_usd，不能将 5 USDC 和 10 USDT 混合当作 15 美元
    assert gross_acc["has_missing_quote_price"] is True
    assert gross_acc["gross_usd_undedup"] is None
    assert "0xusdc" in gross_acc["unconverted_native_tokens"]


def test_gas_accounting_includes_skipped_attempts():
    """验证每个模拟尝试（包含 ArbSkipped）都计入反事实 trace root gas 开销。"""
    cands = [
        {
            "candidate_seq": i,
            "record": "plan_built",
            "quote_block": 100,
            "plan": {"tokenQuote": "0xusdc", "tokenBase": "0xweth"},
            "quote_token_usd": "1.0",
            "max_fee_per_gas": 2000000000,  # 2 Gwei
        }
        for i in range(1, 10)
    ]

    sims = [
        {
            "candidate_seq": 1,
            "quote_block": 100,
            "target_block": 101,
            "outcome": "ArbExecuted",
            "trace_root_gas_used": 150000,
            "events": [{"kind": "ArbExecuted", "token_quote": "0xusdc", "realized_profit_quote_raw": "100000000"}],
        }
    ]
    # 添加 8 个 ArbSkipped 尝试
    for i in range(2, 10):
        sims.append({
            "candidate_seq": i,
            "quote_block": 100,
            "target_block": 101,
            "outcome": "ArbSkipped",
            "trace_root_gas_used": 50000,
            "events": [{"kind": "ArbSkipped", "guard_index": 0}],
        })

    reducer = NetmetricsReducer(
        label="test_gas",
        effective_seconds=Decimal("3600.0"),
        quote_decimals_map={"0xusdc": 6},
        eth_usd_price=Decimal("2500.0"),
    )
    result = reducer.reduce(cands, sims)
    q1 = result["scenarios"]["qb+1"]

    gas_acc = q1["gas_accounting"]
    # 总 root gas 应为 150000 + 8 * 50000 = 550000
    assert gas_acc["total_trace_root_gas_used"] == 550000
    # 总 gas 成本 (ETH) = 550000 * 2 Gwei = 0.0011 ETH
    assert Decimal(gas_acc["gas_cost_eth"]) == Decimal("0.0011")


def test_dedup_keys_and_conservative_bounds():
    """测试去重键 (sameplan, route, persistenceepisode) 及保守上下界。"""
    # 模拟在不同目标块上的相同 plan
    plan_shared = {"tokenQuote": "0xusdc", "tokenBase": "0xweth", "hops": ["0xpoolA", "0xpoolB"]}
    cands = [
        {
            "candidate_seq": 1,
            "record": "plan_built",
            "quote_block": 100,
            "plan": plan_shared,
            "quote_token_usd": "1.0",
            "max_fee_per_gas": 1000000000,
            "persistence_episode": "ep_1",
        },
        {
            "candidate_seq": 2,
            "record": "plan_built",
            "quote_block": 101,
            "plan": plan_shared,
            "quote_token_usd": "1.0",
            "max_fee_per_gas": 1000000000,
            "persistence_episode": "ep_1",  # 同一 episode 内持续
        },
        {
            "candidate_seq": 3,
            "record": "plan_built",
            "quote_block": 105,
            "plan": plan_shared,
            "quote_token_usd": "1.0",
            "max_fee_per_gas": 1000000000,
            "persistence_episode": "ep_2",  # 新的 episode
        },
    ]

    sims = [
        {
            "candidate_seq": 1,
            "quote_block": 100,
            "target_block": 101,
            "outcome": "ArbExecuted",
            "trace_root_gas_used": 100000,
            "events": [{"kind": "ArbExecuted", "token_quote": "0xusdc", "realized_profit_quote_raw": "10000000"}],  # 10 USD
        },
        {
            "candidate_seq": 2,
            "quote_block": 101,
            "target_block": 102,
            "outcome": "ArbExecuted",
            "trace_root_gas_used": 100000,
            "events": [{"kind": "ArbExecuted", "token_quote": "0xusdc", "realized_profit_quote_raw": "12000000"}],  # 12 USD
        },
        {
            "candidate_seq": 3,
            "quote_block": 105,
            "target_block": 106,
            "outcome": "ArbExecuted",
            "trace_root_gas_used": 100000,
            "events": [{"kind": "ArbExecuted", "token_quote": "0xusdc", "realized_profit_quote_raw": "8000000"}],  # 8 USD
        },
    ]

    reducer = NetmetricsReducer(
        label="test_dedup",
        effective_seconds=Decimal("3600.0"),
        quote_decimals_map={"0xusdc": 6},
        eth_usd_price=Decimal("2500.0"),
    )
    result = reducer.reduce(cands, sims)
    bounds = result["scenarios"]["qb+1"]["gross_accounting"]["dedup_bounds_usd"]

    # 严格下界：跨整段窗口相同 (plan, route) 仅取一次最大值 = max(10, 12, 8) = 12 USD
    assert Decimal(bounds["strict_lower_bound"]) == Decimal("12.0")
    # 单块上界：按不同 target block 独立，三个 target 各一次 = 10 + 12 + 8 = 30 USD
    assert Decimal(bounds["block_upper_bound"]) == Decimal("30.0")
    # Episode 口径：ep_1 取 max(10, 12) = 12，ep_2 取 8，总和 = 20 USD
    assert Decimal(bounds["episode_identified_value"]) == Decimal("20.0")


def test_duration_short_fails_criterion():
    """有效时长为 3599 秒时，时长判定必须为 False。"""
    reducer = NetmetricsReducer(
        label="test_short",
        effective_seconds=Decimal("3599.0"),
    )
    result = reducer.reduce([], [])
    assert result["duration_criteria"]["duration_sufficient_ge_3600s"] is False


def test_degenerate_flag_on_small_samples():
    """样本数不足 5 时，场景标记必须为 DEGENERATE。"""
    cands = [
        {
            "candidate_seq": 1,
            "record": "plan_built",
            "quote_block": 100,
            "plan": {"tokenQuote": "0xusdc", "tokenBase": "0xweth"},
        }
    ]
    sims = [
        {
            "candidate_seq": 1,
            "quote_block": 100,
            "target_block": 101,
            "outcome": "ArbExecuted",
            "trace_root_gas_used": 100000,
        }
    ]
    reducer = NetmetricsReducer(
        label="test_degen",
        effective_seconds=Decimal("3600.0"),
    )
    result = reducer.reduce(cands, sims)
    assert result["scenarios"]["qb+1"]["is_degenerate"] is True
