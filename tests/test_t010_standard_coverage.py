#!/usr/bin/env python3
"""T010 标准工厂三腿覆盖审查单元与反例测试集 (Unit and Counterexample Tests)."""

from decimal import Decimal
import json
from pathlib import Path
import sys

repo_root = Path(__file__).resolve().parent.parent
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))

import pytest

from tools.chain_census.t010_standard_coverage import (
    classify_pool_factory,
    compute_concentration,
    analyze_cohort,
    load_basis_and_classify,
    generate_coverage_report,
    STANDARD_FACTORY,
    RAMSES_FACTORY,
    ThreeLegTx,
    SegmentMetadata,
)


def test_classify_pool_factory_strict():
    """测试严格按 factory 字段拆分，缺 metadata 不猜工厂，venue 为 v3 绝不默认 standard。"""
    # 1. 缺 metadata
    assert classify_pool_factory("0x123", None) == "UNKNOWN"
    assert classify_pool_factory("0x123", {}) == "UNKNOWN"
    
    # 2. venue 为 v3 但缺 factory 或 factory 未知
    meta_v3_no_fac = {"venue": "uniswap_v3", "fee": 500}
    assert classify_pool_factory("0x123", meta_v3_no_fac) == "UNKNOWN"
    
    # 3. 标准 Uniswap V3 工厂 (大写小写不敏感)
    meta_std = {"venue": "uniswap_v3", "factory": STANDARD_FACTORY.upper()}
    assert classify_pool_factory("0x123", meta_std) == "standard"
    
    # 4. Ramses 工厂或 venue
    meta_ramses_fac = {"venue": "ramses_v3", "factory": RAMSES_FACTORY}
    assert classify_pool_factory("0x123", meta_ramses_fac) == "ramses"
    meta_ramses_ven = {"venue": "ramses_v3", "factory": "0x9999"}
    assert classify_pool_factory("0x123", meta_ramses_ven) == "ramses"
    
    # 5. 其他已知 V3 工厂
    meta_other_v3 = {"venue": "other_v3_factory_0x16494a80", "factory": "0x16494a80e08bcb9285d87b67149d7b01774d82f8"}
    assert classify_pool_factory("0x123", meta_other_v3) == "other"
    
    # 6. Uniswap V4
    meta_v4 = {"venue": "uniswap_v4", "is_v4": True}
    assert classify_pool_factory("0x123", meta_v4) == "other"


def test_negative_net_usd_no_truncation():
    """反例测试：负收益绝不进行 max(0, x) 截断，保留真实累加求和。"""
    txs = [
        ThreeLegTx(
            tx_hash="0x1",
            block_number=1,
            transaction_index=0,
            segment="seg1",
            invoker_from="0xa",
            invoker_to="0xb",
            swap_count=3,
            pools=["0xp1", "0xp2", "0xp3"],
            tokens=["0xt1", "0xt2", "0xt3"],
            cycle_token="0xt1",
            validation_status="CONFIRMED",
            confirmed_gross_usd=Decimal("10.0"),
            gas_usd=Decimal("15.0"),
            net_usd=Decimal("-5.0"),  # 负净收益
            touches_hooked=False,
            venue_combo="v3",
            pool_factories=["standard", "standard", "standard"],
            factory_combo="standard+standard+standard",
            is_all_standard=True,
            is_pure_v3=True,
            canonical_tokens="t1-t2-t3",
            canonical_pools="p1-p2-p3",
            invoker_pair="a->b",
        ),
        ThreeLegTx(
            tx_hash="0x2",
            block_number=2,
            transaction_index=1,
            segment="seg1",
            invoker_from="0xa",
            invoker_to="0xb",
            swap_count=3,
            pools=["0xp1", "0xp2", "0xp3"],
            tokens=["0xt1", "0xt2", "0xt3"],
            cycle_token="0xt1",
            validation_status="CONFIRMED",
            confirmed_gross_usd=Decimal("20.0"),
            gas_usd=Decimal("8.0"),
            net_usd=Decimal("12.0"),
            touches_hooked=False,
            venue_combo="v3",
            pool_factories=["standard", "standard", "standard"],
            factory_combo="standard+standard+standard",
            is_all_standard=True,
            is_pure_v3=True,
            canonical_tokens="t1-t2-t3",
            canonical_pools="p1-p2-p3",
            invoker_pair="a->b",
        ),
    ]
    
    # 模拟分析群体 (min_sample=1)
    res = analyze_cohort("test", "test cohort", txs, Decimal("1.0"), min_sample=1)
    # 总净收益应为 12.0 + (-5.0) = 7.0，而非 12.0 + 0 = 12.0
    assert res.total_net_usd == Decimal("7.0")
    assert res.negative_net_count == 1
    assert res.known_net_count == 2


