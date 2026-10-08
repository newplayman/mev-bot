#!/usr/bin/env python3
"""
test_t058_recordselection.py

T058 源码记录选择机制与区块级审查账本单元测试集。
覆盖：
1. 严格非布尔整数区块与规范整数字段校验（typed false/bool/non-finite 拒绝）。
2. 类型化有限 USD 排序不等式 vs 底层原始现金恒等式检验（gross cash mismatch 1143/1144 模式复现与 missing inputs 判定）。
3. 完全有向环标识（pools + tokens + zero_for_one）提取、方向翻转测试（direction key flips）、malformed cycle UNKNOWN 判定。
4. 固化源码快照 tar 锚点提取（cycle.rs, graph.rs, tri_runner.rs）与源码外语义 UNKNOWN 检验。
5. 记录选择机制模拟（typed net 隔离、Cap 与时间预算变异翻转及守恒性）。
6. 动态判据组装（随数据翻转、无静态因果断言）与退化指标（DEGENERATE）处理。
"""

import os
import json
import math
import tempfile
import pytest

from tools.chain_census.t058_recordselection import (
    compute_sha256,
    validate_strict_block,
    validate_strict_canonical_int,
    validate_typed_finite_number,
    extract_exact_directed_cycle_key,
    validate_state_and_coherence,
    extract_source_constraints,
    analyze_tri_decisions_jsonl,
    assemble_dynamic_verdicts,
    simulate_block_record_selection,
)


def test_strict_non_bool_block_and_canonical_int():
    """测试严格非布尔整数校验：排除布尔值、浮点数、非法类型。"""
    # 1. 区块号校验
    ok, reason = validate_strict_block(82781129)
    assert ok is True
    assert reason == "VALID_STRICT_INT"

    # 布尔值必须严格拒绝（Python 中 isinstance(True, int) 为真，必须被拦截）
    ok, reason = validate_strict_block(True)
    assert ok is False
    assert reason == "BOOLEAN_DISALLOWED"

    ok, reason = validate_strict_block(False)
    assert ok is False
    assert reason == "BOOLEAN_DISALLOWED"

    # 非整数与非正数拒绝
    ok, _ = validate_strict_block(82781129.0)
    assert ok is False
    ok, _ = validate_strict_block("82781129")
    assert ok is False
    ok, _ = validate_strict_block(0)
    assert ok is False
    ok, _ = validate_strict_block(-1)
    assert ok is False

    # 2. 规范整数字段校验
    val, reason = validate_strict_canonical_int("22396033003993277")
    assert val == 22396033003993277
    assert reason == "VALID_INT_STR"

    val, reason = validate_strict_canonical_int("-1")
    assert val == -1

    # 规范整数拒绝布尔值与浮点数
    val, reason = validate_strict_canonical_int(True)
    assert val is None
    assert reason == "BOOLEAN_DISALLOWED"

    val, reason = validate_strict_canonical_int("123.45")
    assert val is None


def test_typed_finite_numbers_and_bool_rejection():
    """测试有限浮点数值校验：排除布尔值、NaN、Infinity。"""
    val, reason = validate_typed_finite_number(1.5)
    assert val == 1.5
    assert reason == "VALID_FINITE_NUMBER"

    val, reason = validate_typed_finite_number(True)
    assert val is None
    assert reason == "BOOLEAN_DISALLOWED"

    val, reason = validate_typed_finite_number(float("nan"))
    assert val is None
    assert reason == "NAN_VALUE"

    val, reason = validate_typed_finite_number(float("inf"))
    assert val is None
    assert reason == "INF_VALUE"


