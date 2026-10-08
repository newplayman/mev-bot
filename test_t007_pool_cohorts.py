#!/usr/bin/env python3
"""
Unit and regression test suite for T007o pool cohorts analysis.

覆盖范围：
1. 真实数据端到端执行测试：核对 52 候选、104 模拟、14 route、9 笔 E->S 分布、原生毛利与基线精确一致；
2. 回归测试 (Meaningful regressions)：
   - mismatchedidentity: executor_address 不匹配异常；
   - duplicateconflict: 相同 (seq, offset) 记录重复冲突；
   - missingunits: quote token 缺少 decimals 定义时拒绝默认推断，返回 UNKNOWN；
   - repeatedlogs: 异常重复 ArbExecuted 日志检测；
   - missingcandidate: fillsim 出现孤儿 candidate_seq；
   - degenerate detection: 小样本 (n < 3) 自动标 DEGENERATE；
   - mutual exclusion: 验证 14 个 route 严格互斥无重叠相加为 52，与单池暴露不可相加严格区分。
"""

import os
import json
import tempfile
import pytest
from decimal import Decimal
from typing import Dict, Any

from tools.chain_census.t007_pool_cohorts import (
    KNOWN_EXECUTOR,
    TOPIC0_ARB_EXECUTED,
    TOPIC0_ARB_SKIPPED,
    run_cohort_pipeline,
    parse_shadow_candidates,
    parse_simulation_results,
    build_cohort_analysis,
    compare_with_baselines,
    verify_source_archive_in_memory,
    DEFAULT_STOPPED_DIR,
    DEFAULT_PARTIAL_RAW,
    DEFAULT_TRANSITION,
    DEFAULT_TAR_GZ,
    DEFAULT_PLAN_CONFIG,
    DEFAULT_OUT_DIR,
)


def test_real_data_pipeline_end_to_end():
    """测试在真实环境数据下的端到端流水线执行与指标一致性。"""
    summary = run_cohort_pipeline(
        stopped_dir=DEFAULT_STOPPED_DIR,
        partial_raw_path=DEFAULT_PARTIAL_RAW,
        transition_path=DEFAULT_TRANSITION,
        tar_gz_path=DEFAULT_TAR_GZ,
        plan_config_path=DEFAULT_PLAN_CONFIG,
        out_dir=DEFAULT_OUT_DIR,
    )

    cohort = summary["cohort_analysis"]
    # 1. 候选总数必须为 52
    assert cohort["total_candidates"] == 52, f"候选总数不为 52: {cohort['total_candidates']}"

    # 2. 14 个 route 互斥
    assert cohort["total_routes"] == 14, f"Route 数不为 14: {cohort['total_routes']}"
    sum_route_cands = sum(r["candidate_count"] for r in cohort["route_cohorts"])
    assert sum_route_cands == 52, f"Route 候选总和不为 52: {sum_route_cands}"

    # 3. 转移分布必须严格为 S->S: 12, E->S: 9, E->E: 31
    expected_trans = {"S->S": 12, "E->S": 9, "E->E": 31}
    assert cohort["global_transitions"] == expected_trans, f"转移分布不匹配: {cohort['global_transitions']}"

    # 4. 9 个 E->S 专项检测
    e_to_s = cohort["e_to_s_analysis"]
    assert e_to_s["total_count"] == 9, f"E->S 笔数不为 9: {e_to_s['total_count']}"
    assert e_to_s["routes_involved_count"] == 7, f"E->S 涉及 route 数不为 7: {e_to_s['routes_involved_count']}"
    assert e_to_s["max_route_concentration"] == 2, f"最大 route 集中度不为 2: {e_to_s['max_route_concentration']}"
    assert Decimal(e_to_s["route_concentration_pct"]) == Decimal("22.22222222222222222222222222"), f"最大集中度百分比异常: {e_to_s['route_concentration_pct']}"

    # 5. 与只读基线比对
    assert summary["baseline_comparison"]["matches"] is True, f"基线比对失败: {summary['baseline_comparison']['differences']}"

    # 6. 内存验证 tar 归档包含正确 topic0 与 executor
    archive_info = summary["archive_verification"]
    assert archive_info["verified_in_memory"] is True
    assert archive_info["matched_topic0_arb_executed"] is True
    assert archive_info["matched_topic0_arb_skipped"] is True


def test_regression_mismatched_identity(tmp_path):
    """回归测试：当 candidate 中的 executor_address 不符合已知 executor 时报错。"""
    bad_cand_file = tmp_path / "shadow_candidates.jsonl"
    bad_record = {
        "record": "plan_built",
        "candidate_seq": 999,
        "run_context": {"executor_address": "0x000000000000000000000000000000000000dead"},
        "plan": {"amountIn": "0x100", "tokenQuote": "0x5fc5360d0400a0fd4f2af552add042d716f1d168"},
        "candidate_order": {"pool_cheap": "0x1", "pool_expensive": "0x2", "venue_cheap": "v3", "venue_expensive": "v3"},
    }
    bad_cand_file.write_text(json.dumps(bad_record) + "\n", encoding="utf-8")

    plans, sha, anomalies = parse_shadow_candidates(str(bad_cand_file))
    assert len(anomalies) > 0
    assert any("executor_address 不匹配" in a for a in anomalies)