def test_degenerate_detection():
    """反例测试：样本量过小或分母小时为0时，显式标记 DEGENERATE 并给出原因。"""
    txs = [
        ThreeLegTx(
            tx_hash="0x1",
            block_number=1,
            transaction_index=0,
            segment="seg1",
            invoker_from="0xa",
            invoker_to="0xb",
            swap_count=3,
            pools=["0xp1", "0xp2", "0xp3"],
            tokens=["0xt1", "0xt2", "0xt3"],
            cycle_token="0xt1",
            validation_status="CONFIRMED",
            confirmed_gross_usd=Decimal("5.0"),
            gas_usd=Decimal("2.0"),
            net_usd=Decimal("3.0"),
            touches_hooked=False,
            venue_combo="v3",
            pool_factories=["standard", "standard", "standard"],
            factory_combo="standard+standard+standard",
            is_all_standard=True,
            is_pure_v3=True,
            canonical_tokens="t1-t2-t3",
            canonical_pools="p1-p2-p3",
            invoker_pair="a->b",
        )
    ]
    
    # 1. 样本量 n=1 < 5
    res1 = analyze_cohort("small_sample", "desc", txs, Decimal("10.0"), min_sample=5)
    assert res1.is_degenerate is True
    assert "样本量过小" in res1.degeneration_reason
    
    # 2. 分母小时为 0
    res2 = analyze_cohort("zero_hour", "desc", txs, Decimal("0.0"), min_sample=1)
    assert res2.is_degenerate is True
    assert "窗口总时长非正数" in res2.degeneration_reason


def test_dynamic_verdict_flipping():
    """测试结论句子随数据客观翻转，证明绝无预先写死任何定性结论。"""
    seg = SegmentMetadata("seg1", 1, 100, Decimal("3600"), Decimal("2500"), [])
    
    # 情况 A: 覆盖率极低 (std 1 笔 vs pure_v3 100 笔)
    c_std_low = analyze_cohort("std", "std", [], Decimal("1.0"), min_sample=0)
    c_std_low.total_tx_count = 5
    c_std_low.total_net_usd = Decimal("10.0")
    
    c_pure_high = analyze_cohort("v3", "v3", [], Decimal("1.0"), min_sample=0)
    c_pure_high.total_tx_count = 100
    c_pure_high.total_net_usd = Decimal("500.0")
    
    c_rest = analyze_cohort("rest", "rest", [], Decimal("1.0"), min_sample=0)
    c_all = analyze_cohort("all", "all", [], Decimal("1.0"), min_sample=0)
    c_all.total_tx_count = 200
    c_all.total_net_usd = Decimal("1000.0")
    
    summ_a, md_a = generate_coverage_report(
        "sha_b", "sha_c", Decimal("1.0"), [seg],
        c_std_low, c_pure_high, c_rest, c_all, {}
    )
    assert summ_a["verdict"]["coverage_tier"] == "VERY_LOW"
    assert "VERY_LOW" in summ_a["verdict"]["verdict_summary"]
    
    # 情况 B: 覆盖率极高 (std 90 笔 vs pure_v3 100 笔)
    c_std_high = analyze_cohort("std", "std", [], Decimal("1.0"), min_sample=0)
    c_std_high.total_tx_count = 90
    c_std_high.total_net_usd = Decimal("450.0")
    
    summ_b, md_b = generate_coverage_report(
        "sha_b", "sha_c", Decimal("1.0"), [seg],
        c_std_high, c_pure_high, c_rest, c_all, {}
    )
    assert summ_b["verdict"]["coverage_tier"] == "HIGH"
    assert "HIGH" in summ_b["verdict"]["verdict_summary"]


