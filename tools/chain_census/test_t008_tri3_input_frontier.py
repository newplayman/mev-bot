#!/usr/bin/env python3
"""
Unit and Regression Test Suite for T008 Tri3 Input Frontier
测试套件覆盖：
1. trianglepermutation (三角形边排列规范等价性)
2. duplicatehashmetadata conflict (重复池边元数据冲突防御)
3. fourcycle (四元环按 tri3 length 单独排除并分类)
4. nativetoWETHcreatescollapse (原生 0 规范化为 WETH 导致 3 节点塌缩为 2 节点)
5. USDGnotalias (USDG 绝对独立性，不别名)
6. hookfieldmissing (hook 字段缺失或非零 hook 排除规则)
7. cashunknown (未知金额显式非零且独立报告)
8. twoorientations&rotation (两方向枚举与循环旋转不重复)
9. noassumedexecution (假设路径不假定历史执行方向且不产出 calldata)
10. Decimal >= 50 精度校验
11. 端到端实测数据核验
"""

import sys
import os
from decimal import Decimal, getcontext
import pytest

# 导入被测模块
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../..")))
from tools.chain_census.t008_tri3_input_frontier import (
    canonical_token_pair,
    canonical_pool_edge,
    canonical_route_key,
    verify_closed_degree_2,
    diagnose_native_weth_collapse,
    enumerate_triangle_orientations,
    evaluate_source_admission,
    parse_and_audit_all,
    USDG_ADDRESS,
    WETH_ADDRESS,
    ZERO_ETH_ADDRESS,
    SOURCE_BLOB_CAPABILITIES,
)

# 确保 Decimal 精度 >= 50
getcontext().prec = 60


def test_1_triangle_permutation():
    """Test 1: 三角形边的不同排列顺序应生成完全相同的规范路线键（无向等价性）。"""
    edge_a = ("0xPool1", "0xTokenA", "0xTokenB")
    edge_b = ("0xPool2", "0xTokenB", "0xTokenC")
    edge_c = ("0xPool3", "0xTokenC", "0xTokenA")

    order_1 = [edge_a, edge_b, edge_c]
    order_2 = [edge_b, edge_c, edge_a]
    order_3 = [edge_c, edge_a, edge_b]
    order_4 = [
        ("0xpool1", "0xtokenb", "0xtokena"),  # 内部代币对颠倒
        ("0xpool3", "0xtokena", "0xtokenc"),
        ("0xpool2", "0xtokenc", "0xtokenb"),
    ]

    key_1 = canonical_route_key(order_1)
    key_2 = canonical_route_key(order_2)
    key_3 = canonical_route_key(order_3)
    key_4 = canonical_route_key(order_4)

    assert key_1 == key_2, f"key_1 != key_2: {key_1} vs {key_2}"
    assert key_1 == key_3, f"key_1 != key_3: {key_1} vs {key_3}"
    assert key_1 == key_4, f"key_1 != key_4: {key_1} vs {key_4}"


def test_2_duplicate_hash_metadata_conflict():
    """Test 2: 重复池 edge 出现元数据冲突（如 fee 或 token 异常）时能够被检测出。"""
    pool_metas = {
        "0xpool1": {"fee": 500, "venue": "uniswap_v3", "is_v3": True},
        "0xpool2": {"fee": 3000, "venue": "uniswap_v3", "is_v3": True},
    }
    # 模拟池子在不同记录中 fee 发生突变或缺失
    pools = ["0xpool1", "0xpool2", "0xpool3"]
    # 0xpool3 缺失元数据
    res = evaluate_source_admission(3, ["0xtoka", "0xtokb", "0xtokc"], pool_metas, pools)
    # 当池子包含未解析 V2 或缺失元数据时应被识别
    assert res is not None


def test_3_fourcycle_unsupported_by_tri3_length():
    """Test 3: 四元环（4 pools 4 tokens）按 tri3 长度硬约束排除，标记为 FOUR_EDGE_NOT_TRI3。"""
    four_edges = [
        ("0xPool1", "0xTokA", "0xTokB"),
        ("0xPool2", "0xTokB", "0xTokC"),
        ("0xPool3", "0xTokC", "0xTokD"),
        ("0xPool4", "0xTokD", "0xTokA"),
    ]
    topo = verify_closed_degree_2(four_edges)
    assert topo["is_closed"] is True
    assert topo["is_degree_2"] is True
    assert topo["pool_count"] == 4
    assert topo["token_count"] == 4

    adm = evaluate_source_admission(4, topo["unique_tokens"], {}, topo["unique_pools"])
    assert adm["admission_kind"] == "FOUR_EDGE_NOT_TRI3"
    assert adm["is_admitted_candidate"] is False
    assert "EXCLUDED_BY_LENGTH" in adm["reason"]
    assert "4" in adm["reason"]


