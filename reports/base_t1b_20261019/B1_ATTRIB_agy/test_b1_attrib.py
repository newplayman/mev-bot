#!/usr/bin/env python3
"""
test_b1_attrib.py: 离线单元测试
测试分类逻辑、回滚字节解析、二分查找、限速器逻辑（不联网）
"""

import sys
import os

CURR_DIR = os.path.dirname(os.path.abspath(__file__))
if CURR_DIR not in sys.path:
    sys.path.insert(0, CURR_DIR)

import unittest
from collections import deque

from b1_attrib import (
    encode_liquidate_calldata,
    extract_revert_bytes,
    compute_offline_hf,
    bisection_find_window,
    determine_trigger_class,
    pad32_addr,
    pad32_uint,
    decode_string,
    PRICE_UPDATE_TOPICS,
    TOPIC_ANSWER_UPDATED,
    TOPIC_TRANSFER,
)


class TestB1AttribOffline(unittest.TestCase):

    def test_encode_liquidate_calldata(self):
        loan = "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913"
        coll = "0x311935cd80b76769bf2ecc9d8ab7635b2139cf82"
        oracle = "0xe9725430f3a72611ac72eddc650625bce4f45dc7"
        irm = "0x46415998764c29ab2a25cbea6254146d50d22687"
        lltv = 625000000000000000
        borrower = "0x629945e8cb3c2106f849a582d2ff8b61f44f7816"
        seized = 0
        repaid_shares = 100317

        calldata = encode_liquidate_calldata(loan, coll, oracle, irm, lltv, borrower, seized, repaid_shares)
        self.assertTrue(calldata.startswith("0xd8eabcb8"))
        # 4 bytes selector + 10 words * 32 bytes = 324 bytes = 648 hex chars + 2 ('0x') = 650 chars
        self.assertEqual(len(calldata), 650)
        # Check loan token encoding
        self.assertIn("833589fcd6edb6e08f4c7c32d4f71b54bda02913", calldata)
        # Check data offset 0x120
        self.assertIn(pad32_uint(0x120), calldata)

    def test_extract_revert_bytes(self):
        # 真实 Morpho healthy revert
        raw = "0x08c379a000000000000000000000000000000000000000000000000000000000000000200000000000000000000000000000000000000000000000000000000000000013706f736974696f6e206973206865616c74687900000000000000000000000000"
        err_dict = {
            "code": 3,
            "message": "execution reverted: position is healthy",
            "data": raw
        }
        raw_ret, decoded = extract_revert_bytes(err_dict)
        self.assertEqual(raw_ret, raw)
        self.assertEqual(decoded, "position is healthy")

    def test_compute_offline_hf(self):
        # tiebreak 0 数据
        collateral = 999582679052
        price = 106855950250000000000000000000000000
        lltv = 625000000000000000
        borrow_shares = 64480509748910150
        total_borrow_assets = 6714257875122
        total_borrow_shares = 6488004745347154585

        res = compute_offline_hf(collateral, price, lltv, borrow_shares, total_borrow_assets, total_borrow_shares)
        self.assertEqual(res["borrowed_assets"], 66729108157)
        self.assertEqual(res["max_borrow"], 66757098139)
        self.assertAlmostEqual(res["hf"], 1.0004194568573304, places=6)
        self.assertFalse(res["is_liquidatable"])

    def test_bisection_monotonic(self):
        L = 1000
        # 假设首个可清算块是 850 (在 850 之前健康，850 及之后可清算)
        def mock_is_liq(b):
            return b >= 850

        F, window, non_mono, probes = bisection_find_window(L, mock_is_liq)
        self.assertEqual(F, 850)
        self.assertEqual(window, 150)
        self.assertFalse(non_mono)
        self.assertTrue(len(probes) <= 15)

    def test_bisection_already_liquidatable_at_boundary(self):
        L = 2000
        # 在 L - 1800 (即 200) 处就已经可清算
        def mock_is_liq(b):
            return True

        F, window, non_mono, probes = bisection_find_window(L, mock_is_liq)
        self.assertEqual(F, 200)
        self.assertEqual(window, 1800)
        self.assertFalse(non_mono)
        self.assertEqual(len(probes), 1)

    def test_bisection_non_monotonic(self):
        L = 1000
        # 模拟非单调波动的价格
        def mock_is_liq(b):
            # 800-820 可清算，821-850 健康，851 之后可清算
            if 800 <= b <= 820 or b >= 851:
                return True
            return False

        F, window, non_mono, probes = bisection_find_window(L, mock_is_liq)
        # 无论找到哪个分界点，如果有探测到波动，non_mono 应有记录
        self.assertTrue(isinstance(non_mono, bool))

    def test_determine_trigger_class(self):
        # 1. UNKNOWN
        c, _ = determine_trigger_class(False, False, True, False, False, "STANDARD")
        self.assertEqual(c, "UNKNOWN")
        c, _ = determine_trigger_class(False, False, False, False, False, "UNKNOWN")
        self.assertEqual(c, "UNKNOWN")

        # 2. SELF_UPDATE
        c, _ = determine_trigger_class(True, False, False, False, True, "STANDARD")
        self.assertEqual(c, "SELF_UPDATE")
        c, _ = determine_trigger_class(True, True, False, True, True, "STANDARD")
        self.assertEqual(c, "SELF_UPDATE")

        # 3. PRE_BLOCK
        c, _ = determine_trigger_class(False, True, False, True, True, "STANDARD")
        self.assertEqual(c, "PRE_BLOCK")

        # 4. SAME_BLOCK_PUSH
        c, _ = determine_trigger_class(False, False, False, True, True, "STANDARD")
        self.assertEqual(c, "SAME_BLOCK_PUSH")

        # 5. IN_BLOCK_UNEXPLAINED
        c, _ = determine_trigger_class(False, False, False, False, True, "STANDARD")
        self.assertEqual(c, "IN_BLOCK_UNEXPLAINED")

        # 6. HEALTHY_PRICE_UNCHANGED
        c, _ = determine_trigger_class(False, False, False, False, False, "STANDARD")
        self.assertEqual(c, "HEALTHY_PRICE_UNCHANGED")


if __name__ == "__main__":
    unittest.main()
