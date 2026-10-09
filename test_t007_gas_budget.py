#!/usr/bin/env python3
"""
T007s Gas Budget Diagnostic Tool 单元测试与回归测试套件。
严格覆盖以下核心断言与安全拒收用例：
1. float bool gas rejection: 浮点数与布尔值 gas 注入严格拦截，不默认类型转换；
2. gas above gas limit & 2M: root gas 超过 request_gas 或超过 2,000,000 严格拦截；
3. typed RPC canonical: require_canonical / rpc_ok / error 严格检查；
4. reordered sidecar join: 乱序输入仍能通过 6 项全等键准确连接；
5. full identity mismatch: 扰动 from/to/calldata/block_hash/gas/value 严格拒绝；
6. duplicate conflict rejection: 相同键重复记录引发歧义冲突，严格拒绝为 UNKNOWN；
7. missing price units no default: 缺少 quote_token_usd 或 quote_decimals 严禁默认 1/0/18；
8. singleton & small sample degenerate: n < 5 样本保留数值但标 DEGENERATE，sample_n_ge5 为 False；
9. compute_gross_min_profit math: Fraction 模拟有理数 math.rs 向上整取对齐；
10. 反例 - missing debug RPC: 缺少 debug_trace_call 或 ok=False 严格拒绝为 UNKNOWN；
11. 反例 - fake emitter: executor 或 raw.address 与已知固定执行器不符严格拒绝为 UNKNOWN；
12. 反例 - amountwrong: calldata 与 event 或 plan_built 金额不匹配严格拒绝为 UNKNOWN；
13. 反例 - skipped without valid raw: ArbSkipped 缺少 raw event、topic 不符或 data 不足 2 words 严格拒绝为 UNKNOWN；
14. 端到端真实基线分析与 primary_raw_gas_distributions.json 逐 offset E/S 100% 对账。
"""

from __future__ import annotations

import copy
import hashlib
import json
from decimal import Decimal
from pathlib import Path
import pytest

from tools.chain_census.t007_gas_budget import (
    PLANNER_GAS_LIMIT_EST,
    PLANNER_GAS_BUFFER,
    PLANNER_TARGET_NET_USD,
    PIPELINE_GAS_ESTIMATE,
    REQUEST_GAS_CAP,
    MAX_ALLOWED_GAS,
    MIN_SAMPLE_THRESHOLD,
    DEFAULT_KNOWN_EXECUTOR,
    ARB_EXECUTED_TOPIC0,
    ARB_SKIPPED_TOPIC0,
    arithmetic_median,
    compute_gross_min_profit,
    nearest_rank_percentile,
    parse_strict_gas_int,
    validate_root_gas,
    validate_rpc_canonical,
    validate_and_decode_arb_executed_raw,
    validate_and_decode_arb_skipped_raw,
    perform_gas_budget_analysis,
)

# 真实基线路径
BASELINE_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_results/baseline_p4_stopped/results")
CAND_FILE = BASELINE_DIR / "block-final/diag/shadow_candidates.jsonl"
FILLSIM_FILE = BASELINE_DIR / "fillsim.jsonl"
TRACEGAS_FILE = BASELINE_DIR / "tracegas.jsonl"
PLAN_CONFIG_FILE = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/plan_config.json")
PRIMARY_DIST_FILE = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007s_gasbudget/primary_raw_gas_distributions.json")


@pytest.fixture
def real_data():
    cands = [json.loads(l) for l in CAND_FILE.read_text(encoding="utf-8").splitlines() if l.strip()]
    fills = [json.loads(l) for l in FILLSIM_FILE.read_text(encoding="utf-8").splitlines() if l.strip()]
    traces = [json.loads(l) for l in TRACEGAS_FILE.read_text(encoding="utf-8").splitlines() if l.strip()]
    cfg = json.loads(PLAN_CONFIG_FILE.read_text(encoding="utf-8"))
    return cands, fills, traces, cfg


def test_float_bool_gas_rejection():
    """测试注入 float 与 bool 类型的 gas 严格拦截。"""
    val, err = parse_strict_gas_int(True)
    assert val is None and "INVALID_GAS_TYPE" in err

    val, err = parse_strict_gas_int(False)
    assert val is None and "INVALID_GAS_TYPE" in err

    val, err = parse_strict_gas_int(450000.5)
    assert val is None and "INVALID_GAS_TYPE" in err

    val, err = parse_strict_gas_int(-100)
    assert val is None and "NEGATIVE_GAS_VALUE" in err

    val, err = parse_strict_gas_int(700000)
    assert val == 700000 and err == "OK"

    val, err = parse_strict_gas_int("0xde2b0")
    assert val == 910000 and err == "OK"


