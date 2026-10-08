#!/usr/bin/env python3
"""
Unit and regression test suite for T007r Opportunity Arrival & Accrual Clustering Analysis.

测试覆盖范围：
1. 真实数据端到端测试 (Real data pipeline end-to-end)：
   - 52 个 plan_built 候选与 104 条模拟记录全量对齐；
   - 首个到达延迟 1053.6415s、中位数 1178.4505s、末个 1280.4505s；
   - 早期空跑规范区块 10241 个 (ready 82958786 至首候选 82969027)，早期候选严格为 0；
   - 60s 桶与 300s 桶划分，n < 5 显式标 DEGENERATE；
   - 9 笔 E->S 跃迁在到达时间上聚集在 13.6737s 时间窗内；
   - 最大 2 个到达瞬间利润合计占 q1 全部毛利的 86.1751%，两瞬间间隔 0.499334s；
   - 末 5 分钟占全部毛利的 100.0%，首 5 分钟毛利为 $0.00 (分母=0 DEGENERATE，无法计算倍数换算)；
   - 与只读基线精确吻合 (差值 <= 1E-18)；
   - 包含 9c git 语义文档化与 SHA256 检验。
2. 回归与异常测试 (Meaningful regressions)：
   - missing timestamp: detected_at_utc 缺失拒绝隐式置 0；
   - future timestamp: detected_at_utc 异常超前报警；
   - bool timestamp: detected_at_utc 为布尔值报警；
   - clockmix: 单调时钟与墙上时钟逆序或漂移异常检测；
   - matching identity: executor 不匹配报警；
   - dupe conflict: candidate_seq / order_id / quote_block 重复冲突报警；
   - raw pad: ArbExecuted topics 数量非 3、非 clean 0 填充或 data 非 4 full words 报警；
   - missing units: quote token 缺少 decimals 精度定义时拒绝默认推断 0/1，标记无法折算；
   - degenerate detection: 样本量 n < 5 标为 DEGENERATE。

严格遵循规范：无文件删除 (无 unlink/rmtree/remove)，测试临时目录使用 mkdtemp 并保留。
"""

import os
import json
import tempfile
import pytest
from decimal import Decimal
from typing import Dict, Any

from tools.chain_census.t007_opportunity_arrival import (
    KNOWN_EXECUTOR,
    TOPIC0_ARB_EXECUTED,
    TOPIC0_ARB_SKIPPED,
    COMMIT_9C,
    BASELINE_FACTS,
    run_opportunity_arrival_pipeline,
    validate_clock_domains,
    parse_shadow_candidates,
    parse_simulation_and_abi,
    build_arrival_analysis,
    compare_with_readonly_baselines,
    verify_source9c_git,
    DEFAULT_STOPPED_DIR,
    DEFAULT_PARTIAL_RAW,
    DEFAULT_ROUTE_COHORTS,
    DEFAULT_STOPPED_WINDOW,
    DEFAULT_PLAN_CONFIG,
    DEFAULT_SOURCE9C_REPO,
    DEFAULT_OUT_DIR,
)


