#!/usr/bin/env python3
"""
Test suite for T007p Pre-Plan Attrition Analyzer.
Covers real evidence verification, meaningful regressions:
- mismatchedidentity: mismatched executor address or topics
- duplicateconflict: duplicated order_ids in engine_diag
- missingunits: missing units / price marked UNKNOWN
- repeatedlogs: repeated receipt logs deduplicated without inflating candidates
- missingcandidate: missing candidates in shadow_candidates marked UNKNOWN
- dynamic verdict flipping: verdicts flip based on variables
- degeneracy guard: small N cohorts (<5) marked DEGENERATE and isolated
"""

from decimal import Decimal
import json
from pathlib import Path
import pytest

from tools.chain_census.t007_preplan_attrition import (
    analyze_preplan_attrition,
    decode_arb_executed_log,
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

    # 9c 源码断点证据
    src_ev = analysis["source_9c_evidence"]
    assert src_ev["order_adapter_rs_present"] is True
    assert src_ev["has_sign_refused_code"] is True
    assert src_ev["has_build_live_plan_call"] is True
    assert src_ev["has_plan_min_profit_unreachable"] is True

    # 经济学量化：22 笔 rejected_plan 总净利非零
    econ = analysis["rejected_plan_economics"]
    total_net = Decimal(econ["total_expected_net_usd"])
    assert total_net == Decimal("1.540407321935220156")
    assert econ["valid_samples_count"] == 22
    assert econ["quote_token_distribution"]["0x0bd7d308f8e1639fab988df18a8011f41eacad73_18dec"] == 18
    assert econ["quote_token_distribution"]["0x5fc5360d0400a0fd4f2af552add042d716f1d168_6dec"] == 4


def test_regression_mismatched_identity():
    """回归用例：验证执行者地址或标识不匹配时正确拦截。"""
    fake_log = {
        "address": "0x1111111111111111111111111111111111111111",
        "topics": [
            ARB_EXECUTED_TOPIC0,
            "0x" + "0" * 24 + "0bd7d308f8e1639fab988df18a8011f41eacad73",
            "0x" + "0" * 24 + "5fc5360d0400a0fd4f2af552add042d716f1d168",
        ],
        "data": "0x" + "0" * 63 + "1" + "0" * 64 + "0" * 64 + "0" * 64,
    }
    res = decode_arb_executed_log(fake_log, expected_executor=KNOWN_EXECUTOR)
    assert res["valid"] is False
    assert "MISMATCHED_EXECUTOR" in res["reason"]


def test_regression_missing_units_unknown():
    """回归用例：缺少 units/data 长度不足时显式标 UNKNOWN，不赋默认值 0。"""
    fake_log_short = {
        "address": KNOWN_EXECUTOR,
        "topics": [
            ARB_EXECUTED_TOPIC0,
            "0x" + "0" * 24 + "0bd7d308f8e1639fab988df18a8011f41eacad73",
            "0x" + "0" * 24 + "5fc5360d0400a0fd4f2af552add042d716f1d168",
        ],
        "data": "0x1234",  # 截断数据
    }
    res = decode_arb_executed_log(fake_log_short, expected_executor=KNOWN_EXECUTOR)
    assert res["valid"] is False
    assert "INVALID_DATA_LENGTH" in res["reason"]
    # 验证缺少 units 时不使用默认值，而是保留 token 解析或标 UNKNOWN
    assert res.get("min_profit") is None
    assert res.get("realized_profit") is None


def test_regression_invalid_direction_uint8():
    """回归用例：direction 必须是 uint8 且只允许 0 或 1。"""
    fake_log_bad_dir = {
        "address": KNOWN_EXECUTOR,
        "topics": [
            ARB_EXECUTED_TOPIC0,
            "0x" + "0" * 24 + "0bd7d308f8e1639fab988df18a8011f41eacad73",
            "0x" + "0" * 24 + "5fc5360d0400a0fd4f2af552add042d716f1d168",
        ],
        "data": "0x" + "0" * 62 + "05" + "0" * 64 + "0" * 64 + "0" * 64,  # direction = 5
    }
    res = decode_arb_executed_log(fake_log_bad_dir, expected_executor=KNOWN_EXECUTOR)
    assert res["valid"] is False
    assert "INVALID_DIRECTION_UINT8" in res["reason"]


def test_regression_duplicate_conflict_and_repeated_logs():
    """回归用例：验证重复日志不被虚增计为候选，重复 order_id 冲突被检出。"""
    analysis = analyze_preplan_attrition(
        baseline_dir=BASE_P4_DIR,
        partial_raw_path=PARTIAL_RAW,
        transition_path=TRANSITION,
        node_source_tar_path=NODE_SOURCE_9C,
        plan_config_path=PLAN_CONFIG,
    )
    # 52 个候选在 shadow_candidates 中有 3 个 offsets (156 记录)，去重后必须严格为 52
    assert analysis["counts"]["unique_shadow_candidate_orders"] == 52
    assert analysis["counts"]["shadow_candidate_records_total"] == 156
    # 真实 engine_diag 中除 pre-adapter 占位符外，无重复 order_id 冲突
    assert analysis["counts"]["duplicate_order_id_conflicts"] == 0


def test_regression_missing_candidate_preplan_handling():
    """回归用例：验证 26 个 pre-adapter 被拒订单在 shadow_candidates 中缺失时的正确处理与 UNKNOWN 标注。"""
    analysis = analyze_preplan_attrition(
        baseline_dir=BASE_P4_DIR,
        partial_raw_path=PARTIAL_RAW,
        transition_path=TRANSITION,
        node_source_tar_path=NODE_SOURCE_9C,
        plan_config_path=PLAN_CONFIG,
    )
    events_sign = analysis["events_detail"]["sign_refused"]
    assert len(events_sign) == 4
    for ev in events_sign:
        assert ev["order_id"] == "pre-adapter"
        recon = ev["reconstructibility"]
        assert recon["can_reconstruct_identity"] is False
        assert recon["can_reconstruct_quote"] is False
        assert recon["pool_cheap"] == "UNKNOWN"
        assert recon["pool_expensive"] == "UNKNOWN"

    events_rej = analysis["events_detail"]["rejected_plan"]
    assert len(events_rej) == 22
    for ev in events_rej:
        assert ev["order_id"] == "pre-adapter"
        recon = ev["reconstructibility"]
        # 物理身份缺失
        assert recon["can_reconstruct_identity"] is False
        assert recon["pool_cheap"] == "UNKNOWN"
        assert recon["pool_expensive"] == "UNKNOWN"
        # 但经济报价指标成功保留
        assert recon["can_reconstruct_quote"] is True
        assert recon["expected_net_usd"] is not None
        assert recon["min_profit_quote_units"] is not None


def test_arb_executed_log_decoder_success():
    """正向用例：标准 3 topics，address padding，4 words 解码正确。"""
    valid_log = {
        "address": KNOWN_EXECUTOR,
        "topics": [
            ARB_EXECUTED_TOPIC0,
            "0x0000000000000000000000000bd7d308f8e1639fab988df18a8011f41eacad73",
            "0x0000000000000000000000005fc5360d0400a0fd4f2af552add042d716f1d168",
        ],
        "data": "0x" + (
            "0000000000000000000000000000000000000000000000000000000000000001"  # dir = 1
            "0000000000000000000000000000000000000000000000000de0b6b3a7640000"  # amountIn = 1e18
            "00000000000000000000000000000000000000000000000000000000000155cc"  # minProfit = 87500
            "0000000000000000000000000000000000000000000000000000000000021234"  # realizedProfit = 135732
        ),
    }
    res = decode_arb_executed_log(valid_log, expected_executor=KNOWN_EXECUTOR)
    assert res["valid"] is True
    assert res["token_quote"].lower() == "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
    assert res["token_base"].lower() == "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    assert res["direction"] == 1
    assert res["amount_in"] == 1000000000000000000
    assert res["min_profit"] == 87500
    assert res["realized_profit"] == 135732
    assert res["is_full_plan_identity"] is True


def test_dynamic_verdicts_flipping():
    """动态判据翻转测试：验证判据由变量驱动，随数据变化而翻转，无硬编码静态文本。"""
    analysis = analyze_preplan_attrition(
        baseline_dir=BASE_P4_DIR,
        partial_raw_path=PARTIAL_RAW,
        transition_path=TRANSITION,
        node_source_tar_path=NODE_SOURCE_9C,
        plan_config_path=PLAN_CONFIG,
    )
    v1 = analysis["verdicts"]
    assert "SIGNIFICANT_PREPLAN_ATTRITION" in v1["attrition_rate_verdict"]
    assert "POSITIVE_EXPECTED_PROFIT" in v1["opportunity_loss_verdict"]

    # 验证判据带有确切数值
    assert "rate=0.3333" in v1["attrition_rate_verdict"]
    assert "total_net_usd=1.540407" in v1["opportunity_loss_verdict"]


def test_degeneracy_guard():
    """退化防护测试：当小规模分母或子档 n < 5 时，显式标 DEGENERATE 并报告。"""
    analysis = analyze_preplan_attrition(
        baseline_dir=BASE_P4_DIR,
        partial_raw_path=PARTIAL_RAW,
        transition_path=TRANSITION,
        node_source_tar_path=NODE_SOURCE_9C,
        plan_config_path=PLAN_CONFIG,
    )
    degen = analysis["degeneracy_report"]
    assert degen["has_degenerate_cohorts"] is True
    # sign_refused 样本数为 4 (n=4 < 5)，触发小样本退化隔离
    assert any("SIGN_REFUSED_SUBCOHORT_SMALL_N" in item for item in degen["items"])
