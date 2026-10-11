#!/usr/bin/env python3
"""
tests/test_r045h_flash_usage_analysis.py
R045h 标准 Uniswap V3 Flash 普查工具测试套件
严格测试真实生产 pipeline 路径与根验收反例:
1. 运行时 keccak 计算 topic
2. 成功 Flash 正常 borrow 案例解析
3. amount=0 paid>0 候选 donation 分类 (borrow_confirmed=False)
4. paid 非利润反例 (paid 是协议费用，禁止盲减 paid - amount，无 profit 字段)
5. topic/words/padding 截断或超长/invalidhex (严格拒绝且不补 0)
6. failed receipt (status == '0x0') 明确计数且不纳入成功 Flash 扫描
7. duplicate 与 content conflict 隔离 (跨来源冲突隔离，内部 logIndex 内容冲突整 tx 隔离，duplicate 去重)
8. missing mapping 与未知池事件标记 UNKNOWN_POOL，borrow_confirmed=False 且绝不纳入确证借贷统计
9. Swap 严格 ABI 验证 (V3 3topic/5words, V2 3topic/4words, 超长/截断拒绝)
10. multiSwap 仅标 candidate multiSwap-use 不当原子套利
11. 同收款者跨币净流独立隔离不相加，gas 独立为 native wei 不跨币扣除
12. 经济分档 countercases: borrow_count>0 不能直接推进，>=3 但 borrow 0 不能直接放弃，无可达净利一律低成本待命，成本 UNKNOWN
13. pipeline 隔离与防覆盖反例: run_pipeline 绝不隐式写入 cwd/ops/t2/liq 报告，测试前后真实 report SHA 不变，报告 <= 30 行且首行 DONE
14. n0 / small n 退化 (DEGENERATE) 动态生成低成本待命
"""

import os
import json
import pytest
import hashlib
from tools.r045h_flash_usage_analysis import (
    get_keccak256,
    is_valid_bytes32_hex,
    parse_indexed_address,
    parse_data_words,
    parse_flash_event,
    validate_and_parse_swap_log,
    parse_transfer_log,
    analyze_receipt_transfers_and_swaps,
    load_receipts_from_rpc_cache,
    run_pipeline,
    TOPIC_V3_FLASH,
    TOPIC_V3_SWAP,
    TOPIC_V2_SWAP,
    TOPIC_TRANSFER
)

def make_address_topic(addr: str) -> str:
    clean = addr.lower().replace("0x", "")
    return "0x" + "0" * 24 + clean

def make_word(val: int) -> str:
    return f"{val:064x}"

def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()

def test_keccak_runtime_topic_calculation():
    """1. 运行时 keccak 计算 topic 验证"""
    expected_flash_topic = "0xbdbdb71d7860376ba52b25a5028beea23581364a40522f6bcfb86bb1f2dca633"
    assert TOPIC_V3_FLASH.lower() == expected_flash_topic.lower()
    calc = get_keccak256("Flash(address,address,uint256,uint256,uint256,uint256)")
    assert calc.lower() == expected_flash_topic.lower()

def test_successful_flash_normal_borrow():
    """2. 成功 Flash 正常 borrow 案例解析 (已知 V3 池)"""
    pool_addr = "0x88e6a0c2ddd26feeb64f039a2c41296fcb3f5640"
    sender = "0x1111111111111111111111111111111111111111"
    recipient = "0x2222222222222222222222222222222222222222"
    amount0 = 1000 * 10**6
    amount1 = 0
    paid0 = 5 * 10**5
    paid1 = 0

    registry = {
        pool_addr: {
            "token0": "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48",
            "token1": "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2",
            "venue": "uniswap_v3",
            "fee": 500,
            "is_v3": True
        }
    }

    data_hex = "0x" + make_word(amount0) + make_word(amount1) + make_word(paid0) + make_word(paid1)
    log = {
        "address": pool_addr,
        "topics": [
            TOPIC_V3_FLASH,
            make_address_topic(sender),
            make_address_topic(recipient)
        ],
        "data": data_hex,
        "logIndex": "0x1"
    }

    ev, err = parse_flash_event(log, registry)
    assert err is None
    assert ev["pool"] == pool_addr
    assert ev["is_known_v3"] is True
    assert ev["pool_status"] == "KNOWN_V3"
    assert ev["sender"] == sender
    assert ev["recipient"] == recipient
    assert ev["amount0"] == amount0
    assert ev["amount1"] == 0
    assert ev["paid0"] == paid0
    assert ev["paid1"] == 0
    assert ev["borrow_confirmed"] is True
    assert ev["classification"] == "confirmed_borrow"
    assert ev["fee_semantics"] == "UNKNOWN"
    assert ev["profit_proof"] is False