def test_basis_fixture_loading(tmp_path: Path):
    """测试模拟 basis jsonl 文件加载与 155 纯标准判定逻辑。"""
    basis_file = tmp_path / "mock_basis.jsonl"
    meta_line = json.dumps({
        "type": "metadata",
        "segments": [
            {"segment": "seg1", "from_block": 100, "to_block": 200, "window_seconds": 3600.0, "eth_usd": 2500.0}
        ]
    })
    
    # Tx 1: 三腿全部为标准 Uniswap V3
    tx1 = json.dumps({
        "tx_hash": "0xaaa1",
        "block_number": 101,
        "swap_count": 3,
        "pools": ["0xp1", "0xp2", "0xp3"],
        "tokens": ["0xt1", "0xt2", "0xt3"],
        "validation_status": "CONFIRMED",
        "confirmed_gross_usd": 5.0,
        "gas_usd": 1.0,
        "net_usd": 4.0,
        "venue_combo": "v3",
        "pool_details": {
            "0xp1": {"factory": STANDARD_FACTORY, "venue": "uniswap_v3"},
            "0xp2": {"factory": STANDARD_FACTORY, "venue": "uniswap_v3"},
            "0xp3": {"factory": STANDARD_FACTORY, "venue": "uniswap_v3"},
        }
    })
    
    # Tx 2: 2 腿标准 + 1 腿 Ramses (纯 V3 但不是全标准)
    tx2 = json.dumps({
        "tx_hash": "0xaaa2",
        "block_number": 102,
        "swap_count": 3,
        "pools": ["0xp1", "0xp2", "0xp4"],
        "tokens": ["0xt1", "0xt2", "0xt4"],
        "validation_status": "CONFIRMED",
        "confirmed_gross_usd": 10.0,
        "gas_usd": 2.0,
        "net_usd": 8.0,
        "venue_combo": "v3",
        "pool_details": {
            "0xp1": {"factory": STANDARD_FACTORY, "venue": "uniswap_v3"},
            "0xp2": {"factory": STANDARD_FACTORY, "venue": "uniswap_v3"},
            "0xp4": {"factory": RAMSES_FACTORY, "venue": "ramses_v3"},
        }
    })
    
    basis_file.write_text(f"{meta_line}\n{tx1}\n{tx2}\n", encoding="utf-8")
    
    segs, hours, tx_list, fac_counts = load_basis_and_classify(basis_file)
    assert len(segs) == 1
    assert hours == Decimal("1.0")
    assert len(tx_list) == 2
    
    # tx1 是全标准
    assert tx_list[0].is_all_standard is True
    assert tx_list[0].is_pure_v3 is True
    
    # tx2 是纯 V3 但非全标准
    assert tx_list[1].is_all_standard is False
    assert tx_list[1].is_pure_v3 is True
    assert tx_list[1].factory_combo == "ramses+standard+standard"


def test_real_data_exact_verification_if_present():
    """如果全六段真实数据存在，验证真实数据笔数吻合。"""
    real_basis = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_seg6_extraction/basis_final_six_segments.jsonl")
    if not real_basis.exists():
        pytest.skip("真实 basis 文件不存在，跳过完整校验")
        
    segs, hours, tx_list, _ = load_basis_and_classify(real_basis)
    assert len(segs) == 6
    assert abs(hours - Decimal("22.643017354556")) < Decimal("0.001")
    assert len(tx_list) == 6640
    
    cand_std_155 = [t for t in tx_list if t.is_all_standard]
    pure_v3_1914 = [t for t in tx_list if t.is_pure_v3]
    rest_v3_1759 = [t for t in pure_v3_1914 if not t.is_all_standard]
    
    assert len(cand_std_155) == 155
    assert len(pure_v3_1914) == 1914
    assert len(rest_v3_1759) == 1759
    
    # 验证净收益总值与 primary check 一致
    pure_v3_net = sum(t.net_usd for t in pure_v3_1914 if t.net_usd is not None)
    assert abs(pure_v3_net - Decimal("302.790093750489659274058")) < Decimal("0.0001")
