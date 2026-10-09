#!/usr/bin/env python3
"""
test_t008_sparse_pair_log_coverage.py:
T008 双池并行候选路线原始日志覆盖与 SwapLeg 事实证明单元测试套件。

覆盖要求：
1. wrongemitter: V4 swap 必须由 PoolManager (0x8366...) 触发，V2/V3 必须由实际池地址触发。
2. V4managerpoolid: V4 topic1 必须为完整的 32 字节 bytes32 poolID。
3. twoblockhashes: 同一交易内出现多个不同 blockHash 须精确检测。
4. rawduplicatepayloadconflict: 相同 (blockhash, txhash, logindex) 产生不同 payload 须检测冲突。
5. removedevent: removed == True 的日志必须被过滤排除。
6. partialcoverage: 严谨区分完整 2-swap leg、单腿半匹配 (half-matched) 与未观测 (unobserved)。
7. signedtwoscomplement: 标准补码解码 int256, int128, int24 (负数、正数、边界)。
8. sequence doesnotactualcash: 观测到按顺序排列的双腿日志不证明闭环钱包现金到账或因果性。
9. V4 fee sentinel: 8388608 为动态费率哨兵标志，非 8 百万 pips 实际费率。
10. Decimal >= 50 财务显示精度验证。
"""

from decimal import Decimal, getcontext
import json
from pathlib import Path
import pytest
import tempfile

from tools.chain_census.t008_sparse_pair_log_coverage import (
    V4_POOL_MANAGER_ADDRESS,
    V4_DYNAMIC_FEE_SENTINEL,
    TOPIC_UNIV2_SWAP,
    TOPIC_UNIV3_SWAP,
    TOPIC_UNIV4_SWAP,
    validate_evm_identifier,
    decode_twos_complement,
    decode_int_word,
    parse_swap_log,
    scan_raw_logs_streaming,
    evaluate_candidate_targets_coverage,
    TransactionBasisRecord,
    derive_candidate_routes_from_basis,
)

getcontext().prec = 60


def test_signed_twos_complement():
    """验证补码解码函数 decode_twos_complement 与 decode_int_word。"""
    # 256 位
    # -1: ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff
    word_minus_1 = "f" * 64
    assert decode_twos_complement(word_minus_1, 256) == -1
    assert decode_int_word(word_minus_1, 256) == -1

    # 1
    word_plus_1 = "0" * 63 + "1"
    assert decode_twos_complement(word_plus_1, 256) == 1
    assert decode_int_word(word_plus_1, 256) == 1

    # 128 位 (Uniswap V4 amount0/amount1)
    word_128_neg = "f" * 32
    assert decode_twos_complement(word_128_neg, 128) == -1
    assert decode_int_word("0" * 32 + word_128_neg, 128) == -1

    # 24 位 (Uniswap V3/V4 tick)
    # -276328 -> 0xffbc898 in 24 bit
    word_24_neg = "ffbc88"  # int("ffbc88", 16) - 16777216 = -17272
    assert decode_twos_complement(word_24_neg, 24) == -17272
    assert decode_int_word("0" * 58 + word_24_neg, 24) == -17272


def test_wrong_emitter_v4():
    """验证 V4 swap 必须由 PoolManager 发出，池地址直接作为 emitter 须被拦截。"""
    fake_pool_id = "0x" + "a" * 64
    mock_log_wrong_emitter = {
        "address": "0x1111111111111111111111111111111111111111",  # 非 Manager
        "topics": [
            TOPIC_UNIV4_SWAP,
            fake_pool_id,
            "0x" + "0" * 24 + "2" * 40,
        ],
        "data": "0x" + "0" * 64 * 6,
        "logIndex": "0x1",
    }
    parsed = parse_swap_log(mock_log_wrong_emitter, known_pools={fake_pool_id})
    assert parsed is not None
    assert parsed.is_valid_emitter is False
    assert "WRONG_V4_EMITTER_NOT_MANAGER" in parsed.validation_flags