def test_gross_cash_mismatch_and_typed_usd_ordering():
    """
    测试区分 typed finite USD ordering inequality 与 raw cash identity：
    复现 1143/1144 模式：USD 排序满足 (gross_usd >= net_usd)，但现金恒等式脱节。
    """
    # 1. Mismatch Fixture（满足 USD 顺序，但 cash identity 严重不匹配）
    mismatch_rec = {
        "state_complete": True,
        "best_in": "5836692520541159",
        "legs_out": ["78117725216349883863", "29919235", "11639017645253695"],
        "gross_raw": "-1",  # 历史异常填 -1，但 computed diff = 11639017645253695 - 5836692520541159 = 5802325124712536
        "gross_usd": -2.5699e-15,
        "net_usd": -0.036627,
    }
    eval_res = validate_state_and_coherence(mismatch_rec)
    assert eval_res["state_enum"] == "COMPLETE"
    assert eval_res["usd_ordering_status"] == "COHERENT_GROSS_GE_NET"
    assert "MISMATCH" in eval_res["cash_identity_status"]
    assert eval_res["cash_identity_computed_diff"] == 5802325124712536
    assert eval_res["cash_identity_recorded_gross_raw"] == -1

    # 2. Match Fixture（完美满足现金恒等式）
    match_rec = {
        "state_complete": True,
        "best_in": "22393679397071569",
        "legs_out": ["73890134399325331", "57510797", "22396033003993277"],
        "gross_raw": "2353606921708",  # 22396033003993277 - 22393679397071569 = 2353606921708
        "gross_usd": 0.006043,
        "net_usd": -0.030683,
    }
    eval_res = validate_state_and_coherence(match_rec)
    assert eval_res["state_enum"] == "COMPLETE"
    assert eval_res["usd_ordering_status"] == "COHERENT_GROSS_GE_NET"
    assert eval_res["cash_identity_status"] == "MATCH"

    # 3. Missing Inputs Fixture
    missing_rec = {
        "state_complete": True,
        "best_in": None,
        "legs_out": ["100"],
        "gross_raw": "0",
        "gross_usd": 1.0,
        "net_usd": 0.5,
    }
    eval_res = validate_state_and_coherence(missing_rec)
    assert eval_res["state_enum"] == "COMPLETE"
    assert "UNKNOWN" in eval_res["cash_identity_status"]

    # 4. Typed False / Bool / NaN in USD -> UNKNOWN
    bad_usd_rec = {
        "state_complete": True,
        "best_in": "100",
        "legs_out": ["10", "20", "110"],
        "gross_raw": "10",
        "gross_usd": True,  # 布尔值禁止
        "net_usd": 0.5,
    }
    eval_res = validate_state_and_coherence(bad_usd_rec)
    assert eval_res["usd_ordering_status"] == "UNKNOWN_NON_FINITE_OR_MISSING"


def test_direction_key_flips_and_exact_directed_cycle():
    """
    测试完全有向环标识提取与方向翻转（Direction key flips）。
    如果 pools 相同，但 tokens 顺序或 zero_for_one 改变，必须是不同的 directed cycle！
    """
    pools = [
        "0x10cc6bd38112cac182db90b6a71d8bb5939526ba",
        "0x2f393b60ef0cfaf669af63284e5592dc3a657b73",
        "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
    ]
    tokens_forward = [
        "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
        "0x39dbed3a2bd333467115de45665cc57f813c4571",
        "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
    ]
    tokens_reverse = [
        "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
        "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        "0x39dbed3a2bd333467115de45665cc57f813c4571",
        "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
    ]
    zfo_forward = [True, True, False]
    zfo_reverse = [False, False, True]

    cycle_1 = {"pools": pools, "tokens": tokens_forward, "zero_for_one": zfo_forward}
    cycle_2 = {"pools": pools, "tokens": tokens_reverse, "zero_for_one": zfo_reverse}

    key_1, err_1 = extract_exact_directed_cycle_key(cycle_1)
    key_2, err_2 = extract_exact_directed_cycle_key(cycle_2)

    assert err_1 is None and err_2 is None
    assert key_1 != key_2  # 相同 pools 但方向相反，必须独立！

    # Malformed cycle 严格标记为 UNKNOWN，不伪造 synthetic unique
    bad_cycle = {"pools": pools[:2], "tokens": tokens_forward, "zero_for_one": zfo_forward}
    bad_key, bad_err = extract_exact_directed_cycle_key(bad_cycle)
    assert bad_key is None
    assert bad_err == "MALFORMED_CYCLE_POOLS_NOT_LEN_3"

    bad_zfo_cycle = {"pools": pools, "tokens": tokens_forward, "zero_for_one": [True, "True", False]}
    bad_key2, bad_err2 = extract_exact_directed_cycle_key(bad_zfo_cycle)
    assert bad_key2 is None
    assert bad_err2 == "MALFORMED_CYCLE_ZFO_NOT_STRICT_BOOL"


def test_source_anchors_and_outside_semantics_unknown():
    """测试源码锚点提取：验证 cycle.rs, graph.rs 与 tri_runner.rs，源码外语义标记 UNKNOWN。"""
    tar_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T051_build_inputs/source_snapshot.tar"
    tri_runner_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T028_engine_source/tri_runner.rs"

    constraints = extract_source_constraints(tri_runner_path, tar_path)

    anchors = constraints["exact_source_anchors"]
    defaults = constraints["runtime_configs_defaults"]

    # 验证 tri_runner 锚点
    assert defaults["max_cycles_per_pool"] == 12
    assert defaults["max_records_per_block"] == 50
    assert defaults["time_budget_us"] == 2000

    # 验证 cycle.rs 锚点
    if os.path.exists(tar_path):
        assert anchors["cycle_rs"]["sha256"] != "UNKNOWN"
        assert defaults["within_pool_dedup"] == "BTREESET_LEXICOGRAPHICAL_PER_POOL"
        assert defaults["top_k_graph_crossref"] == 3

    # 验证 record_all 语义不作臆测
    assert defaults["record_all_semantics"] == "OUTSIDE_SOURCE_UNKNOWN_NOT_IMPUTED"


