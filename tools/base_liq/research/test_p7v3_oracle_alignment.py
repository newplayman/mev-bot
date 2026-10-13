"""P7-v3 oracle label alignment against the approved registry snapshot rows."""
import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = HERE.parent
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(BASE / "sender"))

from research import opportunity_generator as og
from s1_gates import ORACLES, S1GateError, validate_opportunity

FIXTURE = HERE / "fixtures" / "p7v3_approved_oracle_markets.json"


class P7V3OracleAlignmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = json.loads(FIXTURE.read_text(encoding="utf-8"))["markets"]

    def test_all_30_approved_snapshot_rows_pass_both_oracle_gates(self):
        self.assertEqual(len(self.rows), 30)
        for row in self.rows:
            with self.subTest(market_id=row["market_id"]):
                policy = row["collateral_policy"]
                oracle = policy["oracle_type"]
                self.assertIn(oracle, og.ALLOWED_ORACLES)
                self.assertIn(oracle, ORACLES)
                params = dict(row["market_params"], oracle_type=oracle)
                _, s0_reasons = og._policy_result(row, params)
                self.assertFalse(any("oracle" in reason.lower() for reason in s0_reasons))

                # Keep each snapshot's actual oracle and market tuple. Normalize only
                # unrelated hard-filter evidence to isolate the S1 oracle gate.
                isolated_policy = dict(policy)
                for flag in og.HARD_FALSE_FLAGS:
                    isolated_policy[flag] = False
                isolated_policy["upgradeable_proxy"] = False
                isolated_policy["pausable_or_blacklist"] = False
                opportunity = {
                    "s1_eligible": True,
                    "market_params": row["market_params"],
                    "collateral_policy": isolated_policy,
                    "repay_usd": 100.0,
                    "route_depth_usd": 200.0,
                    "est_profit_usd": 1.0,
                    "loan_token_usd": 1.0,
                }
                validate_opportunity(opportunity, [row["market_params"]["loan_token"]])

    def test_disallowed_oracle_labels_fail_s0_and_s1(self):
        for oracle in ("morpho_chainlink_v2_nonchainlink_feed", "custom", "UNKNOWN", ""): 
            with self.subTest(oracle=oracle):
                row = dict(self.rows[0])
                policy = dict(row["collateral_policy"], oracle_type=oracle)
                row["collateral_policy"] = policy
                ok, reasons = og._policy_result(row, dict(row["market_params"], oracle_type=oracle))
                self.assertFalse(ok)
                self.assertTrue(any("oracle" in reason.lower() for reason in reasons))
                opportunity = {
                    "s1_eligible": True,
                    "market_params": row["market_params"],
                    "collateral_policy": policy,
                    "repay_usd": 100.0,
                    "route_depth_usd": 200.0,
                    "est_profit_usd": 1.0,
                    "loan_token_usd": 1.0,
                }
                for flag in og.HARD_FALSE_FLAGS:
                    opportunity["collateral_policy"][flag] = False
                opportunity["collateral_policy"]["upgradeable_proxy"] = False
                opportunity["collateral_policy"]["pausable_or_blacklist"] = False
                with self.assertRaisesRegex(S1GateError, "oracle"):
                    validate_opportunity(opportunity, [row["market_params"]["loan_token"]])

    def test_missing_oracle_field_fails_s0_and_s1(self):
        row = dict(self.rows[0])
        policy = dict(row["collateral_policy"])
        policy.pop("oracle_type")
        row["collateral_policy"] = policy
        ok, reasons = og._policy_result(row, row["market_params"])
        self.assertFalse(ok)
        self.assertTrue(any("oracle" in reason.lower() for reason in reasons))
        opportunity = {
            "s1_eligible": True,
            "market_params": row["market_params"],
            "collateral_policy": dict(policy),
            "repay_usd": 100.0,
            "route_depth_usd": 200.0,
            "est_profit_usd": 1.0,
            "loan_token_usd": 1.0,
        }
        for flag in og.HARD_FALSE_FLAGS:
            opportunity["collateral_policy"][flag] = False
        opportunity["collateral_policy"]["upgradeable_proxy"] = False
        opportunity["collateral_policy"]["pausable_or_blacklist"] = False
        with self.assertRaisesRegex(S1GateError, "oracle"):
            validate_opportunity(opportunity, [row["market_params"]["loan_token"]])


if __name__ == "__main__":
    unittest.main()
