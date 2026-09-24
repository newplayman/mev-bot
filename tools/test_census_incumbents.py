#!/usr/bin/env python3
"""
Unit tests for Incumbent Census (tools/census_incumbents.py).
Zero-network test conforming to Audit 12 Section 1.1 and R13-C.
Uses real captured swap logs fixture from BSC mainnet.
"""

import sys
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.census_incumbents import (
    compute_keccak_topic,
    parse_v2_swap_log,
    parse_v3_swap_log,
    TOPIC_V2_SWAP,
    TOPIC_V3_SWAP,
    TOPIC_VENUS_LIQUIDATE,
)


class TestCensusIncumbents(unittest.TestCase):
    def setUp(self):
        self.fixtures_dir = ROOT / "tools" / "fixtures" / "bsc"

    def test_keccak_topic_computation(self):
        # Known standard Uniswap/Pancake V2 Swap signature
        v2_topic = compute_keccak_topic("Swap(address,uint256,uint256,uint256,uint256,address)")
        self.assertEqual(v2_topic.lower(), "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822".lower())

        # V3 topic
        v3_topic = compute_keccak_topic("Swap(address,address,int256,int256,uint160,uint128,int24)")
        self.assertEqual(v3_topic.lower(), "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67".lower())

        # Venus LiquidateBorrow topic
        liq_topic = compute_keccak_topic("LiquidateBorrow(address,address,uint256,address,uint256)")
        self.assertEqual(liq_topic.lower(), "0x298637f684da70674f26509b10f07ec2fbc77a335ab1e7d6215a4b2484d8bb52".lower())

    def test_parse_real_swap_logs(self):
        fixture_file = self.fixtures_dir / "real_swap_logs_slice.json"
        data = json.loads(fixture_file.read_text(encoding="utf-8"))
        self.assertIn("source_raw_sha256", data)
        sample_logs = data["sample_logs"]
        self.assertGreater(len(sample_logs), 0)

        for log in sample_logs:
            topic0 = log["topics"][0].lower()
            if topic0 == TOPIC_V2_SWAP.lower():
                parsed = parse_v2_swap_log(log)
                self.assertEqual(parsed["version"], "V2")
                self.assertTrue(parsed["pair"].startswith("0x"))
                self.assertGreaterEqual(parsed["log_index"], 0)
            elif topic0 == TOPIC_V3_SWAP.lower():
                parsed = parse_v3_swap_log(log)
                self.assertEqual(parsed["version"], "V3")
                self.assertTrue(parsed["pair"].startswith("0x"))


if __name__ == "__main__":
    unittest.main()
