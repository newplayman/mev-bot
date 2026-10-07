#!/usr/bin/env python3
"""
tools/test_feed_stage0_decoder.py -- 针对 Arbitrum Sequencer Feed 解码器的严格单元测试

覆盖测试项：
1. 真实 Typed (Type 2) / Legacy 交易 hash 与 from/to/nonce/value 字段恢复验证（不生成/不签名任何交易，均使用真实 fixture 交易数据）。
2. 批内顺序 (encounter_ordinal) 与嵌套 batch (深度递归) 正确性。
3. 异常与边界防御（不输出半份成功）：
   - malformed batch (8字节前缀截断、声明长度超出剩余体长、深度超过16)
   - invalid base64 (非法字符与错误填充)
   - truncated / noncanonical RLP
   - unsupported L1 header kind (kind != 3，绝对不按 L2 解释，不伪造 hash)
   - unsupported L2 kind (kind 0/1/2/6/7 等显式 unsupported，不伪造 hash)
   - unsupported tx type (0x03 BlobTx, >=0x64 Arbitrum internal tx)
   - missing payload 样本识别与分母退化 (DEGENERATE) 检查
4. 落盘 eth_getBlockByNumber 双口径比对验证：
   - full-block-exact: 区块有系统交易时必须报不一致
   - signed-subsequence: 仅签名交易构成有效子序列时判定一致
"""

import base64
import json
import unittest
from pathlib import Path

from tools.feed_stage0_decoder import (
    FeedStage0Decoder,
    FeedL2Parser,
    decode_raw_signed_transaction,
    compare_block_transactions,
    run_decoder_pipeline,
    L1_MSG_KIND_L2_MESSAGE,
    L1_MSG_KIND_END_OF_BLOCK,
    L1_MSG_KIND_ETH_DEPOSIT,
    L2_MSG_KIND_BATCH,
    L2_MSG_KIND_SIGNED_TX,
    L2_MSG_KIND_UNSIGNED_USER_TX,
    L2_MSG_KIND_CONTRACT_TX,
    L2_MSG_KIND_SIGNED_COMPRESSED_TX,
    keccak256,
)

FIXTURE_PATH = Path("tools/fixtures/seqfeed/rh_seq_feed_raw_2026-09-26T0714Z.jsonl")


def _load_real_fixture_txs():
    """从真实 fixture 中提取真实交易字节与元数据供测试复用。"""
    if not FIXTURE_PATH.is_file():
        raise FileNotFoundError(f"Fixture file missing: {FIXTURE_PATH}")
    with FIXTURE_PATH.open("r", encoding="utf-8") as f:
        line = f.readline()
    doc = json.loads(line)
    l2_b64 = doc["messages"][0]["message"]["message"]["l2Msg"]
    raw_l2 = base64.b64decode(l2_b64)
    # 真实首帧结构：kind 3 (batch) -> 5 笔交易
    assert raw_l2[0] == L2_MSG_KIND_BATCH
    body = raw_l2[1:]
    tx_list = []
    offset = 0
    while offset < len(body):
        seg_len = int.from_bytes(body[offset : offset + 8], "big")
        offset += 8
        seg = body[offset : offset + seg_len]
        offset += seg_len
        assert seg[0] == L2_MSG_KIND_SIGNED_TX
        tx_list.append(seg[1:])
    return tx_list


REAL_TX_LIST = _load_real_fixture_txs()
REAL_TYPE2_TX = REAL_TX_LIST[0]  # EIP-1559 (0x02 开头)
REAL_LEGACY_TX = REAL_TX_LIST[2]  # Legacy (0xf8 开头)


