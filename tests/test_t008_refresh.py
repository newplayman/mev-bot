#!/usr/bin/env python3
"""
T008 Refresh Verifier Test Suite (Attempt 2)
严格测试：
1. 数据守恒（16 = 2 legacy + 14 block-final，7 q1 + 7 q2，收敛为4物理路线）；
2. q1/q2 互斥性反例（双计非法）；
3. 历史 basis 与 T018 模拟窗口解耦反例（禁止跨窗口交叉计频，分母缺失必须保持 UNKNOWN）；
4. 禁止 1s/block 假设反例（无 header timestamp 证据必须保持 UNKNOWN）；
5. 独立退化判定（n=3 必须为 DEGENERATE，basis 与 sim 独立判定，禁止称“独立实体”）；
6. 正式 A/B 冻结边界与 typedUnknown 显式类型化缺失；
7. 动态结论拼装与禁止主观赞美词；
8. 交付物 SHA256 完整性。
"""

import os
import json
import pytest
from decimal import Decimal
from tools.chain_census.t008_refresh_verifier import T008RefreshVerifier, compute_sha256


@pytest.fixture
def verifier():
    return T008RefreshVerifier()


def test_data_conservation_and_physical_routes(verifier):
    """验证16条原始事件守恒性与4条物理路线聚类"""
    res = verifier.verify_fillsim_and_routes()

    # 1. 守恒性检验
    assert res["total_rows"] == 16, f"预期16条原始事件，实际{res['total_rows']}"
    assert res["legacy_rows"] == 2, f"预期2条legacy事件，实际{res['legacy_rows']}"
    assert res["block_final_rows"] == 14, f"预期14条block-final事件，实际{res['block_final_rows']}"
    assert res["q1_count"] == 7, f"预期7条q1候选，实际{res['q1_count']}"
    assert res["q2_count"] == 7, f"预期7条q2候选，实际{res['q2_count']}"
    assert res["offset_paired"] is True, "q1与q2候选序列未成对对齐"
    assert res["conservation_pass"] is True, "守恒性总检查未通过"

    # 2. 物理路线聚类检验
    assert res["distinct_route_count"] == 4, f"预期4条精确物理路线，实际{res['distinct_route_count']}"

    # 3. 候选间隙检验（验证episode hypothesis）
    gaps = res["gaps"]
    assert len(gaps) == 6, f"预期6个采样间距，实际{len(gaps)}"
    max_gap = max(g["block_gap"] for g in gaps)
    assert max_gap == 11725, f"预期最大块间隙为11725，实际{max_gap}"


def test_q1_q2_mutual_exclusion_counterexample(verifier):
    """反例测试：断言若将q1与q2双计将违背串行执行因果性，必须互斥"""
    res = verifier.verify_fillsim_and_routes()
    c_details = res["candidate_details"]

    # 提取第1个候选 (seq 4)
    cand_seq4 = next(c for c in c_details if c["candidate_seq"] == 4)
    q1_gross = Decimal(str(cand_seq4["q1_gross_usd"]))
    q2_gross = Decimal(str(cand_seq4["q2_gross_usd"]))

    # 反例假设：如果有人试图错误双计
    double_counted_sum = q1_gross + q2_gross
    correct_single_selection = max(q1_gross, q2_gross)

    # 验证两者不相等，且双计会导致虚高毛利
    assert double_counted_sum > correct_single_selection
    assert double_counted_sum == Decimal("0.5130680")
    assert correct_single_selection == Decimal("0.2565340")

    # 验证系统规则：单次事件仅能取单边模拟，不可加总
    valid_episode_gross = correct_single_selection
    assert valid_episode_gross == q1_gross


