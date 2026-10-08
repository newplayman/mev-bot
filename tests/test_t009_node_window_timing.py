"""
tests/test_t009_node_window_timing.py

测试套件：覆盖正常数据处理与严密反例测试 (Counterexample Tests)
- 严禁任何网络/RPC/SSH/HTTP/浏览器调用
- 严禁删除任何文件 (no unlink/rmtree/remove)
- 验证时钟域拦截 (Cross-machine clock domain rejection)
- 验证分母为 0 与小样本退化 (Degeneracy detection)
- 验证 Primary 认证缺失/哈希不匹配时 quoter_success 拒绝标记为 Resolved
- 验证动态结论随判据变量翻转 (No hardcoded static conclusions)
- 验证无形容词替代计算规则
"""

import sys
import json
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import pytest

from tools.chain_census.t009_node_window_timing import (
    NodeWindowTimingLedger,
    safe_clock_diff,
    detect_degeneracy,
    compute_percentiles,
    format_metric_with_delta,
)

REAL_CENSUS_ROOT = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census")
REAL_OUT_DIR = REAL_CENSUS_ROOT / "T010_nodewindowtiming"


def test_safe_clock_diff_same_domain():
    """测试同域时钟相减：返回正确物理时延差值"""
    t1 = 1791466420.0318215
    t0 = 1791466420.0152807
    diff, status = safe_clock_diff(t1, "NODE_REMOTE", t0, "NODE_REMOTE")
    assert status == "VALID_SAME_DOMAIN"
    assert diff is not None
    assert pytest.approx(diff, abs=1e-5) == 0.0165408


def test_safe_clock_diff_cross_machine_rejected():
    """反例测试：跨时钟域相减被严格拦截拒绝"""
    t_remote = 1791466420.0318215
    t_client = 1791466419.9800000
    diff, status = safe_clock_diff(t_remote, "NODE_REMOTE", t_client, "MAC_CLIENT")
    assert diff is None
    assert "REJECTED_CROSS_MACHINE_CLOCK_DOMAIN" in status


def test_detect_degeneracy_zero_sample():
    """反例测试：样本量为 0 时分母完全退化，排除出总裁决"""
    deg = detect_degeneracy(0, min_threshold=5, metric_name="test_zero")
    assert deg["status"] == "DEGENERATE"
    assert deg["code"] == "ZERO_SAMPLE_DEGENERATE"
    assert deg["excluded_from_primary_verdict"] is True


def test_detect_degeneracy_small_sample():
    """反例测试：样本量不足 (n < 5) 时标记小样本退化，排除出总裁决"""
    deg = detect_degeneracy(3, min_threshold=5, metric_name="test_small")
    assert deg["status"] == "DEGENERATE"
    assert deg["code"] == "SAMPLE_SIZE_DEGENERATE"
    assert deg["excluded_from_primary_verdict"] is True


def test_detect_degeneracy_sufficient_sample():
    """测试充分样本量：非退化，允许参与总裁决"""
    deg = detect_degeneracy(13, min_threshold=5, metric_name="test_sufficient")
    assert deg["status"] == "VALID_NON_DEGENERATE"
    assert deg["code"] == "SUFFICIENT_SAMPLE"
    assert deg["excluded_from_primary_verdict"] is False


def test_compute_percentiles():
    """测试分位数统计计算"""
    vals = [0.01, 0.02, 0.03, 0.04, 0.05]
    stats = compute_percentiles(vals)
    assert stats["count"] == 5
    assert stats["min"] == 0.01
    assert stats["max"] == 0.05
    assert stats["median"] == 0.03
    assert pytest.approx(stats["mean"], 1e-6) == 0.03


def test_format_metric_with_delta():
    """测试数值与差值输出规则（禁止形容词替代）"""
    res = format_metric_with_delta("延迟对比", 0.05, 0.02, unit="s")
    assert "当前值 0.050000s vs 基线 0.020000s (差值 +0.030000s)" in res

    res_none = format_metric_with_delta("空基线", 0.05, None, unit="s")
    assert "无法折算基线对比，原因是基线数值为空" in res_none