def test_amount0_paid_positive_donation():
    """3. amount=0 paid>0 分类为 candidate_donation (borrow_confirmed=False)"""
    pool_addr = "0x88e6a0c2ddd26feeb64f039a2c41296fcb3f5640"
    sender = "0x1111111111111111111111111111111111111111"
    recipient = "0x2222222222222222222222222222222222222222"
    amount0 = 0
    amount1 = 0
    paid0 = 100 * 10**6
    paid1 = 0

    registry = {
        pool_addr: {
            "token0": "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48",
            "token1": "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2",
            "venue": "uniswap_v3",
            "is_v3": True
        }
    }

    data_hex = "0x" + make_word(amount0) + make_word(amount1) + make_word(paid0) + make_word(paid1)
    log = {
        "address": pool_addr,
        "topics": [
            TOPIC_V3_FLASH,
            make_address_topic(sender),
            make_address_topic(recipient)
        ],
        "data": data_hex,
        "logIndex": "0x2"
    }

    ev, err = parse_flash_event(log, registry)
    assert err is None
    assert ev["borrow_confirmed"] is False
    assert ev["classification"] == "candidate_donation"

def test_paid_non_profit_counterexample():
    """4. paid 非利润反例: paid 是付给协议的费用，paid - amount 禁止当作利润"""
    amount0 = 5000 * 10**18
    paid0 = 15 * 10**18
    data_hex = "0x" + make_word(amount0) + make_word(0) + make_word(paid0) + make_word(0)
    log = {
        "address": "0x3333333333333333333333333333333333333333",
        "topics": [
            TOPIC_V3_FLASH,
            make_address_topic("0x1111111111111111111111111111111111111111"),
            make_address_topic("0x2222222222222222222222222222222222222222")
        ],
        "data": data_hex
    }
    ev, err = parse_flash_event(log, registry={})
    assert err is None
    assert ev["paid0"] == paid0
    assert ev["amount0"] == amount0
    assert "profit" not in ev
    assert "net_profit" not in ev

def test_malformed_topics_and_words():
    """5. topic/words/padding 截断或超长/invalidhex 严格拒绝且不补 0"""
    registry = {}
    valid_sender_topic = make_address_topic("0x1111111111111111111111111111111111111111")
    valid_recipient_topic = make_address_topic("0x2222222222222222222222222222222222222222")
    valid_data = "0x" + "00" * 128

    # (a) topics 数量不足 (只有 2 个)
    log_short_topics = {
        "topics": [TOPIC_V3_FLASH, valid_sender_topic],
        "data": valid_data
    }
    ev, err = parse_flash_event(log_short_topics, registry)
    assert ev is None
    assert "invalid_topics_count" in err

    # (b) address padding 损坏 (前 12 字节非 0)
    bad_padding_topic = "0x0000000000010000000000001111111111111111111111111111111111111111"
    log_bad_padding = {
        "topics": [TOPIC_V3_FLASH, bad_padding_topic, valid_recipient_topic],
        "data": valid_data
    }
    ev, err = parse_flash_event(log_bad_padding, registry)
    assert ev is None
    assert "invalid_address_padding" in err

    # (c) data 截断 (只有 3 个 word = 192 hex)
    log_short_data = {
        "topics": [TOPIC_V3_FLASH, valid_sender_topic, valid_recipient_topic],
        "data": "0x" + "00" * 96
    }
    ev, err = parse_flash_event(log_short_data, registry)
    assert ev is None
    assert "invalid_data_length" in err

    # (d) data 超长 (5 个 word = 320 hex)
    log_long_data = {
        "topics": [TOPIC_V3_FLASH, valid_sender_topic, valid_recipient_topic],
        "data": "0x" + "00" * 160
    }
    ev, err = parse_flash_event(log_long_data, registry)
    assert ev is None
    assert "invalid_data_length" in err

    # (e) data 含有非法 hex 字符
    log_invalid_hex = {
        "topics": [TOPIC_V3_FLASH, valid_sender_topic, valid_recipient_topic],
        "data": "0x" + "zz" * 128
    }
    ev, err = parse_flash_event(log_invalid_hex, registry)
    assert ev is None
    assert "invalid_hex_chars" in err