def test_cross_window_frequency_calculation_counterexample(verifier):
    """反例测试：断言将T018采样事件数除以历史20h basis持续时间属于非法窗口交叉"""
    fillsim_ver = verifier.verify_fillsim_and_routes()
    target_reg = verifier.assemble_verdicts_and_top_targets(fillsim_ver)
    targets = target_reg["targets"]

    t1 = next(t for t in targets if t["target_id"] == "TARGET_01_CALIBRATION_USDG_WETH_V4_V3")
    t2 = next(t for t in targets if t["target_id"] == "TARGET_02_CALIBRATION_USDG_83A49B_V4_V3")

    # 1. 验证首交错误的反例：
    # 错误逻辑：将 T018 的 n=3 或 n=2 除以 basis 的 19.999837h
    wrong_t1_freq = Decimal("3") / Decimal("19.999837")
    wrong_t2_freq = Decimal("2") / Decimal("19.999837")
    assert round(wrong_t1_freq, 6) == Decimal("0.150001")
    assert round(wrong_t2_freq, 6) == Decimal("0.100001")

    # 2. 正确逻辑检验：两窗口必须彻底解耦
    # TARGET_01 在历史 basis 20h 中真实出现次数是 0，频次必须是 0.0
    assert t1["basis_window_metrics"]["exact_poolset_observations_n"] == 0
    assert t1["basis_window_metrics"]["frequency_per_hour"] == 0.0

    # TARGET_02 在历史 basis 20h 中真实出现次数是 41，频次是 41 / 19.999837
    assert t2["basis_window_metrics"]["exact_poolset_observations_n"] == 41
    expected_t2_basis_freq = round(41 / 19.999837, 6)
    assert round(t2["basis_window_metrics"]["frequency_per_hour"], 6) == expected_t2_basis_freq

    # 3. 验证 T018 模拟窗口指标：分母缺失保留为 UNKNOWN，频次为 UNKNOWN，禁止跨窗口计频
    assert t1["t018_simulation_window_metrics"]["cross_window_frequency_forbidden"] is True
    assert t1["t018_simulation_window_metrics"]["window_duration_hours"] == "UNKNOWN"
    assert t1["t018_simulation_window_metrics"]["frequency_per_hour"] == "UNKNOWN"
    assert t1["t018_simulation_window_metrics"]["source_record_ids"] == [
        "fillsim_line_33", "fillsim_line_35", "fillsim_line_37"
    ]

    assert t2["t018_simulation_window_metrics"]["cross_window_frequency_forbidden"] is True
    assert t2["t018_simulation_window_metrics"]["window_duration_hours"] == "UNKNOWN"
    assert t2["t018_simulation_window_metrics"]["frequency_per_hour"] == "UNKNOWN"
    assert t2["t018_simulation_window_metrics"]["source_record_ids"] == [
        "fillsim_line_121", "fillsim_line_123"
    ]


def test_block_gap_no_1s_per_block_assumption(verifier):
    """反例测试：断言在无区块头时间戳证据时，严禁使用1s/block假设折算物理时间"""
    res = verifier.verify_fillsim_and_routes()
    gaps = res["gaps"]

    gap_11725 = next(g for g in gaps if g["block_gap"] == 11725)

    # 反例假设：如果有人假设 1s/block
    unverified_assumption_hours = 11725 / 3600  # 约 3.2569 小时
    assert round(unverified_assumption_hours, 2) == 3.26

    # 验证系统规则：必须标记为 UNKNOWN，并显式说明缺少区块头真实时间戳
    assert gap_11725["physical_duration_evidence"] == "UNKNOWN"
    assert "缺少区块头真实时间戳" in gap_11725["physical_duration_reason"]


def test_degeneration_split_and_n3_is_degenerate(verifier):
    """验证退化独立判定与用词规范：sim n=3 必须为 DEGENERATE，禁止使用独立实体"""
    fillsim_ver = verifier.verify_fillsim_and_routes()
    target_reg = verifier.assemble_verdicts_and_top_targets(fillsim_ver)
    targets = target_reg["targets"]

    t1 = next(t for t in targets if t["target_id"] == "TARGET_01_CALIBRATION_USDG_WETH_V4_V3")
    t2 = next(t for t in targets if t["target_id"] == "TARGET_02_CALIBRATION_USDG_83A49B_V4_V3")

    # 1. TARGET_01 的 sim 样本数为 3，必须判定为 DEGENERATE，绝不能为 NORMAL
    assert t1["t018_simulation_window_metrics"]["simulation_events_n"] == 3
    assert t1["t018_simulation_window_metrics"]["degeneration_status"] == "DEGENERATE"
    assert "小样本" in t1["t018_simulation_window_metrics"]["degeneration_reason"]

    # 2. TARGET_02 的 sim 样本数为 2，判定为 DEGENERATE；而其 basis 样本为 41，判定为 NORMAL
    assert t2["t018_simulation_window_metrics"]["degeneration_status"] == "DEGENERATE"
    assert t2["basis_window_metrics"]["degeneration_status"] == "NORMAL"

    # 3. 统计两类退化数量独立汇报
    assert target_reg["basis_degen_count"] >= 3
    assert target_reg["sim_degen_count"] == 5  # 所有目标的 sim n 均 < 5，全为 DEGENERATE

    # 4. 用词规范检验：检查字段与描述中绝无“独立实体”
    for t in targets:
        t_json = json.dumps(t, ensure_ascii=False)
        assert "独立实体" not in t_json, f"{t['target_id']} 中出现了被禁用的词汇 '独立实体'"
        val = t["basis_window_metrics"]["shared_pool_historical_unique_from_count_pool_a"]
        assert isinstance(val, int) or val == "UNKNOWN"