def test_real_data_pipeline_end_to_end():
    """测试在真实环境数据下的端到端流水线执行与所有指标一致性。"""
    summary = run_opportunity_arrival_pipeline(
        stopped_dir=DEFAULT_STOPPED_DIR,
        partial_raw_path=DEFAULT_PARTIAL_RAW,
        route_cohorts_path=DEFAULT_ROUTE_COHORTS,
        stopped_window_path=DEFAULT_STOPPED_WINDOW,
        plan_config_path=DEFAULT_PLAN_CONFIG,
        repo9c_dir=DEFAULT_SOURCE9C_REPO,
        out_dir=DEFAULT_OUT_DIR,
    )

    arr = summary["arrival_analysis"]

    # 1. 候选总数必须严格为 52
    assert arr["total_candidates"] == 52, f"候选总数不为 52: {arr['total_candidates']}"

    # 2. 首个、中位数、末个候选到达延迟核对
    assert abs(arr["first_arrival_dt_s"] - 1053.6414821147919) < 1e-4, f"首个候选到达延迟不匹配: {arr['first_arrival_dt_s']}"
    assert abs(arr["median_arrival_dt_s"] - 1178.450485944748) < 1e-4, f"中位数到达延迟不匹配: {arr['median_arrival_dt_s']}"
    assert abs(arr["last_arrival_dt_s"] - 1280.4505064487457) < 1e-4, f"末个候选到达延迟不匹配: {arr['last_arrival_dt_s']}"

    # 3. 早期空跑诊断核对 (82958786 至 82969027)
    early = arr["early_canonical_silence"]
    assert early["silence_blocks_count"] == 10241, f"空跑区块数不为 10241: {early['silence_blocks_count']}"
    assert early["first_candidate_seq"] == 1

    # 4. 60s 桶与 300s 桶聚合核对
    assert arr["degenerate_60s_count"] == 24, f"60s 桶退化数不匹配: {arr['degenerate_60s_count']}"
    assert arr["degenerate_300s_count"] == 4, f"300s 桶退化数不匹配: {arr['degenerate_300s_count']}"

    # 桶 19 ([1140, 1200)s) 聚集了 48 个候选
    b19 = [b for b in arr["buckets_60s"] if b["bucket_index"] == 19][0]
    assert b19["candidate_count"] == 48
    assert b19["is_degenerate"] is False
    assert b19["degenerate_label"] == "CERTIFIED"
    assert b19["q1_e"] == 40
    assert b19["q1_s"] == 8

    # 5. 9 笔 E->S 跃迁时间聚集
    e_to_s = arr["e_to_s_clustering"]
    assert e_to_s["count"] == 9, f"E->S 跃迁数不为 9: {e_to_s['count']}"
    assert abs(e_to_s["clustering_span_s"] - 13.6737) < 1e-3, f"E->S 聚集跨度不匹配: {e_to_s['clustering_span_s']}"

    # 6. 最大 2 个到达瞬间
    top2 = arr["largest_2_instants"]
    assert top2["top1"]["seq"] == 2
    assert top2["top2"]["seq"] == 3
    assert abs(top2["time_delta_between_top2_s"] - 0.499334454536438) < 1e-6
    assert abs(Decimal(top2["fraction_of_total_gross_pct"]) - Decimal("86.17511400611484646700508759")) < Decimal("1e-4")

    # 7. 首 5 分钟 vs 末 5 分钟条件毛利
    fl5 = arr["first_vs_last_5min"]
    assert fl5["first_5m"]["candidate_count"] == 0
    assert fl5["first_5m"]["is_degenerate"] is True
    assert Decimal(fl5["first_5m"]["q1_conditional_gross_usd"]) == Decimal(0)
    assert fl5["last_5m_before_last_progress"]["candidate_count"] == 51
    assert fl5["last_5m_before_last_progress"]["is_degenerate"] is False
    assert Decimal(fl5["last_5m_q1_fraction_pct"]) == Decimal("100")
    assert Decimal(fl5["last_5m_q2_fraction_pct"]) == Decimal("100")
    assert "DEGENERATE" in fl5["ratio_verdict"]

    # 8. 未测引擎尾部
    tail = arr["unmeasured_engine_tail"]
    assert abs(tail["unmeasured_tail_duration_s"] - 27.59359335899353) < 1e-5
    assert tail["tail_classification"] == "UNMEASURED_ENGINE_TAIL"

    # 9. 与只读基线精确对齐
    comp = summary["baseline_comparison"]
    assert comp["matches"] is True, f"基线比对不吻合: {comp['differences']}"
    assert Decimal(comp["q1_gross_diff"]) <= Decimal("1E-18")
    assert Decimal(comp["q2_gross_diff"]) <= Decimal("1E-18")

    # 10. 9c git 与时钟域验证
    assert summary["clock_domain_valid"] is True
    assert summary["source9c_verification"]["commit_verified"] is True
    assert summary["anomalies_count"] == 0


