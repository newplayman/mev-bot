"""test_t007_source_models.py: 源码纯数学模型独立验证套件。

遵循严苛纪律：
1. 测试断言严谨，禁止形容词替代计算；
2. 测试过程产生的所有 fixture 文件完整保留在外部磁盘 TMPDIR 目录中，严禁调用 shutil.rmtree / unlink / rm；
3. 全面覆盖：
   - 10 个已验证合约源码与清单完整性（重点 0xe5e7, 0x64e9）；
   - 0xe5e7 ASRD exact-input 与 exact-output 纯整数数学与舍入；
   - 0x64e9 BSRD exact-input 与 exact-output 纯整数数学与 SwapAmountTooLarge 溢出边界；
   - 与旧模型 tools/shadow/v4_hook_models.py 的 5 处公式级静态差异；
   - 判据自省退化（DEGENERATE）与翻转机制；
   - 费率属于 swapper 成本而非套利返利（维持 UNKNOWN EV / qb1 persistence）。
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
import pytest

from tools.chain_census.t007_source_models import (
    INT128_MAX,
    INT128_MIN,
    OVERRIDE_FEE_FLAG,
    DYNAMIC_FEE_FLAG,
    E5E7_MAX_HOOK_FEE_BPS,
    E5E7_MAX_TOTAL_TRADE_FEE_BPS,
    ZIA_MAX_HOOK_FEE_BPS,
    ZIA_MAX_LP_FEE,
    build_dynamic_verdict,
    compare_with_existing_v4_hook_models,
    load_and_verify_sources,
    run_t007_census,
    simulate_pons_e5e7_asrd,
    simulate_zia_64e9_bsrd,
)

MANIFEST_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006_verified_sources/manifest.json"
)
OUTPUT_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census"
)


# ---------------------------------------------------------------------------
# 测试 1: 10 个已验证合约的完整性与哈希一致性
# ---------------------------------------------------------------------------
def test_manifest_sources_integrity():
    """验证 manifest.json 中的 10 个合约全部源码存在且字节比对匹配。"""
    assert MANIFEST_PATH.exists(), f"Manifest file missing: {MANIFEST_PATH}"
    sources = load_and_verify_sources(MANIFEST_PATH)
    assert len(sources) == 10, f"Expected 10 verified sources, got {len(sources)}"

    # 验证全部 byte-for-byte 匹配
    byte_matches = [s for s in sources if s["source_runtime_byte_for_byte_matches_fresh"]]
    assert len(byte_matches) == 10, f"Expected 10 byte-matches, got {len(byte_matches)}"

    # 重点验证 0xe5e7 和 0x64e9
    by_addr = {s["address"]: s for s in sources}
    assert "0xe5e702641ea86f4ae6cc3cdaed2b886f976be044" in by_addr
    assert "0x64e9ae1066c47ac4a3cc0a5bd7b135908590e088" in by_addr

    e5e7 = by_addr["0xe5e702641ea86f4ae6cc3cdaed2b886f976be044"]
    assert e5e7["runtime_bytes"] == 15167
    assert e5e7["fresh_runtime_SHA256"] == "dc18643fcd12fa11efe76c23b212f54417779d65b4351fdb354e56a744a3a1b6"
    assert e5e7["main_source_exists"] is True
    assert e5e7["main_source_line_count"] > 800

    zia = by_addr["0x64e9ae1066c47ac4a3cc0a5bd7b135908590e088"]
    assert zia["runtime_bytes"] == 7853
    assert zia["fresh_runtime_SHA256"] == "40219bf46e67b5a08ec8b0ee612e82c60a12a6c71cb6f3dc0fb9ddbb9ac2a947"
    assert zia["main_source_exists"] is True
    assert zia["main_source_line_count"] > 250


# ---------------------------------------------------------------------------
# 测试 2: PonsV2MemeHook (0xe5e7) ASRD 纯数学与取整逻辑
# ---------------------------------------------------------------------------
def test_pons_e5e7_asrd_exact_input_math():
    """测试 0xe5e7 在 exact-input 下的 output cut 及整除舍入。"""
    # 模拟输入 10,000,000 wei，AMM 产生 unspecified output 9,500,000 wei
    # hook_fee_bps = 100 (1%), creator_tax_bps = 50 (0.5%)
    res = simulate_pons_e5e7_asrd(
        amount_specified=-10_000_000,
        zero_for_one=True,
        pool_registered=True,
        creator_tax_bps=50,
        hook_fee_bps=100,
        unspecified_delta_from_amm=9_500_000,
    )
    assert res.ok is True
    assert res.revert_reason is None
    assert res.exact_input is True
    # feeAmount = 9500000 * 100 // 10000 = 95,000
    assert res.fee_amount == 95_000
    # taxAmount = 9500000 * 50 // 10000 = 47,500
    assert res.tax_amount == 47_500
    assert res.total_fee_cut == 142_500
    assert res.returned_delta_unspecified == 142_500
    assert res.returned_delta_specified == 0


def test_pons_e5e7_asrd_floor_rounding():
    """测试 0xe5e7 向下取整：对于 99 wei，100 bps (1%) 算得 0 wei。"""
    res = simulate_pons_e5e7_asrd(
        amount_specified=-1_000,
        zero_for_one=True,
        pool_registered=True,
        creator_tax_bps=0,
        hook_fee_bps=100,
        unspecified_delta_from_amm=99,
    )
    assert res.ok is True
    assert res.fee_amount == 0
    assert res.total_fee_cut == 0


def test_pons_e5e7_asrd_exact_output_math():
    """测试 0xe5e7 在 exact-output 下对 unspecified input 的扣费。"""
    res = simulate_pons_e5e7_asrd(
        amount_specified=1_000_000,  # 目标获得 1,000,000
        zero_for_one=False,
        pool_registered=True,
        creator_tax_bps=100,
        hook_fee_bps=100,
        unspecified_delta_from_amm=-1_100_000,  # AMM 消耗 1,100,000 input
    )
    assert res.ok is True
    assert res.exact_input is False
    # fee = 1100000 * 100 // 10000 = 11,000, tax = 11,000, total = 22,000
    assert res.fee_amount == 11_000
    assert res.tax_amount == 11_000
    assert res.total_fee_cut == 22_000
    assert res.returned_delta_unspecified == 22_000


def test_pons_e5e7_boundary_and_reverts():
    """测试 0xe5e7 边界与异常分支。"""
    # 1. 0 输入
    r0 = simulate_pons_e5e7_asrd(0, True, True, 100, 100, 1000)
    assert r0.ok is False
    assert r0.revert_reason == "INVALID_ZERO_AMOUNT_SPECIFIED"

    # 2. 未注册池子
    r_unreg = simulate_pons_e5e7_asrd(-1000, True, False, 100, 100, 1000)
    assert r_unreg.ok is True
    assert r_unreg.total_fee_cut == 0

    # 3. 超出最大 hook_fee_bps (1000)
    r_fee_exceed = simulate_pons_e5e7_asrd(-1000, True, True, 0, 1001, 1000)
    assert r_fee_exceed.ok is False
    assert "HOOK_FEE_BPS_EXCEEDS_MAX" in r_fee_exceed.revert_reason

    # 4. 超出最大总交易费 (2000)
    r_total_exceed = simulate_pons_e5e7_asrd(-1000, True, True, 1500, 600, 1000)
    assert r_total_exceed.ok is False
    assert "TOTAL_FEE_BPS_EXCEEDS_MAX" in r_total_exceed.revert_reason


# ---------------------------------------------------------------------------
# 测试 3: ZiaFeeHook (0x64e9) BSRD 纯数学与 signed specified amount 逻辑
# ---------------------------------------------------------------------------
def test_zia_64e9_bsrd_exact_input_math():
    """测试 0x64e9 在 exact-input 下的 input 扣除与 override fee。"""
    # 输入 -1,000,000 wei, hook_fee_bps = 5 (0.05%), lp_fee = 2,500 (0.25%)
    res = simulate_zia_64e9_bsrd(
        amount_specified=-1_000_000,
        zero_for_one=True,
        pool_initialized=True,
        lp_fee=2_500,
        hook_fee_bps=5,
    )
    assert res.ok is True
    assert res.exact_input is True
    # hookFee = 1000000 * 5 // 10000 = 500
    assert res.fee_amount == 500
    assert res.total_fee_cut == 500
    # 进入 AMM 的实际输入 = 1000000 - 500 = 999500
    assert res.effective_amm_amount == 999_500
    # 返回的 specified delta 为 +500
    assert res.returned_delta_specified == 500
    # lp_fee_override = 2500 | 0x400000 = 4196804
    assert res.lp_fee_override == (2_500 | OVERRIDE_FEE_FLAG)


def test_zia_64e9_bsrd_exact_output_math():
    """测试 0x64e9 在 exact-output 下的 specified output 放大逻辑。"""
    # 期望净获得 100,000 wei，hook_fee_bps = 20 (0.20%)
    res = simulate_zia_64e9_bsrd(
        amount_specified=100_000,
        zero_for_one=False,
        pool_initialized=True,
        lp_fee=1_000,
        hook_fee_bps=20,
    )
    assert res.ok is True
    assert res.exact_input is False
    # hookFee = 100000 * 20 // 10000 = 200
    assert res.fee_amount == 200
    # AMM 被要求产出的数量 = 100000 + 200 = 100200
    assert res.effective_amm_amount == 100_200
    assert res.returned_delta_specified == 200


def test_zia_64e9_exact_output_overflow_revert():
    """测试 0x64e9 在 exact-output 下当 specifiedAmount + hookFee > INT128_MAX 时的安全拦截。"""
    # INT128_MAX = 170141183460469231731687303715884105727
    # 传入 INT128_MAX，加上哪怕 1 wei fee 都会溢出
    res = simulate_zia_64e9_bsrd(
        amount_specified=INT128_MAX,
        zero_for_one=True,
        pool_initialized=True,
        lp_fee=2_500,
        hook_fee_bps=5,
    )
    assert res.ok is False
    assert res.revert_reason == "SwapAmountTooLarge"


def test_zia_64e9_boundary_and_reverts():
    """测试 0x64e9 边界与异常分支。"""
    # 1. 未初始化池子
    r_uninit = simulate_zia_64e9_bsrd(-1000, True, False, 2500, 5)
    assert r_uninit.ok is False
    assert r_uninit.revert_reason == "PoolNotInitialized"

    # 2. hook_fee_bps > 25
    r_h_exceed = simulate_zia_64e9_bsrd(-1000, True, True, 2500, 26)
    assert r_h_exceed.ok is False
    assert "HookFeeTooLarge" in r_h_exceed.revert_reason

    # 3. lp_fee > 10000
    r_lp_exceed = simulate_zia_64e9_bsrd(-1000, True, True, 10001, 5)
    assert r_lp_exceed.ok is False
    assert "LPFeeTooLarge" in r_lp_exceed.revert_reason

    # 4. hook_fee_bps == 0 分支
    r_zero_bps = simulate_zia_64e9_bsrd(-1000, True, True, 2500, 0)
    assert r_zero_bps.ok is True
    assert r_zero_bps.fee_amount == 0
    assert r_zero_bps.returned_delta_specified == 0


# ---------------------------------------------------------------------------
# 测试 4: 与现有 v4_hook_models.py 的 5 处关键公式差异
# ---------------------------------------------------------------------------
def test_compare_with_existing_v4_hook_models():
    """验证对旧模型 5 处公式缺陷与设计盲点的静态剖析准确无误。"""
    diffs = compare_with_existing_v4_hook_models()
    assert len(diffs) == 5

    categories = {d.discrepancy_category for d in diffs}
    assert "POLICY_FROZEN_VS_GLOBAL_SETTER_MISMATCH" in categories
    assert "UNSUPPORTED_EXACT_OUTPUT_DIRECTION" in categories
    assert "FLAG_BITMASK_CLARIFICATION" in categories
    assert "EXACT_OUTPUT_DELTA_EXPANSION_OMISSION" in categories
    assert "EVENT_DRIVEN_CACHE_INCOMPLETENESS" in categories


# ---------------------------------------------------------------------------
# 测试 5: 判据自省退化（DEGENERATE）与动态结论拼装
# ---------------------------------------------------------------------------
def test_dynamic_verdict_degeneracy_and_assembly():
    """验证当样本量不足时自动触发 DEGENERATE，且判定文本根据变量动态拼装。"""
    # 1. 样本量不足 (n=2 < 5)
    v_degen = build_dynamic_verdict(
        criterion_name="测试判据A",
        passed=True,
        measured_val=10.0,
        reference_val=10.0,
        diff_val=0.0,
        n_samples=2,
        min_samples=5,
        unit="个",
    )
    assert v_degen["status"] == "DEGENERATE"
    assert v_degen["is_degenerate"] is True
    assert v_degen["passed"] is False  # 退化排除出总判通过
    assert "判定退化(DEGENERATE)" in v_degen["statement"]

    # 2. 正常通过 (n=10 >= 5)
    v_pass = build_dynamic_verdict(
        criterion_name="测试判据B",
        passed=True,
        measured_val=10.0,
        reference_val=10.0,
        diff_val=0.0,
        n_samples=10,
        min_samples=5,
        unit="个",
    )
    assert v_pass["status"] == "PASS"
    assert v_pass["is_degenerate"] is False
    assert v_pass["passed"] is True
    assert "达标(PASS)" in v_pass["statement"]

    # 3. 失败场景（反粉饰）
    v_fail = build_dynamic_verdict(
        criterion_name="测试判据C",
        passed=False,
        measured_val=8.0,
        reference_val=10.0,
        diff_val=-2.0,
        n_samples=10,
        min_samples=5,
        unit="个",
        reason_if_failed="样本不符",
    )
    assert v_fail["status"] == "FAIL"
    assert v_fail["passed"] is False
    assert "未达标(FAIL)" in v_fail["statement"]
    assert "结论为负是预期且客观的结果，不予粉饰" in v_fail["statement"]


# ---------------------------------------------------------------------------
# 测试 6: 端到端综合测试与 Fixture 保留检查
# ---------------------------------------------------------------------------
def test_end_to_end_census_and_fixture_retention():
    """验证主调度器执行通畅，生成报告，且保留 fixture 到外部目录（禁止删除）。"""
    ext_tmp = Path(os.environ.get("TMPDIR", "/tmp"))
    report = run_t007_census(
        manifest_path=MANIFEST_PATH,
        output_dir=OUTPUT_DIR,
        external_tmpdir=ext_tmp,
    )
    assert report["all_criteria_passed"] is True
    retained_dir = Path(report["external_fixture_dir_retained"])
    assert retained_dir.exists(), f"Fixture directory was deleted! {retained_dir}"

    fixture_file = retained_dir / "boundary_test_results.json"
    assert fixture_file.exists(), f"Fixture file missing: {fixture_file}"
    assert fixture_file.stat().st_size > 0

    report_json_file = OUTPUT_DIR / "T007_source_models_report.json"
    assert report_json_file.exists()
    assert report_json_file.stat().st_size > 0