def test_regression_duplicate_conflict(tmp_path):
    """回归测试：当同一 candidate_seq 出现多条 plan_built 记录时报错。"""
    dup_cand_file = tmp_path / "shadow_candidates.jsonl"
    record1 = {
        "record": "plan_built",
        "candidate_seq": 10,
        "run_context": {"executor_address": KNOWN_EXECUTOR},
        "plan": {"amountIn": "0x100", "tokenQuote": "0x5fc5360d0400a0fd4f2af552add042d716f1d168"},
        "candidate_order": {"pool_cheap": "0x1", "pool_expensive": "0x2", "venue_cheap": "v3", "venue_expensive": "v3"},
    }
    dup_cand_file.write_text(json.dumps(record1) + "\n" + json.dumps(record1) + "\n", encoding="utf-8")

    plans, sha, anomalies = parse_shadow_candidates(str(dup_cand_file))
    assert any("重复冲突" in a for a in anomalies)


def test_regression_missing_units_no_defaults(tmp_path):
    """回归测试：缺少精度 units 定义时不可使用默认值 (18)，必须标为无法折算。"""
    plans = {
        1: {
            "candidate_seq": 1,
            "record": "plan_built",
            "quote_token_usd": 10.0,
            "plan": {"tokenQuote": "0xunknowntoken000000000000000000000000000"},
            "candidate_order": {},
        }
    }
    fillsim_file = tmp_path / "fillsim.jsonl"
    tracegas_file = tmp_path / "tracegas.jsonl"

    cdata = "0x1234"
    cdata_sha = "03ac674216f3e15c761ee1a5e255f067953623c8b388b4459e13f978d7c846f4" # sha256("0x1234")

    # topic0 ArbExecuted with unknown token
    f_line = {
        "candidate_seq": 1,
        "quote_block": 100,
        "target_block": 101,
        "target_block_hash": "0xabc",
        "calldata": cdata,
        "events": [{
            "raw": {
                "topics": [TOPIC0_ARB_EXECUTED, "0x000000000000000000000000unknowntoken000000000000000000000000000"],
                "data": "0x" + "00" * 32 * 3 + "000000000000000000000000000000000000000000000000000000000000000a", # profit=10
            }
        }]
    }
    t_line = {
        "call_data_sha256": cdata_sha,
        "block_hash": "0xabc",
        "rpc_ok": True,
        "gas_status": "VALID",
        "root_gas_used_int": 21000,
    }
    fillsim_file.write_text(json.dumps(f_line) + "\n", encoding="utf-8")
    tracegas_file.write_text(json.dumps(t_line) + "\n", encoding="utf-8")

    # 不提供 unknowntoken 的 decimals
    quote_decimals: Dict[str, int] = {}

    sim_res, _, _, _ = parse_simulation_results(
        str(fillsim_file), str(tracegas_file), plans, quote_decimals
    )

    rec = sim_res[(1, 1)]
    assert rec["conditional_usd"] is None, "缺少精度定义时不可默认计算 conditional_usd"
    assert "缺少精度定义" in rec["usd_unconvertible_reason"]


def test_regression_repeated_logs(tmp_path):
    """回归测试：单条模拟结果中包含多次 ArbExecuted 日志时检测异常。"""
    plans = {
        1: {
            "candidate_seq": 1,
            "record": "plan_built",
            "quote_token_usd": 1.0,
            "plan": {"tokenQuote": "0x5fc5360d0400a0fd4f2af552add042d716f1d168"},
            "candidate_order": {},
        }
    }
    fillsim_file = tmp_path / "fillsim.jsonl"
    tracegas_file = tmp_path / "tracegas.jsonl"
    cdata = "0x12"
    cdata_sha = "6b51d431df5d7f141cbececcf79edf3dd861c5770008581e19eb452b46765ff6" # sha256("0x12")

    ev = {
        "raw": {
            "topics": [TOPIC0_ARB_EXECUTED, "0x0000000000000000000000005fc5360d0400a0fd4f2af552add042d716f1d168"],
            "data": "0x" + "00" * 32 * 4,
        }
    }
    f_line = {
        "candidate_seq": 1,
        "quote_block": 100,
        "target_block": 101,
        "target_block_hash": "0xabc",
        "calldata": cdata,
        "events": [ev, ev], # 重复两次 ArbExecuted
    }
    t_line = {
        "call_data_sha256": cdata_sha,
        "block_hash": "0xabc",
        "rpc_ok": True,
        "gas_status": "VALID",
        "root_gas_used_int": 21000,
    }
    fillsim_file.write_text(json.dumps(f_line) + "\n", encoding="utf-8")
    tracegas_file.write_text(json.dumps(t_line) + "\n", encoding="utf-8")

    _, _, _, anomalies = parse_simulation_results(
        str(fillsim_file), str(tracegas_file), plans, {"0x5fc5360d0400a0fd4f2af552add042d716f1d168": 6}
    )
    assert any("重复 ArbExecuted 日志" in a for a in anomalies)


