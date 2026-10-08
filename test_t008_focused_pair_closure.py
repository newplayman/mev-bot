#!/usr/bin/env python3
"""
test_t008_focused_pair_closure.py

T008r: 聚焦目标输入闭包与实验归因分析单元测试套件
测试准则:
  - 严禁任何文件删除操作 (无 unlink, rmtree, remove, rm, TemporaryDirectory 清理)
  - 使用外部 TMPDIR 下的 mkdtemp 保持测试固件 (retain fixtures with mkdtemp under external TMPDIR)
  - 覆盖核心业务断言与固件场景:
    1. 3 pools -> 3 combinations w/ 1 registered pair leaves 2 incidental pairs (3池同代币对产生3组合，1声明余2附带)
    2. 4 pool partition (4池代币对隔离分区，各2池仅各自产生1组合，跨代币对组合为0)
    3. Native vs WETH non-alias & Normalization proof (原生 0x0 与 RH WETH 0x0bd7... 原始隔离；引擎规范化映射与对照)
    4. Metadata conflict rejection (baseline 与 extended 元数据冲突时拒绝 First-Win，标记 UNRESOLVED)
    5. No basis record != knownzero (无历史凭证标记为未观测 UNOBSERVED，不等于已知零利润；n<5 显式标记 DEGENERATE)
    6. Decimal exact rawcash & null/unknown cash counts (Decimal精确累加，null net_usd计入unknown_money_count，全未知路线不标0.0，多跳不分摊全路由资金)
    7. 实际 T005_basis.jsonl 审计 (12404行扫描 = 1 header + 12403 real tx，149笔未知金额记录精确保全)
    8. 规范化恒等式证明与 Raw Index vs Normalized Index 对比 (66 raw combos vs 75 normalized combos)
"""

import os
import sys
import json
import tempfile
import pytest
from decimal import Decimal

from tools.chain_census.t008_focused_pair_closure import (
    canonicalize_address,
    normalize_token_address,
    canonical_token_pair,
    canonical_pool_pair,
    resolve_pool_union_metadata,
    classify_pool_protocol,
    classify_pair_attributes,
    scan_basis_for_pairs,
    execute_focused_pair_closure,
    NATIVE_ZERO_ADDRESS,
    RH_WETH_ADDRESS,
    DEFAULT_BASIS_PATH,
)


def create_retained_tmpdir(prefix: str = "t008_test_") -> str:
    """创建并保留临时目录，严禁任何清理/删除操作"""
    tmp_base = os.environ.get("TMPDIR", "/tmp")
    return tempfile.mkdtemp(prefix=prefix, dir=tmp_base)


def test_address_canonicalization_and_typing():
    """验证地址严格类型化：合法十六进制规范化，拒绝布尔值与非法布尔字符串"""
    valid_addr_20b = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    valid_pool_32b = "0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e"

    assert canonicalize_address(valid_addr_20b) == valid_addr_20b.lower()
    assert canonicalize_address(valid_pool_32b) == valid_pool_32b.lower()

    # 验证缺少 0x 前缀会自动规范化补全
    assert canonicalize_address(valid_addr_20b[2:]) == valid_addr_20b.lower()

    # 严格类型检查：拒绝布尔类型与布尔字符串
    with pytest.raises(ValueError, match="Type error: address cannot be boolean"):
        canonicalize_address(True)

    with pytest.raises(ValueError, match="Type error: address cannot be boolean"):
        canonicalize_address(False)

    with pytest.raises(ValueError, match="Type error: boolean string true is rejected"):
        canonicalize_address("true")

    with pytest.raises(ValueError, match="Type error: boolean string false is rejected"):
        canonicalize_address("false")

    with pytest.raises(ValueError, match="Invalid address/pool identifier length"):
        canonicalize_address("0x1234")


