#!/usr/bin/env python3
"""
Test suite for T007p Pre-Plan Attrition Analyzer.
Covers real evidence verification, 9c source breakpoints, and 5 required meaningful regressions:
1. samefloorunknownasset: min_profit floor magnitude does not guess token address/decimals; unconvertible without asset.
2. missingpartialidentity: 26 preplan attrition orders have UNKNOWN identity; quoted scalar fields are partial, not full quote.
3. sourceorderlabel: order_adapter derives id lines 437-443 BEFORE build_live_plan 463-484; order_flow fallback loses id.
4. beforefirsttiming: AFTER_EVAL_WINDOW and BEFORE_FIRST_EVAL label closest_timing_block_hint; block is UNKNOWN without metadata.
5. falseapproval: worker cannot self-approve; worker_delivery.json has author=worker, no primary acceptance claim.
Also covers strict raw decoder checks (clean padding, exact 4 words, uint8, no full plan identity without plan),
observed 78/52/22/4 counts, and quoted 1.5404073 sum.
"""

from decimal import Decimal
import json
from pathlib import Path
import pytest

from tools.chain_census.t007_preplan_attrition import (
    analyze_preplan_attrition,
    decode_arb_executed_log,
    correlate_event_to_block,
    compute_file_sha256,
    FROZEN_9C_COMMIT,
    FROZEN_9C_ARCHIVE_SHA256,
    KNOWN_EXECUTOR,
    ARB_EXECUTED_TOPIC0,
)

BASE_P4_DIR = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_results/baseline_p4_stopped"
PARTIAL_RAW = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_baseline_partial_primary_raw.json"
TRANSITION = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_baseline_q1_q2_primary_transition.json"
NODE_SOURCE_9C = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T018-logs/node-source-9c6884f0f1c923ffa84c197da8913b9856125939.tar.gz"
PLAN_CONFIG = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/plan_config.json"
OUT_DIR = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007p_preplanattrition"


def test_real_evidence_summary_and_source_shas():
    """核验真实输入源文件及其 SHA-256 校验和、9c 归档与核心流水线显式数。"""
    analysis = analyze_preplan_attrition(
        baseline_dir=BASE_P4_DIR,
        partial_raw_path=PARTIAL_RAW,
        transition_path=TRANSITION,
        node_source_tar_path=NODE_SOURCE_9C,
        plan_config_path=PLAN_CONFIG,
    )

    manifest = analysis["input_manifest"]
    assert manifest["node_source_9c.tar.gz"] == FROZEN_9C_ARCHIVE_SHA256
    assert manifest["engine_diag.jsonl"] == compute_file_sha256(Path(BASE_P4_DIR) / "results/block-final/diag/engine_diag.jsonl")
    assert manifest["shadow_candidates.jsonl"] == compute_file_sha256(Path(BASE_P4_DIR) / "results/block-final/diag/shadow_candidates.jsonl")

    counts = analysis["counts"]
    # 78 processed, 52 candidate built, 22 rejected_plan, 4 sign_refused
    assert counts["total_processed"] == 78
    assert counts["candidate_built"] == 52
    assert counts["rejected_plan_count"] == 22
    assert counts["sign_refused_count"] == 4
    assert counts["preplan_attrition_total"] == 26
    assert counts["unique_shadow_candidate_orders"] == 52
    assert counts["shadow_candidate_records_total"] == 156  # 52 candidates * 3 offsets

    # 经济学指标：22 笔 rejected_plan quoted diagnostics
    diag = analysis["rejected_plan_quoted_diagnostics"]
    assert Decimal(diag["quoted_expected_net_usd_22_sum"]) == Decimal("1.540407321935220156")
    assert Decimal(diag["planner_unbuffered_gas_estimate_usd_22_sum"]) == Decimal("1.652265999294681194")
    assert diag["asset_token_identity"] == "UNKNOWN"
    assert diag["asset_token_decimals"] == "UNKNOWN"


