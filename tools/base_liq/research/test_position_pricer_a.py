"""Tests for G3a Morpho Blue liquidation arithmetic (position_pricer_a).

Fixture replay uses only raw on-chain returns captured by `position_pricer_a.py fetch`
(fixtures/g3a_case_*.json). Hand-written numbers are used only for arithmetic identities
and as negative controls.
"""
from __future__ import annotations

import json
import math
import unittest
from pathlib import Path

try:
    from research import position_pricer_a as pp
except ImportError:
    import position_pricer_a as pp

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures"
TOLERANCE_PCT = 2.0
WAD = pp.WAD

IRM = "0x46415998764C29aB2a25CbeA6254146D50D22687"

# Market params copied from g2/collateral_registry.json (real registry entries); ids must hash back.
REGISTRY_MARKETS = {
    "0xd4a903dc6d949519060c7707f9604fdc9772c046e05c2e3a8fce0bd7196e4109": pp.MarketParams(
        "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", "0xcb585250f852C6c6bf90434AB21A00f02833a4af",
        "0x031b2EFC8d70042Ac8d9f5c793c4149eC4b60fdE", IRM, 625000000000000000),
    "0x5dffffc7d75dc5abfa8dbe6fad9cbdadf6680cbe1428bafe661497520c84a94c": pp.MarketParams(
        "0x4200000000000000000000000000000000000006", "0xcbB7C0000aB88B473b1f5aFd9ef808440eed33Bf",
        "0x10b95702a0ce895972C91e432C4f7E19811D320E", IRM, 915000000000000000),
}


class SelectorAndIdTests(unittest.TestCase):
    def test_function_selectors(self):
        self.assertEqual(pp.selector(pp.SIG_MARKET).hex(), "5c60e39a")
        self.assertEqual(pp.selector(pp.SIG_POSITION).hex(), "93c52062")
        self.assertEqual(pp.selector(pp.SIG_PRICE).hex(), "a035b1fe")
        self.assertEqual(pp.LIQUIDATE_TOPIC, "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41")

    def test_registry_params_hash_to_market_id(self):
        for mid, params in REGISTRY_MARKETS.items():
            with self.subTest(market=mid):
                self.assertEqual(pp.market_id(params), mid)


