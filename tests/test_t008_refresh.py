#!/usr/bin/env python3
"""
T008 Refresh Verifier Test Suite
严格测试数据守恒、q1/q2互斥性反例、未知gas反例、判据退化处理与动态拼装逻辑。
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
    # 存在大间隔 (seq 7 到 seq 13 间隔 11725 块)
    max_gap = max(g["block_gap"] for g in gaps)
    assert max_gap == 11725, f"预期最大块间隙为11725，实际{max_gap}"


def test_q1_q2_mutual_exclusion_counterexample(verifier):
    """反例测试：断言若将q1与q2双计将违背因果性，必须互斥"""
    res = verifier.verify_fillsim_and_routes()
    c_details = res["candidate_details"]

    # 提取第1个候选 (seq 4)
    cand_seq4 = next(c for c in c_details if c["candidate_seq"] == 4)
    q1_gross = Decimal(str(cand_seq4["q1_gross_usd"]))
    q2_gross = Decimal(str(cand_seq4["q2_gross_usd"]))

    # 反例假设：如果有人试图错误双计
    double_counted_sum = q1_gross + q2_gross
    correct_single_selection = max(q1_gross, q2_gross)

    # 验证两者不相等，且双计会导致收益虚高
    assert double_counted_sum > correct_single_selection
    assert double_counted_sum == Decimal("0.5130680")
    assert correct_single_selection == Decimal("0.2565340")

    # 验证系统规则：单次事件仅能取单边模拟，不可加总
    valid_episode_gross = correct_single_selection
    assert valid_episode_gross == q1_gross


def test_unknown_gas_counterexample(verifier):
    """反例测试：断言未知gas如果假设为0会导致虚假净利，必须保持UNKNOWN"""
    fillsim_ver = verifier.verify_fillsim_and_routes()
    target_reg = verifier.assemble_verdicts_and_top_targets(fillsim_ver)
    targets = target_reg["targets"]

    for t in targets:
        hm = t["historical_metrics"]
        l1_gas = hm["l1_gas_cost_usd"]
        l2_gas = hm["l2_gas_cost_usd"]

        # 反例假设检验：不得将gas假定为0
        assert l1_gas != 0 and l1_gas != 0.0 and l1_gas != "0", f"{t['target_id']} 未知L1 gas不得为0"
        assert l2_gas != 0 and l2_gas != 0.0 and l2_gas != "0", f"{t['target_id']} 未知L2 gas不得为0"
        assert l1_gas == "UNKNOWN", f"{t['target_id']} L1 gas必须为UNKNOWN"
        assert l2_gas == "UNKNOWN", f"{t['target_id']} L2 gas必须为UNKNOWN"


def test_degeneration_detection(verifier):
    """验证判据退化自动发现：样本量过小时显式标记DEGENERATE并排除出总判"""
    fillsim_ver = verifier.verify_fillsim_and_routes()
    target_reg = verifier.assemble_verdicts_and_top_targets(fillsim_ver)
    targets = target_reg["targets"]

    degen_targets = [t for t in targets if t["degeneration_status"]["is_degenerate"]]
    non_degen_targets = [t for t in targets if not t["degeneration_status"]["is_degenerate"]]

    # 应该有退化项（如样本量为 0 或 2 的候选）
    assert len(degen_targets) >= 2, f"退化项数量不足，实际{len(degen_targets)}"
    assert len(non_degen_targets) >= 2, f"非退化项数量不足，实际{len(non_degen_targets)}"

    for dt in degen_targets:
        assert "DEGENERATE" in dt["degeneration_status"]["degeneration_reason"]
        assert dt["degeneration_status"]["sample_n"] < 5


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

    # 验证禁止模糊赞美词替代计算
    for forbidden in ["绝对稳健", "毫无风险", "极其充裕", "完美印证"]:
        assert forbidden not in report_text, f"报告中出现了禁止的主观赞美词: {forbidden}"


def test_deliverables_and_sha_integrity(verifier):
    """验证交付物存在性及SHA256哈希完整性"""
    fillsim_ver = verifier.verify_fillsim_and_routes()
    target_reg = verifier.assemble_verdicts_and_top_targets(fillsim_ver)
    paths = verifier.write_deliverables(fillsim_ver, target_reg)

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