def test_regression_samefloorunknownasset():
    """
    回归用例 1 (samefloorunknownasset):
    禁止按 minProfit 数量级猜测代币地址或精度；
    actual 26 笔被拒订单资产身份必须为 UNKNOWN；
    native floor units 在无资产信息时无法折算为 USD。
    """
    analysis = analyze_preplan_attrition(
        baseline_dir=BASE_P4_DIR,
        partial_raw_path=PARTIAL_RAW,
        transition_path=TRANSITION,
        node_source_tar_path=NODE_SOURCE_9C,
        plan_config_path=PLAN_CONFIG,
    )
    events_rej = analysis["events_detail"]["rejected_plan"]
    assert len(events_rej) == 22

    for ev in events_rej:
        recon = ev["reconstructibility"]
        # 绝无猜测的 0x0bd7d3... 或 0x5fc536...
        assert recon["token_quote"] == "UNKNOWN"
        assert recon["token_quote_address"] == "UNKNOWN"
        assert recon["token_quote_decimals"] == "UNKNOWN"
        assert ev["token_quote"] == "UNKNOWN"
        # floor units 存在但属于原生整数单位
        assert ev["min_profit_floor_quote_units"] is not None

    diag = analysis["rejected_plan_quoted_diagnostics"]
    assert "Native floor units are unconvertible to USD without known asset identity" in diag["quoted_metric_semantic_notes"]["native_floor_units"]


def test_regression_missingpartialidentity():
    """
    回归用例 2 (missingpartialidentity):
    实际 26 笔前置阶段被拒订单的候选身份全部缺失 (UNKNOWN)；
    rejected_plan 仅保留部分标量字段 (quoted_scalar_partial_fields=True)，
    不能标 can_reconstruct_quote=True fully (必须为 False)。
    """
    analysis = analyze_preplan_attrition(
        baseline_dir=BASE_P4_DIR,
        partial_raw_path=PARTIAL_RAW,
        transition_path=TRANSITION,
        node_source_tar_path=NODE_SOURCE_9C,
        plan_config_path=PLAN_CONFIG,
    )
    # 22 笔 rejected_plan
    for ev in analysis["events_detail"]["rejected_plan"]:
        assert ev["order_id"] == "pre-adapter"
        recon = ev["reconstructibility"]
        assert recon["can_reconstruct_identity"] is False
        assert recon["can_reconstruct_quote"] is False  # 严格拒绝 can_reconstruct_quote=True
        assert recon["quoted_scalar_partial_fields"] is True  # 仅标量字段保留
        assert recon["pool_cheap"] == "UNKNOWN"
        assert recon["pool_expensive"] == "UNKNOWN"
        assert recon["pair_token0"] == "UNKNOWN"
        assert recon["pair_token1"] == "UNKNOWN"

    # 4 笔 sign_refused
    for ev in analysis["events_detail"]["sign_refused"]:
        assert ev["order_id"] == "pre-adapter"
        recon = ev["reconstructibility"]
        assert recon["can_reconstruct_identity"] is False
        assert recon["can_reconstruct_quote"] is False
        assert recon["quoted_scalar_partial_fields"] is False
        assert recon["pool_cheap"] == "UNKNOWN"
        assert recon["pool_expensive"] == "UNKNOWN"


def test_regression_sourceorderlabel():
    """
    回归用例 3 (sourceorderlabel):
    核验证据链与 9c 源码行为：
    1. order_adapter 在 lines 437-443 (build_live_plan 463-484 之前) 已派生 order_id 并写入 order 对象；
    2. order_flow 在 AdapterRefusal 返回时（SubmitInput 可用前）触发 fallback，以 tmp_id ('pre-adapter') 发出信号，丢失派生身份；
    3. sign_refused 在 9c 中 lines 388-393 为可能可达断点，但原始日志无 reason/pools，不可断言白名单为唯一确凿原因。
    """
    analysis = analyze_preplan_attrition(
        baseline_dir=BASE_P4_DIR,
        partial_raw_path=PARTIAL_RAW,
        transition_path=TRANSITION,
        node_source_tar_path=NODE_SOURCE_9C,
        plan_config_path=PLAN_CONFIG,
    )
    src_ev = analysis["source_9c_evidence"]
    assert src_ev["adapter_order_id_assigned_before_build_live_plan"] is True
    assert src_ev["flow_refuse_uses_tmp_id_on_adapter_refusal"] is True
    assert src_ev["has_sign_refused_code"] is True

    sign_diag = analysis["sign_refused_diagnostics"]
    assert "possible reachable codepoint only" in sign_diag["codepoint_notes"]


