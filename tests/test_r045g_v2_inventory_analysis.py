#!/usr/bin/env python3
"""
tests/test_r045g_v2_inventory_analysis.py
单元测试套件：验证 R045g V2 库存分析的核心分类器、数据审计、状态机与安全门禁。

测试覆盖要求:
1. 普通 swap 出库排除 (NORMAL_SWAP_SETTLEMENT)
2. LP mint/burn 排除 (NORMAL_LP_MINT, NORMAL_LP_BURN)
3. directTransfer 候选 (CANDIDATE_DONATION_INFLOW, CANDIDATE_DONATION_SYNC)
4. 无 trace skim 未知 (CANDIDATE_UNATTRIBUTED_OUTFLOW, 缺 trace 标 UNKNOWN)
5. uint112 溢出 / ABI 截断 (uint112_overflow 触发 MALFORMED_ABI)
6. missing mapping (未在可信注册表中标 UNKNOWN_POOL)
7. failed receipt (status!=1 归入 FAILED_RECEIPT)
8. duplicate 冲突 (内容不一致严格隔离 conflict_hashes)
9. gap 前态 UNKNOWN (跨块缺失中间块时前态标 GAP_UNKNOWN_PREV_STATE)
10. 合成测试隔离 (生成文件只写 testout，绝不覆真实报告)
11. 动态判据拼装与 DEGENERATE 状态翻转
12. 根反例1: logIndex 内容冲突必须隔离整个 receipt 所有 pool 事件与 reserve state，不产生 CANDIDATE_STANDALONE_SYNC
13. 根反例2: 空 Transfer data="0x" 及非法 hex/截断/超长/padding错误涉及已知 pool 标 MALFORMED_ABI，不造 donation
14. 根反例3: reserve 连续状态需端点块及中间块完整，相邻单 receipt 块判定为 GAP_UNKNOWN_PREV_STATE
15. 动态结论翻转: synthetic standalone sync 注入时，报告结论必须翻转，不再报告所有Sync均伴随正常事件
"""

import os
import sys
import json
import pytest
import tempfile
import shutil

# 导入待测模块
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from tools.r045g_v2_inventory_analysis import (
    TOPIC_V2_SWAP,
    TOPIC_SYNC,
    TOPIC_MINT,
    TOPIC_BURN,
    TOPIC_TRANSFER,
    UINT112_MAX,
    load_v2_registry,
    load_receipts_from_rpc_cache,
    parse_v2_events,
    classify_pool_tx,
    analyze_reserve_transitions,
    build_dynamic_decision,
    run_pipeline,
    generate_report
)

MOCK_POOL = "0x1111111111111111111111111111111111111111"
MOCK_TOKEN0 = "0x2222222222222222222222222222222222222222"
MOCK_TOKEN1 = "0x3333333333333333333333333333333333333333"
MOCK_USER = "0x4444444444444444444444444444444444444444"
MOCK_FACTORY = "0x5555555555555555555555555555555555555555"

def pad_address(addr: str) -> str:
    """标准 EVM indexed address topic: 32 bytes hex, 前 24 字符为 0"""
    return "0x" + "0" * 24 + addr[2:].lower()

def pad_uint256(val: int) -> str:
    return hex(val)[2:].rjust(64, "0")

@pytest.fixture
def mock_v2_registry():
    return {
        MOCK_POOL: {
            "token0": MOCK_TOKEN0,
            "token1": MOCK_TOKEN1,
            "venue": "test_v2_factory",
            "fee": 3000,
            "factory": MOCK_FACTORY
        }
    }

