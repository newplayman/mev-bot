#!/usr/bin/env python3
"""
test_t058_recordselection.py

T058 源码记录选择机制与区块级审查账本单元测试集。
覆盖：
1. 严格非布尔整数区块校验（排除布尔值、浮点数、非法类型）。
2. 状态枚举（COMPLETE / INCOMPLETE / UNKNOWN）与毛利净利算术连贯性检验。
3. 源码约束参数（12 cycles, 50 cap, 2000us budget, 3 graph top_k, 3 cycle max_z）提取测试。
4. 变异 Cap 与时间预算，验证选择机制翻转（Flip Selection）与守恒性（Conservation）。
5. 块内环重复判定（distinct records vs deduplicated cycles）。
6. 动态结论组装与数据翻转（随判据翻转，拒绝静态写死）。
7. 分母为 0 与样本极小退化判定（DEGENERATE）。
"""

import os
import json
import tempfile
import pytest

from tools.chain_census.t058_recordselection import (
    compute_sha256,
    validate_strict_block,
    validate_state_status,
    extract_source_constraints,
    analyze_tri_decisions_jsonl,
    assemble_dynamic_verdicts,
    simulate_block_record_selection,
)


def test_strict_non_bool_block():
    """测试严格非布尔整数校验：Python 中 True/False 是 int 子类，必须严格拒绝。"""
    # 合法正整数
    ok, reason = validate_strict_block(82781129)
    assert ok is True
    assert reason == "VALID_STRICT_INT"

    ok, reason = validate_strict_block(1)
    assert ok is True

    # 布尔值必须严格拒绝
    ok, reason = validate_strict_block(True)
    assert ok is False
    assert reason == "BOOLEAN_DISALLOWED"

    ok, reason = validate_strict_block(False)
    assert ok is False
    assert reason == "BOOLEAN_DISALLOWED"

    # 浮点数、字符串、负数、零必须严格拒绝
    ok, reason = validate_strict_block(82781129.0)
    assert ok is False
    assert "NON_INT_TYPE" in reason

    ok, reason = validate_strict_block("82781129")
    assert ok is False

    ok, reason = validate_strict_block(0)
    assert ok is False
    assert "NON_POSITIVE_INT" in reason

    ok, reason = validate_strict_block(-5)
    assert ok is False


def test_state_enum_and_gross_arithmetic_coherence():
    """测试状态枚举分类与毛利-净利算术连贯性。"""
    # 1. 合法 COMPLETE 记录，毛利 >= 净利
    rec_valid_comp = {
        "state_complete": True,
        "gross_raw": "1000000000000000",
        "gross_usd": 1.50,
        "net_usd": 1.10,
    }
    status, err = validate_state_status(rec_valid_comp)
    assert status == "COMPLETE"
    assert err is None

    # 2. 算术不连贯：net_usd 显著大于 gross_usd（负 gas 谬误）
    rec_bad_arith = {
        "state_complete": True,
        "gross_raw": "1000000000000000",
        "gross_usd": 1.00,
        "net_usd": 2.50,
    }
    status, err = validate_state_status(rec_bad_arith)
    assert status == "COMPLETE"
    assert err is not None
    assert "ARITHMETIC_INCOHERENT_NET_GT_GROSS" in err

    # 3. COMPLETE 但缺失利润字段 -> UNKNOWN
    rec_missing = {
        "state_complete": True,
        "gross_raw": "0",
        "gross_usd": None,
        "net_usd": None,
    }
    status, err = validate_state_status(rec_missing)
    assert status == "UNKNOWN"

    # 4. 合法 INCOMPLETE 记录，无利润字段
    rec_valid_incomp = {
        "state_complete": False,
        "gross_raw": "0",
        "gross_usd": None,
        "net_usd": None,
        "state_incomplete_reason": "MISSING_LOCAL_MARKET_REFERENCE",
    }
    status, err = validate_state_status(rec_valid_incomp)
    assert status == "INCOMPLETE"
    assert err is None

    # 5. INCOMPLETE 却携带了有效利润 -> 异常
    rec_bad_incomp = {
        "state_complete": False,
        "gross_raw": "0",
        "gross_usd": 10.0,
        "net_usd": 5.0,
    }
    status, err = validate_state_status(rec_bad_incomp)
    assert status == "INCOMPLETE"
    assert err == "PROFIT_PRESENT_IN_INCOMPLETE_STATE"

    # 6. 非布尔 state_complete -> UNKNOWN
    rec_invalid_type = {
        "state_complete": "true",
    }
    status, err = validate_state_status(rec_invalid_type)
    assert status == "UNKNOWN"


