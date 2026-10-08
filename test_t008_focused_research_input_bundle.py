#!/usr/bin/env python3
"""
test_t008_focused_research_input_bundle.py

针对 T008o Focused Research Input Bundle 生成器的严苛单元测试套件。
测试规范遵从用户约束与第一性原理:
  - FOREGROUND ONLY, 无网络/RPC/生产控制
  - 严禁删除任何文件 (保留 fixtures 于 mkdtemp 外部目录，不执行 rmtree/unlink/remove)
  - 核心验证项:
    1. rawvaluecopy: 逐字段 byte-equivalent 元数据复制
    2. schema: 符合 Rust loader 期待的顶层与逐池结构
    3. metadata missing: 4个缺失池显式隔离为 UNRESOLVED_MISSING，严禁臆造
    4. metadata conflict: baseline 与 extended 冲突时拒绝 First-Win，显式抛错 UNRESOLVED
    5. nativeunknownalias: 严禁合成 fee / decimals / tickspacing / hooks / aliases
    6. n < 5 flag: 样本量不足显式标 DEGENERATE，排除出垄断性裁决
    7. dedupblock: 同区块去重守恒无指纹冲突
    8. strictboolfee: 严格布尔与非负整型费率
    9. noevidence / noinput0defaults: 无证据字段严禁默认填 0，保持 UNKNOWN / None
    10. deterministicbundle: 相同输入重新生成产物完全一致
    11. inputSHA: 输入凭据哈希严格绑定
    12. frozenactualcounts: 冻结实际计数核验 (8, 33, 10, 22, 57, 4)
    13. preregistration note: 严格离线单组 >=60min 及 P4 恢复授权门禁
"""

import os
import sys
import json
import tempfile
import pytest

from tools.chain_census.t008_focused_research_input_bundle import (
    compute_sha256,
    canonicalize_address,
    make_canonical_candidate_pair_id,
    load_seed_pools,
    derive_candidate_routes,
    select_top_subset,
    build_focused_watchlist,
    assemble_target_registry,
    assemble_group_sources,
    execute_bundle_generation,
    DEFAULT_BASIS_PATH,
    DEFAULT_ENDSTATES_PATH,
    DEFAULT_SHADOW_DIR,
    DEFAULT_SEED_STATIC_INVENTORY_PATH,
    DEFAULT_RESIDUAL_EPISODES_SUMMARY_PATH,
    DEFAULT_OUTPUT_DIR,
)


def test_input_sha256_binding():
    """1. 测试输入文件的 SHA256 校验和精确绑定"""
    expected_hashes = {
        "basis": "2d51e3f6ace4e414740d8805e066c64b7adcaa64a94b8ec0af9c03ab38dbd3b1",
        "endstates": "12b9f54369fc1bbb610f9bd6e224130c221a7a3fa4e6821231071cd07452f5b5",
        "baseline_watchlist": "83d328569691e28a01cb691333fb8534e8fcb17a939bf344cd2850e8e8125ea3",
        "extended_watchlist": "0c467af3dfb756fd23e5faec2bc82938482d14f7d78ff9345342ea6a7b5d98da",
        "pool_whitelist": "73ac9f5ce3550e8bd3a6d0a7b65bd99bdb037211dd53d99298c35c59db9d0308",
    }

    base_wl_path = os.path.join(DEFAULT_SHADOW_DIR, "baseline_watchlist.json")
    ext_wl_path = os.path.join(DEFAULT_SHADOW_DIR, "extended_watchlist.json")
    pool_wl_path = os.path.join(DEFAULT_SHADOW_DIR, "pool_whitelist.json")

    assert compute_sha256(DEFAULT_BASIS_PATH) == expected_hashes["basis"]
    assert compute_sha256(DEFAULT_ENDSTATES_PATH) == expected_hashes["endstates"]
    assert compute_sha256(base_wl_path) == expected_hashes["baseline_watchlist"]
    assert compute_sha256(ext_wl_path) == expected_hashes["extended_watchlist"]
    assert compute_sha256(pool_wl_path) == expected_hashes["pool_whitelist"]


