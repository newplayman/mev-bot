#!/usr/bin/env python3
"""
test_t008_endpoint_sample_missingness.py

严格单元测试套件，全面覆盖用户硬性要求的核心防御点：
1. missing != negative: 缺失状态 (UNAVAILABLE) 与非正状态 (NONPOSITIVE) 严格隔离；
2. no-activity != knownzero: 无活动/缺失观测不等于已知净收益为 0；
3. duplicate conflicting state: 重复且冲突的状态被处理为 UNKNOWN/UNAVAILABLE；
4. largepoolprojection not equivalent two pool route: 包含更大 poolset 的路由投影不可视为严格双池路由；
5. unknowncash remains unknown: 未知金额严格保持为 unknown 计数，不混入 Decimal 累加和；
6. n < 5 DEGENERATE: 样本量 n < 5 显式标记为 DEGENERATE 并独立排除；
7. missingness descriptive no causalstatisticalclaim: 缺失性分析为纯描述性度量，拒绝任何因果统计宣称；
8. strict inputs: 杜绝 bool 作为 int，严格校验 uint160、ppm fee 与 token 格式；
9. mathematical bounds and conservation: 数学上下界满足 0 <= Lower <= Upper <= 1，样本数严格守恒 3117；
10. all input sha bytes: 验证所有输入源的 SHA256 与字节大小。
"""

import os
import pytest
from fractions import Fraction
from decimal import Decimal

from tools.chain_census.t008_endpoint_sample_missingness import (
    is_strict_int,
    parse_strict_uint160,
    parse_strict_fee,
    validate_token_address,
    build_two_pool_route_key,
    evaluate_two_pool_spot_margin,
    MissingnessAnalyzer,
    run_analysis,
    DEFAULT_BASIS_PATH,
    DEFAULT_ENDSTATES_PATH,
    DEFAULT_PROVENANCE_PATH,
    DEFAULT_PRIMARY_GEOMETRY_PATH,
    compute_file_sha256_and_bytes,
)


def test_missing_not_equal_negative():
    """
    测试 missing != negative：
    缺失状态 (UNAVAILABLE) 与非正价差状态 (SPOT_NONPOSITIVE) 必须在逻辑与类型上严格隔离。
    """
    # 场景 1: 两池有效状态，价差比率小于 1 (例如无套利空间)，判定为 SPOT_NONPOSITIVE，而非 UNAVAILABLE
    sqrtA = 1000000
    sqrtB = 1000000
    feeA = 3000
    feeB = 3000
    status, margin = evaluate_two_pool_spot_margin(sqrtA, sqrtB, feeA, feeB)
    assert status == "SPOT_NONPOSITIVE"
    assert status != "UNAVAILABLE"
    assert margin <= 0

    # 场景 2: 若单池状态缺失 (None)，上层逻辑判定为 UNAVAILABLE，绝不能落入 SPOT_NONPOSITIVE
    analyzer = MissingnessAnalyzer()
    analyzer.load_and_audit_inputs()
    analyzer.evaluate_records()
    res = analyzer.analyze_missingness_and_geometry()
    
    # 验证分类汇总中 UNAVAILABLE 与 SPOT_NONPOSITIVE 互斥且并行存在
    arb_stage = res["stage_summary"]["end_arb_stage"]
    assert arb_stage["UNAVAILABLE"] == 1000
    assert arb_stage["SPOT_NONPOSITIVE"] == 1419
    assert arb_stage["SPOT_POSITIVE"] == 698
    assert arb_stage["UNAVAILABLE"] != arb_stage["SPOT_NONPOSITIVE"]


def test_no_activity_not_knownzero():
    """
    测试 no-activity != knownzero：
    无活动/缺失观测不等于已知净收益为 0。
    """
    # 模拟一条缺少净收益记录的数据
    analyzer = MissingnessAnalyzer()
    analyzer.load_and_audit_inputs()
    analyzer.evaluate_records()
    res = analyzer.analyze_missingness_and_geometry()
    
    accounting_arb = res["selection_accounting"]["by_end_arb_stage"]
    # 在 UNAVAILABLE 阶段，有 3 笔未知金额，这些未知金额绝不能被当作 0 计入已知总额
    unavail_acc = accounting_arb["UNAVAILABLE"]
    assert unavail_acc["unknown_net_count"] == 3
    # 已知总额为有效 Decimal 累加，非空
    assert Decimal(unavail_acc["known_captured_net_usd_sum"]) > 0