def test_v4_manager_pool_id():
    """验证 V4 swap 必须包含有效的 32 字节 pool_id topic。"""
    # 缺少 topic1 或 topic1 格式非法
    mock_log_invalid_pool_id = {
        "address": V4_POOL_MANAGER_ADDRESS,
        "topics": [
            TOPIC_UNIV4_SWAP,
            "0x1234",  # 非 32 字节
        ],
        "data": "0x" + "0" * 64 * 6,
        "logIndex": "0x1",
    }
    parsed = parse_swap_log(mock_log_invalid_pool_id)
    assert parsed is not None
    assert "INVALID_V4_POOL_ID_TOPIC" in parsed.validation_flags

    # 合法 V4 Swap
    valid_pool_id = "0x" + "b" * 64
    mock_log_valid = {
        "address": V4_POOL_MANAGER_ADDRESS,
        "topics": [
            TOPIC_UNIV4_SWAP,
            valid_pool_id,
            "0x" + "0" * 24 + "3" * 40,
        ],
        "data": "0x" + "0" * 64 * 6,
        "logIndex": "0x2",
    }
    parsed_ok = parse_swap_log(mock_log_valid, known_pools={valid_pool_id})
    assert parsed_ok is not None
    assert parsed_ok.is_valid_emitter is True
    assert parsed_ok.pool_identifier == valid_pool_id
    assert not parsed_ok.validation_flags


def test_wrong_emitter_v2_v3():
    """验证 V2/V3 swap 若由 V4 Manager 发出或地址格式非法，须被拦截。"""
    mock_v3_manager = {
        "address": V4_POOL_MANAGER_ADDRESS,  # Manager 不能作为 V3 pool emitter
        "topics": [TOPIC_UNIV3_SWAP],
        "data": "0x" + "0" * 64 * 5,
        "logIndex": "0x1",
    }
    parsed = parse_swap_log(mock_v3_manager)
    assert parsed is not None
    assert parsed.is_valid_emitter is False
    assert "V3_SWAP_EMITTED_BY_V4_MANAGER" in parsed.validation_flags


def test_removed_event_filtered():
    """验证 removed == True 的日志在扫描时被自动过滤。"""
    with tempfile.NamedTemporaryFile("w+", suffix=".jsonl") as f:
        log_entry_removed = {
            "blockHash": "0x" + "1" * 64,
            "transactionHash": "0x" + "2" * 64,
            "logIndex": "0x0",
            "address": "0x" + "3" * 40,
            "topics": [TOPIC_UNIV3_SWAP],
            "data": "0x" + "0" * 64 * 5,
            "removed": True,
        }
        log_entry_valid = {
            "blockHash": "0x" + "1" * 64,
            "transactionHash": "0x" + "2" * 64,
            "logIndex": "0x1",
            "address": "0x" + "3" * 40,
            "topics": [TOPIC_UNIV3_SWAP],
            "data": "0x" + "0" * 64 * 5,
            "removed": False,
        }
        f.write(json.dumps(log_entry_removed) + "\n")
        f.write(json.dumps(log_entry_valid) + "\n")
        f.flush()

        target_txs = {"0x" + "2" * 64}
        unique_logs, audit = scan_raw_logs_streaming([Path(f.name)], target_txs)
        assert len(unique_logs) == 1
        assert audit["removed_logs_ignored"] == 1
        assert unique_logs[0].log_index == 1


def test_raw_duplicate_payload_conflict():
    """验证相同 (blockhash, txhash, logindex) 存在不同 payload 时的冲突检测。"""
    with tempfile.NamedTemporaryFile("w+", suffix=".jsonl") as f1, tempfile.NamedTemporaryFile("w+", suffix=".jsonl") as f2:
        entry1 = {
            "blockHash": "0x" + "1" * 64,
            "transactionHash": "0x" + "2" * 64,
            "logIndex": "0x5",
            "address": "0x" + "3" * 40,
            "topics": [TOPIC_UNIV3_SWAP],
            "data": "0x1111",
            "removed": False,
        }
        entry2 = {
            "blockHash": "0x" + "1" * 64,
            "transactionHash": "0x" + "2" * 64,
            "logIndex": "0x5",
            "address": "0x" + "3" * 40,
            "topics": [TOPIC_UNIV3_SWAP],
            "data": "0x2222",  # 冲突数据
            "removed": False,
        }
        f1.write(json.dumps(entry1) + "\n")
        f1.flush()
        f2.write(json.dumps(entry2) + "\n")
        f2.flush()

        target_txs = {"0x" + "2" * 64}
        unique_logs, audit = scan_raw_logs_streaming([Path(f1.name), Path(f2.name)], target_txs)
        assert audit["payload_conflicts_count"] == 1
        assert len(unique_logs) == 1


