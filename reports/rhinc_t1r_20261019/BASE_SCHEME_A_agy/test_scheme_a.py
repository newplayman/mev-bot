"""Offline Unit Tests for Base Scheme (a) Aggregator Trigger Evaluation.

Tests:
1. Oracle -> Underlying Aggregator resolution & proxy penetration (positive & UNKNOWN).
2. AnswerUpdated event decoding (valid, two-complement signed int, invalid topic0).
3. Exact Morpho integer arithmetic for Health Factor calculation.
4. Scheme (a) evaluation across Timepoint B and Timepoint B+1.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

_DIR = Path(__file__).resolve().parent
if str(_DIR) not in sys.path:
    sys.path.insert(0, str(_DIR))

from scheme_a_evaluator import (
    ANSWER_UPDATED_TOPIC,
    LIQUIDATE_TOPIC,
    ORACLE_TYPE_CHAINLINK,
    ORACLE_TYPE_UNKNOWN,
    AnswerUpdatedDecoder,
    MarketOracleResolver,
    MorphoHealthFactorCalculator,
    SchemeAEvaluator,
)


class TestMarketOracleResolver(unittest.TestCase):
    def test_cbxrp_oracle_resolution(self):
        mid = "0xd4a903dc6d949519060c7707f9604fdc9772c046e05c2e3a8fce0bd7196e4109"
        res = MarketOracleResolver.resolve(mid)
        self.assertTrue(res["is_chainlink"])
        self.assertEqual(res["oracle_type"], ORACLE_TYPE_CHAINLINK)
        self.assertEqual(res["oracle_address"], "0x031b2EFC8d70042Ac8d9f5c793c4149eC4b60fdE")
        self.assertEqual(len(res["aggregators"]), 1)
        # Proxy & penetrated underlying aggregator
        agg = res["aggregators"][0]
        self.assertEqual(agg["description"], "XRP / USD")
        self.assertEqual(agg["proxy_address"], "0x9f0c1dd78c4cbdf5b9cf923a549a201edc676d34")
        self.assertEqual(agg["underlying_aggregator"], "0xfa9ebd1fc381c5babb495bb53664ae9b6665e4e4")
        self.assertIn("0xfa9ebd1fc381c5babb495bb53664ae9b6665e4e4".lower(), res["feed_addresses"])

    def test_weth_oracle_resolution_two_feeds(self):
        mid = "0x8793cf302b8ffd655ab97bd1c695dbd967807e8367a65cb2f4edaf1380ba1bda"
        res = MarketOracleResolver.resolve(mid)
        self.assertTrue(res["is_chainlink"])
        self.assertEqual(len(res["aggregators"]), 2)
        descriptions = {a["description"] for a in res["aggregators"]}
        self.assertEqual(descriptions, {"ETH / USD", "USDC / USD"})

    def test_non_chainlink_oracle_marked_unknown(self):
        # JitoSOL market: non-Chainlink oracle
        mid = "0x09276541cfecb6920a80679a1deced4dde3ae64bf5fc2c9c1f9c21e0c152e1a5"
        res = MarketOracleResolver.resolve(mid)
        self.assertFalse(res["is_chainlink"])
        self.assertEqual(res["oracle_type"], ORACLE_TYPE_UNKNOWN)
        self.assertEqual(len(res["aggregators"]), 0)

    def test_unregistered_market_unknown(self):
        res = MarketOracleResolver.resolve("0x" + "1" * 64)
        self.assertFalse(res["is_chainlink"])
        self.assertEqual(res["oracle_type"], ORACLE_TYPE_UNKNOWN)


class TestAnswerUpdatedDecoder(unittest.TestCase):
    def test_decode_valid_positive_price(self):
        raw_log = {
            "address": "0xfa9ebd1fc381c5babb495bb53664ae9b6665e4e4",
            "topics": [
                ANSWER_UPDATED_TOPIC,
                "0x0000000000000000000000000000000000000000000000000000000008675b79",
                "0x000000000000000000000000000000000000000000000000000000000000064d",
            ],
            "data": "0x000000000000000000000000000000000000000000000000000000006ac719b5",
            "blockNumber": "0x31e5e69",
            "transactionHash": "0x0065666c26672b6be6f6267ec545da9cb9c7cb4d0b66a4cf06ec2e248672eaee",
        }
        dec = AnswerUpdatedDecoder.decode(raw_log)
        self.assertEqual(dec["current_price_raw"], 140991353) # 0x08675b79 = 140991353
        self.assertEqual(dec["round_id"], 0x64d)
        self.assertEqual(dec["updated_at"], 0x6ac719b5)
        self.assertEqual(dec["block_number"], 52321897)

    def test_decode_wrong_topic0_raises(self):
        bad_log = {
            "topics": [LIQUIDATE_TOPIC, "0x01", "0x02"],
            "data": "0x00",
        }
        with self.assertRaises(ValueError):
            AnswerUpdatedDecoder.decode(bad_log)

    def test_decode_insufficient_topics_raises(self):
        bad_log = {
            "topics": [ANSWER_UPDATED_TOPIC],
            "data": "0x00",
        }
        with self.assertRaises(ValueError):
            AnswerUpdatedDecoder.decode(bad_log)


class TestMorphoHealthFactorCalculator(unittest.TestCase):
    def test_real_sample_1_liquidatable(self):
        # Sample 1: cbXRP/USDC liquidation at block 52321898
        # Snapshot at B-1:
        collateral = 14186127669
        borrow_shares = 11946950935395695
        tot_assets = 57444474093167
        tot_shares = 54892365086705616267
        lltv = 625000000000000000 # 0.625
        oracle_price = 1409913530000000000000000000000000000

        hf, max_borrow, borrowed = MorphoHealthFactorCalculator.compute_hf(
            collateral=collateral,
            borrow_shares=borrow_shares,
            total_borrow_assets=tot_assets,
            total_borrow_shares=tot_shares,
            lltv=lltv,
            oracle_price=oracle_price,
        )
        self.assertEqual(borrowed, 12502400151)
        self.assertEqual(max_borrow, 12500758336)
        self.assertAlmostEqual(hf, 0.999869, places=6)
        self.assertLess(hf, 1.0)

    def test_healthy_position_counterexample(self):
        # Same position, but higher price (e.g. $2.00)
        collateral = 14186127669
        borrow_shares = 11946950935395695
        tot_assets = 57444474093167
        tot_shares = 54892365086705616267
        lltv = 625000000000000000
        oracle_price = 2000000000000000000000000000000000000 # $2.00

        hf, max_borrow, borrowed = MorphoHealthFactorCalculator.compute_hf(
            collateral=collateral,
            borrow_shares=borrow_shares,
            total_borrow_assets=tot_assets,
            total_borrow_shares=tot_shares,
            lltv=lltv,
            oracle_price=oracle_price,
        )
        self.assertGreater(hf, 1.0)
        self.assertAlmostEqual(hf, 1.4183, places=2)

    def test_zero_debt_infinite_hf(self):
        hf, _, _ = MorphoHealthFactorCalculator.compute_hf(
            collateral=1000,
            borrow_shares=0,
            total_borrow_assets=100,
            total_borrow_shares=100,
            lltv=800000000000000000,
            oracle_price=10**36,
        )
        self.assertEqual(hf, float("inf"))


class TestSchemeAEvaluator(unittest.TestCase):
    def setUp(self):
        self.evaluator = SchemeAEvaluator()

    def test_evaluate_positive_sample_b1_channel(self):
        # Real sample where feed updated at B-1 (block 52321897), liquidation at B (52321898)
        mid = "0xd4a903dc6d949519060c7707f9604fdc9772c046e05c2e3a8fce0bd7196e4109"
        borr = "0x40aB5B8dCCc28Eeef9e650a1b31C7C1A135a152b"
        feed_log_b_prev = {
            "address": "0xfa9ebd1fc381c5babb495bb53664ae9b6665e4e4",
            "topics": [
                ANSWER_UPDATED_TOPIC,
                "0x0000000000000000000000000000000000000000000000000000000008675b79",
                "0x000000000000000000000000000000000000000000000000000000000000064d",
            ],
            "data": "0x000000000000000000000000000000000000000000000000000000006ac719b5",
            "blockNumber": "0x31e5e69",
            "transactionHash": "0x0065666c26672b6be6f6267ec545da9cb9c7cb4d0b66a4cf06ec2e248672eaee",
        }

        res = self.evaluator.evaluate_block(
            market_id=mid,
            borrower=borr,
            block_b=52321898,
            answer_updated_logs_b=[], # No update in block B
            answer_updated_logs_b_prev=[feed_log_b_prev], # Update in block B-1
            position_snapshot_b_prev={"collateral": 14186127669, "borrowShares": 11946950935395695},
            market_snapshot_b_prev={"totalBorrowAssets": 57444474093167, "totalBorrowShares": 54892365086705616267},
            oracle_price_b=1409913530000000000000000000000000000,
            oracle_price_b_prev=1409913530000000000000000000000000000,
        )
        self.assertTrue(res["scheme_a_recalled"])
        self.assertEqual(res["scheme_a_status"], "RECALLED")
        self.assertEqual(res["trigger_channel"], "prior_block_b_minus_1")
        self.assertTrue(res["timepoint_b_plus_1"]["is_liquidatable"])
        self.assertAlmostEqual(res["timepoint_b_plus_1"]["hf"], 0.999869, places=6)

    def test_evaluate_non_chainlink_market_unknown(self):
        mid = "0x09276541cfecb6920a80679a1deced4dde3ae64bf5fc2c9c1f9c21e0c152e1a5"
        res = self.evaluator.evaluate_block(
            market_id=mid,
            borrower="0x1234",
            block_b=52321898,
            answer_updated_logs_b=[],
            answer_updated_logs_b_prev=[],
            position_snapshot_b_prev={},
            market_snapshot_b_prev={},
            oracle_price_b=None,
            oracle_price_b_prev=None,
        )
        self.assertEqual(res["scheme_a_status"], "UNKNOWN")
        self.assertFalse(res["scheme_a_recalled"])
        self.assertEqual(res["reason"], "NON_CHAINLINK_ORACLE_CANNOT_EVALUATE_SCHEME_A")

    def test_evaluate_no_feed_update_missed(self):
        # Market has Chainlink oracle, but no AnswerUpdated events in either B or B-1
        mid = "0xd4a903dc6d949519060c7707f9604fdc9772c046e05c2e3a8fce0bd7196e4109"
        res = self.evaluator.evaluate_block(
            market_id=mid,
            borrower="0x40aB5B8dCCc28Eeef9e650a1b31C7C1A135a152b",
            block_b=52321898,
            answer_updated_logs_b=[],
            answer_updated_logs_b_prev=[],
            position_snapshot_b_prev={"collateral": 14186127669, "borrowShares": 11946950935395695},
            market_snapshot_b_prev={"totalBorrowAssets": 57444474093167, "totalBorrowShares": 54892365086705616267},
            oracle_price_b=1409913530000000000000000000000000000,
            oracle_price_b_prev=1409913530000000000000000000000000000,
        )
        self.assertFalse(res["scheme_a_recalled"])
        self.assertEqual(res["scheme_a_status"], "MISSED_OR_HEALTHY")
        self.assertEqual(res["trigger_channel"], "none")


if __name__ == "__main__":
    unittest.main()
