#!/usr/bin/env python3
"""Unit tests for G5-c fail cost and daily gas gate viability logic."""
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from g5c_fail_cost_viability import (
    GAS_SUCCESS,
    EARLY_REVERT_GASES,
    GAS_REVERT_MEAN,
    FALLBACK_BASE_FEE_GWEI,
    REF_ETH_USD,
    BASE_FEE_WIN_USD,
    BASE_FEE_LOSS_MEAN_USD,
    compute_bid_and_prob,
    run_analytical_simulation,
    run_monte_carlo_simulation,
    scan_optimal_curves,
)


class TestG5cViability(unittest.TestCase):
    def setUp(self):
        # Sample fee bucket structure
        self.fee_buckets = {
            "<1k": {"empirical_sorted_pfs": [0.1, 0.5, 1.0, 2.0, 5.0]},
            "1-5k": {"empirical_sorted_pfs": [0.2, 0.8, 1.5, 3.0, 10.0]},
            "5-20k": {"empirical_sorted_pfs": [0.5, 1.0, 2.0, 5.0, 20.0]},
            "20-100k": {"empirical_sorted_pfs": [1.0, 2.0, 5.0, 10.0, 50.0]},
            ">100k": {"empirical_sorted_pfs": [1.0, 2.0, 5.0, 20.0, 100.0]},
        }

        # Mock events
        self.mock_events = [
            {
                "txHash": "0x1",
                "blockNumber": 100,
                "timestamp": 1763418000,
                "utc": "2025-11-17T22:20:00+00:00",
                "marketId": "0xm1",
                "repaid_usd_scaled": 5000.0,
                "repay_bucket": "5-20k",
                "scaled_lif_profit_usd": 100.0,
                "bids_usd": {
                    "tier1_min10pct_1_50": 1.50,
                    "tier2_10pct_uncapped": 10.0,
                    "tier3_20pct_uncapped": 20.0,
                },
                "competitiveness_prob": {
                    "tier1_min10pct_1_50": 0.40,
                    "tier2_10pct_uncapped": 0.80,
                    "tier3_20pct_uncapped": 1.00,
                },
            },
            {
                "txHash": "0x2",
                "blockNumber": 101,
                "timestamp": 1763418100,
                "utc": "2025-11-17T22:21:40+00:00",
                "marketId": "0xm1",
                "repaid_usd_scaled": 10000.0,
                "repay_bucket": "5-20k",
                "scaled_lif_profit_usd": 200.0,
                "bids_usd": {
                    "tier1_min10pct_1_50": 1.50,
                    "tier2_10pct_uncapped": 20.0,
                    "tier3_20pct_uncapped": 40.0,
                },
                "competitiveness_prob": {
                    "tier1_min10pct_1_50": 0.40,
                    "tier2_10pct_uncapped": 0.80,
                    "tier3_20pct_uncapped": 1.00,
                },
            },
        ]

    def test_gas_constants(self):
        self.assertEqual(GAS_SUCCESS, 688979)
        self.assertEqual(EARLY_REVERT_GASES, [74914, 102448, 105925])
        self.assertAlmostEqual(GAS_REVERT_MEAN, 94429.0, places=1)
        self.assertEqual(FALLBACK_BASE_FEE_GWEI, 0.005)
        self.assertEqual(REF_ETH_USD, 2550.0)

        # Base fee USD calculations
        expected_win_usd = 688979 * (0.005 * 1e-9) * 2550.0
        self.assertAlmostEqual(BASE_FEE_WIN_USD, expected_win_usd, places=6)
        expected_loss_usd = 94429.0 * (0.005 * 1e-9) * 2550.0
        self.assertAlmostEqual(BASE_FEE_LOSS_MEAN_USD, expected_loss_usd, places=6)

    def test_analytical_simulation_gate_truncation(self):
        # Event 1 + Event 2 on same day
        # At gate = $10.0, check truncation behavior
        res_t2 = run_analytical_simulation(
            self.mock_events,
            gate_limit=10.0,
            bid_tier_key="tier2_10pct_uncapped",
            win_rate=0.05,
            annual_infra=0.0,
        )
        self.assertIn("effective_attempts", res_t2)
        self.assertIn("net_annual_profit_usd", res_t2)
        self.assertIn("max_daily_spend_usd", res_t2)
        self.assertIn("worst_daily_net_usd", res_t2)

        # Spend of Event 1 alone:
        # win_spend = 10.0 + base_fee
        # loss_spend = 10.0 * (94429/688979) + base_fee = ~1.37
        # exp_spend = 0.80 * (0.05 * 10.0088 + 0.95 * 1.37) = 0.80 * (0.5004 + 1.3015) = 1.44 < 10.0
        # Then Event 2 is processed, its exp_spend = ~2.88. Total spend ~ 4.32 < 10.0
        self.assertLess(res_t2["total_spend_usd"], 10.0)
        self.assertEqual(len(res_t2["daily_records"]), 1)
        self.assertFalse(res_t2["daily_records"][0]["gate_triggered"])

        # Now test a tiny gate $1.0
        res_t2_tight = run_analytical_simulation(
            self.mock_events,
            gate_limit=1.0,
            bid_tier_key="tier2_10pct_uncapped",
            win_rate=0.05,
            annual_infra=0.0,
        )
        # Event 1 costs ~1.44 which exceeds $1.0, so after Event 1, daily gate is reached
        # Event 2 should be skipped!
        self.assertEqual(res_t2_tight["daily_records"][0]["gate_triggered"], True)
        self.assertAlmostEqual(res_t2_tight["effective_attempts"], 0.80, places=2)

    def test_monte_carlo_simulation(self):
        res_mc = run_monte_carlo_simulation(
            self.mock_events,
            gate_limit=10.0,
            bid_tier_key="tier1_min10pct_1_50",
            win_rate=0.05,
            n_trials=50,
            seed=42,
            annual_infra=100.0,
        )
        self.assertEqual(res_mc["mc_trials"], 50)
        self.assertIn("mc_mean_annual_net_usd", res_mc)
        self.assertIn("mc_peak_daily_spend_usd", res_mc)
        self.assertIn("mc_worst_daily_net_usd", res_mc)

    def test_compute_bid_and_prob(self):
        ev = self.mock_events[0]
        bid, p_c = compute_bid_and_prob(ev, k_pct=10.0, cap_usd=1.50, fee_buckets=self.fee_buckets)
        self.assertEqual(bid, 1.50)
        # Empirical pfs in 5-20k: [0.5, 1.0, 2.0, 5.0, 20.0]
        # At bid 1.50, beats 0.5, 1.0 (2 out of 5) -> 0.40
        self.assertAlmostEqual(p_c, 0.40)


if __name__ == "__main__":
    unittest.main()
