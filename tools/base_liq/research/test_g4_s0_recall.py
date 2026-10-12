#!/usr/bin/env python3
"""Tests for G4 S0 recall verification tool (g4_s0_recall.py)."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from tools.base_liq.research import g4_s0_recall as gr


class G4S0RecallTests(unittest.TestCase):
    def test_parse_words_and_decode_liquidate_log(self):
        # 5 words: repaid_assets=1000000, repaid_shares=2000000, seized_assets=500000000, bad_debt_assets=0, bad_debt_shares=0
        word0 = (1000000).to_bytes(32, "big").hex()
        word1 = (2000000).to_bytes(32, "big").hex()
        word2 = (500000000).to_bytes(32, "big").hex()
        word3 = (0).to_bytes(32, "big").hex()
        word4 = (0).to_bytes(32, "big").hex()
        data = "0x" + word0 + word1 + word2 + word3 + word4

        market_id = "0x" + "aa" * 32
        caller = "0x" + "00" * 12 + "11" * 20
        borrower = "0x" + "00" * 12 + "22" * 20

        raw_log = {
            "address": gr.MORPHO_BLUE,
            "topics": [gr.LIQUIDATE_TOPIC, market_id, caller, borrower],
            "data": data,
            "transactionHash": "0xdeadbeef",
            "blockNumber": "0x3215ed3",
            "logIndex": "0x2",
        }

        decoded = gr.decode_liquidate_log(raw_log)
        self.assertEqual(decoded["market_id"], market_id.lower())
        self.assertEqual(decoded["caller"], "0x" + "11" * 20)
        self.assertEqual(decoded["borrower"], "0x" + "22" * 20)
        self.assertEqual(decoded["repaid_assets"], 1000000)
        self.assertEqual(decoded["repaid_shares"], 2000000)
        self.assertEqual(decoded["seized_assets"], 500000000)
        self.assertEqual(decoded["block_number"], int("0x3215ed3", 16))
        self.assertEqual(decoded["log_index"], 2)

    def test_market_registry_and_pricing(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            reg_path = Path(tmpdir) / "registry.json"
            dummy_reg = {
                "markets": [
                    {
                        "market_id": "0x1111111111111111111111111111111111111111111111111111111111111111",
                        "review_status": "approved",
                        "market_params": {
                            "loan_token": "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913",
                            "loan_token_symbol": "USDC",
                            "loan_token_decimals": 6,
                        },
                    },
                    {
                        "market_id": "0x2222222222222222222222222222222222222222222222222222222222222222",
                        "review_status": "excluded_phase1",
                        "market_params": {
                            "loan_token": "0x4200000000000000000000000000000000000006",
                            "loan_token_symbol": "WETH",
                            "loan_token_decimals": 18,
                        },
                    },
                ]
            }
            reg_path.write_text(json.dumps(dummy_reg), encoding="utf-8")

            reg = gr.MarketRegistry(reg_path)
            self.assertTrue(reg.is_approved("0x1111111111111111111111111111111111111111111111111111111111111111"))
            self.assertFalse(reg.is_approved("0x2222222222222222222222222222222222222222222222222222222222222222"))

            # USDC 10 * 10^6 = $10.0
            usd, src = reg.estimate_repay_usd("0x1111111111111111111111111111111111111111111111111111111111111111", 10_000_000)
            self.assertAlmostEqual(usd, 10.0)

            # WETH 0.01 * 10^18 @ $2500 = $25.0
            usd_weth, _ = reg.estimate_repay_usd("0x2222222222222222222222222222222222222222222222222222222222222222", 10**16)
            self.assertAlmostEqual(usd_weth, 25.0)

    def test_verify_scan_ranges_continuous(self):
        ranges = [
            {"from_block": 100, "to_block": 199},
            {"from_block": 200, "to_block": 299},
            {"from_block": 300, "to_block": 400},
        ]
        self.assertTrue(gr.verify_scan_ranges_continuous(ranges, 100, 400))
        # With gap
        broken = [
            {"from_block": 100, "to_block": 199},
            {"from_block": 201, "to_block": 299},
        ]
        self.assertFalse(gr.verify_scan_ranges_continuous(broken, 100, 299))

    def test_report_line_count_within_40_lines(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            rpt_path = Path(tmpdir) / "REPORT-G4-S0-RECALL.md"
            ranges = [{"from_block": 52510986, "to_block": 52518611}]
            events = [
                {"classification": "E1", "classification_reasons": ["non_approved_market"]},
                {"classification": "E1", "classification_reasons": ["dust_position"]},
            ]
            e1_counts = {"non_approved_market": 1, "dust_position": 1}
            e2_counts = {}

            gr.write_report_md(
                report_path=rpt_path,
                from_block=52510986,
                to_block=52518611,
                scan_ranges=ranges,
                events=events,
                e1_counts=e1_counts,
                e2_counts=e2_counts,
                requests_sent=15,
                cooldown_429=False,
            )

            lines = rpt_path.read_text(encoding="utf-8").splitlines()
            self.assertLessEqual(len(lines), 40)
            self.assertGreater(len(lines), 15)


if __name__ == "__main__":
    unittest.main()