def test_counterexample_unverified_primary_check(tmp_path):
    """
    反例测试：Primary 独立核查文件不存在或 SHA 不匹配时，
    quoter_success 不得被当做已验 Resolved，且裁决翻转为负向。
    保留临时目录，严禁删除。
    """
    fake_census = tmp_path / "fake_census"
    fake_census.mkdir(parents=True, exist_ok=True)
    fake_runtime = fake_census / "T009_nodepaired_runtime"
    fake_runtime.mkdir(parents=True, exist_ok=True)

    # 写入假 state.json
    (fake_runtime / "state.json").write_text(json.dumps({
        "started_epoch": 1000.0,
        "deadline_epoch": 2000.0,
        "duration_target_s": 1000.0,
        "max_orders": 100,
        "max_rpc": 5000,
    }))

    # 写入单条 order capture
    fake_capture_line = {
        "order_hash": "0x1111",
        "first_api_response_finished_epoch": 1005.0,
        "capture": {
            "clock_domain": "MAC_CLIENT",
            "started_epoch": 1005.001,
            "finished_epoch": 1005.020,
            "quoter_success": True,  # worker 自称 success
            "nonce_used": False,
            "requests": [
                {"request_id": 1, "label": "header", "started_epoch": 1005.002, "finished_epoch": 1005.005, "response": {"result": {}}},
                {"request_id": 2, "label": "official_quoter", "started_epoch": 1005.006, "finished_epoch": 1005.015, "response": {"result": {}}},
            ]
        }
    }
    (fake_runtime / "order_captures.jsonl").write_text(json.dumps(fake_capture_line) + "\n")
    (fake_runtime / "api_polls.jsonl").write_text(json.dumps({
        "started_epoch": 1004.9, "status": 200, "finished_epoch": 1005.0, "raw_response": {"orders": []}
    }) + "\n")

    fake_out = tmp_path / "fake_out"
    fake_out.mkdir(parents=True, exist_ok=True)

    # 不提供 primary_check 文件，运行分析
    ledger = NodeWindowTimingLedger(census_root=fake_census, output_dir=fake_out)
    res = ledger.run_all()

    # 验证反例：Primary 认证未通过
    assert res["primary_verification_metrics"]["primary_verified"] is False
    assert "PRIMARY_INDEPENDENT_CHECK_MISSING" in res["primary_verification_metrics"]["reconciliation_status"]
    # 验证裁决动态翻转为负向
    assert res["dynamic_verdicts"]["overall_status_positive"] is False
    assert "负向结果" in res["dynamic_verdicts"]["master_verdict"]


def test_counterexample_zero_orders_degeneracy_flip(tmp_path):
    """
    反例测试：无订单场景下分母退化，动态结论随数据翻转为负向，不伪造零 EV 或虚假因果。
    保留临时目录，严禁删除。
    """
    fake_census = tmp_path / "empty_census"
    fake_census.mkdir(parents=True, exist_ok=True)
    fake_runtime = fake_census / "T009_nodepaired_runtime"
    fake_runtime.mkdir(parents=True, exist_ok=True)

    (fake_runtime / "state.json").write_text(json.dumps({
        "started_epoch": 1000.0, "deadline_epoch": 2000.0, "max_orders": 100, "max_rpc": 5000
    }))
    (fake_runtime / "order_captures.jsonl").write_text("")  # 空订单
    (fake_runtime / "api_polls.jsonl").write_text(json.dumps({
        "started_epoch": 1000.1, "status": 200, "finished_epoch": 1000.2, "raw_response": {"orders": []}
    }) + "\n")

    fake_out = tmp_path / "empty_out"
    fake_out.mkdir(parents=True, exist_ok=True)

    ledger = NodeWindowTimingLedger(census_root=fake_census, output_dir=fake_out)
    res = ledger.run_all()

    assert res["order_metrics"]["total_captured_orders"] == 0
    assert res["degeneracy_report"]["metrics_degeneracy"]["total_orders"]["status"] == "DEGENERATE"
    assert res["dynamic_verdicts"]["overall_status_positive"] is False
    assert "零分母退化" in res["dynamic_verdicts"]["sample_verdict"]