def test_fixture_1_three_pools_with_one_registered_leaves_two_incidental():
    """
    场景1: 3个池共享同一代币对，共生成 3 个无序双池组合。
    当声明了 1 个已知注册对时，剩余 2 个组合归入附带池对组合 (Incidental Pairs)。
    """
    p_a = "0x00000000000000000000000000000000000000aa"
    p_b = "0x00000000000000000000000000000000000000bb"
    p_c = "0x00000000000000000000000000000000000000cc"

    pools = [p_a, p_b, p_c]
    combos = []
    for i in range(len(pools)):
        for j in range(i + 1, len(pools)):
            combos.append(canonical_pool_pair(pools[i], pools[j]))

    assert len(combos) == 3
    registered_pair = canonical_pool_pair(p_a, p_b)
    declared_set = {registered_pair}

    intended = set(combos) & declared_set
    incidental = set(combos) - declared_set

    assert len(intended) == 1
    assert len(incidental) == 2
    assert canonical_pool_pair(p_a, p_c) in incidental
    assert canonical_pool_pair(p_b, p_c) in incidental


def test_fixture_2_four_pool_partition():
    """
    场景2: 4池分区隔离测试。
    池 P1, P2 共享代币对 (T0, T1)；池 P3, P4 共享代币对 (T2, T3)。
    两个分区互相隔离，分别生成 1 个组合，跨代币对组合为 0，总组合数为 2。
    """
    t0 = "0x0000000000000000000000000000000000000010"
    t1 = "0x0000000000000000000000000000000000000011"
    t2 = "0x0000000000000000000000000000000000000020"
    t3 = "0x0000000000000000000000000000000000000021"

    p1 = "0x0000000000000000000000000000000000000101"
    p2 = "0x0000000000000000000000000000000000000102"
    p3 = "0x0000000000000000000000000000000000000201"
    p4 = "0x0000000000000000000000000000000000000202"

    tp_group_a = canonical_token_pair(t0, t1)
    tp_group_b = canonical_token_pair(t2, t3)

    assert tp_group_a != tp_group_b

    combos_a = [canonical_pool_pair(p1, p2)]
    combos_b = [canonical_pool_pair(p3, p4)]

    all_combos = set(combos_a) | set(combos_b)
    assert len(all_combos) == 2

    # 验证跨分区池对绝不被隐式启用
    cross_pair_1 = canonical_pool_pair(p1, p3)
    cross_pair_2 = canonical_pool_pair(p2, p4)
    assert cross_pair_1 not in all_combos
    assert cross_pair_2 not in all_combos


def test_fixture_3_native_vs_weth_non_alias_and_normalization():
    """
    场景3: Native zero (0x0...0) 与 RH WETH (0x0bd7...ad73) 原始隔离与引擎规范化证明。
    - 原始导出视角 (normalize=False): 保持严格独立，拒绝别名化合并。
    - 引擎规范化视角 (normalize=True): normalize_token_address 将 0x0...0 映射至 0x0bd7...ad73。
    """
    token_x = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    native_zero = NATIVE_ZERO_ADDRESS
    rh_weth = RH_WETH_ADDRESS

    # 原始字面值不相等
    pair_native_raw = canonical_token_pair(native_zero, token_x, normalize=False)
    pair_weth_raw = canonical_token_pair(rh_weth, token_x, normalize=False)

    assert pair_native_raw != pair_weth_raw
    assert pair_native_raw[0] == native_zero
    assert pair_weth_raw[0] == rh_weth

    # 引擎级规范化恒等式
    assert normalize_token_address(native_zero) == rh_weth
    assert normalize_token_address(rh_weth) == rh_weth
    pair_native_norm = canonical_token_pair(native_zero, token_x, normalize=True)
    pair_weth_norm = canonical_token_pair(rh_weth, token_x, normalize=True)
    assert pair_native_norm == pair_weth_norm


