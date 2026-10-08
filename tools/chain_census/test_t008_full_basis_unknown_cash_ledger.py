"""
tools/chain_census/test_t008_full_basis_unknown_cash_ledger.py

测试套件：验证 T008 全 Basis 12403 笔确认交易未知现金清查与决策账本。
覆盖需求条目 4 及所有核心安全与财务不变性约束：
1. test_null_gross_not_zero: null gross 绝不默认为 0，净利不被计算为 -gas_usd
2. test_known_fees_missing_gross_not_loss: 已知 gas 费但缺失 gross 绝不标记为亏损（not loss）
3. test_duplicate_financial_conflict: 重复 tx_hash 且财务数据冲突抛出 ValueError
4. test_bool_nan_inf_rejected: NaN, Inf, bool 类型的财务数据被识别为无效数值
5. test_known_triple_mismatch_stays_labeled_source_unknown: 财务三元组缺失或不匹配时保持显式 UNKNOWN，不静默重构
6. test_overlapping_cohorts_unique_hash: 跨组/路线计算哈希交集严格去重，不直接相加
7. test_segment_annotation_missing_handled: segment 元数据缺失或段名未定义时安全降级
8. test_no_inferred_price: 未定价代币严格不进行价格推断，毛利保持 None
9. test_full_basis_live_data: 端到端验证只读 12403 笔真实数据集
10. test_sample3117_optional_fixture: 验证 sample3117 可选注入 join hash 机制
"""

import json
import os
import tempfile
from decimal import Decimal
import pytest

from tools.chain_census.t008_full_basis_unknown_cash_ledger import (
    audit_basis_ledger,
    is_valid_finite_number,
    compute_file_sha256,
    DEFAULT_T005_BASIS,
    DEFAULT_PRIMARY_GRAPH,
    DEFAULT_PRIMARY_ROUTES,
)


def create_retained_tmp_file(content: str, filename: str = "fixture.jsonl") -> str:
    """创建测试文件，保留于外部临时目录，不进行清理删除。"""
    tmp_dir = tempfile.mkdtemp(prefix="t008_fixture_")
    filepath = os.path.join(tmp_dir, filename)
    with open(filepath, "w", encoding="utf-8") as f:
        f.write(content)
    return filepath


def test_null_gross_not_zero():
    """1. test_null_gross_not_zero: null gross 绝不默认为 0，净利不被计算为 -gas_usd。"""
    meta_line = json.dumps({
        "type": "metadata",
        "segments": [{"segment": "seg1", "source_sha": {"report": "sha1"}}],
    })
    tx_line = json.dumps({
        "tx_hash": "0x1111111111111111111111111111111111111111111111111111111111111111",
        "validation_status": "CONFIRMED",
        "confirmed_gross_usd": None,
        "gas_usd": 0.05,
        "net_usd": None,
        "segment": "seg1",
    })
    fixture_path = create_retained_tmp_file(f"{meta_line}\n{tx_line}\n")
    payload = audit_basis_ledger(fixture_path)

    summary = payload["basis_audit_summary"]
    assert summary["unknown_net_count"] == 1
    assert summary["known_net_count"] == 0

    row = payload["raw_unknown_149_rows"][0]
    # 验证 gross 严格为 None，绝不被置为 "0" 或 0
    assert row["confirmed_gross_usd"] is None
    assert row["net_usd"] is None
    # 验证分类为 grossmissing-only
    assert row["dependency_classification"] == "grossmissing-only"
    assert row["known_fee_usd"] == "0.05"
    # 验证假设差值由于毛利缺失不可计算
    assert row["hypothetical_arithmetic_delta"] == "UNAVAILABLE_DUE_TO_MISSING_DEPENDENCY"


