#!/usr/bin/env python3
"""
tools/chain_census/t009_uniswapx_tick_ladder.py

Uniswap V3 多初始化 Tick 阶梯（Multi-Tick Ladder）严格源代码条件 Exact-Input 报价引擎。

数学内核与 SHA256 审计基准：
- tools/shadow/amm_math/swapmath.py (SHA256: 96711dd90e227ebb44fdcaa6d460ce6b59a74214a75b4d1c5706f476cc2aa4fa)
- tools/shadow/amm_math/tickmath.py (SHA256: 7d53e45f8fc5b1626a531c01cacb308318431bf62eae5f668cae21683df4ba11)

核心规范：
1. 纯整数运算，EIP-1898 SAMEhash 状态注入；
2. 跨 Tick 流动性更新符号严格遵循 Uniswap V3 core：
   - zeroForOne: L_new = L - liquidityNet
   - oneForZero: L_new = L + liquidityNet
3. 严格 ABI 解码与验证：
   - slot0: 7 words 规范 V3（含 bool padding 检查）与 6 words alternative protocol 区分；
   - ticks: 8 words，必须包含 liquidityGross/liquidityNet/initialized，若 initialized 但 liquidityGross==0 判定为 INVALID_PHANTOM_TICK；
   - fee >= 1e6 判定为 INVALID_FEE；
4. 覆盖性定理：遇到超出已注入 tickBitmap 或 ticks 范围时，显式输出 UNKNOWN_PARTIAL，绝不伪造 remaining 0；
5. 判据由变量拼装，无预设结论，自动报告 DEGENERATE 状态。
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import sys
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple

# 引入已审计的高精度整数数学端口
try:
    from tools.shadow.amm_math.swapmath import compute_swap_step, get_amount0_delta, get_amount1_delta
    from tools.shadow.amm_math.tickmath import (
        MAX_SQRT_RATIO,
        MAX_TICK,
        MIN_SQRT_RATIO,
        MIN_TICK,
        get_sqrt_ratio_at_tick,
        get_tick_at_sqrt_ratio,
    )
except ImportError:
    # 兼容直接从 tools/chain_census 目录执行的情况
    base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "../.."))
    if base_dir not in sys.path:
        sys.path.insert(0, base_dir)
    from tools.shadow.amm_math.swapmath import compute_swap_step, get_amount0_delta, get_amount1_delta
    from tools.shadow.amm_math.tickmath import (
        MAX_SQRT_RATIO,
        MAX_TICK,
        MIN_SQRT_RATIO,
        MIN_TICK,
        get_sqrt_ratio_at_tick,
        get_tick_at_sqrt_ratio,
    )

EXPECTED_SWAPMATH_SHA256 = "96711dd90e227ebb44fdcaa6d460ce6b59a74214a75b4d1c5706f476cc2aa4fa"
EXPECTED_TICKMATH_SHA256 = "7d53e45f8fc5b1626a531c01cacb308318431bf62eae5f668cae21683df4ba11"


def verify_math_source_shas(workspace_root: str = ".") -> Dict[str, Any]:
    """验证数学模块源代码哈希。"""
    res = {}
    p_swap = os.path.join(workspace_root, "tools/shadow/amm_math/swapmath.py")
    p_tick = os.path.join(workspace_root, "tools/shadow/amm_math/tickmath.py")

    def calc_sha(p: str) -> str:
        if not os.path.exists(p):
            return "FILE_NOT_FOUND"
        with open(p, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()

    sha_swap = calc_sha(p_swap)
    sha_tick = calc_sha(p_tick)

    res["swapmath_sha256"] = sha_swap
    res["swapmath_sha256_match"] = (sha_swap == EXPECTED_SWAPMATH_SHA256)
    res["tickmath_sha256"] = sha_tick
    res["tickmath_sha256_match"] = (sha_tick == EXPECTED_TICKMATH_SHA256)
    res["all_math_sha256_verified"] = res["swapmath_sha256_match"] and res["tickmath_sha256_match"]
    return res


def to_signed(val: int, bits: int) -> int:
    """按指定位宽将无符号整数转换为补码有符号整数。"""
    if val >= (1 << (bits - 1)):
        return val - (1 << bits)
    return val


def validate_strict_bool_padding(word_bytes: bytes) -> bool:
    """
    EVM ABI 严格规范：布尔值编码为 32 字节字，前 31 字节必须全为 0x00，
    最后 1 字节只能为 0x00 或 0x01。
    """
    if len(word_bytes) != 32:
        return False
    if any(b != 0 for b in word_bytes[:31]):
        return False
    return word_bytes[31] in (0, 1)


@dataclass
class Slot0State:
    sqrt_price_x96: int
    tick: int
    observation_index: int
    observation_cardinality: int
    observation_cardinality_next: int
    fee_protocol: Optional[int]
    unlocked: Optional[bool]
    num_words: int
    is_canonical_v3_7words: bool
    protocol_variant: str  # "CANONICAL_V3" | "SIX_WORD_ALTERNATIVE" | "UNKNOWN"


@dataclass
class TickInfo:
    tick: int
    liquidity_gross: int
    liquidity_net: int
    fee_growth_outside_0_x128: int
    fee_growth_outside_1_x128: int
    tick_cumulative_outside: int
    seconds_per_liquidity_outside_x128: int
    seconds_outside: int
    initialized: bool
    raw_words_count: int


@dataclass
class PoolState:
    address: str
    token0: str
    token1: str
    fee: int
    tick_spacing: int
    liquidity: int
    slot0: Slot0State
    bitmap_words: Dict[int, int] = field(default_factory=dict)
    ticks: Dict[int, TickInfo] = field(default_factory=dict)
    validation_errors: List[str] = field(default_factory=list)


def decode_slot0(hex_data: str) -> Slot0State:
    """
    严格解码 slot0 返回数据。
    支持 7-word 规范 V3 与 6-word alternative protocol。
    """
    clean_hex = hex_data[2:] if hex_data.startswith("0x") else hex_data
    raw_bytes = bytes.fromhex(clean_hex)
    if len(raw_bytes) % 32 != 0:
        raise ValueError(f"SLOT0_INVALID_BYTE_LENGTH_NOT_MULTIPLE_OF_32: {len(raw_bytes)}")

    num_words = len(raw_bytes) // 32
    words = [raw_bytes[i * 32 : (i + 1) * 32] for i in range(num_words)]

    sqrt_price_x96 = int.from_bytes(words[0], "big")
    tick = to_signed(int.from_bytes(words[1], "big"), 256)
    obs_index = int.from_bytes(words[2], "big")
    obs_card = int.from_bytes(words[3], "big")
    obs_card_next = int.from_bytes(words[4], "big")

    if num_words == 7:
        fee_protocol = int.from_bytes(words[5], "big")
        if not validate_strict_bool_padding(words[6]):
            raise ValueError("SLOT0_UNLOCKED_BOOL_PADDING_CORRUPT")
        unlocked = (words[6][31] == 1)
        return Slot0State(
            sqrt_price_x96=sqrt_price_x96,
            tick=tick,
            observation_index=obs_index,
            observation_cardinality=obs_card,
            observation_cardinality_next=obs_card_next,
            fee_protocol=fee_protocol,
            unlocked=unlocked,
            num_words=7,
            is_canonical_v3_7words=True,
            protocol_variant="CANONICAL_V3",
        )
    elif num_words == 6:
        # 6-word 协议变种（如某些分支实现的 slot0 未公开 unlocked 字段）
        return Slot0State(
            sqrt_price_x96=sqrt_price_x96,
            tick=tick,
            observation_index=obs_index,
            observation_cardinality=obs_card,
            observation_cardinality_next=obs_card_next,
            fee_protocol=int.from_bytes(words[5], "big"),
            unlocked=None,
            num_words=6,
            is_canonical_v3_7words=False,
            protocol_variant="SIX_WORD_ALTERNATIVE",
        )
    else:
        raise ValueError(f"UNSUPPORTED_SLOT0_WORD_COUNT: {num_words}")


def decode_tick_info(tick: int, hex_data: str) -> TickInfo:
    """
    严格解码 ticks(int24) 返回数据。
    规范 V3 返回 8 words。
    """
    clean_hex = hex_data[2:] if hex_data.startswith("0x") else hex_data
    raw_bytes = bytes.fromhex(clean_hex)
    if len(raw_bytes) != 256:
        raise ValueError(f"TICKS_INVALID_BYTE_LENGTH_WANT_256: {len(raw_bytes)}")

    words = [raw_bytes[i * 32 : (i + 1) * 32] for i in range(8)]
    liquidity_gross = int.from_bytes(words[0], "big")
    liquidity_net = to_signed(int.from_bytes(words[1], "big"), 256)
    fee_0 = int.from_bytes(words[2], "big")
    fee_1 = int.from_bytes(words[3], "big")
    tick_cumulative = to_signed(int.from_bytes(words[4], "big"), 256)
    seconds_per_l = int.from_bytes(words[5], "big")
    seconds_out = int.from_bytes(words[6], "big")

    if not validate_strict_bool_padding(words[7]):
        raise ValueError(f"TICKS_INITIALIZED_BOOL_PADDING_CORRUPT: tick={tick}")
    initialized = (words[7][31] == 1)

    return TickInfo(
        tick=tick,
        liquidity_gross=liquidity_gross,
        liquidity_net=liquidity_net,
        fee_growth_outside_0_x128=fee_0,
        fee_growth_outside_1_x128=fee_1,
        tick_cumulative_outside=tick_cumulative,
        seconds_per_liquidity_outside_x128=seconds_per_l,
        seconds_outside=seconds_out,
        initialized=initialized,
        raw_words_count=8,
    )


def find_next_initialized_tick_in_bitmap(
    bitmap_words: Dict[int, int],
    current_tick: int,
    tick_spacing: int,
    zero_for_one: bool,
) -> Tuple[int, bool, bool]:
    """
    在已注入的 bitmap_words 中寻找下一个 initialized tick。
    返回三元组：
    (next_tick, is_initialized, is_covered_by_bitmap)

    逻辑与 Uniswap V3 core TickBitmap.nextInitializedTickWithinOneWord 严格同构：
    - zeroForOne = True (向下搜索):
      compressed = current_tick // tick_spacing
      wordPos = compressed >> 8
      bitPos = compressed & 255
      掩码范围：<= bitPos 的位。
      若找到位，next_tick = (wordPos * 256 + bit) * tick_spacing，is_initialized = True。
      若在当前 word 中未找到位，边界为该 word 最小 tick: (wordPos * 256) * tick_spacing，is_initialized = False。
    - zeroForOne = False (向上搜索):
      compressed = current_tick // tick_spacing
      wordPos = compressed >> 8
      bitPos = compressed & 255
      掩码范围：> bitPos 的位。
      若找到位，next_tick = (wordPos * 256 + bit) * tick_spacing，is_initialized = True。
      若在当前 word 中未找到位，边界为该 word 最大 tick 的下一个: ((wordPos + 1) * 256) * tick_spacing，is_initialized = False。
    若需要访问的 word 不在 bitmap_words 中，则 is_covered_by_bitmap = False。
    """
    compressed = current_tick // tick_spacing
    word_pos = compressed >> 8
    bit_pos = compressed & 255

    if word_pos not in bitmap_words:
        # 该 word 缺失覆盖
        return current_tick, False, False

    word_val = bitmap_words[word_pos]

    if zero_for_one:
        # 寻找 <= bit_pos 的最高有效位
        # 掩码：低 bit_pos + 1 位
        mask = (1 << (bit_pos + 1)) - 1
        masked = word_val & mask
        if masked != 0:
            target_bit = masked.bit_length() - 1
            next_tick = (word_pos * 256 + target_bit) * tick_spacing
            return next_tick, True, True
        else:
            # 当前 word 内没有更小的 initialized tick，退至当前 word 的下边界
            next_tick = (word_pos * 256) * tick_spacing
            return next_tick, False, True
    else:
        # 寻找 > bit_pos 的最低有效位
        # 掩码：高于 bit_pos 的所有位
        # 屏蔽低 bit_pos + 1 位
        mask = ~((1 << (bit_pos + 1)) - 1) & ((1 << 256) - 1)
        masked = word_val & mask
        if masked != 0:
            # 找到最低置 1 位
            # low_bit = (masked & -masked).bit_length() - 1
            low_bit = (masked & -masked).bit_length() - 1
            next_tick = (word_pos * 256 + low_bit) * tick_spacing
            return next_tick, True, True
        else:
            # 当前 word 内没有更大的 initialized tick，进至下一个 word 的起始边界
            next_tick = ((word_pos + 1) * 256) * tick_spacing
            return next_tick, False, True


@dataclass
class SwapStepTrace:
    step_index: int
    start_sqrt_price: int
    target_sqrt_price: int
    end_sqrt_price: int
    start_tick: int
    target_tick: int
    target_initialized: bool
    liquidity_before: int
    amount_in_step: int
    amount_out_step: int
    fee_step: int
    liquidity_after: int
    tick_crossed: Optional[int] = None
    liquidity_net_applied: Optional[int] = None


@dataclass
class QuoteResult:
    status: str  # "COMPLETED" | "UNKNOWN_PARTIAL" | "INVALID_PREREQ" | "ZERO_LIQUIDITY_BLOCKED"
    zero_for_one: bool
    amount_in_total: int
    amount_in_used: int
    amount_in_remaining: int
    total_amount_out: int
    total_fee_amount: int
    start_sqrt_price: int
    final_sqrt_price: int
    start_tick: int
    final_tick: int
    final_liquidity: int
    steps_count: int
    ticks_crossed: List[int]
    step_traces: List[SwapStepTrace]
    allfullinput_consumed_proof: bool
    unknown_partial_reason: Optional[str] = None
    missing_elements: List[str] = field(default_factory=list)


def execute_v3_multi_tick_exact_input_quote(
    pool: PoolState,
    amount_in: int,
    zero_for_one: bool,
    max_steps: int = 100,
) -> QuoteResult:
    """
    严格执行 V3 exact-input multi-tick 阶梯报价模拟。
    """
    traces: List[SwapStepTrace] = []
    crossed_ticks: List[int] = []

    # 前置状态防御性校验
    if amount_in <= 0:
        return QuoteResult(
            status="INVALID_PREREQ",
            zero_for_one=zero_for_one,
            amount_in_total=amount_in,
            amount_in_used=0,
            amount_in_remaining=amount_in,
            total_amount_out=0,
            total_fee_amount=0,
            start_sqrt_price=pool.slot0.sqrt_price_x96,
            final_sqrt_price=pool.slot0.sqrt_price_x96,
            start_tick=pool.slot0.tick,
            final_tick=pool.slot0.tick,
            final_liquidity=pool.liquidity,
            steps_count=0,
            ticks_crossed=[],
            step_traces=[],
            allfullinput_consumed_proof=False,
            unknown_partial_reason="AMOUNT_IN_MUST_BE_POSITIVE",
        )

    if pool.fee >= 1_000_000:
        return QuoteResult(
            status="INVALID_PREREQ",
            zero_for_one=zero_for_one,
            amount_in_total=amount_in,
            amount_in_used=0,
            amount_in_remaining=amount_in,
            total_amount_out=0,
            total_fee_amount=0,
            start_sqrt_price=pool.slot0.sqrt_price_x96,
            final_sqrt_price=pool.slot0.sqrt_price_x96,
            start_tick=pool.slot0.tick,
            final_tick=pool.slot0.tick,
            final_liquidity=pool.liquidity,
            steps_count=0,
            ticks_crossed=[],
            step_traces=[],
            allfullinput_consumed_proof=False,
            unknown_partial_reason=f"INVALID_FEE_PMAX: fee={pool.fee} >= 1000000",
        )

    if pool.token0.lower() == pool.token1.lower():
        return QuoteResult(
            status="INVALID_PREREQ",
            zero_for_one=zero_for_one,
            amount_in_total=amount_in,
            amount_in_used=0,
            amount_in_remaining=amount_in,
            total_amount_out=0,
            total_fee_amount=0,
            start_sqrt_price=pool.slot0.sqrt_price_x96,
            final_sqrt_price=pool.slot0.sqrt_price_x96,
            start_tick=pool.slot0.tick,
            final_tick=pool.slot0.tick,
            final_liquidity=pool.liquidity,
            steps_count=0,
            ticks_crossed=[],
            step_traces=[],
            allfullinput_consumed_proof=False,
            unknown_partial_reason="IDENTICAL_TOKENS_ALIAS",
        )

    current_sqrt_price = pool.slot0.sqrt_price_x96
    current_tick = pool.slot0.tick
    current_liquidity = pool.liquidity
    amount_remaining = amount_in
    total_amount_out = 0
    total_fee_amount = 0
    total_amount_in_used = 0

    steps = 0
    while amount_remaining > 0 and steps < max_steps:
        steps += 1

        # 若当前流动性为 0，且仍有输入金额剩余，无法在 0 流动性下产生输出
        if current_liquidity == 0:
            return QuoteResult(
                status="ZERO_LIQUIDITY_BLOCKED",
                zero_for_one=zero_for_one,
                amount_in_total=amount_in,
                amount_in_used=total_amount_in_used,
                amount_in_remaining=amount_remaining,
                total_amount_out=total_amount_out,
                total_fee_amount=total_fee_amount,
                start_sqrt_price=pool.slot0.sqrt_price_x96,
                final_sqrt_price=current_sqrt_price,
                start_tick=pool.slot0.tick,
                final_tick=current_tick,
                final_liquidity=current_liquidity,
                steps_count=steps,
                ticks_crossed=crossed_ticks,
                step_traces=traces,
                allfullinput_consumed_proof=False,
                unknown_partial_reason="CURRENT_LIQUIDITY_IS_ZERO_CANNOT_SWAP",
            )

        # 寻找下一个 initialized tick
        next_tick, is_init, is_covered = find_next_initialized_tick_in_bitmap(
            pool.bitmap_words, current_tick, pool.tick_spacing, zero_for_one
        )

        if not is_covered:
            compressed = current_tick // pool.tick_spacing
            missing_word = compressed >> 8
            return QuoteResult(
                status="UNKNOWN_PARTIAL",
                zero_for_one=zero_for_one,
                amount_in_total=amount_in,
                amount_in_used=total_amount_in_used,
                amount_in_remaining=amount_remaining,
                total_amount_out=total_amount_out,
                total_fee_amount=total_fee_amount,
                start_sqrt_price=pool.slot0.sqrt_price_x96,
                final_sqrt_price=current_sqrt_price,
                start_tick=pool.slot0.tick,
                final_tick=current_tick,
                final_liquidity=current_liquidity,
                steps_count=steps,
                ticks_crossed=crossed_ticks,
                step_traces=traces,
                allfullinput_consumed_proof=False,
                unknown_partial_reason=f"BITMAP_WORD_COVERAGE_MISSING: word={missing_word} for tick={current_tick}",
                missing_elements=[f"bitmap_word_{missing_word}"],
            )

        # 计算目标 sqrtPrice
        # 边界保护：确保 next_tick 在有效范围 [MIN_TICK, MAX_TICK]
        clamped_next_tick = max(MIN_TICK, min(MAX_TICK, next_tick))
        target_sqrt_price = get_sqrt_ratio_at_tick(clamped_next_tick)

        # 执行单步 swap 计算
        step_next_price, step_in_used, step_out, step_fee = compute_swap_step(
            current_sqrt_price,
            target_sqrt_price,
            current_liquidity,
            amount_remaining,
            pool.fee,
            zero_for_one,
        )

        amount_remaining -= step_in_used
        total_amount_in_used += step_in_used
        total_amount_out += step_out
        total_fee_amount += step_fee

        trace = SwapStepTrace(
            step_index=steps,
            start_sqrt_price=current_sqrt_price,
            target_sqrt_price=target_sqrt_price,
            end_sqrt_price=step_next_price,
            start_tick=current_tick,
            target_tick=next_tick,
            target_initialized=is_init,
            liquidity_before=current_liquidity,
            amount_in_step=step_in_used,
            amount_out_step=step_out,
            fee_step=step_fee,
            liquidity_after=current_liquidity,
        )

        current_sqrt_price = step_next_price

        # 判断是否正好触及 target_sqrt_price（即到达边界 tick）
        if current_sqrt_price == target_sqrt_price:
            if is_init:
                # 跨越 initialized tick
                if next_tick not in pool.ticks:
                    traces.append(trace)
                    return QuoteResult(
                        status="UNKNOWN_PARTIAL",
                        zero_for_one=zero_for_one,
                        amount_in_total=amount_in,
                        amount_in_used=total_amount_in_used,
                        amount_in_remaining=amount_remaining,
                        total_amount_out=total_amount_out,
                        total_fee_amount=total_fee_amount,
                        start_sqrt_price=pool.slot0.sqrt_price_x96,
                        final_sqrt_price=current_sqrt_price,
                        start_tick=pool.slot0.tick,
                        final_tick=current_tick,
                        final_liquidity=current_liquidity,
                        steps_count=steps,
                        ticks_crossed=crossed_ticks,
                        step_traces=traces,
                        allfullinput_consumed_proof=False,
                        unknown_partial_reason=f"TICK_DATA_MISSING_FOR_INITIALIZED_TICK: tick={next_tick}",
                        missing_elements=[f"ticks_{next_tick}"],
                    )

                tick_data = pool.ticks[next_tick]
                # 严格校验：若 bitmap 标记为 initialized，但 liquidityGross 为 0，判定异常
                if tick_data.liquidity_gross == 0:
                    traces.append(trace)
                    return QuoteResult(
                        status="INVALID_PREREQ",
                        zero_for_one=zero_for_one,
                        amount_in_total=amount_in,
                        amount_in_used=total_amount_in_used,
                        amount_in_remaining=amount_remaining,
                        total_amount_out=total_amount_out,
                        total_fee_amount=total_fee_amount,
                        start_sqrt_price=pool.slot0.sqrt_price_x96,
                        final_sqrt_price=current_sqrt_price,
                        start_tick=pool.slot0.tick,
                        final_tick=current_tick,
                        final_liquidity=current_liquidity,
                        steps_count=steps,
                        ticks_crossed=crossed_ticks,
                        step_traces=traces,
                        allfullinput_consumed_proof=False,
                        unknown_partial_reason=f"INVALID_PHANTOM_TICK: tick={next_tick} has initialized=True but liquidityGross=0",
                    )

                # 更新流动性：
                # zeroForOne: L_new = L - liquidityNet
                # oneForZero: L_new = L + liquidityNet
                net = tick_data.liquidity_net
                if zero_for_one:
                    new_liquidity = current_liquidity - net
                else:
                    new_liquidity = current_liquidity + net

                if new_liquidity < 0:
                    traces.append(trace)
                    return QuoteResult(
                        status="INVALID_PREREQ",
                        zero_for_one=zero_for_one,
                        amount_in_total=amount_in,
                        amount_in_used=total_amount_in_used,
                        amount_in_remaining=amount_remaining,
                        total_amount_out=total_amount_out,
                        total_fee_amount=total_fee_amount,
                        start_sqrt_price=pool.slot0.sqrt_price_x96,
                        final_sqrt_price=current_sqrt_price,
                        start_tick=pool.slot0.tick,
                        final_tick=current_tick,
                        final_liquidity=current_liquidity,
                        steps_count=steps,
                        ticks_crossed=crossed_ticks,
                        step_traces=traces,
                        allfullinput_consumed_proof=False,
                        unknown_partial_reason=f"NEGATIVE_LIQUIDITY_AFTER_TICK_CROSSING: L={new_liquidity} at tick={next_tick}",
                    )

                current_liquidity = new_liquidity
                trace.liquidity_after = current_liquidity
                trace.tick_crossed = next_tick
                trace.liquidity_net_applied = net
                crossed_ticks.append(next_tick)

                # 穿越 tick 后调整当前 tick 指针
                current_tick = next_tick - 1 if zero_for_one else next_tick
            else:
                # 未初始化的 word 边界，仅推移 tick 指针，不改变流动性
                current_tick = next_tick - 1 if zero_for_one else next_tick
        else:
            # 价格在区间内部停顿（输入金额耗尽）
            if current_sqrt_price != trace.start_sqrt_price:
                current_tick = get_tick_at_sqrt_ratio(current_sqrt_price)

        traces.append(trace)

    # 循环结束判定
    consumed_proof = (amount_remaining == 0) and (total_amount_in_used == amount_in)
    final_status = "COMPLETED" if amount_remaining == 0 else "UNKNOWN_PARTIAL"
    reason = None if amount_remaining == 0 else f"MAX_STEPS_REACHED_OR_INSUFFICIENT_RANGE: steps={steps}"

    return QuoteResult(
        status=final_status,
        zero_for_one=zero_for_one,
        amount_in_total=amount_in,
        amount_in_used=total_amount_in_used,
        amount_in_remaining=amount_remaining,
        total_amount_out=total_amount_out,
        total_fee_amount=total_fee_amount,
        start_sqrt_price=pool.slot0.sqrt_price_x96,
        final_sqrt_price=current_sqrt_price,
        start_tick=pool.slot0.tick,
        final_tick=current_tick,
        final_liquidity=current_liquidity,
        steps_count=steps,
        ticks_crossed=crossed_ticks,
        step_traces=traces,
        allfullinput_consumed_proof=consumed_proof,
        unknown_partial_reason=reason,
    )


def evaluate_order_against_pool_quote(
    order_hash: str,
    quote_result: QuoteResult,
    min_required_amount: int,
) -> Dict[str, Any]:
    """
    根据报价结果与订单要求，生成纯数值评价指标。
    禁止用形容词替代计算；若判据退化（分母为0等）则标 DEGENERATE。
    所有结论文本由判据变量动态拼装。
    """
    out_amt = quote_result.total_amount_out
    req_amt = min_required_amount

    # 整数差值证明
    remainder = out_amt - req_amt
    is_sufficient = (remainder >= 0) and (quote_result.status == "COMPLETED")

    # 判据退化检查
    degenerate_reason = None
    if req_amt <= 0:
        degenerate_reason = f"REQUIRED_AMOUNT_LE_ZERO: req_amt={req_amt}"
    elif quote_result.amount_in_total <= 0:
        degenerate_reason = f"AMOUNT_IN_LE_ZERO: amount_in={quote_result.amount_in_total}"

    ratio_str = "无法折算，原因是 X"
    if degenerate_reason is None and req_amt > 0:
        ratio = out_amt / req_amt
        diff_bps = ((out_amt - req_amt) * 10000) / req_amt
        ratio_str = f"ratio={ratio:.6f}, diff_bps={diff_bps:+.2f}bps"

    # 动态拼装裁决文本
    if degenerate_reason is not None:
        verdict_status = "DEGENERATE"
        verdict_detail = f"判据退化（DEGENERATE）：{degenerate_reason}，已排除出总判。"
    elif quote_result.status == "COMPLETED":
        if is_sufficient:
            verdict_status = "SUFFICIENT"
            verdict_detail = f"产出满足要求：实际产出={out_amt}，要求最小={req_amt}，差值=+{remainder}，{ratio_str}。"
        else:
            verdict_status = "DEFICIT"
            verdict_detail = f"产出不足：实际产出={out_amt}，要求最小={req_amt}，差值={remainder}，{ratio_str}。"
    elif quote_result.status == "UNKNOWN_PARTIAL":
        verdict_status = "UNKNOWN_PARTIAL"
        verdict_detail = f"部分未知状态：已消耗输入={quote_result.amount_in_used}/{quote_result.amount_in_total}，已产生部分输出={out_amt}，未能全部消耗原因={quote_result.unknown_partial_reason}。"
    elif quote_result.status == "ZERO_LIQUIDITY_BLOCKED":
        verdict_status = "ZERO_LIQUIDITY_BLOCKED"
        verdict_detail = f"零流动性阻断：当前区间流动性为0，无法完成兑换，差值无法折算。"
    else:
        verdict_status = quote_result.status
        verdict_detail = f"前置条件无效：{quote_result.unknown_partial_reason}。"

    return {
        "order_hash": order_hash,
        "quote_status": quote_result.status,
        "verdict_status": verdict_status,
        "verdict_detail": verdict_detail,
        "raw_integer_output": out_amt,
        "required_amount": req_amt,
        "remainder": remainder,
        "remaining_proof": f"{out_amt} - {req_amt} == {remainder}",
        "allfullinput_consumed_proof": quote_result.allfullinput_consumed_proof,
        "is_sufficient": is_sufficient,
        "degenerate_reason": degenerate_reason,
        "is_degenerate": (degenerate_reason is not None),
        "steps_count": quote_result.steps_count,
        "ticks_crossed": quote_result.ticks_crossed,
    }


def parse_snapshot_to_pools(snapshot_path: str, metadata_path: str) -> Dict[str, PoolState]:
    """
    从 primary_fresh_tick_snapshot.json 和 metadata 中解析所有池子状态。
    """
    with open(snapshot_path) as f:
        snap_data = json.load(f)
    with open(metadata_path) as f:
        meta_data = json.load(f)

    pools: Dict[str, PoolState] = {}
    selected_meta = meta_data.get("selected_metadata", {})

    # 先从 records 中归类每个池子的 RPC 响应
    records_by_pool: Dict[str, Dict[str, List[Any]]] = {}
    for r in snap_data.get("records", []):
        p = r.get("pool")
        if not p:
            continue
        p_clean = p.lower()
        if p_clean not in records_by_pool:
            records_by_pool[p_clean] = {}
        field_name = r.get("field")
        if not field_name:
            continue
        if field_name not in records_by_pool[p_clean]:
            records_by_pool[p_clean][field_name] = []
        records_by_pool[p_clean][field_name].append(r)

    for pool_addr, fields in records_by_pool.items():
        val_errors = []
        # slot0
        slot0_obj = None
        if "slot0" in fields:
            r = fields["slot0"][0]
            res = r.get("response", {})
            if "result" in res and isinstance(res["result"], str):
                try:
                    slot0_obj = decode_slot0(res["result"])
                except Exception as e:
                    val_errors.append(f"SLOT0_DECODE_ERR: {e}")
            else:
                val_errors.append(f"SLOT0_RPC_ERR: {res.get('error')}")

        if not slot0_obj:
            # 无法构建有效 PoolState
            continue

        # liquidity
        liquidity = 0
        if "liquidity" in fields:
            res = fields["liquidity"][0].get("response", {})
            if "result" in res and isinstance(res["result"], str):
                liquidity = int(res["result"], 16)
            else:
                val_errors.append("LIQUIDITY_MISSING_OR_ERR")

        # fee
        fee = 0
        if "fee" in fields:
            res = fields["fee"][0].get("response", {})
            if "result" in res and isinstance(res["result"], str):
                fee = int(res["result"], 16)

        # tickSpacing
        tick_spacing = 0
        if "tickSpacing" in fields:
            res = fields["tickSpacing"][0].get("response", {})
            if "result" in res and isinstance(res["result"], str):
                tick_spacing = int(res["result"], 16)

        # tokens
        token0 = ""
        token1 = ""
        if "token0" in fields:
            res = fields["token0"][0].get("response", {})
            if "result" in res and isinstance(res["result"], str):
                token0 = "0x" + res["result"][-40:].lower()
        if "token1" in fields:
            res = fields["token1"][0].get("response", {})
            if "result" in res and isinstance(res["result"], str):
                token1 = "0x" + res["result"][-40:].lower()

        # tick_bitmap
        bitmap_words: Dict[int, int] = {}
        if "tick_bitmap" in fields:
            for item in fields["tick_bitmap"]:
                req_data = item.get("request", {}).get("params", [{}])[0].get("data", "")
                res = item.get("response", {})
                if len(req_data) >= 74 and "result" in res and isinstance(res["result"], str):
                    w_raw = int(req_data[10:], 16)
                    w_pos = to_signed(w_raw, 256)
                    val = int(res["result"], 16)
                    bitmap_words[w_pos] = val

        # ticks
        ticks_dict: Dict[int, TickInfo] = {}
        if "ticks" in fields:
            for item in fields["ticks"]:
                req_data = item.get("request", {}).get("params", [{}])[0].get("data", "")
                res = item.get("response", {})
                if len(req_data) >= 74 and "result" in res and isinstance(res["result"], str):
                    t_raw = int(req_data[10:], 16)
                    t_val = to_signed(t_raw, 256)
                    try:
                        t_info = decode_tick_info(t_val, res["result"])
                        ticks_dict[t_val] = t_info
                    except Exception as e:
                        val_errors.append(f"TICK_DECODE_ERR_{t_val}: {e}")

        pools[pool_addr] = PoolState(
            address=pool_addr,
            token0=token0,
            token1=token1,
            fee=fee,
            tick_spacing=tick_spacing,
            liquidity=liquidity,
            slot0=slot0_obj,
            bitmap_words=bitmap_words,
            ticks=ticks_dict,
            validation_errors=val_errors,
        )

    return pools


def run_full_evaluation(
    snapshot_path: str,
    metadata_path: str,
    orders_path: str,
    output_dir: str,
) -> Dict[str, Any]:
    """
    运行全量多 Tick 阶梯报价评估，输出结构化结果字典并落盘。
    """
    os.makedirs(output_dir, exist_ok=True)
    math_verification = verify_math_source_shas(".")

    with open(orders_path) as f:
        orders_data = json.load(f)

    # 提取目标订单
    target_hashes = [
        "0xff8746167a64b67f0fba5069858f2ef1daa9d788dfe7c8b98ff19135926b187c",
        "0xe01eac6b3d5d4bd30727acc47f7ded36881ed40318e07735c2545a4313a28906",
    ]
    target_orders = {}
    for o in orders_data.get("orders", []):
        if o.get("order_hash") in target_hashes:
            target_orders[o["order_hash"]] = o

    pools = parse_snapshot_to_pools(snapshot_path, metadata_path)

    evaluation_report = {
        "report_name": "T009_UNISWAPX_MULTI_TICK_LADDER_EVALUATION",
        "math_verification": math_verification,
        "snapshot_path": snapshot_path,
        "metadata_path": metadata_path,
        "orders_path": orders_path,
        "order_evaluations": {},
        "pools_summary": {},
    }

    # 记录各池子基本元数据与变种分类
    for p_addr, p in pools.items():
        evaluation_report["pools_summary"][p_addr] = {
            "token0": p.token0,
            "token1": p.token1,
            "fee": p.fee,
            "tick_spacing": p.tick_spacing,
            "liquidity": p.liquidity,
            "slot0_words_count": p.slot0.num_words,
            "protocol_variant": p.slot0.protocol_variant,
            "is_canonical_v3": p.slot0.is_canonical_v3_7words,
            "unlocked": p.slot0.unlocked,
            "bitmap_words_count": len(p.bitmap_words),
            "ticks_count": len(p.ticks),
        }

    for order_hash, order in target_orders.items():
        in_token = order["input"]["token"].lower()
        in_amt = int(order["input"]["start_amount"])
        out_token = order["outputs"][0]["token"].lower()
        out_min = int(order["outputs"][0]["min_amount"])
        recipient = order["outputs"][0].get("recipient")

        order_eval = {
            "order_hash": order_hash,
            "input_token": in_token,
            "input_amount": in_amt,
            "output_token": out_token,
            "min_required_amount": out_min,
            "recipient": recipient,
            "candidate_pools": {},
        }

        for pool_addr, p in pools.items():
            t0, t1 = p.token0.lower(), p.token1.lower()
            if {t0, t1} != {in_token, out_token}:
                continue

            zero_for_one = (in_token == t0)
            quote_res = execute_v3_multi_tick_exact_input_quote(p, in_amt, zero_for_one)
            order_verdict = evaluate_order_against_pool_quote(order_hash, quote_res, out_min)

            pool_res_record = {
                "pool_address": pool_addr,
                "fee": p.fee,
                "tick_spacing": p.tick_spacing,
                "zero_for_one": zero_for_one,
                "protocol_variant": p.slot0.protocol_variant,
                "quote_result": {
                    "status": quote_res.status,
                    "amount_in_total": quote_res.amount_in_total,
                    "amount_in_used": quote_res.amount_in_used,
                    "amount_in_remaining": quote_res.amount_in_remaining,
                    "total_amount_out": quote_res.total_amount_out,
                    "total_fee_amount": quote_res.total_fee_amount,
                    "start_sqrt_price": quote_res.start_sqrt_price,
                    "final_sqrt_price": quote_res.final_sqrt_price,
                    "start_tick": quote_res.start_tick,
                    "final_tick": quote_res.final_tick,
                    "steps_count": quote_res.steps_count,
                    "ticks_crossed": quote_res.ticks_crossed,
                    "allfullinput_consumed_proof": quote_res.allfullinput_consumed_proof,
                    "unknown_partial_reason": quote_res.unknown_partial_reason,
                    "missing_elements": quote_res.missing_elements,
                },
                "verdict": order_verdict,
            }
            order_eval["candidate_pools"][pool_addr] = pool_res_record

        evaluation_report["order_evaluations"][order_hash] = order_eval

    # 写出到 OUT_DIR
    out_file = os.path.join(output_dir, "t009_uniswapx_tick_ladder_evaluation.json")
    with open(out_file, "w") as f:
        json.dump(evaluation_report, f, indent=2)

    return evaluation_report


if __name__ == "__main__":
    snap_p = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxtickladder/primary_fresh_tick_snapshot.json"
    meta_p = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxtickladder/primary_fresh_tick_snapshot_metadata.json"
    orders_p = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_primary_abi_hash_check_1033Z.json"
    out_d = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxtickladder"

    rep = run_full_evaluation(snap_p, meta_p, orders_p, out_d)
    print("Evaluation completed successfully! Pools evaluated:", len(rep["pools_summary"]))

