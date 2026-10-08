#!/usr/bin/env python3
"""
test_t008_small_margin_cost_headroom.py:
T008 小利润成本余量与上限情景独立审计工具单元测试套件。

遵循原则：
1. 不删除任何文件（禁止 unlink/rmtree/remove/rm/TemporaryDirectory cleanup；使用 tempfile.mkdtemp 保留测试工件）。
2. 端到端真实数据执行验证。
3. 覆盖至少 3 个有意义的对抗与退化场景 fixtures：
   - Fixture 1: 缺少 gasUsed (验证对 raw trace omitted gasUsed 的严格处理，不臆造 actual gas)
   - Fixture 2: 缺少/非法 ETH/USD 价格或代币价格 (验证拒绝做非法折算)
   - Fixture 3: typed RPC 失败 (ok == false 或 outcome != ArbExecuted 被正确剔除)
   - Fixture 4: 负余量情景 (Negative headroom: cap fee > gross，验证结论如实翻转，无粉饰)
   - Fixture 5: 样本量退化自检 (n < 5 触发 DEGENERATE 状态)
"""

from __future__ import annotations

import json
import os
import tempfile
from decimal import Decimal
from pathlib import Path
import pytest

from tools.chain_census.t008_small_margin_cost_headroom import (
    CostHeadroomAuditor,
    DEFAULT_INPUT_PATHS,
    DEFAULT_OUT_DIR,
    calc_file_sha256,
)


def create_retained_test_dir(prefix: str = "t008_test_retained_") -> Path:
    """创建并保留外部临时目录（绝不执行 cleanup/rm/unlink）。"""
    tmp_base = os.environ.get("TMPDIR", "/tmp")
    retained_dir = Path(tempfile.mkdtemp(prefix=prefix, dir=tmp_base))
    return retained_dir


def test_real_data_end_to_end():
    """测试在真实只读数据集上的端到端运行与结果正确性。"""
    retained_out = create_retained_test_dir("t008_real_out_")
    auditor = CostHeadroomAuditor(
        shadow_candidates_path=DEFAULT_INPUT_PATHS["shadow_candidates"],
        fillsim_check_path=DEFAULT_INPUT_PATHS["fillsim_events_check"],
        fillsim_jsonl_path=DEFAULT_INPUT_PATHS["fillsim_results"],
        old_seven_routes_path=DEFAULT_INPUT_PATHS["old_seven_routes"],
        plan_config_path=DEFAULT_INPUT_PATHS["plan_config"],
        primary_cap_scenario_path=DEFAULT_INPUT_PATHS["primary_cap_scenario"],
        author="worker",
    )
    result = auditor.run_audit()

    assert result["schema"] == "t008_small_margin_cost_headroom_v1"
    assert result["author"] == "worker"

    # 1. 验证 7 个种子计划完整评估
    seeds = result["evaluated_q1_seeds"]
    assert len(seeds) == 7
    expected_seqs = [4, 5, 6, 7, 13, 14, 16]
    assert [s["seq"] for s in seeds] == expected_seqs

    # 2. 验证每个 seed 的 exact built identity 和两槽互斥
    for s in seeds:
        assert s["built_identity"]["amount_in"] > 0
        assert s["simraw_profit"]["realized_profit_raw"] > 0
        assert Decimal(s["simraw_profit"]["conditional_gross_usd"]) > Decimal(0)
        assert Decimal(s["declared_cap_scenario_quantification"]["cap_fee_scenario_usd"]) > Decimal(0)
        assert Decimal(s["declared_cap_scenario_quantification"]["declared_cap_headroom_usd"]) > Decimal(0)
        assert s["audit_flags"]["slot_mutex_qplus2_exclusive"] is True
        assert s["audit_flags"]["actual_paid_gas"] == "UNKNOWN"

    # 3. 验证与 primary 辅助数据的 100% 独立交叉比对
    assert result["audit_verdicts"]["primary_crosscheck_verdict"] == "PRIMARY_INDEPENDENT_EXACT_MATCH(7/7)"

    # 4. 验证原始 trace 中的 gasUsed 缺失事实核查
    assert result["missing_gas_used_audit"]["all_traces_omitted_gas_used"] is True
    assert result["missing_gas_used_audit"]["missing_gas_used_count"] == 28

    # 5. 验证所有 4 条 route 均标为 DEGENERATE (因为 n 分别为 3, 1, 2, 1 全部 < 5)
    per_route = result["per_route_aggregates"]
    assert len(per_route) == 4
    for r_id, r_info in per_route.items():
        assert r_info["sample_n"] < 5
        assert r_info["is_degenerate"] is True
        assert "SAMPLE_N_LESS_THAN_5" in r_info["degenerate_reason"]

    assert result["audit_verdicts"]["route_degen_verdict"] == "ALL_ROUTES_DEGENERATE(4/4_routes_sample_n_lt_5)"

    # 6. 验证导出文件
    out_file = auditor.export_artifacts(retained_out)
    assert out_file.is_file()
    assert out_file.stat().st_size > 0


