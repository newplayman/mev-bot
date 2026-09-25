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

from tools.bsc_strict_gas_backfill import (  # noqa: E402
    compute_gas_cost,
    determine_actor_role,
    dominant_middle_token,
    losing_contract_analysis,
)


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


class TestDominantMiddleToken(unittest.TestCase):
    """R15-BSCSTRICT round 8: dominant_middle_token() in isolation."""

    def test_picks_largest_non_quote_token_ignoring_quote_tokens(self):
        quote_addrs = {"0xwbnb", "0xusdt"}
        ev = {"net_positions": {
            "0xwbnb": {"amount_token": 0.1, "symbol": "WBNB"},
            "0xmiddle": {"amount_token": -50.0, "symbol": "X"},
        }}
        tok, sym = dominant_middle_token(ev, quote_addrs)
        self.assertEqual(tok, "0xmiddle")
        self.assertEqual(sym, "X")

    def test_returns_none_when_every_net_position_is_a_quote_token(self):
        """A loop whose entire residual sits directly in WBNB/a stable (no
        non-quote hop at all) must return (None, None), not silently fall
        back to some other field -- this is a real, distinct case, reported
        separately (losing_tx_with_no_non_quote_middle_token_count), never
        folded into the concentration ratio."""
        quote_addrs = {"0xwbnb", "0xusdt"}
        ev = {"net_positions": {"0xwbnb": {"amount_token": 0.05, "symbol": "WBNB"}}}
        tok, sym = dominant_middle_token(ev, quote_addrs)
        self.assertIsNone(tok)
        self.assertIsNone(sym)