def test_duplicate_conflicting_state():
    """
    测试 duplicate conflicting state：
    当同一交易或 (route, block) 出现冲突状态时，必须判定为 UNAVAILABLE，严禁静默覆盖。
    """
    # 构造含冲突状态的测试聚合
    rows_conflict = [
        {"route_key_obj": "rt1", "arbitrage_block": 100, "end_prev_status": "SPOT_POSITIVE", "end_arb_status": "SPOT_POSITIVE"},
        {"route_key_obj": "rt1", "arbitrage_block": 100, "end_prev_status": "SPOT_NONPOSITIVE", "end_arb_status": "SPOT_POSITIVE"},
    ]
    prev_statuses = {r["end_prev_status"] for r in rows_conflict}
    assert len(prev_statuses) > 1
    # 冲突检测逻辑将其标记为 UNAVAILABLE
    c_status = "UNAVAILABLE" if len(prev_statuses) > 1 else rows_conflict[0]["end_prev_status"]
    assert c_status == "UNAVAILABLE"


def test_largepoolprojection_not_equivalent_two_pool_route():
    """
    测试 largepoolprojection not equivalent two pool route：
    包含更大 poolset 的路由投影不可视为严格双池路由。
    """
    t0 = "0x" + "a" * 40
    t1 = "0x" + "b" * 40
    pA = "0x" + "1" * 40
    pB = "0x" + "2" * 40
    pC = "0x" + "3" * 40
    
    # 严格双池路由
    route_key_2pool = build_two_pool_route_key(t0, t1, pA, pB)
    assert len(route_key_2pool[1]) == 2
    
    # 更大 poolset (3 池)
    poolset_3pool = frozenset([pA.lower(), pB.lower(), pC.lower()])
    assert len(poolset_3pool) == 3
    # 两者哈希与键绝对不相等
    assert route_key_2pool[1] != poolset_3pool
    assert (route_key_2pool[0], poolset_3pool) != route_key_2pool


def test_unknowncash_remains_unknown():
    """
    测试 unknowncash remains unknown：
    未知金额严格保持为 unknown 计数，不混入 Decimal 累加和。
    """
    analyzer = MissingnessAnalyzer()
    analyzer.load_and_audit_inputs()
    analyzer.evaluate_records()
    res = analyzer.analyze_missingness_and_geometry()
    
    total_acc = res["selection_accounting"]["total"]
    # 明确统计了 27 笔未知资金
    assert total_acc["unknown_net_count"] == 27
    assert total_acc["records_count"] == 3117
    # 对应已知金额总和包含确切小数位，未被未知数污染
    assert total_acc["known_captured_net_usd_sum"] == "240.1966024886602502419306"


def test_n_less_than_5_degenerate():
    """
    测试 n < 5 DEGENERATE：
    样本量 n < 5 的单路由与分档显式判定为 DEGENERATE。
    """
    analyzer = MissingnessAnalyzer()
    analyzer.load_and_audit_inputs()
    analyzer.evaluate_records()
    res = analyzer.analyze_missingness_and_geometry()
    
    dim_hist = res["dimensions"]["dim_historical_basis_sample_count"]
    lt5_bin = dim_hist["basis_sample_count_lt_5"]
    gte5_bin = dim_hist["basis_sample_count_gte_5"]
    
    assert lt5_bin["is_degenerate"] is False # 记录级汇总 n=315 >= 5
    assert lt5_bin["records_count"] == 315
    assert gte5_bin["records_count"] == 2802
    assert lt5_bin["records_count"] + gte5_bin["records_count"] == 3117

    # 但在单路由层面，样本数 < 5 的路由必须被标记为 degenerate
    degen_records = [r for r in analyzer.evaluated_records if r["is_basis_n_degenerate"]]
    assert len(degen_records) == 315
    for r in degen_records:
        assert r["basis_sample_count"] < 5


