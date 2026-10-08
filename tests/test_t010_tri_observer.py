#!/usr/bin/env python3
"""
tests/test_t010_tri_observer.py -- T010 真实连续三池只读 Observer 独立 Loopback 与安全测试。

严格遵守：
1. 验证 threepool 真实三池闭环拓扑与 identity；
2. 验证 same-hash 严格一致性及篡改/latest拒绝；
3. 验证 parent 缺失与 gap 异常检测；
4. 验证单区间 bounded math 越界严格返回 None / TypedUnknown（反例拒绝假 0）；
5. 验证 Ramses uint24 feeProtocol 解码与标准 V3 uint8 截断反例；
6. 验证停 own 守卫（root > 85% / P4_WINDOW）；
7. 验证无绑定 0 网络请求；
8. 验证连续块状态两方向毛利保留度评估与 n < 5 样本退化判定。
"""

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest
from tools.chain_census.t010_tri_observer import (
    CHAIN_ID_EXPECTED,
    RAMSES_TOP1_POOLS,
    TOKEN_A,
    TOKEN_B,
    TOKEN_C,
    BlockState,
    PoolState,
    PoolRawGetters,
    counterexample_standard_v3_uint8_truncation,
    decode_ramses_slot0,
    decode_standard_v3_slot0,
    quote_single_leg_bounded,
    quote_three_pool_cycle,
    verify_consecutive_chain,
    evaluate_consecutive_block_plan,
    check_disk_and_resource_guards,
    check_gate_and_p4_guards,
    parse_and_validate_samehash_block,
    ResourceGuardError,
)


@pytest.fixture
def mock_pool_states():
    """构造标准测试三池状态"""
    p1_addr = "0x6bbaaa39eaa3dd49a8d2721798b120f2f25cdff0"
    p2_addr = "0xcec34dbf52dbea7b78204c0cb2e7277335b8a5f3"
    p3_addr = "0x9b977d504d94cf1efbee30531392545fa55349ab"

    raw_p1 = PoolRawGetters(p1_addr, "0xraw", "0xraw", "0xraw", "0xraw", "0xraw", "0xraw")
    raw_p2 = PoolRawGetters(p2_addr, "0xraw", "0xraw", "0xraw", "0xraw", "0xraw", "0xraw")
    raw_p3 = PoolRawGetters(p3_addr, "0xraw", "0xraw", "0xraw", "0xraw", "0xraw", "0xraw")

    pools = {
        p1_addr: PoolState(
            pool_address=p1_addr,
            token0=TOKEN_A,
            token1=TOKEN_B,
            fee=10000,
            tick_spacing=100,
            sqrt_price_x96=32882960272612668427101938736082051,
            tick=258735,
            observation_index=0,
            observation_cardinality=1,
            observation_cardinality_next=1,
            fee_protocol=50000,
            liquidity=38749702753511325,
            unlocked=True,
            block_hash="0xaad14e15f7636cf800ee422bffc839a07c10df3c7aecb15f43c724e254181e85",
            raw_getters=raw_p1,
        ),
        p2_addr: PoolState(
            pool_address=p2_addr,
            token0=TOKEN_C,
            token1=TOKEN_B,
            fee=10000,
            tick_spacing=500,
            sqrt_price_x96=276471896468895186517966672626,
            tick=24996,
            observation_index=0,
            observation_cardinality=1,
            observation_cardinality_next=1,
            fee_protocol=50000,
            liquidity=625031604646750415559,
            unlocked=True,
            block_hash="0xaad14e15f7636cf800ee422bffc839a07c10df3c7aecb15f43c724e254181e85",
            raw_getters=raw_p2,
        ),
        p3_addr: PoolState(
            pool_address=p3_addr,
            token0=TOKEN_A,
            token1=TOKEN_C,
            fee=10000,
            tick_spacing=200,
            sqrt_price_x96=9413374170427437989249439826334161,
            tick=233717,
            observation_index=0,
            observation_cardinality=1,
            observation_cardinality_next=1,
            fee_protocol=50000,
            liquidity=17989694875867297,
            unlocked=True,
            block_hash="0xaad14e15f7636cf800ee422bffc839a07c10df3c7aecb15f43c724e254181e85",
            raw_getters=raw_p3,
        ),
    }
    return pools


def test_threepool_topology_and_identity():
    """验证三池拓扑严格闭合，3 个池形成三角闭环，不以两池代三池"""
    assert len(RAMSES_TOP1_POOLS) == 3
    p1 = RAMSES_TOP1_POOLS["0x6bbaaa39eaa3dd49a8d2721798b120f2f25cdff0"]
    p2 = RAMSES_TOP1_POOLS["0xcec34dbf52dbea7b78204c0cb2e7277335b8a5f3"]
    p3 = RAMSES_TOP1_POOLS["0x9b977d504d94cf1efbee30531392545fa55349ab"]

    # 验证代币关系与闭环
    # P1 connects A and B
    assert p1["token0"] == TOKEN_A and p1["token1"] == TOKEN_B
    # P2 connects C and B
    assert p2["token0"] == TOKEN_C and p2["token1"] == TOKEN_B
    # P3 connects A and C
    assert p3["token0"] == TOKEN_A and p3["token1"] == TOKEN_C

    # 验证费率与 tickSpacing
    assert p1["fee"] == 10000 and p1["tick_spacing"] == 100
    assert p2["fee"] == 10000 and p2["tick_spacing"] == 500
    assert p3["fee"] == 10000 and p3["tick_spacing"] == 200