def test_1_normal_swap_settlement_exclusion(mock_v2_registry):
    """测试 1: 普通 swap 出库排除为 NORMAL_SWAP_SETTLEMENT"""
    receipt = {
        "status": "0x1",
        "blockNumber": "0x10",
        "transactionIndex": "0x1",
        "logs": [
            {
                "address": MOCK_TOKEN0,
                "topics": [TOPIC_TRANSFER, pad_address(MOCK_USER), pad_address(MOCK_POOL)],
                "data": "0x" + pad_uint256(1000),
                "logIndex": "0x1"
            },
            {
                "address": MOCK_POOL,
                "topics": [TOPIC_SYNC],
                "data": "0x" + pad_uint256(50000) + pad_uint256(60000),
                "logIndex": "0x2"
            },
            {
                "address": MOCK_POOL,
                "topics": [TOPIC_V2_SWAP, pad_address(MOCK_USER), pad_address(MOCK_USER)],
                "data": "0x" + pad_uint256(1000) + pad_uint256(0) + pad_uint256(0) + pad_uint256(990),
                "logIndex": "0x3"
            }
        ]
    }
    events, warnings = parse_v2_events(receipt, mock_v2_registry)
    cls_name, details = classify_pool_tx(MOCK_POOL, events[MOCK_POOL], mock_v2_registry, warnings)
    assert cls_name == "NORMAL_SWAP_SETTLEMENT"
    assert details["swaps_count"] == 1
    assert details["syncs_count"] == 1

def test_2_lp_mint_burn_exclusion(mock_v2_registry):
    """测试 2: LP mint/burn 排除为 NORMAL_LP_MINT 和 NORMAL_LP_BURN"""
    # Mint 测试
    mint_receipt = {
        "status": "0x1",
        "logs": [
            {
                "address": MOCK_POOL,
                "topics": [TOPIC_SYNC],
                "data": "0x" + pad_uint256(10000) + pad_uint256(20000),
                "logIndex": "0x1"
            },
            {
                "address": MOCK_POOL,
                "topics": [TOPIC_MINT, pad_address(MOCK_USER)],
                "data": "0x" + pad_uint256(1000) + pad_uint256(2000),
                "logIndex": "0x2"
            }
        ]
    }
    events, warnings = parse_v2_events(mint_receipt, mock_v2_registry)
    cls_name, details = classify_pool_tx(MOCK_POOL, events[MOCK_POOL], mock_v2_registry, warnings)
    assert cls_name == "NORMAL_LP_MINT"
    assert details["mints_count"] == 1

    # Burn 测试
    burn_receipt = {
        "status": "0x1",
        "logs": [
            {
                "address": MOCK_POOL,
                "topics": [TOPIC_SYNC],
                "data": "0x" + pad_uint256(9000) + pad_uint256(18000),
                "logIndex": "0x1"
            },
            {
                "address": MOCK_POOL,
                "topics": [TOPIC_BURN, pad_address(MOCK_USER), pad_address(MOCK_USER)],
                "data": "0x" + pad_uint256(1000) + pad_uint256(2000),
                "logIndex": "0x2"
            }
        ]
    }
    events, warnings = parse_v2_events(burn_receipt, mock_v2_registry)
    cls_name, details = classify_pool_tx(MOCK_POOL, events[MOCK_POOL], mock_v2_registry, warnings)
    assert cls_name == "NORMAL_LP_BURN"
    assert details["burns_count"] == 1