def test_regression_missing_timestamp():
    """回归测试：缺少 detected_at_utc 时，拒绝隐式置 0，报告异常。"""
    temp_dir = tempfile.mkdtemp(prefix="t007r_test_missing_ts_")
    cand_file = os.path.join(temp_dir, "shadow_candidates.jsonl")

    # 构造缺少 detected_at_utc 的 plan_built 行
    cand_line = {
        "candidate_seq": 1,
        "record": "plan_built",
        "order_id": "order-1",
        "quote_block": 100,
        "run_context": {"executor_address": KNOWN_EXECUTOR},
        "candidate_order": {},  # 缺失 detected_at_utc
        "plan": {"tokenQuote": "0xquote", "minProfit": "0x1", "direction": 1},
    }
    with open(cand_file, "w", encoding="utf-8") as f:
        f.write(json.dumps(cand_line) + "\n")

    plans, _, anomalies = parse_shadow_candidates(cand_file)
    assert any("detected_at_utc 缺失" in a for a in anomalies)


def test_regression_future_timestamp():
    """回归测试：detected_at_utc 异常超前 (未来时间戳) 时报告异常。"""
    temp_dir = tempfile.mkdtemp(prefix="t007r_test_future_ts_")
    cand_file = os.path.join(temp_dir, "shadow_candidates.jsonl")

    cand_line = {
        "candidate_seq": 1,
        "record": "plan_built",
        "order_id": "order-future",
        "quote_block": 100,
        "run_context": {"executor_address": KNOWN_EXECUTOR},
        "candidate_order": {"detected_at_utc": BASELINE_FACTS["finished_epoch"] + 1000.0},
        "plan": {"tokenQuote": "0xquote", "minProfit": "0x1", "direction": 1},
    }
    with open(cand_file, "w", encoding="utf-8") as f:
        f.write(json.dumps(cand_line) + "\n")

    plans, _, anomalies = parse_shadow_candidates(cand_file)
    assert any("未来时间戳" in a for a in anomalies)


def test_regression_bool_timestamp():
    """回归测试：detected_at_utc 为布尔值 (如 True) 时必须拒绝并报告异常。"""
    temp_dir = tempfile.mkdtemp(prefix="t007r_test_bool_ts_")
    cand_file = os.path.join(temp_dir, "shadow_candidates.jsonl")

    cand_line = {
        "candidate_seq": 1,
        "record": "plan_built",
        "order_id": "order-bool",
        "quote_block": 100,
        "run_context": {"executor_address": KNOWN_EXECUTOR},
        "candidate_order": {"detected_at_utc": True},  # 布尔伪时间戳
        "plan": {"tokenQuote": "0xquote", "minProfit": "0x1", "direction": 1},
    }
    with open(cand_file, "w", encoding="utf-8") as f:
        f.write(json.dumps(cand_line) + "\n")

    plans, _, anomalies = parse_shadow_candidates(cand_file)
    assert any("布尔值" in a for a in anomalies)


def test_regression_clockmix():
    """回归测试：单调时钟逆序或与墙上时钟发生异常漂移时报警。"""
    # 模拟单调时钟倒退
    is_valid, anomalies = validate_clock_domains(
        ready_wall=100.0,
        ready_elapsed=10.0,
        last_prog_wall=200.0,
        last_prog_elapsed=5.0,  # 倒退: 5.0 < 10.0
        timestamps_wall=[150.0]
    )
    assert is_valid is False
    assert any("单调时钟倒退" in a for a in anomalies)

    # 模拟时间戳包含布尔值
    is_valid2, anomalies2 = validate_clock_domains(
        ready_wall=100.0,
        ready_elapsed=10.0,
        last_prog_wall=200.0,
        last_prog_elapsed=110.0,
        timestamps_wall=[True]  # 布尔时间戳
    )
    assert is_valid2 is False
    assert any("布尔型伪时间戳" in a for a in anomalies2)


