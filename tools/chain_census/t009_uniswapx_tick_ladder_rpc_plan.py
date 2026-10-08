#!/usr/bin/env python3
"""
tools/chain_census/t009_uniswapx_tick_ladder_rpc_plan.py

纯静态分阶段 RPC 请求计划生成器（Pure staged RPC plans generator）。
仅生成只读 eth_call 查询方案，严禁执行、签名、发送、部署或引入任何私钥/钱包凭据。

分阶段计划（Staged Plans）：
Phase 1: Baseline Getters (slot0, liquidity, fee, tickSpacing, token0, token1)
Phase 2: TickBitmap 3 words (周围 3 个 word: center_word - 1, center_word, center_word + 1)
Phase 3: Closest initialized ticks up/down max 3 each (ticks(int24))
所有请求严格采用 SAMEhash EIP-1898 block tag。
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Tuple

# 标准 Uniswap V3 函数选择器
SEL_SLOT0 = "0x3850c7bd"        # slot0()
SEL_LIQUIDITY = "0x1a686502"    # liquidity()
SEL_FEE = "0xddca3f43"          # fee()
SEL_TICK_SPACING = "0xd0c93a7c" # tickSpacing()
SEL_TOKEN0 = "0x0dfe1681"       # token0()
SEL_TOKEN1 = "0xd21220a7"       # token1()
SEL_TICK_BITMAP = "0x5339c296"  # tickBitmap(int16)
SEL_TICKS = "0xf30dba93"        # ticks(int24)


def encode_int256_word(val: int) -> str:
    """EVM ABI 规范：整数字段必须符号扩展至 32 字节（256 位）。"""
    return (val & ((1 << 256) - 1)).to_bytes(32, "big").hex()


def compute_compressed_tick(tick: int, tick_spacing: int) -> int:
    """
    计算压缩 tick（compressed tick）。
    严格遵循 Uniswap V3 规范：对负数进行向下取整（floor 向负无穷方向）。
    Python 的 `//` 整数除法正是 floor 除法。
    """
    if tick_spacing <= 0:
        raise ValueError(f"INVALID_TICK_SPACING: {tick_spacing}")
    return tick // tick_spacing


def compute_word_pos_and_bit_pos(compressed: int) -> Tuple[int, int]:
    """
    计算 tickBitmap wordPosition (int16) 与 bitPosition (uint8)。
    wordPos = compressed >> 8 (算术右移 / floor)
    bitPos = compressed & 255 (0 到 255)
    """
    word_pos = compressed >> 8
    bit_pos = compressed & 255
    if not (-32768 <= word_pos <= 32767):
        raise ValueError(f"WORD_POS_OUT_OF_BOUNDS_INT16: {word_pos}")
    return word_pos, bit_pos


def build_eth_call_request(
    req_id: int,
    target_address: str,
    calldata: str,
    block_tag: Any,
) -> Dict[str, Any]:
    """构建符合 EIP-1898 规范的 eth_call 请求字典。"""
    addr_clean = target_address.lower()
    if not (addr_clean.startswith("0x") and len(addr_clean) == 42):
        raise ValueError(f"INVALID_TARGET_ADDRESS: {target_address}")
    if not (calldata.startswith("0x") and len(calldata) >= 10):
        raise ValueError(f"INVALID_CALLDATA: {calldata}")

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "method": "eth_call",
        "params": [
            {
                "to": addr_clean,
                "data": calldata,
            },
            block_tag,
        ],
    }


def generate_baseline_getters_plan(
    pool_address: str,
    block_tag: Any,
    start_id: int = 1,
) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    """生成 Phase 1 的 baseline getters 请求列表。"""
    field_selectors = [
        ("slot0", SEL_SLOT0),
        ("liquidity", SEL_LIQUIDITY),
        ("fee", SEL_FEE),
        ("tickSpacing", SEL_TICK_SPACING),
        ("token0", SEL_TOKEN0),
        ("token1", SEL_TOKEN1),
    ]
    requests = []
    field_ids = {}
    current_id = start_id
    for field_name, selector in field_selectors:
        req = build_eth_call_request(current_id, pool_address, selector, block_tag)
        requests.append(req)
        field_ids[field_name] = current_id
        current_id += 1
    return requests, field_ids


def generate_bitmap_words_plan(
    pool_address: str,
    current_tick: int,
    tick_spacing: int,
    block_tag: Any,
    start_id: int = 100,
) -> Tuple[List[Dict[str, Any]], List[int]]:
    """
    生成 Phase 2 的 tickBitmap 3 words 请求列表。
    以中心 word 为基准，请求 center_word - 1, center_word, center_word + 1。
    """
    compressed = compute_compressed_tick(current_tick, tick_spacing)
    center_word, _ = compute_word_pos_and_bit_pos(compressed)
    words = [center_word - 1, center_word, center_word + 1]

    requests = []
    current_id = start_id
    for w in words:
        calldata = SEL_TICK_BITMAP + encode_int256_word(w)
        req = build_eth_call_request(current_id, pool_address, calldata, block_tag)
        requests.append(req)
        current_id += 1
    return requests, words


def decode_initialized_ticks_from_words(
    words_data: Dict[int, int],
    tick_spacing: int,
) -> List[int]:
    """
    从给定的 {word_position: word_uint256} 字典中解码所有 initialized ticks。
    返回升序排列的 raw tick 列表。
    """
    ticks = []
    for word_pos, word_val in sorted(words_data.items()):
        if word_val == 0:
            continue
        for bit in range(256):
            if (word_val & (1 << bit)) != 0:
                compressed = word_pos * 256 + bit
                raw_tick = compressed * tick_spacing
                ticks.append(raw_tick)
    return sorted(ticks)


def select_closest_ticks(
    all_initialized_ticks: List[int],
    current_tick: int,
    max_down: int = 3,
    max_up: int = 3,
) -> Tuple[List[int], List[int]]:
    """
    选择当前 tick 附近最近的 initialized ticks：
    down: <= current_tick（按从近到远，即降序取最多 max_down 个）
    up: > current_tick（按从近到远，即升序取最多 max_up 个）
    """
    down_candidates = [t for t in all_initialized_ticks if t <= current_tick]
    up_candidates = [t for t in all_initialized_ticks if t > current_tick]

    # down 离 current_tick 最近的是最大的 down_candidate
    down_selected = sorted(down_candidates, reverse=True)[:max_down]
    # up 离 current_tick 最近的是最小的 up_candidate
    up_selected = sorted(up_candidates)[:max_up]

    return down_selected, up_selected


def generate_ticks_plan(
    pool_address: str,
    ticks_to_fetch: List[int],
    block_tag: Any,
    start_id: int = 200,
) -> List[Dict[str, Any]]:
    """
    生成 Phase 3 的 ticks(int24) 请求列表。
    """
    requests = []
    current_id = start_id
    for t in sorted(ticks_to_fetch):
        calldata = SEL_TICKS + encode_int256_word(t)
        req = build_eth_call_request(current_id, pool_address, calldata, block_tag)
        requests.append(req)
        current_id += 1
    return requests


def build_full_staged_plan_spec(
    pools_metadata: Dict[str, Dict[str, Any]],
    block_tag: Any,
) -> Dict[str, Any]:
    """
    构建多池分阶段静态计划描述。
    """
    staged_plans = {
        "schema_version": "T009_V3_TICK_LADDER_STAGED_RPC_PLAN_V1",
        "read_only_assertion": True,
        "block_tag": block_tag,
        "pools": {},
    }

    req_id = 1
    for pool_addr, meta in sorted(pools_metadata.items()):
        pool_clean = pool_addr.lower()
        baseline_reqs, field_ids = generate_baseline_getters_plan(pool_clean, block_tag, start_id=req_id)
        req_id += len(baseline_reqs)

        staged_plans["pools"][pool_clean] = {
            "metadata": meta,
            "phase1_baseline_requests": baseline_reqs,
            "field_ids": field_ids,
            "phase2_bitmap_description": "待 baseline 返回 tick 与 tickSpacing 后，采集 floor(tick/spacing)>>8 周围 3 words",
            "phase3_ticks_description": "待 phase2 返回 bitmap words 后，解码并取 closest initialized up/down 各最多 3 个进行 ticks(int24) 采集",
        }

    return staged_plans


def export_staged_plans(
    metadata_path: str,
    output_dir: str,
    block_tag: Any = "latest",
) -> str:
    """从 metadata 生成计划并导出到 output_dir。"""
    import os
    os.makedirs(output_dir, exist_ok=True)
    with open(metadata_path) as f:
        meta = json.load(f)

    pools_meta = meta.get("selected_metadata", {})
    plans = build_full_staged_plan_spec(pools_meta, block_tag)

    out_path = os.path.join(output_dir, "t009_uniswapx_tick_ladder_staged_rpc_plans.json")
    with open(out_path, "w") as f:
        json.dump(plans, f, indent=2)

    return out_path


if __name__ == "__main__":
    meta_p = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxtickladder/primary_fresh_tick_snapshot_metadata.json"
    out_d = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxtickladder"
    saved = export_staged_plans(meta_p, out_d)
    print(f"Staged RPC plans exported to: {saved}")