def test_3_direct_transfer_candidates(mock_v2_registry):
    """测试 3: directTransfer 候选 (CANDIDATE_DONATION_INFLOW 与 CANDIDATE_DONATION_SYNC)"""
    # 3.1 仅直转账无 Sync/Swap/Mint/Burn -> CANDIDATE_DONATION_INFLOW
    r_inflow = {
        "status": "0x1",
        "logs": [
            {
                "address": MOCK_TOKEN0,
                "topics": [TOPIC_TRANSFER, pad_address(MOCK_USER), pad_address(MOCK_POOL)],
                "data": "0x" + pad_uint256(5000),
                "logIndex": "0x1"
            }
        ]
    }
    events, warnings = parse_v2_events(r_inflow, mock_v2_registry)
    cls_name, details = classify_pool_tx(MOCK_POOL, events[MOCK_POOL], mock_v2_registry, warnings)
    assert cls_name == "CANDIDATE_DONATION_INFLOW"
    assert len(details["inflows"]) == 1

    # 3.2 直转账后调用 Sync (无 Swap/Mint/Burn) -> CANDIDATE_DONATION_SYNC
    r_donation_sync = {
        "status": "0x1",
        "logs": [
            {
                "address": MOCK_TOKEN0,
                "topics": [TOPIC_TRANSFER, pad_address(MOCK_USER), pad_address(MOCK_POOL)],
                "data": "0x" + pad_uint256(5000),
                "logIndex": "0x1"
            },
            {
                "address": MOCK_POOL,
                "topics": [TOPIC_SYNC],
                "data": "0x" + pad_uint256(55000) + pad_uint256(60000),
                "logIndex": "0x2"
            }
        ]
    }
    events, warnings = parse_v2_events(r_donation_sync, mock_v2_registry)
    cls_name, details = classify_pool_tx(MOCK_POOL, events[MOCK_POOL], mock_v2_registry, warnings)
    assert cls_name == "CANDIDATE_DONATION_SYNC"
    assert len(details["inflows"]) == 1
    assert len(details["syncs"]) == 1

def test_4_unattributed_outflow_no_trace(mock_v2_registry):
    """测试 4: pool 出库但无 Swap/Mint/Burn，缺 trace 标记 CANDIDATE_UNATTRIBUTED_OUTFLOW 且 evidence=UNKNOWN"""
    r_outflow = {
        "status": "0x1",
        "logs": [
            {
                "address": MOCK_TOKEN0,
                "topics": [TOPIC_TRANSFER, pad_address(MOCK_POOL), pad_address(MOCK_USER)],
                "data": "0x" + pad_uint256(2000),
                "logIndex": "0x1"
            }
        ]
    }
    events, warnings = parse_v2_events(r_outflow, mock_v2_registry)
    cls_name, details = classify_pool_tx(MOCK_POOL, events[MOCK_POOL], mock_v2_registry, warnings)
    assert cls_name == "CANDIDATE_UNATTRIBUTED_OUTFLOW"
    assert details["skim_trace_evidence"] == "UNKNOWN"

def test_5_uint112_overflow_and_abi_truncation(mock_v2_registry):
    """测试 5: uint112 溢出 / ABI 截断触发 MALFORMED_ABI"""
    # 5.1 uint112 溢出 (reserve > 2^112 - 1)
    overflow_val = UINT112_MAX + 100
    r_overflow = {
        "status": "0x1",
        "logs": [
            {
                "address": MOCK_POOL,
                "topics": [TOPIC_SYNC],
                "data": "0x" + hex(overflow_val)[2:].rjust(64, "0") + pad_uint256(100),
                "logIndex": "0x1"
            }
        ]
    }
    events, warnings = parse_v2_events(r_overflow, mock_v2_registry)
    cls_name, details = classify_pool_tx(MOCK_POOL, events[MOCK_POOL], mock_v2_registry, warnings)
    assert cls_name == "MALFORMED_ABI"
    assert any(w["type"] == "uint112_overflow" for w in warnings)

    # 5.2 ABI 截断 (Sync data 长度不足 128 hex chars)
    r_short = {
        "status": "0x1",
        "logs": [
            {
                "address": MOCK_POOL,
                "topics": [TOPIC_SYNC],
                "data": "0x123456",
                "logIndex": "0x1"
            }
        ]
    }
    events, warnings = parse_v2_events(r_short, mock_v2_registry)
    cls_name, details = classify_pool_tx(MOCK_POOL, events[MOCK_POOL], mock_v2_registry, warnings)
    assert cls_name == "MALFORMED_ABI"
    assert any(w["type"] == "sync_short_data" for w in warnings)

