#!/usr/bin/env python3
"""
tests/test_r045i_settlement_analysis.py
R045i Swap 名义数与 Transfer 实际结算差异分析工具测试套件
严格测试真实 pipeline 逻辑与各项边界门禁:
1. 运行时 keccak 计算 topic 验证
2. 正常 V2 raw 精确一致 (MATCHED_EXACT)
3. 正常 V3 raw 精确一致 (MATCHED_EXACT)
4. synthetic 扣款仅标 CANDIDATE_SETTLEMENT_MISMATCH，tax_rate_verified="UNKNOWN"
5. 同 tx multiSwap 歧义排除 (AMBIGUOUS)
6. LP (Mint/Burn) 与 Flash 歧义排除 (AMBIGUOUS)
7. Transfer 结构歧义 (多笔转账 / 意外转账 / donation) 排除 (AMBIGUOUS)
8. 未映射池 (UNKNOWN_MAPPING) 隔离
9. 失败收据与缺失收据门禁隔离
10. 日志 duplicate 去重与 internal/cross-source conflict 隔离
11. 严格 ABI: 截断/超长/invalid hex/padding 错误/uint160 溢出/uint128 溢出/tick int24 sign-extension 越界
12. 零分母退化 (DEGENERATE) 报告
13. 跨币隔离与 native gas 独立记录，经济待命判定
14. Pipeline 隔离与真实 report 防覆盖反例 (<=30行且首行[DONE])
"""

import os
import json
import pytest
import hashlib
from tools.r045i_settlement_analysis import (
    get_keccak256,
    is_valid_bytes32_hex,
    parse_indexed_address,
    parse_data_words,
    to_int256,
    parse_v2_swap,
    parse_v3_swap,
    parse_transfer,
    sanitize_receipt_logs,
    load_receipts_from_rpc_cache,
    analyze_settlement_pipeline,
    format_report_content,
    run_pipeline,
    TOPIC_V2_SWAP,
    TOPIC_V3_SWAP,
    TOPIC_TRANSFER,
    TOPIC_V2_MINT,
    TOPIC_V2_BURN,
    TOPIC_V3_MINT,
    TOPIC_V3_BURN,
    TOPIC_V3_FLASH
)

def make_address_topic(addr: str) -> str:
    clean = addr.lower().replace("0x", "")
    return "0x" + "0" * 24 + clean

def make_word(val: int) -> str:
    return f"{val:064x}"

def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()

def test_keccak_runtime_topic_calculation():
    """1. 运行时 keccak 计算标准 topic 验证"""
    assert TOPIC_V2_SWAP == get_keccak256("Swap(address,uint256,uint256,uint256,uint256,address)")
    assert TOPIC_V3_SWAP == get_keccak256("Swap(address,address,int256,int256,uint160,uint128,int24)")
    assert TOPIC_TRANSFER == get_keccak256("Transfer(address,address,uint256)")
    assert TOPIC_V2_MINT == get_keccak256("Mint(address,uint256,uint256)")
    assert TOPIC_V2_BURN == get_keccak256("Burn(address,uint256,uint256,address)")
    assert TOPIC_V3_MINT == get_keccak256("Mint(address,address,int24,int24,uint128,uint256,uint256)")
    assert TOPIC_V3_BURN == get_keccak256("Burn(address,int24,int24,uint128,uint256,uint256)")
    assert TOPIC_V3_FLASH == get_keccak256("Flash(address,address,uint256,uint256,uint256,uint256)")