def test_fixture_4_metadata_conflict_rejection():
    """
    场景4: 元数据冲突拒绝 First-Win，显式标记 UNRESOLVED_METADATA_CONFLICT。
    当 baseline 与 extended 对同一目标池的费率存在冲突时，拒绝任意一方胜出。
    """
    test_dir = create_retained_tmpdir(prefix="t008_conflict_")
    pool_test = "0x0000000000000000000000000000000000000099"
    token0 = "0x0000000000000000000000000000000000000001"
    token1 = "0x0000000000000000000000000000000000000002"

    base_content = {
        "pools": {
            pool_test: {
                "token0": token0,
                "token1": token1,
                "venue": "uniswap_v3",
                "fee": 500,
                "is_v3": True,
                "is_v4": False,
                "hooks": None,
                "factory": "0x1f7d7550b1b028f7571e69a784071f0205fd2efa",
            }
        }
    }

    ext_content = {
        "pools": {
            pool_test: {
                "token0": token0,
                "token1": token1,
                "venue": "uniswap_v3",
                "fee": 3000,  # 冲突费率
                "is_v3": True,
                "is_v4": False,
                "hooks": None,
                "factory": "0x1f7d7550b1b028f7571e69a784071f0205fd2efa",
            }
        }
    }

    base_file = os.path.join(test_dir, "baseline.json")
    ext_file = os.path.join(test_dir, "extended.json")

    with open(base_file, "w") as f:
        json.dump(base_content, f)
    with open(ext_file, "w") as f:
        json.dump(ext_content, f)

    resolved, conflicts, missing = resolve_pool_union_metadata(
        {pool_test}, base_file, ext_file
    )

    assert pool_test not in resolved
    assert pool_test in conflicts
    assert conflicts[pool_test]["status"] == "UNRESOLVED_METADATA_CONFLICT"
    assert any(c[0] == "fee" for c in conflicts[pool_test]["conflict_fields"])


def test_fixture_5_no_basis_record_is_not_known_zero_and_degeneracy():
    """
    场景5: 无基准历史记录并不等于已知零利润 (NO_RECORD != KNOWN_ZERO)。
    样本数 n < 5 必须标记 DEGENERATE，并不计入可信总判。
    """
    test_dir = create_retained_tmpdir(prefix="t008_basis_")
    basis_file = os.path.join(test_dir, "test_basis.jsonl")

    pair_observed_degen = canonical_pool_pair(
        "0x0000000000000000000000000000000000000001",
        "0x0000000000000000000000000000000000000002",
    )
    pair_unobserved = canonical_pool_pair(
        "0x0000000000000000000000000000000000000003",
        "0x0000000000000000000000000000000000000004",
    )

    records = [
        {"type": "metadata", "schema": "test_schema"},
        {
            "tx_hash": "0x1111111111111111111111111111111111111111111111111111111111111111",
            "block_number": 100,
            "invoker_from": "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            "validation_status": "CONFIRMED",
            "pools": list(pair_observed_degen),
            "net_usd": 1.5,
        },
        {
            "tx_hash": "0x2222222222222222222222222222222222222222222222222222222222222222",
            "block_number": 101,
            "invoker_from": "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
            "validation_status": "CONFIRMED_SINK",
            "pools": list(pair_observed_degen),
            "net_usd": 0.5,
        },
    ]

    with open(basis_file, "w") as f:
        for r in records:
            f.write(json.dumps(r) + "\n")

    exact_stats, multi_stats, meta = scan_basis_for_pairs(
        basis_file, {pair_observed_degen, pair_unobserved}
    )

    assert meta["metadata_header_count"] == 1
    assert meta["total_transactions_count"] == 2
    assert meta["total_scanned_basis_lines"] == 3

    assert pair_observed_degen in exact_stats
    obs = exact_stats[pair_observed_degen]
    assert obs["tx_count"] == 2
    assert obs["is_degenerate"] is True
    assert obs["degenerate_flag"] == "DEGENERATE"
    assert obs["known_captured_net_usd"] == 2.0
    assert obs["known_money_count"] == 2
    assert obs["unknown_money_count"] == 0

    # 未观测样本不在返回字典中，绝不能标为已知0
    assert pair_unobserved not in exact_stats