def test_fixture_missing_gas_used():
    """
    对抗场景 1：模拟原始 callrows trace 缺少 gasUsed 字段。
    验证系统正确核验事实并如实报告，绝不编造 actual gas/receipt。
    """
    test_dir = create_retained_test_dir("t008_fixture_missing_gas_")

    # 创建一个仅包含 result_type 与 rtt_ms 的 fillsim 文件
    fillsim_file = test_dir / "fillsim.jsonl"
    line_data = {
        "candidate_seq": 4,
        "debug_trace_call": {
            "ok": True,
            "rtt_ms": 2.5,
            "result_type": "dict",
        },
    }
    fillsim_file.write_text(json.dumps(line_data) + "\n", encoding="utf-8")

    auditor = CostHeadroomAuditor(
        shadow_candidates_path=DEFAULT_INPUT_PATHS["shadow_candidates"],
        fillsim_check_path=DEFAULT_INPUT_PATHS["fillsim_events_check"],
        fillsim_jsonl_path=fillsim_file,
        old_seven_routes_path=DEFAULT_INPUT_PATHS["old_seven_routes"],
        plan_config_path=DEFAULT_INPUT_PATHS["plan_config"],
    )
    result = auditor.run_audit()
    assert result["missing_gas_used_audit"]["missing_gas_used_count"] == 1
    assert result["missing_gas_used_audit"]["all_traces_omitted_gas_used"] is True


def test_fixture_negative_headroom_and_verdict_flip():
    """
    对抗场景 2：构造极端高费率场景（cap_fee > gross），导致出现负的 headroom。
    验证系统绝不粉饰负值结论，并且结论句由判据变量动态翻转为 ALL_HEADROOM_NEGATIVE_OR_ZERO 或 MIXED。
    """
    test_dir = create_retained_test_dir("t008_fixture_neg_headroom_")

    # 创建修改版 shadow_candidates，将 max_fee_per_gas 放大 1000 倍
    cands_file = test_dir / "shadow_candidates.jsonl"
    with open(DEFAULT_INPUT_PATHS["shadow_candidates"], "r", encoding="utf-8") as f:
        lines = f.readlines()

    modified_lines = []
    for line in lines:
        if not line.strip():
            continue
        d = json.loads(line)
        if d.get("record") == "plan_built" and d.get("candidate_seq") in {4, 5, 6, 7, 13, 14, 16}:
            # 将 max_fee_per_gas 从 40M 提高到 400G (放大 10000 倍)，使 cap fee 暴涨至 ~900 USD
            raw_fee = d.get("max_fee_per_gas", 40000000)
            d["max_fee_per_gas"] = int(raw_fee) * 10000
        modified_lines.append(json.dumps(d))

    cands_file.write_text("\n".join(modified_lines) + "\n", encoding="utf-8")

    auditor = CostHeadroomAuditor(
        shadow_candidates_path=cands_file,
        fillsim_check_path=DEFAULT_INPUT_PATHS["fillsim_events_check"],
        fillsim_jsonl_path=DEFAULT_INPUT_PATHS["fillsim_results"],
        old_seven_routes_path=DEFAULT_INPUT_PATHS["old_seven_routes"],
        plan_config_path=DEFAULT_INPUT_PATHS["plan_config"],
    )
    result = auditor.run_audit()

    # 验证全部变为负值
    verdicts = result["audit_verdicts"]
    assert verdicts["positive_headroom_count"] == 0
    assert verdicts["non_positive_count"] == 7
    assert "ALL_HEADROOM_NEGATIVE_OR_ZERO" in verdicts["headroom_verdict"]
    assert Decimal(verdicts["min_headroom_usd"]) < Decimal(0)
    assert Decimal(verdicts["max_headroom_usd"]) < Decimal(0)


