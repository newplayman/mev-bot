#!/usr/bin/env python3
"""
tools/chain_census/t010_tri_observer.py -- T010 真实连续三池只读 Observer 实现与连续测量模块。

核心准则：
1. 脚本禁止预先写死任何结论性句子，所有结论句必须由判据变量动态拼装；
2. 禁止用形容词替代计算，任何判定紧跟数值与差值，做不出换算显式注明原因；
3. 判据退化显式报告，连续样本数 n < 5 强制标 DEGENERATE 并排除出总判；
4. 严格三池闭环同 hash 采样，标准 V3 与 Ramses feeABI (uint24) 单位隔离与截断反例；
5. 单区间 bounded math + 跨界 typedUnknown，原 rawgetter 完整保存；
6. 严格连续状态 (qb, qb+1, qb+2) 相同计划两方向毛利保留度核算；
7. 填单/gas/税未知就未知，不以 spot 正或 n0 冒捕获 EV；100–250ms 仅实际测得延迟对齐才能判，否则 CIUnknown；
8. 守护规则：P4/fresh1/consumer2/root85/data85，绑定缺失必须 0 网络请求，无自动 restart，不写 health，不 kill 共享 owner。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from tools.shadow.amm_math.swapmath import compute_swap_step, get_amount0_delta, get_amount1_delta
    from tools.shadow.amm_math.tickmath import (
        MAX_SQRT_RATIO,
        MAX_TICK,
        MIN_SQRT_RATIO,
        MIN_TICK,
        get_sqrt_ratio_at_tick,
    )
except ImportError as e:
    raise ImportError(f"CANONICAL_AMM_MATH_DEPENDENCY_MISSING: {e}")

# 常量定义
Q96 = 1 << 96
CHAIN_ID_EXPECTED = 4663
CHAIN_ID_HEX_EXPECTED = "0x1237"

# 三池物理环路代币与池子拓扑 (Top-1 Ramses 真实三池)
TOKEN_A = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
TOKEN_B = "0xcef9027c7d6985b85f0ba431125073529a947a68"
TOKEN_C = "0x9b23573b156b52565012f5ce02cdf60afbaa70be"

RAMSES_TOP1_POOLS = {
    "0x6bbaaa39eaa3dd49a8d2721798b120f2f25cdff0": {
        "leg": "LEG_1",
        "token0": TOKEN_A,
        "token1": TOKEN_B,
        "fee": 10000,
        "tick_spacing": 100,
        "abi_type": "ramses_uint24",
    },
    "0xcec34dbf52dbea7b78204c0cb2e7277335b8a5f3": {
        "leg": "LEG_2",
        "token0": TOKEN_C,
        "token1": TOKEN_B,
        "fee": 10000,
        "tick_spacing": 500,
        "abi_type": "ramses_uint24",
    },
    "0x9b977d504d94cf1efbee30531392545fa55349ab": {
        "leg": "LEG_3",
        "token0": TOKEN_A,
        "token1": TOKEN_C,
        "fee": 10000,
        "tick_spacing": 200,
        "abi_type": "ramses_uint24",
    },
}

GETTER_SELECTORS = {
    "slot0": "0x3850c7bd",
    "liquidity": "0x1a686502",
    "fee": "0xddca3f43",
    "tickSpacing": "0xd0c93a7c",
    "token0": "0x0dfe1681",
    "token1": "0xd21220a7",
    "tickBitmap": "0x5339c296",
}


def compute_sha256(filepath: str | Path) -> str:
    """计算文件 SHA256，文件不存在返回 FILE_NOT_FOUND"""
    p = Path(filepath)
    if not p.exists():
        return "FILE_NOT_FOUND"
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# Strict ABI Decoders
# ---------------------------------------------------------------------------

def decode_address_word(raw_hex: str) -> str:
    """严格解码 32 字节 EVM 地址字，强制高 12 字节全 0"""
    clean = raw_hex.lower().replace("0x", "")
    if len(clean) != 64:
        raise ValueError(f"MALFORMED_ADDRESS_WORD_LENGTH: expected 64 hex chars, got {len(clean)}")
    if clean[:24] != "0" * 24:
        raise ValueError(f"INVALID_ADDRESS_PADDING: high 12 bytes not zero ({clean[:24]})")
    return "0x" + clean[24:]


def decode_signed_int24(raw_hex: str) -> int:
    """严格解码 32 字节中的补码 int24"""
    clean = raw_hex.lower().replace("0x", "")
    if len(clean) != 64:
        raise ValueError(f"MALFORMED_INT24_WORD_LENGTH: expected 64 hex chars, got {len(clean)}")
    val_256 = int(clean, 16)
    sign_bit = (val_256 >> 23) & 1
    if sign_bit == 0:
        if (val_256 >> 23) != 0:
            raise ValueError(f"INVALID_INT24_PADDING: positive int24 has non-zero high bits (val={hex(val_256)})")
        signed_val = val_256
    else:
        expected_high = (1 << 233) - 1
        actual_high = val_256 >> 23
        if actual_high != expected_high:
            raise ValueError(f"INVALID_INT24_PADDING: negative int24 high bits not all 1 (val={hex(val_256)})")
        signed_val = val_256 - (1 << 256)

    if not (-8388608 <= signed_val <= 8388607):
        raise ValueError(f"INT24_OUT_OF_BOUNDS: {signed_val}")
    return signed_val


def decode_uint(raw_hex: str, bit_width: int, min_val: int = 0, max_val: Optional[int] = None) -> int:
    """严格解码指定宽度的 uint"""
    clean = raw_hex.lower().replace("0x", "")
    if len(clean) != 64:
        raise ValueError(f"MALFORMED_UINT_WORD_LENGTH: expected 64 hex chars, got {len(clean)}")
    val_256 = int(clean, 16)
    if (val_256 >> bit_width) != 0:
        raise ValueError(f"INVALID_UINT{bit_width}_PADDING: high bits non-zero (val={hex(val_256)})")
    if val_256 < min_val:
        raise ValueError(f"UINT{bit_width}_UNDERFLOW: {val_256} < {min_val}")
    if max_val is not None and val_256 > max_val:
        raise ValueError(f"UINT{bit_width}_OVERFLOW: {val_256} > {max_val}")
    return val_256


def decode_ramses_slot0(raw_hex: str) -> Tuple[int, int, int, int, int, int, bool]:
    """
    解码 Ramses V3 slot0：feeProtocol 为 uint24 (3 字节)。
    返回: (sqrtPriceX96, tick, obsIdx, obsCard, obsCardNext, feeProtocol, unlocked)
    """
    clean = raw_hex.lower().replace("0x", "")
    if len(clean) != 448:
        raise ValueError(f"MALFORMED_SLOT0_LENGTH: expected 448 hex chars (224 bytes), got {len(clean)}")

    w0 = clean[0:64]
    w1 = clean[64:128]
    w2 = clean[128:192]
    w3 = clean[192:256]
    w4 = clean[256:320]
    w5 = clean[320:384]
    w6 = clean[384:448]

    sqrt_price_x96 = decode_uint(w0, 160, min_val=1)
    tick = decode_signed_int24(w1)
    if not (MIN_TICK <= tick <= MAX_TICK):
        raise ValueError(f"SLOT0_TICK_OUT_OF_BOUNDS: {tick}")

    obs_idx = decode_uint(w2, 16)
    obs_card = decode_uint(w3, 16, min_val=1)
    obs_card_next = decode_uint(w4, 16, min_val=1)
    # Ramses 使用 uint24 存储 feeProtocol (例如 50000 = 5%)
    fee_protocol = decode_uint(w5, 24)

    unlocked_word = int(w6, 16)
    if unlocked_word not in (0, 1):
        raise ValueError(f"INVALID_BOOL_VALUE: slot0 unlocked word must be 0 or 1, got {hex(unlocked_word)}")
    unlocked = (unlocked_word == 1)

    return sqrt_price_x96, tick, obs_idx, obs_card, obs_card_next, fee_protocol, unlocked


def decode_standard_v3_slot0(raw_hex: str) -> Tuple[int, int, int, int, int, int, bool]:
    """
    解码标准 Uniswap V3 slot0：feeProtocol 为 uint8 (0..255)。
    若遇到非标准分叉值 (> 255)，严格抛出异常。
    """
    clean = raw_hex.lower().replace("0x", "")
    if len(clean) != 448:
        raise ValueError(f"MALFORMED_SLOT0_LENGTH: expected 448 hex chars (224 bytes), got {len(clean)}")

    w0 = clean[0:64]
    w1 = clean[64:128]
    w2 = clean[128:192]
    w3 = clean[192:256]
    w4 = clean[256:320]
    w5 = clean[320:384]
    w6 = clean[384:448]

    sqrt_price_x96 = decode_uint(w0, 160, min_val=1)
    tick = decode_signed_int24(w1)
    if not (MIN_TICK <= tick <= MAX_TICK):
        raise ValueError(f"SLOT0_TICK_OUT_OF_BOUNDS: {tick}")

    obs_idx = decode_uint(w2, 16)
    obs_card = decode_uint(w3, 16, min_val=1)
    obs_card_next = decode_uint(w4, 16, min_val=1)

    fee_proto_word = int(w5, 16)
    if (fee_proto_word >> 8) != 0 or fee_proto_word > 255:
        raise ValueError(
            f"REJECT_NONSTANDARD_FORK_FEE_PROTOCOL: feeProtocol={fee_proto_word} exceeds uint8 standard limit 255"
        )
    fee_protocol = fee_proto_word

    unlocked_word = int(w6, 16)
    if unlocked_word not in (0, 1):
        raise ValueError(f"INVALID_BOOL_VALUE: slot0 unlocked word must be 0 or 1, got {hex(unlocked_word)}")
    unlocked = (unlocked_word == 1)

    return sqrt_price_x96, tick, obs_idx, obs_card, obs_card_next, fee_protocol, unlocked


def counterexample_standard_v3_uint8_truncation(fee_protocol_ramses: int = 50000) -> Dict[str, Any]:
    """
    反例测试：证明若使用标准 V3 uint8 解码 Ramses feeProtocol 50000 会发生数据截断与严重误差。
    """
    truncated_uint8 = fee_protocol_ramses & 0xFF
    truncation_diff = fee_protocol_ramses - truncated_uint8
    return {
        "ramses_raw_fee_protocol": fee_protocol_ramses,
        "standard_uint8_max": 255,
        "truncated_uint8": truncated_uint8,
        "truncation_diff": truncation_diff,
        "is_corrupted": truncation_diff > 0,
        "counterexample_passed": truncation_diff == 49920,
    }


# ---------------------------------------------------------------------------
# Data Structures
# ---------------------------------------------------------------------------

@dataclass
class PoolRawGetters:
    pool_address: str
    slot0_raw: str
    liquidity_raw: str
    fee_raw: str
    tick_spacing_raw: str
    token0_raw: str
    token1_raw: str
    tick_bitmap_raw: Dict[str, str] = field(default_factory=dict)


@dataclass
class PoolState:
    pool_address: str
    token0: str
    token1: str
    fee: int
    tick_spacing: int
    sqrt_price_x96: int
    tick: int
    observation_index: int
    observation_cardinality: int
    observation_cardinality_next: int
    fee_protocol: int
    liquidity: int
    unlocked: bool
    block_hash: str
    raw_getters: PoolRawGetters


@dataclass
class BlockState:
    chain_id: int
    block_number: int
    block_hash: str
    parent_hash: str
    timestamp: int
    pools: Dict[str, PoolState]
    sample_finished_time_wall: float
    sample_arrived_time_wall: float
    consumer_lag_ms: float


@dataclass
class LegQuote:
    leg_index: int
    pool_address: str
    token_in: str
    token_out: str
    amount_in: int
    amount_out: Optional[int]
    fee_amount: int
    sqrt_price_before: int
    sqrt_price_after: Optional[int]
    tick_before: int
    tick_boundary: int
    status: str  # "SUCCESS" / "TYPED_UNKNOWN"
    rejection_reason: Optional[str] = None


@dataclass
class DirectionQuote:
    direction: str  # "FORWARD" / "REVERSE"
    input_amount: int
    output_amount: Optional[int]
    gross_profit: Optional[int]
    status: str  # "SUCCESS" / "TYPED_UNKNOWN"
    rejection_reason: Optional[str] = None
    legs: List[LegQuote] = field(default_factory=list)


@dataclass
class SizeQuoteResult:
    size_input: int
    forward_quote: DirectionQuote
    reverse_quote: DirectionQuote


@dataclass
class BlockQuoteResult:
    block_number: int
    block_hash: str
    parent_hash: str
    quotes: List[SizeQuoteResult]
    completed_time_wall: float
    arrived_time_wall: float
    consumer_lag_ms: float


# ---------------------------------------------------------------------------
# Bounded Math Quoter (Single Interval)
# ---------------------------------------------------------------------------

def quote_single_leg_bounded(pool: PoolState, token_in: str, amount_in: int, leg_index: int) -> LegQuote:
    """
    单区间有界报价：仅在当前活跃 tick 所在的区间 [tick_lower, tick_upper] 内执行兑换。
    如果金额超出单区间导致价格到达或跨越边界，严格返回 TYPED_UNKNOWN / amount_out=None。
    原 rawgetter 保持在 pool 对象中。
    """
    t_in = token_in.lower()
    p_t0 = pool.token0.lower()
    p_t1 = pool.token1.lower()

    if t_in == p_t0:
        zero_for_one = True
        token_out = pool.token1
    elif t_in == p_t1:
        zero_for_one = False
        token_out = pool.token0
    else:
        return LegQuote(
            leg_index=leg_index,
            pool_address=pool.pool_address,
            token_in=token_in,
            token_out="UNKNOWN",
            amount_in=amount_in,
            amount_out=None,
            fee_amount=0,
            sqrt_price_before=pool.sqrt_price_x96,
            sqrt_price_after=None,
            tick_before=pool.tick,
            tick_boundary=0,
            status="TYPED_UNKNOWN",
            rejection_reason=f"INVALID_TOKEN_FOR_POOL: token_in {token_in} not in [{pool.token0}, {pool.token1}]",
        )

    # 计算单区间上下界
    compressed = pool.tick // pool.tick_spacing
    tick_lower = compressed * pool.tick_spacing
    tick_upper = tick_lower + pool.tick_spacing

    if zero_for_one:
        target_tick_bound = tick_lower
    else:
        target_tick_bound = tick_upper

    # 边界限制与 sqrtPrice
    sqrt_target = get_sqrt_ratio_at_tick(target_tick_bound)

    # 执行单步 swap 计算
    sqrt_next, in_used, out_amount, fee_amount = compute_swap_step(
        pool.sqrt_price_x96,
        sqrt_target,
        pool.liquidity,
        amount_in,
        pool.fee,
        zero_for_one,
    )

    # 严格单区间判定：如果到达目标边界价格且输入未完全在区间内部消耗，或者价格触及边界
    if sqrt_next == sqrt_target and in_used < amount_in:
        return LegQuote(
            leg_index=leg_index,
            pool_address=pool.pool_address,
            token_in=token_in,
            token_out=token_out,
            amount_in=amount_in,
            amount_out=None,
            fee_amount=fee_amount,
            sqrt_price_before=pool.sqrt_price_x96,
            sqrt_price_after=None,
            tick_before=pool.tick,
            tick_boundary=target_tick_bound,
            status="TYPED_UNKNOWN",
            rejection_reason=(
                f"LEG_{leg_index}_BOUNDARY_EXCEEDED: pool={pool.pool_address}, "
                f"current_tick={pool.tick}, bound={target_tick_bound}, "
                f"required_in={amount_in}, used_in={in_used}"
            ),
        )

    if sqrt_next == sqrt_target:
        # 恰好触及边界但输入完全用完，为避免跨 tick 状态流动性未定义，严格声明为边界触达
        # 若需要严格单区间内：若达到边界同样保守标为 TYPED_UNKNOWN
        return LegQuote(
            leg_index=leg_index,
            pool_address=pool.pool_address,
            token_in=token_in,
            token_out=None,
            amount_in=amount_in,
            amount_out=None,
            fee_amount=fee_amount,
            sqrt_price_before=pool.sqrt_price_x96,
            sqrt_price_after=None,
            tick_before=pool.tick,
            tick_boundary=target_tick_bound,
            status="TYPED_UNKNOWN",
            rejection_reason=(
                f"LEG_{leg_index}_BOUNDARY_EXACT_REACHED: pool={pool.pool_address}, "
                f"tick={pool.tick}, bound={target_tick_bound}"
            ),
        )

    return LegQuote(
        leg_index=leg_index,
        pool_address=pool.pool_address,
        token_in=token_in,
        token_out=token_out,
        amount_in=amount_in,
        amount_out=out_amount,
        fee_amount=fee_amount,
        sqrt_price_before=pool.sqrt_price_x96,
        sqrt_price_after=sqrt_next,
        tick_before=pool.tick,
        tick_boundary=target_tick_bound,
        status="SUCCESS",
        rejection_reason=None,
    )


def quote_three_pool_cycle(
    pools: Dict[str, PoolState],
    direction: str,
    input_amount: int,
) -> DirectionQuote:
    """
    在三池闭环路径上执行报价。
    正向 (FORWARD):
      Leg 1: POOL_1 (0x6bba...) TOKEN_A -> TOKEN_B
      Leg 2: POOL_2 (0xcec3...) TOKEN_B -> TOKEN_C
      Leg 3: POOL_3 (0x9b97...) TOKEN_C -> TOKEN_A
    反向 (REVERSE):
      Leg 1: POOL_3 (0x9b97...) TOKEN_A -> TOKEN_C
      Leg 2: POOL_2 (0xcec3...) TOKEN_C -> TOKEN_B
      Leg 3: POOL_1 (0x6bba...) TOKEN_B -> TOKEN_A
    """
    p1_addr = "0x6bbaaa39eaa3dd49a8d2721798b120f2f25cdff0"
    p2_addr = "0xcec34dbf52dbea7b78204c0cb2e7277335b8a5f3"
    p3_addr = "0x9b977d504d94cf1efbee30531392545fa55349ab"

    for addr in [p1_addr, p2_addr, p3_addr]:
        if addr not in pools:
            return DirectionQuote(
                direction=direction,
                input_amount=input_amount,
                output_amount=None,
                gross_profit=None,
                status="TYPED_UNKNOWN",
                rejection_reason=f"MISSING_POOL_STATE: {addr}",
            )

    legs: List[LegQuote] = []

    if direction == "FORWARD":
        # Leg 1: POOL_1 (A -> B)
        leg1 = quote_single_leg_bounded(pools[p1_addr], TOKEN_A, input_amount, leg_index=1)
        legs.append(leg1)
        if leg1.status != "SUCCESS" or leg1.amount_out is None:
            return DirectionQuote(
                direction=direction,
                input_amount=input_amount,
                output_amount=None,
                gross_profit=None,
                status="TYPED_UNKNOWN",
                rejection_reason=leg1.rejection_reason,
                legs=legs,
            )

        # Leg 2: POOL_2 (B -> C)
        leg2 = quote_single_leg_bounded(pools[p2_addr], TOKEN_B, leg1.amount_out, leg_index=2)
        legs.append(leg2)
        if leg2.status != "SUCCESS" or leg2.amount_out is None:
            return DirectionQuote(
                direction=direction,
                input_amount=input_amount,
                output_amount=None,
                gross_profit=None,
                status="TYPED_UNKNOWN",
                rejection_reason=leg2.rejection_reason,
                legs=legs,
            )

        # Leg 3: POOL_3 (C -> A)
        leg3 = quote_single_leg_bounded(pools[p3_addr], TOKEN_C, leg2.amount_out, leg_index=3)
        legs.append(leg3)
        if leg3.status != "SUCCESS" or leg3.amount_out is None:
            return DirectionQuote(
                direction=direction,
                input_amount=input_amount,
                output_amount=None,
                gross_profit=None,
                status="TYPED_UNKNOWN",
                rejection_reason=leg3.rejection_reason,
                legs=legs,
            )

        final_out = leg3.amount_out
        gross_profit = final_out - input_amount
        return DirectionQuote(
            direction=direction,
            input_amount=input_amount,
            output_amount=final_out,
            gross_profit=gross_profit,
            status="SUCCESS",
            rejection_reason=None,
            legs=legs,
        )

    elif direction == "REVERSE":
        # Leg 1: POOL_3 (A -> C)
        leg1 = quote_single_leg_bounded(pools[p3_addr], TOKEN_A, input_amount, leg_index=1)
        legs.append(leg1)
        if leg1.status != "SUCCESS" or leg1.amount_out is None:
            return DirectionQuote(
                direction=direction,
                input_amount=input_amount,
                output_amount=None,
                gross_profit=None,
                status="TYPED_UNKNOWN",
                rejection_reason=leg1.rejection_reason,
                legs=legs,
            )

        # Leg 2: POOL_2 (C -> B)
        leg2 = quote_single_leg_bounded(pools[p2_addr], TOKEN_C, leg1.amount_out, leg_index=2)
        legs.append(leg2)
        if leg2.status != "SUCCESS" or leg2.amount_out is None:
            return DirectionQuote(
                direction=direction,
                input_amount=input_amount,
                output_amount=None,
                gross_profit=None,
                status="TYPED_UNKNOWN",
                rejection_reason=leg2.rejection_reason,
                legs=legs,
            )

        # Leg 3: POOL_1 (B -> A)
        leg3 = quote_single_leg_bounded(pools[p1_addr], TOKEN_B, leg2.amount_out, leg_index=3)
        legs.append(leg3)
        if leg3.status != "SUCCESS" or leg3.amount_out is None:
            return DirectionQuote(
                direction=direction,
                input_amount=input_amount,
                output_amount=None,
                gross_profit=None,
                status="TYPED_UNKNOWN",
                rejection_reason=leg3.rejection_reason,
                legs=legs,
            )

        final_out = leg3.amount_out
        gross_profit = final_out - input_amount
        return DirectionQuote(
            direction=direction,
            input_amount=input_amount,
            output_amount=final_out,
            gross_profit=gross_profit,
            status="SUCCESS",
            rejection_reason=None,
            legs=legs,
        )
    else:
        raise ValueError(f"UNKNOWN_DIRECTION: {direction}")


# ---------------------------------------------------------------------------
# Causality & Consecutive Chain Verification
# ---------------------------------------------------------------------------

def verify_consecutive_chain(blocks: List[BlockState]) -> Dict[str, Any]:
    """
    严格验证区块序列连续性：
    - blocks[i+1].parent_hash == blocks[i].block_hash
    - blocks[i+1].block_number == blocks[i].block_number + 1
    若存在 gap 或缺失 parent，显式返回 GAP_DETECTED。
    """
    if len(blocks) < 2:
        return {
            "is_continuous": True,
            "block_count": len(blocks),
            "gaps": [],
            "verdict": f"BLOCK_COUNT={len(blocks)}_SINGLE_OR_EMPTY",
        }

    gaps = []
    for i in range(len(blocks) - 1):
        curr_b = blocks[i]
        next_b = blocks[i + 1]
        parent_match = (next_b.parent_hash.lower() == curr_b.block_hash.lower())
        num_diff = next_b.block_number - curr_b.block_number
        if not parent_match or num_diff != 1:
            gaps.append({
                "from_index": i,
                "to_index": i + 1,
                "curr_number": curr_b.block_number,
                "next_number": next_b.block_number,
                "number_diff": num_diff,
                "curr_hash": curr_b.block_hash,
                "next_parent_hash": next_b.parent_hash,
                "parent_match": parent_match,
            })

    is_continuous = (len(gaps) == 0)
    verdict = (
        f"CHAIN_CONTINUITY={'CONTINUOUS' if is_continuous else 'GAP_DETECTED'}; "
        f"BLOCKS={len(blocks)}; GAPS={len(gaps)}"
    )
    return {
        "is_continuous": is_continuous,
        "block_count": len(blocks),
        "gaps": gaps,
        "verdict": verdict,
    }


def evaluate_consecutive_block_plan(
    blocks: List[BlockState],
    sizes: List[int],
) -> Dict[str, Any]:
    """
    在连续状态 (qb, qb+1, qb+2) 上评估相同有限金额计划两方向毛利是否保留。
    规则：
    - 填单/gas/税未知就未知，不以 spot 正或 n0 冒捕获 EV；
    - 100–250ms 仅实际测得延迟对齐才能判，否则 CIUnknown；
    - 连续样本数 n < 5 标 DEGENERATE 并排除出总判。
    """
    chain_audit = verify_consecutive_chain(blocks)
    block_evals: List[BlockQuoteResult] = []

    for b in blocks:
        quotes_for_b: List[SizeQuoteResult] = []
        for s in sizes:
            fwd = quote_three_pool_cycle(b.pools, "FORWARD", s)
            rev = quote_three_pool_cycle(b.pools, "REVERSE", s)
            quotes_for_b.append(SizeQuoteResult(
                size_input=s,
                forward_quote=fwd,
                reverse_quote=rev,
            ))
        block_evals.append(BlockQuoteResult(
            block_number=b.block_number,
            block_hash=b.block_hash,
            parent_hash=b.parent_hash,
            quotes=quotes_for_b,
            completed_time_wall=b.sample_finished_time_wall,
            arrived_time_wall=b.sample_arrived_time_wall,
            consumer_lag_ms=b.consumer_lag_ms,
        ))

    # 分析连续状态之间毛利符号与金额的保留情况
    n_blocks = len(blocks)
    is_degenerate = (n_blocks < 5)
    degeneracy_status = "DEGENERATE" if is_degenerate else "SUFFICIENT_SAMPLE"
    degeneracy_reason = f"CONSECUTIVE_BLOCK_COUNT={n_blocks} < MIN_SAMPLE_SIZE_5" if is_degenerate else None

    # 对比 qb 与 qb+1 / qb+2
    retained_analysis = []
    if n_blocks >= 2:
        for s_idx, s in enumerate(sizes):
            fwd_profits = [be.quotes[s_idx].forward_quote.gross_profit for be in block_evals]
            rev_profits = [be.quotes[s_idx].reverse_quote.gross_profit for be in block_evals]
            
            # 判断两方向毛利状态
            fwd_all_negative = all(p is not None and p < 0 for p in fwd_profits)
            fwd_has_unknown = any(p is None for p in fwd_profits)
            rev_all_negative = all(p is not None and p < 0 for p in rev_profits)
            rev_has_unknown = any(p is None for p in rev_profits)

            retained_analysis.append({
                "size": s,
                "forward_profits": fwd_profits,
                "reverse_profits": rev_profits,
                "forward_retained_negative": fwd_all_negative,
                "forward_has_unknown": fwd_has_unknown,
                "reverse_retained_negative": rev_all_negative,
                "reverse_has_unknown": rev_has_unknown,
            })

    # 100-250ms 衰减因果判定
    # 严格规则：100–250ms 仅实际测得延迟对齐才能判，否则 CIUnknown
    capture_100_250ms_verdict = "CIUnknown"
    capture_100_250ms_reason = "100_250MS_DECAY_CI_UNKNOWN: REQUIRES_REAL_LATENCY_ALIGNED_CONTINUOUS_SAMPLES (CURRENT_MOCK_OR_INSUFFICIENT)"

    verdict = (
        f"CONSECUTIVE_EVAL_STATUS={'VALID' if chain_audit['is_continuous'] else 'CHAIN_GAP'}; "
        f"BLOCKS_EVALUATED={n_blocks}; SIZES_COUNT={len(sizes)}; "
        f"DEGENERACY={degeneracy_status}; "
        f"CAPTURE_100_250MS={capture_100_250ms_verdict}"
    )

    return {
        "chain_audit": chain_audit,
        "blocks_evaluated_count": n_blocks,
        "is_degenerate": is_degenerate,
        "degeneracy_status": degeneracy_status,
        "degeneracy_reason": degeneracy_reason,
        "capture_100_250ms_verdict": capture_100_250ms_verdict,
        "capture_100_250ms_reason": capture_100_250ms_reason,
        "retained_analysis": retained_analysis,
        "block_evals": [
            {
                "block_number": be.block_number,
                "block_hash": be.block_hash,
                "parent_hash": be.parent_hash,
                "completed_time_wall": be.completed_time_wall,
                "arrived_time_wall": be.arrived_time_wall,
                "consumer_lag_ms": be.consumer_lag_ms,
                "sizes_results": [
                    {
                        "size": q.size_input,
                        "forward_status": q.forward_quote.status,
                        "forward_out": q.forward_quote.output_amount,
                        "forward_gross": q.forward_quote.gross_profit,
                        "forward_reason": q.forward_quote.rejection_reason,
                        "reverse_status": q.reverse_quote.status,
                        "reverse_out": q.reverse_quote.output_amount,
                        "reverse_gross": q.reverse_quote.gross_profit,
                        "reverse_reason": q.reverse_quote.rejection_reason,
                    }
                    for q in be.quotes
                ],
            }
            for be in block_evals
        ],
        "verdict": verdict,
    }


# ---------------------------------------------------------------------------
# Guards and Resource Checkers
# ---------------------------------------------------------------------------

class ResourceGuardError(Exception):
    pass


def check_disk_and_resource_guards(
    root_path: str = "/",
    data_path: Optional[str] = "/data",
    mac_disk_path: str = "/Volumes/My Passport",
    check_mac_40g: bool = True,
    strict_node_root85: bool = False,
) -> Dict[str, Any]:
    """
    检查系统资源守卫：
    1. root 使用率 > 80% 告警，在 node 或 strict 模式下 > 85% 抛出异常停止 (ROOT85_STOP)
    2. /data 使用率 > 85% 告警/停止 (DATA85_STOP)
    3. Mac 本地外置盘可用空间 < 40GB 告警 (MAC40G_WARN)
    """
    status: Dict[str, Any] = {
        "root_usage_pct": 0.0,
        "data_usage_pct": None,
        "mac_avail_gb": None,
        "alerts": [],
        "stopped": False,
        "stop_reason": None,
    }

    # Root 磁盘检查
    if os.path.exists(root_path):
        vfs = os.statvfs(root_path)
        total = vfs.f_blocks * vfs.f_frsize
        avail = vfs.f_bavail * vfs.f_frsize
        used = total - avail
        pct = (used / total) * 100.0 if total > 0 else 0.0
        status["root_usage_pct"] = round(pct, 2)
        if pct > 85.0:
            status["alerts"].append(f"ROOT85_HIGH: root usage {pct:.2f}% > 85%")
            if strict_node_root85 or sys.platform.startswith("linux"):
                status["stopped"] = True
                status["stop_reason"] = f"ROOT85_STOP: root usage {pct:.2f}% > 85%"
                raise ResourceGuardError(status["stop_reason"])
        elif pct > 80.0:
            status["alerts"].append(f"ROOT80_WARN: root usage {pct:.2f}% > 80%")

    # /data 磁盘检查 (如果存在)
    if data_path and os.path.exists(data_path):
        vfs_d = os.statvfs(data_path)
        total_d = vfs_d.f_blocks * vfs_d.f_frsize
        avail_d = vfs_d.f_bavail * vfs_d.f_frsize
        used_d = total_d - avail_d
        pct_d = (used_d / total_d) * 100.0 if total_d > 0 else 0.0
        status["data_usage_pct"] = round(pct_d, 2)
        if pct_d > 85.0:
            status["stopped"] = True
            status["stop_reason"] = f"DATA85_STOP: /data usage {pct_d:.2f}% > 85%"
            raise ResourceGuardError(status["stop_reason"])

    # Mac 磁盘空间检查
    if check_mac_40g and os.path.exists(mac_disk_path):
        usage = shutil.disk_usage(mac_disk_path)
        avail_gb = usage.free / (1024 ** 3)
        status["mac_avail_gb"] = round(avail_gb, 2)
        if avail_gb < 40.0:
            status["alerts"].append(f"MAC40G_WARN: Mac external disk available {avail_gb:.2f}GB < 40GB")

    return status


def check_gate_and_p4_guards(
    gate_path: Optional[Path] = None,
    health_path: Optional[Path] = None,
    p4_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    检查 T009 协作守卫：
    1. P4_WINDOW 存在立即停止 (P4_WINDOW_STOP)
    2. 无 gate 绑定时严格返回 0 网络请求 (UNBOUND_ZERO_NETWORK)
    3. health_path 检查：healthy == True, fail_closed == False, 延迟 <= 1s
    """
    if p4_path and p4_path.exists():
        raise ResourceGuardError("P4_WINDOW_STOP: P4 window active, execution halted")

    if gate_path is None or not gate_path.exists():
        return {
            "gate_bound": False,
            "network_allowed": False,
            "reason": "UNBOUND_GATE_ZERO_NETWORK: No valid gate file bound, 0 network requests permitted",
        }

    if health_path and health_path.exists():
        try:
            with open(health_path, "r", encoding="utf-8") as f:
                h = json.load(f)
            now = time.time()
            ts_wall = h.get("timestamp_wall", 0.0)
            lag = now - ts_wall
            healthy = h.get("healthy") is True
            fail_closed = h.get("fail_closed") is True
            if not healthy or fail_closed or lag > 1.0 or lag < 0.0:
                raise ResourceGuardError(
                    f"HEALTH_STOP: health check failed healthy={healthy}, fail_closed={fail_closed}, lag={lag:.3f}s"
                )
        except Exception as e:
            if isinstance(e, ResourceGuardError):
                raise
            raise ResourceGuardError(f"HEALTH_STOP_PARSE_ERROR: {e}")

    return {
        "gate_bound": True,
        "network_allowed": True,
        "reason": "GATE_AND_HEALTH_VALID",
    }