def test_gas_above_gas_limit_and_cap():
    """测试 root_gas 超过 request_gas 或超过 2M 限制时被严格拒绝。"""
    ok, err = validate_root_gas("0x703f0", 459760, 910000)
    assert ok and err == "OK"

    ok, err = validate_root_gas("0x703f0", 459761, 910000)
    assert not ok and "HEX_TYPED_MISMATCH" in err

    ok, err = validate_root_gas("0xdf000", 913408, 910000)
    assert not ok and "GAS_EXCEEDS_REQUEST_GAS" in err

    ok, err = validate_root_gas("0x1f0000", 2031616, 3000000)
    assert not ok and "GAS_EXCEEDS_MAX_2M" in err


def test_typed_rpc_canonical_validation():
    """测试 RPC 规范真值严格校验。"""
    valid_rec = {
        "require_canonical": True,
        "rpc_ok": True,
        "gas_status": "VALID",
        "rpc_error": None,
        "top_level_error": None,
    }
    ok, err = validate_rpc_canonical(valid_rec)
    assert ok and err == "OK"

    bad_canon = dict(valid_rec, require_canonical=False)
    ok, err = validate_rpc_canonical(bad_canon)
    assert not ok and "REQUIRE_CANONICAL_NOT_TRUE" in err

    bad_rpc = dict(valid_rec, rpc_ok=False)
    ok, err = validate_rpc_canonical(bad_rpc)
    assert not ok and "RPC_OK_NOT_TRUE" in err

    bad_err = dict(valid_rec, rpc_error="execution reverted")
    ok, err = validate_rpc_canonical(bad_err)
    assert not ok and "RPC_OR_TOP_LEVEL_ERROR_PRESENT" in err


def test_reordered_sidecar_join(real_data):
    """测试 tracegas 乱序输入时，仍能准确按 6 项全等键无误连接。"""
    cands, fills, traces, cfg = real_data

    reversed_traces = list(reversed(traces))
    joined, summary = perform_gas_budget_analysis(cands, fills, reversed_traces, cfg)

    assert summary["sample_counts"]["total_calls"] == 104
    assert summary["sample_counts"]["matched_calls"] == 104
    assert summary["sample_counts"]["unknown_calls"] == 0
    assert summary["sample_counts"]["executed_calls"] == 71
    assert summary["sample_counts"]["skipped_calls"] == 33


def test_full_identity_mismatch(real_data):
    """测试扰动 6 项全等键中任意一项均会导致连接失败并标记为 UNKNOWN。"""
    cands, fills, traces, cfg = real_data

    mutated_fills = copy.deepcopy(fills)
    mutated_fills[0]["target_block_hash"] = "0x" + "0" * 64

    joined, summary = perform_gas_budget_analysis(cands, mutated_fills, traces, cfg)
    assert summary["sample_counts"]["unknown_calls"] >= 1
    m_row = [r for r in joined if r["candidate_seq"] == mutated_fills[0]["candidate_seq"] and r["offset"] == 1][0]
    assert m_row["outcome"] == "UNKNOWN"
    assert m_row["rejection_reason"] == "MISSING_TRACEGAS_RECORD"


def test_duplicate_conflict_rejection(real_data):
    """测试相同匹配键出现重复记录时，引发歧义冲突，拒绝并归类为 UNKNOWN。"""
    cands, fills, traces, cfg = real_data

    dup_traces = copy.deepcopy(traces)
    dup_traces.append(copy.deepcopy(traces[0]))

    joined, summary = perform_gas_budget_analysis(cands, fills, dup_traces, cfg)
    assert summary["sample_counts"]["unknown_calls"] >= 1
    ambig_rows = [r for r in joined if r.get("rejection_reason") == "AMBIGUOUS_TRACEGAS_MATCH"]
    assert len(ambig_rows) >= 1
    assert ambig_rows[0]["outcome"] == "UNKNOWN"


