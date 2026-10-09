import unittest

from tools.onchain_research.gen_g010_mint_redeem import (
    net_edge_assessment,
    psm_execution_assessment,
)


class G010AssessmentTests(unittest.TestCase):
    def setUp(self):
        self.sample = {
            "block_number": 123,
            "metrics": {
                "psm_usdc": {
                    "debt_ceiling_line_raw": 0,
                    "current_art_raw": 0,
                    "vat_psm_urn_ink_wad": 0,
                    "vat_psm_urn_art_wad": 0,
                    "vat_psm_dai_rad": 0,
                    "vat_rate_raw": 10**27,
                }
            },
        }
        self.proofs = {
            "block_number": 123,
            "buyGem_frob_neg_result": {
                "error": {"code": 3, "message": "execution reverted"}
            },
            "sellGem_frob_pos_result": {
                "error": {"code": 3, "message": "execution reverted: Vat/ceiling-exceeded"}
            },
        }

    def test_same_block_zero_state_and_matching_reverts_prove_zero(self):
        result = psm_execution_assessment(self.sample, self.proofs)
        self.assertEqual(result["mint"], {
            "is_executable": False,
            "quote_depth": "0.0",
            "failure_reason": "Same-block Vat.frob proof reverted: Vat/ceiling-exceeded (ilk.line=0).",
        })
        self.assertIs(result["redeem"]["is_executable"], False)
        self.assertEqual(result["redeem"]["quote_depth"], "0.0")

    def test_nonzero_line_does_not_inherit_zero_mint_depth(self):
        self.sample["metrics"]["psm_usdc"]["debt_ceiling_line_raw"] = 1
        self.sample["metrics"]["psm_usdc"]["is_mint_executable"] = False
        self.sample["metrics"]["psm_usdc"]["executable_mint_quote_depth"] = "0.0"
        result = psm_execution_assessment(self.sample, self.proofs)
        self.assertIsNone(result["mint"]["is_executable"])
        self.assertEqual(result["mint"]["quote_depth"], "UNKNOWN")

    def test_nonzero_urn_does_not_inherit_zero_redeem_depth(self):
        self.sample["metrics"]["psm_usdc"]["vat_psm_urn_art_wad"] = 1
        result = psm_execution_assessment(self.sample, self.proofs)
        self.assertIsNone(result["redeem"]["is_executable"])
        self.assertEqual(result["redeem"]["quote_depth"], "UNKNOWN")

    def test_nonzero_vat_dai_keeps_redeem_unknown(self):
        self.sample["metrics"]["psm_usdc"]["vat_psm_dai_rad"] = 1
        result = psm_execution_assessment(self.sample, self.proofs)
        self.assertIsNone(result["redeem"]["is_executable"])
        self.assertEqual(result["redeem"]["quote_depth"], "UNKNOWN")

    def test_missing_state_or_mismatched_block_is_unknown(self):
        del self.sample["metrics"]["psm_usdc"]["vat_rate_raw"]
        self.assertEqual(psm_execution_assessment(self.sample, self.proofs)["mint"]["quote_depth"], "UNKNOWN")
        self.sample["metrics"]["psm_usdc"]["vat_rate_raw"] = 10**27
        self.proofs["block_number"] = 122
        result = psm_execution_assessment(self.sample, self.proofs)
        self.assertEqual(result["mint"]["quote_depth"], "UNKNOWN")
        self.assertEqual(result["redeem"]["quote_depth"], "UNKNOWN")

    def test_nonmatching_revert_is_unknown(self):
        self.proofs["sellGem_frob_pos_result"]["error"]["message"] = "execution reverted: Vat/not-live"
        result = psm_execution_assessment(self.sample, self.proofs)
        self.assertEqual(result["mint"]["quote_depth"], "UNKNOWN")
        self.assertEqual(result["redeem"]["quote_depth"], "UNKNOWN")

    def test_unknown_all_in_fee_never_forces_net_negative(self):
        self.assertEqual(net_edge_assessment(-0.2, None), "UNKNOWN")
        self.assertEqual(net_edge_assessment(0.2, None), "UNKNOWN")
        self.assertEqual(net_edge_assessment(0.2, 0.1), "POSITIVE")
        self.assertEqual(net_edge_assessment(0.2, 0.3), "NON_POSITIVE")


if __name__ == "__main__":
    unittest.main()