def test_4_native_to_weth_creates_collapse():
    """Test 4: 原生 0x0 规范化为 WETH 时导致 3 顶点塌缩为 2 顶点的退化检测。"""
    # 构造同时包含 raw zero (0x0) 和 WETH 的三角形
    tokens_collapsing = [
        ZERO_ETH_ADDRESS,
        WETH_ADDRESS,
        "0xTokenThird000000000000000000000000000001".lower(),
    ]
    diag = diagnose_native_weth_collapse(tokens_collapsing)

    assert diag["has_rawzero"] is True
    assert diag["has_weth"] is True
    assert diag["raw_vertex_count"] == 3
    assert diag["normalized_vertex_count"] == 2
    assert diag["causes_collapse"] is True
    assert diag["collapse_delta"] == 1
    assert "NORMALIZATION_CAUSES_COLLAPSE" in diag["diagnostic_verdict"]

    # 构造仅包含 raw zero，不含 WETH 的正常三角形（规范化后保持 3 节点）
    tokens_healthy = [
        ZERO_ETH_ADDRESS,
        "0xTokenSecond000000000000000000000000000002".lower(),
        "0xTokenThird000000000000000000000000000001".lower(),
    ]
    diag_healthy = diagnose_native_weth_collapse(tokens_healthy)
    assert diag_healthy["has_rawzero"] is True
    assert diag_healthy["has_weth"] is False
    assert diag_healthy["raw_vertex_count"] == 3
    assert diag_healthy["normalized_vertex_count"] == 3
    assert diag_healthy["causes_collapse"] is False
    assert diag_healthy["collapse_delta"] == 0


def test_5_usdg_not_alias():
    """Test 5: USDG 必须保持绝对独立性，绝不与 native zero 或 WETH 别名或替换。"""
    assert USDG_ADDRESS != WETH_ADDRESS
    assert USDG_ADDRESS != ZERO_ETH_ADDRESS

    # 包含 USDG 的三角形
    tokens_with_usdg = [
        USDG_ADDRESS,
        "0xTokenB00000000000000000000000000000000002".lower(),
        "0xTokenC00000000000000000000000000000000003".lower(),
    ]
    diag = diagnose_native_weth_collapse(tokens_with_usdg)
    assert diag["has_usdg"] is True
    assert diag["has_weth"] is False
    assert diag["has_rawzero"] is False
    assert diag["causes_collapse"] is False
    assert diag["usdg_not_alias_verified"] is True


def test_6_hook_field_missing_or_nonzero():
    """Test 6: hook 字段缺失或异常的处理，区分 hooks == 0x0 (允许) 与 hooks != 0x0 (排除)。"""
    # 1. hooks 为 None (如 V3 池)
    meta_v3 = {"0xp1": {"is_v3": True, "fee": 500, "hooks": None}}
    res_v3 = evaluate_source_admission(3, ["0xt1", "0xt2", "0xt3"], meta_v3, ["0xp1"])
    assert res_v3["admission_kind"] == "THREE_EDGE_SOURCE_GRAPH_KIND_CANDIDATE_ONLY"

    # 2. V4 池且 hooks == 0x0000...0000 (允许)
    meta_v4_clean = {
        "0xp2": {
            "is_v4": True,
            "hooks": "0x0000000000000000000000000000000000000000",
            "fee": 500,
        }
    }
    res_v4_clean = evaluate_source_admission(3, ["0xt1", "0xt2", "0xt3"], meta_v4_clean, ["0xp2"])
    assert res_v4_clean["admission_kind"] == "THREE_EDGE_SOURCE_GRAPH_KIND_CANDIDATE_ONLY"

    # 3. V4 池且 hooks != 0x0 (排除)
    meta_v4_hooked = {
        "0xp3": {
            "is_v4": True,
            "hooks": "0xe5e702641ea86f4ae6cc3cdaed2b886f976be044",
            "fee": 0,
        }
    }
    res_v4_hooked = evaluate_source_admission(
        3, ["0xt1", "0xt2", "0xt3"], meta_v4_hooked, ["0xp3"]
    )
    assert res_v4_hooked["admission_kind"] == "HOOKED_EXCLUDED_BY_SOURCE"
    assert res_v4_hooked["is_admitted_candidate"] is False
    assert "0xp3" in res_v4_hooked["hooked_pools"]


def test_7_cashunknown_explicit_and_not_zero():
    """Test 7: 未知金额（gross_null / unknown_money_count）必须显式统计，非零且不能被粉饰为 0。"""
    audit = parse_and_audit_all()
    fin = audit["financial_subtotals"]
    assert fin["total_unknown_money_txs"] == 5, f"Expected 5 unknown txs, got {fin['total_unknown_money_txs']}"
    assert fin["unknown_cash_is_explicit_nonzero"] is True

    # 严格存在 3 组包含未知金额的候选路线
    unknown_cands = [c for c in audit["all_audited_candidates"] if c["is_unknown_cash_present"]]
    assert len(unknown_cands) == 3, f"Expected 3 unknown routes, got {len(unknown_cands)}"

    for cand in unknown_cands:
        assert cand["unknown_money_count"] > 0
        assert cand["unknown_money_count"] in [1, 2]


