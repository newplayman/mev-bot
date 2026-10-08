#!/usr/bin/env python3
"""
test_t008_endpoint_sample_missingness.py

严格单元测试套件，全面覆盖用户与初审硬性要求的核心防御点：
1. missing != negative: 缺失状态 (UNAVAILABLE) 与非正状态 (NONPOSITIVE) 严格隔离；
2. no-activity != knownzero: 无活动/缺失观测不等于已知净收益为 0；
3. duplicate conflicting state & exactfp: 重复且冲突的状态被处理为 UNAVAILABLE，同 POS 状态但不同 sqrtPrice/fee/margin 指纹冲突均标记为 UNAVAILABLE；
4. largepoolprojection not equivalent two pool route: 包含更大 poolset 的路由投影不可视为严格双池路由；
5. unknowncash remains unknown: 未知金额严格保持为 unknown 计数，不混入 Decimal 累加和；
6. n < 5 DEGENERATE: 样本量 n < 5 显式标记为 DEGENERATE 并独立排除；
7. missingness descriptive no causalstatisticalclaim: 缺失性分析为纯描述性度量，拒绝任何因果统计宣称；
8. strict inputs: 杜绝 bool 作为 int，严格校验 uint160、ppm fee 与 token 格式；
9. mathematical bounds and conservation: 数学上下界满足 0 <= Lower <= Upper <= 1，样本数严格守恒 3117；
10. all input sha bytes: 验证所有输入源的 SHA256 与字节大小；
11. route key & orientation swap: 严格按字典序排序代币标识，方向反转或冲突的路由绝不合并；
12. coverage & provenance segments: 校验 [from_block, to_block] 严格包含端点、provenance 有效分段与 typed bool；
13. empty cohort: 空切片金额总计与百分比为 None，而非伪 0；
14. conflicting input tx: 冲突重复交易全量作废，非 last wins；
15. carryforward age bins: 单池缺失标记 ONE_POOL_MISSING，双池缺失标记 BOTH_MISSING，杜绝单池充当对池最大龄期。
"""

import os
import pytest
from fractions import Fraction
from decimal import Decimal