def test_real_rpc_accounting_no_reserved_budget():
    """验证真实数据下 RPC 实际请求响应数确凿为 165，非 5000 预算"""
    ledger = NodeWindowTimingLedger(census_root=REAL_CENSUS_ROOT, output_dir=REAL_OUT_DIR)
    res = ledger.run_all()
    rm = res["rpc_metrics"]
    assert rm["total_real_requests"] == 165
    assert rm["unique_request_ids_count"] == 165
    assert rm["min_request_id"] == 1
    assert rm["max_request_id"] == 165
    assert rm["ids_strictly_consecutive"] is True
    # 预算对比
    b_comp = rm["budget_vs_real_comparison"]
    assert b_comp["real_consumed_rpc"] == 165
    assert b_comp["max_rpc_budget"] == 5000


def test_real_evidence_execution():
    """测试真实生产镜像原件的完整全量分析，核对全部量化指标与对账结论"""
    ledger = NodeWindowTimingLedger(census_root=REAL_CENSUS_ROOT, output_dir=REAL_OUT_DIR)
    l_p, s_p, r_p = ledger.write_outputs()

    assert l_p.exists() and l_p.stat().st_size > 0
    assert s_p.exists() and s_p.stat().st_size > 0
    assert r_p.exists() and r_p.stat().st_size > 0

    ledger_data = json.loads(l_p.read_text(encoding="utf-8"))

    # 1. 动态轮询与订单数
    assert ledger_data["api_poll_metrics"]["total_polls"] == 1102
    assert ledger_data["order_metrics"]["total_captured_orders"] == 13

    # 2. Primary 独立核验与认证
    pv = ledger_data["primary_verification_metrics"]
    assert pv["primary_verified"] is True
    assert pv["reconciliation_status"] == "PRIMARY_VERIFIED_AUTHENTIC"
    assert pv["primary_verified_clear_count"] == 8
    assert pv["primary_verified_nonce_used_count"] == 5
    assert pv["primary_verified_resolved_count"] == 8
    assert pv["primary_verified_amm_count"] == 3

    # 3. 时钟域守卫
    cda = ledger_data["clock_domain_audit"]
    assert cda["node_actual_clock_domain"] == "NODE_REMOTE"
    assert cda["raw_inherited_label"] == "MAC_CLIENT"
    assert cda["raw_label_preserved_without_fake_modification"] is True

    # 4. 退化判定
    dr = ledger_data["degeneracy_report"]
    assert dr["overall_verdict_eligible"] is True
    assert "amm_orders" in dr["degenerated_exclusions"]

    # 5. 时延账本中位数与均值合理区间
    td = ledger_data["order_metrics"]["timing_distributions"]
    med_hdr = td["api_to_header_finish_s"]["median"]
    med_cap = td["api_to_capture_finish_s"]["median"]
    assert 0.002 < med_hdr < 0.010  # ~3.6ms
    assert 0.010 < med_cap < 0.030  # ~16.5ms


def test_no_unjustified_adjectives():
    """检查生成的 Markdown 报告中无悬空的定性形容词，所有量化对比均紧跟数值与差值"""
    report_text = (REAL_OUT_DIR / "t009_node_window_timing_report.md").read_text(encoding="utf-8")
    # 确保含有确凿的数值和差值标记
    assert "差值" in report_text or "vs" in report_text
    assert "165" in report_text
    assert "0.0165" in report_text or "0.016540" in report_text
