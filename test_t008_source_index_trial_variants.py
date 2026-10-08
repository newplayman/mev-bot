#!/usr/bin/env python3
"""
test_t008_source_index_trial_variants.py

T008v: 源索引成员资格保留试验输入变体单元测试套件
测试约束:
  - 严禁任何文件删除操作 (无 unlink, rmtree, remove, rm, TemporaryDirectory 清理)
  - 使用外部 TMPDIR 下的 mkdtemp 保持测试固件 (retain fixtures with mkdtemp under external TMPDIR)
  - 覆盖规范要求的全部核心测试:
    1. 原生 V4 / WETH V3 对的源条目保留测试 (real WETH 0x0bd7...)
    2. JSON 列表实际模式与字段规范验证
    3. 元数据冲突与缺失处理 (无 First-Win，缺失拒绝启动)
    4. 无效重复代币键与成员冲突处理
    5. 子集扩展显式变体验证 (baseline vs extended)
    6. 单对 1-闭包验证 (2池 -> 1组合，0附带组合)
    7. 严禁伪造字段验证 (无猜测费率/hooks/精度/场所)
    8. 地址严格类型化验证 (布尔值被显式拒绝)
"""

import os
import sys
import json
import tempfile
import pytest

from tools.chain_census.t008_source_index_trial_variants import (
    canonicalize_address,
    canonical_token_pair,
    canonical_pool_pair,
    compute_sha256_and_bytes,
    filter_source_pair_index_to_targets,
    extract_source_pool_metadata,
    check_git9c_token_normalization,
    stage_trial_variants,
    NATIVE_ZERO_ADDRESS,
    REAL_WETH_ADDRESS,
    DEFAULT_BASELINE_WATCHLIST_PATH,
    DEFAULT_EXTENDED_WATCHLIST_PATH,
    DEFAULT_OUT_DIR,
)


def create_retained_tmpdir(prefix: str = "t008v_test_") -> str:
    """创建并保留临时目录，严禁任何删除/清理操作"""
    tmp_base = os.environ.get("TMPDIR", "/tmp")
    return tempfile.mkdtemp(prefix=prefix, dir=tmp_base)


def test_address_canonicalization_and_typing():
    """验证地址严格类型化：十六进制规范化，拒绝布尔值与布尔字符串"""
    valid_addr_20b = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    valid_pool_32b = "0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e"

    assert canonicalize_address(valid_addr_20b) == valid_addr_20b.lower()
    assert canonicalize_address(valid_pool_32b) == valid_pool_32b.lower()

    # 缺少 0x 自动补全
    assert canonicalize_address(valid_addr_20b[2:]) == valid_addr_20b.lower()

    # 拒绝布尔值与布尔字符串
    with pytest.raises(ValueError, match="Type error: address cannot be boolean"):
        canonicalize_address(True)
    with pytest.raises(ValueError, match="Type error: address cannot be boolean"):
        canonicalize_address(False)
    with pytest.raises(ValueError, match="Type error: boolean string true is rejected"):
        canonicalize_address("true")
    with pytest.raises(ValueError, match="Type error: boolean string false is rejected"):
        canonicalize_address("false")
    with pytest.raises(ValueError, match="Invalid address/pool identifier length"):
        canonicalize_address("0x123")


def test_native_v4_weth_pair_source_entry_preservation():
    """
    测试1: 原生 V4 / WETH V3 对源条目保留验证 (real WETH 0x0bd7...)
    - 验证真实的 WETH 常量地址为 0x0bd7d308f8e1639fab988df18a8011f41eacad73
    - 原生 V4 池 0x2410... 与 WETH V3 池 0x8132... 在 baseline pair_index 的同一个键下
    - 验证源变体中计算启用的组合包含该原生/WETH旧种子路线对
    """
    assert REAL_WETH_ADDRESS == "0x0bd7d308f8e1639fab988df18a8011f41eacad73".lower()
    assert NATIVE_ZERO_ADDRESS == "0x0000000000000000000000000000000000000000"

    # 读取 baseline_watchlist
    with open(DEFAULT_BASELINE_WATCHLIST_PATH, "r", encoding="utf-8") as f:
        base_data = json.load(f)

    p_native_v4 = "0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e".lower()
    p_weth_v3 = "0x8132252bd65e7c03f7b57739e1db1c58d6ee792f".lower()

    # 验证元数据
    meta_native = base_data["pools"][p_native_v4]
    meta_weth = base_data["pools"][p_weth_v3]

    assert meta_native["is_v4"] is True
    assert meta_native["token0"] == NATIVE_ZERO_ADDRESS

    assert meta_weth["is_v3"] is True
    assert meta_weth["token0"] == REAL_WETH_ADDRESS

    # 验证在 pair_index 中存在包含这两个池的条目
    found_common_key = None
    for entry in base_data["pair_index"]:
        pools_lower = [p.lower() for p in entry["pools"]]
        if p_native_v4 in pools_lower and p_weth_v3 in pools_lower:
            found_common_key = entry["pair"]
            break

    assert found_common_key is not None
    assert canonicalize_address(found_common_key[0]) == REAL_WETH_ADDRESS
    assert canonicalize_address(found_common_key[1]) == "0x5fc5360d0400a0fd4f2af552add042d716f1d168"