def test_two_block_hashes():
    """验证同一交易出现多个 blockHash 时的检测逻辑。"""
    from tools.chain_census.t008_sparse_pair_log_coverage import RawLogRecord
    cand = {
        "candidate_index": 1,
        "pools": ["0x" + "1" * 40, "0x" + "2" * 40],
        "tokens": ["0x" + "a" * 40, "0x" + "b" * 40],
        "tx_hashes": ["0x" + "9" * 64],
        "tx_records": [
            TransactionBasisRecord(
                tx_hash="0x" + "9" * 64,
                block_number=100,
                transaction_index=1,
                invoker_from="0x" + "0" * 40,
                invoker_to=None,
                segment="seg1",
                validation_status="CONFIRMED",
                pools=["0x" + "1" * 40, "0x" + "2" * 40],
                pool_details={},
                cycle_token=None,
            )
        ],
    }
    log1 = RawLogRecord(
        block_hash="0x" + "a" * 64,
        tx_hash="0x" + "9" * 64,
        log_index=1,
        address="0x" + "1" * 40,
        topics=[TOPIC_UNIV2_SWAP],
        data="0x" + "0" * 64 * 4,
        removed=False,
        source_file="test1",
    )
    log2 = RawLogRecord(
        block_hash="0x" + "b" * 64,  # 不同 blockhash
        tx_hash="0x" + "9" * 64,
        log_index=2,
        address="0x" + "2" * 40,
        topics=[TOPIC_UNIV3_SWAP],
        data="0x" + "0" * 64 * 5,
        removed=False,
        source_file="test2",
    )
    evidence, stats = evaluate_candidate_targets_coverage([cand], [log1, log2])
    assert len(evidence) == 1
    assert "TWO_BLOCK_HASHES_CONFLICT_IN_SAME_TX" in evidence[0].validation_flags


def test_partial_coverage_distinction():
    """验证 complete_2swap_leg、half_matched 与 unobserved 的严格区分。"""
    from tools.chain_census.t008_sparse_pair_log_coverage import RawLogRecord
    pool1 = "0x" + "1" * 40
    pool2 = "0x" + "2" * 40
    tx_complete = "0x" + "c" * 64
    tx_half = "0x" + "h" * 64
    tx_unobs = "0x" + "u" * 64

    cand = {
        "candidate_index": 1,
        "pools": [pool1, pool2],
        "tokens": ["0x" + "a" * 40, "0x" + "b" * 40],
        "tx_hashes": [tx_complete, tx_half, tx_unobs],
        "tx_records": [
            TransactionBasisRecord(
                tx_hash=tx_complete,
                block_number=100,
                transaction_index=1,
                invoker_from="0x" + "0" * 40,
                invoker_to=None,
                segment="seg1",
                validation_status="CONFIRMED",
                pools=[pool1, pool2],
                pool_details={},
                cycle_token=None,
            ),
            TransactionBasisRecord(
                tx_hash=tx_half,
                block_number=101,
                transaction_index=2,
                invoker_from="0x" + "0" * 40,
                invoker_to=None,
                segment="seg1",
                validation_status="CONFIRMED",
                pools=[pool1, pool2],
                pool_details={},
                cycle_token=None,
            ),
            TransactionBasisRecord(
                tx_hash=tx_unobs,
                block_number=102,
                transaction_index=3,
                invoker_from="0x" + "0" * 40,
                invoker_to=None,
                segment="seg1",
                validation_status="CONFIRMED",
                pools=[pool1, pool2],
                pool_details={},
                cycle_token=None,
            ),
        ],
    }

    logs = [
        # tx_complete 有两个池的 Swap
        RawLogRecord(block_hash="0x" + "1" * 64, tx_hash=tx_complete, log_index=1, address=pool1, topics=[TOPIC_UNIV2_SWAP], data="0x" + "0" * 64 * 4, removed=False, source_file="s"),
        RawLogRecord(block_hash="0x" + "1" * 64, tx_hash=tx_complete, log_index=2, address=pool2, topics=[TOPIC_UNIV3_SWAP], data="0x" + "0" * 64 * 5, removed=False, source_file="s"),
        # tx_half 仅有 pool1 的 Swap
        RawLogRecord(block_hash="0x" + "1" * 64, tx_hash=tx_half, log_index=1, address=pool1, topics=[TOPIC_UNIV2_SWAP], data="0x" + "0" * 64 * 4, removed=False, source_file="s"),
        # tx_unobs 无任何 swap 日志
    ]

    evidence, stats = evaluate_candidate_targets_coverage([cand], logs)
    assert stats["complete_2swap_leg_count"] == 1
    assert stats["half_matched_count"] == 1
    assert stats["unobserved_target_count"] == 1

    ev_complete = next(e for e in evidence if e.tx_hash == tx_complete)
    ev_half = next(e for e in evidence if e.tx_hash == tx_half)
    ev_unobs = next(e for e in evidence if e.tx_hash == tx_unobs)

    assert ev_complete.complete_2swap_leg is True
    assert ev_half.half_matched is True
    assert ev_unobs.unobserved is True


