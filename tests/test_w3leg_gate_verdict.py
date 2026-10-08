import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest
from tools.shadow.w3leg_gate_verdict import (
    evaluate_gate_records,
    build_verdict_report,
    GateVerdictInput,
    DEGENERATE_SAMPLE_THRESHOLD,
)


def test_gate_verdict_filters_ineligible_records():
    records = [
        # 1. 未知税率 -> 排除
        {"eligibility": {"is_eligible": False, "status_code": "UNKNOWN_FEE_OR_TAX"}},
        # 2. 未知 gas -> 排除
        {"eligibility": {"is_eligible": False, "status_code": "UNKNOWN_GAS"}},
        # 3. 分叉孤块 -> 排除
        {"eligibility": {"is_eligible": False, "status_code": "REORG_OR_FORK"}},
        # 4. Tick 不足 -> 排除
        {"eligibility": {"is_eligible": False, "status_code": "INSUFFICIENT_TICKS"}},
        # 5. 跨 Hash 混用 -> 排除
        {"eligibility": {"is_eligible": False, "status_code": "INCONSISTENT_BLOCK_HASH"}},
        # 6. 合格记录 1 (未成交)
        {
            "eligibility": {"is_eligible": True, "status_code": "ELIGIBLE"},
            "timing_ns": {"t_ws_receive_ns": 1000000, "t_candidate_emit_ns": 1050000},
            "qb1_outcome": {"simulated_fill_result": "LOST", "gross_profit": "0"},
        },
        # 7. 合格记录 2 (模拟成交)
        {
            "eligibility": {"is_eligible": True, "status_code": "ELIGIBLE"},
            "timing_ns": {"t_ws_receive_ns": 2000000, "t_candidate_emit_ns": 2060000},
            "qb1_outcome": {"simulated_fill_result": "WIN", "gross_profit": "50000000000000"},
        },
    ]

    report = evaluate_gate_records(records, duration_s=1800.0)
    raw = report["raw_counts"]

    assert raw["total_records"] == 7
    assert raw["rejected_unknown_tax"] == 1
    assert raw["rejected_unknown_gas"] == 1
    assert raw["rejected_reorg_fork"] == 1
    assert raw["rejected_insufficient_ticks"] == 1
    assert raw["rejected_inconsistent_hash"] == 1
    assert raw["eligible_count"] == 2
    assert raw["simulated_fills"] == 1
    assert raw["total_simulated_gross_profit"] == 50000000000000

    # 验证样本不足退化 (n=2 < 30)
    assert report["degeneracy"]["is_denominator_degenerate"] is True
    # 验证动态生成的句子中包含精确数值与差值，无死静态文本
    sentences_joined = " ".join(report["verdict_sentences"])
    assert "DEGENERATE" in sentences_joined
    assert "n=2 < 统计阈值 30" in sentences_joined


def test_zero_denominator_degeneracy():
    # 全部被排除导致分母为 0
    records = [
        {"eligibility": {"is_eligible": False, "status_code": "UNKNOWN_FEE_OR_TAX"}},
        {"eligibility": {"is_eligible": False, "status_code": "INCONSISTENT_BLOCK_HASH"}},
    ]

    report = evaluate_gate_records(records, duration_s=600.0)
    assert report["degeneracy"]["is_zero_denominator"] is True
    assert report["metrics"]["simulated_fill_rate"] is None
    sentences_joined = " ".join(report["verdict_sentences"])
    assert "成交率分母退化（DEGENERATE）：合格候选分母为 0" in sentences_joined


def test_sufficient_sample_verdict():
    # 构造 40 条记录：30 条合格 (10条成交, 20条未成交), 10 条不合格
    records = []
    for _ in range(10):
        records.append({"eligibility": {"is_eligible": False, "status_code": "UNKNOWN_GAS"}})
    for i in range(30):
        is_win = i < 10
        records.append({
            "eligibility": {"is_eligible": True, "status_code": "ELIGIBLE"},
            "timing_ns": {"t_ws_receive_ns": 1000000, "t_candidate_emit_ns": 1050000},
            "qb1_outcome": {
                "simulated_fill_result": "WIN" if is_win else "LOST",
                "gross_profit": "100" if is_win else "0",
            },
        })

    report = evaluate_gate_records(records, duration_s=3600.0)
    assert report["degeneracy"]["is_denominator_degenerate"] is False
    assert report["raw_counts"]["eligible_count"] == 30
    assert report["raw_counts"]["simulated_fills"] == 10
    assert pytest.approx(report["metrics"]["simulated_fill_rate"], 0.001) == (10 / 30)

    # 验证速率：30 / 1h = 30.0
    assert pytest.approx(report["metrics"]["candidates_per_hour"], 0.001) == 30.0

    # 验证句子包含实际差值
    sentences_joined = " ".join(report["verdict_sentences"])
    assert "实测成交率为 33.33%" in sentences_joined
    assert "达到或超过 差值 +13.33%" in sentences_joined