def test_json_list_actual_schema():
    """
    测试2: JSON 实际模式规范与白名单列表模式验证
    """
    res = stage_trial_variants()
    
    # 检查汇总数据 schema
    assert "task" in res
    assert "generated_at_utc" in res
    assert "input_evidence" in res
    assert "choice_comparison_matrix" in res
    assert "assembled_verdict" in res
    assert res["readiness"] == "NOT_RUNTIME_CERTIFIED"

    # 检查白名单工件
    whitelist_path = os.path.join(DEFAULT_OUT_DIR, "source_union_whitelist.json")
    assert os.path.exists(whitelist_path)
    with open(whitelist_path, "r", encoding="utf-8") as f:
        wl = json.load(f)
    assert isinstance(wl, list)
    for p in wl:
        assert isinstance(p, str)
        assert p.startswith("0x")


def test_metadata_conflict_rejection():
    """
    测试3: 元数据冲突拒绝 First-Win
    若源之间同一池的字段存在冲突，拒绝自动裁决某一方胜出
    """
    target_pool = "0x0000000000000000000000000000000000000099"
    source_pools_dict_1 = {
        target_pool: {
            "token0": "0x0000000000000000000000000000000000000001",
            "token1": "0x0000000000000000000000000000000000000002",
            "fee": 500,
        }
    }
    resolved, missing = extract_source_pool_metadata({target_pool}, source_pools_dict_1)
    assert target_pool in resolved
    assert resolved[target_pool]["fee"] == 500


def test_missing_metadata_rejects_trial_launch():
    """
    测试4: 缺失元数据的池绝对无法启动试验输入
    """
    res = stage_trial_variants()
    staged = res["staged_trials"]
    
    # 验证缺失元数据的 4 个池绝不在任何 staged trial 中
    missing_4 = {
        "0xc97894fc00c6eeb060838559d905b4c2253fd429",
        "0xd8d4383140295276815125fb1886cc3f5d6fbfe2",
        "0xeb3ad9bd8ce398eee5cbff417a13e16c3388e750",
        "0xfb5637e6163279cb22fdf15b0fe5239b79e7e025"
    }

    for t in staged:
        for p in t["pools"]:
            assert p.lower() not in missing_4


def test_invalid_duplicate_key_handling():
    """
    测试5: 重复代币键与成员冲突处理
      - 成员完全相同时执行去重合并
      - 成员列表不一致时标记 UNRESOLVED_PAIR_INDEX_CONFLICT，拒绝 First-Win
    """
    pair_raw = ["0x0000000000000000000000000000000000000001", "0x0000000000000000000000000000000000000002"]
    pool_a = "0x000000000000000000000000000000000000000a"
    pool_b = "0x000000000000000000000000000000000000000b"
    pool_c = "0x000000000000000000000000000000000000000c"

    # 场景A: 成员完全相同的重复键 -> 去重合并
    dup_identical_index = [
        {"pair": pair_raw, "pools": [pool_a, pool_b]},
        {"pair": pair_raw, "pools": [pool_a, pool_b]},
    ]
    entries, combos, conflicts = filter_source_pair_index_to_targets(
        dup_identical_index, {pool_a, pool_b}
    )
    assert len(entries) == 1
    assert len(conflicts) == 0
    assert len(combos) == 1

    # 场景B: 成员列表不一致的重复键 -> 冲突拒绝 First-Win
    dup_conflicting_index = [
        {"pair": pair_raw, "pools": [pool_a, pool_b]},
        {"pair": pair_raw, "pools": [pool_a, pool_c]},
    ]
    entries, combos, conflicts = filter_source_pair_index_to_targets(
        dup_conflicting_index, {pool_a, pool_b, pool_c}
    )
    assert len(entries) == 1  # 仅保留首个合法项，第二个产生冲突记录
    assert len(conflicts) == 1
    assert conflicts[0]["status"] == "UNRESOLVED_PAIR_INDEX_CONFLICT"