class ArithmeticTests(unittest.TestCase):
    def test_rounding_directions(self):
        self.assertEqual(pp.mul_div_down(3, 5, 2), 7)
        self.assertEqual(pp.mul_div_up(3, 5, 2), 8)
        self.assertEqual(pp.w_div_up(1, 3 * WAD), 1)  # ceil(WAD/3e18) = 1
        self.assertEqual(pp.w_div_down(1, 3 * WAD), 0)

    def test_shares_virtual_offsets(self):
        # empty market: 1 virtual asset vs 1e6 virtual shares
        self.assertEqual(pp.to_shares_down(1, 0, 0), 10**6)
        self.assertEqual(pp.to_shares_up(1, 0, 0), 10**6)
        self.assertEqual(pp.to_assets_down(10**6, 0, 0), 1)
        self.assertEqual(pp.to_assets_up(10**6 + 1, 0, 0), 2)  # ceil((1e6+1)*1/(1e6))

    def test_liquidation_incentive_factor(self):
        lltv = 915000000000000000
        closed_form = WAD * WAD // (WAD - 3 * 10**17 * (WAD - lltv) // WAD)
        self.assertEqual(pp.liquidation_incentive_factor(lltv), closed_form)
        self.assertLess(pp.liquidation_incentive_factor(lltv), pp.MAX_LIQUIDATION_INCENTIVE_FACTOR)
        self.assertAlmostEqual(pp.liquidation_incentive_factor(625000000000000000) / WAD, 1 / 0.8875, places=12)
        # low lltv hits the 1.15 cap
        self.assertEqual(pp.liquidation_incentive_factor(500000000000000000), 1150000000000000000)

    def test_taylor_compounded_is_third_order_expansion(self):
        x = 5 * 10**16  # rate 0.05 per second, n = 1 second
        third_order = 0.05 + 0.05**2 / 2 + 0.05**3 / 6  # MathLib keeps terms up to x^3/6
        self.assertAlmostEqual(pp.w_taylor_compounded(x, 1) / WAD, third_order, places=12)
        self.assertLess(abs(pp.w_taylor_compounded(x, 1) / WAD - (math.exp(0.05) - 1)), 1e-6)

    def test_accrual_noop_in_same_block_and_fee_mint(self):
        params = REGISTRY_MARKETS[next(iter(REGISTRY_MARKETS))]
        market = pp.Market(10**12, 10**12, 5 * 10**11, 5 * 10**11, 1000, 0)
        self.assertEqual(pp.accrue_interest(market, params, 10**9, 1000), market)
        accrued = pp.accrue_interest(market, params, 10**9, 2000)
        self.assertGreater(accrued.total_borrow_assets, market.total_borrow_assets)
        self.assertEqual(accrued.total_supply_shares, market.total_supply_shares)
        with_fee = pp.accrue_interest(pp.Market(10**12, 10**12, 5 * 10**11, 5 * 10**11, 1000, 10**17),
                                      params, 10**9, 2000)
        self.assertGreater(with_fee.total_supply_shares, market.total_supply_shares)

    def test_liquidation_self_consistency(self):
        """Arithmetic identity check on a synthetic state (not a validation of chain data)."""
        params = REGISTRY_MARKETS[next(iter(REGISTRY_MARKETS))]
        market = pp.Market(10**13, 10**13, 5 * 10**12, 5 * 10**12, 1000, 0)
        position = pp.Position(0, 3 * 10**12, 10**12)
        price = 10**36  # 1:1 collateral price
        # Unhealthy: maxBorrow = 1e12 * 0.625 < borrowed ~ 3e12
        self.assertFalse(pp.is_healthy(market, position, params, price))
        by_shares = pp.liquidate(market, position, params, price,
                                 repaid_shares=5 * 10**11, check_health=False)
        by_seized = pp.liquidate(market, position, params, price,
                                 seized_assets=by_shares.seized_assets, check_health=False)
        self.assertLess(pp.pct_error(by_seized.repaid_shares, by_shares.repaid_shares), 0.01)
        self.assertLess(pp.pct_error(by_seized.repaid_assets, by_shares.repaid_assets), 0.01)

    def test_full_liquidation_bad_debt_caps_seized_at_collateral(self):
        params = REGISTRY_MARKETS[next(iter(REGISTRY_MARKETS))]
        market = pp.Market(10**13, 10**13, 5 * 10**12, 5 * 10**12, 1000, 0)
        position = pp.Position(0, 3 * 10**12, 10**6)  # tiny collateral, large debt
        price = 10**36
        result = pp.full_liquidation(market, position, params, price)
        self.assertEqual(result.seized_assets, position.collateral)
        self.assertLessEqual(result.repaid_shares, position.borrow_shares)
        self.assertEqual(result.bad_debt_shares, position.borrow_shares - result.repaid_shares)
        self.assertGreater(result.bad_debt_assets, 0)

    def test_decode_rejects_non_liquidate_log(self):
        with self.assertRaises(ValueError):
            pp.decode_liquidate_log({"topics": ["0x" + "11" * 32] * 4, "data": "0x" + "00" * 160})


class FixtureReplayTests(unittest.TestCase):
    def test_captured_liquidations_within_tolerance(self):
        cases = sorted(FIXTURE_DIR.glob("g3a_case_*.json"))
        if not cases:
            self.skipTest("BLOCKED: no fixtures/g3a_case_*.json captured (RPC gate stopped; see G3a report)")
        for path in cases:
            case = json.loads(path.read_text(encoding="utf-8"))
            with self.subTest(case=case["case"]):
                result = pp.replay_case(case)
                for field in ("repaid_assets", "seized_assets", "bad_debt_assets", "bad_debt_shares"):
                    self.assertLessEqual(result["error_pct"][field], TOLERANCE_PCT,
                                         f"{case['case']} {field}: {result['computed'][field]} vs "
                                         f"{result['event'][field]}")


if __name__ == "__main__":
    unittest.main()