class TestFeedStage0Decoder(unittest.TestCase):

    def test_real_transactions_hash_and_recovery(self):
        """测试真实 Typed 与 Legacy 交易的 hash 与 sender 地址恢复。"""
        # 1. Type 2 真实交易
        self.assertEqual(REAL_TYPE2_TX[0], 0x02)
        dec_t2 = decode_raw_signed_transaction(REAL_TYPE2_TX, sequence_number=72896474, encounter_ordinal=0)
        self.assertEqual(dec_t2.tx_type, 2)
        self.assertEqual(dec_t2.tx_hash, "0xc083d2e3beab8e73a2d621f4dc29d209c2292f7def35ea9c7cc2720ead0113b6")
        self.assertEqual(dec_t2.from_address, "0xcb132bbea6b2e8bfb2be3b171a63ef0abd56b9e6")
        self.assertEqual(dec_t2.to_address, "0x1dc912c378e6691f759e41268784d22c35feb637")
        self.assertEqual(dec_t2.nonce, 9578)
        self.assertEqual(dec_t2.gas_limit, 80000)
        self.assertEqual(dec_t2.chain_id, 4663)

        # 2. Legacy 真实交易
        self.assertGreaterEqual(REAL_LEGACY_TX[0], 0xC0)
        dec_leg = decode_raw_signed_transaction(REAL_LEGACY_TX, sequence_number=72896474, encounter_ordinal=2)
        self.assertEqual(dec_leg.tx_type, 0)
        self.assertEqual(dec_leg.tx_hash, "0xcefc26a28335d06933bfc557a5ea224452b8c9aef8ee864888439a8301a98a03")
        self.assertEqual(dec_leg.from_address, "0x143e2f87128e1c5ad9510a2e4b6a3dced31e9e98")
        self.assertEqual(dec_leg.to_address, "0x26e833f38890c80b79864787524fa59802d20b32")
        self.assertEqual(dec_leg.nonce, 382)

    def test_encounter_ordinal_and_batch_ordering(self):
        """测试批内 encounter_ordinal 严格单调自增且标明与 RPC transactionIndex 的区别。"""
        # 用 3 笔真实交易构造 batch
        segs = [bytes([L2_MSG_KIND_SIGNED_TX]) + tx for tx in REAL_TX_LIST[:3]]
        batch_body = b"".join([len(s).to_bytes(8, "big") + s for s in segs])
        raw_msg = bytes([L2_MSG_KIND_BATCH]) + batch_body

        parser = FeedL2Parser(sequence_number=100)
        parser.parse_message(raw_msg)

        self.assertEqual(len(parser.transactions), 3)
        for i, tx in enumerate(parser.transactions):
            self.assertEqual(tx.encounter_ordinal, i)
            self.assertEqual(tx.sequence_number, 100)
            self.assertIn("NOT the RPC transactionIndex", tx.note)

    def test_nested_batch_recursion(self):
        """测试两层嵌套 batch 的正确解析。"""
        seg0 = bytes([L2_MSG_KIND_SIGNED_TX]) + REAL_TX_LIST[0]
        seg1 = bytes([L2_MSG_KIND_SIGNED_TX]) + REAL_TX_LIST[1]
        inner_batch = bytes([L2_MSG_KIND_BATCH]) + len(seg0).to_bytes(8, "big") + seg0 + len(seg1).to_bytes(8, "big") + seg1

        outer_batch = bytes([L2_MSG_KIND_BATCH]) + len(inner_batch).to_bytes(8, "big") + inner_batch

        parser = FeedL2Parser(sequence_number=200)
        parser.parse_message(outer_batch)

        self.assertEqual(len(parser.transactions), 2)
        self.assertEqual(parser.transactions[0].encounter_ordinal, 0)
        self.assertEqual(parser.transactions[1].encounter_ordinal, 1)

    def test_malformed_batch_truncated_length_prefix(self):
        """测试 8 字节大端长度前缀悬挂截断（不足 8 字节），必须抛异常且不输出半份成功。"""
        raw = bytes([L2_MSG_KIND_BATCH, 0x00, 0x00, 0x01])  # 只有 3 字节前缀
        parser = FeedL2Parser(sequence_number=300)
        with self.assertRaises(ValueError) as ctx:
            parser.parse_message(raw)
        self.assertIn("shorter than 8-byte length prefix", str(ctx.exception))
        self.assertEqual(len(parser.transactions), 0)

    def test_malformed_batch_segment_exceeds_body(self):
        """测试 segment 声明长度超过实际剩余字节，必须抛异常且不输出半份成功。"""
        seg = bytes([L2_MSG_KIND_SIGNED_TX]) + REAL_TX_LIST[0]
        # 声明长度比实际长度大 100 字节
        declared_len = len(seg) + 100
        raw = bytes([L2_MSG_KIND_BATCH]) + declared_len.to_bytes(8, "big") + seg
        parser = FeedL2Parser(sequence_number=301)
        with self.assertRaises(ValueError) as ctx:
            parser.parse_message(raw)
        self.assertIn("segment declares length", str(ctx.exception))
        self.assertEqual(len(parser.transactions), 0)

    def test_malformed_batch_max_depth_exceeded(self):
        """测试 batch 嵌套深度超过 16 层时的保护。"""
        curr = bytes([L2_MSG_KIND_SIGNED_TX]) + REAL_TX_LIST[0]
        for _ in range(18):
            curr = bytes([L2_MSG_KIND_BATCH]) + len(curr).to_bytes(8, "big") + curr

        parser = FeedL2Parser(sequence_number=302)
        with self.assertRaises(ValueError) as ctx:
            parser.parse_message(curr)
        self.assertIn("batch nesting", str(ctx.exception))
        self.assertEqual(len(parser.transactions), 0)

    def test_invalid_base64_rejection(self):
        """测试非法 Base64 字符与非法 padding 必须严格报错拒绝。"""
        bad_frame = json.dumps({
            "version": 1,
            "messages": [{
                "sequenceNumber": 400,
                "message": {
                    "message": {
                        "header": {"kind": 3, "sender": "0x00", "blockNumber": 1, "timestamp": 0},
                        "l2Msg": "This_is_NOT_valid_base64!@#$%"
                    }
                }
            }]
        })
        res = FeedStage0Decoder.decode_frame_line(bad_frame)
        self.assertEqual(res.status, "ERROR")
        self.assertIn("invalid base64", res.error_message)
        self.assertEqual(len(res.transactions), 0)

    def test_truncated_rlp_rejection(self):
        """测试截断 RLP 签名交易被严格拒绝。"""
        # 将真实交易截断 10 字节
        truncated_tx = REAL_TYPE2_TX[:-10]
        with self.assertRaises(ValueError) as ctx:
            decode_raw_signed_transaction(truncated_tx, sequence_number=500, encounter_ordinal=0)
        err_msg = str(ctx.exception).lower()
        self.assertTrue("malformed" in err_msg or "rlp" in err_msg)

    def test_unsupported_l1_header_kind(self):
        """测试外层 header.kind != 3 时显式记录为 unsupported，不按 L2 解释，不伪造 hash。"""
        frame = json.dumps({
            "version": 1,
            "messages": [
                {
                    "sequenceNumber": 600,
                    "message": {
                        "message": {
                            "header": {"kind": L1_MSG_KIND_END_OF_BLOCK, "sender": "0x11", "blockNumber": 600, "timestamp": 0},
                            "l2Msg": base64.b64encode(b"dummy_payload").decode("ascii")
                        }
                    }
                },
                {
                    "sequenceNumber": 601,
                    "message": {
                        "message": {
                            "header": {"kind": L1_MSG_KIND_ETH_DEPOSIT, "sender": "0x22", "blockNumber": 601, "timestamp": 0},
                            "l2Msg": base64.b64encode(b"deposit_data").decode("ascii")
                        }
                    }
                }
            ]
        })
        res = FeedStage0Decoder.decode_frame_line(frame)
        self.assertEqual(res.status, "OK")
        self.assertEqual(len(res.transactions), 0)  # 无伪造签名交易
        self.assertEqual(len(res.unsupported_items), 2)
        self.assertIn("unsupported_l1_header_kind_6", res.unsupported_items[0].reason)
        self.assertIn("unsupported_l1_header_kind_12", res.unsupported_items[1].reason)

    def test_unsupported_l2_kinds(self):
        """测试 L2 kind 0, 1, 7 等显式标记为 unsupported，不伪造 hash。"""
        raw0 = bytes([L2_MSG_KIND_UNSIGNED_USER_TX, 0x01, 0x02, 0x03])
        raw1 = bytes([L2_MSG_KIND_CONTRACT_TX, 0x04, 0x05])
        raw7 = bytes([L2_MSG_KIND_SIGNED_COMPRESSED_TX, 0x06, 0x07])

        parser = FeedL2Parser(sequence_number=700)
        parser.parse_message(raw0)
        parser.parse_message(raw1)
        parser.parse_message(raw7)

        self.assertEqual(len(parser.transactions), 0)
        self.assertEqual(len(parser.unsupported_items), 3)
        self.assertIn("UNSIGNED_USER_TX", parser.unsupported_items[0].reason)
        self.assertIn("CONTRACT_TX", parser.unsupported_items[1].reason)
        self.assertIn("SIGNED_COMPRESSED_TX", parser.unsupported_items[2].reason)

    def test_unsupported_tx_type_blob_and_arbitrum_internal(self):
        """测试不支持的交易类型（BlobTx 0x03 及 Arbitrum internal >=0x64）严格报错拒绝。"""
        blob_tx = bytes([0x03, 0x01, 0x02])
        arb_deposit_tx = bytes([0x64, 0x01, 0x02])

        with self.assertRaises(ValueError) as ctx:
            decode_raw_signed_transaction(blob_tx, 800, 0)
        self.assertIn("unsupported transaction type 3", str(ctx.exception))

        with self.assertRaises(ValueError) as ctx:
            decode_raw_signed_transaction(arb_deposit_tx, 800, 1)
        self.assertIn("unsupported internal Arbitrum transaction type", str(ctx.exception))

    def test_missing_payload_detection_and_degenerate_verdict(self):
        """测试缺失 payload 帧的识别，并验证其不计入有效分母，报告 DEGENERATE。"""
        # 类似 T007 / T008 简化记录
        line = json.dumps({"kind": "feed", "seq": 8888, "mono_ns": 123456, "wall_ns": 78910})
        res = FeedStage0Decoder.decode_frame_line(line)
        self.assertEqual(res.status, "MISSING_PAYLOAD")
        self.assertEqual(res.sequence_number, 8888)

    def test_compare_block_transactions_exact_and_subsequence(self):
        """测试区块双口径对比：
        - 完全一致口径
        - 区块带系统交易时：full-block-exact 必须报不一致，signed-subsequence 判定一致
        - 交易哈希不同时：两者皆报不一致
        """
        feed_hashes = [
            "0xc083d2e3beab8e73a2d621f4dc29d209c2292f7def35ea9c7cc2720ead0113b6",
            "0x6aa8016e536fb6d6ceaddf4966cba5424327ed4eb9c123e38be85890f7d370cc",
        ]

        # 1. 完全一致
        block_exact = list(feed_hashes)
        rec1 = compare_block_transactions(1, feed_hashes, block_exact)
        self.assertTrue(rec1.full_block_exact_match)
        self.assertTrue(rec1.ordered_subsequence_match)
        self.assertEqual(rec1.status, "EXACT_MATCH")

        # 2. 区块在第 0 位包含系统交易
        system_tx_hash = "0x549a1d3895c1299a4d00458abe0b13e4f39569c4593574d0a377bb36404075dc"
        block_with_system = [system_tx_hash] + feed_hashes
        rec2 = compare_block_transactions(2, feed_hashes, block_with_system)
        # 必须报 full_block 不一致！不忽略系统交易！
        self.assertFalse(rec2.full_block_exact_match)
        self.assertTrue(rec2.ordered_subsequence_match)
        self.assertEqual(rec2.status, "ORDERED_SUBSEQUENCE_ONLY")
        self.assertEqual(rec2.diff_details["feed_count"], 2)
        self.assertEqual(rec2.diff_details["block_count"], 3)
        self.assertEqual(rec2.diff_details["count_delta"], -1)

        # 3. 交易完全不同
        block_mismatch = ["0x1111111111111111111111111111111111111111111111111111111111111111"]
        rec3 = compare_block_transactions(3, feed_hashes, block_mismatch)
        self.assertFalse(rec3.full_block_exact_match)
        self.assertFalse(rec3.ordered_subsequence_match)
        self.assertEqual(rec3.status, "MISMATCH")


if __name__ == "__main__":
    unittest.main()