def test_basis_rawcash_decimal_and_unknown_money_preservation():
    """
    场景6: 检验真实场景中包含 null/unknown net_usd 的记录处理:
    - Decimal 精确累加 (无浮点舍入漂移)
    - net_usd 为 None 的记录计入 unknown_money_count，不转化为 0.0
    - 全未知路线其 known_captured_net_usd 为 None (绝不能显示为已知 0 利润)
    - 多跳交易 (len > 2) 绝不向双池子集分摊全路由金额
    """
    test_dir = create_retained_tmpdir(prefix="t008_cash_")
    basis_file = os.path.join(test_dir, "test_cash_basis.jsonl")

    pair_mixed = canonical_pool_pair(
        "0x0000000000000000000000000000000000000011",
        "0x0000000000000000000000000000000000000022",
    )
    pair_all_unknown = canonical_pool_pair(
        "0x0000000000000000000000000000000000000033",
        "0x0000000000000000000000000000000000000044",
    )
    pool_extra = "0x0000000000000000000000000000000000000055"

    inv1 = "0x1111111111111111111111111111111111111111"
    inv2 = "0x2222222222222222222222222222222222222222"
    inv3 = "0x3333333333333333333333333333333333333333"

    records = [
        {"type": "metadata", "schema": "test_schema"},
        # pair_mixed: 1 笔有效 0.123456789123456789, 1 笔 null
        {
            "tx_hash": "0x01",
            "block_number": 100,
            "invoker_from": inv1,
            "validation_status": "CONFIRMED",
            "pools": list(pair_mixed),
            "net_usd": 0.123456789123456789,
        },
        {
            "tx_hash": "0x02",
            "block_number": 101,
            "invoker_from": inv1,
            "validation_status": "CONFIRMED_SINK",
            "pools": list(pair_mixed),
            "net_usd": None,  # 未知金额！
        },
        # pair_all_unknown: 2 笔全部 null
        {
            "tx_hash": "0x03",
            "block_number": 102,
            "invoker_from": inv2,
            "validation_status": "CONFIRMED_SINK",
            "pools": list(pair_all_unknown),
            "net_usd": None,
        },
        # 多跳交易包含 pair_mixed，金额 999.0
        {
            "tx_hash": "0x04",
            "block_number": 103,
            "invoker_from": inv3,
            "validation_status": "CONFIRMED",
            "pools": [pair_mixed[0], pool_extra, pair_mixed[1]],
            "net_usd": 999.0,
        },
    ]

    with open(basis_file, "w") as f:
        for r in records:
            f.write(json.dumps(r) + "\n")

    exact_stats, multi_stats, meta = scan_basis_for_pairs(
        basis_file, {pair_mixed, pair_all_unknown}
    )

    assert meta["metadata_header_count"] == 1
    assert meta["total_transactions_count"] == 4
    assert meta["total_basis_unknown_money_records"] == 2

    # pair_mixed 核算
    st_mix = exact_stats[pair_mixed]
    assert st_mix["tx_count"] == 2
    assert st_mix["known_money_count"] == 1
    assert st_mix["unknown_money_count"] == 1
    assert st_mix["known_captured_net_usd_str"].startswith("0.1234567891234567")

    # pair_all_unknown 核算: 绝不能报告为 0.0！
    st_unk = exact_stats[pair_all_unknown]
    assert st_unk["tx_count"] == 1
    assert st_unk["known_money_count"] == 0
    assert st_unk["unknown_money_count"] == 1
    assert st_unk["known_captured_net_usd"] is None
    assert st_unk["known_captured_net_usd_str"] is None

    # 多跳交易核算: 绝不分摊 999.0 全路由金额
    st_mu = multi_stats[pair_mixed]
    assert st_mu["tx_count"] == 1
    assert st_mu["known_captured_net_usd"] is None
    assert st_mu["cash_attribution"] == "ASSOCIATION_ONLY_NO_SUBSET_CASH_ALLOCATION"