class TestLosingContractAnalysis(unittest.TestCase):
    """R15-BSCSTRICT round 6 (round 8 revision): zero-network tests for the
    transparent per-contract LOSING_CONTRACT_SUSPECTED_HOOK_DRAIN layer,
    modeled on 主审's real finding (8/12 large STRICT losses all sharing one
    contract and one non-quote MIDDLE token via back-to-back InfinityCL legs
    with an unconfirmed Transfer). Grouping is by the loop's actual
    non-quote middle hop, NOT start_token (round 8 fix: start_token is
    almost always WBNB/USDT by construction, so grouping by it gave near-zero
    discrimination -- every test below uses start_token="0xwbnb" for every
    event, proving the flag no longer depends on that trivially-shared field)."""

    QUOTE_ADDRS = {"0xwbnb", "0xusdt"}

    @staticmethod
    def _ev(tx_hash, tx_to, middle_token, net_after_gas, pools=None, middle_symbol=None):
        """middle_token=None models a loop with no non-quote hop at all (its
        entire net position sits directly in the quote token, WBNB here)."""
        net_positions = {"0xwbnb": {"amount_token": 0.01, "symbol": "WBNB"}}
        if middle_token is not None:
            net_positions[middle_token] = {"amount_token": -100.0, "symbol": middle_symbol or middle_token}
        return {
            "tx_hash": tx_hash, "strict_verdict": "STRICT", "gas_coverage": "COVERED",
            "net_profit_after_gas_usd": net_after_gas, "tx_to": tx_to, "start_token": "0xwbnb",
            "net_positions": net_positions, "pools": pools or [],
        }

    def test_flags_contract_with_net_loss_concentrated_on_one_middle_token(self):
        """Reproduces the 主审-found pattern: one contract, 4 losing tx all on
        the SAME non-quote middle token (100% >= 80% threshold), net loss
        overall -> flagged. Every event's start_token is identically WBNB
        (as it would be for nearly all real closed loops), proving the flag
        depends on the MIDDLE token, not start_token. A single profitable tx
        on a DIFFERENT middle token doesn't save the contract from being
        net-negative, and doesn't get force-excluded either."""
        token_x = "0xmiddle_x"
        events = [
            self._ev("0xloss1", "0xbadcontract", token_x, -20.0, pools=["0x" + "aa" * 32]),
            self._ev("0xloss2", "0xbadcontract", token_x, -15.0, pools=["0x" + "aa" * 32]),
            self._ev("0xloss3", "0xbadcontract", token_x, -12.0, pools=["0x" + "bb" * 32]),
            self._ev("0xloss4", "0xbadcontract", token_x, -10.0, pools=["0x" + "bb" * 32]),
            self._ev("0xprofit1", "0xbadcontract", "0xmiddle_y", 5.0),
        ]
        result = losing_contract_analysis(events, pool_meta={}, quote_addrs=self.QUOTE_ADDRS, threshold=0.8)
        c = result["contracts"][0]
        self.assertEqual(c["tx_to"], "0xbadcontract")
        self.assertTrue(c["flagged_losing_contract_suspected_hook_drain"])
        self.assertEqual(c["dominant_loss_middle_token"], token_x)
        self.assertEqual(c["dominant_loss_middle_token_share_of_losses"], 1.0)
        self.assertEqual(c["losing_tx_with_no_non_quote_middle_token_count"], 0)
        self.assertAlmostEqual(c["net_profit_after_gas_usd_total"], -52.0, places=6)
        self.assertEqual(result["flagged_contract_count"], 1)
        self.assertEqual(result["flagged_tx_count"], 5)  # ALL of this contract's tx, including the profitable one -- never cherry-picked
        # Data is never deleted: with/without-flagged totals both present, and
        # every original tx is still in `events` (mutated in place, not dropped).
        self.assertEqual(len(events), 5)
        self.assertTrue(all(e["flagged_losing_contract"] for e in events))
        self.assertAlmostEqual(result["net_profit_after_gas_usd_including_flagged"], -52.0, places=6)
        self.assertAlmostEqual(result["net_profit_after_gas_usd_excluding_flagged"], 0.0, places=6)

    def test_does_not_flag_loss_spread_across_different_middle_tokens(self):
        """Same net loss, same contract, same start_token=WBNB for every tx,
        but each losing tx has a DIFFERENT non-quote middle token (no single
        token reaches the 80% concentration threshold) -> NOT flagged. A real
        net loss alone is not sufficient evidence of a hook-drain pattern."""
        events = [
            self._ev("0xloss1", "0xspreadloss", "0xTokenA", -20.0),
            self._ev("0xloss2", "0xspreadloss", "0xTokenB", -15.0),
            self._ev("0xloss3", "0xspreadloss", "0xTokenC", -12.0),
            self._ev("0xloss4", "0xspreadloss", "0xTokenD", -10.0),
        ]
        result = losing_contract_analysis(events, pool_meta={}, quote_addrs=self.QUOTE_ADDRS, threshold=0.8)
        c = result["contracts"][0]
        self.assertFalse(c["flagged_losing_contract_suspected_hook_drain"])
        self.assertEqual(c["dominant_loss_middle_token_share_of_losses"], 0.25)
        self.assertEqual(result["flagged_contract_count"], 0)
        self.assertEqual(result["flagged_tx_count"], 0)
        self.assertAlmostEqual(
            result["net_profit_after_gas_usd_including_flagged"],
            result["net_profit_after_gas_usd_excluding_flagged"],
            places=6,
        )

    def test_does_not_flag_net_profitable_contract_even_with_concentrated_losses(self):
        """A contract that is net PROFITABLE overall must never be flagged,
        even if every one of its (smaller) losses concentrate on one middle
        token -- the flag is specifically about NET loss, not just loss
        concentration."""
        token_x = "0xmiddle_x"
        events = [
            self._ev("0xloss1", "0xnetpositive", token_x, -5.0),
            self._ev("0xloss2", "0xnetpositive", token_x, -3.0),
            self._ev("0xbigwin", "0xnetpositive", "0xmiddle_y", 50.0),
        ]
        result = losing_contract_analysis(events, pool_meta={}, quote_addrs=self.QUOTE_ADDRS, threshold=0.8)
        c = result["contracts"][0]
        self.assertFalse(c["flagged_losing_contract_suspected_hook_drain"])
        self.assertEqual(c["dominant_loss_middle_token_share_of_losses"], 1.0)  # concentrated...
        self.assertGreater(c["net_profit_after_gas_usd_total"], 0)  # ...but net profitable, so not flagged

    def test_start_token_being_identically_wbnb_does_not_trigger_a_false_flag(self):
        """Round 8's actual regression target: EVERY event across the whole
        dataset can share start_token=WBNB (the normal case for real closed
        loops) without that alone ever concentrating losses -- only a shared
        non-quote MIDDLE token does. Four losing tx, four different middle
        tokens, all start_token=WBNB -> must NOT flag (would have flagged
        under the old start_token-based grouping, since all 4 trivially
        shared start_token=WBNB at 100% concentration)."""
        events = [
            self._ev("0xl1", "0xnotreallybad", "0xTokenA", -8.0),
            self._ev("0xl2", "0xnotreallybad", "0xTokenB", -7.0),
            self._ev("0xl3", "0xnotreallybad", "0xTokenC", -6.0),
            self._ev("0xl4", "0xnotreallybad", "0xTokenD", -4.0),
        ]
        result = losing_contract_analysis(events, pool_meta={}, quote_addrs=self.QUOTE_ADDRS, threshold=0.8)
        c = result["contracts"][0]
        self.assertFalse(c["flagged_losing_contract_suspected_hook_drain"])

    def test_losses_with_no_non_quote_middle_token_reported_separately(self):
        """A losing tx whose entire net position sits directly in WBNB (no
        non-quote middle hop at all) must be counted in
        losing_tx_with_no_non_quote_middle_token_count and EXCLUDED from the
        concentration denominator -- never silently treated as
        'concentrated' or 'spread', and never crashes the ratio computation
        when ALL losses are this shape (denominator becomes empty)."""
        events = [
            self._ev("0xl1", "0xnomid", None, -5.0),
            self._ev("0xl2", "0xnomid", None, -3.0),
        ]
        result = losing_contract_analysis(events, pool_meta={}, quote_addrs=self.QUOTE_ADDRS, threshold=0.8)
        c = result["contracts"][0]
        self.assertEqual(c["losing_tx_with_no_non_quote_middle_token_count"], 2)
        self.assertIsNone(c["dominant_loss_middle_token"])
        self.assertIsNone(c["dominant_loss_middle_token_share_of_losses"])
        self.assertFalse(c["flagged_losing_contract_suspected_hook_drain"])

    def test_hooks_address_reported_honestly_when_absent_from_pool_meta(self):
        """bsc_pool_meta_v3.json has NO 'hooks' field anywhere (verified by a
        full field-name scan) -- hooks_address must be reported as None with
        hooks_field_available_in_pool_meta=False, never fabricated."""
        token_x = "0xmiddle_x"
        pool_id = "0x" + "cc" * 32
        events = [
            self._ev("0xloss1", "0xbadcontract2", token_x, -20.0, pools=[pool_id]),
            self._ev("0xloss2", "0xbadcontract2", token_x, -15.0, pools=[pool_id]),
        ]
        pool_meta = {pool_id: {"pool_id": pool_id, "version": "Infinity_CL", "token0": token_x, "token1": "0xY"}}
        result = losing_contract_analysis(events, pool_meta=pool_meta, quote_addrs=self.QUOTE_ADDRS, threshold=0.8)
        c = result["contracts"][0]
        self.assertTrue(c["flagged_losing_contract_suspected_hook_drain"])
        self.assertEqual(c["involved_infinity_pool_ids"], [pool_id])
        self.assertEqual(len(c["infinity_pool_hooks"]), 1)
        self.assertIsNone(c["infinity_pool_hooks"][0]["hooks_address"])
        self.assertFalse(c["infinity_pool_hooks"][0]["hooks_field_available_in_pool_meta"])


if __name__ == "__main__":
    unittest.main()
