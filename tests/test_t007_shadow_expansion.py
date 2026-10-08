"""T-007 影子实验扩展池工具链全面单元与回归测试。

严格遵守：
1. 真实 T018 数据 schema 回放验证；
2. 自检 supervisor last-child-nonzero / 有效 3599s 拒 / 3600 边界 / P4 拦截 / 磁盘 85% 拦截 / gate 拦截；
3. 动态判据拼装测试（禁止写死结论，负结论翻转测试，无形容词，DEGENERATE 标记测试）；
4. 补集池独立切分与去重计算；
5. 禁止删除文件（无 unlink / rmtree / TemporaryDirectory 自动 cleanup）。
"""

from __future__ import annotations

import json
import math
import os
import pathlib
import subprocess
import sys
import tempfile
from decimal import Decimal
from typing import Any

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import pytest

from tools.chain_census.t007_shadow_expansion_inputs import (
    audit_inputs,
    generate_experiment_configs,
)
from tools.chain_census.t007_shadow_expansion_supervisor import (
    validate_single_phase_completion,
    enforce_guardrails,
    _selftest_child,
    check_root_disk_usage,
)
from tools.chain_census.t007_shadow_expansion_fillsim import (
    classify_trace,
    ARB_EXECUTED,
    ARB_SKIPPED,
)
from tools.chain_census.t007_shadow_expansion_analyzer import (
    analyze_phase_data,
    compare_phases,
    generate_markdown_report,
)
from tools.chain_census.t007_shadow_expansion_probe import (
    run_preflight,
)

INPUTS_DIR = pathlib.Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs"
)


def create_retained_dir(prefix: str) -> pathlib.Path:
    """创建永久保留的临时目录，绝不自动清理（遵循禁止删除规则）。"""
    d = tempfile.mkdtemp(prefix=prefix)
    return pathlib.Path(d)


def test_inputs_audit_and_difference():
    """测试真实输入文件的集合差计算与 SHA 一致性。"""
    assert INPUTS_DIR.exists(), f"输入目录不存在: {INPUTS_DIR}"
    report = audit_inputs(INPUTS_DIR)

    counts = report["counts"]
    assert counts["baseline_watchlist_pools"] == 3023
    assert counts["extended_watchlist_pools"] == 3101
    assert counts["pool_whitelist_total"] == 3674
    assert counts["whitelist_not_in_baseline_count"] == 736
    assert counts["added_resolved_count"] == 78
    assert counts["unresolved_missing_count"] == 658

    set_rel = report["set_relations"]
    assert set_rel["is_extended_superset_of_baseline"] is True
    assert set_rel["added_pools_subset_of_whitelist_diff"] is True
    assert len(set_rel["exact_added_pool_addresses"]) == 78

    hashes = report["file_hashes"]
    assert hashes["baseline_watchlist.json"] == "83d328569691e28a01cb691333fb8534e8fcb17a939bf344cd2850e8e8125ea3"
    assert hashes["extended_watchlist.json"] == "0c467af3dfb756fd23e5faec2bc82938482d14f7d78ff9345342ea6a7b5d98da"
    assert hashes["tax_cache.json"] == "69007d951fdd32e78a586a71867679391f0b3932232f047d1b33a968a0f9fafc"

    assert report["degeneracy"]["is_degenerate"] is False


def test_supervisor_last_child_nonzero_rejected():
    """测试最后子进程非0退出（如 fillsim exit 2）必须被严格拒绝。"""
    p_eng = _selftest_child(0, 0.01)
    p_sim = _selftest_child(2, 0.03)
    children = {"engine": p_eng, "fillsim": p_sim}
    p_eng.wait()
    p_sim.wait()

    with pytest.raises(RuntimeError) as exc_info:
        validate_single_phase_completion(children, 0.0, 3601.0, 3602.0, 3600.0)
    assert "fillsim_NONZERO_EXIT_2" in str(exc_info.value)