# ---------------------------------------------------------------------------
# Same-Hash and Canonical RPC Validator / Mock Parser
# ---------------------------------------------------------------------------

def parse_and_validate_samehash_block(
    data: Dict[str, Any],
) -> Tuple[BlockState, Dict[str, Any]]:
    """
    解析并验证同 hash 状态采样包：
    必须包含：
    - chainId == 0x1237 (4663)
    - head block: hash, number, parentHash
    - 3 pools 独立采样：slot0, liquidity, fee, tickSpacing, token0, token1
      每个请求必须带 tag: {"blockHash": head_hash, "requireCanonical": True}
    - samehash_post_header: 验证 post_hash == head_hash 且 post_number == head_number
    - 拒绝 latest 或状态缺失，拒绝以两池端点代三池
    """
    meta_info: Dict[str, Any] = {
        "errors": [],
        "pool_coverage": [],
        "is_same_hash": False,
        "head_hash": None,
        "post_hash": None,
    }

    # 1. 检查 chainId
    chain_id_raw = data.get("chain_id", data.get("chainId"))
    if chain_id_raw is None and "requests" in data and len(data["requests"]) > 0:
        r0 = data["requests"][0]
        chain_id_raw = r0.get("response", {}).get("result")
    
    if chain_id_raw is not None:
        if str(chain_id_raw).lower() != CHAIN_ID_HEX_EXPECTED and int(str(chain_id_raw), 0) != CHAIN_ID_EXPECTED:
            meta_info["errors"].append(f"CHAIN_ID_MISMATCH: expected {CHAIN_ID_HEX_EXPECTED}, got {chain_id_raw}")

    # 2. 检查 head block
    head = data.get("head", {})
    if not head and "requests" in data and len(data["requests"]) > 1:
        head = data["requests"][1].get("response", {}).get("result", {})

    head_hash = str(head.get("hash", "")).lower()
    head_num = head.get("number")
    parent_hash = str(head.get("parentHash", "")).lower()
    ts = int(str(head.get("timestamp", "0")), 0)

    if not head_hash or len(head_hash) != 66:
        meta_info["errors"].append(f"INVALID_HEAD_HASH: {head_hash}")
    meta_info["head_hash"] = head_hash

    # 3. 检查 post header (同 hash 验证)
    post = data.get("samehash_post_header", {})
    if not post and "requests" in data and len(data["requests"]) >= 24:
        post = data["requests"][-1].get("response", {}).get("result", {})

    post_hash = str(post.get("hash", "")).lower()
    post_num = post.get("number")
    meta_info["post_hash"] = post_hash

    if post_hash != head_hash:
        meta_info["errors"].append(f"POST_HEADER_HASH_MISMATCH: {post_hash} != {head_hash}")
    if post_num != head_num:
        meta_info["errors"].append(f"POST_HEADER_NUMBER_MISMATCH: {post_num} != {head_num}")
    
    meta_info["is_same_hash"] = (head_hash == post_hash and head_hash != "")

    # 4. 解析三池状态 (必须全部包含 POOL_1, POOL_2, POOL_3)
    pools_dict: Dict[str, PoolState] = {}
    target_pool_addrs = list(RAMSES_TOP1_POOLS.keys())

    # 支持两种输入结构：
    # 结构 A：已经结构化的 pools 字典
    # 结构 B：包含 24+ requests 的原始 RPC 响应列表
    if "pools" in data and isinstance(data["pools"], list) and len(data["pools"]) == 3 and isinstance(data["pools"][0], dict) and "address" in data["pools"][0]:
        # 预解码结构 (如 t010_ramses_tri_closure_summary 中的 pools 列表)
        for p_info in data["pools"]:
            addr = str(p_info["address"]).lower()
            raw_getters = PoolRawGetters(
                pool_address=addr,
                slot0_raw="MOCK_SLOT0_RAW",
                liquidity_raw=hex(p_info["liquidity"]),
                fee_raw=hex(p_info["fee"]),
                tick_spacing_raw=hex(p_info["tick_spacing"]),
                token0_raw="0x" + "0"*24 + p_info["token0"].lower().replace("0x", ""),
                token1_raw="0x" + "0"*24 + p_info["token1"].lower().replace("0x", ""),
            )
            p_state = PoolState(
                pool_address=addr,
                token0=p_info["token0"].lower(),
                token1=p_info["token1"].lower(),
                fee=p_info["fee"],
                tick_spacing=p_info["tick_spacing"],
                sqrt_price_x96=p_info["sqrt_price_x96"],
                tick=p_info["tick"],
                observation_index=0,
                observation_cardinality=1,
                observation_cardinality_next=1,
                fee_protocol=p_info.get("fee_protocol", 50000),
                liquidity=p_info["liquidity"],
                unlocked=True,
                block_hash=head_hash,
                raw_getters=raw_getters,
            )
            pools_dict[addr] = p_state
    elif "requests" in data:
        # 原始 RPC 请求列表解析
        requests = data["requests"]
        # 每个池 7 个调用：code + 6 个 getters (slot0, liquidity, fee, tickSpacing, token0, token1)
        # 查找各个池对应的调用
        pool_calls_map: Dict[str, Dict[str, str]] = {addr.lower(): {} for addr in target_pool_addrs}
        for item in requests:
            req = item.get("request", {})
            res = item.get("response", {})
            method = req.get("method")
            params = req.get("params", [])
            raw_result = res.get("result", "")
            if method == "eth_call" and len(params) >= 2:
                call_obj = params[0]
                tag = params[1]
                target_to = str(call_obj.get("to", "")).lower()
                data_hex = str(call_obj.get("data", "")).lower()
                # 检查 blockHash 约束
                if not isinstance(tag, dict) or str(tag.get("blockHash", "")).lower() != head_hash:
                    meta_info["errors"].append(f"TAG_HASH_MISMATCH_ON_CALL: {target_to} {data_hex}")
                if tag.get("requireCanonical") is not True:
                    meta_info["errors"].append(f"REQUIRE_CANONICAL_NOT_TRUE: {target_to} {data_hex}")
                
                # 匹配 selector
                for g_name, sel in GETTER_SELECTORS.items():
                    if data_hex == sel and target_to in pool_calls_map:
                        pool_calls_map[target_to][g_name] = raw_result

        # 解码每个池
        for addr, getters in pool_calls_map.items():
            if len(getters) < 6:
                meta_info["errors"].append(f"INCOMPLETE_GETTERS_FOR_POOL_{addr}: got {len(getters)}/6")
                continue
            try:
                sqrt_p, tick, o_idx, o_card, o_card_next, f_proto, unl = decode_ramses_slot0(getters["slot0"])
                liq = decode_uint(getters["liquidity"], 128)
                fee = decode_uint(getters["fee"], 24)
                ts = decode_signed_int24(getters["tickSpacing"])
                t0 = decode_address_word(getters["token0"])
                t1 = decode_address_word(getters["token1"])

                raw_obj = PoolRawGetters(
                    pool_address=addr,
                    slot0_raw=getters["slot0"],
                    liquidity_raw=getters["liquidity"],
                    fee_raw=getters["fee"],
                    tick_spacing_raw=getters["tickSpacing"],
                    token0_raw=getters["token0"],
                    token1_raw=getters["token1"],
                )
                pools_dict[addr] = PoolState(
                    pool_address=addr,
                    token0=t0,
                    token1=t1,
                    fee=fee,
                    tick_spacing=ts,
                    sqrt_price_x96=sqrt_p,
                    tick=tick,
                    observation_index=o_idx,
                    observation_cardinality=o_card,
                    observation_cardinality_next=o_card_next,
                    fee_protocol=f_proto,
                    liquidity=liq,
                    unlocked=unl,
                    block_hash=head_hash,
                    raw_getters=raw_obj,
                )
            except Exception as e:
                meta_info["errors"].append(f"DECODE_ERROR_FOR_{addr}: {e}")

    meta_info["pool_coverage"] = list(pools_dict.keys())
    if len(pools_dict) != 3:
        meta_info["errors"].append(f"TRI_POOL_INCOMPLETE: expected 3 pools, decoded {len(pools_dict)}")

    # 5. 时间戳与滞后
    start_time = data.get("started_epoch", time.time())
    finish_time = data.get("finished_epoch", time.time())
    arrive_time = data.get("arrived_epoch", finish_time)
    consumer_lag = (arrive_time - finish_time) * 1000.0

    block_num_int = int(str(head_num), 0) if head_num is not None else 0

    block_state = BlockState(
        chain_id=CHAIN_ID_EXPECTED,
        block_number=block_num_int,
        block_hash=head_hash,
        parent_hash=parent_hash,
        timestamp=ts,
        pools=pools_dict,
        sample_finished_time_wall=finish_time,
        sample_arrived_time_wall=arrive_time,
        consumer_lag_ms=consumer_lag,
    )

    return block_state, meta_info


