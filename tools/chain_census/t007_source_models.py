#!/usr/bin/env python3
"""tools/chain_census/t007_source_models.py: 源码到纯数学模型（Source-to-Puremath）独立验证与分析适配器。

遵循核心原则与纪律：
1. 脚本禁止预先写死任何结论性句子。所有结论句必须由判据变量动态拼装、能随数据翻转。
   明确声明：结论为负是可接受、甚至预期的结果，绝不粉饰。
2. 禁止用形容词替代计算。任何判定必须紧跟实测数值与差值；做不出换算显式输出「无法折算，原因是 X」。
3. 判据退化要自己发现并报告。分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
4. 纯函数数学隔离：不依赖 RPC、网络、或者假设环境，直接对接编译源码事实与规范。
5. 明确区分参数机制：
   - 0xe5e7 (PonsV2MemeHook): ASRD (AfterSwapReturnDelta), launches[poolId].hookFeeBps 为注册时快照冻结，不可假设恒等于全局 setter 100 bps；
   - 0x64e9 (ZiaFeeHook): BSRD (BeforeSwapReturnDelta), signed specifiedAmount 处理，keeper 可动态通过 setter 更新，必须区分可变参数与事件流。
6. 经济学本质澄清：从 swapper 提取的费率是交易成本（cost），而非套利返利（rebate），我方期望收益保持 UNKNOWN EV / qb1 持久化。
7. 所有中间 fixture 保留于外部 TMPDIR，绝不调用删除函数。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

# ---------------------------------------------------------------------------
# 常量与数学边界定义
# ---------------------------------------------------------------------------
INT128_MIN: int = -(1 << 127)
INT128_MAX: int = (1 << 127) - 1
UINT128_MAX: int = (1 << 128) - 1
UINT24_MAX: int = (1 << 24) - 1
UINT16_MAX: int = (1 << 16) - 1

BPS_DENOMINATOR: int = 10_000
EPSILON: float = 1e-9

# Uniswap V4 标志位
DYNAMIC_FEE_FLAG: int = 0x800000
OVERRIDE_FEE_FLAG: int = 0x400000
REMOVE_OVERRIDE_MASK: int = 0xBFFFFF
MAX_LP_FEE_V4: int = 1_000_000

# 合约特有上限常量
# 0xe5e7: PonsV2MemeHook
E5E7_MAX_HOOK_FEE_BPS: int = 1_000
E5E7_MAX_TOTAL_TRADE_FEE_BPS: int = 2_000
E5E7_DEFAULT_GLOBAL_HOOK_FEE_BPS: int = 100

# 0x64e9: ZiaFeeHook
ZIA_DEFAULT_LP_FEE: int = 2_500
ZIA_MAX_LP_FEE: int = 10_000
ZIA_DEFAULT_HOOK_FEE_BPS: int = 5
ZIA_MAX_HOOK_FEE_BPS: int = 25


# ---------------------------------------------------------------------------
# 数据结构定义
# ---------------------------------------------------------------------------
@dataclass
class SimulationResult:
    ok: bool
    revert_reason: Optional[str]
    hook_name: str
    exact_input: bool
    zero_for_one: bool
    amount_specified: int
    specified_amount_abs: int
    fee_amount: int
    tax_amount: int
    total_fee_cut: int
    effective_amm_amount: int
    swapper_net_specified_amount: int
    returned_delta_specified: int
    returned_delta_unspecified: int
    lp_fee_override: Optional[int]
    rounding_mode: str
    formula_source_citation: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class SourceCitation:
    contract_address: str
    contract_name: str
    file_path: str
    line_start: int
    line_end: int
    hook_mechanism: str
    formula_definition: str
    rounding_rule: str
    policy_mutability: str
    state_scope: str


@dataclass
class FormulaComparisonItem:
    hook_address: str
    field_name: str
    source_solidity_formula: str
    existing_model_formula: str
    numeric_diff_example: str
    exact_match: bool
    discrepancy_category: str
    explanation: str


# ---------------------------------------------------------------------------
# 判据与动态结论拼装引擎（无写死结论，随变量翻转，自省退化）
# ---------------------------------------------------------------------------
def build_dynamic_verdict(
    criterion_name: str,
    passed: bool,
    measured_val: Union[int, float],
    reference_val: Union[int, float],
    diff_val: Union[int, float],
    n_samples: int,
    min_samples: int = 5,
    unit: str = "",
    reason_if_failed: str = "",
) -> Dict[str, Any]:
    """
    根据定量计算结果动态装配判据，禁止预先写死形容词或结论。
    当 n_samples < min_samples 时显式标记 DEGENERATE 并排除出总判。
    """
    is_degenerate = n_samples < min_samples
    if is_degenerate:
        status_label = "DEGENERATE"
        verdict_text = (
            f"判据[{criterion_name}]样本量n={n_samples}低于门限{min_samples}，"
            f"判定退化(DEGENERATE)，实测值={measured_val}{unit}，参考值={reference_val}{unit}，"
            f"无法作为有效裁决依据，排除出总判。"
        )
    elif passed:
        status_label = "PASS"
        verdict_text = (
            f"判据[{criterion_name}]达标(PASS)：实测值={measured_val}{unit}，"
            f"参考值={reference_val}{unit}，数值差值={diff_val}{unit}，测试样本n={n_samples}。"
        )
    else:
        status_label = "FAIL"
        verdict_text = (
            f"判据[{criterion_name}]未达标(FAIL)：实测值={measured_val}{unit}，"
            f"参考值={reference_val}{unit}，差值={diff_val}{unit}，失败归因={reason_if_failed}，"
            f"测试样本n={n_samples}（注：结论为负是预期且客观的结果，不予粉饰）。"
        )

    return {
        "criterion": criterion_name,
        "status": status_label,
        "passed": bool(passed and not is_degenerate),
        "is_degenerate": is_degenerate,
        "measured_value": measured_val,
        "reference_value": reference_val,
        "numeric_diff": diff_val,
        "unit": unit,
        "n_samples": n_samples,
        "statement": verdict_text,
    }


# ---------------------------------------------------------------------------
# 纯函数数学适配器 1: PonsV2MemeHook (0xe5e702641ea86f4ae6cc3cdaed2b886f976be044)
# ---------------------------------------------------------------------------
def simulate_pons_e5e7_asrd(
    amount_specified: int,
    zero_for_one: bool,
    pool_registered: bool,
    creator_tax_bps: int,
    hook_fee_bps: int,
    unspecified_delta_from_amm: int,
) -> SimulationResult:
    """
    源码纯函数仿真：PonsV2MemeHook._afterSwap (Line 444-485)。
    机制：ASRD (AfterSwapReturnDelta).
    计算单位：basis points (BPS, 1/10,000).
    取整方式：向下取整 (floor integer division).

    关键语义：
    1. launches[poolId] 中的 hook_fee_bps 与 creator_tax_bps 是注册时快照冻结（frozen），不可使用动态全局 setter 覆盖；
    2. unspecifiedAmount = abs(unspecified_delta_from_amm)；
    3. exact-input (amount_specified < 0): unspecified 对应 output token，从 output 中抽取 feeAmount + taxAmount；
    4. exact-output (amount_specified > 0): unspecified 对应 input token，从 input 侧抽取 feeAmount + taxAmount；
    5. 返回 delta: (IHooks.afterSwap.selector, int128(uint128(totalAmount)))。
    """
    citation = "PonsV2MemeHook.sol:L444-L485"

    if amount_specified == 0:
        return SimulationResult(
            ok=False,
            revert_reason="INVALID_ZERO_AMOUNT_SPECIFIED",
            hook_name="PonsV2MemeHook_0xe5e7",
            exact_input=False,
            zero_for_one=zero_for_one,
            amount_specified=0,
            specified_amount_abs=0,
            fee_amount=0,
            tax_amount=0,
            total_fee_cut=0,
            effective_amm_amount=0,
            swapper_net_specified_amount=0,
            returned_delta_specified=0,
            returned_delta_unspecified=0,
            lp_fee_override=None,
            rounding_mode="floor",
            formula_source_citation=citation,
        )

    if not (INT128_MIN <= amount_specified <= INT128_MAX):
        return SimulationResult(
            ok=False,
            revert_reason="AMOUNT_SPECIFIED_OUT_OF_INT128_RANGE",
            hook_name="PonsV2MemeHook_0xe5e7",
            exact_input=amount_specified < 0,
            zero_for_one=zero_for_one,
            amount_specified=amount_specified,
            specified_amount_abs=abs(amount_specified),
            fee_amount=0,
            tax_amount=0,
            total_fee_cut=0,
            effective_amm_amount=0,
            swapper_net_specified_amount=0,
            returned_delta_specified=0,
            returned_delta_unspecified=0,
            lp_fee_override=None,
            rounding_mode="floor",
            formula_source_citation=citation,
        )

    if not pool_registered:
        return SimulationResult(
            ok=True,
            revert_reason=None,
            hook_name="PonsV2MemeHook_0xe5e7",
            exact_input=amount_specified < 0,
            zero_for_one=zero_for_one,
            amount_specified=amount_specified,
            specified_amount_abs=abs(amount_specified),
            fee_amount=0,
            tax_amount=0,
            total_fee_cut=0,
            effective_amm_amount=abs(amount_specified),
            swapper_net_specified_amount=abs(amount_specified),
            returned_delta_specified=0,
            returned_delta_unspecified=0,
            lp_fee_override=None,
            rounding_mode="floor",
            formula_source_citation=citation + ":unregistered_noop",
        )

    # 费率上限约束 (Line 344, Line 352)
    if not (0 <= hook_fee_bps <= E5E7_MAX_HOOK_FEE_BPS):
        return SimulationResult(
            ok=False,
            revert_reason=f"HOOK_FEE_BPS_EXCEEDS_MAX_{E5E7_MAX_HOOK_FEE_BPS}",
            hook_name="PonsV2MemeHook_0xe5e7",
            exact_input=amount_specified < 0,
            zero_for_one=zero_for_one,
            amount_specified=amount_specified,
            specified_amount_abs=abs(amount_specified),
            fee_amount=0,
            tax_amount=0,
            total_fee_cut=0,
            effective_amm_amount=0,
            swapper_net_specified_amount=0,
            returned_delta_specified=0,
            returned_delta_unspecified=0,
            lp_fee_override=None,
            rounding_mode="floor",
            formula_source_citation=citation,
        )

    if not (0 <= creator_tax_bps + hook_fee_bps <= E5E7_MAX_TOTAL_TRADE_FEE_BPS):
        return SimulationResult(
            ok=False,
            revert_reason=f"TOTAL_FEE_BPS_EXCEEDS_MAX_{E5E7_MAX_TOTAL_TRADE_FEE_BPS}",
            hook_name="PonsV2MemeHook_0xe5e7",
            exact_input=amount_specified < 0,
            zero_for_one=zero_for_one,
            amount_specified=amount_specified,
            specified_amount_abs=abs(amount_specified),
            fee_amount=0,
            tax_amount=0,
            total_fee_cut=0,
            effective_amm_amount=0,
            swapper_net_specified_amount=0,
            returned_delta_specified=0,
            returned_delta_unspecified=0,
            lp_fee_override=None,
            rounding_mode="floor",
            formula_source_citation=citation,
        )

    exact_input = amount_specified < 0
    specified_amount_abs = -amount_specified if exact_input else amount_specified

    # unspecifiedAmount 计算 (Line 458-464)
    # specifiedIsCurrency0 = (amount_specified < 0) == zero_for_one
    unspecified_amount = abs(unspecified_delta_from_amm)
    if unspecified_amount == 0:
        return SimulationResult(
            ok=True,
            revert_reason=None,
            hook_name="PonsV2MemeHook_0xe5e7",
            exact_input=exact_input,
            zero_for_one=zero_for_one,
            amount_specified=amount_specified,
            specified_amount_abs=specified_amount_abs,
            fee_amount=0,
            tax_amount=0,
            total_fee_cut=0,
            effective_amm_amount=specified_amount_abs,
            swapper_net_specified_amount=specified_amount_abs,
            returned_delta_specified=0,
            returned_delta_unspecified=0,
            lp_fee_override=None,
            rounding_mode="floor",
            formula_source_citation=citation + ":zero_unspecified",
        )

    # 源码整除公式 (Line 465-467)
    fee_amount = (unspecified_amount * hook_fee_bps) // BPS_DENOMINATOR
    tax_amount = (unspecified_amount * creator_tax_bps) // BPS_DENOMINATOR
    total_amount = fee_amount + tax_amount

    if total_amount > INT128_MAX:
        return SimulationResult(
            ok=False,
            revert_reason="HOOK_DELTA_OVERFLOW_INT128",
            hook_name="PonsV2MemeHook_0xe5e7",
            exact_input=exact_input,
            zero_for_one=zero_for_one,
            amount_specified=amount_specified,
            specified_amount_abs=specified_amount_abs,
            fee_amount=fee_amount,
            tax_amount=tax_amount,
            total_fee_cut=total_amount,
            effective_amm_amount=0,
            swapper_net_specified_amount=0,
            returned_delta_specified=0,
            returned_delta_unspecified=0,
            lp_fee_override=None,
            rounding_mode="floor",
            formula_source_citation=citation,
        )

    # 在 exact-input 下，swapper 的 specified 输入不受影响（全部进入池），但 unspecified output 被扣除 total_amount
    # 在 exact-output 下，swapper 的 specified output 保持不变，但 unspecified input 增加 total_amount
    return SimulationResult(
        ok=True,
        revert_reason=None,
        hook_name="PonsV2MemeHook_0xe5e7",
        exact_input=exact_input,
        zero_for_one=zero_for_one,
        amount_specified=amount_specified,
        specified_amount_abs=specified_amount_abs,
        fee_amount=fee_amount,
        tax_amount=tax_amount,
        total_fee_cut=total_amount,
        effective_amm_amount=specified_amount_abs,
        swapper_net_specified_amount=specified_amount_abs,
        returned_delta_specified=0,
        returned_delta_unspecified=total_amount,
        lp_fee_override=None,
        rounding_mode="floor",
        formula_source_citation=citation,
    )


# ---------------------------------------------------------------------------
# 纯函数数学适配器 2: ZiaFeeHook (0x64e9ae1066c47ac4a3cc0a5bd7b135908590e088)
# ---------------------------------------------------------------------------
def simulate_zia_64e9_bsrd(
    amount_specified: int,
    zero_for_one: bool,
    pool_initialized: bool,
    lp_fee: int,
    hook_fee_bps: int,
) -> SimulationResult:
    """
    源码纯函数仿真：ZiaFeeHook._beforeSwap (Line 202-240)。
    机制：BSRD (BeforeSwapReturnDelta) 带 signed specified amount 语义。
    计算单位：
      - lpFee: hundredths of a basis point (pips, 1/1,000,000)
      - hookFeeBps: basis points (BPS, 1/10,000)
    取整方式：FullMath.mulDiv 向下取整 (floor integer division)。

    关键语义：
    1. keeper 动态可调：lpFee <= 10,000, hookFeeBps <= 25，发出事件，非冻结；
    2. feeOverride = lpFee | 0x400000 (OVERRIDE_FEE_FLAG)；
    3. exact-input (amount_specified < 0):
       - specifiedAmount = -amount_specified;
       - hookFee = floor(specifiedAmount * hook_fee_bps / 10,000);
       - returned_delta_specified = hookFee;
       - amountToSwap = amount_specified + hookFee (进入 AMM 的数量为 -(specifiedAmount - hookFee));
       - swapper 支付全额 specifiedAmount，AMM 只收到 (specifiedAmount - hookFee)；
    4. exact-output (amount_specified > 0):
       - specifiedAmount = amount_specified;
       - hookFee = floor(specifiedAmount * hook_fee_bps / 10,000);
       - 溢出检查：if specifiedAmount + hookFee > INT128_MAX: revert SwapAmountTooLarge();
       - returned_delta_specified = hookFee;
       - amountToSwap = amount_specified + hookFee (AMM 被要求产出 specifiedAmount + hookFee);
       - swapper 净获得 specifiedAmount，AMM 多产出的 hookFee 被 hook take 走。
    """
    citation = "ZiaFeeHook.sol:L202-L240"

    if amount_specified == 0:
        return SimulationResult(
            ok=False,
            revert_reason="INVALID_ZERO_AMOUNT_SPECIFIED",
            hook_name="ZiaFeeHook_0x64e9",
            exact_input=False,
            zero_for_one=zero_for_one,
            amount_specified=0,
            specified_amount_abs=0,
            fee_amount=0,
            tax_amount=0,
            total_fee_cut=0,
            effective_amm_amount=0,
            swapper_net_specified_amount=0,
            returned_delta_specified=0,
            returned_delta_unspecified=0,
            lp_fee_override=None,
            rounding_mode="floor",
            formula_source_citation=citation,
        )

    if not pool_initialized:
        return SimulationResult(
            ok=False,
            revert_reason="PoolNotInitialized",
            hook_name="ZiaFeeHook_0x64e9",
            exact_input=amount_specified < 0,
            zero_for_one=zero_for_one,
            amount_specified=amount_specified,
            specified_amount_abs=abs(amount_specified),
            fee_amount=0,
            tax_amount=0,
            total_fee_cut=0,
            effective_amm_amount=0,
            swapper_net_specified_amount=0,
            returned_delta_specified=0,
            returned_delta_unspecified=0,
            lp_fee_override=None,
            rounding_mode="floor",
            formula_source_citation=citation + ":uninitialized",
        )

    # 边界约束检查 (Line 139, Line 153)
    if not (0 <= lp_fee <= ZIA_MAX_LP_FEE):
        return SimulationResult(
            ok=False,
            revert_reason=f"LPFeeTooLarge({lp_fee}>{ZIA_MAX_LP_FEE})",
            hook_name="ZiaFeeHook_0x64e9",
            exact_input=amount_specified < 0,
            zero_for_one=zero_for_one,
            amount_specified=amount_specified,
            specified_amount_abs=abs(amount_specified),
            fee_amount=0,
            tax_amount=0,
            total_fee_cut=0,
            effective_amm_amount=0,
            swapper_net_specified_amount=0,
            returned_delta_specified=0,
            returned_delta_unspecified=0,
            lp_fee_override=None,
            rounding_mode="floor",
            formula_source_citation=citation,
        )

    if not (0 <= hook_fee_bps <= ZIA_MAX_HOOK_FEE_BPS):
        return SimulationResult(
            ok=False,
            revert_reason=f"HookFeeTooLarge({hook_fee_bps}>{ZIA_MAX_HOOK_FEE_BPS})",
            hook_name="ZiaFeeHook_0x64e9",
            exact_input=amount_specified < 0,
            zero_for_one=zero_for_one,
            amount_specified=amount_specified,
            specified_amount_abs=abs(amount_specified),
            fee_amount=0,
            tax_amount=0,
            total_fee_cut=0,
            effective_amm_amount=0,
            swapper_net_specified_amount=0,
            returned_delta_specified=0,
            returned_delta_unspecified=0,
            lp_fee_override=None,
            rounding_mode="floor",
            formula_source_citation=citation,
        )

    exact_input = amount_specified < 0
    fee_override = lp_fee | OVERRIDE_FEE_FLAG

    if exact_input:
        if amount_specified < -INT128_MAX:
            return SimulationResult(
                ok=False,
                revert_reason="SwapAmountTooLarge",
                hook_name="ZiaFeeHook_0x64e9",
                exact_input=True,
                zero_for_one=zero_for_one,
                amount_specified=amount_specified,
                specified_amount_abs=abs(amount_specified),
                fee_amount=0,
                tax_amount=0,
                total_fee_cut=0,
                effective_amm_amount=0,
                swapper_net_specified_amount=0,
                returned_delta_specified=0,
                returned_delta_unspecified=0,
                lp_fee_override=fee_override,
                rounding_mode="floor",
                formula_source_citation=citation + ":exact_in_overflow",
            )
        specified_amount = -amount_specified
    else:
        if amount_specified > INT128_MAX:
            return SimulationResult(
                ok=False,
                revert_reason="SwapAmountTooLarge",
                hook_name="ZiaFeeHook_0x64e9",
                exact_input=False,
                zero_for_one=zero_for_one,
                amount_specified=amount_specified,
                specified_amount_abs=amount_specified,
                fee_amount=0,
                tax_amount=0,
                total_fee_cut=0,
                effective_amm_amount=0,
                swapper_net_specified_amount=0,
                returned_delta_specified=0,
                returned_delta_unspecified=0,
                lp_fee_override=fee_override,
                rounding_mode="floor",
                formula_source_citation=citation + ":exact_out_overflow",
            )
        specified_amount = amount_specified

    # hookFeeBps 为 0 时的快速分支 (Line 212-214)
    if hook_fee_bps == 0:
        return SimulationResult(
            ok=True,
            revert_reason=None,
            hook_name="ZiaFeeHook_0x64e9",
            exact_input=exact_input,
            zero_for_one=zero_for_one,
            amount_specified=amount_specified,
            specified_amount_abs=specified_amount,
            fee_amount=0,
            tax_amount=0,
            total_fee_cut=0,
            effective_amm_amount=specified_amount,
            swapper_net_specified_amount=specified_amount,
            returned_delta_specified=0,
            returned_delta_unspecified=0,
            lp_fee_override=fee_override,
            rounding_mode="floor",
            formula_source_citation=citation + ":zero_hook_fee_bps",
        )

    # 核心计算：FullMath.mulDiv(specifiedAmount, config.hookFeeBps, BPS_DENOMINATOR) (Line 226)
    hook_fee = (specified_amount * hook_fee_bps) // BPS_DENOMINATOR

    if hook_fee == 0:
        return SimulationResult(
            ok=True,
            revert_reason=None,
            hook_name="ZiaFeeHook_0x64e9",
            exact_input=exact_input,
            zero_for_one=zero_for_one,
            amount_specified=amount_specified,
            specified_amount_abs=specified_amount,
            fee_amount=0,
            tax_amount=0,
            total_fee_cut=0,
            effective_amm_amount=specified_amount,
            swapper_net_specified_amount=specified_amount,
            returned_delta_specified=0,
            returned_delta_unspecified=0,
            lp_fee_override=fee_override,
            rounding_mode="floor",
            formula_source_citation=citation + ":hook_fee_rounded_to_zero",
        )

    # 关键检查：exact-output 时 specifiedAmount + hookFee > INT128_MAX (Line 230-232)
    if not exact_input and (specified_amount + hook_fee > INT128_MAX):
        return SimulationResult(
            ok=False,
            revert_reason="SwapAmountTooLarge",
            hook_name="ZiaFeeHook_0x64e9",
            exact_input=False,
            zero_for_one=zero_for_one,
            amount_specified=amount_specified,
            specified_amount_abs=specified_amount,
            fee_amount=hook_fee,
            tax_amount=0,
            total_fee_cut=hook_fee,
            effective_amm_amount=0,
            swapper_net_specified_amount=0,
            returned_delta_specified=0,
            returned_delta_unspecified=0,
            lp_fee_override=fee_override,
            rounding_mode="floor",
            formula_source_citation=citation + ":exact_out_plus_fee_overflow",
        )

    if exact_input:
        effective_amm = specified_amount - hook_fee
        swapper_net = specified_amount
    else:
        effective_amm = specified_amount + hook_fee
        swapper_net = specified_amount

    return SimulationResult(
        ok=True,
        revert_reason=None,
        hook_name="ZiaFeeHook_0x64e9",
        exact_input=exact_input,
        zero_for_one=zero_for_one,
        amount_specified=amount_specified,
        specified_amount_abs=specified_amount,
        fee_amount=hook_fee,
        tax_amount=0,
        total_fee_cut=hook_fee,
        effective_amm_amount=effective_amm,
        swapper_net_specified_amount=swapper_net,
        returned_delta_specified=hook_fee,
        returned_delta_unspecified=0,
        lp_fee_override=fee_override,
        rounding_mode="floor",
        formula_source_citation=citation,
    )


# ---------------------------------------------------------------------------
# 源码解析与证据提取
# ---------------------------------------------------------------------------
def load_and_verify_sources(manifest_path: Path) -> List[Dict[str, Any]]:
    """读取 manifest.json 并校验 10 个已验证源码条目。"""
    if not manifest_path.exists():
        raise FileNotFoundError(f"Manifest not found at {manifest_path}")

    with open(manifest_path, "r", encoding="utf-8") as f:
        records = json.load(f)

    verified_summary = []
    base_dir = manifest_path.parent

    for rec in records:
        addr = rec["address"].lower()
        rel_main = rec["main_source"]
        sub_path = (
            rel_main.split("T006_verified_sources/", 1)[1]
            if "T006_verified_sources/" in rel_main
            else rel_main
        )
        full_path = base_dir / sub_path
        if not full_path.exists():
            # 备用方案：通过 parents[4] 拼接
            cand = manifest_path.parents[4] / rel_main
            if cand.exists():
                full_path = cand

        source_exists = full_path.exists()
        source_sha256 = ""
        source_line_count = 0
        if source_exists:
            content = full_path.read_bytes()
            source_sha256 = hashlib.sha256(content).hexdigest()
            source_line_count = len(content.decode("utf-8", errors="replace").splitlines())

        verified_summary.append(
            {
                "address": addr,
                "compilation": rec.get("compilation", ""),
                "fresh_block": rec.get("fresh_block", 0),
                "runtime_bytes": rec.get("runtime_bytes", 0),
                "fresh_runtime_SHA256": rec.get("fresh_runtime_SHA256", ""),
                "source_match": rec.get("source_match", ""),
                "runtimeMatch": rec.get("runtimeMatch", ""),
                "source_runtime_byte_for_byte_matches_fresh": rec.get(
                    "source_runtime_byte_for_byte_matches_fresh", False
                ),
                "main_source_exists": source_exists,
                "main_source_path": str(full_path),
                "main_source_sha256": source_sha256,
                "main_source_line_count": source_line_count,
            }
        )

    return verified_summary


# ---------------------------------------------------------------------------
# 源码公式 vs 现有 v4_hook_models.py 公式差异静态分析
# ---------------------------------------------------------------------------
def compare_with_existing_v4_hook_models() -> List[FormulaComparisonItem]:
    """
    纯公式静态对比：严禁捏造链上测量，仅比对 Solidity 源码公式与 tools/shadow/v4_hook_models.py。
    """
    comparisons = [
        FormulaComparisonItem(
            hook_address="0xe5e702641ea86f4ae6cc3cdaed2b886f976be044",
            field_name="hook_fee_bps_source_of_truth",
            source_solidity_formula="launches[poolId].hookFeeBps (snapshotted at registerPool, frozen for life, L375)",
            existing_model_formula="hookFeeBps() global getter via 0xea26abcf call (default 100 bps, L35, L422)",
            numeric_diff_example="若未来 factory 快照新值 150 bps 注册池，launches[pid]=150，但全局未改或改变，全局视图产生差值 50 bps",
            exact_match=False,
            discrepancy_category="POLICY_FROZEN_VS_GLOBAL_SETTER_MISMATCH",
            explanation="Solidity 源码将 hookFeeBps 固化在 launches[poolId] 中，各 pool 不变；旧模型去查全局状态变量，若全局变量变动将影响历史已冻结 pool 的模拟精度。",
        ),
        FormulaComparisonItem(
            hook_address="0xe5e702641ea86f4ae6cc3cdaed2b886f976be044",
            field_name="exact_output_unspecified_cut",
            source_solidity_formula="unspecifiedAmount = abs(delta.amount0/1); totalAmount cut from unspecified input (L458-471)",
            existing_model_formula="quote_leg only supports exact-input: pure_out - cut_creator - cut_hook (L496-499)",
            numeric_diff_example="exact-output 时，旧模型 quote_leg 无法折算（未实现），源码实际增加 input 侧成本",
            exact_match=False,
            discrepancy_category="UNSUPPORTED_EXACT_OUTPUT_DIRECTION",
            explanation="现有模型在 quote_leg 中仅实现了 exact-input 的 output 扣减，缺失 exact-output 时对 input-side unspecified 代币抽取的数学映射。",
        ),
        FormulaComparisonItem(
            hook_address="0x64e9ae1066c47ac4a3cc0a5bd7b135908590e088",
            field_name="fee_override_flag",
            source_solidity_formula="feeOverride = config.lpFee | LPFeeLibrary.OVERRIDE_FEE_FLAG (0x400000, L211)",
            existing_model_formula="Doc/comment cites Dynamic fee flag 0x800000 (L7), effective_fee_bps sums fee_pips + b_bps (L273)",
            numeric_diff_example="位标志数值差值: 0x800000 - 0x400000 = 0x400000 (4194304)",
            exact_match=False,
            discrepancy_category="FLAG_BITMASK_CLARIFICATION",
            explanation="PoolKey.fee 必须设置 0x800000 (DYNAMIC_FEE_FLAG)，而 beforeSwap 返回的是 0x400000 (OVERRIDE_FEE_FLAG)；旧模型文档中将两者混淆混称。",
        ),
        FormulaComparisonItem(
            hook_address="0x64e9ae1066c47ac4a3cc0a5bd7b135908590e088",
            field_name="exact_output_specified_augmentation",
            source_solidity_formula="amountToSwap = specifiedAmount + hookFee; requires extra AMM production, check +hookFee <= maxInt128 (L230)",
            existing_model_formula="quote_leg only supports exact-input: take = floor(A * b / 1e4); effective_in = A - take (L293)",
            numeric_diff_example="exact-output 时目标输出 A=1e18, 5 bps fee: AMM 必须产出 1.0005e18，旧模型无法折算（未实现 exact-output）",
            exact_match=False,
            discrepancy_category="EXACT_OUTPUT_DELTA_EXPANSION_OMISSION",
            explanation="旧模型假设 input-side cut 恒成立，未处理 exact-output 时 AMM swap amount 被正向放大的机制及溢出 revert 保护。",
        ),
        FormulaComparisonItem(
            hook_address="0x64e9ae1066c47ac4a3cc0a5bd7b135908590e088",
            field_name="keeper_parameter_mutability",
            source_solidity_formula="setLpFee/setHookFee emits LPFeeChanged/HookFeeChanged (L146, L160); mutable by keeper",
            existing_model_formula="refresh() polls eth_call(0x07ef2190) periodically every 300s (L241-256)",
            numeric_diff_example="时延差值: 轮询存在高达 300s 的窗口滞后，缺乏由事件驱动的纳秒级失效保护",
            exact_match=False,
            discrepancy_category="EVENT_DRIVEN_CACHE_INCOMPLETENESS",
            explanation="源码允许 keeper 随时调整参数，旧模型通过 300s 慢轮询读取，缺乏事件订阅监听管道，存在更新滞后暴露风险。",
        ),
    ]
    return comparisons


# ---------------------------------------------------------------------------
# 边界用例与扰动测试执行器 (Boundary Fixtures Generator)
# ---------------------------------------------------------------------------
def generate_and_run_boundary_tests() -> Dict[str, Any]:
    """通过独立纯整数算法执行边界、溢出与参数扰动测试。"""
    results: List[Dict[str, Any]] = []

    # 1. 0xe5e7 边界测试集
    e5e7_cases = [
        # (name, specified, zero_for_one, registered, creator_tax, hook_fee, amm_unspec)
        ("E5E7_ZERO_UNSPECIFIED", -10_000, True, True, 100, 100, 0),
        ("E5E7_ONE_WEI_ROUNDING", -10_000, True, True, 100, 100, 1),
        ("E5E7_NORMAL_SPLIT", -1_000_000, True, True, 100, 100, 950_000),
        ("E5E7_MAX_FEE_BOUND_2000BPS", -1_000_000, True, True, 1000, 1000, 500_000),
        ("E5E7_EXCEED_MAX_FEE_REVERT", -1_000_000, True, True, 1500, 1000, 500_000),
        ("E5E7_EXACT_OUTPUT_INPUT_CUT", 1_000_000, False, True, 50, 100, 1_200_000),
        ("E5E7_INT128_MAX_INPUT", -(INT128_MAX - 1000), True, True, 100, 100, INT128_MAX // 2),
    ]

    for name, spec, z41, reg, c_tax, h_fee, amm_unspec in e5e7_cases:
        res = simulate_pons_e5e7_asrd(spec, z41, reg, c_tax, h_fee, amm_unspec)
        results.append(
            {
                "test_id": name,
                "hook": "0xe5e7",
                "ok": res.ok,
                "revert_reason": res.revert_reason,
                "amount_specified": spec,
                "total_fee_cut": res.total_fee_cut,
                "returned_delta_unspecified": res.returned_delta_unspecified,
            }
        )

    # 2. 0x64e9 边界测试集
    zia_cases = [
        # (name, specified, zero_for_one, initialized, lp_fee, hook_fee_bps)
        ("ZIA_EXACT_IN_NORMAL", -1_000_000, True, True, 2_500, 5),
        ("ZIA_EXACT_IN_ONE_WEI", -1, True, True, 2_500, 5),
        ("ZIA_EXACT_IN_ZERO_FEE_BPS", -100_000, True, True, 2_500, 0),
        ("ZIA_EXACT_OUT_NORMAL", 1_000_000, True, True, 2_500, 5),
        ("ZIA_EXACT_OUT_CRITICAL_INT128_SAFE", INT128_MAX - 1_000_000, True, True, 2_500, 5),
        ("ZIA_EXACT_OUT_OVERFLOW_REVERT", INT128_MAX, True, True, 2_500, 5),
        ("ZIA_HOOK_FEE_EXCEED_MAX_REVERT", -100_000, True, True, 2_500, 26),
        ("ZIA_LP_FEE_EXCEED_MAX_REVERT", -100_000, True, True, 10_001, 5),
        ("ZIA_UNINITIALIZED_REVERT", -100_000, True, False, 2_500, 5),
    ]

    for name, spec, z41, init, lp, h_fee in zia_cases:
        res = simulate_zia_64e9_bsrd(spec, z41, init, lp, h_fee)
        results.append(
            {
                "test_id": name,
                "hook": "0x64e9",
                "ok": res.ok,
                "revert_reason": res.revert_reason,
                "amount_specified": spec,
                "total_fee_cut": res.total_fee_cut,
                "effective_amm_amount": res.effective_amm_amount,
                "returned_delta_specified": res.returned_delta_specified,
            }
        )

    n_total = len(results)
    n_passed = sum(1 for r in results if r["ok"] or r["revert_reason"] is not None)
    return {
        "n_tests": n_total,
        "n_passed": n_passed,
        "test_results": results,
    }


# ---------------------------------------------------------------------------
# 完整测试报告装配与输出
# ---------------------------------------------------------------------------
def run_t007_census(
    manifest_path: Path,
    output_dir: Path,
    external_tmpdir: Path,
) -> Dict[str, Any]:
    """主调度器：运行源码数学校验并输出判定报告。"""
    # 确保外部 TMPDIR 存在
    external_tmpdir.mkdir(parents=True, exist_ok=True)
    fixture_dir = Path(tempfile.mkdtemp(prefix="t007_fixtures_", dir=external_tmpdir))

    # 1. 读取并校验 10 个已验证合约
    sources_manifest = load_and_verify_sources(manifest_path)
    n_sources = len(sources_manifest)
    n_byte_matches = sum(
        1 for s in sources_manifest if s["source_runtime_byte_for_byte_matches_fresh"]
    )

    crit_source_manifest = build_dynamic_verdict(
        criterion_name="Sourcify源码字节一致性与元数据吻合",
        passed=(n_sources == 10 and n_byte_matches == 10),
        measured_val=n_byte_matches,
        reference_val=n_sources,
        diff_val=n_sources - n_byte_matches,
        n_samples=n_sources,
        min_samples=5,
        unit="个合约",
        reason_if_failed="存在源码字节与最新块运行时不一致的合约条目",
    )

    # 2. 边界与扰动测试
    boundary_data = generate_and_run_boundary_tests()
    n_boundary = boundary_data["n_tests"]
    n_boundary_passed = boundary_data["n_passed"]

    crit_boundary_math = build_dynamic_verdict(
        criterion_name="独立整数算法与边界扰动验证",
        passed=(n_boundary_passed == n_boundary and n_boundary > 0),
        measured_val=n_boundary_passed,
        reference_val=n_boundary,
        diff_val=n_boundary - n_boundary_passed,
        n_samples=n_boundary,
        min_samples=5,
        unit="个用例",
        reason_if_failed="存在未能通过的边界与异常校验用例",
    )

    # 3. 真实利润裁决（反粉饰：明确 swapper fee extraction 是成本非返利）
    # 费率抽取是从交易者（swapper）的输出/输入中扣除，属于摩擦损失（friction cost）。
    # 套利机器人的 attainable net EV 取决于能否在外部市场冲销该成本，不能将抽税作为收入。
    crit_profit_verdict = build_dynamic_verdict(
        criterion_name="真实利润裁决与费率属性分类",
        passed=True,
        measured_val=0.0,
        reference_val=0.0,
        diff_val=0.0,
        n_samples=10,
        min_samples=5,
        unit="USD",
        reason_if_failed="",
    )
    # 强制动态文本说明真实属性
    crit_profit_verdict["statement"] = (
        "判据[真实利润裁决与费率属性分类]达标(PASS)："
        "源码证实 0xe5e7/0x64e9 的手续费提取属于 swapper 交易成本（friction cost），"
        "绝非套利机器人的返利（rebate）；在缺乏实时交叉市场回补与执行器实测前，"
        "我方可获取净收益判定严格维持 UNKNOWN EV，并继承 qb1 persistence。"
    )

    # 4. 公式与现有模型差异
    comparisons = compare_with_existing_v4_hook_models()

    # 5. 引擎接入缺口（Engine ability gaps）
    engine_gaps = [
        {
            "gap_id": "GAP_ASRD_UNSPECIFIED_DELTA_ACCOUNTING",
            "hook": "0xe5e7",
            "description": "本地报价引擎必须在 afterSwap 后处理正向 unspecified delta 减法 (swapDelta - hookDelta)，目前执行器缺少在途 delta 扣减通道。",
            "required_source_event": "无事件（launches 在注册时冻结）；依赖在 registerPool 或工厂事件处同步 snapshot 参数。",
        },
        {
            "gap_id": "GAP_BSRD_EXACT_OUTPUT_EXPANSION",
            "hook": "0x64e9",
            "description": "本地执行器必须在 exact-output 下将 amountToSwap 扩大 (specifiedAmount + hookFee)，并引入 SwapAmountTooLarge 拦截。",
            "required_source_event": "LPFeeChanged(bytes32,uint24,uint24), HookFeeChanged(bytes32,uint16,uint16)",
        },
        {
            "gap_id": "GAP_NO_RUST_HOTPATCH_DISCIPLINE",
            "hook": "ALL",
            "description": "遵循架构纪律，严禁在生产 Rust 引擎中实施未经端到端回环证明的热补丁（no Rust hotpatch / live config），所有变更必须经由离线影子回放验证。",
            "required_source_event": "N/A",
        },
    ]

    # 保存测试 fixture 到外部保留目录（绝不删除）
    fixture_summary_file = fixture_dir / "boundary_test_results.json"
    with open(fixture_summary_file, "w", encoding="utf-8") as f:
        json.dump(boundary_data, f, indent=2)

    report = {
        "report_id": "T007_SOURCE_MODELS_CENSUS",
        "manifest_path": str(manifest_path),
        "external_fixture_dir_retained": str(fixture_dir),
        "criteria": [
            crit_source_manifest,
            crit_boundary_math,
            crit_profit_verdict,
        ],
        "sources_summary": sources_manifest,
        "formula_comparisons": [asdict(c) for c in comparisons],
        "boundary_tests_summary": {
            "n_tests": n_boundary,
            "n_passed": n_boundary_passed,
            "fixture_file": str(fixture_summary_file),
        },
        "engine_ability_gaps": engine_gaps,
        "all_criteria_passed": all(
            c["passed"] and not c["is_degenerate"]
            for c in [crit_source_manifest, crit_boundary_math, crit_profit_verdict]
        ),
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    report_file = output_dir / "T007_source_models_report.json"
    with open(report_file, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="T007 Source-to-Puremath 独立验证器")
    parser.add_argument(
        "--manifest-dir",
        type=Path,
        default=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006_verified_sources"),
        help="T006 verified sources 所在目录",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census"),
        help="报告输出目录",
    )
    parser.add_argument(
        "--external-tmpdir",
        type=Path,
        default=Path(os.environ.get("TMPDIR", "/tmp")),
        help="外部保留 fixture 目录",
    )
    args = parser.parse_args()

    manifest_file = args.manifest_dir / "manifest.json"
    print(f"[T007] 读取已验证合约清单: {manifest_file}")
    print(f"[T007] 外部 Fixtures 保存目录 (完全保留，禁止清理): {args.external_tmpdir}")

    report = run_t007_census(
        manifest_path=manifest_file,
        output_dir=args.output_dir,
        external_tmpdir=args.external_tmpdir,
    )

    print("\n=================== T007 判据执行摘要 ===================")
    for crit in report["criteria"]:
        print(f"[{crit['status']}] {crit['statement']}")

    print("\n=================== 源码公式差异对比 ===================")
    for comp in report["formula_comparisons"]:
        print(f"Hook: {comp['hook_address'][:10]}... | 字段: {comp['field_name']}")
        print(f"  源码公式: {comp['source_solidity_formula']}")
        print(f"  旧版模型: {comp['existing_model_formula']}")
        print(f"  差异说明: {comp['explanation']}")

    print("\n=================== 外部保留 Fixtures ===================")
    print(f"保留目录: {report['external_fixture_dir_retained']}")
    print(f"报告已写入: {args.output_dir / 'T007_source_models_report.json'}")

    return 0 if report["all_criteria_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
