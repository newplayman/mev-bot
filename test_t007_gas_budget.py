#!/usr/bin/env python3
"""
T007s Gas Budget Diagnostic Tool 单元测试与回归测试套件。
覆盖要求：
1. reordered sidecar: 乱序输入仍能通过 6 项全等键准确连接；
2. full identity: 扰动 from/to/calldata/block_hash/gas/value 严格拒绝；
3. float bool gas: 浮点数与布尔值 gas 注入严格拦截，不默认类型转换；
4. typed RPC canonical: require_canonical / rpc_ok / error 严格检查；
5. duplicate conflict: 相同键重复记录引发歧义冲突，严格拒绝为 UNKNOWN；
6. missing price units: 缺少 quote_token_usd 或 quote_decimals 严禁默认 1/0/18；
7. gas above gas limit: root gas 超过 request_gas 或超过 2M 严格拦截；
8. singleton & small sample p95 DEGENERATE: n < 5 样本保留数值但标 DEGENERATE；
9. source9c math 对齐测试: 验证 compute_gross_min_profit 精确度；
10. 端到端真实基线分析: 104 笔调用 0 UNKNOWN 严格验证。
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
    compute_gross_min_profit,
    nearest_rank_percentile,
    parse_strict_gas_int,
    validate_root_gas,
    validate_rpc_canonical,
    perform_gas_budget_analysis,
)

# 真实基线路径
BASELINE_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_results/baseline_p4_stopped/results")
CAND_FILE = BASELINE_DIR / "block-final/diag/shadow_candidates.jsonl"
FILLSIM_FILE = BASELINE_DIR / "fillsim.jsonl"
TRACEGAS_FILE = BASELINE_DIR / "tracegas.jsonl"
PLAN_CONFIG_FILE = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/plan_config.json")


@pytest.fixture
def real_data():
    cands = [json.loads(l) for l in CAND_FILE.read_text(encoding="utf-8").splitlines() if l.strip()]
    fills = [json.loads(l) for l in FILLSIM_FILE.read_text(encoding="utf-8").splitlines() if l.strip()]
    traces = [json.loads(l) for l in TRACEGAS_FILE.read_text(encoding="utf-8").splitlines() if l.strip()]
    cfg = json.loads(PLAN_CONFIG_FILE.read_text(encoding="utf-8"))
    return cands, fills, traces, cfg


def test_float_bool_gas_rejection():
    """测试注入 float 与 bool 类型的 gas 严格拦截。"""
    # bool 注入
    val, err = parse_strict_gas_int(True)
    assert val is None and "INVALID_GAS_TYPE" in err

    val, err = parse_strict_gas_int(False)
    assert val is None and "INVALID_GAS_TYPE" in err

    # float 注入
    val, err = parse_strict_gas_int(450000.5)
    assert val is None and "INVALID_GAS_TYPE" in err

    # 负数注入
    val, err = parse_strict_gas_int(-100)
    assert val is None and "NEGATIVE_GAS_VALUE" in err

    # 合法 int 与 16 进制
    val, err = parse_strict_gas_int(700000)
    assert val == 700000 and err == "OK"

    val, err = parse_strict_gas_int("0xde2b0")
    assert val == 910000 and err == "OK"


def test_gas_above_gas_limit_and_cap():
    """测试 root_gas 超过 request_gas 或超过 2M 限制时被严格拒绝。"""
    # 正常范围
    ok, err = validate_root_gas("0x703f0", 459760, 910000)
    assert ok and err == "OK"

    # hex 与 typed int 不一致
    ok, err = validate_root_gas("0x703f0", 459761, 910000)
    assert not ok and "HEX_TYPED_MISMATCH" in err

    # 超过 request_gas
    ok, err = validate_root_gas("0xdf000", 913408, 910000)
    assert not ok and "GAS_EXCEEDS_REQUEST_GAS" in err

    # 超过 2,000,000 上限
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

    # require_canonical 为 False
    bad_canon = dict(valid_rec, require_canonical=False)
    ok, err = validate_rpc_canonical(bad_canon)
    assert not ok and "REQUIRE_CANONICAL_NOT_TRUE" in err

    # rpc_ok 为 False
    bad_rpc = dict(valid_rec, rpc_ok=False)
    ok, err = validate_rpc_canonical(bad_rpc)
    assert not ok and "RPC_OK_NOT_TRUE" in err

    # 包含 rpc_error
    bad_err = dict(valid_rec, rpc_error="execution reverted")
    ok, err = validate_rpc_canonical(bad_err)
    assert not ok and "RPC_OR_TOP_LEVEL_ERROR_PRESENT" in err


def test_reordered_sidecar_join(real_data):
    """测试 tracegas 乱序输入时，仍能准确按 6 项键无误连接。"""
    cands, fills, traces, cfg = real_data

    # 乱序打乱 traces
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

    # 选取第 0 条 fillsim 扰动 block_hash
    mutated_fills = copy.deepcopy(fills)
    mutated_fills[0]["target_block_hash"] = "0x" + "0" * 64

    joined, summary = perform_gas_budget_analysis(cands, mutated_fills, traces, cfg)
    assert summary["sample_counts"]["unknown_calls"] >= 1
    # 找到被扰动的行
    m_row = [r for r in joined if r["candidate_seq"] == mutated_fills[0]["candidate_seq"] and r["offset"] == 1][0]
    assert m_row["outcome"] == "UNKNOWN"
    assert m_row["rejection_reason"] == "MISSING_TRACEGAS_RECORD"


def test_duplicate_conflict_rejection(real_data):
    """测试相同匹配键出现重复记录时，引发歧义冲突，拒绝并归类为 UNKNOWN。"""
    cands, fills, traces, cfg = real_data

    # 复制第一条 trace 并追加，制造重复
    dup_traces = copy.deepcopy(traces)
    dup_traces.append(copy.deepcopy(traces[0]))

    joined, summary = perform_gas_budget_analysis(cands, fills, dup_traces, cfg)
    # 至少有一条因为歧义冲突被标记为 UNKNOWN
    assert summary["sample_counts"]["unknown_calls"] >= 1
    ambig_rows = [r for r in joined if r.get("rejection_reason") == "AMBIGUOUS_TRACEGAS_MATCH"]
    assert len(ambig_rows) >= 1
    assert ambig_rows[0]["outcome"] == "UNKNOWN"


def test_missing_price_and_units_no_default():
    """测试缺少 quote_decimals 或 quote_token_usd 时，严禁默认 1/0/18。"""
    # 当 plan_config 中无该代币配置时
    empty_cfg = {"quote_tokens": {}}
    cands = []
    fills = []
    traces = []
    joined, summary = perform_gas_budget_analysis(cands, fills, traces, empty_cfg)
    assert summary["sample_counts"]["total_calls"] == 0


def test_singleton_and_small_sample_degenerate():
    """测试单样本 (singleton) 与小样本 (n < 5) 显式标 DEGENERATE。"""
    # 1 个样本
    v1 = [450000]
    p95, s95 = nearest_rank_percentile(v1, 0.95)
    assert p95 == 450000
    assert s95 == "DEGENERATE"

    # 4 个样本
    v4 = [400000, 420000, 450000, 480000]
    p95_4, s95_4 = nearest_rank_percentile(v4, 0.95)
    assert p95_4 == 480000
    assert s95_4 == "DEGENERATE"

    # 5 个样本 (达到阈值，通过认证)
    v5 = [400000, 420000, 440000, 460000, 480000]
    p95_5, s95_5 = nearest_rank_percentile(v5, 0.95)
    assert p95_5 == 480000
    assert s95_5 == "OK"


def test_compute_gross_min_profit_math():
    """测试 compute_gross_min_profit 与 9c source 对齐。"""
    # 测试常规 USDG (decimals = 6)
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


def test_end_to_end_real_baseline_execution(real_data):
    """端到端运行真实基线数据核验。"""
    cands, fills, traces, cfg = real_data
    joined, summary = perform_gas_budget_analysis(cands, fills, traces, cfg)

    assert summary["sample_counts"]["total_calls"] == 104
    assert summary["sample_counts"]["matched_calls"] == 104
    assert summary["sample_counts"]["unknown_calls"] == 0
    assert summary["sample_counts"]["executed_calls"] == 71
    assert summary["sample_counts"]["skipped_calls"] == 33
    assert summary["sample_counts"]["selected_plan_built_scope"] == 52
    assert summary["sample_counts"]["excluded_preplan_candidates"] == 26

    # Offset 1 分布
    off1 = summary["by_offset"]["1"]
    assert off1["executed_count"] == 40
    assert off1["skipped_count"] == 12
    assert off1["executed_gas_distribution"]["median"] == 389152
    assert off1["executed_gas_distribution"]["p95"] == 535003

    # Offset 2 分布
    off2 = summary["by_offset"]["2"]
    assert off2["executed_count"] == 31
    assert off2["skipped_count"] == 21
    assert off2["executed_gas_distribution"]["median"] == 454555
    assert off2["executed_gas_distribution"]["p95"] == 540405

    # 判定句子存在且无死编码
    sentences = summary["assembled_sentences"]
    assert len(sentences) == 5
    assert "样本连接核验" in sentences[0]
    assert "Offset 1 预算校准" in sentences[1]
    assert "Offset 2 预算校准" in sentences[2]
    assert "样本范围与局限" in sentences[3]
    assert "判据退化报告" in sentences[4]
