import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest
from tools.shadow.w3leg_window_metrics import (
    WindowMetricsAnalyzer,
    build_markdown_report_fragment,
    DEGENERATE_SAMPLE_THRESHOLD,
)


def test_empty_records_degenerate(tmp_path):
    """边界 1: 空文件 / 0 样本导致 DEGENERATE，不除零，contract_fill_rate 为 UNKNOWN"""
    empty_file = tmp_path / "empty.jsonl"
    empty_file.write_text("", encoding="utf-8")

    analyzer = WindowMetricsAnalyzer(duration_s=600.0)
    lines = analyzer.ingest_jsonl_file(empty_file)
    assert lines == 0

    summary = analyzer.analyze()
    assert summary.status == "DEGENERATE"
    assert summary.is_duration_degenerate is False
    assert summary.effective_duration_seconds == 600.0
    assert summary.diagnostic_touched_count == 0
    assert summary.qualified_count == 0
    assert summary.valid_evaluated_count == 0
    assert summary.v2_math_qb1_profitable_rate is None
    assert summary.contract_fill_rate == "UNKNOWN"
    assert "3hop execution contract not implemented" in summary.contract_fill_reason

    # 验证动态生成的结论句包含 DEGENERATE 且无写死死文字
    verdict_text = " ".join(summary.verdict_sentences)
    assert "DEGENERATE" in verdict_text
    assert "有效评估样本量为 0" in verdict_text


def test_zero_duration_degenerate():
    """边界 1b: 有效时长 <= 0 导致时长退化 DEGENERATE"""
    analyzer = WindowMetricsAnalyzer(duration_s=100.0, gap_duration_s=120.0)
    summary = analyzer.analyze()
    assert summary.status == "DEGENERATE"
    assert summary.is_duration_degenerate is True
    assert summary.effective_duration_seconds == 0.0
    assert summary.diagnostic_touches_per_hour is None
    verdict_text = " ".join(summary.verdict_sentences)
    assert "有效公共时长退化（DEGENERATE）" in verdict_text