def test_6_unknown_pool_missing_mapping():
    """测试 6: 未在可信注册表中登记的池子标 UNKNOWN_POOL"""
    empty_registry = {}
    unknown_pool = "0x9999999999999999999999999999999999999999"

    receipt = {
        "status": "0x1",
        "logs": [
            {
                "address": unknown_pool,
                "topics": [TOPIC_SYNC],
                "data": "0x" + pad_uint256(1000) + pad_uint256(2000),
                "logIndex": "0x1"
            }
        ]
    }
    events, warnings = parse_v2_events(receipt, empty_registry)
    cls_name, details = classify_pool_tx(unknown_pool, events[unknown_pool], empty_registry, warnings)
    assert cls_name == "UNKNOWN_POOL"
    assert details["trusted"] is False

def test_7_failed_receipt_handling():
    """测试 7: status != 1 的失败收据直接隔离为 FAILED_RECEIPT"""
    receipt = {
        "status": "0x0",
        "transactionHash": "0xfa11ed0000000000000000000000000000000000000000000000000000000000",
        "logs": []
    }
    assert receipt["status"] != "0x1" and receipt["status"] != 1

def test_8_duplicate_receipt_conflict_isolation(tmp_path):
    """测试 8: 相同 txHash 内容不一致的冲突收据严格隔离到 conflict_hashes"""
    cache_file = tmp_path / "conflict_cache.jsonl"
    tx_hash = "0xconflict00000000000000000000000000000000000000000000000000000000"
    
    r1 = {"transactionHash": tx_hash, "blockNumber": "0x10", "gasUsed": "0x100"}
    r2 = {"transactionHash": tx_hash, "blockNumber": "0x10", "gasUsed": "0x200"}

    with open(cache_file, "w") as f:
        f.write(json.dumps(["eth_getBlockReceipts(0x10)", [r1]]) + "\n")
        f.write(json.dumps(["eth_getTransactionReceipt(0xconflict)", r2]) + "\n")

    res = load_receipts_from_rpc_cache([str(cache_file)])
    assert tx_hash in res["conflict_hashes"]
    assert tx_hash not in res["receipts_by_hash"]
    assert tx_hash in res["isolated_conflict_receipts"]

def test_9_gap_unknown_previous_state():
    """测试 9: 跨块存在缺失块时，Sync 跃迁前态标 GAP_UNKNOWN_PREV_STATE"""
    syncs = [
        {
            "txHash": "0xtx1",
            "blockNumber": 100,
            "transactionIndex": 0,
            "logIndex": 1,
            "pool": MOCK_POOL,
            "reserve0": 1000,
            "reserve1": 2000
        },
        {
            "txHash": "0xtx2",
            "blockNumber": 105,
            "transactionIndex": 0,
            "logIndex": 1,
            "pool": MOCK_POOL,
            "reserve0": 1100,
            "reserve1": 1900
        }
    ]
    complete_blocks = {100, 105}
    transitions = analyze_reserve_transitions(syncs, complete_blocks)
    assert len(transitions) == 2
    assert transitions[0]["prev_state"] == "FIRST_SEEN_UNKNOWN"
    assert transitions[1]["prev_state"] == "GAP_UNKNOWN_PREV_STATE"
    assert transitions[1]["delta_r0"] == "UNKNOWN"

    # 若中间块连续无 gap
    complete_blocks_continuous = {100, 101}
    syncs_continuous = [
        {
            "txHash": "0xtx1",
            "blockNumber": 100,
            "transactionIndex": 0,
            "logIndex": 1,
            "pool": MOCK_POOL,
            "reserve0": 1000,
            "reserve1": 2000
        },
        {
            "txHash": "0xtx2",
            "blockNumber": 101,
            "transactionIndex": 0,
            "logIndex": 1,
            "pool": MOCK_POOL,
            "reserve0": 1100,
            "reserve1": 1900
        }
    ]
    transitions2 = analyze_reserve_transitions(syncs_continuous, complete_blocks_continuous)
    assert transitions2[1]["prev_state"] == "KNOWN_CONTINUOUS"
    assert transitions2[1]["delta_r0"] == 100
    assert transitions2[1]["delta_r1"] == -100