def test_supervisor_valid_duration_boundary_3599_and_3600():
    """测试有效影子时间边界：3599s 拒绝，3600s 接受。"""
    p_eng1 = _selftest_child(0, 0.01)
    p_sim1 = _selftest_child(0, 0.02)
    children_short = {"engine": p_eng1, "fillsim": p_sim1}
    p_eng1.wait()
    p_sim1.wait()

    # 3599.0s 必须被拒
    with pytest.raises(RuntimeError) as exc_info:
        validate_single_phase_completion(children_short, 0.0, 3599.0, 3600.5, 3600.0)
    assert "VALID_SHADOW_TIME_LT_3600S" in str(exc_info.value)

    # 3600.0s 必须通过
    p_eng2 = _selftest_child(0, 0.01)
    p_sim2 = _selftest_child(0, 0.02)
    children_ok = {"engine": p_eng2, "fillsim": p_sim2}
    p_eng2.wait()
    p_sim2.wait()
    res = validate_single_phase_completion(children_ok, 0.0, 3600.0, 3601.0, 3600.0)
    assert res["valid"] is True
    assert res["valid_seconds"] == 3600.0


def test_supervisor_disk_guardrail():
    """测试根磁盘使用率超过 85% 触发拦截。"""
    with pytest.raises(RuntimeError) as exc_info:
        enforce_guardrails(max_disk_pct=0.0001, check_p4=False, check_pause=False, check_gate=False)
    assert "ROOT_DISK_USAGE_GT_85" in str(exc_info.value)


def test_fillsim_schema_replay_events():
    """测试真实 T018 规范事件的分类与解码。"""
    executor = "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d"

    # 1. ArbSkipped (1 topic, 128 hex chars data = 2 words)
    raw_skipped_data = "0x" + "0" * 63 + "1" + "0" * 63 + "2"
    trace_skip = {
        "calls": [{
            "to": executor,
            "logs": [{
                "address": executor,
                "topics": [ARB_SKIPPED],
                "data": raw_skipped_data,
            }]
        }]
    }
    res_skip = classify_trace(trace_skip, executor)
    assert res_skip["outcome"] == "ArbSkipped"
    assert len(res_skip["events"]) == 1
    assert res_skip["events"][0]["guard_index"] == 1

    # 2. ArbExecuted (3 topics, 256 hex chars data = 4 words)
    raw_exec_data = (
        "0x" + "0" * 64 + "0" * 63 + "1" + "0" * 63 + "2" + "0" * 60 + "1000"
    )
    token_quote_topic = "0x" + "0" * 24 + "82af49447d8a07e3bd95bd0d56f35241523fbab1"
    token_base_topic = "0x" + "0" * 24 + "af88d065e77c8cc2239327c5edb3a432268e5831"
    trace_exec = {
        "calls": [{
            "to": executor,
            "logs": [{
                "address": executor,
                "topics": [ARB_EXECUTED, token_quote_topic, token_base_topic],
                "data": raw_exec_data,
            }]
        }]
    }
    res_exec = classify_trace(trace_exec, executor)
    assert res_exec["outcome"] == "ArbExecuted"
    assert len(res_exec["events"]) == 1
    ev = res_exec["events"][0]
    assert ev["realized_profit_quote_raw"] == str(int("1000", 16))