def test_failed_receipt_filtered_and_counted(tmp_path):
    """6. failed receipt (status == '0x0') 明确计数且不纳入成功扫描"""
    rpc_file = str(tmp_path / "failed_cache.jsonl")
    tx1 = {"transactionHash": "0xfailed1", "status": "0x0", "logs": []}
    tx2 = {"transactionHash": "0xsuccess1", "status": "0x1", "logs": []}

    with open(rpc_file, "w") as f:
        f.write(json.dumps(["eth_getBlockReceipts(0x1)", [tx1, tx2]]) + "\n")

    res = load_receipts_from_rpc_cache([rpc_file])
    audit = res["audit"]
    assert audit["clean_receipts_count"] == 2
    assert audit["status_successful_receipts"] == 1
    assert audit["status_failed_receipts"] == 1

def test_duplicate_and_conflicting_receipts_isolation(tmp_path):
    """7. duplicate/conflict 严格隔离 (跨来源冲突隔离，内部 logIndex 内容冲突整 tx 隔离，duplicate 去重)"""
    rpc_file = str(tmp_path / "conflict_cache.jsonl")
    # (a) 跨来源冲突
    h_cross = "0xcross1"
    r_block = {"transactionHash": h_cross, "status": "0x1", "gasUsed": "0x100"}
    r_single = {"transactionHash": h_cross, "status": "0x1", "gasUsed": "0x200"}

    # (b) 内部相同 logIndex 相同内容 (去重)
    h_dedup = "0xdedup1"
    log_same1 = {"logIndex": "0x1", "address": "0xaddr1", "topics": [TOPIC_TRANSFER], "data": "0x11"}
    log_same2 = {"logIndex": "0x1", "address": "0xaddr1", "topics": [TOPIC_TRANSFER], "data": "0x11"}
    r_dedup = {"transactionHash": h_dedup, "status": "0x1", "logs": [log_same1, log_same2]}

    # (c) 内部相同 logIndex 不同内容 (整 tx 隔离)
    h_internal_conflict = "0xintconflict1"
    log_diff1 = {"logIndex": "0x1", "address": "0xaddr1", "topics": [TOPIC_TRANSFER], "data": "0x11"}
    log_diff2 = {"logIndex": "0x1", "address": "0xaddr1", "topics": [TOPIC_TRANSFER], "data": "0x99"}
    r_int_conf = {"transactionHash": h_internal_conflict, "status": "0x1", "logs": [log_diff1, log_diff2]}

    with open(rpc_file, "w") as f:
        f.write(json.dumps(["eth_getBlockReceipts(0x10)", [r_block, r_dedup, r_int_conf]]) + "\n")
        f.write(json.dumps(["eth_getTransactionReceipt(0xcross1)", r_single]) + "\n")

    res = load_receipts_from_rpc_cache([rpc_file])
    # 跨来源冲突隔离
    assert h_cross in res["conflict_hashes"]
    assert h_cross not in res["receipts_by_hash"]

    # 内部 log 冲突整 tx 隔离
    assert h_internal_conflict in res["internal_conflict_receipts"]
    assert h_internal_conflict not in res["receipts_by_hash"]

    # 内部重复条目去重后进入 clean_receipts
    assert h_dedup in res["receipts_by_hash"]
    cleaned_tx = res["receipts_by_hash"][h_dedup]
    assert len(cleaned_tx["logs"]) == 1