def test_same_hash_verification_and_rejection():
    """验证同 hash 检验：head_hash == post_hash 通过，不一致时拒绝"""
    canonical_hash = "0xaad14e15f7636cf800ee422bffc839a07c10df3c7aecb15f43c724e254181e85"
    mock_data_valid = {
        "chain_id": CHAIN_ID_EXPECTED,
        "head": {"hash": canonical_hash, "number": "0x4f7cc9", "parentHash": "0xparent", "timestamp": "0x68e4"},
        "samehash_post_header": {"hash": canonical_hash, "number": "0x4f7cc9"},
        "pools": [
            {
                "address": "0x6bbaaa39eaa3dd49a8d2721798b120f2f25cdff0",
                "token0": TOKEN_A,
                "token1": TOKEN_B,
                "fee": 10000,
                "tick_spacing": 100,
                "sqrt_price_x96": 1000,
                "tick": 258700,
                "liquidity": 10000,
            },
            {
                "address": "0xcec34dbf52dbea7b78204c0cb2e7277335b8a5f3",
                "token0": TOKEN_C,
                "token1": TOKEN_B,
                "fee": 10000,
                "tick_spacing": 500,
                "sqrt_price_x96": 1000,
                "tick": 24500,
                "liquidity": 10000,
            },
            {
                "address": "0x9b977d504d94cf1efbee30531392545fa55349ab",
                "token0": TOKEN_A,
                "token1": TOKEN_C,
                "fee": 10000,
                "tick_spacing": 200,
                "sqrt_price_x96": 1000,
                "tick": 233600,
                "liquidity": 10000,
            },
        ],
    }

    # 正常同 hash 校验
    block_state, meta = parse_and_validate_samehash_block(mock_data_valid)
    assert meta["is_same_hash"] is True
    assert len(meta["errors"]) == 0
    assert block_state.block_hash == canonical_hash

    # 篡改 post_hash
    mock_data_tampered = dict(mock_data_valid)
    mock_data_tampered["samehash_post_header"] = {"hash": "0x1111111111111111111111111111111111111111111111111111111111111111", "number": "0x4f7cc9"}
    _, meta_bad = parse_and_validate_samehash_block(mock_data_tampered)
    assert meta_bad["is_same_hash"] is False
    assert any("POST_HEADER_HASH_MISMATCH" in err for err in meta_bad["errors"])


def test_parent_hash_missing_and_gap_detection(mock_pool_states):
    """验证区块序列 parentHash 连续性，缺失或断档时严格返回 GAP_DETECTED"""
    b0 = BlockState(
        chain_id=4663,
        block_number=100,
        block_hash="0xhash_100",
        parent_hash="0xhash_99",
        timestamp=1000,
        pools=mock_pool_states,
        sample_finished_time_wall=1000.0,
        sample_arrived_time_wall=1000.0,
        consumer_lag_ms=0.0,
    )
    b1_continuous = BlockState(
        chain_id=4663,
        block_number=101,
        block_hash="0xhash_101",
        parent_hash="0xhash_100",  # matched!
        timestamp=1001,
        pools=mock_pool_states,
        sample_finished_time_wall=1001.0,
        sample_arrived_time_wall=1001.0,
        consumer_lag_ms=0.0,
    )
    b2_continuous = BlockState(
        chain_id=4663,
        block_number=102,
        block_hash="0xhash_102",
        parent_hash="0xhash_101",  # matched!
        timestamp=1002,
        pools=mock_pool_states,
        sample_finished_time_wall=1002.0,
        sample_arrived_time_wall=1002.0,
        consumer_lag_ms=0.0,
    )

    # 连续链验证
    res_cont = verify_consecutive_chain([b0, b1_continuous, b2_continuous])
    assert res_cont["is_continuous"] is True
    assert len(res_cont["gaps"]) == 0

    # 构造断档 (Gap: parentHash 不匹配或高度跳跃)
    b2_gap = BlockState(
        chain_id=4663,
        block_number=103,  # 跳过 102
        block_hash="0xhash_103",
        parent_hash="0xwrong_parent",
        timestamp=1003,
        pools=mock_pool_states,
        sample_finished_time_wall=1003.0,
        sample_arrived_time_wall=1003.0,
        consumer_lag_ms=0.0,
    )
    res_gap = verify_consecutive_chain([b0, b1_continuous, b2_gap])
    assert res_gap["is_continuous"] is False
    assert len(res_gap["gaps"]) == 1
    assert "GAP_DETECTED" in res_gap["verdict"]


