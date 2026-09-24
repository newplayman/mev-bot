#!/usr/bin/env python3
"""
Unit tests for BSC Event Topics Unified Table (tools/bsc_event_topics.py).
Zero-network test suite asserting exact match with census_incumbents.py,
discriminating between UniswapV3 and PancakeV3 Swap topics, and validating
all log parsers.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.census_incumbents import (
    TOPIC_V2_SWAP as CENSUS_V2_SWAP,
    TOPIC_V3_SWAP as CENSUS_V3_SWAP,
    TOPIC_V4_SWAP as CENSUS_V4_SWAP,
    TOPIC_VENUS_LIQUIDATE as CENSUS_VENUS_LIQUIDATE,
)
from tools.bsc_event_topics import (
    compute_keccak_topic,
    get_event_topic,
    parse_event_log,
    parse_v2_swap_log,
    parse_v2_sync_log,
    parse_uniswap_v3_swap_log,
    parse_pancake_v3_swap_log,
    parse_v4_swap_log,
    parse_infinity_cl_swap_log,
    parse_venus_liquidate_log,
    EVENT_TABLE,
    EVENT_BY_NAME,
    EVENT_BY_TOPIC,
)


class TestBscEventTopics(unittest.TestCase):
    def test_byte_for_byte_equality_with_census_incumbents(self):
        """Asserts that dynamically computed topics match census_incumbents byte-for-byte."""
        self.assertEqual(get_event_topic("PancakeV2_Swap"), CENSUS_V2_SWAP)
        self.assertEqual(get_event_topic("UniswapV3_Swap"), CENSUS_V3_SWAP)
        self.assertEqual(get_event_topic("PancakeV4_Swap"), CENSUS_V4_SWAP)
        self.assertEqual(get_event_topic("Venus_LiquidateBorrow"), CENSUS_VENUS_LIQUIDATE)

    def test_uniswap_v3_and_pancake_v3_topics_differ(self):
        """PancakeSwap V3 has 2 additional protocolFee parameters; topic0 MUST differ."""
        univ3_topic = get_event_topic("UniswapV3_Swap")
        pancake_v3_topic = get_event_topic("PancakeV3_Swap")
        self.assertNotEqual(univ3_topic, pancake_v3_topic)

        # Expected canonical keccak values
        expected_univ3 = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
        expected_pancake_v3 = "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83"
        self.assertEqual(univ3_topic.lower(), expected_univ3.lower())
        self.assertEqual(pancake_v3_topic.lower(), expected_pancake_v3.lower())

    def test_parse_v2_sync_log(self):
        """Tests parsing of V2 Sync event with reserve0 and reserve1."""
        sync_topic = get_event_topic("PancakeV2_Sync")
        expected_sync_topic = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"
        self.assertEqual(sync_topic.lower(), expected_sync_topic.lower())

        # Construct synthetic fixture: reserve0 = 1000 * 1e18, reserve1 = 600000 * 1e18
        r0 = 1000 * 10**18
        r1 = 600000 * 10**18
        data_hex = f"{r0:064x}{r1:064x}"

        log = {
            "synthetic_test_fixture": True,
            "address": "0x1234567890123456789012345678901234567890",
            "topics": [sync_topic],
            "data": "0x" + data_hex,
            "blockNumber": "0x100",
            "transactionHash": "0xaaaa",
            "logIndex": "0x2",
            "transactionIndex": "0x1",
            "removed": False,
        }

        parsed = parse_event_log(log)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["event_name"], "PancakeV2_Sync")
        self.assertEqual(parsed["reserve0"], r0)
        self.assertEqual(parsed["reserve1"], r1)
        self.assertEqual(parsed["pool"], "0x1234567890123456789012345678901234567890")

    def test_parse_uniswap_v3_and_pancake_v3_logs(self):
        """Tests parsing of both Uniswap V3 and PancakeSwap V3 Swap logs."""
        # 1. Uniswap V3
        u3_topic = get_event_topic("UniswapV3_Swap")
        sender = "0x0000000000000000000000001111111111111111111111111111111111111111"
        recipient = "0x0000000000000000000000002222222222222222222222222222222222222222"
        # amount0 = -100, amount1 = 200, sqrtPriceX96 = 2**96, liquidity = 5000, tick = -10
        amt0 = (-100) & ((1 << 256) - 1)
        amt1 = 200
        sqrt_p = 1 << 96
        liq = 5000
        tick = (-10) & ((1 << 256) - 1)
        data_u3 = f"{amt0:064x}{amt1:064x}{sqrt_p:064x}{liq:064x}{tick:064x}"

        log_u3 = {
            "synthetic_test_fixture": True,
            "address": "0xpool_u3",
            "topics": [u3_topic, sender, recipient],
            "data": "0x" + data_u3,
            "blockNumber": 500,
            "transactionHash": "0xtx_u3",
            "logIndex": 1,
        }
        p_u3 = parse_event_log(log_u3)
        self.assertIsNotNone(p_u3)
        self.assertEqual(p_u3["event_name"], "UniswapV3_Swap")
        self.assertEqual(p_u3["amount0"], -100)
        self.assertEqual(p_u3["amount1"], 200)
        self.assertEqual(p_u3["sqrtPriceX96"], sqrt_p)
        self.assertEqual(p_u3["liquidity"], 5000)
        self.assertEqual(p_u3["tick"], -10)
        self.assertEqual(p_u3["sender"], "0x1111111111111111111111111111111111111111")
        self.assertEqual(p_u3["recipient"], "0x2222222222222222222222222222222222222222")

        # 2. PancakeSwap V3 (includes fee0 and fee1)
        p3_topic = get_event_topic("PancakeV3_Swap")
        fee0 = 12
        fee1 = 34
        data_p3 = data_u3 + f"{fee0:064x}{fee1:064x}"
        log_p3 = {
            "synthetic_test_fixture": True,
            "address": "0xpool_p3",
            "topics": [p3_topic, sender, recipient],
            "data": "0x" + data_p3,
            "blockNumber": 501,
            "transactionHash": "0xtx_p3",
            "logIndex": 2,
        }
        p_p3 = parse_event_log(log_p3)
        self.assertIsNotNone(p_p3)
        self.assertEqual(p_p3["event_name"], "PancakeV3_Swap")
        self.assertEqual(p_p3["amount0"], -100)
        self.assertEqual(p_p3["amount1"], 200)
        self.assertEqual(p_p3["sqrtPriceX96"], sqrt_p)
        self.assertEqual(p_p3["protocol_fees_token0"], 12)
        self.assertEqual(p_p3["protocol_fees_token1"], 34)

    def test_signature_sources_documented(self):
        """Every entry in EVENT_TABLE must have signature_source pointing to code, live_probe, or marked UNVERIFIED."""
        for entry in EVENT_TABLE:
            self.assertTrue(
                entry.signature_source.startswith("tools/")
                or entry.signature_source == "UNVERIFIED_NEEDS_LIVE_PROBE"
                or entry.signature_source.startswith("live_probe_"),
                f"Invalid source '{entry.signature_source}' for {entry.name}",
            )

        by_name = {e.name: e for e in EVENT_TABLE}
        self.assertEqual(
            by_name["PancakeInfinity_CL_Swap"].signature_source,
            "live_probe_2026-09-24: http getLogs block 0x75fdcaf, 4 logs",
        )
        self.assertTrue(
            by_name["PancakeV3_Swap"].signature_source.startswith("live_probe_2026-09-24: ws/http counts")
        )
        self.assertTrue(
            by_name["PancakeV2_Sync"].signature_source.startswith("live_probe_2026-09-24: ws/http counts")
        )


if __name__ == "__main__":
    unittest.main()