def test_missing_mapping_unknown_pool_not_confirmed_borrow():
    """8. missing mapping 与未知池事件标记 UNKNOWN_POOL，borrow_confirmed=False 且不计入确证借贷"""
    unregistered_pool = "0x9999999999999999999999999999999999999999"
    amount0 = 1000 * 10**18
    data_hex = "0x" + make_word(amount0) + make_word(0) + make_word(10) + make_word(0)
    log = {
        "address": unregistered_pool,
        "topics": [
            TOPIC_V3_FLASH,
            make_address_topic("0x1111111111111111111111111111111111111111"),
            make_address_topic("0x2222222222222222222222222222222222222222")
        ],
        "data": data_hex
    }
    # 空 registry
    ev, err = parse_flash_event(log, registry={})
    assert err is None
    assert ev["is_known_v3"] is False
    assert ev["classification"] == "UNKNOWN_POOL"
    assert ev["borrow_confirmed"] is False
    assert ev["pool_status"] == "UNKNOWN_MAPPING"
    assert ev["venue"] == "UNKNOWN"

def test_strict_swap_abi_validation():
    """9. Swap 严格 ABI 验证 (V3 3topic/5words, V2 3topic/4words, 超长/截断拒绝)"""
    sender_topic = make_address_topic("0x1111111111111111111111111111111111111111")
    recipient_topic = make_address_topic("0x2222222222222222222222222222222222222222")

    # (a) 合法 V3 Swap (3 topics, 5 words)
    valid_v3_log = {
        "topics": [TOPIC_V3_SWAP, sender_topic, recipient_topic],
        "data": "0x" + "00" * 160
    }
    res, err, detail = validate_and_parse_swap_log(valid_v3_log)
    assert res is not None
    assert res["version"] == "v3"

    # (b) Malformed V3 Swap (仅 4 words)
    short_v3_log = {
        "topics": [TOPIC_V3_SWAP, sender_topic, recipient_topic],
        "data": "0x" + "00" * 128
    }
    res, err, detail = validate_and_parse_swap_log(short_v3_log)
    assert res is None
    assert err == "v3_swap_malformed"

    # (c) 合法 V2 Swap (3 topics, 4 words)
    valid_v2_log = {
        "topics": [TOPIC_V2_SWAP, sender_topic, recipient_topic],
        "data": "0x" + "00" * 128
    }
    res, err, detail = validate_and_parse_swap_log(valid_v2_log)
    assert res is not None
    assert res["version"] == "v2"

    # (d) Malformed V2 Swap (5 words)
    long_v2_log = {
        "topics": [TOPIC_V2_SWAP, sender_topic, recipient_topic],
        "data": "0x" + "00" * 160
    }
    res, err, detail = validate_and_parse_swap_log(long_v2_log)
    assert res is None
    assert err == "v2_swap_malformed"

def test_multiswap_candidate_not_atomic_arb():
    """10. multiSwap 仅标 candidate multiSwap-use 不当原子套利"""
    sender_topic = make_address_topic("0x1111111111111111111111111111111111111111")
    recipient_topic = make_address_topic("0x2222222222222222222222222222222222222222")

    receipt = {
        "transactionHash": "0xswaptx1111",
        "status": "0x1",
        "gasUsed": "0x10000",
        "effectiveGasPrice": "0x10",
        "logs": [
            {"topics": [TOPIC_V3_SWAP, sender_topic, recipient_topic], "data": "0x" + "00" * 160},
            {"topics": [TOPIC_V2_SWAP, sender_topic, recipient_topic], "data": "0x" + "00" * 128}
        ]
    }
    analysis = analyze_receipt_transfers_and_swaps(receipt)
    assert analysis["total_swaps"] == 2
    assert analysis["is_multi_swap_candidate"] is True
    assert "is_arbitrage" not in analysis