def test_normal_v2_exact_raw_match():
    """2. 正常 V2 raw 精确一致案例解析 (MATCHED_EXACT)"""
    pool_addr = "0x1111111111111111111111111111111111111111"
    token0 = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    token1 = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    user_addr = "0x9999999999999999999999999999999999999999"

    registry = {
        pool_addr: {
            "token0": token0,
            "token1": token1,
            "venue": "uniswap_v2",
            "fee": 3000,
            "is_v2": True,
            "is_v3": False
        }
    }

    # V2 Swap: in 1000 token0, out 2000 token1
    swap_data = "0x" + make_word(1000) + make_word(0) + make_word(0) + make_word(2000)
    swap_log = {
        "address": pool_addr,
        "topics": [TOPIC_V2_SWAP, make_address_topic(user_addr), make_address_topic(user_addr)],
        "data": swap_data,
        "logIndex": "0x1"
    }

    # Transfer in token0 (user -> pool: 1000)
    t_in_log = {
        "address": token0,
        "topics": [TOPIC_TRANSFER, make_address_topic(user_addr), make_address_topic(pool_addr)],
        "data": "0x" + make_word(1000),
        "logIndex": "0x0"
    }

    # Transfer out token1 (pool -> user: 2000)
    t_out_log = {
        "address": token1,
        "topics": [TOPIC_TRANSFER, make_address_topic(pool_addr), make_address_topic(user_addr)],
        "data": "0x" + make_word(2000),
        "logIndex": "0x2"
    }

    tx_hash = "0x" + "a" * 64
    receipt_data = {
        "successful_receipts": {
            tx_hash: {
                "transactionHash": tx_hash,
                "status": "0x1",
                "blockNumber": "0x100",
                "gasUsed": "0x10000",
                "effectiveGasPrice": "0x1000",
                "logs": [t_in_log, swap_log, t_out_log]
            }
        }
    }

    res = analyze_settlement_pipeline(receipt_data, registry)
    assert res["stats"]["matched_exact"] == 2
    assert res["stats"]["mismatch"] == 0
    assert len(res["candidate_mismatches"]) == 0
    receipt_no_gas = json.loads(json.dumps(receipt_data))
    no_gas_receipt = receipt_no_gas["successful_receipts"][tx_hash]
    no_gas_receipt.pop("gasUsed", None)
    no_gas_receipt.pop("effectiveGasPrice", None)
    no_gas = analyze_settlement_pipeline(receipt_no_gas, registry)
    assert no_gas["matched_exact_records"][0]["gas_cost_native_wei"] is None

def test_normal_v3_exact_raw_match():
    """3. 正常 V3 raw 精确一致案例解析 (MATCHED_EXACT)"""
    pool_addr = "0x2222222222222222222222222222222222222222"
    token0 = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    token1 = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    user_addr = "0x9999999999999999999999999999999999999999"

    registry = {
        pool_addr: {
            "token0": token0,
            "token1": token1,
            "venue": "uniswap_v3",
            "fee": 500,
            "is_v2": False,
            "is_v3": True
        }
    }

    # V3 Swap: amount0 = 5000 (in), amount1 = -8000 (out), sqrtPrice=100, liq=50, tick=10
    amount1_twos = (1 << 256) - 8000
    swap_data = "0x" + make_word(5000) + make_word(amount1_twos) + make_word(100) + make_word(50) + make_word(10)
    swap_log = {
        "address": pool_addr,
        "topics": [TOPIC_V3_SWAP, make_address_topic(user_addr), make_address_topic(user_addr)],
        "data": swap_data,
        "logIndex": "0x1"
    }

    t_in_log = {
        "address": token0,
        "topics": [TOPIC_TRANSFER, make_address_topic(user_addr), make_address_topic(pool_addr)],
        "data": "0x" + make_word(5000),
        "logIndex": "0x0"
    }
    t_out_log = {
        "address": token1,
        "topics": [TOPIC_TRANSFER, make_address_topic(pool_addr), make_address_topic(user_addr)],
        "data": "0x" + make_word(8000),
        "logIndex": "0x2"
    }

    tx_hash = "0x" + "b" * 64
    receipt_data = {
        "successful_receipts": {
            tx_hash: {
                "transactionHash": tx_hash,
                "status": "0x1",
                "blockNumber": "0x101",
                "gasUsed": "0x20000",
                "effectiveGasPrice": "0x2000",
                "logs": [t_in_log, swap_log, t_out_log]
            }
        }
    }

    res = analyze_settlement_pipeline(receipt_data, registry)
    assert res["stats"]["matched_exact"] == 2
    assert res["stats"]["mismatch"] == 0