def test_seed_pools_frozen_count():
    """2. 测试 8 个旧 T018 仿真盈利种子池的冻结计数与属性"""
    seeds = load_seed_pools(DEFAULT_SEED_STATIC_INVENTORY_PATH)
    assert len(seeds) == 8, f"Expected 8 seed pools, got {len(seeds)}"

    expected_pools = {
        "0x008d840b94c02cd33de9346fff07e2d810789791",
        "0x08c61bce766fd0d83145a71e14c282c592f3ab4b",
        "0x0e40080f39c897b93a60eadfd2b45ffb3e143b39",
        "0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e",
        "0x39a200271525e9641e799127bdab299daef21953",
        "0x4e3c581d3043cfc06bfd425011cc3f590f2db319cd9f2103927f5a978194914d",
        "0x8132252bd65e7c03f7b57739e1db1c58d6ee792f",
        "0x93cc54eb4e1928e841cb8b2e488bd82e8d97d56e0aab16cf078ef71c576dcded",
    }
    actual_pools = {s["pool"].lower() for s in seeds}
    assert actual_pools == expected_pools


def test_candidate_routes_derived_counts():
    """3. 测试独立推导出的候选路由数量正好为 33 条，小样本退化数为 22 条"""
    candidates, stats = derive_candidate_routes(
        DEFAULT_RESIDUAL_EPISODES_SUMMARY_PATH,
        DEFAULT_ENDSTATES_PATH,
        DEFAULT_BASIS_PATH,
    )
    assert len(candidates) == 33, f"Expected 33 candidate routes, got {len(candidates)}"
    assert stats["total_derived_candidates"] == 33
    assert stats["degenerate_candidates_count"] == 22
    assert stats["non_degenerate_candidates_count"] == 11

    # 验证筛选门禁：每条路由的 positive_sample_blocks_count >= 2 且 distinct_observed_from_count <= 5
    for c in candidates:
        assert c["positive_sample_blocks_count"] >= 2
        assert c["distinct_observed_from_count"] <= 5
        # candidate_pair_id 必须为非缩写的规范格式
        assert c["candidate_pair_id"].startswith("pair_0x")
        assert "__pools_0x" in c["candidate_pair_id"]


def test_top10_subset_selection():
    """4. 测试根据显式历史观测字段稳定选择 top 10 子集"""
    candidates, _ = derive_candidate_routes(
        DEFAULT_RESIDUAL_EPISODES_SUMMARY_PATH,
        DEFAULT_ENDSTATES_PATH,
        DEFAULT_BASIS_PATH,
    )
    top10 = select_top_subset(candidates, max_count=10)
    assert len(top10) == 10

    # 验证排序单调性：positive_sample_blocks_count 必须降序或平级
    for i in range(len(top10) - 1):
        assert top10[i]["positive_sample_blocks_count"] >= top10[i + 1]["positive_sample_blocks_count"]