def test_source_constraints_extraction():
    """测试从 tri_runner.rs 提取源码常量与截断拓扑。"""
    real_source = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T028_engine_source/tri_runner.rs"
    if os.path.exists(real_source):
        c = extract_source_constraints(real_source)
        assert c["max_cycles_per_pool"] == 12
        assert c["max_records_per_block"] == 50
        assert c["time_budget_us"] == 2000
        assert c["top_k_graph_crossref"] == 3
        assert c["max_z_cycle_crossref"] == 3
        assert c["ordering_rule"] == "SORT_DESCENDING_BY_NET_USD_VALID_BEFORE_NONE"
        assert c["within_pool_dedup"] == "BTREESET_LEXICOGRAPHICAL_PER_POOL"
        assert c["across_pools_block_dedup"] == "NONE_APPEND_ALL_TOUCHED_POOLS"


def test_mutate_cap_flips_selection_and_conservation():
    """
    通过变异 max_records_per_block (Cap)，
    验证选择机制翻转与记录守恒性 (Conservation)。
    """
    candidates = [
        {"id": i, "net_usd": float(i * 0.1)} for i in range(20)
    ]

    # 情况 A: Cap = 50（无截断）
    res_cap50 = simulate_block_record_selection(
        candidates,
        time_budget_us=100000,
        max_records_per_block=50,
        eval_cost_per_cycle_us=10,
    )
    assert res_cap50["records_truncated"] == 0
    assert res_cap50["final_records_retained"] == 20
    # 守恒公式：入选 + 截断 == 评估总数
    assert res_cap50["final_records_retained"] + res_cap50["records_truncated"] == 20

    # 情况 B: 变异 Cap = 5（强烈截断，翻转选择）
    res_cap5 = simulate_block_record_selection(
        candidates,
        time_budget_us=100000,
        max_records_per_block=5,
        eval_cost_per_cycle_us=10,
    )
    assert res_cap5["records_truncated"] == 15
    assert res_cap5["final_records_retained"] == 5
    # 守恒公式仍然严格成立
    assert res_cap5["final_records_retained"] + res_cap5["records_truncated"] == 20
    # 验证排序机制：保留的是 net_usd 最高的前 5 名 (1.9, 1.8, 1.7, 1.6, 1.5)
    retained_nets = [round(r["net_usd"], 2) for r in res_cap5["retained_records"]]
    assert retained_nets == [1.9, 1.8, 1.7, 1.6, 1.5]


def test_mutate_timebudget_flips_cycle_evaluation():
    """
    通过变异 time_budget_us，
    验证时间超时对循环中断的翻转（Flip Deadline Abortion）。
    """
    candidates = [{"id": i, "net_usd": 1.0} for i in range(10)]
    eval_cost_us = 100

    # 情况 A: 预算充裕 2000us（全部 10 个评估完毕）
    res_ample = simulate_block_record_selection(
        candidates,
        time_budget_us=2000,
        max_records_per_block=50,
        eval_cost_per_cycle_us=eval_cost_us,
    )
    assert res_ample["budget_hit"] is False
    assert res_ample["final_records_retained"] == 10

    # 情况 B: 变异预算为极度紧俏 350us（仅能评估 4 个即超时中断）
    res_tight = simulate_block_record_selection(
        candidates,
        time_budget_us=350,
        max_records_per_block=50,
        eval_cost_per_cycle_us=eval_cost_us,
    )
    assert res_tight["budget_hit"] is True
    assert res_tight["final_records_retained"] == 4
    # 未被评估的 6 个候选直接被审查，从未进入排序或输出向量