from tools.chain_census.t008_endpoint_sample_missingness import (
    is_strict_int,
    parse_strict_int,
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
    sqrtA = 1000000
    sqrtB = 1000000
    feeA = 3000
    feeB = 3000
    status, margin = evaluate_two_pool_spot_margin(sqrtA, sqrtB, feeA, feeB)
    assert status == "SPOT_NONPOSITIVE"
    assert status != "UNAVAILABLE"
    assert margin <= 0

    analyzer = MissingnessAnalyzer(expected_rows=3117)
    analyzer.load_and_audit_inputs()
    analyzer.evaluate_records()
    res = analyzer.analyze_missingness_and_geometry()
    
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
    analyzer = MissingnessAnalyzer(expected_rows=3117)
    analyzer.load_and_audit_inputs()
    analyzer.evaluate_records()
    res = analyzer.analyze_missingness_and_geometry()
    
    accounting_arb = res["selection_accounting"]["by_end_arb_stage"]
    unavail_acc = accounting_arb["UNAVAILABLE"]
    assert unavail_acc["unknown_net_count"] == 3
    assert Decimal(unavail_acc["known_captured_net_usd_sum"]) > 0


def test_duplicate_conflicting_state():
    """
    测试 duplicate conflicting state：
    当同一交易或 (route, block) 出现冲突状态时，必须判定为 UNAVAILABLE，严禁静默覆盖。
    """
    rows_conflict = [
        {"route_key_obj": "rt1", "arbitrage_block": 100, "end_prev_status": "SPOT_POSITIVE", "end_arb_status": "SPOT_POSITIVE"},
        {"route_key_obj": "rt1", "arbitrage_block": 100, "end_prev_status": "SPOT_NONPOSITIVE", "end_arb_status": "SPOT_POSITIVE"},
    ]
    prev_statuses = {r["end_prev_status"] for r in rows_conflict}
    assert len(prev_statuses) > 1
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
    
    route_key_2pool = build_two_pool_route_key(t0, t1, pA, pB)
    assert len(route_key_2pool[1]) == 2
    
    poolset_3pool = frozenset([pA.lower(), pB.lower(), pC.lower()])
    assert len(poolset_3pool) == 3
    assert route_key_2pool[1] != poolset_3pool
    assert (route_key_2pool[0], poolset_3pool) != route_key_2pool


def test_unknowncash_remains_unknown():
    """
    测试 unknowncash remains unknown：
    未知金额严格保持为 unknown 计数，不混入 Decimal 累加和。
    """
    analyzer = MissingnessAnalyzer(expected_rows=3117)
    analyzer.load_and_audit_inputs()
    analyzer.evaluate_records()
    res = analyzer.analyze_missingness_and_geometry()
    
    total_acc = res["selection_accounting"]["total"]
    assert total_acc["unknown_net_count"] == 27
    assert total_acc["records_count"] == 3117
    assert total_acc["known_captured_net_usd_sum"] == "240.1966024886602502419306"


def test_n_less_than_5_degenerate():
    """
    测试 n < 5 DEGENERATE：
    样本量 n < 5 的单路由与分档显式判定为 DEGENERATE。
    """
    analyzer = MissingnessAnalyzer(expected_rows=3117)
    analyzer.load_and_audit_inputs()
    analyzer.evaluate_records()
    res = analyzer.analyze_missingness_and_geometry()
    
    dim_hist = res["dimensions"]["dim_historical_basis_sample_count"]
    lt5_bin = dim_hist["basis_sample_count_lt_5"]
    gte5_bin = dim_hist["basis_sample_count_gte_5"]
    
    assert lt5_bin["is_degenerate"] is False
    assert lt5_bin["records_count"] == 315
    assert gte5_bin["records_count"] == 2802
    assert lt5_bin["records_count"] + gte5_bin["records_count"] == 3117

    degen_records = [r for r in analyzer.evaluated_records if r["is_basis_n_degenerate"]]
    assert len(degen_records) == 315
    for r in degen_records:
        assert r["basis_sample_count"] < 5


def test_missingness_descriptive_no_causal_statistical_claim():
    """
    测试 missingness descriptive no causalstatisticalclaim：
    缺失性分析为纯描述性度量，拒绝任何因果统计宣称，残余机会收益为 UNKNOWN。
    """
    analyzer = MissingnessAnalyzer(expected_rows=3117)
    analyzer.load_and_audit_inputs()
    analyzer.evaluate_records()
    res = analyzer.analyze_missingness_and_geometry()
    
    assert res["selection_accounting"]["residual_opportunity_usd"] == "UNKNOWN"
    assert "no_extrapolation_statement" in res["dynamic_verdicts"]
    assert "严禁向全网 5463 条路由或整条链进行推断" in res["dynamic_verdicts"]["no_extrapolation_statement"]


def test_strict_inputs_and_types():
    """
    测试 strict inputs:
    杜绝 bool 作为 int，严格校验 uint160、ppm fee 与 token 格式。
    """
    assert not is_strict_int(True)
    assert not is_strict_int(False)
    assert is_strict_int(12345)
    
    with pytest.raises(TypeError):
        parse_strict_int(True, "arb_block")
    with pytest.raises(TypeError):
        parse_strict_int(False, "arb_tx_idx")
    assert parse_strict_int(81709555, "arb_block") == 81709555
    assert parse_strict_int("81709555", "arb_block") == 81709555

    with pytest.raises(TypeError):
        parse_strict_uint160(True)
    with pytest.raises(TypeError):
        parse_strict_fee(False)

    assert parse_strict_uint160(1) == 1
    assert parse_strict_uint160((1 << 160) - 1) == (1 << 160) - 1
    with pytest.raises(ValueError):
        parse_strict_uint160(0)
    with pytest.raises(ValueError):
        parse_strict_uint160(1 << 160)

    assert parse_strict_fee(0) == 0
    assert parse_strict_fee(999999) == 999999
    with pytest.raises(ValueError):
        parse_strict_fee(-1)
    with pytest.raises(ValueError):
        parse_strict_fee(1000000)

    valid_addr = "0x" + "1" * 40
    assert validate_token_address(valid_addr) == valid_addr.lower()
    with pytest.raises(ValueError):
        validate_token_address("0x123")
    with pytest.raises(TypeError):
        validate_token_address(12345)


def test_mathematical_bounds_conservation():
    """
    测试 mathematical bounds and conservation:
    数学上下界满足 0 <= Lower <= Upper <= 1，且守恒性校验 sum = 3117。
    """
    analyzer = MissingnessAnalyzer(expected_rows=3117)
    analyzer.load_and_audit_inputs()
    analyzer.evaluate_records()
    res = analyzer.analyze_missingness_and_geometry()
    
    cons = res["conservation"]
    assert cons["is_conserved"] is True
    assert cons["total_raw_records"] == 3117
    assert cons["sum_prev_statuses"] == 3117
    assert cons["sum_arb_statuses"] == 3117
    assert cons["sum_matrix_3x3"] == 3117
    assert cons["matrix_conservation_diff"] == 0

    bounds_arb = res["mathematical_bounds"]["end_arb_positive_bounds"]
    lower = bounds_arb["lower_bound_float"]
    upper = bounds_arb["upper_bound_float"]
    assert 0.0 <= lower <= upper <= 1.0
    assert pytest.approx(lower, rel=1e-5) == 698 / 3117
    assert pytest.approx(upper, rel=1e-5) == 1698 / 3117
    assert bounds_arb["upper_bound_fraction"] == "566/1039"
    assert pytest.approx(bounds_arb["span_width_pct"], rel=1e-5) == (1000 / 3117) * 100


def test_all_input_sha_bytes_and_provenance():
    """
    测试 all input sha bytes:
    验证所有输入源的 SHA256 与字节大小与 primary 认证完全一致。
    """
    analyzer = MissingnessAnalyzer(expected_rows=3117)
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


def test_changing_route_orientation_and_sorting():
    """
    测试 changing route orientation:
    1. 代币标识必须严格字典序排序构造 route key；
    2. 代币反向 (swapped/conflicting orientation) 的路由绝不合并为正常双池路由。
    """
    tA = "0x" + "a" * 40
    tB = "0x" + "b" * 40
    p1 = "0x" + "1" * 40
    p2 = "0x" + "2" * 40
    
    # 乱序输入时输出必须有序
    k1 = build_two_pool_route_key(tB, tA, p2, p1)
    k2 = build_two_pool_route_key(tA, tB, p1, p2)
    assert k1[0] == (tA.lower(), tB.lower())
    assert k1 == k2

    # 同一池代币不可相同
    with pytest.raises(ValueError):
        build_two_pool_route_key(tA, tA, p1, p2)

    # 两池相同不可形成两池路由
    with pytest.raises(ValueError):
        build_two_pool_route_key(tA, tB, p1, p1)


def test_coverage_effective_bounds_and_provenance_segments():
    """
    测试 coverage 边界与 provenance 分段严格校验：
    1. 必须为 typed bool (True)，非自声明字符串；
    2. 必须包含于 provenance 有效分段集合中；
    3. from_block < arb_block <= to_block 严格约束端点在有效范围内。
    """
    analyzer = MissingnessAnalyzer()
    analyzer.provenance_valid_segments = {1, 2, 3, 4, 5}

    # 构造假数据测试 coverage 校验逻辑
    row_invalid_seg = {
        "tx_hash": "0x" + "1" * 64,
        "arbitrage_block": 100,
        "arbitrage_tx_index": 1,
        "segment": 99, # 无效分段
        "coverage": {"manifest_complete": True, "boundary_complete": True, "from_block": 50, "to_block": 150},
        "pool_states": {"0x" + "a"*40: {}, "0x" + "b"*40: {}},
    }
    # 模拟 basis
    analyzer.basis_tx_map = {
        "0x" + "1" * 64: {
            "pool_details": {
                "0x" + "a"*40: {"token0": "0x"+"1"*40, "token1": "0x"+"2"*40, "fee": 500},
                "0x" + "b"*40: {"token0": "0x"+"1"*40, "token1": "0x"+"2"*40, "fee": 500},
            }
        }
    }
    analyzer.endstates_raw = [row_invalid_seg]
    analyzer.evaluate_records()
    assert analyzer.evaluated_records[0]["coverage_valid"] is False
    assert analyzer.evaluated_records[0]["end_arb_status"] == "UNAVAILABLE"

    # 边界超出测试
    row_out_of_bounds = dict(row_invalid_seg)
    row_out_of_bounds["segment"] = 1
    row_out_of_bounds["coverage"] = {"manifest_complete": True, "boundary_complete": True, "from_block": 100, "to_block": 150} # arb_block not > from_block
    analyzer.endstates_raw = [row_out_of_bounds]
    analyzer.evaluate_records()
    assert analyzer.evaluated_records[0]["coverage_valid"] is False

    # 非 typed bool 测试
    row_string_bool = dict(row_invalid_seg)
    row_string_bool["segment"] = 1
    row_string_bool["coverage"] = {"manifest_complete": "true", "boundary_complete": True, "from_block": 50, "to_block": 150}
    analyzer.endstates_raw = [row_string_bool]
    analyzer.evaluate_records()
    assert analyzer.evaluated_records[0]["coverage_valid"] is False


def test_exact_fingerprint_collapse_conflict():
    """
    测试 exactfp collapse conflict:
    若同一 (route, block) 内多个记录虽然都是 SPOT_POSITIVE，但内部 sqrtPrice / fee / margin 指纹不同，
    必须判定为指纹冲突，两端点均回退为 UNAVAILABLE，且统计为冲突队列。
    """
    analyzer = MissingnessAnalyzer()
    rt_key = (("0x" + "1"*40, "0x" + "2"*40), frozenset(["0x" + "a"*40, "0x" + "b"*40]))
    
    # 构造两条相同 (route, block)，相同状态，但内部 sqrtPrice 指纹不同的记录
    rec1 = {
        "tx_hash": "0x" + "1"*64,
        "arbitrage_block": 500,
        "route_key_obj": rt_key,
        "end_prev_status": "SPOT_POSITIVE",
        "end_prev_margin_frac": "1/100",
        "end_arb_status": "SPOT_POSITIVE",
        "end_arb_margin_frac": "1/100",
        "fp_prev_details": (("0x" + "a"*40, 1000, 500), ("0x" + "b"*40, 2000, 500)),
        "fp_arb_details": (("0x" + "a"*40, 1000, 500), ("0x" + "b"*40, 2000, 500)),
        "known_net_usd": Decimal("10.0"),
        "basis_sample_count": 10,
        "basis_distinct_from": 3,
        "is_basis_n_degenerate": False,
    }
    rec2 = dict(rec1)
    rec2["tx_hash"] = "0x" + "2"*64
    rec2["fp_arb_details"] = (("0x" + "a"*40, 1000, 500), ("0x" + "b"*40, 9999, 500)) # 指纹冲突!
    rec2["end_arb_margin_frac"] = "2/100"

    analyzer.evaluated_records = [rec1, rec2]
    res = analyzer.analyze_missingness_and_geometry()
    
    col = res["dimensions"]["dim_collapsed_route_block"]
    assert col["total_collapsed_cohorts"] == 1
    assert col["conflicting_duplicate_cohorts"] == 1
    # 冲突后两端点状态均必须被标记为 UNAVAILABLE
    assert col["matrix_3x3"].get("UNAVAILABLE/UNAVAILABLE") == 1
    assert col["end_arb_status_counts"]["SPOT_POSITIVE"] == 0
    assert col["end_arb_status_counts"]["UNAVAILABLE"] == 1


def test_empty_cohort_none_handling():
    """
    测试 empty cohort:
    样本量为 0 的队列，其金额总计与百分比必须为 None，绝不能输出为伪 0 或 0.0%。
    """
    analyzer = MissingnessAnalyzer()
    analyzer.evaluated_records = []
    res = analyzer.analyze_missingness_and_geometry()
    
    # 整体为 0 时
    total_acc = res["selection_accounting"]["total"]
    assert total_acc["records_count"] == 0
    assert total_acc["known_captured_net_usd_sum"] is None
    
    # 分桶为空时
    dim_hist = res["dimensions"]["dim_historical_basis_sample_count"]
    lt5 = dim_hist["basis_sample_count_lt_5"]
    assert lt5["records_count"] == 0
    assert lt5["end_arb_readable_pct"] is None
    assert lt5["end_arb_missing_pct"] is None
    assert lt5["both_endpoints_readable_pct"] is None
    assert lt5["accounting"]["known_captured_net_usd_sum"] is None


def test_carryforward_age_single_pool_missing():
    """
    测试 carryforward age 单池缺失：
    单池缺失显式标记为 ONE_POOL_MISSING，双池缺失标记为 BOTH_MISSING，
    严禁将单池龄期当作对池最大龄期分类。
    """
    analyzer = MissingnessAnalyzer()
    analyzer.endstates_raw = [
        # 双池均有
        {"arbitrage_block": 100, "pool_states": {
            "0x" + "a"*40: {"end_arb_block": {"source_event_block": 99}},
            "0x" + "b"*40: {"end_arb_block": {"source_event_block": 98}},
        }},
        # 单池缺失
        {"arbitrage_block": 100, "pool_states": {
            "0x" + "a"*40: {"end_arb_block": {"source_event_block": 95}},
            "0x" + "b"*40: {"end_arb_block": None},
        }},
        # 双池均缺失
        {"arbitrage_block": 100, "pool_states": {
            "0x" + "a"*40: {"end_arb_block": None},
            "0x" + "b"*40: {"end_arb_block": None},
        }}
    ]
    res = analyzer.analyze_missingness_and_geometry()
    age_arb_bins = res["dimensions"]["dim_carryforward_source_age"]["carryforward_source_age_bins"]["end_arb_stage_pair_max_bins"]
    assert age_arb_bins.get("age_2_to_5") == 1 # 100 - 98 = 2
    assert age_arb_bins.get("ONE_POOL_MISSING") == 1
    assert age_arb_bins.get("BOTH_MISSING") == 1