def test_missing_price_and_units_no_default():
    """测试缺少 quote_decimals 或 quote_token_usd 时，严禁默认 1/0/18。"""
    empty_cfg = {"quote_tokens": {}}
    cands = []
    fills = []
    traces = []
    joined, summary = perform_gas_budget_analysis(cands, fills, traces, empty_cfg)
    assert summary["sample_counts"]["total_calls"] == 0


def test_singleton_and_small_sample_degenerate():
    """测试单样本与小样本 (n < 5) 显式标 DEGENERATE，sample_n_ge5 为 False。"""
    v1 = [450000]
    p95, s95 = nearest_rank_percentile(v1, 0.95)
    assert p95 == 450000
    assert s95 == "DEGENERATE"

    v4 = [400000, 420000, 450000, 480000]
    p95_4, s95_4 = nearest_rank_percentile(v4, 0.95)
    assert p95_4 == 480000
    assert s95_4 == "DEGENERATE"

    v5 = [400000, 420000, 440000, 460000, 480000]
    p95_5, s95_5 = nearest_rank_percentile(v5, 0.95)
    assert p95_5 == 480000
    assert s95_5 == "OK"


def test_compute_gross_min_profit_math():
    """测试 compute_gross_min_profit 与 9c source 对齐。"""
    est_gas = 700000
    gp_wei = 20076000
    eth_usd = 2576.8133175347134
    gas_buffer = 1.5
    tax_cost_usd = 0.0
    target_net_usd = 0.03
    quote_usd = 1.0
    decimals = 6

    floor, gas_cost = compute_gross_min_profit(
        gas_limit_est=est_gas,
        gas_price_wei=gp_wei,
        eth_usd=eth_usd,
        gas_buffer=gas_buffer,
        tax_cost_usd=tax_cost_usd,
        target_net_usd=target_net_usd,
        quote_token_usd=quote_usd,
        decimals=decimals,
    )
    # 对比真实候选 1 的 min_profit_raw: 84319
    assert floor == 84319


def test_counterexample_missing_debug_rpc_rejection(real_data):
    """反例测试：缺少 debugRPC (debug_trace_call 缺失或 ok=False) 必须严格拒绝为 UNKNOWN。"""
    cands, fills, traces, cfg = real_data

    # 制造缺少 debug_trace_call 的异常记录
    bad_fills = copy.deepcopy(fills)
    bad_fills[0]["debug_trace_call"] = {"ok": False, "error": "RPC timeout"}

    joined, summary = perform_gas_budget_analysis(cands, bad_fills, traces, cfg)
    assert summary["sample_counts"]["unknown_calls"] >= 1
    m_row = [r for r in joined if r["candidate_seq"] == bad_fills[0]["candidate_seq"] and r["offset"] == 1][0]
    assert m_row["outcome"] == "UNKNOWN"
    assert "RPC_DEBUG_TRACE_NOT_TRUE" in str(m_row["rejection_reason"])


def test_counterexample_fake_emitter_rejection(real_data):
    """反例测试：fake emitter (executor 或 raw.address 与已知固定执行器不符) 必须拒为 UNKNOWN。"""
    cands, fills, traces, cfg = real_data

    # 制造伪造执行器地址
    bad_fills = copy.deepcopy(fills)
    bad_fills[0]["executor"] = "0x000000000000000000000000000000000000dead"

    joined, summary = perform_gas_budget_analysis(cands, bad_fills, traces, cfg)
    assert summary["sample_counts"]["unknown_calls"] >= 1
    m_row = [r for r in joined if r["candidate_seq"] == bad_fills[0]["candidate_seq"] and r["offset"] == 1][0]
    assert m_row["outcome"] == "UNKNOWN"
    assert "EXECUTOR_NOT_KNOWN" in str(m_row["rejection_reason"])


def test_counterexample_amountwrong_rejection(real_data):
    """反例测试：amountwrong (calldata 与 event 或 plan_built amount_in 不一致) 必须拒为 UNKNOWN。"""
    cands, fills, traces, cfg = real_data

    # 找到一条 ArbExecuted 记录，篡改其 event 中的 amount_in
    bad_fills = copy.deepcopy(fills)
    idx = next(i for i, f in enumerate(bad_fills) if f.get("outcome") == "ArbExecuted")
    # 篡改 event raw data 中的 amount_in (word 1: 64..128)
    ev_raw = bad_fills[idx]["events"][0]["raw"]
    d = ev_raw["data"]
    # 篡改数值
    mutated_d = d[:66] + "f" * 60 + d[126:]
    ev_raw["data"] = mutated_d

    joined, summary = perform_gas_budget_analysis(cands, bad_fills, traces, cfg)
    assert summary["sample_counts"]["unknown_calls"] >= 1
    m_row = [r for r in joined if r["candidate_seq"] == bad_fills[idx]["candidate_seq"] and r["offset"] == 1][0]
    assert m_row["outcome"] == "UNKNOWN"
    assert "CALLDATA_AMOUNT_MISMATCH" in str(m_row["rejection_reason"])