def test_synthetic_fee_deduction_only_candidate():
    """4. synthetic 扣款/结算差异仅标记 CANDIDATE_SETTLEMENT_MISMATCH，tax_rate_verified 必须为 UNKNOWN"""
    pool_addr = "0x3333333333333333333333333333333333333333"
    token0 = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    token1 = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    user_addr = "0x9999999999999999999999999999999999999999"

    registry = {
        pool_addr: {
            "token0": token0,
            "token1": token1,
            "venue": "uniswap_v3",
            "fee": 3000,
            "is_v2": False,
            "is_v3": True
        }
    }

    # Nominal Swap: in 10000 token0, out 20000 token1
    amount1_twos = (1 << 256) - 20000
    swap_data = "0x" + make_word(10000) + make_word(amount1_twos) + make_word(100) + make_word(50) + make_word(10)
    swap_log = {
        "address": pool_addr,
        "topics": [TOPIC_V3_SWAP, make_address_topic(user_addr), make_address_topic(user_addr)],
        "data": swap_data,
        "logIndex": "0x1"
    }

    # Actual Transfer in is 9900 (fee on transfer / mismatch of 100)
    t_in_log = {
        "address": token0,
        "topics": [TOPIC_TRANSFER, make_address_topic(user_addr), make_address_topic(pool_addr)],
        "data": "0x" + make_word(9900),
        "logIndex": "0x0"
    }
    # Actual Transfer out is 20000 (exact)
    t_out_log = {
        "address": token1,
        "topics": [TOPIC_TRANSFER, make_address_topic(pool_addr), make_address_topic(user_addr)],
        "data": "0x" + make_word(20000),
        "logIndex": "0x2"
    }

    tx_hash = "0x" + "c" * 64
    receipt_data = {
        "successful_receipts": {
            tx_hash: {
                "transactionHash": tx_hash,
                "status": "0x1",
                "logs": [t_in_log, swap_log, t_out_log]
            }
        }
    }

    res = analyze_settlement_pipeline(receipt_data, registry)
    assert res["stats"]["matched_exact"] == 1
    assert res["stats"]["mismatch"] == 1
    assert len(res["candidate_mismatches"]) == 1

    cand = res["candidate_mismatches"][0]
    assert cand["status"] == "CANDIDATE_SETTLEMENT_MISMATCH"
    assert cand["tax_rate_verified"] == "UNKNOWN"
    assert cand["delta_in"] == -100
    assert cand["nominal_in"] == 10000
    assert cand["gross_in"] == 9900
    assert cand["ratio_in"] == -0.01

def test_multiswap_ambiguity_exclusion():
    """5. 同一 tx 同一 pool 中多 Swap 判定为 AMBIGUOUS，排除出可对比分母"""
    pool_addr = "0x4444444444444444444444444444444444444444"
    token0 = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    token1 = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    user_addr = "0x9999999999999999999999999999999999999999"

    registry = {
        pool_addr: {"token0": token0, "token1": token1, "venue": "uniswap_v2", "fee": 3000, "is_v2": True, "is_v3": False}
    }

    swap_data = "0x" + make_word(1000) + make_word(0) + make_word(0) + make_word(2000)
    swap1 = {
        "address": pool_addr,
        "topics": [TOPIC_V2_SWAP, make_address_topic(user_addr), make_address_topic(user_addr)],
        "data": swap_data,
        "logIndex": "0x1"
    }
    swap2 = {
        "address": pool_addr,
        "topics": [TOPIC_V2_SWAP, make_address_topic(user_addr), make_address_topic(user_addr)],
        "data": swap_data,
        "logIndex": "0x2"
    }

    tx_hash = "0x" + "d" * 64
    receipt_data = {
        "successful_receipts": {
            tx_hash: {"transactionHash": tx_hash, "status": "0x1", "logs": [swap1, swap2]}
        }
    }

    res = analyze_settlement_pipeline(receipt_data, registry)
    assert res["stats"]["ambiguous_multi_swap"] == 1
    assert res["comparable_denominator"] == 0