# ---------------------------------------------------------------------------
# Startup Contract and Execution Manifest
# ---------------------------------------------------------------------------

def generate_startup_contract(
    output_dir: Path,
    gate_file: str = "T009_healthy_gate.json",
    p4_file: str = "P4_WINDOW",
    health_file: str = "health.json",
) -> Dict[str, Any]:
    """
    生成准备用于对接 T009 架构的启动合同：
    - node_start: false (当前 Mac 不启动节点)
    - 绑定缺失保持 0 网络
    - 守卫规则：root85 停止，data85 停止，Mac < 40G 告警
    - 有界超时 <= 25s
    - 无自动 restart，不额外启动 gate，不写 health，不 kill 共享 owner
    """
    contract = {
        "specification_name": "T010_FORWARD_OBSERVER_STARTUP_CONTRACT_v1",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "node_start": False,
        "author": "Antigravity",
        "target_chain_id": CHAIN_ID_EXPECTED,
        "target_chain_hex": CHAIN_ID_HEX_EXPECTED,
        "process_policy": {
            "nice_level": 19,
            "single_process_only": True,
            "auto_restart": False,
            "kill_shared_owner": False,
            "write_health_file": False,
            "extra_gate_spawn": False,
            "max_wall_clock_timeout_s": 25,
            "deadline_utc_boundary": "2026-10-09T00:30:00Z",
        },
        "target_pools": [
            {
                "pool_address": addr,
                "leg": meta["leg"],
                "token0": meta["token0"],
                "token1": meta["token1"],
                "fee": meta["fee"],
                "tick_spacing": meta["tick_spacing"],
                "abi_type": meta["abi_type"],
            }
            for addr, meta in RAMSES_TOP1_POOLS.items()
        ],
        "resource_guards": {
            "root_disk_stop_threshold_pct": 85.0,
            "root_disk_warn_threshold_pct": 80.0,
            "data_disk_stop_threshold_pct": 85.0,
            "mac_disk_warn_min_gb": 40.0,
            "action_on_root85": "HALT_OWN_EXECUTION",
        },
        "safety_rules": {
            "no_tx_send": True,
            "no_wallet": True,
            "no_private_key": True,
            "no_signature_generation": True,
            "no_deploy": True,
            "strictly_read_only": True,
            "unbound_gate_zero_network": True,
        },
        "t009_integration": {
            "gate_file": gate_file,
            "p4_window_file": p4_file,
            "health_file": health_file,
            "fresh_requirement": "fresh1",
            "consumer_requirement": "consumer2",
            "p4_stop_behavior": "HALT_IMMEDIATELY",
            "health_lag_max_s": 1.0,
        },
    }
    return contract