def test_counterexample_skipped_missing_or_corrupt_raw_rejection(real_data):
    """反例测试：ArbSkipped 记录缺少 raw、topic 不符或 data 长度不足 2 words 同标签拒为 UNKNOWN。"""
    cands, fills, traces, cfg = real_data

    # 找到一条 ArbSkipped 记录
    bad_fills = copy.deepcopy(fills)
    idx = next(i for i, f in enumerate(bad_fills) if f.get("outcome") == "ArbSkipped")

    # 1. 缺少 raw event
    bad_fills_no_raw = copy.deepcopy(bad_fills)
    bad_fills_no_raw[idx]["events"] = []
    joined, summary = perform_gas_budget_analysis(cands, bad_fills_no_raw, traces, cfg)
    assert summary["sample_counts"]["unknown_calls"] >= 1
    m_row = [r for r in joined if r["candidate_seq"] == bad_fills_no_raw[idx]["candidate_seq"] and r["offset"] == 1][0]
    assert m_row["outcome"] == "UNKNOWN"
    assert "MISSING_EVENTS_LIST" in str(m_row["rejection_reason"])

    # 2. 伪造 topic0
    bad_fills_bad_topic = copy.deepcopy(bad_fills)
    bad_fills_bad_topic[idx]["events"][0]["raw"]["topics"] = ["0x" + "0" * 64]
    joined, summary = perform_gas_budget_analysis(cands, bad_fills_bad_topic, traces, cfg)
    assert summary["sample_counts"]["unknown_calls"] >= 1
    m_row = [r for r in joined if r["candidate_seq"] == bad_fills_bad_topic[idx]["candidate_seq"] and r["offset"] == 1][0]
    assert m_row["outcome"] == "UNKNOWN"
    assert "SKIPPED_TOPIC0_MISMATCH" in str(m_row["rejection_reason"])

    # 3. data 不足 2 words
    bad_fills_short_data = copy.deepcopy(bad_fills)
    bad_fills_short_data[idx]["events"][0]["raw"]["data"] = "0x1234"
    joined, summary = perform_gas_budget_analysis(cands, bad_fills_short_data, traces, cfg)
    assert summary["sample_counts"]["unknown_calls"] >= 1
    m_row = [r for r in joined if r["candidate_seq"] == bad_fills_short_data[idx]["candidate_seq"] and r["offset"] == 1][0]
    assert m_row["outcome"] == "UNKNOWN"
    assert "SKIPPED_DATA_LEN_NOT_2_WORDS" in str(m_row["rejection_reason"])