def test_mixed_candidates_late_drop_and_rates(tmp_path):
    """边界 2: 混合合格/不合格/Late Drop 样本，验证分流、Late Drop 剔除与去重"""
    records_file = tmp_path / "mixed.jsonl"
    
    # 模拟数据：
    # 2 个池触碰诊断 (纯 touch)
    # 3 个资质不合格 (TAX_STALE, FEE_UNPROVEN)
    # 5 个资质合格，其中 2 个 Late Drop, 3 个有效进入评估 (1 个盈利, 2 个亏损)
    data = [
        {"record_type": "diagnostic_touch", "timestamp_epoch_s": 1000.0, "block_number": 100, "route": ["p1", "p2", "p3"]},
        {"record_type": "diagnostic_touch", "timestamp_epoch_s": 1001.0, "block_number": 100, "route": ["p1", "p2", "p3"]},  # 重复
        {"record_type": "candidate_eval", "timestamp_epoch_s": 1002.0, "block_number": 101, "route": ["p2", "p3", "p4"],
         "eligibility": {"is_eligible": False, "status_code": "TAX_STALE"}},
        {"record_type": "candidate_eval", "timestamp_epoch_s": 1003.0, "block_number": 102, "route": ["p3", "p4", "p5"],
         "eligibility": {"is_eligible": False, "status_code": "FEE_UNPROVEN"}},
        # 合格但 Late Drop
        {"record_type": "candidate_eval", "timestamp_epoch_s": 1004.0, "block_number": 103, "route": ["p1", "p4", "p5"],
         "eligibility": {"is_eligible": True, "status_code": "ELIGIBLE"},
         "quote_status": "LATE_DROP",
         "v2_math_quote": {"is_profitable": True, "gross_profit_raw": 999999, "quote_token": "WETH"}},
        # 合格且通过比对判定为 Late Drop
        {"record_type": "candidate_eval", "timestamp_epoch_s": 1005.0, "block_number": 104, "route": ["p2", "p4", "p5"],
         "eligibility": {"is_eligible": True, "status_code": "ELIGIBLE"},
         "qb1_arrival_epoch_s": 1005.10, "quote_completed_epoch_s": 1005.15,
         "v2_math_quote": {"is_profitable": True, "gross_profit_raw": 888888, "quote_token": "WETH"}},
        # 合格有效 1: 盈利
        {"record_type": "candidate_eval", "timestamp_epoch_s": 1006.0, "block_number": 105, "route": ["p3", "p4", "p6"],
         "eligibility": {"is_eligible": True, "status_code": "ELIGIBLE"},
         "quote_status": "OK",
         "v2_math_quote": {"is_profitable": True, "gross_profit_raw": 50000000000000000, "quote_token": "WETH"}},
        # 合格有效 2: 不盈利
        {"record_type": "candidate_eval", "timestamp_epoch_s": 1007.0, "block_number": 106, "route": ["p4", "p5", "p6"],
         "eligibility": {"is_eligible": True, "status_code": "ELIGIBLE"},
         "quote_status": "OK",
         "v2_math_quote": {"is_profitable": False, "gross_profit_raw": 0, "quote_token": "WETH"}},
        # 合格有效 3: 不盈利
        {"record_type": "candidate_eval", "timestamp_epoch_s": 1008.0, "block_number": 107, "route": ["p5", "p6", "p7"],
         "eligibility": {"is_eligible": True, "status_code": "ELIGIBLE"},
         "quote_status": "OK",
         "v2_math_quote": {"is_profitable": False, "gross_profit_raw": 0, "quote_token": "WETH"}},
    ]
    with records_file.open("w", encoding="utf-8") as f:
        for r in data:
            f.write(json.dumps(r) + "\n")

    analyzer = WindowMetricsAnalyzer(duration_s=3600.0)
    analyzer.ingest_jsonl_file(records_file)
    summary = analyzer.analyze()

    assert summary.total_records_ingested == 9
    assert summary.diagnostic_touched_count == 9
    assert summary.qualified_count == 5
    assert summary.disqualified_count == 2
    assert summary.late_drop_count == 2
    assert summary.valid_evaluated_count == 3
    assert summary.v2_math_qb1_profitable_count == 1
    # 严格互斥：Late drop 的盈利不计入有效盈利
    assert summary.v2_math_qb1_profitable_rate == pytest.approx(1 / 3, 0.0001)

    # 合约成交率必须是 UNKNOWN
    assert summary.contract_fill_rate == "UNKNOWN"

    # 有效样本 n=3 < 30，属于低样本退化
    assert summary.degeneracy["is_valid_evaluated_low_sample"] is True
    assert summary.status == "DEGENERATE"
    verdict_text = " ".join(summary.verdict_sentences)
    assert "有效评估样本量偏小（DEGENERATE）" in verdict_text
    assert f"n=3 < 统计有效阈值 {DEGENERATE_SAMPLE_THRESHOLD}" in verdict_text


def test_raw_diagnostic_zero_qualified_reporting(tmp_path):
    """边界 3: 合格样本为 0 时输出 raw 池触碰/h，显式标明输入覆盖退化，不宣称市场无机会"""
    records_file = tmp_path / "raw_diag.jsonl"
    data = [
        {"record_type": "diagnostic_touch", "timestamp_epoch_s": 10.0, "block_number": 1, "cycle_id": "C1"},
        {"record_type": "diagnostic_touch", "timestamp_epoch_s": 20.0, "block_number": 2, "cycle_id": "C2"},
        {"record_type": "candidate_eval", "timestamp_epoch_s": 30.0, "block_number": 3, "cycle_id": "C1",
         "eligibility": {"is_eligible": False, "status_code": "REJECT_FACTORY_SOURCE_UNPROVEN"}},
    ]
    with records_file.open("w", encoding="utf-8") as f:
        for r in data:
            f.write(json.dumps(r) + "\n")

    analyzer = WindowMetricsAnalyzer(duration_s=1800.0)
    analyzer.ingest_jsonl_file(records_file)
    summary = analyzer.analyze()

    assert summary.diagnostic_touched_count == 3
    assert summary.diagnostic_touches_per_hour == pytest.approx(3 / 0.5, 0.01)  # 6.0/h
    assert summary.qualified_count == 0
    assert summary.qualified_per_hour == 0.0
    assert summary.status == "DEGENERATE"

    verdict_text = " ".join(summary.verdict_sentences)
    assert "QUALIFIED_CANDIDATES_ZERO_DEGENERATE" in verdict_text
    assert "不能据此宣称底层市场无三腿机会" in verdict_text