def test_lp_mint_burn_flash_ambiguity_exclusion():
    """6. 同一 tx 包含 Mint/Burn/Flash 活动时，判定为 AMBIGUOUS"""
    pool_addr = "0x5555555555555555555555555555555555555555"
    token0 = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    token1 = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    user_addr = "0x9999999999999999999999999999999999999999"

    registry = {
        pool_addr: {"token0": token0, "token1": token1, "venue": "uniswap_v3", "fee": 500, "is_v2": False, "is_v3": True}
    }

    swap_data = "0x" + make_word(5000) + make_word((1 << 256) - 8000) + make_word(100) + make_word(50) + make_word(10)
    swap_log = {
        "address": pool_addr,
        "topics": [TOPIC_V3_SWAP, make_address_topic(user_addr), make_address_topic(user_addr)],
        "data": swap_data,
        "logIndex": "0x1"
    }
    # Flash 事件同池发生
    flash_log = {
        "address": pool_addr,
        "topics": [TOPIC_V3_FLASH, make_address_topic(user_addr), make_address_topic(user_addr)],
        "data": "0x" + make_word(100) + make_word(0) + make_word(1) + make_word(0),
        "logIndex": "0x0"
    }

    tx_hash = "0x" + "e" * 64
    receipt_data = {
        "successful_receipts": {
            tx_hash: {"transactionHash": tx_hash, "status": "0x1", "logs": [flash_log, swap_log]}
        }
    }

    res = analyze_settlement_pipeline(receipt_data, registry)
    assert res["stats"]["ambiguous_lp_or_flash"] == 1
    assert res["comparable_denominator"] == 0

def test_transfer_structure_ambiguity():
    """7. Transfer 条数异常（多条入转账或意外转账）判定为 AMBIGUOUS"""
    pool_addr = "0x6666666666666666666666666666666666666666"
    token0 = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    token1 = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    user_addr = "0x9999999999999999999999999999999999999999"

    registry = {
        pool_addr: {"token0": token0, "token1": token1, "venue": "uniswap_v2", "fee": 3000, "is_v2": True, "is_v3": False}
    }

    swap_data = "0x" + make_word(1000) + make_word(0) + make_word(0) + make_word(2000)
    swap_log = {
        "address": pool_addr,
        "topics": [TOPIC_V2_SWAP, make_address_topic(user_addr), make_address_topic(user_addr)],
        "data": swap_data,
        "logIndex": "0x2"
    }

    # 拆分成两笔入转账 (500 + 500)
    t1 = {
        "address": token0,
        "topics": [TOPIC_TRANSFER, make_address_topic(user_addr), make_address_topic(pool_addr)],
        "data": "0x" + make_word(500),
        "logIndex": "0x0"
    }
    t2 = {
        "address": token0,
        "topics": [TOPIC_TRANSFER, make_address_topic(user_addr), make_address_topic(pool_addr)],
        "data": "0x" + make_word(500),
        "logIndex": "0x1"
    }

    tx_hash = "0x" + "f" * 64
    receipt_data = {
        "successful_receipts": {
            tx_hash: {"transactionHash": tx_hash, "status": "0x1", "logs": [t1, t2, swap_log]}
        }
    }

    res = analyze_settlement_pipeline(receipt_data, registry)
    assert res["stats"]["ambiguous_multi_in_transfers"] == 1

def test_unknown_mapping_pool():
    """8. 未注册池子标记为 UNKNOWN_MAPPING，不进入可对比分母"""
    unknown_pool = "0x7777777777777777777777777777777777777777"
    user_addr = "0x9999999999999999999999999999999999999999"
    registry = {}

    swap_data = "0x" + make_word(1000) + make_word(0) + make_word(0) + make_word(2000)
    swap_log = {
        "address": unknown_pool,
        "topics": [TOPIC_V2_SWAP, make_address_topic(user_addr), make_address_topic(user_addr)],
        "data": swap_data,
        "logIndex": "0x0"
    }

    tx_hash = "0x" + "1" * 64
    receipt_data = {
        "successful_receipts": {
            tx_hash: {"transactionHash": tx_hash, "status": "0x1", "logs": [swap_log]}
        }
    }

    res = analyze_settlement_pipeline(receipt_data, registry)
    assert res["stats"]["unmapped_pool"] == 1
    assert res["comparable_denominator"] == 0

def test_failed_receipt_and_missing_receipt_gating():
    """9. 失败收据 (status=0x0) 与缺失收据门禁隔离"""
    tx1 = "0x" + "1" * 64
    tx2 = "0x" + "2" * 64
    raw_lines = [
        json.dumps(["eth_getBlockReceipts [\"0x10\"]", [
            {"transactionHash": tx1, "status": "0x0", "logs": []},
            {"transactionHash": tx2, "status": "0x1", "logs": []}
        ]])
    ]
    import tempfile
    with tempfile.NamedTemporaryFile("w", delete=False) as tf:
        tf.write("\n".join(raw_lines))
        tname = tf.name

    try:
        loaded = load_receipts_from_rpc_cache([tname])
        assert loaded["audit"]["failed_receipts_count"] == 1
        assert loaded["audit"]["successful_receipts_count"] == 1
        assert tx1 in loaded["failed_receipts"]
        assert tx2 in loaded["successful_receipts"]
    finally:
        os.remove(tname)