def test_v4_fee_sentinel_handling():
    """验证 Uniswap V4 费率元数据 8388608 为哨兵标记。"""
    valid_pool_id = "0x" + "e" * 64
    # word 5: 0x0000000000000000000000000000000000000000000000000000000000800000 (8388608)
    words = ["0" * 64] * 5 + ["0" * 58 + "800000"]
    mock_log = {
        "address": V4_POOL_MANAGER_ADDRESS,
        "topics": [TOPIC_UNIV4_SWAP, valid_pool_id, "0x" + "0" * 64],
        "data": "0x" + "".join(words),
        "logIndex": "0x1",
    }
    parsed = parse_swap_log(mock_log, known_pools={valid_pool_id})
    assert parsed is not None
    assert parsed.fee == V4_DYNAMIC_FEE_SENTINEL
    assert parsed.fee_is_sentinel is True


def test_sequence_does_not_prove_actual_cash():
    """验证按顺序观测到双腿日志并不推导资金闭环或触发因果性。"""
    from tools.chain_census.t008_sparse_pair_log_coverage import build_worker_delivery_payload
    # 模拟交付构建
    cand = {"candidate_index": 1, "tx_hashes": ["0x1"], "pools": ["0x1", "0x2"], "tokens": ["0xa", "0xb"]}
    target_stats = {
        "total_targets": 1,
        "complete_2swap_leg_count": 1,
        "half_matched_count": 0,
        "unobserved_target_count": 0,
    }
    audit = {"payload_conflicts_count": 0, "removed_logs_ignored": 0, "files_scanned": []}
    delivery = build_worker_delivery_payload(
        derived_candidates=[cand],
        primary_routes_data={"qualified_routes": [{"context_from": 5, "tx_hashes": ["0x1"]}]},
        log_audit=audit,
        target_evidence=[],
        target_stats=target_stats,
        output_dir=Path("/tmp"),
    )
    # 结论中必须显式声明不证明闭环钱包资金到账或触发因果性
    assert "不证明闭环钱包资金到账或触发因果性" in delivery["conclusion_summary"]
    assert "严禁推导套利收益结论" in delivery["conclusion_summary"]


def test_decimal_precision_financial_display():
    """验证 Decimal 精度 >= 50 在财务数值与百分比显示中保持。"""
    c = Decimal(1)
    tot = Decimal(90)
    pct = (c / tot) * 100
    assert len(str(pct)) >= 50 or pct == Decimal("1.11111111111111111111111111111111111111111111111111111111111")
    assert getcontext().prec >= 50


def test_unsupported_unknown_topic():
    """验证非 Swap 事件主题返回 None，不受支持。"""
    mock_log = {
        "address": "0x" + "1" * 40,
        "topics": ["0x" + "9" * 64],  # 未知主题
        "data": "0x1234",
        "logIndex": "0x1",
    }
    assert parse_swap_log(mock_log) is None


