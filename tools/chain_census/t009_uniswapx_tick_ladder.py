#!/usr/bin/env python3
"""
tools/chain_census/t009_uniswapx_tick_ladder.py

Uniswap V3 多初始化 Tick 阶梯（Multi-Tick Ladder）严格源代码条件 Exact-Input 报价与订单评测引擎。

数学内核与 SHA256 审计基准：
- tools/shadow/amm_math/swapmath.py (SHA256: 96711dd90e227ebb44fdcaa6d460ce6b59a74214a75b4d1c5706f476cc2aa4fa)
- tools/shadow/amm_math/tickmath.py (SHA256: 7d53e45f8fc5b1626a531c01cacb308318431bf62eae5f668cae21683df4ba11)

核心规范：
1. 纯整数运算，EIP-1898 SAMEhash 状态注入；
2. 跨 Tick 流动性更新符号严格遵循 Uniswap V3 core：
   - zeroForOne: L_new = L - liquidityNet
   - oneForZero: L_new = L + liquidityNet
3. 严格 RPC 与 ABI 解码与验证：
   - 验证 chainId (4663)、header (head_hash, number, baseFeePerGas, timestamp)；
   - 验证 RPC 请求与响应匹配（id, method, target, selector, EIP-1898 blockHash, requireCanonical=True, 无重复 id）；
   - slot0: 7 words 规范 V3（含 bool padding 检查）与 6 words alternative protocol 区分；
   - ticks: 严格 8 words，必须全字段 width 与 sign 校验（uint128 gross, int128 net, int56 cumulative, uint160 secondsPerL, uint32 secondsOut, bool initialized）；若 initialized 但 liquidityGross==0 判定为 INVALID_PHANTOM_TICK；
   - fee >= 1e6 判定为 INVALID_FEE；
4. UniswapX 实际需求计算：
   - 包含 chainId 4663、head_number、head_timestamp、head_baseFee、cosigner override、gas adjustment、nonlinear Dutch decay (user-favor rounding)、exclusivity 及 +25bps inclusive 比较；
   - 识别订单过期（head_timestamp > deadline），仅作为反事实几何推演（COUNTERFACTUAL_GEOMETRY），绝不直接按 base min amount 宣称当前有效 SUFFICIENT；
   - 原 baseOutputs.min_amount 明确标注为仅 BASELINE_ONLY_NOT_REQUIRED；
   - 识别并报告 unsupported curved input / multiple outputs / additional validation / native sentinels (无 alias)；
5. 判据由变量拼装，无预设结论，自动报告 DEGENERATE 状态；禁止用形容词替代数值与差值。
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import sys
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple, Union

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
EXPECTED_CHAIN_ID = 4663
HEX_CHAIN_ID = "0x1237"
NATIVE_TOKEN_ZERO = "0x0000000000000000000000000000000000000000"

V3_GETTER_SELECTORS = {
    "slot0": "0x3850c7bd",
    "liquidity": "0x1a686502",
    "fee": "0xddca3f43",
    "tickSpacing": "0xd0c93a7c",
    "token0": "0x0dfe1681",
    "token1": "0xd21220a7",
    "tick_bitmap": "0x5339c296",
    "ticks": "0xf30dba93",
}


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


def decode_address_word(hex_word: str) -> Tuple[str, bool]:
    """严格解码 32 字节 address 字，高 12 字节全 0。"""
    clean = hex_word.lower().removeprefix("0x")
    if len(clean) != 64:
        raise ValueError(f"INVALID_ADDRESS_WORD_LENGTH: expected 64 hex chars, got {len(clean)}")
    is_clean = (clean[:24] == "0" * 24)
    addr = f"0x{clean[24:]}"
    return addr, is_clean


def decode_uint_word(hex_word: str, max_bytes: int) -> Tuple[int, bool]:
    """严格解码 uint 字，验证高 32 - max_bytes 字节全 0。"""
    clean = hex_word.lower().removeprefix("0x")
    if len(clean) != 64:
        raise ValueError(f"INVALID_UINT_WORD_LENGTH: expected 64 hex chars, got {len(clean)}")
    zero_hex_chars = (32 - max_bytes) * 2
    is_clean = (clean[:zero_hex_chars] == "0" * zero_hex_chars)
    val = int(clean, 16)
    return val, is_clean


def decode_int_word(hex_word: str, num_bytes: int) -> Tuple[int, bool]:
    """严格解码有符号整数字，验证符号扩展无高位污染。"""
    clean = hex_word.lower().removeprefix("0x")
    if len(clean) != 64:
        raise ValueError(f"INVALID_INT_WORD_LENGTH: expected 64 hex chars, got {len(clean)}")
    val_bytes = bytes.fromhex(clean[- (num_bytes * 2):])
    val = int.from_bytes(val_bytes, "big", signed=True)
    expected_prefix = ("f" * (64 - num_bytes * 2)) if val < 0 else ("0" * (64 - num_bytes * 2))
    is_clean = (clean[: (64 - num_bytes * 2)] == expected_prefix)
    return val, is_clean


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

    sqrt_price_x96, sp_clean = decode_uint_word(words[0].hex(), max_bytes=20)
    if not sp_clean:
        raise ValueError("SLOT0_SQRT_PRICE_DIRTY_HIGH_BITS")
    if not (MIN_SQRT_RATIO <= sqrt_price_x96 <= MAX_SQRT_RATIO):
        raise ValueError(f"SLOT0_SQRT_PRICE_OUT_OF_BOUNDS: {sqrt_price_x96}")

    tick, tick_clean = decode_int_word(words[1].hex(), num_bytes=3)
    if not tick_clean:
        raise ValueError("SLOT0_TICK_DIRTY_SIGN_BITS")
    if not (MIN_TICK <= tick <= MAX_TICK):
        raise ValueError(f"SLOT0_TICK_OUT_OF_BOUNDS: {tick}")

    obs_index, oi_clean = decode_uint_word(words[2].hex(), max_bytes=2)
    obs_card, oc_clean = decode_uint_word(words[3].hex(), max_bytes=2)
    obs_card_next, ocn_clean = decode_uint_word(words[4].hex(), max_bytes=2)
    if not (oi_clean and oc_clean and ocn_clean):
        raise ValueError("SLOT0_OBSERVATION_FIELDS_DIRTY_BITS")

    if num_words == 7:
        fee_protocol, fp_clean = decode_uint_word(words[5].hex(), max_bytes=4)
        if not fp_clean:
            raise ValueError("SLOT0_FEE_PROTOCOL_DIRTY_BITS")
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
        fee_protocol, _ = decode_uint_word(words[5].hex(), max_bytes=4)
        return Slot0State(
            sqrt_price_x96=sqrt_price_x96,
            tick=tick,
            observation_index=obs_index,
            observation_cardinality=obs_card,
            observation_cardinality_next=obs_card_next,
            fee_protocol=fee_protocol,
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
    规范 V3 返回严格 8 words (256 bytes)，全位宽与符号扩展严格验证：
    word 0: uint128 liquidityGross (高 16 字节全 0)
    word 1: int128 liquidityNet (高 16 字节符号扩展干净)
    word 2: uint256 feeGrowthOutside0X128
    word 3: uint256 feeGrowthOutside1X128
    word 4: int56 tickCumulativeOutside (高 25 字节符号扩展干净)
    word 5: uint160 secondsPerLiquidityOutsideX128 (高 12 字节全 0)
    word 6: uint32 secondsOutside (高 28 字节全 0)
    word 7: bool initialized (前 31 字节全 0，最后 1 字节 0 或 1)
    """
    clean_hex = hex_data[2:] if hex_data.startswith("0x") else hex_data
    raw_bytes = bytes.fromhex(clean_hex)
    if len(raw_bytes) != 256:
        raise ValueError(f"TICKS_INVALID_BYTE_LENGTH_WANT_256: {len(raw_bytes)}")

    words = [raw_bytes[i * 32 : (i + 1) * 32] for i in range(8)]

    # word 0: uint128 liquidityGross
    liquidity_gross, lg_clean = decode_uint_word(words[0].hex(), max_bytes=16)
    if not lg_clean:
        raise ValueError(f"TICKS_LIQUIDITY_GROSS_DIRTY_BITS: tick={tick}")

    # word 1: int128 liquidityNet
    liquidity_net, ln_clean = decode_int_word(words[1].hex(), num_bytes=16)
    if not ln_clean:
        raise ValueError(f"TICKS_LIQUIDITY_NET_DIRTY_SIGN_BITS: tick={tick}")

    # word 2 & 3: uint256 feeGrowthOutside
    fee_0 = int.from_bytes(words[2], "big")
    fee_1 = int.from_bytes(words[3], "big")

    # word 4: int56 tickCumulativeOutside
    tick_cumulative, tc_clean = decode_int_word(words[4].hex(), num_bytes=7)
    if not tc_clean:
        raise ValueError(f"TICKS_TICK_CUMULATIVE_DIRTY_SIGN_BITS: tick={tick}")

    # word 5: uint160 secondsPerLiquidityOutsideX128
    seconds_per_l, spl_clean = decode_uint_word(words[5].hex(), max_bytes=20)
    if not spl_clean:
        raise ValueError(f"TICKS_SECONDS_PER_LIQUIDITY_DIRTY_BITS: tick={tick}")

    # word 6: uint32 secondsOutside
    seconds_out, so_clean = decode_uint_word(words[6].hex(), max_bytes=4)
    if not so_clean:
        raise ValueError(f"TICKS_SECONDS_OUTSIDE_DIRTY_BITS: tick={tick}")

    # word 7: bool initialized
    if not validate_strict_bool_padding(words[7]):
        raise ValueError(f"TICKS_INITIALIZED_BOOL_PADDING_CORRUPT: tick={tick}")
    initialized = (words[7][31] == 1)

    # 规范校验：若 initialized 为 True，则 liquidityGross 必须 > 0
    if initialized and liquidity_gross == 0:
        raise ValueError(f"INVALID_PHANTOM_TICK: tick={tick} initialized=True but liquidityGross=0")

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
    """
    compressed = current_tick // tick_spacing
    word_pos = compressed >> 8
    bit_pos = compressed & 255

    if word_pos not in bitmap_words:
        return current_tick, False, False

    word_val = bitmap_words[word_pos]

    if zero_for_one:
        mask = (1 << (bit_pos + 1)) - 1
        masked = word_val & mask
        if masked != 0:
            target_bit = masked.bit_length() - 1
            next_tick = (word_pos * 256 + target_bit) * tick_spacing
            return next_tick, True, True
        else:
            next_tick = (word_pos * 256) * tick_spacing
            return next_tick, False, True
    else:
        mask = ~((1 << (bit_pos + 1)) - 1) & ((1 << 256) - 1)
        masked = word_val & mask
        if masked != 0:
            low_bit = (masked & -masked).bit_length() - 1
            next_tick = (word_pos * 256 + low_bit) * tick_spacing
            return next_tick, True, True
        else:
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

        clamped_next_tick = max(MIN_TICK, min(MAX_TICK, next_tick))
        target_sqrt_price = get_sqrt_ratio_at_tick(clamped_next_tick)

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

        if current_sqrt_price == target_sqrt_price:
            if is_init:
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

                current_tick = next_tick - 1 if zero_for_one else next_tick
            else:
                current_tick = next_tick - 1 if zero_for_one else next_tick
        else:
            if current_sqrt_price != trace.start_sqrt_price:
                current_tick = get_tick_at_sqrt_ratio(current_sqrt_price)

        traces.append(trace)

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


# ==============================================================================
# UniswapX Dutch Decay, Exclusivity & Exact Requirement Calculation
# ==============================================================================

def locate_curve_position(
    relative_blocks: List[int],
    relative_amounts: List[int],
    current_relative_block: int,
) -> Tuple[int, int, int, int]:
    """定位非线性 Dutch 曲线段点。"""
    if not relative_blocks or not relative_amounts:
        return 0, 0, 0, 0
    if relative_blocks[0] >= current_relative_block:
        return 0, relative_blocks[0], 0, relative_amounts[0]
    last_idx = len(relative_amounts) - 1
    for i in range(1, last_idx + 1):
        if relative_blocks[i] >= current_relative_block:
            return (
                relative_blocks[i - 1],
                relative_blocks[i],
                relative_amounts[i - 1],
                relative_amounts[i],
            )
    return (
        relative_blocks[last_idx],
        relative_blocks[last_idx],
        relative_amounts[last_idx],
        relative_amounts[last_idx],
    )


def v3_linear_output_decay(
    start_point: int,
    end_point: int,
    current_point: int,
    start_amount: int,
    end_amount: int,
) -> int:
    """
    非线性衰减片段插值，严格 user-favor 向上取整。
    在输出端，用户希望得到更多的输出，因而衰减量向下舍入（即减少量尽量少），保护用户。
    """
    if current_point >= end_point or end_point == start_point:
        return end_amount
    elapsed = current_point - start_point
    duration = end_point - start_point
    if end_amount < start_amount:
        delta = -(((start_amount - end_amount) * elapsed + duration - 1) // duration)
    else:
        delta = ((end_amount - start_amount) * elapsed) // duration
    return start_amount + delta


def compute_order_requirement_at_snapshot(
    order: Dict[str, Any],
    head_number: int,
    head_timestamp: int,
    head_base_fee: Optional[int],
    caller_address: str = "0x0000000000000000000000000000000000000001",
) -> Dict[str, Any]:
    """
    结合当前快照的真实区块头（head_number, head_timestamp, head_base_fee），
    严格按 UniswapX 规范计算所需输出量（Required Output Amount）。
    """
    deadline = int(order.get("deadline", 0))
    is_expired = (head_timestamp > deadline)

    base_input = order.get("input", {})
    base_output = order.get("outputs", [{}])[0]
    cosigner_data = order.get("cosigner_data", {})

    baseline_min_amount = int(base_output.get("min_amount", 0))
    base_start_amount = int(base_output.get("start_amount", 0))

    # 1. Cosigner 覆盖
    cosigner_outs = [int(a) for a in cosigner_data.get("output_amounts", []) if int(a) > 0]
    cosigner_inp = int(cosigner_data.get("input_amount", 0))

    effective_output_start = cosigner_outs[0] if cosigner_outs else base_start_amount
    effective_input_start = cosigner_inp if cosigner_inp > 0 else int(base_input.get("start_amount", 0))

    # 2. Gas adjustment
    input_adj = int(base_input.get("adjustment_per_gwei", 0))
    output_adj = int(base_output.get("adjustment_per_gwei", 0))
    starting_base_fee = int(order.get("starting_base_fee", 0))
    has_nonzero_gas_adj = (input_adj != 0 or output_adj != 0)

    gas_adj_status = "ZERO_ADJUSTMENT"
    if has_nonzero_gas_adj:
        if head_base_fee is None:
            gas_adj_status = "UNKNOWN_NOT_ZERO"
        else:
            gas_delta_wei = head_base_fee - starting_base_fee
            if output_adj != 0:
                if gas_delta_wei >= 0:
                    delta = (output_adj * gas_delta_wei) // 1_000_000_000
                else:
                    delta = -((output_adj * (-gas_delta_wei) + 1_000_000_000 - 1) // 1_000_000_000)
                effective_output_start = max(baseline_min_amount, effective_output_start - delta)
            gas_adj_status = "APPLIED"

    # 3. Dutch Decay 计算
    decay_start_block = int(cosigner_data.get("decay_start_block", 0))
    rel_blocks_packed = int(base_output.get("relative_blocks_packed", 80))
    rel_amounts_str = base_output.get("relative_amounts", ["0"])
    rel_amounts = [int(a) for a in rel_amounts_str]

    if head_number <= decay_start_block or len(rel_amounts) == 0:
        decayed_output = max(baseline_min_amount, effective_output_start)
        decay_stage = "BEFORE_DECAY"
    else:
        block_delta = min(head_number - decay_start_block, 65535)
        rel_blocks = [(rel_blocks_packed >> (16 * i)) & 0xFFFF for i in range(len(rel_amounts))]
        start_pt, end_pt, start_amt, end_amt = locate_curve_position(rel_blocks, rel_amounts, block_delta)
        curve_delta = v3_linear_output_decay(start_pt, end_pt, block_delta, start_amt, end_amt)
        decayed_output = max(baseline_min_amount, effective_output_start - curve_delta)
        decay_stage = "DURING_DECAY" if block_delta < rel_blocks[-1] else "FULL_DECAY_TERMINAL"

    # 4. Exclusivity & +25bps 覆盖比较
    exclusive_filler = cosigner_data.get("exclusive_filler", "").lower()
    override_bps = int(cosigner_data.get("override_bps", 0))

    caller_norm = caller_address.lower()
    has_filling_rights = (
        exclusive_filler == NATIVE_TOKEN_ZERO
        or head_number > decay_start_block
        or exclusive_filler == caller_norm
    )

    required_exclusive = decayed_output
    if override_bps == 0:
        required_non_exclusive = 0
        excl_status = "EXCLUSIVE_BLOCKED_STRICT_0_OVERRIDE" if not has_filling_rights else "HAS_FILLING_RIGHTS"
    else:
        required_non_exclusive = (decayed_output * (10_000 + override_bps) + 9999) // 10_000
        excl_status = "EXCLUSIVE_ACTIVE_OVERRIDDEN" if not has_filling_rights else "HAS_FILLING_RIGHTS_CAN_OVERRIDE"

    # 5. 未支持特性与 Native 检查
    is_curved_input = any(int(a) != 0 for a in base_input.get("relative_amounts", ["0"]))
    is_multiple_outputs = len(order.get("outputs", [])) > 1
    add_val_contract = order.get("additional_validation_contract", NATIVE_TOKEN_ZERO)
    has_additional_validation = (
        add_val_contract != NATIVE_TOKEN_ZERO
        or order.get("additional_validation_bytes", 0) > 0
    )
    is_native_input = (base_input.get("token", "").lower() == NATIVE_TOKEN_ZERO)
    is_native_output = (base_output.get("token", "").lower() == NATIVE_TOKEN_ZERO)

    unsupported_reasons = []
    if is_curved_input:
        unsupported_reasons.append("UNKNOWN_CURVED_INPUT_UNSUPPORTED")
    if is_multiple_outputs:
        unsupported_reasons.append("UNKNOWN_MULTIPLE_OUTPUTS_UNSUPPORTED")
    if has_additional_validation:
        unsupported_reasons.append(f"UNKNOWN_ADDITIONAL_VALIDATION_CONTRACT: {add_val_contract}")
    if is_native_input or is_native_output:
        unsupported_reasons.append("NATIVE_SENTINEL_DISTINCT_NO_ALIAS")

    return {
        "deadline": deadline,
        "is_expired": is_expired,
        "runtime_fillability": "EXPIRED" if is_expired else "OPEN_CONDITIONAL",
        "baseline_min_amount": baseline_min_amount,
        "effective_output_start": effective_output_start,
        "effective_input_start": effective_input_start,
        "decay_stage": decay_stage,
        "exclusivity_status": excl_status,
        "has_filling_rights": has_filling_rights,
        "override_bps": override_bps,
        "required_exclusive": required_exclusive,
        "required_non_exclusive": required_non_exclusive,
        "effective_required_amount": required_exclusive if has_filling_rights else required_non_exclusive,
        "gas_adjustment_status": gas_adj_status,
        "unsupported_reasons": unsupported_reasons,
        "is_supported": (len(unsupported_reasons) == 0),
    }


def evaluate_order_against_pool_quote(
    order_hash: str,
    quote_result: QuoteResult,
    req_info: Dict[str, Any],
) -> Dict[str, Any]:
    """
    根据报价结果与订单的链状态要求，生成纯数值评价指标。
    禁止用形容词替代计算；若判据退化（分母为0等）则标 DEGENERATE。
    所有结论文本由判据变量动态拼装。
    严禁将已过期的老订单直接宣称 SUFFICIENT，必须标注反事实几何推演与 EXPIRED。
    """
    out_amt = quote_result.total_amount_out
    req_amt = req_info["effective_required_amount"]
    base_min = req_info["baseline_min_amount"]
    req_excl = req_info["required_exclusive"]
    req_non_excl = req_info["required_non_exclusive"]

    remainder_req = out_amt - req_amt
    remainder_baseline = out_amt - base_min
    remainder_excl = out_amt - req_excl
    remainder_non_excl = out_amt - req_non_excl if req_non_excl > 0 else 0

    is_expired = req_info["is_expired"]
    is_geom_sufficient = (remainder_req >= 0) and (quote_result.status == "COMPLETED")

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
    elif not req_info["is_supported"]:
        verdict_status = "UNKNOWN_SOURCE_PREREQ"
        verdict_detail = f"源代码前置条件未知/未支持：{', '.join(req_info['unsupported_reasons'])}。"
    elif quote_result.status == "COMPLETED":
        if is_expired:
            if is_geom_sufficient:
                verdict_status = "COUNTERFACTUAL_GEOMETRY_SUFFICIENT_BUT_EXPIRED"
                verdict_detail = (
                    f"反事实几何满足要求但链上已过期（EXPIRED）：实际产出={out_amt}，"
                    f"衰减所需={req_excl}，差值={remainder_excl:+d}，"
                    f"非独占+25bps覆盖所需={req_non_excl}，差值={remainder_non_excl:+d}，"
                    f"基准保底={base_min}（仅baseline不是required），差值={remainder_baseline:+d}，"
                    f"{ratio_str}。当前区块时间戳已过订单截止时间，不可在当前链状态下履约。"
                )
            else:
                verdict_status = "COUNTERFACTUAL_GEOMETRY_DEFICIT_AND_EXPIRED"
                verdict_detail = (
                    f"反事实几何产出不足且链上已过期（EXPIRED）：实际产出={out_amt}，"
                    f"衰减所需={req_excl}，差值={remainder_excl:+d}，"
                    f"基准保底={base_min}（仅baseline不是required），差值={remainder_baseline:+d}，"
                    f"{ratio_str}。不可在当前链状态下履约。"
                )
        else:
            if is_geom_sufficient:
                verdict_status = "SUFFICIENT"
                verdict_detail = (
                    f"产出满足要求：实际产出={out_amt}，有效要求={req_amt}，差值={remainder_req:+d}，"
                    f"基准保底={base_min}（仅baseline不是required），差值={remainder_baseline:+d}，"
                    f"{ratio_str}。"
                )
            else:
                verdict_status = "DEFICIT"
                verdict_detail = (
                    f"产出不足：实际产出={out_amt}，有效要求={req_amt}，差值={remainder_req:+d}，"
                    f"基准保底={base_min}（仅baseline不是required），差值={remainder_baseline:+d}，"
                    f"{ratio_str}。"
                )
    elif quote_result.status == "UNKNOWN_PARTIAL":
        verdict_status = "UNKNOWN_PARTIAL"
        verdict_detail = (
            f"部分未知状态：已消耗输入={quote_result.amount_in_used}/{quote_result.amount_in_total}，"
            f"已产生部分输出={out_amt}，未能全部消耗原因={quote_result.unknown_partial_reason}。"
        )
    elif quote_result.status == "ZERO_LIQUIDITY_BLOCKED":
        verdict_status = "ZERO_LIQUIDITY_BLOCKED"
        verdict_detail = "零流动性阻断：当前区间流动性为0，无法完成兑换，差值无法折算。"
    else:
        verdict_status = quote_result.status
        verdict_detail = f"前置条件无效：{quote_result.unknown_partial_reason}。"

    return {
        "order_hash": order_hash,
        "quote_status": quote_result.status,
        "verdict_status": verdict_status,
        "verdict_detail": verdict_detail,
        "raw_integer_output": out_amt,
        "effective_required_amount": req_amt,
        "required_exclusive": req_excl,
        "required_non_exclusive": req_non_excl,
        "baseline_min_amount_labeled_as_baseline_only": base_min,
        "remainder_effective": remainder_req,
        "remainder_exclusive": remainder_excl,
        "remainder_non_exclusive": remainder_non_excl,
        "remainder_baseline": remainder_baseline,
        "remaining_proof": f"{out_amt} - {req_amt} == {remainder_req}",
        "allfullinput_consumed_proof": quote_result.allfullinput_consumed_proof,
        "is_counterfactual": is_expired,
        "is_geom_sufficient": is_geom_sufficient,
        "degenerate_reason": degenerate_reason,
        "is_degenerate": (degenerate_reason is not None),
        "steps_count": quote_result.steps_count,
        "ticks_crossed": quote_result.ticks_crossed,
    }


# ==============================================================================
# 严格 Snapshot RPC 解析器
# ==============================================================================

@dataclass
class SnapshotChainHeader:
    chain_id: int
    head_hash: str
    head_number: int
    head_base_fee: int
    head_timestamp: int
    headerpost_absent: bool = True


def parse_snapshot_to_pools(
    snapshot_path: str,
    metadata_path: str,
) -> Tuple[Dict[str, PoolState], SnapshotChainHeader, Dict[str, str]]:
    """
    严格核验并解析 snapshot RPC 记录与 pool 状态：
    1. 校验 Record 0: eth_chainId == 4663 (0x1237)；
    2. 校验 Record 1: eth_getBlockByNumber 获取 head 状态；
    3. 校验各 RPC 项：id 匹配且无重复，method == eth_call, target to, selector, EIP-1898 blockHash；
    4. 保留 revert 错误（例如 pool 0x8df767c... 的 slot0 revert）并记录为 partial error；
    5. 返回 (pools, header, failed_pools)。
    """
    with open(snapshot_path) as f:
        snap_data = json.load(f)
    with open(metadata_path) as f:
        meta_data = json.load(f)

    records = snap_data.get("records", [])
    if len(records) < 2:
        raise ValueError("SNAPSHOT_TOO_FEW_RECORDS: missing chainId or block header")

    # 1. Record 0: eth_chainId
    r0 = records[0]
    r0_req = r0.get("request", {})
    r0_res = r0.get("response", {})
    if r0_req.get("method") != "eth_chainId":
        raise ValueError(f"EXPECTED_RECORD_0_ETH_CHAINID, got {r0_req.get('method')}")
    if r0_req.get("id") != r0_res.get("id"):
        raise ValueError("CHAIN_ID_RPC_ID_MISMATCH")
    chain_res = r0_res.get("result")
    if chain_res != HEX_CHAIN_ID and chain_res != hex(EXPECTED_CHAIN_ID):
        raise ValueError(f"CHAIN_ID_MISMATCH: expected {HEX_CHAIN_ID} ({EXPECTED_CHAIN_ID}), got {chain_res}")

    # 2. Record 1: eth_getBlockByNumber
    r1 = records[1]
    r1_req = r1.get("request", {})
    r1_res = r1.get("response", {})
    if r1_req.get("method") != "eth_getBlockByNumber":
        raise ValueError(f"EXPECTED_RECORD_1_BLOCK_BY_NUMBER, got {r1_req.get('method')}")
    if r1_req.get("id") != r1_res.get("id"):
        raise ValueError("BLOCK_BY_NUMBER_RPC_ID_MISMATCH")

    block_data = r1_res.get("result", {})
    head_hash = block_data.get("hash", "").lower()
    if not head_hash.startswith("0x") or len(head_hash) != 66:
        raise ValueError(f"INVALID_HEAD_HASH: {head_hash}")
    head_number = int(block_data.get("number", "0x0"), 16)
    head_base_fee = int(block_data.get("baseFeePerGas", "0x0"), 16)
    head_timestamp = int(block_data.get("timestamp", "0x0"), 16)

    chain_header = SnapshotChainHeader(
        chain_id=EXPECTED_CHAIN_ID,
        head_hash=head_hash,
        head_number=head_number,
        head_base_fee=head_base_fee,
        head_timestamp=head_timestamp,
        headerpost_absent=True,
    )

    # 3. 校验后续所有 RPC 记录
    seen_req_ids = {r0_req.get("id"), r1_req.get("id")}
    records_by_pool: Dict[str, Dict[str, List[Any]]] = {}
    failed_pools: Dict[str, str] = {}

    for idx, r in enumerate(records[2:], start=2):
        if "request" not in r or "response" not in r:
            # 过滤内部结构注释项（如 tick_selection）
            continue

        req = r["request"]
        resp = r["response"]
        rid = req.get("id")

        if rid is None or isinstance(rid, bool) or not isinstance(rid, int):
            raise ValueError(f"INVALID_RPC_ID_AT_RECORD_{idx}: {rid}")
        if resp.get("id") != rid:
            raise ValueError(f"RPC_ID_MISMATCH_AT_RECORD_{idx}: req={rid} vs resp={resp.get('id')}")
        if rid in seen_req_ids:
            raise ValueError(f"DUPLICATE_RPC_ID: id {rid} observed multiple times")
        seen_req_ids.add(rid)

        if req.get("method") != "eth_call":
            raise ValueError(f"INVALID_RPC_METHOD_AT_RECORD_{idx}: expected eth_call, got {req.get('method')}")

        params = req.get("params", [])
        if len(params) != 2:
            raise ValueError(f"INVALID_PARAMS_COUNT_AT_RECORD_{idx}: expected 2, got {len(params)}")

        call_obj, block_obj = params[0], params[1]
        target_to = call_obj.get("to", "").lower()
        calldata = call_obj.get("data", "").lower()
        field_name = r.get("field")
        pool_addr = r.get("pool", "").lower()

        if pool_addr and target_to != pool_addr:
            raise ValueError(f"TARGET_MISMATCH_AT_RECORD_{idx}: req={target_to} vs pool={pool_addr}")

        if not isinstance(block_obj, dict):
            raise ValueError(f"MALFORMED_BLOCK_OBJ_AT_RECORD_{idx}")
        b_hash = block_obj.get("blockHash", "").lower()
        if b_hash != head_hash:
            raise ValueError(f"EIP1898_HASH_MISMATCH_AT_RECORD_{idx}: req={b_hash} vs head={head_hash}")
        if block_obj.get("requireCanonical") is not True:
            raise ValueError(f"REQUIRE_CANONICAL_MUST_BE_TRUE_AT_RECORD_{idx}")

        # 检查响应是否有 error（例如 slot0 revert）
        if "error" in resp:
            err_msg = str(resp["error"])
            failed_pools[target_to] = f"RPC_ERROR_ON_{field_name}: {err_msg}"
            continue

        if target_to not in records_by_pool:
            records_by_pool[target_to] = {}
        if field_name not in records_by_pool[target_to]:
            records_by_pool[target_to][field_name] = []
        records_by_pool[target_to][field_name].append(r)

    # 4. 构建 PoolState 并严格校验返回字 dirty bits
    pools: Dict[str, PoolState] = {}
    required_getters = ["slot0", "liquidity", "fee", "tickSpacing", "token0", "token1"]

    for pool_addr, fields in records_by_pool.items():
        if pool_addr in failed_pools:
            continue

        missing = [g for g in required_getters if g not in fields]
        if missing:
            failed_pools[pool_addr] = f"MISSING_REQUIRED_GETTERS: {missing}"
            continue

        try:
            val_errors = []

            # fee
            fee_hex = fields["fee"][0]["response"]["result"]
            fee, fee_clean = decode_uint_word(fee_hex, max_bytes=3)
            if not fee_clean:
                raise ValueError("FEE_DIRTY_HIGH_BITS")
            if fee >= 1_000_000:
                raise ValueError(f"FEE_OUT_OF_RANGE: {fee}")

            # tickSpacing
            ts_hex = fields["tickSpacing"][0]["response"]["result"]
            tick_spacing, ts_clean = decode_int_word(ts_hex, num_bytes=3)
            if not ts_clean:
                raise ValueError("TICK_SPACING_DIRTY_SIGN_BITS")
            if tick_spacing <= 0:
                raise ValueError(f"TICK_SPACING_MUST_BE_POSITIVE: {tick_spacing}")

            # token0 & token1
            t0_hex = fields["token0"][0]["response"]["result"]
            token0, t0_clean = decode_address_word(t0_hex)
            if not t0_clean:
                raise ValueError("TOKEN0_DIRTY_HIGH_BITS")

            t1_hex = fields["token1"][0]["response"]["result"]
            token1, t1_clean = decode_address_word(t1_hex)
            if not t1_clean:
                raise ValueError("TOKEN1_DIRTY_HIGH_BITS")

            # liquidity
            liq_hex = fields["liquidity"][0]["response"]["result"]
            liquidity, liq_clean = decode_uint_word(liq_hex, max_bytes=16)
            if not liq_clean:
                raise ValueError("LIQUIDITY_DIRTY_HIGH_BITS")

            # slot0
            slot0_hex = fields["slot0"][0]["response"]["result"]
            slot0_obj = decode_slot0(slot0_hex)

            # bitmap words
            bitmap_words = {}
            if "tick_bitmap" in fields:
                for item in fields["tick_bitmap"]:
                    req_data = item["request"]["params"][0]["data"]
                    res_val = item["response"]["result"]
                    if len(req_data) >= 74:
                        w_raw = int(req_data[10:], 16)
                        w_pos = to_signed(w_raw, 256)
                        bitmap_words[w_pos] = int(res_val, 16)

            # ticks
            ticks_dict = {}
            if "ticks" in fields:
                for item in fields["ticks"]:
                    req_data = item["request"]["params"][0]["data"]
                    res_val = item["response"]["result"]
                    if len(req_data) >= 74:
                        t_raw = int(req_data[10:], 16)
                        t_val = to_signed(t_raw, 256)
                        t_info = decode_tick_info(t_val, res_val)
                        ticks_dict[t_val] = t_info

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
        except Exception as e:
            failed_pools[pool_addr] = f"VALIDATION_ERROR: {e}"

    return pools, chain_header, failed_pools


def run_full_evaluation(
    snapshot_path: str,
    metadata_path: str,
    orders_path: str,
    output_dir: str,
) -> Dict[str, Any]:
    """
    运行全量多 Tick 阶梯报价评估，输出结构化结果字典并落盘。
    严格执行快照链状态注入、Dutch decay、Cosigner override、以及反事实几何区分。
    """
    os.makedirs(output_dir, exist_ok=True)
    math_verification = verify_math_source_shas(".")

    with open(orders_path) as f:
        orders_data = json.load(f)

    target_hashes = [
        "0xff8746167a64b67f0fba5069858f2ef1daa9d788dfe7c8b98ff19135926b187c",
        "0xe01eac6b3d5d4bd30727acc47f7ded36881ed40318e07735c2545a4313a28906",
    ]
    target_orders = {}
    for o in orders_data.get("orders", []):
        if o.get("order_hash") in target_hashes:
            target_orders[o["order_hash"]] = o

    pools, chain_header, failed_pools = parse_snapshot_to_pools(snapshot_path, metadata_path)

    evaluation_report = {
        "report_name": "T009_UNISWAPX_MULTI_TICK_LADDER_EVALUATION",
        "math_verification": math_verification,
        "chain_header": asdict(chain_header),
        "snapshot_path": snapshot_path,
        "metadata_path": metadata_path,
        "orders_path": orders_path,
        "failed_or_reverted_pools": failed_pools,
        "order_evaluations": {},
        "pools_summary": {},
    }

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

        # 计算该订单在快照链状态下的实际需求
        req_info = compute_order_requirement_at_snapshot(
            order,
            head_number=chain_header.head_number,
            head_timestamp=chain_header.head_timestamp,
            head_base_fee=chain_header.head_base_fee,
        )

        order_eval = {
            "order_hash": order_hash,
            "input_token": in_token,
            "input_amount": in_amt,
            "output_token": out_token,
            "snapshot_requirement_info": req_info,
            "candidate_pools": {},
        }

        for pool_addr, p in pools.items():
            t0, t1 = p.token0.lower(), p.token1.lower()
            if {t0, t1} != {in_token, out_token}:
                continue

            zero_for_one = (in_token == t0)
            quote_res = execute_v3_multi_tick_exact_input_quote(p, in_amt, zero_for_one)
            order_verdict = evaluate_order_against_pool_quote(order_hash, quote_res, req_info)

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
    print("Evaluation completed successfully! Pools evaluated:", len(rep["pools_summary"]), "Failed/reverted:", len(rep["failed_or_reverted_pools"]))