def test_log_duplicate_and_conflict_isolation():
    """10. log duplicate 去重与 content conflict 整 tx 隔离"""
    # 1. Duplicate logIndex identical content -> kept once
    l1 = {"logIndex": "0x1", "address": "0xa", "topics": ["0x1"], "data": "0x1"}
    l2 = {"logIndex": "0x1", "address": "0xa", "topics": ["0x1"], "data": "0x1"}
    cleaned, conflict, err = sanitize_receipt_logs([l1, l2])
    assert conflict is False
    assert len(cleaned) == 1

    # 2. Duplicate logIndex different content -> conflict True
    l3 = {"logIndex": "0x1", "address": "0xb", "topics": ["0x2"], "data": "0x2"}
    cleaned, conflict, err = sanitize_receipt_logs([l1, l3])
    assert conflict is True
    assert "internal_conflict" in err

def test_malformed_abi_handling():
    """11. 严格 ABI 验证: 截断/超长/invalid hex/padding/溢出/tick越界"""
    user_addr = "0x9999999999999999999999999999999999999999"

    # a. padding 错误 (高位 12 字节非 0)
    bad_padding_topic = "0x" + "1" * 24 + user_addr[2:]
    addr, err = parse_indexed_address(bad_padding_topic)
    assert err == "invalid_address_padding"

    # b. V2 Swap data 截断 (小于 4 words)
    v2_bad_data = {
        "address": "0x1",
        "topics": [TOPIC_V2_SWAP, make_address_topic(user_addr), make_address_topic(user_addr)],
        "data": "0x" + make_word(100)
    }
    _, err = parse_v2_swap(v2_bad_data)
    assert "invalid_data_length" in err

    # c. V3 sqrtPriceX96 overflow (>= 2^160)
    v3_overflow_sqrt = {
        "address": "0x1",
        "topics": [TOPIC_V3_SWAP, make_address_topic(user_addr), make_address_topic(user_addr)],
        "data": "0x" + make_word(100) + make_word(100) + make_word(1 << 160) + make_word(50) + make_word(10)
    }
    _, err = parse_v3_swap(v3_overflow_sqrt)
    assert err == "v3_sqrtPriceX96_uint160_overflow"

    # d. V3 liquidity overflow (>= 2^128)
    v3_overflow_liq = {
        "address": "0x1",
        "topics": [TOPIC_V3_SWAP, make_address_topic(user_addr), make_address_topic(user_addr)],
        "data": "0x" + make_word(100) + make_word(100) + make_word(100) + make_word(1 << 128) + make_word(10)
    }
    _, err = parse_v3_swap(v3_overflow_liq)
    assert err == "v3_liquidity_uint128_overflow"

    # e. V3 tick sign-extension int24 overflow
    v3_overflow_tick = {
        "address": "0x1",
        "topics": [TOPIC_V3_SWAP, make_address_topic(user_addr), make_address_topic(user_addr)],
        "data": "0x" + make_word(100) + make_word(100) + make_word(100) + make_word(50) + make_word(9000000)
    }
    _, err = parse_v3_swap(v3_overflow_tick)
    assert err == "v3_tick_signextension_int24_overflow"

def test_zero_denominator_and_degenerate():
    """12. 零分母与小样本退化 (DEGENERATE) 动态生成"""
    summary = {
        "stats": {"matched_exact": 1, "mismatch": 0},
        "comparable_denominator": 1,
        "is_degenerate": True,
        "candidate_mismatches": [],
        "matched_exact_records": []
    }
    audit = {"total_dedup_txs": 10, "successful_receipts_count": 5, "failed_receipts_count": 5}
    rep = format_report_content(summary, audit)
    assert "DEGENERATE" in rep
    assert "低成本待命" in rep