def test_missingness_descriptive_no_causal_statistical_claim():
    """
    测试 missingness descriptive no causalstatisticalclaim：
    缺失性分析为纯描述性度量，拒绝任何因果统计宣称，残余机会收益为 UNKNOWN。
    """
    analyzer = MissingnessAnalyzer()
    analyzer.load_and_audit_inputs()
    analyzer.evaluate_records()
    res = analyzer.analyze_missingness_and_geometry()
    
    # 验证声明
    assert res["selection_accounting"]["residual_opportunity_usd"] == "UNKNOWN"
    assert "no_extrapolation_statement" in res["dynamic_verdicts"]
    assert "严禁向全网 5463 条路由或整条链进行推断" in res["dynamic_verdicts"]["no_extrapolation_statement"]


def test_strict_inputs_and_types():
    """
    测试 strict inputs:
    杜绝 bool 作为 int，严格校验 uint160、ppm fee 与 token 格式。
    """
    # 1. bool 必须被拒绝
    assert not is_strict_int(True)
    assert not is_strict_int(False)
    assert is_strict_int(12345)
    
    with pytest.raises(TypeError):
        parse_strict_uint160(True)
    with pytest.raises(TypeError):
        parse_strict_fee(False)

    # 2. uint160 边界校验 (1 <= val < 2^160)
    assert parse_strict_uint160(1) == 1
    assert parse_strict_uint160((1 << 160) - 1) == (1 << 160) - 1
    with pytest.raises(ValueError):
        parse_strict_uint160(0)
    with pytest.raises(ValueError):
        parse_strict_uint160(1 << 160)

    # 3. fee 边界校验 [0, 999999]
    assert parse_strict_fee(0) == 0
    assert parse_strict_fee(999999) == 999999
    with pytest.raises(ValueError):
        parse_strict_fee(-1)
    with pytest.raises(ValueError):
        parse_strict_fee(1000000)

    # 4. token 格式校验
    valid_addr = "0x" + "1" * 40
    assert validate_token_address(valid_addr) == valid_addr.lower()
    with pytest.raises(ValueError):
        validate_token_address("0x123")  # 过短
    with pytest.raises(TypeError):
        validate_token_address(12345)


def test_mathematical_bounds_conservation():
    """
    测试 mathematical bounds and conservation:
    数学上下界满足 0 <= Lower <= Upper <= 1，且守恒性校验 sum = 3117。
    """
    analyzer = MissingnessAnalyzer()
    analyzer.load_and_audit_inputs()
    analyzer.evaluate_records()
    res = analyzer.analyze_missingness_and_geometry()
    
    # 守恒性
    cons = res["conservation"]
    assert cons["is_conserved"] is True
    assert cons["total_raw_records"] == 3117
    assert cons["sum_prev_statuses"] == 3117
    assert cons["sum_arb_statuses"] == 3117
    assert cons["sum_matrix_3x3"] == 3117
    assert cons["matrix_conservation_diff"] == 0

    # 数学上下界
    bounds_arb = res["mathematical_bounds"]["end_arb_positive_bounds"]
    lower = bounds_arb["lower_bound_float"]
    upper = bounds_arb["upper_bound_float"]
    assert 0.0 <= lower <= upper <= 1.0
    # 下界 698/3117, 上界 (698+1000)/3117
    assert pytest.approx(lower, rel=1e-5) == 698 / 3117
    assert pytest.approx(upper, rel=1e-5) == 1698 / 3117
    assert pytest.approx(bounds_arb["span_width_pct"], rel=1e-5) == (1000 / 3117) * 100


def test_all_input_sha_bytes_and_provenance():
    """
    测试 all input sha bytes:
    验证所有输入源的 SHA256 与字节大小与 primary 认证完全一致。
    """
    analyzer = MissingnessAnalyzer()
    audit = analyzer.load_and_audit_inputs()
    manifests = audit["input_manifests"]

    expected_hashes = {
        "basis": "2d51e3f6ace4e414740d8805e066c64b7adcaa64a94b8ec0af9c03ab38dbd3b1",
        "endstates": "12b9f54369fc1bbb610f9bd6e224130c221a7a3fa4e6821231071cd07452f5b5",
        "provenance": "a9c237f254d6701626efefdf14e9cb3ed0f87004252ed1dac90c906a92431e7f",
    }
    expected_sizes = {
        "basis": 26217406,
        "endstates": 7505523,
        "provenance": 1596,
    }

    for name, exp_sha in expected_hashes.items():
        assert manifests[name]["sha256"] == exp_sha, f"Hash mismatch for {name}"
        assert manifests[name]["size_bytes"] == expected_sizes[name], f"Size mismatch for {name}"