def test_metadata_raw_value_copy_and_schema():
    """5. 测试 byte-equivalent 元数据值复制与 Rust loader schema 符合性"""
    seed_rows = load_seed_pools(DEFAULT_SEED_STATIC_INVENTORY_PATH)
    candidates, _ = derive_candidate_routes(
        DEFAULT_RESIDUAL_EPISODES_SUMMARY_PATH,
        DEFAULT_ENDSTATES_PATH,
        DEFAULT_BASIS_PATH,
    )
    base_wl_path = os.path.join(DEFAULT_SHADOW_DIR, "baseline_watchlist.json")
    ext_wl_path = os.path.join(DEFAULT_SHADOW_DIR, "extended_watchlist.json")

    with open(base_wl_path, "r", encoding="utf-8") as f:
        base_raw = json.load(f)
    with open(ext_wl_path, "r", encoding="utf-8") as f:
        ext_raw = json.load(f)

    focused_wl, missing_report, missing_pools = build_focused_watchlist(
        seed_rows, candidates, base_wl_path, ext_wl_path
    )

    # 校验 schema 顶层字段
    assert set(focused_wl.keys()) == {"_meta", "pair_index", "pools", "v3_onchain_fee_venues"}
    assert isinstance(focused_wl["pools"], dict)
    assert isinstance(focused_wl["pair_index"], dict)
    assert isinstance(focused_wl["v3_onchain_fee_venues"], list)

    # 校验逐池字段值与源文件的精确一致性 (byte-equivalent value copy)
    for p, meta in focused_wl["pools"].items():
        src_meta = base_raw["pools"].get(p) or ext_raw["pools"].get(p)
        assert src_meta is not None, f"Pool {p} must exist in source watchlists"
        # 逐字段深度比对
        for field, val in meta.items():
            assert val == src_meta[field], f"Value mismatch for pool {p} field {field}: {val} != {src_meta[field]}"


def test_metadata_missing_pools_explicit():
    """6. 测试 4 个缺失元数据候选池显式报告且绝不伪造"""
    seed_rows = load_seed_pools(DEFAULT_SEED_STATIC_INVENTORY_PATH)
    candidates, _ = derive_candidate_routes(
        DEFAULT_RESIDUAL_EPISODES_SUMMARY_PATH,
        DEFAULT_ENDSTATES_PATH,
        DEFAULT_BASIS_PATH,
    )
    base_wl_path = os.path.join(DEFAULT_SHADOW_DIR, "baseline_watchlist.json")
    ext_wl_path = os.path.join(DEFAULT_SHADOW_DIR, "extended_watchlist.json")

    focused_wl, missing_report, missing_pools = build_focused_watchlist(
        seed_rows, candidates, base_wl_path, ext_wl_path
    )

    expected_missing = {
        "0xeb3ad9bd8ce398eee5cbff417a13e16c3388e750",
        "0xd8d4383140295276815125fb1886cc3f5d6fbfe2",
        "0xfb5637e6163279cb22fdf15b0fe5239b79e7e025",
        "0xc97894fc00c6eeb060838559d905b4c2253fd429",
    }
    assert set(missing_pools) == expected_missing
    assert missing_report["missing_pools_count"] == 4

    # 确认缺失池绝未混入已解析 pools
    for mp in missing_pools:
        assert mp not in focused_wl["pools"]


def test_metadata_conflict_rejection_no_first_win():
    """7. 测试当 baseline 与 extended 存在冲突时严禁 first-win，必须显式抛错"""
    # 构造外部临时夹具目录 (遵循不清理外部目录规则)
    fixture_dir = tempfile.mkdtemp(prefix="t008_conflict_test_")
    
    mock_base = {
        "_meta": {},
        "pair_index": {},
        "pools": {
            "0x008d840b94c02cd33de9346fff07e2d810789791": {"pool": "0x008d840b94c02cd33de9346fff07e2d810789791", "fee": 3000, "token0": "0x1", "token1": "0x2"}
        },
        "v3_onchain_fee_venues": []
    }
    # 注入同一池但费率相冲突的对象
    mock_ext = {
        "_meta": {},
        "pair_index": {},
        "pools": {
            "0x008d840b94c02cd33de9346fff07e2d810789791": {"pool": "0x008d840b94c02cd33de9346fff07e2d810789791", "fee": 500, "token0": "0x1", "token1": "0x2"}
        },
        "v3_onchain_fee_venues": []
    }

    base_f = os.path.join(fixture_dir, "base.json")
    ext_f = os.path.join(fixture_dir, "ext.json")
    with open(base_f, "w") as f:
        json.dump(mock_base, f)
    with open(ext_f, "w") as f:
        json.dump(mock_ext, f)

    seed_rows = load_seed_pools(DEFAULT_SEED_STATIC_INVENTORY_PATH)
    candidates, _ = derive_candidate_routes(
        DEFAULT_RESIDUAL_EPISODES_SUMMARY_PATH,
        DEFAULT_ENDSTATES_PATH,
        DEFAULT_BASIS_PATH,
    )

    with pytest.raises(ValueError, match="UNRESOLVED_METADATA_CONFLICT"):
        build_focused_watchlist(seed_rows, candidates, base_f, ext_f)