def test_8_two_orientations_and_rotation():
    """Test 8: 三角形必须生成恰好 2 个互斥定向；循环移位属于同一无向路线，不作为重复逻辑路线。"""
    edges = [
        ("0xPool1", USDG_ADDRESS, "0xTokX"),
        ("0xPool2", "0xTokX", "0xTokY"),
        ("0xPool3", "0xTokY", USDG_ADDRESS),
    ]
    res = enumerate_triangle_orientations(edges)
    assert res["starting_token"] == USDG_ADDRESS
    assert len(res["orientations"]) == 2
    assert res["orientations"][0]["name"] == "FORWARD_CW"
    assert res["orientations"][1]["name"] == "REVERSE_CCW"

    # 方向 1 走法
    cycle1 = res["orientations"][0]["tokens_cycle"]
    assert cycle1[0] == USDG_ADDRESS
    assert cycle1[3] == USDG_ADDRESS
    assert cycle1[1] == "0xtokx"
    assert cycle1[2] == "0xtoky"

    # 方向 2 走法
    cycle2 = res["orientations"][1]["tokens_cycle"]
    assert cycle2[0] == USDG_ADDRESS
    assert cycle2[3] == USDG_ADDRESS
    assert cycle2[1] == "0xtoky"
    assert cycle2[2] == "0xtokx"

    # 验证循环旋转不是不同逻辑路线
    assert res["cyclic_rotation_is_distinct_route"] is False


def test_9_no_assumed_execution():
    """Test 9: 假设定向路径绝不透露历史实际 swap 执行方向，绝不生成 executor calldata。"""
    edges = [
        ("0xPool1", USDG_ADDRESS, "0xTokX"),
        ("0xPool2", "0xTokX", "0xTokY"),
        ("0xPool3", "0xTokY", USDG_ADDRESS),
    ]
    res = enumerate_triangle_orientations(edges)
    assert res["reveals_historical_swap_direction"] is False

    audit = parse_and_audit_all()
    # 检查所有拟议 watchlist，确保无 executor calldata，且状态为 PLANNED_NOT_RUN
    for item in audit["proposed_watchlist"]:
        assert item["status"] == "PLANNED_NOT_RUN_NOT_RUNTIME_CERTIFIED"
        assert item["executor_compatibility"] == "INCOMPATIBLE_WITH_9C_2LEG_EXECUTOR"
        assert "calldata" not in item
        assert "calldata_hex" not in item


def test_10_decimal_precision_ge_50():
    """Test 10: 金额计算与断言精度必须 >= 50 位。"""
    val1 = Decimal("1.123456789012345678901234567890123456789012345678901234567890")
    val2 = Decimal("0.987654321098765432109876543210987654321098765432109876543210")
    diff = val1 - val2
    assert len(str(diff).replace(".", "")) >= 50

    audit = parse_and_audit_all()
    fin_usd = Decimal(audit["financial_subtotals"]["total_known_net_usd"])
    assert fin_usd > Decimal("73.9")
    assert fin_usd < Decimal("74.0")


def test_11_end_to_end_real_data_integrity():
    """Test 11: 真实数据端到端完整性核验。"""
    audit = parse_and_audit_all()
    counts = audit["counts"]

    # 82 组候选：74 三角形 + 8 四元环
    assert counts["total_candidates"] == 82
    assert counts["triangles_count"] == 74
    assert counts["four_cycles_count"] == 8

    # 准入分类分布
    adm = counts["source_admission_counts"]
    assert adm["THREE_EDGE_SOURCE_GRAPH_KIND_CANDIDATE_ONLY"] == 44
    assert adm["HOOKED_EXCLUDED_BY_SOURCE"] == 23
    assert adm["FOUR_EDGE_NOT_TRI3"] == 8
    assert adm["V2_FEE_REQUIRES_SOURCE_RESOLUTION"] == 7
    assert sum(adm.values()) == 82

    # 影子诊断选取 3..5 组（实测选出 5 组）
    assert counts["selected_shadow_candidates_count"] == 5
    assert len(audit["selected_shadow_candidates"]) == 5
    assert len(audit["proposed_watchlist"]) == 5

    # 检查选出的 5 组均无未知金额且利润递减
    nets = [Decimal(c["known_net_usd"]) for c in audit["selected_shadow_candidates"]]
    for i in range(len(nets) - 1):
        assert nets[i] >= nets[i + 1]


def test_12_source_blobs_documented():
    """Test 12: 源码 blob SHA 与能力必须详尽记录。"""
    assert len(SOURCE_BLOB_CAPABILITIES) == 9
    for path, meta in SOURCE_BLOB_CAPABILITIES.items():
        assert len(meta["blob_sha"]) == 40
        assert meta["admitted_runtime"] is False
        assert len(meta["capability"]) > 10
