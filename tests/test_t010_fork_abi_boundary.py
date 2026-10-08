"""
tests/test_t010_fork_abi_boundary.py

单元测试与反例测试集：
- 覆盖真实三池 slot0 7-words 边界与超限差值计算
- 覆盖标准 ABI 拒绝与非 uint8 字段证据
- 覆盖变体（Variant）在无 source 情况下必须判定为 UNPROVEN 且不得猜测 uint32
- 覆盖合成/反例测试（标准 uint8 合规池 vs 溢出池 vs source 认证池）
- 覆盖执行器 2-leg / 3-leg 边界与 callback selector 证据
- 覆盖退化（Degeneracy）判定与差值计算
- 确保所有结论句子均由变量动态组装并能随数据翻转
"""

import os
import pytest
from tools.chain_census.t010_fork_abi_boundary import (
    decode_slot0_words,
    evaluate_slot0_abi,
    analyze_pool_bytecode_callbacks,
    perform_census_and_boundary_evaluation,
    generate_markdown_report,
    UINT8_MAX,
    DEGENERATE_SAMPLE_N_THRESHOLD,
)


def test_standard_slot0_compliance_synthetic():
    """反例测试：标准 Uniswap V3 slot0（word[5] <= 255）应被标准 ABI 接受"""
    words = [
        {"word_index": 0, "uint_val": 1000, "int_val": 1000},
        {"word_index": 1, "uint_val": 100, "int_val": 100},
        {"word_index": 2, "uint_val": 0, "int_val": 0},
        {"word_index": 3, "uint_val": 1, "int_val": 1},
        {"word_index": 4, "uint_val": 1, "int_val": 1},
        {"word_index": 5, "uint_val": 8, "int_val": 8},  # 8 <= 255
        {"word_index": 6, "uint_val": 1, "int_val": 1},
    ]
    eval_res = evaluate_slot0_abi(words, has_verified_source=True, verified_type_word5="uint8")

    assert eval_res["is_standard_abi_compatible"] is True
    assert eval_res["words_count_match"] is True
    assert eval_res["word5_is_uint8"] is True
    assert eval_res["word5_uint8_excess_diff"] == 0
    assert "STANDARD_ABI_COMPATIBLE" in eval_res["abi_verdict"]
    assert eval_res["variant_status"] == "NOT_VARIANT: value fits standard uint8"


def test_overflow_fee_slot_rejected_by_standard_abi():
    """真实数据/溢出测试：word[5] = 50000 超出 uint8 上限 255，超额 49745"""
    words = [
        {"word_index": 0, "uint_val": 32882960272612668427101938736082051, "int_val": 32882960272612668427101938736082051},
        {"word_index": 1, "uint_val": 258735, "int_val": 258735},
        {"word_index": 2, "uint_val": 0, "int_val": 0},
        {"word_index": 3, "uint_val": 1, "int_val": 1},
        {"word_index": 4, "uint_val": 1, "int_val": 1},
        {"word_index": 5, "uint_val": 50000, "int_val": 50000},
        {"word_index": 6, "uint_val": 1, "int_val": 1},
    ]
    eval_res = evaluate_slot0_abi(words, has_verified_source=False, verified_type_word5=None)

    assert eval_res["is_standard_abi_compatible"] is False
    assert eval_res["word5_is_uint8"] is False
    assert eval_res["word5_uint8_excess_diff"] == 50000 - UINT8_MAX
    assert eval_res["word5_uint8_excess_diff"] == 49745
    assert "STANDARD_ABI_REJECTED" in eval_res["abi_verdict"]
    assert "49745" in eval_res["abi_verdict"]
    assert "ABI_VARIANT_UNPROVEN_NEEDS_SOURCE" in eval_res["variant_status"]
    # 规则：没有 source 不猜 uint32
    assert "uint32" not in eval_res["variant_status"]


def test_variant_certified_only_when_source_validated():
    """变体认证测试：仅当存在 verified source 时才能认证 variant"""
    words = [
        {"word_index": 0, "uint_val": 1000, "int_val": 1000},
        {"word_index": 1, "uint_val": 100, "int_val": 100},
        {"word_index": 2, "uint_val": 0, "int_val": 0},
        {"word_index": 3, "uint_val": 1, "int_val": 1},
        {"word_index": 4, "uint_val": 1, "int_val": 1},
        {"word_index": 5, "uint_val": 50000, "int_val": 50000},
        {"word_index": 6, "uint_val": 1, "int_val": 1},
    ]
    # 无 source 时为 unproven
    unproven = evaluate_slot0_abi(words, has_verified_source=False, verified_type_word5=None)
    assert "ABI_VARIANT_UNPROVEN_NEEDS_SOURCE" in unproven["variant_status"]

    # 有 source 且证明为 uint24
    certified = evaluate_slot0_abi(words, has_verified_source=True, verified_type_word5="uint24")
    assert "VARIANT_SOURCE_CERTIFIED: source_type=uint24" in certified["variant_status"]


