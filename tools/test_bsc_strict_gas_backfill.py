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

from tools.bsc_strict_gas_backfill import compute_gas_cost, determine_actor_role, losing_contract_analysis  # noqa: E402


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


class TestLosingContractAnalysis(unittest.TestCase):
    """R15-BSCSTRICT round 6: zero-network tests for the transparent
    per-contract LOSING_CONTRACT_SUSPECTED_HOOK_DRAIN layer, modeled on 主审's
    real finding (8/12 large STRICT losses all sharing one contract and one
    middle token via back-to-back InfinityCL legs with an unconfirmed
    Transfer)."""

    @staticmethod
    def _ev(tx_hash, tx_to, start_token, net_after_gas, pools=None):
        return {
            "tx_hash": tx_hash, "strict_verdict": "STRICT", "gas_coverage": "COVERED",
            "net_profit_after_gas_usd": net_after_gas, "tx_to": tx_to, "start_token": start_token,
            "pools": pools or [],
        }

    def test_flags_contract_with_net_loss_concentrated_on_one_token(self):
        """Reproduces the 主审-found pattern: one contract, 4 losing tx all on
        the SAME middle token (100% >= 80% threshold), net loss overall ->
        flagged. A single profitable tx on a DIFFERENT token doesn't save it
        from being net-negative, and doesn't get force-excluded either."""
        token_x = "0xX"
        events = [
            self._ev("0xloss1", "0xbadcontract", token_x, -20.0, pools=["0x" + "aa" * 32]),
            self._ev("0xloss2", "0xbadcontract", token_x, -15.0, pools=["0x" + "aa" * 32]),
            self._ev("0xloss3", "0xbadcontract", token_x, -12.0, pools=["0x" + "bb" * 32]),
            self._ev("0xloss4", "0xbadcontract", token_x, -10.0, pools=["0x" + "bb" * 32]),
            self._ev("0xprofit1", "0xbadcontract", "0xY", 5.0),
        ]
        result = losing_contract_analysis(events, pool_meta={}, threshold=0.8)
        c = result["contracts"][0]
        self.assertEqual(c["tx_to"], "0xbadcontract")
        self.assertTrue(c["flagged_losing_contract_suspected_hook_drain"])
        self.assertEqual(c["dominant_loss_start_token"], token_x)
        self.assertEqual(c["dominant_loss_start_token_share_of_losses"], 1.0)
        self.assertAlmostEqual(c["net_profit_after_gas_usd_total"], -52.0, places=6)
        self.assertEqual(result["flagged_contract_count"], 1)
        self.assertEqual(result["flagged_tx_count"], 5)  # ALL of this contract's tx, including the profitable one -- never cherry-picked
        # Data is never deleted: with/without-flagged totals both present, and
        # every original tx is still in `events` (mutated in place, not dropped).
        self.assertEqual(len(events), 5)
        self.assertTrue(all(e["flagged_losing_contract"] for e in events))
        self.assertAlmostEqual(result["net_profit_after_gas_usd_including_flagged"], -52.0, places=6)
        self.assertAlmostEqual(result["net_profit_after_gas_usd_excluding_flagged"], 0.0, places=6)

    def test_does_not_flag_loss_spread_across_different_tokens(self):
        """Same net loss, same contract, but each losing tx is on a DIFFERENT
        token (no single token reaches the 80% concentration threshold) ->
        NOT flagged. A real net loss alone is not sufficient evidence of a
        hook-drain pattern."""
        events = [
            self._ev("0xloss1", "0xspreadloss", "0xTokenA", -20.0),
            self._ev("0xloss2", "0xspreadloss", "0xTokenB", -15.0),
            self._ev("0xloss3", "0xspreadloss", "0xTokenC", -12.0),
            self._ev("0xloss4", "0xspreadloss", "0xTokenD", -10.0),
        ]
        result = losing_contract_analysis(events, pool_meta={}, threshold=0.8)
        c = result["contracts"][0]
        self.assertFalse(c["flagged_losing_contract_suspected_hook_drain"])
        self.assertEqual(c["dominant_loss_start_token_share_of_losses"], 0.25)
        self.assertEqual(result["flagged_contract_count"], 0)
        self.assertEqual(result["flagged_tx_count"], 0)
        self.assertAlmostEqual(
            result["net_profit_after_gas_usd_including_flagged"],
            result["net_profit_after_gas_usd_excluding_flagged"],
            places=6,
        )

    def test_does_not_flag_net_profitable_contract_even_with_concentrated_losses(self):
        """A contract that is net PROFITABLE overall must never be flagged,
        even if every one of its (smaller) losses concentrate on one token --
        the flag is specifically about NET loss, not just loss concentration."""
        token_x = "0xX"
        events = [
            self._ev("0xloss1", "0xnetpositive", token_x, -5.0),
            self._ev("0xloss2", "0xnetpositive", token_x, -3.0),
            self._ev("0xbigwin", "0xnetpositive", "0xY", 50.0),
        ]
        result = losing_contract_analysis(events, pool_meta={}, threshold=0.8)
        c = result["contracts"][0]
        self.assertFalse(c["flagged_losing_contract_suspected_hook_drain"])
        self.assertEqual(c["dominant_loss_start_token_share_of_losses"], 1.0)  # concentrated...
        self.assertGreater(c["net_profit_after_gas_usd_total"], 0)  # ...but net profitable, so not flagged

    def test_hooks_address_reported_honestly_when_absent_from_pool_meta(self):
        """bsc_pool_meta_v3.json has NO 'hooks' field anywhere (verified by a
        full field-name scan) -- hooks_address must be reported as None with
        hooks_field_available_in_pool_meta=False, never fabricated."""
        token_x = "0xX"
        pool_id = "0x" + "cc" * 32
        events = [
            self._ev("0xloss1", "0xbadcontract2", token_x, -20.0, pools=[pool_id]),
            self._ev("0xloss2", "0xbadcontract2", token_x, -15.0, pools=[pool_id]),
        ]
        pool_meta = {pool_id: {"pool_id": pool_id, "version": "Infinity_CL", "token0": token_x, "token1": "0xY"}}
        result = losing_contract_analysis(events, pool_meta=pool_meta, threshold=0.8)
        c = result["contracts"][0]
        self.assertTrue(c["flagged_losing_contract_suspected_hook_drain"])
        self.assertEqual(c["involved_infinity_pool_ids"], [pool_id])
        self.assertEqual(len(c["infinity_pool_hooks"]), 1)
        self.assertIsNone(c["infinity_pool_hooks"][0]["hooks_address"])
        self.assertFalse(c["infinity_pool_hooks"][0]["hooks_field_available_in_pool_meta"])


if __name__ == "__main__":
    unittest.main()