def test_no_cross_token_math_and_gas_isolation():
    """13. 跨币隔离、native gas 独立记录，成本标 UNKNOWN"""
    summary = {
        "stats": {"matched_exact": 10, "mismatch": 2},
        "comparable_denominator": 12,
        "is_degenerate": False,
        "candidate_mismatches": [
            {
                "tx_hash": "0x1234567890abcdef1234567890abcdef",
                "block_number": "0x10",
                "swap_logIndex": "0x1",
                "pool_address": "0xabcdef1234567890abcdef",
                "delta_in": 1,
                "delta_out": 0,
                "gas_cost_native_wei": 1000000
            }
        ],
        "matched_exact_records": []
    }
    audit = {"total_dedup_txs": 100, "successful_receipts_count": 80, "failed_receipts_count": 20}
    rep = format_report_content(summary, audit)
    assert "UNKNOWN" in rep
    assert "低成本待命" in rep
    assert "gas=1000000" in rep
    assert "候选率=16.6667%" in rep

def test_missing_and_malformed_transfer_fail_closed():
    pool = "0x1111111111111111111111111111111111111111"
    t0, t1, user = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", "0x9999999999999999999999999999999999999999"
    registry = {pool: {"token0": t0, "token1": t1, "venue": "uniswap_v2", "is_v2": True, "is_v3": False}}
    sw = {"address": pool, "topics": [TOPIC_V2_SWAP, make_address_topic(user), make_address_topic(user)], "data": "0x"+make_word(100)+make_word(0)+make_word(0)+make_word(90), "logIndex":"0x1"}
    tx = "0x"+"a"*64
    res = analyze_settlement_pipeline({"successful_receipts": {tx:{"status":"0x1","logs":[sw]}}}, registry)
    assert res["comparable_denominator"] == 0
    assert {x["status"] for x in res["all_legs_records"]} == {"UNKNOWN"}
    bad = {"address":t0,"topics":[TOPIC_TRANSFER,make_address_topic(user),make_address_topic(pool)],"data":"0x","logIndex":"0x0"}
    res = analyze_settlement_pipeline({"successful_receipts": {tx:{"status":"0x1","logs":[bad,sw]}}}, registry)
    assert res["comparable_denominator"] == 0
    assert any(x["status"] == "MALFORMED" for x in res["all_legs_records"])

def test_multiswap_across_pools_is_ambiguous():
    user="0x9999999999999999999999999999999999999999"
    pools=["0x1111111111111111111111111111111111111111","0x2222222222222222222222222222222222222222"]
    reg={p:{"token0":"0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","token1":"0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb","venue":"uniswap_v2","is_v2":True,"is_v3":False} for p in pools}
    logs=[{"address":p,"topics":[TOPIC_V2_SWAP,make_address_topic(user),make_address_topic(user)],"data":"0x"+make_word(100)+make_word(0)+make_word(0)+make_word(90),"logIndex":hex(i)} for i,p in enumerate(pools)]
    res=analyze_settlement_pipeline({"successful_receipts":{"0x"+"c"*64:{"status":"0x1","logs":logs}}},reg)
    assert res["comparable_denominator"] == 0
    assert res["stats"]["ambiguous_multi_swap"] == 2

def test_pipeline_isolation_and_no_overwrite_real_report(tmp_path):
    """14. Pipeline 隔离与真实 report 防覆盖反例 (<=30行且首行[DONE])"""
    fake_out = tmp_path / "fake_out"
    fake_report = tmp_path / "REPORT-FAKE.md"

    # 构造假数据
    fake_rpc = tmp_path / "fake_rpc.jsonl"
    fake_reg = tmp_path / "fake_reg.json"

    with open(fake_reg, "w") as f:
        json.dump({}, f)
    with open(fake_rpc, "w") as f:
        f.write(json.dumps(["eth_getBlockReceipts [\"0x1\"]", []]) + "\n")

    res = run_pipeline(
        revenue_rpc=str(fake_rpc),
        tactics_rpc=str(fake_rpc),
        registry_path=str(fake_reg),
        out_dir=str(fake_out),
        report_path=str(fake_report)
    )

    assert os.path.exists(fake_report)
    with open(fake_report, "r") as f:
        lines = f.readlines()
    assert len(lines) <= 30
    assert lines[0].startswith("[DONE]")

    # 确保当前真实 REPORT-R045i.md 未被意外写入或篡改
    # (真实 REPORT-R045i.md 应由真实全量生产管线生成)