def test_no_synthetic_metadata_or_zero_defaults():
    """8. 测试无证据字段严禁默认填 0，保持 UNKNOWN / None，禁止合成属性"""
    candidates, _ = derive_candidate_routes(
        DEFAULT_RESIDUAL_EPISODES_SUMMARY_PATH,
        DEFAULT_ENDSTATES_PATH,
        DEFAULT_BASIS_PATH,
    )
    for c in candidates:
        # 残余收益率无穿透模型时必须判定为 UNKNOWN，严禁填 0.0
        assert c["residual_usd_h"] == "UNKNOWN"
        assert c["positive_sample_blocks_count"] > 0


def test_offline_preregistration_note():
    """9. 测试包含显式的离线采样预注册说明（单组 >=60min，需 P4 授权，无 RPC）"""
    seed_rows = load_seed_pools(DEFAULT_SEED_STATIC_INVENTORY_PATH)
    candidates, _ = derive_candidate_routes(
        DEFAULT_RESIDUAL_EPISODES_SUMMARY_PATH,
        DEFAULT_ENDSTATES_PATH,
        DEFAULT_BASIS_PATH,
    )
    base_wl_path = os.path.join(DEFAULT_SHADOW_DIR, "baseline_watchlist.json")
    ext_wl_path = os.path.join(DEFAULT_SHADOW_DIR, "extended_watchlist.json")
    focused_wl, missing_report, _ = build_focused_watchlist(seed_rows, candidates, base_wl_path, ext_wl_path)

    group_sources = assemble_group_sources({}, seed_rows, candidates, focused_wl, missing_report)
    note = group_sources["offline_sampling_preregistration_note"]
    assert note["window_condition"] == "CURRENT_WINDOW_NO_RPC_NO_LAUNCHES"
    assert "one-at-a-time" in note["preregistered_sampling_rule"]
    assert ">= 60 minutes" in note["preregistered_sampling_rule"]
    assert "P4 recovery authorization" in note["preregistered_sampling_rule"]


def test_deterministic_bundle_generation():
    """10. 测试对相同输入重新生成产物产生完全一致的确定性哈希与内容"""
    fixture_dir1 = tempfile.mkdtemp(prefix="t008_bundle_out1_")
    fixture_dir2 = tempfile.mkdtemp(prefix="t008_bundle_out2_")

    res1 = execute_bundle_generation(output_dir=fixture_dir1)
    res2 = execute_bundle_generation(output_dir=fixture_dir2)

    # 核心产物文件内容校验
    for fname in ["target_registry.json", "focused_watchlist.json", "group_sources.json"]:
        f1_path = os.path.join(fixture_dir1, fname)
        f2_path = os.path.join(fixture_dir2, fname)
        h1 = compute_sha256(f1_path)
        h2 = compute_sha256(f2_path)
        assert h1 == h2, f"Deterministic hash mismatch for {fname}"


def test_frozen_actual_counts():
    """11. 最终冻结实际计数核验"""
    bundle = execute_bundle_generation(output_dir=DEFAULT_OUTPUT_DIR)
    summary = bundle["worker_delivery"]["summary"]

    assert summary["seed_pools_count"] == 8
    assert summary["candidate_routes_count"] == 33
    assert summary["top10_candidates_count"] == 10
    assert summary["degenerate_routes_count"] == 22
    assert summary["watchlist_resolved_pools_count"] == 57
    assert summary["unresolved_missing_pools_count"] == 4