def test_deduplication_within_block_distinction(tmp_path):
    """
    测试同一区块内相同环的多重触发判定：
    必须同时报告原始记录数与去重后唯一定位环数。
    """
    test_jsonl = tmp_path / "test_decisions.jsonl"
    rows = [
        # 区块 1000：同一环由不同池两次触发
        {
            "block": 1000,
            "state_complete": False,
            "cycle": {"pools": ["0x111", "0x222", "0x333"]},
            "gross_raw": "0",
            "gross_usd": None,
            "net_usd": None,
        },
        {
            "block": 1000,
            "state_complete": False,
            "cycle": {"pools": ["0x111", "0x222", "0x333"]},
            "gross_raw": "0",
            "gross_usd": None,
            "net_usd": None,
        },
        # 区块 1000：另一个不同环
        {
            "block": 1000,
            "state_complete": False,
            "cycle": {"pools": ["0x111", "0x444", "0x555"]},
            "gross_raw": "0",
            "gross_usd": None,
            "net_usd": None,
        },
    ]

    with open(test_jsonl, "w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")

    res = analyze_tri_decisions_jsonl(str(test_jsonl))
    assert res["total_rows"] == 3
    assert res["unique_blocks_with_decisions"] == 1
    assert res["unique_block_cycle_pairs"] == 2
    assert res["duplicate_cycle_rows_within_same_block"] == 1


def test_dynamic_verdict_flipping():
    """测试判据结论随数据翻转（随变量拼装，无静态写死句子）。"""
    # 模拟数据 A: 未达 Cap 50
    mock_report_below_cap = {
        "total_rows": 100,
        "strict_block_valid_rows": 100,
        "strict_block_invalid_rows": 0,
        "block_record_counts_distribution": {"max_records_per_block": 30},
        "records_at_cap_50_blocks": 0,
        "records_exceeding_cap_50_blocks": 0,
        "duplicate_cycle_rows_within_same_block": 5,
        "unique_block_cycle_pairs": 95,
        "counter_mapping": {
            "denom_cycles_enumerated": 120,
            "denom_decisions_produced": 100,
            "difference_enumerated_minus_produced": 20,
            "records_truncated_by_cap50": 0,
            "denom_budget_truncated_blocks": 10,
        },
        "gross_arithmetic_coherence": {
            "checked_complete_records": 10,
            "incoherent_records": 0,
        },
    }
    verdicts_a = assemble_dynamic_verdicts(mock_report_below_cap)
    assert any("低于 Cap 50 阈值" in s for s in verdicts_a)
    assert not any("达到或超过 Cap 50" in s for s in verdicts_a)

    # 模拟数据 B: 达到或超过 Cap 50（数据翻转）
    mock_report_at_cap = {
        "total_rows": 100,
        "strict_block_valid_rows": 100,
        "strict_block_invalid_rows": 0,
        "block_record_counts_distribution": {"max_records_per_block": 55},
        "records_at_cap_50_blocks": 2,
        "records_exceeding_cap_50_blocks": 3,
        "duplicate_cycle_rows_within_same_block": 0,
        "unique_block_cycle_pairs": 100,
        "counter_mapping": {},
        "gross_arithmetic_coherence": {},
    }
    verdicts_b = assemble_dynamic_verdicts(mock_report_at_cap)
    assert any("达到或超过 Cap 50" in s for s in verdicts_b)
    assert not any("低于 Cap 50 阈值" in s for s in verdicts_b)


def test_degenerate_detection():
    """测试退化检测（分母为 0 或 n=0 标定 DEGENERATE 并排除）。"""
    empty_report = {
        "total_rows": 0,
        "strict_block_valid_rows": 0,
        "strict_block_invalid_rows": 0,
    }
    v = assemble_dynamic_verdicts(empty_report)
    assert len(v) == 1
    assert "DEGENERATE" in v[0]
