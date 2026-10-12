#!/usr/bin/env python3
"""Unit tests for G5-b exit depth viability logic."""
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from g5b_depth_viability import (
    get_repay_bucket,
    compute_linear_depth,
    compute_bid,
    compute_competitiveness_probability,
    filter_and_scale_events_g5b,
    compute_12grid_economics,
    REPAY_BUCKET_NAMES,
    WIN_RATES,
    BID_TIERS,
)


class TestG5bDepthViability(unittest.TestCase):
    def test_repay_buckets(self):
        self.assertEqual(get_repay_bucket(500), "<1k")
        self.assertEqual(get_repay_bucket(999.99), "<1k")
        self.assertEqual(get_repay_bucket(1000.0), "1-5k")
        self.assertEqual(get_repay_bucket(4999.99), "1-5k")
        self.assertEqual(get_repay_bucket(5000.0), "5-20k")
        self.assertEqual(get_repay_bucket(19999.99), "5-20k")
        self.assertEqual(get_repay_bucket(20000.0), "20-100k")
        self.assertEqual(get_repay_bucket(99999.99), "20-100k")
        self.assertEqual(get_repay_bucket(100000.0), ">100k")
        self.assertEqual(get_repay_bucket(250000.0), ">100k")

    def test_linear_depth_interpolation(self):
        # Case 1: All scales well below 1% slippage -> max tested scale
        slips_1 = [(1000, 0.001), (5000, 0.002), (20000, 0.003), (50000, 0.005), (200000, 0.008)]
        self.assertEqual(compute_linear_depth(slips_1), 200000.0)

        # Case 2: Crosses 1% between 5k (0.5%) and 20k (1.5%)
        # Expected: 5000 + (0.01 - 0.005) / (0.015 - 0.005) * (20000 - 5000)
        # = 5000 + 0.5 * 15000 = 12500.0
        slips_2 = [(1000, 0.002), (5000, 0.005), (20000, 0.015), (50000, 0.030), (200000, 0.080)]
        self.assertAlmostEqual(compute_linear_depth(slips_2), 12500.0, places=2)

        # Case 3: Breaches 1% at the very first scale $1k (2.0%)
        # Interpolate between (0, 0) and (1000, 0.02) -> 1000 * (0.01 / 0.02) = 500.0
        slips_3 = [(1000, 0.02), (5000, 0.05), (20000, 0.10)]
        self.assertAlmostEqual(compute_linear_depth(slips_3), 500.0, places=2)

        # Case 4: Revert at scale $50k (None) after $20k (0.8%)
        # Crosses between 20k (0.8%) and 50k (100%)
        # ratio = (0.01 - 0.008) / (1.0 - 0.008) = 0.002 / 0.992
        slips_4 = [(1000, 0.001), (5000, 0.004), (20000, 0.008), (50000, None)]
        expected_d = 20000.0 + (0.002 / 0.992) * 30000.0
        self.assertAlmostEqual(compute_linear_depth(slips_4), expected_d, places=2)

    def test_bidding_tiers(self):
        # Tier 1: min(10% profit, $1.50)
        self.assertEqual(compute_bid(10.0, 1), 1.0)
        self.assertEqual(compute_bid(15.0, 1), 1.5)
        self.assertEqual(compute_bid(50.0, 1), 1.5)  # capped at $1.50

        # Tier 2: 10% uncapped
        self.assertEqual(compute_bid(10.0, 2), 1.0)
        self.assertEqual(compute_bid(50.0, 2), 5.0)

        # Tier 3: 20% uncapped
        self.assertEqual(compute_bid(10.0, 3), 2.0)
        self.assertEqual(compute_bid(50.0, 3), 10.0)

    def test_competitiveness_probability(self):
        # Measured receipt available
        self.assertEqual(compute_competitiveness_probability(1.50, 1.20, [1.0, 2.0]), 1.0)
        self.assertEqual(compute_competitiveness_probability(1.50, 1.80, [1.0, 2.0]), 0.0)

        # No measured receipt -> empirical bucket probability
        bucket_pfs = [0.50, 1.00, 1.50, 2.00]
        # At bid $1.50, beats 0.50, 1.00, 1.50 (3 out of 4) -> 0.75
        self.assertAlmostEqual(compute_competitiveness_probability(1.50, None, bucket_pfs), 0.75)
        # At bid $0.40, beats 0 -> 0.0
        self.assertAlmostEqual(compute_competitiveness_probability(0.40, None, bucket_pfs), 0.0)

    def test_filter_and_scale_events_g5b(self):
        # Mock depth: market M1 has depth $30,000 -> repay cap $10,000
        market_depths = {
            "0xm1": {"depth_usd": 30000.0}
        }
        sample_receipts = {
            "0xtx1": {"effectiveGasPrice": 25000000, "gasUsed": 500000}
        }
        bucket_pfs = {
            "5-20k": [0.5, 1.0, 2.0],
            "20-100k": [1.0, 2.0, 5.0],
        }

        # Event 1: repaid $20,000 > cap $10,000 -> scale factor 0.5
        # orig_lif = $100 -> scaled_lif = $50 >= $10 -> PASS
        ev1 = {
            "txHash": "0xtx1",
            "blockNumber": 50000000,
            "timestamp": 1760000000,
            "marketId": "0xm1",
            "repaid_usd_raw": 20000.0,
            "orig_lif_gross_usd": 100.0,
        }
        # Event 2: repaid $20,000 > cap $10,000 -> scale factor 0.5
        # orig_lif = $15 -> scaled_lif = $7.5 < $10 -> REJECT below minProfit
        ev2 = {
            "txHash": "0xtx2",
            "blockNumber": 50000000,
            "timestamp": 1760000000,
            "marketId": "0xm1",
            "repaid_usd_raw": 20000.0,
            "orig_lif_gross_usd": 15.0,
        }

        out, stats = filter_and_scale_events_g5b([ev1, ev2], market_depths, sample_receipts, bucket_pfs, min_profit_usd=10.0)
        self.assertEqual(len(out), 1)
        self.assertEqual(stats["passed_min_profit"], 1)
        self.assertEqual(stats["rejected_below_min_profit"], 1)
        self.assertEqual(stats["large_events_total_gt_10k"], 2)
        self.assertEqual(stats["large_events_truncated_by_depth"], 2)
        self.assertEqual(stats["large_events_excluded_by_depth"], 1)

        # Verify ev1 scaled fields
        scaled = out[0]
        self.assertEqual(scaled["repaid_usd_scaled"], 10000.0)
        self.assertTrue(scaled["repay_scaled"])
        self.assertEqual(scaled["scaled_lif_profit_usd"], 50.0)

    def test_12grid_economics_structure(self):
        # Dummy event
        ev = {
            "scaled_lif_profit_usd": 100.0,
            "bids_usd": {
                "tier1_min10pct_1_50": 1.50,
                "tier2_10pct_uncapped": 10.0,
                "tier3_20pct_uncapped": 20.0,
            },
            "competitiveness_prob": {
                "tier1_min10pct_1_50": 0.5,
                "tier2_10pct_uncapped": 0.8,
                "tier3_20pct_uncapped": 0.9,
            }
        }
        grid = compute_12grid_economics([ev], gas_cost_per_attempt=0.046, annual_infra_usd=295.65)
        
        # Verify 3 tiers present
        self.assertEqual(set(grid.keys()), {"tier1_min10pct_1_50", "tier2_10pct_uncapped", "tier3_20pct_uncapped"})
        
        # Verify 4 win rates per tier
        for t_name, t_data in grid.items():
            self.assertEqual(len(t_data), 4)
            for wr_name, cell in t_data.items():
                self.assertIn("net_annual_profit_usd", cell)
                self.assertIn("capital_roi_pct", cell)
                self.assertIn("expected_won_events", cell)


if __name__ == "__main__":
    unittest.main()