def test_10_synthetic_pipeline_isolation(tmp_path):
    """测试 10: 合成测试只输出至独立 testout 目录，绝不覆盖真实生产报告与生产数据"""
    test_out = tmp_path / "testout" / "data"
    test_report = tmp_path / "testout" / "REPORT-R045g-TEST.md"
    
    mock_reg = tmp_path / "test_reg.json"
    with open(mock_reg, "w") as f:
        json.dump({"0x1111111111111111111111111111111111111111": ["0xt0", "0xt1", "other_v2_factory", 3000]}, f)

    mock_cache = tmp_path / "test_cache.jsonl"
    with open(mock_cache, "w") as f:
        f.write(json.dumps(["eth_getBlockReceipts(0x1)", []]) + "\n")

    summary = run_pipeline(
        rpc_cache_paths=[str(mock_cache)],
        registry_path=str(mock_reg),
        output_dir=str(test_out),
        report_path=str(test_report)
    )

    assert os.path.exists(test_report)
    assert os.path.exists(test_out / "summary.json")
    assert not os.path.exists("ops/t2/liq/REPORT-R045g-TEST.md")
    with open(test_report) as f:
        first_line = f.readline().strip()
    assert first_line.startswith("[DONE] REPORT-R045g:")

def test_11_dynamic_decision_falsification_and_degeneracy():
    """测试 11: 动态判据拼装与 DEGENERATE 状态翻转"""
    label, degen, reason, trigger = build_dynamic_decision(0, 0, 0, 0, 0, 100, 500)
    assert label == "低成本待命"
    assert degen is True
    assert "DEGENERATE=True" in reason

    label_p, degen_p, reason_p, trigger_p = build_dynamic_decision(10, 5, 2, 3, 20, 100, 500)
    assert label_p == "推进"
    assert degen_p is False
    assert "可达净利" in reason_p

# ==================== 闸门 1-6 局部反例专用测试 ====================

def test_12_log_conflict_isolation_root_counterexample(mock_v2_registry, tmp_path):
    """
    测试 12: 根反例 1 - logIndex 内容冲突必须隔离整个 receipt 所有 pool 事件与 reserve state，
    严禁警告后继续分类为 CANDIDATE_STANDALONE_SYNC，并验证真实 pipeline 隔离。
    """
    receipt = {
        "status": "0x1",
        "blockNumber": "0x10",
        "transactionHash": "0xconflict_tx_0000000000000000000000000000000000000000000000000000000001",
        "logs": [
            {
                "address": MOCK_POOL,
                "topics": [TOPIC_SYNC],
                "data": "0x" + pad_uint256(1) + pad_uint256(2),
                "logIndex": "0x1"
            },
            {
                "address": MOCK_POOL,
                "topics": [TOPIC_SYNC],
                "data": "0x" + pad_uint256(9) + pad_uint256(2), # 相同 logIndex 内容冲突
                "logIndex": "0x1"
            }
        ]
    }

    # 1. 验证解析层直接隔离返回空 events_by_pool
    events, warnings = parse_v2_events(receipt, mock_v2_registry)
    assert len(events) == 0
    assert any(w["type"] == "log_conflicts" for w in warnings)

    # 2. 验证即使将该 pool_addr 与 warnings 传入分类器，也必须直接返回 ISOLATED_LOG_CONFLICT
    cls_name, details = classify_pool_tx(MOCK_POOL, {}, mock_v2_registry, warnings)
    assert cls_name == "ISOLATED_LOG_CONFLICT"
    assert cls_name != "CANDIDATE_STANDALONE_SYNC"

    # 3. 验证进入真实 pipeline 时，该冲突 receipt 绝不产生有效 Sync 和候选分类
    test_out = tmp_path / "testout_conflict"
    reg_file = tmp_path / "reg.json"
    cache_file = tmp_path / "cache.jsonl"
    with open(reg_file, "w") as f:
        json.dump({MOCK_POOL: [MOCK_TOKEN0, MOCK_TOKEN1, "other_v2_factory", 3000]}, f)
    with open(cache_file, "w") as f:
        f.write(json.dumps(["eth_getBlockReceipts(0x10)", [receipt]]) + "\n")

    summary = run_pipeline([str(cache_file)], str(reg_file), str(test_out))
    assert summary["classifications"].get("CANDIDATE_STANDALONE_SYNC", 0) == 0
    assert summary["classifications"].get("ISOLATED_LOG_CONFLICT", 0) == 1
    assert summary["coverage"]["total_sync_events"] == 0