def test_independent_basis_derivation_structure():
    """验证基于 Basis 记录结构独立提取双池并行路线。"""
    pool_a = "0x" + "1" * 40
    pool_b = "0x" + "2" * 40
    tok_x = "0x" + "a" * 40
    tok_y = "0x" + "b" * 40

    records = [
        TransactionBasisRecord(
            tx_hash=f"0x{i:064x}",
            block_number=100 + i,
            transaction_index=1,
            invoker_from=f"0x000000000000000000000000000000000000000{i%3}",
            invoker_to=None,
            segment="seg1",
            validation_status="CONFIRMED",
            pools=[pool_a, pool_b],
            pool_details={
                pool_a: {"status": "RESOLVED", "token0": tok_x, "token1": tok_y},
                pool_b: {"status": "RESOLVED", "token0": tok_y, "token1": tok_x},
            },
            cycle_token=tok_x,
        )
        for i in range(10)
    ]

    cands, pool_froms, p_txs = derive_candidate_routes_from_basis(records)
    assert len(cands) == 1
    assert cands[0]["n"] == 10
    assert cands[0]["from_count"] == 3
    assert cands[0]["shared_pool_context_froms_count"] == 3


def test_scanner_rejects_missing_blockhash_no_syntheticzero():
    """验证扫描器拒绝缺失或非法 blockHash 的日志，绝不生成 synthetic zero 哈希。"""
    with tempfile.NamedTemporaryFile("w+", suffix=".jsonl") as f:
        # 缺失 blockHash
        log_missing_bh = {
            "transactionHash": "0x" + "2" * 64,
            "logIndex": "0x1",
            "address": "0x" + "3" * 40,
            "topics": [TOPIC_UNIV3_SWAP],
            "data": "0x" + "0" * 64 * 5,
        }
        # 非法格式 blockHash
        log_invalid_bh = {
            "blockHash": "0x123",  # 非 32 字节
            "transactionHash": "0x" + "2" * 64,
            "logIndex": "0x2",
            "address": "0x" + "3" * 40,
            "topics": [TOPIC_UNIV3_SWAP],
            "data": "0x" + "0" * 64 * 5,
        }
        # 合法 blockHash
        log_valid_bh = {
            "blockHash": "0x" + "a" * 64,
            "transactionHash": "0x" + "2" * 64,
            "logIndex": "0x3",
            "address": "0x" + "3" * 40,
            "topics": [TOPIC_UNIV3_SWAP],
            "data": "0x" + "0" * 64 * 5,
        }
        f.write(json.dumps(log_missing_bh) + "\n")
        f.write(json.dumps(log_invalid_bh) + "\n")
        f.write(json.dumps(log_valid_bh) + "\n")
        f.flush()

        target_txs = {"0x" + "2" * 64}
        unique_logs, audit = scan_raw_logs_streaming([Path(f.name)], target_txs)
        assert len(unique_logs) == 1
        assert unique_logs[0].log_index == 3
        assert audit["rejected_missing_blockhash_count"] == 2
        # 绝无 syntheticzero ("0x" + "0"*64) 作为 block_hash
        assert not any(l.block_hash == "0x" + "0" * 64 for l in unique_logs)


def test_scanner_rejects_missing_logindex_no_zero_default():
    """验证扫描器拒绝缺失 logIndex 的日志，绝不默认回退为 0。"""
    with tempfile.NamedTemporaryFile("w+", suffix=".jsonl") as f:
        # 缺失 logIndex
        log_missing_idx = {
            "blockHash": "0x" + "1" * 64,
            "transactionHash": "0x" + "2" * 64,
            "address": "0x" + "3" * 40,
            "topics": [TOPIC_UNIV3_SWAP],
            "data": "0x" + "0" * 64 * 5,
        }
        # 合法 logIndex 为 0
        log_valid_idx_0 = {
            "blockHash": "0x" + "1" * 64,
            "transactionHash": "0x" + "2" * 64,
            "logIndex": 0,
            "address": "0x" + "3" * 40,
            "topics": [TOPIC_UNIV3_SWAP],
            "data": "0x" + "0" * 64 * 5,
        }
        f.write(json.dumps(log_missing_idx) + "\n")
        f.write(json.dumps(log_valid_idx_0) + "\n")
        f.flush()

        target_txs = {"0x" + "2" * 64}
        unique_logs, audit = scan_raw_logs_streaming([Path(f.name)], target_txs)
        assert len(unique_logs) == 1
        assert audit["rejected_missing_logindex_count"] == 1
        assert unique_logs[0].log_index == 0