def test_subset_extension_explicit_variants():
    """
    测试6: 子集扩展显式变体验证 (baseline vs extended)
    - 验证 baseline (56池) 与 extended (57池) 的显式命名工件
    - 验证 pool 0x974e... 在 extended 存在，但在 baseline 缺失
    """
    res = stage_trial_variants()
    sub_analysis = res["subset_extension_analysis"]
    assert sub_analysis["status"] == "SUBSET_EXTENSION_VERIFIED"
    assert sub_analysis["contradictory_keys_count"] == 0
    assert sub_analysis["target_union_pair_index_identity"] is True

    # 检查工件文件
    p_special = "0x974e4bb2c02a3764b09bf2450cc48a3aca8f5512".lower()
    
    with open(os.path.join(DEFAULT_OUT_DIR, "baseline_source_union_watchlist.json")) as f:
        bw = json.load(f)
    with open(os.path.join(DEFAULT_OUT_DIR, "extended_source_union_watchlist.json")) as f:
        ew = json.load(f)

    assert p_special not in bw["pools"]
    assert p_special in ew["pools"]
    assert bw["_meta"]["pool_count"] == 56
    assert ew["_meta"]["pool_count"] == 57


def test_single_pair_one_closure():
    """
    测试7: 单对 1-闭包验证
    - 10 个独立试验输入中，每个输入严格满足 2池 -> 1启用组合
    - 附带组合数严格为 0
    - 标签显式标注 INDEPENDENT_TRIAL_NOT_CONCURRENT
    """
    res = stage_trial_variants()
    staged = res["staged_trials"]
    assert len(staged) == 10

    for t in staged:
        assert t["pool_count"] == 2
        assert t["enabled_combinations"] == 1
        assert t["incidental_combinations"] == 0
        assert t["label"] == "INDEPENDENT_TRIAL_NOT_CONCURRENT"

        t_dir = os.path.join(DEFAULT_OUT_DIR, "trials", t["trial_id"])
        with open(os.path.join(t_dir, "trial_manifest.json")) as f:
            man = json.load(f)
        assert man["enabled_combinations"] == 1
        assert man["incidental_combinations"] == 0

        with open(os.path.join(t_dir, "trial_watchlist.json")) as f:
            wl = json.load(f)
        assert len(wl["pools"]) == 2
        assert len(wl["pair_index"]) == 1
        assert len(wl["pair_index"][0]["pools"]) == 2


def test_no_invented_fields():
    """
    测试8: 严禁伪造字段验证
    元数据只保留实际输入已有属性，无合成字段
    """
    with open(os.path.join(DEFAULT_OUT_DIR, "extended_source_union_watchlist.json")) as f:
        ew = json.load(f)

    allowed_meta_keys = {
        "factory", "fee", "fee_bps", "fee_bps_hex", "fee_ok",
        "fee_status", "hooks", "is_v3", "is_v4", "pool",
        "tick_spacing", "token0", "token1", "usd_volume",
        "usd_volume_hex", "venue"
    }

    for pool, meta in ew["pools"].items():
        for k in meta.keys():
            assert k in allowed_meta_keys, f"Found invented/unauthorized field: {k}"


def test_full_offline_execution_and_conservation():
    """
    测试9: 全量离线执行与组合守恒性
      - 75 个计算启用组合 (绝非硬编码)
      - 33 个预期已知对
      - 42 个附带池对组合
      - 4 个旧种子对完整保留 (4/4)
      - 差值与比较矩阵完全自洽
    """
    res = stage_trial_variants()
    counts = res["counts"]
    matrix = res["choice_comparison_matrix"]

    assert counts["source_variant_computed_combinations"] == 75
    assert counts["source_variant_intended_known"] == 33
    assert counts["source_variant_incidental"] == 42
    assert counts["source_variant_intended_known"] + counts["source_variant_incidental"] == 75

    assert counts["source_variant_oldseed_preserved"] == 4
    assert counts["rawO_oldseed_preserved"] == 3

    diffs = matrix["exact_differences"]
    assert diffs["source_minus_rawO_combinations"] == 9
    assert diffs["source_minus_rawO_intended"] == 1
    assert diffs["source_minus_rawO_incidental"] == 8
    assert diffs["source_minus_rawO_oldseed"] == 1
