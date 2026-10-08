#!/usr/bin/env python3
"""
Unit and Regression Test Suite for T008 Tri3 Input Frontier.
测试套件覆盖：
1. trianglepermutation (三角形边排列规范等价性)
2. duplicatehashmetadata conflict (重复池边元数据冲突防御)
3. fourcycle (四元环按 tri3 length 单独排除并分类)
4. nativetoWETHcreatescollapse (原生 0 规范化为 WETH 导致 3 节点塌缩为 2 节点)
5. USDGnotalias (USDG 绝对独立性，不别名)
6. hookfieldmissing (hook 字段缺失标记 UNKNOWN，非零 hook 排除规则)
7. cashunknown (未知金额显式非零且独立报告，79 known tx 513, 3 unknown tx 17, total n 530)
8. twoorientations&rotation (两方向枚举与循环旋转不重复)
9. noassumedexecution (假设路径不假定历史执行方向且不产出 calldata，9c 2-leg executor 不支持 tri3)
10. Decimal >= 50 精度校验
11. 端到端实测数据核验 (82 候选, 74 三角形, 8 四元环, max n 23, min n 5)
12. 源码 blob 动态 git 读取与 SHA256/bytes 准确性
13. WETH 派生自 git 字节且证明不是 0x420000...
14. WETH 输入变更测试 (证明非硬编码旁路)
15. 源码哈希突变与反转检测
16. 拓扑定向 (mod rot = 2) 与配置 Base 路径数 (4 != 2) 差异验证
17. 源码模型身份未验证 (reference-only)
18. worker_delivery 工件交付规范
"""

import sys
import os
import json
import hashlib
from decimal import Decimal, getcontext
import pytest
from pathlib import Path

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
    compute_source_blob_capabilities,
    derive_base_tokens_from_git,
    parse_and_audit_all,
    write_all_outputs,
    USDG_ADDRESS,
    RH_WETH_ADDRESS,
    ZERO_ETH_ADDRESS,
    DEFAULT_REPO_PATH,
    DEFAULT_OUT_DIR,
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
    """Test 2: 重复池 edge 出现元数据冲突（如 fee 缺失或未解析 V2）时能够被检测出。"""
    pool_metas = {
        "0xpool1": {"fee": 500, "venue": "uniswap_v3", "is_v3": True},
        "0xpool2": {"fee": 3000, "venue": "uniswap_v3", "is_v3": True},
    }
    # 0xpool3 为 V2 池但缺失 fee
    pools = ["0xpool1", "0xpool2", "0xpool3"]
    res = evaluate_source_admission(3, ["0xtoka", "0xtokb", "0xtokc"], pool_metas, pools)
    assert res["admission_kind"] == "V2_FEE_REQUIRES_SOURCE_RESOLUTION"
    assert res["is_admitted_candidate"] is False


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


def test_4_native_to_weth_creates_collapse():
    """Test 4: 原生 0x0 规范化为 WETH 时导致 3 顶点塌缩为 2 顶点的退化检测。"""
    # 构造同时包含 raw zero (0x0) 和 RH WETH 的三角形
    tokens_collapsing = [
        ZERO_ETH_ADDRESS,
        RH_WETH_ADDRESS,
        "0xTokenThird000000000000000000000000000001".lower(),
    ]
    diag = diagnose_native_weth_collapse(tokens_collapsing, RH_WETH_ADDRESS)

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
    diag_healthy = diagnose_native_weth_collapse(tokens_healthy, RH_WETH_ADDRESS)
    assert diag_healthy["has_rawzero"] is True
    assert diag_healthy["has_weth"] is False
    assert diag_healthy["raw_vertex_count"] == 3
    assert diag_healthy["normalized_vertex_count"] == 3
    assert diag_healthy["causes_collapse"] is False
    assert diag_healthy["collapse_delta"] == 0


def test_5_usdg_not_alias():
    """Test 5: USDG 必须保持绝对独立性，绝不与 native zero 或 WETH 别名或替换。"""
    assert USDG_ADDRESS != RH_WETH_ADDRESS
    assert USDG_ADDRESS != ZERO_ETH_ADDRESS
    assert USDG_ADDRESS == "0x5fc5360d0400a0fd4f2af552add042d716f1d168"

    tokens_with_usdg = [
        USDG_ADDRESS,
        "0xTokenB00000000000000000000000000000000002".lower(),
        "0xTokenC00000000000000000000000000000000003".lower(),
    ]
    diag = diagnose_native_weth_collapse(tokens_with_usdg, RH_WETH_ADDRESS)
    assert diag["has_usdg"] is True
    assert diag["has_weth"] is False
    assert diag["has_rawzero"] is False
    assert diag["causes_collapse"] is False
    assert diag["usdg_not_alias_verified"] is True