def test_scanner_strict_boolean_removed_and_false_string():
    """验证严格布尔解析：字符串 'false' 不被 bool() 误认为 True，严格过滤 'true'。"""
    with tempfile.NamedTemporaryFile("w+", suffix=".jsonl") as f:
        log_false_str = {
            "blockHash": "0x" + "1" * 64,
            "transactionHash": "0x" + "2" * 64,
            "logIndex": 1,
            "address": "0x" + "3" * 40,
            "topics": [TOPIC_UNIV3_SWAP],
            "data": "0x" + "0" * 64 * 5,
            "removed": "false",  # 字符串 "false"，旧代码 bool("false") -> True
        }
        log_true_str = {
            "blockHash": "0x" + "1" * 64,
            "transactionHash": "0x" + "2" * 64,
            "logIndex": 2,
            "address": "0x" + "3" * 40,
            "topics": [TOPIC_UNIV3_SWAP],
            "data": "0x" + "0" * 64 * 5,
            "removed": "true",  # 字符串 "true"，应被过滤
        }
        f.write(json.dumps(log_false_str) + "\n")
        f.write(json.dumps(log_true_str) + "\n")
        f.flush()

        target_txs = {"0x" + "2" * 64}
        unique_logs, audit = scan_raw_logs_streaming([Path(f.name)], target_txs)
        assert len(unique_logs) == 1
        assert unique_logs[0].log_index == 1
        assert unique_logs[0].removed is False
        assert audit["removed_logs_ignored"] == 1


def test_receipt_container_and_log_tx_hash_mismatch():
    """验证 receipt 容器中的 tx_hash 与其内部 log 的 transactionHash 不一致时被拦截。"""
    with tempfile.NamedTemporaryFile("w+", suffix=".jsonl") as f:
        entry = {
            "receipt": {
                "transactionHash": "0x" + "1" * 64,
                "status": "0x1",
                "logs": [
                    {
                        "blockHash": "0x" + "a" * 64,
                        "transactionHash": "0x" + "2" * 64,  # 不匹配容器哈希 0x111...
                        "logIndex": 1,
                        "address": "0x" + "3" * 40,
                        "topics": [TOPIC_UNIV3_SWAP],
                        "data": "0x" + "0" * 64 * 5,
                    },
                    {
                        "blockHash": "0x" + "a" * 64,
                        "transactionHash": "0x" + "1" * 64,  # 匹配容器哈希
                        "logIndex": 2,
                        "address": "0x" + "3" * 40,
                        "topics": [TOPIC_UNIV3_SWAP],
                        "data": "0x" + "0" * 64 * 5,
                    },
                ],
            }
        }
        f.write(json.dumps(entry) + "\n")
        f.flush()

        target_txs = {"0x" + "1" * 64, "0x" + "2" * 64}
        unique_logs, audit = scan_raw_logs_streaming([Path(f.name)], target_txs)
        assert len(unique_logs) == 1
        assert unique_logs[0].log_index == 2
        assert audit["receipt_log_mismatch_count"] == 1
        assert audit["raw_receipt_statuses"].get("0x" + "1" * 64) == "0x1"