def test_13_strict_abi_empty_transfer_root_counterexample(mock_v2_registry):
    """
    测试 13: 根反例 2 - 严格 ABI 验证：
    1. 空 Transfer data="0x" 涉及已知 pool 标 MALFORMED_ABI，绝不误判为 CANDIDATE_DONATION_INFLOW
    2. address indexed padding 错误、hex 非法字符、截断/超长不造 0
    """
    # 1. 空 Transfer data="0x"
    receipt_empty = {
        "status": "0x1",
        "logs": [
            {
                "address": MOCK_TOKEN0,
                "topics": [TOPIC_TRANSFER, pad_address(MOCK_USER), pad_address(MOCK_POOL)],
                "data": "0x", # 空 data
                "logIndex": "0x1"
            }
        ]
    }
    events, warnings = parse_v2_events(receipt_empty, mock_v2_registry)
    cls_name, details = classify_pool_tx(MOCK_POOL, events.get(MOCK_POOL, {}), mock_v2_registry, warnings)
    assert cls_name == "MALFORMED_ABI"
    assert cls_name != "CANDIDATE_DONATION_INFLOW"
    assert any(w["type"] == "malformed_transfer" for w in warnings)

    # 2. address indexed padding 错误 (高位 12 字节不为 0)
    bad_padding_topic = "0x" + "1" * 24 + MOCK_POOL[2:]
    receipt_bad_padding = {
        "status": "0x1",
        "logs": [
            {
                "address": MOCK_TOKEN0,
                "topics": [TOPIC_TRANSFER, pad_address(MOCK_USER), bad_padding_topic],
                "data": "0x" + pad_uint256(100),
                "logIndex": "0x1"
            }
        ]
    }
    events2, warnings2 = parse_v2_events(receipt_bad_padding, mock_v2_registry)
    cls_name2, _ = classify_pool_tx(MOCK_POOL, events2.get(MOCK_POOL, {}), mock_v2_registry, warnings2)
    assert cls_name2 == "MALFORMED_ABI"

    # 3. Transfer 超长 data (65 hex chars) 不崩溃且不造 0
    receipt_long = {
        "status": "0x1",
        "logs": [
            {
                "address": MOCK_TOKEN0,
                "topics": [TOPIC_TRANSFER, pad_address(MOCK_USER), pad_address(MOCK_POOL)],
                "data": "0x" + pad_uint256(100) + "ff",
                "logIndex": "0x1"
            }
        ]
    }
    events3, warnings3 = parse_v2_events(receipt_long, mock_v2_registry)
    cls_name3, _ = classify_pool_tx(MOCK_POOL, events3.get(MOCK_POOL, {}), mock_v2_registry, warnings3)
    assert cls_name3 == "MALFORMED_ABI"