def test_word_count_mismatch_rejection():
    """反例测试：word 数量不足 7 或超过 7 时标准 ABI 拒绝并计算差值"""
    words_6 = [{"word_index": i, "uint_val": 1, "int_val": 1} for i in range(6)]
    eval_6 = evaluate_slot0_abi(words_6)
    assert eval_6["words_count_match"] is False
    assert eval_6["words_count_diff"] == -1
    assert "diff=-1" in eval_6["abi_verdict"]

    words_8 = [{"word_index": i, "uint_val": 1, "int_val": 1} for i in range(8)]
    eval_8 = evaluate_slot0_abi(words_8)
    assert eval_8["words_count_match"] is False
    assert eval_8["words_count_diff"] == 1
    assert "diff=1" in eval_8["abi_verdict"]


def test_bytecode_callback_detection():
    """字节码回调选择器审计测试"""
    # 包含 uniswapV3SwapCallback (fa461e33) 与 uint24 mask (62ffffff)
    mock_bytecode = "608060405263fa461e3360e01b62ffffff60a0"
    res = analyze_pool_bytecode_callbacks(mock_bytecode)

    assert res["callbacks"]["uniswapV3SwapCallback(int256,int256,bytes)"]["present_in_bytecode"] is True
    assert res["callbacks"]["ramsesV3SwapCallback(int256,int256,bytes)"]["present_in_bytecode"] is False
    assert res["callbacks"]["ramsesSwapCallback(int256,int256,bytes)"]["present_in_bytecode"] is False
    assert res["has_uint24_mask_in_slot0"] is True
    assert res["invoked_callback_summary"] == "uniswapV3SwapCallback(0xfa461e33)"


def test_degeneracy_detection():
    """判据退化检测：n < 3 触发退化标记，n >= 3 不触发"""
    census_root = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census"
    result = perform_census_and_boundary_evaluation(census_root)

    deg = result["degeneracy_audit"]
    assert deg["n_sample"] == 2
    assert deg["threshold"] == 3
    assert deg["is_degenerate"] is True
    assert deg["degeneracy_diff"] == 1
    assert "DEGENERATE" in deg["degeneracy_reason"]
    assert "diff=1" in deg["degeneracy_reason"]


def test_real_tri_pools_full_evaluation():
    """端到端核验：真实三池全部拒绝标准 ABI 且变体未证实"""
    census_root = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census"
    result = perform_census_and_boundary_evaluation(census_root)

    assert len(result["real_pools_evaluations"]) == 3
    summary = result["overall_summary"]
    assert summary["real_pools_count"] == 3
    assert summary["real_standard_abi_rejected_count"] == 3
    assert summary["real_abi_variant_unproven_count"] == 3
    assert result["ramses_source_audit"]["source_status"] == "UNKNOWN"

    # 执行器缺失 3-leg 调度选择器
    eng = result["engine_boundary"]
    assert eng["tri_runner_quote_capable"] is True
    assert eng["executor_legs_supported"] == 2
    assert eng["executor_missing_3leg"] is True

    # 全局裁决拼装断言
    verdict = summary["overall_verdict"]
    assert "GLOBAL_DECISION_NEGATIVE" in verdict
    assert "standard_abi_rejected=3/3" in verdict
    assert "variant_unproven=3/3" in verdict
    assert "ramses_source=UNKNOWN" in verdict


def test_markdown_report_generation():
    """报告生成测试：确保 Markdown 报告包含真实表与合成表，且无语法错误"""
    census_root = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census"
    result = perform_census_and_boundary_evaluation(census_root)
    md = generate_markdown_report(result)

    assert "## 1. 来源清单与文件哈希" in md
    assert "## 2. 真实三池 slot0 证据动态计算（Real Pools Table）" in md
    assert "## 3. 合成/反例对照表（Synthetic / Counterfactual Table）" in md
    assert "## 4. 静态执行边界与 Callback 审计" in md
    assert "## 5. 判据退化检测（Degeneracy Check）" in md
    assert "## 6. 全局总裁决（Global Verdict）" in md
    assert "GLOBAL_DECISION_NEGATIVE" in md