def test_pricing_source_and_usd_conversion():
    """边界 4: 无可信定价源时标明无法折算，有定价源时基于当前 rates 计算"""
    # Case A: 无定价源
    analyzer_no_price = WindowMetricsAnalyzer(duration_s=3600.0)
    analyzer_no_price.ingest_record({
        "record_type": "candidate_eval",
        "eligibility": {"is_eligible": True},
        "v2_math_quote": {"is_profitable": True, "gross_profit_raw": int(1e18), "quote_token": "WETH"},
    })
    summary_a = analyzer_no_price.analyze()
    assert summary_a.gross_profit_usd is None
    assert "无法折算USD，原因是无本次窗口实时pricing source" in summary_a.usd_conversion_note

    # Case B: 有定价源及对应 token rates
    analyzer_priced = WindowMetricsAnalyzer(
        duration_s=3600.0,
        usd_pricing_source="BINANCE_ORACLE_20261008_2100Z",
        token_usd_rates={"WETH": 2500.0},
    )
    analyzer_priced.ingest_record({
        "record_type": "candidate_eval",
        "eligibility": {"is_eligible": True},
        "v2_math_quote": {"is_profitable": True, "gross_profit_raw": int(2e18), "quote_token": "WETH"},
    })
    summary_b = analyzer_priced.analyze()
    assert summary_b.gross_profit_usd == 5000.0
    assert "基于定价源 BINANCE_ORACLE_20261008_2100Z 完成折算" in summary_b.usd_conversion_note


def test_anomalies_and_markdown_output():
    """边界 5: 异常态 (reorg, disconnect, missing terminal) 统计与 markdown 格式输出"""
    analyzer = WindowMetricsAnalyzer(duration_s=1000.0)
    analyzer.ingest_record({"record_type": "candidate_eval", "terminal_status": "REORG"})
    analyzer.ingest_record({"record_type": "candidate_eval", "terminal_status": "DISCONNECTED"})
    analyzer.ingest_record({"record_type": "candidate_eval", "terminal_status": "MISSING_TERMINAL"})
    analyzer.ingest_record({"record_type": "candidate_eval", "terminal_status": "NORMAL"})

    summary = analyzer.analyze()
    assert summary.reorg_count == 1
    assert summary.disconnect_count == 1
    assert summary.missing_terminal_count == 1
    assert summary.unclosed_ratio == 0.75

    md = build_markdown_report_fragment(summary)
    assert "- **Reorg 分叉数**: 1" in md
    assert "- **网络掉线数**: 1" in md
    assert "- **缺失终态样本数**: 1" in md
    assert "- **未闭合样本占比**: 0.750000" in md


def test_cli_execution_with_inputs_and_missing(tmp_path):
    """边界 6: CLI 命令行测试与 allow-missing-inputs 降级"""
    import subprocess
    
    script_path = str(ROOT / "tools" / "shadow" / "w3leg_window_metrics.py")
    out_json = tmp_path / "out.json"
    out_md = tmp_path / "out.md"

    # Case A: 缺失文件但带 --allow-missing-inputs
    res = subprocess.run(
        [
            sys.executable,
            script_path,
            "--input",
            str(tmp_path / "non_existent.jsonl"),
            "--output-json",
            str(out_json),
            "--output-markdown",
            str(out_md),
            "--allow-missing-inputs",
        ],
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0
    assert "ADAPTER_READY_INPUTS_MISSING" in res.stdout
    assert out_json.is_file()
    data = json.loads(out_json.read_text(encoding="utf-8"))
    assert data["status"] == "INPUTS_MISSING"
    assert data["inputs_present"] is False