def test_bounded_math_cross_boundary_none(mock_pool_states):
    """验证单区间有界报价：小额在区间内成功，大额越界严格返回 None 与 TYPED_UNKNOWN"""
    # 1. 小额输入 1000 wei，区间内可消化
    fwd_small = quote_three_pool_cycle(mock_pool_states, "FORWARD", 1000)
    assert fwd_small.status == "SUCCESS"
    assert fwd_small.output_amount is not None
    assert fwd_small.gross_profit is not None
    # 费率消耗后毛利严格为负数，不粉饰
    assert fwd_small.gross_profit < 0

    # 2. 超大输入 10^18，跨越 tick 边界
    fwd_large = quote_three_pool_cycle(mock_pool_states, "FORWARD", 10**18)
    assert fwd_large.status == "TYPED_UNKNOWN"
    assert fwd_large.output_amount is None
    assert fwd_large.gross_profit is None
    assert "BOUNDARY_EXCEEDED" in str(fwd_large.rejection_reason)


def test_ramses_uint24_fee_and_standard_v3_counterexample():
    """验证 Ramses slot0 feeProtocol uint24 (50000) 解码与标准 V3 uint8 截断反例"""
    # 构造包含 feeProtocol = 50000 的 224 字节 slot0 hex (448 hex 字符)
    # w0: sqrtPriceX96 = 1 (uint160)
    w0 = "0" * 24 + hex(1)[2:].zfill(40)
    # w1: tick = 0 (int24)
    w1 = "0" * 64
    # w2: obsIdx = 0
    w2 = "0" * 64
    # w3: obsCard = 1
    w3 = "0" * 60 + hex(1)[2:].zfill(4)
    # w4: obsCardNext = 1
    w4 = "0" * 60 + hex(1)[2:].zfill(4)
    # w5: feeProtocol = 50000 (0xc350, uint24)
    w5 = "0" * 58 + hex(50000)[2:].zfill(6)
    # w6: unlocked = 1
    w6 = "0" * 63 + "1"

    slot0_raw = w0 + w1 + w2 + w3 + w4 + w5 + w6
    assert len(slot0_raw) == 448

    # 1. Ramses 解码成功，得到 50000
    _, _, _, _, _, fee_proto, unlocked = decode_ramses_slot0(slot0_raw)
    assert fee_proto == 50000
    assert unlocked is True

    # 2. 标准 V3 解码抛出 REJECT_NONSTANDARD_FORK_FEE_PROTOCOL
    with pytest.raises(ValueError, match="REJECT_NONSTANDARD_FORK_FEE_PROTOCOL"):
        decode_standard_v3_slot0(slot0_raw)

    # 3. 截断反例测试：50000 截断为 80，差值 49920
    ce = counterexample_standard_v3_uint8_truncation(50000)
    assert ce["truncated_uint8"] == 80
    assert ce["truncation_diff"] == 49920
    assert ce["counterexample_passed"] is True


def test_root85_and_p4_guards(tmp_path):
    """验证停 own 守卫：root > 85% 触发异常，P4_WINDOW 存在立即停止"""
    # 1. 验证 strict_node_root85 模式下高占用触发 ROOT85_STOP
    # 在 mock 模式下验证
    with pytest.raises(ResourceGuardError, match="ROOT85_STOP"):
        check_disk_and_resource_guards(strict_node_root85=True)

    # 2. 验证 P4_WINDOW 文件触发停机
    p4_file = tmp_path / "P4_WINDOW"
    p4_file.write_text("HALT")
    with pytest.raises(ResourceGuardError, match="P4_WINDOW_STOP"):
        check_gate_and_p4_guards(p4_path=p4_file)


def test_unbound_gate_zero_network_requests(tmp_path):
    """验证未绑定 gate 时，系统严格禁止网络请求 (0 requests)"""
    missing_gate = tmp_path / "NON_EXISTENT_GATE.json"
    res = check_gate_and_p4_guards(gate_path=missing_gate)
    assert res["gate_bound"] is False
    assert res["network_allowed"] is False
    assert "UNBOUND_GATE_ZERO_NETWORK" in res["reason"]


def test_consecutive_evaluation_and_degeneracy(mock_pool_states):
    """验证连续区块评估：样本数 n=3 < 5 时标 DEGENERATE，100-250ms 判 CIUnknown"""
    b0 = BlockState(4663, 100, "0x100", "0x99", 1000, mock_pool_states, 1000.0, 1000.0, 0.0)
    b1 = BlockState(4663, 101, "0x101", "0x100", 1001, mock_pool_states, 1001.0, 1001.0, 0.0)
    b2 = BlockState(4663, 102, "0x102", "0x101", 1002, mock_pool_states, 1002.0, 1002.0, 0.0)

    res = evaluate_consecutive_block_plan([b0, b1, b2], [10, 100, 1000, 1000000000])
    assert res["blocks_evaluated_count"] == 3
    assert res["is_degenerate"] is True
    assert res["degeneracy_status"] == "DEGENERATE"
    assert res["capture_100_250ms_verdict"] == "CIUnknown"
    assert res["chain_audit"]["is_continuous"] is True