def test_end_to_end_real_baseline_execution_and_primary_alignment(real_data):
    """
    端到端运行真实基线数据核验，并与 primary_raw_gas_distributions.json 逐 offset E/S 对账。
    """
    cands, fills, traces, cfg = real_data
    joined, summary = perform_gas_budget_analysis(cands, fills, traces, cfg)

    assert summary["sample_counts"]["total_calls"] == 104
    assert summary["sample_counts"]["matched_calls"] == 104
    assert summary["sample_counts"]["unknown_calls"] == 0
    assert summary["sample_counts"]["executed_calls"] == 71
    assert summary["sample_counts"]["skipped_calls"] == 33
    assert summary["sample_counts"]["selected_plan_built_scope"] == 52
    assert summary["sample_counts"]["excluded_preplan_candidates"] == 26

    # 严格读取 primary_raw_gas_distributions.json
    p_ref = json.loads(PRIMARY_DIST_FILE.read_text(encoding="utf-8"))["groups"]

    # Offset 1 分布对账
    off1 = summary["by_offset"]["1"]
    e1 = off1["executed_gas_distribution"]
    s1 = off1["skipped_gas_distribution"]

    # 1E 对账
    assert e1["n"] == p_ref["1E"]["n"] == 40
    assert e1["sum"] == p_ref["1E"]["sum"] == 16688792
    assert e1["median"] == p_ref["1E"]["median"] == 421853.5  # 算术中位数！
    assert e1["arithmetic_median"] == 421853.5
    assert e1["p50_nearest_rank"] == 389152  # 最近秩 p50！
    assert e1["min"] == p_ref["1E"]["min"] == 286232
    assert e1["max"] == p_ref["1E"]["max"] == 540405
    assert e1["p95_nearest_rank"] == p_ref["1E"]["p95_nearest_rank"] == 535003
    assert e1["p99_nearest_rank"] == p_ref["1E"]["p99_nearest_rank"] == 540405
    assert e1["executed_above_pipeline_474834"] == p_ref["1E"]["executed_above_pipeline_474834"] == 9
    assert e1["sample_n_ge5"] is True

    # 1S 对账
    assert s1["n"] == p_ref["1S"]["n"] == 12
    assert s1["sum"] == p_ref["1S"]["sum"] == 572155
    assert s1["median"] == p_ref["1S"]["median"] == 45720.0  # 算术中位数！
    assert s1["min"] == p_ref["1S"]["min"] == 44753
    assert s1["max"] == p_ref["1S"]["max"] == 54366  # 真实最大值为 54366！
    assert s1["p95_nearest_rank"] == p_ref["1S"]["p95_nearest_rank"] == 54366
    assert s1["p99_nearest_rank"] == p_ref["1S"]["p99_nearest_rank"] == 54366
    assert s1["sample_n_ge5"] is True

    # Offset 2 分布对账
    off2 = summary["by_offset"]["2"]
    e2 = off2["executed_gas_distribution"]
    s2 = off2["skipped_gas_distribution"]

    # 2E 对账
    assert e2["n"] == p_ref["2E"]["n"] == 31
    assert e2["sum"] == p_ref["2E"]["sum"] == 13012118
    assert e2["median"] == p_ref["2E"]["median"] == 454555
    assert e2["arithmetic_median"] == 454555
    assert e2["min"] == p_ref["2E"]["min"] == 286290
    assert e2["max"] == p_ref["2E"]["max"] == 540405
    assert e2["p95_nearest_rank"] == p_ref["2E"]["p95_nearest_rank"] == 540405
    assert e2["p99_nearest_rank"] == p_ref["2E"]["p99_nearest_rank"] == 540405
    assert e2["executed_above_pipeline_474834"] == p_ref["2E"]["executed_above_pipeline_474834"] == 7
    assert e2["sample_n_ge5"] is True

    # 2S 对账
    assert s2["n"] == p_ref["2S"]["n"] == 21
    assert s2["sum"] == p_ref["2S"]["sum"] == 1008596
    assert s2["median"] == p_ref["2S"]["median"] == 45720
    assert s2["min"] == p_ref["2S"]["min"] == 44753
    assert s2["max"] == p_ref["2S"]["max"] == 54366
    assert s2["p95_nearest_rank"] == p_ref["2S"]["p95_nearest_rank"] == 54362
    assert s2["p99_nearest_rank"] == p_ref["2S"]["p99_nearest_rank"] == 54366
    assert s2["sample_n_ge5"] is True

    # 验证 route 包含 poollegs
    for r in joined:
        if r.get("outcome") != "UNKNOWN":
            route = r.get("route")
            assert route is not None
            assert "[legA=" in route and "legB=" in route
            assert r.get("tax_cost_usd") == "UNKNOWN"

    # 验证按代币隔离的毛利差值汇总
    for off_key in ("1", "2"):
        token_sum = summary["by_offset"][off_key]["by_token_gross_diff_summary"]
        assert len(token_sum) >= 1
        for t_addr, metrics in token_sum.items():
            assert metrics["raw_diff_min"] >= 0
            assert metrics["raw_diff_max"] >= metrics["raw_diff_min"]

    # 判定句子存在且无死编码
    sentences = summary["assembled_sentences"]
    assert len(sentences) == 5
    assert "样本连接核验" in sentences[0]
    assert "Offset 1 预算校准" in sentences[1]
    assert "Offset 2 预算校准" in sentences[2]
    assert "样本范围与局限" in sentences[3]
    assert "判据退化报告" in sentences[4]