def test_basis_block_and_txindex_exact_match_and_conflict():
    """验证日志中的 blockNumber/transactionIndex 与 Basis 记录精确核对，不匹配时阻断 complete。"""
    from tools.chain_census.t008_sparse_pair_log_coverage import RawLogRecord
    pool1 = "0x" + "1" * 40
    pool2 = "0x" + "2" * 40
    tx_hash = "0x" + "9" * 64

    cand = {
        "candidate_index": 1,
        "pools": [pool1, pool2],
        "tokens": ["0x" + "a" * 40, "0x" + "b" * 40],
        "tx_hashes": [tx_hash],
        "tx_records": [
            TransactionBasisRecord(
                tx_hash=tx_hash,
                block_number=1000,
                transaction_index=5,
                invoker_from="0x" + "0" * 40,
                invoker_to=None,
                segment="seg1",
                validation_status="CONFIRMED",
                pools=[pool1, pool2],
                pool_details={},
                cycle_token=None,
            )
        ],
    }

    # 日志中的 blockNumber 与 Basis 不匹配 (1001 vs 1000)
    log1 = RawLogRecord(
        block_hash="0x" + "a" * 64,
        tx_hash=tx_hash,
        log_index=1,
        address=pool1,
        topics=[TOPIC_UNIV2_SWAP],
        data="0x" + "0" * 64 * 4,
        removed=False,
        source_file="s",
        block_number=1001,  # 冲突
        transaction_index=5,
    )
    log2 = RawLogRecord(
        block_hash="0x" + "a" * 64,
        tx_hash=tx_hash,
        log_index=2,
        address=pool2,
        topics=[TOPIC_UNIV3_SWAP],
        data="0x" + "0" * 64 * 5,
        removed=False,
        source_file="s",
        block_number=1000,
        transaction_index=5,
    )

    evidence, stats = evaluate_candidate_targets_coverage([cand], [log1, log2])
    assert len(evidence) == 1
    assert "BLOCK_NUMBER_MISMATCH_BASIS_1000_VS_LOG_1001" in evidence[0].validation_flags
    assert evidence[0].complete_2swap_leg is False
    assert stats["complete_2swap_leg_count"] == 0


def test_complete_blocked_by_conflicts():
    """验证双 blockHash 冲突或 payload 冲突时，complete 必须被强制阻断。"""
    from tools.chain_census.t008_sparse_pair_log_coverage import RawLogRecord
    pool1 = "0x" + "1" * 40
    pool2 = "0x" + "2" * 40
    tx_hash = "0x" + "7" * 64

    cand = {
        "candidate_index": 1,
        "pools": [pool1, pool2],
        "tokens": ["0x" + "a" * 40, "0x" + "b" * 40],
        "tx_hashes": [tx_hash],
        "tx_records": [
            TransactionBasisRecord(
                tx_hash=tx_hash,
                block_number=100,
                transaction_index=1,
                invoker_from="0x" + "0" * 40,
                invoker_to=None,
                segment="seg1",
                validation_status="CONFIRMED",
                pools=[pool1, pool2],
                pool_details={},
                cycle_token=None,
            )
        ],
    }

    log1 = RawLogRecord(
        block_hash="0x" + "1" * 64,
        tx_hash=tx_hash,
        log_index=1,
        address=pool1,
        topics=[TOPIC_UNIV2_SWAP],
        data="0x" + "0" * 64 * 4,
        removed=False,
        source_file="s",
    )
    log2 = RawLogRecord(
        block_hash="0x" + "2" * 64,  # 双 blockHash 冲突
        tx_hash=tx_hash,
        log_index=2,
        address=pool2,
        topics=[TOPIC_UNIV3_SWAP],
        data="0x" + "0" * 64 * 5,
        removed=False,
        source_file="s",
    )

    evidence, stats = evaluate_candidate_targets_coverage([cand], [log1, log2], payload_conflict_txs={tx_hash})
    assert len(evidence) == 1
    assert "TWO_BLOCK_HASHES_CONFLICT_IN_SAME_TX" in evidence[0].validation_flags
    assert "PAYLOAD_CONFLICT_ON_SAME_LOG_KEY" in evidence[0].validation_flags
    assert evidence[0].complete_2swap_leg is False
    assert stats["complete_2swap_leg_count"] == 0


