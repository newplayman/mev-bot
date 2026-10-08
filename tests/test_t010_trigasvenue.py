#!/usr/bin/env python3
"""
Unit and integration tests for T010 Trigas Venue & Hook Profile Census Tool.
针对重复冲突 / 未知价格 / 负值 / 不足3币 / 无hook元数据 / 小样本退化 / 动态翻转等编写的测试。
"""

import sys
import os
import json
import tempfile
from decimal import Decimal
from pathlib import Path
import pytest

project_root = Path(__file__).resolve().parent.parent
if str(project_root) not in sys.path:
    sys.path.insert(0, str(project_root))

from tools.chain_census.t010_trigasvenue import (
    classify_pool,
    aggregate_group_metrics,
    analyze_t010_trigasvenue,
    assemble_flip_verdicts,
    load_receipts_from_sources,
    compute_percentiles,
    ZERO_ADDRESS,
)


def _write_jsonl(filepath: Path, rows: list):
    with open(filepath, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


def test_percentile_computation_exact():
    """测试分位数精确计算，避免浮点精度漂移。"""
    vals = [Decimal("1.0"), Decimal("2.0"), Decimal("3.0"), Decimal("4.0"), Decimal("5.0")]
    p = compute_percentiles(vals)
    assert p["p50"] == "3.000000"
    assert p["p25"] == "2.000000"
    assert p["p75"] == "4.000000"

    empty_p = compute_percentiles([])
    assert empty_p["p50"] is None


def test_classify_pool_semantics():
    """测试池型与 Hook 状态分类的第一性原理。"""
    # 1. V4 正常解析带 Hook
    v4_hooked = {
        "venue": "uniswap_v4",
        "is_v4": True,
        "hooks": "0xe5e702641ea86f4ae6cc3cdaed2b886f976be044",
        "status": "RESOLVED",
    }
    c1 = classify_pool("p1", v4_hooked)
    assert c1["version"] == "V4"
    assert c1["hook_class"] == "HOOKED"
    assert c1["hook_address"] == "0xe5e702641ea86f4ae6cc3cdaed2b886f976be044"

    # 2. V4 全零地址为 NO_HOOK
    v4_zero_hook = {
        "venue": "uniswap_v4",
        "is_v4": True,
        "hooks": ZERO_ADDRESS,
        "status": "RESOLVED",
    }
    c2 = classify_pool("p2", v4_zero_hook)
    assert c2["version"] == "V4"
    assert c2["hook_class"] == "NO_HOOK"

    # 3. V4 Hook 非零但未解析 (metadata 缺失)
    v4_unresolved = {
        "venue": "uniswap_v4",
        "is_v4": True,
        "hooks": "0xe5e702641ea86f4ae6cc3cdaed2b886f976be044",
        "status": "PENDING",
    }
    c3 = classify_pool("p3", v4_unresolved)
    assert c3["version"] == "V4"
    assert c3["hook_class"] == "UNKNOWN_HOOK_METADATA"

    # 4. V3 原生无 Hook
    v3_pool = {
        "venue": "uniswap_v3",
        "is_v3": True,
        "status": "RESOLVED",
    }
    c4 = classify_pool("p4", v3_pool)
    assert c4["version"] == "V3"
    assert c4["hook_class"] == "NO_HOOK"

    # 5. 元数据缺失
    c5 = classify_pool("p5", None)
    assert c5["version"] == "UNKNOWN"
    assert c5["hook_class"] == "UNKNOWN_HOOK_METADATA"


def test_duplicate_and_conflict_poisoning():
    """测试同一 Hash 完全相同去重，数据冲突整笔投毒。"""
    tmpdir = Path(tempfile.mkdtemp(prefix="t010_test_dup_"))
    basis_file = tmpdir / "basis.jsonl"

    row_base = {
        "tx_hash": "0xaaa1",
        "block_number": 100,
        "swap_count": 3,
        "pools": ["p1", "p2", "p3"],
        "tokens": ["t1", "t2", "t3"],
        "validation_status": "CONFIRMED",
        "gross_usd": 10.0,
        "gas_usd": 1.0,
        "net_usd": 9.0,
        "segment": "seg1",
    }
    # 完全重复行
    row_dup = dict(row_base)

    # 冲突行
    row_conflict_a = {
        "tx_hash": "0xbbb2",
        "block_number": 101,
        "swap_count": 3,
        "pools": ["p1", "p2", "p3"],
        "tokens": ["t1", "t2", "t3"],
        "validation_status": "CONFIRMED",
        "gross_usd": 20.0,
        "gas_usd": 1.0,
        "net_usd": 19.0,
        "segment": "seg1",
    }
    row_conflict_b = dict(row_conflict_a)
    row_conflict_b["gross_usd"] = 99.0  # 发生冲突

    _write_jsonl(basis_file, [
        {"type": "metadata", "schema": "test"},
        row_base,
        row_dup,
        row_conflict_a,
        row_conflict_b,
    ])

    res = analyze_t010_trigasvenue(str(basis_file), min_sample_size=1)
    audit = res["conservation_audit"]

    # 0xaaa1 应被接受且仅计 1 次，重复计数 +1
    # 0xbbb2 因冲突被投毒剔除
    assert audit["filtered_identical_duplicates"] == 1
    assert audit["filtered_conflict_poisoned"] == 1
    assert audit["total_accepted_n"] == 1
    assert res["records_count"] == 1


def test_unknown_pricing_and_negative_net_preservation():
    """测试未知价格 (None) 保持守恒，负 net 保留且不丢弃。"""
    tmpdir = Path(tempfile.mkdtemp(prefix="t010_test_pricing_"))
    basis_file = tmpdir / "basis.jsonl"

    rows = [
        {"type": "metadata"},
        # 正常正净利
        {
            "tx_hash": "0x111",
            "swap_count": 3,
            "pools": ["p1", "p2", "p3"],
            "tokens": ["t1", "t2", "t3"],
            "validation_status": "CONFIRMED",
            "gross_usd": 5.0,
            "gas_usd": 1.0,
            "net_usd": 4.0,
            "segment": "seg1",
        },
        # 负净利 (亏损)
        {
            "tx_hash": "0x222",
            "swap_count": 3,
            "pools": ["p1", "p2", "p3"],
            "tokens": ["t1", "t2", "t3"],
            "validation_status": "CONFIRMED",
            "gross_usd": 1.0,
            "gas_usd": 2.5,
            "net_usd": -1.5,
            "segment": "seg1",
        },
        # 未知价格 (None)
        {
            "tx_hash": "0x333",
            "swap_count": 3,
            "pools": ["p1", "p2", "p3"],
            "tokens": ["t1", "t2", "t3"],
            "validation_status": "CONFIRMED",
            "gross_usd": None,
            "gas_usd": 0.5,
            "net_usd": None,
            "segment": "seg1",
        },
    ]
    _write_jsonl(basis_file, rows)

    res = analyze_t010_trigasvenue(str(basis_file), min_sample_size=1)
    overall = res["overall_summary"]

    assert overall["sample_size_n"] == 3
    # Gross
    assert overall["gross_usd"]["known_n"] == 2
    assert overall["gross_usd"]["unknown_n"] == 1
    assert overall["gross_usd"]["sum"] == "6.000000"

    # Net 保留负值
    assert overall["net_usd"]["known_n"] == 2
    assert overall["net_usd"]["unknown_n"] == 1
    assert overall["net_usd"]["sum"] == "2.500000"  # 4.0 + (-1.5) = 2.5
    assert overall["net_negative"]["negative_n"] == 1
    assert overall["net_negative"]["negative_min"] == "-1.500000"


def test_insufficient_tokens_and_non_triangular():
    """测试不足3币/池以及非三腿交易被严格过滤。"""
    tmpdir = Path(tempfile.mkdtemp(prefix="t010_test_triangle_"))
    basis_file = tmpdir / "basis.jsonl"

    rows = [
        {"type": "metadata"},
        # 2 腿交易
        {
            "tx_hash": "0x2leg",
            "swap_count": 2,
            "pools": ["p1", "p2"],
            "tokens": ["t1", "t2"],
            "validation_status": "CONFIRMED",
            "gross_usd": 1.0,
            "gas_usd": 0.1,
            "net_usd": 0.9,
        },
        # 标注 swap_count=3 但代币不足 3
        {
            "tx_hash": "0xbad_tokens",
            "swap_count": 3,
            "pools": ["p1", "p2", "p3"],
            "tokens": ["t1", "t2"],  # 仅 2 个
            "validation_status": "CONFIRMED",
            "gross_usd": 1.0,
            "gas_usd": 0.1,
            "net_usd": 0.9,
        },
        # 正常 3 腿
        {
            "tx_hash": "0xgood",
            "swap_count": 3,
            "pools": ["p1", "p2", "p3"],
            "tokens": ["t1", "t2", "t3"],
            "validation_status": "CONFIRMED",
            "gross_usd": 1.0,
            "gas_usd": 0.1,
            "net_usd": 0.9,
        },
    ]
    _write_jsonl(basis_file, rows)

    res = analyze_t010_trigasvenue(str(basis_file), min_sample_size=1)
    audit = res["conservation_audit"]

    assert audit["total_accepted_n"] == 1
    assert audit["filtered_non_triangular"] == 2


def test_small_sample_degeneracy_flagging():
    """测试样本量小于阈值时显式标记 DEGENERATE 并排除出总判。"""
    records = [
        {
            "gross_usd": Decimal("1.0"),
            "gas_usd": Decimal("0.1"),
            "net_usd": Decimal("0.9"),
            "receipt_matched": False,
            "gas_used": None,
            "effective_gas_price": None,
        }
    ] * 5  # 仅 5 个样本

    # 阈值 10
    stats = aggregate_group_metrics(records, "TEST_GROUP", min_sample_size=10)
    assert stats["is_degenerate"] is True
    assert "小于最小有效阈值 10" in stats["degeneracy_reason"]

    # 阈值 5
    stats_ok = aggregate_group_metrics(records, "TEST_GROUP", min_sample_size=5)
    assert stats_ok["is_degenerate"] is False
    assert stats_ok["degeneracy_reason"] is None


def test_receipt_strict_matching_and_no_usd_derivation():
    """测试收据原件严格匹配，缺失保持 UNKNOWN，绝不按美元倒推。"""
    tmpdir = Path(tempfile.mkdtemp(prefix="t010_test_receipt_"))
    basis_file = tmpdir / "basis.jsonl"
    receipt_file = tmpdir / "receipts.jsonl"

    _write_jsonl(receipt_file, [
        {
            "result": {
                "transactionHash": "0xmatched",
                "gasUsed": "0x5208",  # 21000
                "effectiveGasPrice": "0x3b9aca00",  # 1 gwei
            }
        }
    ])

    _write_jsonl(basis_file, [
        {"type": "metadata"},
        {
            "tx_hash": "0xmatched",
            "swap_count": 3,
            "pools": ["p1", "p2", "p3"],
            "tokens": ["t1", "t2", "t3"],
            "validation_status": "CONFIRMED",
            "gross_usd": 1.0,
            "gas_usd": 0.05,
            "net_usd": 0.95,
        },
        {
            "tx_hash": "0xunmatched",
            "swap_count": 3,
            "pools": ["p1", "p2", "p3"],
            "tokens": ["t1", "t2", "t3"],
            "validation_status": "CONFIRMED",
            "gross_usd": 2.0,
            "gas_usd": 0.10,
            "net_usd": 1.90,
        },
    ])

    res = analyze_t010_trigasvenue(str(basis_file), receipt_sources=[str(receipt_file)], min_sample_size=1)
    txs = {r["tx_hash"]: r for r in res["tx_records"]}

    assert txs["0xmatched"]["receipt_matched"] is True
    assert txs["0xmatched"]["gas_used"] == 21000
    assert txs["0xmatched"]["gas_units_source"] == "RAW_RECEIPT"

    assert txs["0xunmatched"]["receipt_matched"] is False
    assert txs["0xunmatched"]["gas_used"] is None
    assert txs["0xunmatched"]["gas_units_source"] == "UNKNOWN"


def test_dynamic_verdicts_flip():
    """测试判据变量翻转时结论自动翻转，绝无死编码。"""
    # 场景 A: Hook 净利高于 NoHook
    overall = {
        "sample_size_n": 100,
        "receipt_units": {"receipt_matched_n": 0, "receipt_unknown_n": 100, "receipt_coverage_pct": "0.00%"},
        "net_negative": {"negative_n": 0, "negative_pct": "0.00%", "negative_min": None},
    }
    hook_a = {
        "NO_HOOK": {
            "sample_size_n": 50,
            "net_usd": {"mean": "0.100000"},
            "gas_usd": {"mean": "0.020000"},
            "receipt_units": {"receipt_matched_n": 0},
        },
        "HOOKED": {
            "sample_size_n": 50,
            "net_usd": {"mean": "0.300000"},
            "gas_usd": {"mean": "0.015000"},
            "receipt_units": {"receipt_matched_n": 0},
        },
        "UNKNOWN_HOOK": {"sample_size_n": 0},
    }
    v_a = assemble_flip_verdicts(overall, hook_a, {}, "CONSERVED", {}, min_sample_size=30)
    hook_sentence_a = [s for s in v_a["verdict_sentences"] if "Hook 收益画像比较" in s][0]
    assert "HOOKED 组平均净利高于 NO_HOOK 组" in hook_sentence_a
    assert "+0.200000 USD" in hook_sentence_a

    # 场景 B: 翻转数据使得 Hook 净利低于 NoHook
    hook_b = {
        "NO_HOOK": {
            "sample_size_n": 50,
            "net_usd": {"mean": "0.500000"},
            "gas_usd": {"mean": "0.020000"},
            "receipt_units": {"receipt_matched_n": 0},
        },
        "HOOKED": {
            "sample_size_n": 50,
            "net_usd": {"mean": "0.200000"},
            "gas_usd": {"mean": "0.030000"},
            "receipt_units": {"receipt_matched_n": 0},
        },
        "UNKNOWN_HOOK": {"sample_size_n": 0},
    }
    v_b = assemble_flip_verdicts(overall, hook_b, {}, "CONSERVED", {}, min_sample_size=30)
    hook_sentence_b = [s for s in v_b["verdict_sentences"] if "Hook 收益画像比较" in s][0]
    assert "HOOKED 组平均净利低于 NO_HOOK 组" in hook_sentence_b
    assert "-0.300000 USD" in hook_sentence_b


def test_real_dataset_integrity_and_conservation():
    """在实际现有输入上进行第一性原理总分母守恒与完整性回归测试。"""
    real_basis = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl"
    if not os.path.exists(real_basis):
        pytest.skip(f"现有基准文件未找到: {real_basis}")

    res = analyze_t010_trigasvenue(
        basis_path=real_basis,
        receipt_sources=[
            "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006_top50_receipts.jsonl",
            "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006_top50_receipts_complete.jsonl",
            "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_newpool_receipts.jsonl",
        ],
        min_sample_size=30,
    )

    audit = res["conservation_audit"]
    assert audit["status"] == "CONSERVED"
    assert audit["total_accepted_n"] == 5892
    assert audit["sum_hook_cohort_n"] == 5892
    assert audit["sum_combo_n"] == 5892
    assert audit["sum_segment_n"] == 5892

    cohorts = res["hook_cohort_summaries"]
    assert cohorts["NO_HOOK"]["sample_size_n"] == 4195
    assert cohorts["HOOKED"]["sample_size_n"] == 1474
    assert cohorts["UNKNOWN_HOOK"]["sample_size_n"] == 223

    overall = res["overall_summary"]
    assert overall["sample_size_n"] == 5892
    assert overall["net_negative"]["negative_n"] == 405
    assert overall["receipt_units"]["receipt_matched_n"] == 35

    assert len(res["tx_records"]) == 5892