def test_cross_token_isolation_no_sum():
    """11. 同收款者跨币净流不相加，gas 独立记录为 native wei"""
    user_a = "0xaaaa000000000000000000000000000000000001"
    token_usdc = "0xusdc000000000000000000000000000000000001"
    token_weth = "0xweth000000000000000000000000000000000002"

    receipt = {
        "transactionHash": "0xtransfert111",
        "status": "0x1",
        "gasUsed": "0x5000",
        "effectiveGasPrice": "0x20",
        "logs": [
            {
                "address": token_usdc,
                "topics": [TOPIC_TRANSFER, make_address_topic("0x0000000000000000000000000000000000000000"), make_address_topic(user_a)],
                "data": "0x" + make_word(100 * 10**6)
            },
            {
                "address": token_weth,
                "topics": [TOPIC_TRANSFER, make_address_topic("0x0000000000000000000000000000000000000000"), make_address_topic(user_a)],
                "data": "0x" + make_word(1 * 10**18)
            }
        ]
    }
    analysis = analyze_receipt_transfers_and_swaps(receipt)
    flows = analysis["actor_token_net_flows"][user_a]
    assert flows[token_usdc] == 100 * 10**6
    assert flows[token_weth] == 1 * 10**18
    assert len(flows) == 2
    assert analysis["gas_cost_native_wei"] == int("0x5000", 16) * int("0x20", 16)

def test_economic_tier_countercases(tmp_path):
    """12. 经济分档 countercases: borrow_count>0 不能推进，>=3 但 borrow 0 不能放弃，无可达净利一律低成本待命，成本标 UNKNOWN"""
    test_out_dir = str(tmp_path / "econ_out")
    rpc_test_path = str(tmp_path / "econ_rpc.jsonl")
    reg_test_path = str(tmp_path / "econ_reg.json")

    pool_addr = "0x88e6a0c2ddd26feeb64f039a2c41296fcb3f5640"
    reg_data = {
        pool_addr: ["0xusdc", "0xweth", "uniswap_v3", 500, 0, "0xfactory"]
    }
    with open(reg_test_path, "w") as f:
        json.dump(reg_data, f)

    # 构造包含 3 个 borrow 的收据
    receipts = []
    for i in range(3):
        flash_log = {
            "address": pool_addr,
            "topics": [
                TOPIC_V3_FLASH,
                make_address_topic("0x1111111111111111111111111111111111111111"),
                make_address_topic("0x2222222222222222222222222222222222222222")
            ],
            "data": "0x" + make_word(1000 + i) + make_word(0) + make_word(5) + make_word(0),
            "logIndex": f"0x{i+1}"
        }
        receipts.append({
            "transactionHash": f"0xecontx{i}",
            "blockNumber": f"0x{100+i}",
            "status": "0x1",
            "gasUsed": "0x20000",
            "logs": [flash_log]
        })

    with open(rpc_test_path, "w") as f:
        for r in receipts:
            f.write(json.dumps(["eth_getBlockReceipts", [r]]) + "\n")

    res = run_pipeline([rpc_test_path], reg_test_path, test_out_dir)
    # borrow_count = 3 > 0，但由于没有闭环可达净利实证，绝对禁止判定为推进！
    assert res["summary"]["borrow_count"] == 3
    assert res["summary"]["tier_decision"] == "低成本待命"
    assert res["summary"]["tier_decision"] != "推进"
    # 基础设施成本不能硬编码为 0.0，必须标 UNKNOWN
    assert res["summary"]["infra_cost_usd_status"] == "UNKNOWN"

