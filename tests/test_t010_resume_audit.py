#!/usr/bin/env python3
"""
T010 Resume Audit Verifier Tests
离线独立验证测试：
1. 历史基线与集中度去前5独立维度
2. Ramses 三池闭环 vs 单池两向拓扑及 feeABI 边界
3. 标准 Uniswap V3 点态报价与跨界传播
4. 时序持续性与退化判断 (n < 5 标 DEGENERATE)
5. 前向只读测量合同与 W-3LEG 消费清单
6. 反例测试 (ABI截断、跨界None传播、退化)
"""

import pytest
from decimal import Decimal
from tools.chain_census.t010_resume_audit import T010ResumeAudit


@pytest.fixture
def auditor():
    return T010ResumeAudit()


def test_history_baseline_and_concentration(auditor):
    """验证历史规模与三独立维度去前5集中度"""
    res = auditor.audit_history_baseline()
    
    assert res["tri_total_count"] == 6640
    assert res["tri_known_count"] == 6610
    assert res["tri_unknown_count"] == 30
    assert abs(res["observed_hours"] - 22.643017) < 1e-4
    assert abs(res["historical_observed_rate_usd_h"] - 69.993689) < 1e-4

    # 集中度三个维度去前5
    token = res["token_triplet"]
    assert abs(token["rate_usd_h"] - 48.553458) < 1e-4
    assert abs(token["top5_share_pct"] - 30.631662) < 1e-4

    pool = res["pool_combo"]
    assert abs(pool["rate_usd_h"] - 53.756845) < 1e-4
    assert abs(pool["top5_share_pct"] - 23.197583) < 1e-4

    invoker = res["invoker_pair"]
    assert abs(invoker["rate_usd_h"] - 51.930672) < 1e-4
    assert abs(invoker["top5_share_pct"] - 25.806636) < 1e-4

    # 标准工厂子集
    std = res["standard_factory_subset"]
    assert std["known_count"] == 155
    assert std["pool_count"] == 55
    assert abs(std["net_usd"] - 10.861686) < 1e-4


def test_ramses_single_vs_tri_closure_and_abi(auditor):
    """验证 Ramses 三池闭环 vs 单池两向拓扑及 feeABI 边界"""
    res = auditor.audit_ramses_single_vs_tri_closure()

    # 拓扑差异
    assert res["is_three_pool_closed_loop"] is True
    assert res["is_single_pool_bidirectional"] is True
    assert res["tri_pools_count"] == 3
    assert res["swap_pools_count"] == 1
    assert res["topology_pool_diff"] == 2

    # 同 Hash
    sh = res["same_hash_audit"]
    assert sh["is_same_hash"] is True
    assert sh["hash_diff"] == 0

    # feeProtocol uint24 vs uint8
    abi = res["fee_abi_audit"]
    assert abi["ramses_slot0_fee_protocol_type"] == "uint24"
    assert abi["chain_actual_values"] == [50000, 50000, 50000]
    assert abi["standard_uint8_max"] == 255
    assert abi["overflow_diff"] == 49745
    assert abi["is_standard_v3_compatible"] is False

    # 10 档报价
    quote = res["tri_quote_audit"]
    assert quote["total_sizes"] == 10
    assert quote["successful_within_bound"] == 9
    assert quote["profitable_sizes"] == 0
    assert quote["unprofitable_sizes"] == 9
    assert quote["unknown_boundary_sizes"] == 1
    assert quote["degenerate_count"] == 0


def test_standard_finite_quote(auditor):
    """验证标准 V3 点态有限报价结果"""
    res = auditor.audit_standard_finite_quote()
    assert res["ten_small_sizes_profitable"] == 0
    assert res["ten_small_sizes_unprofitable"] == 10
    assert res["ten_default_large_unknown"] == 10


def test_persistence_degeneration(auditor):
    """验证三池持续性缺失与样本量退化判定"""
    res = auditor.audit_persistence_and_causal_gap()
    assert res["consecutive_three_pool_count"] == 0
    assert res["is_degenerate"] is True
    assert res["degeneracy_status"] == "DEGENERATE"
    assert "MIN_SAMPLE_SIZE_5" in res["degeneracy_reason"]
    assert res["capture_100_250ms_verdict"] == "UNKNOWN"


def test_forward_measurement_contract_and_w3leg_feed(auditor):
    """验证前向只读测量合同规范与 W-3LEG 消费清单"""
    contract = auditor.generate_forward_measurement_contract()
    assert len(contract["target_pools"]) == 3
    assert contract["required_block_window"] == ">=2_CONSECUTIVE_BLOCKS (qb, qb+1, qb+2)"
    assert any(m["method"] == "slot0()" for m in contract["call_methods"])
    assert any(m["method"] == "tickBitmap(int16)" for m in contract["call_methods"])

    feed = auditor.build_w3leg_feed_consumption()
    assert len(feed["routes"]) == 1
    r = feed["routes"][0]
    assert r["route_id"] == "RAMSES_V3_TRI_TOP1_CYCLE"
    assert len(r["pools"]) == 3
    assert r["known_state"]["is_three_pool_closed_loop"] is True
    assert r["known_state"]["pointwise_gross_10"] == -2


def test_counterexamples(auditor):
    """验证反例与退化测试"""
    # 1. feeABI 溢出截断反例
    abi_ce = auditor.verify_fee_abi_overflow_counterexample()
    assert abi_ce["counterexample_passed"] is True
    assert abi_ce["truncated_uint8"] == 80
    assert abi_ce["truncation_diff"] == 49920

    # 2. 跨界严格 None 反例
    interval_ce = auditor.verify_single_interval_exceeded_counterexample()
    assert interval_ce["counterexample_passed"] is True
    assert interval_ce["is_strictly_none"] is True
    assert interval_ce["is_bad_output_rejected"] is True

    # 3. 退化判断反例
    degen_ce = auditor.verify_persistence_degeneration_status()
    assert degen_ce["is_degenerate"] is True
    assert degen_ce["status"] == "DEGENERATE"
    assert degen_ce["diff_from_threshold"] == -5