def test_simulation_typed_net_and_flip_selection():
    """
    测试候选环选择模拟：
    1. Unknown / non-finite net_usd 必须隔离在末尾，不与有效 float 混排。
    2. 变异 Cap 与时间预算导致的选择翻转与守恒性。
    """
    candidates = [
        {"cycle_id": 1, "net_usd": 10.5},
        {"cycle_id": 2, "net_usd": None},
        {"cycle_id": 3, "net_usd": 25.0},
        {"cycle_id": 4, "net_usd": float("nan")},
        {"cycle_id": 5, "net_usd": 5.0},
    ]

    # Baseline: 充足时间预算与 Cap
    sim = simulate_block_record_selection(candidates, time_budget_us=1000, max_records_per_block=10, eval_cost_per_cycle_us=50)
    retained = sim["retained_records"]
    assert len(retained) == 5
    # 有效净利降序排在前: 25.0, 10.5, 5.0
    assert retained[0]["cycle_id"] == 3
    assert retained[1]["cycle_id"] == 1
    assert retained[2]["cycle_id"] == 5
    # 非有限数值隔离在后
    assert retained[3]["net_usd"] is None or math.isnan(retained[3]["net_usd"])
    assert retained[4]["net_usd"] is None or math.isnan(retained[4]["net_usd"])

    # 变异 Cap: 截断为 2
    sim_cap = simulate_block_record_selection(candidates, time_budget_us=1000, max_records_per_block=2, eval_cost_per_cycle_us=50)
    assert sim_cap["records_truncated"] == 3
    assert sim_cap["final_records_retained"] == 2
    # 仅保留 top 2 (25.0, 10.5)
    assert [r["cycle_id"] for r in sim_cap["retained_records"]] == [3, 1]

    # 变异时间预算: 只能评估 2 笔 (100us / 50us = 2 笔，第三笔超时)
    sim_budget = simulate_block_record_selection(candidates, time_budget_us=100, max_records_per_block=10, eval_cost_per_cycle_us=50)
    assert sim_budget["budget_hit"] is True
    assert sim_budget["final_records_retained"] == 2


def test_dynamic_verdicts_and_degenerate_handling():
    """测试判据组装：随数据翻转，无硬编码因果断言，退化样本显式标 DEGENERATE。"""
    # 1. 退化样本（0 行记录）
    empty_report = {
        "total_rows": 0,
        "strict_block_valid_rows": 0,
        "strict_block_invalid_rows": 0,
        "degenerate_flags": ["DEGENERATE_BLOCK_COUNTS_N_IS_ZERO"],
    }
    verdicts = assemble_dynamic_verdicts(empty_report)
    assert any("DEGENERATE" in v for v in verdicts)

    # 2. 正常报告数据翻转测试
    sample_report = {
        "total_rows": 10,
        "strict_block_valid_rows": 10,
        "strict_block_invalid_rows": 0,
        "max_records_per_block": 55,  # 超过 50
        "blocks_at_cap_50": 2,
        "unique_block_exactdirectedcycle": 8,
        "extra_same_blockcycle_rows": 2,
        "unique_block_cycle_trigger": 10,
        "extra_same_block_cycle_trigger_rows": 0,
        "typed_finite_usd_ordering": {"checked_records": 5, "coherent_gross_ge_net": 5, "incoherent_net_gt_gross": 0},
        "raw_cash_identity": {"checked_records": 5, "matches": 0, "mismatches": 5},
        "counter_mapping": {
            "cycles_enumerated": 100,
            "total_decisions_produced": 80,
            "counter_difference_enum_minus_prod": 20,
            "tri_blocks_metric": 10,
            "recorded_blocks_in_ledger": 8,
            "blocks_difference_metric_minus_ledger": 2,
            "budget_truncated_blocks": 3,
            "budget_hit_percent_tri_blocks": 30.0,
        },
    }
    v_list = assemble_dynamic_verdicts(sample_report)
    # 验证结论随 max_records=55 翻转为达到或超过 Cap 50
    assert any("达到或超过 Cap 50" in s for s in v_list)
    assert any("不匹配记录=5" in s for s in v_list)
    assert any("移除所有直接因果归因声明" in s for s in v_list)