def test_known_fees_missing_gross_not_loss():
    """2. test_known_fees_missing_gross_not_loss: 已知 gas 费但缺失 gross 绝不标记为亏损（not loss）。"""
    meta_line = json.dumps({"type": "metadata", "segments": []})
    tx_line = json.dumps({
        "tx_hash": "0x2222222222222222222222222222222222222222222222222222222222222222",
        "validation_status": "CONFIRMED_SINK",
        "confirmed_gross_usd": None,
        "gas_usd": 1.25,
        "net_usd": None,
    })
    fixture_path = create_retained_tmp_file(f"{meta_line}\n{tx_line}\n")
    payload = audit_basis_ledger(fixture_path)

    # 验证该交易被计入 unknown_net，而不是已知亏损（known_net_total_usd 必须为 0）
    assert payload["basis_audit_summary"]["known_net_total_usd"] == "0"
    assert payload["basis_audit_summary"]["unknown_net_count"] == 1
    # 验证决策账本中包含关于 NOT_LOSS 的严格禁止说明
    decisions = payload["decision_ledger"]
    disclaimer_found = any("NOT_LOSS" in d.get("prohibition_notice", "") for d in decisions)
    assert disclaimer_found is True


def test_duplicate_financial_conflict():
    """3. test_duplicate_financial_conflict: 重复 tx_hash 且财务数据冲突抛出 ValueError。"""
    meta_line = json.dumps({"type": "metadata", "segments": []})
    tx1 = json.dumps({
        "tx_hash": "0x3333333333333333333333333333333333333333333333333333333333333333",
        "validation_status": "CONFIRMED",
        "gas_usd": 0.10,
        "net_usd": 1.00,
    })
    tx2_conflict = json.dumps({
        "tx_hash": "0x3333333333333333333333333333333333333333333333333333333333333333",
        "validation_status": "CONFIRMED",
        "gas_usd": 0.20,  # 冲突的 gas 费
        "net_usd": 1.00,
    })
    fixture_path = create_retained_tmp_file(f"{meta_line}\n{tx1}\n{tx2_conflict}\n")
    with pytest.raises(ValueError, match="Duplicate financial conflict detected"):
        audit_basis_ledger(fixture_path)


def test_bool_nan_inf_rejected():
    """4. test_bool_nan_inf_rejected: NaN, Inf, bool 类型的财务数据被识别为无效数值。"""
    assert is_valid_finite_number(True) is False
    assert is_valid_finite_number(False) is False
    assert is_valid_finite_number(float("nan")) is False
    assert is_valid_finite_number(float("inf")) is False
    assert is_valid_finite_number(float("-inf")) is False
    assert is_valid_finite_number("nan") is False
    assert is_valid_finite_number("infinity") is False
    assert is_valid_finite_number(None) is False
    assert is_valid_finite_number(0.0) is True
    assert is_valid_finite_number(123.456) is True
    assert is_valid_finite_number(Decimal("456.789")) is True


def test_known_triple_mismatch_stays_labeled_source_unknown():
    """5. test_known_triple_mismatch_stays_labeled_source_unknown: 财务三元组缺失或不匹配时保持显式 UNKNOWN，不静默重构。"""
    meta_line = json.dumps({"type": "metadata", "segments": []})
    # 模拟：gross=10.0, gas=1.0，但 net_usd 为 None（未解释的缺失）
    tx_unexplained = json.dumps({
        "tx_hash": "0x4444444444444444444444444444444444444444444444444444444444444444",
        "validation_status": "CONFIRMED",
        "confirmed_gross_usd": 10.0,
        "gas_usd": 1.0,
        "net_usd": None,
    })
    fixture_path = create_retained_tmp_file(f"{meta_line}\n{tx_unexplained}\n")
    payload = audit_basis_ledger(fixture_path)

    row = payload["raw_unknown_149_rows"][0]
    # 分类为 otherdependencyunknown
    assert row["dependency_classification"] == "otherdependencyunknown"
    # 包含假设算术差值 9.0
    assert Decimal(row["hypothetical_arithmetic_delta"]) == Decimal("9.0")
    # 来源校验必须严格保持 UNKNOWN，显式拒绝静默重构
    assert "UNKNOWN_EXPLICIT_SOURCE_REMAINS_UNKNOWN_NO_SILENT_RECONSTRUCTION" in row["source_validation_flag"]
    assert row["net_usd"] is None