def test_regression_matching_identity():
    """回归测试：executor 地址不匹配时报警。"""
    temp_dir = tempfile.mkdtemp(prefix="t007r_test_identity_")
    cand_file = os.path.join(temp_dir, "shadow_candidates.jsonl")

    cand_line = {
        "candidate_seq": 1,
        "record": "plan_built",
        "order_id": "order-fake",
        "quote_block": 100,
        "run_context": {"executor_address": "0x1111111111111111111111111111111111111111"},
        "candidate_order": {"detected_at_utc": 1791426000.0},
        "plan": {"tokenQuote": "0xquote", "minProfit": "0x1", "direction": 1},
    }
    with open(cand_file, "w", encoding="utf-8") as f:
        f.write(json.dumps(cand_line) + "\n")

    plans, _, anomalies = parse_shadow_candidates(cand_file)
    assert any("executor_address 不匹配" in a for a in anomalies)


def test_regression_dupe_conflict():
    """回归测试：candidate_seq、order_id 或 quote_block 重复冲突时报警。"""
    temp_dir = tempfile.mkdtemp(prefix="t007r_test_dupe_")
    cand_file = os.path.join(temp_dir, "shadow_candidates.jsonl")

    cand1 = {
        "candidate_seq": 1,
        "record": "plan_built",
        "order_id": "order-dup",
        "quote_block": 100,
        "run_context": {"executor_address": KNOWN_EXECUTOR},
        "candidate_order": {"detected_at_utc": 1791426000.0},
        "plan": {"tokenQuote": "0xquote", "minProfit": "0x1", "direction": 1},
    }
    cand2 = {
        "candidate_seq": 1,  # 序列号重复
        "record": "plan_built",
        "order_id": "order-dup",
        "quote_block": 100,
        "run_context": {"executor_address": KNOWN_EXECUTOR},
        "candidate_order": {"detected_at_utc": 1791426001.0},
        "plan": {"tokenQuote": "0xquote", "minProfit": "0x1", "direction": 1},
    }
    with open(cand_file, "w", encoding="utf-8") as f:
        f.write(json.dumps(cand1) + "\n" + json.dumps(cand2) + "\n")

    plans, _, anomalies = parse_shadow_candidates(cand_file)
    assert any("重复冲突" in a for a in anomalies)


def test_regression_raw_pad():
    """回归测试：ArbExecuted topics 数量非 3 或非 clean 0 填充、data 非 4 words 时报警。"""
    temp_dir = tempfile.mkdtemp(prefix="t007r_test_raw_pad_")
    fillsim_file = os.path.join(temp_dir, "fillsim.jsonl")
    tracegas_file = os.path.join(temp_dir, "tracegas.jsonl")

    # 1. 模拟 topics 格式异常 (非 clean 0 填充)
    dirty_topic1 = "0x" + "1" * 24 + "5fc5360d0400a0fd4f2af552add042d716f1d168"
    clean_topic2 = "0x" + "0" * 24 + "0bd7d308f8e1639fab988df18a8011f41eacad73"
    ev_dirty = {
        "raw": {
            "topics": [TOPIC0_ARB_EXECUTED, dirty_topic1, clean_topic2],
            "data": "0x" + "0" * 256,
        }
    }
    f_line = {
        "candidate_seq": 1,
        "quote_block": 100,
        "target_block": 101,
        "target_block_hash": "0xabc",
        "calldata": "0x12",
        "events": [ev_dirty],
    }
    t_line = {
        "call_data_sha256": "6b51d431df5d7f141cbececcf79edf3dd861c5770008581e19eb452b46765ff6",
        "block_hash": "0xabc",
        "rpc_ok": True,
        "gas_status": "VALID",
    }
    with open(fillsim_file, "w", encoding="utf-8") as f:
        f.write(json.dumps(f_line) + "\n")
    with open(tracegas_file, "w", encoding="utf-8") as f:
        f.write(json.dumps(t_line) + "\n")

    plans = {
        1: {
            "candidate_seq": 1,
            "order_id": "ord-1",
            "candidate_order": {"detected_at_utc": 1000.0},
            "plan": {"tokenQuote": "0x5fc5360d0400a0fd4f2af552add042d716f1d168"},
        }
    }
    _, _, _, anomalies = parse_simulation_and_abi(fillsim_file, tracegas_file, plans, {})
    assert any("非 clean 0 填充" in a for a in anomalies)