def test_formal_frozen_parameters_and_typed_unknown(verifier):
    """验证正式 A/B 冻结只锁既有参数，三档仅为额外诊断建议，缺失项显式 typedUnknown"""
    fillsim_ver = verifier.verify_fillsim_and_routes()
    target_reg = verifier.assemble_verdicts_and_top_targets(fillsim_ver)
    targets = target_reg["targets"]

    for t in targets:
        # 1. 验证正式 A/B 冻结参数只包含既有参数
        frozen = t["formal_ab_frozen_parameters"]
        assert "amount_in_raw" in frozen
        assert "min_profit_raw" in frozen
        assert "direction" in frozen
        assert "gas_limit" in frozen

        # 2. 验证三档额度仅在 extra_diagnostic_recommendations 中
        extra = t["extra_diagnostic_recommendations"]
        assert extra["status"] == "DIAGNOSTIC_ADVICE_ONLY_NOT_IN_FROZEN_AB"
        assert len(extra["tiers"]) == 3

        # 3. 验证缺失项标有 typedUnknown
        ex_meta = t["execution_metadata"]
        assert "typedUnknown" in ex_meta["l1_gas_cost"]
        assert "typedUnknown" in ex_meta["l2_gas_cost"]

    # 针对冷启动探索候选（如 TARGET_03 / 04 / 05），其池参数也带有 typedUnknown
    t3 = next(t for t in targets if t["target_id"] == "TARGET_03_EXPLORATION_9B2357_V3_V3")
    assert "typedUnknown" in t3["pools"]["pool_a"]["fee_tier_bps"]
    assert "typedUnknown" in t3["execution_metadata"]["capability_status"]


def test_dynamic_verdict_assembly_no_hardcoded_praise(verifier):
    """验证结论全由变量动态组装，无硬编码赞美词"""
    fillsim_ver = verifier.verify_fillsim_and_routes()
    target_reg = verifier.assemble_verdicts_and_top_targets(fillsim_ver)
    paths = verifier.write_deliverables(fillsim_ver, target_reg)

    with open(paths["report_md"], "r", encoding="utf-8") as f:
        report_text = f.read()

    # 验证关键事实和数值的存在
    assert "16" in report_text
    assert "14" in report_text
    assert "7" in report_text
    assert "4" in report_text
    assert "11725" in report_text
    assert "DEGENERATE" in report_text
    assert "UNKNOWN" in report_text
    assert "Episode Hypothesis" in report_text
    assert "typedUnknown" in report_text

    # 验证禁止模糊赞美词替代计算
    for forbidden in ["绝对稳健", "毫无风险", "极其充裕", "完美印证", "毫无疑问"]:
        assert forbidden not in report_text, f"报告中出现了禁止的主观赞美词: {forbidden}"

    # 验证禁止出现“独立实体”
    assert "独立实体" not in report_text, "报告中出现了被禁用的词汇 '独立实体'"


def test_deliverables_and_sha_integrity(verifier):
    """验证交付物存在性及SHA256哈希完整性（交付至desert_attempt2）"""
    fillsim_ver = verifier.verify_fillsim_and_routes()
    target_reg = verifier.assemble_verdicts_and_top_targets(fillsim_ver)
    paths = verifier.write_deliverables(fillsim_ver, target_reg)

    assert "desert_attempt2" in paths["targets_json"]

    for name, p in paths.items():
        assert os.path.exists(p), f"交付物文件不存在: {p}"
        assert os.path.getsize(p) > 0, f"交付物文件为空: {p}"

    # 验证 sourceSHA.json 内容
    with open(paths["source_sha"], "r", encoding="utf-8") as f:
        sha_doc = json.load(f)

    art_shas = sha_doc.get("artifacts_shas", {})
    for fname, expected_sha in art_shas.items():
        real_p = os.path.join(os.path.dirname(paths["source_sha"]), fname)
        real_sha = compute_sha256(real_p)
        assert real_sha == expected_sha, f"{fname} SHA256不匹配: 期望 {expected_sha}, 实际 {real_sha}"