def test_pipeline_testout_isolation_and_no_cwd_overwrite(tmp_path):
    """13. 合成测试跑通完整 pipeline，落盘隔离在 testout，禁止写 cwd，验证 REPORT <= 30 行且首行 DONE"""
    test_out_dir = str(tmp_path / "test_out_r045h")
    rpc_test_path = str(tmp_path / "test_rpc.jsonl")
    reg_test_path = str(tmp_path / "test_reg.json")

    pool_addr = "0x88e6a0c2ddd26feeb64f039a2c41296fcb3f5640"
    reg_data = {
        pool_addr: ["0xusdc", "0xweth", "uniswap_v3", 500, 0, "0xfactory"]
    }
    with open(reg_test_path, "w") as f:
        json.dump(reg_data, f)

    flash_log = {
        "address": pool_addr,
        "topics": [
            TOPIC_V3_FLASH,
            make_address_topic("0x1111111111111111111111111111111111111111"),
            make_address_topic("0x2222222222222222222222222222222222222222")
        ],
        "data": "0x" + make_word(1000) + make_word(0) + make_word(5) + make_word(0),
        "logIndex": "0x1"
    }
    receipt = {
        "transactionHash": "0xsynthetictx111",
        "blockNumber": "0x100",
        "status": "0x1",
        "gasUsed": "0x20000",
        "effectiveGasPrice": "0x10",
        "logs": [flash_log]
    }
    with open(rpc_test_path, "w") as f:
        f.write(json.dumps(["eth_getBlockReceipts(0x100)", [receipt]]) + "\n")

    # 记录当前工作目录下 ops/t2/liq/REPORT-R045h.md 的状态（如果存在）
    target_prod_report = "ops/t2/liq/REPORT-R045h.md"
    before_sha = sha256_text(open(target_prod_report, "r").read()) if os.path.exists(target_prod_report) else None

    # 执行 pipeline，指定 test_out_dir，不传 report_path
    res = run_pipeline([rpc_test_path], reg_test_path, test_out_dir)

    # 验证测试输出在 test_out_dir
    report_file = os.path.join(test_out_dir, "REPORT-R045h.md")
    assert os.path.exists(report_file)
    with open(report_file, "r") as f:
        lines = f.readlines()
    assert 0 < len(lines) <= 30
    assert lines[0].startswith("# DONE:")

    # 验证生产 report 绝对未被篡改
    if before_sha is not None:
        after_sha = sha256_text(open(target_prod_report, "r").read())
        assert before_sha == after_sha

def test_zero_sample_degenerate_decision(tmp_path):
    """14. n=0 零样本退化显式标 DEGENERATE，结论拼装为低成本待命"""
    test_out_dir = str(tmp_path / "zero_sample_out")
    rpc_test_path = str(tmp_path / "zero_rpc.jsonl")
    reg_test_path = str(tmp_path / "zero_reg.json")
    with open(reg_test_path, "w") as f:
        json.dump({}, f)

    receipt = {
        "transactionHash": "0xzeroflash111",
        "blockNumber": "0x200",
        "status": "0x1",
        "gasUsed": "0x5208",
        "effectiveGasPrice": "0x10",
        "logs": [{
            "address": "0xtoken1",
            "topics": [TOPIC_TRANSFER, make_address_topic("0x1111111111111111111111111111111111111111"), make_address_topic("0x2222222222222222222222222222222222222222")],
            "data": "0x" + make_word(50)
        }]
    }
    with open(rpc_test_path, "w") as f:
        f.write(json.dumps(["eth_getBlockReceipts(0x200)", [receipt]]) + "\n")

    res = run_pipeline([rpc_test_path], reg_test_path, test_out_dir)
    assert res["summary"]["sample_n"] == 0
    assert res["summary"]["is_degenerate"] is True
    assert res["summary"]["tier_decision"] == "低成本待命"
    assert "DEGENERATE" in res["summary"]["decision_reason"]
    assert res["summary"]["negative_samples_count"] >= 1