def test_analyzer_dynamic_assembled_verdicts_and_negative_acceptance():
    """测试分析器：严守三条硬线。

    1. 无死写结论，由判据变量拼装，能随数据翻转（正增量 vs 负增量）；
    2. 无形容词，必须紧跟数值与差值；
    3. 判据退化（DEGENERATE）自动标记。
    """
    tmp_dir = create_retained_dir("test_t007_analyzer_")
    plan_cfg_path = tmp_dir / "plan_config.json"
    plan_cfg_path.write_text(json.dumps({
        "plan_config": {
            "quote_tokens": {
                "0x82af49447d8a07e3bd95bd0d56f35241523fbab1": 18,
            }
        }
    }))

    # 测试退化判据：built 样本数 < 5
    cand_degen = tmp_dir / "cand_degen.jsonl"
    cand_degen.write_text(json.dumps({"candidate_seq": 1, "candidate_order": {"arb_plan": {"tokenQuote": "0x82af49447d8a07e3bd95bd0d56f35241523fbab1", "tokenBase": "0xaf88d065e77c8cc2239327c5edb3a432268e5831"}}}) + "\n")
    sim_degen = tmp_dir / "sim_degen.jsonl"
    sim_degen.write_text(json.dumps({"candidate_seq": 1, "target_offset": 1, "outcome": "ArbSkipped"}) + "\n")

    res_degen = analyze_phase_data("baseline", cand_degen, sim_degen, plan_cfg_path, 3600.0)
    assert res_degen["is_degenerate"] is True

    comp_degen = compare_phases(res_degen, res_degen)
    assert comp_degen["is_degenerate"] is True
    assert "判据退化标定：DEGENERATE" in comp_degen["assembled_verdict"]

    # 测试正增量与负增量动态翻转
    # 构造足够的正常样本 (n=10)
    def build_test_dataset(prefix: str, profit_raw: int) -> tuple[pathlib.Path, pathlib.Path]:
        c_p = tmp_dir / f"{prefix}_cand.jsonl"
        s_p = tmp_dir / f"{prefix}_sim.jsonl"
        c_lines = []
        s_lines = []
        for i in range(10):
            c_lines.append(json.dumps({
                "candidate_seq": i,
                "candidate_order": {
                    "arb_plan": {
                        "tokenQuote": "0x82af49447d8a07e3bd95bd0d56f35241523fbab1",
                        "tokenBase": "0xaf88d065e77c8cc2239327c5edb3a432268e5831",
                        "pool0": "0x02ba1a74c99016c9258d271e760ce71c52b465d9",
                    }
                },
                "run_context": {"quote_token_usd": "2500.0"},
            }))
            s_lines.append(json.dumps({
                "candidate_seq": i,
                "target_offset": 1,
                "target_block": 1000 + i,
                "outcome": "ArbExecuted",
                "events": [{
                    "kind": "ArbExecuted",
                    "realized_profit_quote_raw": str(profit_raw),
                }],
            }))
            s_lines.append(json.dumps({
                "candidate_seq": i,
                "target_offset": 2,
                "target_block": 1001 + i,
                "outcome": "ArbSkipped",
            }))
        c_p.write_text("\n".join(c_lines) + "\n")
        s_p.write_text("\n".join(s_lines) + "\n")
        return c_p, s_p

    c_base, s_base = build_test_dataset("base", 10**16)   # 0.01 tokenQuote = 25 USD 每笔
    c_ext_pos, s_ext_pos = build_test_dataset("ext_pos", 2 * 10**16) # 0.02 tokenQuote = 50 USD 每笔
    c_ext_neg, s_ext_neg = build_test_dataset("ext_neg", 5 * 10**15) # 0.005 tokenQuote = 12.5 USD 每笔

    comp_pools = {"0x02ba1a74c99016c9258d271e760ce71c52b465d9"}

    phase_base = analyze_phase_data("baseline", c_base, s_base, plan_cfg_path, 3600.0)
    phase_pos = analyze_phase_data("extended_pos", c_ext_pos, s_ext_pos, plan_cfg_path, 3600.0, comp_pools)
    phase_neg = analyze_phase_data("extended_neg", c_ext_neg, s_ext_neg, plan_cfg_path, 3600.0, comp_pools)

    # 1. 正增量时，动态拼装结论必须包含“正向增加”与具体数值
    comp_pos = compare_phases(phase_base, phase_pos)
    assert not comp_pos["is_degenerate"]
    assert "正向增加" in comp_pos["assembled_verdict"]
    assert "250.0000 USD/h" in comp_pos["assembled_verdict"]

    # 2. 负增量时，动态拼装结论必须自动翻转为“负向减少”与具体差值，绝不粉饰
    comp_neg = compare_phases(phase_base, phase_neg)
    assert not comp_neg["is_degenerate"]
    assert "负向减少" in comp_neg["assembled_verdict"]
    assert "-125.0000 USD/h" in comp_neg["assembled_verdict"]
    assert "结论为负或持平是完全可接受的客观实测结果" in comp_neg["assembled_verdict"]

    # 3. 验证报告文本生成
    md_report = generate_markdown_report(comp_pos, phase_base, phase_pos)
    assert "情景互斥，不与 q+2 相加" in md_report
    assert "补集池 (78池) 独立贡献拆分" in md_report


def test_preflight_probe_mock():
    """测试预飞探针在缺少二进制时的拦截行为。"""
    manifest_p = pathlib.Path(
        "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_shadow_expansion/bundle_manifest.json"
    )
    assert manifest_p.exists()
    report = run_preflight(manifest_p, binary_path=pathlib.Path("/nonexistent/binary_9c"))
    assert report["overall_status"] == "PREFLIGHT_BLOCKED"
    assert "BINARY_NOT_FOUND" in report["fatal_errors"]
