#!/usr/bin/env python3
"""
Zero-network unit tests for tools/bsc_strict_gas_backfill.py's pure
computation functions (R15-BSCSTRICT round 5). Does NOT exercise
BSCAlchemyClient or any network call -- only compute_gas_cost() and
determine_actor_role(), which are the parts of the script that convert
already-fetched receipt data into gas_usd / net_profit_after_gas_usd /
actor_role_real.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.bsc_strict_gas_backfill import compute_gas_cost, determine_actor_role  # noqa: E402


class TestComputeGasCost(unittest.TestCase):
    def test_converts_gas_used_and_price_to_usd_via_wbnb_median(self):
        # 21000 gas * 5 gwei = 105,000,000,000,000 wei = 0.000105 BNB.
        result = compute_gas_cost(gas_used=21000, effective_gas_price_wei=5_000_000_000, wbnb_median_price=600.0)
        self.assertAlmostEqual(result["gas_bnb"], 0.000105, places=9)
        self.assertAlmostEqual(result["gas_usd"], 0.000105 * 600.0, places=6)

    def test_returns_none_usd_when_wbnb_price_unavailable(self):
        """gas_usd must be None (unconvertible), never silently 0.0, when no
        WBNB/USD median price exists for the window -- 'no price data' and
        'zero gas cost' are different facts and must not be conflated."""
        result = compute_gas_cost(gas_used=21000, effective_gas_price_wei=5_000_000_000, wbnb_median_price=None)
        self.assertIsNotNone(result["gas_bnb"])
        self.assertIsNone(result["gas_usd"])

    def test_zero_gas_used_gives_zero_cost(self):
        result = compute_gas_cost(gas_used=0, effective_gas_price_wei=5_000_000_000, wbnb_median_price=600.0)
        self.assertEqual(result["gas_bnb"], 0.0)
        self.assertEqual(result["gas_usd"], 0.0)


class TestDetermineActorRole(unittest.TestCase):
    def test_actor_matches_tx_to_the_common_arb_bot_case(self):
        self.assertEqual(
            determine_actor_role(strict_actor="0xAAAA", tx_from="0xbbbb", tx_to="0xaaaa"),
            "tx.to",
        )

    def test_actor_matches_tx_from_direct_eoa_case(self):
        self.assertEqual(
            determine_actor_role(strict_actor="0xbbbb", tx_from="0xBBBB", tx_to="0xcccc"),
            "tx.from",
        )

    def test_actor_matches_neither_reported_as_observed_not_forced(self):
        """If the zero-RPC strict_actor (from Swap sender/to) matches NEITHER
        the real tx.from nor tx.to, that must be reported as NEITHER --
        never silently coerced to one or the other."""
        self.assertEqual(
            determine_actor_role(strict_actor="0xdddd", tx_from="0xbbbb", tx_to="0xcccc"),
            "NEITHER",
        )

    def test_missing_strict_actor_reported_explicitly(self):
        self.assertEqual(
            determine_actor_role(strict_actor=None, tx_from="0xbbbb", tx_to="0xcccc"),
            "UNKNOWN_NO_STRICT_ACTOR",
        )

    def test_case_insensitive_address_comparison(self):
        self.assertEqual(
            determine_actor_role(strict_actor="0xAbCd", tx_from="0x0000", tx_to="0xABCD"),
            "tx.to",
        )


if __name__ == "__main__":
    unittest.main()