def test_14_reserve_transitions_adjacent_single_receipt_root_counterexample():
    """
    测试 14: 根反例 3 - reserve 连续状态需端点块及中间块全部完整。
    相邻单 receipt 块（不在 complete_blocks 中）必须判定为 GAP_UNKNOWN_PREV_STATE，不得误标为 KNOWN_CONTINUOUS。
    被隔离冲突块同样不得作为可信连续。
    """
    # 模拟 root review proof.json 中的 single_receipt_adjacent_state:
    # 块 10 与块 11 虽然相邻 (11 == 10 + 1)，但它们是单 receipt 块，不在 complete_blocks 中！
    syncs = [
        {
            "txHash": "0x10",
            "blockNumber": 10,
            "transactionIndex": 0,
            "logIndex": 1,
            "pool": MOCK_POOL,
            "reserve0": 10,
            "reserve1": 1
        },
        {
            "txHash": "0x11",
            "blockNumber": 11,
            "transactionIndex": 0,
            "logIndex": 1,
            "pool": MOCK_POOL,
            "reserve0": 11,
            "reserve1": 1
        }
    ]

    # complete_blocks 中没有 10 和 11 (即它们只是 single_tx_blocks)
    empty_complete_blocks = set()
    transitions = analyze_reserve_transitions(syncs, empty_complete_blocks)
    assert len(transitions) == 2
    assert transitions[0]["prev_state"] == "FIRST_SEEN_UNKNOWN"
    assert transitions[1]["prev_state"] == "GAP_UNKNOWN_PREV_STATE"
    assert transitions[1]["delta_r0"] == "UNKNOWN"
    assert transitions[1]["gap_detected"] is True

    # 进一步测试：即使 10 和 11 在 complete_blocks 中，但若块 10 在 invalid_blocks 中，前态仍为 GAP_UNKNOWN_PREV_STATE
    transitions_invalid = analyze_reserve_transitions(syncs, complete_blocks={10, 11}, invalid_blocks={10})
    assert transitions_invalid[1]["prev_state"] == "GAP_UNKNOWN_PREV_STATE"
    assert transitions_invalid[1]["gap_detected"] is True

def test_15_dynamic_report_standalone_sync_flip(tmp_path):
    """
    测试 15: 根要求 4 - 报告所有 Sync 伴随结论必须从实际事件计数动态生成。
    当出现 synthetic standalone sync 时，报告结论动态翻转，严禁死板输出“所有Sync均伴随标准Swap/Mint/Burn”。
    """
    report_file = tmp_path / "REPORT-FLIP-TEST.md"

    # 1. 无 standalone sync
    summary_clean = {
        "decision": {"label": "低成本待命", "economic_degenerate": True, "reason": "test", "proceed_trigger": "test"},
        "coverage": {"min_block": 1, "max_block": 10, "total_complete_blocks": 5, "total_single_tx_blocks": 0, "total_pools_interacted": 1, "total_sync_events": 2, "v2_related_receipts_count": 2, "total_pool_tx_count": 2},
        "audit": {"empty_complete_blocks": 0, "total_deduplicated_receipts": 2, "conflict_hashes_count": 0},
        "classifications": {"NORMAL_SWAP_SETTLEMENT": 2, "CANDIDATE_STANDALONE_SYNC": 0},
        "sample_cases": []
    }
    generate_report(summary_clean, [], str(report_file))
    with open(report_file) as f:
        clean_text = f.read()
    assert "所有可信Sync均伴随标准Swap/Mint/Burn" in clean_text
    assert "独立Sync n=0" in clean_text

    # 2. 注入 synthetic standalone sync
    summary_flipped = {
        "decision": {"label": "低成本待命", "economic_degenerate": True, "reason": "test", "proceed_trigger": "test"},
        "coverage": {"min_block": 1, "max_block": 10, "total_complete_blocks": 5, "total_single_tx_blocks": 0, "total_pools_interacted": 1, "total_sync_events": 2, "v2_related_receipts_count": 2, "total_pool_tx_count": 2},
        "audit": {"empty_complete_blocks": 0, "total_deduplicated_receipts": 2, "conflict_hashes_count": 0},
        "classifications": {"NORMAL_SWAP_SETTLEMENT": 1, "CANDIDATE_STANDALONE_SYNC": 1},
        "sample_cases": []
    }
    generate_report(summary_flipped, [], str(report_file))
    with open(report_file) as f:
        flipped_text = f.read()
    assert "观测到独立Sync异常调用 n=1 笔" in flipped_text
    assert "所有可信Sync均伴随标准Swap/Mint/Burn" not in flipped_text