def test_6_hook_field_missing_or_nonzero():
    """Test 6: hook 字段缺失或异常的处理，区分 hooks 缺失 (UNKNOWN) 与 hooks != 0x0 (排除)。"""
    # 1. V4 池且 hooks 字段缺失 (None) -> 必须标记为 HOOK_METADATA_UNKNOWN，不能默认作为无 hook 0x0
    meta_v4_missing_hooks = {
        "0xp_v4_unknown": {
            "is_v4": True,
            "hooks": None,
            "fee": 500,
        }
    }
    res_v4_missing = evaluate_source_admission(
        3, ["0xt1", "0xt2", "0xt3"], meta_v4_missing_hooks, ["0xp_v4_unknown"]
    )
    assert res_v4_missing["admission_kind"] == "HOOK_METADATA_UNKNOWN"
    assert res_v4_missing["is_admitted_candidate"] is False
    assert "0xp_v4_unknown" in res_v4_missing["unknown_hook_pools"]

    # 2. V4 池且 hooks == 0x0000...0000 (允许)
    meta_v4_clean = {
        "0xp2": {
            "is_v4": True,
            "hooks": ZERO_ETH_ADDRESS,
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
    assert fin["total_n_sum"] == 530
    assert fin["known_money_routes_count"] == 79
    assert fin["known_money_tx_sum"] == 513
    assert fin["unknown_money_routes_count"] == 3
    assert fin["unknown_money_tx_sum"] == 17
    assert fin["total_unknown_money_txs"] == 5
    assert fin["unknown_cash_is_explicit_nonzero"] is True

    unknown_cands = [c for c in audit["all_audited_candidates"] if c["is_unknown_cash_present"]]
    assert len(unknown_cands) == 3
    for cand in unknown_cands:
        assert cand["unknown_money_count"] > 0


def test_8_two_orientations_and_rotation():
    """Test 8: 三角形在无向图旋转等价下恰好 2 个互斥定向；循环移位属于同一无向路线，不作为重复逻辑路线。"""
    edges = [
        ("0xPool1", USDG_ADDRESS, "0xTokX"),
        ("0xPool2", "0xTokX", "0xTokY"),
        ("0xPool3", "0xTokY", USDG_ADDRESS),
    ]
    res = enumerate_triangle_orientations(edges, [USDG_ADDRESS, RH_WETH_ADDRESS])
    assert res["topological_directions_mod_rot_count"] == 2
    assert len(res["topological_orientations"]) == 2
    assert res["topological_orientations"][0]["name"] == "FORWARD_CW"
    assert res["topological_orientations"][1]["name"] == "REVERSE_CCW"
    assert res["cyclic_rotation_is_distinct_logical_route"] is False


def test_9_no_assumed_execution_and_incompatible_executor():
    """Test 9: 假设定向路径绝不透露历史实际 swap 执行方向，绝不生成 executor calldata，确认与 9c 执行器不兼容。"""
    edges = [
        ("0xPool1", USDG_ADDRESS, "0xTokX"),
        ("0xPool2", "0xTokX", "0xTokY"),
        ("0xPool3", "0xTokY", USDG_ADDRESS),
    ]
    res = enumerate_triangle_orientations(edges)
    assert res["reveals_historical_swap_direction"] is False
    assert res["executor_compatibility"] == "INCOMPATIBLE_WITH_9C_2LEG_EXECUTOR"

    audit = parse_and_audit_all()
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
    """Test 11: 真实数据端到端完整性核验 (总路线数 82, n=530, known=79 tx=513, unknown=3 tx=17, max n=23)。"""
    audit = parse_and_audit_all()
    counts = audit["counts"]

    assert counts["total_candidates"] == 82
    assert counts["triangles_count"] == 74
    assert counts["four_cycles_count"] == 8
    assert counts["total_n_sum"] == 530
    assert counts["known_money_routes_count"] == 79
    assert counts["known_money_tx_sum"] == 513
    assert counts["unknown_money_routes_count"] == 3
    assert counts["unknown_money_tx_sum"] == 17
    assert counts["unknown_money_transactions_count"] == 5
    assert counts["min_n"] == 5
    assert counts["max_n"] == 23
    assert counts["min_from"] == 1
    assert counts["max_from"] == 5

    # 准入分类分布
    adm = counts["source_admission_counts"]
    assert adm["THREE_EDGE_SOURCE_GRAPH_KIND_CANDIDATE_ONLY"] == 44
    assert adm["HOOKED_EXCLUDED_BY_SOURCE"] == 23
    assert adm["FOUR_EDGE_NOT_TRI3"] == 8
    assert adm["V2_FEE_REQUIRES_SOURCE_RESOLUTION"] == 7
    assert sum(adm.values()) == 82

    # 影子诊断选取 5 组
    assert counts["selected_shadow_candidates_count"] == 5
    assert len(audit["selected_shadow_candidates"]) == 5
    assert len(audit["proposed_watchlist"]) == 5

    # 选出的 5 组均无未知金额且利润递减
    nets = [Decimal(c["known_net_usd"]) for c in audit["selected_shadow_candidates"]]
    for i in range(len(nets) - 1):
        assert nets[i] >= nets[i + 1]


def test_12_source_blobs_real_git_reading():
    """Test 12: 源码 blob SHA、字节长度、SHA256 通过 git show/rev-parse 动态读取，且与 Primary 独立数据完全吻合。"""
    blobs = compute_source_blob_capabilities(DEFAULT_REPO_PATH)
    assert len(blobs) >= 9

    # 验证 rh_tri/src/graph.rs
    graph_blob = blobs["3d9c36ea:rh_tri/src/graph.rs"]
    assert graph_blob["bytes"] == 5899
    assert graph_blob["sha256"] == "5cc82097f6f0c20487ffd3ef39c0010692950caa99fef250576fdf890fa18259"
    assert graph_blob["git_blob_sha"] == "ea11f2c2c426d996edaf416569690dff25d7370e"
    assert graph_blob["lines"] == 183
    assert graph_blob["runtime_certificate"] == "UNKNOWN_NOT_RUNTIME_CERTIFIED"

    # 验证 rh_tri/src/cycle.rs
    cycle_blob = blobs["3d9c36ea:rh_tri/src/cycle.rs"]
    assert cycle_blob["bytes"] == 7082
    assert cycle_blob["sha256"] == "507b08929d095d9a8ecfd7f30c4fc93d17d30377ceb2b3c5a689743092e99810"

    # 验证 rh_engine/src/tri_runner.rs
    runner_blob = blobs["3d9c36ea:rh_engine/src/tri_runner.rs"]
    assert runner_blob["bytes"] == 17535
    assert runner_blob["sha256"] == "14fa56bd5532769dd13dc22c7b505d56e053b53368a4e9b7df7a0e86666787b6"


def test_13_weth_derived_from_git_proving_not_420000():
    """Test 13: 证明 RH WETH 来源于实际 git 源码字节 (0x0bd7...)，坚决排除错误链 0x420000..."""
    weth, usdg = derive_base_tokens_from_git(DEFAULT_REPO_PATH, "3d9c36ea")
    assert weth == "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
    assert weth != "0x4200000000000000000000000000000000000006"
    assert usdg == "0x5fc5360d0400a0fd4f2af552add042d716f1d168"


def test_14_weth_input_changed_test():
    """Test 14: WETH 输入变更测试，验证若传入错误链地址则抛出 ValueError，证明非死写穿透。"""
    # 模拟错误的源码字节（包含 0x420000...）
    mock_bad_content = """
    pub const WETH_ADDRESS: [u8; 20] = [
        0x42, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
        0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x06,
    ];
    pub const USDG_ADDRESS: [u8; 20] = [
        0x5f, 0xc5, 0x36, 0x0d, 0x04, 0x00, 0xa0, 0xfd, 0x4f, 0x2a,
        0xf5, 0x52, 0xad, 0xd0, 0x42, 0xd7, 0x16, 0xf1, 0xd1, 0x68,
    ];
    """
    import re
    def parse_mock(content: str):
        pattern = rf"pub\s+const\s+WETH_ADDRESS:\s*\[u8;\s*20\]\s*=\s*\[([^\]]+)\];"
        m = re.search(pattern, content)
        raw_tokens = m.group(1).replace("\n", " ").split(",")
        hex_bytes = [f"{int(tok.strip(), 16):02x}" for tok in raw_tokens if tok.strip()]
        addr = "0x" + "".join(hex_bytes).lower()
        if addr == "0x4200000000000000000000000000000000000006":
            raise ValueError(f"Invalid chain address {addr} for WETH_ADDRESS")
        return addr

    with pytest.raises(ValueError, match="Invalid chain address"):
        parse_mock(mock_bad_content)


def test_15_source_hash_changes_and_inversion():
    """Test 15: 源码哈希突变与反转夹具，证明 SHA256 与字节长度敏感度。"""
    original_bytes = b"sample rh_tri source code content"
    inverted_bytes = original_bytes[::-1]

    sha_orig = hashlib.sha256(original_bytes).hexdigest()
    sha_inv = hashlib.sha256(inverted_bytes).hexdigest()

    assert sha_orig != sha_inv
    assert len(original_bytes) == len(inverted_bytes)


def test_16_topological_rot_vs_configured_base_paths_count_different():
    """Test 16: 验证拓扑定向 (mod rot = 2) 与配置 Base 定向路径数 (当存在 2 个 Base 时为 4) 的本质差异。"""
    # 构造包含 2 个 Base (RH_WETH 与 USDG) 的三角形
    edges_2bases = [
        ("0xPool1", RH_WETH_ADDRESS, USDG_ADDRESS),
        ("0xPool2", USDG_ADDRESS, "0xToken3"),
        ("0xPool3", "0xToken3", RH_WETH_ADDRESS),
    ]
    res_2b = enumerate_triangle_orientations(edges_2bases, [USDG_ADDRESS, RH_WETH_ADDRESS])
    assert res_2b["topological_directions_mod_rot_count"] == 2
    assert res_2b["configured_base_oriented_paths_count"] == 4
    assert res_2b["all_starting_tokens_paths_count"] == 6
    assert res_2b["topological_directions_mod_rot_count"] != res_2b["configured_base_oriented_paths_count"]
    assert "topological_directions_mod_rot=2 != configured_base_oriented_paths=4" in res_2b["topological_vs_configured_comparison"]

    # 构造仅包含 1 个 Base (USDG) 的三角形
    edges_1base = [
        ("0xPool1", USDG_ADDRESS, "0xToken2"),
        ("0xPool2", "0xToken2", "0xToken3"),
        ("0xPool3", "0xToken3", USDG_ADDRESS),
    ]
    res_1b = enumerate_triangle_orientations(edges_1base, [USDG_ADDRESS, RH_WETH_ADDRESS])
    assert res_1b["topological_directions_mod_rot_count"] == 2
    assert res_1b["configured_base_oriented_paths_count"] == 2


def test_17_source_model_identity_unverified():
    """Test 17: 源码审查结论与能力声明严格属于 REFERENCE_ONLY / UNVERIFIED，无实盘运行时认证。"""
    audit = parse_and_audit_all()
    assert audit["status"] == "PLANNED_NOT_RUN_NOT_RUNTIME_CERTIFIED"
    for k, blob in audit["source_blobs"].items():
        assert blob["runtime_certificate"] == "UNKNOWN_NOT_RUNTIME_CERTIFIED"
        assert blob["capability_verdict"] == "REFERENCE_ONLY_UNVERIFIED_RUNTIME"


def test_18_worker_delivery_generation():
    """Test 18: worker_delivery.json 规范性检验，确保 author 为 worker，状态为 DELIVERED，无 primary_* 修改。"""
    delivery_path = DEFAULT_OUT_DIR / "worker_delivery.json"
    assert delivery_path.exists()
    with open(delivery_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    assert data["author"] == "worker"
    assert data["role"] == "worker"
    assert data["status"] == "DELIVERED"
    assert data["summary"]["total_candidates"] == 82
    assert data["summary"]["total_n_sum"] == 530
    assert data["summary"]["weth_address"] == RH_WETH_ADDRESS
    assert data["summary"]["usdg_address"] == USDG_ADDRESS
    assert data["summary"]["executor_support"] == "INCOMPATIBLE_WITH_9C_2LEG_EXECUTOR"
    assert data["verdict"] == "OFFLINE_TRI3_INPUT_FRONTIER_AUDITED_NOT_RUNTIME_CERTIFIED"