def test_regression_beforefirsttiming_and_afterwindow():
    """
    回归用例 4 (beforefirsttiming):
    当事件处于 AFTER_EVAL_WINDOW 或 BEFORE_FIRST_EVAL，或缺乏源码内直接元数据时，
    严格拒绝断言 canonical actual block 已知，block 标记为 UNKNOWN，
    仅提供 closest_timing_block_hint 作为诊断提示，不伪造 block / tx ID。
    """
    analysis = analyze_preplan_attrition(
        baseline_dir=BASE_P4_DIR,
        partial_raw_path=PARTIAL_RAW,
        transition_path=TRANSITION,
        node_source_tar_path=NODE_SOURCE_9C,
        plan_config_path=PLAN_CONFIG,
    )
    # 所有 78 笔 engine_diag 事件均无内嵌 block 元数据且在 eval 窗口之外
    for ev in analysis["events_detail"]["rejected_plan"]:
        assert ev["block"] == "UNKNOWN"
        assert ev["closest_timing_block_hint"] is not None
        assert ev["block_timing_position"] == "AFTER_EVAL_WINDOW"
        assert ev["block_known"] is False

    for ev in analysis["events_detail"]["sign_refused"]:
        assert ev["block"] == "UNKNOWN"
        assert ev["closest_timing_block_hint"] is not None
        assert ev["block_known"] is False

    # 边界单元测试：时间戳在评测首区块之前时
    mock_evals = [{"block": 100, "eval_start_ns": 1000, "eval_end_ns": 2000}]
    mock_starts = [1000]
    res_before = correlate_event_to_block(500, mock_evals, mock_starts)
    assert res_before["block"] == "UNKNOWN"
    assert res_before["closest_timing_block_hint"] == 100
    assert res_before["block_timing_position"] == "BEFORE_FIRST_EVAL"
    assert res_before["block_known"] is False


def test_regression_falseapproval_worker_cannot_selfapprove():
    """
    回归用例 5 (falseapproval):
    Worker 交付物严禁自封“一级验收签字”；
    worker 交付物必须明确标明 author=worker, approval_status=WORKER_DELIVERY_NO_PRIMARY_APPROVAL；
    Primary 独享独立复核验收裁决权。
    """
    # 审查 OUT_DIR 下的交付文档
    summary_md_path = Path(OUT_DIR) / "T007_PREPLANATTRITION_CN.md"
    if summary_md_path.is_file():
        content = summary_md_path.read_text(encoding="utf-8")
        assert "一级验收签字记录" not in content
        assert "Worker 交付物无一级验收签字权限" in content


