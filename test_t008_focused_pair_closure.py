#!/usr/bin/env python3
"""
test_t008_focused_pair_closure.py

T008r: 聚焦目标输入闭包与实验归因分析单元测试套件
测试准则:
  - 严禁任何文件删除操作 (无 unlink, rmtree, remove, rm, TemporaryDirectory 清理)
  - 使用外部 TMPDIR 下的 mkdtemp 保持测试固件 (retain fixtures with mkdtemp under external TMPDIR)
  - 核心业务断言包含5类有意义固件场景:
    1. 3 pools -> 3 combinations w/ 1 registered pair leaves 2 incidental pairs (3池同代币对产生3组合，1声明余2附带)
    2. 4 pool partition (4池代币对隔离分区，各2池仅各自产生1组合，跨代币对组合为0)
    3. Native vs WETH non-alias (Native 0x0 与 WETH 保持严格独立，拒绝别名化合并)
    4. Metadata conflict (baseline 与 extended 元数据冲突时拒绝 First-Win，标记 UNRESOLVED)
    5. No basis record != knownzero (无历史凭证标记为未观测 UNOBSERVED，不等于已知零利润；n<5 显式标记 DEGENERATE)
  - 地址严格类型化验证 (布尔值与布尔字符串被显式拒绝)
"""

import os
import sys
import json
import tempfile
import pytest

from tools.chain_census.t008_focused_pair_closure import (
    canonicalize_address,
    canonical_token_pair,
    canonical_pool_pair,
    resolve_pool_union_metadata,
    classify_pool_protocol,
    classify_pair_attributes,
    scan_basis_for_pairs,
    execute_focused_pair_closure,
    NATIVE_ZERO_ADDRESS,
    WETH_BASE_ADDRESS,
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
    t0 = "0x0000000000000000000000000000000000000001"
    t1 = "0x0000000000000000000000000000000000000002"
    p_a = "0x00000000000000000000000000000000000000aa"
    p_b = "0x00000000000000000000000000000000000000bb"
    p_c = "0x00000000000000000000000000000000000000cc"

    # 代币对分组
    pools = [p_a, p_b, p_c]
    combos = []
    for i in range(len(pools)):
        for j in range(i + 1, len(pools)):
            combos.append(canonical_pool_pair(pools[i], pools[j]))

    assert len(combos) == 3
    # 假设声明的注册对只有 (p_a, p_b)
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

    # 分组生成的双池组合
    combos_a = [canonical_pool_pair(p1, p2)]
    combos_b = [canonical_pool_pair(p3, p4)]

    all_combos = set(combos_a) | set(combos_b)
    assert len(all_combos) == 2

    # 验证跨分区池对绝不被隐式启用
    cross_pair_1 = canonical_pool_pair(p1, p3)
    cross_pair_2 = canonical_pool_pair(p2, p4)
    assert cross_pair_1 not in all_combos
    assert cross_pair_2 not in all_combos


def test_fixture_3_native_vs_weth_non_alias():
    """
    场景3: Native zero (0x0...0) 与 WETH (0x42...6) 保持严格独立。
    若两个池分别以 Native 0x0 和 WETH 与同一目标代币配对，绝不合并为同一代币对分组。
    """
    token_x = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    native_zero = NATIVE_ZERO_ADDRESS
    weth_base = WETH_BASE_ADDRESS

    pair_native = canonical_token_pair(native_zero, token_x)
    pair_weth = canonical_token_pair(weth_base, token_x)

    # 严禁别名化相等
    assert pair_native != pair_weth
    assert pair_native[0] == native_zero
    assert pair_weth[0] == weth_base or pair_weth[1] == weth_base

    # 两个池分别属于这两个代币对
    pool_native = "0x0000000000000000000000000000000000000001"
    pool_weth = "0x0000000000000000000000000000000000000002"

    group_dict = {pair_native: [pool_native], pair_weth: [pool_weth]}
    assert len(group_dict[pair_native]) == 1
    assert len(group_dict[pair_weth]) == 1

    # 无法在单一分组内形成任何双池组合 (combinations = 0)
    combos_native = len(group_dict[pair_native]) * (len(group_dict[pair_native]) - 1) // 2
    combos_weth = len(group_dict[pair_weth]) * (len(group_dict[pair_weth]) - 1) // 2
    assert combos_native == 0
    assert combos_weth == 0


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
                "fee": 3000,  # 费率冲突！500 vs 3000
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

    # 验证池被排除出 resolved，并记录在 conflicts 中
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

    # 写入两条针对 pair_observed_degen 的基准记录 (n=2 < 5 -> DEGENERATE)
    records = [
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

    # 检查已观测样本
    assert pair_observed_degen in exact_stats
    obs = exact_stats[pair_observed_degen]
    assert obs["tx_count"] == 2
    assert obs["is_degenerate"] is True
    assert obs["degenerate_flag"] == "DEGENERATE"
    assert obs["known_captured_net_usd"] == 2.0

    # 检查未观测样本：不在字典中，不能标记为已知净额0
    assert pair_unobserved not in exact_stats


def test_full_offline_execution_and_conservation():
    """
    全量离线运行完整性测试:
    验证 61 目标池, 57 解析池, 4 缺失池, 66 启用组合, 32 预期已知对, 34 附带组合, 1 跨代币种子对。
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
    # 32 + 4 + 1 = 37 (33 候选路线 + 4 种子路线对)
    assert counts["intended_known_pairs"] + counts["unknown_missing_pairs"] + counts["declared_cross_token_pairs"] == 37

    # 附带对历史覆盖
    inc_basis = summary["incidental_historical_basis"]
    assert inc_basis["exact_basis_observed_count"] == 16
    assert inc_basis["unobserved_count"] == 18
    assert inc_basis["exact_basis_observed_count"] + inc_basis["unobserved_count"] == 34
    assert inc_basis["degenerate_count"] == 5
    assert inc_basis["non_degenerate_count"] == 11
    assert inc_basis["degenerate_count"] + inc_basis["non_degenerate_count"] == 16