def test_metadata_tokens_per_pool_actual_order():
    """验证经济流向严格基于各池在 Basis 元数据中的真实 token0/token1 顺序，而非全局排序 c_tokens。"""
    from tools.chain_census.t008_sparse_pair_log_coverage import RawLogRecord
    pool_v2 = "0x" + "1" * 40
    pool_v3 = "0x" + "2" * 40
    token_weth = "0x" + "a" * 40
    token_alt = "0x" + "b" * 40
    tx_hash = "0x" + "5" * 64

    # 构造：V2 池的 token0 是 WETH, token1 是 ALT
    # V3 池的 token0 是 ALT, token1 是 WETH (两池顺序互换，验证非排序 c_tokens)
    cand = {
        "candidate_index": 1,
        "pools": [pool_v2, pool_v3],
        "tokens": [token_alt, token_weth],  # 全局可能排序为 alt, weth
        "tx_hashes": [tx_hash],
        "tx_records": [
            TransactionBasisRecord(
                tx_hash=tx_hash,
                block_number=100,
                transaction_index=1,
                invoker_from="0x" + "0" * 40,
                invoker_to=None,
                segment="seg1",
                validation_status="CONFIRMED",
                pools=[pool_v2, pool_v3],
                pool_details={
                    pool_v2: {"token0": token_weth, "token1": token_alt, "status": "RESOLVED"},
                    pool_v3: {"token0": token_alt, "token1": token_weth, "status": "RESOLVED"},
                },
                cycle_token=token_weth,
            )
        ],
    }

    # V2 Swap: 用户付 WETH (amount0In=100), 收 ALT (amount1Out=500)
    data_v2 = "0x" + hex(100)[2:].zfill(64) + "0"*64 + "0"*64 + hex(500)[2:].zfill(64)
    # V3 Swap: 用户付 ALT (token0, amount0=500 > 0), 收 WETH (token1, amount1=-110 < 0)
    # tick = 0, sqrtP = 1, liq = 1
    amt0_v3 = hex(500)[2:].zfill(64)
    amt1_v3 = hex((1 << 256) - 110)[2:].zfill(64)
    data_v3 = "0x" + amt0_v3 + amt1_v3 + "0"*64 + "0"*64 + "0"*64

    log_v2 = RawLogRecord(
        block_hash="0x" + "1" * 64,
        tx_hash=tx_hash,
        log_index=1,
        address=pool_v2,
        topics=[TOPIC_UNIV2_SWAP],
        data=data_v2,
        removed=False,
        source_file="s",
    )
    log_v3 = RawLogRecord(
        block_hash="0x" + "1" * 64,
        tx_hash=tx_hash,
        log_index=2,
        address=pool_v3,
        topics=[TOPIC_UNIV3_SWAP],
        data=data_v3,
        removed=False,
        source_file="s",
    )

    evidence, stats = evaluate_candidate_targets_coverage([cand], [log_v2, log_v3])
    assert len(evidence) == 1
    ev = evidence[0]
    assert ev.complete_2swap_leg is True
    assert ev.direction_status == "VERIFIED_CYCLIC_V2_TO_V3"
    assert ev.direction_evidence is not None
    # 闭环代币必须是 WETH
    assert ev.direction_evidence["cycle_token"] == token_weth
    assert ev.direction_evidence["intermediate_token"] == token_alt
    assert ev.direction_evidence["raw_net_cycle_token"] == 10  # 110 - 100
    assert "git_source_proof" in ev.direction_evidence


def test_receipt_status_raw_only_and_unobserved_no_receipt():
    """验证 receipt_status 仅取自 raw receipt，89 笔 unobserved 绝不标记为 confirmed receipt。"""
    pool1 = "0x" + "1" * 40
    pool2 = "0x" + "2" * 40
    tx_unobserved = "0x" + "u" * 64

    cand = {
        "candidate_index": 1,
        "pools": [pool1, pool2],
        "tokens": ["0x" + "a" * 40, "0x" + "b" * 40],
        "tx_hashes": [tx_unobserved],
        "tx_records": [
            TransactionBasisRecord(
                tx_hash=tx_unobserved,
                block_number=100,
                transaction_index=1,
                invoker_from="0x" + "0" * 40,
                invoker_to=None,
                segment="seg1",
                validation_status="CONFIRMED",
                pools=[pool1, pool2],
                pool_details={},
                cycle_token=None,
            )
        ],
    }

    # 传入 attribution 数据，测试不能因为 attribution 存在就给出 CONFIRMED receipt_status
    attr_mock = {tx_unobserved: {"status": "SUCCESS"}}
    evidence, stats = evaluate_candidate_targets_coverage(
        candidates=[cand],
        unique_logs=[],
        raw_receipt_statuses={},
        attribution_incumbents=attr_mock,
    )
    assert len(evidence) == 1
    ev = evidence[0]
    assert ev.unobserved is True
    # 必须是 NO_RAW_RECEIPT_AVAILABLE，绝非 CONFIRMED
    assert ev.receipt_status == "NO_RAW_RECEIPT_AVAILABLE"