def test_overlapping_cohorts_unique_hash():
    """6. test_overlapping_cohorts_unique_hash: 跨组/路线计算哈希交集严格去重，不直接相加。"""
    meta_line = json.dumps({"type": "metadata", "segments": []})
    tx1 = json.dumps({
        "tx_hash": "0x5555555555555555555555555555555555555555555555555555555555555555",
        "validation_status": "CONFIRMED",
        "confirmed_gross_usd": None,
        "gas_usd": 0.01,
        "net_usd": None,
        "pools": ["0xpoolA", "0xpoolB"],
    })
    fixture_basis = create_retained_tmp_file(f"{meta_line}\n{tx1}\n")

    # 模拟两条候选路线都包含相同池子集合（重叠）
    routes_data = {
        "all_routes": [
            {"from_count": 2, "n": 6, "unknown_money_count": 1, "pool_edges": [["0xpoolA"], ["0xpoolB"]]},
            {"from_count": 3, "n": 7, "unknown_money_count": 1, "pool_edges": [["0xpoolA"], ["0xpoolB"]]},
        ]
    }
    fixture_routes = create_retained_tmp_file(json.dumps(routes_data), filename="routes.json")

    payload = audit_basis_ledger(fixture_basis, routes_path=fixture_routes)
    cand_info = payload["candidate_82_cross"]
    # 路线数为 2，但唯一交易数必须精确去重为 1，而不是 1+1=2
    assert cand_info["routes_with_unknown_count"] == 2
    assert cand_info["unique_unknown_tx_count"] == 1


def test_segment_annotation_missing_handled():
    """7. test_segment_annotation_missing_handled: segment 元数据缺失或段名未定义时安全降级。"""
    meta_line = json.dumps({"type": "metadata", "segments": []})
    tx1 = json.dumps({
        "tx_hash": "0x6666666666666666666666666666666666666666666666666666666666666666",
        "validation_status": "CONFIRMED",
        "confirmed_gross_usd": None,
        "gas_usd": 0.02,
        "net_usd": None,
        "segment": "undefined_seg_xyz",
    })
    fixture_basis = create_retained_tmp_file(f"{meta_line}\n{tx1}\n")
    payload = audit_basis_ledger(fixture_basis)
    row = payload["raw_unknown_149_rows"][0]
    assert row["segment"] == "undefined_seg_xyz"
    assert row["segment_provenance"] == {}


def test_no_inferred_price():
    """8. test_no_inferred_price: 未定价代币严格不进行价格推断，毛利保持 None。"""
    meta_line = json.dumps({"type": "metadata", "segments": []})
    tx1 = json.dumps({
        "tx_hash": "0x7777777777777777777777777777777777777777777777777777777777777777",
        "validation_status": "CONFIRMED",
        "confirmed_gross_usd": None,
        "gas_usd": 0.03,
        "net_usd": None,
        "cycle_token": "0xunpriced_token_123",
    })
    fixture_basis = create_retained_tmp_file(f"{meta_line}\n{tx1}\n")
    payload = audit_basis_ledger(fixture_basis)
    row = payload["raw_unknown_149_rows"][0]
    assert row["confirmed_gross_usd"] is None
    assert row["net_usd"] is None