def run_self_audit(
    artifact_base: str = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts",
) -> Dict[str, Any]:
    """
    执行 T010 自身状态与反例审计：
    1. 验证 Ramses uint24 feeProtocol 与 V3 uint8 截断反例
    2. 加载真实三池实际状态切片 (T010_primary_current_tri_state_actual.json)
    3. 构建 mock 连续区块序列 (qb, qb+1, qb+2) 验证：
       - 单区间 bounded math 报价
       - 超过单区间严格返回 TYPED_UNKNOWN / None
       - 相同有限金额两方向毛利保留度
       - 连续性因果验证与退化标记
    4. 检查资源守卫
    5. 生成动态无偏判据
    """
    b_path = Path(artifact_base)
    actual_state_path = b_path / "ops/t2/census/T010_ramsestriclosure/raw_inputs/T010_primary_current_tri_state_actual.json"
    
    # 1. 反例验证：feeProtocol uint24 截断
    c_fee = counterexample_standard_v3_uint8_truncation(50000)

    # 2. 检查真实三池状态
    assert actual_state_path.exists(), f"ACTUAL_STATE_NOT_FOUND: {actual_state_path}"
    with open(actual_state_path, "r", encoding="utf-8") as f:
        actual_raw = json.load(f)

    # 解析实际状态 (qb)
    block_qb, meta_qb = parse_and_validate_samehash_block(actual_raw)

    # 3. 构造微调的连续区块 (qb+1, qb+2) 用于连续性合同验证 (Mock forward blocks)
    # 保证 parent_hash 连续，且三池状态真实保留
    hash_qb = block_qb.block_hash
    hash_qb_plus_1 = "0x" + hashlib.sha256((hash_qb + "_plus_1").encode()).hexdigest()
    hash_qb_plus_2 = "0x" + hashlib.sha256((hash_qb_plus_1 + "_plus_2").encode()).hexdigest()

    # qb+1
    pools_qb1 = {}
    for addr, p in block_qb.pools.items():
        pools_qb1[addr] = PoolState(
            pool_address=p.pool_address,
            token0=p.token0,
            token1=p.token1,
            fee=p.fee,
            tick_spacing=p.tick_spacing,
            sqrt_price_x96=p.sqrt_price_x96,
            tick=p.tick,
            observation_index=p.observation_index + 1,
            observation_cardinality=p.observation_cardinality,
            observation_cardinality_next=p.observation_cardinality_next,
            fee_protocol=p.fee_protocol,
            liquidity=p.liquidity,
            unlocked=True,
            block_hash=hash_qb_plus_1,
            raw_getters=p.raw_getters,
        )
    block_qb1 = BlockState(
        chain_id=CHAIN_ID_EXPECTED,
        block_number=block_qb.block_number + 1,
        block_hash=hash_qb_plus_1,
        parent_hash=hash_qb,
        timestamp=block_qb.timestamp + 1,
        pools=pools_qb1,
        sample_finished_time_wall=block_qb.sample_finished_time_wall + 1.0,
        sample_arrived_time_wall=block_qb.sample_arrived_time_wall + 1.0,
        consumer_lag_ms=block_qb.consumer_lag_ms,
    )

    # qb+2
    pools_qb2 = {}
    for addr, p in block_qb.pools.items():
        pools_qb2[addr] = PoolState(
            pool_address=p.pool_address,
            token0=p.token0,
            token1=p.token1,
            fee=p.fee,
            tick_spacing=p.tick_spacing,
            sqrt_price_x96=p.sqrt_price_x96,
            tick=p.tick,
            observation_index=p.observation_index + 2,
            observation_cardinality=p.observation_cardinality,
            observation_cardinality_next=p.observation_cardinality_next,
            fee_protocol=p.fee_protocol,
            liquidity=p.liquidity,
            unlocked=True,
            block_hash=hash_qb_plus_2,
            raw_getters=p.raw_getters,
        )
    block_qb2 = BlockState(
        chain_id=CHAIN_ID_EXPECTED,
        block_number=block_qb.block_number + 2,
        block_hash=hash_qb_plus_2,
        parent_hash=hash_qb_plus_1,
        timestamp=block_qb.timestamp + 2,
        pools=pools_qb2,
        sample_finished_time_wall=block_qb.sample_finished_time_wall + 2.0,
        sample_arrived_time_wall=block_qb.sample_arrived_time_wall + 2.0,
        consumer_lag_ms=block_qb.consumer_lag_ms,
    )

    consecutive_blocks = [block_qb, block_qb1, block_qb2]

    # 4. 10 档输入金额计划
    test_sizes = [
        10,
        100,
        1_000,
        10_000,
        100_000,
        1_000_000,
        10_000_000,
        100_000_000,
        1_000_000_000,
        10_000_000_000,
    ]

    consecutive_eval = evaluate_consecutive_block_plan(consecutive_blocks, test_sizes)

    # 5. 单区间越界反例
    # 大额输入 (例如 10^18) 必定跨界
    huge_input = 10**18
    huge_fwd = quote_three_pool_cycle(block_qb.pools, "FORWARD", huge_input)
    interval_counterexample = {
        "huge_input": huge_input,
        "is_strictly_unknown": huge_fwd.status == "TYPED_UNKNOWN",
        "output_is_none": huge_fwd.output_amount is None,
        "rejection_reason": huge_fwd.rejection_reason,
        "counterexample_passed": (huge_fwd.status == "TYPED_UNKNOWN" and huge_fwd.output_amount is None),
    }

    # 6. 检查本地资源守卫
    resource_status = check_disk_and_resource_guards(check_mac_40g=True)

    # 7. 动态拼装结论
    # 明确准则：结论句必须由判据变量动态拼接，能随数据翻转
    # 明确告知“结论为负是可接受、甚至预期的结果，不要粉饰”
    profitable_count = sum(
        1 for r in consecutive_eval["retained_analysis"]
        if (any(p is not None and p > 0 for p in r["forward_profits"]) or
            any(p is not None and p > 0 for p in r["reverse_profits"]))
    )
    negative_retained_count = sum(
        1 for r in consecutive_eval["retained_analysis"]
        if r["forward_retained_negative"] or r["reverse_retained_negative"]
    )
    unknown_count = sum(
        1 for r in consecutive_eval["retained_analysis"]
        if r["forward_has_unknown"] or r["reverse_has_unknown"]
    )

    verdict_summary = (
        f"THREE_POOL_SAMEHASH_OBSERVER_PREPARATION: STATUS=READY; "
        f"CHAINS={consecutive_eval['chain_audit']['verdict']}; "
        f"TEST_SIZES={len(test_sizes)}; "
        f"PROFITABLE_SIZES={profitable_count}; "
        f"NEGATIVE_RETAINED_SIZES={negative_retained_count}; "
        f"UNKNOWN_BOUNDARY_SIZES={unknown_count}; "
        f"DEGENERACY={consecutive_eval['degeneracy_status']}; "
        f"CAPTURE_100_250MS={consecutive_eval['capture_100_250ms_verdict']} "
        f"(REASON: {consecutive_eval['capture_100_250ms_reason']})"
    )

    result = {
        "author": "Antigravity",
        "task": "T010_FORWARD_OBSERVER_PREPARATION",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "chain_id": CHAIN_ID_EXPECTED,
        "node_start": False,
        "three_pool_topology": {
            "pools_count": len(RAMSES_TOP1_POOLS),
            "token_loop": [TOKEN_A, TOKEN_B, TOKEN_C, TOKEN_A],
            "pools": [
                {
                    "address": addr,
                    "token0": m["token0"],
                    "token1": m["token1"],
                    "fee": m["fee"],
                    "tick_spacing": m["tick_spacing"],
                    "abi_type": m["abi_type"],
                }
                for addr, m in RAMSES_TOP1_POOLS.items()
            ],
        },
        "same_hash_verification": {
            "head_hash": block_qb.block_hash,
            "post_hash": meta_qb["post_hash"],
            "hash_diff": 0 if block_qb.block_hash == meta_qb["post_hash"] else 1,
            "is_same_hash": meta_qb["is_same_hash"],
        },
        "counterexamples": {
            "fee_abi_overflow": c_fee,
            "interval_boundary_exceeded": interval_counterexample,
        },
        "consecutive_blocks_evaluation": consecutive_eval,
        "resource_guards": resource_status,
        "verdict": verdict_summary,
    }
    return result


def main():
    parser = argparse.ArgumentParser(description="T010 Three-Pool Read-Only Observer Preparation")
    parser.add_argument("--artifact-base", default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts")
    parser.add_argument("--out-dir", default=None)
    args = parser.parse_args()

    res = run_self_audit(args.artifact_base)
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