def test_regression_missing_candidate(tmp_path):
    """回归测试：fillsim 中出现 plan_built 未登记的 candidate 时报警。"""
    plans: Dict[int, Dict[str, Any]] = {} # 空 plans
    fillsim_file = tmp_path / "fillsim.jsonl"
    tracegas_file = tmp_path / "tracegas.jsonl"
    cdata = "0x12"
    cdata_sha = "6b51d431df5d7f141cbececcf79edf3dd861c5770008581e19eb452b46765ff6"

    f_line = {
        "candidate_seq": 99,
        "quote_block": 100,
        "target_block": 101,
        "target_block_hash": "0xabc",
        "calldata": cdata,
        "events": [],
    }
    t_line = {
        "call_data_sha256": cdata_sha,
        "block_hash": "0xabc",
        "rpc_ok": True,
        "gas_status": "VALID",
        "root_gas_used_int": 21000,
    }
    fillsim_file.write_text(json.dumps(f_line) + "\n", encoding="utf-8")
    tracegas_file.write_text(json.dumps(t_line) + "\n", encoding="utf-8")

    _, _, _, anomalies = parse_simulation_results(str(fillsim_file), str(tracegas_file), plans, {})
    assert any("不在 plan_built 中" in a for a in anomalies)


def test_degenerate_detection_and_exclusion():
    """测试队列退化判定：n < 3 队列必须标记为 DEGENERATE。"""
    plans = {
        1: {
            "candidate_seq": 1,
            "record": "plan_built",
            "candidate_order": {"pool_cheap": "0xa", "pool_expensive": "0xb", "venue_cheap": "v3", "venue_expensive": "v3"},
            "plan": {"amountIn": "0x1", "tokenQuote": "0xquote"},
        },
        2: {
            "candidate_seq": 2,
            "record": "plan_built",
            "candidate_order": {"pool_cheap": "0xa", "pool_expensive": "0xb", "venue_cheap": "v3", "venue_expensive": "v3"},
            "plan": {"amountIn": "0x1", "tokenQuote": "0xquote"},
        },
    }
    sim_res = {
        (1, 1): {"status": "E", "raw_profit_native": 100},
        (1, 2): {"status": "E", "raw_profit_native": 100},
        (2, 1): {"status": "S", "raw_profit_native": None},
        (2, 2): {"status": "S", "raw_profit_native": None},
    }
    analysis = build_cohort_analysis(plans, sim_res, {})
    assert len(analysis["route_cohorts"]) == 1
    cohort = analysis["route_cohorts"][0]
    assert cohort["candidate_count"] == 2
    assert cohort["is_degenerate"] is True
    assert "DEGENERATE" in cohort["degenerate_reason"]
    assert analysis["degenerate_routes_count"] == 1


def test_pool_exposure_vs_route_mutual_exclusion():
    """验证单池重复暴露不可相加，而 route 互斥队列必须可相加。"""
    plans = {
        1: {
            "candidate_seq": 1,
            "candidate_order": {"pool_cheap": "0xpoolA", "pool_expensive": "0xpoolB", "venue_cheap": "v3", "venue_expensive": "v3"},
            "plan": {"amountIn": "0x1", "tokenQuote": "0xquote"},
        },
        2: {
            "candidate_seq": 2,
            "candidate_order": {"pool_cheap": "0xpoolA", "pool_expensive": "0xpoolC", "venue_cheap": "v3", "venue_expensive": "v3"},
            "plan": {"amountIn": "0x1", "tokenQuote": "0xquote"},
        },
    }
    sim_res = {
        (1, 1): {"status": "E", "raw_profit_native": 50},
        (1, 2): {"status": "E", "raw_profit_native": 50},
        (2, 1): {"status": "E", "raw_profit_native": 70},
        (2, 2): {"status": "E", "raw_profit_native": 70},
    }
    analysis = build_cohort_analysis(plans, sim_res, {})
    # 2 个不同 route，互斥
    assert len(analysis["route_cohorts"]) == 2
    route_total = sum(r["candidate_count"] for r in analysis["route_cohorts"])
    assert route_total == 2

    # 池暴露：poolA 出现在 2 个计划中，poolB 1 个，poolC 1 个
    pool_counts = {p["pool_address"]: p["candidate_count"] for p in analysis["pool_exposure"]}
    assert pool_counts["0xpoola"] == 2
    assert pool_counts["0xpoolb"] == 1
    assert pool_counts["0xpoolc"] == 1
    # 池暴露相加等于 4 (2*2)，存在重复暴露，不可相加
    assert sum(pool_counts.values()) == 4
    assert sum(pool_counts.values()) != route_total