def test_sample3117_optional_fixture():
    """9. test_sample3117_optional_fixture: 验证 sample3117 可选注入 join hash 机制。"""
    meta_line = json.dumps({"type": "metadata", "segments": []})
    tx1 = json.dumps({
        "tx_hash": "0x8888888888888888888888888888888888888888888888888888888888888888",
        "validation_status": "CONFIRMED",
        "confirmed_gross_usd": None,
        "gas_usd": 0.04,
        "net_usd": None,
    })
    fixture_basis = create_retained_tmp_file(f"{meta_line}\n{tx1}\n")
    sample_content = json.dumps({"tx_hash": "0x8888888888888888888888888888888888888888888888888888888888888888"})
    fixture_sample = create_retained_tmp_file(f"{sample_content}\n", filename="sample3117.jsonl")

    payload = audit_basis_ledger(fixture_basis, sample3117_path=fixture_sample)
    s_cross = payload["sample3117_cross"]
    assert s_cross["status"] == "PROCESSED"
    assert s_cross["total_sample_hashes"] == 1
    assert s_cross["intersection_count"] == 1
    assert s_cross["intersection_hashes"] == ["0x8888888888888888888888888888888888888888888888888888888888888888"]
    assert payload["raw_unknown_149_rows"][0]["is_in_sample3117"] is True


def test_full_basis_live_data():
    """10. test_full_basis_live_data: 端到端验证只读真实数据集（12403 笔全量、149 笔未知、82候选交集5笔等）。"""
    if not (os.path.exists(DEFAULT_T005_BASIS) and os.path.exists(DEFAULT_PRIMARY_GRAPH) and os.path.exists(DEFAULT_PRIMARY_ROUTES)):
        pytest.skip("Live census artifacts not accessible in current environment")

    payload = audit_basis_ledger(
        basis_path=DEFAULT_T005_BASIS,
        graph_path=DEFAULT_PRIMARY_GRAPH,
        routes_path=DEFAULT_PRIMARY_ROUTES,
    )

    summary = payload["basis_audit_summary"]
    assert summary["total_basis_tx_count"] == 12403
    assert summary["confirmed_tx_count"] == 6610
    assert summary["confirmed_sink_tx_count"] == 5793
    assert summary["invalid_status_tx_count"] == 0
    assert summary["known_net_count"] == 12254
    assert summary["unknown_net_count"] == 149

    # 验证全部 149 笔未知均为纯毛利缺失（grossmissing-only）
    assert summary["dependency_breakdown"]["grossmissing_only"] == 149
    assert summary["dependency_breakdown"]["gasmissing_only"] == 0
    assert summary["dependency_breakdown"]["bothmissing"] == 0
    assert summary["dependency_breakdown"]["otherdependencyunknown"] == 0
    assert summary["unknown_net_known_fee_subtotal_usd"] == "2.368981979788309564"

    # 验证 12254 笔已知净额三元组最大残差小于浮点容差阈值 1e-12
    residuals = payload["known_net_residuals_12254"]
    assert residuals["serialization_tolerance_verified"] is True
    assert Decimal(residuals["max_residual"]) <= Decimal("1e-12")
    assert Decimal(residuals["max_residual"]) == Decimal("7.397E-15")

    # 验证全图 5 分类分布与未知净额分布对齐
    graph_dist = payload["graph_cross_distribution"]["full_graph_unknown_distribution"]
    assert graph_dist["2parallel"] == 84
    assert graph_dist["triangle3"] == 14
    assert graph_dist["cycle4plus"] == 3
    assert graph_dist["othergraph"] == 46
    assert graph_dist["metadataunknown"] == 2
    assert payload["graph_cross_distribution"]["metadataunknown_unknown_fee_tx_count"] == 2

    # 验证 82 候选集交集精确为 5 笔交易在 3 组路线中
    cand82 = payload["candidate_82_cross"]
    assert cand82["cand82_total_routes"] == 82
    assert cand82["routes_with_unknown_count"] == 3
    assert cand82["unique_unknown_tx_count"] == 5

    # 验证总判定结论为通过
    assert payload["criteria_verification"]["all_criteria_passed"] is True
    assert payload["criteria_verification"]["verdict"] == "FULL_BASIS_UNKNOWN_CASH_LEDGER_VERIFIED"