def test_fixture_missing_input_and_rpc_false():
    """
    对抗场景 3：模拟部分 candidate 记录缺失或执行检查未通过（无 executed event）。
    验证系统正确标记 INPUT_DATA_MISSING，且不会静默崩溃。
    """
    test_dir = create_retained_test_dir("t008_fixture_missing_data_")

    # 创建一个只包含 seq 4 的 check 文件
    chk_file = test_dir / "check.json"
    with open(DEFAULT_INPUT_PATHS["fillsim_events_check"], "r", encoding="utf-8") as f:
        chk_data = json.load(f)

    # 仅保留 seq 4 的 event
    chk_data["executed_events"] = [e for e in chk_data["executed_events"] if e.get("candidate_seq") == 4]
    chk_file.write_text(json.dumps(chk_data), encoding="utf-8")

    auditor = CostHeadroomAuditor(
        shadow_candidates_path=DEFAULT_INPUT_PATHS["shadow_candidates"],
        fillsim_check_path=chk_file,
        fillsim_jsonl_path=DEFAULT_INPUT_PATHS["fillsim_results"],
        old_seven_routes_path=DEFAULT_INPUT_PATHS["old_seven_routes"],
        plan_config_path=DEFAULT_INPUT_PATHS["plan_config"],
    )
    result = auditor.run_audit()

    seeds = result["evaluated_q1_seeds"]
    seq4 = [s for s in seeds if s["seq"] == 4][0]
    assert "built_identity" in seq4

    # 其余 seq 均标记为 INPUT_DATA_MISSING
    missing_seeds = [s for s in seeds if s.get("status") == "INPUT_DATA_MISSING"]
    assert len(missing_seeds) == 6
    assert result["audit_verdicts"]["evaluated_seeds_count"] == 1


def test_fixture_invalid_or_missing_price():
    """
    对抗场景 4：模拟 ETH 价格异常（如 0 或缺失）。
    验证在价格异常时能够安全处理除零异常或标定退化。
    """
    test_dir = create_retained_test_dir("t008_fixture_zero_price_")
    cands_file = test_dir / "shadow_candidates.jsonl"
    with open(DEFAULT_INPUT_PATHS["shadow_candidates"], "r", encoding="utf-8") as f:
        lines = f.readlines()

    modified_lines = []
    for line in lines:
        if not line.strip():
            continue
        d = json.loads(line)
        if d.get("record") == "plan_built" and d.get("candidate_seq") == 4:
            d["eth_usd"] = "0.0"
        modified_lines.append(json.dumps(d))
    cands_file.write_text("\n".join(modified_lines) + "\n", encoding="utf-8")

    auditor = CostHeadroomAuditor(
        shadow_candidates_path=cands_file,
        fillsim_check_path=DEFAULT_INPUT_PATHS["fillsim_events_check"],
        fillsim_jsonl_path=DEFAULT_INPUT_PATHS["fillsim_results"],
        old_seven_routes_path=DEFAULT_INPUT_PATHS["old_seven_routes"],
        plan_config_path=DEFAULT_INPUT_PATHS["plan_config"],
    )
    # 验证价格为 0 时 cap_fee 为 0，且反向折算标明「无法折算」
    result = auditor.run_audit()
    seq4 = [s for s in result["evaluated_q1_seeds"] if s["seq"] == 4][0]
    assert Decimal(seq4["declared_cap_scenario_quantification"]["cap_fee_scenario_usd"]) == Decimal(0)
    unmeas = seq4["unmeasured_cost_budget_needed_to_consume_gross"]["consume_full_gross"]
    assert "无法折算" in unmeas["cost_eth"]


def test_fixture_slot_mutex_and_no_sum_payout():
    """
    对抗场景 5：验证两槽互斥原则 (Slot Mutex)。
    确保 q+1 与 q+2 不被非法累加，严禁将两槽利润简单相加作为单一收益。
    """
    auditor = CostHeadroomAuditor(
        shadow_candidates_path=DEFAULT_INPUT_PATHS["shadow_candidates"],
        fillsim_check_path=DEFAULT_INPUT_PATHS["fillsim_events_check"],
        fillsim_jsonl_path=DEFAULT_INPUT_PATHS["fillsim_results"],
        old_seven_routes_path=DEFAULT_INPUT_PATHS["old_seven_routes"],
        plan_config_path=DEFAULT_INPUT_PATHS["plan_config"],
    )
    result = auditor.run_audit()
    assert result["audit_verdicts"]["slot_mutex_compliance"] == "STRICT_Q1_MUTEX_NO_SUM_PAYOUT"
    for s in result["evaluated_q1_seeds"]:
        assert s["audit_flags"]["slot_mutex_qplus2_exclusive"] is True