def test_regression_missing_units():
    """回归测试：quote token 缺少 decimals 定义时拒绝默认推断 0/1，标记无法折算。"""
    temp_dir = tempfile.mkdtemp(prefix="t007r_test_missing_units_")
    fillsim_file = os.path.join(temp_dir, "fillsim.jsonl")
    tracegas_file = os.path.join(temp_dir, "tracegas.jsonl")

    clean_t1 = "0x" + "0" * 24 + "unknownquote00000000000000000000000000"
    clean_t2 = "0x" + "0" * 24 + "0bd7d308f8e1639fab988df18a8011f41eacad73"
    ev = {
        "raw": {
            "topics": [TOPIC0_ARB_EXECUTED, clean_t1, clean_t2],
            "data": "0x" + "0" * 256,
        }
    }
    f_line = {
        "candidate_seq": 1,
        "quote_block": 100,
        "target_block": 101,
        "target_block_hash": "0xabc",
        "calldata": "0x12",
        "events": [ev],
    }
    t_line = {
        "call_data_sha256": "6b51d431df5d7f141cbececcf79edf3dd861c5770008581e19eb452b46765ff6",
        "block_hash": "0xabc",
        "rpc_ok": True,
        "gas_status": "VALID",
    }
    with open(fillsim_file, "w", encoding="utf-8") as f:
        f.write(json.dumps(f_line) + "\n")
    with open(tracegas_file, "w", encoding="utf-8") as f:
        f.write(json.dumps(t_line) + "\n")

    plans = {
        1: {
            "candidate_seq": 1,
            "order_id": "ord-1",
            "candidate_order": {"detected_at_utc": 1000.0},
            "plan": {"tokenQuote": "0xunknownquote00000000000000000000000000"},
        }
    }
    sim_res, _, _, _ = parse_simulation_and_abi(fillsim_file, tracegas_file, plans, {})
    res = sim_res[(1, 1)]
    assert res["conditional_usd"] is None
    assert "缺少精度定义" in res["usd_unconvertible_reason"]


def test_degenerate_detection_and_exclusion():
    """测试时间桶样本量 n < 5 显式标 DEGENERATE，并被排除出总判认证。"""
    plans = {
        1: {
            "candidate_seq": 1,
            "order_id": "ord-1",
            "quote_block": 100,
            "now_unix": 1010.0,
            "candidate_order": {"detected_at_utc": 1010.0},
            "plan": {"tokenQuote": "0xquote", "minProfit": "0x1"},
        }
    }
    sim_res = {
        (1, 1): {"status": "E", "raw_profit_native": 100, "conditional_usd": Decimal(10)},
        (1, 2): {"status": "S", "raw_profit_native": None, "conditional_usd": Decimal(0)},
    }
    # ready_wall = 1000.0, dt = 10s (落入 60s 桶 0)
    analysis = build_arrival_analysis(
        plans, sim_res, ready_wall=1000.0, last_prog_wall=1100.0, finished_epoch=1110.0
    )
    b0 = analysis["buckets_60s"][0]
    assert b0["candidate_count"] == 1
    assert b0["is_degenerate"] is True
    assert b0["degenerate_label"] == "DEGENERATE"
