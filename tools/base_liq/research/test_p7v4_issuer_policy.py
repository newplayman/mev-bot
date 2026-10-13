"""P7-v4 shared issuer exception tests using approved snapshot markets."""
import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = HERE.parent
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(BASE / "sender"))

from research import opportunity_generator as og
from collateral_policy import (ISSUER_PROXY_ALLOWLIST, is_explicit_issuer_proxy_allowlisted,
                               upgradeable_proxy_allowed)
from s1_gates import S1GateError, validate_opportunity

FIXTURE = HERE / "fixtures" / "p7v3_approved_oracle_markets.json"
OTHER_HARD_FLAGS = ("fee_on_transfer", "rebasing", "pausable_or_blacklist", "transfer_hooks")


def policy_for_test(row):
    policy = dict(row["collateral_policy"])
    for flag in OTHER_HARD_FLAGS:
        policy[flag] = False
    return policy


def opportunity_for_test(row, policy):
    return {
        "s1_eligible": True,
        "market_params": row["market_params"],
        "collateral_policy": policy,
        "repay_usd": 100.0,
        "route_depth_usd": 200.0,
        "est_profit_usd": 1.0,
        "loan_token_usd": 1.0,
    }


class P7V4IssuerPolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = json.loads(FIXTURE.read_text(encoding="utf-8"))["markets"]
        cls.by_address = {r["market_params"]["collateral_token"].lower(): r for r in cls.rows}

    def test_whitelisted_proxy_markets_pass_both_shared_gates(self):
        passed_all = 0
        for address, meta in ISSUER_PROXY_ALLOWLIST.items():
            row = self.by_address[address]
            policy = dict(row["collateral_policy"])
            self.assertTrue(policy["upgradeable_proxy"])
            self.assertEqual(policy["issuer"], meta["issuer"])
            self.assertTrue(upgradeable_proxy_allowed(policy, row["market_params"]["collateral_token"]))
            params = dict(row["market_params"], oracle_type=policy["oracle_type"])
            ok, reasons = og._policy_result(row, params)
            self.assertTrue(ok, reasons)
            validate_opportunity(opportunity_for_test(row, policy), [row["market_params"]["loan_token"]])
            passed_all += 1
        self.assertEqual(passed_all, 4)

    def test_s0_and_s1_static_decisions_match_for_all_30_snapshot_rows(self):
        for row in self.rows:
            with self.subTest(market_id=row["market_id"]):
                policy = row["collateral_policy"]
                params = dict(row["market_params"], oracle_type=policy.get("oracle_type"))
                s0_pass, _ = og._policy_result(row, params)
                opportunity = opportunity_for_test(row, policy)
                try:
                    validate_opportunity(opportunity, [row["market_params"]["loan_token"]])
                    s1_pass = True
                except S1GateError:
                    s1_pass = False
                self.assertEqual(s0_pass, s1_pass)

    def test_address_matching_is_case_insensitive_and_not_symbol_based(self):
        address, meta = next(iter(ISSUER_PROXY_ALLOWLIST.items()))
        self.assertTrue(is_explicit_issuer_proxy_allowlisted(meta["address"].swapcase()))
        row = dict(self.by_address[address])
        row["market_params"] = dict(row["market_params"], collateral_token="0x" + "11" * 20)
        policy = policy_for_test(row)
        # A recognized issuer and symbol cannot grant an exception to another address.
        self.assertEqual(policy["issuer"], meta["issuer"])
        params = dict(row["market_params"], oracle_type=policy["oracle_type"])
        ok, reasons = og._policy_result(row, params)
        self.assertFalse(ok)
        self.assertTrue(any("upgradeable" in reason for reason in reasons))
        with self.assertRaisesRegex(S1GateError, "upgradeable"):
            validate_opportunity(opportunity_for_test(row, policy), [row["market_params"]["loan_token"]])

    def test_unknown_proxy_address_and_security_flags_remain_rejected_consistently(self):
        row = dict(self.by_address["0x04c0599ae5a44757c0af6f9ec3b93da8976c150a"])
        row["market_params"] = dict(row["market_params"], collateral_token="0x" + "11" * 20)
        policy = policy_for_test(row)
        params = dict(row["market_params"], oracle_type=policy["oracle_type"])
        ok, reasons = og._policy_result(row, params)
        self.assertFalse(ok)
        self.assertTrue(any("upgradeable" in reason for reason in reasons))
        with self.assertRaisesRegex(S1GateError, "upgradeable"):
            validate_opportunity(opportunity_for_test(row, policy), [row["market_params"]["loan_token"]])

        approved_row = self.by_address["0x2ae3f1ec7f1f5012cfeab0185bfc7aa3cf0dec22"]
        for flag in ("fee_on_transfer", "rebasing", "transfer_hooks", "verified_contract"):
            mutated = policy_for_test(approved_row)
            mutated[flag] = True if flag != "verified_contract" else False
            p = dict(approved_row["market_params"], oracle_type=mutated["oracle_type"])
            mutated_row = dict(approved_row, collateral_policy=mutated)
            ok, reasons = og._policy_result(mutated_row, p)
            self.assertFalse(ok, flag)
            expected_fragment = "verification" if flag == "verified_contract" else flag
            self.assertTrue(any(expected_fragment in reason for reason in reasons), (flag, reasons))
            with self.assertRaises(S1GateError, msg=flag):
                validate_opportunity(opportunity_for_test(approved_row, mutated), [approved_row["market_params"]["loan_token"]])

    def test_cb_btc_and_weeth_pausable_snapshot_markets_pass_s0_and_s1(self):
        checked = 0
        for row in self.rows:
            policy = row["collateral_policy"]
            if policy.get("pausable_or_blacklist") is not True:
                continue
            self.assertIn(row["market_params"]["collateral_token"].lower(), ISSUER_PROXY_ALLOWLIST)
            params = dict(row["market_params"], oracle_type=policy["oracle_type"])
            ok, reasons = og._policy_result(row, params)
            self.assertTrue(ok, reasons)
            validate_opportunity(opportunity_for_test(row, policy), [row["market_params"]["loan_token"]])
            checked += 1
        self.assertEqual(checked, 7)

    def test_s0_template_builder_keeps_cb_btc_and_weeth_pausable_rows(self):
        pausable = [r for r in self.rows if r["collateral_policy"].get("pausable_or_blacklist") is True]
        # The approved fixture predates the snapshot's explicit S0 marker; set it from
        # the approved fixture's recorded review state for this builder-path test.
        pausable = [dict(r, s0_shadow_allowed=True) for r in pausable]
        positions, quotes = [], []
        for index, row in enumerate(pausable):
            borrower = "0x" + f"{index + 1:040x}"
            positions.append({"market_id": row["market_id"], "borrower": borrower,
                              "seized_assets_raw": "1000000"})
            quotes.append({"market_id": row["market_id"], "borrower": borrower,
                "quote_block": 100, "head_block": 100, "route": [{"protocol": "mock"}],
                "market_params": row["market_params"], "repay_usd": 100.0,
                "route_depth_usd": 300.0, "est_profit_usd": 1.0, "loan_token_usd": 1.0})
        rows, counts = og.build_templates(positions, quotes, {"markets": pausable}, 0)
        self.assertEqual(counts["emitted"], 7)
        self.assertEqual(counts["s1_eligible"], 7)
        self.assertTrue(all(row["s0_eligible"] and row["s1_eligible"] for row in rows))


if __name__ == "__main__":
    unittest.main()