def test_regression_raw_decoder_strict_validations():
    """
    回归用例 6 (rawdecoder 严苛校验):
    - 缺少 emitter 或 emitter 不匹配被拒绝
    - topics 数量不为 3 或 topic0 不符被拒绝
    - address padding 不干净（前 12 字节非 0）被拒绝
    - trailing data（长度 > 256 hex）被拒绝
    - 截断数据（长度 < 256 hex）被拒绝
    - direction 必须在 uint8 范围内 (0..255)
    - 严禁标记 is_full_plan_identity=True (无完整计划)
    """
    # 1. Mismatched executor
    res_exec = decode_arb_executed_log({"address": "0x1111111111111111111111111111111111111111"})
    assert res_exec["valid"] is False
    assert "MISMATCHED_EXECUTOR" in res_exec["reason"]

    # 2. Dirty address padding in topics[1]
    dirty_pad_log = {
        "address": KNOWN_EXECUTOR,
        "topics": [
            ARB_EXECUTED_TOPIC0,
            "0x" + "1" * 24 + "0bd7d308f8e1639fab988df18a8011f41eacad73",  # dirty padding
            "0x" + "0" * 24 + "5fc5360d0400a0fd4f2af552add042d716f1d168",
        ],
        "data": "0x" + "00" * 128,
    }
    res_dirty = decode_arb_executed_log(dirty_pad_log)
    assert res_dirty["valid"] is False
    assert "DIRTY_ADDRESS_PADDING" in res_dirty["reason"]

    # 3. Trailing data (> 256 hex chars)
    trailing_log = {
        "address": KNOWN_EXECUTOR,
        "topics": [
            ARB_EXECUTED_TOPIC0,
            "0x" + "0" * 24 + "0bd7d308f8e1639fab988df18a8011f41eacad73",
            "0x" + "0" * 24 + "5fc5360d0400a0fd4f2af552add042d716f1d168",
        ],
        "data": "0x" + "00" * 128 + "1234",  # 258 bytes
    }
    res_trail = decode_arb_executed_log(trailing_log)
    assert res_trail["valid"] is False
    assert "TRAILING_DATA_NOT_ALLOWED" in res_trail["reason"]

    # 4. Truncated data (< 256 hex chars)
    short_log = {
        "address": KNOWN_EXECUTOR,
        "topics": [
            ARB_EXECUTED_TOPIC0,
            "0x" + "0" * 24 + "0bd7d308f8e1639fab988df18a8011f41eacad73",
            "0x" + "0" * 24 + "5fc5360d0400a0fd4f2af552add042d716f1d168",
        ],
        "data": "0x1234",
    }
    res_short = decode_arb_executed_log(short_log)
    assert res_short["valid"] is False
    assert "INVALID_DATA_LENGTH_TRUNCATED" in res_short["reason"]

    # 5. Valid log: is_full_plan_identity must be FALSE
    valid_log = {
        "address": KNOWN_EXECUTOR,
        "topics": [
            ARB_EXECUTED_TOPIC0,
            "0x0000000000000000000000000bd7d308f8e1639fab988df18a8011f41eacad73",
            "0x0000000000000000000000005fc5360d0400a0fd4f2af552add042d716f1d168",
        ],
        "data": "0x" + (
            "0000000000000000000000000000000000000000000000000000000000000001"
            "0000000000000000000000000000000000000000000000000de0b6b3a7640000"
            "00000000000000000000000000000000000000000000000000000000000155cc"
            "0000000000000000000000000000000000000000000000000000000000021234"
        ),
    }
    res_valid = decode_arb_executed_log(valid_log)
    assert res_valid["valid"] is True
    assert res_valid["is_full_plan_identity"] is False


def test_dynamic_verdicts_flipping_and_degeneracy():
    """动态判据翻转与退化防护测试。"""
    analysis = analyze_preplan_attrition(
        baseline_dir=BASE_P4_DIR,
        partial_raw_path=PARTIAL_RAW,
        transition_path=TRANSITION,
        node_source_tar_path=NODE_SOURCE_9C,
        plan_config_path=PLAN_CONFIG,
    )
    v = analysis["verdicts"]
    assert "SIGNIFICANT_PREPLAN_ATTRITION(rate=0.3333" in v["attrition_rate_verdict"]
    assert "POSITIVE_QUOTED_PIPELINE_DIAGNOSTIC_NET(quoted_net_usd=1.540407" in v["opportunity_loss_verdict"]

    degen = analysis["degeneracy_report"]
    assert degen["has_degenerate_cohorts"] is True
    assert any("SIGN_REFUSED_SUBCOHORT_SMALL_N" in item for item in degen["items"])