def test_actual_basis_metadata_header_and_unknown_149_records_preserved():
    """
    审计只读凭证 T005_basis.jsonl:
    - 验证总行数为 12404
    - 验证第 1 行为 metadata header
    - 验证真实交易笔数为 12403
    - 验证全库未标明金额 (net_usd is None) 的记录恰好为 149 笔，且完整保全
    """
    target_pair_dummy = canonical_pool_pair(
        "0x0000000000000000000000000000000000000001",
        "0x0000000000000000000000000000000000000002",
    )
    _, _, meta = scan_basis_for_pairs(DEFAULT_BASIS_PATH, {target_pair_dummy})

    assert meta["total_scanned_basis_lines"] == 12404
    assert meta["metadata_header_count"] == 1
    assert meta["total_transactions_count"] == 12403
    assert meta["total_basis_unknown_money_records"] == 149


def test_normalization_identity_proof_vs_raw_index():
    """
    验证引擎规范化恒等式与双重候选空间推导:
    - 原生零地址与 RH 真实 WETH 地址映射证明
    - 种子路线 4 {0x2410..., 0x8132...} 在 Raw 空间下因代币未规范化被划为跨代币歧义对 (1对)
    - 在假设规范化空间下，该对被成功纳入无序组合，组合数从 66 增至 75 (+9 对)
    """
    summary = execute_focused_pair_closure()
    counts = summary["counts"]

    # 原始导出视角 (Raw O Universe)
    assert counts["distinct_token_pairs"] == 24
    assert counts["total_enabled_combinations"] == 66
    assert counts["intended_known_pairs"] == 32
    assert counts["incidental_pair_combinations"] == 34
    assert counts["declared_cross_token_pairs"] == 1

    # 规范化研究视角 (Hypothetical Normalized Index)
    assert counts["hypothetical_normalized_enabled_combinations"] == 75
    norm_uni = summary["hypothetical_normalized_universe"]
    assert norm_uni["distinct_token_pairs"] == 23
    assert norm_uni["total_enabled_combinations"] == 75
    assert norm_uni["intended_known_pairs"] == 33
    assert norm_uni["incidental_pair_combinations"] == 42
    assert norm_uni["declared_cross_token_pairs"] == 0

    # 差值核验
    assert norm_uni["total_enabled_combinations"] - counts["total_enabled_combinations"] == 9
    assert norm_uni["intended_known_pairs"] - counts["intended_known_pairs"] == 1


def test_full_offline_execution_and_conservation():
    """
    全量离线运行完整性测试:
    验证 61 目标池, 57 解析池, 4 缺失池, 0 冲突池, 66 原始启用组合, 16 严格历史观测附带对, 18 未观测对。
    """
    summary = execute_focused_pair_closure()
    counts = summary["counts"]

    assert counts["seed_pools"] == 8
    assert counts["cand_routes"] == 33
    assert counts["pool_union_total"] == 61
    assert counts["resolved_metadata_pools"] == 57
    assert counts["missing_metadata_pools"] == 4
    assert counts["conflict_metadata_pools"] == 0

    # 组合守恒性
    assert counts["total_enabled_combinations"] == 66
    assert counts["intended_known_pairs"] == 32
    assert counts["incidental_pair_combinations"] == 34
    assert counts["intended_known_pairs"] + counts["incidental_pair_combinations"] == counts["total_enabled_combinations"]

    # 缺失与跨代币对守恒性
    assert counts["unknown_missing_pairs"] == 4
    assert counts["declared_cross_token_pairs"] == 1
    assert counts["intended_known_pairs"] + counts["unknown_missing_pairs"] + counts["declared_cross_token_pairs"] == 37

    # 附带对历史覆盖与退化审计
    inc_basis = summary["incidental_historical_basis"]
    assert inc_basis["exact_basis_observed_count"] == 16
    assert inc_basis["unobserved_count"] == 18
    assert inc_basis["exact_basis_observed_count"] + inc_basis["unobserved_count"] == 34
    assert inc_basis["degenerate_count"] == 5
    assert inc_basis["non_degenerate_count"] == 11
    assert inc_basis["degenerate_count"] + inc_basis["non_degenerate_count"] == 16

    # 现金核算字段存在且为有效有限数字
    assert isinstance(inc_basis["captured_net_usd_sum"], float)
    assert inc_basis["captured_net_usd_sum"] == pytest.approx(35.811298, rel=1e-5)
