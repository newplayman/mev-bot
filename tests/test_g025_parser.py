"""
Test suite for G025 Production Parser & Accounting Engine
Tests the actual production parser in tools/onchain_research/gen_g025_parser.py
"""

import unittest
import sys
import os
import json

# Ensure tools/onchain_research and gittools/onchain_research are on path
REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
TOOLS_PATH = os.path.join(REPO_ROOT, "tools", "onchain_research")
if TOOLS_PATH not in sys.path:
    sys.path.insert(0, TOOLS_PATH)

from gen_g025_parser import (
    parse_liquity_redemption_log,
    calculate_liquity_redemption_economics,
    calculate_tx_receipt_gas,
    validate_rpc_response,
    deduplicate_logs,
    extract_signers_stats,
    WETH_TROVE_MANAGER,
    WSTETH_TROVE_MANAGER,
    LIQUITY_REDEMPTION_TOPIC
)


class TestG025ProductionParser(unittest.TestCase):
    def setUp(self):
        self.parent_raw = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g025/raw"
        self.repair_raw = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g025/repair-high-result/raw"

    def test_production_parse_redemption_log_weth(self):
        """测试生产 parser 正确解析 WETH TroveManager 的 Redemption 事件"""
        # Tx1 LogIndex 1097 hex data
        sample_data = (
            "0x00000000000000000000000000000000000000000000001cc76f28e6adb00c3f"
            "00000000000000000000000000000000000000000000001cc76f28e6adb00c3f"
            "00000000000000000000000000000000000000000000000002f06355c37e401c"
            "000000000000000000000000000000000000000000000000000440afab59789c"
            "00000000000000000000000000000000000000000000008720e2553720b40000"
            "00000000000000000000000000000000000000000000008720e2553720b40000"
        )
        parsed = parse_liquity_redemption_log(sample_data)
        bold_amount = parsed["actualBoldAmount"] / 1e18
        price = parsed["price"] / 1e18
        coll_sent = parsed["collSent"] / 1e18
        coll_fee = parsed["collFee"] / 1e18

        self.assertAlmostEqual(bold_amount, 530.87958, places=4)
        self.assertAlmostEqual(price, 2492.68, places=2)
        self.assertAlmostEqual(coll_sent, 0.211778, places=5)
        self.assertAlmostEqual(coll_fee, 0.001197, places=5)

        # 验证抵押品发还与费用的守恒关系：collSent + collFee == total drawn
        total_drawn = (parsed["collSent"] + parsed["collFee"]) / 1e18
        expected_drawn = bold_amount / price
        self.assertAlmostEqual(total_drawn, expected_drawn, places=4)

    def test_production_recalculate_two_receipts_exact_gas_units(self):
        """测试生产 parser 针对真实 tx1 和 tx2 receipt 的精确费用与区块核算"""
        # Tx1
        with open(os.path.join(self.parent_raw, "tx1_receipt.json")) as f:
            tx1_rcpt = json.load(f)["result"]
        res1 = calculate_tx_receipt_gas(tx1_rcpt)
        self.assertEqual(res1["block_number"], 26161792)
        self.assertEqual(res1["gas_used"], 1804274)
        self.assertEqual(res1["effective_gas_price_wei"], 64058183)
        self.assertAlmostEqual(res1["effective_gas_price_gwei"], 0.064058183, places=9)
        self.assertEqual(res1["fee_wei"], 115578514074142)
        self.assertAlmostEqual(res1["fee_eth"], 0.000115578514074142, places=18)
        self.assertEqual(res1["from"], "0xa07c794f0e3bae0c423a0a270ed496217deaab9e")

        # Tx2
        with open(os.path.join(self.parent_raw, "tx2_receipt.json")) as f:
            tx2_rcpt = json.load(f)["result"]
        res2 = calculate_tx_receipt_gas(tx2_rcpt)
        self.assertEqual(res2["block_number"], 26162638) # 精确验证非 26161821
        self.assertEqual(res2["gas_used"], 1026114)
        self.assertEqual(res2["effective_gas_price_wei"], 73863624)
        self.assertAlmostEqual(res2["effective_gas_price_gwei"], 0.073863624, places=9)
        self.assertEqual(res2["fee_wei"], 75792498677136)
        self.assertAlmostEqual(res2["fee_eth"], 0.000075792498677136, places=18)
        self.assertEqual(res2["from"], "0xa12ffba99c50b3dff6d096852950d6c23f09e437")

    def test_production_wsteth_non_native_gas_handling(self):
        """测试 wstETH price 不得直接乘 native ETH gas，返回 UNKNOWN"""
        econ = calculate_liquity_redemption_economics(
            actual_bold=2372448531355340885271,
            coll_sent=757050566720812289,
            coll_fee=5723312489182143,
            price=3110290737554474051911, # wstETH price: $3110.29
            gas_used=1026114,
            effective_gas_price=73863624,
            is_native_eth=False # wstETH
        )
        self.assertEqual(econ["gas_cost_usd"], "UNKNOWN")
        self.assertEqual(econ["net_profit_status"], "UNKNOWN")
        self.assertAlmostEqual(econ["bold_burned"], 2372.4485, places=3)
        self.assertAlmostEqual(econ["gas_cost_eth"], 0.000075792, places=8)

    def test_production_bad_response_handling(self):
        """测试生产 validate_rpc_response：遇到 error 或缺少 result 不得当 0 或空列表"""
        # 1. 响应包含 error
        bad_resp_error = {"jsonrpc": "2.0", "id": 1, "error": {"code": -32000, "message": "rate limit exceeded"}}
        with self.assertRaises(ValueError) as ctx:
            validate_rpc_response(bad_resp_error)
        self.assertIn("RPC returned error", str(ctx.exception))

        # 2. 响应缺失 result
        bad_resp_no_result = {"jsonrpc": "2.0", "id": 1}
        with self.assertRaises(ValueError) as ctx:
            validate_rpc_response(bad_resp_no_result)
        self.assertIn("missing 'result'", str(ctx.exception))

        # 3. 正常空列表响应合法返回 []，不报错
        ok_empty = {"jsonrpc": "2.0", "id": 1, "result": []}
        self.assertEqual(validate_rpc_response(ok_empty), [])

    def test_production_parser_error_handling(self):
        """测试生产 parser 对非法长度数据抛出 ValueError"""
        with self.assertRaises(ValueError):
            parse_liquity_redemption_log("0x1234")
        with self.assertRaises(ValueError):
            parse_liquity_redemption_log("0x" + "00" * 30)

    def test_production_deduplication_and_signer_stats(self):
        """测试生产去重逻辑与 19 笔 tx 的真实签名者统计"""
        # 读取真实的 41 条 logs
        with open(os.path.join(self.parent_raw, "liquity_v2_weth_redemptions_sample.json")) as f:
            logs = json.load(f)["result"]
        dedup = deduplicate_logs(logs)
        self.assertEqual(dedup["log_count"], 41)
        self.assertEqual(dedup["unique_tx_count"], 19)
        self.assertEqual(dedup["unique_block_count"], 13)

        # 组装 19 笔真实 tx
        import glob
        all_txs = []
        with open(os.path.join(self.parent_raw, "tx1_data.json")) as f:
            all_txs.append(json.load(f)["result"])
        with open(os.path.join(self.parent_raw, "tx2_data.json")) as f:
            all_txs.append(json.load(f)["result"])
        for p in glob.glob(os.path.join(self.repair_raw, "tx_extra_*.json")):
            with open(p) as f:
                all_txs.append(json.load(f)["result"])

        self.assertEqual(len(all_txs), 19)
        stats = extract_signers_stats(all_txs, total_expected_txs=19)
        self.assertEqual(stats["unique_signer_count"], 7) # 确切 7 个签名者，非虚构 14
        self.assertEqual(stats["top1_signer"], "0xa07c794f0e3bae0c423a0a270ed496217deaab9e")
        self.assertEqual(stats["top1_tx_count"], 11)
        self.assertEqual(stats["denominator"], 19)
        self.assertAlmostEqual(stats["top1_share_pct"], 57.89, places=2)

    def test_production_negative_and_zero_denominator_handling(self):
        """测试生产 parser 对负数及零分母异常情况的健壮性"""
        # 测试空列表与零分母
        stats_empty = extract_signers_stats([], total_expected_txs=0)
        self.assertEqual(stats_empty["top1_signer"], "UNKNOWN")
        self.assertEqual(stats_empty["top1_share"], "UNKNOWN")

        # 测试正常非零分母
        stats_normal = extract_signers_stats([{"from": "0xabc"}], total_expected_txs=1)
        self.assertEqual(stats_normal["top1_share_pct"], 100.0)

    def test_production_address_and_topic_verification(self):
        """测试合约地址与 topic 常量一致性"""
        self.assertEqual(WETH_TROVE_MANAGER, "0x7bcb64b2c9206a5b699ed43363f6f98d4776cf5a")
        self.assertEqual(WSTETH_TROVE_MANAGER, "0xa2895d6a3bf110561dfe4b71ca539d84e1928b22")
        self.assertEqual(LIQUITY_REDEMPTION_TOPIC, "0x84ec8e1674d62e3a8ff294b1a7f53527d2d10291765fadf94e0ce431b2334334")


if __name__ == "__main__":
    unittest.main()
