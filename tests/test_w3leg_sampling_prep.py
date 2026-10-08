#!/usr/bin/env python3
"""
tests/test_w3leg_sampling_prep.py -- T010W 前向采样执行准备与标准 V2 闭合枚举独立测试

安全纪律与第一性原则：
1. 严禁使用 TemporaryDirectory、rm、rmtree、unlink、清理 fixture；
2. 明确外置样本保留，所有测试生成的输出与持久化样本均落盘于外置盘保留；
3. 不运行未经检查的旧测试；
4. 真实资格 n=0 允许，严禁用 mock 捏造实测结果；
5. 结论句由判据变量动态组装，随数据翻转；无形容词替代计算；退化显式标 DEGENERATE。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import pytest

from tools.shadow.w3leg_sampling_prep import (
    DEFAULT_INPUT_DIR,
    W3LegSamplingPrepEngine,
    calculate_sha256,
)

EXTERNAL_SAMPLE_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/tmp/f-sampling-prep-samples")


@pytest.fixture(scope="session")
def persistent_sample_dir():
    """提供外置永久保留的样本目录，绝对禁止清理或删除"""
    EXTERNAL_SAMPLE_DIR.mkdir(parents=True, exist_ok=True)
    return EXTERNAL_SAMPLE_DIR


def test_input_sha_verifications_match_manifest(persistent_sample_dir):
    """核验真实 T002 输入 artifact 的 SHA256 与清单预期严格匹配"""
    engine = W3LegSamplingPrepEngine(input_base_dir=DEFAULT_INPUT_DIR)
    is_ok = engine.verify_inputs()
    assert is_ok is True, "所有在 T002 清单中列出的 assembled 文件 SHA256 必须严格匹配"

    # 保存 SHA 核验证据至外置目录
    sha_log = persistent_sample_dir / "input_sha_evidence.json"
    with open(sha_log, "w", encoding="utf-8") as f:
        json.dump([v.__dict__ for v in engine.sha_verifications], f, indent=2)

    assert sha_log.exists()
    assert sha_log.stat().st_size > 0


def test_standard_v2_provenance_strict_fail_closed(persistent_sample_dir):
    """核验标准 V2 有限子集提取与 factory/fee/tax provenance 真实核验"""
    engine = W3LegSamplingPrepEngine(input_base_dir=DEFAULT_INPUT_DIR)
    engine.verify_inputs()
    engine.load_artifacts()
    engine.audit_v2_pools()

    # 验证初筛与分类
    total_pools = len(engine.audited_pools)
    assert total_pools == 38, f"watchlist.json 中非 v3/v4 池数量应为 38，实测={total_pools}"

    qualified_count = len(engine.qualified_pools)
    rejected_count = len(engine.rejected_pools)
    assert qualified_count + rejected_count == total_pools, "合格池与排除池之和必须等于总池数（整数守恒）"

    # 验证每个合格池满足全部来源与白名单要求
    for q in engine.qualified_pools:
        assert q.is_qualified is True
        assert q.in_whitelist is True
        assert q.factory_trusted is True
        assert q.fee_closed is True
        assert q.tax0_status == "OK" and q.tax0_deficit_bps == 0.0
        assert q.tax1_status == "OK" and q.tax1_deficit_bps == 0.0

    # 验证被排除池必须包含明确拒绝理由，无静默丢弃
    for r in engine.rejected_pools:
        assert r.is_qualified is False
        assert len(r.rejection_reasons) > 0

    # 持久化审计样本
    audit_log = persistent_sample_dir / "pool_provenance_audit.json"
    with open(audit_log, "w", encoding="utf-8") as f:
        json.dump({
            "qualified": [p.__dict__ for p in engine.qualified_pools],
            "rejected_sample": [p.__dict__ for p in engine.rejected_pools[:5]],
            "reason_counts": dict(engine.rejection_reason_counts),
        }, f, indent=2)
    assert audit_log.exists()


def test_cycle_enumeration_real_degeneracy_reporting(persistent_sample_dir):
    """
    核验 3 环枚举：
    合格标准 V2 有限子集之间闭合 3 环，实测合格候选数 n=0 允许，显式报告 DEGENERATE
    """
    engine = W3LegSamplingPrepEngine(input_base_dir=DEFAULT_INPUT_DIR)
    engine.verify_inputs()
    engine.load_artifacts()
    engine.audit_v2_pools()
    engine.enumerate_3leg_cycles()

    # 验证实测结果：qualified_cycles 应为 0（因 5 个合格池为星型连接，无横向边）
    qual_cycles_count = len(engine.qualified_cycles)
    assert qual_cycles_count == 0, "基于当前真实合格标准 V2 池枚举出的闭合 3 环数实测为 0，允许真实 n=0"

    # 验证未入选的原始 3 环诊断
    unqual_cycles_count = len(engine.unqualified_cycles)
    assert unqual_cycles_count == 2, f"原始 38 个池中应存在 2 个未入围 3 环候选，实测={unqual_cycles_count}"
    for u in engine.unqualified_cycles:
        assert u.is_qualified is False
        assert len(u.rejection_diagnostics) > 0, "未入选 3 环必须具有明确的 Legs 失效诊断"

    # 组装裁决与退化性检查
    assessment = engine.assemble_verdicts_and_metrics()
    verdicts = assessment["verdicts"]
    metrics = assessment["metrics"]

    assert verdicts["cycle_sample_degeneracy"] == "DEGENERATE", "n < 30 或分母为 0 必须显式标记为 DEGENERATE"
    assert verdicts["cycle_enumeration_verdict"] == "NEGATIVE", "真实合格候选为 0 时判决必须为 NEGATIVE（结论为负）"

    # 持久化 3 环枚举证据
    cycle_log = persistent_sample_dir / "cycle_enumeration_evidence.json"
    with open(cycle_log, "w", encoding="utf-8") as f:
        json.dump({
            "qualified_cycles": [c.__dict__ for c in engine.qualified_cycles],
            "unqualified_cycles": [c.__dict__ for c in engine.unqualified_cycles],
            "assessment": assessment,
        }, f, indent=2)
    assert cycle_log.exists()


def test_statements_dynamic_assembly_and_no_unsupported_adjectives():
    """核验反粉饰铁律：动态拼装结论、无形容词替代计算、退化发现与 UNKNOWN 保持"""
    engine = W3LegSamplingPrepEngine(input_base_dir=DEFAULT_INPUT_DIR)
    res = engine.run_full_preparation()
    assessment = res["assessment"]
    statements = assessment["statements"]

    # 必须包含 6 条核心陈述
    assert len(statements) >= 6

    combined_text = " ".join(statements)

    # 检验动态拼装与负结论接受
    assert "结论为负是预期且可接受结果" in combined_text
    assert "DEGENERATE" in combined_text
    assert "合同执行率未实现必须保持 UNKNOWN" in combined_text

    # 检验指标换算与数值
    metrics = assessment["metrics"]
    assert metrics["qualified_3leg_cycles"] == 0
    assert metrics["candidates_per_hour"] == 0.0
    assert "无法折算" in metrics["re_quotable_rate"]
    assert metrics["contract_fill_rate"] == "UNKNOWN"


def test_forward_sampling_prep_spec_guardrails():
    """核验前向采样执行准备技术规格中的护栏与排程门禁"""
    engine = W3LegSamplingPrepEngine(input_base_dir=DEFAULT_INPUT_DIR)
    res = engine.run_full_preparation()
    spec = res["prep_spec"]

    # 验证单机 nitro8548
    assert spec["target_node_endpoint"] == "ws://127.0.0.1:8548"
    assert spec["receiver_mode"] == "SINGLE_WS_INDEPENDENT_RECEIVER_NEWHEADS_AND_LOGS"
    assert spec["getter_mode"] == "PARALLEL_ASYNC_READONLY_EIP1898_GETTERS"

    # 验证护栏
    assert spec["nice_priority"] == 19
    assert spec["governance_gate"] == "P4_READONLY_NO_SIGNER"
    assert spec["host_root_disk_threshold_pct"] == 85.0
    assert spec["max_loop_lag_ms"] == 500.0
    assert spec["canonical_state_mode"] == "CANONICAL_SAME_HASH_BLOCK_PARAM"
    assert spec["reorg_guardrail"] == "PARENT_HASH_CONTINUITY_CHECK_FAIL_CLOSED"

    # 验证排程门禁
    assert spec["node_schedule_status"] == "WAITING_FOR_BRAIN_P4_GATE_APPROVAL"
    assert spec["contract_execution_rate_status"] == "UNKNOWN"
